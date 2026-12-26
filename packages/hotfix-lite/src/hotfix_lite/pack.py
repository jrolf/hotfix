"""Pack one harness generation into a Lambda layer zip and a wheel."""

import json
import os
import shutil
import time
import zipfile
from pathlib import Path


def _copy_tree(source, dest):
    """Copy a package tree, skipping caches."""
    if dest.exists():
        shutil.rmtree(dest)
    shutil.copytree(
        source,
        dest,
        ignore=shutil.ignore_patterns("__pycache__", "*.pyc", ".DS_Store"),
    )


def _thoughtflow_root():
    """Return the installed thoughtflow package directory, or raise."""
    import thoughtflow

    return Path(thoughtflow.__file__).resolve().parent


def harness_source(repo_root, generation_id, installed_id):
    """Return the harness ``src`` tree for ``generation_id``.

    The installed default uses the live package. Every other generation uses
    its frozen folder, so the packed bytes keep that generation's source hash.
    """
    if generation_id == installed_id:
        return Path(repo_root) / "packages" / "hotfix-harness" / "src" / "hotfix_harness"
    folder = Path(repo_root) / "generations" / generation_id / "packages" / "hotfix-harness" / "src" / "hotfix_harness"
    if not folder.is_dir():
        raise RuntimeError("No harness package for %s." % generation_id)
    return folder


def pack_generation(repo_root, generation_id, out_dir, installed_id, version):
    """Write the layer zip, wheel, and manifest for one generation.

    Returns the manifest dict. The harness tree is copied byte for byte from
    the frozen folder or, for the installed default, from the live package.
    """
    started = time.monotonic()
    out = Path(out_dir)
    out.mkdir(parents=True, exist_ok=True)
    stage = out / ("stage-" + generation_id)
    if stage.exists():
        shutil.rmtree(stage)
    python_root = stage / "python"
    python_root.mkdir(parents=True)

    harness = harness_source(repo_root, generation_id, installed_id)
    _copy_tree(harness, python_root / "hotfix_harness")
    _copy_tree(_thoughtflow_root(), python_root / "thoughtflow")
    lite = Path(repo_root) / "packages" / "hotfix-lite" / "src" / "hotfix_lite"
    _copy_tree(lite, python_root / "hotfix_lite")

    source_hash = ""
    doc_path = Path(repo_root) / "generations" / generation_id / "GENERATION.json"
    if doc_path.is_file():
        source_hash = str(json.loads(doc_path.read_text(encoding="utf-8")).get("source_hash") or "")

    files = []
    unpacked = 0
    for dirpath, _dirnames, filenames in os.walk(python_root):
        for name in filenames:
            path = Path(dirpath) / name
            files.append(str(path.relative_to(stage)))
            unpacked += path.stat().st_size

    layer = out / ("hotfix-lite-%s-layer.zip" % generation_id)
    if layer.exists():
        layer.unlink()
    with zipfile.ZipFile(layer, "w", compression=zipfile.ZIP_DEFLATED) as archive:
        for rel in files:
            archive.write(stage / rel, rel)

    wheel_name = "hotfix_lite-%s+%s-py3-none-any.whl" % (version, generation_id.replace("-", "_"))
    wheel = out / wheel_name
    if wheel.exists():
        wheel.unlink()
    dist_info = "hotfix_lite-%s+%s.dist-info" % (version, generation_id.replace("-", "_"))
    metadata = (
        "Metadata-Version: 2.1\n"
        "Name: hotfix-lite\n"
        "Version: %s+%s\n"
        "Requires-Python: >=3.12\n"
        % (version, generation_id.replace("-", "_"))
    )
    wheel_meta = "Wheel-Version: 1.0\nGenerator: hotfix generation pack\nRoot-Is-Purelib: true\nTag: py3-none-any\n"
    with zipfile.ZipFile(wheel, "w", compression=zipfile.ZIP_DEFLATED) as archive:
        for rel in files:
            archive.write(stage / rel, rel[len("python/"):])
        archive.writestr(dist_info + "/METADATA", metadata)
        archive.writestr(dist_info + "/WHEEL", wheel_meta)
        archive.writestr(dist_info + "/RECORD", "")

    import subprocess
    import sys

    probe = subprocess.run(
        [
            sys.executable,
            "-c",
            "import time; t=time.monotonic(); import hotfix_lite; print(round((time.monotonic()-t)*1000, 1))",
        ],
        env={**os.environ, "PYTHONPATH": str(python_root)},
        capture_output=True,
        text=True,
        timeout=30,
    )
    if probe.returncode != 0:
        raise RuntimeError(probe.stderr or "lean import probe failed")
    import_ms = float((probe.stdout or "0").strip().splitlines()[-1])

    manifest = {
        "generation_id": generation_id,
        "source_hash": source_hash,
        "version": version,
        "files": files,
        "unpacked_bytes": unpacked,
        "import_ms": import_ms,
        "layer": str(layer),
        "wheel": str(wheel),
        "elapsed_s": round(time.monotonic() - started, 3),
    }
    (out / "MANIFEST.json").write_text(json.dumps(manifest, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    shutil.rmtree(stage)
    return manifest
