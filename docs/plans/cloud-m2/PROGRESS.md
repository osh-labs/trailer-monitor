# PROGRESS: cloud service, dashboard, and alerts (M2)

Plan: docs/plans/cloud-m2/PLAN.md
Integration branch: not set (the planner sets it when the owner asks for the build)   Base: main
Updated: 2026-12-26 by planner (skeleton; decisions recorded)
Current wave: not started (0 of 6)   Max parallel: 3

## Next step

Wait for the owner to ask for the build. Then the planner does PLAN.md section 12, steps 3 and 4. Then: dispatch S1, S2, S3 (wave 1).

## Slices

| ID | Title | Wave | Model | Review | Status | Slice branch | Merge SHA | Tested SHA | Tests | Notes |
|----|-------|------|-------|--------|--------|--------------|-----------|------------|-------|-------|
| S1 | Database | 1 | opus | R2 | todo | | | | | Contract: test_cloud_db |
| S2 | Settings and project layout | 1 | sonnet | R1 | todo | | | | | |
| S3 | Login check and roles | 1 | opus | R2 | todo | | | | | Contract: test_cloud_auth |
| S4 | Ingest | 2 | opus | R2 | todo | | | | | Contract: test_cloud_ingest |
| S5 | Broker connection of the service | 2 | opus | R1 | todo | | | | | |
| S6 | Web core | 2 | opus | R2 | todo | | | | | Contract: test_cloud_web |
| S7 | Alarm book | 3 | opus | R2 | todo | | | | | Contract: test_cloud_alarmbook |
| S8 | Read side | 3 | opus | R1 | todo | | | | | Contract: test_cloud_api_read |
| S9 | Requests to the trailer | 3 | opus | R2 | todo | | | | | Contract: test_cloud_api_write |
| S10 | Alerts | 4 | opus | R2 | todo | | | | | |
| S11 | Event reports and energy | 4 | opus | R1 | todo | | | | | Contract: test_cloud_api_reports |
| S12 | Dashboard shell; Now, Alarms, Health views | 4 | opus | R1 | todo | | | | | Contract: test_cloud_static |
| S13 | Service and command line | 5 | opus | R2 | todo | | | | | Contract: test_cloud_service |
| S14 | Dashboard: Trends, Settings, Reports views | 5 | opus | R1 | todo | | | | | |
| S15 | Backup | 5 | sonnet | R1 | todo | | | | | |
| S16 | Deployment files, broker test, runbook | 6 | opus | R2 | todo | | | | | Broker test skips without mosquitto and openssl |
| S17 | End-to-end tests with the simulator | 6 | opus | R1 | todo | | | | | |
| S18 | Documents | 6 | sonnet | R0 | todo | | | | | Uses the answers under Decisions |

Status: todo, dispatched, merged, verified, blocked. Tests: pass, fail, or blank.

## Integration

- [ ] All slices merged
- [ ] Deferred items applied
- [ ] Full suite run: SHA ______ result ______
- [ ] PR opened or updated (only when the owner asks)

## Deferred

## Blocked

## Flaky

## Integrator log

## Decisions

- 2026-12-26 D1 to D12 (PLAN.md section 3): each recommendation accepted as written (owner)
- 2026-12-26 CLAUDE.md "Project commands" updated for the cloud code, under D12 (planner, with the owner's approval)
