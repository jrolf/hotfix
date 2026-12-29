"""Closed worlds for a playtest.

A world is a private ``HOTFIX_HOME``, a private workspace, and any processes
the scenario starts (an MCP stub, a file server). The live batch runs that
whole product session inside one ephemeral container: the Textual pilot, the
session engine, the tools, and the stubs share one filesystem, and the host
only receives the record. Host worlds exist so the driver tests can run when
Docker or a model is down.

Nothing here mounts the real ``~/.hotfix``. ``destroy_world`` puts the process
environment back and stops the services.
"""

import hashlib
import json
import os
import shutil
import signal
import subprocess
import tempfile
import time
from urllib.parse import urlparse


class PlaytestError(RuntimeError):
    """A playtest could not be prepared or launched.

    The message names the missing piece (Docker, the image, a fixture) so the
    caller can fix it without reading a traceback.
    """


IMAGE_TAG = "hotfix-playtest"
CONTAINER_MEMORY = "8g"
CONTAINER_PIDS = "256"
# Docker label that records which source tree the image was built from.
IMAGE_TREE_LABEL = "hotfix.playtest.tree"


def key_state(scenario):
    """Return the session key state: ``ready``, ``in_hand``, or ``none``.

    ``world.key`` wins when it names one of those three states. The old
    ``world.no_key: true`` is treated as ``none``. A missing field is
    ``ready``, which is today's normal live session.
    """
    world = (scenario or {}).get("world") or {}
    named = str(world.get("key") or "").strip()
    if named in ("ready", "in_hand", "none"):
        return named
    if world.get("no_key"):
        return "none"
    return "ready"


def product_hides_key(scenario):
    """Return True when the product must not see the model key.

    ``none`` and ``in_hand`` both start the app without the key. Only
    ``in_hand`` lets the person paste it later.
    """
    return key_state(scenario) in ("none", "in_hand")


def installed_generation():
    """Return the generation id a plain launch runs, which is the registry default."""
    from hotfix_harness.generations import default_generation_id

    return default_generation_id()


def generation_source_hash(generation_id):
    """Return the frozen folder's ``source_hash``, or an empty string.

    The installed generation may also have a frozen folder. A missing folder
    is not an error: the record then carries the id and leaves the hash blank.
    """
    import json

    folder = os.path.join(repo_root(), "generations", str(generation_id or ""), "GENERATION.json")
    if not os.path.isfile(folder):
        return ""
    try:
        with open(folder, "r", encoding="utf-8") as handle:
            data = json.load(handle)
    except (OSError, ValueError):
        return ""
    return str(data.get("source_hash") or "")


def require_tested_libraries():
    """Refuse a playtest whose Python or libraries are not the tested set.

    There is no override. A session on another Textual, or on another Python,
    would record a screen that users of this release do not get.
    """
    from hotfix_coder.libraries import describe_drift, library_drift

    drift = library_drift()
    if not drift:
        return
    sentences = describe_drift(drift)
    raise PlaytestError(
        "This playtest is not running the tested libraries. %s From the checkout, run uv sync --all-packages and use .venv/bin/python."
        % " ".join(sentences)
    )


def library_versions():
    """Return the Python and library versions this process is running.

    A session record keeps these so a later reader can tell which libraries
    painted the screen. Missing packages are left blank.
    """
    import sys
    from importlib.metadata import PackageNotFoundError, version

    versions = {"python": sys.version.split()[0]}
    for name in ("textual", "rich", "thoughtflow"):
        try:
            versions[name] = version(name)
        except PackageNotFoundError:
            versions[name] = ""
    return versions


