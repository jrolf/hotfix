# hotfix-coder

Terminal coding agent and full-screen TUI powered by `hotfix-harness`.

```bash
curl -fsSL https://hotfixcoder.com/install.sh | sh
irm https://hotfixcoder.com/install.ps1 | iex
brew install jrolf/tap/hotfix
uv tool install --python 3.12 hotfix-coder
hotfix          # launches the full-screen TUI (opens guided Step-0 model setup when unconfigured)
hotfix setup    # interactive wizard: OpenRouter, Gemini, Claude, GPT, Cerebras, Groq, Featherless, Venice, DeepSeek, a custom API, or a local server
hotfix doctor   # check Python, the libraries, PATH, secrets.json permissions, and the model connection
hotfix hyperlog on   # record the next launches; hotfix hyperlog prints the zip to send
hotfix update   # upgrade hotfix-coder using the installer that owns this environment
hfx --repl      # scrolling terminal REPL (/setup re-opens model & credential onboarding anytime)
hotfix studio   # included by the isolated install; pip users need hotfix-coder[studio]
```

Each isolated install gives Hotfix its own Python 3.12 environment with the library versions that release was tested with. To install into an environment you already manage, use `pip install hotfix-coder`. Hotfix pins exact versions, so `pip` reports a conflict when another package needs a different one. `hotfix doctor` shows whether the libraries match the tested set.

## Model & API Credential Onboarding

On a fresh installation without API keys or a running local endpoint, `hotfix-coder` never exposes raw HTTP `401` JSON errors. Instead, it guides you through setup via `hotfix setup`, `/setup`, or `Ctrl+K`, and Neo V7 offers the same flow any time from Settings -> Model -> Add a model, or `+ Add Model` in the model picker. First launch in Neo V7 also walks a short tour and asks once before YOLO mode. Every path starts with one choice, Cloud API or Local, and never assumes a provider:

- **Cloud API**: OpenRouter (recommended, one key for hundreds of models), Google Gemini, Anthropic Claude, OpenAI GPT, Cerebras, Groq, Featherless, Venice, DeepSeek, or any OpenAI-compatible URL and key (Z.ai, a company gateway). Anthropic, Gemini, and OpenAI run on native adapters, so a direct key gets full tool use, thinking, and Stop. The key is entered in a masked field and checked live, and the models that key can use are listed (or type any id). Featherless and Venice save the key after a model list; picking a model is the proof.
- **Local Model Server**: Passively detect live OpenAI-compatible local servers (MLX, vLLM, SGLang, llama.cpp, Ollama, or a custom `http://host:port/v1` endpoint) within user policy (`disallowed_local_backends` and `allowed_local_ports` in `~/.hotfix/settings.json`), show each one's status (ready, needs an API key, running with no model loaded, not running), and list the models it serves.

Only a connection that checks out is saved: the model to `~/.hotfix/models.json` and the key to `~/.hotfix/secrets.json` (`0600`). Added mid-session, Hotfix asks "Switch to it now" or "Keep current", then reopens the model picker on the new row. The picker lists models for providers that are set up, and the model on the chip is the model the next turn calls. See [Models, Providers, and Local Servers](../../docs/LOCAL_MODELS_AND_QWEN.md) for routes, the picker, and how typed model ids resolve.

When a cloud key or a live local server is already on the machine, first-run Neo V7, `hotfix setup`, `hotfix doctor`, and the `hotfix -p` hint offer that connection first. The person confirms it with one click or one lettered choice. The key stays where it was found. On the OpenRouter key step, browser sign-in is a second way to connect, after pasting a key.

Modules: `cli`, `onboarding`, `interface`, `panels`, `workbench`, `repl`, `rich_repl`, `state`, `surface`, `themes` (Textual CSS variables `$hotfix-*` and legacy `$tfc-*`), `playtest`.

## The full-screen interface

`hotfix` opens Neo V7 (`neo_v7/app.py`; `hotfix neo-v7` opens the same interface). See [neo_v7/README.md](src/hotfix_coder/neo_v7/README.md) and [neo_v6/README.md](src/hotfix_coder/neo_v6/README.md) for the full design. Key parts a person interacts with:

- **Live turns and quiet Stop.** Clone lanes, tool rows, diffs, and streamed prose render in order inside a turn pipe. Send stays Send for the whole run; Stop lives as a muted `Stop` link inside the running turn's live row. Escape still stops a run.
- **Live steering.** A message sent while a turn runs becomes a steer card inside the turn, streams the strategist's side reply even while specialists are running, and can recall specialists so the strategist replans without ending the turn.
- **Next-step chips.** Neo V7 declares the `next_steps` capability on attach, so clickable chips appear below finished turns only when the interface can draw them. A chip that only opens something in the app runs that action at once and shows a bolt mark.
- **File and screenshot attachments.** Drop a text file or an image onto the window, or paste a path. A clipboard screenshot can arrive as an empty paste from the terminal's ordinary paste key. Ctrl+V stays a text paste. The chip stays in the composer until send, and the agent receives the file contents or a reading of the image.
- **Welcome, themes, and fork.** The Forge welcome screen prefers the stacked wordmark, shows `Move FAST and FIX things.`, lists the seven modes on one line or in a fixed 4 + 3 split, `Ctrl+T` cycles themes, and each turn footer can fork the conversation into a new terminal window. The default theme is Flame.
- **Header and Settings.** Seven icons: Shortcuts, Chat History, Save / Export Chat, Routines Dashboard, Keys, Inspect Diffs, and Settings. Settings opens on Model. Tabs are Model, Keys, Customize, Environment, Appearance.
- **Languages (`Ctrl+O`).** Neo V7 supports seven languages (`en`, `es-419`, `pt-BR`, `fr`, `de`, `ja`, `zh-Hans`) across the interface and the agent's replies. `Ctrl+O` cycles languages, `Settings` -> `Appearance` picks one directly, first-run onboarding greets and asks once, and `--language <code>` overrides it from the CLI.
- **First launch.** After language comes Choose Your Theme, then What Hotfix Can Do, Make Hotfix Yours, and the YOLO warning, then the connection steps. Choose a Model is the last setup step.

