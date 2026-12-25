"""Serve the real V4b engine over stdio JSONL RPC, driven by the scripted fake model.

This is a test fixture for clients (the Harness IDE's JsonlDriver in particular). It
behaves exactly like ``bin/hotfix --mode rpc`` except that the model is
``ScriptedConversationLLM`` playing ``conversation_fixtures.CONVERSATION_SCRIPT`` followed by
``PLAN_SCRIPT`` (plan mode: propose, then "Build it"), so a client can run the whole
scripted conversation offline and for free.

Usage (from this project root, with the project venv):

    .venv/bin/python tests/scripted_rpc_harness.py --cwd /path/to/repo --sessions-dir /tmp/s

``--resume <id>`` reopens a saved session before serving, like the real CLI.
``--session-mode <mode>`` sets the starting mode of a new session; unlike the real CLI,
a resumed session keeps its saved mode, which is what the resume tests check.
"""

import argparse
import json
import os
import sys

PROJECT_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if PROJECT_ROOT not in sys.path:
    sys.path.insert(0, PROJECT_ROOT)

from tests.conversation_fixtures import CONVERSATION_SCRIPT, PLAN_SCRIPT, ScriptedConversationLLM, _make_session  # noqa: E402
from hotfix_harness.rpc.rpc_server import StudioRPCServer  # noqa: E402


def main():
    """Parse flags, build the scripted session, and serve JSONL until stdin closes.

    Commands are handled on the reader thread, the same way run_stdio_rpc_server does;
    turns run on the SessionEngine worker thread and stream records as they happen.
    """
    parser = argparse.ArgumentParser(description="Scripted V4b JSONL RPC harness.")
    parser.add_argument("--cwd", required=True)
    parser.add_argument("--sessions-dir", required=True)
    parser.add_argument("--resume", default="")
    parser.add_argument("--session-mode", default="")
    args = parser.parse_args()

    llm = ScriptedConversationLLM(CONVERSATION_SCRIPT + PLAN_SCRIPT)
    extra = {"session_mode": args.session_mode} if args.session_mode else None
    session = _make_session(args.cwd, llm, extra)
    server = StudioRPCServer(session=session, out_stream=sys.stdout, sessions_dir=args.sessions_dir)
    if args.resume:
        server.engine.load_session(args.resume)

    for raw_line in sys.stdin:
        stripped = raw_line.strip()
        if not stripped:
            continue
        try:
            command = json.loads(stripped)
        except ValueError:
            continue
        if isinstance(command, dict):
            server.handle_command(command)
    return 0


if __name__ == "__main__":
    sys.exit(main())
