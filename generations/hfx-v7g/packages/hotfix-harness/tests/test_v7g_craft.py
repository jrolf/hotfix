"""Unit tests for V7g Craft Finish: symbol sweep, review parsing, finish guard, and kill switch.

Also covers the signature event set the SAGE eval harness reads from the headless JSONL stream
(``hotfix_craft_sweep``, ``hotfix_craft_review``, ``hotfix_craft_close`` on a healthy Lane B
build, ``hotfix_craft_fallback`` with a reason when an eligible turn does not close through
Craft) and the advisory wording of the Scout non-goal.

Everything here is hermetic: temp git repositories, a scripted fake gateway, and a scripted
fake model. No network, no real LLM, no model server.
"""

import json
import os
import subprocess
import tempfile
import time
import unittest
from unittest import mock

from hotfix_harness.config import DEFAULT_CONFIG, load_config
from hotfix_harness.conversation.engine import SessionEngine
from hotfix_harness.graph.undo import snapshot_tree
from hotfix_harness.roles.contracts import validate_task_contract
from hotfix_harness.roles.craft import (
    apply_advisory_lease,
    changed_line_ranges,
    changed_symbols_from_diff,
    craft_active,
    craft_finish,
    find_reference_sites,
    parse_craft_findings,
    resolve_close_lane,
)
from hotfix_harness.roles.stage_clock import plan_stages
from hotfix_harness.roles.strategist import (
    StrategistSession,
    _derive_builder_lease_from_scout_map,
    run_verify_repair_rounds,
)
from tests.test_v5c_slice4_routing_and_leases import _ScriptedRoleLLM, _init_repo_with_files


def _git(path, *args):
    """Run one git command in ``path`` and fail the test on a non-zero exit."""
    subprocess.run(["git"] + list(args), cwd=path, check=True, capture_output=True)


def _init_repo(path, files):
    """Create a git repo in ``path`` with ``files`` (a ``{relative_path: text}`` dict) committed."""
    _git(path, "init", "-q")
    _git(path, "config", "user.email", "test@example.com")
    _git(path, "config", "user.name", "Tester")
    for rel_path, text in files.items():
        full = os.path.join(path, rel_path)
        os.makedirs(os.path.dirname(full), exist_ok=True)
        with open(full, "w", encoding="utf-8") as handle:
            handle.write(text)
    _git(path, "add", "-A")
    _git(path, "commit", "-qm", "init")


def _write(path, rel_path, text):
    """Overwrite ``rel_path`` under ``path`` with ``text``."""
    with open(os.path.join(path, rel_path), "w", encoding="utf-8") as handle:
        handle.write(text)


def _read(path, rel_path):
    """Return the text of ``rel_path`` under ``path``."""
    with open(os.path.join(path, rel_path), "r", encoding="utf-8") as handle:
        return handle.read()


PY_DIFF = """diff --git a/pkg/a.py b/pkg/a.py
--- a/pkg/a.py
+++ b/pkg/a.py
@@ -3,4 +3,5 @@ class Cart:
-def compute_total(items):
+async def compute_total(items, tax=0):
     return sum(items)
+MAX_ITEMS = 10
+def __repr__(self):
+def go():
+def setup():
+    x = 1
"""


class ExtractionTests(unittest.TestCase):
    """Symbol and hunk-range extraction from unified diffs."""

    def test_python_symbols_include_hunk_context_and_skip_noise(self):
        """Python defs, classes, and constants are found; dunders, short names, and the skip list are not."""
        names = changed_symbols_from_diff(PY_DIFF, 10)
        self.assertEqual(names, ["Cart", "compute_total", "MAX_ITEMS"])

    def test_javascript_and_go_symbols(self):
        """JS function and arrow-function declarations and Go funcs with receivers are recognized."""
        js_diff = (
            "@@ -1,2 +1,3 @@\n"
            "+function renderRow(a) {\n"
            "+const buildTable = async (rows) => {\n"
            "+let ok = (x) => x\n"
            "+// this function works fine\n"
        )
        self.assertEqual(changed_symbols_from_diff(js_diff, 10), ["renderRow", "buildTable"])
        go_diff = "@@ -1,2 +1,3 @@ func (s *Server) Handle(w int)\n+func (s *Server) ServeAll(w int) {\n"
        self.assertEqual(changed_symbols_from_diff(go_diff, 10), ["Handle", "ServeAll"])

    def test_symbol_cap_and_dedupe(self):
        """Duplicates collapse in first-seen order and the cap applies."""
        diff = "+def alpha_one():\n-def alpha_one():\n+def beta_two():\n+def gamma_three():\n"
        self.assertEqual(changed_symbols_from_diff(diff, 2), ["alpha_one", "beta_two"])

    def test_changed_line_ranges_use_new_file_coordinates(self):
        """Hunk headers give inclusive new-file ranges, a missing count means one line, deletions give none."""
        diff = (
            "diff --git a/a.py b/a.py\n"
            "--- a/a.py\n"
            "+++ b/a.py\n"
            "@@ -3,2 +3,4 @@ def f():\n"
            "@@ -20 +22 @@\n"
            "@@ -30,2 +33,0 @@\n"
            "diff --git a/gone.py b/gone.py\n"
            "--- a/gone.py\n"
            "+++ /dev/null\n"
            "@@ -1,2 +0,0 @@\n"
        )
        self.assertEqual(changed_line_ranges(diff), {"a.py": [(3, 6), (22, 22)]})


