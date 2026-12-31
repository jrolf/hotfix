"""A ledger that gives each play branch a share of the remaining budget.

Each branch gets its own clock, using the profile's clock lines. A branch
that exceeds its share is stopped and recorded.
"""

import time


class BranchBudget:
    """One branch's share of tokens and seconds, plus what it has spent."""

    def __init__(self, name, tokens, seconds, clock_lines=None):
        """Start a branch budget. ``clock_lines`` are the profile clock fractions."""
        self.name = str(name)
        self.tokens = float(tokens or 0)
        self.seconds = float(seconds or 0)
        self.clock_lines = dict(clock_lines or {})
        self.spent_tokens = 0.0
        self.started_s = time.time()
        self.stopped = False
        self.stop_reason = ""

    def note_tokens(self, count):
        """Add ``count`` tokens to this branch's spend."""
        self.spent_tokens += float(count or 0)

    def elapsed_s(self):
        """Return seconds since this branch started."""
        return time.time() - self.started_s

    def fraction(self):
        """Return the larger of the token share and the wall share already used."""
        token_share = 0.0
        wall_share = 0.0
        if self.tokens > 0:
            token_share = self.spent_tokens / self.tokens
        if self.seconds > 0:
            wall_share = self.elapsed_s() / self.seconds
        if token_share > wall_share:
            return token_share
        return wall_share

    def exceeded(self):
        """Return True when this branch has used its whole share."""
        return self.fraction() >= 1.0

    def stop(self, reason):
        """Mark the branch stopped and record why."""
        self.stopped = True
        self.stop_reason = str(reason or "stopped")

    def record(self):
        """Return a plain dict of this branch's spend."""
        return {
            "name": self.name,
            "tokens": self.tokens,
            "seconds": self.seconds,
            "spent_tokens": self.spent_tokens,
            "elapsed_s": round(self.elapsed_s(), 3),
            "fraction": round(self.fraction(), 4),
            "stopped": self.stopped,
            "stop_reason": self.stop_reason,
        }


class PlayBudget:
    """Split the remaining trial budget across the branches of one play."""

    def __init__(self, remaining_tokens, remaining_seconds, branch_count, share=1.0, min_share=0.15, clock_lines=None):
        """Create one ledger. ``share`` is the fraction of the remainder the play may spend."""
        self.remaining_tokens = float(remaining_tokens or 0)
        self.remaining_seconds = float(remaining_seconds or 0)
        self.branch_count = max(1, int(branch_count or 1))
        self.share = float(share or 1.0)
        self.min_share = float(min_share or 0.15)
        self.clock_lines = dict(clock_lines or {})
        self.branches = {}

    def affordable(self):
        """Return True when each branch can be given at least the minimum share."""
        if self.branch_count <= 0:
            return False
        each = self.share / float(self.branch_count)
        return each >= self.min_share

    def open_branch(self, name):
        """Give ``name`` its share and return the branch budget."""
        tokens = 0.0
        seconds = 0.0
        if self.branch_count:
            tokens = self.remaining_tokens * self.share / float(self.branch_count)
            seconds = self.remaining_seconds * self.share / float(self.branch_count)
        branch = BranchBudget(name, tokens, seconds, self.clock_lines)
        self.branches[name] = branch
        return branch

    def stop_if_exceeded(self, name):
        """Stop ``name`` when it has used its share. Return True when it was stopped."""
        branch = self.branches.get(name)
        if branch is None:
            return False
        if branch.exceeded():
            branch.stop("share_exhausted")
            return True
        return False

    def records(self):
        """Return one spend record per branch."""
        return [branch.record() for branch in self.branches.values()]
