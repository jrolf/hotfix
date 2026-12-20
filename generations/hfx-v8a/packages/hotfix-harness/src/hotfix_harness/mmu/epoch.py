"""70/30 Context Purity vs Prefix-Cache Governor and 40k Schema-Driven Epoch Rollover.

Enforces Rules 4 and 5 of the TFC V2 70/30 priority law:
  - Below ``soft_epoch_watermark`` (80% of ``per_agent_context_cap_tokens``, or ``40,000`` at
    ``50,000``), Zone 3 grows strictly append-only so every step hits warm prefix KV tensors.
  - On cold-cache wakeups (``idle_seconds > cache_ttl_seconds`` and projected tokens above half
    the watermark), completed turns compact for free because the server KV cache has expired.
  - Crossing the ``80%`` soft watermark triggers a Three-Step Epoch Rollover:
      1. Archive closing-epoch turns to ``.tfc/epochs/<agent_id>_epoch_<N>.jsonl`` and index
         them into ``VectorIndex``.
      2. Snapshot durable ``MEMORY.upsert`` beliefs for the next Zone 2 freeze.
      3. Run ``THOUGHT(..., output_schema=EPOCH_CHECKPOINT_SCHEMA, hold_msg=True)`` compressing
         older turns into six structured plain-dict fields while keeping a bounded recent tail.
"""

import json
import os
import tempfile

from thoughtflow import MEMORY, THOUGHT

from hotfix_harness.config import scaled_budgets
from hotfix_harness.mmu.tokens import default_calibrator


EPOCH_CHECKPOINT_SCHEMA = {
    "type": "object",
    "required": [
        "objective_and_hard_constraints",
        "verified_facts_and_citations",
        "completed_mutations_and_commits",
        "locked_decisions_and_contracts",
        "dead_ends_and_falsified_hypotheses",
        "open_frontier_and_era_uri",
    ],
    "properties": {
        "objective_and_hard_constraints": {"type": "array", "items": {"type": "string"}},
        "verified_facts_and_citations": {"type": "array", "items": {"type": "string"}},
        "completed_mutations_and_commits": {"type": "array", "items": {"type": "string"}},
        "locked_decisions_and_contracts": {"type": "array", "items": {"type": "string"}},
        "dead_ends_and_falsified_hypotheses": {"type": "array", "items": {"type": "string"}},
        "open_frontier_and_era_uri": {"type": "array", "items": {"type": "string"}},
    },
}


CHECKPOINT_PROMPT_TEMPLATE = (
    "Compress the archived trajectory segment below into a high-signal structured epoch checkpoint.\n"
    "Keep exact file:line citations, artifact IDs, commit/tree hashes, locked contracts, and dead ends "
    "so the agent never repeats falsified attempts.\n\n"
    "Archive file URI: {era_uri}\n\n"
    "Prior checkpoint (if any):\n{prior_checkpoint}\n\n"
    "Archived messages:\n{archived_transcript}\n"
)


def _atomic_write_jsonl(path, records):
    """Write ``records`` as UTF-8 JSONL atomically."""
    folder = os.path.dirname(path)
    os.makedirs(folder, exist_ok=True)
    fd, tmp_path = tempfile.mkstemp(prefix=".tmp_epoch_", dir=folder)
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as handle:
            for rec in records:
                handle.write(json.dumps(rec, ensure_ascii=True) + "\n")
        os.replace(tmp_path, path)
    except Exception:
        if os.path.exists(tmp_path):
            try:
                os.remove(tmp_path)
            except OSError:
                pass
        raise


def _turn_boundaries(openai_msgs):
    """Return message indices where self-contained user/assistant turns begin.

    Never splits in the middle of an assistant ``tool_calls`` sequence and its matching
    ``role == 'tool'`` answers, because OpenAI-compatible providers reject orphan tool results.
    """
    boundaries = []
    idx = 0
    total = len(openai_msgs)
    while idx < total:
        msg = openai_msgs[idx]
        role = msg.get("role")
        if role == "user":
            boundaries.append(idx)
            idx += 1
        elif role == "assistant":
            boundaries.append(idx)
            if msg.get("tool_calls"):
                idx += 1
                while idx < total and openai_msgs[idx].get("role") == "tool":
                    idx += 1
            else:
                idx += 1
        else:
            idx += 1
    return boundaries


