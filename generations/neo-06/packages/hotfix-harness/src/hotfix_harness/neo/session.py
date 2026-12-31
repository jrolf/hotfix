"""``NeoSession``: the object the conversation engine drives, wrapping one owner agent per turn.

``NeoSession`` offers the surface the conversation engine already drives.
State lives in ThoughtFlow ``MEMORY``. ``session_factory.build_session``
injects model construction, pricing, redaction, and mode cards.

Everything that is not the loop itself arrives through one seam, ``extras``: a
plain dict of optional callables (see ``NeoSession``). The kernel never imports
the packages behind them.
"""

import os
import subprocess
import tempfile
import threading
import time
from urllib.parse import urlparse

from thoughtflow import MEMORY

from hotfix_harness.neo import events
from hotfix_harness.neo.agent import STEERING_PREFIX, _budget_state, make_land_state, new_agent, new_artifact_state, run_agent
from hotfix_harness.neo.clock import clock_lines, clock_summary, new_clock_state
from hotfix_harness.neo.context import build_system_prefix
from hotfix_harness.neo.graded import new_graded_state
from hotfix_harness.neo.jobs import JobTable
from hotfix_harness.neo.policy import child_env, denied_tools, frame_for, load_baseline, policy_for, restore_baseline
from hotfix_harness.neo.status import render_status, running_summary
from hotfix_harness.neo.workspace_cache import WorkspaceCache

CARRIED_MESSAGES = 20
CARRIED_CHARS = 6000
STATUS_COMMAND = "/status"
# Short questions answered from the job table like ``/status``: a fixed list, never a model guess.
STATUS_PHRASES = (
    "status", "status?", "what are you doing", "what are you doing?", "what's running",
    "what's running?", "what is running?", "how's it going?", "how is it going?", "progress?",
)
LOCAL_HOSTS = ("localhost", "127.0.0.1", "0.0.0.0", "::1")
# How often the watcher looks for finished background clones.
WATCH_TICK_S = 0.25
LOCAL_PROVIDERS = ("ai-server-01", "vllm", "sglang", "llamacpp", "ollama", "mlx")

def _default_price(usage, spec):
    """Return the provider-reported cost when present (used when no pricing table is injected)."""
    return float((usage or {}).get("cost") or 0.0)

class Gateway:
    """The small object the engine and clients reach through ``session.gateway``.

    It carries the shared cancel event and model builder (the engine rebinds
    both on a workspace switch) and answers ``running_summary()`` for footers.
    """

    def __init__(self, session):
        self._session = session
        self.cancel_event = session.cancel_event
        self.llm_builder = session.llm_builder
        self.config = session.config

    def running_summary(self):
        """Return a one-line summary of what the session is doing, or ``""``."""
        return running_summary(self._session.status_state())

def is_status_request(text):
    """Return True when ``text`` is ``/status`` or one of the fixed short status questions."""
    lowered = str(text or "").strip().lower()
    return lowered == STATUS_COMMAND or lowered in STATUS_PHRASES

