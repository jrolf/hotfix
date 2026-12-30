"""Harness generations: which ones exist, which one is pinned, and where each one runs.

A generation (``neo-03a``, ``neo-01c``) is a complete Hotfix tree.
Exactly one is the default (``data/generations.json`` names it). The installed
package, named by this tree's ``HARNESS_ID``, is a selectable generation only
when the registry lists that id. Every registered generation that is not the
installed package runs from its own folder,
``<HOTFIX_HOME>/versions/hotfix-<gen>``, which is filled from one of two sources:

- a release bundle shipped inside the ``hotfix-coder`` wheel
  (``hotfix_coder/generations/<gen>.tar.gz``, built and tested by
  ``scripts/release.py`` from ``generations/<id>/``), unpacked on first use and
  again after an upgrade;
- a local git checkout, through ``hotfix generation forge`` (development builds
  such as a new generation before it is ever released);
- a source checkout that still has ``generations/<id>/`` beside ``packages/``,
  which a developer tree uses when no release bundle is present.

The pin (``default_harness`` in ``settings.json``) stores a generation id, so it
survives upgrades: the folder is only a cache of the pinned generation for the
installed release. Generation ids are absolute. ``hfx-v7a`` means V7A whichever
tree is asking, which is what lets a session inside the V7B folder switch back.

Launch and switch flow::

    hotfix launch, pin hfx-v7b  ->  resolve_launch_build  ->  ensure_generation_folder
                                                          ->  exec <folder>/bin/hotfix
    inside a folder, switch     ->  save the pin  ->  exec <folder>/bin/hotfix-home (home_launcher)
                                ->  the installed hotfix resolves the new pin

The Neo V7 interface does not exec: it keeps itself on screen and runs the
folder's harness in a child process (``hotfix_coder/engine_client.py``), using
``resolve_launch_build`` to find the folder.

Everything here is plain data (dicts and strings) so the CLI, the TUI pickers,
RPC, and tests all read the same rows.
"""

import json
import os
import tarfile
import tempfile

from hotfix_harness import HARNESS_ID, __version__
from hotfix_harness.config import hotfix_home, packaged_data_dir, save_user_settings
from hotfix_harness.ext.version_forge import (
    fork_harness_version,
    forged_manifest_for,
    list_forged_versions,
    read_tree_identity,
)
from hotfix_harness.tools.common import coder_package_root

# Words that name "the default generation" rather than a specific one. ``latest``
# and the old ``hotfix`` row id are what earlier releases wrote into settings.json.
_DEFAULT_ALIASES = ("", "latest", "default", "hotfix", "hfx")

# The metadata file ``scripts/release.py`` writes at the root of every bundle.
BUNDLE_METADATA_NAME = "generation.json"


def load_registry():
    """Return the packaged generation registry: ``{"default": id, "generations": [rows]}``.

    The registry ships with the harness, so every tree (the installed one and every
    generation folder) reads the same list. A missing or unreadable file degrades
    to the running generation alone.
    """
    path = os.path.join(packaged_data_dir(), "generations.json")
    try:
        with open(path, "r", encoding="utf-8") as handle:
            doc = json.load(handle)
    except (OSError, ValueError):
        doc = {}
    rows = [row for row in (doc.get("generations") or []) if isinstance(row, dict) and row.get("id")]
    default = str(doc.get("default") or HARNESS_ID)
    if not rows:
        rows = [{"id": default, "label": default.upper(), "status": "default", "branch": "", "summary": ""}]
    tiers = doc.get("tiers") if isinstance(doc.get("tiers"), dict) else {}
    return {"default": default, "generations": rows, "tiers": tiers}


def default_generation_id():
    """Return the id of the generation a new install runs (``neo-04b``)."""
    return load_registry()["default"]


def installed_is_selectable():
    """Return True when the installed package is one of the registered generations.

    The installed tree is the host library the interface imports. It is a
    harness a person can pin or launch only while the registry lists its
    ``HARNESS_ID``. An unlisted host stays available as the last resort when
    the default folder cannot start.
    """
    return generation_entry(HARNESS_ID) is not None


def shipped_generation_ids():
    """Return the registered generation ids, in registry order."""
    return [row["id"] for row in load_registry()["generations"]]


def retired_generation_error(name):
    """Return the refusal for a generation this release no longer ships."""
    return "%s is not one of the harnesses this release ships. Available: %s." % (
        name,
        ", ".join(shipped_generation_ids()),
    )


def _developer_forge(manifest):
    """Return True when ``manifest`` is a folder a developer forged from git."""
    return bool(manifest.get("git_ref")) and not manifest.get("release") and not manifest.get("generation_folder")