class ReferenceSweepTests(unittest.TestCase):
    """The reference sweep runs against a real temp git repository."""

    def test_only_non_test_call_sites_outside_the_changed_hunk_are_returned(self):
        """b.py is a site; the changed hunk in a.py and the test file are excluded."""
        with tempfile.TemporaryDirectory() as tmp:
            _init_repo(tmp, {
                "a.py": "def compute_total(items):\n    return sum(items)\n",
                "b.py": "from a import compute_total\n\nprint(compute_total([1]))\n",
                "tests/test_a.py": "from a import compute_total\n\ncompute_total([2])\n",
            })
            _write(tmp, "a.py", "def compute_total(items, tax=0):\n    return sum(items) + tax\n")
            diff = subprocess.run(
                ["git", "diff", "HEAD"], cwd=tmp, check=True, capture_output=True, text=True
            ).stdout
            ranges = changed_line_ranges(diff)
            self.assertIn("a.py", ranges)
            sites = find_reference_sites(tmp, ["compute_total"], ranges, 40, 10)
            self.assertEqual({site["path"] for site in sites}, {"b.py"})
            self.assertEqual(len(sites), 2)
            self.assertTrue(all(site["symbol"] == "compute_total" for site in sites))

    def test_walk_fallback_without_git_and_site_cap(self):
        """A directory with no .git still sweeps, and max_sites caps the answer."""
        with tempfile.TemporaryDirectory() as tmp:
            _write(tmp, "m.py", "x = helper_fn(1)\ny = helper_fn(2)\nz = helper_fn(3)\n")
            sites = find_reference_sites(tmp, ["helper_fn"], {}, 2, 10)
            self.assertEqual(len(sites), 2)
            self.assertEqual({site["path"] for site in sites}, {"m.py"})


class ReviewParsingTests(unittest.TestCase):
    """The reviewer reply is parsed tolerantly and capped."""

    def test_valid_json_is_capped_at_five(self):
        """Seven findings in a fenced reply become five normalized findings."""
        findings = [{"file": "a.py", "line": n, "change": "fix %d" % n} for n in range(1, 8)]
        reply = "Here you go:\n```json\n%s\n```" % json.dumps({"findings": findings})
        parsed = parse_craft_findings(reply, max_findings=5)
        self.assertEqual(len(parsed), 5)
        self.assertEqual(parsed[0], {"file": "a.py", "line": 1, "change": "fix 1"})

    def test_junk_gives_no_findings(self):
        """Prose, broken JSON, wrong shapes, and empty replies are all an empty list."""
        for junk in ("", "looks good to me", '{"findings": "none"}', '{"findings": [1, {"file": "a"}]}', "{oops"):
            self.assertEqual(parse_craft_findings(junk), [], junk)


