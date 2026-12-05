"""Einspeiselimit (PUT /grid/feed-in) – standardmäßig deaktiviert.

Das Einspeiselimit kann eine Vorgabe des Netzbetreibers sein. Wer die Entität
aktiviert, ist für die Einhaltung der Netzanschlussbedingungen selbst verantwortlich.
"""
from __future__ import annotations

import asyncio
import logging
from typing import Any

from homeassistant.components.number import NumberEntity, NumberMode
from homeassistant.const import PERCENTAGE, EntityCategory
from homeassistant.core import HomeAssistant
from homeassistant.exceptions import HomeAssistantError
from homeassistant.helpers.entity_platform import AddEntitiesCallback

from .const import DOMAIN, LIMIT_BASED_ON_PV, LIMIT_TYPE_PERCENTAGE
from .coordinator import HagerEnergyRuntime
from .entity import HagerEnergyEntity, installation_device_info
from .errors import HagerApiError

_LOGGER = logging.getLogger(__name__)
PARALLEL_UPDATES = 1
NUMBER_TRANSLATION_KEYS = frozenset({"feed_in_limit_set"})


def build_feed_in_payload(percent: float, based_on: str | None) -> dict[str, Any]:
    """Payload laut OpenAPI (GridFeedInLimit, Variante limited_percentage)."""
    value = round(max(0.0, min(100.0, float(percent))), 1)
    return {
        "limitType": LIMIT_TYPE_PERCENTAGE,
        # ganze Zahlen als int senden (die API liefert selbst z. B. 82, nicht 82.0)
        "limitToPercentage": int(value) if value.is_integer() else value,
        "limitBasedOn": based_on or LIMIT_BASED_ON_PV,
    }

# Nach dem Setzen: so oft (Sekunden nach dem Befehl) die PV-Konfiguration nachlesen
VERIFY_DELAYS = (15, 60, 180)


async def async_setup_entry(hass: HomeAssistant, entry: Any, async_add_entities: AddEntitiesCallback) -> None:
    rt: HagerEnergyRuntime = entry.runtime_data
    async_add_entities([FeedInLimitNumber(rt, installation_device_info(rt))])


class FeedInLimitNumber(HagerEnergyEntity, NumberEntity):
    _attr_entity_category = EntityCategory.CONFIG
    _attr_entity_registry_enabled_default = False
    _attr_native_min_value = 0
    _attr_native_max_value = 100
    _attr_native_step = 1
    _attr_native_unit_of_measurement = PERCENTAGE
    _attr_mode = NumberMode.BOX
    _attr_icon = "mdi:transmission-tower-export"

    def __init__(self, rt: HagerEnergyRuntime, dinfo: Any) -> None:
        super().__init__(rt.hourly, rt.installation_id, "feed_in_limit_set", "feed_in_limit_set", dinfo)
        self._rt = rt

    @property
    def available(self) -> bool:
        data = self.coordinator.data
        return super().available and data is not None and data.pv_config is not None

    @property
    def native_value(self) -> float | None:
        cfg = self.coordinator.data.pv_config if self.coordinator.data else None
        if cfg is None:
            return None
        return cfg.limit_percentage if cfg.limited else 100

    async def async_set_native_value(self, value: float) -> None:
        cfg = self.coordinator.data.pv_config if self.coordinator.data else None
        payload = build_feed_in_payload(value, cfg.limit_based_on if cfg else None)
        try:
            await self._rt.api.async_set_grid_feed_in_limit(self._rt.installation_id, payload)
        except HagerApiError as err:
            raise HomeAssistantError(
                translation_domain=DOMAIN, translation_key="write_failed", translation_placeholders={"error": str(err)}
            ) from err
        _LOGGER.info(
            "Hager Energy API: Einspeiselimit %s %% gesendet (Befehl angenommen), prüfe Übernahme",
            payload["limitToPercentage"],
        )
        # Die API arbeitet asynchron (HTTP 202) – im Hintergrund nachlesen, ob der Wert ankommt
        self.hass.async_create_background_task(
            self._async_verify(float(payload["limitToPercentage"])), name=f"{self.entity_id}_verify"
        )

    async def _async_verify(self, wanted: float) -> None:
        waited = 0
        for delay in VERIFY_DELAYS:
            await asyncio.sleep(delay - waited)
            waited = delay
            cfg = await self._rt.hourly.async_refresh_pv_config()
            if cfg is not None and cfg.limited and cfg.limit_percentage is not None and abs(cfg.limit_percentage - wanted) < 0.05:
                _LOGGER.info("Hager Energy API: Einspeiselimit %s %% nach %s s übernommen", wanted, delay)
                return
        _LOGGER.warning(
            "Hager Energy API: Einspeiselimit %s %% wurde angenommen, ist aber nach %s s noch nicht in der "
            "PV-Konfiguration angekommen (aktuell: %s). Ändern darf das Einspeiselimit nur ein Installateur-Zugang "
            "mit Schreibrecht; ggf. setzt die Anlage den Wert verzögert um.",
            wanted, VERIFY_DELAYS[-1], cfg.limit_percentage if cfg else "unbekannt",
        )
