"""Sensoren der Hager Energy API."""
from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass
import re
from typing import Any

from homeassistant.components.sensor import (
    SensorDeviceClass,
    SensorEntity,
    SensorEntityDescription,
    SensorStateClass,
)
from homeassistant.const import (
    PERCENTAGE,
    EntityCategory,
    UnitOfElectricPotential,
    UnitOfEnergy,
    UnitOfPower,
    UnitOfTime,
)
from homeassistant.core import HomeAssistant, callback
from homeassistant.helpers.entity_platform import AddEntitiesCallback
from homeassistant.util import dt as dt_util

from .coordinator import HagerEnergyRuntime
from .entity import (
    HagerEnergyEntity,
    api_device_info,
    installation_device_info,
    station_device_info,
)
from .parse import (
    ENERGY_METRICS,
    METERS_KEY,
    meter_group,
    meter_label,
    LiveFlows,
    current_slot,
    price_at,
    prices_as_attribute,
    remaining,
    slots_as_attribute,
    total,
)

PARALLEL_UPDATES = 0
PRICE_UNIT = "ct/kWh"  # netKwhPrice kommt in Cent (z. B. 33.13)

# --------------------------------------------------------------- Enum-Optionen

ENUM_OPTIONS: dict[str, list[str]] = {
    "installation_status": ["ok", "incomplete", "error"],
    "device_status": ["ok", "warning", "error", "unknown"],
    "device_pairing_state": ["required", "not_required", "paired"],
    "device_grid_charge_mode": ["none", "price_limit", "ai"],
    "device_charge_mode": ["immediate", "sunmode"],
    "device_meter_type": [
        "grid",
        "production",
        "consumption",
        "production_and_consumption",
        "farm",
        "external",
        "consumption_external",
        "production_external",
        "undefined",
    ],
    "emergency_status": ["not_possible", "active", "not_active", "not_available", "island_state"],
    "station_charge_mode": ["normal", "sunmode"],
    "station_mode": ["energy_management_controlled", "standalone"],
    "connector_charging_state": ["charging", "ev_connected", "suspended_ev", "suspended_evse", "idle"],
    "connector_status": ["available", "occupied", "reserved", "unavailable", "faulted"],
    "session_status": ["active", "completed", "invalid", "pending", "reservation"],
    "ocpp_authentication": ["no_authentication", "basic", "certificate"],
}


def _enum(key: str, value: Any) -> str | None:
    return value if value in ENUM_OPTIONS[key] else None


def _kwh(wh: float | None) -> float | None:
    return None if wh is None else round(wh / 1000, 3)


def _snake(name: str) -> str:
    return re.sub(r"(?<!^)(?=[A-Z])", "_", name).lower()


_POWER = {
    "device_class": SensorDeviceClass.POWER,
    "native_unit_of_measurement": UnitOfPower.WATT,
    "state_class": SensorStateClass.MEASUREMENT,
}

# ============================================================== Live (Anlage)


@dataclass(frozen=True, kw_only=True)
class LiveDescription(SensorEntityDescription):
    value_fn: Callable[[LiveFlows], Any]


LIVE_SENSORS: tuple[LiveDescription, ...] = (
    LiveDescription(key="pv_power", value_fn=lambda d: d.pv_production, **_POWER),
    LiveDescription(key="production", value_fn=lambda d: d.production, **_POWER),
    LiveDescription(
        key="external_production", value_fn=lambda d: d.external_production,
        entity_registry_enabled_default=False, **_POWER,
    ),
    LiveDescription(key="grid_power", value_fn=lambda d: d.grid_power, **_POWER),
    LiveDescription(key="grid_import", value_fn=lambda d: d.grid_import, **_POWER),
    LiveDescription(key="grid_export", value_fn=lambda d: d.grid_export, **_POWER),
    LiveDescription(key="consumption", value_fn=lambda d: d.consumption, **_POWER),
    LiveDescription(key="house_consumption", value_fn=lambda d: d.house_consumption, **_POWER),
    LiveDescription(key="direct_consumption", value_fn=lambda d: d.direct_consumption, **_POWER),
    LiveDescription(key="battery_power", value_fn=lambda d: d.battery_charge_power, **_POWER),
    LiveDescription(key="battery_charge", value_fn=lambda d: d.battery_charge, **_POWER),
    LiveDescription(key="battery_discharge", value_fn=lambda d: d.battery_discharge, **_POWER),
    LiveDescription(
        key="battery_soc", value_fn=lambda d: d.battery_soc, device_class=SensorDeviceClass.BATTERY,
        native_unit_of_measurement=PERCENTAGE, state_class=SensorStateClass.MEASUREMENT,
    ),
    LiveDescription(
        key="measured_at", value_fn=lambda d: d.time, device_class=SensorDeviceClass.TIMESTAMP,
        entity_category=EntityCategory.DIAGNOSTIC,
    ),
)

