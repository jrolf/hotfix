"""Shared path-confinement, path-lease, and pre-ingestion shaping helpers for TFC V2 tools."""

import fnmatch
import json
import os

from hotfix_harness.mmu.shaper import shape_and_ingest_observation
from hotfix_harness.sovereignty.redact import redact_text


class ToolError(Exception):
    """Raised by workspace tools on user-correctable validation, lease, or filesystem errors."""


def check_abort(runtime_ctx):
    """Raise ``ToolError`` immediately if the active run's cancel event is set."""
    cancel = (runtime_ctx or {}).get("cancel")
    if cancel is not None and hasattr(cancel, "is_set") and cancel.is_set():
        raise ToolError("Operation aborted.")


def resolve_workspace_path(cwd, path_arg):
    """Resolve ``path_arg`` strictly inside ``cwd`` (rejecting ``..`` and symlink escapes).

    Returns:
        tuple: ``(real_abs_path, normalized_rel_path)``.
    """
    if not path_arg or not str(path_arg).strip():
        raise ToolError("path must be a non-empty string.")
    root_real = os.path.realpath(os.path.abspath(cwd))
    raw = str(path_arg).strip()
    joined = raw if os.path.isabs(raw) else os.path.join(root_real, raw)
    # Resolve parent directory realpath so not-yet-created files still catch symlinked parent escapes.
    parent_real = os.path.realpath(os.path.dirname(joined))
    target_real = os.path.realpath(joined) if os.path.exists(joined) else os.path.join(parent_real, os.path.basename(joined))

    if target_real != root_real and not target_real.startswith(root_real + os.sep):
        raise ToolError("Path %r escapes workspace root %s." % (path_arg, root_real))

    rel_path = os.path.relpath(target_real, root_real).replace(os.sep, "/")
    return target_real, rel_path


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
                with open(manifest_path, "r", encoding="utf-8") as handle:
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


def check_path_lease(rel_path, allowed_paths, cwd=None, config=None):
    """Verify ``rel_path`` matches ``allowed_paths`` and is not a protected baseline test file.

    Always forbids direct edits to ``.tfc/`` internal harness state through generic workspace tools,
    and refuses edits to paths listed in ``.sage_baseline_tests.json`` when ``protect_baseline_tests``
    is enabled.
    """
    normalized = str(rel_path or "").lstrip("./").replace(os.sep, "/")
    if normalized == ".tfc" or normalized.startswith(".tfc/"):
        raise ToolError("Direct mutation of .tfc/ harness state is not permitted.")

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
        # Allow matching directory name without trailing glob (e.g. "src/auth" covers "src/auth/a.py").
        if normalized.startswith(pat.rstrip("/") + "/"):
            return

    raise ToolError(
        "Write denied: %r is outside this specialist's allowed_paths lease (%s)."
        % (normalized, ", ".join(patterns))
    )


def finalize_tool_output(tool_name, raw_text, runtime_ctx, is_error=False, hint_path=None):
    """Scrub secrets and pass ``raw_text`` through the Pre-Ingestion Dual-Representation Shaper."""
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
