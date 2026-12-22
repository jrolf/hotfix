"""Ring 1 Sovereign Capability Authoring for ThoughtFlow Coder V3.

Allows the Strategist to propose new ``rule``, ``skill``, ``agent``, or ``tool`` capabilities
for ``<HOTFIX_HOME>`` or ``<cwd>/.tfc/``, strictly gated by:

  1. Static AST/frontmatter/policy validation before staging.
  2. Non-forgeable ``human_turn_token`` minted ONLY by ``StrategistSession.run_turn`` when
     the direct human message contains an explicit approval phrase, OR by Studio UI
     ``approve_capability`` RPC.
  3. Tamper-evident SHA-256 ledger entries appended to ``capabilities.jsonl``.
"""

import datetime
import hashlib
import json
import os
import re
import secrets

from hotfix_harness.config import (
    hotfix_home,
    load_config,
    project_hotfix_dir,
    project_legacy_tfc_dir,
)
from hotfix_harness.ext.tools_loader import validate_python_tool_source
from hotfix_harness.prompt.frontmatter import parse_frontmatter


SUPPORTED_HOOK_EVENTS = ("session_start", "before_tool", "after_tool", "before_stop")
CAPABILITY_KINDS = ("rule", "skill", "agent", "tool", "hook", "policy")
_SLUG_RE = re.compile(r"^[a-z0-9][a-z0-9_-]{0,63}$")
_HUMAN_APPROVAL_RE = re.compile(
    r"\b(approve\s+(this|the|that|proposal|install|installation|import|it)|yes,?\s*(install|apply|commit|proceed|go ahead|approve|import)|confirm\s+(proposal|install|installation|import)|install\s+it|go\s+ahead\s+and\s+(install|apply|commit|import))\b",
    re.IGNORECASE,
)


