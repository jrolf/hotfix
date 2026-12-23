"""``Hop 0`` Thin Strategist: Single-Specialist Fast-Path, Tiered Verification Gate, and Root Completion Gate."""

import ast
import json
import os
import re
import shlex
import subprocess
import sys
import tempfile
import threading
import time

from thoughtflow import DECIDE, MEMORY, TOOL

from hotfix_harness.config import (
    DEFAULT_CONFIG,
    eval_enforced,
    is_project_meta_path,
    is_unscoped_home_cwd,
    is_writable_workspace,
    project_hotfix_dir,
    project_legacy_tfc_dir,
    project_tfc_dir,
    trial_tokens_used,
)
from hotfix_harness.roles.handoffs import (
    acceptance_author_enabled,
    format_handoff_for_prompt,
    infer_verification_level,
    persist_handoff,
    rewrite_scratchpad,
    verify_recipe_from_test_command,
)
from hotfix_harness.speech import scrub
from hotfix_harness.conversation.modes import (
    get_mode_spec,
    render_mode_notice,
)
from hotfix_harness.conversation.turns import (
    DEFAULT_MODE,
    MUTATING_TOOLS,
    PLAN_APPROVAL_KIND,
    PLAN_BUILD_CHOICE,
    PLAN_REVISE_CHOICE,
    add_control_record,
    build_conversation_brief,
    is_control_message,
    is_read_only_mode,
    mode_denied_tools,
    normalize_mode,
    render_plan_markdown,
    resolve_profile,
    with_conversation_brief,
)
from hotfix_harness.llm_factory import ceiling_policy_from_config
from hotfix_harness.ext.capabilities import CapabilityManager, read_capabilities_ledger
from hotfix_harness.ext.hooks import HookBus
from hotfix_harness.ext.policy import PolicyEngine
from hotfix_harness.graph.artifacts import ArtifactStore
from hotfix_harness.relpath import normalize_rel_path
from hotfix_harness.graph.undo import diff_unified_since_tree, restore_tree, capture_tree, tree_changes
from hotfix_harness.graph.work_graph import WorkGraph
from hotfix_harness.graph.worktree import WorktreeManager
from hotfix_harness.index.symbols import extract_code_outline, format_symbol_outline
from hotfix_harness.index.vectors import VectorIndex
from hotfix_harness.mmu.tokens import TokenCalibrator, default_calibrator
from hotfix_harness.prompt import (
    format_progressive_skill_catalog,
    load_always_rules,
    load_interactive_strategist_disposition,
    load_project_instructions,
    load_project_role_addendum,
    load_role_disposition,
    make_rule_injector,
    resolve_slash_invocation,
)
from hotfix_harness.prompt.identity_router import pending_identity_records
from hotfix_harness.roles.contracts import (
    build_contract_item_schema,
    strip_internal_verdict_markers,
    validate_task_contract,
)
from hotfix_harness.roles.eval_guidance import with_contract_checkpoint, with_verifier_probes
from hotfix_harness.index.symbols import SKIP_DIRS, SOURCE_EXTENSIONS
from hotfix_harness.roles.gateway import WAVES_SCHEMA, AdmissionGateway, merge_wave_plans
from hotfix_harness.roles.mmu_agent import MMUAgent, _MMUChatProxy
from hotfix_harness.roles.registry import AgentRegistry, _parse_budget_share
from hotfix_harness.roles.specialists import (
    _try_parse_inline_verdict,
    format_environment_fact_block,
    probe_workspace_environment,
    verifier_outcome,
)
from hotfix_harness.roles.callsite_sweep import format_breakage_candidates, run_callsite_sweep
from hotfix_harness.roles.lane_b import apply_advisory_lease, task_named_paths
from hotfix_harness.roles.lane_a_close import BOUNCE_NEXT_ACTION, BOUNCE_REASON, needs_behavioral_bounce
from hotfix_harness.roles.stage_clock import (
    plan_stages,
    remaining_after,
    remaining_tokens_after,
    stage_deadline,
    stage_seconds,
    stage_token_cap,
)
from hotfix_harness.sovereignty.redact import redact_object, redact_text
from hotfix_harness.sovereignty.secrets import scrubbed_subprocess_env
from hotfix_harness.tools import build_monolithic_workspace_tools
from hotfix_harness.tools.common import ToolError, check_path_lease, normalize_rel_or_workspace_path


_MUTATING_INTENT_RE = re.compile(
    r"\b(create|write|edit|fix|fixes|fixing|change|update|rename|refactor|implement|"
    r"delete|remove|modify|replace|patch|generate|build|scaffold|migrate|set|make|"
    r"convert|insert|append|bump|strip|clean|rewrite|format|adjust)\b",
    re.IGNORECASE,
)

_PLANNED_DAG_PHRASES = (
    "refactor",
    "across the",
    "across all",
    "everywhere",
    "every import",
    "architect",
    "subsystem",
    "migrat",
    "multi-file",
    "multiple files",
    "three files",
    "four files",
    "five files",
    "six files",
    "all 6 ",
    "all six ",
)

_EXECUTABLE_CHECK_PREFIXES = (
    "python ",
    "python3 ",
    "pytest",
    "node ",
    "npm test",
    "sh ",
)


_PLANNED_DAG_PHRASES_STRICT = (
    "four files",
    "five files",
    "six files",
    "all 6 ",
    "all six ",
    "across all modules",
    "multi-module refactor",
)

_READONLY_ONLY_RE = re.compile(
    r"^\s*(summarize|explain|describe|list|show|what\s+does|how\s+does|where\s+is|find\s+all)\b",
    re.IGNORECASE,
)


def select_workspace_lane(env_info, is_mutating, config=None):
    """Choose execution lane (``A``, ``B``, ``T``, or ``readonly``) strictly from workspace shape."""
    if not is_mutating:
        return "readonly", "readonly_request"
    info = env_info or {}
    cfg = config or DEFAULT_CONFIG
    if bool(info.get("has_tb_exec")):
        return "T", "container_tb_exec_present"
    min_files = int(cfg.get("scout_preloc_min_files", 25))
    tracked = int(info.get("tracked_file_count") or 0)
    if tracked > min_files and bool(cfg.get("enable_scout_prelocalization", True)):
        return "B", "large_workspace_scout_then_builder"
    return "A", "small_workspace_direct_builder"


def normalize_escalation_posture(config):
    """Return ``auto``, ``fast``, or ``deep`` from config, defaulting to ``auto``.

    Unknown values fall back to ``auto`` so a mistyped setting cannot invent a fourth
    execution path. The posture is read per turn from the live session config.
    """
    raw = str((config or {}).get("escalation_posture") or "auto").strip().lower()
    if raw in ("auto", "fast", "deep"):
        return raw
    return "auto"


def v8d_spine_enabled(config):
    """Return True when the V8D universal warm spine is the active close path."""
    return bool((config or {}).get("enable_v8d_adaptive_spine", True))


def record_v8d_latch(gateway, latch, **fields):
    """Append ``latch`` to the turn's fired-latch list and emit ``hotfix_v8d_latch``."""
    cfg = getattr(gateway, "config", None)
    if isinstance(cfg, dict):
        fired = list(cfg.get("_v8d_latches_fired") or [])
        if latch not in fired:
            fired.append(latch)
        cfg["_v8d_latches_fired"] = fired
    payload = {"type": "hotfix_v8d_latch", "latch": latch}
    payload.update(fields)
    gateway._emit(payload)


# V7c A4: phrases a person uses to keep the agent away from a folder. Only unambiguous
# stay-away wording counts: "exclude", "ignore", "skip", and "avoid" are left out on purpose,
# because task text uses them about outputs ("exclude tests from the coverage report"), and
# excluding a folder a builder needs would break the task. The captured token must also be
# an existing directory under the workspace.
_EXCLUSION_PHRASE_RE = re.compile(
    r"\b(?:stay\s+out\s+of|keep\s+out\s+of|"
    r"do\s*n[o']?t\s+(?:even\s+)?(?:look|search|go|read|touch)\s+(?:in|into|inside|at|through)|"
    r"never\s+(?:look|search|go|read)\s+(?:in|into|inside|at))"
    r"\s+(?:the\s+)?[`'\"]?([~\w./-]+?)[`'\"]?(?:\s+(?:folder|directory|dir))?(?=[\s,;:!?)`'\"]|\.(?:\s|$)|$)",
    re.IGNORECASE,
)


def exclusions_from_text(text, cwd):
    """Return the folders a person's message rules out, as paths relative to ``cwd``.

    Matches phrases such as "stay out of private/", "don't look in `secrets`", or "exclude
    the vendor folder". A match counts only when the named path is an existing directory
    under ``cwd``; anything else is ignored, which keeps ordinary sentences ("skip the slow
    tests") from excluding anything. The Strategist records the result at turn start, so
    the exclusion is enforced before any specialist runs, whether or not a contract
    repeats it in ``exclude_paths``.

    >>> exclusions_from_text("Find the key but stay out of private/.", "/work")  # doctest: +SKIP
    ['private']
    """
    if not text or not cwd:
        return []
    found = []
    for match in _EXCLUSION_PHRASE_RE.finditer(str(text)):
        raw_token = match.group(1).rstrip("/.") or match.group(1)
        token = normalize_rel_path(raw_token, cwd=cwd)
        if not token or token in (".", "..") or token.startswith("../"):
            continue
        candidate = os.path.expanduser(token)
        if not os.path.isabs(candidate):
            candidate = os.path.join(cwd, candidate)
        if os.path.isdir(candidate) and token not in found:
            found.append(token)
    return found


def count_source_modules(cwd, cap=50):
    """Count non-test source files under ``cwd`` (including ``container_workdir/``), up to ``cap``.

    V7c B5 sizes the container lane by structure rather than raw file count: a container
    workspace with 12 tracked files but 6 interlocking source modules needs localization
    as much as a 30-file repo does, which the file-count threshold alone missed
    (``container_small_workspace`` skipped the scout in 44 V7A trials, 1 passed). Test
    files and dependency caches do not count; the walk stops at ``cap``.

    >>> count_source_modules("/path/with/three/py/modules")  # doctest: +SKIP
    3
    """
    if not cwd or not os.path.isdir(cwd):
        return 0
    count = 0
    for cur_root, dirs, files in os.walk(cwd):
        kept = []
        for name in dirs:
            if name in SKIP_DIRS or name.startswith("."):
                continue
            if name in ("tests", "test", "testing"):
                continue
            kept.append(name)
        dirs[:] = kept
        for fname in files:
            if os.path.splitext(fname)[1] not in SOURCE_EXTENSIONS:
                continue
            if fname.startswith("test_") or fname.endswith("_test.py") or fname == "conftest.py":
                continue
            count += 1
            if count >= cap:
                return count
    return count


def classify_turn_routing(prompt, dm=None, llm=None, config=None, env_info=None, cwd=None):
    """Classify turn routing from workspace shape when ``env_info``/``cwd`` is given, or conversational fallback."""
    text = str(prompt or "").strip()
    cfg = config or DEFAULT_CONFIG
    single_prefix = bool(cfg.get("single_prefix_default", True))
    if dm is not None:
        mem = MEMORY()
        mem.add_msg("user", text)
        gate = DECIDE(
            name="turn_route",
            dm=dm,
            llm=llm,
            prompt="Classify how the coding Strategist should route the user's latest message.",
            choices={
                "direct_answer": "Pure conceptual or conversational question needing zero repo reads or edits.",
                "single_specialist": "Focused repo lookup/scan or localized 1-3 file fix/edit.",
                "planned_dag": "Large >=4-file refactor, cross-module rename, or multi-file package creation.",
            },
        )
        try:
            mem = gate(mem)
            picked = mem.get_var("turn_route_result")
            if picked in ("direct_answer", "single_specialist", "planned_dag"):
                return picked
        except Exception:
            pass

    lower = text.lower()
    if len(text) < 90 and "?" in text and not any(
        kw in lower for kw in ("file", ".py", ".js", ".ts", "fix", "edit", "bug", "test", "repo", "code", "implement")
    ):
        return "direct_answer"

    resolved_env = env_info
    if resolved_env is None and cwd:
        resolved_env = probe_workspace_environment(cwd)
    if isinstance(resolved_env, dict):
        # V5c shape-based routing: workspace shape (Lanes A / B / T, escalating to C from Scout's
        # structured map) decides execution rather than keyword phrase matching on task prose.
        return "single_specialist"

    phrases = _PLANNED_DAG_PHRASES_STRICT if single_prefix else _PLANNED_DAG_PHRASES
    if any(phrase in lower for phrase in phrases):
        return "planned_dag"
    return "single_specialist"


def _infer_fast_path_role(prompt, routing=None, config=None):
    """Return the configured read-only role or mutating role based on prompt intent."""
    r = routing or {}
    readonly_role = r.get("readonly_role") or "scout"
    mutating_role = r.get("mutating_role") or "builder"
    text = str(prompt or "").strip()
    if _MUTATING_INTENT_RE.search(text):
        return mutating_role
    if bool((config or DEFAULT_CONFIG).get("single_prefix_default", True)):
        # Default coding/debugging prompts to the single-prefix builder unless clearly read-only.
        if not _READONLY_ONLY_RE.search(text):
            return mutating_role
    return readonly_role


def _is_transient_bytecode_path(rel_path):
    """Return True for transient Python bytecode or test-runner cache paths."""
    parts = rel_path.replace("\\", "/").split("/")
    if "__pycache__" in parts or ".pytest_cache" in parts:
        return True
    return rel_path.endswith((".pyc", ".pyo"))


def _collect_mutated_paths(cwd, explicit_paths, base_tree):
    """Merge tool-reported ``explicit_paths`` with git ``tree_changes`` since ``base_tree``."""
    merged = []
    for item in explicit_paths or []:
        rel = item.get("path") if isinstance(item, dict) else str(item or "")
        clean = normalize_rel_or_workspace_path(rel, cwd=cwd)
        if clean and not is_project_meta_path(clean) and not _is_transient_bytecode_path(clean) and clean not in merged:
            merged.append(clean)
    if base_tree:
        for delta in tree_changes(cwd, base_tree):
            rel = delta.get("path") if isinstance(delta, dict) else str(delta or "")
            clean = normalize_rel_or_workspace_path(rel, cwd=cwd)
            if clean and not is_project_meta_path(clean) and not _is_transient_bytecode_path(clean) and clean not in merged:
                merged.append(clean)
    return merged


def _run_readonly_check_cmd(cwd, argv_or_cmd, use_shell=False, timeout_s=30):
    """Execute a verification command inside a non-mutating record guard."""
    saved = capture_tree(cwd)
    env = scrubbed_subprocess_env()
    env["PYTHONDONTWRITEBYTECODE"] = "1"
    env["PYTHONPATH"] = cwd + (os.pathsep + env["PYTHONPATH"] if env.get("PYTHONPATH") else "")
    try:
        proc = subprocess.run(
            argv_or_cmd,
            cwd=cwd,
            env=env,
            shell=bool(use_shell),
            capture_output=True,
            text=True,
            timeout=timeout_s,
        )
        rc = proc.returncode
        combined = redact_text((proc.stdout or "") + (proc.stderr or "")).strip()
    except subprocess.TimeoutExpired:
        rc = 124
        combined = "Check timed out after %ds." % timeout_s
    except OSError as exc:
        rc = 127
        combined = "Failed to execute check: %s" % exc
    finally:
        if saved is not None and tree_changes(cwd, saved):
            restore_tree(cwd, saved)
    return rc, combined


_SCRATCH_BASENAME_RE = re.compile(
    r"^(?:\.tmp.*|tmp_.*|scratch.*|repro_.*|_debug.*|.*_probe\.(?:py|txt|sh|js)|verify_tmp.*)$",
    re.IGNORECASE,
)
_PLY_SCRATCH_TABLES = frozenset({"parser.out", "parsetab.py", "lextab.py"})


def _is_unreferenced_ply_artifact(cwd, rel_path):
    """Return True when an untracked PLY table/debug file (``parser.out``, ``parsetab.py``, ``lextab.py``) is stray."""
    base = os.path.basename(rel_path).lower()
    if base not in _PLY_SCRATCH_TABLES:
        return False
    if base == "parser.out":
        return True
    stem = base[:-3]
    parent_dir = os.path.dirname(os.path.join(cwd, rel_path))
    if not os.path.isdir(parent_dir):
        return True
    checked = 0
    try:
        entries = sorted(os.listdir(parent_dir))
    except OSError:
        return True
    for name in entries:
        if not name.endswith(".py") or name.lower() == base:
            continue
        checked += 1
        if checked > 40:
            break
        sib_path = os.path.join(parent_dir, name)
        try:
            with open(sib_path, "r", encoding="utf-8", errors="replace") as handle:
                if stem in handle.read(65536):
                    return False
        except OSError:
            continue
    return True


def find_untracked_scratch_files(cwd, user_prompt="", base_tree=None):
    """Return untracked temporary probe/scratch relative paths created during the run."""
    if not cwd or not os.path.isdir(cwd):
        return []
    prompt_lower = str(user_prompt or "").lower()
    candidates = []
    if base_tree:
        for delta in tree_changes(cwd, base_tree):
            rel = delta.get("path") if isinstance(delta, dict) else str(delta or "")
            status = delta.get("status") if isinstance(delta, dict) else "added"
            if status in ("added", "untracked", "A", "?"):
                candidates.append(rel)
    else:
        proc = subprocess.run(
            ["git", "ls-files", "--others", "--exclude-standard"],
            cwd=cwd,
            capture_output=True,
            text=True,
        )
        if proc.returncode == 0:
            candidates.extend(proc.stdout.splitlines())

    scratch = []
    for raw in candidates:
        clean = normalize_rel_or_workspace_path(raw, cwd=cwd)
        if not clean or is_project_meta_path(clean) or _is_transient_bytecode_path(clean):
            continue
        base = os.path.basename(clean)
        if base.lower() in prompt_lower or clean.lower() in prompt_lower:
            continue
        is_scratch = bool(_SCRATCH_BASENAME_RE.match(base)) or _is_unreferenced_ply_artifact(cwd, clean)
        if is_scratch and os.path.isfile(os.path.join(cwd, clean)) and clean not in scratch:
            scratch.append(clean)
    return scratch


def clean_untracked_scratch_files(cwd, user_prompt="", base_tree=None):
    """Remove untracked temporary probe files left behind when verification budget expires."""
    removed = []
    for rel in find_untracked_scratch_files(cwd, user_prompt=user_prompt, base_tree=base_tree):
        abs_p = os.path.join(cwd, rel)
        try:
            if os.path.isfile(abs_p):
                os.remove(abs_p)
                removed.append(rel)
        except OSError:
            continue
    return removed


_ACCEPTANCE_PROSE_TAIL_RE = re.compile(
    r"(?:,\s*|\s+)(?:and\s+)?"
    r"(?:exits(?:\s+with)?(?:\s+code)?\s+\d+|exit(?:\s+code)?\s+\d+|returns\b|prints\b|outputs\b|passes\b|succeeds\b)"
    r".*$",
    re.IGNORECASE,
)


def _strip_acceptance_check_prose(raw_chk):
    """Strip trailing prose outcome clauses from an executable acceptance check.

    Models often append expected outcomes onto a runnable command, such as
    ``"python -m unittest discover -s tests -v exits 0 with all 4 tests passing"``.
    Scanning outside single and double quotes avoids corrupting inline ``-c`` code
    while trimming the prose suffix before the command runs.
    """
    text = str(raw_chk or "").strip()
    if not text:
        return ""
    in_single = False
    in_double = False
    escaped = False
    for idx, ch in enumerate(text):
        if escaped:
            escaped = False
            continue
        if ch == "\\" and not in_single:
            escaped = True
            continue
        if ch == "'" and not in_double:
            in_single = not in_single
            continue
        if ch == '"' and not in_single:
            in_double = not in_double
            continue
        if not in_single and not in_double and ch in (" ", "\t", ","):
            if _ACCEPTANCE_PROSE_TAIL_RE.match(text[idx:]):
                return text[:idx].strip()
    return text


def run_tier1_deterministic_checks(
    cwd,
    contract,
    mutated_paths,
    user_prompt="",
    max_files=32,
    timeout_s=30,
    base_tree=None,
):
    """Run fast environment-aware deterministic Tier-1 checks over all mutated files.

    Always validates path leases, untracked scratch-file hygiene, Python syntax/bytecode
    compilation, and JSON syntax across all ``mutated_paths``. Auto-runs repository unit tests
    only when the host environment can execute them directly (skipping host ``unittest`` when
    ``./tb_exec`` container isolation is active or when unbuilt C/Cython extensions are absent).
    """
    paths = [normalize_rel_or_workspace_path(p, cwd=cwd) for p in (mutated_paths or []) if str(p).strip()]
    scratch_leftovers = find_untracked_scratch_files(cwd, user_prompt=user_prompt, base_tree=base_tree)
    if not paths and not scratch_leftovers:
        return {"eligible": True, "passed": True, "defects": [], "evidence": ["Zero files mutated."]}

    defects = []
    evidence = []
    for scratch_rel in scratch_leftovers:
        defects.append(
            "Untracked temporary scratch file left in workspace: %s (delete temporary probe files before finishing)."
            % scratch_rel
        )

    allowed = (contract or {}).get("allowed_paths")
    prompt_lower = ("%s %s" % (user_prompt or "", (contract or {}).get("objective") or "")).lower()

    for rel in paths:
        if rel in scratch_leftovers:
            continue
        try:
            check_path_lease(rel, allowed, cwd=cwd)
        except ToolError as exc:
            defects.append(str(exc))
            continue

        abs_p = os.path.join(cwd, rel)
        if not os.path.exists(abs_p):
            evidence.append("%s: deleted cleanly" % rel)
            continue
        if os.path.isdir(abs_p):
            continue

        base_lower = os.path.basename(rel).lower()
        if (
            len(paths) >= 2
            and not rel.startswith("tests/")
            and base_lower.endswith((".txt", ".md", ".sh", ".env"))
            and base_lower not in prompt_lower
        ):
            defects.append("Unrequested side-effect file created: %s" % rel)
            continue

        if rel.endswith(".py"):
            try:
                with open(abs_p, "r", encoding="utf-8", errors="replace") as handle:
                    src = handle.read()
                tree = ast.parse(src, filename=rel)
                compile(tree, rel, "exec")
                evidence.append("%s: ast.parse + bytecode compile ok" % rel)
            except (SyntaxError, ValueError, OSError) as exc:
                defects.append("Python syntax error in %s: %s" % (rel, exc))
        elif rel.endswith(".json"):
            try:
                with open(abs_p, "r", encoding="utf-8", errors="replace") as handle:
                    json.load(handle)
                evidence.append("%s: valid JSON" % rel)
            except (ValueError, OSError) as exc:
                defects.append("Invalid JSON in %s: %s" % (rel, exc))

    if defects:
        return {
            "eligible": True,
            "passed": False,
            "defects": defects,
            "evidence": evidence,
            "passing_checks": 0,
            "total_checks": 0,
        }

    env_info = probe_workspace_environment(cwd)
    ran_unittest = False
    exec_checks_run = 0
    exec_checks_passed = 0
    for raw_chk in (contract or {}).get("acceptance_checks") or []:
        chk = _strip_acceptance_check_prose(raw_chk)
        lower_chk = chk.lower()
        if not (any(lower_chk.startswith(pfx) for pfx in _EXECUTABLE_CHECK_PREFIXES) or lower_chk.startswith("./tb_exec")):
            continue
        if env_info.get("has_unbuilt_native_ext") and not lower_chk.startswith("./tb_exec"):
            continue
        if "unittest" in lower_chk or "pytest" in lower_chk:
            ran_unittest = True
        exec_checks_run += 1
        try:
            argv = shlex.split(chk)
            if argv and argv[0] in ("python", "python3"):
                argv[0] = sys.executable
            rc, out = _run_readonly_check_cmd(cwd, argv, use_shell=False, timeout_s=timeout_s)
        except ValueError:
            rc, out = _run_readonly_check_cmd(cwd, chk, use_shell=True, timeout_s=timeout_s)
        if rc != 0:
            defects.append("Acceptance check %r failed (exit %d): %s" % (chk, rc, out[-320:]))
            continue
        exec_checks_passed += 1
        evidence.append("%s -> exit 0" % chk[:80])
    if defects:
        return {
            "eligible": True,
            "passed": False,
            "defects": defects,
            "evidence": evidence,
            "passing_checks": exec_checks_passed,
            "total_checks": exec_checks_run,
        }

    # Auto-run compact repository unittest suite only when host Python can execute it cleanly
    # and the repository is small enough not to time out on multi-thousand-test suites.
    if not ran_unittest and not env_info.get("has_tb_exec") and not env_info.get("has_unbuilt_native_ext"):
        tests_dir = os.path.join(cwd, "tests")
        root_test_files = [
            fn for fn in (os.listdir(cwd) if os.path.isdir(cwd) else [])
            if fn.startswith("test_") and fn.endswith(".py")
        ]
        if os.path.isdir(tests_dir):
            py_test_count = 0
            for _r, _d, fnames in os.walk(tests_dir):
                py_test_count += sum(1 for fn in fnames if fn.endswith(".py"))
                if py_test_count > 25:
                    break
            if py_test_count <= 25:
                disc_argv = [sys.executable, "-m", "unittest", "discover", "-s", "tests"]
                if os.path.isfile(os.path.join(tests_dir, "__init__.py")):
                    disc_argv.extend(["-t", "."])
                exec_checks_run += 1
                rc, out = _run_readonly_check_cmd(cwd, disc_argv, use_shell=False, timeout_s=timeout_s)
                if rc != 0:
                    defects.append("Project unittest suite failed (exit %d): %s" % (rc, out[-360:]))
                    return {
                        "eligible": True,
                        "passed": False,
                        "defects": defects,
                        "evidence": evidence,
                        "passing_checks": exec_checks_passed,
                        "total_checks": exec_checks_run,
                    }
                exec_checks_passed += 1
                evidence.append("unittest discover -s tests -> exit 0")
        elif root_test_files and len(root_test_files) <= 15:
            exec_checks_run += 1
            rc, out = _run_readonly_check_cmd(
                cwd,
                [sys.executable, "-m", "unittest", "discover", "-s", ".", "-p", "test_*.py"],
                use_shell=False,
                timeout_s=timeout_s,
            )
            if rc != 0:
                defects.append("Root unittest suite failed (exit %d): %s" % (rc, out[-360:]))
                return {
                    "eligible": True,
                    "passed": False,
                    "defects": defects,
                    "evidence": evidence,
                    "passing_checks": exec_checks_passed,
                    "total_checks": exec_checks_run,
                }
            exec_checks_passed += 1
            evidence.append("unittest discover root -> exit 0")

    if len(paths) > int(max_files):
        return {
            "eligible": False,
            "passed": True,
            "defects": [],
            "evidence": evidence,
            "passing_checks": exec_checks_passed,
            "total_checks": exec_checks_run,
        }
    return {
        "eligible": True,
        "passed": True,
        "defects": [],
        "evidence": evidence,
        "passing_checks": exec_checks_passed,
        "total_checks": exec_checks_run,
    }


def _make_clean_room_verifier_contract(build_contract, mutated_paths=None, verifier_role="verifier"):
    """Build a zero-CoT Tier 2 verifier contract from ``build_contract`` + ``mutated_paths``."""
    ev_ptrs = list(build_contract.get("evidence_pointers") or [])
    for mp in (mutated_paths or [])[:4]:
        if mp not in ev_ptrs:
            ev_ptrs.append(mp)
    return {
        "task_id": build_contract["task_id"],
        "role": verifier_role or "verifier",
        "objective": (
            "Independently audit workspace diff and run acceptance checks for Task %s: %s"
            % (build_contract["task_id"], build_contract["objective"])
        ),
        "non_goals": build_contract["non_goals"],
        "locked_contracts": build_contract["locked_contracts"],
        "evidence_pointers": ev_ptrs,
        "allowed_paths": [],
        "acceptance_checks": build_contract["acceptance_checks"] or ["Run relevant tests and inspect git_diff."],
    }


