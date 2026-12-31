# Changelog (`hotfix-studio`)

## [0.18.6] - 2026-12-31

### Changed

- Version moves with the workspace. No Studio behavior changed.

## [0.18.5] - 2026-12-30

### Changed

- Version moves with the workspace. No Studio behavior changed.

## [0.18.4] - 2026-12-29

### Changed

- Version moves with the workspace. No Studio behavior changed.

## [0.18.3] - 2026-12-29

### Changed

- Version moves with the workspace. No Studio behavior changed.

## [0.18.2] - 2026-12-28

### Changed

- `hotfix-harness` is pinned to this release, so an update moves Studio with the other packages.

## [0.18.1] - 2026-12-28

### Changed

- **Default harness**: `neo-04b`. Eval sessions get the NEO-03A prompt, tool names, tool order, and clone rule back; interactive sessions keep every NEO-04A capability. `neo-04b` stays a working folder.
- **Reasoning log**: secrets are redacted before the model's thinking is written to the session log.

## [0.18.0] - 2026-12-27

### Changed

- Version moves with `hotfix-harness` and `hotfix-coder`. No Studio behavior changed.

## [0.17.0] - 2026-12-26

### Changed

- Version moves with `hotfix-harness` and `hotfix-coder`. No Studio behavior changed.

## [0.16.5] - 2026-12-26

### Changed

- Version moves with `hotfix-harness` and `hotfix-coder`. No Studio behavior changed.

## [0.16.4] - 2026-12-26

### Changed

- Version moves with `hotfix-harness` and `hotfix-coder`. No Studio behavior changed.

## [0.16.3] - 2026-12-25

### Changed

- Version moves with `hotfix-harness` and `hotfix-coder`. No Studio behavior changed.

## [0.16.2] - 2026-12-24

### Changed

- The local server endpoint is named `mlx` and defaults to port 8080.

## [0.16.1] - 2026-12-22

### Changed

- Synchronized release `0.16.1` aligned with `hotfix-harness` (`0.16.1`) and `hotfix-coder` (`0.16.1`). No Studio behavior changes.

## [0.16.0] - 2026-12-20

### Changed

- Synchronized release `0.16.0` aligned with `hotfix-harness` (`0.16.0`) and `hotfix-coder` (`0.16.0`). No Studio behavior changes.

## [0.15.1] - 2026-12-17

### Changed

- Synchronized release `0.15.1` aligned with `hotfix-harness` (`0.15.1`) and `hotfix-coder` (`0.15.1`). No Studio behavior changes.

## [0.15.0] - 2026-12-17

### Changed

- Synchronized release `0.15.0` aligned with `hotfix-harness` (`0.15.0`) and `hotfix-coder` (`0.15.0`). No Studio behavior changes.

## [0.14.7] - 2026-12-16

### Changed

- Synchronized release `0.14.7` aligned with `hotfix-harness` (`0.14.7`) and `hotfix-coder` (`0.14.7`). No Studio behavior changes.

## [0.14.6] - 2026-12-15

### Changed

- Synchronized release `0.14.6` aligned with `hotfix-harness` (`0.14.6`) and `hotfix-coder` (`0.14.6`).

## [0.14.5] - 2026-12-15

### Changed

- Synchronized release `0.14.5` aligned with `hotfix-harness` (`0.14.5`) and `hotfix-coder` (`0.14.5`).

## [0.14.4] - 2026-12-15

### Changed

- Synchronized release `0.14.4` aligned with `hotfix-harness` (`0.14.4`) and `hotfix-coder` (`0.14.4`).

## [0.14.3] - 2026-12-15

### Changed

- Synchronized release `0.14.3` aligned with `hotfix-harness` (`0.14.3`) and `hotfix-coder` (`0.14.3`).

## [0.14.2] - 2026-12-11

### Added

- Synchronized release `0.14.0` aligned with `hotfix-harness` (`0.14.0`) and `hotfix-coder` (`0.14.0`).
- Connect Model (OpenRouter verify, OAuth start, and local server probe), a tabbed Settings drawer (environment, model, write-only secrets, and the twelve harness themes), session switching, and a searchable event log.
- Chat turns render Markdown, thoughts, grouped tool traces, artifacts, pinned tool errors, a live presence line, recovery actions, and question cards including "Not now".
- CodeMirror 6 editor with file and symbol jump, project search, Cmd+K inline rewrite, and Cmd+L pins. The diff tab reviews hunks in causal work-graph order with verifier headers, and the checkpoint timeline can restore any recorded tree capture.
- `hotfix-studio --doctor` reports Python, loopback bind, `@studio/`, the local model server, and whether credentials are present. It never prints secret values.

## [0.13.0] - 2026-12-10

### Added

- Synchronized release `0.13.0` aligned with `hotfix-harness` (`0.13.0`) and `hotfix-coder` (`0.13.0`).

## [0.5.0a0] - 2026-12-08

### Added

- Initial unified zero-Electron browser IDE package (`hotfix-studio` executable and `hotfix studio` CLI plugin) synthesizing `Harness IDE` and `Pi Studio` on top of `hotfix_harness`.
- Added loopback REST + SSE server (`127.0.0.1` binding with `X-Hotfix-Token` CSRF protection and `os.path.commonpath` workspace jail), standalone `LoopbackTelemetryGateway` with token/dollar budget cutoffs, `SessionHub` supporting native `Hotfix` JSONL RPC, `Pi`, `qwen-code` ACP, and external CLI task harnesses, isolated scratch worktree `Arena` (`Adopt` / `Discard`), pre-turn git checkpoints, local compute `Control Room` health probes, and the 4-panel Slate & Warm Paper ES module web UI.

## [0.0.1a0] - 2026-12-08

### Added

- Initial pre-release PyPI namespace reservation build for `hotfix-studio`.
