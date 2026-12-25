# PLAN: telemetry format and trailer simulator (M1)

Status: draft. Not approved. Do not dispatch any slice until the owner has answered decisions D1 to D14 in the design.

- Design: [docs/TELEMETRY_PLAN.md](../../TELEMETRY_PLAN.md), called DESIGN below. Section numbers refer to it.
- Integration branch: `claude/beautiful-clarke-owyzve`. Base: `main`.
- Progress: [PROGRESS.md](PROGRESS.md).
- If a decision changes a value (for example the slot size), the planner updates DESIGN and this file before the run starts.

## Rules for every slice

1. Read CLAUDE.md, your slice, and the DESIGN sections your slice names. Nothing else.
2. Python 3.9+, standard library only. No floating point in `telemetry/` or `sim/`. No wall-clock calls except in `sim/runner.py` pacing and `sim/mqtt_sink.py`.
3. This repository is public. Use invented values only. No hostnames, addresses, serial numbers, locations, or credentials. Broker settings come from environment variables.
4. The secret guard flags lines that pair a name containing `key`, `token`, `secret`, `pass`, `pwd`, or `credential` with a quoted value. In JSON and Python, name such things `num`, `name`, or `label`. If the guard blocks a commit, stop and report. Never mark a line as allowed.
5. Tests: `python3 -m unittest tests.<name> 2>&1 | tail -n 40`, once, after the final change.
6. Every acceptance line is a command. "OK" means the unittest summary line ends in `OK`.

## Waves

| Wave | Slices |
|---|---|
| 1 | S1, S2, S3 |
| 2 | S4, S5, S6 |
| 3 | S7, S8, S9 |
| 4 | S10, S11, S12 |
| 5 | S13, S14 |
| 6 | S15, S16, S17 |

## S1. Registry and checker

- Goal: Put every number, unit, range, enumeration, alarm, and slot layout from DESIGN sections 6 to 9 into one JSON file, with a loader that checks it.
- Files: `telemetry/__init__.py` (empty), `telemetry/schema/registry.json`, `telemetry/registry.py`, `tests/test_telemetry_registry.py`
- Interfaces (exposes):
  - `registry.load(path=None) -> Registry`. Attributes: `version` (1), `rev` (1), `header`, `body` (name to key number), `fields` (number to `Field(num, name, dev, unit, lo, hi, agg, in_live)`; `agg` is `"amm"`, `"last"`, or `None`), `devices`, `modes`, `events`, `alarms` (number to `Alarm(num, name, level, raise_, clear, delay, lo, hi, settable)`), `sys`, `why`, `res`, `layouts` (number to `Layout(num, size, parts)`; each part has `name`, `offset`, `fmt` (a `struct` code), `src`, `nodata`).
  - `registry.check(reg) -> list[str]`: empty when valid.
- Depends on: none
- Wave: 1
- Model: opus
- Review tier: R2 (shared contract for every later slice)
- Test targets: `tests/test_telemetry_registry.py`
- Contract tests: `tests/test_telemetry_registry.py`
- Acceptance:
  - `python3 -m unittest tests.test_telemetry_registry` -> OK
  - `python3 -c "from telemetry import registry as r; g=r.load(); print(r.check(g), g.layouts[1].size, len(g.fields))"` -> `[] 80 41`
  - Tests prove: no number is used twice in any table; layout 1 parts are contiguous, do not overlap, and end at byte 80; every layout part's `src` is a registry field or header name; every alarm default lies inside its accepted range; field 13 has no path that yields 0 for "no data".
- Out of scope: encoding, any file outside the list, the SRNE's own SOC (must not appear).

## S2. CBOR subset codec

- Goal: Encode and decode the CBOR subset in DESIGN section 4: unsigned and negative integers, byte strings, text strings, arrays, maps, `null`, `true`, `false`.
- Files: `telemetry/cbor.py`, `tests/test_telemetry_cbor.py`
- Interfaces (exposes):
  - `cbor.dumps(obj) -> bytes`. Shortest integer form. Map keys in ascending order, integers before strings.
  - `cbor.loads(data: bytes) -> object`. Maps become `dict`, arrays `list`.
  - `cbor.CborError` for: float, tag, indefinite length, integer outside 64 bits, duplicate map key, trailing bytes, truncated input, unsupported Python type.
