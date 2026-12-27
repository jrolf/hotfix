"""Rich single-column terminal client over ``SessionEngine``: the calm instrument panel.

``terminal.run_repl`` uses this renderer when stdout is a terminal and ``rich`` is
installed (the ``tui`` extras); otherwise it falls back to the plain renderer in
``terminal.py``. Both share one contract, a ``(listener, view)`` pair, and both hold no
conversation state: they only draw the events the engine emits. The REPL loop, slash
commands, numbered answers, and Ctrl-C handling stay in ``terminal.run_repl``.

Visual language (every color lives in ``THEME``, every glyph in ``GLYPHS``):

- a compact rounded header: product, workspace, provider/model, session, mode badge;
- before each prompt, a mode badge with a one-line hint, then a ``>``-style caret;
- the Strategist's streamed text as a live Markdown preview, committed as rendered
  Markdown (highlighted code) when a tool step or the end of the turn closes it;
- Strategist tool steps as flat, muted dotted lines;
- each specialist as a tree in its own role color: an opening line with its task, one
  rail line per step, a closing line with its verdict and duration;
- rounded panels only where content deserves a frame: edit diffs, questions (including
  plan approvals), and proposed plans;
- while a turn runs, one transient status bar: spinner, activity, elapsed time, the
  Strategist's context against its cap, a live cost estimate, and the mode;
- after the turn, one muted footer: outcome mark, time, turn and session cost, changed
  files.

Source stays ASCII: glyphs are written as ``\\u`` escapes in ``GLYPHS``.

Threading: listeners run on the engine's worker thread (and specialist threads), while
``rich.live.Live`` redraws the status bar from its own refresh thread. The refresh
callback only reads plain fields and never takes the renderer lock, because the lock is
held while printing and printing needs the console lock the refresh thread holds; taking
both in opposite orders would deadlock. Everything the REPL itself prints goes through
``view["notice"]`` so nothing is written around the live region.
"""

import difflib
import os
import threading
import time

from rich import box
from rich.console import Console, Group
from rich.live import Live
from rich.markdown import Markdown
from rich.padding import Padding
from rich.panel import Panel
from rich.spinner import Spinner
from rich.text import Text
from rich.theme import Theme

from hotfix_coder import __version__
from hotfix_coder.onboarding import classify_turn_failure
from hotfix_coder.repl import short_args
from hotfix_coder.themes import build_palette

# The "Slate & Warm Paper" palette, shared by this renderer and the full-screen interface
# (``tfc/tui/interface.py``). Every color is an explicit 24-bit hex value: nothing in the
# UI may fall back to the terminal profile's own foreground (which is how a neon-green
# terminal once made the person's lines and the agent's replies look identical). The
# person's text is a cool sky-teal, the agent's a warm paper white; chrome is muted steel.
PALETTE = build_palette()

# Rich styles built from the palette: roles get distinct hues so parallel specialists stay
# readable; diff lines get tinted backgrounds; mode badges are solid chips.
THEME = Theme({
    "tfc.accent": PALETTE["accent"],
    "tfc.brand": "bold " + PALETTE["accent"],
    "tfc.muted": PALETTE["muted"],
    "tfc.faint": PALETTE["faint"],
    "tfc.text": PALETTE["agent_text"],
    "tfc.person": "bold " + PALETTE["user_text"],
    "tfc.ok": PALETTE["ok"],
    "tfc.warn": PALETTE["warn"],
    "tfc.err": PALETTE["err"],
    "tfc.shell": PALETTE["shell"],
    "tfc.diff.add": PALETTE["diff_add"],
    "tfc.diff.remove": PALETTE["diff_remove"],
    "tfc.diff.context": PALETTE["muted"],
    "tfc.role.scout": PALETTE["role_scout"],
    "tfc.role.researcher": PALETTE["role_researcher"],
    "tfc.role.architect": PALETTE["role_architect"],
    "tfc.role.builder": PALETTE["role_builder"],
    "tfc.role.verifier": PALETTE["role_verifier"],
    "tfc.role.debugger": PALETTE["role_debugger"],
    "tfc.role.reviewer": PALETTE["role_reviewer"],
    "tfc.role.other": PALETTE["role_other"],
    "tfc.mode.agent": "bold %s on %s" % (PALETTE["ink"], PALETTE["mode_agent"]),
    "tfc.mode.plan": "bold %s on %s" % (PALETTE["ink"], PALETTE["mode_plan"]),
    "tfc.mode.auto": "bold %s on %s" % (PALETTE["ink"], PALETTE["mode_auto"]),
    "tfc.mode.ask": "bold %s on %s" % (PALETTE["ink"], PALETTE["mode_ask"]),
    "markdown.code": PALETTE["code"],
    "markdown.h1": "bold " + PALETTE["heading"],
    "markdown.h2": "bold " + PALETTE["heading"],
    "markdown.link": PALETTE["role_scout"],
})

