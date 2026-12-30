"""Plays: orchestration the harness runs beside the kernel.

The kernel never learns what a race is. It runs jobs and delivers notices.
A play starts branches, isolates them, splits the budget, waits for the
quorum, and selects. Every play is off until a profile turns it on.
"""
