# Terminology: slice, auto-clone, stage, and agent headcount

Status: governing vocabulary for live Hotfix and SAGE language.
Scope: evaluation groupings, the Neo automatic clone policy, owner delegation, V7 plan groups, and the count of agents working at the same time.
Read this when an older note, frozen folder, or run record uses "window", "wave", or "width" for something other than time, a real UI surface, a screen measurement, or ordinary English.

Three words had been doing too many jobs. **Window** named time spans, real UI surfaces, and collections of evaluation cells. **Wave** named ordinary batches of work and also named a kernel mechanism, a prompt instruction, and a V7 plan group. **Width** named a screen measurement and also named how many agents were working at once. The live language now keeps each word for one job.

Frozen folders and historical run directories keep the words they shipped with. When an older record says "comparison window", "harness wave", or "width of one", read it with the mapping below.

## Window

**Window** now names only a time span or a real UI, terminal, browser, or context window.

These uses stay:

- idle window, exploration window, stall window: a span of time or steps
- context window, token window: how much text a model can hold
- "in the same window": the Hotfix Coder terminal surface after a harness switch
- transcript viewport: the visible region of a UI

These older uses named an evaluation grouping. They now use **slice**:

| Old phrase | What it meant | Current phrase |
|---|---|---|
| comparison window | One interleaved run whose purpose is to compare harnesses under the same machine, jail, judge, and worker settings | comparison slice |
| SAGE window | A campaign of cells scored together under one suite, jail, judge, and token ceiling | SAGE slice |
| same-window / same window | Controls scored in that same grouping, so time, dollars, and NSS may be compared | same-slice / same slice |
| 04A window / 04B window 1 | A named comparison run for those generations | 04A slice / 04B slice 1 |
| quiet window | A comparison run with nothing else on the host | quiet slice |
| first window | The first scoring batch of a series, including which models that batch contains | first slice |

A **slice** is a collection of evaluation cells that belong together: one interleaved comparison run, a replicate pair, or a campaign scored under one jail and one judge. SAGE already used slice for NSS aggregation, for the `local-55` and `docker-45` worker units, and for the retired development slice. Those senses stay. Say **comparison slice** when the distinction from a worker slice matters. The principal eval is `SAGE-50-V1`. `SAGE-20-V1` is the 20-task fast learning screen derived from SAGE-50. When the owner says "Sage 20" or "SAGE-20", that means `SAGE-20-V1`. Pins, defaults, and published comparisons still use SAGE-50.

Time, dollars, and NSS may be compared only inside one run. Arms from different slices may be compared on AP, passes, turns, and tokens.

## Wave

**Wave** may remain as ordinary English for a wave of work or a wave of evals. It may not name a kernel mechanism, a prompt instruction, or a V7 plan group.

These older technical uses now have separate names, because they were different acts:

| Old phrase | What it meant | Current phrase |
|---|---|---|
| harness wave / clone wave | The harness started writable clones on its own near the start of a repo turn, without the owner asking | auto-clone |
| `maybe_force_wave` / `wave_started` | The kernel names for that automatic policy | `maybe_auto_clone` / `auto_clone_started` |
| "Harness started a parallel clone wave." | The notice the owner saw when that policy fired | "Harness started auto-clone." |
| "start those slices together in one wave" | An instruction to the owner to call `delegate` on several independent slices at once | "start those slices together in parallel" |
| eval wave off | Turn the automatic clone policy off in the eval profile | eval auto-clone off |
| Wave 1 of 2 / `hotfix_wave_start` | A V7 planner group: one batch of tasks that runs, then the next batch | Stage 1 of 2 / `hotfix_stage_start` |

These ordinary uses stay:

- a wave of work, a wave of evals
- cosine-wave animation in the wordmark
- wave spikes in the SAGE runner
- a second wave of service load

## Auto-clone, delegate, and stage

**Auto-clone** is the harness policy. Near the start of a repo turn, after `TASK.md` is read, if the workspace is multi-file and a doctrine trigger has fired, the harness starts writable clones on its own. The owner keeps one slice and keeps working. Single-file local tasks run at an agent headcount of one. The switch `neo_force_clones` enables writable clones and auto-clone.

**Delegate** is the owner's intentional act. The owner calls `delegate` on an independent slice. That is a choice, not auto-clone.

**In parallel** is the prompt wording for that intentional act when a task has several independent slices. The owner starts those `delegate` calls together. The prompt no longer says "in one wave".

**Stage** is a V7 plan group. A staged plan runs its groups in order, each fed the earlier results. The notice names which stage is starting, as in "Stage 1 of 2". Frozen V7 folders may still emit `hotfix_wave_start`; live Coder language shows that event as a stage.

## Width and agent headcount

**Agent headcount** is the number of agents working on one task at the same time: the owner plus every clone that is running. A headcount of one means the owner works alone and no clone is running. A headcount of four means the owner and three clones. In simple contexts the short form **headcount** is enough, as in "eval headcount of one" or "raise the headcount".

**Width** now names only a measurement on screen.

These uses stay:

- terminal width, card width, chip width, column width: a size in cells or pixels
- full-width row: a row that fills the available space
- double-width character: a CJK glyph that takes two cells
- display width, `wcwidth`: how many cells a string occupies

These older uses counted agents. They now use **agent headcount**, or **headcount** for short:

| Old phrase | What it meant | Current phrase |
|---|---|---|
| width of one / width 1 / width-1 | The owner works alone and no clone is running | agent headcount of one |
| width of one has to pay / it must pay at a width of one | A mechanism must improve results even when the owner works alone, with no clones | must help even at a headcount of one |
| eval width 1 / eval width | How many agents an eval trial runs | eval headcount of one / eval headcount |
| clone width | How many clones may run beside the owner | clone headcount |
| raise the width / width pays | Run more agents at once / running more agents is worth its cost | raise the headcount / a higher headcount pays |
| width cap / width limit | The most agents allowed to run at once | headcount cap / headcount limit |
| fan-out width / helper width / portfolio width | How many helpers, jobs, or attempts run at once | fan-out headcount / helper headcount / portfolio headcount |
| width of model jobs | How many model calls run at once | model-job headcount |
| kernel at width one | The kernel with one owner and no helpers | kernel at a headcount of one |

The family rule that older records quote as "it must pay at a width of one" is written in live documents as a full sentence: **every mechanism must improve results even when a single agent works alone.**

Why the change: "width" is a general word, and nothing in it tells a reader that agents are being counted. "Agent headcount" says exactly what is counted. It also avoids "workers", which SAGE already uses for the processes that run trials (`--workers 4`), and "concurrency", which the eval protocol already uses for how many trials run at once.

## How to read older records

A frozen generation, a historical run folder, or an older note may still say window, wave, or width. Translate with the tables above. Do not rewrite those records. Live docs, live code, the working folder `neo-04b`, and current strategy notes use the new names.
