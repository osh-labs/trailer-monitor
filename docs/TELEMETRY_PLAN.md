# Telemetry Format and Simulator Plan (step M1)

Status: draft for owner review. Nothing here is built. No code is written until the owner approves the decisions in section 15.

Labels: [A] assumption, [P] proposal not yet confirmed, [V] needs verification on the hardware or in the vendor manual. Everything in sections 4 to 13 is [P] unless it restates a decided item.

## 1. Summary

- **Encoding [P]:** CBOR (RFC 8949) with integer keys and integer values for live messages, plus one fixed binary slot for the outage buffer. A typical one-minute message is 233 bytes, against 503 to 1,197 bytes for JSON.
- **Outage record [P]:** 64 bytes holds average, minimum, and maximum for bank voltage and current only, with no spare bytes. 80 bytes is recommended. It adds uptime, three more min/max sets, and 2 reserved bytes. All ten fast values would need about 100 bytes.
- **Messages:** seven outbound types and two inbound types. Typical payloads are 233 bytes (minute record) and 348 bytes (status); a backfill batch is 572 bytes.
- **Simulator [P]:** Python 3.9+, standard library only, integer arithmetic, seeded. It models the plant, the device links, and the firmware's reporting logic, and writes the same bytes the firmware will publish.
- **Build:** 17 slices in 6 waves. Slice detail is in [plans/telemetry-m1/PLAN.md](plans/telemetry-m1/PLAN.md).
- **Owner input:** 14 decisions (section 15) and 10 conflicts or gaps in the existing docs (section 3).

## 2. Inputs

Read on `main`: CLAUDE.md, VISION.md, DECISIONS.md, MONITORING.md, CONTROL.md, HARDWARE.md, SOURCES.md.

VE.Direct library `osh-labs/VE.Direct_mppt_arduino`, read only, retrieved 2026-12-25:

| Item | Finding |
|---|---|
| Where the SmartShunt and Orion XS work is | Branch `claude/hopeful-cannon-7uvmg8`, not merged to `main`. Its PROGRESS.md shows all nine slices verified and no pull request. Tags `v0.1.0` and `v0.1.1` predate it |
| Validation | Synthetic frames only. Not validated on hardware |
| Field state | `VeDirectFieldState`: `VE_STATE_NEVER` = 0, `VE_STATE_VALID` = 1, `VE_STATE_UNAVAILABLE` = 2 |
| Field reading | `VeReading { int32_t value; state; uint32_t ageMs; }`. `value` is 0 unless valid. `ageMs` counts from the last receipt, valid or not; `kAgeNever` when never received. `fresh(maxAgeMs)` tests validity and age |
| Stale data | Not a library state. The application derives it from the age |
| SmartShunt accessors | `voltage_mV`, `current_mA`, `power_W`, `consumed_mAh`, `soc_permille`, `timeToGo_min` (-1 = infinite), `temperature_C` (whole degrees), `alarmReason`, `secondsSinceFullCharge`, `dischargedEnergy_Wh`, `chargedEnergy_Wh`, others |
| Orion XS accessors | `inputVoltage_mV` (10 mV steps), `inputCurrent_mA` (0.1 A steps), `inputPower_W`, `outputVoltage_mV`, `outputCurrent_mA`, `chargeState`, `offReason`, `errorCode`. Charger temperature needs optional HEX polling |
| Link health | `msSinceLastBlock()`, `validBlockCount()`, `invalidBlockCount()` per device |

These names can still change before a release. The telemetry format therefore defines its own state codes and units, and the firmware maps to them in one place (M3).

## 3. Conflicts and gaps found in the docs

None of these is resolved here. Each has a proposal that the rest of this plan uses, so the plan can be read end to end.

| # | Finding | Proposal used in this plan |
|---|---|---|
| C1 | The task asks for `docs/TELEMETRY_PLAN.md`. CLAUDE.md requires plans at `docs/plans/<plan-name>/PLAN.md` with a PROGRESS.md | Both. This file holds the design; `plans/telemetry-m1/PLAN.md` holds the slices and is the authority for them |
| C2 | MONITORING section 5 uses a "Normal" reporting condition. VISION section 5 has no such mode | Every mode except Storage reports at 60 s. No new mode |
| C3 | Reporting interval and several alarms depend on the mode. Phase 2 allows two inbound messages, the buttons "change pages and silence the buzzer", and the local page is read-only. No doc says how the mode is set in phase 2 | Mode is set at the StamPLC and reported. No inbound mode message |
| C4 | MONITORING section 5 calls for one-minute records and a 5-minute storage interval. The record length in storage is not stated | In storage, one record covers 300 s. Each record carries its window length |
| C5 | MONITORING section 1 gives the StamPLC "about 2 weeks" of history. Section 6 keeps one hour in RAM and writes flash "only during outages" | Flash is written only during outages. "2 weeks" is the buffer capacity |
| C6 | MONITORING section 6 buffers one-minute records. It does not say what happens to alarm and state-change events raised during an outage | Events use the same buffer |
| C7 | The storage top-up cycle needs the charger relay, which is phase 3. In phase 2 the supply stays on whenever shore is connected, so the 80% or 90% hold cannot happen. The phase 2 "Reserve low" alarm still needs the season target | The simulator scripts the supply switch. The season target is a local setting, reported in the thresholds message |
| C8 | MONITORING section 7 says every alarm needs a delay and a clear level. Battery cold, battery hot, and enclosure hot have no delay; several have no clear level | 60 s delay [A]. Clear levels as listed in section 8 |
| C9 | HARDWARE section 6 says to pin a tagged library release. MONITORING section 2 describes the three field states as existing. They exist only on the unmerged branch in section 2 | No action in M1. M5 depends on a release |
| C10 | The total-load formula in MONITORING section 4 needs three devices. Its result when one is lost or not installed is not defined | Not installed counts as 0 A. Lost makes the load unavailable |

Observation, not a conflict: MONITORING section 5 estimates 26 MB per month at 600 bytes per message and excludes protocol overhead. With the sizes in section 11, payload is about 13 MB and overhead about 10 MB [A].

## 4. Encoding

### Comparison

Sizes are for the same one-minute record (section 12, example M), measured with a throwaway script and the `cbor2` and `msgpack` libraries. The script is not committed. The Protocol Buffers figure is calculated, not built.

