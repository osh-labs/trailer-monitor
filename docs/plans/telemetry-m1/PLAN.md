# PLAN: telemetry format and trailer simulator (M1)

Status: revision 7 (aligned with docs/PRD.md on 2026-12-26). The owner answered decisions D1 to D13 on 2026-12-25 and D14 to D17 on 2026-12-26 (DESIGN section 14). Not started: do not dispatch any slice until the owner asks for the build.

- Design: [docs/TELEMETRY_PLAN.md](../../TELEMETRY_PLAN.md), called DESIGN below. Section numbers refer to it.
- Integration branch: set by the planner when the owner asks for the build. Base: `main`.
- Progress: [PROGRESS.md](PROGRESS.md).
- If a decision changes a value, the planner updates DESIGN and this file before the run starts.

## Rules for every slice

1. Read CLAUDE.md, your slice, and the DESIGN sections your slice names. Nothing else.
2. Python 3.9+. Third-party packages are allowed when pinned in `requirements.txt`; a slice may add one only if its Files line lists `requirements.txt`. Tests use `unittest`. No floating point in `telemetry/` or `sim/`. No wall-clock calls except in `sim/runner.py` pacing and `sim/mqtt_sink.py`.
3. This repository is public. Use invented values only. No hostnames, addresses, serial numbers, locations, or credentials. Broker settings come from environment variables.
4. The secret guard flags lines that pair a name containing `key`, `token`, `secret`, `pass`, `pwd`, or `credential` with a quoted value. Do not use such names in JSON or Python. If the guard blocks a commit, stop and report. Never mark a line as allowed.
5. Tests: `python3 -m unittest tests.<name> 2>&1 | tail -n 40`, once, after the final change.
6. Every acceptance line is a command. "OK" means the unittest summary line ends in `OK`.

## Record form (used by S4 to S14)

A record is a Python `dict` with the same names and nesting as the JSON message in DESIGN section 12, including `message`. It holds no lists (DESIGN section 4, rule 8). Numbers are integers scaled by the field's decimal count in the registry: `battery_v` 13.012 is `13012`; `soc_pct` 87.3 is `873`. A value that is not valid is `None`, with an entry in `not_valid`. Times are integer UTC seconds, or `None`. Only `telemetry.messages` converts between records and JSON text.

## Waves

| Wave | Slices |
|---|---|
| 1 | S1, S2, S3 |
| 2 | S4, S5, S6 |
| 3 | S7, S8, S9 |
| 4 | S10, S11 |
| 5 | S12, S13, S14 |

## S1. Registry and checker

- Goal: Put every name, unit, decimal count, range, word, alarm, and the backfill field set from DESIGN sections 6 to 8 into one JSON file, with a loader that checks it.
- Files: `telemetry/__init__.py` (empty), `telemetry/schema/registry.json`, `telemetry/registry.py`, `tests/test_telemetry_registry.py`
- Interfaces (exposes):
  - `registry.load(path=None) -> Registry`. Attributes: `version` (1), `fields` (name to `Field(name, group, unit, decimals, lo, hi, minute, live, backfill)`; `minute` is `"amm"`, `"last"`, or `None`; `backfill` is a tuple from `"avg"`, `"min"`, `"max"`, `"last"`, or empty), `groups`, `modes`, `levels`, `states`, `device_states`, `reasons`, `results`, `events` (event name to its extra names), `alarms` (name to `Alarm(name, source, level, raise_, clear, delay_s, lo, hi, settable, modes)`), `topics` (message name to topic suffix, QoS, retained, and Notefile name), `reserved_names` (the Notehub event field names in DESIGN section 16 and the Blues Event API list), `stale_s` (group to seconds), `soc_floors` (mode to SOC floor, scaled like `soc_pct`: 200 for every mode, 100 for `emergency`), `capacity_ah` (500).
  - `registry.check(reg) -> list[str]`: empty when valid.
