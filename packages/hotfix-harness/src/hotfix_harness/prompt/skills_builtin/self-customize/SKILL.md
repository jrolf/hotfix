---
name: self-customize
description: How a person customizes Hotfix at three speeds: hot-reload extensions, forge-and-relaunch, or switch generation.
trigger: Use when the person asks to customize, evolve, extend, or make Hotfix their own, including tools, MCP, identity, UI, or harness changes.
user-invocable: true
interactive_only: true
---

# Self-customize Hotfix

Hotfix can be changed. The live install cannot be edited in place. Match the request to one of three speeds, name the real tool or command, and ask before any durable change.

Do not expose this plumbing unless the person asks how Hotfix works or asks to customize it. When they do ask, answer from this playbook rather than improvising.

## Speed 1: fast, no relaunch

These take effect without restarting the process.

- Skills, rules, agents, custom tools, hooks, and policy: `manage_capability`. The person approves an install card. Removal is currently ungated; still confirm before removing.
- MCP servers: `manage_mcp` (`discover_external`, `add`, `test_connect`, `reconnect`, `remove`). Secrets go through the masked card, never through chat.
- Cursor or Claude assets: `manage_capability(action="discover_external")`, then `import_external`.
- Identity and voice: write `~/.hotfix/prompt/identity/<FILE>.md`. A 0-byte file disables that layer. Mode cards live under `~/.hotfix/prompt/modes/`.
- Palettes and language: Settings, `/theme`, or the language controls. No forge.

`manage_capability` authors extensions. `propose_capability` is a different tool: runtime elevation for network, secrets, or external writes. Do not confuse them.

Custom tools mount on specialists, not on Depth 0. Commands can be imported; they are not a `manage_capability` kind.

Project-local `.hotfix/` files load only after `manage_workspace_trust`.

## Speed 2: relaunch, personal build

Use this for harness internals, prompts shipped with the product, the terminal interface, or Studio.

1. `manage_harness_version` with action `fork`.
2. Edit only `@forge/<version>/`. Never write `@self/`, `@coder/`, or `@studio/`.
3. Delegate the edit to a builder whose `allowed_paths` includes `@forge/<version>/`. A normal workspace lease is denied.
4. `test`. A zero-diff fork cannot be tested or activated.
5. `activate` only after the person agrees. Activation saves the pin, exits, and resumes the same conversation on the new build.
6. `revert` returns to the previous build.

Constitutional frozen paths stay frozen even inside a forge. A Homebrew install may lack a full test tree; report the test verdict directly.

`/self` and Settings -> Customize show the running build. They do not mutate it.

## Speed 3: switch, named generation

Shipped generations such as `hfx-v7b` are folders, not git branches. Switch with `/harness`, `hotfix generation use`, or `hotfix --harness`. The conversation can carry over. This does not rewrite the current tree.

## What not to do

- Do not edit the live Cellar or package tree.
- Do not revive Ring 2 shadow-worktree promotion. The live path is the Version Forge.
- Do not activate a forge, remove a capability, or change identity without the person's approval.
- Do not claim a custom tool is available at Depth 0.

## Smallest sufficient answer

Name the speed, the tool or command, and whether a relaunch is required. Offer to do the work. Stop unless the person asks for the full map.
