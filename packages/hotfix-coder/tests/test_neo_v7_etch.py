"""The laser-etch never re-tints settled text, for every Markdown block kind (WP-02).

Lists, quotes, tables, and fences are replaced (removed then mounted) by Textual's
``append``.  An etch tick landing in that gap used to see a shorter document and etch the
whole block again.  Here the clock is driven far faster than the app does, to force ticks
into every gap, and a settled cell must never move backwards on the gradient.
"""

import asyncio

import pytest

from hotfix_coder.neo_v7.app import NeoV7App
from hotfix_coder.neo_v7.markdown import NeoMarkdown

BODIES = {
    "bullets": "".join("- bullet item number %d in the list\n" % n for n in range(1, 9)),
    "numbered": "".join("%d. numbered item with some words %d\n" % (n, n) for n in range(1, 9)),
    "nested": "- parent one\n  - child a\n  - child b\n- parent two\n  - child c\n",
    "quote": "> A quoted line that runs on a little.\n> And a second quoted line.\n",
    "table": "| col a | col b |\n|---|---|\n| 1 | 2 |\n| 3 | 4 |\n",
    "fence": "```python\nfor n in range(3):\n    print(n)\n```\n",
    "paragraph": "A plain paragraph that streams in word by word for a while.\n",
}


async def stream(body):
    """Feed ``body`` in small chunks while ticking the etch clock every 10 ms; return records."""
    app = NeoV7App(settings={"motion": "full"}, skip_onboarding=True)
    records = []
    async with app.run_test(size=(120, 50)) as pilot:
        await pilot.pause(0.05)
        app._on_ui_event({"type": "user_message", "text": "Hi", "stamp": "12:00:00.00"})
        app._on_ui_event({"type": "prose_delta", "delta": "Opening.\n\n"})
        await pilot.pause(0.5)
        md = app.query_one(NeoMarkdown)
        colors = app.etch_colors()

        for start in range(0, len(body), 24):
            md.feed(body[start:start + 24])
            for _ in range(3):
                await pilot.pause(0.01)
                md.etch_tick(colors)
                total = md.etch_total()
                records.append((total, [md.etch_position(i) for i in range(total)]))
        await pilot.pause(2.5)
    return records


@pytest.mark.parametrize("kind", sorted(BODIES))
def test_settled_cells_never_re_tint(kind):
    records = asyncio.run(stream(BODIES[kind]))
    assert records
    for (prev_total, prev), (total, current) in zip(records, records[1:]):
        for index in range(min(prev_total, total)):
            before = 1.0 if prev[index] is None else prev[index]
            after = 1.0 if current[index] is None else current[index]
            # Cells may drop out of the document (syntax collapse) but never re-etch.
            assert after >= before - 1e-9 or before < 0.01, (kind, index, before, after)
