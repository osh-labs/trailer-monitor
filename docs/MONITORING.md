# Monitoring Design

Status: draft for review. Planning only.
Date: 2026-12-25

Covers roadmap phase 2 (monitor only) in [VISION.md](VISION.md). Items marked [A] are assumptions, [P] are proposals awaiting a decision, and [V] need verification.

## 1. Bottom line

The StamPLC does the measuring, calculating, and alarm decisions. The cloud stores, displays, and notifies. Four functions still belong in the cloud, because the trailer cannot do them for itself:

1. Detecting that the trailer has gone silent
2. Delivering alerts to people
3. Keeping long-term history
4. Serving the remote dashboard

Phase 2 has no control path. The trailer accepts no command that changes power equipment.

## 2. Division of work

| Function | StamPLC | Cloud |
|---|---|---|
| Read devices, check validity and age | Yes | No |
| Load, runtime, and energy calculations | Yes | Display only |
| Alarm evaluation | Yes | No |
| Local display and buzzer | Yes | No |
| Outage buffering | Yes | Removes duplicates |
| Offline detection | No | Yes |
| Alert delivery and acknowledgement | Raises | Delivers |
| History, trends, event reports | About 2 weeks | Long term |

## 3. Data sources

| Source | Values used | Rate |
|---|---|---|
| SmartShunt | Voltage, net current, power, SOC, consumed Ah, time-to-go, alarm, battery temperature (with sensor), history | Pushed every 1 s |
| Orion XS | Input voltage/current/power, output voltage/current, state, off reason, error | Pushed every 1 s |
| SRNE | PV voltage/current/power, charge current, charge state, faults, temperatures, daily yield | Polled every 5 s [P], read-only |
| StamPLC | Supply voltage, enclosure temperature, WiFi signal, uptime, reset reason, free memory | 10 s [P] |
| Digital inputs | AC circuit energized, inverter commanded, other inputs when wired | On change |

Rules:

- **The SmartShunt is the only SOC source.** The SRNE also reports SOC, but it does not measure total bank current.
- The StamPLC's own supply-voltage reading is an independent check on the shunt, and a fallback if the shunt link fails.
- Every device is configured as *not installed*, *online*, or *lost*. The Orion can therefore be added later without false alarms.
- The VE.Direct library reports each field as never received, valid, or unavailable, with an age. That state is carried through to the dashboard. An unavailable SOC is shown as unknown, never as 0%.

### Recommended addition: battery temperature sensor

The SmartShunt has one auxiliary input that can read Victron's optional temperature sensor (ASS000100000). It would provide:

- Battery temperature in telemetry and alarms
- Temperature data for the Orion over Victron's Bluetooth network (VE.Smart Networking), which its low-temperature cutoff needs. Confirm during bench testing [V].

It does not protect against SRNE charging below 0 degrees C.

## 4. Derived values

| Value | Method | Limitation |
|---|---|---|
| Total load | Solar charge current + Orion output current - shunt net current | Sources are not sampled together; average over 1 minute |
| Runtime remaining | Energy above the mode's SOC floor / average load over 15 and 60 minutes | Assumes similar future load |
| Time to full | Remaining Ah / net charge current | Optimistic near full, because current tapers |
| Energy in and out | Integrated per source, by day and by event | Restarts must not reset totals |
| Shunt sync age | Seconds since last full charge | Warn when old; SOC drifts |

The shunt's own time-to-go is also sent, but it uses the discharge floor set in the shunt, not the active mode.

**Known gap:** inverter load cannot be separated from other DC loads. Total load is enough for runtime. If per-load data is wanted later, a current sensor on the inverter DC cable is the simplest addition. It is not proposed for phase 2.

## 5. Sampling and reporting

Sample every second locally. Publish one-minute records with average, minimum, and maximum, so short inverter peaks are not lost.

| Condition | Publish interval [P] |
|---|---|
| Normal and event | 60 s |
| Storage mode | 5 min |
| Someone is watching the dashboard | 5 s, stopping 10 min after the last viewer request |
| Alarm or state change | Immediately |

At 600 bytes per message, 60 s reporting uses about 26 MB/month. One hour of live viewing adds about 0.4 MB. Protocol overhead is extra.

## 6. Outage handling

- Keep the last hour in RAM.
- During an outage, write compact one-minute records to internal flash. At 64 bytes each, one day is about 92 KB; roughly 1.5 MB holds about 2 weeks [A].
- Overwrite the oldest record when full.
- After reconnecting, send current status first, then backfill slowly.
- Each record has a UTC time, boot number, and sequence number. The cloud uses these to discard duplicates.
- Backfilled records update history but never trigger notifications for old conditions.

This replaces the microSD card in the original plan [P]. It avoids a removable part exposed to heat, vibration, and power loss, and flash is written only during outages.

The StamPLC has a battery-independent clock chip [V: backup duration]. Set it from network time when online. Mark records as time-uncertain if the clock was never set.

## 7. Alarms

