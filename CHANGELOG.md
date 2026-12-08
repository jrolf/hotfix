# Changelog

All notable changes across the `jrolf/hotfix` workspace (`hotfix-harness`, `hotfix-coder`, and `hotfix-studio`) are documented in this file.

## [0.5.0a0] - 2026-12-08

### Added

- Unified the Hotfix ecosystem into a single MIT `uv` workspace housing three strictly decoupled, independently publishable PyPI packages (`hotfix-harness`, `hotfix-coder`, and `hotfix-studio`).
- **`hotfix-harness`**: Extracted the pure-Python cognitive engine (`thoughtflow>=0.3.1` + `numpy>=1.26` only, zero UI dependencies) with the 4-Zone Context MMU, Thin Strategist + 6 Clean-Room Specialists, Stage Clock, Draft Gate, 5-primitive `.hotfix/` extensibility, `SessionEngine`, Studio Protocol v2 JSONL `rpc/`, `hotfix migrate-tfc` credential migration, and pre-tuned `Qwen 3.8` / `Qwen 4` local inference profiles (`mlx-local`, `vllm`, `sglang`, `llamacpp`, `ollama`).
- **`hotfix-coder`**: Extracted the terminal client (`hotfix` and `hfx` executables) with the full-screen Slate & Warm Paper Textual interface, 12 color themes, 3-pane `--tui` workbench, Rich `--repl`, and `hotfix studio` entry-point delegation.
- **`hotfix-studio`**: Synthesized the zero-Electron browser IDE and multi-harness scratch worktree Arena (`hotfix-studio` and `hotfix studio`), featuring a standalone loopback LLM telemetry gateway, shared `hotfix_harness` sovereignty vault, `Hotfix` / `Pi` / `qwen-code` ACP / external CLI drivers, pre-turn git checkpoints, and local compute Control Room probes.

## [0.0.1a0] - 2026-12-08

### Added

- Pre-release PyPI namespace reservation build target (`0.0.1a0`) for `hotfix-harness`, `hotfix-coder`, and `hotfix-studio`.
