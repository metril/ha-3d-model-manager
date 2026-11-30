"""Base entity for 3DMM."""

from __future__ import annotations

from dataclasses import dataclass
from typing import TYPE_CHECKING, Any

from homeassistant.core import CALLBACK_TYPE, callback
from homeassistant.exceptions import HomeAssistantError
from homeassistant.helpers import device_registry as dr
from homeassistant.helpers.device_registry import DeviceInfo
from homeassistant.helpers.entity import Entity, EntityDescription
from homeassistant.helpers.event import async_call_later
from homeassistant.helpers.update_coordinator import CoordinatorEntity

from .const import DOMAIN, MANUFACTURER
from .coordinator import PrinterCoordinator
from .exceptions import TdmmError, TdmmScopeError

if TYPE_CHECKING:
    from collections.abc import Awaitable, Callable
    from datetime import datetime

    from .models import AmsUnit, PrinterInfo


_HAS_VIA_DEVICE_ID = "via_device_id" in DeviceInfo.__annotations__


def _device_key(printer: PrinterInfo) -> str:
    return printer.serial or str(printer.id)


@dataclass(frozen=True, kw_only=True)
class TdmmEntityDescription(EntityDescription):
    """Base description."""

    requires_online: bool = True
    exists_fn: Callable[[PrinterInfo], bool] = lambda _: True
    # Raw status keys this entity reads; None = refresh on every update. "online" is always added.
    watch: frozenset[str] | None = None


# AMS per-unit entity key -> the unit feature that backs it.
AMS_UNIT_FEATURE = {"ams_humidity": "humidity", "ams_temperature": "temperature"}


def ams_device_name(printer_name: str, unit: AmsUnit) -> str:
    """Default (registry) name of an AMS unit device."""
    return f"{printer_name} {unit.label or unit.model or f'AMS {unit.id}'}"


def ams_device_info(coordinator: PrinterCoordinator, unit: AmsUnit) -> DeviceInfo:
    """Device info for an AMS unit, attached to its printer."""
    printer = coordinator.printer
    key = _device_key(printer)
    info = DeviceInfo(
        identifiers={(DOMAIN, f"{key}_ams{unit.id}")},
        name=ams_device_name(printer.name, unit),
        manufacturer=MANUFACTURER,
        model=unit.model or "AMS",
        serial_number=unit.serial,
    )
    if _HAS_VIA_DEVICE_ID:
        parent = dr.async_get(coordinator.hass).async_get_or_create(
            config_entry_id=coordinator.config_entry.entry_id,
            identifiers={(DOMAIN, key)},
            name=printer.name,
            model=printer.model,
            manufacturer=MANUFACTURER,
        )
        info["via_device_id"] = parent.id
    else:
        info["via_device"] = (DOMAIN, key)
    return info


class TdmmEntity(CoordinatorEntity[PrinterCoordinator]):
    """Entity bound to one printer coordinator."""

    _attr_has_entity_name = True
    entity_description: TdmmEntityDescription

    def __init__(self, coordinator: PrinterCoordinator, description: TdmmEntityDescription) -> None:
        super().__init__(coordinator)
        self.entity_description = description
        printer = coordinator.printer
        self._attr_translation_key = description.key
        self._attr_unique_id = f"{coordinator.config_entry.entry_id}_{printer.id}_{description.key}"

    def _watched(self) -> frozenset[str] | None:
        watch = self.entity_description.watch
        return None if watch is None else watch | {"online"}

    async def async_added_to_hass(self) -> None:
        # Skip CoordinatorEntity's catch-all listener: subscribe only to the fields we read.
        # Bypass CoordinatorEntity/BaseCoordinatorEntity (both register the catch-all listener).
        await Entity.async_added_to_hass(self)
        self.async_on_remove(
            self.coordinator.async_add_field_listener(self._handle_coordinator_update, self._watched())
        )

    @property
    def available(self) -> bool:
        data = self.coordinator.data
        return (
            self.coordinator.hub.connected
            and data is not None
            and (not self.entity_description.requires_online or data.online)
        )

    @property
    def device_info(self) -> DeviceInfo:
        printer = self.coordinator.printer
        data = self.coordinator.data
        return DeviceInfo(
            identifiers={(DOMAIN, _device_key(printer))},
            name=printer.name,
            model=printer.model,
            manufacturer=MANUFACTURER,
            sw_version=data.firmware_ota if data else None,
            configuration_url=self.coordinator.hub.api.base_url,
        )

    async def _async_call(self, coro: Awaitable[None]) -> None:
        try:
            await coro
        except TdmmScopeError as err:
            raise HomeAssistantError(translation_domain=DOMAIN, translation_key="missing_control_scope") from err
        except TdmmError as err:
            raise HomeAssistantError(translation_domain=DOMAIN, translation_key="command_failed") from err


_UNSET: Any = object()


class TdmmControlEntity(TdmmEntity):
    """Entity whose commands show the target value until the printer confirms it or the hold time passes."""

    _held: Any = _UNSET
    _hold_cancel: CALLBACK_TYPE | None = None
    _removed: bool = False
    _seq: int = 0  # latest command; an older in-flight command must not touch a newer one's hold

    def _live_value(self) -> Any:
        """The value reported by the printer."""
        raise NotImplementedError

    def _value(self) -> Any:
        """Held target if any, else the live value."""
        return self._live_value() if self._held is _UNSET else self._held

    def _clear_hold(self) -> None:
        self._held = _UNSET
        if self._hold_cancel is not None:
            self._hold_cancel()
            self._hold_cancel = None

    @callback
    def _expire_hold(self, _now: datetime) -> None:
        self._hold_cancel = None
        self._clear_hold()
        self.async_write_ha_state()

    def _arm_hold(self, target: Any) -> None:
        self._clear_hold()
        self._held = target
        self._hold_cancel = async_call_later(self.hass, self.coordinator.echo_hold_s, self._expire_hold)

    async def _async_control(self, coro: Awaitable[None], target: Any) -> None:
        """Show ``target`` at once, run the command, and keep showing it for the full hold (a 202 counts as success).

        Printer reports during the hold are ignored, so a stale echo cannot flip the entity back; an error reverts.
        """
        self._seq += 1
        seq = self._seq
        self._arm_hold(target)
        self.async_write_ha_state()
        try:
            await self._async_call(coro)
        except BaseException:
            if seq == self._seq:
                self._clear_hold()
                if not self._removed and self.hass is not None:
                    self.async_write_ha_state()
            raise
        if self._removed or self.hass is None:
            self._clear_hold()
            return
        if seq == self._seq:
            self._arm_hold(target)  # restart: the hold covers echo_hold_s after the command was accepted

    async def async_will_remove_from_hass(self) -> None:
        self._removed = True
        self._clear_hold()
        await super().async_will_remove_from_hass()
