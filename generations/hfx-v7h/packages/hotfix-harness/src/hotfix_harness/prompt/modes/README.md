# Interaction Mode Cards

This directory holds the per-mode prompt cards injected into the Zone 4 live tail on interactive Strategist turns.

Each file is named `<mode_id>.md` (`coder.md`, `thinker.md`, `planner.md`, `inventor.md`, `explorer.md`, `executor.md`, `breaker.md`) and is kept under 180 words so it is never truncated by the Zone 4 budget.

`render_mode_notice` in `conversation/modes.py` follows the card with one personality line built from the mode's `radar` and `next_steps` fields in `MODE_SPECS` (for example `Personality: radar off; next steps on.`), then closes with the same reply reminder for every mode (`REPLY_REMINDER`: "Reply: bottom line first, the smallest sufficient answer, then stop."). A card that needs a different reply shape says so in its own words, as Explorer and Executor do with "one report at the end". The cards set each mode's stance on top of Hotfix's mode-agnostic identity in `prompt/identity/SOUL.md`, which says its defaults yield to this block.

Users can override any card by placing a matching file at `~/.hotfix/prompt/modes/<mode_id>.md`.
