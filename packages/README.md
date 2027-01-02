# Hotfix Workspace Packages

This directory houses the independently publishable Python packages that make up the `jrolf/hotfix` monorepo:

- [`hotfix-harness/`](hotfix-harness/README.md): Pure-Python context-engineered multi-agent coding kernel built on `thoughtflow>=0.3.1` and `numpy>=1.26`.
- [`hotfix-coder/`](hotfix-coder/README.md): Terminal coding client (`hotfix` and `hfx`) providing the full-screen Slate & Warm Paper Textual interface, 3-pane `--tui` workbench, and Rich `--repl`.
- [`hotfix-studio/`](hotfix-studio/README.md): Zero-Electron browser IDE, 4-Zone Context MMU inspector, and multi-harness scratch worktree Arena (`hotfix-studio` and `hotfix studio`).
- [`hotfix-lite/`](hotfix-lite/README.md): Lean install of one Hotfix harness generation for serverless and other small installs.
- [`hotfix-server/`](hotfix-server/README.md): Opt-in background server for Telegram chat, resource limits, and a local control API. It imports only the Python standard library.
