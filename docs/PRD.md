# Product Requirements

Status: draft 6, 2026-12-26. All owner decisions are recorded (section 1) and the design documents match. M1 (telemetry format and trailer simulator) is built. The M2 cloud software is built and tested on simulated data on a branch. Nothing is deployed, and no release is accepted.

This document states what the product must do and how each release is accepted. It does not repeat the designs. Each requirement names the document that holds the detail.

How to review:

1. Section 1 lists your decisions. Check that each is recorded as you meant it.
2. Skim the requirement tables in section 5. Read the Status column first: rows marked P or V are not yet settled.
3. Check section 6. Those are the tests that close each release.

Status codes: **D** decided by the owner. **P** proposed, not yet confirmed. **V** depends on a fact to be verified on the hardware or in a vendor manual.

If this document and a design document disagree, that is an error to report, not a choice to make. The fixed constraints in [VISION.md](VISION.md), section 3, win in every case.

## 1. Owner decisions (all answered 2026-12-25)

| # | Item | Decision |
|---|---|---|
| Q1 | Release split | Release 1 is monitoring plus the charger relay. Remote control is release 2. Automation is release 3 |
| Q2 | Charger relay | Installed with the StamPLC in release 1. Switched by three local rules: hold the storage reserve; supply off while a vehicle feeds the Orion; supply off while the inverter is commanded on. Remote charger on and off is release 2 |
| Q3 | Push provider | Pushover. It is the only alert channel |
| Q4 | Text alerts | Dropped on 2026-12-26. Sender registration is not worth the cost and effort for one recipient |
| Q5 | Dashboard access | Owner only at launch. View and control roles are still built |
| Q6 | Proposed values | All accepted as starting values, to be tuned from recorded data |
| Q7 | Pack-offline alarm | None in release 1. Levels are set after the 30-day run |
| Q8 | Trailer survey | Done in parallel with M1 to M4 |
| Q9 | Remote mode change | Allowed in release 1, including to and from storage, although it changes which charger rule applies |
| Q10 | 60-day full charge in storage | Release 2. In release 1, the owner leaves storage mode by hand when the "SOC not synchronized" notice appears |
| Q11 | Trailer link security | MQTT over TLS, certificates on both sides, device credential entered at the device |
| Q12 | Release 1 relay channel | R2 (coil off = supply permitted) and one external supply relay. R1, R3, and R4 follow in release 2 |

Open actions for the owner: buy the Pushover license; do the trailer survey ([DECISIONS.md](DECISIONS.md), section 3); deploy M2 and run its go-live checks ([DEPLOY.md](DEPLOY.md)).

## 2. Product

One 500 Ah battery bank in the SEM trailer serves three uses: camper, SEM classes and events, and emergency power while stored. The product adds remote monitoring and limited control to the existing power system. It does not redesign that system.

From anywhere, the user can answer four questions:

- How much energy is left?
- How long will it last?
- What is charging it?
- Is anything wrong?

Parts: an M5Stack StamPLC controller in the trailer, a Victron SmartShunt and Orion XS, the existing SRNE solar controller, the existing LTE modem, and one small cloud server with a dashboard. Architecture: [VISION.md](VISION.md), section 4. Hardware: [HARDWARE.md](HARDWARE.md).

## 3. Users

| User | Needs |
|---|---|
| Owner | Full view from anywhere, alerts, history, settings, and (release 2) remote control within the safety rules |
| Trained SEM staff at the trailer | Runtime before and during an event, clear alarms, and advisories that support the manual transfer procedure. No phone or login needed for the basics |
| Approved viewer | Read-only dashboard |
| Anyone in an emergency at the stored trailer | A charged bank that works with no internet, no cloud, and no owner present |

## 4. Scope

| Release | Roadmap phase | Content |
|---|---|---|
| 1. Monitoring | 0 to 2 | Survey, bench test, installation of the SmartShunt, Orion XS, Anderson inlet, StamPLC, and charger relay; dashboard, alerts, local display; local charger rules (Q2). No remote command changes power equipment |
| 2. Limited control | 3 | Remote charger command, inverter remote, interlock, bypass, vehicle check, modem power cycle, battery heater, storage reserve |
| 3. Automation | 4 | Rules by operating mode, automatic event reports, over-the-air update |

