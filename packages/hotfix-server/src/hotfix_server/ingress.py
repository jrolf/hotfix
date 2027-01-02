"""Public ingress routes. The control API is not reachable here."""

from hotfix_server import hooks
from hotfix_server import keys


# Failures per client address. A flood is slowed, then refused for a while.
_FAILS = {}
FAIL_LIMIT = 8
FAIL_WINDOW = 60


def _too_many(address, now):
    """Return True when this address has failed too often."""
    row = _FAILS.get(address) or {"count": 0, "start": now}
    if now - row["start"] > FAIL_WINDOW:
        row = {"count": 0, "start": now}
    _FAILS[address] = row
    return row["count"] >= FAIL_LIMIT


def _note_fail(address, now):
    """Count one failed key check."""
    row = _FAILS.get(address) or {"count": 0, "start": now}
    if now - row["start"] > FAIL_WINDOW:
        row = {"count": 0, "start": now}
    row["count"] += 1
    _FAILS[address] = row


def handle(request, state):
    """Return ``{"status", "body"}`` for one ingress request."""
    import time

    method = (request.get("method") or "GET").upper()
    path = request.get("path") or ""
    query = request.get("query") or {}
    headers = request.get("headers") or {}
    address = request.get("address") or ""
    now = time.time()
    home_dir = state["home_dir"]

    if _too_many(address, now):
        return {"status": 401, "body": dict(keys.UNAUTHORIZED)}

    parts = [part for part in path.split("/") if part]
    route = "hooks"
    if len(parts) >= 2 and parts[0] == "v1" and parts[1] == "peers":
        route = "peers"
    raw = keys.extract_key(headers, query)
    record = keys.check_key(raw, route, home_dir)
    if record is None:
        _note_fail(address, now)
        return {"status": 401, "body": dict(keys.UNAUTHORIZED)}

    if method == "POST" and len(parts) == 3 and parts[0] == "v1" and parts[1] == "hooks":
        event_id = hooks.accept(state, parts[2], request.get("body"))
        if event_id is None:
            return {"status": 404, "body": {"error": "not found"}}
        return {"status": 202, "body": {"id": event_id}}

    if method == "POST" and len(parts) >= 2 and parts[0] == "v1" and parts[1] == "peers":
        return {"status": 501, "body": {"error": "not enabled"}}

    return {"status": 404, "body": {"error": "not found"}}
