# Telemetry Format and Simulator Plan (step M1)

Status: revision 7. The owner answered every decision on 2026-12-25 and 2026-12-26 (section 14). Nothing here is built. No code is written until the owner asks for the build to start.

Labels: [A] assumption, [P] proposal not yet confirmed, [V] needs verification on the hardware or in the vendor manual. Items in section 14 are decided. Other details in sections 4 to 12 are [P].

Revision 2 replaced the binary encoding of revision 1 with readable JSON, at the owner's request. Revision 3 added four format rules so the same messages can travel through a Blues Notecard later (section 16). Revision 4 records the owner's decisions: a 96-byte outage record, a third inbound message that sets the mode, and third-party packages allowed. Revision 5 (2026-12-26) aligns the plan with [PRD.md](PRD.md): the simulated plant gains the charger relay and a controller hook, and runtime gets its SOC floor. No message, name, or byte count changes. Revision 6 (2026-12-26) records decisions D14 to D16: `battery_cold` and `battery_hot` thresholds in whole degrees (`config` example is 846 bytes), device faults sent as warning, and no bank charge when cold. Revision 7 (2026-12-26) records decision D17: the message limit is 6,144 bytes and the planned firmware MQTT buffer 8 KB. No message content changes. Earlier revisions are in git history.

## 1. Summary

- **Encoding:** plain JSON with descriptive names, engineering units, and ISO times. A one-minute message is about 1.0 KB and a status message about 1.4 KB.
- **Cost of JSON:** about 66 MB per month instead of about 24 MB with a binary encoding [A]. The owner's data plan is multi-GB, so this is accepted (2026-12-25). The 600-byte figure in MONITORING.md no longer holds.
- **Messages:** five outbound formats and three inbound (live-view request, alarm thresholds, mode). Backfill reuses the minute and event formats on its own topics.
- **Blues Notecard:** every message works unchanged as a Note body. The limit is Notehub's charge per event, about $35 per month at the 60 s interval, not the format (section 16).
- **Outage buffer:** JSON does not fit in flash (17 MB for two weeks, against about 1.9 MB free). The firmware stores a compact binary record and converts it to JSON before sending. Nothing binary goes over the link. 64 bytes is enough only for a reduced set; the owner chose 96 bytes, which holds about 11 days in 1.5 MiB.
- **Simulator:** Python 3.9+, integer arithmetic, seeded. Third-party packages are allowed; only `paho-mqtt` is used so far. It writes the same JSON the firmware will publish.
- **Build:** 14 slices in 5 waves. Detail is in [plans/telemetry-m1/PLAN.md](plans/telemetry-m1/PLAN.md).
- **Owner input:** all 13 decisions are answered (section 14). MONITORING.md and CLAUDE.md are updated to match.

## 2. Inputs

Read on `main`: CLAUDE.md, VISION.md, DECISIONS.md, MONITORING.md, CONTROL.md, HARDWARE.md, SOURCES.md.

VE.Direct library `osh-labs/VE.Direct_mppt_arduino`, read only, retrieved 2026-12-25:

| Item | Finding |
|---|---|
| Where the SmartShunt and Orion XS work is | Branch `claude/hopeful-cannon-7uvmg8`, not merged to `main`. Its PROGRESS.md shows all nine slices verified and no pull request. Tags `v0.1.0` and `v0.1.1` predate it |
| Validation | Synthetic frames only. Not validated on hardware |
| Field state | `VeDirectFieldState`: `VE_STATE_NEVER` = 0, `VE_STATE_VALID` = 1, `VE_STATE_UNAVAILABLE` = 2 |
| Field reading | `VeReading { int32_t value; state; uint32_t ageMs; }`. `value` is 0 unless valid. `ageMs` counts from the last receipt, valid or not. `fresh(maxAgeMs)` tests validity and age |
| Stale data | Not a library state. The application derives it from the age |
| SmartShunt accessors | `voltage_mV`, `current_mA`, `power_W`, `consumed_mAh`, `soc_permille`, `timeToGo_min` (-1 = infinite), `temperature_C` (whole degrees), `alarmReason`, `secondsSinceFullCharge`, `dischargedEnergy_Wh`, `chargedEnergy_Wh`, others |
| Orion XS accessors | `inputVoltage_mV` (10 mV steps), `inputCurrent_mA` (0.1 A steps), `inputPower_W`, `outputVoltage_mV`, `outputCurrent_mA`, `chargeState`, `offReason`, `errorCode`. Charger temperature needs optional HEX polling |
| Link health | `msSinceLastBlock()`, `validBlockCount()`, `invalidBlockCount()` per device |

These names can still change before a release. The telemetry format uses its own names and units, and the firmware maps to them in one place (M3).

## 3. Conflicts and gaps found in the docs

None of these is resolved here. Each has a proposal that the rest of this plan uses, so the plan can be read end to end.

| # | Finding | Proposal used in this plan |
|---|---|---|
| C1 | The task asks for `docs/TELEMETRY_PLAN.md`. CLAUDE.md requires plans at `docs/plans/<plan-name>/PLAN.md` with a PROGRESS.md | Both. This file holds the design; `plans/telemetry-m1/PLAN.md` holds the slices and is the authority for them |
| C2 | MONITORING section 5 uses a "Normal" reporting condition. VISION section 5 has no such mode | Decided: every mode except Storage reports at 60 s. No new mode |
| C3 | Reporting interval and several alarms depend on the mode. Phase 2 allows two inbound messages, the buttons "change pages and silence the buzzer", and the local page is read-only. No doc says how the mode is set in phase 2 | Decided: mode is set at the StamPLC or from the dashboard with a third inbound message, `in_mode`. MONITORING sections 8 and 9 are updated |
| C4 | MONITORING section 5 calls for one-minute records and a 5-minute storage interval. The record length in storage is not stated | Decided: in storage, one record covers 300 s. Each record carries its window length |
| C5 | MONITORING section 1 gives the StamPLC "about 2 weeks" of history. Section 6 keeps one hour in RAM and writes flash "only during outages" | Flash is written only during outages. "2 weeks" was the buffer capacity; with the 96-byte record it is about 11 days in 1.5 MiB, accepted by the owner. MONITORING sections 1 and 6 are updated |
| C6 | MONITORING section 6 buffers one-minute records. It does not say what happens to alarm and state-change events raised during an outage | Decided: events use the same buffer |
| C7 | The storage top-up cycle needs the charger relay, which was planned for phase 3 | Resolved after revision 4 (2026-12-25): the relay is installed in phase 2 and switched by local rules (CONTROL section 9). The M1 simulator scripts the charger relay, because the rules are firmware logic (M3). The plant and runner are built so that M3 can run the rules against them (section 13). The season target is a local setting, reported in the `config` message |
| C8 | MONITORING section 7 says every alarm needs a delay and a clear level. Battery cold, battery hot, and enclosure hot have no delay; several have no clear level | Decided: 60 s delay, and the clear levels in section 8, as starting values |
| C9 | HARDWARE section 6 says to pin a tagged library release. MONITORING section 2 describes the three field states as existing. They exist only on the unmerged branch in section 2 | No action in M1. M5 depends on a release |
| C10 | The total-load formula in MONITORING section 4 needs three devices. Its result when one is lost or not installed is not defined | Not installed counts as 0 A. Lost makes the load unavailable |
| C11 | MONITORING section 5 assumes 600 bytes per message and 26 MB per month. Readable JSON is 1.0 to 1.4 KB per message and about 66 MB per month [A] | Decided: JSON and its data use are accepted. MONITORING section 5 is updated |
| C12 | MONITORING section 6 says 64 bytes per record and about 2 weeks in 1.5 MB. The owner chose 96 bytes | Decided: keep the 1.5 MiB buffer and accept about 11 days. MONITORING section 6 is updated |

