"""V7g Craft Finish: spend the finish budget on patch completeness instead of the critic.

V7A closes a repository-tier (Lane B) build with the completion critic, which mostly asks
"does this match the spec?". The judge-quality term of the score asks a different question:
"would a maintainer merge this?". A patch can satisfy the spec and still miss a call site of
the function it changed, ignore an edge case the task implies, or not fit the surrounding
code. Craft Finish answers that question with two cheap passes that replace the critic:

1. A deterministic reference sweep. Take the symbols the diff changed, find where else the
   repository mentions them (outside the changed lines and outside tests), and hand that list
   to the warm builder once: update each site or dismiss it in one line.
2. A single tool-less review of the final diff that returns at most a few findings, each of
   which the warm builder may apply once.

Both passes are guarded by the Tier-1 rollback pattern the repair loop already uses: if a
pass turns a passing Tier-1 into a failing one, the workspace is restored to the snapshot
taken just before it. A failing Tier-1 never reaches this module; it keeps V7A's repair path.

``roles.strategist`` imports this module at the top, so this module imports from
``roles.strategist`` only inside function bodies, to avoid an import cycle.

The kill switch is the config key ``enable_craft_finish``. With it ``False``, none of the
code here runs and ``run_verify_repair_rounds`` behaves exactly as in V7A.
"""

import fnmatch
import json
import os
import re
import subprocess
import time

from hotfix_harness.config import trial_tokens_used
from hotfix_harness.graph.undo import diff_unified_since_tree, restore_tree, snapshot_tree
from hotfix_harness.roles.stage_clock import remaining_after, remaining_tokens_after, stage_deadline, stage_token_cap


# Words that name too many unrelated things to be a useful reference-sweep key.
_SKIPPED_SYMBOLS = frozenset(["main", "test", "init", "run", "get", "set", "setup"])

# One regex per language family. Each captures the declared name in group 1.
_PYTHON_DEF_RE = re.compile(r"^\s*(?:async\s+def|def|class)\s+([A-Za-z_][A-Za-z0-9_]*)")
_PYTHON_CONST_RE = re.compile(r"^([A-Z][A-Z0-9_]*)\s*=(?!=)")
_JS_FUNCTION_RE = re.compile(r"\bfunction\s*\*?\s*([A-Za-z_$][A-Za-z0-9_$]*)\s*\(")
_JS_ARROW_RE = re.compile(r"\b(?:const|let|var)\s+([A-Za-z_$][A-Za-z0-9_$]*)\s*=\s*(?:async\s*)?\(")
_GO_FUNC_RE = re.compile(r"^\s*func\s+(?:\([^)]*\)\s*)?([A-Za-z_][A-Za-z0-9_]*)")
_RUST_FN_RE = re.compile(r"\bfn\s+([A-Za-z_][A-Za-z0-9_]*)\s*[(<]")
_SYMBOL_PATTERNS = (
    _PYTHON_DEF_RE,
    _PYTHON_CONST_RE,
    _JS_FUNCTION_RE,
    _JS_ARROW_RE,
    _GO_FUNC_RE,
    _RUST_FN_RE,
)

_HUNK_RE = re.compile(r"^@@ -\d+(?:,\d+)? \+(\d+)(?:,(\d+))? @@(.*)$")

# Directories that never hold code worth updating by hand.
_EXCLUDED_DIRS = frozenset(["node_modules", ".venv", "vendor", "dist", "build", ".git"])
_TEST_DIRS = frozenset(["test", "tests"])
_TEST_FILE_PATTERNS = ("test_*", "*_test.*", "*.spec.*")

# Largest file the no-git fallback walk will read, in bytes.
_WALK_MAX_FILE_BYTES = 1000000
_REVIEW_DIFF_CHARS = 24000

