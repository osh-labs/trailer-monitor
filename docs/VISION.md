# Trailer Monitor: Vision and High-Level Plan

Status: draft for review. Planning only; no design is frozen and no code exists.
Date: 2026-12-25

Items marked [A] are assumptions. Items marked [V] need verification on the actual hardware or in the vendor manual.

## 1. Bottom line

The concept is feasible with the proposed hardware, subject to four conditions:

1. The DC-DC charger must be an **Orion XS 12/12-50A**. It has VE.Direct. The Orion-Tr Smart Isolated has no VE.Direct port (stated in its manual), and the non-isolated version needs the same check before purchase [V].
2. StamPLC relays act as pilot devices only. They are rated 5 A, which is below the estimated current of the shore charger supply and far below inverter current.
3. The shore/inverter interlock is hardwired. Firmware requests a state; it is not what prevents an unsafe one.
4. The shore supply and a vehicle must never be connected to the Orion input at the same time. Otherwise the supply can feed the vehicle's battery directly, or the reverse.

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
- Automated replacement for the current manual shore/inverter process
- Alerts before a problem ends an event or damages the bank
- History sufficient to size loads for future events
- Full local function when LTE or cloud is down

### Non-goals (initial release)

- Replacing BMS, fuse, breaker, or charger protections
- Whole-building backup or any connection to building wiring
- Seamless (UPS-grade) AC transfer
- Multi-trailer or multi-tenant support

## 3. System inventory

| Item | Status | Data path |
|---|---|---|
| 500 Ah 12 V LiFePO4 bank | Existing | SmartShunt; BMS data link unknown [V] |
| Renogy 1000 W inverter | Existing | Control through remote input [V]; model unknown |
| SRNE solar controller, up to 600 W PV | Existing | Modbus RTU, 9600 8N1; RS232 or RS485 depends on model [V] |
| 120 VAC to 12 VDC supply, 40 A | Existing | None; AC side switched |
| Renogy DC-DC charger | To be removed | None |
| LTE modem / WiFi AP | Existing, always on | Primary uplink |
| Victron SmartShunt | To add | VE.Direct |
| Victron Orion XS 12/12-50A | To add | VE.Direct; hardware remote on/off terminals |
| External Anderson inlet | To add | Vehicle charging source |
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
    SHORE[Shore 120 VAC] --> K1[Contactor] --> PSU[40 A DC supply]
    PSU --> SEL{Exclusive source selection}
    VEH[Vehicle Anderson inlet] --> SEL
    SEL --> ORION[Orion XS] --> BANK
    BANK --- SHUNT[SmartShunt]
    BANK --> INV[1000 W inverter]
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

### Control authority, highest first

1. Protective devices: BMS, fuses, breakers, charger limits
2. Hardwired interlock and physical OFF/AUTO/MANUAL switch
3. StamPLC local rules
4. Local user (StamPLC buttons, local web page)
5. Cloud user

A lower level can never override a higher one.

## 5. Power control concept

### 5.1 Interlock

Interpretation of the requirement [A]: shore charging and inverter operation are mutually exclusive. This prevents two faults:

- **Energy loop:** inverter powers the supply, which charges the bank that feeds the inverter.
- **AC source paralleling:** shore and inverter energize the same AC conductors.

If AC outlets are fed from both sources, a break-before-make transfer device is also needed. Two options:

| Option | Advantages | Disadvantages |
|---|---|---|
| Listed automatic transfer switch, StamPLC only monitors and enables | Works with controller dead; simplest safety case | Less flexible logic |
| Mechanically and electrically interlocked contactor pair, StamPLC pilots | Full control; both-off state available | More custom AC wiring and review |

Recommendation: a listed transfer switch if both sources serve common outlets. Some Renogy 1000 W models include a transfer switch, so identify the inverter first. Neutral-ground bonding must also be resolved, because the bond arrangement differs between shore and inverter operation. Have a qualified electrician review the 120 VAC design; NEC Article 551 covers recreational vehicles.

