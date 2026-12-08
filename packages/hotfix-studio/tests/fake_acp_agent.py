"""Scripted ACP agent (JSON-RPC 2.0 stdio) for offline AcpDriver tests."""

import json
import os
import sys
import threading
import uuid

STORE = os.environ.get("FAKE_ACP_STORE") or "/tmp/fake_acp_store.json"

write_lock = threading.Lock()
pending = {}
counter = [1000]
cancelled = set()
modes = {}


def send(record):
    with write_lock:
        sys.stdout.write(json.dumps(record) + "\n")
        sys.stdout.flush()


def call_client(method, params):
    counter[0] += 1
    req_id = counter[0]
    slot = {"event": threading.Event(), "record": None}
    pending[req_id] = slot
    send({"jsonrpc": "2.0", "id": req_id, "method": method, "params": params})
    slot["event"].wait(30)
    return slot["record"] or {}


def load_store():
    if os.path.isfile(STORE):
        with open(STORE, "r", encoding="utf-8") as handle:
            return json.load(handle)
    return {}


def save_store(store):
    with open(STORE, "w", encoding="utf-8") as handle:
        json.dump(store, handle)


def update(session_id, payload):
    send({"jsonrpc": "2.0", "method": "session/update", "params": {"sessionId": session_id, "update": payload}})


def modes_payload(current):
    available = []
    for mode_id in ("plan", "default", "auto-edit", "auto", "yolo"):
        available.append({"id": mode_id, "name": mode_id.title(), "description": mode_id})
    return {"currentModeId": current, "availableModes": available}


def handle_prompt(req_id, params):
    session_id = params["sessionId"]
    text = "".join(block.get("text", "") for block in params.get("prompt") or [])
    store = load_store()
    record = store.setdefault(session_id, {"cwd": "", "history": []})
    earlier = [h for h in record["history"] if h["role"] == "user"]
    reply = "I remember %d earlier message(s)." % len(earlier)
    if earlier:
        reply += " Previous: %s." % earlier[-1]["text"]
    if "slow" in text:
        while session_id not in cancelled:
            threading.Event().wait(0.05)
        cancelled.discard(session_id)
        send({"jsonrpc": "2.0", "id": req_id, "result": {"stopReason": "cancelled"}})
        return
    if "edit" in text:
        path = os.path.join(record["cwd"], "calc.py")
        update(session_id, {"sessionUpdate": "tool_call", "toolCallId": "t1", "title": "Edit calc.py", "kind": "edit", "status": "pending"})
        answer = call_client(
            "session/request_permission",
            {
                "sessionId": session_id,
                "toolCall": {"toolCallId": "t1", "title": "Edit calc.py", "kind": "edit"},
                "options": [
                    {"optionId": "allow_once", "name": "Allow once", "kind": "allow_once"},
                    {"optionId": "reject_once", "name": "Reject", "kind": "reject_once"},
                ],
            },
        )
        outcome = ((answer.get("result") or {}).get("outcome") or {})
        if outcome.get("optionId") == "allow_once":
            content = call_client("fs/read_text_file", {"sessionId": session_id, "path": path})
            old = (content.get("result") or {}).get("content", "")
            call_client("fs/write_text_file", {"sessionId": session_id, "path": path, "content": old.replace("RATE = 1", "RATE = 2")})
            update(session_id, {"sessionUpdate": "tool_call_update", "toolCallId": "t1", "status": "completed"})
            reply += " Edited calc.py."
        else:
            update(session_id, {"sessionUpdate": "tool_call_update", "toolCallId": "t1", "status": "failed"})
            reply += " Permission denied."
    for word in reply.split(" "):
        update(session_id, {"sessionUpdate": "agent_message_chunk", "content": {"type": "text", "text": word + " "}})
    record["history"].append({"role": "user", "text": text})
    record["history"].append({"role": "assistant", "text": reply})
    save_store(store)
    send({"jsonrpc": "2.0", "id": req_id, "result": {"stopReason": "end_turn"}})


def handle(rec):
    method = rec.get("method")
    req_id = rec.get("id")
    params = rec.get("params") or {}
    if method is None:
        slot = pending.pop(req_id, None)
        if slot:
            slot["record"] = rec
            slot["event"].set()
        return
    if method == "initialize":
        send(
            {
                "jsonrpc": "2.0",
                "id": req_id,
                "result": {
                    "protocolVersion": 1,
                    "agentCapabilities": {"loadSession": True, "sessionCapabilities": {"list": {}, "resume": {}}},
                    "authMethods": [{"id": "openai", "name": "OpenAI"}],
                },
            }
        )
    elif method == "authenticate":
        send({"jsonrpc": "2.0", "id": req_id, "result": {}})
    elif method == "session/new":
        session_id = str(uuid.uuid4())
        store = load_store()
        store[session_id] = {"cwd": params.get("cwd"), "history": []}
        save_store(store)
        modes[session_id] = "auto"
        send({"jsonrpc": "2.0", "id": req_id, "result": {"sessionId": session_id, "modes": modes_payload("auto")}})
    elif method == "session/prompt":
        threading.Thread(target=handle_prompt, args=(req_id, params), daemon=True).start()
    elif method == "session/cancel":
        cancelled.add(params.get("sessionId"))
    elif req_id is not None:
        send({"jsonrpc": "2.0", "id": req_id, "error": {"code": -32601, "message": "unknown " + str(method)}})


def main():
    for line in sys.stdin:
        line = line.strip()
        if line:
            handle(json.loads(line))


if __name__ == "__main__":
    main()