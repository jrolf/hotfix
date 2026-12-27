"""Small shared pieces for extra tools: outcomes, output capping, and ``thoughtflow.TOOL`` adaptation.

A NEO extra tool is a plain dict ``{"schema", "run", "mutating", "parallel"}``
where ``run(ctx, args)`` returns an outcome dict. Ported Hotfix tools are
``thoughtflow.TOOL`` objects, so ``adapt`` turns one into the seam shape.
"""

import os
import tempfile

# Longest tool result handed to the model; the full text goes to a spill file.
OUTPUT_CHARS = 20000
CHARS_PER_TOKEN = 3.5


def outcome(text, is_error=False, error_code="", **extra):
    """Return the outcome dict the kernel reads from every tool.

    Example::

        >>> outcome("done")["is_error"]
        False
    """
    result = {
        "text": str(text),
        "is_error": bool(is_error),
        "error_code": error_code,
        "exit_code": None,
        "job_id": "",
    }
    result.update(extra)
    return result


def entry(name, description, parameters, run, mutating=False, parallel=False):
    """Return one seam entry from plain parts.

    ``parameters`` is a JSON schema object. ``run(ctx, args)`` may return an
    outcome dict or plain text.
    """
    schema = {"type": "function", "function": {"name": name, "description": description, "parameters": parameters}}

    def _run(ctx, args):
        result = run(ctx, dict(args or {}))
        if isinstance(result, dict) and "text" in result:
            result["text"] = finalize(result["text"], ctx)
            return result
        return outcome(finalize(result, ctx))

    return {"schema": schema, "run": _run, "mutating": mutating, "parallel": parallel}


def adapt(tool, mutating=False, parallel=False):
    """Return a seam entry for a ``thoughtflow.TOOL``.

    A result that starts with ``Error`` is marked as an error outcome, which
    is how the ported tools report failures. Exceptions are caught by the
    kernel's dispatch.
    """

    def _run(ctx, args):
        check_abort(ctx)
        result = tool(args)
        text = str(result)
        failed = text.startswith("Error")
        return outcome(text, failed, "tool_error" if failed else "")

    function = tool.to_schema()["function"]
    return entry(
        function["name"],
        function.get("description") or "",
        function.get("parameters") or {"type": "object", "properties": {}},
        _run,
        mutating=mutating,
        parallel=parallel,
    )


def estimate_tokens(text):
    """Return a rough token count (characters divided by 3.5)."""
    return int(len(str(text or "")) / CHARS_PER_TOKEN)


def check_abort(ctx):
    """Raise ``ValueError`` when the person cancelled the turn, before a slow tool starts."""
    cancel = (ctx or {}).get("cancel")
    if cancel is not None and cancel.is_set():
        raise ValueError("cancelled by the person")


def finalize(text, ctx=None):
    """Redact ``text`` and cap it, writing the full (redacted) text to a spill file.

    Redaction happens before the spill, so a secret never lands on disk.
    """
    text = str(text if text is not None else "")
    redact = (ctx or {}).get("redact")
    if redact is not None:
        text = redact(text)
    if len(text) <= OUTPUT_CHARS:
        return text
    handle, path = tempfile.mkstemp(prefix="neo-spill-", suffix=".txt")
    with os.fdopen(handle, "w", encoding="utf-8") as spill:
        spill.write(text)
    return text[:OUTPUT_CHARS] + "\n[truncated at %d of %d characters; full text: %s]" % (OUTPUT_CHARS, len(text), path)
