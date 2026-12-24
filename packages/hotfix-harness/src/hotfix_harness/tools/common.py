"""Shared path-confinement, dual-root ``@self/`` read access, path-lease, and pre-ingestion shaping."""

import fnmatch
import json
import os
import re

from hotfix_harness.config import hotfix_home, is_unscoped_workspace
from hotfix_harness.mmu.shaper import shape_and_ingest_observation
from hotfix_harness.sovereignty.redact import redact_text


class ToolError(Exception):
    """Raised by workspace tools on user-correctable validation, lease, or filesystem errors."""


_FORBIDDEN_SELF_BASENAMES = frozenset({
    "secrets.json",
    ".env",
    ".env.local",
    ".env.production",
    "id_rsa",
    "id_ed25519",
})

_FORBIDDEN_SELF_SUFFIXES = (".pem", ".key", ".p12", ".pfx")

# The Version Forge names every build ``hotfix-<slug>`` and validates the slug with this
# same pattern, so a path label that fails it can never name a real build directory.
_FORGE_VERSION_RE = re.compile(r"^[a-zA-Z0-9][a-zA-Z0-9._-]{0,48}$")


def harness_package_root():
    """Return the real filesystem directory of the active ``hotfix_harness`` package (``@self``)."""
    return os.path.realpath(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))


# Labels that resolve outside the workspace. Search tools keep these prefixes
# on result paths so a hit inside the engine, the terminal UI, or Studio is
# not rewritten as a workspace-relative path.
EXTERNAL_READ_PREFIXES = ("@self", "@coder", "@studio", "@forge", "~/.hotfix")


def _package_dir(module_name):
    """Return the real directory of ``module_name`` without importing it.

    ``find_spec`` reads the location only. A missing distribution returns
    ``None``, which is how a harness-only process reports that ``@coder/``
    or ``@studio/`` is not available. The package body is not executed.
    """
    import importlib.util

    spec = importlib.util.find_spec(module_name)
    origin = getattr(spec, "origin", None) if spec is not None else None
    if not origin or origin == "namespace":
        return None
    return os.path.realpath(os.path.dirname(origin))


def coder_package_root():
    """Return the directory of the ``hotfix_coder`` package on ``sys.path``, or ``None``.

    ``importlib.util.find_spec`` reads the package location without importing
    it, so the harness never executes the interface. A harness-only process
    (no coder distribution installed) returns ``None`` and ``@coder/`` is
    simply unavailable. The path is the package this process would import,
    which in a playtest container is the mounted working tree rather than a
    sibling of the v5c export.
    """
    return _package_dir("hotfix_coder")


def studio_package_root():
    """Return the directory of the ``hotfix_studio`` package, or ``None``.

    Same contract as ``coder_package_root``: this is the Studio tree the
    running process would import, and locating it does not import Studio.
    ``@studio/`` reads are unavailable when the browser IDE is not installed.
    """
    return _package_dir("hotfix_studio")


def normalize_forge_version(raw_version):
    """Return the bare forge slug for ``raw_version``, or raise ``ToolError``.

    The Version Forge stores a build as ``<HOTFIX_HOME>/versions/hotfix-<slug>``
    and validates the slug with ``^[a-zA-Z0-9][a-zA-Z0-9._-]{0,48}$``. Repeating
    that rule here means a path label can never smuggle ``..`` or a separator
    into a filesystem join. An optional ``hotfix-`` prefix is accepted because
    the manifest id carries it.
    """
    slug = str(raw_version or "").strip()
    if slug.lower().startswith("hotfix-"):
        slug = slug[len("hotfix-"):]
    if not slug or not _FORGE_VERSION_RE.match(slug):
        raise ToolError(
            "Path denied: %r is not a forge version slug. Use '@forge/<version>/...' with letters, "
            "digits, dots, underscores, or hyphens (for example '@forge/0.12.1/src/hotfix_harness')."
            % raw_version
        )
    return slug


