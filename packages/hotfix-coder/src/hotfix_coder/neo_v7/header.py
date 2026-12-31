"""The standard Hotfix top bar, shared by the chat and the Routines dashboard.

``NeoHeader`` builds the rail toggle, brand, harness badge, chat name, clock, and
the seven ``HEADER_ICONS`` buttons. The chat mounts one. The Routines screen
mounts a second copy so the top row never disappears. Lookups that paint the
chat header go through the main screen or the header instance, never through
``App.query``, so the Routines copy is never mistaken for the chat's.
"""

from datetime import datetime

from rich.text import Text
from textual.containers import Horizontal
from textual.widgets import Button, Static

from hotfix_coder.neo_v7.i18n import t
from hotfix_coder.neo_v7.kit import NeoInput, running_harness
from hotfix_coder.neo_v7.tokens import BRAND_GRADIENT, GLYPHS, HEADER_ICONS, HOTFIX_URL, gradient_text


def format_header_date(dt=None):
    """Format the clickable header date as ``Mon Sept 03``."""
    now = dt or datetime.now()
    text = now.strftime("%a %b %d")
    return text.replace(" Sep ", " Sept ")


def format_header_time(dt=None):
    """Format the live header clock, for example ``14:05:09``."""
    now = dt or datetime.now()
    return now.strftime("%H:%M:%S")


class BrandLink(Static):
    """Clickable flame brand that opens ``https://hotfixcoder.com`` in a new tab."""

    def on_click(self):
        """Open Hotfix Coder website."""
        self.app.open_url(HOTFIX_URL)


class NeoHeader(Horizontal):
    """The standard top bar: brand, harness, chat name, clock, and header icons.

    ``rename`` is False on the Routines copy, where the chat name is shown and
    not edited. ``routines_copy`` marks that second bar so a click can close
    the dashboard before the action runs.
    """

    def __init__(self, rename=True, routines_copy=False, **kwargs):
        kwargs.setdefault("id", "neo-header")
        super().__init__(**kwargs)
        self._rename = bool(rename)
        self.routines_copy = bool(routines_copy)

    def compose(self):
        """Compose the same controls the chat header has always shown."""
        yield Button(GLYPHS["panel"], id="neo-rail-btn")
        yield BrandLink("", id="neo-brand")
        engine = getattr(self.app, "_engine", None)
        yield Button(running_harness(engine)["label"], id="neo-harness-btn")
        yield Button(format_header_date(), id="neo-header-name")
        yield Static(format_header_time(), id="neo-header-clock")
        yield NeoInput(id="neo-header-rename", classes="neo-header-rename")
        for row in HEADER_ICONS:
            classes = "neo-hdr-btn"
            # ``idle`` dims Inspect Diffs until this chat has an edited file.
            if row["id"] == "neo-review-btn":
                classes += " idle"
            yield Button(row["glyph"], id=row["id"], classes=classes)

    def on_mount(self):
        """Paint the brand and, on the Routines copy, lock rename."""
        self.paint_brand()
        if not self._rename:
            name = self.query_one("#neo-header-name", Button)
            name.disabled = True
            name.tooltip = t("Chat Name")

    def paint_brand(self):
        """Draw the flame and the gradient product name."""
        brand = Text(no_wrap=True)
        brand.append(GLYPHS["flame"] + " ")
        brand.append_text(gradient_text("Hotfix Coder", BRAND_GRADIENT, bold=True))
        for widget in self.query("#neo-brand"):
            widget.update(brand)

    def name_button(self):
        """Return the chat-name button on this bar."""
        return self.query_one("#neo-header-name", Button)

    def clock(self):
        """Return the clock widget on this bar."""
        return self.query_one("#neo-header-clock", Static)

    def rename_field(self):
        """Return the inline rename field on this bar."""
        return self.query_one("#neo-header-rename", NeoInput)
