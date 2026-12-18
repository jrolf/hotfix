"""Deterministic Four-Zone Frame Compiler for TFC V2a's per-agent 50,000-token Context MMU.

Compiles every Strategist and Specialist model call into Four Volatility Zones:
  - **Zone 1 (Frozen Role Prefix, <=3.2k tokens)**: Project-independent role disposition +
    minimalist seed skill (``cached_system``) paired with lexicographically sorted tool
    schemas. Zero ``cwd``, zero timestamps, zero UUIDs -> 100% byte-identical across runs.
  - **Zone 2 (Epoch-Pinned Contract / Beliefs Layer, <=4.0k tokens)**: Pinned 7-Part Task
    Contract + hydrated ``evidence_pointers`` slices (Specialists) or repo rules + ``MEMORY``
    beliefs (Strategist), frozen across all steps of an active epoch.
  - **Zone 3 (Byte-Immutable Active Epoch Trajectory + Batched Middle-Out Snipping)**:
    Structured epoch checkpoint (if ``epoch > 1``) + aged messages snipped in deterministic
    6-message batches (preserving ``~250``-token head + ``msg_<sha12>`` marker + ``~250``-token
    tail across ``user``, ``assistant``, and ``tool`` turns) + untouched recent 8+ messages.
  - **Zone 4 (Lazy Standalone Ephemeral Tail, <=1.2k tokens)**: Omitted while context usage is
    below ``50%`` and ``>5`` steps remain; when active, appended as a standalone trailing user
    message so historical Zone 3 message bytes are NEVER mutated between steps.
"""

import copy
import hashlib
import json

from thoughtflow import cached_message, cached_system
from thoughtflow.llm_cache import _transform_message_for_provider

from hotfix_harness.config import DEFAULT_CONFIG, scaled_budgets
from hotfix_harness.mmu.epoch import govern_context_epoch
from hotfix_harness.mmu.tokens import default_calibrator


_SNIP_MARKER_TOKEN = "snipped -> artifact_id="


def sort_tool_schemas(tool_schemas):
    """Return canonically sorted OpenAI tool schema dicts for byte-stable Zone 1 prefixes."""
    if not tool_schemas:
        return []

    def _tool_name(entry):
        fn = entry.get("function") or {}
        return str(fn.get("name") or entry.get("name") or "")

    ordered = sorted(tool_schemas, key=_tool_name)
    return json.loads(json.dumps(ordered, sort_keys=True))


def _truncate_to_token_cap(text, cap_tokens, model_id=None, calibrator=None):
    """Trim ``text`` cleanly if it exceeds ``cap_tokens``."""
    raw = str(text or "").strip()
    if not raw:
        return ""
    cal = calibrator or default_calibrator()
    if cal.estimate_text(raw, model_id=model_id) <= cap_tokens:
        return raw
    ratio = cal.ratio_for(model_id)
    max_chars = max(120, int(cap_tokens * ratio) - 48)
    return raw[:max_chars].rstrip() + "\n...[trimmed to zone cap]"


def _collect_pinned_beliefs(memory):
    """Collect public ``MEMORY.upsert`` belief variables (excluding internal ``_mmu_*`` keys)."""
    lines = []
    if not hasattr(memory, "find_vars"):
        return ""
    for key in sorted(memory.find_vars()):
        if str(key).startswith("_") or str(key).endswith(("_outcome", "_status", "_result", "_attempts", "_source")):
            continue
        val = memory.get_var(key)
        if val is None:
            continue
        rendered = val if isinstance(val, str) else json.dumps(val, sort_keys=True)
        lines.append("- %s: %s" % (key, rendered[:240]))
    if not lines:
        return ""
    return "Pinned Beliefs:\n" + "\n".join(lines[:20])