def forge_build_root(version, home_dir=None):
    """Return the real path of ``<HOTFIX_HOME>/versions/hotfix-<version>`` when it exists.

    Imported lazily because ``version_forge`` imports this module for
    ``harness_package_root``; a module-level import would close the cycle.
    """
    from hotfix_harness.ext.version_forge import versions_root

    slug = normalize_forge_version(version)
    build_root = os.path.realpath(
        os.path.join(versions_root(home_dir=home_dir), "hotfix-%s" % slug)
    )
    if not os.path.isdir(build_root):
        raise ToolError(
            "Path denied: forged version %r does not exist under %s. Fork it first with "
            "manage_harness_version(action='fork', version=%r)."
            % (slug, versions_root(home_dir=home_dir), slug)
        )
    return build_root


def forge_build_is_active(build_root):
    """Return True when ``build_root`` carries the ``hotfix_harness`` package now running.

    A forge is an inert copy on disk; the running tree is whatever Python
    imported. Comparing the two real paths is what lets the lease refuse an
    edit that would silently do nothing until the next restart.
    """
    build_package = os.path.realpath(os.path.join(build_root, "src", "hotfix_harness"))
    return build_package == harness_package_root()


def _forge_constitutional_violation(build_root, target_real):
    """Return the frozen path ``target_real`` would edit inside a forge, or ``''``.

    ``test_harness_version`` re-checks the whole diff after the fact, which
    stops activation but leaves the edit on disk. Refusing at the lease is the
    same rule applied where the write happens, so a builder gets a clear answer
    instead of a later failing test.
    """
    from hotfix_harness.ext.evolution import check_constitutional_guard

    build_prefix = os.path.join(build_root, "src") + os.sep
    if not target_real.startswith(build_prefix):
        return ""
    package_rel = os.path.relpath(target_real, build_prefix).replace(os.sep, "/")
    violations = check_constitutional_guard([package_rel])
    return violations[0] if violations else ""


def _is_sensitive_secret_path(target_real):
    """Return True if ``target_real`` names a credential store or private key file."""
    base = os.path.basename(target_real).lower()
    if base in _FORBIDDEN_SELF_BASENAMES or base.startswith(".env."):
        return True
    if base.endswith(_FORBIDDEN_SELF_SUFFIXES):
        return True
    return False


def check_abort(runtime_ctx):
    """Raise ``ToolError`` immediately if the active run's cancel event is set."""
    cancel = (runtime_ctx or {}).get("cancel")
    if cancel is not None and hasattr(cancel, "is_set") and cancel.is_set():
        raise ToolError("Operation aborted.")


def resolve_scratch_root(config=None, env=None):
    """Return the active per-trial private scratch directory when configured, else ``None``.

    Reads ``config['scratch_root']`` or ``HOTFIX_SCRATCH_DIR`` so ``/tmp`` writes and scratch
    probes stay isolated per trial and never enter workspace ``git diff`` or shared host ``/tmp``.
    Never consults ``eval_enforcement`` directly on generic system ``TMPDIR``, keeping
    interactive conversation wire prompts 100% invariant and preserving ``_verifier_scratch_dir``
    fallback when ``HOTFIX_SCRATCH_DIR`` is unset.
    """
    cfg = config if isinstance(config, dict) else {}
    cfg_scratch = str(cfg.get("scratch_root") or "").strip()
    if cfg_scratch:
        return os.path.realpath(os.path.abspath(cfg_scratch))
    env_map = env if isinstance(env, dict) else os.environ
    explicit = str(env_map.get("HOTFIX_SCRATCH_DIR") or "").strip()
    if explicit:
        return os.path.realpath(os.path.abspath(explicit))
    return None


def is_scratch_rel_label(rel_path):
    """Return True when ``rel_path`` is a ``@scratch/...`` label inside the trial scratch root."""
    s = str(rel_path or "").strip()
    return s == "@scratch" or s.startswith("@scratch/")


