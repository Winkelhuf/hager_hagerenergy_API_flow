"""Tests der Auswertungslogik (Beispielantworten laut OpenAPI v1.0.0)."""

from __future__ import annotations

from datetime import datetime, timedelta, timezone

import pytest

from custom_components.hager_energy_api.parse import (
    as_object,
    current_slot,
    installation_label,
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
    price_at,
    remaining,
    total,
)

UTC = timezone.utc


def test_live_signs_and_house_consumption() -> None:
    live = parse_live(
        {
            "time": "2026-09-18T14:50:20Z", "pvProduction": 5350, "gridPower": -2000, "consumption": 4452,
            "batteryChargePower": -454, "batteryStateOfCharge": 82, "production": 5350,
            "meters": [{"id": "1", "power": 500, "meterType": "consumption"}, {"id": "2", "power": 800, "meterType": "production"}],
            "chargingStations": [{"id": "3", "power": 3500, "solarPower": 1500}],
        }
    )
    assert live.grid_export == 2000 and live.grid_import == 0
    assert live.battery_discharge == 454
    assert live.house_consumption == 452


def test_forecast_remaining() -> None:
    start = datetime(2026, 12, 3, tzinfo=UTC)
    data = {"values": [{"startPeriod": (start + timedelta(hours=i)).isoformat(), "pvProduction": v} for i, v in enumerate([0, 1000, 2000])]}
    slots = parse_forecast(data, "pvProduction")
    assert total(slots) == 3000
    now = start + timedelta(hours=1, minutes=30)
    assert current_slot(slots, now).value == 1000
    assert remaining(slots, now) == pytest.approx(2500)


def test_prices_and_pv_config() -> None:
    prices = parse_prices({"type": "dynamic", "values": [
        {"startPeriod": "2026-12-03T10:00:00Z", "endPeriod": "2026-12-03T10:15:00Z", "netKwhPrice": 0.21}]})
    assert price_at(prices.points, datetime(2026, 12, 3, 10, 5, tzinfo=UTC)).net == 0.21
    cfg = parse_pv_config({"installedPVCapacity": 9800, "gridConnectionPower": 30000, "fuseCurrentRating": 50,
                           "gridFeedLimit": {"limitType": "no_limit"}})
    assert not cfg.limited and cfg.fuse_current_rating == 50


def test_installation_without_personal_data() -> None:
    info = parse_installation({"id": 1, "name": "Zuhause", "brand": "hager", "status": "ok",
                               "address": {"city": "X"}, "owner": {"id": 5, "type": "user"}})
    assert info.name == "Zuhause" and info.status == "ok"
    assert not hasattr(info, "address")
    assert installation_label({"id": 1, "name": "Zuhause", "address": {"city": "X"}}) == "1 – Zuhause"


def test_energy_totals() -> None:
    assert parse_energy_totals({"totals": {"pvProduction": 1000, "gridFeedIn": 200}})["pvProduction"] == 1000
    summed = parse_energy_totals({"values": [{"pvProduction": 1, "consumption": 2}, {"pvProduction": 3}]})
    assert summed["pvProduction"] == 4 and summed["consumption"] == 2 and summed["gridFeedIn"] is None
    assert parse_energy_totals([]) == {}


def test_emergency() -> None:
    devices = parse_emergency({"devices": [{
        "status": "island_state", "startOnOnePhaseFailure": True, "delay": 5, "reserve": 3000, "deviceId": "123-0",
        "chargingStationsOperation": {"chargingAllowed": False, "startChargePower": 1400, "maxChargePower": 2300}}]})
    assert devices[0].island and devices[0].reserve == 3000 and devices[0].charging_allowed is False