## 4. Encoding

### Comparison

All figures are for the same one-minute record, measured with a throwaway script that is not committed. The Protocol Buffers figure is calculated, not built.

| Encoding | Bytes | Readable without a tool | Complexity |
|---|---|---|---|
| **JSON, descriptive names (this plan)** | **1,004** | **Yes** | Lowest. Standard libraries on both sides |
| JSON, numeric names and arrays | 503 | Partly | Low, but a lookup table is needed to read it |
| CBOR, integer keys (revision 1) | 233 | No | Low to medium. Needs a decode tool |
| MessagePack, integer keys | 214 | No | Same as CBOR |
| Protocol Buffers | about 240 to 320 | No | Medium. Code generation in both builds |

### Decision basis

There is no technical reason that rules JSON out. The ESP32-S3 builds a 1.4 KB message easily, and the server parses it with the standard library. The costs are:

| Cost | JSON | Binary (revision 1) |
|---|---|---|
| Data per month, not in storage [A] | 56 MB payload + 10 MB overhead | 13 MB + 10 MB |
| Data per month, storage mode [A] | 24 MB | 8.5 MB |
| Live view, per hour | 0.35 MB | 0.17 MB |
| Backfill after a 14-day outage | 21 MB, 5.6 h at one message per second | 2.2 MB, 1.6 h |
| MQTT buffer on the device | 8 KB [P] | 1 KB |
| Outage record in flash | Binary in both cases; see section 9 | |

The owner's data plan is multi-GB, so data volume is not a constraint (2026-12-25). If that changes, the window length and the status interval are settings, not part of the format.

### Rules [P]

1. UTF-8 JSON, one object per message, no extra whitespace on the link.
2. Names are lowercase with underscores and end in the unit: `_v`, `_a`, `_w`, `_wh`, `_ah`, `_pct`, `_c`, `_s`, `_min`, `_dbm`, `_kb`.
3. Numbers have a fixed count of decimals per field, written from integers. The firmware does not use floating point to format them.
4. Times are ISO 8601 UTC to the second, for example `2027-01-15T17:21:00Z`.
5. States, modes, alarms, and events are words, not codes. Codes that come from a device (Victron charge state, SRNE fault bits) stay as the device's numbers.
6. One registry file (`telemetry/schema/registry.json`) lists every name, unit, decimal count, range, word, and alarm. Code and the reference document are generated from it or checked against it.
7. Every message names itself: `"message": "minute"`. The body can be understood without its topic.
8. No arrays. A list is an object keyed by name. Each name has one JSON type; a number may also be `null`.
9. Every value is always written, including 0 and `false`. A reader treats a missing value as not available, never as 0.
10. No name at the top level of a message equals a Notehub event field name. The registry holds the list.

Rules 7 to 10 cost about 20 bytes per message on MQTT and are what a Blues Notecard needs (section 16).

## 5. Transport and topics

Decided or proposed elsewhere: MQTT over TLS, started by the trailer, client certificates, QoS 1.

`<id>` is a neutral device label such as `demo1`. It is set in git-ignored configuration and is never a serial number.

| Topic | Direction | QoS | Retained | Content |
|---|---|---|---|---|
| `tm/<id>/minute` | Out | 1 | No | Average, minimum, and maximum for one window |
| `tm/<id>/status` | Out | 1 | Yes | Every value now, energy totals, active alarms, system information |
| `tm/<id>/event` | Out | 1 | No | Alarm raised or cleared, state change |
| `tm/<id>/live` | Out | 0 [P] | No | Short snapshot every 5 s while requested |
| `tm/<id>/config` | Out | 1 | Yes | Thresholds in effect; result of the last request |
| `tm/<id>/backfill_minute` | Out | 1 | No | Buffered minute record, reduced field set |
| `tm/<id>/backfill_event` | Out | 1 | No | Buffered event, same format as `event` |
| `tm/<id>/in/live` | In | 1 | No | Message `in_live`. Starts or extends 5 s reporting |
| `tm/<id>/in/thresholds` | In | 1 | No | Message `in_thresholds`. Partial or full threshold set |
| `tm/<id>/in/mode` | In | 1 | No | Message `in_mode`. Sets the operating mode |

The device may publish under `tm/<id>/` except `in/`, and subscribe to `tm/<id>/in/#` only. `tm/<id>/in/command` and `tm/<id>/result` are reserved for phase 3 and unused in phase 2. The firmware ignores any other inbound topic.

### When each message is sent [P]

| Condition | `minute` | `status` | `event` | `live` |
|---|---|---|---|---|
| Any mode except Storage | Every 60 s | Every 5 min | On occurrence | No |
| Storage | Every 300 s | Every 5 min | On occurrence | No |
| Live view requested | Unchanged | Unchanged | Unchanged | Every 5 s until 600 s after the last request |
| Alarm raised or cleared; mode, device, or input change | Unchanged | At once, at most one per 5 s | At once | Unchanged |
| Connect or reconnect | Resumes | At once | Resumes | No |
| SOC reaches 10% | Unchanged | At once, reason `final` | At once | No |

After a reconnect the order is `status`, `config`, then live traffic, with backfill at no more than one message per second, oldest first.

## 6. Common rules

### Header

| Name | In | Meaning |
|---|---|---|
| `v` | All | Schema version. 1 |
| `message` | All | The message name: `minute`, `status`, `event`, `live`, `config`, `backfill_minute`, `backfill_event`, `in_live`, `in_thresholds`, `in_mode` |
| `boot` | All outbound | Boot number. Stored on the device; plus 1 at each start |
| `seq` | `minute`, `event` | Record number within the boot, from 1 |
| `time` | All | UTC time. For `minute`, the end of the window. `null` if the clock was never set |
| `time_uncertain` | All outbound | `true` until the clock has been set from network time in this boot |
| `uptime_s` | All outbound | Seconds since boot |
| `request`, `expires` | Inbound | Request number and expiry time |

- `minute` and `event` are records. (`boot`, `seq`) is unique, in order of creation, and the same in the live message and in the backfilled copy.
- `status`, `live`, and `config` are snapshots. The newest by (`boot`, `uptime_s`) wins.
- A record with an uncertain time can be placed from any record of the same boot with a certain time: `time = time_ref - (uptime_ref - uptime)`.
- `status` carries `counter_id`, a random number chosen when the boot counter is created. A new value tells the cloud that boot numbers restarted, for example after the flash was erased. The outage buffer is erased at the same time.

### Values, state, and age

| Case | In the message |
|---|---|
| Valid and fresh | A number. Its age is the `age_s` of its device group |
| Never received, unavailable, or stale | `null`, plus an entry in `not_valid`: `"soc_pct": {"state": "unavailable", "age_s": 3}` |
| Device not installed | The value is omitted. The group holds only `"state": "not_installed"` |

- States in `not_valid`: `never` (not received since boot; no age), `unavailable` (the device sent `---` or an unreadable value), `stale` (was valid; not refreshed within the stale limit).
- **An unavailable SOC is `null`. It is never 0.**
- `not_valid` is the authority. A value listed there is not valid, whatever arrives in its place.
- `never` and `unavailable` come from the VE.Direct library. `stale` is added by the firmware from the age. Stale limits [P]: VE.Direct 5 s, SRNE 15 s, StamPLC 30 s.
- A derived value is not valid when any input is not valid. It takes the worst state and the largest age.
- In `minute`, a value is `{"avg": .., "min": .., "max": ..}` or a single last value, as the field table says. It is `null` only if no sample in the window was valid. If the value was not valid at the end of the window, it is also listed in `not_valid`.

