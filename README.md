# Hager Energy API — Home Assistant Integration

[![Home Assistant](https://img.shields.io/badge/Home%20Assistant-2025.12%2B-blue.svg)](https://www.home-assistant.io/)
[![License](https://img.shields.io/badge/license-MIT-green.svg)](LICENSE)
![Status](https://img.shields.io/badge/status-beta-orange.svg)

🌐 **English** | [Deutsch](README.de.md)

> [!WARNING]
> **Beta (0.1.x):** This integration is new and not yet fully tested on many installations. Expect changes to entities and behaviour until 1.0. Please report problems via [Issues](https://github.com/Winkelhuf/hager_hagerenergy_API_flow/issues) and attach the diagnostics download.

Home Assistant integration for the **official REST API of Hager Energy** ([developer.hagerenergy.com](https://developer.hagerenergy.com)). It uses a personal API client from the customer portal and needs **no Modbus access** – for Hager flow installations.

> [!NOTE]
> For local Modbus access (every 5 s, additional meters at the energy manager, wallbox control) use the separate integration [ha-hager-flow](https://github.com/Winkelhuf/ha-hager-flow). Both can run side by side.

---

## 📋 Features

- 📡 **All endpoints of API v1** – read as entities or actions, write as entities and actions with confirmation.
- ⚡ **Live energy flows** every 30 s: PV, grid (import/feed-in), battery, consumption, house consumption, per charging station and meter.
- 🧩 **One Home Assistant device per API device** (home power station, inverter, battery, meter, charging station) with measurements, status and master data.
- 🔋 **Energy dashboard**: energy counters today, month, year and total (`total_increasing`) straight from the API.
- ☀️ **Forecasts**: PV forecast for today and tomorrow; AI360 consumption forecast (AI360 only).
- 💶 **Dynamic electricity prices** for today and tomorrow, chart-ready as attributes (e.g. ApexCharts).
- 🆘 **Emergency power**: status incl. island operation (every 5 min), reserve, delay, charging during emergency power.
- 🚗 **Charging stations** (e-mobility, "coming soon" according to Hager): charge mode, state per connector, last session, OCPP (standalone wallboxes).
- 🛡️ **Secure**: fixed HTTPS hosts, secret never logged or shown, write access disabled by default or requiring `confirm: true`.
- 🌍 **English, German, French, Dutch**.

---

## 🚀 Installation

### Via HACS (custom repository)
1. HACS → ⋮ → **Custom repositories** → `https://github.com/Winkelhuf/hager_hagerenergy_API_flow`, type **Integration**.
2. Install **Hager Energy API** and **restart** Home Assistant.

### Manual
Copy `custom_components/hager_energy_api` to `/config/custom_components/` and restart Home Assistant.

---

## ⚙️ Setup

Hager's official guide is at **[developer.hagerenergy.com](https://developer.hagerenergy.com/)** (Getting started → Onboarding / Authentication).

### 1. Allow API usage in Hager flow
In the Hager flow portal ([flow.hager.com](https://flow.hager.com)) open **Rechteverwaltung** (permission management) and tick **API Zugriff** (API access) for the user. Write functions additionally need the **Schreiben** (write) permission.

> [!NOTE]
> Not every area can be changed by every user. The **grid feed-in limit**, for example, can only be changed by an **installer** – with an owner account the integration reads the value but cannot set it. To set the feed-in limit from Home Assistant you need the API access of an installer account with API access **and** write permission for the installation.

![Permission management in Hager flow: enable API access for the user](docs/images/rechteverwaltung-api-zugriff.png)

### 2. Create an API client with secret
In the **user profile** ([flow.hager.com/user](https://flow.hager.com/user)) scroll down and create an **API access**. You get a **client ID** and a **client secret**.

In the section **API Zugang** (API access) click **+ Erstellen** (create). Access to an installation must be granted by its owner (step 1).

![User profile in Hager flow: section API access with “+ Erstellen”](docs/images/nutzerprofil-api-zugang.png)

> [!IMPORTANT]
> The **client secret is shown only once** when it is created – store it safely right away, e.g. in a password manager. If it is lost, delete the API access in the profile and create a new one; then sign in to Home Assistant with the new client ID and secret.

### 3. Set up in Home Assistant
1. **Settings → Devices & Services → Add integration → Hager Energy API**.
2. Enter **client ID** and **client secret**. If the client can access several installations, pick one; add each further installation as its own entry.

If the API later rejects the credentials (API access deleted or renewed in the portal), Home Assistant asks you to **sign in again** – enter the new client ID and secret there.

---

## 🔄 Refresh intervals

| Data | Interval |
|---|---|
| Live energy flows, measurements of all devices | 30 s |
| Charging stations: status (sessions every 5 min, OCPP hourly) | 60 s |
| Emergency power settings and status | 5 min |
| Energy today + total counters | 15 min |
| AI360 consumption forecast | 15 min |
| PV forecast, electricity prices, PV configuration, installation master data, energy month/year | 1 h |
| Device and charging station lists | 6 h |

Each sub-request is isolated: if one fails, the others keep their values. During short outages live values keep their last state for up to 2 minutes, everything else for up to 3 hours. Errors of single requests appear as attribute `api_error` on the sensor and as a warning in the log.

---

## 📊 Entities

### Device "Installation"
| Entity | Unit | Notes |
|---|---|---|
| PV power, Total production, External production¹ | W | |
| Grid power | W | > 0 import, < 0 feed-in |
| Grid import, Grid feed-in | W | split, always ≥ 0 |
| Total consumption, House consumption, Direct PV consumption | W | house = consumption − charging stations − consumption meters |
| Battery power, Battery charging/discharging, Battery state of charge | W / % | > 0 charging, < 0 discharging |
| Charge point *‹no›* power/solar power, Meter *‹id›* power | W | from the live energy flows; a wallbox with two charge points (e.g. Witty duo) shows two |
| *‹value›* today / total (PV production, consumption, grid import, grid feed-in, battery charge/discharge) | kWh | for the energy dashboard |
| *‹value›* this month / this year, total production, external production, direct PV consumption | kWh | ¹ |
| Consumption meter / Production meter *‹no›* energy today / this month¹ / this year¹ / total | kWh | meters at the energy manager from the API's energy history (every 15 min or hourly) |
| Grid meter *‹no›* balance today / this month¹ / this year¹ / total | kWh | balance, negative = import |
| PV forecast today/tomorrow, remaining today, current hour | kWh / Wh | attribute `forecast` |
| Consumption forecast today / remaining today (AI360) | kWh | AI360 only |
| Electricity price, minimum/maximum today | ct/kWh | attributes `today`, `tomorrow`, `tariff`, `taxes`, `grid_fees` |
| Installed PV capacity, Grid connection power, Main fuse rating, Grid feed-in limit | W / A / % | diagnostic |
| Installation status, Installation date, Last measurement | | diagnostic |
| **Set grid feed-in limit** | % | number, ¹ – see [Write access](#-write-access) |

¹ disabled by default

### Per API device (home power station, inverter, battery, meter, charging station)
- **Measurements** – depending on the device: power (total, L1–L3¹), battery power, state of charge, PV string power/voltage¹, AC output power/voltage per phase¹, grid power, additional meters, min./max. power¹, active phases¹.
- **Master data** (diagnostic): status, pairing state, installation date, capacity, max. charge/discharge power, grid charging mode, nominal AC power, phases, charge mode, meter type.
- **Emergency power** (on the related device): status, **emergency power operation** (binary sensor, on during island operation), reserve, delay, start on single-phase failure, charging allowed, start/max. charge power, charging capacity.

### Per charging station (e-mobility)
Charge mode, operating mode, charging state and status per connector, last session (energy, solar energy, discharged energy¹, cost, status, start, end), OCPP authentication/security profile/local charging (standalone wallboxes only), buttons **start/stop charging**¹.

Entities are only created for data the API actually returns for your installation. New devices appear automatically (device list every 6 h).

---

## ✍️ Write access

| Function | Entity | Action |
|---|---|---|
| Grid feed-in limit (percentage or no limit) | number "Set grid feed-in limit"¹ | `hager_energy_api.set_feed_in_limit` |
| Start / stop charging | buttons per connector¹ | `start_charging`, `stop_charging` |
| Set OCPP connection | – | `set_ocpp_connection` |
| Delete OCPP connection | – | `delete_ocpp_connection` |

All write actions require **`confirm: true`** – nothing is sent without explicit confirmation.

> [!WARNING]
> The **grid feed-in limit** can only be changed with an installer account (see setup) and can be a requirement of your grid operator (e.g. 60/70 % rule or feed-in contract). Only change it if you are allowed to. **Delete OCPP connection** disconnects a standalone wallbox from its backend and cannot be undone. The e-mobility endpoints are still marked "coming soon" by Hager.

## 🔎 Read actions

Return the raw API data as response (Developer tools → Actions → "Return response", or `response_variable` in scripts):

| Action | Content |
|---|---|
| `get_energy_history` | energy values of a day, week, month, year or total, optional resolution |
| `get_device_measurement_history` | measurement history of a device (default: last 24 h) |
| `get_charging_sessions` | charging sessions filtered by station, status and period |

```yaml
action: hager_energy_api.get_energy_history
data:
  config_entry_id: "<select entry>"
  period: monthly
  value: "2026-12"
  resolution: daily
response_variable: energy
```

---

## 📈 Chart example (ApexCharts)

```yaml
type: custom:apexcharts-card
graph_span: 2d
span:
  start: day
header:
  show: true
  title: Electricity price
series:
  - entity: sensor.hager_energy_electricity_price   # adjust to your installation name
    type: column
    unit: ct/kWh
    data_generator: |
      const all = [...(entity.attributes.today || []), ...(entity.attributes.tomorrow || [])];
      return all.map(p => [new Date(p.start).getTime(), p.price]);
```

The lists `today`, `tomorrow` and `forecast` are **not written to the recorder**.

---

## 🛡️ Security & privacy

- Only `auth.hagerenergy.com` and `api.hagerenergy.com` are contacted, always via HTTPS. The hosts are fixed in code and cannot be configured.
- The client secret is stored only in the Home Assistant config entry, is **never logged** and **never shown** in forms. Access tokens (valid 5 min) are kept in memory only.
- Device IDs from the API are validated or URL-encoded before they become part of an address; API data cannot create a different path.
- Address, owner and user data of the installation are **not** taken over; the user endpoints (`/users`) are deliberately not used.
- OCPP username and password are neither shown nor logged; for the OCPP server only scheme and host are shown.
- The diagnostics download (Devices & Services → Hager Energy API → ⋮) contains the last raw responses per endpoint – credentials, address and personal data are redacted.
- If the secret has leaked: **delete the client in the portal**, create a new one, sign in again in Home Assistant.

---

## ⚠️ Known limitations

- Only the **production system** (`api.hagerenergy.com`) is supported.
- **Additional meters at the energy manager** (Modbus RTU) are only provided in the API's **energy history** (energy per period), not as live power. For live values of these meters use [Hager flow Modbus + Cloud](https://github.com/Winkelhuf/ha-hager-flow).
- The API delivers the **electricity price in ct/kWh** (net; taxes and grid fees as attributes when provided). Tomorrow's prices only after the day-ahead auction (around 13:00) – before that the API answers with an error, which the integration ignores.
- After **setting the feed-in limit** the API only accepts the command (HTTP 202); the integration reads the PV configuration again after 15 s, 1 min and 3 min and logs a warning if the value has not arrived.
- **Rate limits** are not documented; the intervals are deliberately moderate.

---

## Built with AI

This repository was developed with significant assistance from AI coding assistants (Claude). Tests and checks improve verifiability but do not guarantee correctness.

## Disclaimer

This integration is not affiliated with or endorsed by Hager. Use at your own risk.

## 📜 License

MIT – see [LICENSE](LICENSE).