def _deterministic_checkpoint_fallback(archived_msgs, prior_checkpoint, era_uri):
    """Build a valid ``EPOCH_CHECKPOINT_SCHEMA`` dict when ``llm`` is absent or exhausted."""
    objectives = list((prior_checkpoint or {}).get("objective_and_hard_constraints") or [])
    facts = list((prior_checkpoint or {}).get("verified_facts_and_citations") or [])
    mutations = list((prior_checkpoint or {}).get("completed_mutations_and_commits") or [])
    decisions = list((prior_checkpoint or {}).get("locked_decisions_and_contracts") or [])
    dead_ends = list((prior_checkpoint or {}).get("dead_ends_and_falsified_hypotheses") or [])

    for msg in archived_msgs:
        role = msg.get("role", "")
        content = str(msg.get("content") or "").strip()
        if not content:
            continue
        first_line = content.splitlines()[0][:180]
        if role == "user" and len(objectives) < 6:
            objectives.append(first_line)
        elif role == "tool":
            name = msg.get("name") or "tool"
            if "error" in content.lower() or "failed" in content.lower():
                if len(dead_ends) < 8:
                    dead_ends.append("%s: %s" % (name, first_line))
            elif name in ("edit", "write", "write_contract"):
                if len(mutations) < 10:
                    mutations.append("%s: %s" % (name, first_line))
            elif len(facts) < 12:
                facts.append("%s: %s" % (name, first_line))
        elif role == "assistant" and not msg.get("tool_calls") and len(decisions) < 8:
            decisions.append(first_line)

    return {
        "objective_and_hard_constraints": objectives[-6:] or ["Preserve active task constraints."],
        "verified_facts_and_citations": facts[-12:],
        "completed_mutations_and_commits": mutations[-10:],
        "locked_decisions_and_contracts": decisions[-8:],
        "dead_ends_and_falsified_hypotheses": dead_ends[-8:],
        "open_frontier_and_era_uri": ["Archived verbatim trajectory: %s" % era_uri],
    }


def _select_cut_index(active_msgs, keep_turns, target_keep_tokens, model_id=None, calibrator=None):
    """Choose the clean turn boundary index separating archived turns from kept recent turns."""
    boundaries = _turn_boundaries(active_msgs)
    if len(boundaries) <= 1:
        return len(active_msgs)

    cal = calibrator or default_calibrator()
    # Walk backwards from the end keeping up to keep_turns as long as they fit target_keep_tokens.
    chosen_cut = boundaries[-1]
    kept_turns = 0
    for b_idx in reversed(boundaries[1:]):
        tail_slice = active_msgs[b_idx:]
        tail_tokens = cal.estimate_messages(tail_slice, model_id=model_id)
        if kept_turns > 0 and tail_tokens > target_keep_tokens:
            break
        chosen_cut = b_idx
        kept_turns += 1
        if kept_turns >= keep_turns:
            break
    return chosen_cut


