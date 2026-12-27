"""Textual theme bridge: palette from harness, CSS variables for Hotfix and legacy TFC."""

from hotfix_harness.conversation.themes import (
    DEFAULT_THEME,
    THEMES,
    build_palette,
    next_theme,
    normalize_theme,
    theme_ids,
)

__all__ = [
    "DEFAULT_THEME",
    "THEMES",
    "build_palette",
    "next_theme",
    "normalize_theme",
    "theme_ids",
    "textual_theme",
]


def textual_theme(theme_id):
    """Return a Textual Theme with ``$hotfix-*`` and ``$tfc-*`` CSS variables."""
    from textual.theme import Theme

    theme_id = normalize_theme(theme_id)
    palette = build_palette(theme_id)
    variables = {}
    for key, value in palette.items():
        if " " in value:
            continue
        css_key = key.replace("_", "-")
        variables["hotfix-" + css_key] = value
        variables["tfc-" + css_key] = value
    return Theme(
        name="hotfix-" + theme_id,
        primary=palette["accent"],
        secondary=palette["role_scout"],
        accent=palette["role_architect"],
        warning=palette["warn"],
        error=palette["err"],
        success=palette["ok"],
        foreground=palette["agent_text"],
        background=palette["canvas"],
        surface=palette["canvas"],
        panel=palette["chrome"],
        dark=bool(THEMES[theme_id]["dark"]),
        variables=variables,
    )