def plan_turn_stages(config, agent_registry=None, verifier_role="verifier", start_monotonic=None):
    """Plan the V5 dual-axis build/verify stages (wall seconds + trial tokens).

    Reserves ``budget_share`` from agent frontmatter when present, else
    ``config["verifier_budget_share"]`` (default ``0.12`` = 12% of both wall ceiling and
    effective ``0.96`` trial token ceiling) exclusively for pre-stop verification and warm repair.
    """
    cfg = config or {}
    share = None
    if agent_registry is not None and hasattr(agent_registry, "budget_share"):
        share = agent_registry.budget_share(verifier_role)
    if share is None:
        raw_share = cfg.get("verifier_budget_share", 0.12)
        if eval_enforced(cfg) and float(raw_share or 0.12) == 0.12:
            raw_share = cfg.get("eval_verifier_budget_share", 0.14)
        share = _parse_budget_share(raw_share)
    if share is None:
        share = 0.12
    return plan_stages(
        cfg.get("trial_wall_budget_seconds"),
        [
            {"name": "build", "role": "builder"},
            {"name": "verify", "role": verifier_role, "share": share},
        ],
        start_monotonic=start_monotonic,
        token_budget=cfg.get("trial_token_budget"),
        token_finish_ratio=cfg.get("token_finish_ratio", 0.96),
    )


def with_verbatim_task(raw_contract, user_task):
    """Return a copy of a builder/debugger contract whose objective leads with the user's task.

    V4a Slice A: strategist paraphrases dropped exact names, messages, and formats the task
    demanded. Specialists now always see the task text verbatim, with the strategist's own
    objective kept as a separate plan block::

        ## Task (verbatim)
        <the user's exact request>

        ## Strategist Plan
        <the strategist's objective for this contract>

    Non-mutating roles, empty tasks, and objectives that already contain the task text are
    returned unchanged.
    """
    if not isinstance(raw_contract, dict):
        return raw_contract
    task_text = str(user_task or "").strip()
    role = str(raw_contract.get("role") or "").strip().lower()
    objective = str(raw_contract.get("objective") or "").strip()
    if not task_text or role not in ("builder", "debugger") or task_text in objective:
        return raw_contract
    updated = dict(raw_contract)
    updated["objective"] = "## Task (verbatim)\n%s\n\n## Strategist Plan\n%s" % (task_text, objective or "(none)")
    return updated


def _record_tier1_gate(gateway, task_id, t1, label):
    """Record a Tier-1 result on the WorkGraph and emit ``tfc_verifier_gate`` (tier1)."""
    if gateway.work_graph is None:
        return
    if t1["passed"]:
        summary = "Tier 1 deterministic verification passed%s: %s" % (label, ", ".join(t1["evidence"]))
        gate_ev = gateway.work_graph.record_tier1_verification(task_id, passed=True, summary=summary, evidence=t1["evidence"])
    else:
        summary = "Tier 1 deterministic check failed%s: %s" % (label, "; ".join(t1["defects"]))
        gate_ev = gateway.work_graph.record_tier1_verification(
            task_id,
            passed=False,
            summary=summary,
            defects=t1["defects"],
            evidence=t1["evidence"],
        )
    gateway._emit({"type": "hotfix_verifier_gate", "tier": "tier1", **gate_ev})


COMPLETION_CRITIC_SYSTEM_PROMPT = (
    "You are Specialist **verifier** (Hop 1 Fresh-Context Completion Critic) for Hotfix V5c. "
    "Audit the candidate git diff strictly against the verbatim user task and deterministic check "
    "output. Do NOT request features, normalization, or input validation that the task text did "
    "not ask for. Check specifically for:\n"
    "1. Missing cross-file callers, __init__.py re-exports, or paired method/config updates.\n"
    "2. Literal specification deviations (wrong units, wrong dict key vs value, wrong exception "
    "type/message, off-by-one boundaries, direct Popen/subprocess invocation vs sys.executable "
    "assumptions, or unrequested string filtering).\n"
    "3. Leftover temporary probe or scratch files inside the repository workspace (never flag "
    "files under `/tmp` or `$TMPDIR`).\n"
    "4. If the `run_checks` tool is provided AND no clear defect is already obvious from the diff, "
    "execute AT MOST ONE bounded adversarial check in the current working directory (you are ALREADY "
    "inside the workspace root - never guess `/home/...` or `/workspace` paths; temporary probe files "
    "may be written under `/tmp` or `$TMPDIR` without polluting the workspace) testing boundary/empty "
    "inputs, trailing URL/string punctuation, realistic `unittest.mock` response objects (`.text` vs "
    "`.content`, `raise_for_status`), exact return types/shapes, or numerical conservation/orthogonality "
    "identities across all substeps. If the probe reveals a concrete crash or wrong output on a realistic "
    "test input, report it in `spec_deviations`, then emit your final JSON verdict on the next turn.\n"
    "5. Flag unrelated rewrites. If the diff changes a symbol, helper, or mapping the task and the "
    "failing check do not require, list that rewrite in `spec_deviations` as a behavioral over-edit. "
    "A one-line guard that fixes the reported failure should not be accompanied by a second rewrite.\n\n"
    "Respond ONLY with a single valid JSON object matching:\n"
    '{"passed": true or false, "status": "passed" | "partial" | "failed", '
    '"missing_callers": [], "spec_deviations": [], "scratch_files": [], '
    '"reason": "concise factual verdict citing exact file:line or probe stdout", '
    '"next_action": "if not passed: exact surgical fix instructions for the warm builder; else empty"}'
)


_PROBE_EXIT_CODE_RE = re.compile(r"\[exit_code=(-?\d+)\]")


def _critic_synthesis_params(model_spec, max_tokens=8192):
    """Build low-reasoning JSON synthesis call params so the final critic turn never exhausts output tokens."""
    params = {"max_tokens": int(max_tokens)}
    spec = model_spec or {}
    if spec.get("reasoning"):
        compat = spec.get("compat") or {}
        if spec.get("provider") == "openrouter" or "openrouter.ai" in str(spec.get("base_url") or ""):
            params["reasoning"] = {"effort": "low"}
        elif compat.get("thinkingFormat") == "qwen-chat-template":
            params["chat_template_kwargs"] = {"enable_thinking": False}
    return params


def _probe_evidence_shows_failure(probe_evidence):
    """Return the last probe evidence string showing a concrete failure, or ``''``.

    A concrete failure is a Python traceback (``Traceback (most recent call last)``) or an
    ``[exit_code=N]`` marker where ``N`` is nonzero and not ``124`` (timeout).
    """
    for item in reversed(list(probe_evidence or [])):
        text = str(item or "")
        if "Traceback (most recent call last)" in text:
            return text
        match = _PROBE_EXIT_CODE_RE.search(text)
        if match:
            try:
                code = int(match.group(1))
            except ValueError:
                code = 0
            if code not in (0, 124):
                return text
    return ""


def _extract_critic_json(raw_reply):
    """Parse a structured critic JSON verdict dict from ``raw_reply`` (or ``None`` if absent)."""
    from thoughtflow._util import extract_balanced_json

    text = str(raw_reply or "").strip()
    if not text:
        return None
    json_blob = extract_balanced_json(text[text.rfind("{"):]) if "{" in text else None
    if not json_blob and "{" in text:
        json_blob = extract_balanced_json(text)
    if json_blob:
        try:
            cand = json.loads(json_blob)
            if isinstance(cand, dict) and any(k in cand for k in ("passed", "status", "reason", "spec_deviations")):
                return cand
        except ValueError:
            pass
    return _try_parse_inline_verdict(text)


def run_completion_critic(
    gateway,
    build_contract,
    mutated_paths,
    t1_result,
    user_task="",
    base_tree=None,
    verifier_role="verifier",
    deadline_monotonic=None,
    token_limit=None,
    acceptance_probe=None,
    breakage_candidates="",
):
    """Execute the V7b bounded up to 4-turn Executable Completion Critic (with static 1-call fallback).

    When budget headroom is healthy (>=75s wall, >=70k tokens) and the workspace can run checks
    on the host or via ``./tb_exec``, equips ``critic_agent`` (``max_iterations=4``) with the
    non-mutating ``run_checks`` tool (isolated ``$TMPDIR`` + ``restore_tree`` workspace rollback)
    so the critic can run an adversarial boundary/substep probe before emitting its JSON verdict.
    Falls back seamlessly to a 0-tool 1-call static diff critic when budget is tight or host
    dependencies are unavailable.

    ``breakage_candidates`` (V8A) is the pre-rendered call-site sweep section (see
    ``callsite_sweep.format_breakage_candidates``). It is placed before the diff and is empty
    on Lane A, Lane T, and when the sweep is off or found nothing.
    """
    from hotfix_harness.tools.bash_scoped import make_run_checks_tool
    from hotfix_harness.tools.common import resolve_scratch_root

    cfg = gateway.config or {}
    task_id = build_contract["task_id"]
    task_text = str(user_task or build_contract.get("objective") or "").strip()
    diff_text = diff_unified_since_tree(gateway.cwd, base_tree=base_tree)
    if len(diff_text) > 24000:
        diff_text = diff_text[:24000].rstrip() + "\n... [diff truncated at 24000 chars]"
    t1_summary = "; ".join((t1_result or {}).get("evidence") or ["Tier-1 checks passed."])
    trial_scratch = resolve_scratch_root(config=cfg)

    env_info = probe_workspace_environment(gateway.cwd) if gateway.cwd else {}
    env_runnable = bool(env_info.get("has_tb_exec")) or (
        not env_info.get("has_unbuilt_native_ext")
        and not env_info.get("host_import_error")
        and not env_info.get("requires_external_services")
    )
    rem_s = (float(deadline_monotonic) - time.monotonic()) if deadline_monotonic is not None else 180.0
    used_tok = trial_tokens_used(cfg)
    rem_tok = (int(token_limit) - used_tok) if (token_limit is not None and int(token_limit) > 0) else 200000
    can_exec_probe = bool(
        gateway.cwd
        and os.path.isdir(gateway.cwd)
        and bool(cfg.get("enable_executable_critic", True))
        and env_runnable
        and rem_s >= 75.0
        and rem_tok >= 70000
    )

    critic_tools = []
    if can_exec_probe:
        critic_ctx = {
            "cwd": gateway.cwd,
            "scratch_root": trial_scratch,
            "home_dir": getattr(gateway, "home_dir", None),
            "config": cfg,
            "cancel": getattr(gateway, "cancel_event", None),
        }
        critic_tools = [make_run_checks_tool(critic_ctx)]

    llm, model_spec = gateway.llm_builder(role=verifier_role or "verifier")
    critic_agent = MMUAgent(
        llm=llm,
        tools=critic_tools,
        role_spec={"role": "verifier", "hop": 1, "disposition": COMPLETION_CRITIC_SYSTEM_PROMPT},
        config=cfg,
        max_iterations=4 if can_exec_probe else 1,
        name="completion_critic_%s" % task_id,
        agent_id="critic_%s" % task_id,
        model_spec=model_spec,
        calibrator=getattr(gateway, "calibrator", None),
        emit_event=getattr(gateway, "emit_event", None),
        cancel_event=getattr(gateway, "cancel_event", None),
        allow=[t.name for t in critic_tools] if critic_tools else [],
        stage_deadline_monotonic=deadline_monotonic,
        stage_token_limit=token_limit,
    )
    env_note = format_environment_fact_block(env_info, eval_mode=eval_enforced(gateway.config)) if env_info else ""
    cwd_header = (
        "## Active Workspace & Scratch Paths\n"
        "- Workspace Root (`cwd` for `run_checks`): `%s` (commands already execute in this directory; use relative paths like `python3 ...` or `pytest -q ...`).\n"
        "- Private Scratch Directory (`$TMPDIR` / `/tmp`): `%s` (temporary probe files written to `/tmp/...` stay isolated here).\n\n"
        % (gateway.cwd or ".", trial_scratch or "/tmp")
    )
    probe_section = ""
    if isinstance(acceptance_probe, dict) and acceptance_probe.get("ran"):
        probe_section = (
            "## Blind Acceptance Author Probe (`%s`, exit=%s)\n```\n%s\n```\n\n"
            % (
                acceptance_probe.get("probe_path") or "/tmp/acceptance_probe.py",
                acceptance_probe.get("exit_code"),
                str(acceptance_probe.get("output") or "")[:1200],
            )
        )
    user_msg = (
        "%s"
        "## Verbatim Task Specification\n%s\n\n"
        "## Mutated Files (%d)\n%s\n\n"
        "## Tier-1 Deterministic Check Output\n%s\n\n"
        "%s"
        "%s"
        "%s"
        "## Candidate Git Diff\n```diff\n%s\n```"
        % (
            cwd_header,
            task_text,
            len(mutated_paths or []),
            ", ".join(mutated_paths or []) or "(none)",
            t1_summary,
            probe_section,
            ("## Workspace Execution Environment\n%s\n\n" % env_note) if env_note else "",
            breakage_candidates or "",
            diff_text or "(empty diff)",
        )
    )
    messages = [
        {"role": "system", "content": COMPLETION_CRITIC_SYSTEM_PROMPT},
        {"role": "user", "content": user_msg},
    ]

    recipe = str(build_contract.get("verify_recipe") or "").strip()
    critic_objective = "Verify candidate diff against task specification (%s)." % task_id
    if recipe:
        critic_objective = "%s\n\n## Verify recipe\n%s" % (critic_objective, recipe)
    critic_contract = dict(build_contract, role="verifier", objective=critic_objective)
    gateway._emit({
        "type": "hotfix_subagent_start",
        "run_id": critic_agent.agent_id,
        "parent_run_id": None,
        "task_id": task_id,
        "role": "verifier",
        "hop": 1,
        "objective": critic_objective,
    })
    gateway._emit({
        "type": "hotfix_delegation_node",
        "phase": "started",
        "run_id": critic_agent.agent_id,
        "parent_run_id": None,
        "task_id": task_id,
        "role": "verifier",
        "hop": 1,
        "contract": critic_contract,
    })

    stage_t0 = gateway._stage_start("verify", "completion_critic", critic_agent.agent_id, deadline_monotonic) if hasattr(gateway, "_stage_start") else time.monotonic()
    raw_reply = ""
    inconclusive = False
    probe_evidence = []
    parsed = None
    synth_params = _critic_synthesis_params(model_spec, max_tokens=8192)
    try:
        if can_exec_probe:
            critic_mem = MEMORY()
            critic_mem.add_msg("user", user_msg)
            critic_mem = critic_agent(critic_mem)
            for msg_item in critic_mem.get_msgs():
                if msg_item.get("role") == "tool":
                    probe_evidence.append(str(msg_item.get("content") or "")[:600])
            last_asst = critic_mem.last_asst_msg()
            if isinstance(last_asst, dict):
                raw_reply = str(last_asst.get("content") or "").strip()
            else:
                raw_reply = str(last_asst or "").strip()
            parsed = _extract_critic_json(raw_reply)
        else:
            resp = critic_agent.llm.chat(messages, tools=None, params=synth_params)
            raw_reply = str((resp or {}).get("content") or "").strip() if isinstance(resp, dict) else str(resp or "").strip()
            parsed = _extract_critic_json(raw_reply)

        if parsed is None:
            summary_msgs = list(messages)
            if probe_evidence:
                summary_msgs.append({
                    "role": "user",
                    "content": (
                        "## Adversarial Probe Output\n%s\n\n"
                        "Stop reasoning and output ONLY the final JSON verdict object now (no prose, no markdown fences)."
                        % ("\n---\n".join(probe_evidence[-2:]))
                    ),
                })
            else:
                summary_msgs.append({
                    "role": "user",
                    "content": "Output ONLY the final JSON verdict object now (no prose, no markdown fences).",
                })
            resp = critic_agent.llm.chat(summary_msgs, tools=None, params=synth_params)
            raw_reply = str((resp or {}).get("content") or "").strip() if isinstance(resp, dict) else str(resp or "").strip()
            parsed = _extract_critic_json(raw_reply)
    except Exception:
        inconclusive = True

    if not isinstance(parsed, dict) or inconclusive:
        failing_evidence = _probe_evidence_shows_failure(probe_evidence)
        if failing_evidence:
            fail_summary = "Critic probe failed before a verdict was written: " + failing_evidence[:600]
            next_msg = "Reproduce the probe failure, fix its root cause, and rerun the probe."
            verdict = {
                "status": "failed",
                "summary": fail_summary,
                "artifacts_written": [],
                "evidence": list(probe_evidence),
                "locked_micro_decisions": [],
                "uncertainties": [fail_summary],
                "recommended_next": next_msg,
            }
            outcome = {
                "passed": False,
                "reason": fail_summary,
                "next_action": next_msg,
                "inconclusive": False,
                "has_behavioral_gap": True,
                "has_cosmetic_gap": False,
                "has_missing_callers": False,
            }
        else:
            verdict = {
                "status": "inconclusive",
                "summary": raw_reply[:500] or "Completion critic produced no structured JSON verdict.",
                "artifacts_written": [],
                "evidence": list(probe_evidence),
                "locked_micro_decisions": [],
                "uncertainties": [],
                "recommended_next": "",
            }
            outcome = {"passed": False, "reason": verdict["summary"], "next_action": "", "inconclusive": True}
    else:
        missing_callers = [str(x).strip() for x in (parsed.get("missing_callers") or []) if str(x).strip()]
        spec_devs = [str(x).strip() for x in (parsed.get("spec_deviations") or []) if str(x).strip()]
        scratch_f = [
            str(x).strip()
            for x in (parsed.get("scratch_files") or [])
            if str(x).strip()
            and not str(x).strip().startswith(("/tmp/", "/private/tmp/", "/var/", "/private/var/", "$TMPDIR"))
        ]
        raw_status = str(parsed.get("status") or "").strip().lower()
        raw_passed = parsed.get("passed")
        if isinstance(raw_passed, str):
            bool_passed = raw_passed.strip().lower() in ("true", "yes", "pass", "passed")
        elif raw_passed is not None:
            bool_passed = bool(raw_passed)
        else:
            bool_passed = raw_status == "passed"

        behavioral_devs, cosmetic_devs = split_spec_deviations(spec_devs)
        # Cosmetic nits (whitespace, docstring, import order) must not force a fresh debugger.
        # Behavioral deviations still fail the pass and prefer a debugger.
        has_gaps = bool(
            missing_callers
            or behavioral_devs
            or scratch_f
            or raw_status in ("failed", "partial")
        )
        passed = bool(bool_passed and not has_gaps)
        defects = []
        if missing_callers:
            defects.append("Missing callers/exports: " + "; ".join(missing_callers))
        if behavioral_devs:
            defects.append("Spec deviations: " + "; ".join(behavioral_devs))
        if cosmetic_devs and not passed:
            defects.append("Cosmetic notes: " + "; ".join(cosmetic_devs))
        if scratch_f:
            defects.append("Scratch files to remove: " + "; ".join(scratch_f))
        reason = str(parsed.get("reason") or parsed.get("summary") or "").strip()
        if not reason and defects:
            reason = " | ".join(defects)
        next_action = str(parsed.get("next_action") or parsed.get("recommended_next") or "").strip()
        if not passed and not next_action:
            next_action = "Resolve all critic findings: " + (reason or "; ".join(defects) or "re-check task specification.")
        verdict = {
            "status": "passed" if passed else ("partial" if raw_status == "partial" else "failed"),
            "summary": reason or ("Completion critic passed." if passed else "Completion critic flagged incomplete changes."),
            "artifacts_written": [],
            "evidence": [t1_summary] + list(probe_evidence),
            "locked_micro_decisions": [],
            "uncertainties": [] if passed else (defects or [reason]),
            "recommended_next": "" if passed else next_action,
        }
        outcome = {
            "passed": passed,
            "reason": verdict["summary"],
            "next_action": verdict["recommended_next"],
            "inconclusive": False,
            "has_behavioral_gap": bool(behavioral_devs),
            "has_cosmetic_gap": bool(cosmetic_devs),
            "has_missing_callers": bool(missing_callers),
        }

    level = infer_verification_level(
        outcome,
        t1_result=t1_result,
        acceptance_probe=acceptance_probe,
        env_blocked=(not env_runnable) and (not outcome.get("passed")) and (not outcome.get("has_behavioral_gap")),
    )
    if outcome.get("inconclusive"):
        level = "inconclusive"
    outcome["verification_level"] = level
    verdict["verification_level"] = level
    verdict["notes_concerns_deviations"] = "; ".join(verdict.get("uncertainties") or []) or "(none)"
    try:
        scratch = ""
        if gateway is not None:
            scratch = str((gateway.config or {}).get("scratch_root") or "")
        persist_handoff(verdict, cwd=getattr(gateway, "cwd", "") or "", scratch_root=scratch, stage="critic")
    except OSError:
        pass

    run_record = {
        "ok": outcome["passed"],
        "run_id": critic_agent.agent_id,
        "parent_run_id": None,
        "task_id": task_id,
        "role": "verifier",
        "hop": 1,
        "contract": build_contract,
        "verdict": verdict,
        "prose_reply": verdict["summary"],
        "quarantined_text": verdict["summary"],
        "mutated_paths": [],
        "contracts_written": [],
        "stats": dict(critic_agent.stats),
        "tool_names": [t.name for t in critic_tools],
    }
    if isinstance(getattr(gateway, "completed_runs", None), list):
        gateway.completed_runs.append(run_record)
    if getattr(gateway, "work_graph", None) is not None:
        gateway.work_graph.record_specialist_run(run_record)
    if hasattr(gateway, "_stage_end"):
        gateway._stage_end("verify", "completion_critic", critic_agent.agent_id, deadline_monotonic, stage_t0, {"verdict": verdict, "agent": critic_agent, "mutated_paths": []})
    gateway._emit({
        "type": "hotfix_delegation_node",
        "phase": "finished",
        "run_id": critic_agent.agent_id,
        "parent_run_id": None,
        "task_id": task_id,
        "role": "verifier",
        "hop": 1,
        "verdict": verdict,
        "trace_path": "",
        "stats": dict(critic_agent.stats),
    })
    gateway._emit({
        "type": "hotfix_subagent_end",
        "run_id": critic_agent.agent_id,
        "parent_run_id": None,
        "task_id": task_id,
        "role": "verifier",
        "hop": 1,
        "status": verdict["status"],
        "summary": verdict["summary"],
    })
    critic_defects = verdict.get("uncertainties") or []
    gateway._emit({
        "type": "hotfix_verifier_gate",
        "tier": "completion_critic",
        "task_id": task_id,
        "verifier_run_id": critic_agent.agent_id,
        "status": verdict["status"],
        "passed": outcome["passed"],
        "defect_count": len(critic_defects),
        "defects": critic_defects,
        "evidence": verdict.get("evidence") or [],
    })
    return {"outcome": outcome, "run_record": run_record}


def _run_blind_acceptance_author_probe(gateway, task_id, task_text, deadline_monotonic=None, token_limit=None):
    """Run the flag-gated blind ``acceptance_author`` specialist and execute its scratch probe."""
    from hotfix_harness.tools.common import resolve_scratch_root

    cfg = gateway.config or {}
    if not acceptance_author_enabled(cfg, eval_enforced):
        return None
    # Gateways built without a registry (scripted tests, harness-only callers)
    # hold no acceptance_author role, so the blind probe is simply unavailable.
    registry = getattr(gateway, "agent_registry", None)
    if registry is None or not registry.has("acceptance_author"):
        return None
    env_info = probe_workspace_environment(gateway.cwd) if gateway.cwd else {}
    env_runnable = bool(env_info.get("has_tb_exec")) or (
        not env_info.get("has_unbuilt_native_ext")
        and not env_info.get("host_import_error")
        and not env_info.get("requires_external_services")
    )
    if not env_runnable:
        gateway._emit({
            "type": "hotfix_acceptance_probe",
            "task_id": task_id,
            "ran": False,
            "reason": "host_environment_not_runnable",
        })
        return None

    scratch_dir = resolve_scratch_root(config=cfg)
    if not scratch_dir:
        scratch_dir = os.path.join(tempfile.gettempdir(), "hotfix_accept_%s" % task_id)
    os.makedirs(scratch_dir, exist_ok=True)
    probe_file = os.path.join(scratch_dir, "acceptance_probe.py")
    if os.path.exists(probe_file):
        try:
            os.remove(probe_file)
        except OSError:
            pass

    author_cfg = dict(cfg, scratch_root=scratch_dir)
    old_cfg = gateway.config
    gateway.config = author_cfg
    try:
        author_out = gateway.run_ephemeral_specialist(
            {
                "task_id": "%s_accept" % task_id,
                "role": "acceptance_author",
                "objective": (
                    "## Verbatim Task Specification\n%s\n\n"
                    "Inspect read-only workspace module/function signatures as needed, then write ONE "
                    "self-contained Python verification probe to `/tmp/acceptance_probe.py`."
                    % str(task_text or "").strip()
                ),
                "allowed_paths": ["@scratch/**"],
                "acceptance_checks": ["Write /tmp/acceptance_probe.py matching the task specification."],
            },
            parent_hop=0,
            parent_role="strategist",
            parent_task_id=task_id,
            deadline_monotonic=deadline_monotonic,
            token_limit=token_limit,
            stage="acceptance_author",
            max_iterations_override=4,
        )
    finally:
        gateway.config = old_cfg

    if not os.path.isfile(probe_file):
        gateway._emit({
            "type": "hotfix_acceptance_probe",
            "task_id": task_id,
            "ran": False,
            "reason": "probe_file_not_written",
        })
        return {"ran": False, "run_record": author_out}

    rc, out = _run_readonly_check_cmd(
        gateway.cwd,
        [sys.executable, probe_file],
        use_shell=False,
        timeout_s=20,
    )
    res = {
        "ran": True,
        "passed": rc == 0,
        "exit_code": rc,
        "probe_path": "/tmp/acceptance_probe.py",
        "output": str(out or "").strip()[:1200],
        "run_record": author_out,
    }
    gateway._emit({
        "type": "hotfix_acceptance_probe",
        "task_id": task_id,
        "ran": True,
        "passed": rc == 0,
        "exit_code": rc,
        "output_prefix": res["output"][:240],
    })
    return res


def _is_behavioral_verification_failure(check_tier, outcome, warm_repairs_used, acceptance_probe=None):
    """Return True when failure is behavioral/spec-level and should dispatch a fresh ``debugger``."""
    if check_tier == "tier1":
        return False
    if isinstance(acceptance_probe, dict) and acceptance_probe.get("ran") and not acceptance_probe.get("passed"):
        return True
    if warm_repairs_used >= 1 and bool((outcome or {}).get("has_behavioral_gap")):
        return True
    if bool((outcome or {}).get("has_behavioral_gap")) and not bool((outcome or {}).get("has_missing_callers")):
        return True
    return False


def critic_rejection_has_evidence(critic_res, cwd):
    """Return True when a critic rejection names a real path:line or a runnable command.

    Text is collected from the outcome reason and next action, plus the critic
    verdict's ``uncertainties`` and ``evidence`` lists. A ``path:line`` counts
    only when that path exists under ``cwd``. A backticked command counts when
    it starts with ``python``, ``pytest``, ``node``, ``go ``, ``cargo``, ``./``,
    or ``npm``.

    Example: a reason of ``see a.py:12`` is evidence when ``a.py`` exists.
    """
    critic_res = critic_res or {}
    outcome = critic_res.get("outcome") or {}
    record = critic_res.get("run_record") or {}
    verdict = record.get("verdict") or critic_res.get("verdict") or {}
    chunks = [
        str(outcome.get("reason") or ""),
        str(outcome.get("next_action") or ""),
    ]
    for item in list(verdict.get("uncertainties") or []):
        chunks.append(str(item))
    for item in list(verdict.get("evidence") or []):
        chunks.append(str(item))
    text = "\n".join(chunks)
    for match in re.finditer(r"([\w./-]+\.\w+):(\d+)", text):
        rel = match.group(1)
        candidate = rel if os.path.isabs(rel) else os.path.join(cwd or "", rel)
        if os.path.isfile(candidate):
            return True
    for match in re.finditer(r"`([^`]+)`", text):
        cmd = match.group(1).strip()
        if cmd.startswith(("python", "pytest", "node", "go ", "cargo", "./", "npm")):
            return True
    return False


