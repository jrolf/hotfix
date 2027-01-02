# Changelog (`hotfix-harness`)

## [Unreleased]

### Added

- Pasted Hotfix server keys (`hfx_key_` plus 33 letters or digits) are masked before a model sees them.

## [0.18.6] - 2026-12-31

### Added

- NEO-06 caches the working folder in the background, breadth-first, and stops at 10,000 bodies or 240 MB.

### Fixed

- NEO-06 no longer snapshots the workspace on the turn path. A second attempt copies only when it starts.

## [0.18.5] - 2026-12-30

### Added

- The registry lists `neo-05`, `neo-05a`, `neo-05b`, `neo-05c`, `neo-06`, `neo-06a`, `neo-06b`, and `neo-06c`. `neo-06b` is the default. `neo-04b` stays selectable. None of the new ids is frozen.
- Featherless and Venice are packaged cloud providers.
- OpenRouter setup sends one tiny test call after the key is accepted.
- The OpenRouter catalog lists DeepSeek V4.1 Flash 1214 first among recommended models.
- Image-output models and batch or tee ids stay out of chat model lists.
- A routine schedule may use in_minutes. A chain may use delay_minutes.
- Interactive neo-04b reads certified thinking per model and prefers high.

### Changed

- The thinking ladder is high, then medium, then low.
- A next-step object may carry an app action so a click can open Settings or another control.

## [0.18.4] - 2026-12-29

### Changed

- Live language now uses slice, auto-clone, stage, and agent headcount.

## [0.18.3] - 2026-12-29

### Changed

- A plan card offers Approve and build, Change the plan, and Cancel.
- Interactive search without a key tells the agent to fetch a public page first, and does not stop for a Brave key.

### Fixed

- A stopped or interrupted interactive turn stores the reply the person saw, plus one marker line.
- A chat title skips the hidden environment notice and uses the person's first line.

## [0.18.2] - 2026-12-28

### Fixed

- Searching a connected MCP service works on the default harness, `neo-04b`. The frozen `neo-04a` folder still has that crash.

### Changed

- ThoughtFlow is pinned to 0.3.3, and NumPy is pinned to 2.5.5.
- The release gate builds its own Python 3.12 environment and checks those pins.

## [0.18.1] - 2026-12-28

### Changed

- **Default harness**: `neo-04b`. Eval sessions get the NEO-03A prompt, tool names, tool order, and clone rule back; interactive sessions keep every NEO-04A capability. `neo-04b` stays a working folder.
- **Reasoning log**: secrets are redacted before the model's thinking is written to the session log.

## [Unreleased]

### Added

- **`neo-04b`** (working folder): NEO-04A with the eval request frame and clone rule of NEO-03A. Interactive mode is unchanged. Four switches (`look_before_delegate`, `read_before_overwrite`, `ledger_shell_reads`, `close_sweep`) ship off.
- **Eval frame check**: a generation may name `eval_frame_parent` in `GENERATION.json`; `scripts/check_manifest.py` then refuses it when its eval prompt, tools, or clone rule drift from that parent.

## [0.18.0] - 2026-12-27

### Changed

- **Speech blacklist**: switched off by `speech.ACTIVE`; the related repo checks are skipped.
- **`neo-04a`**: implements the capabilities manifest through a new `extras/` package and a small seam in the kernel. Tools are renamed and `delegate` is listed first.
- **Generations**: a generation may name the client features it needs, and forked versions can be launched.

## [0.17.0] - 2026-12-26

### Added

- **Routines engine (`routines/`)**: store, schedules, the single entry point for runs, the per-minute check, and the entry for launchd, systemd, crontab, and Task Scheduler.
- **`neo-04a` (`generations/`)**: `neo-03a` plus the skill loader, and the new default. It is a working folder, re-stamped with `scripts/restamp_generation.py`. Every later generation must ship the loader.

### Removed

- **`ChronService` and `hotfix-harness chron`**: replaced by `hotfix routines`. Nothing ever ran those jobs on a schedule.

## [0.16.5] - 2026-12-26

### Changed