### Device state

Each device group (`shunt`, `orion`, `solar`) starts with:

| Name | Meaning |
|---|---|
| `state` | `online`: a valid frame arrived in the last 60 s. `lost`: none for 60 s, or none yet since boot. `not_installed` |
| `age_s` | Seconds since the last valid frame. `null` if none since boot |
| `coverage_pct` | `minute` only. Share of seconds in the window with a fresh sample |

The "device lost" alarm keeps its own 60 s raise and clear delays, so a device that has not yet spoken after a restart is reported `lost` without an alarm. Reserved group names: `pack1` to `pack5`, `heater`, `control`.

### Duplicates, backfill, and notifications

| Rule | Detail |
|---|---|
| Duplicates | The cloud keeps one row per (`counter_id`, `boot`, `seq`). A live `minute` replaces a backfilled copy; a backfilled copy never replaces a live one |
| What is backfill | Everything on the two backfill topics. The device sends a record live only within 30 s of creating it [P]; after that it goes to the buffer |
| Late live records | A live `event` with a certain time that arrives more than 300 s late is treated as backfill [P] |
| Notifications | Sent only for a live `alarm_raised` event, or for an alarm that the connect-time `status` lists as active and the cloud did not know. Never from backfill |
| Alarms that came and went during an outage | History only |
| Restart during an alarm | The cloud keeps the alarm for 15 min after a `boot` event unless a clear event arrives, so the firmware's raise delay does not cause a second notification [P] |

The last three rows are requirements on the cloud (M2). They are listed here because the format has to support them.

## 7. Messages

| Message | Content after the header |
|---|---|
| `minute` | `mode`, `window_s`, groups `shunt`, `orion`, `solar`, `plc`, `inputs`, `derived`, `alarms` (active alarm name to `true`), `not_valid` |
| `status` | `reason`, `mode`, the same groups with every field, `totals`, `alarms` (active alarm name to `level` and `active_s`), `not_valid`, `system` |
| `live` | `mode`, 12 values without groups, `alarms`, `not_valid` |
| `event` | `event_name`, then the names in the event table |
| `config` | `revision`, `request` (the request answered), `result`, `rejected` (alarm name to the reason word), `reserve_target_pct`, `thresholds` |
| `backfill_minute` | As `minute`, with the reduced field set of section 9 and no ages |
| `backfill_event` | As `event` |
| `in_live` | `request`, `time`, `expires` |
| `in_thresholds` | `request`, `time`, `expires`, `thresholds` (alarm name to `raise`, `clear`, `delay_s`) |
| `in_mode` | `request`, `time`, `expires`, `mode` |

- `totals`: lifetime energy counters in Wh. They are stored on the device and never decrease. `reset_count` rises by 1 if they are ever reset, so the cloud can tell a reset from a step. Energy per day and per event is computed in the cloud from differences.
- `system`: `firmware`, `reset_reason`, `counter_id`, `backfill_waiting`, `backfill_lost`, `live_s_left`.
- `reason`: `interval`, `change`, `alarm`, `connect`, `final`.
- `result`: `applied`, `out_of_range`, `wrong_order`, `unknown_alarm`, `unknown_mode`, `not_allowed`, `expired`, `unsupported_version`, `malformed`. A request is applied whole or not at all.
- Modes: `not_set`, `storage`, `shore`, `event`, `vehicle_charge`, `emergency`, `bypass` (VISION section 5).
- Levels: `information`, `warning`, `critical`.
- Serial numbers are never sent. The VE.Direct `SER#` field is not read.

### Events

| `event_name` | Other names |
|---|---|
| `alarm_raised` | `alarm`, `level`, `value`, `threshold`, `fault_code` (device faults only) |
| `alarm_cleared` | `alarm`, `level`, `value`, `active_s` |
| `mode_changed` | `mode`, `previous`, `source` (`local` or `remote`), `request` (remote only) |
| `request_rejected` | `request`, `result` |
| `device_changed` | `group`, `state`, `previous` |
| `input_changed` | `input`, `value` |
| `boot` | `reset_reason`, `firmware` |
| `clock_set` | `source` (`network`, `rtc`, or `notecard`), `step_s` |
| `link_restored` | `outage_s`, `waiting` |
| `buffer_overflow` | `lost` |
| `thresholds_changed` | `request`, `revision` |
| `final_status` | `soc_pct` |

Phase 3 adds control events with new names. Nothing here changes.

The phase 2 charger relay needs a relay state and a change event with a reason. They are not in the M1 registry. They are added with the charger rules in M3, in the reserved `control` group, as new names under versioning rule 2. No existing message, example, or byte count changes.

### Mode from the dashboard (decided)

- `in_mode` changes reporting, alarms, and which local charger rule applies (CONTROL section 9). It is not a power command: it cannot turn the supply on against the vehicle or inverter check, and it has no effect on the inverter.
- The device answers with a `mode_changed` event and a `status`, or with `request_rejected`.
- `bypass` cannot be set remotely, because it is a physical switch position [P]. The answer is `not_allowed`.
- The mode is stored on the device and survives a restart. A change at the StamPLC always wins over an older remote request.
- **Phase 3:** a mode change will then also permit the inverter (VISION section 5). From phase 3, `in_mode` must follow the command rules in CONTROL section 4: control role, audit record, and no path to an inverter start without the local arm.

## 8. Fields and alarms

### Field table

"Dec" is the count of decimals. "Minute" shows what the minute record carries: A = average, minimum, and maximum; L = last value. "Backfill" shows what survives in the outage buffer.