def rewrite_shell_tmp_to_scratch(command, scratch_root, keep_existing=False):
    """Rewrite host ``/tmp`` and ``/private/tmp`` tokens in ``command`` to ``scratch_root``.

    Leaves container wrapper commands (``./tb_exec`` / ``docker exec``) untouched because
    ``/tmp`` inside a container refers to the container's own filesystem.

    ``keep_existing`` leaves a path alone when it already exists on the host. A person
    who asks an interactive session to read ``/tmp/server.log`` means that file, while
    a probe the session is about to create still lands in its scratch folder.
    """
    cmd_str = str(command or "")
    if not cmd_str or not scratch_root:
        return cmd_str
    if "tb_exec" in cmd_str or "docker exec" in cmd_str or "docker compose" in cmd_str:
        return cmd_str
    s_real = os.path.abspath(scratch_root).rstrip("/")
    if s_real in ("/tmp", "/private/tmp"):
        return cmd_str
    import re as _re

    def _sub_tmp(match):
        if keep_existing:
            rest = _re.match(r"""[^\s'";&|><)]*""", cmd_str[match.end():]).group(0)
            if os.path.exists(match.group(0)[len(match.group(1)):] + rest):
                return match.group(0)
        return match.group(1) + s_real

    # Match `/private/tmp` or `/tmp` preceded by start-of-string, whitespace, quotes, `=`, `>`, `<`, `(`, `:`.
    # Replace only the `/private/tmp` or `/tmp` prefix; the lookahead keeps any `/subpath` intact in place.
    return _re.sub(
        r"""(^|[\s'"=><(:])(?:/private/tmp|/tmp)(?=$|/|\s|['";&|><)])""",
        _sub_tmp,
        cmd_str,
    )


def _resolve_named_package_alias(path_arg, raw, allow_self_read):
    """Resolve ``@coder/`` or ``@studio/`` to the installed package tree.

    Both trees are read-only in the running process. A write is a forge, the
    same rule ``@self/`` already enforces. Returns ``None`` when ``raw`` is
    not one of those aliases so the caller can keep walking other roots.
    """
    if raw == "@coder" or raw.startswith("@coder/"):
        alias = "@coder"
        root = coder_package_root()
        missing = "this process has no hotfix_coder package."
        write_denied = (
            "Write denied: '@coder/' active interface root is strictly read-only. "
            "Fork a version, do not edit the running tree."
        )
    elif raw == "@studio" or raw.startswith("@studio/"):
        alias = "@studio"
        root = studio_package_root()
        missing = "this process has no hotfix_studio package."
        write_denied = (
            "Write denied: '@studio/' active Studio root is strictly read-only. "
            "Fork a version, do not edit the running tree."
        )
    else:
        return None
    if not allow_self_read:
        raise ToolError(write_denied)
    if not root:
        raise ToolError("Path %r is not available: %s" % (path_arg, missing))
    sub = raw[len(alias):].lstrip("/")
    joined = os.path.join(root, sub) if sub else root
    parent_real = os.path.realpath(os.path.dirname(joined))
    target_real = (
        os.path.realpath(joined)
        if os.path.exists(joined)
        else os.path.join(parent_real, os.path.basename(joined))
    )
    if target_real != root and not target_real.startswith(root + os.sep):
        raise ToolError("Path %r escapes %s root %s." % (path_arg, alias, root))
    if _is_sensitive_secret_path(target_real):
        raise ToolError(
            "Access denied: secret or credential file %r cannot be read."
            % os.path.basename(target_real)
        )
    rel_sub = os.path.relpath(target_real, root).replace(os.sep, "/")
    rel_label = alias if rel_sub == "." else (alias + "/" + rel_sub)
    return target_real, rel_label


