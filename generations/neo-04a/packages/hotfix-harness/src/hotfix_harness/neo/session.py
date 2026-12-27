"""``NeoSession``: the object the conversation engine drives, wrapping one owner agent per turn.

``NeoSession`` offers the surface the conversation engine already drives.
State lives in ThoughtFlow ``MEMORY``. ``session_factory.build_session``
injects model construction, pricing, redaction, and mode cards.
"""

import os
import subprocess
import tempfile
import threading
import time
from urllib.parse import urlparse

from thoughtflow import MEMORY

from hotfix_harness.neo import events
from hotfix_harness.neo.agent import _budget_state, make_land_state, new_agent, new_artifact_state, run_agent
from hotfix_harness.neo.clock import clock_summary, new_clock_state
from hotfix_harness.neo.context import build_system_prefix
from hotfix_harness.neo.graded import new_graded_state
from hotfix_harness.neo.jobs import JobTable
from hotfix_harness.neo.policy import child_env, denied_tools, load_baseline, policy_for, restore_baseline
from hotfix_harness.neo.status import render_status, running_summary

CARRIED_MESSAGES = 20
CARRIED_CHARS = 6000
STATUS_COMMAND = "/status"
# Short questions answered from the job table like ``/status``: a fixed list, never a model guess.
STATUS_PHRASES = (
    "status", "status?", "what are you doing", "what are you doing?", "what's running",
    "what's running?", "what is running?", "how's it going?", "how is it going?", "progress?",
)
LOCAL_HOSTS = ("localhost", "127.0.0.1", "0.0.0.0", "::1")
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
    returns the mode's prompt card; ``skills`` holds the loader's ``catalog()``
    and ``expand(message)``. Only ``llm_builder`` is required.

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
        skills=None,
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
        self.skills = skills
        self.home_dir = home_dir
        self.memory = MEMORY()
        self.policy = policy_for(config)
        self.profile = self.policy["name"]
        default_mode = "coder" if self.profile == "interactive" else "auto"
        self.mode = str(config.get("session_mode") or default_mode)
        self.language = None
        self.client_capabilities = set()
        self.jobs = JobTable(tempfile.mkdtemp(prefix="neo-jobs-"), self.policy)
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
                owner["inbox"].append("Steering from the person: %s" % message)
            else:
                self._steering.append(message)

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

    def run_turn(self, text):
        """Run one turn and return ``{"reply", "suspended", "metrics", "changed_files"}``."""
        message = str(text or "").strip()
        if message == STATUS_COMMAND:
            reply = self.status_text()
            return {"reply": reply, "suspended": False, "metrics": {}, "changed_files": []}

        self.policy = policy_for(self.config)
        self.profile = self.policy["name"]
        carried = self._carried_messages()
        self.memory.add_msg("user", message)
        system_text = build_system_prefix(self.cwd, extra=self._prefix_extra())
        owner = new_agent(
            "owner",
            "owner",
            system_text,
            self.cancel_event,
            force_clones=bool(self.policy.get("neo_force_clones", True)),
        )
        owner["messages"].extend(carried)
        owner["messages"].append({"role": "user", "content": self._expand_skill(message)})
        with self._lock:
            for queued in self._steering:
                owner["inbox"].append("Steering from the person: %s" % queued)
            self._steering = []
            self._owner = owner
            self._changed = set()
            self._turn_started_s = time.time()

        rt = self._runtime(system_text)
        rt["land"] = make_land_state(self.cwd, message, self.policy)
        rt["task_text"] = message
        rt["artifact"] = new_artifact_state(self.cwd, self.policy)
        rt["clock"] = new_clock_state(self.policy, contained=bool((rt.get("graded") or {}).get("enabled")))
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
        self.turn_count += 1
        reply = result["reply"]
        self.memory.add_msg("assistant", reply)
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
        if clock is not None:
            self._emit({"type": "hotfix_neo_clock", **clock})
            for key, value in clock.items():
                metrics["clock_" + key] = value
        self._emit({"type": "hotfix_neo_close", **metrics, "changed_files": changed})
        return {"reply": reply, "suspended": False, "metrics": metrics, "changed_files": changed}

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
        # Eval sessions get no catalog, so their prompt is unchanged by the loader.
        if self.skills is not None and self.profile == "interactive":
            catalog = self.skills["catalog"]()
            if catalog:
                parts.append(catalog)
        return "\n\n".join(parts)

    def _expand_skill(self, message):
        """Return ``message`` with a leading ``/skill args`` replaced by that skill's body.

        Memory and the transcript keep what the person typed. Only the model sees
        the expanded text.
        """
        if self.skills is None or self.profile != "interactive":
            return message
        return self.skills["expand"](message)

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
            "redact": self.redact,
            "protected": protected,
            "changed": self._changed,
            "denied": denied_tools(self.mode),
        }
        max_parallel = int(policy["max_parallel_clones"])
        if _is_local(spec):
            max_parallel = 1
        return {
            "make_llm": make_llm,
            "price": lambda usage: self.price(usage, spec),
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
        }

    def close(self):
        """Stop every job (the process is ending or the workspace is being left)."""
        self.jobs.close()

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
