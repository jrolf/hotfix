"""V7f Behavior Contract tests: authoring, file names, classification, close, repair rollback, the kill switch, and fallback telemetry.

Everything is hermetic. A fake gateway stands in for the model: its ``acceptance_author``
call writes a scripted contract file into the scratch root, its ``continue_warm_specialist``
call applies a scripted edit to the workspace, and any call that must not happen (the critic's
``llm_builder``, the ``verifier`` role) raises. The last test class drives a scripted
``StrategistSession`` so the events can be checked on the same stream the headless JSON mode prints.
"""

import io
import json
import os
import subprocess
import tempfile
import unittest

from hotfix_harness.config import DEFAULT_CONFIG
from hotfix_harness.roles.behavior_contract import (
    AUTHOR_OBJECTIVE_TEMPLATE,
    author_behavior_contract,
    contract_eligible,
    prepare_behavior_contract,
    resolve_close_lane,
)
from hotfix_harness.roles.contracts import validate_task_contract
from hotfix_harness.roles.stage_clock import plan_stages
from hotfix_harness.config import load_config
from hotfix_harness.roles.strategist import (
    StrategistSession,
    run_verified_build_workflow,
    run_verify_repair_rounds,
)
from tests.test_v5c_slice5_verification import _init_repo as init_multi_file_repo
from tests.test_v5c_slice5_verification import _RoleQueueLLM

TASK = "Make val() in app.py return 2. For example val() == 2."

CONTRACT_TEMPLATE = """import sys
import traceback


{checks}


CHECKS = [{names}]


def _main():
    passed = 0
    failed = 0
    for check in CHECKS:
        try:
            check()
            passed += 1
        except Exception:
            failed += 1
            traceback.print_exc()
    print("CONTRACT_RESULT passed=%d failed=%d" % (passed, failed))
    sys.exit(1 if failed else 0)


_main()
"""

VAL_CHECK = (
    "def check_val():\n"
    "    # 'For example val() == 2.'\n"
    "    from app import val\n"
    "    assert val() == 2, 'val() returned %r' % (val(),)\n"
)

OTHER_CHECK = (
    "def check_other():\n"
    "    # 'other() keeps returning 5.'\n"
    "    from app import other\n"
    "    assert other() == 5, 'other() returned %r' % (other(),)\n"
)


def make_contract_source(*checks):
    """Return a contract script made of the given check-function sources."""
    names = []
    for source in checks:
        names.append(source.split("def ", 1)[1].split("(", 1)[0])
    return CONTRACT_TEMPLATE.format(checks="\n\n".join(checks), names=", ".join(names))


def init_repo(path, app_source="def val():\n    return 1\n\n\ndef other():\n    return 5\n"):
    """Create a one-commit git repo holding ``app.py`` so Tier-1 and snapshots work offline."""
    subprocess.run(["git", "init", "-q"], cwd=path, check=True)
    subprocess.run(["git", "config", "user.email", "test@example.com"], cwd=path, check=True)
    subprocess.run(["git", "config", "user.name", "Tester"], cwd=path, check=True)
    with open(os.path.join(path, "app.py"), "w", encoding="utf-8") as handle:
        handle.write(app_source)
    subprocess.run(["git", "add", "app.py"], cwd=path, check=True)
    subprocess.run(["git", "commit", "-qm", "init"], cwd=path, check=True)


class FakeRegistry:
    """Registry stub: every role exists, and only ``builder`` mutates."""

    def has(self, role):
        return True

    def is_mutating(self, role):
        return role in ("builder", "debugger")


