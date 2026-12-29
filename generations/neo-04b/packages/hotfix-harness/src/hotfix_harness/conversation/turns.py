"""Conversation primitives the Strategist uses in the V4b ``interactive`` profile.

Everything here is plain functions over plain data and a ThoughtFlow ``MEMORY``:

- profiles (``interactive`` for people, ``eval`` for V4a-identical trials),
- session modes (``auto``, ``agent``, ``plan``, ``ask``), the tools read-only modes deny,
  and the plan document plan mode saves,
- control records: harness notices the model must see but the person never said,
- the visible transcript: only what the person and the Strategist said,
- the conversation brief the harness attaches to every specialist contract.

See ``docs/V4B_CONVERSATION_DESIGN.md`` for the design these implement.
"""

from hotfix_harness.conversation.modes import (
    LEGACY_MODES,
    canonical_mode,
    mode_ids,
)

PROFILES = ("interactive", "eval")

# The library default is ``eval`` so direct ``StrategistSession`` callers (the HARNESS
# eval wrapper and the inherited V4a tests) keep V4a behavior byte-for-byte. Every
# user-facing entry point applies ``INTERACTIVE_CONFIG`` instead.
DEFAULT_PROFILE = "eval"

# Config every interactive entry point layers under the user's own overrides. The V4a
# per-call ceiling was tuned for a 600s eval wall; in a conversation there is no wall,
# and a 45s cap would cut a slow model off mid-answer. ``llm_call_timeout`` remains.
#
# Interactive sessions are YOLO by design: the person accepts responsibility for what
# they ask and what the agent does, so sessions start in ``agent`` mode and nothing ever
# stops to ask permission. A ``policy.json`` rule that says ``ask`` is treated as allow
# (there is no one to ask mid-tool); ``deny`` rules still hold because the person wrote
# them. ``ask`` and ``plan`` modes remain as opt-in, person-chosen restrictions.
INTERACTIVE_CONFIG = {
    "profile": "interactive",
    "per_call_ceiling_enabled": False,
    # V4c: benchmark-only enforcement (see tfc.config.eval_enforced) is never on in a conversation.
    "eval_enforcement": False,
    "session_mode": "coder",
    "policy_ask_as_allow": True,
    # Zone 1 holds the tool schemas (about 4,200 tokens for the interactive Depth 0 set)
    # plus the disposition: strategist_interactive.md and prompt/identity/SOUL.md (about
    # 4,200 tokens together). Text gets whatever the tools leave, and overflow is cut from
    # the end, which is where SOUL.md sits. The eval cap of 3,200 once dropped SOUL.md
    # entirely; 10,000 leaves about 1,600 tokens of headroom, and test_identity.py fails
    # if Zone 1 is ever trimmed again. Zone 1 is frozen and KV-cached, so the larger cap
    # costs prefill once per session, not per turn. Eval keeps DEFAULT_CONFIG's 3,200 so
    # SAGE frames stay byte-identical.
    "zone1_frozen_cap_tokens": 10000,
    # Single-session interactive horizons (eval retains 2800 MB, 16 MB firehose, [44, 44, 16, 8], etc.).
    "shell_memory_watchdog_mb": 10240,
    "shell_firehose_kill_mb": 64,
    "protect_baseline_tests": False,
    "hop_max_iterations": [80, 60, 24, 12],
    "builder_max_scout_delegations": 3,
    "builder_max_debugger_delegations": 2,
    "llm_call_timeout_seconds": 600,
}

MODES = mode_ids()
DEFAULT_MODE = "auto"

# Modes in which nothing in the workspace may change. Both deny every mutating tool on
# every hop and refuse mutating specialists; they differ only in what the Strategist is
# asked to produce (an explanation in thinker/ask mode, an approvable plan in planner/plan mode).
READ_ONLY_MODES = ("ask", "plan", "thinker", "planner")

# Tools that can change the workspace. Read-only modes deny all of them on every hop
# through the shared ``PolicyEngine`` overlay; ``write_contract`` only writes Plane B notes
# under ``.tfc/`` and stays allowed so an architect can still plan.
MUTATING_TOOLS = ("edit", "write", "file_edit", "file_write", "bash_scoped", "run_checks")

# The approval question ``propose_plan`` ends a planner-mode turn with. Answering with
# the first choice (or typing ``/build``) switches the session to executor mode and builds.
PLAN_APPROVAL_KIND = "plan_approval"
PLAN_BUILD_CHOICE = "Approve and build"
PLAN_BUILD_LEGACY = "Build it"
PLAN_REVISE_CHOICE = "Change the plan"
PLAN_CANCEL_CHOICE = "Cancel"

# Stable choice ids. A click sends the id, so approval does not depend on the
# language the card was drawn in.
PLAN_BUILD_ID = "build"
PLAN_REVISE_ID = "revise"
PLAN_CANCEL_ID = "cancel"
MODE_SWITCH_KIND = "mode_switch"
MODE_SWITCH_ID = "switch"
MODE_STAY_ID = "stay"
# Short typed yeses that approve a pending plan. Anything else is a revision.
PLAN_APPROVE_PHRASES = (
    "approve and build",
    "build this plan",
    "build it",
    "/build",
    "yes",
    "go",
    "build",
    "do it",
    "approved",
    "proceed",
    "looks good",
)