Not in any release:

- Replacement of BMS, fuse, breaker, or charger protection
- Automatic AC transfer, or any change to the manual transfer method
- Connection to building wiring
- Correction of the existing wiring limitations
- More than one trailer or more than one owner account
- Unattended or automatic inverter start

Deferred ideas and rejected ideas are listed in [DECISIONS.md](DECISIONS.md), sections 4 and 5.

## 5. Requirements

### 5.1 Safety rules (all releases)

These come from the fixed constraints. They are not open for change in this document.

| ID | Requirement | Status | Detail |
|---|---|---|---|
| SAF-1 | The shore/inverter transfer stays manual. The system only advises | D | VISION 3 |
| SAF-2 | The inverter starts only after a person at the trailer presses the arm button and confirms that the shore cord is unplugged. It never starts from the cloud alone, after a reset, or on loss of shore power | D | CONTROL 4 |
| SAF-3 | The 40 A supply and the inverter cannot be commanded on together. Relay wiring enforces this, not firmware alone | D | CONTROL 2 |
| SAF-4 | A remote "off" for the inverter or the charger is always accepted | D | CONTROL 4 |
| SAF-5 | With the controller failed or unpowered, the present manual procedure still works. Shore charging works as it does now, and a physical bypass restores the inverter | D | CONTROL 2, 3 |
| SAF-6 | A controller reset never starts the inverter and never turns on the heater | D | CONTROL 3 |
| SAF-7 | Control authority, highest first: protective devices; wired interlock and bypass; StamPLC rules; local user; cloud user. A lower level never overrides a higher one | D | VISION 4 |
| SAF-8 | The Orion's stored current limit is set to a value that is safe for the 40 A supply (about 32 A). Firmware never depends on a temporary limit for that protection | D; value V | CONTROL 5 |
| SAF-9 | The 40 A supply stays off while a vehicle feeds the Orion input. By firmware check from release 1. The reverse case, a vehicle connected while the supply is already on, is an accepted risk | D | CONTROL 5 |
| SAF-10 | The battery heater runs on shore power only, by wiring, and has a thermal cutoff that does not depend on the controller | D | CONTROL 7 |

### 5.2 Measurement and data (release 1)

| ID | Requirement | Status | Detail |
|---|---|---|---|
| MON-1 | Read the SmartShunt (with battery temperature), Orion XS, SRNE, the controller's own supply voltage and temperature, and two inputs: AC circuit energized, inverter commanded on | D; SRNE registers V | MONITORING 2 |
| MON-2 | The SmartShunt is the only source of SOC | D | MONITORING 2 |
| MON-3 | Every value has a validity state and an age. An unavailable or stale SOC is shown as unknown, never as 0% | D | TELEMETRY_PLAN 6 |
| MON-4 | Each device is set as not installed, online, or lost, so the system works with part of the hardware and raises no false alarm | D | MONITORING 2 |
| MON-5 | Calculate total load, runtime remaining (from the 15 min and 60 min average load, down to the SOC floor of the mode), time to full, energy in and out by source, and time since the last full charge | D; SOC floors P | MONITORING 4 |
| MON-6 | Sample each second. Report average, minimum, and maximum each minute (each 5 minutes in storage mode), a full status every 5 minutes and on every change, and a 5 s live view while someone watches the dashboard | D | TELEMETRY_PLAN 5 |
| MON-7 | During a link outage, keep records and events on the controller for about 11 days (about 56 days in storage mode). Send them after the link returns. The cloud keeps no duplicates | D | TELEMETRY_PLAN 9 |
| MON-8 | Energy totals and the operating mode survive a restart | D | TELEMETRY_PLAN 7 |
| MON-9 | The operating mode is set at the StamPLC or from the dashboard. In release 1 it changes reporting, alarms, and which local charger rule applies (CHG-2). It is not a power command (TEL-3) | D | TELEMETRY_PLAN 7 |
| MON-10 | Record the data needed to detect a disconnected battery pack (voltage against SOC and load). No alarm in release 1 (Q7) | D | MONITORING 3 |

### 5.3 Alarms and alerts (release 1)