def generation_entry(generation_id):
    """Return the registry row for ``generation_id``, or ``None`` when it is not registered."""
    for row in load_registry()["generations"]:
        if row["id"] == generation_id:
            return row
    return None


def is_generation_id(name):
    """Return True when ``name`` names a harness generation rather than a local or legacy build.

    An ``hfx-`` or ``neo-`` id is a generation even when it is not registered. That
    lets a developer forge a new tree, and lets a retired pin such as ``neo-01a`` be
    recognized and redirected. Any other spelling is a generation only when the
    registry lists that exact id.

    Example::

        >>> is_generation_id("HFX-V7B")
        True
        >>> is_generation_id("neo-01a")
        True
        >>> is_generation_id("hotfix-0.6.1-exp")
        False
    """
    text = str(name or "").strip().lower()
    if not text:
        return False
    if text.startswith("hfx-") or text.startswith("neo-"):
        return True
    return generation_entry(text) is not None


def generation_folder_id(generation_id):
    """Return the forge folder id for a generation: ``hfx-v7b`` lives in ``hotfix-v7b``.

    ``hfx-`` is stripped when present so the folder slug stays the version half.
    An id that never carried that prefix keeps the whole id, so ``neo-01a`` lives
    in ``hotfix-neo-01a``, matching ``forge_from_generation_folder``.
    """
    text = str(generation_id or "")
    if text.startswith("hfx-"):
        return "hotfix-" + text[len("hfx-"):]
    return "hotfix-" + text


def resolve_tier(name):
    """Return the generation a tier name points to, or ``""`` when ``name`` is not a tier.

    A tier name may never equal a generation id. The check runs before the
    ``hfx-`` generation rule, because every tier name starts with ``hfx-``.
    """
    text = str(name or "").strip().lower()
    if not text:
        return ""
    tiers = load_registry().get("tiers") or {}
    target = str(tiers.get(text) or "")
    if not target:
        return ""
    if generation_entry(text) is not None or text == target:
        return ""
    return target


def normalize_generation_id(name):
    """Return the canonical generation id ``name`` refers to, or ``""`` when it names none.

    Example::

        >>> normalize_generation_id("HFX-V7B")
        'hfx-v7b'
        >>> normalize_generation_id("latest")       # and "", "default", "hotfix"
        'neo-03a'
        >>> normalize_generation_id("hotfix-v7b")   # the folder id of a registered generation
        'hfx-v7b'
        >>> normalize_generation_id("NEO-01A")
        'neo-01a'
        >>> normalize_generation_id("hotfix-neo-01a")
        'neo-01a'
        >>> normalize_generation_id("hotfix-0.6.1-exp")
        ''
    """
    text = str(name or "").strip().lower()
    if text in _DEFAULT_ALIASES:
        return default_generation_id()
    tier = resolve_tier(text)
    if tier:
        return tier
    if is_generation_id(text):
        return text
    if text.startswith("hotfix-"):
        suffix = text[len("hotfix-"):]
        # Older 0.14.x pins stored the folder id ``hotfix-v7b``. The same
        # spelling for a non-``hfx-`` generation is ``hotfix-neo-01a``. Only a
        # registered id is accepted here, so an unreleased folder such as
        # ``hotfix-v7z`` stays a local build rather than becoming ``hfx-v7z``.
        hfx_candidate = "hfx-" + suffix
        if generation_entry(hfx_candidate) is not None:
            return hfx_candidate
        if generation_entry(suffix) is not None:
            return suffix
        # A retired id still names the generation it used to ship, so a pin or
        # a flag can be recognized and then refused or redirected.
        if suffix.startswith("neo-"):
            return suffix
    return ""


def current_pin(home_dir=None):
    """Return the canonical pin from ``settings.json``; nothing pinned means the default.

    A generation pin comes back as its generation id. A locally forged build
    (``hotfix-0.6.1-exp``) or a legacy ``tfc-`` build comes back as that id.
    """
    from hotfix_harness.config import normalize_harness_id

    path = os.path.join(home_dir or hotfix_home(), "settings.json")
    try:
        with open(path, "r", encoding="utf-8") as handle:
            data = json.load(handle)
    except (OSError, ValueError):
        data = {}
    stored = str((data or {}).get("default_harness") or "")
    if resolve_tier(stored):
        return stored.strip().lower()
    return normalize_harness_id(stored)


