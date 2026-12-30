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
    key_state,
    launch_docker,
    prepare_world,
    product_hides_key,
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
    from hotfix_coder.playtest.world import require_tested_libraries

    require_tested_libraries()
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
    write_resolved_scenario(scenario, record)
    debrief_path = os.path.join(vault, "debriefs", batch, "%s.md" % scenario_id)

    kind = str((scenario.get("world") or {}).get("kind") or "host")
    # Resolve the key before HOTFIX_HOME points at the empty world, and before
    # Docker is started, so the lookup can still see the real secrets file.
    inserted_key = _lend_openrouter_key(scenario)
    world = None
    keyless = product_hides_key(scenario)
    hidden_key = ""
    if keyless:
        # The persona still needs the key. The product must not see it, or a
        # "no key" session is not a no-key session.
        hidden_key = os.environ.pop("OPENROUTER_API_KEY", "") or ""
        if hidden_key:
            os.environ["HOTFIX_PLAYTEST_PERSONA_KEY"] = hidden_key
    try:
        if kind == "docker" and not inside and not inside_container():
            write_resolved_scenario(scenario, record)
            # A batch runs a merged copy that lives in the cache. Docker mounts only
            # the playtests tree, and names the container after this file, so it
            # needs the original path. The container itself runs the merged copy
            # from the record folder.
            launch_docker(
                origin or path,
                record,
                vault,
                batch,
                deadline_s=session_deadline_s(scenario),
                generation_id=_generation_of(scenario),
                no_key=keyless,
                key=key_state(scenario),
            )
            if keyless:
                if hidden_key:
                    os.environ["OPENROUTER_API_KEY"] = hidden_key
                return _debrief_on_host(scenario, record, debrief_path, vault, writer_fn)
            if not os.path.isfile(debrief_path):
                raise PlaytestError("The container finished without a debrief at %s." % debrief_path)
            return debrief_path

        fixture_path = origin or path
        world = prepare_world(scenario, record, scenario_path=fixture_path)
        policy = make_policy(scenario, complete_fn=complete_fn)
        engine = build_engine(scenario, world)
        digest = _oracle_digest(scenario, world["workspace"])
        session_record = {}
        try:
            session_record = drive(
                engine,
                policy,
                scenario,
                workspace=world["workspace"],
                home=world["home"],
                workspace_digest=digest,
                record_dir=record,
            )
        finally:
            live = session_record.pop("_live_engine", None)
            closer = getattr(engine, "close", None)
            if callable(closer):
                closer()
            if live is not None and live is not engine:
                live_closer = getattr(live, "close", None)
                if callable(live_closer):
                    live_closer()
        session_record["git_sha"] = world["git_sha"]
        session_record["harness_variant"] = world.get("harness_variant") or _generation_of(scenario)
        session_record["generation_id"] = world.get("generation_id") or _generation_of(scenario)
        session_record["source_hash"] = world.get("source_hash") or ""
        session_record["image_id"] = world["image_id"]
        from hotfix_coder.playtest.world import library_versions

        session_record["libraries"] = library_versions()
        session_record["probes"] = run_probes(world, scenario.get("probes") or [])
        from hotfix_coder.playtest.facts import reply_times

        session_record["reply_times"] = reply_times(session_record.get("events") or [])
        facts = build_facts(session_record)
        write_record(session_record, facts, record)
        from hotfix_coder.playtest.findings import append_findings, findings_from_facts

        append_findings(
            os.path.join(vault, "debriefs", batch, "findings.jsonl"),
            findings_from_facts(scenario_id, facts, session_record, record_dir=record),
        )
        prior = recent_debrief_lines(vault, scenario.get("tags") or [])
        if keyless and inside_container():
            # The host writes the debrief, where the writer key is allowed to exist.
            return record
        if hidden_key and not os.environ.get("OPENROUTER_API_KEY"):
            os.environ["OPENROUTER_API_KEY"] = hidden_key
        writer = writer_fn or _writer_from_pin(scenario.get("writer") or {})
        return write_debrief(session_record, facts, debrief_path, prior_lines=prior, writer_fn=writer)
    finally:
        destroy_world(world)
        os.environ.pop("HOTFIX_PLAYTEST_PERSONA_KEY", None)
        if hidden_key:
            os.environ["OPENROUTER_API_KEY"] = hidden_key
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
            _record_failure(vault, batch_id, scenario_id, started, exc, failures, cache=cache)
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
            _record_failure(vault, batch_id, scenario_id, started, exc, failures, cache=cache)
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
        _finish_batch(cache, vault, batch_id, scenario_ids)
    return debrief_paths


