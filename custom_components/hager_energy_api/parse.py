"""Reine Auswertungslogik für Antworten der Hager Energy API.

Bewusst ohne Abhängigkeit zu Home Assistant oder aiohttp, damit sie einfach testbar ist.
Feldnamen laut OpenAPI-Spezifikation v1.0.0 (https://developer.hagerenergy.com/openapi.yml).
"""
from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime
from typing import Any

from .const import CONSUMPTION_METER_TYPES, LIMIT_TYPE_NONE


def parse_time(value: Any) -> datetime | None:
    """ISO-8601-Zeitstempel (auch mit 'Z') in ein zeitzonenbehaftetes datetime."""
    if not isinstance(value, str) or not value:
        return None
    try:
        parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
    except ValueError:
        return None
    return parsed if parsed.tzinfo else None


def _int(value: Any) -> int | None:
    if isinstance(value, bool) or value is None:
        return None
    try:
        return int(value)
    except (TypeError, ValueError):
        return None


def _float(value: Any) -> float | None:
    if isinstance(value, bool) or value is None:
        return None
    try:
        return float(value)
    except (TypeError, ValueError):
        return None


# --------------------------------------------------------------------------- live


@dataclass(slots=True)
class LiveFlows:
    """Aktuelle Energieflüsse der Anlage (GET /energy/current), alles in W bzw. %."""

    time: datetime | None
    pv_production: int | None
    grid_power: int | None  # >0 Bezug, <0 Einspeisung
    direct_consumption: int | None
    consumption: int | None
    battery_charge_power: int | None  # >0 laden, <0 entladen
    battery_soc: int | None
    external_production: int | None
    production: int | None
    charging_stations: dict[str, dict[str, int | None]] = field(default_factory=dict)
    meters: dict[str, dict[str, Any]] = field(default_factory=dict)

    @property
    def grid_import(self) -> int | None:
        return None if self.grid_power is None else max(self.grid_power, 0)

    @property
    def grid_export(self) -> int | None:
        return None if self.grid_power is None else max(-self.grid_power, 0)

    @property
    def battery_charge(self) -> int | None:
        return None if self.battery_charge_power is None else max(self.battery_charge_power, 0)

    @property
    def battery_discharge(self) -> int | None:
        return None if self.battery_charge_power is None else max(-self.battery_charge_power, 0)

    @property
    def house_consumption(self) -> int | None:
        """Hausverbrauch laut API-Doku: Gesamtverbrauch − Ladestationen − Verbrauchszähler."""
        if self.consumption is None:
            return None
        stations = sum(max(s.get("power") or 0, 0) for s in self.charging_stations.values())
        meters = sum(
            max(m.get("power") or 0, 0)
            for m in self.meters.values()
            if m.get("meter_type") in CONSUMPTION_METER_TYPES
        )
        return max(self.consumption - stations - meters, 0)


def parse_live(data: Any) -> LiveFlows:
    data = as_object(data)
    stations: dict[str, dict[str, int | None]] = {}
    for item in data.get("chargingStations") or []:
        if isinstance(item, dict) and item.get("id") is not None:
            stations[str(item["id"])] = {
                "power": _int(item.get("power")),
                "solar_power": _int(item.get("solarPower")),
            }
    meters: dict[str, dict[str, Any]] = {}
    for item in data.get("meters") or []:
        if isinstance(item, dict) and item.get("id") is not None:
            meters[str(item["id"])] = {
                "power": _int(item.get("power")),
                "meter_type": item.get("meterType"),
            }
    return LiveFlows(
        time=parse_time(data.get("time")),
        pv_production=_int(data.get("pvProduction")),
        grid_power=_int(data.get("gridPower")),
        direct_consumption=_int(data.get("directConsumption")),
        consumption=_int(data.get("consumption")),
        battery_charge_power=_int(data.get("batteryChargePower")),
        battery_soc=_int(data.get("batteryStateOfCharge")),
        external_production=_int(data.get("externalProduction")),
        production=_int(data.get("production")),
        charging_stations=stations,
        meters=meters,
    )


# ---------------------------------------------------------------------- forecasts


@dataclass(slots=True)
class Slot:
    """Ein Zeitabschnitt einer Prognose bzw. Preisreihe."""

    start: datetime
    end: datetime | None
    value: float


