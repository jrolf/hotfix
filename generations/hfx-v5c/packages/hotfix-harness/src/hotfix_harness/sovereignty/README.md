# Sovereignty, Trust, Capability Ledger, and Secret Redaction (`tfc/sovereignty/`)

TFC V2 enforces four non-bypassable sovereignty perimeters across multi-hop Specialist runs:

1. **Universal Secret Redaction ([`redact.py`](redact.py))**: Every resolved credential (`>=8` chars) is registered in-memory and scrubbed via `redact_text` / `redact_object` before entering `MEMORY`, `.tfc/traces/*.json`, Plane B artifacts, or Studio v2 SSE streams.
2. **Credential Chain & Subprocess Scrubbing ([`secrets.py`](secrets.py))**: Resolves secrets via mode-600 `<HOTFIX_HOME>/secrets.json` -> `os.environ` -> workspace `.env` -> macOS Keychain (`resolve_secret_with_source` also reports which layer answered), while `scrubbed_subprocess_env` strips secret variables from `bash_scoped` and untrusted MCP subprocess environments.
2b. **Credential Slots ([`credentials.py`](credentials.py))**: The list of names the TUI keys screen (`Ctrl+K`) and `/keys` show - built-in slots (OpenRouter, AI-SERVER, Brave, Exa, Google search), `$NAME` placeholders found in `mcp.json`, and anything already in `secrets.json` - with redacted status rows (`configured`, `source`, last-four hint) and `save_credential` / `clear_credential`.
3. **Strategist-Only Capability Gate & SHA-256 Ledger ([`capabilities.py`](capabilities.py), [`ledger.py`](ledger.py))**: Only `Hop 0` Strategist holds `propose_capability`. Every persistent skill, rule, extension, MCP server, or schedule requires full-content human confirmation and records a tamper-evident SHA-256 entry in `<HOTFIX_HOME>/capabilities.jsonl` verified at startup.
4. **Cloned-Repo Project Trust ([`trust.py`](trust.py))**: Untrusted project checkouts cannot mount `.tfc/extensions/` or `.tfc/mcp.json` until explicitly trusted in `<HOTFIX_HOME>/trusted.json`.
