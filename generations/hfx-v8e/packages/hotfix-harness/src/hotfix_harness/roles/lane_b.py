"""V8A Lane B helpers: an advisory Scout lease and path-seeded Scout.

Lane B is a large workspace (more than 25 tracked files) where Scout localizes first and a
builder edits second. V7C turned Scout's guess into a hard ``allowed_paths`` lease. When the
guess missed a caller, the builder was denied the write, the lease widened by retry, and the
turn lost most of its budget (the SAGE-50 matrix recorded this as the main Lane B failure).
V8A keeps Scout's paths as a hint and removes the lock, in two small pure functions:

* ``apply_advisory_lease`` moves Scout's narrowed paths into the objective as "likely files"
  and returns a whole-workspace lease. Protected baseline tests stay protected by the write
  guard, and a person's exclusions ("stay out of private/") stay hard because they are
  enforced by ``resolve_workspace_path`` before any lease is consulted.
* ``task_named_paths`` finds files the task text names that really exist in the workspace, so
  Scout can start from them instead of rediscovering them. Only a workspace-verified path fact
  seeds Scout; task wording never decides the lane.
"""

import os
import re

from hotfix_harness.relpath import normalize_rel_path
from hotfix_harness.tools.common import path_is_excluded

# A path-looking token: has a slash, or ends in a short file extension.
_PATH_TOKEN_RE = re.compile(r"/?[\w.@+\-]+(?:/[\w.@+\-]+)+|[\w\-]+(?:\.[A-Za-z0-9]{1,6})+")
_INTERNAL_PREFIXES = (".git/", ".hotfix/", ".tfc/", "node_modules/")
# The task statement and the container shim are named in almost every eval prompt.
# They are not targets, and seeding them sent Scout at the prompt file itself.
_SEED_EXCLUDED_BASENAMES = frozenset(["TASK.md", "tb_exec"])


def apply_advisory_lease(derived, objective):
    """Turn Scout's narrowed path lease into a hint inside a whole-workspace lease.

    ``derived`` is the dict ``_derive_builder_lease_from_scout_map`` returns. The narrowed
    ``allowed_paths`` move into ``objective`` as a "Likely files (advisory, not a limit)"
    block and the lease becomes ``["**"]``.

    Returns ``(allowed_paths, objective_with_hint)``. When Scout narrowed nothing (the lease
    is already ``["**"]``) there is nothing to hint and the objective is unchanged.

    Example: ``apply_advisory_lease({"allowed_paths": ["pkg/a.py"]}, "Fix it.")`` returns
    ``(["**"], "Fix it.\\n\\n## Likely files (advisory, not a limit)\\n...- pkg/a.py")``.
    """
    narrowed = [str(path) for path in (derived or {}).get("allowed_paths") or [] if str(path).strip()]
    if not narrowed or narrowed == ["**"]:
        return ["**"], objective
    lines = "\n".join("- %s" % path for path in narrowed)
    hint = (
        "## Likely files (advisory, not a limit)\n"
        "Scout expects the change to live in these paths. You may edit any other file the task "
        "requires, for example a caller of a function you change.\n%s" % lines
    )
    return ["**"], "%s\n\n%s" % (objective, hint)


def task_named_paths(text, cwd, exclude_roots=None, max_paths=8):
    """Return workspace-relative files that ``text`` names and that exist under ``cwd``.

    Each path-looking token is normalized, resolved against ``cwd`` (an absolute path inside
    the workspace is accepted), and kept only when it is a real file that is not inside a
    person-excluded root and not internal state (``.git``, ``.hotfix``, ``.tfc``,
    ``node_modules``). Order of first mention is kept, duplicates collapse, and at most
    ``max_paths`` are returned.

    Example: for the task "fix the retry bug in src/client.py and update the docs" in a
    workspace that holds ``src/client.py``, the result is ``["src/client.py"]``. A token like
    ``e.g.`` or a file that does not exist adds nothing.
    """
    if not text or not cwd:
        return []
    root_real = os.path.realpath(os.path.abspath(cwd))
    found = []
    for match in _PATH_TOKEN_RE.finditer(str(text)):
        token = match.group(0).rstrip(".,;:")
        rel = normalize_rel_path(token, cwd=root_real)
        if not rel or rel.startswith("/") or rel.startswith("../"):
            continue
        if rel.startswith(_INTERNAL_PREFIXES):
            continue
        if os.path.basename(rel) in _SEED_EXCLUDED_BASENAMES:
            continue
        candidate = os.path.join(root_real, rel)
        if not os.path.isfile(candidate):
            continue
        if path_is_excluded(candidate, exclude_roots):
            continue
        if rel not in found:
            found.append(rel)
        if len(found) >= max_paths:
            break
    return found