def _v8d_latch_b_critic_needed(gateway, cfg, mutated, base_tree, posture, task_id, rounds):
    """Decide whether Latch B should run the Completion Critic after a warm Tier-1 pass.

    Fast posture never escalates. Otherwise the call-site sweep runs. With
    ``v8d_critic_on_sweep_hits_only`` (the default), the critic runs only when the sweep
    found unupdated callers. With that flag off, a wide blast radius also escalates.

    Returns ``(needed, sweep_section)``. ``sweep_section`` is the critic prompt text, or
    ``""`` when the sweep found nothing. Emits ``hotfix_v8d_latch`` when the critic is
    required, and always emits ``hotfix_v8a_sweep`` when the sweep ran.
    """
    if str(posture or "") == "fast":
        return False, ""
    if not bool(cfg.get("enable_v8a_callsite_sweep", True)):
        wide = len(mutated or []) >= int(cfg.get("v8d_blast_radius_files", 3) or 3)
        hits_only = bool(cfg.get("v8d_critic_on_sweep_hits_only", True))
        needed = bool(wide and not hits_only)
        if needed:
            record_v8d_latch(
                gateway,
                "blast_radius_critic",
                task_id=task_id,
                round=rounds,
                mutated_count=len(mutated or []),
                sweep_sites=0,
            )
        return needed, ""
    sweep = run_callsite_sweep(gateway.cwd, base_tree, cfg)
    sweep_section = format_breakage_candidates(sweep)
    gateway._emit({
        "type": "hotfix_v8a_sweep",
        "task_id": task_id,
        "round": rounds,
        "symbols": list(sweep["symbols"]),
        "site_count": len(sweep["sites"]),
        "elapsed_s": sweep["elapsed_s"],
    })
    hits = len(sweep.get("sites") or [])
    signature = str(sweep.get("mode") or "") == "signature"
    code_files = _code_files(mutated)
    wide = len(code_files) >= int(cfg.get("v8d_blast_radius_files", 3) or 3)
    if signature:
        # A rewritten definition with an outside caller, or a wide code diff. Mentions
        # of an unchanged function are not a reason to run the critic.
        needed = bool(hits > 0 or wide)
    else:
        hits_only = bool(cfg.get("v8d_critic_on_sweep_hits_only", True))
        mention_wide = len(mutated or []) >= int(cfg.get("v8d_blast_radius_files", 3) or 3)
        if hits_only:
            needed = hits > 0
        else:
            needed = bool(mention_wide or hits > 0)
    if needed:
        record_v8d_latch(
            gateway,
            "blast_radius_critic",
            task_id=task_id,
            round=rounds,
            mutated_count=len(mutated or []),
            sweep_sites=hits,
            mode="signature" if signature else "mention",
            symbols=list(sweep.get("symbols") or []),
            code_files=list(code_files),
        )
    return needed, sweep_section


def _code_files(paths):
    """Return the mutated paths that are code, dropping docs and data by extension."""
    docs = (".md", ".txt", ".rst", ".json", ".toml", ".cfg", ".ini", ".lock")
    kept = []
    for path in paths or []:
        name = str(path or "").lower()
        if name.endswith(docs):
            continue
        kept.append(str(path))
    return kept


def run_verify_repair_rounds(
    gateway,
    build_contract,
    mutated_paths,
    plan,
    user_task="",
    warm_handle=None,
    verifier_role="verifier",
    repair_role="debugger",
    has_role=None,
    base_tree=None,
    lane="",
):
    """Run V5 deterministic Tier-1 checks + 1-call Completion Critic + warm repair rounds.

    Uses both wall and token stage reservations from ``plan`` so verification and warm repair
    never starve at 0.0s, treats ``partial`` critic verdicts with gaps as actionable repair
    targets rather than inconclusive exits, and cleans up stray scratch probe files on exit.

    V8A Lane A (``lane == "A"`` and ``enable_v8a_lane_a_spine``): no cold critic and no verifier.
    A Tier-1 pass is checked against the warm builder's tool ledger instead. If the builder
    changed code and never ran it afterwards, the close takes a pre-bounce record, continues
    the warm builder once for ``v8a_warm_floor_iters`` iterations with a run-it instruction, and
    lets the existing rollback guard restore the record if the bounce lowers the passing
    checks. With no warm handle, no room, or a docs-only change, the close stops with the Tier-1
    verdict. Emits ``hotfix_v8a_lane_a_spine`` once per close.

    On Lane A, a round-1 critic pass whose ladder value is still ``deterministic_only``
    (compile/syntax green, no behavioral probe and no targeted check) is not an exit.
    One warm-repair hop runs first. Later rounds may accept that same ladder value.
    Lane B does not bounce: a large-workspace pass exits on the critic verdict.
    """
    cfg = gateway.config or {}
    max_t1_files = int(cfg.get("tier1_max_mutated_files", 32))
    max_rounds = max(1, int(cfg.get("max_verify_rounds", 2)))
    min_verifier_s = float(cfg.get("min_verifier_seconds", 15))
    warm_iters = int(cfg.get("warm_tier1_repair_max_iters", 6))
    verify_s = float(stage_seconds(plan, "verify") or 0.0)
    verify_tok_cap = stage_token_cap(plan, "verify")
    use_critic = bool(cfg.get("use_completion_critic", True)) and callable(getattr(gateway, "llm_builder", None))
    task_id = build_contract["task_id"]
    task_text = str(user_task or build_contract["objective"])
    role_ok = has_role if callable(has_role) else (lambda _r: True)

    mutated = list(mutated_paths or [])
    runs = []
    latest_prose = ""
    passed = False
    tier = "unverified"
    rounds = 0
    warm_repairs_used = 0
    acceptance_probe_cache = None
    v8d_spine = v8d_spine_enabled(cfg)
    posture = normalize_escalation_posture(cfg)
    lane_a_spine = str(lane or "") == "A" and bool(cfg.get("enable_v8a_lane_a_spine", True))
    # V8D: every lane closes on the warm spine. V8B Lane A keeps the same spine when V8D is off.
    warm_spine = v8d_spine or lane_a_spine
    lane_a_bounced = False
    bounce_round = False
    last_fail_sig = ""
    v8d_critic_ran = False

    def _tokens_left():
        return remaining_tokens_after(plan, trial_tokens_used(cfg))

    def _tier1():
        return run_tier1_deterministic_checks(
            cwd=gateway.cwd,
            contract=build_contract,
            mutated_paths=mutated,
            user_prompt=task_text,
            max_files=max_t1_files,
            base_tree=base_tree,
        )

    def _merge(run_out):
        nonlocal mutated, latest_prose
        runs.append(run_out)
        latest_prose = run_out.get("prose_reply") or latest_prose
        mutated = _collect_mutated_paths(gateway.cwd, mutated + list(run_out.get("mutated_paths") or []), base_tree)

    while rounds < max_rounds:
        rounds += 1
        label = "" if rounds == 1 else " (round %d)" % rounds

        bounce_round = False

        t1 = _tier1()
        if t1["eligible"]:
            _record_tier1_gate(gateway, task_id, t1, label)
        if not t1["passed"]:
            env_blocked = classify_tier1_env_blocked(t1.get("defects") or [])
            outcome = {
                "passed": False,
                "reason": "; ".join(t1["defects"]),
                "next_action": "Fix these deterministic check failures, then re-run the check:\n%s"
                % "\n".join("- %s" % d for d in t1["defects"]),
                "inconclusive": False,
                "has_behavioral_gap": False,
                "has_missing_callers": False,
                "env_blocked": env_blocked,
                "verification_level": "verifier_blocked" if env_blocked else "",
            }
            # Host toolchain failures are not patch failures. Record the ladder value
            # explicitly so later metrics do not have to scrape recipe prose.
            if env_blocked:
                outcome["next_action"] = (
                    "Host toolchain cannot run this check. Do not edit the project to satisfy a broken interpreter."
                )
                gateway._emit({
                    "type": "hotfix_verifier_blocked",
                    "verification_level": "verifier_blocked",
                    "task_id": task_id,
                    "reason": "tier1_environment",
                })
            check_tier = "tier1"
        elif warm_spine:
            # Warm spine: Tier-1 is green. Ask the builder's own ledger whether it ran its work.
            remaining_s = remaining_after(plan)
            tok_left = _tokens_left()
            room_for_bounce = (
                (remaining_s is None or remaining_s >= min_verifier_s)
                and (tok_left is None or tok_left >= int(cfg.get("v8a_warm_floor_tokens", 8000)))
            )
            warm_agent = warm_handle.get("agent") if isinstance(warm_handle, dict) else None
            ledger = list(getattr(warm_agent, "tool_ledger", None) or []) if warm_agent is not None else []
            owes_bounce = (
                not lane_a_bounced
                and warm_handle is not None
                and needs_behavioral_bounce(ledger, mutated)
            )
            critic_failed_needs_repair = False
            if not (owes_bounce and room_for_bounce):
                tier = "tier1_after_bounce" if lane_a_bounced else "tier1"
                if not t1["eligible"]:
                    tier = "none_unconfigured"
                elif not room_for_bounce and owes_bounce:
                    tier = "tier1_time_guarded"
                passed = bool(t1["eligible"] and t1["passed"])
                # Latch B: after a warm close, a wide blast radius or an unupdated caller
                # may still need the independent critic. Fast posture never escalates.
                if passed and v8d_spine and not v8d_critic_ran:
                    critic_needed, sweep_section = _v8d_latch_b_critic_needed(
                        gateway, cfg, mutated, base_tree, posture, task_id, rounds,
                    )
                    if critic_needed and use_critic:
                        v8d_critic_ran = True
                        remaining_s = remaining_after(plan)
                        tok_left = _tokens_left()
                        if (remaining_s is not None and remaining_s < min_verifier_s) or (
                            tok_left is not None and tok_left < 2000
                        ):
                            break
                        critic_res = run_completion_critic(
                            gateway=gateway,
                            build_contract=build_contract,
                            mutated_paths=mutated,
                            t1_result=t1,
                            user_task=task_text,
                            base_tree=base_tree,
                            verifier_role=verifier_role,
                            deadline_monotonic=stage_deadline(plan, "verify"),
                            token_limit=verify_tok_cap,
                            acceptance_probe=acceptance_probe_cache,
                            breakage_candidates=sweep_section,
                        )
                        runs.append(critic_res["run_record"])
                        outcome = critic_res["outcome"]
                        check_tier = "tier2" if rounds == 1 else "tier2_after_repair"
                        # F10: a rejection with no path:line and no runnable command is
                        # advisory. The warm Tier-1 result stands and no repair round starts.
                        if (
                            bool(cfg.get("enable_v8f_critic_evidence", True))
                            and not outcome.get("passed")
                            and not outcome.get("inconclusive")
                            and not critic_rejection_has_evidence(critic_res, gateway.cwd)
                        ):
                            gateway._emit({
                                "type": "hotfix_v8f_critic_advisory",
                                "task_id": task_id,
                                "round": rounds,
                            })
                            tier = "tier1_critic_advisory"
                            passed = bool(t1["eligible"] and t1["passed"])
                            break
                        if outcome["inconclusive"]:
                            tier = "tier2_inconclusive"
                            passed = bool(t1["eligible"] and t1["passed"])
                            break
                        if outcome["passed"]:
                            passed = True
                            tier = check_tier
                            break
                        passed = False
                        critic_failed_needs_repair = True
                    else:
                        break
                else:
                    break
            if not critic_failed_needs_repair:
                lane_a_bounced = True
                bounce_round = True
                outcome = {
                    "passed": False,
                    "reason": BOUNCE_REASON,
                    "next_action": BOUNCE_NEXT_ACTION,
                    "inconclusive": False,
                    "has_behavioral_gap": False,
                    "has_missing_callers": False,
                    "env_blocked": False,
                    "verification_level": "",
                }
                check_tier = "tier1"
                gateway._emit({
                    "type": "hotfix_verifier_gate",
                    "status": "partial",
                    "task_id": task_id,
                    "reason": "lane_a_ledger_no_behavioral_run",
                })
        else:
            remaining_s = remaining_after(plan)
            tok_left = _tokens_left()
            if (remaining_s is not None and remaining_s < min_verifier_s) or (tok_left is not None and tok_left < 2000):
                tier = "tier1_time_guarded" if t1["eligible"] else "unverified_time_guarded"
                passed = bool(t1["eligible"] and t1["passed"])
                break
            if not verifier_role or not role_ok(verifier_role):
                tier = "tier1" if t1["eligible"] else "none_unconfigured"
                passed = bool(t1["eligible"] and t1["passed"])
                break

            if rounds == 1 and acceptance_author_enabled(cfg, eval_enforced):
                acceptance_probe_cache = _run_blind_acceptance_author_probe(
                    gateway=gateway,
                    task_id=task_id,
                    task_text=task_text,
                    deadline_monotonic=stage_deadline(plan, "verify"),
                    token_limit=verify_tok_cap,
                )
                if isinstance(acceptance_probe_cache, dict) and acceptance_probe_cache.get("run_record"):
                    runs.append(acceptance_probe_cache["run_record"])
            elif isinstance(acceptance_probe_cache, dict) and acceptance_probe_cache.get("ran"):
                from hotfix_harness.tools.common import resolve_scratch_root

                scr_dir = resolve_scratch_root(config=cfg)
                probe_fp = os.path.join(scr_dir, "acceptance_probe.py") if scr_dir else ""
                if probe_fp and os.path.isfile(probe_fp):
                    rc_p, out_p = _run_readonly_check_cmd(
                        gateway.cwd,
                        [sys.executable, probe_fp],
                        use_shell=False,
                        timeout_s=20,
                    )
                    acceptance_probe_cache["passed"] = rc_p == 0
                    acceptance_probe_cache["exit_code"] = rc_p
                    acceptance_probe_cache["output"] = str(out_p or "").strip()[:1200]

            sweep_section = ""
            if str(lane or "") == "B" and use_critic and bool(cfg.get("enable_v8a_callsite_sweep", True)):
                # V8A: other places that mention what the patch changed go to the critic as
                # candidates. The sweep is bounded by symbol, site, and wall caps.
                sweep = run_callsite_sweep(gateway.cwd, base_tree, cfg)
                sweep_section = format_breakage_candidates(sweep)
                gateway._emit({
                    "type": "hotfix_v8a_sweep",
                    "task_id": task_id,
                    "round": rounds,
                    "symbols": list(sweep["symbols"]),
                    "site_count": len(sweep["sites"]),
                    "elapsed_s": sweep["elapsed_s"],
                })
            if use_critic:
                critic_res = run_completion_critic(
                    gateway=gateway,
                    build_contract=build_contract,
                    mutated_paths=mutated,
                    t1_result=t1,
                    user_task=task_text,
                    base_tree=base_tree,
                    verifier_role=verifier_role,
                    deadline_monotonic=stage_deadline(plan, "verify"),
                    token_limit=verify_tok_cap,
                    acceptance_probe=acceptance_probe_cache,
                    breakage_candidates=sweep_section,
                )
                runs.append(critic_res["run_record"])
                outcome = critic_res["outcome"]
                check_tier = "tier2" if rounds == 1 else "tier2_after_repair"
            else:
                v_out = gateway.run_ephemeral_specialist(
                    with_verifier_probes(
                        _make_clean_room_verifier_contract(build_contract, mutated_paths=mutated, verifier_role=verifier_role),
                        cfg,
                    ),
                    parent_hop=0,
                    parent_role="strategist",
                    parent_task_id=task_id,
                    deadline_monotonic=stage_deadline(plan, "verify"),
                    token_limit=verify_tok_cap,
                    stage="verify",
                )
                runs.append(v_out)
                outcome = verifier_outcome(v_out["verdict"])
                check_tier = "tier2" if rounds == 1 else "tier2_after_repair"

            if outcome["inconclusive"]:
                tier = "tier2_inconclusive"
                passed = bool(t1["eligible"] and t1["passed"])
                break

        # Lane A near-misses used to exit on a compile-only green critic. Require one
        # repair hop when nothing behavioral has actually run yet. Later rounds may accept.
        # Phase 1 of V7b removed this hop and qwen3.8-27b lost the edge-case repair that
        # turned 1/5, 3/4, and 11/12 public probes into full passes. Lane B is exempt.
        if (
            outcome.get("passed")
            and str(outcome.get("verification_level") or "") == "deterministic_only"
            and rounds == 1
            and str(lane or "") == "A"
        ):
            probe = acceptance_probe_cache if isinstance(acceptance_probe_cache, dict) else {}
            probe_verified = bool(probe.get("ran") and probe.get("passed"))
            targeted = int((t1 or {}).get("passing_checks") or 0) > 0
            if not probe_verified and not targeted:
                outcome = dict(outcome)
                outcome["passed"] = False
                outcome["verification_level"] = "verifier_failed"
                outcome["reason"] = (
                    "Deterministic-only critic pass on a small workspace without a behavioral probe. "
                    "One repair hop is required before exit."
                )
                outcome["next_action"] = (
                    "Re-read the task. Add only the missing behavior a hidden check would catch. "
                    "Keep the diff to the lines that behavior needs."
                )
                gateway._emit({
                    "type": "hotfix_verifier_gate",
                    "status": "partial",
                    "verification_level": "deterministic_only",
                    "task_id": task_id,
                    "reason": "lane_a_requires_behavioral_evidence",
                })

        if outcome["passed"]:
            passed = True
            tier = check_tier
            break

        if outcome.get("verification_level") == "verifier_blocked":
            passed = False
            tier = "verifier_blocked"
            break

        tier = check_tier + "_failed"
        remaining_s = remaining_after(plan)
        tok_left = _tokens_left()
        if (remaining_s is not None and remaining_s < min_verifier_s) or (tok_left is not None and tok_left < 3000):
            break
        critic_reserve_s = min(verify_s, 25.0) if use_critic else verify_s
        critic_reserve_tok = 18000 if use_critic else 25000
        room_to_reverify = (
            rounds < max_rounds
            and (remaining_s is None or remaining_s > critic_reserve_s + min_verifier_s)
            and (tok_left is None or tok_left > critic_reserve_tok + 12000)
        )
        repair_deadline = plan.get("end")
        if room_to_reverify and repair_deadline is not None:
            repair_deadline = float(plan["end"]) - critic_reserve_s
        repair_tok_cap = verify_tok_cap
        if room_to_reverify and verify_tok_cap is not None and verify_tok_cap > critic_reserve_tok:
            repair_tok_cap = max(trial_tokens_used(cfg) + 10000, int(verify_tok_cap) - critic_reserve_tok)

        reason = outcome["reason"] or "verification failed"
        next_action = outcome["next_action"] or "Re-read the task and fix the behavior the check exposed."

        pre_repair_tree = capture_tree(gateway.cwd) if gateway.cwd else None
        pre_passing_checks = int(t1.get("passing_checks") or 0)
        pre_t1_passed = bool(t1.get("passed"))

        prefer_fresh_debugger = (
            _is_behavioral_verification_failure(
                check_tier,
                outcome,
                warm_repairs_used,
                acceptance_probe=acceptance_probe_cache,
            )
            and bool(repair_role and role_ok(repair_role))
        )
        # Latch C: one warm repair, then a fresh Debugger. Deep posture skips the warm hop.
        # The same Tier-1 signature twice also escalates, because another warm hop is unlikely
        # to invent a different fix.
        if v8d_spine and not outcome.get("passed"):
            fail_sig = str(outcome.get("reason") or "")
            repeated = bool(fail_sig and fail_sig == last_fail_sig)
            last_fail_sig = fail_sig
            repair_limit = int(cfg.get("v8d_warm_repair_limit", 1) or 1)
            stall = (
                posture == "deep"
                or warm_repairs_used >= repair_limit
                or repeated
            )
            if stall and repair_role and role_ok(repair_role):
                prefer_fresh_debugger = True
                record_v8d_latch(
                    gateway,
                    "repair_stall_debugger",
                    task_id=task_id,
                    posture=posture,
                    warm_repairs_used=warm_repairs_used,
                    repeated_signature=repeated,
                )

        warm_out = None
        repair_mode = "none"
        if warm_handle is not None and not prefer_fresh_debugger:
            warm_prompt = (
                "Verification failed: %s\nNext action: %s\n"
                "Make that fix, run a check that shows it works, then give your final summary."
                % (reason, next_action)
            )
            cw_kwargs = {
                "max_extra_iters": int(cfg.get("v8a_warm_floor_iters", 4)) if bounce_round else warm_iters,
                "deadline_monotonic": repair_deadline,
                "stage": "repair",
            }
            if repair_tok_cap is not None:
                cw_kwargs["token_limit"] = repair_tok_cap
            warm_out = gateway.continue_warm_specialist(
                warm_handle,
                warm_prompt,
                **cw_kwargs,
            )
            if warm_out is not None:
                warm_repairs_used += 1
                repair_mode = "warm_builder"
                _merge(warm_out)

        needs_debugger = prefer_fresh_debugger or (warm_out is None)
        if not needs_debugger:
            t1_after = _tier1()
            needs_debugger = bool(not t1_after["passed"])
            if needs_debugger:
                reason = "; ".join(t1_after["defects"])
                next_action = "Fix these deterministic check failures:\n%s" % "\n".join("- %s" % d for d in t1_after["defects"])
        if needs_debugger and repair_role and role_ok(repair_role):
            left_s = remaining_after(plan)
            tok_after = _tokens_left()
            if (left_s is None or left_s >= min_verifier_s) and (tok_after is None or tok_after >= 4000):
                dbg_recipe = str(build_contract.get("verify_recipe") or "").strip()
                dbg_objective = (
                    "## Task (verbatim)\n%s\n\n## Verification Failure\n%s\n\n## Next Action\n%s"
                    % (task_text, reason, next_action)
                )
                if dbg_recipe:
                    dbg_objective = "%s\n\n## Verify recipe\n%s" % (dbg_objective, dbg_recipe)
                dbg_contract = {
                    "task_id": task_id,
                    "role": repair_role,
                    "objective": dbg_objective,
                    "non_goals": build_contract.get("non_goals") or [],
                    "locked_contracts": build_contract.get("locked_contracts") or [],
                    "evidence_pointers": mutated[:4],
                    "allowed_paths": build_contract.get("allowed_paths") or ["**"],
                    "acceptance_checks": build_contract.get("acceptance_checks") or [],
                    "verify_recipe": build_contract.get("verify_recipe") or "",
                }
                dbg_kwargs = {
                    "parent_hop": 0,
                    "parent_role": "strategist",
                    "parent_task_id": task_id,
                    "deadline_monotonic": repair_deadline,
                    "stage": "repair",
                }
                if verify_tok_cap is not None:
                    dbg_kwargs["token_limit"] = verify_tok_cap
                repair_mode = "fresh_debugger"
                _merge(gateway.run_ephemeral_specialist(dbg_contract, **dbg_kwargs))

        # Repair rollback guard: never keep a repair that lowers passing acceptance checks
        # or introduces a Tier-1 failure on top of a previously passing Tier-1 record.
        if repair_mode != "none" and pre_repair_tree:
            t1_post = _tier1()
            post_passing_checks = int(t1_post.get("passing_checks") or 0)
            lowered_passes = bool(
                post_passing_checks < pre_passing_checks
                or (pre_t1_passed and not bool(t1_post.get("passed")))
            )
            rolled_back = False
            if lowered_passes and gateway.cwd:
                restore_tree(gateway.cwd, pre_repair_tree)
                clean_untracked_scratch_files(gateway.cwd, user_prompt=task_text, base_tree=pre_repair_tree)
                mutated = _collect_mutated_paths(gateway.cwd, [], base_tree)
                rolled_back = True
            gateway._emit({
                "type": "hotfix_repair_outcome",
                "task_id": task_id,
                "round": rounds,
                "repair_mode": repair_mode,
                "pre_passing_checks": pre_passing_checks,
                "post_passing_checks": post_passing_checks,
                "lowered_passes": lowered_passes,
                "rolled_back": rolled_back,
            })
            if rolled_back:
                tier = "repaired_rolled_back"
                passed = bool(pre_t1_passed and t1.get("eligible"))
                break

        if not room_to_reverify:
            t1_final = _tier1()
            if t1_final["eligible"]:
                _record_tier1_gate(gateway, task_id, t1_final, " after repair")
            tier = "repaired_tier1" if (t1_final["eligible"] and t1_final["passed"]) else "repaired_unverified"
            break

    # Remove any stray untracked probe/scratch files if budget expired before cleanup.
    removed_scratch = clean_untracked_scratch_files(gateway.cwd, user_prompt=task_text, base_tree=base_tree)
    if removed_scratch:
        mutated = [m for m in mutated if m not in removed_scratch]

    if warm_spine and str(lane or "") == "A":
        # The V8A Lane A signature: a Lane A trial that closed on the warm spine carries this event.
        warm_agent = warm_handle.get("agent") if isinstance(warm_handle, dict) else None
        final_ledger = list(getattr(warm_agent, "tool_ledger", None) or []) if warm_agent is not None else []
        gateway._emit({
            "type": "hotfix_v8a_lane_a_spine",
            "task_id": task_id,
            "tier": tier,
            "passed": bool(passed),
            "bounced": lane_a_bounced,
            "ledger_calls": len(final_ledger),
        })
    if v8d_spine:
        gateway._emit({
            "type": "hotfix_v8f_adaptive_spine",
            "task_id": task_id,
            "posture": posture,
            "lane": str(lane or ""),
            "latches_fired": list(cfg.get("_v8d_latches_fired") or []),
            "tier": tier,
            "passed": bool(passed),
            "bounced": lane_a_bounced,
        })

    return {
        "passed": passed,
        "tier": tier,
        "mutated_paths": mutated,
        "latest_prose": latest_prose,
        "runs": runs,
        "rounds": rounds,
    }


def run_verified_build_workflow(
    gateway,
    raw_contract,
    user_task="",
    turn_start_monotonic=None,
    verifier_role="verifier",
    repair_role="debugger",
):
    """Execute Mode B ``builder -> Tier 1 + Completion Critic -> warm repair`` under the Dual-Axis Stage Clock."""
    build_contract = validate_task_contract(
        with_contract_checkpoint(with_verbatim_task(raw_contract, user_task), gateway.config)
    )
    if build_contract["role"] not in ("builder", "debugger"):
        return gateway.dispatch_contracts([build_contract], parent_hop=0, parent_role="strategist")

    base_tree = capture_tree(gateway.cwd)
    plan = plan_turn_stages(
        gateway.config,
        agent_registry=gateway.agent_registry,
        verifier_role=verifier_role or "verifier",
        start_monotonic=turn_start_monotonic,
    )
    build_out = gateway.run_ephemeral_specialist(
        build_contract,
        parent_hop=0,
        parent_role="strategist",
        parent_task_id=build_contract["task_id"],
        retain_warm_handle=True,
        deadline_monotonic=stage_deadline(plan, "build"),
        token_limit=stage_token_cap(plan, "build"),
        stage="build",
    )
    warm_handle = build_out.pop("_warm_handle", None)
    collected_runs = [build_out]
    mutated = _collect_mutated_paths(gateway.cwd, build_out["mutated_paths"], base_tree)
    if not mutated:
        return collected_runs

    result = run_verify_repair_rounds(
        gateway,
        build_contract,
        mutated_paths=mutated,
        plan=plan,
        user_task=user_task,
        warm_handle=warm_handle,
        verifier_role=verifier_role,
        repair_role=repair_role,
        has_role=gateway.agent_registry.has,
        base_tree=base_tree,
    )
    collected_runs.extend(result["runs"])
    return collected_runs