GLYPHS = {
    "brand": "\u25c6",        # black diamond
    "caret": "\u276f",        # heavy right-pointing angle quotation mark
    "dot": "\u00b7",          # middle dot
    "tree_open": "\u256d\u2500",   # rounded corner + horizontal line
    "tree_rail": "\u2502",    # vertical line
    "tree_close": "\u2570\u2500",  # rounded corner + horizontal line
    "ok": "\u2713",           # check mark
    "fail": "\u2717",         # ballot x
    "stopped": "\u25a0",      # black square
    "edit": "\u270e",         # lower right pencil
    "write": "\u271a",        # heavy greek cross
    "more": "\u2506",         # light triple dash vertical
}

from hotfix_harness.conversation.modes import public_mode_catalog

MODE_HINTS = {m["id"]: m["summary"] for m in public_mode_catalog()}

# Bookkeeping tools drawn some other way (dispatch lines, question and plan panels).
HIDDEN_TOOLS = ("delegate_task", "ask_user", "propose_plan", "update_work_graph", "turn_route")
SHELL_TOOLS = ("bash_scoped", "run_checks")
PREVIEW_LINES = 16
MAX_DIFF_LINES = 40
CODE_THEME = "nord"
PANEL_MAX_WIDTH = 110


def interface_tool(name, args):
    """Return ``(name, args)`` in the names the interfaces draw.

    NEO-04A calls its file tools ``file_edit`` (``old``/``new``) and
    ``file_write``; the diff and Review views read ``edit`` and ``write``.

    Example::

        >>> interface_tool("file_edit", {"path": "a.py", "old": "x", "new": "y"})[0]
        'edit'
    """
    name = {"file_edit": "edit", "file_write": "write"}.get(name, name)
    if name == "edit" and isinstance(args, dict) and "old" in args:
        args = dict(args, oldText=args.get("old"), newText=args.get("new"))
    return name, args


def edit_diff_lines(args, max_lines=MAX_DIFF_LINES):
    """Return ``[(kind, text)]`` diff lines for an ``edit`` call's replacements.

    ``kind`` is ``"remove"``, ``"add"``, ``"context"``, or ``"gap"``. The diff is built
    from the call arguments (each ``oldText`` / ``newText`` pair, or the legacy top-level
    pair), so it needs only the ``tool_execution_start`` event; the tool's own result is
    truncated in events. Separate hunks and separate replacements are joined by a
    ``("gap", "...")`` line. The list is capped at ``max_lines`` with a final
    "... N more lines" gap.

    Example::

        >>> edit_diff_lines({"path": "a.py", "edits": [{"oldText": "x = 1", "newText": "x = 2"}]})
        [('remove', '- x = 1'), ('add', '+ x = 2')]
    """
    if not isinstance(args, dict):
        return []
    pairs = []
    for item in args.get("edits") or []:
        if isinstance(item, dict):
            pairs.append((str(item.get("oldText") or ""), str(item.get("newText") or "")))
    if not pairs and (args.get("oldText") is not None or args.get("newText") is not None):
        pairs.append((str(args.get("oldText") or ""), str(args.get("newText") or "")))
    # NEO-01A seam: the NEO kernel's edit tool names the pair ``old`` / ``new``.
    if not pairs and (args.get("old") is not None or args.get("new") is not None):
        pairs.append((str(args.get("old") or ""), str(args.get("new") or "")))

    lines = []
    for old_text, new_text in pairs:
        diff = difflib.unified_diff(old_text.splitlines(), new_text.splitlines(), lineterm="", n=2)
        for raw in diff:
            if raw.startswith(("---", "+++")):
                continue
            if raw.startswith("@@"):
                # A new hunk (or a new replacement): mark the gap, but never lead with one.
                if lines and lines[-1] != ("gap", "..."):
                    lines.append(("gap", "..."))
                continue
            if raw.startswith("-"):
                lines.append(("remove", "- " + raw[1:]))
            elif raw.startswith("+"):
                lines.append(("add", "+ " + raw[1:]))
            else:
                lines.append(("context", "  " + raw[1:]))

    if len(lines) > max_lines:
        hidden = len(lines) - max_lines
        lines = lines[:max_lines] + [("gap", "... %d more lines" % hidden)]
    return lines


