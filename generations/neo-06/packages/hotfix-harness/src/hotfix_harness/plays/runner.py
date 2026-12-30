"""Start play branches, wait for the quorum, stop the rest, and record the play.

Branches run as jobs in the existing job table when a table is given. The
runner itself can also drive plain callables, which is what the unit tests
use. One ``hotfix_play`` event is emitted per play.
"""

import threading
import time


class PlayRunner:
    """Run a set of branches and close when the quorum has finished."""

    def __init__(self, play, branches, quorum, emit=None, selector=""):
        """``branches`` is a list of ``{"name", "run"}`` where ``run`` is a callable."""
        self.play = str(play)
        self.branches = list(branches or [])
        self.quorum = max(1, int(quorum or 1))
        self.emit = emit
        self.selector = str(selector or "")
        self.results = {}
        self.stopped = []
        self._lock = threading.Lock()

    def run(self):
        """Start every branch, wait for the quorum, stop the rest, and return the results."""
        threads = []
        for branch in self.branches:
            thread = threading.Thread(target=self._run_one, args=(branch,), daemon=True)
            threads.append(thread)
            thread.start()
        deadline = time.time() + 30
        while time.time() < deadline:
            with self._lock:
                finished = len(self.results)
            if finished >= self.quorum:
                break
            time.sleep(0.01)
        for branch in self.branches:
            name = branch["name"]
            if name not in self.results:
                stop = branch.get("stop")
                if stop:
                    stop()
                self.stopped.append(name)
        for thread in threads:
            thread.join(timeout=1)
        winner = self._winner()
        event = {
            "type": "hotfix_play",
            "play": self.play,
            "branches": len(self.branches),
            "quorum": self.quorum,
            "selector": self.selector,
            "winner": winner,
            "stopped": list(self.stopped),
            "costs": {name: (self.results.get(name) or {}).get("cost") for name in [b["name"] for b in self.branches]},
        }
        if self.emit:
            self.emit(event)
        return {"results": dict(self.results), "stopped": list(self.stopped), "winner": winner, "event": event}

    def _run_one(self, branch):
        """Run one branch and store its result unless it was stopped first."""
        name = branch["name"]
        try:
            result = branch["run"]()
        except Exception as exc:
            result = {"ok": False, "error": str(exc)}
        with self._lock:
            if name in self.stopped:
                return
            self.results[name] = result if isinstance(result, dict) else {"ok": True, "value": result}

    def _winner(self):
        """Return the first finished branch name, or ``""`` when none finished."""
        for branch in self.branches:
            if branch["name"] in self.results:
                return branch["name"]
        return ""
