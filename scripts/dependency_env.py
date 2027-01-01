"""Build a fresh environment from the Hotfix pins and compare what it installed.

The release gate uses this module so the unit batteries, the probes, and the
wheel smoke run on the same library versions a new install receives. Moving a
pin is checked with ``python3 scripts/dependency_env.py``.
"""

import argparse
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import tomllib


PACKAGES = ("hotfix-harness", "hotfix-lite", "hotfix-studio", "hotfix-server", "hotfix-coder")
# A pip environment always contains these. They are the installer, not a Hotfix library.
INSTALLER_PACKAGES = ("pip", "setuptools", "wheel")


def repo_root():
    """Return the absolute Path to the hotfix monorepo root."""
    return Path(__file__).resolve().parent.parent


def _libraries():
    """Import the pin helpers from the coder source tree."""
    src = str(repo_root() / "packages" / "hotfix-coder" / "src")
    if src not in sys.path:
        sys.path.insert(0, src)
    from hotfix_coder import libraries

    return libraries


def declared_pins(root):
    """Return the exact pins declared by the five live packages.

    ``runtime`` maps each third-party library to its version. ``build`` maps
    each build requirement. ``problems`` names any requirement that is not an
    exact pin, any library pinned at two versions, and any Hotfix package pin
    that does not match that package's own version.
    """
    libraries = _libraries()
    root = Path(root)
    runtime = {}
    build = {}
    problems = []
    versions = {}
    for package in PACKAGES:
        path = root / "packages" / package / "pyproject.toml"
        with open(path, "rb") as handle:
            data = tomllib.load(handle)
        project = data.get("project") or {}
        versions[libraries.normalize_name(project.get("name") or package)] = str(project.get("version") or "")
        requirements = list(project.get("dependencies") or [])
        extras = project.get("optional-dependencies") or {}
        for extra_lines in extras.values():
            requirements.extend(extra_lines or [])
        for requirement in requirements:
            parsed = libraries.parse_pin(requirement)
            if parsed is None:
                problems.append("%s is not an exact pin: %s" % (package, requirement))
                continue
            name, version = parsed
            if name.startswith("hotfix-"):
                continue
            previous = runtime.get(name)
            if previous and previous != version:
                problems.append("%s is pinned at both %s and %s." % (name, previous, version))
            runtime[name] = version
        for requirement in (data.get("build-system") or {}).get("requires") or []:
            parsed = libraries.parse_pin(requirement)
            if parsed is None:
                problems.append("%s build requirement is not an exact pin: %s" % (package, requirement))
                continue
            build[parsed[0]] = parsed[1]

    for package in PACKAGES:
        path = root / "packages" / package / "pyproject.toml"
        with open(path, "rb") as handle:
            data = tomllib.load(handle)
        project = data.get("project") or {}
        requirements = list(project.get("dependencies") or [])
        extras = project.get("optional-dependencies") or {}
        for extra_lines in extras.values():
            requirements.extend(extra_lines or [])
        for requirement in requirements:
            parsed = libraries.parse_pin(requirement)
            if parsed is None:
                continue
            name, version = parsed
            if not name.startswith("hotfix-"):
                continue
            expected = versions.get(name)
            if expected and version != expected:
                problems.append(
                    "%s pins %s==%s, but that package is version %s." % (package, name, version, expected)
                )
    return {"runtime": runtime, "build": build, "problems": problems}


def build_env(requirements, venv_dir, find_links="", cwd=None):
    """Create a Python 3.12 environment, install ``requirements``, and return its Python."""
    uv_bin = shutil.which("uv")
    if not uv_bin:
        raise RuntimeError("uv executable not found on PATH.")
    libraries = _libraries()
    venv_dir = Path(venv_dir)
    subprocess.run(
        [uv_bin, "venv", "--python", libraries.TESTED_PYTHON, str(venv_dir)],
        check=True,
        capture_output=True,
        text=True,
        timeout=120,
    )
    venv_python = venv_dir / "bin" / "python"
    command = [uv_bin, "pip", "install", "--python", str(venv_python)]
    if find_links:
        command.extend(["--find-links", str(find_links)])
    command.extend(list(requirements))
    completed = subprocess.run(
        command,
        cwd=str(cwd) if cwd else None,
        capture_output=True,
        text=True,
        timeout=300,
    )
    if completed.returncode != 0:
        raise RuntimeError("Could not install %s:\n%s\n%s" % (requirements, completed.stdout, completed.stderr))
    return venv_python


def resolved_versions(venv_python):
    """Return ``{name: version}`` for every distribution installed in ``venv_python``."""
    script = (
        "import json\n"
        "from importlib.metadata import distributions\n"
        "rows = {}\n"
        "for dist in distributions():\n"
        "    name = dist.metadata['Name']\n"
        "    if name:\n"
        "        rows[name] = dist.version\n"
        "print(json.dumps(rows))\n"
    )
    completed = subprocess.run(
        [str(venv_python), "-c", script],
        check=True,
        capture_output=True,
        text=True,
        timeout=30,
    )
    raw = json.loads(completed.stdout)
    libraries = _libraries()
    resolved = {}
    for name, version in raw.items():
        resolved[libraries.normalize_name(name)] = version
    return resolved


def env_problems(declared, resolved, hotfix_version=""):
    """Return the ways an installed set differs from the declared pins.

    ``declared`` is the dict from ``declared_pins``. When ``hotfix_version`` is
    given, every installed Hotfix package must be at that version.
    """
    problems = []
    runtime = declared.get("runtime") or {}
    installed_runtime = {}
    for name, version in (resolved or {}).items():
        if name.startswith("hotfix-"):
            if hotfix_version and version != hotfix_version:
                problems.append("%s is %s, expected %s." % (name, version, hotfix_version))
            continue
        if name in INSTALLER_PACKAGES:
            continue
        installed_runtime[name] = version
    for name, version in sorted(runtime.items()):
        installed = installed_runtime.get(name)
        if installed is None:
            problems.append("%s==%s is pinned but not installed." % (name, version))
        elif installed != version:
            problems.append("%s is %s, expected %s." % (name, installed, version))
    for name, version in sorted(installed_runtime.items()):
        if name not in runtime:
            problems.append("%s==%s is installed but not pinned." % (name, version))
    if hotfix_version:
        for package in PACKAGES:
            if package not in (resolved or {}):
                problems.append("%s is not installed." % package)
    return problems


def main(argv=None):
    """Build an environment from the five source folders and compare it with the pins."""
    parser = argparse.ArgumentParser(description="Compare a fresh install with the Hotfix pins.")
    parser.parse_args(argv)
    root = repo_root()
    declared = declared_pins(root)
    if declared["problems"]:
        for problem in declared["problems"]:
            sys.stderr.write("%s\n" % problem)
        return 1
    with tempfile.TemporaryDirectory(prefix="hotfix-deps-") as tmp:
        venv_python = build_env(
            ["./packages/%s" % package for package in PACKAGES],
            Path(tmp) / "venv",
            cwd=root,
        )
        resolved = resolved_versions(venv_python)
        problems = env_problems(declared, resolved)
    if problems:
        for problem in problems:
            sys.stderr.write("%s\n" % problem)
        return 1
    print("The fresh environment matches the pins.")
    for name in sorted(declared["runtime"]):
        print("  %s==%s" % (name, declared["runtime"][name]))
    return 0


if __name__ == "__main__":
    sys.exit(main())
