# PROGRESS: telemetry format and trailer simulator (M1)

Plan: docs/plans/telemetry-m1/PLAN.md
Integration branch: claude/laughing-brahmagupta-aistuz   Base: main
Updated: 2026-12-26 by orchestrator
Current wave: complete (5 of 5)   Max parallel: 3

## Next step

Build complete. PR to main opened at the owner's request; merge is the owner's call.

## Slices

| ID | Title | Wave | Model | Review | Status | Slice branch | Merge SHA | Tested SHA | Tests | Notes |
|----|-------|------|-------|--------|--------|--------------|-----------|------------|-------|-------|
| S1 | Registry and checker | 1 | opus | R2 | verified | claude/laughing-brahmagupta-aistuz--S1 (local) | 4874296 | 4874296 | pass | Contract: test_telemetry_registry. R2 pass |
| S2 | Project layout | 1 | sonnet | R0 | merged | claude/laughing-brahmagupta-aistuz--S2 (local) | 5cfe31e | 5cfe31e | pass | No test target; acceptance 4/4 |
| S3 | Plant model | 1 | opus | R2 | verified | claude/laughing-brahmagupta-aistuz--S3 (local) | 6fa8087 | 6fa8087 | pass | Contract: test_sim_model. 542-line diff; R2 pass |
| S4 | Message builder and golden examples | 2 | opus | R2 | verified | claude/laughing-brahmagupta-aistuz--S4 (local) | 6033743 | 6033743 | pass | Contract: test_telemetry_messages. R2 pass; cap raised to 6,144 (worst case 4,634) |
| S5 | Device fronts | 2 | opus | R1 | verified | claude/laughing-brahmagupta-aistuz--S5 (local) | 73f2f24 | 73f2f24 | pass | Contract: test_sim_devices. R1 pass |
| S6 | Alarm engine | 2 | opus | R2 | verified | claude/laughing-brahmagupta-aistuz--S6 (local) | f1c128a | f1c128a | pass | Contract: test_sim_alarms. R2 found runtime -1 bug; fixed, 34 tests |
| S7 | Telemetry tools and reference document | 3 | sonnet | R0 | merged | claude/laughing-brahmagupta-aistuz--S7 (local) | 6b20e4e | 6b20e4e | pass | |
| S8 | Twin: sampling, aggregates, totals, clock | 3 | opus | R2 | verified | claude/laughing-brahmagupta-aistuz--S8 (local) | f91da04 | f91da04 | pass | Contract: test_sim_twin. R2 pass; follow-up fixed two record faults |
| S9 | Link, outage buffer, and backfill | 3 | opus | R2 | verified | claude/laughing-brahmagupta-aistuz--S9 (local) | 37f3f56 | 37f3f56 | pass | Contract: test_sim_link. R2 pass |
| S10 | Scenario runner and file sink | 4 | opus | R2 | verified | claude/laughing-brahmagupta-aistuz--S10 (local) | 8fde226 | 8fde226 | pass | Contract: test_sim_runner. 1,088-line diff; R2 pass, three minor defects (D-12) |
| S11 | MQTT sink | 4 | opus | R2 | verified | claude/laughing-brahmagupta-aistuz--S11 (local) | b65f3da | b65f3da | pass | R2 found hostname in error text; fixed, 21 tests |
| S12 | Scenarios: day, event, storage, shore | 5 | sonnet | R1 | verified | claude/laughing-brahmagupta-aistuz--S12 (local) | a72e744 | a72e744 | pass | R1 pass |
| S13 | Scenarios: outage, restart, clock | 5 | opus | R1 | verified | claude/laughing-brahmagupta-aistuz--S13 (local) | 81b8052 | 81b8052 | pass | R1 pass; tests take about 200 s |
| S14 | Scenarios: lost device, unsynced, pack, cold | 5 | sonnet | R1 | verified | claude/laughing-brahmagupta-aistuz--S14 (local) | 0f2c581 | 0f2c581 | pass | R1 pass |

Status: todo, dispatched, merged, verified, blocked. Tests: pass, fail, or blank.

## Integration

- [x] All slices merged
- [x] Deferred items applied
- [x] Full suite run: SHA 2ee9967 result pass, 238 of 238 (Python 3.13, one run)
- [x] PR opened or updated (only when the owner asks)

## Deferred

Closed: D-1 (fixed in this commit), D-2, D-4, D-7, D-8, D-9 (handled in later slices), D-3 and D-12 (INT-1), D-5 status line (fixed in this commit).
Left open on purpose:
- D-5: docs/MONITORING.md keeps "By fault"; all-warning is the M1 rule until real fault codes are verified
- D-6: `solar_lost` raises at 75 to 80 s, not 60 s
- D-10: `messages.build` does not enforce `LIMIT`
- D-11: MQTT is not tested against a real broker
- D-12: a restart drops events still queued in the old twin

As recorded during the run:

- D-12: mqtt summary prints topics with the device label; `packs_online` accepts 1 to 100; a restart drops events queued in the old twin (left as is); first two and D-3 fixed in 4e65b9d

