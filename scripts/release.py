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
a hatch artifact). Installed Hotfix unpacks a bundle into its own folder the first time
someone pins that generation. With `--tag`, each bundled generation is also tagged
`gen/<id>/v<version>` on the release commit.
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

import build_and_verify_pypi as builder


FORBIDDEN_TOKENS = (
    "/Users/" + "jar",
    "AI-" + "EMPIRE",
    "taile" + "0825f",
)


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
    """Synchronize `new_version` across all three `pyproject.toml` and `__init__.py` files."""
    builder._apply_version_override(root, new_version)
    version_json = root / "site" / "version.json"
    if version_json.is_file():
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
                for tok in FORBIDDEN_TOKENS:
                    if tok in txt:
                        problems.append("Forbidden token %r in %s" % (tok, rel))
    return problems


def run_all_unit_tests(root, python_bin):
    """Run `unittest discover` across `hotfix-harness`, `hotfix-coder`, and `hotfix-studio`."""
    results = {}
    src_paths = [
        str(root / "packages" / "hotfix-harness" / "src"),
        str(root / "packages" / "hotfix-coder" / "src"),
        str(root / "packages" / "hotfix-studio" / "src"),
    ]
    env = dict(os.environ)
    existing_pp = env.get("PYTHONPATH", "")
    env["PYTHONPATH"] = os.pathsep.join(src_paths + ([existing_pp] if existing_pp else []))
    for pkg_name in ("hotfix-harness", "hotfix-coder", "hotfix-studio"):
        pkg_dir = root / "packages" / pkg_name
        proc = subprocess.run(
            [str(python_bin), "-m", "unittest", "discover", "-s", "tests", "-p", "test_*.py"],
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
    return results


def _git(root, *args):
    """Run one git command in ``root`` and return stripped stdout (raises on failure)."""
    proc = subprocess.run(["git", "-C", str(root)] + list(args), capture_output=True, text=True, check=True)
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


def build_generation_bundles(root, version_str, python_bin, run_tests=False):
    """Pack every registered generation that is not this install; return one row per bundle.

    The installed generation is ``HARNESS_ID`` on this checkout, which can differ
    from the registry default. Each other registry row is packed from
    ``generations/<id>/``. Refuses (raises ``RuntimeError``) when that folder is missing, when
    its bytes no longer match ``GENERATION.json``, when the tree declares a
    different ``HARNESS_ID``, or when its tree holds a forbidden personal token.
    A frozen generation keeps the version it was frozen with, so the release
    version is not required to match. The live tree's suites are the release
    tests. A frozen folder's own suites stay with that snapshot: they cannot be
    edited later, and some of them still pin the package version or the timeout
    the generation shipped with. ``run_tests`` can still run those suites on a
    temporary copy when a caller asks. Old bundles are removed first so a
    generation dropped from the registry never ships by accident.

    Each row: ``{"id", "commit", "tests", "path"}``.
    """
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
        # generation, including the product default when it is not this tree,
        # ships as a bundle packed from its frozen folder.
        if gen_id == installed_id:
            continue
        doc, folder = _read_frozen_generation(root, gen_id)
        source = doc.get("source") or {}
        commit = str(source.get("commit") or release_commit)
        rows.append(
            _test_and_pack_generation(
                folder, gen_id, commit, version_str, python_bin, run_tests, out_dir
            )
        )
    return rows


def _skip_caches(info):
    """Leave bytecode and test caches the suite run wrote out of a bundle."""
    parts = info.name.split("/")
    if "__pycache__" in parts or ".pytest_cache" in parts or info.name.endswith(".pyc"):
        return None
    return info


def _test_and_pack_generation(tree, gen_id, commit, version_str, python_bin, run_tests, out_dir):
    """Check one frozen generation folder's identity and tokens, and write its bundle row.

    The committed folder is never written. When ``run_tests`` is true, suites
    run on a temporary copy. ``generation.json`` is staged beside the bundle
    rather than inside the folder.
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

    test_counts = {}
    if run_tests:
        # Suites write bytecode and may assume a full checkout. Run them on a
        # copy so the hash-verified folder stays byte-identical.
        with tempfile.TemporaryDirectory(prefix="hotfix-bundle-") as tmp:
            work = Path(tmp) / "tree"
            shutil.copytree(tree, work)
            test_counts = run_all_unit_tests(work, python_bin)

    metadata = {
        "id": gen_id,
        "release": version_str,
        "git_ref": "generations/%s" % gen_id,
        "git_commit": commit,
    }
    bundle_path = out_dir / ("%s.tar.gz" % gen_id)
    with tempfile.TemporaryDirectory(prefix="hotfix-bundle-meta-") as tmp:
        meta_path = Path(tmp) / "generation.json"
        meta_path.write_text(json.dumps(metadata, indent=2) + "\n", encoding="utf-8")
        with tarfile.open(bundle_path, "w:gz") as tar:
            tar.add(meta_path, arcname="generation.json")
            for member in BUNDLE_MEMBERS:
                member_path = tree / member
                if member_path.exists():
                    tar.add(member_path, arcname=member, filter=_skip_caches)
    return {"id": gen_id, "commit": commit, "tests": test_counts, "path": str(bundle_path)}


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
    proc = subprocess.run(cmd, env=env, capture_output=True, text=True)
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
    ).stdout.strip()
    if not existing:
        subprocess.run(
            ["git", "-C", str(root), "tag", "-a", tag_name, "-m", "Hotfix %s" % tag_name],
            check=True,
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
            "Release %s of hotfix-harness, hotfix-coder, and hotfix-studio. See CHANGELOG.md for details." % tag_name,
        ] + assets
        subprocess.run(cmd, cwd=str(root), check=True)
    return tag_name


def main(argv=None):
    """CLI entrypoint for `scripts/release.py`."""
    parser = argparse.ArgumentParser(
        description="Zero-YAML release verification and publishing driver for jrolf/hotfix."
    )
    parser.add_argument("--set-version", default="", help="Synchronize a new PEP 440 version across all 3 packages.")
    parser.add_argument("--skip-tests", action="store_true", help="Skip full unittest suite when re-verifying built wheels.")
    parser.add_argument("--out-dir", default="", help="Output directory for built distributions.")
    parser.add_argument("--base-python", default="", help="Python interpreter used for tests and offline wheel smoke checks.")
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
    python_bin = Path(os.path.abspath(os.path.expanduser(args.base_python))) if args.base_python else Path(sys.executable)

    if args.set_version.strip():
        set_workspace_version(root, args.set_version.strip())

    active_version = "0.0.1a0" if args.reserve_pypi else read_workspace_version(root)
    sanitization_issues = run_sanitization_audit(root)
    changelog_issues = check_changelogs_for_version(root, active_version)
    gate_issues = sanitization_issues + changelog_issues
    if gate_issues:
        sys.stderr.write("Pre-release gate FAILED:\n")
        for item in gate_issues:
            sys.stderr.write("  - %s\n" % item)
        return 1

    test_counts = {}
    if not args.skip_tests:
        test_counts = run_all_unit_tests(root, python_bin)

    bundles = []
    if args.skip_generations:
        if args.publish or args.testpypi:
            sys.stderr.write("Refusing to publish without generation bundles (--skip-generations).\n")
            return 1
    elif not args.reserve_pypi:
        # Live-tree suites already ran above. Frozen folders are hash-verified
        # snapshots, so packing them does not re-run tests that cannot be edited.
        bundles = build_generation_bundles(root, active_version, python_bin, run_tests=False)

    default_subdir = "reservation-0.0.1a0" if args.reserve_pypi else ("release-%s" % active_version)
    out_dir = (
        Path(args.out_dir).expanduser().resolve()
        if args.out_dir
        else (root / "dist" / default_subdir)
    )

    build_argv = ["--out-dir", str(out_dir), "--base-python", str(python_bin)]
    if args.reserve_pypi:
        build_argv.extend(["--version-override", "0.0.1a0"])
    rc = builder.main(build_argv)
    if rc != 0:
        return rc

    published = []
    if args.reserve_pypi or args.publish or args.testpypi:
        token = _resolve_publish_token(args.dotenv or None)
        if not token:
            sys.stderr.write(
                "PyPI token not found in UV_PUBLISH_TOKEN / PYPI_API_TOKEN or .env. "
                "Artifacts are verified at %s\n" % out_dir
            )
            return 2
        published = _publish_distributions(out_dir, token, testpypi=bool(args.testpypi))

    if args.homebrew_tap_dir.strip():
        import update_homebrew_formula

        formula_path = update_homebrew_formula.write_formula(args.homebrew_tap_dir.strip(), active_version)
        print("Updated Homebrew formula: %s" % formula_path)

    created_tag = None
    if args.tag or args.github_release:
        created_tag = _create_git_tag_and_github_release(
            root,
            active_version,
            out_dir,
            create_gh_release=bool(args.github_release),
        )
        generation_tags = _tag_generation_commits(root, active_version, bundles)
    else:
        generation_tags = []

    report = {
        "ok": True,
        "version": active_version,
        "test_counts": test_counts,
        "out_dir": str(out_dir),
        "published_files": published,
        "git_tag": created_tag,
        "generation_bundles": bundles,
        "generation_tags": generation_tags,
    }
    print(json.dumps(report, indent=2))
    return 0


if __name__ == "__main__":
    sys.exit(main())