| ID | Requirement | Status | Detail |
|---|---|---|---|
| ALM-1 | The StamPLC evaluates alarms. The screen and buzzer work with no internet | D | MONITORING 7 |
| ALM-2 | Alarms and starting levels are those in the alarm table: battery low, battery critical, low voltage, runtime short, battery cold, battery hot, enclosure hot, device lost, device fault, no solar, SOC not synchronized, shore lost, reserve low. Each has a delay and a separate clear level | D, as starting values | TELEMETRY_PLAN 8 |
| ALM-3 | Levels can be changed from the dashboard. The controller rejects a value outside its accepted range | D; ranges P | TELEMETRY_PLAN 8 |
| ALM-4 | The cloud raises "trailer offline" after 15 minutes with no message (20 minutes in storage mode) | D | MONITORING 7 |
| ALM-5 | Alerts go through Pushover only. Critical: repeats until acknowledged. Warning: one push, sent again as a repeating alert if not acknowledged in 30 minutes. Information: dashboard only. An alarm that clears stops its repeats | D; warning repeat P | MONITORING 8 |
| ALM-6 | Records sent late after an outage update history. They never cause a notification | D | TELEMETRY_PLAN 6 |
| ALM-7 | The controller sends a final status at 10% SOC, because the modem runs from the same bank | D | MONITORING 7 |
| ALM-8 | A check outside the server watches the server and notifies by its own route | D | MONITORING 10 |

### 5.4 Local interface (release 1)

| ID | Requirement | Status | Detail |
|---|---|---|---|
| LOC-1 | The StamPLC screen shows SOC, runtime, load, charge sources, alarms, and link status. Buttons change pages, select the mode, and silence the buzzer | D | MONITORING 9 |
| LOC-2 | A read-only status page on the trailer WiFi shows power status. It works when LTE or the cloud is down. It needs no login and shows nothing else | D | MONITORING 9 |
| LOC-3 | Device reading, calculations, alarms, and the local display do not depend on WiFi, LTE, or the cloud | D | MONITORING 11 |

### 5.5 Cloud and dashboard (release 1)

| ID | Requirement | Status | Detail |
|---|---|---|---|
| CLD-1 | Dashboard views: present state; trends for 24 hours, 7 days, and 30 days; alarms with acknowledgement; device health | D | MONITORING 10 |
| CLD-2 | Event report: the user starts and stops an event, then gets energy used, average and peak load, solar contribution, and SOC at start and end | D | MONITORING 10 |
| CLD-3 | Login through Cloudflare Access with a list of approved email addresses. The server has no public web port | D | MONITORING 8 |
| CLD-4 | One-minute history is kept long term, with an automatic backup off the server | D | MONITORING 10 |
| CLD-5 | The cloud runs on one small server (AWS Lightsail, $5 per month, 512 MB) | D | MONITORING 10 |

### 5.6 Link and security (release 1)

| ID | Requirement | Status | Detail |
|---|---|---|---|
| TEL-1 | The trailer starts every connection: MQTT over TLS, with a certificate on each side. The modem needs no inbound port | D | MONITORING 8 |
| TEL-2 | Messages are readable JSON with a schema version, at most 6,144 bytes each | D | TELEMETRY_PLAN 4, 11 |
| TEL-3 | The trailer accepts three inbound messages only: live-view request, alarm levels, and mode. None changes power equipment. A mode change to or from storage does change which local charger rule applies (CHG-2) | D | TELEMETRY_PLAN 5 |
| TEL-4 | The device credential is unique, entered at the device, and never in this repository or in a firmware image. The device can write to its own topics only | D | MONITORING 8 |
| TEL-5 | The message format works unchanged through a Blues Notecard, if one is added later | D | TELEMETRY_PLAN 16 |
| TEL-6 | Normal data use is about 66 MB per month, which the data plan covers | D | TELEMETRY_PLAN 11 |

### 5.7 Charger relay (release 1)

Decided 2026-12-25 (Q2). Design: CONTROL 9.

