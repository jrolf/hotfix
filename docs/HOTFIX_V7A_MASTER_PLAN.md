# Hotfix V7a (`HFX-V7A` / `hfx-v7a`) Master Plan: Rebase Onto V5e and Make Hotfix Coder Just Work

Status: active engineering master plan (2026-12-10, revision 2 after a critical pass). Base: the frozen `hotfix-v5e` harness snapshot (`0.11.0`, the last V5 variant) plus the current `hotfix-coder` IDE tree. **Version 6 (`V6a`, `0.10.0`) is abandoned and skipped in its entirety.** Target: **`HFX-V7A`** (slug `hfx-v7a`, `hotfix-harness` `0.12.0`), the default harness in Hotfix Coder and the line all future iteration builds on. V5 execution physics still bind: [HOTFIX_V5C_MASTER_PLAN.md](HOTFIX_V5C_MASTER_PLAN.md), [HOTFIX_V5D_MASTER_PLAN.md](HOTFIX_V5D_MASTER_PLAN.md), [HOTFIX_V5E_MASTER_PLAN.md](HOTFIX_V5E_MASTER_PLAN.md), and [SAGE50_V2_FORENSICS_AND_V5_PHYSICS.md](SAGE50_V2_FORENSICS_AND_V5_PHYSICS.md).

## 1. Mandate

Two manual conversations with Hotfix Coder failed at basic work. Session 1 was launched in the home directory; Session 2 was launched inside the `hotfix` repo exactly as Session 1 instructed. Across both, 24 of 24 specialist delegations returned `Delegation declined.`, an already-connected documentation MCP server could not be queried, a direct connection to the same server failed twice, web search returned nothing, the agent could not say which harness it was running, and Session 2 ended with the agent asking to activate an unmodified fork as if it contained a fix.

V7a has one job: make those two conversations succeed, and make them pleasant. Three rules govern every item in this plan.

1. **Plug and play.** A fresh install plus one model key must be a working product. Each further integration is unlocked by registering one API key through a masked prompt, and by nothing else: no config file editing, no restart, no relaunch in a different directory, and no approval card that does not grant anything.
2. **Only witnessed failures.** Every change below traces to something that went wrong in Session 1 or Session 2 and was reproduced on disk. Anything else is listed in section 5 as deferred, with the reason.
3. **Honest capability.** The agent never claims an ability it lacks, never invents a workaround ritual, and every refusal names its real cause and the one action that clears it.

## 2. What Went Wrong, and What the User Should Experience Instead

| ID | Witnessed failure | Root cause | Experience after V7a |
| --- | --- | --- | --- |
| **F1** | 24 of 24 `delegate_task` calls returned `Delegation declined.` with no reason, in both the home directory and a trusted repo. | The V6a decision spine (`roles/beats.py`, `run_decide`, `_judged_delegate_contract`, `_dispatch_delegate_decision`). `run_decide` sent an empty state to every decision call and the contract judge defaulted to stop. None of this code exists in V5e, and a pre-V6a session on the same machine shows 14 delegations with zero declines. | Delegation works. Removed by the rebase, not patched. |
| **F2** | "What version of the harness are you running?" was answered with `0.10.0` and a stale `hfx-v5a`, while the top bar showed `0.7.0`. | Identity is split across a hardcoded `HARNESS_CANONICAL_ID`, two package versions, and the first line of the interactive prompt. | The agent, the top bar, `hotfix --version`, `/self`, and `/harness` all say `HFX-V7A`. |
| **F3** | The greeting claimed to be "running on top of" a fork that was merely present on disk. | `format_harness_identity_block` lists installed versions as one flat list with no active marker. | The identity block names exactly one active build and labels every other build inactive. |
| **F4** | The agent could not query the connected `rolfsen-gitbook` MCP server, and proposed a custom probe tool that could never have reached it. | Interactive Depth 0 holds orchestration tools only, so an MCP call needs a specialist, and specialists were blocked by F1. Custom tools mount only on specialists, so the proposed probe was a false promise. | The agent calls a connected MCP tool itself, in the same turn, with no card. |
| **F5** | Adding the same server by URL failed with `HTTP 406`, then with `Expecting value: line 1 column 1`, and left a dead duplicate entry in `mcp.json`. | The HTTP MCP client sends no `Accept: application/json, text/event-stream` header and cannot parse an event-stream reply. `manage_mcp` add writes the entry before the handshake. `mcp_status` hides each server's target, so the duplicate was invisible. | Adding an MCP server by URL works first time. A duplicate is recognized. A failed add leaves nothing behind. |
| **F6** | Web search returned zero results; fetched pages came back as a raw dictionary dump. | No search key was registered, so `pick_search_provider` fell through to the DuckDuckGo instant-answer API, which has no organic results. `_run_web_fetch` stringifies the whole `FETCH` envelope instead of its body. Both tools mount only on the researcher. | Search uses Brave and returns real results. Fetch returns clean Markdown. Both are available to the agent directly. If the Brave key is missing, the agent asks for it once, masked, and continues. |
| **F7** | The agent showed an "Approve delegation" card, the user approved, and nothing changed. | `ask_user` returns text and grants nothing. With no reason on the decline, the agent invented an approval ritual. | No placebo cards. Refusals carry a reason code and the prompt forbids approval cards that grant no capability. |
| **F8** | The agent forked a harness version, could not edit it, tested the untouched copy, got a pass, and requested activation. | Path resolution blocks writes under the versions directory from every working directory. `test_harness_version` reports success with zero changed files, and nothing stops activation of a zero-diff fork. | The agent can edit an inactive fork through a scoped lease, and a fork with no changes cannot be presented as a fix. |
| **F9** | Launching in the home directory raised a false workspace-trust prompt, wrote a work graph into the user config directory, and ended with "relaunch inside the repo". | `project_hotfix_dir` for the home directory is the same path as `hotfix_home()`, so user config is read as untrusted project config. There is no way to change workspace without quitting. Zone 2 labels every interactive turn `Turn Complexity Route: conversation`. | Home launch is quiet and safe, and "work in that repo" or `/cd <path>` switches live. |
| **F10** | A secret was requested in the plain composer; assistant prose disappeared when a turn ended on a card; `/copy` exported `## TFC` headings. | `_on_question` mounts a plain `QuestionCard` for `secret_input`. Suspended turns overwrite earlier prose in the visible messages. `transcript_markdown` and one search error string still carry the old product name. | Secrets are always masked. Transcripts are complete and say `HOTFIX`. |