- Depends on: none
- Wave: 1
- Model: sonnet (fixed external specification)
- Review tier: R1
- Test targets: `tests/test_telemetry_cbor.py`
- Contract tests: `tests/test_telemetry_cbor.py`
- Acceptance:
  - `python3 -m unittest tests.test_telemetry_cbor` -> OK
  - Tests include the RFC 8949 Appendix A examples for the supported types, both directions, and one refusal test for each `CborError` cause.
  - `python3 -c "from telemetry import cbor; print(cbor.dumps({0:1,1:42,50:0}).hex())"` -> `a3000101182a183200`
- Out of scope: floats, tags, streaming, any dependency.

## S3. Project commands and layout

- Goal: Record the toolchain choice so every agent uses the same commands.
- Files: `CLAUDE.md` (section "Project commands" only), `README.md` (document table), `.gitignore`
- Interfaces: none
- Depends on: none
- Wave: 1
- Model: sonnet
- Review tier: R0
- Test targets: none
- Contract tests: none
- Acceptance:
  - `grep -c "tests/test_telemetry_<name>.py" CLAUDE.md` -> 1, and `grep -c "tests/test_sim_<name>.py" CLAUDE.md` -> 1
  - `grep -c "TELEMETRY_PLAN.md" README.md` -> 1
  - `grep -cx "out/" .gitignore` -> 1
  - `python3 scripts/secret_guard.py all` -> exit 0
- Content: add the mappings `telemetry/<name>.py -> tests/test_telemetry_<name>.py`, `sim/<name>.py -> tests/test_sim_<name>.py`, `sim/scenarios/*.json -> tests/test_sim_scn_*.py`. State that the toolchain is Python 3.9+, standard library only. Keep every other line of CLAUDE.md unchanged.
- Out of scope: any other CLAUDE.md section, hooks, code.

## S4. Message codec and golden vectors

- Goal: Encode, decode, and range-check the nine message types in DESIGN sections 5 to 8, and store the section 12 examples as golden vectors.
- Files: `telemetry/messages.py`, `telemetry/vectors/msg_*.json` (one per example in section 12), `tests/test_telemetry_messages.py`
- Interfaces:
  - Consumes: `registry.load()`, `cbor.dumps`, `cbor.loads`.
  - Exposes: `KINDS = ("m","s","l","e","b","c","n","in_live","in_thr")`; `encode(kind, msg: dict) -> bytes`; `decode(kind, payload: bytes) -> dict`; `check(kind, msg) -> list[str]`; `topic(dev_label, kind) -> str`; `BUDGET = 600`; `HARD_LIMIT = 1024`.
  - Named form: header and body use registry names (`{"v":1,"boot":42,"seq":18211,...}`). `val` maps field name to a reading: `{"st":1,"age":0,"v":873}`, `{"st":1,"age":0,"avg":..,"min":..,"max":..}`, `{"st":2,"age":0}`, `{"st":0}`. `dev` maps device name to `{"st":..,"age":..,"cov":..}`.
  - `decode` puts keys and field numbers it does not know under `"_unknown"` and does not fail. `encode` raises `ValueError` if a snapshot reading has a value while `st` is not 1.
  - Vector file: `{"kind": ..., "named": {...}, "hex": "..."}`.
- Depends on: S1, S2
- Wave: 2
- Model: opus
- Review tier: R2 (shared contract)
- Test targets: `tests/test_telemetry_messages.py`
- Contract tests: `tests/test_telemetry_messages.py`
- Acceptance:
  - `python3 -m unittest tests.test_telemetry_messages` -> OK
  - Tests prove: each vector encodes to its `hex` and decodes back to `named`; byte counts equal DESIGN section 12 (233, 348, 109, 39, 153, 78, 9, 19, 33); a message with an added unknown key and an added array element decodes to the same known content; no decoded reading has a value unless `st` is 1 or the message is `m`; the worst-case `m` is at most 600 bytes and no message exceeds 1,024; `check` rejects each field one step outside its range.
- Out of scope: slot packing (S5), topics beyond the table in section 5, MQTT.

## S5. Slot codec