def resolve_workspace_path(
    cwd,
    path_arg,
    allow_self_read=False,
    allow_scratch=False,
    scratch_root=None,
    config=None,
    home_dir=None,
    engine_root=None,
    allow_forge_write=False,
):
    """Resolve ``path_arg`` inside ``cwd`` (or ``@scratch/`` / ``/tmp`` / ``@self/`` when allowed).

    When ``allow_scratch=True`` and a per-trial ``scratch_root`` is active:
      - ``@scratch/<subpath>``, ``/tmp/<subpath>``, ``/private/tmp/<subpath>``, or paths directly
        inside ``scratch_root`` resolve safely inside ``scratch_root`` and return a ``@scratch/...``
        label so ``write``, ``edit``, and ``read_slice`` work seamlessly without touching ``cwd``.
    When ``allow_self_read=True``:
      - ``@self``, ``@self/<subpath>``, or ``@self/hotfix_harness/<subpath>`` resolves inside
        ``harness_package_root()`` regardless of ``cwd``.
      - Paths inside ``hotfix_home()`` (except ``secrets.json``, ``.env``, and private keys) may be read.
    When ``allow_forge_write=True`` (write surfaces) or ``allow_self_read=True`` (read surfaces):
      - ``@forge/<version>/<subpath>`` resolves inside ``<HOTFIX_HOME>/versions/hotfix-<version>``.

    ``allow_forge_write`` is the scoped write lease for the Version Forge. A forged build is an
    inert copy, so editing it is safe only while it is not the tree this process imported. The
    lease therefore refuses the active build and the constitutional frozen paths, and it refuses
    the build manifest, which belongs to the forge rather than to the build. Nothing outside the
    resolved build root resolves at all, so the Hotfix home root stays unreachable. A read
    surface passes ``allow_self_read`` only, which keeps read access to any build on disk.
    """
    if not path_arg or not str(path_arg).strip():
        raise ToolError("path must be a non-empty string.")
    raw = str(path_arg).strip()

    eff_scratch = scratch_root or (resolve_scratch_root(config=config) if allow_scratch else None)
    if allow_scratch and eff_scratch:
        os.makedirs(eff_scratch, exist_ok=True)
        scratch_real = os.path.realpath(os.path.abspath(eff_scratch))
        mapped_sub = None
        if raw == "@scratch" or raw.startswith("@scratch/"):
            mapped_sub = raw[len("@scratch"):].lstrip("/")
        elif raw == "/tmp" or raw.startswith("/tmp/"):
            mapped_sub = raw[len("/tmp"):].lstrip("/")
        elif raw == "/private/tmp" or raw.startswith("/private/tmp/"):
            mapped_sub = raw[len("/private/tmp"):].lstrip("/")

        if mapped_sub is not None:
            joined_s = os.path.join(scratch_real, mapped_sub) if mapped_sub else scratch_real
            parent_s = os.path.realpath(os.path.dirname(joined_s))
            target_s = (
                os.path.realpath(joined_s)
                if os.path.exists(joined_s)
                else os.path.join(parent_s, os.path.basename(joined_s))
            )
            if target_s != scratch_real and not target_s.startswith(scratch_real + os.sep):
                raise ToolError("Scratch path %r escapes private trial scratch root." % path_arg)
            rel_s = os.path.relpath(target_s, scratch_real).replace(os.sep, "/")
            return target_s, ("@scratch" if rel_s == "." else ("@scratch/" + rel_s))

    if raw == "@forge" or raw.startswith("@forge/"):
        # A forged build is an inert side-by-side copy under <HOTFIX_HOME>/versions/.
        # Reading any build is safe; editing one is the whole point of the forge, and
        # only the write surfaces (edit, write, scoped shell) pass the write lease.
        if not (allow_self_read or allow_forge_write):
            raise ToolError(
                "Write denied: '@forge/' builds are read-only from this tool. Fork a version and edit "
                "it through edit, write, or a scoped shell command."
            )
        sub = raw[len("@forge"):].lstrip("/")
        if not sub:
            raise ToolError(
                "Path denied: '@forge/' needs a version. Use '@forge/<version>/<path>', for example "
                "'@forge/0.12.1/src/hotfix_harness/roles/gateway.py'."
            )
        version_part, _, rest = sub.partition("/")
        build_root = forge_build_root(version_part, home_dir=home_dir)
        joined = os.path.join(build_root, rest) if rest else build_root
        parent_real = os.path.realpath(os.path.dirname(joined))
        target_real = (
            os.path.realpath(joined)
            if os.path.exists(joined)
            else os.path.join(parent_real, os.path.basename(joined))
        )
        if allow_forge_write and forge_build_is_active(build_root):
            # Checked before the containment test because a build whose package is the running
            # one resolves through to the live tree, and "this is the running tree" is the
            # direct answer there rather than a path error.
            raise ToolError(
                "Write denied: forged build %r is the tree this process is running, so it is "
                "read-only. A change to the running tree is a forge: fork a new version and edit "
                "it under '@forge/<new version>/'." % version_part
            )
        if target_real != build_root and not target_real.startswith(build_root + os.sep):
            raise ToolError("Path %r escapes forged build root %s." % (path_arg, build_root))
        if _is_sensitive_secret_path(target_real):
            raise ToolError(
                "Access denied: secret or credential file %r cannot be read." % os.path.basename(target_real)
            )
        if allow_forge_write:
            # The manifest belongs to the forge, not to the build: rewriting it would relabel a
            # build and forge a verification state. It stays protected even from a leased write.
            if target_real == os.path.join(build_root, "manifest.json"):
                raise ToolError(
                    "Write denied: %r is the forge manifest. manage_harness_version owns it; edit the "
                    "build source under '@forge/%s/src/' instead." % (path_arg, version_part)
                )
            frozen = _forge_constitutional_violation(build_root, target_real)
            if frozen:
                raise ToolError(
                    "Write denied: %r is a constitutionally frozen path; test_harness_version would "
                    "reject the whole build. Edit a non-frozen module instead." % frozen
                )
        rel_sub = os.path.relpath(target_real, build_root).replace(os.sep, "/")
        rel_label = "@forge/%s" % version_part
        if rel_sub != ".":
            rel_label = "%s/%s" % (rel_label, rel_sub)
        return target_real, rel_label

    named = _resolve_named_package_alias(path_arg, raw, allow_self_read)
    if named is not None:
        return named

    if raw == "@self" or raw.startswith("@self/"):
        if not allow_self_read:
            raise ToolError("Write denied: '@self/' active harness engine root is strictly read-only.")
        self_root = os.path.realpath(os.path.abspath(engine_root)) if engine_root else harness_package_root()
        sub = raw[len("@self"):].lstrip("/")
        if sub == "hotfix_harness":
            sub = ""
        elif sub.startswith("hotfix_harness/"):
            sub = sub[len("hotfix_harness/"):]
        joined = os.path.join(self_root, sub) if sub else self_root
        parent_real = os.path.realpath(os.path.dirname(joined))
        target_real = os.path.realpath(joined) if os.path.exists(joined) else os.path.join(parent_real, os.path.basename(joined))
        if target_real != self_root and not target_real.startswith(self_root + os.sep):
            raise ToolError("Path %r escapes @self harness root %s." % (path_arg, self_root))
        if _is_sensitive_secret_path(target_real):
            raise ToolError("Access denied: secret or credential file %r cannot be read." % os.path.basename(target_real))
        rel_sub = os.path.relpath(target_real, self_root).replace(os.sep, "/")
        rel_label = "@self" if rel_sub == "." else ("@self/" + rel_sub)
        return target_real, rel_label

    root_real = os.path.realpath(os.path.abspath(cwd))
    expanded = os.path.expanduser(raw)
    joined = expanded if os.path.isabs(expanded) else os.path.join(root_real, raw)
    parent_real = os.path.realpath(os.path.dirname(joined))
    target_real = os.path.realpath(joined) if os.path.exists(joined) else os.path.join(parent_real, os.path.basename(joined))

    if target_real == root_real or target_real.startswith(root_real + os.sep):
        if allow_self_read and _is_sensitive_secret_path(target_real) and (
            "/.hotfix/" in target_real or "/.tfc/" in target_real
        ):
            raise ToolError("Access denied: %r is a protected credential store." % os.path.basename(target_real))
        rel_path = os.path.relpath(target_real, root_real).replace(os.sep, "/")
        return target_real, rel_path

    if allow_scratch and eff_scratch:
        scratch_real = os.path.realpath(os.path.abspath(eff_scratch))
        if target_real == scratch_real or target_real.startswith(scratch_real + os.sep):
            rel_s = os.path.relpath(target_real, scratch_real).replace(os.sep, "/")
            return target_real, ("@scratch" if rel_s == "." else ("@scratch/" + rel_s))

    if allow_self_read:
        self_root = os.path.realpath(os.path.abspath(engine_root)) if engine_root else harness_package_root()
        if target_real == self_root or target_real.startswith(self_root + os.sep):
            if _is_sensitive_secret_path(target_real):
                raise ToolError("Access denied: %r is a protected credential file." % os.path.basename(target_real))
            rel_sub = os.path.relpath(target_real, self_root).replace(os.sep, "/")
            return target_real, ("@self" if rel_sub == "." else ("@self/" + rel_sub))

        for alias, root_fn in (("@coder", coder_package_root), ("@studio", studio_package_root)):
            pkg_root = root_fn()
            if not pkg_root:
                continue
            if target_real == pkg_root or target_real.startswith(pkg_root + os.sep):
                if _is_sensitive_secret_path(target_real):
                    raise ToolError("Access denied: %r is a protected credential file." % os.path.basename(target_real))
                rel_sub = os.path.relpath(target_real, pkg_root).replace(os.sep, "/")
                return target_real, (alias if rel_sub == "." else (alias + "/" + rel_sub))

        hfx_home_real = os.path.realpath(os.path.abspath(home_dir or hotfix_home()))
        if target_real == hfx_home_real or target_real.startswith(hfx_home_real + os.sep):
            if _is_sensitive_secret_path(target_real):
                raise ToolError("Access denied: %r is a protected secret store; values are never exposed." % os.path.basename(target_real))
            rel_hfx = os.path.relpath(target_real, hfx_home_real).replace(os.sep, "/")
            return target_real, ("~/.hotfix" if rel_hfx == "." else ("~/.hotfix/" + rel_hfx))

    raise ToolError("Path %r escapes workspace root %s." % (path_arg, root_real))


