"""One rule for highlighted text in Neo V7: only conversation content can be selected.

Textual lets every widget be highlighted unless it opts out, so interface chrome
(titles, hints, cards, fields) kept showing stray highlights: a text field selects its
whole value when focused, a highlight stayed attached to a reused widget across a page
change, and a screen left armed by a press with no release painted a highlight on a
later pointer move.  Rather than opt every widget out one by one, ``NeoScreen`` filters
the screen's selections centrally, so a new widget is unselectable by default.

``is_content`` defines the exception: reply prose and thoughts (``NeoMarkdown``), the
person's message cards, and code and diff cards.  Everything else is dropped.

``InputRecorder`` keeps the last events so that, if anything outside content is ever
selected anyway, the sequence that led there can be written to View Logs.
"""

from collections import deque

from textual.screen import Screen
from textual.widgets import Button

from hotfix_coder.neo_v7.markdown import NeoMarkdown
from hotfix_coder.neo_v7.transcript import CodeBlockCard, DiffCard, UserMessage

CONTENT_TYPES = (NeoMarkdown, UserMessage, CodeBlockCard, DiffCard)


def is_content(widget):
    """Return True when ``widget`` is, or sits inside, selectable conversation content.

    Buttons never count, even inside a content card (Undo, Copy Msg).
    """
    if isinstance(widget, Button):
        return False
    node = widget
    while node is not None:
        if isinstance(node, CONTENT_TYPES):
            return True
        node = node.parent
    return False


class InputRecorder:
    """Ring buffer of the most recent input events, for diagnosing a stray highlight."""

    def __init__(self, size=200):
        self._events = deque(maxlen=int(size))

    def note(self, event, screen_name=""):
        """Remember one mouse event as a short plain dict."""
        self._events.append(
            {
                "type": type(event).__name__,
                "x": getattr(event, "screen_x", None),
                "y": getattr(event, "screen_y", None),
                "button": getattr(event, "button", None),
                "screen": screen_name,
            }
        )

    def snapshot(self):
        """Return the remembered events, oldest first."""
        return list(self._events)


class NeoScreen(Screen):
    """Default screen that drops any selection outside conversation content."""

    async def _watch_selections(self, old_selections, selections):
        """Keep only content selections; re-assigning re-enters this watcher once."""
        kept = {w: s for w, s in selections.items() if is_content(w)}
        if len(kept) != len(selections):
            dropped = [w for w in selections if w not in kept]
            reporter = getattr(self.app, "note_stray_selection", None)
            if callable(reporter):
                reporter(dropped)
            self.selections = kept
            return
        await super()._watch_selections(old_selections, selections)

    def reset_selection_state(self):
        """Clear the highlight and any half-finished press, so nothing stays armed."""
        self.clear_selection()
        self._selecting = False
        self._mouse_down_offset = None
