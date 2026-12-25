"""Plain-dict validators and compressors for 7-Part Task Contracts and <=1,200-token Verdicts."""

import fnmatch
import json
import os
import re

from hotfix_harness.mmu.tokens import default_calibrator
from hotfix_harness.sovereignty.redact import redact_object, redact_text
from hotfix_harness.tools import SPECIALIST_ROLES
from hotfix_harness.tools.common import normalize_rel_or_workspace_path

_INTERNAL_VERDICT_MARKER_RE = re.compile(r"\s*\[Full report:\s*verdict_[^\]]+\]")


def strip_internal_verdict_markers(text):
    """Remove internal ``[Full report: verdict_*]`` overflow pointers from user-facing replies."""
    raw = str(text or "")
    cleaned = _INTERNAL_VERDICT_MARKER_RE.sub("", raw)
    return cleaned.strip()


VERDICT_STATUSES = ("completed", "passed", "failed", "blocked", "partial")


def build_contract_item_schema(allowed_roles=None):
    """Build the canonical 7-Part Task Contract JSON schema shared across Depth 0 and Depth 1."""
    roles_enum = list(allowed_roles) if allowed_roles is not None else list(SPECIALIST_ROLES)
    role_prop = {"type": "string", "enum": roles_enum} if roles_enum else {"type": "string"}
    return {
        "type": "object",
        "properties": {
            "task_id": {"type": "string", "description": "Short unique identifier such as 'S1' or 'B_api'."},
            "role": role_prop,
            "objective": {"type": "string", "description": "Self-contained objective with exact requirements."},
            "non_goals": {"type": "array", "items": {"type": "string"}},
            "locked_contracts": {"type": "array", "items": {"type": "string"}},
            "evidence_pointers": {"type": "array", "items": {"type": "string"}},
            "allowed_paths": {"type": "array", "items": {"type": "string"}},
            "acceptance_checks": {"type": "array", "items": {"type": "string"}},
            "exclude_paths": {
                "type": "array",
                "items": {"type": "string"},
                "description": "Folders or files the person asked to stay out of; enforced for the rest of the session.",
            },
        },
        "required": ["task_id", "role", "objective"],
    }


TASK_CONTRACT_SCHEMA = build_contract_item_schema(SPECIALIST_ROLES)


UPWARD_VERDICT_SCHEMA = {
    "type": "object",
    "required": [
        "status",
        "summary",
        "artifacts_written",
        "evidence",
        "locked_micro_decisions",
        "uncertainties",
        "recommended_next",
    ],
    "properties": {
        "status": {"type": "string", "enum": list(VERDICT_STATUSES)},
        "summary": {"type": "string"},
        "artifacts_written": {"type": "array", "items": {"type": "string"}},
        "evidence": {"type": "array", "items": {"type": "string"}},
        "locked_micro_decisions": {"type": "array", "items": {"type": "string"}},
        "uncertainties": {"type": "array", "items": {"type": "string"}},
        "recommended_next": {"type": "string"},
    },
}


def _to_str_list(val):
    """Coerce ``val`` into a clean list of non-empty strings."""
    if val is None:
        return []
    if isinstance(val, str):
        stripped = val.strip()
        return [stripped] if stripped else []
    if isinstance(val, (list, tuple)):
        return [str(item).strip() for item in val if str(item).strip()]
    return [str(val).strip()]