def load_protected_paths(cwd=None, config=None):
    """Return normalized relative paths protected from edits (baseline test manifest + config)."""
    protected = set()
    cfg = config or {}
    for item in cfg.get("protected_paths") or []:
        norm = str(item or "").strip().lstrip("./").replace(os.sep, "/")
        if norm:
            protected.add(norm)

    if cwd:
        manifest_path = os.path.join(os.path.abspath(cwd), ".sage_baseline_tests.json")
        if os.path.isfile(manifest_path):
            try:
                with open(manifest_path, "r", encoding="utf-8", errors="replace") as handle:
                    data = json.load(handle)
                if isinstance(data, dict):
                    for rel_key in data.keys():
                        norm = str(rel_key or "").strip().lstrip("./").replace(os.sep, "/")
                        if norm:
                            protected.add(norm)
                elif isinstance(data, list):
                    for rel_key in data:
                        norm = str(rel_key or "").strip().lstrip("./").replace(os.sep, "/")
                        if norm:
                            protected.add(norm)
            except (OSError, ValueError):
                pass
    return protected


def _strip_dot_slash(path_str):
    """Strip leading ``./`` prefixes without eating leading dot-directories like ``.hotfix/``."""
    out = str(path_str or "").replace(os.sep, "/").strip()
    while out.startswith("./"):
        out = out[2:]
    return out


