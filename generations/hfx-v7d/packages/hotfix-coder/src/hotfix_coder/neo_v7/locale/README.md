# Neo V7 Locale Catalogs

JSON translation catalogs for the six non-English languages supported by Neo V7: Latin American Spanish (`es-419.json`), Brazilian Portuguese (`pt-BR.json`), French (`fr.json`), German (`de.json`), Japanese (`ja.json`), and Simplified Chinese (`zh-Hans.json`).

English (`en`) is the source language in code and the automatic fallback when a key is missing or empty, so there is no `en.json`.

## Format and translator rules

Each file is a flat JSON object mapping the exact English source string to its translation, encoded as UTF-8 with real characters (`ensure_ascii=False`), sorted by key.

1. Translate meaning, not words. Keep each string about as short as the English; these are labels in a terminal.
2. Keep every `%(name)s` or `%(name)d` placeholder exactly, with the same name.
3. Keep key names (`Enter`, `Esc`, `Ctrl+O`, `Up/Down`, `Left/Right`, `Shift+Tab`), "Hotfix Coder", the seven mode names (`Coder`, `Thinker`, `Planner`, `Inventor`, `Explorer`, `Executor`, `Breaker`), model names, and technical terms (`token`, `diff`, `API`, `URL`) unchanged.
4. Register: Spanish uses neutral Latin American vocabulary with "tu" and avoids Spain-only words. Portuguese is Brazilian with "voce". French uses "vous" with an ordinary space before `:` and `?`. German uses "du". Japanese uses polite form for sentences and plain noun phrases for labels. Chinese is Simplified with mainland terminology.
5. Headings that are ALL CAPS in English stay all caps in languages that have case.

## Syncing keys

Run `python scripts/sync_locales.py` from the repository root to check for missing or orphaned keys, or `python scripts/sync_locales.py --write` to add missing keys (with empty values) and remove orphaned keys.
