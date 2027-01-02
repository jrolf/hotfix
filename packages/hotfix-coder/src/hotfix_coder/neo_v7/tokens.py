"""Design tokens, palettes, glyphs, color math, and shortcuts for Neo V7."""

import time

SNAP = 0.08
EASE = 0.16
SETTLE = 0.26

MAX_STAGE_WIDTH = 140
COLLAPSE_TRIGGER_CHARS = 1500
COLLAPSE_VIEW_CHARS = 1400
COLLAPSE_RECENT_TURNS = 7
HOTFIX_URL = "https://hotfixcoder.com"
LINKEDIN_URL = "https://www.linkedin.com/in/jamesrolfsen/"

NEWLINE_KEYS = (
    "shift+enter",
    "shift+return",
    "shift+\r",
    "alt+enter",
    "meta+enter",
    "ctrl+enter",
    "ctrl+j",
    "ctrl+\r",
)

GLYPHS = {
    "flame": "\U0001F525",
    "heart": "\u2665",
    "bolt": "\u21af",
    "dot": "\u00b7",
    "caret": "\u25be",
    "chevron": "\u203a",
    "arrow_right": "\u2192",
    "arrow_down": "\u2193",
    "bullet_done": "\u25cf",
    "bullet_live": "\u25c9",
    "check": "\u2713",
    "stop": "\u25a0",
    "rail_toggle": "\u25e7",
    "panel": "\u25e7",
    "gear": "\u2699\ufe0f",
    "logs": "\u2630",
    "chat": "\U0001F4AC",
    "floppy": "\U0001F4BE",
    "repeat": "\U0001F501",
    "key": "\U0001F511",
    "inspect": "\U0001F52C",
    "zap": "\u26a1",
    "copy": "\u29c9",
    # User-card actions: reverse circular arrow, pencil, and the same copy squares.
    "undo": "\u21ba",
    "edit": "\u270e",
    "new_chat": "+",
    "history": "\u25f7",
    "review": "\u00b1",
    "save": "\u2913",
    "routines": "\u27f3",
    "tree_open": "\u256d",
    "tree_rail": "\u2502",
    "tree_close": "\u2570",
    "tree_end": "\u2570",
    "tree_tee": "\u252c",
    # Curved, thin pipe set drawn by ``PipeFrame`` (rounded corners read as one curve).
    "pipe_v": "\u2502",
    "pipe_tl": "\u256d",
    "pipe_bl": "\u2570",
    "pipe_h": "\u2500",
    # OCR fork glyph on each turn footer: fork the chat from that exchange.
    "fork": "\u2442",
    "heat_full": "\u2501",
    "heat_dim": "\u25cb",
    "spark": "\u2581\u2582\u2583\u2584\u2585\u2586\u2587\u2588",
    "server": "\U0001F4E1",
    "block_full": "\u2588",
    "block_light": "\u2591",
    "mic": "\u25c9",
    "rec": "\u25cf",
}

from rich.text import Text
from hotfix_coder.neo_v7.i18n import mark, t
from hotfix_harness.conversation.modes import MODE_SPECS, public_mode_catalog

_PROMISE_BY_ID = {spec["id"]: spec.get("promise", "") for spec in MODE_SPECS}

MODE_HINT_SOURCES = {
    "coder": mark("Collaborate and execute."),
    "thinker": mark("Discuss and understand."),
    "planner": mark("Clarify and organize."),
    "inventor": mark("Imagine and create."),
    "explorer": mark("Investigate and discover."),
    "executor": mark("Execute without interruption."),
    "breaker": mark("Challenge and strengthen."),
}

MODE_PROMISE_SOURCES = {
    "coder": mark("I will adapt to what you need."),
    "thinker": mark("I will preserve your environment while we think."),
    "planner": mark("I will resolve uncertainty before we execute."),
    "inventor": mark("I will expand your imagination."),
    "explorer": mark("I will actively seek the information you need."),
    "executor": mark("I will get the work done with minimal demands on you."),
    "breaker": mark("I will challenge your thinking in pursuit of a stronger result."),
}

# Hover cards for the top bar, keyed by widget id: the control's name, its shortcut
# (empty when it has none), and one line saying what it does. ``mark`` puts the words
# in the translation catalogs; app._sync_tooltips applies them in the active language.
# Key names are not translated.
# Right-hand header icons, in paint order. Glyphs live here so a terminal that
# disagrees about one character can be fixed in a single place. The gear carries
# U+FE0F so it paints two cells wide, matching the other emoji.
HEADER_ICONS = (
    {"id": "neo-shortcuts-btn", "glyph": GLYPHS["zap"], "name": mark("Shortcuts"), "action": "shortcuts"},
    {"id": "neo-history-btn", "glyph": GLYPHS["chat"], "name": mark("Chat History"), "action": "history"},
    {"id": "neo-save-btn", "glyph": GLYPHS["floppy"], "name": mark("Save / Export Chat"), "action": "save-chat"},
    {"id": "neo-routines-btn", "glyph": GLYPHS["repeat"], "name": mark("Routines Dashboard"), "action": "routines"},
    {"id": "neo-server-btn", "glyph": GLYPHS["server"], "name": mark("Hotfix Server"), "action": "server"},
    {"id": "neo-keys-btn", "glyph": GLYPHS["key"], "name": mark("Keys, Credentials, and Vars"), "action": "keys"},
    {"id": "neo-review-btn", "glyph": GLYPHS["inspect"], "name": mark("Inspect Diffs"), "action": "review"},
    {"id": "neo-settings-btn", "glyph": GLYPHS["gear"], "name": mark("Settings Menu"), "action": "settings"},
)


def header_icon_width():
    """Return the shared header-button width: the widest glyph plus one cell each side.

    Every right-hand button uses this width so a one-cell disagreement about the
    gear cannot shift the rest of the row.
    """
    from rich.cells import cell_len

    widest = 1
    for row in HEADER_ICONS:
        widest = max(widest, cell_len(row["glyph"]))
    return widest + 2