def _debrief_on_host(scenario, record, debrief_path, vault, writer_fn):
    """Write the debrief on the host after a keyless container finished.

    The container wrote the record and the fact sheet. The writer key stays
    on the host, so the product inside the container never saw it.
    """
    facts_path = os.path.join(record, "facts.md")
    if not os.path.isfile(facts_path):
        raise PlaytestError("The keyless container finished without a fact sheet.")
    with open(facts_path, "r", encoding="utf-8") as handle:
        markdown = handle.read()
    statements = []
    for line in markdown.splitlines():
        if line.startswith("F") and ". " in line:
            ident, text = line.split(". ", 1)
            statements.append({"id": ident, "text": text})
    facts = {"statements": statements, "markdown": markdown}
    session_record = {
        "scenario_id": scenario.get("id") or "",
        "tags": list(scenario.get("tags") or []),
        "brief": scenario.get("brief") or "",
        "stop_reason": "",
        "transcript": [],
        "notes": [],
    }
    transcript = os.path.join(record, "transcript.md")
    if os.path.isfile(transcript):
        with open(transcript, "r", encoding="utf-8") as handle:
            session_record["transcript_text"] = handle.read()
    prior = recent_debrief_lines(vault, scenario.get("tags") or [])
    writer = writer_fn or _writer_from_pin(scenario.get("writer") or {})
    return write_debrief(session_record, facts, debrief_path, prior_lines=prior, writer_fn=writer)


def _finish_batch(cache, vault, batch_id, scenario_ids):
    """Write coverage and the morning note after the last session.

    The records are re-read from the cache so a Docker session, whose
    record was written inside the container, is included.
    """
    from hotfix_coder.playtest.coverage import write_coverage
    from hotfix_coder.playtest.findings import write_insights
    from hotfix_coder.playtest.tour import _load_record

    batch_dir = os.path.join(vault, "debriefs", batch_id)
    records = []
    for scenario_id in scenario_ids:
        records.append(_load_record(os.path.join(cache, batch_id, scenario_id)))
    write_coverage(batch_dir, records, vault)
    write_insights(batch_dir)


def _record_failure(vault, batch_id, scenario_id, started, exc, failures, cache=""):
    """Remember one failed session, rewrite failures.md, and append batch.log.

    The error text is scrubbed before it is written. A secret that leaked
    into an exception message must not land in the vault. When the record
    folder already holds an action, a partial debrief is drafted from what
    was saved as the session ran.
    """
    message = _public_error(exc)
    failures.append({"id": scenario_id, "error": message})
    _write_failures(vault, batch_id, failures)
    debrief_path = ""
    if cache:
        debrief_path = _partial_debrief(cache, vault, batch_id, scenario_id, message)
    _append_batch_log(
        vault,
        batch_id,
        scenario_id,
        time.monotonic() - started,
        message,
        debrief_path,
    )


def _partial_debrief(cache, vault, batch_id, scenario_id, reason):
    """Write a drafted debrief for a session that ended early, or return ''."""
    from hotfix_coder.playtest.debrief import draft_debrief
    from hotfix_coder.playtest.facts import build_facts, load_partial_record

    record_dir = os.path.join(cache, batch_id, scenario_id)
    actions_path = os.path.join(record_dir, "actions.jsonl")
    if not os.path.isfile(actions_path):
        return ""
    record = load_partial_record(record_dir, reason=_partial_reason(reason))
    if not record.get("actions"):
        return ""
    facts = build_facts(record)
    text = draft_debrief(record, facts)
    first = "Partial debrief: the session ended early (%s)." % record["stop_reason"]
    body = first + "\n" + text
    path = os.path.join(vault, "debriefs", batch_id, "%s.md" % scenario_id)
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "w", encoding="utf-8") as handle:
        handle.write(body)
    return path


def _partial_reason(message):
    """Map a failure message onto crashed, timeout, or killed."""
    lowered = str(message or "").lower()
    if "timeout" in lowered or "exceeded" in lowered or "killed" in lowered:
        if "killed" in lowered:
            return "killed"
        return "timeout"
    return "crashed"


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