class ConfigGateTests(unittest.TestCase):
    """Lane selection, the kill switch, and the advisory lease."""

    def test_craft_active_only_for_lane_b_by_default(self):
        """Lane A (and T) stay on V7A's critic; the kill switch turns Lane B off too."""
        self.assertTrue(craft_active(DEFAULT_CONFIG, "B"))
        self.assertFalse(craft_active(DEFAULT_CONFIG, "A"))
        self.assertFalse(craft_active(DEFAULT_CONFIG, "T"))
        self.assertFalse(craft_active(DEFAULT_CONFIG, ""))
        self.assertFalse(craft_active(dict(DEFAULT_CONFIG, enable_craft_finish=False), "B"))

    def test_resolve_close_lane_keeps_a_given_lane(self):
        """A known lane is returned unchanged without probing the workspace."""
        self.assertEqual(resolve_close_lane(object(), "B"), "B")

    def test_resolve_close_lane_reads_the_workspace_when_none_given(self):
        """A small repository resolves to Lane A."""
        with tempfile.TemporaryDirectory() as tmp:
            _init_repo(tmp, {"a.py": "x = 1\n"})
            gateway = _FakeGateway(tmp, dict(DEFAULT_CONFIG))
            self.assertEqual(resolve_close_lane(gateway, ""), "A")

    def test_apply_advisory_lease_widens_and_hints(self):
        """The lease becomes whole-workspace and Scout's paths move into an advisory block."""
        derived = {
            "allowed_paths": ["pkg/**", "lib/util.py"],
            "narrowed": True,
            "acceptance_checks": ["c"],
            "non_goals": ["n"],
            "verify_recipe": "r",
        }
        allowed, objective = apply_advisory_lease(derived, "Do the thing.")
        self.assertEqual(allowed, ["**"])
        self.assertTrue(objective.startswith("Do the thing."))
        self.assertIn("## Likely files (advisory, not a limit)", objective)
        self.assertIn("- pkg/**", objective)
        self.assertIn("- lib/util.py", objective)
        # The caller's other derived fields are left exactly as they were.
        self.assertEqual(derived["acceptance_checks"], ["c"])

    def test_apply_advisory_lease_leaves_an_unnarrowed_lease_alone(self):
        """With nothing narrowed there is nothing to hint."""
        allowed, objective = apply_advisory_lease({"allowed_paths": ["**"]}, "Do the thing.")
        self.assertEqual(allowed, ["**"])
        self.assertEqual(objective, "Do the thing.")


class _FakeReviewLLM:
    """Scripted reviewer model: answers any chat with one fixed JSON findings reply."""

    service = "openai"
    model = "stub/craft-reviewer"

    def __init__(self, findings, raw_reply=None):
        self.findings = findings
        self.raw_reply = raw_reply
        self.calls = 0
        self.system_prompts = []

    def chat(self, messages, tools=None, **kwargs):
        self.calls += 1
        self.system_prompts.append(str(messages[0].get("content") or ""))
        content = self.raw_reply if self.raw_reply is not None else json.dumps({"findings": self.findings})
        return {
            "role": "assistant",
            "content": content,
            "tool_calls": [],
            "finish_reason": "stop",
            "usage": {"prompt_tokens": 100, "completion_tokens": 20},
        }


class _FakeGateway:
    """Gateway stub: scripted warm continuations, a scripted reviewer, and an event log."""

    def __init__(self, cwd, config, findings=None, warm_edits=None, raw_reply=None):
        self.cwd = cwd
        self.config = config
        self.work_graph = None
        self.agent_registry = None
        self.events = []
        self.warm_prompts = []
        self.warm_edits = list(warm_edits or [])
        self.review_llm = _FakeReviewLLM(findings or [], raw_reply=raw_reply)
        self.verifier_invocations = 0

    def _emit(self, payload):
        self.events.append(payload)

    def llm_builder(self, role=None):
        return self.review_llm, {"model": "stub/craft-reviewer", "cost": {}}

    def run_ephemeral_specialist(self, contract, **kwargs):
        if str(contract.get("role") or "") == "verifier":
            self.verifier_invocations += 1
        verdict = {"status": "passed", "summary": "ok", "recommended_next": "", "uncertainties": [], "evidence": []}
        return {"verdict": verdict, "mutated_paths": [], "prose_reply": "ok", "quarantined_text": ""}

    def continue_warm_specialist(self, warm_handle, prompt, **kwargs):
        """Record the prompt, apply the next scripted edit (a callable taking cwd), and return a run dict."""
        self.warm_prompts.append(prompt)
        if self.warm_edits:
            edit = self.warm_edits.pop(0)
            if edit is not None:
                edit(self.cwd)
        return {"verdict": {"status": "completed", "summary": "done"}, "mutated_paths": [], "prose_reply": "done", "quarantined_text": ""}


def _craft_event_types(events):
    """Return the ``hotfix_craft_*`` event types in ``events``, in emission order."""
    return [event["type"] for event in events if str(event.get("type")).startswith("hotfix_craft_")]


def _build_contract():
    """Return a validated builder contract with a whole-workspace lease."""
    return validate_task_contract({
        "task_id": "T1",
        "role": "builder",
        "objective": "Add a tax argument to compute_total and update its callers.",
        "allowed_paths": ["**"],
    })


