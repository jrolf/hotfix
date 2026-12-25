"""``MMUAgent``: ``thoughtflow.AGENT`` wired to the 4-Zone Context MMU, Dual-Axis Stage Clock, and Parallel Tool Execution.

Hotfix V5 unifies interactive and benchmark execution physics:
  - Byte-frozen Zone 1 tool schemas per specialist (zero mid-run schema mutation or tool hiding).
  - Intra-turn concurrent execution of ``concurrent_safe`` read-only tool batches and coalesced
    multi-call ``delegate_task`` waves, committing results to ``MEMORY`` in deterministic call order.
  - Dual-axis stage budgets (wall deadline + stage token ceiling) reserving 12% of both axes
    for pre-stop verification and warm repair.
  - 150s streaming stall watchdog preserving partial streamed text on timeout without
    downgrading reasoning effort on mathematical or algorithmic tasks.
  - Non-mutating Zone 4 pacing reminders and Green Closure after the last file edit.
"""

from concurrent.futures import ThreadPoolExecutor
import hashlib
import json
import os
import re
import threading
import time

from thoughtflow import AGENT

from hotfix_harness.config import eval_enforced, scaled_budgets, token_budget_exhausted, trial_tokens_used
from hotfix_harness.llm_factory import (
    CallCeilingExceeded,
    StageDeadlineReached,
    TurnCancelled,
    ceiling_policy_from_config,
    price_usage,
    reduced_thinking_params,
    v8e_output_ceiling,
)
from hotfix_harness.mmu.compiler import compile_four_zone_frame, prepare_wire_messages
from hotfix_harness.speech import SpeechGate, scrub
from hotfix_harness.mmu.epoch import run_epoch_rollover
from hotfix_harness.mmu.tokens import default_calibrator
from hotfix_harness.roles.draft_gate import (
    BATCHING_REMINDER_NOTICE,
    ARTIFACT_FLOOR_NOTICE,
    NO_DRAFT_REENTRY_NOTICE,
    artifact_floor_due,
    v8a_floors_enabled,
    PACING_REMINDER_NOTICE,
    check_executor_draft_gate,
    should_emit_pacing_reminder,
)
from hotfix_harness.roles.lane_a_close import is_behavioral_entry
from hotfix_harness.roles.phase_governor import evaluate_phase_governor
from hotfix_harness.sovereignty.redact import redact_object
from hotfix_harness.relpath import normalize_rel_path


# Live steering while specialists run (interactive Hop 0 only; see ``MMUAgent._run_listening``).
# The strategist thread polls for a steer this often while a tool batch runs on a worker.
STEER_POLL_SECONDS = 0.25
# Output ceiling for one side reply: a decision line and a few sentences, with headroom
# for models that think before answering. Never raises a smaller configured ceiling.
STEER_REPLY_MAX_TOKENS = 2048
_STEER_DECISION_RE = re.compile(r"^\s*DECISION:\s*(continue|recall)\b[^\n]*\n?", re.IGNORECASE)
# Shown (and recorded) when the side call fails, so a steer is never silently dropped:
# the steering record still delivers it before the strategist's next call.
STEER_REPLY_FALLBACK = "Got it. I could not answer right away; I will act on this as soon as the specialists report back."


def split_steer_decision(text):
    """Split a side reply into ``(decision, reply_text)``.

    The side reply is asked to open with ``DECISION: continue`` or ``DECISION: recall``.
    Anything else (no line, a typo, an unknown word) means ``continue``, the safe default,
    and the text is returned whole. Examples:

        split_steer_decision("DECISION: recall\\nStopping the scout.") -> ("recall", "Stopping the scout.")
        split_steer_decision("Sure, noted.") -> ("continue", "Sure, noted.")
    """
    raw = str(text or "")
    match = _STEER_DECISION_RE.match(raw)
    if match is None:
        return "continue", raw.strip()
    return match.group(1).lower(), raw[match.end():].strip()


def build_steer_instruction(steers, can_recall):
    """Return the user message that asks the strategist for a side reply to ``steers``.

    ``can_recall`` is False when no specialist is running (a plain read-only tool batch),
    so only ``continue`` is offered.
    """
    lines = ["[Live steering - the person wrote this while your work is still running]"]
    for steer in steers:
        lines.append(str(steer))
    lines.append("")
    lines.append("Answer the person now, while the work keeps running. Do not call any tools.")
    if can_recall:
        lines.append('Start with exactly one line: "DECISION: continue" or "DECISION: recall".')
        lines.append("- continue: the running specialists' work is still useful; you will apply the steer when they report back.")
        lines.append("- recall: the steer makes the running work wrong or unwanted; the specialists are stopped now and you replan right after.")
    else:
        lines.append('Start with exactly one line: "DECISION: continue".')
    lines.append("Then write two to four plain sentences to the person: acknowledge the steer and say what happens next.")
    return "\n".join(lines)


def format_steering_record(exchange):
    """Return the user-message text that records one side exchange for the strategist's next call."""
    lines = ["[Live steering while your work was running]"]
    for steer in exchange["steers"]:
        lines.append('The person said: "%s"' % steer)
    lines.append('You replied at the time: "%s"' % exchange["reply"])
    if exchange["decision"] == "recall":
        lines.append("You recalled the running specialists before they finished. Replan now with the person's steer.")
    else:
        lines.append("The work kept running and has now reported back. Apply the person's steer from here.")
    return "\n".join(lines)


READONLY_CONCURRENT_TOOLS = frozenset({
    "read_slice",
    "unpack_context",
    "grep",
    "ast_search",
    "find",
    "ls",
    "repo_map",
    "repo_outline",
    "web_fetch",
    "web_search",
    "search_artifact",
    "inspect_artifact",
    "introspect_self",
    "lookup_trace",
    "git_diff",
    "mcp_list",
    "mcp_status",
    "mcp_search_tools",
})

_VERIFICATION_MARKERS = (
    "pytest",
    "unittest",
    "verify_spec",
    "test_",
    "_test.py",
    "cargo test",
    "go test",
    "npm test",
    "vitest",
    "jest",
    "assert ",
    "run_checks",
    "ctest",
    "mvn test",
    "gradle test",
    "rspec",
    "phpunit",
)

_TB_EXEC_READONLY_CMDS = (
    "ls",
    "pwd",
    "cat",
    "head",
    "tail",
    "find",
    "grep",
    "rg",
    "which",
    "env",
    "ps",
    "stat",
    "whoami",
    "uname",
    "id",
)

# Command prefixes that execute code, so a zero exit after the last edit is real evidence.
# Matched after stripping a leading ``./tb_exec`` so container checks count too.
_CODE_RUNNER_PREFIXES = (
    "python",
    "python3",
    "node",
    "go ",
    "cargo ",
    "npm ",
    "npx ",
    "make",
    "bash ",
    "sh ",
    "ruby ",
    "java ",
    "mvn ",
    "gradle ",
    "dotnet ",
    "php ",
    "rscript",
)

_EXIT_CODE_RE = re.compile(r"\[exit_code=(-?\d+)\]")
_ERROR_CODE_TAG_RE = re.compile(r"\[([A-Z][A-Z0-9_]{3,36})\]")

# V7c C2: pure lookups whose answer cannot change until the tree changes. An exact repeat of
# one of these within a turn is answered from the shared memo (docs/HOTFIX_V7C_MASTER_PLAN.md).
SEARCH_MEMO_TOOLS = frozenset({"grep", "find", "ls", "ast_search", "repo_map", "repo_outline", "read_slice"})
# Tools that open one file. Their path argument feeds the dwell stall (C4) and the draft nudge (C6).
READ_PATH_TOOLS = frozenset({"read_slice", "read"})
SEARCH_MEMO_MAX_ENTRIES = 400

# V7c C3 / C4 / B4: one-time Zone 4 notices. Each is emitted at most once per agent, through
# the same ``gate_notice`` channel as the V5 pacing reminder, so Zone 1 stays byte-frozen.
SCOUT_SATURATION_NOTICE = (
    "Scout saturation: your last %d calls surfaced no new file path. Stop searching and return "
    "your structured map now from what you already have (tagged spans as path:start-end, "
    "evidence pointers, and test_command if known)."
)
POST_GREEN_NOTICE = (
    "Post-green fuse: a passing check already followed your last edit, and you have made %d "
    "more non-mutating calls since. The work is verified. Write your final summary now instead "
    "of probing further."
)
MISSED_PARALLELISM_NOTICE = (
    "Missed parallelism: your last two delegations each sent one read-only specialist, one "
    "after the other (%.0fs and %.0fs). Independent read-only contracts listed together in one "
    "delegate_task call run in parallel; that order cost about %.0fs. Before the next "
    "delegation, ask whether the remaining work splits into 3-5 non-overlapping pieces."
)

# V7c C4: refusal codes whose repetition on the same target is a closed route, not bad luck.
REPEATABLE_REFUSAL_CODES = frozenset({
    "PROTECTED_TEST_DENIED",
    "LEASE_DENIED",
    "RECON_REDIRECT",
    "DRAFT_GATE_LOCKED",
    "EXCLUDED_PATH",
    "POLICY_DENIED",
    "MODE_READ_ONLY",
})

# Specialist roles that never mutate source; one of these alone in a delegation is the
# serial pattern the missed-parallelism note watches for.
READ_ONLY_ROLES = frozenset({"scout", "researcher", "architect", "verifier"})

# File-like tokens at the start of tool result lines (``src/app.py:12:...``, ``pkg/mod.py``).
# Used only to judge whether a scout's call surfaced anything new.
_RESULT_PATH_RE = re.compile(r"(?m)^\s*([\w@~][\w./@~-]*\.[A-Za-z0-9]{1,8})(?=[:\s-]|$)")
_EXTERNAL_URL_RE = re.compile(
    r"https?://(?!(?:127\.0\.0\.1|localhost|0\.0\.0\.0|\[::1\]|main:|api:|event-feed:|customer:|postgres|mysql|redis|example\.com|www\.example\.com|httpbin\.org))([A-Za-z0-9._-]+)",
    re.IGNORECASE,
)
_NETWORK_CMD_VERB_RE = re.compile(
    r"\b(?:curl|wget|urllib\.request|requests\.(?:get|post|head)|httpx|git\s+(?:clone|fetch|pull|ls-remote)|pip3?\s+(?:install|download)|npm\s+install|cargo\s+(?:add|fetch))\b",
    re.IGNORECASE,
)
_LEADING_CD_RE = re.compile(r"^\s*cd\s+(?:\"([^\"]+)\"|'([^']+)'|([^\s;&|]+))\s*(?:&&|;)\s*(.+)$", re.DOTALL)
_SCRATCH_BASENAME_PREFIXES = ("_scratch", "scratch_", "repro_", "tmp_")


def strip_noop_leading_cd(command_text, cwd=None):
    """Strip a redundant leading ``cd <cwd> &&`` or ``cd . &&`` prefix from ``command_text``."""
    raw = str(command_text or "")
    match = _LEADING_CD_RE.match(raw)
    if not match:
        return raw
    target = match.group(1) or match.group(2) or match.group(3) or ""
    rest = match.group(4) or ""
    if not target or not rest.strip():
        return raw
    if target in (".", "./"):
        return rest
    if cwd:
        try:
            cwd_real = os.path.realpath(os.path.abspath(cwd))
            cand_real = os.path.realpath(
                os.path.abspath(os.path.expanduser(target))
                if os.path.isabs(os.path.expanduser(target))
                else os.path.join(cwd_real, target)
            )
            if cand_real == cwd_real:
                return rest
        except OSError:
            pass
    return raw


def extract_tool_error_code(result_text):
    """Extract a canonical harness error code (e.g. ``RECON_REDIRECT``) from ``result_text``."""
    head = str(result_text or "")[:320]
    match = _ERROR_CODE_TAG_RE.search(head)
    if match:
        code = match.group(1)
        if code in (
            "RECON_REDIRECT",
            "DRAFT_GATE_LOCKED",
            "LEASE_DENIED",
            "CALIBRATION_REFUSED",
            "MEMORY_WATCHDOG",
            "PROTECTED_TEST_DENIED",
            "POLICY_DENIED",
            "HOOK_DENIED",
            "MODE_READ_ONLY",
            "EXCLUDED_PATH",
        ):
            return code
    if "outside this specialist's allowed_paths lease" in head:
        return "LEASE_DENIED"
    if "protected baseline test file" in head:
        return "PROTECTED_TEST_DENIED"
    return ""


def detect_network_attempt(tool_name, active_args):
    """Return True when a tool call attempts to fetch from an external network host."""
    tname = str(tool_name or "").lower()
    if tname in ("web_fetch", "web_search"):
        return True
    if tname in ("bash_scoped", "run_checks") and isinstance(active_args, dict):
        cmd = str(active_args.get("command") or "")
        if _EXTERNAL_URL_RE.search(cmd) and _NETWORK_CMD_VERB_RE.search(cmd):
            return True
    return False


def summarize_tool_args_for_trace(tool_name, active_args, cwd=None):
    """Return behavior-determining tool arguments in a compact plain dict without file content blobs."""
    if not isinstance(active_args, dict):
        return {}
    tname = str(tool_name or "")
    if tname in ("bash_scoped", "run_checks"):
        cmd_clean = strip_noop_leading_cd(active_args.get("command") or "", cwd=cwd)
        out = {"command": cmd_clean[:400]}
        if active_args.get("timeout") is not None:
            out["timeout"] = active_args.get("timeout")
        return out
    if tname == "grep":
        out = {
            "pattern": str(active_args.get("pattern") or "")[:180],
            "path": str(active_args.get("path") or ".")[:180],
            "mode": str(active_args.get("mode") or "content"),
        }
        for opt_k in ("file_glob", "exclude_glob", "fixed_strings", "case_insensitive", "max_hits"):
            if active_args.get(opt_k) is not None:
                out[opt_k] = active_args.get(opt_k)
        return out
    if tname == "ast_search":
        return {
            "pattern": str(active_args.get("pattern") or "")[:180],
            "path": str(active_args.get("path") or ".")[:180],
            "kind": str(active_args.get("kind") or "any"),
            "lang": str(active_args.get("lang") or ""),
        }
    if tname in ("read_slice", "unpack_context"):
        out = {}
        for k in ("path", "artifact_id", "id", "start_line", "end_line", "limit"):
            if active_args.get(k) is not None:
                out[k] = active_args.get(k)
        return out
    if tname in ("find", "ls", "repo_map", "repo_outline"):
        return {k: active_args[k] for k in ("pattern", "path", "query", "top_k", "max_results") if k in active_args}
    if tname in ("write", "edit"):
        p = str(active_args.get("path") or active_args.get("file_path") or "")[:200]
        if tname == "write":
            return {"path": p, "bytes": len(str(active_args.get("content") or "").encode("utf-8"))}
        edits_val = active_args.get("edits")
        return {"path": p, "edit_count": len(edits_val) if isinstance(edits_val, list) else 1}
    if tname == "delegate_task":
        return {
            "role": str(active_args.get("role") or ""),
            "objective": str(active_args.get("objective") or "")[:200],
            "allowed_paths": list(active_args.get("allowed_paths") or [])[:12],
        }
    out = {}
    for k, v in list(active_args.items())[:8]:
        if isinstance(v, (int, float, bool)) or v is None:
            out[k] = v
        else:
            out[k] = str(v)[:180]
    return out


