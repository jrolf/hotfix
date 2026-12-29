"""CLI for the Coder playtest runner.

Examples:

    python -m hotfix_coder.playtest run playtests/scenarios/question_card.json
    python -m hotfix_coder.playtest batch playtests/batches/span.json
    python -m hotfix_coder.playtest generate 5 --minutes 10 --run
    python -m hotfix_coder.playtest generate 5 --minutes 10 --scripted --run
    python -m hotfix_coder.playtest image
    python -m hotfix_coder.playtest check
    python -m hotfix_coder.playtest tour
    python -m hotfix_coder.playtest crawl
    python -m hotfix_coder.playtest evidence "ScreenStackError" --cache /path/to/cache
    python -m hotfix_coder.playtest replay /path/to/record --scripted --run
    python -m hotfix_coder.playtest compare BATCH --harness hfx-v7c --harness neo-03

``run`` and ``batch`` print the debrief paths. ``generate`` writes a new
batch under ``playtests/generated/`` and prints that batch path. With
``--run`` it then prints the debrief paths. A Docker scenario is executed
in a container when this process is on the host. ``image`` builds
``hotfix-playtest`` and does not start a session. ``generate`` does not
start or load a model.
"""

import argparse
import sys

from hotfix_coder.playtest.generate import generate_batch
from hotfix_coder.playtest.session import run_batch, run_scenario
from hotfix_coder.playtest.world import PlaytestError, build_image


def _detach(argv):
    """Start this same command without ``--detach`` and return at once.

    The child keeps running. The caller follows ``batch.log``. The child's
    output is discarded here so a closed terminal does not stop the run.
    """
    import subprocess

    source = list(sys.argv[1:] if argv is None else argv)
    cleaned = [item for item in source if item != "--detach"]
    subprocess.Popen(
        [sys.executable, "-m", "hotfix_coder.playtest"] + cleaned,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
        start_new_session=True,
    )
    print("detached")
    return 0


def _stamp_harness(batch_path, harness_id):
    """Write a copy of the batch whose default harness is ``harness_id``."""
    import json
    import os
    import tempfile

    with open(batch_path, "r", encoding="utf-8") as handle:
        document = json.load(handle)
    defaults = dict(document.get("defaults") or {})
    defaults["harness"] = {"id": harness_id}
    document["defaults"] = defaults
    folder = tempfile.mkdtemp(prefix="playtest-harness-")
    path = os.path.join(folder, "batch.json")
    # Scenario paths in the original batch are relative to its directory.
    # Rewrite them as absolute paths so the copy still finds the files.
    rewritten = []
    base = os.path.dirname(os.path.abspath(batch_path))
    for item in document.get("scenarios") or []:
        rewritten.append(item if os.path.isabs(item) else os.path.join(base, item))
    document["scenarios"] = rewritten
    with open(path, "w", encoding="utf-8") as handle:
        json.dump(document, handle, indent=2)
        handle.write("\n")
    return path


def _require_check():
    """Run the instrument check and refuse a live batch when it fails."""
    from hotfix_coder.playtest.check import run_check

    failures = run_check()
    if failures:
        raise PlaytestError("The instrument check failed: %s" % failures[0])


def _run_replay(args):
    """Write a rebuilt scenario, and optionally play it."""
    import json
    import os
    import tempfile

    from hotfix_coder.playtest.replay import scenario_from_record
    from hotfix_coder.playtest.screen import comparable_text
    from hotfix_coder.playtest.session import run_scenario

    scenario = scenario_from_record(args.record_dir, scripted=bool(args.scripted))
    out = args.out
    if not out:
        folder = tempfile.mkdtemp(prefix="playtest-replay-")
        out = os.path.join(folder, "scenario.json")
    with open(out, "w", encoding="utf-8") as handle:
        json.dump(scenario, handle, indent=2)
        handle.write("\n")
    print(out)
    if not args.run:
        return 0
    times = int(args.times or 2)
    if times < 1:
        times = 1
    first_screen = None
    cache = args.cache or ""
    vault = args.vault or ""
    for index in range(times):
        batch = "replay-%s" % (index + 1)
        run_scenario(
            out,
            cache_dir=cache or None,
            vault_dir=vault or None,
            batch_id=batch,
            scenario=scenario,
        )
        from hotfix_coder.playtest.world import default_cache_dir

        record = os.path.join(cache or default_cache_dir(), batch, scenario.get("id") or "replay")
        manifest_path = os.path.join(record, "manifest.json")
        errors = 0
        if os.path.isfile(manifest_path):
            with open(manifest_path, "r", encoding="utf-8") as handle:
                errors = int((json.load(handle) or {}).get("ui_errors") or 0)
        screen_path = os.path.join(record, "screen.txt")
        screen = ""
        if os.path.isfile(screen_path):
            with open(screen_path, "r", encoding="utf-8") as handle:
                screen = comparable_text(handle.read())
        if first_screen is None:
            first_screen = screen
            matched = True
        else:
            matched = screen == first_screen
        print("run %s: ui_errors %s, final screen matches first: %s" % (index + 1, errors, matched))
    return 0


