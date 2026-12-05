"""Konstanten der Integration „Hager Energy API“ (https://developer.hagerenergy.com)."""
from __future__ import annotations

from datetime import timedelta
from typing import Final

DOMAIN: Final = "hager_energy_api"
VERSION: Final = "0.1.1"

CONF_CLIENT_ID: Final = "client_id"
CONF_CLIENT_SECRET: Final = "client_secret"
CONF_INSTALLATION_ID: Final = "installation_id"

# Feste Adressen des Produktivsystems – bewusst nicht konfigurierbar, damit Client-ID
# und Secret nie an einen anderen Host geschickt werden können.
API_BASE_URL: Final = "https://api.hagerenergy.com"
TOKEN_URL: Final = "https://auth.hagerenergy.com/realms/customer/protocol/openid-connect/token"
PORTAL_URL: Final = "https://flow.hager.com/user"

TOKEN_REFRESH_MARGIN = timedelta(seconds=30)  # Token gilt 300 s, so viel früher erneuern
REQUEST_TIMEOUT: Final = 20  # Sekunden je Anfrage

# Abfrageintervalle
LIVE_INTERVAL = timedelta(seconds=30)  # Energieflüsse + Gerätemesswerte
EMOBILITY_INTERVAL = timedelta(seconds=60)  # Ladestationen: Status, Ladevorgang
EMERGENCY_INTERVAL = timedelta(minutes=5)  # Notstrom-Status (Inselbetrieb)
ENERGY_INTERVAL = timedelta(minutes=15)  # Energie heute + Gesamtzähler
FORECAST_INTERVAL = timedelta(minutes=15)  # AI360-Verbrauchsprognose
HOURLY_INTERVAL = timedelta(hours=1)  # PV-Prognose, Preise, Stammdaten, Monat/Jahr
DEVICE_LIST_REFRESH = timedelta(hours=6)  # Geräte- und Ladestationslisten

# So lange werden Lesefehler überbrückt (letzter Stand bleibt sichtbar)
FAST_MAX_ERROR = timedelta(minutes=2)
SLOW_MAX_ERROR = timedelta(hours=3)

PV_FORECAST_DAYS: Final = 2  # heute + morgen (die API lehnt spätere Tage ab)

DEVICE_TYPES: Final = frozenset({"home_power_station", "inverter", "meter", "battery", "charging_station"})
CONSUMPTION_METER_TYPES: Final = frozenset({"consumption", "consumption_external"})

# Einspeiselimit
LIMIT_TYPE_PERCENTAGE: Final = "limited_percentage"
LIMIT_TYPE_NONE: Final = "no_limit"
LIMIT_BASED_ON_PV: Final = "pv_capacity"
LIMIT_BASED_ON_GRID: Final = "grid_connection_power"
LIMIT_BASES: Final = (LIMIT_BASED_ON_PV, LIMIT_BASED_ON_GRID)

# OCPP
OCPP_AUTH_TYPES: Final = ("no_authentication", "basic", "certificate")

# Dienste
SERVICE_SET_FEED_IN_LIMIT: Final = "set_feed_in_limit"
SERVICE_START_CHARGING: Final = "start_charging"
SERVICE_STOP_CHARGING: Final = "stop_charging"
SERVICE_SET_OCPP: Final = "set_ocpp_connection"
SERVICE_DELETE_OCPP: Final = "delete_ocpp_connection"
SERVICE_GET_ENERGY_HISTORY: Final = "get_energy_history"
SERVICE_GET_DEVICE_HISTORY: Final = "get_device_measurement_history"
SERVICE_GET_CHARGING_SESSIONS: Final = "get_charging_sessions"
