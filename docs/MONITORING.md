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

### Battery temperature sensor (recommended)

The Orion XS does not measure battery temperature:

- Its protocol document reports battery temperature as "not available", and its *estimated* battery temperature is the charger's own temperature.
- Its manual states that the low-temperature cutoff works only when another device shares battery temperature, such as a SmartShunt on Victron's Bluetooth network (VE.Smart Networking).

Without a sensor, the Orion cutoff is therefore ineffective, and a battery heater has no measurement to control from. The battery BMS is then the only cold-charge protection.

The SmartShunt accepts Victron's optional "Temperature sensor for BMV-712 Smart and BMV-702" (ASS000100000). It uses the shunt's single auxiliary input and mounts on the positive battery terminal. It provides temperature to the StamPLC over VE.Direct and to the Orion over Bluetooth.

The sensor reads one pack. Mount it on the pack expected to be coldest.

The sensor does not control solar charging. Cold protection on that path depends on the pack BMS; see below.

### Battery bank: five parallel packs

The bank is made of Renogy 100 Ah packs, each with its own BMS. Five packs are inferred from the 500 Ah total. The exact model is not yet known [V]. Limits below come from two Renogy 12 V 100 Ah manuals, the Smart self-heating (RBT100LFP12SH) and the Core Mini self-heating:

| Item | Smart | Core Mini |
|---|---|---|
| Charging blocked | At or below 0 C, until 5 C | At or below 0 C, until 5 C |
| Charging blocked, hot | At or above 55 C | At or above 55 C |
| Continuous discharge, per pack | 100 A | 100 A |
| Charge current needed for built-in heating, per pack | Above 4 A | Above 10 A |
| RS485 data port | Yes | Not listed in the manual text searched |

Consequences:

- If the installed model has the same protection, cold charging is already blocked from every source, including solar.
- Current is not a concern: about 89 A at full inverter load is about 18 A per pack.
- **One pack can disconnect without an obvious sign.** The shunt sees only the total. If one BMS trips, the bank loses 20% of its capacity, but SOC and runtime still assume 500 Ah.
- If the packs have RS485 ports, per-pack data would detect this directly and might share the SRNE's bus [V]. Otherwise, detect it indirectly: voltage lower than expected for the SOC and load, or less energy than expected between full charges. The indirect method is slow and gives a warning, not proof.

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

The StamPLC evaluates alarms, so the display and buzzer work without internet. Every alarm needs a delay and a separate clear level to prevent repeated messages. Starting values (accepted 2026-12-25 as a starting point):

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
| Possible pack offline | Pack data lost, or voltage and SOC disagree [method to be developed] | Data agrees | Warning |
| Device fault | Shunt, Orion, or SRNE reports a fault | Fault clears | By fault |
| No solar | Under 100 Wh by local sunset | Next day | Information |
| SOC not synchronized | 14 days since full charge | Full charge | Information |
| Shore lost | AC circuit off, inverter not commanded, 1 min | AC returns | Warning |
| Trailer offline (**cloud**) | No message for 15 min; longer in storage mode | Any message | Warning |

"Shore lost" also occurs when shore is unplugged on purpose. It should require shore mode or local acknowledgement. The 12.0 V level matches the undervoltage warning in the Renogy Core Mini manual. Confirm all limits for the installed model [V].

## 8. Link and security

### Trailer to cloud

| Item | Proposal [P] | Reason |
|---|---|---|
| Protocol | MQTT over TLS, started by the trailer | Works behind carrier NAT; ready for later commands |
| Client | ESP-IDF MQTT client in the Arduino core | Supports acknowledged delivery (QoS 1) and TLS |
| Trust | Private certificate authority; server and device both present certificates | The broker port is public, so it refuses any client without a certificate |
| Device login | Unique credential in device storage, entered locally | Nothing secret in this public repository or firmware image |
| Permissions | Device writes its own topics only | Limits damage if the credential leaks |
| Inbound messages | Live-view request and alarm thresholds only | No power control in phase 2 |

Out-of-range thresholds are rejected on the device. Payloads carry a schema version so firmware and cloud can be updated separately.

