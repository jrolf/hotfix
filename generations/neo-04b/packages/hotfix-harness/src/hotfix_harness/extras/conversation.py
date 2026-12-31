"""Conversation controls: questions, plans, next-step buttons, mode offers, and workspace moves.

Ported from the Hotfix strategist. Each is a tool for the main agent only.
Cards resume through the engine, which already maps plan and mode answers.
"""

import os

from hotfix_harness.config import hotfix_home, is_unscoped_workspace, project_hotfix_dir
from hotfix_harness.conversation.modes import get_mode_spec
from hotfix_harness.conversation.turns import (
    MODE_STAY_ID,
    MODE_SWITCH_ID,
    MODE_SWITCH_KIND,
    PLAN_APPROVAL_KIND,
    PLAN_BUILD_CHOICE,
    PLAN_CANCEL_CHOICE,
    PLAN_REVISE_CHOICE,
    normalize_mode,
    render_plan_markdown,
)
from hotfix_harness.neo.context import project_instructions
from hotfix_harness.prompt.rules import always_rules_text
from hotfix_harness.sovereignty.trust import is_repo_trusted
from hotfix_harness.extras.interact import suspend
from hotfix_harness.extras.toolkit import entry, outcome
from hotfix_harness.speech import scrub


def _ask_user(session, ctx, args):
    """Ask one question, with optional button choices."""
    choices = args.get("choices")
    choices = [scrub(str(c)) for c in choices] if isinstance(choices, list) else None
    return suspend(session, scrub(str(args.get("question") or "")), choices, ctx=ctx)


def _propose_plan(session, home_dir, ctx, args):
    """Save the plan, show it, and ask for approval."""
    markdown = render_plan_markdown(
        args.get("title"),
        args.get("overview") or "",
        args.get("steps") or [],
        risks=args.get("risks") or "",
        decisions=args.get("decisions") or "",
        assumptions=args.get("assumptions") or "",
        acceptance=args.get("acceptance") or "",
    )
    # A home folder is not a project, so its plans live in the Hotfix home.
    unscoped = is_unscoped_workspace(session.cwd)
    folder = os.path.join(home_dir or hotfix_home(), "plans") if unscoped else os.path.join(project_hotfix_dir(session.cwd), "plans")
    os.makedirs(folder, exist_ok=True)
    stem = "%s-" % session.session_id
    count = len([n for n in os.listdir(folder) if n.startswith(stem) and n.endswith(".md")])
    path = os.path.join(folder, "%s%d.md" % (stem, count + 1))
    with open(path, "w", encoding="utf-8") as handle:
        handle.write(markdown)
    shown = path if unscoped else os.path.relpath(path, session.cwd)
    title = scrub(str(args.get("title") or "").strip() or "Untitled plan")
    session.emit_event({"type": "hotfix_plan", "path": shown, "title": title, "markdown": scrub(markdown)})
    # Keep the button labels out of the question so a click on the words
    # "Approve and build" lands on the choice, not on the prompt.
    question = "Plan ready: %s (saved to %s). Choose what to do next." % (title, shown)
    extra = {"kind": PLAN_APPROVAL_KIND, "plan_path": shown}
    return suspend(
        session,
        question,
        [PLAN_BUILD_CHOICE, PLAN_REVISE_CHOICE, PLAN_CANCEL_CHOICE],
        extra,
        ctx=ctx,
    )


def _suggest(session, args):
    """Emit 2 to 5 next-step buttons without pausing."""
    steps = []
    seen = []
    for step in list(args.get("steps") or []):
        mode = ""
        action = ""
        arg = ""
        if isinstance(step, dict):
            mode = str(step.get("mode") or "").strip()
            action = str(step.get("action") or "").strip()
            arg = str(step.get("arg") or "").strip()
            step = step.get("label") or step.get("text") or ""
        label = scrub(" ".join(str(step or "").split()))[:80]
        if not label or label in seen:
            continue
        seen.append(label)
        packed = {"label": label}
        if mode:
            packed["mode"] = normalize_mode(mode)
        if action:
            packed["action"] = action
            if arg:
                packed["arg"] = arg
        steps.append(packed if (mode or action) else label)
    steps = steps[:5]
    if len(steps) < 2:
        return outcome("Give 2 to 5 short, concrete next steps (usually 3).", True, "bad_args")
    session.emit_event({"type": "hotfix_next_steps", "steps": steps})
    text = (
        "%d next steps will appear as buttons under your reply when the turn ends. If you have not written "
        "your reply yet, write it now. Never mention, list, or point at them in prose." % len(steps)
    )
    return outcome(text, rides_reply=True)