def as_object(data: Any) -> dict[str, Any]:
    """API-Daten robust als Objekt: ein Objekt bleibt, eine Liste mit Objekten liefert
    das erste Objekt bzw. – wenn die Liste direkt die Werte enthält – {"values": liste}."""
    if isinstance(data, dict):
        return data
    if isinstance(data, list):
        objects = [x for x in data if isinstance(x, dict)]
        if objects and "values" in objects[0]:
            return objects[0]
        return {"values": objects}
    return {}


def parse_forecast(data: Any, value_key: str) -> list[Slot]:
    """Prognose-Werte (Wh je Abschnitt) zeitlich sortiert; Ende = Beginn des nächsten."""
    data = as_object(data)
    if not data:
        return []
    raw: list[tuple[datetime, float]] = []
    for item in data.get("values") or []:
        if not isinstance(item, dict):
            continue
        start = parse_time(item.get("startPeriod") or item.get("startTime") or item.get("time"))
        value = _float(item.get(value_key))
        if start is not None and value is not None:
            raw.append((start, value))
    raw.sort(key=lambda x: x[0])
    slots: list[Slot] = []
    for idx, (start, value) in enumerate(raw):
        if idx + 1 < len(raw):
            end = raw[idx + 1][0]
        elif len(raw) > 1:
            end = start + (raw[idx][0] - raw[idx - 1][0])
        else:
            end = None
        slots.append(Slot(start, end, value))
    return slots


def total(slots: list[Slot]) -> float | None:
    return sum(s.value for s in slots) if slots else None


def remaining(slots: list[Slot], now: datetime) -> float | None:
    """Rest ab jetzt: laufender Abschnitt anteilig, spätere Abschnitte voll."""
    if not slots:
        return None
    result = 0.0
    for slot in slots:
        if slot.start >= now:
            result += slot.value  # liegt komplett in der Zukunft
        elif slot.end is not None and slot.end > now:
            span = (slot.end - slot.start).total_seconds()
            if span > 0:
                result += slot.value * (slot.end - now).total_seconds() / span
    return result


def current_slot(slots: list[Slot], now: datetime) -> Slot | None:
    for slot in slots:
        if slot.start <= now and (slot.end is None or now < slot.end):
            return slot
    return None


def slots_as_attribute(slots: list[Slot], key: str = "wh") -> list[dict[str, Any]]:
    """Kompakte Liste für Diagramme (z. B. ApexCharts data_generator)."""
    return [{"start": s.start.isoformat(), key: round(s.value, 4)} for s in slots]


# ------------------------------------------------------------------------- prices


@dataclass(slots=True)
class PricePoint:
    start: datetime
    end: datetime
    net: float
    taxes: float | None
    grid_fees: float | None


@dataclass(slots=True)
class DayPrices:
    day: str | None
    type: str | None  # not_set | static | dynamic
    points: list[PricePoint]


def parse_prices(data: Any) -> DayPrices:
    data = as_object(data)
    if not data:
        return DayPrices(None, None, [])
    points: list[PricePoint] = []
    for item in data.get("values") or []:
        if not isinstance(item, dict):
            continue
        start, end = parse_time(item.get("startPeriod")), parse_time(item.get("endPeriod"))
        net = _float(item.get("netKwhPrice"))
        if start is None or end is None or net is None:
            continue
        points.append(PricePoint(start, end, net, _float(item.get("taxes")), _float(item.get("gridFees"))))
    points.sort(key=lambda p: p.start)
    return DayPrices(data.get("day"), data.get("type"), points)


def price_at(points: list[PricePoint], now: datetime) -> PricePoint | None:
    for point in points:
        if point.start <= now < point.end:
            return point
    return None


def prices_as_attribute(points: list[PricePoint]) -> list[dict[str, Any]]:
    return [
        {"start": p.start.isoformat(), "end": p.end.isoformat(), "price": p.net}
        for p in points
    ]


# ------------------------------------------------------------------ PV-Konfiguration


@dataclass(slots=True)
class PvConfig:
    installed_pv_capacity: int | None
    grid_connection_power: int | None
    fuse_current_rating: int | None
    limit_type: str | None
    limit_percentage: float | None
    limit_based_on: str | None

    @property
    def limited(self) -> bool:
        return self.limit_type not in (None, LIMIT_TYPE_NONE)