def validate_task_contract(raw, default_task_id="T1", allowed_roles=None, mutating_roles=None):
    """Validate and normalize a 7-Part downward Task Contract plain dict."""
    if not isinstance(raw, dict):
        raise ValueError("Task contract must be a plain dict.")

    valid_roles = tuple(allowed_roles) if allowed_roles is not None else SPECIALIST_ROLES
    mut_set = set(mutating_roles) if mutating_roles is not None else {"builder", "debugger"}

    role = str(raw.get("role") or "").strip().lower()
    if role not in valid_roles:
        raise ValueError("Invalid specialist role %r; expected one of %s." % (role, ", ".join(valid_roles)))

    objective = str(raw.get("objective") or "").strip()
    if not objective:
        raise ValueError("Task contract requires a non-empty 'objective'.")

    task_id = str(raw.get("task_id") or default_task_id).strip() or default_task_id
    allowed_paths = _to_str_list(raw.get("allowed_paths"))
    if role == "acceptance_author":
        allowed_paths = ["@scratch/**"]
    elif role not in mut_set:
        # Non-source-mutating roles never carry source write globs.
        allowed_paths = []
    elif not allowed_paths:
        allowed_paths = ["**"]

    return {
        "task_id": task_id,
        "role": role,
        "objective": objective,
        "non_goals": _to_str_list(raw.get("non_goals")),
        "locked_contracts": _to_str_list(raw.get("locked_contracts")),
        "evidence_pointers": _to_str_list(raw.get("evidence_pointers")),
        "allowed_paths": allowed_paths,
        "acceptance_checks": _to_str_list(raw.get("acceptance_checks")),
        "verify_recipe": str(raw.get("verify_recipe") or "").strip()[:1200],
        # V7c: ``exclude_paths`` are enforced by the path resolver (A4); ``depends_on`` is
        # stamped by the wave dispatcher (B3) and names the task ids of earlier waves.
        "exclude_paths": _to_str_list(raw.get("exclude_paths")),
        "depends_on": _to_str_list(raw.get("depends_on")),
    }


def intersect_allowed_paths(parent_paths, child_paths):
    """Intersect ``child_paths`` with ``parent_paths`` so children never widen write scope."""
    if not parent_paths or "*" in parent_paths or "**" in parent_paths or "**/*" in parent_paths:
        return list(child_paths or ["**"])
    if not child_paths or "*" in child_paths or "**" in child_paths or "**/*" in child_paths:
        return list(parent_paths)

    narrowed = []
    for c_pat in child_paths:
        c_norm = normalize_rel_or_workspace_path(c_pat)
        for p_pat in parent_paths:
            p_norm = normalize_rel_or_workspace_path(p_pat)
            if (
                c_norm == p_norm
                or c_norm.startswith(p_norm.rstrip("*/"))
                or fnmatch.fnmatch(c_norm, p_norm)
            ):
                narrowed.append(c_norm)
                break
    if not narrowed:
        raise ValueError(
            "Child allowed_paths (%s) exceed parent allowed_paths lease (%s)."
            % (", ".join(child_paths), ", ".join(parent_paths))
        )
    return narrowed


def _verify_claimed_artifacts(claimed_list, cwd, artifact_store):
    """Split ``claimed_list`` into verified existing paths/artifacts vs missing claims."""
    verified = []
    missing = []
    for item in claimed_list:
        clean = str(item).strip()
        if not clean:
            continue
        if artifact_store is not None and artifact_store.get_meta(clean) is not None:
            verified.append(clean)
            continue
        if cwd:
            candidate = clean if os.path.isabs(clean) else os.path.join(cwd, clean)
            if os.path.exists(candidate):
                verified.append(clean)
                continue
        # Tree hashes (40 hex chars) are accepted as git object identifiers.
        if len(clean) == 40 and all(ch in "0123456789abcdef" for ch in clean.lower()):
            verified.append(clean)
            continue
        missing.append(clean)
    return verified, missing


def _normalize_scout_spans(raw_spans):
    """Normalize optional Scout ``spans`` records into up to 8 plain dicts."""
    if not isinstance(raw_spans, list):
        return []
    allowed_tags = {"target", "caller", "export", "config", "test"}
    cleaned = []
    for item in raw_spans:
        if not isinstance(item, dict):
            continue
        path = normalize_rel_or_workspace_path(item.get("path") or "")
        if not path:
            continue
        lines = str(item.get("lines") or item.get("span") or "").strip()
        tag = str(item.get("tag") or "target").strip().lower()
        if tag not in allowed_tags:
            tag = "target"
        reason = str(item.get("reason") or "").strip()[:240]
        cleaned.append({
            "path": path,
            "lines": lines,
            "tag": tag,
            "reason": reason,
        })
        if len(cleaned) >= 8:
            break
    return cleaned


