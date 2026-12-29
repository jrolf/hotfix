"""Contracts from the December 24 playtest, checked without booting the Textual app.

Each case builds only the object under test and replaces painting with plain
stubs, so the whole file runs in well under a second.
"""

import unittest
from types import SimpleNamespace
from unittest import mock


def _option_event(list_id, option_id):
    """Return the two fields an ``OptionList`` message handler reads."""
    return SimpleNamespace(
        option_list=SimpleNamespace(id=list_id),
        option=SimpleNamespace(id=option_id),
    )


class ThemeChoiceTests(unittest.TestCase):
    def _setup_screen(self):
        """Return an onboarding screen plus the list of palettes it previewed."""
        from hotfix_coder.neo_v7.onboarding import OnboardingScreen

        previews = []
        screen = OnboardingScreen(
            {"motion": "off", "palette": "crimson", "yolo_acknowledged": True},
            previews.append,
            found_routes=[],
        )
        screen.dismissed = []
        screen.dismiss = screen.dismissed.append
        return screen, previews

    def test_theme_names_are_one_word(self):
        """The picker and the header flash show a short name."""
        from hotfix_coder.neo_v7.tokens import PALETTES

        labels = [palette["label"] for palette in PALETTES.values()]
        self.assertEqual([label for label in labels if len(label.split()) != 1], [])

    def test_choosing_a_theme_row_keeps_setup_open(self):
        """Enter on a theme previews it and moves to the button; it does not close setup."""
        screen, previews = self._setup_screen()
        button = mock.Mock()
        screen.query_one = lambda *args: button

        screen.on_option_list_option_selected(_option_event("onb-theme-list", "cobalt"))

        self.assertEqual(previews, ["cobalt"])
        self.assertEqual(screen.dismissed, [])
        button.focus.assert_called_once_with()

    def test_escape_returns_the_theme_setup_opened_with(self):
        """A theme that was only tried out is never kept by skipping setup."""
        screen, previews = self._setup_screen()
        screen.query_one = lambda *args: mock.Mock()
        screen.on_option_list_option_selected(_option_event("onb-theme-list", "cobalt"))

        screen.action_skip_onboarding()

        self.assertEqual(previews[-1], "crimson")
        self.assertEqual(screen.dismissed[0]["palette"], "crimson")

    def test_settings_preview_is_undone_unless_confirmed(self):
        """Highlighting previews; closing without Enter goes back to the saved theme."""
        from hotfix_coder.neo_v7.kit import CenteredModal, SettingsModal

        settings = {"motion": "off", "palette": "crimson"}
        updates = []

        def _on_update(key, value):
            updates.append((key, value))
            settings["palette"] = value

        modal = SettingsModal({}, settings, _on_update)
        modal.on_option_list_option_highlighted(_option_event("set-palette-list", "cobalt"))
        with mock.patch.object(CenteredModal, "dismiss"):
            modal.dismiss(None)

        self.assertEqual(updates, [("palette_preview", "cobalt"), ("palette_preview", "crimson")])


class ModelChoiceTests(unittest.TestCase):
    def _screen(self):
        """Return an add-model screen whose painting and saving are recorded, not run."""
        from hotfix_coder.neo_v7.onboarding import OnboardingScreen

        screen = OnboardingScreen({"motion": "off", "palette": "crimson"}, lambda name: None, engine=object())
        screen.saved = []
        screen._save_connection = screen.saved.append
        screen._render_step = lambda: None
        return screen

    def test_a_short_model_list_still_asks(self):
        """Three models are a choice, not something to decide for the person."""
        screen = self._screen()

        screen._connection_ready([{"id": "alpha"}, {"id": "beta"}, {"id": "gamma"}], "")

        self.assertEqual(screen._step, "models")
        self.assertEqual(screen.saved, [])
        _rows, preferred = screen._model_candidates()
        self.assertIn(preferred, ("alpha", "beta", "gamma"))

    def test_a_found_connection_keeps_its_named_model(self):
        """One click on a found route still reaches the first chat."""
        screen = self._screen()
        screen._pending = {"auto_pick": True, "default_model": "beta"}

        screen._connection_ready([{"id": "alpha"}, {"id": "beta"}], "")

        self.assertEqual(screen.saved, ["beta"])


