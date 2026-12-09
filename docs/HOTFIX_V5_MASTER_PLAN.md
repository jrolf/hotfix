# Hotfix V5 (`0.6.0`) Master Architecture and Implementation Plan

## 1. Executive Thesis: Unifying Interactive Intelligence, Parallel Decomposition, Surgical Reconnaissance, and Self-Awareness

Testing `Hotfix 0.5.0a0` (hydrated from `tf-coder-v4c`) across interactive sessions in `Hotfix Coder` / `Hotfix Studio` and the certified `1,750`-trial `SAGE-50 v2` benchmark (see [`SAGE50_V2_FORENSICS_AND_V5_PHYSICS.md`](SAGE50_V2_FORENSICS_AND_V5_PHYSICS.md)) exposes a single unifying truth: **the V4c baseline pays the overhead of a multi-agent harness without harvesting the power of one, while starving its agents of calibrated reconnaissance tools, runtime self-awareness, and working conversational extensibility.**

In [`SAGE50_V2_FORENSICS_AND_V5_PHYSICS.md`](SAGE50_V2_FORENSICS_AND_V5_PHYSICS.md), forensic analysis of `SAGE-50 v2` showed how V4c's coercive eval machinery (`draft_gate` tool stripping, `828k` double token haircut, `45 s` streaming aborts, Zone 1 schema mutation, and a `56%` false-green cold LLM verifier) cost `-9.04` AP on multi-file tasks relative to `pi`. Live interactive testing reveals the deeper architectural half-measures underneath those numbers. Rather than operating as a disciplined 3-level hierarchy (`Strategist -> Architect / Recon Wave -> Parallel Tactical Agents`), the current engine collapses into shallow 1-to-1 delegation with serial tool loops, falls back to uncalibrated `grep` scans when host binaries are missing, locks itself out of reading its own source tree when run in another workspace, cannot fork and test a new version of itself on request, and hits schema gaps or `KeyError` bugs when asked in chat to connect MCP servers or author extensions.

**`Hotfix V5` (`0.6.0`) resolves all four dimensions inside one coherent architecture across `packages/hotfix-harness`, `packages/hotfix-coder`, and `packages/hotfix-studio`:**

1. **True 3-Level Hierarchical and Parallel Delegation (`Level 1 Strategist -> Level 2 Lead/Architect -> Level 3 Tactical Specialists`)**: Strip raw file-browsing tools from the Level 1 Strategist so delegation is structural rather than optional; separate *direct file-mutation rights* from *delegation authority* so Level 2 `architect` agents can lock interface contracts and fan out parallel Level 3 `builder` and `scout` contracts; enable intra-turn concurrent execution for read-only tool batches and multi-call `delegate_task` invocations; and preserve warm KV-cached prefixes inside each bounded specialist spine.
2. **Calibrated Codebase Reconnaissance and CLI Hygiene**: Operationalize the 30-command progressive context acquisition doctrine in [`FILESYSTEM_RECONNAISSANCE_PLAYBOOK.md`](FILESYSTEM_RECONNAISSANCE_PLAYBOOK.md) across four enforcement layers - a self-contained CLI toolchain (`~/.hotfix/bin` with `rg`, `fd`, `ast-grep`, `jq`, `tree`, `universal-ctags`), upgraded native discovery/AST tools (`grep` with literal/files-only/count modes, `ast_search` with pure-Python AST/ctags fallback, and `find`/`ls`/`repo_map` restored to `builder` and `debugger`), a pre-execution `bash_scoped` calibration governor that intercepts uncalibrated `grep -r` / `find /` / megabyte `cat` anti-patterns before execution, and concise progressive-reconnaissance playbooks.
3. **Sovereign Self-Awareness, Horizontal Version Forge, and Live Extensibility**: Inject a compact `<harness_identity>` manifest into Zone 2 so Hotfix always knows its own build ID, monorepo/package source roots, sibling versions, `~/.hotfix` config directories, trust status, and active model; grant read-only dual-root visibility (`@self/...`) into Hotfix's own source code from any user workspace; build a first-class **Version Forge** (`fork_harness_version`, `test_harness_version`, `activate_harness_version`) supporting isolated candidate builds under `~/.hotfix/versions/` or git worktrees with instant `SessionEngine.switch_harness()` hot-swap in TUI and Studio; and repair MCP startup/lazy connection, `manage_mcp`, `manage_capability`, masked secret-slot collection, and `.cursor`/`.claude` config importing so every extension flow works conversationally.
4. **Unified Execution Physics (Zero Coercive Regression)**: Carry forward all verified runtime fixes from the `SAGE-50 v2` audit - byte-frozen Zone 1 tool schemas per agent (`>= 90%` KV cache hit rate), deleted `draft_gate` tool hiding, single `0.96` token finish ceiling (`960k` of `1M`) with reserved `12%` token + wall repair budget, `150 s` streaming stall guard with Turn-1 concise step sizing, and a fast deterministic-plus-1-call fresh-context completion critic.

---

## 2. Forensic Code Audit of the `0.5.0a0` (`V4c`) Baseline: Exact Mechanical Root Causes

Every behavioral flaw observed in `tf-coder-v4c` / `Hotfix 0.5.0a0` traces directly to specific code paths in [`packages/hotfix-harness/src/hotfix_harness/`](../packages/hotfix-harness/src/hotfix_harness) and `thoughtflow.AGENT`:

| Observed Failure | Exact File in `packages/hotfix-harness/src/hotfix_harness/` | Concrete Mechanical Root Cause |
|---|---|---|
| **1a. Interactive Strategist does raw reading itself, then dumps everything to 1 `builder`** | `roles/strategist.py`; `prompt/roles/strategist_interactive.md` | V4b re-empowered the interactive Depth 0 Strategist with five direct read tools (`read_slice`, `grep`, `find`, `ls`, `repo_map`) and instructed: *"A change to files: delegate one `builder` contract with `verified_workflow=true`."* |
| **1b. `verified_workflow=true` silently breaks if `> 1` contract is delegated** | `roles/strategist.py` | `if verified_workflow and len(items) == 1:` gates `run_verified_build_workflow` to single-item arrays. Passing `2+` decomposed contracts silently bypasses verified build orchestration. |
| **1c. Second-stage `Strategist -> Architect -> Builders` is hard-rejected** | `roles/gateway.py`; `prompt/agents_builtin/architect.md` | `architect` has `mutating: false` and `allowed_subdelegations: [scout, researcher]`. Even if `"builder"` is added, `gateway.py` enforces `if parent_hop > 0 and not parent_mutating and child_mutating: return rejected_envelope("Privilege escalation denied")`, forbidding any non-editing lead (`architect`) from spawning tactical `builder` agents. |
| **1d. Depth-1 sub-delegation schema is blank and lacks `worktree_parallel`** | `roles/gateway.py` | `make_subdelegate_tool` sets `assignments.items = {"type": "object"}` with zero property definitions (hiding `task_id`, `role`, `objective`, `allowed_paths`, `locked_contracts` from Depth-1 LLMs), omits `"worktree_parallel"` from `concurrency`, and runs mutating sub-contracts strictly sequentially without `WorktreeManager`. |
| **1e. Zero intra-turn parallel observations or parallel multi-call delegation** | `thoughtflow.AGENT._process_calls` / `roles/mmu_agent.py`; `prompt/roles/strategist.md` | `AGENT._process_calls` executes multiple `tool_calls` emitted in a single assistant turn in a blocking `for` loop, while `strategist.md` tells the model to fan out parallel `scout`s *only* when reading `20+` files. |
| **1f. Eval fast-path skips `Strategist` entirely on almost all tasks** | `roles/strategist.py` | `classify_turn_routing` defaults to `single_specialist` unless the prompt contains literal phrases like `"four files"` or `"multi-module refactor"`. |
| **2a. `builder` and `debugger` drop into raw `bash` for basic path discovery** | `tools/__init__.py` | `builder` gets only `[read_slice, edit, write, bash_scoped, grep]` and `debugger` gets `[read_slice, edit, bash_scoped, grep, search_artifact]`. Neither has `find`, `ls`, `repo_map`, or AST search. |
| **2b. Built-in `grep` falls back to uncalibrated `grep -rnE` across `.venv`/`.git` when `rg` is off `PATH`** | `tools/search.py` | When `shutil.which("rg")` is `None`, `search.py` runs `grep -rnE -- <pattern> .` with **zero `--exclude-dir` flags**, scanning `.venv`, `node_modules`, and `.git`. |
| **2c. `grep` lacks `-F`, `-l`, `-c`, `-i`, `-C` and zero AST search exists** | `tools/search.py`; `index/symbols.py` | `grep` treats every pattern as regex (`foo(bar)` breaks or mismatches), always dumps content lines instead of candidate file lists (`-l`), and provides no `ast-grep` or multi-language symbol query tool. |
| **2d. `bash_scoped` has zero pre-flight command calibration guardrails** | `tools/bash_scoped.py`; `prompt/skills_builtin/scout/SKILL.md` | `bash_scoped` allows `grep -r /`, unpruned `find ~`, unbounded `cat` on megabyte files, and raw text grep on JSON. |
| **3a. Zero self-location / identity in Zone 2 + workspace path jail blocks reading own code** | `roles/strategist.py`; `tools/common.py` | Zone 2 injects only `Workspace Root: <cwd>`, omitting `engine_root`, build version, sibling versions, `~/.hotfix`, active model, and repo trust. Meanwhile, `resolve_workspace_path` raises `ToolError("escapes workspace root")` whenever `cwd != engine_root`. |
| **3b. Ring-2 self-evolution is dead code and cannot create/test sibling versions** | `ext/evolution.py`; `prompt/agents_builtin/evolver.md`; `roles/strategist.py` | `create_shadow_worktree` / `promote_shadow_worktree` have zero callers, `evolver` is `dormant: true`, and `evolution.py` mutates the live repo in-place rather than cloning/testing/switching isolated candidate builds. |
| **3c. MCP startup `KeyError: 'tools'`, broken `propose_capability` schema, and researcher quarantine** | `cli.py` / `__main__.py`; `tools/mcp_router.py`; `roles/strategist.py`; `ext/capabilities.py`; `roles/gateway.py` | `load_all_mcp_specs()` returns raw unconnected dicts and `connect_mcp_server()` is never called at startup (`KeyError: 'tools'`); `propose_capability` omits required fields from its JSON schema; `CAPABILITY_KINDS` omits `"mcp"`; and `gateway.py` hides MCP servers from every role except `researcher`. |

---

## 3. Pillar 1 Master Plan: True 3-Level Hierarchical and Parallel Delegation

### 3.1 The Strict 3-Level Delegation Topology (Never Exceeding 3 Agent Levels)

