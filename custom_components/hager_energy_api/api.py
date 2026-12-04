"""Asynchroner Client für die Hager Energy API (Client-Credentials-Flow), alle Endpunkte von v1.

Doku: https://developer.hagerenergy.com – Base-URL und Token-URL sind fest auf das
Produktivsystem gesetzt. Client-Secret und Access-Token werden nie geloggt.
"""
from __future__ import annotations

import asyncio
import json
import logging
import re
import time
from typing import Any
from urllib.parse import quote

from aiohttp import ClientError, ClientSession, ClientTimeout

from .const import API_BASE_URL, DEVICE_TYPES, REQUEST_TIMEOUT, TOKEN_REFRESH_MARGIN, TOKEN_URL
from .errors import (
    HagerApiAuthError,
    HagerApiConnectionError,
    HagerApiError,
    HagerApiNotFoundError,
    HagerApiRateLimitError,
)

_LOGGER = logging.getLogger(__name__)

_MAX_PAGES = 20  # Schutz vor Endlosschleifen bei der Pagination
_MAX_DIAG_BODY = 20000  # so viele Zeichen je Antwort für die Diagnose aufheben


def _short(text: str, limit: int = 200) -> str:
    """Fehlertexte gekürzt und einzeilig fürs Protokoll."""
    return " ".join((text or "").split())[:limit]


