"""Recurring job scheduler built on ``thoughtflow.CHRON`` and ``StrategistSession``."""

import json
import os

from thoughtflow import CHRON

from hotfix_harness.config import project_hotfix_dir, project_legacy_tfc_dir, hotfix_home
from hotfix_harness.roles.strategist import StrategistSession
from hotfix_harness.schedule.inbox import InboxStore
from hotfix_harness.sovereignty.trust import is_repo_trusted


class ChronService:
    """Loads global and trusted-repo scheduled coding jobs into ``thoughtflow.CHRON``."""

    def __init__(self, cwd, llm_builder, config=None, home_dir=None, inbox=None):
        self.cwd = os.path.abspath(cwd)
        self.llm_builder = llm_builder
        self.config = dict(config or {})
        self.home_dir = home_dir or hotfix_home()
        self.inbox = inbox or InboxStore(root_dir=os.path.join(self.home_dir, "inbox"))
        state_file = os.path.join(self.home_dir, "chron_state.json")
        os.makedirs(self.home_dir, exist_ok=True)
        self.chron = CHRON(name="tfc_v2_chron", state_file=state_file)
        self.last_outcomes = {}
        self.reload_jobs()

    def _job_files(self):
        files = [os.path.join(self.home_dir, "chron.json")]
        if is_repo_trusted(self.cwd, home_dir=self.home_dir):
            files.append(os.path.join(project_hotfix_dir(self.cwd), "chron.json"))
            files.append(os.path.join(project_legacy_tfc_dir(self.cwd), "chron.json"))
        return files

    def reload_jobs(self):
        """Load JSON job definitions from ``<HOTFIX_HOME>/chron.json`` (and trusted ``.tfc/chron.json``)."""
        for path in self._job_files():
            if not os.path.isfile(path):
                continue
            try:
                with open(path, "r", encoding="utf-8") as handle:
                    defs = json.load(handle)
            except (OSError, ValueError):
                continue
            if not isinstance(defs, list):
                continue
            for entry in defs:
                if not isinstance(entry, dict) or not entry.get("name") or not entry.get("prompt"):
                    continue
                self.register_job(
                    name=entry["name"],
                    prompt=entry["prompt"],
                    schedule=entry.get("schedule"),
                    every=entry.get("every"),
                    job_cwd=entry.get("cwd") or self.cwd,
                )

    def register_job(self, name, prompt, schedule=None, every=None, job_cwd=None):
        """Register an unattended ``StrategistSession`` job on ``self.chron``."""
        target_cwd = os.path.abspath(job_cwd or self.cwd)

        def _action(mem):
            chron_cfg = dict(self.config or {})
            chron_cfg.setdefault("enable_fast_path", False)
            sess = StrategistSession(
                cwd=target_cwd,
                llm_builder=self.llm_builder,
                config=chron_cfg,
                session_id="chron_%s" % name,
                home_dir=self.home_dir,
                trusted=is_repo_trusted(target_cwd, home_dir=self.home_dir),
            )
            out = sess.run_turn(prompt)
            if out.get("suspended"):
                item = self.inbox.enqueue_suspended(
                    sess.memory,
                    cwd=target_cwd,
                    session_id=sess.session_id,
                    source="chron:%s" % name,
                )
                out["inbox_item_id"] = item["item_id"]
            self.last_outcomes[name] = out
            mem.set_var("chron_outcome", out)
            return mem

        kwargs = {"action": _action}
        if schedule:
            kwargs["schedule"] = str(schedule)
        else:
            kwargs["every"] = int(every or 3600)

        if name in self.chron.list():
            self.chron.remove(name)
        self.chron.add(name, **kwargs)

    def add_durable_job(self, name, prompt, schedule=None, every=None, repo_local=False):
        """Persist a job definition in ``chron.json`` and register it immediately."""
        if repo_local:
            path = os.path.join(project_hotfix_dir(self.cwd), "chron.json")
        else:
            path = os.path.join(self.home_dir, "chron.json")
        os.makedirs(os.path.dirname(path), exist_ok=True)
        existing = []
        if os.path.isfile(path):
            try:
                with open(path, "r", encoding="utf-8") as handle:
                    existing = json.load(handle)
            except (OSError, ValueError):
                existing = []
        existing = [j for j in existing if isinstance(j, dict) and j.get("name") != name]
        rec = {"name": name, "prompt": prompt, "cwd": self.cwd}
        if schedule:
            rec["schedule"] = schedule
        else:
            rec["every"] = int(every or 3600)
        existing.append(rec)
        with open(path, "w", encoding="utf-8") as handle:
            json.dump(existing, handle, indent=2, sort_keys=True)
        self.register_job(name=name, prompt=prompt, schedule=schedule, every=every, job_cwd=self.cwd)
        return rec

    def fire_now(self, name):
        """Manually execute a registered CHRON job immediately and return its outcome."""
        res = self.chron.fire(name)
        return {"chron_result": res, "outcome": self.last_outcomes.get(name)}

    def tick(self, now=None):
        """Run all due jobs via ``CHRON.tick``."""
        return self.chron.tick(now=now)

    def list_jobs(self):
        """Return plain-dict metadata for all registered jobs."""
        return [self.chron.get(jname) for jname in self.chron.list()]