| Encoding | Typical, bytes | Worst case, bytes | Complexity |
|---|---|---|---|
| JSON, descriptive names | 1,197 | 1,350 | Lowest. Exceeds the 600-byte budget |
| JSON, numeric names and arrays | 503 | 656 | Low. No margin; no byte-string type for backfill |
| **CBOR, integer keys** | **233** | **306** | Low. Encoder for the needed subset is about 150 lines of C. Self-describing, so any CBOR tool can dump a message |
| MessagePack, integer keys | 214 | 292 | Same as CBOR. Not an IETF standard; no standard schema or diagnostic notation |
| Protocol Buffers (nanopb) | about 240 to 320 | about 400 | Medium. Code generation in the firmware and cloud builds; not readable without the schema; presence of each value must be declared to keep "absent" apart from 0 |
| Fixed binary struct | 80 to 110 | Same | Lowest on the device. Every change needs a new layout; no tooling |

### Recommendation [P]

1. **Live messages: CBOR.** Maps with integer keys, integers only, definite lengths, shortest integer form, keys in ascending order. No floats, tags, or indefinite lengths. A reader skips keys it does not know, which is what lets later pack, heater, and control data be added.
2. **Outage buffer and backfill: one fixed 80-byte slot** (section 9). It is small, has a constant size for ring indexing, and is sent unchanged in backfill batches. The cloud decodes it with the same registry.
3. **One registry file** (`telemetry/schema/registry.json`) defines every key, field, unit, range, enumeration, alarm, and slot layout. Python code, generated C constants, and the reference document all come from it.

MessagePack is 8% smaller and would also work. CBOR is preferred for the standard, the diagnostic notation used in section 12, and the distinct byte-string type.

## 5. Transport and topics

Decided or proposed elsewhere: MQTT over TLS, started by the trailer, client certificates, QoS 1.

`<id>` is a neutral device label such as `demo1`. It is set in git-ignored configuration and is never a serial number.

| Topic | Type | Direction | QoS | Retained | Content |
|---|---|---|---|---|---|
| `tm/<id>/m` | Minute record | Out | 1 | No | Aggregates for one window |
| `tm/<id>/s` | Status | Out | 1 | Yes | Snapshot of every value with state and age, energy totals, active alarms |
| `tm/<id>/e` | Event | Out | 1 | No | Alarm raise or clear, state change |
| `tm/<id>/l` | Live sample | Out | 0 [P] | No | Short snapshot every 5 s while requested |
| `tm/<id>/b` | Backfill batch | Out | 1 | No | Up to 7 buffered slots |
| `tm/<id>/c` | Thresholds report | Out | 1 | Yes | Thresholds in effect; result of the last request |
| `tm/<id>/n` | Connection | Out | 1 | Yes | Birth message on connect; broker-sent last will on loss |
| `tm/<id>/in/live` | Live-view request | In | 1 | No | Starts or extends 5 s reporting |
| `tm/<id>/in/thr` | Alarm thresholds | In | 1 | No | Partial or full threshold set |

The device may publish under `tm/<id>/` except `in/`, and subscribe to `tm/<id>/in/#` only. `tm/<id>/in/cmd` and `tm/<id>/a` (command result) are reserved for phase 3 and unused in phase 2. The firmware ignores any other inbound topic.

### When each message is sent [P]

| Condition | `m` | `s` | `e` | `l` |
|---|---|---|---|---|
| Any mode except Storage | Every 60 s | Every 5 min | On occurrence | No |
| Storage | Every 300 s | Every 5 min | On occurrence | No |
| Live view requested | Unchanged | Unchanged | Unchanged | Every 5 s until 600 s after the last request |
| Alarm raise or clear, mode, device, or input change | Unchanged | At once, at most one per 5 s | At once | Unchanged |
| Connect or reconnect | Resumes | At once, after `n` | Resumes | No |
| SOC reaches 10% | Unchanged | At once, reason "final" | At once | No |

After a reconnect the order is `n`, `s`, `c`, then live traffic, with `b` batches at no more than one per 2 s, oldest first.

## 6. Common rules

### Header

| Key | Name | Type | Meaning |
|---|---|---|---|
| 0 | `v` | uint | Schema version (major). 1 |
| 1 | `boot` | uint | Boot number. Stored on the device; plus 1 at each start |
| 2 | `seq` | uint | Record number within the boot, from 1. Present in `m` and `e` only |
| 3 | `t` | uint | UTC seconds. For `m`, the end of the window. 0 when `tq` = 2 |
| 4 | `tq` | uint | Time quality: 0 set from network time in this boot; 1 from the clock chip, not confirmed in this boot; 2 never set. 1 and 2 are "time-uncertain" |
| 5 | `up` | uint | Seconds since boot |
| 6 | `id` | uint | Request number. Inbound messages only |
| 7 | `exp` | uint | Expiry, UTC seconds. Inbound messages only |

- `m` and `e` are records. (`boot`, `seq`) is unique, in order of creation, and the same in the live message and in the buffered slot.
- `s`, `l`, `c`, and `n` are snapshots. The newest by (`boot`, `up`) wins.
- A record with `tq` of 1 or 2 can be placed in time from any record of the same boot with `tq` = 0: `t = t_ref - (up_ref - up)`.
- `n` carries a counter ID (`cid`), a random number chosen when the boot counter is created. A new `cid` tells the cloud that boot numbers restarted, for example after the flash was erased. The outage buffer is erased at the same time.

### Value state and age

Every measured or derived value is a reading: an array that starts with its state and age.

| State | Meaning | Snapshot form (`s`, `l`) | Aggregate form (`m`) |
|---|---|---|---|
| 0 never | Not received since boot | `[0]` | `[0]` |
| 1 valid | Last value was well formed and is fresh | `[1, age, value]` | `[1, age, avg, min, max]` or `[1, age, last]` |
| 2 unavailable | The device sent `---` or an unreadable value | `[2, age]` | `[2, age]`, plus values if any sample in the window was valid |
| 3 stale | Was valid; not refreshed within the stale limit | `[3, age]` | `[3, age]`, plus values if any sample in the window was valid |