def normalize_lease_patterns(allowed_paths, cwd=None):
    """Return ``allowed_paths`` as workspace-relative lease patterns.

    A model often names a file by its full path. Inside the workspace that is the
    same lease as the relative path (and the workspace itself is ``**``). An
    absolute pattern outside the workspace is left as written, so it matches no
    workspace file. Relative patterns lose only a leading ``./``; a leading dot
    directory such as ``.github/`` stays.

    Example::

        >>> normalize_lease_patterns(["./src/**", "/work/app/main.py"], cwd="/work/app")
        ['src/**', 'main.py']
    """
    root = os.path.realpath(os.path.abspath(cwd)).replace(os.sep, "/") if cwd else ""
    patterns = []
    for raw in allowed_paths or []:
        pattern = str(raw).strip().replace(os.sep, "/")
        if not pattern:
            continue
        if root and os.path.isabs(pattern):
            real = os.path.realpath(pattern).replace(os.sep, "/")
            if real == root:
                pattern = "**"
            elif real.startswith(root + "/"):
                # ``realpath`` drops a trailing slash, which marks a directory lease.
                tail = "/" if pattern.endswith("/") else ""
                pattern = real[len(root) + 1:] + tail
        else:
            pattern = _strip_dot_slash(pattern)
        patterns.append(pattern)
    return patterns


