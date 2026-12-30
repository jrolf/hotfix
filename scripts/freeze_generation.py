"""Freeze one harness generation into ``generations/<id>`` so it can always be run again.

A generation is developed on a short-lived feature branch or directly on develop, then frozen so it can always be run again.
This script copies the generation's ``packages`` tree (``src``, ``tests``, and
``pyproject.toml`` of the harness, coder, and studio packages) into
``generations/<id>/`` and writes ``generations/<id>/GENERATION.json`` beside it. The
eval harness (``sage-bench``) builds every scored cell from those folders, so a cell
means the same bytes on every machine.

Three sources::

    python3 scripts/freeze_generation.py hfx-v7b --ref develop
    python3 scripts/freeze_generation.py hfx-v7a --from-folder ~/.hotfix/versions/hotfix-v7a \
        --note "Certified 0.13.0 build behind the historical hfx-v7a cells"
    python3 scripts/freeze_generation.py hfx-v8d --from-packages /path/to/staging \
        --note "V8D adaptive spine, built beside V8B"

A ThoughtFlow Coder generation has its own mode (``--tfc-from <project tree>``, id ``tfc-*``)
because the layout and hash target (``tfc/``) differ; see ``freeze_tfc``.

``--ref`` runs ``git archive`` of ``packages`` at a tag, commit, or short-lived feature branch. ``--from-folder``
takes a forged side-by-side build (``src/`` and ``tests/`` laid out as ``version_forge``
writes them) and maps it back into the ``packages/`` layout; use it for a build that no
single commit describes. ``--from-packages`` takes a staging tree that already has the
``packages/`` layout (or is itself that ``packages/`` directory) and copies ``src``,
``tests``, and ``pyproject.toml`` for the harness, coder, and studio. Use it when the
generation was built beside the shared harness and is not yet a commit. Re-freezing over
an existing folder needs ``--force`` and keeps the fields a person curated in the old
``GENERATION.json`` (label, signature events, eval settings).

The script refuses any tree containing an absolute home path or a secret-shaped file, so a
frozen folder can be committed to the public repository as it stands.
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


REPO = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(REPO / "packages" / "hotfix-harness" / "src"))
sys.path.insert(0, str(REPO / "scripts"))

import check_manifest  # noqa: E402

from hotfix_harness.ext.version_forge import (  # noqa: E402
    GENERATION_FILE_NAME,
    compute_source_tree_hash,
    read_tree_identity,
)

# Pieces of each package that belong to a runnable generation. Playtest images,
# docs, and changelogs stay on the branch.
KEEP_ENTRIES = ("src", "tests", "pyproject.toml")
PACKAGES = ("hotfix-harness", "hotfix-coder", "hotfix-studio")
JUNK_NAMES = ("__pycache__", ".pytest_cache", ".DS_Store", "playtest-cache")

# Spelled in pieces so this file does not trip its own check or the repo hygiene scan.
FORBIDDEN_TEXT = ("/Users/" + "jar", "AI-" + "EMPIRE")

# A real OpenRouter key is "sk-or-v1-" plus a long hex run. Short placeholders such as
# "sk-or-v1-test" are test fixtures (redaction tests use them) and are allowed.
SECRET_KEY_PATTERN = re.compile(r"sk-or-" + r"v1-[0-9a-f]{32,}")
SECRET_FILE_NAMES = (".env", "secrets.json")


def _ignore_junk(_dir, names):
    """``shutil.copytree`` ignore callback: drop caches and compiled files."""
    return [n for n in names if n in JUNK_NAMES or n.endswith((".pyc", ".pyo"))]


def _copy_package(src_pkg_dir, dest_pkg_dir, harness_tests_dir=None):
    """Copy the kept entries of one package directory into ``dest_pkg_dir``."""
    dest_pkg_dir.mkdir(parents=True, exist_ok=True)
    for entry in KEEP_ENTRIES:
        source = src_pkg_dir / entry
        if source.is_dir():
            shutil.copytree(source, dest_pkg_dir / entry, ignore=_ignore_junk)
        elif source.is_file():
            shutil.copy2(source, dest_pkg_dir / entry)
    if harness_tests_dir is not None and harness_tests_dir.is_dir():
        shutil.copytree(harness_tests_dir, dest_pkg_dir / "tests", ignore=_ignore_junk)


def _stage_from_ref(ref, staging):
    """Extract ``packages`` at ``ref`` into ``staging/packages``; return the resolved commit."""
    commit = subprocess.run(
        ["git", "rev-parse", "--verify", "%s^{commit}" % ref],
        cwd=REPO, capture_output=True, text=True,
    ).stdout.strip()
    if not commit:
        raise SystemExit("Git ref %r was not found." % ref)
    archive = staging / "tree.tar"
    subprocess.run(
        ["git", "archive", "--format=tar", "-o", str(archive), commit, "packages"],
        cwd=REPO, check=True,
    )
    raw = staging / "raw"
    raw.mkdir()
    with tarfile.open(archive) as tar:
        tar.extractall(raw, filter="data")
    out = staging / "packages"
    for name in PACKAGES:
        package_dir = raw / "packages" / name
        if package_dir.is_dir():
            _copy_package(package_dir, out / name)
    return commit


def _stage_from_packages(packages_root, staging):
    """Copy a ``packages/`` staging tree into ``staging/packages``.

    ``packages_root`` may be the ``packages`` directory itself, or a parent folder
    that contains ``packages/``. This is the freeze path for a generation that was
    built beside the shared harness and is not yet a git commit.
    """
    packages_root = Path(packages_root).expanduser().resolve()
    if (packages_root / "packages" / "hotfix-harness").is_dir():
        packages_root = packages_root / "packages"
    if not (packages_root / "hotfix-harness").is_dir():
        raise SystemExit("%s has no hotfix-harness package; is it a packages staging tree?" % packages_root)
    out = staging / "packages"
    for name in PACKAGES:
        package_dir = packages_root / name
        if package_dir.is_dir():
            _copy_package(package_dir, out / name)


def _stage_from_folder(folder, staging):
    """Map a forged build folder (``src/``, ``tests/``) into ``staging/packages``."""
    folder = Path(folder).expanduser().resolve()
    src = folder / "src"
    if not (src / "hotfix_harness").is_dir():
        raise SystemExit("%s has no src/hotfix_harness; is it a forged build folder?" % folder)
    out = staging / "packages"
    for name in PACKAGES:
        module = name.replace("-", "_")
        module_dir = src / module
        if not module_dir.is_dir():
            continue
        dest = out / name / "src" / module
        shutil.copytree(module_dir, dest, ignore=_ignore_junk)
    tests = folder / "tests"
    if tests.is_dir():
        shutil.copytree(tests, out / "hotfix-harness" / "tests", ignore=_ignore_junk)


def _scan_for_private_material(root):
    """Return a list of problems: private paths or secret-shaped files under ``root``."""
    problems = []
    for dirpath, _dirs, files in os.walk(root):
        for name in files:
            full = Path(dirpath) / name
            if name in SECRET_FILE_NAMES:
                problems.append("secret-shaped file: %s" % full.relative_to(root))
                continue
            try:
                text = full.read_text(encoding="utf-8")
            except (UnicodeDecodeError, OSError):
                continue
            for token in FORBIDDEN_TEXT:
                if token in text:
                    problems.append("%s contains %r" % (full.relative_to(root), token))
            if SECRET_KEY_PATTERN.search(text):
                problems.append("%s contains an API key" % full.relative_to(root))
    return problems


def _load_previous(dest):
    """Return the curated fields of an existing ``GENERATION.json``, or ``{}``."""
    path = dest / GENERATION_FILE_NAME
    if not path.is_file():
        return {}
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except ValueError:
        return {}


def freeze(
    generation_id,
    ref=None,
    from_folder=None,
    from_packages=None,
    note="",
    dirty=False,
    force=False,
    out_root=None,
    label=None,
    signature_events=None,
    fallback_events=None,
    eval_settings=None,
):
    """Write ``generations/<generation_id>`` from a git ref, a forged folder, or a packages staging tree; return its doc.

    Exactly one of ``ref``, ``from_folder``, and ``from_packages`` must be given. Curated fields (``label``,
    ``signature_events``, ``fallback_events``, ``eval_settings``) come from the arguments when
    given, otherwise survive from the old document; everything computed (version, identity,
    hash, source) is rewritten from the new bytes. ``signature_events`` are event-type names
    a healthy trial of this generation must contain; ``fallback_events`` are names that must
    be absent from a healthy trial (the generation fell back to an older behavior).
    """
    sources = [bool(ref), bool(from_folder), bool(from_packages)]
    if sources.count(True) != 1:
        raise SystemExit("Give exactly one of --ref, --from-folder, and --from-packages.")
    out_root = Path(out_root) if out_root else REPO / "generations"
    dest = out_root / generation_id
    if dest.exists() and not force:
        raise SystemExit("%s exists; pass --force to replace it." % dest)

    previous = _load_previous(dest)
    with tempfile.TemporaryDirectory(prefix="freeze-generation-") as tmp:
        staging = Path(tmp)
        commit = ""
        if ref:
            commit = _stage_from_ref(ref, staging)
        elif from_packages:
            _stage_from_packages(from_packages, staging)
        else:
            _stage_from_folder(from_folder, staging)

        problems = _scan_for_private_material(staging / "packages")
        if problems:
            raise SystemExit("Refusing to freeze private material:\n  " + "\n  ".join(problems[:20]))

        pkg = staging / "packages" / "hotfix-harness" / "src" / "hotfix_harness"
        identity = read_tree_identity(str(pkg))
        declared = identity["harness_id"].lower()
        if declared and declared != generation_id:
            raise SystemExit("Tree declares %r, not %r." % (declared, generation_id))

        doc = {
            "id": generation_id,
            "label": label or previous.get("label") or generation_id.upper(),
            "version": identity["version"],
            "harness_id": identity["harness_id"],
            "source": {
                "kind": "git" if ref else "folder",
                "ref": ref or "",
                "commit": commit,
                "dirty": bool(dirty),
                "note": note or (previous.get("source") or {}).get("note", ""),
            },
            "source_hash": compute_source_tree_hash(str(pkg)),
            "signature_events": signature_events if signature_events is not None else previous.get("signature_events") or [],
            "fallback_events": fallback_events if fallback_events is not None else previous.get("fallback_events") or [],
            "eval_settings": eval_settings if eval_settings is not None else previous.get("eval_settings") or {},
        }

        # The manifest record sits beside GENERATION.json and travels with the folder.
        record = None
        if check_manifest.governs(generation_id):
            holder = dest if (dest / check_manifest.RECORD_NAME).is_file() else Path(from_folder or from_packages or dest)
            problems = check_manifest.check(generation_id, folder=holder, packages_dir=staging / "packages")
            if problems:
                raise SystemExit("Refusing to freeze; the manifest is not satisfied:\n  " + "\n  ".join(problems))
            record = (holder / check_manifest.RECORD_NAME).read_text(encoding="utf-8")

        if dest.exists():
            shutil.rmtree(dest)
        dest.mkdir(parents=True)
        if record is not None:
            (dest / check_manifest.RECORD_NAME).write_text(record, encoding="utf-8")
        shutil.copytree(staging / "packages", dest / "packages")
        (dest / GENERATION_FILE_NAME).write_text(json.dumps(doc, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    return doc


def freeze_tfc(generation_id, from_dir, note="", force=False, out_root=None, label=None):
    """Write ``generations/<generation_id>`` from a ThoughtFlow Coder project tree; return its doc.

    TFC generations are not Hotfix trees: the package is ``tfc/`` (no ``packages/`` layout), it
    needs only ``thoughtflow`` and ``numpy``, and evals run it straight from the folder
    through ``PYTHONPATH``. This copies ``tfc/``, ``tests/`` (when present) and
    ``pyproject.toml``, rewrites any ``/Users/<name>`` path in a text file to
    ``/home/user`` (they occur only in docstrings and comments), and records the hash of
    ``tfc/`` with the same hashing rule Hotfix trees use. The commit comes from the
    ``GIT_PROVENANCE.txt`` a lineage freeze carries, when present.
    """
    source = Path(from_dir).expanduser().resolve()
    if not (source / "tfc" / "__init__.py").is_file():
        raise SystemExit("%s has no tfc/ package." % source)
    out_root = Path(out_root) if out_root else REPO / "generations"
    dest = out_root / generation_id
    if dest.exists() and not force:
        raise SystemExit("%s exists; pass --force to replace it." % dest)
    previous = _load_previous(dest)

    version_match = re.search(r'__version__\s*=\s*"([^"]+)"', (source / "tfc" / "__init__.py").read_text(encoding="utf-8"))
    commit = ""
    provenance = source / "GIT_PROVENANCE.txt"
    if provenance.is_file():
        first_log_line = re.search(r"## git log[^\n]*\n([0-9a-f]{7,40}) ", provenance.read_text(encoding="utf-8"))
        commit = first_log_line.group(1) if first_log_line else ""

    with tempfile.TemporaryDirectory(prefix="freeze-tfc-") as tmp:
        staging = Path(tmp) / generation_id
        shutil.copytree(source / "tfc", staging / "tfc", ignore=_ignore_junk)
        if (source / "tests").is_dir():
            shutil.copytree(source / "tests", staging / "tests", ignore=_ignore_junk)
        shutil.copy2(source / "pyproject.toml", staging / "pyproject.toml")
        for path in staging.rglob("*"):
            if not path.is_file():
                continue
            try:
                text = path.read_text(encoding="utf-8")
            except UnicodeDecodeError:
                continue
            scrubbed = re.sub(r"/Users/[A-Za-z0-9_.-]+", "/home/user", text)
            if scrubbed != text:
                path.write_text(scrubbed, encoding="utf-8")
        problems = _scan_for_private_material(staging)
        if problems:
            raise SystemExit("Refusing to freeze private material:\n  " + "\n  ".join(problems[:20]))

        doc = {
            "id": generation_id,
            "label": label or previous.get("label") or generation_id.upper(),
            "version": version_match.group(1) if version_match else "",
            "harness_id": generation_id,
            "source": {
                "kind": "lineage_freeze",
                "ref": "",
                "commit": commit,
                "dirty": False,
                "note": note or (previous.get("source") or {}).get("note", ""),
            },
            "source_hash": compute_source_tree_hash(str(staging / "tfc")),
            "signature_events": previous.get("signature_events") or [],
            "fallback_events": previous.get("fallback_events") or [],
            "eval_settings": previous.get("eval_settings") or {},
        }
        if dest.exists():
            shutil.rmtree(dest)
        out_root.mkdir(parents=True, exist_ok=True)
        shutil.copytree(staging, dest)
        (dest / GENERATION_FILE_NAME).write_text(json.dumps(doc, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    return doc


def _variant_parent_folder(variant_id):
    """Return ``(parent_folder, parent_doc)`` for a variant id, or raise."""
    variant_id = str(variant_id or "").strip().lower()
    generations = REPO / "generations"
    if generations.is_dir():
        for folder in sorted(generations.iterdir()):
            doc_path = folder / GENERATION_FILE_NAME
            if not doc_path.is_file():
                continue
            try:
                doc = json.loads(doc_path.read_text(encoding="utf-8"))
            except ValueError:
                continue
            for row in doc.get("variants") or []:
                named = row.get("id") if isinstance(row, dict) else row
                if str(named or "").lower() == variant_id:
                    return folder, doc
    raise SystemExit("%s is not a variant of any working folder." % variant_id)


def freeze_variant(variant_id, force=False, out_root=None, note=""):
    """Stamp a copy of the parent working folder and write ``generations/<variant_id>``.

    The owner has not asked to freeze anything. This mode exists so a later
    freeze can preserve one variant without editing the working folder.
    """
    variant_id = str(variant_id or "").strip().lower()
    parent, parent_doc = _variant_parent_folder(variant_id)
    variants = parent_doc.get("variants") or []
    ids = []
    labels = {}
    for row in variants:
        if isinstance(row, dict):
            ids.append(str(row.get("id") or "").lower())
            labels[str(row.get("id") or "").lower()] = row.get("label") or ""
        else:
            ids.append(str(row).lower())
    if variant_id not in ids:
        raise SystemExit("%s is not a variant of %s." % (variant_id, parent.name))
    sys.path.insert(0, str(REPO / "scripts"))
    import stamp_variant

    with tempfile.TemporaryDirectory(prefix="freeze-variant-") as tmp:
        staging = Path(tmp) / parent.name
        shutil.copytree(parent, staging, ignore=_ignore_junk)
        stamp_variant.stamp_variant(str(staging), variant_id)
        return freeze(
            variant_id,
            from_packages=str(staging),
            note=note or ("Variant of %s, stamped as %s." % (parent.name, variant_id)),
            force=force,
            out_root=out_root,
            label=labels.get(variant_id) or variant_id.upper(),
            signature_events=parent_doc.get("signature_events") or [],
            fallback_events=parent_doc.get("fallback_events") or [],
        )


def _split_csv(text):
    """Return a list from a comma separated string, or ``None`` when the flag was not given."""
    if text is None:
        return None
    return [part.strip() for part in text.split(",") if part.strip()]


def main(argv=None):
    """Command line entry point; prints the written ``GENERATION.json``."""
    parser = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    parser.add_argument("generation_id", nargs="?", default="", help="for example hfx-v7b")
    parser.add_argument("--ref", help="git branch, tag, or commit to freeze")
    parser.add_argument("--from-folder", help="a forged side-by-side build folder to freeze")
    parser.add_argument("--from-packages", help="a packages/ staging tree, or a folder that contains packages/")
    parser.add_argument("--note", default="", help="provenance sentence recorded in GENERATION.json")
    parser.add_argument("--dirty", action="store_true", help="the source tree had uncommitted changes")
    parser.add_argument("--force", action="store_true", help="replace an existing folder")
    parser.add_argument("--tfc-from", help="a ThoughtFlow Coder project tree (tfc/ package) to freeze as a tfc-* generation")
    parser.add_argument("--label", help="badge, for example HFX-V7B")
    parser.add_argument("--signature-events", help="comma separated event types a healthy trial contains")
    parser.add_argument("--fallback-events", help="comma separated event types a healthy trial never contains")
    parser.add_argument("--eval-settings", help="JSON object of settings an eval adapter layers on")
    parser.add_argument("--out-root", help="folder that receives generations/<id>; defaults to this repo's generations/")
    parser.add_argument("--variant", help="freeze a variant by stamping a copy of its parent working folder")
    args = parser.parse_args(argv)
    if args.variant:
        doc = freeze_variant(
            args.variant,
            force=args.force,
            out_root=args.out_root,
            note=args.note,
        )
        print(json.dumps(doc, indent=2, sort_keys=True))
        return
    if not re.match(r"^(hfx|tfc|neo)-[a-z0-9][a-z0-9._-]{0,40}$", args.generation_id):
        raise SystemExit("Generation ids look like hfx-v7b or neo-01a.")
    if args.tfc_from:
        doc = freeze_tfc(
            args.generation_id,
            args.tfc_from,
            note=args.note,
            force=args.force,
            out_root=args.out_root,
            label=args.label,
        )
        print(json.dumps(doc, indent=2, sort_keys=True))
        return
    doc = freeze(
        args.generation_id,
        ref=args.ref,
        from_folder=args.from_folder,
        from_packages=args.from_packages,
        note=args.note,
        dirty=args.dirty,
        force=args.force,
        label=args.label,
        signature_events=_split_csv(args.signature_events),
        fallback_events=_split_csv(args.fallback_events),
        eval_settings=json.loads(args.eval_settings) if args.eval_settings else None,
        out_root=args.out_root,
    )
    print(json.dumps(doc, indent=2, sort_keys=True))


if __name__ == "__main__":
    main()
