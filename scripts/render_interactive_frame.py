#!/usr/bin/env python3
"""Print the interactive tool names, prompt hash, and settings for one generation.

The interactive frame is what a person at the keyboard gets: the system
prompt, the tool names in the order the model sees them, and the resolved
interactive settings. A later generation must keep every parent tool. This
script is how that claim is checked.

Each generation is rendered in its own subprocess, because two generations
cannot share one Python process. A variant id renders from its parent
folder with that profile selected.

Usage::

    python3 scripts/render_interactive_frame.py neo-05
"""

import json
import os
import subprocess
import sys
import tempfile
from pathlib import Path


REPO = Path(__file__).resolve().parent.parent


def _variant_folder_map():
    """Return ``{variant_id: parent_folder_id}`` from every GENERATION.json."""
    mapping = {}
    generations = REPO / "generations"
    if not generations.is_dir():
        return mapping
    for folder in generations.iterdir():
        doc_path = folder / "GENERATION.json"
        if not doc_path.is_file():
            continue
        try:
            doc = json.loads(doc_path.read_text(encoding="utf-8"))
        except ValueError:
            continue
        parent_id = str(doc.get("id") or folder.name)
        for row in doc.get("variants") or []:
            named = row.get("id") if isinstance(row, dict) else row
            vid = str(named or "").strip()
            if vid:
                mapping[vid] = parent_id
    return mapping

# Runs inside the generation under test. It builds an interactive owner,
# attaches the extras tools a person sees, and prints one JSON object.
_RENDER = r"""
import hashlib, json, os, sys, tempfile
from hotfix_harness.neo.agent import new_agent
from hotfix_harness.neo.context import build_system_prefix
from hotfix_harness.neo.policy import policy_for
from hotfix_harness.neo.tools import tool_schemas

root = tempfile.mkdtemp()
config = {"profile": "interactive"}
profile = os.environ.get("NEO_PROFILE") or ""
if profile:
    config["neo_profile"] = profile
policy = policy_for(config)
frame = policy.get("frame") or "delegate_first"
try:
    prefix = build_system_prefix(root, frame=frame)
except TypeError:
    prefix = build_system_prefix(root)
owner = new_agent("owner", "owner", prefix)
owner["frame"] = frame
# A real interactive session attaches extras after the kernel tools. Older
# folders without session_factory still render the kernel list.
try:
    from hotfix_harness.session_factory import build_session
    session = build_session(root, config, home_dir=os.environ.get("HOTFIX_HOME"))
    tools_fn = (session.extras or {}).get("tools")
    if callable(tools_fn):
        owner["extra_tools"] = tools_fn(owner, session.mode) or []
except Exception:
    pass
# The workspace path and the date change from run to run; only the rules matter.
stable = prefix.replace(root, "<workspace>")
lines = [line for line in stable.splitlines() if not line.startswith("- Date: ")]
stable = "\n".join(lines)
tools = [schema["function"]["name"] for schema in tool_schemas(owner)]
print(json.dumps({
    "tools": tools,
    "prompt_hash": hashlib.sha256(stable.encode("utf-8")).hexdigest(),
    "settings": policy,
}, sort_keys=True))
"""


def folder_for(generation_id):
    """Return the generation folder that holds ``generation_id``'s source."""
    return _variant_folder_map().get(generation_id, generation_id)


def render(generation_id, python_bin=None):
    """Return the interactive frame dict for ``generation_id``.

    Example::

        frame = render("neo-05")
        frame["tools"][0]
        'delegate'
    """
    folder_id = folder_for(generation_id)
    src = REPO / "generations" / folder_id / "packages" / "hotfix-harness" / "src"
    if not src.is_dir():
        raise FileNotFoundError("no generation folder for %s" % generation_id)
    env = dict(os.environ)
    env["PYTHONPATH"] = str(src)
    env["PYTHONDONTWRITEBYTECODE"] = "1"
    if generation_id in _variant_folder_map():
        env["NEO_PROFILE"] = generation_id
    else:
        env.pop("NEO_PROFILE", None)
    with tempfile.TemporaryDirectory(prefix="hotfix-interactive-home-") as home:
        env["HOTFIX_HOME"] = home
        proc = subprocess.run(
            [str(python_bin or sys.executable), "-c", _RENDER],
            env=env,
            capture_output=True,
            text=True,
            timeout=60,
        )
    if proc.returncode != 0:
        raise RuntimeError("rendering %s failed:\n%s" % (generation_id, (proc.stderr or proc.stdout)[-2000:]))
    return json.loads(proc.stdout.strip().splitlines()[-1])


def main(argv=None):
    """Print one generation's interactive frame as JSON."""
    args = list(sys.argv[1:] if argv is None else argv)
    if len(args) != 1:
        sys.stderr.write("Usage: python3 scripts/render_interactive_frame.py <id>\n")
        return 2
    print(json.dumps(render(args[0]), indent=2, sort_keys=True))
    return 0


if __name__ == "__main__":
    sys.exit(main())
