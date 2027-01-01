"""Zero-YAML release orchestrator for the `jrolf/hotfix` 3-package monorepo.

Coordinates synchronized version updates, changelog checks, public-repo sanitization,
unit tests across `hotfix-harness`, `hotfix-coder`, and `hotfix-studio`, sdist + wheel
verification (`build_and_verify_pypi.py`), PyPI / TestPyPI publishing (`uv publish`),
and annotated GitHub releases (`gh release create`).

Every release also ships each registered harness generation that is not the
installed package (`HARNESS_ID` in `hotfix_harness/__init__.py`). The installed
id is the product default and needs no bundle. For each other id,
`build_generation_bundles` reads the frozen folder `generations/<id>/` on this checkout,
verifies its `GENERATION.json` hash and identity, and packs its tree into
`packages/hotfix-coder/src/hotfix_coder/generations/<id>.tar.gz` (gitignored, shipped as
a hatch artifact). Frozen folders keep the package version and tests they shipped with.
The live battery already proved the tree being released, so the packer does not re-run
a generation's historical suites. Installed Hotfix unpacks a bundle into its own folder
the first time someone pins that generation. With `--tag`, each bundled generation is
also tagged `gen/<id>/v<version>` on the release commit.
"""

import argparse
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys
import tarfile
import tempfile
import time

import build_and_verify_pypi as builder
import check_manifest


FORBIDDEN_TOKENS = (
    "/Users/" + "jar",
    "AI-" + "EMPIRE",
    "taile" + "0825f",
)

# Live-tree scan only. Frozen folders keep the wording they shipped with.
LIVE_FORBIDDEN_TOKENS = FORBIDDEN_TOKENS + ("AI-" + "SERVER-01",)

# Hang ceilings. They sit above the documented budgets and well below a silent stall.
UNIT_TEST_TIMEOUT_S = 360
UV_PUBLISH_TIMEOUT_S = 180
GIT_TIMEOUT_S = 120
GH_RELEASE_TIMEOUT_S = 120


def repo_root():
    """Return the absolute Path to `repos/hotfix`."""
    return Path(__file__).resolve().parent.parent


def read_workspace_version(root):
    """Read the current `version` from `packages/hotfix-harness/pyproject.toml`."""
    pyproject = root / "packages" / "hotfix-harness" / "pyproject.toml"
    text = pyproject.read_text(encoding="utf-8")
    match = re.search(r'(?m)^version\s*=\s*"([^"]+)"', text)
    if not match:
        raise RuntimeError("Could not parse version from %s" % pyproject)
    return match.group(1)


def set_workspace_version(root, new_version):
    """Synchronize `new_version` across every package, their pins on each other, and the installers."""
    builder._apply_version_override(root, new_version)

    # A missing file must fail the bump. The old site path used to skip silently
    # when version.json was absent, which would hide a broken installer layout.
    version_json = root / "installers" / "version.json"
    payload = json.loads(version_json.read_text(encoding="utf-8"))
    payload["version"] = str(new_version)
    version_json.write_text(json.dumps(payload, indent=2) + "\n", encoding="utf-8")


def check_changelogs_for_version(root, version_str):
    """Verify root and per-package `CHANGELOG.md` files exist and mention `version_str`."""
    problems = []
    targets = [
        root / "CHANGELOG.md",
        root / "packages" / "hotfix-harness" / "CHANGELOG.md",
        root / "packages" / "hotfix-coder" / "CHANGELOG.md",
        root / "packages" / "hotfix-studio" / "CHANGELOG.md",
        root / "packages" / "hotfix-lite" / "CHANGELOG.md",
        root / "packages" / "hotfix-server" / "CHANGELOG.md",
    ]
    needle = "[%s]" % version_str
    for path in targets:
        if not path.is_file():
            problems.append("Missing changelog: %s" % path)
            continue
        txt = path.read_text(encoding="utf-8")
        if needle not in txt:
            problems.append("Version %s not documented in %s" % (needle, path.relative_to(root)))
    return problems


def _requires_readme(rel_dir):
    """Return True when ``rel_dir`` is a source or package directory that must contain ``README.md``.

    Excludes test suites, playtest fixtures, built-in skill directories, and
    the frozen ``generations/`` folders so automated releases do not fail
    on leaf asset folders or on hash-verified copies.
    """
    parts = [part.lower() for part in rel_dir.parts]
    if any(part in ("tests", "playtests", "playtest", "skills", "skills_builtin", "skill") for part in parts):
        return False
    # Frozen folders under generations/ are hash-verified copies. A missing
    # README inside one is not a package we author, and adding files there
    # would change the recorded hash.
    if parts and parts[0] == "generations":
        return False
    return True


def run_sanitization_audit(root):
    """Scan the repository tree for forbidden personal paths, YAML files, secrets, or missing READMEs."""
    problems = []
    for dirpath, dirnames, filenames in os.walk(root):
        dirnames[:] = [
            d
            for d in dirnames
            if d not in (".git", ".venv", "__pycache__", ".pytest_cache", ".ruff_cache", "dist", "build", ".hotfix", ".tfc", "playtest-cache")
            and not d.endswith(".egg-info")
        ]
        rel_dir = Path(dirpath).relative_to(root)
        if _requires_readme(rel_dir) and "README.md" not in filenames:
            problems.append("Missing README.md in %s" % rel_dir)
        for fn in filenames:
            if fn == ".DS_Store" or fn.endswith(".pyc"):
                continue
            low = fn.lower()
            rel = Path(dirpath, fn).relative_to(root)
            if low.endswith((".yaml", ".yml")):
                problems.append("Forbidden YAML file: %s" % rel)
            if low in (".env", "secrets.json"):
                problems.append("Forbidden secret file: %s" % rel)
            if low.endswith((".py", ".md", ".json", ".toml", ".js", ".html", ".css", ".txt")):
                txt = Path(dirpath, fn).read_text(encoding="utf-8", errors="ignore")
                tokens = FORBIDDEN_TOKENS if rel.parts and rel.parts[0] == "generations" else LIVE_FORBIDDEN_TOKENS
                for tok in tokens:
                    if tok in txt:
                        problems.append("Forbidden token %r in %s" % (tok, rel))
    return problems


