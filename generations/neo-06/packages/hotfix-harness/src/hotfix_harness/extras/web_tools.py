"""``web_search`` and ``web_fetch`` for an interactive session.

The tools themselves are ported in ``hotfix_harness.tools.web``. This module
builds their runtime context. Interactive search with no key returns fetch
guidance instead of a masked key prompt.
"""

from hotfix_harness.extras.interact import adapt_asking
from hotfix_harness.extras.toolkit import adapt
from hotfix_harness.tools.web import make_web_fetch_tool, make_web_search_tool


def register(session, home_dir):
    """Attach the two web tools to ``session``; clones may use both."""
    base = {"config": session.config, "home_dir": home_dir, "env": None, "cancel": None}

    def _build_search(suspend_fn):
        # A one-shot run has nobody to type a key, so the tool returns its plain guidance.
        ask = None if session.config.get("one_shot") else suspend_fn
        return make_web_search_tool(dict(base, suspend_fn=ask))

    entries = [
        adapt_asking(session, _build_search, parallel=True),
        adapt(make_web_fetch_tool(base), parallel=True),
    ]
    session.extra_providers.append(lambda agent, mode: entries)
