"""Ephemeral clean-room Specialist builder, Zone 2 evidence hydrator, and upward verdict extractor."""

import importlib.util
import json
import os
import re
import shutil
import subprocess
import sys

from thoughtflow import MEMORY, THOUGHT
from thoughtflow._util import extract_balanced_json

from hotfix_harness.llm_factory import price_usage
from hotfix_harness.mmu.tokens import default_calibrator
from hotfix_harness.prompt import (
    format_progressive_skill_catalog,
    load_always_rules,
    load_project_instructions,
    load_project_role_addendum,
    load_role_disposition,
    load_seed_skill,
    make_rule_injector,
)
from hotfix_harness.roles.beats import (
    append_decision,
    decision_line,
    delegate_role_choices,
    finish_model_beat,
    phase_prompt,
    plan_beat,
    run_decide,
)
from hotfix_harness.roles.contracts import UPWARD_VERDICT_SCHEMA, validate_and_cap_verdict, validate_task_contract
from hotfix_harness.roles.handoffs import closing_schema
from hotfix_harness.roles.mmu_agent import MMUAgent
from hotfix_harness.roles.phase_governor import evaluate_phase_governor
from hotfix_harness.sovereignty.redact import redact_text
from hotfix_harness.tools import SPECIALIST_ROLES, build_specialist_tools


_POINTER_SPAN_RE = re.compile(r"^([^:\s]+?)(?::(\d+)(?:-(\d+))?)?$")


VERDICT_PROMPT_TEMPLATE = (
    "Distill this specialist run into a concise, accurate JSON verdict matching the required schema.\n"
    "Rules:\n"
    "- Cite exact relative file:line spans and executed check outputs in 'summary' and 'evidence'.\n"
    "- List only files, contracts, or artifact IDs actually written or created in 'artifacts_written'.\n"
    "- Explicitly disclose any untested edge cases, skipped checks, or assumptions in 'uncertainties'.\n"
    "- For 'verifier', set status='passed' ONLY if all requirements, contracts, and checks succeeded; otherwise 'failed'.\n\n"
    "Task Contract:\n{contract_json}\n\n"
    "Mutated Workspace Paths Observed:\n{mutated_paths}\n\n"
    "Final Specialist Response:\n{final_response}\n\n"
    "Recent Trajectory Tail:\n{recent_tail}\n"
)


_NATIVE_EXT_BUILD_MARKERS = (
    "extension(",
    "cythonize(",
    "pybind11",
    "mesonpy",
    "meson-python",
    "scikit-build",
    "numpy.distutils",
)

_SKIP_TOP_PKG_DIRS = frozenset({
    "tests",
    "test",
    "testing",
    "doc",
    "docs",
    "examples",
    "example",
    "benchmarks",
    "benchmark",
    "scripts",
    "tools",
    "build",
    "dist",
    "venv",
    "node_modules",
    "__pycache__",
})

_ENV_PROBE_CACHE = {}


def _count_workspace_files(cwd, cap=2000):
    """Return tracked file count via ``git ls-files`` or a bounded ``os.walk`` fallback."""
    if os.path.exists(os.path.join(cwd, ".git")):
        try:
            proc = subprocess.run(
                ["git", "-C", cwd, "ls-files"],
                capture_output=True,
                text=True,
                timeout=2.0,
            )
            if proc.returncode == 0:
                return sum(1 for line in proc.stdout.splitlines() if line.strip())
        except (OSError, subprocess.SubprocessError):
            pass

    count = 0
    for _root, dirs, files in os.walk(cwd):
        dirs[:] = [
            d for d in dirs
            if not d.startswith(".")
            and d not in ("node_modules", "__pycache__", "venv", "build", "dist")
        ]
        count += len(files)
        if count >= cap:
            return cap
    return count


def _discover_top_python_package(cwd):
    """Return ``(import_root_dir, package_name)`` for a Python package repo, or ``(None, None)``."""
    if not (
        os.path.isfile(os.path.join(cwd, "setup.py"))
        or os.path.isfile(os.path.join(cwd, "pyproject.toml"))
        or os.path.isfile(os.path.join(cwd, "setup.cfg"))
    ):
        return None, None

    for sub in ("src", "lib", ""):
        base = os.path.join(cwd, sub) if sub else cwd
        if not os.path.isdir(base):
            continue
        try:
            entries = sorted(os.listdir(base))
        except OSError:
            continue
        for name in entries:
            if name.startswith((".", "_")) or name.lower() in _SKIP_TOP_PKG_DIRS:
                continue
            if not name.isidentifier():
                continue
            pkg_dir = os.path.join(base, name)
            if os.path.isdir(pkg_dir) and os.path.isfile(os.path.join(pkg_dir, "__init__.py")):
                return base, name
    return None, None


def _probe_host_python_import(cwd):
    """Run a <=1.5s host import check on the repo's top package and return a 1-line error if broken."""
    pkg_root, pkg_name = _discover_top_python_package(cwd)
    if not pkg_root or not pkg_name:
        return ""
    code_snip = "import sys; sys.path.insert(0, %r); import %s" % (pkg_root, pkg_name)
    try:
        proc = subprocess.run(
            [sys.executable or "python3", "-I", "-c", code_snip],
            cwd=cwd,
            capture_output=True,
            text=True,
            timeout=1.5,
        )
        if proc.returncode == 0:
            return ""
        stderr_lines = [ln.strip() for ln in (proc.stderr or "").splitlines() if ln.strip()]
        if stderr_lines:
            last_line = stderr_lines[-1]
            if any(err_k in last_line for err_k in ("ModuleNotFoundError", "ImportError", "SyntaxError", "OSError")):
                return last_line[:180]
    except (OSError, subprocess.SubprocessError):
        return ""
    return ""


def _probe_external_service_deps(cwd):
    """Return a short hint when a Node/web repo requires backing services absent on the host."""
    pkg_json_p = os.path.join(cwd, "package.json")
    if not os.path.isfile(pkg_json_p):
        return ""
    try:
        with open(pkg_json_p, "r", encoding="utf-8", errors="replace") as handle:
            raw = handle.read(49152).lower()
    except OSError:
        return ""
    has_compose = any(
        os.path.isfile(os.path.join(cwd, dc))
        for dc in ("docker-compose.yml", "docker-compose.yaml", "compose.yml", "compose.yaml")
    )
    svc_hits = [
        svc for svc in ("redis", "ioredis", "mongodb", "mongoose", "pg")
        if ('"%s"' % svc) in raw
    ]
    if svc_hits and (has_compose or '"nodebb"' in raw or '"connect-redis"' in raw):
        return ", ".join(svc_hits[:3])
    return ""