# ===================================================================== Energie

ENERGY_PERIODS = ("today", "month", "year", "total")
# Standardmäßig aktiv: heute + gesamt der wichtigsten Werte (Energie-Dashboard)
_ENERGY_DEFAULT = {"pvProduction", "consumption", "gridConsumption", "gridFeedIn", "batteryCharge", "batteryDischarge"}


def energy_key(metric: str, period: str) -> str:
    return f"energy_{_snake(metric)}_{period}"


METER_GROUPS = ("consumption", "production", "grid", "other")


def meter_energy_key(group: str, period: str) -> str:
    return f"meter_{group}_energy_{period}"


# ============================================================ Gerätemesswerte

# (Muster, Übersetzungs-Key, Platzhaltername, Einheit/Klasse, standardmäßig aktiv)
_MEAS_RULES: tuple[tuple[str, str, str | None, str, bool], ...] = (
    (r"power", "meas_power", None, "power", True),
    (r"phase_(\d)_power", "meas_phase_power", "phase", "power", False),
    (r"charge_power", "meas_battery_power", None, "power", True),
    (r"state_of_charge", "meas_soc", None, "soc", True),
    (r"pv_(\d+)_power", "meas_pv_string_power", "string", "power", True),
    (r"pv_(\d+)_voltage", "meas_pv_string_voltage", "string", "voltage", False),
    (r"output_power", "meas_output_power", None, "power", True),
    (r"output_phase_(\d)_power", "meas_output_phase_power", "phase", "power", False),
    (r"output_phase_(\d)_voltage", "meas_output_phase_voltage", "phase", "voltage", False),
    (r"max_power", "meas_max_power", None, "power", False),
    (r"min_power", "meas_min_power", None, "power", False),
    (r"active_phases", "meas_active_phases", None, "count", False),
    (r"grid_power", "meas_grid_power", None, "power", True),
    (r"grid_phase_(\d)_power", "meas_grid_phase_power", "phase", "power", False),
    (r"additional_(\d+)_power", "meas_additional_meter_power", "meter", "power", True),
    (r"measured_at", "meas_measured_at", None, "timestamp", False),
)
MEAS_KEYS = tuple(rule[1] for rule in _MEAS_RULES)


def measurement_rule(key: str) -> tuple[str, dict[str, str], str, bool] | None:
    for pattern, tkey, ph_name, kind, enabled in _MEAS_RULES:
        match = re.fullmatch(pattern, key)
        if match:
            placeholders = {ph_name: match.group(1)} if ph_name else {}
            return tkey, placeholders, kind, enabled
    return None


# Stammdaten aus der Geräteliste: details-Schlüssel -> (Übersetzungs-Key, Art)
DEVICE_DETAIL_SENSORS: dict[str, tuple[str, str]] = {
    "capacity": ("device_capacity", "energy_wh"),
    "battery_capacity": ("device_capacity", "energy_wh"),
    "maxChargePower": ("device_max_charge_power", "power"),
    "battery_maxChargePower": ("device_max_charge_power", "power"),
    "maxDischargePower": ("device_max_discharge_power", "power"),
    "battery_maxDischargePower": ("device_max_discharge_power", "power"),
    "gridChargeMode": ("device_grid_charge_mode", "enum"),
    "battery_gridChargeMode": ("device_grid_charge_mode", "enum"),
    "acPower": ("device_ac_power", "power"),
    "inverter_acPower": ("device_ac_power", "power"),
    "phases": ("device_phases", "count"),
    "inverter_phases": ("device_phases", "count"),
    "chargeMode": ("device_charge_mode", "enum"),
    "meterType": ("device_meter_type", "enum"),
    "grid_meterType": ("device_meter_type", "enum"),
}