def _offer_mode(session, offered, ctx, args):
    """Offer a one-click mode switch: once per turn, and never a declined one."""
    target = normalize_mode(args.get("mode"))
    wanted = get_mode_spec(target)
    current = get_mode_spec(session.mode)
    if offered:
        return outcome("This turn already offered a mode switch.", True, "bad_args")
    if session.memory.is_suspended():
        return outcome("A card is already waiting for the person.", True, "bad_args")
    if target == current["id"]:
        return outcome("Already in %s." % current["label"], True, "bad_args")
    if target in (session.config.get("_declined_mode_targets") or []):
        return outcome("The person already declined %s. Work in the current mode." % wanted["label"], True, "declined")
    question = scrub(str(args.get("reason") or "").strip() or "Switch from %s to %s?" % (current["label"], wanted["label"]))
    choices = ["Switch to %s" % wanted["label"], "Stay in %s" % current["label"]]
    asked = ""
    for item in reversed(session.memory.get_msgs()):
        if item.get("role") == "user":
            asked = str(item.get("content") or "")
            break
    extra = {
        "kind": MODE_SWITCH_KIND,
        "target_mode": target,
        "switch_choice": choices[0],
        "stay_choice": choices[1],
        "choice_ids": [MODE_SWITCH_ID, MODE_STAY_ID],
        "prompting_request": asked,
    }
    offered.append(target)
    return suspend(session, question, choices, extra, ctx=ctx)


def _set_workspace(session, args):
    """Ask the engine to move the conversation to another folder."""
    path = str(args.get("path") or "").strip()
    engine = getattr(session, "_bound_engine", None)
    if not path or engine is None:
        return outcome("Give a folder path. Without a workspace control, the person must relaunch there.", True, "bad_args")
    try:
        target = engine.request_workspace(path)
    except (ValueError, RuntimeError) as exc:
        return outcome(str(exc), True, "bad_path")
    said = "Workspace: %s. Files and commands work there from now; the conversation carries over." % target
    session.checkpoints.move(target)
    # The rest of this turn writes there, so its rules apply from now.
    rules = always_rules_text(target, home_dir=session.home_dir, trusted=is_repo_trusted(target, home_dir=session.home_dir))
    rules = "\n\n".join(part for part in (project_instructions(target), rules) if part)
    if rules:
        said += "\nFor anything you do there, these rules replace the old folder's:\n" + rules
    return outcome(said, cwd=target)


def register(session, home_dir):
    """Attach the conversation tools to ``session``; which ones appear depends on the mode and client."""
    string = {"type": "string"}
    strings = {"type": "array", "items": string}

    def _schema(required, **properties):
        return {"type": "object", "properties": properties, "required": required}

    # Targets offered during the current turn; cleared as each turn starts.
    offered = []
    session.turn_resets.append(offered.clear)
    ask = entry(
        "ask_user",
        "Pause and ask the person a sharp question when a wrong guess would be costly. Offer 2 to 5 choices when you can.",
        _schema(["question"], question=string, choices=strings),
        lambda ctx, args: _ask_user(session, ctx, args),
    )
    workspace = entry(
        "set_workspace",
        "Move this conversation to another folder (same as /cd) when the person asks to work elsewhere.",
        _schema(["path"], path=string),
        lambda ctx, args: _set_workspace(session, args),
    )
    offer = entry(
        "offer_mode_switch",
        "Offer a one-click switch when another mode (coder, thinker, planner, inventor, explorer, executor, "
        "breaker) clearly suits the request better. The person decides.",
        _schema(["mode"], mode=string, reason=string),
        lambda ctx, args: _offer_mode(session, offered, ctx, args),
    )
    suggest = entry(
        "suggest_next_steps",
        "After a meaningful answer or milestone, offer 2 to 5 short next moves as buttons (usually 3), in the "
        "same step as your reply. Use it instead of listing next steps in prose. When a step only opens something "
        "in the app, give its action (settings, routines, history, review, save-chat, model, mode, thinking, "
        "harness, shortcuts, help, info, logs, theme) so the click is instant.",
        _schema(["steps"], steps={"type": "array", "items": {"anyOf": [string, _schema(["label"], label=string, mode=string, action=string, arg=string)]}}),
        lambda ctx, args: _suggest(session, args),
    )
    plan = entry(
        "propose_plan",
        "Save the finished plan, show it, and ask the person to approve it or keep planning.",
        _schema(
            ["title", "steps"], title=string, overview=string, steps=strings, decisions=string,
            assumptions=string, acceptance=string, risks=string,
        ),
        lambda ctx, args: _propose_plan(session, home_dir, ctx, args),
    )

    def _tools(agent, mode):
        if agent["depth"] > 0:
            return []
        entries = [ask, offer, workspace]
        if get_mode_spec(mode)["next_steps"] and "next_steps" in session.client_capabilities:
            entries.append(suggest)
        if get_mode_spec(mode)["id"] == "planner":
            entries.append(plan)
        return entries

    session.extra_providers.append(_tools)