def run_verified_multi_contract_workflow(
    gateway,
    raw_contracts,
    concurrency="auto",
    user_task="",
    turn_start_monotonic=None,
    verifier_role="verifier",
    repair_role="debugger",
):
    """Execute a multi-contract wave and run Tier-1 + Completion Critic + repair if files changed."""
    items = list(raw_contracts or [])
    if not items:
        return []
    first_role = str((items[0] or {}).get("role") or "").strip().lower() if isinstance(items[0], dict) else ""
    if len(items) == 1 and concurrency != "worktree_parallel" and first_role in ("builder", "debugger"):
        return run_verified_build_workflow(
            gateway,
            items[0],
            user_task=user_task,
            turn_start_monotonic=turn_start_monotonic,
            verifier_role=verifier_role,
            repair_role=repair_role,
        )

    base_tree = capture_tree(gateway.cwd)
    plan = plan_turn_stages(
        gateway.config,
        agent_registry=gateway.agent_registry,
        verifier_role=verifier_role or "verifier",
        start_monotonic=turn_start_monotonic,
    )
    enriched = [with_contract_checkpoint(with_verbatim_task(c, user_task), gateway.config) for c in items]
    if concurrency == "worktree_parallel" and gateway.worktree_manager is not None:
        outcomes = gateway.worktree_manager.run_parallel_builders(
            gateway=gateway,
            raw_contracts=enriched,
            run_post_merge_verifier=False,
            parent_hop=0,
            parent_role="strategist",
            parent_task_id="root",
        )
    else:
        outcomes = gateway.dispatch_contracts(
            raw_contracts=enriched,
            parent_hop=0,
            parent_role="strategist",
            parent_task_id="root",
            concurrency=concurrency,
        )

    reported_mutated = []
    combined_allowed = []
    combined_checks = []
    for out in outcomes:
        for mp in out.get("mutated_paths") or []:
            if mp not in reported_mutated:
                reported_mutated.append(mp)
        c_dict = out.get("contract") or {}
        for ap in c_dict.get("allowed_paths") or []:
            if ap not in combined_allowed:
                combined_allowed.append(ap)
        for chk in c_dict.get("acceptance_checks") or []:
            if chk not in combined_checks:
                combined_checks.append(chk)

    mutated = _collect_mutated_paths(gateway.cwd, reported_mutated, base_tree)
    if not mutated:
        return outcomes

    synthetic_contract = {
        "task_id": (outcomes[0].get("task_id") if outcomes else "T_multi") or "T_multi",
        "role": "builder",
        "objective": str(user_task or (outcomes[0].get("contract") or {}).get("objective") or "Verify multi-specialist wave"),
        "non_goals": [],
        "locked_contracts": [],
        "evidence_pointers": mutated[:8],
        "allowed_paths": combined_allowed or ["**"],
        "acceptance_checks": combined_checks,
    }
    verify_res = run_verify_repair_rounds(
        gateway,
        synthetic_contract,
        mutated_paths=mutated,
        plan=plan,
        user_task=user_task,
        warm_handle=None,
        verifier_role=verifier_role,
        repair_role=repair_role,
        has_role=gateway.agent_registry.has,
        base_tree=base_tree,
    )
    return list(outcomes) + list(verify_res["runs"])


_SCOUT_SPAN_TOKEN_RE = re.compile(r"([A-Za-z0-9_./-]+?\.[A-Za-z0-9_]+)(?::(\d+)(?:-(\d+))?)?")


def _v8f_paths_named_in_advice(text, cwd):
    """Return workspace files named in scout advice text.

    The scan uses ``[\\w./-]+\\.\\w+`` and keeps a match only when that relative
    path exists as a file under ``cwd``.
    """
    found = []
    seen = set()
    for match in re.finditer(r"[\w./-]+\.\w+", str(text or "")):
        rel = match.group(0).lstrip("./")
        if not rel or rel in seen:
            continue
        if cwd and os.path.isfile(os.path.join(cwd, rel)):
            seen.add(rel)
            found.append(rel)
    return found


def run_localization_stall(session, task_id, objective, plan, read_paths=None):
    """Run the stall scout, either inline or on a daemon thread.

    When ``enable_v8f_background_scout`` is on, the scout runs beside the builder
    and this function returns ``""`` at once. The worker writes the map into the
    shared ``v8f_background_advice`` box. When the switch is off, the V8E blocking
    call runs and its text is returned.
    """
    cfg = getattr(session, "config", None) or {}
    if not bool(cfg.get("enable_v8f_background_scout", True)):
        return session._run_stall_scout(task_id, objective, plan, read_paths=read_paths)

    box = cfg.get("v8f_background_advice")
    if not isinstance(box, dict):
        box = {"done": False, "text": "", "paths": [], "delivered": False}
        cfg["v8f_background_advice"] = box
        gateway_cfg = getattr(getattr(session, "gateway", None), "config", None)
        if isinstance(gateway_cfg, dict):
            gateway_cfg["v8f_background_advice"] = box

    def worker():
        text = ""
        try:
            text = str(session._run_stall_scout(task_id, objective, plan, read_paths=read_paths) or "")
        except Exception:
            text = ""
        box["text"] = text
        box["paths"] = _v8f_paths_named_in_advice(text, getattr(session, "cwd", None))
        box["done"] = True

    thread = threading.Thread(target=worker, daemon=True)
    thread.start()
    gateway = getattr(session, "gateway", None)
    emit = getattr(gateway, "_emit", None)
    if callable(emit):
        emit({
            "type": "hotfix_v8f_background_scout",
            "task_id": task_id,
            "status": "started",
        })
    return ""


def _format_stall_scout_map(scout_map, scout_brief):
    """Render a stall Scout result as advisory Zone 4 text, never as a path lock."""
    lines = []
    brief = str(scout_brief or "").strip()
    if brief:
        lines.append(brief[:1800])
    pointers = list((scout_map or {}).get("pointers") or [])
    for pointer in pointers[:8]:
        lines.append("- %s" % pointer)
    if not lines:
        spans = list((scout_map or {}).get("spans") or [])
        for span in spans[:8]:
            path = str((span or {}).get("path") or "").strip()
            if path:
                lines.append("- %s" % path)
    ledger_pointers = list((scout_map or {}).get("ledger_pointers") or [])
    if ledger_pointers:
        lines.append("Also read by the scout:")
        for pointer in ledger_pointers[:8]:
            lines.append("- %s" % pointer)
    return "\n".join(lines).strip()


def _v8f_list_tracked_files(cwd):
    """Return tracked relative paths, falling back to a one-level listing.

    ``git ls-files`` is given a 2 second timeout. A failure or a missing git
    binary falls back to ``os.listdir`` of the workspace root.
    """
    try:
        proc = subprocess.run(
            ["git", "ls-files"],
            cwd=cwd,
            stdout=subprocess.PIPE,
            stderr=subprocess.DEVNULL,
            timeout=2,
            check=False,
        )
        if proc.returncode == 0:
            names = []
            for raw in proc.stdout.decode("utf-8", "replace").splitlines():
                rel = raw.strip().replace("\\", "/")
                if rel:
                    names.append(rel)
            if names:
                return names
    except (OSError, subprocess.TimeoutExpired):
        pass
    try:
        return sorted(os.listdir(cwd))
    except OSError:
        return []


def _v8f_skip_primer_path(rel_path):
    """Return True when a primer listing should omit this relative path."""
    rel = str(rel_path or "").replace("\\", "/").lstrip("./")
    if not rel:
        return True
    base = os.path.basename(rel)
    if base.startswith(".") or base in ("TASK.md", "tb_exec"):
        return True
    if rel == "tests" or rel.startswith("tests/"):
        return True
    return False


def build_workspace_primer(cwd, objective_text, lane, cfg):
    """Build the ``## Workspace (already read for you)`` block for the builder.

    Always includes the sentence that ``TASK.md`` repeats the task. Lane ``A``
    pastes named files, or non-test source files when the task names none, up
    to the primer caps. Any other lane appends only the top-level listing.

    Example: a one-file Lane A workspace returns the file text in a fenced block.
    """
    cfg = cfg or {}
    max_chars = int(cfg.get("v8f_primer_max_chars", 6000) or 6000)
    file_max = int(cfg.get("v8f_primer_file_max_chars", 4000) or 4000)
    lines = [
        "## Workspace (already read for you)",
        "`TASK.md` repeats the task statement above. Do not read it.",
    ]
    if not cwd or not os.path.isdir(cwd):
        return "\n".join(lines)

    lane_name = str(lane or "").strip().upper()
    if lane_name != "A":
        try:
            names = sorted(os.listdir(cwd))
        except OSError:
            names = []
        shown = []
        for name in names:
            if name.startswith("."):
                continue
            full = os.path.join(cwd, name)
            label = name + "/" if os.path.isdir(full) else name
            shown.append(label)
            if len(shown) >= 40:
                break
        if shown:
            lines.append("Top-level listing:")
            for label in shown:
                lines.append("- %s" % label)
        return "\n".join(lines)

    tracked = _v8f_list_tracked_files(cwd)
    named = task_named_paths(objective_text, cwd)
    chosen = []
    if named:
        for rel in named:
            if not _v8f_skip_primer_path(rel):
                chosen.append(rel)
    else:
        for rel in tracked:
            if _v8f_skip_primer_path(rel):
                continue
            _stem, ext = os.path.splitext(rel)
            if ext.lower() in SOURCE_EXTENSIONS:
                chosen.append(rel)

    body = "\n".join(lines)
    for rel in chosen:
        abs_path = os.path.join(cwd, rel)
        if not os.path.isfile(abs_path):
            continue
        try:
            with open(abs_path, "r", encoding="utf-8", errors="replace") as handle:
                text = handle.read()
        except OSError:
            continue
        n_lines = text.count("\n") + (0 if text.endswith("\n") or not text else 1)
        header = "### %s (%d lines)" % (rel, n_lines)
        if len(text) <= file_max:
            piece = "%s\n```\n%s\n```" % (header, text.rstrip("\n"))
        else:
            symbols, _imports = extract_code_outline(text, rel)
            piece = "%s\n%s" % (header, format_symbol_outline(symbols))
        candidate = body + "\n\n" + piece
        if len(candidate) > max_chars and body != "\n".join(lines):
            break
        body = candidate
        if len(body) > max_chars:
            break
    return body


def _should_run_scout_prelocalization(env_info, is_mutating, config):
    """Return True when a mutating task targets a multi-file repository (>25 files)."""
    if not is_mutating:
        return False
    cfg = config or {}
    if not bool(cfg.get("enable_scout_prelocalization", True)):
        return False
    min_files = int(cfg.get("scout_preloc_min_files", 25))
    tracked = int((env_info or {}).get("tracked_file_count") or 0)
    return tracked > min_files


def _probe_container_readiness(cwd, timeout_s=15):
    """Run one bounded ``./tb_exec`` container readiness check before dispatching on Lane T."""
    tb_path = os.path.join(cwd, "tb_exec") if cwd else ""
    if not tb_path or not os.path.isfile(tb_path):
        return {"ok": False, "output": "tb_exec not found"}
    rc, output = _run_readonly_check_cmd(
        cwd,
        [tb_path, "pwd && ls -la"],
        use_shell=False,
        timeout_s=int(timeout_s or 15),
    )
    return {
        "ok": rc == 0,
        "exit_code": rc,
        "output": str(output or "").strip()[:1200],
    }


def _v8f_parse_read_slice_target(target):
    """Return ``(path, start, end)`` parsed from a ledger ``target`` string.

    ``read_slice`` stores the path in ``target``. A range, when present, looks
    like ``path:start-end`` or ``path:start``. Missing range fields are ``None``.
    """
    raw = str(target or "").strip()
    if not raw:
        return "", None, None
    match = re.match(r"^(.+?):(\d+)(?:-(\d+))?$", raw)
    if match:
        end = match.group(3) or match.group(2)
        return match.group(1), match.group(2), end
    return raw, None, None


def _extract_structured_scout_map(scout_out, cwd, max_pointers=8, config=None):
    """Extract verified structured spans, ``path[:start-end]`` pointers, and test command from Scout.

    When ``enable_v8f_ledger_handoff`` is on, successful ``read_slice`` ledger
    entries fill any remaining pointer slots. Those ledger-only pointers are
    also returned as ``ledger_pointers``.
    """
    if not isinstance(scout_out, dict) or not cwd:
        return {"spans": [], "pointers": [], "test_command": "", "ledger_pointers": []}
    root_real = os.path.realpath(os.path.abspath(cwd))
    verdict = scout_out.get("verdict") or {}

    def _valid_rel_file(raw_rel):
        rel = normalize_rel_or_workspace_path(raw_rel, cwd=cwd)
        if not rel or rel.startswith((".hotfix", ".tfc", ".git", "tmp/", "/tmp/")):
            return ""
        cand_real = os.path.realpath(os.path.join(root_real, rel))
        if cand_real.startswith(root_real + os.sep) and os.path.isfile(cand_real):
            return rel
        return ""

    spans = []
    pointers = []
    seen_ptrs = set()

    for sp in verdict.get("spans") or []:
        if not isinstance(sp, dict):
            continue
        rel = _valid_rel_file(sp.get("path"))
        if not rel:
            continue
        raw_lines = str(sp.get("lines") or sp.get("span") or "").strip()
        m_ln = re.match(r"^(\d+)(?:-(\d+))?$", raw_lines)
        formatted = rel
        norm_lines = ""
        if m_ln:
            norm_lines = ("%s-%s" % (m_ln.group(1), m_ln.group(2))) if m_ln.group(2) else m_ln.group(1)
            formatted = "%s:%s" % (rel, norm_lines)
        tag = str(sp.get("tag") or "target").strip().lower()
        if tag not in ("target", "caller", "export", "config", "test"):
            tag = "target"
        spans.append({
            "path": rel,
            "lines": norm_lines,
            "tag": tag,
            "reason": str(sp.get("reason") or "").strip()[:240],
        })
        if formatted not in seen_ptrs and len(pointers) < int(max_pointers):
            seen_ptrs.add(formatted)
            pointers.append(formatted)
        if len(spans) >= int(max_pointers):
            break

    raw_sources = list(verdict.get("evidence") or [])
    if verdict.get("summary"):
        raw_sources.append(str(verdict["summary"]))
    if scout_out.get("prose_reply"):
        raw_sources.append(str(scout_out["prose_reply"]))

    for chunk in raw_sources:
        for match in _SCOUT_SPAN_TOKEN_RE.finditer(str(chunk or "")):
            rel = _valid_rel_file(match.group(1))
            if not rel:
                continue
            start_s, end_s = match.group(2), match.group(3)
            formatted = rel
            norm_lines = ""
            if start_s and end_s:
                norm_lines = "%s-%s" % (start_s, end_s)
                formatted = "%s:%s" % (rel, norm_lines)
            elif start_s:
                norm_lines = start_s
                formatted = "%s:%s" % (rel, norm_lines)
            key = formatted if start_s else rel
            if key not in seen_ptrs and len(pointers) < int(max_pointers):
                seen_ptrs.add(key)
                pointers.append(formatted)
            if not any(s["path"] == rel for s in spans) and len(spans) < int(max_pointers):
                inferred_tag = "test" if ("test" in os.path.basename(rel).lower() or "/tests/" in ("/" + rel)) else "target"
                spans.append({
                    "path": rel,
                    "lines": norm_lines,
                    "tag": inferred_tag,
                    "reason": "",
                })
            if len(pointers) >= int(max_pointers) and len(spans) >= int(max_pointers):
                break

    test_cmd = str(verdict.get("test_command") or "").strip()
    if not test_cmd:
        for sp in spans:
            if sp.get("tag") == "test" and sp["path"].endswith(".py"):
                test_cmd = "pytest %s" % sp["path"]
                break

    ledger_pointers = []
    cfg = config if isinstance(config, dict) else {}
    if bool(cfg.get("enable_v8f_ledger_handoff", True)):
        ledger = list(scout_out.get("tool_ledger") or [])
        ledger.reverse()
        seen_ledger = set()
        for entry in ledger:
            if not isinstance(entry, dict):
                continue
            if str(entry.get("tool") or "") != "read_slice":
                continue
            if not entry.get("ok"):
                continue
            raw_path, start_s, end_s = _v8f_parse_read_slice_target(entry.get("target"))
            rel = _valid_rel_file(raw_path)
            if not rel:
                continue
            if start_s and end_s:
                formatted = "%s:%s-%s" % (rel, start_s, end_s)
            elif start_s:
                formatted = "%s:%s" % (rel, start_s)
            else:
                formatted = rel
            if formatted in seen_ledger:
                continue
            seen_ledger.add(formatted)
            already = formatted in seen_ptrs or rel in seen_ptrs
            if not already and len(pointers) < int(max_pointers):
                seen_ptrs.add(formatted)
                pointers.append(formatted)
                ledger_pointers.append(formatted)
            elif not already:
                ledger_pointers.append(formatted)

    return {
        "spans": spans[: int(max_pointers)],
        "pointers": pointers[: int(max_pointers)],
        "test_command": test_cmd,
        "ledger_pointers": ledger_pointers,
    }


def _extract_evidence_pointers_from_scout(scout_out, cwd, max_pointers=8):
    """Extract up to ``max_pointers`` verified ``rel/path[:start-end]`` spans from a Scout run."""
    return _extract_structured_scout_map(scout_out, cwd, max_pointers=max_pointers)["pointers"]


def _lease_pattern_for_workspace_path(rel_path):
    """Convert a workspace relative file/dir path into a narrow package lease glob."""
    clean = normalize_rel_or_workspace_path(rel_path).rstrip("/")
    if not clean or clean in ("*", "**", "**/*"):
        return ""
    parts = [p for p in clean.split("/") if p]
    if len(parts) <= 1:
        return clean
    if parts[0] in ("src", "lib", "packages", "apps", "services") and len(parts) >= 3:
        return "%s/%s/**" % (parts[0], parts[1])
    if len(parts) >= 3:
        return "%s/%s/**" % (parts[0], parts[1])
    return "%s/**" % parts[0]


_ENV_FAILURE_MARKERS = (
    "importerror",
    "modulenotfounderror",
    "no module named",
    "pluggy",
    "hookimplopts",
    "docutils",
    "pytest-xdist",
    "command not found",
)

_COSMETIC_DEVIATION_MARKERS = (
    "newline",
    "whitespace",
    "trailing space",
    "docstring",
    "comment only",
    "import order",
    "formatting",
    "pep8",
    "blank line",
    "style nit",
)

_NODE_CMD_PREFIXES = ("npx ", "npm ", "node ", "yarn ", "pnpm ")


def classify_tier1_env_blocked(defects):
    """Return True when Tier-1 text is a host toolchain failure, not a bad patch.

    The repair loop must not dispatch a debugger for these. The model cannot
    fix a missing ``pluggy`` or ``docutils`` install by editing the repository.
    """
    blob = " ".join(str(item or "") for item in (defects or [])).lower()
    if not blob.strip():
        return False
    for marker in _ENV_FAILURE_MARKERS:
        if marker in blob:
            return True
    return False


def split_spec_deviations(spec_devs):
    """Split critic notes into behavioral defects and cosmetic nits.

    Cosmetic notes stay visible but do not set ``has_behavioral_gap``, so the
    repair loop prefers a warm builder over a fresh debugger.
    """
    behavioral = []
    cosmetic = []
    for raw in spec_devs or []:
        text = str(raw or "").strip()
        if not text:
            continue
        lowered = text.lower()
        if any(marker in lowered for marker in _COSMETIC_DEVIATION_MARKERS):
            cosmetic.append(text)
        else:
            behavioral.append(text)
    return behavioral, cosmetic


def command_family(test_cmd):
    """Classify a scout test command as python, node, go, rust, or other."""
    lowered = str(test_cmd or "").strip().lower()
    if not lowered:
        return ""
    if lowered.startswith("pytest") or lowered.startswith("python ") or lowered.startswith("python3 "):
        return "python"
    for prefix in _NODE_CMD_PREFIXES:
        if lowered.startswith(prefix):
            return "node"
    if lowered.startswith("go "):
        return "go"
    if lowered.startswith("cargo "):
        return "rust"
    return "other"


def workspace_ecosystem(env_info, cwd=""):
    """Return python, node, mixed, or unknown from probe flags and marker files."""
    info = env_info or {}
    has_node = bool(info.get("has_package_json"))
    has_python = bool(info.get("has_pyproject"))
    if cwd:
        has_node = has_node or os.path.isfile(os.path.join(cwd, "package.json"))
        has_python = has_python or os.path.isfile(os.path.join(cwd, "pyproject.toml")) or os.path.isfile(os.path.join(cwd, "setup.py"))
    if has_node and has_python:
        return "mixed"
    if has_node:
        return "node"
    if has_python:
        return "python"
    named = str(info.get("primary_ecosystem") or "").strip()
    if named in ("node", "python", "mixed", "unknown"):
        return named
    return "unknown"


def host_can_execute_command(test_cmd, env_info, cwd=""):
    """Return False when a scout command must stay descriptive text.

    A JavaScript repository must not host-run ``pytest``. A Python repository
    with a container wrapper, an unbuilt native extension, or a known import
    error must not host-run ``pytest`` or ``python`` either.
    """
    info = env_info or {}
    family = command_family(test_cmd)
    ecosystem = workspace_ecosystem(info, cwd=cwd)
    if family in ("python", "node", "go", "rust") and ecosystem not in ("unknown", "mixed", family):
        return False
    if family == "python":
        if info.get("has_tb_exec") or info.get("has_unbuilt_native_ext") or info.get("host_import_error"):
            return False
    return True


def scout_map_grounded(scout_map, cwd):
    """Return True when at least one scout path exists on disk.

    A map that names only invented files is not evidence. The builder then
    receives a full lease and descriptive checks, never an executable command
    copied from that map.
    """
    if not cwd:
        return False
    paths = []
    for span in list((scout_map or {}).get("spans") or []):
        rel = str((span or {}).get("path") or "").split(":", 1)[0].strip()
        if rel:
            paths.append(rel)
    for pointer in list((scout_map or {}).get("pointers") or []):
        rel = str(pointer or "").split(":", 1)[0].strip()
        if rel:
            paths.append(rel)
    if not paths:
        return False
    for rel in paths:
        if os.path.isfile(os.path.join(cwd, rel)):
            return True
    return False


def _acceptance_checks_for_scout_command(test_cmd, env_info, cwd, grounded):
    """Promote a scout command to an executable check only when it is trustworthy.

    Ungrounded maps and language mismatches become a descriptive sentence so
    Tier-1 never host-executes them.
    """
    checks = []
    recipe = ""
    command = str(test_cmd or "").strip()
    if not command:
        checks.append("Verify all user requirements and paired callers before finishing.")
        return checks, recipe, False
    executable = False
    if grounded and host_can_execute_command(command, env_info, cwd=cwd):
        lowered = command.lower()
        dangerous = any(tok in lowered for tok in ("rm ", "git ", "pip ", "npm install"))
        prefixed = any(lowered.startswith(pfx) for pfx in _EXECUTABLE_CHECK_PREFIXES)
        if prefixed and not dangerous:
            checks.append(command)
            recipe = verify_recipe_from_test_command(command)
            executable = True
        else:
            checks.append("Run targeted reproduction/verification check: `%s`." % command)
    else:
        checks.append("Review the suggested check (do not treat it as a host command): `%s`." % command)
    checks.append("Verify all user requirements and paired callers before finishing.")
    return checks, recipe, executable


def _derive_builder_lease_from_scout_map(scout_map, cwd, env_info=None, advisory=False):
    """Derive narrowed ``allowed_paths``, ``acceptance_checks``, and ``non_goals`` from Scout's map.

    An ungrounded map (no span path exists on disk) falls back to a full lease
    and never copies ``test_command`` into an executable acceptance check.

    ``advisory`` (V8A) words the non-goal as advice instead of a lock, because the caller
    replaces the narrowed lease with a whole-workspace one (``apply_advisory_lease``).
    """
    spans = list((scout_map or {}).get("spans") or [])
    pointers = list((scout_map or {}).get("pointers") or [])
    test_cmd = str((scout_map or {}).get("test_command") or "").strip()

    edit_spans = [s for s in spans if s.get("tag") in ("target", "caller", "export", "config")]
    source_paths = [s["path"] for s in edit_spans]
    if not source_paths:
        for p in pointers:
            rel_only = p.split(":", 1)[0]
            base_low = os.path.basename(rel_only).lower()
            if not base_low.startswith("test_") and not base_low.endswith("_test.py") and "/tests/" not in ("/" + rel_only):
                source_paths.append(rel_only)

    allowed = []
    for rel_p in source_paths:
        pat = _lease_pattern_for_workspace_path(rel_p)
        if pat and pat not in allowed:
            allowed.append(pat)
        parent_dir = os.path.dirname(rel_p)
        if parent_dir:
            init_rel = os.path.join(parent_dir, "__init__.py").replace("\\", "/")
            if cwd and os.path.isfile(os.path.join(cwd, init_rel)):
                init_pat = _lease_pattern_for_workspace_path(init_rel)
                if init_pat and init_pat not in allowed:
                    allowed.append(init_pat)

    grounded = scout_map_grounded(scout_map, cwd)
    checks, recipe, _executable = _acceptance_checks_for_scout_command(
        test_cmd,
        env_info,
        cwd,
        grounded,
    )

    if not grounded or not allowed:
        return {
            "allowed_paths": ["**"],
            "narrowed": False,
            "grounded": grounded,
            "acceptance_checks": checks,
            "non_goals": [],
            "verify_recipe": "" if not grounded else recipe,
        }

    if advisory:
        non_goals = [
            "Prefer 0 extra scouts, never more than 2 scouts and 1 debugger. Keep the diff to the lines the task requires."
        ]
    else:
        non_goals = [
            "Stay within `allowed_paths` (%s); if an out-of-lease file requires editing, report its exact path in `uncertainties` (or delegate one `scout` to confirm) so the Strategist can widen the lease. Prefer 0 extra scouts inside a valid lease, never more than 2 scouts and 1 debugger. Keep the diff to the lines the failure requires."
            % ", ".join(allowed)
        ]
    return {
        "allowed_paths": allowed,
        "narrowed": True,
        "grounded": True,
        "acceptance_checks": checks,
        "non_goals": non_goals,
        "verify_recipe": recipe,
    }


def _detect_disjoint_lane_c_clusters(scout_map, config=None):
    """Return >=2 strictly disjoint cluster specs when Scout identifies independent top-level subsystems."""
    if not bool((config or {}).get("enable_lane_c_multi_contract", True)):
        return []
    spans = list((scout_map or {}).get("spans") or [])
    if len(spans) < 2:
        return []
    # Coupled caller/export maps belong in a single coherent Builder lease (Lane B), not split contracts.
    if any(s.get("tag") in ("caller", "export") for s in spans):
        return []
    target_spans = [s for s in spans if s.get("tag") == "target" and "/" in s.get("path", "")]
    if len(target_spans) < 2:
        return []
    clusters = {}
    for sp in target_spans:
        pat = _lease_pattern_for_workspace_path(sp["path"])
        if not pat or "/" not in pat:
            return []
        bucket = clusters.setdefault(pat, {"allowed_paths": [pat], "pointers": [], "reasons": []})
        ptr = ("%s:%s" % (sp["path"], sp["lines"])) if sp.get("lines") else sp["path"]
        if ptr not in bucket["pointers"]:
            bucket["pointers"].append(ptr)
        if sp.get("reason") and sp["reason"] not in bucket["reasons"]:
            bucket["reasons"].append(sp["reason"])
    if len(clusters) < 2 or len(clusters) > 3:
        return []
    from hotfix_harness.graph.worktree import paths_are_strictly_disjoint

    disjoint_ok, _ = paths_are_strictly_disjoint([c["allowed_paths"] for c in clusters.values()])
    if not disjoint_ok:
        return []
    return list(clusters.values())


def _extract_lease_widening_candidates(run_out, current_allowed_paths, cwd):
    """Identify justified out-of-lease workspace paths from ``LEASE_DENIED`` or ``uncertainties``."""
    if not isinstance(run_out, dict) or not cwd:
        return []
    allowed = list(current_allowed_paths or [])
    if not allowed or "*" in allowed or "**" in allowed or "**/*" in allowed:
        return []

    root_real = os.path.realpath(os.path.abspath(cwd))
    raw_candidates = list(run_out.get("lease_denied_paths") or [])
    verdict = run_out.get("verdict") or {}
    if verdict.get("status") in ("blocked", "partial") or verdict.get("uncertainties"):
        scan_blobs = list(verdict.get("uncertainties") or [])
        if verdict.get("recommended_next"):
            scan_blobs.append(str(verdict["recommended_next"]))
        if verdict.get("status") in ("blocked", "partial") and verdict.get("summary"):
            scan_blobs.append(str(verdict["summary"]))
        for blob in scan_blobs:
            for match in _SCOUT_SPAN_TOKEN_RE.finditer(str(blob or "")):
                raw_candidates.append(match.group(1))

    extra_patterns = []
    for cand in raw_candidates:
        rel = normalize_rel_or_workspace_path(cand, cwd=cwd)
        if not rel or rel.startswith((".hotfix", ".tfc", ".git", "tmp/", "/tmp/")):
            continue
        abs_real = os.path.realpath(os.path.join(root_real, rel))
        if not (abs_real.startswith(root_real + os.sep) and os.path.exists(abs_real)):
            continue
        try:
            check_path_lease(rel, allowed, cwd=cwd, config={"enforce_hard_path_lease": True})
            # Already inside lease.
            continue
        except ToolError:
            pass
        pat = _lease_pattern_for_workspace_path(rel)
        if pat and pat not in allowed and pat not in extra_patterns:
            extra_patterns.append(pat)
    return extra_patterns


