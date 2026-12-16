# Changelog (`hotfix-harness`)

## [0.14.6] - 2026-12-15

### Changed

- Synchronized release `0.14.6` aligned with `hotfix-coder` (`0.14.6`) and `hotfix-studio` (`0.14.6`). No harness behavior changes.

## [0.14.5] - 2026-12-15

### Changed

- Synchronized release `0.14.5` aligned with `hotfix-coder` (`0.14.5`) and `hotfix-studio` (`0.14.5`). No harness behavior changes.

## [0.14.4] - 2026-12-15

### Added

- **Reply language directive (`SessionEngine.set_language`, `render_language_line`)**: interactive sessions now support `en`, `es-419`, `pt-BR`, `fr`, `de`, `ja`, and `zh-Hans` via `SessionEngine.set_language(code)` (preserved across `set_workspace`), injecting a compact `Language:` line into Zone 4 `render_mode_notice` after the personality line and before `REPLY_REMINDER` while keeping `None`, `"en"`, unknown codes, Zone 1/Zone 2, and `eval` prompts byte-identical.

## [0.14.3] - 2026-12-15

### Changed

- **Live steering and honest next-step chips**: interactive strategist sessions poll the steering queue while specialists or tools run and stream a side reply on the `steer` channel (`hotfix_steer_reply`), optionally recalling running specialists so the strategist can replan. `SessionEngine.declare_client_capabilities` gates `suggest_next_steps` so only chip-capable clients receive it, calling it alongside a reply ends the turn without a filler call, and `note_next_steps_shown` logs `hotfix_next_steps_shown`. `eval` profile and `HFX-V7A` generation are unchanged.

## [0.14.2] - 2026-12-11

### Added

- Shared model handshake helpers (`verify_provider_connection`, local probes, OpenRouter PKCE, and `classify_turn_failure`) now live in `hotfix_harness.onboarding` so Studio and Coder use one implementation.
- `@studio/` is a read-only package alias next to `@self/` and `@coder/`. The version forge copies `hotfix_studio` into a fork and imports it on test. `theme_catalog()` exposes the twelve conversation palettes for the browser.

## [0.14.0] - 2026-12-11

### Added

- Synchronized release `0.14.0` aligned with `hotfix-coder` (`0.14.0`) and `hotfix-studio` (`0.14.0`).

## [0.13.0] - 2026-12-10

### Added

- Rebased onto `HFX-V7A` with Depth-0 read-only tools, working MCP transport, Brave + Jina web stack, and `set_workspace` live session switching.
- Added 16-character ThoughtFlow `EventStamp` logging to `<session_id>.events.jsonl`, `export_metadata_bundle()`, `find_trace()`, and the Depth-0 `lookup_trace` self-inspection tool.
- Added interactive-only upfront acknowledgement guidance, effort calibration, soft wall-clock timebox notices, fast `<10s` `TurnCancelled` abort preserving partial memory, and live mid-turn user steering (`eval` profile unchanged).

## [0.5.0a0] - 2026-12-08

### Added

- Initial standalone extraction of `hotfix_harness` from ThoughtFlow Coder V4c (`0.4.2a0`), depending strictly on `thoughtflow>=0.3.1` and `numpy>=1.26`.
- Added 4-Zone Context MMU (`append_only_zone3` warm KV spine, epoch checkpointing, and ThoughtFlow `EMBED` + NumPy cosine retrieval), Thin Strategist + 6 Clean-Room Specialists (`scout`, `researcher`, `architect`, `builder`, `debugger`, `verifier`), V4a Stage Clock, per-call wall ceilings, Green Closure, and V4c `eval_enforcement` Draft Gate and trial token clock.
- Added packaged `data/models.json` catalog with OpenRouter pinned profiles and OpenAI-compatible local server presets (`mlx-local` `:8741`, `vllm` `:8000`, `sglang` `:30000`, `llamacpp` `:8080`, `ollama` `:11434`) tuned for `Qwen 3.8` and `Qwen 4` (`qwen-chat-template`), plus configurable `disallowed_local_backends` and `allowed_local_ports` policy keys (`STRICT_AI_SERVER_POLICY`).
- Added conversational `SessionEngine` (`agent`, `plan`, `auto`, `ask` modes, durable sessions, and 12 shared theme palettes), Studio Protocol v2 JSONL `rpc/` server, and `hotfix migrate-tfc` mode-`0600` credential migration.

## [0.0.1a0] - 2026-12-08

### Added

- Initial pre-release PyPI namespace reservation build for `hotfix-harness`.
