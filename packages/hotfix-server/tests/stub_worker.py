"""A tiny worker for smoke_server.py. Answers every turn with echo: <text>."""

import json
import sys


def main():
    """Read JSON lines and write a succeeded echo result for each turn."""
    while True:
        line = sys.stdin.readline()
        if not line:
            return 0
        text = line.strip()
        if not text:
            continue
        try:
            message = json.loads(text)
        except ValueError:
            continue
        kind = message.get("kind") or ""
        if kind == "exit":
            return 0
        if kind != "turn":
            continue
        result = {
            "kind": "result",
            "turn_id": message.get("turn_id") or "",
            "state": "succeeded",
            "reply": "echo: %s" % (message.get("text") or ""),
            "error": "",
            "dollars": None,
            "changed_files": [],
            "model": "stub",
            "harness": "stub",
            "reset_session": False,
        }
        sys.stdout.write(json.dumps(result) + "\n")
        sys.stdout.flush()
    return 0


if __name__ == "__main__":
    sys.exit(main())
