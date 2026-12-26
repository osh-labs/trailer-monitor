# Monitoring Design

Covers roadmap phase 2. The trailer accepts no remote command that changes power equipment in this phase. The StamPLC does switch the charger relay by local rules (decided 2026-12-25); see [CONTROL.md](CONTROL.md), section 9.

Labels: [A] assumption, [P] proposal not yet confirmed, [V] needs verification on the hardware or in the vendor manual.

## 1. Division of work

| Function | StamPLC | Cloud |
|---|---|---|
| Read devices, check validity and age | Yes | No |
| Load, runtime, and energy calculations | Yes | Display only |
| Alarm evaluation | Yes | No |
| Local display and buzzer | Yes | No |
| Outage buffering | Yes | Removes duplicates |
| Offline detection | No | Yes |
| Alert delivery and acknowledgement | Raises | Delivers |
| History, trends, event reports | Last hour in RAM; about 11 days of outage buffer | Long term |

## 2. Data sources

| Source | Values used | Rate |
|---|---|---|
| SmartShunt | Voltage, net current, power, SOC, consumed Ah, time-to-go, alarm, battery temperature (from the added sensor), history | Pushed every 1 s |
| Orion XS | Input voltage/current/power, output voltage/current, state, off reason, error | Pushed every 1 s |
| SRNE | PV voltage/current/power, charge current, charge state, faults, temperatures, daily yield | Polled every 5 s [P], read-only |
| StamPLC | Supply voltage, enclosure temperature, WiFi signal, uptime, reset reason, free memory | 10 s [P] |
| Digital inputs | AC circuit energized, inverter commanded, other inputs when wired | On change |

Rules:

- **The SmartShunt is the only SOC source.** The SRNE also reports SOC, but it does not measure total bank current.
- The StamPLC's own supply-voltage reading is an independent check on the shunt, and a fallback if the shunt link fails.
- Every device is configured as *not installed*, *online*, or *lost*. A device can therefore be tested alone or removed without false alarms.
- The VE.Direct library reports each field as never received, valid, or unavailable, with an age. That state is carried through to the dashboard. An unavailable SOC is shown as unknown, never as 0%.

## 3. Pack condition

The SmartShunt sees only the bank total, so one disconnected pack is not obvious. See [HARDWARE.md](HARDWARE.md), section 3.

| Method | Covers | Phase |
|---|---|---|
| **A. Bank-level inference.** Compare voltage with SOC and load, and energy delivered with energy expected | Whole bank; slow; cannot identify the pack | First release |
| **B. Read four, infer the fifth.** Read each ported pack over RS485; fifth pack current = shunt current - sum of the other four | Each pack; quick when current is flowing | Later, after a bench test |

For method B, a pack near zero current while the others each carry several amps is suspect. The result is not valid at low current, where measurement errors dominate.

Method B feasibility:

- Community projects have read Renogy packs over RS485 Modbus at 9600 baud. No official register map was found, so it needs a bench test on these packs [V].
- The packs link to each other through their RS485 ports. Reading them must not disturb that link, and each needs its own address [V]. Read only; never write to a pack.
- The SRNE uses the same speed and could share the bus if it has RS485. If it has RS232 only, use an RS232-to-RS485 converter, because the controller has no fourth serial port.

Each charge at 32 A puts about 6 A into each pack, which is enough for method B. No added load is needed for testing.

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
| Every mode except storage | 60 s |
| Storage mode | 5 min |
| Someone is watching the dashboard | 5 s, stopping 10 min after the last viewer request |
| Alarm or state change | Immediately |

Messages are readable JSON (decided 2026-12-25): about 1.0 KB per one-minute record and 1.4 KB per status message, which is sent every 5 minutes and on every change. Normal reporting uses about 66 MB/month including protocol overhead [A]. One hour of live viewing adds about 0.35 MB. The data plan is multi-GB, so this is accepted. Format: [TELEMETRY_PLAN.md](TELEMETRY_PLAN.md).

## 6. Outage handling

- Keep the last hour in RAM.
- During an outage, write compact one-minute records to internal flash. At 96 bytes each (decided 2026-12-25), one day is about 138 KB; 1.5 MB holds about 11 days, or about 56 days in storage mode, where records are 5 minutes apart [A]. Alarm and state-change events are buffered the same way.
- Overwrite the oldest record when full.
- After reconnecting, send current status first, then backfill slowly.
- Each record has a UTC time, boot number, and sequence number. The cloud uses these to discard duplicates.
- Backfilled records update history but never trigger notifications for old conditions.