def probe_workspace_environment(cwd):
    """Probe workspace execution capabilities with zero LLM tokens (cached per workspace).

    Detects ``./tb_exec`` container wrappers, repo-local virtualenvs, tracked file counts,
    unbuilt native C/Cython extensions, missing host Python dependencies, and required
    external services (Redis/Mongo/Postgres) so specialists never waste 15+ turns fighting
    a broken host test runner when verification happens inside an evaluation container.
    """
    info = {
        "has_tb_exec": False,
        "has_repo_venv": False,
        "has_unbuilt_native_ext": False,
        "host_import_error": "",
        "requires_external_services": False,
        "external_service_hint": "",
        "tracked_file_count": 0,
        "has_pytest": False,
        "runners": ["unittest"],
    }
    if not cwd or not os.path.isdir(cwd):
        return info

    real_cwd = os.path.realpath(os.path.abspath(cwd))
    tb_path = os.path.join(real_cwd, "tb_exec")
    has_tb = os.path.isfile(tb_path) and os.access(tb_path, os.X_OK)
    cache_key = (real_cwd, has_tb)
    cached = _ENV_PROBE_CACHE.get(cache_key)
    if isinstance(cached, dict):
        return dict(cached)

    info["has_tb_exec"] = has_tb
    info["tracked_file_count"] = _count_workspace_files(real_cwd)

    for venv_rel in (".venv/bin/python", "venv/bin/python"):
        if os.path.isfile(os.path.join(real_cwd, venv_rel)):
            info["has_repo_venv"] = True
            break

    has_pytest = importlib.util.find_spec("pytest") is not None or shutil.which("pytest") is not None
    info["has_pytest"] = bool(has_pytest)
    if has_pytest:
        info["runners"].insert(0, "pytest")
    for bin_name in ("node", "go", "cargo"):
        if shutil.which(bin_name):
            info["runners"].append(bin_name)

    if not info["has_repo_venv"]:
        declares_native = os.path.isfile(os.path.join(real_cwd, "meson.build"))
        for cfg_name in ("setup.py", "pyproject.toml"):
            if declares_native:
                break
            cfg_p = os.path.join(real_cwd, cfg_name)
            if not os.path.isfile(cfg_p):
                continue
            try:
                with open(cfg_p, "r", encoding="utf-8", errors="replace") as handle:
                    head = handle.read(32768).lower()
                if any(m in head for m in _NATIVE_EXT_BUILD_MARKERS):
                    declares_native = True
                    break
            except OSError:
                continue
        found_so = False
        found_pyx = False
        checked_dirs = 0
        for _root_dir, dirs, files in os.walk(real_cwd):
            dirs[:] = [d for d in dirs if not d.startswith(".") and d not in ("node_modules", "__pycache__", "tests", "doc", "docs")]
            if any(f.endswith((".so", ".pyd")) for f in files):
                found_so = True
                break
            if any(f.endswith((".pyx", ".pxd")) for f in files):
                found_pyx = True
            checked_dirs += 1
            if checked_dirs >= 40:
                break
        if (declares_native or found_pyx) and not found_so:
            info["has_unbuilt_native_ext"] = True

    if not info["has_tb_exec"] and not info["has_repo_venv"]:
        if not info["has_unbuilt_native_ext"]:
            info["host_import_error"] = _probe_host_python_import(real_cwd)
        svc_hint = _probe_external_service_deps(real_cwd)
        if svc_hint:
            info["requires_external_services"] = True
            info["external_service_hint"] = svc_hint

    if len(_ENV_PROBE_CACHE) > 128:
        _ENV_PROBE_CACHE.clear()
    _ENV_PROBE_CACHE[cache_key] = dict(info)
    return info


def format_environment_fact_block(env_info, eval_mode=False):
    """Render a compact Zone 2 execution fact block from ``probe_workspace_environment``."""
    if not isinstance(env_info, dict):
        return ""
    lines = []
    file_count = int(env_info.get("tracked_file_count") or 0)
    if file_count > 0:
        lines.append("- Workspace tracked files: ~%d" % file_count)
    if eval_mode:
        lines.append(
            "- Workspace boundary: internal harness metadata is not part of the task; inspect only project source and test files."
        )
    if env_info.get("has_tb_exec"):
        lines.append(
            "- Container wrapper `./tb_exec` is PRESENT: execute all build, test, and runtime "
            "verification commands through `./tb_exec '<cmd>'` so work is verified inside the container."
        )
    if env_info.get("has_unbuilt_native_ext"):
        lines.append(
            "- Unbuilt C/Cython native extensions detected on host: do NOT run `setup.py build_ext`, "
            "`pip install`, or full-suite `pytest` on the host; verify behavior with `ast.parse` syntax "
            "checks and isolated pure-Python probes in `/tmp`."
        )
    elif env_info.get("host_import_error") and not env_info.get("has_tb_exec"):
        lines.append(
            "- Host Testbed Limitation: importing the top package on host Python fails (`%s`) because "
            "third-party dependencies reside in the grading container, not on this host. Do NOT loop on "
            "failing host `pytest` or `pip install`; verify changed logic via `ast.parse` syntax checks "
            "and isolated `/tmp` unit probes that test or mock the edited helpers directly."
            % env_info["host_import_error"]
        )
    if env_info.get("requires_external_services") and not env_info.get("has_tb_exec"):
        lines.append(
            "- Host Service Limitation: repository integration tests expect external backing services "
            "(%s) not running on this host. Do NOT loop on full `npm test` suites; verify your changes "
            "via `node --check` syntax validation and isolated `/tmp` unit probes."
            % (env_info.get("external_service_hint") or "redis/db")
        )
    runners = ", ".join(env_info.get("runners") or ["unittest"])
    if runners:
        lines.append("- Available host runners: %s" % runners)
    return "\n".join(lines)


def _hydrate_evidence_pointers(evidence_pointers, cwd, cap_tokens=1500, model_id=None, calibrator=None):
    """Inline up to ``cap_tokens`` of single-numbered workspace slices referenced in ``evidence_pointers``.

    Eliminates redundant cold re-reads across ``scout -> builder -> verifier`` by pre-hydrating
    referenced ``path:start-end`` or ``path`` spans directly into the Specialist's Zone 2 brief.
    """
    if not evidence_pointers or not cwd or cap_tokens <= 0:
        return ""

    root_real = os.path.realpath(os.path.abspath(cwd))
    cal = calibrator or default_calibrator()
    used_tokens = 0
    blocks = []
    seen_keys = set()

    for raw_ptr in evidence_pointers[:8]:
        token = str(raw_ptr or "").strip()
        if not token:
            continue
        # Allow entries like "pkg/mod.py:10-40 - helper note" by taking the leading path[:span] token.
        lead = token.split()[0].rstrip(",;)")
        match = _POINTER_SPAN_RE.match(lead)
        if not match:
            continue
        rel_cand = match.group(1).lstrip("./")
        if not rel_cand or rel_cand.startswith(".tfc"):
            continue

        joined = os.path.join(root_real, rel_cand)
        real_target = os.path.realpath(joined)
        if not (real_target.startswith(root_real + os.sep) and os.path.isfile(real_target)):
            continue

        start_s, end_s = match.group(2), match.group(3)
        if start_s and end_s:
            s_line = max(1, int(start_s))
            e_line = max(s_line, min(s_line + 119, int(end_s)))
        elif start_s:
            anchor = max(1, int(start_s))
            s_line = max(1, anchor - 20)
            e_line = anchor + 35
        else:
            s_line = 1
            e_line = 90

        dedupe_key = (rel_cand, s_line, e_line)
        if dedupe_key in seen_keys:
            continue
        seen_keys.add(dedupe_key)

        try:
            with open(real_target, "r", encoding="utf-8", errors="replace") as handle:
                lines = handle.read().splitlines()
        except OSError:
            continue

        total = len(lines)
        start_idx = min(total, s_line - 1)
        end_idx = min(total, e_line)
        numbered = ["%6d|%s" % (idx + 1, lines[idx]) for idx in range(start_idx, end_idx)]
        snippet = redact_text(
            "[Pinned %s | lines %d-%d of %d]\n%s"
            % (rel_cand, start_idx + 1 if total else 0, end_idx, total, "\n".join(numbered))
        )
        est = cal.estimate_text(snippet, model_id=model_id)
        if used_tokens + est > cap_tokens:
            remaining = cap_tokens - used_tokens
            if remaining < 180:
                break
            max_chars = max(240, int(remaining * cal.ratio_for(model_id)))
            snippet = snippet[:max_chars].rstrip() + "\n... [pinned slice trimmed to Zone 2 evidence cap]"
            est = cal.estimate_text(snippet, model_id=model_id)

        blocks.append(snippet)
        used_tokens += est
        if used_tokens >= cap_tokens:
            break

    if not blocks:
        return ""
    return "<pinned_evidence>\n%s\n</pinned_evidence>" % "\n\n".join(blocks)