- Depends on: none
- Wave: 1
- Model: opus
- Review tier: R2 (shared contract for every later slice)
- Test targets: `tests/test_telemetry_registry.py`
- Contract tests: `tests/test_telemetry_registry.py`
- Acceptance:
  - `python3 -m unittest tests.test_telemetry_registry` -> OK
  - `python3 -c "from telemetry import registry as r; g=r.load(); print(r.check(g), len(g.fields), len(g.alarms), len(g.topics))"` -> `[] 43 19 10`
  - Tests prove: no name is used twice; every name ends in a unit suffix listed in DESIGN section 4 or is a state, code, or bit field; every alarm default lies inside its accepted range; every alarm source is a field; every backfill field is also a minute field; no field named for the SRNE's SOC exists; no top-level message name, group name, or event name is in `reserved_names`; every Notefile name is the message name plus `.qo` or `.qi`, and there are at most 25; every mode has an SOC floor between 0 and 500.
- Out of scope: message building, any file outside the list.

## S2. Project layout

- Goal: Link the plan from the README, ignore simulator output, and create the pinned package list.
- Files: `README.md` (document table), `.gitignore`, `requirements.txt`
- Interfaces: none
- Depends on: none
- Wave: 1
- Model: sonnet
- Review tier: R0
- Test targets: none
- Contract tests: none
- Acceptance:
  - `grep -c "^paho-mqtt" requirements.txt` -> 1
  - `grep -c "TELEMETRY_PLAN.md" README.md` -> 1
  - `grep -cx "out/" .gitignore` -> 1
  - `python3 scripts/secret_guard.py all` -> exit 0
- Content: `requirements.txt` holds one line, `paho-mqtt>=2.0,<3`, with a comment that it is needed only for `--sink mqtt`. README gains rows for TELEMETRY_PLAN.md and the plan folder. `.gitignore` gains `out/`.
- Out of scope: CLAUDE.md (already updated), hooks, code.

## S3. Plant model

- Goal: Integer model of the trailer power system, stepped one second at a time.
- Files: `sim/__init__.py` (empty), `sim/fixedpoint.py`, `sim/model.py`, `tests/test_sim_model.py`
- Interfaces (exposes):
  - `model.Params`: dataclass with the HARDWARE.md section 2 numbers as defaults (500 Ah in five packs, 32 A Orion limit, 600 W solar, 88% inverter efficiency, 12 W idle, 7 W modem).
  - `model.Inputs`: `shore`, `supply_switch` (the manual 15 A switch), `charger_relay` (`True` = supply permitted; default `True`, as with the coil off), `inverter_cmd`, `vehicle`, `solar_connected`, `ac_load_w`, `dc_load_w`, `ambient_mc`, `cloud_pct`, `packs_online` (1 to 5).
  - `model.Plant(params, seed)`; `plant.step(inputs) -> State`; `plant.state`.
  - `model.State` (integers): `t_s`, `batt_mv`, `batt_ma`, `soc_ppm`, `true_soc_ppm`, `batt_mc`, `ac_on`, `inverter_on`, `supply_on`, `orion_in_mv`, `orion_in_ma`, `orion_out_ma`, `orion_cs`, `pv_mv`, `pv_ma`, `pv_w`, `sol_ma`, `sol_cs`, `encl_mc`, `plc_mv`.
  - Behavior: voltage from a piecewise-linear SOC table plus current times internal resistance; charge taper above 95%; charge blocked at or below 0 °C until 5 °C; the inverter runs when commanded and shore is absent (its own protection blocks it on shore; it is assumed to stop if shore arrives [A]); the AC circuit is live from shore or from the running inverter; the 40 A supply runs when the AC circuit is live and `supply_switch` and `charger_relay` are both closed, at 85% efficiency [A], and when the inverter is the source its AC draw is added to the inverter load; the Orion input is fed by the supply, a vehicle, or both, and the Orion charges whenever its input is fed; solar follows a piecewise-linear daylight curve with no location; one pack offline removes a fifth of capacity and raises resistance while the shunt-style `soc_ppm` keeps assuming 500 Ah.