class CraftFinishTests(unittest.TestCase):
    """craft_finish end to end on a temp repository with scripted warm builder and reviewer."""

    def _setup_repo(self, tmp):
        """Commit a.py and b.py, snapshot it, then apply the 'builder' edit to a.py only."""
        _init_repo(tmp, {
            "a.py": "def compute_total(items):\n    return sum(items)\n",
            "b.py": "from a import compute_total\n\nprint(compute_total([1]))\n",
        })
        base_tree = snapshot_tree(tmp)
        _write(tmp, "a.py", "def compute_total(items, tax=0):\n    return sum(items) + tax\n")
        return base_tree

    def test_revise_that_breaks_tier1_restores_the_file(self):
        """A review revise that turns Tier-1 red is rolled back to the pre-revise snapshot."""
        with tempfile.TemporaryDirectory() as tmp:
            base_tree = self._setup_repo(tmp)

            def sweep_edit(cwd):
                _write(cwd, "b.py", "from a import compute_total\n\nprint(compute_total([1], tax=1))\n")

            def breaking_edit(cwd):
                _write(cwd, "a.py", "def compute_total(items, tax=0:\n")

            findings = [{"file": "a.py", "line": 1, "change": "Validate tax is not negative."}]
            gateway = _FakeGateway(tmp, dict(DEFAULT_CONFIG), findings=findings, warm_edits=[sweep_edit, breaking_edit])

            def tier1():
                """A stand-in Tier-1 that is green exactly when a.py still compiles."""
                try:
                    compile(_read(tmp, "a.py"), "a.py", "exec")
                except SyntaxError:
                    return {"eligible": True, "passed": False}
                return {"eligible": True, "passed": True}

            good_a = _read(tmp, "a.py")
            result = craft_finish(
                gateway, _build_contract(), object(), plan_stages(None, []), tier1,
                "Add a tax argument to compute_total.", base_tree,
            )
            self.assertEqual(result["tier"], "craft_revise_reverted")
            self.assertTrue(result["passed"])
            self.assertEqual(_read(tmp, "a.py"), good_a)
            self.assertIn("tax=1", _read(tmp, "b.py"))
            self.assertEqual(len(gateway.warm_prompts), 2)
            self.assertIn("b.py", gateway.warm_prompts[0])
            self.assertIn("Validate tax", gateway.warm_prompts[1])
            event_types = [event["type"] for event in gateway.events]
            self.assertIn("hotfix_craft_sweep", event_types)
            self.assertIn("hotfix_craft_review", event_types)

    def test_clean_review_keeps_the_patch(self):
        """No findings means one sweep continuation at most and the craft_clean tier."""
        with tempfile.TemporaryDirectory() as tmp:
            base_tree = self._setup_repo(tmp)
            gateway = _FakeGateway(tmp, dict(DEFAULT_CONFIG), findings=[], warm_edits=[None])
            result = craft_finish(
                gateway, _build_contract(), object(), plan_stages(None, []),
                lambda: {"eligible": True, "passed": True}, "task", base_tree,
            )
            self.assertEqual(result["tier"], "craft_clean")
            self.assertTrue(result["passed"])
            self.assertEqual(len(gateway.warm_prompts), 1)
            self.assertEqual(gateway.review_llm.calls, 1)

    def test_applied_findings_give_review_applied(self):
        """A revise that keeps Tier-1 green is kept and reported as craft_review_applied."""
        with tempfile.TemporaryDirectory() as tmp:
            base_tree = self._setup_repo(tmp)
            findings = [{"file": "a.py", "line": 2, "change": "Name the argument sales_tax."}]
            gateway = _FakeGateway(tmp, dict(DEFAULT_CONFIG), findings=findings, warm_edits=[None, None])
            result = craft_finish(
                gateway, _build_contract(), object(), plan_stages(None, []),
                lambda: {"eligible": True, "passed": True}, "task", base_tree,
            )
            self.assertEqual(result["tier"], "craft_review_applied")
            self.assertEqual(len(result["findings"]), 1)

    def test_without_a_warm_handle_only_the_review_runs(self):
        """No warm builder means findings cannot be applied, and nothing is edited."""
        with tempfile.TemporaryDirectory() as tmp:
            base_tree = self._setup_repo(tmp)
            findings = [{"file": "a.py", "line": 2, "change": "Rename."}]
            gateway = _FakeGateway(tmp, dict(DEFAULT_CONFIG), findings=findings)
            result = craft_finish(
                gateway, _build_contract(), None, plan_stages(None, []),
                lambda: {"eligible": True, "passed": True}, "task", base_tree,
            )
            self.assertEqual(result["tier"], "craft_review_unapplied")
            self.assertEqual(gateway.warm_prompts, [])
            events = {event["type"]: event for event in gateway.events}
            self.assertEqual(events["hotfix_craft_review"]["tier"], "craft_review_unapplied")
            self.assertEqual(events["hotfix_craft_review"]["finding_count"], 1)
            self.assertEqual(events["hotfix_craft_close"]["tier"], "craft_review_unapplied")

    def test_findings_without_review_budget_for_revise_are_unapplied_not_clean(self):
        """A review that finds problems when the warm step has no room left is craft_review_unapplied."""
        with tempfile.TemporaryDirectory() as tmp:
            base_tree = self._setup_repo(tmp)
            findings = [{"file": "a.py", "line": 2, "change": "Rename."}]
            gateway = _FakeGateway(tmp, dict(DEFAULT_CONFIG), findings=findings)
            # With a 100 s plan, the review floor is lowered to 0 s so the review runs, while the
            # warm-step floor (min_verifier_seconds) is raised above the budget so no revise can run.
            config = dict(DEFAULT_CONFIG, craft_min_review_seconds=0, min_verifier_seconds=1000)
            gateway.config = config
            plan = plan_stages(100.0, [{"name": "verify"}])
            result = craft_finish(
                gateway, _build_contract(), object(), plan, lambda: {"eligible": True, "passed": True}, "task", base_tree,
            )
            self.assertEqual(result["tier"], "craft_review_unapplied")
            self.assertEqual(gateway.warm_prompts, [])

    def test_clean_review_emits_close_and_review_ran(self):
        """Every craft_finish ends with hotfix_craft_close, and the review event says the model was called."""
        with tempfile.TemporaryDirectory() as tmp:
            base_tree = self._setup_repo(tmp)
            gateway = _FakeGateway(tmp, dict(DEFAULT_CONFIG), findings=[], warm_edits=[None])
            craft_finish(
                gateway, _build_contract(), object(), plan_stages(None, []),
                lambda: {"eligible": True, "passed": True}, "task", base_tree,
            )
            self.assertEqual(
                [event["type"] for event in gateway.events],
                ["hotfix_craft_sweep", "hotfix_craft_review", "hotfix_craft_close"],
            )
            sweep, review, close = gateway.events
            self.assertTrue(sweep["builder_continued"])
            self.assertTrue(review["review_ran"])
            self.assertEqual(close["tier"], "craft_clean")
            self.assertTrue(close["passed"])
            self.assertEqual(close["round"], 1)
            self.assertFalse(close["after_repair"])