| Name | Group | Source | Dec | Range | Minute | Live | Backfill |
|---|---|---|---|---|---|---|---|
| `battery_v` | shunt | Shunt `V` | 3 | 0 to 20 | A | Yes | avg, min, max |
| `battery_a` | shunt | Shunt `I`, + charge | 2 | -500 to 500 | A | Yes | avg, min, max; limited to +/-327.67 |
| `battery_w` | shunt | Shunt `P` | 0 | -7,000 to 7,000 | | | |
| `soc_pct` | shunt | Shunt `SOC` | 1 | 0 to 100 | L | Yes | last |
| `consumed_ah` | shunt | Shunt `CE` | 1 | -600 to 0 | | | |
| `time_to_go_min` | shunt | Shunt `TTG` | 0 | -1 = not discharging; 0 to 65,535 | | | |
| `battery_temp_c` | shunt | Shunt `T` (whole degrees) | 0 | -40 to 85 | L | Yes | last |
| `shunt_alarm_bits` | shunt | Shunt `AR` | 0 | 0 to 65,535 | | | |
| `since_full_charge_min` | shunt | Shunt `H9` | 0 | 0 to 1,000,000 | | | |
| `shunt_discharged_wh` | shunt | Shunt `H17` | 0 | 0 to 4.2e9 | | | |
| `shunt_charged_wh` | shunt | Shunt `H18` | 0 | 0 to 4.2e9 | | | |
| `orion_in_v` | orion | Orion `DC_IN_V` | 2 | 0 to 20 | A | Yes | avg, min, max |
| `orion_in_a` | orion | Orion `DC_IN_I` | 1 | 0 to 60 | A | | max |
| `orion_in_w` | orion | Orion `DC_IN_P` | 0 | 0 to 1,000 | | | |
| `orion_out_v` | orion | Orion `V` | 3 | 0 to 20 | | | |
| `orion_out_a` | orion | Orion `I` | 2 | 0 to 60 | A | Yes | avg, min, max |
| `orion_state` | orion | Orion `CS` (Victron code) | 0 | 0 to 255 | L | | last |
| `orion_off_bits` | orion | Orion `OR` | 0 | 0 to 4.2e9 | | | |
| `orion_error` | orion | Orion `ERR` (Victron code) | 0 | 0 to 255 | L | | |
| `orion_temp_c` | orion | Orion HEX poll [P] | 1 | -40 to 100 | | | |
| `pv_v` | solar | SRNE [V] | 1 | 0 to 150 | A | | |
| `pv_a` | solar | SRNE [V] | 2 | 0 to 50 | | | |
| `pv_w` | solar | SRNE [V] | 0 | 0 to 800 | A | Yes | avg, min, max |
| `solar_a` | solar | SRNE charge current [V] | 2 | 0 to 60 | A | Yes | avg |
| `solar_state` | solar | SRNE charge state [V] | 0 | 0 to 15 | L | | last |
| `solar_fault_bits` | solar | SRNE fault bits [V] | 0 | 0 to 4.2e9 | | | |
| `solar_temp_c` | solar | SRNE controller temperature [V] | 0 | -40 to 100 | L | | |
| `solar_battery_temp_c` | solar | SRNE battery probe, if fitted [V] | 0 | -40 to 85 | | | |
| `solar_today_wh` | solar | SRNE daily yield [V] | 0 | 0 to 10,000 | | | |
| `plc_v` | plc | StamPLC supply voltage | 2 | 0 to 36 | A | | avg, min, max |
| `enclosure_temp_c` | plc | StamPLC enclosure temperature | 1 | -40 to 100 | L | | last, whole degrees |
| `wifi_dbm` | plc | WiFi signal | 0 | -120 to 0 | | | |
| `free_kb` | plc | Free memory | 0 | 0 to 512 | | | |
| `ac_on` | inputs | AC circuit energized | | `true`, `false` | L | Yes | Yes |
| `inverter_cmd` | inputs | Inverter commanded | | `true`, `false` | L | Yes | Yes |
| `load_a` | derived | Solar + Orion output - shunt | 2 | -10 to 400 | A | Yes | avg, min, max |
| `runtime_15_min` | derived | Runtime at the 15 min average load, down to the SOC floor | 0 | -1 = no load; 0 to 65,535 | | Yes | |
| `runtime_60_min` | derived | Runtime at the 60 min average load, down to the SOC floor | 0 | Same | | | |
| `time_to_full_min` | derived | Time to full | 0 | -1 = not charging; 0 to 65,535 | | | |
| `ac_source` | derived | `shore`, `inverter`, `none`, `unknown` | | | | | |
| `solar_wh`, `orion_wh`, `load_wh` | totals | Lifetime energy | 0 | 0 to 4.2e9 | | | |

- Every field is in `status`.
- The SRNE's own SOC is not a field. The SmartShunt is the only SOC source.
- Power for the Orion output, solar charge, and load is voltage times current, computed by the reader.
- Runtime (PRD MON-5) = (`soc_pct` - SOC floor of the mode) x bank capacity / average `load_a` over the last 15 or 60 minutes. It is 0 at or below the floor, and not valid when SOC or load is not valid. SOC floors [P]: 20% in every mode, 10% in emergency mode, from CONTROL section 4. Bank capacity is a device setting, 500 Ah. Both are in the registry, not in the messages.

### Alarms

Defaults are from MONITORING section 7, with the delays and clear levels the owner accepted as starting values on 2026-12-25. "Accepted range" is what the device allows for the raise level in an `in/thresholds` message [P].

| Alarm | Raise | Clear | Delay, s | Level | Accepted range |
|---|---|---|---|---|---|
| `battery_low` | `soc_pct` < 40.0 | > 45.0 | 300 | Warning | 20 to 80 |
| `battery_critical` | `soc_pct` < 25.0 | > 30.0 | 60 | Critical | 10 to 50 |
| `low_voltage` | `battery_v` < 12.000 | > 12.800 | 60 | Critical | 11.0 to 12.8 |
| `runtime_short` (event mode) | `runtime_15_min` < 120 | > 180 | 600 | Warning | 30 to 720 |
| `battery_cold` | `battery_temp_c` < 5 | > 7 | 60 | Warning | 0 to 15 |
| `battery_hot` | `battery_temp_c` > 45 | < 42 | 60 | Critical | 35 to 55 |
| `enclosure_hot` | `enclosure_temp_c` > 40.0 | < 37.0 | 60 | Warning | 30 to 50 |
| `shunt_lost`, `orion_lost`, `solar_lost` | No valid frame for 60 s | 60 s of valid frames | | Warning | 30 to 600 s |
| `pack_offline` | Not defined yet | | | Warning | Not settable |
| `shunt_fault`, `orion_fault`, `solar_fault` | Device reports a fault | Fault clears | 0 | Warning | Not settable |
| `no_solar` (not in storage) | `solar_today_wh` < 100 at dusk | Next day | | Information | 0 to 2,000 |
| `soc_not_synced` | `since_full_charge_min` over 14 days; 75 in storage | Full charge | | Information | 1 to 120 days |
| `shore_lost` (shore and storage modes) | `ac_on` and `inverter_cmd` both false for 60 s | `ac_on` true | | Warning | 10 to 600 s |
| `reserve_low` (storage) | `soc_pct` more than 10.0 below target | Less than 5.0 below | 300 | Warning | 5 to 30 |
| `not_charging` | Phase 3 | | | | |

- The device never sends the cloud's "trailer offline" alarm.
- Every device fault is sent as `warning` with the raw fault code (D15). A level per code can be added once the devices' fault codes are verified [V].
- An alarm whose source value is not valid keeps its current state. It is neither raised nor cleared.
- "Dusk" for `no_solar` is taken from PV voltage, so no location is stored on the device or sent [P].

## 9. Outage buffer

The buffer is inside the firmware. It is built in M4, not M1. M1 fixes only which fields survive an outage (the Backfill column in section 8), so that the simulator and the cloud see what the firmware will send.

### Why not store JSON

A backfill minute record is 861 bytes as JSON. Two weeks is 17.4 MB. The 8 MB flash has about 1.9 MB free after two 3 MB application slots [A].

### Record size (decided: 96 bytes)

| Record | Contents | Spare bytes | 14 days | Days in 1.5 MiB |
|---|---|---|---|---|
| 64 bytes | No uptime; avg/min/max for `battery_v` and `battery_a`; avg and max for `orion_out_a`, `pv_w`, `load_a`; one coverage figure for all devices | 0 | 1.31 MB | 16.8 |
| 80 bytes | Adds uptime, coverage per device, and min for `orion_out_a`, `pv_w`, `load_a` | 2 | 1.62 MB | 13.6 |
| **96 bytes (decided)** | The Backfill column in section 8: adds avg/min/max for `orion_in_v` and `plc_v` | 10 | 1.97 MB | 11.2 |

Answer to the original question: 64 bytes is realistic only as a reduced set with nothing spare.

Figures assume 4,096-byte flash sectors with a 16-byte sector header and one-minute records. In storage mode, records are 5 minutes apart, so the same space lasts five times longer. The last hour in RAM is 60 records, or 5.8 KB. No PSRAM is needed.