Internal flash is proposed instead of a microSD card [P]. It avoids a removable part exposed to heat, vibration, and power loss, and flash is written only during outages.

The StamPLC has a clock chip; whether it keeps time without power is unknown [V]. Set it from network time when online. Mark records as time-uncertain if the clock was never set.

## 7. Alarms

The StamPLC evaluates alarms, so the display and buzzer work without internet. Every alarm needs a delay and a separate clear level to prevent repeated messages. Starting values (accepted 2026-12-25 as a starting point):

| Alarm | Raise | Clear | Level |
|---|---|---|---|
| Battery low | SOC below 40% for 5 min | Above 45% | Warning |
| Battery critical | SOC below 25% for 1 min | Above 30% | Critical |
| Low voltage | Below 12.0 V for 1 min | Above 12.8 V | Critical |
| Runtime short, event mode | Under 2 h for 10 min | Over 3 h | Warning |
| Battery cold | Below 5 °C | Above 7 °C | Warning |
| Battery hot | Above 45 °C | Below 42 °C | Critical |
| Enclosure hot | Above 40 °C (StamPLC limit) | Below 37 °C | Warning |
| Device lost | No valid data for 60 s | 60 s of valid data | Warning |
| Possible pack offline | Bank inference (method A), later per-pack current (method B); levels to be set from recorded data | Data agrees | Warning |
| Device fault | Shunt, Orion, or SRNE reports a fault | Fault clears | By fault |
| No solar, except in storage | Under 100 Wh by local sunset | Next day | Information |
| SOC not synchronized | 14 days since full charge | Full charge | Information |
| Shore lost | AC circuit off, inverter not commanded, 1 min | AC returns | Warning |
| Trailer offline (**cloud**) | No message for 15 min; 20 min in storage mode | Any message | Warning |

"Shore lost" applies only in shore and storage modes, because shore is also unplugged on purpose. The 12.0 V level matches the undervoltage warning in the Renogy Core Mini manual. Confirm all limits for the installed model [V].

A final status message is sent at 10% SOC (accepted 2026-12-25 as a starting value), because the modem runs from the same bank.

### Changes in storage mode [P]

| Alarm | In storage |
|---|---|
| Shore lost | Pushed after 1 min; this may be the event the reserve exists for |
| Reserve low | SOC more than 10 points below target; in addition to 40% and 25% |
| Not charging (phase 3, with the heater) | Charging requested, but no current after warming |
| Trailer offline | 20 min, based on 5 min reporting |
| SOC not synchronized | 75 days, to suit a full charge every 60 days |
| No solar | Off, because solar is disconnected |

## 8. Link and security

### Trailer to cloud

| Item | Design (decided 2026-12-25) | Reason |
|---|---|---|
| Protocol | MQTT over TLS, started by the trailer | Works behind carrier NAT; ready for later commands |
| Client | ESP-IDF MQTT client in the Arduino core | Supports acknowledged delivery (QoS 1) and TLS |
| Trust | Private certificate authority; server and device both present certificates | The broker port is public, so it refuses any client without a certificate |
| Device login | Unique credential in device storage, entered locally | Nothing secret in this public repository or firmware image |
| Permissions | Device writes its own topics only | Limits damage if the credential leaks |
| Inbound messages | Live-view request, alarm thresholds, and operating mode (decided 2026-12-25) | No remote power command in phase 2. The mode changes reporting, alarms, and which local charger rule applies (CONTROL section 9) |

The LTE modem needs no inbound ports. Out-of-range thresholds are rejected on the device. Payloads carry a schema version so firmware and cloud can be updated separately.

### Dashboard access (decided: Cloudflare authentication)

- Cloudflare Access in front of the dashboard, with a list of approved email addresses and emailed one-time codes. No passwords to manage. The free plan covers up to 50 users.
- Cloudflare Tunnel connects the server to Cloudflare, so the server has no public web port that bypasses the login.
- The server also verifies Cloudflare's signed login token.
- Access protects the website only. The trailer's MQTT connection uses its own certificates, as above.
- Requires a domain managed in Cloudflare. The tunnel program also uses some of the server's 512 MB; measure it in step M2.
- The list of approved addresses stays in Cloudflare, not in this repository.

### Alert delivery (decided 2026-12-26: Pushover only, no text)

| Level | Delivery |
|---|---|
| Critical | Pushover emergency priority: repeats on the phone until acknowledged |
| Warning, including trailer offline | Normal push. If not acknowledged in 30 min, sent again at emergency priority [P] |
| Information | Dashboard only |

