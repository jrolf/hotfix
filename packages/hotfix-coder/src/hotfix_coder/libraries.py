"""The library versions this Hotfix release was tested with, and whether this install matches.

Every third-party requirement is an exact pin. A fresh install, an update, a
playtest, and the release gate all compare the running environment with those
pins, so a library cannot move without a tested release. This module uses the
standard library only, so the release scripts can import it without Textual.
"""

import os
import re
import sys


# The Python minor version the installers ask for and the release gate runs.
TESTED_PYTHON = "3.12"

_PIN = re.compile(
    r"^([A-Za-z0-9][A-Za-z0-9._-]*)(?:\[[A-Za-z0-9._,-]+\])?==([A-Za-z0-9][A-Za-z0-9._+-]*)$"
)


def normalize_name(name):
    """Return the package name in the form used for comparisons.

    Example: ``typing_extensions`` and ``typing-extensions`` both become
    ``typing-extensions``.
    """
    return re.sub(r"[-_.]+", "-", str(name or "").strip()).lower()


def parse_pin(requirement):
    """Return ``(name, version)`` for an exact pin, or ``None`` for any other requirement.

    A marker after ``;`` is ignored. An extra in brackets is ignored. The name
    is normalized.

    Example: ``parse_pin('hotfix-harness[embed]==0.18.2')`` returns
    ``('hotfix-harness', '0.18.2')``. ``parse_pin('textual>=8.2.8')`` returns
    ``None``.
    """
    text = str(requirement or "").split(";", 1)[0].strip()
    match = _PIN.match(text)
    if not match:
        return None
    return normalize_name(match.group(1)), match.group(2)


def tested_libraries():
    """Return ``{name: version}`` for the third-party libraries this release pins.

    In a source checkout the pins are read from the coder and harness
    ``pyproject.toml`` files. In an install they are read from the package
    metadata. Hotfix's own packages are left out. An empty dict means no pin
    could be read.
    """
    pins = {}
    for requirement in _requirement_lines():
        parsed = parse_pin(requirement)
        if parsed is None:
            continue
        name, version = parsed
        if name.startswith("hotfix-"):
            continue
        pins[name] = version
    return pins


def library_drift():
    """Return the ways this environment differs from the tested one.

    Each entry is ``{"name", "tested", "installed"}``. ``name`` is a pinned
    library, ``python`` when the running minor version is not the tested one,
    or ``pins`` when no pin could be read. An empty list means this
    environment is the tested one.
    """
    from importlib.metadata import PackageNotFoundError, version

    drift = []
    running = "%d.%d" % (sys.version_info.major, sys.version_info.minor)
    if running != TESTED_PYTHON:
        drift.append({"name": "python", "tested": TESTED_PYTHON, "installed": running})
    pins = tested_libraries()
    if not pins:
        drift.append({"name": "pins", "tested": "", "installed": ""})
        return drift
    for name in sorted(pins):
        tested = pins[name]
        try:
            installed = version(name)
        except PackageNotFoundError:
            installed = ""
        if installed != tested:
            drift.append({"name": name, "tested": tested, "installed": installed})
    return drift


def describe_drift(drift):
    """Return one plain sentence for each entry from ``library_drift``."""
    sentences = []
    for row in drift or []:
        name = row.get("name") or ""
        tested = row.get("tested") or ""
        installed = row.get("installed") or ""
        if name == "python":
            sentences.append(
                "Python %s is running. Hotfix is tested on Python %s." % (installed, tested)
            )
        elif name == "pins":
            sentences.append("The tested library versions could not be read.")
        elif not installed:
            sentences.append("%s is not installed. This release was tested with %s." % (name, tested))
        else:
            sentences.append("%s is %s. This release was tested with %s." % (name, installed, tested))
    return sentences


def _requirement_lines():
    """Return the requirement strings from the checkout, or from installed metadata."""
    checkout = _checkout_requirements()
    if checkout:
        return checkout
    return _metadata_requirements()


def _checkout_requirements():
    """Return coder and harness requirements when this file sits in a source checkout."""
    here = os.path.dirname(os.path.abspath(__file__))
    coder_toml = os.path.abspath(os.path.join(here, "..", "..", "pyproject.toml"))
    if not os.path.isfile(coder_toml):
        return []
    harness_toml = os.path.abspath(os.path.join(here, "..", "..", "..", "hotfix-harness", "pyproject.toml"))
    lines = []
    lines.extend(_pyproject_requirements(coder_toml))
    if os.path.isfile(harness_toml):
        lines.extend(_pyproject_requirements(harness_toml))
    return lines


def _pyproject_requirements(path):
    """Return dependency strings from one ``pyproject.toml``, including extras."""
    import tomllib

    with open(path, "rb") as handle:
        data = tomllib.load(handle)
    project = data.get("project") or {}
    lines = list(project.get("dependencies") or [])
    extras = project.get("optional-dependencies") or {}
    for extra_lines in extras.values():
        lines.extend(extra_lines or [])
    return lines


def _metadata_requirements():
    """Return requirement strings recorded on the installed hotfix-coder and hotfix-harness."""
    from importlib.metadata import PackageNotFoundError, requires

    lines = []
    for dist in ("hotfix-coder", "hotfix-harness"):
        try:
            found = requires(dist) or []
        except PackageNotFoundError:
            found = []
        lines.extend(found)
    return lines