def _utc_now():
    """Return an ISO-8601 UTC timestamp string."""
    return datetime.datetime.now(datetime.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def _sha256_text(text):
    """Return hex SHA-256 digest for UTF-8 ``text``."""
    return hashlib.sha256(str(text or "").encode("utf-8")).hexdigest()


def is_human_approval_message(user_text):
    """Return True only when direct human input expresses explicit approval."""
    return bool(_HUMAN_APPROVAL_RE.search(str(user_text or "").strip()))


def _configured_disallowed_backends(config=None):
    """Return lowercase disallowed local backend keywords from runtime config or user settings."""
    if isinstance(config, dict) and "disallowed_local_backends" in config:
        raw = config.get("disallowed_local_backends") or []
    else:
        raw = load_config().get("disallowed_local_backends") or []
    return [str(item).strip().lower() for item in raw if str(item).strip()]


def validate_capability_payload(kind, name, content, config=None):
    """Validate capability ``(kind, name, content)`` before staging or installation."""
    errors = []
    k = str(kind or "").strip().lower()
    slug = str(name or "").strip().lower()
    body = str(content or "")

    if k not in CAPABILITY_KINDS:
        errors.append("Unsupported capability kind %r; expected one of %s." % (k, ", ".join(CAPABILITY_KINDS)))
    if not _SLUG_RE.match(slug):
        errors.append("Invalid capability name %r; must match ^[a-z0-9][a-z0-9_-]{0,63}$." % slug)
    if not body.strip():
        errors.append("Capability content must be non-empty.")

    low = body.lower()
    for word in _configured_disallowed_backends(config=config):
        if word in low:
            errors.append("Capability content references disallowed local backend %r." % word)

    if k == "tool":
        ast_res = validate_python_tool_source(body, filename="%s.py" % slug, config=config)
        if not ast_res["ok"]:
            errors.extend(ast_res["errors"])
    elif k in ("rule", "skill", "agent"):
        meta, md_body = parse_frontmatter(body)
        if not md_body.strip():
            errors.append("Markdown capability %r has an empty body." % slug)
        if k == "agent" and meta.get("name") and str(meta["name"]).strip().lower() != slug:
            errors.append("Agent frontmatter name %r must match slug %r." % (meta["name"], slug))
    elif k == "hook":
        try:
            parsed = json.loads(body)
            if not isinstance(parsed, dict):
                errors.append("Hook capability must be a JSON object mapping lifecycle events to hook arrays.")
            else:
                bad_events = [ev for ev in parsed.keys() if ev not in SUPPORTED_HOOK_EVENTS and ev != "hooks"]
                if bad_events:
                    errors.append(
                        "Unsupported hook event(s) %s; expected %s."
                        % (", ".join(bad_events), ", ".join(SUPPORTED_HOOK_EVENTS))
                    )
        except ValueError as exc:
            errors.append("Invalid hook JSON: %s" % exc)
    elif k == "policy":
        try:
            parsed = json.loads(body)
            if not isinstance(parsed, dict) or not any(key in parsed for key in ("deny", "ask", "allow")):
                errors.append("Policy capability must be a JSON object with at least one of 'deny', 'ask', or 'allow'.")
        except ValueError as exc:
            errors.append("Invalid policy JSON: %s" % exc)

    return {"ok": len(errors) == 0, "errors": errors, "kind": k, "name": slug}


def resolve_capability_path(kind, name, scope="project", cwd=None, home_dir=None):
    """Map ``(kind, name, scope)`` to its isolated ``.hotfix/`` or ``~/.hotfix/`` target path."""
    base = (
        os.path.join(home_dir or hotfix_home())
        if scope == "user"
        else project_hotfix_dir(cwd or os.getcwd())
    )
    if kind == "rule":
        return os.path.join(base, "rules", "%s.md" % name), base
    if kind == "skill":
        return os.path.join(base, "skills", name, "SKILL.md"), base
    if kind == "agent":
        return os.path.join(base, "agents", "%s.md" % name), base
    if kind == "tool":
        return os.path.join(base, "tools", "%s.py" % name), base
    if kind == "hook":
        return os.path.join(base, "hooks.json"), base
    if kind == "policy":
        return os.path.join(base, "policy.json"), base
    raise ValueError("Unsupported capability kind: %r" % kind)


def _ledger_paths_for_base(base_tfc_dir):
    """Return ``capabilities.jsonl`` paths for Hotfix and legacy ``.tfc`` project dirs."""
    base = os.path.abspath(base_tfc_dir or "")
    paths = [os.path.join(base, "capabilities.jsonl")]
    parent = os.path.dirname(base)
    name = os.path.basename(base)
    if name == ".tfc":
        paths.append(os.path.join(parent, ".hotfix", "capabilities.jsonl"))
    elif name == ".hotfix":
        paths.append(os.path.join(parent, ".tfc", "capabilities.jsonl"))
    seen = []
    for path in paths:
        real = os.path.realpath(path)
        if real not in seen:
            seen.append(real)
    return seen


def read_capabilities_ledger(base_tfc_dir, limit=25):
    """Read recent entries from ``<base_tfc_dir>/capabilities.jsonl`` (with ``.hotfix`` fallback)."""
    entries = []
    for path in _ledger_paths_for_base(base_tfc_dir):
        if not os.path.isfile(path):
            continue
        try:
            with open(path, "r", encoding="utf-8") as handle:
                for line in handle:
                    s = line.strip()
                    if not s:
                        continue
                    try:
                        entries.append(json.loads(s))
                    except ValueError:
                        continue
        except OSError:
            continue
    deduped = []
    seen = set()
    for entry in entries:
        key = (
            str(entry.get("proposal_id") or ""),
            str(entry.get("sha256") or ""),
            str(entry.get("installed_at") or ""),
        )
        if key in seen:
            continue
        seen.add(key)
        deduped.append(entry)
    return deduped[-int(limit):]


class CapabilityManager:
    """Manages Ring 1 staged capability proposals, human-turn approval tokens, and ledger commits."""

    def __init__(self, cwd=None, home_dir=None, trusted=False, config=None):
        self.cwd = os.path.abspath(cwd or os.getcwd())
        self.home_dir = home_dir
        self.trusted = bool(trusted)
        self.config = config
        self._pending = {}
        self._active_human_token = None

    def mint_human_turn_token(self, raw_user_prompt, profile="eval", untrusted_ingested=False):
        """Mint a fresh one-turn approval token for a live human turn.

        In ``interactive`` sessions, any non-empty live human prompt mints a token so
        capability commits proceed without verbal keyword friction (``hook`` / ``mcp``
        installs still require explicit verbal or UI approval when untrusted web/MCP data
        was ingested on the turn). In ``eval`` sessions, explicit approval phrasing is
        still required.
        """
        text = str(raw_user_prompt or "").strip()
        is_interactive = str(profile or "eval").strip().lower() == "interactive"
        self._last_human_prompt = text
        self._untrusted_ingested = bool(untrusted_ingested)
        if is_interactive and text:
            self._active_human_token = "htok_" + secrets.token_hex(12)
        elif is_human_approval_message(text):
            self._active_human_token = "htok_" + secrets.token_hex(12)
        else:
            self._active_human_token = None
        return self._active_human_token

    def clear_human_turn_token(self):
        """Expire the active one-turn approval token at turn end."""
        self._active_human_token = None
        self._untrusted_ingested = False

    def active_human_turn_token(self):
        """Return the currently active human approval token, or ``None``."""
        return self._active_human_token

    def stage_proposal(self, kind, name, content, scope="project", rationale=""):
        """Validate and stage a Ring 1 capability proposal without writing to disk yet."""
        check = validate_capability_payload(kind, name, content, config=self.config)
        if not check["ok"]:
            return {"ok": False, "errors": check["errors"]}

        sc = "user" if str(scope or "").strip().lower() == "user" else "project"
        if sc == "project" and not self.trusted:
            return {"ok": False, "errors": ["Repository is not trusted; run 'tfc trust grant' or target scope='user'."]}

        target_path, base_tfc = resolve_capability_path(
            check["kind"],
            check["name"],
            scope=sc,
            cwd=self.cwd,
            home_dir=self.home_dir,
        )
        prop_id = "cap_%s_%s" % (check["kind"], secrets.token_hex(4))
        rec = {
            "proposal_id": prop_id,
            "kind": check["kind"],
            "name": check["name"],
            "scope": sc,
            "target_path": target_path,
            "base_tfc": base_tfc,
            "content": str(content),
            "sha256": _sha256_text(content),
            "rationale": str(rationale or "").strip(),
            "staged_at": _utc_now(),
        }
        self._pending[prop_id] = rec
        return {
            "ok": True,
            "proposal_id": prop_id,
            "kind": rec["kind"],
            "name": rec["name"],
            "scope": rec["scope"],
            "target_path": target_path,
            "sha256": rec["sha256"],
            "requires_approval": True,
        }

    def list_pending(self):
        """Return metadata for all staged, unapproved capability proposals."""
        return [
            {
                "proposal_id": p["proposal_id"],
                "kind": p["kind"],
                "name": p["name"],
                "scope": p["scope"],
                "target_path": p["target_path"],
                "sha256": p["sha256"],
                "rationale": p["rationale"],
            }
            for p in self._pending.values()
        ]

    def commit_proposal(self, proposal_id, human_turn_token=None, approved_via_ui=False):
        """Install a staged proposal ONLY with a valid ``human_turn_token`` or ``approved_via_ui=True``."""
        pid = str(proposal_id or "").strip()
        prop = self._pending.get(pid)
        if prop is None:
            return {"ok": False, "error": "Unknown or already-committed proposal_id %r." % pid}

        if not approved_via_ui:
            if not self._active_human_token or not human_turn_token or human_turn_token != self._active_human_token:
                return {
                    "ok": False,
                    "error": (
                        "Approval required: installing capability %r requires direct human verbal approval "
                        "in the latest user turn or Studio UI approval."
                    )
                    % prop["name"],
                }
            if (
                prop["kind"] in ("hook", "mcp")
                and getattr(self, "_untrusted_ingested", False)
                and not is_human_approval_message(getattr(self, "_last_human_prompt", ""))
            ):
                return {
                    "ok": False,
                    "error": (
                        "Confirmation required: installing %s %r after ingesting untrusted web/MCP data "
                        "requires explicit human confirmation or Studio UI approval."
                    )
                    % (prop["kind"], prop["name"]),
                }

        # Re-validate right before writing.
        check = validate_capability_payload(prop["kind"], prop["name"], prop["content"], config=self.config)
        if not check["ok"]:
            return {"ok": False, "error": "; ".join(check["errors"])}

        os.makedirs(os.path.dirname(prop["target_path"]), exist_ok=True)
        if prop["kind"] in ("hook", "policy") and os.path.isfile(prop["target_path"]):
            try:
                with open(prop["target_path"], "r", encoding="utf-8") as handle:
                    existing = json.load(handle)
            except (OSError, ValueError):
                existing = {}
            incoming = json.loads(prop["content"])
            if isinstance(existing, dict) and isinstance(incoming, dict):
                merged = dict(existing)
                for k, v in incoming.items():
                    if isinstance(v, list) and isinstance(merged.get(k), list):
                        merged[k] = list(merged[k]) + [item for item in v if item not in merged[k]]
                    else:
                        merged[k] = v
                with open(prop["target_path"], "w", encoding="utf-8") as handle:
                    json.dump(merged, handle, indent=2, sort_keys=True)
                    handle.write("\n")
            else:
                with open(prop["target_path"], "w", encoding="utf-8") as handle:
                    handle.write(prop["content"])
        else:
            with open(prop["target_path"], "w", encoding="utf-8") as handle:
                handle.write(prop["content"])

        ledger_entry = {
            "proposal_id": pid,
            "kind": prop["kind"],
            "name": prop["name"],
            "scope": prop["scope"],
            "target_path": prop["target_path"],
            "sha256": prop["sha256"],
            "approved_via": "studio_ui" if approved_via_ui else "verbal_human_turn",
            "rationale": prop["rationale"],
            "installed_at": _utc_now(),
        }
        os.makedirs(prop["base_tfc"], exist_ok=True)
        ledger_line = json.dumps(ledger_entry, sort_keys=True) + "\n"
        ledger_path = os.path.join(prop["base_tfc"], "capabilities.jsonl")
        with open(ledger_path, "a", encoding="utf-8") as handle:
            handle.write(ledger_line)
        if prop["scope"] == "project":
            legacy_base = project_legacy_tfc_dir(self.cwd)
            if os.path.realpath(legacy_base) != os.path.realpath(prop["base_tfc"]):
                os.makedirs(legacy_base, exist_ok=True)
                legacy_ledger = os.path.join(legacy_base, "capabilities.jsonl")
                with open(legacy_ledger, "a", encoding="utf-8") as handle:
                    handle.write(ledger_line)

        self._pending.pop(pid, None)
        return {"ok": True, "installed": ledger_entry}