def main(argv=None):
    """Parse argv and run one command. Return a process exit code."""
    parser = argparse.ArgumentParser(prog="python -m hotfix_coder.playtest")
    sub = parser.add_subparsers(dest="command")

    run_parser = sub.add_parser("run", help="Run one scenario and write a debrief.")
    run_parser.add_argument("scenario", help="Path to a scenario JSON file.")
    run_parser.add_argument("--cache", default="", help="Directory for raw records.")
    run_parser.add_argument("--vault", default="", help="Directory for debriefs.")
    run_parser.add_argument("--record", default="", help="Exact record directory (used inside Docker).")
    run_parser.add_argument("--batch-id", default="", help="Batch id used in the vault path.")
    run_parser.add_argument("--inside", action="store_true", help="Already inside the playtest container.")
    run_parser.add_argument(
        "--origin",
        default="",
        help="Original scenario path, used to find a fixture when the run file is the merged copy.",
    )

    batch_parser = sub.add_parser("batch", help="Run every scenario in a batch file.")
    batch_parser.add_argument("batch", help="Path to a batch JSON file.")
    batch_parser.add_argument("--cache", default="")
    batch_parser.add_argument("--vault", default="")
    batch_parser.add_argument("--lanes", type=int, default=1, help="How many sessions to run at once. Maximum 5.")
    batch_parser.add_argument("--budget-usd", type=float, default=None, help="Stop starting sessions after this OpenRouter spend.")
    batch_parser.add_argument("--deadline-minutes", type=float, default=None, help="Stop starting sessions after this many minutes.")
    batch_parser.add_argument("--resume", action="store_true", help="Skip scenario ids that already have a batch.log line.")

    gen_parser = sub.add_parser(
        "generate",
        help="Draw a random batch of scenarios. Add --run to play them.",
    )
    gen_parser.add_argument("count", type=int, help="How many scenarios to draw.")
    gen_parser.add_argument(
        "--minutes",
        type=float,
        default=10,
        help="Wall-clock cap for each session, in minutes. --lanes runs more than one at a time.",
    )
    gen_parser.add_argument(
        "--seed",
        type=int,
        default=None,
        help="Repeat a draw. Omit it for a new seed, which is written into batch.json.",
    )
    gen_parser.add_argument(
        "--scripted",
        action="store_true",
        help="Host scenarios with a scripted model. No Docker and no model server.",
    )
    gen_parser.add_argument("--run", action="store_true", help="Run the batch after writing it.")
    gen_parser.add_argument(
        "--out",
        default="",
        help="Directory for the scenario files and batch.json. Default: playtests/generated/<id>/.",
    )
    gen_parser.add_argument("--cache", default="", help="Directory for raw records when --run is set.")
    gen_parser.add_argument("--vault", default="", help="Directory for debriefs when --run is set.")
    gen_parser.add_argument("--lanes", type=int, default=1, help="How many sessions to run at once. Maximum 5.")
    gen_parser.add_argument("--budget-usd", type=float, default=None, help="Stop starting sessions after this OpenRouter spend.")
    gen_parser.add_argument("--deadline-minutes", type=float, default=None, help="Stop starting sessions after this many minutes.")
    gen_parser.add_argument("--resume", action="store_true", help="Skip scenario ids that already have a batch.log line.")

    sub.add_parser("image", help="Build the hotfix-playtest container image.")
    sub.add_parser("check", help="Prove the instrument on the Neo V7 screen. No model and no Docker.")
    probes_parser = sub.add_parser("probes", help="Run the scripted Neo V7 regression probes.")
    probes_parser.add_argument("--cache", default="")
    probes_parser.add_argument("--vault", default="")

    evidence_parser = sub.add_parser("evidence", help="Search saved screens and transcripts for text.")
    evidence_parser.add_argument("text", help="Words to find, or a regular expression wrapped in slashes.")
    evidence_parser.add_argument("--cache", default="", help="Cache directory of session records.")
    evidence_parser.add_argument("--batch", default="", help="Limit the search to one batch id.")

    replay_parser = sub.add_parser("replay", help="Rebuild a script scenario from a saved record.")
    replay_parser.add_argument("record_dir", help="Session record directory.")
    replay_parser.add_argument("--scripted", action="store_true", help="Replace the live agent with replies from the transcript.")
    replay_parser.add_argument("--out", default="", help="Where to write the scenario file.")
    replay_parser.add_argument("--run", action="store_true", help="Play the rebuilt scenario.")
    replay_parser.add_argument("--times", type=int, default=2, help="How many times to play when --run is set.")
    replay_parser.add_argument("--cache", default="")
    replay_parser.add_argument("--vault", default="")

    crawl_parser = sub.add_parser("crawl", help="Click the top bar and dock buttons at three sizes.")
    crawl_parser.add_argument("--cache", default="")
    crawl_parser.add_argument("--vault", default="")

    tour_parser = sub.add_parser("tour", help="Walk the Neo V7 surface at three sizes with a scripted person.")
    tour_parser.add_argument("--harness", default="", help="Generation id. Empty means the installed generation.")
    tour_parser.add_argument("--cache", default="")
    tour_parser.add_argument("--vault", default="")

    compare_parser = sub.add_parser("compare", help="Run one batch once per harness id.")
    compare_parser.add_argument("batch", help="Path to a batch JSON file.")
    compare_parser.add_argument("--harness", action="append", default=[], help="Generation id. Repeat for each cell.")
    compare_parser.add_argument("--cache", default="")
    compare_parser.add_argument("--vault", default="")

    gen_parser.add_argument("--harness", default="", help="Generation id for this run.")
    batch_parser.add_argument("--harness", default="", help="Generation id for this run.")
    for extra in (gen_parser, batch_parser, tour_parser):
        extra.add_argument(
            "--detach",
            action="store_true",
            help="Start the run in the background and follow batch.log.",
        )

    args = parser.parse_args(argv)
    if not args.command:
        parser.print_help()
        return 2
    if getattr(args, "detach", False):
        return _detach(argv)
    try:
        if args.command == "image":
            tag = build_image()
            print(tag)
            return 0
        if args.command == "check":
            from hotfix_coder.playtest.check import run_check

            failures = run_check()
            if failures:
                for line in failures:
                    sys.stderr.write("%s\n" % line)
                return 1
            print("check passed")
            return 0
        if args.command == "probes":
            from hotfix_coder.playtest.probes import probe_rows, unexpected_misses, write_findings

            rows = probe_rows(cache_dir=args.cache or "", vault_dir=args.vault or "")
            path = write_findings(rows, vault_dir=args.vault or "")
            print(path)
            unexpected = unexpected_misses(rows)
            for row in unexpected:
                sys.stderr.write(
                    "%s [%s]: %s\n" % (row.get("id"), row.get("size"), row.get("detail"))
                )
            if unexpected:
                return 1
            return 0
        if args.command == "evidence":
            from hotfix_coder.playtest.evidence import walk_cache
            from hotfix_coder.playtest.world import default_cache_dir

            cache = args.cache or default_cache_dir()
            found = walk_cache(cache, args.text, batch_id=args.batch or "")
            print("On screen:")
            for row in found["on_screen"]:
                print("- %s steps %s" % (row["session"], ", ".join(str(step) for step in row["steps"])))
            print("Transcript only:")
            for row in found["transcript_only"]:
                print("- %s" % row["session"])
            print("Neither: %s" % len(found["neither"]))
            if found["on_screen"]:
                return 0
            return 1
        if args.command == "replay":
            return _run_replay(args)
        if args.command == "crawl":
            from hotfix_coder.playtest.crawl import run_crawl

            path = run_crawl(cache_dir=args.cache or "", vault_dir=args.vault or "")
            print(path)
            return 0
        if args.command == "tour":
            from hotfix_coder.playtest.tour import run_tour

            path = run_tour(
                cache_dir=args.cache or "",
                vault_dir=args.vault or "",
                harness_id=args.harness or "",
            )
            print(path)
            return 0
        if args.command == "compare":
            from hotfix_coder.playtest.compare import run_compare

            path = run_compare(
                args.batch,
                harness_ids=args.harness or [],
                cache_dir=args.cache or None,
                vault_dir=args.vault or None,
            )
            print(path)
            return 0
        if args.command == "generate":
            mode = "scripted" if args.scripted else "live"
            batch_path = generate_batch(
                count=args.count,
                minutes=args.minutes,
                seed=args.seed,
                mode=mode,
                dest=args.out,
                harness_id=args.harness or "",
            )
            print(batch_path)
            if not args.run:
                return 0
            if mode == "live":
                _require_check()
            from hotfix_coder.playtest.lanes import run_lanes

            paths = run_lanes(
                batch_path,
                cache_dir=args.cache or None,
                vault_dir=args.vault or None,
                lanes=args.lanes,
                budget_usd=args.budget_usd,
                deadline_minutes=args.deadline_minutes,
                resume=bool(args.resume),
            )
            for path in paths:
                print(path)
            return 0
        if args.command == "run":
            path = run_scenario(
                args.scenario,
                cache_dir=args.cache or None,
                vault_dir=args.vault or None,
                batch_id=args.batch_id,
                inside=bool(args.inside),
                record_dir=args.record,
                origin=args.origin,
            )
            print(path)
            return 0
        _require_check()
        batch_path = args.batch
        if getattr(args, "harness", ""):
            batch_path = _stamp_harness(batch_path, args.harness)
        from hotfix_coder.playtest.lanes import run_lanes

        paths = run_lanes(
            batch_path,
            cache_dir=args.cache or None,
            vault_dir=args.vault or None,
            lanes=getattr(args, "lanes", 1),
            budget_usd=getattr(args, "budget_usd", None),
            deadline_minutes=getattr(args, "deadline_minutes", None),
            resume=bool(getattr(args, "resume", False)),
        )
        for path in paths:
            print(path)
        return 0
    except PlaytestError as exc:
        sys.stderr.write("%s\n" % exc)
        return 1


if __name__ == "__main__":
    sys.exit(main())