Setting `max_delegation_hops = 3` previously allowed chains of **four** agent levels (`Hop 0 -> Hop 1 -> Hop 2 -> Hop 3`). In `Hotfix V5`, `max_agent_levels = 3` (`max_delegation_depth = 2`, indexed `Depth 0`, `Depth 1`, `Depth 2`), strictly capping every call tree at three levels while unlocking second-stage decomposition and fan-out:

```text
Level 1 (Depth 0): Central Strategist (Thin Orchestrator & User Liaison)
  |
  +--> Mode A (Parallel Recon Wave):  [Scout 1 || Scout 2 || Researcher] (Level 2 Leaves)
  |
  +--> Mode B (Direct Tactical Unit): [Builder] or [Debugger] (Level 2 Leaf for 1-2 file surgical scope)
  |
  +--> Mode C (2-Stage Architecture): [Architect / Tech Lead] (Level 2 Coordinator)
                                         |
                                         +--> Locks interface contract (write_contract)
                                         +--> [Scout A || Scout B] (Level 3 Leaf Recon, parallel)
                                         +--> [Builder 1 (worktree A) || Builder 2 (worktree B) || Builder 3 (worktree C)] (Level 3 Tactical Coders, parallel)
                                         +--> Deterministic Post-Merge Check + 1-Call Fresh Completion Critic
```

### 3.2 Re-Enforcing Structural Tool Deprivation on the Level 1 Strategist

A supervisor given cheap direct read tools drifts into serial self-exploration followed by a monolithic handoff. `Hotfix V5` restores **Structural Tool Deprivation** at `Depth 0` while keeping Turn-1 latency fast:

- **Remove raw workspace file/search tools from `Depth 0` Strategist**: Remove `read_slice`, `grep`, `find`, and `ls` from `_build_interactive_read_tools` in `hotfix_harness/roles/strategist.py`.
- **Equip `Depth 0` Strategist strictly with high-leverage control, introspection, and extensibility tools**:
  1. `delegate_task` (supports parallel recon arrays, single tactical builder, or `architect` 2-stage orchestration; multiple `delegate_task` calls in a single assistant turn automatically coalesce into one parallel dispatch wave).
  2. `repo_outline` (lightweight cached top-level directory + symbol count digest under `1,500` tokens so the Strategist can partition subsystems cleanly without reading source bodies).
  3. `inspect_artifact` (reads compact summaries/verdicts of specialist runs and locked interface contracts).
  4. `introspect_self` (answering harness location, version, config, model, and extension state directly in 0 subagent hops, plus `@self/` delegation when deep source reading is requested).
  5. `manage_mcp`, `manage_capability`, `manage_workspace_trust`, and `manage_harness_version` (conversational MCP, skills, rules, agents, tools, `.cursor`/`.claude` import, and Version Forge forking/testing).
  6. `ask_user` and `update_plan` (interactive alignment and visible task-graph tracking in both `Hotfix Coder` and `Hotfix Studio`).

### 3.3 Separating Mutation Tools from Delegation Authority (`Architect -> Parallel Tactical Builders`)

`Hotfix V5` replaces `gateway.py`'s conflated `parent_mutating` check with two orthogonal attributes in agent metadata and `AdmissionGateway`:

- `direct_mutation` (`bool`): Whether this agent personally holds `edit`/`write`/mutating `bash_scoped` tools.
- `delegation_authority` (`"none" | "readonly" | "tactical_mutating"`): What kinds of child contracts this agent is authorized to dispatch within its own `allowed_paths` envelope.

Under this lattice:

- **`strategist` (`Depth 0`)**: `direct_mutation = False`, `delegation_authority = "tactical_mutating"`, `allowed_subdelegations = ["scout", "researcher", "architect", "builder", "debugger"]`.
- **`architect` (`Depth 1`)**: `direct_mutation = False` (`read_slice`, `grep`, `ast_search`, `find`, `ls`, `repo_map`, `write_contract`, `delegate_task`), `delegation_authority = "tactical_mutating"`, `allowed_subdelegations = ["scout", "researcher", "builder", "debugger"]`.
- **`scout` / `researcher` (`Depth 1` or `Depth 2`)**: `direct_mutation = False`, `delegation_authority = "readonly"` at `Depth 1` and `"none"` at `Depth 2`.
- **`builder` / `debugger` (`Depth 1` or `Depth 2`)**: `direct_mutation = True`, `delegation_authority = "readonly"` at `Depth 1` (a `Depth 1` builder may dispatch parallel `Depth 2` leaf `scout`s to trace callers across sibling packages without polluting its own context) and `"none"` at `Depth 2`.

**Path-Narrowing Invariant**: When `architect` at `Depth 1` spawns three `Depth 2` `builder` contracts, `AdmissionGateway` verifies that (a) `child_depth <= 2`, (b) `architect.delegation_authority == "tactical_mutating"`, (c) each child's `allowed_paths` is a **strict subset** of `architect`'s `allowed_paths`, and (d) when `concurrency == "parallel"` or `"worktree_parallel"`, sibling `builder` `allowed_paths` are **pairwise path-disjoint**.

### 3.4 Fixing Depth-1 Sub-Delegation Schema and Worktree Plumbing

In `hotfix_harness/roles/gateway.py`:

