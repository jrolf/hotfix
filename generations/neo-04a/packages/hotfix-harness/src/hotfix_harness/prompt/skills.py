"""Unified Skills and Slash-Command loader for ThoughtFlow Coder V3.

Loads built-in role starter skills (Zone 1) and user/project custom skills strictly from
``<HOTFIX_HOME>/skills/<name>/SKILL.md``, ``<cwd>/.tfc/skills/<name>/SKILL.md``, and optional
``commands/*.md`` aliases. Supports:
  - Progressive-disclosure Zone 2 catalog (only ``model_invocable`` skills, zero overhead if empty)
  - Explicit ``/name [args]`` slash invocation with ``$ARGUMENTS`` and ``$1..$9`` substitution
  - Optional ``!`cmd` `` inline shell preprocessing (trusted repos only, secret-scrubbed env)
  - Optional ``context: fork`` metadata for clean-room sub-agent execution
"""

import os
import re
import shlex
import subprocess

from hotfix_harness.config import project_hotfix_dir, project_legacy_tfc_dir, hotfix_home
from hotfix_harness.prompt.frontmatter import first_summary_line, parse_frontmatter
from hotfix_harness.sovereignty.redact import redact_text
from hotfix_harness.sovereignty.secrets import scrubbed_subprocess_env


PROMPT_DIR = os.path.dirname(os.path.abspath(__file__))
BUILTIN_SKILLS_DIR = os.path.join(PROMPT_DIR, "skills_builtin")
_SHELL_BANG_RE = re.compile(r"!`([^`\n]+)`")


def _parse_skill_file(path, is_command=False):
    """Parse frontmatter + body from a ``SKILL.md`` or ``commands/<name>.md`` file."""
    try:
        with open(path, "r", encoding="utf-8", errors="replace") as handle:
            raw = handle.read()
    except OSError:
        return None

    meta, body = parse_frontmatter(raw)
    body_clean = body.strip()
    if not body_clean:
        return None

    default_name = (
        os.path.splitext(os.path.basename(path))[0]
        if is_command
        else os.path.basename(os.path.dirname(path))
    )
    name = str(meta.get("name") or default_name).strip().lower()

    roles_val = meta.get("roles") or []
    if isinstance(roles_val, str):
        roles = [r.strip().lower() for r in roles_val.split(",") if r.strip()]
    elif isinstance(roles_val, list):
        roles = [str(r).strip().lower() for r in roles_val if str(r).strip()]
    else:
        roles = []

    trigger = str(meta.get("trigger") or meta.get("description") or "").strip() or first_summary_line(body_clean)
    user_invocable = bool(meta.get("user_invocable", True))
    default_model_inv = False if is_command else True
    if meta.get("disable-model-invocation") is True:
        model_invocable = False
    else:
        model_invocable = bool(meta.get("model_invocable", default_model_inv))

    return {
        "name": name,
        "roles": roles,
        "trigger": trigger,
        "description": trigger,
        "user_invocable": user_invocable,
        "model_invocable": model_invocable,
        "context": str(meta.get("context") or "").strip().lower(),
        "agent": str(meta.get("agent") or "").strip().lower(),
        "interactive_only": bool(meta.get("interactive_only", False)),
        "body": body_clean,
        "path": path,
    }


def load_seed_skill(role):
    """Return the built-in ``<=250``-word starter skill body for ``role`` (Zone 1)."""
    path = os.path.join(BUILTIN_SKILLS_DIR, str(role), "SKILL.md")
    if not os.path.isfile(path):
        return ""
    parsed = _parse_skill_file(path)
    if not parsed:
        return ""
    return parsed["body"]


def _normalize_inline_skill(raw, idx):
    """Normalize an inline skill dict from ``team.json`` into the canonical skill shape."""
    if not isinstance(raw, dict):
        return None
    body = str(raw.get("body") or "").strip()
    if not body:
        return None
    name = str(raw.get("name") or ("team_skill_%d" % idx)).strip().lower()
    roles = [str(r).strip().lower() for r in (raw.get("roles") or []) if str(r).strip()]
    desc = str(raw.get("description") or raw.get("trigger") or "").strip() or first_summary_line(body)
    return {
        "name": name,
        "roles": roles,
        "trigger": desc,
        "description": desc,
        "user_invocable": bool(raw.get("user_invocable", True)),
        "model_invocable": bool(raw.get("model_invocable", True)),
        "context": str(raw.get("context") or "").strip().lower(),
        "agent": str(raw.get("agent") or "").strip().lower(),
        "body": body,
        "path": "<team.json>",
    }


