# PROGRESS: cloud service, dashboard, and alerts (M2)

Plan: docs/plans/cloud-m2/PLAN.md
Integration branch: claude/inspiring-curie-7261wx   Base: main
Updated: 2026-12-26 by orchestrator
Current wave: complete (6 of 6)   Max parallel: 3

## Next step

D-11 fixed and reviewed (1e7e933). D-6 and D-7 (a5f6100): R2 blocking, sent back to the S7 author. Then re-review, plan rules, and the second (last) full-suite run.

## Slices

| ID | Title | Wave | Model | Review | Status | Slice branch | Merge SHA | Tested SHA | Tests | Notes |
|----|-------|------|-------|--------|--------|--------------|-----------|------------|-------|-------|
| S1 | Database | 1 | opus | R2 | verified | claude/inspiring-curie-7261wx--S1 (local) | bdb8951 | bdb8951 | pass | Contract: test_cloud_db. R2 ok |
| S2 | Settings and project layout | 1 | sonnet | R1 | verified | claude/inspiring-curie-7261wx--S2 (local) | 81f1f32 | 81f1f32 | pass | Tests on 3.13 and 3.9; R1 pass. S13: use the default of `problems(live=)` |
| S3 | Login check and roles | 1 | opus | R2 | verified | claude/inspiring-curie-7261wx--S3 (local) | 58d8127 | 58d8127 | pass | Contract: test_cloud_auth. R2 ok. S13: give `Access` the real clock, also with `serve --clock data` |
| S4 | Ingest | 2 | opus | R2 | verified | claude/inspiring-curie-7261wx--S4 (local) | 8b3d263 | 8b3d263 | pass | Contract: test_cloud_ingest. R2 ok. S7: new boot is `device.boot_seen_s == now_s` |
| S5 | Broker connection of the service | 2 | opus | R1 | verified | claude/inspiring-curie-7261wx--S5 (local) | ceb6910 | ceb6910 | pass | R2 ok (raised: 494 lines). S9: a matching answer must override `not_sent` (paho may deliver after reconnect). S13: `start()` raises `MqttError` if the first connect fails; retry it |
| S6 | Web core | 2 | opus | R2 | verified | claude/inspiring-curie-7261wx--S6 (local) | 5a167a7 | 5a167a7 | pass | Contract: test_cloud_web. R2 ok. S17: exercise `serve` over a loopback socket is not covered yet. S13: `web.serve` returns a bound server; call `serve_forever()`. S8/S9: `<id>` arrives as int. S12: every POST sends a JSON object |
| S7 | Alarm book | 3 | opus | R2 | verified | claude/inspiring-curie-7261wx--S7 (local) | 3e2b83d | 3e2b83d | pass | Contract: test_cloud_alarmbook. R2 ok. S13: create `Book` before the first `ingest.handle`; call `observe` for every fact |
| S8 | Read side | 3 | opus | R1 | verified | claude/inspiring-curie-7261wx--S8 (local) | 9d63515 | 9d63515 | pass | Contract: test_cloud_api_read. R2 ok (raised: 856 lines); `status_age_s` defect fixed, 9d63515 |
| S9 | Requests to the trailer | 3 | opus | R2 | verified | claude/inspiring-curie-7261wx--S9 (local) | 164ffdf | 164ffdf | pass | Contract: test_cloud_api_write. R2 ok. S14: refused thresholds are 422 `bad_thresholds` with `problems` |
| S10 | Alerts | 4 | opus | R2 | verified | claude/inspiring-curie-7261wx--S10 (local) | 89b100f | 89b100f | pass | R2 ok; silent-alarm defect fixed, 89b100f (resend can lag up to 300 s if receipt reads were already failing). S8/S12: `push_note` "cleared message sent" is not an error |
| S11 | Event reports and energy | 4 | opus | R1 | verified | claude/inspiring-curie-7261wx--S11 (local) | aa17617 | aa17617 | pass | Contract: test_cloud_api_reports. R2 ok (raised: 546 lines). S14: `/api/energy` returns `days` (oldest first; `day`, `start_s`, totals, `estimated`) and `decimals`; `tz_min` = minus JS `getTimezoneOffset()`; bad report name is 422 `bad_name` |
| S12 | Dashboard shell; Now, Alarms, Health views | 4 | opus | R1 | verified | claude/inspiring-curie-7261wx--S12 (local) | a96015e | a96015e | pass | Contract: test_cloud_static. R2 ok (raised: 933 lines). Phone width not checked in a browser: check at final integration |
| S13 | Service and command line | 5 | opus | R2 | verified | claude/inspiring-curie-7261wx--S13 (local) | ebdba3d | ebdba3d | pass | Contract: test_cloud_service. R2 ok; D-1, D-3, D-8, D-9 resolved. `serve --clock data` is web only; `serve` without a broker host starts and shows `broker_down` |
| S14 | Dashboard: Trends, Settings, Reports views | 5 | opus | R1 | verified | claude/inspiring-curie-7261wx--S14 (local) | 98692a8 | 98692a8 | pass | R2 ok (raised: 830 lines). Views not yet run in a browser |
| S15 | Backup | 5 | sonnet | R1 | verified | claude/inspiring-curie-7261wx--S15 (local) | 1e27890 | 1e27890 | pass | R1 ok |
| S16 | Deployment files, broker test, runbook | 6 | opus | R2 | verified | claude/inspiring-curie-7261wx--S16 (local) | 5ca2707 | 5ca2707 | pass | 3.13 and 3.9, broker test ran; R2 ok. Added `use_username_as_clientid true` beyond the plan |
| S17 | End-to-end tests with the simulator | 6 | opus | R1 | verified | claude/inspiring-curie-7261wx--S17 (local) | c6ad345 | c6ad345 | pass | 3.13 and 3.9; R1 ok. By P3 an unacknowledged offline alert also repeats as an emergency after 1,800 s |
| S18 | Documents | 6 | sonnet | R0 | merged | claude/inspiring-curie-7261wx--S18 (local) | 08d9baa | 08d9baa | pass | R0; acceptance 4/4. Status lines say "on a branch": revise after merge to main |