**Consequence of 96 bytes:** two weeks needs 1.97 MB. With two 3 MB application slots, about 1.9 MB is free [A]. The owner accepted about 11 days in a 1.5 MiB buffer (16,128 records). A 2 MB buffer remains possible later if the measured application size allows smaller slots [V in M3].

### Proposed 96-byte record for M4 [P]

Little-endian. Voltages in mV, currents in 10 mA, power in W, SOC in 0.1%, temperatures in whole °C.

| Offset | Size | Content |
|---|---|---|
| 0 | 16 | Layout number (1), flags (bit 0 = time uncertain), `boot` (u16), `seq` (u32), time (u32, UTC seconds), `uptime_s` (u32) |
| 16 | 5 | `window_s` (u16), mode, device states (2 bits each), inputs (2 bits each) |
| 21 | 3 | Coverage per device, 0.5% steps |
| 24 | 8 | Active alarm bits (u32); value states (u32, 2 bits each) |
| 32 | 16 | `battery_v` avg, min, max (u16); `battery_a` avg, min, max (i16); `soc_pct` (u16); `battery_temp_c`, `enclosure_temp_c` (i8) |
| 48 | 16 | `orion_in_v` avg, min, max (u16); `orion_in_a` max (i16); `orion_out_a` avg, min, max (i16); `orion_state`, `solar_state` (u8) |
| 64 | 20 | `pv_w` avg, min, max (u16); `solar_a` avg (i16); `plc_v` avg, min, max (u16); `load_a` avg, min, max (i16) |
| 84 | 12 | Reserved (10 bytes), CRC-16 (2 bytes) |

A value with no valid sample holds an "all ones" no-data pattern, never 0. An event uses the same 96-byte record with a different layout number. A later firmware can change this layout without touching the cloud, because only JSON is sent. The 10 reserved bytes leave room for the phase 2 charger relay state and the phase 3 arm and heater states.

## 10. Versioning rules

1. `v` is in every message. It changes only for a breaking change.
2. Adding a name, a word (mode, state, alarm, event, reason, result), a group, or a topic is not a breaking change.
3. Readers ignore names, words, groups, and topics that they do not know.
4. A name is never reused with a new meaning. A unit or decimal count never changes; a new unit gets a new name.
5. Every message is a JSON object and always has `v`.
6. The cloud is updated before the firmware. The cloud reads version `v` and `v` - 1.
7. A device rejects an inbound message whose `v` it does not support, with result `unsupported_version`.

## 11. Budgets

| Message | Typical, bytes | Limit (D17) |
|---|---|---|
| `minute` | 1,004 | 6,144 |
| `status` | 1,411 | 6,144 |
| `live` | 355 | 6,144 |
| `event` | 217 | 6,144 |
| `config` | 846 | 6,144 |
| `backfill_minute` | 861 | 6,144 |
| `in_live`, `in_thresholds`, `in_mode` | 105, 182, 122 | 6,144 |

The planned firmware MQTT buffer is 8 KB (8,192 bytes). A test fails the build if any message passes 6,144 bytes, including a worst-case `status`: all three devices stale and every alarm active. With all three stale and no alarms, `status` is 2,779 bytes.

| Traffic | Estimate [A] |
|---|---|
| Not in storage | 56 MB payload + 10 MB overhead per month. Overhead is taken as 200 bytes per QoS 1 publish for TCP, TLS, MQTT, and the acknowledgement |
| Storage | 24 MB per month |
| Live view | 0.35 MB per hour |
| Backfill of 14 days | 20,160 messages, 21 MB, 5.6 h at one per second |

The server parses these messages with the standard library. Memory use is negligible against 512 MB.

## 12. Worked examples

Shown indented for reading. Byte counts are for the message as sent, without whitespace. All values are invented.

**`minute`, 1,004 bytes.** Event mode, 60 s window, solar charging, inverter load, Orion idle.

```json
{
  "v": 1, "message": "minute", "boot": 42, "seq": 18211,
  "time": "2027-01-15T17:21:00Z", "time_uncertain": false, "uptime_s": 1092660,
  "mode": "event", "window_s": 60,
  "shunt": {
    "state": "online", "age_s": 0, "coverage_pct": 100,
    "battery_v": {"avg": 13.012, "min": 12.870, "max": 13.094},
    "battery_a": {"avg": -38.90, "min": -84.10, "max": -12.20},
    "soc_pct": 87.3,
    "battery_temp_c": 18
  },
  "orion": {
    "state": "online", "age_s": 0, "coverage_pct": 100,
    "orion_in_v": {"avg": 0.02, "min": 0.00, "max": 0.04},
    "orion_in_a": {"avg": 0.0, "min": 0.0, "max": 0.0},
    "orion_out_a": {"avg": 0.00, "min": 0.00, "max": 0.00},
    "orion_state": 0,
    "orion_error": 0
  },
  "solar": {
    "state": "online", "age_s": 2, "coverage_pct": 100,
    "pv_v": {"avg": 38.1, "min": 36.2, "max": 39.8},
    "pv_w": {"avg": 412, "min": 380, "max": 436},
    "solar_a": {"avg": 31.10, "min": 28.70, "max": 32.90},
    "solar_state": 2,
    "solar_temp_c": 31
  },
  "plc": {"plc_v": {"avg": 12.99, "min": 12.85, "max": 13.07}, "enclosure_temp_c": 29.0},
  "inputs": {"ac_on": true, "inverter_cmd": true},
  "derived": {"load_a": {"avg": 70.00, "min": 42.10, "max": 115.30}},
  "alarms": {},
  "not_valid": {}
}
```

**`status`, 1,411 bytes.** Same moment. One active alarm. Two values never received. The load rose in the last minute, so the 15 and 60 min runtimes are longer than the present load alone would give.

```json
{
  "v": 1, "message": "status", "boot": 42,
  "time": "2027-01-15T17:21:00Z", "time_uncertain": false, "uptime_s": 1092660,
  "reason": "interval", "mode": "event",
  "shunt": {
    "state": "online", "age_s": 0,
    "battery_v": 13.020, "battery_a": -41.20, "battery_w": -536,
    "soc_pct": 87.3, "consumed_ah": -63.5, "time_to_go_min": 1012,
    "battery_temp_c": 18, "shunt_alarm_bits": 0, "since_full_charge_min": 4310,
    "shunt_discharged_wh": 412360, "shunt_charged_wh": 436100
  },
  "orion": {
    "state": "online", "age_s": 0,
    "orion_in_v": 0.02, "orion_in_a": 0.0, "orion_in_w": 0,
    "orion_out_v": 13.020, "orion_out_a": 0.00,
    "orion_state": 0, "orion_off_bits": 1, "orion_error": 0, "orion_temp_c": null
  },
  "solar": {
    "state": "online", "age_s": 2,
    "pv_v": 38.1, "pv_a": 11.00, "pv_w": 412, "solar_a": 31.10,
    "solar_state": 2, "solar_fault_bits": 0, "solar_temp_c": 31,
    "solar_battery_temp_c": null, "solar_today_wh": 1460
  },
  "plc": {"plc_v": 12.99, "enclosure_temp_c": 29.0, "wifi_dbm": -67, "free_kb": 142},
  "inputs": {"ac_on": true, "inverter_cmd": true},
  "derived": {
    "load_a": 72.30, "runtime_15_min": 1240, "runtime_60_min": 1410,
    "time_to_full_min": -1, "ac_source": "inverter"
  },
  "totals": {"solar_wh": 1234567, "orion_wh": 2345678, "load_wh": 3456789, "reset_count": 1},
  "alarms": {"battery_low": {"level": "warning", "active_s": 5400}},
  "not_valid": {
    "orion_temp_c": {"state": "never"},
    "solar_battery_temp_c": {"state": "never"}
  },
  "system": {
    "firmware": "0.3.0", "reset_reason": "power_on", "counter_id": 1511506898,
    "backfill_waiting": 0, "backfill_lost": 0, "live_s_left": 0
  }
}
```