| ID | Requirement | Status | Detail |
|---|---|---|---|
| CHG-1 | An external relay, in series with the existing 15 A switch, turns the 40 A supply on and off. With the relay coil off, or the controller failed, the supply is permitted, so shore charging works as it does now | D; relay rating V | CONTROL 3 |
| CHG-2 | Storage mode holds the bank at 80% in summer and 90% in winter. Charging restarts 5 points lower. The season is a user setting | D | CONTROL 8, 9 |
| CHG-3 | The supply stays off while a vehicle feeds the Orion input (SAF-9) | D | CONTROL 5, 9 |
| CHG-4 | The supply stays off while the inverter is commanded on. This is a firmware rule only. The wired interlock (SAF-3) comes in release 2, and the manual procedure stays the control until then | D | CONTROL 9 |
| CHG-5 | A relay decision never uses an unavailable or stale value. If SOC is not valid, the supply stays permitted | P | CONTROL 9 |
| CHG-6 | The relay has minimum on and off times. Each change is reported as an event with its reason | D; times P | CONTROL 9 |
| CHG-7 | No battery heater exists in release 1. Below 0 °C the pack BMS blocks charging, and the reserve can fall until the bank warms. The reserve-low alarm reports it | D | CONTROL 7 |

### 5.8 Control (release 2)

| ID | Requirement | Status | Detail |
|---|---|---|---|
| CTL-1 | Remote charger on and off, through the relay of CHG-1. Remote "on" is accepted when the interlock and vehicle checks pass | D | CONTROL 3, 4 |
| CTL-2 | Turn the inverter off through its remote input, in series with the existing switch. "On" follows SAF-2 | D; circuit V | CONTROL 2 |
| CTL-3 | The arm button opens a window of 5 minutes for one start command. Arming clears on use, timeout, reset, or an energized AC circuit | D | CONTROL 4 |
| CTL-4 | Every remote command has an ID, an expiry, an answer with a reason, and an audit record. An expired command is dropped, never queued | D | CONTROL 4 |
| CTL-5 | View and control are separate user roles | D | CONTROL 4 |
| CTL-6 | Show advisories for the manual transfer. Show "AC source unknown" when inputs are stale or conflict | D | CONTROL 6 |
| CTL-7 | Turn the inverter off automatically at 20% SOC (10% in emergency mode). An unavailable SOC does not trigger this; battery voltage is the fallback | D | CONTROL 4 |
| CTL-8 | Reduce Orion current over VE.Direct when needed, for example for a small alternator | D | CONTROL 5 |
| CTL-9 | Power-cycle the LTE modem with a relay | D | CONTROL 3 |
| CTL-11 | In storage, do a full charge every 60 days to synchronize the SOC | D | CONTROL 8 |
| CTL-12 | A "charge to 100%" request, local or remote, prepares for an expected outage. It ends after 7 days unless renewed | D | CONTROL 8 |
| CTL-13 | The heater runs only as part of a charge request, when a pack is below 5 °C, and heats to 8 °C. It stops with an alarm if the temperature is missing, does not rise, or a time limit is reached. There is no direct heater command | D; sequence P | CONTROL 7 |

### 5.9 Automation (release 3)

| ID | Requirement | Status | Detail |
|---|---|---|---|
| AUT-1 | Each operating mode applies its own rules for the supply, inverter permission, reporting, and alerts | P | VISION 5 |
| AUT-2 | Signed over-the-air firmware update with rollback. No update while the inverter is active | P | MONITORING 11 |

### 5.10 General

| ID | Requirement | Status | Detail |
|---|---|---|---|
| GEN-1 | The repository is public. No secret, address, serial number, location, or schedule is committed | D | CLAUDE.md |
| GEN-2 | Calculations and alarm logic can be tested on a PC with simulated trailer data, without hardware | D | TELEMETRY_PLAN 13 |
| GEN-3 | A watchdog restarts a stalled controller. The reset reason is reported | D | MONITORING 11 |
| GEN-4 | The controller is rated 0 to 40 °C. Measure the mounting location in summer and winter before the installation | V | HARDWARE 5 |
| GEN-5 | The monitoring load stays small against the bank: about 14 Wh per day for the controller. The modem (120 to 240 Wh per day, to be measured) is the larger load | D; modem V | HARDWARE 2 |

## 6. Acceptance

A release is accepted when every line passes.

