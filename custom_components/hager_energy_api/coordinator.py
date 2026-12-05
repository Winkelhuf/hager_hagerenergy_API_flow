"""Coordinators der Hager Energy API – getrennte Takte je Datenart.

| Coordinator | Takt   | Inhalt                                                        |
|-------------|--------|---------------------------------------------------------------|
| live        | 30 s   | Energieflüsse der Anlage                                      |
| devices     | 30 s   | Messwerte aller Geräte (Geräteliste alle 6 h)                 |
| emobility   | 60 s   | Ladestationen: Status, Ladevorgänge (5 min), OCPP (1 h)       |
| emergency   | 5 min  | Notstrom-Einstellungen und -Status                            |
| energy      | 15 min | Energie heute + Gesamtzähler                                  |
| forecast    | 15 min | AI360-Verbrauchsprognose                                      |
| hourly      | 1 h    | PV-Prognose, Strompreise, PV-Konfiguration, Stammdaten, Monat/Jahr |

Jede Teilabfrage ist abgesichert: Scheitert eine, behalten die anderen ihre Werte.
"""
from __future__ import annotations

from collections.abc import Awaitable, Callable
from dataclasses import dataclass, field, replace
from datetime import timedelta
import logging
import time
from typing import Any, Generic, TypeVar

from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant
from homeassistant.exceptions import ConfigEntryAuthFailed
from homeassistant.helpers.update_coordinator import DataUpdateCoordinator, UpdateFailed
from homeassistant.util import dt as dt_util

from .api import HagerEnergyApi
from .const import (
    DEVICE_LIST_REFRESH,
    DOMAIN,
    EMERGENCY_INTERVAL,
    EMOBILITY_INTERVAL,
    ENERGY_INTERVAL,
    FAST_MAX_ERROR,
    FORECAST_INTERVAL,
    HOURLY_INTERVAL,
    LIVE_INTERVAL,
    PV_FORECAST_DAYS,
    SLOW_MAX_ERROR,
)
from .errors import HagerApiAuthError, HagerApiError, HagerApiNotFoundError, HagerApiRateLimitError
from .parse import (
    ApiDevice,
    ChargingSession,
    ChargingStation,
    DayPrices,
    EmergencyDevice,
    InstallationInfo,
    LiveFlows,
    OcppInfo,
    PvConfig,
    Slot,
    StationStatus,
    as_object,
    latest_session,
    parse_charging_stations,
    parse_devices,
    parse_emergency,
    parse_energy_totals,
    parse_forecast,
    parse_installation,
    parse_live,
    parse_measurements,
    parse_ocpp,
    parse_prices,
    parse_pv_config,
    parse_station_status,
)

_LOGGER = logging.getLogger(__name__)

T = TypeVar("T")
_MISSING = object()


