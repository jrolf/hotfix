"""Routines: saved agent processes, the triggers that start them, and the record of every run.

Standard library plus ThoughtFlow's cron parser. The part that hosts a harness and
talks to a model lives in ``hotfix_coder.routines``, because this package may not
import the interface. Import the modules directly (``from hotfix_harness.routines
import store``). Nothing is imported here, so the per-minute tick stays cheap.
"""