class CrownTests(unittest.TestCase):
    def _stage(self):
        """Return a transcript with a crown, one turn, and its spacers, none of them mounted."""
        from hotfix_coder.neo_v7.kit import TranscriptScroll

        stage = TranscriptScroll()
        crown = mock.Mock(is_crown=True)
        turn = mock.Mock(is_crown=False)
        children = [crown, stage.band_above, turn, stage.band_below]
        patcher = mock.patch.object(TranscriptScroll, "children", new_callable=mock.PropertyMock, return_value=children)
        patcher.start()
        self.addCleanup(patcher.stop)
        return stage, crown, turn

    def test_the_wordmark_is_never_a_turn(self):
        """The window releases turns, so the crown must not be listed as one."""
        stage, _crown, turn = self._stage()

        self.assertEqual(stage.band_turns(), [turn])

    def test_clearing_the_chat_keeps_the_wordmark(self):
        """A new session expands the same card instead of losing it."""
        stage, crown, turn = self._stage()

        stage.clear_entries()

        turn.remove.assert_called_once_with()
        crown.remove.assert_not_called()

    def test_condensed_card_is_restored_in_place(self):
        """Starting a chat shrinks the card; a new one grows it back."""
        from hotfix_coder.neo_v7.onboarding import WelcomeForge

        forge = WelcomeForge(None, None, None, None)
        forge.condense()
        self.assertTrue(forge.has_class("condensed"))

        forge.expand()
        self.assertFalse(forge.has_class("condensed"))


class NextStepTests(unittest.TestCase):
    def test_a_closing_list_becomes_steps(self):
        """The heading may be marked up, and the list may be bulleted or numbered."""
        from hotfix_coder.neo_v7.transcript import split_trailing_next_steps

        for heading in ("Next steps:", "## Optional Next Steps", "**Next steps:**"):
            reply = "All done.\n\n%s\n- Run the tests\n\n2. **Ship** it\n" % heading
            body, steps = split_trailing_next_steps(reply)
            self.assertEqual((body, steps), ("All done.", ["Run the tests", "Ship it"]), heading)

    def test_other_lists_stay_in_the_reply(self):
        """A list in the middle, or a single item, is part of the answer."""
        from hotfix_coder.neo_v7.transcript import split_trailing_next_steps

        for reply in (
            "Next steps:\n- One\n- Two\n\nThat is the plan.",
            "Done.\n\nNext steps:\n- Only one",
            "Files changed:\n- a.py\n- b.py",
        ):
            self.assertEqual(split_trailing_next_steps(reply), (reply, []), reply)

    def test_a_row_sends_its_full_label_once(self):
        """A clipped row still sends the whole step, and a second click is ignored."""
        from hotfix_coder.neo_v7.transcript import NextStepChips

        picked = []
        row = NextStepChips(["Run the whole test suite again"], picked.append)
        click = SimpleNamespace(button=SimpleNamespace(name="next-0"), stop=lambda: None)

        row.on_button_pressed(click)
        row.on_button_pressed(click)

        self.assertEqual(picked, ["Run the whole test suite again"])


class TurnFooterTests(unittest.TestCase):
    def test_the_footer_offers_copy_and_fork_but_no_review_link(self):
        """Review lives in the top bar, so a turn footer does not repeat it."""
        from hotfix_coder.neo_v7.transcript import TurnFooter

        classes = []
        for widget in TurnFooter("Done", 3, 0.0, 0.0, "", allow_fork=True).compose():
            classes.extend(widget.classes)

        self.assertIn("neo-rec-copy", classes)
        self.assertIn("neo-footer-fork", classes)
        self.assertNotIn("neo-rec-review", classes)


class KeyCardTests(unittest.TestCase):
    def test_a_key_prompt_is_one_masked_field(self):
        """No empty option list, and the key is never drawn."""
        from textual.widgets import Input, OptionList

        from hotfix_coder.neo_v7.transcript import QuestionCard

        from textual.widgets import Button

        widgets = list(QuestionCard("Key?", [], None, secret=True, secret_name="BRAVE_API_KEY").compose())

        self.assertFalse(any(isinstance(widget, OptionList) for widget in widgets))
        fields = [widget for widget in widgets if isinstance(widget, Input)]
        self.assertTrue(fields[0].password)
        labels = [str(widget.label) for widget in widgets if isinstance(widget, Button)]
        self.assertIn("Skip", labels)
        self.assertIn("Get a key", labels)

    def test_an_entered_key_is_not_echoed(self):
        """The transcript records that a key was entered and the engine alone gets it."""
        from hotfix_coder.neo_v7.app import NeoV7App

        app = mock.Mock()
        app._record_segment.return_value = None
        app._active_turn_id = 1

        NeoV7App._on_question_answered(app, "BSA-not-a-real-key", "r1", secret=True)

        app._engine.answer.assert_called_once_with("BSA-not-a-real-key", request_id="r1")
        self.assertNotIn("BSA-not-a-real-key", str(app._record_segment.call_args))
        self.assertNotIn("BSA-not-a-real-key", str(app._log.call_args))


if __name__ == "__main__":
    unittest.main()