def first_line(text, limit=160, skip_headings=False):
    """Return the first non-empty line of ``text``, trimmed to ``limit`` characters.

    With ``skip_headings`` Markdown heading lines are passed over, so a contract
    objective that opens with ``## Task (verbatim)`` yields its first real sentence.
    Lines longer than ``limit`` end in ``...``.
    """
    for line in str(text or "").splitlines():
        stripped = line.strip()
        if not stripped or (skip_headings and stripped.startswith("#")):
            continue
        if len(stripped) > limit:
            return stripped[: limit - 3].rstrip() + "..."
        return stripped
    return ""


# Contract sections that name a specialist's job, in preference order (see
# ``contract_label``; the headings are written by ``tfc/roles/strategist.py``).
CONTRACT_LABEL_SECTIONS = ("## Strategist Plan", "## Verification Failure", "## Next Action")


def contract_label(objective, limit=90):
    """Return a one-line label for a specialist contract's objective.

    Contracts open with the person's verbatim request (``## Task (verbatim)``), which can
    be as bare as "Build it". The sections after it say what this specialist is doing: the
    Strategist's instruction for builders and verifiers (``## Strategist Plan``), the
    failure being repaired for debuggers (``## Verification Failure``, then
    ``## Next Action``). The first of those present wins; otherwise the first non-heading
    line.

    Example::

        >>> contract_label("## Task (verbatim)\\nBuild it\\n\\n## Strategist Plan\\nChange RATE to 2.")
        'Change RATE to 2.'
    """
    text = str(objective or "")
    for marker in CONTRACT_LABEL_SECTIONS:
        if marker in text:
            section = first_line(text.split(marker, 1)[1], limit=limit, skip_headings=True)
            if section:
                return section
    return first_line(text, limit=limit, skip_headings=True)


