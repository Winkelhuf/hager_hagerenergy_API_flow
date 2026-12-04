"""Laden starten/stoppen je Ladepunkt – standardmäßig deaktiviert (Endpunkte laut Hager „coming soon“)."""
from __future__ import annotations

import logging
from typing import Any

from homeassistant.components.button import ButtonEntity
from homeassistant.core import HomeAssistant, callback
from homeassistant.exceptions import HomeAssistantError
from homeassistant.helpers.entity_platform import AddEntitiesCallback

from .const import DOMAIN
from .coordinator import HagerEnergyRuntime
from .entity import HagerEnergyEntity, station_device_info
from .errors import HagerApiError

_LOGGER = logging.getLogger(__name__)
PARALLEL_UPDATES = 1
BUTTON_TRANSLATION_KEYS = frozenset({"start_charging", "stop_charging"})


async def async_setup_entry(hass: HomeAssistant, entry: Any, async_add_entities: AddEntitiesCallback) -> None:
    rt: HagerEnergyRuntime = entry.runtime_data
    known: set[str] = set()

    @callback
    def _stations() -> None:
        data = rt.emobility.data
        if data is None:
            return
        new: list[ButtonEntity] = []
        for station in data.stations:
            sinfo = station_device_info(rt.installation_id, station)
            for conn in station.connectors:
                for key in ("start_charging", "stop_charging"):
                    button = ChargingButton(rt, sinfo, station.id, conn.id, key)
                    if button.unique_id not in known:
                        known.add(button.unique_id)
                        new.append(button)
        if new:
            async_add_entities(new)

    _stations()
    entry.async_on_unload(rt.emobility.async_add_listener(_stations))


class ChargingButton(HagerEnergyEntity, ButtonEntity):
    _attr_entity_registry_enabled_default = False

    def __init__(self, rt: HagerEnergyRuntime, dinfo: Any, station_id: int, connector_id: str, key: str) -> None:
        super().__init__(
            rt.emobility, rt.installation_id, key, f"station_{station_id}_{connector_id}_{key}", dinfo,
            {"connector": connector_id},
        )
        self._rt, self._sid, self._cid, self._key = rt, station_id, connector_id, key
        self._attr_icon = "mdi:play-circle-outline" if key == "start_charging" else "mdi:stop-circle-outline"

    async def async_press(self) -> None:
        api, inst = self._rt.api, self._rt.installation_id
        try:
            if self._key == "start_charging":
                await api.async_start_charging(inst, self._sid, self._cid)
            else:
                await api.async_stop_charging(inst, self._sid, self._cid)
        except (HagerApiError, ValueError) as err:
            raise HomeAssistantError(
                translation_domain=DOMAIN, translation_key="write_failed", translation_placeholders={"error": str(err)}
            ) from err
        _LOGGER.info("Hager Energy API: %s an Ladestation %s / %s gesendet", self._key, self._sid, self._cid)
        self._rt.emobility.schedule_session_refresh()
        await self._rt.emobility.async_request_refresh()
