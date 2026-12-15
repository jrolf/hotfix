"""Canned scenarios (nested/parallel subagents + streamed code/diffs) and replayer for Neo V3."""

SCENARIO_RETRY = [
    # Parallel scout + researcher under Strategist
    {"delay": 0.08, "type": "parallel_open", "group": "recon", "label": "parallel · 2 specialists"},
    {"delay": 0.06, "type": "lane_open", "id": "scout", "role": "scout", "label": "Mapping tests and retry logic", "parent": None, "group": "recon"},
    {"delay": 0.08, "type": "lane_open", "id": "researcher", "role": "researcher", "label": "Checking cancel-event semantics", "parent": None, "group": "recon"},
    {"delay": 0.28, "type": "lane_step", "id": "scout", "text": "scan tests/test_retry.py"},
    {"delay": 0.22, "type": "lane_step", "id": "researcher", "text": "read threading.Event.wait docs"},
    {"delay": 0.26, "type": "lane_step", "id": "scout", "text": "read llm_factory.py:195-240"},
    {"delay": 0.24, "type": "lane_close", "id": "researcher", "summary": "verified cancel-poll contract", "duration": 2, "actions": 1},
    {"delay": 0.20, "type": "lane_close", "id": "scout", "summary": "mapped tests/ and llm_factory.py", "duration": 3, "actions": 2},
    {"delay": 0.10, "type": "parallel_fold", "group": "recon", "ids": ["scout", "researcher"]},

    {"delay": 0.20, "type": "prose_delta", "delta": "The retry ceiling test passes when `time.monotonic` is mocked, "},
    {"delay": 0.18, "type": "prose_delta", "delta": "but `worker.join(timeout)` blocks a full turn on cancel. "},
    {"delay": 0.18, "type": "prose_delta", "delta": "I will switch cancel-bound waits to a 0.25s poll loop.\n\n"},

    # Builder, which in turn spawns a nested Verifier subagent
    {"delay": 0.20, "type": "lane_open", "id": "builder", "role": "builder", "label": "Updating cancel polling", "parent": None, "group": None},
    {"delay": 0.30, "type": "lane_step", "id": "builder", "text": "edit llm_factory.py"},

    # Streamed diff card
    {"delay": 0.12, "type": "diff_open", "id": "diff1", "path": "llm_factory.py", "added": 9, "removed": 4},
    {"delay": 0.08, "type": "diff_line", "id": "diff1", "line": ("210", "-", "    worker.join(eff_timeout_s)")},
    {"delay": 0.08, "type": "diff_line", "id": "diff1", "line": ("210", "+", "    if self._cancel_event is None:")},
    {"delay": 0.08, "type": "diff_line", "id": "diff1", "line": ("211", "+", "        worker.join(timeout=eff_timeout_s)")},
    {"delay": 0.08, "type": "diff_line", "id": "diff1", "line": ("212", "+", "    else:")},
    {"delay": 0.08, "type": "diff_line", "id": "diff1", "line": ("213", "+", "        waited = 0.0")},
    {"delay": 0.08, "type": "diff_line", "id": "diff1", "line": ("214", "+", "        while waited < eff_timeout_s:")},
    {"delay": 0.08, "type": "diff_line", "id": "diff1", "line": ("215", "+", "            if self._cancel_event.is_set():")},
    {"delay": 0.08, "type": "diff_line", "id": "diff1", "line": ("216", "+", "                raise TurnCancelled()")},
    {"delay": 0.08, "type": "diff_line", "id": "diff1", "line": ("217", "+", "            worker.join(timeout=0.25)")},
    {"delay": 0.08, "type": "diff_line", "id": "diff1", "line": ("218", "+", "            waited += 0.25")},
    {"delay": 0.06, "type": "diff_end", "id": "diff1"},

    {"delay": 0.10, "type": "file_changed", "path": "llm_factory.py", "added": 9, "removed": 4},
    {"delay": 0.25, "type": "lane_step", "id": "builder", "text": "edit test_retry.py"},
    {"delay": 0.12, "type": "file_changed", "path": "test_retry.py", "added": 3, "removed": 0},

    # Nested Verifier spawned by Builder
    {"delay": 0.18, "type": "lane_open", "id": "verifier", "role": "verifier", "label": "Running pytest suite", "parent": "builder", "group": None},
    {"delay": 0.35, "type": "lane_step", "id": "verifier", "text": "pytest tests/test_retry.py -q"},
    {"delay": 0.28, "type": "lane_close", "id": "verifier", "summary": "38 passed in 1.4s", "duration": 4, "actions": 1},
    {"delay": 0.15, "type": "lane_close", "id": "builder", "summary": "edited llm_factory.py and test_retry.py", "duration": 11, "actions": 4},
    {"delay": 0.12, "type": "usage", "turn_cost": 0.022, "session_cost": 0.022, "context_used": 42000},

    # Streamed code block
    {"delay": 0.10, "type": "code_open", "id": "code1", "lang": "python"},
    {"delay": 0.10, "type": "code_delta", "id": "code1", "delta": "def wait_with_cancel(worker, timeout_s, cancel_event):\n"},
    {"delay": 0.10, "type": "code_delta", "id": "code1", "delta": "    waited = 0.0\n    while waited < timeout_s:\n"},
    {"delay": 0.10, "type": "code_delta", "id": "code1", "delta": "        if cancel_event.is_set():\n            raise TurnCancelled()\n"},
    {"delay": 0.10, "type": "code_delta", "id": "code1", "delta": "        worker.join(timeout=0.25)\n        waited += 0.25"},
    {"delay": 0.08, "type": "code_end", "id": "code1"},

    {"delay": 0.18, "type": "prose_delta", "delta": "All 38 tests pass. The unbound path keeps `worker.join(timeout=eff_timeout_s)` so mocked-clock ceiling tests stay deterministic."},
    {"delay": 0.12, "type": "usage", "turn_cost": 0.031, "session_cost": 0.031, "context_used": 61000},
    {"delay": 0.12, "type": "turn_end", "status": "Done", "duration": 18, "trace_id": "7fK2m9Qp1xR4vN8z"},
]