class VerifyRoundsIntegrationTests(unittest.TestCase):
    """run_verify_repair_rounds chooses Craft Finish or V7A's critic path from the lane and the kill switch."""

    def _run(self, config, lane, raw_reply=None):
        """Run the rounds on a tiny repo with a scripted gateway and return ``(result, gateway)``."""
        with tempfile.TemporaryDirectory() as tmp:
            _init_repo(tmp, {"app.py": "def val():\n    return 1\n"})
            base_tree = snapshot_tree(tmp)
            _write(tmp, "app.py", "def val():\n    return 2\n")
            gateway = _FakeGateway(tmp, config, findings=[], raw_reply=raw_reply)
            result = run_verify_repair_rounds(
                gateway,
                _build_contract(),
                mutated_paths=["app.py"],
                plan=plan_stages(None, []),
                user_task="Return 2 from val().",
                warm_handle=object(),
                base_tree=base_tree,
                lane=lane,
            )
            return result, gateway

    def test_lane_b_uses_craft_finish_instead_of_the_verifier(self):
        """With the default config, a Lane B pass closes through craft and no verifier runs."""
        result, gateway = self._run(dict(DEFAULT_CONFIG, use_completion_critic=False), "B")
        self.assertTrue(result["tier"].startswith("craft_"), result["tier"])
        self.assertEqual(gateway.verifier_invocations, 0)

    def test_kill_switch_restores_the_v7a_critic_path(self):
        """With enable_craft_finish False, Lane B calls the completion critic exactly as V7A does."""
        verdict = json.dumps({"passed": True, "status": "passed", "reason": "ok", "next_action": ""})
        result, gateway = self._run(dict(DEFAULT_CONFIG, enable_craft_finish=False), "B", raw_reply=verdict)
        self.assertEqual(result["tier"], "tier2")
        self.assertTrue(result["passed"])
        self.assertTrue(any("Completion Critic" in text for text in gateway.review_llm.system_prompts))
        self.assertFalse(any("senior reviewer" in text for text in gateway.review_llm.system_prompts))
        self.assertEqual(_craft_event_types(gateway.events), [])

    def test_lane_a_is_untouched(self):
        """Lane A keeps V7A's verifier path even with Craft Finish enabled."""
        result, gateway = self._run(dict(DEFAULT_CONFIG, use_completion_critic=False), "A")
        self.assertEqual(gateway.verifier_invocations, 1)
        self.assertEqual(result["tier"], "tier2")
        self.assertEqual(_craft_event_types(gateway.events), [])