- **Registry (`data/generations.json`)**: ships five NEO generations with `neo-03a` as the default.
- **Host identity (`__init__.py`)**: the installed package declares `HOTFIX-HOST` / `hotfix-host`. It is not a generation.
- **Harness listings (`config.is_offered_harness`, `generations.effective_pin`)**: retired builds and pins are not listed. An unpacked generation folder lists this release's harnesses. Frozen folders are unchanged.

## [0.16.4] - 2026-12-26

### Changed

- Version moves with `hotfix-coder` and `hotfix-studio`. No harness behavior changed.

## [0.16.3] - 2026-12-25

### Fixed

- **Switching harness keeps the current model (`generations.py`, `llm_factory.py`)**: `complete_saved_providers` fills an older generation's catalog so Cerebras, Groq, and a local MLX server work there, and `prepare_generation_route` refuses a switch that cannot reach the current model before the harness starts.

### Added

- **`neo-03c` in the registry**: runs from its frozen folder.
- **Source checkout builds (`generations.py`)**: a registered generation builds from `generations/<id>/` when no release bundle is present.

## [0.16.2] - 2026-12-24

### Changed

- **Built-in local provider**: now `mlx` at `http://localhost:8080/v1` with `MLX_API_KEY` and `HOTFIX_LOCAL_KEY_HELPER`. The second-machine alias is removed, no personal serving policy ships, and old saved provider ids are not migrated.
- **Interactive scratch and file placement**: interactive sessions get `<HOTFIX_HOME>/scratch/<session_id>`, and loose files in the home folder or another unchosen place need the person's consent.
- **Identity**: Hotfix does not raise consciousness or feelings unless asked.

### Fixed

- **Keys**: chat text is never saved as a key, keys are checked before saving, and a rejected search key returns `SEARCH_KEY_REJECTED`.
- **Write permissions**: a full path inside the workspace is treated as that relative path.
- **Forge baseline git (`ext/version_forge.py`)**: `fork_harness_version` sets `gc.auto=0` and `maintenance.auto=false` on the baseline repo.

### Added

- **`hfx-v8e` and `hfx-v8f` in the registry**: both are experimental and run from their frozen folders.
- **Generation ids without an `hfx-` prefix (`generations.py`)**: `is_generation_id` accepts any registry row, so `neo-01a` can be pinned, launched, and switched to. `neo-01a` is registered as certified.
- **Ready-route discovery (`onboarding.py`)**: `discover_ready_routes` inventories cloud keys already on the machine and live local servers. It reports the secret name and where the key was found, never the value, and it does not query the Keychain.
- **OpenRouter key request (`onboarding.py`)**: `request_openrouter_oauth_key` runs the browser sign-in and returns the key in memory without saving it. `run_openrouter_oauth_flow` still saves the key after a successful sign-in.

## [0.16.1] - 2026-12-22

### Added

- **Model certification (`certification.py`)**: `connect_provider` certifies a model and its thinking levels, then saves the key, the provider, and the model. `certify_saved_model`, `certify_provider`, `remove_model`, `remove_provider`, `list_connections`, and `connections_command` cover reruns and removal. The wake prompt is unchanged.

### Changed

- **Thinking vocabulary and wire params**: `none` is a real level. `NA` means no level was certified. `thinking_wire_params` is the only writer of a level onto the wire. Interactive levels come only from the certification record. Native adapters send `minimal`, `xhigh`, and `max` unchanged. A home catalog entry that only adds `certification` keeps shipped `compat`.

## [0.16.0] - 2026-12-20

### Added

