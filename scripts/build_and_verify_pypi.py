"""Build, inspect, and smoke-verify PyPI sdist and wheel artifacts for the Hotfix monorepo.

Builds all five packages in topological dependency order:
  1. hotfix-harness  (pure Python engine on thoughtflow + numpy)
  2. hotfix-lite     (lean single-generation harness)
  3. hotfix-studio   (browser IDE and multi-harness arena, CLI: hotfix-studio, hotfix studio)
  4. hotfix-server   (opt-in background server, standard library only)
  5. hotfix-coder    (terminal TUI/REPL client, CLI: hotfix, hfx)

When --version-override (such as 0.0.1a0 for PyPI namespace reservation) is supplied,
this script stages a clean temporary copy of the workspace and rewrites package versions
and intra-monorepo minimum version pins there so tracked git files are never modified.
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
import zipfile


PACKAGE_SPECS = [
    {
        "dir_name": "hotfix-harness",
        "dist_prefix": "hotfix_harness",
        "import_name": "hotfix_harness",
        "required_wheel_members": [
            "hotfix_harness/__init__.py",
            "hotfix_harness/data/models.json",
            "hotfix_harness/prompt/roles/strategist_interactive.md",
            "hotfix_harness/rpc/rpc_server.py",
        ],
    },
    {
        "dir_name": "hotfix-coder",
        "dist_prefix": "hotfix_coder",
        "import_name": "hotfix_coder",
        "required_wheel_members": [
            "hotfix_coder/__init__.py",
            "hotfix_coder/cli.py",
            "hotfix_coder/interface.py",
            "hotfix_coder/themes.py",
        ],
    },
    {
        "dir_name": "hotfix-studio",
        "dist_prefix": "hotfix_studio",
        "import_name": "hotfix_studio",
        "required_wheel_members": [
            "hotfix_studio/__init__.py",
            "hotfix_studio/cli.py",
            "hotfix_studio/gateway.py",
            "hotfix_studio/web/index.html",
            "hotfix_studio/web/reducer.js",
        ],
    },
    {
        "dir_name": "hotfix-lite",
        "dist_prefix": "hotfix_lite",
        "import_name": "hotfix_lite",
        "required_wheel_members": [
            "hotfix_lite/__init__.py",
            "hotfix_lite/handler.py",
        ],
    },
    {
        "dir_name": "hotfix-server",
        "dist_prefix": "hotfix_server",
        "import_name": "hotfix_server",
        "required_wheel_members": [
            "hotfix_server/__init__.py",
            "hotfix_server/core.py",
            "hotfix_server/keeper.py",
        ],
    },
]

FORBIDDEN_CONTENT_PATTERNS = (
    "/Users/" + "jar",
    "AI-" + "EMPIRE",
    "taile" + "0825f",
)

FORBIDDEN_MEMBER_FILENAMES = (".env", "secrets.json")


def repo_root():
    """Return the absolute Path to the hotfix monorepo root."""
    return Path(__file__).resolve().parent.parent


def _workspace_version(root):
    """Return the hotfix-coder version from its pyproject."""
    text = (Path(root) / "packages" / "hotfix-coder" / "pyproject.toml").read_text(encoding="utf-8")
    match = re.search(r'(?m)^version\s*=\s*"([^"]+)"', text)
    if not match:
        raise RuntimeError("Could not read the hotfix-coder version.")
    return match.group(1)


def _copy_workspace_to_staging(src_root, dst_root):
    """Copy workspace packages and metadata to a clean staging directory.

    The repo-root ``generations/`` tree is frozen history. Wheel staging does
    not need those folders: the coder wheel only ships the already-packed
    ``.tar.gz`` bundles under ``packages/hotfix-coder/src/hotfix_coder/generations/``.
    """
    ignored_names = shutil.ignore_patterns(
        ".git",
        ".venv",
        "dist",
        "build",
        "__pycache__",
        "*.pyc",
        "*.egg-info",
        ".pytest_cache",
        ".ruff_cache",
        ".DS_Store",
        ".hotfix",
    )
    src_root = Path(src_root)

    def ignore_fn(directory, names):
        skipped = set(ignored_names(directory, names))
        if Path(directory).resolve() == src_root.resolve() and "generations" in names:
            skipped.add("generations")
        return skipped

    shutil.copytree(src_root, dst_root, ignore=ignore_fn, dirs_exist_ok=True)
    license_src = src_root / "LICENSE"
    if license_src.is_file():
        for spec in PACKAGE_SPECS:
            pkg_dir = dst_root / "packages" / spec["dir_name"]
            target_license = pkg_dir / "LICENSE"
            if not target_license.exists():
                shutil.copy2(license_src, target_license)


def _apply_version_override(staged_root, version_str):
    """Rewrite package versions and intra-workspace version pins inside staged_root."""
    for spec in PACKAGE_SPECS:
        pkg_dir = staged_root / "packages" / spec["dir_name"]
        pyproject_path = pkg_dir / "pyproject.toml"
        text = pyproject_path.read_text(encoding="utf-8")
        text = re.sub(
            r'(?m)^version\s*=\s*"[^"]+"',
            'version = "%s"' % version_str,
            text,
            count=1,
        )
        text = re.sub(
            r"(hotfix-(?:harness|studio|lite|server)(?:\[[^\]]*\])?==)[0-9A-Za-z._-]+",
            r"\g<1>%s" % version_str,
            text,
        )
        pyproject_path.write_text(text, encoding="utf-8")

        init_path = pkg_dir / "src" / spec["import_name"] / "__init__.py"
        if init_path.is_file():
            init_text = init_path.read_text(encoding="utf-8")
            init_text = re.sub(
                r'__version__\s*=\s*"[^"]+"',
                '__version__ = "%s"' % version_str,
                init_text,
            )
            init_path.write_text(init_text, encoding="utf-8")


def _run_uv_build(staged_root, out_dir):
    """Run uv build --sdist --wheel for each package into out_dir."""
    uv_bin = shutil.which("uv")
    if not uv_bin:
        raise RuntimeError("uv executable not found on PATH.")
    out_dir.mkdir(parents=True, exist_ok=True)
    for existing in out_dir.iterdir():
        if existing.is_file() and (existing.name.endswith(".whl") or existing.name.endswith(".tar.gz")):
            existing.unlink()

    built_files = []
    for spec in PACKAGE_SPECS:
        pkg_dir = staged_root / "packages" / spec["dir_name"]
        cmd = [
            uv_bin,
            "build",
            "--package",
            spec["dir_name"],
            "--sdist",
            "--wheel",
            "--out-dir",
            str(out_dir),
        ]
        completed = subprocess.run(
            cmd,
            cwd=str(staged_root),
            capture_output=True,
            text=True,
            timeout=120,
        )
        if completed.returncode != 0:
            # Fallback to building directly inside package folder if workspace flags vary by uv version.
            fallback_cmd = [
                uv_bin,
                "build",
                "--sdist",
                "--wheel",
                "--out-dir",
                str(out_dir),
            ]
            completed = subprocess.run(
                fallback_cmd,
                cwd=str(pkg_dir),
                capture_output=True,
                text=True,
                timeout=120,
            )
            if completed.returncode != 0:
                raise RuntimeError(
                    "uv build failed for %s:\n%s\n%s"
                    % (spec["dir_name"], completed.stdout, completed.stderr)
                )

    for item in sorted(out_dir.iterdir()):
        if item.is_file() and (item.name.endswith(".whl") or item.name.endswith(".tar.gz")):
            built_files.append(item)
    return built_files


def _audit_wheel(wheel_path, spec):
    """Inspect one .whl archive for required runtime files, zero test leaks, and zero secrets."""
    problems = []
    with zipfile.ZipFile(wheel_path, "r") as zf:
        names = zf.namelist()
        for req in spec["required_wheel_members"]:
            if req not in names:
                problems.append("Missing required member %s in %s" % (req, wheel_path.name))
        for member in names:
            if member.startswith("tests/") or "/tests/" in member:
                problems.append("Test file leaked into wheel %s: %s" % (wheel_path.name, member))
            if os.path.basename(member) in FORBIDDEN_MEMBER_FILENAMES:
                problems.append("Secret file leaked in %s: %s" % (wheel_path.name, member))
            if member.endswith((".py", ".md", ".json", ".toml", ".js", ".html", ".css", "METADATA")):
                raw = zf.read(member).decode("utf-8", errors="ignore")
                for forbidden in FORBIDDEN_CONTENT_PATTERNS:
                    if forbidden in raw:
                        problems.append(
                            "Forbidden token %r found inside %s:%s"
                            % (forbidden, wheel_path.name, member)
                        )
    return problems


def _audit_sdist(sdist_path):
    """Inspect one .tar.gz sdist archive for clean metadata and zero leaked secrets."""
    problems = []
    with tarfile.open(sdist_path, "r:gz") as tf:
        members = tf.getmembers()
        names = [m.name for m in members]
        if not any(n.endswith("/PKG-INFO") for n in names):
            problems.append("Missing PKG-INFO in %s" % sdist_path.name)
        if not any(n.endswith("/LICENSE") for n in names):
            problems.append("Missing LICENSE in %s" % sdist_path.name)
        if not any(n.endswith("/CHANGELOG.md") for n in names):
            problems.append("Missing CHANGELOG.md in %s" % sdist_path.name)
        for m in members:
            if not m.isfile():
                continue
            base = os.path.basename(m.name)
            if base in FORBIDDEN_MEMBER_FILENAMES:
                problems.append("Secret file leaked in %s: %s" % (sdist_path.name, m.name))
            if m.name.endswith((".py", ".md", ".json", ".toml", ".js", ".html", ".css", "PKG-INFO")):
                extracted = tf.extractfile(m)
                if extracted is None:
                    continue
                raw = extracted.read().decode("utf-8", errors="ignore")
                for forbidden in FORBIDDEN_CONTENT_PATTERNS:
                    if forbidden in raw:
                        problems.append(
                            "Forbidden token %r found inside %s:%s"
                            % (forbidden, sdist_path.name, m.name)
                        )
    return problems


def _smoke_verify_wheels(out_dir, version):
    """Install the built wheels into a fresh Python 3.12 environment and run the CLIs.

    The install resolves libraries the way a new user's installer does. The
    installed set must match the pins, and every Hotfix package must be
    ``version``.
    """
    import dependency_env

    root = repo_root()
    declared = dependency_env.declared_pins(root)
    if declared["problems"]:
        raise RuntimeError("Pins are not exact:\n%s" % "\n".join(declared["problems"]))
    with tempfile.TemporaryDirectory(prefix="hotfix_wheel_smoke_") as tmp_dir:
        tmp_path = Path(tmp_dir)
        venv_python = dependency_env.build_env(
            ["hotfix-coder==%s" % version],
            tmp_path / "venv",
            find_links=str(out_dir),
        )
        resolved = dependency_env.resolved_versions(venv_python)
        problems = dependency_env.env_problems(declared, resolved, hotfix_version=version)
        if problems:
            raise RuntimeError("Wheel install does not match the pins:\n%s" % "\n".join(problems))
        venv_dir = tmp_path / "venv"
        checks = [
            [str(venv_dir / "bin" / "hotfix-harness"), "--self-check", "--bare"],
            [str(venv_dir / "bin" / "hotfix"), "--self-check", "--bare"],
            [str(venv_dir / "bin" / "hfx"), "--self-check", "--bare"],
            [str(venv_dir / "bin" / "hotfix-studio"), "--self-check"],
            [str(venv_dir / "bin" / "hotfix"), "studio", "--self-check"],
            [str(venv_dir / "bin" / "hotfix"), "server", "status"],
        ]
        results = {}
        clean_home = tmp_path / "home"
        clean_home.mkdir(parents=True, exist_ok=True)
        env = dict(os.environ)
        env["HOTFIX_HOME"] = str(clean_home)
        for cmd in checks:
            proc = subprocess.run(
                cmd,
                cwd=str(tmp_path),
                env=env,
                capture_output=True,
                text=True,
                timeout=30,
            )
            label = " ".join(Path(cmd[0]).name if idx == 0 else part for idx, part in enumerate(cmd))
            if proc.returncode != 0:
                raise RuntimeError(
                    "Smoke check failed for %r (exit %d):\nstdout: %s\nstderr: %s"
                    % (label, proc.returncode, proc.stdout, proc.stderr)
                )
            results[label] = proc.stdout.strip()
        return results


def main(argv=None):
    """CLI entrypoint for building, auditing, and smoke-testing all five Hotfix PyPI packages."""
    parser = argparse.ArgumentParser(
        description="Build and verify hotfix-harness, hotfix-coder, hotfix-studio, hotfix-lite, and hotfix-server distributions."
    )
    parser.add_argument(
        "--version-override",
        default="",
        help="Optional PEP 440 version (e.g. 0.0.1a0 for PyPI namespace reservation).",
    )
    parser.add_argument(
        "--out-dir",
        default="",
        help="Output directory for built .whl and .tar.gz artifacts (defaults to dist/<version>).",
    )
    parser.add_argument(
        "--base-python",
        default="",
        help="Accepted for older callers. The wheel smoke builds its own Python 3.12 environment.",
    )
    parser.add_argument(
        "--publish",
        action="store_true",
        help="Publish verified distributions to PyPI via uv publish (requires UV_PUBLISH_TOKEN).",
    )
    args = parser.parse_args(argv)

    root = repo_root()
    version_label = args.version_override.strip() or "workspace"
    out_dir = Path(args.out_dir).expanduser().resolve() if args.out_dir else (root / "dist" / version_label)

    with tempfile.TemporaryDirectory(prefix="hotfix_stage_") as stage_tmp:
        staged_root = Path(stage_tmp) / "hotfix"
        _copy_workspace_to_staging(root, staged_root)
        if args.version_override.strip():
            _apply_version_override(staged_root, args.version_override.strip())
        built_files = _run_uv_build(staged_root, out_dir)

    wheels = [p for p in built_files if p.name.endswith(".whl")]
    sdists = [p for p in built_files if p.name.endswith(".tar.gz")]
    expected = len(PACKAGE_SPECS)
    if len(wheels) != expected or len(sdists) != expected:
        raise RuntimeError(
            "Expected %d wheels and %d sdists, got %d wheels and %d sdists: %s"
            % (expected, expected, len(wheels), len(sdists), [p.name for p in built_files])
        )

    audit_errors = []
    for spec in PACKAGE_SPECS:
        matching_wheels = [w for w in wheels if w.name.startswith(spec["dist_prefix"] + "-")]
        if len(matching_wheels) != 1:
            audit_errors.append("Expected 1 wheel for %s, found %r" % (spec["dir_name"], matching_wheels))
            continue
        audit_errors.extend(_audit_wheel(matching_wheels[0], spec))

    for sdist in sdists:
        audit_errors.extend(_audit_sdist(sdist))

    if audit_errors:
        sys.stderr.write("Artifact audit FAILED:\n")
        for err in audit_errors:
            sys.stderr.write("  - %s\n" % err)
        return 1

    smoke_summary = {}
    smoke_version = args.version_override.strip() or _workspace_version(root)
    smoke_summary = _smoke_verify_wheels(out_dir, smoke_version)

    summary = {
        "ok": True,
        "version_override": args.version_override.strip() or None,
        "out_dir": str(out_dir),
        "artifacts": [p.name for p in built_files],
        "smoke_checks_passed": sorted(smoke_summary.keys()),
        "publish_command": 'UV_PUBLISH_TOKEN="pypi-..." uv publish "%s"/*' % out_dir,
    }
    print(json.dumps(summary, indent=2))

    if args.publish:
        if not os.environ.get("UV_PUBLISH_TOKEN"):
            sys.stderr.write("Refusing --publish: UV_PUBLISH_TOKEN is not set in environment.\n")
            return 2
        uv_bin = shutil.which("uv")
        pub_cmd = [uv_bin, "publish"] + [str(p) for p in built_files]
        subprocess.run(pub_cmd, check=True, timeout=180)
    return 0


if __name__ == "__main__":
    sys.exit(main())