HEADER_TOOLTIPS = {
    "neo-rail-btn": {"name": mark("Side Panel"), "keys": "Ctrl+B", "action": "rail", "text": mark("Show or hide the side panel")},
    "neo-brand": {"name": mark("Website"), "keys": "", "text": mark("Open hotfixcoder.com in your browser")},
    "neo-harness-btn": {"name": mark("Harness"), "keys": "", "text": mark("Switch harness")},
    "neo-header-name": {"name": mark("Chat Name"), "keys": "", "text": mark("Rename this chat")},
    "neo-shortcuts-btn": {"name": mark("Shortcuts"), "keys": "Ctrl+K", "action": "shortcuts", "text": mark("Lists every keyboard shortcut.")},
    "neo-history-btn": {"name": mark("Chat History"), "keys": "", "text": mark("Opens past chats, and can start a new chat.")},
    "neo-save-btn": {"name": mark("Save / Export Chat"), "keys": "", "text": mark("Copies this chat or saves it as a file.")},
    "neo-routines-btn": {"name": mark("Routines Dashboard"), "keys": "", "text": mark("Saved work that runs on demand or on a schedule.")},
    "neo-server-btn": {"name": mark("Hotfix Server"), "keys": "", "text": mark("Turn the Hotfix server on or off, and see bots and conversations.")},
    "neo-keys-btn": {"name": mark("Keys, Credentials, and Vars"), "keys": "", "text": mark("Add, test, or delete stored keys.")},
    "neo-review-btn": {"name": mark("Inspect Diffs"), "keys": "", "text": mark("Shows the files Hotfix edited in this chat, with diffs.")},
    "neo-settings-btn": {"name": mark("Settings Menu"), "keys": "Ctrl+S", "action": "settings", "text": mark("Model, keys, customize, environment, and theme.")},
}

MODES = [
    {
        "id": m["id"],
        "label": m["label"],
        "hint": m["summary"],
        "promise": _PROMISE_BY_ID.get(m["id"], ""),
        "badge": m["badge"],
    }
    for m in public_mode_catalog()
]

# Coder is the default mode, so its color is a quiet steel blue in every theme. It must never be a bright or loud hue (purple, pink, red, orange); a unit test holds it to that.
MODE_COLORS = {
    "coder": "#9db4c8",
    "thinker": "#c4b5fd",
    "planner": "#7dd3fc",
    "inventor": "#f0abfc",
    "explorer": "#fbbf24",
    "executor": "#f87171",
    "breaker": "#fb923c",
}

BRAND_GRADIENT = ("#ff3b30", "#ff8a1f", "#ffd23f")
OUTER_PIPE_COLOR_KEY = "ice"

STREAM_BATCH_THRESHOLD = 20
# 10 characters every 0.05 s (200 chars/s): fast enough to feel live, slow enough to read.
STREAM_CHARS_PER_TICK = 10
STREAM_TICK_SECONDS = 0.05

THINK_LEVELS = [
    {"id": "none", "label": mark("None"), "hint": mark("Fastest response with minimal reasoning tokens.")},
    {"id": "minimal", "label": mark("Minimal"), "hint": mark("The lightest thinking this model offers.")},
    {"id": "low", "label": mark("Low"), "hint": mark("Light reasoning for straightforward edits.")},
    {"id": "medium", "label": mark("Medium"), "hint": mark("Balanced depth for everyday engineering tasks.")},
    {"id": "high", "label": mark("High"), "hint": mark("Deep reasoning for complex debugging and refactors.")},
    {"id": "xhigh", "label": mark("Extra high"), "hint": mark("Very deep reasoning. Remembered when you pick it.")},
    {"id": "max", "label": mark("Max"), "hint": mark("The model's highest thinking level.")},
]

# Cloud providers the add-model flow offers, in display order. Every ``id`` except
# ``custom_api`` is a provider in the harness catalog (``hotfix_harness/data/models.json``)
# with a working chat path: OpenRouter, OpenAI, and DeepSeek speak OpenAI chat-completions;
# Anthropic and Gemini go through the harness's native adapters. ``custom_api`` is any other
# OpenAI-compatible endpoint (Z.ai, Together, a company gateway) saved under its host.
# The setup list is one line per row: the name, then "key saved" or "no key". Descriptions
# used to sit under each name; they were dropped so the key status lines up in one column.
API_PROVIDERS = [
    {"id": "openrouter", "label": "OpenRouter", "fast": True},
    {"id": "google", "label": "Google Gemini", "fast": False},
    {"id": "anthropic", "label": "Anthropic Claude", "fast": False},
    {"id": "openai", "label": "OpenAI GPT", "fast": False},
    {"id": "cerebras", "label": "Cerebras", "fast": True},
    {"id": "groq", "label": "Groq", "fast": True},
    {"id": "featherless", "label": "Featherless", "fast": False},
    {"id": "venice", "label": "Venice", "fast": False},
    {"id": "deepseek", "label": "DeepSeek", "fast": False},
    {"id": "custom_api", "label": "Custom (OpenAI-compatible)", "fast": False},
]

LOCAL_PROVIDERS = [
    {"id": "mlx", "label": "MLX", "hint": mark("Local MLX server on port 8080"), "port": 8080, "fast": True},
    {"id": "ollama", "label": "Ollama", "hint": mark("Local Ollama server on port 11434"), "port": 11434, "fast": True},
    {"id": "vllm", "label": "vLLM", "hint": mark("OpenAI-compatible vLLM server URL + model ID"), "port": 8000, "fast": False},
    {"id": "sglang", "label": "SGLang", "hint": mark("SGLang server endpoint + model ID"), "port": 30000, "fast": False},
    {"id": "llamacpp", "label": "llama.cpp server", "hint": mark("llama-server HTTP endpoint + model ID"), "port": 8080, "fast": False},
    {"id": "local-custom", "label": "Custom (OpenAI-compatible)", "hint": mark("Any local base URL + model ID"), "port": 8000, "fast": False},
]