HOURLY_KEYS = (
    "pv_forecast_today",
    "pv_forecast_tomorrow",
    "pv_forecast_remaining_today",
    "pv_forecast_current_hour",
    "price_current",
    "price_min_today",
    "price_max_today",
    "installed_pv_capacity",
    "grid_connection_power",
    "fuse_current_rating",
    "feed_in_limit",
    "installation_status",
    "installation_date",
)
FORECAST_KEYS = ("consumption_forecast_today", "consumption_forecast_remaining_today")
EMERGENCY_KEYS = (
    "emergency_status",
    "emergency_reserve",
    "emergency_delay",
    "emergency_start_charge_power",
    "emergency_max_charge_power",
    "emergency_reserved_capacity",
)
STATION_KEYS = (
    "station_charge_mode",
    "station_mode",
    "session_energy",
    "session_solar_energy",
    "session_discharged_energy",
    "session_cost",
    "session_status",
    "session_start",
    "session_end",
    "ocpp_authentication",
)
CONNECTOR_KEYS = ("connector_charging_state", "connector_status")
LIVE_DYNAMIC_KEYS = ("live_station_power", "live_station_solar_power", "live_meter_power")
DEVICE_STATIC_KEYS = ("device_status", "device_pairing_state", "device_installation_date")

# Für die Übersetzungs-Tests: alle translation_keys der Sensoren
SENSOR_TRANSLATION_KEYS: frozenset[str] = frozenset(
    {d.key for d in LIVE_SENSORS}
    | {energy_key(m, p) for m in ENERGY_METRICS for p in ENERGY_PERIODS}
    | set(MEAS_KEYS)
    | {v[0] for v in DEVICE_DETAIL_SENSORS.values()}
    | set(HOURLY_KEYS)
    | set(FORECAST_KEYS)
    | set(EMERGENCY_KEYS)
    | set(STATION_KEYS)
    | set(CONNECTOR_KEYS)
    | set(LIVE_DYNAMIC_KEYS)
    | set(DEVICE_STATIC_KEYS)
    | {meter_energy_key(g, p) for g in METER_GROUPS for p in ENERGY_PERIODS}
)


def _apply_kind(entity: SensorEntity, kind: str) -> None:
    if kind == "power":
        entity._attr_device_class = SensorDeviceClass.POWER
        entity._attr_native_unit_of_measurement = UnitOfPower.WATT
        entity._attr_state_class = SensorStateClass.MEASUREMENT
    elif kind == "voltage":
        entity._attr_device_class = SensorDeviceClass.VOLTAGE
        entity._attr_native_unit_of_measurement = UnitOfElectricPotential.VOLT
        entity._attr_state_class = SensorStateClass.MEASUREMENT
    elif kind == "soc":
        entity._attr_device_class = SensorDeviceClass.BATTERY
        entity._attr_native_unit_of_measurement = PERCENTAGE
        entity._attr_state_class = SensorStateClass.MEASUREMENT
    elif kind == "energy_wh":
        entity._attr_device_class = SensorDeviceClass.ENERGY_STORAGE
        entity._attr_native_unit_of_measurement = UnitOfEnergy.WATT_HOUR
    elif kind == "timestamp":
        entity._attr_device_class = SensorDeviceClass.TIMESTAMP
    elif kind == "count":
        entity._attr_state_class = SensorStateClass.MEASUREMENT


# =================================================================== Setup