class HagerEnergyApi:
    """Zugriff auf https://api.hagerenergy.com/v1 mit eigenem Self-Service-Client."""

    def __init__(self, session: ClientSession, client_id: str, client_secret: str) -> None:
        self._session = session
        self._client_id = client_id.strip()
        self._client_secret = client_secret.strip()
        self._token: str | None = None
        self._token_expires = 0.0
        self._lock = asyncio.Lock()
        self._timeout = ClientTimeout(total=REQUEST_TIMEOUT)
        # Letzte Antwort je Endpunkt (nur für die Diagnose-Datei, nur im Arbeitsspeicher)
        self.last_responses: dict[str, dict[str, Any]] = {}

    def __repr__(self) -> str:  # niemals Secret/Token in Tracebacks oder Debug-Ausgaben
        return f"HagerEnergyApi(client_id={self._client_id!r})"

    # ------------------------------------------------------------------ token

    async def _access_token(self, force: bool = False) -> str:
        async with self._lock:
            if not force and self._token and time.monotonic() < self._token_expires:
                return self._token
            data = {
                "grant_type": "client_credentials",
                "client_id": self._client_id,
                "client_secret": self._client_secret,
            }
            try:
                async with self._session.post(
                    TOKEN_URL, data=data, timeout=self._timeout, headers={"Accept": "application/json"}
                ) as resp:
                    if resp.status in (400, 401, 403):
                        # Keycloak: invalid_client / unauthorized_client – Text enthält kein Secret
                        body = await resp.text()
                        raise HagerApiAuthError(f"Token abgelehnt (HTTP {resp.status}): {_short(body)}")
                    if resp.status >= 400:
                        raise HagerApiConnectionError(f"Token-Server antwortet mit HTTP {resp.status}")
                    answer = await resp.json(content_type=None)
            except (ClientError, asyncio.TimeoutError, ValueError) as err:
                raise HagerApiConnectionError(f"Token-Server nicht erreichbar: {type(err).__name__}") from err

            token = answer.get("access_token") if isinstance(answer, dict) else None
            if not token:
                raise HagerApiAuthError("Antwort des Token-Servers enthält kein access_token")
            lifetime = float(answer.get("expires_in") or 300)
            self._token = token
            self._token_expires = time.monotonic() + max(lifetime - TOKEN_REFRESH_MARGIN.total_seconds(), 10)
            return token

    async def async_validate(self) -> None:
        """Prüft Client-ID/Secret (holt ein frisches Token)."""
        await self._access_token(force=True)

    # ---------------------------------------------------------------- request

    async def _request(
        self,
        method: str,
        path: str,
        *,
        params: dict[str, Any] | None = None,
        payload: dict[str, Any] | None = None,
        _retry: bool = True,
    ) -> dict[str, Any]:
        """Führt eine Anfrage aus und liefert den kompletten JSend-Body."""
        if not path.startswith("/v1/"):
            raise HagerApiError(f"Ungültiger Pfad: {path}")
        token = await self._access_token()
        headers = {"Authorization": f"Bearer {token}", "Accept": "application/json"}
        url = f"{API_BASE_URL}{path}"
        try:
            async with self._session.request(
                method, url, params=params, json=payload, headers=headers, timeout=self._timeout
            ) as resp:
                status = resp.status
                text = await resp.text()
                retry_after = resp.headers.get("Retry-After")
                if resp.headers.get("Sunset"):
                    _LOGGER.warning(
                        "Hager Energy API: Endpunkt %s wird abgekündigt (Sunset: %s)", path, resp.headers["Sunset"]
                    )
        except (ClientError, asyncio.TimeoutError) as err:
            self._remember(method, path, params, None, type(err).__name__)
            raise HagerApiConnectionError(f"{method} {path}: {type(err).__name__}") from err

        self._remember(method, path, params, status, text)
        if status == 401 and _retry:
            # Token abgelaufen oder widerrufen -> einmal mit neuem Token wiederholen
            await self._access_token(force=True)
            return await self._request(method, path, params=params, payload=payload, _retry=False)
        if status in (401, 403):
            raise HagerApiAuthError(f"{method} {path}: Zugriff verweigert (HTTP {status})")
        if status == 404:
            raise HagerApiNotFoundError(f"{method} {path}: nicht gefunden")
        if status == 429:
            try:
                wait = float(retry_after) if retry_after else None
            except ValueError:
                wait = None
            raise HagerApiRateLimitError(f"{method} {path}: zu viele Anfragen (HTTP 429)", wait)
        if status >= 500:
            raise HagerApiConnectionError(f"{method} {path}: Serverfehler HTTP {status}")
        if status >= 400:
            raise HagerApiError(f"{method} {path}: HTTP {status}: {_short(text)}")
        if status in (202, 204) or not text.strip():
            return {"status": "success", "data": None}

        try:
            body = json.loads(text)
        except ValueError as err:
            raise HagerApiError(f"{method} {path}: keine gültige JSON-Antwort") from err
        if not isinstance(body, dict):
            raise HagerApiError(f"{method} {path}: unerwartetes Antwortformat")
        if body.get("status") in ("fail", "error"):
            raise HagerApiError(
                f"{method} {path}: {body.get('status')} {body.get('code', '')}: {_short(str(body.get('message', '')))}"
            )
        return body

    def _remember(
        self, method: str, path: str, params: dict[str, Any] | None, status: int | None, text: str
    ) -> None:
        self.last_responses[f"{method} {path}"] = {
            "time": time.strftime("%Y-%m-%dT%H:%M:%S%z"),
            "params": params,
            "status": status,
            "body": (text or "")[:_MAX_DIAG_BODY],
        }

    async def _get_data(self, path: str, params: dict[str, Any] | None = None) -> Any:
        return (await self._request("GET", path, params=params)).get("data")

    # -------------------------------------------------------------- endpoints

    @staticmethod
    def _inst(installation_id: int) -> str:
        return f"/v1/installations/{int(installation_id)}"

    async def _get_all_pages(
        self, path: str, params: dict[str, Any] | None = None, max_items: int | None = None
    ) -> list[dict[str, Any]]:
        result: list[dict[str, Any]] = []
        page_size = min(100, max_items) if max_items else 100
        for page in range(1, _MAX_PAGES + 1):
            if max_items and len(result) >= max_items:
                break
            body = await self._request("GET", path, params={**(params or {}), "pageSize": page_size, "page": page})
            items = body.get("data") or []
            if not isinstance(items, list):
                break
            result.extend(i for i in items if isinstance(i, dict))
            links = (body.get("metadata") or {}).get("links") or {}
            if not items or not links.get("next") or links.get("next") == links.get("self"):
                break
        return result

    # Anlagen
    async def async_get_installations(self) -> list[dict[str, Any]]:
        return [i for i in await self._get_all_pages("/v1/installations") if i.get("id") is not None]

    async def async_get_installation(self, inst: int, tz: str | None = None) -> Any:
        return await self._get_data(self._inst(inst), _tz(tz))

    async def async_get_pv_configuration(self, inst: int) -> Any:
        return await self._get_data(f"{self._inst(inst)}/pv-configuration")

    async def async_get_emergency_power_settings(self, inst: int) -> Any:
        return await self._get_data(f"{self._inst(inst)}/emergency-power-settings")

    # Energie
    async def async_get_current_energy(self, inst: int, tz: str | None = None) -> Any:
        return await self._get_data(f"{self._inst(inst)}/energy/current", _tz(tz))

    async def async_get_energy(
        self, inst: int, period: str, value: str | None = None, tz: str | None = None, resolution: str | None = None
    ) -> Any:
        """period: daily (YYYY-MM-DD), weekly (YYYY-Www), monthly (YYYY-MM), yearly (YYYY), total."""
        if period not in ("daily", "weekly", "monthly", "yearly", "total"):
            raise HagerApiError(f"Unbekannter Zeitraum: {period}")
        path = f"{self._inst(inst)}/energy/{period}"
        if period != "total":
            if not value or not _SAFE_SEGMENT.fullmatch(value):
                raise HagerApiError(f"Ungültiger Zeitraum-Wert: {value!r}")
            path += f"/{value}"
        params = _tz(tz) or {}
        if resolution:
            params["resolution"] = resolution
        return await self._get_data(path, params or None)

    async def async_get_prices(self, inst: int, day: str, tz: str | None = None) -> Any:
        return await self._get_data(f"{self._inst(inst)}/prices/{_day(day)}", _tz(tz))

    async def async_get_production_forecast(self, inst: int, day: str, tz: str | None = None) -> Any:
        return await self._get_data(f"{self._inst(inst)}/forecast/production/{_day(day)}", _tz(tz))

    async def async_get_consumption_forecast(self, inst: int, tz: str | None = None) -> Any:
        return await self._get_data(f"{self._inst(inst)}/forecast/consumption", _tz(tz))

    async def async_set_grid_feed_in_limit(self, inst: int, limit: dict[str, Any]) -> None:
        """PUT /grid/feed-in – die API antwortet mit 202 (Befehl angenommen)."""
        await self._request("PUT", f"{self._inst(inst)}/grid/feed-in", payload=limit)

    # Geräte
    async def async_get_devices(self, inst: int, tz: str | None = None) -> list[dict[str, Any]]:
        data = await self._get_data(f"{self._inst(inst)}/devices", _tz(tz))
        return [d for d in data if isinstance(d, dict)] if isinstance(data, list) else []

    def _device_path(self, inst: int, device_type: str, device_id: str) -> str:
        if device_type not in DEVICE_TYPES:
            raise HagerApiError(f"Unbekannter Gerätetyp: {device_type}")
        return f"{self._inst(inst)}/devices/{device_type}/{quote(str(device_id), safe='')}"

    async def async_get_device(self, inst: int, device_type: str, device_id: str, tz: str | None = None) -> Any:
        return await self._get_data(self._device_path(inst, device_type, device_id), _tz(tz))

    async def async_get_device_measurements(
        self, inst: int, device_type: str, device_id: str, tz: str | None = None
    ) -> Any:
        return await self._get_data(f"{self._device_path(inst, device_type, device_id)}/measurements", _tz(tz))

    async def async_get_device_measurements_history(
        self, inst: int, device_type: str, device_id: str, start: str | None, end: str | None, tz: str | None = None
    ) -> Any:
        params = _tz(tz) or {}
        if start:
            params["from"] = start
        if end:
            params["to"] = end
        return await self._get_data(
            f"{self._device_path(inst, device_type, device_id)}/measurements/history", params or None
        )

    # E-Mobility (laut Hager noch „coming soon“) und Hager EVCS
    def _cs_path(self, inst: int, cs_id: Any) -> str:
        return f"{self._inst(inst)}/charging-stations/{int(cs_id)}"

    async def async_get_charging_stations(self, inst: int) -> list[dict[str, Any]]:
        data = await self._get_data(f"{self._inst(inst)}/charging-stations")
        return [d for d in data if isinstance(d, dict)] if isinstance(data, list) else []

    async def async_get_charging_station(self, inst: int, cs_id: Any) -> Any:
        return await self._get_data(self._cs_path(inst, cs_id))

    async def async_get_charging_station_status(self, inst: int, cs_id: Any) -> Any:
        return await self._get_data(f"{self._cs_path(inst, cs_id)}/status")

    async def async_start_charging(self, inst: int, cs_id: Any, connector_id: Any) -> None:
        await self._request("POST", f"{self._cs_path(inst, cs_id)}/{int(connector_id)}/operators/start")

    async def async_stop_charging(self, inst: int, cs_id: Any, connector_id: Any) -> None:
        await self._request("POST", f"{self._cs_path(inst, cs_id)}/{int(connector_id)}/operators/stop")

    async def async_get_charging_sessions(
        self,
        inst: int,
        cs_id: Any | None = None,
        status: str | None = None,
        start: str | None = None,
        end: str | None = None,
        tz: str | None = None,
        max_items: int = 100,
    ) -> list[dict[str, Any]]:
        params: dict[str, Any] = _tz(tz) or {}
        if cs_id is not None:
            params["chargingStationId"] = int(cs_id)
        if status:
            params["status"] = status.upper()
        if start:
            params["from"] = start
        if end:
            params["to"] = end
        items = await self._get_all_pages(f"{self._inst(inst)}/charging-sessions", params, max_items)
        return items[:max_items]

    async def async_get_charging_session(self, inst: int, session_id: Any, tz: str | None = None) -> Any:
        return await self._get_data(f"{self._inst(inst)}/charging-sessions/{int(session_id)}", _tz(tz))

    async def async_get_ocpp_connection(self, inst: int, cs_id: Any) -> Any:
        return await self._get_data(f"{self._cs_path(inst, cs_id)}/ocpp-connection")

    async def async_set_ocpp_connection(self, inst: int, cs_id: Any, params: dict[str, Any]) -> None:
        await self._request("POST", f"{self._cs_path(inst, cs_id)}/ocpp-connection", payload=params)

    async def async_delete_ocpp_connection(self, inst: int, cs_id: Any) -> None:
        await self._request("DELETE", f"{self._cs_path(inst, cs_id)}/ocpp-connection")


_SAFE_SEGMENT = re.compile(r"[0-9]{4}(-[0-9]{2}(-[0-9]{2})?|-W[0-9]{2})?")


def _day(day: str) -> str:
    if not re.fullmatch(r"[0-9]{4}-[0-9]{2}-[0-9]{2}", day or ""):
        raise HagerApiError(f"Ungültiges Datum: {day!r}")
    return day


def _tz(tz: str | None) -> dict[str, str] | None:
    return {"timezone": tz} if tz else None
