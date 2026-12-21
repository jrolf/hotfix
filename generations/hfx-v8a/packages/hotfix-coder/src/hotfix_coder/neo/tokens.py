"""Design tokens, palettes, glyphs, motion timings, and default variants for Neo.

This is the only module in ``hotfix_coder.neo`` where raw hex color values appear.
Everything else reads from the active palette dict or the ``$neo-*`` Textual theme
variables registered from it.
"""

SNAP = 0.08
EASE = 0.16
SETTLE = 0.26

GLYPHS = {
    "mark_top": "\u259f\u2599",
    "mark_emoji": "\U0001f525",
    "dot": "\u00b7",
    "caret": "\u25be",
    "chevron": "\u203a",
    "bullet_done": "\u25cf",
    "bullet_live": "\u25c9",
    "bullet_wait": "\u25cb",
    "check": "\u2713",
    "cross": "\u2717",
    "stop": "\u25a0",
    "rail_toggle": "\u25e7",
    "menu": "\u2630",
    "tree_end": "\u2570",
    "bar_left": "\u258d",
    "bar_thick": "\u2503",
    "heat_full": "\u2501",
    "heat_tip": "\u2578",
    "down": "\u2193",
    "block_full": "\u2588",
    "block_light": "\u2591",
    "dot_on": "\u25cf",
    "dot_off": "\u25cb",
}

ROLE_COLORS = {
    "scout": "#7dd3fc",
    "researcher": "#f0abfc",
    "architect": "#c4b5fd",
    "builder": "#fbbf24",
    "verifier": "#6ee7a8",
    "debugger": "#f87171",
    "reviewer": "#93c5fd",
    "other": "#a5b4fc",
}

PALETTES = {
    "ember": {
        "label": "Ember on Graphite",
        "dark": True,
        "void": "#0b0c0f",
        "stage": "#111318",
        "surface": "#171a21",
        "raised": "#1f232d",
        "lift": "#2a2f3c",
        "line": "#2b3140",
        "paper": "#f2efe9",
        "body": "#d9d5cc",
        "muted": "#8c93a3",
        "faint": "#596072",
        "ice": "#5cc8ff",
        "ok": "#5fe3a1",
        "error": "#ff5d6c",
        "warn": "#ffb224",
        "diff_add_bg": "#11261b",
        "diff_add_fg": "#a7f3c4",
        "diff_del_bg": "#2a1316",
        "diff_del_fg": "#fca5a5",
        "heat": ["#ff4d2e", "#ff7a1a", "#ffb224", "#ffe08a", "#fff6e0"],
    },
    "slate-neon": {
        "label": "Slate Neon",
        "dark": True,
        "void": "#0b0f19",
        "stage": "#0f1117",
        "surface": "#131824",
        "raised": "#161b26",
        "lift": "#24304a",
        "line": "#2b354b",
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
        "heat": ["#6366f1", "#8b9cf7", "#7dd3fc", "#5cc8ff", "#e0f2fe"],
    },
    "arcade": {
        "label": "Arcade Duotone",
        "dark": True,
        "void": "#050408",
        "stage": "#07060b",
        "surface": "#100d18",
        "raised": "#191426",
        "lift": "#27203b",
        "line": "#32294a",
        "paper": "#f5f3ff",
        "body": "#d6d0e8",
        "muted": "#948bb0",
        "faint": "#61597a",
        "ice": "#19e3ff",
        "ok": "#4ef2a6",
        "error": "#ff4d79",
        "warn": "#ffd166",
        "diff_add_bg": "#0e261f",
        "diff_add_fg": "#8ef7c5",
        "diff_del_bg": "#2b1020",
        "diff_del_fg": "#ff99b8",
        "heat": ["#ff2bd6", "#d93df0", "#b14dff", "#6e9bff", "#19e3ff"],
    },
}

DEFAULT_VARIANT = {
    "palette": "ember",
    "mark": "drawn",
    "nav": "menu",
    "rail": "right",
    "density": "live",
    "motion": "full",
    "controls": "inside",
}


def get_palette(name):
    """Return the palette dict for ``name``, falling back to ``ember``."""
    return PALETTES.get(str(name or "").strip().lower(), PALETTES["ember"])


def role_color(role):
    """Return the fixed role hue for a specialist name."""
    return ROLE_COLORS.get(str(role or "").strip().lower(), ROLE_COLORS["other"])


def palette_css_variables(name):
    """Return a dict of ``neo-*`` CSS variables for palette ``name``."""
    pal = get_palette(name)
    heat = pal["heat"]
    return {
        "neo-void": pal["void"],
        "neo-stage": pal["stage"],
        "neo-surface": pal["surface"],
        "neo-raised": pal["raised"],
        "neo-lift": pal["lift"],
        "neo-line": pal["line"],
        "neo-paper": pal["paper"],
        "neo-body": pal["body"],
        "neo-muted": pal["muted"],
        "neo-faint": pal["faint"],
        "neo-ice": pal["ice"],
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


def build_textual_theme(name):
    """Build a Textual ``Theme`` exposing ``$neo-*`` variables for ``name``."""
    from textual.theme import Theme

    pal = get_palette(name)
    heat = pal["heat"]
    return Theme(
        name="neo-" + (name if name in PALETTES else "ember"),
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
