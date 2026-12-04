"""Binärsensoren: Notstrom (Inselbetrieb, Einstellungen) und OCPP-Optionen."""
from __future__ import annotations

from typing import Any

from homeassistant.components.binary_sensor import BinarySensorDeviceClass, BinarySensorEntity
from homeassistant.const import EntityCategory
from homeassistant.core import HomeAssistant, callback
from homeassistant.helpers.entity_platform import AddEntitiesCallback

from .coordinator import HagerEnergyRuntime
from .entity import HagerEnergyEntity, api_device_info, installation_device_info, station_device_info

PARALLEL_UPDATES = 0

EMERGENCY_BINARY_KEYS = ("emergency_island", "emergency_one_phase_start", "emergency_charging_allowed")
OCPP_BINARY_KEYS = ("ocpp_secure_profile", "ocpp_allow_local_charge")
BINARY_TRANSLATION_KEYS = frozenset(EMERGENCY_BINARY_KEYS + OCPP_BINARY_KEYS)


async def async_setup_entry(hass: HomeAssistant, entry: Any, async_add_entities: AddEntitiesCallback) -> None:
    rt: HagerEnergyRuntime = entry.runtime_data
    inst = rt.installation_id
    known: set[str] = set()

    def add(entities: list[BinarySensorEntity]) -> None:
        new = [e for e in entities if e.unique_id not in known]
        known.update(e.unique_id for e in new)
        if new:
            async_add_entities(new)

    @callback
    def _emergency() -> None:
        new: list[BinarySensorEntity] = []
        for em in rt.emergency.data or []:
            dev = rt.devices.device(em.device_id)
            dinfo = api_device_info(inst, dev) if dev else installation_device_info(rt)
            new += [EmergencyBinary(rt.emergency, inst, dinfo, em.device_id, k) for k in EMERGENCY_BINARY_KEYS]
        add(new)

    @callback
    def _ocpp() -> None:
        data = rt.emobility.data
        if data is None:
            return
        new: list[BinarySensorEntity] = []
        for station in data.stations:
            if station.id in data.ocpp:
                sinfo = station_device_info(inst, station)
                new += [OcppBinary(rt.emobility, inst, sinfo, station.id, k) for k in OCPP_BINARY_KEYS]
        add(new)

    for coordinator, handler in ((rt.emergency, _emergency), (rt.emobility, _ocpp)):
        handler()
        entry.async_on_unload(coordinator.async_add_listener(handler))


class EmergencyBinary(HagerEnergyEntity, BinarySensorEntity):
    def __init__(self, coordinator: Any, inst: int, dinfo: Any, device_id: str, key: str) -> None:
        super().__init__(coordinator, inst, key, f"emergency_{device_id}_{key}", dinfo)
        self._did, self._key = device_id, key
        if key == "emergency_island":
            self._attr_device_class = BinarySensorDeviceClass.RUNNING
            self._attr_icon = "mdi:transmission-tower-off"
        else:
            self._attr_entity_category = EntityCategory.DIAGNOSTIC

    @property
    def is_on(self) -> bool | None:
        em = next((e for e in self.coordinator.data or [] if e.device_id == self._did), None)
        if em is None:
            return None
        return {
            "emergency_island": em.island,
            "emergency_one_phase_start": em.start_on_one_phase_failure,
            "emergency_charging_allowed": em.charging_allowed,
        }[self._key]


class OcppBinary(HagerEnergyEntity, BinarySensorEntity):
    _attr_entity_category = EntityCategory.DIAGNOSTIC

    def __init__(self, coordinator: Any, inst: int, dinfo: Any, station_id: int, key: str) -> None:
        super().__init__(coordinator, inst, key, f"station_{station_id}_{key}", dinfo)
        self._sid, self._key = station_id, key

    @property
    def is_on(self) -> bool | None:
        info = self.coordinator.data.ocpp.get(self._sid) if self.coordinator.data else None
        if info is None:
            return None
        return info.secure_profile if self._key == "ocpp_secure_profile" else info.allow_local_charge