async def async_setup_entry(hass: HomeAssistant, entry: Any, async_add_entities: AddEntitiesCallback) -> None:
    rt: HagerEnergyRuntime = entry.runtime_data
    inst = rt.installation_id
    inst_dev = installation_device_info(rt)
    known: set[str] = set()

    def add(entities: list[SensorEntity]) -> None:
        new = [e for e in entities if e.unique_id not in known]
        known.update(e.unique_id for e in new)
        if new:
            async_add_entities(new)

    # Anlage: live, Energie, Stunden-, Prognose-Werte
    entities: list[SensorEntity] = [LiveSensor(rt.live, inst, inst_dev, d) for d in LIVE_SENSORS]
    for metric in ENERGY_METRICS:
        for period in ENERGY_PERIODS:
            coord = rt.energy if period in ("today", "total") else rt.hourly
            entities.append(EnergySensor(coord, inst, inst_dev, metric, period))
    entities.extend(HourlySensor(rt.hourly, inst, inst_dev, key) for key in HOURLY_KEYS)
    if rt.forecast.supported:
        entities.extend(ForecastSensor(rt.forecast, inst, inst_dev, key) for key in FORECAST_KEYS)
    add(entities)

    # Dynamisch: Ladestationen/Zähler aus den Live-Daten, Geräte, Notstrom, Ladestationen
    @callback
    def _live_dynamic() -> None:
        data = rt.live.data
        if data is None:
            return
        new: list[SensorEntity] = []
        for sid in data.charging_stations:
            new += [LiveStationSensor(rt.live, inst, inst_dev, sid, k) for k in LIVE_DYNAMIC_KEYS[:2]]
        for mid in data.meters:
            new.append(LiveMeterSensor(rt.live, inst, inst_dev, mid))
        add(new)

    @callback
    def _meters_dynamic() -> None:
        """Zähler aus der Energiehistorie (z. B. Verbrauchszähler am Energiemanager)."""
        found: dict[str, str | None] = {}
        for coord, attrs in ((rt.energy, ("today", "total")), (rt.hourly, ("energy_month", "energy_year"))):
            for attr in attrs:
                values = getattr(coord.data, attr, None) if coord.data else None
                for mid, info in ((values or {}).get(METERS_KEY) or {}).items():
                    found.setdefault(mid, info.get("meter_type"))
        new: list[SensorEntity] = []
        for mid, mtype in found.items():
            for period in ENERGY_PERIODS:
                coord = rt.energy if period in ("today", "total") else rt.hourly
                new.append(MeterEnergySensor(coord, inst, inst_dev, mid, mtype, period))
        add(new)

    @callback
    def _devices_dynamic() -> None:
        new: list[SensorEntity] = []
        for dev in rt.devices.devices:
            dinfo = api_device_info(inst, dev)
            new += [DeviceStaticSensor(rt.devices, inst, dinfo, dev.id, key) for key in DEVICE_STATIC_KEYS]
            seen_detail: set[str] = set()
            for detail in dev.details:
                if detail in DEVICE_DETAIL_SENSORS and DEVICE_DETAIL_SENSORS[detail][0] not in seen_detail:
                    seen_detail.add(DEVICE_DETAIL_SENSORS[detail][0])
                    new.append(DeviceDetailSensor(rt.devices, inst, dinfo, dev.id, detail))
            for key, value in (rt.devices.data or {}).get(dev.id, {}).items():
                if value is not None and measurement_rule(key):
                    new.append(MeasurementSensor(rt.devices, inst, dinfo, dev.id, key))
        add(new)

    @callback
    def _emergency_dynamic() -> None:
        new: list[SensorEntity] = []
        for em in rt.emergency.data or []:
            dev = rt.devices.device(em.device_id)
            dinfo = api_device_info(inst, dev) if dev else inst_dev
            new += [EmergencySensor(rt.emergency, inst, dinfo, em.device_id, key) for key in EMERGENCY_KEYS]
        add(new)

    @callback
    def _stations_dynamic() -> None:
        data = rt.emobility.data
        if data is None:
            return
        new: list[SensorEntity] = []
        for station in data.stations:
            sinfo = station_device_info(inst, station)
            for key in STATION_KEYS:
                if key == "ocpp_authentication" and station.id not in data.ocpp:
                    continue
                new.append(StationSensor(rt.emobility, inst, sinfo, station.id, key))
            for conn in station.connectors:
                new += [ConnectorSensor(rt.emobility, inst, sinfo, station.id, conn.id, k) for k in CONNECTOR_KEYS]
        add(new)

    for coordinator, handler in (
        (rt.live, _live_dynamic),
        (rt.energy, _meters_dynamic),
        (rt.hourly, _meters_dynamic),
        (rt.devices, _devices_dynamic),
        (rt.emergency, _emergency_dynamic),
        (rt.emobility, _stations_dynamic),
    ):
        handler()
        entry.async_on_unload(coordinator.async_add_listener(handler))


# ================================================================ Entitäten


class _Sensor(HagerEnergyEntity, SensorEntity):
    pass


class LiveSensor(_Sensor):
    entity_description: LiveDescription

    def __init__(self, coordinator: Any, inst: int, dinfo: Any, description: LiveDescription) -> None:
        super().__init__(coordinator, inst, description.key, f"live_{description.key}", dinfo)
        self.entity_description = description

    @property
    def native_value(self) -> Any:
        data = self.coordinator.data
        return None if data is None else self.entity_description.value_fn(data)


class LiveStationSensor(_Sensor):
    def __init__(self, coordinator: Any, inst: int, dinfo: Any, station_id: str, key: str) -> None:
        # Die Live-Daten zählen die Ladepunkte ab 0 – angezeigt wird ab 1
        label = str(int(station_id) + 1) if station_id.isdigit() else station_id
        super().__init__(coordinator, inst, key, f"{key}_{station_id}", dinfo, {"station": label})
        self._sid = station_id
        self._field = "solar_power" if key.endswith("solar_power") else "power"
        _apply_kind(self, "power")

    @property
    def native_value(self) -> int | None:
        data = self.coordinator.data
        station = data.charging_stations.get(self._sid) if data else None
        return station.get(self._field) if station else None


