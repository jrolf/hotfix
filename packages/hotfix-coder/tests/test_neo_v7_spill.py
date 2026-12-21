"""Smoke: a spilled observation hangs on the command row, not a path card."""

import asyncio

from hotfix_coder.neo_v7.app import NeoV7App
from hotfix_coder.neo_v7.transcript import ArtifactCard, LaneSpillStep, SpillPreview
from tests.test_neo_v7 import FakeEngine


def test_observation_spill_attaches_to_lane_step_and_opens_preview(tmp_path):
    """A lane step gains the line count, the path card stays gone, and a click shows the preview.

    This is the no-model smoke for attaching spilled command output. The saved
    file has more than 40 lines so the preview is a prefix and Copy Text still
    has the full body to read.
    """
    spill_path = tmp_path / "obs_smoke.txt"
    lines = ["line %d of the spilled pytest output" % index for index in range(1, 51)]
    spill_path.write_text("\n".join(lines) + "\n", encoding="utf-8")

    async def _run():
        app = NeoV7App(engine=FakeEngine(), skip_onboarding=True)
        async with app.run_test(size=(144, 42)) as pilot:
            await pilot.pause(0.05)
            app._on_ui_event({"type": "user_message", "text": "Run the suite.", "stamp": "12:00:00.00"})
            app._on_ui_event(
                {
                    "type": "lane_open",
                    "id": "builder-1",
                    "role": "builder",
                    "label": "Run pytest",
                    "parent": None,
                }
            )
            app._on_ui_event(
                {
                    "type": "lane_step",
                    "id": "builder-1",
                    "text": "bash_scoped pytest tests/test_retry.py",
                    "toolCallId": "call-pytest",
                    "toolName": "bash_scoped",
                }
            )
            app._on_ui_event(
                {
                    "type": "hotfix_artifact",
                    "kind": "observation",
                    "artifact_id": "obs_smoke",
                    "path": str(spill_path),
                    "line_count": 50,
                    "summary": "bash_scoped output (50 lines)",
                    "source": "bash_scoped",
                    "agent_id": "builder-1",
                    "toolCallId": "call-pytest",
                    "toolName": "bash_scoped",
                }
            )
            app._flush_stream_queues()
            await pilot.pause(0.1)

            steps = list(app.query(LaneSpillStep))
            assert len(steps) == 1
            painted = str(steps[0].query_one(".neo-lane-spill-head").render())
            assert "50 lines" in painted
            assert list(app.query(ArtifactCard)) == []
            assert list(app.query(SpillPreview)) == []

            await pilot.click(steps[0])
            await pilot.pause(0.1)
            previews = list(app.query(SpillPreview))
            assert len(previews) == 1
            preview_text = str(previews[0].query_one(".neo-spill-preview-body").render())
            assert "line 1 of the spilled pytest output" in preview_text
            assert "line 40 of the spilled pytest output" in preview_text
            assert "line 41 of the spilled pytest output" not in preview_text

    asyncio.run(_run())
