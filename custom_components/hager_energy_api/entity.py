"""Gemeinsame Basis und Geräte-Zuordnung der Entitäten."""
from __future__ import annotations

from datetime import datetime, timedelta
from typing import Any

from homeassistant.core import callback
from homeassistant.helpers.device_registry import DeviceInfo
from homeassistant.helpers.event import async_track_time_interval
from homeassistant.helpers.update_coordinator import CoordinatorEntity

from .const import DOMAIN
from .parse import ApiDevice, ChargingStation

_MANUFACTURER = {"hager": "Hager", "e3dc": "E3/DC"}
_TYPE_MODEL = {
    "home_power_station": "Home Power Station",
    "inverter": "Inverter",
    "meter": "Meter",
    "battery": "Battery",
    "charging_station": "Charging station",
}


def installation_identifier(inst: int) -> tuple[str, str]:
    return (DOMAIN, f"installation_{inst}")


def installation_device_info(rt: Any) -> DeviceInfo:
    """Gerät „Anlage“ – Name und Marke stehen ab dem Start fest, damit sie nicht wechseln."""
    inst = rt.installation_id
    return DeviceInfo(
        identifiers={installation_identifier(inst)},
        name=rt.title or f"Hager Energy {inst}",
        manufacturer=_MANUFACTURER.get(rt.brand or "", "Hager Energy"),
        model="Installation",
        configuration_url="https://flow.hager.com",
    )


def api_device_info(inst: int, device: ApiDevice) -> DeviceInfo:
    return DeviceInfo(
        identifiers={(DOMAIN, f"{inst}_device_{device.id}")},
        name=device.label,
        manufacturer="Hager Energy",
        model=device.product or _TYPE_MODEL.get(device.type, device.type),
        serial_number=device.serial,
        via_device=installation_identifier(inst),
    )


def station_device_info(inst: int, station: ChargingStation) -> DeviceInfo:
    return DeviceInfo(
        identifiers={(DOMAIN, f"{inst}_station_{station.id}")},
        name=station.label,
        manufacturer=station.vendor or "Hager Energy",
        model=station.model,
        serial_number=station.serial,
        via_device=installation_identifier(inst),
    )


_TICK = timedelta(minutes=1)


class HagerEnergyEntity(CoordinatorEntity):
    """Basis: Name aus translations/*.json, eindeutige ID je Anlage."""

    _attr_has_entity_name = True
    # Werte, die sich mit der Uhrzeit ändern, obwohl die Daten seltener kommen
    _time_dependent = False

    def __init__(
        self,
        coordinator: Any,
        inst: int,
        translation_key: str,
        unique_suffix: str,
        device_info: DeviceInfo,
        placeholders: dict[str, str] | None = None,
    ) -> None:
        super().__init__(coordinator)
        self._inst = inst
        self._attr_translation_key = translation_key
        self._attr_unique_id = f"{inst}_{unique_suffix}"
        self._attr_device_info = device_info
        if placeholders:
            self._attr_translation_placeholders = placeholders

    async def async_added_to_hass(self) -> None:
        await super().async_added_to_hass()
        if self._time_dependent:
            self.async_on_remove(async_track_time_interval(self.hass, self._async_tick, _TICK))

    @callback
    def _async_tick(self, _now: datetime) -> None:
        self.async_write_ha_state()

    def _api_error(self, part: str) -> dict[str, str]:
        error = self.coordinator.part_errors.get(part)
        return {"api_error": error} if error else {}
