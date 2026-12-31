#!/usr/bin/env python3
"""Check a harness against the Hotfix Harness Manifest.

A generation from ``neo-04a`` onward may be released or frozen only with a complete
record in ``generations/<id>/MANIFEST_RECORD.json`` and passing automated proofs:

- every capability id is recorded as ``pass`` or ``waived`` (a waiver names its
  reason and when it ends), and
- every capability id has at least one ``test_manifest_<ID>_*`` test in the
  folder's harness tests, and all of them pass.

The live, model-dependent proofs are recorded by hand in the ``evidence`` text;
this script cannot run them. See ``docs/HARNESS_MANIFEST.md``.

From a generation that names ``interactive_frame_parent``, the child's
interactive tool names must be a superset of the parent's, and any interactive
setting that differs from the parent must be listed in
``interactive_settings_changes``.

Usage::

    python3 scripts/check_manifest.py neo-04a
"""

import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path


REPO = Path(__file__).resolve().parent.parent
RECORD_NAME = "MANIFEST_RECORD.json"
FIRST_GOVERNED = "neo-04a"
CAPABILITY_IDS = (
    "A1", "A2", "A3", "A4",
    "B1", "B2", "B3", "B4", "B5",
    "C1", "C2", "C3",
    "D1", "D2", "D3", "D4",
    "E1", "E2", "E3", "E4",
    "F1", "F2", "F3", "F4", "F5",
    "G1", "G2", "G3",
)

# Runs inside the harness under test and prints one JSON object of test results.
_RUNNER = r"""
import io, json, sys, unittest

class Result(unittest.TextTestResult):
    seen = {}

    def startTest(self, test):
        self.seen.setdefault(test.id(), "pass")
        super().startTest(test)

    def addFailure(self, test, err):
        self.seen[test.id()] = "fail"
        super().addFailure(test, err)

    def addError(self, test, err):
        self.seen[test.id()] = "fail"
        super().addError(test, err)

    def addSkip(self, test, reason):
        self.seen[test.id()] = "skip"
        super().addSkip(test, reason)

    def addSubTest(self, test, subtest, err):
        if err is not None:
            self.seen[test.id()] = "fail"
        super().addSubTest(test, subtest, err)

loader = unittest.TestLoader()
loader.testNamePatterns = ["*test_manifest_*"]
suite = loader.discover("tests", top_level_dir=".")
unittest.TextTestRunner(stream=io.StringIO(), resultclass=Result).run(suite)
sys.__stdout__.write("\nMANIFEST-RESULTS " + json.dumps(Result.seen) + "\n")
"""


def governs(generation_id):
    """Return True when the manifest applies to ``generation_id``.

    Example::

        assert governs("neo-04a") and not governs("neo-03a")
    """
    name = str(generation_id or "")
    return name.startswith("neo-") and name >= FIRST_GOVERNED


def run_manifest_tests(packages_dir, python_bin=None, timeout=600):
    """Run the folder's ``test_manifest_*`` tests and return ``{test_id: outcome}``."""
    harness = Path(packages_dir) / "hotfix-harness"
    env = dict(os.environ)
    env["PYTHONPATH"] = str(harness / "src")
    env["PYTHONDONTWRITEBYTECODE"] = "1"
    with tempfile.TemporaryDirectory(prefix="hotfix-manifest-home-") as home:
        env["HOTFIX_HOME"] = home
        done = subprocess.run(
            [str(python_bin or sys.executable), "-c", _RUNNER],
            cwd=str(harness),
            env=env,
            capture_output=True,
            text=True,
            timeout=timeout,
        )
    for line in reversed(done.stdout.splitlines()):
        if line.startswith("MANIFEST-RESULTS "):
            return json.loads(line.split(" ", 1)[1])
    raise RuntimeError("The manifest tests did not finish:\n%s" % done.stderr[-2000:])


def record_problems(record):
    """Return what is wrong with a manifest record, as plain sentences."""
    rows = (record or {}).get("capabilities") or {}
    problems = []
    if not (record or {}).get("manifest_version"):
        problems.append("The record names no manifest_version.")
    for capability in CAPABILITY_IDS:
        row = rows.get(capability)
        if not row:
            problems.append("%s is not recorded." % capability)
            continue
        status = row.get("status")
        if status == "waived":
            waiver = row.get("waiver") or {}
            if not (waiver.get("reason") and waiver.get("until")):
                problems.append("%s is waived without a reason and an end." % capability)
        elif status != "pass":
            problems.append("%s is recorded as %s." % (capability, status or "nothing"))
        if not row.get("evidence"):
            problems.append("%s has no evidence." % capability)
    return problems


def test_problems(results):
    """Return which capability ids lack a passing automated proof."""
    outcomes = {}
    for test_id, outcome in results.items():
        match = re.search(r"\.test_manifest_([A-G][0-9])_", test_id)
        if match:
            outcomes.setdefault(match.group(1), []).append(outcome)
    problems = []
    for capability in CAPABILITY_IDS:
        found = outcomes.get(capability) or []
        if "fail" in found:
            problems.append("%s has a failing test_manifest test." % capability)
        elif "pass" not in found:
            problems.append("%s has no passing test_manifest_%s_ test." % (capability, capability))
    return problems