def tree_hash():
    """Return a short hash of the trees the playtest image copies.

    A live run compares this with the image label. A mismatch means the
    image was built from an older tree, and the run rebuilds it.
    """
    digest = hashlib.sha256()
    roots = [
        os.path.join(repo_root(), "packages", "hotfix-harness", "src"),
        os.path.join(repo_root(), "packages", "hotfix-coder", "src"),
        os.path.join(repo_root(), "packages", "hotfix-lite", "src"),
        os.path.join(repo_root(), "packages", "hotfix-studio", "src"),
        os.path.join(repo_root(), "packages", "hotfix-harness", "pyproject.toml"),
        os.path.join(repo_root(), "packages", "hotfix-coder", "pyproject.toml"),
        os.path.join(repo_root(), "packages", "hotfix-lite", "pyproject.toml"),
        os.path.join(repo_root(), "packages", "hotfix-studio", "pyproject.toml"),
        os.path.join(playtests_dir(), "Dockerfile"),
    ]
    for root in roots:
        if os.path.isfile(root):
            digest.update(root.encode("utf-8"))
            with open(root, "rb") as handle:
                digest.update(handle.read())
            continue
        if not os.path.isdir(root):
            continue
        for dirpath, dirnames, filenames in os.walk(root):
            dirnames[:] = [name for name in dirnames if name != "__pycache__"]
            for name in sorted(filenames):
                if not name.endswith((".py", ".json", ".md", ".tcss")):
                    continue
                path = os.path.join(dirpath, name)
                digest.update(os.path.relpath(path, root).encode("utf-8"))
                try:
                    with open(path, "rb") as handle:
                        digest.update(handle.read())
                except OSError:
                    continue
    return digest.hexdigest()


def package_root():
    """Return the ``hotfix-coder`` package root (the directory that holds ``playtests/``)."""
    here = os.path.dirname(os.path.abspath(__file__))
    return os.path.abspath(os.path.join(here, "..", "..", ".."))


def repo_root():
    """Return the Hotfix monorepo root that contains ``packages/hotfix-harness``."""
    return os.path.abspath(os.path.join(package_root(), "..", ".."))


def playtests_dir():
    """Return the directory of scenarios and fixtures.

    Inside a container the launcher sets ``HOTFIX_PLAYTEST_DATA`` to the
    mounted source tree so a dev run plays the working copy. A built image
    falls back to the copy baked in at ``/opt/hotfix-playtests``.
    """
    override = os.environ.get("HOTFIX_PLAYTEST_DATA") or ""
    if override and os.path.isdir(override):
        return os.path.abspath(override)
    return os.path.join(package_root(), "playtests")


def inside_container():
    """Return True when this process is the one Docker started."""
    return os.environ.get("HOTFIX_PLAYTEST_INSIDE") == "1"


def ignore_dropbox(path):
    """Mark ``path`` so Dropbox does not sync it.

    The workstation rule is to set this before any playtest file is written.
    On a machine without ``xattr`` the call is a no-op; the files are still
    written. The directory is created first so the attribute has a target.
    """
    os.makedirs(path, exist_ok=True)
    try:
        subprocess.run(
            ["xattr", "-w", "com.dropbox.ignored", "1", path],
            check=False,
            capture_output=True,
            text=True,
        )
    except OSError:
        return


def rev_parse(ref):
    """Return the commit SHA for ``ref``, or an empty string when git cannot resolve it."""
    try:
        completed = subprocess.run(
            ["git", "-C", repo_root(), "rev-parse", ref],
            check=False,
            capture_output=True,
            text=True,
            timeout=10,
        )
    except (OSError, subprocess.SubprocessError):
        return ""
    if completed.returncode != 0:
        return ""
    return (completed.stdout or "").strip()


def git_sha():
    """Return the Hotfix git SHA, or ``unknown`` when this tree is not a checkout."""
    try:
        completed = subprocess.run(
            ["git", "-C", repo_root(), "rev-parse", "HEAD"],
            check=False,
            capture_output=True,
            text=True,
            timeout=10,
        )
    except (OSError, subprocess.SubprocessError):
        return "unknown"
    if completed.returncode != 0:
        return "unknown"
    return (completed.stdout or "").strip() or "unknown"