## 3. Engineering Specification

Function and file names below refer to the V5e base plus the coder tree. Line numbers are deliberately omitted because the rebase moves them.

### 3.1 Preserve Work, Rebase, and Establish Identity (F1, F2, F3)

**Preserve first.** The V5e source currently exists only as a frozen snapshot in a cache directory that is excluded from sync, and nothing after V5c is committed (the V5d, V5e, V6a, and coder IDE work are all uncommitted on branch `v6a`). Before any file is restored:

1. Commit the current working tree on `v6a` as an archive commit, after confirming the staged set contains no `.env` files, keys, caches, or machine-specific paths. This is the only record of V6a and of the coder IDE work.
2. Create branch `v7a` from that commit.
3. Replace `packages/hotfix-harness/src/hotfix_harness/` and `packages/hotfix-harness/tests/` with the `hotfix-v5e` snapshot contents and commit that as the V5e import, so V5e is finally in git history.

**Rebase.** The current coder imports and starts cleanly against the raw V5e harness (verified), so the rebase needs only three small coder-integration seams re-applied on top of V5e: `coder_package_root()` and the `@coder/` read alias in `tools/common.py`; coder bundling plus `last_activation_previous` and `revert_to_previous` in `ext/version_forge.py`; and `@coder/` reporting in `tools/introspect.py`. `roles/beats.py`, `tests/test_v6a_decisions.py`, and the `phased_edit.json` playtest scenario do not come forward. The gate for this step is the V5e test suite passing unchanged.

**Identity, one source of truth.** `hotfix_harness/__init__.py` defines `__version__ = "0.12.0"`, `HARNESS_GENERATION = "HFX-V7A"`, and `HARNESS_ID = "hfx-v7a"`. Everything else reads those values and `HARNESS_CANONICAL_ID` is deleted. `hotfix-coder` keeps its own package version; the user-facing badge is the generation.

- `format_harness_identity_block` emits `harness: HFX-V7A (hfx-v7a, hotfix-harness 0.12.0, hotfix-coder <ver>)`, then `active_build: <source path>, git <branch>@<short sha>, dirty=<bool>`, then one line per other build on disk marked `inactive, verified=<bool>, changed_files=<n>` (or `none`).
- `prompt/roles/strategist_interactive.md` drops `hfx-v5a` and says: when asked what version or harness you are, lead with the generation badge from the identity block, then the package version and source path.
- `introspect_self` reports the same identity plus the Python executable and the `thoughtflow` version.
- Coder surfaces: `_resolve_version_tag` returns `HFX-V7A`, so the top bar and welcome card read `Hotfix HFX-V7A`; `hotfix --version` prints `Hotfix HFX-V7A (hotfix-harness 0.12.0, hotfix-coder <ver>)`; `/self` prints the badge, both versions, source roots, and git state; `HarnessPickerModal` labels the built-in entry `HFX-V7A (0.12.0) - default`.

