# Trailer Monitor: Vision and High-Level Plan

Status: draft for review. Planning only; no design is frozen and no code exists.
Date: 2026-12-25

See also: [MONITORING.md](MONITORING.md), the phase 2 design.

Items marked [A] are assumptions. Items marked [V] need verification on the actual hardware or in the vendor manual.

## 1. Bottom line

This project adds remote monitoring and limited control to the existing trailer power system. It does not redesign that system. The concept is feasible with the proposed hardware, subject to four conditions:

1. The DC-DC charger must be an **Orion XS 12/12-50A**. It has VE.Direct. The Orion-Tr Smart Isolated has no VE.Direct port (stated in its manual), and the non-isolated version needs the same check before purchase [V].
2. StamPLC relays act as pilot devices only. They are rated 5 A, which is below the estimated current of the 40 A supply and far below inverter current.
3. The charger/inverter interlock is built into the relay wiring, not only into firmware.
4. Loss of the controller must leave the trailer operable by the current manual procedure.

### Fixed constraints (decided by Chris, 2026-12-25)

- Shore/inverter transfer stays manual: turn the inverter off at its wired remote switch, then plug in shore power.
- All outlets must work from either shore or inverter power.
- The 40 A supply is hardwired and shares the Orion input with the Anderson inlet.
- The 40 A supply is fed directly from shore. The charger/inverter interlock is required.
- The 40 A supply is currently switched by a 15 A switch. A relay will be added.
- The inverter has a wired SPST remote switch and no internal transfer switch. Its own protection prevents it from turning on when shore power is connected.
- No unattended remote inverter start. Starting requires a local momentary arm.
- The Orion is the only 12 V charger apart from solar. No separate AC battery charger.
- The existing wiring has known limitations. They are accepted, managed by trained users and administrative controls, and outside this project's scope.

## 2. Purpose

One battery bank serves three missions:

| Mission | What matters |
|---|---|
| Camper | Unattended operation, low parasitic draw, no surprises |
| SEM classes, events, vendor booths | Known runtime before and during the event, simple operation by staff |
| Emergency power | Works without internet, cloud, or Chris present |

The system should answer, from anywhere: How much energy is left? How long will it last? What is charging it? Is anything wrong? It should also allow safe remote control of shore charging and the inverter.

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

## 3. System inventory

| Item | Status | Data path |
|---|---|---|
| 500 Ah 12 V LiFePO4 bank, Renogy 100 Ah packs in parallel, each with a BMS | Existing | SmartShunt; four packs have RS485, one does not; models unknown [V] |
| Renogy 1000 W inverter | Existing | Wired SPST remote switch; no internal transfer switch; exact model to be read from the label |
| SRNE solar controller, up to 600 W PV | Existing | Modbus RTU, 9600 8N1; RS232 or RS485 depends on model [V] |
| 120 VAC to 12 VDC supply, 40 A | Existing | None; hardwired; AC side switched |
| Renogy DC-DC charger | To be removed | None |
| LTE modem / WiFi AP | Existing, always on | Primary uplink |
| Victron SmartShunt | To add | VE.Direct |
| Victron Orion XS 12/12-50A | To add | VE.Direct; hardware remote on/off terminals |
| External Anderson inlet | To add | Vehicle charging source; shares the Orion input |
| M5Stack StamPLC (ESP32-S3) | To add | Controller |

### Planning numbers

| Quantity | Estimate | Basis |
|---|---|---|
| Nominal energy | 6.4 kWh | 500 Ah x 12.8 V |
| Usable energy | 5.1 kWh | 80% depth of discharge [A] |
| Runtime at 1000 W AC | about 4.5 h | 88% inverter efficiency [A] |
| DC current at 1000 W AC | about 89 A | Same; check BMS and cable ratings [V] |
| Shore charge, 0 to 100% | about 16 h | Supply held to 32 A (80% of 40 A); no loads or taper |
| Solar yield | about 1.8 kWh/day | 600 W, 4 sun-hours, 75% derate [A] |
| StamPLC draw | about 14 Wh/day | 48 mA at 12 V, vendor working figure |
| LTE modem draw | about 120 to 240 Wh/day | 5 to 10 W [A]; measure it |

The modem, not the controller, is likely the dominant monitoring load. At 10 W it would use the usable bank in about 3 weeks without charging.

## 4. Architecture

