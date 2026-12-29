"""What the playtest driver knows about the Neo V7 screen.

The interface has been replaced several times. Everything that names a Neo V7
widget, a screen class, or a painted label lives here, so the next interface
costs this one file. The driver asks for the viewport, the surface, the
composer text, and a cell that shows a piece of visible text. It does not
import ``neo_v7`` itself.

A click names words that are on the painted screen. ``find_text`` returns the
cell of the first match, and the driver clicks that cell. A mode chip, a
next-step row, a footer control, and a picker row are all just words.
"""

import io
import re

from rich.console import Console
from textual.screen import ModalScreen


# The three sizes a tour and a story can ask for. 130 by 46 is the default
# a session uses when the scenario does not name one.
SIZES = {
    "narrow": (80, 24),
    "default": (130, 46),
    "wide": (200, 60),
}
DEFAULT_SIZE = SIZES["default"]


def stable_text(viewport):
    """Return ``viewport`` with the live row's animation folded out.

    The live row reads ``[10 scramble cells] Thinking...  12s``, or names the
    current step, as in ``Running: pytest -q  42s``. The scramble cells, the
    dots, and the seconds move on their own, and the seconds move even with
    motion off. Two screens that differ only in those compare equal. A new
    step name is a real change and stays. Saved step screens stay raw.

    The row is found by its shape, not by the word Thinking, because the label
    names the step and is translated.
    """
    from hotfix_coder.neo_v7.kit import PULSE_CELLS, ThinkingPulse

    glyphs = re.escape(ThinkingPulse._SCRAMBLE_CHARS)
    # The first cell is a glyph and later cells may not be drawn yet. The run
    # is always PULSE_CELLS wide, followed by one space and the label.
    cells = "(?:[%s][%s ]{%d} )?" % (glyphs, glyphs, PULSE_CELLS - 1)
    live_row = re.compile(r"^([\s\u2502]*)" + cells + r"(\S.*?)[. ]*  \d+s(?=\s|$)(.*)$")
    lines = []
    for line in str(viewport or "").splitlines():
        found = live_row.match(line)
        if found is None:
            lines.append(line)
            continue
        # Padding shifts as the counter gains a digit, so runs of spaces fold too.
        folded = "%s %s Ns %s" % found.groups()
        lines.append(re.sub(r" +", " ", folded).strip())
    return "\n".join(lines)


def comparable_text(viewport):
    """Return ``viewport`` with animation and painted clocks folded out.

    Replay uses this so two runs a few seconds apart still match when the
    rest of the screen is the same. The header clock and a message stamp
    such as ``21:14:02`` both change with the wall clock. Saved step
    screens stay raw.
    """
    folded = []
    for line in stable_text(viewport).splitlines():
        folded.append(re.sub(r"\d{2}:\d{2}:\d{2}", "00:00:00", line))
    return "\n".join(folded)


def viewport_text(app):
    """Return the painted terminal as plain text.

    This is the compositor update Textual already renders for a screenshot,
    exported as text. The person reads this string. Text that has scrolled
    off the window is not included. A half-built screen returns an empty
    string, and the next observation tries again.
    """
    driver = getattr(app, "_driver", None)
    if driver is None:
        return ""
    width, height = app.size
    console = Console(
        width=width,
        height=height,
        file=io.StringIO(),
        force_terminal=True,
        color_system="truecolor",
        record=True,
        legacy_windows=False,
        safe_box=False,
    )
    try:
        screen_render = app.screen._compositor.render_update(
            full=True,
            screen_stack=getattr(app, "_background_screens", []),
            simplify=False,
        )
    except Exception:
        return ""
    if screen_render is None:
        return ""
    console.print(screen_render)
    return console.export_text(styles=False).rstrip()


def composer_text(app):
    """Return the draft in the Neo V7 composer, or an empty string."""
    found = app.query("#neo-composer")
    if not found:
        return ""
    return str(found.first().text or "")


def current_surface(app):
    """Return ``(surface, screen class name)``.

    A modal covers the composer, so it wins. First-run setup is its own
    surface, because the person is not yet in a conversation. A question
    card or a mode offer that is still waiting for an answer is
    ``question``. Otherwise the person is looking at the composer.
    """
    screen = app.screen
    name = type(screen).__name__
    if name == "OnboardingScreen":
        return "onboarding", name
    if isinstance(screen, ModalScreen):
        return "modal", name
    if _open_question(app):
        return "question", ""
    return "composer", ""


def _open_question(app):
    """Return True when a question card or a mode offer still wants an answer."""
    from hotfix_coder.neo_v7.transcript import ModeSwitchCard, QuestionCard

    for card in app.query(QuestionCard):
        if not getattr(card, "_answered", False):
            return True
    for card in app.query(ModeSwitchCard):
        if not getattr(card, "_answered", False):
            return True
    return False