| Release | Test |
|---|---|
| 1, bench | 7 days of valid data from the SmartShunt, Orion XS, and SRNE |
| 1, bench | The Orion holds its stored current limit on a bench supply |
| 1, bench | Relay state through reset, crash, and brownout is known |
| 1, installed | 30 days in service |
| 1, installed | A deliberate LTE outage: the offline alert arrives, the history has no gap after the link returns, and no alert is sent for an old condition |
| 1, installed | Shore and vehicle charging stay within current and temperature limits |
| 1, installed | A test critical alarm sounds on a phone in silent mode and repeats until acknowledged. The dashboard shows the acknowledgement |
| 1, installed | With LTE off, the screen and the local page still show status |
| 1, installed | With the controller unpowered, shore charging works through the relay as it does now |
| 1, installed | In storage mode, the bank completes one cycle: charging stops at the target and restarts 5 points lower |
| 1, installed | The supply stays off with vehicle voltage at the Orion input, and with the inverter commanded on |
| 2 | The interlock holds when bad commands are forced |
| 2 | With the controller unpowered, the manual procedure works, including the bypass |
| 2 | An inverter start without the local arm is rejected. A reset during an armed window clears it |
| 2 | With the heater relay forced on, the thermal cutoff limits the temperature |
| 3 | One full SEM event with correct advisories and no unplanned shutdown |

## 7. Build sequence and blockers

Software steps M1 to M4 need no Victron hardware and no trailer access.

| Step | Content | Blocked by |
|---|---|---|
| Survey | Trailer facts in DECISIONS 3 | Owner's time at the trailer |
| M1 | Message format and trailer simulator. Planned: 14 slices in [plans/telemetry-m1/PLAN.md](plans/telemetry-m1/PLAN.md) | Owner's go-ahead |
| M2 | Cloud: broker, storage, dashboard, offline alert, with simulated data. Built and tested on simulated data on a branch; not deployed. 18 slices in [plans/cloud-m2/PLAN.md](plans/cloud-m2/PLAN.md) | Go-live is the owner's: server, domain, Cloudflare and Pushover accounts, Pushover license ([DEPLOY.md](DEPLOY.md)) |
| M3 | Firmware: snapshot, calculations, alarms, screen, with simulated devices | M1 |
| M4 | Firmware link and outage buffer | M2, M3 |
| M5 | SmartShunt and Orion on the bench | Hardware; a tagged release of the VE.Direct library with SmartShunt and Orion XS support. That work is on an unmerged branch and is not yet tested on hardware |
| M6 | SRNE reader | Survey: SRNE model and port |
| M3 addition | Charger rules CHG-2 to CHG-6, tested against the simulator; relay state and event added to the message registry | M1 |
| M7 | Installation, with the charger relay, and 30-day run | M4, M5, M6; survey: controller temperature, 40 A supply model and input current, what else the 15 A switch feeds; bench: relay state through reset |
| Release 2 design | Interlock relay, bypass, heater | Survey: inverter model and remote circuit, AC circuit layout, pack models |

## 8. Main risks

The full list is in [VISION.md](VISION.md), section 7. The ones most likely to change this document:

| Risk | Effect on requirements |
|---|---|
| The trailer is hotter or colder than the controller's 0 to 40 °C rating | Different mounting place, ventilation, or controller |
| The inverter has a power button that bypasses its remote circuit, or its response to shore power while running is unsafe | CTL-2 and the interlock design change |
| The SRNE model does not follow the Modbus document on file | MON-1 for solar is delayed; the rest of release 1 is not |
| The VE.Direct library fails on real hardware | M5 is delayed |
| Pushover is the only alert channel and gives no delivery guarantee | The dashboard shows unacknowledged alarms. A second channel can be added later without a change on the trailer |
| Owner of firmware and cloud is one person | Keep the design small. A Victron Cerbo GX remains the fallback for basic monitoring (VISION 8) |

## 9. Small errors found in the documents

Found during reviews. Both are corrected.

| Where | Error |
|---|---|
| README.md | The document table does not list TELEMETRY_PLAN.md. Slice S2 of the M1 plan adds it. Corrected |
| MONITORING.md, section 8 | An emergency message was said to repeat "at most 50 times and for at most 3 hours". With a 60 s repeat, 50 repeats last 50 minutes. Corrected to the decided values (repeat every 60 s, expire after 3,000 s) |
