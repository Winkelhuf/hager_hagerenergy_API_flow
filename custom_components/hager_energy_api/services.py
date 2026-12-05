"""Dienste der Hager Energy API.

Schreibende Dienste verlangen ``confirm: true`` – ohne ausdrückliche Bestätigung wird
nichts an die API geschickt. Lesende Dienste liefern die Rohdaten als Antwort
(z. B. für Skripte oder Entwicklerwerkzeuge → Aktionen).
"""
from __future__ import annotations

import logging
from typing import Any

import voluptuous as vol

from homeassistant.config_entries import ConfigEntryState
from homeassistant.core import HomeAssistant, ServiceCall, ServiceResponse, SupportsResponse
from homeassistant.exceptions import HomeAssistantError, ServiceValidationError
from homeassistant.helpers import config_validation as cv

from .const import (
    DEVICE_TYPES,
    DOMAIN,
    LIMIT_BASES,
    LIMIT_TYPE_NONE,
    LIMIT_TYPE_PERCENTAGE,
    OCPP_AUTH_TYPES,
    SERVICE_DELETE_OCPP,
    SERVICE_GET_CHARGING_SESSIONS,
    SERVICE_GET_DEVICE_HISTORY,
    SERVICE_GET_ENERGY_HISTORY,
    SERVICE_SET_FEED_IN_LIMIT,
    SERVICE_SET_OCPP,
    SERVICE_START_CHARGING,
    SERVICE_STOP_CHARGING,
)
from .coordinator import HagerEnergyRuntime
from .errors import HagerApiError

_LOGGER = logging.getLogger(__name__)

ATTR_ENTRY = "config_entry_id"
ATTR_CONFIRM = "confirm"

_BASE = {vol.Required(ATTR_ENTRY): cv.string}
_CONFIRM = {vol.Required(ATTR_CONFIRM): cv.boolean}
_STATION = {vol.Required("charging_station_id"): vol.Coerce(int)}

SCHEMAS: dict[str, vol.Schema] = {
    SERVICE_SET_FEED_IN_LIMIT: vol.Schema(
        {
            **_BASE,
            **_CONFIRM,
            vol.Required("limit_type"): vol.In([LIMIT_TYPE_PERCENTAGE, LIMIT_TYPE_NONE]),
            vol.Optional("percentage"): vol.All(vol.Coerce(float), vol.Range(min=0, max=100)),
            vol.Optional("based_on"): vol.In(LIMIT_BASES),
        }
    ),
    SERVICE_START_CHARGING: vol.Schema({**_BASE, **_CONFIRM, **_STATION, vol.Required("connector_id"): vol.Coerce(int)}),
    SERVICE_STOP_CHARGING: vol.Schema({**_BASE, **_CONFIRM, **_STATION, vol.Required("connector_id"): vol.Coerce(int)}),
    SERVICE_SET_OCPP: vol.Schema(
        {
            **_BASE,
            **_CONFIRM,
            **_STATION,
            vol.Required("uri"): vol.All(cv.string, vol.Match(r"^wss?://[^\s]+$")),
            vol.Required("authentication_type"): vol.In(OCPP_AUTH_TYPES),
            vol.Required("secure_profile"): cv.boolean,
            vol.Required("allow_local_charge"): cv.boolean,
            vol.Optional("username"): cv.string,
            vol.Optional("password"): cv.string,
        }
    ),
    SERVICE_DELETE_OCPP: vol.Schema({**_BASE, **_CONFIRM, **_STATION}),
    SERVICE_GET_ENERGY_HISTORY: vol.Schema(
        {
            **_BASE,
            vol.Required("period"): vol.In(["daily", "weekly", "monthly", "yearly", "total"]),
            vol.Optional("value"): cv.string,
            vol.Optional("resolution"): vol.In(["quarter_hourly", "hourly", "daily"]),
        }
    ),
    SERVICE_GET_DEVICE_HISTORY: vol.Schema(
        {
            **_BASE,
            vol.Required("device_type"): vol.In(sorted(DEVICE_TYPES)),
            vol.Required("device_id"): cv.string,
            vol.Optional("start"): cv.datetime,
            vol.Optional("end"): cv.datetime,
        }
    ),
    SERVICE_GET_CHARGING_SESSIONS: vol.Schema(
        {
            **_BASE,
            vol.Optional("charging_station_id"): vol.Coerce(int),
            vol.Optional("status"): vol.In(["active", "completed", "invalid", "pending", "reservation"]),
            vol.Optional("start"): cv.datetime,
            vol.Optional("end"): cv.datetime,
            vol.Optional("max_items", default=50): vol.All(vol.Coerce(int), vol.Range(min=1, max=500)),
        }
    ),
}
WRITE_SERVICES = {
    SERVICE_SET_FEED_IN_LIMIT,
    SERVICE_START_CHARGING,
    SERVICE_STOP_CHARGING,
    SERVICE_SET_OCPP,
    SERVICE_DELETE_OCPP,
}


