# PROGRESS: telemetry format and trailer simulator (M1)

Plan: docs/plans/telemetry-m1/PLAN.md
Integration branch: claude/beautiful-clarke-owyzve   Base: main
Updated: 2026-12-25 by planner (skeleton only; the orchestrator owns this file from the first dispatch)
Current wave: 0 of 6   Max parallel: 3

## Next step

Wait for the owner to answer decisions D1 to D14 in docs/TELEMETRY_PLAN.md, section 15. Do not dispatch until then.

## Slices

| ID | Title | Wave | Model | Review | Status | Slice branch | Merge SHA | Tested SHA | Tests | Notes |
|----|-------|------|-------|--------|--------|--------------|-----------|------------|-------|-------|
| S1 | Registry and checker | 1 | opus | R2 | todo | | | | | Contract: test_telemetry_registry |
| S2 | CBOR subset codec | 1 | sonnet | R1 | todo | | | | | Contract: test_telemetry_cbor |
| S3 | Project commands and layout | 1 | sonnet | R0 | todo | | | | | No test target |
| S4 | Message codec and golden vectors | 2 | opus | R2 | todo | | | | | Contract: test_telemetry_messages |
| S5 | Slot codec | 2 | opus | R2 | todo | | | | | Contract: test_telemetry_compact |
| S6 | Plant model | 2 | opus | R1 | todo | | | | | Contract: test_sim_model |
| S7 | Telemetry tools and reference document | 3 | sonnet | R0 | todo | | | | | |
| S8 | Generated C header | 3 | sonnet | R0 | todo | | | | | Skip if D13 is "defer" |
| S9 | Device fronts | 3 | opus | R1 | todo | | | | | Contract: test_sim_devices |
| S10 | Twin: sampling, aggregates, totals, clock | 4 | opus | R1 | todo | | | | | Contract: test_sim_twin |
| S11 | Alarm engine | 4 | opus | R1 | todo | | | | | Contract: test_sim_alarms |
| S12 | Link, outage ring, and backfill | 4 | opus | R2 | todo | | | | | Contract: test_sim_link |
| S13 | Scenario runner and file sink | 5 | opus | R1 | todo | | | | | Contract: test_sim_runner |
| S14 | MQTT sink | 5 | opus | R1 | todo | | | | | |
| S15 | Scenarios: day, event, storage, shore | 6 | sonnet | R1 | todo | | | | | |
| S16 | Scenarios: outage, restart, clock | 6 | opus | R1 | todo | | | | | |
| S17 | Scenarios: lost device, unsynced, pack, cold | 6 | sonnet | R1 | todo | | | | | |

Status: todo, dispatched, merged, verified, blocked. Tests: pass, fail, or blank.

## Integration

- [ ] All slices merged
- [ ] Deferred items applied
- [ ] Full suite run: SHA ______ result ______
- [ ] PR opened or updated (only when the owner asks)

## Deferred

## Blocked

- All slices: owner approval of the plan and decisions D1 to D14; needs the owner

## Flaky

## Integrator log

## Decisions

- 2026-12-25 Plan drafted; D1 to D14 open (planner)
