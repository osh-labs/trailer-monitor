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

The sensor reads one pack. Mount it on the pack that has no data port; the other four may report their own temperatures.

The sensor does not control solar charging. Cold protection on that path depends on the pack BMS; see below.

### Battery bank: five parallel packs

The bank is made of Renogy 100 Ah packs, each with its own BMS. Four have RS485 ports and one does not, so at least two models are in use. Exact models are not yet known [V]. Limits below come from two Renogy 12 V 100 Ah manuals, the Smart self-heating (RBT100LFP12SH) and the Core Mini self-heating:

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
- Mixed models may have different protection limits and share current unequally. Use the most restrictive limits of the models installed.

### Inferring pack condition

| Method | Covers | Phase |
|---|---|---|
| **A. Bank-level inference.** Compare voltage with SOC and load, and energy delivered with energy expected | Whole bank; slow; cannot identify the pack | First release |
| **B. Read four, infer the fifth.** Read each ported pack over RS485; fifth pack current = shunt current - sum of the other four | Each pack; quick when current is flowing | Later, after a bench test |

For method B, a pack near zero current while the others each carry several amps is suspect. The result is not valid at low current, where measurement errors dominate.

Method B feasibility:

- Community projects have read Renogy packs over RS485 Modbus at 9600 baud. No official register map was found, so it needs a bench test on these packs [V].
- The packs link to each other through their RS485 ports. Reading them must not disturb that link, and each needs its own address [V]. Read only; never write to a pack.
- The SRNE uses the same speed and could share the bus if it has RS485. If it has RS232 only, use an RS232-to-RS485 converter, because the controller has no fourth serial port.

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
| Possible pack offline | Bank inference (method A), later per-pack current (method B); levels to be set from recorded data | Data agrees | Warning |
| Device fault | Shunt, Orion, or SRNE reports a fault | Fault clears | By fault |
| No solar | Under 100 Wh by local sunset | Next day | Information |
| SOC not synchronized | 14 days since full charge | Full charge | Information |
| Shore lost | AC circuit off, inverter not commanded, 1 min | AC returns | Warning |
| Trailer offline (**cloud**) | No message for 15 min; 20 min in storage mode | Any message | Warning |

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

## 11. Battery heater (shore power only)

Purpose (decided): warm the bank so it can be charged from shore while the trailer is stored in low temperatures. The heater runs on 120 VAC and only on shore power. It never uses battery energy.

The Renogy manuals reviewed show the BMS blocking charge at or below 0 degrees C and restoring it at 5 degrees C. The heater therefore makes charging possible; it is not what protects the cells.

### Shore-only by wiring

The inverter feeds the same AC circuit, so "AC present" does not mean "shore present". Feed the heater from the branch that is live only when the interlock relay is in the "charger" position. The inverter cannot be commanded on in that position, so it cannot power the heater.

Take the feed ahead of the separate charger-inhibit contact, so the heater can run before charging starts. Drive it through its own external relay, piloted by R4. This keeps 120 VAC out of the controller enclosure and leaves the heater off if the controller fails.

### Sizing estimate [A]

| Quantity | Estimate | Basis |
|---|---|---|
| Heat to warm the bank | about 15 Wh per degree C | 55 kg at 1.0 kJ/kg-K |
| Warm from -10 to 8 degrees C | about 270 Wh | No heat loss |
| Time with a 150 W heater | about 2 h, longer in practice | No heat loss; insulation matters |
| Current at 120 VAC | about 1.3 A | 150 W |

The heater adds to the 40 A supply's estimated 5.5 A or more. Check the total against the existing 15 A switch if both share it.

### Sequence [P]

1. Charging is wanted: the storage rules in section 12 call for it, or a user requests a charge.
2. Shore is present and the inverter is off.
3. If any known pack temperature is below 5 degrees C, and charging can no longer wait, hold the 40 A supply off and heat to 8 degrees C.
4. Start charging. Reheat as needed to stay above 5 degrees C.
5. When charging ends, turn off both. Do not keep the bank warm between charges.