With an unsynchronized shunt, the same message has `"soc_pct": null`, `"consumed_ah": null`, `"time_to_go_min": null`, and three entries in `not_valid` such as `"soc_pct": {"state": "unavailable", "age_s": 0}`.

**`live`, 355 bytes.**

```json
{
  "v": 1, "message": "live", "boot": 42,
  "time": "2027-01-15T17:21:00Z", "time_uncertain": false, "uptime_s": 1092660,
  "mode": "event",
  "battery_v": 13.020, "battery_a": -41.20, "soc_pct": 87.3, "battery_temp_c": 18,
  "orion_in_v": 0.02, "orion_out_a": 0.00, "pv_w": 412, "solar_a": 31.10,
  "ac_on": true, "inverter_cmd": true, "load_a": 72.30, "runtime_15_min": 1240,
  "alarms": {}, "not_valid": {}
}
```

**`event`, 217 bytes.**

```json
{
  "v": 1, "message": "event", "boot": 42, "seq": 18212,
  "time": "2027-01-15T17:21:00Z", "time_uncertain": false, "uptime_s": 1092660,
  "event_name": "alarm_raised", "alarm": "battery_low", "level": "warning",
  "value": 39.9, "threshold": 40.0
}
```

**`backfill_minute`, 861 bytes.** The `minute` example after a pass through the outage buffer: the same header with `"message": "backfill_minute"`, the same `mode`, `window_s`, `alarms`, and `not_valid`, and these groups.

```json
{
  "shunt": {
    "state": "online", "coverage_pct": 100,
    "battery_v": {"avg": 13.012, "min": 12.870, "max": 13.094},
    "battery_a": {"avg": -38.90, "min": -84.10, "max": -12.20},
    "soc_pct": 87.3, "battery_temp_c": 18
  },
  "orion": {
    "state": "online", "coverage_pct": 100,
    "orion_in_v": {"avg": 0.02, "min": 0.00, "max": 0.04}, "orion_in_a": {"max": 0.0},
    "orion_out_a": {"avg": 0.00, "min": 0.00, "max": 0.00}, "orion_state": 0
  },
  "solar": {
    "state": "online", "coverage_pct": 100,
    "pv_w": {"avg": 412, "min": 380, "max": 436}, "solar_a": {"avg": 31.10}, "solar_state": 2
  },
  "plc": {"plc_v": {"avg": 12.99, "min": 12.85, "max": 13.07}, "enclosure_temp_c": 29},
  "inputs": {"ac_on": true, "inverter_cmd": true},
  "derived": {"load_a": {"avg": 70.00, "min": 42.10, "max": 115.30}}
}
```

**`config`, 846 bytes.** Answer to request 7001.

```json
{
  "v": 1, "message": "config", "boot": 42,
  "time": "2027-01-15T17:21:00Z", "time_uncertain": false, "uptime_s": 1092660,
  "revision": 3, "request": 7001, "result": "applied", "rejected": {},
  "reserve_target_pct": 80.0,
  "thresholds": {
    "battery_low": {"raise": 40.0, "clear": 45.0, "delay_s": 300},
    "battery_critical": {"raise": 25.0, "clear": 30.0, "delay_s": 60},
    "low_voltage": {"raise": 12.000, "clear": 12.800, "delay_s": 60},
    "runtime_short": {"raise": 120, "clear": 180, "delay_s": 600},
    "battery_cold": {"raise": 5, "clear": 7, "delay_s": 60},
    "battery_hot": {"raise": 45, "clear": 42, "delay_s": 60},
    "enclosure_hot": {"raise": 40.0, "clear": 37.0, "delay_s": 60},
    "shunt_lost": {"raise": 60, "clear": 60},
    "orion_lost": {"raise": 60, "clear": 60},
    "solar_lost": {"raise": 60, "clear": 60},
    "no_solar": {"raise": 100},
    "soc_not_synced": {"raise": 14},
    "shore_lost": {"raise": 60},
    "reserve_low": {"raise": 10.0, "clear": 5.0, "delay_s": 300}
  }
}
```

**`in_live`, 105 bytes; `in_thresholds`, 182 bytes; `in_mode`, 122 bytes.**

```json
{"v": 1, "message": "in_live", "request": 7002,
 "time": "2027-01-15T17:21:00Z", "expires": "2027-01-15T17:22:00Z"}

{
  "v": 1, "message": "in_thresholds", "request": 7001,
  "time": "2027-01-15T17:21:00Z", "expires": "2027-01-15T17:26:00Z",
  "thresholds": {"battery_low": {"raise": 35.0, "clear": 40.0, "delay_s": 300}}
}

{"v": 1, "message": "in_mode", "request": 7003,
 "time": "2027-01-15T17:21:00Z", "expires": "2027-01-15T17:26:00Z", "mode": "storage"}
```

The answer to that mode request is an `event` of 216 bytes with `"event_name": "mode_changed", "mode": "storage", "previous": "event", "source": "remote", "request": 7003`.

## 13. Simulator and build

### Design [P]

| Layer | Does | Output |
|---|---|---|
| Plant | Bank of five packs (SOC, voltage from an SOC table and internal resistance, taper near full, cold-charge block), solar, Orion with a 32 A limit, 40 A supply behind the 15 A switch and the charger relay, inverter, AC circuit, vehicle input, loads, temperatures | State each second |
| Devices | What each reader would report each second: values at device resolution, state (never, valid, unavailable), frame timing, link loss | Sample set with state and age |
| Twin | The firmware's reporting logic: snapshot, 1 s sampling, aggregates, derived values, device states, alarms, mode, energy totals that survive a restart, boot and sequence numbers, clock | Messages as records |
| Link | LTE up or down, publish schedule, 30 s live limit, outage buffer with the reduced field set, overflow, backfill pacing, duplicate injection, inbound messages | (time, topic, JSON, QoS, retained) |
| Sinks | File (one JSON line per message), memory (tests), MQTT | |

- **Repeatable:** one seeded generator, a virtual clock, and integer arithmetic only. No wall clock, no floating point, no library math functions. The same scenario and seed give the same bytes on any machine.
- **Faster than real time:** `--speed max` runs as fast as the machine allows; `--speed N` paces at N times real time; `--speed 1 --start now` aligns with the wall clock for a live demonstration. Target: one simulated day in under 60 s [A].
- **Two outputs:** messages for the cloud (M2), and the per-second device samples for the firmware logic (M3). M3 can replay the samples and compare its messages with the simulator's.
- **Ready for the charger rules (PRD CHG-2 to CHG-6, built in M3):** the AC circuit is live from shore or from the running inverter, and the 40 A supply runs whenever that circuit is live with the 15 A switch and the charger relay both closed. The plant therefore shows the fault that the inverter rule prevents: a running inverter feeding the supply. The runner takes an optional controller, a function that reads the snapshot each second and sets the charger relay, so the rules can be tested closed-loop. M1 ships no rules; its scenarios script the relay.
- **Language:** Python 3.9+. Third-party packages are allowed when pinned in `requirements.txt` (decided). The only one used so far is `paho-mqtt`, for the MQTT sink. Tests keep using `unittest`, because CLAUDE.md and the full-suite hook are built on it.
- **Accelerated runs and the cloud:** message times are simulated times. M2 tests should replay files or inject a clock, not depend on arrival time.
- **No real data:** scenarios use invented values. Solar is a generic daylight curve with no location. Broker address and credentials come from environment variables or a git-ignored file.

