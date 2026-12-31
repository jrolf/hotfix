---
name: routines
trigger: Schedule, automate, repeat, or remind; create, change, run, check, or chain a routine (saved agent work that runs on demand, at a time, or after another routine)
interactive_only: true
---

# Routines

A routine is a saved prompt that Hotfix runs as its own agent session. You manage routines with the `hotfix routines` command in the shell. The person approves new and changed routines by clicking a card.

If `hotfix routines` prints the general `hotfix` usage text, stop and tell the person the routines command is not available in this shell. Do not guess other commands.

- **Routine**: a prompt, a folder, a model, and a few settings. It can exist with no schedule at all.
- **Trigger**: what starts it: a schedule, or another routine finishing. A routine has zero or more.
- **Run**: one execution. It works alone, records what happened, and is gone.
- **Input**: extra text handed to one run.
- **Outcome**: an optional one-word label a run ends with.

## Create a routine

1. Work out what the person wants. Fill in what you safely can: a short name, the model in use, no limits. Set `cwd` to the folder the person named. Turn informal names into real paths and check they exist (`desktop` -> `~/Desktop`, `downloads` -> `~/Downloads`, `documents` -> `~/Documents`). Use the project folder only when the person named no place. The card's Folder line must match what the person asked for. Do not ask about the model or the limits.
2. Ask only for what is missing and matters, one short question at a time. Usually that is at most one question. If they gave no time, make it an on-demand routine and say so.
3. Rewrite the request as a prompt that works with nobody there. Use full paths. Say what to do, where the result goes, and what done means. Never assume the run can see this chat.
4. Write the draft to a temporary JSON file, then run `hotfix routines propose --file <path>`.
5. Stop. The person now sees a card with Approve, Edit, Run Once, and Cancel. Reply with at most one short sentence. Do not describe the card, do not repeat the details, and do not ask for approval in words.

If `propose` prints a problem, fix the draft and run it again. If the person picks Edit, they will say what to change: update the draft and propose again.

## The draft

```json
{
  "name": "CI briefing",
  "summary": "Checks three repos for failing CI and writes a one-page summary to ~/briefings.",
  "prompt": "Check the latest CI status of ~/code/api, ~/code/web, and ~/code/jobs with the gh command. Write a one-page Markdown summary to ~/briefings/<today's date>.md that lists each failing job, since when, and the likely cause. If everything passes, say so in one line.",
  "cwd": "~/code",
  "triggers": [{"kind": "schedule", "cron": "0 8 * * 1-5"}]
}
```

`summary` is one plain sentence the person reads on the card. Times are this computer's local time. A schedule trigger has exactly one of:

- `"cron": "0 8 * * 1-5"` (minute, hour, day, month, weekday; Sunday is 0)
- `"every_minutes": 15`
- `"at": "2026-12-28T16:05"` for one absolute time. Run `date` first when the person says "tomorrow at 4".
- `"in_minutes": 10` for one run a stated delay from now. Convert hours and days to minutes (`2 hours` is `120`, `1 day` is `1440`). Do not run `date` for "in ten minutes".

Any schedule may add `"start"` and `"end"` times and `"skip": ["2026-12-31"]` dates. For a mixed cadence, use two triggers.

Optional keys, only when the person asks:

- `"model": "openrouter/qwen/qwen4-35b-a3b"` (provider first)
- `"notify"`: `problems` (default), `always`, or `never`
- `"advanced"`: `agent_start` (`allowed` or `ask`), `time_limit_minutes`, `spend_limit_dollars`, `missed_run` (`run_once` or `skip`), `thinking`, `transcripts`

## Change a routine

Run `hotfix routines show <id>`, write only the keys that change to a JSON file, and run `hotfix routines propose --edit <id> --file <path>`. A list such as `triggers` replaces the old list, so include the triggers that stay.

`hotfix routines pause <id>` and `resume <id>` act at once. `hotfix routines remove <id>` shows the person a card.

## Run and follow a routine

- `hotfix routines list` shows every routine and what it is for.
- `hotfix routines run <id> --wait` runs it and prints the result. Add `--input "only the api repo"` to direct this one run.
- `hotfix routines run <id>` starts it and returns the run's id at once. Use this for long work.
- `hotfix routines log [<id>]` lists past runs. `hotfix routines show <run id>` prints one run's full result.
- `hotfix routines stop <id>` stops the run that is going.

When a run finishes, read its result and tell the person what it found, not that it ran.

## Chain routines

Work with several steps is several routines, not one file format.

- A condition inside one job belongs in the prompt: "If nothing is new, stop."
- To start one routine after another, give the second one the trigger `{"kind": "routine", "after": "<first id>", "on": "succeeded"}`. `on` is `always`, `succeeded`, `failed`, or an outcome.
- To wait after the first routine finishes, add `"delay_minutes": 120` on that chain trigger. The wait starts when the first run actually ends, not at a guessed clock time. Convert hours and days to minutes.
- For an outcome, name the labels in the first routine's prompt: "End with OUTCOME: relevant or OUTCOME: nothing_new." Then use `"on": "relevant"`.
- The first run's final message becomes the second run's input.
- A run can also start other routines itself with `hotfix routines run <id> --input "..."`.

Create the first routine before the one that follows it, one card at a time.