- **Cerebras and Groq catalog providers (`data/models.json`)**: OpenAI chat format, `CEREBRAS_API_KEY` and `GROQ_API_KEY`, `shortName` on every provider, and `thinkingLevels` on every model. Cerebras prices were read from `https://api.cerebras.ai/public/v1/models`. Call params for these routes send `reasoning_effort`, `reasoning_format: parsed`, and `max_completion_tokens`.
- **Model detection (`onboarding.py`)**: `filter_chat_models`, `register_detected_models`, `probe_model`, and a once-a-day refresh. A saved custom Cerebras or Groq host resolves as the first-class provider. A dropped model is marked `unavailable` and is not deleted.
- **Thinking per model (`llm_factory.py`)**: interactive sessions resolve thinking with `resolve_thinking` and remember the choice in `model_thinking`. Off is sent as an explicit disable. Unknown model ids have their levels detected. Eval request bodies are unchanged.
- **`usage_cost_known` (`llm_factory.py`)**: a call is known when a price table or a provider-reported cost existed. A stated price of 0 counts as known. Turn results carry `turn_cost_known` and `session_cost_known`.
- **Session names and 16-character ids (`conversation/store.py`)**: new sessions use the same stamp as trace events. A session can be named, and `--resume` accepts a name, an id, or a unique prefix.
- **Mode-switch answers by id (`conversation/engine.py`)**: question events carry `kind` and choice ids. A short typed yes approves a plan. Accepting an offer carries out the request that prompted it. Declining is remembered for the session. Executor returns to Coder when an approved plan finishes.
- **Client skill roots and key slots (`prompt/skills.py`, `sovereignty/credentials.py`)**: session config may pass `skill_dirs` and `credential_slots`. The harness never imports the coder.
- **Interactive key masking and host-bound service calls (`sovereignty/`, `tools/credentials.py`, `tools/service_request.py`)**: pasted API keys are detected, stored in the vault, and redacted before transcripts or prompts; interactive sessions expose `store_credential`, `verify_credential`, `request_credential`, and `service_request` bound to registered service hosts, with approved hosts preserved across session resume.
- **Three customization speeds (`prompt/skills_builtin/self-customize/`, `conversation/engine.py`)**: `/self` and `/customize` plus interactive-only skill filtering (`interactive_only: true`).

### Changed

- **`suggest_next_steps` accepts 2 to 5 steps**: one step is rejected. The tool text says usually 3, and 4 or 5 only when the choices are genuinely distinct. Eval sessions still never mount the tool.
- **The installed harness is V7C**: `HARNESS_ID` is `hfx-v7c`, and a new install runs this tree. The registry lists `hfx-v7a` through `hfx-v7h` and `hfx-v8a` through `hfx-v8d`. Pinning any id other than `hfx-v7c` runs that frozen folder. `scripts/release.py` packs every registered generation that is not the installed identity.
- **A model is connected only after it answers (`probe_model`)**: the wake check sends `This is a simple test to see if you are awake. Answer this question with only your numeric response: 5 + 7 =` and passes only when the model's text contains `12`. A reachable URL or a 2xx with no such text is not enough, and nothing is registered on failure.
- **A spilled observation names the tool call that produced it (`graph/artifacts.py`)**: `hotfix_artifact` now carries `agent_id`, `toolCallId`, and `toolName` when known, stamped per thread so parallel tools cannot take each other's event. Older traces without those fields still render.

## [0.15.1] - 2026-12-17

### Added

- **Frozen generation folders (`generations/`, `ext/version_forge.py`, `scripts/freeze_generation.py`)**: each scored generation keeps a full copy of its source and a `GENERATION.json` with the recorded `source_hash`. `read_generation_folder` verifies a folder and `forge_from_generation_folder` builds a side-by-side build from it, so old generations run without a rollback. `tests/test_frozen_generations.py` holds every committed folder to its hash and to the no-private-paths rule.

### Fixed

- **The next model call uses the provider the person selected**: `set_model` writes `session.config`, and the runtime builder now reads that same dict (including after a workspace switch and with the session home). A role pin for a provider that is not set up is dropped, so a stale OpenRouter pin cannot fire after connecting only Anthropic or only Ollama. The shipped OpenRouter default is DeepSeek V4.1 Flash (`deepseek/deepseek-v4.1-flash-1017`). The built-in team no longer copies a provider or model onto the session.
- **`hotfix generation test` passes in a forged folder**: `ResolveLaunchBuildTests` used the forged folder as the installed package, and the Markdown scan walked the whole Hotfix home. Both now behave the same in a checkout and in a forged build.

## [0.15.0] - 2026-12-17

### Added