- Depends on: none
- Wave: 1
- Model: opus
- Review tier: R1
- Test targets: `tests/test_sim_model.py`
- Contract tests: `tests/test_sim_model.py`
- Acceptance:
  - `python3 -m unittest tests.test_sim_model` -> OK
  - Tests prove: the sum of `batt_ma` over a run equals the change in stored charge; SOC stays in 0 to 100%; two plants with one seed give equal states for 10,000 steps and differ with another seed; charge current is 0 at -5 °C with shore on; the Orion output never exceeds 32 A; with four packs online the voltage drop at -80 A is larger than with five; with shore on, opening `charger_relay` or `supply_switch` makes `supply_on` false and the Orion output 0; with shore off, the inverter on, and both closed, `supply_on` is true and the bank current is more negative than with the relay open (the inverter is feeding the charger); with the supply off and a vehicle on, `orion_in_mv` is above 12,000.
  - `grep -n "float\|import math\|import time" sim/model.py sim/fixedpoint.py` -> no output
- Out of scope: device protocol detail, telemetry, alarms.

## S4. Message builder and golden examples

- Goal: Build, parse, and range-check every message in DESIGN sections 5 to 8, and store the section 12 examples as golden files.
- Files: `telemetry/messages.py`, `telemetry/vectors/*.json` (one per example in section 12), `tests/test_telemetry_messages.py`
- Interfaces:
  - Consumes: `registry.load()`.
  - Exposes: `KINDS = ("minute","status","live","event","config","backfill_minute","backfill_event","in_live","in_thresholds","in_mode")`, each also the value of `message`; `build(kind, record: dict) -> str` (JSON text, no whitespace, names in the order of DESIGN section 12, fixed decimals written from integers); `parse(kind, text: str) -> dict` (record form; unknown names collected under `"_unknown"`, never an error); `check(kind, record) -> list[str]`; `topic(label, kind) -> str`; `reduce(record) -> dict` (a `minute` record cut to the backfill field set, with `battery_temp_c` and `enclosure_temp_c` rounded to whole degrees and `battery_a` values limited to +/-32767); `LIMIT = 6144`.
  - `build` raises `ValueError` if a value is `None` without a `not_valid` entry, or has a `not_valid` entry of state `never` and is not `None`.
  - Golden file: `{"kind": ..., "record": {...}, "text": "..."}`.
- Depends on: S1
- Wave: 2
- Model: opus
- Review tier: R2 (shared contract)
- Test targets: `tests/test_telemetry_messages.py`
- Contract tests: `tests/test_telemetry_messages.py`
- Acceptance:
  - `python3 -m unittest tests.test_telemetry_messages` -> OK
  - Tests prove: each golden record builds to its `text` and parses back to its `record`; text lengths are 1004 (`minute`), 1411 (`status`), 355 (`live`), 217 (`event`), 846 (`config`), 861 (`backfill_minute`), 105 (`in_live`), 182 (`in_thresholds`), 122 (`in_mode`); every text is valid for `json.loads`; a message with an added unknown name parses to the same known content; an unavailable `soc_pct` builds as `null` and never as `0`; a valid 0 and a `false` are written, not omitted; no built text contains `[`; `build` refuses a record whose `message` is not its kind; `parse` returns `None`, not 0, for a missing value; `13012` with 3 decimals builds as `13.012` and `-5` with 2 decimals as `-0.05`; `check` rejects each field one step outside its range; no golden text exceeds `LIMIT`; a worst-case `status` (all three devices stale, every alarm active) builds, passes `check`, and does not exceed `LIMIT`.
- Out of scope: MQTT, the binary outage record (firmware, M4).

## S5. Device fronts

- Goal: Turn plant state into what each device reader would report, with state and age per value, and inject faults.
- Files: `sim/devices.py`, `tests/test_sim_devices.py`
- Interfaces:
  - Consumes: `model.State`; `registry.load()` for field names, decimals, and ranges.
  - Exposes: `devices.Bank(config)` where `config` maps `"shunt"`, `"orion"`, `"solar"` to installed or not; `bank.update(state, now_ms)`; `bank.sample(now_ms) -> dict[str, Sample]` keyed by field name; `Sample(state, value, age_ms)` with `state` in `"never"`, `"valid"`, `"unavailable"` and `value` a scaled integer or `None` unless valid; `bank.link_age_ms(group, now_ms)` (`None` if never); `bank.set_fault(name, on)` for `"shunt_lost"`, `"orion_lost"`, `"solar_lost"`, `"shunt_unsynced"`.
  - Behavior: shunt and Orion refresh every 1,000 ms, SRNE every 5,000 ms; values are rounded to the device resolution in DESIGN section 8; while `shunt_unsynced` is on, `soc_pct`, `consumed_ah`, and `time_to_go_min` are `unavailable`; a lost device stops refreshing and its ages grow; values of a device that is not installed are absent.
