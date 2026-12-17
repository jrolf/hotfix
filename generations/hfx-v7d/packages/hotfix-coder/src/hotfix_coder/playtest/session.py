"""Run one scenario or a batch, then write the debrief.

This is the loop the CLI and the tests call. Docker scenarios are handed to
a container unless this process is already inside one. The container runs
this same function with ``--inside``. Host scenarios, and the in-container
half of a Docker scenario, prepare a world, drive the TUI, probe, write the
fact sheet, and write the debrief.
"""

import copy
import json
import os
import re
import threading
import time

from hotfix_coder.playtest.debrief import recent_debrief_lines, write_across, write_debrief
from hotfix_coder.playtest.driver import drive
from hotfix_coder.playtest.facts import build_facts, write_record
from hotfix_coder.playtest.policies import make_complete_fn, make_policy
from hotfix_coder.playtest.scripted import ScriptedConversationLLM, compile_replies
from hotfix_coder.playtest.world import (
    PlaytestError,
    default_cache_dir,
    default_vault_dir,
    destroy_world,
    ignore_dropbox,
    inside_container,
    launch_docker,
    prepare_world,
    run_probes,
    session_deadline_s,
)


def load_scenario(path):
    """Read a scenario JSON file and return the dict."""
    with open(path, "r", encoding="utf-8") as handle:
        data = json.load(handle)
    if not isinstance(data, dict):
        raise PlaytestError("Scenario must be a JSON object: %s" % path)
    return data


def write_resolved_scenario(scenario, record_dir):
    """Write the scenario the container will run, without any API key.

    The batch merges the writer pin on the host. Docker used to reload the
    original file and lose that pin. The record directory is mounted in the
    container, so this file is what ``run`` opens there. ``api_key_env``
    stays. A key copied onto the dict is removed before the file is written.
    """
    cleaned = copy.deepcopy(scenario or {})
    for block_name in ("agent", "writer"):
        block = cleaned.get(block_name)
        if isinstance(block, dict):
            block.pop("api_key", None)
    person = cleaned.get("person") or {}
    model = person.get("model")
    if isinstance(model, dict):
        model.pop("api_key", None)
    os.makedirs(record_dir, exist_ok=True)
    path = os.path.join(record_dir, "scenario.json")
    with open(path, "w", encoding="utf-8") as handle:
        json.dump(cleaned, handle, indent=2)
        handle.write("\n")
    return path


def run_scenario(
    scenario_path,
    cache_dir=None,
    vault_dir=None,
    batch_id="",
    inside=False,
    record_dir="",
    complete_fn=None,
    writer_fn=None,
    scenario=None,
    origin="",
):
    """Run one scenario and return the debrief path.

    ``scenario`` overrides the file when a batch has already merged defaults.
    ``origin`` is the original scenario path, used for fixture lookup when
    the file being run is the merged copy in the record directory.
    ``complete_fn`` and ``writer_fn`` are test injections. Live runs build
    them from the model pins.
    """
    path = os.path.abspath(scenario_path)
    if scenario is None:
        scenario = load_scenario(path)
    scenario_id = str(scenario.get("id") or os.path.splitext(os.path.basename(path))[0])
    batch = batch_id or time.strftime("%Y%m%d-%H%M%S")
    cache = os.path.abspath(cache_dir or default_cache_dir())
    vault = os.path.abspath(vault_dir or default_vault_dir())
    ignore_dropbox(cache)
    ignore_dropbox(vault)
    record = record_dir or os.path.join(cache, batch, scenario_id)
    os.makedirs(record, exist_ok=True)
    debrief_path = os.path.join(vault, "debriefs", batch, "%s.md" % scenario_id)

    kind = str((scenario.get("world") or {}).get("kind") or "host")
    # Resolve the key before HOTFIX_HOME points at the empty world, and before
    # Docker is started, so the lookup can still see the real secrets file.
    inserted_key = _lend_openrouter_key(scenario)
    world = None
    try:
        if kind == "docker" and not inside and not inside_container():
            write_resolved_scenario(scenario, record)
            launch_docker(
                path,
                record,
                vault,
                batch,
                deadline_s=session_deadline_s(scenario),
            )
            if not os.path.isfile(debrief_path):
                raise PlaytestError("The container finished without a debrief at %s." % debrief_path)
            return debrief_path

        fixture_path = origin or path
        world = prepare_world(scenario, record, scenario_path=fixture_path)
        policy = make_policy(scenario, complete_fn=complete_fn)
        engine = build_engine(scenario, world)
        digest = _oracle_digest(scenario, world["workspace"])
        session_record = drive(
            engine,
            policy,
            scenario,
            workspace=world["workspace"],
            home=world["home"],
            workspace_digest=digest,
        )
        session_record["git_sha"] = world["git_sha"]
        session_record["harness_variant"] = world.get("harness_variant") or ""
        session_record["image_id"] = world["image_id"]
        session_record["probes"] = run_probes(world, scenario.get("probes") or [])
        facts = build_facts(session_record)
        write_record(session_record, facts, record)
        prior = recent_debrief_lines(vault, scenario.get("tags") or [])
        writer = writer_fn or _writer_from_pin(scenario.get("writer") or {})
        return write_debrief(session_record, facts, debrief_path, prior_lines=prior, writer_fn=writer)
    finally:
        destroy_world(world)
        if inserted_key:
            os.environ.pop("OPENROUTER_API_KEY", None)


