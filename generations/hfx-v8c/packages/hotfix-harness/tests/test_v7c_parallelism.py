"""V7c harness parallelism: waves, mixed-batch segmentation, recon auto-split, Lane T sizing.

Each test drives the gateway with ``run_ephemeral_specialist`` replaced by a recorder, so
the dispatch order and the contracts the children receive are observable without any model.
"""

import os
import tempfile
import threading
import unittest

from hotfix_harness.config import DEFAULT_CONFIG, merge_config
from hotfix_harness.graph.artifacts import ArtifactStore
from hotfix_harness.graph.work_graph import WorkGraph
from hotfix_harness.roles.gateway import (
    AdmissionGateway,
    list_source_areas,
    merge_wave_plans,
    plan_recon_split,
    plan_waves,
)
from hotfix_harness.roles.strategist import count_source_modules


def _touch(root, rel, text="X = 1\n"):
    """Create ``root/rel`` with ``text``, making parent folders as needed."""
    path = os.path.join(root, rel)
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "w", encoding="utf-8") as handle:
        handle.write(text)


def _make_gateway(tmp, config=None):
    """Return an ``AdmissionGateway`` on ``tmp`` whose specialist runs are recorded, not executed."""
    gw = AdmissionGateway(
        cwd=tmp,
        config=config or DEFAULT_CONFIG,
        llm_builder=lambda role=None: (None, {"model": "stub", "cost": {}}),
        artifact_store=ArtifactStore(os.path.join(tmp, ".hotfix")),
        work_graph=WorkGraph(cwd=tmp),
    )
    gw.recorded = []
    lock = threading.Lock()

    def _fake_run(raw, **kwargs):
        with lock:
            gw.recorded.append(dict(raw))
        task_id = raw.get("task_id")
        verdict = {
            "status": "completed",
            "summary": "found it for %s" % task_id,
            "evidence": ["%s.py:1-3" % task_id],
        }
        return {
            "ok": True,
            "task_id": task_id,
            "role": raw.get("role"),
            "verdict": verdict,
            "quarantined_text": "<%s>" % task_id,
            "stats": {"calls": 2, "peak_tokens": 100},
        }

    gw.run_ephemeral_specialist = _fake_run
    return gw


class WavePlanTests(unittest.TestCase):
    """``plan_waves`` and ``merge_wave_plans`` turn task-id plans into index groups."""

    def test_plan_waves_orders_groups_and_appends_unnamed_tasks(self):
        contracts = [{"task_id": "B1"}, {"task_id": "S1"}, {"task_id": "S2"}, {"task_id": "V1"}]
        groups = plan_waves(contracts, [["S1", "S2"], ["B1"], ["missing"]])
        self.assertEqual(groups, [[1, 2], [0], [3]])
        self.assertEqual(plan_waves(contracts, None), [[0, 1, 2, 3]])

    def test_merge_wave_plans_unions_by_position(self):
        merged = merge_wave_plans([[["S1"], ["B1"]], [["S2"], ["B2"]]])
        self.assertEqual(merged, [["S1", "S2"], ["B1", "B2"]])


class DispatchWaveTests(unittest.TestCase):
    """Later waves run after earlier ones and receive their results."""

    def test_later_wave_gets_depends_on_evidence_and_summaries(self):
        with tempfile.TemporaryDirectory() as tmp:
            gw = _make_gateway(tmp)
            contracts = [
                {"task_id": "B1", "role": "builder", "objective": "Fix the parser.", "allowed_paths": ["p.py"]},
                {"task_id": "S1", "role": "scout", "objective": "Find the parser."},
                {"task_id": "S2", "role": "scout", "objective": "Find the parser tests."},
            ]
            events = []
            gw.emit_event = events.append
            outcomes = gw.dispatch_contracts(contracts, waves=[["S1", "S2"], ["B1"]])

            # Only the scout wave really overlaps, so it is the only parallel group announced.
            parallel = [ev for ev in events if ev["type"] in ("hotfix_parallel_open", "hotfix_parallel_close")]
            self.assertEqual([ev["type"] for ev in parallel], ["hotfix_parallel_open", "hotfix_parallel_close"])
            self.assertEqual(parallel[0]["task_ids"], ["S1", "S2"])
            self.assertEqual(parallel[0]["group"], parallel[1]["group"])

            self.assertEqual([o["task_id"] for o in outcomes], ["B1", "S1", "S2"])
            order = [rec["task_id"] for rec in gw.recorded]
            self.assertEqual(order[-1], "B1")
            builder = gw.recorded[-1]
            self.assertEqual(sorted(builder["depends_on"]), ["S1", "S2"])
            self.assertIn("S1.py:1-3", builder["evidence_pointers"])
            self.assertIn("Results from earlier waves", builder["objective"])
            self.assertIn("found it for S2", builder["objective"])


class SegmentBatchTests(unittest.TestCase):
    """A mixed batch keeps its order: read-only runs overlap, mutating contracts run alone."""

    def test_mixed_batch_is_cut_into_ordered_segments(self):
        with tempfile.TemporaryDirectory() as tmp:
            gw = _make_gateway(tmp)
            batch = [
                (0, {"task_id": "S1", "role": "scout", "objective": "a"}),
                (1, {"task_id": "S2", "role": "researcher", "objective": "b"}),
                (2, {"task_id": "B1", "role": "builder", "objective": "c"}),
                (3, {"task_id": "S3", "role": "scout", "objective": "d"}),
            ]
            segments = gw._segment_batch(batch, "auto")
            shape = [(seg["parallel"], [idx for idx, _ in seg["items"]]) for seg in segments]
            self.assertEqual(shape, [(True, [0, 1]), (False, [2]), (False, [3])])

            sequential = gw._segment_batch(batch, "sequential")
            self.assertEqual(len(sequential), 1)
            self.assertFalse(sequential[0]["parallel"])