class LiveMeterSensor(_Sensor):
    def __init__(self, coordinator: Any, inst: int, dinfo: Any, meter_id: str) -> None:
        super().__init__(coordinator, inst, "live_meter_power", f"live_meter_power_{meter_id}", dinfo, {"meter": meter_id})
        self._mid = meter_id
        _apply_kind(self, "power")

    @property
    def native_value(self) -> int | None:
        data = self.coordinator.data
        meter = data.meters.get(self._mid) if data else None
        return meter.get("power") if meter else None

    @property
    def extra_state_attributes(self) -> dict[str, Any]:
        data = self.coordinator.data
        meter = data.meters.get(self._mid) if data else None
        return {"meter_type": meter.get("meter_type")} if meter else {}


class EnergySensor(_Sensor):
    _attr_device_class = SensorDeviceClass.ENERGY
    _attr_native_unit_of_measurement = UnitOfEnergy.KILO_WATT_HOUR
    _attr_state_class = SensorStateClass.TOTAL_INCREASING
    _attr_suggested_display_precision = 2

    def __init__(self, coordinator: Any, inst: int, dinfo: Any, metric: str, period: str) -> None:
        key = energy_key(metric, period)
        super().__init__(coordinator, inst, key, key, dinfo)
        self._metric, self._period = metric, period
        self._attr_entity_registry_enabled_default = period in ("today", "total") and metric in _ENERGY_DEFAULT

    def _values(self) -> dict[str, int | None]:
        data = self.coordinator.data
        if data is None:
            return {}
        attr = {"today": "today", "total": "total", "month": "energy_month", "year": "energy_year"}[self._period]
        return getattr(data, attr, None) or {}

    @property
    def native_value(self) -> float | None:
        return _kwh((self._values() or {}).get(self._metric))

    @property
    def extra_state_attributes(self) -> dict[str, Any] | None:
        part = {"today": "energy_today", "total": "energy_total", "month": "energy_month", "year": "energy_year"}
        return self._api_error(part[self._period]) or None


class MeterEnergySensor(_Sensor):
    """Energie eines Zählers je Zeitraum aus der Energiehistorie der API.

    Netzzähler liefern einen Saldo (negativ = Bezug) und sind daher state_class TOTAL;
    alle anderen zählen nur aufwärts (TOTAL_INCREASING, Tageswert setzt um Mitternacht zurück).
    """

    _attr_device_class = SensorDeviceClass.ENERGY
    _attr_native_unit_of_measurement = UnitOfEnergy.KILO_WATT_HOUR
    _attr_suggested_display_precision = 2
    _ATTR = {"today": "today", "total": "total", "month": "energy_month", "year": "energy_year"}

    def __init__(
        self, coordinator: Any, inst: int, dinfo: Any, meter_id: str, meter_type: str | None, period: str
    ) -> None:
        group = meter_group(meter_type)
        key = meter_energy_key(group, period)
        super().__init__(coordinator, inst, key, f"meter_{meter_id}_energy_{period}", dinfo, {"meter": meter_label(meter_id)})
        self._mid, self._period = meter_id, period
        self._attr_state_class = SensorStateClass.TOTAL if group == "grid" else SensorStateClass.TOTAL_INCREASING
        self._attr_entity_registry_enabled_default = period in ("today", "total")

    def _info(self) -> dict[str, Any] | None:
        data = self.coordinator.data
        values = getattr(data, self._ATTR[self._period], None) if data else None
        return ((values or {}).get(METERS_KEY) or {}).get(self._mid)

    @property
    def native_value(self) -> float | None:
        info = self._info()
        return None if info is None else _kwh(info.get("energy"))

    @property
    def extra_state_attributes(self) -> dict[str, Any]:
        info = self._info() or {}
        return {"meter_id": self._mid, "meter_type": info.get("meter_type")}


