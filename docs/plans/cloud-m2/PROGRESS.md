# PROGRESS: cloud service, dashboard, and alerts (M2)

Plan: docs/plans/cloud-m2/PLAN.md
Integration branch: claude/inspiring-curie-7261wx   Base: main
Updated: 2026-12-26 by orchestrator
Current wave: 1 of 6   Max parallel: 3

## Next step

Wait for S1, S2, S3; merge each as it completes. S5 and S15 have no dependencies and take the next free places.

## Slices

| ID | Title | Wave | Model | Review | Status | Slice branch | Merge SHA | Tested SHA | Tests | Notes |
|----|-------|------|-------|--------|--------|--------------|-----------|------------|-------|-------|
| S1 | Database | 1 | opus | R2 | merged | claude/inspiring-curie-7261wx--S1 (local) | bdb8951 | bdb8951 | pass | Contract: test_cloud_db. R2 running |
| S2 | Settings and project layout | 1 | sonnet | R1 | verified | claude/inspiring-curie-7261wx--S2 (local) | 81f1f32 | 81f1f32 | pass | Tests on 3.13 and 3.9; R1 pass. S13: use the default of `problems(live=)` |
| S3 | Login check and roles | 1 | opus | R2 | merged | claude/inspiring-curie-7261wx--S3 (local) | 58d8127 | 58d8127 | pass | Contract: test_cloud_auth. R2 running. S13: give `Access` the real clock, also with `serve --clock data` |
| S4 | Ingest | 2 | opus | R2 | todo | | | | | Contract: test_cloud_ingest |
| S5 | Broker connection of the service | 2 | opus | R1 | dispatched | | | | | |
| S6 | Web core | 2 | opus | R2 | dispatched | | | | | Contract: test_cloud_web |
| S7 | Alarm book | 3 | opus | R2 | todo | | | | | Contract: test_cloud_alarmbook |
| S8 | Read side | 3 | opus | R1 | todo | | | | | Contract: test_cloud_api_read |
| S9 | Requests to the trailer | 3 | opus | R2 | todo | | | | | Contract: test_cloud_api_write |
| S10 | Alerts | 4 | opus | R2 | todo | | | | | |
| S11 | Event reports and energy | 4 | opus | R1 | todo | | | | | Contract: test_cloud_api_reports |
| S12 | Dashboard shell; Now, Alarms, Health views | 4 | opus | R1 | todo | | | | | Contract: test_cloud_static |
| S13 | Service and command line | 5 | opus | R2 | todo | | | | | Contract: test_cloud_service |
| S14 | Dashboard: Trends, Settings, Reports views | 5 | opus | R1 | todo | | | | | |
| S15 | Backup | 5 | sonnet | R1 | dispatched | | | | | |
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
- OPEN 2026-12-26 Device-state column names: PLAN section 5 `<group>_state` collides with registry fields `orion_state` and `solar_state`. S1 used `<group>_device_state` (recommended). S4 and S8 wait for the answer
- 2026-12-26 The owner asked for the build (implement-plan m2); PLAN.md section 12 steps 3 and 4 done by the orchestrator
- 2026-12-26 Slice and integrator branches stay local in this container and are not pushed; only claude/inspiring-curie-7261wx is pushed (session branch rule; same as M1) (orchestrator)
- 2026-12-26 Environment: Python 3.13 with requirements.txt installed; post-merge targeted tests also run on Python 3.9 via uv (orchestrator)