CRAFT_REVIEW_SYSTEM_PROMPT = (
    "You are a senior reviewer reading a patch for the task below. You cannot run anything.\n"
    "Return at most five findings, only for real problems a careful maintainer would ask to fix before merging:\n"
    "an unfinished code path or call site, an edge case the task implies but the patch ignores,\n"
    "code that does not fit the surrounding structure or style, or unclear naming.\n"
    "Do not ask for tests, documentation, or changelog entries. Do not restate the task.\n"
    "If the patch is complete, return an empty list.\n"
    'Reply with JSON only: {"findings": [{"file": "path", "line": 123, "change": "one sentence"}]}'
)


def resolve_close_lane(gateway, lane):
    """Return the workspace lane the close stage should use.

    A caller that already knows the lane (the fast path) passes it and gets it back. A caller
    that does not (the interactive verified-build workflow passes none) gets the lane that
    workspace shape alone selects, the same way the fast path would have chosen it.

    Examples::

        resolve_close_lane(gateway, "B")   # -> "B"
        resolve_close_lane(gateway, "")    # -> "A", "B", or "T" from the workspace
    """
    if lane:
        return lane
    cwd = getattr(gateway, "cwd", None)
    if not cwd:
        return ""
    from hotfix_harness.roles.strategist import probe_workspace_environment, select_workspace_lane

    env_info = probe_workspace_environment(cwd)
    chosen_lane, _reason = select_workspace_lane(env_info, True, getattr(gateway, "config", None))
    return chosen_lane


def craft_active(config, lane):
    """Return True when Craft Finish is enabled and ``lane`` is one of ``craft_lanes``.

    ``enable_craft_finish`` is the kill switch. Lane A (small workspaces) is not in the
    default ``craft_lanes``, so it keeps V7A's critic path untouched.
    """
    cfg = config or {}
    if not bool(cfg.get("enable_craft_finish", True)):
        return False
    lanes = cfg.get("craft_lanes")
    if lanes is None:
        lanes = ["B"]
    return str(lane or "") in [str(item) for item in lanes]


def apply_advisory_lease(derived, objective):
    """Turn Scout's narrowed path lease into a hint inside a whole-workspace lease.

    A narrow lease stops the builder from touching the call sites Scout did not list, which
    is exactly the class of miss Craft Finish exists to fix. The narrowed paths move into the
    objective as a "likely files" block and the lease itself becomes ``["**"]``.
    ``acceptance_checks`` and ``verify_recipe`` stay on the caller's side of the contract.
    ``non_goals`` is derived by the caller with ``advisory=True`` in
    ``_derive_builder_lease_from_scout_map`` so its "stay within the lease" sentence is
    already worded as advice. Protected baseline tests stay protected through the write
    guard's own protected-path manifest, not through the lease.

    Returns ``(allowed_paths, objective_with_hint)``. When Scout did not narrow anything
    (the lease is already ``["**"]``) there is nothing to hint and the objective is unchanged.
    """
    narrowed = [str(path) for path in (derived or {}).get("allowed_paths") or [] if str(path).strip()]
    if not narrowed or narrowed == ["**"]:
        return ["**"], objective
    lines = "\n".join("- %s" % path for path in narrowed)
    hint = (
        "## Likely files (advisory, not a limit)\n"
        "Scout expects the change to live in these paths. You may edit any other file the task "
        "requires, for example a caller of a function you change.\n%s" % lines
    )
    return ["**"], "%s\n\n%s" % (objective, hint)


# Reasons carried by ``hotfix_craft_fallback``. One event per turn, only when Craft Finish was
# eligible (kill switch on, lane in ``craft_lanes``) and did not decide the turn:
#   tier1_not_passed   Tier-1 never passed, so the loop ended on V7A's repair path.
#   no_budget          the time or token guard ended the turn before the close ran.
#   no_verifier_role   no verifier role is configured, so no reviewer model exists.
#   craft_exception    craft_finish raised; the turn continued on V7A's critic close.
CRAFT_FALLBACK_REASONS = ("tier1_not_passed", "no_budget", "no_verifier_role", "craft_exception")