def run_batch(batch_path, cache_dir=None, vault_dir=None, complete_fn=None, writer_fn=None):
    """Run every scenario in a batch file and return the debrief paths.

    A Docker scenario inside the batch is launched in its own container, one
    at a time. A session that fails is recorded and the next scenario still
    runs. ``batch.log`` is appended as soon as each session ends, so a crash
    later in the night still leaves the earlier lines. ``failures.md`` is
    rewritten after each failure. ``across.md`` is written at the end and
    names both the sessions that finished and the ones that failed.

    The returned list is only the debriefs that were written. A failure does
    not raise, because one bad container must not end the batch.
    """
    path = os.path.abspath(batch_path)
    with open(path, "r", encoding="utf-8") as handle:
        document = json.load(handle)
    batch_id = str(document.get("id") or time.strftime("%Y%m%d-%H%M%S"))
    defaults = document.get("defaults") or {}
    cache = os.path.abspath(cache_dir or default_cache_dir())
    vault = os.path.abspath(vault_dir or default_vault_dir())
    debrief_paths = []
    scenario_ids = []
    failures = []
    items = document.get("scenarios") or []
    for item in items:
        scenario_path = item if os.path.isabs(item) else os.path.join(os.path.dirname(path), item)
        started = time.monotonic()
        try:
            scenario = apply_defaults(load_scenario(scenario_path), defaults)
        except (OSError, ValueError, PlaytestError) as exc:
            scenario_id = os.path.splitext(os.path.basename(scenario_path))[0]
            _record_failure(vault, batch_id, scenario_id, started, exc, failures)
            continue
        scenario_id = str(scenario.get("id") or os.path.basename(scenario_path))
        try:
            debrief_path = run_scenario(
                scenario_path,
                cache_dir=cache,
                vault_dir=vault,
                batch_id=batch_id,
                complete_fn=complete_fn,
                writer_fn=writer_fn,
                scenario=scenario,
            )
        except PlaytestError as exc:
            _record_failure(vault, batch_id, scenario_id, started, exc, failures)
            continue
        debrief_paths.append(debrief_path)
        scenario_ids.append(scenario_id)
        outcome = _stop_from_facts(cache, batch_id, scenario_id) or "finished"
        _append_batch_log(
            vault,
            batch_id,
            scenario_id,
            time.monotonic() - started,
            outcome,
            debrief_path,
        )
    if items:
        across = os.path.join(vault, "debriefs", batch_id, "across.md")
        os.makedirs(os.path.dirname(across), exist_ok=True)
        write_across(batch_id, scenario_ids, debrief_paths, across, failures=failures)
    return debrief_paths


def _record_failure(vault, batch_id, scenario_id, started, exc, failures):
    """Remember one failed session, rewrite failures.md, and append batch.log.

    The error text is scrubbed before it is written. A secret that leaked
    into an exception message must not land in the vault.
    """
    message = _public_error(exc)
    failures.append({"id": scenario_id, "error": message})
    _write_failures(vault, batch_id, failures)
    _append_batch_log(
        vault,
        batch_id,
        scenario_id,
        time.monotonic() - started,
        message,
        "",
    )


def _write_failures(vault, batch_id, failures):
    """Rewrite failures.md with every failure so far.

    Rewriting after each failure means a crash at session 7 still has the
    errors from sessions 1 through 6, not only the batch log.
    """
    directory = os.path.join(vault, "debriefs", batch_id)
    os.makedirs(directory, exist_ok=True)
    lines = ["# Failures", ""]
    for item in failures:
        lines.append("- %s: %s" % (item["id"], item["error"]))
    text = "\n".join(lines).rstrip() + "\n"
    with open(os.path.join(directory, "failures.md"), "w", encoding="utf-8") as handle:
        handle.write(text)


