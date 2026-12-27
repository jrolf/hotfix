"""Migrate durable state from legacy ``~/.tfc`` to ``~/.hotfix``."""

import os
import shutil
import stat


def migrate_from_tfc(source_home=None, dest_home=None, env=None):
    """Copy legacy TFC home into Hotfix home, preserving ``0600`` on secrets."""
    from hotfix_harness.config import hotfix_home

    src = source_home or os.path.expanduser("~/.tfc")
    dest = dest_home or hotfix_home(env=env)
    if not os.path.isdir(src):
        return {"ok": False, "reason": "source_missing", "source": src}
    os.makedirs(dest, exist_ok=True)
    copied = []
    for name in os.listdir(src):
        s = os.path.join(src, name)
        d = os.path.join(dest, name)
        if os.path.isdir(s):
            if os.path.exists(d):
                shutil.copytree(s, d, dirs_exist_ok=True)
            else:
                shutil.copytree(s, d)
        else:
            shutil.copy2(s, d)
        if name == "secrets.json" and os.path.isfile(d):
            os.chmod(d, stat.S_IMODE(0o600))
        copied.append(name)
    return {"ok": True, "source": src, "dest": dest, "copied": copied}
