# Decisions and Open Items

Single place for what is settled, open, and deferred. The fixed constraints on the existing system are in [VISION.md](VISION.md), section 3.

## 1. Decided

| Topic | Decision |
|---|---|
| Installation | Orion tested on the bench, then installed together with the monitoring hardware, SmartShunt, and Anderson inlet |
| Charger relay | Installed in the same step as the StamPLC. In phase 2 it is switched by local rules only: storage reserve, vehicle check, inverter check. Remote charger commands stay in phase 3. CONTROL.md, section 9 |
| Releases | 1: monitoring plus the charger relay with local rules. 2: remote control, interlock, bypass, heater. 3: automation. PRD.md, section 4 |
| Push provider | Pushover |
| Text alerts | Dropped (2026-12-26). Registration cost and effort are not justified for one recipient. Pushover is the only alert channel |
| Dashboard access | Owner only at launch. View and control roles are still built |
| Starting values | Warning sent again at emergency priority after 30 min without acknowledgement; final status at 10% SOC; arm window 5 min; inverter shutdown at 20% SOC, 10% in emergency mode; storage restart 5 points below target; full charge every 60 days; charge-to-100% request expires after 7 days. All to be tuned from recorded data |
| Pack-offline alarm | None in release 1. Levels are set from the 30-day run |
| Remote mode change | Allowed in phase 2, including to and from storage |
| 60-day full charge | Phase 3. In phase 2, done by hand |
| Trailer link | MQTT over TLS started by the trailer; private certificate authority, certificates on both sides; unique device credential entered at the device |
| Phase 2 relay channel | R2 (coil off = supply permitted) and one external supply relay |
| Survey timing | In parallel with steps M1 to M4 |
| Battery temperature sensor | Ordered with the SmartShunt (ASS000100000) |
| Vehicle charging | Keep the 40 A supply off when a vehicle is already connected, by firmware from phase 2; accept the reverse case |
| Inverter start | Local momentary arm required; remote off always allowed |
| Existing switches | 15 A supply switch and SPST inverter switch stay as local off controls |
| Division of work | StamPLC does most of the work; telemetry goes to the cloud over WiFi/LTE |
| Dashboard login | Cloudflare authentication on an existing domain (name not recorded here) |
| Alerts | Push only, through Pushover |
| Local status page | Read-only, in the first release |
| Alarm levels | MONITORING.md, section 7, as starting points |
| Battery heater | 120 VAC, shore power only, for charging in cold storage |
| Storage | Shore connected, solar disconnected, as an emergency reserve |
| Storage target | 80% in summer, 90% in winter |
| Discharging in storage | Use the base load (modem) only, by holding charging off |
| Cloud stack (M2) | Python 3.9+, one process. Standard library for the web server (WSGI), SQLite, and HTTP calls; `paho-mqtt` for MQTT (2026-12-26, M2) |
| Cloud packages | The only new package is `PyJWT[crypto]>=2.8,<3`, for the Cloudflare login check (2026-12-26, M2) |
| Dashboard build | Static HTML, CSS, and JavaScript modules. No build step, no Node toolchain, no third-party JavaScript. Charts drawn by a small canvas module in this repository (2026-12-26, M2) |
| Broker login | One TLS listener. The device and the cloud service each present a certificate; the common name is the MQTT user. Topic permissions listed one by one (2026-12-26, M2) |
| Dashboard roles | Cloudflare decides who may log in. A list of control addresses in the server's environment gives the control role; other users have the view role. Mode, thresholds, event reports, and acknowledgement need control; live view needs view (2026-12-26, M2) |
| Pushover timing | Emergency: repeat every 60 s, expire after 3,000 s; send again if unacknowledged and still active. Receipt polled every 30 s. One quiet "cleared" message for an alerted alarm. At most 30 messages per hour (2026-12-26, M2) |
| Server uptime check | The service calls a heartbeat address every 5 min while healthy. The owner chooses the external service, which emails when calls stop (2026-12-26, M2) |
| Backup | Nightly SQLite online backup, compressed, 7 local copies, then an upload command set on the server. The owner chooses the destination (2026-12-26, M2) |
| Energy per day and per event | Differences of the device's lifetime totals, interpolated between the two nearest `status` messages; marked "estimated" across an outage (2026-12-26, M2) |
| History kept | All minute records and events, no thinning. Rejected messages: count, reason, and size only, newest 1,000 (2026-12-26, M2) |
| Where M2 stops | Everything proven on a PC with simulated data, plus deployment files and a runbook ([DEPLOY.md](DEPLOY.md)). The owner deploys and runs the go-live checks (2026-12-26, M2) |
| CLAUDE.md project commands | Cloud lines added before the M2 build (2026-12-26, M2) |

## 2. Open decisions

None. The owner answered the items in [PRD.md](PRD.md), section 1, on 2026-12-25.

Still to do, not decisions:

- Buy the Pushover license and set up the phone (MONITORING.md, section 8) before step M2 goes live.
- Do the trailer survey in section 3 while steps M1 to M4 are built.

Items still marked [P] in the design files are design details. None blocks steps M1 to M4 in MONITORING.md.

## 3. Trailer survey

Shapes the control design:

1. Confirm that shore, inverter output, outlets, and the 40 A supply feed share one AC circuit.
2. Inverter model, voltage and current on the SPST remote circuit, and whether a power button on the unit bypasses it.
3. Inverter response if shore is connected while it is running. Get this from the manual or Renogy support; do not test it on the installed system.
4. Best evidence that the inverter is running: remote-switch signal, output current sensor, or SmartShunt data.
5. What else the 15 A switch feeds, and where the heater branch can connect.

Facts to collect:

6. Models of both Renogy pack types: cold-charge limits, built-in heating
7. SRNE model, communication port, and whether it has a battery temperature probe
8. 40 A supply model, input current, and voltage setting
9. LTE modem model, measured power draw, and data plan limit
10. Largest expected vehicle cable length and alternator capacity
11. Summer and winter temperature where the StamPLC will be mounted

Do not commit label photos. They can show serial numbers and location.

## 4. Deferred

| Idea | Status and reason |
|---|---|
| 12 V ventilation fan, 30 to 60 W, as a controllable load | Deferred. Would cool the trailer in summer and drop 10% in about 13 h at 40 W, against 3 to 5 days for the modem alone. Needs weather-protected vents, a fifth output, a shore-present rule, and an independent low-voltage cutoff |
| Per-pack data over RS485 | Later, after a bench test; MONITORING.md, section 3 |
| Automatic storm top-up from weather alerts | Later; manual request comes first |
| Current sensor on the inverter DC cable | Later, if per-load data is wanted |

## 5. Considered and rejected

| Idea | Reason |
|---|---|
| Automatic transfer switch, separate AC battery charger | Outside the fixed constraints |
| 12 V battery-fed heater, also used to discharge | Warms the packs during discharge; a stuck relay could drain the bank |
| Power resistor as a discharge load | Hot surface in an unattended trailer |
| 12 V heater-fan as a discharge load | Adds heat in summer |
| 12 V dehumidifier as a discharge load | Needs a drain; low power |
| Text (SMS) alerts | Sender registration is required for all application texts to US numbers; carrier email-to-text gateways are closed or closing |
| Unattended or automatic inverter start | Could energize outlets or a connected shore cord |
