# hotfix-harness

Pure-Python multi-agent coding harness built on ThoughtFlow (`0.14.0` / Hotfix `HFX-V7C`). This package has **no** Textual, Rich, or `hotfix-coder` dependency: embed it in your own app, drive it over RPC, or use the `hotfix-harness` headless CLI.

V5c adds frozen Version Forge builds, shape-based lanes A/B/C/T with structured Scout maps and narrowed builder leases, shell recon rewrite + turn economy controls, JSON-guaranteed Completion Critic, failure-typed repair with rollback, and a child process-group memory watchdog.

V5d keeps that spine and adds Cursor-style seams: rich stage handoffs, a verification evidence ladder (including `verifier_blocked`), `verify_recipe` inheritance, an acceptance author that is on outside eval and A/B-gated under SAGE, and a session handoff ledger for longer-horizon continuity. It does not add default roles, depth, or parallel builders.

V7a is V5e plus one identity source. The generation badge (`HFX-V7A`), the slug (`hfx-v7a`), and the package version are declared once in `hotfix_harness/__init__.py`, and the Zone 2 identity block, `introspect_self`, the TUI top bar, `/self`, and `hotfix --version` all read them. The identity block names exactly one active build with its git state and marks every other build on disk inactive. V6a and its decision spine are removed rather than disabled.

V7c (`HFX-V7C`, a sibling of V7b forked from the V7A code) compiles "survey, prune, target" and the acceleration check into the harness instead of the prompt: `find` honors `.gitignore`, prunes vendored clones and caches, and stops at a wall cap with partial results; `grep` matches literals with `-F` automatically and answers broad root searches with counts first; `ls(survey=true)` reports per-child sizes and tags; contracts carry enforced `exclude_paths`; read-only contracts in a mixed batch run as parallel sub-waves; `delegate_task` accepts a `waves` plan; a per-turn search memo answers repeated searches; empty scout handoffs get one re-ask; and scouts and post-green builders get one close notice. See [docs/HOTFIX_V7C_MASTER_PLAN.md](../../docs/HOTFIX_V7C_MASTER_PLAN.md).

V7a S1 then makes MCP and single lookups work directly. The interactive Strategist mounts `read_slice`, `web_search`, `web_fetch`, and `mcp_call` at Depth 0 next to its bounded `repo_outline`, so a one-call question never needs a specialist spawn; the eval profile's tool list is untouched. HTTP MCP servers connect through `StreamableHTTPMCPClient`, a stdlib client that advertises `application/json, text/event-stream`, performs the initialize handshake, echoes `Mcp-Session-Id`, parses both event-stream and plain JSON replies, and turns `401`/`403` into browser-sign-in guidance. `manage_mcp` add verifies the handshake before writing, refuses a duplicate target, and leaves `mcp.json` byte-identical when the handshake fails. Cursor configs import with their `${env:VAR}` and `${userHome}` macros handled and their literal header credentials scrubbed.

Live steering (interactive profile only). A message sent while a turn runs is a steer. When the Strategist is waiting on a tool batch or a `delegate_task` (specialists running on a worker thread), it polls the steering queue every 0.25 s and answers at once with a short side reply, streamed as `message_update` deltas on the `steer` channel and closed by `hotfix_steer_reply {text, decision, steers}`. The reply's decision is `continue` (the specialists finish and their result arrives as usual) or `recall` (only the running specialists are cancelled through a delegation-scoped cancel event, the call returns a `[Recalled]` tool result, and the turn goes on so the Strategist can replan). The exchange is written back as an internal control record before the next model call, so the wire order stays valid and restored transcripts and Undo never count it as a person message. Stop during the side reply aborts the whole turn. The eval profile never listens: tools run inline exactly as before, so SAGE physics are unchanged. Tests: `tests/test_live_steering.py`.

Speech blacklist (`speech.py`). Interactive Hop 0 replies, steer replies, question cards, next-step chips, and saved plans pass through one scanner before they are shown or stored. A token is removed or replaced when a banned spelling occurs inside it, so a longer word that still contains the spelling is out. Fenced code and inline code are copied through. Thinking, specialist lanes, tool arguments, and the eval profile are not scanned, so SAGE prompts stay byte-identical. Tests: `tests/test_speech_blacklist.py`.

Reply language (`SessionEngine.set_language`, `render_language_line`). Interactive sessions accept a language code (`en`, `es-419`, `pt-BR`, `fr`, `de`, `ja`, `zh-Hans`) via `SessionEngine.set_language(code)`, which carries across `set_workspace`. For non-English codes, `render_mode_notice` appends one `Language:` directive in Zone 4 after the personality line and before `REPLY_REMINDER`, leaving Zone 1 and Zone 2 KV-cache prefixes untouched. For `None`, `"en"`, or unknown codes, `render_mode_notice` is byte-identical to default English and `eval` prompts are unchanged.

Top-level exports: `__version__`, `HARNESS_GENERATION`, `HARNESS_ID`, `DEFAULT_CONFIG`, `load_config`, `StrategistSession`, `SessionEngine`, `build_session`.

```bash
pip install hotfix-harness
hotfix-harness --self-check --bare
hotfix-harness -p "summarize AGENTS.md" --profile eval
hotfix-harness --mode rpc
```

See the monorepo [README](../../README.md) and [docs/ARCHITECTURE.md](../../docs/ARCHITECTURE.md).