class CraftSignatureTests(unittest.TestCase):
    """The eval harness must be able to tell a Craft Finish turn from a fallback to the V7A close."""

    def _run_rounds(self, edited_text="def val():\n    return 2\n", config=None, lane="B", **kwargs):
        """Run ``run_verify_repair_rounds`` on a tiny repo and return ``(result, gateway)``.

        ``edited_text`` is the working-tree content of app.py (the committed version returns 1);
        ``kwargs`` override the call arguments (``plan``, ``verifier_role``, ``warm_handle``, ...).
        """
        with tempfile.TemporaryDirectory() as tmp:
            _init_repo(tmp, {"app.py": "def val():\n    return 1\n"})
            base_tree = snapshot_tree(tmp)
            _write(tmp, "app.py", edited_text)
            gateway = _FakeGateway(tmp, config or dict(DEFAULT_CONFIG, use_completion_critic=False), findings=[])
            call = {
                "mutated_paths": ["app.py"],
                "plan": plan_stages(None, []),
                "user_task": "Return 2 from val().",
                "warm_handle": object(),
                "base_tree": base_tree,
                "lane": lane,
            }
            call.update(kwargs)
            result = run_verify_repair_rounds(gateway, _build_contract(), **call)
            return result, gateway

    def _fallbacks(self, gateway):
        """Return the ``hotfix_craft_fallback`` events a gateway recorded."""
        return [event for event in gateway.events if event["type"] == "hotfix_craft_fallback"]

    def test_healthy_lane_b_turn_has_the_full_signature_and_no_fallback(self):
        """Sweep, review, close in that order, nothing else craft-related."""
        result, gateway = self._run_rounds()
        self.assertEqual(
            _craft_event_types(gateway.events),
            ["hotfix_craft_sweep", "hotfix_craft_review", "hotfix_craft_close"],
        )
        self.assertEqual(gateway.events[-1]["type"], "hotfix_craft_close")
        self.assertEqual(gateway.events[-1]["tier"], result["tier"])

    def test_fallback_no_budget(self):
        """A spent time budget ends the turn before the close and says why."""
        spent = plan_stages(1.0, [{"name": "verify"}], start_monotonic=time.monotonic() - 100)
        result, gateway = self._run_rounds(plan=spent)
        self.assertEqual(result["tier"], "tier1_time_guarded")
        fallbacks = self._fallbacks(gateway)
        self.assertEqual([event["reason"] for event in fallbacks], ["no_budget"])
        self.assertEqual(_craft_event_types(gateway.events), ["hotfix_craft_fallback"])

    def test_fallback_no_verifier_role(self):
        """No verifier role means no reviewer model, so Craft cannot run."""
        result, gateway = self._run_rounds(verifier_role="")
        self.assertEqual(result["tier"], "tier1")
        self.assertEqual([event["reason"] for event in self._fallbacks(gateway)], ["no_verifier_role"])
        self.assertEqual(_craft_event_types(gateway.events), ["hotfix_craft_fallback"])

    def test_fallback_craft_exception_closes_with_the_critic_and_stays_single(self):
        """If craft_finish raises, the V7A close decides the turn and exactly one fallback is emitted."""
        with mock.patch("hotfix_harness.roles.strategist.craft_finish", side_effect=RuntimeError("boom")):
            result, gateway = self._run_rounds()
        self.assertEqual(result["tier"], "tier2")
        fallbacks = self._fallbacks(gateway)
        self.assertEqual([event["reason"] for event in fallbacks], ["craft_exception"])
        self.assertEqual(fallbacks[0]["detail"], "RuntimeError")
        self.assertNotIn("hotfix_craft_close", _craft_event_types(gateway.events))
        self.assertEqual(gateway.verifier_invocations, 1)

    def test_fallback_tier1_never_passes(self):
        """A build whose Tier-1 stays red never reaches the close; the catch-all names that."""
        result, gateway = self._run_rounds(edited_text="def val(:\n", warm_handle=None, repair_role=None)
        self.assertFalse(result["passed"])
        self.assertEqual([event["reason"] for event in self._fallbacks(gateway)], ["tier1_not_passed"])
        self.assertEqual(_craft_event_types(gateway.events), ["hotfix_craft_fallback"])

    def test_round_two_close_after_repair_still_uses_craft_and_reports_the_round(self):
        """Tier-1 red in round 1, repaired warmly, then Craft closes round 2 and says so."""
        with tempfile.TemporaryDirectory() as tmp:
            _init_repo(tmp, {"app.py": "def val():\n    return 1\n"})
            base_tree = snapshot_tree(tmp)
            _write(tmp, "app.py", "def val(:\n")
            gateway = _FakeGateway(
                tmp,
                dict(DEFAULT_CONFIG, use_completion_critic=False),
                findings=[],
                warm_edits=[lambda cwd: _write(cwd, "app.py", "def val():\n    return 2\n")],
            )
            result = run_verify_repair_rounds(
                gateway,
                _build_contract(),
                mutated_paths=["app.py"],
                plan=plan_stages(None, []),
                user_task="Return 2 from val().",
                warm_handle=object(),
                base_tree=base_tree,
                lane="B",
            )
        self.assertEqual(result["rounds"], 2)
        self.assertTrue(result["tier"].startswith("craft_"), result["tier"])
        closes = [event for event in gateway.events if event["type"] == "hotfix_craft_close"]
        self.assertEqual(len(closes), 1)
        self.assertEqual(closes[0]["round"], 2)
        self.assertTrue(closes[0]["after_repair"])
        self.assertEqual(self._fallbacks(gateway), [])

    def test_not_eligible_turns_emit_nothing(self):
        """Lane A, Lane C, Lane T, and the kill switch all stay silent, even when the turn is time guarded."""
        spent = plan_stages(1.0, [{"name": "verify"}], start_monotonic=time.monotonic() - 100)
        for lane in ("A", "C", "T"):
            _result, gateway = self._run_rounds(lane=lane, plan=spent)
            self.assertEqual(_craft_event_types(gateway.events), [], lane)
        config = dict(DEFAULT_CONFIG, enable_craft_finish=False, use_completion_critic=False)
        _result, gateway = self._run_rounds(config=config, plan=spent)
        self.assertEqual(_craft_event_types(gateway.events), [])


