"""Measured fan speed sensors (3DMM fan_*_actual_pct)."""

from __future__ import annotations

import json
from pathlib import Path
from typing import TYPE_CHECKING

from .conftest import setup_integration, until

if TYPE_CHECKING:
    from homeassistant.core import HomeAssistant

    from .fake_tdmm import FakeTdmm

FIX = Path(__file__).parent / "fixtures"
PART = "sensor.a1_part_fan_actual_speed"


def _raw(**extra: object) -> dict:
    return {**json.loads((FIX / "status_printing.json").read_text()), **extra}


async def test_absent_fields_create_no_sensors(hass: HomeAssistant, fake_tdmm: FakeTdmm) -> None:
    fake_tdmm.statuses[1] = _raw()
    await setup_integration(hass, fake_tdmm)
    await until(lambda: hass.states.get("sensor.a1_progress") is not None)
    assert not [s for s in hass.states.async_entity_ids("sensor") if "actual_speed" in s]


async def test_reported_fields_create_sensors_and_update(hass: HomeAssistant, fake_tdmm: FakeTdmm) -> None:
    fake_tdmm.statuses[1] = _raw(fan_part_actual_pct=93, fan_aux_actual_pct=None)
    await setup_integration(hass, fake_tdmm)
    await until(lambda: (st := hass.states.get(PART)) is not None and st.state == "93")
    st = hass.states.get(PART)
    assert st.attributes["unit_of_measurement"] == "%" and st.attributes["state_class"] == "measurement"
    assert hass.states.get("sensor.a1_aux_fan_actual_speed") is None  # null = absent
    await fake_tdmm.push("printer.delta", {"printer_id": 1, "patch": {"fan_part_actual_pct": 47}})
    await until(lambda: hass.states.get(PART).state == "47")


async def test_field_appearing_later_adds_sensor(hass: HomeAssistant, fake_tdmm: FakeTdmm) -> None:
    fake_tdmm.statuses[1] = _raw()
    await setup_integration(hass, fake_tdmm)
    await until(lambda: hass.states.get("sensor.a1_progress") is not None)
    await fake_tdmm.push("printer.delta", {"printer_id": 1, "patch": {"fan_chamber_actual_pct": 20}})
    await until(lambda: (st := hass.states.get("sensor.a1_chamber_fan_actual_speed")) is not None and st.state == "20")
