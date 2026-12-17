"""CLI for the Coder playtest runner.

Examples:

    python -m hotfix_coder.playtest run playtests/scenarios/question_card.json
    python -m hotfix_coder.playtest batch playtests/batches/span.json
    python -m hotfix_coder.playtest generate 5 --minutes 10 --run
    python -m hotfix_coder.playtest generate 5 --minutes 10 --scripted --run
    python -m hotfix_coder.playtest image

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

    gen_parser = sub.add_parser(
        "generate",
        help="Draw a random batch of scenarios. Add --run to play them.",
    )
    gen_parser.add_argument("count", type=int, help="How many scenarios to draw.")
    gen_parser.add_argument(
        "--minutes",
        type=float,
        default=10,
        help="Wall-clock cap for each session, in minutes. Sessions run one at a time.",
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

    sub.add_parser("image", help="Build the hotfix-playtest container image.")

    args = parser.parse_args(argv)
    if not args.command:
        parser.print_help()
        return 2
    try:
        if args.command == "image":
            tag = build_image()
            print(tag)
            return 0
        if args.command == "generate":
            mode = "scripted" if args.scripted else "live"
            batch_path = generate_batch(
                count=args.count,
                minutes=args.minutes,
                seed=args.seed,
                mode=mode,
                dest=args.out,
            )
            print(batch_path)
            if not args.run:
                return 0
            paths = run_batch(
                batch_path,
                cache_dir=args.cache or None,
                vault_dir=args.vault or None,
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
        paths = run_batch(
            args.batch,
            cache_dir=args.cache or None,
            vault_dir=args.vault or None,
        )
        for path in paths:
            print(path)
        return 0
    except PlaytestError as exc:
        sys.stderr.write("%s\n" % exc)
        return 1


if __name__ == "__main__":
    sys.exit(main())
