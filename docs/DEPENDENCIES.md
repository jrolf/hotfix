# Dependencies

Status: governing rule for every library Hotfix installs.
Scope: the five live `pyproject.toml` files, the release gate, `hotfix doctor`, playtests, and any later change that adds, removes, or moves a library.
Read this before changing a pin, a Python version, or the way a release checks an install.

A Hotfix release is tested on one exact set of library versions. Every requirement in the live packages names that version with `==`. A new install, an update, a playtest, and the release gate all resolve or check that same set. A library published after the release does not enter a user's environment until a later Hotfix release moves the pin on purpose.

## 1. What is pinned

- One exact version per third-party library, including libraries that Textual, Rich, sounddevice, and soundfile install. The sixteen runtime libraries are textual, rich, tzdata, thoughtflow, numpy, sounddevice, soundfile, markdown-it-py, mdit-py-plugins, linkify-it-py, mdurl, platformdirs, pygments, typing-extensions, cffi, and pycparser.
- The five Hotfix packages pin each other at the release version. An update moves coder, harness, studio, lite, and server together.
- The build backend is pinned too: `hatchling==1.33.0`.
- The tested Python is 3.12. The install scripts, the `uv tool` command, and the Homebrew formula ask for that version. `requires-python` stays `>=3.12`, because a cap would make `pip` on a newer Python quietly install an older, unpinned release.

The pins live in:

- [`packages/hotfix-harness/pyproject.toml`](../packages/hotfix-harness/pyproject.toml)
- [`packages/hotfix-coder/pyproject.toml`](../packages/hotfix-coder/pyproject.toml)
- [`packages/hotfix-studio/pyproject.toml`](../packages/hotfix-studio/pyproject.toml)
- [`packages/hotfix-lite/pyproject.toml`](../packages/hotfix-lite/pyproject.toml)
- [`packages/hotfix-server/pyproject.toml`](../packages/hotfix-server/pyproject.toml)

[`uv.lock`](../uv.lock) records the same set for a checkout. `uv sync --all-packages` brings `.venv` to it.

## 2. How each situation is covered

- **New install.** The pins are in the package metadata, so the install script, `uv tool`, Homebrew, `pipx`, and `pip` all resolve the same sixteen versions. The release gate installs the built wheels into a fresh Python 3.12 environment and refuses a release whose installed set differs from the pins. After publishing, the release tags and the GitHub release are created, and then the same check runs against PyPI. The Homebrew formula is written only after that check passes.
- **Update.** The five packages pin each other exactly. The release gate rehearses an update from the published release with both `uv tool upgrade` and `pip install --upgrade`. `hotfix doctor` reports any install whose libraries differ.
- **Playtest.** A playtest session refuses to start unless the running Python is 3.12 and its libraries match the pins. The Docker image is rebuilt when any pin changes. Scripted clicks name the widget under the pointer, as a mouse does. Every session record names its libraries.
- **Release.** The gate builds its own Python 3.12 environment from the pins and runs the unit batteries and the scripted probes on it, whatever Python started the script.
- **Development.** `uv.lock` matches the pins, and `uv sync --all-packages` brings `.venv` to the same set.

## 3. How to move a pin

Move a pin as its own change.

1. Change the exact version in the package that declares it. If Textual or Rich starts requiring a different indirect library, pin that library in `hotfix-coder` as well.
2. Run `uv lock` and `uv sync --all-packages`.
3. Run `python3 scripts/release.py`. The gate builds a fresh environment, runs the unit batteries and the probes, installs the wheels, and rehearses an update.
4. Record the move in the changelogs.

`uv pip list --outdated --python .venv/bin/python` shows what upstream has released. A newer upstream version is not a reason to move a pin until that release gate has passed on it.

## 4. What 2026-12-28 taught

The release checks ran on whichever Python started them. Bare `python3` on the development Mac had Textual 6.11, while users installed Textual 8.2.8. A picker click that raised `ScreenStackError` on 8.2.8 stayed quiet on 6.11.

The playtest driver also clicked by screen position. Textual's test pilot labeled that click as landing on the dialog itself, so a dialog treated an inside click as a click on its backdrop. A real mouse names the widget under the pointer. The New Chat, Save, and "dialog closes" findings from that night came from the test's clicks. The Mode, History, and Harness pickers had a separate real bug: one click selected the row twice.

## 5. What is not covered

- The `pyproject.toml` files inside frozen generation folders. Those files are never installed. A generation runs on the libraries of the installed Hotfix.
- A `pip` or `pipx` install on a Python other than 3.12. `hotfix doctor` warns, and a playtest refuses to start.
- The terminal, the operating system, and fonts. Those stay with the person running Hotfix.