def emit_craft_fallback(gateway, task_id, reason, round_no=1, detail=""):
    """Emit ``hotfix_craft_fallback`` so an eligible turn that skipped Craft Finish is visible.

    The eval harness reads the headless JSONL stream and must be able to tell a Craft Finish
    turn (``hotfix_craft_close`` present) from one that fell back to V7A (this event present).
    ``reason`` is one of ``CRAFT_FALLBACK_REASONS``; ``detail`` is a short free-text note such
    as an exception type name. The caller guarantees at most one call per turn.
    """
    gateway._emit({
        "type": "hotfix_craft_fallback",
        "task_id": task_id,
        "reason": reason,
        "round": int(round_no),
        "detail": str(detail or "")[:200],
    })


def _strip_diff_prefix(line):
    """Return a diff body line without its leading ``+`` or ``-`` marker."""
    return line[1:] if line and line[0] in "+-" else line


def changed_symbols_from_diff(diff_text, max_symbols):
    """Collect the names of functions, classes, and constants a unified diff touches.

    Looks at every ``+`` and ``-`` line and at the context text after each ``@@`` hunk
    header (which names the enclosing definition). Recognized declarations: Python ``def``,
    ``async def``, ``class`` and top-level ``UPPER_NAME =``; JS/TS ``function NAME`` and
    ``const|let|var NAME = (async) (``; Go ``func (recv) NAME``; Rust ``fn NAME``.

    Names shorter than three characters, dunder names, and ``main, test, init, run, get, set,
    setup`` are skipped because they match too much to be worth sweeping. The result is
    de-duplicated in first-seen order and capped at ``max_symbols``.
    """
    names = []
    for raw_line in str(diff_text or "").splitlines():
        if raw_line.startswith("+++") or raw_line.startswith("---"):
            continue
        candidate_texts = []
        hunk = _HUNK_RE.match(raw_line)
        if hunk:
            candidate_texts.append(hunk.group(3).strip())
        elif raw_line.startswith("+") or raw_line.startswith("-"):
            candidate_texts.append(_strip_diff_prefix(raw_line))
        for text in candidate_texts:
            for pattern in _SYMBOL_PATTERNS:
                found = pattern.search(text)
                if not found:
                    continue
                name = found.group(1)
                if len(name) < 3:
                    continue
                if name.startswith("__") and name.endswith("__"):
                    continue
                if name in _SKIPPED_SYMBOLS:
                    continue
                if name not in names:
                    names.append(name)
    return names[: max(0, int(max_symbols))]


def changed_line_ranges(diff_text):
    """Return ``{path: [(start, end), ...]}`` in new-file line numbers from a unified diff.

    Built from the ``@@ -a,b +c,d @@`` hunk headers. Pure deletions (``d == 0``) add no
    range because no new-file line changed, and deleted files (``+++ /dev/null``) are skipped.
    """
    ranges = {}
    current_path = None
    for raw_line in str(diff_text or "").splitlines():
        if raw_line.startswith("+++ "):
            target = raw_line[4:].split("\t", 1)[0].strip()
            if target == "/dev/null":
                current_path = None
            else:
                current_path = target[2:] if target.startswith("b/") else target
            continue
        hunk = _HUNK_RE.match(raw_line)
        if not hunk or current_path is None:
            continue
        start = int(hunk.group(1))
        count = int(hunk.group(2)) if hunk.group(2) is not None else 1
        if count <= 0:
            continue
        ranges.setdefault(current_path, []).append((start, start + count - 1))
    return ranges


def _is_excluded_site(rel_path):
    """Return True when a reference hit is in a test, vendored, or generated location."""
    normalized = str(rel_path or "").replace("\\", "/").lstrip("./")
    parts = normalized.split("/")
    for folder in parts[:-1]:
        if folder in _EXCLUDED_DIRS or folder in _TEST_DIRS:
            return True
    base = parts[-1].lower()
    for pattern in _TEST_FILE_PATTERNS:
        if fnmatch.fnmatch(base, pattern):
            return True
    return False


def _inside_changed_range(rel_path, line_no, changed_ranges):
    """Return True when ``rel_path:line_no`` falls inside a changed hunk."""
    for start, end in (changed_ranges or {}).get(rel_path) or []:
        if start <= line_no <= end:
            return True
    return False


