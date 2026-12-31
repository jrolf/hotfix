# The NEO harness family

NEO is a family of Hotfix harness generations built from a small kernel instead of from the accumulated V5 to V8 machinery. Each member is a folder under [`generations/`](../generations/README.md) with an id of the form `neo-<number><letter>` (`neo-01a`, then `neo-01b`, and so on). The frozen members this repository ships are `neo-01c`, `neo-01f`, `neo-03a`, `neo-03c`, `neo-03d`, and `neo-04a`. `neo-04a` is `neo-03a` plus every capability in [`HARNESS_MANIFEST.md`](HARNESS_MANIFEST.md), with its approval record in `generations/neo-04a/MANIFEST_RECORD.json`. `neo-04b` is a working folder and is not the default. `neo-05` is a second working folder until the 05 series is decided. Its variants `neo-05a` (HFX-SPARK), `neo-05b` (HFX-FLAME), and `neo-05c` (HFX-BLAZE) are profile rows stamped from that one tree. `neo-06` is a third working folder until the 06 series is scored. Its variants `neo-06a`, `neo-06b`, and `neo-06c` are profile rows stamped from that one tree. Earlier members stay frozen in the private lab repository. Do not edit a NEO frozen folder in place.

NEO generations follow every rule in [`HARNESS_VERSIONING.md`](HARNESS_VERSIONING.md). They are frozen folders, never branches. They are built beside the shared harness, never as edits to it. They are scored on `SAGE-50-V1` against same-slice controls, and none replaces the default until it beats the current default by the North Star score.

Vocabulary: **window** names a time span or a real UI, terminal, browser, or context window. A **family** is a collection of harness series. A **series** is a collection of harness variants. A **cell** is one eval run of one harness on one model. A collection of evaluation cells that belong together is a **slice**. The harness policy that starts writable clones on its own, without the owner asking, is **auto-clone**. Owner `delegate` stays delegate. **wave** may remain only as ordinary English for a wave of work or a wave of evals. Live eval language names the harness, the harness variant, the model, or the cell. The full mapping of the old phrases is in [`TERMINOLOGY.md`](TERMINOLOGY.md).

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

- **The kernel**, `packages/hotfix-harness/src/hotfix_harness/neo/`, written new and kept inside a line budget. A boundary test proves it imports nothing else from `hotfix_harness`. Its own [`README.md`](../generations/neo-01c/packages/hotfix-harness/src/hotfix_harness/neo/README.md) explains each module.
- **The compatibility shell** around it: config, the model catalog and LLM factory, onboarding, credentials, the conversation engine, and the Hotfix Coder TUI, adopted from frozen folder `hfx-v8f` so Hotfix Coder and SAGE drive the kernel unchanged. `ADOPTED.md` in the harness package lists every adopted file, its source, and every seam edit (each at most 10 lines).

The signature events of a healthy NEO trial are `hotfix_neo_route` (turn start) and `hotfix_neo_close` (turn end, with the turn's metrics).

## Family rules

These are the rules the 05 series runs under. Older NEO folders keep the rules they shipped with.

- The harness does it, or it does not happen: no behavior depends on a prompt sentence being obeyed.
- One loop for every agent. The prompt is a setting, chosen by the profile.
- Product and eval differ only in a profile row, and the profile is data.
- A mechanism enters behind one switch, off by default. It is turned on in a profile only with a measured effect, or as a safety property, and it has one signature event.
- The base and Spark must improve results even when a single agent works alone. A profile may buy quality with a higher headcount, and must show what it bought.
- Cheapest sufficient mechanism: tool before job, job before clone.
- A refusal names the alternative and comes from a person, a benchmark rule, or operating-system limits.
- The kernel has a line budget. Plays, specialists, skills, and the plan board live outside `neo/`. The shell has an adoption ledger.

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
Score it on SAGE-50-V1 in the same slice as the previous NEO member and the current controls.
# The previous member's folder is never edited; a fix is a new member, or a forced rewrite of the same folder before anything has been scored.
```

```bash
python3 scripts/freeze_generation.py neo-01b --from-packages <staging> \
  --label NEO-01B --signature-events hotfix_neo_route,hotfix_neo_close --note "..."
```

## Known limits of NEO-01A

- No web tools, no team mode, no RPC server, no chron scheduler. Clients that reach for them get a one-line refusal.
- Scripted Coder playtests mount Neo V7 with a scripted agent on the installed harness. Live playtests open the named generation the same way `hotfix --harness` does.

`neo-06b` is the default. It is the Flame variant stamped from the `neo-06` working folder, and it is not frozen. `neo-04b` is a working folder, scored on SAGE-50 and not frozen. It keeps the NEO-04A interactive frame and gives eval back the NEO-03A request frame: the NEO-03A prompt, tool names, tool order, and clone rule, except for the vocabulary change that replaces the technical word "wave" with "in parallel" in the owner prompt and the `delegate` description. Its `GENERATION.json` names `neo-03a` as its `eval_frame_parent` and lists `prompt` and `tools` in `eval_frame_changes`. `scripts/check_manifest.py` refuses any other eval-frame drift.

`neo-05` is `neo-04b` with every behavioral setting on one parameter surface. With no profile it behaves as `neo-04b`. Spark, Flame, and Blaze are rows on that surface, not separate source trees. A person may pin a tier name (`hfx-spark`, `hfx-flame`, `hfx-blaze`) or an exact generation id. SAGE accepts generation ids only. `scripts/check_manifest.py neo-05` also requires the interactive tool names to keep every `neo-04b` interactive tool.

`neo-06` is `neo-05` with a doubt meter and a second attempt. Every tier has the same mechanism. A tier is a `branch_threshold`: Spark is high, Flame is middle, Blaze is low. No tier runs a set number of parallel attempts on every problem. When two finished attempts disagree, a blind model referee chooses from the evidence. The primary stands on a tie, an unsure verdict, or a failed referee. No winner is chosen by a static ordering such as fewest writes. After a heavy SciCode smoke killed a trial that held two agents at once, `branch_parallel` is false, so the second waits until the primary stops. Nothing in this series is frozen, released, or made the default. The tier names still point at the 05 variants.
