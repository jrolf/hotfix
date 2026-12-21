# Hotfix Studio: Master Product Vision, Form Factor, and Browser IDE Strategy

Status: Canonical Product & Experience North Star (2026-11-28) | Package: [`projects/hotfix-studio`](../README.md) | Engine Substrate: `ThoughtFlow >= 0.3.1` + `numpy`

---

## 1. Executive Thesis: The JupyterLab of Agentic Software Engineering

The first wave of AI coding tools split software engineers into an artificial binary: either you live inside a terminal scrollback loop (`Claude Code`, `Aider`, `Pi`, `OpenCode`) where running agents is fast to invoke but painful to inspect across ten mutated files, or you live inside a 900 MB Electron fork of VS Code (`Cursor`, `Windsurf`) or a cloud-tethered proprietary shell (`Google Antigravity`) where visual editing is rich, yet the cognitive machinery is a black box, multi-agent state collides on a single working tree, and idle Chromium processes consume 2 to 3 GB of unified memory that belongs to your local models.

**Hotfix Studio (`hotfix studio`) rejects that binary and establishes a third, structurally superior form factor: a local Python daemon that launches a zero-bloat, native-feeling Browser Engineering IDE - operating with the frictionless install-and-launch rhythm of JupyterLab, the code-and-diff tactile precision of modern Cursor, the asynchronous multi-agent orchestration of Google Antigravity, and a glass-box cognitive architecture built exclusively for serious engineers.**

```text
Product Form Factor   =  Jupyter-Style Local Python Daemon  +  Cursor-Grade Code & Diff Workbench  +  Antigravity Work-Graph Canvas  +  50k Context MMU X-Ray
Target User           =  Technical Software & AI Engineers Who Demand Both High-Autonomy Agent Leverage and Total Code / Prompt / Memory Sovereignty
```

When an engineer types `hotfix studio` inside a repository, two synchronized surfaces come alive immediately:

1. **The Browser IDE Window (Primary Engineering Workspace)**: Opens automatically on `http://127.0.0.1:<port>` (or in a chromeless macOS/Linux desktop `--app` window docked beside native apps). Here the engineer reads and edits code with full syntax and symbol intelligence, runs interactive shells, configures API keys and per-role model routing visually, steers the **Strategist (`Hop 0`)**, comments line-by-line on **Architect Contracts**, inspects **Causal Diffs** backed by **Fresh-Context Verifier** proofs, races local MLX models against frontier cloud models in isolated `git worktree` arenas, and x-rays every token inside the `50,000`-token Context MMU.
2. **The Launching Terminal Window (Quiet Daemon Flight Recorder)**: Just like `jupyter lab`, the terminal where `hotfix studio` was started stays open in the background as a clean, structured, one-line-per-event daemon console. The user never *has* to stare at command-line text or type CLI flags to configure or drive the system, yet glancing at that terminal shows crisp server telemetry: workspace index readiness, `AI-SERVER-01` MLX health, git tree hashes, specialist hop completions, keychain vault updates, and clean `Ctrl+C` hibernate-and-shutdown semantics.

Why does this specific union of **Supervisor-Specialist V2 Engine** + **Jupyter-Launched Browser IDE** beat both terminal harnesses and Electron IDEs?

- **Unified-Memory Symbiosis on Local Hardware**: On a 36 GB or 64 GB Apple Silicon machine running `AI-SERVER-01` ([`../../../AGENTS.md`](../../../AGENTS.md)), every gigabyte wasted on a bundled Electron/Node/Chromium runtime is a gigabyte stolen from MLX model weights and KV prefix caches. Reusing the OS browser over a stdlib-first Python server drops IDE overhead by an order of magnitude while unlocking richer, custom-built visual layouts than VS Code's 2015 extension API permits.
- **Native Tailscale & Remote-GPU Transparency**: Because the UI already communicates with the Python engine strictly over loopback HTTP, Server-Sent Events (SSE), and WebSockets, running `hotfix studio` on a headless 128 GB Mac Studio or Linux GPU rig and opening the IDE over Tailscale from a lightweight laptop delivers 100% full-fidelity editing, PTY terminals, and local model orchestration without SSH extension version mismatches.
- **Cognitive Partitioning Heals Human Scroll-Fatigue**: In [`bench_v2/REPORT.md`](../bench_v2/REPORT.md), TFC V2 achieved `33/33` (`100.0%`) task reliability because the tool-deprived Strategist (`Hop 0`) delegates noisy file searches, edits, and test runs to six clean-room Specialists (`scout`, `researcher`, `architect`, `builder`, `debugger`, `verifier`), each capped at `50,000` tokens and returning `<=1,200`-token verdicts. That exact separation rescues the *human engineer* too: your main workspace stays at the altitude of architectural contracts, verified diffs, and strategic decisions, while raw tactical traces remain one click below a glass floor.
- **Plain-File Sovereignty Underneath Visual Polish**: Every slider, secret binding, model route, rule toggle, and prompt edit in the browser UI reads and writes plain JSON, Markdown, or OS Keychain entries under `~/.hotfix/` and `.tfc/`. Visual convenience never creates vendor lock-in or hidden database state.

---

## 2. Lineage & Landscape: What We Keep, What We Fix, and How We Surpass Cursor & Antigravity

Designing a flagship engineering environment requires clear-eyed accounting of four predecessors: **TF Coder V1**, **Hotfix Studio's Engine Benchmarks**, **Modern Cursor**, and **Google Antigravity**.

### 2.1 Lessons Carried Forward from TF Coder V1 & Pi Studio

TF Coder V1 ([`../../tf-coder/MASTER-PLAN.md`](../../tf-coder/MASTER-PLAN.md)) and Pi Studio ([`../../../studio/README.md`](../../../studio/README.md)) proved five architectural gems that survive intact as non-negotiable foundations:

1. **Mechanical User Sovereignty**: The agent can be proactive, but it can never silently alter its own capabilities. Prompts ship as inspectable Markdown sections; `capabilities.jsonl` enforces full-content human approval and SHA-256 startup verification; `trusted.json` gates cloned-repo code execution; `redact.py` scrubs every resolved secret across streams, disk traces, and logs.
2. **Single Append-Only Event Truth + Pure UI Reducer**: Pi Studio ([`../../../studio/web/README.md`](../../../studio/web/README.md)) proved that feeding one sequence-numbered SSE stream through a pure client-side state reducer makes page reloads, multi-tab viewing, and crash recovery effortless.
3. **30-Millisecond `GIT_INDEX_FILE` Tree Captures**: Capturing tracked and untracked workspace trees via a throwaway git index before every mutating turn gives instant, surgical time travel without touching the user's real git staging area.
4. **4,000-Token MCP Schema Gateway**: Automatically collapsing bloated MCP servers behind two lightweight tools (`mcp_list` and `mcp_call`) protects small and local models from tool-confusion cliffs.
5. **Unattended Scheduling + Hibernate/Resume Inbox**: Using `thoughtflow.CHRON` + `MEMORY.suspend(...)` + `inbox.jsonl` turns background automation from a dangerous YOLO gamble into an auditable workflow that pauses cleanly whenever human judgment is needed.