- States 0 to 2 equal the library's values. State 3 is added by the firmware.
- Stale limits [P]: VE.Direct 5 s, SRNE 15 s, StamPLC 30 s. A derived value takes the worst state and the largest age of its inputs.
- Age is in seconds since the value was last received, capped at 65,535. In `m`, state and age are those at the end of the window.
- **A snapshot has no value element unless the state is 1.** An unavailable SOC is `[2, age]`. There is no number to misread as 0.
- A value of a device that is not installed is omitted.
- Whether a field uses avg/min/max or last is fixed in the registry and never changes for that field.
- Readers accept longer arrays and ignore the extra elements.

### Device state

`dev` maps a device number to `[state, age]`, or `[state, age, coverage]` in `m`.

| State | Meaning |
|---|---|
| 0 | Not installed. Sent as `[0]`. No values, no alarms |
| 1 | Online. A valid frame arrived within the last 60 s |
| 2 | Lost. No valid frame for 60 s, or none yet since boot |

Age is seconds since the last valid frame. Coverage is the percentage of seconds in the window that had a fresh sample. The "device lost" alarm keeps its own 60 s raise and clear delays, so a device that has not yet spoken after a restart is reported lost without an alarm.

Devices: 1 SmartShunt, 2 Orion XS, 3 SRNE. Reserved: 4 to 8 packs, 9 heater, 10 relay board.

### Duplicates, backfill, and notifications

| Rule | Detail |
|---|---|
| Duplicates | The cloud keeps one row per (`cid`, `boot`, `seq`). A live `m` replaces a backfilled copy; a backfilled copy never replaces a live one |
| What is backfill | Everything on topic `b`. The device sends a record live only within 30 s of creating it [P]; after that it goes to the buffer |
| Late live records | A live `e` with `tq` = 0 that arrives more than 300 s after its `t` is treated as backfill [P] |
| Notifications | Sent only for a live alarm raise in `e`, or for an alarm that the connect-time `s` lists as active and the cloud did not know. Never from `b` |
| Alarms that came and went during an outage | History only |
| Restart during an alarm | The cloud keeps the alarm for 15 min after a boot event unless a clear event arrives, so the firmware's raise delay does not cause a second notification [P] |

The last three rows are requirements on the cloud (M2). They are listed here because the format has to support them.

## 7. Message types

Keys 0 to 5 are the header. `val` holds readings keyed by field number (section 8).

| Type | Keys |
|---|---|
| `m` | header with `seq`; 10 `mode`; 11 `dev`; 12 `val` (aggregates); 13 `al` (bit n set = alarm n active); 14 `win` (seconds) |
| `s` | header; 10 `mode`; 11 `dev`; 12 `val` (all fields); 13 `al` as a list of `[alarm, level, seconds active]`; 15 `why`; 16 `tot` (energy totals, Wh, by field number); 17 `egen`; 18 `sys` |
| `l` | header; 10 `mode`; 12 `val` (12 fields); 13 `al` (bits) |
| `e` | header with `seq`; 20 `ev`; 21 `al`; 22 `lvl`; 23 `a`; 24 `b`; 25 `c` |
| `b` | 0 `v`; 30 `slot` (slot size in bytes); 31 `recs` (byte string of whole slots) |
| `c` | header; 40 `thr` (alarm number to `[raise, clear, delay s]`); 41 `rid` (request answered); 42 `res`; 43 `bad` (alarm numbers rejected); 44 `crev` (revision); 45 `rsv` (storage reserve target, 0.1%) |
| `n` | header; 50 `on` (1 birth, 0 last will); 51 `fw`; 52 `rev` (registry revision); 53 `rst` (reset reason); 54 `cid`; 55 `devs` (device to `[product ID, firmware]`); 56 `lay` (slot layouts in use); 57 `slot` |
| `in/live` | 0 `v`; 3 `t`; 6 `id`; 7 `exp` |
| `in/thr` | 0 `v`; 3 `t`; 6 `id`; 7 `exp`; 40 `thr` |

- `tot` holds lifetime counters. They are stored on the device and never decrease. `egen` rises by 1 if they are ever reset, so the cloud can tell a reset from a step. Energy per day and per event is computed in the cloud from differences.
- `sys`: 1 WiFi signal (dBm), 2 free memory (KB), 3 slots waiting for backfill, 4 slots overwritten since boot, 5 live-view seconds left.
- `why`: 1 interval, 2 state change, 3 alarm, 4 connect, 5 final before low-SOC shutdown.
- `res`: 0 applied, 1 out of range, 2 clear level on the wrong side of the raise level, 3 unknown alarm, 4 expired, 5 unsupported version, 6 malformed. A request is applied whole or not at all.
- The last will is the fixed payload `{0: 1, 1: <boot>, 50: 0}`.
- Serial numbers are never sent. The VE.Direct `SER#` field is not read.

### Modes

0 not set, 1 storage, 2 shore, 3 event, 4 vehicle charge, 5 emergency, 6 bypass (VISION section 5).

### Events (`ev`)

| `ev` | Event | `al`, `lvl` | `a` | `b` | `c` |
|---|---|---|---|---|---|
| 1 | Alarm raised | Alarm, level | Value | Threshold | Fault code |
| 2 | Alarm cleared | Alarm, level | Value | Clear level | Seconds active |
| 3 | Mode changed | | New | Old | |
| 4 | Device state changed | | Device | New | Old |
| 5 | Input changed | | Field | New value | |
| 6 | Boot | | Reset reason | | |
| 7 | Clock set | | Source: 1 network, 2 clock chip | Step in seconds; 0 if it was unset | |
| 8 | Link restored | | Outage seconds | Slots waiting | |
| 9 | Buffer overflow | | Slots overwritten | | |
| 10 | Thresholds changed | | Request | Revision | |
| 11 | Final status sent | | SOC | | |

12 to 31 are reserved. 32 and above are reserved for phase 3 control events. Levels: 1 information, 2 warning, 3 critical.

## 8. Fields and alarms

### Field table

All values are integers. "m" shows the aggregate carried in the minute record: A = average, minimum, and maximum; L = last value. "Slot" shows what the 80-byte slot keeps.