### 5.2 Relay loading

- The 40 A supply draws an estimated 5.5 A at 120 VAC (560 W output, 85% efficiency [A]), more with poor power factor, plus inrush. This exceeds the 5 A StamPLC contact rating. Use an external contactor.
- The inverter is switched through its remote input, not by breaking its DC feed.

| Channel | Proposed use | Preferred de-energized state |
|---|---|---|
| R1 | Shore supply contactor pilot | Open: charger off |
| R2 | Inverter remote enable | Open: inverter off |
| R3 | LTE modem power cycle | Modem **on** |
| R4 | Spare, e.g. booth lighting or noncritical DC load | To be decided |

Trade-off to decide: with R1 off by default, a dead controller stops shore charging. The physical MANUAL position must restore it. Emergency use depends on that switch.

StamPLC relays sit behind an I2C I/O expander. Their state through controller reset, crash, and brownout is not documented on the product page and must be bench-tested before connection to real loads.

### 5.3 Two sources, one Orion input

| Option | Assessment |
|---|---|
| Supply and vehicle share one Anderson inlet; only one can be plugged in | Recommended for first release: exclusive by construction, low cost |
| Changeover relay or ideal-diode OR | Automatic; adds high-current parts and failure modes |
| Dedicated 120 VAC LiFePO4 charger direct to bank, Orion for vehicles only | Cleanest electrically: no double conversion, sources can run together. Adds cost; retires the 40 A supply |

The third option merits a cost comparison before the Orion wiring is finalized.

### 5.4 Orion current limit

The Orion XS can deliver 50 A, which can overload the 40 A supply.

- Set the *stored* limits to the supply-safe value (about 32 A). This is the fail-safe.
- Victron documents a temporary charge-current limit over VE.Direct (register 0x2015 with network mode 0x200E). It expires after 1 minute without refresh and can only reduce current below the stored limit.
- Firmware may therefore reduce current, for example for a small vehicle alternator or limited campground circuit. It must not depend on the temporary limit to protect the 40 A supply.
- Do not write stored settings from a control loop; Victron warns of early memory failure.
- Engine-shutdown detection must be tested with both the fixed-voltage supply and a real vehicle through the full cable length.

## 6. Operating modes

| Mode | Shore charger | Inverter | Behavior |
|---|---|---|---|
| Storage | By SOC rule | Off | Low reporting rate; hold bank at a partial SOC target |
| Shore | On | Off | Charge; AC loads use shore if transfer is installed |
| Event | Off | On by request | Runtime display, tighter alerts, usage summary |
| Vehicle charge | Off | By request | Orion from vehicle, vehicle-specific current limit |
| Emergency | Auto when shore returns | On | Lower SOC floor allowed; local-first operation |
| Fault / manual | Per hardware switch | Per hardware switch | Firmware monitors only |

Proposed starting thresholds, all configurable [A]:

| Event | SOC |
|---|---|
| Low-battery alert | 40% |
| Critical alert | 25% |
| Automatic inverter shutdown | 20%; 10% in Emergency |
| Final telemetry message before modem shed, if adopted | 10% |

SOC should be cross-checked against voltage because shunt SOC drifts without full-charge synchronization. A partial-SOC storage target needs a periodic full charge for this reason.

Charging below 0 degrees C must be blocked. The Orion has a low-temperature cutoff, but it needs battery temperature data. Whether the BMS and SRNE provide equivalent protection is unknown [V].

## 7. Controller

### 7.1 Interface fit

The ESP32-S3 has three hardware UARTs, and this design uses all three.

| UART use | Proposed connection |
|---|---|
| SmartShunt VE.Direct | Grove Port C (G4, G5) |
| Orion XS VE.Direct | Grove Port A (G1, G2) |
| SRNE Modbus | Onboard RS485, or RS232 transceiver on the expansion pins |

Debug output goes over native USB. A fourth serial device, such as a BMS or inverter link, needs a bus or expander; CAN remains free. Use galvanic isolation on both VE.Direct links [A], because connected grounds around a shunt can create unintended current paths.