- Depends on: S1, S3
- Wave: 2
- Model: opus
- Review tier: R1
- Test targets: `tests/test_sim_devices.py`
- Contract tests: `tests/test_sim_devices.py`
- Acceptance:
  - `python3 -m unittest tests.test_sim_devices` -> OK
  - Tests prove: all states are `never` before the first refresh; SRNE ages reach about 5,000 ms between polls; `soc_pct` is `unavailable` with value `None` while unsynchronized and `valid` after; ages of a lost device grow by the elapsed time; every value is inside its registry range.
- Out of scope: the `stale` state (added in S8), alarms, VE.Direct byte streams.

## S6. Alarm engine

- Goal: Evaluate the alarms in DESIGN section 8 with delays and clear levels, and apply threshold requests.
- Files: `sim/alarms.py`, `tests/test_sim_alarms.py`
- Interfaces:
  - Consumes: `registry.load()`; a snapshot: field name to scaled integer or `None`, as in the `status` record flattened across groups.
  - Exposes: `alarms.Engine(reg, thresholds=None, reserve_target=800)`; `engine.update(now_s, snapshot, mode, device_states) -> list[dict]`, each an `event` record body (`event_name`, `alarm`, `level`, `value`, and `threshold` or `active_s`); `engine.active() -> dict[str, (level, since_s)]`; `engine.thresholds() -> dict`; `engine.apply(request: dict) -> (result, rejected)` using the result words in DESIGN section 7, applied whole or not at all.
  - Rules: an alarm whose source is `None` keeps its state; `runtime_short` only in event mode; `shore_lost` only in shore and storage modes; `no_solar` not in storage; `soc_not_synced` uses 75 days in storage; `reserve_low` only in storage; `pack_offline` and `not_charging` are never raised; `shunt_fault`, `orion_fault`, and `solar_fault` are always level `warning` (the registry level is null).
- Depends on: S1
- Wave: 2
- Model: opus
- Review tier: R1
- Test targets: `tests/test_sim_alarms.py`
- Contract tests: `tests/test_sim_alarms.py`
- Acceptance:
  - `python3 -m unittest tests.test_sim_alarms` -> OK
  - Tests prove, for each settable alarm: no raise before the delay, one raise after it, no clear between the raise and clear levels, one clear beyond the clear level; a `None` SOC raises nothing and clears nothing; a request outside the accepted range returns `out_of_range` with the alarm in `rejected` and changes nothing; a clear level on the wrong side returns `wrong_order`.
- Out of scope: notification rules (cloud, M2), buzzer.

## S7. Telemetry tools and reference document

- Goal: Command-line check and size report, and a reference document generated from the registry.
- Files: `telemetry/__main__.py`, `docs/TELEMETRY.md` (generated), `tests/test_telemetry_cli.py`
- Interfaces:
  - Consumes: `registry`, `messages`.
  - Exposes: `python3 -m telemetry check <kind> <file>` prints `OK` or one problem per line and exits 0 or 1; `python3 -m telemetry sizes` prints bytes per golden example; `python3 -m telemetry doc` prints the reference document (field, alarm, event, and topic tables).
- Depends on: S4
- Wave: 3
- Model: sonnet
- Review tier: R0
- Test targets: `tests/test_telemetry_cli.py`
- Contract tests: none
- Acceptance:
  - `python3 -m unittest tests.test_telemetry_cli` -> OK
  - `python3 -m telemetry doc | diff - docs/TELEMETRY.md` -> no output
  - `python3 -m telemetry sizes | grep -c "^minute "` -> 1
- Out of scope: changes to `registry.json`, simulator.

## S8. Twin: sampling, aggregates, totals, clock

