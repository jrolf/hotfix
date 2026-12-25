"""NEO-03B room facts: what the harness verified about this workspace, stated once.

Agents spend steps learning the room: which test command collects here, that the
network is closed, that a named test file does not exist yet. The harness can
learn those things in a few seconds and say them in the prefix. The block holds
facts only. A probe that fails or times out yields no fact, and advice belongs
somewhere else.

Probes run once per workspace, before the first model call, through the same
jailed shell the agent's own commands use.
"""

import json
import os
import re
import shlex
import signal
import subprocess
import time

from hotfix_harness.neo.agent import is_repo_workspace
from hotfix_harness.neo.graded import MIRROR_DIR, is_tbench_workspace
from hotfix_harness.neo.policy import BASELINE_MANIFEST, eval_shell_argv

PROBE_TIMEOUT_S = 8
PROBE_BUDGET_S = 20
BLOCK_MAX_CHARS = 900
NAMED_FILES_SHOWN = 4
# Tried in order. The later forms undo repository settings that stop collection on a shared toolchain.
PYTEST_FORMS = (
    "python3 -m pytest",
    'python3 -m pytest -o addopts=""',
    'python3 -m pytest -o addopts="" -p no:cacheprovider',
)
_COLLECTED_RE = re.compile(r"\bcollected\b")
# Import roots some repositories keep below the top level. The last pytest form adds the ones that exist.
_IMPORT_ROOTS = ("src", "lib", "test/lib")
_REASON_RE = re.compile(r"((?:ModuleNotFoundError|ImportError|[A-Za-z.]*ImproperlyConfigured): .+)")
_FILE_SUFFIX_RE = re.compile(r"\.[A-Za-z]{1,5}$")
_JS_SUFFIXES = (".js", ".jsx", ".ts", ".tsx", ".mjs", ".cjs")
REASON_CHARS = 150


def shell_probe(policy, cwd, env):
    """Return a ``run(command)`` that gives ``(exit_code, output)`` from the jailed shell.

    The exit code is ``None`` when the probe timed out. The whole process group
    is killed then, so a slow test import cannot outlive its probe.
    """
    def _run(command):
        proc = subprocess.Popen(
            eval_shell_argv(policy, command, cwd, env),
            cwd=cwd,
            env=env,
            stdin=subprocess.DEVNULL,
            stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT,
            start_new_session=True,
        )
        try:
            output, _ = proc.communicate(timeout=PROBE_TIMEOUT_S)
        except subprocess.TimeoutExpired:
            try:
                os.killpg(proc.pid, signal.SIGKILL)
            except OSError:
                pass
            proc.communicate()
            return None, ""
        return proc.returncode, output.decode("utf-8", "replace")

    return _run


def _named_tests(cwd):
    """Return ``(existing, missing)`` test paths listed by the baseline manifest."""
    try:
        with open(os.path.join(cwd, BASELINE_MANIFEST), "r", encoding="utf-8") as handle:
            data = json.loads(handle.read() or "{}")
    except (OSError, ValueError):
        return [], []
    existing = []
    missing = []
    for key in data:
        label = os.path.normpath(str(key))
        if os.path.isfile(os.path.join(cwd, label)):
            existing.append(label)
        elif _FILE_SUFFIX_RE.search(label):
            # Some manifests list test names, such as ``TestEOL/Alpine_3.11``. Only real file paths are reported.
            missing.append(label)
    return existing, missing


def _python_test_file(labels):
    """Return the first listed file pytest would treat as a test module, else ``""``."""
    for label in labels:
        name = os.path.basename(label)
        if name.endswith(".py") and (name.startswith("test_") or name.endswith("_test.py")):
            return label
    return ""


def probe_room(cwd, policy, env, run=None):
    """Return the facts dict for ``cwd``. ``run`` replaces the shell in tests.

    Keys: ``contained``, ``single_file``, ``tests_present``, ``tests_missing``,
    ``test_file``, ``test_command``, ``tests_collect`` (True, False, or ``None``
    when nothing was tried), ``collect_error`` (the import error that stopped
    collection), ``own_runner``, ``npm_test``, ``node_modules``,
    ``go_version``, ``scratch``, ``probes``, and ``probe_s``.
    """
    started = time.monotonic()
    run = run or shell_probe(policy, cwd, env)
    existing, missing = _named_tests(cwd)
    contained = is_tbench_workspace(cwd)
    scratch = os.path.realpath((env or {}).get("TMPDIR") or "/")
    facts = {
        "contained": contained,
        "single_file": os.path.isfile(os.path.join(cwd, "solution.py")) and not is_repo_workspace(cwd),
        "tests_present": existing,
        "tests_missing": missing,
        "test_file": "",
        "test_command": "",
        "tests_collect": None,
        "collect_error": "",
        "own_runner": os.path.isfile(os.path.join(cwd, "tests", "runtests.py")),
        "npm_test": "",
        "node_modules": None,
        "go_version": "",
        "scratch": scratch != "/" and not (os.path.realpath(cwd) + os.sep).startswith(scratch + os.sep),
        "probes": 0,
    }
    if not contained:
        _probe_pytest(facts, cwd, run, started)
        _probe_other_runners(facts, cwd, run, started)
    facts["probe_s"] = round(time.monotonic() - started, 2)
    return facts