def _build_zone2_specialist_brief(
    contract,
    cwd,
    artifact_store=None,
    config=None,
    home_dir=None,
    trusted=False,
    model_id=None,
    calibrator=None,
    inline_rules=None,
    inline_skills=None,
    hermetic=False,
):
    """Compile the Specialist's Zone 2 context (7-Part Contract + hydrated evidence + repo rules)."""
    sections = ["## 7-Part Task Contract\n" + json.dumps(contract, indent=2, sort_keys=True)]

    if artifact_store is not None and contract.get("locked_contracts"):
        inlined = []
        for cid in contract["locked_contracts"][:4]:
            try:
                body = artifact_store.get_text(cid)
                inlined.append("[%s]\n%s" % (cid, body[:2000]))
            except KeyError:
                inlined.append("[%s]" % cid)
        if inlined:
            sections.append("## Locked Interface Contracts\n" + "\n\n".join(inlined))

    ev_cap = int((config or {}).get("zone2_evidence_cap_tokens", 1500))
    hydrated = _hydrate_evidence_pointers(
        contract.get("evidence_pointers") or [],
        cwd=cwd,
        cap_tokens=ev_cap,
        model_id=model_id,
        calibrator=calibrator,
    )
    if hydrated:
        sections.append("## Hydrated Evidence Slices\n" + hydrated)

    role = contract["role"]
    bare = bool((config or {}).get("bare"))
    if not bare and not hermetic:
        proj_addendum = load_project_role_addendum(role, cwd=cwd)
        if proj_addendum:
            sections.append("## Project Role Addendum\n" + proj_addendum)

    proj_instructions = load_project_instructions(cwd=cwd, max_chars=4000)
    if proj_instructions:
        sections.append(proj_instructions)

    always_rules = load_always_rules(
        cwd=cwd,
        home_dir=home_dir,
        cap_tokens=int((config or {}).get("zone2_rules_cap_tokens") or 1800),
        bare=bare,
        trusted=trusted,
        model_id=model_id,
        inline_rules=inline_rules,
        hermetic=hermetic,
    )
    if always_rules:
        sections.append("## Workspace Rules\n" + always_rules)

    extra_skills = format_progressive_skill_catalog(
        role,
        cwd=cwd,
        home_dir=home_dir,
        trusted=trusted,
        bare=bare,
        inline_skills=inline_skills,
        hermetic=hermetic,
    )
    if extra_skills:
        sections.append(extra_skills)

    if role in ("scout", "architect", "builder", "debugger"):
        from hotfix_harness.tools.toolchain import format_recon_toolchain_header
        sections.append(format_recon_toolchain_header(home_dir=home_dir))

    if cwd and role in ("scout", "builder", "debugger"):
        from hotfix_harness.config import eval_enforced
        from hotfix_harness.tools.common import resolve_scratch_root

        is_eval = eval_enforced(config)
        env_facts = format_environment_fact_block(probe_workspace_environment(cwd), eval_mode=is_eval)
        s_root = resolve_scratch_root(config=config)
        if s_root and role in ("builder", "debugger"):
            env_facts = (env_facts + "\n" if env_facts else "") + (
                "- Scratch root: write temporary scripts or probes under `/tmp/` (privately isolated at `%s`), never as untracked files inside `%s`."
                % (s_root, cwd)
            )
        if env_facts:
            sections.append("## Workspace Execution Environment\n" + env_facts)

    if cwd:
        sections.append("Workspace Root: %s" % cwd)
    return "\n\n".join(sections)


def normalize_verifier_verdict(parsed):
    """Map a V4a verifier object ``{passed, reason, next_action}`` onto the verdict schema.

    V4a Slice D asks the clean-room verifier for exactly three keys, which are easier for
    a model to fill faithfully than the generic seven-key verdict:

        {"passed": false, "reason": "slugify('A  B') returns 'a--b'; the task wants 'a-b'",
         "next_action": "Collapse repeated separators in slugify() before joining."}

    It becomes ``status`` passed/failed, ``summary`` = reason, ``recommended_next`` =
    next_action, and (when failed) ``uncertainties`` = [reason]. Dicts that already carry
    ``status`` pass through untouched, so older verifier prompts keep working.
    """
    if not isinstance(parsed, dict) or "passed" not in parsed or "status" in parsed:
        return parsed
    raw_passed = parsed.get("passed")
    if isinstance(raw_passed, str):
        passed = raw_passed.strip().lower() in ("true", "yes", "pass", "passed")
    else:
        passed = bool(raw_passed)
    reason = str(parsed.get("reason") or "").strip()
    next_action = str(parsed.get("next_action") or "").strip()
    return {
        "status": "passed" if passed else "failed",
        "summary": reason or ("Verifier passed." if passed else "Verifier failed without a stated reason."),
        "artifacts_written": [],
        "evidence": list(parsed.get("evidence") or []),
        "locked_micro_decisions": [],
        "uncertainties": [] if passed else [reason or "unspecified verifier failure"],
        "recommended_next": "" if passed else next_action,
    }


def verifier_outcome(verdict):
    """Return the plain ``{passed, reason, next_action, inconclusive}`` dict for a verifier verdict.

    Fixes the V4c ``partial`` loop-break bug: a ``partial`` verdict that carries actionable
    ``recommended_next`` or ``uncertainties`` is treated as an actionable failure
    (``passed=False, inconclusive=False``) so ``run_verify_repair_rounds`` enters warm repair.
    Only an empty non-JSON fallback with neither ``recommended_next`` nor ``uncertainties``
    is treated as ``inconclusive=True``.
    """
    v = verdict or {}
    status = str(v.get("status") or "").strip().lower()
    reason = str(v.get("summary") or "").strip()
    next_action = str(v.get("recommended_next") or "").strip()
    uncertainties = [str(u).strip() for u in (v.get("uncertainties") or []) if str(u).strip()]
    if status == "passed":
        return {"passed": True, "reason": reason, "next_action": "", "inconclusive": False}
    if status == "failed":
        return {"passed": False, "reason": reason, "next_action": next_action, "inconclusive": False}
    if status == "partial" and (next_action or uncertainties):
        fallback_next = next_action or ("; ".join(uncertainties))
        return {"passed": False, "reason": reason, "next_action": fallback_next, "inconclusive": False}
    return {
        "passed": False,
        "reason": reason,
        "next_action": next_action,
        "inconclusive": True,
    }


