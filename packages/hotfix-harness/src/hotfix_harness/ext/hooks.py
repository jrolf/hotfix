"""4-Event Lifecycle Hook Bus for ThoughtFlow Coder V3.

Supports exactly four deterministic lifecycle events loaded from ``<HOTFIX_HOME>/hooks.json``
and (when trusted) ``<cwd>/.tfc/hooks.json``:

  - ``session_start``: fires once when a session initializes
  - ``before_tool``:   fires before any tool execution (can allow, deny, or modify args)
  - ``after_tool``:    fires after tool execution (can append audit notes or observe output)
  - ``before_stop``:   fires before finalizing a turn (can append final check notes)

Each hook entry supports either an in-process Python callback (registered via ``register``)
or a declarative shell command with ``timeout`` (default 10s), optional ``tools`` filter,
and ``fail_closed`` (defaults to True for ``before_tool``, False for advisory hooks).
"""

import fnmatch
import json
import os
import subprocess

from hotfix_harness.config import project_hotfix_dir, project_legacy_tfc_dir, hotfix_home
from hotfix_harness.sovereignty.redact import redact_object
from hotfix_harness.sovereignty.secrets import scrubbed_subprocess_env


HOOK_EVENTS = ("session_start", "before_tool", "after_tool", "before_stop")


def _load_hooks_file(path):
    """Load one ``hooks.json`` file into a normalized ``event -> list[dict]`` map."""
    empty = {ev: [] for ev in HOOK_EVENTS}
    if not path or not os.path.isfile(path):
        return empty
    try:
        with open(path, "r", encoding="utf-8") as handle:
            data = json.load(handle)
    except (OSError, ValueError):
        return empty
    if not isinstance(data, dict):
        return empty
    out = {ev: [] for ev in HOOK_EVENTS}
    for ev in HOOK_EVENTS:
        entries = data.get(ev) or []
        if isinstance(entries, list):
            for item in entries:
                if isinstance(item, dict) and item.get("command"):
                    out[ev].append(dict(item))
    return out