class ReconSplitTests(unittest.TestCase):
    """A broad scout naming two or more source areas is split into parallel area scouts."""

    def _workspace(self, tmp):
        for area in ("api", "core", "ui"):
            _touch(tmp, "%s/mod.py" % area)
        _touch(tmp, "docs/readme.md", "notes\n")

    def test_areas_and_split_decisions(self):
        with tempfile.TemporaryDirectory() as tmp:
            self._workspace(tmp)
            self.assertEqual(sorted(list_source_areas(tmp)), ["api", "core", "ui"])

            broad = {"task_id": "S", "role": "scout", "objective": "Trace auth through api and core."}
            self.assertEqual(plan_recon_split(broad, tmp, DEFAULT_CONFIG), ["api", "core"])

            narrow = {"task_id": "S", "role": "scout", "objective": "Find the bug in core."}
            self.assertEqual(plan_recon_split(narrow, tmp, DEFAULT_CONFIG), [])

            localized = dict(broad, evidence_pointers=["api/mod.py:1-2"])
            self.assertEqual(plan_recon_split(localized, tmp, DEFAULT_CONFIG), [])

            builder = dict(broad, role="builder")
            self.assertEqual(plan_recon_split(builder, tmp, DEFAULT_CONFIG), [])

            off = merge_config(DEFAULT_CONFIG, {"enable_recon_auto_split": False})
            self.assertEqual(plan_recon_split(broad, tmp, off), [])

    def test_container_folder_expands_to_its_children(self):
        with tempfile.TemporaryDirectory() as tmp:
            _touch(tmp, "src/alpha/a.py")
            _touch(tmp, "src/beta/b.py")
            self.assertEqual(sorted(list_source_areas(tmp)), ["src/alpha", "src/beta"])

    def test_run_one_merges_area_scouts_into_one_envelope(self):
        with tempfile.TemporaryDirectory() as tmp:
            self._workspace(tmp)
            gw = _make_gateway(tmp)
            broad = {"task_id": "S", "role": "scout", "objective": "Trace auth through api and core."}
            out = gw._run_one(broad, {"parent_hop": 0})

            self.assertEqual(sorted(rec["task_id"] for rec in gw.recorded), ["S_api", "S_core"])
            self.assertTrue(all("Area assignment" in rec["objective"] for rec in gw.recorded))
            self.assertEqual(out["recon_split_areas"], ["api", "core"])
            self.assertEqual(out["task_id"], "S")
            self.assertEqual(out["stats"]["calls"], 4)
            self.assertIn("[api]", out["verdict"]["summary"])
            self.assertEqual(len(out["verdict"]["evidence"]), 2)


class LaneTSizingTests(unittest.TestCase):
    """``count_source_modules`` sizes container workspaces by structure, ignoring tests."""

    def test_counts_source_modules_and_skips_tests(self):
        with tempfile.TemporaryDirectory() as tmp:
            _touch(tmp, "container_workdir/a.py")
            _touch(tmp, "container_workdir/b.py")
            _touch(tmp, "container_workdir/pkg/c.py")
            _touch(tmp, "container_workdir/test_a.py")
            _touch(tmp, "container_workdir/tests/test_b.py")
            _touch(tmp, "container_workdir/node_modules/x.js")
            self.assertEqual(count_source_modules(tmp), 3)
            self.assertEqual(count_source_modules(tmp, cap=2), 2)


class ArchitectLockExperimentTests(unittest.TestCase):
    """Part D stays off by default; when on, the architect's lock feeds the builders."""

    def test_flag_off_by_default_and_lock_text_when_on(self):
        from hotfix_harness.roles.strategist import StrategistSession

        with tempfile.TemporaryDirectory() as tmp:
            stub = lambda role=None: (None, {"model": "stub", "cost": {}})
            off = StrategistSession(cwd=tmp, config=dict(DEFAULT_CONFIG), llm_builder=stub)
            self.assertFalse(off._architect_lock_enabled())

            cfg = merge_config(DEFAULT_CONFIG, {"enable_architect_locked_parallel_builders": True})
            on = StrategistSession(cwd=tmp, config=cfg, llm_builder=stub)
            self.assertTrue(on._architect_lock_enabled())
            seen = []

            def _fake_run(raw, **kwargs):
                seen.append(raw)
                verdict = {"status": "completed", "summary": "parse() returns dict", "locked_micro_decisions": ["api owns schema.py"]}
                return {"verdict": verdict}

            on.gateway.run_ephemeral_specialist = _fake_run
            clusters = [
                {"allowed_paths": ["api/**"], "pointers": ["api/a.py:1-5"]},
                {"allowed_paths": ["cli/**"], "pointers": ["cli/b.py:1-5"]},
            ]
            lock = on._run_architect_lock("T", "Add a field.", clusters)
            self.assertEqual(seen[0]["role"], "architect")
            self.assertEqual(seen[0]["allowed_paths"], [])
            self.assertIn("cli/**", seen[0]["objective"])
            self.assertIn("parse() returns dict", lock)
            self.assertIn("api owns schema.py", lock)


if __name__ == "__main__":
    unittest.main()
