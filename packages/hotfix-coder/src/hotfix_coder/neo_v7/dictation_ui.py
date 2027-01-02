"""Dictation widgets and the app mixin for hold-to-talk in Neo V7.

``dictation_view`` decides the words. This module draws them, opens the
microphone, and inserts the transcript. ``app.py`` only calls into the mixin.
"""

import os
import subprocess
import sys
import threading
import time

from textual.containers import Horizontal, Vertical
from textual.widgets import Button, OptionList, Static
from textual.widgets.option_list import Option

from hotfix_coder.dictation import audio
from hotfix_coder.dictation import capture
from hotfix_coder.dictation import catalog
from hotfix_coder.dictation import hold
from hotfix_coder.dictation import stt
from hotfix_coder.neo_v7 import dictation_view
from hotfix_coder.neo_v7.i18n import t
from hotfix_coder.neo_v7.kit import CenteredModal, NeoInput
from hotfix_coder.neo_v7.tokens import GLYPHS
from hotfix_harness.sovereignty.credentials import save_credential
from hotfix_harness.sovereignty.secrets import get_secret


MIN_HOLD_SECONDS = 0.35
TICK_SECONDS = 0.03


class DictationSetupScreen(CenteredModal):
    """One setup flow for onboarding, Settings, /voice, the Menu, and the chord."""

    def __init__(self, settings, save_settings=None, motion="full"):
        """Start on the provider step. Nothing is saved until the check passes."""
        super().__init__(motion=motion)
        self._settings = settings or {}
        self._save_settings = save_settings
        self._catalog = catalog.load_catalog()
        self._provider_id = "openrouter"
        self._model_id = catalog.default_model("openrouter")
        self._typed_model = ""
        self._pending_key = ""
        self._step = "provider"
        self._attempt = 0
        self._check_ok = False
        self._try_text = ""
        self._try_recorder = None
        self._try_probe = None
        self._try_timer = None
        self._try_started = 0.0
        self._try_last_seen = 0.0
        self._try_repeats = 0

    def compose(self):
        """Compose the title, body, hints, and footer."""
        with Vertical(classes="modal-shell-picker"):
            yield Static(t("Talk Instead of Typing"), id="dict-title", classes="modal-title")
            yield Vertical(id="dict-body")
            yield Static("", id="dict-hints", classes="modal-hints")
            with Horizontal(classes="modal-footer"):
                yield Button(t("Back"), id="dict-back", classes="neo-pipe-btn")
                yield Button(t("Not Now"), id="dict-skip", classes="neo-pipe-btn")

    def on_mount(self):
        """Paint the first step."""
        super().on_mount()
        self._render_step()

    def on_click(self, event):
        """A click outside the box is Not Now."""
        if event.widget is self:
            self.dismiss(None)

    def on_unmount(self):
        """Stop a try recording if the screen leaves while the mic is open."""
        self._try_stop()
        parent = getattr(super(), "on_unmount", None)
        if callable(parent):
            parent()

    def dismiss(self, result=None):
        """Stop a try recording, then close the setup screen."""
        self._try_stop()
        super().dismiss(result)

    def _has_key(self, provider_id=None):
        """Return True when a key for the provider is saved or pending."""
        provider = catalog.provider_entry(provider_id or self._provider_id)
        if provider is None:
            return False
        if self._pending_key and (provider_id is None or provider_id == self._provider_id):
            return True
        secret = str(provider.get("secret") or "")
        return bool(secret and get_secret(secret))

    def _steps(self):
        """Return the step ids for the current provider."""
        provider = catalog.provider_entry(self._provider_id)
        return dictation_view.setup_steps(provider, self._has_key())

    def _render_step(self):
        """Rebuild the body for ``self._step``."""
        self._try_stop()
        body = self.query_one("#dict-body", Vertical)
        body.remove_children()
        hints = self.query_one("#dict-hints", Static)
        if self._step == "provider":
            self._render_provider(body, hints)
        elif self._step == "key":
            self._render_key(body, hints)
        elif self._step == "model":
            self._render_model(body, hints)
        elif self._step == "check":
            self._render_check(body, hints)
        else:
            self._render_try(body, hints)

    def _render_provider(self, body, hints):
        """Show the three providers, OpenRouter first."""
        rows = dictation_view.provider_rows(self._catalog, lambda name: bool(get_secret(name)))
        options = OptionList(id="dict-provider-list")
        body.mount(options)
        for row in rows:
            options.add_option(Option(row["label"] + "  " + row["note"], id=row["id"]))
        options.highlighted = 0
        hints.update(t("Enter select"))
        options.focus()

    def _render_key(self, body, hints):
        """Show a masked key field and a Connect button."""
        provider = catalog.provider_entry(self._provider_id) or {}
        body.mount(Static(t("Paste the %(name)s key.", name=provider.get("name") or "")))
        body.mount(NeoInput(placeholder=t("API key"), password=True, id="dict-key"))
        body.mount(Button(t("Connect"), id="dict-connect", classes="onb-primary-btn"))
        url = str(provider.get("key_url") or "")
        if url:
            body.mount(Static(t("Get a key at %(site)s", site=url)))
        hints.update(t("Enter connect"))
        self.query_one("#dict-key", NeoInput).focus()

    def _render_model(self, body, hints):
        """Show the ranked model list, best first."""
        provider = catalog.provider_entry(self._provider_id) or {}
        rows = dictation_view.model_rows(provider)
        options = OptionList(id="dict-model-list")
        body.mount(options)
        for row in rows:
            options.add_option(Option(row["label"] + "  " + row["why"], id=row["id"]))
        options.highlighted = 0
        if self._provider_id == "openrouter":
            body.mount(NeoInput(placeholder=t("Or type any other model id"), id="dict-model-typed"))
        hints.update(t("Enter select"))
        options.focus()

    def _render_check(self, body, hints):
        """Run the check clip on a worker thread."""
        body.mount(Static(t("Checking..."), id="dict-check-status"))
        hints.update(t("Checking..."))
        self._attempt += 1
        attempt = self._attempt
        worker = threading.Thread(target=self._run_check, args=(attempt,), daemon=True)
        worker.start()

    def _render_try(self, body, hints):
        """Invite a hold-to-talk try, then Done."""
        body.mount(Static(t("Hold Ctrl+Space and say a sentence.")))
        body.mount(Static(self._try_text, id="dict-try-text"))
        body.mount(Button(t("Done"), id="dict-done", classes="onb-primary-btn"))
        if sys.platform == "darwin":
            body.mount(
                Static(
                    t("Cmd+Space works after you free it from Spotlight. Ctrl+Space works everywhere.")
                )
            )
            body.mount(Button(t("Open Keyboard Settings"), id="dict-keyboard", classes="neo-pipe-btn"))
        hints.update(t("Hold Ctrl+Space to try"))
        self.query_one("#dict-done", Button).focus()

    def _run_check(self, attempt):
        """Send the check clip and post the result back."""
        provider = catalog.provider_entry(self._provider_id) or {}
        key = self._pending_key or get_secret(provider.get("secret") or "")
        result = stt.check_provider(self._provider_id, self._model_id, key)
        self.app.call_from_thread(self._after_check, attempt, result)

    def _after_check(self, attempt, result):
        """Save only when the check passed and this attempt is still current."""
        if attempt != self._attempt or not self.is_attached:
            return
        status = self.query_one("#dict-check-status", Static)
        if result.get("ok"):
            self._check_ok = True
            self._save_setup()
            status.update(t("Check passed."))
            self._step = "try"
            self._render_step()
            return
        kind = result.get("kind") or "server"
        status.update(dictation_view.failure_sentence(kind))

    def _save_setup(self):
        """Write the key and the dictation settings after a passing check."""
        provider = catalog.provider_entry(self._provider_id) or {}
        secret = str(provider.get("secret") or "")
        if self._pending_key and secret:
            save_credential(secret, self._pending_key)
        updates = {
            "dictation_enabled": True,
            "dictation_provider": self._provider_id,
            "dictation_model": self._model_id,
        }
        self._settings.update(updates)
        if callable(self._save_settings):
            self._save_settings(updates)

    def _go_next(self):
        """Advance to the next setup step."""
        steps = self._steps()
        if self._step not in steps:
            self._step = steps[0]
        else:
            index = steps.index(self._step)
            if index + 1 < len(steps):
                self._step = steps[index + 1]
        self._render_step()

    def _go_back(self):
        """Step back, or dismiss on the first step."""
        steps = self._steps()
        if self._step in steps:
            index = steps.index(self._step)
            if index > 0:
                self._step = steps[index - 1]
                self._render_step()
                return
        self.dismiss(None)

    def on_input_submitted(self, event):
        """Enter in the key field connects. Enter in the model field uses the typed id."""
        iid = event.input.id or ""
        if iid == "dict-key":
            self._pending_key = str(event.input.value or "").strip()
            if self._pending_key:
                self._go_next()
            return
        if iid == "dict-model-typed":
            typed = str(event.input.value or "").strip()
            if typed:
                self._model_id = typed
                self._go_next()

    def on_button_pressed(self, event):
        """Handle Back, Not Now, Connect, Done, and Keyboard settings."""
        bid = event.button.id or ""
        if bid == "dict-back":
            self._go_back()
            return
        if bid == "dict-skip":
            self.dismiss(None)
            return
        if bid == "dict-connect":
            field = self.query_one("#dict-key", NeoInput)
            self._pending_key = str(field.value or "").strip()
            if self._pending_key:
                self._go_next()
            return
        if bid == "dict-done":
            self.dismiss({"ok": True})
            return
        if bid == "dict-keyboard":
            _open_keyboard_settings()

    def on_option_list_option_selected(self, event):
        """Pick a provider or a model and advance."""
        oid = str(event.option.id or "")
        if event.option_list.id == "dict-provider-list":
            self._provider_id = oid
            self._model_id = catalog.default_model(oid)
            self._pending_key = ""
            self._go_next()
            return
        if event.option_list.id == "dict-model-list":
            typed = ""
            for field in self.query("#dict-model-typed"):
                typed = str(field.value or "").strip()
            self._model_id = typed or oid
            self._go_next()

    def on_key(self, event):
        """Hold Ctrl+Space on the try step uses the same chord as the composer."""
        key = str(event.key or "")
        if self._step != "try":
            return
        if key in ("ctrl+@", "ctrl+at", "ctrl+space", "super+space"):
            event.stop()
            self._try_begin()

    def _try_stop(self):
        """Stop a try recording and drop any in-flight try transcript."""
        self._attempt += 1
        if self._try_timer is not None:
            self._try_timer.stop()
            self._try_timer = None
        recorder = self._try_recorder
        self._try_recorder = None
        if recorder is not None:
            recorder.cancel()

    def _try_begin(self):
        """Start a try recording."""
        if os.environ.get("SSH_CONNECTION"):
            self.query_one("#dict-try-text", Static).update(
                t("Dictation needs a local microphone. This session is over SSH.")
            )
            return
        if self._try_recorder is not None:
            self._try_repeats += 1
            self._try_last_seen = time.time()
            return
        try:
            recorder = capture.Recorder()
            recorder.start()
        except Exception as exc:
            self.query_one("#dict-try-text", Static).update(str(exc))
            return
        self._try_recorder = recorder
        self._try_probe = hold.make_hold_probe()
        self._try_started = time.time()
        self._try_last_seen = self._try_started
        self._try_repeats = 1
        self._try_timer = self.set_interval(TICK_SECONDS, self._try_tick)

    def _try_tick(self):
        """Finish the try when the chord is released."""
        if self._try_recorder is None:
            return
        now = time.time()
        released = False
        if self._try_probe is not None:
            released = not bool(self._try_probe())
        else:
            released = hold.heartbeat_released(
                now, self._try_started, self._try_last_seen, self._try_repeats
            )
        if released:
            self._try_finish()

    def _try_finish(self):
        """Stop the try recording and transcribe it."""
        recorder = self._try_recorder
        self._try_recorder = None
        if self._try_timer is not None:
            self._try_timer.stop()
            self._try_timer = None
        if recorder is None:
            return
        raw, rate, channels = recorder.stop()
        settings = catalog.load_catalog().get("audio") or {}
        prepared = audio.prepare_audio(raw, rate, channels, settings)
        if not prepared.get("has_speech"):
            self.query_one("#dict-try-text", Static).update(t("No speech heard."))
            return
        provider = catalog.provider_entry(self._provider_id) or {}
        key = self._pending_key or get_secret(provider.get("secret") or "")
        config = {
            "enabled": True,
            "provider": self._provider_id,
            "model": self._model_id,
            "language": "",
        }
        self._attempt += 1
        attempt = self._attempt
        worker = threading.Thread(
            target=self._try_transcribe,
            args=(attempt, config, key, prepared["samples"]),
            daemon=True,
        )
        worker.start()

    def _try_transcribe(self, attempt, config, key, samples):
        """Transcribe the try clip off the interface thread."""
        result = stt.transcribe(config, key, samples)
        self.app.call_from_thread(self._try_done, attempt, result)

    def _try_done(self, attempt, result):
        """Show the try transcript."""
        if attempt != self._attempt or not self.is_attached:
            return
        if result.get("ok"):
            self._try_text = result.get("text") or ""
            self.query_one("#dict-try-text", Static).update(self._try_text)
            return
        self.query_one("#dict-try-text", Static).update(
            dictation_view.failure_sentence(result.get("kind"))
        )