class HourlySensor(_Sensor):
    """PV-Prognose, Strompreise, PV-Konfiguration, Anlagen-Stammdaten.
    Die Listen in den Attributen (für Diagramme) werden nicht im Recorder gespeichert."""

    _unrecorded_attributes = frozenset({"forecast", "today", "tomorrow"})
    _PV = ("pv_forecast_today", "pv_forecast_tomorrow")

    def __init__(self, coordinator: Any, inst: int, dinfo: Any, key: str) -> None:
        super().__init__(coordinator, inst, key, key, dinfo)
        self._key = key
        self._time_dependent = key in ("pv_forecast_remaining_today", "pv_forecast_current_hour", "price_current")
        if key in self._PV or key == "pv_forecast_remaining_today":
            self._attr_device_class = SensorDeviceClass.ENERGY
            self._attr_native_unit_of_measurement = UnitOfEnergy.KILO_WATT_HOUR
            self._attr_suggested_display_precision = 2
            self._attr_icon = "mdi:solar-power-variant-outline"
        elif key == "pv_forecast_current_hour":
            self._attr_device_class = SensorDeviceClass.ENERGY
            self._attr_native_unit_of_measurement = UnitOfEnergy.WATT_HOUR
            self._attr_icon = "mdi:solar-power-variant-outline"
        elif key.startswith("price_"):
            self._attr_native_unit_of_measurement = PRICE_UNIT
            self._attr_suggested_display_precision = 2
            self._attr_icon = "mdi:currency-eur"
        elif key == "feed_in_limit":
            self._attr_native_unit_of_measurement = PERCENTAGE
            self._attr_entity_category = EntityCategory.DIAGNOSTIC
            self._attr_icon = "mdi:transmission-tower-export"
        elif key == "fuse_current_rating":
            self._attr_device_class = SensorDeviceClass.CURRENT
            self._attr_native_unit_of_measurement = "A"
            self._attr_entity_category = EntityCategory.DIAGNOSTIC
        elif key == "installation_status":
            self._attr_device_class = SensorDeviceClass.ENUM
            self._attr_options = ENUM_OPTIONS["installation_status"]
            self._attr_entity_category = EntityCategory.DIAGNOSTIC
        elif key == "installation_date":
            self._attr_device_class = SensorDeviceClass.TIMESTAMP
            self._attr_entity_category = EntityCategory.DIAGNOSTIC
        else:  # installierte PV-Leistung, Netzanschluss
            _apply_kind(self, "power")
            self._attr_state_class = None
            self._attr_entity_category = EntityCategory.DIAGNOSTIC

    def _pv(self, idx: int) -> list[Any]:
        data = self.coordinator.data
        return data.pv_forecast[idx] if data and len(data.pv_forecast) > idx else []

    @property
    def native_value(self) -> Any:
        data = self.coordinator.data
        if data is None:
            return None
        now, key = dt_util.now(), self._key
        if key in self._PV:
            return _kwh(total(self._pv(self._PV.index(key))))
        if key == "pv_forecast_remaining_today":
            return _kwh(remaining(self._pv(0), now))
        if key == "pv_forecast_current_hour":
            slot = current_slot(self._pv(0), now)
            return None if slot is None else round(slot.value)
        if key == "price_current":
            point = price_at(data.prices_today.points + data.prices_tomorrow.points, now)
            return None if point is None else point.net
        if key in ("price_min_today", "price_max_today"):
            prices = [p.net for p in data.prices_today.points]
            return (min(prices) if key == "price_min_today" else max(prices)) if prices else None
        if key in ("installation_status", "installation_date"):
            info = data.installation
            if info is None:
                return None
            return _enum("installation_status", info.status) if key == "installation_status" else info.installation_date
        cfg = data.pv_config
        if cfg is None:
            return None
        return {
            "installed_pv_capacity": cfg.installed_pv_capacity,
            "grid_connection_power": cfg.grid_connection_power,
            "fuse_current_rating": cfg.fuse_current_rating,
            "feed_in_limit": (cfg.limit_percentage if cfg.limited else 100),
        }.get(key)

    @property
    def extra_state_attributes(self) -> dict[str, Any] | None:
        data = self.coordinator.data
        if data is None:
            return None
        key = self._key
        if key in self._PV:
            idx = self._PV.index(key)
            slots = self._pv(idx)
            return {**({"forecast": slots_as_attribute(slots)} if slots else {}), **self._api_error(f"pv_forecast_{idx}")}
        if key == "price_current":
            point = price_at(data.prices_today.points + data.prices_tomorrow.points, dt_util.now())
            return {
                "tariff": data.prices_today.type,
                "taxes": point.taxes if point else None,
                "grid_fees": point.grid_fees if point else None,
                "today": prices_as_attribute(data.prices_today.points),
                "tomorrow": prices_as_attribute(data.prices_tomorrow.points),
                **self._api_error("prices_today"),
            }
        if key == "feed_in_limit" and data.pv_config is not None:
            return {"limit_type": data.pv_config.limit_type, "limit_based_on": data.pv_config.limit_based_on}
        if key == "installation_status" and data.installation is not None:
            return {"timezone": data.installation.timezone, "brand": data.installation.brand}
        return None