### Dashboard access (decided: Cloudflare authentication)

- Cloudflare Access in front of the dashboard, with a list of approved email addresses and emailed one-time codes. No passwords to manage. The free plan covers up to 50 users.
- Cloudflare Tunnel connects the server to Cloudflare, so the server has no public web port that bypasses the login.
- The server also verifies Cloudflare's signed login token.
- Access protects the website only. The trailer's MQTT connection uses its own certificates, as above.
- Requires a domain managed in Cloudflare. The tunnel program also uses some of the server's 512 MB; measure it in step M2.
- The list of approved addresses stays in Cloudflare, not in this repository.

### Alert delivery (decided: push and text)

| Level | Push | Text |
|---|---|---|
| Critical | Yes, repeating until acknowledged | Yes |
| Warning, including trailer offline | Yes | Only if not acknowledged in 30 min [P] |
| Information | Dashboard only | No |

- Push: Pushover is proposed [P]. Its emergency level repeats until acknowledged. Confirm price and limits before choosing.
- Text: no account exists yet. US carriers require sender registration, either a verified toll-free number or 10DLC. Start this early; approval may take time and can require business details. Push alerts can launch first; text is added when registration is approved.
- Both channels run from the server. The external uptime check must notify by its own route.

## 9. Local interface

- **StamPLC screen:** SOC, runtime, load, charge sources, alarms, link status. Buttons change pages and silence the buzzer.
- **Local web page (decided):** small, read-only status page on the trailer WiFi. It keeps monitoring usable from a phone when LTE or the cloud is down. Cloudflare login does not apply here; anyone on the trailer WiFi can view it, so it shows power status only.

## 10. Cloud

- Mosquitto, one small service, SQLite, a static dashboard, and the Cloudflare tunnel program.
- One-minute history is about 525,000 rows per year, estimated at 100 to 200 MB [A]. No early need to thin data.
- Dashboard views: now, 24 h / 7 d / 30 d trends, alarms, device health, event reports.
- **Event report:** start and stop an event, then get energy used, average and peak load, solar contribution, and SOC at start and end. Event names and schedules stay in the database, not in this repository.
- An external uptime check watches the server itself. Otherwise a failed server looks the same as no alarms.

## 11. Battery heater (under consideration)

LiFePO4 must not be *charged* below 0 degrees C. The Renogy manuals reviewed show the BMS blocking this, and permitting discharge down to -20 degrees C. If the installed packs do the same, the heater is not a safety item. Its value is keeping solar and shore charging available in cold weather.

### Sizing estimate [A]

| Quantity | Estimate | Basis |
|---|---|---|
| Heat to warm the bank | about 15 Wh per degree C | 55 kg at 1.0 kJ/kg-K |
| Warm by 10 degrees C | about 150 Wh, or 2% of the bank | No heat loss |
| 60 W pad | about 4 degrees C per hour, 5 A | No heat loss; insulation matters |
| 100 W pad | about 6.5 degrees C per hour, 8.3 A | No heat loss |

A 60 W pad is already at the 5 A StamPLC relay limit. Use an external DC-rated relay, piloted by R4.

### Control rules [P]

- Heat when the battery is below 3 degrees C **and** a charging source is available. Stop at 8 degrees C.
- Do not heat below a minimum SOC, proposed 30%, unless the 40 A supply is charging.
- Turn off if battery temperature is missing or older than 60 s, after a maximum run time, or if temperature does not rise as expected.
- Relay open means heater off, so a dead controller cannot leave it commanded on.
- Automatic local function. Remote users may disable it, but cannot force it on.

### Independent protection

A welded relay or software fault could leave the pad on. The pad circuit needs its own fuse and a thermal cutoff mounted at the pad, wired in series and independent of the StamPLC. The pad must be suitable for battery contact.

### Check first: do the packs already heat themselves?

Renogy sells 100 Ah packs with and without built-in heating. If these have it, an external pad may be unnecessary. Built-in heating needs charge current in every pack:

