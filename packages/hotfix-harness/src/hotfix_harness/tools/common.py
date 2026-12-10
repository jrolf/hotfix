"""Shared path-confinement, dual-root ``@self/`` read access, path-lease, and pre-ingestion shaping."""

import fnmatch
import json
import os

from hotfix_harness.config import hotfix_home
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


def harness_package_root():
    """Return the real filesystem directory of the active ``hotfix_harness`` package (``@self``)."""
    return os.path.realpath(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))


def coder_package_root():
    """Return the directory of the ``hotfix_coder`` package on ``sys.path``, or ``None``.

    ``importlib.util.find_spec`` reads the package location without importing
    it, so the harness never executes the interface. A harness-only process
    (no coder distribution installed) returns ``None`` and ``@coder/`` is
    simply unavailable. The path is the package this process would import,
    which in a playtest container is the mounted working tree rather than a
    sibling of the v5c export.
    """
    import importlib.util

    spec = importlib.util.find_spec("hotfix_coder")
    origin = getattr(spec, "origin", None) if spec is not None else None
    if not origin or origin == "namespace":
        return None
    return os.path.realpath(os.path.dirname(origin))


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


def rewrite_shell_tmp_to_scratch(command, scratch_root):
    """Rewrite host ``/tmp`` and ``/private/tmp`` tokens in ``command`` to ``scratch_root``.

    Leaves container wrapper commands (``./tb_exec`` / ``docker exec``) untouched because
    ``/tmp`` inside a container refers to the container's own filesystem.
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
        prefix = match.group(1)
        tail = match.group(2)
        return "%s%s%s" % (prefix, s_real, tail)

    # Match `/private/tmp` or `/tmp` preceded by start-of-string, whitespace, quotes, `=`, `>`, `<`, `(`, `:`.
    # Replace only the `/private/tmp` or `/tmp` prefix; the lookahead keeps any `/subpath` intact in place.
    return _re.sub(
        r"""(^|[\s'"=><(:])(?:/private/tmp|/tmp)(?=$|/|\s|['";&|><)])""",
        lambda m: "%s%s" % (m.group(1), s_real),
        cmd_str,
    )


def resolve_workspace_path(
    cwd,
    path_arg,
    allow_self_read=False,
    allow_scratch=False,
    scratch_root=None,
    config=None,
    home_dir=None,
    engine_root=None,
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

    if raw == "@coder" or raw.startswith("@coder/"):
        # The interface tree is read-only in the running process, same as the
        # engine. A change is a forge, not an edit of the files now imported.
        if not allow_self_read:
            raise ToolError(
                "Write denied: '@coder/' active interface root is strictly read-only. "
                "Fork a version, do not edit the running tree."
            )
        coder_root = coder_package_root()
        if not coder_root:
            raise ToolError("Path %r is not available: this process has no hotfix_coder package." % path_arg)
        sub = raw[len("@coder"):].lstrip("/")
        joined = os.path.join(coder_root, sub) if sub else coder_root
        parent_real = os.path.realpath(os.path.dirname(joined))
        target_real = os.path.realpath(joined) if os.path.exists(joined) else os.path.join(parent_real, os.path.basename(joined))
        if target_real != coder_root and not target_real.startswith(coder_root + os.sep):
            raise ToolError("Path %r escapes @coder interface root %s." % (path_arg, coder_root))
        if _is_sensitive_secret_path(target_real):
            raise ToolError("Access denied: secret or credential file %r cannot be read." % os.path.basename(target_real))
        rel_sub = os.path.relpath(target_real, coder_root).replace(os.sep, "/")
        rel_label = "@coder" if rel_sub == "." else ("@coder/" + rel_sub)
        return target_real, rel_label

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


def check_path_lease(rel_path, allowed_paths, cwd=None, config=None):
    """Verify ``rel_path`` matches ``allowed_paths`` and does not touch ``.hotfix/``, ``.tfc/``, ``@self/``, or baseline tests."""
    if is_scratch_rel_label(rel_path):
        return
    normalized = _strip_dot_slash(rel_path)
    if normalized in (".tfc", ".hotfix") or normalized.startswith((".tfc/", ".hotfix/")):
        raise ToolError("Direct mutation of .hotfix/ or .tfc/ internal harness state is not permitted.")
    if normalized == "@self" or normalized.startswith("@self/"):
        raise ToolError("Direct mutation of @self/ active harness code is not permitted; fork a version in ~/.hotfix/versions/ instead.")

    cfg = config if isinstance(config, dict) else {}
    if bool(cfg.get("protect_baseline_tests", True)):
        protected = load_protected_paths(cwd=cwd, config=cfg)
        if normalized in protected:
            raise ToolError(
                "Write denied: %r is a protected baseline test file. Fix the implementation "
                "under test instead of modifying existing tests; if you need a scratch test, "
                "write a temporary script in /tmp/." % normalized
            )

    if not allowed_paths:
        return

    patterns = [str(p).strip().lstrip("./").replace(os.sep, "/") for p in allowed_paths if str(p).strip()]
    if not patterns or "*" in patterns or "**" in patterns or "**/*" in patterns:
        return

    for pat in patterns:
        if normalized == pat:
            return
        if pat.endswith("/") and normalized.startswith(pat):
            return
        if pat.endswith("/**") and (normalized == pat[:-3] or normalized.startswith(pat[:-2])):
            return
        if fnmatch.fnmatch(normalized, pat):
            return
        if normalized.startswith(pat.rstrip("/") + "/"):
            return

    raise ToolError(
        "Error [LEASE_DENIED]: Write denied because %r is outside this specialist's allowed_paths lease (%s). "
        "Delegate at most one scout(objective=...) if you need to localize an out-of-lease caller, or finish and "
        "list the exact required path in uncertainties so the Strategist can widen the lease."
        % (normalized, ", ".join(patterns))
    )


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