def _is_scratch_draft_target(path_text):
    """Return True when ``path_text`` names an obvious throwaway scratch script rather than a real draft."""
    base = os.path.basename(str(path_text or "").strip().replace("\\", "/")).lower()
    if not base:
        return True
    return base.startswith(_SCRATCH_BASENAME_PREFIXES)

WRITE_NOW_NOTICE_MUTATING = (
    "Time Check: your previous model call ran past its time ceiling and was abandoned. "
    "Do not re-derive the whole solution from scratch. Write your best current version "
    "to disk now with edit or write, then run one focused verification check."
)

WRITE_NOW_NOTICE_READONLY = (
    "Time Check: your previous model call ran past its time ceiling and was abandoned. "
    "Keep the next step short: take one concrete action, or give your answer now if you "
    "already have enough evidence."
)

GREEN_CLOSURE_NOTICE_TEMPLATE = (
    "Handoff Check: you edited %s but have not run a passing executable check since your "
    "last edit. Write and run one small check now - an existing test, or a short script in "
    "/tmp that calls the code exactly the way the task describes. Fix only what it reveals, "
    "then give your final summary."
)


def is_tool_concurrent_safe(tool_obj, tool_name=""):
    """Return True when ``tool_obj`` is safe to execute concurrently in a read-only worker batch."""
    explicit = getattr(tool_obj, "concurrent_safe", None) if tool_obj is not None else None
    if explicit is not None:
        return bool(explicit)
    name = str(tool_name or getattr(tool_obj, "name", "") or "").strip()
    return name in READONLY_CONCURRENT_TOOLS


def _is_verification_command(command_text):
    """Return True when a shell command appears to run an actual test or verification check.

    Excludes trivial exploratory commands like ``python3 -c "import os; print(os.listdir())"``
    or ``./tb_exec ls`` so they cannot falsely disarm the Post-Edit Self-Test Gate.
    """
    cmd = str(command_text or "").strip().lower()
    if not cmd:
        return False
    return any(marker in cmd for marker in _VERIFICATION_MARKERS)


def _is_executable_check(command_text):
    """Return True when a shell command runs tests or executes code (Green Closure).

    Broader than ``_is_verification_command``: a short ``python3 /tmp/check.py`` or
    ``node -e ...`` that exits 0 after the last edit counts as green. Package installs do
    not count, because they say nothing about the edited code.

    Examples::

        >>> _is_executable_check("python3 /tmp/check_slugify.py")
        True
        >>> _is_executable_check("./tb_exec 'go test ./...'")
        True
        >>> _is_executable_check("cat src/app.py")
        False
        >>> _is_executable_check("pip install requests")
        False
    """
    cmd = str(command_text or "").strip().lower()
    if not cmd or "pip install" in cmd or "npm install" in cmd:
        return False
    if _is_verification_command(cmd):
        return True
    inner = cmd
    if "tb_exec" in inner:
        inner = inner[inner.find("tb_exec") + len("tb_exec"):].strip().lstrip("'\"")
    for prefix in ("cd ", "env "):
        if inner.startswith(prefix) and "&&" in inner:
            inner = inner.split("&&", 1)[1].strip()
    return inner.startswith(_CODE_RUNNER_PREFIXES)


def _tool_exit_code(result_text):
    """Return the ``[exit_code=N]`` value from a shell tool result, or ``None``.

    Searches the head of the result instead of requiring it as a prefix: large outputs are
    wrapped by the observation shaper as ``<offloaded_observation ...>`` with line numbers,
    so a ``startswith("[exit_code=")`` test silently misreads long failing runs as passing.
    """
    head = str(result_text or "")[:600]
    match = _EXIT_CODE_RE.search(head)
    if match is None:
        return None
    return int(match.group(1))


def _is_mutating_tb_exec(command_text):
    """Return True when a ``./tb_exec`` command performs non-read-only work inside a container."""
    cmd = str(command_text or "").strip()
    if "tb_exec" not in cmd:
        return False
    idx = cmd.find("tb_exec")
    after = cmd[idx + len("tb_exec"):].strip()
    if not after:
        return False
    first_tok = after.lstrip("'\"").split()[0].lower() if after.lstrip("'\"").split() else ""
    if first_tok in _TB_EXEC_READONLY_CMDS and ">" not in after and "&&" not in after and ";" not in after:
        return False
    return True


def _build_sticky_user_id(config, epochs_dir, agent_id):
    """Build a stable per-session/per-process sticky KV-cache routing identifier.

    Multi-replica OpenRouter and OpenAI-compatible inference clusters (such as
    ``primeintellect/fp8``) use the ``user`` request field to hash-route turns
    from the same agent onto the same replica while keeping concurrent worker
    processes isolated onto distinct routing keys.
    """
    cfg = config or {}
    explicit_session = str(cfg.get("session_id") or "").strip()
    if explicit_session and explicit_session != "default":
        seed = explicit_session
    elif epochs_dir:
        seed = "%s:%d" % (os.path.abspath(str(epochs_dir)), os.getpid())
    else:
        seed = "pid-%d" % os.getpid()
    tag = hashlib.sha256(seed.encode("utf-8")).hexdigest()[:12]
    return "hfx-%s:%s" % (tag, str(agent_id or "agent"))


def _normalize_raw_call(call):
    """Normalize an assistant tool call dict into ``(call_id, name, arguments, arguments_error)``."""
    call_id = call.get("id")
    name = call.get("name", "")
    arguments = call.get("arguments") or {}
    arg_err = call.get("arguments_error")
    if isinstance(call.get("function"), dict):
        name = call["function"].get("name", "")
        raw = call["function"].get("arguments", "")
        if isinstance(raw, str):
            try:
                arguments = json.loads(raw) if raw.strip() else {}
            except ValueError as exc:
                arguments = {}
                arg_err = str(exc)
        else:
            arguments = raw or {}
    return call_id, name, arguments, arg_err


class GreenCloseReached(Exception):
    """The builder stayed idle after a green check, so the next call is a summary with tools withheld."""


class _MMUChatProxy:
    """Thin proxy around a ThoughtFlow ``LLM`` intercepting ``chat()`` for streaming, stage clocks, and telemetry."""

    def __init__(self, base_llm, mmu_agent):
        self._base = base_llm
        self._agent = mmu_agent

    def __getattr__(self, name):
        return getattr(self._base, name)

    def chat(self, messages, tools=None, params=None, stream=False, cancel=None):
        """Execute ``chat()`` with byte-frozen ``tools``, dual-axis stage guards, and telemetry."""
        agent = self._agent
        if getattr(agent, "_green_close_due", False) and tools is not None:
            raise GreenCloseReached("green close")
        params = agent._apply_output_budget(params)
        cancel_ev = cancel or agent.cancel_event
        use_stream = bool(stream or (agent.stream_events and hasattr(self._base, "chat")))

        prompt_chars = len(json.dumps(messages, ensure_ascii=True)) + len(json.dumps(tools or [], ensure_ascii=True))
        final_msg = None

        # Dual-axis Stage Clock: wall axis.
        stage_left_s = agent.stage_time_left()
        if stage_left_s is not None and stage_left_s <= 0.0:
            agent.last_abort = "deadline"
            raise StageDeadlineReached("Stage deadline reached before the next model call.")

        # Dual-axis Stage Clock: token axis (both per-stage token ceiling and overall 0.96 trial ceiling).
        stage_tok_left = agent.stage_tokens_left()
        if stage_tok_left is not None and stage_tok_left <= 0:
            agent.last_abort = "deadline"
            raise StageDeadlineReached("Stage token reservation reached before the next model call.")

        if token_budget_exhausted(agent.config, stage_token_limit=agent.stage_token_limit):
            agent.last_abort = "deadline"
            raise StageDeadlineReached("Trial token budget reached before the next model call.")

        # After a stall/ceiling abort before the first draft, bound output tokens while preserving
        # reasoning effort on mathematical, scientific, and algorithmic tasks.
        if eval_enforced(agent.config) and agent.role_name == "builder" and not agent.has_draft() and agent.consecutive_ceiling_aborts > 0:
            params = dict(params or {})
            task_hint = str(agent.contract_or_rules or "")
            params.update(reduced_thinking_params(agent.model_spec, agent.config, task_text=task_hint))

        # Zone 1 tool schemas remain strictly byte-frozen; never filter or mutate ``tools``.
        if cancel_ev is not None and cancel_ev.is_set():
            agent.last_abort = "cancelled"
            raise TurnCancelled("Turn cancelled before LLM call.")
        if hasattr(self._base, "bind_cancel_event"):
            self._base.bind_cancel_event(cancel_ev)
        agent._drain_steering_into(messages)
        agent._maybe_inject_interactive_timebox(messages)
        agent.last_partial_stream_text = ""
        call_t0 = time.monotonic()
        try:
            final_msg = self._invoke(messages, tools, params, use_stream, cancel_ev)
        except TurnCancelled:
            agent.note_call_abort("cancelled", time.monotonic() - call_t0)
            raise
        except CallCeilingExceeded:
            agent.note_call_abort("ceiling", time.monotonic() - call_t0)
            raise
        except StageDeadlineReached:
            agent.note_call_abort("deadline", time.monotonic() - call_t0)
            raise
        agent.last_call_elapsed_s = round(time.monotonic() - call_t0, 2)
        agent.consecutive_ceiling_aborts = 0
        agent.last_partial_stream_text = ""
        if agent.listens_for_steering():
            # The exact prompt this call sent: a live-steering side reply reuses it as its
            # prefix (provider prefix cache) instead of recompiling or compacting memory.
            agent.last_wire_frame = {"messages": list(messages), "tools": tools, "params": dict(params or {})}
        return self._finalize(prompt_chars, final_msg)

    def _invoke(self, messages, tools, params, use_stream, cancel_ev, on_text=None):
        """Run one underlying ``chat()`` while buffering streamed chunks for diagnostic recovery.

        ``on_text`` (live-steering side replies only) receives each streamed text delta
        instead of the usual ``message_update`` text event, and reasoning deltas are not
        shown, so the side reply never streams into the turn's main prose or thinking.
        """
        agent = self._agent
        final_msg = None
        stream_chunks = []
        # Interactive Hop 0 speech is the only stream that a person reads as Hotfix.
        # The gate holds a split word so ``honest`` + ``ly`` is judged as one token.
        # Thinking stays raw. Eval and specialists never build a gate.
        spoken_gate = None
        if on_text is None and agent._is_interactive_strategist():
            spoken_gate = SpeechGate()
        if use_stream and callable(agent.emit_event):
            def _handle_stream_ev(ev):
                nonlocal final_msg
                if not isinstance(ev, dict):
                    return
                kind = ev.get("type")
                if on_text is not None:
                    if kind == "text_delta" and ev.get("delta"):
                        on_text(str(ev["delta"]))
                    elif kind == "done":
                        final_msg = ev.get("message")
                    return
                if kind == "text_delta" and ev.get("delta"):
                    stream_chunks.append(str(ev["delta"]))
                    agent.last_partial_stream_text = "".join(stream_chunks)[-1600:]
                    piece = ev["delta"]
                    if spoken_gate is not None:
                        piece = spoken_gate.feed(piece)
                    if piece:
                        agent.emit_event({
                            "type": "message_update",
                            "agent_id": agent.agent_id,
                            "role": agent.role_name,
                            "hop": agent.hop,
                            "delta": piece,
                            "channel": "text",
                        })
                elif kind == "reasoning_delta" and ev.get("delta"):
                    stream_chunks.append(str(ev["delta"]))
                    agent.last_partial_stream_text = "".join(stream_chunks)[-1600:]
                    agent.emit_event({
                        "type": "message_update",
                        "agent_id": agent.agent_id,
                        "role": agent.role_name,
                        "hop": agent.hop,
                        "delta": ev["delta"],
                        "channel": "thinking",
                    })
                elif kind == "done":
                    final_msg = ev.get("message")

            try:
                if hasattr(self._base, "_run_with_deadline"):
                    gen = self._base.chat(
                        messages,
                        tools=tools,
                        params=params,
                        stream=True,
                        cancel=cancel_ev,
                        on_stream_event=_handle_stream_ev,
                    )
                    if isinstance(gen, dict):
                        final_msg = gen
                    elif final_msg is None and hasattr(gen, "__iter__"):
                        for ev in gen:
                            _handle_stream_ev(ev)
                else:
                    gen = self._base.chat(messages, tools=tools, params=params, stream=True, cancel=cancel_ev)
                    if isinstance(gen, dict):
                        final_msg = gen
                    else:
                        for ev in gen:
                            _handle_stream_ev(ev)
            except TypeError:
                final_msg = self._base.chat(messages, tools=tools, params=params)
            finally:
                # The last letters of a reply may still be a held word. Emit them
                # before the call returns, or a trailing ``honestly`` never leaves the gate.
                if spoken_gate is not None and callable(agent.emit_event):
                    tail = spoken_gate.finish()
                    if tail:
                        agent.emit_event({
                            "type": "message_update",
                            "agent_id": agent.agent_id,
                            "role": agent.role_name,
                            "hop": agent.hop,
                            "delta": tail,
                            "channel": "text",
                        })
        else:
            try:
                final_msg = self._base.chat(messages, tools=tools, params=params, cancel=cancel_ev)
            except TypeError:
                final_msg = self._base.chat(messages, tools=tools, params=params)
        return final_msg

    def _finalize(self, prompt_chars, final_msg):
        """Normalize the reply, guard ``length`` truncation, and record telemetry."""
        agent = self._agent
        agent.last_call_ts = time.monotonic()
        if not isinstance(final_msg, dict):
            agent.last_finish_reason = "stop"
            agent.last_had_tool_calls = False
            content = str(final_msg or "")
            if agent._is_interactive_strategist():
                content = scrub(content)
            return {"role": "assistant", "content": content, "tool_calls": [], "finish_reason": "stop", "usage": None}

        agent.last_finish_reason = str(final_msg.get("finish_reason") or "").strip().lower()
        agent.last_had_tool_calls = bool(final_msg.get("tool_calls"))
        # The stored reply is what a resumed session shows, so it has to match the
        # stream. Tool-call arguments are a different field and stay untouched.
        if agent._is_interactive_strategist() and isinstance(final_msg.get("content"), str):
            final_msg = dict(final_msg)
            final_msg["content"] = scrub(final_msg.get("content") or "")

        # Guard against truncated tool calls when finish_reason == 'length'.
        if agent.last_finish_reason == "length" and final_msg.get("tool_calls"):
            guarded_calls = []
            for tc in final_msg["tool_calls"]:
                patched = dict(tc)
                patched["arguments_error"] = "Response hit max_tokens limit; tool arguments may be truncated."
                guarded_calls.append(patched)
            final_msg = dict(final_msg, tool_calls=guarded_calls)

        agent.record_step_telemetry(prompt_chars, final_msg)
        return final_msg