def _try_parse_inline_verdict(text):
    """Extract a structured verdict JSON object from ``text`` if present.

    Accepts the generic verdict (``status`` + ``summary``) and the V4a verifier object
    (``passed`` + ``reason`` + ``next_action``), normalizing the latter.
    """
    raw = str(text or "").strip()
    if not raw or "{" not in raw:
        return None
    # Prefer the trailing JSON object when prose precedes the closing verdict block.
    last_brace = raw.rfind("{")
    candidates = []
    if last_brace > 0:
        tail_ext = extract_balanced_json(raw[last_brace:])
        if tail_ext:
            candidates.append(tail_ext)
    first_ext = extract_balanced_json(raw)
    if first_ext and first_ext not in candidates:
        candidates.append(first_ext)

    for cand in reversed(candidates) if len(candidates) > 1 else candidates:
        try:
            parsed = json.loads(cand)
        except ValueError:
            continue
        if isinstance(parsed, dict) and "status" in parsed and "summary" in parsed:
            return parsed
        if isinstance(parsed, dict) and "passed" in parsed and ("reason" in parsed or "next_action" in parsed):
            return normalize_verifier_verdict(parsed)
    return None


def strip_trailing_verdict_json(text):
    """Return human-readable prose from ``text`` with trailing verdict JSON chrome removed."""
    raw = str(text or "").strip()
    if not raw:
        return ""
    # Strip trailing fenced ```json ... ``` verdict block if present.
    fenced_idx = raw.rfind("```")
    if fenced_idx != -1:
        open_fence = raw.rfind("```", 0, fenced_idx)
        if open_fence != -1:
            inner = raw[open_fence + 3:fenced_idx].strip()
            if inner.lower().startswith("json"):
                inner = inner[4:].strip()
            try:
                parsed = normalize_verifier_verdict(json.loads(inner))
                if isinstance(parsed, dict) and "status" in parsed and "summary" in parsed:
                    prose = raw[:open_fence].strip()
                    return prose or str(parsed.get("summary") or "").strip()
            except ValueError:
                pass

    # Strip bare trailing JSON object when it is a verdict dict.
    extracted = _try_parse_inline_verdict(raw)
    if extracted is not None:
        json_str = extract_balanced_json(raw[raw.rfind("{"):]) or extract_balanced_json(raw)
        if json_str and raw.rstrip().endswith(json_str):
            prefix = raw[:raw.rfind(json_str)].strip()
            if prefix:
                return prefix
            return str(extracted.get("summary") or "").strip()
    return raw


def _run_closing_thought(role, llm, contract, final_resp, ephemeral_memory, mutated_paths, contracts_written):
    """Run one closing ``THOUGHT``. Return ``(verdict_or_none, usage_or_none)``.

    History is not included. The evidence is the contract, the mutated paths,
    and a short tail of the specialist transcript. A failed parse returns None
    so the caller can scrape or synthesize.
    """
    if llm is None or not callable(getattr(llm, "call", None)):
        return None, None
    msgs = ephemeral_memory.get_llm_msgs(format="openai") if ephemeral_memory is not None else []
    tail_snippets = []
    for msg in msgs[-8:]:
        tail_snippets.append("[%s] %s" % (msg.get("role", "msg"), str(msg.get("content") or "")[:400]))
    prompt = (
        "Close this {role} task. Return only the schema fields.\n"
        "Contract:\n{contract_json}\n\n"
        "Mutated paths: {mutated_paths}\n\n"
        "Final message:\n{final_response}\n\n"
        "Recent tail:\n{recent_tail}\n"
    )
    thought = THOUGHT(
        name="specialist_close",
        llm=llm,
        prompt=prompt,
        template_mode="substitute",
        include_history=False,
        hold_msg=True,
        max_retries=1,
        output_schema=closing_schema(role),
    )
    scratch = MEMORY()
    try:
        scratch = thought(
            scratch,
            {
                "role": role,
                "contract_json": json.dumps(contract or {}, sort_keys=True)[:4000],
                "mutated_paths": ", ".join(list(mutated_paths or []) + list(contracts_written or [])) or "(none)",
                "final_response": str(final_resp or "")[:2000],
                "recent_tail": "\n".join(tail_snippets),
            },
        )
    except Exception:
        return None, None
    usage = None
    last_u = getattr(llm, "last_usage", None)
    if isinstance(last_u, dict):
        usage = dict(last_u)
    outcome = scratch.get_var("specialist_close_outcome") or {}
    candidate = scratch.get_var("specialist_close_result")
    if not (outcome.get("ok") and isinstance(candidate, dict)):
        return None, usage
    if role == "verifier":
        return normalize_verifier_verdict(candidate), usage
    if role == "scout" and isinstance(candidate.get("spans"), list):
        candidate = dict(candidate)
        candidate["spans"] = list(candidate["spans"])[:8]
    return dict(candidate), usage


def _extract_specialist_verdict(
    ephemeral_memory,
    contract,
    llm,
    mutated_paths,
    contracts_written,
    artifact_store,
    cwd,
    config,
    model_id=None,
    calibrator=None,
):
    """Extract and cap the ``<=1,200``-token verdict dict and report any fallback THOUGHT usage."""
    role = contract["role"]
    last_msg = ephemeral_memory.last_asst_msg()
    if isinstance(last_msg, dict):
        final_resp = str(last_msg.get("content") or "").strip()
    else:
        final_resp = str(last_msg or "").strip()

    thought_usage = None
    raw_verdict = None
    if bool((config or {}).get("enable_closing_thought", True)):
        closed, thought_usage = _run_closing_thought(
            role=role,
            llm=llm,
            contract=contract,
            final_resp=final_resp,
            ephemeral_memory=ephemeral_memory,
            mutated_paths=mutated_paths,
            contracts_written=contracts_written,
        )
        if isinstance(closed, dict):
            raw_verdict = closed

    if raw_verdict is None:
        raw_verdict = _try_parse_inline_verdict(final_resp)

    skip_cold_thought = bool((config or {}).get("deterministic_fast_path_verdict", True)) and role != "verifier"
    if (
        raw_verdict is None
        and not bool((config or {}).get("enable_closing_thought", True))
        and not skip_cold_thought
        and llm is not None
        and callable(getattr(llm, "call", None))
    ):
        msgs = ephemeral_memory.get_llm_msgs(format="openai")
        tail_snippets = []
        for m in msgs[-10:]:
            tail_snippets.append("[%s] %s" % (m.get("role", "msg"), str(m.get("content") or "")[:500]))

        verdict_mem = MEMORY()
        thought = THOUGHT(
            name="specialist_verdict",
            llm=llm,
            prompt=VERDICT_PROMPT_TEMPLATE,
            template_mode="substitute",
            include_history=False,
            hold_msg=True,
            max_retries=1,
            output_schema=UPWARD_VERDICT_SCHEMA,
        )
        try:
            verdict_mem = thought(
                verdict_mem,
                {
                    "contract_json": json.dumps(contract, indent=2, sort_keys=True),
                    "mutated_paths": ", ".join(mutated_paths + contracts_written) or "(none)",
                    "final_response": final_resp[:2000],
                    "recent_tail": "\n".join(tail_snippets),
                },
            )
            last_u = getattr(llm, "last_usage", None)
            if isinstance(last_u, dict):
                thought_usage = dict(last_u)
            outcome = verdict_mem.get_var("specialist_verdict_outcome") or {}
            candidate = verdict_mem.get_var("specialist_verdict_result")
            if outcome.get("ok") and isinstance(candidate, dict):
                raw_verdict = dict(candidate)
        except Exception:
            raw_verdict = None

    if raw_verdict is None:
        default_status = "completed"
        if role == "verifier":
            # V4a: a verifier that produced no verdict (often cut off at its stage deadline)
            # is inconclusive ("partial"), never an implicit pass.
            lowered = final_resp.lower()
            if "fail" in lowered or "defect" in lowered:
                default_status = "failed"
            else:
                default_status = "partial"
        raw_verdict = {
            "status": default_status,
            "summary": final_resp[:800] or ("Completed %s task %s." % (role, contract["task_id"])),
            "artifacts_written": list(mutated_paths) + list(contracts_written),
            "evidence": [],
            "locked_micro_decisions": [],
            "uncertainties": [],
            "recommended_next": "",
        }
    else:
        existing_arts = list(raw_verdict.get("artifacts_written") or [])
        for path in list(mutated_paths) + list(contracts_written):
            if path not in existing_arts:
                existing_arts.append(path)
        raw_verdict["artifacts_written"] = existing_arts

    cap_tokens = int((config or {}).get("upward_verdict_cap_tokens") or 1200)
    capped = validate_and_cap_verdict(
        raw_verdict,
        artifact_store=artifact_store,
        cwd=cwd,
        cap_tokens=cap_tokens,
        model_id=model_id,
        calibrator=calibrator,
    )
    try:
        from hotfix_harness.roles.handoffs import persist_handoff, synthesize_failure_handoff
        stage_name = str((contract or {}).get("role") or "specialist")
        payload = capped
        if not str(capped.get("summary") or "").strip() or capped.get("summary") == "Specialist finished without summary.":
            payload = synthesize_failure_handoff(stage_name, "no-handoff", capped.get("summary") or "")
        scratch = str((config or {}).get("scratch_root") or "")
        persist_handoff(payload, cwd=cwd or "", scratch_root=scratch, stage=stage_name)
    except OSError:
        pass
    return capped, thought_usage


