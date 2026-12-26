# PROGRESS: telemetry format and trailer simulator (M1)

Plan: docs/plans/telemetry-m1/PLAN.md
Integration branch: claude/laughing-brahmagupta-aistuz   Base: main
Updated: 2026-12-26 by orchestrator
Current wave: 2 of 5   Max parallel: 3

## Next step

S5 and S6 running; S1 and S3 R2 reviews running. S4 held on the open decision below.

## Slices

| ID | Title | Wave | Model | Review | Status | Slice branch | Merge SHA | Tested SHA | Tests | Notes |
|----|-------|------|-------|--------|--------|--------------|-----------|------------|-------|-------|
| S1 | Registry and checker | 1 | opus | R2 | merged | claude/laughing-brahmagupta-aistuz--S1 (local) | 4874296 | 4874296 | pass | Contract: test_telemetry_registry. R2 review running |
| S2 | Project layout | 1 | sonnet | R0 | merged | claude/laughing-brahmagupta-aistuz--S2 (local) | 5cfe31e | 5cfe31e | pass | No test target; acceptance 4/4 |
| S3 | Plant model | 1 | opus | R2 | merged | claude/laughing-brahmagupta-aistuz--S3 (local) | 6fa8087 | 6fa8087 | pass | Contract: test_sim_model. 542-line diff; R2 review running |
| S4 | Message builder and golden examples | 2 | opus | R2 | todo | | | | | Contract: test_telemetry_messages |
| S5 | Device fronts | 2 | opus | R1 | dispatched | claude/laughing-brahmagupta-aistuz--S5 (local) | | | | Contract: test_sim_devices |
| S6 | Alarm engine | 2 | opus | R1 | dispatched | claude/laughing-brahmagupta-aistuz--S6 (local) | | | | Contract: test_sim_alarms |
| S7 | Telemetry tools and reference document | 3 | sonnet | R0 | todo | | | | | |
| S8 | Twin: sampling, aggregates, totals, clock | 3 | opus | R1 | todo | | | | | Contract: test_sim_twin |
| S9 | Link, outage buffer, and backfill | 3 | opus | R2 | todo | | | | | Contract: test_sim_link |
| S10 | Scenario runner and file sink | 4 | opus | R1 | todo | | | | | Contract: test_sim_runner |
| S11 | MQTT sink | 4 | opus | R1 | todo | | | | | |
| S12 | Scenarios: day, event, storage, shore | 5 | sonnet | R1 | todo | | | | | |
| S13 | Scenarios: outage, restart, clock | 5 | opus | R1 | todo | | | | | |
| S14 | Scenarios: lost device, unsynced, pack, cold | 5 | sonnet | R1 | todo | | | | | |

Status: todo, dispatched, merged, verified, blocked. Tests: pass, fail, or blank.

## Integration

- [ ] All slices merged
- [ ] Deferred items applied
- [ ] Full suite run: SHA ______ result ______
- [ ] PR opened or updated (only when the owner asks)

## Deferred

- D-1: `.claude/checkpoint.txt` (written by the checkpoint hook) is not in `.gitignore`; no slice covers it

## Blocked


## Flaky

## Integrator log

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
- OPEN 2026-12-26 Temperature alarm thresholds: DESIGN section 12 prints 5.0 and 45.0, the field and S1 registry use whole degrees. Holds S4 (orchestrator)