class FakeGateway:
    """Gateway stub with a scripted author, a scripted warm repair, and forbidden critic calls."""

    def __init__(self, cwd, scratch, config=None, contract_source=None, repair_source=None,
                 contract_filename="behavior_contract.py"):
        self.cwd = cwd
        self.scratch = scratch
        self.config = dict(DEFAULT_CONFIG, scratch_root=scratch)
        self.config.update(config or {})
        self.agent_registry = FakeRegistry()
        self.work_graph = None
        self.contract_source = contract_source
        self.repair_source = repair_source
        # The author may write either accepted name; tests pick which one it uses.
        self.contract_filename = contract_filename
        self.author_contracts = []
        self.verifier_calls = 0
        self.builder_calls = 0
        self.warm_prompts = []
        self.events = []

    def llm_builder(self, *args, **kwargs):
        raise AssertionError("the completion critic must not be built when a contract closes the turn")

    def run_ephemeral_specialist(self, contract, **kwargs):
        role = contract.get("role")
        if role == "acceptance_author":
            self.author_contracts.append((contract, kwargs))
            if self.contract_source is not None:
                # The real role writes under /tmp, which maps to the scratch root.
                target = os.path.join(self.config["scratch_root"], self.contract_filename)
                with open(target, "w", encoding="utf-8") as handle:
                    handle.write(self.contract_source)
            return self._envelope("author done")
        if role == "verifier":
            self.verifier_calls += 1
            verdict = {"status": "passed", "summary": "ok", "recommended_next": "", "evidence": [], "uncertainties": []}
            return {"verdict": verdict, "mutated_paths": [], "prose_reply": "ok", "quarantined_text": ""}
        if role == "builder":
            self.builder_calls += 1
            run_out = self._envelope("built")
            run_out["_warm_handle"] = {"warm": True}
            run_out["mutated_paths"] = ["app.py"]
            return run_out
        raise AssertionError("unexpected role %r" % role)

    def continue_warm_specialist(self, warm_handle, prompt, **kwargs):
        self.warm_prompts.append(prompt)
        if self.repair_source is not None:
            with open(os.path.join(self.cwd, "app.py"), "w", encoding="utf-8") as handle:
                handle.write(self.repair_source)
        return self._envelope("repaired", mutated=["app.py"])

    def _emit(self, payload):
        self.events.append(payload)

    @staticmethod
    def _envelope(summary, mutated=None):
        return {
            "verdict": {"status": "completed", "summary": summary},
            "mutated_paths": list(mutated or []),
            "prose_reply": summary,
            "quarantined_text": "",
        }

    def events_of(self, event_type):
        return [e for e in self.events if e.get("type") == event_type]


def build_contract_dict():
    """Return a validated builder contract for the fake task."""
    return validate_task_contract(
        {"task_id": "T1", "role": "builder", "objective": TASK, "allowed_paths": ["**"]}
    )


class ClassificationTests(unittest.TestCase):
    """Each contract outcome on unchanged code maps to exactly one status."""

    def author(self, contract_source, task_text=TASK):
        with tempfile.TemporaryDirectory() as tmp, tempfile.TemporaryDirectory() as scratch:
            init_repo(tmp)
            gateway = FakeGateway(tmp, scratch, contract_source=contract_source)
            result = author_behavior_contract(gateway, "T1", task_text, plan_stages(None, []))
            events = gateway.events_of("hotfix_behavior_contract")
            self.assertEqual(len(events), 1)
            self.assertEqual(events[0]["status"], result["status"])
            return result, gateway

    def test_valid_when_it_fails_on_unchanged_code(self):
        result, gateway = self.author(make_contract_source(VAL_CHECK, OTHER_CHECK))
        self.assertEqual(result["status"], "valid")
        self.assertTrue(result["valid"])
        self.assertEqual(result["baseline_failed"], 1)
        self.assertEqual(result["baseline_passed"], 1)
        # The author ran as the scratch-only acceptance_author with the verbatim task in its objective.
        contract, kwargs = gateway.author_contracts[0]
        self.assertEqual(contract["role"], "acceptance_author")
        self.assertIn(TASK, contract["objective"])
        self.assertIn("CONTRACT_RESULT passed=<n> failed=<m>", contract["objective"])
        self.assertEqual(kwargs["stage"], "behavior_contract")
        self.assertEqual(kwargs["max_iterations_override"], 4)

    def test_not_discriminating_when_it_passes_on_unchanged_code(self):
        result, _ = self.author(make_contract_source(OTHER_CHECK))
        self.assertEqual(result["status"], "not_discriminating")
        self.assertFalse(result["valid"])

    def test_env_blocked_when_a_third_party_module_is_missing(self):
        source = "import some_missing_dependency_xyz\nprint('CONTRACT_RESULT passed=1 failed=0')\n"
        result, _ = self.author(source)
        self.assertEqual(result["status"], "env_blocked")
        self.assertFalse(result["valid"])

    def test_missing_target_module_named_by_the_task_is_discriminating(self):
        source = "import brand_new_module\nprint('CONTRACT_RESULT passed=1 failed=0')\n"
        result, _ = self.author(source, task_text="Create brand_new_module with a function go().")
        self.assertEqual(result["status"], "valid")
        self.assertGreaterEqual(result["baseline_failed"], 1)

    def test_missing_target_function_is_discriminating(self):
        source = "from app import not_written_yet\nprint('CONTRACT_RESULT passed=1 failed=0')\n"
        result, _ = self.author(source)
        self.assertEqual(result["status"], "valid")

    def test_invalid_probe_on_compile_failure_or_contract_bug(self):
        broken, _ = self.author("def check(:\n    pass\n")
        self.assertEqual(broken["status"], "invalid_probe")
        crashed, _ = self.author("print(undefined_name_in_contract)\n")
        self.assertEqual(crashed["status"], "invalid_probe")
        no_checks, _ = self.author("print('CONTRACT_RESULT passed=0 failed=0')\n")
        self.assertEqual(no_checks["status"], "invalid_probe")

    def test_probe_file_not_written(self):
        result, _ = self.author(None)
        self.assertEqual(result["status"], "probe_file_not_written")
        self.assertFalse(result["valid"])

    def test_stale_contract_file_is_deleted_before_authoring(self):
        with tempfile.TemporaryDirectory() as tmp, tempfile.TemporaryDirectory() as scratch:
            init_repo(tmp)
            stale = os.path.join(scratch, "behavior_contract.py")
            with open(stale, "w", encoding="utf-8") as handle:
                handle.write(make_contract_source(VAL_CHECK))
            gateway = FakeGateway(tmp, scratch, contract_source=None)
            result = author_behavior_contract(gateway, "T1", TASK, plan_stages(None, []))
            self.assertEqual(result["status"], "probe_file_not_written")

    def test_author_objective_is_verbatim(self):
        self.assertIn("quote in a comment the sentence or example from the task", AUTHOR_OBJECTIVE_TEMPLATE)
        self.assertIn("Do not open, copy, or imitate existing test files.", AUTHOR_OBJECTIVE_TEMPLATE)
        self.assertIn("exit 1 if any check failed, else 0", AUTHOR_OBJECTIVE_TEMPLATE)


