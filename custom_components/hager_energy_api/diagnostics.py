"""Diagnose-Download mit den letzten Rohantworten je Endpunkt (Zugangsdaten geschwärzt)."""
from __future__ import annotations

import json
import re
from typing import Any

from homeassistant.components.diagnostics import async_redact_data
from homeassistant.core import HomeAssistant

TO_REDACT = {
    "client_id",
    "client_secret",
    "access_token",
    "password",
    "username",
    "basicAuthentication",
    "email",
    "firstName",
    "lastName",
    "latitude",
    "longitude",
    "streetName",
    "streetNumber",
    "zip",
    "city",
    "owner",
}
_SECRET_IN_URI = re.compile(r"(wss?://)[^/@\s]+@")


def _redact_body(text: str) -> Any:
    """Antworttext als JSON schwärzen; Nicht-JSON gekürzt zurückgeben."""
    try:
        return async_redact_data(json.loads(text), TO_REDACT)
    except ValueError:
        return _SECRET_IN_URI.sub(r"\1**REDACTED**@", text[:2000])


async def async_get_config_entry_diagnostics(hass: HomeAssistant, entry: Any) -> dict[str, Any]:
    rt = entry.runtime_data

    def state(coordinator: Any) -> dict[str, Any]:
        return {
            "last_update_success": coordinator.last_update_success,
            "last_exception": repr(coordinator.last_exception) if coordinator.last_exception else None,
            "part_errors": dict(coordinator.part_errors),
        }

    responses = {
        key: {**{k: v for k, v in resp.items() if k != "body"}, "body": _redact_body(resp.get("body") or "")}
        for key, resp in rt.api.last_responses.items()
    }
    return {
        "entry": {"title": entry.title, "data": async_redact_data(dict(entry.data), TO_REDACT)},
        "installation_id": rt.installation_id,
        "coordinators": {c.name: state(c) for c in rt.coordinators},
        "supported": {
            "emobility": rt.emobility.supported,
            "emergency": rt.emergency.supported,
            "consumption_forecast": rt.forecast.supported,
        },
        "devices": [
            {
                "id": d.id,
                "type": d.type,
                "product": d.product,
                "serial": d.serial,
                "status": d.status,
                "pairing_state": d.pairing_state,
                "details": d.details,
                "measurement_keys": sorted((rt.devices.data or {}).get(d.id, {}).keys()),
            }
            for d in rt.devices.devices
        ],
        "devices_without_measurements": sorted(rt.devices.no_measurements),
        "live_charging_station_ids": sorted(rt.live.data.charging_stations) if rt.live.data else None,
        "live_meter_ids": sorted(rt.live.data.meters) if rt.live.data else None,
        "last_responses": responses,
    }
