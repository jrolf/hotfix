"""Server proposals: an agent asks, a Coder window shows a card, a person clicks.

Files live under ``<HOTFIX_HOME>/server/proposals/``. The interface takes the
ones meant for its ``HOTFIX_CLIENT_ID``. This module may import ``hotfix_server``.
"""

import os
import time

from hotfix_server import store


def _folder(home_dir=None):
    """Return the proposals folder."""
    return os.path.join(store.server_home(home_dir), "proposals")


def save_proposal(proposal, home_dir=None):
    """Write a proposal and return it with its id."""
    proposal = dict(proposal)
    proposal["id"] = proposal.get("id") or "s%d-%d" % (time.time_ns() // 1000000, os.getpid())
    folder = _folder(home_dir)
    os.makedirs(folder, exist_ok=True)
    store.write_json(os.path.join(folder, "%s.json" % proposal["id"]), proposal)
    return proposal


def take_proposals(client_id, home_dir=None):
    """Remove and return the proposals waiting for one Hotfix window, oldest first."""
    folder = _folder(home_dir)
    if not os.path.isdir(folder):
        return []
    found = []
    for name in sorted(os.listdir(folder)):
        if not name.endswith(".json") or name.startswith("."):
            continue
        path = os.path.join(folder, name)
        proposal = store.read_json(path)
        if isinstance(proposal, dict) and proposal.get("client_id") == client_id:
            try:
                os.remove(path)
            except OSError:
                continue
            found.append(proposal)
    return found