Plant parameters come from HARDWARE.md section 2: 500 Ah, 32 A shore charge, 600 W solar, 88% inverter efficiency, 12 W inverter idle, 5 to 10 W modem. All are [A].

### File layout

```
telemetry/
  schema/registry.json     names, units, decimals, ranges, words, alarms, backfill set
  registry.py              load and check the registry
  messages.py              build, parse, and range-check each message; topics
  vectors/*.json           golden examples: record and exact message text
  __main__.py              check, sizes, doc
sim/
  fixedpoint.py, model.py  plant
  devices.py               device fronts and fault injection
  twin.py, alarms.py       firmware reporting logic
  link.py                  link, outage buffer, backfill, inbound
  scenario.py, runner.py   scenario format, run loop
  sinks.py, mqtt_sink.py
  scenarios/*.json         the scenarios
  __main__.py              list, run
tests/
  test_telemetry_*.py, test_sim_*.py
docs/TELEMETRY.md          reference, generated from the registry
```

Commands: `python3 -m sim list`, `python3 -m sim run <scenario> [--seed N] [--speed max|N] [--start ISO|now] [--sink file:PATH|mqtt|stdout] [--emit messages|samples|both]`, `python3 -m telemetry check <kind> <file>`, `python3 -m telemetry sizes`.

### Scenarios

A scenario is a JSON timeline of actions: set mode locally, request a mode remotely, shore, supply switch, charger relay, inverter, load, vehicle, ambient temperature, link up or down, restart, clock, device lost or not installed, shunt synchronized, pack offline, live request, thresholds, duplicate injection. Each scenario also lists the results its test checks.

| Scenario | Length | Exercises | Main checks |
|---|---|---|---|
| `normal_day` | 24 h | 60 s records, solar curve, light inverter load | 1,440 `minute`, 288 interval `status`, no alarms, sizes within the limit |
| `event_load` | 8 h | 400 to 900 W load with peaks | `battery_low` raised once; `battery_a` minimum shows each peak; `runtime_short` raises and clears |
| `storage_topup` | 4 days | Storage entered by a remote mode request; 300 s records; drift to 75%; 32 A charge to 80% by a scripted charger relay | `mode_changed` with source `remote`; `window_s` = 300; `orion_out_a` near 32 A during the charge and 0 outside it; totals never decrease |
| `shore_loss` | 2 h | AC lost in storage, then in event mode | `shore_lost` after 60 s in storage; none in event mode; clear on return |
| `lte_outage_backfill` | 6 h, 3 h down; 16-day variant | Buffering, reconnect order, pacing, duplicates, overflow | Old records only on the backfill topics; no live event for the alarm that came and went; still-active alarm in the connect `status`; sequence complete; `buffer_overflow` in the variant |
| `restart` | 2 h | Watchdog restart mid-run | `boot` + 1, `seq` from 1, totals continue, `boot` event, no device-lost alarm |
| `clock_not_set` | 2 h | Start with no clock and no link, then both | `time` null and `time_uncertain` true first; `clock_set` event; earlier records can be placed from `uptime_s` |
| `lost_device` | 1 h | Orion silent for 10 min; SRNE not installed in a variant | Values go `stale`; `orion_lost` at 60 s; `load_a` null; clear after 60 s of data; nothing sent for a device that is not installed |
| `shunt_unsynced` | 6 h | SOC, consumed Ah, and time-to-go unavailable until a full charge | `soc_pct` is `null` in every message until synchronized; SOC alarms never raised; `low_voltage` still works |
| `pack_offline` | 8 h | One pack disconnects under load | Larger voltage drop for the same current; shunt SOC stays optimistic. Data for designing `pack_offline`; no alarm asserted |
| `cold_battery` | 24 h | Bank cools to -5 °C with shore present | `battery_cold` raise and clear; charge current zero below 0 °C and back above 5 °C |

`storage_topup` shows the storage band that the charger rules will hold from phase 2 (finding C7). In M1 the relay is scripted; M3 replaces the script with the rules through the runner's controller. M1 has no relay event, so nothing marks the start and stop of the charge except the Orion values; the relay state and event come with the rules in M3 (section 7).

### Build slices

Full definitions, interfaces, and acceptance commands are in [plans/telemetry-m1/PLAN.md](plans/telemetry-m1/PLAN.md). Tests run with `python3 -m unittest tests.<name>`.

| ID | Slice | Wave | Acceptance test (`tests.`) | Passes when |
|---|---|---|---|---|
| S1 | Registry and checker | 1 | `test_telemetry_registry` | Names unique; every table in sections 6 to 8 present; defaults inside accepted ranges |
| S2 | Project layout | 1 | None (docs) | README links the plan; `out/` is ignored; `requirements.txt` exists |
| S3 | Plant model | 1 | `test_sim_model` | Charge is conserved; SOC stays in range; same seed gives the same states; the charger relay and the inverter-fed supply behave as in the wiring |
| S4 | Message builder and golden examples | 2 | `test_telemetry_messages` | The section 12 examples give the stated text and byte counts; unknown names ignored; a value that is not valid is `null` |
| S5 | Device fronts | 2 | `test_sim_devices` | States and ages follow the library's rules; faults inject and clear |
| S6 | Alarm engine | 2 | `test_sim_alarms` | Each alarm raises and clears at the table's levels and delays; a value that is not valid freezes it |
| S7 | Telemetry tools and reference doc | 3 | `test_telemetry_cli` | `sizes` prints section 11; `docs/TELEMETRY.md` matches the registry |
| S8 | Twin: sampling, aggregates, totals, clock | 3 | `test_sim_twin` | Avg, min, max, and coverage correct on a known input; totals survive a restart |
| S9 | Link, outage buffer, backfill | 3 | `test_sim_link` | Reconnect order; reduced field set; overflow drops the oldest; duplicates share (`boot`, `seq`) |
| S10 | Scenario runner and file sink | 4 | `test_sim_runner` | Two runs with one seed give identical files; a day runs in under 60 s; a controller can switch the charger relay |
| S11 | MQTT sink | 4 | `test_sim_mqtt_sink` | Topics, QoS, and retained flag correct against a fake client; no credentials in the repository |
| S12 | Scenarios: day, event, storage, shore | 5 | `test_sim_scn_power` | Checks in the scenario table |
| S13 | Scenarios: outage, restart, clock | 5 | `test_sim_scn_link` | Checks in the scenario table |
| S14 | Scenarios: lost device, unsynced, pack, cold | 5 | `test_sim_scn_fault` | Checks in the scenario table |

Not in M1: firmware code, the binary outage record (M4), the cloud service, the broker, VE.Direct byte-stream output for bench use, and any change to the VE.Direct library.

## 14. Decisions (all answered by the owner: D1 to D13 on 2026-12-25, D14 to D17 on 2026-12-26)

