"""Declarative ``Deny > Ask > Allow`` Policy Engine for ThoughtFlow Coder V3.

Loads policy rules from ``<HOTFIX_HOME>/policy.json`` and (when trusted) ``<cwd>/.tfc/policy.json``.
Every rule entry is a plain dict supporting any combination of:

    {"tool": "bash_*", "command": "rm -rf*", "path": "*.env*", "reason": "..."}

Precedence is strictly deterministic:
  1. Any matching ``deny`` rule -> ``decision="deny"``
  2. Else any matching ``ask`` rule -> ``decision="ask"``
  3. Else any matching ``allow`` rule -> ``decision="allow"``
  4. Else default ``decision="allow"``
"""

import fnmatch
import json
import os
import re

from hotfix_harness.config import project_hotfix_dir, project_legacy_tfc_dir, hotfix_home


def _load_policy_file(path):
    """Load one ``policy.json`` file into a normalized ``{deny, ask, allow}`` dict."""
    if not path or not os.path.isfile(path):
        return {"deny": [], "ask": [], "allow": []}
    try:
        with open(path, "r", encoding="utf-8") as handle:
            data = json.load(handle)
    except (OSError, ValueError):
        return {"deny": [], "ask": [], "allow": []}
    if not isinstance(data, dict):
        return {"deny": [], "ask": [], "allow": []}
    return {
        "deny": [r for r in (data.get("deny") or []) if isinstance(r, dict)],
        "ask": [r for r in (data.get("ask") or []) if isinstance(r, dict)],
        "allow": [r for r in (data.get("allow") or []) if isinstance(r, dict)],
    }


def _rule_matches(rule, tool_name, args):
    """Return True if every specified matcher in ``rule`` matches ``(tool_name, args)``."""
    t_pat = rule.get("tool")
    if t_pat and not fnmatch.fnmatch(str(tool_name or ""), str(t_pat)):
        return False

    args_dict = args if isinstance(args, dict) else {}
    p_pat = rule.get("path")
    if p_pat:
        target_path = str(
            args_dict.get("path")
            or args_dict.get("file_path")
            or args_dict.get("target")
            or ""
        ).replace(os.sep, "/")
        if not target_path:
            return False
        if not (
            fnmatch.fnmatch(target_path, str(p_pat))
            or fnmatch.fnmatch(os.path.basename(target_path), str(p_pat))
        ):
            return False

    c_pat = rule.get("command")
    if c_pat:
        cmd_val = str(args_dict.get("command") or args_dict.get("cmd") or "")
        if not cmd_val:
            return False
        matched_glob = fnmatch.fnmatch(cmd_val, str(c_pat))
        matched_re = False
        if not matched_glob:
            try:
                matched_re = bool(re.search(str(c_pat), cmd_val))
            except re.error:
                matched_re = False
        if not (matched_glob or matched_re):
            return False

    return bool(t_pat or p_pat or c_pat)


class PolicyEngine:
    """Evaluates tool invocations against inline ``team.json`` and/or ``policy.json`` rules."""

    def __init__(self, cwd=None, home_dir=None, trusted=False, bare=False, inline_policy=None, hermetic=False):
        self.cwd = cwd
        self.home_dir = home_dir
        self.trusted = bool(trusted)
        self.bare = bool(bare)
        self.inline_policy = dict(inline_policy) if isinstance(inline_policy, dict) else None
        self.hermetic = bool(hermetic)
        self.rules = {"deny": [], "ask": [], "allow": []}
        # V4b session-mode overlay: tool names denied for the current mode (ask mode
        # denies every mutating tool). It is separate from ``rules`` so ``reload`` never
        # clears it, and ``evaluate`` checks it before the ``bare`` shortcut.
        self.mode_overlay = {"mode": "", "deny": []}
        self.reload()

    def set_mode_overlay(self, mode, denied_tools):
        """Install the session-mode overlay: ``denied_tools`` are refused while ``mode`` holds.

        Example::

            engine.set_mode_overlay("ask", ["edit", "write", "bash_scoped", "run_checks"])
            engine.evaluate("edit")["decision"]   # "deny", even when bare
            engine.set_mode_overlay("agent", [])  # lifts the overlay
        """
        self.mode_overlay = {"mode": str(mode or ""), "deny": [str(n) for n in (denied_tools or [])]}

    def reload(self):
        """Reload policy from ``inline_policy`` and (unless ``bare``/``hermetic``) disk ``policy.json``."""
        merged = {"deny": [], "ask": [], "allow": []}
        if self.bare:
            self.rules = merged
            return merged

        if self.inline_policy is not None:
            for bucket in ("deny", "ask", "allow"):
                merged[bucket].extend(
                    r for r in (self.inline_policy.get(bucket) or []) if isinstance(r, dict)
                )

        if not self.hermetic:
            paths = [os.path.join(self.home_dir or hotfix_home(), "policy.json")]
            if self.cwd and self.trusted:
                paths.append(os.path.join(project_hotfix_dir(self.cwd), "policy.json"))
                paths.append(os.path.join(project_legacy_tfc_dir(self.cwd), "policy.json"))

            for path in paths:
                loaded = _load_policy_file(path)
                for bucket in ("deny", "ask", "allow"):
                    merged[bucket].extend(loaded[bucket])

        self.rules = merged
        return merged

    def evaluate(self, tool_name, args=None):
        """Evaluate ``(tool_name, args)`` under strict ``Deny > Ask > Allow`` precedence.

        The session-mode overlay wins over everything, including ``bare``: a bare session
        drops user policy files, but ask mode is the person's live instruction.
        """
        if str(tool_name) in self.mode_overlay["deny"]:
            mode = self.mode_overlay["mode"]
            return {
                "decision": "deny",
                "reason": "The session is in %s mode, which does not allow %s. Switch to agent mode to change files." % (mode, tool_name),
                "rule": {"mode": mode, "tool": str(tool_name)},
            }
        if self.bare:
            return {"decision": "allow", "reason": "", "rule": None}

        for bucket in ("deny", "ask", "allow"):
            for rule in self.rules.get(bucket) or []:
                if _rule_matches(rule, tool_name, args):
                    return {
                        "decision": bucket,
                        "reason": str(rule.get("reason") or ("Matched policy %s rule." % bucket)),
                        "rule": dict(rule),
                    }
        return {"decision": "allow", "reason": "", "rule": None}

    def summary(self):
        """Return compact counts for ``introspect_harness``."""
        return {
            "deny": len(self.rules.get("deny") or []),
            "ask": len(self.rules.get("ask") or []),
            "allow": len(self.rules.get("allow") or []),
        }
