"""The Server area: a full screen over chat, shaped like the Routines dashboard."""

import os

from textual.containers import Horizontal, Vertical
from textual.screen import Screen
from textual.widgets import Button, OptionList, Static
from textual.widgets.option_list import Option

from hotfix_coder.neo_v7 import server_view as view
from hotfix_coder.neo_v7.header import NeoHeader
from hotfix_coder.neo_v7.i18n import t


REFRESH_S = 3.0


class ServerScreen(Screen):
    """Overview, bots, conversations, settings, and logs."""

    def __init__(self, page="overview"):
        super().__init__()
        self._page = page if page in view.PAGES else "overview"
        self._bot_id = ""
        self._chat_id = ""
        self._key_id = ""
        self._hook_id = ""
        self._data = None
        self._message = ""

    def compose(self):
        """Compose the standard top bar, tabs, body, and actions."""
        yield NeoHeader(rename=False, routines_copy=True)
        with Horizontal(id="server-toolbar"):
            yield Button(t("Back"), id="server-back")
            for page in ("overview", "bots", "chats", "keys", "hooks", "settings", "logs"):
                yield Button(page, id="server-tab-%s" % page)
        yield Static("", id="server-head", markup=False)
        yield OptionList(id="server-list")
        yield Static("", id="server-body", markup=False)
        with Horizontal(id="server-actions"):
            yield Button(t("Turn on"), id="server-on")
            yield Button(t("Turn off"), id="server-off")
            yield Button(t("Restart"), id="server-restart")
            yield Button(t("Accept"), id="server-accept")
            yield Button(t("Pair"), id="server-pair")
            yield Button(t("Pause"), id="server-pause")
            yield Button(t("Resume"), id="server-resume")
            yield Button(t("Stop"), id="server-stop")
            yield Button(t("New session"), id="server-new")
            yield Button(t("Take over"), id="server-take")
            yield Button(t("Continue in Coder"), id="server-continue")
            yield Button(t("Release"), id="server-release")
            yield Button(t("Mint key"), id="server-mint")
            yield Button(t("Revoke key"), id="server-revoke")
            yield Button(t("Ingress on"), id="server-ingress-on")
            yield Button(t("Ingress off"), id="server-ingress-off")
        yield Static("", id="server-message", markup=False)

    def on_mount(self):
        """Load at once and refresh on a timer."""
        self.app._sync_header_icons()
        self.app._paint_header_identity()
        self.app._sync_tooltips()
        self.set_interval(REFRESH_S, self.reload)
        self.reload()

    def reload(self):
        """Read the server files and redraw."""
        home = None
        try:
            from hotfix_server.store import hotfix_home

            home = hotfix_home()
        except Exception:
            home = None
        self._data = view.read_data(home)
        self._draw()

    def _draw(self):
        """Paint the current page."""
        data = self._data or {}
        head = self.query_one("#server-head", Static)
        body = self.query_one("#server-body", Static)
        listing = self.query_one("#server-list", OptionList)
        listing.clear_options()
        if self._page == "overview":
            head.update("Overview")
            body.update("\n".join(view.overview_lines(data)))
        elif self._page == "bots":
            head.update("Bots")
            body.update("")
            for row in data.get("bots") or []:
                listing.add_option(Option(view.bot_line(row), id="bot:%s" % row["bot"]["id"]))
        elif self._page == "chats":
            head.update("Conversations")
            body.update("Open a conversation, then Take over or Continue in Coder.")
            for chat in data.get("chats") or []:
                listing.add_option(Option(view.chat_line(chat), id="chat:%s:%s" % (chat.get("bot_id"), chat.get("chat_id"))))
        elif self._page == "chat":
            head.update("Conversation")
            body.update(self._chat_detail(data))
        elif self._page == "keys":
            head.update("Keys")
            body.update("Mint shows the raw key once. Ingress is a second opt-in and stays on loopback.")
            for row in data.get("keys") or []:
                listing.add_option(Option(
                    "%s %s %s" % (row.get("id"), row.get("label") or "", row.get("status")),
                    id="key:%s" % row.get("id"),
                ))
        elif self._page == "hooks":
            head.update("Hooks")
            body.update("A hook stores the event and answers at once. Work never runs in the request.")
            for row in data.get("hooks") or []:
                listing.add_option(Option(
                    "%s %s" % (row.get("id"), row.get("action") or "inbox"),
                    id="hook:%s" % row.get("id"),
                ))
        elif self._page == "settings":
            head.update("Settings")
            values = data.get("settings") or {}
            lines = []
            for key in sorted(values):
                lines.append("%s: %s" % (key, values[key]))
            body.update("\n".join(lines))
        elif self._page == "logs":
            head.update("Logs")
            text = data.get("log") or ""
            events = data.get("events") or []
            extra = "\n".join(str(item) for item in events[-20:])
            body.update((text[-4000:] + "\n\n" + extra).strip())
        self.query_one("#server-message", Static).update(self._message)

    def _chat_detail(self, data):
        """Return detail text for the selected conversation."""
        from hotfix_server import chats
        from hotfix_server.store import hotfix_home

        home = hotfix_home()
        chat = chats.load_chat(self._bot_id, self._chat_id, home)
        if chat is None:
            return "Unknown conversation."
        messages = []
        path_rows = chats.chat_dir(self._bot_id, self._chat_id, home)
        from hotfix_server import store
        import os

        rows = store.read_lines(os.path.join(path_rows, "messages.jsonl"), limit=30)
        for row in rows:
            messages.append("%s: %s" % (row.get("direction") or "", row.get("text") or ""))
        turns = chats.recent_turns(self._bot_id, self._chat_id, 0, home)
        lines = [
            view.chat_line(chat),
            "session: %s" % chats.session_id(chat),
            "Take over holds this conversation. Continue in Coder opens the same session.",
            "",
        ]
        lines.extend(messages)
        if turns:
            last = turns[-1]
            lines.append("last turn: %s" % (last.get("state") or ""))
        return "\n".join(lines)

    def on_button_pressed(self, event):
        """Handle tabs, back, and actions."""
        bid = event.button.id or ""
        if bid == "server-back":
            self.dismiss(None)
            return
        if bid.startswith("server-tab-"):
            self._page = bid[len("server-tab-"):]
            self.reload()
            return
        self._run_action(bid)

    def on_option_list_option_selected(self, event):
        """Open a bot or a conversation."""
        option_id = event.option.id or ""
        if option_id.startswith("key:"):
            self._key_id = option_id.split(":", 1)[1]
            return
        if option_id.startswith("hook:"):
            self._hook_id = option_id.split(":", 1)[1]
            return
        if option_id.startswith("bot:"):
            self._bot_id = option_id.split(":", 1)[1]
            self._page = "chats"
            self.reload()
        elif option_id.startswith("chat:"):
            parts = option_id.split(":")
            if len(parts) == 3:
                self._bot_id = parts[1]
                self._chat_id = parts[2]
                self._page = "chat"
                self.reload()

    def _run_action(self, bid):
        """Run one Server action from a click."""
        from hotfix_coder.server.cli import worker_argv
        from hotfix_server import client
        from hotfix_server import launcher
        from hotfix_server import settings
        from hotfix_server.store import hotfix_home
        import hotfix_server
        import time

        home = hotfix_home()
        try:
            if bid == "server-accept":
                settings.record_consent(hotfix_server.__version__, time.time(), home)
                self._message = "Consent recorded."
            elif bid == "server-on":
                if not settings.consent(home):
                    self._message = "Accept the consent text first."
                elif client.is_running(home):
                    self._message = "Already on."
                else:
                    facts = launcher.entry_facts(home, worker_argv())
                    launcher.turn_on(home, facts)
                    self._message = "Starting."
            elif bid == "server-off":
                if client.is_running(home):
                    try:
                        client.call("POST", "/v1/shutdown", home_dir=home)
                    except (client.ServerDown, client.ServerError):
                        pass
                launcher.turn_off(home)
                self._message = "Off."
            elif bid == "server-restart":
                if client.is_running(home):
                    client.call("POST", "/v1/restart", home_dir=home)
                    self._message = "Restarting."
            elif bid == "server-pair" and self._bot_id:
                body = client.call("POST", "/v1/bots/%s/pair" % self._bot_id, home_dir=home)
                self._message = "Pairing code: %s" % body.get("code")
            elif bid == "server-pause" and self._page == "chat":
                client.call("POST", "/v1/chats/%s/%s/pause" % (self._bot_id, self._chat_id), home_dir=home)
                self._message = "Paused."
            elif bid == "server-pause" and self._bot_id:
                client.call("POST", "/v1/bots/%s/pause" % self._bot_id, home_dir=home)
                self._message = "Paused."
            elif bid == "server-resume" and self._page == "chat":
                client.call("POST", "/v1/chats/%s/%s/resume" % (self._bot_id, self._chat_id), home_dir=home)
                self._message = "Resumed."
            elif bid == "server-resume" and self._bot_id:
                client.call("POST", "/v1/bots/%s/resume" % self._bot_id, home_dir=home)
                self._message = "Resumed."
            elif bid == "server-stop" and self._chat_id:
                client.call("POST", "/v1/chats/%s/%s/stop" % (self._bot_id, self._chat_id), home_dir=home)
                self._message = "Stop requested."
            elif bid == "server-new" and self._chat_id:
                client.call("POST", "/v1/chats/%s/%s/new" % (self._bot_id, self._chat_id), home_dir=home)
                self._message = "New session."
            elif bid == "server-mint":
                minted = client.call("POST", "/v1/keys", {"label": "coder"}, home_dir=home)
                self._message = "Key (shown once): %s" % minted.get("key")
            elif bid == "server-revoke" and self._key_id:
                client.call("DELETE", "/v1/keys/%s" % self._key_id, home_dir=home)
                self._message = "Revoked."
            elif bid == "server-ingress-on":
                client.call("PUT", "/v1/config", {"ingress_enabled": 1}, home_dir=home)
                self._message = "Ingress on."
            elif bid == "server-ingress-off":
                client.call("PUT", "/v1/config", {"ingress_enabled": 0}, home_dir=home)
                self._message = "Ingress off."
            elif bid == "server-take" and self._chat_id:
                holder = "coder:%s" % (os.environ.get("HOTFIX_CLIENT_ID") or "window")
                client.call(
                    "POST",
                    "/v1/chats/%s/%s/lease" % (self._bot_id, self._chat_id),
                    {"holder": holder},
                    home_dir=home,
                )
                attach = getattr(self.app, "attach_server_chat", None)
                if callable(attach):
                    attach(self._bot_id, self._chat_id, continue_session=False)
                self._message = "Taken over."
            elif bid == "server-continue" and self._chat_id:
                holder = "coder:%s" % (os.environ.get("HOTFIX_CLIENT_ID") or "window")
                client.call(
                    "POST",
                    "/v1/chats/%s/%s/lease" % (self._bot_id, self._chat_id),
                    {"holder": holder},
                    home_dir=home,
                )
                attach = getattr(self.app, "attach_server_chat", None)
                if callable(attach):
                    attach(self._bot_id, self._chat_id, continue_session=True)
                self.dismiss(None)
                return
            elif bid == "server-release" and self._chat_id:
                client.call(
                    "POST",
                    "/v1/chats/%s/%s/release" % (self._bot_id, self._chat_id),
                    home_dir=home,
                )
                release = getattr(self.app, "release_server_chat", None)
                if callable(release):
                    release()
                self._message = "Released."
        except Exception as exc:
            self._message = str(exc)
        self.reload()