- Goal: The firmware's reporting logic up to the point of producing records.
- Files: `sim/twin.py`, `tests/test_sim_twin.py`
- Interfaces:
  - Consumes: `devices.Bank.sample`, `registry.load()`.
  - Exposes: `twin.Twin(reg, nvs: dict, rtc_valid: bool)`; bank capacity and SOC floors come from the registry; `nvs` is the stored state that survives a restart (boot counter, counter ID, energy totals, thresholds, mode).
  - `twin.tick(now_ms, samples, inputs: dict, link_age: dict) -> list[Out]`, called once per second; `Out(kind, record)` with `kind` in `"minute"`, `"status"`, `"live"`, `"event"`.
  - `twin.set_mode(name, source="local", request=None) -> str` (a result word from DESIGN section 7; `bypass` from `remote` gives `not_allowed`; a refusal queues a `request_rejected` event), `twin.set_clock(utc_s, source)`, `twin.request_live(now_ms)`, `twin.request_status(reason)`, `twin.snapshot() -> dict` (field name to scaled integer or `None`), `twin.alarm_hook`: a callable `(now_s, snapshot, mode, device_states) -> list[dict]` set by the runner, default returns `[]`; `twin.active_alarms`: a callable returning the active alarms, set by the runner.
  - Rules: DESIGN section 5 (schedule), section 6 (header, `not_valid` including `stale`, device states, clock), section 7 (`minute`, `status`, `live` content; events `mode_changed`, `device_changed`, `input_changed`, `boot`, `clock_set`, `final_status`). Window length 60 s, or 300 s in storage; a mode change closes the window early. Energy totals are written to `nvs` every 600 s and at a clean stop. Runtime follows DESIGN section 8: (`soc_pct` - floor of the mode) x capacity / average `load_a` over 15 or 60 minutes; 0 at or below the floor; -1 when the average load is 0 or less; `None` when SOC or load is not valid.
- Depends on: S1, S5 (record form as stated above)
- Wave: 3
- Model: opus
- Review tier: R1
- Test targets: `tests/test_sim_twin.py`
- Contract tests: `tests/test_sim_twin.py`
- Acceptance:
  - `python3 -m unittest tests.test_sim_twin` -> OK
  - Tests prove: for a scripted 60 s input, `avg`, `min`, `max`, and `coverage_pct` in `minute` are the hand-computed values; a value older than its stale limit is `None` with state `stale` in `status`; `load_a` is `None` when the Orion is lost and uses 0 A when it is not installed; a new `Twin` on the same `nvs` has `boot` plus 1, `seq` from 1, and totals not below the stored ones; before `set_clock`, `time` is `None` and `time_uncertain` is true; `status` follows a mode change within 5 s; a remote mode request gives a `mode_changed` event with `source` `remote` and its `request`, and a remote request for `bypass` gives `request_rejected` and no change; at 50.0% SOC with a steady 30.00 A load for 60 minutes, both runtimes are 300 in event mode and 400 in emergency mode, 0 at 20.0% SOC in event mode, and `None` while SOC is unavailable.
- Out of scope: alarm rules (S6), link state, buffering, JSON text.

## S9. Link, outage buffer, and backfill

- Goal: Model the path from records to the broker: link loss, buffering with the reduced field set, reconnect order, backfill pacing, duplicates, and inbound messages.
- Files: `sim/link.py`, `tests/test_sim_link.py`
- Interfaces:
  - Consumes: `messages.build`, `messages.parse`, `messages.reduce`, `messages.topic`, `registry.load()`.
  - Exposes: `link.Link(reg, label, buffer_records=16128, live_limit_s=30, backfill_gap_s=1)`; `link.offer(now_s, kind, record)`; `link.set_up(now_s, up: bool)`; `link.poll(now_s) -> list[Frame]`; `Frame(topic, text, qos, retain)`; `link.inject_duplicate(count)`; `link.deliver(topic, text) -> (kind, record) or None` for inbound messages; `link.stats() -> dict` (`waiting`, `lost`).
  - Rules: DESIGN sections 5 and 6. While down, `minute` records are reduced and buffered with `event` records; `status` and `live` are dropped. When the buffer is full the oldest record is dropped and one `buffer_overflow` event is queued. On connect: the next `status` first (the owner calls `Twin.request_status("connect")`), then `config`, then live traffic, with one backfill message no more often than `backfill_gap_s`, oldest first. A record older than `live_limit_s` is buffered even if the link is up. `live` is QoS 0; `status` and `config` are retained.