SHORTCUT_GROUPS = [
    (
        mark("Navigation"),
        [
            ("Up / Down", mark("Move highlight inside menus and tables")),
            ("Enter", mark("Select highlighted item or confirm")),
            ("Esc", mark("Stop active run or close current popup")),
            ("End", mark("Jump to latest message in transcript")),
            ("1 - 9", mark("Answer an open question card")),
        ],
    ),
    (
        mark("Composer"),
        [
            ("Enter", mark("Send prompt or steer active run")),
            ("Shift+Enter / Ctrl+J / \\+Enter", mark("Insert a newline in the composer")),
            ("Alt+Enter / Ctrl+Enter", mark("Insert a newline (terminal fallback)")),
            ("Up / Down", mark("Walk prompt history on first/last line")),
            ("Ctrl+G", mark("Quote highlighted text into composer")),
            ("Hold Ctrl+Space / Cmd+Space", mark("Dictate into the composer")),
        ],
    ),
    (
        mark("Panels & Actions"),
        [
            ("Ctrl+P", mark("Open Model picker")),
            ("Ctrl+M", mark("Open Mode picker")),
            ("Shift+Tab", mark("Cycle to next interaction mode")),
            ("Ctrl+T / Cmd+T", mark("Cycle to the next theme (saved)")),
            ("Ctrl+O", mark("Cycle to the next language (saved)")),
            ("Ctrl+R", mark("Open Thinking depth picker")),
            ("Ctrl+B", mark("Toggle left control rail")),
            ("Ctrl+K", mark("Open Shortcuts guide")),
            ("Ctrl+L", mark("Open View Logs")),
            ("Ctrl+S", mark("Open Settings")),
            ("Ctrl+Y", mark("Copy full chat")),
            ("Cmd+ / Cmd-", mark("Increase or decrease terminal font & window size")),
            ("Ctrl+Q", mark("Quit")),
        ],
    ),
]

ROLE_COLORS = {
    "scout": "#7dd3fc",
    "researcher": "#f0abfc",
    "architect": "#c4b5fd",
    "builder": "#fbbf24",
    "verifier": "#6ee7a8",
    "debugger": "#f87171",
    "reviewer": "#93c5fd",
    "other": "#a5b4fc",
    "clone": "#5eead4",
}

# The nine roles every theme colors. Plain names use the theme's ``paper`` color.
CODE_ROLES = ("keyword", "function", "type", "string", "number", "builtin", "operator", "decorator", "comment")

