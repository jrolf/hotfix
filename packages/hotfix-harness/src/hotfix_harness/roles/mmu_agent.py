"""``MMUAgent``: ``thoughtflow.AGENT`` wired to the 4-Zone 50k Context MMU and Studio telemetry.

V4a adds three run-time disciplines on top of V3c (see docs/V4A_DESIGN.md):

  - Stage deadline (Slice A): the gateway binds each specialist to its own stage deadline.
    The chat proxy refuses to start a model call once that deadline has passed, and the
    deadline is forwarded to ``ResilientTimeoutLLM.bind_stage`` so calls are clipped by it.
  - Per-call ceiling recovery (Slice B): a call that outlives its ceiling raises
    ``CallCeilingExceeded``; the AGENT loop breaks, and ``__call__`` re-enters with a
    write-best-version-now notice while stage time remains.
  - Green closure (Slice D): a builder or debugger hands off only after a passing
    executable check that follows its last edit, unless its stage deadline is reached.
"""

import json
import re
import time

from thoughtflow import AGENT

from hotfix_harness.llm_factory import (
    CallCeilingExceeded,
    StageDeadlineReached,
    ceiling_policy_from_config,
    price_usage,
    reduced_thinking_params,
)
from hotfix_harness.mmu.compiler import compile_four_zone_frame, prepare_wire_messages
from hotfix_harness.mmu.tokens import default_calibrator
from hotfix_harness.roles.draft_gate import (
    NO_DRAFT_REENTRY_NOTICE,
    allowed_tool_names,
    denial_message,
    draft_gate_mode,
    filter_tool_schemas,
    gate_notice,
)
from hotfix_harness.config import eval_enforced, token_budget_exhausted, trial_tokens_used
from hotfix_harness.roles.phase_governor import evaluate_phase_governor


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