1. **Share `CONTRACT_ITEM_JSON_SCHEMA` across `Depth 0` and `Depth 1`**: Expose `task_id`, `role`, `objective`, `allowed_paths`, `context_refs`, `locked_contracts`, `acceptance_checks`, and `expected_output` identically in `make_subdelegate_tool`.
2. **Pass `WorktreeManager` into `AdmissionGateway`**: Enable `parallel_write_worktrees = True` by default inside Git repositories so both `Depth 0` `Strategist` and `Depth 1` `Architect` can invoke `run_parallel_builders` across isolated `.hotfix/worktrees/<session>/<task_id>` sandboxes.
3. **Support Multi-Contract `verified_workflow=true`**: Upgrade `strategist.py` so multi-contract DAGs and `architect`-led parallel builder waves run through unified post-merge deterministic verification + the 1-call fresh-context completion critic.

### 3.5 Three Tiers of True Parallelism (Ending Serial Execution)

1. **Tier 1 - Intra-Turn Parallel Read/Probe Batching (`MMUAgent._process_calls`)**:
   - Declare `concurrent_safe = True` on every read-only/idempotent `TOOL` (`read_slice`, `grep`, `ast_search`, `find`, `ls`, `repo_map`, `web_fetch`, `search_artifact`, `introspect_self`, read-only MCP tools).
   - Partition consecutive `concurrent_safe` calls that pass policy/budget pre-checks and execute them concurrently via `ThreadPoolExecutor(max_workers=min(8, len(batch)))`, writing `tool` result messages to `MEMORY` in deterministic call-index order so replay and prefix caches stay 100% deterministic.
2. **Tier 2 - Multi-Call and Array-Call Parallel Specialist Fan-Out (`Strategist` & `Architect`)**:
   - Detect when an assistant turn contains `>= 2` `delegate_task` calls, coalesce their `assignments` into a single `AdmissionGateway.dispatch_contracts(..., concurrency="auto")` wave, execute read-only specialists in parallel threads (`max_parallel_scouts = 6`) and disjoint-path mutating specialists via `WorktreeManager` (`max_parallel_builders = 4`), and split per-call envelopes back to their respective `tool_call_id`s.
3. **Tier 3 - Coupling-Aware Topology Selection (Preserving `SAGE-50-V1` KV-Cache Physics)**:
   - **Single-slice / tightly coupled 1-2 file task**: Thin `Strategist` (or direct eval spine) dispatches one warm `Builder` spine (`91%+` KV cache, parallel intra-turn `grep`/`read_slice` batches, inline `< 10 s` deterministic + 1-call completion critic).
   - **Broad reconnaissance / unfamiliar repo question**: `Strategist` fans out `2-5` parallel `Scout`s across subsystems (`Mode A`).
   - **Multi-subsystem / multi-goal engineering task (`>= 3` subsystems or coupled interface + disjoint implementations)**: `Strategist` dispatches `Architect` (`Level 2`) -> locked interface contract -> parallel `Level 3` worktree `Builder`s (`Mode C`) -> unified post-merge critic.

```python
# HOTFIX V5 THREE-LEVEL ADAPTIVE AND PARALLEL DELEGATION ENGINE

Define "execute_strategist_turn", given [session, user_message]:
    Where session holds the Level 1 Strategist memory, the AdmissionGateway, the WorktreeManager, and the live ExtensionRegistry.

    Append user_message to the Level 1 Strategist memory alongside the compact Zone 2 harness identity and workspace outline.
    Run the Level 1 Strategist loop with byte-frozen orchestration, introspection, and extension tools and zero direct file-reading or editing tools.

    # Coalesce multiple tool calls in a single assistant turn so parallel observations and parallel subagent waves run concurrently.
    When the Strategist emits a batch of tool calls in one turn:
        If the batch contains multiple delegation calls:
            Merge their contract lists into one unified dispatch wave while preserving each original call identifier.
            Dispatch the unified wave through "dispatch_contract_wave".
        Otherwise, if all tool calls in the batch are marked concurrent-safe:
            Execute all calls concurrently in a bounded worker pool and record results in deterministic call order.
        Otherwise:
            Execute the tool calls sequentially under policy and budget governance.

    Return the Strategist's synthesized response and updated session telemetry.

Define "dispatch_contract_wave", given [gateway, parent_depth, parent_role, parent_allowed_paths, contracts, concurrency_mode]:
    # Enforce the hard three-level ceiling: Depth 0 is Strategist, Depth 1 is Lead or Specialist, Depth 2 is Tactical Leaf.
    For each contract in contracts:
        Set child_depth to parent_depth plus one.
        If child_depth is greater than two:
            Stop with a max-three-levels-exceeded rejection envelope.
        Verify that parent_role holds delegation authority for the requested child role.
        Verify that the child's allowed paths form a strict subset of parent_allowed_paths.

    If every contract in contracts targets a read-only specialist role:
        Execute all contracts concurrently across worker threads up to the parallel scout limit.
        Return all structured specialist envelopes in contract order.

    If contracts contain two or more mutating builder contracts with pairwise disjoint allowed paths and git worktrees are available:
        Create an isolated git worktree per builder contract from the current workspace state.
        Execute all tactical builders concurrently in their isolated worktrees with byte-frozen tool schemas and intra-turn parallel read batching.
        Verify that every worktree diff stays strictly inside its leased allowed paths and contains zero untracked scratch artifacts.
        Merge all verified diffs back into the primary workspace in deterministic contract order.
        Run deterministic post-merge checks and the single-call fresh-context completion critic.
        If post-merge verification fails:
            Route the exact failure output back into warm repair on the responsible builder or roll back cleanly.
        Return the merged verification and builder envelopes.

    Otherwise:
        Execute each contract sequentially through the warm verified specialist workflow and return the collected envelopes.
```

