"""Command-line interface for Lantern.

Commands: list, add, done, show, search, summary, export.
The documented ``archive`` command is not implemented.
"""

import argparse
import sys

from lantern.config import store_path
from lantern.errors import LanternError
from lantern.export import to_csv
from lantern.filters import apply_filters
from lantern.formatting import task_block
from lantern.models import Task, next_id
from lantern.reports import list_report, summary_report
from lantern.search import search_tasks
from lantern.storage import find_task, load_tasks, replace_task, save_tasks
from lantern.validate import require_due, require_priority, require_title, split_tags


def build_parser():
    """Return the argument parser for ``python -m lantern``."""
    parser = argparse.ArgumentParser(prog="lantern")
    parser.add_argument("--store", default="", help="Task file. Default is the sample store.")
    sub = parser.add_subparsers(dest="command")

    list_parser = sub.add_parser("list", help="List tasks.")
    list_parser.add_argument("--status", default="")
    list_parser.add_argument("--tag", default="")
    list_parser.add_argument("--priority", default="")
    list_parser.add_argument("--due", default="")

    add_parser = sub.add_parser("add", help="Add a task.")
    add_parser.add_argument("title")
    add_parser.add_argument("--due", default="")
    add_parser.add_argument("--priority", default="2")
    add_parser.add_argument("--tags", default="")
    add_parser.add_argument("--notes", default="")

    done_parser = sub.add_parser("done", help="Mark a task done.")
    done_parser.add_argument("task_id")

    show_parser = sub.add_parser("show", help="Show one task.")
    show_parser.add_argument("task_id")

    search_parser = sub.add_parser("search", help="Search titles, notes, and tags.")
    search_parser.add_argument("needle")

    summary_parser = sub.add_parser("summary", help="Print a short summary.")
    summary_parser.add_argument("--today", default="")

    export_parser = sub.add_parser("export", help="Export tasks as CSV.")
    export_parser.add_argument("--out", default="")

    sub.add_parser("archive", help="Archive done tasks. Documented, not implemented.")
    return parser


def run(argv=None):
    """Run one command and return an exit code."""
    parser = build_parser()
    args = parser.parse_args(argv)
    if not args.command:
        parser.print_help()
        return 2
    path = store_path(args.store)
    try:
        return _dispatch(args, path)
    except LanternError as exc:
        sys.stderr.write("%s\n" % exc)
        return 1


def _dispatch(args, path):
    """Run the chosen command against the store at ``path``."""
    tasks = load_tasks(path)
    if args.command == "list":
        priority = args.priority if args.priority != "" else None
        rows = apply_filters(
            tasks,
            status=args.status,
            tag=args.tag,
            priority=priority,
            due=args.due,
        )
        sys.stdout.write(list_report(rows))
        return 0
    if args.command == "add":
        task = Task(
            next_id(tasks),
            require_title(args.title),
            priority=require_priority(args.priority),
            due=require_due(args.due),
            tags=split_tags(args.tags),
            notes=args.notes,
        )
        tasks.append(task)
        save_tasks(path, tasks)
        sys.stdout.write(task_block(task) + "\n")
        return 0
    if args.command == "done":
        task = find_task(tasks, args.task_id)
        task.mark("done")
        save_tasks(path, replace_task(tasks, task))
        sys.stdout.write(task_block(task) + "\n")
        return 0
    if args.command == "show":
        task = find_task(tasks, args.task_id)
        sys.stdout.write(task_block(task) + "\n")
        return 0
    if args.command == "search":
        sys.stdout.write(list_report(search_tasks(tasks, args.needle)))
        return 0
    if args.command == "summary":
        sys.stdout.write(summary_report(tasks, today=args.today))
        return 0
    if args.command == "export":
        text = to_csv(tasks)
        if args.out:
            with open(args.out, "w", encoding="utf-8") as handle:
                handle.write(text)
        else:
            sys.stdout.write(text)
        return 0
    if args.command == "archive":
        sys.stderr.write("archive is documented and is not implemented.\n")
        return 1
    sys.stderr.write("Unknown command.\n")
    return 2


def command_names():
    """Return the command names the parser knows."""
    return ["list", "add", "done", "show", "search", "summary", "export", "archive"]


def describe_command(name):
    """Return a one-line description of ``name``, or an empty string."""
    descriptions = {
        "list": "List tasks, optionally filtered.",
        "add": "Add a task and print it.",
        "done": "Mark one task done.",
        "show": "Show one task and its notes.",
        "search": "Search titles, notes, and tags.",
        "summary": "Print counts, including overdue when --today is set.",
        "export": "Export tasks as CSV.",
        "archive": "Archive done tasks. Documented, not implemented.",
    }
    return descriptions.get(str(name or ""), "")


def main(argv=None):
    """Entry point used by ``python -m lantern``."""
    return run(argv)