def _build_zone1_system(role_spec, zone1_cap, tool_tokens, model_id=None, calibrator=None, memory=None):
    """Assemble the 100% project-independent Zone 1 ``cached_system`` message.

    Once compiled on Turn 1 for a given ``(disposition, seed_skill, zone1_cap)``, the exact
    system prompt string is frozen on ``memory`` (``_mmu_zone1_frozen``) so online
    ``TokenCalibrator.observe()`` EMA updates on subsequent turns NEVER shift the truncation
    boundary of ``messages[0]`` and invalidate the entire provider KV cache at token ~2,176.
    """
    disposition = str((role_spec or {}).get("disposition") or "You are a focused software engineering agent.").strip()
    seed_skill = str((role_spec or {}).get("seed_skill") or "").strip()
    if seed_skill:
        combined = "%s\n\n## Core Role Playbook\n%s" % (disposition, seed_skill)
    else:
        combined = disposition

    sig = hashlib.sha256(("%d:%s" % (int(zone1_cap), combined)).encode("utf-8")).hexdigest()[:16]
    if memory is not None and hasattr(memory, "get_var"):
        cached_pair = memory.get_var("_mmu_zone1_frozen")
        if isinstance(cached_pair, dict) and cached_pair.get("sig") == sig and isinstance(cached_pair.get("text"), str):
            return cached_system(cached_pair["text"])

    text_budget = max(1200, int(zone1_cap) - int(tool_tokens))
    trimmed = _truncate_to_token_cap(combined, text_budget, model_id=model_id, calibrator=calibrator)
    if memory is not None and hasattr(memory, "set_var"):
        memory.set_var("_mmu_zone1_frozen", {"sig": sig, "text": trimmed}, desc="Frozen Zone 1 system prompt")
    return cached_system(trimmed)


def _build_zone2_pair(memory, contract_or_rules, zone2_cap, model_id=None, calibrator=None):
    """Build or reuse the epoch-pinned Zone 2 ``(user, assistant)`` context pair."""
    frozen = memory.get_var("_mmu_zone2_frozen")
    if not frozen:
        sections = []
        if isinstance(contract_or_rules, dict):
            sections.append(json.dumps(contract_or_rules, indent=2, sort_keys=True))
        elif contract_or_rules:
            sections.append(str(contract_or_rules).strip())

        beliefs = _collect_pinned_beliefs(memory)
        if beliefs:
            sections.append(beliefs)

        raw_body = "\n\n".join(part for part in sections if part).strip()
        if not raw_body:
            return []
        trimmed = _truncate_to_token_cap(raw_body, zone2_cap - 16, model_id=model_id, calibrator=calibrator)
        frozen = "<epoch_context>\n%s\n</epoch_context>" % trimmed
        memory.set_var("_mmu_zone2_frozen", frozen, desc="Epoch-pinned Zone 2 snapshot")

    return [
        cached_message("user", frozen),
        {"role": "assistant", "content": "Epoch context pinned."},
    ]


def _snip_single_message_text(content, role, artifact_store, side_chars):
    """Middle-out snip one aged message body and persist full text as ``msg_<sha12>.txt``."""
    total_chars = len(content)
    if total_chars <= (side_chars * 2 + 180):
        return content

    if artifact_store is not None:
        rec = artifact_store.put(
            content,
            kind="message_archive",
            prefix="msg",
            ext=".txt",
            summary="Archived %s message (%d lines)" % (role, len(content.splitlines())),
            source="zone3_%s" % role,
        )
        art_id = rec["artifact_id"]
    else:
        digest = hashlib.sha256(content.encode("utf-8")).hexdigest()[:12]
        art_id = "msg_%s" % digest

    head_end = side_chars
    nl_head = content.rfind("\n", int(side_chars * 0.6), side_chars + 80)
    if nl_head != -1:
        head_end = nl_head

    tail_start = max(head_end, total_chars - side_chars)
    nl_tail = content.find("\n", max(head_end, tail_start - 80), min(total_chars, tail_start + int(side_chars * 0.4)))
    if nl_tail != -1 and nl_tail + 1 < total_chars:
        tail_start = nl_tail + 1

    snipped_chars = max(0, tail_start - head_end)
    if snipped_chars < 120:
        return content

    snipped_lines = content[head_end:tail_start].count("\n") + 1
    total_lines = len(content.splitlines())
    marker = (
        "\n[... %d chars / %d lines snipped -> artifact_id=%r (%d total lines); "
        "call read_slice(artifact_id=%r, start_line=1, end_line=%d) to unpack ...]\n"
        % (snipped_chars, snipped_lines, art_id, total_lines, art_id, min(120, max(1, total_lines)))
    )
    return content[:head_end].rstrip() + marker + content[tail_start:].lstrip("\n")