- Depends on: S4
- Wave: 3
- Model: opus
- Review tier: R2 (data integrity: ordering, loss, duplicates)
- Test targets: `tests/test_sim_link.py`
- Contract tests: `tests/test_sim_link.py`
- Acceptance:
  - `python3 -m unittest tests.test_sim_link` -> OK
  - Tests prove: no frame is produced while down; the first frames after a reconnect are `status` then `config`; every record offered while down comes back exactly once on a backfill topic, oldest first, and none on `minute` or `event`; a backfilled minute record holds only the backfill field set; with a buffer of 10 and 15 records, the oldest 5 are lost and the `buffer_overflow` event reports 5; injected duplicates have equal text; each of the three inbound messages is returned with its kind; an expired one is returned with result `expired`; an inbound message on an unknown topic returns `None`.
- Out of scope: real MQTT (S11), TLS, cloud-side duplicate removal, binary packing.

## S10. Scenario runner and file sink

- Goal: Run a scenario from a JSON timeline through plant, devices, twin, alarms, and link, at any speed, into a sink.
- Files: `sim/scenario.py`, `sim/runner.py`, `sim/sinks.py`, `sim/__main__.py`, `sim/scenarios/smoke.json`, `tests/test_sim_runner.py`
- Interfaces:
  - Consumes: S3, S5, S6, S8, S9.
  - Scenario file: `{"name", "seed", "start_utc", "duration_s", "config": {...}, "actions": [{"at": seconds, "do": name, ...}], "expect": [...]}`. Actions: `mode` (local), `mode_request` (remote), `shore`, `supply_switch`, `charger_relay`, `inverter`, `vehicle`, `solar_connected`, `ac_load`, `dc_load`, `ambient`, `cloud`, `link`, `restart` (with `rtc_valid`), `clock` (`sync` or `unset`), `device` (`lost`, `restore`), `shunt_synced`, `packs_online`, `live_request`, `thresholds`, `duplicate`.
  - Exposes: `scenario.load(name_or_path) -> Scenario`; `runner.run(scn, sink, seed=None, speed="max", emit="messages", start=None, controller=None) -> Summary`; `controller` is an optional callable `(now_s, snapshot, mode) -> bool or None`, called once per second after the twin, whose result sets `Inputs.charger_relay` for the next step (`None` leaves it unchanged; a scripted `charger_relay` action is ignored while a controller is given). M1 ships no controller; M3 supplies the charger rules through it. (`frames`, `bytes`, counts by topic, `max_bytes`); `sinks.Sink` protocol: `publish(sim_t, topic, text, qos, retain)`, `sample(sim_t, samples)`, `poll() -> list[(topic, text)]`, `close()`; `sinks.MemorySink`; `sinks.FileSink(path)` writing one JSON object per line: `{"t", "topic", "qos", "retain", "message"}`; `python3 -m sim list`; `python3 -m sim run <scenario> [--seed N] [--speed max|N] [--start ISO|now] [--sink file:PATH|stdout|mqtt] [--emit messages|samples|both]`.
  - `--sink mqtt` imports `sim.mqtt_sink.MqttSink` only when chosen.
- Depends on: S3, S5, S6, S8, S9
- Wave: 4
- Model: opus
- Review tier: R1
- Test targets: `tests/test_sim_runner.py`
- Contract tests: `tests/test_sim_runner.py`
- Acceptance:
  - `python3 -m unittest tests.test_sim_runner` -> OK
  - `python3 -m sim run smoke --sink file:out/a.jsonl && python3 -m sim run smoke --sink file:out/b.jsonl && cmp out/a.jsonl out/b.jsonl` -> exit 0
  - `python3 -m sim run smoke --seed 2 --sink file:out/c.jsonl; cmp -s out/a.jsonl out/c.jsonl` -> exit 1
  - Tests prove: every action name is accepted and an unknown one is refused; a 24 h run at `--speed max` takes under 60 s; every message passes `messages.check`; `--emit samples` writes one sample line per second; with shore on, a controller that returns `False` brings `orion_out_a` to 0 within 2 s, and one that returns `True` restores charging.
- Out of scope: the named scenarios (S12 to S14), MQTT.

## S11. MQTT sink