def default_cache_dir():
    """Return the host directory for raw run records.

    ``HOTFIX_PLAYTEST_CACHE`` wins. Otherwise a checkout that lives under a
    directory named ``HOTFIX`` uses ``HOTFIX/cache/playtests``. Anywhere else
    uses ``./playtest-cache`` so the module never writes to a guessed home.
    """
    override = os.environ.get("HOTFIX_PLAYTEST_CACHE")
    if override:
        return os.path.abspath(override)
    current = repo_root()
    while True:
        parent = os.path.dirname(current)
        if os.path.basename(current) == "HOTFIX":
            return os.path.join(current, "cache", "playtests")
        if parent == current:
            break
        current = parent
    return os.path.abspath("playtest-cache")


def default_vault_dir():
    """Return the durable debrief vault, outside ``repos/``.

    ``HOTFIX_PLAYTEST_VAULT`` wins. Next to a ``HOTFIX`` checkout the vault is
    ``HOTFIX/playtest-vault``. Otherwise it is ``./playtest-vault``.
    """
    override = os.environ.get("HOTFIX_PLAYTEST_VAULT")
    if override:
        return os.path.abspath(override)
    current = repo_root()
    while True:
        parent = os.path.dirname(current)
        if os.path.basename(current) == "HOTFIX":
            return os.path.join(current, "playtest-vault")
        if parent == current:
            break
        current = parent
    return os.path.abspath("playtest-vault")


def resolve_fixture(name, scenario_path):
    """Return the absolute fixture directory for a scenario ``fixture`` value.

    A bare name such as ``calc`` is ``playtests/fixtures/calc``. A relative
    path is resolved from the scenario file, which is how a one-off fixture
    can sit beside its scenario.
    """
    text = str(name or "").strip()
    if not text:
        return ""
    if os.path.isabs(text) or text.startswith("."):
        base = os.path.dirname(os.path.abspath(scenario_path or "")) or os.getcwd()
        return os.path.abspath(os.path.join(base, text))
    return os.path.join(playtests_dir(), "fixtures", text)


def rewrite_loopback(url):
    """Point a localhost model URL at the host when called from inside Docker.

    Docker Desktop publishes the host as ``host.docker.internal``. The port
    stays the same, so a workstation policy that allows ``8080`` still matches
    once the agent is configured with the rewritten URL.
    """
    if not url or not inside_container():
        return url
    parsed = urlparse(url)
    host = (parsed.hostname or "").lower()
    if host not in ("localhost", "127.0.0.1"):
        return url
    return url.replace(host, "host.docker.internal", 1)


def seed_provider(home, provider, base_url, model_id):
    """Write a ``models.json`` override into the world home.

    The packaged catalog entry is copied whole and then given this base URL,
    because a home ``models.json`` replaces the provider rather than merging
    fields. The scenario model is appended when the catalog does not list it.
    """
    if not provider or not base_url:
        return
    catalog_path = os.path.join(
        repo_root(),
        "packages",
        "hotfix-harness",
        "src",
        "hotfix_harness",
        "data",
        "models.json",
    )
    entry = {
        "name": provider,
        "baseUrl": base_url,
        "api": "openai-completions",
        "apiKey": "local",
        "models": [],
    }
    if os.path.isfile(catalog_path):
        try:
            with open(catalog_path, "r", encoding="utf-8") as handle:
                catalog = json.load(handle)
            packaged = ((catalog.get("providers") or {}).get(provider)) or {}
            if packaged:
                entry = dict(packaged)
                entry["baseUrl"] = base_url
        except (OSError, ValueError):
            pass
    models = list(entry.get("models") or [])
    if model_id and not any(str(item.get("id") or "") == model_id for item in models):
        models.append({"id": model_id, "name": model_id, "reasoning": True})
    entry["models"] = models
    path = os.path.join(home, "models.json")
    with open(path, "w", encoding="utf-8") as handle:
        json.dump({"providers": {provider: entry}}, handle, indent=2, sort_keys=True)
        handle.write("\n")