def _git_grep_hits(cwd, name, timeout_s):
    """Return ``(path, line, text)`` hits of whole-word ``name`` from ``git grep``, or None on failure."""
    command = ["git", "grep", "-n", "-w", "-I", "-F", "--no-color", "-e", name]
    try:
        proc = subprocess.run(
            command,
            cwd=cwd,
            capture_output=True,
            text=True,
            timeout=max(0.5, timeout_s),
        )
    except (OSError, subprocess.TimeoutExpired):
        return None
    if proc.returncode not in (0, 1):
        return None
    hits = []
    for raw_line in (proc.stdout or "").splitlines():
        pieces = raw_line.split(":", 2)
        if len(pieces) < 3 or not pieces[1].isdigit():
            continue
        hits.append((pieces[0], int(pieces[1]), pieces[2]))
    return hits


def _walk_hits(cwd, name, deadline):
    """Return whole-word hits of ``name`` from a bounded ``os.walk`` (used when there is no git)."""
    word = re.compile(r"(?<![A-Za-z0-9_$])%s(?![A-Za-z0-9_$])" % re.escape(name))
    hits = []
    for folder, dirs, files in os.walk(cwd):
        dirs[:] = [d for d in dirs if d not in _EXCLUDED_DIRS and not d.startswith(".")]
        for filename in files:
            if time.monotonic() > deadline:
                return hits
            full = os.path.join(folder, filename)
            try:
                if os.path.getsize(full) > _WALK_MAX_FILE_BYTES:
                    continue
                with open(full, "r", encoding="utf-8") as handle:
                    for line_no, text in enumerate(handle, start=1):
                        if word.search(text):
                            hits.append((os.path.relpath(full, cwd), line_no, text.rstrip("\n")))
            except (OSError, UnicodeDecodeError):
                continue
    return hits


def find_reference_sites(cwd, names, changed_ranges, max_sites, wall_s):
    """Find other places in the repository that mention the changed symbols.

    For each name this runs ``git grep -n -w -I`` (a bounded ``os.walk`` when ``cwd`` has no
    ``.git``) and drops hits that are inside the changed hunks (the builder already wrote
    those), under ``test`` or ``tests`` directories or in ``test_*``, ``*_test.*``, and
    ``*.spec.*`` files (tests are not call sites to hand-edit), and under ``node_modules``,
    ``.venv``, ``vendor``, ``dist``, ``build``, and ``.git``.

    Returns up to ``max_sites`` dicts ``{"path", "line", "text", "symbol"}``. The whole call
    respects one wall budget of ``wall_s`` seconds.
    """
    deadline = time.monotonic() + float(wall_s)
    sites = []
    seen = set()
    has_git = os.path.exists(os.path.join(cwd, ".git"))
    for name in names or []:
        if len(sites) >= int(max_sites) or time.monotonic() >= deadline:
            break
        hits = None
        if has_git:
            hits = _git_grep_hits(cwd, name, deadline - time.monotonic())
        if hits is None:
            hits = _walk_hits(cwd, name, deadline)
        for rel_path, line_no, text in hits:
            if len(sites) >= int(max_sites):
                break
            if _is_excluded_site(rel_path):
                continue
            if _inside_changed_range(rel_path, line_no, changed_ranges):
                continue
            key = (rel_path, line_no)
            if key in seen:
                continue
            seen.add(key)
            sites.append({"path": rel_path, "line": line_no, "text": text.strip()[:200], "symbol": name})
    return sites