The StamPLC evaluates alarms, so the display and buzzer work without internet. Every alarm needs a delay and a separate clear level to prevent repeated messages. Starting values [P]:

| Alarm | Raise | Clear | Level |
|---|---|---|---|
| Battery low | SOC below 40% for 5 min | Above 45% | Warning |
| Battery critical | SOC below 25% for 1 min | Above 30% | Critical |
| Low voltage | Below 12.0 V for 1 min | Above 12.8 V | Critical |
| Runtime short, event mode | Under 2 h for 10 min | Over 3 h | Warning |
| Battery cold | Below 5 C | Above 7 C | Warning |
| Battery hot | Above 45 C | Below 42 C | Critical |
| Enclosure hot | Above 40 C (StamPLC limit) | Below 37 C | Warning |
| Device lost | No valid data for 60 s | 60 s of valid data | Warning |
| Device fault | Shunt, Orion, or SRNE reports a fault | Fault clears | By fault |
| No solar | Under 100 Wh by local sunset | Next day | Information |
| SOC not synchronized | 14 days since full charge | Full charge | Information |
| Shore lost | AC circuit off, inverter not commanded, 1 min | AC returns | Warning |
| Trailer offline (**cloud**) | No message for 15 min; longer in storage mode | Any message | Warning |

"Shore lost" also occurs when shore is unplugged on purpose. It should require shore mode or local acknowledgement. Voltage and temperature limits must be checked against the battery manufacturer's data [V].

## 8. Link and security

| Item | Proposal [P] | Reason |
|---|---|---|
| Protocol | MQTT over TLS, started by the trailer | Works behind carrier NAT; ready for later commands |
| Client | ESP-IDF MQTT client in the Arduino core | Supports acknowledged delivery (QoS 1) and TLS |
| Broker trust | Private certificate authority for the device link | Device does not depend on public certificate changes |
| Device login | Unique credential in device storage, entered locally | Nothing secret in this public repository or firmware image |
| Permissions | Device writes its own topics only | Limits damage if the credential leaks |
| Inbound messages | Live-view request and alarm thresholds only | No power control in phase 2 |

Out-of-range thresholds are rejected on the device. Payloads carry a schema version so firmware and cloud can be updated separately.

## 9. Local interface

- **StamPLC screen:** SOC, runtime, load, charge sources, alarms, link status. Buttons change pages and silence the buzzer.
- **Local web page [P]:** small, read-only status page on the trailer WiFi. It keeps monitoring usable from a phone when LTE or the cloud is down.

## 10. Cloud

- Mosquitto, one small service, SQLite, and a static dashboard, as in VISION.md.
- One-minute history is about 525,000 rows per year, estimated at 100 to 200 MB [A]. No early need to thin data.
- Dashboard views: now, 24 h / 7 d / 30 d trends, alarms, device health, event reports.
- **Event report:** start and stop an event, then get energy used, average and peak load, solar contribution, and SOC at start and end. Event names and schedules stay in the database, not in this repository.
- An external uptime check watches the server itself. Otherwise a failed server looks the same as no alarms.

## 11. Firmware structure

| Part | Responsibility |
|---|---|
| Device readers | SmartShunt, Orion, SRNE, inputs; no decisions |
| System state | One time-stamped snapshot with validity for every value |
| Calculations and alarms | Work only from the snapshot; testable on a PC |
| Storage | Outage buffer, settings, energy totals |
| Network | WiFi, clock, MQTT; may stall without affecting other parts |
| Interface | Screen, buttons, buzzer, local page |

Network work runs separately from device reading. A watchdog restarts a stalled controller, and the reset reason is reported.

## 12. Build order

| Step | Content | Depends on |
|---|---|---|
| M1 | Telemetry schema and simulated trailer data | Decisions in section 13 |
| M2 | Cloud: broker, storage, dashboard, offline alert, using simulated data | M1 |
| M3 | Firmware: snapshot, calculations, alarms, screen, with simulated devices | M1 |
| M4 | Firmware network link and outage buffer | M2, M3 |
| M5 | SmartShunt on the bench, then Orion | VE.Direct library release, hardware |
| M6 | SRNE reader | SRNE model and port identified |
| M7 | Trailer installation, 30-day run | M4, M5 |

M1 to M4 need no Victron hardware or trailer access.

## 13. Decisions needed

1. Alert channel: phone push, text message, or email?
2. Who gets dashboard access, and do event staff need it?
3. Is the local web page part of the first release?
4. Add the battery temperature sensor to the SmartShunt order?
5. Are the alarm levels in section 7 reasonable starting points?

## 14. Sources

Retrieved 2026-12-25, in addition to the sources in VISION.md.

- [VE.Direct Protocol 3.34](https://www.victronenergy.com/upload/documents/VE.Direct-Protocol-3.34.pdf): Text fields by device, 1 s interval, multiple blocks, `---` for unavailable values
- [VE.Direct library](https://github.com/osh-labs/VE.Direct_mppt_arduino): SmartShunt and Orion XS work in progress; field validity and age design