- Goal: Pack and unpack the 80-byte slot layouts 1 and 2 in DESIGN section 9, and project a slot onto the named message form.
- Files: `telemetry/compact.py`, `telemetry/vectors/slot_*.json`, `tests/test_telemetry_compact.py`
- Interfaces:
  - Consumes: `registry.load()`.
  - Exposes: `pack(kind, msg: dict) -> bytes` for kind `"m"` or `"e"`, taking the named form of S4; `unpack(slot: bytes) -> (kind, dict)` returning the named form limited to what the slot holds; `split(blob: bytes, size: int) -> list[bytes]`; `crc16(data: bytes) -> int` (CCITT-FALSE: polynomial 0x1021, start 0xFFFF, no reflection); `UnknownLayout(num, raw)`; `BadCrc`.
  - Named form is the one defined in S4. This slice must not import `telemetry.messages`.
- Depends on: S1
- Wave: 2
- Model: opus
- Review tier: R2 (shared contract, data integrity)
- Test targets: `tests/test_telemetry_compact.py`
- Contract tests: `tests/test_telemetry_compact.py`
- Acceptance:
  - `python3 -m unittest tests.test_telemetry_compact` -> OK
  - Tests prove: the record of DESIGN section 12 example M packs to the 80-byte hex given there; `crc16(b"123456789") == 0x29B1`; a reading with no valid sample packs to the no-data pattern and unpacks without a value; values beyond the type's range are limited, not wrapped; `unpack(pack("m", x))` equals `x` reduced to the slot's fields with temperatures rounded to 1 °C; an unknown layout number raises `UnknownLayout` carrying the raw bytes; a changed byte raises `BadCrc`; a slot of `0xFF` bytes reads as empty.
- Out of scope: the flash ring and sector header (firmware, M4), CBOR.

## S6. Plant model

- Goal: Integer model of the trailer power system, stepped one second at a time.
- Files: `sim/__init__.py` (empty), `sim/fixedpoint.py`, `sim/model.py`, `tests/test_sim_model.py`
- Interfaces (exposes):
  - `model.Params`: dataclass with the HARDWARE.md section 2 numbers as defaults (500 Ah in five packs, 32 A Orion limit, 600 W solar, 88% inverter efficiency, 12 W idle, 7 W modem).
  - `model.Inputs`: `shore`, `supply_switch`, `inverter_cmd`, `vehicle`, `solar_connected`, `ac_load_w`, `dc_load_w`, `ambient_mc`, `cloud_pct`, `packs_online` (1 to 5).
  - `model.Plant(params, seed)`; `plant.step(inputs) -> State`; `plant.state`.
  - `model.State` (integers): `t_s`, `batt_mv`, `batt_ma`, `soc_ppm`, `true_soc_ppm`, `batt_mc`, `ac_on`, `inverter_on`, `orion_in_mv`, `orion_in_ma`, `orion_out_ma`, `orion_cs`, `pv_mv`, `pv_ma`, `pv_w`, `sol_ma`, `sol_cs`, `encl_mc`, `plc_mv`.
  - Behavior: voltage from a piecewise-linear SOC table plus current times internal resistance; charge taper above 95%; charge blocked at or below 0 °C until 5 °C; the Orion charges only when the supply (shore and switch) or a vehicle feeds it and the inverter is off; solar follows a piecewise-linear daylight curve with no location; one pack offline removes a fifth of capacity and raises resistance while the shunt-style `soc_ppm` keeps assuming 500 Ah.
- Depends on: none
- Wave: 2
- Model: opus
- Review tier: R1
- Test targets: `tests/test_sim_model.py`
- Contract tests: `tests/test_sim_model.py`
- Acceptance:
  - `python3 -m unittest tests.test_sim_model` -> OK
  - Tests prove: the sum of `batt_ma` over a run equals the change in stored charge; SOC stays in 0 to 100%; two plants with one seed give equal states for 10,000 steps and differ with another seed; charge current is 0 at -5 °C with shore on; the Orion output never exceeds 32 A; with four packs online the voltage drop at -80 A is larger than with five.
  - `grep -n "float\|import math\|import time" sim/model.py sim/fixedpoint.py` -> no output
- Out of scope: device protocol detail, telemetry, alarms.

## S7. Telemetry tools and reference document