def check_path_lease(rel_path, allowed_paths, cwd=None, config=None):
    """Verify ``rel_path`` matches ``allowed_paths`` and does not touch ``.hotfix/``, ``.tfc/``, ``@self/``, or baseline tests.

    A forged build is leased as ``@forge/<version>/...``, so a contract that wants a
    specialist to repair a fork names that label in ``allowed_paths``. The label is matched
    whole rather than mapped onto the workspace-relative tail, because a workspace lease
    must not silently authorize a write somewhere else on disk.
    """
    if is_scratch_rel_label(rel_path):
        return
    normalized = _strip_dot_slash(rel_path)
    if normalized in (".tfc", ".hotfix") or normalized.startswith((".tfc/", ".hotfix/")):
        raise ToolError("Direct mutation of .hotfix/ or .tfc/ internal harness state is not permitted.")
    if normalized == "@self" or normalized.startswith("@self/"):
        raise ToolError("Direct mutation of @self/ active harness code is not permitted; fork a version in ~/.hotfix/versions/ instead.")
    if normalized == "@coder" or normalized.startswith("@coder/"):
        raise ToolError("Direct mutation of @coder/ active interface code is not permitted; fork a version in ~/.hotfix/versions/ instead.")
    if normalized == "@studio" or normalized.startswith("@studio/"):
        raise ToolError("Direct mutation of @studio/ active Studio code is not permitted; fork a version in ~/.hotfix/versions/ instead.")

    cfg = config if isinstance(config, dict) else {}
    if bool(cfg.get("protect_baseline_tests", True)):
        protected = load_protected_paths(cwd=cwd, config=cfg)
        if normalized in protected:
            raise ToolError(
                "Write denied: %r is a protected baseline test file. Fix the implementation "
                "under test instead of modifying existing tests; if you need a scratch test, "
                "write a temporary script in /tmp/." % normalized
            )

    # An interactive session launched from the home folder (or any place nobody chose
    # as a project) may edit inside a named folder, but not leave loose files behind
    # until the person says that is what they want.
    if (
        cwd
        and cfg.get("profile") == "interactive"
        and not cfg.get("home_writes_ok")
        and "/" not in normalized
        and is_unscoped_workspace(cwd)
    ):
        raise ToolError(
            "Error [LOCATION_NEEDED]: %r would be a loose file in a folder nobody chose for it. "
            "Ask the person where it should go with ask_user, or write under '@scratch/'." % normalized
        )

    if not allowed_paths:
        return

    patterns = normalize_lease_patterns(allowed_paths, cwd)
    if not patterns or "*" in patterns or "**" in patterns or "**/*" in patterns:
        return

    if _matches_any_lease(normalized, patterns):
        return

    raise ToolError(
        "Error [LEASE_DENIED]: Write denied because %r is outside this specialist's allowed_paths lease (%s). "
        "Delegate at most one scout(objective=...) if you need to localize an out-of-lease caller, or finish and "
        "list the exact required path in uncertainties so the Strategist can widen the lease."
        % (normalized, ", ".join(patterns))
    )