def run_timed(step, cmd, timeout_s, durations, **kwargs):
    """Run ``cmd`` with a hard timeout, print the wall time, and record it.

    ``durations`` is the release report map. A timeout raises ``RuntimeError``
    naming ``step`` so a hang cannot sit silently behind captured output.
    """
    started = time.monotonic()
    try:
        proc = subprocess.run(cmd, timeout=timeout_s, **kwargs)
    except subprocess.TimeoutExpired as exc:
        elapsed = time.monotonic() - started
        durations[step] = round(elapsed, 3)
        sys.stderr.write("%s timed out after %.1fs (limit %ss)\n" % (step, elapsed, timeout_s))
        raise RuntimeError("%s timed out after %s seconds." % (step, timeout_s)) from exc
    elapsed = time.monotonic() - started
    durations[step] = round(elapsed, 3)
    sys.stderr.write("%s: %.1fs\n" % (step, elapsed))
    return proc


def run_all_unit_tests(root, python_bin, durations=None):
    """Run `unittest discover` across `hotfix-harness`, `hotfix-coder`, and `hotfix-studio`.

    The battery runs against a throwaway ``HOTFIX_HOME`` so a developer's
    personal agents, pins, or settings cannot fail the ship gate. Each package
    has a 6-minute hang ceiling, above the 5-minute combined doctrine budget.
    """
    durations = durations if durations is not None else {}
    results = {}
    src_paths = [
        str(root / "packages" / "hotfix-harness" / "src"),
        str(root / "packages" / "hotfix-coder" / "src"),
        str(root / "packages" / "hotfix-studio" / "src"),
        str(root / "packages" / "hotfix-lite" / "src"),
        str(root / "packages" / "hotfix-server" / "src"),
    ]
    env = dict(os.environ)
    existing_pp = env.get("PYTHONPATH", "")
    env["PYTHONPATH"] = os.pathsep.join(src_paths + ([existing_pp] if existing_pp else []))
    home = tempfile.mkdtemp(prefix="hotfix-unit-home-")
    env["HOTFIX_HOME"] = home
    env["TFC_HOME"] = home
    try:
        for pkg_name in ("hotfix-harness", "hotfix-coder", "hotfix-studio", "hotfix-lite", "hotfix-server"):
            pkg_dir = root / "packages" / pkg_name
            proc = run_timed(
                "unittest:%s" % pkg_name,
                [str(python_bin), "-m", "unittest", "discover", "-s", "tests", "-p", "test_*.py"],
                UNIT_TEST_TIMEOUT_S,
                durations,
                cwd=str(pkg_dir),
                env=env,
                capture_output=True,
                text=True,
            )
            if proc.returncode != 0:
                raise RuntimeError(
                    "Unit tests failed in %s:\n%s\n%s" % (pkg_name, proc.stdout, proc.stderr)
                )
            match = re.search(r"Ran (\d+) tests?", proc.stderr)
            results[pkg_name] = int(match.group(1)) if match else 0
    finally:
        shutil.rmtree(home, ignore_errors=True)
    return results


def run_server_battery_alone(root, durations):
    """Run the server battery in an environment that holds only ``hotfix-server``.

    ``hotfix-server`` declares no dependencies, so this environment has no
    Textual, Rich, NumPy, or other Hotfix package. An import of any of those
    fails the gate here even if the ordinary battery, which has every package
    on ``PYTHONPATH``, would still pass.
    """
    import dependency_env

    durations = durations if durations is not None else {}
    with tempfile.TemporaryDirectory(prefix="hotfix-server-alone-") as tmp:
        venv_python = dependency_env.build_env(
            ["./packages/hotfix-server"],
            Path(tmp) / "venv",
            cwd=root,
        )
        env = dict(os.environ)
        env.pop("PYTHONPATH", None)
        home = tempfile.mkdtemp(prefix="hotfix-server-alone-home-")
        env["HOTFIX_HOME"] = home
        env["TFC_HOME"] = home
        try:
            proc = run_timed(
                "unittest:hotfix-server-alone",
                [str(venv_python), "-m", "unittest", "discover", "-s", "tests", "-p", "test_*.py"],
                UNIT_TEST_TIMEOUT_S,
                durations,
                cwd=str(root / "packages" / "hotfix-server"),
                env=env,
                capture_output=True,
                text=True,
            )
        finally:
            shutil.rmtree(home, ignore_errors=True)
        if proc.returncode != 0:
            raise RuntimeError(
                "Server battery failed in a bare environment:\n%s\n%s" % (proc.stdout, proc.stderr)
            )
        match = re.search(r"Ran (\d+) tests?", proc.stderr)
        return int(match.group(1)) if match else 0


def next_version(current):
    """Return the smallest allowed version step after ``current``.

    The last number goes up by one. It never passes 9: after ``x.y.9`` the
    middle number goes up by one and the last number returns to 0.

    Example: ``0.18.1`` gives ``0.18.2``, and ``0.18.9`` gives ``0.19.0``.
    """
    parts = [int(piece) for piece in str(current).split(".")]
    if len(parts) != 3:
        raise ValueError("Expected a version like 0.18.1, got %r" % current)
    major, minor, patch = parts
    if patch < 9:
        return "%d.%d.%d" % (major, minor, patch + 1)
    return "%d.%d.0" % (major, minor + 1)


