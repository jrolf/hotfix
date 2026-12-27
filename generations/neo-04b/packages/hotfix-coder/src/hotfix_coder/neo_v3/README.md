# `hotfix_coder.neo_v3`

Isolated clickable V3 prototype for Hotfix Coder (`~/.local/bin/hotfix neo-v3`).

Built with Textual (`OptionList`, `DataTable`, `TabbedContent`, `VerticalScroll`, `TextArea`), Rich, and the Python standard library only. Imports nothing from `hotfix_harness` or production `interface.py`.

## Key V3 refinements

- Keyboard-navigable, left-aligned, roomy modals (`OptionList` and `DataTable`) with arrow keys + Return + Escape.
- Clean top bar (`[ ◧ ]` rail toggle + flame brand linking to `https://hotfixcoder.com`; right-side buttons ordered `Copy Chat`, `View Logs`, `Shortcuts`, `Settings`; no workspace/session clutter).
- Tight `height: auto` left rail (`MODEL`, `CONTEXT`, `COST`, `CREW`, `CHANGES`).
- 130-column reading width and `"Made with ❤️ by James Rolfsen"` LinkedIn credit below the composer (hidden when narrow).
- Two-tier onboarding (API Model vs Local Model, then provider list, with fast paths for OpenRouter, Ollama, and MLX plus friendly error/retry handling).
- Left-aligned nested and parallel subagent tree, streamed code blocks and diffs, and slimmed-down turn footer.