def effective_pin(home_dir=None):
    """Return the pin the next plain launch honors.

    A pin left by an earlier release can name a generation that no longer ships.
    ``resolve_launch_build`` starts the default then, so every listing marks the
    default as pinned instead of naming a harness nobody can choose. A folder a
    developer forged from git keeps its pin.
    """
    pinned = current_pin(home_dir=home_dir)
    if not is_generation_id(pinned) or generation_entry(pinned) is not None:
        return pinned
    row, manifest = _forged_row(generation_folder_id(pinned), home_dir=home_dir)
    if row is not None and _developer_forge(manifest):
        return pinned
    return default_generation_id()


def save_harness_pin(target, home_dir=None):
    """Persist what the next plain ``hotfix`` launch runs; return the canonical id written.

    This is the only writer of ``default_harness``: ``hotfix generation use``, the
    TUI pickers, ``/harness``, RPC, and forge activation all come through here,
    so every surface stores the same spelling.
    """
    from hotfix_harness.config import normalize_harness_id

    typed = str(target or "").strip().lower()
    if resolve_tier(typed):
        save_user_settings({"default_harness": typed}, home_dir=home_dir)
        return typed
    canonical = normalize_harness_id(target)
    save_user_settings({"default_harness": canonical}, home_dir=home_dir)
    return canonical


def bundles_dir():
    """Return the folder of release bundles inside the installed ``hotfix_coder``, or ``""``.

    ``HOTFIX_BUNDLES_DIR`` overrides it: ``hotfix launch --coder`` runs a custom
    Coder copy but keeps using the installed release's bundles.
    """
    named = os.environ.get("HOTFIX_BUNDLES_DIR", "")
    if named and os.path.isdir(named):
        return named
    root = coder_package_root()
    if not root:
        return ""
    path = os.path.join(root, "generations")
    return path if os.path.isdir(path) else ""


def bundle_path(generation_id):
    """Return the release bundle for ``generation_id`` in this install, or ``""`` when none ships."""
    root = bundles_dir()
    if not root:
        return ""
    path = os.path.join(root, "%s.tar.gz" % generation_id)
    return path if os.path.isfile(path) else ""


def _forged_row(folder_id, home_dir=None):
    """Return the ``list_forged_versions`` row for ``folder_id`` plus its raw manifest, or ``(None, {})``."""
    for row in list_forged_versions(home_dir=home_dir):
        if row["id"] == folder_id:
            try:
                with open(os.path.join(row["path"], "manifest.json"), "r", encoding="utf-8") as handle:
                    manifest = json.load(handle)
            except (OSError, ValueError):
                manifest = {}
            return row, manifest
    return None, {}


def materialize_generation(generation_id, bundle=None, home_dir=None):
    """Unpack a release bundle into the generation's folder and return the forge result.

    The bundle was hash-verified by the release gate before it shipped, so the
    folder is recorded as verified (``verified_by: "release <version>"``) without
    running the suite again on this machine. It is refused when the tree inside
    declares a different ``HARNESS_ID``, the same guard ``forge_generation`` applies.
    """
    source = bundle or bundle_path(generation_id)
    if not source:
        return {"ok": False, "error": "This release does not ship %s." % generation_id}

    with tempfile.TemporaryDirectory(prefix="hotfix-generation-") as tmp:
        with tarfile.open(source) as tar:
            tar.extractall(tmp, filter="data")
        metadata = {}
        try:
            with open(os.path.join(tmp, BUNDLE_METADATA_NAME), "r", encoding="utf-8") as handle:
                metadata = json.load(handle)
        except (OSError, ValueError):
            metadata = {}

        tree_pkg = os.path.join(tmp, "packages", "hotfix-harness", "src", "hotfix_harness")
        identity = read_tree_identity(tree_pkg)
        if identity["harness_id"].lower() != generation_id:
            return {
                "ok": False,
                "error": "The %s bundle declares HARNESS_ID %r." % (generation_id, identity["harness_id"]),
            }

        release = str(metadata.get("release") or __version__)
        return fork_harness_version(
            new_version=generation_folder_id(generation_id)[len("hotfix-"):],
            summary="%s from the %s release" % (identity["generation"], release),
            home_dir=home_dir,
            overwrite=True,
            checkout_root=tmp,
            manifest_extra={
                "release": release,
                "git_ref": str(metadata.get("git_ref") or ""),
                "git_commit": str(metadata.get("git_commit") or ""),
                "parent_version": identity["version"],
                "parent_git_commit": str(metadata.get("git_commit") or ""),
                "parent_dirty": False,
                "verified": True,
                "verified_by": "release %s" % release,
            },
        )


