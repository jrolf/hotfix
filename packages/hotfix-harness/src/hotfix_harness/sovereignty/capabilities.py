"""Strategist-only Capability Gate enforcing zero Specialist privilege self-escalation."""

import json
import os

from hotfix_harness.config import hotfix_home
from hotfix_harness.sovereignty.ledger import AuditLedger


class CapabilityGate:
    """Governs capability grants (network domains, secret leases, external writes).

    Hard Perimeter Rule: ONLY the ``Hop 0`` Strategist may request a capability elevation. Any
    Specialist (``Hop >= 1`` or ``role != 'strategist'``) attempting to request a capability is
    deterministically rejected and recorded in the SHA-256 ``AuditLedger``.
    """

    def __init__(self, ledger=None, grants_path=None, approve_fn=None):
        self.ledger = ledger or AuditLedger()
        self.grants_path = grants_path or os.path.join(hotfix_home(), "capabilities.json")
        self.approve_fn = approve_fn
        self._session_grants = set()
        self._durable_grants = self._load_durable()

    def _load_durable(self):
        if not os.path.isfile(self.grants_path):
            return set()
        try:
            with open(self.grants_path, "r", encoding="utf-8") as handle:
                items = json.load(handle)
            return {(str(x["capability"]), str(x["target"])) for x in items if isinstance(x, dict)}
        except (OSError, ValueError, KeyError):
            return set()

    def _save_durable(self):
        os.makedirs(os.path.dirname(self.grants_path), exist_ok=True)
        payload = [{"capability": c, "target": t} for c, t in sorted(self._durable_grants)]
        with open(self.grants_path, "w", encoding="utf-8") as handle:
            json.dump(payload, handle, indent=2, sort_keys=True)
        try:
            os.chmod(self.grants_path, 0o600)
        except OSError:
            pass

    def has_capability(self, capability, target):
        """Return True when ``(capability, target)`` or wildcard ``(capability, '*')`` is granted."""
        pair = (str(capability), str(target))
        wild = (str(capability), "*")
        return (
            pair in self._session_grants
            or wild in self._session_grants
            or pair in self._durable_grants
            or wild in self._durable_grants
        )

    def grant(self, capability, target, durable=False, actor="user"):
        """Explicitly grant ``(capability, target)`` for the current session or durably."""
        pair = (str(capability), str(target))
        if durable:
            self._durable_grants.add(pair)
            self._save_durable()
        else:
            self._session_grants.add(pair)
        self.ledger.append(
            "capability_granted",
            {"capability": pair[0], "target": pair[1], "durable": bool(durable)},
            actor=actor,
        )

    def request_capability(
        self,
        proposer_role,
        proposer_hop,
        capability,
        target,
        justification,
        memory=None,
    ):
        """Evaluate a capability request; auto-reject any caller other than ``Hop 0`` Strategist."""
        role = str(proposer_role or "").lower()
        hop = int(proposer_hop or 0)
        cap = str(capability or "").strip()
        tgt = str(target or "").strip()

        if role != "strategist" or hop != 0:
            self.ledger.append(
                "capability_escalation_denied",
                {
                    "proposer_role": role,
                    "proposer_hop": hop,
                    "capability": cap,
                    "target": tgt,
                    "reason": "Only Hop 0 strategist may propose capabilities.",
                },
                actor="%s_hop%d" % (role, hop),
            )
            return {
                "approved": False,
                "capability": cap,
                "target": tgt,
                "reason": "Privilege boundary violation: only Hop 0 Strategist may request capabilities.",
            }

        if self.has_capability(cap, tgt):
            return {"approved": True, "capability": cap, "target": tgt, "reason": "Already granted."}

        self.ledger.append(
            "capability_proposed",
            {"capability": cap, "target": tgt, "justification": str(justification or "")[:300]},
            actor="strategist_hop0",
        )

        if callable(self.approve_fn):
            decision = self.approve_fn(cap, tgt, justification)
            approved = bool(decision if not isinstance(decision, dict) else decision.get("approved"))
            durable = bool(decision.get("durable")) if isinstance(decision, dict) else False
            if approved:
                self.grant(cap, tgt, durable=durable, actor="user_approval")
                return {"approved": True, "capability": cap, "target": tgt, "durable": durable}
            self.ledger.append(
                "capability_denied",
                {"capability": cap, "target": tgt, "reason": "Denied by user approval callback."},
                actor="user_approval",
            )
            return {"approved": False, "capability": cap, "target": tgt, "reason": "Denied by user."}

        if memory is not None and hasattr(memory, "suspend"):
            memory.suspend(
                reason="Approve capability %s on %s? (%s)" % (cap, tgt, justification),
                pending={"choices": ["approve_once", "approve_durable", "deny"]},
            )
            return {"approved": False, "pending_user": True, "capability": cap, "target": tgt}

        return {"approved": False, "capability": cap, "target": tgt, "reason": "No approval channel available."}