Where V1 fell short as a *product experience* was living primarily as a single-scrollback terminal harness (`hotfix studio` TUI) with Studio treated as a secondary process manager: onboarding was cold CLI flags and `.env` editing, code inspection lacked a real editor and hunk-level diff workflow, and every tool output landed in one monolithic transcript.

### 2.2 Lessons from TFC V2's 231-Trial Benchmark (`bench_v2`)

Our empirical evaluation in [`../bench_v2/REPORT.md`](../bench_v2/REPORT.md) and [`COST_AND_LATENCY_DEEP_DIVE.md`](COST_AND_LATENCY_DEEP_DIVE.md) revealed a defining product truth:

- **Full Supervisor-Specialist Rigor (`Strategist -> Scout -> Architect -> Builder -> Fresh Verifier`)** achieved **`33/33` (`100.0%`)** pass rate and eliminated V1's `0/3` `context_stress` thrashing, while keeping peak Strategist context at a median of **`7,750` tokens**.
- However, running full 4-agent ceremony unconditionally on a trivial 10-line edit (`create_edit_run`) cost **`19.8x` more** and took **`104.9s` vs `4.7s`**.

**Product Implication**: A world-class IDE cannot force one rigid execution speed onto every engineering thought. Just as Cursor separates `Tab` autocomplete, `Cmd+K` inline transforms, and multi-file Composer runs, Hotfix Studio must expose **Adaptive Execution Gears** directly in the UI so trivial 1-file tweaks finish in 3 seconds while 12-file architectural refactors engage full contract locking and adversarial fresh-context verification.

### 2.3 Competitive Matrix: Cursor vs. Google Antigravity vs. Hotfix Studio

| Engineering Dimension | Modern Cursor | Google Antigravity | Hotfix Studio Browser IDE |
| --- | --- | --- | --- |
| **Runtime & Memory Footprint** | ~900 MB Electron/VS Code fork; 1.5-3 GB idle RAM competing with local models. | Proprietary shell + heavy cloud backend; vendor-coupled runtime. | ~15 MB pure-Python + `ThoughtFlow` daemon; runs in native browser / `--app` PWA window; near-zero RAM overhead. |
| **Primary Mental Model** | Single-human code editor with multi-agent chat panels bolted onto VS Code. | Dual-surface (Editor + Agent Manager) centered on high-level plan/walkthrough artifacts. | **Three-Surface Sovereign Workbench**: Code & Causal Diff IDE + Live Work-Graph DAG + `50k` Context MMU X-Ray. |
| **Diff & Code Review Ergonomics** | Strong inline hunk accept/reject, but multi-file agent runs dump an alphabetical file list with zero causal order. | High-level artifact walkthroughs and inline plan comments, but weaker low-level hunk surgery. | **Causal Diff Review**: Ordered by Work-Graph architecture (`Contract -> Core -> Callers -> Tests`) + hunk surgery + Fresh-Verifier proof badge. |
| **Verification Integrity** | Same context window that wrote the bug runs the test and rationalizes shortcuts. | Automated browser/terminal checks inside opaque agent loops. | **Mandatory Fresh-Context `Verifier` Gate**: Zero builder chain-of-thought leakage; deterministic host completion gate. |
| **Local Open-Weight Model Mastery** | Treats local endpoints as second-class; unengineered prompts rot past ~25k tokens. | Built around proprietary frontier cloud quotas. | **Co-designed for Local MLX (`AI-SERVER-01`) + Cloud**: Strict `50k` per-agent MMU, 4-Zone radix KV-cache stability, 4-6 tools per specialist. |
| **Prompt, Rule & Context Visibility** | Opaque internal system prompt, hidden compaction, invisible KV-cache invalidation. | Black-box orchestration and prompt assembly. | **100% Glass Box**: Live 4-Zone token flamegraph, raw wire-payload inspector, editable role Markdown with live token meters. |
| **Secrets & Capability Security** | `.env` files in workspace or global settings exposed to agent shell subprocesses. | Cloud/IDE-managed credentials with opaque scoping. | **Write-Only Scoped Vault**: OS Keychain + `0600` JSON, live endpoint handshake, per-tool/per-MCP secret scoping, universal stream redaction. |

---

## 3. Distribution, Launch Mechanics, and the Jupyter Daemon Model

### 3.1 Frictionless Installation (Zero Setup Ceremony)