| No. | Name | Source | Unit | Range | m | l | Slot |
|---|---|---|---|---|---|---|---|
| 10 | `batt_v` | Shunt `V` | mV | 0 to 20,000 | A | Yes | avg, min, max |
| 11 | `batt_i` | Shunt `I`, + charge | 10 mA | -50,000 to 50,000 | A | Yes | avg, min, max; limited to +/-327.67 A |
| 12 | `batt_p` | Shunt `P` | W | -7,000 to 7,000 | | | |
| 13 | `soc` | Shunt `SOC` | 0.1% | 0 to 1,000 | L | Yes | last |
| 14 | `ce` | Shunt `CE` | 0.1 Ah | -6,000 to 0 | | | |
| 15 | `ttg` | Shunt `TTG` | min | -1 = not discharging; 0 to 65,535 | | | |
| 16 | `batt_t` | Shunt `T` | 0.1 °C (source gives whole degrees) | -400 to 850 | L | Yes | last, whole °C |
| 17 | `sh_ar` | Shunt `AR` | Bit mask | 0 to 65,535 | | | |
| 18 | `sync_age` | Shunt `H9` | min | 0 to 1,000,000 | | | |
| 19 | `sh_e_dis` | Shunt `H17` | Wh | 0 to 4.2e9 | | | |
| 20 | `sh_e_chg` | Shunt `H18` | Wh | 0 to 4.2e9 | | | |
| 30 | `or_vin` | Orion `DC_IN_V` | mV | 0 to 20,000 | A | Yes | avg |
| 31 | `or_iin` | Orion `DC_IN_I` | 10 mA | 0 to 6,000 | A | | max |
| 32 | `or_pin` | Orion `DC_IN_P` | W | 0 to 1,000 | | | |
| 33 | `or_vout` | Orion `V` | mV | 0 to 20,000 | | | |
| 34 | `or_iout` | Orion `I` | 10 mA | 0 to 6,000 | A | Yes | avg, min, max |
| 36 | `or_cs` | Orion `CS` | Victron state code | 0 to 255 | L | | last |
| 37 | `or_off` | Orion `OR` | Bit mask | 0 to 4.2e9 | | | |
| 38 | `or_err` | Orion `ERR` | Victron error code | 0 to 255 | L | | |
| 39 | `or_t` | Orion HEX poll [P] | 0.1 °C | -400 to 1,000 | | | |
| 50 | `pv_v` | SRNE [V] | 10 mV | 0 to 15,000 | A | | |
| 51 | `pv_i` | SRNE [V] | 10 mA | 0 to 5,000 | | | |
| 52 | `pv_p` | SRNE [V] | W | 0 to 800 | A | Yes | avg, min, max |
| 53 | `sol_i` | SRNE charge current [V] | 10 mA | 0 to 6,000 | A | Yes | avg |
| 54 | `sol_cs` | SRNE charge state [V] | Code | 0 to 15 | L | | last |
| 55 | `sol_fault` | SRNE fault bits [V] | Bit mask | 0 to 4.2e9 | | | |
| 56 | `sol_t` | SRNE controller temperature [V] | 0.1 °C | -400 to 1,000 | L | | |
| 57 | `sol_tb` | SRNE battery probe, if fitted [V] | 0.1 °C | -400 to 850 | | | |
| 58 | `sol_day` | SRNE daily yield [V] | Wh | 0 to 10,000 | | | |
| 70 | `plc_v` | StamPLC supply voltage | mV | 0 to 36,000 | A | | min |
| 71 | `plc_t` | StamPLC enclosure temperature | 0.1 °C | -400 to 1,000 | L | | last, whole °C |
| 90 | `ac_on` | Input: AC circuit energized | 0 or 1 | | L | Yes | 2 bits |
| 91 | `inv_cmd` | Input: inverter commanded | 0 or 1 | | L | Yes | 2 bits |
| 100 | `load_i` | Solar + Orion output - shunt | 10 mA | -1,000 to 40,000 | A | Yes | avg, min, max |
| 102 | `rt_15` | Runtime, 15 min load | min | -1 = not discharging; 0 to 65,535 | | Yes | |
| 103 | `rt_60` | Runtime, 60 min load | min | Same | | | |
| 104 | `ttf` | Time to full | min | -1 = not charging; 0 to 65,535 | | | |
| 105 | `ac_src` | AC source: 0 unknown, 1 shore, 2 inverter, 3 none | Code | 0 to 3 | | | |
| 110 | `e_sol` | Solar energy to the bank, lifetime | Wh | 0 to 4.2e9 | | | |
| 111 | `e_or` | Orion output energy, lifetime | Wh | 0 to 4.2e9 | | | |
| 112 | `e_load` | Load energy, lifetime | Wh | 0 to 4.2e9 | | | |

- Every field from 10 to 105 is in `s`. Fields 110 to 112 are in `tot`.
- The SRNE's own SOC is not a field. The SmartShunt is the only SOC source.
- Power for the Orion output, solar charge, and load is voltage times current, computed by the reader.
- Reserved: 120 to 169 pack data (ten numbers per pack), 200 to 219 control states, 220 to 229 heater, 230 to 255 spare.

### Alarms

Defaults are from MONITORING section 7. "Accepted range" is what the device allows for the raise level in an `in/thr` message [P]. Thresholds use the unit of the source field.

| No. | Alarm | Raise | Clear | Delay, s | Level | Accepted range |
|---|---|---|---|---|---|---|
| 1 | Battery low | `soc` < 400 | > 450 | 300 | Warning | 200 to 800 |
| 2 | Battery critical | `soc` < 250 | > 300 | 60 | Critical | 100 to 500 |
| 3 | Low voltage | `batt_v` < 12,000 | > 12,800 | 60 | Critical | 11,000 to 12,800 |
| 4 | Runtime short (event mode) | `rt_15` < 120 | > 180 | 600 | Warning | 30 to 720 |
| 5 | Battery cold | `batt_t` < 50 | > 70 | 60 [A] | Warning | 0 to 150 |
| 6 | Battery hot | `batt_t` > 450 | < 420 | 60 [A] | Critical | 350 to 550 |
| 7 | Enclosure hot | `plc_t` > 400 | < 370 | 60 [A] | Warning | 300 to 500 |
| 8, 9, 10 | Shunt, Orion, SRNE lost | No valid frame for 60 s | 60 s of valid frames | | Warning | 30 to 600 |
| 11 | Possible pack offline | Not defined yet | | | Warning | Not settable |
| 12, 13, 14 | Shunt, Orion, SRNE fault | Device reports a fault | Fault clears | 0 | By fault | Not settable |
| 15 | No solar (not in storage) | `sol_day` < 100 at dusk | Next day | | Information | 0 to 2,000 |
| 16 | SOC not synchronized | `sync_age` > 14 days; 75 in storage | Full charge | | Information | 1 to 120 days |
| 17 | Shore lost (shore and storage modes) | `ac_on` = 0 and `inv_cmd` = 0 for 60 s | `ac_on` = 1 | | Warning | 10 to 600 s |
| 18 | Reserve low (storage) | `soc` more than 100 below target | Less than 50 below [A] | 300 [A] | Warning | 50 to 300 |
| 19 | Not charging | Phase 3 | | | | |