def _persona_needs_key(scenario):
    """Return True when the person or the writer calls OpenRouter."""
    person = (scenario or {}).get("person") or {}
    model = person.get("model") or {}
    if model.get("api_key_env") in ("OPENROUTER_API_KEY", "HOTFIX_PLAYTEST_PERSONA_KEY"):
        return True
    writer = (scenario or {}).get("writer") or {}
    return writer.get("api_key_env") == "OPENROUTER_API_KEY"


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
    if product_hides_key(scenario) and not _persona_needs_key(scenario):
        return False
    if not _uses_openrouter(scenario):
        return False
    if os.environ.get("OPENROUTER_API_KEY"):
        return False
    # A keyless container receives the persona key under the playtest name,
    # because the product must not see OPENROUTER_API_KEY. The real secrets
    # file is not mounted, so this name is the only place the key can be.
    if product_hides_key(scenario) and os.environ.get("HOTFIX_PLAYTEST_PERSONA_KEY"):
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
    harness = dict(merged.get("harness") or {})
    for key, value in (defaults.get("harness") or {}).items():
        harness.setdefault(key, value)
    if harness:
        merged["harness"] = harness
    return merged


def _generation_of(scenario):
    """Return the generation id this scenario runs, defaulting to the installed one."""
    from hotfix_coder.playtest.world import installed_generation

    named = str(((scenario or {}).get("harness") or {}).get("id") or "").strip()
    if named:
        from hotfix_harness.generations import normalize_generation_id

        # A tier name such as hfx-spark must open the generation it points at.
        return normalize_generation_id(named) or named
    return installed_generation()


def build_engine(scenario, world):
    """Build the engine for this world.

    A scripted agent never touches the network, and it runs on the installed
    harness with a fake model. A live agent opens the named generation the
    same way ``hotfix --harness`` does, then sets the model without writing
    the world home's settings file.
    """
    # Real launches put this install's ``hotfix`` first on the agent's PATH.
    # Playtest sessions skipped that, so the overnight container's ``hotfix``
    # had no ``routines`` command. Do it here, after the world home is set.
    from hotfix_coder.routines.launcher import prepare_agent_shell

    prepare_agent_shell("playtest")
    agent = scenario.get("agent") or {}
    if agent.get("mode") == "scripted" and _generation_of(scenario).startswith("neo-"):
        return _hosted_scripted_engine(scenario, world)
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

        config = dict(INTERACTIVE_CONFIG)
        # A scenario can ask for the eval turn loop so a scripted edit reaches
        # the specialist and its decision log. Other proofs stay interactive.
        requested = str((scenario.get("harness") or {}).get("profile") or "").strip()
        if requested:
            config["profile"] = requested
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

    from hotfix_coder.engine_client import open_engine
    from hotfix_coder.skills.capabilities import client_session_settings
    from hotfix_harness.conversation import INTERACTIVE_CONFIG

    overrides = dict(INTERACTIVE_CONFIG)
    if agent.get("provider"):
        overrides["default_provider"] = agent["provider"]
    if agent.get("model"):
        overrides["default_model"] = agent["model"]
    overrides.update(client_session_settings())
    engine = open_engine(
        _generation_of(scenario),
        world["workspace"],
        overrides=overrides,
        session_id="playtest",
    )
    if agent.get("provider") and agent.get("model"):
        engine.set_model(agent["provider"], agent["model"], persist=False)
    return engine


def _hosted_scripted_engine(scenario, world):
    """Open a NEO generation in its usual child process, with the scripted model inside it."""
    return hosted_scripted_engine(
        scenario,
        _generation_of(scenario),
        world["workspace"],
    )


def hosted_scripted_engine(scenario, generation_id, workspace, resume="", session_id="playtest", carry=None):
    """Open ``generation_id`` with the scenario's scripted model.

    A harness switch during a scripted playtest uses this so the new
    generation still answers from the same fake model. ``carry`` is copied
    onto the interactive overrides the way a live switch copies it.
    """
    from hotfix_coder import engine_client
    from hotfix_coder.playtest import scripted_host
    from hotfix_coder.skills.capabilities import client_session_settings
    from hotfix_harness.conversation import INTERACTIVE_CONFIG

    overrides = dict(INTERACTIVE_CONFIG)
    overrides.update(client_session_settings())
    overrides.update(dict(carry or {}))
    os.environ[scripted_host.SCRIPT_ENV] = json.dumps(scenario.get("agent") or {})
    normal = engine_client.HOST_PATH
    engine_client.HOST_PATH = os.path.abspath(scripted_host.__file__)
    try:
        return engine_client.open_engine(
            generation_id,
            workspace,
            overrides=overrides,
            resume=resume,
            session_id=session_id or "playtest",
        )
    finally:
        engine_client.HOST_PATH = normal
        os.environ.pop(scripted_host.SCRIPT_ENV, None)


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