def _project_zone3_messages(
    memory,
    preserve_intra_turn_reasoning=True,
    config=None,
    artifact_store=None,
    model_id=None,
    calibrator=None,
):
    """Project active Zone 3 messages with Stage 2 Batched Middle-Out Snipping on aged turns.

    Computing ``frontier`` as a deterministic multiple of ``snip_batch_messages`` (default 6)
    while leaving at least ``snip_keep_recent_messages`` (default 8) untouched guarantees:
      1. Every aged ``user``, ``assistant``, and ``tool`` message above ``600`` tokens is
         compressed to ``~250`` head + ``msg_<sha12>`` marker + ``~250`` tail tokens.
      2. The snipping frontier advances only once every 6 messages, keeping prefix bytes 100%
         identical across all intermediate turns for high provider KV-cache hit rates.
    """
    cfg = config or DEFAULT_CONFIG
    cal = calibrator or default_calibrator()
    all_msgs = memory.get_llm_msgs(format="openai")
    start_idx = int(memory.get_var("_mmu_zone3_start_idx") or 0)
    active = [copy.deepcopy(m) for m in all_msgs[start_idx:]]

    # V5b prefix-cache immutability law: NEVER condition historical assistant message
    # fields on ``last_user_idx``. Toggling ``reasoning`` when a mid-run user nudge
    # (green closure, ceiling recovery, no-draft re-entry, or warm repair) enters
    # ``MEMORY`` retroactively mutates Turn 1's wire bytes (and server-side Qwen Jinja
    # ``<think>`` rendering), collapsing KV cache back to Zone 1 (~2.1k tokens).
    # Stripping ``reasoning`` / ``reasoning_content`` uniformly from all projected
    # Zone 3 assistant turns keeps prompt growth lean and 100% prefix-immutable.
    strip_reasoning = bool(cfg.get("strip_historical_reasoning", True)) or (not preserve_intra_turn_reasoning)
    if strip_reasoning:
        for msg in active:
            if msg.get("role") == "assistant":
                msg.pop("reasoning", None)
                msg.pop("reasoning_content", None)

    snipped_count = 0
    if not bool(cfg.get("append_only_zone3", True)):
        keep_recent = max(2, int(cfg.get("snip_keep_recent_messages", 8)))
        batch_size = max(1, int(cfg.get("snip_batch_messages", 6)))
        threshold_tokens = max(200, int(cfg.get("history_snip_threshold_tokens", 600)))
        side_tokens = max(80, int(cfg.get("history_snip_side_tokens", 250)))
        side_chars = max(200, int(side_tokens * cal.ratio_for(model_id)))

        raw_cutoff = max(0, len(active) - keep_recent)
        frontier = (raw_cutoff // batch_size) * batch_size

        for idx in range(0, frontier):
            msg = active[idx]
            role = msg.get("role")
            content = msg.get("content")
            if role not in ("user", "assistant", "tool") or not isinstance(content, str):
                continue
            if _SNIP_MARKER_TOKEN in content:
                continue
            if cal.estimate_text(content, model_id=model_id) <= threshold_tokens:
                continue
            updated = _snip_single_message_text(
                content=content,
                role=role,
                artifact_store=artifact_store,
                side_chars=side_chars,
            )
            if updated != content:
                msg["content"] = updated
                snipped_count += 1

    projected = []
    checkpoint = memory.get_var("_mmu_epoch_checkpoint")
    epoch = int(memory.get_var("_mmu_epoch") or 1)
    if checkpoint and epoch > 1:
        chk_body = "<epoch_checkpoint epoch=\"%d\">\n%s\n</epoch_checkpoint>" % (
            epoch - 1,
            json.dumps(checkpoint, indent=2, sort_keys=True),
        )
        projected.append({"role": "user", "content": chk_body})
        projected.append({"role": "assistant", "content": "Checkpoint restored. Continuing from open frontier."})

    projected.extend(active)
    return projected, snipped_count


def _zone4_budget_due(runtime_tail, used_tokens, cap_tokens, config):
    """Return True when budget usage >= lazy_ratio, steps are scarce, or a gate/phase notice exists."""
    tail = dict(runtime_tail or {})
    if tail.get("gate_notice") or tail.get("phase_notice"):
        return True
    step = int(tail.get("current_step") or 1)
    max_steps = int(tail.get("max_steps") or 24)
    remaining_steps = max(0, max_steps - step + 1)
    step_trigger = 3 if bool((config or {}).get("append_only_zone3", True)) else 5
    if remaining_steps <= step_trigger:
        return True
    lazy_ratio = float((config or {}).get("zone4_lazy_ratio", 0.85))
    if cap_tokens > 0 and float(used_tokens) >= (lazy_ratio * float(cap_tokens)):
        return True
    return False


def _should_emit_zone4_tail(runtime_tail, used_tokens, cap_tokens, config):
    """Return True when ``mode_notice`` is present or budget/step/gate notices are due."""
    tail = dict(runtime_tail or {})
    if tail.get("mode_notice"):
        return True
    return _zone4_budget_due(runtime_tail, used_tokens, cap_tokens, config)


def _build_zone4_tail_text(runtime_tail, used_tokens, cap_tokens, epoch, zone4_cap, config=None, model_id=None, calibrator=None):
    """Render the uncached Zone 4 mode notice, live spec, DAG status, and ``X / 50,000`` budget tail."""
    if not _should_emit_zone4_tail(runtime_tail, used_tokens, cap_tokens, config):
        return ""

    tail = dict(runtime_tail or {})
    lines = []

    mode_notice = tail.get("mode_notice")
    if mode_notice:
        lines.append(str(mode_notice))

    if _zone4_budget_due(runtime_tail, used_tokens, cap_tokens, config):
        if lines:
            lines.append("")
        spec_items = tail.get("spec_accumulator") or []
        if spec_items:
            lines.append("Active Spec Constraints:")
            for item in spec_items[-8:]:
                lines.append("- %s" % str(item))

        dag_summary = tail.get("dag_summary")
        if dag_summary:
            lines.append("Work Graph: %s" % str(dag_summary))

        step = int(tail.get("current_step") or 1)
        max_steps = int(tail.get("max_steps") or 24)
        remaining_steps = max(0, max_steps - step + 1)
        lines.append(
            "[MMU: %d / %d tokens | Epoch %d | Remaining steps: %d/%d]"
            % (used_tokens, cap_tokens, epoch, remaining_steps, max_steps)
        )
        if remaining_steps <= 3:
            lines.append(
                "[Wrap-Up Cue: <=3 steps remain. Finish verification or return a concise synthesis with explicit uncertainties now.]"
            )

        phase_note = tail.get("phase_notice")
        if phase_note:
            lines.append(str(phase_note))

        extra_note = tail.get("gate_notice")
        if extra_note:
            lines.append(str(extra_note))

    joined = "<live_tail>\n%s\n</live_tail>" % "\n".join(lines)
    return _truncate_to_token_cap(joined, zone4_cap, model_id=model_id, calibrator=calibrator)


def _attach_zone4_tail(messages, tail_text):
    """Append ``tail_text`` as a standalone trailing user message without mutating Zone 3 bytes."""
    if not tail_text:
        return [copy.deepcopy(m) for m in messages]
    out = [copy.deepcopy(m) for m in messages]
    out.append({"role": "user", "content": tail_text})
    return out


def prepare_wire_messages(messages, service="openai"):
    """Transform ThoughtFlow ``cache=True`` markers into provider-clean wire messages."""
    wire = []
    for msg in messages or []:
        transformed = _transform_message_for_provider(msg, service)
        transformed.pop("cache", None)
        wire.append(transformed)
    return wire


def compile_four_zone_frame(
    memory,
    role_spec,
    contract_or_rules=None,
    runtime_tail=None,
    config=None,
    tool_schemas=None,
    idle_seconds=0.0,
    llm=None,
    epochs_dir=None,
    vector_index=None,
    artifact_store=None,
    agent_id="agent",
    model_id=None,
    calibrator=None,
):
    """Compile a provider-ready Four-Zone message list strictly inside the 50k cap.

    Returns:
        tuple: ``(compiled_messages, sorted_tools, telemetry_dict)``.
    """
    cfg = config or DEFAULT_CONFIG
    cal = calibrator or default_calibrator()
    budgets = scaled_budgets(cfg)

    sorted_tools = sort_tool_schemas(tool_schemas or (role_spec or {}).get("tool_schemas") or [])
    tool_tokens = cal.estimate_tools(sorted_tools, model_id=model_id)
    zone1_msg = _build_zone1_system(
        role_spec,
        zone1_cap=budgets["zone1_cap"],
        tool_tokens=tool_tokens,
        model_id=model_id,
        calibrator=cal,
        memory=memory,
    )
    zone1_tokens = tool_tokens + cal.estimate_message(zone1_msg, model_id=model_id)

    zone2_msgs = _build_zone2_pair(
        memory,
        contract_or_rules=contract_or_rules,
        zone2_cap=budgets["zone2_cap"],
        model_id=model_id,
        calibrator=cal,
    )
    zone2_tokens = cal.estimate_messages(zone2_msgs, model_id=model_id)

    preserve_reasoning = bool(cfg.get("preserve_intra_turn_reasoning", True))
    zone3_msgs, snipped_count = _project_zone3_messages(
        memory,
        preserve_intra_turn_reasoning=preserve_reasoning,
        config=cfg,
        artifact_store=artifact_store,
        model_id=model_id,
        calibrator=cal,
    )
    zone3_tokens = cal.estimate_messages(zone3_msgs, model_id=model_id)

    provisional_total = zone1_tokens + zone2_tokens + zone3_tokens + budgets["zone4_cap"]
    gov = govern_context_epoch(
        agent_memory=memory,
        projected_tokens=provisional_total,
        idle_seconds=idle_seconds,
        config=cfg,
        llm=llm,
        epochs_dir=epochs_dir,
        vector_index=vector_index,
        agent_id=agent_id,
        model_id=model_id,
        calibrator=cal,
    )

    if gov["decision"] != "warm_append":
        zone2_msgs = _build_zone2_pair(
            memory,
            contract_or_rules=contract_or_rules,
            zone2_cap=budgets["zone2_cap"],
            model_id=model_id,
            calibrator=cal,
        )
        zone2_tokens = cal.estimate_messages(zone2_msgs, model_id=model_id)
        zone3_msgs, snipped_count = _project_zone3_messages(
            memory,
            preserve_intra_turn_reasoning=preserve_reasoning,
            config=cfg,
            artifact_store=artifact_store,
            model_id=model_id,
            calibrator=cal,
        )
        zone3_tokens = cal.estimate_messages(zone3_msgs, model_id=model_id)

    max_zone3 = max(256, budgets["prompt_hard_cap"] - zone1_tokens - zone2_tokens - budgets["zone4_cap"])
    while len(zone3_msgs) > 2 and zone3_tokens > max_zone3:
        first_role = zone3_msgs[0].get("role")
        if first_role == "assistant" and zone3_msgs[0].get("tool_calls"):
            zone3_msgs.pop(0)
            while zone3_msgs and zone3_msgs[0].get("role") == "tool":
                zone3_msgs.pop(0)
        else:
            zone3_msgs.pop(0)
        zone3_tokens = cal.estimate_messages(zone3_msgs, model_id=model_id)

    epoch = int(memory.get_var("_mmu_epoch") or 1)
    pre_tail_tokens = zone1_tokens + zone2_tokens + zone3_tokens
    zone4_text = _build_zone4_tail_text(
        runtime_tail=runtime_tail,
        used_tokens=pre_tail_tokens,
        cap_tokens=budgets["cap"],
        epoch=epoch,
        zone4_cap=budgets["zone4_cap"],
        config=cfg,
        model_id=model_id,
        calibrator=cal,
    )
    zone4_tokens = cal.estimate_text(zone4_text, model_id=model_id) if zone4_text else 0

    assembled = [zone1_msg] + zone2_msgs + zone3_msgs
    final_messages = _attach_zone4_tail(assembled, zone4_text)
    total_prompt_tokens = zone1_tokens + zone2_tokens + zone3_tokens + zone4_tokens

    telemetry = {
        "agent_id": agent_id,
        "role": (role_spec or {}).get("role") or "agent",
        "hop": int((role_spec or {}).get("hop") or 0),
        "epoch": epoch,
        "epoch_decision": gov["decision"],
        "zone1_tokens": zone1_tokens,
        "zone2_tokens": zone2_tokens,
        "zone3_tokens": zone3_tokens,
        "zone4_tokens": zone4_tokens,
        "zone3_snipped_messages": snipped_count,
        "prompt_tokens_est": total_prompt_tokens,
        "reply_reserve_tokens": budgets["reply_reserve"],
        "cap_tokens": budgets["cap"],
        "soft_watermark_tokens": budgets["soft_watermark"],
    }
    return final_messages, sorted_tools, telemetry
