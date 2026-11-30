"""External spool is not an AMS unit; stale AMS devices are pruned and removable."""

from __future__ import annotations

import json
from pathlib import Path
from typing import TYPE_CHECKING

from homeassistant.helpers import device_registry as dr
from homeassistant.helpers import entity_registry as er

from custom_components.tdmm import async_remove_config_entry_device
from custom_components.tdmm.const import DOMAIN

from .conftest import get_device, setup_integration, until

if TYPE_CHECKING:
    from homeassistant.core import HomeAssistant

    from .fake_tdmm import FakeTdmm

FIX = Path(__file__).parent / "fixtures"
EXT = {"slot": 254, "ams_unit": 255, "tray": 254, "color": "#00FF00", "material": "PETG", "remain_pct": 50}


def _raw(units: tuple[int, ...] = (0,), *, ext_in_trays: bool = True) -> dict:
    raw = json.loads((FIX / "status_printing.json").read_text())
    raw["ams_units"] = [{"id": u, "humidity": 18.0, "temp": 27.5, "label": f"U{u}"} for u in units]
    raw["trays"] = [
        {"slot": u * 4, "ams_unit": u, "tray": 0, "color": "#FF0000", "material": "PLA", "remain_pct": 10}
        for u in units
    ]
    if ext_in_trays:
        raw["trays"].append(EXT)
    raw["ext_tray"] = EXT
    return raw


async def test_external_spool_is_not_an_ams_unit(hass: HomeAssistant, fake_tdmm: FakeTdmm) -> None:
    fake_tdmm.statuses[1] = _raw()
    await setup_integration(hass, fake_tdmm)
    await until(lambda: hass.states.get("sensor.a1_external_spool_material").state == "PETG")
    await hass.async_block_till_done()
    assert get_device(hass, (DOMAIN, "SN1_ams255")) is None
    assert get_device(hass, (DOMAIN, "SN1_ams0")) is not None
    assert not [e for e in er.async_get(hass).entities.values() if "_ams255" in e.unique_id]
    printer = get_device(hass, (DOMAIN, "SN1"))
    ent = er.async_get(hass).async_get("sensor.a1_external_spool_material")
    assert ent.device_id == printer.id
    assert hass.states.get("sensor.a1_external_spool_material").state == "PETG"


async def test_stale_ams_device_removed_at_setup(hass: HomeAssistant, fake_tdmm: FakeTdmm) -> None:
    fake_tdmm.statuses[1] = _raw()
    entry = await setup_integration(hass, fake_tdmm)
    reg = dr.async_get(hass)
    reg.async_get_or_create(config_entry_id=entry.entry_id, identifiers={(DOMAIN, "SN1_ams255")}, name="AMS 255")
    assert get_device(hass, (DOMAIN, "SN1_ams255")) is not None
    await hass.config_entries.async_reload(entry.entry_id)
    await hass.async_block_till_done()
    await until(lambda: get_device(hass, (DOMAIN, "SN1_ams255")) is None)
    assert get_device(hass, (DOMAIN, "SN1_ams0")) is not None
    assert get_device(hass, (DOMAIN, "SN1")) is not None


async def test_unit_dropped_by_delta_is_pruned(hass: HomeAssistant, fake_tdmm: FakeTdmm) -> None:
    fake_tdmm.statuses[1] = _raw((0, 1))
    await setup_integration(hass, fake_tdmm)
    await until(lambda: get_device(hass, (DOMAIN, "SN1_ams1")) is not None)
    await fake_tdmm.push("printer.status", {"printer_id": 1, "status": _raw((0,))})
    await until(lambda: get_device(hass, (DOMAIN, "SN1_ams1")) is None)
    assert get_device(hass, (DOMAIN, "SN1_ams0")) is not None


async def test_remove_config_entry_device(hass: HomeAssistant, fake_tdmm: FakeTdmm) -> None:
    fake_tdmm.statuses[1] = _raw()
    entry = await setup_integration(hass, fake_tdmm)
    await until(lambda: get_device(hass, (DOMAIN, "SN1_ams0")) is not None)
    reg = dr.async_get(hass)
    stale = reg.async_get_or_create(config_entry_id=entry.entry_id, identifiers={(DOMAIN, "SN1_ams7")})
    assert await async_remove_config_entry_device(hass, entry, stale) is True
    assert await async_remove_config_entry_device(hass, entry, get_device(hass, (DOMAIN, "SN1_ams0"))) is False
    assert await async_remove_config_entry_device(hass, entry, get_device(hass, (DOMAIN, "SN1"))) is False
