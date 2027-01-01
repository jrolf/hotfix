# hotfix-server

Opt-in background server for Hotfix. It watches Telegram bots, runs agent turns in child processes, and answers a local control API. It imports only the Python standard library. Installing Hotfix puts the code on disk. Nothing starts until a person turns the server on.

```bash
pip install hotfix-server
```

A normal Hotfix install already brings this package, because `hotfix-coder` pins it. The command a person uses is `hotfix server`. See [`docs/SERVER.md`](../../docs/SERVER.md).

The server stays off after a reboot or a logout. Sleep and wake leave it running. Memory is capped at 5 GB for the whole process tree.

The import package is [`src/hotfix_server/`](src/hotfix_server/README.md).