def _time_left(started):
    """Return True while the total probe budget still has room for one more probe."""
    return time.monotonic() - started < PROBE_BUDGET_S - PROBE_TIMEOUT_S / 2.0


def _collect_error(output, cwd):
    """Return the last import or configuration error in ``output``, without workspace paths."""
    reasons = _REASON_RE.findall(output)
    if not reasons:
        return ""
    text = reasons[-1].replace(os.path.realpath(cwd) + os.sep, "").strip()
    return text[:REASON_CHARS]


def _probe_pytest(facts, cwd, run, started):
    """Find the first pytest form that collects the first listed test module."""
    test_file = _python_test_file(facts["tests_present"])
    if not test_file:
        return
    facts["test_file"] = test_file
    timed_out = False
    forms = list(PYTEST_FORMS)
    roots = [name for name in _IMPORT_ROOTS if os.path.isdir(os.path.join(cwd, name))]
    if roots:
        forms.append('PYTHONPATH=%s python3 -m pytest -o addopts=""' % ":".join(roots))
    for form in forms:
        if not _time_left(started):
            timed_out = True
            break
        facts["probes"] += 1
        code, output = run("%s --collect-only -q %s" % (form, shlex.quote(test_file)))
        if code is None:
            timed_out = True
        elif code == 0 and _COLLECTED_RE.search(output):
            facts["test_command"] = form
            facts["tests_collect"] = True
            facts["collect_error"] = ""
            return
        else:
            facts["collect_error"] = _collect_error(output, cwd) or facts["collect_error"]
    # A probe that ran out of time proves nothing about the forms it did not finish.
    if not timed_out:
        facts["tests_collect"] = False


def _probe_other_runners(facts, cwd, run, started):
    """Record the npm test script, whether its packages are installed, and the Go version."""
    package = os.path.join(cwd, "package.json")
    # Many Python projects carry a package.json for their docs. It matters only when the task's tests are JavaScript.
    listed = facts["tests_present"] + facts["tests_missing"]
    if os.path.isfile(package) and any(label.endswith(_JS_SUFFIXES) for label in listed):
        facts["node_modules"] = os.path.isdir(os.path.join(cwd, "node_modules"))
        try:
            with open(package, "r", encoding="utf-8") as handle:
                scripts = json.loads(handle.read()).get("scripts") or {}
            facts["npm_test"] = str(scripts.get("test") or "")[:80]
        except (OSError, ValueError, AttributeError):
            pass
    if os.path.isfile(os.path.join(cwd, "go.mod")) and _time_left(started):
        facts["probes"] += 1
        code, output = run("go version")
        if code == 0:
            facts["go_version"] = output.strip()[:80]


def _shown(labels):
    """Return up to ``NAMED_FILES_SHOWN`` labels as text, with a count of the rest."""
    text = ", ".join(labels[:NAMED_FILES_SHOWN])
    if len(labels) > NAMED_FILES_SHOWN:
        text += " (+%d more)" % (len(labels) - NAMED_FILES_SHOWN)
    return text


def render_room_facts(facts, policy):
    """Return the prefix block for ``facts``, or ``""`` when nothing was learned."""
    lines = []
    if facts["contained"]:
        lines.append("- This is a container task. Run commands with ./tb_exec. Edit files under %s/." % MIRROR_DIR)
    if facts["test_command"]:
        lines.append("- Tests collect with: %s %s" % (facts["test_command"], facts["test_file"]))
    elif facts["tests_collect"] is False:
        reason = facts["collect_error"]
        lines.append("- pytest does not collect %s here%s" % (facts["test_file"], ": " + reason if reason else "."))
    if facts["own_runner"]:
        lines.append("- The project has its own test runner: tests/runtests.py")
    if facts["npm_test"]:
        lines.append("- package.json test script: %s" % facts["npm_test"])
    if facts["node_modules"] is False:
        lines.append("- node_modules is absent, so the JavaScript tests cannot run here.")
    if facts["go_version"]:
        lines.append("- %s is installed." % facts["go_version"])
    if facts["tests_present"]:
        lines.append("- Test files this task protects: %s" % _shown(facts["tests_present"]))
    if facts["tests_missing"]:
        lines.append("- Named by the task's test list but not present yet: %s" % _shown(facts["tests_missing"]))
    if facts["single_file"]:
        lines.append("- Only solution.py is graded.")
    if policy.get("confine_to_workspace"):
        lines.append("- No network. Paths outside this workspace and $TMPDIR are refused.")
        if facts["scratch"]:
            lines.append("- $TMPDIR is a private scratch folder; files there are not part of your change.")
    if not lines:
        return ""
    text = "## This workspace (checked by the harness just now)"
    for line in lines:
        if len(text) + 1 + len(line) > BLOCK_MAX_CHARS:
            break
        text += "\n" + line
    return text