- Goal: Publish simulator frames to a broker over TLS and pass inbound messages back.
- Files: `sim/mqtt_sink.py`, `sim/mqtt.env.example`, `tests/test_sim_mqtt_sink.py`
- Interfaces:
  - Consumes: the `Sink` protocol of S10 (do not import `sim.sinks`).
  - Exposes: `mqtt_sink.MqttSink(settings: dict, client_factory=None)`. Settings come from environment variables `TM_MQTT_HOST`, `TM_MQTT_PORT`, `TM_MQTT_CA`, `TM_MQTT_CERT`, `TM_MQTT_CERT_PRIVATE`, `TM_DEVICE_LABEL`. `client_factory` defaults to `paho.mqtt.client.Client` and is imported inside the function. Subscribes to `tm/<label>/in/#`.
- Depends on: none at build time (interface fixed above); used by S10 at run time
- Wave: 4
- Model: opus
- Review tier: R1
- Test targets: `tests/test_sim_mqtt_sink.py`
- Contract tests: none
- Acceptance:
  - `python3 -m unittest tests.test_sim_mqtt_sink` -> OK, with a fake client and without `paho-mqtt` installed
  - Tests prove: topic, QoS, and retained flag are passed through unchanged; a missing `TM_MQTT_HOST` gives a clear error and no connection attempt; TLS verification cannot be turned off through settings.
  - `python3 scripts/secret_guard.py all` -> exit 0; `sim/mqtt.env.example` holds placeholders such as `YOUR_BROKER_HOST` only
- Out of scope: broker setup, certificates, the cloud service.

## S12. Scenarios: normal day, event load, storage top-up, shore loss

- Goal: Four scenario files and their checks from the scenario table in DESIGN section 13.
- Files: `sim/scenarios/normal_day.json`, `sim/scenarios/event_load.json`, `sim/scenarios/storage_topup.json`, `sim/scenarios/shore_loss.json`, `tests/test_sim_scn_power.py`
- Interfaces: consumes `scenario.load`, `runner.run`, `sinks.MemorySink`, `messages.parse`.
- Depends on: S10
- Wave: 5
- Model: sonnet
- Review tier: R1
- Test targets: `tests/test_sim_scn_power.py`
- Contract tests: none
- Acceptance:
  - `python3 -m unittest tests.test_sim_scn_power` -> OK
  - Tests prove: `normal_day` gives 1,440 `minute` and 288 interval `status`, no alarm events, and no message over 6,144 bytes; `event_load` raises `battery_low` once and the lowest `battery_a` minimum is within 5% of the scripted peak; `storage_topup` enters storage by a `mode_request` and shows `mode_changed` with `source` `remote`, has `window_s` 300 on every `minute` after that, `orion_out_a` averages above 30.00 A in the records during the scripted `charger_relay` charge and 0 outside it, and totals that never decrease; `shore_loss` raises `shore_lost` between 60 and 70 s after AC loss in storage and never in event mode.
- Out of scope: changes to `sim/*.py`. If a check cannot pass without one, report blocked.

## S13. Scenarios: LTE outage with backfill, restart, clock not set

- Goal: Three scenario files, one long variant, and their checks from DESIGN section 13.
- Files: `sim/scenarios/lte_outage_backfill.json`, `sim/scenarios/lte_outage_long.json`, `sim/scenarios/restart.json`, `sim/scenarios/clock_not_set.json`, `tests/test_sim_scn_link.py`
- Interfaces: as S12.
- Depends on: S10
- Wave: 5
- Model: opus
- Review tier: R1
- Test targets: `tests/test_sim_scn_link.py`
- Contract tests: none
- Acceptance:
  - `python3 -m unittest tests.test_sim_scn_link` -> OK
  - Tests prove: in `lte_outage_backfill`, records created while down appear only on the backfill topics; the alarm that raised and cleared during the outage has no live `event`; the alarm still active at reconnect is in the first `status`; after the run the set of (`boot`, `seq`) has no gap; two injected duplicates are present and identical. In `lte_outage_long` (16 days, not in storage mode), a `buffer_overflow` event is sent and the oldest records are the missing ones. In `restart`, `boot` rises by 1, `seq` restarts at 1, a `boot` event is sent, totals do not decrease, and no device-lost alarm is raised. In `clock_not_set`, the first records have `time` null and `time_uncertain` true, a `clock_set` event follows the sync, and the time computed from `uptime_s` for the early records is within 1 s of the simulated time.