def _phase_state(agent, contract, beat, last_observation, last_tool, empty_continuation, continuation_class):
    """Build the compact state dict a phase decision is allowed to see."""
    paths = [str(p) for p in (contract.get("allowed_paths") or []) if str(p).strip() and str(p) != "**"]
    has_draft = bool(agent.has_draft()) if hasattr(agent, "has_draft") else False
    checks = 0
    if has_draft and int(getattr(agent, "last_test_exec_step", 0) or 0) >= int(getattr(agent, "last_edit_step", 0) or 0):
        if int(getattr(agent, "last_edit_step", 0) or 0) > 0:
            checks = 1
    own = int(agent.stats.get("prompt_tokens") or 0) + int(agent.stats.get("completion_tokens") or 0)
    gov = evaluate_phase_governor(
        {
            "turn": beat,
            "elapsed_s": 0.0,
            "total_tokens": own,
            "mutated_files": 1 if has_draft else 0,
            "emitted_cues": getattr(agent, "_emitted_phase_cues", set()),
        },
        agent.config,
    )
    out_of_lease = "outside" in str(last_observation or "").lower() and "lease" in str(last_observation or "").lower()
    return {
        "role": contract.get("role") or agent.role_name,
        "lane": str((agent.config or {}).get("lane") or ""),
        "beat": beat,
        "has_draft": has_draft,
        "checks_since_edit": checks,
        "last_tool": last_tool,
        "last_observation": str(last_observation or "")[:800],
        "lease_valid": True,
        "out_of_lease": out_of_lease,
        "scout_calls": int(getattr(agent, "scout_calls", 0) or 0),
        "debugger_calls": int(getattr(agent, "debugger_calls", 0) or 0),
        "named_paths": bool(paths),
        "governor_cue": gov.get("cue") or "",
        "force_continuation": bool(empty_continuation),
        "continuation_class": continuation_class or "",
        "task": str(contract.get("objective") or "")[:800],
    }


def _latest_tool_observation(memory):
    """Return ``(text, tool_name)`` from the newest tool message, or empty strings."""
    getter = getattr(memory, "get_msgs", None)
    msgs = getter() if callable(getter) else []
    for msg in reversed(list(msgs or [])):
        if msg.get("role") == "tool":
            return str(msg.get("content") or "")[:800], str(msg.get("name") or "")
    return "", ""


def _dispatch_delegate_decision(agent, tools, llm, contract, config, state):
    """Choose a role and a contract, then call ``delegate_task`` if both succeed.

    An empty role choice or a failed contract thought does not dispatch.
    Returns a short observation string for the next beat.
    """
    tool = None
    for item in tools or []:
        if getattr(item, "name", "") == "delegate_task":
            tool = item
            break
    names = delegate_role_choices(
        ["scout", "researcher", "architect", "builder", "debugger", "verifier"],
        scout_calls=state.get("scout_calls") or 0,
        debugger_calls=state.get("debugger_calls") or 0,
    )
    if tool is None or not names:
        return "delegate unavailable", ""
    picked, source, usage, margin, confidence = run_decide(
        "delegate_role",
        llm,
        "Choose the specialist role for the next contract. Empty means do not delegate.",
        names,
        names[0],
        state,
    )
    if not picked:
        return "delegation declined", ""
    prompt = (
        "Write the task contract for role {role}. Objective only, grounded in the task.\n"
        "Task: {task}\n"
    )
    thought = THOUGHT(
        name="delegate_contract",
        llm=llm,
        prompt=prompt,
        template_mode="substitute",
        include_history=False,
        hold_msg=True,
        max_retries=1,
        output_schema={
            "type": "object",
            "required": ["objective"],
            "properties": {
                "objective": {"type": "string"},
                "allowed_paths": {"type": "array", "items": {"type": "string"}},
            },
        },
    )
    scratch = MEMORY()
    try:
        scratch = thought(scratch, {"role": picked, "task": str(contract.get("objective") or "")[:1500]})
    except Exception:
        return "delegation contract failed", picked
    outcome = scratch.get_var("delegate_contract_outcome") or {}
    body = scratch.get_var("delegate_contract_result")
    if not (outcome.get("ok") and isinstance(body, dict) and str(body.get("objective") or "").strip()):
        return "delegation contract failed", picked
    try:
        built = validate_task_contract({
            "task_id": "%s-d" % (contract.get("task_id") or "T"),
            "role": picked,
            "objective": body.get("objective"),
            "allowed_paths": body.get("allowed_paths") or contract.get("allowed_paths") or ["**"],
            "acceptance_checks": contract.get("acceptance_checks") or [],
        })
    except ValueError:
        return "delegation contract failed", picked
    try:
        rendered = tool({
            "assignments": [built],
            "concurrency": "auto",
            "verified_workflow": False,
        })
    except Exception as exc:
        return "delegation error: %s" % exc, picked
    if picked == "scout":
        agent.scout_calls = int(getattr(agent, "scout_calls", 0) or 0) + 1
    if picked == "debugger":
        agent.debugger_calls = int(getattr(agent, "debugger_calls", 0) or 0) + 1
    return str(rendered or "")[:800], picked