def parse_pv_config(data: Any) -> PvConfig | None:
    data = as_object(data)
    if not data:
        return None
    limit = data.get("gridFeedLimit")
    limit = limit if isinstance(limit, dict) else {}
    return PvConfig(
        installed_pv_capacity=_int(data.get("installedPVCapacity")),
        grid_connection_power=_int(data.get("gridConnectionPower")),
        fuse_current_rating=_int(data.get("fuseCurrentRating", data.get("fuseMaxCurrent"))),
        limit_type=limit.get("limitType"),
        limit_percentage=_float(limit.get("limitToPercentage")),
        limit_based_on=limit.get("limitBasedOn"),
    )


def installation_label(inst: dict[str, Any]) -> str:
    """Anzeigename einer Anlage für die Auswahl – ohne Adresse (Datensparsamkeit)."""
    name = (inst.get("name") or "").strip()
    return f"{inst['id']} – {name}" if name else str(inst["id"])


# ------------------------------------------------------------------------- Anlage


@dataclass(slots=True)
class InstallationInfo:
    id: int | None
    name: str | None
    brand: str | None
    status: str | None
    timezone: str | None
    installation_date: datetime | None
    updated_at: datetime | None


def parse_installation(data: Any) -> InstallationInfo:
    """Stammdaten ohne Adresse und Besitzer (Datensparsamkeit)."""
    data = as_object(data)
    return InstallationInfo(
        id=_int(data.get("id")),
        name=(data.get("name") or None),
        brand=data.get("brand"),
        status=data.get("status"),
        timezone=data.get("timezone"),
        installation_date=parse_time(data.get("installationDate")),
        updated_at=parse_time(data.get("updatedAt")),
    )


# ----------------------------------------------------------------------- Energie

ENERGY_METRICS: tuple[str, ...] = (
    "pvProduction",
    "production",
    "externalProduction",
    "consumption",
    "directConsumption",
    "gridConsumption",
    "gridFeedIn",
    "batteryCharge",
    "batteryDischarge",
)


METERS_KEY = "_meters"  # in den Energiesummen: Zähler-ID -> {"energy": Wh, "meter_type": …}


def _meter_list(obj: dict[str, Any]) -> list[dict[str, Any]]:
    # Die API nennt die Liste in der Historie "meter", in den Live-Daten "meters"
    items = obj.get("meter") if obj.get("meter") is not None else obj.get("meters")
    return [m for m in (items or []) if isinstance(m, dict) and m.get("id") is not None]


def parse_meter_energy(data: Any) -> dict[str, dict[str, Any]]:
    """Energie je Zähler eines Zeitraums (Wh). Netzzähler: Saldo, negativ = Bezug."""
    data = as_object(data)
    totals = data.get("totals")
    result: dict[str, dict[str, Any]] = {}
    if isinstance(totals, dict) and _meter_list(totals):
        for m in _meter_list(totals):
            result[str(m["id"])] = {"energy": _int(m.get("energy")), "meter_type": m.get("meterType")}
        return result
    for value in data.get("values") or []:
        if not isinstance(value, dict):
            continue
        for m in _meter_list(value):
            entry = result.setdefault(str(m["id"]), {"energy": None, "meter_type": m.get("meterType")})
            energy = _int(m.get("energy"))
            if energy is not None:
                entry["energy"] = (entry["energy"] or 0) + energy
    return result


def parse_energy_totals(data: Any) -> dict[str, Any]:
    """Summen eines Zeitraums (InstallationEnergyHistory.totals) in Wh.
    Fehlt ``totals``, werden die Einzelwerte aufsummiert. Unter METERS_KEY stehen
    die Werte je Zähler (parse_meter_energy)."""
    data = as_object(data)
    totals = data.get("totals")
    result: dict[str, Any] = {}
    if isinstance(totals, dict):
        result = {m: _int(totals.get(m)) for m in ENERGY_METRICS}
    else:
        values = [v for v in (data.get("values") or []) if isinstance(v, dict)]
        if not values:
            return {}
        for metric in ENERGY_METRICS:
            nums = [_int(v.get(metric)) for v in values]
            nums = [n for n in nums if n is not None]
            result[metric] = sum(nums) if nums else None
    meters = parse_meter_energy(data)
    if meters:
        result[METERS_KEY] = meters
    return result


