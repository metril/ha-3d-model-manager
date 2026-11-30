"""Optimistic hold for control entities."""

from __future__ import annotations

import json
from datetime import timedelta
from pathlib import Path
from typing import TYPE_CHECKING

import pytest
from homeassistant.exceptions import HomeAssistantError
from homeassistant.util import dt as dt_util
from pytest_homeassistant_custom_component.common import async_fire_time_changed

from .conftest import setup_integration, until

if TYPE_CHECKING:
    from homeassistant.core import HomeAssistant

    from .fake_tdmm import FakeTdmm

FIX = Path(__file__).parent / "fixtures"
LIGHT = "light.a1_chamber_light"
CTRL = "/api/ext/v2/printers/1/control/"


async def _ready(hass: HomeAssistant, fake: FakeTdmm) -> None:
    fake.statuses[1] = json.loads((FIX / "status_printing.json").read_text())
    await setup_integration(hass, fake)
    await until(lambda: (st := hass.states.get(LIGHT)) is not None and st.state == "on")


async def _off(hass: HomeAssistant) -> None:
    await hass.services.async_call("light", "turn_off", {"entity_id": LIGHT}, blocking=True)


async def test_hold_ignores_stale_echo_for_full_window(hass: HomeAssistant, fake_tdmm: FakeTdmm) -> None:
    """match -> stale -> match stays on the commanded value; live shows again only after the hold."""
    await _ready(hass, fake_tdmm)
    await _off(hass)
    assert hass.states.get(LIGHT).state == "off"
    for n, on in enumerate((False, True, False, True)):  # matching, stale, matching, stale
        pct = 40 + n  # sentinel: wait until the delta has been applied
        await fake_tdmm.push("printer.delta", {"printer_id": 1, "patch": {"light_on": on, "mc_percent": pct}})
        await until(lambda pct=pct: hass.states.get("sensor.a1_progress").state == str(pct))
        assert hass.states.get(LIGHT).state == "off"
    async_fire_time_changed(hass, dt_util.utcnow() + timedelta(seconds=4))
    await hass.async_block_till_done()
    assert hass.states.get(LIGHT).state == "on"  # live value (last report) after expiry


async def test_target_shown_before_command_returns(hass: HomeAssistant, fake_tdmm: FakeTdmm) -> None:
    await _ready(hass, fake_tdmm)
    ent = hass.data["light"].get_entity(LIGHT)
    seen: list[str] = []

    async def slow_ok() -> None:
        seen.append(hass.states.get(LIGHT).state)

    await ent._async_control(slow_ok(), False)
    assert seen == ["off"]
    assert hass.states.get(LIGHT).state == "off"


async def test_error_reverts_immediately(hass: HomeAssistant, fake_tdmm: FakeTdmm) -> None:
    await _ready(hass, fake_tdmm)
    ent = hass.data["light"].get_entity(LIGHT)
    seen: list[str] = []

    async def fail() -> None:
        seen.append(hass.states.get(LIGHT).state)
        raise HomeAssistantError("boom")

    with pytest.raises(HomeAssistantError):
        await ent._async_control(fail(), False)
    assert seen == ["off"]
    assert hass.states.get(LIGHT).state == "on"
    assert ent._hold_cancel is None


async def test_hold_expires_after_hold(hass: HomeAssistant, fake_tdmm: FakeTdmm) -> None:
    await _ready(hass, fake_tdmm)
    await _off(hass)
    assert hass.states.get(LIGHT).state == "off"
    async_fire_time_changed(hass, dt_util.utcnow() + timedelta(seconds=2))
    await hass.async_block_till_done()
    assert hass.states.get(LIGHT).state == "off"
    async_fire_time_changed(hass, dt_util.utcnow() + timedelta(seconds=4))
    await hass.async_block_till_done()
    assert hass.states.get(LIGHT).state == "on"


async def test_202_pending_keeps_hold(hass: HomeAssistant, fake_tdmm: FakeTdmm) -> None:
    await _ready(hass, fake_tdmm)
    fake_tdmm.overrides["control"] = (202, {"status": "pending"})
    await _off(hass)
    assert hass.states.get(LIGHT).state == "off"


async def test_failure_clears_hold_and_raises(hass: HomeAssistant, fake_tdmm: FakeTdmm) -> None:
    await _ready(hass, fake_tdmm)
    fake_tdmm.overrides["control"] = (500, {})
    with pytest.raises(HomeAssistantError):
        await _off(hass)
    assert hass.states.get(LIGHT).state == "on"


