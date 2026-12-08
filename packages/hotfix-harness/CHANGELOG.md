# Changelog (`hotfix-harness`)

## [0.5.0a0] - 2026-12-08

### Added

- Initial standalone extraction of `hotfix_harness` from ThoughtFlow Coder V4c (`0.4.2a0`), depending strictly on `thoughtflow>=0.3.1` and `numpy>=1.26`.
- Added 4-Zone Context MMU (`append_only_zone3` warm KV spine, epoch checkpointing, and ThoughtFlow `EMBED` + NumPy cosine retrieval), Thin Strategist + 6 Clean-Room Specialists (`scout`, `researcher`, `architect`, `builder`, `debugger`, `verifier`), V4a Stage Clock, per-call wall ceilings, Green Closure, and V4c `eval_enforcement` Draft Gate and trial token clock.
- Added packaged `data/models.json` catalog with OpenRouter pinned profiles and OpenAI-compatible local server presets (`mlx-local` `:8741`, `vllm` `:8000`, `sglang` `:30000`, `llamacpp` `:8080`, `ollama` `:11434`) tuned for `Qwen 3.8` and `Qwen 4` (`qwen-chat-template`), plus configurable `disallowed_local_backends` and `allowed_local_ports` policy keys (`STRICT_AI_SERVER_POLICY`).
- Added conversational `SessionEngine` (`agent`, `plan`, `auto`, `ask` modes, durable sessions, and 12 shared theme palettes), Studio Protocol v2 JSONL `rpc/` server, and `hotfix migrate-tfc` mode-`0600` credential migration.

## [0.0.1a0] - 2026-12-08

### Added

- Initial pre-release PyPI namespace reservation build for `hotfix-harness`.