def _load_skills_root(skills_root, by_name):
    """Load every ``<name>/SKILL.md`` under ``skills_root`` into ``by_name``."""
    if not skills_root or not os.path.isdir(skills_root):
        return
    for entry in sorted(os.listdir(skills_root)):
        if entry.startswith("."):
            continue
        skill_md = os.path.join(skills_root, entry, "SKILL.md")
        if os.path.isfile(skill_md):
            parsed = _parse_skill_file(skill_md, is_command=False)
            if parsed:
                by_name[parsed["name"]] = parsed


def discover_extra_skills(role=None, cwd=None, home_dir=None, trusted=False, bare=False, inline_skills=None, hermetic=False, skill_dirs=None, interactive=False):
    """Discover custom skills from ``inline_skills`` and (unless ``bare``/``hermetic``) ``.tfc/``.

    ``skill_dirs`` is a list of extra skill roots a client ships with itself. Each
    root holds ``<name>/SKILL.md`` folders, the same layout as ``~/.hotfix/skills``.
    Those roots load even in a hermetic team, because the client named them. ``bare``
    still returns nothing, so eval and bare sessions stay unchanged.

    ``interactive`` defaults to False so eval catalogs stay byte-identical. Skills
    whose frontmatter sets ``interactive_only: true`` appear only when the caller
    passes ``interactive=True``.
    """
    if bare:
        return []

    _ROLE_STARTER_NAMES = frozenset({"scout", "researcher", "architect", "builder", "debugger", "verifier"})
    by_name = {}
    if not hermetic and os.path.isdir(BUILTIN_SKILLS_DIR):
        for entry in sorted(os.listdir(BUILTIN_SKILLS_DIR)):
            if entry.startswith(".") or entry in _ROLE_STARTER_NAMES:
                continue
            skill_md = os.path.join(BUILTIN_SKILLS_DIR, entry, "SKILL.md")
            if os.path.isfile(skill_md):
                parsed = _parse_skill_file(skill_md, is_command=False)
                if parsed:
                    parsed["path"] = "@self/prompt/skills_builtin/%s/SKILL.md" % entry
                    by_name[parsed["name"]] = parsed

    for idx, raw in enumerate(inline_skills or []):
        parsed = _normalize_inline_skill(raw, idx)
        if parsed:
            by_name[parsed["name"]] = parsed

    if not hermetic:
        bases = [home_dir or hotfix_home()]
        if cwd and trusted:
            bases.append(project_hotfix_dir(cwd))
            bases.append(project_legacy_tfc_dir(cwd))

        for base in bases:
            _load_skills_root(os.path.join(base, "skills"), by_name)

            cmds_root = os.path.join(base, "commands")
            if os.path.isdir(cmds_root):
                for fname in sorted(os.listdir(cmds_root)):
                    if fname.startswith(".") or not fname.endswith(".md"):
                        continue
                    cmd_md = os.path.join(cmds_root, fname)
                    if os.path.isfile(cmd_md):
                        parsed = _parse_skill_file(cmd_md, is_command=True)
                        if parsed and parsed["name"] not in by_name:
                            by_name[parsed["name"]] = parsed

    # Client skill roots are explicit session config, so they load after disk
    # skills and can replace a same-named skill the person already has.
    for skills_root in skill_dirs or []:
        _load_skills_root(str(skills_root or ""), by_name)

    found = []
    for name in sorted(by_name.keys()):
        sk = by_name[name]
        if role and sk["roles"] and str(role).lower() not in sk["roles"]:
            continue
        # Interactive-only skills stay out of eval Zone 2 even if the file is on disk.
        if sk.get("interactive_only") and not interactive:
            continue
        found.append(sk)
    return found


