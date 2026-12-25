"""Print the open evening tasks."""

from config import RESET_HOUR


TASKS = ["lock the shed", "charge the lamp"]


def open_tasks():
    """Return the tasks that are still open."""
    return list(TASKS)


if __name__ == "__main__":
    print("reset hour", RESET_HOUR)
    for task in open_tasks():
        print(task)