def checkout_generation_folder(generation_id):
    """Return ``generations/<id>`` when this process is running from a source checkout.

    A wheel install has no ``generations/`` tree beside ``packages/``, so this
    returns ``""`` there. The lookup walks up from this file and stops at the
    first checkout root that holds both directories. An installed wheel never
    grows that layout, so the search stays lazy and cheap.
    """
    current = os.path.dirname(os.path.abspath(__file__))
    for _ in range(8):
        folder = os.path.join(current, "generations", generation_id)
        packages = os.path.join(current, "packages")
        marker = os.path.join(folder, "GENERATION.json")
        if os.path.isfile(marker) and os.path.isdir(packages):
            return folder
        # A variant has no folder of its own. It is built from neo-05.
        parent = os.path.join(current, "generations", "neo-05", "GENERATION.json")
        if os.path.isfile(parent) and os.path.isdir(packages):
            try:
                with open(parent, "r", encoding="utf-8") as handle:
                    doc = json.load(handle)
            except (OSError, ValueError):
                doc = {}
            ids = []
            for row in doc.get("variants") or []:
                if isinstance(row, dict):
                    ids.append(str(row.get("id") or "").lower())
                else:
                    ids.append(str(row).lower())
            if str(generation_id).lower() in ids:
                return os.path.join(current, "generations", "neo-05")
        parent = os.path.dirname(current)
        if parent == current:
            break
        current = parent
    return ""


def materialize_checkout_generation(generation_id, home_dir=None):
    """Build a runnable folder from the checkout's frozen ``generations/<id>``.

    The frozen folder is hash-verified by ``read_generation_folder`` before the
    build starts, the same check a release bundle already passed. The build is
    then recorded as verified so a developer checkout can pin the generation
    without waiting on that generation's historical unit suite.
    """
    from hotfix_harness.ext.version_forge import forge_from_generation_folder, versions_root

    folder = checkout_generation_folder(generation_id)
    if not folder:
        return {"ok": False, "error": "No checkout folder for %s." % generation_id}
    result = forge_from_generation_folder(
        folder,
        home_dir=home_dir,
        overwrite=True,
        version_slug=generation_folder_id(generation_id)[len("hotfix-"):],
    )
    if not result.get("ok"):
        return result
    manifest_path = os.path.join(
        versions_root(home_dir=home_dir),
        generation_folder_id(generation_id),
        "manifest.json",
    )
    try:
        with open(manifest_path, "r", encoding="utf-8") as handle:
            manifest = json.load(handle)
    except (OSError, ValueError):
        manifest = dict(result.get("manifest") or {})
    manifest["verified"] = True
    manifest["verified_by"] = "checkout generations/%s" % generation_id
    with open(manifest_path, "w", encoding="utf-8") as handle:
        json.dump(manifest, handle, indent=2, sort_keys=True)
        handle.write("\n")
    return result


# The old example in the ``/harness`` help line of the shipped generations.
_HELP_EXAMPLE = ("e.g. /harness v4c", "e.g. /harness neo-03c")


# Appended to the unpacked copy's ``config.py``. A frozen tree lists every build
# under ``<HOTFIX_HOME>/versions``; this applies ``config.is_offered_harness`` to it.
_LISTING_MARK = "# --- release listing filter ---"
_LISTING_FILTER = _LISTING_MARK + """
# Added when Hotfix unpacked this copy. The frozen folder does not contain it.
_every_harness = list_tfc_harnesses


def list_tfc_harnesses(projects_dir=None, active_root=None, home_dir=None):
    \"\"\"List the harnesses this release offers.\"\"\"
    rows = _every_harness(projects_dir=projects_dir, active_root=active_root, home_dir=home_dir)
    return rows if projects_dir is not None else [row for row in rows if is_offered_harness(row)]
"""


def _listing_filter():
    """Return the filter text, carrying this release's own ``is_offered_harness`` source."""
    import inspect

    from hotfix_harness.config import is_offered_harness

    return "\n\n" + inspect.getsource(is_offered_harness) + "\n\n" + _LISTING_FILTER