class StrategistSession:
    """Persistent ``Hop 0`` Thin Strategist session with Fast-Path + Tiered Verification."""

    def __init__(
        self,
        cwd,
        llm_builder,
        config=None,
        session_id="default",
        dm=None,
        embed_model=None,
        mcp_servers=None,
        capability_gate=None,
        worktree_manager=None,
        home_dir=None,
        trusted=False,
        emit_event=None,
        cancel_event=None,
        stream_events=False,
        team_config=None,
        hermetic_team=False,
    ):
        self.cwd = os.path.abspath(cwd)
        self.config = dict(DEFAULT_CONFIG)
        if config:
            self.config.update(config)
        self.team_config = dict(team_config) if isinstance(team_config, dict) else None
        self.hermetic_team = bool(hermetic_team)
        # Zone 2 note about Cursor / Claude Code customizations not yet imported (None: not computed).
        self._external_import_hint = None
        if self.team_config is not None:
            from hotfix_harness.team import apply_team_to_runtime_config

            self.config = apply_team_to_runtime_config(self.config, self.team_config)

        # V4c Slice D: one token ledger shared by every agent of an enforced trial (see
        # ``tfc.config.trial_tokens_used``). Interactive sessions never get one.
        if eval_enforced(self.config) and "trial_token_ledger" not in self.config:
            self.config["trial_token_ledger"] = {"total": 0}
        # V7c C2: one search memo shared by every agent of a turn, in both profiles. The
        # gateway and each agent take shallow copies of this config, so the dict is created
        # once here and cleared (never replaced) at each turn start to keep it shared.
        if not isinstance(self.config.get("turn_search_memo"), dict):
            self.config["turn_search_memo"] = {}
        self.llm_builder = llm_builder
        self.session_id = str(session_id)
        self.dm = dm

        # Merge inline team MCP specs (hermetically if hermetic_team=True).
        team_mcp = []
        if self.team_config and isinstance(self.team_config.get("mcp_servers"), dict):
            for sname, sspec in sorted(self.team_config["mcp_servers"].items()):
                if isinstance(sspec, dict):
                    entry = dict(sspec)
                    entry["name"] = sname
                    team_mcp.append(entry)
        self.mcp_servers = list(team_mcp) if self.hermetic_team else (list(team_mcp) + list(mcp_servers or []))

        self.capability_gate = capability_gate
        self.worktree_manager = worktree_manager or WorktreeManager(cwd=self.cwd)
        self.home_dir = home_dir
        self.trusted = bool(trusted)
        # The runtime builder closes over a holder. Point it at this session's
        # config (the copy above, after any team overlay) and at this home, so
        # set_model changes the next call and key checks use the same home the
        # picker uses. The model chip reads this same config dict. A test's
        # fake builder has no holder and is left unchanged.
        from hotfix_harness.llm_factory import bind_config_holder

        bind_config_holder(self.llm_builder, self.config, home_dir=self.home_dir, cwd=self.cwd)
        self.emit_event = emit_event
        self.cancel_event = cancel_event
        self.stream_events = bool(stream_events)
        # What the attached interface can actually show, declared by the client through
        # ``SessionEngine.declare_client_capabilities``. Empty by default, so a REPL, an RPC
        # client, or an older interface is never offered a tool whose output it cannot draw
        # (today only ``"next_steps"``, the chips behind ``suggest_next_steps``).
        self.client_capabilities = set()
        self._steering_lock = threading.Lock()
        self._steering_queue = []

        orch_cfg = (self.team_config.get("orchestrator") or {}) if self.team_config else {}
        self.routing = dict(
            {
                "enable_fast_path": bool(self.config.get("enable_fast_path", True)),
                "readonly_role": "scout",
                "mutating_role": "builder",
                "verifier_role": "verifier",
                "repair_role": "debugger",
                "require_fresh_verifier_gate": bool(self.config.get("require_fresh_verifier_gate", True)),
            },
            **(orch_cfg.get("routing") or {}),
        )
        self._inline_rules = (self.team_config.get("rules") or []) if self.team_config else None
        self._inline_skills = (self.team_config.get("skills") or []) if self.team_config else None

        tfc_dir = project_tfc_dir(self.cwd)
        os.makedirs(tfc_dir, exist_ok=True)
        self.calibrator = TokenCalibrator()
        # Debounce index.json writes during specialist loops; flushed at specialist and turn boundaries.
        self.artifact_store = ArtifactStore(tfc_dir, auto_flush=False)
        self.vector_index = VectorIndex(
            embed_client=embed_model,
            cache_dir=os.path.join(tfc_dir, "index"),
        )
        self.work_graph = WorkGraph(cwd=self.cwd, emit_event=self.emit_event)
        bare_flag = bool(self.config.get("bare"))
        self.agent_registry = AgentRegistry(
            cwd=self.cwd,
            home_dir=self.home_dir,
            trusted=self.trusted,
            bare=bare_flag,
            team_agents=(self.team_config.get("agents") if self.team_config else None),
            hermetic=self.hermetic_team,
        )
        self.policy_engine = PolicyEngine(
            cwd=self.cwd,
            home_dir=self.home_dir,
            trusted=self.trusted,
            bare=bare_flag,
            inline_policy=(self.team_config.get("policy") if self.team_config else None),
            hermetic=self.hermetic_team,
        )
        self.hook_bus = HookBus(
            cwd=self.cwd,
            home_dir=self.home_dir,
            trusted=self.trusted,
            bare=bare_flag,
            inline_hooks=(self.team_config.get("hooks") if self.team_config else None),
            hermetic=self.hermetic_team,
        )
        self.capability_manager = CapabilityManager(
            cwd=self.cwd,
            home_dir=self.home_dir,
            trusted=self.trusted,
            config=self.config,
        )
        from hotfix_harness.tools.mcp_router import MCPConnectionManager

        self.mcp_manager = MCPConnectionManager(
            specs=self.mcp_servers,
            home_dir=self.home_dir,
            timeout=int(self.config.get("mcp_handshake_timeout_seconds") or 10),
        )
        self.gateway = AdmissionGateway(
            cwd=self.cwd,
            config=self.config,
            llm_builder=self.llm_builder,
            artifact_store=self.artifact_store,
            vector_index=self.vector_index,
            work_graph=self.work_graph,
            session_id=self.session_id,
            mcp_servers=self.mcp_servers,
            home_dir=self.home_dir,
            trusted=self.trusted,
            calibrator=self.calibrator,
            emit_event=self.emit_event,
            cancel_event=self.cancel_event,
            stream_events=self.stream_events,
            agent_registry=self.agent_registry,
            policy_engine=self.policy_engine,
            hook_bus=self.hook_bus,
            team_config=self.team_config,
            hermetic_team=self.hermetic_team,
            worktree_manager=self.worktree_manager,
            mcp_manager=self.mcp_manager,
        )
        self.hook_bus.emit("session_start", {"cwd": self.cwd, "session_id": self.session_id})
        self.memory = MEMORY()
        self.strategist_epochs_dir = os.path.join(tfc_dir, "epochs", self.session_id, "strategist")
        self.strategist_stats = {
            "calls": 0,
            "prompt_tokens": 0,
            "completion_tokens": 0,
            "cached_tokens": 0,
            "peak_tokens": 0,
            "cost_usd": 0.0,
        }
        self._last_tools = []
        self._last_execution_route = "hop0"
        self._last_verifier_tier = "none"

        # V4b conversation state. ``profile`` picks the turn loop (see run_turn); ``mode``
        # is the person's live instruction (ask / agent / auto), enforced through the
        # shared policy engine so it binds every hop, not just the Strategist's prompt.
        self.profile = resolve_profile(self.config)
        self.mode = None
        self.language = None
        self._pending_mode_transition = None
        self.set_mode(self.config.get("session_mode") or DEFAULT_MODE)
        if self.profile == "interactive" and self.mcp_servers:
            self.mcp_manager.connect_all(background=True)

    def set_mode(self, mode):
        """Switch the session mode and update the shared policy overlay.

        In the interactive profile, guarded modes (``thinker`` and ``planner``) install a
        policy overlay that denies mutating tools on every hop; the other modes clear it.
        When switching mid-conversation after messages already exist, a pending transition
        is recorded so the next turn injects a one-shot mode-switch control record.
        """
        prev_mode = self.mode
        name = normalize_mode(mode, profile=self.profile)
        spec = get_mode_spec(name)
        if self.profile == "interactive":
            if spec["guard"] in ("read_only", "plan_only"):
                denied = list(MUTATING_TOOLS)
            else:
                denied = []
        else:
            denied = mode_denied_tools(name, profile=self.profile)
        self.mode = name
        self.policy_engine.set_mode_overlay(name, denied)
        if (
            self.profile == "interactive"
            and prev_mode is not None
            and name != prev_mode
            and len(self.memory.get_msgs()) > 0
        ):
            origin = self._pending_mode_transition or prev_mode
            if origin == name:
                self._pending_mode_transition = None
            else:
                self._pending_mode_transition = origin
        return name

    def reset_conversation(self, session_id, memory=None, mode=None):
        """Start (or adopt) a conversation on this session without rebuilding its wiring.

        Replaces the Strategist memory (a fresh ``MEMORY()`` when ``memory`` is None),
        clears per-conversation specialist runs, points the epoch archive at the new
        ``session_id``, and applies ``mode`` when given. The workspace, policy, hooks,
        registry, and artifact store are shared across conversations in one process.
        """
        self.session_id = str(session_id)
        tfc_dir = project_tfc_dir(self.cwd)
        self.gateway.session_id = self.session_id
        self.gateway.traces_dir = os.path.join(tfc_dir, "traces", self.session_id)
        self.gateway.epochs_dir = os.path.join(tfc_dir, "epochs", self.session_id)
        os.makedirs(self.gateway.traces_dir, exist_ok=True)
        os.makedirs(self.gateway.epochs_dir, exist_ok=True)
        self.memory = memory if memory is not None else MEMORY()
        self.gateway.completed_runs.clear()
        self.strategist_epochs_dir = os.path.join(tfc_dir, "epochs", self.session_id, "strategist")
        if mode:
            self.set_mode(mode)
        self._pending_mode_transition = None

    def set_event_emitter(self, emit_fn, stream_events=True):
        """Bind ``emit_fn`` across Strategist, AdmissionGateway, and WorkGraph."""
        self.emit_event = emit_fn
        self.stream_events = bool(stream_events)
        self.gateway.emit_event = emit_fn
        self.gateway.stream_events = bool(stream_events)
        self.work_graph.emit_event = emit_fn

    def _architect_lock_enabled(self):
        """Return True when the V7c Part D experiment can run in this session.

        Needs the flag (``enable_architect_locked_parallel_builders``, default off), an
        architect in the registry, and a worktree manager, because the parallel builders
        each get their own git worktree.
        """
        return bool(
            self.config.get("enable_architect_locked_parallel_builders", False)
            and self.agent_registry.has("architect")
            and self.worktree_manager is not None
        )

    def _run_architect_lock(self, task_id, objective_text, clusters):
        """Run one architect to lock the interface shared by ``clusters``; return the lock text.

        The architect edits no source. It reads the cluster pointers, decides the plain-data
        shapes, signatures, and file ownership the builders must agree on, and may persist
        them with ``write_contract``. Its summary and locked decisions become every cluster
        builder's ``locked_contracts``. An empty string (architect failed or said nothing)
        tells the caller to fall back to the sequential V7A order.
        """
        pointers = []
        cluster_lines = []
        for idx, clust in enumerate(clusters, start=1):
            pointers.extend(clust["pointers"])
            cluster_lines.append("- cluster %d owns %s" % (idx, ", ".join(clust["allowed_paths"])))
        lock_out = self.gateway.run_ephemeral_specialist(
            {
                "task_id": "%s_lock" % task_id,
                "role": "architect",
                "objective": (
                    "%s\n\n## Interface lock\nParallel builders will each change one cluster at the "
                    "same time:\n%s\nDo not edit source files. Name every function, signature, data "
                    "shape, and constant the clusters share, and who owns each file, so the builders "
                    "cannot disagree. Keep it short." % (objective_text, "\n".join(cluster_lines))
                ),
                "evidence_pointers": pointers[:8],
                "allowed_paths": [],
                "acceptance_checks": ["The lock names every shared symbol and its owner."],
            },
            parent_hop=0,
            parent_role="strategist",
            parent_task_id="root",
        )
        verdict = lock_out.get("verdict") or {}
        parts = [str(verdict.get("summary") or "").strip()]
        parts.extend(str(item) for item in verdict.get("locked_micro_decisions") or [])
        lock_text = "\n".join(part for part in parts if part)[:2400]
        self.gateway._emit({
            "type": "hotfix_architect_lock",
            "task_id": task_id,
            "status": verdict.get("status"),
            "locked": bool(lock_text),
        })
        return lock_text

    def build_strategist_tools(self):
        """Construct the Strategist's toolset (strictly 5 control tools when ``force_strategist_delegation``)."""
        if not self.config.get("force_strategist_delegation", True):
            runtime_ctx = {
                "cwd": self.cwd,
                "run_id": "monolithic",
                "role": "builder",
                "hop": 0,
                "config": self.config,
                "allowed_paths": ["**"],
                "exclude_paths": self.gateway.session_exclude_roots,
                "artifact_store": self.artifact_store,
                "vector_index": self.vector_index,
                "mutated_paths": [],
                "contracts_written": [],
                "file_originals": {},
                "calibrator": self.calibrator,
                "cancel": self.cancel_event,
                "on_file_read": make_rule_injector(
                    self.cwd,
                    home_dir=self.home_dir,
                    bare=bool(self.config.get("bare")),
                    trusted=self.trusted,
                    inline_rules=self._inline_rules,
                    hermetic=self.hermetic_team,
                ),
            }
            return build_monolithic_workspace_tools(runtime_ctx, mcp_servers=self.mcp_servers)

        def _delegate_task(assignments, concurrency="auto", verified_workflow=False, waves=None):
            raw_items = assignments if isinstance(assignments, list) else [assignments]
            items = [
                {"objective": item} if isinstance(item, str) else item
                for item in raw_items
            ]

            # Read-only modes (ask, plan): refuse mutating roles up front. The policy overlay
            # would deny their edit tools anyway; refusing here keeps the cost at zero and
            # the reason legible. The leading ``[MODE_READ_ONLY]`` tag is stable and machine
            # readable so the model can name the one action that clears it instead of
            # inventing an approval ritual; the sentence after it is for the person.
            if is_read_only_mode(self.mode):
                blocked = []
                for item in items:
                    role_name = str((item or {}).get("role") or "") if isinstance(item, dict) else ""
                    if role_name and self.agent_registry.has(role_name) and self.agent_registry.is_mutating(role_name):
                        blocked.append(role_name)
                if blocked:
                    return (
                        "Error [MODE_READ_ONLY]: The session is in %s mode, so mutating specialists (%s) "
                        "cannot run and no file may change. Tell the person what you would change and that "
                        "switching to Coder or Executor mode is the one action that clears this. ask_user does not "
                        "grant it." % (self.mode, ", ".join(sorted(set(blocked))))
                    )

            # Interactive profile: the harness attaches the recent conversation to every
            # contract (after the verbatim-task block, which must stay first).
            brief = ""
            if self.profile == "interactive":
                brief = build_conversation_brief(
                    self.memory,
                    max_chars=int(self.config.get("conversation_brief_chars") or 4000),
                )

            user_task = getattr(self, "_turn_user_task", "")
            enriched_items = [
                with_conversation_brief(with_verbatim_task(item, user_task), brief) if brief else with_verbatim_task(item, user_task)
                for item in items
            ]
            if verified_workflow:
                outcomes = run_verified_multi_contract_workflow(
                    self.gateway,
                    enriched_items,
                    concurrency=concurrency,
                    user_task=user_task,
                    turn_start_monotonic=getattr(self, "_turn_start_monotonic", None),
                    verifier_role=self.routing.get("verifier_role"),
                    repair_role=self.routing.get("repair_role"),
                )
                return "\n\n".join(o["quarantined_text"] for o in outcomes)

            if concurrency == "worktree_parallel" and self.worktree_manager is not None:
                outcomes = self.worktree_manager.run_parallel_builders(
                    gateway=self.gateway,
                    raw_contracts=enriched_items,
                )
                return "\n\n".join(o["quarantined_text"] for o in outcomes)

            outcomes = self.gateway.dispatch_contracts(
                raw_contracts=enriched_items,
                parent_hop=0,
                parent_role="strategist",
                parent_task_id="root",
                concurrency=concurrency,
                waves=waves,
            )
            return "\n\n".join(o["quarantined_text"] for o in outcomes)

        def _update_work_graph(tasks, spec_items=None):
            self.work_graph.upsert_tasks(tasks=tasks, spec_items=spec_items)
            return "Updated work_graph.json:\n" + self.work_graph.format_dag_summary()

        def _inspect_artifact_meta(target_id_or_path):
            """Return bounded metadata or snipped message/verdict summaries (never raw source files)."""
            key = str(target_id_or_path or "").strip()
            if key.lower() in ("harness", "extensions", "introspect", "self"):
                return json.dumps(self.introspect_extensions(), indent=2, sort_keys=True)
            meta = self.artifact_store.get_meta(key)
            if meta is not None:
                kind = meta.get("kind")
                if kind == "verdict_overflow":
                    try:
                        raw_v = json.loads(self.artifact_store.get_text(key))
                        compact_v = {
                            "artifact_id": key,
                            "status": raw_v.get("status"),
                            "summary": str(raw_v.get("summary") or "")[:1800],
                            "evidence": [str(e)[:380] for e in (raw_v.get("evidence") or [])[:8]],
                            "uncertainties": [str(u)[:260] for u in (raw_v.get("uncertainties") or [])[:4]],
                            "recommended_next": str(raw_v.get("recommended_next") or "")[:300],
                        }
                        return redact_object(json.dumps(compact_v, indent=2, sort_keys=True)[:3800])
                    except Exception:
                        pass
                if kind == "message_archive":
                    try:
                        archived_txt = self.artifact_store.get_text(key)
                        return redact_text(
                            "[Archived Strategist Message %s | %d lines]\n%s"
                            % (key, meta.get("line_count") or 0, archived_txt[:2400])
                        )
                    except Exception:
                        pass
                summary = {
                    "artifact_id": meta.get("artifact_id"),
                    "kind": kind,
                    "byte_size": meta.get("byte_size"),
                    "line_count": meta.get("line_count"),
                    "summary": str(meta.get("summary") or "")[:600],
                }
                return json.dumps(summary, indent=2, sort_keys=True)[:1400]

            rel = normalize_rel_or_workspace_path(key, cwd=self.cwd)
            abs_p = os.path.abspath(os.path.join(self.cwd, rel))
            if not (abs_p == self.cwd or abs_p.startswith(self.cwd + os.sep)) or not os.path.isfile(abs_p):
                return "Error: Unknown artifact ID or workspace file %r." % key
            try:
                with open(abs_p, "r", encoding="utf-8", errors="replace") as handle:
                    src = handle.read()
            except OSError as exc:
                return "Error inspecting metadata: %s" % exc
            symbols, _ = extract_code_outline(src, rel)
            outline_lines = ["  L%d-%d: %s %s" % (s["start_line"], s["end_line"], s["kind"], s["name"]) for s in symbols[:25]]
            out = (
                "File Metadata: %s (%d bytes, %d lines)\nStructural Outline (delegate to 'scout' for raw code):\n%s"
                % (rel, len(src.encode("utf-8")), len(src.splitlines()), "\n".join(outline_lines) or "(no top-level symbols)")
            )
            return out[:1400]

        def _suspend_for_answer(question, choices=None, extra=None):
            """Suspend memory on a question and emit the answerable ``extension_ui_request``.

            ``extra`` (a dict) is merged into both the suspension's pending schema and the
            event, which is how a plan approval carries ``kind`` and ``plan_path``.
            The question and the choices are speech, so a banned spelling never reaches
            the card. A derivative such as ``honestly`` is caught with the base spelling.
            """
            if self.profile == "interactive":
                question = scrub(question)
                if choices:
                    choices = [scrub(choice) for choice in choices]
            schema = {"choices": list(choices)} if choices else {"type": "string"}
            schema.update(extra or {})
            self.memory.suspend(reason=question, pending=schema)
            # V4b: the request carries the suspension id so a client can answer it with
            # ``extension_ui_response {id, value}`` (Pi's dialog protocol requires an id).
            suspension = self.memory.get_suspension() or {}
            if callable(self.emit_event):
                event = {
                    "type": "extension_ui_request",
                    "id": suspension.get("id") or "",
                    "method": "select" if choices else "input",
                    "title": question,
                    "options": list(choices or []),
                }
                event.update(extra or {})
                self.emit_event(event)

        def _clean_question_text(text):
            """Return ``text`` with stray over-escaped quotes collapsed to a plain quote.

            Small models sometimes double-escape the quotes in a question, so the person
            reads ``Which name should change: \\"add\\"`` on the card. Only the escape
            sequence is rewritten; every other character, including intentional
            backslashes elsewhere, survives unchanged.
            """
            return str(text or "").replace('\\"', '"')

        def _ask_user(question, choices=None):
            q = _clean_question_text(str(question or "Clarification needed.").strip())
            cleaned_choices = None
            if isinstance(choices, list):
                cleaned_choices = [_clean_question_text(choice) for choice in choices]
            _suspend_for_answer(q, cleaned_choices)
            return "Session suspended awaiting user answer: %s" % q

        def _propose_plan(
            title,
            overview="",
            steps=None,
            risks="",
            decisions="",
            assumptions="",
            acceptance="",
        ):
            # Plan mode's deliverable: a Markdown plan under .hotfix/plans/, shown to the
            # person, then an approval question. "Build this plan" is handled by
            # SessionEngine, which switches to executor mode before the answering turn starts.
            markdown = render_plan_markdown(
                title,
                overview,
                steps or [],
                risks=risks,
                decisions=decisions,
                assumptions=assumptions,
                acceptance=acceptance,
            )
            plans_dir = os.path.join(project_hotfix_dir(self.cwd), "plans")
            os.makedirs(plans_dir, exist_ok=True)
            prefix = "%s-" % self.session_id
            existing = [n for n in os.listdir(plans_dir) if n.startswith(prefix) and n.endswith(".md")]
            plan_name = "%s%d.md" % (prefix, len(existing) + 1)
            # Write through the resolved plans directory, never through ``self.cwd``: for a
            # home launch ``<home>/.hotfix`` IS the Hotfix home, so a plan joined onto the
            # working directory would land at the home root the Version Forge protects.
            abs_path = os.path.join(plans_dir, plan_name)
            # The displayed path must name where the file actually is, so a home launch
            # reports the absolute scratch path instead of an invented ``.hotfix/`` relative
            # to a folder that is not a project.
            rel_path = (
                abs_path
                if (is_unscoped_home_cwd(self.cwd) or not is_writable_workspace(self.cwd))
                else os.path.join(".hotfix", "plans", plan_name)
            )
            with open(abs_path, "w", encoding="utf-8") as handle:
                handle.write(markdown)
            # The legacy mirror is only written where the workspace can actually hold it.
            # For a home launch or a read-only directory there is no project tree, so the
            # mirror is skipped rather than joined onto a path that cannot be created.
            if is_writable_workspace(self.cwd) and not is_unscoped_home_cwd(self.cwd):
                legacy_dir = os.path.join(project_legacy_tfc_dir(self.cwd), "plans")
                os.makedirs(legacy_dir, exist_ok=True)
                with open(os.path.join(legacy_dir, plan_name), "w", encoding="utf-8") as handle:
                    handle.write(markdown)

            plan_title = str(title or "").strip() or "Untitled plan"
            # The plan file and the card are what the person reads.
            if self.profile == "interactive":
                markdown = scrub(markdown)
                plan_title = scrub(plan_title)
            if callable(self.emit_event):
                plan_ev = {
                    "type": "hotfix_plan",
                    "path": rel_path,
                    "title": plan_title,
                    "markdown": markdown,
                    # The legacy mirror exists only in a writable project tree; the flag
                    # says so instead of claiming a file that was never written.
                    "_mirrored_legacy": bool(
                        is_writable_workspace(self.cwd) and not is_unscoped_home_cwd(self.cwd)
                    ),
                }
                self.emit_event(plan_ev)
                legacy_ev = {
                    "type": "tfc_plan",
                    "path": rel_path,
                    "title": plan_title,
                    "markdown": markdown,
                    "_legacy_alias": True,
                }
                self.emit_event(legacy_ev)
            question = "Plan ready: %s (saved to %s). Build it, or keep planning?" % (plan_title, rel_path)
            _suspend_for_answer(
                question,
                [PLAN_BUILD_CHOICE, PLAN_REVISE_CHOICE],
                extra={"kind": PLAN_APPROVAL_KIND, "plan_path": rel_path},
            )
            return (
                "Plan saved to %s and shown to the person, who will answer '%s' or '%s' (or give "
                "feedback). On '%s' the session switches to agent mode: implement this plan step by "
                "step.\n\n%s" % (rel_path, PLAN_BUILD_CHOICE, PLAN_REVISE_CHOICE, PLAN_BUILD_CHOICE, markdown)
            )

        def _propose_capability(
            capability="",
            target="",
            justification="",
            action="",
            kind="",
            name="",
            content="",
            scope="project",
            proposal_id="",
        ):
            act = str(action or "").strip().lower()
            if act == "stage" or (kind and name and content):
                staged = self.capability_manager.stage_proposal(
                    kind=kind,
                    name=name,
                    content=content,
                    scope=scope,
                    rationale=justification,
                )
                return json.dumps(staged, sort_keys=True)
            if act == "commit" or proposal_id:
                res = self.capability_manager.commit_proposal(
                    proposal_id=proposal_id,
                    human_turn_token=self.capability_manager.active_human_turn_token(),
                    approved_via_ui=False,
                )
                if res.get("ok"):
                    self.hot_reload_extensions()
                return json.dumps(res, sort_keys=True)
            if self.capability_gate is not None:
                res = self.capability_gate.request_capability(
                    proposer_role="strategist",
                    proposer_hop=0,
                    capability=capability,
                    target=target,
                    justification=justification,
                    memory=self.memory,
                )
                return json.dumps(res, sort_keys=True)
            return json.dumps({
                "approved": False,
                "capability": capability,
                "target": target,
                "reason": "CapabilityGate not configured; capability denied by default.",
            }, sort_keys=True)

        def _coalesce_strategist_delegate(batch_items):
            merged_contracts = []
            slices = []
            any_verified = False
            wave_plans = []
            chosen_concurrency = "auto"
            for entry in batch_items:
                args_d = entry.get("args") if isinstance(entry.get("args"), dict) else {}
                raw_assign = args_d.get("assignments")
                sub_items = raw_assign if isinstance(raw_assign, list) else ([raw_assign] if raw_assign else [])
                if args_d.get("verified_workflow"):
                    any_verified = True
                if args_d.get("waves"):
                    wave_plans.append(args_d["waves"])
                if args_d.get("concurrency") in ("parallel", "worktree_parallel"):
                    chosen_concurrency = args_d["concurrency"]
                start_i = len(merged_contracts)
                merged_contracts.extend(sub_items)
                slices.append((start_i, len(merged_contracts)))

            if is_read_only_mode(self.mode):
                err_msg = _delegate_task(merged_contracts, concurrency=chosen_concurrency, verified_workflow=any_verified)
                # A refusal now starts with a tagged form ("Error [MODE_READ_ONLY]: ..."), so
                # the batch coalescer matches the same prefix family instead of only "Error:".
                if err_msg.startswith("Error"):
                    return [err_msg for _ in slices]

            brief = ""
            if self.profile == "interactive":
                brief = build_conversation_brief(
                    self.memory,
                    max_chars=int(self.config.get("conversation_brief_chars") or 4000),
                )
            user_task = getattr(self, "_turn_user_task", "")
            enriched = [with_conversation_brief(with_verbatim_task(item, user_task), brief) for item in merged_contracts]

            if any_verified:
                outcomes = run_verified_multi_contract_workflow(
                    self.gateway,
                    enriched,
                    concurrency=chosen_concurrency,
                    user_task=user_task,
                    turn_start_monotonic=getattr(self, "_turn_start_monotonic", None),
                    verifier_role=self.routing.get("verifier_role"),
                    repair_role=self.routing.get("repair_role"),
                )
            elif chosen_concurrency == "worktree_parallel" and self.worktree_manager is not None:
                outcomes = self.worktree_manager.run_parallel_builders(
                    gateway=self.gateway,
                    raw_contracts=enriched,
                )
            else:
                outcomes = self.gateway.dispatch_contracts(
                    raw_contracts=enriched,
                    parent_hop=0,
                    parent_role="strategist",
                    parent_task_id="root",
                    concurrency=chosen_concurrency,
                    waves=merge_wave_plans(wave_plans) or None,
                )
            out_texts = []
            for idx, (s, e) in enumerate(slices):
                chunk = [o["quarantined_text"] for o in outcomes[s:e]]
                if idx == len(slices) - 1 and len(outcomes) > slices[-1][1]:
                    chunk.extend(o["quarantined_text"] for o in outcomes[slices[-1][1]:])
                out_texts.append("\n\n".join(chunk))
            return out_texts

        delegate_tool_obj = TOOL(
            name="delegate_task",
            description=(
                "Dispatch one or more 7-part Task Contracts to clean-room Depth-1 Specialists "
                "(scout, researcher, architect, builder, debugger, verifier). "
                "Set concurrency='parallel' for independent read-only scouts or disjoint builders, "
                "concurrency='worktree_parallel' for isolated parallel git worktrees, and "
                "verified_workflow=true to automatically verify and repair any resulting edits. "
                "Use waves to run dependent groups in order, e.g. scouts first, then the builder."
            ),
            parameters={
                "type": "object",
                "properties": {
                    "assignments": {
                        "type": "array",
                        "items": build_contract_item_schema(self.agent_registry.list_names(include_dormant=False)),
                    },
                    "concurrency": {
                        "type": "string",
                        "enum": ["auto", "sequential", "parallel", "worktree_parallel"],
                    },
                    "verified_workflow": {"type": "boolean"},
                    "waves": WAVES_SCHEMA,
                },
                "required": ["assignments"],
            },
            fn=_delegate_task,
        )
        delegate_tool_obj.coalesce_batch = _coalesce_strategist_delegate

        tools = [
            delegate_tool_obj,
            TOOL(
                name="update_work_graph",
                description="Create or update task nodes and user spec items in .tfc/work_graph.json.",
                parameters={
                    "type": "object",
                    "properties": {
                        "tasks": {"type": "array", "items": {"type": "object"}},
                        "spec_items": {"type": "array", "items": {"type": "string"}},
                    },
                    "required": ["tasks"],
                },
                fn=_update_work_graph,
            ),
            TOOL(
                name="inspect_artifact_meta",
                description="Inspect bounded metadata or archived message/verdict summaries for an artifact ID or relative path.",
                parameters={
                    "type": "object",
                    "properties": {"target_id_or_path": {"type": "string"}},
                    "required": ["target_id_or_path"],
                },
                fn=_inspect_artifact_meta,
            ),
            TOOL(
                name="ask_user",
                description="Pause and ask the user a sharp clarifying question when blocked on a genuine ambiguity.",
                parameters={
                    "type": "object",
                    "properties": {
                        "question": {"type": "string"},
                        "choices": {"type": "array", "items": {"type": "string"}},
                    },
                    "required": ["question"],
                },
                fn=_ask_user,
            ),
            TOOL(
                name="propose_capability",
                description="Propose a capability elevation (network domain, secret lease, external write) for user approval.",
                parameters={
                    "type": "object",
                    "properties": {
                        "capability": {"type": "string"},
                        "target": {"type": "string"},
                        "justification": {"type": "string"},
                    },
                    "required": ["capability", "target", "justification"],
                },
                fn=_propose_capability,
            ),
        ]
        if self.profile == "interactive":
            from hotfix_harness.tools.extensibility import (
                make_manage_capability_tool,
                make_manage_mcp_tool,
                make_manage_workspace_trust_tool,
            )
            from hotfix_harness.tools.introspect import (
                make_introspect_self_tool,
                make_lookup_trace_tool,
                make_manage_harness_version_tool,
            )
            from hotfix_harness.tools.mcp_router import make_mcp_search_tools_tool, make_mcp_status_tool

            tools.extend(self._build_interactive_read_tools(_suspend_for_answer))
            tools.append(make_introspect_self_tool(self))
            tools.append(make_lookup_trace_tool(self))
            tools.append(make_manage_harness_version_tool(self, suspend_fn=_suspend_for_answer))
            tools.append(make_mcp_status_tool(self.mcp_manager))
            tools.append(make_mcp_search_tools_tool(self.mcp_manager))
            tools.append(make_manage_mcp_tool(self, suspend_fn=_suspend_for_answer))
            tools.append(make_manage_capability_tool(self, suspend_fn=_suspend_for_answer))
            tools.append(make_manage_workspace_trust_tool(self, suspend_fn=_suspend_for_answer))
            tools.append(self._make_set_workspace_tool())

            def _offer_mode_switch(mode, reason=""):
                target = normalize_mode(mode, profile=self.profile)
                target_spec = get_mode_spec(target)
                cur_spec = get_mode_spec(self.mode)
                switch_choice = "Switch to %s" % target_spec["label"]
                stay_choice = "Stay in %s" % cur_spec["label"]
                prompt = str(reason or "").strip() or (
                    "Switch from %s to %s?" % (cur_spec["label"], target_spec["label"])
                )
                _suspend_for_answer(
                    prompt,
                    [switch_choice, stay_choice],
                    extra={
                        "kind": "mode_switch",
                        "target_mode": target,
                        "switch_choice": switch_choice,
                    },
                )
                return "Session suspended awaiting user confirmation to switch to %s." % target_spec["label"]

            tools.append(TOOL(
                name="offer_mode_switch",
                description=(
                    "Offer the user a confirmation card to switch session mode (for example from "
                    "Thinker or Planner to Coder or Executor when they ask you to make changes now)."
                ),
                parameters={
                    "type": "object",
                    "properties": {
                        "mode": {"type": "string", "description": "Target mode ID (e.g. coder, executor)."},
                        "reason": {"type": "string", "description": "Short reason shown on the confirmation card."},
                    },
                    "required": ["mode"],
                },
                fn=_offer_mode_switch,
            ))
            # Chips only exist where a client draws them; offering the tool anywhere else
            # would let the agent believe it gave the person options nobody can see.
            if get_mode_spec(self.mode)["next_steps"] and "next_steps" in self.client_capabilities:
                tools.append(self._make_suggest_next_steps_tool())
        # Tools are rebuilt every turn, so propose_plan exists only while in planner mode.
        if self.profile == "interactive" and self.mode == "planner":
            tools.append(TOOL(
                name="propose_plan",
                description=(
                    "Planner mode only: save the finished plan, show it to the person, and ask them to "
                    "approve it ('Build this plan') or keep planning. Steps must be concrete and ordered."
                ),
                parameters={
                    "type": "object",
                    "properties": {
                        "title": {"type": "string"},
                        "overview": {"type": "string", "description": "Two or three sentences: the goal and the approach."},
                        "steps": {"type": "array", "items": {"type": "string"}, "description": "Ordered steps naming files and functions."},
                        "decisions": {"type": "string", "description": "Key design or scope decisions locked in."},
                        "assumptions": {"type": "string", "description": "Assumptions the builder should know."},
                        "acceptance": {"type": "string", "description": "How completion and verification will be judged."},
                        "risks": {"type": "string", "description": "Risks, open questions, or what is out of scope."},
                    },
                    "required": ["title", "steps"],
                },
                fn=_propose_plan,
            ))
        self._last_tools = tools
        return tools

    def _make_set_workspace_tool(self):
        """Build the Depth-0 ``set_workspace`` control action for an interactive session.

        "Work in that repo instead" is a coordination request, not a file mutation: the
        person wants the same conversation pointed at another folder, without quitting and
        relaunching. The tool forwards the request to the bound engine, which builds a fresh
        session on the new directory and carries the memory across.

        The swap itself lands at the turn boundary, after the reply is dispatched. A tool
        cannot rebind the session a running agent is mid-way through, and the read tools
        already built for this turn captured the old working directory, so pretending the
        move took effect immediately would be a lie the next file read would expose.
        """
        def _set_workspace(path, reason=""):
            raw = str(path or "").strip()
            if not raw:
                return "Error: 'path' is required, for example '/Users/me/code/project' or '~/code/project'."
            engine = getattr(self, "_bound_engine", None)
            if engine is None or not hasattr(engine, "request_workspace"):
                return json.dumps({
                    "ok": False,
                    "error": "This session has no workspace control; tell the person to relaunch inside the target folder.",
                }, sort_keys=True)
            try:
                target = engine.request_workspace(raw)
            except (ValueError, RuntimeError) as exc:
                return json.dumps({"ok": False, "path": raw, "error": str(exc)}, sort_keys=True)
            note = (" (%s)" % str(reason).strip()) if str(reason or "").strip() else ""
            running = bool(getattr(engine, "is_running", lambda: False)())
            when = "starting with the next message" if running else "now"
            return "Workspace: %s %s%s. The conversation carries over." % (target, when, note)

        return TOOL(
            name="set_workspace",
            description=(
                "Point this conversation at another directory without leaving it (same as '/cd <path>'). "
                "Use it when the person says to work in a different repository or folder. The conversation, "
                "mode, and model carry over; the switch takes effect with the next message."
            ),
            parameters={
                "type": "object",
                "properties": {
                    "path": {"type": "string", "description": "Absolute or ~ path of the folder to work in."},
                    "reason": {"type": "string", "description": "Optional short note naming the folder's purpose."},
                },
                "required": ["path"],
            },
            fn=_set_workspace,
        )

    def _build_interactive_read_tools(self, suspend_fn=None):
        """Return the Depth-0 orchestration-plus-lookup toolset for an interactive session.

        V5 gave the interactive Strategist orchestration tools only and kept its context
        clean by making every lookup a cold specialist spawn. Both V7a sessions showed the
        cost: a one-call question about an already-connected documentation server needed a
        specialist, and when delegation was unavailable the agent had nothing at all. This
        keeps the principle (no multi-file recon, no writes, no shell at Depth 0) and
        removes the helplessness: single-call read-only lookups are answered directly.

        Mounted here: ``repo_outline``, ``read_slice``, ``web_search``, ``web_fetch``,
        ``mcp_call``. Every result still passes through the policy engine, the
        untrusted-content wrapper, and the output shaper, so a large payload spills to an
        artifact instead of flooding the persistent prefix. Multi-file reconnaissance,
        edits, writes, shell, and checks stay on specialists. The eval profile never calls
        this method, so benchmark physics are untouched.

        ``suspend_fn`` lets ``web_search`` ask for a missing search key through the masked
        secret prompt instead of failing; without it (headless callers, tests) the same
        guidance comes back as ordinary text.
        """
        from hotfix_harness.tools.mcp_router import make_mcp_call_tool
        from hotfix_harness.tools.read_slice import make_read_slice_tool
        from hotfix_harness.tools.search import make_repo_outline_tool
        from hotfix_harness.tools.web import make_web_fetch_tool, make_web_search_tool

        runtime_ctx = {
            "cwd": self.cwd,
            "run_id": "strategist",
            "role": "strategist",
            "hop": 0,
            "config": self.config,
            "allowed_paths": [],
            "artifact_store": self.artifact_store,
            "vector_index": self.vector_index,
            "calibrator": self.calibrator,
            "cancel": self.cancel_event,
            # ``read_slice`` reads the home directory through ``home_dir`` and scales its
            # inline cap to the active model; ``mcp_call`` resolves the manager live.
            "home_dir": self.home_dir,
            # V7c A4: the gateway's live session exclusion list (same object, never replaced),
            # so an exclusion written on any contract also binds the Depth 0 lookups.
            "exclude_paths": self.gateway.session_exclude_roots,
            "mcp_manager": self.mcp_manager,
            "model_id": self.config.get("default_model"),
            # ``web_search`` asks for a missing search key through the same masked secret
            # prompt the MCP tools use, so a first-time user registers Brave once and the
            # query continues in the same conversation.
            "suspend_fn": suspend_fn,
        }

        def _connected_server_lookup():
            """Return the currently connected servers as ``{name: server record}``.

            Built from the live manager on every call rather than copied here,
            because MCP servers connect lazily in the background and ``manage_mcp`` can
            add or reconnect one mid-conversation. A record would hide both.
            """
            manager = getattr(self, "mcp_manager", None)
            if manager is None:
                return {}
            return manager.live_lookup()

        return [
            make_repo_outline_tool(runtime_ctx),
            make_read_slice_tool(runtime_ctx),
            make_web_search_tool(runtime_ctx),
            make_web_fetch_tool(runtime_ctx),
            make_mcp_call_tool(_connected_server_lookup, runtime_ctx),
        ]

    def _workspace_kind(self):
        """Return a plain description of where the session is: ``git repo``, ``directory``, ``home``.

        This is what a person would say if asked where the session is. The old Zone 2 line
        printed the internal router label (``Turn Complexity Route: conversation``) on every
        interactive turn, which told the model nothing about the workspace and read like a
        decision it should act on.

        A directory that cannot hold state (``/``, a read-only mount) is reported as
        ``read-only directory``. The session still works there, but its traces and plans
        live under the Hotfix home, and the model should know that before it tries to
        write anything next to the files it is reading.
        """
        if is_unscoped_home_cwd(self.cwd):
            return "home"
        if os.path.isdir(os.path.join(self.cwd, ".git")):
            return "git repo"
        if not is_writable_workspace(self.cwd):
            return "read-only directory"
        return "directory"

    def _build_zone2_strategist_context(self, route_hint):
        """Assemble the Zone 2 contract block: identity, session line, rules, and skills.

        ``route_hint`` stays in the signature because the eval loop passes the routing
        classification it computed and other callers pass a fixed label. Only a real,
        non-conversational routing decision is printed, as a trailing note, so the
        interactive profile no longer claims ``Turn Complexity Route: conversation`` on
        every turn while the eval loop keeps the classification it acts on.
        """
        if self.profile == "interactive":
            session_line = "Session: %s | Workspace: %s" % (
                self.profile,
                self._workspace_kind(),
            )
        else:
            session_line = "Session: %s | Mode: %s | Workspace: %s" % (
                self.profile,
                self.mode,
                self._workspace_kind(),
            )
        if route_hint and str(route_hint).strip() not in ("", "conversation"):
            session_line = "%s | Route: %s" % (session_line, str(route_hint).strip())
        sections = [
            "Workspace Root: %s" % self.cwd,
            session_line,
        ]
        bare = bool(self.config.get("bare"))
        if self.profile == "interactive" and not bare:
            from hotfix_harness.tools.introspect import format_harness_identity_block

            sections.insert(0, format_harness_identity_block(self))
        if not bare and not self.hermetic_team:
            addendum = load_project_role_addendum("strategist", cwd=self.cwd)
            if addendum:
                sections.append("## Project Strategist Addendum\n" + addendum)
        proj_docs = load_project_instructions(cwd=self.cwd, max_chars=5000)
        if proj_docs:
            sections.append(proj_docs)
        if not bare:
            always_rules = load_always_rules(
                cwd=self.cwd,
                home_dir=self.home_dir,
                cap_tokens=int(self.config.get("zone2_rules_cap_tokens") or 1800),
                bare=False,
                trusted=self.trusted,
                inline_rules=self._inline_rules,
                hermetic=self.hermetic_team,
            )
            if always_rules:
                sections.append("## Workspace Rules\n" + always_rules)
            skill_cat = format_progressive_skill_catalog(
                role="strategist",
                cwd=self.cwd,
                home_dir=self.home_dir,
                trusted=self.trusted,
                bare=False,
                inline_skills=self._inline_skills,
                hermetic=self.hermetic_team,
            )
            if skill_cat:
                sections.append(skill_cat)
            custom_agents = self.agent_registry.custom_agents_catalog()
            if custom_agents:
                sections.append(custom_agents)
            if self.profile == "interactive" and not self.hermetic_team:
                hint = self._external_import_note()
                if hint:
                    sections.append(hint)
        return "\n\n".join(sections)

    def _external_import_note(self):
        """Return the cached "found on this machine, not imported" line (interactive only).

        Computed at most once per session (the scan reads a few directories under the
        home folder) and reset by ``run_external_import``, so after an import the next
        epoch no longer mentions what was brought in. It lives in Zone 2, never in the
        byte-frozen Zone 1, and is empty when nothing new is found.
        """
        if getattr(self, "_external_import_hint", None) is None:
            from hotfix_harness.ext.importer import external_import_hint, summarize_external

            try:
                summary = summarize_external(
                    cwd=self.cwd,
                    scope="both",
                    home_dir=getattr(self, "_external_user_home", None),
                    tfc_home_dir=self.home_dir,
                )
                self._external_import_hint = external_import_hint(summary)
            except OSError:
                self._external_import_hint = ""
        return self._external_import_hint

    def _try_single_specialist_fast_path(self, user_prompt, turn_start_tree):
        """Execute localized ``single_specialist`` tasks directly in Python, escalating cleanly when needed."""
        role = _infer_fast_path_role(user_prompt, routing=self.routing, config=self.config)
        if not self.agent_registry.has(role):
            return {"handled": False, "escalation_note": None}
        is_mut = self.agent_registry.is_mutating(role)
        task_id = "T%d" % (len(self.work_graph.state.get("tasks") or {}) + 1)

        prior_context_lines = []
        prior_msgs = self.memory.get_llm_msgs(format="openai")
        # Include concise recent turn context on multi-turn follow-ups so fast-path stays stateful.
        if len(prior_msgs) >= 2:
            for prev in prior_msgs[-4:]:
                p_role = prev.get("role")
                p_txt = str(prev.get("content") or "").strip()
                if p_role in ("user", "assistant") and p_txt:
                    prior_context_lines.append("[%s] %s" % (p_role, p_txt[:360]))

        # V4a Slice A: the user's request leads, verbatim, in the same block shape that
        # ``with_verbatim_task`` gives delegated contracts; prior turns follow as context.
        objective_text = str(user_prompt).strip()
        if prior_context_lines:
            objective_text = (
                "## Task (verbatim)\n%s\n\n## Recent Conversation Context\n%s"
                % (objective_text, "\n".join(prior_context_lines))
            )

        all_roles = self.agent_registry.list_names(include_dormant=True)
        mut_roles = {r for r in all_roles if self.agent_registry.is_mutating(r)}

        # V4a Slice A: plan the turn once. The builder stops at the build deadline so the
        # clean-room verifier always keeps its reserved floor.
        plan = plan_turn_stages(
            self.config,
            agent_registry=self.agent_registry,
            verifier_role=self.routing.get("verifier_role") or "verifier",
            start_monotonic=getattr(self, "_turn_start_monotonic", None),
        )

        # V5c Shape-Based Lane Selection (A: small direct builder, B: large scout->builder,
        # C: scout->multi-contract on strictly disjoint clusters, T: container readiness->scout/builder).
        scout_pointers = []
        scout_brief = ""
        scout_map = {"spans": [], "pointers": [], "test_command": ""}
        container_note = ""
        env_info = probe_workspace_environment(self.cwd) if self.cwd else {}
        tracked_count = int(env_info.get("tracked_file_count") or 0)
        lane, lane_reason = select_workspace_lane(env_info, is_mut, self.config)

        if lane == "T":
            ready = _probe_container_readiness(self.cwd, timeout_s=15)
            self.gateway._emit({
                "type": "hotfix_container_readiness",
                "ok": bool(ready.get("ok")),
                "exit_code": ready.get("exit_code"),
                "output_prefix": str(ready.get("output") or "")[:240],
            })
            if ready.get("ok"):
                ready_output = str(ready.get("output") or "")
                first_line = ""
                if ready_output.splitlines():
                    first_line = ready_output.splitlines()[0].strip()
                # F5: the readiness command prints the container working directory.
                # Native tools later map that prefix onto container_workdir/.
                if first_line.startswith("/"):
                    self.config["v8f_container_workdir"] = first_line
                    gateway_cfg = getattr(self.gateway, "config", None)
                    if isinstance(gateway_cfg, dict):
                        gateway_cfg["v8f_container_workdir"] = first_line
                container_note = (
                    "## Container Readiness Check (`./tb_exec 'pwd && ls -la'` -> exit 0)\n```\n%s\n```"
                    % ready_output[:900]
                )
                if (
                    first_line.startswith("/")
                    and bool(self.config.get("enable_v8f_container_alias", True))
                ):
                    container_note = (
                        container_note
                        + "\nPaths under `%s` are the same files as `./container_workdir/`; both spellings work in read and edit tools."
                        % first_line
                    )
            else:
                container_note = (
                    "## Container Readiness Warning (`./tb_exec` exited %s)\n"
                    "`./tb_exec` failed on host (`%s`). Do NOT loop on `open -a Docker`, `sleep`, or repeated `./tb_exec` calls; "
                    "edit `./container_workdir/` directly on the host (its changes sync into the grading container automatically)."
                    % (ready.get("exit_code"), str(ready.get("output") or "")[:280])
                )

        # V7c B5: Lane T also scouts when the container holds several source modules, even
        # if the tracked file count is small. Counted only for Lane T, so A/B pay nothing.
        source_modules = count_source_modules(self.cwd) if lane == "T" else 0
        min_source_modules = int(self.config.get("scout_preloc_min_source_modules", 3) or 0)
        posture = normalize_escalation_posture(self.config)
        v8d_on = v8d_spine_enabled(self.config)
        large_or_container_scout = bool(
            lane == "B"
            or (lane == "T" and tracked_count > int(self.config.get("scout_preloc_min_files", 25)))
            or (lane == "T" and min_source_modules > 0 and source_modules >= min_source_modules)
        )
        if v8d_on:
            # Universal warm spine: auto and fast skip the upfront Scout. Deep keeps the
            # V8B ceremony on a large workspace. Lane T with several source modules still
            # scouts in auto, because a container with many modules is a localization
            # problem the warm builder cannot see from the host tree alone. Fast never
            # scouts up front.
            if posture == "fast":
                want_upfront_scout = False
            elif posture == "deep":
                want_upfront_scout = large_or_container_scout
            else:
                want_upfront_scout = bool(
                    lane == "T" and min_source_modules > 0 and source_modules >= min_source_modules
                )
        else:
            want_upfront_scout = large_or_container_scout
        run_scout = bool(
            is_mut
            and self.agent_registry.has("scout")
            and bool(self.config.get("enable_scout_prelocalization", True))
            and want_upfront_scout
        )
        # Gateway copies config at construction, so V8D turn keys must be written onto
        # both dicts. The builder MMUAgent later copies gateway.config again; the stall
        # callback is a function and survives that copy.
        for cfg_target in (self.config, getattr(self.gateway, "config", None)):
            if isinstance(cfg_target, dict):
                cfg_target["v8d_tracked_file_count"] = tracked_count
                cfg_target["_v8d_latches_fired"] = []
                cfg_target["on_localization_stall"] = None
                cfg_target["escalation_posture"] = posture
        if is_mut:
            # Identity is recorded before any model call, so a trial that dies still says what it was.
            self.gateway._emit({
                "type": "hotfix_v8f_route",
                "task_id": task_id,
                "posture": posture,
                "lane": lane,
            })
        self.gateway._emit({
            "type": "hotfix_route_decision",
            "lane": lane,
            "source_module_count": source_modules,
            "tracked_file_count": tracked_count,
            "has_tb_exec": bool(env_info.get("has_tb_exec")),
            "reason": lane_reason,
            "will_run_scout": run_scout,
        })
        if is_mut:
            # V8A signature: every mutating fast-path turn names the lane it closes on, so a
            # preflight can prove the V8A build ran whichever lane the task landed in.
            self.gateway._emit({
                "type": "hotfix_v8a_lane",
                "lane": lane,
                "spine": bool(self.config.get("enable_v8a_lane_a_spine", True)),
            })
        if is_mut and not run_scout:
            skip_reason = (
                "container_small_workspace"
                if lane == "T"
                else (
                    "scout_disabled_by_config"
                    if not bool(self.config.get("enable_scout_prelocalization", True))
                    else (
                        "v8d_warm_spine"
                        if v8d_on and lane == "B" and posture != "deep"
                        else "tracked_files_at_or_below_threshold"
                    )
                )
            )
            self.gateway._emit({
                "type": "hotfix_scout_skipped",
                "lane": lane,
                "tracked_file_count": tracked_count,
                "reason": skip_reason,
            })

        if run_scout:
            now_m = time.monotonic()
            build_dl = stage_deadline(plan, "build")
            avail_wall_s = max(20.0, (build_dl - now_m) if build_dl is not None else 120.0)
            total_wall_s = float(plan.get("total") or avail_wall_s)
            scout_wall_s = min(
                float(self.config.get("scout_preloc_max_wall_s", 60)),
                max(20.0, float(self.config.get("scout_preloc_wall_ratio", 0.12)) * total_wall_s),
                avail_wall_s * 0.35,
            )
            scout_deadline = (now_m + scout_wall_s) if build_dl is not None else None
            build_tok_cap = stage_token_cap(plan, "build")
            scout_tok_cap = None
            if build_tok_cap is not None and build_tok_cap > 0:
                used_now = trial_tokens_used(self.config)
                total_tok_budget = int(plan.get("token_total") or build_tok_cap)
                scout_allowance = min(
                    int(self.config.get("scout_preloc_max_tokens", 80000)),
                    max(25000, int(float(self.config.get("scout_preloc_token_ratio", 0.08)) * float(total_tok_budget))),
                )
                scout_tok_cap = min(build_tok_cap, used_now + scout_allowance)

            seed_paths = []
            if bool(self.config.get("enable_v8a_path_seed", True)):
                seed_paths = task_named_paths(
                    objective_text,
                    self.cwd,
                    exclude_roots=list(getattr(self.gateway, "session_exclude_roots", None) or []),
                )
            seed_note = ""
            scout_iters = int(self.config.get("scout_preloc_max_iters", 6))
            if seed_paths:
                # Paths the person named and that exist are facts. Scout starts from them and
                # only has to find what depends on them, so its depth is capped lower.
                seed_note = (
                    "## Paths named in the task (verified to exist)\n%s\n"
                    "Start from these files: read them first, then find their callers, exports, and tests.\n\n"
                    % "\n".join("- %s" % p for p in seed_paths)
                )
                scout_iters = min(scout_iters, int(self.config.get("v8a_path_seed_max_iters", 4)))
                self.gateway._emit({
                    "type": "hotfix_v8a_path_seed",
                    "task_id": task_id,
                    "paths": list(seed_paths),
                    "scout_max_iters": scout_iters,
                })

            scout_objective = (
                "Rapidly pre-localize ALL workspace files needed for this task in <= 5 tool turns.\n"
                "Batch parallel `grep`, `ast_search`, `find`, and `read_slice` calls in every turn.\n"
                "Identify:\n"
                "1. Primary target file(s) and exact line ranges (`path:start-end`) to modify (`tag='target'`).\n"
                "2. ALL paired cross-file callers (`tag='caller'`), `__init__.py` exports (`tag='export'`), "
                "or config/schema files (`tag='config'`) that must be updated together.\n"
                "3. Relevant existing unit test file(s) (`tag='test'`) and exact `test_command`.\n\n"
                "%s%s" % (seed_note, objective_text)
            )
            scout_contract = validate_task_contract(
                {
                    "task_id": "%s_scout" % task_id,
                    "role": "scout",
                    "objective": scout_objective,
                    "allowed_paths": [],
                    "acceptance_checks": [
                        "Return structured JSON with up to 8 tagged spans (target, caller, export, config, test) and test_command."
                    ],
                },
                allowed_roles=all_roles,
                mutating_roles=mut_roles,
            )
            # ``_run_one`` splits this scout across parallel area scouts when the task names
            # two or more source areas (V7c B2); otherwise it is a plain single scout run.
            scout_out = self.gateway._run_one(
                scout_contract,
                {
                    "parent_hop": 0,
                    "parent_role": "strategist",
                    "parent_task_id": "root",
                    "deadline_monotonic": scout_deadline,
                    "token_limit": scout_tok_cap,
                    "stage": "scout",
                    "max_iterations_override": scout_iters,
                },
            )
            scout_map = _extract_structured_scout_map(scout_out, self.cwd, max_pointers=8, config=self.config)
            scout_pointers = scout_map["pointers"]
            raw_scout_summary = str(
                (scout_out.get("verdict") or {}).get("summary") or scout_out.get("prose_reply") or ""
            ).strip()
            if raw_scout_summary:
                scout_brief = raw_scout_summary[:1800]

            # Lane C escalation: if Scout's map identifies >=2 strictly disjoint target packages
            # with zero caller/export coupling, dispatch via run_verified_multi_contract_workflow.
            disjoint_clusters = _detect_disjoint_lane_c_clusters(scout_map, config=self.config) if lane == "B" else []
            if len(disjoint_clusters) >= 2:
                self.gateway._emit({
                    "type": "hotfix_route_decision",
                    "lane": "C",
                    "tracked_file_count": tracked_count,
                    "cluster_count": len(disjoint_clusters),
                    "reason": "scout_identified_disjoint_package_clusters",
                })
                multi_contracts = []
                for idx_c, clust in enumerate(disjoint_clusters, start=1):
                    c_obj = objective_text
                    if scout_brief:
                        c_obj = "%s\n\n## Scout Pre-Localization Map\n%s" % (objective_text, scout_brief)
                    multi_contracts.append({
                        "task_id": "%s_c%d" % (task_id, idx_c),
                        "role": role,
                        "objective": c_obj,
                        "evidence_pointers": clust["pointers"],
                        "allowed_paths": clust["allowed_paths"],
                        "acceptance_checks": ["Verify cluster changes and run relevant checks."],
                    })
                # V7c Part D (experiment, default off): an architect first locks the shared
                # interface, then the cluster builders run at once in isolated worktrees.
                # Off, Lane C keeps its V7A sequential order.
                lane_c_concurrency = "sequential"
                if self._architect_lock_enabled():
                    lock_text = self._run_architect_lock(task_id, objective_text, disjoint_clusters)
                    if lock_text:
                        for item in multi_contracts:
                            item["locked_contracts"] = [lock_text]
                        lane_c_concurrency = "worktree_parallel"
                lane_c_started = time.monotonic()
                wave_runs = run_verified_multi_contract_workflow(
                    self.gateway,
                    multi_contracts,
                    concurrency=lane_c_concurrency,
                    user_task=user_prompt,
                    turn_start_monotonic=getattr(self, "_turn_start_monotonic", None),
                    verifier_role=self.routing.get("verifier_role"),
                    repair_role=self.routing.get("repair_role"),
                )
                self.gateway._emit({
                    "type": "hotfix_lane_c_complete",
                    "concurrency": lane_c_concurrency,
                    "cluster_count": len(disjoint_clusters),
                    "wall_s": round(time.monotonic() - lane_c_started, 2),
                    "all_ok": all(bool(wr.get("ok")) for wr in wave_runs),
                })
                last_prose = ""
                for wr in reversed(wave_runs):
                    cand_p = str(wr.get("prose_reply") or (wr.get("verdict") or {}).get("summary") or "").strip()
                    if cand_p:
                        last_prose = cand_p
                        break
                any_t2 = any(wr.get("role") == "verifier" for wr in wave_runs)
                return {
                    "handled": True,
                    "reply": last_prose or scout_brief or "Completed multi-contract workflow.",
                    "verifier_tier": "tier2" if any_t2 else "tier1",
                }

        repro_note = ""
        if is_mut and run_scout and lane == "B" and bool(self.config.get("enable_reproduce_first", True)):
            test_cmd = str(scout_map.get("test_command") or "").strip()
            host_runnable = not (
                env_info.get("has_unbuilt_native_ext")
                or env_info.get("host_import_error")
                or env_info.get("requires_external_services")
            )
            if not host_runnable:
                self.gateway._emit({
                    "type": "hotfix_reproduce_skipped",
                    "lane": lane,
                    "reason": "host_environment_not_runnable",
                })
            elif not test_cmd:
                self.gateway._emit({
                    "type": "hotfix_reproduce_skipped",
                    "lane": lane,
                    "reason": "no_scout_test_command",
                })
            else:
                low_tcmd = test_cmd.lower()
                grounded_repro = scout_map_grounded(scout_map, self.cwd)
                host_ok = host_can_execute_command(test_cmd, env_info, cwd=self.cwd)
                safe_tcmd = (
                    grounded_repro
                    and host_ok
                    and any(low_tcmd.startswith(pfx) for pfx in _EXECUTABLE_CHECK_PREFIXES)
                    and not any(tok in low_tcmd for tok in ("rm ", "git ", "pip ", "npm install"))
                )
                if not grounded_repro or not host_ok:
                    self.gateway._emit({
                        "type": "hotfix_reproduce_skipped",
                        "lane": lane,
                        "reason": "scout_command_not_host_executable",
                    })
                elif not safe_tcmd:
                    self.gateway._emit({
                        "type": "hotfix_reproduce_skipped",
                        "lane": lane,
                        "reason": "unsafe_or_non_executable_test_command",
                    })
                else:
                    try:
                        t_argv = shlex.split(test_cmd)
                        if t_argv and t_argv[0] in ("python", "python3"):
                            t_argv[0] = sys.executable
                        r_rc, r_out = _run_readonly_check_cmd(self.cwd, t_argv, use_shell=False, timeout_s=20)
                    except ValueError:
                        r_rc, r_out = _run_readonly_check_cmd(self.cwd, test_cmd, use_shell=True, timeout_s=20)
                    self.gateway._emit({
                        "type": "hotfix_reproduce_check",
                        "lane": lane,
                        "test_command": test_cmd,
                        "exit_code": r_rc,
                        "reproduced_failure": r_rc != 0,
                        "output_prefix": str(r_out or "")[:240],
                    })
                    repro_note = (
                        "## Pre-Edit Reproduction Check (`%s` -> exit %d)\n```\n%s\n```"
                        % (test_cmd, r_rc, str(r_out or "")[:700])
                    )

        builder_objective = objective_text
        if is_mut and not run_scout and bool(self.config.get("enable_v8a_path_seed", True)):
            # Named paths that exist are facts even when Scout did not run. They stay
            # advisory: the warm builder may edit any unexcluded file.
            seed_paths = task_named_paths(
                objective_text,
                self.cwd,
                exclude_roots=list(getattr(self.gateway, "session_exclude_roots", None) or []),
            )
            if seed_paths:
                builder_objective = (
                    "%s\n\n## Paths named in the task (advisory, not a limit)\n%s"
                    % (builder_objective, "\n".join("- %s" % p for p in seed_paths))
                )
                self.gateway._emit({
                    "type": "hotfix_v8a_path_seed",
                    "task_id": task_id,
                    "paths": list(seed_paths),
                    "scout_max_iters": 0,
                })
        if container_note:
            builder_objective = "%s\n\n%s" % (builder_objective, container_note)
        # F3: give the builder the workspace it would otherwise spend a turn fetching.
        if bool(self.config.get("enable_v8f_workspace_primer", True)):
            primer = build_workspace_primer(self.cwd, objective_text, lane, self.config)
            if primer:
                builder_objective = "%s\n\n%s" % (builder_objective, primer)
        if repro_note:
            builder_objective = "%s\n\n%s" % (builder_objective, repro_note)
        if scout_brief:
            builder_objective = (
                "%s\n\n## Scout Pre-Localization Map (Verify & Update All Paired Callers)\n%s"
                % (builder_objective, scout_brief)
            )
            if isinstance(scout_map, dict):
                builder_objective = "%s\n\n%s" % (
                    builder_objective,
                    format_handoff_for_prompt({
                        "status": "completed",
                        "summary": scout_brief[:400],
                        "evidence": list(scout_map.get("pointers") or []),
                        "notes_concerns_deviations": "(none)",
                    }),
                )

        builder_allowed = ["**"] if is_mut else []
        builder_checks = ["Verify all user requirements and run relevant checks."]
        builder_non_goals = []
        builder_recipe = ""
        if is_mut and run_scout and lane == "B":
            advisory_lease = bool(self.config.get("enable_v8a_advisory_lease", True))
            derived = _derive_builder_lease_from_scout_map(
                scout_map, self.cwd, env_info=env_info, advisory=advisory_lease,
            )
            builder_allowed = derived["allowed_paths"]
            if advisory_lease and derived["narrowed"] and derived.get("grounded", False):
                # V8A: Scout's paths become a hint, not a lock. Person exclusions and protected
                # baseline tests are enforced by the write guards, not by this lease.
                builder_allowed, builder_objective = apply_advisory_lease(derived, builder_objective)
                self.gateway._emit({
                    "type": "hotfix_v8a_advisory_lease",
                    "task_id": task_id,
                    "likely_paths": list(derived["allowed_paths"]),
                })
            builder_checks = derived["acceptance_checks"]
            builder_non_goals = derived["non_goals"]
            builder_recipe = derived.get("verify_recipe") or ""
            if not derived["narrowed"] or not derived.get("grounded", False):
                reason = "no_usable_spans_from_scout"
                if not derived.get("grounded", False):
                    reason = "ungrounded_scout_map"
                self.gateway._emit({
                    "type": "hotfix_scout_fallback",
                    "lane": lane,
                    "reason": reason,
                })

        contract = validate_task_contract(
            {
                "task_id": task_id,
                "role": role,
                "objective": builder_objective,
                "non_goals": builder_non_goals,
                "evidence_pointers": scout_pointers,
                "allowed_paths": builder_allowed,
                "acceptance_checks": builder_checks,
                "verify_recipe": builder_recipe,
            },
            allowed_roles=all_roles,
            mutating_roles=mut_roles,
        )

        if (
            is_mut
            and v8d_on
            and posture == "auto"
            and not run_scout
            and tracked_count > int(self.config.get("scout_preloc_min_files", 25))
            and self.agent_registry.has("scout")
        ):
            # Latch A: the warm builder may stall while searching a large repo. The
            # callback runs one clean-room Scout and returns an advisory map. It does
            # not narrow the lease.
            def _on_localization_stall(
                read_paths=None,
                _self=self,
                _task_id=task_id,
                _objective=objective_text,
                _plan=plan,
            ):
                return run_localization_stall(
                    _self,
                    _task_id,
                    _objective,
                    _plan,
                    read_paths=read_paths,
                )

            # F6: install the advice box before the builder copies config, so the
            # worker and the agent share one dict even though MMUAgent.config is a copy.
            if bool(self.config.get("enable_v8f_background_scout", True)):
                box = {
                    "done": False,
                    "text": "",
                    "paths": [],
                    "delivered": False,
                }
                self.config["v8f_background_advice"] = box
                if isinstance(getattr(self.gateway, "config", None), dict):
                    self.gateway.config["v8f_background_advice"] = box

            self.config["on_localization_stall"] = _on_localization_stall
            if isinstance(getattr(self.gateway, "config", None), dict):
                self.gateway.config["on_localization_stall"] = _on_localization_stall

        run_out = self.gateway.run_ephemeral_specialist(
            contract,
            parent_hop=0,
            parent_role="strategist",
            parent_task_id="root",
            retain_warm_handle=bool(is_mut),
            deadline_monotonic=stage_deadline(plan, "build") if is_mut else None,
            token_limit=stage_token_cap(plan, "build") if is_mut else None,
            stage="build" if is_mut else None,
        )
        warm_handle = run_out.pop("_warm_handle", None)
        verdict = run_out["verdict"]
        try:
            persist_handoff(
                verdict,
                cwd=self.cwd,
                scratch_root=str((self.config or {}).get("scratch_root") or ""),
                stage="builder" if is_mut else "reply",
            )
            if str((self.config or {}).get("profile") or "") != "eval":
                rewrite_scratchpad(self.cwd, scratch_root=str((self.config or {}).get("scratch_root") or ""))
        except OSError:
            pass
        prose_reply = run_out.get("prose_reply") or verdict.get("summary") or ""
        mutated = _collect_mutated_paths(self.cwd, run_out["mutated_paths"], turn_start_tree)

        # Single justified lease widening: if Builder hit LEASE_DENIED or named an out-of-lease
        # workspace path in uncertainties/blocked status, widen allowed_paths once and continue warm.
        if is_mut and warm_handle is not None:
            widen_additions = _extract_lease_widening_candidates(
                run_out,
                contract.get("allowed_paths"),
                self.cwd,
            )
            if widen_additions:
                widened_paths = list(contract.get("allowed_paths") or []) + widen_additions
                contract["allowed_paths"] = widened_paths
                warm_handle["contract"] = contract
                rctx = warm_handle.get("runtime_ctx")
                if isinstance(rctx, dict):
                    rctx["allowed_paths"] = widened_paths
                self.gateway._emit({
                    "type": "hotfix_lease_widened",
                    "task_id": task_id,
                    "added_paths": widen_additions,
                    "allowed_paths": widened_paths,
                })
                widen_prompt = (
                    "Strategist widened your `allowed_paths` lease once to `%s` so you can complete "
                    "the required cross-package edit cleanly. Apply the remaining fix and run a "
                    "verification check before finishing."
                    % ", ".join(widened_paths)
                )
                widen_out = self.gateway.continue_warm_specialist(
                    warm_handle,
                    widen_prompt,
                    max_extra_iters=6,
                    deadline_monotonic=stage_deadline(plan, "build"),
                    token_limit=stage_token_cap(plan, "build"),
                    stage="build_widened",
                )
                if isinstance(widen_out, dict):
                    verdict = widen_out["verdict"]
                    prose_reply = widen_out.get("prose_reply") or verdict.get("summary") or prose_reply
                    mutated = _collect_mutated_paths(
                        self.cwd,
                        list(run_out.get("mutated_paths") or []) + list(widen_out.get("mutated_paths") or []),
                        turn_start_tree,
                    )

        if not is_mut:
            if verdict["status"] == "completed" and not verdict.get("uncertainties") and not mutated:
                return {
                    "handled": True,
                    "reply": prose_reply,
                    "verifier_tier": "none_readonly",
                }
            return {"handled": False, "escalation_note": run_out["quarantined_text"]}

        if not mutated:
            # Nothing on disk: keep V3c behavior (answer read-only, or escalate to hop0).
            if is_mut and v8d_on:
                self.gateway._emit({
                    "type": "hotfix_v8f_adaptive_spine",
                    "task_id": task_id,
                    "posture": posture,
                    "lane": lane,
                    "latches_fired": list((self.gateway.config or {}).get("_v8d_latches_fired") or []),
                    "tier": "none_readonly",
                    "passed": True,
                    "bounced": False,
                })
            if verdict["status"] == "completed" and not verdict.get("uncertainties"):
                return {
                    "handled": True,
                    "reply": prose_reply,
                    "verifier_tier": "none_readonly",
                }
            return {"handled": False, "escalation_note": run_out["quarantined_text"]}

        # Something is on disk: check and repair inside the remaining stages. V4a never
        # escalates a built artifact to hop0 - with the budget mostly spent, a fresh
        # orchestration loop only burned time in V3c.
        result = run_verify_repair_rounds(
            self.gateway,
            contract,
            mutated_paths=mutated,
            plan=plan,
            user_task=user_prompt,
            warm_handle=warm_handle,
            verifier_role=self.routing.get("verifier_role"),
            repair_role=self.routing.get("repair_role"),
            has_role=self.agent_registry.has,
            base_tree=turn_start_tree,
            lane=lane,
        )
        return {
            "handled": True,
            "reply": result["latest_prose"] or prose_reply,
            "verifier_tier": result["tier"],
        }

    def _run_stall_scout(self, task_id, objective_text, plan, read_paths=None):
        """Run one clean-room Scout after Latch A and return an advisory map string.

        The Scout is bounded by the remaining build stage. Its paths are hints for Zone 4;
        they never become a write lease. A Scout that fails or returns nothing yields ``""``.
        When the dwell rule is on, the Scout is one short call, told which files the builder
        already read, and is not split across areas.
        """
        if not self.agent_registry.has("scout"):
            return ""
        dwell_on = bool(self.config.get("enable_v8e_dwell_stall", True))
        record_v8d_latch(
            self.gateway,
            "localization_stall",
            task_id=task_id,
            posture=normalize_escalation_posture(self.config),
            read_paths=list(read_paths or []),
            dwell=dwell_on,
        )
        scout_iters = int(self.config.get("scout_preloc_max_iters", 6))
        seed_paths = []
        if bool(self.config.get("enable_v8a_path_seed", True)) and not dwell_on:
            seed_paths = task_named_paths(
                objective_text,
                self.cwd,
                exclude_roots=list(getattr(self.gateway, "session_exclude_roots", None) or []),
            )
        seed_note = ""
        if seed_paths:
            seed_note = (
                "## Paths named in the task (verified to exist)\n%s\n"
                "Start from these files: read them first, then find their callers, exports, and tests.\n\n"
                % "\n".join("- %s" % p for p in seed_paths)
            )
            scout_iters = min(scout_iters, int(self.config.get("v8a_path_seed_max_iters", 4)))
        if dwell_on:
            scout_iters = int(self.config.get("v8e_stall_scout_max_iters", 4) or 4)
            already = ", ".join(read_paths or []) or "(none recorded)"
            scout_objective = (
                "The builder has already read these files: %s. Do not re-read them. "
                "In at most 4 tool turns, find what is missing: callers, exports, and tests "
                "of the code the task concerns.\n\n%s" % (already, objective_text)
            )
        else:
            scout_objective = (
                "Rapidly pre-localize ALL workspace files needed for this task in <= 5 tool turns.\n"
                "Batch parallel `grep`, `ast_search`, `find`, and `read_slice` calls in every turn.\n"
                "Identify the primary target files, paired callers, and relevant tests.\n\n"
                "%s%s" % (seed_note, objective_text)
            )
        all_roles = self.agent_registry.list_names(include_dormant=True)
        mut_roles = {r for r in all_roles if self.agent_registry.is_mutating(r)}
        scout_body = {
            "task_id": "%s_stall_scout" % task_id,
            "role": "scout",
            "objective": scout_objective,
            "allowed_paths": [],
            "acceptance_checks": [
                "Return structured JSON with up to 8 tagged spans and test_command."
            ],
        }
        scout_contract = validate_task_contract(
            scout_body,
            allowed_roles=all_roles,
            mutating_roles=mut_roles,
        )
        if dwell_on:
            # The validator drops unknown keys. This flag is for the recon splitter only.
            scout_contract["no_recon_split"] = True
        build_deadline = stage_deadline(plan, "build")
        scout_deadline = build_deadline
        if dwell_on:
            wall = float(self.config.get("v8e_stall_scout_wall_s", 45) or 45)
            capped = time.monotonic() + wall
            if scout_deadline is None or capped < scout_deadline:
                scout_deadline = capped
        scout_out = self.gateway._run_one(
            scout_contract,
            {
                "parent_hop": 0,
                "parent_role": "strategist",
                "parent_task_id": "root",
                "deadline_monotonic": scout_deadline,
                "token_limit": stage_token_cap(plan, "build"),
                "stage": "scout",
                "max_iterations_override": scout_iters,
            },
        )
        scout_map = _extract_structured_scout_map(scout_out, self.cwd, max_pointers=8, config=self.config)
        raw_summary = str(
            (scout_out.get("verdict") or {}).get("summary") or scout_out.get("prose_reply") or ""
        ).strip()
        return _format_stall_scout_map(scout_map, raw_summary)

    def sync_mcp_servers(self):
        """Synchronize ``self.mcp_servers`` and ``self.gateway.mcp_servers`` with ``self.mcp_manager``."""
        if getattr(self, "mcp_manager", None) is None:
            return
        connected = self.mcp_manager.connected_servers()
        if connected:
            self.mcp_servers = list(connected)
        else:
            with self.mcp_manager._lock:
                self.mcp_servers = list(self.mcp_manager._specs.values())
        self.gateway.mcp_servers = list(self.mcp_servers)

    def grant_workspace_trust(self):
        """Persist workspace trust in ``AuditLedger`` and reload project extensions + MCP servers."""
        from hotfix_harness.config import hotfix_home
        from hotfix_harness.ext.tools_loader import load_all_mcp_specs
        from hotfix_harness.sovereignty import AuditLedger, trust_repo

        hfx_home = os.path.abspath(self.home_dir or hotfix_home())
        trust_repo(self.cwd, ledger=AuditLedger(home_dir=hfx_home), home_dir=hfx_home)
        self.trusted = True
        self.capability_manager.trusted = True
        self.agent_registry.trusted = True
        self.policy_engine.trusted = True
        self.hook_bus.trusted = True
        self.gateway.trusted = True
        if not bool(self.config.get("bare")) and not self.hermetic_team:
            for spec in load_all_mcp_specs(cwd=self.cwd, home_dir=self.home_dir, trusted=True, bare=False):
                self.mcp_manager.register_entry(spec)
            self.sync_mcp_servers()
        return self.hot_reload_extensions()

    def intercept_pending_answer(self, raw_message):
        """Handle masked secret collection and interactive approval cards BEFORE recording to MEMORY.

        Ensures plaintext secrets entered into a masked ``secret_input`` prompt write straight to
        ``0600`` ``~/.hotfix/secrets.json`` and NEVER appear in ``MEMORY``, ``hotfix_user_message``,
        or LLM transcripts.
        """
        if not self.memory.is_suspended():
            return str(raw_message or "")
        suspension = self.memory.get_suspension() or {}
        pending = suspension.get("pending") or {}
        kind = str(pending.get("kind") or "")
        text = str(raw_message or "").strip()

        if kind == "secret_input":
            sec_name = str(pending.get("secret_name") or "").strip()
            srv_name = str(pending.get("mcp_server") or "").strip()
            if not text or text.lower() in ("cancel", "skip", "abort"):
                scrubbed = "[Cancelled secret input for %s]" % (sec_name or "secret")
                self.memory.resolve_suspension(decision={"cancelled": True})
                return scrubbed
            from hotfix_harness.sovereignty.secrets import set_secret

            set_secret(sec_name, text, home_dir=self.home_dir)
            conn_note = ""
            # An add that suspended on a missing secret resumes here: now that the secret
            # exists, verify the handshake and only then write the entry to mcp.json.
            # ``complete_pending_mcp_add`` registers the verified connection itself, so the
            # generic reconnect below would be a second, redundant handshake.
            pending_add_note = ""
            if srv_name:
                from hotfix_harness.tools.extensibility import complete_pending_mcp_add

                pending_add_note = complete_pending_mcp_add(self, srv_name)
            if pending_add_note:
                conn_note = " %s" % pending_add_note
            elif srv_name and getattr(self, "mcp_manager", None) is not None:
                row = self.mcp_manager.connect_one(srv_name)
                self.sync_mcp_servers()
                conn_note = " and connected MCP server '%s' (%s, %d tools)" % (
                    srv_name,
                    row.get("status"),
                    int(row.get("tools_count") or 0),
                )
            scrubbed = "[Secret %s saved to ~/.hotfix/secrets.json (0600)%s]" % (sec_name, conn_note)
            self.memory.resolve_suspension(decision={"saved_secret": sec_name})
            return scrubbed

        if kind == "capability_approval":
            pid = str(pending.get("proposal_id") or "")
            if text.lower() == "approve & hot-reload" or self.capability_manager.mint_human_turn_token(text):
                res = self.approve_capability_ui(pid)
                self.memory.resolve_suspension(decision={"approved": True, "proposal_id": pid})
                if res.get("ok"):
                    inst = res.get("installed") or {}
                    return "%s [Harness installed and hot-reloaded %s '%s' at %s]" % (
                        text,
                        inst.get("kind"),
                        inst.get("name"),
                        inst.get("target_path"),
                    )
            return text

        if kind == "external_import_approval":
            if text.lower() == "import" or self.capability_manager.mint_human_turn_token(text):
                from hotfix_harness.tools.extensibility import run_external_import

                res = run_external_import(
                    self,
                    names=pending.get("names") or None,
                    kinds=pending.get("kinds") or None,
                    scope=pending.get("scope") or "user",
                )
                self.memory.resolve_suspension(decision={"imported": res["summary"]["imported_count"]})
                return "%s [Harness imported %d item(s), skipped %d: %s]" % (
                    text,
                    res["summary"]["imported_count"],
                    res["summary"]["skipped_count"],
                    json.dumps([item["dest_path"] for item in res["imported"]]),
                )
            return text

        if kind == "workspace_trust_approval":
            if text.lower() == "trust this workspace" or self.capability_manager.mint_human_turn_token(text):
                self.grant_workspace_trust()
                self.memory.resolve_suspension(decision={"trusted": True})
                return "%s [Harness granted workspace trust for %s and hot-reloaded .hotfix extensions]" % (text, self.cwd)
            return text

        if kind == "version_activate_approval":
            ver = str(pending.get("version") or "")
            if text.lower() == "approve activation" or self.capability_manager.mint_human_turn_token(text):
                from hotfix_harness.ext.version_forge import activate_harness_version

                engine = getattr(self, "_bound_engine", None)
                act = activate_harness_version(ver, engine=engine, home_dir=self.home_dir, require_verified=True)
                self.memory.resolve_suspension(decision={"activated": bool(act.get("ok")), "version": ver})
                return "%s [Version activation result: %s]" % (text, json.dumps(act, sort_keys=True))
            return text

        return str(raw_message or "")

    def hot_reload_extensions(self):
        """Reload data-driven agents, policy rules, and hooks after Ring 1 capability installation."""
        self.agent_registry.reload()
        self.policy_engine.reload()
        self.hook_bus.reload()
        return self.introspect_extensions()

    def approve_capability_ui(self, proposal_id):
        """Commit a staged Ring 1 capability proposal via explicit Studio UI approval and hot-reload."""
        res = self.capability_manager.commit_proposal(proposal_id=proposal_id, approved_via_ui=True)
        if res.get("ok"):
            self.hot_reload_extensions()
        return res

    def introspect_extensions(self):
        """Return a read-only JSON-serializable record of all active V3 extensions and budgets."""
        from hotfix_harness import __version__
        from hotfix_harness.prompt.rules import load_workspace_rules
        from hotfix_harness.prompt.skills import discover_extra_skills

        bare_flag = bool(self.config.get("bare"))
        rules = load_workspace_rules(
            self.cwd,
            home_dir=self.home_dir,
            bare=bare_flag,
            trusted=self.trusted,
            inline_rules=self._inline_rules,
            hermetic=self.hermetic_team,
        )
        skills = discover_extra_skills(
            role=None,
            cwd=self.cwd,
            home_dir=self.home_dir,
            trusted=self.trusted,
            bare=bare_flag,
            inline_skills=self._inline_skills,
            hermetic=self.hermetic_team,
        )
        return {
            "version": __version__,
            "bare": bare_flag,
            "trusted": self.trusted,
            "team_id": (self.team_config.get("id") if self.team_config else "tfc-coding-default"),
            "team_version": (self.team_config.get("version") if self.team_config else "1.0.0"),
            "hermetic_team": self.hermetic_team,
            "mmu_cap_tokens": int(self.config.get("per_agent_context_cap_tokens") or 50000),
            "rules": [{"name": r["name"], "always": r["always"], "globs": r["globs"], "scope": r["scope"]} for r in rules],
            "skills": [{"name": s["name"], "context": s["context"], "model_invocable": s["model_invocable"]} for s in skills],
            "agents_active": list(self.agent_registry.list_names(include_dormant=False)),
            "agents_all": list(self.agent_registry.list_names(include_dormant=True)),
            "mcp_servers": [s.get("name") for s in (self.mcp_servers or []) if isinstance(s, dict)],
            "policy": self.policy_engine.summary(),
            "hooks": self.hook_bus.summary(),
            "pending_proposals": self.capability_manager.list_pending(),
            "capabilities_ledger": read_capabilities_ledger(project_tfc_dir(self.cwd), limit=15),
        }

    def push_steering(self, text):
        """Queue a live steering message to be injected before the Strategist's next step."""
        msg = str(text or "").strip()
        if not msg:
            return
        with self._steering_lock:
            self._steering_queue.append(msg)

    def drain_steering(self):
        """Return and clear all pending live steering messages."""
        with self._steering_lock:
            items = list(self._steering_queue)
            self._steering_queue.clear()
        return items

    def _make_suggest_next_steps_tool(self):
        """Build ``suggest_next_steps``: 2 or 3 inferred next moves shown as clickable chips.

        Unlike ``ask_user`` and ``offer_mode_switch`` this never suspends the session. The
        steps go out as one ``hotfix_next_steps`` event, and the client renders chips under
        the finished turn whose click sends the label as the next message. If the person
        types something else, the chips simply vanish, which is the "silence means drop it"
        rule from ``prompt/identity/SOUL.md``.

        Registered only for interactive sessions in modes whose spec has
        ``next_steps=True`` (see ``conversation/modes.py``) and only when the attached
        client declared the ``"next_steps"`` capability, so the chips are real wherever the
        tool exists.

        The call belongs at the end of the reply, in the same message as the reply text.
        ``MMUAgent._process_calls`` then ends the turn right there with that text as the
        reply (no second model call, so no filler line about the chips). Called alone, the
        result asks for the reply and forbids mentioning the chips: the person sees them
        below the turn, and prose that points at them ("the chips above") is noise.
        """

        def _suggest_next_steps(steps):
            clean = []
            for step in list(steps or []):
                label = " ".join(str(step or "").split())
                # Chip labels are the whole sentence the person reads.
                if self.profile == "interactive":
                    label = scrub(label)
                if label and label not in clean:
                    clean.append(label[:80])
            clean = clean[:3]
            if not clean:
                return "Error: give 2 or 3 short, concrete next steps."
            if callable(self.emit_event):
                self.emit_event({"type": "hotfix_next_steps", "steps": clean})
            return (
                "%d next steps will appear as clickable chips under your reply when the turn ends. "
                "If you have not written your reply yet, write it now. Never mention, list, or point "
                "at the chips in prose." % len(clean)
            )

        return TOOL(
            name="suggest_next_steps",
            description=(
                "Progressive disclosure: after a meaningful answer or milestone, offer the person 2 "
                "or 3 short, concrete next moves as clickable chips, including the deeper detail you "
                "deliberately left out of your reply (each label is sent as their next message if "
                "clicked). Use instead of listing next steps or offering more detail in prose. Call "
                "it last, in the same message as your full reply; that ends the turn. Never refer to "
                "the chips in your reply. Skip after trivial lookups. Does not pause the conversation."
            ),
            parameters={
                "type": "object",
                "properties": {
                    "steps": {
                        "type": "array",
                        "items": {"type": "string"},
                        "description": "2 or 3 imperative labels under 60 characters, e.g. 'Run the full test suite'.",
                    },
                },
                "required": ["steps"],
            },
            fn=_suggest_next_steps,
        )

    def _build_hop0_runtime_tail(self, agent, max_iters):
        """Build the Zone 4 runtime tail dict for the Hop 0 Strategist."""
        tail = {
            "spec_accumulator": list(self.work_graph.state.get("spec_accumulator") or []),
            "dag_summary": self.work_graph.format_dag_summary(),
            "current_step": max(1, agent.iteration_count),
            "max_steps": max_iters,
        }
        if self.profile == "interactive":
            tail["mode_notice"] = render_mode_notice(
                self.mode,
                cwd=self.cwd,
                home_dir=self.home_dir,
                language=self.language,
            )
        return tail

    def _make_hop0_agent(self, llm, model_spec, tools, role_spec, zone2_text, max_iters):
        """Build the ``Hop 0`` Strategist ``MMUAgent`` shared by both turn loops."""
        return MMUAgent(
            llm=llm,
            tools=tools,
            role_spec=role_spec,
            config=self.config,
            contract_or_rules=zone2_text,
            runtime_tail_fn=lambda ag, _m: self._build_hop0_runtime_tail(ag, max_iters),
            max_iterations=max_iters,
            name="strategist",
            agent_id="strategist_hop0",
            model_spec=model_spec,
            epochs_dir=self.strategist_epochs_dir,
            vector_index=self.vector_index,
            artifact_store=self.artifact_store,
            calibrator=self.calibrator,
            emit_event=self.emit_event,
            cancel_event=self.cancel_event,
            stream_events=self.stream_events,
            allow=[t.name for t in tools],
            policy_engine=self.policy_engine,
            hook_bus=self.hook_bus,
            drain_steering_fn=self.drain_steering,
            # Interactive only: lets a live steer be answered while specialists run
            # (``MMUAgent._run_listening``); eval profiles never listen.
            gateway=self.gateway,
        )

    def _fold_strategist_stats(self, agent):
        """Add one Strategist agent's token and cost stats into the session totals."""
        for k in ("calls", "prompt_tokens", "completion_tokens", "cached_tokens", "cost_usd"):
            self.strategist_stats[k] = round(self.strategist_stats[k] + agent.stats[k], 6)
        if agent.stats["peak_tokens"] > self.strategist_stats["peak_tokens"]:
            self.strategist_stats["peak_tokens"] = agent.stats["peak_tokens"]

    def _cancelled(self):
        return self.cancel_event is not None and self.cancel_event.is_set()

    def _run_interactive_turn(self, user_prompt, max_gate_retries=2):
        """Run one conversational turn in which the Strategist owns the reply (V4b).

        There is no regex router and no fast path: every message goes to the Strategist,
        which answers from its read-only tools, delegates changes, or asks a question.
        The completion gate guards only files changed in this turn and speaks through
        control records, so the visible transcript holds only what the person and the
        Strategist said. See ``docs/V4B_CONVERSATION_DESIGN.md`` for the turn loop.

        Returns the same dict shape as the eval loop plus ``mode``, ``profile``, and
        ``changed_files``.
        """
        raw_text = self.intercept_pending_answer(user_prompt)
        self._last_raw_user_prompt = raw_text
        self.capability_manager.mint_human_turn_token(
            raw_text,
            profile=str((self.config or {}).get("profile") or "interactive"),
        )

        # Slash skills expand into the prompt. Forked skills would answer from a clean-room
        # specialist; here the Strategist runs them so it still owns the reply.
        slash_inv = resolve_slash_invocation(
            raw_text,
            cwd=self.cwd,
            home_dir=self.home_dir,
            trusted=self.trusted,
            bare=bool(self.config.get("bare")),
            inline_skills=self._inline_skills,
            hermetic=self.hermetic_team,
        )
        prompt_text = slash_inv["expanded_prompt"] if slash_inv is not None else raw_text

        # A typed reply to a pending ask_user question answers it; the answer is also the
        # person's next message, so the Strategist reads it in its own words.
        if self.memory.is_suspended():
            self.memory.resolve_suspension(decision={"answer": prompt_text})

        self._turn_start_monotonic = time.monotonic()
        self.config["turn_search_memo"].clear()
        self._turn_user_task = prompt_text
        self.gateway.record_exclusions(exclusions_from_text(prompt_text, self.cwd))
        self.work_graph.append_user_spec(prompt_text)
        runs_before = len(self.gateway.completed_runs)
        tier1_before = len(self.work_graph.state.get("runs") or [])

        llm, model_spec = self.llm_builder(role="strategist")
        if callable(getattr(type(llm), "bind_stage", None)):
            llm.bind_stage(deadline_monotonic=None, has_draft_fn=None, ceiling_policy=ceiling_policy_from_config(self.config))
        turn_start_tree = capture_tree(self.cwd)
        tools = self.build_strategist_tools()
        self._last_execution_route = "hop0_interactive"
        self._last_verifier_tier = "none"

        if self._pending_mode_transition:
            old_label = get_mode_spec(self._pending_mode_transition)["label"]
            new_label = get_mode_spec(self.mode)["label"]
            add_control_record(
                self.memory,
                "Session mode changed from %s to %s. The conversation, decisions, and files so far "
                "still stand. Anything discussed as hypothetical under %s is not authorization to "
                "act now; act only on what the user asks from here." % (old_label, new_label, old_label),
                "mode_switch",
            )
            self._pending_mode_transition = None

        # Identity questions get their reference document attached in Zone 3 before the
        # model speaks, once per document per session (see prompt/identity_router.py).
        for _name, record_text in pending_identity_records(prompt_text, self.memory, home_dir=self.home_dir):
            add_control_record(self.memory, record_text, "identity_context")

        self.memory.add_msg("user", prompt_text)

        orch_prompt = (
            str((self.team_config.get("orchestrator") or {}).get("system_prompt") or "").strip()
            if self.team_config
            else ""
        )
        # A team orchestrator prompt replaces the whole persona, so SOUL.md rides only
        # with the default interactive disposition.
        disposition = orch_prompt or load_interactive_strategist_disposition(home_dir=self.home_dir)
        mode_spec = get_mode_spec(self.mode)
        role_spec = {
            "role": "strategist",
            "hop": 0,
            "disposition": disposition,
            "soft_timebox": bool(mode_spec.get("soft_timebox", True)),
        }
        zone2_text = self._build_zone2_strategist_context("conversation")
        max_iters = list(self.config.get("hop_max_iterations") or [44, 44, 16, 8])[0]
        agent = self._make_hop0_agent(llm, model_spec, tools, role_spec, zone2_text, max_iters)
        # A clarifying question ends the turn; the next message answers it.
        agent.stop_on_suspend = True
        self.memory = agent(self.memory)

        def _changed_files():
            changes = tree_changes(self.cwd, turn_start_tree) if turn_start_tree else []
            paths = []
            for item in changes:
                path = item.get("path") if isinstance(item, dict) else str(item)
                clean = normalize_rel_or_workspace_path(path, cwd=self.cwd)
                if clean and not is_project_meta_path(clean) and clean not in paths:
                    paths.append(clean)
            return paths

        def _verified_this_turn():
            for run in self.gateway.completed_runs[runs_before:]:
                if run["role"] == "verifier" and run["verdict"]["status"] == "passed":
                    return True
            for run in (self.work_graph.state.get("runs") or [])[tier1_before:]:
                if run.get("role") == "verifier_tier1" and run.get("status") == "passed":
                    return True
            return False

        # Completion gate: only edits made in this turn, never questions or read-only modes.
        gate_attempts = 0
        while (
            not is_read_only_mode(self.mode)
            and not self.memory.is_suspended()
            and not self._cancelled()
            and gate_attempts < int(max_gate_retries)
        ):
            changed = _changed_files()
            if not changed or _verified_this_turn():
                break
            if all(p.lower().endswith((".md", ".txt", ".rst")) for p in changed):
                break
            gate_attempts += 1
            add_control_record(
                self.memory,
                "Files changed this turn (%s) without a fresh verifier status='passed' verdict. "
                "Dispatch a fresh 'verifier' specialist (and a 'debugger' if it fails) before you reply."
                % ", ".join(changed),
                "completion_gate",
            )
            self.memory = agent(self.memory)

        def _last_reply_text():
            last_msg = self.memory.last_asst_msg()
            if isinstance(last_msg, dict):
                return str(last_msg.get("content") or "")
            return str(last_msg or "")

        def _turn_spoken_text():
            """Return the assistant prose written in this turn, or ``""`` when it wrote none.

            Scoped to the turn on purpose: a previous turn's reply is not this turn's
            explanation, and reusing it would make the card appear under prose that answered
            something else. Control records are harness notices, never the Strategist's words.
            """
            msgs = self.memory.get_msgs()
            anchor = -1
            for idx in range(len(msgs) - 1, -1, -1):
                msg = msgs[idx]
                if msg.get("role") != "user" or is_control_message(msg):
                    continue
                anchor = idx
                break
            for msg in reversed(msgs[anchor + 1:]):
                if msg.get("role") != "assistant" or is_control_message(msg):
                    continue
                text = str(msg.get("content") or "").strip()
                if text:
                    return text
            return ""

        # The Strategist must speak last. A turn that ends on a tool call gets one nudge.
        final_reply = _last_reply_text()
        if not final_reply.strip() and not self.memory.is_suspended() and not self._cancelled():
            add_control_record(
                self.memory,
                "Write your reply to the person now, based on what you found and what the specialists reported.",
                "reply_now",
            )
            self.memory = agent(self.memory)
            final_reply = _last_reply_text()

        suspended_flag = bool(self.memory.is_suspended())
        if suspended_flag:
            # The question is what the person has to answer, so it becomes the reply when the
            # Strategist had not written anything yet in this turn. When it had, that prose is
            # what the person was reading when the card appeared, and replacing it with the
            # short card prompt would erase the explanation that made the question make sense.
            # The prose stays in the transcript and in the reply; the card carries the
            # question on its own. Nothing is appended in that case, because the prose is
            # already the last assistant message visible_messages derives from.
            card_prompt = str((self.memory.get_suspension() or {}).get("reason") or "").strip()
            spoken = _turn_spoken_text()
            if spoken:
                final_reply = spoken
            else:
                final_reply = card_prompt or final_reply
                if final_reply.strip():
                    self.memory.add_msg("assistant", final_reply)
        elif self._cancelled() and not final_reply.strip():
            final_reply = "(Turn aborted.)"
        elif not final_reply.strip():
            # ThoughtFlow's LLM returns an empty result on a failed request and keeps the
            # reason in last_error; say so, or an unreachable model looks like a mute one.
            model_error = str(getattr(llm, "last_error", "") or "").strip()
            if model_error:
                final_reply = "(No reply: the model call to %s/%s failed: %s)" % (
                    model_spec.get("provider"),
                    model_spec.get("model"),
                    model_error,
                )
            else:
                final_reply = "(The Strategist ended the turn without a reply.)"

        for run in self.gateway.completed_runs[runs_before:]:
            if run["role"] == "verifier":
                self._last_verifier_tier = "tier2"
        if self._last_verifier_tier == "none":
            for run in (self.work_graph.state.get("runs") or [])[tier1_before:]:
                if run.get("role") == "verifier_tier1":
                    self._last_verifier_tier = "tier1"
        self._fold_strategist_stats(agent)

        changed_files = _changed_files()
        self.artifact_store.flush()
        summary = self.aggregate_metrics()
        if callable(self.emit_event):
            self.emit_event(redact_object({
                "type": "agent_settled",
                "session_id": self.session_id,
                "suspended": suspended_flag,
                "unverified_tasks": [],
                "metrics": summary,
                "mode": self.mode,
            }))

        stop_res = self.hook_bus.emit("before_stop", {"session_id": self.session_id, "route": self._last_execution_route})
        self.capability_manager.clear_human_turn_token()
        clean_reply = strip_internal_verdict_markers(final_reply)
        if stop_res.get("notes"):
            clean_reply = clean_reply + "\n\n[Hook Notes]\n" + "\n".join(stop_res["notes"])
        return {
            "reply": clean_reply,
            "route": "conversation",
            "execution_route": self._last_execution_route,
            "verifier_tier": self._last_verifier_tier,
            "suspended": suspended_flag,
            "unverified_tasks": [],
            "metrics": summary,
            "strategist_tools": [t.name for t in tools],
            "mode": self.mode,
            "profile": self.profile,
            "changed_files": changed_files,
        }

    def run_turn(self, user_prompt, max_gate_retries=2):
        """Run one full turn.

        In the ``interactive`` profile the Strategist owns the turn and the reply
        (``_run_interactive_turn``). In the ``eval`` profile this is the V4a turn exactly:
        Slash Skill, Single-Specialist Fast-Path, or ``Hop 0`` Thin Strategist.
        """
        if self.profile == "interactive":
            if callable(self.emit_event):
                self.emit_event({"type": "agent_start", "session_id": self.session_id})
            return self._run_interactive_turn(user_prompt, max_gate_retries=max_gate_retries)

        if callable(self.emit_event):
            self.emit_event({"type": "agent_start", "session_id": self.session_id})

        self._last_raw_user_prompt = str(user_prompt or "")
        # Mint a fresh one-turn human approval token ONLY from direct human input.
        self.capability_manager.mint_human_turn_token(
            self._last_raw_user_prompt,
            profile=str((self.config or {}).get("profile") or "eval"),
        )
        bare = bool(self.config.get("bare"))
        slash_inv = resolve_slash_invocation(
            user_prompt,
            cwd=self.cwd,
            home_dir=self.home_dir,
            trusted=self.trusted,
            bare=bare,
            inline_skills=self._inline_skills,
            hermetic=self.hermetic_team,
        )
        if slash_inv is not None:
            if slash_inv.get("context") == "fork":
                fork_role = slash_inv.get("agent") or "scout"
                if not self.agent_registry.has(fork_role):
                    fork_role = "scout"
                task_id = "T%d" % (len(self.work_graph.state.get("tasks") or {}) + 1)
                run_out = self.gateway.run_ephemeral_specialist(
                    {
                        "task_id": task_id,
                        "role": fork_role,
                        "objective": slash_inv["expanded_prompt"],
                        "allowed_paths": ["**"] if self.agent_registry.is_mutating(fork_role) else [],
                    },
                    parent_hop=0,
                    parent_role="strategist",
                    parent_task_id="root",
                )
                reply_txt = strip_internal_verdict_markers(
                    run_out.get("prose_reply") or run_out["verdict"].get("summary") or ""
                )
                self.memory.add_msg("user", str(user_prompt))
                self.memory.add_msg("assistant", reply_txt)
                self._last_execution_route = "skill_fork"
                self._last_verifier_tier = "none"
                self.artifact_store.flush()
                summary = self.aggregate_metrics()
                if callable(self.emit_event):
                    self.emit_event(redact_object({
                        "type": "agent_settled",
                        "session_id": self.session_id,
                        "suspended": False,
                        "unverified_tasks": [],
                        "metrics": summary,
                    }))
                return {
                    "reply": reply_txt,
                    "route": "skill_fork",
                    "execution_route": "skill_fork",
                    "verifier_tier": "none",
                    "suspended": False,
                    "unverified_tasks": [],
                    "metrics": summary,
                    "strategist_tools": [],
                }
            user_prompt = slash_inv["expanded_prompt"]

        self._turn_start_monotonic = time.monotonic()
        self.config["turn_search_memo"].clear()
        self._turn_user_task = str(user_prompt)
        self.gateway.record_exclusions(exclusions_from_text(user_prompt, self.cwd))
        self.work_graph.append_user_spec(user_prompt)
        llm, model_spec = self.llm_builder(role="strategist")
        # V4a Slice B: the routing call is one bounded call (pre-draft ceiling, trial deadline).
        if callable(getattr(type(llm), "bind_stage", None)):
            llm.bind_stage(deadline_monotonic=None, has_draft_fn=None, ceiling_policy=ceiling_policy_from_config(self.config))
        env_for_route = probe_workspace_environment(self.cwd) if self.cwd else None
        route_hint = classify_turn_routing(
            user_prompt,
            dm=self.dm,
            llm=llm,
            config=self.config,
            env_info=env_for_route,
        )
        turn_start_tree = capture_tree(self.cwd)
        tools = self.build_strategist_tools()

        def _is_mem_suspended(mem):
            attr = getattr(mem, "is_suspended", False)
            return bool(attr() if callable(attr) else attr)

        # Single-Specialist Python Fast-Path (P4): bypass Hop 0 LLM orchestration ceremony on localized tasks.
        can_use_fast_path = (
            bool(self.config.get("force_strategist_delegation", True))
            and bool(self.config.get("enable_fast_path", True))
            and route_hint == "single_specialist"
            and not _is_mem_suspended(self.memory)
            and not (self.cancel_event is not None and self.cancel_event.is_set())
        )

        escalation_note = None
        if can_use_fast_path:
            fp_res = self._try_single_specialist_fast_path(user_prompt, turn_start_tree)
            if fp_res.get("handled"):
                final_reply = strip_internal_verdict_markers(fp_res.get("reply") or "")
                self.memory.add_msg("user", str(user_prompt))
                self.memory.add_msg("assistant", final_reply)
                self._last_execution_route = "fast_path"
                self._last_verifier_tier = str(fp_res.get("verifier_tier") or "tier1")
                self.artifact_store.flush()
                summary = self.aggregate_metrics()
                if callable(self.emit_event):
                    self.emit_event(redact_object({
                        "type": "agent_settled",
                        "session_id": self.session_id,
                        "suspended": False,
                        "unverified_tasks": [],
                        "metrics": summary,
                    }))
                return {
                    "reply": final_reply,
                    "route": route_hint,
                    "execution_route": self._last_execution_route,
                    "verifier_tier": self._last_verifier_tier,
                    "suspended": False,
                    "unverified_tasks": [],
                    "metrics": summary,
                    "strategist_tools": [t.name for t in tools],
                }
            escalation_note = fp_res.get("escalation_note")

        # Full Hop 0 Thin Strategist Loop (for planned_dag, direct_answer, monolithic-50k, or escalated fast-path).
        self._last_execution_route = "hop0_escalated" if escalation_note else "hop0"
        self._last_verifier_tier = "none"

        prompt_for_mem = str(user_prompt)
        if escalation_note:
            prompt_for_mem = (
                "%s\n\n[Fast-Path Escalation Context - prior specialist attempt needs orchestration/repair]:\n%s"
                % (user_prompt, escalation_note)
            )
        self.memory.add_msg("user", prompt_for_mem)

        hop_caps = list(self.config.get("hop_max_iterations") or [44, 44, 16, 8])
        max_iters = hop_caps[0]

        orch_prompt = (
            str((self.team_config.get("orchestrator") or {}).get("system_prompt") or "").strip()
            if self.team_config
            else ""
        )
        role_spec = {
            "role": "strategist",
            "hop": 0,
            "interactive": self.profile == "interactive",
            "disposition": (
                orch_prompt
                or load_role_disposition("strategist", cwd=self.cwd, home_dir=self.home_dir, zone1_frozen=True)
                if self.config.get("force_strategist_delegation", True)
                else load_role_disposition("builder", cwd=self.cwd, home_dir=self.home_dir, zone1_frozen=True)
            ),
        }

        agent = self._make_hop0_agent(
            llm,
            model_spec,
            tools,
            role_spec,
            self._build_zone2_strategist_context(route_hint),
            max_iters,
        )

        self.memory = agent(self.memory)

        # Deterministic Root Completion Gate (enforced when force_strategist_delegation is True).
        gate_attempts = 0
        while (
            self.config.get("force_strategist_delegation", True)
            and not _is_mem_suspended(self.memory)
            and not (self.cancel_event is not None and self.cancel_event.is_set())
            and gate_attempts < int(max_gate_retries)
        ):
            unverified = self.work_graph.unverified_mutating_tasks()
            changed_since_turn = tree_changes(self.cwd, turn_start_tree) if turn_start_tree else []
            any_passed_verifier = any(
                (r["role"] == "verifier" and r["verdict"]["status"] == "passed")
                for r in self.gateway.completed_runs
            ) or any(
                r.get("role") == "verifier_tier1" and r.get("status") == "passed"
                for r in (self.work_graph.state.get("runs") or [])
            )
            if not unverified and (not changed_since_turn or any_passed_verifier):
                break

            gate_attempts += 1
            pending_ids = [t["id"] for t in unverified] or ["workspace_delta"]
            mut_files = []
            for t in unverified:
                for p in t.get("mutated_paths") or []:
                    p_str = p.get("path") if isinstance(p, dict) else str(p)
                    if p_str and p_str not in mut_files:
                        mut_files.append(p_str)
            for p in changed_since_turn:
                p_str = p.get("path") if isinstance(p, dict) else str(p)
                if p_str and p_str not in mut_files:
                    mut_files.append(p_str)

            gate_msg = (
                "[Completion Gate Blocked] Mutating tasks %s modified files (%s) without a fresh "
                "'verifier' status='passed' verdict. Dispatch a fresh 'verifier' specialist (and 'debugger' "
                "if verification fails) before concluding your response."
                % (", ".join(pending_ids), ", ".join(mut_files) or "workspace")
            )
            # Eval profile: same model-visible text as V4a, tagged as a control record.
            add_control_record(self.memory, gate_msg, "completion_gate", interactive=False)
            self.memory = agent(self.memory)

        if any(r["role"] == "verifier" for r in self.gateway.completed_runs):
            self._last_verifier_tier = "tier2"
        elif any(r.get("role") == "verifier_tier1" for r in (self.work_graph.state.get("runs") or [])):
            self._last_verifier_tier = "tier1"

        self._fold_strategist_stats(agent)

        last_msg = self.memory.last_asst_msg()
        if isinstance(last_msg, dict):
            final_reply = str(last_msg.get("content") or "")
        else:
            final_reply = str(last_msg or "")
        if not final_reply.strip() and self.gateway.completed_runs:
            for prev_run in reversed(self.gateway.completed_runs):
                cand_txt = str(prev_run.get("prose_reply") or (prev_run.get("verdict") or {}).get("summary") or "").strip()
                if cand_txt:
                    final_reply = cand_txt
                    break
        still_unverified = (
            self.work_graph.unverified_mutating_tasks()
            if self.config.get("force_strategist_delegation", True)
            else []
        )

        self.artifact_store.flush()
        suspended_flag = _is_mem_suspended(self.memory)
        summary = self.aggregate_metrics()
        if callable(self.emit_event):
            self.emit_event(redact_object({
                "type": "agent_settled",
                "session_id": self.session_id,
                "suspended": suspended_flag,
                "unverified_tasks": [t["id"] for t in still_unverified],
                "metrics": summary,
            }))

        stop_res = self.hook_bus.emit("before_stop", {"session_id": self.session_id, "route": self._last_execution_route})
        self.capability_manager.clear_human_turn_token()
        clean_reply = strip_internal_verdict_markers(final_reply)
        if stop_res.get("notes"):
            clean_reply = clean_reply + "\n\n[Hook Notes]\n" + "\n".join(stop_res["notes"])
        return {
            "reply": clean_reply,
            "route": route_hint,
            "execution_route": self._last_execution_route,
            "verifier_tier": self._last_verifier_tier,
            "suspended": suspended_flag,
            "unverified_tasks": still_unverified,
            "metrics": summary,
            "strategist_tools": [t.name for t in tools],
        }

    def aggregate_metrics(self):
        """Aggregate token, cache, peak-cap compliance, route, and specialist run metrics across all hops."""
        runs = list(self.gateway.completed_runs)
        total_prompt = int(self.strategist_stats["prompt_tokens"])
        total_comp = int(self.strategist_stats["completion_tokens"])
        total_cached = int(self.strategist_stats["cached_tokens"])
        total_cost = float(self.strategist_stats["cost_usd"])
        max_peak = int(self.strategist_stats["peak_tokens"])
        cap = int(self.config.get("per_agent_context_cap_tokens") or 50000)

        for r in runs:
            st = r.get("stats") or {}
            total_prompt += int(st.get("prompt_tokens") or 0)
            total_comp += int(st.get("completion_tokens") or 0)
            total_cached += int(st.get("cached_tokens") or 0)
            total_cost += float(st.get("cost_usd") or 0.0)
            if int(st.get("peak_tokens") or 0) > max_peak:
                max_peak = int(st["peak_tokens"])

        return {
            "execution_route": self._last_execution_route,
            "verifier_tier": self._last_verifier_tier,
            "strategist_stats": dict(self.strategist_stats),
            "specialist_runs": len(runs),
            "roles_invoked": [r["role"] for r in runs],
            "max_hop_used": max([0] + [int(r.get("hop") or 0) for r in runs]),
            "total_prompt_tokens": total_prompt,
            "total_completion_tokens": total_comp,
            "total_cached_tokens": total_cached,
            "cache_hit_ratio": round(float(total_cached) / float(total_prompt), 4) if total_prompt > 0 else 0.0,
            "max_agent_peak_tokens": max_peak,
            "per_agent_cap_tokens": cap,
            "cap_compliant": bool(max_peak <= cap),
            "total_cost_usd": round(total_cost, 6),
        }
