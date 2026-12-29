"""Lantern is a small command-line task list.

The package keeps tasks in a JSON file, prints reports, and answers a few
schedule questions. The command entry point is ``python -m lantern``.
"""

from lantern.models import Task
from lantern.storage import load_tasks, save_tasks

__all__ = ["Task", "load_tasks", "save_tasks"]
__version__ = "0.1.0"