```mermaid
flowchart LR
  subgraph Trailer
    PV[Solar, 600 W] --> SRNE[SRNE MPPT] --> BANK[(500 Ah LiFePO4)]
    SHORE[Shore 120 VAC, plugged in manually] --> BUS((Trailer AC circuit))
    BANK --> INV[1000 W inverter] --> BUS
    BUS --> OUT[All outlets]
    BUS --> K1[Charger relay] --> PSU[40 A supply, hardwired]
    PSU --> IN((Shared Orion input))
    VEH[Vehicle Anderson inlet] --> IN
    IN --> ORION[Orion XS] --> BANK
    BANK --- SHUNT[SmartShunt]
    SHUNT -. VE.Direct .-> PLC[StamPLC]
    ORION -. VE.Direct .-> PLC
    SRNE -. Modbus .-> PLC
    PLC -. pilot .-> K1
    PLC -. remote input .-> INV
    PLC -. WiFi .-> LTE[LTE modem]
  end
  LTE -->|MQTT over TLS, outbound| CLOUD[Lightsail: broker, API, database, web UI]
  CLOUD --> USER[Phone / browser / alerts]
```

The common AC circuit is an interpretation of the described procedure [A]: the inverter terminals stay energized when shore is connected, and there is no transfer switch. Confirm it in the survey. If it is correct, a running inverter also energizes the 40 A supply feed, which is why the interlock is required.

### Control authority, highest first

1. Protective devices: BMS, fuses, breakers, charger limits
2. Relay-wired interlock, the manual transfer, and a physical controller bypass
3. StamPLC local rules
4. Local user (StamPLC buttons, local web page)
5. Cloud user

A lower level can never override a higher one.

## 5. Power control concept

### 5.1 Boundary

| Function | Owner |
|---|---|
| Shore/inverter transfer | Trained user, existing manual procedure |
| Vehicle connection | Trained user |
| 40 A supply on/off | StamPLC relay in series with the existing 15 A switch |
| Inverter off | StamPLC, remote or local, plus the existing wired switch |
| Inverter on | Person at the trailer: existing switch on, then arm button |
| Orion on/off and current reduction | StamPLC over VE.Direct |
| Status, advisories, history | StamPLC and cloud |

### 5.2 Charger/inverter interlock

Two rules:

1. **Charger off while the inverter runs.** Prevents the inverter from powering the supply that charges its own battery.
2. **No inverter start while the AC circuit is energized.** Adds a layer to the inverter's own protection.

Proposed implementation: one external changeover relay and the two existing switches, which stay in place as local off controls.

| Load | Path to turn on | Result |
|---|---|---|
| 40 A supply | Existing 15 A switch closed **and** relay in "charger" position | Either one can turn it off |
| Inverter | Existing SPST remote switch closed **and** relay in "inverter" position | Either one can turn it off |

One relay cannot be in both positions, so the two loads cannot be commanded on together, whatever the firmware does. A second channel can inhibit the charger, giving a both-off state for storage.

The inverter relay contact must be in series with the SPST switch. In parallel, a closed switch would defeat remote off.

Limits:

- If the inverter has its own power button, that button may bypass the remote circuit [V].
- The SPST switch must be left on for an armed start to work. A closed control circuit shows that the inverter is commanded on, not that it is producing AC.
- With the controller dead, the relay rests in "charger" position and the inverter is unavailable. The bypass must restore it, and must keep the charger off while it does.

- **A dead AC circuit does not prove shore is unplugged.** After a utility outage the cord may still be connected, and starting the inverter would energize it. The arm step must include a "shore cord unplugged" confirmation.
- The inverter's built-in protection is known to block a start with shore connected. Its response when shore is plugged in while it is already running is unknown [V]. The existing procedure (inverter off first) remains the control.
- The voltage and current on the SPST switch circuit must be measured before selecting the relay contact [V]. The switch is assumed to be maintained, not momentary [A].

### 5.3 Relay loading

- The 40 A supply draws an estimated 5.5 A at 120 VAC (560 W output, 85% efficiency [A]), more with poor power factor, plus inrush. This exceeds the 5 A StamPLC contact rating. Use an external relay or contactor rated for at least 15 A at 120 VAC and for the supply's inrush, with a coil the StamPLC can drive.
- The inverter is switched through its remote input, not by breaking its DC feed.