The user requests a *charge*, locally or remotely. There is no direct remote command to turn on the heater.

Stop and raise an alarm if temperature is missing or older than 60 s, does not rise as expected, or a maximum run time is reached.

### Unattended operation

The heater will run in storage with nobody present, so protection must not depend on the StamPLC:

- A thermal cutoff at the heater, wired in series, that works even if the relay sticks on
- Correct overcurrent and ground-fault protection for the branch
- A listed heater suitable for battery contact, with low surface temperature and even coverage of all five packs

Place the temperature measurement away from the heater surface. Otherwise it reads the heater, not the cells.

### Built-in pack heating

Some Renogy packs heat themselves when charge current is available. Identify the models first. With mixed models, some packs may have it and others not.

This is a control function and belongs in phase 4. The temperature sensor belongs in phase 2.

### Alternative considered: 12 V heater, also used to discharge the bank

Not adopted. The bank does not need discharging, because it is held ready for emergency use (section 12). A battery-fed heater would also warm the packs during discharge, and a stuck relay could drain the bank.

## 12. Storage: ready reserve

Normal storage condition (decided): shore connected, solar disconnected, bank mostly charged and available as emergency backup power. Reserve target (decided): 80% in summer, 90% in winter. Storage mode is therefore a standby mode, not a shutdown mode.

### Holding the reserve [P]

| Item | Value |
|---|---|
| Summer | Stop charging at 80%, restart at 75% [P] |
| Winter | Stop charging at 90%, restart at 85% [P] |
| Season change | User setting, with a reminder; not automatic by date |
| Cold weather | If a pack is below 5 degrees C, wait for warmer conditions until SOC is 5 points below the restart level; then heat and charge |
| Expected cycle | One 5% top-up about every 1.5 to 3 days, about 45 min at 32 A [A: 5 to 10 W modem load] |
| Full charge | Every 60 days, to synchronize the shunt SOC and balance cells |
| Controller failure | Charger stays permitted; the bank charges fully rather than running down |

Renogy recommends 30 to 50% for stored, disconnected packs. Holding 80 to 90% accepts more aging in exchange for backup capacity. High SOC in summer heat costs the most, which is why the summer target is lower.

### Top up before an expected outage

A "charge to 100%" request, local or remote, prepares the bank for a storm. It is a charger-on command, so it is allowed remotely. From the storage band it takes about 2 to 5 h, plus any warming time. It returns to the normal band after 7 days unless renewed [P]. The bank then drifts down slowly under the modem load.

An automatic top-up based on weather alerts is possible later. It is not in the first release.

| Starting SOC | Energy to the 10% emergency floor | Runtime at 100 W average AC load |
|---|---|---|
| 70% | about 3.8 kWh | about 28 h |
| 80% (summer target) | about 4.5 kWh | about 33 h |
| 90% (winter target) | about 5.1 kWh | about 38 h |
| 100% | about 5.8 kWh | about 42 h |

Estimates use 88% inverter efficiency, 12 W inverter idle draw, and a 10 W modem [A].

### Controllable 12 V load (under consideration)

Purpose: discharge the bank on command, without visiting the trailer. The inverter cannot do this in storage, because shore is connected. The lights and existing fans cannot run in storage.

The modem already discharges the bank whenever the charger is held off. An added load makes this faster:

| Load on the bank, charger off | Time for 10% (640 Wh) |
|---|---|
| Modem only, 5 to 10 W | about 3 to 5 days |
| Modem plus 40 W ventilation fan | about 13 h |
| Modem plus 120 W heater-fan | about 5 h |

Candidates:

| Candidate | Useful side effect | Assessment |
|---|---|---|
| Ventilation fan suited to unattended storage, 30 to 60 W | Removes summer heat, which ages cells and can exceed the StamPLC's 40 C limit | **Preferred** |
| Self-limiting (PTC) 12 V heater-fan, 100 to 150 W | Limits condensation and cold in winter | Second choice; unwanted heat in summer |
| Power resistor | None | Not recommended: hot surface in an unattended trailer |
| 12 V dehumidifier | Reduces mildew | Needs a drain; low power |

The fan needs weather-protected intake and exhaust openings that work with the trailer closed. It can also run for cooling alone, whether or not discharge is wanted.

Rules [P]:

- Discharge only when shore is present, so the load never uses the reserve in an outage.
- Stop at a set SOC, no lower than 10 points below target, or after a maximum time.
- Relay open means load off. Add a fuse and an independent low-voltage cutoff, so a stuck relay cannot drain the bank.

All four StamPLC relays are assigned. This load needs a fifth output [V: expansion module or I2C relay], or it must replace the modem power-cycle channel.

**Pack testing does not need this load.** Each charge at 32 A puts about 6 A into each pack, which is enough to see a pack that is not sharing current (section 3, method B). A small load draws only about 1 A or less per pack.

### Alerts while in storage [P]

- Shore lost for 1 min: warning by push. This may be the event the reserve exists for.
- SOC more than 10 points below target: warning, because the reserve is not being maintained. This is in addition to the 40% and 25% alarms.
- Charging requested but no charge current after warming: warning.
- Trailer offline: 20 min, based on 5 min reporting.
- SOC not synchronized: 75 days, instead of 14.

Starting the inverter in an outage still requires a person at the trailer, the shore cord unplugged, and the local arm button. Reaching the charge band after shore returns is automatic once the inverter is off.

## 13. Firmware structure

| Part | Responsibility |
|---|---|
| Device readers | SmartShunt, Orion, SRNE, inputs; no decisions |
| System state | One time-stamped snapshot with validity for every value |
| Calculations and alarms | Work only from the snapshot; testable on a PC |
| Storage | Outage buffer, settings, energy totals |
| Network | WiFi, clock, MQTT; may stall without affecting other parts |
| Interface | Screen, buttons, buzzer, local page |

Network work runs separately from device reading. A watchdog restarts a stalled controller, and the reset reason is reported.

## 14. Build order

| Step | Content | Depends on |
|---|---|---|
| M1 | Telemetry schema and simulated trailer data | Decisions in section 15 |
| M2 | Cloud: broker, storage, dashboard, offline alert, using simulated data | M1 |
| M3 | Firmware: snapshot, calculations, alarms, screen, with simulated devices | M1 |
| M4 | Firmware network link and outage buffer | M2, M3 |
| M5 | SmartShunt on the bench, then Orion | VE.Direct library release, hardware |
| M6 | SRNE reader | SRNE model and port identified |
| M7 | Trailer installation, 30-day run | M4, M5 |

M1 to M4 need no Victron hardware or trailer access.

## 15. Decisions

Decided 2026-12-25: Cloudflare authentication for the dashboard; push and text alerts; read-only local status page in the first release.

Also decided: alarm levels in section 7 as starting points; an existing Cloudflare domain will host the dashboard (name not recorded here); text alerts need a new provider account.

Open:

1. Exact models of the Renogy packs: the four with RS485 ports and the one without.
2. Add the temperature sensor to the SmartShunt order? Recommended; required for the heater.
3. Text provider, and who completes the sender registration.

Also decided: the battery heater is 120 VAC, shore power only, for charging in cold storage. Normal storage is on shore power with solar disconnected, holding 80% SOC in summer and 90% in winter, as an emergency reserve.

## 16. Sources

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
- Community work on Renogy pack RS485 data, unofficial: [renogy-smart-battery](https://github.com/Grmume/renogy-smart-battery), [ESPHome configuration](https://community.home-assistant.io/t/esphome-renogy-smart-battery-12v-100ah-configuration/580609)