- For alarms 8, 9, 10, and 17 the threshold is a time in seconds. Where the table has no clear level or delay, the message carries `null` or 0.
- 20 to 31 are reserved. The device never sends the cloud's "trailer offline" alarm.
- An alarm whose source value is not valid keeps its current state. It is neither raised nor cleared.
- "Dusk" for alarm 15 is taken from PV voltage, so no location is stored on the device or sent [P].

## 9. Outage slot

### Is 64 bytes realistic?

| Slot | Contents | Spare bytes | 14 days | Days in 1.5 MiB |
|---|---|---|---|---|
| 64 bytes | Header without `up`; avg/min/max for `batt_v` and `batt_i`; avg and max for `or_iout`, `pv_p`, `load_i`; one coverage byte for all devices | 0 | 1.31 MB | 16.8 |
| **80 bytes** [P] | As below | 2 | 1.62 MB | 13.6 |
| 96 bytes | 80-byte set plus avg/min/max for `or_vin` and `plc_v`, with 8 spare | 8 | 1.97 MB | 11.2 |
| 100 bytes | avg/min/max for all ten fast values | 0 | 2.06 MB | 10.6 |

64 bytes works only as a reduced set with nothing spare, and it needs `t` to carry uptime when the clock is unset. 80 bytes is recommended. Figures assume 4,096-byte flash sectors with a 16-byte sector header, one-minute records, and no event slots. In storage mode, records are 5 minutes apart, so the same space lasts five times longer.

Flash space [A]: 8 MB less two 3 MB application slots for over-the-air update and about 0.1 MB of system partitions leaves about 1.9 MB. A 1.5 MiB buffer fits; a 2 MB buffer does not unless the application slots are smaller. Measure the application size in M3 [V].

The last hour in RAM is 60 slots, or 4.8 KB. No PSRAM is needed.

### Layout 1: minute record, 80 bytes, little-endian [P]

| Offset | Size | Type | Content |
|---|---|---|---|
| 0 | 1 | u8 | Layout number: 1 |
| 1 | 1 | u8 | Bits 0 and 1: `tq`. Others 0 |
| 2 | 2 | u16 | `boot` |
| 4 | 4 | u32 | `seq` |
| 8 | 4 | u32 | `t` |
| 12 | 4 | u32 | `up` |
| 16 | 2 | u16 | `win` |
| 18 | 1 | u8 | `mode` in the low 4 bits |
| 19 | 1 | u8 | Device states, 2 bits each: shunt, Orion, SRNE, spare |
| 20 | 1 | u8 | Inputs, 2 bits each (0 not installed, 1 off, 2 on): `ac_on`, `inv_cmd`, 2 spare |
| 21 | 3 | u8 x 3 | Coverage per device, 0 to 200 in 0.5% steps; 255 not installed |
| 24 | 4 | u32 | Alarm bits 1 to 31 |
| 28 | 4 | u32 | Value states, 2 bits each, in the order of the value fields below; 2 spare |
| 32 | 6 | u16 x 3 | `batt_v` avg, min, max |
| 38 | 6 | i16 x 3 | `batt_i` avg, min, max |
| 44 | 2 | u16 | `soc` |
| 46 | 1 | i8 | `batt_t`, °C |
| 47 | 1 | i8 | `plc_t`, °C |
| 48 | 2 | u16 | `or_vin` avg |
| 50 | 2 | i16 | `or_iin` max |
| 52 | 6 | i16 x 3 | `or_iout` avg, min, max |
| 58 | 1 | u8 | `or_cs` |
| 59 | 1 | u8 | `sol_cs` |
| 60 | 6 | u16 x 3 | `pv_p` avg, min, max |
| 66 | 2 | i16 | `sol_i` avg |
| 68 | 2 | u16 | `plc_v` min |
| 70 | 6 | i16 x 3 | `load_i` avg, min, max |
| 76 | 2 | | Reserved, 0 |
| 78 | 2 | u16 | CRC-16/CCITT-FALSE of bytes 0 to 77 |

- A value with no valid sample in the window holds the "no data" pattern, never 0: `0xFFFF` for u16, `0x8000` for i16, `0x80` for i8, `0xFF` for u8.
- Values outside the type's range are limited to the nearest end of the range.
- The slot is a projection of `m`. Decoding a slot gives the same record as the live message, with fewer fields and temperatures rounded to 1 °C.
- Layout 2 is the event record: the same 16-byte header, then `ev`, `al`, `lvl` (one byte each), one pad byte, `a`, `b`, `c` (i32 each), zeros, and the CRC.
- A flash byte of `0xFF` at offset 0 marks an empty slot.
- Room for phase 3: 2 reserved bytes, 6 flag bits, 4 mode bits, and spare 2-bit positions for one device, two inputs, and two values. Pack data needs a new layout number.

## 10. Versioning rules

1. `v` is the major version and is in every message. It changes only for a breaking change.
2. Adding a key, field, enumeration value, alarm, event, message type, or slot layout is not a breaking change. It raises the registry revision, which `n` reports as `rev`.
3. Readers ignore keys, field numbers, enumeration values, topics, and trailing array elements that they do not know.
4. A reader that meets an unknown slot layout number stores the raw slot and carries on. It can decode the slot after an update.
5. A key number, field number, alarm number, or enumeration value is never reused or given a new meaning. A unit or aggregate type never changes; a new unit gets a new field number.
6. Key 0 is always `v`, and every message is always a CBOR map.
7. The cloud is updated before the firmware. The cloud reads major version `v` and `v` - 1.
8. A device rejects an inbound message whose `v` it does not support, with `res` = 5.

## 11. Budgets

