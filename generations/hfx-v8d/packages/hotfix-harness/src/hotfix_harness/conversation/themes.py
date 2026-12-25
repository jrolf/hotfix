"""Color themes for the full-screen interface (and the shared ``PALETTE``).

A theme is a plain dict: an ``id``, a ``label``, a ``dark`` flag, and ``colors``, the
twenty-ish hex values that give the theme its character (canvas, cards, the person's blue
and the agent's paper tones, accent, status hues). ``build_palette(theme_id)`` expands that
into the full ``PALETTE`` dict every renderer reads: it fills in the derived colors (diff
tints, chip text, role and mode hues, hover and selection shades) so a theme only has to
state what is unique about it. Any derived key can still be overridden by naming it in
``colors``.

Three consumers share one source of truth:

- ``hotfix_coder/rich_repl.py`` builds its ``PALETTE`` from the default theme, so
  the scrolling REPL and the full-screen interface agree.
- ``hotfix_coder/interface.py`` registers one Textual ``Theme`` per entry (``textual_theme``)
  whose ``variables`` are the palette, exposed to CSS as ``$tfc-<key>`` with hyphens
  (``card_edge`` is ``$tfc-card-edge``), and swaps the live ``PALETTE`` in place when the
  person switches themes.
- ``hotfix_harness/conversation/engine.py`` lists ids for ``/theme``.

This module imports nothing outside the standard library at import time (Textual is
imported inside ``textual_theme``), so the engine can use it without the ``tui`` extras.

Example::

    >>> palette = build_palette("paper-light")
    >>> palette["canvas"]
    '#faf6ee'
"""

DEFAULT_THEME = "slate-paper"

# The "Slate & Warm Paper" palette in full. It is the only theme that spells out every
# key, so the original look is preserved exactly; the others derive the rest.
_SLATE_PAPER_FULL = {
    "canvas": "#0f1117",
    "chrome": "#161b26",
    "hairline": "#242b3d",
    "card": "#131824",
    "card_edge": "#303a52",
    "user_bg": "#172230",
    "user_edge": "#38bdf8",
    "user_label": "#7dd3fc",
    "user_text": "#bae6fd",
    "agent_label": "#a5b4fc",
    "agent_text": "#eceae4",
    "agent_rail": "#2e374d",
    "accent": "#8b9cf7",
    "heading": "#c7d2fe",
    "code": "#f0c674",
    "code_bg": "#1d2333",
    "muted": "#8892a8",
    "faint": "#5c667d",
    "ok": "#6ee7a8",
    "warn": "#f5c06b",
    "err": "#f87171",
    "shell": "#e2c08d",
    "ink": "#0b1220",
    "diff_add": "#a7f3c4 on #11261b",
    "diff_remove": "#fca5a5 on #2a1316",
    "role_scout": "#7dd3fc",
    "role_researcher": "#f0abfc",
    "role_architect": "#c4b5fd",
    "role_builder": "#fbbf24",
    "role_verifier": "#6ee7a8",
    "role_debugger": "#f87171",
    "role_reviewer": "#93c5fd",
    "role_other": "#a5b4fc",
    "mode_coder": "#6ee7a8",
    "mode_thinker": "#f5c06b",
    "mode_planner": "#c4b5fd",
    "mode_inventor": "#f0abfc",
    "mode_explorer": "#93c5fd",
    "mode_executor": "#fbbf24",
    "mode_breaker": "#f87171",
    "mode_agent": "#6ee7a8",
    "mode_plan": "#c4b5fd",
    "mode_auto": "#93c5fd",
    "mode_ask": "#f5c06b",
    "hover": "#2a3350",
    "highlight": "#24304a",
    "dockline": "#1b2232",
    "plan": "#c4b5fd",
    "errtext": "#fca5a5",
    "selection": "#33456e",
    "selection_fg": "#f8fafc",
}

_DARK_ROLES = {
    "role_scout": "#7dd3fc",
    "role_researcher": "#f0abfc",
    "role_architect": "#c4b5fd",
    "role_builder": "#fbbf24",
    "role_verifier": "#6ee7a8",
    "role_debugger": "#f87171",
    "role_reviewer": "#93c5fd",
    "role_other": "#a5b4fc",
}

_LIGHT_ROLES = {
    "role_scout": "#0b7fb3",
    "role_researcher": "#a43fa8",
    "role_architect": "#6c4fc0",
    "role_builder": "#b97700",
    "role_verifier": "#1f8a4c",
    "role_debugger": "#c0392b",
    "role_reviewer": "#2f6fdd",
    "role_other": "#4b5fd6",
}