## Classic interface (`hotfix --classic`)

`hotfix --classic` opens the previous full-screen UI (`interface.py`):

- **Top bar.** Row one is the workspace on the left, the model and session cost on the right, and the action links `logs`, `settings`, and `copy chat`. Row two is the version line: hotfix coder, the harness generation and package version, ThoughtFlow, and Python. Both versions are always visible, at any terminal width.
- **Status strip.** Below the composer: a clickable mode chip in the active mode's color (opens a mode picker), a clickable thinking chip (cycles the level), and the live status. The mode and thinking labels live nowhere else, which is what cleared the top bar.
- **Settings** (`Ctrl+S`, `Cmd+S` where the terminal forwards it, or the `settings` link) is one tabbed modal: Environment (versions, session identity, paths, credential status, terminal key-mapping help, and a copyable summary), Model (hand off to the searchable picker or to guided connect), API Keys (masked edit and clear per slot, plus custom keys), Preferences (mode, thinking, theme, and harness version). The older shortcuts still jump straight in: `Ctrl+P` model, `Ctrl+K` credentials, `Ctrl+Y` theme, `Ctrl+O` version.
- **Event log** (`Ctrl+L`, `Cmd+L` where forwarded, or the `logs` link) lists the session's stamped events newest first, filters by event id, type, tool, or text, shows the selected record as JSON, and copies either that record or the whole metadata bundle.
- **A turn** draws reasoning in a collapsed thought group that opens on click, tool rows in collapsible groups, and the reply as Markdown. Once a reply is finished, each fenced code block becomes a card with its own copy control, and the footer carries elapsed time, per-turn and session cost, changed files, a local timestamp, the turn's 16-character event id, and a second copy control.
- **Copy** is everywhere it is useful: per message (header and footer), per code block, per event, the whole chat as Markdown, and the whole run as machine-readable metadata. Highlighting text auto-copies it and offers `Copy` and `Quote & Reply` in the selection bar.
- **Keys.** Enter send, Shift+Enter / Option+Enter / Ctrl+J newline, Shift+Tab next mode, Ctrl+G quote, Ctrl+V paste, Esc stop, Ctrl+Q quit. Terminal.app and iTerm2 intercept `Cmd+S` and `Cmd+L` before they reach the app, so the buttons are the reliable path there; the Settings Environment tab lists the exact remap for each.

## Switching harness

The badge beside the Hotfix Coder name shows the running harness generation. Click it, or type `/harness`, to continue the conversation in another generation without leaving the window. The choice is saved, so the next `hotfix` launch starts on it. See [Harness generations](../../docs/README.md#harness-generations).

## Neo interfaces

The Neo interfaces are the next-generation full-screen UI, built side by side so each version can be compared with the one before it. The engine-bound versions run a live `SessionEngine` and are listed in `ENGINE_BOUND_NEO` in `cli.py`:

```bash
hotfix neo-v7     # default full-screen UI (same as bare `hotfix`)
hotfix neo-v6     # sharper visuals, pipes, Undo, Stop, and clipboard
hotfix neo-v5     # first engine-bound Neo
```

Each accepts `--shots <dir>` for headless SVG captures. See [neo_v7/README.md](src/hotfix_coder/neo_v7/README.md) and [neo_v6/README.md](src/hotfix_coder/neo_v6/README.md).

## Playtests

Playtests drive the real TUI and write a debrief, not a score. Each debrief answers how the session could have gone better, felt better, gone faster, and been more intuitive, what the best outcome would have looked like, and whether that points at the harness or the Coder interface. Raw records stay in the cache. Debriefs stay in the vault.

```bash
python -m hotfix_coder.playtest check
python -m hotfix_coder.playtest tour
python -m hotfix_coder.playtest run playtests/scenarios/question_card.json
python -m hotfix_coder.playtest generate 5 --minutes 10 --run
python -m hotfix_coder.playtest image
```

See [playtests/README.md](playtests/README.md).

The full-screen session keeps an unsent draft visible, a short "You said" strip, a presence line on the open turn, letter and proof cards, tool errors beside the reply, and background runs that collapse to one line and open again. `/self` names the engine and interface directories this process loaded. The current interface notes are in [`neo_v7/README.md`](src/hotfix_coder/neo_v7/README.md).

See the monorepo [README](../../README.md). Unit tests live in [`tests/`](tests/README.md) and follow [`docs/TESTING.md`](../../docs/TESTING.md). Playtests are a separate layer; see [playtests/README.md](playtests/README.md).