class DictationMixin:
    """Hold-to-talk on the Neo V7 composer. Idle until the chord or the Mic chip."""

    def _dictation_start_state(self):
        """Set the idle dictation fields. Called from ``NeoV7App.__init__``."""
        self._dict_state = "idle"
        self._dict_recorder = None
        self._dict_attempt = 0
        self._dict_started = 0.0
        self._dict_last_seen = 0.0
        self._dict_repeats = 0
        self._dict_probe = None
        self._dict_connection = None
        self._dict_timer = None
        self._dict_source = ""
        self._dict_tick_count = 0
        self._dict_connect_gen = 0

    def action_dictation_key(self):
        """Bound action for Ctrl+Space and Cmd+Space."""
        if len(getattr(self, "_screen_stack", []) or []) > 1:
            screen = self.screen
            if isinstance(screen, DictationSetupScreen):
                screen._try_begin()
            return
        config = catalog.dictation_config(self._settings)
        problem = catalog.config_problem(config, get_secret)
        if (not config.get("enabled")) or problem:
            self.open_dictation_setup()
            return
        if self._dict_state == "idle":
            self._dictation_begin("key")
            return
        if self._dict_state == "recording":
            self._dict_repeats += 1
            self._dict_last_seen = time.time()

    def _dictation_begin(self, source):
        """Open the microphone and start the hold timer."""
        if os.environ.get("SSH_CONNECTION"):
            self.notify(t("Dictation needs a local microphone. This session is over SSH."), severity="warning")
            return
        try:
            recorder = capture.Recorder()
            recorder.start()
        except Exception as exc:
            status = capture.microphone_status()
            sentence = status.get("problem") or str(exc)
            self.notify(sentence, severity="warning")
            return
        self._dict_recorder = recorder
        self._dict_source = source
        self._dict_state = "recording"
        self._dict_started = time.time()
        self._dict_last_seen = self._dict_started
        self._dict_repeats = 1
        self._dict_tick_count = 0
        self._dict_probe = hold.make_hold_probe()
        provider = catalog.dictation_config(self._settings).get("provider")
        self._dict_connect_gen += 1
        connect_gen = self._dict_connect_gen
        worker = threading.Thread(
            target=self._dictation_open_connection,
            args=(provider, connect_gen),
            daemon=True,
        )
        worker.start()
        box = self.query_one("#neo-composer-box")
        box.add_class("dictating")
        self._dictation_paint()
        self._dict_timer = self.set_interval(TICK_SECONDS, self._dictation_tick)

    def _dictation_open_connection(self, provider, connect_gen):
        """Open the HTTPS connection while the person is speaking."""
        try:
            connection = stt.open_connection(provider)
        except Exception:
            connection = None
        if connect_gen != self._dict_connect_gen:
            if connection is not None:
                try:
                    connection.close()
                except Exception:
                    pass
            return
        self._dict_connection = connection

    def _dictation_tick(self):
        """Repaint the status row, stop at max seconds, and finish on release."""
        if self._dict_state != "recording" or self._dict_recorder is None:
            return
        self._dict_tick_count += 1
        if self._dict_tick_count % 3 == 0:
            self._dictation_paint()
        max_seconds = float(catalog.load_catalog().get("max_seconds") or 120)
        if self._dict_recorder.seconds() >= max_seconds:
            self._dictation_finish()
            return
        now = time.time()
        released = False
        if self._dict_source == "mouse":
            return
        if self._dict_probe is not None:
            released = not bool(self._dict_probe())
        else:
            released = hold.heartbeat_released(
                now, self._dict_started, self._dict_last_seen, self._dict_repeats
            )
        if released:
            self._dictation_finish()

    def _dictation_paint(self):
        """Update the status row from the recorder."""
        rows = list(self.query("#neo-dictation-status"))
        if not rows or self._dict_recorder is None:
            return
        seconds = self._dict_recorder.seconds()
        level = self._dict_recorder.level()
        motion = self._settings.get("motion") or "full"
        state = "transcribing" if self._dict_state == "transcribing" else "listening"
        rows[0].update(dictation_view.status_line(state, seconds, level, motion))

    def _dictation_finish(self):
        """Stop recording and transcribe, or cancel a short tap."""
        if self._dict_state != "recording":
            return
        recorder = self._dict_recorder
        elapsed = 0.0
        if recorder is not None:
            elapsed = recorder.seconds()
        if self._dict_timer is not None:
            self._dict_timer.stop()
            self._dict_timer = None
        if elapsed < MIN_HOLD_SECONDS:
            self._dictation_cancel()
            self.notify(t("Hold Ctrl+Space while you speak."))
            return
        raw, rate, channels = recorder.stop()
        self._dict_recorder = None
        self._dict_state = "transcribing"
        self._dictation_paint()
        self._dict_attempt += 1
        attempt = self._dict_attempt
        connection = self._dict_connection
        self._dict_connection = None
        worker = threading.Thread(
            target=self._dictation_work,
            args=(attempt, raw, rate, channels, connection),
            daemon=True,
        )
        worker.start()

    def _dictation_work(self, attempt, raw, rate, channels, connection):
        """Prepare and transcribe off the interface thread."""
        started = time.time()
        settings = catalog.load_catalog().get("audio") or {}
        prepared = audio.prepare_audio(raw, rate, channels, settings)
        prep_ms = int(round((time.time() - started) * 1000.0))
        if not prepared.get("has_speech"):
            result = {
                "ok": False,
                "text": "",
                "kind": "empty",
                "error": "no speech",
                "seconds": prepared.get("seconds") or 0.0,
                "removed_seconds": prepared.get("removed_seconds") or 0.0,
                "latency_ms": 0,
                "prep_ms": prep_ms,
                "cost": 0.0,
                "no_speech": True,
            }
            if connection is not None:
                try:
                    connection.close()
                except Exception:
                    pass
            self.call_from_thread(self._dictation_done, attempt, result)
            return
        config = catalog.dictation_config(self._settings)
        provider = catalog.provider_entry(config.get("provider")) or {}
        key = get_secret(provider.get("secret") or "")
        cwd = ""
        if getattr(self, "_state", None):
            cwd = str(self._state.get("cwd") or "")
        terms = stt.build_keyterms(cwd or os.getcwd())
        result = stt.transcribe(
            config,
            key,
            prepared["samples"],
            keyterms=terms,
            connection=connection,
        )
        if connection is not None:
            try:
                connection.close()
            except Exception:
                pass
        result["prep_ms"] = prep_ms + int(result.get("prep_ms") or 0)
        result["removed_seconds"] = prepared.get("removed_seconds") or 0.0
        result["seconds_sent"] = prepared.get("seconds") or 0.0
        self.call_from_thread(self._dictation_done, attempt, result)

    def _dictation_done(self, attempt, result):
        """Insert the transcript or show the failure. Drop a stale attempt."""
        if attempt != self._dict_attempt:
            return
        self._dictation_restore()
        if result.get("no_speech"):
            self.notify(t("No speech heard."))
            return
        if not result.get("ok"):
            self.notify(dictation_view.failure_sentence(result.get("kind")), severity="warning")
            self._log(
                "dictation",
                "failed kind=%s prep_ms=%s" % (result.get("kind"), result.get("prep_ms")),
            )
            return
        from hotfix_coder.neo_v7.kit import NeoComposer

        composer = self.query_one("#neo-composer", NeoComposer)
        before = ""
        try:
            before = composer.get_text_range((0, 0), composer.cursor_location)
        except Exception:
            before = composer.text
        piece = dictation_view.insert_with_spacing(before, result.get("text") or "")
        if piece:
            composer.insert(piece)
        composer.focus()
        cost = result.get("cost")
        self._log(
            "dictation",
            "seconds=%s removed=%s latency_ms=%s prep_ms=%s cost=%s"
            % (
                result.get("seconds_sent") or result.get("seconds"),
                result.get("removed_seconds"),
                result.get("latency_ms"),
                result.get("prep_ms"),
                cost,
            ),
        )

    def _dictation_cancel(self):
        """Stop everything, bump the attempt, and restore the composer box."""
        self._dict_attempt += 1
        self._dict_connect_gen += 1
        if self._dict_timer is not None:
            self._dict_timer.stop()
            self._dict_timer = None
        recorder = self._dict_recorder
        self._dict_recorder = None
        if recorder is not None:
            recorder.cancel()
        connection = self._dict_connection
        self._dict_connection = None
        if connection is not None:
            try:
                connection.close()
            except Exception:
                pass
        self._dictation_restore()

    def _dictation_restore(self):
        """Return the composer box to idle."""
        self._dict_state = "idle"
        self._dict_source = ""
        for box in self.query("#neo-composer-box"):
            box.remove_class("dictating")
        for row in self.query("#neo-dictation-status"):
            row.update("")

    def open_dictation_setup(self):
        """Open the setup flow."""
        self.push_screen(
            DictationSetupScreen(
                self._settings,
                save_settings=self._save_settings,
                motion=self._settings.get("motion", "full"),
            ),
            self._after_dictation_setup,
        )

    def _after_dictation_setup(self, result):
        """Refresh the Mic chip after setup closes."""
        self._sync_mic_chip()
        self._focus_composer()

    def _sync_mic_chip(self):
        """Show the Mic chip only when dictation is on."""
        enabled = bool(self._settings.get("dictation_enabled"))
        for button in self.query("#neo-mic-btn"):
            button.set_class(enabled, "-on")
            button.label = GLYPHS["mic"]

    def _dictation_warm(self):
        """Import the microphone library on a worker when dictation is on."""
        if not self._settings.get("dictation_enabled"):
            return
        worker = threading.Thread(target=capture.warm, daemon=True)
        worker.start()

    def _dictation_mouse_down(self, event):
        """Start hold-to-talk from the Mic chip. Return True when handled."""
        widget = getattr(event, "widget", None)
        widget_id = getattr(widget, "id", "") if widget is not None else ""
        if widget_id != "neo-mic-btn":
            control = getattr(event, "control", None)
            widget_id = getattr(control, "id", "") if control is not None else ""
        if widget_id != "neo-mic-btn":
            return False
        if not self._settings.get("dictation_enabled"):
            return True
        if self._dict_state == "idle":
            self._dictation_begin("mouse")
        return True

    def _dictation_mouse_up(self, event):
        """Finish a mouse hold. Return True when handled."""
        if self._dict_state == "recording" and self._dict_source == "mouse":
            self._dictation_finish()
            return True
        return False


def _open_keyboard_settings():
    """Open the macOS Keyboard settings pane when possible."""
    if sys.platform != "darwin":
        return
    try:
        subprocess.Popen(
            ["open", "x-apple.systempreferences:com.apple.Keyboard-Settings.extension"]
        )
    except Exception:
        try:
            subprocess.Popen(["open", "/System/Library/PreferencePanes/Keyboard.prefPane"])
        except Exception:
            return
