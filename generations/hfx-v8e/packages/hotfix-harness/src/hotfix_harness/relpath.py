"""One path normalizer for leases, exclusions, protected paths, and mutated-path lists.

Before V8A about 25 call sites normalized a workspace path with ``str(p).strip().lstrip("./")``.
``str.lstrip`` takes a *set of characters*, not a prefix, so it removed every leading ``.`` and
``/``. That one habit had three failure modes:

* An absolute lease such as ``/var/folders/.../solution.py`` became ``var/folders/.../solution.py``,
  which never matches the relative path a builder writes. A builder whose only file was
  ``solution.py`` was denied seven times in the V7 matrix.
* ``.github/workflows/ci.yml`` became ``github/workflows/ci.yml`` and ``.env.example`` became
  ``env.example``, so dot-folders never matched a lease, an exclusion, or a protected path.
* ``..`` segments lost their dots and looked like ordinary names.

``normalize_rel_path`` fixes the class once. It strips only literal ``./`` prefixes, converts
backslashes, and, when it is given the workspace root, turns an absolute path inside that root
into a workspace-relative one. This module imports only the standard library so every other
module (config, tools, roles, graph, ext, prompt) can use it without an import cycle.
"""

import os


def normalize_rel_path(path, cwd=None):
    """Return ``path`` as a clean workspace-relative string with forward slashes.

    Args:
        path: a path-like value or ``None``. Surrounding whitespace is stripped.
        cwd: optional workspace root. When given, an absolute ``path`` that lies inside
            that root (compared both as written and with symlinks resolved, so macOS
            ``/var`` and ``/private/var`` agree) becomes relative to it. An absolute path
            outside the root is returned unchanged, so it can never match a relative lease.

    Returns:
        The normalized string. ``""`` for an empty path, ``"."``, or ``"./"``.

    Examples::

        >>> normalize_rel_path("./src/app.py")
        'src/app.py'
        >>> normalize_rel_path(".github/workflows/ci.yml")
        '.github/workflows/ci.yml'
        >>> normalize_rel_path("../x.py")
        '../x.py'
        >>> normalize_rel_path("/ws/solution.py", cwd="/ws")
        'solution.py'
    """
    out = str(path or "").strip().replace("\\", "/")
    while out.startswith("./"):
        out = out[2:]
    if out == ".":
        return ""
    if cwd and out.startswith("/"):
        out = _relative_to_root(out, cwd)
    return out


def _relative_to_root(absolute, cwd):
    """Return ``absolute`` relative to ``cwd`` when it lies inside it, else ``absolute``."""
    roots = {os.path.abspath(cwd), os.path.realpath(cwd)}
    spellings = [absolute]
    if absolute.startswith("/private/"):
        spellings.append(absolute[len("/private"):])
    for root in roots:
        clean_root = root.replace(os.sep, "/").rstrip("/")
        for spelling in spellings:
            if spelling == clean_root:
                return ""
            if spelling.startswith(clean_root + "/"):
                return spelling[len(clean_root) + 1:]
    return absolute