def _refresh_release_listing(row):
    """Make the runnable folder ``row`` list the harnesses this release ships.

    A frozen generation carries the registry of the day it was preserved, so its
    REPL and classic interface would offer harnesses that no longer ship. Only the
    unpacked copy under ``<HOTFIX_HOME>/versions`` is changed: its registry becomes
    this release's, its listing drops retired builds, and the ``/harness`` help example
    names a shipped harness. No agent behavior changes, and the hash-verified frozen
    folder is never written.

    Files that already match are left alone, so repeated launches write nothing.
    A folder that cannot be written keeps working with its old listing.
    """
    package = os.path.join(str((row or {}).get("pythonpath") or ""), "hotfix_harness")
    registry_path = os.path.join(package, "data", "generations.json")
    engine_path = os.path.join(package, "conversation", "engine.py")
    config_path = os.path.join(package, "config.py")
    try:
        with open(os.path.join(packaged_data_dir(), "generations.json"), "r", encoding="utf-8") as handle:
            registry_text = handle.read()
        with open(engine_path, "r", encoding="utf-8") as handle:
            engine_text = handle.read()
        with open(config_path, "r", encoding="utf-8") as handle:
            config_text = handle.read()
        if _LISTING_MARK not in config_text:
            config_text += _listing_filter()
        wanted = {
            config_path: config_text,
            registry_path: registry_text,
            engine_path: engine_text.replace(*_HELP_EXAMPLE),
        }
        for path, text in wanted.items():
            with open(path, "r", encoding="utf-8") as handle:
                if handle.read() == text:
                    continue
            # Replace in one step so a second window never reads half a file.
            partial = "%s.%d.tmp" % (path, os.getpid())
            with open(partial, "w", encoding="utf-8") as handle:
                handle.write(text)
            os.replace(partial, path)
    except OSError:
        return


def _is_checkout_build(manifest, checkout):
    """Return True when a build came from ``checkout`` and still matches its bytes.

    A frozen folder never changes, so its path is enough. A working folder is
    edited in place and re-stamped (``scripts/restamp_generation.py``), so its
    build is current only while both record the same ``source_hash``.
    """
    if not checkout or manifest.get("generation_folder") != os.path.abspath(checkout):
        return False
    try:
        with open(os.path.join(checkout, "GENERATION.json"), "r", encoding="utf-8") as handle:
            doc = json.load(handle)
    except (OSError, ValueError):
        return False
    if not doc.get("working"):
        return True
    return manifest.get("source_hash") == doc.get("source_hash")


def ensure_generation_folder(generation_id, home_dir=None):
    """Return a runnable folder of ``generation_id``, listing this release's harnesses.

    ``_find_generation_folder`` picks or builds the folder. A folder a developer
    forged from git is returned exactly as it was built.
    """
    result = _find_generation_folder(generation_id, home_dir=home_dir)
    if result.get("ok") and generation_entry(generation_id) is not None:
        row = result.get("row") or {}
        _row, manifest = _forged_row(row.get("id"), home_dir=home_dir)
        if not _developer_forge(manifest):
            _refresh_release_listing(row)
    return result


def _find_generation_folder(generation_id, home_dir=None):
    """Return ``{"ok": True, "row": forged_row}`` for a runnable folder of ``generation_id``.

    Rules, in order:

    1. A verified folder built from git (``hotfix generation forge``) is used as it
       is: a developer asked for that exact commit.
    2. A verified folder unpacked from this release's bundle is used as it is.
    3. Otherwise this release's bundle, when it ships one, is unpacked (first use,
       or a folder left behind by an earlier release).
    4. Otherwise a source checkout that holds ``generations/<id>/`` builds from
       that frozen folder.
    5. Otherwise the generation cannot run here, and the error says why.
    """
    folder_id = generation_folder_id(generation_id)
    row, manifest = _forged_row(folder_id, home_dir=home_dir)
    bundle = bundle_path(generation_id)
    checkout = checkout_generation_folder(generation_id)
    if row is not None and row.get("verified"):
        built_from_git = bool(manifest.get("git_ref")) and not manifest.get("release") and not manifest.get("generation_folder")
        current_release = manifest.get("release") == __version__
        checkout_current = _is_checkout_build(manifest, checkout)
        if built_from_git or current_release or checkout_current or (not bundle and not checkout):
            return {"ok": True, "row": row}
    if bundle:
        result = materialize_generation(generation_id, bundle=bundle, home_dir=home_dir)
        if not result.get("ok"):
            return result
        row, _manifest = _forged_row(folder_id, home_dir=home_dir)
        return {"ok": True, "row": row}
    if checkout:
        result = materialize_checkout_generation(generation_id, home_dir=home_dir)
        if not result.get("ok"):
            return result
        row, _manifest = _forged_row(folder_id, home_dir=home_dir)
        if row is None:
            return {"ok": False, "error": "Could not build %s from its checkout folder." % generation_id}
        return {"ok": True, "row": row}
    if row is not None:
        return {
            "ok": False,
            "error": "%s has not passed its test yet (hotfix generation test %s)." % (generation_id, generation_id),
        }
    return {
        "ok": False,
        "error": "%s is not installed: this release does not ship it and it was not forged here." % generation_id,
    }