class MMUAgent(AGENT):
    """``thoughtflow.AGENT`` subclass compiling every turn through Hotfix V5's 128k 4-Zone Context MMU."""

    def __init__(
        self,
        llm,
        tools,
        role_spec,
        config,
        contract_or_rules=None,
        runtime_tail_fn=None,
        max_iterations=24,
        name="mmu_agent",
        agent_id="agent",
        model_spec=None,
        epochs_dir=None,
        vector_index=None,
        artifact_store=None,
        calibrator=None,
        emit_event=None,
        cancel_event=None,
        stream_events=False,
        allow=None,
        policy=None,
        budget=None,
        checkpoint=None,
        policy_engine=None,
        hook_bus=None,
        stage_deadline_monotonic=None,
        stage_token_limit=None,
        drain_steering_fn=None,
        gateway=None,
    ):
        sorted_tools = sorted(list(tools or []), key=lambda t: t.name)
        self._frozen_tool_schemas = [t.to_schema() for t in sorted_tools]
        self._tool_lock = threading.Lock()
        self.role_spec = dict(role_spec or {})
        self.role_name = str(self.role_spec.get("role") or name)
        self.hop = int(self.role_spec.get("hop") or 0)
        self.config = dict(config or {})
        self.contract_or_rules = contract_or_rules
        self.runtime_tail_fn = runtime_tail_fn
        self.agent_id = str(agent_id)
        self.model_spec = dict(model_spec or {})
        self.model_id = self.model_spec.get("model") or getattr(llm, "model", None)
        self.epochs_dir = epochs_dir
        self.sticky_user_id = _build_sticky_user_id(self.config, self.epochs_dir, self.agent_id)
        self.vector_index = vector_index
        self.artifact_store = artifact_store
        self.calibrator = calibrator or default_calibrator()
        self.emit_event = emit_event
        self.cancel_event = cancel_event
        self.stream_events = bool(stream_events)
        self.policy_engine = policy_engine
        self.hook_bus = hook_bus
        self.session_start_monotonic = time.monotonic()
        self.mutated_files = set()
        self.container_mutations = 0
        self.consecutive_readonly_steps = 0
        self.consecutive_single_readonly_turns = 0
        self._counted_readonly_this_turn = False
        self._emitted_pacing_reminder = False
        self._emitted_batching_reminder = False
        self._emitted_draft_gate_event = False
        self._emitted_artifact_floor = False
        self.last_edit_step = 0
        self.last_test_exec_step = 0
        self.last_finish_reason = ""
        self.last_had_tool_calls = False
        self._emitted_phase_cues = set()
        self._pending_cot_notice = ""
        self.last_call_ts = None
        self.stage_deadline_monotonic = None
        self.stage_token_limit = None
        self.last_abort = ""
        self.last_call_elapsed_s = None
        self.last_partial_stream_text = ""
        self.ceiling_aborts = 0
        self.consecutive_ceiling_aborts = 0
        self.green_closure_nudges = 0
        self.no_draft_reentries = 0
        self.offered_draft_mode = ""
        self.interactive_timer_start = time.monotonic()
        self._sent_soft_checkin = False
        self._sent_soft_wrapup = False
        self._active_memory = None
        self.drain_steering_fn = drain_steering_fn
        # Live steering while specialists run (interactive Hop 0 only, see
        # ``_run_listening``): the gateway whose cancel event and running-run registry
        # the side reply uses, the last model call's wire frame it reuses as its prompt
        # prefix, and the side exchanges waiting to be recorded before the next call.
        self.gateway = gateway
        self.last_wire_frame = None
        self._steer_exchanges = []
        self.forced_drafts = 0
        self.tool_turns = 0
        self.multi_call_turns = 0
        self.tokens_at_first_edit = None
        self.lease_denied_paths = []
        # V8A tool ledger: ordered plain dicts, one per finished tool call. ``edit_seq`` counts the
        # successful edit/write calls so far, which lets ``lane_a_close`` ask "did a passing run
        # happen after the last edit" without parsing transcripts. Capped so a long session stays small.
        self.tool_ledger = []
        self._edit_seq = 0
        # V8D Latch A fires at most once per agent: a localization stall may invoke Scout,
        # but a second stall in the same hop must not start another Scout.
        self._localization_stall_fired = False
        self.substep_checkpoints = 0
        self._pending_substep_checkpoint = False
        self._last_substep_checkpoint_edit = 0
        # V7c closing discipline and adoption metrics (docs/HOTFIX_V7C_MASTER_PLAN.md C2-C4, B4).
        self._pending_notices = []
        self._emitted_v7c_notices = set()
        self._call_started = {}
        self.memo_hits = 0
        self.seen_result_paths = set()
        self.calls_without_new_path = 0
        self.last_green_step = 0
        self.green_since_last_edit = False
        self.post_green_calls = 0
        self.refusal_counts = {}
        self.refusal_retries = 0
        self.broad_search_answers = 0
        self.calls_before_first_edit = None
        self.first_edit_at_s = None
        self.read_path_counts = {}
        self._green_close_due = False
        self._green_notice_at = None
        self._last_green_behavioral = False
        self._output_calls = 0
        self._output_tokens_seen = 0
        self._output_seconds_seen = 0.0
        self._output_budget_cut = False
        self.finalized_calls = 0
        # Denominators for the per-model rates: search calls (grep/find), memo-eligible lookups
        # (every SEARCH_MEMO_TOOLS call, hits included), and tagged refusals.
        self.search_calls = 0
        self.lookup_calls = 0
        self.refusals = 0
        self._last_single_ro_delegate = None
        self.last_frame_telemetry = {}
        self.telemetry_history = []
        self.stats = {
            "calls": 0,
            "prompt_tokens": 0,
            "completion_tokens": 0,
            "cached_tokens": 0,
            "peak_tokens": 0,
            "cost_usd": 0.0,
        }

        wrapped_llm = _MMUChatProxy(llm, self) if llm is not None else None
        self._chat_proxy = wrapped_llm
        # "auto" lets ThoughtFlow decide from the model's service name, which only knows
        # the OpenAI-dialect services; the native Anthropic, Gemini, and OpenAI Responses
        # adapters declare ``speaks_native_chat`` (``ResilientTimeoutLLM`` forwards it).
        protocol = "native" if getattr(llm, "speaks_native_chat", False) is True else "auto"
        super().__init__(
            llm=wrapped_llm,
            tools=sorted_tools,
            system_prompt="",
            max_iterations=max_iterations,
            name=name,
            allow=allow,
            policy=policy,
            budget=budget,
            checkpoint=checkpoint,
            protocol=protocol,
        )
        self._raw_llm = llm
        if bool(self.config.get("enable_sticky_cache_routing", True)) and self._raw_llm is not None:
            sticky_binder = getattr(self._raw_llm, "bind_sticky_user", None)
            if callable(sticky_binder):
                sticky_binder(self.sticky_user_id)
        self.set_stage_deadline(stage_deadline_monotonic, token_limit=stage_token_limit)

    def has_draft(self):
        """Return True once this agent has written at least one file (host or container)."""
        return bool(self.mutated_files) or self.container_mutations > 0

    def set_stage_deadline(self, deadline_monotonic, token_limit=None):
        """Bind wall and token stage limits and forward the wall deadline to the wrapped LLM."""
        self.stage_deadline_monotonic = float(deadline_monotonic) if deadline_monotonic is not None else None
        self.stage_token_limit = int(token_limit) if (token_limit is not None and int(token_limit) > 0) else None
        binder = getattr(self._raw_llm, "bind_stage", None) if self._raw_llm is not None else None
        if callable(binder):
            self._raw_llm.bind_stage(
                deadline_monotonic=self.stage_deadline_monotonic,
                has_draft_fn=self.has_draft,
                ceiling_policy=ceiling_policy_from_config(self.config),
                prior_aborts_fn=lambda: self.consecutive_ceiling_aborts,
            )

    def stage_time_left(self):
        """Return seconds before the stage deadline, or ``None`` when no deadline is bound."""
        if self.stage_deadline_monotonic is None:
            return None
        return self.stage_deadline_monotonic - time.monotonic()

    def stage_tokens_left(self):
        """Return tokens remaining before ``stage_token_limit``, or ``None`` when unbounded."""
        if self.stage_token_limit is None:
            return None
        own_total = int(self.stats["prompt_tokens"]) + int(self.stats["completion_tokens"])
        used = trial_tokens_used(self.config, own_total)
        return self.stage_token_limit - used

    def note_call_abort(self, kind, elapsed_s):
        """Record an abandoned model call and emit a ``hotfix_ceiling_abort`` event."""
        self.last_abort = kind
        if kind == "ceiling":
            self.ceiling_aborts += 1
            self.consecutive_ceiling_aborts += 1
        ceiling_s = getattr(self._raw_llm, "last_call_ceiling_s", None) if self._raw_llm is not None else None
        if callable(self.emit_event):
            self.emit_event({
                "type": "hotfix_ceiling_abort",
                "agent_id": self.agent_id,
                "role": self.role_name,
                "hop": self.hop,
                "kind": kind,
                "elapsed_s": round(float(elapsed_s), 2),
                "ceiling_s": ceiling_s,
                "has_draft": self.has_draft(),
            })

    def _stage_elapsed_fraction(self):
        """Return the share of this agent's stage already used, or ``None`` with no stage deadline.

        ``(now - session_start) / (stage_deadline - session_start)``: 0.0 when the agent starts,
        1.0 at the deadline. Feeds the V8A artifact floor.
        """
        if self.stage_deadline_monotonic is None:
            return None
        span = self.stage_deadline_monotonic - self.session_start_monotonic
        if span <= 0:
            return None
        return (time.monotonic() - self.session_start_monotonic) / span

    def _native_messages(self, memory):
        """Compile Zones 1-4 within ``per_agent_context_cap_tokens`` with byte-frozen Zone 1 schemas."""
        self._counted_readonly_this_turn = False
        idle_seconds = 0.0
        if self.last_call_ts is not None:
            idle_seconds = max(0.0, time.monotonic() - self.last_call_ts)

        tail = {"current_step": max(1, self.iteration_count), "max_steps": self.max_iterations}
        # Latch A runs before the prompt is compiled so the advisory map, if Scout returns
        # one, is already in the pending Zone 4 notices for this call.
        self._maybe_fire_localization_stall()
        if callable(self.runtime_tail_fn):
            extra_tail = self.runtime_tail_fn(self, memory)
            if isinstance(extra_tail, dict):
                tail.update(extra_tail)

        own_tokens = int(self.stats["prompt_tokens"]) + int(self.stats["completion_tokens"])
        gov_state = {
            "turn": max(1, self.iteration_count),
            "elapsed_s": max(0.0, time.monotonic() - self.session_start_monotonic),
            "total_tokens": trial_tokens_used(self.config, own_tokens),
            "mutated_files": len(self.mutated_files) + self.container_mutations,
            "emitted_cues": self._emitted_phase_cues,
        }
        gov_decision = evaluate_phase_governor(gov_state, self.config)
        if gov_decision.get("cue"):
            self._emitted_phase_cues.add(gov_decision["cue"])
            tail["phase_notice"] = gov_decision["notice"]

        # Non-mutating V5 pacing reminder in Zone 4 after >=14 read-only steps and >45% budget.
        pressure = self._current_budget_pressure()
        if should_emit_pacing_reminder(
            self.config,
            self.role_name,
            self.has_draft(),
            self.consecutive_readonly_steps,
            pressure,
            already_emitted=self._emitted_pacing_reminder,
        ):
            self._emitted_pacing_reminder = True
            existing_gate = str(tail.get("gate_notice") or "").strip()
            tail["gate_notice"] = (existing_gate + "\n" + PACING_REMINDER_NOTICE).strip()
            if callable(self.emit_event):
                self.emit_event({
                    "type": "hotfix_pacing_reminder",
                    "agent_id": self.agent_id,
                    "role": self.role_name,
                    "hop": self.hop,
                    "readonly_steps": self.consecutive_readonly_steps,
                    "pressure": round(pressure, 4),
                })

        # V8A artifact floor (both profiles): a builder that spent most of its stage with no
        # file written is told once to write its best solution now, or to say none is needed.
        fraction = self._stage_elapsed_fraction()
        if artifact_floor_due(self.config, self.role_name, self.has_draft(), fraction, self._emitted_artifact_floor):
            self._emitted_artifact_floor = True
            existing_gate = str(tail.get("gate_notice") or "").strip()
            tail["gate_notice"] = (existing_gate + "\n" + ARTIFACT_FLOOR_NOTICE).strip()
            if callable(self.emit_event):
                self.emit_event({
                    "type": "hotfix_v8a_artifact_floor",
                    "agent_id": self.agent_id,
                    "role": self.role_name,
                    "hop": self.hop,
                    "elapsed_fraction": round(float(fraction), 4),
                })

        tok_budget = self.config.get("trial_token_budget")
        clamp_ratio = float(self.config.get("hard_clamp_budget_ratio", 0.95))
        if (
            "HARD_WRAP_UP" in self._emitted_phase_cues
            and tok_budget is not None
            and int(tok_budget) > 0
            and gov_state["total_tokens"] >= int(float(tok_budget) * clamp_ratio)
        ):
            self.max_iterations = min(self.max_iterations, max(1, self.iteration_count))

        if self._pending_cot_notice:
            existing_gate = str(tail.get("gate_notice") or "").strip()
            tail["gate_notice"] = (
                (existing_gate + "\n" + self._pending_cot_notice).strip()
                if existing_gate
                else self._pending_cot_notice
            )
            self._pending_cot_notice = ""

        self._drain_background_advice()
        self._maybe_queue_draft_nudge(fraction)

        # V7c one-time notices (saturation, post-green, missed parallelism) ride the same
        # gate_notice channel, so they reach the model in Zone 4 without touching Zone 1.
        with self._tool_lock:
            v7c_notices = list(self._pending_notices)
            self._pending_notices = []
        if v7c_notices:
            existing_gate = str(tail.get("gate_notice") or "").strip()
            joined = "\n".join(v7c_notices)
            tail["gate_notice"] = (existing_gate + "\n" + joined).strip() if existing_gate else joined

        # One-time Zone 4 batching reminder after two consecutive single-call read-only turns.
        if (
            not self._emitted_batching_reminder
            and (eval_enforced(self.config) or bool(self.config.get("enable_batching_reminder", False)))
            and self.role_name in ("builder", "scout", "debugger")
            and self.consecutive_single_readonly_turns >= 2
        ):
            self._emitted_batching_reminder = True
            existing_gate = str(tail.get("gate_notice") or "").strip()
            tail["gate_notice"] = (
                (existing_gate + "\n" + BATCHING_REMINDER_NOTICE).strip()
                if existing_gate
                else BATCHING_REMINDER_NOTICE
            )
            if callable(self.emit_event):
                self.emit_event({
                    "type": "hotfix_batching_reminder",
                    "agent_id": self.agent_id,
                    "role": self.role_name,
                    "hop": self.hop,
                    "single_readonly_turns": self.consecutive_single_readonly_turns,
                })

        tool_schemas = list(self._frozen_tool_schemas)
        raw_llm = getattr(self.llm, "_base", self.llm)
        if self._pending_substep_checkpoint:
            self._pending_substep_checkpoint = False
            soft_wm = int(scaled_budgets(self.config).get("soft_watermark") or 40000)
            active_start = int(memory.get_var("_mmu_zone3_start_idx") or 0)
            active_msgs = list(memory.get_llm_msgs(format="openai"))[active_start:]
            est_active = self.calibrator.estimate_messages(active_msgs, model_id=self.model_id)
            if est_active >= int(soft_wm * 0.45):
                prev_epoch = int(memory.get_var("_mmu_epoch") or 1)
                sub_cfg = dict(self.config)
                sub_cfg["epoch_keep_recent_turns"] = int(self.config.get("substep_keep_recent_turns") or 2)
                run_epoch_rollover(
                    memory,
                    config=sub_cfg,
                    llm=raw_llm,
                    epochs_dir=self.epochs_dir,
                    vector_index=self.vector_index,
                    agent_id=self.agent_id,
                    model_id=self.model_id,
                    calibrator=self.calibrator,
                )
                new_epoch = int(memory.get_var("_mmu_epoch") or 1)
                if new_epoch > prev_epoch:
                    self.substep_checkpoints += 1
                    self._last_substep_checkpoint_edit = self.last_edit_step
                    if callable(self.emit_event):
                        self.emit_event({
                            "type": "hotfix_substep_checkpoint",
                            "agent_id": self.agent_id,
                            "role": self.role_name,
                            "epoch": new_epoch,
                            "active_tokens_before": est_active,
                        })
        compiled, _, telemetry = compile_four_zone_frame(
            memory=memory,
            role_spec=self.role_spec,
            contract_or_rules=self.contract_or_rules,
            runtime_tail=tail,
            config=self.config,
            tool_schemas=tool_schemas,
            idle_seconds=idle_seconds,
            llm=raw_llm,
            epochs_dir=self.epochs_dir,
            vector_index=self.vector_index,
            artifact_store=self.artifact_store,
            agent_id=self.agent_id,
            model_id=self.model_id,
            calibrator=self.calibrator,
        )
        self.last_frame_telemetry = telemetry
        service = getattr(raw_llm, "service", None) or "openai"
        return prepare_wire_messages(compiled, service=service)

    stop_on_suspend = False

    def _format_tool_answer(self, result):
        """Serialize a raw tool return value into a ``MEMORY`` tool message string."""
        return result if isinstance(result, str) else json.dumps(result, default=str)

    def _flush_parallel_batch(self, memory, batch, state):
        """Execute a contiguous batch of concurrent-safe or coalesced ``delegate_task`` calls in parallel.

        Commits every tool result to ``memory`` on the calling thread in exact call-index order
        so replay logs and upstream KV-cache prefixes stay 100% deterministic.
        """
        if not batch:
            return
        # Every execution below goes through ``_run_listening``: for the interactive
        # strategist it runs on a worker so a live steer is answered at once (and may
        # recall running specialists); for every other agent it runs inline, unchanged.
        batch_ids = [item["call_id"] for item in batch]
        if len(batch) == 1:
            item = batch[0]
            res, recalled = self._run_listening(
                lambda: self._execute_tool(
                    item["name"],
                    item["arguments"],
                    context={"call_id": item["call_id"], "memory": memory, "agent": self},
                ),
                memory,
                batch_ids,
                can_recall=item["name"] == "delegate_task",
            )
            if recalled is not None:
                res = recalled
            state["tool_calls"] += 1
            memory.add_msg("tool", self._format_tool_answer(res), tool_call_id=item["call_id"], name=item["name"])
            self._run_checkpoint(memory)
            return

        # Coalesce multiple delegate_task calls emitted in one assistant turn into one unified wave.
        all_delegate = all(item["name"] == "delegate_task" for item in batch)
        delegate_tool = self._tool_map.get("delegate_task") if all_delegate else None
        coalescer = getattr(delegate_tool, "coalesce_batch", None) if delegate_tool is not None else None
        if all_delegate and callable(coalescer):
            prepared = []
            results = [None] * len(batch)
            for idx, item in enumerate(batch):
                prep = self._prepare_tool_execution("delegate_task", item["arguments"], item["call_id"])
                if prep["blocked"]:
                    results[idx] = prep["error"]
                else:
                    prepared.append((idx, item, prep["active_args"]))

            if len(prepared) == 1:
                idx, item, active_args = prepared[0]
                raw, recalled = self._run_listening(
                    lambda: super(MMUAgent, self)._execute_tool(
                        "delegate_task",
                        active_args,
                        context={"call_id": item["call_id"], "memory": memory, "agent": self},
                    ),
                    memory,
                    [item["call_id"]],
                )
                if recalled is not None:
                    raw = recalled
                results[idx] = self._finalize_tool_execution("delegate_task", active_args, item["call_id"], raw)
            elif len(prepared) >= 2:
                coalesce_inputs = [
                    {"call_id": item["call_id"], "args": active_args}
                    for _idx, item, active_args in prepared
                ]
                wave_outputs, recalled = self._run_listening(
                    lambda: coalescer(coalesce_inputs),
                    memory,
                    [item["call_id"] for _idx, item, _args in prepared],
                )
                if recalled is not None:
                    wave_outputs = [recalled for _ in prepared]
                for (idx, item, active_args), raw in zip(prepared, wave_outputs):
                    results[idx] = self._finalize_tool_execution("delegate_task", active_args, item["call_id"], raw)

            for item, res in zip(batch, results):
                state["tool_calls"] += 1
                memory.add_msg("tool", self._format_tool_answer(res), tool_call_id=item["call_id"], name=item["name"])
                self._run_checkpoint(memory)
            return

        max_workers = max(1, min(int(self.config.get("parallel_read_max_workers", 8)), 8, len(batch)))
        results = [None] * len(batch)

        def _run_slot(slot):
            item = batch[slot]
            results[slot] = self._execute_tool(
                item["name"],
                item["arguments"],
                context={"call_id": item["call_id"], "memory": memory, "agent": self},
            )

        def _run_pool():
            with ThreadPoolExecutor(max_workers=max_workers) as pool:
                futures = [pool.submit(_run_slot, idx) for idx in range(len(batch))]
                for fut in futures:
                    while not fut.done():
                        if self.cancel_event is not None and self.cancel_event.is_set():
                            for pending_fut in futures:
                                pending_fut.cancel()
                            raise TurnCancelled("Turn cancelled during parallel tool execution.")
                        try:
                            fut.result(timeout=0.25)
                        except TimeoutError:
                            continue
                    fut.result()

        # Read-only batches run no specialists, so a steer here can be answered but never recalls.
        self._run_listening(_run_pool, memory, batch_ids, can_recall=False)

        for item, res in zip(batch, results):
            state["tool_calls"] += 1
            memory.add_msg("tool", self._format_tool_answer(res), tool_call_id=item["call_id"], name=item["name"])
            self._run_checkpoint(memory)

    def _process_calls(self, memory, calls, decision, state):
        """Answer pending tool calls with intra-turn parallel batching and multi-call delegation coalescing."""
        call_batch_size = len(calls or [])
        if call_batch_size > 0:
            self.tool_turns += 1
            if call_batch_size > 1:
                self.multi_call_turns += 1
                self.consecutive_single_readonly_turns = 0
            else:
                _, single_name, single_args, _ = _normalize_raw_call(calls[0])
                single_tool_obj = self._tool_map.get(single_name)
                is_ro = is_tool_concurrent_safe(single_tool_obj, single_name)
                if not is_ro and single_name == "bash_scoped" and isinstance(single_args, dict):
                    from hotfix_harness.tools.bash_scoped import is_pure_recon_shell_command

                    is_ro = is_pure_recon_shell_command(str(single_args.get("command") or ""))
                if is_ro:
                    self.consecutive_single_readonly_turns += 1
                else:
                    self.consecutive_single_readonly_turns = 0
        self._active_turn_batch_size = call_batch_size
        pending_batch = []
        pending_kind = ""  # "read" or "delegate"

        def flush():
            nonlocal pending_batch, pending_kind
            if pending_batch:
                batch_to_run = pending_batch
                pending_batch = []
                pending_kind = ""
                self._flush_parallel_batch(memory, batch_to_run, state)

        for idx, raw_call in enumerate(calls):
            call_id, name, arguments, arg_err = _normalize_raw_call(raw_call)

            def answer_immediate(text):
                memory.add_msg("tool", text, tool_call_id=call_id, name=name)
                self._run_checkpoint(memory)

            if arg_err:
                flush()
                answer_immediate("Error: invalid arguments for '{}': {}".format(name, arg_err))
                continue

            is_implicit_unpack = (
                name == "unpack_context"
                and name not in self._tool_map
                and self.artifact_store is not None
                and (self.allow is None or "read_slice" in self.allow or "unpack_context" in self.allow)
            )
            if not is_implicit_unpack and (name not in self._tool_map or (self.allow is not None and name not in self.allow)):
                flush()
                answer_immediate("Error: tool '{}' is not available.".format(name))
                continue

            if self.on_tool_call and self.on_tool_call(name, arguments) is False:
                flush()
                state["vetoed"] += 1
                memory.add_log("Tool call blocked by hook: {}".format(name))
                answer_immediate("Blocked: '{}' was not permitted by the host.".format(name))
                continue

            mode, spec = self._policy_for(name, arguments)
            if mode == "deny":
                flush()
                state["vetoed"] += 1
                answer_immediate("Denied: policy does not allow '{}'.".format(name))
                if spec.get("halt"):
                    self._answer_remaining(memory, calls[idx + 1:], "Error: run halted by policy.")
                    return "vetoed"
                continue

            if self._needs_approval(mode, spec, arguments):
                verdict = self._approved(decision, call_id)
                if verdict is None:
                    flush()
                    memory.suspend(
                        "approval_required",
                        pending={
                            "call_id": call_id,
                            "name": name,
                            "arguments": arguments,
                            "remaining": [c.get("id") for c in calls[idx + 1:]],
                        },
                    )
                    return "suspended"
                if not verdict:
                    flush()
                    state["vetoed"] += 1
                    answer_immediate("Denied: approver rejected '{}'.".format(name))
                    continue

            if self._over_budget(state, "max_tool_calls", "tool_calls", extra=len(pending_batch)):
                flush()
                self._answer_remaining(memory, calls[idx:], "Error: tool budget exhausted.")
                return "budget_exhausted"

            tool_obj = self._tool_map.get(name)
            if name == "delegate_task":
                if pending_kind and pending_kind != "delegate":
                    flush()
                pending_kind = "delegate"
                pending_batch.append({"call_id": call_id, "name": name, "arguments": arguments})
                continue

            if is_implicit_unpack or is_tool_concurrent_safe(tool_obj, name):
                if pending_kind and pending_kind != "read":
                    flush()
                pending_kind = "read"
                pending_batch.append({"call_id": call_id, "name": name, "arguments": arguments})
                continue

            flush()
            result = self._execute_tool(
                name,
                arguments,
                context={"call_id": call_id, "memory": memory, "agent": self},
            )
            state["tool_calls"] += 1
            answer_immediate(self._format_tool_answer(result))
            if self.stop_on_suspend and memory.is_suspended():
                return "suspended"

        flush()
        if self.stop_on_suspend and memory.is_suspended():
            return "suspended"
        if self._closes_turn_with_reply(memory, calls):
            return "final"
        return None

    def _closes_turn_with_reply(self, memory, calls):
        """Return True when this batch was only ``suggest_next_steps`` riding on a written reply.

        The chips tool is meant to be called last, in the same assistant message as the
        reply. Asking the model again after it would only produce a filler line ("click
        one of the chips above"), cost a call, and, because the turn's reply is its last
        assistant text, push the real answer out of the reply, the restored transcript,
        and ``/copy``. So the turn ends here with ``"final"``: the assistant message that
        carried the call is already the last assistant text, which is exactly what the
        Strategist reads as the reply and what ``turns.visible_messages`` keeps.

        Only a batch made solely of successful ``suggest_next_steps`` calls on a message
        with reply text qualifies; anything else (other tools in the batch, a call with no
        reply text yet, an error result) continues the loop as before.
        """
        names = [_normalize_raw_call(raw)[1] for raw in calls or []]
        if not names or any(name != "suggest_next_steps" for name in names):
            return False
        msgs = memory.get_msgs(include=["assistant", "tool"])
        carrier_idx = None
        for idx in range(len(msgs) - 1, -1, -1):
            if msgs[idx].get("role") == "assistant" and msgs[idx].get("tool_calls"):
                carrier_idx = idx
                break
        if carrier_idx is None:
            return False
        reply_text = str(msgs[carrier_idx].get("content") or "").strip()
        if not reply_text:
            return False
        for msg in msgs[carrier_idx + 1:]:
            if msg.get("role") == "tool" and str(msg.get("content") or "").startswith("Error"):
                return False
        memory.set_var(
            "{}_result".format(self.name), reply_text,
            desc="Final response from agent: {}".format(self.name),
        )
        return True

    def _prepare_tool_execution(self, tool_name, arguments, call_id):
        """Run PolicyEngine + HookBus ``before_tool`` checks and emit ``tool_execution_start``."""
        active_args = dict(arguments) if isinstance(arguments, dict) else arguments
        with self._tool_lock:
            self._call_started[call_id] = time.monotonic()

        if self.policy_engine is not None:
            pol = self.policy_engine.evaluate(tool_name, active_args)
            if pol["decision"] == "deny":
                return {
                    "blocked": True,
                    "error": "Error: Policy denied tool %r (%s)." % (tool_name, pol["reason"]),
                    "active_args": active_args,
                }
            if pol["decision"] == "ask" and not self.config.get("policy_ask_as_allow"):
                return {
                    "blocked": True,
                    "error": "Error: Policy requires explicit user approval before calling %r (%s)."
                    % (tool_name, pol["reason"]),
                    "active_args": active_args,
                }

        if self.hook_bus is not None:
            pre = self.hook_bus.emit(
                "before_tool",
                {"tool": tool_name, "args": active_args, "role": self.role_name, "hop": self.hop},
            )
            if pre["action"] == "deny":
                return {
                    "blocked": True,
                    "error": "Error: Hook denied tool %r (%s)." % (tool_name, pre["reason"]),
                    "active_args": active_args,
                }
            if isinstance(pre.get("args"), dict):
                active_args = pre["args"]

        trace_args = summarize_tool_args_for_trace(
            tool_name,
            active_args,
            cwd=self.config.get("cwd"),
        )
        net_attempt = detect_network_attempt(tool_name, active_args)
        turn_idx = int(self.stats.get("calls") or 0)
        batch_sz = int(getattr(self, "_active_turn_batch_size", 1) or 1)
        if callable(self.emit_event):
            self.emit_event(redact_object({
                "type": "tool_execution_start",
                "agent_id": self.agent_id,
                "role": self.role_name,
                "hop": self.hop,
                "turn": turn_idx,
                "batch_size": batch_sz,
                "toolCallId": call_id,
                "toolName": tool_name,
                "args": active_args,
                "trace_args": trace_args,
                "network_attempt": net_attempt,
            }))

        # V5b Executor-Level Draft Gate: intercept pre-draft read spirals at execution time
        # while keeping self._frozen_tool_schemas 100% byte-identical in Zone 1.
        is_mutating_shell = False
        if tool_name == "bash_scoped" and isinstance(active_args, dict):
            is_mutating_shell = _is_mutating_tb_exec(str(active_args.get("command") or ""))
        own_tokens = int(self.stats["prompt_tokens"]) + int(self.stats["completion_tokens"])
        with self._tool_lock:
            ro_steps = self.consecutive_readonly_steps
            has_draft_now = self.has_draft()
        has_ptrs = bool(
            isinstance(self.contract_or_rules, dict)
            and (self.contract_or_rules.get("evidence_pointers") or [])
        ) or ("evidence_pointers" in str(self.contract_or_rules or "") and ":" in str(self.contract_or_rules or ""))
        gate_err = check_executor_draft_gate(
            config=self.config,
            role_name=self.role_name,
            has_draft=has_draft_now,
            consecutive_readonly_steps=ro_steps,
            own_tokens=own_tokens,
            stage_token_limit=self.stage_token_limit,
            tool_name=tool_name,
            is_mutating_shell=is_mutating_shell,
            has_evidence_pointers=has_ptrs,
            prior_locks=self.forced_drafts,
            runtime_ctx=getattr(self, "runtime_ctx", None),
        )
        if gate_err:
            with self._tool_lock:
                self.forced_drafts += 1
                if not self._counted_readonly_this_turn:
                    self.consecutive_readonly_steps += 1
                    self._counted_readonly_this_turn = True
                should_emit_gate = not self._emitted_draft_gate_event
                self._emitted_draft_gate_event = True
            if should_emit_gate and callable(self.emit_event):
                self.emit_event({
                    "type": "hotfix_draft_gate_locked",
                    "agent_id": self.agent_id,
                    "role": self.role_name,
                    "hop": self.hop,
                    "readonly_steps": ro_steps,
                    "own_tokens": own_tokens,
                })
            if callable(self.emit_event):
                gate_end = {
                    "type": "tool_execution_end",
                    "agent_id": self.agent_id,
                    "role": self.role_name,
                    "hop": self.hop,
                    "toolCallId": call_id,
                    "toolName": tool_name,
                    "isError": True,
                    "error_code": "DRAFT_GATE_LOCKED",
                    "elapsed_s": self._call_elapsed_s(call_id),
                    "result_prefix": gate_err[:200],
                    "result": gate_err[:600],
                }
                # F11: a refused call names the guard that refused it, so later
                # analysis can count refusals without parsing the result text.
                if gate_end["error_code"]:
                    gate_end["guard"] = gate_end["error_code"]
                self.emit_event(redact_object(gate_end))
            return {"blocked": True, "error": gate_err, "active_args": active_args}

        return {"blocked": False, "error": "", "active_args": active_args}

    def _finalize_tool_execution(self, tool_name, active_args, call_id, result):
        """Run HookBus ``after_tool``, update mutation/check counters thread-safely, and emit ``tool_execution_end``."""
        if self.hook_bus is not None:
            post = self.hook_bus.emit(
                "after_tool",
                {
                    "tool": tool_name,
                    "args": active_args,
                    "role": self.role_name,
                    "hop": self.hop,
                    "result_preview": str(result)[:400],
                },
            )
            if post.get("notes") and isinstance(result, str):
                result = result + "\n\n[Hook Notes]\n" + "\n".join(post["notes"])

        exit_code = _tool_exit_code(result) if tool_name in ("bash_scoped", "run_checks") else None
        is_err = isinstance(result, str) and (
            result.startswith(("Error:", "Error ", "Error executing tool"))
            or (exit_code is not None and exit_code != 0)
        )
        err_code = extract_tool_error_code(result) if is_err else ""
        res_prefix = str(result or "")[:200]

        with self._tool_lock:
            if err_code == "LEASE_DENIED" and isinstance(active_args, dict):
                denied_p = normalize_rel_path(active_args.get("path") or active_args.get("file_path") or "")
                if denied_p and denied_p not in self.lease_denied_paths:
                    self.lease_denied_paths.append(denied_p)
            mutated_this_call = False
            if not is_err and tool_name in ("edit", "write") and isinstance(active_args, dict):
                target_p = str(active_args.get("path") or active_args.get("file_path") or "").strip()
                if target_p and not _is_scratch_draft_target(target_p) and not target_p.startswith(("/tmp/", "/private/tmp/", "@scratch")):
                    self.mutated_files.add(target_p)
                    self.last_edit_step = max(self.last_edit_step, int(self.stats.get("calls") or 0) + 1)
                    mutated_this_call = True
                    if self.tokens_at_first_edit is None:
                        own_t = int(self.stats["prompt_tokens"]) + int(self.stats["completion_tokens"])
                        self.tokens_at_first_edit = trial_tokens_used(self.config, own_t)
            elif not is_err and tool_name in ("bash_scoped", "run_checks") and isinstance(active_args, dict):
                cmd_txt = str(active_args.get("command") or "")
                if _is_mutating_tb_exec(cmd_txt):
                    self.container_mutations += 1
                    mutated_this_call = True
                    if self.tokens_at_first_edit is None:
                        own_t = int(self.stats["prompt_tokens"]) + int(self.stats["completion_tokens"])
                        self.tokens_at_first_edit = trial_tokens_used(self.config, own_t)
                if tool_name == "run_checks" or _is_executable_check(cmd_txt):
                    self.last_test_exec_step = max(self.last_test_exec_step, int(self.stats.get("calls") or 0) + 1)
                    if (
                        bool(self.config.get("enable_scicode_substep_checkpoint", False))
                        and self.role_name == "builder"
                        and self.last_edit_step > self._last_substep_checkpoint_edit
                    ):
                        self._pending_substep_checkpoint = True

            if mutated_this_call and tool_name in ("edit", "write"):
                self._edit_seq += 1
            if isinstance(active_args, dict):
                target = str(
                    active_args.get("command") or active_args.get("path") or active_args.get("file_path") or ""
                )[:300]
            else:
                target = ""
            self.tool_ledger.append({
                "seq": len(self.tool_ledger) + 1,
                "tool": tool_name,
                "target": target,
                "ok": not is_err,
                "exit_code": exit_code,
                "edit_seq": self._edit_seq,
            })
            if len(self.tool_ledger) > 400:
                del self.tool_ledger[:100]

            if mutated_this_call:
                self.consecutive_readonly_steps = 0
                self._counted_readonly_this_turn = True
            elif (
                is_tool_concurrent_safe(self._tool_map.get(tool_name), tool_name)
                or tool_name == "bash_scoped"
            ) and not self._counted_readonly_this_turn:
                self.consecutive_readonly_steps += 1
                self._counted_readonly_this_turn = True

        elapsed_s = self._call_elapsed_s(call_id)
        result = self._apply_closing_discipline(
            tool_name,
            active_args,
            call_id,
            result,
            err_code,
            exit_code,
            mutated_this_call,
        )

        if callable(self.emit_event):
            end_payload = {
                "type": "tool_execution_end",
                "agent_id": self.agent_id,
                "role": self.role_name,
                "hop": self.hop,
                "toolCallId": call_id,
                "toolName": tool_name,
                "isError": bool(is_err),
                "exit_code": exit_code,
                "error_code": err_code,
                "elapsed_s": elapsed_s,
                "result_prefix": res_prefix,
                "result": str(result)[:600],
            }
            # F11: copy a non-empty error_code onto guard. Successful calls stay unlabelled.
            if err_code:
                end_payload["guard"] = err_code
            self.emit_event(redact_object(end_payload))
        return result

    def _drain_background_advice(self):
        """Deliver a finished background scout map as a one-time Zone 4 notice.

        Does nothing while the worker is still running, or after the map has
        already been delivered. An empty map emits status ``empty``. A map that
        names a file the builder has already edited is dropped. Otherwise the
        V8E stall notice is queued with the scout text.
        """
        box = self.config.get("v8f_background_advice")
        if not isinstance(box, dict):
            ctx = getattr(self, "runtime_ctx", None)
            if isinstance(ctx, dict):
                box = ctx.get("v8f_background_advice")
        if not isinstance(box, dict):
            return
        if not box.get("done") or box.get("delivered"):
            return
        box["delivered"] = True
        text = str(box.get("text") or "").strip()
        emit = self.emit_event if callable(self.emit_event) else None
        if not text:
            if emit:
                emit({
                    "type": "hotfix_v8f_background_scout",
                    "status": "empty",
                    "agent_id": self.agent_id,
                    "role": self.role_name,
                })
            return
        named = list(box.get("paths") or [])
        mutated = set(self.mutated_files or [])
        for path in named:
            if path in mutated:
                if emit:
                    emit({
                        "type": "hotfix_v8f_background_scout",
                        "status": "dropped",
                        "agent_id": self.agent_id,
                        "role": self.role_name,
                    })
                return
        notice = (
            "## Scout advisory map (localization stall)\n"
            "Search stalled before the first edit. These paths are hints, not a lease:\n"
            "%s" % text
        )
        self._queue_notice_once(
            "v8d_localization_stall",
            notice,
            event_fields={"background": True},
        )
        if emit:
            emit({
                "type": "hotfix_v8f_background_scout",
                "status": "delivered",
                "agent_id": self.agent_id,
                "role": self.role_name,
            })

    def _maybe_fire_localization_stall(self):
        """Fire V8D Latch A once when a large-workspace builder has searched without editing.

        Conditions, all required: the adaptive spine is on, posture is ``auto``, this hop
        is a builder or debugger, no successful edit has landed yet, consecutive read-only
        turns have reached ``v8d_scout_stall_turns``, and the workspace is larger than
        ``scout_preloc_min_files``. The Strategist installs ``on_localization_stall`` on
        the live config; that callback runs one clean-room Scout and returns the advisory
        map text. The map is queued as a one-time Zone 4 notice. Paths stay unlocked.

        Fast posture never fires this latch. Deep posture already ran Scout up front.
        """
        if self._localization_stall_fired:
            return
        if not bool(self.config.get("enable_v8d_adaptive_spine", True)):
            return
        posture = str(self.config.get("escalation_posture") or "auto").strip().lower()
        if posture != "auto":
            return
        if self.role_name not in ("builder", "debugger"):
            return
        if int(self._edit_seq or 0) != 0:
            return
        dwell_on = bool(self.config.get("enable_v8e_dwell_stall", True))
        fraction = self._stage_elapsed_fraction()
        files_opened = len(self.read_path_counts)
        if dwell_on:
            # A stall is breadth without dwell: enough read-only turns, enough of the
            # stage gone, and no file opened twice. A builder that returns to a file is
            # studying its target.
            min_turns = int(self.config.get("v8e_stall_min_readonly_turns", 8) or 8)
            if int(self.consecutive_readonly_steps or 0) < min_turns:
                return
            min_share = float(self.config.get("v8e_stall_min_stage_share", 0.15) or 0.15)
            if fraction is not None and float(fraction) < min_share:
                return
            for count in self.read_path_counts.values():
                if int(count) >= 2:
                    return
        else:
            stall_turns = int(self.config.get("v8d_scout_stall_turns", 5) or 5)
            if int(self.consecutive_readonly_steps or 0) < stall_turns:
                return
        tracked = int(self.config.get("v8d_tracked_file_count") or 0)
        min_files = int(self.config.get("scout_preloc_min_files", 25) or 25)
        if tracked <= min_files:
            return
        callback = self.config.get("on_localization_stall")
        if not callable(callback):
            return
        self._localization_stall_fired = True
        read_paths = sorted(self.read_path_counts)
        advisory = ""
        try:
            advisory = str(callback(read_paths=read_paths) or "").strip()
        except TypeError:
            # V8D callbacks take no arguments. The dwell switch being off, or an older
            # callback, still gets the map.
            try:
                advisory = str(callback() or "").strip()
            except Exception:
                advisory = ""
        except Exception:
            # A Scout that cannot run must not abort the warm builder. The stall latch
            # is spent either way, so a later turn does not retry inside this hop.
            advisory = ""
        if advisory:
            notice = (
                "## Scout advisory map (localization stall)\n"
                "Search stalled before the first edit. These paths are hints, not a lease:\n"
                "%s" % advisory
            )
            self._queue_notice_once(
                "v8d_localization_stall",
                notice,
                event_fields={
                    "readonly_steps": int(self.consecutive_readonly_steps or 0),
                    "stage_fraction": None if fraction is None else round(float(fraction), 4),
                    "files_opened": files_opened,
                },
            )

    def _v8f_queue_narrow_test_notice(self, args):
        """Queue the covering test for one edited code file, once per path.

        Walks at most 400 files under the workspace test directories. A covering
        test is the first file whose name contains the edited stem, or whose text
        contains ``import <stem>`` or ``from <package path with dots>``. No match
        queues nothing. Failures are swallowed so a bad walk cannot break the edit.
        """
        try:
            path = str((args or {}).get("path") or (args or {}).get("file_path") or "").strip()
            if not path:
                return
            _stem_unused, ext = os.path.splitext(path)
            from hotfix_harness.index.symbols import SOURCE_EXTENSIONS
            if ext.lower() not in SOURCE_EXTENSIONS:
                return
            cwd = self.config.get("cwd") or os.getcwd()
            rel = path.replace("\\", "/")
            stem = os.path.splitext(os.path.basename(rel))[0]
            package = os.path.splitext(rel)[0].replace("/", ".").replace("\\", ".")
            test_roots = []
            for dirname in ("tests", "test", "testing", "spec"):
                candidate = os.path.join(cwd, dirname)
                if os.path.isdir(candidate):
                    test_roots.append(candidate)
            walked = 0
            found = ""
            for root in test_roots:
                for cur, dirs, files in os.walk(root):
                    dirs[:] = [d for d in dirs if not d.startswith(".")]
                    for fname in files:
                        walked += 1
                        if walked > 400:
                            break
                        full = os.path.join(cur, fname)
                        rel_test = os.path.relpath(full, cwd).replace(os.sep, "/")
                        if stem and stem in fname:
                            found = rel_test
                            break
                        try:
                            with open(full, "r", encoding="utf-8", errors="replace") as handle:
                                text = handle.read()
                        except OSError:
                            continue
                        if ("import %s" % stem) in text or ("from %s" % package) in text:
                            found = rel_test
                            break
                    if found or walked > 400:
                        break
                if found:
                    break
            if not found:
                return
            self._queue_notice_once(
                "v8f_narrow_test:" + path,
                "The test that covers `%s` is `%s`. Run that file, not the whole suite." % (path, found),
                {"path": path, "test": found},
            )
        except Exception:
            pass

    def _queue_notice_once(self, key, text, event_fields=None):
        """Queue a one-time Zone 4 notice under ``key`` and emit ``hotfix_<key>`` once."""
        with self._tool_lock:
            if key in self._emitted_v7c_notices:
                return
            self._emitted_v7c_notices.add(key)
            self._pending_notices.append(text)
        if callable(self.emit_event):
            payload = {
                "type": "hotfix_%s" % key,
                "agent_id": self.agent_id,
                "role": self.role_name,
                "hop": self.hop,
            }
            payload.update(event_fields or {})
            self.emit_event(payload)

    def _apply_closing_discipline(self, tool_name, active_args, call_id, result, err_code, exit_code, mutated_this_call):
        """Apply the V7c per-call mechanisms and return the (possibly annotated) result.

        Runs once per finished tool call, for every profile, after the V5 counters update:
          - C2: an edit, write, or shell call may change the tree, so the turn memo is cleared.
          - C3 scout saturation: a scout or researcher whose last ``scout_saturation_calls``
            calls surfaced no new file path is told once to return its map.
          - C3 post-green fuse: a builder or debugger whose passing check followed its last
            edit, and which then makes ``post_green_fuse_calls`` more non-mutating calls, is
            told once to write its summary.
          - C4 repeat refusal: the second identical refusal (same code, same target) gets a
            closed-route sentence appended in the same answer, so no third turn is spent.
          - B4: two consecutive single read-only delegations queue the missed-parallelism note.
        Also keeps the adoption counters reported by ``adoption_metrics``.
        """
        with self._tool_lock:
            started = self._call_started.pop(call_id, None)
            self.finalized_calls += 1
            if mutated_this_call and self.calls_before_first_edit is None:
                self.calls_before_first_edit = self.finalized_calls - 1
                self.first_edit_at_s = round(time.monotonic() - self.session_start_monotonic, 3)
        elapsed_s = (time.monotonic() - started) if started is not None else 0.0
        text = str(result or "")
        args = active_args if isinstance(active_args, dict) else {}

        if mutated_this_call or tool_name == "bash_scoped":
            self._search_memo_invalidate()
        if (
            mutated_this_call
            and self.role_name in ("builder", "debugger")
            and bool(self.config.get("enable_v8f_verification_brief", True))
        ):
            self._v8f_queue_narrow_test_notice(args)
        if tool_name in SEARCH_MEMO_TOOLS:
            self.lookup_calls += 1
        if tool_name in READ_PATH_TOOLS and isinstance(args, dict):
            opened = str(args.get("path") or args.get("file_path") or "").strip()
            if opened and opened != ".":
                self.read_path_counts[opened] = int(self.read_path_counts.get(opened, 0)) + 1
        if tool_name in ("grep", "find"):
            self.search_calls += 1
            if "[Broad search:" in text[:200] or "[Showing " in text:
                self.broad_search_answers += 1

        # C3 scout saturation: novelty is judged on file paths named in the call or its answer.
        if self.role_name in ("scout", "researcher") and tool_name in SEARCH_MEMO_TOOLS | {"bash_scoped"}:
            found = set(_RESULT_PATH_RE.findall(text[:6000]))
            arg_path = str(args.get("path") or "").strip()
            if arg_path and arg_path != ".":
                found.add(arg_path)
            new_paths = found - self.seen_result_paths
            self.seen_result_paths.update(found)
            if new_paths:
                self.calls_without_new_path = 0
            else:
                self.calls_without_new_path += 1
            limit = int(self.config.get("scout_saturation_calls", 4) or 0)
            if limit > 0 and self.calls_without_new_path >= limit:
                self._queue_notice_once(
                    "scout_saturation",
                    SCOUT_SATURATION_NOTICE % self.calls_without_new_path,
                    {"calls_without_new_path": self.calls_without_new_path},
                )

        # C3 post-green fuse: green means an executable check exited 0 after the last edit.
        if self.role_name in ("builder", "debugger"):
            is_check = tool_name == "run_checks" or (
                tool_name == "bash_scoped" and _is_executable_check(str(args.get("command") or ""))
            )
            # Only the first green check after an edit arms the fuse. Re-running a passing
            # check counts toward it, because the sage_bcb_011 loop was exactly that.
            if mutated_this_call:
                self.green_since_last_edit = False
                self.post_green_calls = 0
                self._last_green_behavioral = False
                self._green_close_due = False
                self._green_notice_at = None
            elif is_check and exit_code == 0 and self.has_draft() and not self.green_since_last_edit:
                self.green_since_last_edit = True
                self.last_green_step = int(self.stats.get("calls") or 0) + 1
                self.post_green_calls = 0
                command = str(args.get("command") or "")
                if tool_name == "run_checks":
                    self._last_green_behavioral = True
                else:
                    self._last_green_behavioral = is_behavioral_entry({
                        "tool": "bash_scoped",
                        "target": command,
                        "ok": True,
                    })
            elif self.green_since_last_edit:
                self.post_green_calls += 1
                limit = int(self.config.get("post_green_fuse_calls", 3) or 0)
                if limit > 0 and self.post_green_calls >= limit:
                    if self._green_notice_at is None:
                        self._green_notice_at = time.monotonic()
                    self._queue_notice_once(
                        "post_green_fuse",
                        POST_GREEN_NOTICE % self.post_green_calls,
                        {"calls_after_green": self.post_green_calls},
                    )
                extra = int(self.config.get("v8e_green_close_extra_calls", 2) or 0)
                close_at = limit + extra
                if (
                    bool(self.config.get("enable_v8e_green_close", True))
                    and self._last_green_behavioral
                    and limit > 0
                    and self.post_green_calls >= close_at
                    and not self._green_close_due
                ):
                    self._green_close_due = True
                    since_notice = 0.0
                    if self._green_notice_at is not None:
                        since_notice = round(time.monotonic() - self._green_notice_at, 3)
                    if callable(self.emit_event):
                        self.emit_event({
                            "type": "hotfix_v8e_green_close",
                            "agent_id": self.agent_id,
                            "role": self.role_name,
                            "hop": self.hop,
                            "calls_after_notice": max(0, self.post_green_calls - limit),
                            "calls_after_green": self.post_green_calls,
                            "seconds_since_notice": since_notice,
                        })

        # C4 repeat refusal: the same code on the same target twice is a closed route.
        if err_code in REPEATABLE_REFUSAL_CODES:
            self.refusals += 1
            target = str(args.get("path") or args.get("file_path") or args.get("command") or "")[:160]
            refusal_key = "%s|%s" % (err_code, target)
            count = self.refusal_counts.get(refusal_key, 0) + 1
            self.refusal_counts[refusal_key] = count
            if count >= 2:
                self.refusal_retries += 1
                if callable(self.emit_event):
                    self.emit_event({
                        "type": "hotfix_refusal_repeat",
                        "agent_id": self.agent_id,
                        "role": self.role_name,
                        "hop": self.hop,
                        "error_code": err_code,
                        "count": count,
                    })
                result = (
                    "%s\n\n[Closed route: this is refusal #%d of %s for the same target. Retrying it "
                    "will be refused again. Take the alternative named above, or report the blocker "
                    "in your summary.]" % (text, count, err_code)
                )

        # B4 missed parallelism: two single read-only delegations on consecutive tool turns.
        if tool_name == "delegate_task" and not err_code:
            assignments = args.get("assignments") or []
            single_ro = (
                int(getattr(self, "_active_turn_batch_size", 1) or 1) == 1
                and len(assignments) == 1
                and isinstance(assignments[0], dict)
                and str(assignments[0].get("role") or "").lower() in READ_ONLY_ROLES
            )
            previous = self._last_single_ro_delegate
            if single_ro:
                if previous and previous["turn"] == self.tool_turns - 1:
                    self._queue_notice_once(
                        "missed_parallelism",
                        MISSED_PARALLELISM_NOTICE % (previous["elapsed"], elapsed_s, min(previous["elapsed"], elapsed_s)),
                        {"serial_cost_s": round(min(previous["elapsed"], elapsed_s), 2)},
                    )
                self._last_single_ro_delegate = {"turn": self.tool_turns, "elapsed": elapsed_s}
            else:
                self._last_single_ro_delegate = None
        return result

    def adoption_metrics(self):
        """Return this agent's V7c adoption metrics as one plain dict.

        These are the per-model numbers the V7c certification compares (master plan,
        Measurement): how often the agent batched calls, how many lookups the memo answered,
        how many refusals it retried, how many broad searches the tools narrowed for it, and
        how many calls it made before its first edit (``None`` when it never edited).
        """
        tool_turns = int(self.tool_turns or 0)
        return {
            "role": self.role_name,
            "agent_id": self.agent_id,
            "model": self.model_id,
            "tool_turns": tool_turns,
            "multi_call_turns": int(self.multi_call_turns or 0),
            "parallelism_ratio": round(float(self.multi_call_turns) / tool_turns, 4) if tool_turns else 0.0,
            "memo_hits": self.memo_hits,
            "search_calls": self.search_calls,
            "lookup_calls": self.lookup_calls,
            "refusals": self.refusals,
            "refusal_retries": self.refusal_retries,
            "broad_search_answers": self.broad_search_answers,
            "calls_before_first_edit": self.calls_before_first_edit,
            "first_edit_at_s": self.first_edit_at_s,
            "notices": sorted(self._emitted_v7c_notices),
        }

    def _call_elapsed_s(self, call_id):
        """Return seconds since this tool call started, or 0.0 when the start was not recorded."""
        started = self._call_started.get(call_id)
        if started is None:
            return 0.0
        return round(time.monotonic() - started, 3)

    def _execute_tool(self, tool_name, arguments, context=None):
        """Enforce PolicyEngine + HookBus and emit Studio events around tool execution."""
        call_id = (context or {}).get("call_id") or ""
        prep = self._prepare_tool_execution(tool_name, arguments, call_id)
        if prep["blocked"]:
            return prep["error"]
        active_args = prep["active_args"]

        memo_key = self._search_memo_key(tool_name, active_args)
        memo_hit = self._search_memo_lookup(memo_key)
        if memo_hit is not None:
            return self._finalize_tool_execution(tool_name, active_args, call_id, memo_hit)

        if tool_name == "unpack_context" and not any(t.name == "unpack_context" for t in self.tools) and self.artifact_store is not None:
            from hotfix_harness.tools.read_slice import _unpack_artifact_slice
            args_dict = active_args if isinstance(active_args, dict) else {}
            target_id = args_dict.get("id") or args_dict.get("artifact_id") or ""
            result = _unpack_artifact_slice(
                {"artifact_store": self.artifact_store},
                target_id=target_id,
                start_line=args_dict.get("start_line", 1),
                end_line=args_dict.get("end_line", 120),
            )
        else:
            result = super()._execute_tool(tool_name, active_args, context=context)

        self._search_memo_store(memo_key, result)
        return self._finalize_tool_execution(tool_name, active_args, call_id, result)

    def _search_memo(self):
        """Return the turn-scoped search memo dict, or ``None`` when the memo is off or absent."""
        if not bool(self.config.get("enable_search_memo", True)):
            return None
        memo = self.config.get("turn_search_memo")
        return memo if isinstance(memo, dict) else None

    def _search_memo_key(self, tool_name, active_args):
        """Return the memo key for a repeatable read-only lookup, or ``""`` for any other call.

        Only pure lookups qualify (``SEARCH_MEMO_TOOLS``). The key is the tool name plus its
        arguments serialized with sorted keys, so ``grep(pattern="X", path=".")`` and
        ``grep(path=".", pattern="X")`` share one entry.
        """
        if tool_name not in SEARCH_MEMO_TOOLS or self._search_memo() is None:
            return ""
        try:
            return "%s|%s" % (tool_name, json.dumps(active_args, sort_keys=True, default=str))
        except (TypeError, ValueError):
            return ""

    def _search_memo_lookup(self, memo_key):
        """Answer an exact repeat from the memo, labeled with who ran it first, or return ``None``."""
        memo = self._search_memo()
        if not memo_key or memo is None:
            return None
        with self._tool_lock:
            entry = memo.get(memo_key)
        if not entry:
            return None
        self.memo_hits += 1
        first_by = entry["by"]
        who = "you" if first_by == self.agent_id else "%s (%s)" % (entry["role"], first_by)
        if callable(self.emit_event):
            self.emit_event({
                "type": "hotfix_search_memo_hit",
                "agent_id": self.agent_id,
                "role": self.role_name,
                "hop": self.hop,
                "tool": memo_key.split("|", 1)[0],
                "first_by_role": entry["role"],
            })
        return (
            "[Already located earlier this turn by %s: same call, same answer, no new search was "
            "made. Use it and move to the next step.]\n%s" % (who, entry["result"])
        )

    def _search_memo_store(self, memo_key, result):
        """Remember a successful lookup result for the rest of the turn (errors are not cached)."""
        memo = self._search_memo()
        if not memo_key or memo is None:
            return
        text = str(result or "")
        if text.startswith(("Error", "[Already located")):
            return
        with self._tool_lock:
            if len(memo) >= SEARCH_MEMO_MAX_ENTRIES:
                return
            memo[memo_key] = {"result": text, "by": self.agent_id, "role": self.role_name}

    def _search_memo_invalidate(self):
        """Forget every memo entry after the tree may have changed (edit, write, or shell)."""
        memo = self._search_memo()
        if memo is None:
            return
        with self._tool_lock:
            memo.clear()

    def record_step_telemetry(self, prompt_chars, message):
        """Update calibrated token ratios, peak token compliance, cost, and emit ``hotfix_mmu_telemetry``."""
        usage = message.get("usage") if isinstance(message, dict) else None
        usage = usage if isinstance(usage, dict) else {}

        est_prompt = int(self.last_frame_telemetry.get("prompt_tokens_est") or 0)
        prompt_toks = int(usage.get("prompt_tokens") or usage.get("input_tokens") or est_prompt)
        comp_toks = int(
            usage.get("completion_tokens")
            or usage.get("output_tokens")
            or self.calibrator.estimate_text(str(message.get("content") or ""), model_id=self.model_id)
        )
        cached_toks = int(usage.get("cached_tokens") or 0)

        if usage.get("prompt_tokens"):
            self.calibrator.observe(self.model_id, prompt_chars, prompt_toks)

        step_total = prompt_toks + comp_toks
        self.stats["calls"] += 1
        self.stats["prompt_tokens"] += prompt_toks
        self.stats["completion_tokens"] += comp_toks
        call_seconds = float(self.last_call_elapsed_s or 0.0)
        if call_seconds > 0 and comp_toks > 0:
            self._output_calls += 1
            self._output_tokens_seen += comp_toks
            self._output_seconds_seen += call_seconds
        ledger = self.config.get("trial_token_ledger")
        if isinstance(ledger, dict):
            ledger["total"] = int(ledger.get("total") or 0) + step_total
        self.stats["cached_tokens"] += cached_toks
        if step_total > self.stats["peak_tokens"]:
            self.stats["peak_tokens"] = step_total
        self.stats["cost_usd"] = round(
            self.stats["cost_usd"] + price_usage(usage, self.model_spec),
            6,
        )

        cot_limit = int(self.config.get("runaway_cot_threshold_tokens") or 12000)
        if not bool(self.config.get("enable_runaway_cot_guard", False)):
            cot_limit = 0
        tool_calls = (message.get("tool_calls") or []) if isinstance(message, dict) else []
        wrote_this_turn = False
        for tc in tool_calls:
            fn_obj = (tc.get("function") or {}) if isinstance(tc, dict) else {}
            tc_name = str(fn_obj.get("name") or (tc.get("name") if isinstance(tc, dict) else "") or "")
            if tc_name in ("edit", "write"):
                wrote_this_turn = True
                break
        if cot_limit > 0 and comp_toks > cot_limit and not wrote_this_turn:
            self._pending_cot_notice = (
                "Runaway-CoT Guard: The previous turn spent %d completion tokens without writing "
                "code to disk. Break the problem into a minimal runnable implementation, write it "
                "to disk now with edit or write, and use Python/test execution to verify details "
                "instead of deriving everything in prose."
                % comp_toks
            )

        hit_ratio = round(float(cached_toks) / float(prompt_toks), 4) if prompt_toks > 0 else 0.0
        event = dict(self.last_frame_telemetry)
        event.update({
            "type": "hotfix_mmu_telemetry",
            "prompt_tokens": prompt_toks,
            "completion_tokens": comp_toks,
            "step_total_tokens": step_total,
            "cached_tokens": cached_toks,
            "cache_hit_ratio": hit_ratio,
            "cost_usd": self.stats["cost_usd"],
            "role": self.role_name,
            "agent_id": self.agent_id,
            "call_elapsed_s": self.last_call_elapsed_s,
            "call_ceiling_s": getattr(self._raw_llm, "last_call_ceiling_s", None) if self._raw_llm is not None else None,
            "has_draft": self.has_draft(),
        })
        self.telemetry_history.append(event)
        if callable(self.emit_event):
            self.emit_event(redact_object(event))

    def _current_budget_pressure(self):
        """Return the higher of elapsed wall-budget and token-budget fractions."""
        elapsed_s = max(0.0, time.monotonic() - self.session_start_monotonic)
        own_tokens = int(self.stats["prompt_tokens"]) + int(self.stats["completion_tokens"])
        total_tokens = trial_tokens_used(self.config, own_tokens)
        wall_budget = self.config.get("trial_wall_budget_seconds")
        token_budget = self.config.get("trial_token_budget")
        wall_ratio = (elapsed_s / float(wall_budget)) if (wall_budget and float(wall_budget) > 0) else 0.0
        if self.stage_token_limit is not None and self.stage_token_limit > 0:
            tok_ratio = float(total_tokens) / float(self.stage_token_limit)
        elif token_budget and float(token_budget) > 0:
            tok_ratio = float(total_tokens) / float(token_budget)
        else:
            tok_ratio = 0.0
        return max(wall_ratio, tok_ratio)

    def _can_continue(self, min_stage_s=0.0, max_pressure=0.85):
        """Return True when a bounded re-entry has both wall and token stage budget left."""
        if self.cancel_event is not None and self.cancel_event.is_set():
            return False
        if self.last_abort == "deadline":
            return False
        stage_tok_left = self.stage_tokens_left()
        if stage_tok_left is not None and stage_tok_left <= 0:
            return False
        if token_budget_exhausted(self.config, stage_token_limit=self.stage_token_limit):
            return False
        stage_left_s = self.stage_time_left()
        if stage_left_s is not None:
            return stage_left_s > float(min_stage_s)
        return self._current_budget_pressure() < float(max_pressure)

    def _reenter(self, memory, notice, *args, **kwargs):
        """Append one ``user`` notice and run a bounded continuation inside the warm prefix."""
        memory.add_msg("user", notice, metadata={"internal": True, "control": "mmu_reenter"})
        remaining_iters = max(4, int(self.max_iterations) - int(self.iteration_count))
        prev_max = self.max_iterations
        self.max_iterations = min(remaining_iters, 8)
        try:
            memory = self._run_with_ceiling_recovery(memory, *args, **kwargs)
        finally:
            self.max_iterations = prev_max
        return memory

    def _run_with_ceiling_recovery(self, memory, *args, **kwargs):
        """Run ``AGENT.__call__``; after a stall/ceiling abort, preserve partial stream notes and re-enter."""
        self.last_abort = ""
        memory = super().__call__(memory, *args, **kwargs)
        floor_s = float(self.config.get("call_ceiling_floor_s", 15))
        max_recoveries = int(self.config.get("max_ceiling_recoveries", 2))
        recoveries = 0
        while self.last_abort == "ceiling" and recoveries < max_recoveries and self._can_continue(min_stage_s=floor_s):
            recoveries += 1
            self.last_abort = ""
            mutating_role = self.role_name in ("builder", "debugger")
            notice = WRITE_NOW_NOTICE_MUTATING if mutating_role else WRITE_NOW_NOTICE_READONLY
            partial = str(self.last_partial_stream_text or "").strip()
            if partial:
                notice = "%s\n\nDiagnostic note from interrupted stream:\n%s" % (notice, partial[-1200:])
                self.last_partial_stream_text = ""
            memory.add_msg("user", notice, metadata={"internal": True, "control": "ceiling_recovery"})
            remaining_iters = max(4, int(self.max_iterations) - int(self.iteration_count))
            prev_max = self.max_iterations
            self.max_iterations = min(remaining_iters, 8)
            try:
                memory = super().__call__(memory, *args, **kwargs)
            finally:
                self.max_iterations = prev_max
        return memory

    def _maybe_queue_draft_nudge(self, fraction):
        """Queue one draft notice when the stage is 40 percent gone and nothing is written."""
        nudge_share = float(self.config.get("v8e_draft_nudge_share", 0.40) or 0.40)
        if not bool(self.config.get("enable_v8e_draft_nudge", True)):
            return
        if self.role_name != "builder" or self.has_draft():
            return
        if fraction is None or float(fraction) < nudge_share:
            return
        most_read = ""
        if self.read_path_counts:
            most_read = max(self.read_path_counts, key=self.read_path_counts.get)
        if most_read:
            nudge = (
                "40 percent of this stage is gone and nothing is written. "
                "Write a first version in `%s` now, then refine it." % most_read
            )
        else:
            nudge = (
                "40 percent of this stage is gone and nothing is written. "
                "Write a first version now, then refine it."
            )
        self._queue_notice_once(
            "v8e_draft_nudge",
            nudge,
            {"elapsed_fraction": round(float(fraction), 4), "path": most_read},
        )

    def _apply_output_budget(self, params):
        """Cap this call's output tokens by the measured rate and the stage time left.

        Returns the params dict to send. A ceiling below the role cap emits
        ``hotfix_v8e_output_budget`` and marks the call so a length retry asks for a skeleton.
        """
        self._output_budget_cut = False
        if not bool(self.config.get("enable_v8e_output_budget", True)):
            return params
        if self.role_name not in ("builder", "debugger"):
            return params
        if self.stage_deadline_monotonic is None:
            return params
        role_caps = self.config.get("role_max_output_tokens") or {}
        role_cap = int(role_caps.get(self.role_name) or 32768)
        share = float(self.config.get("v8e_output_budget_share", 0.25) or 0.25)
        ceiling = v8e_output_ceiling(
            role_cap,
            self.stage_time_left(),
            self._output_tokens_seen,
            self._output_seconds_seen,
            self._output_calls,
            share=share,
        )
        if ceiling >= role_cap:
            return params
        self._output_budget_cut = True
        adjusted = dict(params or {})
        for key in ("max_tokens", "max_completion_tokens", "max_output_tokens"):
            if key in adjusted and adjusted[key] is not None:
                adjusted[key] = min(int(adjusted[key]), ceiling)
        if not any(key in adjusted for key in ("max_tokens", "max_completion_tokens", "max_output_tokens")):
            adjusted["max_tokens"] = ceiling
        if callable(self.emit_event):
            self.emit_event({
                "type": "hotfix_v8e_output_budget",
                "agent_id": self.agent_id,
                "role": self.role_name,
                "hop": self.hop,
                "ceiling": ceiling,
                "role_cap": role_cap,
            })
        return adjusted

    def _finish_green_close(self, memory):
        """Ask for the summary with tools withheld and stop. An edit already reset this path."""
        self.last_abort = "green_close"
        notice = "Write your final summary now. Do not call tools."
        memory.add_msg("user", notice, metadata={"internal": True, "control": "green_close"})
        try:
            wire = self._build_messages(memory)
            resp = self.llm.chat(wire, tools=None, params={"max_tokens": 2048})
            if isinstance(resp, dict):
                text = str(resp.get("content") or "").strip()
            else:
                text = str(resp or "").strip()
            if text:
                memory.add_msg("assistant", text)
        except Exception:
            # A summary that cannot be written must not reopen the tool loop.
            pass
        return memory

    def needs_green_closure(self):
        """Return True when a builder/debugger edited files after its last passing check."""
        if not bool(self.config.get("require_green_closure", True)):
            return False
        if self.role_name not in ("builder", "debugger"):
            return False
        if not self.mutated_files:
            return False
        return self.last_edit_step > self.last_test_exec_step

    def _drain_steering_into(self, messages):
        """Inject any live user steering notes into ``messages`` and ``self._active_memory``.

        Side exchanges from ``_run_listening`` (a steer answered while work was running)
        are recorded first, as one user message each. This is the earliest point where
        that is wire-safe: every tool result of the previous assistant message is in
        memory by now, so ``assistant tool_calls -> tool results -> user`` stays valid
        even when that message's calls ran in several batches.
        """
        if not self._is_interactive_strategist() or not callable(self.drain_steering_fn):
            return
        exchanges = self._steer_exchanges
        self._steer_exchanges = []
        for exchange in exchanges:
            record = format_steering_record(exchange)
            messages.append({"role": "user", "content": record})
            if self._active_memory is not None:
                # ``internal`` makes it a control record (``turns.is_control_message``): the
                # model sees it, but restored transcripts and Undo's person-message count
                # do not, because the live view showed it inside the turn, not as a turn.
                self._active_memory.add_msg("user", record, metadata={"steering": True, "internal": True})
        if exchanges:
            self.reset_interactive_timers()
        steers = self.drain_steering_fn() or []
        if not steers:
            return
        for text in steers:
            msg = str(text or "").strip()
            if not msg:
                continue
            messages.append({"role": "user", "content": msg})
            if self._active_memory is not None:
                self._active_memory.add_msg("user", msg, metadata={"steering": True})
            if callable(self.emit_event):
                self.emit_event({"type": "steering_applied", "text": msg})
        self.reset_interactive_timers()

    def reset_interactive_timers(self):
        """Reset the interactive soft check-in and wrap-up wall-clock timers."""
        self.interactive_timer_start = time.monotonic()
        self._sent_soft_checkin = False
        self._sent_soft_wrapup = False

    def _is_interactive_strategist(self):
        """Return True only for Hop 0 Strategist running in interactive (non-eval) mode."""
        if eval_enforced(self.config):
            return False
        if self.role_name != "strategist" or int(self.hop or 0) != 0:
            return False
        return bool(self.role_spec.get("interactive")) or str(self.config.get("profile") or "") == "interactive"

    def listens_for_steering(self):
        """Return True when tool batches run on a worker so a steer can be answered mid-batch.

        Only the interactive Hop 0 strategist with a steering queue and a gateway listens.
        Every other agent (specialists, eval profiles) runs its tools exactly as before.
        """
        if not self._is_interactive_strategist():
            return False
        return callable(self.drain_steering_fn) and self.gateway is not None

    def _run_listening(self, work, memory, pending_calls, can_recall=True):
        """Run ``work()`` on a worker thread and answer live steers until it finishes.

        Returns ``(result, recalled_text)``. ``recalled_text`` is None unless a side reply
        chose ``recall``; then it is the tool result every pending call should receive in
        place of whatever the stopped work returned. Agents that do not listen run
        ``work()`` inline, so their behavior is unchanged.

        While the worker runs, the gateway's cancel event is swapped for a delegation
        event: Stop sets it (so specialists unwind with the turn), and so does a recall
        (so only the specialist tree stops and the turn continues). Specialists read the
        gateway's event when they spawn, which is why the swap covers depth-2 children.
        """
        if not self.listens_for_steering():
            return work(), None

        gateway = self.gateway
        turn_cancel = self.cancel_event
        delegation_cancel = threading.Event()
        prior_gateway_cancel = gateway.cancel_event
        gateway.cancel_event = delegation_cancel
        completed_before = len(gateway.completed_runs)
        outcome = {}

        def _target():
            try:
                outcome["result"] = work()
            except BaseException as exc:  # handed back to the strategist thread below
                outcome["error"] = exc

        worker = threading.Thread(target=_target, name="hotfix-steer-wait", daemon=True)
        worker.start()
        recalled_runs = None
        try:
            while worker.is_alive():
                worker.join(STEER_POLL_SECONDS)
                if turn_cancel is not None and turn_cancel.is_set():
                    delegation_cancel.set()
                if not worker.is_alive() or delegation_cancel.is_set():
                    continue
                steers = self._take_steering()
                if not steers:
                    continue
                running = gateway.running_summary()
                try:
                    exchange = self._steer_side_reply(steers, memory, pending_calls, running, can_recall and bool(running))
                except TurnCancelled:
                    # Stop during the side reply: unwind the specialists before re-raising,
                    # so no worker outlives the turn with a stale cancel event.
                    delegation_cancel.set()
                    worker.join()
                    raise
                self._steer_exchanges.append(exchange)
                if exchange["decision"] == "recall":
                    with gateway._lock:
                        recalled_runs = dict(gateway.running_runs)
                    delegation_cancel.set()
        finally:
            gateway.cancel_event = prior_gateway_cancel

        if recalled_runs is not None and not (turn_cancel is not None and turn_cancel.is_set()):
            return outcome.get("result"), self._recalled_tool_result(gateway, recalled_runs, completed_before)
        if "error" in outcome:
            raise outcome["error"]
        return outcome.get("result"), None

    def _take_steering(self):
        """Drain pending live steers, announce each as applied, and return their texts."""
        steers = []
        for text in self.drain_steering_fn() or []:
            msg = str(text or "").strip()
            if not msg:
                continue
            steers.append(msg)
            if callable(self.emit_event):
                self.emit_event({"type": "steering_applied", "text": msg})
        if steers:
            self.reset_interactive_timers()
        return steers

    def _steer_side_frame(self, memory, pending_calls, running, instruction):
        """Build the side reply's messages: last prompt, the pending tool turn, and the steer.

        The prefix is the exact wire frame of the strategist's last model call, followed
        by the assistant message that issued the running tool calls and any results
        already committed. Every call id still without a result gets a synthetic tool
        message (``[still running]`` with the live specialist summary, or ``[queued]``)
        so the frame is valid for providers that require a result per call id.
        """
        frame = self.last_wire_frame or {}
        messages = list(frame.get("messages") or [])
        history = memory.get_llm_msgs(format="openai") if memory is not None else []
        tail_start = None
        for idx in range(len(history) - 1, -1, -1):
            if history[idx].get("role") == "assistant" and history[idx].get("tool_calls"):
                tail_start = idx
                break
        tail = []
        if tail_start is not None:
            for msg in history[tail_start:]:
                clean = dict(msg)
                clean.pop("reasoning", None)
                clean.pop("reasoning_content", None)
                tail.append(clean)
        answered = set(str(m.get("tool_call_id") or "") for m in tail if m.get("role") == "tool")
        running_ids = set(str(c) for c in pending_calls)
        status = "\n".join(running) if running else "the tool is still running"
        if tail:
            for call in tail[0].get("tool_calls") or []:
                call_id = str(call.get("id") or "")
                if not call_id or call_id in answered:
                    continue
                if call_id in running_ids:
                    content = "[still running]\n" + status
                else:
                    content = "[queued, not started yet]"
                tail.append({"role": "tool", "tool_call_id": call_id, "content": content})
        service = getattr(self._raw_llm, "service", None) or "openai"
        messages.extend(prepare_wire_messages(tail, service=service))
        messages.append({"role": "user", "content": instruction})
        return messages

    def _steer_side_reply(self, steers, memory, pending_calls, running, can_recall):
        """Answer ``steers`` with one short streamed call while the work keeps running.

        Text streams as ``message_update`` events on the ``steer`` channel, with the
        decision line held back; tool calls in the reply are ignored. Returns the
        exchange dict ``{"steers", "reply", "decision"}`` and emits it as
        ``hotfix_steer_reply``. A failed call falls back to ``STEER_REPLY_FALLBACK`` and
        ``continue``, so the steer still reaches the next main call through the record.
        """
        instruction = build_steer_instruction(steers, can_recall)
        frame = self.last_wire_frame or {}
        params = dict(frame.get("params") or {})
        for key in ("max_tokens", "max_output_tokens"):
            if key in params:
                params[key] = min(int(params[key] or STEER_REPLY_MAX_TOKENS), STEER_REPLY_MAX_TOKENS)
        if not any(key in params for key in ("max_tokens", "max_output_tokens")):
            params["max_tokens"] = STEER_REPLY_MAX_TOKENS

        held = {"buffer": "", "released": False}
        # The side reply is speech. Same gate as the main reply, including a word
        # that arrives split across deltas.
        steer_gate = SpeechGate()

        def _emit_steer(delta):
            if callable(self.emit_event) and delta:
                self.emit_event({
                    "type": "message_update",
                    "agent_id": self.agent_id,
                    "role": self.role_name,
                    "hop": self.hop,
                    "delta": delta,
                    "channel": "steer",
                })

        def _emit_text(delta):
            _emit_steer(steer_gate.feed(delta))

        def _on_text(delta):
            # Hold text until the first line is complete, so the decision line never shows.
            if held["released"]:
                _emit_text(delta)
                return
            held["buffer"] += delta
            if "\n" not in held["buffer"] and len(held["buffer"]) < 200:
                return
            held["released"] = True
            _decision, rest = split_steer_decision(held["buffer"])
            _emit_text(rest)

        reply_text = ""
        decision = "continue"
        try:
            messages = self._steer_side_frame(memory, pending_calls, running, instruction)
            use_stream = bool(self.stream_events and hasattr(self._raw_llm, "chat"))
            saved_partial = self.last_partial_stream_text
            final_msg = self._chat_proxy._invoke(
                messages,
                frame.get("tools"),
                params,
                use_stream,
                self.cancel_event,
                on_text=_on_text,
            )
            self.last_partial_stream_text = saved_partial
            if not held["released"] and held["buffer"]:
                held["released"] = True
                _emit_text(split_steer_decision(held["buffer"])[1])
            content = final_msg.get("content") if isinstance(final_msg, dict) else final_msg
            decision, reply_text = split_steer_decision(content)
            self._record_side_call_usage(final_msg)
        except TurnCancelled:
            raise
        except Exception as exc:  # provider failure must never lose the steer
            if callable(self.emit_event):
                self.emit_event({"type": "hotfix_steer_reply_error", "error": str(exc)[:300]})
            reply_text = ""
            decision = "continue"
        if not can_recall:
            decision = "continue"
        if not reply_text:
            reply_text = STEER_REPLY_FALLBACK
            if not held["released"] or not held["buffer"].strip():
                _emit_text(reply_text)
        _emit_steer(steer_gate.finish())
        reply_text = scrub(reply_text)
        exchange = {"steers": list(steers), "reply": reply_text, "decision": decision}
        if callable(self.emit_event):
            self.emit_event({"type": "hotfix_steer_reply", "text": reply_text, "decision": decision, "steers": list(steers)})
        return exchange

    def _record_side_call_usage(self, message):
        """Count a side reply's tokens and cost in this agent's stats (no pacing heuristics)."""
        usage = message.get("usage") if isinstance(message, dict) else None
        usage = usage if isinstance(usage, dict) else {}
        self.stats["calls"] += 1
        self.stats["prompt_tokens"] += int(usage.get("prompt_tokens") or usage.get("input_tokens") or 0)
        self.stats["completion_tokens"] += int(usage.get("completion_tokens") or usage.get("output_tokens") or 0)
        self.stats["cached_tokens"] += int(usage.get("cached_tokens") or 0)
        self.stats["cost_usd"] = round(self.stats["cost_usd"] + price_usage(usage, self.model_spec), 6)

    def _recalled_tool_result(self, gateway, recalled_runs, completed_before):
        """Close the recalled lanes and return the tool result that tells the strategist what stopped.

        Runs that ended on their own after the recall keep their real verdicts; every
        other recalled run gets a ``recalled`` finish event so its lane closes.
        """
        finished = gateway.completed_runs[completed_before:]
        finished_ids = set(run.get("run_id") for run in finished)
        stopped = []
        for run_id, run in recalled_runs.items():
            if run_id in finished_ids:
                continue
            objective_lines = str(run.get("objective") or "").strip().splitlines()
            objective = objective_lines[0][:80] if objective_lines else ""
            stopped.append("%s (%s)" % (run["role"], objective) if objective else run["role"])
            if callable(self.emit_event):
                self.emit_event({
                    "type": "hotfix_delegation_node",
                    "phase": "finished",
                    "run_id": run_id,
                    "role": run["role"],
                    "hop": 1,
                    "status": "recalled",
                })
        lines = ["[Recalled] The person steered while specialists were running, and you recalled them."]
        if stopped:
            lines.append("Stopped before reporting: " + "; ".join(stopped) + ".")
        changed = []
        for run in finished:
            lines.append("Finished before the recall: %s %s (%s)." % (run.get("role"), run.get("run_id"), (run.get("verdict") or {}).get("status")))
            for path in run.get("mutated_paths") or []:
                if path not in changed:
                    changed.append(path)
        if changed:
            lines.append("Files changed by finished runs: " + ", ".join(changed) + ".")
        lines.append("Stopped specialists may have changed files before stopping; check before assuming a clean tree.")
        lines.append("Replan now with the person's steer (recorded next).")
        return "\n".join(lines)

    def _maybe_inject_interactive_timebox(self, messages):
        """In interactive mode, nudge the Strategist at soft check-in (3m) and wrap-up (5m) thresholds."""
        if not self._is_interactive_strategist():
            return
        if self.role_spec.get("soft_timebox") is False:
            return
        elapsed_s = time.monotonic() - float(self.interactive_timer_start or time.monotonic())
        checkin_s = float(self.config.get("interactive_soft_checkin_s", 180.0) or 180.0)
        wrapup_s = float(self.config.get("interactive_soft_wrapup_s", 300.0) or 300.0)
        notice = None
        if not self._sent_soft_wrapup and wrapup_s > 0 and elapsed_s >= wrapup_s:
            self._sent_soft_wrapup = True
            self._sent_soft_checkin = True
            notice = (
                "[Harness control: Interactive soft timebox - %ds elapsed. Wrap up exploration now "
                "and synthesize your findings concisely for the user unless they explicitly asked "
                "for an exhaustive deep dive.]" % int(elapsed_s)
            )
        elif not self._sent_soft_checkin and checkin_s > 0 and elapsed_s >= checkin_s:
            self._sent_soft_checkin = True
            notice = (
                "[Harness control: Interactive check-in - %ds elapsed. If you have enough to answer, "
                "summarize concisely now; otherwise consider calling ask_user to confirm whether the "
                "user wants a deeper investigation.]" % int(elapsed_s)
            )
        if notice:
            messages.append({"role": "user", "content": notice})
            if self._active_memory is not None:
                self._active_memory.add_msg("user", notice, metadata={"internal": True, "control": "interactive_timebox"})

    def __call__(self, memory, *args, **kwargs):
        """Execute ``AGENT.__call__`` with stall recovery, length recovery, and green closure."""
        self._active_memory = memory
        try:
            memory = self._run_with_ceiling_recovery(memory, *args, **kwargs)

            max_len_retries = int(self.config.get("max_length_truncation_retries", 2))
            len_retries = 0
            while (
                self.last_finish_reason == "length"
                and not self.last_had_tool_calls
                and len_retries < max_len_retries
                and self._can_continue(min_stage_s=float(self.config.get("call_ceiling_floor_s", 15)))
            ):
                len_retries += 1
                length_notice = (
                    "Continuation Notice: Your previous response hit the output-token cap during "
                    "reasoning before calling any tool. Stop deriving in prose and immediately emit "
                    "a concrete edit, write, or bash_scoped tool call on your best current hypothesis."
                )
                if self._output_budget_cut:
                    length_notice += " Write a skeleton first, then fill it in with edits."
                memory = self._reenter(
                    memory,
                    length_notice,
                    *args,
                    **kwargs,
                )

            # Non-mutating empty-stop re-entry: all tools remain available (zero schema mutation).
            # V8A: also on in the interactive profile (kill switch enable_v8a_artifact_floor); the
            # notice is conditional, so a turn that truly needs no edit can still end cleanly.
            max_no_draft = int(self.config.get("max_no_draft_reentries", 1))
            while (
                (eval_enforced(self.config) or v8a_floors_enabled(self.config))
                and self.role_name == "builder"
                and not self.has_draft()
                and self.no_draft_reentries < max_no_draft
                and self._can_continue(min_stage_s=float(self.config.get("call_ceiling_floor_s", 15)))
            ):
                self.no_draft_reentries += 1
                if callable(self.emit_event):
                    self.emit_event({
                        "type": "hotfix_v8a_reentry",
                        "agent_id": self.agent_id,
                        "role": self.role_name,
                        "hop": self.hop,
                        "reason": "empty_diff",
                    })
                memory = self._reenter(memory, NO_DRAFT_REENTRY_NOTICE, *args, **kwargs)

            max_nudges = int(self.config.get("max_green_closure_nudges", 2))
            while (
                self.needs_green_closure()
                and self.green_closure_nudges < max_nudges
                and self._can_continue(
                    min_stage_s=float(self.config.get("call_ceiling_floor_s", 15)),
                    max_pressure=0.85,
                )
            ):
                self.green_closure_nudges += 1
                if callable(self.emit_event):
                    self.emit_event({"type": "hotfix_green_nudge", "count": self.green_closure_nudges})
                edited_list = ", ".join(sorted(self.mutated_files)[:5])
                memory = self._reenter(memory, GREEN_CLOSURE_NOTICE_TEMPLATE % edited_list, *args, **kwargs)
            return memory
        except GreenCloseReached:
            return self._finish_green_close(memory)
        except TurnCancelled:
            self.last_abort = "cancelled"
            partial = str(self.last_partial_stream_text or "").strip()
            note = "[Turn stopped by user]"
            if partial:
                note = "%s\n\nPartial response before stop:\n%s" % (note, partial[-1200:])
            memory.add_msg("assistant", note, metadata={"internal": True, "aborted": True})
            return memory
        finally:
            self._active_memory = None
