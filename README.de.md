# Hager Energy API – Home-Assistant-Integration

[![Home Assistant](https://img.shields.io/badge/Home%20Assistant-2025.12%2B-blue.svg)](https://www.home-assistant.io/)
[![License](https://img.shields.io/badge/license-MIT-green.svg)](LICENSE)
![Status](https://img.shields.io/badge/status-beta-orange.svg)

🌐 [English](README.md) | **Deutsch**

> [!WARNING]
> **Beta (0.1.x):** Diese Integration ist neu und noch nicht auf vielen Anlagen vollständig getestet. Bis 1.0 können sich Entitäten und Verhalten noch ändern. Probleme bitte über [Issues](https://github.com/Winkelhuf/hager_hagerenergy_API_flow/issues) melden und den Diagnose-Download anhängen.

Home-Assistant-Integration für die **offizielle REST-API von Hager Energy** ([developer.hagerenergy.com](https://developer.hagerenergy.com)). Sie nutzt einen persönlichen API-Client aus dem Kundenportal und braucht **keinen Modbus-Zugang** – für Hager-flow-Anlagen.

> [!NOTE]
> Für den lokalen Zugriff per Modbus (alle 5 s, Zusatzzähler am Energiemanager, Wallbox-Steuerung) gibt es die getrennte Integration [ha-hager-flow](https://github.com/Winkelhuf/ha-hager-flow). Beide können parallel laufen.

---

## 📋 Funktionen

- 📡 **Alle Endpunkte der API v1** – lesend als Entitäten bzw. Dienste, schreibend als Entitäten und Dienste mit Bestätigung.
- ⚡ **Live-Energieflüsse** alle 30 s: PV, Netz (Bezug/Einspeisung), Batterie, Verbrauch, Hausverbrauch, je Ladestation und Zähler.
- 🧩 **Ein Home-Assistant-Gerät je API-Gerät** (Hauskraftwerk, Wechselrichter, Batterie, Zähler, Ladestation) mit Messwerten, Status und Stammdaten.
- 🔋 **Energie-Dashboard**: Energiezähler heute, Monat, Jahr und gesamt (`total_increasing`) direkt aus der API.
- ☀️ **Prognosen**: PV-Prognose für heute und morgen; AI360-Verbrauchsprognose (nur mit AI360).
- 💶 **Dynamische Strompreise** für heute und morgen, als Attribute diagrammfertig (z. B. ApexCharts).
- 🆘 **Notstrom**: Status inkl. Inselbetrieb (alle 5 min), Reserve, Verzögerung, Laden im Notstrom.
- 🚗 **Ladestationen** (E-Mobility, laut Hager „coming soon“): Lademodus, Zustand je Ladepunkt, letzter Ladevorgang, OCPP (eigenständige Wallboxen).
- 🛡️ **Sicher**: feste HTTPS-Hosts, Secret wird nie geloggt oder angezeigt, Schreibzugriffe standardmäßig aus bzw. nur mit `confirm: true`.
- 🌍 **Deutsch, Englisch, Französisch, Niederländisch**.

---

## 🚀 Installation

### Über HACS (benutzerdefiniertes Repository)
1. HACS → ⋮ → **Benutzerdefinierte Repositories** → `https://github.com/Winkelhuf/hager_hagerenergy_API_flow`, Typ **Integration**.
2. **Hager Energy API** installieren und Home Assistant **neu starten**.

### Manuell
Den Ordner `custom_components/hager_energy_api` nach `/config/custom_components/` kopieren und Home Assistant neu starten.

---

## ⚙️ Einrichtung

Die offizielle Anleitung von Hager steht auf **[developer.hagerenergy.com](https://developer.hagerenergy.com/)** (Getting started → Onboarding / Authentication).

### 1. API-Nutzung in Hager flow erlauben
Im Hager-flow-Portal ([flow.hager.com](https://flow.hager.com)) unter **Rechteverwaltung** beim gewünschten Benutzer **API Zugriff** anhaken. Für Schreibfunktionen braucht der Benutzer zusätzlich das Recht **Schreiben**.

> [!NOTE]
> Nicht jeder Bereich darf von jedem Benutzer geändert werden. Das **Einspeiselimit** z. B. kann nur ein **Installateur** ändern – über einen Eigentümer-Zugang liest die Integration den Wert, setzen lässt er sich nicht. Wer das Einspeiselimit über Home Assistant setzen möchte, braucht einen API-Zugang eines Installateur-Kontos mit API Zugriff **und** Schreibrecht auf die Anlage.

![Rechteverwaltung in Hager flow: API Zugriff für den Benutzer freischalten](docs/images/rechteverwaltung-api-zugriff.png)

### 2. API-Client mit Secret anlegen
Im **Benutzerprofil** ([flow.hager.com/user](https://flow.hager.com/user)) nach unten scrollen und einen **API-Zugang** erstellen. Angezeigt werden **Client-ID** und **Client-Secret**.

Im Abschnitt **API Zugang** auf **+ Erstellen** klicken. Der Zugriff auf eine Anlage muss vom Eigentümer der Anlage freigegeben sein (Schritt 1).

![Nutzerprofil in Hager flow: Abschnitt API Zugang mit „+ Erstellen“](docs/images/nutzerprofil-api-zugang.png)

> [!IMPORTANT]
> Das **Client-Secret wird nur ein einziges Mal** beim Erstellen angezeigt – sofort sicher ablegen, z. B. im Passwortmanager. Ist es verloren gegangen, den API-Zugang im Profil löschen und einen neuen anlegen; mit der neuen Client-ID und dem neuen Secret meldest du dich dann in Home Assistant an.

### 3. In Home Assistant einrichten
1. **Einstellungen → Geräte & Dienste → Integration hinzufügen → Hager Energy API**.
2. **Client-ID** und **Client-Secret** eintragen. Hat der Client Zugriff auf mehrere Anlagen, wählst du eine aus; jede weitere Anlage fügst du als eigenen Eintrag hinzu.

Lehnt die API die Zugangsdaten später ab (API-Zugang im Portal gelöscht oder erneuert), fordert Home Assistant zur **erneuten Anmeldung** auf – dort die neue Client-ID und das neue Secret eintragen.

---

## 🔄 Abfrageintervalle

| Daten | Intervall |
|---|---|
| Live-Energieflüsse, Messwerte aller Geräte | 30 s |
| Ladestationen: Status (Ladevorgänge alle 5 min, OCPP stündlich) | 60 s |
| Notstrom-Einstellungen und -Status | 5 min |
| Energie heute + Gesamtzähler | 15 min |
| AI360-Verbrauchsprognose | 15 min |
| PV-Prognose, Strompreise, PV-Konfiguration, Anlagen-Stammdaten, Energie Monat/Jahr | 1 h |
| Geräte- und Ladestationslisten | 6 h |

Jede Teilabfrage ist einzeln abgesichert: Scheitert eine, behalten die anderen ihre Werte. Bei kurzen Störungen bleiben Live-Werte bis zu 2 Minuten, alles andere bis zu 3 Stunden auf dem letzten Stand. Fehler einzelner Abfragen stehen als Attribut `api_error` am Sensor und als Warnung im Protokoll.

---

## 📊 Entitäten

### Gerät „Anlage“
| Entität | Einheit | Hinweise |
|---|---|---|
| PV-Leistung, Erzeugung gesamt, Externe Erzeugung¹ | W | |
| Netzleistung | W | > 0 Bezug, < 0 Einspeisung |
| Netzbezug, Netzeinspeisung | W | aufgeteilt, immer ≥ 0 |
| Verbrauch gesamt, Hausverbrauch, PV-Direktverbrauch | W | Hausverbrauch = Verbrauch − Ladestationen − Verbrauchszähler |
| Batterieleistung, Batterie Ladung/Entladung, Batterie-Ladezustand | W / % | > 0 Laden, < 0 Entladen |
| Ladepunkt *‹Nr›* Leistung/Solarleistung, Zähler *‹ID›* Leistung | W | aus den Live-Energieflüssen; eine Wallbox mit zwei Ladepunkten (z. B. Witty duo) erscheint doppelt |
| *‹Wert›* heute / gesamt (PV-Erzeugung, Verbrauch, Netzbezug, Netzeinspeisung, Batterieladung/-entladung) | kWh | fürs Energie-Dashboard |
| *‹Wert›* Monat / Jahr, Erzeugung gesamt, Externe Erzeugung, PV-Direktverbrauch | kWh | ¹ |
| Verbrauchszähler / Erzeugungszähler *‹Nr›* Energie heute / Monat¹ / Jahr¹ / gesamt | kWh | Zähler am Energiemanager aus der Energiehistorie der API (alle 15 min bzw. stündlich) |
| Netzzähler *‹Nr›* Saldo heute / Monat¹ / Jahr¹ / gesamt | kWh | Saldo, negativ = Bezug |
| PV-Prognose heute/morgen, Rest heute, aktuelle Stunde | kWh / Wh | Attribut `forecast` |
| Verbrauchsprognose heute / Rest heute (AI360) | kWh | nur mit AI360 |
| Strompreis, Minimum/Maximum heute | ct/kWh | Attribute `today`, `tomorrow`, `tariff`, `taxes`, `grid_fees` |
| Installierte PV-Leistung, Netzanschlussleistung, Absicherung Hausanschluss, Einspeiselimit | W / A / % | Diagnose |
| Anlagenstatus, Installationsdatum, Letzter Messwert | | Diagnose |
| **Einspeiselimit setzen** | % | Number, ¹ – siehe [Schreibzugriffe](#-schreibzugriffe) |

¹ standardmäßig deaktiviert

### Je API-Gerät (Hauskraftwerk, Wechselrichter, Batterie, Zähler, Ladestation)
- **Messwerte** – je nach Gerät: Leistung (gesamt, L1–L3¹), Batterieleistung, Ladezustand, PV-String-Leistung/-Spannung¹, AC-Ausgangsleistung/-Spannung je Phase¹, Netzleistung, Zusatzzähler, min./max. Leistung¹, aktive Phasen¹.
- **Stammdaten** (Diagnose): Status, Kopplungsstatus, Installationsdatum, Kapazität, max. Lade-/Entladeleistung, Netzlade-Modus, AC-Nennleistung, Phasen, Lademodus, Zählertyp.
- **Notstrom** (am zugehörigen Gerät): Notstromstatus, **Notstrombetrieb** (Binärsensor, an bei Inselbetrieb), Reserve, Verzögerung, Notstrom bei Ausfall einer Phase, Laden im Notstrom erlaubt, Start-/Maximalleistung, Ladekapazität.

### Je Ladestation (E-Mobility)
Lademodus, Betriebsart, Ladezustand und Status je Ladepunkt, letzter Ladevorgang (Energie, Solarenergie, entladene Energie¹, Kosten, Status, Beginn, Ende), OCPP-Authentifizierung/-Sicherheitsprofil/lokales Laden (nur eigenständige Wallboxen), Buttons **Laden starten/stoppen**¹.

Entitäten entstehen nur für Daten, die die API für deine Anlage tatsächlich liefert. Neue Geräte erscheinen automatisch (Geräteliste alle 6 h).

---

## ✍️ Schreibzugriffe

| Funktion | Entität | Dienst |
|---|---|---|
| Einspeiselimit (Prozent oder kein Limit) | Number „Einspeiselimit setzen“¹ | `hager_energy_api.set_feed_in_limit` |
| Laden starten / stoppen | Buttons je Ladepunkt¹ | `start_charging`, `stop_charging` |
| OCPP-Verbindung setzen | – | `set_ocpp_connection` |
| OCPP-Verbindung löschen | – | `delete_ocpp_connection` |

Alle schreibenden Dienste verlangen **`confirm: true`** – ohne ausdrückliche Bestätigung wird nichts gesendet.

> [!WARNING]
> Das **Einspeiselimit** lässt sich nur mit einem Installateur-Zugang ändern (siehe Einrichtung) und kann eine Vorgabe deines Netzbetreibers sein (z. B. 60-/70-%-Regel oder Einspeisevertrag). Ändere es nur, wenn du das darfst. **OCPP-Verbindung löschen** trennt eine eigenständige Wallbox von ihrem Backend und lässt sich nicht rückgängig machen. Die E-Mobility-Endpunkte sind bei Hager noch als „coming soon“ markiert.

## 🔎 Lesende Dienste

Liefern die Rohdaten der API als Antwort (Entwicklerwerkzeuge → Aktionen → „Antwort zurückgeben“ bzw. `response_variable` in Skripten):

| Dienst | Inhalt |
|---|---|
| `get_energy_history` | Energiewerte eines Tages, einer Woche, eines Monats, Jahres oder gesamt, optional mit Auflösung |
| `get_device_measurement_history` | Messwert-Historie eines Geräts (Standard: letzte 24 h) |
| `get_charging_sessions` | Ladevorgänge mit Filter nach Ladestation, Status und Zeitraum |

Beispiel:

```yaml
action: hager_energy_api.get_energy_history
data:
  config_entry_id: "<Eintrag auswählen>"
  period: monthly
  value: "2026-12"
  resolution: daily
response_variable: energie
```

---

## 📈 Diagramm-Beispiel (ApexCharts)

```yaml
type: custom:apexcharts-card
graph_span: 2d
span:
  start: day
header:
  show: true
  title: Strompreis
series:
  - entity: sensor.hager_energy_strompreis   # Entitäts-ID je nach Anlagenname anpassen
    type: column
    unit: ct/kWh
    data_generator: |
      const all = [...(entity.attributes.today || []), ...(entity.attributes.tomorrow || [])];
      return all.map(p => [new Date(p.start).getTime(), p.price]);
```

Die Listen `today`, `tomorrow` und `forecast` werden **nicht im Recorder** gespeichert.

---

## 🛡️ Sicherheit & Datenschutz

- Angesprochen werden ausschließlich `auth.hagerenergy.com` und `api.hagerenergy.com`, immer per HTTPS. Die Adressen sind fest im Code und nicht konfigurierbar.
- Das Client-Secret liegt nur im Konfigurationseintrag von Home Assistant, wird **nie geloggt** und in Formularen **nie angezeigt**. Access-Tokens (5 min gültig) liegen nur im Arbeitsspeicher.
- Geräte-IDs aus der API werden geprüft bzw. URL-kodiert, bevor sie in eine Adresse kommen; aus API-Daten kann kein anderer Pfad entstehen.
- Adresse, Besitzer und Benutzerdaten der Anlage werden **nicht** übernommen; die Benutzer-Endpunkte (`/users`) nutzt die Integration bewusst nicht.
- OCPP-Benutzername und -Passwort werden weder angezeigt noch protokolliert; vom OCPP-Server wird nur Schema und Host angezeigt.
- Der Diagnose-Download (Geräte & Dienste → Hager Energy API → ⋮) enthält die letzten Rohantworten je Endpunkt – Zugangsdaten, Adress- und Personendaten sind geschwärzt.
- Ist das Secret in falsche Hände geraten: **Client im Portal löschen**, neuen anlegen, in Home Assistant neu anmelden.

---

## ⚠️ Bekannte Einschränkungen

- Nur das **Produktivsystem** (`api.hagerenergy.com`) wird unterstützt.
- **Zusatzzähler am Energiemanager** (Modbus RTU) liefert die API nur in der **Energiehistorie** (Energie je Zeitraum), nicht als Live-Leistung. Für Live-Werte dieser Zähler: [Hager flow Modbus + Cloud](https://github.com/Winkelhuf/ha-hager-flow).
- Die API liefert den **Strompreis in ct/kWh** (netto; Steuern und Netzentgelte als Attribute, sofern geliefert). Preise für morgen gibt es erst nach der Day-Ahead-Auktion (gegen 13 Uhr) – vorher antwortet die API mit einem Fehler, den die Integration ignoriert.
- Nach dem **Setzen des Einspeiselimits** nimmt die API den Befehl nur an (HTTP 202); die Integration liest die PV-Konfiguration nach 15 s, 1 min und 3 min erneut und schreibt eine Warnung ins Protokoll, wenn der Wert nicht angekommen ist.
- **Abfragelimits** sind nicht dokumentiert; die Intervalle sind bewusst moderat.

---

## Mit KI entwickelt

Dieses Repository wurde mit umfangreicher Unterstützung durch KI-Assistenten (Claude) entwickelt. Tests und Prüfungen erhöhen die Nachvollziehbarkeit, garantieren aber keine Fehlerfreiheit.

## Haftungsausschluss

Diese Integration steht in keiner Verbindung zu Hager und wird von Hager nicht unterstützt. Nutzung auf eigene Gefahr.

## 📜 Lizenz

MIT – siehe [LICENSE](LICENSE).
