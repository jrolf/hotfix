"""Canned scenarios and timer-driven replayer for the Neo Demo."""

SCENARIO_RETRY = [
    {"delay": 0.08, "type": "lane_open", "id": "scout", "role": "scout", "label": "Mapping tests and retry logic"},
    {"delay": 0.35, "type": "lane_step", "id": "scout", "text": "scan tests/test_retry.py"},
    {"delay": 0.40, "type": "lane_step", "id": "scout", "text": "read llm_factory.py:195-240"},
    {"delay": 0.35, "type": "lane_close", "id": "scout", "summary": "mapped tests/ and llm_factory.py", "duration": 3, "actions": 2},
    {"delay": 0.25, "type": "prose_delta", "delta": "The retry ceiling test passes when `time.monotonic` is mocked, "},
    {"delay": 0.20, "type": "prose_delta", "delta": "but `worker.join(timeout)` blocks a full turn on cancel. "},
    {"delay": 0.20, "type": "prose_delta", "delta": "I will switch cancel-bound waits to a 0.25s poll loop.\n\n"},
    {"delay": 0.25, "type": "lane_open", "id": "builder", "role": "builder", "label": "Updating cancel polling"},
    {"delay": 0.40, "type": "lane_step", "id": "builder", "text": "edit llm_factory.py"},
    {
        "delay": 0.30,
        "type": "diff",
        "path": "llm_factory.py",
        "added": 9,
        "removed": 4,
        "hunks": [
            ("210", "-", "    worker.join(eff_timeout_s)"),
            ("210", "+", "    if self._cancel_event is None:"),
            ("211", "+", "        worker.join(timeout=eff_timeout_s)"),
            ("212", "+", "    else:"),
            ("213", "+", "        waited = 0.0"),
            ("214", "+", "        while waited < eff_timeout_s:"),
            ("215", "+", "            if self._cancel_event.is_set():"),
            ("216", "+", "                raise TurnCancelled()"),
            ("217", "+", "            worker.join(timeout=0.25)"),
            ("218", "+", "            waited += 0.25"),
        ],
    },
    {"delay": 0.10, "type": "file_changed", "path": "llm_factory.py", "added": 9, "removed": 4},
    {"delay": 0.35, "type": "lane_step", "id": "builder", "text": "edit test_retry.py"},
    {"delay": 0.15, "type": "file_changed", "path": "test_retry.py", "added": 3, "removed": 0},
    {"delay": 0.30, "type": "lane_close", "id": "builder", "summary": "edited llm_factory.py and test_retry.py", "duration": 11, "actions": 4},
    {"delay": 0.15, "type": "usage", "turn_cost": 0.022, "session_cost": 0.022, "context_used": 42000},
    {"delay": 0.25, "type": "lane_open", "id": "verifier", "role": "verifier", "label": "Running pytest suite"},
    {"delay": 0.45, "type": "lane_step", "id": "verifier", "text": "pytest tests/test_retry.py -q"},
    {"delay": 0.35, "type": "lane_close", "id": "verifier", "summary": "38 passed in 1.4s", "duration": 4, "actions": 1},
    {
        "delay": 0.20,
        "type": "code_block",
        "lang": "python",
        "code": (
            "def wait_with_cancel(worker, timeout_s, cancel_event):\n"
            "    waited = 0.0\n"
            "    while waited < timeout_s:\n"
            "        if cancel_event.is_set():\n"
            "            raise TurnCancelled()\n"
            "        worker.join(timeout=0.25)\n"
            "        waited += 0.25"
        ),
    },
    {"delay": 0.20, "type": "prose_delta", "delta": "All 38 tests pass. The unbound path keeps `worker.join(timeout=eff_timeout_s)` so mocked-clock ceiling tests stay deterministic."},
    {"delay": 0.15, "type": "usage", "turn_cost": 0.031, "session_cost": 0.031, "context_used": 61000},
    {"delay": 0.15, "type": "turn_end", "status": "Done", "duration": 18, "tests_line": "tests: 38 passed", "trace_id": "7fK2m9Qp1xR4vN8z"},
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
    {"delay": 0.15, "type": "lane_open", "id": "builder2", "role": "builder", "label": "Applying config rule"},
    {"delay": 0.35, "type": "lane_step", "id": "builder2", "text": "edit config_loader.py"},
    {"delay": 0.15, "type": "file_changed", "path": "config_loader.py", "added": 5, "removed": 1},
    {"delay": 0.30, "type": "lane_close", "id": "builder2", "summary": "updated config_loader.py", "duration": 4, "actions": 2},
    {"delay": 0.20, "type": "prose_delta", "delta": "Applied your choice to `config_loader.py` and verified the parser tests."},
    {"delay": 0.15, "type": "usage", "turn_cost": 0.014, "session_cost": 0.045, "context_used": 68000},
    {"delay": 0.15, "type": "turn_end", "status": "Done", "duration": 6, "tests_line": "tests: 12 passed", "trace_id": "3aB9c2Lm8wQ5zP1k"},
]

SCENARIOS = [SCENARIO_RETRY, SCENARIO_QUESTION]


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