- Goal: Command-line decode and size report, and a reference document generated from the registry.
- Files: `telemetry/__main__.py`, `docs/TELEMETRY.md` (generated), `tests/test_telemetry_cli.py`
- Interfaces:
  - Consumes: `registry`, `messages`, `compact`.
  - Exposes: `python3 -m telemetry decode <kind> <hex>` prints the named form as JSON, or one JSON line per slot for kind `b`; `python3 -m telemetry sizes` prints a table of typical and worst-case bytes per message type; `python3 -m telemetry doc` prints the reference document.
- Depends on: S4, S5
- Wave: 3
- Model: sonnet
- Review tier: R0
- Test targets: `tests/test_telemetry_cli.py`
- Contract tests: none
- Acceptance:
  - `python3 -m unittest tests.test_telemetry_cli` -> OK
  - `python3 -m telemetry doc | diff - docs/TELEMETRY.md` -> no output
  - `python3 -m telemetry decode n a3000101182a183200` -> JSON with `"on": 0` and `"boot": 42`
  - `python3 -m telemetry sizes | grep -c "^m "` -> 1
- Out of scope: changes to `registry.json`, simulator.

## S8. Generated C header

- Goal: Give the firmware (M3) the registry numbers as constants, so they are not typed twice. Skip this slice if decision D13 is "defer".
- Files: `telemetry/gen_header.py`, `telemetry/generated/telemetry_ids.h`, `tests/test_telemetry_gen_header.py`
- Interfaces:
  - Consumes: `registry.load()`.
  - Exposes: `gen_header.render(reg) -> str`; `python3 -m telemetry.gen_header` writes the header. Contents: `#define TM_SCHEMA_VERSION`, `TM_REGISTRY_REV`, `TM_KEY_*`, `TM_FIELD_*`, `TM_DEV_*`, `TM_MODE_*`, `TM_EV_*`, `TM_ALARM_*`, `TM_STATE_*`, `TM_SLOT_SIZE`, and `TM_L1_OFF_*` offsets for layout 1. Constants only: no functions, no types.
- Depends on: S1
- Wave: 3
- Model: sonnet
- Review tier: R0
- Test targets: `tests/test_telemetry_gen_header.py`
- Contract tests: none
- Acceptance:
  - `python3 -m unittest tests.test_telemetry_gen_header` -> OK (the committed header equals `render(load())`; every name is unique)
  - `python3 -m telemetry.gen_header && git diff --exit-code telemetry/generated/` -> exit 0
  - `grep -c "TM_STATE_NEVER 0" telemetry/generated/telemetry_ids.h` -> 1
- Out of scope: any encoder or struct in C, PlatformIO files.

## S9. Device fronts

- Goal: Turn plant state into what each device reader would report, with state and age per value, and inject faults.
- Files: `sim/devices.py`, `tests/test_sim_devices.py`
- Interfaces:
  - Consumes: `model.State`; `registry.load()` for field names, units, and ranges.
  - Exposes: `devices.Bank(config)` where `config` maps `"shunt"`, `"orion"`, `"solar"` to installed or not; `bank.update(state, now_ms)`; `bank.sample(now_ms) -> dict[str, Sample]` keyed by field name; `Sample(st, value, age_ms)` with `st` 0, 1, or 2 as in the VE.Direct library and `value` `None` unless `st` is 1; `bank.link_age_ms(dev, now_ms)` (`None` if never); `bank.set_fault(name, on)` for `"shunt_lost"`, `"orion_lost"`, `"solar_lost"`, `"shunt_unsynced"`.
  - Behavior: shunt and Orion refresh every 1,000 ms, SRNE every 5,000 ms; values are rounded to the device resolution in DESIGN section 8; while `shunt_unsynced` is on, `soc`, `ce`, and `ttg` are state 2; a lost device stops refreshing and its ages grow; values of a device that is not installed are absent.
- Depends on: S1, S6
- Wave: 3
- Model: opus
- Review tier: R1
- Test targets: `tests/test_sim_devices.py`
- Contract tests: `tests/test_sim_devices.py`
- Acceptance:
  - `python3 -m unittest tests.test_sim_devices` -> OK
  - Tests prove: all states are 0 before the first refresh; SRNE ages reach about 5,000 ms between polls; `soc` is state 2 with value `None` while unsynchronized and state 1 after; ages of a lost device grow by the elapsed time; every value is inside its registry range.