PALETTES = {
    "flame": {
        "label": "Flame",
        "dark": True,
        "void": "#10131a",
        "stage": "#14171f",
        "surface": "#1a1e28",
        "raised": "#222734",
        "lift": "#2c3345",
        "line": "#343b4f",
        "user_bg": "#182332",
        "user_edge": "#3b6ea5",
        "paper": "#eae6df",
        "body": "#cfc9be",
        "muted": "#8f96a8",
        "faint": "#60677a",
        "ice": "#67c8ff",
        "ok": "#63e2a2",
        "error": "#f87171",
        "warn": "#eab308",
        "diff_add_bg": "#13291e",
        "diff_add_fg": "#a7f3c4",
        "diff_del_bg": "#2c1519",
        "diff_del_fg": "#fca5a5",
        "code": {
            "keyword": "#6cb6ff",
            "function": "#63e2a2",
            "type": "#b9a5ff",
            "string": "#ffd166",
            "number": "#ff9e64",
            "builtin": "#4fdfd2",
            "operator": "#f0abfc",
            "decorator": "#b5e853",
            "comment": "#8a91a6",
        },
        "heat": ["#d92d20", "#ff3b30", "#ff6a26", "#ff8a1f", "#ffd23f"],
        # Five colors the thinking animation glides through (ember, amber, green, ice, violet).
        "pulse": ["#ef4444", "#f59e0b", "#63e2a2", "#67c8ff", "#a78bfa"],
    },
    "slate-neon": {
        "label": "Slate",
        "dark": True,
        "void": "#0d1017",
        "stage": "#0f1117",
        "surface": "#161b26",
        "raised": "#1d2333",
        "lift": "#283147",
        "line": "#303a52",
        "user_bg": "#172230",
        "user_edge": "#38bdf8",
        "paper": "#eceae4",
        "body": "#cbd5e1",
        "muted": "#8892a8",
        "faint": "#5c667d",
        "ice": "#7dd3fc",
        "ok": "#6ee7a8",
        "error": "#f87171",
        "warn": "#f5c06b",
        "diff_add_bg": "#11261b",
        "diff_add_fg": "#a7f3c4",
        "diff_del_bg": "#2a1316",
        "diff_del_fg": "#fca5a5",
        "code": {
            "keyword": "#8b9cf7",
            "function": "#7dd3fc",
            "type": "#f0abfc",
            "string": "#f5c06b",
            "number": "#fb923c",
            "builtin": "#5eead4",
            "operator": "#a3e635",
            "decorator": "#c084fc",
            "comment": "#8390aa",
        },
        "heat": ["#6366f1", "#8b9cf7", "#7dd3fc", "#5cc8ff", "#e0f2fe"],
    },
    "arcade": {
        "label": "Arcade",
        "dark": True,
        "void": "#0c0a12",
        "stage": "#110f1a",
        "surface": "#181524",
        "raised": "#211c30",
        "lift": "#2d2642",
        "line": "#3a3154",
        "user_bg": "#152136",
        "user_edge": "#19e3ff",
        "paper": "#f2effa",
        "body": "#d6d0e8",
        "muted": "#948bb0",
        "faint": "#645c7d",
        "ice": "#19e3ff",
        "ok": "#4ef2a6",
        "error": "#ff4d79",
        "warn": "#ffd166",
        "diff_add_bg": "#0e261f",
        "diff_add_fg": "#8ef7c5",
        "diff_del_bg": "#2b1020",
        "diff_del_fg": "#ff99b8",
        "code": {
            "keyword": "#ff6ad5",
            "function": "#19e3ff",
            "type": "#b18cff",
            "string": "#ffd166",
            "number": "#ff9a4c",
            "builtin": "#4ef2a6",
            "operator": "#6e9bff",
            "decorator": "#c6f135",
            "comment": "#8e86ad",
        },
        "heat": ["#ff2bd6", "#d93df0", "#b14dff", "#6e9bff", "#19e3ff"],
    },
    "emerald": {
        "label": "Emerald",
        "dark": True,
        "void": "#0b1110",
        "stage": "#0f1615",
        "surface": "#15201e",
        "raised": "#1c2b28",
        "lift": "#253834",
        "line": "#2f4641",
        "user_bg": "#122723",
        "user_edge": "#34d399",
        "paper": "#eaf2ef",
        "body": "#c7d8d2",
        "muted": "#86a199",
        "faint": "#58706a",
        "ice": "#5eead4",
        "ok": "#4ade80",
        "error": "#f87171",
        "warn": "#fbbf24",
        "diff_add_bg": "#0f2a1d",
        "diff_add_fg": "#86efac",
        "diff_del_bg": "#2b1417",
        "diff_del_fg": "#fca5a5",
        "code": {
            "keyword": "#5eead4",
            "function": "#a3e635",
            "type": "#7dd3fc",
            "string": "#fde047",
            "number": "#fb923c",
            "builtin": "#b9a5ff",
            "operator": "#f9a8d4",
            "decorator": "#60a5fa",
            "comment": "#84a097",
        },
        "heat": ["#059669", "#10b981", "#34d399", "#6ee7b7", "#a7f3d0"],
    },
    "cobalt": {
        "label": "Cobalt",
        "dark": True,
        "void": "#0a0e1a",
        "stage": "#0e1424",
        "surface": "#151d33",
        "raised": "#1d2742",
        "lift": "#273558",
        "line": "#32436b",
        "user_bg": "#162442",
        "user_edge": "#fbbf24",
        "paper": "#f1f3f9",
        "body": "#cdd5e6",
        "muted": "#8a98b8",
        "faint": "#5b688a",
        "ice": "#60a5fa",
        "ok": "#4ade80",
        "error": "#fb7185",
        "warn": "#fbbf24",
        "diff_add_bg": "#10271e",
        "diff_add_fg": "#86efac",
        "diff_del_bg": "#2d141c",
        "diff_del_fg": "#fda4af",
        "code": {
            "keyword": "#60a5fa",
            "function": "#4ade80",
            "type": "#e879f9",
            "string": "#fbbf24",
            "number": "#fb923c",
            "builtin": "#22d3ee",
            "operator": "#f472b6",
            "decorator": "#a3e635",
            "comment": "#7f8db3",
        },
        "heat": ["#2563eb", "#3b82f6", "#60a5fa", "#fbbf24", "#fde68a"],
    },
    "rosewood": {
        "label": "Rosewood",
        "dark": True,
        "void": "#140f12",
        "stage": "#1a1317",
        "surface": "#231a1f",
        "raised": "#2d2228",
        "lift": "#3a2c33",
        "line": "#4a3842",
        "user_bg": "#2b1c24",
        "user_edge": "#f472b6",
        "paper": "#f5ede8",
        "body": "#dccfc8",
        "muted": "#a8939c",
        "faint": "#75606a",
        "ice": "#f9a8d4",
        "ok": "#6ee7b7",
        "error": "#fb7185",
        "warn": "#f59e0b",
        "diff_add_bg": "#152920",
        "diff_add_fg": "#a7f3d0",
        "diff_del_bg": "#32151d",
        "diff_del_fg": "#fda4af",
        "code": {
            "keyword": "#f472b6",
            "function": "#fdba74",
            "type": "#b9a5ff",
            "string": "#fde68a",
            "number": "#f59e0b",
            "builtin": "#6ee7b7",
            "operator": "#7dd3fc",
            "decorator": "#bef264",
            "comment": "#a08c95",
        },
        "heat": ["#be185d", "#db2777", "#ec4899", "#f472b6", "#fbcfe8"],
    },
    "nordic": {
        "label": "Nordic",
        "dark": True,
        "void": "#11151c",
        "stage": "#161b24",
        "surface": "#1d2430",
        "raised": "#252e3d",
        "lift": "#2f3b4e",
        "line": "#3b4961",
        "user_bg": "#1a2938",
        "user_edge": "#88c0d0",
        "paper": "#eceff4",
        "body": "#d8dee9",
        "muted": "#8f9bb3",
        "faint": "#616e88",
        "ice": "#88c0d0",
        "ok": "#a3be8c",
        "error": "#bf616a",
        "warn": "#ebcb8b",
        "diff_add_bg": "#17271f",
        "diff_add_fg": "#b8d4a3",
        "diff_del_bg": "#2c181b",
        "diff_del_fg": "#e2959c",
        "code": {
            "keyword": "#8fb6e8",
            "function": "#6fdcd8",
            "type": "#cf9bea",
            "string": "#b3dc8f",
            "number": "#f0936f",
            "builtin": "#ebcb8b",
            "operator": "#8fe3bd",
            "decorator": "#f2c14e",
            "comment": "#8794ad",
        },
        "heat": ["#5e81ac", "#81a1c1", "#88c0d0", "#8fbcbb", "#d8dee9"],
    },
}

DEFAULT_SETTINGS = {
    "palette": "flame",
    # A new install starts with the sidebar closed. After that, ``neo_rail`` in
    # settings.json remembers whatever the person last left it as.
    "rail": "hidden",
    "density": "live",
    "motion": "full",
    "welcome_style": "forge",
    "language": None,
    # The transcript window keeps one contiguous band of turns built around the
    # reader and stands in for the rest with two spacers (see ``neo_v7/window.py``).
    # ``transcript_window`` off builds every turn, which is the pre-0.16 behavior.
    "transcript_window": True,
    "transcript_buffer_lines": 2000,
    "dictation_enabled": False,
    "dictation_provider": "",
    "dictation_model": "",
    "dictation_offered": False,
}


def short_model_name(model_id):
    """Return the model name after the last slash, or ``model_id`` unchanged if none."""
    raw = str(model_id or "").strip()
    if "/" in raw:
        return raw.rsplit("/", 1)[1]
    return raw