class CloseTests(unittest.TestCase):
    """The close step replaces the critic and buys at most one guarded warm repair."""

    def run_rounds(self, repair_source, contract_source, app_source=None, config=None):
        """Author a contract on the unchanged repo, then close on the repo state ``app_source``."""
        tmp_ctx = tempfile.TemporaryDirectory()
        scratch_ctx = tempfile.TemporaryDirectory()
        self.addCleanup(tmp_ctx.cleanup)
        self.addCleanup(scratch_ctx.cleanup)
        tmp = tmp_ctx.name
        init_repo(tmp)
        gateway = FakeGateway(
            tmp, scratch_ctx.name, config=config, contract_source=contract_source, repair_source=repair_source
        )
        plan = plan_stages(None, [])
        contract = author_behavior_contract(gateway, "T1", TASK, plan)
        self.assertTrue(contract["valid"], contract["status"])
        # The builder's edit lands after the contract was authored and validated.
        if app_source is not None:
            with open(os.path.join(tmp, "app.py"), "w", encoding="utf-8") as handle:
                handle.write(app_source)
        result = run_verify_repair_rounds(
            gateway,
            build_contract_dict(),
            mutated_paths=["app.py"],
            plan=plan,
            user_task=TASK,
            warm_handle={"warm": True},
            base_tree=None,
            behavior_contract=contract,
        )
        return result, gateway, tmp

    def test_passing_contract_closes_without_the_critic(self):
        result, gateway, _ = self.run_rounds(
            repair_source=None,
            contract_source=make_contract_source(VAL_CHECK, OTHER_CHECK),
            app_source="def val():\n    return 2\n\n\ndef other():\n    return 5\n",
        )
        self.assertTrue(result["passed"])
        self.assertEqual(result["tier"], "contract_verified")
        self.assertEqual(gateway.verifier_calls, 0)
        self.assertEqual(gateway.warm_prompts, [])
        closes = gateway.events_of("hotfix_behavior_contract_close")
        self.assertEqual([e["tier"] for e in closes], ["contract_verified"])

    def test_failing_contract_buys_one_warm_repair(self):
        result, gateway, _ = self.run_rounds(
            repair_source="def val():\n    return 2\n\n\ndef other():\n    return 5\n",
            contract_source=make_contract_source(VAL_CHECK, OTHER_CHECK),
        )
        self.assertTrue(result["passed"])
        self.assertEqual(result["tier"], "contract_verified_after_repair")
        self.assertEqual(len(gateway.warm_prompts), 1)
        self.assertIn("val() returned 1", gateway.warm_prompts[0])
        self.assertIn("without editing the contract file", gateway.warm_prompts[0])
        self.assertEqual(gateway.verifier_calls, 0)

    def test_repair_that_adds_failures_is_rolled_back(self):
        original = "def val():\n    return 1\n\n\ndef other():\n    return 5\n"
        result, gateway, tmp = self.run_rounds(
            # A different length than the original (return 5), so git's size-and-second stat check
            # cannot mistake the edit for "unchanged" when the whole test runs inside one second.
            repair_source="def val():\n    return 1\n\n\ndef other():\n    return 100\n",
            contract_source=make_contract_source(VAL_CHECK, OTHER_CHECK),
        )
        self.assertFalse(result["passed"])
        self.assertEqual(result["tier"], "contract_repair_rolled_back")
        with open(os.path.join(tmp, "app.py"), encoding="utf-8") as handle:
            self.assertEqual(handle.read(), original)

    def test_repair_that_does_not_help_ends_contract_failed(self):
        result, gateway, _ = self.run_rounds(
            repair_source="def val():\n    return 3\n\n\ndef other():\n    return 5\n",
            contract_source=make_contract_source(VAL_CHECK, OTHER_CHECK),
        )
        self.assertFalse(result["passed"])
        self.assertEqual(result["tier"], "contract_failed")
        self.assertEqual(len(gateway.warm_prompts), 1)

    def test_no_warm_handle_means_no_repair(self):
        with tempfile.TemporaryDirectory() as tmp, tempfile.TemporaryDirectory() as scratch:
            init_repo(tmp)
            gateway = FakeGateway(tmp, scratch, contract_source=make_contract_source(VAL_CHECK))
            plan = plan_stages(None, [])
            contract = author_behavior_contract(gateway, "T1", TASK, plan)
            result = run_verify_repair_rounds(
                gateway,
                build_contract_dict(),
                mutated_paths=["app.py"],
                plan=plan,
                user_task=TASK,
                warm_handle=None,
                behavior_contract=contract,
            )
            self.assertEqual(result["tier"], "contract_failed")
            self.assertEqual(gateway.warm_prompts, [])

    def test_workflow_authors_before_the_build_and_closes_on_the_contract(self):
        with tempfile.TemporaryDirectory() as tmp, tempfile.TemporaryDirectory() as scratch:
            init_repo(tmp)
            gateway = FakeGateway(
                tmp,
                scratch,
                contract_source=make_contract_source(VAL_CHECK, OTHER_CHECK),
                repair_source="def val():\n    return 2\n\n\ndef other():\n    return 5\n",
            )
            order = []
            original = gateway.run_ephemeral_specialist

            def tracking(contract, **kwargs):
                order.append(contract.get("role"))
                return original(contract, **kwargs)

            gateway.run_ephemeral_specialist = tracking
            runs = run_verified_build_workflow(gateway, {"task_id": "T1", "role": "builder", "objective": TASK}, user_task=TASK)
            self.assertEqual(order, ["acceptance_author", "builder"])
            self.assertEqual(len(gateway.warm_prompts), 1)
            statuses = [e["status"] for e in gateway.events_of("hotfix_behavior_contract")]
            self.assertEqual(statuses, ["valid"])
            self.assertGreaterEqual(len(runs), 3)


