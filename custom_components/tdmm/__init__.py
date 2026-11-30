"""The 3D Model Manager integration."""

from __future__ import annotations

from typing import TYPE_CHECKING

from homeassistant.const import CONF_API_KEY, CONF_URL, CONF_VERIFY_SSL
from homeassistant.exceptions import ConfigEntryAuthFailed, ConfigEntryError, ConfigEntryNotReady
from homeassistant.helpers import device_registry as dr
from homeassistant.helpers import entity_registry as er
from homeassistant.helpers.aiohttp_client import async_get_clientsession

from . import repairs
from .api import TdmmApiClient
from .const import CONF_PRINTER_IDS, CONTROL_PLATFORMS, DOMAIN, PLATFORMS
from .coordinator import PrinterCoordinator, TdmmHub, TdmmRuntime
from .entity import AMS_UNIT_FEATURE, _device_key, ams_device_name
from .exceptions import TdmmAuthError, TdmmError
from .frontend import async_register_frontend
from .sse import EventStream

if TYPE_CHECKING:
    from homeassistant.const import Platform
    from homeassistant.core import HomeAssistant
    from homeassistant.helpers.device_registry import DeviceEntry

    from .coordinator import TdmmConfigEntry


def _platforms(hub: TdmmHub) -> list[Platform]:
    return [*PLATFORMS, *(CONTROL_PLATFORMS if hub.can_control else [])]


def _live_identifiers(coord: PrinterCoordinator) -> set[str]:
    key = _device_key(coord.printer)
    data = coord.data
    return {key, *(f"{key}_ams{u.id}" for u in (data.ams_units if data else ()))}


def _ams_authoritative(coord: PrinterCoordinator) -> bool:
    """An offline/unknown snapshot carries empty units; only an online one with an explicit list is authoritative."""
    return not (coord.data is None or not coord.data.online or coord.raw is None or "ams_units" not in coord.raw)


def _sync_ams_units(hass: HomeAssistant, entry: TdmmConfigEntry, coord: PrinterCoordinator) -> None:
    """Prune gone units, refresh device model/serial, and drop entities whose feature the unit lacks."""
    if not _ams_authoritative(coord) or coord.data is None:
        return
    _prune_ams_devices(hass, entry, coord)
    key = _device_key(coord.printer)
    dreg = dr.async_get(hass)
    ereg = er.async_get(hass)
    # Look up this entry's own devices (version-independent; async_get_device(identifiers=) is deprecated).
    by_ident = {
        i: d
        for d in dr.async_entries_for_config_entry(dreg, entry.entry_id)
        for dom, i in d.identifiers
        if dom == DOMAIN
    }
    for unit in coord.data.ams_units:
        dev = by_ident.get(f"{key}_ams{unit.id}")
        if dev is not None:
            changes: dict[str, str] = {}
            if (unit.model or "AMS") != dev.model:
                changes["model"] = unit.model or "AMS"
            if (name := ams_device_name(coord.printer.name, unit)) != dev.name:
                changes["name"] = name  # name_by_user (user rename) is a separate field and wins
            if unit.serial and unit.serial != dev.serial_number:
                changes["serial_number"] = unit.serial
            if changes:
                dreg.async_update_device(dev.id, **changes)
        for ekey, feature in AMS_UNIT_FEATURE.items():
            if not unit.has_feature(feature):
                uid = f"{entry.entry_id}_{coord.printer.id}_ams{unit.id}_{ekey.removeprefix('ams_')}"
                if (eid := ereg.async_get_entity_id("sensor", DOMAIN, uid)) is not None:
                    ereg.async_remove(eid)


def _prune_ams_devices(hass: HomeAssistant, entry: TdmmConfigEntry, coord: PrinterCoordinator) -> None:
    """Drop AMS devices of this printer that the latest snapshot no longer lists."""
    if not _ams_authoritative(coord):
        return
    live = _live_identifiers(coord)
    prefix = f"{_device_key(coord.printer)}_ams"
    reg = dr.async_get(hass)
    for dev in dr.async_entries_for_config_entry(reg, entry.entry_id):
        ids = {i for d, i in dev.identifiers if d == DOMAIN}
        if any(i.startswith(prefix) and i[len(prefix) :].isdigit() for i in ids) and not ids & live:
            reg.async_update_device(dev.id, remove_config_entry_id=entry.entry_id)


async def async_remove_config_entry_device(
    hass: HomeAssistant, entry: TdmmConfigEntry, device_entry: DeviceEntry
) -> bool:
    """Allow removing only devices that current data no longer backs."""
    live: set[str] = set()
    for coord in entry.runtime_data.coordinators.values():
        live |= _live_identifiers(coord)
    return not any(d == DOMAIN and i in live for d, i in device_entry.identifiers)


async def async_setup_entry(hass: HomeAssistant, entry: TdmmConfigEntry) -> bool:
    """Set up 3DMM from a config entry."""
    session = async_get_clientsession(hass, verify_ssl=entry.data[CONF_VERIFY_SSL])
    api = TdmmApiClient(session, entry.data[CONF_URL], entry.data[CONF_API_KEY])
    try:
        ping = await api.ping()
        repairs.async_clear_issues(hass, entry)
        repairs.async_set_missing_scopes(hass, entry, {"read", "control"} - set(ping.scopes))
        if "read" not in ping.scopes:
            raise ConfigEntryError(translation_domain=DOMAIN, translation_key="missing_read_scope")
        printers = await api.printers()
    except TdmmAuthError as err:
        repairs.async_raise_invalid_key(hass, entry)
        raise ConfigEntryAuthFailed from err
    except TdmmError as err:
        raise ConfigEntryNotReady from err

    hub = TdmmHub(api=api, ping=ping)
    selected = set(entry.options.get(CONF_PRINTER_IDS, [p.id for p in printers]))
    coordinators = {p.id: PrinterCoordinator(hass, entry, hub, p) for p in printers if p.id in selected}
    entry.runtime_data = TdmmRuntime(hub=hub, coordinators=coordinators)

    def _auth_failed() -> None:
        repairs.async_raise_invalid_key(hass, entry)
        entry.async_start_reauth(hass)

    def _connected() -> None:
        repairs.async_clear_issues(hass, entry)

    hub.stream = EventStream(hass, entry, hub, coordinators, on_auth_failed=_auth_failed, on_connected=_connected)
    await hass.config_entries.async_forward_entry_setups(entry, _platforms(hub))
    for coord in coordinators.values():
        entry.async_on_unload(
            coord.async_add_field_listener(
                lambda c=coord: _sync_ams_units(hass, entry, c),  # type: ignore[misc]
                frozenset({"ams_units"}),
            )
        )
    await async_register_frontend(hass)
    hub.stream.start()
    return True


async def async_unload_entry(hass: HomeAssistant, entry: TdmmConfigEntry) -> bool:
    """Unload a config entry."""
    hub = entry.runtime_data.hub
    if hub.stream is not None:
        await hub.stream.stop()
    return await hass.config_entries.async_unload_platforms(entry, _platforms(hub))


async def async_remove_entry(hass: HomeAssistant, entry: TdmmConfigEntry) -> None:
    """Remove the entry's repair issues."""
    repairs.async_delete_all_issues(hass, entry)