def frame_problems(generation_id, folder, python_bin=None):
    """Return why the eval frame drifted from the parent named in ``GENERATION.json``.

    A generation whose document names ``eval_frame_parent`` promises that a
    scored session sends the model what that parent sent, except for the parts
    listed in ``eval_frame_changes`` (``prompt``, ``tools``, ``clone_rule``).
    A generation without the key is not checked. The check always renders the
    committed folder under ``generations/``, because a staged copy has no parent
    folder beside it.
    """
    doc_path = Path(folder) / "GENERATION.json"
    if not doc_path.is_file():
        return []
    doc = json.loads(doc_path.read_text(encoding="utf-8"))
    parent = doc.get("eval_frame_parent")
    if not parent:
        return []
    import render_eval_frame

    changed = render_eval_frame.differences(render_eval_frame.render(generation_id, python_bin), render_eval_frame.render(parent, python_bin))
    allowed = set(doc.get("eval_frame_changes") or [])
    problems = []
    for part in changed:
        if part not in allowed:
            problems.append("The eval %s differs from %s and is not listed in eval_frame_changes." % (part, parent))
    return problems


def _variant_parent(generation_id):
    """Return the working-folder id a variant is stamped from, or ``""``."""
    sys.path.insert(0, str(REPO / "packages" / "hotfix-harness" / "src"))
    from hotfix_harness.ext.version_forge import variant_parent_id

    return variant_parent_id(generation_id, str(REPO / "generations"))


def check(generation_id, folder=None, packages_dir=None, python_bin=None):
    """Return every reason ``generation_id`` does not satisfy the manifest (empty when it does).

    ``folder`` holds the record and defaults to ``generations/<id>``.
    ``packages_dir`` is the tree to test and defaults to that folder's
    ``packages``; a freeze passes the staged copy it is about to write.

    A variant such as ``neo-06b`` has no folder of its own. Its record is the
    parent working folder's record, and the proof tests run on a stamped copy
    of that parent so the tree under test declares the variant id.
    """
    parent_id = "" if folder else _variant_parent(generation_id)
    if parent_id:
        folder = REPO / "generations" / parent_id
    else:
        folder = Path(folder) if folder else REPO / "generations" / generation_id
    path = folder / RECORD_NAME
    if not path.is_file():
        missing = parent_id or generation_id
        return ["%s has no %s." % (missing, RECORD_NAME)]
    record = json.loads(path.read_text(encoding="utf-8"))
    problems = record_problems(record)
    if packages_dir:
        results = run_manifest_tests(packages_dir, python_bin=python_bin)
    elif parent_id:
        with tempfile.TemporaryDirectory(prefix="hotfix-variant-manifest-") as tmp:
            stamped = Path(tmp) / generation_id
            shutil.copytree(folder, stamped, ignore=shutil.ignore_patterns("__pycache__", "*.pyc"))
            sys.path.insert(0, str(REPO / "scripts"))
            import stamp_variant

            stamp_variant.stamp_variant(str(stamped), generation_id)
            results = run_manifest_tests(stamped / "packages", python_bin=python_bin)
    else:
        results = run_manifest_tests(folder / "packages", python_bin=python_bin)
    # Frame checks read the parent working folder. A variant has no folder of
    # its own, and neo-06 names no eval parent, so an empty parent key skips
    # the eval comparison. The interactive superset rule already skips variants.
    frame_id = parent_id or generation_id
    return (
        problems
        + test_problems(results)
        + frame_problems(frame_id, folder, python_bin=python_bin)
        + interactive_problems(generation_id, folder, python_bin=python_bin)
    )


def interactive_problems(generation_id, folder, python_bin=None):
    """Return why the interactive frame lost a parent tool or changed an unlisted setting."""
    doc_path = Path(folder) / "GENERATION.json"
    if not doc_path.is_file():
        return []
    doc = json.loads(doc_path.read_text(encoding="utf-8"))
    # Only an explicit interactive parent is checked. Falling back to
    # eval_frame_parent would compare neo-04b with neo-03a, whose policy has
    # no interactive frame key.
    parent = doc.get("interactive_frame_parent")
    if not parent:
        return []
    # Variants are profiles of a working folder. Spark and Blaze change the
    # interactive frame on purpose, so the parent superset rule applies to
    # the base only.
    sys.path.insert(0, str(REPO / "packages" / "hotfix-harness" / "src"))
    from hotfix_harness.ext.version_forge import variant_parent_id

    if variant_parent_id(generation_id, str(REPO / "generations")):
        return []
    import render_interactive_frame

    child = render_interactive_frame.render(generation_id, python_bin)
    parent_frame = render_interactive_frame.render(parent, python_bin)
    problems = []
    parent_tools = parent_frame.get("tools") or []
    child_tools = child.get("tools") or []
    missing = [name for name in parent_tools if name not in child_tools]
    if missing:
        problems.append("Interactive tools lost from %s: %s" % (parent, ", ".join(missing)))
    allowed = set(doc.get("interactive_settings_changes") or [])
    parent_settings = parent_frame.get("settings") or {}
    child_settings = child.get("settings") or {}
    for key, value in parent_settings.items():
        if child_settings.get(key) != value and key not in allowed:
            problems.append("Interactive setting %s differs from %s and is not listed." % (key, parent))
    return problems


def main(argv=None):
    """Command line entry point. Exit 1 when the generation does not pass."""
    args = list(sys.argv[1:] if argv is None else argv)
    if len(args) != 1:
        sys.stderr.write("Usage: python3 scripts/check_manifest.py <generation-id>\n")
        return 2
    problems = check(args[0])
    for problem in problems:
        sys.stderr.write("  - %s\n" % problem)
    print("%s: %s" % (args[0], "%d manifest problems" % len(problems) if problems else "manifest complete"))
    return 1 if problems else 0


if __name__ == "__main__":
    sys.exit(main())