def capture_tree(workspace):
    """Return ``{relative path: sha256}`` for the workspace, skipping VCS and caches.

    The fact sheet diffs two records to see which files the session actually
    changed. ``.git`` and the project meta dirs are left out so a harness
    bookkeeping write is not reported as the person's work.
    """
    manifest = {}
    if not workspace or not os.path.isdir(workspace):
        return manifest
    skip = {".git", ".hotfix", ".tfc", "__pycache__", ".pytest_cache"}
    for dirpath, dirnames, filenames in os.walk(workspace):
        dirnames[:] = [name for name in dirnames if name not in skip]
        for name in filenames:
            full = os.path.join(dirpath, name)
            rel = os.path.relpath(full, workspace)
            try:
                with open(full, "rb") as handle:
                    digest = hashlib.sha256(handle.read()).hexdigest()
            except OSError:
                continue
            manifest[rel] = digest
    return manifest


def changed_paths(before, after):
    """Return workspace paths whose bytes differ between two records."""
    changed = []
    for rel, digest in after.items():
        if before.get(rel) != digest:
            changed.append(rel)
    changed.sort()
    return changed


def _init_git(workspace):
    """Make the workspace a tiny git repo so the harness treats it as a project.

    Config is local to this repo. The global git config is never touched.
    """
    subprocess.run(["git", "init", "-q"], cwd=workspace, check=False, capture_output=True)
    subprocess.run(
        ["git", "config", "user.email", "playtest@example.com"],
        cwd=workspace,
        check=False,
        capture_output=True,
    )
    subprocess.run(
        ["git", "config", "user.name", "Playtest"],
        cwd=workspace,
        check=False,
        capture_output=True,
    )
    subprocess.run(["git", "add", "-A"], cwd=workspace, check=False, capture_output=True)
    subprocess.run(
        ["git", "commit", "-qm", "playtest fixture", "--allow-empty"],
        cwd=workspace,
        check=False,
        capture_output=True,
    )


def _expand(value, world):
    """Replace ``{workspace}`` style tokens in one command argument."""
    text = str(value)
    replacements = {
        "{workspace}": world["workspace"],
        "{home}": world["home"],
        "{record}": world["record_dir"],
        "{root}": world["root"],
        "{fixtures}": os.path.join(playtests_dir(), "fixtures"),
    }
    for token, concrete in replacements.items():
        text = text.replace(token, concrete)
    return text


def _cwd(world, cwd_key):
    """Resolve a service or probe cwd token to a directory inside the world."""
    key = cwd_key or "workspace"
    if key == "workspace":
        return world["workspace"]
    if key == "record":
        return world["record_dir"]
    return _expand(key, world)


def _start_services(scenario, world):
    """Start each declared service.

    The log file path is created first so a probe can see the stub even
    before the agent has called it. Processes are their own session so
    ``destroy_world`` can signal the group. Each process is recorded before
    the next one starts, and a failed launch closes its log handle.
    """
    for spec in scenario.get("services") or []:
        argv = [_expand(part, world) for part in (spec.get("argv") or [])]
        if not argv:
            raise PlaytestError("A service is missing argv.")
        cwd = _cwd(world, spec.get("cwd"))
        env = dict(os.environ)
        for key, value in (spec.get("env") or {}).items():
            env[str(key)] = _expand(value, world)
        log_path = spec.get("log")
        handle = None
        try:
            if log_path:
                log_path = _expand(log_path, world)
                os.makedirs(os.path.dirname(log_path) or ".", exist_ok=True)
                handle = open(log_path, "a", encoding="utf-8")
            else:
                handle = subprocess.DEVNULL
            proc = subprocess.Popen(
                argv,
                cwd=cwd,
                env=env,
                stdout=handle,
                stderr=subprocess.STDOUT,
                start_new_session=True,
            )
        except Exception:
            if handle not in (None, subprocess.DEVNULL):
                handle.close()
            raise
        item = {"proc": proc, "handle": handle, "name": spec.get("name") or argv[0]}
        world.setdefault("services", []).append(item)
    if world.get("services"):
        time.sleep(0.3)