SCENARIO_QUESTION = [
    {"delay": 0.12, "type": "prose_delta", "delta": "I found two ways to wire the config loader. Before editing, which posture do you want?\n\n"},
    {
        "delay": 0.20,
        "type": "question",
        "qid": "q1",
        "prompt": "How should project config handle an unknown flag?",
        "options": [
            {"id": "strict", "label": "1  Fail fast and stop loading (Recommended)"},
            {"id": "warn", "label": "2  Log a warning and continue"},
            {"id": "ignore", "label": "3  Ignore unknown flags silently"},
        ],
    },
    {"delay": 0.15, "type": "lane_open", "id": "builder2", "role": "builder", "label": "Applying config rule", "parent": None, "group": None},
    {"delay": 0.30, "type": "lane_step", "id": "builder2", "text": "edit config_loader.py"},
    {"delay": 0.12, "type": "file_changed", "path": "config_loader.py", "added": 5, "removed": 1},
    {"delay": 0.25, "type": "lane_close", "id": "builder2", "summary": "updated config_loader.py", "duration": 4, "actions": 2},
    {"delay": 0.18, "type": "prose_delta", "delta": "Applied your choice to `config_loader.py` and verified the parser tests."},
    {"delay": 0.12, "type": "usage", "turn_cost": 0.014, "session_cost": 0.045, "context_used": 68000},
    {"delay": 0.12, "type": "turn_end", "status": "Done", "duration": 6, "trace_id": "3aB9c2Lm8wQ5zP1k"},
]