class NeoSession:
    """One NEO conversation in one workspace.

    ``llm_builder(role=...)`` returns ``(llm, spec)``; ``price(usage, spec)``
    returns dollars; ``redact(text)`` scrubs secrets; ``mode_card(mode)``
    returns the mode's prompt card. Only ``llm_builder`` is required.

    ``extras`` may hold any of these callables:

    - ``tools(agent, mode)``: list of ``{"schema", "run", "mutating", "parallel"}``.
    - ``prefix(mode)``: text appended to the system prefix.
    - ``expand(message)``: the message with a leading slash command expanded.
    - ``before_turn(message)``: chat messages to insert before the person's message.
    - ``resume(text)``: the model-facing form of an answer to a pending question.
    - ``steer(message)``: react to a message typed mid-turn; must return quickly.
    - ``checkpoint(reason)``: snapshot the workspace before it changes.
    - ``write_guard(label)``: why a path may not be written, or ``""``.
    - ``before_tool(name, args)``: may rewrite ``args``; returns a refusal or ``""``.
    - ``close()``: release anything the extras hold open.
    - ``isolation(job_id, where, cwd)``: the separate work area for a writing clone.
    - ``turn_end()``: called after each turn, however it ended.
    - ``voice()``: a fresh ``feed``/``finish`` filter for the owner's prose.
    - ``agents()``: ``{name: {"prompt", "tools"}}`` custom agents ``delegate`` may run.
    - ``read_alias(path)``: the real file behind an alias such as ``@skill/x``, or ``""``.
    - ``after_read(agent_id, label)``: text to append after reading a file (matched rules).
    - ``redact(text)``: replaces ``redact`` for tool results.

    Set ``on_background_done(text)`` to be called when clones that outlived a
    reply finish while the session is idle.

    Example::

        session = NeoSession(cwd, {"profile": "eval"}, llm_builder)
        result = session.run_turn("Fix the failing test in tests/test_calc.py")
        result["reply"], result["changed_files"]
    """

    def __init__(
        self,
        cwd,
        config,
        llm_builder,
        session_id="default",
        emit_event=None,
        cancel_event=None,
        stream_events=False,
        price=None,
        redact=None,
        mode_card=None,
        home_dir=None,
        extras=None,
    ):
        self.cwd = os.path.realpath(cwd)
        self.config = config
        self.llm_builder = llm_builder
        self.session_id = session_id
        self.cancel_event = cancel_event or threading.Event()
        self.stream_events = bool(stream_events)
        self.price = price or _default_price
        self.redact = redact
        self.mode_card = mode_card
        self.extras = dict(extras or {})
        self.on_background_done = None
        self._watcher = None
        # The last answer already handled by the resume hook, so it is never handled twice.
        self._intercepted = None
        self._closed = False
        # Set by ``SessionEngine.abort(shown_text=...)`` so a cancelled turn stores
        # what the person saw, not the model's unseen remainder.
        self.interrupted_reply = None
        self.home_dir = home_dir
        self.memory = MEMORY()
        self.policy = policy_for(config)
        self.profile = self.policy["name"]
        default_mode = "coder" if self.profile == "interactive" else "auto"
        self.mode = str(config.get("session_mode") or default_mode)
        self.language = None
        self.client_capabilities = set()
        self.jobs = JobTable(tempfile.mkdtemp(prefix="neo-jobs-"), self.policy)
        # The cache walks in the background. Construction, turns, and tools never join it.
        self.workspace_cache = WorkspaceCache()
        self.workspace_cache.start(self.cwd)
        self.totals = {"calls": 0, "prompt_tokens": 0, "completion_tokens": 0, "cached_tokens": 0, "cost_usd": 0.0}
        self.turn_count = 0
        self._lock = threading.Lock()
        self._emit = events.make_emitter(emit_event)
        self._owner = None
        self._turn_started_s = None
        self._steering = []
        self._changed = set()
        self.gateway = Gateway(self)

    # ------------------------------------------------------------------ engine surface

    def set_event_emitter(self, fn, stream_events=True):
        """Route every kernel event to ``fn`` (the engine's dispatcher)."""
        self._emit = events.make_emitter(fn)
        self.stream_events = bool(stream_events)

    def emit_event(self, event):
        """Send one event to the client (tools that draw cards use this)."""
        self._emit(event)

    def intercept_pending_answer(self, text):
        """Return the model-facing form of ``text`` when it answers a pending question.

        The engine calls this before anything records or shows the message, so a
        key typed into a secret card is replaced before it can leak.
        """
        if not self.memory.is_suspended() or text == self._intercepted:
            return text
        resume = self.extras.get("resume")
        if resume is not None:
            text = resume(text)
        self._intercepted = text
        return text

    def set_mode(self, mode):
        """Switch the session mode (takes effect next turn) and return it."""
        self.mode = str(mode or self.mode)
        return self.mode

    def reset_conversation(self, session_id, memory=None, mode=None):
        """Start or adopt a conversation: new id, the given (or a fresh) memory, optional mode."""
        self.session_id = session_id
        self.memory = memory if memory is not None else MEMORY()
        if mode:
            self.mode = mode
        self.turn_count = 0

    def aggregate_metrics(self):
        """Return session-level usage in the keys every client reads."""
        totals = dict(self.totals)
        prompt = totals["prompt_tokens"]
        ratio = 0.0
        if prompt:
            ratio = round(totals["cached_tokens"] / float(prompt), 4)
        return {
            "total_cost_usd": round(totals["cost_usd"], 6),
            "total_prompt_tokens": prompt,
            "total_completion_tokens": totals["completion_tokens"],
            "total_cached_tokens": totals["cached_tokens"],
            "cache_hit_ratio": ratio,
            "model_calls": totals["calls"],
            "execution_route": "neo",
            "verifier_tier": "none",
            "roles_invoked": ["owner"],
            "turns": self.turn_count,
        }

    def push_steering(self, text):
        """Take a message typed while a turn runs.

        ``/status`` is answered at once from the job table (no model call) with a
        ``hotfix_steer_reply`` event. Anything else reaches the owner as a
        notice at its next step, or waits for ``drain_steering`` when idle.
        """
        message = str(text or "").strip()
        if not message:
            return
        if is_status_request(message):
            self._emit({"type": "hotfix_steer_reply", "text": self.status_text()})
            return
        with self._lock:
            owner = self._owner
            if owner is not None:
                owner["inbox"].append(STEERING_PREFIX + message)
            else:
                self._steering.append(message)
        steer = self.extras.get("steer")
        if owner is not None and steer is not None:
            steer(message)

    def drain_steering(self):
        """Return and clear steering messages that never reached a running turn."""
        with self._lock:
            leftover = list(self._steering)
            self._steering = []
        return leftover

    def status_text(self):
        """Return the rendered status block (the engine's ``/status`` slash command reads it)."""
        return render_status(self.status_state())

    def status_state(self):
        """Return the plain dict ``status.render_status`` reads."""
        owner = self._owner
        steps = 0
        if owner is not None:
            steps = owner["stats"]["steps"]
        return {
            "running": owner is not None,
            "turn_started_s": self._turn_started_s,
            "steps": steps,
            "totals": dict(self.totals),
            "jobs": self.jobs.list(),
            "changed": sorted(self._changed),
            "mode": self.mode,
        }

    # ------------------------------------------------------------------ turns

    def run_turn(self, text, internal=False):
        """Run one turn and return ``{"reply", "suspended", "metrics", "changed_files"}``.

        ``internal`` marks a message the harness wrote (a background follow-up):
        the model sees it, the person's transcript does not.
        """
        message = str(text or "").strip()
        if message == STATUS_COMMAND:
            reply = self.status_text()
            return {"reply": reply, "suspended": False, "metrics": {}, "changed_files": []}

        if not self.cancel_event.is_set():
            self.interrupted_reply = None
        self.policy = policy_for(self.config)
        self.profile = self.policy["name"]
        if self.memory.is_suspended():
            # The resume hook runs first: it may replace a pasted key before anything records it.
            message = self.intercept_pending_answer(message)
            self.memory.resolve_suspension(decision={"answer": message})
        self._intercepted = None
        carried = self._carried_messages()
        if internal:
            message = "[Harness notice]\n%s Review the receipts, check the work, and tell the person the outcome." % message
            self.memory.add_msg("user", message, metadata={"internal": True, "control": "wake"})
        else:
            self.memory.add_msg("user", message)
        system_text = build_system_prefix(self.cwd, extra=self._prefix_extra(), frame=frame_for(self.policy))
        owner = new_agent(
            "owner",
            "owner",
            system_text,
            self.cancel_event,
            force_clones=bool(self.policy.get("writable_clones", self.policy.get("neo_force_clones", True))),
        )
        owner["messages"].extend(carried)
        before_turn = self.extras.get("before_turn")
        if before_turn is not None:
            owner["messages"].extend(before_turn(message) or [])
        owner["messages"].append({"role": "user", "content": self._expand(message)})
        with self._lock:
            for queued in self._steering:
                owner["inbox"].append(STEERING_PREFIX + queued)
            self._steering = []
            self._owner = owner
            self._changed = set()
            self._turn_started_s = time.time()

        rt = self._runtime(system_text)
        rt["land"] = make_land_state(self.cwd, message, self.policy, cache=self.workspace_cache)
        rt["workspace_cache"] = self.workspace_cache
        rt["task_text"] = message
        rt["artifact"] = new_artifact_state(self.cwd, self.policy, cache=self.workspace_cache)
        rt["clock"] = new_clock_state(self.policy, contained=bool((rt.get("graded") or {}).get("enabled")))
        attach_branch = self.extras.get("branch_attach")
        branch_state = attach_branch(self, rt, message, system_text) if attach_branch else {"enabled": False}
        protected = rt["tool_ctx"]["protected"]
        solution_path = os.path.join(self.cwd, "solution.py")
        solution_snapshot = None
        if self.policy["name"] == "eval" and os.path.isfile(solution_path):
            with open(solution_path, "rb") as handle:
                solution_snapshot = handle.read()
        max_steps = int(self.policy["max_steps"])
        self._emit({
            "type": "hotfix_neo_route",
            "profile": self.profile,
            "mode": self.mode,
            "model": str(self.config.get("default_model") or ""),
            "max_steps": max_steps,
            "wall_s": rt["wall_s"],
            "protected_tests": len(protected),
        })
        try:
            result = run_agent(owner, rt, max_steps)
            finish_reconcile = self.extras.get("branch_finish")
            if finish_reconcile:
                result = finish_reconcile(self, rt, branch_state, result)
        finally:
            restored = []
            if protected:
                restored = restore_baseline(self.cwd, protected)
            if solution_snapshot is not None and not os.path.isfile(solution_path):
                with open(solution_path, "wb") as handle:
                    handle.write(solution_snapshot)
                restored.append("solution.py")
            with self._lock:
                self._owner = None
            turn_end = self.extras.get("turn_end")
            if turn_end is not None:
                turn_end()
        self.turn_count += 1
        reply = result["reply"]
        suspended = result["stop_reason"] == "suspended"
        remembered = reply
        if result["stop_reason"] == "cancelled" and self.interrupted_reply is not None:
            # Keep exactly what the person saw, plus one marker line.
            shown = str(self.interrupted_reply or "").rstrip()
            marker = "[Interrupted by the person.]"
            remembered = (shown + "\n" + marker) if shown else marker
            reply = remembered
            result = dict(result, reply=reply)
        if suspended and not remembered.strip():
            # The next turn carries only text, so the question must be part of it.
            remembered = "I asked: %s" % rt["suspended"]
        self.memory.add_msg("assistant", remembered)
        changed = sorted(self._changed)
        jobs = self.jobs.list()
        clone_jobs = [job for job in jobs if job["kind"] == "agent" and job["started_s"] >= self._turn_started_s]
        shell_jobs = [job for job in jobs if job["kind"] == "shell" and job["started_s"] >= self._turn_started_s]
        metrics = {
            "stop_reason": result["stop_reason"],
            "steps": result["steps"],
            "elapsed_s": round(time.time() - self._turn_started_s, 1),
            "model_calls": owner["stats"]["calls"],
            "tool_calls": owner["stats"]["tool_calls"],
            "shell_jobs": len(shell_jobs),
            "background_jobs": len([job for job in shell_jobs if job["backgrounded"]]),
            "clones": len(clone_jobs),
            "restored_tests": restored,
        }
        land = rt.get("land") or {}
        metrics["empty_done_refused"] = bool(land.get("empty_done_refused"))
        metrics["kept_last_diff"] = bool(land.get("kept_last_diff"))
        metrics.update(self.aggregate_metrics())
        if clone_jobs:
            metrics["roles_invoked"] = ["owner", "clone"]
        clock = clock_summary(rt, result["stop_reason"], _budget_state(rt)[0])
        profile_id = (self.policy or {}).get("profile") or "neo-06"
        metrics["profile"] = profile_id
        metrics["attempts"] = int(result.get("attempts") or 0)
        metrics["kept_attempt"] = int(result.get("kept_attempt") or 1)
        metrics["doubt_at_close"] = result.get("doubt_at_close")
        if clock is not None:
            clock["profile"] = profile_id
            self._emit({"type": "hotfix_neo_clock", **clock})
            for key, value in clock.items():
                metrics["clock_" + key] = value
        else:
            lines = clock_lines(rt)
            metrics["clock_profile"] = profile_id
            for key, value in lines.items():
                metrics[key] = value
        self._emit({"type": "hotfix_neo_close", **metrics, "changed_files": changed})
        if self.policy.get("clones_at_reply") == "outlive":
            self._watch_background()
        return {"reply": reply, "suspended": suspended, "metrics": metrics, "changed_files": changed}

    # ------------------------------------------------------------------ background clones

    def _watch_background(self):
        """Start the one watcher thread when clones are still working after a reply."""
        with self._lock:
            if self._watcher is not None or not self.jobs.list(kind="agent", running_only=True):
                return
            self._watcher = threading.Thread(target=self._watch, daemon=True)
        self._watcher.start()

    def _watch(self):
        """Wait for the last background clone, then report once while the session is idle.

        A turn that starts meanwhile receives the receipts itself, as notices,
        so then there is nothing left to report. While a question is pending the
        watcher waits: the answer's turn will pick the receipts up.
        """
        while not self._closed:
            time.sleep(WATCH_TICK_S)
            with self._lock:
                if self._owner is not None or self.jobs.list(kind="agent", running_only=True):
                    continue
                if self.memory.is_suspended():
                    continue
                unread = [job for job in self.jobs.list(owner="owner", kind="agent") if not job["delivered"]]
                self._watcher = None
            if unread and self.on_background_done is not None:
                names = ", ".join("%s (%s)" % (job["job_id"], str(job["subject"])[:80]) for job in unread)
                self.on_background_done("Background work finished: %s." % names)
            return

    def stop_background(self, reason="stopped"):
        """Stop every clone, running now or left over from an earlier reply, without a follow-up."""
        for job in self.jobs.list(kind="agent"):
            if job["status"] == "running":
                self.jobs.stop(job["job_id"], reason)
            job["delivered"] = True

    def _price(self, usage, spec):
        """Return the cost of one call, counting calls whose price is unknown."""
        if not (spec or {}).get("cost") and (usage or {}).get("cost") is None:
            with self._lock:
                self.totals["unknown_price_calls"] = self.totals.get("unknown_price_calls", 0) + 1
        return self.price(usage, spec)

    def _carried_messages(self):
        """Return earlier person-visible exchanges from memory as plain chat messages."""
        out = []
        for msg in self.memory.get_msgs():
            role = msg.get("role")
            if role not in ("user", "assistant"):
                continue
            if (msg.get("metadata") or {}).get("internal"):
                continue
            content = str(msg.get("content") or "").strip()
            if not content:
                continue
            if len(content) > CARRIED_CHARS:
                content = content[:CARRIED_CHARS] + "\n[truncated]"
            out.append({"role": role, "content": content})
        return out[-CARRIED_MESSAGES:]

    def _prefix_extra(self):
        """Return the mode card and reply-language note appended to the system prefix."""
        parts = []
        if self.mode_card is not None:
            card = str(self.mode_card(self.mode) or "").strip()
            if card:
                parts.append("## Mode: %s\n%s" % (self.mode, card))
        if denied_tools(self.mode):
            parts.append("This mode is read-only: do not change files or run commands that change state.")
        if self.language:
            parts.append("Reply to the person in language %s." % self.language)
        prefix = self.extras.get("prefix")
        if prefix is not None:
            added = str(prefix(self.mode) or "").strip()
            if added:
                parts.append(added)
        return "\n\n".join(parts)

    def _expand(self, message):
        """Return ``message`` with a leading slash command replaced by what it stands for.

        Memory and the transcript keep what the person typed. Only the model sees
        the expanded text.
        """
        expand = self.extras.get("expand")
        if expand is None:
            return message
        return expand(message)

    def _runtime(self, system_text):
        """Build the per-turn runtime dict ``run_agent`` reads (see ``agent.py``)."""
        first_llm, spec = self.llm_builder(role="strategist")
        handed = {"first": True}
        sticky = "neo-%s" % self.session_id

        def make_llm():
            if handed["first"]:
                handed["first"] = False
                llm = first_llm
            else:
                llm = self.llm_builder(role="strategist")[0]
            if hasattr(llm, "bind_sticky_user"):
                llm.bind_sticky_user(sticky)
            return llm

        policy = self.policy
        protected = {}
        if policy["protect_baseline_tests"]:
            protected = load_baseline(self.cwd)
        git_baseline = ""
        if policy["require_change"]:
            git_baseline = _git_porcelain(self.cwd)
        tool_ctx = {
            "cwd": self.cwd,
            "policy": policy,
            "jobs": self.jobs,
            "env": child_env(policy, session_token="neo-%s" % self.session_id, cwd=self.cwd),
            "redact": self.extras.get("redact") or self.redact,
            "protected": protected,
            "changed": self._changed,
            "denied": denied_tools(self.mode),
            "write_guard": self.extras.get("write_guard"),
            "before_tool": self.extras.get("before_tool"),
            "read_alias": self.extras.get("read_alias"),
            "after_read": self.extras.get("after_read"),
        }
        tools = self.extras.get("tools")
        extra_tools = None
        if tools is not None:
            extra_tools = lambda agent: tools(agent, self.mode)
        max_parallel = int(policy["max_parallel_clones"])
        if _is_local(spec):
            max_parallel = 1
        return {
            "make_llm": make_llm,
            "price": lambda usage: self._price(usage, spec),
            "emit": self._emit,
            "jobs": self.jobs,
            "tool_ctx": tool_ctx,
            "system_text": system_text,
            "policy": policy,
            "params": {},
            "cap_tokens": int(self.config.get("per_agent_context_cap_tokens") or 128000),
            "started_s": time.time(),
            "wall_s": self.config.get("trial_wall_budget_seconds"),
            "token_budget": self.config.get("trial_token_budget"),
            "totals": self.totals,
            "lock": self._lock,
            "clones": {},
            "max_parallel_clones": max_parallel,
            "git_baseline": git_baseline,
            "graded": new_graded_state(self.cwd, self.config),
            "repairs": set(),
            "extra_tools": extra_tools,
            "voice": self.extras.get("voice"),
            "custom_agents": self.extras["agents"]() if self.extras.get("agents") else {},
            "checkpoint": self.extras.get("checkpoint"),
            "isolation": self.extras.get("isolation"),
            "session": self,
        }

    def close(self):
        """Stop every job (the process is ending or the workspace is being left)."""
        self._closed = True
        self.workspace_cache.stop()
        self.jobs.close()
        close_extras = self.extras.get("close")
        if close_extras is not None:
            close_extras()

def _is_local(spec):
    """Return True when the model itself is served on this machine (one clone at a time).

    SAGE points OpenRouter at the loopback TelemetryProxy, so a named cloud
    provider keeps the policy clone cap. Specs with no provider fall back to
    the hostname.
    """
    spec = spec or {}
    provider = str(spec.get("provider") or "").strip().lower()
    if provider in LOCAL_PROVIDERS or provider.startswith("local"):
        return True
    if provider:
        return False
    host = urlparse(str(spec.get("base_url") or "")).hostname or ""
    return host in LOCAL_HOSTS

def _git_porcelain(cwd):
    """Return ``git status --porcelain`` for ``cwd`` (``""`` outside a repository)."""
    try:
        proc = subprocess.run(["git", "status", "--porcelain"], cwd=cwd, capture_output=True, text=True, timeout=10)
    except (OSError, subprocess.SubprocessError):
        return ""
    if proc.returncode != 0:
        return ""
    return proc.stdout
