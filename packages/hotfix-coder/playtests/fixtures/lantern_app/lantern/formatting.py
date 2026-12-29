"""Plain-text formatting for Lantern output.

The CLI prints these strings. Tests compare them exactly, so the spacing
is part of the contract.
"""


def task_line(task):
    """Return one task as a single line."""
    due = task.due or "-"
    tags = ",".join(task.tags) if task.tags else "-"
    return "%s  [%s]  p%s  due %s  %s  (%s)" % (
        task.id,
        task.status,
        task.priority,
        due,
        task.title,
        tags,
    )


def task_block(task):
    """Return a multi-line view of one task, including notes."""
    lines = [task_line(task)]
    if task.notes:
        lines.append("  notes: %s" % task.notes)
    return "\n".join(lines)


def heading(text):
    """Return a short underlined heading."""
    title = str(text or "").strip() or "Lantern"
    return title + "\n" + ("-" * len(title))


def count_line(label, number):
    """Return ``label: N``."""
    return "%s: %s" % (label, int(number))


def join_lines(lines):
    """Join lines and end with a newline when there is any text."""
    body = "\n".join(str(line) for line in lines or [])
    if body:
        return body + "\n"
    return ""


def plural(number, word):
    """Return ``1 task`` or ``2 tasks``."""
    count = int(number)
    if count == 1:
        return "1 %s" % word
    return "%s %ss" % (count, word)


def indent(text, prefix="  "):
    """Indent every line of ``text``."""
    lines = str(text or "").splitlines()
    return "\n".join(prefix + line for line in lines)


def blank_if_empty(text):
    """Return ``-`` when ``text`` is empty, else the stripped text."""
    body = str(text or "").strip()
    if not body:
        return "-"
    return body