def prepare_world(scenario, record_dir, scenario_path=""):
    """Create the closed world and return a dict the driver keeps until destroy.

    Host runs use a temp directory. A process already inside Docker uses
    ``/playtest/world``, which is the container's own disk and is thrown away
    with the container. The record directory is the only path that has to
    survive, and the caller created it on the host mount.
    """
    os.makedirs(record_dir, exist_ok=True)
    if inside_container():
        root = "/playtest/world"
        if os.path.isdir(root):
            shutil.rmtree(root)
        os.makedirs(root, exist_ok=True)
    else:
        root = tempfile.mkdtemp(prefix="hotfix-playtest-")
    home = os.path.join(root, "home")
    workspace = os.path.join(root, "workspace")
    os.makedirs(home, exist_ok=True)
    os.makedirs(workspace, exist_ok=True)

    saved = {
        "HOTFIX_HOME": os.environ.get("HOTFIX_HOME"),
        "TFC_HOME": os.environ.get("TFC_HOME"),
    }
    os.environ["HOTFIX_HOME"] = home
    os.environ.pop("TFC_HOME", None)

    world = {
        "root": root,
        "home": home,
        "workspace": workspace,
        "record_dir": os.path.abspath(record_dir),
        "saved_env": saved,
        "services": [],
        "image_id": os.environ.get("HOTFIX_PLAYTEST_IMAGE") or "host",
        "git_sha": os.environ.get("HOTFIX_PLAYTEST_SHA") or git_sha(),
        "harness_variant": os.environ.get("HOTFIX_PLAYTEST_HARNESS") or "",
        "generation_id": os.environ.get("HOTFIX_PLAYTEST_HARNESS") or "",
        "source_hash": os.environ.get("HOTFIX_PLAYTEST_SOURCE_HASH") or "",
    }
    try:
        fixture = resolve_fixture((scenario.get("world") or {}).get("fixture") or "", scenario_path)
        if fixture:
            if not os.path.isdir(fixture):
                raise PlaytestError("Fixture directory does not exist: %s" % fixture)
            for name in os.listdir(fixture):
                source = os.path.join(fixture, name)
                target = os.path.join(workspace, name)
                if os.path.isdir(source):
                    shutil.copytree(source, target)
                else:
                    shutil.copy2(source, target)
        _init_git(workspace)
        world_spec = scenario.get("world") or {}
        # A returning session has already chosen a language. A first run has not,
        # so the splash can ask. Scripted proofs are returning sessions.
        if not world_spec.get("first_run"):
            language = str(world_spec.get("language") or "en")
            with open(os.path.join(home, "settings.json"), "w", encoding="utf-8") as handle:
                json.dump({"language": language}, handle)
                handle.write("\n")
        agent = scenario.get("agent") or {}
        if agent.get("mode") != "scripted" and key_state(scenario) == "ready":
            base_url = rewrite_loopback(agent.get("base_url") or "")
            if base_url:
                seed_provider(home, agent.get("provider") or "", base_url, agent.get("model") or "")
        if world_spec.get("model_stub"):
            stub = os.path.join(playtests_dir(), "fixtures", "model_stub", "stub.py")
            scenario = dict(scenario)
            services = list(scenario.get("services") or [])
            services.append({
                "name": "model-stub",
                "argv": ["python3", stub],
                "cwd": "workspace",
                "env": {"STUB_PORT": "8765"},
            })
            scenario["services"] = services
        _start_services(scenario, world)
    except Exception:
        destroy_world(world)
        raise
    return world


def destroy_world(world):
    """Stop services, restore the environment, and delete a host temp root.

    Inside Docker the container exit deletes the world, so the root is left
    in place. A host temp root is removed. The record directory is never
    removed here; it lives on the caller's mount.
    """
    if not world:
        return
    for item in world.get("services") or []:
        proc = item.get("proc")
        if proc is not None and proc.poll() is None:
            try:
                os.killpg(proc.pid, signal.SIGTERM)
            except OSError:
                proc.terminate()
            try:
                proc.wait(timeout=3)
            except subprocess.TimeoutExpired:
                try:
                    os.killpg(proc.pid, signal.SIGKILL)
                except OSError:
                    proc.kill()
        handle = item.get("handle")
        if handle not in (None, subprocess.DEVNULL):
            try:
                handle.close()
            except OSError:
                pass
    saved = world.get("saved_env") or {}
    for key, value in saved.items():
        if value is None:
            os.environ.pop(key, None)
        else:
            os.environ[key] = value
    root = world.get("root") or ""
    if root and root != "/playtest/world" and os.path.isdir(root):
        shutil.rmtree(root, ignore_errors=True)