def parse_craft_findings(raw_reply, max_findings=5):
    """Parse the reviewer's JSON reply into at most ``max_findings`` normalized findings.

    Tolerant by design: the reply may carry prose or code fences around the JSON object, and
    malformed or off-schema output means "no findings" rather than an error, because a review
    that cannot be read must never block a build that already passed Tier-1.

    Each finding is ``{"file": str, "line": int or None, "change": str}``; entries without a
    ``change`` sentence are dropped.
    """
    text = str(raw_reply or "").strip()
    if not text or "{" not in text:
        return []
    from thoughtflow._util import extract_balanced_json

    blob = extract_balanced_json(text[text.find("{"):])
    if not blob:
        return []
    try:
        parsed = json.loads(blob)
    except ValueError:
        return []
    items = parsed.get("findings") if isinstance(parsed, dict) else None
    if not isinstance(items, list):
        return []
    findings = []
    for item in items:
        if not isinstance(item, dict):
            continue
        change = str(item.get("change") or "").strip()
        if not change:
            continue
        line_value = item.get("line")
        line_no = int(line_value) if isinstance(line_value, int) and not isinstance(line_value, bool) else None
        findings.append({"file": str(item.get("file") or "").strip(), "line": line_no, "change": change})
        if len(findings) >= int(max_findings):
            break
    return findings


def run_craft_review(gateway, task_text, diff_text, deadline, token_limit, verifier_role="verifier"):
    """Ask the tool-less reviewer for findings on ``diff_text`` in one model call.

    Mirrors the completion critic's zero-tool fallback path: one ``MMUAgent`` built only to
    carry the model and its accounting, one ``llm.chat`` call with a low-reasoning JSON
    parameter set, and a tolerant parse. The diff is truncated at 24000 characters like the
    critic's. Any exception from the call means no findings.

    Returns ``{"findings": [...], "reply": raw_text}``.
    """
    from hotfix_harness.roles.mmu_agent import MMUAgent
    from hotfix_harness.roles.strategist import _critic_synthesis_params

    cfg = gateway.config or {}
    review_diff = str(diff_text or "")
    if len(review_diff) > _REVIEW_DIFF_CHARS:
        review_diff = review_diff[:_REVIEW_DIFF_CHARS].rstrip() + "\n... [diff truncated at %d chars]" % _REVIEW_DIFF_CHARS
    llm, model_spec = gateway.llm_builder(role=verifier_role or "verifier")
    reviewer = MMUAgent(
        llm=llm,
        tools=[],
        role_spec={"role": "verifier", "hop": 1, "disposition": CRAFT_REVIEW_SYSTEM_PROMPT},
        config=cfg,
        max_iterations=1,
        name="craft_reviewer",
        agent_id="craft_reviewer",
        model_spec=model_spec,
        calibrator=getattr(gateway, "calibrator", None),
        emit_event=getattr(gateway, "emit_event", None),
        cancel_event=getattr(gateway, "cancel_event", None),
        allow=[],
        stage_deadline_monotonic=deadline,
        stage_token_limit=token_limit,
    )
    messages = [
        {"role": "system", "content": CRAFT_REVIEW_SYSTEM_PROMPT},
        {
            "role": "user",
            "content": "## Task\n%s\n\n## Patch\n```diff\n%s\n```" % (task_text, review_diff or "(empty diff)"),
        },
    ]
    params = _critic_synthesis_params(model_spec, max_tokens=int(cfg.get("craft_review_max_tokens", 2048)))
    raw_reply = ""
    try:
        response = reviewer.llm.chat(messages, tools=None, params=params)
        if isinstance(response, dict):
            raw_reply = str(response.get("content") or "").strip()
        else:
            raw_reply = str(response or "").strip()
    except Exception:
        return {"findings": [], "reply": ""}
    findings = parse_craft_findings(raw_reply, max_findings=int(cfg.get("craft_max_findings", 5)))
    return {"findings": findings, "reply": raw_reply}


def _format_sites(sites):
    """Render swept reference sites as a bulleted list for the warm builder."""
    return "\n".join("- %s:%d  `%s`  (%s)" % (s["path"], s["line"], s["text"], s["symbol"]) for s in sites)


def _format_findings(findings):
    """Render review findings as a bulleted list for the warm builder."""
    rows = []
    for item in findings:
        where = item["file"] or "(unspecified file)"
        if item.get("line"):
            where = "%s:%d" % (where, item["line"])
        rows.append("- %s: %s" % (where, item["change"]))
    return "\n".join(rows)


