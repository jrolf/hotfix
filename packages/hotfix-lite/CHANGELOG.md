# Changelog

## [0.18.6] - 2026-12-31

- Version moves with the workspace. No `hotfix-lite` behavior changed.

## [0.18.5] - 2026-12-30

- Version moves with the workspace. No `hotfix-lite` behavior changed.

## [0.18.4] - 2026-12-29

- Version moves with the workspace. No `hotfix-lite` behavior changed.

## [0.18.3] - 2026-12-29

- Version moves with the workspace. No `hotfix-lite` behavior changed.

## [0.18.2] - 2026-12-28

- Version moves with the workspace. `hotfix-harness` is pinned to this release, and the release gate builds this package with the other three.

## 0.18.0

- Version moves with the workspace and requires `hotfix-harness>=0.18.0`.

## 0.17.0

- Version moves with the workspace and requires `hotfix-harness>=0.17.0`.

## 0.16.5

- Version moves with the workspace and requires `hotfix-harness>=0.16.5`.

## 0.16.4

- Version moves with the workspace and requires `hotfix-harness>=0.16.4`.

## 0.16.3

- Version moves with the workspace and requires `hotfix-harness>=0.16.3`.

## 0.16.2

- First lean package. `hotfix_lite.handler` runs one harness turn with state under a writable home directory.

## [0.18.1] - 2026-12-28

### Changed

- **Default harness**: `neo-04b`. Eval sessions get the NEO-03A prompt, tool names, tool order, and clone rule back; interactive sessions keep every NEO-04A capability. `neo-04b` stays a working folder.
- **Reasoning log**: secrets are redacted before the model's thinking is written to the session log.