| Message | Typical, bytes | Worst case, bytes | Notes |
|---|---|---|---|
| `m` | 233 | 306 | Worst case: every value at its limit, every age at the cap |
| `s` | 348 | 611 | Worst case also has 8 alarms active for 58 days. Not reachable in practice |
| `l` | 109 | 147 | |
| `e` | 31 to 39 | 54 | |
| `b` | 572 | 572 | 7 slots of 80 bytes |
| `c` | 153 | 219 | |
| `n` | 78; last will 9 | 168 | Worst case: ten devices listed |
| `in/live`, `in/thr` | 19, 33 | 19, 178 | Worst case: all 14 settable alarms in one request |

The 600-byte figure is treated as a budget for typical traffic. The firmware MQTT buffer is set to 1,024 bytes [P]. A test fails the build if a typical message passes 600 bytes or any message passes 1,024.

| Traffic | Estimate [A] |
|---|---|
| Not in storage | 13 MB payload + 10 MB overhead per month. Overhead is taken as 200 bytes per QoS 1 publish for TCP, TLS, MQTT, and the acknowledgement |
| Storage | 8.5 MB per month |
| Live view | 0.17 MB per hour |
| Backfill of 14 days | 2,880 messages, 2.2 MB, 96 minutes at one per 2 s |

The server needs nothing from M1 at run time except the registry and the codec, which use the standard library only.

## 12. Worked examples

CBOR diagnostic notation, with byte counts for the payload only. Time 1800033660 is 2027-01-15 17:21:00 UTC. All values are invented.

**M. Minute record, 233 bytes.** Event mode, 60 s window, solar charging, inverter load, Orion idle.

```
{0: 1, 1: 42, 2: 18211, 3: 1800033660, 4: 0, 5: 1092660, 10: 3,
 11: {1: [1, 0, 100], 2: [1, 0, 100], 3: [1, 2, 100]},
 12: {10: [1, 0, 13012, 12870, 13094], 11: [1, 0, -3890, -8410, -1220], 13: [1, 0, 873],
  16: [1, 0, 180], 30: [1, 0, 20, 0, 40], 31: [1, 0, 0, 0, 0], 34: [1, 0, 0, 0, 0],
  36: [1, 0, 0], 38: [1, 0, 0], 50: [1, 2, 3810, 3620, 3980], 52: [1, 2, 412, 380, 436],
  53: [1, 2, 3110, 2870, 3290], 54: [1, 2, 2], 56: [1, 2, 310],
  70: [1, 4, 12990, 12850, 13070], 71: [1, 4, 290], 90: [1, 0, 1], 91: [1, 0, 1],
  100: [1, 0, 7000, 4210, 11530]},
 13: 0, 14: 60}
```

Reading field 11: valid, age 0 s, average -38.90 A, minimum -84.10 A, maximum -12.20 A.

**S. Status, 348 bytes.** Same moment. One active alarm (battery low, warning, for 5,400 s). Orion temperature and SRNE battery probe never received.

```
{0: 1, 1: 42, 3: 1800033660, 4: 0, 5: 1092660, 10: 3,
 11: {1: [1, 0], 2: [1, 0], 3: [1, 2]},
 12: {10: [1, 0, 13020], 11: [1, 0, -4120], 12: [1, 0, -536], 13: [1, 0, 873],
  14: [1, 0, -635], 15: [1, 0, 1012], 16: [1, 0, 180], 17: [1, 0, 0], 18: [1, 1, 4310],
  19: [1, 1, 412360], 20: [1, 1, 436100], 30: [1, 0, 20], 31: [1, 0, 0], 32: [1, 0, 0],
  33: [1, 0, 13020], 34: [1, 0, 0], 36: [1, 0, 0], 37: [1, 0, 1], 38: [1, 0, 0], 39: [0],
  50: [1, 2, 3810], 51: [1, 2, 1100], 52: [1, 2, 412], 53: [1, 2, 3110], 54: [1, 2, 2],
  55: [1, 2, 0], 56: [1, 2, 310], 57: [0], 58: [1, 2, 1460], 70: [1, 4, 12990],
  71: [1, 4, 290], 90: [1, 0, 1], 91: [1, 0, 1], 100: [1, 0, 7230], 102: [1, 0, 1240],
  103: [1, 0, 1410], 104: [1, 0, -1], 105: [1, 0, 2]},
 13: [[1, 2, 5400]], 15: 1, 16: {110: 1234567, 111: 2345678, 112: 3456789}, 17: 1,
 18: {1: -67, 2: 142, 3: 0, 4: 0, 5: 0}}
```

With an unsynchronized shunt, fields 13, 14, and 15 become `[2, 0]`: 3 bytes each, and no number.

**L. Live sample, 109 bytes.**

```
{0: 1, 1: 42, 3: 1800033660, 4: 0, 5: 1092660, 10: 3,
 12: {10: [1, 0, 13020], 11: [1, 0, -4120], 13: [1, 0, 873], 16: [1, 0, 180], 30: [1, 0, 20],
  34: [1, 0, 0], 52: [1, 2, 412], 53: [1, 2, 3110], 90: [1, 0, 1], 91: [1, 0, 1],
  100: [1, 0, 7230], 102: [1, 0, 1240]},
 13: 0}
```

**E. Event, 39 bytes.** Battery low raised, warning, at 39.9% against a 40.0% threshold.

```
{0: 1, 1: 42, 2: 18212, 3: 1800033660, 4: 0, 5: 1092660, 20: 1, 21: 1, 22: 2, 23: 399, 24: 400}
ab000101182a02194724031a6b4a557c0400051a0010ac341401150116021719018f1818190190
```

A mode change from shore to event is 31 bytes: `{..., 2: 18213, ..., 20: 3, 23: 3, 24: 1}`.

**B. Backfill batch, 572 bytes.** Seven 80-byte slots.

```
{0: 1, 30: 80, 31: h'<560 bytes>'}
```

One slot (layout 1) for the record in example M, 80 bytes:

```
01002a00234700007c554a6b34ac10003c0003150ac8c8c80000000055555505d43246322633cef026df3cfb
6903121d1400000000000000000000029c017c01b401260c3232581b72100a2d00001f9b
```

**C. Thresholds report, 153 bytes.** Answer to request 7001, applied, revision 3, summer reserve target 80.0%.

