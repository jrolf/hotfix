"""Contract-aware guidance for benchmark builds and clean-room verification (V4c Slice C).

Why this exists. In the SAGE-50 5x5 campaign the clean-room verifier was a weak oracle: of the
tfc-v4b trials that produced code, the ones where it reported "passed" still failed the hidden
tests 56 percent of the time, and "partial" verdicts failed 49 percent. The misses were
semantic, not syntactic: a dictionary iterated by value where the task meant key, an interval
step read as seconds when the task said milliseconds, a numeric step passed where a string
frequency was required. Neither the builder nor the verifier had been asked to pin those
readings down before trusting the code.

Two small additions, both appended to a specialist's contract objective and both inert unless
``tfc.config.eval_enforced(config)`` is True (interactive sessions never see them):

  - ``with_contract_checkpoint``: before its first edit, the builder states the contract it is
    implementing in a few lines (inputs and which part of each is meaningful, outputs and
    types, units, boundary behavior taken from the task's own examples) and runs every example
    the task text gives.
  - ``with_verifier_probes``: the verifier derives its checks from the task text. It runs each
    example the task gives, and for each stated unit, type or key-versus-value reading it runs
    one check that tells the right reading apart from the nearest wrong one.

The contract-literal doctrine stays: neither addition asks for validation or behavior the task
did not request.
"""

from hotfix_harness.config import eval_enforced

CONTRACT_CHECKPOINT_TEXT = (
    "## Contract Checkpoint (before your first edit)\n"
    "Before you write any code, state the contract in 4 to 6 short lines: each input and which part "
    "of it matters (for a dict, the keys or the values; for a number, its unit), each output and its "
    "exact type or format, and the boundary behavior the task's own examples show. Then implement "
    "exactly that. After your first edit, run every example the task text gives and compare the "
    "result to the stated expectation before you do anything else."
)

VERIFIER_PROBES_TEXT = (
    "## Probe Requirements\n"
    "Derive your checks from the task text, not from the code under test. (1) Run every example the "
    "task gives, exactly as written, and compare to the stated expectation. (2) For each input whose "
    "meaning the task fixes (a unit, a type, keys versus values, inclusive versus exclusive ends), "
    "run one check whose result differs between the correct reading and the nearest wrong reading. "
    "(3) Treat any difference from the task text as a failure and cite the case in `reason`. Do not "
    "fail the build for behavior the task does not state. (4) Run the narrowest test target that covers "
    "the changed files (one file, package or -run filter), never the whole repository."
)

GUIDED_ROLES = {
    "builder": CONTRACT_CHECKPOINT_TEXT,
    "debugger": CONTRACT_CHECKPOINT_TEXT,
}


def _append_to_objective(contract, text):
    """Return a copy of ``contract`` whose objective ends with ``text`` (once)."""
    objective = str(contract.get("objective") or "").strip()
    if text in objective:
        return contract
    updated = dict(contract)
    updated["objective"] = (objective + "\n\n" + text).strip()
    return updated


def with_contract_checkpoint(contract, config):
    """Append the Contract Checkpoint to a builder or debugger contract under eval enforcement.

    Other roles, non-dict contracts and interactive sessions are returned unchanged.

    Examples::

        >>> cfg = {"eval_enforcement": True, "profile": "eval"}
        >>> out = with_contract_checkpoint({"role": "builder", "objective": "Do X"}, cfg)
        >>> out["objective"].startswith("Do X") and "Contract Checkpoint" in out["objective"]
        True
        >>> with_contract_checkpoint({"role": "builder", "objective": "Do X"}, {"profile": "eval"})
        {'role': 'builder', 'objective': 'Do X'}
    """
    if not isinstance(contract, dict) or not eval_enforced(config):
        return contract
    text = GUIDED_ROLES.get(str(contract.get("role") or "").strip().lower())
    if not text:
        return contract
    return _append_to_objective(contract, text)


def with_verifier_probes(contract, config):
    """Append the Probe Requirements to a clean-room verifier contract under eval enforcement."""
    if not isinstance(contract, dict) or not eval_enforced(config):
        return contract
    # The verifier contract is derived from the build contract, so it inherits the builder-only
    # Contract Checkpoint text; remove it so the verifier is not told to "edit" anything.
    cleaned = dict(contract)
    cleaned["objective"] = str(contract.get("objective") or "").replace(CONTRACT_CHECKPOINT_TEXT, "").strip()
    return _append_to_objective(cleaned, VERIFIER_PROBES_TEXT)