def latest_released_version(root):
    """Return the highest ``vX.Y.Z`` tag, or an empty string when none exists."""
    listed = _git(root, "tag", "-l", "v[0-9]*")
    found = []
    for line in listed.splitlines():
        match = re.match(r"^v(\d+)\.(\d+)\.(\d+)$", line.strip())
        if match:
            found.append(tuple(int(part) for part in match.groups()))
    if not found:
        return ""
    major, minor, patch = max(found)
    return "%d.%d.%d" % (major, minor, patch)


def version_step_problems(root, active_version, allow_jump):
    """Return a problem unless ``active_version`` is the released version or the next step."""
    if allow_jump:
        return []
    released = latest_released_version(root)
    if not released:
        return []
    allowed = next_version(released)
    if active_version in (released, allowed):
        return []
    return [
        "Version %s is not the smallest step after %s. The allowed version is %s."
        % (active_version, released, allowed)
    ]


def run_probes_gate(root, python_bin, durations):
    """Run the scripted probes on ``python_bin`` and fail when any miss is unexpected."""
    cache = tempfile.mkdtemp(prefix="hotfix-probe-cache-")
    vault = tempfile.mkdtemp(prefix="hotfix-probe-vault-")
    home = tempfile.mkdtemp(prefix="hotfix-probe-home-")
    env = dict(os.environ)
    src_paths = [
        str(root / "packages" / "hotfix-harness" / "src"),
        str(root / "packages" / "hotfix-coder" / "src"),
        str(root / "packages" / "hotfix-studio" / "src"),
        str(root / "packages" / "hotfix-lite" / "src"),
        str(root / "packages" / "hotfix-server" / "src"),
    ]
    env["PYTHONPATH"] = os.pathsep.join(src_paths)
    env["HOTFIX_HOME"] = home
    try:
        proc = run_timed(
            "probes",
            [
                str(python_bin),
                "-m",
                "hotfix_coder.playtest",
                "probes",
                "--cache",
                cache,
                "--vault",
                vault,
            ],
            1200,
            durations,
            cwd=str(root / "packages" / "hotfix-coder"),
            env=env,
            capture_output=True,
            text=True,
        )
        if proc.returncode != 0:
            raise RuntimeError("Scripted probes failed:\n%s\n%s" % (proc.stdout, proc.stderr))
    finally:
        shutil.rmtree(cache, ignore_errors=True)
        shutil.rmtree(vault, ignore_errors=True)
        shutil.rmtree(home, ignore_errors=True)


def _published_coder_version():
    """Return the hotfix-coder version currently published on PyPI, or an empty string."""
    import urllib.request

    try:
        with urllib.request.urlopen("https://pypi.org/pypi/hotfix-coder/json", timeout=30) as response:
            payload = json.loads(response.read().decode("utf-8"))
    except Exception:
        return ""
    return str((payload.get("info") or {}).get("version") or "")


def rehearse_update(out_dir, version, durations):
    """Install the published release, upgrade to the built wheels, and compare with the pins.

    Both the uv tool path and the pip path are rehearsed. The rehearsal is
    skipped when PyPI already has ``version``.
    """
    import dependency_env

    published = _published_coder_version()
    if published == version:
        sys.stderr.write("Update rehearsal skipped: PyPI already has %s.\n" % version)
        return
    root = repo_root()
    declared = dependency_env.declared_pins(root)
    started = time.monotonic()
    uv_bin = shutil.which("uv")
    if not uv_bin:
        raise RuntimeError("uv executable not found on PATH.")

    tool_root = tempfile.mkdtemp(prefix="hotfix-rehearse-uv-")
    pip_root = tempfile.mkdtemp(prefix="hotfix-rehearse-pip-")
    try:
        tool_env = dict(os.environ)
        tool_env["UV_TOOL_DIR"] = str(Path(tool_root) / "tools")
        tool_env["UV_TOOL_BIN_DIR"] = str(Path(tool_root) / "bin")
        _run_checked([uv_bin, "tool", "install", "--python", "3.12", "hotfix-coder"], env=tool_env, timeout=300)
        _run_checked(
            [uv_bin, "tool", "upgrade", "--find-links", str(out_dir), "hotfix-coder"],
            env=tool_env,
            timeout=300,
        )
        tool_python = Path(tool_root) / "tools" / "hotfix-coder" / "bin" / "python"
        _check_rehearsal(dependency_env, declared, tool_python, version, Path(tool_root) / "bin" / "hotfix")

        subprocess.run(
            [uv_bin, "venv", "--seed", "--python", "3.12", str(Path(pip_root) / "venv")],
            check=True,
            capture_output=True,
            text=True,
            timeout=120,
        )
        pip_python = Path(pip_root) / "venv" / "bin" / "python"
        _run_checked([str(pip_python), "-m", "pip", "install", "hotfix-coder"], timeout=300)
        _run_checked(
            [str(pip_python), "-m", "pip", "install", "--upgrade", "--find-links", str(out_dir), "hotfix-coder"],
            timeout=300,
        )
        _check_rehearsal(dependency_env, declared, pip_python, version, Path(pip_root) / "venv" / "bin" / "hotfix")
    finally:
        shutil.rmtree(tool_root, ignore_errors=True)
        shutil.rmtree(pip_root, ignore_errors=True)
    durations["update_rehearsal"] = round(time.monotonic() - started, 3)
    sys.stderr.write("update_rehearsal: %.1fs\n" % durations["update_rehearsal"])