| Channel | Proposed use | De-energized state |
|---|---|---|
| R1 | Interlock changeover | Charger permitted, inverter not commanded; a controller reset must never start the inverter |
| R2 | Charger inhibit | Not inhibited |
| R3 | LTE modem power cycle | Modem on |
| R4 | Battery heater pilot (120 VAC, shore only) | Heater off |

With the controller dead, shore charging therefore works as it does now. Inverter use requires the bypass described in 5.2.

StamPLC relays sit behind an I2C I/O expander. Their state through controller reset, crash, and brownout is not documented on the product page and must be bench-tested before connection to real loads.

### 5.4 Shared Orion input

A vehicle and the 40 A supply must not feed the Orion input together.

- **Firmware check (decided):** if the Orion reports input voltage while the supply is off, a vehicle is connected. Keep the supply off until that voltage is gone.
- **Accepted residual risk (decided):** a vehicle connected while the supply is already on is not reliably detected. This is considered very unlikely, because it requires a vehicle beside the trailer and shore power at the same time. No added hardware.
- **Bench check:** confirm that the unpowered supply tolerates vehicle voltage on its output [V].

### 5.5 Orion current limit

The Orion XS can deliver 50 A, which can overload the 40 A supply.

- Set the *stored* limits to the supply-safe value (about 32 A). This is the fail-safe. It also caps vehicle charging at that value.
- Victron documents a temporary charge-current limit over VE.Direct (register 0x2015 with network mode 0x200E). It expires after 1 minute without refresh and can only reduce current below the stored limit.
- Firmware may therefore reduce current, for example for a small vehicle alternator or limited campground circuit. It must not depend on the temporary limit to protect the 40 A supply.
- Do not write stored settings from a control loop; Victron warns of early memory failure.
- Engine-shutdown detection must be tested with both the fixed-voltage supply and a real vehicle through the full cable length.

### 5.6 Advisories for the manual transfer

The system infers the AC source from circuit voltage and inverter state. It advises only.

| Condition | Advisory |
|---|---|
| AC circuit live, inverter off | "On shore power" |
| Inverter running | "On battery power: turn inverter off before plugging in shore" |
| Shore lost | "Shore power lost: unplug shore cord before starting inverter" |
| Inputs conflict or are stale | "AC source unknown" |

### 5.7 Remote actuation (decided)

- **Off:** always allowed remotely for the inverter and charger.
- **Charger on:** allowed remotely when interlock and vehicle checks pass.
- **Inverter on:** never without local action. A person presses a momentary arm button and confirms the shore cord is unplugged. This opens a short window, proposed 5 minutes [A], for one start command.
- Arming clears on use, timeout, controller reset, or detection of an energized AC circuit. It cannot be set from the cloud.
- The inverter never starts automatically, including on shore loss or in Emergency mode.

## 6. Operating modes

Modes affect only the supply, inverter, Orion, reporting, and alerts. The user still performs AC transfer in every mode.

| Mode | 40 A supply | Inverter | Behavior |
|---|---|---|---|
| Storage (ready reserve) | By SOC rule, holding 80% in summer and 90% in winter | Off; on after local arm in an outage | Shore connected, solar disconnected; low reporting rate; bank ready as emergency power |
| Shore | On | Off | Charge; outlets on shore |
| Event | Off | On after local arm | Runtime display, tighter alerts, usage summary |
| Vehicle charge | Off | On after local arm | Orion from vehicle, reduced current if needed |
| Emergency | On when shore is connected and inverter is off | On after local arm | Lower SOC floor allowed; local-first operation |
| Bypass | Manual | Manual | Firmware monitors only |

Proposed starting thresholds, all configurable [A]:

| Event | SOC |
|---|---|
| Low-battery alert | 40% |
| Critical alert | 25% |
| Automatic inverter shutdown | 20%; 10% in Emergency |
| Final telemetry message before modem shed, if adopted | 10% |

SOC should be cross-checked against voltage because shunt SOC drifts without full-charge synchronization. A partial-SOC storage target needs a periodic full charge for this reason.

Charging below 0 degrees C must be blocked. The Orion has a low-temperature cutoff, but it works only if another device, such as a SmartShunt with a temperature sensor, shares battery temperature. A StamPLC-controlled 120 VAC battery heater, powered from shore only, is planned for charging in cold storage; see MONITORING.md, section 11. Whether the BMS and SRNE provide equivalent protection is unknown [V].