def find_all_text(viewport, needle):
    """Return every ``(x, y)`` cell where ``needle`` appears, top to bottom.

    The match ignores case and runs on one line. A needle that wraps is not
    found. An empty needle returns an empty list. Later click scoring uses
    this list so a control can win over the same words in chat text.
    """
    from rich.cells import cell_len

    wanted = str(needle or "").strip()
    if not wanted:
        return []
    folded = wanted.lower()
    found = []
    for y, line in enumerate(str(viewport or "").splitlines()):
        lowered = line.lower()
        start = 0
        while True:
            x = lowered.find(folded, start)
            if x < 0:
                break
            # A click names a terminal column. The flame and other wide
            # characters take two columns and only one character.
            found.append((cell_len(line[:x]), y))
            start = x + max(len(folded), 1)
    return found


def find_text(viewport, needle):
    """Return ``(x, y)`` of the first cell of ``needle`` in the painted text.

    The match ignores case and runs on one line. A needle that wraps is not
    found, because a click has to land on one row. ``None`` means the words
    are not on this screen.
    """
    found = find_all_text(viewport, needle)
    if not found:
        return None
    return found[0]


# Widget classes a person treats as a control. A click that can land on one
# of these, or on one of its first three ancestors, beats the same words in
# ordinary chat text.
_CONTROL_CLASSES = ("Button", "OptionList", "DataTable", "Input", "Tab", "Tabs", "TabPane")


def click_score(class_names, own_click_handler=False):
    """Score a candidate click from widget class names, nearest first.

    ``class_names[0]`` is the painted widget. The next three entries are its
    ancestors. A score of 2 means a real control. A score of 1 means the
    widget defines its own click handler. A score of 0 is plain text.

    Example::

        click_score(["Static", "Button"]) == 2
        click_score(["Static"]) == 0
    """
    names = list(class_names or [])[:4]
    for name in names:
        if name in _CONTROL_CLASSES:
            return 2
    if own_click_handler:
        return 1
    return 0


def _widget_chain_names(widget):
    """Return the class names of ``widget`` and its first three ancestors."""
    names = []
    current = widget
    for _ in range(4):
        if current is None:
            break
        names.append(type(current).__name__)
        current = getattr(current, "parent", None)
    return names


def _own_click_handler(widget):
    """Return True when the widget or a near ancestor defines its own click handler."""
    current = widget
    for _ in range(4):
        if current is None:
            break
        declared = type(current).__dict__
        if "on_click" in declared or "_on_click" in declared:
            return True
        current = getattr(current, "parent", None)
    return False


def click_target(app, action, viewport):
    """Return the cell a click or hover should land on, preferring a control.

    An explicit ``cell`` still wins. Otherwise every painted match is scored
    by the widget under that cell. The highest score wins, and a tie keeps
    the first match so existing scripts behave as before.
    """
    cell = parse_cell((action or {}).get("cell") or "")
    if cell is not None:
        return cell
    needle = (action or {}).get("match") or (action or {}).get("text") or (action or {}).get("target") or ""
    candidates = find_all_text(viewport, needle)
    if not candidates:
        return None
    best = candidates[0]
    best_score = -1
    for candidate in candidates:
        score = 0
        if app is not None:
            try:
                widget, _region = app.get_widget_at(candidate[0], candidate[1])
            except Exception:
                widget = None
            if widget is not None:
                score = click_score(_widget_chain_names(widget), _own_click_handler(widget))
        if score > best_score:
            best_score = score
            best = candidate
    return best


def parse_cell(text):
    """Return ``(x, y)`` when ``text`` is a cell such as ``12,4``, else None."""
    raw = str(text or "").strip()
    if "," not in raw:
        return None
    left, right = raw.split(",", 1)
    try:
        return (int(left.strip()), int(right.strip()))
    except ValueError:
        return None


def click_cell(action, viewport):
    """Return the cell a click or hover should land on, or None.

    ``cell`` wins when it is set. Otherwise ``match`` or ``text`` is looked
    up in the painted viewport. A miss returns None, and the driver records
    that the words were not on screen. This helper does not see widgets.
    The driver uses ``click_target`` when the app is available.
    """
    cell = parse_cell(action.get("cell") or "")
    if cell is not None:
        return cell
    needle = action.get("match") or action.get("text") or action.get("target") or ""
    return find_text(viewport, needle)


def transcript_rows(engine):
    """Return the person-visible transcript as ``[{"role", "text"}]``.

    The engine's own transcript is the record. ``assistant`` is stored as
    ``agent`` so the rest of the playtest pipeline keeps one spelling.
    """
    reader = getattr(engine, "visible_messages", None)
    if not callable(reader):
        return []
    rows = []
    try:
        messages = reader() or []
    except Exception:
        return []
    for message in messages:
        role = str(message.get("role") or "")
        if role == "assistant":
            role = "agent"
        if role not in ("user", "agent"):
            continue
        rows.append({"role": role, "text": str(message.get("content") or "")})
    return rows