def _guarded_warm_step(gateway, warm_handle, prompt, tier1_fn, max_iters, stage, deadline, token_cap):
    """Run one warm-builder continuation under the Tier-1 rollback guard.

    Takes a workspace snapshot and a Tier-1 reading, continues the warm builder with
    ``prompt``, then reads Tier-1 again. If Tier-1 passed before and fails now, the snapshot
    is restored. Returns ``{"run": run_output_or_None, "reverted": bool}``.
    """
    snapshot = snapshot_tree(gateway.cwd) if gateway.cwd else None
    passed_before = bool(tier1_fn().get("passed"))
    kwargs = {"max_extra_iters": int(max_iters), "deadline_monotonic": deadline, "stage": stage}
    if token_cap is not None:
        kwargs["token_limit"] = token_cap
    run_out = gateway.continue_warm_specialist(warm_handle, prompt, **kwargs)
    if run_out is None:
        return {"run": None, "reverted": False}
    passed_after = bool(tier1_fn().get("passed"))
    reverted = False
    if passed_before and not passed_after and snapshot:
        restore_tree(gateway.cwd, snapshot)
        reverted = True
    return {"run": run_out, "reverted": reverted}


def craft_finish(
    gateway,
    build_contract,
    warm_handle,
    plan,
    tier1_fn,
    task_text,
    base_tree,
    verifier_role="verifier",
    round_no=1,
):
    """Close a passing-Tier-1 build with a reference sweep and one review, instead of the critic.

    Where the two passes happen in time: the sweep first (cheap, deterministic, only costs
    model tokens when it finds sites), then the review of whatever the diff is after the
    sweep, then at most one revise. Each warm continuation is guarded by Tier-1 rollback.

    ``tier1_fn`` is the caller's zero-argument Tier-1 runner. ``verifier_role`` names the
    role whose model reviews the diff. ``round_no`` is the verify round that reached the
    close (2 means a repair came first); it is only reported, never used to change behavior.
    The result is ``{"passed", "tier", "runs", "sites", "findings"}`` with ``tier`` one of:

    - ``craft_clean``: the review found nothing, or the review could not run at all.
    - ``craft_review_applied``: the review found problems and the revise was kept.
    - ``craft_revise_reverted``: the review found problems and the revise broke Tier-1, so
      the workspace was restored.
    - ``craft_review_unapplied``: the review found problems but no warm builder or budget
      was left to apply them. Kept apart from ``craft_clean`` so a scorer never reads
      "problems were found and ignored" as "the patch was clean".

    Telemetry: ``hotfix_craft_sweep``, ``hotfix_craft_review``, and last of all
    ``hotfix_craft_close``, which is the positive signature that this function decided the
    turn. If this function raises, the caller emits ``hotfix_craft_fallback`` instead.
    """
    cfg = gateway.config or {}
    task_id = build_contract["task_id"]
    runs = []
    min_review_s = float(cfg.get("craft_min_review_seconds", 30))
    min_review_tok = int(cfg.get("craft_min_review_tokens", 20000))
    min_step_s = float(cfg.get("min_verifier_seconds", 15))

    def _tokens_left():
        return remaining_tokens_after(plan, trial_tokens_used(cfg))

    def _has_room(floor_s, floor_tok):
        left_s = remaining_after(plan)
        left_tok = _tokens_left()
        return (left_s is None or left_s >= floor_s) and (left_tok is None or left_tok >= floor_tok)

    def _step_limits():
        """Deadline and token cap for a warm step, keeping the review floors in reserve when possible."""
        end = plan.get("end") if plan else None
        token_end = plan.get("token_end") if plan else None
        left_s = remaining_after(plan)
        left_tok = _tokens_left()
        deadline = end
        if end is not None and left_s is not None and left_s > 2 * min_review_s:
            deadline = float(end) - min_review_s
        token_cap = token_end
        if token_end is not None and left_tok is not None and left_tok > 2 * min_review_tok:
            token_cap = int(token_end) - min_review_tok
        return deadline, token_cap

    # Pass 1: the reference sweep over everything the diff changed.
    diff_text = diff_unified_since_tree(gateway.cwd, base_tree=base_tree)
    symbols = changed_symbols_from_diff(diff_text, int(cfg.get("craft_max_symbols", 8)))
    sites = []
    sweep_continued = False
    if symbols:
        sites = find_reference_sites(
            gateway.cwd,
            symbols,
            changed_line_ranges(diff_text),
            int(cfg.get("craft_max_sweep_sites", 40)),
            float(cfg.get("craft_sweep_wall_s", 10)),
        )
    # The sweep event is emitted after the sweep's warm continuation (below) so that it can say
    # whether the builder was actually asked to act on the sites it found.
    if sites and warm_handle is not None and _has_room(min_step_s, 4000):
        deadline, token_cap = _step_limits()
        sweep_prompt = (
            "Your patch changed these symbols: %s.\nThese other places in the repository mention them and "
            "were not part of your edits:\n%s\n\nFor each site, either update it so it still works with "
            "your change, or dismiss it in one line (for example, it already works). Then run a check "
            "and give your final summary." % (", ".join(symbols), _format_sites(sites))
        )
        step = _guarded_warm_step(
            gateway, warm_handle, sweep_prompt, tier1_fn,
            cfg.get("craft_sweep_iters", 4), "craft_sweep", deadline, token_cap,
        )
        if step["run"] is not None:
            runs.append(step["run"])
            sweep_continued = True
    gateway._emit({
        "type": "hotfix_craft_sweep",
        "task_id": task_id,
        "symbols": symbols,
        "site_count": len(sites),
        "builder_continued": sweep_continued,
    })

    # Pass 2: one tool-less review of the diff as it now stands.
    tier = "craft_clean"
    findings = []
    review_ran = False
    review_reply_chars = 0
    if _has_room(min_review_s, min_review_tok):
        current_diff = diff_unified_since_tree(gateway.cwd, base_tree=base_tree)
        if current_diff.strip():
            review = run_craft_review(
                gateway,
                task_text,
                current_diff,
                stage_deadline(plan, "verify"),
                stage_token_cap(plan, "verify"),
                verifier_role=verifier_role,
            )
            findings = review["findings"]
            review_ran = True
            review_reply_chars = len(review["reply"])
    if findings and warm_handle is not None and _has_room(min_step_s, 4000):
        revise_prompt = (
            "A reviewer read your patch and found these problems:\n%s\n\nFix each one that is real "
            "and ignore any that is not. Keep the diff small, run a check, then give your final summary."
            % _format_findings(findings)
        )
        step = _guarded_warm_step(
            gateway, warm_handle, revise_prompt, tier1_fn,
            cfg.get("craft_revise_max_iters", 5), "craft_revise", plan.get("end") if plan else None,
            plan.get("token_end") if plan else None,
        )
        if step["run"] is not None:
            runs.append(step["run"])
            tier = "craft_revise_reverted" if step["reverted"] else "craft_review_applied"
    if findings and tier == "craft_clean":
        # Findings existed but nothing acted on them (no warm handle, no budget, or the warm
        # continuation returned nothing). Never report that as a clean review.
        tier = "craft_review_unapplied"
    # ``review_ran`` False means the review model was never called (no budget or an empty
    # diff); ``reply_chars`` 0 with ``review_ran`` True means the call failed or answered nothing.
    gateway._emit({
        "type": "hotfix_craft_review",
        "task_id": task_id,
        "finding_count": len(findings),
        "tier": tier,
        "review_ran": review_ran,
        "reply_chars": review_reply_chars,
    })

    final_t1 = tier1_fn()
    passed = bool(final_t1.get("eligible") and final_t1.get("passed"))
    # The positive signature: this event means Craft Finish, not the V7A critic, closed the
    # turn. A round above 1 means a repair ran first; Craft still replaces the critic then.
    gateway._emit({
        "type": "hotfix_craft_close",
        "task_id": task_id,
        "tier": tier,
        "passed": passed,
        "round": int(round_no),
        "after_repair": int(round_no) > 1,
    })
    return {"passed": passed, "tier": tier, "runs": runs, "sites": sites, "findings": findings}