- D-11: S10 integration check: the CLI must catch `mqtt_sink.MqttSinkError`; `TM_DEVICE_LABEL` is required; not tested against a real broker

- D-10: `messages.build` does not enforce `LIMIT`; `firmware` and `reset_reason` text lengths are unbounded

- D-9: S10 brief: set `link.post_event = twin.post_event`, offer `config` at start and on change, post `link_restored`; the link starts down

- D-8: the twin's default `counter_id` is a constant; S10 must seed it for each new `nvs`, and pass `set_clock` the UTC of the next tick

- D-7: S10 brief: the twin also exposes `stop()`, `post_event`, `header`, `link_stats`, `reset_reason`; `set_clock` applies at the next tick; a valid RTC needs `set_clock(utc, "rtc")` before the first tick; preset `nvs["counter_id"]`

- D-6: S7 reference document should state the alarm `delay_s` limit of 3600; `solar_lost` raises at 75 to 80 s, over the documented 60 s; `soc_not_synced` is minutes in events and days in `config`

- D-5: docs/MONITORING.md still says device fault level is "By fault"; the PLAN.md status line still says not started

- D-2: the 75-day storage limit of `soc_not_synced` and the threshold units are not in the registry; S7's reference document will omit them
- D-3: fixed in 4e65b9d. A word list given as a string or object still loads
- D-4: note for S10 and S14 briefs: `State` flags are `bool`; a new `devices.Bank` resets shunt counters; ambient must exceed about 5.03 C to clear the cold block

- D-1: `.claude/checkpoint.txt` (written by the checkpoint hook) is not in `.gitignore`; no slice covers it

## Blocked


## Flaky

## Integrator log

- INT-2 final integration: resolved, no changes; 238 of 238 pass; every plan integration note passes; largest message over the 14 scenarios is 1,868 bytes

- INT-1 resolved: D-3 and D-12 code defects, merged 4e65b9d, 36 tests pass

## Decisions

- 2026-12-25 Plan drafted; decisions open (planner)
- 2026-12-25 Revision 2: readable JSON instead of a binary encoding, at the owner's request; D1 to D12 open (planner)
- 2026-12-25 D1 decided: readable JSON; data use is not a concern, the plan is multi-GB (owner)
- 2026-12-25 Revision 3: format rules 7 to 10 added so messages can pass through a Blues Notecard later; D13 added (planner)
- 2026-12-25 D2: 96-byte outage record. D3: one JSON message per backfilled record. D4: one 300 s record in storage. D5: status every 5 min and on change (owner)
- 2026-12-25 D6: mode set at the StamPLC or from the dashboard (third inbound message). D7: events buffered. D8: `stale` state. D9: live samples at QoS 0 (owner)
- 2026-12-25 D10: `counter_id`. D11: third-party packages allowed. D12: alarm starting values accepted; CLAUDE.md and MONITORING sections 5 and 8 edited. D13: Notecard rules kept (owner)
- 2026-12-25 About 11 days of outage buffer accepted (1.5 MiB at 96 bytes); MONITORING sections 1, 6, and 9 edited (owner)
- 2026-12-26 Revision 5, aligned with PRD.md: S3 models the charger relay and the inverter-fed supply; S10 gains a controller hook; S1 and S8 gain SOC floors and bank capacity for runtime. No message changes (planner, approved by owner)
- 2026-12-26 Build started: the owner ran implement-plan on this plan (orchestrator)
- 2026-12-26 Integration branch is the session branch. Slice branches stay local and are not pushed; only the integration branch is pushed (orchestrator)
- 2026-12-26 Environment: Python 3.13 in this container, no setup command, no repo toolchain file (orchestrator)
- 2026-12-26 Python 3.9.25 is available via uv; post-merge targeted tests run on 3.9 to hold the 3.9+ rule, slice tests on 3.13 (orchestrator)
- 2026-12-26 S3 review raised from R1 to R2: diff is 542 lines, over the 400-line trigger; runs on Opus (orchestrator)
- 2026-12-26 Temperature alarm thresholds are whole degrees; plan revision 6 merged (owner)
- 2026-12-26 Device-fault alarms are all `warning` in M1 (owner)
- 2026-12-26 Cold battery: keep the model; S14 checks that the bank takes no charge (owner)
- 2026-12-26 S6 review raised from R1 to R2: diff is 637 lines, over the 400-line trigger; runs on Opus (orchestrator)
- 2026-12-26 S8 review raised from R1 to R2: diff is 973 lines, over the 400-line trigger; runs on Opus (orchestrator)
- 2026-12-26 Message cap raised from 2,048 to 6,144 bytes and planned firmware MQTT buffer to 8 KB; a valid `status` with lost devices exceeded the old cap (owner)
- 2026-12-26 S11 review raised from R1 to R2: diff is 471 lines, over the 400-line trigger; runs on Opus (orchestrator)
- 2026-12-26 S10 review raised from R1 to R2: diff is 1,088 lines, over the 400-line trigger; runs on Opus (orchestrator)
