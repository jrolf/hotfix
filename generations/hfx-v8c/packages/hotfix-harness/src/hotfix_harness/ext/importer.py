"""Copy-On-Import isolation pipeline for ThoughtFlow Coder V3.

Detects external agent configurations from Cursor (``.cursor/``), Agents (``.agents/``),
and Claude Code (``.claude/``, ``CLAUDE.md``, ``.mcp.json``) across user and project scopes,
resolves collisions with deterministic precedence:

    native (.hotfix or legacy .tfc)  >  .cursor  >  .agents  >  .claude

and copies normalized artifacts into isolated ``<HOTFIX_HOME>`` (``~/.hotfix/``) and
project (``project_hotfix_dir(cwd)``, normally ``<cwd>/.hotfix/``) directories with
SHA-256 provenance recorded in ``imports.json``.

Project imports land where the loaders look first (``.hotfix``), so they also work for
a home-directory launch, whose project state lives in a scratch workspace. A file the
person already keeps in either ``.hotfix`` or the legacy ``.tfc`` mirror counts as
native and is never shadowed by an import (the loaders read ``.hotfix`` before ``.tfc``,
so writing over a legacy file's name in ``.hotfix`` would silently replace it).

At runtime, Hotfix reads ONLY from its own directories (and ``AGENTS.md``), never directly
from ``.cursor/``, ``.agents/``, or ``.claude/``. Source directories are strictly read-only.
"""

import datetime
import hashlib
import json
import os
import re
import shutil

from hotfix_harness.config import BANNED_PROVIDER_WORDS, hotfix_home, project_hotfix_dir, project_legacy_tfc_dir
from hotfix_harness.prompt.frontmatter import dump_frontmatter, first_summary_line, parse_frontmatter


ECOSYSTEM_PRECEDENCE = ("cursor", "agents", "claude")
MAX_SUPPORT_FILE_BYTES = 2 * 1024 * 1024
_SECRET_LIKE_RE = re.compile(
    r"(sk-[A-Za-z0-9_-]{12,}|ghp_[A-Za-z0-9]{16,}|xox[baprs]-[A-Za-z0-9-]{12,}|Bearer\s+\S{12,})"
)
_READONLY_HINT_RE = re.compile(r"\bread[- ]?only\b|\bdo not edit\b|\binspect only\b", re.IGNORECASE)

# Any ``${...}`` or ``$NAME`` placeholder. The importer only needs to know whether a
# value embeds a reference at all, so it does not need the three-spelling distinction
# that ``tools/mcp_router._ENV_VAR_RE`` carries for resolution.
_PLACEHOLDER_RE = re.compile(r"\$\{[^}]*\}|\$[A-Za-z0-9_]+")


def _sha256_bytes(data):
    """Return hex SHA-256 digest for ``data`` bytes."""
    return hashlib.sha256(data).hexdigest()


def _sha256_file(path):
    """Return hex SHA-256 digest of file at ``path``, or empty string if missing."""
    if not path or not os.path.isfile(path):
        return ""
    h = hashlib.sha256()
    with open(path, "rb") as handle:
        while True:
            chunk = handle.read(65536)
            if not chunk:
                break
            h.update(chunk)
    return h.hexdigest()


