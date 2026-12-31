# Identity (`prompt/identity/`)

Who Hotfix is, as plain Markdown. Interactive sessions only; eval sessions never see it.

| File | When the model sees it | What it covers |
|---|---|---|
| `SOUL.md` | Every interactive turn, in the prompt prefix | Identity, voice, how to communicate and work |
| `ORIGIN.md` | Attached when asked about, or read as `@identity/ORIGIN.md` | Creator, mission, strengths and tradeoffs |
| `NATURE.md` | Same | What Hotfix is and is not |
| `CRAFT.md` | Same | Engineering convictions |
| `COLLABORATION.md` | Same | How to work with Hotfix and change it |

`prompt/identity_router.py` matches identity questions with plain patterns and attaches the matching file to that turn.

Layers, later winning per file: these files, then the client's layer (`identity_dirs`, how Hotfix Coder adds `CODER.md`, which is appended after `SOUL.md`), then the person's `~/.hotfix/prompt/identity/<FILE>.md`. A 0-byte override disables a file.

Replies also pass through `speech.py`, which removes avoided words from prose and leaves code and quoted text alone. That filter is switched off for now (`speech.ACTIVE`). Keep these files inside that rule. State only things that are true and stable: the model is told to ground identity answers here.
