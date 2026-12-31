# Hyperlog

Status: user, support, and engineer guide for the opt-in Hotfix flight recorder.
Scope: `hotfix hyperlog`, `hotfix --hyperlog`, and the zip a person sends after a reproduction.
Ordinary Hotfix does not write this record.

Hyperlog exists so a person can reproduce a failure on their own machine, send one zip, and let a Hotfix admin see what the processes did. Conversation logs say what the agent wrote. Hyperlog says which process grew, which files it opened, and whether a reply arrived.

## For the person reproducing a problem

1. Turn recording on with `hotfix hyperlog on`, or start one launch with `hotfix --hyperlog`. `HOTFIX_HYPERLOG=1` does the same for a script.
2. Open the same terminal and the same folder as the failure.
3. Start Hotfix the way you usually start it, if you used `hotfix hyperlog on`.
4. Repeat the same message or the same clicks.
5. If Hotfix stops a process by itself, that is the safety ceiling. The default is 3 GB, or 25% of RAM, whichever is smaller, and never below 1 GB. `HOTFIX_HYPERLOG_CEILING_GB=0` turns the stop off. A positive number sets the ceiling in gigabytes.
6. Quit Hotfix. It prints the zip path. If it does not, run `hotfix hyperlog`.
7. Open the README inside the zip. Confirm no secrets are present. Send the zip.

The bundle can contain chat text and file paths from the reproduction. It does not contain the contents of your files. Do not send `~/.hotfix/secrets.json` or `.env` files.

`hotfix hyperlog off` stops later launches from recording. Old records stay until you delete them. Hotfix keeps the newest 10.

Inside a recording session, `/hyperlog` shows the record folder. `/hyperlog mark the UI froze here` drops a timestamp.

## For support

Ask for a Hyperlog zip when the report is a hang, a missing reply, memory growth, a crash, the wrong folder, a runaway tool, or a failure that does not reproduce in the lab.

Do not ask for it for a typo in a reply, a theme preference, or a missing feature.

Send this script:

1. Stay on the failing version unless support asks you to update.
2. Open the same terminal and the same folder.
3. Run `hotfix hyperlog on`.
4. Start Hotfix and repeat the failure.
5. Run `hotfix hyperlog` and send the zip, the Hotfix version, the launch command, and one paragraph describing what you saw.

Do not ask the person to install Xcode, py-spy, Docker, or a local model.

## For the engineer

The zip opens as a directory of text files. Start with `README.md` and `analysis.json`. `processes.jsonl` is the primary series. `session-events.jsonl` is the conversation timeline. `marks.jsonl` shows whether `submit` reached the engine host. `audit-<pid>.jsonl` lists opens in order. `python-stacks-*.txt` holds Python frames.

On receipt, the bundle should answer:

1. What machine, OS, RAM, Hotfix version, generation, Python, cwd, argv, provider, and model?
2. Which pids existed, and which role did each have?
3. Did a reply or turn result arrive?
4. Which pid's memory moved, and did resident size and footprint agree?
5. What was that pid doing in Python stacks?
6. Which files or commands were active?
7. Did the safety stop fire, and at what threshold?
8. Which probes failed, so which questions remain open?
9. Does this match a known lab reproduction, or did the lab change cwd, prompt, or terminal?

Automatic README text stays on observed facts. A stack class is not a root-cause claim.

## Platform gaps

- macOS records resident size and physical footprint through `proc_pid_rusage`, and open files through `lsof`.
- Linux records RSS, PSS, swap, and open files from `/proc`.
- Windows records the manifest, session events, marks, and in-process probes. Process sampling is recorded as not available on this platform.
- Native `vmmap`, `heap`, and `sample` dumps are not part of this version.
- Hyperlog does not attach to a Hotfix process that is already running.
- Hyperlog does not upload the zip.
