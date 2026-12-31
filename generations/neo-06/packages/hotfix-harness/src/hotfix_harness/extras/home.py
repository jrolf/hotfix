"""No loose files in a folder nobody chose (the home folder, ``/``, a read-only folder).

Ported from Hotfix: the prompt offers to ask where files should go, the engine
records the consent when the person picks the home folder, and the write guard
reads that consent. All three share ``HOME_FOLDER_CHOICE``.
"""

from hotfix_harness.config import HOME_FOLDER_CHOICE, is_unscoped_workspace


def prefix(cwd):
    """Return the prompt section for an unscoped workspace, or ``""``."""
    if not is_unscoped_workspace(cwd):
        return ""
    return (
        "## No project folder\n"
        "Do not create files here unprompted. If the person wants files and named no folder, "
        "call `ask_user` with the choices `A new folder here named <short name>`, "
        "`The Hotfix scratch folder`, and `%s`, and say they may type another location. "
        "Put proactive scratch work under `~/.hotfix/scratch/`." % HOME_FOLDER_CHOICE
    )


def write_guard(cwd, config, label):
    """Return why ``label`` may not be written, or ``""``.

    Only loose files directly in an unscoped workspace are refused, and only
    until the person picks that folder on a question card.
    """
    if config.get("home_writes_ok") or "/" in label or not is_unscoped_workspace(cwd):
        return ""
    return (
        "Error [LOCATION_NEEDED]: %r would be a loose file in a folder nobody chose for it. "
        "Ask the person where it should go with ask_user, or write under ~/.hotfix/scratch/." % label
    )