- Out of scope: the stale state (added in S10), alarms, VE.Direct byte streams.

## S10. Twin: sampling, aggregates, totals, clock

- Goal: The firmware's reporting logic up to the point of building messages.
- Files: `sim/twin.py`, `tests/test_sim_twin.py`
- Interfaces:
  - Consumes: `devices.Bank.sample`, `registry.load()`.
  - Exposes: `twin.Twin(reg, nvs: dict, rtc_valid: bool)`; `nvs` is the stored state that survives a restart (boot counter, counter ID, energy totals, thresholds, mode).
  - `twin.tick(now_ms, samples, inputs: dict, link_age: dict) -> list[Out]`, called once per second; `Out(kind, msg)` with `kind` in `"m"`, `"s"`, `"l"`, `"e"` and `msg` in the named form of S4.
  - `twin.set_mode(n)`, `twin.set_clock(utc_s, source)`, `twin.request_live(now_ms)`, `twin.request_status(why)`, `twin.snapshot() -> dict` (field name to `{"st","age","v"}`, plus `mode`), `twin.alarm_hook`: a callable `(now_s, snapshot, mode) -> list[Out]` set by the runner, default returns `[]`; `twin.active_alarms`: set by the hook's owner.
  - Rules: DESIGN section 5 (schedule), section 6 (header, states including stale, device states, time quality), section 7 (`m`, `s`, `l`, `e` content, events 3 to 7 and 11). Window length 60 s, or 300 s in storage; a mode change closes the window early. Energy totals are written to `nvs` every 600 s and at a clean stop.
- Depends on: S1, S9 (and the named form defined in S4)
- Wave: 4
- Model: opus
- Review tier: R1
- Test targets: `tests/test_sim_twin.py`
- Contract tests: `tests/test_sim_twin.py`
- Acceptance:
  - `python3 -m unittest tests.test_sim_twin` -> OK
  - Tests prove: for a scripted 60 s input, avg, min, max, and coverage in `m` are the hand-computed values; a value older than its stale limit has state 3 and no value in `s`; `load_i` is state 2 when the Orion is lost and uses 0 A when it is not installed; a new `Twin` on the same `nvs` has `boot` plus 1, `seq` from 1, and totals not below the stored ones; before `set_clock`, `tq` is 2 and `t` is 0; `s` follows a mode change within 5 s; every message passes `messages.check`.
- Out of scope: alarm rules (S11), link state, buffering, encoding to bytes.

## S11. Alarm engine

- Goal: Evaluate the alarms in DESIGN section 8 with delays and clear levels, and apply threshold requests.
- Files: `sim/alarms.py`, `tests/test_sim_alarms.py`
- Interfaces:
  - Consumes: `registry.load()`; the snapshot form of S10 (field name to `{"st","age","v"}`).
  - Exposes: `alarms.Engine(reg, thresholds=None)`; `engine.update(now_s, snapshot, mode, dev_states) -> list[dict]`, each `{"ev": 1 or 2, "al", "lvl", "a", "b", "c"}`; `engine.active() -> dict[int, (level, since_s)]`; `engine.thresholds() -> dict`; `engine.apply(request: dict) -> (res, bad)` using the `res` codes in section 7, applied whole or not at all.
  - Rules: an alarm whose source is not state 1 keeps its state; alarm 4 only in event mode; alarm 17 only in shore and storage modes; alarm 15 not in storage; alarm 16 uses 75 days in storage; alarm 18 only in storage; alarm 11 is never raised.
- Depends on: S1
- Wave: 4
- Model: opus
- Review tier: R1
- Test targets: `tests/test_sim_alarms.py`
- Contract tests: `tests/test_sim_alarms.py`
- Acceptance:
  - `python3 -m unittest tests.test_sim_alarms` -> OK
  - Tests prove, for each of alarms 1 to 10 and 15 to 18: no raise before the delay, one raise after it, no clear between the raise and clear levels, one clear beyond the clear level; an unavailable SOC raises nothing and clears nothing; a request outside the accepted range returns `res` 1 with the alarm in `bad` and changes nothing; a clear level on the wrong side returns `res` 2.
- Out of scope: notification rules (cloud, M2), buzzer, alarm 19.

## S12. Link, outage ring, and backfill