```
{0: 1, 1: 42, 3: 1800033660, 4: 0, 5: 1092660,
 40: {1: [400, 450, 300], 2: [250, 300, 60], 3: [12000, 12800, 60], 4: [120, 180, 600],
  5: [50, 70, 60], 6: [450, 420, 60], 7: [400, 370, 60], 8: [60, 60, 0], 9: [60, 60, 0],
  10: [60, 60, 0], 15: [100, null, 0], 16: [14, null, 0], 17: [60, null, 0],
  18: [100, 50, 300]},
 41: 7001, 42: 0, 44: 3, 45: 800}
```

**N. Connection: birth 78 bytes, last will 9 bytes.**

```
{0: 1, 1: 42, 3: 1800033660, 4: 0, 5: 1092660, 50: 1, 51: "0.3.0", 52: 1, 53: 1,
 54: 1511506898, 55: {1: [41865, 1043], 2: [41968, 66051], 3: [0, 0]}, 56: [1, 2], 57: 80}
{0: 1, 1: 42, 50: 0}        a3000101182a183200
```

**Inbound: live-view request 19 bytes; thresholds 33 bytes.**

```
{0: 1, 3: 1800033660, 6: 7002, 7: 1800033720}
a40001031a6b4a557c06191b5a071a6b4a55b8
{0: 1, 3: 1800033660, 6: 7001, 7: 1800033960, 40: {1: [350, 400, 300]}}
a50001031a6b4a557c06191b59071a6b4a56a81828a1018319015e19019019012c
```

## 13. Simulator

### Design [P]

| Layer | Does | Output |
|---|---|---|
| Plant | Bank of five packs (SOC, voltage from an SOC table and internal resistance, taper near full, cold-charge block), solar, Orion with a 32 A limit, 40 A supply, inverter, AC circuit, loads, temperatures | State each second |
| Devices | What each reader would report each second: values at device resolution, state (never, valid, unavailable), frame timing, link loss | Sample set with state and age |
| Twin | The firmware's reporting logic: snapshot, 1 s sampling, aggregates, derived values, device states, alarms, mode, energy totals that survive a restart, boot and sequence numbers, clock quality | Messages as named records |
| Link | LTE up or down, publish schedule, 30 s live limit, outage ring of slots, overflow, backfill pacing, duplicate injection, inbound messages | (time, topic, payload, QoS, retained) |
| Sinks | File (JSON lines with hex payloads), memory (tests), MQTT | |

- **Repeatable:** one seeded generator, a virtual clock, and integer arithmetic only (mV, 10 mA, mA-seconds, 0.001 °C). No wall clock, no floating point, no library math functions. The same scenario and seed give the same bytes on any machine.
- **Faster than real time:** the loop is not tied to the wall clock. `--speed max` runs as fast as the machine allows; `--speed N` paces at N times real time; `--speed 1 --start now` aligns with the wall clock for a live demonstration. Target: one simulated day in under 60 s [A].
- **Two outputs:** messages for the cloud (M2), and the per-second device samples for the firmware logic (M3). M3 can replay the samples and compare its messages with the simulator's.
- **Language:** Python 3.9+, standard library only. `paho-mqtt` is needed only for the MQTT sink and is imported only there.
- **Accelerated runs and the cloud:** message times are simulated times. M2 tests should replay files or inject a clock, not depend on arrival time.
- **No real data:** scenarios use invented values. Solar is a generic daylight curve with no location. Broker address and credentials come from environment variables or a git-ignored file.

Plant parameters come from HARDWARE.md section 2: 500 Ah, 32 A shore charge, 600 W solar, 88% inverter efficiency, 12 W inverter idle, 5 to 10 W modem. All are [A].

### File layout

```
telemetry/
  schema/registry.json     fields, units, ranges, enumerations, alarms, slot layouts
  registry.py              load and check the registry
  cbor.py                  CBOR subset: encode, decode
  messages.py              message types: encode, decode, range check, topics
  compact.py               slot layouts 1 and 2: pack, unpack, CRC, projection
  gen_header.py            writes generated/telemetry_ids.h
  generated/telemetry_ids.h
  vectors/*.json           golden vectors: named record and hex
  __main__.py              decode, sizes, doc
sim/
  fixedpoint.py, model.py  plant
  devices.py               device fronts and fault injection
  twin.py, alarms.py       firmware reporting logic
  link.py                  link, outage ring, backfill, inbound
  scenario.py, runner.py   scenario format, run loop
  sinks.py, mqtt_sink.py
  scenarios/*.json         the eleven scenarios
  __main__.py              list, run
tests/
  test_telemetry_*.py, test_sim_*.py
docs/TELEMETRY.md          reference, generated from the registry
```

Commands: `python3 -m sim list`, `python3 -m sim run <scenario> [--seed N] [--speed max|N] [--start ISO|now] [--sink file:PATH|mqtt|stdout] [--emit messages|samples|both]`, `python3 -m telemetry decode <hex>`, `python3 -m telemetry sizes`.

### Scenarios

A scenario is a JSON timeline of actions: set mode, shore, supply switch, inverter, load, vehicle, ambient temperature, link up or down, restart, clock, device lost or not installed, shunt synchronized, pack offline, live request, thresholds, duplicate injection. Each scenario also lists the results its test checks.

| Scenario | Length | Exercises | Main checks |
|---|---|---|---|
| `normal_day` | 24 h | 60 s records, solar curve, light inverter load | 1,440 `m`, 288 `s`, no alarms, sizes within budget |
| `event_load` | 8 h | 400 to 900 W load with peaks | Alarm 1 raised once; `batt_i` minimum shows each peak; runtime alarm raises and clears |
| `storage_topup` | 4 days | 300 s records; drift to 75%; scripted 32 A charge to 80% | `win` = 300; `s` at charge start and stop; totals never decrease |
| `shore_loss` | 2 h | AC lost in storage, then in event mode | Alarm 17 after 60 s in storage; none in event mode; clear on return |
| `lte_outage_backfill` | 6 h, 3 h down; 16-day variant | Buffering, reconnect order, pacing, duplicates, overflow | Old records only on `b`; no live `e` for the alarm that came and went; still-active alarm in the connect `s`; sequence complete; overflow event in the variant |
| `restart` | 2 h | Watchdog restart mid-run | `boot` + 1, `seq` from 1, totals continue, boot event, no device-lost alarm |
| `clock_not_set` | 2 h | Start with no clock and no link, then both | `tq` = 2 and `t` = 0 first; clock event; earlier records can be placed from `up` |
| `lost_device` | 1 h | Orion silent for 10 min; SRNE not installed in a variant | Values go stale; alarm 9 at 60 s; `load_i` unavailable; clear after 60 s of data; no values or alarms for a device that is not installed |
| `shunt_unsynced` | 6 h | SOC, CE, and TTG unavailable until a full charge | No SOC number in any message until synchronized; alarms 1, 2 never raised; alarm 3 still works |
| `pack_offline` | 8 h | One pack disconnects under load | Larger voltage drop for the same current; shunt SOC stays optimistic. Data for designing alarm 11; no alarm asserted |
| `cold_battery` | 24 h | Bank cools to -5 °C with shore present | Alarm 5 raise and clear; charge current zero below 0 °C and back above 5 °C |