async def test_other_controls_are_optimistic(hass: HomeAssistant, fake_tdmm: FakeTdmm) -> None:
    await _ready(hass, fake_tdmm)
    await hass.services.async_call(
        "fan", "set_percentage", {"entity_id": "fan.a1_part_fan", "percentage": 30}, blocking=True
    )
    assert hass.states.get("fan.a1_part_fan").attributes["percentage"] == 30
    await hass.services.async_call(
        "number", "set_value", {"entity_id": "number.a1_bed_target_temperature", "value": 60}, blocking=True
    )
    assert float(hass.states.get("number.a1_bed_target_temperature").state) == 60
    await hass.services.async_call(
        "select", "select_option", {"entity_id": "select.a1_speed_profile", "option": "sport"}, blocking=True
    )
    assert hass.states.get("select.a1_speed_profile").state == "sport"


async def _expires_at(hass: HomeAssistant, fake: FakeTdmm, status_event: dict, early: float, late: float) -> None:
    await _ready(hass, fake)
    if status_event:
        await fake.push("printer.status", {"printer_id": 1, **status_event})
        await hass.async_block_till_done()
    await _off(hass)
    async_fire_time_changed(hass, dt_util.utcnow() + timedelta(seconds=early))
    await hass.async_block_till_done()
    assert hass.states.get(LIGHT).state == "off"
    async_fire_time_changed(hass, dt_util.utcnow() + timedelta(seconds=late))
    await hass.async_block_till_done()
    assert hass.states.get(LIGHT).state == "on"


def _status() -> dict:
    return json.loads((FIX / "status_printing.json").read_text())


async def test_echo_hold_from_event_shortens_hold(hass: HomeAssistant, fake_tdmm: FakeTdmm) -> None:
    await _expires_at(hass, fake_tdmm, {"status": _status(), "echo_hold_s": 1.0}, 0.3, 1.0)


async def test_echo_hold_from_ping(hass: HomeAssistant, fake_tdmm: FakeTdmm) -> None:
    fake_tdmm.ping["echo_hold_s"] = 1.0
    await _expires_at(hass, fake_tdmm, {}, 0.3, 1.0)


@pytest.mark.parametrize("bad", [None, "x", float("nan"), True])
async def test_invalid_echo_hold_falls_back_to_default(hass: HomeAssistant, fake_tdmm: FakeTdmm, bad: object) -> None:
    ev = {"status": _status(), "echo_hold_s": bad}
    await _expires_at(hass, fake_tdmm, ev, 2.0, 3.0)


async def test_echo_hold_clamped_to_max(hass: HomeAssistant, fake_tdmm: FakeTdmm) -> None:
    await _expires_at(hass, fake_tdmm, {"status": _status(), "echo_hold_s": 99}, 9.0, 10.0)


async def test_entity_removed_during_command_arms_no_hold(hass: HomeAssistant, fake_tdmm: FakeTdmm) -> None:
    await _ready(hass, fake_tdmm)
    ent = hass.data["light"].get_entity(LIGHT)

    async def remove_then_ok() -> None:
        await ent.async_remove()

    await ent._async_control(remove_then_ok(), False)
    assert ent._hold_cancel is None


async def test_older_inflight_command_does_not_override_newer(hass: HomeAssistant, fake_tdmm: FakeTdmm) -> None:
    import asyncio

    await _ready(hass, fake_tdmm)
    ent = hass.data["light"].get_entity(LIGHT)
    a_go, b_go = asyncio.Event(), asyncio.Event()

    async def a_fail() -> None:
        await a_go.wait()
        raise HomeAssistantError("boom")

    async def b_ok() -> None:
        await b_go.wait()

    ta = hass.async_create_task(ent._async_control(a_fail(), False))
    await asyncio.sleep(0)
    tb = hass.async_create_task(ent._async_control(b_ok(), True))
    await asyncio.sleep(0)
    a_go.set()
    with pytest.raises(HomeAssistantError):
        await ta
    assert hass.states.get(LIGHT).state == "on"  # B's hold survives A's failure
    await fake_tdmm.push("printer.delta", {"printer_id": 1, "patch": {"light_on": False, "mc_percent": 77}})
    await until(lambda: hass.states.get("sensor.a1_progress").state == "77")
    assert hass.states.get(LIGHT).state == "on"
    b_go.set()
    await tb
    assert hass.states.get(LIGHT).state == "on"