class EligibilityAndKillSwitchTests(unittest.TestCase):
    """Lane gating, the lane resolver, and the single switch that restores V7A."""

    def test_lane_b_is_not_eligible_but_lane_a_is(self):
        with tempfile.TemporaryDirectory() as tmp, tempfile.TemporaryDirectory() as scratch:
            init_repo(tmp)
            gateway = FakeGateway(tmp, scratch)
            self.assertTrue(contract_eligible(gateway, "A"))
            self.assertFalse(contract_eligible(gateway, "B"))
            self.assertFalse(contract_eligible(gateway, "T"))

    def test_registry_without_the_author_role_is_not_eligible(self):
        with tempfile.TemporaryDirectory() as tmp, tempfile.TemporaryDirectory() as scratch:
            init_repo(tmp)
            gateway = FakeGateway(tmp, scratch)
            gateway.agent_registry = None
            self.assertFalse(contract_eligible(gateway, "A"))

    def test_resolve_close_lane_keeps_a_given_lane_and_resolves_an_empty_one(self):
        with tempfile.TemporaryDirectory() as tmp, tempfile.TemporaryDirectory() as scratch:
            init_repo(tmp)
            gateway = FakeGateway(tmp, scratch)
            self.assertEqual(resolve_close_lane(gateway, "B"), "B")
            self.assertEqual(resolve_close_lane(gateway, "A"), "A")
            self.assertEqual(resolve_close_lane(gateway, ""), "A")

    def test_kill_switch_restores_the_v7a_path(self):
        with tempfile.TemporaryDirectory() as tmp, tempfile.TemporaryDirectory() as scratch:
            init_repo(tmp)
            config = {"enable_behavior_contract": False, "use_completion_critic": False}
            gateway = FakeGateway(tmp, scratch, config=config, contract_source=make_contract_source(VAL_CHECK))
            plan = plan_stages(None, [])

            # The pre-build hook never authors, so V7A pays nothing for the feature.
            self.assertIsNone(prepare_behavior_contract(gateway, "T1", TASK, plan, lane="A"))
            self.assertEqual(gateway.author_contracts, [])

            # Even a valid contract handed in directly is ignored: the verifier runs as in V7A.
            enabled_gateway = FakeGateway(tmp, scratch, config={"use_completion_critic": False},
                                          contract_source=make_contract_source(VAL_CHECK))
            contract = author_behavior_contract(enabled_gateway, "T1", TASK, plan)
            self.assertTrue(contract["valid"])
            result = run_verify_repair_rounds(
                gateway,
                build_contract_dict(),
                mutated_paths=["app.py"],
                plan=plan,
                user_task=TASK,
                warm_handle=None,
                verifier_role="verifier",
                has_role=lambda role: True,
                behavior_contract=contract,
            )
            self.assertEqual(gateway.verifier_calls, 1)
            self.assertEqual(result["tier"], "tier2")