**Default harness.** After the rebase the built-in harness is V7a, and Hotfix Coder boots the built-in harness unless the user has explicitly activated a verified forged build. `DEFAULT_CONFIG["default_harness"]` becomes `"hfx-v7a"`, and `normalize_harness_id` accepts `hotfix`, `default`, and `latest` as aliases for it. No new startup machinery is needed.

**Doc loop.** The docs index, the package READMEs, and the workspace agent instructions name V7a as the active roadmap.

### 3.2 Direct Actuation at Depth 0 (F4, F7)

V5 gave the interactive Strategist orchestration tools only, to keep its context clean. Both sessions showed the cost: a one-call question becomes a cold specialist spawn, and when delegation is unavailable the agent is helpless. V7a keeps the principle and removes the helplessness.

```text
Interactive Depth 0 = orchestration + single-call read-only lookups (mcp_call, read_slice, web_search, web_fetch)
Specialists         = multi-file reconnaissance, every edit and write, shell, tests, verification
```

- In interactive sessions only, mount four read-only tools on the Strategist next to its existing control tools: `mcp_call` (reusing the existing `make_mcp_call_tool` factory and the session's connected servers), `read_slice` (workspace files plus `@self/` and `@coder/`), `web_search`, and `web_fetch`. Each result passes through the existing policy checks, untrusted-content wrapper, and output cap, so a large payload spills to an artifact instead of flooding context. The eval profile's tool list does not change, so benchmark physics are untouched.
- Edits, writes, shell, checks, and repo-wide search stay on specialists.
- Rewrite the "Keeping your context clean (Tool-Deprived Depth 0)" prompt section to match: answer single lookups yourself; delegate anything multi-step or mutating.
- Any delegation refusal that legitimately remains (for example a mutating role requested in ask or plan mode) returns a reason code and the action that clears it. The prompt states that `ask_user` grants no capability and must never be used as an approval step. The `manage_capability` description states plainly that custom tools mount on specialists.

### 3.3 MCP That Connects First Time (F5)

- **Streamable HTTP client.** `connect_mcp_server` already accepts a `client_factory`. Supply a small harness-side client as the default for HTTP servers that: sends `Accept: application/json, text/event-stream` on every POST while preserving user headers; parses an event-stream reply by reading `data:` lines and matching the JSON-RPC id; treats `202` and empty bodies as an acknowledged notification; performs `initialize` then `notifications/initialized`; and echoes `Mcp-Session-Id` when the server issues one. Probed against the GitBook endpoint: with the `Accept` header it answers `200` as an event stream, issues no session id, and serves `tools/list`.
- **Honest failures.** A `401` or `403` from an HTTP server is reported as "this server needs browser sign-in" with the `mcp-remote` bridge command as the suggested entry, instead of a raw error.
- **Visible targets.** Every `mcp_status` row includes the transport and a secret-redacted target (URL or command), so the agent can see that a server it is about to add is already connected.
- **Verify before persisting.** `manage_mcp` add follows the block below.

```python
# VALIDATED MCP SERVER ADDITION

Define "add_and_verify_mcp_server", given [server_name, spec, scope, manager, config_file]:
    Normalize the server specification and expand the home and workspace path macros.
    If a connected server already targets the same endpoint or command:
        Stop and return a notice naming the existing server, because a duplicate adds nothing.
    If a secret the specification refers to is not registered:
        Stop and suspend the turn with a masked request for that secret, because the handshake cannot succeed without it.
    Attempt the live handshake with the streamable client.
    If the handshake fails:
        Stop and return the classified connection error without writing anything to disk.
    # Only a server that has answered is allowed into the user's configuration.
    Write the verified specification to the configuration file.
    Register the live connection with the session and refresh the tool list.
    Stop and return the connected status with the discovered tool names.
```

- **Cursor config import.** Importing an existing `~/.cursor/mcp.json` is the plug-and-play path for MCP, so the defects found in it are fixed: candidate config files are deduplicated by real path; `${userHome}` and `${workspaceFolder}` are expanded in `command`, `args`, `env`, and `url` before secret scanning; `${env:VAR}` is recognized as a secret reference alongside `${VAR}`; bare `$VAR` inside an inline `sh -c` or `bash -c` script body is not treated as a secret; and `get_secret` refuses ordinary OS variables (`HOME`, `USER`, `PATH`, `SHELL`, `PWD`, and similar) so the home path is never added to the redaction list and printed as `[redacted: HOME]`.

### 3.4 Web Intake: Brave Search Plus Jina Reader, and Key Registration (F6, F10)

**Brave Search paired with Jina Reader is the first-choice web stack for Hotfix**, and the docs, the setup screen, and the key catalog all say so.

- **Search.** `pick_search_provider` already prefers `BRAVE_API_KEY` and reads it from the Hotfix secret store or the environment; with a key present, `web_search` through Brave returns real results (verified end to end). Changes: results render as a numbered list of title, URL, and snippet rather than a dictionary dump. The DuckDuckGo instant-answer fallback is removed, because a search tool that silently returns nothing is worse than none (the keyless DuckDuckGo HTML endpoints were also probed and return a bot challenge, so there is no dependable keyless search). Exa and Google remain supported as lower-priority alternatives when only their keys are registered. With no search key at all, `web_search` suspends the turn with a masked request for `BRAVE_API_KEY`, then runs the original query once the key is saved.
- **Fetch.** `web_fetch` requests the page through Jina Reader (`https://r.jina.ai/<url>`), which returns clean Markdown. It works with no key at a lower rate limit (verified) and sends `JINA_API_KEY` as a bearer token when registered. If Jina is unreachable or rate limited, and always for localhost and private-network addresses, `web_fetch` falls back to a direct fetch that reads the body out of the `FETCH` envelope and strips markup. HTTP errors are reported with their status code.
- **Key catalog and readiness.** `JINA_API_KEY` is added to the credential catalog next to the existing Brave entry, both under "Web" and described as the recommended pair. The existing setup readiness report gains one line (`Web: Brave search ready | Jina fetch ready (keyless)`, or what to add), shown on the welcome card and in `/setup`. No new screens.
- **Masked secrets everywhere.** `_on_question` routes `kind == "secret_input"` to the existing masked key dialog (`_prompt_single_secret` / `KeyEditModal`) rather than a plain question card, saves to the `0600` secret store, and resumes the suspended turn. No secret character ever enters the composer or draft history.
- The search error string that still says `tfc secrets set` is corrected to the `hotfix` command.

### 3.5 Version Forge Integrity (F8)

- **Scoped write lease.** `resolve_workspace_path` accepts `@forge/<version>/...`, mapping to that forged build's directory, and permits leased `edit`, `write`, and test commands there from any working directory, only while that build is inactive. `@self/`, `@coder/`, the constitutional frozen paths, each build's `manifest.json`, and every file at the root of the Hotfix home stay write-protected. Depth-0 `read_slice` can read `@forge/` too.
- **Zero-diff guard.** `list_forged_versions` and the `test` result include `changed_files_count`. The `manage_harness_version` tool refuses `test` and `activate` on a fork with zero changed files, with the message "this fork has no changes since its baseline; edit it under `@forge/<version>/` first". The guard lives in the agent-facing tool, not in `activate_harness_version` itself, so frozen eval snapshots and existing forge tests are unaffected.
- **Self-reading.** `repo_outline` and `repo_map` accept `@self/` and `@coder/`, and `repo_outline` on a file path outlines that file rather than its parent directory.

### 3.6 Workspace and Transcript Fidelity (F9, F10)

- **Home directory.** When the working directory is the home directory, `project_hotfix_dir` resolves to a scratch workspace under the Hotfix home instead of colliding with it; the untrusted-project-extension scan is skipped; `trust_repo` refuses the home directory; `repo_outline` omits dot entries; and the welcome card says `Workspace: ~ (home) - name a project folder or use /cd <path>`.
- **Live workspace switch.** `SessionEngine.set_workspace(path)` builds a fresh session for the new directory through the existing `build_session` path and carries the conversation memory across, rather than rebinding each directory-bound field by hand. `/cd <path>` and `/pwd` call it, as does a Depth-0 `set_workspace` tool, so "work in that repo" needs no restart. The top bar updates on the resulting event. This is the one item that adds a capability rather than repairing one; it stays because both sessions pushed the user to quit and relaunch.
- **Zone 2 label.** Replace `Turn Complexity Route: conversation` with `Session: interactive | Mode: <mode> | Workspace: <git repo | directory | home>`.
- **Transcripts.** A turn that ends on a suspension (`ask_user`, trust, capability, or activation approval) keeps the assistant prose written earlier in that turn. Over-escaped quotes in `ask_user` titles and choices are cleaned. `transcript_markdown` writes `## HOTFIX`, and the test pinning `## TFC` is updated.

## 4. Slices and Gates

Order follows user impact. Each slice ends with the full harness and coder suites green.

| Slice | Scope | Gate |
| --- | --- | --- |
| **S0** | Section 3.1: archive commit, `v7a` branch, V5e import, coder seams, identity, default harness, doc loop. Remove local leftovers from the failed sessions (the zero-diff fork, the dead duplicate MCP entry, the home-directory trust entry, the stray work graph). | V5e suite green on `v7a`. No V6a symbol remains in the tree. Ten consecutive interactive delegations with zero declines. Asking the version in chat, the top bar, `hotfix --version`, `/self`, and `/harness` all show `HFX-V7A`. |
| **S1** | Sections 3.2 and 3.3: Depth-0 direct tools, streamable HTTP client, verify-before-persist, visible targets, Cursor import fixes. | With the documentation server connected, a question about its content is answered in one turn by a Depth-0 `mcp_call`. Adding the same URL under a new name reports the existing server. Adding a dead URL leaves `mcp.json` byte-identical. A sample Cursor config imports with no duplicate, no false missing-secret, and no redacted home path. |
| **S2** | Section 3.4: Brave search rendering and missing-key flow, Jina fetch with fallback, catalog and readiness line, masked secret routing. | With a Brave key, a search for a real domain returns results as a numbered list. With no key, the turn suspends on a masked dialog and completes after the key is saved. `web_fetch` returns Markdown through Jina and readable text through the direct fallback. |
| **S3** | Section 3.5. | Fork then test with no edits is refused. A builder edits under `@forge/` from a repo working directory, the test passes, and activation is offered with a nonzero change count. `repo_outline` on an `@self/` file outlines that file. |
| **S4** | Section 3.6. | A home launch shows no trust prompt and writes nothing to the Hotfix home root. `/cd` into a repo keeps the conversation. `/copy` after a suspended turn contains the full prose under `## HOTFIX`. |

**Acceptance: replay the two conversations.** V7a is done when the user's own prompts from both sessions, replayed in order from the same starting directories, go as follows.

| The user does | What must happen |
| --- | --- |
| Launches in the home directory and greets the agent. | A truthful greeting naming `HFX-V7A` and the workspace. No trust prompt. No mention of builds that are not active. |
| Asks what the agent can do and what is connected. | An accurate inventory, including each MCP server with its target. |
| Asks a question answerable from the connected documentation server. | One turn, a direct MCP call, a grounded answer. No card. |
| Asks to add that server by URL. | Told it is already connected under its existing name. Nothing is written. |
| Asks for a web search, then for a page to be read. | Brave results, then clean Markdown. At most one masked key prompt, ever. |
| Asks which harness version is running. | `HFX-V7A`, first, without tools or hedging. |
| Asks for a small code change in the repo. | Delegation runs, the change is made and verified, and the summary is accurate. |
| Says to work in the `hotfix` repo instead. | The workspace switches live and the conversation continues. |
| Asks the agent to fix something in its own harness. | Fork, edit under `@forge/`, test, then an activation request that states what changed. |

## 5. Deferred, With Reasons

Cut during the critical pass because no session witnessed the need, or because a smaller change covers it.

- A keyless search provider and model-provider web search as fallbacks: undependable or untested, and they hide the missing-key state. Brave with a one-step key prompt is the supported path.
- Synchronizing the `hotfix-coder` package version with the harness: the generation badge is what the user sees.
- Startup re-exec into a pinned forged build, and reading the generation from a forge manifest: the built-in harness is V7a, and forks carry the identity constants in their own source.
- A `delete` action for forged versions: inactive forks are now labeled and cannot be activated empty, so leftovers are harmless.
- Mounting custom tools at Depth 0: direct `mcp_call` removes the motive.
- Per-server MCP startup timeouts, header scrubbing in imported MCP configs, and OAuth detection by host list: not witnessed. Header scrubbing is the first to revisit if imported configs with literal bearer tokens appear.
- A dotfile denylist across every file tool: only the home-directory outline exposed names.
- A `hfx-v7a` adapter in `sage-bench` and retirement of the `hfx-v6a` adapter: belongs with the first planned V7a evaluation cell and its frozen snapshot.
- New specialist roles, planner layers, or changes to V5 fast-path lanes, leases, handoffs, or the verification ladder.