class _ApiCoordinator(DataUpdateCoordinator[T], Generic[T]):
    """Gemeinsame Fehlerbehandlung für alle Coordinators."""

    def __init__(
        self,
        hass: HomeAssistant,
        entry: ConfigEntry,
        api: HagerEnergyApi,
        installation_id: int,
        name: str,
        interval: timedelta,
        max_error: timedelta,
    ) -> None:
        super().__init__(
            hass, _LOGGER, config_entry=entry, name=f"{DOMAIN}_{installation_id}_{name}", update_interval=interval
        )
        self.api = api
        self.installation_id = installation_id
        self._max_error = max_error.total_seconds()
        self._first_error_at: float | None = None
        # Letzter Fehler je Teilabfrage (Protokoll, Diagnose, Attribut api_error)
        self.part_errors: dict[str, str] = {}

    @property
    def tz(self) -> str:
        return self.hass.config.time_zone

    async def _fetch(self) -> T:
        raise NotImplementedError

    # --------------------------------------------------------------- Teilabfragen

    def _set_part_error(self, name: str, error: str | None, quiet: bool = False) -> None:
        old = self.part_errors.get(name)
        if error is None:
            if old is not None:
                _LOGGER.info("Hager Energy API: %s wieder in Ordnung", name)
                self.part_errors.pop(name, None)
            return
        if old != error:  # nur bei neuem/geändertem Fehler melden
            _LOGGER.log(
                logging.DEBUG if quiet else logging.WARNING, "Hager Energy API: %s fehlgeschlagen: %s", name, error
            )
        self.part_errors[name] = error

    async def _part(
        self,
        name: str,
        call: Callable[[], Awaitable[Any]],
        parse: Callable[[Any], Any],
        previous: Any,
        empty: Any = None,
        quiet: bool = False,
    ) -> tuple[Any, bool]:
        """Eine Teilabfrage: (Ergebnis, Erfolg). 404 = keine Daten (kein Fehler).

        quiet: Fehler nur im Debug-Log – für Daten, die die API oft noch nicht hat
        (Preise von morgen vor der Auktion, Ladevorgänge „coming soon“)."""
        try:
            value = parse(await call())
        except HagerApiAuthError:
            raise
        except HagerApiNotFoundError:
            self._set_part_error(name, None)
            return empty, True
        except HagerApiError as err:
            self._set_part_error(name, str(err), quiet)
            return (empty if quiet else previous), False
        except Exception as err:  # noqa: BLE001 – unerwartetes Format darf nichts lahmlegen
            _LOGGER.debug("Hager Energy API: %s nicht auswertbar", name, exc_info=True)
            self._set_part_error(name, f"{type(err).__name__}: {err}")
            return previous, False
        self._set_part_error(name, None)
        return value, True

    # ------------------------------------------------------------------ Ablauf

    async def _async_update_data(self) -> T:
        try:
            try:
                data = await self._fetch()
            except (HagerApiError, ConfigEntryAuthFailed):
                raise
            except Exception as err:  # noqa: BLE001
                _LOGGER.debug("%s: Antwort nicht auswertbar", self.name, exc_info=True)
                raise HagerApiError(f"Antwort nicht auswertbar: {type(err).__name__}: {err}") from err
        except HagerApiAuthError as err:
            raise ConfigEntryAuthFailed(f"Hager Energy API: {err}") from err
        except HagerApiError as err:
            now = time.monotonic()
            if self._first_error_at is None:
                self._first_error_at = now
            if self.data is not None and (now - self._first_error_at) < self._max_error:
                level = logging.INFO if isinstance(err, HagerApiRateLimitError) else logging.DEBUG
                _LOGGER.log(level, "%s: Lesefehler, behalte letzten Stand: %s", self.name, err)
                return self.data
            raise UpdateFailed(f"Hager Energy API: {err}") from err
        self._first_error_at = None
        return data


# ======================================================================== live


class LiveCoordinator(_ApiCoordinator[LiveFlows]):
    def __init__(self, hass: HomeAssistant, entry: ConfigEntry, api: HagerEnergyApi, inst: int) -> None:
        super().__init__(hass, entry, api, inst, "live", LIVE_INTERVAL, FAST_MAX_ERROR)

    async def _fetch(self) -> LiveFlows:
        return parse_live(await self.api.async_get_current_energy(self.installation_id, self.tz))


# ===================================================================== devices