def think_chip_label(state):
    """Return the Think chip text for the resolved level on ``state``.

    The chip, the rail, and Settings all call this so they cannot disagree with
    the level the next request will send. A model with no certified level reads
    ``Think: NA``. Nothing else is ever appended: a model that cannot turn thinking off simply has no ``none`` row in the picker.

    Example::

        >>> think_chip_label({"thinking": "medium"})
        'Think: medium'
        >>> think_chip_label({"thinking": "NA"})
        'Think: NA'
    """
    level = str(state.get("thinking") or "NA")
    if level == "NA":
        return t("Think: NA")
    return t("Think: %(level)s", level=level)


def model_chip_label(state):
    """Return the compact model label shared by the composer chip and the rail.

    Local servers read ``local - <name>`` so a person can tell at a glance that turns are
    served on their own machine; cloud models show the short model id. When
    ``model_ready`` is False the chip says ``No model``, so a default id is never
    painted as if a connection were already live.

    Example::

        >>> model_chip_label({"model": "default", "model_name": "Qwen 4", "is_local": True})
        'local - Qwen 4'
        >>> model_chip_label({"model": "anthropic/claude-sonnet-5.5", "is_local": False})
        'claude-sonnet-5.5'
        >>> model_chip_label({"model": "deepseek/deepseek-v4.1-flash-1017", "model_ready": False})
        'No model'
    """
    if state.get("model_ready") is False:
        return t("No model")
    if state.get("is_local"):
        return "local - %s" % short_model_name(state.get("model_name") or state.get("model"))
    return short_model_name(state.get("model") or "")


def gradient_text(text, stops, bold=True):
    """Return a Rich ``Text`` colored across ``stops`` character by character."""
    out = Text(no_wrap=True)
    raw = str(text or "")
    if not raw:
        return out
    if not stops:
        out.append(raw)
        return out
    n = len(raw)
    segments = max(len(stops) - 1, 1)
    for idx, ch in enumerate(raw):
        if ch == " ":
            out.append(ch)
            continue
        pos = 0.0 if n <= 1 else (idx / float(n - 1)) * segments
        seg = min(int(pos), segments - 1)
        frac = pos - seg
        color = stops[0] if len(stops) == 1 else lerp_hex(stops[seg], stops[seg + 1], frac)
        style = ("bold " + color) if bold else color
        out.append(ch, style=style)
    return out


def is_newline_key(key):
    """Return True when ``key`` means insert a newline rather than submit.

    Terminals report modified Enter in multiple shapes: ``shift+enter`` (CSI-u /
    kitty), ``shift+\\r`` (xterm modifyOtherKeys level 2), and ``alt+enter``
    (Option+Enter with Esc+). Checking all normalized forms ensures Shift+Enter
    never accidentally submits a partially written multi-paragraph prompt.
    """
    name = str(key or "").lower()
    if name in NEWLINE_KEYS:
        return True
    return name.endswith(("\r", "return")) and name.split("+")[0] in ("shift", "ctrl", "alt", "meta")


def lerp_hex(color_a, color_b, t):
    """Linearly interpolate between two ``#rrggbb`` colors at ``t`` in [0.0, 1.0]."""
    clamped = max(0.0, min(1.0, float(t)))
    a = color_a.lstrip("#")
    b = color_b.lstrip("#")
    ar, ag, ab = int(a[0:2], 16), int(a[2:4], 16), int(a[4:6], 16)
    br, bg, bb = int(b[0:2], 16), int(b[2:4], 16), int(b[4:6], 16)
    rr = int(round(ar + (br - ar) * clamped))
    rg = int(round(ag + (bg - ag) * clamped))
    rb = int(round(ab + (bb - ab) * clamped))
    return "#%02x%02x%02x" % (rr, rg, rb)


def cyclic_gradient(u, stops):
    """Return the color at position ``u`` on a closed loop through ``stops``.

    The loop runs ``stops[0] -> stops[1] -> ... -> stops[-1] -> stops[0]`` in equal
    segments, so any ``u`` works (it is taken modulo 1) and ``u = 0`` and ``u = 1``
    give the same color, with no seam. Example: with stops ``(a, b)``, ``u = 0.25``
    is halfway from ``a`` to ``b`` and ``u = 0.75`` halfway back.
    """
    count = len(stops)
    position = (float(u) % 1.0) * count
    index = int(position) % count
    following = (index + 1) % count
    return lerp_hex(stops[index], stops[following], position - int(position))


# One-cell status glyph shared by every concurrent process (specialist lanes, tool
# rows, the rail TEAM list). The spinner frame is derived from the clock, so every
# spinner on screen turns in sync with no per-widget state; only the glyph moves, its
# color stays steady. Braille dots, the same family Crush and most TUIs use.
SPINNER_FRAMES = "\u280b\u2819\u2839\u2838\u283c\u2834\u2826\u2827\u2807\u280f"
SPINNER_FPS = {"full": 10.0, "subtle": 5.0}


def status_glyph(status, now=None, motion="full"):
    """Return the one-cell glyph for a process ``status``: ``running``, ``ok``, or anything else.

    Running shows the current spinner frame (a static live bullet when motion is off),
    ``ok`` a check mark, and any other status (failed, stopped) a small square.
    Example: ``status_glyph("ok") == "\u2713"``.
    """
    if status == "running":
        fps = SPINNER_FPS.get(motion)
        if fps is None:
            return GLYPHS["bullet_live"]
        now = time.monotonic() if now is None else now
        return SPINNER_FRAMES[int(now * fps) % len(SPINNER_FRAMES)]
    if status == "ok":
        return GLYPHS["check"]
    if status == "pending":
        return GLYPHS["bullet_done"]
    return GLYPHS["stop"]


