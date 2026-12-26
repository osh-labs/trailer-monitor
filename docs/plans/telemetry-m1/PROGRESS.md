# PROGRESS: telemetry format and trailer simulator (M1)

Plan: docs/plans/telemetry-m1/PLAN.md
Integration branch: set at build start   Base: main
Updated: 2026-12-25 by planner (skeleton only; the orchestrator owns this file from the first dispatch)
Current wave: 0 of 5   Max parallel: 3

## Next step

Decisions D1 to D13 are answered. Wait for the owner to ask for the build, then dispatch S1, S2, S3 (wave 1).

## Slices

| ID | Title | Wave | Model | Review | Status | Slice branch | Merge SHA | Tested SHA | Tests | Notes |
|----|-------|------|-------|--------|--------|--------------|-----------|------------|-------|-------|
| S1 | Registry and checker | 1 | opus | R2 | todo | | | | | Contract: test_telemetry_registry |
| S2 | Project layout | 1 | sonnet | R0 | todo | | | | | No test target |
| S3 | Plant model | 1 | opus | R1 | todo | | | | | Contract: test_sim_model |
| S4 | Message builder and golden examples | 2 | opus | R2 | todo | | | | | Contract: test_telemetry_messages |
| S5 | Device fronts | 2 | opus | R1 | todo | | | | | Contract: test_sim_devices |
| S6 | Alarm engine | 2 | opus | R1 | todo | | | | | Contract: test_sim_alarms |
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

## Blocked

- All slices: the owner has not yet asked for the build to start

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