def meter_group(meter_type: str | None) -> str:
    """Zählerart für Namen und Statistik: consumption, production, grid oder other."""
    if meter_type in ("consumption", "consumption_external"):
        return "consumption"
    if meter_type in ("production", "production_external", "external"):
        return "production"
    if meter_type == "grid":
        return "grid"
    return "other"


def meter_label(meter_id: str) -> str:
    """Kurzname eines Zählers: der Index hinter dem Bindestrich (z. B. „…-1“ -> „1“)."""
    tail = meter_id.rsplit("-", 1)[-1]
    return tail if tail.isdigit() and "-" in meter_id else meter_id


# ------------------------------------------------------------------------ Notstrom


@dataclass(slots=True)
class EmergencyDevice:
    device_id: str
    status: str | None
    start_on_one_phase_failure: bool | None
    delay: int | None  # s
    reserve: int | None  # Wh
    charging_allowed: bool | None
    start_charge_power: int | None  # W je Phase
    max_charge_power: int | None  # W je Phase
    reserved_capacity: int | None  # Wh

    @property
    def island(self) -> bool | None:
        return None if self.status is None else self.status == "island_state"


def _bool(value: Any) -> bool | None:
    return value if isinstance(value, bool) else None


def parse_emergency(data: Any) -> list[EmergencyDevice]:
    data = as_object(data)
    devices = data.get("devices") if "devices" in data else data.get("values")
    result: list[EmergencyDevice] = []
    for idx, item in enumerate(devices or []):
        if not isinstance(item, dict):
            continue
        cs = item.get("chargingStationsOperation")
        cs = cs if isinstance(cs, dict) else {}
        result.append(
            EmergencyDevice(
                device_id=str(item.get("deviceId") if item.get("deviceId") is not None else idx),
                status=item.get("status"),
                start_on_one_phase_failure=_bool(item.get("startOnOnePhaseFailure")),
                delay=_int(item.get("delay")),
                reserve=_int(item.get("reserve")),
                charging_allowed=_bool(cs.get("chargingAllowed")),
                start_charge_power=_int(cs.get("startChargePower")),
                max_charge_power=_int(cs.get("maxChargePower")),
                reserved_capacity=_int(cs.get("reservedCapacity")),
            )
        )
    return result


# ------------------------------------------------------------------------- Geräte


@dataclass(slots=True)
class ApiDevice:
    id: str
    type: str
    serial: str | None
    product: str | None
    status: str | None
    pairing_state: str | None
    installation_date: datetime | None
    index: int | None
    # typabhängige Stammdaten (Batterie: Kapazität …, Wechselrichter: AC-Leistung …)
    details: dict[str, Any] = field(default_factory=dict)

    @property
    def label(self) -> str:
        """Anzeigename: Produkt + Index bzw. Ende der Seriennummer, sonst Typ + ID."""
        name = (self.product or "").strip()
        suffix = str(self.index) if self.index is not None else (self.serial or "")[-4:]
        if name:
            return f"{name} {suffix}".strip()
        return f"{self.type} {self.id}"


_DEVICE_DETAIL_FIELDS = {
    "capacity": _int,
    "maxChargePower": _int,
    "maxDischargePower": _int,
    "gridChargeMode": str,
    "acPower": _int,
    "phases": _int,
    "meterType": str,
    "chargeMode": str,
}


def _device_details(item: dict[str, Any]) -> dict[str, Any]:
    details: dict[str, Any] = {}
    sources = [item] + [item[k] for k in ("inverter", "battery", "gridMeter") if isinstance(item.get(k), dict)]
    prefixes = ["", "inverter_", "battery_", "grid_"]
    for prefix, src in zip(prefixes, sources):
        for key, conv in _DEVICE_DETAIL_FIELDS.items():
            if key in src and src[key] is not None and not isinstance(src[key], (dict, list)):
                value = conv(src[key])
                if value is not None:
                    details[prefix + key] = value
    return details


def parse_device(item: Any) -> ApiDevice | None:
    if not isinstance(item, dict) or item.get("id") is None or not item.get("type"):
        return None
    return ApiDevice(
        id=str(item["id"]),
        type=str(item["type"]),
        serial=item.get("serialNumber"),
        product=item.get("productName"),
        status=item.get("status"),
        pairing_state=item.get("pairingState") or item.get("paringState"),  # API liefert "paringState"
        installation_date=parse_time(item.get("installationDate")),
        index=_int(item.get("index")),
        details=_device_details(item),
    )