## 7. Controller

### 7.1 Interface fit

The ESP32-S3 has three hardware UARTs, and this design uses all three.

| UART use | Proposed connection |
|---|---|
| SmartShunt VE.Direct | Grove Port C (G4, G5) |
| Orion XS VE.Direct | Grove Port A (G1, G2) |
| SRNE Modbus | Onboard RS485, or RS232 transceiver on the expansion pins |

Debug output goes over native USB. A fourth serial device, such as a BMS or inverter link, needs a bus or expander; CAN remains free. Use galvanic isolation on both VE.Direct links [A], because connected grounds around a shunt can create unintended current paths.

Digital inputs: AC circuit energized, inverter running, charger relay feedback, momentary arm button, and bypass position. AC sensing needs isolated interface devices; the StamPLC inputs accept 5 to 36 VDC only. Feedback matters: a commanded relay is not proof of a changed state.

### 7.2 Environmental limit

The StamPLC is rated 0 to 40 degrees C. A closed trailer in a Georgia summer can plausibly exceed that, and winter can go below it. Log the installed location's temperature before committing, and plan for ventilation, placement, or a wider-range controller.

### 7.3 VE.Direct library readiness

Source reviewed: `osh-labs/VE.Direct_mppt_arduino`, v0.1.0. The framing and HEX layers are reusable, but the library is MPPT-specific and its README lists hardware validation as pending.

| Gap | Consequence |
|---|---|
| No SOC, consumed Ah, time-to-go, alarm, or aux fields | The main SmartShunt values are discarded |
| Each valid frame replaces the full data record | Victron sends multiple blocks with different fields; each block erases the other's values |
| `---` (value unavailable) is read as 0 | An unsynchronized shunt would show 0% SOC and could cause a false shutdown |
| Orion XS Text fields are ignored | The Orion does send Text data, but its DC input, power, mode, and off-reason values are discarded |
| `setChargeCurrentLimit()` writes the stored setting | Not suitable for dynamic control; use the temporary register |
| HEX calls block for up to 500 ms, then retry | Needs a separate task so control logic is not delayed |

These gaps apply to v0.1.0. An extension for the SmartShunt and Orion XS is in progress in the library repository. Pin a tagged release here when it is ready.

### 7.4 Firmware principles

- Arduino framework, built with PlatformIO [A]
- Local control loop independent of WiFi, cloud, and display
- Stale data is an explicit state, never treated as a valid old reading
- Watchdog, minimum relay on/off times, and safe startup state
- Store-and-forward telemetry during outages; see MONITORING.md for the proposed storage
- Signed over-the-air update with rollback; no update while the inverter is active

## 8. Cloud

### 8.1 Sizing

AWS lists a $5/month Lightsail plan with 512 MB RAM, 2 vCPU, 20 GB SSD, and 1 TB transfer. That suits one trailer if the stack is lean:

- Mosquitto (MQTT over TLS)
- One small API/alert service
- SQLite
- Static web dashboard behind a TLS reverse proxy

A Grafana, InfluxDB, and Node-RED stack would be tight at 512 MB. Memory, not traffic, is the constraint: one 600-byte message per minute is about 26 MB/month.

### 8.2 Behavior

- The trailer opens all connections outbound; no inbound ports on the LTE modem.
- Unique device credentials, individual user logins, and separate view and control roles.
- Every command has an ID, expiry, acknowledgement, and audit record. Expired commands are dropped, never queued for later execution.
- The cloud requests a state; the StamPLC accepts or rejects it with a reason.
- Loss of contact is detected in the cloud, so a dead trailer still raises an alert.
- Automated off-instance backup of data and configuration.

### 8.3 Known dependency

The modem runs from the monitored bank. A depleted bank therefore removes remote access when it is most needed. Mitigations: early alerts, a final status message, and automatic local recovery when charging resumes.

### 8.4 Alternative considered

A Victron Cerbo GX with the VRM portal would cover SmartShunt and Orion XS monitoring with little custom work. It would not natively cover the SRNE controller, and the SEM event workflow would be limited. The StamPLC route is justified by integration and customization, at the cost of ongoing ownership of firmware and cloud.

## 9. Phased roadmap