def _matches_any_lease(normalized, patterns):
    """Return True when ``normalized`` matches any lease pattern."""
    for pat in patterns:
        if normalized == pat:
            return True
        if pat.endswith("/") and normalized.startswith(pat):
            return True
        if pat.endswith("/**") and (normalized == pat[:-3] or normalized.startswith(pat[:-2])):
            return True
        if fnmatch.fnmatch(normalized, pat):
            return True
        if normalized.startswith(pat.rstrip("/") + "/"):
            return True
    return False


def finalize_tool_output(tool_name, raw_text, runtime_ctx, is_error=False, hint_path=None):
    """Scrub secrets and pass ``raw_text`` through the Pre-Ingestion Dual-Representation Shaper.

    When the raw result is longer than ``long_result_spill_chars`` and the trial
    has a scratch root, the full text is also written under that scratch tree.
    The model still sees the shaper's ``read_slice`` invitation, plus one line
    naming the scratch file.
    """
    if isinstance(runtime_ctx, dict) and tool_name != "bash_scoped":
        runtime_ctx["_consecutive_bash_recon"] = 0
    ctx = runtime_ctx or {}
    scrubbed = redact_text(str(raw_text or ""))
    shaped, _record = shape_and_ingest_observation(
        tool_name=tool_name,
        raw_output=scrubbed,
        is_error=is_error,
        artifact_store=ctx.get("artifact_store"),
        vector_index=ctx.get("vector_index"),
        config=ctx.get("config"),
        hint_path=hint_path,
        model_id=ctx.get("model_id"),
        calibrator=ctx.get("calibrator"),
        on_artifact=ctx.get("on_artifact"),
    )
    shaped = redact_text(shaped)
    pointer = _spill_long_tool_result(tool_name, scrubbed, ctx)
    if pointer and "spilled" not in shaped:
        shaped = "%s\n%s" % (shaped, pointer)
    return shaped


def _spill_long_tool_result(tool_name, text, runtime_ctx):
    """Write an oversized tool result into the trial scratch tree.

    Returns a one-line pointer, or an empty string when the result is short
    or the trial has no scratch root. Missing scratch is left to the MMU
    shaper, which already keeps the raw observation on Plane B.
    """
    cfg = {}
    if isinstance(runtime_ctx, dict):
        cfg = runtime_ctx.get("config") or {}
    try:
        limit = int(cfg.get("long_result_spill_chars") or 8000)
    except (TypeError, ValueError):
        limit = 8000
    scratch = ""
    if isinstance(runtime_ctx, dict):
        scratch = str(runtime_ctx.get("scratch_root") or cfg.get("scratch_root") or "")
    if not scratch or len(text) <= limit:
        return ""
    count = int(runtime_ctx.get("_spill_n") or 0) + 1
    runtime_ctx["_spill_n"] = count
    dest = os.path.join(scratch, "spills")
    try:
        from hotfix_harness.roles.handoffs import spill_long_text
        return spill_long_text(text, dest, stem="%s-%d" % (tool_name, count), limit_chars=limit)
    except OSError:
        return ""