Digital inputs: shore present, inverter AC present, transfer or contactor feedback, vehicle present, and OFF/AUTO/MANUAL position. Feedback matters: a commanded relay is not proof of a changed state.

### 7.2 Environmental limit

The StamPLC is rated 0 to 40 degrees C. A closed trailer in a Georgia summer can plausibly exceed that, and winter can go below it. Log the installed location's temperature before committing, and plan for ventilation, placement, or a wider-range controller.

### 7.3 VE.Direct library readiness

Source reviewed: `osh-labs/VE.Direct_mppt_arduino`, v0.1.0. The framing and HEX layers are reusable, but the library is MPPT-specific and its README lists hardware validation as pending.

| Gap | Consequence |
|---|---|
| No SOC, consumed Ah, time-to-go, alarm, or aux fields | The main SmartShunt values are discarded |
| Each valid frame replaces the full data record | Victron monitors are understood to split data over alternating blocks [V]; each block would erase the other's values |
| Startup probe expects a Text frame | Orion XS Text output is unconfirmed; it may need HEX polling |
| `setChargeCurrentLimit()` writes the stored setting | Not suitable for dynamic control; use the temporary register |
| HEX calls block for up to 500 ms, then retry | Needs a separate task so control logic is not delayed |

Recommendation: extend the library in its own repository with SmartShunt and Orion XS device profiles, then pin a tagged release here.

### 7.4 Firmware principles

- Arduino framework, built with PlatformIO [A]
- Local control loop independent of WiFi, cloud, and display
- Stale data is an explicit state, never treated as a valid old reading
- Watchdog, minimum relay on/off times, and safe startup state
- Store-and-forward telemetry on microSD during outages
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
| 0. Survey | Identify models, wiring, AC topology, BMS limits; log trailer temperature and modem draw | Section 11 questions closed |
| 1. Bench | Extend VE.Direct library; test SmartShunt, Orion, SRNE, and relay behavior on reset | 7 days of valid data from all three devices |
| 2. Monitor only | Install shunt and StamPLC; local display, cloud, alerts | 30 days in service, including a deliberate LTE outage |
| 3. DC charging | Orion XS, Anderson inlet, source exclusivity | Shore and vehicle charging verified within current and temperature limits |
| 4. AC control | Transfer/interlock, contactor, inverter control, manual switch | Interlock passes with the controller unpowered and with forced bad commands |
| 5. Automation | Modes, SOC rules, event reports, OTA | One full SEM event without manual intervention |

Monitoring comes before control so that the rules are based on measured behavior. Phases 2 and 3 can swap if the Orion is needed sooner.

## 10. Principal risks

| Risk | Mitigation |
|---|---|
| Wrong Orion variant purchased | Specify Orion XS 12/12-50A explicitly |
| AC sources paralleled or energy loop | Hardwired interlock; no firmware-only protection |
| Supply back-feeds a vehicle | Physically exclusive Orion input |
| 40 A supply overloaded | Stored Orion limits set to supply-safe value |
| Remote inverter start while someone is working on wiring | Physical OFF position that removes the enable circuit |
| Controller overheats | Temperature survey, placement, over-temperature alert |
| Emergency use fails with controller down | Tested MANUAL path and a printed one-page procedure |
| Building back-feed during emergency use | Loads plug into the trailer only; no building connection |

## 11. Open questions

Decisions that shape the design:

1. What AC loads exist? Do any outlets need both shore and inverter power, or does shore feed only the charger supply?
2. Exact inverter model, and does it have a built-in transfer switch and a wired remote input?
3. Must vehicle and shore charging ever be connected together, or is one shared inlet acceptable?
4. Should the inverter be startable remotely, or only stoppable remotely?

Facts to collect:

5. Exact SRNE model and its communication port
6. Battery make and layout; BMS continuous charge/discharge limits, low-temperature protection, and data port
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