def _check_rehearsal(dependency_env, declared, venv_python, version, hotfix_bin):
    """Fail when an upgraded environment does not match the pins or cannot print its version."""
    resolved = dependency_env.resolved_versions(venv_python)
    problems = dependency_env.env_problems(declared, resolved, hotfix_version=version)
    if problems:
        raise RuntimeError("Upgraded environment does not match the pins:\n%s" % "\n".join(problems))
    home = tempfile.mkdtemp(prefix="hotfix-rehearse-home-")
    try:
        env = dict(os.environ)
        env["HOTFIX_HOME"] = home
        proc = subprocess.run(
            [str(hotfix_bin), "--version"],
            env=env,
            capture_output=True,
            text=True,
            timeout=30,
        )
    finally:
        shutil.rmtree(home, ignore_errors=True)
    if proc.returncode != 0 or version not in (proc.stdout or ""):
        raise RuntimeError("hotfix --version did not report %s:\n%s\n%s" % (version, proc.stdout, proc.stderr))


def verify_published(root, version):
    """Install ``hotfix-coder==version`` from PyPI and compare it with the pins."""
    import dependency_env

    declared = dependency_env.declared_pins(root)
    deadline = time.monotonic() + 300
    last_error = ""
    while time.monotonic() < deadline:
        tmp = tempfile.mkdtemp(prefix="hotfix-published-")
        try:
            venv_dir = Path(tmp) / "venv"
            uv_bin = shutil.which("uv")
            subprocess.run(
                [uv_bin, "venv", "--python", "3.12", str(venv_dir)],
                check=True,
                capture_output=True,
                text=True,
                timeout=120,
            )
            venv_python = venv_dir / "bin" / "python"
            installed = subprocess.run(
                [uv_bin, "pip", "install", "--python", str(venv_python), "--refresh", "hotfix-coder==%s" % version],
                capture_output=True,
                text=True,
                timeout=300,
            )
            if installed.returncode != 0:
                last_error = installed.stderr or installed.stdout
                time.sleep(20)
                continue
            resolved = dependency_env.resolved_versions(venv_python)
            problems = dependency_env.env_problems(declared, resolved, hotfix_version=version)
            if problems:
                raise RuntimeError("Published install does not match the pins:\n%s" % "\n".join(problems))
            return
        finally:
            shutil.rmtree(tmp, ignore_errors=True)
    raise RuntimeError("PyPI did not offer hotfix-coder==%s within 5 minutes.\n%s" % (version, last_error))


def _run_checked(command, env=None, timeout=120):
    """Run ``command`` and raise with its output when it fails."""
    completed = subprocess.run(command, env=env, capture_output=True, text=True, timeout=timeout)
    if completed.returncode != 0:
        raise RuntimeError("%s failed:\n%s\n%s" % (command, completed.stdout, completed.stderr))
    return completed


def _git(root, *args):
    """Run one git command in ``root`` and return stripped stdout (raises on failure)."""
    proc = subprocess.run(
        ["git", "-C", str(root)] + list(args),
        capture_output=True,
        text=True,
        check=True,
        timeout=GIT_TIMEOUT_S,
    )
    return proc.stdout.strip()


def _installed_harness_id(root):
    """Return the ``HARNESS_ID`` declared by the installed harness on this checkout.

    That id is the generation the wheel itself runs. It can differ from the
    registry default, which is the generation a new install launches.
    """
    path = root / "packages" / "hotfix-harness" / "src" / "hotfix_harness" / "__init__.py"
    for line in path.read_text(encoding="utf-8").splitlines():
        if line.startswith("HARNESS_ID"):
            return line.split("=", 1)[1].strip().strip("\"'")
    raise RuntimeError("HARNESS_ID is missing from %s" % path)


def generation_bundles_dir(root):
    """Return the folder the release writes generation bundles into (inside ``hotfix_coder``)."""
    return root / "packages" / "hotfix-coder" / "src" / "hotfix_coder" / "generations"


# The parts of a generation's tree a bundle carries: the three packages and the
# harness tests, which is exactly what a forged folder holds.
BUNDLE_MEMBERS = (
    "packages/hotfix-harness/src",
    "packages/hotfix-harness/tests",
    "packages/hotfix-coder/src",
    "packages/hotfix-studio/src",
)


def _read_frozen_generation(root, gen_id):
    """Return the verified ``GENERATION.json`` for ``generations/<gen_id>``."""
    harness_src = str(root / "packages" / "hotfix-harness" / "src")
    if harness_src not in sys.path:
        sys.path.insert(0, harness_src)
    from hotfix_harness.ext.version_forge import read_generation_folder

    folder = root / "generations" / gen_id
    try:
        return read_generation_folder(str(folder)), folder
    except ValueError as exc:
        raise RuntimeError("Frozen generation %s is not usable: %s" % (gen_id, exc))


