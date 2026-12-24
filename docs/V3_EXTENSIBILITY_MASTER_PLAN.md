# ThoughtFlow Coder V3 (`tfc-v3`) Extensibility Master Plan

## Executive Summary

ThoughtFlow Coder V3 (`tfc-v3`) is an isolated horizontal fork of `projects/tf-coder-v2a` (`33/33` verified benchmark pass rate, `11.06x` median wall speedup, `6.5x` Tier A+B cost reduction). V3 adds a lean 5-primitive extensibility kernel, a Copy-On-Import isolation layer for Cursor/Claude/Agents dotfiles, and a two-ring Sovereign Self-Evolution system while keeping Zone 1 byte-frozen and adding zero per-turn token overhead when dormant.

## Hard Architectural Invariants

1. Zero runtime coupling to external dotfiles: at execution time, `tfc-v3` reads ONLY from `<TFC_HOME>` (`~/.tfc/`) and `<cwd>/.tfc/` (plus root/lazy subtree `AGENTS.md`). It never executes `.cursor/`, `.claude/`, or `.agents/` at runtime.
2. Copy-On-Import isolation: `tfc import scan|apply|diff` copies and normalizes external rules, skills, commands, agents, and MCP configs into `.tfc/` with deterministic precedence (`.tfc > .cursor > .agents > .claude`) and SHA-256 provenance tracking in `imports.json`.
3. Zero-overhead default: when `.tfc/` has no extensions or `--bare` is passed, Zone 1 byte hash, Zone 2 token count, and Zone 3 layout remain identical to V2a.
4. Plain-Python and zero-YAML invariants: no PyYAML, no `.yaml`/`.yml` files, no Pydantic, no type hints on `def`/`class` lines, plain dicts across all seams.
5. Model-serving policy: local models exclusively via the local MLX server at `http://localhost:8080/v1` or an approved second machine over Tailscale; remote models via `openrouter` (`z-ai/glm-5.3`). Never Ollama or `llama.cpp`.

## The 5-Primitive Kernel

1. Rules (`.tfc/rules/*.md` + `AGENTS.md`): two triggers (`always` in Zone 2 under a `1,800`-token cap with pointer demotion, and `globs` / lazy subtree `AGENTS.md` injected into Zone 3 only when matching files are touched).
2. Skills (`.tfc/skills/<name>/SKILL.md` + `.tfc/commands/*.md`): unified invokable playbooks supporting `/name [args]` (`$ARGUMENTS`, `$1..$N`), optional `context: fork` (clean-room sub-agent), optional `!` shell preprocessing (trusted repos only), and progressive-disclosure catalog metadata.
3. Data-Driven Agents (`tfc/prompt/agents_builtin/*.md` + `.tfc/agents/*.md`): `AgentRegistry` replaces hardcoded 6-role tables so built-in and custom specialists share one Markdown-plus-frontmatter schema (`name`, `description`, `tools`, `mutating`, `allowed_subdelegations`, `max_output_tokens`, `reasoning_effort`, `dormant`).
4. Unified Tools (`.tfc/tools/*.py` + `.tfc/mcp.json`): AST-verified Python tools and lazy MCP servers sharing one tool budget with automatic collapse into `tool_search` + `tool_call` above `8` direct tools or `4,000` schema tokens.
5. Declarative Policy + 4-Event Hook Bus (`.tfc/policy.json`, `.tfc/hooks.json`): deterministic `Deny > Ask > Allow` path/shell/tool rules evaluated before execution, paired with 4 lifecycle hooks (`session_start`, `before_tool`, `after_tool`, `before_stop`) supporting both Python callbacks and shell commands with strict timeouts and fail-closed safety.

## Sovereign Self-Evolution (Two-Ring Architecture)

- Self-Inspection (`introspect_harness`): read-only tool returning loaded rules, skills, agents, tools, hooks, policy, capability ledger, and MMU budget state.
- Ring 1 (Capability Authoring): Strategist proposes new rules, skills, agents, or tools via `propose_capability` (with AST/frontmatter/policy validation), gated by an explicit `human_turn_token` issued only from direct human chat approval (regex-confirmed on the latest user turn) or Studio `approve_capability` RPC, recorded in `capabilities.jsonl` with SHA-256 digests, and hot-reloaded on the next turn.
- Ring 2 (Core Engine Self-Evolution): dormant `evolver` specialist (invisible unless explicitly invoked) edits engine source strictly inside an isolated shadow git worktree, guarded by an immutable constitutional blocklist (never modifying policy guards, security gates, or approval logic), verified by full `unittest` + `tfc --self-check`, promoted atomically with an annotated git tag, and reversible via `tfc evolve rollback`.

## Portable Team Constitution (`team.json`)

`tfc/team.py` unifies the root orchestrator, specialist subagents, system prompts, seed skills, parameterized routing bindings (`readonly_role`, `mutating_role`, `verifier_role`, `repair_role`), runtime budgets, rules, skills, policy, hooks, and MCP servers into a single versioned plain-JSON constitution (`schema_version: 1`) supporting recursive `"extends"` inheritance with `"builtin:default"` fallback, `null` agent deletion, secret scrubbing on export, structural diffs (`tfc team diff`), and hermetic-by-default execution via `--team <path.json>` (opt-in `--overlay-project` to layer workspace `.tfc/`).