# Live steering: the person steers while two specialists run. The Strategist answers at
# once in the steer card (side reply on the "steer" channel) and lets the lanes finish,
# mirroring the harness events steering_queued -> steering_applied -> hotfix_steer_reply.
SCENARIO_STEER = [
    {"delay": 0.10, "type": "lane_open", "id": "scout3", "role": "scout", "label": "Mapping the session store", "parent": None, "group": None},
    {"delay": 0.06, "type": "lane_open", "id": "researcher3", "role": "researcher", "label": "Checking sqlite locking rules", "parent": None, "group": None},
    {"delay": 0.25, "type": "lane_step", "id": "scout3", "text": "read store.py"},
    {"delay": 0.20, "type": "steer_open", "text": "Keep the JSON format, no sqlite."},
    {"delay": 0.30, "type": "steer_received", "text": "Keep the JSON format, no sqlite."},
    {"delay": 0.10, "type": "steer_delta", "delta": "Understood, the store stays JSON. "},
    {"delay": 0.12, "type": "steer_delta", "delta": "The scout's map is still useful, so I'll let both finish "},
    {"delay": 0.12, "type": "steer_delta", "delta": "and drop the sqlite notes when they report back."},
    {"delay": 0.10, "type": "steer_reply_end", "decision": "continue", "text": ""},
    {"delay": 0.30, "type": "lane_step", "id": "researcher3", "text": "web_search sqlite WAL locking"},
    {"delay": 0.25, "type": "lane_close", "id": "scout3", "summary": "mapped store.py", "duration": 3, "actions": 2},
    {"delay": 0.20, "type": "lane_close", "id": "researcher3", "summary": "locking notes (set aside)", "duration": 4, "actions": 2},
    {"delay": 0.18, "type": "prose_delta", "delta": "Kept the JSON store as you asked; the session writes now go through one atomic rename."},
    {"delay": 0.12, "type": "turn_end", "status": "Done", "duration": 9, "trace_id": "5cD1e8Rk2vT7yW3q"},
]

SCENARIOS = {"retry": SCENARIO_RETRY, "question": SCENARIO_QUESTION, "steer": SCENARIO_STEER}


class ScriptReplayer:
    """Timer-driven replayer that feeds canned events into the UI without threads."""

    def __init__(self, app, speed=1.0):
        self._app = app
        self._speed = max(float(speed or 1.0), 0.1)
        self._events = []
        self._index = 0
        self._running = False
        self._paused = False
        self._timer = None
        self._on_event = None
        self._on_finish = None

    @property
    def running(self):
        """Return True while a scenario is active or waiting on a question."""
        return self._running

    def start(self, events, on_event, on_finish):
        """Start replaying ``events`` from the beginning."""
        self.stop(silent=True)
        self._events = list(events)
        self._index = 0
        self._running = True
        self._paused = False
        self._on_event = on_event
        self._on_finish = on_finish
        self._schedule_next()

    def pause(self):
        """Pause the replayer while waiting for a user choice."""
        self._paused = True
        if self._timer is not None:
            self._timer.stop()
            self._timer = None

    def resume(self):
        """Resume a paused scenario."""
        if not self._running or not self._paused:
            return
        self._paused = False
        self._schedule_next()

    def stop(self, silent=False):
        """Halt the active replay immediately."""
        if self._timer is not None:
            self._timer.stop()
            self._timer = None
        was_running = self._running
        self._running = False
        self._paused = False
        if not silent and was_running and callable(self._on_finish):
            self._on_finish(True)

    def _schedule_next(self):
        """Schedule the next event timer based on its delay and replay speed."""
        if not self._running or self._paused:
            return
        if self._index >= len(self._events):
            self._running = False
            if callable(self._on_finish):
                self._on_finish(False)
            return
        ev = self._events[self._index]
        delay = max(float(ev.get("delay") or 0.05) / self._speed, 0.005)
        self._timer = self._app.set_timer(delay, self._step)

    def _step(self):
        """Emit the current event and advance to the next."""
        self._timer = None
        if not self._running or self._paused or self._index >= len(self._events):
            return
        ev = self._events[self._index]
        self._index += 1
        if callable(self._on_event):
            self._on_event(ev)
        if ev.get("type") == "question":
            self.pause()
            return
        self._schedule_next()
