"""Optional ``textual`` 3-pane terminal workbench over ``SessionEngine`` (imported lazily).

The TUI is a view, not a conversation owner. It drives the same ``SessionEngine`` as the
REPL and the RPC server: the engine runs turns, persists sessions, enforces modes, and
emits events; the TUI folds those events with ``apply_workbench_event`` and renders them.

- Center: the chat log, plus a live line showing the Strategist's streamed text and tool
  steps while a turn runs. A pending ``ask_user`` question shows its numbered choices; a
  bare number answers with that choice.
- Left: delegation nodes. Right: per-agent context MMU telemetry.
- Slash commands are the engine's (``/agent``, ``/plan``, ``/build``, ``/auto``,
  ``/ask``, ``/sessions``, ``/resume``, ``/new``, ``/abort``, ``/quit``). The input
  placeholder names the current mode. In plan mode a proposed plan is printed in the chat
  log as Markdown, and ``1`` (or ``/build``) builds it. Escape aborts the running turn.
"""

import threading

from hotfix_coder.onboarding import classify_turn_failure, format_plain_failure
from hotfix_coder.state import apply_workbench_event, make_initial_workbench_state


def launch_tui(engine):
    """Launch the interactive Textual workbench bound to ``engine`` (a ``SessionEngine``)."""
    try:
        from textual.app import App
        from textual.containers import Horizontal, Vertical
        from textual.widgets import Footer, Header, Input, RichLog, Static
    except ImportError as exc:  # pragma: no cover
        raise RuntimeError(
            "Textual is not installed. Install optional TUI extras with: pip install -e '.[tui]'"
        ) from exc

    session = engine.session

    class TFCWorkbenchApp(App):
        TITLE = "Hotfix Workbench"
        BINDINGS = [("escape", "abort_turn", "Abort turn")]
        CSS = """
        #panes { height: 1fr; }
        #left_col { width: 26%; border: solid #3b4252; padding: 1; }
        #center_col { width: 48%; border: solid #4c566a; padding: 1; }
        #right_col { width: 26%; border: solid #3b4252; padding: 1; }
        #live_view { height: auto; max-height: 12; color: #a3be8c; }
        #prompt_box { dock: bottom; }
        """

        def __init__(self):
            super().__init__()
            # Same permanent one-row wheel rule as Neo V7. Textual's default is two.
            from hotfix_coder.neo_v7.kit import WHEEL_LINES, apply_one_row_scroll

            self.scroll_sensitivity_y = WHEEL_LINES
            apply_one_row_scroll(self)
            cap = int(session.config.get("per_agent_context_cap_tokens") or 50000)
            self.wb_state = make_initial_workbench_state(cap_tokens=cap)
            self.wb_state["mode"] = session.mode

        async def on_event(self, event):
            """Drop a duplicate wheel notch before any scrollable widget sees it."""
            from hotfix_coder.neo_v7.kit import accept_wheel_event

            if not accept_wheel_event(self, event):
                return
            await super().on_event(event)

        def compose(self):
            yield Header()
            with Horizontal(id="panes"):
                with Vertical(id="left_col"):
                    yield Static("Work Graph & Specialists", id="dag_view")
                with Vertical(id="center_col"):
                    yield RichLog(id="chat_log", wrap=True, highlight=True, markup=True)
                    yield Static("", id="live_view")
                with Vertical(id="right_col"):
                    yield Static("4-Zone Context MMU", id="mmu_view")
            yield Input(placeholder=self._placeholder(), id="prompt_box")
            yield Footer()

        def on_mount(self):
            self._app_thread_id = threading.get_ident()
            engine.add_listener(self._on_session_event)
            # Textual would otherwise focus the chat log (the first focusable widget), and
            # typing would go nowhere until the person pressed Tab.
            self.query_one("#prompt_box", Input).focus()
            log = self.query_one("#chat_log", RichLog)
            state = engine.state()
            log.write("[dim]session %s | mode %s | /help for commands[/dim]" % (state["sessionId"], state["mode"]))
            from hotfix_coder.environment_notice import strip_environment_notice

            for msg in engine.visible_messages():
                content = msg["content"]
                if msg["role"] == "user":
                    content = strip_environment_notice(content)
                self._write_message(msg["role"], content)

        def _placeholder(self):
            return "Message the Strategist [%s mode] (/help, Esc aborts)" % self.wb_state["mode"]

        def _write_message(self, role, text):
            log = self.query_one("#chat_log", RichLog)
            if role == "user":
                log.write("[bold cyan]You:[/bold cyan] %s" % text)
            else:
                log.write("[bold green]Strategist:[/bold green] %s" % text)

        def _on_session_event(self, ev):
            apply_workbench_event(self.wb_state, ev)
            # Turn events arrive on the engine's worker thread, but slash commands (a mode
            # switch, /new) emit on the app's own thread, where Textual refuses
            # call_from_thread; refresh directly there.
            if threading.get_ident() == self._app_thread_id:
                self._refresh_panels(ev)
            else:
                self.call_from_thread(self._refresh_panels, ev)

        def _refresh_panels(self, ev):
            if ev.get("_legacy_alias"):
                return
            etype = ev.get("type")
            if etype in ("hotfix_plan", "tfc_plan"):
                from rich.markdown import Markdown

                log = self.query_one("#chat_log", RichLog)
                log.write("[bold #8b9cf7]Plan[/bold #8b9cf7] [dim]%s[/dim]" % ev.get("path", ""))
                log.write(Markdown(ev.get("markdown") or ""))
            if etype in ("hotfix_turn_result", "tfc_turn_result"):
                failure = None
                if not ev.get("aborted"):
                    failure = classify_turn_failure(
                        reply=ev.get("reply") or "",
                        error=ev.get("error") or "",
                        config=session.config,
                        cwd=session.cwd,
                    )
                if failure is not None:
                    self.query_one("#chat_log", RichLog).write(
                        "[bold red]%s[/bold red]" % format_plain_failure(failure)
                    )
                elif ev.get("error"):
                    self.query_one("#chat_log", RichLog).write("[bold red]Error:[/bold red] %s" % ev["error"])
                else:
                    self._write_message("assistant", ev.get("reply") or "")
                question = self.wb_state.get("question")
                if ev.get("suspended") and question and question.get("options"):
                    for idx, option in enumerate(question["options"], start=1):
                        self.query_one("#chat_log", RichLog).write("  [%d] %s" % (idx, option))
            if etype == "mode_changed":
                self.query_one("#prompt_box", Input).placeholder = self._placeholder()

            live = ""
            if self.wb_state["busy"]:
                steps = " > ".join(self.wb_state["tool_steps"][-6:])
                live = (("[dim]%s[/dim]\n" % steps) if steps else "") + self.wb_state["text_buffer"][-1200:]
            self.query_one("#live_view", Static).update(live)

            dag_lines = ["[b]Work Graph & Delegation[/b]"]
            for rid, node in list(self.wb_state["delegation_nodes"].items())[-10:]:
                status = (node.get("verdict") or {}).get("status") or node.get("phase", "running")
                dag_lines.append("- %s (hop %s %s): %s" % (rid, node.get("hop"), node.get("role"), status))
            self.query_one("#dag_view", Static).update("\n".join(dag_lines))

            mmu_lines = ["[b]4-Zone Context MMU (Cap: %d)[/b]" % self.wb_state["cap_tokens"]]
            for aid, m in list(self.wb_state["mmu_by_agent"].items())[-5:]:
                mmu_lines.append(
                    "%s [%s]: %s/%s tok (Z1:%s Z2:%s Z3:%s Z4:%s | cache:%.0f%%)"
                    % (
                        aid,
                        m.get("role", "?"),
                        m.get("step_total_tokens", m.get("prompt_tokens_est", 0)),
                        m.get("cap_tokens", self.wb_state["cap_tokens"]),
                        m.get("zone1_tokens", 0),
                        m.get("zone2_tokens", 0),
                        m.get("zone3_tokens", 0),
                        m.get("zone4_tokens", 0),
                        float(m.get("cache_hit_ratio") or 0.0) * 100.0,
                    )
                )
            self.query_one("#mmu_view", Static).update("\n".join(mmu_lines))

        def action_abort_turn(self):
            if engine.is_running():
                engine.abort()
                self.query_one("#chat_log", RichLog).write("[dim](aborting...)[/dim]")

        def on_input_submitted(self, event):
            text = event.value.strip()
            event.input.value = ""
            if not text:
                return
            log = self.query_one("#chat_log", RichLog)

            slash = engine.handle_slash(text)
            if slash is not None:
                if slash.get("quit"):
                    self.exit()
                    return
                if slash.get("output"):
                    log.write("[dim]%s[/dim]" % slash["output"])
                if text.startswith("/resume") or text.startswith("/new"):
                    log.clear()
                    from hotfix_coder.environment_notice import strip_environment_notice

                    for msg in engine.visible_messages():
                        content = msg["content"]
                        if msg["role"] == "user":
                            content = strip_environment_notice(content)
                        self._write_message(msg["role"], content)
                return

            question = self.wb_state.get("question")
            if question and question.get("options") and text.isdigit():
                idx = int(text)
                if 1 <= idx <= len(question["options"]):
                    text = question["options"][idx - 1]

            self._write_message("user", text)
            result = engine.submit(text)
            if result.get("queued"):
                log.write("[dim](queued as a follow-up)[/dim]")

    TFCWorkbenchApp().run()
