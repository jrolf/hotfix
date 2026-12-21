"""Atomic workspace ``write`` tool (for ``builder``) and ``write_contract`` tool (for ``architect``)."""

import os
import stat
import tempfile

from thoughtflow import TOOL

from hotfix_harness.graph.undo import remember_file
from hotfix_harness.tools.common import (
    ToolError,
    check_abort,
    check_path_lease,
    finalize_tool_output,
    is_scratch_rel_label,
    resolve_workspace_path,
)


def _atomic_write(abs_path, content):
    """Write ``content`` UTF-8 atomically to ``abs_path``, creating parent directories."""
    folder = os.path.dirname(abs_path) or "."
    os.makedirs(folder, exist_ok=True)
    mode = stat.S_IRUSR | stat.S_IWUSR | stat.S_IRGRP | stat.S_IROTH
    if os.path.exists(abs_path):
        mode = stat.S_IMODE(os.stat(abs_path).st_mode)

    fd, tmp_path = tempfile.mkstemp(prefix=".tfc_write_", dir=folder, text=True)
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as handle:
            handle.write(content)
        os.chmod(tmp_path, mode)
        os.replace(tmp_path, abs_path)
    except Exception:
        if os.path.exists(tmp_path):
            try:
                os.unlink(tmp_path)
            except OSError:
                pass
        raise


def make_write_tool(runtime_ctx):
    """Build the workspace ``write`` ``thoughtflow.TOOL`` enforcing ``allowed_paths``."""

    def _run_write(path, content):
        """Create or overwrite ``path`` inside the specialist's ``allowed_paths`` lease.

        ``@forge/<version>/...`` is written through the same scoped lease the edit tool
        uses, so a builder can add a module to an inert forged build but can never write
        the running tree, the forge manifest, or a constitutionally frozen path.
        """
        try:
            check_abort(runtime_ctx)
            if not isinstance(content, str):
                raise ToolError("content must be a string.")
            existing_text = ""
            abs_path, rel_path = resolve_workspace_path(
                runtime_ctx["cwd"],
                path,
                allow_scratch=True,
                scratch_root=runtime_ctx.get("scratch_root"),
                config=runtime_ctx.get("config"),
                home_dir=runtime_ctx.get("home_dir"),
                exclude_paths=runtime_ctx.get("exclude_paths"),
                allow_forge_write=True,
            )
            if os.path.isfile(abs_path):
                try:
                    with open(abs_path, "r", encoding="utf-8", errors="replace") as handle:
                        existing_text = handle.read()
                except OSError:
                    existing_text = ""
            if "[redacted: " in content and "[redacted: " not in existing_text:
                raise ToolError(
                    "Write rejected: payload contains a literal '[redacted: ...]' placeholder from masked tool "
                    "output. Preserve the original secret expression or reference the environment variable by name."
                )
            lease_note = check_path_lease(
                rel_path,
                runtime_ctx.get("allowed_paths"),
                cwd=runtime_ctx["cwd"],
                config=runtime_ctx.get("config"),
                runtime_ctx=runtime_ctx,
            )

            if not is_scratch_rel_label(rel_path):
                snapshots = runtime_ctx.get("file_snapshots")
                if isinstance(snapshots, dict):
                    remember_file(snapshots, runtime_ctx.get("run_id") or "default", abs_path)

            _atomic_write(abs_path, content)
            if not is_scratch_rel_label(rel_path):
                mut_list = runtime_ctx.get("mutated_paths")
                if isinstance(mut_list, list) and rel_path not in mut_list:
                    mut_list.append(rel_path)

            line_count = len(content.splitlines())
            msg = "Wrote %s (%d lines, %d bytes)." % (rel_path, line_count, len(content.encode("utf-8")))
            if lease_note:
                msg = "%s\n%s" % (msg, lease_note)
            return finalize_tool_output("write", msg, runtime_ctx, hint_path=rel_path)
        except ToolError as exc:
            return "Error: %s" % exc

    return TOOL(
        name="write",
        description="Create a new file or replace an entire file within allowed_paths. Put path first.",
        parameters={
            "type": "object",
            "properties": {
                "path": {"type": "string", "description": "Target workspace file path."},
                "content": {"type": "string", "description": "Complete UTF-8 file contents."},
            },
            "required": ["path", "content"],
        },
        fn=_run_write,
    )


def make_write_contract_tool(runtime_ctx):
    """Build ``architect``'s ``write_contract`` tool restricted strictly to ``.tfc/artifacts/contracts/``."""

    def _run_write_contract(name, content, covered_modules=None, invariants=None):
        """Persist an immutable interface contract in Plane B without touching application source."""
        check_abort(runtime_ctx)
        store = runtime_ctx.get("artifact_store")
        if store is None:
            return "Error: artifact_store is not configured."

        payload = {
            "name": str(name or "contract"),
            "covered_modules": list(covered_modules or []),
            "invariants": list(invariants or []),
            "specification": content,
        }
        record = store.put_contract(
            name=payload["name"],
            contract_data=payload,
            summary="Contract %s covering %s" % (payload["name"], ", ".join(payload["covered_modules"][:6])),
        )
        on_contract = runtime_ctx.get("on_contract_written")
        if callable(on_contract):
            on_contract(record, payload)
        on_artifact = runtime_ctx.get("on_artifact")
        if callable(on_artifact):
            on_artifact(record)

        contracts_out = runtime_ctx.get("contracts_written")
        if isinstance(contracts_out, list):
            contracts_out.append(record["artifact_id"])

        return (
            "Locked contract %s at %s (sha256=%s)."
            % (record["artifact_id"], record["path"], record["sha256"][:12])
        )

    return TOOL(
        name="write_contract",
        description=(
            "Write an immutable plain-data interface contract under .tfc/artifacts/contracts/. "
            "Architect never edits application source files directly."
        ),
        parameters={
            "type": "object",
            "properties": {
                "name": {"type": "string", "description": "Short identifier for this contract."},
                "content": {"type": "string", "description": "Interface signatures, plain-dict schemas, and boundary rules."},
                "covered_modules": {
                    "type": "array",
                    "items": {"type": "string"},
                    "description": "Module paths governed by this contract.",
                },
                "invariants": {
                    "type": "array",
                    "items": {"type": "string"},
                    "description": "Testable invariants builders and verifiers must uphold.",
                },
            },
            "required": ["name", "content"],
        },
        fn=_run_write_contract,
    )
