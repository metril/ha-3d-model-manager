"""AMS type/model/serial/features from newer 3DMM; older payloads unchanged."""

from __future__ import annotations

import json
from pathlib import Path
from typing import TYPE_CHECKING

from homeassistant.helpers import entity_registry as er

from custom_components.tdmm.const import DOMAIN
from custom_components.tdmm.models import AmsUnit

from .conftest import get_device, setup_integration, until

if TYPE_CHECKING:
    from homeassistant.core import HomeAssistant

    from .fake_tdmm import FakeTdmm

FIX = Path(__file__).parent / "fixtures"
ALL = {"humidity": True, "temperature": True, "drying": True}


def _raw(**unit: object) -> dict:
    raw = json.loads((FIX / "status_printing.json").read_text())
    raw["ams_units"] = [{"id": 0, "humidity": 18.0, "temp": 27.5, **unit}]
    raw["trays"] = [{"slot": 0, "ams_unit": 0, "tray": 0, "color": "#FF0000", "material": "PLA", "remain_pct": 10}]
    return raw


def _uids(hass: HomeAssistant) -> set[str]:
    return {e.unique_id.split("_ams0_")[1] for e in er.async_get(hass).entities.values() if "_ams0_" in e.unique_id}


def _unit_ents(hass: HomeAssistant) -> set[str]:
    return _uids(hass) & {"humidity", "temperature"}


def test_from_dict_tolerant() -> None:
    u = AmsUnit.from_dict({"id": 1, "future": 5, "features": "bad"})
    assert (u.type, u.model, u.slots, u.features) == (None, None, None, None)
    assert u.has_feature("humidity")
    u = AmsUnit.from_dict({"id": 1, "type": "ams_lite", "slots": 4, "features": {"humidity": False}})
    assert not u.has_feature("humidity") and u.has_feature("temperature")


async def test_device_model_name_serial_and_attr(hass: HomeAssistant, fake_tdmm: FakeTdmm) -> None:
    fake_tdmm.statuses[1] = _raw(type="ams_lite", model="AMS Lite", serial="SER9", features=ALL)
    await setup_integration(hass, fake_tdmm)
    await until(lambda: get_device(hass, (DOMAIN, "SN1_ams0")) is not None)
    dev = get_device(hass, (DOMAIN, "SN1_ams0"))
    assert dev.model == "AMS Lite"
    assert dev.name == "A1 AMS Lite"
    assert dev.serial_number == "SER9"
    await until(lambda: hass.states.get("sensor.a1_ams_lite_humidity") is not None)
    assert hass.states.get("sensor.a1_ams_lite_humidity").attributes["ams_type"] == "ams_lite"
    assert hass.states.get("sensor.a1_ams_lite_humidity").attributes["ams_unit"] == 0


async def test_label_precedence_and_old_payload(hass: HomeAssistant, fake_tdmm: FakeTdmm) -> None:
    fake_tdmm.statuses[1] = _raw(label="Mine", model="AMS Lite")
    await setup_integration(hass, fake_tdmm)
    await until(lambda: get_device(hass, (DOMAIN, "SN1_ams0")) is not None)
    assert get_device(hass, (DOMAIN, "SN1_ams0")).name == "A1 Mine"


async def test_old_payload_unchanged(hass: HomeAssistant, fake_tdmm: FakeTdmm) -> None:
    fake_tdmm.statuses[1] = _raw()
    await setup_integration(hass, fake_tdmm)
    await until(lambda: get_device(hass, (DOMAIN, "SN1_ams0")) is not None)
    dev = get_device(hass, (DOMAIN, "SN1_ams0"))
    assert (dev.model, dev.name, dev.serial_number) == ("AMS", "A1 AMS 0", None)
    await until(lambda: _unit_ents(hass) == {"humidity", "temperature"})
    state = next(s for s in hass.states.async_all("sensor") if s.attributes.get("ams_unit") == 0)
    assert state.attributes["ams_type"] is None