def validate_and_cap_verdict(
    raw,
    artifact_store=None,
    cwd=None,
    cap_tokens=1200,
    model_id=None,
    calibrator=None,
):
    """Normalize, disk-verify, secret-scrub, and cap an upward Specialist verdict at ``cap_tokens``."""
    data = raw if isinstance(raw, dict) else {}
    status = str(data.get("status") or "completed").strip().lower()
    if status not in VERDICT_STATUSES:
        status = "partial"

    verified_arts, missing_arts = _verify_claimed_artifacts(
        _to_str_list(data.get("artifacts_written")),
        cwd=cwd,
        artifact_store=artifact_store,
    )
    uncertainties = _to_str_list(data.get("uncertainties"))
    if missing_arts:
        uncertainties.append(
            "Unverified artifact claims not found on disk: %s" % ", ".join(missing_arts)
        )

    spans = _normalize_scout_spans(data.get("spans"))
    evidence = _to_str_list(data.get("evidence"))
    for sp in spans:
        ptr = ("%s:%s" % (sp["path"], sp["lines"])) if sp["lines"] else sp["path"]
        if ptr not in evidence and len(evidence) < 8:
            evidence.append(ptr)

    verdict = {
        "status": status,
        "summary": str(data.get("summary") or "").strip() or "Specialist finished without summary.",
        "artifacts_written": verified_arts,
        "evidence": evidence,
        "locked_micro_decisions": _to_str_list(data.get("locked_micro_decisions")),
        "uncertainties": uncertainties,
        "recommended_next": str(data.get("recommended_next") or "").strip(),
    }
    if spans:
        verdict["spans"] = spans
    test_cmd = str(data.get("test_command") or "").strip()
    if test_cmd:
        verdict["test_command"] = test_cmd[:240]
    verdict = redact_object(verdict)

    cal = calibrator or default_calibrator()
    serialized = json.dumps(verdict, indent=2, sort_keys=True)
    if cal.estimate_text(serialized, model_id=model_id) <= int(cap_tokens):
        from hotfix_harness.roles.handoffs import enrich_handoff
        return enrich_handoff(verdict)

    # Offload full detail to Plane B and replace oversized text fields with concise URI pointers.
    full_uri = ""
    if artifact_store is not None:
        rec = artifact_store.put(
            serialized,
            kind="verdict_overflow",
            prefix="verdict",
            ext=".json",
            summary="Full upward specialist verdict",
        )
        full_uri = rec["artifact_id"]
        if full_uri not in verdict["artifacts_written"]:
            verdict["artifacts_written"].append(full_uri)

    pointer_note = (" [Full report: %s]" % full_uri) if full_uri else ""
    if len(verdict["summary"]) > 1800:
        verdict["summary"] = verdict["summary"][:1800].rstrip() + "..." + pointer_note
    elif pointer_note and pointer_note not in verdict["summary"]:
        verdict["summary"] = verdict["summary"] + pointer_note
    for list_key in ("evidence", "locked_micro_decisions", "uncertainties"):
        verdict[list_key] = [item[:380] for item in verdict[list_key][:6]]
    if len(verdict["recommended_next"]) > 300:
        verdict["recommended_next"] = verdict["recommended_next"][:300].rstrip() + "..."

    # Final hard character trim if still above cap_tokens.
    ratio = cal.ratio_for(model_id)
    max_chars = max(600, int(int(cap_tokens) * ratio) - 100)
    while len(json.dumps(verdict, sort_keys=True)) > max_chars and len(verdict["summary"]) > 240:
        if len(verdict["evidence"]) > 4:
            verdict["evidence"] = verdict["evidence"][:4]
        else:
            verdict["summary"] = verdict["summary"][:max(200, len(verdict["summary"]) - 160)] + "..." + pointer_note
    from hotfix_harness.roles.handoffs import enrich_handoff
    enriched = enrich_handoff(redact_object(verdict))
    # Handoff fields are added after the character trim above, so the enriched
    # object can land back over the token cap. Shrink the summary until it fits.
    while cal.estimate_text(json.dumps(enriched, sort_keys=True), model_id=model_id) > int(cap_tokens):
        summary = str(enriched.get("summary") or "")
        if len(summary) <= 80:
            break
        enriched["summary"] = summary[: max(80, len(summary) - 240)]
    return enriched


def wrap_quarantined_verdict(role, task_id, run_id, verdict):
    """Wrap a validated upward verdict in a quarantined ``<specialist_data>`` envelope."""
    clean = redact_object(verdict)
    body = json.dumps(clean, indent=2, sort_keys=True)
    return redact_text(
        "<specialist_data role=\"%s\" task_id=\"%s\" run_id=\"%s\">\n%s\n</specialist_data>"
        % (role, task_id, run_id, body)
    )