def run_epoch_rollover(
    memory,
    config,
    llm=None,
    epochs_dir=None,
    vector_index=None,
    agent_id="agent",
    model_id=None,
    calibrator=None,
):
    """Execute the Three-Step Epoch Rollover on ``memory`` and advance the epoch counter."""
    budgets = scaled_budgets(config)
    all_msgs = memory.get_llm_msgs(format="openai")
    start_idx = int(memory.get_var("_mmu_zone3_start_idx") or 0)
    active_msgs = all_msgs[start_idx:]
    if not active_msgs:
        return memory.get_var("_mmu_epoch_checkpoint")

    keep_turns = int(config.get("epoch_keep_recent_turns") or 4)
    target_keep_tokens = max(512, int(budgets["zone3_budget"] * 0.35))
    local_cut = _select_cut_index(
        active_msgs,
        keep_turns=keep_turns,
        target_keep_tokens=target_keep_tokens,
        model_id=model_id,
        calibrator=calibrator,
    )
    archived_msgs = active_msgs[:local_cut]
    if not archived_msgs:
        return memory.get_var("_mmu_epoch_checkpoint")

    current_epoch = int(memory.get_var("_mmu_epoch") or 1)
    folder = os.path.abspath(epochs_dir) if epochs_dir else os.path.join(tempfile.gettempdir(), "tfc_epochs")
    era_path = os.path.join(folder, "%s_epoch_%d.jsonl" % (agent_id, current_epoch))
    _atomic_write_jsonl(era_path, archived_msgs)

    if vector_index is not None:
        rendered_lines = []
        for idx, msg in enumerate(archived_msgs, start=1):
            body = str(msg.get("content") or "")
            rendered_lines.append("[%d %s] %s" % (idx, msg.get("role", "msg"), body[:600]))
        vector_index.ingest_text(
            "\n".join(rendered_lines),
            kind="epoch_archive",
            artifact_id="%s_epoch_%d" % (agent_id, current_epoch),
            path=era_path,
        )

    prior_checkpoint = memory.get_var("_mmu_epoch_checkpoint")
    checkpoint_dict = None

    if llm is not None:
        transcript_snippets = []
        for msg in archived_msgs[-40:]:
            role = msg.get("role", "msg")
            content = str(msg.get("content") or "")[:900]
            transcript_snippets.append("[%s] %s" % (role, content))
        scratch_mem = MEMORY()
        thought = THOUGHT(
            name="epoch_checkpoint",
            llm=llm,
            prompt=CHECKPOINT_PROMPT_TEMPLATE,
            template_mode="substitute",
            include_history=False,
            hold_msg=True,
            max_retries=2,
            output_schema=EPOCH_CHECKPOINT_SCHEMA,
        )
        try:
            scratch_mem = thought(
                scratch_mem,
                {
                    "era_uri": era_path,
                    "prior_checkpoint": json.dumps(prior_checkpoint or {}, indent=2),
                    "archived_transcript": "\n\n".join(transcript_snippets),
                },
            )
            outcome = scratch_mem.get_var("epoch_checkpoint_outcome") or {}
            candidate = scratch_mem.get_var("epoch_checkpoint_result")
            if outcome.get("ok") and isinstance(candidate, dict):
                checkpoint_dict = dict(candidate)
        except Exception:
            checkpoint_dict = None

    if checkpoint_dict is None:
        checkpoint_dict = _deterministic_checkpoint_fallback(archived_msgs, prior_checkpoint, era_path)

    # Enforce checkpoint token cap by trimming individual string bullets if needed.
    cal = calibrator or default_calibrator()
    serialized = json.dumps(checkpoint_dict, indent=2, sort_keys=True)
    if cal.estimate_text(serialized, model_id=model_id) > budgets["checkpoint_cap"]:
        for key in list(checkpoint_dict.keys()):
            items = checkpoint_dict.get(key) or []
            checkpoint_dict[key] = [str(it)[:160] for it in items[:5]]

    next_epoch = current_epoch + 1
    new_start_idx = start_idx + local_cut
    memory.set_var("_mmu_epoch", next_epoch, desc="Active 50k MMU cache epoch index")
    memory.set_var("_mmu_zone3_start_idx", new_start_idx, desc="Start index of active Zone 3 messages")
    memory.set_var("_mmu_epoch_checkpoint", checkpoint_dict, desc="Structured checkpoint of prior epochs")
    # Keep Zone 2 frozen across epoch rollovers by default so Zone 1 + Zone 2 prefix bytes
    # remain warm in provider KV cache while new beliefs live inside _mmu_epoch_checkpoint.
    if not bool(config.get("freeze_zone2_across_epochs", True)):
        memory.set_var("_mmu_zone2_frozen", None, desc="Epoch-pinned Zone 2 snapshot")
    return checkpoint_dict


def govern_context_epoch(
    agent_memory,
    projected_tokens,
    idle_seconds,
    config,
    llm=None,
    epochs_dir=None,
    vector_index=None,
    agent_id="agent",
    model_id=None,
    calibrator=None,
):
    """Evaluate the 70/30 Context Purity vs Prefix-Cache Governor before compiling a frame.

    Returns:
        dict: ``{"decision": "warm_append" | "cold_cache_rebuilt" | "watermark_checkpointed",
                "epoch": int, "checkpoint": dict | None}``.
    """
    budgets = scaled_budgets(config)
    ttl_seconds = float(config.get("cache_ttl_seconds") or 300.0)
    soft_watermark = budgets["soft_watermark"]
    hard_ceiling = budgets["prompt_hard_cap"]

    if float(idle_seconds or 0.0) > ttl_seconds and int(projected_tokens) > int(soft_watermark * 0.50):
        chk = run_epoch_rollover(
            agent_memory,
            config=config,
            llm=llm,
            epochs_dir=epochs_dir,
            vector_index=vector_index,
            agent_id=agent_id,
            model_id=model_id,
            calibrator=calibrator,
        )
        return {
            "decision": "cold_cache_rebuilt",
            "epoch": int(agent_memory.get_var("_mmu_epoch") or 1),
            "checkpoint": chk,
        }

    if int(projected_tokens) > soft_watermark or int(projected_tokens) > hard_ceiling:
        chk = run_epoch_rollover(
            agent_memory,
            config=config,
            llm=llm,
            epochs_dir=epochs_dir,
            vector_index=vector_index,
            agent_id=agent_id,
            model_id=model_id,
            calibrator=calibrator,
        )
        return {
            "decision": "watermark_checkpointed",
            "epoch": int(agent_memory.get_var("_mmu_epoch") or 1),
            "checkpoint": chk,
        }

    return {
        "decision": "warm_append",
        "epoch": int(agent_memory.get_var("_mmu_epoch") or 1),
        "checkpoint": agent_memory.get_var("_mmu_epoch_checkpoint"),
    }