def _run_phase_beats(agent, memory, contract, tools, llm, config, emit_event, max_beats, decision_holder):
    """Run doctrine and ``DECIDE`` beats, one actuation each, on ``memory``."""
    available = [t.name for t in tools]
    agent.stats["phase_calls"] = int(agent.stats.get("phase_calls") or 0)
    agent.stats["phase_prompt_tokens"] = int(agent.stats.get("phase_prompt_tokens") or 0)
    agent.stats["phase_completion_tokens"] = int(agent.stats.get("phase_completion_tokens") or 0)
    last_observation = ""
    last_tool = ""
    continuation_pending = False
    continuation_class = ""
    continuations_used = 0
    beat = 0
    limit = max(1, int(max_beats or 1))
    while beat < limit:
        beat += 1
        state = _phase_state(
            agent,
            contract,
            beat,
            last_observation,
            last_tool,
            continuation_pending,
            continuation_class,
        )
        preview = plan_beat(state, available)
        if preview.get("needs_model"):
            if bool((config or {}).get("enable_phase_decide", True)):
                picked, source, usage, margin, confidence = run_decide(
                    preview["name"],
                    llm,
                    phase_prompt(state),
                    preview["choices"],
                    preview["default"],
                    state,
                )
                record = finish_model_beat(
                    preview,
                    picked,
                    source,
                    usage=usage,
                    margin=margin,
                    confidence=confidence,
                    available=available,
                )
                agent.stats["phase_calls"] = int(agent.stats.get("phase_calls") or 0) + 1
                agent.stats["phase_prompt_tokens"] = int(agent.stats.get("phase_prompt_tokens") or 0) + int((usage or {}).get("prompt_tokens") or 0)
                agent.stats["phase_completion_tokens"] = int(agent.stats.get("phase_completion_tokens") or 0) + int((usage or {}).get("completion_tokens") or 0)
            else:
                record = finish_model_beat(
                    preview,
                    preview.get("default"),
                    "doctrine",
                    available=available,
                )
        else:
            record = preview["record"]
        record = append_decision(memory, record, emit_event=emit_event)
        decision_holder["line"] = decision_line(record)
        if record.get("reason") == "commit_draft" and callable(emit_event):
            emit_event({
                "type": "hotfix_pacing_reminder",
                "role": contract.get("role"),
                "cue": "COMMIT_DRAFT",
                "source": "doctrine",
            })
        if record.get("choice") == "stop":
            break
        continuation_pending = False
        if record.get("choice") == "delegate" and bool((config or {}).get("enable_delegate_decide", True)):
            text, picked_role = _dispatch_delegate_decision(agent, tools, llm, contract, config, state)
            last_observation = text
            last_tool = "delegate_task"
            memory.add_msg("assistant", "Delegation %s: %s" % (picked_role or "none", text[:500]))
            continue
        agent.allow = list(record.get("allow") or [])
        agent.max_iterations = 1
        memory = agent(memory)
        last_observation, last_tool = _latest_tool_observation(memory)
        had_tools = bool(getattr(agent, "last_had_tool_calls", False))
        if not had_tools and bool((config or {}).get("enable_stop_decide", True)):
            if continuations_used < 1 and record.get("choice") in ("edit", "verify"):
                continuations_used += 1
                continuation_pending = True
                continuation_class = record.get("choice")
                continue
            stop = append_decision(
                memory,
                {
                    "kind": "decide",
                    "name": "%s_phase" % (contract.get("role") or "agent"),
                    "beat": beat,
                    "choice": "stop",
                    "source": "doctrine",
                    "allow": [],
                    "margin": None,
                    "confidence": None,
                    "reason": "empty_tool_turn",
                    "usage": {"prompt_tokens": 0, "completion_tokens": 0, "cached_tokens": 0},
                },
                emit_event=emit_event,
            )
            decision_holder["line"] = decision_line(stop)
            break
        if continuations_used and record.get("reason") == "empty_tool_continuation":
            stop = append_decision(
                memory,
                {
                    "kind": "decide",
                    "name": "%s_phase" % (contract.get("role") or "agent"),
                    "beat": beat,
                    "choice": "stop",
                    "source": "doctrine",
                    "allow": [],
                    "margin": None,
                    "confidence": None,
                    "reason": "empty_tool_turn",
                    "usage": {"prompt_tokens": 0, "completion_tokens": 0, "cached_tokens": 0},
                },
                emit_event=emit_event,
            )
            decision_holder["line"] = decision_line(stop)
            break
    return memory