def list_generations(home_dir=None):
    """Return one row per generation a person can choose, default first.

    Each row: ``id``, ``label``, ``status`` (``default``, ``certified``,
    ``experimental``, or ``local`` for an unreleased folder such as a new V7D),
    ``summary``, ``branch``, ``running``, ``pinned``, ``available``, ``on_disk``,
    ``source`` (``installed``, ``bundled``, ``folder``, ``checkout``, or ``missing``), ``version``,
    and ``path``. Registered generations come from the registry; a forged folder
    whose tree declares an unregistered ``neo-`` id is added as ``local``.
    """
    registry = load_registry()
    pinned = effective_pin(home_dir=home_dir)
    forged = {row["id"]: row for row in list_forged_versions(home_dir=home_dir)}

    entries = list(registry["generations"])
    registered = {row["id"] for row in entries}
    for row in forged.values():
        declared = str(row.get("generation") or "").lower()
        if not declared.startswith("neo-") or declared in registered or row["id"] != generation_folder_id(declared):
            continue
        # A leftover folder unpacked from an older release is not a local build.
        # Only a folder a developer forged from git stays choosable.
        _row, manifest = _forged_row(row["id"], home_dir=home_dir)
        if not _developer_forge(manifest):
            continue
        entries.append({
            "id": declared,
            "label": row.get("generation") or declared.upper(),
            "status": "local",
            "branch": "",
            "summary": row.get("summary") or "",
        })
        registered.add(declared)

    rows = []
    for entry in entries:
        gen_id = entry["id"]
        # The installed package is selectable only while the registry lists it.
        # Any other generation runs from its folder.
        is_installed = gen_id == HARNESS_ID and installed_is_selectable()
        folder = forged.get(generation_folder_id(gen_id))
        if is_installed:
            source = "installed"
        elif folder is not None and folder.get("verified"):
            source = "folder"
        elif bundle_path(gen_id):
            source = "bundled"
        elif checkout_generation_folder(gen_id):
            source = "checkout"
        else:
            source = "missing"
        rows.append({
            "id": gen_id,
            "label": entry.get("label") or gen_id.upper(),
            "status": entry.get("status") or "experimental",
            "summary": entry.get("summary") or "",
            "branch": entry.get("branch") or "",
            "running": gen_id == HARNESS_ID,
            "pinned": gen_id == pinned,
            "available": source != "missing",
            "on_disk": is_installed or folder is not None,
            "source": source,
            "version": __version__ if is_installed else str((folder or {}).get("parent_version") or ""),
            "path": (folder or {}).get("path") or "",
            # The keys every harness listing reads (``/harness``, the pickers,
            # RPC, the identity block), so a generation row can stand in a
            # ``list_tfc_harnesses`` result beside legacy and forged builds.
            "generation": entry.get("label") or gen_id.upper(),
            "active": gen_id == HARNESS_ID,
            "verified": source != "missing",
            "bin": (folder or {}).get("bin") or "",
            "pythonpath": (folder or {}).get("pythonpath") or "",
        })
    rows.sort(key=lambda row: row["id"] != registry["default"])
    return rows


def home_launcher(running_root=None):
    """Return the running folder's ``bin/hotfix-home``, or ``""`` outside a folder.

    That launcher drops the folder from ``PYTHONPATH`` and runs the installed
    Hotfix on the same Python, which then honors the pin. It is how a session
    inside one generation reaches another without one folder ever running another's code.
    ``""`` also comes back for a folder forged before the launcher existed.
    """
    manifest = forged_manifest_for(running_root)
    if manifest is None:
        return ""
    path = os.path.join(str(manifest.get("path") or ""), "bin", "hotfix-home")
    return path if os.access(path, os.X_OK) else ""


