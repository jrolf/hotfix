"""The capabilities skill, its 21 guides, the Keys screen groups, and the Add key flow."""

import asyncio
import os

from hotfix_coder.neo_v7.app import NeoV7App
from hotfix_coder.neo_v7.kit import CredentialEditModal, OptionPickerModal, SettingsModal, service_picker_items
from hotfix_coder.skills.capabilities import HERE, load_services
from hotfix_harness.prompt.skills import discover_extra_skills
from textual.widgets import DataTable
from tests.test_neo_v7 import FakeEngine, _isolate_home

SECTIONS = [
    "## What it unlocks",
    "## Plans and no-cost tier",
    "## Getting a key",
    "## Key names",
    "## Storing it",
    "## Testing it",
    "## How the agent uses it",
    "## Limits and costs",
    "## Troubleshooting",
]


def test_every_service_has_a_guide_in_the_fixed_template():
    """Each guide exists, has every section in order, names its secrets, and carries a checked date."""
    for entry in load_services():
        path = os.path.join(HERE, entry["guide"])
        assert os.path.isfile(path), entry["id"]
        text = open(path, encoding="utf-8").read()
        assert text.startswith("# " + entry["name"])
        positions = [text.index(section) for section in SECTIONS]
        assert positions == sorted(positions), entry["id"]
        assert "Date checked: 20" in text
        for secret in entry["secrets"]:
            assert secret in text
        assert entry["key_url"] in text
        lowered = text.lower()
        assert "unverified" not in lowered and "verified" not in lowered.replace("verify_integration", "")
        for dash in ("\u2014", "\u2013", " -- "):
            assert dash not in text


def test_skill_lists_all_services_and_is_discovered():
    """The single SKILL.md names every service guide and loads through the harness skill_dirs seam."""
    text = open(os.path.join(HERE, "SKILL.md"), encoding="utf-8").read()
    for entry in load_services():
        assert entry["guide"] in text
    from hotfix_coder.skills.capabilities import client_skill_dirs

    found = discover_extra_skills(role="strategist", skill_dirs=client_skill_dirs(), hermetic=True)
    assert "capabilities" in [skill["name"] for skill in found]


def test_keys_tab_groups_models_web_integrations(monkeypatch, tmp_path):
    """The Keys table lists Models rows before Web rows before Integrations rows."""
    _isolate_home(monkeypatch, tmp_path)

    async def _run():
        app = NeoV7App(engine=FakeEngine(), settings={"motion": "off"}, skip_onboarding=True)
        async with app.run_test(size=(120, 40)) as pilot:
            await pilot.pause(0.05)
            app.open_settings_modal()
            await pilot.pause(0.1)
            assert isinstance(app.screen, SettingsModal)
            table = app.screen.query_one("#set-keys-table", DataTable)
            groups = [str(table.get_row_at(i)[0]) for i in range(table.row_count)]
            assert groups[0] == "Models"
            assert "Web" in groups and "Integrations" in groups
            assert groups.index("Web") > max(i for i, g in enumerate(groups) if g == "Models")
            assert groups.index("Integrations") > max(i for i, g in enumerate(groups) if g == "Web")

    asyncio.run(_run())


def test_add_key_picker_lists_registry_and_prefills_name(monkeypatch, tmp_path):
    """Add key offers every service plus a custom name; a pick pre-fills the secret name and shows the key page."""
    _isolate_home(monkeypatch, tmp_path)
    items = service_picker_items()
    assert len(items) == 22
    assert items[-1]["id"] == "custom"

    async def _run():
        app = NeoV7App(engine=FakeEngine(), settings={"motion": "off"}, skip_onboarding=True)
        async with app.run_test(size=(120, 40)) as pilot:
            await pilot.pause(0.05)
            app.open_add_key()
            await pilot.pause(0.1)
            assert isinstance(app.screen, OptionPickerModal)
            app.pop_screen()
            entry = next(e for e in load_services() if e["id"] == "huggingface")
            app.push_screen(CredentialEditModal(motion="off", service=entry))
            await pilot.pause(0.1)
            assert app.screen.query_one("#cred-name").value == "HF_TOKEN"
            assert app.screen.query_one("#cred-test") is not None
            assert "huggingface.co/settings/tokens" in str(app.screen.query_one("#cred-link").render())

    asyncio.run(_run())
