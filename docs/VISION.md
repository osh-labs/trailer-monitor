# Vision and Plan

Status: planning. No code exists and no design is frozen.

Labels: [A] assumption, [P] proposal not yet confirmed, [V] needs verification on the hardware or in the vendor manual.

## 1. Summary

This project adds remote monitoring and limited control to the existing trailer power system. It does not redesign that system. It is feasible with the proposed hardware, subject to four conditions:

1. The DC-DC charger is an **Orion XS 12/12-50A**, which has VE.Direct.
2. StamPLC relays act as pilot devices only. They are rated 5 A.
3. The charger/inverter interlock is built into the relay wiring, not only into firmware.
4. If the controller fails, the trailer can still be operated by the current manual procedure.

## 2. Purpose

One battery bank serves three missions:

| Mission | What matters |
|---|---|
| Camper | Unattended operation, low parasitic draw, no surprises |
| SEM classes, events, vendor booths | Known runtime before and during the event, simple operation by staff |
| Emergency power, including while stored | Held charged; works without internet, cloud, or the owner present |

The system should answer, from anywhere: How much energy is left? How long will it last? What is charging it? Is anything wrong?

### Goals

- Local and remote visibility of battery, solar, DC-DC charger, and AC state
- Limited control: enable or disable shore charging and the inverter, interlocked
- Advisories that support the manual transfer procedure
- Alerts before a problem ends an event or damages the bank
- History sufficient to size loads for future events
- Full local function when LTE or cloud is down

### Non-goals (initial release)

- Replacing BMS, fuse, breaker, or charger protections
- Whole-building backup or any connection to building wiring
- Automatic AC transfer, or changes to the existing transfer method
- Correction of existing wiring limitations
- Multi-trailer or multi-tenant support

## 3. Fixed constraints

Settled by the owner. Do not change without approval.

- Shore/inverter transfer stays manual: turn the inverter off at its wired remote switch, then plug in shore power.
- All outlets must work from either shore or inverter power.
- The 40 A supply is hardwired and shares the Orion input with the Anderson inlet.
- The 40 A supply is fed directly from shore. The charger/inverter interlock is required.
- The 40 A supply is currently switched by a 15 A switch. A relay will be added.
- The inverter has a wired SPST remote switch and no internal transfer switch. Its own protection prevents it from turning on when shore power is connected.
- No unattended remote inverter start. Starting requires a local momentary arm.
- The Orion is the only 12 V charger apart from solar. No separate AC battery charger.
- The existing wiring has known limitations. They are accepted, managed by trained users and administrative controls, and outside this project's scope.

## 4. Architecture

```mermaid
flowchart LR
  subgraph Trailer
    PV[Solar, 600 W] --> SRNE[SRNE MPPT] --> BANK[(500 Ah LiFePO4)]
    SHORE[Shore 120 VAC, plugged in manually] --> BUS((Trailer AC circuit))
    BANK --> INV[1000 W inverter] --> BUS
    BUS --> OUT[All outlets]
    BUS --> K1[Charger relay] --> PSU[40 A supply, hardwired]
    BUS --> K2[Heater relay] --> HEAT[Battery heater, 120 VAC]
    PSU --> IN((Shared Orion input))
    VEH[Vehicle Anderson inlet] --> IN
    IN --> ORION[Orion XS] --> BANK
    BANK --- SHUNT[SmartShunt]
    SHUNT -. VE.Direct .-> PLC[StamPLC]
    ORION -. VE.Direct .-> PLC
    SRNE -. Modbus .-> PLC
    PLC -. pilot .-> K1
    PLC -. pilot .-> K2
    PLC -. remote input .-> INV
    PLC -. WiFi .-> LTE[LTE modem]
  end
  LTE -->|MQTT over TLS, outbound| CLOUD[Lightsail: broker, API, database, web UI]
  CLOUD --> USER[Phone / browser / alerts]
```

**Shared AC circuit [A]:** shore, inverter output, outlets, and the 40 A supply feed appear to share one AC circuit. The inverter terminals stay energized when shore is connected, and there is no transfer switch. A running inverter would then also energize the supply feed, which is why the interlock is required. Confirm in the survey.

### Division of work

The StamPLC measures, calculates, evaluates alarms, and controls. The cloud stores, displays, delivers alerts, and detects a silent trailer. Local functions do not depend on the cloud.

### Control authority, highest first

1. Protective devices: BMS, fuses, breakers, charger limits
2. Relay-wired interlock, the manual transfer, and a physical controller bypass
3. StamPLC local rules
4. Local user (StamPLC buttons, local web page)
5. Cloud user

