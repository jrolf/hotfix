---
name: server
trigger: Hotfix server, Telegram bot, turn the server on or off, pair a bot, server status
interactive_only: true
---

# Hotfix server

The Hotfix server is an opt-in background process. It stays up after Hotfix Coder closes, watches Telegram bots, and runs agent turns. It is off until a person turns it on.

Read status with `hotfix server status`. Read health with `hotfix server doctor`. Those commands are safe from this shell.

Every change is a proposal. Do not try to start, stop, add a bot, mint a key, or turn ingress on yourself. Run the matching `hotfix server` command. If a Coder window is open, the person sees a card and clicks. If no window is open, the command says so and stops.

The person can also open the Server area from the satellite-dish icon in the top bar, or with `/server`.
