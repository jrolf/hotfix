"""Cost is known only when a price table or a provider-reported cost existed."""

import unittest

from hotfix_harness.llm_factory import (
    cost_knowledge_snapshot,
    note_cost_knowledge,
    price_usage,
    usage_cost_known,
)


class PriceUsageKnownTests(unittest.TestCase):
    """Numeric pricing stays the same; known follows the table or the provider."""

    def test_missing_table_and_no_provider_cost_is_unknown_zero(self):
        usage = {"prompt_tokens": 100, "completion_tokens": 20}
        spec = {"cost": {}}
        self.assertEqual(price_usage(usage, spec), 0.0)
        self.assertFalse(usage_cost_known(usage, spec))

    def test_stated_zero_price_is_known(self):
        usage = {"prompt_tokens": 100, "completion_tokens": 20}
        spec = {"cost": {"input": 0.0, "output": 0.0, "cacheRead": 0.0}}
        self.assertEqual(price_usage(usage, spec), 0.0)
        self.assertTrue(usage_cost_known(usage, spec))

    def test_priced_model_is_known_and_nonzero(self):
        usage = {"prompt_tokens": 1_000_000, "completion_tokens": 0}
        spec = {"cost": {"input": 1.0, "output": 2.0}}
        self.assertEqual(price_usage(usage, spec), 1.0)
        self.assertTrue(usage_cost_known(usage, spec))

    def test_provider_reported_cost_is_known_without_a_table(self):
        usage = {"prompt_tokens": 10, "completion_tokens": 2, "cost": 0.0123}
        spec = {"cost": {}}
        self.assertEqual(price_usage(usage, spec), 0.0123)
        self.assertTrue(usage_cost_known(usage, spec))

    def test_note_cost_knowledge_counts_unknown_calls(self):
        config = {}
        note_cost_knowledge(config, True)
        note_cost_knowledge(config, False)
        snap = cost_knowledge_snapshot(config)
        self.assertEqual(snap["calls"], 2)
        self.assertEqual(snap["unknown"], 1)


if __name__ == "__main__":
    unittest.main()