| # | Decision | Answer |
|---|---|---|
| D1 | Encoding | Readable JSON. Data use is not a concern; the plan is multi-GB |
| D2 | Outage record size in flash (M4) | 96 bytes in a 1.5 MiB buffer. About 11 days is accepted |
| D3 | Backfill format | The firmware converts each buffered record to JSON and sends one per message on the backfill topics |
| D4 | Record length in storage (C4) | One 300 s record |
| D5 | Status interval | Every 5 min and on every change |
| D6 | Mode in phase 2 (C2, C3) | Set at the StamPLC or from the dashboard with `in_mode`. No "Normal" mode |
| D7 | Events in the outage buffer (C6) | Yes |
| D8 | `stale` as a state besides `never` and `unavailable` | Yes. `uptime_s` stays in every message |
| D9 | Live samples at QoS 0 | Yes |
| D10 | `counter_id` for a restarted boot counter | Yes |
| D11 | Dependencies | Third-party packages allowed. Pinned in `requirements.txt`; only `paho-mqtt` used so far |
| D12 | Alarm delays and clear levels (C8); edits to CLAUDE.md and MONITORING sections 1, 5, 6, 8, and 9 | Accepted as starting values. All edits made |
| D13 | Format rules 7 to 10 for a later Blues Notecard (section 16) | Yes. No Notecard is in use; the rules keep the option open |
| D14 | `battery_cold` and `battery_hot` thresholds in messages | Whole degrees (5 and 45), as the field, the sensor, and the registry. `enclosure_hot` keeps one decimal |
| D15 | Level of `shunt_fault`, `orion_fault`, and `solar_fault` | All warning, with the raw fault code. A level per code can follow once the real codes are verified |
| D16 | Cold bank with shore present | No bank charge; the Orion may still power DC loads. Matches protection by the battery BMS |
| D17 | Message limit; a valid `status` with two or more devices lost or not yet seen passes 2,048 bytes | 6,144 bytes, with an 8 KB firmware MQTT buffer and a test on a worst-case `status`. No change to message content. Still under the 8 KB or so that Blues advises |

D6 widens the phase 2 inbound list from two messages to three. The original task and MONITORING section 8 named two.

No slice requests a Fable review.

## 15. Assumptions

| # | Assumption |
|---|---|
| A1 | The cloud service will be written in Python. The registry and golden examples do not depend on this |
| A2 | Bank current stays within +/-327 A, the range of the outage record's 16-bit field. Live messages have no such limit |
| A3 | Application slots of 3 MB each, leaving about 1.9 MB for data [V in M3] |
| A4 | Protocol overhead of about 200 bytes per QoS 1 publish |
| A5 | SRNE units and registers follow the Modbus document in SOURCES.md, which is not confirmed for the installed model |
| A6 | The Orion XS keeps sending Text frames from the battery side when it has no input [V] |
| A7 | VE.Direct fast values go unavailable as a group, not one at a time, so one coverage figure per device is enough |
| A8 | The MQTT client drops unsent messages after a set time, so the 30 s live limit can be enforced [V] |
| A9 | A Notefile without a template passes `null`, 0, and `false` through to Notehub unchanged [V] |
| A10 | Blues prices and limits are as published on 2026-12-25. They have changed before |

## 16. Blues Notecard compatibility

Checked against Blues documentation retrieved 2026-12-25 ([SOURCES.md](SOURCES.md)). No Notecard is planned. This section shows that adding one later needs no change to the format. Nothing here was tested on hardware.

### How the format maps

| Item | Notecard and Notehub | This format |
|---|---|---|
| Message | A Note: one JSON object in `body`. Blues advises keeping a `note.add` request under about 8 KB | Every message is one JSON object of at most 6,144 bytes |
| Channel | A Notefile: `.qo` outbound queue, `.qi` inbound queue. At most 25 per Notecard, not counting system files | 7 outbound and 3 inbound. The Notefile is the message name: `minute.qo`, `status.qo`, `event.qo`, `live.qo`, `config.qo`, `backfill_minute.qo`, `backfill_event.qo`, `in_live.qi`, `in_thresholds.qi`, `in_mode.qi` |
| Envelope | Notehub wraps the body in an event with its own fields, such as `event`, `device`, `sn`, `when`, `received`, `file`, and location and signal fields | No top-level name collides (rule 10). `message` names the kind, so a route can forward the body alone (rule 7) |
| Time | `when` is set by the Notecard, which gets time from Notehub after a sync | The body carries its own `time`, `time_uncertain`, and `uptime_s`. `clock_set` accepts `notecard` as a source |
| Duplicates and order | Notes are queued and sent later | (`boot`, `seq`) in the body, as on MQTT |
| Offline | Notes wait on the Notecard until the next sync. A Notefile without a template holds at most 100 unsynced Notes | The firmware's outage buffer stays, and feeds the Notecard while it is connected |
| Inbound | `.qi` Notes read with `note.get`. In periodic mode they arrive at the next inbound sync. `live` mode delivers promptly and keeps the modem on | All three inbound messages work as Notes. `expires` drops a request that arrives late |
| To the cloud | Routes: HTTPS, MQTT, and others. An MQTT route has a broker, topic, client certificate and private key, retain flag, and a Notefile filter. It publishes at QoS 0, or QoS 1 with automatic reroute on failure | One MQTT route per Notefile to the topics in section 5, or one HTTPS route that forwards the body |

### Why rules 7 to 10 exist

| Rule | Reason |
|---|---|
| 7. `message` in every body | A "body only" route drops the Notefile name. Without `message` the cloud could not tell a minute record from a status |
| 8. No arrays; one type per name | Note templates need fixed names and fixed types. Their variable-length arrays hold numbers only |
| 9. Zeros always written; missing is never 0; `not_valid` is the authority | A Notefile with a template drops `null`, `false`, 0, and `""` unless `note.add` uses `"full": true`. A reader that filled gaps with 0 would turn an unavailable SOC into 0% |
| 10. No Notehub field names | "Flattened" transforms merge the body with the envelope. `event` and `device` would have collided |

### Limits the format does not remove

| Limit | Detail | What to do then |
|---|---|---|
| Event charges | Notehub bills $0.00075 per event received after 5,000 free per month. 60 s records and 5 min status are 51,840 events, about $35 per month. Storage mode is 17,280, about $9. Live view adds $0.54 per hour. A 14-day backfill is about $15 | Use 300 s records and 15 min status in every mode: 11,520 events, about $5 per month. Both are settings; `window_s` is already in each record |
| Cellular data | A Notecard Cell+WiFi includes 500 MB of cellular data over 10 years. At 66 MB per month that lasts about 8 months | Use the trailer's WiFi, or the coarser schedule and templates. Whether WiFi use counts against the 500 MB is not stated [V] |
| Alarm delay | A Note waits for the next sync unless `note.add` has `"sync": true` | Send `event` and the status that follows with `"sync": true`. Make the cloud's 300 s "late" limit a setting per link |
| Live view | Needs prompt inbound delivery, so `live` mode with the modem on | Acceptable on shore power. Not offered in periodic mode |
| Templates | Optional. They lift the 100-Note limit. Not stated in the documentation: whether `null` is accepted in a numeric field, what happens to a name that is not in the template, and what a reader gets for an unsupplied name with `"full": true` | Start without templates. Bench-test these three points before using one [V] |
| Private data | A Notehub event carries the device ID, serial number, and cell-tower or GPS location | Forward the body only. Never commit a routed event, a device ID, or a product ID |
| Serial ports | All three StamPLC UARTs are assigned (HARDWARE section 5) | A Notecard would have to use I2C [V]; the interface page was not read |

Not designed here: Notecard wiring, the firmware driver, the Notehub project, routes, and templates.