`storage_topup` shows phase 3 behavior (finding C7). It is useful now for the cloud and for checking that the format fits phase 3.

## 14. Build slices

Full definitions, interfaces, and acceptance commands are in [plans/telemetry-m1/PLAN.md](plans/telemetry-m1/PLAN.md). Tests run with `python3 -m unittest tests.<name>`.

| ID | Slice | Wave | Acceptance test (`tests.`) | Passes when |
|---|---|---|---|---|
| S1 | Registry and checker | 1 | `test_telemetry_registry` | Numbers unique; every table in sections 6 to 9 present; slot layout fills exactly 80 bytes |
| S2 | CBOR subset codec | 1 | `test_telemetry_cbor` | RFC 8949 Appendix A integer, string, array, and map vectors pass; floats and tags are refused |
| S3 | Project commands and layout | 1 | None (docs) | CLAUDE.md test mapping covers `telemetry/` and `sim/` |
| S4 | Message codec and golden vectors | 2 | `test_telemetry_messages` | The section 12 examples give the stated byte counts; unknown keys ignored; no value when state is not 1 |
| S5 | Slot codec | 2 | `test_telemetry_compact` | Example slot matches byte for byte; no-data patterns; slot equals the projection of `m` |
| S6 | Plant model | 2 | `test_sim_model` | Charge is conserved; SOC stays in range; same seed gives the same states |
| S7 | Telemetry tools and reference doc | 3 | `test_telemetry_cli` | `sizes` prints section 11; `docs/TELEMETRY.md` matches the registry |
| S8 | Generated C header | 3 | `test_telemetry_gen_header` | Header matches the registry; rebuilding changes nothing |
| S9 | Device fronts | 3 | `test_sim_devices` | States and ages follow the library's rules; faults inject and clear |
| S10 | Twin: sampling, aggregates, totals, clock | 4 | `test_sim_twin` | Avg, min, max, and coverage correct on a known input; totals survive a restart |
| S11 | Alarm engine | 4 | `test_sim_alarms` | Each alarm raises and clears at the table's levels and delays; invalid input freezes it |
| S12 | Link, outage ring, backfill | 4 | `test_sim_link` | Reconnect order; batches of 7 at most; overflow drops the oldest; duplicates share (`boot`, `seq`) |
| S13 | Scenario runner and file sink | 5 | `test_sim_runner` | Two runs with one seed give identical files; a day runs in under 60 s |
| S14 | MQTT sink | 5 | `test_sim_mqtt_sink` | Topics, QoS, retained flag, and last will correct against a fake client; no credentials in the repository |
| S15 | Scenarios: day, event, storage, shore | 6 | `test_sim_scn_power` | Checks in section 13 |
| S16 | Scenarios: outage, restart, clock | 6 | `test_sim_scn_link` | Checks in section 13 |
| S17 | Scenarios: lost device, unsynced, pack, cold | 6 | `test_sim_scn_fault` | Checks in section 13 |

Not in M1: firmware code, the cloud service, the broker, VE.Direct byte-stream output for bench use, and any change to the VE.Direct library.

## 15. Decisions needed from the owner

| # | Decision | Recommendation |
|---|---|---|
| D1 | Encoding | CBOR with integer keys for live messages; fixed binary slot for the buffer and backfill |
| D2 | Outage slot size | 80 bytes. 64 is possible only as the reduced set in section 9 |
| D3 | Backfill content | Send buffered slots unchanged in batches of 7. Least firmware code and data |
| D4 | Record length in storage (C4) | One 300 s record |
| D5 | Status interval | Every 5 min and on every change. Every 60 s would add about 12 MB per month |
| D6 | Mode in phase 2 (C2, C3) | Set at the StamPLC only. No "Normal" mode and no inbound mode message |
| D7 | Events in the outage buffer (C6) | Yes, in the same ring |
| D8 | Fourth value state "stale", and three-level time quality with uptime in every message | Yes to both |
| D9 | Live samples at QoS 0 | Yes. A late live sample has no value, and unsent ones must not queue |
| D10 | Retained status, birth message, and last will | Yes. Offline alarms still come from the cloud's silence timer |
| D11 | Counter ID for a restarted boot counter | Yes. Without it, records after a flash erase are dropped as duplicates |
| D12 | Simulator and codec dependencies | Python standard library only; own CBOR subset; `paho-mqtt` only for the MQTT sink |
| D13 | Generated C header in M1 (S8) | Yes, constants only. Otherwise defer to M3 |
| D14 | Alarm delays, clear levels, and accepted ranges in section 8 (C8); CLAUDE.md test mapping change (S3) | Accept as starting values; approve the mapping |

No slice requests a Fable review.

## 16. Assumptions

| # | Assumption |
|---|---|
| A1 | The cloud service will be written in Python. The registry and golden vectors do not depend on this |
| A2 | Bank current stays within +/-327 A, the range of the slot's 16-bit field. The live message has no such limit |
| A3 | Application slots of 3 MB each, leaving about 1.9 MB for data |
| A4 | Protocol overhead of about 200 bytes per QoS 1 publish |
| A5 | SRNE units and registers follow the Modbus document in SOURCES.md, which is not confirmed for the installed model |
| A6 | The Orion XS keeps sending Text frames from the battery side when it has no input [V] |
| A7 | VE.Direct fast values go unavailable as a group, not one at a time, so one coverage figure per device is enough |
| A8 | The MQTT client drops unsent messages after a set time, so the 30 s live limit can be enforced [V] |
| A9 | Reset reasons use the ESP-IDF codes [V] |
