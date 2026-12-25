# The NEO harness family

NEO is a family of Hotfix harness generations built from a small kernel instead of from the accumulated V5 to V8 machinery. Each member is a frozen folder under [`generations/`](../generations/README.md). NEO-01 ids have the form `neo-<number><letter>` (`neo-01a`, then `neo-01b`, and so on). NEO-02 promotes one unlettered series base, `neo-02`, and then lettered variants `neo-02a` through `neo-02d` of that base. The first member, `neo-01a` (label `NEO-01A`, version `0.1.0`), is frozen at hash `23910959` after a certified `SAGE-50-V1` Qwen 4 cell. Later members add one mechanism at a time and measure what each one buys. Do not edit `generations/neo-01a` in place.

NEO generations follow every rule in [`HARNESS_VERSIONING.md`](HARNESS_VERSIONING.md). They are frozen folders, never branches. They are built beside the shared harness, never as edits to it. They are scored on `SAGE-50-V1` against same-window controls, and none replaces the default until it beats V7A by the North Star score.

## The kernel equation

```text
harness = agent loop + job table + notice queue + status render
agent   = one prompt + one tool loop + a policy dict
```

- **Agent loop.** One loop runs every agent. The owner (the agent the person talks to) and its clones differ only in capability and depth: a clone is read-only (`read` and `search`), runs at depth 1, cannot delegate, and has a 12-step limit. There is one prompt, `neo/prompt.md`, shared by owner and clones.
- **Job table.** Every shell command and every clone is a job with an id, an owner, a log file, and a receipt. A shell command waits a foreground budget (default 20 seconds, at most 120). A command still running after that is never killed for being slow; it becomes a background job and the agent keeps working. A supervisor kills a process group only for a real limit: memory over the policy cap, output over the firehose cap, the owner cancelled, the session closed, or the eval job wall.
- **Notice queue.** Finished jobs, clone receipts, budget warnings, and the person's steering reach the agent at its next step as one user message that starts with `[Harness notice]`.
- **Status render.** `/status` (and a short fixed list of status questions typed while a turn runs) is answered from the job table at once, with no model call.

The only branch between product and benchmark is the policy dict. `EVAL_POLICY` scrubs the child environment, confines paths to the workspace, expects a change, protects baseline tests, reaps jobs at the reply, and uses tighter memory and output caps. `INTERACTIVE_POLICY` passes the environment through, leaves jobs running after the reply (with a footer naming them), and allows more steps.

## Where the code lives

A NEO folder has two parts:

- **The kernel**, `packages/hotfix-harness/src/hotfix_harness/neo/`, written new and kept inside a line budget. A boundary test proves it imports nothing else from `hotfix_harness`. Its own [`README.md`](../generations/neo-01a/packages/hotfix-harness/src/hotfix_harness/neo/README.md) explains each module.
- **The compatibility shell** around it: config, the model catalog and LLM factory, onboarding, credentials, the conversation engine, and the Hotfix Coder TUI, adopted from frozen folder `hfx-v8f` so Hotfix Coder and SAGE drive the kernel unchanged. `ADOPTED.md` in the harness package lists every adopted file, its source, and every seam edit (each at most 10 lines).

The signature events of a healthy NEO trial are `hotfix_neo_route` (turn start) and `hotfix_neo_close` (turn end, with the turn's metrics).

## Family rules

- A mechanism enters only with a measured effect or as a safety property, behind one switch, with one signature event.
- The harness does it, or it does not happen: no behavior depends on a prompt sentence being obeyed.
- It must pay at a width of one.
- One loop and one prompt for every agent; product and eval differ only in a policy dict.
- Cheapest sufficient mechanism: tool before job, job before clone.
- A refusal names the alternative and comes from a person, a benchmark rule, or operating-system limits.
- The kernel has a line budget; the shell has an adoption ledger.

## How to add the next member (for example 01B)

```python
# MAKE THE NEXT NEO GENERATION
Copy the packages tree of the latest NEO frozen folder into a Dropbox-ignored staging folder under the workspace cache.
Set the harness generation to the new label and the harness id to the new id in the harness package's init file.
Add exactly one mechanism, behind one config switch, with one signature event.
Record any new adopted file or seam edit in the adoption ledger.
Run the three package unit batteries from the staging tree and keep them under the time limit.
Write the new frozen folder from the staging tree with the frozen-folder script, passing the new id, the from-packages path, the label, the signature events, and a note.
Forge the frozen folder and run the generation test on the forged build.
Score it on SAGE-50-V1 in the same window as the previous NEO member and the current controls.
# The previous member's folder is never edited; a fix is a new member, or a forced rewrite of the same folder before anything has been scored.
```

```bash
python3 scripts/freeze_generation.py neo-01b --from-packages <staging> \
  --label NEO-01B --signature-events hotfix_neo_route,hotfix_neo_close --note "..."
```

## Known limits of NEO-01A

- `hotfix generation use` and `hotfix --harness` assume `hfx-` ids, so NEO-01A runs from its forged folder (`~/.hotfix/versions/hotfix-neo-01a/bin/hotfix`, or the forge home an eval uses) rather than through the pin.
- No web tools, no team mode, no RPC server, no chron scheduler. Clients that reach for them get a one-line refusal.
- Scripted Coder playtests construct the V8F Strategist and do not run on NEO; live playtests do.