def _append_batch_log(vault, batch_id, scenario_id, seconds, outcome, debrief_path):
    """Append one tab-separated line as soon as a session ends.

    Columns are the scenario id, the wall seconds this attempt took, the
    stop reason or the error, and the debrief path. A missing debrief is a
    dash. The file is flushed so a later crash does not lose the line.
    """
    directory = os.path.join(vault, "debriefs", batch_id)
    os.makedirs(directory, exist_ok=True)
    cleaned = str(outcome or "").replace("\t", " ").replace("\n", " ")
    line = "%s\t%.1f\t%s\t%s\n" % (
        scenario_id,
        float(seconds),
        cleaned,
        debrief_path or "-",
    )
    path = os.path.join(directory, "batch.log")
    with open(path, "a", encoding="utf-8") as handle:
        handle.write(line)
        handle.flush()


def _stop_from_facts(cache, batch_id, scenario_id):
    """Read the stop reason out of the fact sheet, or return an empty string.

    The fact sentence is stable: ``The person stopped because <reason>.``
    The log uses that reason so a finished session is not only the word
    "finished".
    """
    path = os.path.join(cache, batch_id, scenario_id, "facts.md")
    try:
        with open(path, "r", encoding="utf-8") as handle:
            text = handle.read()
    except OSError:
        return ""
    marker = "The person stopped because "
    for line in text.splitlines():
        if marker in line:
            reason = line.split(marker, 1)[1].strip().rstrip(".")
            return reason
    return ""


def _public_error(exc):
    """Return an error string safe to write into the vault.

    OpenRouter keys and other ``sk-`` tokens are replaced. The environment
    value is replaced too, in case a traceback quoted it without the usual
    prefix. The result is clipped so one huge Docker log cannot fill the file.
    """
    cleaned = str(exc or "").replace("\n", " ").strip()
    cleaned = re.sub(r"sk-[A-Za-z0-9_-]{8,}", "[redacted]", cleaned)
    value = os.environ.get("OPENROUTER_API_KEY") or ""
    if value and value in cleaned:
        cleaned = cleaned.replace(value, "[redacted]")
    if len(cleaned) > 500:
        cleaned = cleaned[:497] + "..."
    return cleaned or "unknown error"


def _uses_openrouter(scenario):
    """Return True when the agent or the persona will call OpenRouter.

    A scripted agent does not call out. A persona pin that names
    ``OPENROUTER_API_KEY``, or any openrouter.ai base URL, does.
    """
    agent = scenario.get("agent") or {}
    if agent.get("mode") != "scripted" and agent.get("provider") == "openrouter":
        return True
    person = scenario.get("person") or {}
    model = person.get("model") or {}
    if model.get("api_key_env") == "OPENROUTER_API_KEY":
        return True
    writer = scenario.get("writer") or {}
    if writer.get("api_key_env") == "OPENROUTER_API_KEY":
        return True
    url = str(model.get("base_url") or "")
    url = url or str(writer.get("base_url") or "")
    if agent.get("mode") != "scripted":
        url = url or str(agent.get("base_url") or "")
    return "openrouter.ai" in url


def _lend_openrouter_key(scenario):
    """Put ``OPENROUTER_API_KEY`` in the process environment when this scenario needs it.

    Returns True only when this call inserted the variable, so the caller can
    remove it afterwards. An existing value is left alone. The lookup runs
    against the real Hotfix home: secrets file, then the environment, then
    the keychain. The scenario file is never given the key. A missing key is
    a ``PlaytestError`` that names the model and not the secret.
    """
    if not _uses_openrouter(scenario):
        return False
    if os.environ.get("OPENROUTER_API_KEY"):
        return False
    from hotfix_harness.sovereignty.secrets import resolve_secret_with_source

    value, _source = resolve_secret_with_source("OPENROUTER_API_KEY")
    if not value:
        raise PlaytestError(
            "This scenario calls OpenRouter for deepseek/deepseek-v4.1-flash-1017. "
            "Set OPENROUTER_API_KEY in the environment or in the Hotfix secrets file. "
            "The key is not stored in the scenario."
        )
    os.environ["OPENROUTER_API_KEY"] = value
    return True


def apply_defaults(scenario, defaults):
    """Fill empty agent, persona, and writer pins from the batch defaults.

    A value already set on the scenario wins. The scenario dict is copied
    so the caller's original is left alone.
    """
    merged = copy.deepcopy(scenario)
    defaults = defaults or {}
    agent = merged.setdefault("agent", {})
    for key, value in (defaults.get("agent") or {}).items():
        agent.setdefault(key, value)
    person = merged.setdefault("person", {})
    model = dict(person.get("model") or {})
    for key, value in (defaults.get("persona_model") or {}).items():
        model.setdefault(key, value)
    if model:
        person["model"] = model
    writer = dict(merged.get("writer") or {})
    for key, value in (defaults.get("writer_model") or {}).items():
        writer.setdefault(key, value)
    if writer:
        merged["writer"] = writer
    return merged