Status: todo, dispatched, merged, verified, blocked. Tests: pass, fail, or blank.

## Integration

- [x] All slices merged
- [x] Deferred items applied (open on purpose: D-2, D-4, D-5, D-6, D-7, D-10, D-11, D-12, D-13, D-14; resolved: D-1, D-3, D-8, D-9, D-15, D-16)
- [x] Full suite run: SHA fe83435 result 616 of 616 (Python 3.13, one run, no skips); secret guard scan clean
- [ ] PR opened or updated (only when the owner asks)

## Deferred

- D-1 (S1 review, for S13): `db.write` serializes writers only. Web reads need their own connection or must run inside `db.write`; never nest writes across two connections

- D-2 (S11 review, for the owner; follows section 9 as written): today and open reports normally show `estimated`; days before the first total show 0 Wh `estimated`, not null; an outage strictly inside a period is not marked (totals are lifetime counters, so the energy is not lost)

- D-3 (S4 review): after a counter restart, a `config` that arrives before the `status` with the new `counter_id` is lost (possible with retained delivery on subscribe). S13 or final integration: handle retained `status` before retained `config`, or wait for the next `config`

- D-4 (S7, A3 as written): if an alarm raised, cleared and raised again inside one outage and is open at reconnect, its start time and value come from the first raise; no extra or missing alert

- D-5 (S9 review): a `not_sent` `in_live` can turn `applied` if an earlier live session is still streaming; request history only, no effect on the trailer. Left as is

- D-6 (S7 review, rule A2 as written; owner to decide): a queued raise-clear-raise delivered after the connect `status` can give two `pending` instances (duplicate alert)
- D-7 (S7 review, rules A2 and A4; owner to decide): a live clear with no open instance is dropped, so no history row when its raise was late or backfilled
- D-8 (S7 review, for S13): `Core.handle` must run ingest and `observe` inside one `db.write`, and restore `Book._boot` after a rollback

- D-9 (S8 review, for S13): web reads take no lock; give them their own connection or run them inside `db.write` (see D-1)

- D-10 (S8 fix): `/api/health` picks the newest minute record by `time_s`, so a record stamped ahead by an uncertain clock stays newest until real time passes it. Device `age_s` is the device counter; read it with `status_age_s` (S12)

- D-11 (S10, rule gaps; owner to decide): `not_configured` and `failed` are final, including a 429 quota answer, so a still-open alarm is not sent after the fix; an alarm acknowledged while `pending` is still sent once

- D-12 (S10 review, for the S16 runbook): if Pushover accepts an emergency message but the answer is lost, a second is sent and the first cannot be cancelled; the phone may repeat up to 50 min after acknowledgement

- D-13 (S13): in an empty database, a stale retained `config` with a higher boot, received before the first status, blocks newer configs until the boot number catches up (ingest)

- D-14 (S13 review): `replay` into a database with real pending alarms marks them `not_configured` (final); use a separate database. Also `service.run` has no test for SIGTERM or `--clock data`; `Ingest._live` is not rolled back if `observe` fails (display only)

- D-15 (S16 review): applied by INT-1; the note that a running tunnel works without the removed file is marked [V]

- D-16 (S12 review): applied, c47839f (tests 9/9 on 3.13 and 3.9)

- D-17 (D-11 fix review, known limit): refused sends do not count toward the hourly limit and the 429 wait is in memory, so a crash loop could repeat refused calls; a critical alarm that closes while the quota is exhausted, or a refused cleared message, is never sent

## Blocked

## Flaky

## Integrator log

- INT-2: final full suite, 616 of 616, no fixes
- INT-1: resolved, merged 263dae4 (47 targeted tests on 3.13 and 3.9). Integration notes all met except Final (not yet run). `serve --clock data` memory about 38 MB (web only). Six views load at 360 px and 1,280 px with no console error or horizontal scroll; forms and buttons not clicked. Added favicon, fixed word breaking. `requirements.txt` pins ranges, not exact versions

## Decisions

- 2026-12-26 D1 to D12 (PLAN.md section 3): each recommendation accepted as written (owner)
- 2026-12-26 CLAUDE.md "Project commands" updated for the cloud code, under D12 (planner, with the owner's approval)
- 2026-12-26 Device-state columns are `<group>_device_state`, because `<group>_state` collides with registry fields `orion_state` and `solar_state` (owner)
- 2026-12-26 The owner asked for the build (implement-plan m2); PLAN.md section 12 steps 3 and 4 done by the orchestrator
- 2026-12-26 Slice and integrator branches stay local in this container and are not pushed; only claude/inspiring-curie-7261wx is pushed (session branch rule; same as M1) (orchestrator)
- 2026-12-26 Environment: Python 3.13 with requirements.txt installed; post-merge targeted tests also run on Python 3.9 via uv (orchestrator)
- 2026-12-26 mosquitto 2.0.18 installed in the container so the S16 broker test runs (orchestrator)
- 2026-12-26 Secret guard blocks on S12 and S16 judged false positives: both slices retry with reworded code; guard unchanged, no allow mark (owner)
- 2026-12-26 Fix D-6, D-7 and D-11, amending rules A2, A4, P9 and P10 (owner). D-11 behaviour chosen by the orchestrator and told to the owner: 429 retried hourly; other `failed` and `not_configured` open alarms queued again at service start