- Goal: Model the path from messages to the broker: schedule, link loss, buffering in slots, reconnect order, backfill pacing, duplicates, and inbound messages.
- Files: `sim/link.py`, `tests/test_sim_link.py`
- Interfaces:
  - Consumes: `messages.encode`, `messages.topic`, `messages.decode`, `compact.pack`, `registry.load()`.
  - Exposes: `link.Link(reg, dev_label, ring_slots=19584, live_limit_s=30, backfill_gap_s=2)`; `link.offer(now_s, kind, msg)`; `link.set_up(now_s, up: bool)`; `link.poll(now_s) -> list[Frame]`; `Frame(topic, payload, qos, retain)`; `link.birth(msg)` sets the `n` message sent first on each connect; `link.inject_duplicate(count)`; `link.deliver(topic, payload) -> (kind, msg) or None` for inbound messages; `link.stats() -> dict` (`pending`, `overwritten`).
  - Rules: DESIGN sections 5 and 6. While down, `m` and `e` go to the ring as slots, and `s` and `l` are dropped. When the ring is full the oldest slot is overwritten and one event 9 is queued. On connect: `n`, then the next `s` (the owner calls `Twin.request_status(4)`), then `c`, then live traffic, with `b` batches of at most 7 slots no closer than `backfill_gap_s`. A record older than `live_limit_s` goes to the ring even if the link is up. `l` is QoS 0; `s`, `c`, `n` are retained.
- Depends on: S4, S5
- Wave: 4
- Model: opus
- Review tier: R2 (data integrity: ordering, loss, duplicates)
- Test targets: `tests/test_sim_link.py`
- Contract tests: `tests/test_sim_link.py`
- Acceptance:
  - `python3 -m unittest tests.test_sim_link` -> OK
  - Tests prove: no frame is produced while down; the first frames after a reconnect are `n`, `s`, `c` in that order; every record offered while down comes back exactly once on topic `b`, oldest first, and none on `m` or `e`; no `b` payload exceeds 600 bytes; with a ring of 10 slots and 15 records, 5 are lost, the oldest 5, and event 9 reports 5; injected duplicates have equal payloads; an inbound message on an unknown topic returns `None`.
- Out of scope: real MQTT (S14), TLS, cloud-side duplicate removal.

## S13. Scenario runner and file sink

- Goal: Run a scenario from a JSON timeline through plant, devices, twin, alarms, and link, at any speed, into a sink.
- Files: `sim/scenario.py`, `sim/runner.py`, `sim/sinks.py`, `sim/__main__.py`, `sim/scenarios/smoke.json`, `tests/test_sim_runner.py`
- Interfaces:
  - Consumes: S6, S9, S10, S11, S12.
  - Scenario file: `{"name", "seed", "start_utc", "duration_s", "config": {...}, "actions": [{"at": seconds, "do": name, ...}], "expect": [...]}`. Actions: `mode`, `shore`, `supply_switch`, `inverter`, `vehicle`, `solar_connected`, `ac_load`, `dc_load`, `ambient`, `cloud`, `link`, `restart` (with `rtc_valid`), `clock` (`sync` or `unset`), `device` (`lost`, `restore`), `shunt_synced`, `packs_online`, `live_request`, `thresholds`, `duplicate`.
  - Exposes: `scenario.load(name_or_path) -> Scenario`; `runner.run(scn, sink, seed=None, speed="max", emit="messages", start=None) -> Summary` (`frames`, `bytes`, counts by topic, `max_payload`); `sinks.Sink` protocol: `publish(sim_t, topic, payload, qos, retain)`, `sample(sim_t, samples)`, `poll() -> list[(topic, payload)]`, `close()`; `sinks.MemorySink`; `sinks.FileSink(path)` writing one JSON object per line: `{"t", "topic", "qos", "retain", "hex"}`; `python3 -m sim list`; `python3 -m sim run <scenario> [--seed N] [--speed max|N] [--start ISO|now] [--sink file:PATH|stdout|mqtt] [--emit messages|samples|both]`.
  - `--sink mqtt` imports `sim.mqtt_sink.MqttSink` only when chosen.