- Out of scope: changes to `sim/*.py`.

## S14. Scenarios: lost device, unsynchronized shunt, pack offline, cold battery

- Goal: Four scenario files, one variant, and their checks from DESIGN section 13.
- Files: `sim/scenarios/lost_device.json`, `sim/scenarios/device_not_installed.json`, `sim/scenarios/shunt_unsynced.json`, `sim/scenarios/pack_offline.json`, `sim/scenarios/cold_battery.json`, `tests/test_sim_scn_fault.py`
- Interfaces: as S12.
- Depends on: S10
- Wave: 5
- Model: sonnet
- Review tier: R1
- Test targets: `tests/test_sim_scn_fault.py`
- Contract tests: none
- Acceptance:
  - `python3 -m unittest tests.test_sim_scn_fault` -> OK
  - Tests prove: in `lost_device`, Orion values are `stale` within 10 s, `orion_lost` raises 60 to 70 s after the loss and clears 60 to 70 s after the return, and `load_a` is null meanwhile; in `device_not_installed`, the `solar` group holds only its state, no solar alarm appears, and `load_a` stays valid; in `shunt_unsynced`, `soc_pct` is null in every message before the sync, `battery_low` and `battery_critical` never raise, and `low_voltage` raises when the voltage is driven low; in `pack_offline`, the mean voltage drop per amp after the event is larger than before and no `pack_offline` alarm is sent; in `cold_battery`, `battery_cold` raises below 5 °C and clears above 7 °C, and `battery_a` is never positive while the bank is at or below 0 °C (`orion_out_a` may be above 0, because the Orion still powers DC loads). Scenario ambient: the model's floor division stops the bank about 0.02 °C below ambient, so ambient must be above about 5.03 °C for the bank to warm past 5 °C, and above about 7.53 °C for `battery_cold` to clear (the reported whole degree must reach 8).
- Out of scope: changes to `sim/*.py`; a rule for `pack_offline`.

## Integration notes

| Touchpoint | Slices | Integrator checks |
|---|---|---|
| `telemetry/schema/registry.json` | S1 writes; all others read | No later slice edited it. If one needed a change, the change went through the orchestrator and S1's contract test still passes |
| Record form | Defined above; S4, S6, S8, S9 use | Every record that S8 and S6 produce in the `smoke` run passes `messages.check` and survives `parse(build(x)) == x` |
| Charger relay | S3 models; S10 scripts it and offers the controller hook | No M1 message reports the relay. Its state and event are added with the charger rules in M3 (PRD section 7) |
| Snapshot | S8 produces; S6 consumes | The runner (S10) wires `Twin.alarm_hook` to `Engine.update` with no adapter code that changes values |
| Backfill field set | S1 defines; S4 `reduce`; S9 uses | A backfilled record equals `reduce` of the live record with the same (`boot`, `seq`) |
| `Sink` protocol | S10 defines; S11 implements without importing it | `python3 -m sim run smoke --sink mqtt` with `TM_MQTT_HOST` unset fails with S11's error text, not a traceback |
| `sim/scenarios/` | S10 (`smoke`), S12, S13, S14 | `python3 -m sim list` shows 14 names |
| `docs/TELEMETRY.md` | S7 | `python3 -m telemetry doc \| diff - docs/TELEMETRY.md` is empty after all merges |
| CLAUDE.md | None | No slice changed it. The planner updated "Project commands" on 2026-12-25 with the owner's approval |
| `requirements.txt` | S2 creates; S11 uses | One pinned package. `python3 -m unittest tests.test_sim_mqtt_sink` passes without it installed |
| Public repository | All | `python3 scripts/secret_guard.py all` exits 0; no real hostname, label, or location in scenarios, golden files, or examples |
| Size limit | S4, S9, S12 to S14 | Largest message over all scenarios is at most 6,144 bytes |
| Notecard rules | S1, S4, S8, S9 | Over the `smoke` run: every message has `message` equal to its topic's message name, no message contains an array, and no top-level name is in `reserved_names` |
| Final | All | `FULL_SUITE_OK=1 python3 -m unittest discover tests 2>&1 \| tail -n 40` once; one re-run after fixes at most |