def _scout_map_for(path):
    """Return a minimal grounded Scout map with one target span on ``path``."""
    return {
        "spans": [{"path": path, "lines": "1-2", "tag": "target", "reason": "edit"}],
        "pointers": ["%s:1-2" % path],
        "test_command": "",
    }


class AdvisoryNonGoalTests(unittest.TestCase):
    """The Scout non-goal text must agree with the lease the builder actually gets."""

    def test_strict_text_is_unchanged_without_the_advisory_flag(self):
        """V7A behavior: the non-goal tells the builder to stay within the narrowed lease."""
        with tempfile.TemporaryDirectory() as tmp:
            _init_repo(tmp, {"pkg/a.py": "x = 1\n"})
            derived = _derive_builder_lease_from_scout_map(_scout_map_for("pkg/a.py"), tmp)
        self.assertIn("Stay within `allowed_paths`", derived["non_goals"][0])

    def test_advisory_text_calls_scout_paths_advice_and_drops_the_limit(self):
        """With advisory=True the non-goal names the paths as advice and keeps the diff-size rule."""
        with tempfile.TemporaryDirectory() as tmp:
            _init_repo(tmp, {"pkg/a.py": "x = 1\n"})
            derived = _derive_builder_lease_from_scout_map(_scout_map_for("pkg/a.py"), tmp, advisory=True)
        text = derived["non_goals"][0]
        self.assertNotIn("Stay within", text)
        self.assertNotIn("widen the lease", text)
        self.assertIn("advice, not a limit", text)
        self.assertIn("Keep the diff to the lines the task requires", text)
        self.assertTrue(derived["narrowed"])
        self.assertEqual(derived["allowed_paths"], ["pkg/**"])