THEMES = {
    "slate-paper": {
        "label": "Slate & Warm Paper (default)",
        "dark": True,
        "colors": _SLATE_PAPER_FULL,
    },
    "obsidian-amber": {
        "label": "Obsidian Amber",
        "dark": True,
        "colors": {
            "canvas": "#0d0d0f", "chrome": "#151517", "hairline": "#26262a",
            "card": "#121214", "card_edge": "#34343a",
            "user_bg": "#1a1f26", "user_edge": "#7aa2c7", "user_label": "#9bbbd8", "user_text": "#c9dcea",
            "agent_label": "#e0a458", "agent_text": "#ece4d6",
            "accent": "#e0a458", "heading": "#f2c681", "code": "#e8b86d", "code_bg": "#1e1c19",
            "muted": "#8f8a80", "faint": "#5e5a52",
            "ok": "#8fbf7f", "warn": "#e0a458", "err": "#e06c6c", "selection": "#3b3322",
        },
    },
    "nordic-frost": {
        "label": "Nordic Frost",
        "dark": True,
        "colors": {
            "canvas": "#242933", "chrome": "#2b303b", "hairline": "#3b4252",
            "card": "#272c37", "card_edge": "#434c5e",
            "user_bg": "#2a3a4a", "user_edge": "#88c0d0", "user_label": "#8fbcbb", "user_text": "#d3eaf0",
            "agent_label": "#81a1c1", "agent_text": "#eceff4",
            "accent": "#88c0d0", "heading": "#b8d4e3", "code": "#ebcb8b", "code_bg": "#303644",
            "muted": "#9aa5b8", "faint": "#667085",
            "ok": "#a3be8c", "warn": "#ebcb8b", "err": "#bf616a", "selection": "#3d5068",
        },
    },
    "tokyo-night": {
        "label": "Tokyo Night",
        "dark": True,
        "colors": {
            "canvas": "#1a1b26", "chrome": "#16161e", "hairline": "#292e42",
            "card": "#1f2335", "card_edge": "#3b4261",
            "user_bg": "#1f2a44", "user_edge": "#7aa2f7", "user_label": "#7dcfff", "user_text": "#b4d4ff",
            "agent_label": "#bb9af7", "agent_text": "#d5d8ef",
            "accent": "#7aa2f7", "heading": "#c0caf5", "code": "#e0af68", "code_bg": "#24283b",
            "muted": "#7f87ad", "faint": "#565f89",
            "ok": "#9ece6a", "warn": "#e0af68", "err": "#f7768e", "selection": "#33467c",
        },
    },
    "catppuccin-mocha": {
        "label": "Catppuccin Mocha",
        "dark": True,
        "colors": {
            "canvas": "#1e1e2e", "chrome": "#181825", "hairline": "#313244",
            "card": "#232334", "card_edge": "#45475a",
            "user_bg": "#1f2e3f", "user_edge": "#89dceb", "user_label": "#89b4fa", "user_text": "#bfe3f7",
            "agent_label": "#cba6f7", "agent_text": "#cdd6f4",
            "accent": "#cba6f7", "heading": "#f5c2e7", "code": "#f9e2af", "code_bg": "#2a2b3c",
            "muted": "#9399b2", "faint": "#6c7086",
            "ok": "#a6e3a1", "warn": "#f9e2af", "err": "#f38ba8", "selection": "#45475a",
        },
    },
    "gruvbox-warm": {
        "label": "Gruvbox Warm",
        "dark": True,
        "colors": {
            "canvas": "#1d2021", "chrome": "#282828", "hairline": "#3c3836",
            "card": "#232526", "card_edge": "#504945",
            "user_bg": "#1f2f2c", "user_edge": "#8ec07c", "user_label": "#83c5a0", "user_text": "#bfe3d0",
            "agent_label": "#fabd2f", "agent_text": "#ebdbb2",
            "accent": "#fe8019", "heading": "#fabd2f", "code": "#fabd2f", "code_bg": "#32302f",
            "muted": "#a89984", "faint": "#7c6f64",
            "ok": "#b8bb26", "warn": "#fabd2f", "err": "#fb4934", "selection": "#504945",
        },
    },
    "rose-pine": {
        "label": "Rose Pine",
        "dark": True,
        "colors": {
            "canvas": "#191724", "chrome": "#1f1d2e", "hairline": "#26233a",
            "card": "#1c1a2b", "card_edge": "#403d52",
            "user_bg": "#1d2b33", "user_edge": "#9ccfd8", "user_label": "#9ccfd8", "user_text": "#c4e8ee",
            "agent_label": "#c4a7e7", "agent_text": "#e0def4",
            "accent": "#c4a7e7", "heading": "#ebbcba", "code": "#f6c177", "code_bg": "#26233a",
            "muted": "#908caa", "faint": "#6e6a86",
            "ok": "#8fd3a8", "warn": "#f6c177", "err": "#eb6f92", "selection": "#403d52",
        },
    },
    "everforest": {
        "label": "Everforest",
        "dark": True,
        "colors": {
            "canvas": "#232a2e", "chrome": "#2b3339", "hairline": "#3a454a",
            "card": "#272e33", "card_edge": "#4a555b",
            "user_bg": "#26363f", "user_edge": "#7fbbb3", "user_label": "#83c092", "user_text": "#cbe6df",
            "agent_label": "#dbbc7f", "agent_text": "#d3c6aa",
            "accent": "#a7c080", "heading": "#dbbc7f", "code": "#dbbc7f", "code_bg": "#313b41",
            "muted": "#9da9a0", "faint": "#6f7b74",
            "ok": "#a7c080", "warn": "#dbbc7f", "err": "#e67e80", "selection": "#425047",
        },
    },
    "solarized-dark": {
        "label": "Solarized Dark",
        "dark": True,
        "colors": {
            "canvas": "#002b36", "chrome": "#073642", "hairline": "#0d4552",
            "card": "#00303b", "card_edge": "#1b5461",
            "user_bg": "#04404f", "user_edge": "#2aa198", "user_label": "#35c4b9", "user_text": "#a8e6df",
            "agent_label": "#d9a520", "agent_text": "#eee8d5",
            "accent": "#268bd2", "heading": "#b8c4c4", "code": "#d9a520", "code_bg": "#073642",
            "muted": "#839496", "faint": "#586e75",
            "ok": "#9bb300", "warn": "#d9a520", "err": "#e5524f", "selection": "#1b5461",
        },
    },
    "dracula-soft": {
        "label": "Dracula Soft",
        "dark": True,
        "colors": {
            "canvas": "#1e1f29", "chrome": "#232430", "hairline": "#343746",
            "card": "#21222c", "card_edge": "#44475a",
            "user_bg": "#1f2f3a", "user_edge": "#8be9fd", "user_label": "#8be9fd", "user_text": "#c5f3fb",
            "agent_label": "#bd93f9", "agent_text": "#f2f1ea",
            "accent": "#bd93f9", "heading": "#d6bcfa", "code": "#f1fa8c", "code_bg": "#2b2d3a",
            "muted": "#9aa0bd", "faint": "#666b8a",
            "ok": "#6ee79a", "warn": "#ffb86c", "err": "#ff6e6e", "selection": "#44475a",
        },
    },
    "paper-light": {
        "label": "Paper (light)",
        "dark": False,
        "colors": {
            "canvas": "#faf6ee", "chrome": "#f1ebdf", "hairline": "#e0d8c8",
            "card": "#f4efe4", "card_edge": "#cfc5b0",
            "user_bg": "#e3ecf7", "user_edge": "#2f6fdd", "user_label": "#1f55b8", "user_text": "#1d3a6b",
            "agent_label": "#6b4eaa", "agent_text": "#2b2a28",
            "accent": "#4b5fd6", "heading": "#3a3f8f", "code": "#9a5b00", "code_bg": "#ebe3d3",
            "muted": "#6f6a60", "faint": "#9a9486",
            "ok": "#1f8a4c", "warn": "#a8650a", "err": "#c0392b", "selection": "#cfdcf5",
        },
    },
    "solarized-light": {
        "label": "Solarized Light",
        "dark": False,
        "colors": {
            "canvas": "#fdf6e3", "chrome": "#eee8d5", "hairline": "#ddd6c1",
            "card": "#f5eedb", "card_edge": "#c9c1a8",
            "user_bg": "#dfe9f1", "user_edge": "#268bd2", "user_label": "#1a6fb0", "user_text": "#173f63",
            "agent_label": "#6c71c4", "agent_text": "#34464d",
            "accent": "#268bd2", "heading": "#2f4a55", "code": "#8a6700", "code_bg": "#eee8d5",
            "muted": "#657b83", "faint": "#93a1a1",
            "ok": "#6b7a00", "warn": "#a06f00", "err": "#c0302d", "selection": "#cfdcec",
        },
    },
}