def build_generation_bundles(root, version_str, python_bin=None, run_tests=False):
    """Pack every registered generation that is not this install; return one row per bundle.

    The installed generation is ``HARNESS_ID`` on this checkout, which can differ
    from the registry default. Each other registry row is packed from
    ``generations/<id>/``. Refuses (raises ``RuntimeError``) when that folder is missing, when
    its bytes no longer match ``GENERATION.json``, when the tree declares a
    different ``HARNESS_ID``, or when its tree holds a forbidden personal token.
    A frozen generation keeps the version it was frozen with, so the release
    version is not required to match. The live tree's suites are the release
    tests. Frozen folders are historical bytes: the packer proves them by
    ``GENERATION.json`` and ``source_hash``, not by re-running the suites they
    shipped with. ``python_bin`` and ``run_tests`` are kept so older callers
    still match this signature; they are ignored. Old bundles are removed first
    so a generation dropped from the registry never ships by accident.

    Each row: ``{"id", "commit", "source_hash", "path"}``.
    """
    del python_bin
    del run_tests
    registry_path = root / "packages" / "hotfix-harness" / "src" / "hotfix_harness" / "data" / "generations.json"
    registry = json.loads(registry_path.read_text(encoding="utf-8"))
    out_dir = generation_bundles_dir(root)
    out_dir.mkdir(parents=True, exist_ok=True)
    for stale in out_dir.glob("*.tar.gz"):
        stale.unlink()

    release_commit = _git(root, "rev-parse", "HEAD")
    installed_id = _installed_harness_id(root)
    rows = []
    for entry in registry.get("generations") or []:
        gen_id = entry["id"]
        # The installed tree is the wheel itself. Every other registered
        # generation, including V7A while V7C is installed, ships as a bundle
        # packed from its frozen folder.
        if gen_id == installed_id:
            continue
        parent_id = _variant_parent_id(root, gen_id)
        if parent_id:
            rows.append(_pack_variant_generation(root, gen_id, parent_id, version_str, release_commit, out_dir))
            continue
        doc, folder = _read_frozen_generation(root, gen_id)
        source = doc.get("source") or {}
        commit = str(source.get("commit") or release_commit)
        rows.append(_pack_frozen_generation(folder, gen_id, commit, version_str, doc, out_dir))
    return rows


def _variant_parent_id(root, gen_id):
    """Return the parent folder id when ``gen_id`` is listed as a variant."""
    generations = root / "generations"
    if not generations.is_dir():
        return ""
    wanted = str(gen_id or "").strip().lower()
    for folder in sorted(generations.iterdir()):
        doc_path = folder / "GENERATION.json"
        if not doc_path.is_file():
            continue
        try:
            doc = json.loads(doc_path.read_text(encoding="utf-8"))
        except ValueError:
            continue
        for row in doc.get("variants") or []:
            named = row.get("id") if isinstance(row, dict) else row
            if str(named or "").lower() == wanted:
                return str(doc.get("id") or folder.name)
    return ""


def _pack_variant_generation(root, gen_id, parent_id, version_str, release_commit, out_dir):
    """Pack a variant by copying the parent folder, stamping it, and writing a bundle."""
    parent = root / "generations" / parent_id
    parent_doc = json.loads((parent / "GENERATION.json").read_text(encoding="utf-8"))
    with tempfile.TemporaryDirectory(prefix="pack-variant-") as tmp:
        staging = Path(tmp) / gen_id
        shutil.copytree(parent, staging)
        sys.path.insert(0, str(root / "scripts"))
        import stamp_variant
        stamp_variant.stamp_variant(str(staging), gen_id)
        source = parent_doc.get("source") or {}
        commit = str(source.get("commit") or release_commit)
        doc = dict(parent_doc)
        doc["id"] = gen_id
        doc["harness_id"] = gen_id
        doc["label"] = gen_id.upper()
        for row in parent_doc.get("variants") or []:
            if isinstance(row, dict) and str(row.get("id") or "").lower() == gen_id:
                doc["label"] = row.get("label") or doc["label"]
        return _pack_frozen_generation(staging, gen_id, commit, version_str, doc, out_dir)


def _skip_caches(info):
    """Leave bytecode and test caches out of a bundle."""
    parts = info.name.split("/")
    if "__pycache__" in parts or ".pytest_cache" in parts or info.name.endswith(".pyc"):
        return None
    return info


def _pack_frozen_generation(tree, gen_id, commit, version_str, doc, out_dir):
    """Check one frozen generation folder's identity and tokens, and write its bundle row.

    The committed folder is never written. ``generation.json`` is staged beside
    the bundle rather than inside the folder, because a write would change the
    recorded hash. A historical folder may omit a later package tree, such as
    Studio on ``hfx-v7a``; missing members are skipped rather than rewritten.
    """
    init_text = (tree / "packages" / "hotfix-harness" / "src" / "hotfix_harness" / "__init__.py").read_text(encoding="utf-8")
    declared_id = re.search(r'(?m)^HARNESS_ID\s*=\s*"([^"]*)"', init_text)
    if not declared_id or declared_id.group(1) != gen_id:
        raise RuntimeError("Frozen generation %s declares HARNESS_ID %r." % (
            gen_id, declared_id.group(1) if declared_id else None))

    for dirpath, _dirnames, filenames in os.walk(tree):
        for fn in filenames:
            if not fn.endswith((".py", ".md", ".json", ".toml", ".js", ".html", ".css", ".txt")):
                continue
            text = Path(dirpath, fn).read_text(encoding="utf-8", errors="ignore")
            for tok in FORBIDDEN_TOKENS:
                if tok in text:
                    raise RuntimeError("Forbidden token %r in %s for %s." % (tok, fn, gen_id))

    metadata = {
        "id": gen_id,
        "release": version_str,
        "git_ref": "generations/%s" % gen_id,
        "git_commit": commit,
        "source_hash": str(doc.get("source_hash") or ""),
    }
    bundle_path = out_dir / ("%s.tar.gz" % gen_id)
    with tempfile.TemporaryDirectory(prefix="hotfix-bundle-meta-") as tmp:
        meta_path = Path(tmp) / "generation.json"
        meta_path.write_text(json.dumps(metadata, indent=2) + "\n", encoding="utf-8")
        with tarfile.open(bundle_path, "w:gz") as tar:
            tar.add(meta_path, arcname="generation.json")
            for member in BUNDLE_MEMBERS:
                # Historical folders such as hfx-v7a shipped without Studio.
                # Pack whatever members exist; do not rewrite a frozen folder.
                member_path = tree / member
                if member_path.exists():
                    tar.add(member_path, arcname=member, filter=_skip_caches)
    return {
        "id": gen_id,
        "commit": commit,
        "source_hash": metadata["source_hash"],
        "path": str(bundle_path),
    }