| Model type | Needed for five packs | 40 A supply through Orion, about 32 A |
|---|---|---|
| Smart self-heating | Above 20 A total | Enough |
| Core Mini self-heating | Above 50 A total | Not enough alone |

Winter solar alone may not meet either figure.

If an external pad is used, all five packs need even heating. The BMS restores charging at 5 degrees C, so the 8 degree C stop point is suitable.

This is a control function, so it belongs in phase 4. The temperature sensor belongs in phase 2, because one winter of data will show whether the heater is needed.

## 12. Firmware structure

| Part | Responsibility |
|---|---|
| Device readers | SmartShunt, Orion, SRNE, inputs; no decisions |
| System state | One time-stamped snapshot with validity for every value |
| Calculations and alarms | Work only from the snapshot; testable on a PC |
| Storage | Outage buffer, settings, energy totals |
| Network | WiFi, clock, MQTT; may stall without affecting other parts |
| Interface | Screen, buttons, buzzer, local page |

Network work runs separately from device reading. A watchdog restarts a stalled controller, and the reset reason is reported.

## 13. Build order

| Step | Content | Depends on |
|---|---|---|
| M1 | Telemetry schema and simulated trailer data | Decisions in section 14 |
| M2 | Cloud: broker, storage, dashboard, offline alert, using simulated data | M1 |
| M3 | Firmware: snapshot, calculations, alarms, screen, with simulated devices | M1 |
| M4 | Firmware network link and outage buffer | M2, M3 |
| M5 | SmartShunt on the bench, then Orion | VE.Direct library release, hardware |
| M6 | SRNE reader | SRNE model and port identified |
| M7 | Trailer installation, 30-day run | M4, M5 |

M1 to M4 need no Victron hardware or trailer access.

## 14. Decisions

Decided 2026-12-25: Cloudflare authentication for the dashboard; push and text alerts; read-only local status page in the first release.

Also decided: alarm levels in section 7 as starting points; an existing Cloudflare domain will host the dashboard (name not recorded here); text alerts need a new provider account.

Open:

1. Exact Renogy pack model. This decides built-in heating, per-pack data, and confirmed limits.
2. Add the temperature sensor to the SmartShunt order? Recommended; required for an external heater.
3. Text provider, and who completes the sender registration.

## 15. Sources

Retrieved 2026-12-25, in addition to the sources in VISION.md.

- [VE.Direct Protocol 3.34](https://www.victronenergy.com/upload/documents/VE.Direct-Protocol-3.34.pdf): Text fields by device, 1 s interval, multiple blocks, `---` for unavailable values
- [VE.Direct library](https://github.com/osh-labs/VE.Direct_mppt_arduino): SmartShunt and Orion XS work in progress; field validity and age design
- [Orion XS HEX protocol](https://www.victronenergy.de/upload/documents/Orion-XS-HEX-protocol.pdf): battery temperature not available; estimate is charger temperature
- [Orion XS 12/12-50A manual](https://www.victronenergy.com/media/pg/Orion_XS_12-12-50A_DC-DC_battery_charger/en/operation,-configuration-and-monitoring.html): low-temperature cutoff needs shared battery temperature
- [SmartShunt manual, interfacing](https://www.victronenergy.com/media/pg/SmartShunt/en/interfacing.html): temperature sharing with the optional sensor
- [Cloudflare plans](https://www.cloudflare.com/plans/sase-zero-trust.md) and [one-time PIN](https://developers.cloudflare.com/cloudflare-one/identity/one-time-pin/)
- [Pushover receipts](https://pushover.net/api/receipts): repeat and acknowledgement
- [Twilio toll-free registration change](https://www.twilio.com/en-us/changelog/business-registration-numbers-required-for-toll-free-messaging-p): sender registration requirement
- [Renogy RBT100LFP12SH manual](https://www.mygenerator.com.au/assets/files/RBT100LFP12SH_Manual.pdf) and [Core Mini self-heating manual](https://eu.renogy.com/cdn/shop/files/12V_100Ah_Self-Heating_Mini_Battery_UM.pdf): BMS limits and heating; the installed model may differ
