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
        screen = OnboardingScreen({"motion": "off", "palette": "crimson"}, previews.append, found_routes=[])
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


if __name__ == "__main__":
    unittest.main()
