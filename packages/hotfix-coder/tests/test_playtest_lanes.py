"""Lane dealing, resume, budget, deadline, crash debriefs.

These tests use a fake session function and a temporary folder. They do
not mount the app, start Docker, or call a model.
"""

import json
import os
import tempfile
import unittest
from unittest import mock

from hotfix_coder.playtest.facts import load_partial_record
from hotfix_coder.playtest.lanes import deal_lanes, run_lanes
from hotfix_coder.playtest.session import _partial_debrief, run_scenario
from hotfix_coder.playtest.world import playtests_dir


def _write_batch(folder, ids):
    """Write a tiny batch whose scenarios are host scripts that stop at once."""
    scenarios = []
    for ident in ids:
        path = os.path.join(folder, ident + ".json")
        document = {
            "id": ident,
            "brief": "stop",
            "world": {"kind": "host"},
            "agent": {"mode": "scripted", "replies": []},
            "person": {"policy": "script", "steps": [{"action": "stop", "reason": "goal_met"}]},
        }
        with open(path, "w", encoding="utf-8") as handle:
            json.dump(document, handle)
        scenarios.append(path)
    batch = os.path.join(folder, "batch.json")
    with open(batch, "w", encoding="utf-8") as handle:
        json.dump({"id": "lane-batch", "scenarios": scenarios}, handle)
    return batch


class LaneDealTests(unittest.TestCase):
    def test_scenarios_are_dealt_to_lanes_in_order(self):
        """Scenario 0 goes to lane 0, scenario 1 to lane 1."""
        buckets = deal_lanes(["a", "b", "c", "d", "e"], 2)
        self.assertEqual(buckets[0], ["a", "c", "e"])
        self.assertEqual(buckets[1], ["b", "d"])


class LaneRunTests(unittest.TestCase):
    def test_resume_budget_deadline_and_a_failed_session(self):
        """Resume skips a logged id. Budget and deadline stop new starts. A failure does not stop the next."""
        root = tempfile.mkdtemp(prefix="playtest-lanes-")
        cache = os.path.join(root, "cache")
        vault = os.path.join(root, "vault")
        os.makedirs(cache)
        os.makedirs(vault)
        try:
            batch = _write_batch(root, ["one", "two", "three"])
            played = []

            def session_fn(merged, scenario, cache_dir, vault_dir, batch_id, origin):
                played.append(scenario["id"])
                if scenario["id"] == "two":
                    raise Exception("boom")
                path = os.path.join(vault_dir, "debriefs", batch_id, scenario["id"] + ".md")
                os.makedirs(os.path.dirname(path), exist_ok=True)
                with open(path, "w", encoding="utf-8") as handle:
                    handle.write("ok\n")
                facts = os.path.join(cache_dir, batch_id, scenario["id"], "facts.md")
                os.makedirs(os.path.dirname(facts), exist_ok=True)
                with open(facts, "w", encoding="utf-8") as handle:
                    handle.write("F1. The person stopped because goal_met.\n")
                return path

            # The fake raises a bare Exception. Wrap it so run_lanes records a PlaytestError.
            from hotfix_coder.playtest.world import PlaytestError

            def wrapped(merged, scenario, cache_dir, vault_dir, batch_id, origin):
                try:
                    return session_fn(merged, scenario, cache_dir, vault_dir, batch_id, origin)
                except Exception as exc:
                    raise PlaytestError(str(exc))

            run_lanes(batch, cache_dir=cache, vault_dir=vault, lanes=1, session_fn=wrapped)
            self.assertEqual(played, ["one", "two", "three"])

            played[:] = []
            log = os.path.join(vault, "debriefs", "lane-batch", "batch.log")
            self.assertTrue(os.path.isfile(log))
            run_lanes(batch, cache_dir=cache, vault_dir=vault, lanes=1, resume=True, session_fn=wrapped)
            self.assertEqual(played, [])

            played[:] = []
            usage = {"value": 1.0}

            def usage_fn():
                return usage["value"]

            def spending(merged, scenario, cache_dir, vault_dir, batch_id, origin):
                usage["value"] += 1.0
                return wrapped(merged, scenario, cache_dir, vault_dir, batch_id, origin)

            batch2_dir = os.path.join(root, "b2")
            os.makedirs(batch2_dir)
            batch2 = _write_batch(batch2_dir, ["a", "b", "c"])
            # rewrite batch id
            with open(batch2, "r", encoding="utf-8") as handle:
                document = json.load(handle)
            document["id"] = "budget-batch"
            with open(batch2, "w", encoding="utf-8") as handle:
                json.dump(document, handle)
            run_lanes(
                batch2,
                cache_dir=cache,
                vault_dir=vault,
                lanes=1,
                budget_usd=1.5,
                session_fn=spending,
                usage_fn=usage_fn,
            )
            self.assertEqual(played, ["a", "b"])

            played[:] = []
            batch3_dir = os.path.join(root, "b3")
            os.makedirs(batch3_dir)
            batch3 = _write_batch(batch3_dir, ["x", "y"])
            with open(batch3, "r", encoding="utf-8") as handle:
                document = json.load(handle)
            document["id"] = "deadline-batch"
            with open(batch3, "w", encoding="utf-8") as handle:
                json.dump(document, handle)
            run_lanes(
                batch3,
                cache_dir=cache,
                vault_dir=vault,
                lanes=1,
                deadline_minutes=0,
                session_fn=wrapped,
            )
            self.assertEqual(played, [])
        finally:
            for dirpath, dirnames, filenames in os.walk(root, topdown=False):
                for name in filenames:
                    os.remove(os.path.join(dirpath, name))
                for name in dirnames:
                    os.rmdir(os.path.join(dirpath, name))
            os.rmdir(root)