class ForecastSensor(_Sensor):
    _attr_device_class = SensorDeviceClass.ENERGY
    _attr_native_unit_of_measurement = UnitOfEnergy.KILO_WATT_HOUR
    _attr_suggested_display_precision = 2
    _attr_icon = "mdi:home-lightning-bolt-outline"
    _unrecorded_attributes = frozenset({"forecast"})

    def __init__(self, coordinator: Any, inst: int, dinfo: Any, key: str) -> None:
        super().__init__(coordinator, inst, key, key, dinfo)
        self._rest = key.endswith("remaining_today")
        self._time_dependent = self._rest

    @property
    def native_value(self) -> float | None:
        slots = self.coordinator.data or []
        return _kwh(remaining(slots, dt_util.now()) if self._rest else total(slots))

    @property
    def extra_state_attributes(self) -> dict[str, Any] | None:
        if self._rest:
            return None
        slots = self.coordinator.data or []
        return {**self.coordinator.meta, **({"forecast": slots_as_attribute(slots)} if slots else {})}


class DeviceStaticSensor(_Sensor):
    _attr_entity_category = EntityCategory.DIAGNOSTIC

    def __init__(self, coordinator: Any, inst: int, dinfo: Any, device_id: str, key: str) -> None:
        super().__init__(coordinator, inst, key, f"device_{device_id}_{key}", dinfo)
        self._did, self._key = device_id, key
        if key == "device_installation_date":
            self._attr_device_class = SensorDeviceClass.TIMESTAMP
        else:
            self._attr_device_class = SensorDeviceClass.ENUM
            self._attr_options = ENUM_OPTIONS[key]

    @property
    def native_value(self) -> Any:
        dev = self.coordinator.device(self._did)
        if dev is None:
            return None
        if self._key == "device_status":
            return _enum("device_status", dev.status)
        if self._key == "device_pairing_state":
            return _enum("device_pairing_state", dev.pairing_state)
        return dev.installation_date

    @property
    def extra_state_attributes(self) -> dict[str, Any] | None:
        if self._key != "device_status":
            return None
        dev = self.coordinator.device(self._did)
        return {"device_id": self._did, "type": dev.type, "serial": dev.serial} if dev else None


class DeviceDetailSensor(_Sensor):
    _attr_entity_category = EntityCategory.DIAGNOSTIC

    def __init__(self, coordinator: Any, inst: int, dinfo: Any, device_id: str, detail: str) -> None:
        tkey, kind = DEVICE_DETAIL_SENSORS[detail]
        super().__init__(coordinator, inst, tkey, f"device_{device_id}_{tkey}", dinfo)
        self._did, self._detail, self._tkey = device_id, detail, tkey
        if kind == "enum":
            self._attr_device_class = SensorDeviceClass.ENUM
            self._attr_options = ENUM_OPTIONS[tkey]
        else:
            _apply_kind(self, kind)
            if kind in ("power", "count"):
                self._attr_state_class = None

    @property
    def native_value(self) -> Any:
        dev = self.coordinator.device(self._did)
        value = dev.details.get(self._detail) if dev else None
        if self._tkey in ENUM_OPTIONS:
            return _enum(self._tkey, value)
        return value


class MeasurementSensor(_Sensor):
    def __init__(self, coordinator: Any, inst: int, dinfo: Any, device_id: str, key: str) -> None:
        tkey, placeholders, kind, enabled = measurement_rule(key)  # type: ignore[misc]
        super().__init__(coordinator, inst, tkey, f"device_{device_id}_{key}", dinfo, placeholders or None)
        self._did, self._key = device_id, key
        _apply_kind(self, kind)
        self._attr_entity_registry_enabled_default = enabled
        if kind == "timestamp":
            self._attr_entity_category = EntityCategory.DIAGNOSTIC

    @property
    def native_value(self) -> Any:
        return (self.coordinator.data or {}).get(self._did, {}).get(self._key)

    @property
    def extra_state_attributes(self) -> dict[str, Any] | None:
        if self._key not in ("power", "charge_power", "output_power"):
            return None
        dev = self.coordinator.device(self._did)
        err = next((v for k, v in self.coordinator.part_errors.items() if k.endswith(f" {self._did}")), None)
        attrs: dict[str, Any] = {"device_id": self._did}
        if dev:
            attrs["type"] = dev.type
        if err:
            attrs["api_error"] = err
        return attrs


