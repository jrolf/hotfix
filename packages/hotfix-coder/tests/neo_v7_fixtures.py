"""Shared helpers for the Neo V7 unit tests.

``FakeEngine`` is the minimal ``SessionEngine`` stub used by remaining V7 unit tests.
``build_synthetic_session`` drives ``NeoV7App._on_ui_event`` with scripted engine events
so a caller that already holds a mounted app can build conversations without a model.
The default unit battery does not mount that app. See ``docs/TESTING.md``. The event
shapes are the same ones the demo (``--shots``) code in ``neo_v7/app.py`` uses.
"""

from types import SimpleNamespace


def build_synthetic_session(app, turns, thought_chars=0):
    """Append ``turns`` finished turns to ``app`` through scripted UI events.

    Each turn is a user message, a short thought (``thought_chars`` characters long when
    given), a tool row, a few prose paragraphs, and a turn end. Call only from a
    non-unit caller that already holds a mounted app. Default-gate unit tests do
    not mount Textual. Example::

        build_synthetic_session(app, 50)
        build_synthetic_session(app, 1, thought_chars=200000)
    """
    ev = app._on_ui_event
    for n in range(1, int(turns) + 1):
        ev({"type": "user_message", "text": "Question %d about the runner." % n, "stamp": "12:00:00.00"})
        if thought_chars:
            sentence = "Weighing the retry policy against the queue depth. "
            thought = (sentence * (int(thought_chars) // len(sentence) + 1))[: int(thought_chars)]
        else:
            thought = "Checking point %d." % n
        ev({"type": "thinking_delta", "hop": 0, "role": "strategist", "delta": thought})
        body = "\n\n".join("Point %d.%d: the runner keeps its state in one place." % (n, k) for k in range(1, 4))
        ev({"type": "prose_delta", "delta": body})
        ev({"type": "turn_end", "status": "Done", "duration": 2, "turn_cost": 0.001, "trace_id": "", "ok": True})
        app._flush_stream_queues()


class FakeEngine:
    """Minimal ``SessionEngine`` stub emitting real engine event dicts."""

    def __init__(self):
        self._listeners = []
        self._running = False
        self.submitted = []
        self.answered = []
        self.aborted = 0
        self.rewound = []
        self.slash_calls = []
        self.capabilities = set()
        self.shown_steps = []
        self.languages = []
        self.set_model_calls = []
        self.session = SimpleNamespace(
            provider="openrouter",
            model="deepseek/deepseek-v4.1-flash-1017",
            mode="agent",
            cwd="/tmp/scratch",
            session_id="sess-test-1234",
            config={"default_thinking_level": "medium", "theme": "crimson"},
        )

    def add_listener(self, fn):
        self._listeners.append(fn)

    def remove_listener(self, fn):
        if fn in self._listeners:
            self._listeners.remove(fn)

    def emit(self, event):
        for fn in list(self._listeners):
            fn(event)

    def is_running(self):
        return self._running

    def submit(self, text):
        self.submitted.append(text)
        self._running = True
        self.emit({"type": "hotfix_user_message", "text": text, "local_time": "14:00:00.00"})
        return {"started": True}

    def answer(self, value, request_id=None):
        self.answered.append((value, request_id))

    def abort(self):
        self.aborted += 1
        self._running = False

    def declare_client_capabilities(self, capabilities):
        self.capabilities = set(capabilities)

    def set_language(self, language):
        self.languages.append(language)

    def note_next_steps_shown(self, steps):
        self.shown_steps.append(list(steps))

    def rewind(self, turn_index):
        self.rewound.append(turn_index)
        return {"turn_index": turn_index, "removed_text": "", "turns": turn_index - 1}

    def handle_slash(self, text):
        self.slash_calls.append(text)
        return {"output": "Slash handled: " + text, "quit": False}

    def set_mode(self, mode):
        self.session.mode = mode
        self.emit({"type": "mode_changed", "mode": mode})
        return mode

    def set_name(self, name):
        self.session_name = str(name or "").strip()[:60]
        return self.session_name

    def state(self):
        return {"name": getattr(self, "session_name", ""), "sessionId": self.session.session_id}

    def set_model(self, provider, model):
        self.session.provider = provider
        self.session.model = model
        self.set_model_calls.append((provider, model))
        self.emit({"type": "model_changed", "provider": provider, "model": model, "current": self.current_model()})

    def current_model(self):
        """Same shape as ``SessionEngine.current_model()``; local when the provider is."""
        is_local = self.session.provider in ("ai-server-01", "mlx", "ollama", "vllm", "local-8000")
        thinking = str(self.session.config.get("thinking_effective") or self.session.config.get("default_thinking_level") or "medium")
        levels = list(self.session.config.get("thinking_levels") or ["off", "low", "medium", "high"])
        return {
            "provider": self.session.provider,
            "model": self.session.model,
            "name": self.session.model,
            "provider_name": self.session.provider,
            "base_url": "http://localhost:8741/v1" if is_local else "https://openrouter.ai/api/v1",
            "is_local": is_local,
            "thinking_effective": thinking,
            "thinking_levels": levels,
            "thinking_reason": "fixture",
        }

    def set_thinking_level(self, level):
        self.session.config["default_thinking_level"] = level
        self.emit({"type": "thinking_level_changed", "level": level})
        return level

    def set_theme(self, name, persist=True):
        self.session.config["theme"] = name

    def parse_model_target(self, raw):
        return ("openrouter", str(raw).strip())

    def list_models(self):
        return [
            {"id": "deepseek/deepseek-v4.1-flash-1017", "provider": "openrouter", "provider_name": "OpenRouter", "cost": {"input": 0.14, "output": 0.28}, "contextWindow": 131072},
            {"id": "anthropic/claude-sonnet-5.5", "provider": "openrouter", "provider_name": "OpenRouter", "cost": {"input": 3.0, "output": 15.0}, "contextWindow": 200000},
            {"id": "claude-sonnet-5-5", "provider": "anthropic", "provider_name": "Anthropic", "name": "Claude Sonnet 5.5", "cost": {"input": 2.0, "output": 10.0}, "contextWindow": 1000000},
        ]

    def list_sessions(self):
        return []

    def visible_messages(self):
        return []

    def log_events(self, limit=150):
        return [{"local_time": "14:00:00", "type": "boot", "text": "FakeEngine ready"}]

    def transcript_markdown(self):
        return "# Transcript\n\nHello"