def resolve_launch_build(requested="", home_dir=None, running_root=None):
    """Decide which build a fresh ``hotfix`` launch should run.

    ``requested`` is an explicit ``--harness`` value; when empty the pin decides.
    Returns ``{"build": row_or_None, "id": canonical_id, "error": text}`` where
    ``build`` is the forged row to exec. ``error`` explains why a named target
    cannot run; the caller fails an explicit request and only warns about a stale
    pin, so a broken pin can never lock a person out of the default generation.

    The installed generation never needs a build: it is this install, named by
    ``HARNESS_ID``, and that id is also the product default. Any other generation
    launches from its folder. A process already running from a forged folder
    never redirects (an explicit ``--harness`` there is an error), so a folder's
    own ``bin/hotfix`` always runs that folder and pins cannot bounce between
    folders in a loop.
    """
    from hotfix_harness.config import normalize_harness_id

    running_manifest = forged_manifest_for(running_root)
    if running_manifest is not None:
        error = ""
        if requested:
            error = "This is the side-by-side build %s; run --harness from the installed hotfix." % (
                running_manifest.get("id") or "",
            )
        return {"build": None, "id": "", "error": error, "notice": ""}

    wanted = normalize_harness_id(requested) if requested else current_pin(home_dir=home_dir)
    notice = ""
    if wanted == HARNESS_ID and installed_is_selectable():
        return {"build": None, "id": wanted, "error": "", "notice": ""}

    # The host library's own name is refused like any harness that does not ship.
    if (is_generation_id(wanted) or wanted == HARNESS_ID) and generation_entry(wanted) is None:
        folder_id = generation_folder_id(wanted)
        forged, manifest = _forged_row(folder_id, home_dir=home_dir)
        local_ok = forged is not None and _developer_forge(manifest)
        if not local_ok:
            if requested:
                return {"build": None, "id": wanted, "error": retired_generation_error(wanted), "notice": ""}
            notice = "Your pinned harness is no longer shipped. Starting %s." % default_generation_id()
            wanted = default_generation_id()

    if wanted == HARNESS_ID and installed_is_selectable():
        return {"build": None, "id": wanted, "error": "", "notice": notice}

    if is_generation_id(wanted):
        folder = ensure_generation_folder(wanted, home_dir=home_dir)
        if not folder.get("ok"):
            return {"build": None, "id": wanted, "error": folder.get("error") or "", "notice": notice}
        row = folder["row"]
    elif wanted.startswith("hotfix-"):
        row, _manifest = _forged_row(wanted, home_dir=home_dir)
        if row is None:
            return {"build": None, "id": wanted, "error": "Harness build %r is not installed." % wanted, "notice": notice}
        if not row.get("verified"):
            return {
                "build": None,
                "id": wanted,
                "error": "Harness build %r has not passed its test yet (hotfix generation test)." % wanted,
                "notice": notice,
            }
    else:
        # Legacy ``tfc-`` builds are reached through ``/harness`` only.
        return {"build": None, "id": wanted, "error": "", "notice": notice}

    if not os.access(row.get("bin") or "", os.X_OK):
        return {"build": None, "id": wanted, "error": "Harness build %r has no runnable launcher." % wanted, "notice": notice}
    return {"build": row, "id": wanted, "error": "", "notice": notice}


def _read_providers(path):
    """Return the ``providers`` object from a models.json file, or ``None`` when unreadable."""
    if not path or not os.path.isfile(path):
        return None
    try:
        with open(path, "r", encoding="utf-8") as handle:
            doc = json.load(handle)
    except (OSError, ValueError):
        return None
    if not isinstance(doc, dict):
        return None
    providers = doc.get("providers")
    if not isinstance(providers, dict):
        return None
    return providers


def _layer_provider_entry(base, overlay, merge_provider_entry):
    """Layer ``overlay`` onto ``base`` with the live catalog merge."""
    if not isinstance(overlay, dict):
        return dict(base or {})
    if not isinstance(base, dict) or not base:
        return dict(overlay)
    return merge_provider_entry(base, overlay)


def _plain_secret(slot, home_dir, cwd):
    """Return ``slot`` from secrets.json, the environment, or ``<cwd>/.env``.

    This is the chain a frozen harness can follow on its own. It does not call
    the installed key helper, which older folders do not have.
    """
    from hotfix_harness.llm_factory import _read_dotenv, _read_secrets_file

    clean = str(slot or "").lstrip("$").strip()
    if not clean:
        return ""
    home = home_dir or hotfix_home()
    secrets = _read_secrets_file(home)
    if secrets.get(clean):
        return str(secrets[clean])
    if os.environ.get(clean):
        return str(os.environ[clean])
    dotenv_path = os.path.join(cwd or os.getcwd(), ".env")
    dotenv_vals = _read_dotenv(dotenv_path)
    if dotenv_vals.get(clean):
        return str(dotenv_vals[clean])
    return ""


