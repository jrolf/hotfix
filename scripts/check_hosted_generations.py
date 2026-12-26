"""Open every registered generation the way Neo V7 does and print one pass or fail line each.

This is the runtime half of the hosted contract; the static half is a unit test in ``test_frozen_generations.py``. It starts a real engine host per generation, so it is not part of the unit suites. Run it from a checkout before registering a generation or releasing::

    python3 scripts/check_hosted_generations.py --build-bundles

Everything happens in a temporary ``HOTFIX_HOME`` and workspace, no model is called, and your settings are not read or written. ``--build-bundles`` packs the frozen folders with the release packer first; it replaces any bundles already in ``hotfix_coder/generations/`` (they are gitignored).

The exit code is 1 when any generation fails.

After the host check, a static route matrix asks whether each generation can
reach each provider in the installed catalog. No model is called. A refusal
is a failure only when the generation already speaks that provider's protocol.
"""

import argparse
import json
import os
import sys
import tempfile
import time
from pathlib import Path


ROOT = Path(__file__).resolve().parent.parent

for _source in ("hotfix-harness", "hotfix-coder"):
    sys.path.insert(0, str(ROOT / "packages" / _source / "src"))


def check_generation(generation_id, workspace):
    """Return ``(passed, detail)`` after opening ``generation_id`` and reading from it."""
    from hotfix_coder.engine_client import open_engine

    started = time.monotonic()
    engine = None
    try:
        engine = open_engine(generation_id, workspace)
        state = engine.state()
        engine.list_sessions()
        engine.visible_messages()
        harness = getattr(engine, "harness", None)
        where = "hosted as %s %s" % (harness["label"], harness["version"]) if harness else "installed, in process"
        detail = "%s, mode %s, %.1fs" % (where, state.get("mode"), time.monotonic() - started)
        return True, detail
    except Exception as exc:
        return False, "%s: %s" % (type(exc).__name__, exc)
    finally:
        closer = getattr(engine, "close", None)
        if callable(closer):
            closer()


def _live_providers():
    """Return the installed packaged provider map."""
    import hotfix_harness

    path = os.path.join(os.path.dirname(hotfix_harness.__file__), "data", "models.json")
    with open(path, "r", encoding="utf-8") as handle:
        doc = json.load(handle)
    return doc.get("providers") or {}


def _target_build(generation_id, home):
    """Return a build row whose ``pythonpath`` holds ``generation_id``'s catalog."""
    import hotfix_harness
    from hotfix_harness.generations import ensure_generation_folder

    if generation_id == hotfix_harness.HARNESS_ID:
        src = os.path.dirname(os.path.dirname(os.path.abspath(hotfix_harness.__file__)))
        return {"id": generation_id, "label": generation_id.upper(), "pythonpath": src}

    folder = ensure_generation_folder(generation_id, home_dir=home)
    if not folder.get("ok"):
        return None
    return folder["row"]


def _target_apis(build):
    """Return the wire protocols ``build``'s packaged catalog declares."""
    path = os.path.join(build.get("pythonpath") or "", "hotfix_harness", "data", "models.json")
    try:
        with open(path, "r", encoding="utf-8") as handle:
            doc = json.load(handle)
    except (OSError, ValueError):
        return set(["openai-completions"])
    apis = set(["openai-completions"])
    for entry in (doc.get("providers") or {}).values():
        if isinstance(entry, dict):
            apis.add(str(entry.get("api") or "openai-completions"))
    return apis


def check_route_matrix(home, workspace, generation_ids):
    """Print one ROUTE or REFUSED line per generation and installed provider.

    Returns the number of unexpected refusals. A protocol refusal is the
    designed outcome for a generation that does not speak that provider's
    ``api``, and it is not counted.
    """
    from hotfix_harness.generations import prepare_generation_route

    providers = _live_providers()
    unexpected = 0
    models_path = os.path.join(home, "models.json")
    for generation_id in generation_ids:
        build = _target_build(generation_id, home)
        if build is None:
            print("FAIL %-10s route matrix: generation folder is missing" % generation_id)
            unexpected += 1
            continue
        supported = _target_apis(build)
        for provider_id, packaged in providers.items():
            if not isinstance(packaged, dict):
                continue
            doc = {"providers": {provider_id: {"models": [{"id": "x"}]}}}
            with open(models_path, "w", encoding="utf-8") as handle:
                json.dump(doc, handle)
            slot = str(packaged.get("apiKey") or "")
            previous = None
            if slot.startswith("$"):
                slot_name = slot.lstrip("$")
                previous = os.environ.get(slot_name)
                os.environ[slot_name] = "route-matrix-fake"
            try:
                config = {"default_provider": provider_id, "default_model": "x"}
                problem = prepare_generation_route(build, config, home_dir=home, cwd=workspace)
            finally:
                if slot.startswith("$"):
                    if previous is None:
                        os.environ.pop(slot_name, None)
                    else:
                        os.environ[slot_name] = previous
            api = str(packaged.get("api") or "openai-completions")
            if not problem:
                print("ROUTE    %-10s %s" % (generation_id, provider_id))
                continue
            print("REFUSED  %-10s %s  %s" % (generation_id, provider_id, problem))
            if api in supported:
                unexpected += 1
    return unexpected


def main(argv=None):
    """Check each registry row and print the table."""
    parser = argparse.ArgumentParser(description="Check that every registered generation can be hosted.")
    parser.add_argument("--build-bundles", action="store_true", help="Pack the frozen folders first.")
    args = parser.parse_args(argv)

    with tempfile.TemporaryDirectory(prefix="hotfix-hosted-check-") as tmp:
        home = os.path.join(tmp, "home")
        workspace = os.path.join(tmp, "workspace")
        os.makedirs(workspace)
        # Set before the harness is imported; the hosted processes inherit both.
        os.environ["HOTFIX_HOME"] = home
        os.chdir(workspace)

        import hotfix_harness

        if args.build_bundles:
            from release import build_generation_bundles

            build_generation_bundles(ROOT, hotfix_harness.__version__)

        registry_path = os.path.join(os.path.dirname(hotfix_harness.__file__), "data", "generations.json")
        with open(registry_path, "r", encoding="utf-8") as handle:
            registry = json.load(handle)

        failures = 0
        for entry in registry["generations"]:
            passed, detail = check_generation(entry["id"], workspace)
            failures += 0 if passed else 1
            print("%-4s %-10s %s" % ("PASS" if passed else "FAIL", entry["id"], detail))
        print("%d of %d generations can be hosted." % (len(registry["generations"]) - failures, len(registry["generations"])))
        generation_ids = [entry["id"] for entry in registry["generations"]]
        route_failures = check_route_matrix(home, workspace, generation_ids)
        failures += route_failures
    return 1 if failures else 0


if __name__ == "__main__":
    sys.exit(main())