class ContractFileNameTests(unittest.TestCase):
    """The author may write behavior_contract.py or acceptance_probe.py, and nothing else counts."""

    def author(self, filename, source=None):
        """Run the author with ``filename`` as the file it writes; return (result, gateway, scratch listing)."""
        source = make_contract_source(VAL_CHECK) if source is None else source
        with tempfile.TemporaryDirectory() as tmp, tempfile.TemporaryDirectory() as scratch:
            init_repo(tmp)
            gateway = FakeGateway(tmp, scratch, contract_source=source, contract_filename=filename)
            result = author_behavior_contract(gateway, "T1", TASK, plan_stages(None, []))
            return result, gateway, sorted(os.listdir(scratch))

    def test_behavior_contract_name_is_found(self):
        result, gateway, listing = self.author("behavior_contract.py")
        self.assertEqual(result["status"], "valid")
        self.assertEqual(result["source_file"], "behavior_contract.py")
        self.assertEqual(gateway.events_of("hotfix_behavior_contract")[0]["source_file"], "behavior_contract.py")
        self.assertEqual(listing, ["behavior_contract.py"])

    def test_acceptance_probe_name_is_found_and_adopted(self):
        # The built-in role prompt still says /tmp/acceptance_probe.py.
        result, gateway, listing = self.author("acceptance_probe.py")
        self.assertEqual(result["status"], "valid")
        self.assertTrue(result["valid"])
        self.assertEqual(result["source_file"], "acceptance_probe.py")
        self.assertEqual(gateway.events_of("hotfix_behavior_contract")[0]["source_file"], "acceptance_probe.py")
        # Adopted means renamed into the contract path, so the V7A probe name is free again.
        self.assertEqual(listing, ["behavior_contract.py"])
        self.assertTrue(result["path"].endswith("behavior_contract.py"))
        self.assertEqual(gateway.events_of("hotfix_behavior_contract_fallback"), [])

    def test_neither_name_is_probe_file_not_written(self):
        # A file under any other name does not count.
        result, gateway, _ = self.author("some_other_check.py")
        self.assertEqual(result["status"], "probe_file_not_written")
        self.assertEqual(result["source_file"], "")
        self.assertEqual(gateway.events_of("hotfix_behavior_contract")[0]["source_file"], "")

    def test_behavior_contract_wins_when_both_exist(self):
        with tempfile.TemporaryDirectory() as tmp, tempfile.TemporaryDirectory() as scratch:
            init_repo(tmp)
            gateway = FakeGateway(tmp, scratch, contract_source=make_contract_source(VAL_CHECK))
            original = gateway.run_ephemeral_specialist

            def both(contract, **kwargs):
                out = original(contract, **kwargs)
                # The author also leaves a passing probe behind; it must be ignored.
                with open(os.path.join(scratch, "acceptance_probe.py"), "w", encoding="utf-8") as handle:
                    handle.write("print('ignored')\n")
                return out

            gateway.run_ephemeral_specialist = both
            result = author_behavior_contract(gateway, "T1", TASK, plan_stages(None, []))
            self.assertEqual(result["source_file"], "behavior_contract.py")
            self.assertEqual(result["status"], "valid")

    def test_stale_acceptance_probe_is_not_adopted(self):
        with tempfile.TemporaryDirectory() as tmp, tempfile.TemporaryDirectory() as scratch:
            init_repo(tmp)
            with open(os.path.join(scratch, "acceptance_probe.py"), "w", encoding="utf-8") as handle:
                handle.write(make_contract_source(VAL_CHECK))
            gateway = FakeGateway(tmp, scratch, contract_source=None)
            result = author_behavior_contract(gateway, "T1", TASK, plan_stages(None, []))
            self.assertEqual(result["status"], "probe_file_not_written")
            self.assertEqual(os.listdir(scratch), [])