def run_probes(world, probes):
    """Run the scenario probes inside the world and return their facts.

    Each probe is ``{"argv": [...], "cwd": "workspace"}``. The exit code and
    the combined output are kept verbatim so the debrief can quote them. A
    probe that passes is still recorded. It does not end the debrief.
    """
    results = []
    for probe in probes or []:
        argv = [_expand(part, world) for part in (probe.get("argv") or [])]
        cwd = _cwd(world, probe.get("cwd"))
        if not argv:
            results.append({"argv": [], "exit": 1, "output": "Probe is missing argv."})
            continue
        try:
            completed = subprocess.run(
                argv,
                cwd=cwd,
                check=False,
                capture_output=True,
                text=True,
                timeout=float(probe.get("timeout_s") or 30),
            )
            output = ((completed.stdout or "") + (completed.stderr or "")).strip()
            code = int(completed.returncode)
        except (OSError, subprocess.SubprocessError) as exc:
            output = str(exc)
            code = 1
        results.append({"argv": argv, "exit": code, "output": output})
    return results


def docker_status():
    """Return ``(ready, detail)`` for the local Docker daemon."""
    if shutil.which("docker") is None:
        return False, "docker CLI binary not found on PATH."
    try:
        completed = subprocess.run(
            ["docker", "info"],
            check=False,
            capture_output=True,
            text=True,
            timeout=30,
        )
    except (OSError, subprocess.SubprocessError) as exc:
        return False, str(exc)
    if completed.returncode != 0:
        detail = (completed.stderr or completed.stdout or "docker info failed").strip()
        line = detail.splitlines()[-1] if detail else "docker info failed"
        return False, line
    return True, "docker daemon is reachable"


def image_present(tag=IMAGE_TAG):
    """Return True when ``tag`` is already built locally."""
    try:
        completed = subprocess.run(
            ["docker", "image", "inspect", tag],
            check=False,
            capture_output=True,
            text=True,
            timeout=20,
        )
    except (OSError, subprocess.SubprocessError):
        return False
    return completed.returncode == 0


def image_tree_label(tag=IMAGE_TAG):
    """Return the source-tree hash stamped on the image, or an empty string."""
    try:
        completed = subprocess.run(
            [
                "docker", "image", "inspect",
                "--format", "{{index .Config.Labels \"%s\"}}" % IMAGE_TREE_LABEL,
                tag,
            ],
            check=False,
            capture_output=True,
            text=True,
            timeout=20,
        )
    except (OSError, subprocess.SubprocessError):
        return ""
    if completed.returncode != 0:
        return ""
    label = (completed.stdout or "").strip()
    if label == "<no value>":
        return ""
    return label


def image_is_current(tag=IMAGE_TAG):
    """Return True when the image exists and was built from the current tree."""
    if not image_present(tag):
        return False
    return image_tree_label(tag) == tree_hash()


def image_id(tag=IMAGE_TAG):
    """Return the image id, or an empty string when the image is absent."""
    try:
        completed = subprocess.run(
            ["docker", "image", "inspect", "--format", "{{.Id}}", tag],
            check=False,
            capture_output=True,
            text=True,
            timeout=20,
        )
    except (OSError, subprocess.SubprocessError):
        return ""
    if completed.returncode != 0:
        return ""
    return (completed.stdout or "").strip()


def build_image(tag=IMAGE_TAG):
    """Build ``hotfix-playtest`` from ``playtests/Dockerfile``.

    The build context is the monorepo root so the image can install both
    ``hotfix-harness`` and ``hotfix-coder``. Output streams to the terminal.
    """
    dockerfile = os.path.join(playtests_dir(), "Dockerfile")
    if not os.path.isfile(dockerfile):
        raise PlaytestError("Dockerfile is missing: %s" % dockerfile)
    completed = subprocess.run(
        [
            "docker", "build",
            "-f", dockerfile,
            "-t", tag,
            "--label", "%s=%s" % (IMAGE_TREE_LABEL, tree_hash()),
            repo_root(),
        ],
        check=False,
    )
    if completed.returncode != 0:
        raise PlaytestError("docker build failed for %s." % tag)
    return tag