- Depends on: S6, S9, S10, S11, S12
- Wave: 5
- Model: opus
- Review tier: R1
- Test targets: `tests/test_sim_runner.py`
- Contract tests: `tests/test_sim_runner.py`
- Acceptance:
  - `python3 -m unittest tests.test_sim_runner` -> OK
  - `python3 -m sim run smoke --sink file:out/a.jsonl && python3 -m sim run smoke --sink file:out/b.jsonl && cmp out/a.jsonl out/b.jsonl` -> exit 0
  - `python3 -m sim run smoke --seed 2 --sink file:out/c.jsonl; cmp -s out/a.jsonl out/c.jsonl` -> exit 1
  - Tests prove: every action name is accepted and an unknown one is refused; a 24 h run at `--speed max` takes under 60 s; every payload decodes with `messages.decode`; `--emit samples` writes one sample line per second.
- Out of scope: the eleven named scenarios (S15 to S17), MQTT.

## S14. MQTT sink

- Goal: Publish simulator frames to a broker over TLS and pass inbound messages back.
- Files: `sim/mqtt_sink.py`, `sim/mqtt.env.example`, `tests/test_sim_mqtt_sink.py`
- Interfaces:
  - Consumes: the `Sink` protocol of S13 (do not import `sim.sinks`).
  - Exposes: `mqtt_sink.MqttSink(settings: dict, client_factory=None)`. Settings come from environment variables `TM_MQTT_HOST`, `TM_MQTT_PORT`, `TM_MQTT_CA`, `TM_MQTT_CERT`, `TM_MQTT_CERT_PRIVATE`, `TM_DEVICE_LABEL`. `client_factory` defaults to `paho.mqtt.client.Client` and is imported inside the function. Sets the last will of DESIGN section 7 before connecting; subscribes to `tm/<label>/in/#`.
- Depends on: none at build time (interface fixed above); used by S13 at run time
- Wave: 5
- Model: opus
- Review tier: R1
- Test targets: `tests/test_sim_mqtt_sink.py`
- Contract tests: none
- Acceptance:
  - `python3 -m unittest tests.test_sim_mqtt_sink` -> OK, with a fake client and without `paho-mqtt` installed
  - Tests prove: QoS and retained flag are passed through unchanged; the last will payload is `a3000101182a183200` for boot 42; a missing `TM_MQTT_HOST` gives a clear error and no connection attempt; TLS verification cannot be turned off through settings.
  - `python3 scripts/secret_guard.py all` -> exit 0; `sim/mqtt.env.example` holds placeholders such as `YOUR_BROKER_HOST` only
- Out of scope: broker setup, certificates, the cloud service.

## S15. Scenarios: normal day, event load, storage top-up, shore loss

- Goal: Four scenario files and their checks from DESIGN section 13.
- Files: `sim/scenarios/normal_day.json`, `sim/scenarios/event_load.json`, `sim/scenarios/storage_topup.json`, `sim/scenarios/shore_loss.json`, `tests/test_sim_scn_power.py`
- Interfaces: consumes `scenario.load`, `runner.run`, `sinks.MemorySink`, `messages.decode`.
- Depends on: S13
- Wave: 6
- Model: sonnet
- Review tier: R1
- Test targets: `tests/test_sim_scn_power.py`
- Contract tests: none
- Acceptance:
  - `python3 -m unittest tests.test_sim_scn_power` -> OK
  - Tests prove: `normal_day` gives 1,440 `m` and 288 interval `s`, no alarm events, all payloads within budget; `event_load` raises alarm 1 once and the lowest `batt_i` minimum is within 5% of the scripted peak; `storage_topup` has `win` 300 on every `m`, an `s` within 5 s of charge start and stop, and totals that never decrease; `shore_loss` raises alarm 17 between 60 and 70 s after AC loss in storage and never in event mode.
- Out of scope: changes to `sim/*.py`. If a check cannot pass without one, report blocked.

## S16. Scenarios: LTE outage with backfill, restart, clock not set