def scrollback_text(app):
    """Return the transcript stage as plain text, including rows above the window.

    Each widget is rendered through Rich so a group is its text. This file
    is for the analyst. The person does not receive it.
    """
    stage = app.query("#neo-stage")
    if not stage:
        return ""
    parts = []
    for widget in stage.first().query("Static, Markdown, Button"):
        rendered = _plain_widget(widget)
        if rendered:
            parts.append(rendered)
    return "\n".join(parts)


def _plain_widget(widget):
    """Return one widget's renderable as plain text."""
    renderable = None
    render = getattr(widget, "render", None)
    if callable(render):
        try:
            renderable = render()
        except Exception:
            renderable = None
    if renderable is None:
        renderable = getattr(widget, "content", None)
    if renderable is None:
        renderable = getattr(widget, "label", None)
    if renderable is None:
        return ""
    console = Console(width=100, record=True, force_terminal=False, file=io.StringIO(), no_color=True)
    try:
        console.print(renderable)
        return console.export_text(styles=False).strip()
    except Exception:
        return ""


def notices(app):
    """Return notice lines the Neo V7 screen is showing."""
    lines = []
    for widget in app.query("NoticeLine"):
        text = _plain_widget(widget)
        if text:
            lines.append(text)
    return lines


def recovery_visible(app):
    """Return True when a recovery card is mounted."""
    from hotfix_coder.neo_v7.transcript import RecoveryCard

    return len(app.query(RecoveryCard)) > 0


def ui_errors(app):
    """Return contained interface errors the app has recorded, if it keeps them.

    Neo V7 writes a contained error to its own log. The playtest also keeps
    the count the app exposes, so a tour can say the screen survived an
    interface error instead of dying.
    """
    times = getattr(app, "_ui_error_times", None) or []
    return len(times)


def ui_error_texts(app):
    """Return one scrubbed traceback excerpt for each contained interface error.

    The app stores each error in ``app._logs`` with kind ``ui_error`` and the
    full traceback in ``message``. The excerpt keeps the last line of that
    traceback, which names the exception, plus at most 1500 characters of
    the rest so a debrief can quote the failure without copying a huge
    stack. Secret-looking tokens are replaced before the text is stored.
    """
    from hotfix_coder.playtest.policies import _redact_secret

    rows = []
    for item in getattr(app, "_logs", None) or []:
        if str((item or {}).get("kind") or "") != "ui_error":
            continue
        message = str((item or {}).get("message") or "")
        lines = message.splitlines()
        last = ""
        for line in reversed(lines):
            if line.strip():
                last = line.strip()
                break
        rest = message
        if last and rest.rstrip().endswith(last):
            rest = rest.rstrip()[: -len(last)]
        excerpt = rest[:1500]
        if last:
            if excerpt and not excerpt.endswith("\n"):
                excerpt = excerpt + "\n"
            excerpt = excerpt + last
        rows.append(_redact_secret(excerpt))
    return rows


def control_name(widget):
    """Return the clicked widget as ``Class`` or ``Class#id``.

    Example: a save button with id ``neo-save-btn`` is ``Button#neo-save-btn``.
    A widget with no id is just the class name.
    """
    if widget is None:
        return ""
    name = type(widget).__name__
    ident = str(getattr(widget, "id", None) or "").strip()
    if ident:
        return "%s#%s" % (name, ident)
    return name


def engine_state(engine):
    """Return the mode, model, thinking level, and running flag the engine reports.

    A missing member is left out. Coverage reads this after each action.
    """
    view = {}
    state_fn = getattr(engine, "state", None)
    if callable(state_fn):
        try:
            state = state_fn() or {}
        except Exception:
            state = {}
        for key in ("mode", "running", "thinking_effective", "suspended"):
            if key in state:
                view[key] = state[key]
    model_fn = getattr(engine, "current_model", None)
    if callable(model_fn):
        try:
            model = model_fn() or {}
        except Exception:
            model = {}
        if isinstance(model, dict):
            view["model"] = model.get("model") or model.get("id") or ""
            view["provider"] = model.get("provider") or ""
    harness = getattr(engine, "harness", None)
    if isinstance(harness, dict) and harness.get("id"):
        view["harness"] = harness.get("id")
    return view


def size_of(scenario):
    """Return the terminal size for ``scenario``.

    ``world.size`` may be a name (``narrow``, ``default``, ``wide``) or a
    pair of integers. Anything else is the default 130 by 46.
    """
    world = (scenario or {}).get("world") or {}
    raw = world.get("size")
    if isinstance(raw, str) and raw in SIZES:
        return SIZES[raw]
    if isinstance(raw, (list, tuple)) and len(raw) == 2:
        try:
            width = int(raw[0])
            height = int(raw[1])
        except (TypeError, ValueError):
            return DEFAULT_SIZE
        if width >= 40 and height >= 12:
            return (width, height)
    return DEFAULT_SIZE
