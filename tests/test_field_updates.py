"""Delta-scoped entity updates."""

from __future__ import annotations

import json
from pathlib import Path
from typing import TYPE_CHECKING
from unittest.mock import patch

from homeassistant.helpers.entity import Entity

from custom_components.tdmm.coordinator import changed_fields
from custom_components.tdmm.models import PrinterStatus

from .conftest import setup_integration, until

if TYPE_CHECKING:
    from homeassistant.core import HomeAssistant

    from .fake_tdmm import FakeTdmm

FIX = Path(__file__).parent / "fixtures"


def _raw() -> dict:
    raw = json.loads((FIX / "status_printing.json").read_text())
    raw["trays"] = [
        {"slot": i, "ams_unit": 0, "tray": i, "color": "#FF0000", "material": "PLA", "remain_pct": 10} for i in range(2)
    ]
    return raw


async def _setup(hass: HomeAssistant, fake: FakeTdmm) -> list[str]:
    fake.statuses[1] = _raw()
    await setup_integration(hass, fake)
    await until(lambda: (st := hass.states.get("sensor.a1_progress")) is not None and st.state != "unavailable")
    await hass.async_block_till_done()
    written: list[str] = []
    real = Entity.async_write_ha_state

    def spy(self: Entity) -> None:
        written.append(self.entity_id)
        real(self)

    patcher = patch.object(Entity, "async_write_ha_state", spy)
    patcher.start()
    hass.data.setdefault("_test_patchers", []).append(patcher)
    return written


async def test_delta_writes_only_watching_entities(hass: HomeAssistant, fake_tdmm: FakeTdmm) -> None:
    written = await _setup(hass, fake_tdmm)
    try:
        await fake_tdmm.push("printer.delta", {"printer_id": 1, "patch": {"nozzle_temper": 123.0}})
        await until(lambda: hass.states.get("sensor.a1_nozzle_temperature").state == "123.0")
        await hass.async_block_till_done()
        assert written == ["sensor.a1_nozzle_temperature"]
    finally:
        for p in hass.data["_test_patchers"]:
            p.stop()


async def test_tray_delta_writes_only_that_tray(hass: HomeAssistant, fake_tdmm: FakeTdmm) -> None:
    written = await _setup(hass, fake_tdmm)
    try:
        tray = {"slot": 1, "ams_unit": 0, "tray": 1, "remain_pct": 55}
        await fake_tdmm.push("printer.delta", {"printer_id": 1, "patch": {"trays": _raw()["trays"][:1] + [tray]}})
        await until(lambda: hass.states.get("sensor.a1_main_tray_2_remaining").state == "55")
        await hass.async_block_till_done()
        assert set(written) <= {
            "sensor.a1_main_tray_2_remaining",
            "sensor.a1_main_tray_2_material",
            "sensor.a1_main_tray_2_color",
            "sensor.a1_active_filament_material",
            "sensor.a1_active_filament_color",
        }
        assert "sensor.a1_main_tray_2_remaining" in written
        assert "sensor.a1_main_tray_1_remaining" not in written
    finally:
        for p in hass.data["_test_patchers"]:
            p.stop()


async def test_snapshot_writes_all_entities(hass: HomeAssistant, fake_tdmm: FakeTdmm) -> None:
    written = await _setup(hass, fake_tdmm)
    try:
        raw = _raw()
        raw["mc_percent"] = 77
        await fake_tdmm.push("printer.status", {"printer_id": 1, "status": raw})
        await until(lambda: hass.states.get("sensor.a1_progress").state == "77")
        await hass.async_block_till_done()
        assert {"sensor.a1_progress", "sensor.a1_nozzle_temperature", "light.a1_chamber_light"} <= set(written)
    finally:
        for p in hass.data["_test_patchers"]:
            p.stop()


def test_changed_fields_lists() -> None:
    a = {"trays": [{"ams_unit": 0, "tray": 0, "x": 1}, {"ams_unit": 0, "tray": 1, "x": 1}], "light_on": True}
    b = {"trays": [{"ams_unit": 0, "tray": 0, "x": 1}, {"ams_unit": 0, "tray": 1, "x": 2}], "light_on": True}
    assert changed_fields(a, b) == {"trays", "tray:0:1"}


def test_watch_sets_cover_value_fns() -> None:
    """Dropping any raw key outside an entity's watch set must not change its value."""
    from custom_components.tdmm.binary_sensor import BINARY_SENSOR_DESCRIPTIONS
    from custom_components.tdmm.fan import FAN_DESCRIPTIONS
    from custom_components.tdmm.number import NUMBER_DESCRIPTIONS
    from custom_components.tdmm.sensor import SENSOR_DESCRIPTIONS

    raw = _raw()
    raw["paused_at"] = "2026-01-01T00:00:00Z"
    base = PrinterStatus.from_dict(raw)
    fns = [
        (d.key, d.watch, d.value_fn) for d in (*SENSOR_DESCRIPTIONS, *BINARY_SENSOR_DESCRIPTIONS, *NUMBER_DESCRIPTIONS)
    ] + [(d.key, d.watch, d.pct_fn) for d in FAN_DESCRIPTIONS]
    for key, watch, fn in fns:
        assert watch is not None, key
        if key == "end_time":
            continue  # computed by TdmmEndTimeSensor from the watched keys
        for k in set(raw) - watch - {"online"}:
            other = PrinterStatus.from_dict({n: v for n, v in raw.items() if n != k})
            assert fn(other) == fn(base), (key, k)


async def test_snapshot_writes_each_entity_once(hass: HomeAssistant, fake_tdmm: FakeTdmm) -> None:
    written = await _setup(hass, fake_tdmm)
    try:
        raw = _raw()
        raw["mc_percent"] = 61
        await fake_tdmm.push("printer.status", {"printer_id": 1, "status": raw})
        await until(lambda: hass.states.get("sensor.a1_progress").state == "61")
        await hass.async_block_till_done()
        assert written
        assert len(written) == len(set(written))
    finally:
        for p in hass.data["_test_patchers"]:
            p.stop()