# Warm accent roles per theme: ``brass`` (muted gold) carries the person's voice (user
# card, Send) and ``ember_deep`` (dark red) carries interruption (Stop). Both stay
# clear of bright red and construction orange so the user card and Send never shout.
# ``brass_deep`` is the midpoint stop for dark-yellow to dark-red gradients.
ACCENT_ROLES_DEFAULT = {"brass": "#d4a937", "brass_deep": "#a8742a", "ember_deep": "#9b2c24"}
ACCENT_ROLES = {
    "flame": ACCENT_ROLES_DEFAULT,
    "slate-neon": {"brass": "#d9b45a", "brass_deep": "#a87b34", "ember_deep": "#a03a2c"},
    "arcade": {"brass": "#e0bb4a", "brass_deep": "#b07a2e", "ember_deep": "#a12d4a"},
    "emerald": {"brass": "#cfae4c", "brass_deep": "#9c7a2e", "ember_deep": "#953226"},
    "cobalt": {"brass": "#d8b44e", "brass_deep": "#a5782c", "ember_deep": "#9a2f2a"},
    "rosewood": {"brass": "#d6a94a", "brass_deep": "#a66f32", "ember_deep": "#8f2a2e"},
    "nordic": {"brass": "#ebcb8b", "brass_deep": "#b48a52", "ember_deep": "#9a4a48"},
}


def accent_roles(name):
    """Return the ``brass`` / ``brass_deep`` / ``ember_deep`` accent dict for palette ``name``.

    Example: ``accent_roles("flame")["brass"] == "#d4a937"``. Unknown names get the default.
    """
    return ACCENT_ROLES.get(resolve_palette_id(name), ACCENT_ROLES_DEFAULT)


# Saved settings may still say ``crimson``. That id now means Flame.
PALETTE_ALIASES = {"crimson": "flame"}


def resolve_palette_id(name):
    """Return a live palette id, mapping the old ``crimson`` name to ``flame``."""
    key = str(name or "").strip().lower()
    key = PALETTE_ALIASES.get(key, key)
    if key in PALETTES:
        return key
    return DEFAULT_SETTINGS["palette"]


def get_palette(name):
    """Return the palette dict for ``name``, falling back to Flame."""
    return PALETTES[resolve_palette_id(name)]


def role_color(role):
    """Return the fixed role hue for a specialist name."""
    return ROLE_COLORS.get(str(role or "").strip().lower(), ROLE_COLORS["other"])


# How far each prose heading tone leans from the body text color toward a theme hue.
# Softened tints (never the raw hue) give long replies a readable structure while body
# text stays white: H1 and H2 lean toward the primary heat hue, H3 and links toward the
# secondary ``ice`` hue.
HEADING_TINTS = {"h1": 0.55, "h2": 0.40, "h3": 0.40}


def heading_colors(name):
    """Return ``{"h1", "h2", "h3", "link"}`` prose colors derived from palette ``name``.

    Derived, not hand-picked, so every theme gets them. Example (Crimson): H1 and H2
    are soft coral, H3 and links a soft sky blue, all close enough to paper to read
    as text rather than as alerts.
    """
    pal = get_palette(name)
    primary_hue = pal["heat"][3]
    h3 = lerp_hex(pal["paper"], pal["ice"], HEADING_TINTS["h3"])
    return {
        "h1": lerp_hex(pal["paper"], primary_hue, HEADING_TINTS["h1"]),
        "h2": lerp_hex(pal["paper"], primary_hue, HEADING_TINTS["h2"]),
        "h3": h3,
        "link": h3,
    }


def palette_css_variables(name):
    """Return ``neo-*`` CSS variables (plus Textual's link colors) for palette ``name``."""
    pal = get_palette(name)
    heat = pal["heat"]
    accents = accent_roles(name)
    headings = heading_colors(name)
    variables = {
        "neo-h1": headings["h1"],
        "neo-h2": headings["h2"],
        "neo-h3": headings["h3"],
        "neo-link": headings["link"],
        "link-color": headings["link"],
        "link-style": "underline",
        "link-background": "transparent",
        "neo-brass": accents["brass"],
        "neo-brass-deep": accents["brass_deep"],
        "neo-ember-deep": accents["ember_deep"],
        "neo-void": pal["void"],
        "neo-stage": pal["stage"],
        "neo-surface": pal["surface"],
        "neo-raised": pal["raised"],
        "neo-lift": pal["lift"],
        "neo-line": pal["line"],
        "neo-user-bg": pal["user_bg"],
        "neo-user-edge": pal["user_edge"],
        "neo-paper": pal["paper"],
        "neo-body": pal["body"],
        "neo-muted": pal["muted"],
        "neo-faint": pal["faint"],
        "neo-ice": pal["ice"],
        "neo-table-line": pal["heat"][2] if str(name or "").strip().lower() == "emerald" else pal["ice"],
        "neo-ok": pal["ok"],
        "neo-error": pal["error"],
        "neo-warn": pal["warn"],
        "neo-heat-0": heat[0],
        "neo-heat-1": heat[1],
        "neo-heat-2": heat[2],
        "neo-heat-3": heat[3],
        "neo-heat-4": heat[4],
        "neo-diff-add-bg": pal["diff_add_bg"],
        "neo-diff-add-fg": pal["diff_add_fg"],
        "neo-diff-del-bg": pal["diff_del_bg"],
        "neo-diff-del-fg": pal["diff_del_fg"],
    }
    # One variable per mode, so neo.tcss can paint the mode chip without naming a color.
    for mode_id, color in MODE_COLORS.items():
        variables["neo-mode-" + mode_id] = color
    # One variable per code role; syntax.py names these variables, never a hex color.
    for role in CODE_ROLES:
        variables["neo-code-" + role] = pal["code"][role]
    return variables


def build_textual_theme(name):
    """Build a Textual ``Theme`` exposing ``$neo-*`` variables for ``name``."""
    from textual.theme import Theme

    pal = get_palette(name)
    heat = pal["heat"]
    return Theme(
        name="neov7-" + resolve_palette_id(name),
        primary=heat[0],
        secondary=pal["ice"],
        accent=heat[2],
        warning=pal["warn"],
        error=pal["error"],
        success=pal["ok"],
        foreground=pal["paper"],
        background=pal["stage"],
        surface=pal["surface"],
        panel=pal["raised"],
        dark=bool(pal["dark"]),
        variables=palette_css_variables(name),
    )


