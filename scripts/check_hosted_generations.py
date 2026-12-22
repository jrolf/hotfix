"""Open every registered generation the way Neo V7 does and print one pass or fail line each.

This is the runtime half of the hosted contract; the static half is a unit test in ``test_frozen_generations.py``. It starts a real engine host per generation, so it is not part of the unit suites. Run it from a checkout before registering a generation or releasing::

    python3 scripts/check_hosted_generations.py --build-bundles

Everything happens in a temporary ``HOTFIX_HOME`` and workspace, no model is called, and your settings are not read or written. ``--build-bundles`` packs the frozen folders with the release packer first; it replaces any bundles already in ``hotfix_coder/generations/`` (they are gitignored).

The exit code is 1 when any generation fails.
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
    return 1 if failures else 0


if __name__ == "__main__":
    sys.exit(main())
