# hotfix-coder

Terminal coding agent and full-screen TUI powered by `hotfix-harness`.

```bash
pip install hotfix-coder
hotfix          # launches the full-screen TUI (opens guided Step-0 model setup when unconfigured)
hotfix setup    # interactive wizard for OpenRouter API keys or a local model server
hfx --repl      # scrolling terminal REPL (/setup re-opens model & credential onboarding anytime)
hotfix studio   # requires pip install "hotfix-coder[studio]" when hotfix-studio is published
```

## Model & API Credential Onboarding

On a fresh installation without API keys or a running local endpoint, `hotfix-coder` never exposes raw HTTP `401` JSON errors. Instead, it guides you through two first-class setup paths via `hotfix setup`, `/setup`, or `Ctrl+K`:

- **OpenRouter (Cloud API)**: Enter `OPENROUTER_API_KEY` through a masked input field, verify the key live against OpenRouter, choose a default model, and persist credentials to `~/.hotfix/secrets.json` (`0600`).
- **Local Model Server**: Passively detect live OpenAI-compatible local servers (MLX, vLLM, SGLang, llama.cpp, Ollama, or a custom `http://host:port/v1` endpoint) within user policy (`disallowed_local_backends` and `allowed_local_ports` in `~/.hotfix/settings.json`), verify `/v1/models`, and save custom local endpoints to `~/.hotfix/models.json`.

Modules: `cli`, `onboarding`, `interface`, `workbench`, `repl`, `rich_repl`, `state`, `themes` (Textual CSS variables `$hotfix-*` and legacy `$tfc-*`), `playtest`.

## Playtests

Playtests drive the real TUI and write a debrief, not a score. Each debrief answers how the session could have gone better, felt better, gone faster, and been more intuitive, what the best outcome would have looked like, and whether that points at the harness or the Coder interface. Raw records stay in the cache. Debriefs stay in the vault.

```bash
python -m hotfix_coder.playtest run playtests/scenarios/question_card.json
python -m hotfix_coder.playtest batch playtests/batches/span.json
python -m hotfix_coder.playtest generate 5 --minutes 10 --run
python -m hotfix_coder.playtest image
```

See [playtests/README.md](playtests/README.md).

The full-screen session keeps an unsent draft visible, a short "You said" strip, a presence line on the open turn, letter and proof cards, tool errors beside the reply, and background runs that collapse to one line and open again. `/self` names the engine and interface directories this process loaded. The plan for that session is [HOTFIX_CODER_IDE_PLAN.md](../../docs/HOTFIX_CODER_IDE_PLAN.md).

See the monorepo [README](../../README.md).