def _harness_config_from_scenario(base, scenario):
    """Merge optional ``harness`` keys from a scenario onto a config dict.

    Host scenarios may set ``profile``, ``eval_enforcement``, or ``eval_strategist_led``
    so a playtest exercises the eval turn loop without editing user settings.
    """
    merged = dict(base)
    harness = scenario.get("harness") or {}
    profile = str(harness.get("profile") or "").strip()
    if profile:
        merged["profile"] = profile
    for key in (
        "eval_enforcement",
        "eval_strategist_led",
        "enable_fast_path",
        "trial_wall_budget_seconds",
    ):
        if key in harness:
            merged[key] = harness[key]
    return merged


def build_engine(scenario, world):
    """Build the ``SessionEngine`` for this world.

    A scripted agent never touches the network. A live agent is the same
    ``build_session`` path the CLI uses, with ``set_model(..., persist=False)``
    so the world home's settings file is not rewritten by the playtest.
    """
    agent = scenario.get("agent") or {}
    if agent.get("mode") == "scripted":
        from hotfix_harness.conversation import INTERACTIVE_CONFIG, SessionEngine
        from hotfix_harness.roles.strategist import StrategistSession

        llm = ScriptedConversationLLM(
            compile_replies(agent.get("replies")),
            delay_s=float(agent.get("delay_s") or 0),
        )

        def builder(role=None):
            """Return the scripted model. ``role`` is ignored; one script serves every hop."""
            return llm, {
                "provider": "scripted",
                "model": "scripted",
                "name": "Scripted",
                "cost": {},
            }

        config = _harness_config_from_scenario(INTERACTIVE_CONFIG, scenario)
        session = StrategistSession(
            cwd=world["workspace"],
            llm_builder=builder,
            config=config,
            home_dir=world["home"],
            cancel_event=threading.Event(),
            stream_events=True,
        )
        sessions_dir = os.path.join(world["home"], "sessions")
        return SessionEngine(session, sessions_dir=sessions_dir)

    from hotfix_harness.config import load_config
    from hotfix_harness.conversation import INTERACTIVE_CONFIG, SessionEngine
    from hotfix_harness.session_factory import build_session

    overrides = _harness_config_from_scenario(INTERACTIVE_CONFIG, scenario)
    if agent.get("provider"):
        overrides["default_provider"] = agent["provider"]
    if agent.get("model"):
        overrides["default_model"] = agent["model"]
    config = load_config(cwd=world["workspace"], overrides=overrides)
    session = build_session(
        cwd=world["workspace"],
        config=config,
        session_id="playtest",
    )
    engine = SessionEngine(session, sessions_dir=os.path.join(world["home"], "sessions"))
    if agent.get("provider") and agent.get("model"):
        engine.set_model(agent["provider"], agent["model"], persist=False)
    return engine


def _oracle_digest(scenario, workspace):
    """Return a short file listing for an oracle persona, or None.

    The user profile does not call this. The oracle profile only includes
    the paths the scenario named, clipped, so the person is a power user
    with a second terminal and not a reader of the whole disk.
    """
    person = scenario.get("person") or {}
    if str(person.get("observe") or "user") != "oracle":
        return None
    lines = []
    for rel in person.get("digest_paths") or []:
        full = os.path.join(workspace, rel)
        if not os.path.isfile(full):
            lines.append("%s: (missing)" % rel)
            continue
        try:
            with open(full, "r", encoding="utf-8") as handle:
                text = handle.read(400)
        except OSError as exc:
            lines.append("%s: (%s)" % (rel, exc))
            continue
        lines.append("%s: %s" % (rel, text))
    return "\n".join(lines)


def _writer_from_pin(pin):
    """Return a writer callable for a model pin, or None to use the drafter."""
    complete = make_complete_fn(pin)
    if complete is None:
        return None

    def writer(prompt):
        """Ask the writer model for the debrief markdown.

        The chat helper returns ``{"content", "reasoning"}``. The debrief
        is the content. The writer's scratchpad is not the session record.
        """
        reply = complete([
            {
                "role": "system",
                "content": "You write playtest debriefs. Follow the user message. Do not grade.",
            },
            {"role": "user", "content": prompt},
        ])
        if isinstance(reply, dict):
            return str(reply.get("content") or "")
        return str(reply or "")

    return writer
