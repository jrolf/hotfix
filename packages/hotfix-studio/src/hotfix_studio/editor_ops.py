"""Single-shot inline edits for the Studio editor (Cmd+K).

The browser sends a file path, a line range, and an instruction. This module
asks the configured model for a replacement of that range only, then returns
a unified diff. Nothing is written until the person accepts a hunk through
``workspace_fs.apply_hunk``.

``complete_fn`` is injectable so tests never call a network. The default
completion uses the same catalog resolution the rest of Studio uses and
refuses to echo the API key.
"""

import json
import urllib.error
import urllib.request

from hotfix_studio import catalog, workspace_fs


def _strip_fence(text):
    """Drop a single surrounding markdown fence if the model added one."""
    body = str(text or "").strip()
    if not body.startswith("```"):
        return body
    lines = body.splitlines()
    if lines and lines[0].startswith("```"):
        lines = lines[1:]
    if lines and lines[-1].startswith("```"):
        lines = lines[:-1]
    return "\n".join(lines).strip("\n")


def complete_with_model(instruction, selection, path, endpoint_id="", model_id="", user_cfg=None):
    """Ask the configured endpoint to rewrite ``selection``. Return the new text.

    The system prompt tells the model to return only the replacement, because
    the caller diffs that text against the original range. Network and auth
    failures raise ``ValueError`` with a sentence the editor can show.
    """
    spec = catalog.resolve_target_spec(endpoint_id, model_id, user_cfg=user_cfg)
    base = str(spec.get("base_url") or "").rstrip("/")
    if not base:
        raise ValueError("No model endpoint is configured. Open Connect Model first.")
    key = str(spec.get("api_key") or "")
    payload = {
        "model": spec.get("model_id") or "default",
        "temperature": 0,
        "messages": [
            {
                "role": "system",
                "content": (
                    "Rewrite only the selected source. Return the replacement text and nothing else. "
                    "Do not add a markdown fence unless the selection itself is markdown."
                ),
            },
            {
                "role": "user",
                "content": "File: %s\nInstruction: %s\n\n%s" % (path, instruction, selection),
            },
        ],
    }
    headers = {"Content-Type": "application/json", "Accept": "application/json"}
    if key:
        headers["Authorization"] = "Bearer %s" % key
    request = urllib.request.Request(
        base + "/chat/completions",
        data=json.dumps(payload).encode("utf-8"),
        headers=headers,
        method="POST",
    )
    try:
        with urllib.request.urlopen(request, timeout=25) as response:
            raw = response.read().decode("utf-8", "replace")
    except urllib.error.HTTPError as exc:
        raise ValueError("The model endpoint returned HTTP %s." % exc.code)
    except (urllib.error.URLError, OSError, TimeoutError) as exc:
        raise ValueError("Could not reach the model endpoint (%s)." % exc)
    try:
        body = json.loads(raw)
    except ValueError:
        raise ValueError("The model endpoint returned an unreadable response.")
    choices = body.get("choices") or []
    if not choices:
        raise ValueError("The model returned no rewrite.")
    message = (choices[0] or {}).get("message") or {}
    content = message.get("content") or ""
    if isinstance(content, list):
        parts = []
        for block in content:
            if isinstance(block, dict) and block.get("text"):
                parts.append(block["text"])
            elif isinstance(block, str):
                parts.append(block)
        content = "\n".join(parts)
    rewritten = _strip_fence(content)
    if not rewritten:
        raise ValueError("The model returned an empty rewrite.")
    return rewritten


def propose_inline_transform(
    workspace_dir,
    rel_path,
    instruction,
    start_line,
    end_line,
    endpoint_id="",
    model_id="",
    complete_fn=None,
):
    """Return a unified diff for one selection, plus a pre-edit checkpoint id.

    The file on disk is not changed. ``proposed`` is the full file the editor
    would write if the person accepts. ``replacement`` is only the new range,
    which ``apply_hunk`` needs.
    """
    clean_path = str(rel_path or "").strip()
    if not clean_path:
        raise ValueError("path is required.")
    prompt = str(instruction or "").strip()
    if not prompt:
        raise ValueError("instruction is required.")
    doc = workspace_fs.read_file(workspace_dir, clean_path)
    before = doc["content"]
    lines = before.splitlines()
    start = max(1, int(start_line or 1))
    end = max(start, int(end_line or start))
    selected = "\n".join(lines[start - 1 : end])
    completer = complete_fn or complete_with_model
    if complete_fn is None:
        replacement = completer(
            prompt,
            selected,
            clean_path,
            endpoint_id=endpoint_id,
            model_id=model_id,
        )
    else:
        replacement = completer(prompt, selected, clean_path)
    proposed = workspace_fs.replace_line_range(workspace_dir, clean_path, start, end, replacement)
    diff = workspace_fs.unified_diff_text(clean_path, before, proposed)
    checkpoint_id = workspace_fs.create_checkpoint(workspace_dir, label="inline")
    if checkpoint_id:
        workspace_fs.record_checkpoint(workspace_dir, checkpoint_id, label="inline")
    return {
        "ok": True,
        "path": clean_path,
        "start_line": start,
        "end_line": end,
        "replacement": replacement,
        "diff": diff,
        "proposed": proposed,
        "checkpoint_id": checkpoint_id,
    }