---

## 4. Pillar 2 Master Plan: Calibrated Codebase Reconnaissance and Surgical CLI Execution

### 4.1 Layer 1: Self-Contained Reconnaissance Toolchain (`~/.hotfix/bin`) and Startup Capability Manifest

1. **Provision and Bundle Modern Recon Binaries (`hotfix doctor --bootstrap-cli` / `hotfix_harness/tools/toolchain.py`)**:
   - Resolve and link or provision into `~/.hotfix/bin` (prepended automatically to `bash_scoped`'s `PATH`) the fast CLI binaries from [`FILESYSTEM_RECONNAISSANCE_PLAYBOOK.md`](FILESYSTEM_RECONNAISSANCE_PLAYBOOK.md): **`rg` (`ripgrep`), `fd`, `ast-grep`, `jq`, `tree`, and `universal-ctags`**, plus pure-Python `ast` + symbol index fallback so structural search works even inside offline `SAGE-50-V1` Docker containers.
2. **Zero-Guessing Host CLI Availability Header in Zone 2**:
   - Probe `PATH` once at session start (`0` LLM tokens) and inject one deterministic capability line into Zone 2:
     `Recon CLI Available: rg=yes, fd=yes, ast-grep=yes, ctags=universal, jq=yes, tree=yes`.

### 4.2 Layer 2: Upgraded First-Class Reconnaissance and Structural Search Tools

1. **Restore `find`, `ls`, `repo_map`, and `ast_search` to `builder` and `debugger` (`hotfix_harness/tools/__init__.py`)**:
   - Give `scout`, `architect`, `builder`, and `debugger` the complete frozen discovery set (`ls`, `find`, `grep`, `ast_search`, `repo_map`, `read_slice`) so builders never drop into raw `bash` just to find files.
2. **Upgrade `grep` (`hotfix_harness/tools/search.py`) for Coarse-to-Fine Progressive Search**:
   - Add `mode` (`"files_only"` / `"count"` / `"content"`), `fixed_strings` (`-F`), `case_insensitive` (`-i`), `context_lines` (`-C`, capped at `5`), `file_glob`, `exclude_glob`, and `max_hits`.
   - Fix the `rg`-missing fallback permanently: pass `--max-columns=240 --max-columns-preview` to `rg`, prefer `git grep -nI` inside Git repos when `rg` is absent, and otherwise enforce `--binary-files=without-match --exclude-dir=.git --exclude-dir=.venv --exclude-dir=venv --exclude-dir=node_modules --exclude-dir=__pycache__ --exclude-dir=dist --exclude-dir=build --exclude-dir=.hotfix --exclude-dir=.tfc` on `grep`.
3. **Add `ast_search` (`hotfix_harness/tools/ast_search.py`) for Syntactic and Symbol-Aware Reconnaissance**:
   - Wraps `ast-grep` (`--json=stream`) when installed, with pure-Python `ast` + `index/symbols.py` + Universal `ctags` fallback when offline (`pattern` mode and `symbol` mode for definitions, references, callers, exports).
4. **Structured JSON/JSONL Schema Preview in `read_slice`**:
   - When `read_slice` targets `.json` / `.jsonl` files over `50 KB` without explicit narrow line bounds, include a structural schema header (top-level keys, record count, sample item keys) steering agents to `jq` queries rather than raw dumps.

### 4.3 Layer 3: Pre-Execution `bash_scoped` Calibration Governor

In `hotfix_harness/tools/bash_scoped.py`, add deterministic pre-flight validation (`calibrate_bash_command(command, cwd, allowed_roots)`):

| Uncalibrated Shell Anti-Pattern | Pre-Execution Governor Action |
|---|---|
| **Machine-wide or parent-escaping search** (`grep ... /`, `find /`, `find ~`, `rg ... ..` outside workspace + `@self`) | **Block (`0 ms`)** with actionable scope redirect to workspace or `@self`, or `find` / `grep(mode='files_only')`. |
| **Bare recursive `grep -r` / `grep -rn` without `--exclude-dir`** | **Reject (`0 ms`)** on `.` with redirect to the calibrated `grep` tool (`rg`-backed, `.gitignore`-aware) or explicit exclusions. |
| **Unpruned `find .` dumping `.git` / `.venv` / `node_modules`** | **Reject on root `.` without prune/depth**: redirect to `find` tool or `-maxdepth` / `-prune`. |
| **Unbounded `cat <huge_file>` (`> 64 KB` or `> 400` lines) or binary `cat`** | **Block (`0 ms`)** by statting target file first: return byte size, line count, and file type, steering to `read_slice(path, start_line, end_line)` or `jq 'keys'`. |
| **In-place blind regex mutation (`sed -i`, `perl -pi`) on source code** | **Gate**: steer single/few-file edits to the verified `edit` tool; reserve scripted transforms for verified bulk refactors. |
| **Streaming runaway output flood (`> 256 KB` stdout before timeout)** | **Live pipe byte-cap (`256 KB`) + early SIGTERM** in `< 0.5 s`. |

### 4.4 Layer 4: Progressive Context Acquisition Skill (`filesystem-reconnaissance`)

Expose [`FILESYSTEM_RECONNAISSANCE_PLAYBOOK.md`](FILESYSTEM_RECONNAISSANCE_PLAYBOOK.md) via `skill_loader` while embedding a compact 12-line Constitutional Reconnaissance Protocol into `scout`, `architect`, `builder`, and `debugger`: orient shallowly -> narrow candidate files (`grep(mode="files_only", fixed_strings=True)`) -> locate structural definitions & callers (`ast_search` / `grep(mode="content")`) -> read enclosing definitions (`read_slice`) -> verify cross-file callers, exports, and tests before editing.

---

## 5. Pillar 3 Master Plan: Self-Awareness, Version Forge, and Conversational Extensibility

### 5.1 Runtime Self-Awareness and Dual-Root Self-Introspection (`@self`)

1. **Always-On `<harness_identity>` Block in Zone 2 (`hotfix_harness/roles/strategist.py`)**:
   - Inject a deterministic, cache-stable `<harness_identity>` manifest (~180 tokens) into Zone 2:
     - **Identity & Version**: `hotfix` (`0.6.0`), active profile (`interactive` / `eval`), active mode (`tui` / `studio` / `rpc` / `headless`), session ID.
     - **Filesystem Coordinates**: `user_workspace_cwd`, `repo_trusted`, `hotfix_engine_root` (`@self`: `packages/hotfix-harness` or monorepo root), `sibling_harness_versions` (discovered from `~/.hotfix/versions/` and workspace builds), `global_config_home` (`~/.hotfix`), and `project_config_dir` (`<cwd>/.hotfix`).
     - **Active Model & Capability Wiring**: `provider:model`, `thinking_level`, active rules/skills/agents/tools counts, and live MCP server status summary.
2. **First-Class `introspect_self` Tool + `@self/` Read-Only Path Namespace (`hotfix_harness/tools/common.py`)**:
   - Add `introspect_self(section="all"|"identity"|"architecture"|"mcp"|"extensions"|"versions"|"config")` on the Strategist (never exposing secret values).
   - Upgrade `resolve_workspace_path` with `allow_self_read=True` on read-only tools (`read_slice`, `grep`, `ast_search`, `find`, `ls`, `repo_map`) so `@self/...` and non-secret `~/.hotfix/{mcp.json,settings.json,policy.json,hooks.json,skills,agents,rules,tools}` are readable from any `cwd` while `~/.hotfix/secrets.json` and `.env` remain unconditionally blocked and all mutating tools stay strictly jailed to the active workspace (or an explicitly approved Version Forge candidate root).

### 5.2 Self-Replication and Sandboxed Version Testing ("The Version Forge")

Replace `ext/evolution.py`'s dead in-place stubs with `hotfix_harness/ext/version_forge.py`, integrated with `SessionEngine.switch_harness()` across both `Hotfix Coder` (`/harness <version>`) and `Hotfix Studio`:

1. **`fork_harness_version(new_version, base_version="self", summary="")`**:
   - Validates `new_version` slug (e.g. `"v5b"`, `"0.6.1-exp"`) and destination `~/.hotfix/versions/hotfix-<new_version>` (refusing overwrite without `ask_user` confirmation).
   - Requests human approval via interactive `ask_user` confirmation card (`Approve Fork` / `Cancel`).
   - Clones tracked monorepo source (`packages/hotfix-harness`, `packages/hotfix-coder`, `packages/hotfix-studio`, `pyproject.toml`), records parent git SHA provenance, stamps the candidate version identifier, and provisions an isolated Python 3.12 `.venv` (`uv venv` + offline editable install).
2. **Scoped Multi-Agent Editing on the Candidate Version**:
   - Dispatches `architect` + parallel `builder`s scoped to the candidate version directory while the currently executing `hotfix` process remains 100% untouched in memory and on disk, enforcing `CONSTITUTIONAL_FROZEN_PATHS` (`policy.py`, `sovereignty/credentials.py`) unless explicitly approved.
3. **`test_harness_version(version, test_prompt="", test_cwd="", run_unit_tests=True)`**:
   - Runs candidate `hotfix --self-check --bare`, runs the 3-package `unittest` + import-boundary suite, and when `test_prompt` is provided, runs a headless trial inside a disposable git worktree of `test_cwd`, returning the candidate's response, delegation graph, tool calls, token usage, and diff summary.
4. **`activate_harness_version(version)`**:
   - Triggers `SessionEngine.switch_harness(version)` in `rpc_server.py` / TUI / Studio, hot-swapping the active session into the verified candidate version while keeping `/harness <prior_version>` one command away as instant rollback.

```python
# HOTFIX V5 HORIZONTAL VERSION FORGE AND LIVE SELF-TESTING FLOW

Define "create_and_test_new_harness_version", given [session, target_version, requested_changes, smoke_prompt]:
    Where session is the active StrategistSession running from the current engine_root.
    Where target_version is the requested sibling identifier such as "v5b".

    # Never mutate the currently executing harness binary in place; fork an isolated sibling candidate under HOTFIX_HOME/versions first.
    Resolve candidate_root under the Hotfix versions directory for target_version.
    If candidate_root already exists:
        Ask the user whether to reuse the existing candidate directory or pick a fresh version name.
    Otherwise:
        Request user confirmation to fork the current monorepo source into candidate_root.
        Clone tracked source packages into candidate_root while excluding virtualenvs, caches, traces, and temporary worktrees.
        Stamp the new build identifier in package metadata and provision an isolated Python 3.12 virtualenv with editable local links.

    # Delegate architectural design and surgical implementation against candidate_root using the normal 3-level hierarchy.
    Dispatch an Architect or tactical Builder wave scoped to candidate_root to implement requested_changes while enforcing constitutional safety guards.

    # Prove the new version boots, passes its test suite, and handles a real prompt before offering a live session switch.
    Run the candidate launcher self-check in bare mode inside candidate_root.
    Run the candidate 3-package unit and import-boundary test suites and collect structured pass and failure counts.
    If checks or unit tests fail:
        Route the exact failure trace back to a tactical repair Builder scoped to candidate_root until green.
    If smoke_prompt is provided:
        Create a disposable git worktree of the test workspace and invoke the candidate launcher headlessly on smoke_prompt.
        Record the candidate's response, delegation graph, tool calls, latency, and diff summary.

    Present the verification report and smoke-test transcript to the user and offer a one-click live session switch into target_version.
    Stop with a candidate-version-ready terminal reason.
```

### 5.3 Conversational Extensibility and End-to-End MCP Integration

1. **Stateful `MCPConnectionManager` (`hotfix_harness/tools/mcp_router.py`)**:
   - Connect configured MCP servers lazily or in background startup threads with per-server `10 s` timeouts and structured health status (`"connected" | "missing_secret" | "auth_failed" | "unreachable"`), eliminating `KeyError: 'tools'`.
   - Expose MCP tools across `researcher`, `scout`, `builder`, and custom specialists declaring `mcp`, plus `mcp_status` / `mcp_search_tools` on the Strategist.
2. **Typed Conversational Extension Tools (`manage_mcp`, `manage_capability`, `manage_workspace_trust`)**:
   - **`manage_mcp`**: `list | discover_external | add | remove | test_connect | reconnect`, scanning `~/.cursor/mcp.json`, `<cwd>/.cursor/mcp.json`, `~/.claude.json`, and `<cwd>/.claude/mcp.json` via `ext/importer.py`, collecting missing secrets via masked UI input straight into `0600` `~/.hotfix/secrets.json` (zero plaintext secrets in chat or `MEMORY`), and hot-connecting live.
   - **`manage_capability`**: Full JSON schema covering `kind in ("skill", "rule", "agent", "tool", "hook", "policy")`, interactive `ask_user` preview card (`Approve & Hot-Reload` / `Revise` / `Cancel`), and instant live registry reload.
   - **`manage_workspace_trust`**: Transparent `status | request_trust` flow whenever `<cwd>/.hotfix/` extensions exist in an untrusted workspace.

---

## 6. Pillar 4: Unified Execution Physics (Interactive + `SAGE-50-V1` Benchmark Coherence)

Full empirical proof lives in [`SAGE50_V2_FORENSICS_AND_V5_PHYSICS.md`](SAGE50_V2_FORENSICS_AND_V5_PHYSICS.md):

1. **Byte-Frozen Zone 1 Tool Schemas Per Specialist (`>= 90%` KV Cache Hit Rate)**: Delete `draft_gate.py`'s `filter_tool_schemas` (`lock` / `forced` modes) completely; raise `per_agent_context_cap_tokens` from `64,000` to `128,000` with high-watermark batch compaction only at `85%`.
2. **Unified `0.96` Token Ceiling + Dual-Axis (`12%` Wall + `12%` Token) Verification Reservation**: Eliminate the `0.90 x 0.92 = 828k` double haircut (`+132,000` tokens reclaimed per `1M` trial), reserve `12%` of both wall seconds and tokens for pre-stop verification and warm repair (`0` dead `0.0 s` repairs), and route all internal `THOUGHT` / critic calls through `_MMUChatProxy`.
3. **Proactive Step Sizing (`max_tokens = 10240`) + `150 s` Stall Watchdog**: Replace `call_ceiling_draft_s = 45.0` with a `150 s` hung-stream watchdog, preserve partial streamed reasoning on timeout, and never downgrade `reasoning_effort = "low"` on mathematical, scientific, or algorithmic tasks (`scicode`, `livecodebench`).
4. **Cross-File Impact Closure + Pre-Exit Scratch Hygiene + `tb_exec` Container Routing**: Require `ast_search`/`grep` caller-and-export verification when module interfaces change, flag/clean untracked scratch files (`git status --porcelain`) before exit, and enforce `./tb_exec` when `terminal_bench` wrappers exist.
5. **Fast Environment-Aware Deterministic Gate + 1-Call Fresh-Context Completion Critic**: Retire V4c's slow `114 s` cold multi-turn Tier-2 LLM `verifier` (`56%` false-green rate, `partial` loop-break bug), probe host test/import capability upfront (`0` LLM tokens, zero `400 s` `setup.py build_ext` loops), run Tier-1 deterministic checks, and run **one** tool-less structured fresh-context critic call over `(verbatim task, git diff, check output)` feeding actionable fixes straight into warm `Builder` memory.

---

## 7. Phased Implementation Roadmap and Validation Protocol in `jrolf/hotfix`

| Slice | Target Modules in `packages/hotfix-*` | Concrete Deliverables & Acceptance Tests |
|---|---|---|
| **Slice 1: Execution Physics & Intra-Turn Parallelism** | `hotfix_harness/mmu/` & `roles/mmu_agent.py`, `config.py`, `llm_factory.py`, `roles/stage_clock.py`, `roles/draft_gate.py` | Concurrent execution of `concurrent_safe` tool batches + coalesced multi-call `delegate_task` waves in `_process_calls`; byte-frozen Zone 1 schemas; `128k` context cap; `0.96` token margin + `12%` dual-clock repair reservation; `150 s` stall guard; environment-aware Tier-1 checks + 1-call fresh Completion Critic (fixing `partial` bug). |
| **Slice 2: True 3-Level Delegation & Parallel Worktrees** | `hotfix_harness/roles/strategist.py`, `roles/gateway.py`, `graph/worktree.py`, `prompt/roles/strategist*.md`, `prompt/agents_builtin/architect.md` | Strip raw `read_slice`/`grep`/`find`/`ls` from `Depth 0` Strategist; add `repo_outline`; separate `direct_mutation` from `delegation_authority` so `Depth 1` `architect` spawns parallel `Depth 2` `builder`s & `scout`s; cap depth strictly at `3` levels (`Depth 0..2`); share typed `CONTRACT_ITEM_JSON_SCHEMA`; wire `WorktreeManager` into `AdmissionGateway` + multi-item `verified_workflow`. |
| **Slice 3: Calibrated Reconnaissance & CLI Toolchain** | `hotfix_harness/tools/toolchain.py`, `tools/search.py`, `tools/ast_search.py`, `tools/bash_scoped.py`, `tools/__init__.py`, `prompt/skills_builtin/` | Provision `rg`, `fd`, `ast-grep`, `jq`, `tree`, `universal-ctags` into `~/.hotfix/bin` + pure-Python AST/symbol fallback; fix `search.py` `grep -rnE` `.venv` bug and add `mode="files_only"|"count"|"content"`, `fixed_strings`, `case_insensitive`, `context_lines`; add `ast_search`; restore `find`/`ls`/`repo_map`/`ast_search` to `builder` & `debugger`; add pre-flight `bash_scoped` calibration governor. |
| **Slice 4: Self-Awareness, `@self` Introspection, & Version Forge** | `hotfix_harness/roles/strategist.py`, `tools/common.py`, `tools/introspect.py`, `ext/version_forge.py`, `rpc/rpc_server.py`, `hotfix_coder/`, `hotfix_studio/` | Inject `<harness_identity>` block in Zone 2; add `introspect_self` tool and `@self/` read-only access from any `cwd`; implement `fork_harness_version`, `test_harness_version`, and `activate_harness_version` (`switch_harness` across CLI/TUI and Studio). |
| **Slice 5: Conversational Extensibility & Live MCP Manager** | `hotfix_harness/tools/mcp_router.py`, `ext/capabilities.py`, `ext/importer.py`, `roles/gateway.py`, `hotfix_coder/interface.py`, `hotfix_studio/` | Replace unconnected MCP spec dicts with `MCPConnectionManager` (fixing `KeyError: 'tools'`); expose MCP across `researcher`, `scout`, `builder`, and custom specialists; replace `propose_capability` with `manage_mcp` (`.cursor`/`.claude` auto-discovery + masked secret-slot UI), `manage_capability` (`ask_user` card + live hot-reload), and `manage_workspace_trust`. |

### Empirical Validation Gates

1. **Interactive Behavioral Simulation Suite (`5` End-to-End Scenarios in `Hotfix Coder` & `Hotfix Studio`)**:
   - *Scenario A (Parallel Recon)*: Architectural question spanning `4` directories -> Strategist dispatches `>= 3` `scout`s concurrently in one wave using `grep(mode="files_only")` / `ast_search` with zero uncalibrated `bash` `grep -r` calls.
   - *Scenario B (3-Level Parallel Build)*: Shared interface + `3` independent implementations -> `Strategist (L1) -> Architect (L2) -> 3 Worktree Builders (L3)` executes in parallel (`<= 3` levels), merges cleanly, and passes post-merge critic.
   - *Scenario C (Self-Awareness From External CWD)*: Run `hotfix` inside `/tmp/sample-app` and ask where Hotfix's source lives and how `AdmissionGateway` works -> exact path/version reporting and `@self/` read-only source citation.
   - *Scenario D (Conversational MCP Onboarding)*: *"See what MCP servers I have in Cursor and connect one"* -> `manage_mcp(action="discover_external")`, masked secret check, live `connect_mcp_server`, and immediate tool invocation without restart.
   - *Scenario E (Self-Versioning Round-Trip)*: *"Fork an experimental version `v5-smoke` with a custom specialist and run a smoke prompt against it"* -> `fork_harness_version` -> `test_harness_version` -> optional `activate_harness_version`.
2. **Controlled `SAGE-50-V1` Benchmark Gate (via `jrolf/sage-bench` `--harnesses hotfix-eval`)**:
   - Hold primary model **`qwen/qwen4-35b-a3b`** (`primeintellect/fp8`, `allow_fallbacks: false`) constant; run a 1-task preflight smoke check (`sage_bcb_001`) followed by the `50`-task `SAGE-50-V1` cell (`1,000,000` token ceiling, `600 s` wall, blind-judged by `anthropic/claude-sonnet-5.5` on `Anthropic`; never using the retired dev slice).
   - **Release Gate Thresholds on `qwen/qwen4-35b-a3b`**:
     - Prompt cache hit rate **`>= 88%`** (up from `77.0%` in V4c).
     - Dead `0.0 s` repair stages **`== 0`** (down from `11/35` on `qwen4` and `112/187` pooled).
     - Uncalibrated shell anti-pattern rate **`== 0`** (`0` `.venv`/`node_modules` `grep -rnE` fallbacks, `0` `400 s` host `build_ext` loops).
     - Multi-file `localization.recall` **`>= 0.70`** (up from `0.45` pooled in V4c).
     - Primary-model **`AP >= 43.5`** (beating both V4c `38.73` and current #1 `codex` `43.20`), followed by full `5`-model certification targeting pooled **`AP >= 44.0`**.