def test_devices_and_measurements() -> None:
    devs = parse_devices([
        {"id": "1-0", "type": "battery", "serialNumber": "S1", "productName": "XEM3", "status": "ok",
         "pairingState": "paired", "capacity": 10000, "maxChargePower": 5000, "gridChargeMode": "ai"},
        {"id": "1-1", "type": "home_power_station", "productName": "HPS",
         "inverter": {"acPower": 10000, "phases": 3}, "battery": {"capacity": 15000}},
        {"type": "meter"},
    ])
    assert len(devs) == 2
    assert devs[0].details == {"capacity": 10000, "maxChargePower": 5000, "gridChargeMode": "ai"}
    assert devs[1].details["inverter_acPower"] == 10000 and devs[1].details["battery_capacity"] == 15000

    meter = parse_measurements("meter", {"power": 10, "phases": [{"number": 1, "power": 4}], "time": "2026-12-04T10:00:00Z"})
    assert meter["power"] == 10 and meter["phase_1_power"] == 4 and meter["measured_at"] is not None
    inv = parse_measurements("inverter", {"pvInput": [{"id": 1, "voltage": 400.5, "power": 2000}],
                                          "outputPower": {"totalPower": 1900, "phases": [{"number": 2, "power": 600, "voltage": 231}]}})
    assert inv["pv_1_power"] == 2000 and inv["pv_1_voltage"] == 400.5 and inv["output_phase_2_voltage"] == 231
    hps = parse_measurements("home_power_station", {"battery": {"chargePower": -100, "stateOfCharge": 50},
                                                    "gridMeter": {"power": 300, "phases": []},
                                                    "additionalMeters": [{"power": 77}]})
    assert hps["charge_power"] == -100 and hps["grid_power"] == 300 and hps["additional_1_power"] == 77


def test_charging_stations_status_sessions_ocpp() -> None:
    stations = parse_charging_stations([{"id": 7, "serialNumber": "W", "model": "witty", "vendorName": "Hager",
                                         "mode": "standalone", "evses": [{"evseId": "E1", "connectors": [{"id": "1", "type": "c_type_2"}]}]}])
    assert stations[0].label == "Hager witty" and stations[0].connectors[0].id == "1"
    status = parse_station_status({"chargeMode": "sunmode", "evses": [{"evseId": "E1", "connectors": [
        {"id": "1", "chargingState": "charging", "status": "occupied"}]}]})
    assert status.connectors["1"]["charging_state"] == "charging"
    session = latest_session([
        {"id": 1, "status": "completed", "startDate": "2026-12-01T10:00:00Z", "energyCharged": 5000},
        {"id": 2, "status": "completed", "startDate": "2026-12-03T10:00:00Z", "energyCharged": 7000},
    ])
    assert session.id == 2
    assert latest_session([]) is None
    ocpp = parse_ocpp({"uri": "wss://user:geheim@ocpp.example.com/path/token", "authenticationType": "basic",
                       "secureProfile": True, "allowLocalCharge": False,
                       "basicAuthentication": {"username": "u", "password": "p"}})
    assert ocpp.host == "wss://ocpp.example.com"  # keine Zugangsdaten, kein Pfad
    assert not hasattr(ocpp, "password")


def test_as_object_accepts_lists() -> None:
    assert as_object([{"values": [1]}]) == {"values": [1]}
    assert as_object("x") == {}


def test_real_api_field_names() -> None:
    """Abweichungen der echten API von der Spezifikation (Diagnose vom 05.12.2026)."""
    cfg = parse_pv_config({"installedPVCapacity": 14620, "gridConnectionPower": 14620, "fuseMaxCurrent": 40,
                           "gridFeedLimit": {"limitType": "limited_percentage", "limitToPercentage": 82,
                                             "limitBasedOn": "pv_capacity"}})
    assert cfg.fuse_current_rating == 40 and cfg.limit_percentage == 82
    devs = parse_devices([{"id": "201709", "type": "home_power_station", "productName": "XCM", "paringState": "paired"}])
    assert devs[0].pairing_state == "paired"


def test_meter_energy_from_history() -> None:
    """Zähler in der Energiehistorie (Feld "meter"), Netzzähler als Saldo."""
    from custom_components.hager_energy_api.parse import METERS_KEY, meter_group, meter_label

    data = {
        "totals": {
            "pvProduction": 1202,
            "meter": [
                {"id": "322337012186-0", "energy": -15384, "meterType": "grid"},
                {"id": "322337012186-1", "energy": 4398, "meterType": "consumption"},
            ],
        }
    }
    meters = parse_energy_totals(data)[METERS_KEY]
    assert meters["322337012186-1"] == {"energy": 4398, "meter_type": "consumption"}
    assert meters["322337012186-0"]["energy"] == -15384
    # ohne totals: Summe über die Einzelwerte
    summed = parse_energy_totals({"values": [
        {"pvProduction": 1, "meter": [{"id": "x-1", "energy": 10, "meterType": "consumption"}]},
        {"pvProduction": 2, "meter": [{"id": "x-1", "energy": 5, "meterType": "consumption"}]},
    ]})
    assert summed[METERS_KEY]["x-1"]["energy"] == 15
    assert meter_group("consumption_external") == "consumption" and meter_group("grid") == "grid"
    assert meter_label("322337012186-1") == "1" and meter_label("abc") == "abc"
