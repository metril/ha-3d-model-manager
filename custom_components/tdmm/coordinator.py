"""Hub and push-only printer coordinators."""

from __future__ import annotations

import copy
import logging
from dataclasses import dataclass
from typing import TYPE_CHECKING, Any

from homeassistant.config_entries import ConfigEntry
from homeassistant.helpers.update_coordinator import DataUpdateCoordinator

from .const import DOMAIN, OPTIMISTIC_HOLD_S
from .models import PrinterStatus, fingerprint, merge_patch, parse_echo_hold

if TYPE_CHECKING:
    from collections.abc import Callable

    from homeassistant.core import CALLBACK_TYPE, HomeAssistant

    from .api import TdmmApiClient
    from .models import PingResult, PrinterInfo
    from .sse import EventStream

_LOGGER = logging.getLogger(__name__)

type TdmmConfigEntry = ConfigEntry[TdmmRuntime]


@dataclass
class TdmmHub:
    """Shared per-entry state."""

    api: TdmmApiClient
    ping: PingResult
    connected: bool = False
    stream: EventStream | None = None

    @property
    def can_control(self) -> bool:
        return "control" in self.ping.scopes


def _tray_key(t: Any) -> str:
    return f"tray:{t.get('ams_unit')}:{t.get('tray')}" if isinstance(t, dict) else "tray:?"


def _unit_key(u: Any) -> str:
    return f"ams:{u.get('id')}" if isinstance(u, dict) else "ams:?"


def _diff_list(old: Any, new: Any, key_fn: Callable[[Any], str]) -> set[str]:
    """Keys of list items that were added, removed or changed."""
    a = {key_fn(x): x for x in old or ()}
    b = {key_fn(x): x for x in new or ()}
    return {k for k in a.keys() | b.keys() if a.get(k) != b.get(k)}


def changed_fields(before: dict[str, Any], after: dict[str, Any]) -> set[str]:
    """Top-level keys that differ, plus per-tray (``tray:U:T``) and per-unit (``ams:ID``) keys."""
    changed = {k for k in before.keys() | after.keys() if before.get(k) != after.get(k)}
    if "trays" in changed:
        changed |= _diff_list(before.get("trays"), after.get("trays"), _tray_key)
    if "ams_units" in changed:
        changed |= _diff_list(before.get("ams_units"), after.get("ams_units"), _unit_key)
    return changed


class PrinterCoordinator(DataUpdateCoordinator[PrinterStatus | None]):
    """Holds one printer's status; updated only by pushed snapshots/deltas."""

    def __init__(self, hass: HomeAssistant, entry: TdmmConfigEntry, hub: TdmmHub, printer: PrinterInfo) -> None:
        super().__init__(hass, _LOGGER, config_entry=entry, name=f"{DOMAIN} {printer.name}", update_interval=None)
        self.hub = hub
        self.printer = printer
        self.raw: dict[str, Any] | None = None
        self._fp: str | None = None
        self.echo_hold_s: float = hub.ping.echo_hold_s or OPTIMISTIC_HOLD_S
        self._field_listeners: dict[CALLBACK_TYPE, frozenset[str] | None] = {}
        self.data = None

    def set_echo_hold(self, value: Any) -> None:
        """Take the backend's hold hint (event > ping > default); invalid values fall back."""
        self.echo_hold_s = parse_echo_hold(value) or self.hub.ping.echo_hold_s or OPTIMISTIC_HOLD_S

    def async_add_field_listener(self, cb: CALLBACK_TYPE, fields: frozenset[str] | None) -> CALLBACK_TYPE:
        """Call ``cb`` on full updates and on deltas touching ``fields`` (None = every update)."""
        self._field_listeners[cb] = fields

        def _remove() -> None:
            self._field_listeners.pop(cb, None)

        return _remove

    def _notify(self, changed: set[str] | None) -> None:
        for cb, fields in list(self._field_listeners.items()):
            if changed is None or fields is None or not fields.isdisjoint(changed):
                try:
                    cb()
                except Exception:
                    _LOGGER.exception("Field listener failed")

    def async_update_listeners(self) -> None:
        super().async_update_listeners()
        self._notify(None)

    def _publish(self, new_fp: str, changed: set[str] | None = None) -> bool:
        if new_fp == self._fp:
            return False
        self._fp = new_fp
        assert self.raw is not None
        if changed is None or self.data is None:
            self.async_set_updated_data(PrinterStatus.from_dict(self.raw))
        else:
            self.data = PrinterStatus.from_dict(self.raw)
            self.last_update_success = True
            self._notify(changed)
        return True

    def apply_snapshot(self, raw: dict[str, Any]) -> bool:
        self.raw = raw
        return self._publish(fingerprint(raw))

    def apply_delta(self, patch: dict[str, Any]) -> bool:
        if self.raw is None:
            return False
        before = {k: copy.deepcopy(self.raw.get(k)) for k in patch}
        self.raw = merge_patch(self.raw, patch)
        changed = changed_fields(before, {k: self.raw.get(k) for k in patch})
        return self._publish(fingerprint(self.raw), changed)

    def reset_snapshot(self) -> None:
        """Forget state without notifying; caller calls async_update_listeners()."""
        self.raw = None
        self._fp = None
        self.data = None


@dataclass
class TdmmRuntime:
    hub: TdmmHub
    coordinators: dict[int, PrinterCoordinator]