def plan_message_approves(message):
    """Return True when ``message`` is a plan-approval id or a short typed yes.

    Matching is exact on the stripped, lowercased text so a longer sentence
    ("yes, but change the retry") stays a revision request.
    """
    text = str(message or "").strip().lower()
    if text == PLAN_BUILD_ID:
        return True
    return text in PLAN_APPROVE_PHRASES

CONTROL_PREFIX = "[Harness control"


def resolve_profile(config):
    """Return the profile name for ``config`` (``"eval"`` when unset).

    Raises ``ValueError`` for an unknown profile so a typo never silently runs the
    wrong turn loop.

    Example::

        >>> resolve_profile({"profile": "interactive"})
        'interactive'
        >>> resolve_profile({})
        'eval'
    """
    name = str((config or {}).get("profile") or DEFAULT_PROFILE).strip().lower()
    if name not in PROFILES:
        raise ValueError("Unknown profile %r; expected one of %s." % (name, ", ".join(PROFILES)))
    return name


def normalize_mode(mode, profile="interactive"):
    """Normalize ``mode`` for ``profile`` (interactive canonicalizes to seven modes; eval keeps legacy IDs)."""
    raw = str(mode or "").strip().lower()
    if str(profile or "interactive").strip().lower() == "eval":
        if raw in LEGACY_MODES:
            return raw
        return DEFAULT_MODE
    return canonical_mode(raw)


def mode_denied_tools(mode, profile=None):
    """Return the tool names the policy overlay must deny in ``mode`` (empty unless read-only)."""
    if is_read_only_mode(mode, profile=profile):
        return list(MUTATING_TOOLS)
    return []


def is_read_only_mode(mode, profile=None):
    """Return True for modes in which nothing may change (``thinker``/``ask`` and ``planner``/``plan``)."""
    return normalize_mode(mode, profile=profile or "interactive") in READ_ONLY_MODES


def render_plan_markdown(title, overview, steps, risks="", decisions="", assumptions="", acceptance=""):
    """Return the Markdown document ``propose_plan`` saves under ``.hotfix/plans/``.

    ``steps`` is a list of strings (a single string is treated as one step). Empty
    sections are left out.

    Example::

        >>> print(render_plan_markdown("Rename add", "One function.", ["Rename it", "Run tests"]))
        # Plan: Rename add
        <BLANKLINE>
        One function.
        <BLANKLINE>
        ## Steps
        <BLANKLINE>
        1. Rename it
        2. Run tests
    """
    if isinstance(steps, str):
        steps = [steps]
    lines = ["# Plan: %s" % (str(title or "").strip() or "Untitled plan"), ""]
    if str(overview or "").strip():
        lines.extend([str(overview).strip(), ""])
    step_lines = [str(s).strip() for s in (steps or []) if str(s).strip()]
    if step_lines:
        lines.extend(["## Steps", ""])
        for idx, step in enumerate(step_lines, start=1):
            lines.append("%d. %s" % (idx, step))
        lines.append("")
    if str(decisions or "").strip():
        lines.extend(["## Decisions", "", str(decisions).strip(), ""])
    if str(assumptions or "").strip():
        lines.extend(["## Assumptions", "", str(assumptions).strip(), ""])
    if str(acceptance or "").strip():
        lines.extend(["## Acceptance criteria", "", str(acceptance).strip(), ""])
    if str(risks or "").strip():
        lines.extend(["## Risks", "", str(risks).strip(), ""])
    return "\n".join(lines).rstrip() + "\n"


def add_control_record(memory, text, kind, interactive=True):
    """Append a harness notice the model must see but the person never wrote.

    The record is stored as a ``user``-role message (the only mid-conversation role every
    provider accepts) tagged ``metadata={"internal": True, "control": kind}``. The MMU
    compiles every message, so the model still sees it; ``visible_messages`` and the
    conversation brief skip it.

    In the interactive profile the text is prefixed so the model cannot mistake it for
    the person. With ``interactive=False`` (the eval profile) the text is stored exactly
    as given, so the model-visible bytes match V4a.

    Example::

        add_control_record(memory, "Dispatch a fresh verifier.", "completion_gate")
        # stored content: "[Harness control: completion_gate] Dispatch a fresh verifier.
        #                  (Internal harness notice, not a message from the person.)"
    """
    body = str(text or "").strip()
    if interactive:
        body = "%s: %s] %s\n(Internal harness notice, not a message from the person.)" % (
            CONTROL_PREFIX,
            kind,
            body,
        )
    memory.add_msg("user", body, metadata={"internal": True, "control": str(kind)})


def is_control_message(msg):
    """Return True when a stored message dict is a harness control record."""
    meta = msg.get("metadata") or {}
    return bool(meta.get("internal"))


