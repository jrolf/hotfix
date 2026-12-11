# HotfixCoder.com Zero-Friction Install and Onboarding Master Plan

**Goal:** Make installing and running Hotfix Coder a single-command, zero-prerequisite experience on macOS (primary target), Windows, and Linux. A new user with no Python, no `pip`, and no developer tooling installed should go from a blank terminal to a working `hotfix` session in under 30 seconds by running one command and connecting their OpenRouter API key.

---

## 1. Current State and Friction Inventory

Today, Hotfix packages (`hotfix-harness`, `hotfix-coder`, `hotfix-studio`) are published on PyPI (`0.13.0`), and `hotfix-coder` already includes the interactive `SetupModal` for OpenRouter and local server onboarding. However, four concrete friction points block a "mindless plug-and-play" install for non-maintainer friends:

- **Python 3.12+ prerequisite:** Standard macOS ships Python 3.9 (via Xcode Command Line Tools) or no Python at all. Running `pip install hotfix-coder` fails immediately if Python `< 3.12` or `pip` is missing.
- **PEP 668 and global environment breakage:** Modern Homebrew Python on macOS and system Python on Ubuntu/Debian reject bare `pip install` with `externally-managed-environment`, forcing users to understand `pipx` or virtual environments.
- **PATH confusion after install:** Even when `pip` or `uv` succeeds, `~/.local/bin` is often missing from the user's `PATH` on fresh macOS or Windows shells, causing `hotfix: command not found` on the very next command.
- **OpenRouter key handoff friction:** New users have to leave the terminal, navigate to `openrouter.ai/keys`, create a key, copy `sk-or-...`, and fight terminal paste shortcuts inside `SetupModal`.

---

## 2. Target User Experience (North Star)

On `hotfixcoder.com`, the entire getting-started section is a single copy-pasteable command per platform:

- **macOS and Linux:** `curl -fsSL https://hotfixcoder.com/install.sh | sh`
- **Windows (PowerShell):** `irm https://hotfixcoder.com/install.ps1 | iex`
- **Homebrew (macOS / Linux alternative):** `brew install jrolf/tap/hotfix`

After running that command:

1. The installer prints one clear success block confirming `hotfix` and `hfx` are ready, and immediately instructs the user to run `hotfix` (or opens/updates their `PATH` automatically so `hotfix` works in the current or next shell).
2. Running `hotfix` opens the full-screen Slate & Warm Paper TUI with `SetupModal` ready on OpenRouter.
3. The user clicks **Open openrouter.ai/keys** (or pastes `sk-or-...` via a one-click **Paste from Clipboard** button), hits **Enter**, and Hotfix verifies the key in under 1 second, saves it to `~/.hotfix/secrets.json` (`0600`), and immediately enters conversation with a strong pre-selected default model.

---

## 3. Cross-Platform Bootstrapper Architecture

The bootstrapper uses `uv` as the universal runtime manager because `uv` is a single static native binary (zero Python dependency), downloads and manages an isolated standalone Python 3.12 automatically when missing, creates an isolated tool environment immune to PEP 668, and installs `hotfix-coder` from PyPI in seconds.

### 3.1 macOS and Linux (`https://hotfixcoder.com/install.sh`)

Key design invariants for `install.sh` (POSIX `sh` compatible so it works under `dash`, `bash`, and `zsh`):

