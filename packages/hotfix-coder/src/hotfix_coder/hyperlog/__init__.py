"""Hyperlog: the opt-in flight recorder for Hotfix Coder.

Ordinary launches record nothing. When a person turns Hyperlog on, the CLI
starts ``recorder.py`` as a sidecar, the interface and the engine host load
``probe.py``, and the finished record is packed into one zip under
``<HOTFIX_HOME>/hyperlog/``. Nothing is uploaded.

The recorder and the probe use only the Python standard library, and the
recorder imports nothing from Hotfix, so a broken harness cannot stop the
record. See ``README.md`` in this folder and ``docs/HYPERLOG.md``.
"""

FORMAT = "hotfix-hyperlog/1"