def _push_release_tags(root, tags):
    """Push the release tag and the generation tags to ``origin``.

    ``gh release create`` refuses a tag that exists only on this machine.
    """
    names = [tag for tag in tags if tag]
    if not names:
        return
    _git(root, "push", "origin", *names)


def _tag_generation_commits(root, version_str, bundles):
    """Create ``gen/<id>/v<version>`` on the release commit; return the tag names."""
    release_commit = _git(root, "rev-parse", "HEAD")
    tags = []
    for row in bundles:
        tag_name = "gen/%s/v%s" % (row["id"], version_str)
        if not _git(root, "tag", "-l", tag_name):
            _git(root, "tag", "-a", tag_name, release_commit, "-m", "%s as shipped in Hotfix v%s" % (row["id"], version_str))
        tags.append(tag_name)
    return tags


def _resolve_publish_token(dotenv_path=None):
    """Resolve PyPI publish token from env (`UV_PUBLISH_TOKEN` or `PYPI_API_TOKEN`) or optional `.env`."""
    for key in ("UV_PUBLISH_TOKEN", "PYPI_API_TOKEN", "TWINE_PASSWORD"):
        val = os.environ.get(key, "").strip()
        if val.startswith("pypi-"):
            return val
    candidates = []
    if dotenv_path:
        candidates.append(Path(dotenv_path).expanduser())
    candidates.append(repo_root().parent.parent / ".env")
    candidates.append(repo_root().parent.parent.parent / ".env")
    for cand in candidates:
        if not cand.is_file():
            continue
        for raw_line in cand.read_text(encoding="utf-8", errors="ignore").splitlines():
            line = raw_line.strip()
            if not line or line.startswith("#") or "=" not in line:
                continue
            k, _, v = line.partition("=")
            k = k.strip()
            v = v.strip().strip('"').strip("'")
            if k in ("UV_PUBLISH_TOKEN", "PYPI_API_TOKEN", "PYPI_TOKEN") and v.startswith("pypi-"):
                return v
    return ""


def _publish_distributions(dist_dir, token, testpypi=False):
    """Upload built wheels and sdists in `dist_dir` using `uv publish` without echoing `token`."""
    uv_bin = shutil.which("uv")
    if not uv_bin:
        raise RuntimeError("uv executable not found on PATH.")
    files = sorted(
        str(p)
        for p in Path(dist_dir).iterdir()
        if p.is_file() and (p.name.endswith(".whl") or p.name.endswith(".tar.gz"))
    )
    if not files:
        raise RuntimeError("No .whl or .tar.gz artifacts found in %s" % dist_dir)
    cmd = [uv_bin, "publish"]
    if testpypi:
        cmd.extend(["--publish-url", "https://test.pypi.org/legacy/"])
    cmd.extend(files)
    env = dict(os.environ)
    env["UV_PUBLISH_TOKEN"] = token
    try:
        proc = subprocess.run(cmd, env=env, capture_output=True, text=True, timeout=UV_PUBLISH_TIMEOUT_S)
    except subprocess.TimeoutExpired as exc:
        raise RuntimeError("uv publish timed out after %s seconds." % UV_PUBLISH_TIMEOUT_S) from exc
    if proc.returncode != 0:
        raise RuntimeError("uv publish failed (exit %d):\n%s" % (proc.returncode, proc.stderr))
    return [Path(f).name for f in files]


def _create_git_tag_and_github_release(root, version_str, dist_dir, create_gh_release=False):
    """Create annotated git tag `v<version_str>` and optional `gh release create` with built assets."""
    tag_name = "v%s" % version_str
    existing = subprocess.run(
        ["git", "-C", str(root), "tag", "-l", tag_name],
        capture_output=True,
        text=True,
        check=True,
        timeout=GIT_TIMEOUT_S,
    ).stdout.strip()
    if not existing:
        subprocess.run(
            ["git", "-C", str(root), "tag", "-a", tag_name, "-m", "Hotfix %s" % tag_name],
            check=True,
            timeout=GIT_TIMEOUT_S,
        )
    if create_gh_release:
        gh_bin = shutil.which("gh")
        if not gh_bin:
            raise RuntimeError("gh CLI not found on PATH.")
        assets = sorted(
            str(p)
            for p in Path(dist_dir).iterdir()
            if p.is_file() and (p.name.endswith(".whl") or p.name.endswith(".tar.gz"))
        )
        cmd = [
            gh_bin,
            "release",
            "create",
            tag_name,
            "--title",
            "Hotfix %s" % tag_name,
            "--notes",
            "Release %s of hotfix-harness, hotfix-coder, hotfix-studio, hotfix-lite, and hotfix-server. See CHANGELOG.md for details." % tag_name,
        ] + assets
        subprocess.run(cmd, cwd=str(root), check=True, timeout=GH_RELEASE_TIMEOUT_S)
    return tag_name


