# PLAN: cloud service, dashboard, and alerts (M2)

Status: revision 2, 2026-12-26. Build requested by the owner; see PROGRESS.md for state. The owner accepted every recommendation in decisions D1 to D12 on 2026-12-26 (section 3).

- Scope source: [MONITORING.md](../../MONITORING.md) sections 7, 8, 10, and 12; [PRD.md](../../PRD.md) ALM-4 to ALM-6, ALM-8, CLD-1 to CLD-5, TEL-1, TEL-3, TEL-4; [TELEMETRY_PLAN.md](../../TELEMETRY_PLAN.md) sections 5, 6, 7, and 10, called TP below.
- Message reference: [TELEMETRY.md](../../TELEMETRY.md). Code: `telemetry/` and `sim/` from M1.
- Integration branch: `claude/inspiring-curie-7261wx`. Base: `main`.
- Progress: [PROGRESS.md](PROGRESS.md).
- This file holds both the design (sections 4 to 9) and the slices (section 11). There is no separate design document.

Labels: [A] assumption, [P] proposal not yet confirmed, [V] needs verification in a vendor manual at build time.

## 1. Summary

- **What M2 builds:** one Python service that reads the trailer's MQTT messages, stores them in SQLite, raises the cloud's "trailer offline" alarm, sends alerts through Pushover, and serves a static dashboard with a JSON interface. Also: the broker configuration, certificate scripts, service units, a backup tool, and a deployment runbook.
- **What M2 does not do:** it does not provision the real server, domain, Cloudflare account, or Pushover account. The owner does that from the runbook. No real name, address, or credential enters this repository.
- **Data for the build:** the M1 simulator only. Every test injects its clock and replays simulator output.
- **Size:** 18 slices in 6 waves. 10 slices have an R2 review.
- **Owner input:** all 12 decisions in section 3 are answered. The owner accepted each recommendation, and the plan is written to them.

## 2. Findings in the documents

| # | Finding | Used in this plan |
|---|---|---|
| C1 | PRD TEL-2 says a message is at most 2,048 bytes. TP decision D17 raised the limit to 6,144 | 6,144, from `telemetry.messages.LIMIT`. PRD TEL-2 is an error to correct (slice S18) |
| C2 | MONITORING section 8: an emergency message "repeats at most 50 times and for at most 3 hours". With a 60 s repeat, 50 repeats last 50 minutes | Decision D6 |
| C3 | `counter_id` is only in `status`. Duplicates are keyed by (`counter_id`, `boot`, `seq`), but `minute` and `event` do not carry `counter_id` | The service keys a record with the device's current `counter_id` (rule I5) |
| C4 | ALM-8 needs a check from outside the server. CLD-3 says the server has no public web port | Decision D7: the server sends an outbound heartbeat to an external service, which notifies when the heartbeat stops |
| C5 | TP section 6 notifies for an alarm that the connect-time `status` lists as active. An `event` at QoS 1 can still be lost if the device restarts before it is acknowledged | Every live `status` is compared with the known alarms, not only the one sent at connect (rule A5) |
| C6 | TP section 10: the cloud reads version `v` and `v` - 1. Only version 1 exists | The service holds a set of accepted versions, now `{1}` |
| C7 | Phase 2 has no remote power command, but `in_mode` changes which charger rule applies. TP section 7 requires the control role for `in_mode` only from phase 3 | The control role is required for mode, thresholds, and acknowledgement from the start (D5) |
| C8 | The documents do not say whether a "cleared" alert is sent | Decision D6 |
| C9 | A retained `status` is sent again by the broker each time the service connects. It is not a new message from the trailer | A retained delivery never counts as "trailer seen" and never notifies (rules I4, A7) |

## 3. Decisions (all answered by the owner on 2026-12-26)

The owner accepted the recommendation in every row. The alternatives are kept for the record.

| # | Decision | Decided | Alternative, not chosen |
|---|---|---|---|
| D1 | Stack | Python 3.9+, one process. Standard library only for the web server (WSGI), SQLite, and HTTP calls. `paho-mqtt` for MQTT | Flask or FastAPI. More packages and memory; no need for one user |
| D2 | New packages | `PyJWT[crypto]>=2.8,<3`, for the Cloudflare login check. No other | A hand-written RSA check. Not recommended for security code |
| D3 | Dashboard | Static HTML, CSS, and JavaScript modules. No build step, no Node toolchain, no third-party JavaScript. Charts are drawn by a small canvas module in this repository | Vendored uPlot (MIT). Zoom and cursor for free, one third-party file to track |
| D4 | Broker login | One TLS listener. The device and the cloud service each present a certificate; the certificate's common name is the MQTT user. Topic permissions are listed one by one | A second, local listener with a password for the service |
| D5 | Roles | Cloudflare decides who may log in. A list of control addresses in the server's environment decides who has the control role; every other logged-in user has the view role. Mode, thresholds, event reports, and acknowledgement need control. Live view needs view | Roles in the database with an admin page |
| D6 | Pushover timing | Emergency: repeat every 60 s, expire after 3,000 s (50 repeats). If it expires with no acknowledgement and the alarm is still active, send a new one. Receipt polled every 30 s. One quiet "cleared" message when an alerted alarm clears. At most 30 messages per hour | Repeat every 216 s for the full 3 hours. No "cleared" message |
| D7 | Uptime check | The service calls a heartbeat address every 5 min while healthy. The owner chooses the external service; it notifies by email when calls stop | A probe from outside through a Cloudflare service login |
| D8 | Backup | Nightly: SQLite online backup, compressed, 7 local copies, then an upload command set on the server. The owner chooses the destination | Lightsail snapshots only. Simpler, but restores the whole server |
| D9 | Energy per day and per event | Differences of the device's lifetime totals (TP section 7), interpolated between the two nearest `status` messages. Marked "estimated" across an outage | Integrate the minute records |
| D10 | History kept | All minute records and events, no thinning (MONITORING section 10). Rejected messages: count, reason, and size only, newest 1,000 | Thin after one year |
| D11 | Where deployment stops | M2 ends with everything proven on a PC with simulated data, plus deployment files and a runbook. The owner deploys. Go-live checks are in section 10 | A later session deploys with the owner present |
| D12 | CLAUDE.md "Project commands" | Add the cloud lines in section 12 before the build starts | None |

## 4. Architecture

```mermaid
flowchart LR
  DEV[Trailer or simulator] -->|MQTT over TLS, client certificate| MOSQ[Mosquitto]
  MOSQ -->|7 outbound topics| ING[ingest]
  subgraph Service, one process
    ING --> DB[(SQLite)]
    ING --> BOOK[alarmbook]
    BOOK --> DB
    DB --> NOTE[notifier]
    DB --> QUERY[query, reports]
    QUERY --> WEB[WSGI app]
    WEB --> OUT[outbound]
  end
  OUT -->|in_live, in_thresholds, in_mode| MOSQ
  NOTE -->|HTTPS| PUSH[Pushover]
  USER[Browser] -->|Cloudflare Access and Tunnel| WEB
  Service -->|heartbeat| UP[External uptime service]
```

| Module | Does | Clock and network |
|---|---|---|
| `cloud/config.py` | Reads settings from the environment | None |
| `cloud/db.py` | Schema, migration, write lock | None |
| `cloud/ingest.py` | Checks, removes duplicates, stores | Clock is an argument |
| `cloud/alarmbook.py` | Alarm instances, notification decisions, trailer offline | Clock is an argument |
| `cloud/notifier.py` | Pushover state machine | Clock is an argument; transport is injected |
| `cloud/mqtt.py` | Broker connection of the service | Real network; client is injected in tests |
| `cloud/outbound.py` | Builds and tracks `in_*` requests | Clock is an argument |
| `cloud/query.py`, `cloud/reports.py` | Read side | Clock is an argument |
| `cloud/auth.py` | Cloudflare login check, roles | Clock and key fetch are injected |
| `cloud/web.py`, `cloud/api_*.py` | WSGI app and routes | None in the app; `web.serve` opens the socket |
| `cloud/service.py`, `cloud/__main__.py` | Wiring, threads, heartbeat, replay | The only place that reads the wall clock |
| `cloud/backup.py` | Backup and check | Wall clock for file names |
| `cloud/web/` | Static dashboard | Browser |

All state that must survive a restart is in SQLite, including alert state. Modules talk through the database and through `Fact` values (section 6), so slices can be built apart.

## 5. Database

SQLite, WAL mode. Numbers are the scaled integers of the M1 record form: `battery_v` 13.012 is `13012`. Times are integer UTC seconds. All SQL values are bound parameters. Column names come only from the registry.

