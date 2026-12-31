"""Interactive thinking on neo-04b is per model and certified.

Eval specs keep the older global path. These tests stay offline and finish
in well under a tenth of a second.
"""

import json
import os
import tempfile
import unittest
from unittest import mock

from hotfix_harness.config import DEFAULT_CONFIG, merge_config
from hotfix_harness.conversation.turns import INTERACTIVE_CONFIG
from hotfix_harness.llm_factory import (
    default_call_params,
    resolve_model_spec,
    thinking_wire_params,
)


def _interactive(**extra):
    """Return an interactive config with optional overrides."""
    patch = dict(INTERACTIVE_CONFIG)
    patch.update(extra)
    return merge_config(DEFAULT_CONFIG, patch)


def _certify(home, provider, model, levels):
    """Write a certification record so interactive resolution can see ``levels``."""
    path = os.path.join(home, "models.json")
    doc = {"providers": {}}
    if os.path.exists(path):
        with open(path, encoding="utf-8") as handle:
            doc = json.load(handle)
    entry = doc.setdefault("providers", {}).setdefault(provider, {})
    models = [row for row in (entry.get("models") or []) if isinstance(row, dict)]
    found = False
    for row in models:
        if row.get("id") == model:
            row["certification"] = {"at": 1, "levels": list(levels), "plain": True, "notes": {}}
            found = True
            break
    if not found:
        models.append({
            "id": model,
            "certification": {"at": 1, "levels": list(levels), "plain": True, "notes": {}},
        })
    entry["models"] = models
    with open(path, "w", encoding="utf-8") as handle:
        json.dump(doc, handle)


class InteractiveThinkingTests(unittest.TestCase):
    def setUp(self):
        self._home = tempfile.TemporaryDirectory()
        self._env = mock.patch.dict(os.environ, {"HOTFIX_HOME": self._home.name})
        self._env.start()

    def tearDown(self):
        self._env.stop()
        self._home.cleanup()

    def test_certified_interactive_model_resolves_to_high(self):
        """A certified model with high starts there, and the wire params match."""
        _certify(self._home.name, "openrouter", "deepseek/deepseek-v4.1-flash-1017", ["low", "medium", "high"])
        config = _interactive(
            default_provider="openrouter",
            default_model="deepseek/deepseek-v4.1-flash-1017",
        )
        spec = resolve_model_spec(config)
        self.assertEqual(spec["thinking_effective"], "high")
        self.assertTrue(spec["interactive_thinking"])
        params = default_call_params(spec)
        wire = thinking_wire_params(spec, "high")
        for key, value in wire.items():
            self.assertEqual(params.get(key), value)

    def test_uncertified_interactive_model_reports_na_and_sends_no_thinking_field(self):
        """An uncertified interactive model is NA and sends no thinking field."""
        config = _interactive(
            default_provider="openrouter",
            default_model="deepseek/deepseek-v4.1-flash-1017",
        )
        spec = resolve_model_spec(config)
        self.assertEqual(spec["thinking_effective"], "NA")
        params = default_call_params(spec)
        self.assertNotIn("reasoning", params)
        self.assertNotIn("reasoning_effort", params)

    def test_remembered_level_wins(self):
        """A remembered level is used when the model certified it."""
        _certify(self._home.name, "openrouter", "deepseek/deepseek-v4.1-flash-1017", ["low", "medium", "high"])
        config = _interactive(
            default_provider="openrouter",
            default_model="deepseek/deepseek-v4.1-flash-1017",
            model_thinking={"openrouter/deepseek/deepseek-v4.1-flash-1017": "low"},
        )
        spec = resolve_model_spec(config)
        self.assertEqual(spec["thinking_effective"], "low")
        self.assertEqual(spec["thinking_reason"], "remembered")

    def test_set_thinking_level_rejects_an_uncertified_level(self):
        """Asking for max on a model that did not certify max raises."""
        from hotfix_harness.conversation import SessionEngine

        _certify(self._home.name, "openrouter", "deepseek/deepseek-v4.1-flash-1017", ["low", "medium", "high"])
        config = _interactive(
            default_provider="openrouter",
            default_model="deepseek/deepseek-v4.1-flash-1017",
        )
        engine = SessionEngine.__new__(SessionEngine)
        engine.session = mock.Mock()
        engine.session.config = config
        engine.session.profile = "interactive"
        engine.session.cwd = "."
        engine.sessions_dir = None
        engine._dispatch = lambda event: None
        with self.assertRaises(ValueError):
            engine.set_thinking_level("max", persist=False)

    def test_eval_profile_params_stay_on_the_old_path(self):
        """An eval spec does not grow interactive thinking fields."""
        spec = resolve_model_spec(
            DEFAULT_CONFIG,
            provider="openrouter",
            model="z-ai/glm-5.3",
        )
        self.assertNotIn("interactive_thinking", spec)
        self.assertEqual(spec.get("thinking"), "off")
        params = default_call_params(spec)
        self.assertNotIn("reasoning", params)
        self.assertNotIn("reasoning_effort", params)
