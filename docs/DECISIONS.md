# Decisions and Open Items

Single place for what is settled, open, and deferred. The fixed constraints on the existing system are in [VISION.md](VISION.md), section 3.

## 1. Decided

| Topic | Decision |
|---|---|
| Installation | Orion tested on the bench, then installed together with the monitoring hardware, SmartShunt, and Anderson inlet |
| Charger relay | Installed in the same step as the StamPLC. In phase 2 it is switched by local rules only: storage reserve, vehicle check, inverter check. Remote charger commands stay in phase 3. CONTROL.md, section 9 |
| Battery temperature sensor | Ordered with the SmartShunt (ASS000100000) |
| Vehicle charging | Keep the 40 A supply off when a vehicle is already connected, by firmware from phase 2; accept the reverse case |
| Inverter start | Local momentary arm required; remote off always allowed |
| Existing switches | 15 A supply switch and SPST inverter switch stay as local off controls |
| Division of work | StamPLC does most of the work; telemetry goes to the cloud over WiFi/LTE |
| Dashboard login | Cloudflare authentication on an existing domain (name not recorded here) |
| Alerts | Push and text |
| Local status page | Read-only, in the first release |
| Alarm levels | MONITORING.md, section 7, as starting points |
| Battery heater | 120 VAC, shore power only, for charging in cold storage |
| Storage | Shore connected, solar disconnected, as an emergency reserve |
| Storage target | 80% in summer, 90% in winter |
| Discharging in storage | Use the base load (modem) only, by holding charging off |

## 2. Open decisions

| Item | Recommendation |
|---|---|
| Push provider | Pushover, after checking price and limits |
| Who besides the owner gets view or control access? | List them in Cloudflare, not here |
| Text provider and sender registration | New account needed; start early because approval takes time |

Items marked [P] in the design files also await confirmation. None blocks steps M1 to M4 in MONITORING.md.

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
| Unattended or automatic inverter start | Could energize outlets or a connected shore cord |
