# Hotfix V8F Master Plan: Translate, Do Not Refuse

Date: 2026-12-21. Status: built and frozen, not yet scored. Subject: `hfx-v8f`, a direct derivative of the frozen [`hfx-v8e`](../generations/hfx-v8e/GENERATION.json). The frozen folder is [`generations/hfx-v8f`](../generations/hfx-v8f/GENERATION.json), `source_hash` `e74dbc6cf68f6341ccc32a32de0829620aca25875f96eb2fd3f9d9d58073f12b`. V8E fixed clocks and latches. V8F changes what the harness does with a shell inspection it used to refuse, and it keeps delegation from blocking the warm builder.

## 1. Two principles

**Translate, do not refuse.** When the builder asks a reasonable question in a form the harness does not prefer, the harness answers the question in its preferred way and says what it did. A refusal stays reserved for a real invariant: writing a protected test, reading secrets, or leaving the workspace.

**Delegation is pulled, and it does not block.** A sub-agent starts from a latch or from a request. When the stall scout runs, the builder keeps working, and the map arrives as advice at the next turn. The map is built from the scout's tool ledger, so a handoff cannot be empty because a model wrote a bad summary.

## 2. Built items

Every item is gated by its `enable_v8f_*` key. With the key off, the V8E path runs unchanged.

### F5. Container path alias and language list

Switch: `enable_v8f_container_alias`. The container readiness check records the working directory it prints. Native tools map that prefix onto `container_workdir/`. An absolute path whose trailing components name an existing workspace file resolves to that file. `SOURCE_EXTENSIONS` now includes Scala, Java, Kotlin, C, C++, Ruby, PHP, C#, Swift, and shell.

### F1. Recon batch translation

Switch: `enable_v8f_recon_translation`. A pure inspection shell command is split on `;` and `&&`. Each grep, sed window, head, or cat segment runs through the native tools. Other inspection segments run in the shell. The result is one sectioned answer. `RECON_REDIRECT` is skipped while the switch is on.

### F2. Definition-aware search

Switch: `enable_v8f_definition_search`. A grep whose pattern is a definition lookup prepends the symbol span and body, cut at `v8f_definition_max_lines`. The ordinary hit list still follows.

### F3. Workspace primer

Switch: `enable_v8f_workspace_primer`. The builder objective includes `## Workspace (already read for you)`. Lane A pastes named files, or non-test source files, up to `v8f_primer_max_chars` and `v8f_primer_file_max_chars`. Other lanes get the top-level listing. Every primer states that `TASK.md` repeats the task.

### F4. Verification brief

Switch: `enable_v8f_verification_brief`. The environment fact block names where tests live, or that there are none, and whether `./container_workdir/` mirrors the container. After an edit, a covering test is named once when one can be found. The pip refusal no longer talks about benchmark workspaces.

### F7. Ledger handoff

Switch: `enable_v8f_ledger_handoff`. Successful `read_slice` entries on the scout ledger fill remaining map pointers. The empty-handoff re-ask is skipped for the scout role.

### F6. Background scout

Switch: `enable_v8f_background_scout`. Latch A starts the stall scout on a daemon thread and returns at once. The map is queued at the next builder turn unless the builder has already edited a named file.

### F10. Critic evidence

Switch: `enable_v8f_critic_evidence`. A critic rejection with no existing `path:line` and no backticked runnable command closes as `tier1_critic_advisory`. The warm Tier-1 result stands.

### F11. Harness fields

Refused tool events copy a non-empty `error_code` onto `guard`. `hotfix_subagent_end` carries `elapsed_s` and a shallow copy of `stats`.

## 3. Deferred

F8 location memory, F9 `ask_scout`, the sage-bench guard-drag report script, interactive leftovers, draft-gate changes, and any eval launch are out of this build. The Stage A docket for `hfx-v8f` against `hfx-v8e` is prepared and not launched.
