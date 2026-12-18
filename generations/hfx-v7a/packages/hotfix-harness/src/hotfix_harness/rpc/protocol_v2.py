"""Studio Protocol v2 wire framing and Layer 1 / Layer 2 payload formatters."""

import json

from hotfix_harness.sovereignty.redact import redact_object


PROTOCOL_V2 = {
    "name": "hotfix-studio-rpc",
    "version": 2,
    "compat": "pi-rpc",
    "engine": "hotfix-0.5",
}


LAYER2_COMMANDS = (
    "get_work_graph",
    "get_specialist_trace",
    "get_artifact",
    "update_config",
    "undo_task",
)


def encode_rpc_line(record):
    """Serialize ``record`` into a single redacted UTF-8 JSONL protocol line."""
    clean = redact_object(record)
    return json.dumps(clean, separators=(",", ":"), ensure_ascii=True) + "\n"


def format_pi_user_message(text):
    """Format a Pi Studio ``user`` message record."""
    return {
        "role": "user",
        "content": [{"type": "text", "text": str(text or "")}],
    }


def format_pi_assistant_message(text, model_spec=None, cost_usd=0.0, thinking_text="", tool_calls=None):
    """Format a Pi Studio ``assistant`` message record with optional thinking & tool blocks."""
    blocks = []
    if thinking_text:
        blocks.append({"type": "thinking", "thinking": str(thinking_text)})
    if text:
        blocks.append({"type": "text", "text": str(text)})
    for tc in (tool_calls or []):
        blocks.append({
            "type": "toolCall",
            "id": tc.get("id") or "",
            "name": tc.get("name") or "",
            "arguments": tc.get("arguments") or {},
        })
    if not blocks:
        blocks.append({"type": "text", "text": ""})

    spec = model_spec or {}
    return {
        "role": "assistant",
        "provider": spec.get("provider") or "",
        "model": spec.get("model") or "",
        "content": blocks,
        "usage": {"cost": {"total": round(float(cost_usd or 0.0), 6)}},
    }


def format_pi_delta_event(delta, channel="text"):
    """Translate a TFC streaming delta into Pi Studio's ``assistantMessageEvent`` envelope."""
    if channel == "thinking":
        return {
            "type": "message_update",
            "assistantMessageEvent": {
                "type": "thinking_delta",
                "contentIndex": 0,
                "delta": str(delta or ""),
            },
        }
    return {
        "type": "message_update",
        "assistantMessageEvent": {
            "type": "text_delta",
            "contentIndex": 0,
            "delta": str(delta or ""),
        },
    }


def format_pi_tool_result(text):
    """Wrap plain tool result text in Pi Studio's ``content`` block array."""
    return {"content": [{"type": "text", "text": str(text or "")}]}


def format_session_stats(session, user_msg_count=0, tool_call_count=0):
    """Build Pi Studio's ``get_session_stats`` response payload from ``StrategistSession``."""
    agg = session.aggregate_metrics()
    cap = int(session.config.get("per_agent_context_cap_tokens") or 50000)
    strat_peak = int(session.strategist_stats.get("peak_tokens") or 0)
    pct = round((float(strat_peak) / float(cap)) * 100.0, 2) if cap > 0 else 0.0
    return {
        "cost": agg["total_cost_usd"],
        "tokens": {
            "input": agg["total_prompt_tokens"],
            "output": agg["total_completion_tokens"],
            "cacheRead": agg["total_cached_tokens"],
            "cacheWrite": 0,
        },
        "contextUsage": {
            "tokens": strat_peak,
            "contextWindow": cap,
            "percent": min(100.0, pct),
        },
        "userMessages": int(user_msg_count),
        "toolCalls": int(tool_call_count),
        "hotfixMetrics": agg,
        "tfcMetrics": agg,
    }
