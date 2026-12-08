"""Strategist, 6-Specialist ephemeral kernel, MMUAgent, and 3-Hop Admission Gateway."""

from hotfix_harness.roles.contracts import (
    TASK_CONTRACT_SCHEMA,
    UPWARD_VERDICT_SCHEMA,
    intersect_allowed_paths,
    validate_and_cap_verdict,
    validate_task_contract,
    wrap_quarantined_verdict,
)
from hotfix_harness.roles.gateway import MUTATING_ROLES, ROLE_ALLOWED_SUBDELEGATIONS, AdmissionGateway
from hotfix_harness.roles.mmu_agent import MMUAgent
from hotfix_harness.roles.specialists import execute_specialist_loop
from hotfix_harness.roles.strategist import (
    StrategistSession,
    classify_turn_routing,
    run_verified_build_workflow,
)

__all__ = [
    "AdmissionGateway",
    "MMUAgent",
    "MUTATING_ROLES",
    "ROLE_ALLOWED_SUBDELEGATIONS",
    "StrategistSession",
    "TASK_CONTRACT_SCHEMA",
    "UPWARD_VERDICT_SCHEMA",
    "classify_turn_routing",
    "execute_specialist_loop",
    "intersect_allowed_paths",
    "run_verified_build_workflow",
    "validate_and_cap_verdict",
    "validate_task_contract",
    "wrap_quarantined_verdict",
]