def theme_ids():
    """Return every theme id in display order (the default first)."""
    return list(THEMES.keys())


def normalize_theme(name):
    """Return the theme id for ``name`` (an id, a ``tfc-`` prefixed id, or a label); raise ``ValueError``.

    Matching ignores case, spaces, and underscores, so ``Tokyo Night``, ``tokyo_night`` and
    ``tfc-tokyo-night`` all resolve to ``tokyo-night``.
    """
    text = str(name or "").strip().lower().replace("_", "-").replace(" ", "-")
    if text.startswith("tfc-"):
        text = text[4:]
    if text in THEMES:
        return text
    raise ValueError("Unknown theme %r. Themes: %s" % (name, ", ".join(theme_ids())))


def next_theme(current):
    """Return the id after ``current`` in display order (wrapping around)."""
    ids = theme_ids()
    try:
        index = ids.index(normalize_theme(current))
    except ValueError:
        index = -1
    return ids[(index + 1) % len(ids)]


def blend(base, other, amount):
    """Return ``base`` mixed toward ``other`` by ``amount`` (0 to 1) as a ``#rrggbb`` string.

    Example::

        >>> blend("#000000", "#ffffff", 0.5)
        '#808080'
    """
    def parts(color):
        digits = color.lstrip("#")
        return [int(digits[i:i + 2], 16) for i in (0, 2, 4)]

    mixed = []
    for first, second in zip(parts(base), parts(other)):
        mixed.append(int(round(first + (second - first) * amount)))
    return "#%02x%02x%02x" % tuple(mixed)