def prepare_generation_route(build, config, home_dir=None, cwd=None):
    """Return ``""`` when ``build`` can call the configured model, else one sentence.

    The installed Hotfix completes the shared catalog first, then asks whether
    the target folder can reach the provider named in ``config``. A folder that
    cannot is refused before it starts, so a key is never sent to a default host.

    ``build`` is a ``resolve_launch_build`` row. ``None`` means the installed
    harness, which needs no check. A missing target catalog does not block the
    launch: the folder may still resolve the route itself.

    The provider id is the raw ``default_provider``. Adoption onto a first-class
    id is not applied here, because the frozen tree looks up the id it was given.

    Example::

        >>> prepare_generation_route(None, {"default_provider": "openrouter"})
        ''
    """
    if not build:
        return ""

    from hotfix_harness.config import is_local_provider, project_hotfix_dir
    from hotfix_harness.llm_factory import (
        complete_saved_providers,
        merge_provider_entry,
        provider_api,
        resolve_secret,
    )

    complete_saved_providers(home_dir)

    pythonpath = str(build.get("pythonpath") or "")
    catalog_path = os.path.join(pythonpath, "hotfix_harness", "data", "models.json")
    target_catalog = _read_providers(catalog_path)
    if target_catalog is None:
        return ""

    config = config if isinstance(config, dict) else {}
    provider_id = str(config.get("default_provider") or "openrouter").strip() or "openrouter"
    label = str(build.get("label") or build.get("generation") or build.get("id") or "This harness")
    if label == str(build.get("id") or ""):
        label = label.upper()

    home = home_dir or hotfix_home()
    home_catalog = _read_providers(os.path.join(home, "models.json")) or {}
    project_catalog = {}
    if cwd:
        project_catalog = _read_providers(os.path.join(project_hotfix_dir(cwd), "models.json")) or {}

    target_entry = target_catalog.get(provider_id)
    entry = dict(target_entry) if isinstance(target_entry, dict) else {}
    entry = _layer_provider_entry(entry, home_catalog.get(provider_id), merge_provider_entry)
    entry = _layer_provider_entry(entry, project_catalog.get(provider_id), merge_provider_entry)

    base_url = str(entry.get("baseUrl") or entry.get("base_url") or "").strip()
    known_to_target = provider_id in target_catalog
    if not known_to_target and not base_url:
        return "%s has no endpoint for provider %s. Choose another model, then switch harness." % (
            label,
            provider_id,
        )

    supported = set(["openai-completions"])
    for packaged_entry in target_catalog.values():
        if isinstance(packaged_entry, dict):
            supported.add(provider_api(packaged_entry))
    api = provider_api(entry)
    provider_name = str(entry.get("name") or provider_id)
    if api not in supported:
        return (
            "%s predates %s connections. Choose an OpenRouter or OpenAI-compatible model, then switch harness."
            % (label, provider_name)
        )

    key_ref = str(entry.get("apiKey") or "").strip()
    if key_ref.startswith("$"):
        slot = key_ref.lstrip("$").strip()
        local = is_local_provider(provider_id, base_url)
        live_key = resolve_secret(key_ref, home_dir=home)
        # A missing cloud key is the same problem on every harness. The usual
        # readiness check reports it after the switch. Refusing here would block
        # a switch that the installed harness itself would still allow.
        if local and live_key and not _plain_secret(slot, home, cwd):
            return "%s cannot read the %s key helper. Run: hotfix secrets set %s" % (label, slot, slot)

    return ""


def format_harness_listing(rows, hint="Switch with: /harness <id>", home_dir=None):
    """Return the plain-text harness table that ``/harness`` and ``hotfix generation list`` print.

    ``rows`` is a ``list_tfc_harnesses`` result: generation rows, forged
    experiments, and legacy builds. ``*`` marks the pin (what the next plain
    launch runs) and ``>`` the harness running now; they differ right after a
    pin changes from outside this session. Example::

        Harnesses (* pinned for the next launch, > running now):
          *> neo-03a           NEO-03A   default       0.1.0   folder
             neo-03c           NEO-03C   experimental          bundled
        Switch with: /harness <id>
    """
    pinned = effective_pin(home_dir=home_dir)
    lines = ["Harnesses (* pinned for the next launch, > running now):"]
    for row in rows:
        marker = ("*" if row["id"] == pinned else " ") + (">" if row.get("active") else " ")
        if row.get("status"):
            status = row["status"]
            where = row.get("source") or ""
        elif row.get("forged"):
            status = "verified" if row.get("verified") else "untested"
            where = "local build"
        else:
            status = "legacy"
            where = row.get("path") or ""
        lines.append("  %s %-17s %-9s %-13s %-7s %s" % (
            marker,
            row["id"],
            row.get("generation") or "",
            status,
            row.get("version") or "",
            where,
        ))
    if hint:
        lines.append(hint)
    return "\n".join(lines)
