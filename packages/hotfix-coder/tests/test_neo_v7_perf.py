"""Baseline measurements for long Neo V7 conversations (WP-00).

Records idle whole-tree queries per second and the cost of one animation tick at
several conversation lengths and prints them.  Budgets are asserted from the window work
on; until then this only guards that the measurement itself runs.
"""

import asyncio
import os
import time

import pytest
from textual.dom import DOMNode

from hotfix_coder.neo_v7.app import NeoV7App

from neo_v7_fixtures import build_synthetic_session
from test_neo_v7 import FakeEngine


def measure(turns, idle_seconds=1.0):
    """Return a dict of baseline numbers for a ``turns`` long synthetic session."""
    result = {"turns": turns}

    async def run():
        app = NeoV7App(engine=FakeEngine(), settings={"motion": "off"}, skip_onboarding=True)
        async with app.run_test(size=(120, 40)) as pilot:
            await pilot.pause(0.1)
            build_synthetic_session(app, turns)
            # Finished replies split into Markdown blocks after the turn ends.
            # Those splits query the tree. A short session can still be splitting
            # at 0.2 s, which made the idle count read 10 instead of 0. Wait until
            # a short probe sees no queries, then start the real idle window.
            for _ in range(20):
                probe = {"queries": 0}
                original_probe = DOMNode.query

                def counting_probe(self, *args, **kwargs):
                    probe["queries"] += 1
                    return original_probe(self, *args, **kwargs)

                DOMNode.query = counting_probe
                try:
                    await pilot.pause(0.1)
                finally:
                    DOMNode.query = original_probe
                if probe["queries"] == 0:
                    break
            counter = {"queries": 0}
            original = DOMNode.query

            def counting(self, *args, **kwargs):
                counter["queries"] += 1
                return original(self, *args, **kwargs)

            DOMNode.query = counting
            try:
                await pilot.pause(idle_seconds)
            finally:
                DOMNode.query = original
            result["idle_queries_per_second"] = counter["queries"] / idle_seconds
            started = time.perf_counter()
            app._tick_animations()
            result["tick_ms"] = (time.perf_counter() - started) * 1000.0

    asyncio.run(run())
    return result


@pytest.mark.parametrize("turns", [5, 20])
def test_baseline_runs(turns):
    numbers = measure(turns)
    print("BASELINE", numbers)
    assert numbers["turns"] == turns
    assert numbers["idle_queries_per_second"] == 0


@pytest.mark.skipif(not os.environ.get("HFX_SLOW"), reason="long benchmark: set HFX_SLOW=1")
@pytest.mark.parametrize("turns", [50, 300, 1000, 5000])
def test_baseline_long(turns):
    print("BASELINE", measure(turns))