def _runtime(hass: HomeAssistant, call: ServiceCall) -> HagerEnergyRuntime:
    entry = hass.config_entries.async_get_entry(call.data[ATTR_ENTRY])
    if entry is None or entry.domain != DOMAIN or entry.state is not ConfigEntryState.LOADED:
        raise ServiceValidationError(translation_domain=DOMAIN, translation_key="entry_not_loaded")
    return entry.runtime_data


def _iso(value: Any) -> str | None:
    return value.isoformat() if value is not None else None


async def _handle(hass: HomeAssistant, call: ServiceCall) -> ServiceResponse:
    rt = _runtime(hass, call)
    api, inst, tz = rt.api, rt.installation_id, hass.config.time_zone
    data = call.data
    if call.service in WRITE_SERVICES and data.get(ATTR_CONFIRM) is not True:
        raise ServiceValidationError(translation_domain=DOMAIN, translation_key="confirm_required")

    try:
        if call.service == SERVICE_SET_FEED_IN_LIMIT:
            if data["limit_type"] == LIMIT_TYPE_NONE:
                payload: dict[str, Any] = {"limitType": LIMIT_TYPE_NONE}
            else:
                if "percentage" not in data or "based_on" not in data:
                    raise ServiceValidationError(translation_domain=DOMAIN, translation_key="feed_in_incomplete")
                payload = {
                    "limitType": LIMIT_TYPE_PERCENTAGE,
                    "limitToPercentage": (
                        int(data["percentage"]) if float(data["percentage"]).is_integer() else round(data["percentage"], 1)
                    ),
                    "limitBasedOn": data["based_on"],
                }
            await api.async_set_grid_feed_in_limit(inst, payload)
            _LOGGER.info("Hager Energy API: Einspeiselimit gesetzt: %s", payload)
            await rt.hourly.async_request_refresh()
            return None

        if call.service in (SERVICE_START_CHARGING, SERVICE_STOP_CHARGING):
            method = api.async_start_charging if call.service == SERVICE_START_CHARGING else api.async_stop_charging
            await method(inst, data["charging_station_id"], data["connector_id"])
            _LOGGER.info("Hager Energy API: %s an Ladestation %s gesendet", call.service, data["charging_station_id"])
            rt.emobility.schedule_session_refresh()
            await rt.emobility.async_request_refresh()
            return None

        if call.service == SERVICE_SET_OCPP:
            params: dict[str, Any] = {
                "uri": data["uri"],
                "authenticationType": data["authentication_type"],
                "secureProfile": data["secure_profile"],
                "allowLocalCharge": data["allow_local_charge"],
            }
            if data["authentication_type"] == "basic":
                if not data.get("username") or not data.get("password"):
                    raise ServiceValidationError(translation_domain=DOMAIN, translation_key="ocpp_credentials_missing")
                params["basicAuthentication"] = {"username": data["username"], "password": data["password"]}
            await api.async_set_ocpp_connection(inst, data["charging_station_id"], params)
            # Passwort und Benutzername werden bewusst nicht protokolliert
            _LOGGER.info("Hager Energy API: OCPP-Verbindung für Ladestation %s gesetzt", data["charging_station_id"])
            await rt.emobility.async_request_refresh()
            return None

        if call.service == SERVICE_DELETE_OCPP:
            await api.async_delete_ocpp_connection(inst, data["charging_station_id"])
            _LOGGER.warning(
                "Hager Energy API: OCPP-Verbindung für Ladestation %s gelöscht", data["charging_station_id"]
            )
            await rt.emobility.async_request_refresh()
            return None

        if call.service == SERVICE_GET_ENERGY_HISTORY:
            # Auswahlwerte in HA sind klein geschrieben, die API erwartet quarterHourly
            resolution = {"quarter_hourly": "quarterHourly"}.get(data.get("resolution"), data.get("resolution"))
            result = await api.async_get_energy(inst, data["period"], data.get("value"), tz, resolution)
            return {"data": result}

        if call.service == SERVICE_GET_DEVICE_HISTORY:
            result = await api.async_get_device_measurements_history(
                inst, data["device_type"], data["device_id"], _iso(data.get("start")), _iso(data.get("end")), tz
            )
            return {"data": result}

        if call.service == SERVICE_GET_CHARGING_SESSIONS:
            items = await api.async_get_charging_sessions(
                inst,
                cs_id=data.get("charging_station_id"),
                status=data.get("status"),
                start=_iso(data.get("start")),
                end=_iso(data.get("end")),
                tz=tz,
                max_items=data["max_items"],
            )
            return {"data": items}
    except HagerApiError as err:
        raise HomeAssistantError(
            translation_domain=DOMAIN, translation_key="write_failed" if call.service in WRITE_SERVICES else "read_failed",
            translation_placeholders={"error": str(err)},
        ) from err
    return None


def async_register_services(hass: HomeAssistant) -> None:
    if hass.services.has_service(DOMAIN, SERVICE_SET_FEED_IN_LIMIT):
        return

    async def handler(call: ServiceCall) -> ServiceResponse:
        return await _handle(hass, call)

    for name, schema in SCHEMAS.items():
        hass.services.async_register(
            DOMAIN,
            name,
            handler,
            schema=schema,
            supports_response=SupportsResponse.NONE if name in WRITE_SERVICES else SupportsResponse.ONLY,
        )