class HeadlessStreamTests(unittest.TestCase):
    """Craft events reach the stdout JSONL the SAGE harness parses, from a scripted Lane B turn.

    Path under test: ``craft_finish`` -> ``gateway._emit`` -> ``SessionEngine._dispatch`` -> the
    emitter ``__main__`` registers in ``--mode json``, which is ``json.dumps(event,
    sort_keys=True)`` plus a newline. Every ``hotfix_*`` event is mirrored once as ``tfc_*``
    (``_legacy_alias``), so a reader must match the ``hotfix_`` type, as ``_hotfix_lines`` does.
    """

    def _run_lane_b_turn(self, reviewer_findings):
        """Run one scripted Lane B turn and return the parsed JSONL events it emitted."""
        files = {
            "pkg_alpha/__init__.py": "",
            "pkg_alpha/core.py": "def compute():\n    return 1\n",
            "pkg_beta/__init__.py": "",
            "pkg_beta/caller.py": "from pkg_alpha.core import compute\nVAL = compute()\n",
        }
        for index in range(26):
            files["pkg_extra/mod_%02d.py" % index] = "X_%d = %d\n" % (index, index)

        def reply(content, tool_calls=None):
            return {
                "role": "assistant",
                "content": content,
                "tool_calls": tool_calls or [],
                "finish_reason": "tool_calls" if tool_calls else "stop",
            }

        edit_call = {
            "id": "tc_b1",
            "type": "function",
            "function": {
                "name": "edit",
                "arguments": json.dumps({
                    "path": "pkg_alpha/core.py",
                    "oldText": "def compute():",
                    "newText": "def compute(scale=1):",
                }),
            },
        }
        done = json.dumps({"status": "completed", "summary": "done", "artifacts_written": [], "uncertainties": []})
        scout_map = json.dumps({
            "status": "completed",
            "summary": "Edit pkg_alpha/core.py.",
            "spans": [{"path": "pkg_alpha/core.py", "lines": "1-2", "tag": "target", "reason": "signature"}],
            "evidence": ["pkg_alpha/core.py:1-2"],
            "test_command": "",
            "artifacts_written": [],
            "uncertainties": [],
        })
        script = _ScriptedRoleLLM({
            "scout": [reply(scout_map)],
            # Call 1 edits, call 2 finishes the build, call 3 answers the sweep, call 4 the revise.
            "builder": [reply("", [edit_call]), reply(done)],
            "verifier": [reply(json.dumps({"findings": reviewer_findings}))],
        })
        lines = []

        def json_emit(event):
            """Same serialization as the ``--mode json`` emitter in ``__main__``."""
            lines.append(json.dumps(event, sort_keys=True))

        with tempfile.TemporaryDirectory() as ws:
            _init_repo_with_files(ws, files)
            config = load_config(
                cwd=ws,
                overrides={"bare": True, "profile": "eval", "eval_enforcement": True, "require_green_closure": False},
            )
            # Wire it the way ``__main__`` does in --mode json: the emitter goes to the session and
            # to the engine, and the engine then owns the session's emitter (it stamps event ids).
            session = StrategistSession(cwd=ws, llm_builder=script.for_role, config=config, emit_event=json_emit)
            engine = SessionEngine(session, sessions_dir=None)
            engine.add_listener(json_emit)
            engine.run_turn_sync("Add a scale argument to compute() and refresh its callers.")
        return [json.loads(line) for line in lines], script

    def _hotfix_lines(self, parsed, type_name):
        """Return parsed events of exactly ``type_name``, ignoring the ``tfc_`` legacy alias."""
        return [event for event in parsed if event.get("type") == type_name]

    def test_healthy_lane_b_turn_streams_the_craft_signature(self):
        """Sweep, review, close appear in the JSONL; no fallback; the review ran; the tier matches."""
        parsed, script = self._run_lane_b_turn(reviewer_findings=[])
        self.assertEqual(len(self._hotfix_lines(parsed, "hotfix_craft_sweep")), 1)
        self.assertEqual(len(self._hotfix_lines(parsed, "hotfix_craft_review")), 1)
        self.assertEqual(self._hotfix_lines(parsed, "hotfix_craft_fallback"), [])
        closes = self._hotfix_lines(parsed, "hotfix_craft_close")
        self.assertEqual(len(closes), 1)
        self.assertEqual(closes[0]["tier"], "craft_clean")
        self.assertEqual(closes[0]["round"], 1)
        sweep = self._hotfix_lines(parsed, "hotfix_craft_sweep")[0]
        self.assertIn("compute", sweep["symbols"])
        self.assertGreaterEqual(sweep["site_count"], 1)
        # The legacy alias rides along, which is why a reader matches the hotfix_ type exactly.
        self.assertEqual(len([e for e in parsed if e.get("type") == "tfc_craft_close"]), 1)
        # The advisory lease reached the builder: Scout's lease is a hint, not a limit.
        started = next(
            e for e in parsed
            if e.get("type") == "hotfix_delegation_node" and e.get("role") == "builder" and e.get("phase") == "started"
        )
        self.assertEqual(started["contract"]["allowed_paths"], ["**"])
        self.assertTrue(any("advice, not a limit" in goal for goal in started["contract"]["non_goals"]))

    def test_findings_are_applied_and_the_close_carries_the_applied_tier(self):
        """One reviewer finding is handed to the warm builder, and the close says craft_review_applied."""
        findings = [{"file": "pkg_alpha/core.py", "line": 1, "change": "Document the scale argument."}]
        parsed, _script = self._run_lane_b_turn(reviewer_findings=findings)
        review = self._hotfix_lines(parsed, "hotfix_craft_review")[0]
        self.assertEqual(review["finding_count"], 1)
        self.assertEqual(review["tier"], "craft_review_applied")
        self.assertEqual(self._hotfix_lines(parsed, "hotfix_craft_close")[0]["tier"], "craft_review_applied")


if __name__ == "__main__":
    unittest.main()