class HookBus:
    """Executes declarative shell hooks and registered Python hooks across 4 lifecycle events."""

    def __init__(self, cwd=None, home_dir=None, trusted=False, bare=False, inline_hooks=None, hermetic=False):
        self.cwd = cwd or os.getcwd()
        self.home_dir = home_dir
        self.trusted = bool(trusted)
        self.bare = bool(bare)
        self.inline_hooks = dict(inline_hooks) if isinstance(inline_hooks, dict) else None
        self.hermetic = bool(hermetic)
        self._shell_hooks = {ev: [] for ev in HOOK_EVENTS}
        self._py_hooks = {ev: [] for ev in HOOK_EVENTS}
        self.reload()

    def reload(self):
        """Reload declarative hooks from ``inline_hooks`` and (unless ``bare``/``hermetic``) ``hooks.json``."""
        merged = {ev: [] for ev in HOOK_EVENTS}
        if self.bare:
            self._shell_hooks = merged
            return merged

        if self.inline_hooks is not None:
            for ev in HOOK_EVENTS:
                for item in self.inline_hooks.get(ev) or []:
                    if isinstance(item, dict) and item.get("command"):
                        merged[ev].append(dict(item))

        if not self.hermetic:
            paths = [os.path.join(self.home_dir or hotfix_home(), "hooks.json")]
            if self.cwd and self.trusted:
                paths.append(os.path.join(project_hotfix_dir(self.cwd), "hooks.json"))
                paths.append(os.path.join(project_legacy_tfc_dir(self.cwd), "hooks.json"))

            for path in paths:
                loaded = _load_hooks_file(path)
                for ev in HOOK_EVENTS:
                    merged[ev].extend(loaded[ev])

        self._shell_hooks = merged
        return merged

    def register(self, event, callback, tools=None, fail_closed=None):
        """Register an in-process Python hook callable for ``event``."""
        if event not in HOOK_EVENTS:
            raise ValueError("Unknown hook event %r; expected one of %s." % (event, ", ".join(HOOK_EVENTS)))
        self._py_hooks[event].append({
            "fn": callback,
            "tools": list(tools or []),
            "fail_closed": (event == "before_tool") if fail_closed is None else bool(fail_closed),
        })

    def _matches_tool(self, hook_cfg, payload):
        """Return True if ``hook_cfg['tools']`` is empty or matches ``payload['tool']``."""
        patterns = hook_cfg.get("tools") or []
        if not patterns:
            return True
        tool_name = str(payload.get("tool") or "")
        return any(fnmatch.fnmatch(tool_name, str(pat)) for pat in patterns)

    def _run_shell_hook(self, event, hook_cfg, payload):
        """Run one declarative shell hook with redacted JSON stdin and strict timeout."""
        timeout = max(1, min(60, int(hook_cfg.get("timeout") or 10)))
        fail_closed = bool(hook_cfg.get("fail_closed", event == "before_tool"))
        cmd = str(hook_cfg.get("command") or "").strip()
        if not cmd:
            return {"action": "allow"}

        try:
            proc = subprocess.run(
                cmd,
                shell=True,
                cwd=self.cwd,
                env=scrubbed_subprocess_env(),
                input=json.dumps(redact_object(payload), sort_keys=True),
                capture_output=True,
                text=True,
                timeout=timeout,
            )
        except Exception as exc:
            if fail_closed:
                return {"action": "deny", "reason": "Hook failed closed (%s): %s" % (event, exc)}
            return {"action": "allow", "note": "Hook warning (%s): %s" % (event, exc)}

        stdout = (proc.stdout or "").strip()
        if proc.returncode != 0:
            reason = (proc.stderr or stdout or ("exit code %d" % proc.returncode)).strip()[:300]
            if fail_closed:
                return {"action": "deny", "reason": "Hook denied (%s): %s" % (event, reason)}
            return {"action": "allow", "note": "Hook non-zero (%s): %s" % (event, reason)}

        if stdout.startswith("{"):
            try:
                parsed = json.loads(stdout)
                if isinstance(parsed, dict):
                    return parsed
            except ValueError:
                pass
        return {"action": "allow", "note": stdout[:300] if stdout else ""}

    def emit(self, event, payload=None):
        """Fire all hooks for ``event`` and return an aggregated decision dict."""
        if event not in HOOK_EVENTS or self.bare:
            return {"action": "allow", "args": (payload or {}).get("args"), "notes": [], "reason": ""}

        cur_payload = dict(payload or {})
        cur_args = cur_payload.get("args")
        notes = []

        for py_h in self._py_hooks.get(event) or []:
            if not self._matches_tool(py_h, cur_payload):
                continue
            try:
                res = py_h["fn"](dict(cur_payload, args=cur_args)) or {}
            except Exception as exc:
                if py_h["fail_closed"]:
                    return {"action": "deny", "args": cur_args, "notes": notes, "reason": "Python hook error: %s" % exc}
                notes.append("Python hook warning: %s" % exc)
                continue
            if isinstance(res, dict):
                if res.get("note"):
                    notes.append(str(res["note"]))
                if res.get("action") == "deny":
                    return {
                        "action": "deny",
                        "args": cur_args,
                        "notes": notes,
                        "reason": str(res.get("reason") or "Denied by hook."),
                    }
                if res.get("action") == "modify" and isinstance(res.get("args"), dict):
                    cur_args = dict(res["args"])

        for sh_h in self._shell_hooks.get(event) or []:
            if not self._matches_tool(sh_h, cur_payload):
                continue
            res = self._run_shell_hook(event, sh_h, dict(cur_payload, args=cur_args))
            if res.get("note"):
                notes.append(str(res["note"]))
            if res.get("action") == "deny":
                return {
                    "action": "deny",
                    "args": cur_args,
                    "notes": notes,
                    "reason": str(res.get("reason") or "Denied by shell hook."),
                }
            if res.get("action") == "modify" and isinstance(res.get("args"), dict):
                cur_args = dict(res["args"])

        return {"action": "allow", "args": cur_args, "notes": notes, "reason": ""}

    def summary(self):
        """Return compact hook counts per event for ``introspect_harness``."""
        return {
            ev: len(self._shell_hooks.get(ev) or []) + len(self._py_hooks.get(ev) or [])
            for ev in HOOK_EVENTS
        }