def playtest_relative(scenario_path):
    """Return ``scenario_path`` relative to the playtests directory.

    Docker mounts that directory at ``/playtest/data``. Checked-in scenarios
    live in ``scenarios/``. A generated draw lives in ``generated/<batch>/``
    and uses the same mount, so a random batch does not have to be copied
    into the acceptance set before it can run. A path outside the playtests
    directory is refused. The container would not be able to read it, and a
    host path must not be rewritten into a guess.
    """
    root = playtests_dir()
    absolute = os.path.abspath(scenario_path)
    relative = os.path.relpath(absolute, root)
    if relative.startswith("..") or relative == os.pardir:
        raise PlaytestError(
            "Docker playtests run a scenario from %s. %s is somewhere else."
            % (root, scenario_path)
        )
    return relative.replace(os.sep, "/")


def container_name(batch_id, scenario_path):
    """Return a Docker name for this session so a deadline can kill that container.

    The name is derived from the batch id and the scenario file. Characters
    Docker rejects are replaced. The same inputs always produce the same
    name, which is what ``docker kill`` needs when the run outlives the cap.
    """
    stem = os.path.splitext(os.path.basename(scenario_path or "session"))[0]
    raw = "playtest-%s-%s" % (batch_id or "batch", stem or "session")
    cleaned = []
    for char in raw:
        if char.isalnum() or char in "_.-":
            cleaned.append(char)
        else:
            cleaned.append("-")
    name = "".join(cleaned).strip("-.") or "playtest"
    return name[:63]


def session_deadline_s(scenario):
    """Return the container kill time: the persona cap plus three minutes.

    The persona stops itself at ``max_seconds`` (``minutes * 60`` on a
    generated scenario). The extra 180 seconds is slack for the last turn,
    the probes, and the debrief writer. A missing cap uses the persona
    default of 10 minutes, plus that same slack.
    """
    person = (scenario or {}).get("person") or {}
    try:
        cap = float(person.get("max_seconds") or 0)
    except (TypeError, ValueError):
        cap = 0
    if cap <= 0:
        cap = 600
    return cap + 180