async def test_feature_false_not_created(hass: HomeAssistant, fake_tdmm: FakeTdmm) -> None:
    fake_tdmm.statuses[1] = _raw(features={"humidity": False, "temperature": True, "drying": False}, humidity=None)
    await setup_integration(hass, fake_tdmm)
    await until(lambda: "temperature" in _unit_ents(hass))
    await hass.async_block_till_done()
    assert _unit_ents(hass) == {"temperature"}
    assert "tray0_material" in _uids(hass)


async def test_feature_false_removes_existing_then_returns(hass: HomeAssistant, fake_tdmm: FakeTdmm) -> None:
    fake_tdmm.statuses[1] = _raw(features=ALL)
    await setup_integration(hass, fake_tdmm)
    await until(lambda: _unit_ents(hass) == {"humidity", "temperature"})
    off = {"humidity": False, "temperature": True, "drying": True}
    await fake_tdmm.push("printer.status", {"printer_id": 1, "status": _raw(features=off, humidity=None)})
    await until(lambda: _unit_ents(hass) == {"temperature"})
    await fake_tdmm.push("printer.status", {"printer_id": 1, "status": _raw(features=ALL)})
    await until(lambda: _unit_ents(hass) == {"humidity", "temperature"})


async def test_offline_no_removal(hass: HomeAssistant, fake_tdmm: FakeTdmm) -> None:
    fake_tdmm.statuses[1] = _raw(features=ALL)
    await setup_integration(hass, fake_tdmm)
    await until(lambda: _unit_ents(hass) == {"humidity", "temperature"})
    off = _raw(features={"humidity": False, "temperature": False, "drying": False})
    off["online"] = False
    await fake_tdmm.push("printer.status", {"printer_id": 1, "status": off})
    await until(lambda: hass.states.get("sensor.a1_progress").state == "unavailable")
    await hass.async_block_till_done()
    assert _unit_ents(hass) == {"humidity", "temperature"}


async def test_no_ams_units_no_removal(hass: HomeAssistant, fake_tdmm: FakeTdmm) -> None:
    fake_tdmm.statuses[1] = _raw(features=ALL)
    await setup_integration(hass, fake_tdmm)
    await until(lambda: _unit_ents(hass) == {"humidity", "temperature"})
    raw = _raw()
    del raw["ams_units"]
    await fake_tdmm.push("printer.status", {"printer_id": 1, "status": raw})
    await hass.async_block_till_done()
    assert _unit_ents(hass) == {"humidity", "temperature"}


async def test_null_humidity_unavailable(hass: HomeAssistant, fake_tdmm: FakeTdmm) -> None:
    fake_tdmm.statuses[1] = _raw(features=ALL, humidity=None)
    await setup_integration(hass, fake_tdmm)
    await until(lambda: _unit_ents(hass) == {"humidity", "temperature"})
    ent = er.async_get(hass).async_get_entity_id(
        "sensor",
        DOMAIN,
        next(e.unique_id for e in er.async_get(hass).entities.values() if e.unique_id.endswith("_ams0_humidity")),
    )
    assert hass.states.get(ent).state in ("unknown", "unavailable")


async def test_model_change_updates_device_not_user_name(hass: HomeAssistant, fake_tdmm: FakeTdmm) -> None:
    from homeassistant.helpers import device_registry as dr

    fake_tdmm.statuses[1] = _raw()
    await setup_integration(hass, fake_tdmm)
    await until(lambda: get_device(hass, (DOMAIN, "SN1_ams0")) is not None)
    dev = get_device(hass, (DOMAIN, "SN1_ams0"))
    dr.async_get(hass).async_update_device(dev.id, name_by_user="Mine")
    await fake_tdmm.push(
        "printer.status", {"printer_id": 1, "status": _raw(model="AMS 2 Pro", serial="S2", type="ams_2_pro")}
    )
    await until(lambda: get_device(hass, (DOMAIN, "SN1_ams0")).model == "AMS 2 Pro")
    dev = get_device(hass, (DOMAIN, "SN1_ams0"))
    assert dev.serial_number == "S2" and dev.name_by_user == "Mine"
    assert dev.name.endswith(" AMS 2 Pro")