- **Zero Python assumption:** Check `command -v uv`. If `uv` is missing, download and run `https://astral.sh/uv/install.sh` with `UV_PRINT_QUIET=1` (falling back to `curl` or `wget`). Ensure `~/.local/bin` and `~/.cargo/bin` are added to `PATH` for the remainder of the script so `uv` is callable immediately without restarting the shell.
- **Isolated Python 3.12 + package install:** Run `uv tool install --python 3.12 --upgrade hotfix-coder`. This fetches a standalone Python 3.12 build if none exists on the machine, creates an isolated venv under `~/.local/share/uv/tools/hotfix-coder`, and links `hotfix` and `hfx` into `~/.local/bin`.
- **Guaranteed `PATH` repair:** Run `uv tool update-shell` so `~/.local/bin` is registered in `~/.zshrc` (macOS default), `~/.bashrc`, and `~/.profile`. Also check whether `~/.local/bin` is in the caller's live `$PATH`; if not, print the exact one-line `export PATH="$HOME/.local/bin:$PATH"` (or `exec "$SHELL" -l`) instruction so the user is never stranded on `command not found`.
- **macOS Terminal / Apple Silicon polish:** Verify `uname -s` / `uname -m` cleanly, handle corporate proxies (`HTTPS_PROXY` respected by `curl` and `uv`), and never require `sudo` or Xcode Command Line Tools.
- **Idempotency:** Running the exact same `curl -fsSL https://hotfixcoder.com/install.sh | sh` command a second time cleanly upgrades `hotfix-coder` to the latest PyPI release without breaking existing `~/.hotfix/` config, sessions, or `secrets.json`.

### 3.2 Windows (`https://hotfixcoder.com/install.ps1`)

Key design invariants for `install.ps1` (PowerShell 5.1+ and PowerShell 7+ compatible):

- **TLS and execution safety:** Set `[Net.ServicePointManager]::SecurityProtocol = [Net.SecurityProtocolType]::Tls12` for older Windows 10/11 PowerShell 5.1 hosts.
- **Zero Python assumption:** Check `Get-Command uv -ErrorAction SilentlyContinue`. If missing, invoke `irm https://astral.sh/uv/install.ps1 | iex` and refresh `$env:Path` from `[Environment]::GetEnvironmentVariable("Path", "User")` and `"Machine"`.
- **Isolated Python 3.12 + package install:** Run `uv tool install --python 3.12 --upgrade hotfix-coder` and `uv tool update-shell`, placing `hotfix.exe` and `hfx.exe` in `%USERPROFILE%\.local\bin` and persisting it to the User `PATH` registry entry.
- **Terminal rendering note:** Recommend Windows Terminal (built into Windows 11) for full UTF-8, TrueColor, and mouse support, and set UTF-8 output encoding cleanly when launched.

### 3.3 Homebrew Tap (`jrolf/homebrew-tap`)

For macOS and Linux developers who prefer Homebrew:

- Maintain a lightweight formula `Formula/hotfix.rb` in `github.com/jrolf/homebrew-tap` depending on `python@3.12` and installing `hotfix-coder` into a Homebrew `virtualenv_install_with_resources` (or wrapping `uv`).
- Auto-bump the formula checksum and version on every tagged GitHub release via a release script.

---

## 4. `hotfixcoder.com` Hosting and Endpoint Plan

Host `hotfixcoder.com` as a fast, zero-maintenance static site (Cloudflare Pages or GitHub Pages + Cloudflare DNS/CDN) backed by a dedicated repository or `site/` directory:

- **`GET /`** - Minimalist landing page matching the Slate & Warm Paper aesthetic: one-sentence value proposition, live terminal preview/screenshot, OS-tabbed install command (`macOS / Linux` default, `Windows`, `Homebrew`, `pip / uv`) with a one-click Copy button, and a 3-step quickstart (`Install` -> `Run hotfix` -> `Paste OpenRouter key`).
- **`GET /install.sh`** - Serves the POSIX shell bootstrapper with `Content-Type: text/plain; charset=utf-8` and `Cache-Control: public, max-age=300` so updates propagate within 5 minutes.
- **`GET /install.ps1`** - Serves the PowerShell bootstrapper with `Content-Type: text/plain; charset=utf-8` and `Cache-Control: public, max-age=300`.
- **`GET /version.json`** (optional) - Lightweight JSON pointing to the latest recommended PyPI version and release notes URL.

---

## 5. First-Run Onboarding Upgrades in `hotfix-coder`

Once `hotfix` launches, `SetupModal` in `packages/hotfix-coder/src/hotfix_coder/interface.py` should eliminate every remaining micro-friction:

### Phase 1: Immediate Quick Wins (In-App Polish)

