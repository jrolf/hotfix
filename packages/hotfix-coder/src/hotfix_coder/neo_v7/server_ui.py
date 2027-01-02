"""Server in the chat: the header mark, the dashboard, and approval cards."""

import os

from textual.containers import Horizontal, Vertical
from textual.widgets import Button, Static

from hotfix_coder.neo_v7.i18n import t


class ServerCard(Vertical):
    """One approval card for a server change an agent proposed."""

    def __init__(self, proposal, on_answer):
        super().__init__(classes="server-card")
        self.proposal = proposal
        self._on_answer = on_answer
        self.answered = False

    def compose(self):
        """Compose the title, the detail, and Approve / Cancel."""
        kind = self.proposal.get("kind") or "change"
        yield Static(t("Hotfix server"), classes="server-card-title")
        yield Static(self.proposal.get("summary") or kind, markup=False)
        with Horizontal():
            yield Button(t("Approve"), id="server-card-approve")
            yield Button(t("Cancel"), id="server-card-cancel")

    def on_button_pressed(self, event):
        """Send the click to the app."""
        event.stop()
        if self.answered:
            return
        self.answered = True
        choice = "approve" if event.button.id == "server-card-approve" else "cancel"
        self._on_answer(self, choice)


class ServerMixin:
    """The app's side of the Hotfix server."""

    def _server_start(self):
        """Refresh the header mark and look for proposal cards."""
        self._server_card = None
        self._server_attach = None
        if self._engine is None:
            return
        self.set_interval(2.0, self._server_sync_mark)
        self.set_interval(1.0, self._server_poll)
        self._server_sync_mark()

    def open_server(self, page="overview"):
        """Open the Server area over the chat."""
        from hotfix_coder.neo_v7.server_screen import ServerScreen

        self.push_screen(ServerScreen(page=page))

    def _server_sync_mark(self):
        """Paint the satellite-dish icon from disk. No HTTP."""
        try:
            from hotfix_coder.neo_v7.server_view import icon_state
            from hotfix_server.store import hotfix_home

            state = icon_state(hotfix_home())
        except Exception:
            return
        for header in self._each_header():
            for button in header.query("#neo-server-btn"):
                button.set_class(state == "not-set-up", "idle")
                button.set_class(state == "trouble", "attention")
                button.set_class(state == "off", "idle")

    def _server_poll(self):
        """Show server proposal cards meant for this window."""
        client_id = os.environ.get("HOTFIX_CLIENT_ID") or ""
        if not client_id:
            return
        try:
            from hotfix_coder.server.proposals import take_proposals
            from hotfix_server.store import hotfix_home

            proposals = take_proposals(client_id, hotfix_home())
        except Exception:
            return
        for proposal in proposals:
            self._server_show(proposal)

    def _server_show(self, proposal):
        """Mount one server approval card."""
        card = ServerCard(proposal, self._server_answer)
        previous = getattr(self, "_server_card", None)
        if previous is not None and previous.is_attached and not previous.answered:
            previous.remove()
        self._server_card = card
        self._mount_to_stage(card)

    def _server_answer(self, card, choice):
        """Apply or drop one proposal."""
        card.remove()
        if choice != "approve":
            self.notify(t("Cancelled."))
            return
        kind = card.proposal.get("kind") or ""
        try:
            self._server_apply(kind, card.proposal)
            self.notify(t("Done."))
        except Exception as exc:
            self.notify(str(exc))

    def _server_apply(self, kind, proposal):
        """Carry out an approved server change."""
        from hotfix_coder.server.cli import worker_argv
        from hotfix_server import client
        from hotfix_server import launcher
        from hotfix_server import settings
        from hotfix_server.store import hotfix_home
        import hotfix_server
        import time

        home = hotfix_home()
        if kind == "up":
            if not settings.consent(home):
                settings.record_consent(hotfix_server.__version__, time.time(), home)
            if not client.is_running(home):
                facts = launcher.entry_facts(home, worker_argv())
                launcher.turn_on(home, facts)
            return
        if kind == "down":
            if client.is_running(home):
                try:
                    client.call("POST", "/v1/shutdown", home_dir=home)
                except (client.ServerDown, client.ServerError):
                    pass
            launcher.turn_off(home)
            return
        if kind == "key_mint":
            minted = client.call("POST", "/v1/keys", {"label": proposal.get("label") or ""}, home_dir=home)
            self.notify("Key (shown once): %s" % minted.get("key"), timeout=20)
            return
        if kind == "ingress_on":
            client.call("PUT", "/v1/config", {"ingress_enabled": 1}, home_dir=home)
            return
        if kind == "bot_add":
            client.call(
                "POST",
                "/v1/bots",
                {"token_slot": proposal.get("token_slot"), "folder": proposal.get("folder") or ""},
                home_dir=home,
            )
            return
        raise ValueError("Unknown server proposal.")

    def attach_server_chat(self, bot_id, chat_id, continue_session=False):
        """Hold a conversation. Continue opens the chat's own session folder."""
        self._server_attach = {"bot_id": bot_id, "chat_id": chat_id}
        self.set_interval(20.0, self._server_renew_lease)
        if continue_session:
            self._open_server_session(bot_id, chat_id)

    def release_server_chat(self):
        """Stop holding the conversation."""
        self._server_attach = None

    def _server_renew_lease(self):
        """Renew the lease while this window holds a conversation."""
        attach = getattr(self, "_server_attach", None)
        if not attach:
            return
        try:
            from hotfix_server import client
            from hotfix_server.store import hotfix_home

            holder = "coder:%s" % (os.environ.get("HOTFIX_CLIENT_ID") or "window")
            client.call(
                "POST",
                "/v1/chats/%s/%s/lease" % (attach["bot_id"], attach["chat_id"]),
                {"holder": holder},
                home_dir=hotfix_home(),
            )
        except Exception:
            return

    def _open_server_session(self, bot_id, chat_id):
        """Open the conversation session in this window, in place."""
        from hotfix_coder.engine_client import open_engine
        from hotfix_harness.generations import effective_pin
        from hotfix_server import bots
        from hotfix_server import chats
        from hotfix_server.store import hotfix_home

        home = hotfix_home()
        bot = bots.load_bot(bot_id, home)
        chat = chats.load_chat(bot_id, chat_id, home)
        if bot is None or chat is None:
            raise ValueError("Unknown conversation.")
        folder = bot.get("folder") or os.getcwd()
        sessions_dir = os.path.join(chats.chat_dir(bot_id, chat_id, home), "session")
        os.makedirs(sessions_dir, exist_ok=True)
        sid = chats.session_id(chat)
        harness = bot.get("harness") or effective_pin()
        engine = open_engine(harness, folder, resume=sid, session_id=sid, sessions_dir=sessions_dir)
        old = self._engine
        if self._bridge is not None:
            self._bridge.detach()
        closer = getattr(old, "close", None)
        if callable(closer):
            closer()
        from hotfix_coder.neo_v7.bridge import EngineBridge

        self._engine = engine
        self._bridge = EngineBridge(engine, self)
        self._bridge.attach()
        self._refresh_from_engine()
        self._rebuild_history()

    def server_reply_if_attached(self, text):
        """Send a finished Coder reply back to Telegram."""
        attach = getattr(self, "_server_attach", None)
        if not attach or not text:
            return
        try:
            from hotfix_server import client
            from hotfix_server.store import hotfix_home

            client.call(
                "POST",
                "/v1/chats/%s/%s/reply" % (attach["bot_id"], attach["chat_id"]),
                {"text": text},
                home_dir=hotfix_home(),
            )
        except Exception:
            return