def execute_specialist_loop(
    contract,
    hop,
    run_id,
    llm,
    model_spec,
    config,
    cwd,
    artifact_store,
    vector_index=None,
    delegate_tool=None,
    mcp_servers=None,
    base_tree_hash=None,
    epochs_dir=None,
    home_dir=None,
    trusted=False,
    calibrator=None,
    emit_event=None,
    cancel_event=None,
    stream_events=False,
    agent_spec=None,
    policy_engine=None,
    hook_bus=None,
    team_config=None,
    hermetic_team=False,
    stage_deadline_monotonic=None,
    stage_token_limit=None,
    max_iterations_override=None,
):
    """Instantiate a brand-new clean-room ``MEMORY()`` and run one Specialist to verdict.

    ``stage_deadline_monotonic`` (V4a Slice A) is the absolute deadline for this specialist's
    stage; it is bound onto the ``MMUAgent`` and its LLM. ``None`` keeps trial-only pacing.
    """
    role = contract["role"]
    ephemeral_memory = MEMORY()
    bare = bool((config or {}).get("bare"))
    inline_rules = (team_config or {}).get("rules") if isinstance(team_config, dict) else None
    inline_skills = (team_config or {}).get("skills") if isinstance(team_config, dict) else None

    mutated_paths = []
    contracts_written = []
    file_snapshots = {}
    resolved_model_id = (model_spec or {}).get("model")

    runtime_ctx = {
        "cwd": cwd,
        "run_id": run_id,
        "role": role,
        "hop": hop,
        "config": config,
        "allowed_paths": contract.get("allowed_paths"),
        "artifact_store": artifact_store,
        "vector_index": vector_index,
        "base_tree_hash": base_tree_hash,
        "mutated_paths": mutated_paths,
        "contracts_written": contracts_written,
        "file_snapshots": file_snapshots,
        "model_id": resolved_model_id,
        "calibrator": calibrator,
        "cancel": cancel_event,
        "on_file_read": make_rule_injector(
            cwd,
            home_dir=home_dir,
            bare=bare,
            trusted=trusted,
            inline_rules=inline_rules,
            hermetic=bool(hermetic_team),
        ),
        "on_artifact": (
            (lambda rec: emit_event({"type": "hotfix_artifact", **rec}))
            if callable(emit_event)
            else None
        ),
    }

    tools = build_specialist_tools(
        role=role,
        runtime_ctx=runtime_ctx,
        delegate_tool=delegate_tool,
        mcp_servers=mcp_servers,
        agent_spec=agent_spec,
    )
    if not bare and not hermetic_team:
        from hotfix_harness.ext.tools_loader import build_unified_extra_tools

        extra_tools = build_unified_extra_tools(
            runtime_ctx=runtime_ctx,
            mcp_servers=None,
            cwd=cwd,
            home_dir=home_dir,
            trusted=trusted,
            bare=False,
        )
        existing_names = {t.name for t in tools}
        for et in extra_tools:
            if et.name not in existing_names:
                tools.append(et)
                existing_names.add(et.name)

    team_prompt = (agent_spec.get("system_prompt") or "") if isinstance(agent_spec, dict) else ""
    team_seed = (agent_spec.get("seed_skill") or "") if isinstance(agent_spec, dict) else ""
    custom_body = (
        agent_spec.get("body")
        if (
            agent_spec
            and agent_spec.get("body")
            and (agent_spec.get("scope") not in ("builtin", "team") or role not in SPECIALIST_ROLES)
        )
        else ""
    )
    disposition = team_prompt or custom_body or load_role_disposition(role, cwd=cwd, home_dir=home_dir, zone1_frozen=True)
    seed_skill = team_seed if (isinstance(agent_spec, dict) and "seed_skill" in agent_spec) else ("" if custom_body else load_seed_skill(role))

    role_spec = {
        "role": role,
        "hop": hop,
        "disposition": disposition,
        "seed_skill": seed_skill,
    }
    zone2_brief = _build_zone2_specialist_brief(
        contract=contract,
        cwd=cwd,
        artifact_store=artifact_store,
        config=config,
        home_dir=home_dir,
        trusted=trusted,
        model_id=resolved_model_id,
        calibrator=calibrator,
        inline_rules=inline_rules,
        inline_skills=inline_skills,
        hermetic=bool(hermetic_team),
    )

    hop_caps = list(config.get("hop_max_iterations") or [40, 36, 16, 8])
    max_iters = hop_caps[min(hop, len(hop_caps) - 1)]
    if max_iterations_override is not None and int(max_iterations_override) > 0:
        max_iters = min(max_iters, int(max_iterations_override))

    acceptance_text = "; ".join(contract.get("acceptance_checks") or ["Verify objective completion."])
    recipe_text = str(contract.get("verify_recipe") or "").strip()
    recipe_line = ("\nVerify Recipe: %s" % recipe_text) if recipe_text else ""
    if role == "verifier":
        # V4a Slice D: the verifier answers with three keys; ``next_action`` feeds the warm
        # repair prompt (then the debugger contract) when the audit fails.
        task_prompt = (
            "Execute Task %s (%s):\nObjective: %s\nAcceptance Checks: %s%s\n"
            "State what you checked and what you observed first, then end your final message "
            "with a single compact JSON object:\n"
            '{"passed": true or false, "reason": "the decisive evidence, with file:line or check output", '
            '"next_action": "if failed: the one concrete fix the builder should make; otherwise empty"}'
        ) % (contract["task_id"], role, contract["objective"], acceptance_text, recipe_line)
    elif role == "scout":
        task_prompt = (
            "Execute Task %s (%s):\nObjective: %s\nAcceptance Checks: %s%s\n"
            "Batch parallel `grep`, `ast_search`, `find`, and `read_slice` calls per turn to localize "
            "all primary edit files AND paired cross-file callers/exports/configs/tests quickly.\n"
            "State your localization map clearly first, then end your final message with a single "
            "compact JSON object (up to 8 spans tagged target, caller, export, config, or test):\n"
            '{"status": "completed", "summary": "concise multi-file localization map + paired callers", '
            '"spans": [{"path": "rel/path.py", "lines": "10-80", "tag": "target", "reason": "function to edit"}], '
            '"evidence": ["rel/path.py:10-80", "rel/caller.py:20-60"], '
            '"test_command": "pytest path/to/test_file.py -k test_name", '
            '"artifacts_written": [], "uncertainties": []}'
        ) % (contract["task_id"], role, contract["objective"], acceptance_text, recipe_line)
    else:
        task_prompt = (
            "Execute Task %s (%s):\nObjective: %s\nAcceptance Checks: %s%s\n"
            "Provide a clear, direct explanation of your findings or changes first, then end your "
            "final message with a single compact JSON object:\n"
            '{"status": "completed", "blocked", or "partial", "summary": "concise findings with exact '
            'file:line citations and check outputs", "artifacts_written": ["rel/path.py"], "uncertainties": [], '
            '"notes_concerns_deviations": "(none) or what the contract got wrong", '
            '"brief_feedback": "", "suggested_follow_ups": []}'
        ) % (contract["task_id"], role, contract["objective"], acceptance_text, recipe_line)
    ephemeral_memory.add_msg("user", task_prompt)

    phase_roles = list((config or {}).get("phase_decide_roles") or ["builder", "debugger"])
    use_phase = bool((config or {}).get("enable_phase_decide", True)) and role in phase_roles
    agent_config = dict(config or {})
    if use_phase:
        # The beat loop owns continuation. Internal re-entry would spend a second
        # model call inside a beat that was supposed to be one actuation.
        agent_config["max_no_draft_reentries"] = 0
        agent_config["max_green_closure_nudges"] = 0
        agent_config["max_length_truncation_retries"] = 0
        agent_config["require_green_closure"] = False

    decision_holder = {"line": ""}

    def _runtime_tail(ag, _m):
        """Zone 4 tail plus the latest decision line, which the compiler appends alone."""
        tail = {
            "spec_accumulator": [contract["objective"]] + list(contract.get("acceptance_checks") or [])[:4],
            "current_step": max(1, ag.iteration_count),
            "max_steps": max_iters,
        }
        if decision_holder["line"]:
            tail["decision_line"] = decision_holder["line"]
        return tail

    agent = MMUAgent(
        llm=llm,
        tools=tools,
        role_spec=role_spec,
        config=agent_config,
        contract_or_rules=zone2_brief,
        runtime_tail_fn=_runtime_tail,
        max_iterations=max_iters,
        name="%s_%s" % (role, run_id),
        agent_id=run_id,
        model_spec=model_spec,
        epochs_dir=epochs_dir,
        vector_index=vector_index,
        artifact_store=artifact_store,
        calibrator=calibrator,
        emit_event=emit_event,
        cancel_event=cancel_event,
        stream_events=stream_events,
        allow=[t.name for t in tools],
        policy_engine=policy_engine,
        hook_bus=hook_bus,
        stage_deadline_monotonic=stage_deadline_monotonic,
        stage_token_limit=stage_token_limit,
    )

    if use_phase:
        ephemeral_memory = _run_phase_beats(
            agent=agent,
            memory=ephemeral_memory,
            contract=contract,
            tools=tools,
            llm=llm,
            config=config,
            emit_event=emit_event,
            max_beats=max_iters,
            decision_holder=decision_holder,
        )
    else:
        ephemeral_memory = agent(ephemeral_memory)

    last_raw = ephemeral_memory.last_asst_msg()
    raw_final_text = str(last_raw.get("content") or "") if isinstance(last_raw, dict) else str(last_raw or "")
    scout_cut_off_on_tools = bool(
        getattr(agent, "last_had_tool_calls", False)
        or getattr(agent, "last_finish_reason", "") == "length"
        or not raw_final_text.strip()
    )
    if (
        not bool((config or {}).get("enable_closing_thought", True))
        and role == "scout"
        and scout_cut_off_on_tools
        and _try_parse_inline_verdict(raw_final_text) is None
        and callable(getattr(agent.llm, "chat", None))
    ):
        # V5c: when Scout stops at max_iterations or stage budget on a tool turn without emitting
        # its structured JSON map, execute one bounded tool-free synthesis turn on the warm
        # compiled frame so its localization discoveries are never discarded as empty evidence.
        synth_params = {"max_tokens": 2048}
        spec_d = model_spec or {}
        if spec_d.get("reasoning"):
            compat = spec_d.get("compat") or {}
            if spec_d.get("provider") == "openrouter" or "openrouter.ai" in str(spec_d.get("base_url") or ""):
                synth_params["reasoning"] = {"effort": "low"}
            elif compat.get("thinkingFormat") == "qwen-chat-template":
                synth_params["chat_template_kwargs"] = {"enable_thinking": False}
        ephemeral_memory.add_msg(
            "user",
            (
                "Stop calling tools and output ONLY your structured JSON localization map now "
                "(no markdown fences, up to 8 spans tagged target, caller, export, config, or test):\n"
                '{"status": "completed", "summary": "...", '
                '"spans": [{"path": "rel/path.py", "lines": "10-80", "tag": "target", "reason": "..."}], '
                '"evidence": ["rel/path.py:10-80"], "test_command": "...", '
                '"artifacts_written": [], "uncertainties": []}'
            ),
        )
        try:
            synth_wire = agent._build_messages(ephemeral_memory)
            synth_resp = agent.llm.chat(synth_wire, tools=None, params=synth_params)
            synth_txt = (
                str((synth_resp or {}).get("content") or "").strip()
                if isinstance(synth_resp, dict)
                else str(synth_resp or "").strip()
            )
            if synth_txt:
                ephemeral_memory.add_msg("assistant", synth_txt)
                raw_final_text = synth_txt
        except Exception:
            pass

    prose_reply = strip_trailing_verdict_json(raw_final_text)

    verdict, thought_usage = _extract_specialist_verdict(
        ephemeral_memory=ephemeral_memory,
        contract=contract,
        llm=llm,
        mutated_paths=mutated_paths,
        contracts_written=contracts_written,
        artifact_store=artifact_store,
        cwd=cwd,
        config=config,
        model_id=resolved_model_id,
        calibrator=calibrator,
    )
    if not prose_reply.strip():
        prose_reply = str(verdict.get("summary") or "").strip()

    combined_stats = dict(agent.stats)
    if isinstance(thought_usage, dict):
        p_tok = int(thought_usage.get("prompt_tokens") or thought_usage.get("input_tokens") or 0)
        c_tok = int(thought_usage.get("completion_tokens") or thought_usage.get("output_tokens") or 0)
        ca_tok = int(thought_usage.get("cached_tokens") or 0)
        ledger = (config or {}).get("trial_token_ledger")
        if isinstance(ledger, dict):
            ledger["total"] = int(ledger.get("total") or 0) + p_tok + c_tok
        combined_stats["calls"] += 1
        combined_stats["prompt_tokens"] += p_tok
        combined_stats["completion_tokens"] += c_tok
        combined_stats["cached_tokens"] += ca_tok
        if (p_tok + c_tok) > combined_stats["peak_tokens"]:
            combined_stats["peak_tokens"] = p_tok + c_tok
        combined_stats["cost_usd"] = round(
            combined_stats["cost_usd"] + price_usage(thought_usage, model_spec),
            6,
        )

    return {
        "agent": agent,
        "memory": ephemeral_memory,
        "verdict": verdict,
        "prose_reply": prose_reply,
        "mutated_paths": mutated_paths,
        "contracts_written": contracts_written,
        "file_snapshots": file_snapshots,
        "stats": combined_stats,
        "telemetry_history": list(agent.telemetry_history),
        "tool_names": [t.name for t in tools],
        "lease_denied_paths": list(getattr(agent, "lease_denied_paths", None) or []),
        "runtime_ctx": runtime_ctx,
    }