def main(argv=None):
    """CLI entrypoint for `scripts/release.py`."""
    parser = argparse.ArgumentParser(
        description="Zero-YAML release verification and publishing driver for jrolf/hotfix."
    )
    parser.add_argument("--set-version", default="", help="Synchronize a new PEP 440 version across all five packages.")
    parser.add_argument("--bump", action="store_true", help="Set the workspace to the smallest version step after the latest release tag.")
    parser.add_argument("--allow-version-jump", action="store_true", help="Allow a version that is not the smallest step after the latest release.")
    parser.add_argument("--skip-tests", action="store_true", help="Skip full unittest suite when re-verifying built wheels.")
    parser.add_argument("--out-dir", default="", help="Output directory for built distributions.")
    parser.add_argument("--base-python", default="", help="Accepted for older callers. The gate builds its own Python 3.12 environment.")
    parser.add_argument("--dotenv", default="", help="Optional path to .env holding UV_PUBLISH_TOKEN.")
    parser.add_argument("--reserve-pypi", action="store_true", help="Build and publish 0.0.1a0 namespace reservations to PyPI.")
    parser.add_argument("--testpypi", action="store_true", help="Publish built distributions to TestPyPI.")
    parser.add_argument("--publish", action="store_true", help="Publish current workspace version distributions to PyPI.")
    parser.add_argument("--tag", action="store_true", help="Create annotated git tag v<version> plus gen/<id>/v<version> per bundled generation.")
    parser.add_argument("--skip-generations", action="store_true", help="Build without generation bundles (local packaging checks only; never publish this).")
    parser.add_argument("--github-release", action="store_true", help="Create GitHub Release with wheel and sdist assets.")
    parser.add_argument(
        "--homebrew-tap-dir",
        default="",
        help="If set, regenerate Formula/hotfix.rb in this Homebrew tap checkout for the active version.",
    )
    args = parser.parse_args(argv)

    root = repo_root()
    python_bin = Path(sys.executable)
    durations = {}
    holder = {"gate_dir": ""}
    try:
        return _run_release(args, root, python_bin, durations, holder)
    finally:
        if holder["gate_dir"]:
            shutil.rmtree(holder["gate_dir"], ignore_errors=True)


def _run_release(args, root, python_bin, durations, holder):
    """Run the release gate and return the process exit code.

    ``holder["gate_dir"]`` is the temporary environment ``main`` removes on every exit.
    """

    if args.bump and args.set_version.strip():
        sys.stderr.write("Use either --bump or --set-version, not both.\n")
        return 1
    if args.bump:
        released = latest_released_version(root)
        if not released:
            sys.stderr.write("No vX.Y.Z release tag is available to bump from.\n")
            return 1
        set_workspace_version(root, next_version(released))
    elif args.set_version.strip():
        wanted = args.set_version.strip()
        step_issues = version_step_problems(root, wanted, args.allow_version_jump)
        if step_issues:
            sys.stderr.write("Version step FAILED:\n")
            for item in step_issues:
                sys.stderr.write("  - %s\n" % item)
            return 1
        set_workspace_version(root, wanted)

    active_version = "0.0.1a0" if args.reserve_pypi else read_workspace_version(root)
    started = time.monotonic()
    sanitization_issues = run_sanitization_audit(root)
    changelog_issues = check_changelogs_for_version(root, active_version)
    import dependency_env

    pin_issues = dependency_env.declared_pins(root)["problems"]
    step_issues = []
    if not args.reserve_pypi:
        step_issues = version_step_problems(root, active_version, args.allow_version_jump)
    durations["sanitization_and_changelog"] = round(time.monotonic() - started, 3)
    sys.stderr.write("sanitization_and_changelog: %.1fs\n" % durations["sanitization_and_changelog"])
    gate_issues = sanitization_issues + changelog_issues + pin_issues + step_issues
    if (args.publish or args.testpypi) and args.skip_tests:
        sys.stderr.write("Refusing to publish with --skip-tests.\n")
        return 1
    if gate_issues:
        sys.stderr.write("Pre-release gate FAILED:\n")
        for item in gate_issues:
            sys.stderr.write("  - %s\n" % item)
        return 1

    dependencies = {}
    if not args.skip_tests and not args.reserve_pypi:
        gate_dir = tempfile.mkdtemp(prefix="hotfix-gate-")
        holder["gate_dir"] = gate_dir
        started = time.monotonic()
        try:
            gate_python = dependency_env.build_env(
                ["./packages/%s" % package for package in dependency_env.PACKAGES],
                Path(gate_dir) / "venv",
                cwd=root,
            )
            declared = dependency_env.declared_pins(root)
            resolved = dependency_env.resolved_versions(gate_python)
            env_issues = dependency_env.env_problems(declared, resolved)
        except Exception as exc:
            shutil.rmtree(gate_dir, ignore_errors=True)
            sys.stderr.write("Dependency environment FAILED:\n  - %s\n" % exc)
            return 1
        durations["dependency_environment"] = round(time.monotonic() - started, 3)
        sys.stderr.write("dependency_environment: %.1fs\n" % durations["dependency_environment"])
        if env_issues:
            shutil.rmtree(gate_dir, ignore_errors=True)
            sys.stderr.write("Dependency environment FAILED:\n")
            for item in env_issues:
                sys.stderr.write("  - %s\n" % item)
            return 1
        python_bin = Path(gate_python)
        dependencies = resolved

    # A generation the manifest governs ships only with a complete record and passing proofs.
    sys.path.insert(0, str(root / "packages" / "hotfix-harness" / "src"))
    from hotfix_harness.generations import default_generation_id

    default_id = default_generation_id()
    if not args.reserve_pypi and not args.skip_tests and check_manifest.governs(default_id):
        started = time.monotonic()
        manifest_issues = check_manifest.check(default_id, python_bin=python_bin)
        durations["manifest"] = round(time.monotonic() - started, 3)
        sys.stderr.write("manifest (%s): %.1fs\n" % (default_id, durations["manifest"]))
        if manifest_issues:
            sys.stderr.write("Manifest gate FAILED:\n")
            for item in manifest_issues:
                sys.stderr.write("  - %s\n" % item)
            return 1

    test_counts = {}
    if not args.skip_tests:
        test_counts = run_all_unit_tests(root, python_bin, durations=durations)
        test_counts["hotfix-server-alone"] = run_server_battery_alone(root, durations)
        if not args.reserve_pypi:
            run_probes_gate(root, python_bin, durations)

    bundles = []
    if args.skip_generations:
        if args.publish or args.testpypi:
            sys.stderr.write("Refusing to publish without generation bundles (--skip-generations).\n")
            return 1
    elif not args.reserve_pypi:
        # Live-tree suites already ran above. Frozen folders are hash-verified,
        # so packing them does not re-run tests that cannot be edited.
        started = time.monotonic()
        bundles = build_generation_bundles(root, active_version, python_bin, run_tests=False)
        durations["generation_bundles"] = round(time.monotonic() - started, 3)
        sys.stderr.write("generation_bundles: %.1fs\n" % durations["generation_bundles"])

    default_subdir = "reservation-0.0.1a0" if args.reserve_pypi else ("release-%s" % active_version)
    out_dir = (
        Path(args.out_dir).expanduser().resolve()
        if args.out_dir
        else (root / "dist" / default_subdir)
    )

    build_argv = ["--out-dir", str(out_dir), "--base-python", str(python_bin)]
    if args.reserve_pypi:
        build_argv.extend(["--version-override", "0.0.1a0"])
    started = time.monotonic()
    rc = builder.main(build_argv)
    durations["wheel_build_and_smoke"] = round(time.monotonic() - started, 3)
    sys.stderr.write("wheel_build_and_smoke: %.1fs\n" % durations["wheel_build_and_smoke"])
    if rc != 0:
        return rc

    if not args.skip_tests and not args.reserve_pypi:
        try:
            rehearse_update(out_dir, active_version, durations)
        except Exception as exc:
            sys.stderr.write("Update rehearsal FAILED:\n  - %s\n" % exc)
            return 1

    finished = finish_publish(
        root,
        active_version,
        out_dir,
        bundles,
        publish=bool(args.publish),
        testpypi=bool(args.testpypi),
        reserve=bool(args.reserve_pypi),
        tag=bool(args.tag),
        github_release=bool(args.github_release),
        tap_dir=args.homebrew_tap_dir.strip(),
        dotenv=args.dotenv or None,
        durations=durations,
    )
    if finished.get("exit") == 2:
        return 2

    report = {
        "ok": finished["ok"],
        "version": active_version,
        "test_counts": test_counts,
        "out_dir": str(out_dir),
        "published_files": finished["published"],
        "git_tag": finished["git_tag"],
        "generation_bundles": bundles,
        "generation_tags": finished["generation_tags"],
        "dependencies": dependencies,
        "published_install_ok": finished["published_install_ok"],
        "publish_problem": finished["publish_problem"],
        "formula_command": finished["formula_command"],
        "durations": durations,
    }
    print(json.dumps(report, indent=2))
    return finished["exit"]


