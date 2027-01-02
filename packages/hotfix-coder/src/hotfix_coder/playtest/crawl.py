"""Scripted crawl of the Neo V7 top bar and the buttons under the typing box.

No model and no Docker. At each of the three sizes the crawl clicks every
top-bar control and every button under the typing box, confirms something
opened, and closes it with Escape. It uses the driver's action and settle
helpers. It does not call the Textual pilot directly.
"""

import asyncio
import os
import time

from hotfix_coder.playtest.driver import apply_action, resolve_action, seal_app, settle
from hotfix_coder.playtest.screen import SIZES, current_surface, stable_text, viewport_text
from hotfix_coder.playtest.session import build_engine
from hotfix_coder.playtest.world import default_cache_dir, default_vault_dir, destroy_world, prepare_world


HEADER_IDS = (
    "neo-rail-btn",
    "neo-harness-btn",
    "neo-shortcuts-btn",
    "neo-new-btn",
    "neo-history-btn",
    "neo-review-btn",
    "neo-routines-btn",
    "neo-server-btn",
    "neo-save-btn",
    "neo-logs-btn",
    "neo-settings-btn",
)


def run_crawl(cache_dir="", vault_dir=""):
    """Crawl the three sizes and write ``crawl-findings.md`` to the vault."""
    cache = cache_dir or default_cache_dir()
    vault = vault_dir or default_vault_dir()
    findings = []
    for size_name, size in SIZES.items():
        findings.extend(asyncio.run(_crawl_one(size_name, size, cache)))
    out_dir = os.path.join(vault, "debriefs", "crawl")
    os.makedirs(out_dir, exist_ok=True)
    path = os.path.join(out_dir, "crawl-findings.md")
    lines = ["# Crawl findings", ""]
    if not findings:
        lines.append("The crawl found no clipped control and no dialog that Escape did not close.")
    for item in findings:
        lines.append("- %s" % item)
    with open(path, "w", encoding="utf-8") as handle:
        handle.write("\n".join(lines).rstrip() + "\n")
    return path


async def _crawl_one(size_name, size, cache):
    """Open one size, click the controls, and return finding sentences."""
    from hotfix_coder.neo_v7.app import NeoV7App
    from hotfix_harness.config import save_user_settings

    findings = []
    scenario = {
        "id": "crawl-%s" % size_name,
        "world": {"kind": "host", "fixture": "calc", "size": size_name},
        "agent": {"mode": "scripted", "replies": [{"match": "hello", "steps": [{"text": "Hello."}]}]},
        "person": {"policy": "script", "steps": [{"action": "stop"}]},
    }
    record = os.path.join(cache, "crawl", size_name)
    os.makedirs(record, exist_ok=True)
    world = prepare_world(scenario, record)
    engine = build_engine(scenario, world)
    app = NeoV7App(
        engine=engine,
        settings={"motion": "off"},
        skip_onboarding=True,
        save_settings=save_user_settings,
    )
    seal_app(app, world["home"])
    try:
        async with app.run_test(size=size) as pilot:
            await pilot.pause()
            # New Chat asks first only when the chat has a message, so an empty
            # chat would leave that dialog untested and look like a dead button.
            await apply_action(pilot, app, {"action": "say", "text": "hello"})
            await settle(pilot, app, engine, 8)
            targets = _header_targets(app) + _dock_targets(app)
            for target in targets:
                await _restore_resting(pilot, app, engine)
                live = _refresh_target(app, target)
                before = viewport_text(app)
                action = {"action": "click", "match": live["match"], "cell": live["cell"]}
                resolved = resolve_action(action, {"viewport": before}, app)
                if resolved is None:
                    findings.append("%s: %s was not on screen to click." % (size_name, live["name"]))
                    continue
                await apply_action(pilot, app, resolved)
                await settle(pilot, app, engine, 8)
                after = viewport_text(app)
                surface, _modal = current_surface(app)
                # Send with an empty draft is a no-op. Every other crawled
                # control is supposed to open a dialog, a panel, or a picker.
                if live["name"] != "neo-primary-btn" and after == before and surface == "composer":
                    findings.append("%s: clicking %s opened nothing." % (size_name, live["name"]))
                await _restore_resting(pilot, app, engine)
                surface, _modal = current_surface(app)
                if surface != "composer":
                    findings.append("%s: Escape did not close what %s opened." % (size_name, live["name"]))
            findings.extend(_clipped_findings(app, size_name))
    finally:
        closer = getattr(engine, "close", None)
        if callable(closer):
            closer()
        destroy_world(world)
    return findings


