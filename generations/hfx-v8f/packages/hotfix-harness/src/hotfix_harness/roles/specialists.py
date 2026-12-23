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
from hotfix_harness.roles.contracts import UPWARD_VERDICT_SCHEMA, validate_and_cap_verdict
from hotfix_harness.roles.mmu_agent import MMUAgent
from hotfix_harness.sovereignty.redact import redact_text
from hotfix_harness.tools import SPECIALIST_ROLES, build_specialist_tools
from hotfix_harness.tools.common import normalize_exclude_paths
from hotfix_harness.relpath import normalize_rel_path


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
                tracked = sum(1 for line in proc.stdout.splitlines() if line.strip())
                # V8A: a repo that is freshly ``git init``-ed (or a folder whose files were never
                # added) reports zero tracked files. Trusting that zero made a large workspace
                # look tiny and sent it down Lane A. Fall through to the bounded walk instead.
                if tracked > 0:
                    return tracked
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
    # Cheap ecosystem markers so scout test commands can be accepted or rejected
    # without a model call. Mixed repos keep both flags true.
    info["has_package_json"] = os.path.isfile(os.path.join(real_cwd, "package.json"))
    info["has_pyproject"] = (
        os.path.isfile(os.path.join(real_cwd, "pyproject.toml"))
        or os.path.isfile(os.path.join(real_cwd, "setup.py"))
    )
    if info["has_package_json"] and info["has_pyproject"]:
        info["primary_ecosystem"] = "mixed"
    elif info["has_package_json"]:
        info["primary_ecosystem"] = "node"
    elif info["has_pyproject"]:
        info["primary_ecosystem"] = "python"
    else:
        info["primary_ecosystem"] = "unknown"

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

    # F4: name the test directories and whether the container mirror is on disk.
    test_dirs = []
    for dirname in ("tests", "test", "testing", "spec"):
        if os.path.isdir(os.path.join(real_cwd, dirname)):
            test_dirs.append(dirname)
    try:
        root_names = sorted(os.listdir(real_cwd))
    except OSError:
        root_names = []
    for fname in root_names:
        if fname.startswith("test_") and fname.endswith(".py"):
            test_dirs.append(fname)
        elif fname.endswith("_test.py"):
            test_dirs.append(fname)
        if len(test_dirs) >= 5:
            break
    info["test_dirs"] = test_dirs[:5]
    info["container_workdir"] = os.path.isdir(os.path.join(real_cwd, "container_workdir"))

    if len(_ENV_PROBE_CACHE) > 128:
        _ENV_PROBE_CACHE.clear()
    _ENV_PROBE_CACHE[cache_key] = dict(info)
    return info