def continue_warm_specialist_loop(
    agent,
    memory,
    contract,
    repair_prompt,
    llm,
    model_spec,
    mutated_paths,
    contracts_written,
    artifact_store,
    cwd,
    config,
    max_extra_iters=6,
    calibrator=None,
    stage_deadline_monotonic=None,
    stage_token_limit=None,
):
    """Continue an existing specialist ``MMUAgent`` + ``MEMORY`` in-place to preserve KV cache.

    Appends one warm ``user`` repair directive at the tail of the existing Zone-3 history
    so Tier-1 deterministic check failures and Completion Critic findings are fixed inside
    the builder's warm prefix rather than spawning a cold-prefix debugger specialist.
    """
    before_stats = dict(agent.stats)
    agent.set_stage_deadline(stage_deadline_monotonic, token_limit=stage_token_limit)
    agent.green_closure_nudges = 0
    memory.add_msg("user", str(repair_prompt or "").strip())

    prev_max = agent.max_iterations
    agent.max_iterations = max(1, int(max_extra_iters or 6))
    try:
        memory = agent(memory)
    finally:
        agent.max_iterations = prev_max

    last_raw = memory.last_asst_msg()
    raw_final_text = str(last_raw.get("content") or "") if isinstance(last_raw, dict) else str(last_raw or "")
    prose_reply = strip_trailing_verdict_json(raw_final_text)

    resolved_model_id = (model_spec or {}).get("model") or getattr(llm, "model", None)
    verdict, thought_usage = _extract_specialist_verdict(
        ephemeral_memory=memory,
        contract=contract,
        llm=llm,
        mutated_paths=mutated_paths,
        contracts_written=contracts_written,
        artifact_store=artifact_store,
        cwd=cwd,
        config=config,
        model_id=resolved_model_id,
        calibrator=calibrator,
    )
    if not prose_reply.strip():
        prose_reply = str(verdict.get("summary") or "").strip()

    # Compute exact delta stats for this warm continuation pass so callers do not double-count.
    after_stats = dict(agent.stats)
    delta_stats = {
        "calls": max(0, int(after_stats.get("calls", 0)) - int(before_stats.get("calls", 0))),
        "prompt_tokens": max(0, int(after_stats.get("prompt_tokens", 0)) - int(before_stats.get("prompt_tokens", 0))),
        "completion_tokens": max(0, int(after_stats.get("completion_tokens", 0)) - int(before_stats.get("completion_tokens", 0))),
        "cached_tokens": max(0, int(after_stats.get("cached_tokens", 0)) - int(before_stats.get("cached_tokens", 0))),
        "peak_tokens": int(after_stats.get("peak_tokens", 0)),
        "cost_usd": round(max(0.0, float(after_stats.get("cost_usd", 0.0)) - float(before_stats.get("cost_usd", 0.0))), 6),
    }
    if isinstance(thought_usage, dict):
        p_tok = int(thought_usage.get("prompt_tokens") or thought_usage.get("input_tokens") or 0)
        c_tok = int(thought_usage.get("completion_tokens") or thought_usage.get("output_tokens") or 0)
        ca_tok = int(thought_usage.get("cached_tokens") or 0)
        ledger = (config or {}).get("trial_token_ledger")
        if isinstance(ledger, dict):
            ledger["total"] = int(ledger.get("total") or 0) + p_tok + c_tok
        delta_stats["calls"] += 1
        delta_stats["prompt_tokens"] += p_tok
        delta_stats["completion_tokens"] += c_tok
        delta_stats["cached_tokens"] += ca_tok
        if (p_tok + c_tok) > delta_stats["peak_tokens"]:
            delta_stats["peak_tokens"] = p_tok + c_tok
        delta_stats["cost_usd"] = round(delta_stats["cost_usd"] + price_usage(thought_usage, model_spec), 6)

    return {
        "agent": agent,
        "memory": memory,
        "verdict": verdict,
        "prose_reply": prose_reply,
        "mutated_paths": list(mutated_paths),
        "contracts_written": list(contracts_written),
        "stats": delta_stats,
    }
