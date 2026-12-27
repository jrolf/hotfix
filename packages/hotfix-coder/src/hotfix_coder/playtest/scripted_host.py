"""Host a NEO generation for a scripted probe: the real engine host with a fake model.

A NEO generation runs in a child process (``engine_host.py``), so a scripted probe cannot hand it a model object. This file is run in that child instead of the host: it swaps the harness's model builder for the scripted one and then serves the engine exactly as a normal launch does. It may import only the standard library and ``hotfix_harness``; the two sibling files it needs are loaded by path.
"""

import importlib.util
import json
import os
import sys


HERE = os.path.dirname(os.path.abspath(__file__))
SCRIPT_ENV = "HOTFIX_PLAYTEST_AGENT"


def _load(name, path):
    """Load one source file as a module without importing its package."""
    spec = importlib.util.spec_from_file_location(name, path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def main():
    """Serve the engine with the model builder replaced by the script."""
    # Run by path, Python puts this folder first; its modules must not shadow others.
    sys.path[:] = [entry for entry in sys.path if os.path.abspath(entry or ".") != HERE]
    scripted = _load("playtest_scripted", os.path.join(HERE, "scripted.py"))
    host = _load("playtest_engine_host", os.path.join(os.path.dirname(HERE), "engine_host.py"))

    from hotfix_harness import session_factory

    agent = json.loads(os.environ.get(SCRIPT_ENV) or "{}")
    llm = scripted.ScriptedConversationLLM(
        scripted.compile_replies(agent.get("replies")),
        delay_s=float(agent.get("delay_s") or 0),
    )

    def builder(role=None):
        """Return the scripted model for every role."""
        return llm, {"provider": "scripted", "model": "scripted", "name": "Scripted", "cost": {}}

    session_factory.make_runtime_llm_builder = lambda config: builder
    return host.main()


if __name__ == "__main__":
    sys.exit(main())