class FallbackTelemetryTests(unittest.TestCase):
    """Every path that abandons the contract emits exactly one fallback event, with a reason."""

    def reasons(self, gateway):
        """Return the fallback reasons emitted so far, and assert no close event came with them."""
        self.assertEqual(gateway.events_of("hotfix_behavior_contract_close"), [])
        return [e["reason"] for e in gateway.events_of("hotfix_behavior_contract_fallback")]

    def author(self, contract_source, config=None, task_text=TASK):
        with tempfile.TemporaryDirectory() as tmp, tempfile.TemporaryDirectory() as scratch:
            init_repo(tmp)
            gateway = FakeGateway(tmp, scratch, config=config, contract_source=contract_source)
            author_behavior_contract(gateway, "T1", task_text, plan_stages(None, []))
            return gateway

    def test_author_failed_when_no_file_is_written(self):
        self.assertEqual(self.reasons(self.author(None)), ["author_failed"])

    def test_budget_when_the_author_ran_out_of_wall_time(self):
        gateway = self.author(None, config={"behavior_contract_max_wall_s": 0})
        self.assertEqual(self.reasons(gateway), ["budget"])

    def test_invalid_contract(self):
        gateway = self.author("def check(:\n    pass\n")
        self.assertEqual(self.reasons(gateway), ["invalid_contract"])
        self.assertEqual(gateway.events_of("hotfix_behavior_contract_fallback")[0]["status"], "invalid_probe")

    def test_validator_rejected_when_contract_passes_on_unchanged_code(self):
        gateway = self.author(make_contract_source(OTHER_CHECK))
        self.assertEqual(self.reasons(gateway), ["validator_rejected"])

    def test_env_blocked(self):
        source = "import some_missing_dependency_xyz\nprint('CONTRACT_RESULT passed=1 failed=0')\n"
        self.assertEqual(self.reasons(self.author(source)), ["env_blocked"])

    def test_valid_contract_emits_no_fallback(self):
        gateway = self.author(make_contract_source(VAL_CHECK))
        self.assertEqual(gateway.events_of("hotfix_behavior_contract_fallback"), [])

    def test_lane_not_eligible_emits_one_event_per_turn_with_the_lane(self):
        with tempfile.TemporaryDirectory() as tmp, tempfile.TemporaryDirectory() as scratch:
            init_repo(tmp)
            gateway = FakeGateway(tmp, scratch, contract_source=make_contract_source(VAL_CHECK))
            self.assertIsNone(prepare_behavior_contract(gateway, "T1", TASK, plan_stages(None, []), lane="B"))
            self.assertEqual(gateway.author_contracts, [])
            self.assertEqual(self.reasons(gateway), ["lane_not_eligible"])
            self.assertEqual(gateway.events_of("hotfix_behavior_contract_fallback")[0]["lane"], "B")

    def test_kill_switch_emits_one_event_and_never_authors(self):
        with tempfile.TemporaryDirectory() as tmp, tempfile.TemporaryDirectory() as scratch:
            init_repo(tmp)
            gateway = FakeGateway(tmp, scratch, config={"enable_behavior_contract": False})
            self.assertIsNone(prepare_behavior_contract(gateway, "T1", TASK, plan_stages(None, []), lane="A"))
            self.assertEqual(self.reasons(gateway), ["kill_switch"])

    def test_no_author_role_is_reported(self):
        with tempfile.TemporaryDirectory() as tmp, tempfile.TemporaryDirectory() as scratch:
            init_repo(tmp)
            gateway = FakeGateway(tmp, scratch)
            gateway.agent_registry = None
            self.assertIsNone(prepare_behavior_contract(gateway, "T1", TASK, plan_stages(None, []), lane="A"))
            self.assertEqual(self.reasons(gateway), ["no_author_role"])

    def test_valid_contract_unused_because_tier1_never_passed(self):
        with tempfile.TemporaryDirectory() as tmp, tempfile.TemporaryDirectory() as scratch:
            init_repo(tmp)
            gateway = FakeGateway(tmp, scratch, config={"use_completion_critic": False},
                                  contract_source=make_contract_source(VAL_CHECK))
            plan = plan_stages(None, [])
            contract = author_behavior_contract(gateway, "T1", TASK, plan)
            self.assertTrue(contract["valid"])
            # A syntax error in the mutated file fails Tier-1 in every round, so the contract never runs.
            with open(os.path.join(tmp, "app.py"), "w", encoding="utf-8") as handle:
                handle.write("def val(:\n")
            result = run_verify_repair_rounds(
                gateway,
                build_contract_dict(),
                mutated_paths=["app.py"],
                plan=plan,
                user_task=TASK,
                warm_handle=None,
                has_role=lambda role: False,
                behavior_contract=contract,
            )
            self.assertNotIn(result["tier"], ("contract_verified", "contract_failed"))
            self.assertEqual(self.reasons(gateway), ["tier1_not_passed"])

    def test_valid_contract_ignored_by_kill_switch_is_reported_once(self):
        with tempfile.TemporaryDirectory() as tmp, tempfile.TemporaryDirectory() as scratch:
            init_repo(tmp)
            plan = plan_stages(None, [])
            author_gateway = FakeGateway(tmp, scratch, contract_source=make_contract_source(VAL_CHECK))
            contract = author_behavior_contract(author_gateway, "T1", TASK, plan)
            gateway = FakeGateway(tmp, scratch, config={"enable_behavior_contract": False, "use_completion_critic": False})
            run_verify_repair_rounds(
                gateway,
                build_contract_dict(),
                mutated_paths=["app.py"],
                plan=plan,
                user_task=TASK,
                warm_handle=None,
                verifier_role="verifier",
                has_role=lambda role: True,
                behavior_contract=contract,
            )
            self.assertEqual(self.reasons(gateway), ["kill_switch"])

    def test_successful_close_emits_close_and_no_fallback(self):
        with tempfile.TemporaryDirectory() as tmp, tempfile.TemporaryDirectory() as scratch:
            init_repo(tmp)
            gateway = FakeGateway(tmp, scratch, contract_source=make_contract_source(VAL_CHECK, OTHER_CHECK))
            plan = plan_stages(None, [])
            contract = author_behavior_contract(gateway, "T1", TASK, plan)
            with open(os.path.join(tmp, "app.py"), "w", encoding="utf-8") as handle:
                handle.write("def val():\n    return 2\n\n\ndef other():\n    return 5\n")
            run_verify_repair_rounds(
                gateway, build_contract_dict(), mutated_paths=["app.py"], plan=plan, user_task=TASK,
                warm_handle={"warm": True}, behavior_contract=contract,
            )
            self.assertEqual(len(gateway.events_of("hotfix_behavior_contract_close")), 1)
            self.assertEqual(gateway.events_of("hotfix_behavior_contract_fallback"), [])


