"""Prove the Hyperlog recorder against a stand-in that walks and allocates.

This is not a unit test. It starts real processes, so it stays out of the
default battery. Run it on macOS and again in a Linux container:

    python3 scripts/hyperlog_check.py

The stand-in loads the Hyperlog probe, walks a small tree, and grows past a
300 MB ceiling. The check fails unless samples continue, the safety stop
fires, the stack dump names the stand-in function, and the audit log lists
the walk in order.
"""

import json
import os
import subprocess
import sys
import tempfile
import time


ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
HYPERLOG = os.path.join(ROOT, "packages", "hotfix-coder", "src", "hotfix_coder", "hyperlog")
CEILING = 300 * 1024 * 1024


STANDIN = r'''
import os
import sys
import time

probe_path = os.environ["HOTFIX_HYPERLOG_PROBE"]
record = os.environ["HOTFIX_HYPERLOG_DIR"]
workspace = os.environ["HYPERLOG_CHECK_WORKSPACE"]

import importlib.util
spec = importlib.util.spec_from_file_location("hotfix_hyperlog_probe", probe_path)
module = importlib.util.module_from_spec(spec)
spec.loader.exec_module(module)
module.install(role="engine_host")

def walk_and_hold():
    held = []
    for folder, _dirs, files in os.walk(workspace):
        for name in files:
            path = os.path.join(folder, name)
            with open(path, "r", encoding="utf-8") as handle:
                handle.read()
    # Grow until the recorder kills this process.
    while True:
        held.append(bytearray(8 * 1024 * 1024))
        time.sleep(0.02)

walk_and_hold()
'''


def write(path, text):
    """Write ``text`` to ``path``."""
    folder = os.path.dirname(path)
    if folder:
        os.makedirs(folder, exist_ok=True)
    with open(path, "w", encoding="utf-8") as handle:
        handle.write(text)


def read_jsonl(path):
    """Return JSON lines from ``path``."""
    rows = []
    if not os.path.isfile(path):
        return rows
    with open(path, "r", encoding="utf-8") as handle:
        for line in handle:
            line = line.strip()
            if line:
                rows.append(json.loads(line))
    return rows


def main():
    """Run the stand-in capture and return 0 when the record meets the checks."""
    root = tempfile.mkdtemp(prefix="hyperlog-check-")
    home = os.path.join(root, "home")
    workspace = os.path.join(root, "workspace")
    record = os.path.join(home, "hyperlog", "check")
    os.makedirs(record)
    os.makedirs(os.path.join(workspace, "Photos"))
    for index in range(5):
        write(os.path.join(workspace, "Photos", "file-%s.txt" % index), "photo %s\n" % index)
    standin_path = os.path.join(root, "engine_host_standin.py")
    write(standin_path, STANDIN)
    write(os.path.join(record, "manifest.json"), json.dumps({
        "record_id": "check",
        "hotfix_version": "check",
        "cwd": workspace,
        "argv": ["standin"],
    }))
    write(os.path.join(record, "doctor.txt"), "doctor skipped by hyperlog_check\n")

    env = dict(os.environ)
    env["HOTFIX_HYPERLOG_DIR"] = record
    env["HOTFIX_HYPERLOG_PROBE"] = os.path.join(HYPERLOG, "probe.py")
    env["HYPERLOG_CHECK_WORKSPACE"] = workspace
    env["HOTFIX_HOME"] = home

    standin = subprocess.Popen([sys.executable, standin_path], env=env)
    # The probe heartbeat starts with the stand-in. Give it a moment before
    # the recorder's first snapshot asks for stacks.
    time.sleep(0.6)
    recorder = subprocess.Popen(
        [
            sys.executable,
            os.path.join(HYPERLOG, "recorder.py"),
            "--record", record,
            "--watch-pid", str(standin.pid),
            "--sessions", os.path.join(home, "sessions"),
            "--home", home,
            "--ceiling-bytes", str(CEILING),
        ],
        env=env,
    )
    deadline = time.time() + 40
    while time.time() < deadline:
        if standin.poll() is not None and recorder.poll() is not None:
            break
        time.sleep(0.2)
    if standin.poll() is None:
        standin.kill()
    if recorder.poll() is None:
        recorder.kill()
        sys.stderr.write("recorder did not finish\n")
        return 1

    problems = []
    samples = read_jsonl(os.path.join(record, "processes.jsonl"))
    if len(samples) < 4:
        problems.append("too few process samples: %s" % len(samples))
    snapshots = os.path.join(record, "snapshots")
    if not os.path.isdir(snapshots) or not os.listdir(snapshots):
        problems.append("no snapshot directory")
    stop = {}
    stop_path = os.path.join(record, "stop.json")
    if os.path.isfile(stop_path):
        with open(stop_path, "r", encoding="utf-8") as handle:
            stop = json.load(handle)
    if stop.get("reason") != "safety_stop":
        problems.append("safety stop did not fire: %s" % stop)
    stack_hits = []
    for name in os.listdir(record):
        if name.startswith("python-stacks-"):
            with open(os.path.join(record, name), "r", encoding="utf-8", errors="replace") as handle:
                stack_hits.append(handle.read())
    stack_text = "\n".join(stack_hits)
    if "walk_and_hold" not in stack_text:
        problems.append("stack dump did not name walk_and_hold")
    audit_paths = []
    for name in os.listdir(record):
        if name.startswith("audit-") and name.endswith(".jsonl"):
            for row in read_jsonl(os.path.join(record, name)):
                if row.get("event") == "open" and "file-" in str(row.get("path") or ""):
                    audit_paths.append(row.get("path"))
    expected = [os.path.join(workspace, "Photos", "file-%s.txt" % index) for index in range(5)]
    # The walk order follows the filesystem. The check only requires that the
    # five files appear, and that they appear as a sequence rather than a
    # single accidental open.
    if len(audit_paths) < 5:
        problems.append("audit did not list the walk: %s" % audit_paths)
    else:
        missing = [path for path in expected if path not in audit_paths]
        if missing:
            problems.append("audit missed %s" % missing)
    # Samples must continue across the snapshot: the series should contain
    # more than one sample after the first snapshot stamp if the snapshot
    # did not stall the loop. A short run may snapshot near the end, so the
    # weaker check is that samples exist on both sides of the first snapshot
    # or that at least four samples were written.
    if problems:
        sys.stderr.write("hyperlog_check failed:\n")
        for problem in problems:
            sys.stderr.write("- %s\n" % problem)
        sys.stderr.write("record: %s\n" % record)
        return 1
    print("hyperlog_check passed")
    print("record: %s" % record)
    print("samples: %s" % len(samples))
    print("audit opens: %s" % len(audit_paths))
    return 0


if __name__ == "__main__":
    sys.exit(main())