def parse_devices(data: Any) -> list[ApiDevice]:
    items = data if isinstance(data, list) else (as_object(data).get("values") or [])
    return [d for d in (parse_device(i) for i in items) if d is not None]


def _phases(target: dict[str, float | int | None], prefix: str, phases: Any, with_voltage: bool = False) -> None:
    for phase in phases or []:
        if not isinstance(phase, dict):
            continue
        number = _int(phase.get("number"))
        if number not in (1, 2, 3):
            continue
        target[f"{prefix}phase_{number}_power"] = _int(phase.get("power"))
        if with_voltage and phase.get("voltage") is not None:
            target[f"{prefix}phase_{number}_voltage"] = _float(phase.get("voltage"))


def _flatten_meter(target: dict[str, Any], prefix: str, data: dict[str, Any]) -> None:
    target[f"{prefix}power"] = _int(data.get("power"))
    _phases(target, prefix, data.get("phases"))


def _flatten_battery(target: dict[str, Any], data: dict[str, Any]) -> None:
    target["charge_power"] = _int(data.get("chargePower"))
    target["state_of_charge"] = _int(data.get("stateOfCharge"))


def _flatten_inverter(target: dict[str, Any], data: dict[str, Any]) -> None:
    for item in data.get("pvInput") or []:
        if isinstance(item, dict) and _int(item.get("id")) is not None:
            n = _int(item["id"])
            target[f"pv_{n}_power"] = _int(item.get("power"))
            target[f"pv_{n}_voltage"] = _float(item.get("voltage"))
    output = data.get("outputPower")
    if isinstance(output, dict):
        target["output_power"] = _int(output.get("totalPower"))
        _phases(target, "output_", output.get("phases"), with_voltage=True)


def parse_measurements(device_type: str, data: Any) -> dict[str, Any]:
    """Messwerte eines Geräts als flache Zuordnung Schlüssel -> Wert (None = nicht geliefert).

    Schlüssel: power, phase_N_power, charge_power, state_of_charge, pv_N_power, pv_N_voltage,
    output_power, output_phase_N_power/voltage, max_power, min_power, active_phases,
    grid_power, grid_phase_N_power, additional_N_power, measured_at.
    """
    data = as_object(data)
    for key in ("measurements",):
        if isinstance(data.get(key), dict):
            data = {**data, **data[key]}
    values: dict[str, Any] = {}
    if device_type == "meter":
        _flatten_meter(values, "", data)
    elif device_type == "battery":
        _flatten_battery(values, data)
    elif device_type == "inverter":
        _flatten_inverter(values, data)
    elif device_type == "charging_station":
        _flatten_meter(values, "", data)
        values["max_power"] = _int(data.get("maxPower"))
        values["min_power"] = _int(data.get("minPower"))
        values["active_phases"] = _int(data.get("activePhases"))
    elif device_type == "home_power_station":
        if isinstance(data.get("inverter"), dict):
            _flatten_inverter(values, data["inverter"])
        if isinstance(data.get("battery"), dict):
            _flatten_battery(values, data["battery"])
        if isinstance(data.get("gridMeter"), dict):
            _flatten_meter(values, "grid_", data["gridMeter"])
        for idx, meter in enumerate(data.get("additionalMeters") or [], start=1):
            if isinstance(meter, dict):
                values[f"additional_{idx}_power"] = _int(meter.get("power"))
    values["measured_at"] = parse_time(data.get("time"))
    return values


# ------------------------------------------------------------------ Ladestationen


@dataclass(slots=True)
class Connector:
    evse_id: str | None
    id: str
    format: str | None = None
    type: str | None = None


@dataclass(slots=True)
class ChargingStation:
    id: int
    serial: str | None
    model: str | None
    vendor: str | None
    mode: str | None  # energy_management_controlled | standalone
    installation_date: datetime | None
    authorization_modes: list[str]
    connectors: list[Connector]

    @property
    def label(self) -> str:
        name = " ".join(x for x in (self.vendor, self.model) if x).strip()
        return name or f"Ladestation {self.id}"