def _tool_call(call_id, name, arguments):
    """Return a scripted assistant turn that calls one tool."""
    return {
        "role": "assistant",
        "content": "",
        "tool_calls": [{
            "id": call_id,
            "type": "function",
            "function": {"name": name, "arguments": json.dumps(arguments)},
        }],
        "finish_reason": "tool_calls",
    }


def _final(summary):
    """Return a scripted assistant turn that ends a specialist run."""
    return {
        "role": "assistant",
        "content": json.dumps({"status": "completed", "summary": summary, "artifacts_written": [], "uncertainties": []}),
        "tool_calls": [],
        "finish_reason": "stop",
    }


class HeadlessStreamTests(unittest.TestCase):
    """The events reach the JSON lines the eval harness parses.

    ``hotfix-harness --mode json`` builds the session with ``emit_event=_json_emit`` (see
    ``__main__.py``), where ``_json_emit`` writes ``json.dumps(event, sort_keys=True)`` plus a
    newline to stdout. ``AdmissionGateway._emit`` forwards every ``hotfix_*`` payload to that
    callable (and a ``tfc_*`` legacy alias). These tests use the same emitter shape on a StringIO.
    """

    def run_turn(self, author_turns, repo_files=None):
        """Drive one scripted eval-profile turn and return the parsed JSON lines it printed."""
        stream = io.StringIO()

        def json_emit(event):
            # Same body as ``_json_emit`` in __main__.py, writing to a buffer.
            stream.write(json.dumps(event, sort_keys=True) + "\n")

        with tempfile.TemporaryDirectory() as ws, tempfile.TemporaryDirectory() as scratch:
            init_multi_file_repo(ws, repo_files or {"app.py": "def val():\n    return 1\n"})
            llm = _RoleQueueLLM({
                "acceptance_author": author_turns,
                "builder": [
                    _tool_call("b1", "edit", {"path": "app.py", "oldText": "return 1", "newText": "return 1 + 1"}),
                    _final("Changed val() to return 2."),
                ],
                "verifier": [{
                    "role": "assistant",
                    "content": json.dumps({
                        "passed": True, "status": "passed", "missing_callers": [], "spec_deviations": [],
                        "scratch_files": [], "reason": "ok", "next_action": "",
                    }),
                    "tool_calls": [],
                    "finish_reason": "stop",
                }],
            })
            cfg = load_config(cwd=ws, overrides={
                "bare": True,
                "profile": "eval",
                "eval_enforcement": True,
                "scratch_root": scratch,
                "require_green_closure": False,
            })
            session = StrategistSession(cwd=ws, llm_builder=llm.for_role, config=cfg, emit_event=json_emit)
            result = session.run_turn(TASK)
        lines = [json.loads(line) for line in stream.getvalue().splitlines()]
        return result, lines

    @staticmethod
    def types(lines):
        return [event["type"] for event in lines]

    def test_contract_close_reaches_the_json_stream(self):
        # The author follows the built-in role prompt (/tmp/acceptance_probe.py), the case that used to be dropped.
        probe = make_contract_source(VAL_CHECK)
        author = [
            _tool_call("a1", "write", {"path": "/tmp/acceptance_probe.py", "content": probe}),
            _final("Wrote the probe."),
        ]
        result, lines = self.run_turn(author)
        types = self.types(lines)
        self.assertIn("hotfix_behavior_contract", types)
        self.assertIn("hotfix_behavior_contract_close", types)
        self.assertNotIn("hotfix_behavior_contract_fallback", types)
        status = next(e for e in lines if e["type"] == "hotfix_behavior_contract")
        self.assertEqual(status["status"], "valid")
        self.assertEqual(status["source_file"], "acceptance_probe.py")
        close = next(e for e in lines if e["type"] == "hotfix_behavior_contract_close")
        self.assertTrue(close["passed"])
        # The legacy alias rides along, as for every hotfix_ event.
        self.assertIn("tfc_behavior_contract_close", types)
        self.assertEqual(result["verifier_tier"], "contract_verified")

    def test_author_that_writes_nothing_reaches_the_stream_as_a_fallback(self):
        result, lines = self.run_turn([_final("Nothing to write.")])
        types = self.types(lines)
        self.assertIn("hotfix_behavior_contract", types)
        self.assertIn("hotfix_behavior_contract_fallback", types)
        self.assertNotIn("hotfix_behavior_contract_close", types)
        status = next(e for e in lines if e["type"] == "hotfix_behavior_contract")
        self.assertEqual(status["status"], "probe_file_not_written")
        fallback = next(e for e in lines if e["type"] == "hotfix_behavior_contract_fallback")
        self.assertEqual(fallback["reason"], "author_failed")
        # Exactly one fallback decision per turn (the stream also carries one tfc_ alias).
        self.assertEqual(types.count("hotfix_behavior_contract_fallback"), 1)


if __name__ == "__main__":
    unittest.main()