def format_tokens(count):
    """Render a token count compactly: ``950``, ``8.2k``, ``128k``."""
    count = int(count or 0)
    if count < 1000:
        return str(count)
    if count < 100000:
        return "%.1fk" % (count / 1000.0)
    return "%dk" % (count // 1000)


def _role_style(role):
    """Return the theme style for a specialist role (unknown roles share one hue)."""
    name = str(role or "").lower()
    if "tfc.role.%s" % name in THEME.styles:
        return "tfc.role.%s" % name
    return "tfc.role.other"


def mode_badge(mode):
    """Return a solid badge ``Text`` for a session mode, e.g. `` AGENT ``."""
    name = str(mode or "auto")
    return Text(" %s " % name.upper(), style="tfc.mode.%s" % name if name in MODE_HINTS else "tfc.mode.auto")


def make_rich_renderer(engine, out=None, console=None):
    """Return ``(listener, view)`` that draws engine events as the instrument panel.

    Same contract as ``terminal.make_renderer``: register ``listener(event)`` on the
    engine; ``view`` is a plain dict the REPL reads back:

    - ``view["options"]``: the pending question's choices, for numbered answers;
    - ``view["header"]()``: print the session header;
    - ``view["prompt"]()``: print the mode line and return the input prompt string;
    - ``view["continuation"]``: the prompt for continued (multi-line) input;
    - ``view["notice"](text)``: print a REPL message safely, even during a live turn;
    - ``view["show_transcript"]()``: print the visible conversation (after a resume);
    - ``view["close"]()``: stop the live status bar if a turn is still drawing.

    ``console`` is injectable for tests; by default a themed ``Console`` writing to
    ``out`` (stdout when ``None``) is created.
    """
    # ``style`` gives every unstyled segment the paper-white text color: without it,
    # Markdown prose and the person's own lines would take the terminal profile's default
    # foreground (a neon-green profile made both sides of the conversation identical).
    console = console or Console(file=out, theme=THEME, highlight=False, style=PALETTE["agent_text"])
    lock = threading.RLock()
    spinner = Spinner("dots", style="tfc.accent")
    use_color = console.color_system is not None
    view = {"options": [], "streamed": False}
    # Per-turn drawing state. ``tool_args`` remembers each call's name and arguments by
    # (agent id, tool call id) so the end event, which carries neither, can draw diffs.
    # ``agent_costs`` holds each agent's latest cumulative cost this turn (live estimate;
    # the footer uses the engine's exact turn cost). ``runs`` maps run id to role, start
    # time, and tree depth for open specialist trees.
    turn = {
        "live": None,
        "segment": "",
        "activity": "Thinking",
        "started": time.monotonic(),
        "context": "",
        "agent_costs": {},
        "tool_args": {},
        "runs": {},
        "seen_runs": [],
    }

    def panel_width(indent=0):
        return max(30, min(console.width - indent - 2, PANEL_MAX_WIDTH))

    def tree_indent(hop):
        """Columns before a specialist's tree corner (and rail) at ``hop``."""
        return 2 + 3 * max(hop - 1, 0)

    # Live status bar (refresh thread: plain reads only, see module docstring).

    def status_renderable():
        line = Text(" ")
        line.append(turn["activity"], style="tfc.accent")
        parts = ["%ds" % int(time.monotonic() - turn["started"])]
        if turn["context"]:
            parts.append(turn["context"])
        cost = sum(turn["agent_costs"].values())
        if cost > 0:
            parts.append("$%.4f" % cost)
        line.append("  %s  " % GLYPHS["dot"], style="tfc.faint")
        line.append(("  %s  " % GLYPHS["dot"]).join(parts), style="tfc.muted")
        line.append("  ")
        line.append_text(mode_badge(engine.session.mode))
        line.append("  ctrl-c stops", style="tfc.faint")
        spinner.update(text=line)
        tail = turn["segment"].rstrip().splitlines()[-PREVIEW_LINES:]
        if not tail:
            return spinner
        return Group(Markdown("\n".join(tail), code_theme=CODE_THEME), spinner)

    def start_live():
        stop_live()
        live = Live(get_renderable=status_renderable, console=console, transient=True, refresh_per_second=10)
        live.start()
        turn["live"] = live

    def stop_live():
        live = turn["live"]
        turn["live"] = None
        if live is not None:
            live.stop()

    # Building blocks.

    def commit_segment():
        """Print the streamed text so far as finished Markdown and start a new segment."""
        text = turn["segment"].strip()
        turn["segment"] = ""
        if text:
            console.print(Markdown(text, code_theme=CODE_THEME))
            view["streamed"] = True

    def rail(hop, role):
        """Return the tree prefix for a step at ``hop`` (empty for the Strategist)."""
        prefix = Text("")
        if hop <= 0:
            prefix.append("  ")
            return prefix
        prefix.append(" " * tree_indent(hop))
        prefix.append(GLYPHS["tree_rail"] + "  ", style=_role_style(role))
        return prefix

    def step_line(hop, role, glyph, body, style="tfc.muted"):
        """Print one step: tree rail (specialists) or indent (Strategist), glyph, body.

        A step is always one row, cut with an ellipsis: a wrapped shell command would
        start its second row at column 0 and break the specialist's rail.
        """
        line = rail(hop, role)
        line.append(glyph + " ", style=style)
        line.append(body, style=style)
        console.print(line, no_wrap=True, overflow="ellipsis")

    def framed(renderable, title, border, padding=(0, 1), indent=0):
        """Return a rounded panel, left-aligned, fitting the terminal after ``indent``."""
        return Panel(
            renderable,
            title=title,
            title_align="left",
            border_style=border,
            box=box.ROUNDED,
            padding=padding,
            width=panel_width(indent),
        )

    def diff_panel(hop, path, args):
        lines = []
        for kind, text in edit_diff_lines(args):
            lines.append(Text(text, style="tfc.diff.%s" % ("context" if kind == "gap" else kind)))
        if not lines:
            return
        title = Text("%s %s" % (GLYPHS["edit"], path), style="tfc.warn")
        # Under a specialist the panel lines up with the step text after the rail.
        indent = 2 if hop <= 0 else tree_indent(hop) + 3
        panel = framed(Group(*lines), title, "tfc.faint", indent=indent)
        console.print(Padding(panel, (0, 0, 0, indent)))

    # Event handlers.

    def start_turn():
        view["streamed"] = False
        view["options"] = []
        turn["segment"] = ""
        turn["activity"] = "Thinking"
        turn["started"] = time.monotonic()
        turn["agent_costs"] = {}
        turn["tool_args"] = {}
        turn["runs"] = {}
        turn["seen_runs"] = []
        start_live()

    def on_tool_start(event, hop):
        name, args = interface_tool(str(event.get("toolName") or "tool"), event.get("args"))
        role = event.get("role")
        turn["tool_args"][(event.get("agent_id"), event.get("toolCallId"))] = (name, args)
        if hop == 0:
            commit_segment()
        if name in HIDDEN_TOOLS:
            return
        if hop == 0:
            turn["activity"] = "Running %s" % name
        else:
            turn["activity"] = "%s %s %s" % (role or "specialist", GLYPHS["dot"], name)
        # Edits and writes are drawn when they finish, so only successful changes show.
        if name in ("edit", "write"):
            return
        if name in SHELL_TOOLS:
            command = str((args or {}).get("command") or "") if isinstance(args, dict) else ""
            step_line(hop, role, "$", " ".join(command.split())[:160] or name, style="tfc.shell")
            return
        step_line(hop, role, GLYPHS["dot"], "%s %s" % (name, short_args(args)))

    def on_tool_end(event, hop):
        key = (event.get("agent_id"), event.get("toolCallId"))
        name, args = turn["tool_args"].pop(key, (str(event.get("toolName") or "tool"), None))
        if name in HIDDEN_TOOLS:
            return
        role = event.get("role")
        # The agent that ran the tool is back to thinking about its next step.
        turn["activity"] = "Thinking" if hop == 0 else "%s working" % (role or "specialist")
        result = str(event.get("result") or "")
        path = short_args(args)
        if event.get("isError"):
            step_line(hop, role, GLYPHS["fail"], "%s %s failed: %s" % (name, path, first_line(result)), style="tfc.err")
            if name in SHELL_TOOLS:
                for line in result.splitlines()[1:5]:
                    step_line(hop, role, " ", line[:160], style="tfc.faint")
            return
        if name == "edit":
            step_line(hop, role, GLYPHS["edit"], "edited %s" % path, style="tfc.warn")
            diff_panel(hop, path, args)
            return
        if name == "write":
            step_line(hop, role, GLYPHS["write"], first_line(result) or "wrote %s" % path, style="tfc.ok")

    def on_delegation(event):
        run_id = str(event.get("run_id") or "")
        phase = event.get("phase")
        marker = "%s:%s" % (run_id, phase)
        if marker in turn["seen_runs"]:
            return
        turn["seen_runs"].append(marker)
        role = event.get("role") or "specialist"
        hop = int(event.get("hop") or 1)
        indent = " " * tree_indent(hop)
        style = _role_style(role)
        if phase == "started":
            commit_segment()
            turn["runs"][run_id] = {"started": time.monotonic()}
            contract = event.get("contract") or {}
            room = max(30, console.width - len(indent) - len(role) - 6)
            label = contract_label(contract.get("objective"), limit=room) or event.get("task_id") or run_id
            line = Text(indent)
            line.append(GLYPHS["tree_open"] + " " + role, style="bold " + style)
            line.append("  " + label, style="default")
            console.print(line)
            turn["activity"] = "%s working" % role
            return
        if phase == "finished":
            opened = turn["runs"].pop(run_id, None) or {}
            seconds = int(time.monotonic() - opened.get("started", time.monotonic()))
            status = str((event.get("verdict") or {}).get("status") or "finished")
            failed = status in ("failed", "blocked", "error", "rejected")
            line = Text(indent)
            line.append(GLYPHS["tree_close"] + " ", style=style)
            line.append(GLYPHS["fail"] if failed else GLYPHS["ok"], style="tfc.err" if failed else "tfc.ok")
            line.append(" %s %s" % (role, status), style=style)
            line.append("  %ds" % seconds, style="tfc.faint")
            console.print(line)
            turn["activity"] = "Thinking"

    def on_plan(event):
        commit_segment()
        title = Text("Plan %s %s" % (GLYPHS["dot"], event.get("path") or ""), style="tfc.role.architect")
        body = Markdown(str(event.get("markdown") or ""), code_theme=CODE_THEME)
        console.print(framed(body, title, "tfc.role.architect", padding=(1, 2)))

    def on_question(event):
        commit_segment()
        options = list(event.get("options") or [])
        view["options"] = options
        is_plan = event.get("kind") == "plan_approval"
        rows = [Markdown(str(event.get("title") or "Question"), code_theme=CODE_THEME)]
        if options:
            rows.append(Text(""))
        for idx, option in enumerate(options, start=1):
            row = Text("  %d  " % idx, style="tfc.accent")
            row.append(option, style="bold" if idx == 1 else "default")
            if is_plan and idx == 1:
                row.append("   switches to agent mode and builds", style="tfc.faint")
            rows.append(row)
        hint = "type a number, or answer in your own words"
        if is_plan:
            hint = "type 1 or /build to build, 2 or feedback to keep planning"
        rows.append(Text(""))
        rows.append(Text(hint, style="tfc.faint"))
        title = Text("Plan approval" if is_plan else "Question", style="tfc.accent")
        console.print(framed(Group(*rows), title, "tfc.accent", padding=(0, 2)))
        view["streamed"] = True

    def end_turn(event):
        commit_segment()
        stop_live()
        failure = None
        if not event.get("aborted"):
            failure = classify_turn_failure(
                reply=event.get("reply") or "",
                error=event.get("error") or "",
                config=engine.session.config,
                cwd=engine.session.cwd,
            )
        if failure is not None:
            rows = [Text(str(failure["summary"]), style="bold")]
            for step in failure.get("steps") or []:
                rows.append(Text("  %s %s" % (GLYPHS["dot"], step), style="tfc.muted"))
            if failure.get("technical"):
                rows.append(Text("  %s" % failure["technical"], style="tfc.faint"))
            console.print(
                framed(
                    Group(*rows),
                    Text(str(failure.get("title") or "Model Connection Needed"), style="tfc.err"),
                    "tfc.err",
                    padding=(0, 2),
                )
            )
        elif event.get("error"):
            console.print(framed(Text(str(event["error"])), Text("Error", style="tfc.err"), "tfc.err"))
        elif not view["streamed"] and event.get("reply"):
            console.print(Markdown(str(event["reply"]), code_theme=CODE_THEME))

        mark, mark_style = GLYPHS["ok"], "tfc.ok"
        if failure is not None or event.get("error"):
            mark, mark_style = GLYPHS["fail"], "tfc.err"
        elif event.get("aborted"):
            mark, mark_style = GLYPHS["stopped"], "tfc.warn"
        parts = ["%ds" % int(time.monotonic() - turn["started"])]
        if event.get("aborted"):
            parts.insert(0, "stopped")
        elif failure is not None:
            parts.insert(0, "connection needed")
        turn_cost = float(event.get("turn_cost_usd") or 0.0)
        session_cost = float(engine.session.aggregate_metrics().get("total_cost_usd") or 0.0)
        parts.append("$%.4f turn" % turn_cost)
        parts.append("$%.4f session" % session_cost)
        from hotfix_harness.config import is_project_meta_path

        changed = [
            path for path in (event.get("changed_files") or [])
            if not is_project_meta_path(path)
        ]
        if changed:
            parts.append("changed %s" % ", ".join(changed))
        footer = Text("  ")
        footer.append(mark + " ", style=mark_style)
        footer.append(("  %s  " % GLYPHS["dot"]).join(parts), style="tfc.muted")
        console.print(footer)

    def listener(event):
        etype = event.get("type")
        hop = int(event.get("hop") or 0)
        with lock:
            if etype == "tfc_user_message":
                start_turn()
            elif etype == "message_update":
                if hop == 0 and event.get("channel", "text") == "text":
                    turn["segment"] += str(event.get("delta") or "")
                    turn["activity"] = "Writing"
            elif etype == "tool_execution_start":
                on_tool_start(event, hop)
            elif etype == "tool_execution_end":
                on_tool_end(event, hop)
            elif etype == "tfc_delegation_node":
                on_delegation(event)
            elif etype == "tfc_mmu_telemetry":
                turn["agent_costs"][str(event.get("agent_id") or "")] = float(event.get("cost_usd") or 0.0)
                if hop == 0:
                    used = event.get("prompt_tokens") or event.get("prompt_tokens_est") or 0
                    cap = event.get("cap_tokens") or 0
                    turn["context"] = "ctx %s/%s" % (format_tokens(used), format_tokens(cap))
            elif etype == "tfc_plan":
                on_plan(event)
            elif etype == "extension_ui_request":
                on_question(event)
            elif etype == "tfc_turn_result":
                end_turn(event)
            elif etype == "session_changed":
                show_transcript()

    # View callables used by run_repl.

    def header():
        state = engine.state()
        config = engine.session.config
        top = Text("")
        top.append(GLYPHS["brand"] + " Hotfix", style="tfc.brand")
        top.append(" %s" % __version__, style="tfc.muted")
        info = Text("")
        details = [
            os.path.basename(str(engine.session.cwd).rstrip(os.sep)) or str(engine.session.cwd),
            "%s/%s" % (config.get("default_provider") or "?", config.get("default_model") or "?"),
            "session %s" % state["sessionId"],
        ]
        info.append(("  %s  " % GLYPHS["dot"]).join(details), style="tfc.muted")
        info.append("  ")
        info.append_text(mode_badge(state["mode"]))
        hints = Text("/setup  /plan  /agent  /auto  /ask  /sessions  /help   end a line with \\ to continue", style="tfc.faint")
        with lock:
            console.print(framed(Group(top, info, hints), None, "tfc.faint", padding=(0, 1)))

    def prompt():
        mode = engine.session.mode
        line = Text("")
        line.append_text(mode_badge(mode))
        if engine.state().get("planPending"):
            line.append("  plan ready: 1 or /build to build it, or keep refining", style="tfc.warn")
        else:
            line.append("  " + MODE_HINTS.get(mode, ""), style="tfc.faint")
        with lock:
            # A hairline between turns; the person's own line follows the mode badge.
            console.rule(style="tfc.faint")
            console.print(line)
        caret = GLYPHS["caret"] + " "
        if not use_color:
            return caret
        # The caret is accent-colored and what the person types is sky-teal (the same hue
        # as their messages in the full-screen interface), so it never inherits the
        # terminal's default color. The color stays on until ``close`` resets it; every
        # later line is printed by the console with its own explicit colors.
        # \001 and \002 tell readline the escape codes take no width on screen.
        return "\001\033[38;2;139;156;247m\002%s\001\033[38;2;186;230;253m\002" % caret

    def notice(text, style="tfc.muted"):
        with lock:
            console.print(Text(str(text), style=style))

    def show_transcript():
        """Print the visible conversation: person lines after a caret, replies as Markdown."""
        for msg in engine.visible_messages():
            if msg["role"] == "user":
                line = Text(GLYPHS["caret"] + " ", style="tfc.accent")
                line.append(msg["content"], style="tfc.person")
                console.print(line)
            else:
                console.print(Markdown(msg["content"], code_theme=CODE_THEME))

    def close():
        with lock:
            stop_live()
            if use_color:
                # Undo the typed-text color the prompt left on, so the shell is unchanged.
                console.file.write("\033[0m")
                console.file.flush()

    view["header"] = header
    view["prompt"] = prompt
    view["continuation"] = "%s " % GLYPHS["more"]
    view["notice"] = notice
    view["show_transcript"] = show_transcript
    view["close"] = close
    return listener, view