- Goal: Three scenario files, one long variant, and their checks from DESIGN section 13.
- Files: `sim/scenarios/lte_outage_backfill.json`, `sim/scenarios/lte_outage_long.json`, `sim/scenarios/restart.json`, `sim/scenarios/clock_not_set.json`, `tests/test_sim_scn_link.py`
- Interfaces: as S15.
- Depends on: S13
- Wave: 6
- Model: opus
- Review tier: R1
- Test targets: `tests/test_sim_scn_link.py`
- Contract tests: none
- Acceptance:
  - `python3 -m unittest tests.test_sim_scn_link` -> OK
  - Tests prove: in `lte_outage_backfill`, records created while down appear only on `b`; the alarm that raised and cleared during the outage has no live `e`; the alarm still active at reconnect is in the first `s`; after the run the set of (`boot`, `seq`) has no gap; two injected duplicates are present and byte-identical. In `lte_outage_long` (16 days, storage mode off), event 9 is sent and the oldest records are the missing ones. In `restart`, `boot` rises by 1, `seq` restarts at 1, a boot event is sent, totals do not decrease, and no alarm 8 to 10 is raised. In `clock_not_set`, the first records have `tq` 2 and `t` 0, a clock event follows the sync, and `t` computed from `up` for the early records is within 1 s of the simulated time.
- Out of scope: changes to `sim/*.py`.

## S17. Scenarios: lost device, unsynchronized shunt, pack offline, cold battery

- Goal: Four scenario files, one variant, and their checks from DESIGN section 13.
- Files: `sim/scenarios/lost_device.json`, `sim/scenarios/device_not_installed.json`, `sim/scenarios/shunt_unsynced.json`, `sim/scenarios/pack_offline.json`, `sim/scenarios/cold_battery.json`, `tests/test_sim_scn_fault.py`
- Interfaces: as S15.
- Depends on: S13
- Wave: 6
- Model: sonnet
- Review tier: R1
- Test targets: `tests/test_sim_scn_fault.py`
- Contract tests: none
- Acceptance:
  - `python3 -m unittest tests.test_sim_scn_fault` -> OK
  - Tests prove: in `lost_device`, Orion values are state 3 within 10 s, alarm 9 raises 60 to 70 s after the loss and clears 60 to 70 s after the return, and `load_i` is state 2 meanwhile; in `device_not_installed`, no SRNE value or alarm appears and `load_i` stays valid; in `shunt_unsynced`, no message holds a number for `soc` before the sync, alarms 1 and 2 never raise, and alarm 3 raises when the voltage is driven low; in `pack_offline`, the mean voltage drop per amp after the event is larger than before and no alarm 11 is sent; in `cold_battery`, alarm 5 raises below 5.0 °C and clears above 7.0 °C, and `or_iout` is 0 while the bank is at or below 0 °C.
- Out of scope: changes to `sim/*.py`; a rule for alarm 11.

## Integration notes

| Touchpoint | Slices | Integrator checks |
|---|---|---|
| `telemetry/schema/registry.json` | S1 writes; all others read | No later slice edited it. If one needed a change, the change went through the orchestrator and S1's contract test still passes |
| Named message form | S4 defines; S5, S10, S11, S12 use | `compact.unpack(compact.pack("m", x))` agrees with `messages.decode(messages.encode("m", x))` on every shared field, for all S4 vectors |
| `telemetry/vectors/` | S4 (`msg_*`), S5 (`slot_*`) | No file name used twice; the slot vector is the record of the `m` vector |
| Snapshot form | S10 produces; S11 consumes | The runner (S13) wires `Twin.alarm_hook` to `Engine.update` with no adapter code that changes values |
| `Sink` protocol | S13 defines; S14 implements without importing it | `python3 -m sim run smoke --sink mqtt` with `TM_MQTT_HOST` unset fails with S14's error text, not a traceback |
| `sim/scenarios/` | S13 (`smoke`), S15, S16, S17 | `python3 -m sim list` shows 14 names |
| `docs/TELEMETRY.md` | S7 | `python3 -m telemetry doc \| diff - docs/TELEMETRY.md` is empty after all merges |
| `telemetry/generated/telemetry_ids.h` | S8 | `python3 -m telemetry.gen_header && git diff --exit-code telemetry/generated/` |
| CLAUDE.md | S3 | Only "Project commands" changed |
| Public repository | All | `python3 scripts/secret_guard.py all` exits 0; no real hostname, label, or location in scenarios, vectors, or examples |
| Budgets | S4, S12, S15 to S17 | Largest payload over all scenarios is at most 1,024 bytes; typical `m` and `s` are at most 600 |
| Final | All | `FULL_SUITE_OK=1 python3 -m unittest discover tests 2>&1 \| tail -n 40` once; one re-run after fixes at most |