def visible_messages(memory):
    """Return the person-visible transcript as ``[{"role", "content"}]`` dicts.

    One entry per person message, followed by the Strategist's reply for that turn: the
    last assistant text before the next person message. Interim assistant text (written
    alongside tool calls, or a reply superseded after a completion-gate notice) streams
    live but is not part of the transcript, which matches the single ``message_end``
    reply every client shows per turn. Control records and tool results are dropped.

    This is the transcript every client shows and the one a resumed session replays; it
    is derived from memory, so it can never drift from what the model saw.
    """
    out = []
    pending_reply = None
    for msg in memory.get_msgs():
        role = msg.get("role")
        if role not in ("user", "assistant") or is_control_message(msg):
            continue
        text = str(msg.get("content") or "").strip()
        if not text:
            continue
        if role == "assistant":
            pending_reply = text
            continue
        if pending_reply is not None:
            out.append({"role": "assistant", "content": pending_reply})
            pending_reply = None
        out.append({"role": "user", "content": text})
    if pending_reply is not None:
        out.append({"role": "assistant", "content": pending_reply})
    return out


def rewind_memory(memory, turn_index):
    """Return ``(memory, removed_text)`` with person message ``turn_index`` and everything after it removed.

    ``turn_index`` is 1-based and counts only messages the person wrote (the same
    entries ``visible_messages`` shows as ``user``; control records never count), so
    "turn 3" is the third thing the person said. The returned memory is rebuilt from
    every event recorded strictly before that message (messages, tool results,
    variables, suspensions), so the conversation continues exactly as it stood after
    the previous reply. The input memory is not modified. Returns ``(None, "")`` when
    ``turn_index`` is out of range.

    Example::

        new_memory, text = rewind_memory(memory, 2)
        # visible_messages(new_memory) now ends with the reply to the first message,
        # and text is the second message the person sent.
    """
    target = int(turn_index)
    if target < 1:
        return None, ""
    events = memory.get_events()
    seen = 0
    for position, event in enumerate(events):
        if event.get("type") != "msg" or event.get("role") != "user":
            continue
        if is_control_message(event) or not str(event.get("content") or "").strip():
            continue
        seen += 1
        if seen == target:
            kept = events[:position]
            rebuilt = type(memory).from_events(kept, memory_id=memory.id, objects=dict(memory.objects))
            return rebuilt, str(event.get("content") or "").strip()
    return None, ""


def session_title(memory, max_chars=60):
    """Return a short title: the first visible user message, trimmed to ``max_chars``.

    When the first message starts with the hidden environment notice, the title
    is the first line after that notice block.
    """
    for msg in visible_messages(memory):
        if msg["role"] == "user":
            content = str(msg.get("content") or "")
            if content.startswith("[Hotfix environment]"):
                parts = content.split("\n\n", 1)
                content = parts[1] if len(parts) == 2 else ""
            first_line = content.splitlines()[0].strip() if content.strip() else ""
            if not first_line:
                continue
            if len(first_line) > max_chars:
                return first_line[: max_chars - 3].rstrip() + "..."
            return first_line
    return ""


def build_conversation_brief(memory, max_chars=4000, per_message_chars=900):
    """Return a Markdown brief of the recent visible conversation, newest last.

    Specialists start from a blank memory, so the harness (not the Strategist) hands each
    one the recent exchanges verbatim. Each message is trimmed to ``per_message_chars``
    and older messages are dropped first until the brief fits ``max_chars``. Returns an
    empty string when there is no conversation yet.

    Example output::

        [person] What does calc.py do?
        [strategist] calc.py defines add(a, b) ...
        [person] Set RATE to 2 in calc.py
    """
    lines = []
    for msg in visible_messages(memory):
        speaker = "person" if msg["role"] == "user" else "strategist"
        text = msg["content"]
        if len(text) > per_message_chars:
            text = text[: per_message_chars - 3].rstrip() + "..."
        lines.append("[%s] %s" % (speaker, text))

    # Keep the newest lines that fit; the current request is always the last line.
    kept = []
    used = 0
    for line in reversed(lines):
        cost = len(line) + 1
        if kept and used + cost > int(max_chars):
            break
        kept.append(line)
        used += cost
    kept.reverse()
    return "\n".join(kept)


def with_conversation_brief(raw_contract, brief):
    """Return a copy of a contract whose objective ends with the conversation brief.

    The brief is labeled as background so the specialist keeps treating the objective as
    the instruction. Contracts that are not dicts, empty briefs, and objectives that
    already carry a brief are returned unchanged.
    """
    if not isinstance(raw_contract, dict) or not brief:
        return raw_contract
    objective = str(raw_contract.get("objective") or "").strip()
    if "## Conversation Brief" in objective:
        return raw_contract
    updated = dict(raw_contract)
    updated["objective"] = (
        "%s\n\n## Conversation Brief (background from the live session; the objective above is your instruction)\n%s"
        % (objective or "(none)", brief)
    )
    return updated
