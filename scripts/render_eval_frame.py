#!/usr/bin/env python3
"""Print what a scored eval session of one generation sends the model first.

The eval frame is the part of a harness a benchmark measures: the system
prompt, the tool declarations in order, and the project-instruction rule. A
generation built for interactive capability should leave its parent's eval
frame untouched, and this script is how that claim is checked.

Each generation is rendered in its own subprocess, because two generations
cannot share one Python process. The output is one JSON object with sorted
keys, so two frames compare with a plain equality test::

    python3 scripts/render_eval_frame.py neo-03a > /tmp/a.json
    python3 scripts/render_eval_frame.py neo-04b > /tmp/b.json
    diff /tmp/a.json /tmp/b.json
"""

import json
import os
import subprocess
import sys
import tempfile
from pathlib import Path


REPO = Path(__file__).resolve().parent.parent

# Runs inside the generation under test. It builds the eval prefix for a fixed
# workspace holding two instruction files, and lists the owner's eval tools.
_RENDER = r"""
import inspect, json, os, sys, tempfile
from hotfix_harness.neo import context
from hotfix_harness.neo.agent import new_agent
from hotfix_harness.neo.policy import policy_for
from hotfix_harness.neo.tools import tool_schemas

root = tempfile.mkdtemp()
with open(os.path.join(root, "AGENTS.md"), "w") as handle:
    handle.write("agents rule\n" + "x" * 7000)
with open(os.path.join(root, "CLAUDE.md"), "w") as handle:
    handle.write("claude rule\n")
policy = policy_for({"profile": "eval"})
frame = policy.get("frame")
takes_frame = "frame" in inspect.signature(context.build_system_prefix).parameters
if takes_frame:
    prefix = context.build_system_prefix(root, frame=frame)
else:
    prefix = context.build_system_prefix(root)
owner = new_agent("owner", "owner", prefix)
if frame:
    owner["frame"] = frame
# The workspace path and the date change from run to run; only the rules matter.
prefix = prefix.replace(root, "<workspace>")
lines = [line for line in prefix.splitlines() if not line.startswith("- Date: ")]
print(json.dumps({
    "system_prefix": "\n".join(lines),
    "tools": tool_schemas(owner),
    "clone_rule": policy.get("clones_at_reply") or ("outlive" if policy.get("clones_outlive_reply") else "stop"),
}, indent=2, sort_keys=True))
"""


def render(generation_id, python_bin=None):
    """Return the eval frame of ``generations/<generation_id>`` as a dict."""
    package = REPO / "generations" / generation_id / "packages" / "hotfix-harness" / "src"
    if not package.is_dir():
        raise FileNotFoundError("no generation folder for %s" % generation_id)
    env = dict(os.environ)
    env["PYTHONPATH"] = str(package)
    env["PYTHONDONTWRITEBYTECODE"] = "1"
    with tempfile.TemporaryDirectory(prefix="hotfix-frame-home-") as home:
        env["HOTFIX_HOME"] = home
        done = subprocess.run(
            [str(python_bin or sys.executable), "-c", _RENDER],
            env=env,
            capture_output=True,
            text=True,
            timeout=120,
        )
    if done.returncode != 0:
        raise RuntimeError("rendering %s failed:\n%s" % (generation_id, done.stderr[-2000:]))
    return json.loads(done.stdout)


def differences(frame, parent):
    """Return the names of the frame parts that differ: ``prompt``, ``tools``, ``clone_rule``."""
    out = []
    if frame["system_prefix"] != parent["system_prefix"]:
        out.append("prompt")
    if frame["tools"] != parent["tools"]:
        out.append("tools")
    if frame["clone_rule"] != parent["clone_rule"]:
        out.append("clone_rule")
    return out


def main(argv=None):
    """Print one generation's frame, or compare it with another when ``--against`` is given."""
    args = list(sys.argv[1:] if argv is None else argv)
    if len(args) == 1:
        print(json.dumps(render(args[0]), indent=2, sort_keys=True))
        return 0
    if len(args) == 3 and args[1] == "--against":
        changed = differences(render(args[0]), render(args[2]))
        print("%s against %s: %s" % (args[0], args[2], ", ".join(changed) if changed else "same eval frame"))
        return 1 if changed else 0
    sys.stderr.write("Usage: render_eval_frame.py <generation-id> [--against <parent-id>]\n")
    return 2


if __name__ == "__main__":
    sys.exit(main())