- **`hotfix_harness/generations.py` and `data/generations.json`**: the generation registry (V7A default, V7B and V7C experimental) and everything that decides which generation runs. `save_harness_pin` is the only writer of `default_harness`; `current_pin`, `list_generations`, `format_harness_listing`, `ensure_generation_folder` (unpack this release's bundle on first use or after an upgrade, keep a folder forged from git), `materialize_generation`, `home_launcher`, and `resolve_launch_build` (moved here from the forge).
- **Side-by-side harness generations (`ext/version_forge.py`)**: `forge_generation(generation_id, ref)` builds a generation's whole `packages/` tree at a git ref into `~/.hotfix/versions/hotfix-<gen>` and refuses a tree whose `HARNESS_ID` does not match. `fork_harness_version(checkout_root=..., manifest_extra=...)` takes harness, coder, studio, and tests from one tree. Every folder gets a `bin/hotfix-home` launcher that returns to the installed Hotfix, and `list_forged_versions` rows report `parent_version` and `release`.
- **`hotfix generation [list | use | forge | test]`** (`session_factory.py`). `MANAGEMENT_SUBCOMMANDS` is one tuple shared by `hotfix` and `hotfix-harness`.

### Changed

- **Generation ids are absolute (`config.normalize_harness_id`)**: `hfx-v7b` means V7B in every tree, and `latest`, `hotfix`, `default`, `hfx`, and an empty value all mean the default generation (`hfx-v7a`). A registered generation's folder id (`hotfix-v7b`) names that generation. This is what lets a session inside V7B switch back to V7A.
- **`SessionEngine.switch_harness` pins first, then switches**: from the installed Hotfix it execs the generation's folder; from inside a folder it execs that folder's `bin/hotfix-home`, so the installed Hotfix launches the new pin. `list_tfc_harnesses` lists generations first, then local forged builds, then legacy builds, and `/harness` prints the shared table with the pin and the running harness marked.
- **The identity block lists only builds on disk**: a generation the release ships but has not unpacked is not reported as "on disk".

### Fixed

- **`find_trace` refuses an ambiguous prefix**: exact match first, then case-insensitive, then a unique case-sensitive prefix, then a unique case-insensitive prefix. More than one hit on a rung returns `ambiguous` with every candidate instead of the first event.

## [0.14.7] - 2026-12-16

### Added

- **Speech blacklist (`speech.py`)**: interactive Hop 0 text, steer replies, question cards, next-step chips, and saved plans are scanned before they are shown or stored. A banned spelling inside a longer token is still a hit. Fenced and inline code are copied through. Eval, thinking, and specialist lanes are not scanned.
- **Native provider adapters (`native_chat.py`)**: `AnthropicChatLLM` (Messages API), `GeminiChatLLM` (`generateContent`), and `OpenAIResponsesLLM` (Responses API) implement ThoughtFlow's `chat()` contract, including streaming, tool calls, Stop, retryable errors, and usage pricing. Each keeps the provider's signed reasoning (thinking blocks, thought signatures, encrypted reasoning items) per tool-call id and replays it inside a tool loop. Claude 5.x uses adaptive thinking with a readable summary and falls back to budget thinking on a 400; Gemini uses `thinkingLevel` (3+) or `thinkingBudget` (2.x); OpenAI uses `reasoning.effort` with `store: false`.
- **Direct cloud providers in the catalog**: `anthropic`, `google`, `openai`, and `deepseek`, with credential slots (`ANTHROPIC_API_KEY`, `GEMINI_API_KEY` with a `GOOGLE_API_KEY` alias, `OPENAI_API_KEY`, `DEEPSEEK_API_KEY`). `build_llm` dispatches on the provider's `api` field.
- **`SessionEngine.current_model()`**: one plain dict (provider, model, display name, provider name, base URL, `is_local`) that every client renders; `model_changed` events now carry it under `current`.
- **`save_model_connection`, `custom_provider_id`, `custom_secret_slot`**: idempotent, policy-checked writes of a model to `~/.hotfix/models.json`, and stable ids and key slots for custom endpoints (`api.z.ai` becomes `z-ai` / `Z_AI_API_KEY`).
- **Live model lists in `verify_provider_connection`**: every cloud provider (and OpenRouter) returns the models the key can use, with plain-language messages for bad keys.

### Changed

- **Certified V7A behavior restored**: V7B S1 (`completion_critic` ceiling and turns, failing probes routed to repair), S2 (`role_max_output_tokens` for `builder` and `debugger` at 32768, clamped to the model's `maxTokens`), and S5 (`_mask_own_paths` before the host-scan guard, per-trial `MPLCONFIGDIR`) are reverted. `role_max_output_tokens` is back to `builder` 10240, `debugger` 10240, `verifier` 4096. `tests/test_v7a_pinned_defaults.py` pins the identity, these ceilings, and the draft gate and recon redirect defaults. V7B lives on branch `v7b`.
- **Catalog layers merge per model**: a user or project `models.json` adds or overrides individual models instead of replacing a provider's whole list. `list_catalog_models` returns rich, policy-filtered rows (name, cost, context window, base URL, `is_local`, `api`).
- **`parse_model_target` precedence**: a known provider prefix wins, then an exact id on the current provider, then a bare id stays on a local server, then a single catalog owner, then a vendor slug from a local server goes to OpenRouter. `qwen4` no longer jumps to vLLM and `default` no longer leaves the cloud.
- **`set_model` checks the resolved base URL**, so `allowed_local_ports` applies to a switch exactly as it does to the listing.
- **Local probe reads `/health` after a 401**, so setup can say "needs an API key" or "running, no model loaded".
- **`MMUAgent` requests ThoughtFlow's native tool-call protocol** for adapters that declare `speaks_native_chat`; the `auto` protocol only trusts the OpenAI-dialect services.
- **OpenRouter and OpenAI-compatible clients receive wire defaults as keyword arguments** (`build_llm`). Before this, `default_params=params` nested them under a literal `default_params` body field: OpenAI rejected it, and OpenRouter silently ignored it, so on the OpenRouter route the output-token cap, sampling settings, and thinking effort never reached the model. They now apply on every route.
- **OpenRouter provider pins are enforced**: a catalog model's `compat.openRouterRouting` (for example `{"only": ["primeintellect/fp8"], "allow_fallbacks": false}`) is sent as OpenRouter's `provider` field, so the request is served by the provider and quantization the catalog names. Before this, interactive Hotfix sessions never sent the pin and OpenRouter picked any provider. `list_catalog_models` rows carry the pin as `pinned_providers`.
- **Two stale pins re-pointed**: OpenRouter no longer serves `nvidia/nemotron-3-ultra-550b-a55b` on `coreweave/bf16` or `google/gemma-4-31b-it` on `venice/fp4`. They are now pinned to `deepinfra/fp4` and `coreweave/fp4`, with names and prices updated to match. The other twelve pins were checked live.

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

- **Live steering and true next-step chips**: interactive strategist sessions poll the steering queue while specialists or tools run and stream a side reply on the `steer` channel (`hotfix_steer_reply`), optionally recalling running specialists so the strategist can replan. `SessionEngine.declare_client_capabilities` gates `suggest_next_steps` so only chip-capable clients receive it, calling it alongside a reply ends the turn without a filler call, and `note_next_steps_shown` logs `hotfix_next_steps_shown`. `eval` profile and `HFX-V7A` generation are unchanged.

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
- Added packaged `data/models.json` catalog with OpenRouter pinned profiles and OpenAI-compatible local server presets (`mlx-local` `:8080`, `vllm` `:8000`, `sglang` `:30000`, `llamacpp` `:8080`, `ollama` `:11434`) tuned for `Qwen 3.8` and `Qwen 4` (`qwen-chat-template`), plus configurable `disallowed_local_backends` and `allowed_local_ports` policy keys (`STRICT_LOCAL_POLICY`).
- Added conversational `SessionEngine` (`agent`, `plan`, `auto`, `ask` modes, durable sessions, and 12 shared theme palettes), Studio Protocol v2 JSONL `rpc/` server, and `hotfix migrate-tfc` mode-`0600` credential migration.

## [0.0.1a0] - 2026-12-08

### Added

- Initial pre-release PyPI namespace reservation build for `hotfix-harness`.
