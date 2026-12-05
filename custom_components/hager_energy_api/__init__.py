"""Hager Energy API – Home-Assistant-Integration für die offizielle REST-API von Hager Energy.

Doku der API: https://developer.hagerenergy.com
"""
from __future__ import annotations

import logging

from homeassistant.config_entries import ConfigEntry
from homeassistant.const import Platform
from homeassistant.core import HomeAssistant
from homeassistant.helpers import config_validation as cv
from homeassistant.helpers.aiohttp_client import async_get_clientsession
from homeassistant.helpers.typing import ConfigType

from .api import HagerEnergyApi
from .const import CONF_CLIENT_ID, CONF_CLIENT_SECRET, CONF_INSTALLATION_ID, DOMAIN
from .coordinator import (
    DeviceCoordinator,
    EmergencyCoordinator,
    EmobilityCoordinator,
    EnergyCoordinator,
    ForecastCoordinator,
    HagerEnergyRuntime,
    HourlyCoordinator,
    LiveCoordinator,
)
from .services import async_register_services

_LOGGER = logging.getLogger(__name__)

PLATFORMS: list[Platform] = [Platform.SENSOR, Platform.BINARY_SENSOR, Platform.NUMBER, Platform.BUTTON]
CONFIG_SCHEMA = cv.config_entry_only_config_schema(DOMAIN)

type HagerEnergyConfigEntry = ConfigEntry[HagerEnergyRuntime]


async def async_setup(hass: HomeAssistant, config: ConfigType) -> bool:
    async_register_services(hass)
    return True


async def async_setup_entry(hass: HomeAssistant, entry: HagerEnergyConfigEntry) -> bool:
    api = HagerEnergyApi(async_get_clientsession(hass), entry.data[CONF_CLIENT_ID], entry.data[CONF_CLIENT_SECRET])
    inst = int(entry.data[CONF_INSTALLATION_ID])
    runtime = HagerEnergyRuntime(
        api=api,
        installation_id=inst,
        live=LiveCoordinator(hass, entry, api, inst),
        devices=DeviceCoordinator(hass, entry, api, inst),
        emobility=EmobilityCoordinator(hass, entry, api, inst),
        emergency=EmergencyCoordinator(hass, entry, api, inst),
        energy=EnergyCoordinator(hass, entry, api, inst),
        forecast=ForecastCoordinator(hass, entry, api, inst),
        hourly=HourlyCoordinator(hass, entry, api, inst),
    )
    # Live-Daten müssen beim Start klappen (sonst erneuter Versuch durch HA bzw. Reauth),
    # alles andere darf zunächst fehlen und kommt mit dem nächsten Abruf.
    await runtime.live.async_config_entry_first_refresh()
    for coordinator in runtime.coordinators[1:]:
        await coordinator.async_refresh()

    info = runtime.hourly.data.installation if runtime.hourly.data else None
    runtime.title = entry.title
    runtime.brand = info.brand if info else None
    entry.runtime_data = runtime
    await hass.config_entries.async_forward_entry_setups(entry, PLATFORMS)
    return True


async def async_unload_entry(hass: HomeAssistant, entry: HagerEnergyConfigEntry) -> bool:
    return await hass.config_entries.async_unload_platforms(entry, PLATFORMS)