Engineers install Hotfix Studio in under ten seconds through standard, reproducible developer channels, with every UI asset bundled directly inside the Python wheel (zero Node.js build step, zero `npm install` on the user's machine):

- **Universal Isolated Tool Install (Recommended)**: `uv tool install tf-coder` or `pipx install tf-coder`
- **Standard Pip**: `pip install tf-coder` (inside Python 3.12+)
- **Single-Command Bootstrap Script**: `curl -LsSf https://tfcoder.sh/install | sh`
- **Optional Native Window Integration (`tfc install-app`)**: Generates a tiny (<1 MB) OS-native launcher (`TF Coder.app` on macOS, `.desktop` entry on Linux) that launches or attaches to the local `hotfix studio` daemon and opens the user's Chromium, Brave, Arc, or Safari browser in **chromeless `--app` mode**. In `--app` mode, there is no browser URL bar or bookmark strip, `Cmd+W` / `Cmd+P` / `Cmd+K` / `Cmd+B` bind cleanly to the IDE without browser-tab collisions, and TF Coder appears as a first-class icon in the macOS Dock and `Cmd+Tab` switcher.

### 3.2 The Jupyter-Style Launch & Daemon Lifecycle

Typing `hotfix studio` in any project folder executes a deterministic startup handshake modeled directly on `jupyter notebook` / `jupyter lab`:

```python
# LAUNCH THE TFC DAEMON AND ATTACH THE BROWSER IDE
Define "launch_tfc_daemon", given [workspace_cwd, cli_flags]:
    Where workspace_cwd is the directory from which the engineer invoked tfc.
    Where cli_flags holds optional port, no-browser, app-window, or tailscale bindings.

    # Enforce workspace model-serving invariants before binding any network socket.
    Validate the layered plain-dict configuration and local model-serving policy.
    If an active tfc daemon is already serving workspace_cwd on localhost:
        Mint a fresh single-use browser handoff token from the running daemon.
        Open the browser IDE directly onto the existing live workspace session.
        Stop because the existing daemon already owns this workspace.

    Bind the HTTP and WebSocket server strictly to loopback unless tailscale mode is explicitly enabled.
    Generate a cryptographic bootstrap token and write run metadata with mode 0600 permissions.
    Start background symbol and embedding indexing for workspace_cwd without blocking startup.
    Probe configured compute sources and secret locations asynchronously for the status bar.
    Print the structured startup banner and live flight-log stream to the launching terminal.
    Open the browser IDE window with the single-use bootstrap token so it exchanges for an HttpOnly session token.

    # Keep the daemon alive even if the browser tab reloads or closes mid-run.
    While the server has not received an explicit shutdown or interrupt signal:
        Serve IDE requests, PTY terminal streams, and Strategist-Specialist runs, logging one structured line per milestone.
    Flush any in-flight work graph state, suspend active runs cleanly to disk, close child PTYs and MCP servers, and exit cleanly.
```

### 3.3 The Two Halves of the Runtime Experience: Browser Window vs. Terminal Console

A crucial nuance of the Jupyter paradigm is **division of cognitive labor between the browser and the launching terminal**:

- **The Browser Window Owns 100% of Interactive Work & Configuration**: You never drop back to the command line to set an API key, switch models, run pytest, inspect git diffs, approve capabilities, or edit system prompts. Everything has a fast, keyboard-driven visual control in the browser.
- **The Launching Terminal Window Serves as a Trustworthy Flight Recorder**: Engineers love Jupyter's terminal window because when something heavy runs - a local GPU prefill, a subprocess test suite, a port bind, or a file-watcher reload - one glance at the terminal proves the daemon is alive and shows raw operational truth without cluttering the GUI. In `hotfix studio`, the terminal prints timestamped, color-coded, strictly secret-redacted milestones (`LISTEN`, `POLICY`, `INDEX`, `COMPUTE`, `RUN`, `HOP`, `CAPTURE`, `VERIFY`, `VAULT`, `CHRON`). Pressing `Ctrl+C` once gracefully suspends any active `ThoughtFlow` `MEMORY` and checkpoints `.tfc/work_graph.json`; pressing `Ctrl+C` twice forces immediate process-group termination.

---

## 4. Zero-CLI Onboarding: First 90 Seconds in the Browser

When a technical user launches `hotfix studio` for the very first time, there is **no sign-up screen, no email capture, no telemetry opt-out maze, and no blank chat box that fails on the first message with `Missing API Key`**.

Instead, when `~/.hotfix/settings.json` does not yet exist, the IDE opens an inline **Sovereign System Calibration Overlay** right over the live workspace editor. It completes in ~60 to 90 seconds across four crisp cards:

### Step 1: Automatic Hardware, Inference & Credential Discovery (Zero Typing First)
Before asking the user anything, the Python daemon runs a non-invasive 400 ms local probe (never starting servers or mounting heavy models on its own) and displays what you *already* have:

- **Host Silicon & Unified Memory**: e.g., `Apple M-Series - 64 GB Unified Memory` -> auto-recommends `per_agent_context_cap_tokens = 50,000` (or auto-scales to `32,000` on a 16 GB laptop so local KV caches never swap).
- **Local Sovereign Inference (`AI-SERVER-01` & Tailnet Peers)**: Probes `http://localhost:8741/health` (verifying `serving.backend == "mlx"`, active model name, context window, and `ai_server_key.py` resolution) plus any configured Tailscale peer Mac.
- **Pre-Existing Keychain & Environment Credentials**: Detects which provider/tool keys (`OPENROUTER_API_KEY`, `ANTHROPIC_API_KEY`, `OPENAI_API_KEY`, `BRAVE_API_KEY`) already resolve via environment or OS Keychain, displaying green `FOUND (Keychain)` badges without ever exposing values.

### Step 2: Inline Key Setup & Routing Profile Selection
Right inside Step 2 of the onboarding card (and anytime later in the Vault), the engineer can paste any missing API key into a write-only password box, pick `OS Keychain` (default) or `~/.hotfix/secrets.json (0600)`, and click **Verify** for an instant live latency + credit-balance check. They then pick a starting **7-Role Routing Preset** (changeable per turn in one click):

1. **Sovereign Local (`$0.00/task`)**: Routes `Strategist` + all 6 Specialists to `AI-SERVER-01` MLX (`localhost:8741`).
2. **Hybrid Architect (`Recommended when both Local MLX + Cloud exist`)**: Routes `Strategist` and `Architect` to a high-reasoning cloud or peer model while keeping high-frequency `Scout`, `Builder`, and `Verifier` loops fast, and local, on MLX.
3. **Cloud Velocity**: Routes all roles through OpenRouter (`z-ai/glm-5.3` or selected frontier model) with automatic prefix-cache optimization.

### Step 3: Engineering Posture & `USER.md` Seed
Three clean toggle switches establish personal engineering defaults and write human-readable `~/.hotfix/USER.md` + `~/.hotfix/settings.json` (showing the exact file paths on screen as they update):

- **Verification Gate**: `Strict Fresh-Context Verifier Required` (default) vs `Fast Host-Test Gate`.
- **Workspace Mutation Mode**: `Direct Edits + Automatic 30 ms Git Tree Captures` (default) vs `Isolated Scratch Worktrees (Explicit Adopt/Discard)`.
- **Import Existing Conventions**: One-click detection to honor existing `AGENTS.md`, `CLAUDE.md`, `.cursor/rules`, and `~/.cursor/skills` in place without copying or mangling files.

### Step 4: Repo Trust Handshake & Optional "60-Second Architecture Recon"
Upon dismissing the setup sheet into the repository:
- If the repository contains project-local `.tfc/extensions/*.py` or `.tfc/mcp.json`, a **Project Trust Banner** displays the exact executable files and SHA-256 hashes before anything loads (`trusted.json`).
- Meanwhile, the status bar shows `.tfc/index/` finishing AST symbol extraction + `numpy` `float32` cosine indexing in under two seconds.
- A subtle one-click prompt in the Strategist pane offers: **`Map Repository Architecture (Read-Only, ~6s)`**. Clicking it dispatches parallel `scout` specialists across the repo, populates a live interactive architecture map, and demonstrates the 4-Zone `50k` MMU and KV-cache telemetry on the user's own code with zero file mutations.

---

## 5. Visual Configuration & Sovereign Secrets Vault (Zero CLI Required)

A core failure of developer tools is forcing engineers to bounce between JSON dotfiles, shell exports, and docs just to wire up an API key, add an MCP server, or adjust model temperature. In Hotfix Studio, pressing **`Cmd+,`** (or clicking the top-right **Vault & Routing** pill) opens a full, instant Control Drawer where every operational knob is configurable visually.

### 5.1 The Write-Only, Capability-Scoped Secrets Vault

Managing secrets in an agentic coding IDE has two competing hazards: CLI `.env` files are clumsy and easily leaked into `bash` subprocesses or git commits, while naive web settings forms expose plaintext keys to the browser DOM or XSS/extension scraping. Hotfix Studio solves both simultaneously through a **Write-Only Scoped Vault**:

```python
# CONFIGURE AND BIND A SECRET FROM THE BROWSER VAULT UI
Define "store_and_bind_secret", given [secret_name, raw_value, storage_target, allowed_scopes, probe_spec]:
    Where secret_name is the canonical identifier such as OPENROUTER_API_KEY or BRAVE_API_KEY.
    Where raw_value is the secret string submitted once over loopback HTTPS/HTTP POST.
    Where storage_target is one of keychain, file_0600, or memory_only.
    Where allowed_scopes lists the exact specialist tools or MCP servers permitted to read this secret.
    Where probe_spec describes the lightweight endpoint health check for this credential.

    # Validate the credential before persisting broken state, without logging raw_value anywhere.
    Register raw_value immediately in the process-wide stream and trace redaction filter.
    If probe_spec is provided:
        Execute a bounded three-second verification request against the target provider or endpoint.
        If the verification request fails authentication:
            Return a structured verification failure message to the UI without persisting the invalid secret.

    If storage_target is keychain:
        Store raw_value in the macOS Keychain or Linux Secret Service under the tfc namespace.
    Otherwise, if storage_target is file_0600:
        Write raw_value into ~/.hotfix/secrets.json after enforcing strict 0600 file permissions.
    Otherwise:
        Hold raw_value exclusively inside daemon process memory until server shutdown.

    Persist allowed_scopes and non-secret verification metadata into ~/.hotfix/secret_bindings.json.
    # Never echo raw_value back to the browser client in any response or event stream.
    Return only the secret name, storage location badge, verification status, latency, and active scopes.
```

Key UX details of the Vault:
1. **Three Storage Tiers Chosen Visually**: Per key, pick `OS Keychain` (durable, encrypted by OS), `~/.hotfix/secrets.json` (`0600` portable file), or `Daemon RAM Only` (ephemeral session secret for sensitive production/cloud tokens that evaporate on `Ctrl+C`).
2. **Least-Privilege Tool & MCP Scoping**: Each secret row displays interactive scope chips: e.g., `BRAVE_API_KEY` -> bound *only* to `researcher.web_search`; `POSTGRES_RO_URL` -> bound *only* to `mcp:postgres`; `OPENROUTER_API_KEY` -> bound *only* to `llm_factory`. Unlike Cursor or Claude Code where `.env` variables routinely leak into agent `bash` runs, `bash_scoped.py` receives **zero** Vault secrets unless the user explicitly checks `Allow in bash subprocesses` on that specific key (requiring a confirmation click).
3. **Just-in-Time Inline Credential Prompts**: Whenever a user activates a feature, model provider, or MCP server whose required secret is missing, the UI renders an inline **Write-Only Key Card** right at the point of action. Paste -> Verify & Save -> immediate continuation, zero restart required.
4. **Live Redaction Counter**: A badge in the Vault header shows e.g. `5 Active Secrets Scrubbed Across All Streams & Disk Traces`, proving mechanically that even if a rogue script or model tries to print a key, `redact_object` replaces it with `[REDACTED:NAME]` before it hits `.tfc/traces/`, `work_graph.json`, stdout, or the browser.

### 5.2 Visual Compute Topology & Dynamic 7-Role Model Router

In the **Compute & Models** tab of the Control Drawer:
- **Live Compute Cards**: Visual status cards for **This Mac (`AI-SERVER-01` :8741 MLX)**, **Tailscale Peer Macs (`ai-server-mbp`)**, and **Cloud Providers (`OpenRouter`, `Anthropic`, `OpenAI`)**. Local cards display live mounted model ID, quantization, context limit, unified-memory allocation, swap usage, and a `Re-check Policy Guard` button (respecting the hard rule that the IDE never auto-starts or mounts models behind the user's back).
- **Per-Role Routing Matrix**: Seven clean rows (`Strategist`, `Scout`, `Researcher`, `Architect`, `Builder`, `Debugger`, `Verifier`) plus `Embeddings`. For each role, the engineer can pick the exact provider, model, thinking budget (`off`, `low`, `medium`, `high`), and temperature, with live cost-per-1M and tok/s readouts.
- **Live `50k` MMU Budget Allocator**: Interactive sliders for `per_agent_context_cap_tokens` (default `50,000`), `soft_epoch_watermark_ratio` (`0.80`), and `max_delegation_hops` (`3`), paired with a stacked horizontal bar showing exact token reservations across Zones 1, 2, 3, and 4 via `scaled_budgets(config)`.

### 5.3 Visual Prompt, Rules, Skills & MCP Studio

In the **Prompts & Capabilities** tab:
- **Two-Pane Role & System Prompt Editor**: Select `Strategist` or any of the 6 Specialists to see its exact assembled Zone 1 prompt on the right and editable override files (`~/.hotfix/prompt/` or `.tfc/prompt/`) on the left, complete with a **1-Click Diff Against Shipped Defaults** and a live **Zone 1 Cache-Ceiling Meter (`2,140 / 3,200 tok`)**.
- **Rules & Skills Inspector**: Toggle, edit, or create `.tfc/rules/*.md`, `.cursor/rules`, `USER.md`, `AGENTS.md`, and domain `SKILL.md` files, seeing immediately whether each item is `Always-On (Zone 2)`, `Glob-Triggered on File Read`, or `Progressive Skill Catalog`.
- **MCP Server & Schema Budget Manager**: Add stdio or HTTP/SSE MCP servers via form inputs, bind Vault secrets via dropdowns, inspect discovered tools, and watch the `4,000`-token MCP Schema Budget bar show which servers are mounted `Direct` vs `Gateway Mode (mcp_list / mcp_call)`.

---

## 6. The Browser IDE Experience: Three Tightly Coupled Surfaces

To serve uncompromising technical users, Hotfix Studio defaults to a crisp, high-contrast, keyboard-first dark theme (with instant light-theme toggle) organized into **three top-level workspace surfaces** switched seamlessly with **`Alt+1`**, **`Alt+2`**, and **`Alt+3`**. Switching surfaces never reloads the page or interrupts running agents or terminal shells.

```text
+---------------------------------------------------------------------------------------------------+
| [* tfc] [repo: hotfix-studio (main*)]   [ 1 Workbench | 2 Mission Control | 3 Cognitive X-Ray ]     |
|                                       [Gear: Auto-Rigor v] [MLX 93% KV] [14.2k/50k] [Vault & Cfg] |
+----------------------+-------------------------------------------+--------------------------------+
| LEFT RAIL            | CENTER ENGINEERING STAGE                  | RIGHT STRATEGIST & CRITIC PANE |
|                      |                                           |                                |
| - File Tree          | [tab: config.py] [tab: Causal Diff (T3)]  | Strategist (Hop 0)             |
| - AST Symbol Outline | [tab: Contract #mmu_v2 (Locked)]          |                                |
| - Git Working Tree   |-------------------------------------------| > User request + @symbol chips |
| - Mini Task DAG:     |  Code Editor (CodeMirror 6 / Monaco)      | > [scout x2 | 24k/50k | 1.8s]  |
|   [x] T1 Scout       |  + Inline Cmd+K Transform Bar             | > [Contract Card: Approved]    |
|   [x] T2 Contract    |  + Causal Hunk Diffs (Accept / Reject)    | > [builder | +18 -4 | #91c4a2] |
|   [x] T3 Builder     |  + Inline Verifier Proof Annotations      | > [verifier | FRESH | 14/14 OK]|
|   [x] T4 Verifier    |-------------------------------------------|--------------------------------|
|                      |  Integrated Multi-Tab PTY Terminal        | Composer (@file @sym /cmd)     |
| Tree Scrubber:       |  (xterm.js <-> local zsh/pytest)          | [Inline | Fast | Deep Rigor]   |
| o-o-o-* 28ms         |  [Send Selection to Debugger]             | [Steer / Queue / Voice / Img]  |
+----------------------+-------------------------------------------+--------------------------------+
```

---

### 6.1 Surface 1 (`Alt+1`): The Workbench (Modern Cursor Parity + Causal Engineering Upgrades)

`Workbench` is the default landing view and daily driver. Every muscle-memory reflex an engineer brings from Cursor works immediately, and then extends into structural capabilities Cursor cannot match:

#### A. Full Code Editor + Integrated PTY Terminal (Table Stakes Done Right)
- **Editor Core**: Powered by CodeMirror 6 or Monaco connected to a lightweight Python workspace/LSP service (`pyright` / `ruff` / `tsserver` / `rust-analyzer` / `tree-sitter` symbols). Supports multi-tab editing, split vertical/horizontal editor groups, fuzzy file jump (`Cmd+P`), symbol jump (`Cmd+Shift+O`), project-wide ripgrep search-and-replace (`Cmd+Shift+F`), gutter git diff markers, and hover diagnostics.
- **Cursor-Style Inline Selection Shortcuts**:
  - **`Cmd+K` (Inline Surgical Transform)**: Select lines in any open buffer and type an instruction (e.g., *"Convert nested comprehension into explicit readable loop with named intermediates"*). Runs a single-shot, context-bounded edit directly against the file slice in 2 to 4 seconds, rendering green/red inline hunk controls (`Enter` to Accept, `Esc` to Reject) with zero multi-agent overhead.
  - **`Cmd+L` (Pin Exact AST Slice to Strategist)**: Sends the highlighted file path, exact line numbers, and enclosing function/class signature as a structured chip into the right-hand Strategist composer.
- **Real Local PTY Shells (`Cmd+J`)**: Multi-tab `xterm.js` terminals wired over WebSocket to Python `pty` processes in the repository root (with Vault secrets scrubbed by default). Highlighting a failing stack trace in the terminal exposes a floating **`Debug Failure`** action that packages the exact command, exit code, and traceback into a scoped task for the Strategist/`debugger`.

#### B. Adaptive Execution Gears (Solving the Speed-vs-Rigor Tradeoff)
Right inside the Strategist composer footer sits a 4-state **Execution Gear selector** informed directly by [`COST_AND_LATENCY_DEEP_DIVE.md`](COST_AND_LATENCY_DEEP_DIVE.md):

1. **`Inline (Cmd+K)`**: Direct 1-call buffer edit (~3s). Zero work-graph ceremony.
2. **`Fast Build`**: Strategist dispatches a single scoped `builder` + deterministic host test command (`pytest` / `unittest` exit `0`), skipping separate `scout`, `architect`, and LLM `verifier` loops when localized speed matters (~10-18s).
3. **`Deep Rigor`**: Full V2 pipeline (`Parallel Scouts -> Locked Architect Contract -> Scoped Builders -> Mandatory Fresh-Context LLM Verifier`). Engineered for `100%` (`33/33`-grade) reliability on multi-file refactors and subtle invariants.
4. **`Auto (Default)`**: Uses ThoughtFlow's lightweight `DECIDE` gate on Turn 0 to classify single-file tactical requests into `Fast Build` and multi-file/architectural requests into `Deep Rigor`, displaying the chosen gear transparently on the turn header with a 1-click override.

#### C. Interactive PR-Style Review on `Architect` Contracts
Before `builder` touches multiple coupled files in `Deep Rigor` mode, `architect` produces a structured **Interface Contract** (`.tfc/contracts/<id>.json` + readable spec view) that opens automatically as a preview tab in the center editor:
- It lists `allowed_paths`, module boundaries, function signatures, data-shape invariants, and exact verification commands.
- Just like leaving inline comments on a GitHub Pull Request (and advancing Antigravity's artifact-commenting pattern), **the engineer can click any line of the Contract and attach an inline directive** (e.g., *"Line 18: return a plain dict here, do not add a custom result class"*).
- In `Pause on Contract` mode, `builder` waits until you click **`Lock Contract & Dispatch Builders`**; in autonomous mode, contracts lock automatically unless you click **`Intercept`** while `architect` finishes.

#### D. The Causal Diff Inspector & Fresh-Verifier Proof Header
This is where Hotfix Studio transforms code review for real engineers. Clicking **`Review Changes`** in the editor header switches from alphabetical file tabs to **Causal Work-Graph Order**:
1. **Grouped by Engineering Intent, Not Alphabet**: Diffs are sequenced in the exact dependency order of `.tfc/work_graph.json` (`Contract -> Core State Module -> Downstream Callers -> Test Suite`).
2. **Causal Provenance Annotations**: Each diff card header shows *which task node* and *which Specialist run* produced the change, its 2-sentence engineering rationale, and **clickable Hunk Accept / Reject / Edit-in-Buffer** controls.
3. **Pinned Fresh-Verifier Proof**: Attached directly to every mutated task's diff header is the green/red **Fresh-Context Verifier Badge**. Expanding it shows the exact adversarial checks run by `verifier` inside its clean-room `MEMORY` (with zero access to `builder`'s chain-of-thought rationalizations), what failed on attempt 1 if `debugger` intervened, and any residual uncertainties explicitly flagged for human eyes.
4. **30-Millisecond Git-Tree Timeline Scrubber**: Every mutating Specialist step records a `pre_tree_hash` via `tfc/graph/undo.py`. A horizontal timeline scrubber lets you drag across `Baseline -> T2 Builder -> T3 Debugger -> T4 Builder`, view incremental diffs between any two captured trees, or click **`Revert Task T3`** to surgically roll back one task in ~30 ms.

```python
# CAUSAL ENGINEERING EXECUTION AND HUMAN INSPECTION LOOP
Define "execute_and_inspect_task", given [user_objective, selected_gear, session]:
    Where user_objective is the engineer's prompt plus any pinned file, symbol, or terminal slices.
    Where selected_gear is inline, fast_build, deep_rigor, or auto.
    Where session holds the Strategist memory, durable work graph, and Studio event emitter.

    If selected_gear is auto:
        Classify user_objective via a bounded decision step into fast_build or deep_rigor and emit the chosen gear badge.

    If the active gear is fast_build:
        Capture the git working tree in thirty milliseconds and record pre_tree_hash on a single task node.
        Dispatch one scoped builder specialist with middle-snipped Zone 3 context and deterministic host test commands.
        Stream causal diff hunks and host test exit status directly into the Workbench editor.
        Stop with a fast-build verified terminal state once host checks pass.

    # Deep rigor enforces architectural boundaries and adversarial fresh-context verification.
    Dispatch parallel read-only scout and researcher specialists sharing warm Zone 1 prefix caches.
    Synthesize findings in the Strategist and dispatch architect to lock an explicit interface contract.
    If the engineer enabled contract interception:
        Present the contract in the center editor for line-level engineer comments before locking.
    For each dependency-ready build task in the work graph:
        Capture a thirty-millisecond git tree on the task node.
        Run builder inside its allowed_paths lease, offloading bulky tool outputs to Plane B artifacts.
        Spawn a brand-new verifier specialist with zero builder reasoning trace to audit the diff and run checks.
        While verifier reports defects and the retry budget remains:
            Dispatch debugger with the verifier defect report, recapture the tree, and re-run a fresh verifier.
    Present the verified changes in causal work-graph order inside the Workbench diff inspector.
    Stop with a deep-rigor verified terminal state once zero mutated tasks remain unverified.
```

---

### 6.2 Surface 2 (`Alt+2`): Mission Control (Antigravity DAG + Worktree Arena + Morning Inbox)

When an engineer zooms out from editing a single module to directing parallel workstreams, pressing **`Alt+2`** opens **Mission Control**:

1. **Interactive `.tfc/work_graph.json` DAG Canvas**:
   - Renders live task nodes (`proposed`, `scouting`, `contract_locked`, `building`, `verifying`, `verified`, `blocked`), `allowed_paths` file-lock badges, live Specialist hop trees (`Hop 0 -> Hop 1 -> Hop 2 -> Hop 3`), and real-time `X / 50,000` token gauges on every active node.
   - Clicking any node opens its contract, live tool execution ticker, diff preview, or lazy-loaded ephemeral Specialist trace (`get_specialist_trace`), and lets you **Pause**, **Re-route Model**, **Edit Contract**, or **Undo Node** independently.
2. **Multi-Workspace Fleet & Contract-Locked `git worktree` Parallelism**:
   - Left fleet rail tracks concurrent Strategist sessions across multiple repositories (with unread completion dots, cumulative cost/budget guards, and local vs. cloud badges).
   - Within one repo, enabling **Parallel Worktrees (`Mode C`)** provisions isolated `.tfc/worktrees/<task_id>/` checkouts whenever `architect` locks disjoint `allowed_paths` contracts, merging sibling branches into an integration tree tested by a final fresh `verifier` before fast-forwarding your main tree.
3. **The Worktree Model Arena (Empirical Engineering on Live Tasks)**:
   - Want proof of whether a newly mounted 32B MLX model on `AI-SERVER-01` handles your codebase as cleanly as `glm-5.3` or `Claude`? Click **`Race Models in Arena`** on any prompt.
   - Hotfix Studio clones isolated scratch worktrees, executes identical `50k`-capped runs across 2 to 4 chosen models simultaneously, runs the **same Fresh-Context Verifier** against every candidate patch, and displays a side-by-side **Arena Comparison Matrix** (Verifier pass/fail, test runtime, lines changed, KV-cache hit %, wall time, dollar spend) with side-by-side diffs and a single **`Adopt Winner`** button.
4. **CHRON Background Scheduler & Morning Inbox**:
   - Visual builder for `thoughtflow.CHRON` jobs (e.g., nightly test-flake quarantine, dependency audit, PR review prep, or doc-loop verification) defaulting to `readonly` tools and hard dollar/turn caps.
   - Triage queue for **`inbox.jsonl`**: whenever an unattended run calls `ask_user` or `propose_capability`, it hibernates cleanly via `MEMORY.suspend(...)`. In the Morning Inbox, you answer multiple-choice design questions in one click to wake and finish the run, or review side-by-side diffs and SHA-256 hashes for proposed global skills/rules/tools before approving them into `capabilities.jsonl`.

---

### 6.3 Surface 3 (`Alt+3`): Cognitive X-Ray (The Systems Engineer's Glass Floor)

Commercial IDEs treat their own context engineering as a trade secret, leaving engineers blind when an agent forgets an instruction or burns $4 in reasoning tokens. Hotfix Studio turns its internal **Four-Zone `50k` Context MMU** ([`../tfc/mmu/README.md`](../tfc/mmu/README.md)) into a live visual diagnostic instrument:

1. **4-Zone Context Flamegraph & Wire Inspector**:
   - Every Strategist turn and every Specialist run logs `tfc_mmu_telemetry`. Clicking any call renders its exact `50,000`-token envelope broken into:
     - **Zone 1 (`<=3,200 tok`, Frozen Prefix)**: Role prompt + 4 to 6 sorted tool schemas + starter `SKILL.md`. Displays a green **`BYTE-IDENTICAL (Radix KV Slot Hit)`** badge across runs.
     - **Zone 2 (`<=4,000 tok`, Epoch-Pinned)**: Task contract, `AGENTS.md`, `USER.md`, and active repo beliefs.
     - **Zone 3 (`~37,500 tok`, Trajectory + Snipping/Plane B)**: Append-only message turns, middle-snipped older observations, and clickable `.tfc/artifacts/obs_*` pointers so you can inspect both what the model saw inline *and* the full 40 KB raw log stored on disk.
     - **Zone 4 (`<=1,200 tok` + Reserve, Uncached Tail)**: Host-projected Work-Graph status and live `X / 50,000` token countdown.
   - Toggle **`Raw Wire Payload`** to inspect the exact redacted JSON array sent to `AI-SERVER-01` or `OpenRouter`, including separate `reasoning` vs `content` token counts and decode tok/s.
2. **Epoch Rollover & Compaction Diff Viewer**:
   - Whenever an agent crosses the `40,000`-token (`80%`) soft watermark (or wakes up after a `300s` cold-cache TTL), X-Ray shows the structured `EPOCH_CHECKPOINT_SCHEMA` output side-by-side with the archived era turns, so you can verify zero architectural facts were dropped.
3. **One-Click `ThoughtFlow Cassette` Capture**:
   - Spot an interesting edge case, tool-call failure, or brilliant Specialist run? Click **`Export Run as Deterministic Cassette`**. The daemon saves a secret-scrubbed `thoughtflow.LLM.cassette` + `ReplayTOOL` fixture straight into `tests/` or `bench_v2/`, letting engineers turn real daily work into zero-cost, offline CI regression tests.

---

## 7. Technical Blueprint: Clean Architecture Without Frontend Bloat

To build a Cursor-caliber browser IDE without violating our core engineering laws (Python-first business logic, plain-dict seams, minimal dependencies, fast startup, readable long-not-wide code, zero Pydantic, zero YAML), the system enforces a strict boundary between the **Python Sovereign Daemon** and the **Lean Browser Workbench**.

### 7.1 Backend Architecture (`tfc/studio/` Upgraded to Full Local Daemon)

All domain intelligence, filesystem sandboxing, git operations, secret storage, PTY shells, symbol indexing, and ThoughtFlow execution live 100% in Python (`tfc/`):

```text
tfc/studio/
    daemon.py           HTTP + SSE + WebSocket server (127.0.0.1 default, HttpOnly session token auth, Origin/Host CSRF guards)
    protocol_v2.py      Canonical plain-dict event & command envelopes (Layer 1 Pi compat + Layer 2 DAG/MMU + Layer 3 IDE)
    rpc_server.py       In-process & subprocess StrategistSession manager, steering/follow-up queues, Arena coordinator
    vault_api.py        Write-only secret storage (OS Keychain / 0600 JSON / RAM), live provider probes, scope bindings
    editor_api.py       safe_path file read/write, hunk-level git patch staging/revert, tree-sitter/AST symbols, diagnostics
    pty_bridge.py       Local POSIX pty session multiplexer (scrubbed env) bridged to xterm.js over WebSocket
    terminal_log.py     Structured, secret-redacted 1-line flight-log formatter written to the launching CLI stdout
    web/                Static ES-module browser IDE assets served directly from disk/wheel (zero Node build required at runtime)
```

### 7.2 Frontend Architecture (`tfc/studio/web/` - Fast, Modular, Zero Electron)

Building on the proven zero-framework discipline of [`../../../studio/web/README.md`](../../../studio/web/README.md), the browser client keeps state management 100% transparent (`api.js -> SSE/WS -> pure reducer.js -> plain-dict store.js -> keyed DOM views`), adopting **only two surgical, self-hosted browser components** (bundled cleanly offline inside `web/vendor/` so no CDN or internet connection is ever needed for air-gapped local MLX work):

1. **CodeMirror 6 (self-hosted ESM bundle, ~350 KB gzipped)**: Gives instant 60fps multi-tab editing, Python/TS/Rust/Go/JSON/Markdown syntax highlighting, side-by-side and unified inline hunk diffs, line-comment widgets for Architect Contracts, and custom `Cmd+K` / `Cmd+L` keymaps at ~1/15th the weight of Monaco.
2. **`xterm.js` (self-hosted ESM bundle, ~95 KB gzipped)**: Provides genuine interactive terminal emulation (`vim`, `htop`, `pytest --pdb`, `git log`) connected to `pty_bridge.py`.

Everything else - the Work-Graph SVG/HTML DAG renderer, the Strategist & Specialist cards, the Write-Only Vault Drawer, the 7-Role Model Matrix, and the 4-Zone `50k` MMU Flamegraph - is clean, plain ES modules over CSS custom properties (`style.css`), testable directly under Node and Playwright without React/Webpack ceremony.

### 7.3 Protocol Layer 3 Additions (Completing `Studio Protocol v2` for Full IDE Parity)

Alongside Layer 1 (Pi Studio compatibility) and Layer 2 (`get_work_graph`, `get_specialist_trace`, `get_artifact`, `update_config`, `undo_task` already implemented in [`../tfc/studio/rpc_server.py`](../tfc/studio/rpc_server.py)), the full browser IDE adds a compact set of HTTP/WS endpoints:

| Endpoint / Stream | Responsibility | Plain-File Backing |
| --- | --- | --- |
| `POST /api/vault/set` & `GET /api/vault/status` | Write-only secret storage, live provider handshake, per-tool scope bindings (never returns secret values). | OS Keychain, `~/.hotfix/secrets.json` (`0600`), `~/.hotfix/secret_bindings.json` |
| `GET/POST /api/editor/file` & `/api/editor/symbols` | Read/save files (guarded by `safe_path`), fetch AST symbol outlines & import graph. | Repository working tree + `.tfc/index/` |
| `POST /api/editor/inline_transform` | Fast-path `Cmd+K` buffer range rewrite returning unified diff hunks in 2-4s. | Ephemeral 30 ms git tree capture + buffer diff |
| `GET /api/git/causal_diff` & `POST /api/git/apply_hunk` | Diffs grouped by `.tfc/work_graph.json` task nodes + surgical hunk accept/reject/revert. | `.tfc/work_graph.json` + `GIT_INDEX_FILE` tree captures |
| `POST /api/contracts/<id>/comment` & `/lock` | Line-anchored engineer review comments on `Architect` contracts before `Builder` dispatch. | `.tfc/contracts/<id>.json` |
| `POST /api/arena/start` & `/adopt` | Spawn N isolated `git worktree` runs across chosen models + Fresh-Verifier scorecard + 1-click merge. | `.tfc/worktrees/` + `.tfc/traces/` |
| `WS /api/pty/<term_id>` | Bidirectional binary/UTF-8 frame stream for multi-tab integrated shells (scrubbed env). | Ephemeral POSIX `pty` subprocess |

---

## 8. Phased Implementation Roadmap: From Current V2 Core to Flagship Browser IDE

Because Slices 1 through 6 of the TFC V2 engine, `50k` MMU, 6-Specialist kernel, sovereignty perimeters, `StudioRPCServer`, and the `bench_v2` harness are **already built and passing in [`projects/hotfix-studio`](../README.md)**, we can build directly toward this flagship IDE in five crisp, shippable increments:

### Phase A: Engine Velocity & Context Snipping Refinements (Closing the `bench_v2` Latency Gap)
- Implement the fast-win optimizations identified in [`COST_AND_LATENCY_DEEP_DIVE.md`](COST_AND_LATENCY_DEEP_DIVE.md): fix double line-number prefixes between `read_slice.py` and `artifacts.py`, add middle-out Zone 3 history snipping in `compiler.py`, add per-role reasoning caps, and wire the **Adaptive Execution Gears** (`inline`, `fast_build`, `deep_rigor`, `auto`) into `StrategistSession`.
- **Exit Gate**: `tfc-v2` preserves `>=97%-100%` pass rate on `bench_v2` while cutting Tier-1 single-file latency from `~102s` to `<12s` and overall cost/wall-time multiplier into the `~2x-3x` target band.

### Phase B: The Unified `hotfix studio` Jupyter Daemon & First-Run Calibration Sheet
- Upgrade default `hotfix studio` invocation so running `hotfix studio` starts `tfc/studio/daemon.py`, streams the structured 1-line flight log in the launching terminal (`tfc --tui` and `tfc -p` remain available for headless/SSH workflows), and opens the browser IDE automatically with `HttpOnly` session-token bootstrap.
- Build the **Write-Only Scoped Vault (`vault_api.py`)**, passive hardware/`AI-SERVER-01`/Keychain discovery probe, and the 90-second **First-Run Calibration Sheet** + **Visual 7-Role Model Router**.
- **Exit Gate**: A fresh user with zero `.env` files runs `hotfix studio`, configures `AI-SERVER-01` + `OpenRouter` + `Brave` visually in the browser, verifies zero secret values ever appear in DevTools Network responses or `.tfc/traces/`, and completes the 60-second read-only 3-Scout repo recon.

### Phase C: Surface 1 (`Workbench`) - Code Editor, PTY Shells, `Cmd+K`, and Causal Diffs
- Embed offline-bundled **CodeMirror 6** and **`xterm.js`** inside `tfc/studio/web/`.
- Wire `editor_api.py` (file tree, fuzzy `Cmd+P`, AST symbol jump, multi-tab editing), `pty_bridge.py` (multi-tab scrubbed shells + `Send Traceback to Debugger`), `Cmd+K` inline transforms, `Cmd+L` AST slice pinning, **PR-style line comments on `Architect` contracts**, **Causal Diff Review** ordered by `work_graph.json`, and the **30 ms Tree Scrubber**.
- **Exit Gate**: An engineer can spend an entire workday coding, running tests, reviewing multi-file diffs hunk-by-hunk, and reverting individual tasks inside the browser Workbench without needing Cursor or an external terminal.

### Phase D: Surface 2 (`Mission Control`) & Surface 3 (`Cognitive X-Ray`)
- Build the interactive `.tfc/work_graph.json` DAG canvas, **Worktree Model Arena** (`AI-SERVER-01` MLX vs cloud side-by-side with Fresh-Verifier scorecards), visual **CHRON + Morning Inbox** triage view, visual **Prompt/Rules/MCP Studio**, and the **4-Zone `50k` MMU Flamegraph + 1-Click `ThoughtFlow Cassette` Exporter**.
- **Exit Gate**: Full 2-model Arena run completes across isolated git worktrees on a real multi-file task, displays side-by-side Verifier proofs and MMU cache flamegraphs, merges the chosen winner cleanly, and exports any specialist trace as a runnable `thoughtflow` replay test.

### Phase E: Native `--app` Window Polish & Standalone Distribution
- Ship `tfc install-app` (chromeless desktop window launcher + Dock/application-switcher integration), `tfc doctor`, single-command `uv` / `pip` wheel packaging with bundled vendor assets, and keyboard-shortcut parity across macOS and Linux.
- **Exit Gate**: Installable in `<10s` on a clean Mac or Linux workstation; passes full security audit (`127.0.0.1` bind, `SameSite=Strict` session token, Host/Origin CSRF defense, `safe_path` confinement, SHA-256 `capabilities.jsonl` verification, and 100% secret redaction).

---

## 9. Summary of Governing Design Invariants

Whenever a future implementation tradeoff arises while building Hotfix Studio's UI or daemon, these seven invariants decide it:

1. **Browser is the Primary Cockpit; Terminal is the Flight Recorder**: Launching `hotfix studio` works like `jupyter lab` - the browser opens as a complete Cursor/Antigravity-caliber IDE while the launching CLI tracks clean, structured daemon telemetry.
2. **Built for Real Engineers, Never Dumbed Down**: Code, AST structure, causal diffs, test proofs, git trees, raw prompts, and token-zone budgets are front and center - never hidden behind chatty animations or vague progress spinners.
3. **Adaptive Velocity**: Match ceremony to risk - 3-second inline `Cmd+K` transforms for local edits, 12-second `Fast Build` for scoped tweaks, and full `Strategist -> Architect -> Builder -> Fresh Verifier` rigor when multi-file correctness is on the line.
4. **Causal Inspection Over Alphabetical File Dumps**: Review changes in the architectural sequence they were designed (`Contract -> Core -> Callers -> Tests`), backed by an independent `Verifier` stripped of builder rationalizations and reversible in 30 ms.
5. **Write-Only Scoped Secrets**: Keys are entered visually, verified live, stored in OS Keychain or `0600` files, bound to explicit tool/MCP scopes, withheld from `bash` by default, and never returned to the browser DOM or persisted in traces.
6. **Zero Electron Tax on Local Silicon**: Keep the runtime lean (`Python 3.12` + `ThoughtFlow` + `numpy` + zero-build browser ESM) so local unified memory stays dedicated to `AI-SERVER-01` MLX weights and warm radix KV caches.
7. **100% Plain-File Sovereignty**: Every visual control in the IDE is a transparent lens over plain, human-editable JSON and Markdown files in `~/.hotfix/` and `.tfc/`.