def _refresh_target(app, target):
    """Return ``target`` with the control's current painted cell.

    A rail click shifts the dock. The cell recorded at the start of the
    crawl would then miss the mode, model, and Think chips.
    """
    live = dict(target)
    ident = str(target.get("name") or "")
    if not ident:
        return live
    found = app.query("#" + ident)
    if not found:
        return live
    region = found.first().region
    if region.width <= 0 or region.height <= 0:
        return live
    live["cell"] = "%s,%s" % (region.x, region.y)
    label = str(getattr(found.first(), "label", "") or "")
    if label.strip():
        live["match"] = label
    return live


def _rail_is_open(app):
    """Return True when the side panel is showing."""
    screen = getattr(app, "screen", None)
    if screen is not None and hasattr(screen, "has_class") and screen.has_class("rail-hidden"):
        return False
    found = app.query("#neo-rail")
    if not found:
        return False
    region = found.first().region
    return region.width > 0 and found.first().display


async def _restore_resting(pilot, app, engine):
    """Close a dialog with Escape, then hide the rail if it stayed open.

    Escape dismisses a modal. It does not hide the side panel, so a rail
    click would otherwise leave the dock shifted for every later click.
    """
    await apply_action(pilot, app, {"action": "press", "key": "escape"})
    await settle(pilot, app, engine, 8)
    if _rail_is_open(app):
        found = app.query("#neo-rail-btn")
        if found:
            region = found.first().region
            await apply_action(pilot, app, {
                "action": "click",
                "cell": "%s,%s" % (region.x, region.y),
            })
            await settle(pilot, app, engine, 8)
    await _wait_until_composer(pilot, app, engine)


def _header_targets(app):
    """Return click targets for the top-bar controls that are painted."""
    rows = []
    for ident in HEADER_IDS:
        found = app.query("#" + ident)
        if not found:
            continue
        widget = found.first()
        region = widget.region
        if region.width <= 0 or region.height <= 0:
            continue
        label = str(getattr(widget, "label", "") or ident)
        rows.append({
            "name": ident,
            "match": label if label.strip() else ident,
            "cell": "%s,%s" % (region.x, region.y),
        })
    return rows


def _dock_targets(app):
    """Return click targets for buttons under the typing box."""
    rows = []
    dock = app.query("#neo-dock")
    if not dock:
        return rows
    for widget in dock.first().query("Button"):
        region = widget.region
        if region.width <= 0 or region.height <= 0 or not widget.display:
            continue
        label = str(getattr(widget, "label", "") or widget.id or "button")
        rows.append({
            "name": str(widget.id or label),
            "match": label,
            "cell": "%s,%s" % (region.x, region.y),
        })
    return rows


async def _wait_until_composer(pilot, app, engine):
    """Wait until the previous dialog is gone and the screen has stopped changing."""
    last = None
    stable = 0
    deadline = time.monotonic() + 8
    while time.monotonic() < deadline:
        surface, _modal = current_surface(app)
        view = stable_text(viewport_text(app))
        if surface == "composer" and view == last:
            stable += 1
            if stable >= 3:
                return
        else:
            stable = 0
            last = view
        await settle(pilot, app, engine, 1)
    return


def _clipped_findings(app, size_name):
    """Report a control only when it is inside the visible area and still partly hidden.

    A control that is merely scrolled out of view in a scrolling list is
    not a finding.
    """
    findings = []
    width, height = app.size
    for widget in app.query("Button"):
        region = widget.region
        if region.width <= 0 or region.height <= 0 or not widget.display:
            continue
        # Fully outside the visible screen is a scrolled-away control, not a clip.
        if region.y + region.height <= 0 or region.y >= height:
            continue
        if region.x + region.width <= 0 or region.x >= width:
            continue
        partly = (
            region.x < 0
            or region.y < 0
            or region.x + region.width > width
            or region.y + region.height > height
        )
        if partly:
            label = str(getattr(widget, "label", "") or widget.id or "button")
            findings.append("%s: %s is partly hidden inside the visible screen." % (size_name, label))
    return findings
