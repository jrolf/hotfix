"""NEO-02C warm-spine clone receipt merge: land parallel clone writes at owner close.

Clones already report ``files_changed`` on their receipts. This seam changes the
owner close only: the owner must read each changed file or explicitly accept a
receipt before ``done``. An empty receipt is a failed slice. Two receipts that
touched the same path are a conflict the owner must reconcile by reading that
file. Running clones still block finish while the switch is on.

Turn ``neo_clone_merge`` off to restore NEO-02 close behavior (finish stops clones
without merge gates).
"""

import re

_ACCEPT_RE = re.compile(
    r"\baccept(?:\s+clone)?\s+receipt\s+([a-z]\d+)\b",
    re.I,
)
_SKIP_RECEIPT_RE = re.compile(
    r"\bskip(?:\s+clone)?\s+receipt\s+([a-z]\d+)\b",
    re.I,
)


def clone_merge_enabled(config):
    """Return True when the 02C clone-merge switch is on.

    Missing key means on. Pass ``neo_clone_merge=False`` to restore NEO-02 close.

    Example::

        >>> clone_merge_enabled({})
        True
        >>> clone_merge_enabled({"neo_clone_merge": False})
        False
    """
    if not config:
        return True
    if "neo_clone_merge" not in config:
        return True
    return bool(config.get("neo_clone_merge"))


def new_clone_merge_state(config):
    """Return per-turn state for receipt merge, or ``None`` when the switch is off."""
    if not clone_merge_enabled(config):
        return None
    return {
        "enabled": True,
        "jobs": {},
        "paths": {},
        "paths_read": set(),
        "accepted": set(),
        "skipped_empty": set(),
        "empty_notified": set(),
        "ingested": set(),
    }


def _normalize_label(path):
    """Return a workspace-relative path label for merge bookkeeping."""
    return str(path or "").replace("\\", "/").lstrip("./")


def _merge_event(job_id, files_changed, status):
    """Return the signature ``hotfix_neo_clone_merge`` record for one receipt."""
    return {
        "type": "hotfix_neo_clone_merge",
        "job_id": job_id,
        "files_changed": list(files_changed or []),
        "status": status,
    }


def record_delivered_clone_receipt(rt, job):
    """Ingest one finished clone job the owner just received, once per job."""
    state = (rt or {}).get("clone_merge")
    if not state or not state.get("enabled"):
        return
    if not job or job.get("kind") != "agent":
        return
    job_id = str(job.get("job_id") or "")
    if not job_id or job_id in state["ingested"]:
        return
    if job.get("status") not in ("done", "failed", "stopped", "killed"):
        return
    state["ingested"].add(job_id)
    receipt = job.get("receipt") or {}
    changed = []
    for raw in receipt.get("files_changed") or []:
        label = _normalize_label(raw)
        if label and label not in changed:
            changed.append(label)
    if not changed:
        status = "empty"
    else:
        status = "merged"
        for label in changed:
            paths = state["paths"]
            entry = paths.setdefault(label, {"jobs": [], "conflict": False})
            if entry["jobs"] and job_id not in entry["jobs"]:
                entry["conflict"] = True
                status = "conflict"
            if job_id not in entry["jobs"]:
                entry["jobs"].append(job_id)
    state["jobs"][job_id] = {
        "files_changed": changed,
        "status": status,
    }
    emit = rt.get("emit")
    if emit is not None:
        emit(_merge_event(job_id, changed, status))


def note_owner_read(state, label):
    """Record that the owner read ``label`` for merge reconciliation."""
    if not state or not state.get("enabled"):
        return
    path = _normalize_label(label)
    if path:
        state["paths_read"].add(path)


def note_owner_message(state, message):
    """Parse accept/skip receipts from the owner's assistant message."""
    if not state or not state.get("enabled"):
        return
    text = str((message or {}).get("content") or "")
    if not text:
        return
    for match in _ACCEPT_RE.findall(text):
        job_id = str(match).lower()
        if job_id in state["jobs"]:
            state["accepted"].add(job_id)
    for match in _SKIP_RECEIPT_RE.findall(text):
        job_id = str(match).lower()
        job = state["jobs"].get(job_id)
        if job and job.get("status") == "empty":
            state["skipped_empty"].add(job_id)


def _conflict_paths(state):
    """Return path labels where two or more receipts reported a write."""
    out = []
    for label, entry in sorted((state.get("paths") or {}).items()):
        if entry.get("conflict"):
            out.append(label)
    return out


def _pending_merge_paths(state):
    """Return files the owner still owes a read or an accept receipt for."""
    pending = []
    accepted = state.get("accepted") or set()
    paths_read = state.get("paths_read") or set()
    for job_id, job in sorted((state.get("jobs") or {}).items()):
        if job.get("status") == "empty":
            continue
        if job_id in accepted:
            continue
        for label in job.get("files_changed") or []:
            if label not in paths_read:
                pending.append(label)
    return pending


def clone_merge_refuse_note(agent, rt):
    """Return a one-time or standing refuse note for the owner close path, else ``""``.

    Only depth-0 owners are gated. With the switch off this returns ``""`` immediately.
    """
    if agent.get("depth", 0) > 0:
        return ""
    state = (rt or {}).get("clone_merge")
    if not state or not state.get("enabled"):
        return ""
    # 01C already stops running clones on finish. Merge gates delivered receipts,
    # not clones that have not yet reported.
    conflicts = _conflict_paths(state)
    unread_conflict = [path for path in conflicts if path not in state["paths_read"]]
    if unread_conflict:
        names = ", ".join(unread_conflict)
        return (
            "Clone receipts conflict on %s. Read those files, reconcile the overlapping "
            "writes, then finish."
            % names
        )
    for job_id, job in sorted(state["jobs"].items()):
        if job.get("status") != "empty":
            continue
        if job_id in state["skipped_empty"]:
            continue
        if job_id not in state["empty_notified"]:
            state["empty_notified"].add(job_id)
            return (
                "Clone %s finished without changing any file. That slice failed. "
                "Finish the work yourself or say skip receipt %s."
                % (job_id, job_id)
            )
        return (
            "Clone %s still has no landed changes. Finish that slice or say skip receipt %s."
            % (job_id, job_id)
        )
    pending = _pending_merge_paths(state)
    if pending:
        names = ", ".join(sorted(set(pending)))
        sample_job = None
        for job_id, job in state["jobs"].items():
            if job_id in state["accepted"]:
                continue
            if any(path in pending for path in (job.get("files_changed") or [])):
                sample_job = job_id
                break
        accept_hint = ""
        if sample_job:
            accept_hint = " or accept receipt %s" % sample_job
        return (
            "Clone receipts changed %s. Read each of those files%s before you finish."
            % (names, accept_hint)
        )
    return ""