def format_progressive_skill_catalog(role=None, cwd=None, home_dir=None, trusted=False, bare=False, inline_skills=None, hermetic=False, skill_dirs=None, interactive=False):
    """Render a compact 1-line ``name: trigger (path)`` catalog for Zone 2 when extra skills exist."""
    if bare:
        return ""
    skills = [
        sk
        for sk in discover_extra_skills(
            role=role,
            cwd=cwd,
            home_dir=home_dir,
            trusted=trusted,
            bare=False,
            inline_skills=inline_skills,
            hermetic=hermetic,
            skill_dirs=skill_dirs,
            interactive=interactive,
        )
        if sk.get("model_invocable", True)
    ]
    if not skills:
        return ""
    lines = ["Available skills (read the file on demand with the read tool when one fits the request):"]
    for sk in skills[:20]:
        lines.append("- %s: %s (%s)" % (sk["name"], sk["trigger"] or "custom skill", sk["path"]))
    return "\n".join(lines)


def _expand_skill_args(body, raw_args):
    """Substitute ``$ARGUMENTS`` and positional ``$1..$9`` tokens inside a skill body."""
    args_str = str(raw_args or "").strip()
    try:
        tokens = shlex.split(args_str) if args_str else []
    except ValueError:
        tokens = args_str.split() if args_str else []

    has_placeholder = "$ARGUMENTS" in body or any(("$%d" % i) in body for i in range(1, 10))
    rendered = body.replace("$ARGUMENTS", args_str)
    for idx in range(1, 10):
        val = tokens[idx - 1] if idx - 1 < len(tokens) else ""
        rendered = rendered.replace("$%d" % idx, val)

    if args_str and not has_placeholder:
        rendered = rendered + "\n\nUser arguments: " + args_str
    return rendered


def _preprocess_shell_bangs(text, cwd=None, trusted=False, timeout=15):
    """Evaluate ``!`cmd` `` inline shell directives in skill bodies (trusted repos only)."""
    if "!`" not in text:
        return text

    def _replace(match):
        cmd = match.group(1).strip()
        if not trusted:
            return "[Skipped !`%s`: repository is not trusted]" % cmd
        try:
            proc = subprocess.run(
                cmd,
                shell=True,
                cwd=cwd or os.getcwd(),
                env=scrubbed_subprocess_env(),
                capture_output=True,
                text=True,
                timeout=timeout,
            )
            out = (proc.stdout or "") + (("\n" + proc.stderr) if proc.stderr else "")
            return redact_text(out.strip()[:2000])
        except Exception as exc:
            return "[Error running !`%s`: %s]" % (cmd, exc)

    return _SHELL_BANG_RE.sub(_replace, text)


def resolve_slash_invocation(prompt_text, cwd=None, home_dir=None, trusted=False, bare=False, inline_skills=None, hermetic=False, skill_dirs=None, interactive=False):
    """If ``prompt_text`` begins with ``/<skill> [args]``, return an expanded invocation dict or ``None``."""
    if bare:
        return None
    stripped = str(prompt_text or "").strip()
    if not stripped.startswith("/") or len(stripped) < 2:
        return None

    first_tok, _, rest = stripped[1:].partition(" ")
    skill_name = first_tok.strip().lower()
    if not skill_name or "/" in skill_name:
        return None

    skills = discover_extra_skills(
        role=None,
        cwd=cwd,
        home_dir=home_dir,
        trusted=trusted,
        bare=False,
        inline_skills=inline_skills,
        hermetic=hermetic,
        skill_dirs=skill_dirs,
        interactive=interactive,
    )
    matched = None
    for sk in skills:
        if sk["name"] == skill_name and sk.get("user_invocable", True):
            matched = sk
            break
    if matched is None:
        return None

    expanded = _expand_skill_args(matched["body"], rest.strip())
    expanded = _preprocess_shell_bangs(expanded, cwd=cwd, trusted=trusted)
    return {
        "skill": matched,
        "name": matched["name"],
        "args": rest.strip(),
        "context": matched.get("context") or "",
        "agent": matched.get("agent") or "",
        "expanded_prompt": "[Skill /%s]\n%s" % (matched["name"], expanded),
    }
