# Routines

A routine is a saved prompt that Hotfix runs as its own agent session: on demand, on a schedule, or after another routine finishes.

Say what you want in Hotfix Coder:

> every weekday at 8, check my three repos for failing CI and write a one-page summary in ~/briefings

Hotfix asks for anything it is missing, then shows a card with what the routine does, when it runs, its next three times, its folder, and its model. **Approve** saves it. **Run Once** tries it first. **Edit** opens the prompt, name, folder, and schedule so you can change them by hand. **Ask Hotfix to Revise** takes you back to the conversation. **Cancel** drops it.

## The five words

| Word | Meaning |
|---|---|
| Routine | A prompt, a folder, a model, and a few settings. It can exist with no trigger. |
| Trigger | What starts it: a schedule, or another routine finishing. A routine has zero or more. |
| Run | One execution. It works alone, records what happened, and is gone. |
| Input | Extra text handed to one run. |
| Outcome | An optional one-word label a run ends with. |

## The dashboard

Open it with the Routines icon in the top bar, the side panel, or a slash command. Singular and plural mean the same: `/routine` or `/routines`, `/schedule` or `/schedules`, `/run` or `/runs`. The standard top bar stays on screen. Under it, **Back**, the four page tabs, and the page actions are buttons. Letter keys still work as a second path.

- **Overview**: what is running, what needs you, what is next, and what just ran.
- **Routines**: every routine. Open one for its prompt, triggers, settings, runs, and versions.
- **Runs**: every run, with its result, time, cost, and summary. Open one for its transcript, or to watch it work.
- **Schedule**: the next seven days.

`s` stops the selected run. `p` on Overview is Pause All: it stops every run and keeps schedules from starting new ones until you resume. The icon turns to the warning color when a run failed or needs you, until you open the dashboard.

Runs are kept apart from chat History. **Continue** on a run copies it into History so you can keep working from it.

## Running while Hotfix is closed

After you approve your first scheduled routine, Hotfix asks once whether it may add a small background entry to this computer. The entry checks each minute for due routines.

| System | Entry |
|---|---|
| macOS | A LaunchAgent in `~/Library/LaunchAgents`. Runs while you are logged in. |
| Linux | A systemd user timer, or a crontab line without systemd. Runs while you are logged in, unless lingering is enabled for your user. |
| Windows | A Task Scheduler task with no window. Runs while you are logged in. |

Without it, routines run only while Hotfix Coder is open. Turn it on or off with `hotfix routines scheduler on` and `off`. `hotfix uninstall` removes it.

The macOS entry is tested end to end. The Linux and Windows entries are written and their text is tested, but they have not been run on those systems yet.

If the computer was asleep at the scheduled time, the routine runs once when it wakes, up to 24 hours late. Set **Missed run** to Skip to wait for the next time instead. However many times were missed, it runs once.

A scheduled run has no shell environment, so its key must be saved in Hotfix (Settings, Keys), not only exported in a terminal.

## Settings

A run has full access and no limits unless you set some.

| Setting | Default | Meaning |
|---|---|---|
| Notify | Problems | Desktop notification on Problems, Always, or Never |
| Agent start | Allowed | Ask makes Hotfix show a card before it starts this routine itself |
| Time limit | None | Minutes before a run is stopped |
| Spend limit | None | Dollars before a run is stopped, when the model's price is known |
| Missed run | Run once | Or Skip |
| Thinking | Default | A level for this routine |
| Transcripts | Last 50 | Older runs keep their one-line record |

Every change is saved as a version. Versions shows each one, what changed, and Restore.

Runs that use a model on this computer go one at a time. A routine never starts a model server.

## Work with several steps

- Put a condition in the prompt: "If nothing is new, stop."
- Start one routine after another: "when the scan finds something relevant, run the digest writer." The first routine's prompt names its outcomes, it ends with `OUTCOME: relevant`, and its final message becomes the second run's input. A chain can wait: `delay_minutes` counts from the moment the first run actually ended.
- Run once after a delay from now: `in_minutes`. "In 10 minutes" stays 10 minutes from the moment you approve, not from when the draft was written.
- Let a run start others itself with `hotfix routines run <id> --input "..."`.

A chain stops after 5 routines, and a routine never runs twice in one chain. Stopping a run ends its chain.

## The command

```text
hotfix routines list
hotfix routines show <id>              a routine, or a run with its full result
hotfix routines log [<id>]
hotfix routines run <id> [--input TEXT] [--wait]
hotfix routines stop <id>
hotfix routines add --name NAME --prompt TEXT [--cron "0 8 * * 1-5" | --every MINUTES | --at +5m] [--after ID --on RESULT]
hotfix routines edit <id> ...
hotfix routines remove <id>
hotfix routines pause [<id>]           everything, when no name is given
hotfix routines resume [<id>]
hotfix routines scheduler on | off | status
```

`hotfix routine` works too. `list`, `show`, and `log` take `--json`.

An agent uses the same command. When an agent tries to save, change, or delete a routine, the command hands the change to the open Hotfix Coder window as a card. This makes approval the easy path. It is not a wall: an agent with an unrestricted shell can write any file. An agent's draft must name `cwd`. Informal place names such as desktop become a real path before the card is shown.

## Files

Everything is under `~/.hotfix/routines` (or `$HOTFIX_HOME/routines`) as plain JSON: `defs/<id>/` for a routine and its versions, `runs.jsonl` for the ledger, and `runs/<id>/<run>/` for each run's record, transcript, and session.

## Not built yet

Write folders, Read only, a per-routine harness, opening a run in its own window, answering a run that asked a question, a check command that runs before the model, webhooks, file triggers, and routines that travel with a repository.