# One registry for the menu, the slash list, /help, and later the agent.
# ``slash`` is the command and its aliases. ``keys`` is shortcut text, or empty.
APP_ACTIONS = [
    {"id": "new-chat", "label": mark("New Chat"), "hint": mark("Start a fresh chat."), "keys": "", "slash": ["/new"], "group": "Chats"},
    {"id": "history", "label": mark("Chat History"), "hint": mark("Open a past chat."), "keys": "", "slash": ["/history", "/sessions", "/resume"], "group": "Chats"},
    {"id": "rename", "label": mark("Rename Chat"), "hint": mark("Name this chat."), "keys": "", "slash": ["/name", "/rename"], "group": "Chats"},
    {"id": "save-chat", "label": mark("Save / Export Chat"), "hint": mark("Copy or save this chat."), "keys": "Ctrl+Y", "slash": ["/save", "/export", "/copy"], "group": "Chats"},
    {"id": "review", "label": mark("Inspect Diffs"), "hint": mark("See files this chat edited."), "keys": "", "slash": [], "group": "Your work"},
    {"id": "workspace", "label": mark("Working Folder"), "hint": mark("Show or switch the working folder."), "keys": "", "slash": ["/cd", "/pwd"], "group": "Your work"},
    {"id": "routines", "label": mark("Routines"), "hint": mark("Saved work on a schedule."), "keys": "", "slash": ["/routines"], "group": "Your work"},
    {"id": "server", "label": mark("Hotfix Server"), "hint": mark("Background server, Telegram bots, and conversations."), "keys": "", "slash": ["/server"], "group": "Your work"},
    {"id": "model", "label": mark("Model"), "hint": mark("Pick the model."), "keys": "Ctrl+P", "slash": ["/model"], "group": "Model and mode"},
    {"id": "mode", "label": mark("Mode"), "hint": mark("Pick the mode."), "keys": "Shift+Tab", "slash": ["/mode"], "group": "Model and mode"},
    {"id": "thinking", "label": mark("Thinking"), "hint": mark("Pick the thinking level."), "keys": "Ctrl+R", "slash": ["/thinking"], "group": "Model and mode"},
    {"id": "harness", "label": mark("Harness"), "hint": mark("Switch harness."), "keys": "", "slash": ["/harness", "/engine"], "group": "Model and mode"},
    {"id": "settings", "label": mark("Settings"), "hint": mark("Theme, language, and keys."), "keys": "Ctrl+S", "slash": ["/settings", "/theme", "/keys"], "group": "Look and feel"},
    {"id": "shortcuts", "label": mark("Shortcuts"), "hint": mark("List every shortcut."), "keys": "Ctrl+K", "slash": [], "group": "Keys and tools"},
    {"id": "help", "label": mark("Help"), "hint": mark("Show commands by task."), "keys": "", "slash": ["/help"], "group": "Help"},
    {"id": "info", "label": mark("Info"), "hint": mark("Show this session's setup."), "keys": "", "slash": ["/info"], "group": "Help"},
    {"id": "hyperlog", "label": mark("Hyperlog"), "hint": mark("Show the diagnostic record, or mark a moment."), "keys": "", "slash": ["/hyperlog"], "group": "Help"},
    {"id": "logs", "label": mark("Logs"), "hint": mark("Events from this session."), "keys": "Ctrl+L", "slash": [], "group": "Help"},
    {"id": "dictation", "label": mark("Dictation"), "hint": mark("Speak instead of typing."), "keys": "Ctrl+Space", "slash": ["/voice", "/dictation"], "group": "Keys and tools"},
]


def app_action(action_id):
    """Return the ``APP_ACTIONS`` row for ``action_id``, or ``None``."""
    for row in APP_ACTIONS:
        if row["id"] == action_id:
            return row
    return None


def slash_commands():
    """Return every slash spelling the registry knows, including aliases."""
    names = []
    for row in APP_ACTIONS:
        for command in row.get("slash") or []:
            if command not in names:
                names.append(command)
    return names


# Default keys for remappable app commands. Esc and End stay fixed.
DEFAULT_KEYMAP = {
    "model": "ctrl+p",
    "mode-picker": "ctrl+m",
    "mode": "shift+tab",
    "theme": "ctrl+t,super+t",
    "language": "ctrl+o",
    "thinking": "ctrl+r",
    "rail": "ctrl+b",
    "shortcuts": "ctrl+k",
    "logs": "ctrl+l",
    "settings": "ctrl+s",
    "save-chat": "ctrl+y",
    "quote": "ctrl+g",
    "quit": "ctrl+q",
}

# Keys a remap may never take. Shift+Tab stays the mode cycle default, but a
# person cannot assign it to a different command.
RESERVED_REMAP_KEYS = {
    "enter", "escape", "tab", "shift+tab",
    "up", "down", "left", "right",
}