class DeviceCoordinator(_ApiCoordinator[dict[str, dict[str, Any]]]):
    """Geräteliste (alle 6 h) und Messwerte je Gerät (alle 30 s)."""

    def __init__(self, hass: HomeAssistant, entry: ConfigEntry, api: HagerEnergyApi, inst: int) -> None:
        super().__init__(hass, entry, api, inst, "devices", LIVE_INTERVAL, FAST_MAX_ERROR)
        self.devices: list[ApiDevice] = []
        self.raw_devices: list[dict[str, Any]] = []
        self._loaded_at: float | None = None
        # Geräte, für die /measurements dauerhaft nicht existiert (404) -> nicht mehr abfragen
        self.no_measurements: set[str] = set()

    def device(self, device_id: str) -> ApiDevice | None:
        return next((d for d in self.devices if d.id == device_id), None)

    async def _load_devices(self) -> None:
        now = time.monotonic()
        if self._loaded_at is not None and now - self._loaded_at < DEVICE_LIST_REFRESH.total_seconds():
            return
        try:
            raw = await self.api.async_get_devices(self.installation_id, self.tz)
        except HagerApiNotFoundError:
            raw = []
        except HagerApiError as err:
            if not self.devices:
                raise
            self._set_part_error("device_list", str(err))
            return
        self._set_part_error("device_list", None)
        self.raw_devices = raw
        self.devices = parse_devices(raw)
        self._loaded_at = now

    async def _fetch(self) -> dict[str, dict[str, Any]]:
        await self._load_devices()
        previous = self.data or {}
        result: dict[str, dict[str, Any]] = {}
        ok: list[bool] = []
        for dev in self.devices:
            if dev.id in self.no_measurements:
                continue
            values, success = await self._part(
                f"measurements {dev.type} {dev.id}",
                lambda dev=dev: self.api.async_get_device_measurements(self.installation_id, dev.type, dev.id, self.tz),
                lambda raw, dev=dev: parse_measurements(dev.type, raw),
                previous.get(dev.id),
                _MISSING,
            )
            if values is _MISSING:
                self.no_measurements.add(dev.id)
                continue
            ok.append(success)
            if values is not None:
                result[dev.id] = values
        if ok and not any(ok):
            raise HagerApiError("keine Gerätemesswerte lesbar: " + "; ".join(self.part_errors.values()))
        return result


# =================================================================== emobility


@dataclass(slots=True)
class EmobilityData:
    stations: list[ChargingStation] = field(default_factory=list)
    status: dict[int, StationStatus] = field(default_factory=dict)
    session: dict[int, ChargingSession | None] = field(default_factory=dict)
    ocpp: dict[int, OcppInfo] = field(default_factory=dict)


class EmobilityCoordinator(_ApiCoordinator[EmobilityData]):
    """Ladestationen. Laut Hager „coming soon“ – fehlt der Endpunkt, entstehen keine Entitäten."""

    SESSION_EVERY = 300.0
    OCPP_EVERY = 3600.0

    def __init__(self, hass: HomeAssistant, entry: ConfigEntry, api: HagerEnergyApi, inst: int) -> None:
        super().__init__(hass, entry, api, inst, "emobility", EMOBILITY_INTERVAL, SLOW_MAX_ERROR)
        self.supported = True
        self._stations_at: float | None = None
        self._sessions_at: float | None = None
        self._ocpp_at: float | None = None

    def station(self, station_id: int) -> ChargingStation | None:
        prev = self.data or EmobilityData()
        return next((s for s in prev.stations if s.id == station_id), None)

    async def _fetch(self) -> EmobilityData:
        prev = self.data or EmobilityData()
        now = time.monotonic()
        result = EmobilityData(stations=prev.stations, status={}, session=dict(prev.session), ocpp=dict(prev.ocpp))
        inst = self.installation_id

        if self._stations_at is None or now - self._stations_at > DEVICE_LIST_REFRESH.total_seconds():
            stations, ok = await self._part(
                "charging_stations",
                lambda: self.api.async_get_charging_stations(inst),
                parse_charging_stations,
                prev.stations,
                _MISSING,
            )
            if stations is _MISSING:
                self.supported = False
                self._stations_at = now  # erst nach DEVICE_LIST_REFRESH erneut versuchen
                return EmobilityData()
            self.supported = True
            if ok:
                self._stations_at = now
            result.stations = stations or []

        for station in result.stations:
            status, _ = await self._part(
                f"charging_station_status {station.id}",
                lambda sid=station.id: self.api.async_get_charging_station_status(inst, sid),
                parse_station_status,
                prev.status.get(station.id),
            )
            if status is not None:
                result.status[station.id] = status

        if result.stations and (self._sessions_at is None or now - self._sessions_at > self.SESSION_EVERY):
            start = (dt_util.now() - timedelta(days=30)).replace(microsecond=0).isoformat()
            for station in result.stations:
                session, ok = await self._part(
                    f"charging_sessions {station.id}",
                    lambda sid=station.id: self.api.async_get_charging_sessions(
                        inst, cs_id=sid, start=start, tz=self.tz, max_items=100
                    ),
                    latest_session,
                    prev.session.get(station.id),
                    None,
                    quiet=True,
                )
                result.session[station.id] = session
            self._sessions_at = now

        if result.stations and (self._ocpp_at is None or now - self._ocpp_at > self.OCPP_EVERY):
            for station in result.stations:
                if station.mode != "standalone":
                    continue  # OCPP gibt es laut API nur für Wallboxen ohne Energiemanager
                info, _ = await self._part(
                    f"ocpp_connection {station.id}",
                    lambda sid=station.id: self.api.async_get_ocpp_connection(inst, sid),
                    parse_ocpp,
                    prev.ocpp.get(station.id),
                )
                if info is not None:
                    result.ocpp[station.id] = info
                else:
                    result.ocpp.pop(station.id, None)
            self._ocpp_at = now
        return result

    def schedule_session_refresh(self) -> None:
        """Nach Start/Stopp den Ladevorgang beim nächsten Abruf neu lesen."""
        self._sessions_at = None