class EmergencySensor(_Sensor):
    _attr_entity_category = EntityCategory.DIAGNOSTIC

    def __init__(self, coordinator: Any, inst: int, dinfo: Any, device_id: str, key: str) -> None:
        super().__init__(coordinator, inst, key, f"emergency_{device_id}_{key}", dinfo)
        self._did, self._key = device_id, key
        if key == "emergency_status":
            self._attr_device_class = SensorDeviceClass.ENUM
            self._attr_options = ENUM_OPTIONS["emergency_status"]
            self._attr_entity_category = None
            self._attr_icon = "mdi:home-battery"
        elif key in ("emergency_reserve", "emergency_reserved_capacity"):
            _apply_kind(self, "energy_wh")
        elif key == "emergency_delay":
            self._attr_device_class = SensorDeviceClass.DURATION
            self._attr_native_unit_of_measurement = UnitOfTime.SECONDS
        else:
            _apply_kind(self, "power")
            self._attr_state_class = None

    @property
    def native_value(self) -> Any:
        em = next((e for e in self.coordinator.data or [] if e.device_id == self._did), None)
        if em is None:
            return None
        return {
            "emergency_status": _enum("emergency_status", em.status),
            "emergency_reserve": em.reserve,
            "emergency_delay": em.delay,
            "emergency_start_charge_power": em.start_charge_power,
            "emergency_max_charge_power": em.max_charge_power,
            "emergency_reserved_capacity": em.reserved_capacity,
        }[self._key]


class StationSensor(_Sensor):
    def __init__(self, coordinator: Any, inst: int, dinfo: Any, station_id: int, key: str) -> None:
        super().__init__(coordinator, inst, key, f"station_{station_id}_{key}", dinfo)
        self._sid, self._key = station_id, key
        if key in ("station_charge_mode", "station_mode", "session_status", "ocpp_authentication"):
            self._attr_device_class = SensorDeviceClass.ENUM
            self._attr_options = ENUM_OPTIONS[key]
            if key in ("station_mode", "ocpp_authentication"):
                self._attr_entity_category = EntityCategory.DIAGNOSTIC
        elif key in ("session_energy", "session_solar_energy", "session_discharged_energy"):
            self._attr_device_class = SensorDeviceClass.ENERGY
            self._attr_native_unit_of_measurement = UnitOfEnergy.KILO_WATT_HOUR
            self._attr_state_class = SensorStateClass.TOTAL
            self._attr_suggested_display_precision = 2
            self._attr_entity_registry_enabled_default = key != "session_discharged_energy"
        elif key == "session_cost":
            self._attr_device_class = SensorDeviceClass.MONETARY
            self._attr_native_unit_of_measurement = "EUR"
            self._attr_suggested_display_precision = 2
        elif key in ("session_start", "session_end"):
            self._attr_device_class = SensorDeviceClass.TIMESTAMP

    @property
    def native_value(self) -> Any:
        data = self.coordinator.data
        if data is None:
            return None
        key = self._key
        if key == "station_charge_mode":
            status = data.status.get(self._sid)
            return _enum(key, status.charge_mode) if status else None
        if key == "station_mode":
            station = next((s for s in data.stations if s.id == self._sid), None)
            return _enum(key, station.mode) if station else None
        if key == "ocpp_authentication":
            info = data.ocpp.get(self._sid)
            return _enum(key, info.authentication_type) if info else None
        session = data.session.get(self._sid)
        if session is None:
            return None
        return {
            "session_energy": _kwh(session.energy_charged),
            "session_solar_energy": _kwh(session.solar_energy_charged),
            "session_discharged_energy": _kwh(session.energy_discharged),
            "session_cost": session.total_cost,
            "session_status": _enum("session_status", session.status),
            "session_start": session.start,
            "session_end": session.end,
        }[key]

    @property
    def extra_state_attributes(self) -> dict[str, Any] | None:
        data = self.coordinator.data
        if data is None:
            return None
        if self._key == "ocpp_authentication" and (info := data.ocpp.get(self._sid)):
            return {"server": info.host}
        if self._key == "session_energy" and (session := data.session.get(self._sid)):
            return {"session_id": session.id, "connector_id": session.connector_id}
        if self._key == "station_mode":
            station = next((s for s in data.stations if s.id == self._sid), None)
            return {"station_id": self._sid, "authorization_modes": station.authorization_modes} if station else None
        return None


class ConnectorSensor(_Sensor):
    def __init__(self, coordinator: Any, inst: int, dinfo: Any, station_id: int, connector_id: str, key: str) -> None:
        super().__init__(
            coordinator, inst, key, f"station_{station_id}_{connector_id}_{key}", dinfo, {"connector": connector_id}
        )
        self._sid, self._cid, self._key = station_id, connector_id, key
        self._attr_device_class = SensorDeviceClass.ENUM
        self._attr_options = ENUM_OPTIONS[key]

    @property
    def native_value(self) -> str | None:
        data = self.coordinator.data
        status = data.status.get(self._sid) if data else None
        conn = status.connectors.get(self._cid) if status else None
        if conn is None:
            return None
        field_name = "charging_state" if self._key == "connector_charging_state" else "status"
        return _enum(self._key, conn.get(field_name))
