"""Unit-speed checks for the interface rules of this docket.

Nothing here paints a screen. See docs/TESTING.md.
"""

import colorsys
import inspect
import os
import tempfile
import unittest
from types import SimpleNamespace
from unittest import mock


def _rgb(hex_color):
    """Return ``(r, g, b)`` integers for ``#rrggbb``."""
    value = hex_color.lstrip("#")
    return tuple(int(value[index:index + 2], 16) for index in (0, 2, 4))


def _luminance(hex_color):
    """Return WCAG relative luminance, 0.0 (black) to 1.0 (white)."""
    parts = []
    for channel in _rgb(hex_color):
        scaled = channel / 255.0
        parts.append(scaled / 12.92 if scaled <= 0.03928 else ((scaled + 0.055) / 1.055) ** 2.4)
    return 0.2126 * parts[0] + 0.7152 * parts[1] + 0.0722 * parts[2]


def _contrast(first, second):
    """Return the WCAG contrast ratio between two colors (1.0 to 21.0)."""
    high = max(_luminance(first), _luminance(second))
    low = min(_luminance(first), _luminance(second))
    return (high + 0.05) / (low + 0.05)


def _hsv(hex_color):
    """Return ``(hue 0..1, saturation 0..1, value 0..1)``."""
    red, green, blue = _rgb(hex_color)
    return colorsys.rgb_to_hsv(red / 255.0, green / 255.0, blue / 255.0)


def _distance(first, second):
    """Return the straight-line RGB distance between two colors (0 to about 441)."""
    return sum((a - b) ** 2 for a, b in zip(_rgb(first), _rgb(second))) ** 0.5


class _FakeNode:
    """Counts how often its text background was refreshed."""

    def __init__(self):
        self.notified = 0
        self.refreshed = 0

    def notify_style_update(self):
        self.notified += 1

    def refresh(self):
        self.refreshed += 1


class _FakeTimer:
    """Records whether the fade stopped its own timer."""

    def __init__(self):
        self.stopped = False

    def stop(self):
        self.stopped = True


class _FakeWidget(_FakeNode):
    """Stands in for a pop-up box: styles, two children, and a captured timer callback."""

    def __init__(self):
        super().__init__()
        self.styles = SimpleNamespace(opacity=1.0)
        self.inner = [_FakeNode(), _FakeNode()]
        self.timer = _FakeTimer()
        self.interval = None
        self.tick = None

    def walk_children(self, with_self=False):
        return ([self] if with_self else []) + self.inner

    def set_interval(self, interval, callback):
        self.interval = interval
        self.tick = callback
        return self.timer