# =================================================================== emergency


class EmergencyCoordinator(_ApiCoordinator[list[EmergencyDevice]]):
    def __init__(self, hass: HomeAssistant, entry: ConfigEntry, api: HagerEnergyApi, inst: int) -> None:
        super().__init__(hass, entry, api, inst, "emergency", EMERGENCY_INTERVAL, SLOW_MAX_ERROR)
        self.supported = True

    async def _fetch(self) -> list[EmergencyDevice]:
        try:
            raw = await self.api.async_get_emergency_power_settings(self.installation_id)
        except HagerApiNotFoundError:
            self.supported = False
            return []
        self.supported = True
        return parse_emergency(raw)


# ====================================================================== energy


@dataclass(slots=True)
class EnergyData:
    today: dict[str, int | None] = field(default_factory=dict)
    total: dict[str, int | None] = field(default_factory=dict)


class EnergyCoordinator(_ApiCoordinator[EnergyData]):
    def __init__(self, hass: HomeAssistant, entry: ConfigEntry, api: HagerEnergyApi, inst: int) -> None:
        super().__init__(hass, entry, api, inst, "energy", ENERGY_INTERVAL, SLOW_MAX_ERROR)

    async def _fetch(self) -> EnergyData:
        prev = self.data or EnergyData()
        inst, tz = self.installation_id, self.tz
        today = dt_util.now().date().isoformat()
        result = EnergyData()
        result.today, ok1 = await self._part(
            "energy_today",
            lambda: self.api.async_get_energy(inst, "daily", today, tz),
            parse_energy_totals,
            prev.today,
            {},
        )
        result.total, ok2 = await self._part(
            "energy_total", lambda: self.api.async_get_energy(inst, "total", None, tz), parse_energy_totals, prev.total, {}
        )
        if not (ok1 or ok2):
            raise HagerApiError("; ".join(self.part_errors.values()))
        return result


# ==================================================================== forecast


class ForecastCoordinator(_ApiCoordinator[list[Slot]]):
    """AI360-Verbrauchsprognose für heute. Ohne AI360 liefert die API 404."""

    def __init__(self, hass: HomeAssistant, entry: ConfigEntry, api: HagerEnergyApi, inst: int) -> None:
        super().__init__(hass, entry, api, inst, "forecast", FORECAST_INTERVAL, SLOW_MAX_ERROR)
        self.supported = True
        self.meta: dict[str, Any] = {}

    async def _fetch(self) -> list[Slot]:
        try:
            raw = await self.api.async_get_consumption_forecast(self.installation_id, self.tz)
        except HagerApiNotFoundError:
            self.supported = False
            return []
        self.supported = True
        obj = as_object(raw)
        self.meta = {"day": obj.get("day"), "resolution": obj.get("resolution")}
        return parse_forecast(obj, "consumption")


# ====================================================================== hourly


@dataclass(slots=True)
class HourlyData:
    installation: InstallationInfo | None = None
    prices_today: DayPrices = field(default_factory=lambda: DayPrices(None, None, []))
    prices_tomorrow: DayPrices = field(default_factory=lambda: DayPrices(None, None, []))
    pv_forecast: list[list[Slot]] = field(default_factory=list)  # Index 0 = heute
    pv_config: PvConfig | None = None
    energy_month: dict[str, int | None] = field(default_factory=dict)
    energy_year: dict[str, int | None] = field(default_factory=dict)