def format_environment_fact_block(env_info, eval_mode=False, brief=False):
    """Render a compact Zone 2 execution fact block from ``probe_workspace_environment``.

    When ``brief`` is true, two V8F lines are appended: where tests live (or that
    there are none), and whether ``./container_workdir/`` mirrors the container.
    ``brief=False`` keeps the V8E block unchanged.
    """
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
    if brief:
        test_dirs = list(env_info.get("test_dirs") or [])
        if not test_dirs:
            lines.append(
                "- Tests in this workspace: none. Verify with a short script that calls what you wrote and prints the result. Do not search harness metadata for tests."
            )
        else:
            lines.append(
                "- Tests live in: %s. After an edit, run only the test file or test name that covers it."
                % ", ".join(test_dirs)
            )
        if env_info.get("container_workdir"):
            lines.append("- `./container_workdir/` on this host mirrors the container's working directory.")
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
        rel_cand = normalize_rel_path(match.group(1))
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
        # V7c C1: the V7A audit found builders re-searching on 19 of 22 scouted tasks even
        # with these slices present. The header says plainly that the reading is done.
        sections.append(
            "## Hydrated Evidence Slices (already read for you)\n"
            "These spans are the localization result. Do not grep or find for them again: edit "
            "inside them directly, or read_slice just beyond an edge if you need more context.\n"
            + hydrated
        )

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
        env_facts = format_environment_fact_block(
            probe_workspace_environment(cwd),
            eval_mode=is_eval,
            brief=bool((config or {}).get("enable_v8f_verification_brief", True)),
        )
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

    raw_verdict = _try_parse_inline_verdict(final_resp)
    thought_usage = None

    skip_cold_thought = bool((config or {}).get("deterministic_fast_path_verdict", True)) and role != "verifier"
    if raw_verdict is None and not skip_cold_thought and llm is not None and callable(getattr(llm, "call", None)):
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
    hard_lease_required=False,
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
    file_originals = {}
    resolved_model_id = (model_spec or {}).get("model")

    runtime_ctx = {
        "cwd": cwd,
        "run_id": run_id,
        "role": role,
        "hop": hop,
        "config": config,
        "allowed_paths": contract.get("allowed_paths"),
        "hard_lease_required": bool(hard_lease_required),
        # V7c A4: folders the person excluded this session. The gateway already folded the
        # session set into the contract; normalizing again keeps direct callers safe.
        "exclude_paths": normalize_exclude_paths(cwd, contract.get("exclude_paths")),
        "artifact_store": artifact_store,
        "vector_index": vector_index,
        "base_tree_hash": base_tree_hash,
        "mutated_paths": mutated_paths,
        "contracts_written": contracts_written,
        "file_originals": file_originals,
        "model_id": resolved_model_id,
        "calibrator": calibrator,
        "cancel": cancel_event,
        # ``@forge/<version>/`` and ``~/.hotfix`` resolution must use the session's home,
        # not the process default, or a leased edit would land in the wrong versions tree.
        "home_dir": home_dir,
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
    active_profile = str((config or {}).get("profile") or "eval").strip().lower()
    disposition = team_prompt or custom_body or load_role_disposition(
        role,
        cwd=cwd,
        home_dir=home_dir,
        zone1_frozen=True,
        profile=active_profile,
    )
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

    hop_caps = list(config.get("hop_max_iterations") or [44, 44, 16, 8])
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

    agent = MMUAgent(
        llm=llm,
        tools=tools,
        role_spec=role_spec,
        config=config,
        contract_or_rules=zone2_brief,
        runtime_tail_fn=lambda ag, _m: {
            "spec_accumulator": [contract["objective"]] + list(contract.get("acceptance_checks") or [])[:4],
            "current_step": max(1, ag.iteration_count),
            "max_steps": max_iters,
        },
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
    # The shell tools close over this dict. They read the live agent for the stage time
    # left and for whether a green check already landed, so a command answers to the budget.
    runtime_ctx["stage_agent"] = agent
    # F6: the advice box is a nested dict, so the agent can also read it here if a
    # later config copy dropped the key. The agent keeps a reference to this ctx.
    if isinstance(config, dict) and isinstance(config.get("v8f_background_advice"), dict):
        runtime_ctx["v8f_background_advice"] = config.get("v8f_background_advice")
    agent.runtime_ctx = runtime_ctx

    ephemeral_memory = agent(ephemeral_memory)

    last_raw = ephemeral_memory.last_asst_msg()
    raw_final_text = str(last_raw.get("content") or "") if isinstance(last_raw, dict) else str(last_raw or "")
    scout_cut_off_on_tools = bool(
        getattr(agent, "last_had_tool_calls", False)
        or getattr(agent, "last_finish_reason", "") == "length"
        or not raw_final_text.strip()
    )
    if (
        role == "scout"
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
        "file_originals": file_originals,
        "stats": combined_stats,
        "telemetry_history": list(agent.telemetry_history),
        "tool_names": [t.name for t in tools],
        "lease_denied_paths": list(getattr(agent, "lease_denied_paths", None) or []),
        "tool_ledger": list(getattr(agent, "tool_ledger", None) or []),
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
        "tool_ledger": list(getattr(agent, "tool_ledger", None) or []),
        "stats": delta_stats,
    }