def parse_charging_stations(data: Any) -> list[ChargingStation]:
    items = data if isinstance(data, list) else (as_object(data).get("values") or [])
    result: list[ChargingStation] = []
    for item in items:
        if not isinstance(item, dict) or _int(item.get("id")) is None:
            continue
        connectors: list[Connector] = []
        for evse in item.get("evses") or []:
            if not isinstance(evse, dict):
                continue
            for conn in evse.get("connectors") or []:
                if isinstance(conn, dict) and conn.get("id") is not None:
                    connectors.append(
                        Connector(evse.get("evseId"), str(conn["id"]), conn.get("format"), conn.get("type"))
                    )
        result.append(
            ChargingStation(
                id=_int(item["id"]),
                serial=item.get("serialNumber"),
                model=item.get("model"),
                vendor=item.get("vendorName"),
                mode=item.get("mode"),
                installation_date=parse_time(item.get("installationDate")),
                authorization_modes=[m for m in item.get("authorizationModes") or [] if isinstance(m, str)],
                connectors=connectors,
            )
        )
    return result


@dataclass(slots=True)
class StationStatus:
    charge_mode: str | None
    connectors: dict[str, dict[str, str | None]]  # Connector-ID -> chargingState/status


def parse_station_status(data: Any) -> StationStatus:
    data = as_object(data)
    connectors: dict[str, dict[str, str | None]] = {}
    for evse in data.get("evses") or []:
        if not isinstance(evse, dict):
            continue
        for conn in evse.get("connectors") or []:
            if isinstance(conn, dict) and conn.get("id") is not None:
                connectors[str(conn["id"])] = {
                    "charging_state": conn.get("chargingState"),
                    "status": conn.get("status"),
                    "evse_id": evse.get("evseId"),
                }
    return StationStatus(charge_mode=data.get("chargeMode"), connectors=connectors)


@dataclass(slots=True)
class ChargingSession:
    id: int | None
    status: str | None
    start: datetime | None
    end: datetime | None
    charging_station_id: int | None
    connector_id: str | None
    energy_charged: int | None  # Wh
    solar_energy_charged: int | None  # Wh
    energy_discharged: int | None  # Wh
    total_cost: float | None  # EUR
    charge_time_active: int | None  # ms


def parse_session(item: Any) -> ChargingSession | None:
    if not isinstance(item, dict):
        return None
    return ChargingSession(
        id=_int(item.get("id")),
        status=item.get("status"),
        start=parse_time(item.get("startDate")),
        end=parse_time(item.get("endDate")),
        charging_station_id=_int(item.get("chargingStationId")),
        connector_id=None if item.get("connectorId") is None else str(item.get("connectorId")),
        energy_charged=_int(item.get("energyCharged")),
        solar_energy_charged=_int(item.get("solarEnergyCharged")),
        energy_discharged=_int(item.get("energyDischarged")),
        total_cost=_float(item.get("totalCost")),
        charge_time_active=_int(item.get("chargeTimeActive")),
    )


def latest_session(items: Any) -> ChargingSession | None:
    """Neuester Ladevorgang (laufend vor abgeschlossen, sonst nach Startzeit)."""
    sessions = [s for s in (parse_session(i) for i in (items or [])) if s is not None]
    if not sessions:
        return None
    active = [s for s in sessions if s.status == "active"]
    pool = active or sessions
    return max(pool, key=lambda s: s.start.timestamp() if s.start else 0.0)


@dataclass(slots=True)
class OcppInfo:
    """OCPP-Verbindung – Benutzername/Passwort werden bewusst nicht übernommen."""

    host: str | None
    authentication_type: str | None
    secure_profile: bool | None
    allow_local_charge: bool | None


def parse_ocpp(data: Any) -> OcppInfo | None:
    data = as_object(data)
    if not data:
        return None
    uri = data.get("uri")
    host = None
    if isinstance(uri, str) and "://" in uri:
        # nur Schema + Host anzeigen, Pfad/Query können Kennungen enthalten
        rest = uri.split("://", 1)[1]
        host = uri.split("://", 1)[0] + "://" + rest.split("/", 1)[0].split("@")[-1]
    return OcppInfo(
        host=host,
        authentication_type=data.get("authenticationType"),
        secure_profile=_bool(data.get("secureProfile")),
        allow_local_charge=_bool(data.get("allowLocalCharge")),
    )
