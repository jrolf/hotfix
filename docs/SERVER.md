# Hotfix server

Status: governing guide for the opt-in Hotfix server.
Scope: `hotfix-server`, the `hotfix server` command, Telegram text chat, and the files under the server home.
Read this before turning the server on, adding a bot, or changing a limit.

The Hotfix server is a background process that stays up after Hotfix Coder closes. It watches Telegram bots, runs agent turns in child processes, and answers a local control API. Installing Hotfix puts the code on disk. Nothing starts until a person turns the server on.

## Turn it on and off

In a terminal:

```text
hotfix server up
hotfix server status
hotfix server down
```

The first `up` prints five consent sentences. Type `yes` to accept. Later starts ask `Turn the Hotfix server on? [y/N]`. There is no flag that skips the confirmation. The command refuses when there is no interactive terminal.

In Hotfix Coder, the satellite-dish icon in the top bar, or `/server`, opens the Server area. The first start there shows the same five consent sentences. The click is the approval.

`hotfix server restart` recycles a running server. `hotfix server logs` prints the tail of `core.log`. `hotfix server doctor` prints consent, the launch entry, pids, heartbeat age, health, the bound port, token mode, settings, memory against the ladder, each bot's token and poll health, queue depth, and today's spend. `hotfix server status` prints on or off, then budget, bots, and queue depth when the server is on.

An agent that asks to turn the server on, turn it off, or add a bot writes a proposal. The open Coder window shows a card. With no window, the command refuses and asks the person to run it in a terminal.

## Logout, reboot, sleep

The server stays running after the terminal and Hotfix Coder close. Sleep and wake leave it running. Logout and reboot turn it off. Nothing on disk starts it again. After you log back in, `hotfix server status` says off until you turn it on.

On macOS the launch entry is a plist under the server home, loaded with `launchctl bootstrap` into the current GUI login session. It is never written to `~/Library/LaunchAgents`.

## Add and pair a bot

```text
hotfix server bot add
hotfix server bot pair <id>
```

`bot add` reads the token from a hidden prompt, never from an argument. The token is saved in `secrets.json`. Then send the six digit pairing code to the bot from Telegram. The first account that sends the code becomes the owner. Later accounts that send a fresh code become members.

`hotfix server bot list`, `bot remove`, `bot pause`, and `bot resume` manage registered bots. `hotfix server chats` lists conversations. `hotfix server chat show`, `chat stop`, `chat new`, `chat pause`, and `chat resume` act on one conversation.

A stranger gets `This bot is private.` at most once a minute. Group chats and messages from other bots are recorded and not answered. Photos, voice notes, and files get `Only text messages are supported for now.`

## Cold and warm

Each bot is cold or warm on its own.

| Mode | How the bot is watched | Reply latency |
| --- | --- | --- |
| Cold | One sweeper checks every cold bot about every 10 seconds | Up to 10 seconds to notice the first message |
| Warm | The bot holds a long poll of about 25 seconds | Near instant |

A user message warms the bot. The bot cools after one hour with no user message and no running turn. Both numbers are settings.

## Limits

| Limit | Default |
| --- | --- |
| Idle memory, keeper plus core | Design target under 150 MB. Recycle the core at 400 MB. The keeper ends it at 500 MB. |
| Total memory | Never above 5 GB. New workers wait at 3.5 GB. Idle workers end at 4.0 GB. The largest worker ends at 4.5 GB. |
| Turn wall time | 600 seconds |
| Running turns at once | 2 |
| Resident idle workers | 2 |
| Worker idle time | 600 seconds |
| Worker memory cap | 1536 MB |
| Waiting messages per conversation | 5 |
| Waiting messages in total | 50 |
| Turns per conversation per hour | 30 |
| Daily spend | 5 dollars, when the price is known |
| Failed turns in a row before pause | 3 |
| Telegram messages per turn | 10 |

## Files

Everything lives under `<HOTFIX_HOME>/server/`, usually `~/.hotfix/server/`.

```text
server.json      settings and the consent record
runtime.json     state, pids, port, version, started time
heartbeat        touched every 5 seconds
server.lock      held by the running core
control.token    mode 0600
spend.json       dollars by day
events.jsonl     audit trail
launch/          the launch entry for this login
logs/            keeper.log, core.log, worker logs
bots/<bot id>/   bot.json, cursor.json, and chats
```

A conversation folder holds `chat.json`, `queue.json`, `lease.json`, `messages.jsonl`, `turns.jsonl`, `session/`, and `work/`.

## Commands

| Command | What it does |
| --- | --- |
| `hotfix server status` | On, off, or not set up, with budget, bots, and queue depth when on |
| `hotfix server up` | Consent, confirm, start |
| `hotfix server down` | Stop |
| `hotfix server restart` | Recycle the core |
| `hotfix server logs` | Tail a log |
| `hotfix server doctor` | Local checks |
| `hotfix server bot add` | Register a token |
| `hotfix server bot list` | List bots |
| `hotfix server bot pair <id>` | Print a pairing code |
| `hotfix server chats` | List conversations |
| `hotfix server key mint` | Mint a key. The raw key is shown once. |
| `hotfix server key list` | List keys by label and last use |
| `hotfix server key revoke <id>` | Revoke a key |
| `hotfix server hook add <id>` | Add a webhook. Default action is inbox. |
| `hotfix server hook list` | List hooks |
| `hotfix server hook remove <id>` | Remove a hook |
| `hotfix server send <bot> <chat> <text>` | Send one message to one conversation |

Ingress is off until it is turned on. It listens on loopback. A request needs a valid `hfx_key_` key. Every invalid key gets the same `401`. `POST /v1/hooks/<id>` stores the event and answers `202`.

A Coder window can take a conversation with Take over or Continue in Coder. The lease lasts 60 seconds unless the window renews it. Continue opens the conversation's own session folder, so desk and phone share one session.

## Platforms

The macOS path is the one this version is built and checked on. Linux and Windows have launch text and, on Windows, process sampling written, but they have not been run end to end. Treat Linux and Windows as untested until those passes are done.

## Soak

`python3 scripts/server_soak.py` runs the server idle for 24 hours and under scripted load for one hour. It fails if idle memory passes 500 MB or CPU passes 10 percent. A shorter check uses `--idle-seconds` and `--load-seconds`.

## Disk

The server folder is capped at 500 MB. Oldest inbox files go first, then oldest logs.

## Not built yet

Images, audio, group chats, and agent-to-agent talk are out of this version.