def finish_publish(
    root,
    version,
    out_dir,
    bundles,
    publish=False,
    testpypi=False,
    reserve=False,
    tag=False,
    github_release=False,
    tap_dir="",
    dotenv=None,
    durations=None,
):
    """Upload, tag, check the published install, and write Homebrew only after that check.

    Returns a dict with ``exit``, ``ok``, and the publish fields of the release report.
    A missing token returns ``exit`` 2. A failed PyPI check still leaves the tags and
    the GitHub release in place, holds the formula back, and returns ``exit`` 1.
    """
    durations = durations if durations is not None else {}
    published = []
    published_install_ok = None
    created_tag = None
    generation_tags = []
    publish_problem = ""
    formula_command = ""
    if reserve or publish or testpypi:
        token = _resolve_publish_token(dotenv)
        if not token:
            sys.stderr.write(
                "PyPI token not found in UV_PUBLISH_TOKEN / PYPI_API_TOKEN or .env. "
                "Artifacts are verified at %s\n" % out_dir
            )
            return {"exit": 2, "ok": False}
        started = time.monotonic()
        published = _publish_distributions(out_dir, token, testpypi=bool(testpypi))
        durations["publish"] = round(time.monotonic() - started, 3)
        sys.stderr.write("publish: %.1fs\n" % durations["publish"])

    # Tags and the GitHub release come before the PyPI install check, so a slow
    # index cannot leave the upload without its tags. Homebrew waits for that check.
    if tag or github_release:
        created_tag = _create_git_tag_and_github_release(root, version, out_dir, create_gh_release=False)
        generation_tags = _tag_generation_commits(root, version, bundles)
        # The push comes first: gh refuses to release a tag that exists only locally.
        _push_release_tags(root, [created_tag] + generation_tags)
        if github_release:
            _create_git_tag_and_github_release(root, version, out_dir, create_gh_release=True)

    if publish and not reserve:
        try:
            verify_published(root, version)
            published_install_ok = True
        except Exception as exc:
            published_install_ok = False
            publish_problem = str(exc)
            sys.stderr.write("Published install check FAILED:\n  - %s\n" % exc)

    if tap_dir and published_install_ok is not False:
        import update_homebrew_formula

        formula_path = update_homebrew_formula.write_formula(tap_dir, version)
        print("Updated Homebrew formula: %s" % formula_path)
    elif tap_dir and published_install_ok is False:
        formula_command = "python3 scripts/update_homebrew_formula.py --version %s --tap-dir %s" % (version, tap_dir)
        sys.stderr.write("Homebrew formula held back. After PyPI matches the pins, run:\n  %s\n" % formula_command)

    return {
        "exit": 1 if published_install_ok is False else 0,
        "ok": published_install_ok is not False,
        "published": published,
        "git_tag": created_tag,
        "generation_tags": generation_tags,
        "published_install_ok": published_install_ok,
        "publish_problem": publish_problem,
        "formula_command": formula_command,
    }


if __name__ == "__main__":
    sys.exit(main())