| Phase | Scope | Exit criterion |
|---|---|---|
| 0. Survey | Identify models, document as-built wiring and the current manual procedure, BMS limits; log trailer temperature and modem draw | Section 11 questions closed |
| 1. Bench | Extend VE.Direct library; test SmartShunt, Orion, SRNE, and relay behavior on reset | 7 days of valid data from all three devices |
| 2. Monitor only | Install shunt and StamPLC; local display, cloud, alerts | 30 days in service, including a deliberate LTE outage |
| 3. DC charging | Orion XS, Anderson inlet, supply inhibit when a vehicle is connected | Shore and vehicle charging verified within current and temperature limits |
| 4. Limited control | Charger relay, inverter remote, interlock, bypass, transfer advisories, battery heater | Interlock passes with forced bad commands; current manual procedure works with the controller unpowered |
| 5. Automation | Modes, SOC rules, event reports, OTA | One full SEM event with correct advisories and no unplanned shutdown |

Monitoring comes before control so that the rules are based on measured behavior. Phases 2 and 3 can swap if the Orion is needed sooner.

## 10. Principal risks

These are risks introduced or affected by this project. Existing wiring limitations are out of scope.

| Risk | Mitigation |
|---|---|
| Wrong Orion variant purchased | Specify Orion XS 12/12-50A explicitly |
| Inverter powers the 40 A supply | Changeover-relay interlock plus inverter output sensing |
| Vehicle and supply connected together | Firmware check when supply is off; residual risk accepted |
| Inverter started with a dead shore cord still connected | Local arm with cord-unplugged confirmation; no automatic start |
| 40 A supply overloaded | Stored Orion limits set to supply-safe value |
| Outlets energized unattended | Local momentary arm; no start after reset; remote off always available |
| Users rely on an incorrect advisory | Advisories supplement the written procedure; stale or conflicting inputs show "unknown" |
| Controller failure blocks existing operation | De-energized defaults and bypass, both tested |
| Controller overheats | Temperature survey, placement, over-temperature alert |

## 11. Open questions

Survey items that shape the control design:

1. Confirm that shore, inverter output, outlets, and the 40 A supply feed share one AC circuit.
2. Inverter model from its label, voltage and current on the SPST remote circuit, and whether a power button on the unit bypasses that circuit.
3. Inverter response if shore is connected while it is running. Get this from the manual or Renogy support; do not test it on the installed system.
4. Best evidence that the inverter is running: remote-switch signal, output current sensor, or SmartShunt data.

Facts to collect:

5. Exact SRNE model and its communication port
6. Exact Renogy 100 Ah pack model: low-temperature protection and built-in heating
7. 40 A supply model, input current, and voltage setting
8. LTE modem model, measured power draw, and data plan limit
9. Largest expected vehicle cable length and alternator capacity
10. Who besides Chris needs view or control access, and by which channel should alerts arrive?

## 12. Sources

Retrieved 2026-12-25.

- [M5Stack StamPLC product page](https://docs.m5stack.com/en/core/StamPLC): relay rating, temperature range, pin map, power draw
- [Victron Orion XS HEX protocol](https://www.victronenergy.de/upload/documents/Orion-XS-HEX-protocol.pdf): registers, timeout, memory warning
- [Victron Orion XS datasheet](https://www.victronenergy.com/upload/documents/Datasheet-Orion-XS-DC-DC-battery-charger-EN.pdf): ratings, VE.Direct
- [Victron Orion-Tr Smart Isolated specifications](https://www.victronenergy.com/media/pg/Orion-Tr_Smart_DC-DC_Charger_-_Isolated/en/specifications.html): no VE.Direct port
- [Victron SmartShunt manual](https://www.victronenergy.com/media/pg/SmartShunt/en/index-en.html): VE.Direct, no relay output, SOC synchronization
- [SRNE Modbus protocol 3.9](https://cdn.shopify.com/s/files/1/0219/0154/files/MODBUS_PROTOCOL-_3.9.pdf): serial settings and register map; applicability to the installed model unconfirmed
- [Renogy 1000 W inverter with transfer switch](https://www.renogy.com/products/1000w-12v-pure-sine-wave-inverter-with-ups-transfer-switch-and-built-in-bluetooth): search listing only; manual could not be retrieved
- [AWS Lightsail pricing](https://aws.amazon.com/lightsail/pricing): instance plan
- [VE.Direct library](https://github.com/osh-labs/VE.Direct_mppt_arduino): source review
