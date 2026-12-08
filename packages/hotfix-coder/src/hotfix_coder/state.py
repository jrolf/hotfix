"""Pure-Python plain-dict state reducer for TFC V2 TUI and Studio telemetry."""


def make_initial_workbench_state(cap_tokens=50000):
    """Create a fresh plain-dict workbench state snapshot."""
    return {
        "busy": False,
        "text_buffer": "",
        "thinking_buffer": "",
        "delegation_nodes": {},
        "work_graph": {"tasks": {}, "runs": [], "spec_accumulator": []},
        "mmu_by_agent": {},
        "artifacts": [],
        "verifier_gates": [],
        "cap_tokens": int(cap_tokens),
        # V4b conversation view: the pending question, the session mode, and this turn's
        # Strategist tool steps (one short label each).
        "question": None,
        "mode": "auto",
        "tool_steps": [],
    }


def apply_workbench_event(state, event):
    """Fold one TFC V2 event dict into ``state`` in place and return ``state``."""
    if not isinstance(event, dict) or event.get("_legacy_alias"):
        return state
    etype = event.get("type")

    if etype == "agent_start":
        state["busy"] = True
        state["text_buffer"] = ""
        state["thinking_buffer"] = ""
    elif etype == "message_update":
        if event.get("hop", 0) == 0:
            if event.get("channel") == "thinking":
                state["thinking_buffer"] += str(event.get("delta") or "")
            else:
                state["text_buffer"] += str(event.get("delta") or "")
    elif etype in ("hotfix_delegation_node", "tfc_delegation_node"):
        rid = str(event.get("run_id") or "")
        if rid:
            existing = state["delegation_nodes"].get(rid, {})
            existing.update(event)
            state["delegation_nodes"][rid] = existing
    elif etype in ("hotfix_mmu_telemetry", "tfc_mmu_telemetry"):
        aid = str(event.get("agent_id") or "strategist_hop0")
        state["mmu_by_agent"][aid] = dict(event)
    elif etype in ("hotfix_work_graph", "tfc_work_graph"):
        if isinstance(event.get("graph"), dict):
            state["work_graph"] = dict(event["graph"])
    elif etype in ("hotfix_artifact", "tfc_artifact"):
        state["artifacts"].append(dict(event))
    elif etype in ("hotfix_verifier_gate", "tfc_verifier_gate"):
        state["verifier_gates"].append(dict(event))
    elif etype in ("hotfix_user_message", "tfc_user_message"):
        state["busy"] = True
        state["text_buffer"] = ""
        state["thinking_buffer"] = ""
        state["tool_steps"] = []
        state["question"] = None
    elif etype == "tool_execution_start" and int(event.get("hop") or 0) == 0:
        if event.get("toolName") != "delegate_task":
            state["tool_steps"].append(str(event.get("toolName") or "tool"))
    elif etype == "extension_ui_request":
        state["question"] = {
            "id": event.get("id") or "",
            "title": event.get("title") or "",
            "options": list(event.get("options") or []),
        }
    elif etype == "mode_changed":
        state["mode"] = str(event.get("mode") or state["mode"])
    elif etype in ("agent_settled", "hotfix_turn_result", "tfc_turn_result"):
        state["busy"] = False
    return state
