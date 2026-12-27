---
name: self-customize
description: Change how Hotfix itself works, from adding a skill or tool to making a custom version of the harness or Coder.
interactive_only: true
---

# Customizing Hotfix

The person owns Hotfix. Pick the smallest change that does the job.

## Changes that need no new version

| Want | Do |
|---|---|
| New know-how | `manage_skill` install, `kind=skill` (see the `skill-author` skill) |
| Standing instruction | `manage_skill` install, `kind=rule` |
| New ability | `manage_skill` install, `kind=tool`: a Python file with `TOOL_SPEC` and `run(args, context)` |
| Specialist for a kind of work | `manage_skill` install, `kind=agent`: frontmatter `name`, `description`, `tools` |
| Outside service | `manage_mcp` add |
| Different voice or identity | write `~/.hotfix/prompt/identity/SOUL.md` (your copy wins over the shipped one) |

A tool file is one Python module. Write it here and install it; do not go looking for a validator, the install checks it and loads it on the next turn:

```python
TOOL_SPEC = {
    "name": "reverse_string",
    "description": "Reverse a string.",
    "parameters": {"type": "object", "properties": {"text": {"type": "string"}}, "required": ["text"]},
}


def run(args, context):
    """Return ``args["text"]`` reversed."""
    return args["text"][::-1]
```

## Deeper changes: a custom version

1. `introspect_self` to find the running harness and Coder folders.
2. `manage_version` with `action=fork` to copy the harness, Coder, or both into a named version. Never edit the running version or the original.
3. Edit the copy, then `manage_version` with `action=test` until it passes. If it fails, say what failed.
4. Give the person the exact `hotfix launch --harness <name> --coder <name>` command, ready to copy, and offer to open it.
5. Make it the default only if they clearly ask (`hotfix generation use <name>`). `hotfix generation use neo-04a` or `hotfix launch --harness neo-04a` gets them back to standard Hotfix.