def _utc_now():
    """Return an ISO-8601 UTC timestamp string."""
    return datetime.datetime.now(datetime.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def _sanitize_stem(name):
    """Convert a filename stem into a safe lowercase identifier."""
    cleaned = re.sub(r"[^A-Za-z0-9._-]+", "-", str(name or "").strip()).strip("-.")
    return cleaned.lower() or "unnamed"


def _normalize_rule(raw_text, source_path, ecosystem):
    """Normalize a Cursor ``.mdc``, Claude rule, or ``CLAUDE.md`` into ``.tfc/rules/*.md`` format."""
    meta, body = parse_frontmatter(raw_text)
    out_meta = {}

    always_flag = bool(meta.get("alwaysApply") or meta.get("always"))
    globs = meta.get("globs") or meta.get("paths") or []
    if isinstance(globs, str):
        globs = [g.strip() for g in globs.split(",") if g.strip()]
    elif isinstance(globs, list):
        globs = [str(g).strip() for g in globs if str(g).strip()]
    else:
        globs = []

    # Root CLAUDE.md and rules with neither always nor globs default to always-on.
    if os.path.basename(source_path) == "CLAUDE.md":
        always_flag = True
    elif not always_flag and not globs:
        always_flag = True

    desc = str(meta.get("description") or "").strip() or first_summary_line(body)
    if desc:
        out_meta["description"] = desc
    out_meta["always"] = always_flag
    if globs:
        out_meta["globs"] = globs
    out_meta["imported_from"] = ecosystem
    return dump_frontmatter(out_meta, body)


def _normalize_skill(raw_text, skill_name, ecosystem, is_command=False):
    """Normalize a ``SKILL.md`` or ``commands/<name>.md`` into unified ``.tfc/skills/<name>/SKILL.md``."""
    meta, body = parse_frontmatter(raw_text)
    out_meta = {
        "name": str(meta.get("name") or skill_name).strip(),
        "description": str(meta.get("description") or "").strip() or first_summary_line(body),
        "user_invocable": True,
        "model_invocable": False if is_command else bool(meta.get("model_invocable", True)),
        "imported_from": ecosystem,
    }
    if meta.get("context"):
        out_meta["context"] = str(meta["context"]).strip()
    if meta.get("agent"):
        out_meta["agent"] = str(meta["agent"]).strip()
    if meta.get("disable-model-invocation") is True:
        out_meta["model_invocable"] = False
    return dump_frontmatter(out_meta, body)


def _normalize_agent(raw_text, agent_name, ecosystem):
    """Normalize a Cursor/Claude agent Markdown file into ``.tfc/agents/<name>.md``."""
    meta, body = parse_frontmatter(raw_text)
    name = _sanitize_stem(meta.get("name") or agent_name)
    desc = str(meta.get("description") or "").strip() or first_summary_line(body)

    raw_tools = meta.get("tools")
    if isinstance(raw_tools, str):
        tools = [t.strip() for t in raw_tools.split(",") if t.strip()]
    elif isinstance(raw_tools, list):
        tools = [str(t).strip() for t in raw_tools if str(t).strip()]
    else:
        tools = []

    is_readonly = bool(meta.get("readonly")) or bool(_READONLY_HINT_RE.search(desc + "\n" + body[:600]))
    if not tools:
        tools = ["read", "grep", "find", "ls"] if is_readonly else ["read", "write", "edit", "bash", "grep", "find", "ls"]

    mutating = False if is_readonly else bool(any(t in ("write", "edit", "bash") for t in tools))
    out_meta = {
        "name": name,
        "description": desc,
        "tools": tools,
        "mutating": mutating,
        "max_output_tokens": int(meta.get("max_output_tokens") or 3072),
        "reasoning_effort": str(meta.get("reasoning_effort") or "low"),
        "imported_from": ecosystem,
    }
    return dump_frontmatter(out_meta, body)


def _sanitize_mcp_config(raw_text, user_home=None, workspace_dir=None):
    """Parse an external ``mcp.json``, strip secrets to ``${VAR}`` placeholders, and reject banned backends.

    Cursor's ``${userHome}`` / ``${workspaceFolder}`` macros and ``${env:VAR}`` secret
    references are both legitimate and neither is a secret to redact, so macros are
    expanded and Cursor-syntax references are preserved verbatim before the secret scan.
    ``headers`` is scrubbed exactly like ``env``: a literal bearer token in an imported
    header is the most common way a foreign config leaks a credential into this store.
    """
    warnings = []
    try:
        parsed = json.loads(raw_text)
    except ValueError as exc:
        return None, ["Invalid JSON in mcp.json: %s" % exc]

    # Deferred import: ``tools.mcp_router`` owns the macro expander, and importing it at
    # module scope would make the ext package depend on the tools package at import time.
    from hotfix_harness.tools.mcp_router import expand_entry_macros

    if isinstance(parsed, dict) and isinstance(parsed.get("mcpServers"), dict):
        servers = parsed["mcpServers"]
    elif isinstance(parsed, list):
        servers = {}
        for idx, entry in enumerate(parsed):
            if isinstance(entry, dict):
                sname = str(entry.get("name") or ("server_%d" % idx))
                servers[sname] = entry
    else:
        return {"mcpServers": {}}, []

    clean_servers = {}
    for name, spec in sorted(servers.items()):
        if not isinstance(spec, dict):
            continue
        blob = json.dumps(spec).lower()
        if any(word in blob for word in BANNED_PROVIDER_WORDS):
            warnings.append("Skipped MCP server %r: references banned local backend." % name)
            continue
        expanded_spec = expand_entry_macros(spec, user_home=user_home, workspace_dir=workspace_dir)
        cleaned = {}
        for k, v in expanded_spec.items():
            if k in ("env", "headers") and isinstance(v, dict):
                cleaned[k], dict_warns = _scrub_mcp_secret_dict(name, k, v)
                warnings.extend(dict_warns)
            elif isinstance(v, str) and _SECRET_LIKE_RE.search(v):
                cleaned[k] = "${REDACTED_SECRET}"
                warnings.append("Redacted secret-like literal in MCP server %r field %r." % (name, k))
            elif isinstance(v, list):
                cleaned[k] = _scrub_mcp_secret_list(name, k, v, warnings)
            else:
                cleaned[k] = v
        clean_servers[name] = cleaned

    return {"mcpServers": clean_servers}, warnings


def _is_placeholder_only(value):
    """Return True when ``value`` is nothing but one ``${...}`` / ``${env:...}`` reference."""
    text = str(value or "").strip()
    if not (text.startswith("${") and text.endswith("}")):
        return False
    inner = text[2:-1]
    return bool(inner) and "${" not in inner and "}" not in inner


def _contains_placeholder(value):
    """Return True when ``value`` embeds at least one ``${...}`` / ``$NAME`` reference."""
    return bool(_PLACEHOLDER_RE.search(str(value or "")))


def _scrub_mcp_secret_dict(server_name, field_name, mapping):
    """Replace literal credentials in one ``env`` / ``headers`` dict with ``${VAR}`` placeholders.

    A value that carries a placeholder reference and no literal secret of its own is kept
    verbatim, so ``Authorization: Bearer ${env:DOCS_TOKEN}`` survives intact instead of
    being flattened to ``${Authorization}``. A value with no reference at all whose key
    looks credential-shaped (``AUTHORIZATION``, ``X-Api-Key``) is a literal, because a
    short opaque header value is exactly what a header credential looks like.
    """
    warnings = []
    cleaned = {}
    for raw_key, raw_value in mapping.items():
        key = str(raw_key)
        value_str = str(raw_value or "")
        upper_key = key.upper()
        has_reference = _contains_placeholder(value_str)
        # Remove the references to see whether any literal secret is left behind them.
        remainder = _PLACEHOLDER_RE.sub("", value_str) if has_reference else value_str
        literal_secret = bool(_SECRET_LIKE_RE.search(remainder))
        key_is_credential_shaped = any(
            tok in upper_key for tok in ("KEY", "TOKEN", "SECRET", "PASSWORD", "AUTH")
        )
        if _is_placeholder_only(value_str):
            cleaned[key] = value_str
        elif has_reference and not literal_secret:
            cleaned[key] = value_str
        elif literal_secret or (key_is_credential_shaped and not has_reference):
            cleaned[key] = "${%s}" % key
            warnings.append(
                "Replaced literal secret in MCP server %r %s %r with placeholder ${%s}."
                % (server_name, field_name, key, key)
            )
        else:
            cleaned[key] = value_str
    return cleaned, warnings


def _scrub_mcp_secret_list(server_name, field_name, items, warnings):
    """Redact secret-like literals inside one list field (``args``) and keep the rest."""
    cleaned = []
    for item in items:
        text = str(item)
        if _SECRET_LIKE_RE.search(text) and not _is_placeholder_only(text):
            cleaned.append("${REDACTED_SECRET}")
            warnings.append(
                "Redacted secret-like literal in MCP server %r %s entry." % (server_name, field_name)
            )
        else:
            cleaned.append(item)
    return cleaned


def _discover_scope_candidates(root_dir, target_tfc_dir, scope_label, legacy_dir=None):
    """Collect candidate import items from ``root_dir`` targeting ``target_tfc_dir``.

    ``legacy_dir`` is the legacy ``.tfc`` mirror for project scope (None when there is
    none); a file there counts as native exactly like one in ``target_tfc_dir``.
    """
    # Map rel_dest -> winning candidate dict; conflicts recorded separately.
    winners = {}
    conflicts = []

    def _register(rel_dest, item):
        dest_abs = os.path.join(target_tfc_dir, rel_dest)
        native_exists = os.path.exists(dest_abs)
        if legacy_dir and os.path.exists(os.path.join(legacy_dir, rel_dest)):
            native_exists = True
        item["scope"] = scope_label
        item["rel_dest"] = rel_dest
        item["dest_path"] = dest_abs
        item["native_exists"] = native_exists

        if rel_dest in winners:
            prev = winners[rel_dest]
            conflicts.append({
                "scope": scope_label,
                "rel_dest": rel_dest,
                "winner": prev["ecosystem"],
                "shadowed": item["ecosystem"],
                "shadowed_source": item["source_path"],
            })
            return
        winners[rel_dest] = item

    eco_dirs = [
        ("cursor", os.path.join(root_dir, ".cursor")),
        ("agents", os.path.join(root_dir, ".agents")),
        ("claude", os.path.join(root_dir, ".claude")),
    ]

    for eco, eco_root in eco_dirs:
        if not os.path.isdir(eco_root):
            continue

        # 1. Rules (.cursor/rules/*.mdc|*.md, .claude/rules/*.md)
        rules_dir = os.path.join(eco_root, "rules")
        if os.path.isdir(rules_dir):
            for fname in sorted(os.listdir(rules_dir)):
                if fname.startswith(".") or not (fname.endswith(".md") or fname.endswith(".mdc")):
                    continue
                src = os.path.join(rules_dir, fname)
                if not os.path.isfile(src):
                    continue
                stem = _sanitize_stem(os.path.splitext(fname)[0])
                _register("rules/%s.md" % stem, {
                    "kind": "rule",
                    "name": stem,
                    "ecosystem": eco,
                    "source_path": src,
                })

        # 2. Skills ({.cursor,.agents,.claude}/skills/<name>/SKILL.md)
        skills_dir = os.path.join(eco_root, "skills")
        if os.path.isdir(skills_dir):
            for entry in sorted(os.listdir(skills_dir)):
                if entry.startswith("."):
                    continue
                sdir = os.path.join(skills_dir, entry)
                skill_md = os.path.join(sdir, "SKILL.md")
                if os.path.isdir(sdir) and os.path.isfile(skill_md):
                    sname = _sanitize_stem(entry)
                    _register("skills/%s/SKILL.md" % sname, {
                        "kind": "skill",
                        "name": sname,
                        "ecosystem": eco,
                        "source_path": skill_md,
                        "source_dir": sdir,
                    })

        # 3. Commands ({.cursor,.claude}/commands/<name>.md -> unified skill)
        cmds_dir = os.path.join(eco_root, "commands")
        if os.path.isdir(cmds_dir):
            for fname in sorted(os.listdir(cmds_dir)):
                if fname.startswith(".") or not fname.endswith(".md"):
                    continue
                src = os.path.join(cmds_dir, fname)
                if not os.path.isfile(src):
                    continue
                cname = _sanitize_stem(os.path.splitext(fname)[0])
                _register("skills/%s/SKILL.md" % cname, {
                    "kind": "command",
                    "name": cname,
                    "ecosystem": eco,
                    "source_path": src,
                })

        # 4. Agents ({.cursor,.claude}/agents/<name>.md)
        agents_dir = os.path.join(eco_root, "agents")
        if os.path.isdir(agents_dir):
            for fname in sorted(os.listdir(agents_dir)):
                if fname.startswith(".") or not fname.endswith(".md"):
                    continue
                src = os.path.join(agents_dir, fname)
                if not os.path.isfile(src):
                    continue
                aname = _sanitize_stem(os.path.splitext(fname)[0])
                _register("agents/%s.md" % aname, {
                    "kind": "agent",
                    "name": aname,
                    "ecosystem": eco,
                    "source_path": src,
                })

        # 5. MCP config ({.cursor,.claude}/mcp.json)
        mcp_file = os.path.join(eco_root, "mcp.json")
        if os.path.isfile(mcp_file):
            _register("mcp.json", {
                "kind": "mcp",
                "name": "mcp",
                "ecosystem": eco,
                "source_path": mcp_file,
            })

    # Project-root Claude conventions: CLAUDE.md and .mcp.json
    if scope_label == "project":
        claude_md = os.path.join(root_dir, "CLAUDE.md")
        if os.path.isfile(claude_md):
            _register("rules/claude-project.md", {
                "kind": "rule",
                "name": "claude-project",
                "ecosystem": "claude",
                "source_path": claude_md,
            })
        root_mcp = os.path.join(root_dir, ".mcp.json")
        if os.path.isfile(root_mcp):
            _register("mcp.json", {
                "kind": "mcp",
                "name": "mcp",
                "ecosystem": "claude",
                "source_path": root_mcp,
            })

    items = [winners[k] for k in sorted(winners.keys())]
    return items, conflicts


def _resolve_scopes(cwd, scope, home_dir, tfc_home_dir):
    """Return ``(scope_label, root_dir, target_dir, legacy_dir)`` tuples for ``scope``.

    The project target is ``project_hotfix_dir(cwd)``, the directory the loaders read
    first. ``legacy_dir`` is the older ``<cwd>/.tfc`` mirror when it is a different
    place (still read by the loaders, and where earlier imports recorded their ledger),
    else None. User scope has no legacy mirror.
    """
    scopes = []
    h_dir = os.path.abspath(home_dir or os.path.expanduser("~"))
    u_tfc = os.path.abspath(tfc_home_dir or hotfix_home())
    if scope in ("user", "both"):
        scopes.append(("user", h_dir, u_tfc, None))
    # Launched in the home directory, the project root is the user root: scanning it
    # twice would list every user item a second time under "project".
    if scope in ("project", "both") and cwd and os.path.abspath(cwd) != h_dir:
        p_dir = os.path.abspath(cwd)
        target = os.path.abspath(project_hotfix_dir(p_dir))
        legacy = os.path.abspath(project_legacy_tfc_dir(p_dir))
        scopes.append(("project", p_dir, target, legacy if legacy != target else None))
    return scopes


def scan_external_configs(cwd=None, scope="both", home_dir=None, tfc_home_dir=None):
    """Read-only scan of external ``.cursor/``, ``.agents/``, and ``.claude/`` configs."""
    all_items = []
    all_conflicts = []
    by_kind = {}
    by_eco = {}

    for scope_label, root_dir, target_tfc, legacy_dir in _resolve_scopes(cwd, scope, home_dir, tfc_home_dir):
        items, conflicts = _discover_scope_candidates(root_dir, target_tfc, scope_label, legacy_dir=legacy_dir)
        all_items.extend(items)
        all_conflicts.extend(conflicts)

    for it in all_items:
        by_kind[it["kind"]] = by_kind.get(it["kind"], 0) + 1
        by_eco[it["ecosystem"]] = by_eco.get(it["ecosystem"], 0) + 1

    return {
        "scope": scope,
        "precedence": [".hotfix", ".tfc", ".cursor", ".agents", ".claude"],
        "items": all_items,
        "conflicts": all_conflicts,
        "summary": {
            "total_candidates": len(all_items),
            "conflicts": len(all_conflicts),
            "by_kind": by_kind,
            "by_ecosystem": by_eco,
        },
    }


def _load_imports_ledger(target_tfc):
    """Load ``<target_tfc>/imports.json`` or return an empty ledger dict."""
    path = os.path.join(target_tfc, "imports.json")
    if os.path.isfile(path):
        try:
            with open(path, "r", encoding="utf-8") as handle:
                data = json.load(handle)
            if isinstance(data, dict) and isinstance(data.get("entries"), dict):
                return data
        except (OSError, ValueError):
            pass
    return {"schema": 1, "entries": {}}


def _save_imports_ledger(target_tfc, ledger):
    """Atomically write ``<target_tfc>/imports.json``."""
    os.makedirs(target_tfc, exist_ok=True)
    path = os.path.join(target_tfc, "imports.json")
    tmp = path + ".tmp"
    with open(tmp, "w", encoding="utf-8") as handle:
        json.dump(ledger, handle, indent=2, sort_keys=True)
        handle.write("\n")
    os.replace(tmp, path)


def _copy_skill_support_files(source_dir, dest_dir):
    """Copy non-hidden, bounded supporting files alongside a skill's ``SKILL.md``."""
    copied = []
    for root, dirs, files in os.walk(source_dir):
        dirs[:] = [d for d in dirs if not d.startswith(".") and d != "__pycache__"]
        rel_root = os.path.relpath(root, source_dir)
        for fname in sorted(files):
            if fname.startswith(".") or (rel_root == "." and fname == "SKILL.md"):
                continue
            src = os.path.join(root, fname)
            try:
                if os.path.getsize(src) > MAX_SUPPORT_FILE_BYTES:
                    continue
            except OSError:
                continue
            dst_dir = dest_dir if rel_root == "." else os.path.join(dest_dir, rel_root)
            os.makedirs(dst_dir, exist_ok=True)
            dst = os.path.join(dst_dir, fname)
            shutil.copy2(src, dst)
            copied.append(os.path.relpath(dst, dest_dir))
    return copied


def apply_import(cwd=None, scope="both", force=False, home_dir=None, tfc_home_dir=None, kinds=None, names=None):
    """Copy and normalize external configs into Hotfix's own directories with SHA-256 provenance.

    ``kinds`` (for example ``["skill", "rule"]``) and ``names`` (item names as listed by
    ``scan_external_configs``, for example ``["review"]``) each narrow the import; when
    both are given an item must match both. An existing native file (in the target or
    the legacy ``.tfc`` mirror) is skipped unless ``force`` is set.

    Example: ``apply_import(cwd, scope="user", names=["review"])`` copies only the
    ``review`` skill from ``~/.cursor/skills`` or ``~/.claude/skills`` into ``~/.hotfix``.
    """
    scan = scan_external_configs(cwd=cwd, scope=scope, home_dir=home_dir, tfc_home_dir=tfc_home_dir)
    allowed_kinds = set(kinds) if kinds else None
    allowed_names = set(str(name) for name in names) if names else None
    ledgers = {}
    imported = []
    skipped = []
    warnings = []

    for item in scan["items"]:
        if allowed_kinds and item["kind"] not in allowed_kinds:
            continue
        if allowed_names and item["name"] not in allowed_names:
            continue

        dest_path = item["dest_path"]
        rel_dest = item["rel_dest"]
        target_tfc = os.path.dirname(dest_path)
        # Walk up to the .tfc root matching rel_dest depth.
        depth = len(rel_dest.split("/")) - 1
        for _ in range(depth):
            target_tfc = os.path.dirname(target_tfc)

        if target_tfc not in ledgers:
            ledgers[target_tfc] = _load_imports_ledger(target_tfc)
        ledger = ledgers[target_tfc]

        # Native files (here or in the legacy .tfc mirror) always win unless --force is passed.
        if item["native_exists"] and not force:
            skipped.append({
                "rel_dest": rel_dest,
                "scope": item["scope"],
                "reason": "native_or_existing_tfc_file",
            })
            continue

        try:
            with open(item["source_path"], "r", encoding="utf-8", errors="replace") as handle:
                raw_text = handle.read()
        except OSError as exc:
            warnings.append("Could not read %s: %s" % (item["source_path"], exc))
            continue

        src_sha = _sha256_file(item["source_path"])
        kind = item["kind"]
        if kind == "rule":
            normalized = _normalize_rule(raw_text, item["source_path"], item["ecosystem"])
        elif kind == "skill":
            normalized = _normalize_skill(raw_text, item["name"], item["ecosystem"], is_command=False)
        elif kind == "command":
            normalized = _normalize_skill(raw_text, item["name"], item["ecosystem"], is_command=True)
        elif kind == "agent":
            normalized = _normalize_agent(raw_text, item["name"], item["ecosystem"])
        elif kind == "mcp":
            mcp_obj, mcp_warns = _sanitize_mcp_config(raw_text)
            warnings.extend(mcp_warns)
            if mcp_obj is None:
                skipped.append({"rel_dest": rel_dest, "scope": item["scope"], "reason": "invalid_mcp_json"})
                continue
            normalized = json.dumps(mcp_obj, indent=2, sort_keys=True) + "\n"
        else:
            continue

        os.makedirs(os.path.dirname(dest_path), exist_ok=True)
        with open(dest_path, "w", encoding="utf-8") as handle:
            handle.write(normalized)

        support_files = []
        if kind == "skill" and item.get("source_dir"):
            support_files = _copy_skill_support_files(item["source_dir"], os.path.dirname(dest_path))

        dest_sha = _sha256_bytes(normalized.encode("utf-8"))
        ledger["entries"][rel_dest] = {
            "kind": kind,
            "name": item["name"],
            "scope": item["scope"],
            "source_ecosystem": item["ecosystem"],
            "source_path": item["source_path"],
            "source_sha256": src_sha,
            "dest_sha256": dest_sha,
            "support_files": support_files,
            "imported_at": _utc_now(),
        }
        imported.append({
            "rel_dest": rel_dest,
            "dest_path": dest_path,
            "scope": item["scope"],
            "kind": kind,
            "ecosystem": item["ecosystem"],
            "support_files_count": len(support_files),
        })

    for target_tfc, ledger in ledgers.items():
        _save_imports_ledger(target_tfc, ledger)

    return {
        "scope": scope,
        "force": bool(force),
        "imported": imported,
        "skipped": skipped,
        "conflicts": scan["conflicts"],
        "warnings": warnings,
        "summary": {
            "imported_count": len(imported),
            "skipped_count": len(skipped),
            "warnings_count": len(warnings),
        },
    }


ECOSYSTEM_LABELS = {"cursor": "Cursor", "claude": "Claude Code", "agents": "Agents"}
KIND_LABELS = {"skill": "skill", "rule": "rule", "agent": "agent", "command": "command", "mcp": "MCP config"}


def summarize_external(cwd=None, scope="both", home_dir=None, tfc_home_dir=None):
    """Return what other tools keep on this machine, grouped, with what is already imported.

    One group per ``(ecosystem, kind)``, for example Cursor skills, each listing its
    items as ``{"name", "scope", "status"}`` where ``status`` is ``imported`` (recorded
    in an ``imports.json`` ledger), ``native`` (a Hotfix file of that name already
    exists, so an import would skip it), or ``available``. ``not_imported`` counts the
    ``available`` items. Read-only.

    Example result::

        {"total": 3, "not_imported": 2, "groups": [
            {"ecosystem": "cursor", "kind": "skill", "count": 2, "not_imported": 1,
             "items": [{"name": "a", "scope": "user", "status": "available"}, ...]}]}
    """
    scan = scan_external_configs(cwd=cwd, scope=scope, home_dir=home_dir, tfc_home_dir=tfc_home_dir)
    recorded = set()
    for scope_label, _root_dir, target_dir, legacy_dir in _resolve_scopes(cwd, scope, home_dir, tfc_home_dir):
        for ledger_dir in (target_dir, legacy_dir):
            if not ledger_dir:
                continue
            for rel_dest in _load_imports_ledger(ledger_dir).get("entries", {}):
                recorded.add((scope_label, rel_dest))
    groups = {}
    for item in scan["items"]:
        key = (item["ecosystem"], item["kind"])
        group = groups.setdefault(key, {
            "ecosystem": item["ecosystem"],
            "kind": item["kind"],
            "count": 0,
            "not_imported": 0,
            "items": [],
        })
        if (item["scope"], item["rel_dest"]) in recorded:
            status = "imported"
        elif item["native_exists"]:
            status = "native"
        else:
            status = "available"
            group["not_imported"] += 1
        group["count"] += 1
        group["items"].append({"name": item["name"], "scope": item["scope"], "status": status})
    ordered = [groups[key] for key in sorted(groups)]
    return {
        "total": sum(group["count"] for group in ordered),
        "not_imported": sum(group["not_imported"] for group in ordered),
        "groups": ordered,
    }


def external_import_hint(summary):
    """Return a one-line note about customizations found but not imported, or ``""``.

    Example: ``"Found on this machine, not imported: 20 Cursor skills, 1 Claude Code
    skill. Use manage_capability(action='discover_external')."``
    """
    parts = []
    for group in summary.get("groups") or []:
        count = int(group.get("not_imported") or 0)
        if count < 1:
            continue
        noun = KIND_LABELS.get(group["kind"], group["kind"])
        if count != 1:
            noun += "s"
        ecosystem = ECOSYSTEM_LABELS.get(group["ecosystem"], group["ecosystem"])
        parts.append("%d %s %s" % (count, ecosystem, noun))
    if not parts:
        return ""
    return "Found on this machine, not imported: %s. Use manage_capability(action='discover_external')." % ", ".join(parts)


def diff_imports(cwd=None, scope="both", home_dir=None, tfc_home_dir=None):
    """Compare SHA-256 digests in ``imports.json`` against current upstream and ``.tfc/`` files."""
    entries_report = []
    counts = {
        "in_sync": 0,
        "upstream_changed": 0,
        "local_modified": 0,
        "diverged": 0,
        "missing_source": 0,
        "missing_dest": 0,
    }

    ledger_dirs = []
    for scope_label, _root_dir, target_tfc, legacy_dir in _resolve_scopes(cwd, scope, home_dir, tfc_home_dir):
        ledger_dirs.append((scope_label, target_tfc))
        # Imports made before project scope moved to .hotfix kept their ledger in .tfc.
        if legacy_dir and os.path.isfile(os.path.join(legacy_dir, "imports.json")):
            ledger_dirs.append((scope_label, legacy_dir))
    for scope_label, target_tfc in ledger_dirs:
        ledger = _load_imports_ledger(target_tfc)
        for rel_dest, rec in sorted(ledger.get("entries", {}).items()):
            src_path = rec.get("source_path") or ""
            dst_path = os.path.join(target_tfc, rel_dest)
            cur_src = _sha256_file(src_path)
            cur_dst = _sha256_file(dst_path)
            rec_src = rec.get("source_sha256") or ""
            rec_dst = rec.get("dest_sha256") or ""

            if not cur_dst:
                status = "missing_dest"
            elif not cur_src:
                status = "missing_source"
            else:
                src_changed = cur_src != rec_src
                dst_changed = cur_dst != rec_dst
                if src_changed and dst_changed:
                    status = "diverged"
                elif src_changed:
                    status = "upstream_changed"
                elif dst_changed:
                    status = "local_modified"
                else:
                    status = "in_sync"

            counts[status] = counts.get(status, 0) + 1
            entries_report.append({
                "scope": scope_label,
                "rel_dest": rel_dest,
                "kind": rec.get("kind"),
                "source_ecosystem": rec.get("source_ecosystem"),
                "source_path": src_path,
                "dest_path": dst_path,
                "status": status,
            })

    return {
        "scope": scope,
        "entries": entries_report,
        "summary": counts,
    }


def discover_external_mcp_servers(cwd=None, user_home=None, hotfix_home_dir=None):
    """Read-only scan of Cursor and Claude MCP config files, scrubbing literal secrets to ``${VAR}``.

    Scans:
      - ``~/.cursor/mcp.json``
      - ``<cwd>/.cursor/mcp.json``
      - ``~/.claude.json``
      - ``<cwd>/.claude/mcp.json``
      - ``<cwd>/.mcp.json``

    Candidate paths are deduplicated by real path before reading, so a config reached
    twice (a symlinked project inside the home directory, or the same file named as both a
    user and a project source) is imported once instead of reported twice. ``${userHome}``
    and ``${workspaceFolder}`` are expanded before the secret scan, because they are path
    macros, not secret references. Never exposes raw secret values; replaces secret
    literals with ``${ENV_KEY}`` placeholders.
    """
    from hotfix_harness.tools.mcp_router import expand_entry_macros, extract_secret_placeholders, find_missing_secrets

    u_home = os.path.abspath(user_home or os.path.expanduser("~"))
    workspace = os.path.abspath(cwd) if cwd else ""
    candidates = [
        ("cursor", "user", os.path.join(u_home, ".cursor", "mcp.json")),
        ("claude", "user", os.path.join(u_home, ".claude.json")),
    ]
    if cwd:
        p_root = os.path.abspath(cwd)
        candidates.extend([
            ("cursor", "project", os.path.join(p_root, ".cursor", "mcp.json")),
            ("claude", "project", os.path.join(p_root, ".claude", "mcp.json")),
            ("claude", "project", os.path.join(p_root, ".mcp.json")),
        ])

    discovered = []
    warnings = []
    seen_real = set()
    for ecosystem, scope_label, path in candidates:
        if not os.path.isfile(path):
            continue
        real_path = os.path.realpath(path)
        if real_path in seen_real:
            continue
        seen_real.add(real_path)
        try:
            with open(path, "r", encoding="utf-8", errors="replace") as handle:
                raw_text = handle.read()
        except OSError as exc:
            warnings.append("Could not read %s: %s" % (path, exc))
            continue

        sanitized, warns = _sanitize_mcp_config(
            raw_text,
            user_home=u_home,
            workspace_dir=workspace or None,
        )
        warnings.extend(warns)
        if not sanitized or not isinstance(sanitized.get("mcpServers"), dict):
            continue

        for srv_name, clean_spec in sorted(sanitized["mcpServers"].items()):
            # The sanitizer already expanded the macros; expanding again is a no-op and
            # keeps this loop correct if a future sanitizer stops doing it.
            expanded_spec = expand_entry_macros(clean_spec, user_home=u_home, workspace_dir=workspace or None)
            req_secrets = extract_secret_placeholders(expanded_spec)
            missing = find_missing_secrets(expanded_spec, home_dir=hotfix_home_dir)
            discovered.append({
                "name": srv_name,
                "ecosystem": ecosystem,
                "scope": scope_label,
                "source_path": path,
                "spec": expanded_spec,
                "required_secrets": req_secrets,
                "missing_secrets": missing,
            })

    return {"servers": discovered, "warnings": warnings}