def docker_run_argv(scenario_path, record_dir, vault_dir, batch_id, tag=IMAGE_TAG, generation_id="", no_key=False, key=None):
    """Return the ``docker run`` argv for one scenario.

    The container gets the source tree read-only, the record directory, and
    the vault. It does not get the Docker socket or the real home directory.
    Memory and pid caps keep one playtest from taking the machine down.
    The container runs ``/playtest/record/scenario.json``, the merged
    scenario the host wrote onto the record mount. ``--origin`` is the
    original file under ``/playtest/data/...``, which is how a relative
    fixture still resolves from the scenario's own directory.

    The harness and the coder package both come from the mounted source
    tree. A generation other than the installed one is opened from its
    frozen folder under that same mount. ``generation_id`` is recorded on
    the session. An empty id means the installed generation.
    """
    relative = playtest_relative(scenario_path)
    data_dir = playtests_dir()
    source = repo_root()
    chosen = generation_id or installed_generation()
    source_hash = generation_source_hash(chosen)
    return [
        "docker",
        "run",
        "--rm",
        "--name",
        container_name(batch_id, scenario_path),
        "--memory",
        CONTAINER_MEMORY,
        "--pids-limit",
        CONTAINER_PIDS,
        "--network",
        "bridge",
        "--add-host",
        "host.docker.internal:host-gateway",
        "-e",
        "HOTFIX_PLAYTEST_INSIDE=1",
        "-e",
        "HOTFIX_HOME=/playtest/home",
        "-e",
        "HOTFIX_PLAYTEST_SHA=%s" % git_sha(),
        "-e",
        "HOTFIX_PLAYTEST_HARNESS=%s" % chosen,
        "-e",
        "HOTFIX_PLAYTEST_SOURCE_HASH=%s" % source_hash,
        "-e",
        "HOTFIX_PLAYTEST_IMAGE=%s" % (image_id(tag) or tag),
        "-e",
        "HOTFIX_PLAYTEST_DATA=/opt/hotfix-src/packages/hotfix-coder/playtests",
        "-e",
        "PYTHONPATH=/opt/hotfix-src/packages/hotfix-harness/src:/opt/hotfix-src/packages/hotfix-coder/src",
        # Pass the name only. Docker copies the value from this process.
        # The scenario file never contains the key. A keyless setup session
        # gets the persona key under a different name, so the product cannot
        # treat the machine as already connected.
        "-e",
        "HOTFIX_PLAYTEST_PERSONA_KEY" if (no_key or key in ("none", "in_hand")) else "OPENROUTER_API_KEY",
        "-v",
        "%s:/opt/hotfix-src:ro" % source,
        "-v",
        "%s:/playtest/data:ro" % data_dir,
        "-v",
        "%s:/playtest/record" % os.path.abspath(record_dir),
        "-v",
        "%s:/playtest/vault" % os.path.abspath(vault_dir),
        tag,
        "run",
        "/playtest/record/scenario.json",
        "--origin",
        "/playtest/data/%s" % relative,
        "--record",
        "/playtest/record",
        "--vault",
        "/playtest/vault",
        "--batch-id",
        batch_id,
        "--inside",
    ]


def launch_docker(scenario_path, record_dir, vault_dir, batch_id, tag=IMAGE_TAG, deadline_s=None, generation_id="", no_key=False, key=None):
    """Run one scenario inside Docker and return when the container exits.

    The debrief is written onto the vault mount by the in-container process.
    A missing daemon or a missing image is a ``PlaytestError`` with the next
    command to run. The scenario is not silently replayed on the host.
    ``playtest_relative`` runs first so a path outside the playtests tree
    fails before Docker is asked to start.

    ``deadline_s`` is the outer wall clock. When the container is still
    running at that time it is killed, and the error says so, so the batch
    can record a timeout and start the next session. Omit it and the call
    waits until Docker itself returns.
    """
    playtest_relative(scenario_path)
    ready, detail = docker_status()
    if not ready:
        raise PlaytestError(detail)
    if not image_is_current(tag):
        # A missing image, or one built from an older tree, is rebuilt here
        # so a live run cannot silently test yesterday's interface.
        build_image(tag)
    os.makedirs(record_dir, exist_ok=True)
    os.makedirs(vault_dir, exist_ok=True)
    argv = docker_run_argv(
        scenario_path, record_dir, vault_dir, batch_id, tag=tag, generation_id=generation_id, no_key=no_key, key=key,
    )
    name = container_name(batch_id, scenario_path)
    if deadline_s is None:
        completed = subprocess.run(argv, check=False)
        code = completed.returncode
        killed = False
    else:
        code, killed = _run_container(argv, name, float(deadline_s))
    if killed:
        raise PlaytestError(
            "Playtest container exceeded %s seconds and was killed." % int(float(deadline_s))
        )
    if code != 0:
        raise PlaytestError("Playtest container exited %s." % code)
    return code


def _run_container(argv, name, deadline_s):
    """Start ``argv`` and return ``(exit_code, killed)``.

    ``killed`` is True when the process was still running at ``deadline_s``
    and ``docker kill`` was sent. The exit code after a kill is not treated
    as a normal container failure. The caller raises a timeout instead.
    """
    process = subprocess.Popen(argv)
    try:
        code = process.wait(timeout=deadline_s)
        return code, False
    except subprocess.TimeoutExpired:
        subprocess.run(["docker", "kill", name], check=False)
        try:
            process.wait(timeout=30)
        except subprocess.TimeoutExpired:
            process.kill()
            process.wait(timeout=10)
        return process.returncode or 1, True