WRITE_NOW_NOTICE_MUTATING = (
    "Time Check: your previous model call ran past its time ceiling and was abandoned, so "
    "nothing from it was kept. Do not re-derive the whole solution. Write your best current "
    "version to disk now with edit or write, then run one small check."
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
    """Return True when a shell command runs tests or executes code (V4a green closure).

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
    # Strip leading quotes if the inner command is passed as a single quoted string.
    first_tok = after.lstrip("'\"").split()[0].lower() if after.lstrip("'\"").split() else ""
    if first_tok in _TB_EXEC_READONLY_CMDS and ">" not in after and "&&" not in after and ";" not in after:
        return False
    return True
from hotfix_harness.sovereignty.redact import redact_object


class _MMUChatProxy:
    """Thin proxy around a ThoughtFlow ``LLM`` intercepting ``chat()`` for streaming, abort, and telemetry."""

    def __init__(self, base_llm, mmu_agent):
        self._base = base_llm
        self._agent = mmu_agent

    def __getattr__(self, name):
        return getattr(self._base, name)

    def chat(self, messages, tools=None, params=None, stream=False, cancel=None):
        """Execute ``chat()`` (streaming when enabled), calibrate tokens, guard ``length``, and emit telemetry."""
        agent = self._agent
        cancel_ev = cancel or agent.cancel_event
        use_stream = bool(stream or (agent.stream_events and hasattr(self._base, "chat")))

        prompt_chars = len(json.dumps(messages, ensure_ascii=True)) + len(json.dumps(tools or [], ensure_ascii=True))
        final_msg = None

        # V4a Slice A: never start a model call after this agent's stage deadline. Raising
        # here ends the AGENT loop cleanly; __call__ then sees last_abort == "deadline".
        stage_left_s = agent.stage_time_left()
        if stage_left_s is not None and stage_left_s <= 0.0:
            agent.last_abort = "deadline"
            raise StageDeadlineReached("Stage deadline reached before the next model call.")

        # V4c Slice D: the token axis of the same clock. When the trial-wide ledger shows the
        # token budget is spent, end the loop the way a stage deadline does (clean, no reply
        # lost) rather than let the proxy cut the trial off with HTTP 429.
        if token_budget_exhausted(agent.config):
            agent.last_abort = "deadline"
            raise StageDeadlineReached("Trial token budget reached before the next model call.")

        # V4c Slice B: a builder that already lost a call to the ceiling and has no draft retries
        # with less thinking and a capped reply, instead of repeating the call that timed out.
        if eval_enforced(agent.config) and agent.role_name == "builder" and not agent.has_draft() and agent.consecutive_ceiling_aborts > 0:
            params = dict(params or {})
            params.update(reduced_thinking_params(agent.model_spec, agent.config))

        # V4c Slice A: while a draft gate is active the builder is offered fewer tools. The mode
        # was decided in ``_native_messages`` for this very call; ``_execute_tool`` reuses it.
        gate_mode = agent.offered_draft_mode
        if gate_mode:
            tools = filter_tool_schemas(tools, allowed_tool_names(agent.config, gate_mode))
            if gate_mode == "forced":
                agent.forced_drafts += 1

        call_t0 = time.monotonic()
        try:
            final_msg = self._invoke(messages, tools, params, use_stream, cancel_ev)
        except CallCeilingExceeded:
            agent.note_call_abort("ceiling", time.monotonic() - call_t0)
            raise
        except StageDeadlineReached:
            agent.note_call_abort("deadline", time.monotonic() - call_t0)
            raise
        agent.last_call_elapsed_s = round(time.monotonic() - call_t0, 2)
        agent.consecutive_ceiling_aborts = 0
        return self._finalize(prompt_chars, final_msg)

    def _invoke(self, messages, tools, params, use_stream, cancel_ev):
        """Run one underlying ``chat()`` (streaming when Studio events are attached)."""
        agent = self._agent
        final_msg = None
        if use_stream and callable(agent.emit_event):
            try:
                gen = self._base.chat(messages, tools=tools, params=params, stream=True, cancel=cancel_ev)
                if isinstance(gen, dict):
                    final_msg = gen
                else:
                    for ev in gen:
                        kind = ev.get("type")
                        if kind == "text_delta" and ev.get("delta"):
                            agent.emit_event({
                                "type": "message_update",
                                "agent_id": agent.agent_id,
                                "role": agent.role_name,
                                "hop": agent.hop,
                                "delta": ev["delta"],
                                "channel": "text",
                            })
                        elif kind == "reasoning_delta" and ev.get("delta"):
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
            except TypeError:
                final_msg = self._base.chat(messages, tools=tools, params=params)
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
            return {"role": "assistant", "content": str(final_msg or ""), "tool_calls": [], "finish_reason": "stop", "usage": None}

        # Track finish_reason and tool-call presence on every turn so MMUAgent.__call__
        # can recover cleanly when a reasoning model hits max_output_tokens mid-<think>.
        agent.last_finish_reason = str(final_msg.get("finish_reason") or "").strip().lower()
        agent.last_had_tool_calls = bool(final_msg.get("tool_calls"))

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
    """``thoughtflow.AGENT`` subclass compiling every turn through TFC V2's 4-Zone 50k Context MMU."""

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
    ):
        sorted_tools = sorted(list(tools or []), key=lambda t: t.name)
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
        self.last_edit_step = 0
        self.last_test_exec_step = 0
        self.last_finish_reason = ""
        self.last_had_tool_calls = False
        self._emitted_phase_cues = set()
        self._pending_cot_notice = ""
        self.last_call_ts = None
        # V4a: stage deadline, last abort reason ("" | "ceiling" | "deadline"), call timing.
        self.stage_deadline_monotonic = None
        self.last_abort = ""
        self.last_call_elapsed_s = None
        self.ceiling_aborts = 0
        # Consecutive ceiling aborts since this agent's last completed call; escalates the
        # next call's per-call ceiling (see ``per_call_ceiling``) and resets on success.
        self.consecutive_ceiling_aborts = 0
        self.green_closure_nudges = 0
        # V4c Slice A draft gate state (see tfc/roles/draft_gate.py). ``_hard_cue_call_mark`` is
        # the model-call count when COMMIT_DRAFT_HARD fired; ``offered_draft_mode`` is what the
        # current call is gated by; ``_force_draft_next`` forces a draft after an empty stop.
        self._hard_cue_call_mark = None
        self.offered_draft_mode = ""
        self.forced_drafts = 0
        self.no_draft_reentries = 0
        self._force_draft_next = False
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
            protocol="auto",
        )
        self._raw_llm = llm
        self.set_stage_deadline(stage_deadline_monotonic)

    def has_draft(self):
        """Return True once this agent has written at least one file (host or container)."""
        return bool(self.mutated_files) or self.container_mutations > 0

    def set_stage_deadline(self, deadline_monotonic):
        """Bind a V4a stage deadline (or ``None``) and forward it to the wrapped LLM.

        Called at construction and again by ``AdmissionGateway.continue_warm_specialist``
        when a warm builder is reused for repair under a new stage deadline. The LLM side
        (``ResilientTimeoutLLM.bind_stage``) clips each call by the deadline and applies
        the Slice B per-call ceiling; LLMs without ``bind_stage`` (test fakes, cassettes)
        simply skip that part while the proxy still enforces the deadline itself.
        """
        self.stage_deadline_monotonic = float(deadline_monotonic) if deadline_monotonic is not None else None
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

    def note_call_abort(self, kind, elapsed_s):
        """Record an abandoned model call and emit a ``tfc_call_abort`` event.

        ``kind`` is ``"ceiling"`` (Slice B per-call ceiling hit) or ``"deadline"`` (stage
        deadline reached). The HARNESS analyzer uses these events for the call-ceiling gate.
        """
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

    def current_draft_mode(self):
        """Return the draft-gate mode (``""``, ``"lock"`` or ``"forced"``) for the next model call."""
        mark = self._hard_cue_call_mark
        calls_since = None if mark is None else int(self.stats["calls"]) - mark
        return draft_gate_mode(
            self.config,
            self.role_name,
            self.has_draft(),
            calls_since,
            self._current_budget_pressure(),
            self.forced_drafts,
            force_next=self._force_draft_next or self._ceiling_aborts_force_draft(),
        )

    def _ceiling_aborts_force_draft(self):
        """True when repeated ceiling aborts with no draft should hand off to the forced draft (Slice B)."""
        threshold = int(self.config.get("ceiling_abort_force_after", 2))
        return self.consecutive_ceiling_aborts >= threshold

    def _native_messages(self, memory):
        """Compile Zones 1-4 within ``per_agent_context_cap_tokens`` and prepare provider wire format."""
        idle_seconds = 0.0
        if self.last_call_ts is not None:
            idle_seconds = max(0.0, time.monotonic() - self.last_call_ts)

        tail = {"current_step": max(1, self.iteration_count), "max_steps": self.max_iterations}
        if callable(self.runtime_tail_fn):
            extra_tail = self.runtime_tail_fn(self, memory)
            if isinstance(extra_tail, dict):
                tail.update(extra_tail)

        # V3a Phase-Budget Governor: emit one-shot phase directives only on transition turns.
        gov_state = {
            "turn": max(1, self.iteration_count),
            "elapsed_s": max(0.0, time.monotonic() - self.session_start_monotonic),
            "total_tokens": trial_tokens_used(
                self.config, int(self.stats["prompt_tokens"]) + int(self.stats["completion_tokens"])
            ),
            "mutated_files": len(self.mutated_files) + self.container_mutations,
            "emitted_cues": self._emitted_phase_cues,
        }
        gov_decision = evaluate_phase_governor(gov_state, self.config)
        if gov_decision.get("cue"):
            self._emitted_phase_cues.add(gov_decision["cue"])
            tail["phase_notice"] = gov_decision["notice"]

        # V4c Slice A draft gate: remember when the hard cue fired, then decide this call's mode.
        if "COMMIT_DRAFT_HARD" in self._emitted_phase_cues and self._hard_cue_call_mark is None:
            self._hard_cue_call_mark = int(self.stats["calls"])
        draft_mode = self.current_draft_mode()
        if draft_mode != self.offered_draft_mode and callable(self.emit_event):
            self.emit_event({
                "type": "hotfix_draft_gate",
                "agent_id": self.agent_id,
                "role": self.role_name,
                "hop": self.hop,
                "mode": draft_mode or "off",
                "calls": int(self.stats["calls"]),
            })
        self.offered_draft_mode = draft_mode
        if draft_mode:
            existing_gate = str(tail.get("gate_notice") or "").strip()
            tail["gate_notice"] = (existing_gate + "\n" + gate_notice(draft_mode)).strip()

        # V3c Hard Early-Stop Token Guard: once HARD_WRAP_UP has fired and >=hard_clamp_budget_ratio
        # (default 0.95) of trial_token_budget is consumed, clamp remaining iterations cleanly.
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

        tool_schemas = [t.to_schema() for t in self.tools]
        raw_llm = getattr(self.llm, "_base", self.llm)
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

    # V4b: when True, a tool that suspends memory (``ask_user``) ends the run as
    # ``suspended`` instead of letting the loop call the model again. ThoughtFlow's AGENT
    # only stops for its own approval suspensions. Off by default so the eval profile
    # keeps V4a behavior; the interactive Strategist turns it on.
    stop_on_suspend = False

    def _process_calls(self, memory, calls, decision, state):
        """Answer pending tool calls; stop as ``suspended`` when a tool suspended memory."""
        status = super()._process_calls(memory, calls, decision, state)
        if status is None and self.stop_on_suspend and memory.is_suspended():
            return "suspended"
        return status

    def _execute_tool(self, tool_name, arguments, context=None):
        """Enforce PolicyEngine + HookBus and emit Studio events around tool execution."""
        call_id = (context or {}).get("call_id") or ""
        active_args = dict(arguments) if isinstance(arguments, dict) else arguments

        # V4c Slice A: a model that ignores the filtered tool list still cannot research.
        if self.offered_draft_mode and not self.has_draft():
            allowed = allowed_tool_names(self.config, self.offered_draft_mode)
            if tool_name not in allowed:
                return denial_message(tool_name, self.offered_draft_mode)

        if self.policy_engine is not None:
            pol = self.policy_engine.evaluate(tool_name, active_args)
            if pol["decision"] == "deny":
                return "Error: Policy denied tool %r (%s)." % (tool_name, pol["reason"])
            # V4b: interactive sessions are YOLO (``policy_ask_as_allow``); an ``ask`` rule
            # proceeds because nobody is prompted mid-tool. The eval profile keeps refusing.
            if pol["decision"] == "ask" and not self.config.get("policy_ask_as_allow"):
                return "Error: Policy requires explicit user approval before calling %r (%s)." % (
                    tool_name,
                    pol["reason"],
                )

        if self.hook_bus is not None:
            pre = self.hook_bus.emit(
                "before_tool",
                {"tool": tool_name, "args": active_args, "role": self.role_name, "hop": self.hop},
            )
            if pre["action"] == "deny":
                return "Error: Hook denied tool %r (%s)." % (tool_name, pre["reason"])
            if isinstance(pre.get("args"), dict):
                active_args = pre["args"]

        if callable(self.emit_event):
            self.emit_event(redact_object({
                "type": "tool_execution_start",
                "agent_id": self.agent_id,
                "role": self.role_name,
                "hop": self.hop,
                "toolCallId": call_id,
                "toolName": tool_name,
                "args": active_args,
            }))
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
            result.startswith(("Error:", "Error executing tool"))
            or (exit_code is not None and exit_code != 0)
        )
        if not is_err and tool_name in ("edit", "write") and isinstance(active_args, dict):
            target_p = str(active_args.get("path") or active_args.get("file_path") or "").strip()
            if target_p:
                self.mutated_files.add(target_p)
                self.last_edit_step = max(self.last_edit_step, int(self.stats.get("calls") or 0) + 1)
        elif not is_err and tool_name in ("bash_scoped", "run_checks") and isinstance(active_args, dict):
            cmd_txt = str(active_args.get("command") or "")
            if _is_mutating_tb_exec(cmd_txt):
                self.container_mutations += 1
            # ``last_test_exec_step`` marks the latest PASSING executable check (exit 0); the
            # green-closure rule compares it against ``last_edit_step``.
            if tool_name == "run_checks" or _is_executable_check(cmd_txt):
                self.last_test_exec_step = max(self.last_test_exec_step, int(self.stats.get("calls") or 0) + 1)
        if callable(self.emit_event):
            self.emit_event(redact_object({
                "type": "tool_execution_end",
                "agent_id": self.agent_id,
                "role": self.role_name,
                "hop": self.hop,
                "toolCallId": call_id,
                "toolName": tool_name,
                "isError": bool(is_err),
                "result": str(result)[:600],
            }))
        return result

    def record_step_telemetry(self, prompt_chars, message):
        """Update calibrated token ratios, peak token compliance, cost, and emit ``tfc_mmu_telemetry``."""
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

        # V3a Runaway-CoT Guard: catch >12k-token turns that emitted zero file-mutating tool calls.
        # V4a Slice E: off by default; the per-call ceiling bounds long thinking up front.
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

        # When provider omits cached_tokens (some local endpoints), report structural prefix ratio
        # on step >= 2 within the same epoch only as 'estimated_prefix_ratio' while keeping cached_tokens honest.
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
            # V4a call timing for the Phase 3 gates (big-turn share, ceiling overruns).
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
        total_tokens = int(self.stats["prompt_tokens"]) + int(self.stats["completion_tokens"])
        wall_budget = self.config.get("trial_wall_budget_seconds")
        token_budget = self.config.get("trial_token_budget")
        wall_ratio = (elapsed_s / float(wall_budget)) if (wall_budget and float(wall_budget) > 0) else 0.0
        tok_ratio = (float(total_tokens) / float(token_budget)) if (token_budget and float(token_budget) > 0) else 0.0
        return max(wall_ratio, tok_ratio)

    def _can_continue(self, min_stage_s=0.0, max_pressure=0.85):
        """Return True when a bounded re-entry is still worth starting.

        With a V4a stage deadline bound, the deciding signal is stage time left (more than
        ``min_stage_s``). Without one (interactive sessions), the V3c budget-pressure guard
        applies. A trial cancel or a stage-deadline abort always stops re-entry.
        """
        if self.cancel_event is not None and self.cancel_event.is_set():
            return False
        if self.last_abort == "deadline":
            return False
        stage_left_s = self.stage_time_left()
        if stage_left_s is not None:
            return stage_left_s > float(min_stage_s)
        return self._current_budget_pressure() < float(max_pressure)

    def _reenter(self, memory, notice, *args, **kwargs):
        """Append one ``user`` notice and run a bounded continuation inside the warm prefix.

        V4b: the notice is tagged as an internal control record so session transcripts
        and conversation briefs skip it; the model-visible text is unchanged.
        """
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
        """Run ``AGENT.__call__``; after a per-call ceiling abort, re-enter with a write-now notice.

        A ceiling abort (Slice B) ends the AGENT loop with status ``error`` and leaves no
        partial reply in memory. While stage time remains (more than the ceiling floor) and
        the recovery budget lasts, the agent is told to stop re-deriving and act now:
        mutating roles write their best version, read-only roles take one short step.
        """
        self.last_abort = ""
        memory = super().__call__(memory, *args, **kwargs)
        floor_s = float(self.config.get("call_ceiling_floor_s", 15))
        max_recoveries = int(self.config.get("max_ceiling_recoveries", 3))
        recoveries = 0
        while self.last_abort == "ceiling" and recoveries < max_recoveries and self._can_continue(min_stage_s=floor_s):
            recoveries += 1
            self.last_abort = ""
            mutating_role = self.role_name in ("builder", "debugger")
            notice = WRITE_NOW_NOTICE_MUTATING if mutating_role else WRITE_NOW_NOTICE_READONLY
            memory.add_msg("user", notice, metadata={"internal": True, "control": "ceiling_recovery"})
            remaining_iters = max(4, int(self.max_iterations) - int(self.iteration_count))
            prev_max = self.max_iterations
            self.max_iterations = min(remaining_iters, 8)
            try:
                memory = super().__call__(memory, *args, **kwargs)
            finally:
                self.max_iterations = prev_max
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

    def __call__(self, memory, *args, **kwargs):
        """Execute ``AGENT.__call__`` with V4a ceiling recovery, length recovery, and green closure.

        Order of the bounded re-entries, each only while ``_can_continue`` holds:

          1. Per-call ceiling recovery (inside ``_run_with_ceiling_recovery``).
          2. V3c warm length-truncation continuation (model hit max_output_tokens mid-think).
          3. V4a green closure: nudge a builder/debugger that edited after its last passing
             check to write and run one small check, up to ``max_green_closure_nudges``.
        """
        memory = self._run_with_ceiling_recovery(memory, *args, **kwargs)

        # V3c Warm Length-Truncation Continuation Guard:
        # Reasoning models can hit max_output_tokens mid-<think> before emitting any tool call.
        # AGENT.__call__ treats empty tool_calls as normal completion, which causes silent
        # zero-artifact exits. Append a short warm continuation cue inside the same prefix
        # (bounded to max_length_truncation_retries, default 2) to force a concrete tool call.
        max_len_retries = int(self.config.get("max_length_truncation_retries", 2))
        len_retries = 0
        while (
            self.last_finish_reason == "length"
            and not self.last_had_tool_calls
            and len_retries < max_len_retries
            and self._can_continue(min_stage_s=float(self.config.get("call_ceiling_floor_s", 15)))
        ):
            len_retries += 1
            memory = self._reenter(
                memory,
                "Continuation Notice: Your previous response hit the output-token cap during "
                "reasoning before calling any tool. Stop deriving in prose and immediately emit "
                "a concrete edit, write, or bash_scoped tool call on your best current hypothesis.",
                *args,
                **kwargs,
            )

        # V4c Slice A: a builder that stopped without writing anything is re-entered with a forced
        # draft (edit and write only) while stage time remains, instead of handing off nothing.
        max_no_draft = int(self.config.get("max_no_draft_reentries", 2))
        while (
            eval_enforced(self.config)
            and self.role_name == "builder"
            and not self.has_draft()
            and self.no_draft_reentries < max_no_draft
            and self._can_continue(min_stage_s=float(self.config.get("call_ceiling_floor_s", 15)))
        ):
            self.no_draft_reentries += 1
            self._force_draft_next = True
            memory = self._reenter(memory, NO_DRAFT_REENTRY_NOTICE, *args, **kwargs)
        self._force_draft_next = False

        # V4a Slice D Green Closure: hand off only after a passing check that follows the
        # last edit. Replaces the V3c one-shot "Verification Check", whose hardening-flavored
        # wording (exception classes, boundary inputs) pushed builders past the contract.
        max_nudges = int(self.config.get("max_green_closure_nudges", 2))
        while (
            self.needs_green_closure()
            and self.green_closure_nudges < max_nudges
            and self._can_continue(
                min_stage_s=float(self.config.get("call_ceiling_floor_s", 15)),
                max_pressure=0.80,
            )
        ):
            self.green_closure_nudges += 1
            if callable(self.emit_event):
                self.emit_event({"type": "hotfix_green_nudge", "count": self.green_closure_nudges})
            edited_list = ", ".join(sorted(self.mutated_files)[:5])
            memory = self._reenter(memory, GREEN_CLOSURE_NOTICE_TEMPLATE % edited_list, *args, **kwargs)
        return memory
