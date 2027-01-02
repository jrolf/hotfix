# Hotfix (`jrolf/hotfix`)

Hotfix is a unified three-package Python monorepo for local-first, context-engineered coding agents built in pure Python on [ThoughtFlow](https://github.com/jrolf/thoughtflow). **`hotfix-harness`** is the headless orchestration kernel (Thin Strategist, six clean-room specialists, 4-Zone Context MMU, Stage Clock, Draft Gate, `.hotfix/` five-primitive extensibility, `SessionEngine`, and Studio Protocol v2 JSONL RPC). **`hotfix-coder`** is the flagship terminal cockpit (`hotfix` and `hfx` CLIs, full-screen Slate & Warm Paper Textual interface, 3-pane `--tui` workbench, and Rich `--repl`). **`hotfix-studio`** is the zero-Electron browser IDE and multi-harness scratch worktree Arena (`hotfix-studio` and `hotfix studio`).

## Installation

```bash
curl -fsSL https://hotfixcoder.com/install.sh | sh
irm https://hotfixcoder.com/install.ps1 | iex
brew install jrolf/tap/hotfix
uv tool install --python 3.12 hotfix-coder
```

Each of those gives Hotfix its own Python 3.12 environment holding exactly the library versions that release was tested with. `hotfix update` upgrades that environment.

The install and uninstall scripts live in [`installers/`](installers/README.md). The website and brand at `https://hotfixcoder.com` are maintained separately.

### Inside your own environment

```bash
pip install hotfix-coder              # terminal TUI, Rich REPL, and hotfix / hfx CLI
pip install "hotfix-coder[studio]"    # terminal client + browser IDE (hotfix studio)
pip install hotfix-studio             # browser IDE + multi-harness Arena standalone
pip install hotfix-harness            # pure-Python embeddable kernel (thoughtflow + numpy only)
```

Hotfix pins exact versions, so `pip` reports a conflict when another package needs a different one. `hotfix doctor` shows whether the libraries match the tested set.

Developers working in this repository use [uv](https://github.com/astral-sh/uv) against the workspace root [`pyproject.toml`](pyproject.toml), which wires `hotfix-harness`, `hotfix-coder`, and `hotfix-studio` together as synchronized editable workspace members.

## Quick start

```bash
hotfix                          # full-screen Slate & Warm Paper interface on a TTY
hotfix studio                   # launch the zero-Electron browser IDE on 127.0.0.1:8765
hotfix --tui                    # 3-pane terminal workbench (chat + DAG + 4-Zone MMU)
hotfix --repl                   # scrolling Rich REPL
hotfix -p "explain this repo"   # one-shot headless turn
hotfix --mode rpc               # Studio Protocol v2 JSONL server
hotfix migrate-tfc              # migrate ~/.tfc secrets (mode 0600) and sessions to ~/.hotfix
```

State lives under `~/.hotfix` (`$HOTFIX_HOME`, with legacy `~/.tfc` and `$TFC_HOME` honored automatically). Per-repository overrides use `<cwd>/.hotfix/` first, falling back to legacy `<cwd>/.tfc/` when present.

## Architecture (at a glance)

The harness compiles every model call through **Zone 1** frozen role identity, **Zone 2** task contracts and scoped rules, **Zone 3** append-only warm trajectory (`>85%` prefix KV-cache reuse), and **Zone 4** lazy tail hints, backed by epoch checkpoints and ThoughtFlow `EMBED` + NumPy cosine retrieval. The **Stage Clock** reserves clean-room verifier budget; **per-call ceilings**, **Green Closure**, and the **Draft Gate** govern edits under the `eval` profile while interactive sessions (`agent`, `plan`, `auto`, `ask`) keep the Strategist conversational. Model catalogs ship OpenRouter pinned routes alongside OpenAI-compatible local presets (`mlx-local` `:8080`, `vllm` `:8000`, `sglang` `:30000`, `llamacpp` `:8080`, `ollama` `:11434`) pre-tuned for **Qwen 3.8** and **Qwen 4** (`qwen-chat-template`); strict single-port local serving policy (`STRICT_LOCAL_POLICY`) is opt-in via `settings.json`.

## Packages

| Package | PyPI | CLI Executables | Role |
|---------|------|-----------------|------|
| [`packages/hotfix-harness`](packages/hotfix-harness/README.md) | `hotfix-harness` | `hotfix-harness` | Pure-Python cognitive engine, `SessionEngine`, and JSONL RPC server (zero Textual/Rich deps) |
| [`packages/hotfix-coder`](packages/hotfix-coder/README.md) | `hotfix-coder` | `hotfix`, `hfx` | Full-screen Textual interface, 12 themes, 3-pane `--tui`, Rich `--repl`, and `hotfix studio` plugin host |
| [`packages/hotfix-studio`](packages/hotfix-studio/README.md) | `hotfix-studio` | `hotfix-studio`, `hotfix studio` | Localhost browser IDE, 4-Zone MMU inspector, scratch worktree Arena (`Adopt`/`Discard`), and Control Room |
| [`packages/hotfix-server`](packages/hotfix-server/README.md) | `hotfix-server` | (none; started with `hotfix server`) | Opt-in background server: Telegram chat, resource limits, and a local control API |

## Evaluation

Constant-model multi-language benchmark runs (`SAGE-20-V1`, `SAGE-50-V1`, and `SAGE-100-V1`) live in the companion [`jrolf/sage-bench`](https://github.com/jrolf/sage-bench) repository, driving `hotfix-harness` in headless `eval` mode through `TelemetryProxy`. `SAGE-50-V1` is the gold-standard certification suite. `SAGE-20-V1` is the 20-task fast learning screen.

## Documentation and Releases

- [`docs/HARNESS_VERSIONING.md`](docs/HARNESS_VERSIONING.md) - Governing rule for harness generations: every preserved generation is a folder that can be summoned, tested, and switched from Hotfix Coder. Git branches are not generation homes.
- [`docs/TESTING.md`](docs/TESTING.md) - Governing rule for Hotfix unit tests: the official `unittest discover` battery must finish in under 5 minutes, default-gate tests are `unittest.TestCase` methods, and Textual pilots, scripted RPC conversations, and performance benchmarks stay out of that battery.
- [`docs/DEPENDENCIES.md`](docs/DEPENDENCIES.md) - Governing rule for library versions: every requirement is an exact pin, and a new install, an update, a playtest, and the release gate all check that set.
- [`docs/MODEL_CERTIFICATION.md`](docs/MODEL_CERTIFICATION.md) - A provider is connected only after a model answers and its thinking levels are certified by live calls.
- [`docs/README.md`](docs/README.md), [`docs/ARCHITECTURE.md`](docs/ARCHITECTURE.md), [`docs/HARNESS_VERSIONING.md`](docs/HARNESS_VERSIONING.md), [`docs/TESTING.md`](docs/TESTING.md), [`docs/DEPENDENCIES.md`](docs/DEPENDENCIES.md), [`docs/MODES.md`](docs/MODES.md), [`docs/LOCAL_MODELS_AND_QWEN.md`](docs/LOCAL_MODELS_AND_QWEN.md), [`docs/MODEL_CERTIFICATION.md`](docs/MODEL_CERTIFICATION.md), and [`docs/NEO_FAMILY.md`](docs/NEO_FAMILY.md) - Current architecture, generation rules, unit-test doctrine, library pins, modes, local models, model certification, and the NEO family.
- Historical plans and certification readouts are kept outside this repository.
- [`CHANGELOG.md`](CHANGELOG.md) and [`scripts/README.md`](scripts/README.md) - Release history and pure-Python PyPI verification / publishing automation.

## Branches

- `main` is production. Every PyPI release is cut from `main`.
- `develop` is staging. Work for the next release lands on `develop` first, is tested there, and reaches `main` in one merge when the release is ready.
- Harness generations are not branches. A fresh install runs `neo-04b`. The picker also offers the frozen folders `neo-01c`, `neo-01f`, `neo-03a`, `neo-03c`, `neo-03d`, and `neo-04a`. Pin or launch one from Hotfix Coder, or `hotfix generation forge neo-01c`, then `hotfix generation test neo-01c`, then `hotfix --harness neo-01c`. See [`docs/HARNESS_VERSIONING.md`](docs/HARNESS_VERSIONING.md).

## License

MIT - see [LICENSE](LICENSE).