# One command browser for the Shortcuts guide. ``fixed`` rows cannot be remapped.
SHORTCUT_ROWS = (
    {"group": "Chat", "id": "new-chat", "label": mark("New Chat"), "slash": "/new", "run": "new-chat"},
    {"group": "Chat", "id": "history", "label": mark("Chat History"), "slash": "/history", "run": "history"},
    {"group": "Chat", "id": "rename", "label": mark("Rename Chat"), "slash": "/rename", "run": "rename"},
    {"group": "Chat", "id": "save-chat", "label": mark("Save / Export Chat"), "slash": "/save", "run": "save-chat"},
    {"group": "Chat", "id": "quote", "label": mark("Quote highlighted text"), "slash": "", "run": "quote"},
    {"group": "Your work", "id": "workspace", "label": mark("Working Folder"), "slash": "/cd", "run": "workspace"},
    {"group": "Composer", "id": "", "label": mark("Send prompt or steer active run"), "keys": "Enter", "slash": "", "fixed": True},
    {"group": "Composer", "id": "", "label": mark("Insert a newline in the composer"), "keys": "Shift+Enter / Ctrl+J", "slash": "", "fixed": True},
    {"group": "Composer", "id": "", "label": mark("Walk prompt history"), "keys": "Up / Down", "slash": "", "fixed": True},
    {"group": "Model and thinking", "id": "model", "label": mark("Model"), "slash": "/model", "run": "model"},
    {"group": "Model and thinking", "id": "mode-picker", "label": mark("Open Mode picker"), "slash": "/mode", "run": "mode"},
    {"group": "Model and thinking", "id": "mode", "label": mark("Cycle to next interaction mode"), "slash": "", "run": "mode"},
    {"group": "Model and thinking", "id": "thinking", "label": mark("Thinking"), "slash": "/thinking", "run": "thinking"},
    {"group": "Model and thinking", "id": "harness", "label": mark("Harness"), "slash": "/harness", "run": "harness"},
    {"group": "Look", "id": "theme", "label": mark("Cycle to the next theme"), "slash": "/theme", "run": "theme"},
    {"group": "Look", "id": "language", "label": mark("Cycle to the next language"), "slash": "", "run": ""},
    {"group": "Look", "id": "settings", "label": mark("Settings"), "slash": "/settings", "run": "settings"},
    {"group": "Panels", "id": "rail", "label": mark("Toggle left control rail"), "slash": "", "run": "rail"},
    {"group": "Panels", "id": "review", "label": mark("Inspect Diffs"), "slash": "", "run": "review"},
    {"group": "Panels", "id": "logs", "label": mark("Logs"), "slash": "", "run": "logs"},
    {"group": "Routines", "id": "routines", "label": mark("Routines"), "slash": "/routines", "run": "routines"},
    {"group": "Routines", "id": "server", "label": mark("Hotfix Server"), "slash": "/server", "run": "server"},
    {"group": "Help", "id": "shortcuts", "label": mark("Shortcuts"), "slash": "", "run": "shortcuts"},
    {"group": "Help", "id": "help", "label": mark("Help"), "slash": "/help", "run": "help"},
    {"group": "Help", "id": "info", "label": mark("Info"), "slash": "/info", "run": "info"},
    {"group": "Help", "id": "hyperlog", "label": mark("Hyperlog"), "slash": "/hyperlog", "run": "hyperlog"},
    {"group": "Help", "id": "quit", "label": mark("Quit"), "slash": "", "run": "quit"},
    {"group": "Help", "id": "", "label": mark("Stop active run or close current popup"), "keys": "Esc", "slash": "", "fixed": True},
    {"group": "Help", "id": "", "label": mark("Jump to latest message in transcript"), "keys": "End", "slash": "", "fixed": True},
)


def normalize_key(key):
    """Return a Textual-style key string: lowercase, trimmed, plus signs kept.

    Example: ``normalize_key("Ctrl+P") == "ctrl+p"``.
    """
    raw = str(key or "").strip().lower().replace(" ", "")
    raw = raw.replace("control+", "ctrl+").replace("cmd+", "super+").replace("command+", "super+")
    return raw


def key_display(key):
    """Return a short display spelling such as ``Ctrl+P`` or ``Ctrl+T / Cmd+T``."""
    parts = []
    for piece in str(key or "").split(","):
        token = normalize_key(piece)
        if not token:
            continue
        bits = []
        for bit in token.split("+"):
            if bit in ("ctrl", "alt", "shift", "super"):
                bits.append({"ctrl": "Ctrl", "alt": "Alt", "shift": "Shift", "super": "Cmd"}[bit])
            elif bit == "tab":
                bits.append("Tab")
            elif len(bit) == 1:
                bits.append(bit.upper())
            else:
                bits.append(bit[:1].upper() + bit[1:])
        parts.append("+".join(bits))
    return " / ".join(parts)


def current_keymap(saved=None):
    """Return the live keymap: defaults, then any saved remaps for known actions."""
    merged = dict(DEFAULT_KEYMAP)
    if isinstance(saved, dict):
        for action, key in saved.items():
            action_id = str(action or "")
            wanted = normalize_key(key)
            if action_id in DEFAULT_KEYMAP and wanted:
                merged[action_id] = wanted
    return merged


def key_text(action_id, keymap=None):
    """Return the display key for ``action_id`` from ``keymap`` or the defaults."""
    live = current_keymap(keymap)
    raw = live.get(str(action_id or "")) or ""
    return key_display(raw)


def shortcut_row_key(row, keymap=None):
    """Return the key text shown for one Shortcuts guide row."""
    if row.get("fixed"):
        return str(row.get("keys") or "")
    action_id = str(row.get("id") or "")
    if action_id in DEFAULT_KEYMAP:
        return key_text(action_id, keymap)
    return str(row.get("keys") or "")


def validate_keymap_change(action_id, new_key, keymap=None):
    """Return ``(ok, message)`` for a proposed remap of ``action_id`` to ``new_key``.

    Refuses reserved keys, a bare printable character, and a key another action
    already uses. The message names the conflict when there is one.
    """
    action_id = str(action_id or "")
    if action_id not in DEFAULT_KEYMAP:
        return False, "That command cannot be remapped."
    wanted = normalize_key(new_key)
    if not wanted:
        return False, "Press a key with a modifier, such as Ctrl or Alt."
    if wanted in RESERVED_REMAP_KEYS:
        return False, "That key is reserved."
    if len(wanted) == 1 and wanted.isprintable():
        return False, "A single letter or symbol needs a modifier."
    live = current_keymap(keymap)
    for other, key in live.items():
        if other == action_id:
            continue
        owned = [normalize_key(part) for part in str(key).split(",")]
        if wanted in owned or wanted == normalize_key(key):
            return False, "That key is already used by %s." % other
    return True, ""


def actions_with_live_keys(keymap=None):
    """Return ``APP_ACTIONS`` copies whose ``keys`` text follows the live keymap."""
    rows = []
    live = current_keymap(keymap)
    for row in APP_ACTIONS:
        copy = dict(row)
        action_id = str(row.get("id") or "")
        if action_id in live:
            copy["keys"] = key_text(action_id, live)
        elif action_id == "mode":
            copy["keys"] = key_text("mode", live)
        rows.append(copy)
    return rows