def build_palette(theme_id=DEFAULT_THEME):
    """Return the full palette dict for ``theme_id``, deriving every key the theme omits.

    Derived keys: ``agent_rail``, ``shell``, ``ink`` (text on chips), ``diff_add`` and
    ``diff_remove`` ("fg on bg" Rich styles), the eight ``role_*`` hues, the four
    ``mode_*`` hues, and the interaction shades ``hover``, ``highlight``, ``dockline``,
    ``plan``, ``errtext``, ``selection``, ``selection_fg``.
    """
    theme = THEMES[normalize_theme(theme_id)]
    colors = dict(theme["colors"])
    dark = bool(theme["dark"])

    canvas = colors["canvas"]
    text = colors["agent_text"]
    accent = colors["accent"]
    ok = colors["ok"]
    err = colors["err"]
    warn = colors["warn"]

    derived = {
        "agent_rail": colors["card_edge"],
        "shell": colors["code"],
        "ink": canvas if dark else "#ffffff",
    }
    if dark:
        derived["diff_add"] = "%s on %s" % (blend(ok, text, 0.35), blend(canvas, ok, 0.14))
        derived["diff_remove"] = "%s on %s" % (blend(err, text, 0.35), blend(canvas, err, 0.14))
    else:
        derived["diff_add"] = "%s on %s" % (blend(ok, "#000000", 0.30), blend(canvas, ok, 0.16))
        derived["diff_remove"] = "%s on %s" % (blend(err, "#000000", 0.30), blend(canvas, err, 0.16))
    derived.update(_DARK_ROLES if dark else _LIGHT_ROLES)
    derived["mode_coder"] = ok
    derived["mode_thinker"] = warn
    derived["mode_planner"] = derived["role_architect"]
    derived["mode_inventor"] = derived["role_researcher"]
    derived["mode_explorer"] = derived["role_reviewer"]
    derived["mode_executor"] = derived["role_builder"]
    derived["mode_breaker"] = derived["role_debugger"]
    derived["mode_agent"] = ok
    derived["mode_plan"] = derived["role_architect"]
    derived["mode_auto"] = derived["role_reviewer"]
    derived["mode_ask"] = warn
    derived["hover"] = blend(colors["chrome"], accent, 0.20)
    derived["highlight"] = blend(colors["chrome"], accent, 0.26)
    derived["dockline"] = colors["hairline"]
    derived["plan"] = derived["role_architect"]
    derived["errtext"] = blend(err, text, 0.35) if dark else blend(err, "#000000", 0.25)
    derived["selection_fg"] = "#f8fafc" if dark else "#101418"

    palette = dict(derived)
    palette.update(colors)
    return palette


# Keys the browser IDE copies onto CSS variables. Rich-only "fg on bg" strings
# stay out of this list because a stylesheet cannot use them as colors.
_STUDIO_COLOR_KEYS = (
    "canvas",
    "chrome",
    "card",
    "card_edge",
    "hairline",
    "agent_text",
    "muted",
    "accent",
    "ok",
    "warn",
    "err",
    "user_label",
    "code",
    "faint",
)


def theme_catalog():
    """Return every theme as ``{id, label, dark, colors}`` for the Studio settings drawer.

    ``colors`` is a small slice of ``build_palette``. The browser maps
    ``agent_text`` to its ``--text`` variable and ``card_edge`` to ``--edge``.
    """
    rows = []
    for theme_id, spec in THEMES.items():
        palette = build_palette(theme_id)
        colors = {}
        for key in _STUDIO_COLOR_KEYS:
            colors[key] = palette.get(key) or ""
        rows.append({
            "id": theme_id,
            "label": spec.get("label") or theme_id,
            "dark": bool(spec.get("dark")),
            "colors": colors,
        })
    return rows