class NeoV7UiRulesTests(unittest.TestCase):
    """Cheap contracts for the Neo V7 polish docket: chips, colors, fades, clicks."""

    def test_think_chip_names_only_the_level(self):
        """The Think chip shows the level and nothing else."""
        from hotfix_coder.neo_v7.tokens import think_chip_label

        self.assertEqual(
            think_chip_label({"thinking": "medium", "thinking_levels": ["low", "medium", "high"]}),
            "Think: medium",
        )
        self.assertEqual(
            think_chip_label({"thinking": "none", "thinking_levels": ["none", "low"]}),
            "Think: none",
        )

    def test_coder_mode_color_is_calm_and_modes_are_distinct(self):
        """Coder stays a quiet steel blue, and every mode color is readable and distinct."""
        from hotfix_coder.neo_v7.tokens import MODE_COLORS, PALETTES

        hue, saturation, _value = _hsv(MODE_COLORS["coder"])
        self.assertLessEqual(saturation, 0.45, "coder saturation")
        self.assertGreaterEqual(hue * 360.0, 170.0, "coder hue")
        self.assertLessEqual(hue * 360.0, 250.0, "coder hue")
        for pal_name, pal in PALETTES.items():
            for mode_id, color in MODE_COLORS.items():
                ratio = _contrast(color, pal["void"])
                self.assertGreaterEqual(
                    ratio,
                    4.5,
                    "%s %s vs void contrast %.2f" % (pal_name, mode_id, ratio),
                )
        ids = list(MODE_COLORS)
        for index, first in enumerate(ids):
            for second in ids[index + 1:]:
                gap = _distance(MODE_COLORS[first], MODE_COLORS[second])
                self.assertGreaterEqual(gap, 40.0, "%s vs %s distance %.1f" % (first, second, gap))

    def test_every_mode_has_a_chip_rule_and_variable(self):
        """Each mode has a stylesheet rule and a CSS variable, and line-pad 0 is absent."""
        from hotfix_coder.neo_v7 import tokens
        from hotfix_coder.neo_v7.tokens import MODE_COLORS, palette_css_variables

        sheet_path = os.path.join(os.path.dirname(tokens.__file__), "neo.tcss")
        with open(sheet_path, encoding="utf-8") as handle:
            sheet = handle.read()
        self.assertNotIn("line-pad: 0", sheet)
        variables = palette_css_variables("crimson")
        for mode_id, color in MODE_COLORS.items():
            self.assertIn("#neo-mode-btn.-mode-%s" % mode_id, sheet)
            self.assertEqual(variables["neo-mode-" + mode_id], color)

    def test_every_theme_code_colors_follow_the_rules(self):
        """Each theme's nine code roles meet contrast, saturation, and distance rules."""
        from hotfix_coder.neo_v7.tokens import CODE_ROLES, PALETTES

        vivid = [role for role in CODE_ROLES if role != "comment"]
        backgrounds = ("stage", "surface", "raised", "diff_add_bg", "diff_del_bg")
        for pal_name, pal in PALETTES.items():
            self.assertEqual(set(pal["code"]), set(CODE_ROLES), pal_name)
            for role in vivid:
                color = pal["code"][role]
                _hue, saturation, value = _hsv(color)
                self.assertGreaterEqual(saturation, 0.30, "%s %s saturation" % (pal_name, role))
                self.assertGreaterEqual(value, 0.80, "%s %s value" % (pal_name, role))
                for bg_name in backgrounds:
                    ratio = _contrast(color, pal[bg_name])
                    self.assertGreaterEqual(
                        ratio,
                        4.5,
                        "%s %s vs %s contrast %.2f" % (pal_name, role, bg_name, ratio),
                    )
                for other_name in ("error", "diff_del_fg"):
                    gap = _distance(color, pal[other_name])
                    self.assertGreaterEqual(
                        gap,
                        40.0,
                        "%s %s vs %s distance %.1f" % (pal_name, role, other_name, gap),
                    )
            comment = pal["code"]["comment"]
            _hue, comment_sat, _value = _hsv(comment)
            self.assertLessEqual(comment_sat, 0.35, "%s comment saturation" % pal_name)
            for bg_name in backgrounds:
                ratio = _contrast(comment, pal[bg_name])
                self.assertGreaterEqual(
                    ratio,
                    3.0,
                    "%s comment vs %s contrast %.2f" % (pal_name, bg_name, ratio),
                )
            for index, first in enumerate(vivid):
                for second in vivid[index + 1:]:
                    gap = _distance(pal["code"][first], pal["code"][second])
                    self.assertGreaterEqual(
                        gap,
                        40.0,
                        "%s %s vs %s distance %.1f" % (pal_name, first, second, gap),
                    )

    def test_palette_variables_carry_code_colors(self):
        """Every theme exposes its nine code colors as stylesheet variables."""
        from hotfix_coder.neo_v7.tokens import CODE_ROLES, PALETTES, palette_css_variables

        for name, pal in PALETTES.items():
            variables = palette_css_variables(name)
            for role in CODE_ROLES:
                self.assertEqual(variables["neo-code-" + role], pal["code"][role], "%s %s" % (name, role))

    def test_code_content_colors_tokens_and_keeps_the_text(self):
        """Syntax coloring names theme roles and never changes the source text."""
        from hotfix_coder.neo_v7.syntax import code_content

        sample = "def add(a, b):  # sum\n    return a + 12\n"
        content = code_content(sample, "python")
        self.assertEqual(content.plain, sample)
        mapping = {sample[span.start:span.end]: str(span.style) for span in content.spans}
        self.assertIn("neo-code-keyword", mapping.get("def", ""))
        self.assertIn("neo-code-function", mapping.get("add", ""))
        self.assertIn("neo-code-comment", mapping.get("# sum", ""))
        self.assertIn("neo-code-number", mapping.get("12", ""))
        unknown = code_content(sample, "no-such-language")
        self.assertEqual(unknown.plain, sample)

    def test_diff_content_keeps_text_and_bands(self):
        """Diff coloring keeps the joined text and paints add/remove bands."""
        from hotfix_coder.neo_v7.syntax import diff_content, diff_line_content

        lines = ["+ x = compute(1)", "- x = 2", "  y = 'three'", "...", ("stray", "tuple"), "@@ -1 +1 @@"]
        painted = diff_content(lines, "pkg/mod.py")
        self.assertEqual(painted.plain, "\n".join(str(line) for line in lines))
        add_styles = [str(span.style) for span in diff_line_content("+ x = 1", "python").spans]
        self.assertTrue(any("neo-diff-add-bg" in style for style in add_styles), add_styles)
        context_styles = [str(span.style) for span in diff_line_content("  y = 2", "python").spans]
        joined = " ".join(context_styles)
        self.assertNotIn("diff-add", joined)
        self.assertNotIn("diff-del", joined)

    def test_language_for_path(self):
        """Known extensions map to Pygments names; unknown paths stay text."""
        from hotfix_coder.neo_v7.syntax import language_for_path

        self.assertEqual(language_for_path("a.py"), "python")
        self.assertEqual(language_for_path("neo.tcss"), "css")
        self.assertEqual(language_for_path("page.html"), "html")
        self.assertEqual(language_for_path("notes.unknownext"), "text")
        self.assertEqual(language_for_path(""), "text")

    def test_code_cards_use_the_shared_colors(self):
        """Code cards no longer name Monokai or Rich Syntax."""
        from hotfix_coder.neo_v7 import transcript

        source = inspect.getsource(transcript)
        self.assertNotIn("monokai", source)
        self.assertNotIn("rich.syntax", source)

    def test_header_tooltips_name_real_top_bar_widgets(self):
        """Every tooltip id is a widget the top bar actually composes."""
        from hotfix_coder.neo_v7.app import NeoV7App
        from hotfix_coder.neo_v7.tokens import HEADER_TOOLTIPS

        source = inspect.getsource(NeoV7App.compose)
        for widget_id in HEADER_TOOLTIPS:
            self.assertIn('id="%s"' % widget_id, source)

    def test_every_top_bar_hover_card_names_and_describes_its_control(self):
        """A card without a name or a description leaves an icon unexplained."""
        from hotfix_coder.neo_v7.app import header_tooltip
        from hotfix_coder.neo_v7.tokens import HEADER_TOOLTIPS

        for widget_id, entry in HEADER_TOOLTIPS.items():
            self.assertTrue(entry["name"], widget_id)
            self.assertTrue(entry["text"], widget_id)
            lines = header_tooltip(entry).plain.split("\n")
            self.assertEqual(len(lines), 2, widget_id)
            self.assertTrue(lines[0].startswith(entry["name"]), widget_id)
            self.assertTrue(lines[0].endswith(entry["keys"]), widget_id)

    def test_header_clock_is_shown_whole_or_not_at_all(self):
        """The name shortens first; a clock that still does not fit is hidden."""
        from hotfix_coder.neo_v7.app import header_fit

        self.assertEqual(header_fit(40, "Fri Dec 25", "14:05:09"), ("Fri Dec 25", "14:05:09"))
        self.assertEqual(header_fit(20, "A very long chat name", "14:05:09"), ("A very lo...", "14:05:09"))
        self.assertEqual(header_fit(14, "Fri Dec 25", "14:05:09"), ("Fri Dec 25", ""))

    def test_an_80_column_header_keeps_a_16_character_chat_name(self):
        """``reset-hour-proof`` stays whole at 80 columns with the NEO-04B badge."""
        from hotfix_coder.neo_v7.app import header_fit, header_fixed_cells
        from hotfix_coder.neo_v7.tokens import GLYPHS

        icons = [
            GLYPHS["bolt"],
            GLYPHS["new_chat"],
            GLYPHS["history"],
            GLYPHS["review"],
            GLYPHS["routines"],
            GLYPHS["save"],
            GLYPHS["logs"],
            GLYPHS["gear"],
        ]
        fixed = header_fixed_cells("NEO-04B", icons)
        shown, clock = header_fit(80 - fixed, "reset-hour-proof", "14:05:09")
        self.assertEqual(shown, "reset-hour-proof")
        self.assertEqual(clock, "")

    def test_fade_in_ends_fully_visible_and_refreshes_text_every_step(self):
        """The fade helper lands on opacity 1.0 and refreshes text backgrounds each step."""
        from hotfix_coder.neo_v7.kit import fade_in

        widget = _FakeWidget()
        fade_in(widget, duration=0.6, steps=3)
        self.assertEqual(widget.styles.opacity, 0.0)
        self.assertAlmostEqual(widget.interval, 0.2)
        widget.tick()
        self.assertAlmostEqual(widget.styles.opacity, 1.0 / 3.0)
        self.assertFalse(widget.timer.stopped)
        widget.tick()
        widget.tick()
        self.assertEqual(widget.styles.opacity, 1.0)
        self.assertTrue(widget.timer.stopped)
        for node in [widget] + widget.inner:
            self.assertEqual(node.notified, 3)
            self.assertEqual(node.refreshed, 3)

    def test_side_panel_stays_in_the_layout(self):
        """The side panel is never a slide-over and never drawn on an overlay layer."""
        path = os.path.join(
            os.path.dirname(__file__),
            "..",
            "src",
            "hotfix_coder",
            "neo_v7",
            "neo.tcss",
        )
        with open(path, "r", encoding="utf-8") as handle:
            css = handle.read()
        self.assertNotIn("rail-slideover", css)
        for block in css.split("}"):
            if "{" not in block:
                continue
            selector, body = block.split("{", 1)
            if "#neo-rail" in selector:
                self.assertNotIn("layer: overlay", body)

    def test_click_outside_the_setup_box_cancels_setup(self):
        """A click on the setup screen itself does what Esc does; an inner click does not."""
        from hotfix_coder.neo_v7.onboarding import OnboardingScreen

        home = tempfile.TemporaryDirectory(prefix="hfx-ui-rules-")
        try:
            with mock.patch.dict(os.environ, {"HOTFIX_HOME": home.name}):
                screen = OnboardingScreen({"motion": "off", "palette": "crimson"}, lambda name: None)
                skipped = []
                screen.action_skip_onboarding = lambda: skipped.append(True)
                screen.on_click(SimpleNamespace(widget=screen, prevent_default=lambda: None, stop=lambda: None))
                self.assertEqual(skipped, [True])
                screen.on_click(
                    SimpleNamespace(
                        widget=SimpleNamespace(id="something-inside", parent=None),
                        prevent_default=lambda: None,
                        stop=lambda: None,
                    )
                )
                self.assertEqual(skipped, [True])
        finally:
            home.cleanup()

    def test_wheel_step_is_one_row_everywhere(self):
        """The smallest wheel move stays one row on Neo V7, classic, and the workbench."""
        from hotfix_coder.neo_v7.app import NeoV7App
        from hotfix_coder.neo_v7.kit import WHEEL_LINES

        self.assertEqual(WHEEL_LINES, 1.0)
        neo_src = inspect.getsource(NeoV7App.__init__)
        self.assertIn("self.scroll_sensitivity_y = WHEEL_LINES", neo_src)
        classic_path = os.path.join(
            os.path.dirname(__file__), "..", "src", "hotfix_coder", "interface.py"
        )
        workbench_path = os.path.join(
            os.path.dirname(__file__), "..", "src", "hotfix_coder", "workbench.py"
        )
        with open(classic_path, encoding="utf-8") as handle:
            classic = handle.read()
        with open(workbench_path, encoding="utf-8") as handle:
            workbench = handle.read()
        self.assertIn("self.scroll_sensitivity_y = WHEEL_LINES", classic)
        self.assertIn("self.scroll_sensitivity_y = WHEEL_LINES", workbench)

    def test_wheel_gate_drops_a_twin_notch_and_keeps_a_later_event(self):
        """A same-direction twin inside the notch window is dropped; a later event is kept."""
        from hotfix_coder.neo_v7.kit import WheelGate

        gate = WheelGate(window_s=0.03)
        self.assertTrue(gate.accept("up", 1.00))
        self.assertFalse(gate.accept("up", 1.01))
        self.assertTrue(gate.accept("up", 1.20))
        self.assertTrue(gate.accept("down", 1.21))

    def test_user_card_actions_are_icons_in_undo_edit_copy_order(self):
        """User-card actions are the undo, edit, and copy glyphs, not the old words."""
        from hotfix_coder.neo_v7.tokens import GLYPHS
        from hotfix_coder.neo_v7.transcript import UserMessage, user_message_action_buttons

        source = inspect.getsource(UserMessage.compose)
        self.assertNotIn('t("Undo")', source)
        self.assertNotIn('t("Edit")', source)
        self.assertNotIn('t("Copy Msg")', source)
        self.assertEqual(GLYPHS["undo"], "\u21ba")
        self.assertEqual(GLYPHS["edit"], "\u270e")
        self.assertEqual(GLYPHS["copy"], "\u29c9")
        buttons = user_message_action_buttons(True)
        labels = [str(button.label) for button in buttons]
        self.assertEqual(labels, [GLYPHS["undo"], GLYPHS["edit"], GLYPHS["copy"]])
        self.assertEqual([button.tooltip for button in buttons], ["Undo", "Edit", "Copy Msg"])
        copy_only = user_message_action_buttons(False)
        self.assertEqual([str(button.label) for button in copy_only], [GLYPHS["copy"]])

    def test_work_stretch_helpers_group_summarize_and_collapse(self):
        """Hop-0 thoughts and tools form runs, summarize cleanly, and collapse at two rows."""
        from hotfix_coder.neo_v7.model import (
            is_work_member,
            should_collapse_work,
            work_group_summary,
            work_runs_from_segments,
        )

        thought = {"turn": 1, "kind": "thought", "data": {"hop": 0}}
        lane_thought = {"turn": 1, "kind": "thought", "data": {"hop": 1}}
        tool = {"turn": 1, "kind": "tool", "data": {"ok": True}}
        failed = {"turn": 1, "kind": "tool", "data": {"ok": False, "summary": "exit 1"}}
        prose = {"turn": 1, "kind": "prose", "data": {"text": "Done."}}
        self.assertTrue(is_work_member(thought))
        self.assertTrue(is_work_member(tool))
        self.assertFalse(is_work_member(lane_thought))
        self.assertFalse(is_work_member(prose))
        self.assertFalse(should_collapse_work(1))
        self.assertTrue(should_collapse_work(2))
        summary = work_group_summary(
            [{"kind": "thought"}, {"kind": "tool"}, {"kind": "tool", "error": "exit 1"}]
        )
        self.assertEqual(summary, "2 tool calls, 1 thought, 1 error exit 1")
        runs = work_runs_from_segments(
            [thought, tool, failed, prose, thought, tool],
            1,
        )
        self.assertEqual(len(runs), 2)
        self.assertEqual(len(runs[0]), 3)
        self.assertEqual(len(runs[1]), 2)