| Table | Columns |
|---|---|
| `meta` | `name` TEXT primary key, `value` TEXT. Holds `schema`. Holds `alarm_start_<id>` (`counter_id`, `boot`, `uptime_s`, `raised_s`) for each open device instance, deleted when it closes; `push_sends` for the hourly send limit |
| `device` | `label` TEXT primary key, `counter_id`, `boot`, `uptime_s`, `mode` TEXT, `last_seen_s`, `status_text` TEXT, `status_time_s`, `status_received_s`, `config_text` TEXT, `config_received_s`, `boot_seen_s` |
| `boot_ref` | `label`, `counter_id`, `boot`, `time_s`, `uptime_s`; primary key (`label`, `counter_id`, `boot`). One certain time per boot |
| `minute` | `label`, `counter_id`, `boot`, `seq`, `time_s` (may be NULL), `placed` (1 if `time_s` was computed), `time_uncertain`, `uptime_s`, `window_s`, `mode` TEXT, `source` TEXT (`live` or `backfill`), `received_s`, the registry columns below, `alarms` TEXT (names, sorted, joined by commas), `not_valid` TEXT (JSON); primary key (`label`, `counter_id`, `boot`, `seq`); index (`label`, `time_s`) |
| `event` | `label`, `counter_id`, `boot`, `seq`, `time_s`, `placed`, `time_uncertain`, `uptime_s`, `event_name` TEXT, `source` TEXT, `late` (0 or 1), `received_s`, `body` TEXT (JSON of the event's other names); same primary key; index (`label`, `time_s`) |
| `totals` | `label`, `time_s`, `counter_id`, `boot`, `reset_count`, `solar_wh`, `orion_wh`, `load_wh`, `shunt_discharged_wh`, `shunt_charged_wh`; primary key (`label`, `time_s`) |
| `alarm` | `id` INTEGER primary key autoincrement, `label`, `name` TEXT, `origin` TEXT (`device` or `cloud`), `level` TEXT, `raised_s`, `value`, `threshold`, `fault_code`, `opened_by` TEXT (`event`, `status`, `cloud`, `backfill`), `cleared_s`, `cleared_by` TEXT (`event`, `status`, `cloud`, `backfill`), `hold_until_s`, `history` (1 = never notify), `ack_s`, `ack_by` TEXT, `ack_via` TEXT (`dashboard` or `pushover`), `push_state` TEXT, `push_sent_s`, `push_count`, `receipt` TEXT, `receipt_checked_s`, `push_note` TEXT; index (`label`, `cleared_s`) |
| `request` | `request` INTEGER primary key, `label`, `kind` TEXT, `body` TEXT, `by` TEXT, `sent_s`, `expires_s`, `result` TEXT, `answered_s` |
| `report` | `id` INTEGER primary key autoincrement, `label`, `name` TEXT, `start_s`, `stop_s`, `started_by` TEXT, `stopped_by` TEXT |
| `reject` | `id` INTEGER primary key autoincrement, `received_s`, `topic` TEXT, `reason` TEXT, `size`. The message text is not kept |

Registry columns of `minute`, in registry order: for a field whose `minute` is `"amm"`, three columns `<name>_avg`, `<name>_min`, `<name>_max`; for `"last"`, one column `<name>` (a bool is 0 or 1). Then `<group>_state` TEXT and `<group>_coverage` for `shunt`, `orion`, and `solar`. A `backfill_minute` fills only the columns it carries; the rest are NULL. When the registry gains a field, `db.open` adds its columns (TP section 10, rule 2).

`push_state` words: `none`, `pending`, `sent`, `repeat`, `acked`, `cancelled`, `failed`, `not_configured`.

## 6. Rules

### Facts

`ingest.handle` returns a list of `Fact(kind, record, live, new, late, retained)`:

- `kind`: the message name. `record`: the M1 record from `telemetry.messages.parse`.
- `live`: the message came on a live topic (`minute`, `status`, `event`, `live`, `config`).
- `new`: false for a duplicate that changed nothing.
- `late`: `live` is true, the record's time is certain (`time` is not None and `time_uncertain` is false), and `now_s - time > 300`.
- `retained`: the broker's retain flag on delivery.

### Ingest rules

| # | Rule |
|---|---|
| I1 | The topic must be `tm/<label>/<suffix>` with the configured label. Another label, or a topic under `in/`, is ignored without a reject row. An unknown suffix is rejected as `unknown_topic` |
| I2 | Rejected with a `reject` row and no fact: text that is not UTF-8 (`not_text`), longer than `messages.LIMIT` (`too_long`), not a JSON object (`not_json`), `message` not equal to the topic's message name (`wrong_message`), `v` not accepted (`unsupported_version`), or any FORM problem from `messages` (`bad_form`). A RANGE problem alone is accepted |
| I3 | `reject` keeps the newest 1,000 rows |
| I4 | A message that is accepted and not retained sets `device.last_seen_s = now_s`. `minute`, `status`, and `live` set `device.mode` |
| I5 | `status` sets `device.counter_id`. A record that arrives before any `status` is keyed with `counter_id` 0; the first `status` moves those rows to its `counter_id`, dropping a row that would collide |
| I6 | `minute` and `backfill_minute`: no row with the key, insert. A `backfill` row and a live message, replace. Any other case, ignore and report `new` false |
| I7 | `event` and `backfill_event`: the first copy wins. `source` is `live` or `backfill`; `late` as defined above |
| I8 | A record with `time` None is stored with `time_s` NULL. The first record or `status` of the same (`counter_id`, `boot`) with a certain time writes `boot_ref`. Then every NULL `time_s` of that boot becomes `time_ref - (uptime_ref - uptime_s)` with `placed` 1, at once and for records that arrive later |
| I9 | `status`: kept as `status_text` if (`boot`, `uptime_s`) is not older than the stored one, or `counter_id` changed. A `status` with a certain time also writes a `totals` row |
| I10 | `config`: kept as `config_text` if not older, by the same test |
| I11 | `live`: kept in memory only (`Ingest.live`, with its arrival time) |
| I12 | One message is one transaction |

### Alarm rules

An instance is one row of `alarm`. "Open" means `cleared_s` is NULL. There is at most one open instance per name.

| # | Rule |
|---|---|
| A1 | Live `alarm_raised`, new, not late: if no instance of that name is open, open one (`opened_by` `event`). `push_state` is `pending` for `warning` and `critical`, `none` for `information` |
| A2 | Live `alarm_cleared`, late or not, new: close the open instance of that name (`cleared_by` `event`, `cleared_s` = the event time, or `now_s` if the time is None), unless its (`boot`, `uptime_s`) is before the instance's start: the opening raise event, or the opening status's `uptime_s` - `active_s`. Times are not compared; after a `counter_id` change it always closes. If the clear's time is certain and before `raised_s`, `raised_s` becomes t - `active_s`. A clear that closes nothing is kept as history by A4 (b) and (c), and never notifies; if a status-closed instance spans it, a current clear changes nothing and a late one follows A4 (a) (amended 2026-12-26) |
| A3 | `alarm_raised` from backfill, or late: never opens and never notifies. If an open instance of that name has `opened_by` `status` and a later `raised_s`, set its `raised_s`, `value`, and `threshold` from the event |
| A4 | `alarm_cleared` at time t from backfill, or late, with r = t - `active_s`: (a) if an instance of that name has `cleared_by` `status` and `raised_s` <= t <= `cleared_s`, set `cleared_s` = t and `cleared_by` `backfill`. (b) Otherwise, if a closed instance of that name has `raised_s` within 120 s of r, do nothing. (c) Otherwise insert a closed instance with `history` 1, `opened_by` and `cleared_by` `backfill`, `push_state` `none`. Backfill never closes an open instance. A live or backfilled clear from before the open instance's start undoes an A3 change: `raised_s` returns to the reported start, and `value`, `threshold`, and `fault_code` become NULL (amended 2026-12-26) |
| A5 | `status`, live, not late, not retained, and the newest by I9: for each alarm it lists with no open instance, open one (`opened_by` `status`, `raised_s` = status time - `active_s`, level from the status), with `push_state` as in A1. For each open `device` instance it does not list, close it (`cleared_by` `status`), unless A6 holds it |
| A6 | Restart hold: a live `boot` event, or a `status` with a higher `boot` than `device.boot`, sets `hold_until_s = now_s + 900` on every open `device` instance. Until then A5 does not close it. A2 still closes it |
| A7 | A `status` that is late or retained updates the snapshot (I9) and does nothing under A5 |
| A8 | A fact with `new` false does nothing |
| A9 | Trailer offline: `tick(now_s)` opens a `cloud` instance named `trailer_offline`, level `warning`, when `now_s - max(device.last_seen_s, started_s) >= limit` and none is open. The limit is 900 s, or 1,200 s when `device.mode` is `storage`. `started_s` is when the service started. The next accepted, not retained message closes it (`cleared_by` `cloud`) |
| A10 | Acknowledgement sets `ack_s`, `ack_by`, `ack_via` once. It does not close the instance |

### Alert rules (Pushover)

Only instances with `history` 0 and level `warning` or `critical` are handled.

| # | Rule |
|---|---|
| P1 | `pending`, `critical`, open: send at priority 2 with `retry` 60 and `expire` 3000. Keep the receipt. State `repeat` |
| P2 | `pending`, `warning`, open: send at priority 0. State `sent` |
| P3 | `sent`, open, not acknowledged, `now_s - push_sent_s >= 1800`: send as P1. State `repeat` |
| P4 | `repeat`: read the receipt at most every 30 s. Acknowledged on the phone: acknowledge the instance (`ack_via` `pushover`), state `acked`. Expired, still open, not acknowledged: send again as P1 |
| P5 | `repeat` and the instance closes: cancel the receipt. State `cancelled` |
| P6 | `repeat` and the instance is acknowledged on the dashboard: cancel the receipt. State `acked`. An acknowledged `sent` instance never reaches P3 |
| P7 | `pending` and already closed: send one message at priority 0 that says raised and cleared. State `sent` |
| P8 | When an instance that reached `sent`, `repeat`, or `acked` closes, send one message at priority -1 that says cleared (D6) |
| P9 | Pushover settings missing: state `not_configured`, nothing sent. The dashboard shows a notice. When the service next starts with settings, still-open, unacknowledged alarms in `not_configured` are queued again (amended 2026-12-26) |
| P10 | Network error or a 5xx answer: try again after 10, 30, and 60 s, then every 300 s. A 429 answer (quota): try again every 3,600 s while the alarm is open and unacknowledged. Any other 4xx answer: state `failed`, with the answer's error words in `push_note`. When the service next starts, still-open, unacknowledged `failed` alarms are queued again; one with a message already accepted returns to `sent` or `repeat`, so that message is not repeated (amended 2026-12-26) |
| P11 | At most 30 sends in any 3,600 s. Further sends wait |
| P12 | Text: title "Trailer: <alarm name in words> (<level>)"; body with the value, the threshold, their unit from the registry, and the UTC time. No device label, no location |

Pushover interface [V, check the Pushover API page at build time]: `POST https://api.pushover.net/1/messages.json`; `GET https://api.pushover.net/1/receipts/<receipt>.json`; `POST https://api.pushover.net/1/receipts/<receipt>/cancel.json`. No callback address is used (MONITORING section 8).

### Request rules

| # | Rule |
|---|---|
| R1 | A request number is `max(last request + 1, now_s)`. It stays unique if the database is restored |
| R2 | `in_mode` and `in_thresholds` expire 300 s after sending; `in_live` after 60 s |
| R3 | Checked before sending: the mode is a registry mode and is not `bypass` (`not_allowed`); `messages.check("in_thresholds", record)` is empty. A failed check is answered to the browser and nothing is published |
| R4 | `in_live` is published at most once per 60 s. A request inside that time gets the last request number back |
| R5 | Answers: a `config` whose `request` matches gives its `result`. A `mode_changed` event whose `request` matches gives `applied`. A `request_rejected` event gives its `result`. For `in_live`, the first `live` message after sending gives `applied` |
| R6 | No answer 60 s after `expires_s`: result `no_answer`. Publish failed: `not_sent` |

## 7. Web interface

Every path needs a login (section 8). Responses are JSON objects. Numbers from telemetry are scaled integers with a `decimals` count beside them, or the device's own message as it was sent. A `POST` needs `Content-Type: application/json`, the header `X-TM-Request: 1`, a body of at most 16 KB, and, if `Origin` is present, the same host as `Host`.

| Method and path | Role | Result |
|---|---|---|
| `GET /api/me` | view | `email`, `role`, `notices` (words such as `alerts_not_configured`, `dev_login`, `broker_down`) |
| `GET /api/now` | view | `now_s`, `link` (`last_seen_s`, `age_s`, `offline`), `mode`, `status` (the stored message), `status_age_s`, `live` (the newest live message, or null if older than 15 s), `alarms` (open instances), `requests_open` |
| `GET /api/trend?range=24h\|7d\|30d&fields=a,b` | view | `bucket_s` (60, 600, 3600), `t` (list of bucket start times), `fields`: name to `unit`, `decimals`, and lists `avg`, `min`, `max` or `last`, with null for an empty bucket. An average is weighted by `window_s` |
| `GET /api/alarms?state=open\|all&limit=n&before=id` | view | `alarms`: instances, newest first |
| `GET /api/events?limit=n&before_s=t` | view | `events`, newest first |
| `GET /api/health` | view | Device states, ages, and coverage from the newest minute record; `plc` and `system` from the status; `boot`; counts of rows, rejects by reason, and missing `seq` numbers in the last 24 h |
| `GET /api/config` | view | `config` (the stored message), `alarms`: registry name to `unit`, `decimals`, `lo`, `hi`, `settable`, `level`; `modes` |
| `GET /api/requests?limit=n` | view | `requests`, newest first |
| `POST /api/live` | view | `request` |
| `POST /api/mode` body `{"mode": word}` | control | `request`, or 422 with `error` |
| `POST /api/thresholds` body `{"thresholds": {...}}` in engineering units, as in `in_thresholds` | control | `request`, or 422 with `error` and `problems` |
| `POST /api/alarms/<id>/ack` | control | `acked` (false if it was already acknowledged) |
| `GET /api/reports` | view | `reports` |
| `POST /api/reports` body `{"name": text}` | control | `id`. 409 if a report is open |
| `POST /api/reports/<id>/stop` | control | `id` |
| `GET /api/reports/<id>` | view | Section 9 |
| `GET /api/energy?days=n&tz_min=m` | view | Per local day: `solar_wh`, `orion_wh`, `load_wh`, `estimated` |

Errors: 400 `bad_request`, 401 `no_login`, 403 `forbidden`, 404 `not_found`, 409 `conflict`, 422 with a word, 500 `internal`. A 500 answer never holds exception text.

Dashboard views (CLD-1, CLD-2): Now, Trends, Alarms, Health, Reports, Settings. The page polls `/api/now` every 5 s while visible and sends `POST /api/live` every 240 s while the Now view is visible. An unknown or stale SOC is shown as "unknown", never as 0 (MON-3). A value listed in `not_valid` shows its state word.

## 8. Security

| Item | Design |
|---|---|
| Web bind | Loopback only. `web.serve` refuses any other address. Cloudflare Tunnel is the only path in |
| Login | Header `Cf-Access-Jwt-Assertion`, checked on every request: RS256, key from `https://<team>.cloudflareaccess.com/cdn-cgi/access/certs`, issuer `https://<team>.cloudflareaccess.com`, audience = the application's tag, not expired (30 s allowed), `email` present [V, check the Cloudflare page at build time] |
| Keys | Cached for 3,600 s. An unknown key ID causes one fetch, at most one per 60 s |
| Roles | D5 |
| Development login | `TM_AUTH_DEV_EMAIL` turns the Cloudflare check off and uses that address. `/api/me` then has the notice `dev_login`, and `python3 -m cloud check-env` fails |
| Browser | `Content-Security-Policy: default-src 'self'; frame-ancestors 'none'`; no inline script or style; no address outside the site in any static file; `X-Content-Type-Options: nosniff`; `Referrer-Policy: no-referrer`; `Cache-Control: no-store` on `/api/` |
| Static files | Served from a list made at start. A path outside the list is 404 |
| Broker | D4. The device may write its seven outbound topics and read `tm/<label>/in/#`. The service may read `tm/#` and write `tm/+/in/#`. No anonymous login |
| Trailer | The service can publish only `in_live`, `in_thresholds`, and `in_mode`, built by `telemetry.messages`. Nothing in M2 can switch power equipment (TEL-3) |
| Settings | From the environment or a file outside the repository. Names in section 12. Error text and logs never hold the broker host, the team name, or a credential |

## 9. Event report and energy

Totals at time T (D9): take the `totals` rows nearest before (a) and after (b). Value = a + (b - a) x (T - t_a) // (t_b - t_a). If one side is missing, use the other. `estimated` is true if a side is missing or t_b - t_a > 900. Energy between T0 and T1 is the sum over consecutive rows, from the value at T0 to the value at T1, of the difference; where `reset_count` changes or a total falls, the later value is added whole.

`GET /api/reports/<id>` for a report from `start_s` to `stop_s` (or now, if open):

| Name | From |
|---|---|
| `duration_s`, `open` | The report row |
| `load_wh`, `solar_wh`, `orion_wh`, `estimated` | Totals, as above |
| `load_a_avg`, `load_a_peak` | Minute rows: average of `load_a_avg` weighted by `window_s`; largest `load_a_max` |
| `load_w_avg` | `load_wh` x 3600 // `duration_s` |
| `soc_start`, `soc_end` | `soc_pct` of the minute rows nearest the two times; null if none within 600 s |
| `minutes_present`, `minutes_expected` | Sum of `window_s` // 60 against `duration_s` // 60 |

Report names stay in the database (MONITORING section 10).

## 10. Go-live checks (owner, after M2)

Not part of the build. The runbook (slice S16) gives the steps.

1. Pushover license bought; phone set to sound in silent mode (DECISIONS section 2).
2. `python3 -m cloud check-env` passes on the server.
3. Memory of the service, Mosquitto, and the tunnel program measured against 512 MB (MONITORING section 8).
4. A simulator run through the real broker with a real client certificate shows on the dashboard.
5. A second client certificate cannot write the first one's topics, and cannot write under `in/`.
6. A test critical alarm repeats on the phone until acknowledged, and the dashboard shows the acknowledgement.
7. The heartbeat service notifies when the service is stopped.
8. One backup is restored to a scratch file and passes its check.

## 11. Slices

### Rules for every slice

1. Read CLAUDE.md, your slice, and the sections of this file that your slice names. Read `docs/TELEMETRY.md` when your slice handles messages. Nothing else.
2. Python 3.9+. Tests use `unittest`, never the network, and never the wall clock. A clock is a value `now_s` or a callable passed in. Only `cloud/service.py`, `cloud/mqtt.py`, `cloud/backup.py`, and `web.serve` may read the wall clock.
3. Storage and calculation use integers. No floating point in `cloud/*.py`, except where JSON from a browser is turned into message text (slice S9).
4. SQL values are bound parameters. A table or column name in SQL text comes from a constant or from the registry, never from a request.
5. This repository is public. Use invented values only: label `demo1`, addresses under `example.com`. No hostname, address, serial number, location, or credential.
6. The secret guard flags lines that pair a name containing `key`, `token`, `secret`, `pass`, `pwd`, or `credential` with a quoted value. Do not write such pairs. Where an outside interface needs such a name (Pushover's `token`, a key ID), hold the test value in a variable with a neutral name. If the guard blocks a commit, stop and report. Never mark a line as allowed.
7. Before the tests: `python3 -m pip install -r requirements.txt`. A test that needs a missing package fails; it does not skip.
8. Tests: `python3 -m unittest tests.<name> 2>&1 | tail -n 40`, once, after the final change.
9. A database in a test is `cloud.db.open(":memory:")` or a file in a temporary directory.
10. Every acceptance line is a command. "OK" means the unittest summary line ends in `OK`.

### Waves

| Wave | Slices |
|---|---|
| 1 | S1, S2, S3 |
| 2 | S4, S5, S6 |
| 3 | S7, S8, S9 |
| 4 | S10, S11, S12 |
| 5 | S13, S14, S15 |
| 6 | S16, S17, S18 |

### S1. Database

- Goal: Create and migrate the SQLite schema of section 5, with the write lock and the small helpers that several modules share.
- Files: `cloud/__init__.py` (empty), `cloud/db.py`, `tests/test_cloud_db.py`
- Interfaces (exposes):
  - `db.SCHEMA` (1). `db.open(path, reg=None) -> sqlite3.Connection`: WAL (not for `:memory:`), `busy_timeout` 5000, `row_factory = sqlite3.Row`, `check_same_thread=False`; creates the tables; adds registry columns that are missing; refuses a database whose `schema` is higher than `db.SCHEMA`.
  - `db.minute_columns(reg) -> list of (column, field name, part)`; `part` is `"avg"`, `"min"`, `"max"`, or `"last"`.
  - `db.write(conn)`: a context manager. It takes one lock for the whole process, runs `BEGIN IMMEDIATE`, and commits, or rolls back on an exception. It may be entered again by the thread that holds it.
  - `db.device(conn, label) -> sqlite3.Row`, creating the row if needed.
  - `db.ack_alarm(conn, alarm_id, by, via, now_s) -> bool` (rule A10; false if not found or already acknowledged).
  - `db.reject(conn, now_s, topic, reason, size)` (rule I3).
- Depends on: none
- Wave: 1
- Model: opus
- Review tier: R2 (shared contract for every later slice)
- Test targets: `tests/test_cloud_db.py`
- Contract tests: `tests/test_cloud_db.py`
- Acceptance:
  - `python3 -m unittest tests.test_cloud_db` -> OK
  - `python3 -c "from cloud import db; from telemetry import registry as r; print(len(db.minute_columns(r.load())))"` -> `39`
  - Tests prove: every table and column of section 5 exists; `open` twice on one file changes nothing; a registry with one more minute field adds its columns and keeps the rows; a higher `schema` is refused; `write` rolls back on an exception and can be nested; two threads that write do not fail with "database is locked"; `ack_alarm` acknowledges once; `reject` keeps 1,000 rows.
- Out of scope: any rule of section 6 besides A10 and I3.

### S2. Settings and project layout

- Goal: Read the service's settings from the environment, and add the package pin, the ignore rules, and the example settings file.
- Files: `cloud/config.py`, `tests/test_cloud_config.py`, `requirements.txt`, `.gitignore`, `deploy/cloud.env.example`
- Interfaces (exposes):
  - `config.load(environ) -> Settings`, a NamedTuple: `label`, `db_path`, `bind_host` (default `127.0.0.1`), `bind_port` (default 8080), `mqtt_host`, `mqtt_port` (default 8883), `mqtt_ca`, `mqtt_cert`, `mqtt_cert_private`, `access_team`, `access_aud`, `control_emails` (tuple, lower case), `dev_email`, `pushover_app`, `pushover_user`, `heartbeat_url`, `backup_dir`, `backup_upload`. Absent optional values are None.
  - Environment names: `TM_DEVICE_LABEL`, `TM_CLOUD_DB`, `TM_CLOUD_BIND` (`host:port`), `TM_MQTT_HOST`, `TM_MQTT_PORT`, `TM_MQTT_CA`, `TM_MQTT_CERT`, `TM_MQTT_CERT_PRIVATE`, `TM_ACCESS_TEAM`, `TM_ACCESS_AUD`, `TM_CONTROL_EMAILS` (commas), `TM_AUTH_DEV_EMAIL`, `TM_PUSHOVER_APP`, `TM_PUSHOVER_USER`, `TM_HEARTBEAT_URL`, `TM_BACKUP_DIR`, `TM_BACKUP_UPLOAD`.
  - `config.ConfigError(ValueError)`: text names the variable, never its value.
  - `config.problems(settings, live=True) -> list of words` for `check-env`: `dev_login`, `no_login_check`, `no_alerts`, `no_heartbeat`, `no_backup`, `no_control_user`.
- Depends on: none
- Wave: 1
- Model: sonnet
- Review tier: R1
- Test targets: `tests/test_cloud_config.py`
- Contract tests: none
- Acceptance:
  - `python3 -m unittest tests.test_cloud_config` -> OK
  - `grep -c "^PyJWT\[crypto\]>=2.8,<3" requirements.txt` -> 1
  - `grep -cx "\*.db" .gitignore` -> 1
  - `python3 scripts/secret_guard.py all` -> exit 0
  - Tests prove: required names (`TM_DEVICE_LABEL`, `TM_CLOUD_DB`) raise `ConfigError` when absent; the label accepts only letters, digits, `_`, and `-`; the bind host must be `127.0.0.1`, `::1`, or `localhost`; `TM_MQTT_CERT` and `TM_MQTT_CERT_PRIVATE` are set together or not at all; `TM_ACCESS_TEAM` and `TM_ACCESS_AUD` likewise; no error text holds a value; every name above is in `deploy/cloud.env.example` with a `YOUR_...` placeholder.
- Content: `.gitignore` gains `*.db`, `*.db-wal`, `*.db-shm`, `backups/`. `requirements.txt` gains the PyJWT line with a comment that only the cloud service needs it.
- Out of scope: CLAUDE.md, reading settings files (the service unit loads the environment).

### S3. Login check and roles

- Goal: Check the Cloudflare Access login on each request and give the user a role (section 8).
- Files: `cloud/auth.py`, `tests/test_cloud_auth.py`
- Interfaces (exposes):
  - `auth.Denied(Exception)` with `.word` (`no_login` or `forbidden`).
  - `auth.Access(team, aud, fetch=None, clock=None)`: `.email(headers) -> str` (lower case) or raises `Denied("no_login")`. `headers` is a dict with lower-case names. `fetch(url) -> str` returns the key set; the default uses `urllib` with a 5 s limit. `clock() -> int`.
  - `auth.Dev(email)`: `.email(headers) -> str`, always the given address.
  - `auth.Gate(verifier, control_emails)`: `.identify(headers) -> Identity(email, role)`; `.dev -> bool`; `.require(identity, role)` raises `Denied("forbidden")` when a view user needs control.
- Depends on: none
- Wave: 1
- Model: opus
- Review tier: R2 (security)
- Test targets: `tests/test_cloud_auth.py`
- Contract tests: `tests/test_cloud_auth.py`
- Acceptance:
  - `python3 -m pip install "PyJWT[crypto]>=2.8,<3"` then `python3 -m unittest tests.test_cloud_auth` -> OK
  - Tests make an RSA key pair in memory and prove: a good login gives the address; refused: no header, wrong audience, wrong issuer, expired by more than 30 s, signed by another key, algorithm `none`, algorithm `HS256` with the public key as the shared value, no `email`; the key set is fetched once for many requests and again after 3,600 s; an unknown key ID fetches again, but not twice within 60 s; a fetch failure gives `no_login` and no exception text that holds the team name; a control address has role `control` whatever its letter case, any other address `view`.
- Out of scope: HTTP handling (S6), settings (S2).

### S4. Ingest

- Goal: Check each MQTT message, remove duplicates, place uncertain times, and store it (section 6, facts and rules I1 to I12).
- Files: `cloud/ingest.py`, `tests/test_cloud_ingest.py`
- Interfaces:
  - Consumes: `cloud.db` (S1); `telemetry.messages.parse`, `check`, `LIMIT`, `KINDS`; `telemetry.registry`.
  - Exposes: `ingest.Fact` (section 6); `ingest.VERSIONS = (1,)`; `ingest.Ingest(conn, label, reg=None)`; `.handle(topic, text, retain, now_s) -> list of Fact` (`text` is `str`, or None if the payload was not UTF-8); `.live -> (record, received_s) or None`.
- Depends on: S1
- Wave: 2
- Model: opus
- Review tier: R2 (data integrity)
- Test targets: `tests/test_cloud_ingest.py`
- Contract tests: `tests/test_cloud_ingest.py`
- Acceptance:
  - `python3 -m unittest tests.test_cloud_ingest` -> OK
  - Tests build messages with `telemetry.messages.build` from the golden records in `telemetry/vectors/` and prove one test or more for each of I1 to I12, including: the same `minute` twice gives one row and `new` false; backfill then live gives `source` `live` with every column filled; live then backfill keeps the live row; records before the first `status` are re-keyed; three records with `time` None are placed when a certain record of the same boot arrives, and a fourth that arrives later is placed at once; an older `status` does not replace a newer one, but one with a new `counter_id` does; a retained message does not change `last_seen_s`; a 6,145-byte message is rejected; `late` is true at 301 s and false at 300 s; a message with an unknown name is accepted; an unsynchronized shunt stores `soc_pct` as NULL, not 0.
  - `python3 -c "from sim import runner, scenario, sinks; from cloud import db, ingest; s=sinks.MemorySink(); runner.run(scenario.load('smoke'), s); c=db.open(':memory:'); i=ingest.Ingest(c,'demo1'); [i.handle(m.topic.replace(m.topic.split('/')[1],'demo1',1), m.text, m.retain, 0) for m in s.messages]; print(c.execute('select count(*) from reject').fetchone()[0])"` -> `0`
- Out of scope: alarm instances, notifications, MQTT.

### S5. Broker connection of the service

- Goal: Connect the service to the broker over TLS, subscribe to the device's outbound topics, and publish requests.
- Files: `cloud/mqtt.py`, `tests/test_cloud_mqtt.py`
- Interfaces:
  - Consumes: `Settings` names `label`, `mqtt_host`, `mqtt_port`, `mqtt_ca`, `mqtt_cert`, `mqtt_cert_private` (pass any object with these attributes); `telemetry.registry` topics.
  - Exposes: `mqtt.MqttError(ValueError)`; `mqtt.Client(settings, on_message, client_factory=None)`; `.start()`; `.stop()`; `.connected -> bool`; `.publish(topic, text) -> bool` (QoS 1; false when not connected). `on_message(topic, text, retain)` is called from the network thread; `text` is None when the payload is not UTF-8.
- Depends on: none (reads the `Settings` names from this slice text)
- Wave: 2
- Model: opus
- Review tier: R1
- Test targets: `tests/test_cloud_mqtt.py`
- Contract tests: none
- Acceptance:
  - `python3 -m unittest tests.test_cloud_mqtt` -> OK
  - Tests use a fake paho-mqtt 2.x client (callback API version 2) and prove: TLS is always set, with the certificate check required; client ID `tm-cloud` with a persistent session; after each connect it subscribes at QoS 1 to exactly the seven outbound topics of the registry under the label, and not to `in/`; `publish` refuses a topic that is not `tm/<label>/in/...`; a refused connection raises `MqttError` whose text holds no host name; `stop` disconnects; the tests pass without `paho-mqtt` installed.
- Notes: `sim/mqtt_sink.py` shows the M1 pattern for TLS settings, fixed error text, and the fake client. Do not import it.
- Out of scope: message content, the database.

### S6. Web core

- Goal: A WSGI application with routing, login, role checks, the browser rules of sections 7 and 8, and static files.
- Files: `cloud/web.py`, `tests/test_cloud_web.py`
- Interfaces:
  - Consumes: `auth.Gate`, `auth.Denied` (S3).
  - Exposes: `web.Request` NamedTuple (`method`, `path`, `params`, `query`, `body`, `email`, `role`); `web.Error(status, word, extra=None)`; a route is `(method, pattern, role, handler)` with patterns such as `/api/alarms/<id>/ack`, where `<id>` matches digits only; `handler(request) -> dict` or `(status, dict)`; `web.App(routes, gate, static_dir)`, a WSGI callable; `web.serve(app, host, port)`, a threaded `wsgiref` server that raises `ValueError` for a host other than `127.0.0.1`, `::1`, or `localhost`.
- Depends on: S3
- Wave: 2
- Model: opus
- Review tier: R2 (security)
- Test targets: `tests/test_cloud_web.py`
- Contract tests: `tests/test_cloud_web.py`
- Acceptance:
  - `python3 -m unittest tests.test_cloud_web` -> OK
  - Tests call the app with a WSGI environment, no socket, and prove: no login gives 401 for `/api/...`, for `/`, and for a static file; a view user on a control route gets 403; a `POST` without `X-TM-Request`, with another content type, with a body over 16 KB, with a body that is not a JSON object, or with an `Origin` of another host is refused and the handler is not called; a handler exception gives 500 `internal` with no exception text; `web.Error` gives its status and word; every response has the headers of section 8; `/` serves `index.html`; `/../cloud/db.py`, an encoded form of it, and a file added after start give 404; a `.js` file has a JavaScript content type; `HEAD` and unknown methods are handled without a traceback; `serve` refuses `0.0.0.0`.
- Out of scope: the routes themselves, the dashboard files.

### S7. Alarm book

- Goal: Keep alarm instances from facts, decide which ones notify, and raise "trailer offline" (rules A1 to A10).
- Files: `cloud/alarmbook.py`, `tests/test_cloud_alarmbook.py`
- Interfaces:
  - Consumes: `cloud.db` (S1), `ingest.Fact` (S4), `telemetry.registry`.
  - Exposes: `alarmbook.Book(conn, label, started_s, reg=None)`; `.observe(fact, now_s)`; `.tick(now_s)`; `alarmbook.OFFLINE = "trailer_offline"`.
- Depends on: S1, S4
- Wave: 3
- Model: opus
- Review tier: R2 (alert correctness; PRD ALM-4, ALM-6)
- Test targets: `tests/test_cloud_alarmbook.py`
- Contract tests: `tests/test_cloud_alarmbook.py`
- Acceptance:
  - `python3 -m unittest tests.test_cloud_alarmbook` -> OK
  - Tests feed messages through `ingest.Ingest` and prove one test or more for each of A1 to A10, including: a raise then a clear gives one closed instance; a raise on a backfill topic gives no instance with `push_state` `pending`; a live raise 301 s late does not notify; a connect `status` with an unknown active alarm opens one `pending` instance, and the same `status` again opens nothing; an alarm absent from a newer `status` is closed; after a `boot` event an absent alarm stays open for 900 s and is closed by the first `status` after that; a second live raise of an open alarm opens nothing; an `information` alarm has `push_state` `none`; offline opens at 900 s, at 1,200 s in storage mode, not before `started_s` + limit, and closes on the next message; a retained `status` does not close it; the sequence "raised live, outage, cleared in the outage" ends with the instance closed at the backfilled time and no new `pending`.
- Out of scope: sending anything (S10), HTTP.

### S8. Read side

- Goal: The queries and `GET` routes for the Now, Trends, Alarms, Health, and Settings views (section 7).
- Files: `cloud/query.py`, `cloud/api_read.py`, `tests/test_cloud_query.py`, `tests/test_cloud_api_read.py`
- Interfaces:
  - Consumes: `cloud.db` (S1), `web.Request`, `web.Error` (S6), the route form of S6, `ingest.Ingest.live` (S4), `telemetry.registry`.
  - Exposes: `query.now(conn, label, now_s, live=None)`, `query.trend(conn, label, now_s, range_word, fields)`, `query.alarms(conn, label, state, limit, before)`, `query.events(conn, label, limit, before_s)`, `query.health(conn, label, now_s)`, `query.config(conn, label)`, `query.requests(conn, label, limit)`, each returning the dict of section 7; `api_read.routes(conn, label, clock, ingest, notices) -> list of routes` for `/api/me`, `/api/now`, `/api/trend`, `/api/alarms`, `/api/events`, `/api/health`, `/api/config`, `/api/requests`. `clock() -> int`; `notices() -> list of words`.
- Depends on: S1, S4, S6
- Wave: 3
- Model: opus
- Review tier: R1
- Test targets: `tests/test_cloud_query.py`, `tests/test_cloud_api_read.py`
- Contract tests: `tests/test_cloud_api_read.py` (the dashboard slices rely on these shapes)
- Acceptance:
  - `python3 -m unittest tests.test_cloud_query tests.test_cloud_api_read` -> OK
  - Tests fill a database through `ingest.Ingest` and prove: `now` reports `offline` from an open `trailer_offline` instance and gives `live` null when it is older than 15 s; a trend bucket's average is weighted by `window_s`, its minimum is the least minimum, its maximum the greatest maximum; an empty bucket is null, not 0; rows with NULL `time_s` are left out; `range` words give 1,440, 1,008, and 720 buckets; an unknown field or range gives 400; `limit` is capped at 500; `health` counts missing `seq` numbers; `config` lists 19 alarms with their ranges; every route has role `view`; each result passes `json.dumps`.
- Out of scope: `POST` routes, reports, energy.

### S9. Requests to the trailer

- Goal: Build, publish, and track `in_live`, `in_thresholds`, and `in_mode`, and serve the `POST` routes for them and for acknowledgement (rules R1 to R6).
- Files: `cloud/outbound.py`, `cloud/api_write.py`, `tests/test_cloud_outbound.py`, `tests/test_cloud_api_write.py`
- Interfaces:
  - Consumes: `cloud.db` and `db.ack_alarm` (S1), `ingest.Fact` (S4), the route form of S6, `telemetry.messages.build`, `parse`, `check`, `topic`.
  - Exposes: `outbound.Outbound(conn, label, publish, reg=None)` with `publish(topic, text) -> bool`; `.send_mode(mode, by, now_s) -> int`; `.send_thresholds(thresholds_text, by, now_s) -> int` (`thresholds_text` is the JSON text of the browser's `thresholds` object); `.send_live(by, now_s) -> int`; `.observe(fact, now_s)`; `.tick(now_s)`; `outbound.Refused(ValueError)` with `.word` and `.problems`; `api_write.routes(conn, label, clock, outbound) -> list of routes` for `/api/live`, `/api/mode`, `/api/thresholds`, `/api/alarms/<id>/ack`.
- Depends on: S1, S4, S6
- Wave: 3
- Model: opus
- Review tier: R2 (the only path from a browser to the trailer)
- Test targets: `tests/test_cloud_outbound.py`, `tests/test_cloud_api_write.py`
- Contract tests: `tests/test_cloud_api_write.py`
- Acceptance:
  - `python3 -m unittest tests.test_cloud_outbound tests.test_cloud_api_write` -> OK
  - Tests prove one test or more for each of R1 to R6, and: each published text equals `messages.build` of a record that passes `messages.check`, on the topic from `messages.topic`; `bypass` and an unknown mode publish nothing; a threshold outside its accepted range, an unknown alarm, a wrong type, and extra names publish nothing and return the problems; a threshold given as `35.0` is published as the registry's decimals require; the roles are as in section 7; the acknowledge route returns `acked` false the second time and 404 for an unknown ID; each request row holds the user's address; no route can publish to a topic outside `tm/<label>/in/`.
- Notes: the registry defines no power command. Do not add one. `tm/<id>/in/command` is reserved for phase 3 and must not be used.
- Out of scope: Pushover, the dashboard.

### S10. Alerts

- Goal: Send, repeat, acknowledge, and cancel Pushover alerts from the `alarm` table (rules P1 to P12).
- Files: `cloud/notifier.py`, `tests/test_cloud_notifier.py`
- Interfaces:
  - Consumes: `cloud.db` and `db.ack_alarm` (S1), the `alarm` columns of section 5, `telemetry.registry` (units and decimals for the text).
  - Exposes: `notifier.Notifier(conn, label, app, user, transport=None, reg=None)`; `.tick(now_s)`; `.configured -> bool`; `transport(method, url, form) -> (status, dict)`, where the default uses `urllib` with a 10 s limit and never raises (a network error is status 0); `notifier.text(row, reg) -> (title, body)`.
- Depends on: S1, S7
- Wave: 4
- Model: opus
- Review tier: R2 (alert delivery; PRD ALM-5)
- Test targets: `tests/test_cloud_notifier.py`
- Contract tests: none
- Acceptance:
  - `python3 -m unittest tests.test_cloud_notifier` -> OK
  - Tests use a fake transport and a stepped clock and prove one test or more for each of P1 to P12, including: a critical alarm sends priority 2 with `retry` 60 and `expire` 3000; a warning sends priority 0, then priority 2 at 1,800 s, and not if it was acknowledged or closed first; a phone acknowledgement sets `ack_via` `pushover`; a dashboard acknowledgement cancels the receipt; a closed alarm cancels the receipt and sends one priority -1 message; an expired receipt on an open alarm sends again; a receipt is never read twice within 30 s; a 500 answer is tried again on the stated schedule and a 400 answer is not; the 31st send in an hour waits; nothing is sent for `history` 1, `information`, or missing settings; no text holds the label; state survives a new `Notifier` on the same database.
- Out of scope: deciding which alarms notify (S7).

### S11. Event reports and energy

- Goal: Start and stop an event report, compute its summary, and give energy per day (section 9).
- Files: `cloud/reports.py`, `cloud/api_reports.py`, `tests/test_cloud_reports.py`, `tests/test_cloud_api_reports.py`
- Interfaces:
  - Consumes: `cloud.db` (S1), the route form of S6.
  - Exposes: `reports.total_at(conn, label, name, t) -> (value or None, estimated)`; `reports.energy(conn, label, t0, t1) -> dict`; `reports.start(conn, label, name, by, now_s) -> int`; `reports.stop(conn, report_id, by, now_s)`; `reports.summary(conn, report_id, now_s) -> dict`; `reports.daily(conn, label, now_s, days, tz_min) -> list`; `reports.Conflict(ValueError)`; `api_reports.routes(conn, label, clock) -> list of routes` for the five report and energy paths of section 7.
- Depends on: S1, S6
- Wave: 4
- Model: opus
- Review tier: R1
- Test targets: `tests/test_cloud_reports.py`, `tests/test_cloud_api_reports.py`
- Contract tests: `tests/test_cloud_api_reports.py`
- Acceptance:
  - `python3 -m unittest tests.test_cloud_reports tests.test_cloud_api_reports` -> OK
  - Tests prove: interpolation between two `totals` rows is exact for a known case; a gap over 900 s sets `estimated`; a change of `reset_count` adds the later value whole; a second open report gives `Conflict` and 409; the name is limited to 80 characters; `soc_start` is null when no minute row is within 600 s; `minutes_present` shows a gap; `daily` splits at local midnight for `tz_min` of -300 and 0; `days` is capped at 366; start and stop need control.
- Out of scope: automatic event reports (release 3).

### S12. Dashboard shell and the Now, Alarms, and Health views

- Goal: The static page, its navigation and fetch layer, and three views.
- Files: `cloud/web/index.html`, `cloud/web/style.css`, `cloud/web/app.js`, `cloud/web/api.js`, `cloud/web/format.js`, `cloud/web/views/now.js`, `cloud/web/views/alarms.js`, `cloud/web/views/health.js`, `tests/test_cloud_static.py`
- Interfaces:
  - Consumes: the `GET` results of section 7 (S8) and `POST /api/live`, `POST /api/alarms/<id>/ack` (S9).
  - Exposes: a view is a module `views/<name>.js` that exports `mount(element, context)` and `unmount()`. `context` has `api.get(path)`, `api.post(path, body)` (adds the headers of section 7), `me` (`email`, `role`), and `format`. `app.js` lists the six views `now`, `trends`, `alarms`, `health`, `reports`, `settings`, loads each with `import()` when chosen, and shows "not available" if the module is missing. `format.js` exports `value(scaled, decimals, unit)` and `age(seconds)`; a null value gives "unknown".
- Depends on: S6, S8, S9
- Wave: 4
- Model: opus
- Review tier: R1
- Test targets: `tests/test_cloud_static.py`
- Contract tests: `tests/test_cloud_static.py` (S14 must pass it unchanged)
- Acceptance:
  - `python3 -m unittest tests.test_cloud_static` -> OK
  - The test walks every file under `cloud/web/` and proves: every local file that an HTML, CSS, or JavaScript file names exists; no file holds `http://`, `https://`, or `//` followed by a host; `index.html` has no inline script, no inline style, and no event attribute; no JavaScript file uses `innerHTML`, `outerHTML`, `document.write`, or `eval`; every view named in `app.js` that exists exports `mount` and `unmount`; when `node` is on the path, `node --check` passes for each `.js` file (when it is not, that one check is skipped).
  - Now view: SOC, runtime, load, battery voltage and current, each charge source, AC source, mode, link age, open alarms, and the offline state; a value in `not_valid` shows its state word; `soc_pct` null shows "unknown". Alarms view: open and past instances, with an acknowledge button for the control role only. Health view: the `/api/health` content.
  - The page works at a phone width of 360 px with no horizontal scroll.
- Out of scope: charts, settings, reports (S14); any third-party file.

### S13. Service and command line

- Goal: Wire the modules into one process, with the tick loop, the heartbeat, and the `serve`, `replay`, `initdb`, and `check-env` commands.
- Files: `cloud/service.py`, `cloud/__main__.py`, `tests/test_cloud_service.py`
- Interfaces:
  - Consumes: S1 to S11.
  - Exposes: `service.Core(conn, settings, publish, transport=None, started_s=0)`: `.handle(topic, text, retain, now_s)` (ingest, then `Book.observe` and `Outbound.observe` for each fact), `.tick(now_s)` (`Book.tick`, `Outbound.tick`, `Notifier.tick`), `.app(gate, clock) -> WSGI app` with every route, `.notices() -> list of words`. `service.run(settings)`: the threads (broker client, tick every 10 s, web server), the heartbeat (a `GET` of `heartbeat_url` every 300 s while the broker is connected and the last tick ended without an exception), and a clean stop on SIGTERM. Commands: `python3 -m cloud serve [--clock wall|data]`, `python3 -m cloud replay FILE [--start ISO]`, `python3 -m cloud initdb`, `python3 -m cloud check-env`. The database path and label come from the settings; `--db PATH` and `--label NAME` override them.
  - `replay` reads a simulator file (`{"t", "topic", "qos", "retain", "message"}` per line), replaces the label in each topic with the configured one, takes the arrival time as start + `t` (start from `--start`, or from the first message with a time), calls `tick` every 10 s of that time, and never sends a real alert. `--clock data` makes `serve` use the newest stored time as "now", for a demonstration.
- Depends on: S1 to S11
- Wave: 5
- Model: opus
- Review tier: R2 (cross-module wiring)
- Test targets: `tests/test_cloud_service.py`
- Contract tests: `tests/test_cloud_service.py`
- Acceptance:
  - `python3 -m unittest tests.test_cloud_service` -> OK
  - `python3 -m sim run smoke --sink file:out/smoke.jsonl && TM_DEVICE_LABEL=demo1 TM_CLOUD_DB=out/smoke.db python3 -m cloud replay out/smoke.jsonl` -> exit 0, and prints the counts of rows stored and of rejects (0)
  - `TM_DEVICE_LABEL=demo1 TM_CLOUD_DB=out/smoke.db python3 -m cloud check-env` -> exit 1, listing `no_login_check` and `no_alerts`, and no value of any setting
  - Tests prove: `Core.handle` then `Core.tick` drive a live critical alarm to one emergency send through a fake transport; an exception in one message is logged without its text and does not stop the next message; the app from `Core.app` answers every path of section 7; `serve` with neither a login check nor `TM_AUTH_DEV_EMAIL` refuses to start; the heartbeat is not sent while the broker is down; logs hold no setting value.
- Out of scope: new rules. If a module is wrong, report it; do not patch it here.

### S14. Dashboard: Trends, Settings, and Reports views

- Goal: The chart module and the three remaining views.
- Files: `cloud/web/chart.js`, `cloud/web/views/trends.js`, `cloud/web/views/settings.js`, `cloud/web/views/reports.js`
- Interfaces:
  - Consumes: the view contract and `context` of S12; `/api/trend`, `/api/config`, `/api/requests`, `/api/mode`, `/api/thresholds`, the report and energy paths (S8, S9, S11).
  - Exposes: `chart.js` exports `draw(canvas, {t, series, unit, decimals})`, where a series has `avg` with optional `min` and `max` (drawn as a band), or `last`. Points more than 2 buckets apart are not joined.
- Depends on: S8, S9, S11, S12
- Wave: 5
- Model: opus
- Review tier: R1
- Test targets: `tests/test_cloud_static.py`
- Contract tests: none
- Acceptance:
  - `python3 -m unittest tests.test_cloud_static` -> OK, with the test file unchanged
  - Trends view: ranges 24 h, 7 d, 30 d; charts for SOC, battery voltage, battery current, load, solar power, Orion output, and temperatures; times in the browser's time zone. Settings view: the mode and each settable alarm with its accepted range from `/api/config`; the form is read-only for the view role; after a `POST` it shows the request's result from `/api/requests`, including `no_answer`; `bypass` is not offered. Reports view: start and stop (control role), the list, one report's summary, and energy per day for 30 days with `tz_min` from the browser.
  - `grep -c "import" cloud/web/chart.js` -> 0 (the chart has no dependency)
- Out of scope: `index.html`, `app.js`, `api.js`, `format.js`, `style.css` (report a needed change; do not make it), third-party files.

### S15. Backup

- Goal: Back up the database while the service runs, keep 7 copies, run the upload command, and check a backup.
- Files: `cloud/backup.py`, `tests/test_cloud_backup.py`
- Interfaces:
  - Exposes: `python3 -m cloud.backup run` (uses `TM_CLOUD_DB`, `TM_BACKUP_DIR`, `TM_BACKUP_UPLOAD`) and `python3 -m cloud.backup check FILE`; `backup.run(db_path, folder, upload, now_s, runner=subprocess.run) -> path`; `backup.check(path) -> list of problems`.
  - A backup is `tm-<UTC date and time>.db.gz`, made with the SQLite online backup interface, then `PRAGMA integrity_check`, then gzip. `TM_BACKUP_UPLOAD` is a command line in which `{file}` is replaced by the path; it is split with `shlex` and run without a shell.
- Depends on: none (uses only `sqlite3`)
- Wave: 5
- Model: sonnet
- Review tier: R1
- Test targets: `tests/test_cloud_backup.py`
- Contract tests: none
- Acceptance:
  - `python3 -m unittest tests.test_cloud_backup` -> OK
  - Tests prove: a backup taken while another connection holds a write restores to the same row counts; the 8th backup removes the oldest; a failed upload returns a non-zero exit and keeps the local file; `check` reports a damaged file; no shell is used; the output names no setting value.
- Out of scope: the timer unit (S16), choosing the destination (owner).

### S16. Deployment files, broker test, and runbook

- Goal: The broker configuration and permissions, certificate scripts, service units, tunnel example, a test against a real local broker, and the runbook.
- Files: `deploy/mosquitto/trailer-monitor.conf`, `deploy/mosquitto/acl`, `deploy/ca/make_ca.sh`, `deploy/ca/make_cert.sh`, `deploy/systemd/tm-cloud.service`, `deploy/systemd/tm-backup.service`, `deploy/systemd/tm-backup.timer`, `deploy/cloudflared/config.yml.example`, `docs/DEPLOY.md`, `tests/test_cloud_deploy.py`, `tests/test_cloud_broker.py`
- Interfaces:
  - Consumes: `telemetry.registry` topics; `python3 -m cloud serve`, `check-env`, `python3 -m cloud.backup` (S13, S15); `deploy/cloud.env.example` (S2); `sim` with `--sink mqtt`.
  - Broker (D4) [V, check the Mosquitto 2 manual at build time]: one listener on 8883 with TLS, `require_certificate true`, `use_identity_as_username true`, no anonymous login, and the permissions file. Permissions: `pattern write tm/%u/<suffix>` for each of the seven outbound suffixes, `pattern read tm/%u/in/#`, then `user tm-cloud` with `topic read tm/#` and `topic write tm/+/in/#`. Persistence on, so retained `status` and `config` survive a broker restart.
  - Certificate scripts use `openssl`. `make_ca.sh DIR` makes the authority. `make_cert.sh DIR server NAME` makes the broker certificate with `NAME` and `localhost` as names; `make_cert.sh DIR client NAME` makes a client certificate with common name `NAME`. Both refuse to write inside a git work tree.
  - Units: the service runs as its own user, loads `/etc/trailer-monitor/cloud.env`, restarts on failure, and has `MemoryMax=200M` [P], `NoNewPrivileges`, and `ProtectSystem=strict` with one writable data folder. The backup timer runs nightly.
- Depends on: S2, S13, S15
- Wave: 6
- Model: opus
- Review tier: R2 (security configuration)
- Test targets: `tests/test_cloud_deploy.py`, `tests/test_cloud_broker.py`
- Contract tests: none
- Acceptance:
  - `python3 -m unittest tests.test_cloud_deploy tests.test_cloud_broker` -> OK
  - `bash -n deploy/ca/make_ca.sh && bash -n deploy/ca/make_cert.sh` -> exit 0
  - `python3 scripts/secret_guard.py all` -> exit 0
  - `test_cloud_deploy` proves: the permissions file lists exactly the registry's outbound suffixes and nothing wider for a device; the broker file has no `allow_anonymous true` and no listener without TLS; every environment name in the units and the runbook is in `deploy/cloud.env.example`; no file under `deploy/` or `docs/DEPLOY.md` holds a real-looking host (only `example.com`, `localhost`, and `YOUR_...` placeholders).
  - `test_cloud_broker` runs only when `mosquitto` and `openssl` are on the path; otherwise it is skipped with that reason. It makes a throwaway authority in a temporary folder, starts Mosquitto on a free local port with the repository's configuration and permissions, and proves: a client with no certificate is refused; device `demo1` can publish its `status` and cannot publish `tm/demo1/in/mode` or `tm/demo2/status`; `tm-cloud` receives the `status` through `cloud.mqtt.Client` and can publish `tm/demo1/in/live`; the `smoke` scenario through `sim --sink mqtt` reaches `service.Core` with 0 rejects. This closes item D-11 of the M1 run.
  - `docs/DEPLOY.md` has, in order: what the owner needs; server setup; authority and certificates (the authority's private file stays off the server); Mosquitto; the service; Cloudflare Tunnel and Access; Pushover and the phone settings; heartbeat; backup and a restore drill; the go-live checks of section 10; how to make a device certificate for M4.
- Out of scope: running anything on a real server; any real name.

### S17. End-to-end tests with the simulator

- Goal: Prove the release 1 cloud acceptance lines of PRD section 6 on simulated data.
- Files: `tests/test_cloud_e2e.py`
- Interfaces:
  - Consumes: `service.Core` (S13); `sim.runner.run`, `sim.scenario.load`, `sim.sinks.Sink`; scenarios `lte_outage_backfill`, `restart`, `clock_not_set`, `shore_loss`, `event_load`, `storage_topup`, `lost_device`.
  - The test's sink is a `Sink` whose `publish` calls `Core.handle` with arrival time = scenario start + `sim_t` and calls `Core.tick` every 10 s, and whose `poll` returns what `Core` published, so requests reach the simulated trailer.
- Depends on: S13
- Wave: 6
- Model: opus
- Review tier: R1
- Test targets: `tests/test_cloud_e2e.py`
- Contract tests: none
- Acceptance:
  - `python3 -m unittest tests.test_cloud_e2e` -> OK
  - Tests prove, with a fake alert transport: in `lte_outage_backfill`, one offline alert is sent 900 to 910 s after the last message and one cleared message after the link returns; after the backfill, every `seq` of every boot is present once; no alert is sent for the alarm that came and went in the outage; the alarm still active at reconnect gives one alert only. In `restart`, an alarm that is active across the restart gives one alert in total. In `clock_not_set`, every stored row has a time after the clock is set. In `shore_loss`, the storage-mode `shore_lost` gives one warning and, with no acknowledgement, one emergency send 1,800 s later unless it cleared first. In `event_load`, a report over the load period has `load_wh` within 2% of the difference of the device's `load_wh` in the first and last `status`. In `storage_topup`, the offline limit follows the mode. A mode request sent through `POST /api/mode` during `event_load` ends with result `applied`, and a threshold request outside its range never reaches the trailer. In every scenario there are 0 rejects.
  - Do not use the 16-day scenario (`lte_outage_long`). If a scenario lacks a condition that a line above needs, write the scenario inside the test as a dict and pass it to `sim.scenario.parse`; do not change `sim/`.
- Out of scope: changes to any file outside the test.

### S18. Documents

- Goal: Bring the status lines and the two known errors in the documents up to date.
- Files: `README.md`, `docs/PRD.md`, `docs/MONITORING.md`, `docs/DECISIONS.md`
- Interfaces: none
- Depends on: none
- Wave: 6
- Model: sonnet
- Review tier: R0
- Test targets: none
- Contract tests: none
- Acceptance:
  - `grep -c "plans/cloud-m2" README.md` -> 1
  - `grep -c "DEPLOY.md" README.md` -> 1
  - `grep -c "2,048" docs/PRD.md` -> 0
  - `python3 scripts/secret_guard.py all` -> exit 0
- Content: README status line and document table (this plan, `docs/DEPLOY.md`). PRD: TEL-2 to 6,144 bytes; section 7, M2 row; a row in section 9 for C2. MONITORING section 8: the Pushover repeat as decided in D6, the heartbeat as decided in D7. DECISIONS section 1: one row for each of D1 to D12 as the owner answered them. Use the answers recorded in PROGRESS.md under Decisions.
- Out of scope: CLAUDE.md, VISION.md, any code.

## 12. Before the build starts (planner)

1. Done 2026-12-26: the owner's answers to D1 to D12 are in PROGRESS.md under Decisions.
2. Done 2026-12-26, with the owner's approval (D12): CLAUDE.md "Project commands" has these lines:
   - Cloud code is Python 3.9+ in `cloud/`; the dashboard is static files in `cloud/web/` with no build step.
   - `cloud/<name>.py` -> `tests/test_cloud_<name>.py`
   - `cloud/web/*` -> `tests/test_cloud_static.py`
   - `deploy/*` -> `tests/test_cloud_deploy.py`
   - Install packages before tests: `python3 -m pip install -r requirements.txt`
3. Update the M1/M2 line in CLAUDE.md "Project rules" when the owner asks for the build.
4. Set the integration branch in this file and in PROGRESS.md.

## 13. Integration notes

| Touchpoint | Slices | Integrator checks |
|---|---|---|
| Schema (section 5) | S1 writes; S4, S7 to S11, S13 use | No later slice changed `cloud/db.py`. A change went through the orchestrator, and `tests.test_cloud_db` still passes |
| `Fact` | S4 defines; S7, S9, S13 use | `Core.handle` passes each fact unchanged to `Book.observe` and `Outbound.observe` |
| `alarm` table | S7 opens and closes; S9 and S10 acknowledge; S10 owns the `push_` columns and `receipt`; S8 reads | Only `db.ack_alarm` writes the `ack_` columns. S7 writes `push_state` only when it inserts a row |
| Route form | S6 defines; S8, S9, S11 supply; S13 joins | Every path of section 7 answers; no path is defined twice; each role matches section 7 |
| Section 7 shapes | S8, S9, S11 produce; S12, S14 consume | With `serve --clock data` on a replayed `normal_day`, each view loads with no error in the browser console. If a browser is at hand, check it at 360 px and 1,280 px |
| View contract | S12 defines; S14 adds files | `tests.test_cloud_static` passes unchanged after S14 |
| Settings names | S2 defines; S5, S13, S15, S16 use | Every `TM_` name in `cloud/` and `deploy/` is in `deploy/cloud.env.example`; `sim/mqtt.env.example` names keep their meaning |
| `requirements.txt` | S2 | Two packages, both pinned |
| Clock | All | `grep -n "time\.time\|datetime\.now\|utcnow" cloud/*.py` shows hits only in `service.py`, `mqtt.py`, `backup.py`, and `web.py` (`serve`) |
| Trailer safety | S9 | `grep -rn "in/command" cloud/` is empty. The service publishes only the three `in_*` messages |
| Public repository | All | `python3 scripts/secret_guard.py all` exits 0. No real host, team name, address, label, or location in code, tests, deploy files, or the runbook |
| Logs and errors | S3, S5, S10, S13 | No log line or error text holds a setting value |
| M1 code | None | `git diff <base> -- telemetry sim` is empty. `python3 -m telemetry doc \| diff - docs/TELEMETRY.md` is empty |
| Memory | S13 | Resident memory of `serve` after a replayed `normal_day`, measured once and recorded in PROGRESS.md. Expected under 60 MB [A] |
| Final | All | `FULL_SUITE_OK=1 python3 -m unittest discover tests 2>&1 \| tail -n 40` once; one re-run after fixes at most. The M1 link scenarios take about 200 s |

## 14. Not in M2

- Firmware, and the device's side of the link (M3, M4).
- The relay state and event that M3 adds to the registry. The service already ignores names it does not know and stores every event's body.
- The `pack_offline` alarm, automatic event reports, and any remote power command.
- A second alert channel. The `alarm` table and `notifier.py` are the only places that would change.
- Multi-trailer support. The label column exists, but the service handles one label.
- Server provisioning and go-live (section 10).

## 15. Assumptions

| # | Assumption |
|---|---|
| A1 | The server runs a current Ubuntu LTS with Python 3.9 or later, Mosquitto 2, and `cloudflared` |
| A2 | The service, Mosquitto, and `cloudflared` fit in 512 MB together. Measured at go-live |
| A3 | One user at a time is typical. A threaded `wsgiref` server behind the tunnel is enough |
| A4 | Pushover and Cloudflare interfaces are as their public pages describe. Each is marked [V] where a slice uses it |
| A5 | The owner's heartbeat service accepts a plain `GET` and notifies by email |
| A6 | A year of data is under 200 MB with the column layout of section 5 |
