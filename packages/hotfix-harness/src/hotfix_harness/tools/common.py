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


def resolve_workspace_path(cwd, path_arg, allow_self_read=False, home_dir=None, engine_root=None):
    """Resolve ``path_arg`` inside ``cwd`` (or read-only ``@self/`` / ``~/.hotfix/`` when allowed).

    When ``allow_self_read=True``:
      - ``@self``, ``@self/<subpath>``, or ``@self/hotfix_harness/<subpath>`` resolves inside
        ``harness_package_root()`` regardless of ``cwd``.
      - Paths inside ``hotfix_home()`` (except ``secrets.json``, ``.env``, and private keys) may be read.
    When ``allow_self_read=False`` (all write/edit tools), any ``@self`` or out-of-workspace path is
    strictly rejected.
    """
    if not path_arg or not str(path_arg).strip():
        raise ToolError("path must be a non-empty string.")
    raw = str(path_arg).strip()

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
        "Write denied: %r is outside this specialist's allowed_paths lease (%s)."
        % (normalized, ", ".join(patterns))
    )


def finalize_tool_output(tool_name, raw_text, runtime_ctx, is_error=False, hint_path=None):
    """Scrub secrets and pass ``raw_text`` through the Pre-Ingestion Dual-Representation Shaper."""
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
    return redact_text(shaped)
