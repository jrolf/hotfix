# Hotfix (`jrolf/hotfix`)

Hotfix is a three-package Python monorepo for local-first, context-engineered coding agents. **`hotfix-harness`** is the pure-Python orchestration kernel on [ThoughtFlow](https://github.com/jrolf/thoughtflow): a Thin Strategist, six clean-room specialists, the 4-Zone Context MMU, Stage Clock, Draft Gate, and five-primitive extensibility under `.hotfix/`. **`hotfix-coder`** is the terminal product most people install: full-screen Textual UI, scrolling Rich REPL, JSONL RPC, and the `hotfix` / `hfx` CLI. **`hotfix-studio`** (coming next in this workspace) will add a desktop IDE client on the same RPC protocol.

## Installation

```bash
pip install hotfix-coder
pip install "hotfix-coder[studio]"   # optional IDE client when published
pip install hotfix-harness            # headless/embed library only
```

Developers using this repository typically use [uv](https://github.com/astral-sh/uv) against the workspace root `pyproject.toml`, which wires `hotfix-harness` and `hotfix-coder` as editable members (with room for `packages/hotfix-studio`).

## Quick start

```bash
hotfix                          # full-screen interface on a TTY (interactive profile)
hotfix --repl                   # scrolling Rich REPL
hotfix -p "explain this repo"   # one-shot headless turn
hotfix --mode rpc               # Studio Protocol v2 JSONL server
hotfix-harness --self-check --bare
```

State lives under `~/.hotfix` (with legacy `~/.tfc` and `$TFC_HOME` still honored). Per-repo overrides use `<cwd>/.hotfix/` first, then legacy `<cwd>/.tfc/` when present.

## Architecture (at a glance)

The harness compiles each model call through **Zone 1** frozen identity, **Zone 2** contracts and rules, **Zone 3** append-only trajectory, and **Zone 4** lazy tail hints, with epoch checkpoints and vector retrieval when enabled. The **Stage Clock** reserves verifier time; **per-call ceilings** and **green closure** govern edits under the `eval` profile while interactive sessions keep the Strategist conversational. Telemetry emits `hotfix_*` events (RPC and TUIs also accept legacy `tfc_*` types). Model catalogs ship OpenRouter presets plus local OpenAI-compatible backends (MLX on port 8741, vLLM, SGLang, llama.cpp, Ollama) with **Qwen 3.8 / Qwen 4** `qwen-chat-template` compatibility profiles; strict AI-SERVER-only policy is opt-in via config.

## Evaluation

Benchmark runners (for example **sage-bench**) target the harness `eval` profile with `eval_enforcement` enabled, the same topology described in the docs under `docs/ARCHITECTURE.md` and `docs/V4A_STAGE_CLOCK.md`.

## Packages

| Package | Role |
|---------|------|
| [`packages/hotfix-harness`](packages/hotfix-harness/README.md) | Embeddable kernel, RPC server, no Textual/Rich |
| [`packages/hotfix-coder`](packages/hotfix-coder/README.md) | `hotfix` CLI and TUIs |
| `packages/hotfix-studio` | Planned IDE client (workspace slot reserved) |

## Documentation

See [`docs/README.md`](docs/README.md) for architecture notes adapted from ThoughtFlow Coder v4, rebranded for Hotfix.

## License

MIT - see [LICENSE](LICENSE).