A lower level can never override a higher one.

## 5. Operating modes

Modes affect the supply, inverter, Orion, reporting, and alerts. The user still performs AC transfer in every mode.

| Mode | 40 A supply | Inverter | Behavior |
|---|---|---|---|
| Storage (ready reserve) | By SOC rule: 80% summer, 90% winter | Off; on after local arm in an outage | Shore connected, solar disconnected; bank ready as emergency power |
| Shore | On | Off | Charge; outlets on shore |
| Event | Off | On after local arm | Runtime display, tighter alerts, usage summary |
| Vehicle charge | Off | On after local arm | Orion fed from vehicle, reduced current if needed |
| Emergency | On when shore is connected and inverter is off | On after local arm | Lower SOC floor; local-first operation |
| Bypass | Manual | Manual | Firmware monitors only |

Details: [CONTROL.md](CONTROL.md).

## 6. Roadmap

| Phase | Scope | Exit criterion |
|---|---|---|
| 0. Survey | Identify models, document as-built wiring and the manual procedure, log trailer temperature and modem draw | Survey items in [DECISIONS.md](DECISIONS.md) closed |
| 1. Bench | VE.Direct library extension; test SmartShunt with temperature sensor, Orion, SRNE; set the Orion's stored limits; relay behavior on reset | 7 days of valid data from all three devices; Orion holds its stored limit on a bench supply |
| 2. Install and monitor | One installation: SmartShunt with temperature sensor, Orion XS (replaces the Renogy charger), Anderson inlet, StamPLC, charger relay; cloud and alerts; local charger rules (storage reserve, vehicle check, inverter check) | 30 days in service, including a deliberate LTE outage; shore and vehicle charging verified within current and temperature limits; one storage cycle held; shore charging works with the controller unpowered |
| 3. Limited control | Remote charger command, inverter remote, interlock, bypass, modem power cycle, heater | Interlock passes with forced bad commands; manual procedure works with the controller unpowered |
| 4. Automation | Mode-based rules, event reports, over-the-air update | One full SEM event with correct advisories and no unplanned shutdown |

Monitoring comes before control so that the rules are based on measured behavior. The one exception (decided 2026-12-25) is the charger relay, which is installed with the StamPLC in phase 2. In that phase the StamPLC switches it by local rules only; no remote command switches power equipment until phase 3. Details: [CONTROL.md](CONTROL.md), section 9.

**Vehicle charging during phase 2:** the firmware keeps the 40 A supply off while a vehicle feeds the Orion input. A vehicle connected while the supply is already on is not reliably detected; that risk is accepted. The 15 A switch remains the local off control.

**Inverter during phase 2:** the firmware keeps the supply off while the inverter is commanded on. The wired interlock does not exist until phase 3, so the manual procedure remains the control.

Software for phase 2 can start now; see the build order in [MONITORING.md](MONITORING.md).

## 7. Principal risks

These are risks introduced or affected by this project. Existing wiring limitations are out of scope.

| Risk | Mitigation |
|---|---|
| Wrong Orion variant purchased | Specify Orion XS 12/12-50A explicitly |
| Inverter powers the 40 A supply | Phase 2: firmware rule and the manual procedure. Phase 3: changeover-relay interlock plus inverter state sensing |
| Vehicle and supply connected together | Firmware check when supply is off; residual risk accepted |
| Inverter started with a dead shore cord still connected | Local arm with cord-unplugged confirmation; no automatic start |
| 40 A supply overloaded | Stored Orion limits set to supply-safe value |
| Outlets energized unattended | Local momentary arm; no start after reset; remote off always available |
| Users rely on an incorrect advisory | Advisories supplement the written procedure; stale or conflicting inputs show "unknown" |
| Controller failure blocks existing operation | De-energized defaults and bypass, both tested |
| Controller overheats | Temperature survey, placement, over-temperature alert |
| A battery pack disconnects unnoticed | Pack inference and alarm; see MONITORING.md |
| Heater relay sticks on while unattended | Independent thermal cutoff in series; shore-only feed |
| Modem loses power when the bank is depleted | Early alerts, cloud offline detection, automatic recovery when charging resumes |

## 8. Alternative considered

A Victron Cerbo GX with the VRM portal would cover SmartShunt and Orion XS monitoring with little custom work. It would not natively cover the SRNE controller, and the SEM event workflow would be limited. The StamPLC route is justified by integration and customization, at the cost of ongoing ownership of firmware and cloud.