class HourlyCoordinator(_ApiCoordinator[HourlyData]):
    def __init__(self, hass: HomeAssistant, entry: ConfigEntry, api: HagerEnergyApi, inst: int) -> None:
        super().__init__(hass, entry, api, inst, "hourly", HOURLY_INTERVAL, SLOW_MAX_ERROR)

    async def _fetch(self) -> HourlyData:
        now = dt_util.now()
        days = [(now.date() + timedelta(days=i)).isoformat() for i in range(PV_FORECAST_DAYS)]
        inst, tz = self.installation_id, self.tz
        prev = self.data or HourlyData()
        empty_prices = DayPrices(None, None, [])
        ok: list[bool] = []
        r = HourlyData()

        r.installation, s = await self._part(
            "installation", lambda: self.api.async_get_installation(inst, tz), parse_installation, prev.installation
        )
        ok.append(s)
        r.prices_today, s = await self._part(
            "prices_today", lambda: self.api.async_get_prices(inst, days[0], tz), parse_prices, prev.prices_today,
            empty_prices,
        )
        ok.append(s)
        r.prices_tomorrow, s = await self._part(
            "prices_tomorrow", lambda: self.api.async_get_prices(inst, days[1], tz), parse_prices,
            prev.prices_tomorrow, empty_prices, quiet=True,
        )
        ok.append(s)
        for idx, day in enumerate(days):
            previous = prev.pv_forecast[idx] if len(prev.pv_forecast) > idx else []
            slots, s = await self._part(
                f"pv_forecast_{idx}",
                lambda day=day: self.api.async_get_production_forecast(inst, day, tz),
                lambda raw: parse_forecast(raw, "pvProduction"),
                previous,
                [],
            )
            r.pv_forecast.append(slots)
            ok.append(s)
        r.pv_config, s = await self._part(
            "pv_configuration", lambda: self.api.async_get_pv_configuration(inst), parse_pv_config, prev.pv_config
        )
        ok.append(s)
        r.energy_month, s = await self._part(
            "energy_month",
            lambda: self.api.async_get_energy(inst, "monthly", now.strftime("%Y-%m"), tz),
            parse_energy_totals,
            prev.energy_month,
            {},
        )
        ok.append(s)
        r.energy_year, s = await self._part(
            "energy_year",
            lambda: self.api.async_get_energy(inst, "yearly", now.strftime("%Y"), tz),
            parse_energy_totals,
            prev.energy_year,
            {},
        )
        ok.append(s)
        if not any(ok):
            raise HagerApiError("alle stündlichen Abfragen fehlgeschlagen: " + "; ".join(self.part_errors.values()))
        return r

    async def async_refresh_pv_config(self) -> PvConfig | None:
        """Nur die PV-Konfiguration neu lesen (z. B. nach dem Setzen des Einspeiselimits)."""
        cfg, ok = await self._part(
            "pv_configuration",
            lambda: self.api.async_get_pv_configuration(self.installation_id),
            parse_pv_config,
            self.data.pv_config if self.data else None,
        )
        if ok and self.data is not None:
            self.async_set_updated_data(replace(self.data, pv_config=cfg))
        return cfg


# ===================================================================== runtime


@dataclass(slots=True)
class HagerEnergyRuntime:
    """Alles zu einer Anlage, abgelegt in entry.runtime_data."""

    api: HagerEnergyApi
    installation_id: int
    live: LiveCoordinator
    devices: DeviceCoordinator
    emobility: EmobilityCoordinator
    emergency: EmergencyCoordinator
    energy: EnergyCoordinator
    forecast: ForecastCoordinator
    hourly: HourlyCoordinator
    title: str = ""
    brand: str | None = None

    @property
    def coordinators(self) -> tuple[_ApiCoordinator[Any], ...]:
        return (self.live, self.devices, self.emobility, self.emergency, self.energy, self.forecast, self.hourly)