1. **One-click "Open openrouter.ai/keys" button:** Add a button inside `SetupModal`'s OpenRouter tab that calls `webbrowser.open("https://openrouter.ai/keys")` so the user does not have to type or copy the URL manually.
2. **One-click "Paste Key" button and auto-detect:** Add a **Paste from Clipboard** button next to the masked key input (reading `pbpaste` on macOS, `powershell -NoProfile -Command Get-Clipboard` on Windows, and `wl-paste` / `xclip -o -selection clipboard` / `xsel -ob` on Linux). If the clipboard already holds a string starting with `sk-or-` when `SetupModal` opens, offer a one-click **"Use OpenRouter key from clipboard"** action without ever echoing the raw key to the screen or transcript.
3. **Smart default OpenRouter model selection:** Pre-select a fast, reliable, high-capability default OpenRouter model in `SetupModal` so the user only needs to supply the key and press `Enter` (no mandatory catalog browsing).
4. **Built-in `hotfix update` and `hotfix doctor` CLI subcommands:**
   - `hotfix update`: Detects whether `hotfix` is running inside a `uv` tool venv, `pipx`, Homebrew, or editable dev checkout, runs the matching upgrade (`uv tool upgrade hotfix-coder` or `pip install -U hotfix-coder`), and prints the old -> new version.
   - `hotfix doctor`: Verifies Python version (`>=3.12`), `PATH` resolution, `~/.hotfix/secrets.json` permissions (`0600`), OpenRouter / local server reachability, and terminal capabilities (`TERM`, TrueColor, mouse/key protocol).

### Phase 2: Zero-Copy OpenRouter OAuth PKCE (Optional Future Enhancement)

- OpenRouter supports **OAuth PKCE** (`https://openrouter.ai/auth?callback_url=http://127.0.0.1:<port>/callback&code_challenge=...`).
- Adding a **"Connect with OpenRouter (1-click browser sign-in)"** button in `SetupModal` spins up a temporary loopback HTTP listener on `127.0.0.1`, opens the OpenRouter auth page, exchanges the PKCE code for a scoped user API key automatically, and writes it straight to `~/.hotfix/secrets.json` (`0600`). At that point, the user never even sees or touches an API key string.

---

## 6. Release Automation Updates

Update `repos/hotfix/scripts/release.py` so every PyPI release stays synchronized with the install experience:

- Relax or scope the `Missing README.md` pre-release gate to source/package directories (excluding `tests/`, `playtests/`, and built-in skill folders) so `python3 scripts/release.py --set-version X.Y.Z --publish --github-release` runs end-to-end without manual workarounds.
- Keep `build_and_verify_pypi.py` as the mandatory pre-publish gate verifying `hotfix-harness`, `hotfix-coder`, and `hotfix-studio` wheels install cleanly into a fresh isolated environment and pass all 5 CLI self-checks.

---

## 7. Cross-Platform Verification Matrix

Before announcing `hotfixcoder.com` publicly, test the bootstrapper end-to-end against clean environments:

- **macOS Apple Silicon (clean user account, no Homebrew, no Xcode CLT, no Python 3.12):** Run `curl -fsSL https://hotfixcoder.com/install.sh | sh`, open a new Terminal.app and iTerm2 tab, run `hotfix`, connect an OpenRouter key via `SetupModal`, send one prompt, and run `hotfix update`.
- **macOS Intel / Homebrew:** Verify no PEP 668 conflict and `PATH` precedence resolves to `~/.local/bin/hotfix`.
- **Linux (Ubuntu 24.04 container / VM with PEP 668 active and no Python 3.12):** Run `curl -fsSL https://hotfixcoder.com/install.sh | sh`, verify `hotfix --self-check --bare` and `hotfix`.
- **Windows 11 (clean PowerShell 5.1 and Windows Terminal):** Run `irm https://hotfixcoder.com/install.ps1 | iex`, open a fresh terminal tab, verify `hotfix` launches, clipboard paste works, and `SetupModal` connects to OpenRouter.