- Pushover costs $4.99 once per person per platform. The free quota is 10,000 messages per month per account. Pushover for Teams is not needed.
- An emergency message repeats every 60 s and expires after 3,000 s (50 repeats, the Pushover limit) (decided 2026-12-26). If it expires with no acknowledgement and the alarm is still active, the server sends a new one.
- The server learns of an acknowledgement by polling the Pushover receipt, every 30 s (decided 2026-12-26; Pushover allows no faster than once every 5 s). It does not use Pushover's callback, which would need a public path that bypasses the Cloudflare login.
- When an alarm clears by itself, the server cancels the repeats. For an alarm that was alerted, it sends one quiet "cleared" message.
- The server sends at most 30 messages per hour.
- An acknowledgement on the phone or on the dashboard counts for both.
- Each phone needs a one-time setup so alerts sound in silent mode: Critical Alerts in the Pushover app on iOS; a Do Not Disturb exception and no battery optimization on Android.
- Text messages were considered and dropped. US carriers block application texts from an unregistered sender, and registration needs a public business page with a privacy policy, documented consent, and a provider account. That is not worth it for one recipient. Carrier email-to-text gateways are closed or closing. A Blues Notecard does not avoid this: Notehub sends texts only through the owner's own Twilio account [V].
- Pushover is then the only alert channel, and it gives no delivery guarantee. The dashboard shows every unacknowledged alarm. The external uptime check must notify by its own route.
- Uptime check (decided 2026-12-26): while healthy, the server calls a heartbeat address every 5 min. An external service, chosen by the owner, notifies by email when the calls stop.
- The alert sender runs on the server.

## 9. Local interface

- **StamPLC screen:** SOC, runtime, load, charge sources, alarms, link status. Buttons change pages, select the operating mode, and silence the buzzer.
- **Local web page (decided):** small, read-only status page on the trailer WiFi. It keeps monitoring usable from a phone when LTE or the cloud is down. Cloudflare login does not apply here; anyone on the trailer WiFi can view it, so it shows power status only.

## 10. Cloud

One AWS Lightsail server, $5/month plan: 512 MB RAM, 2 vCPU, 20 GB SSD, 1 TB transfer. Memory is the constraint, not traffic. A Grafana, InfluxDB, and Node-RED stack would be tight.

- Mosquitto, one small service, SQLite, a static dashboard, and the Cloudflare tunnel program.
- One-minute history is about 525,000 rows per year, estimated at 100 to 200 MB [A]. No early need to thin data.
- Dashboard views: now, 24 h / 7 d / 30 d trends, alarms, device health, event reports.
- **Event report:** start and stop an event, then get energy used, average and peak load, solar contribution, and SOC at start and end. Event names and schedules stay in the database, not in this repository.
- An external uptime check watches the server itself. Otherwise a failed server looks the same as no alarms.
- Automated off-instance backup of data and configuration.

## 11. Firmware

| Part | Responsibility |
|---|---|
| Device readers | SmartShunt, Orion, SRNE, inputs; no decisions |
| System state | One time-stamped snapshot with validity for every value |
| Calculations and alarms | Work only from the snapshot; testable on a PC |
| Storage | Outage buffer, settings, energy totals |
| Network | WiFi, clock, MQTT; may stall without affecting other parts |
| Interface | Screen, buttons, buzzer, local page |

Network work runs separately from device reading. A watchdog restarts a stalled controller, and the reset reason is reported.

Principles:

- Arduino framework, built with PlatformIO [A]
- Device reading, alarms, and later control work without WiFi, cloud, or display
- Stale data is an explicit state, never treated as a valid old reading
- Signed over-the-air update with rollback; no update while the inverter is active

## 12. Build order

| Step | Content | Depends on |
|---|---|---|
| M1 | Telemetry schema and simulated trailer data | Nothing; ready to start |
| M2 | Cloud: broker, storage, dashboard, offline alert, using simulated data | M1 |
| M3 | Firmware: snapshot, calculations, alarms, screen, and the local charger rules, with simulated devices | M1 |
| M4 | Firmware network link and outage buffer | M2, M3 |
| M5 | SmartShunt and Orion on the bench | VE.Direct library release, hardware |
| M6 | SRNE reader | SRNE model and port identified |
| M7 | Trailer installation with SmartShunt, Orion, Anderson inlet, and charger relay; 30-day run | M4, M5, M6; relay reset behavior bench-tested; 40 A supply input current known |

M1 to M4 need no Victron hardware or trailer access.
