"""Rate-limited simulated streaming queue for batched LLM text and thought deltas."""

from hotfix_coder.neo_v6.tokens import (
    STREAM_BATCH_THRESHOLD,
    STREAM_CHARS_PER_TICK,
    STREAM_TICK_SECONDS,
)


class RevealQueue:
    """Paces batched text/thought deltas into a sink callable at a steady character rate."""

    def __init__(
        self,
        sink,
        app=None,
        threshold=STREAM_BATCH_THRESHOLD,
        chars_per_tick=STREAM_CHARS_PER_TICK,
        tick_seconds=STREAM_TICK_SECONDS,
    ):
        """Initialize a reveal queue writing slices to ``sink``."""
        self._sink = sink
        self._app = app
        self._threshold = int(threshold)
        self._chars_per_tick = int(chars_per_tick)
        self._tick_seconds = float(tick_seconds)
        self._pending = ""
        self._timer = None

    @property
    def pending(self):
        """Return the unrevealed buffer string."""
        return self._pending

    def feed(self, text):
        """Append ``text`` to the pending buffer and start the reveal timer if needed."""
        chunk = str(text or "")
        if not chunk:
            return
        self._pending += chunk
        if self._timer is None and self._app is not None:
            self._timer = self._app.set_interval(self._tick_seconds, self.tick)

    def tick(self):
        """Reveal one slice (or the whole buffer if small) to ``self._sink``."""
        if not self._pending:
            self._stop_timer()
            return
        if len(self._pending) <= self._threshold:
            chunk = self._pending
            self._pending = ""
            self._sink(chunk)
            self._stop_timer()
            return
        # A huge backlog (pasted logs, long tool output) reveals at 2x so the view catches up
        # without abandoning the steady reading rhythm.
        step = self._chars_per_tick
        if len(self._pending) > 4000:
            step = self._chars_per_tick * 2
        chunk = self._pending[:step]
        self._pending = self._pending[step:]
        self._sink(chunk)
        if not self._pending:
            self._stop_timer()

    def flush(self):
        """Immediately emit all pending text and stop the reveal timer."""
        if self._pending:
            chunk = self._pending
            self._pending = ""
            self._sink(chunk)
        self._stop_timer()

    def _stop_timer(self):
        """Stop and clear the interval timer if running."""
        if self._timer is not None:
            try:
                self._timer.stop()
            except Exception:
                pass
            self._timer = None