class PartialDebriefTests(unittest.TestCase):
    def test_three_actions_and_no_manifest_yield_a_debrief_that_names_the_reason(self):
        """A crashed folder with three actions still gets a partial debrief."""
        root = tempfile.mkdtemp(prefix="playtest-partial-")
        cache = os.path.join(root, "cache")
        vault = os.path.join(root, "vault")
        record = os.path.join(cache, "batch", "broken")
        os.makedirs(record)
        try:
            with open(os.path.join(record, "scenario.json"), "w", encoding="utf-8") as handle:
                json.dump({"id": "broken", "brief": "try the app", "tags": []}, handle)
            with open(os.path.join(record, "actions.jsonl"), "w", encoding="utf-8") as handle:
                for index in range(3):
                    handle.write(json.dumps({"action": "click", "match": "Send", "dead_end": True}) + "\n")
            record_obj = load_partial_record(record, reason="crashed")
            self.assertEqual(len(record_obj["actions"]), 3)
            self.assertEqual(record_obj["stop_reason"], "crashed")
            path = _partial_debrief(cache, vault, "batch", "broken", "crashed")
            with open(path, "r", encoding="utf-8") as handle:
                text = handle.read()
            self.assertIn("Partial debrief: the session ended early (crashed).", text)
        finally:
            for dirpath, dirnames, filenames in os.walk(root, topdown=False):
                for name in filenames:
                    os.remove(os.path.join(dirpath, name))
                for name in dirnames:
                    os.rmdir(os.path.join(dirpath, name))
            os.rmdir(root)


class DockerLaunchTests(unittest.TestCase):
    def test_a_batch_session_gives_docker_the_original_scenario(self):
        """The merged copy is in the cache, which Docker cannot see. The original is not."""
        origin = os.path.join(playtests_dir(), "generated", "b1", "first.json")
        with tempfile.TemporaryDirectory() as root:
            merged = os.path.join(root, "scenario.json")
            scenario = {"id": "first", "world": {"kind": "docker"}, "agent": {"mode": "scripted"}, "person": {"policy": "script", "steps": []}}
            with open(merged, "w", encoding="utf-8") as handle:
                json.dump(scenario, handle)
            stop = RuntimeError("launched")
            with mock.patch("hotfix_coder.playtest.session.launch_docker", side_effect=stop) as launch:
                with self.assertRaises(RuntimeError):
                    run_scenario(merged, cache_dir=root, vault_dir=root, batch_id="b1", origin=origin)
        self.assertEqual(launch.call_args.args[0], origin)
