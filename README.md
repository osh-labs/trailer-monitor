# trailer-monitor

Monitoring and control for the SEM trailer battery and power system.

Status: M1 (telemetry format and trailer simulator) is built. No firmware or cloud code yet.

| Document | Contents |
|---|---|
| [PRD.md](docs/PRD.md) | Requirements by release, acceptance tests, items awaiting the owner |
| [VISION.md](docs/VISION.md) | Start here: purpose, fixed constraints, architecture, modes, roadmap, risks |
| [DECISIONS.md](docs/DECISIONS.md) | What is decided, open, deferred, and rejected; survey checklist |
| [HARDWARE.md](docs/HARDWARE.md) | Equipment, limits, and planning numbers |
| [MONITORING.md](docs/MONITORING.md) | Phase 2: data, alarms, cloud, firmware, build order |
| [CONTROL.md](docs/CONTROL.md) | Phase 3: interlock, relays, remote rules, heater, storage reserve |
| [SOURCES.md](docs/SOURCES.md) | References |
| [TELEMETRY_PLAN.md](docs/TELEMETRY_PLAN.md) | Design of the telemetry format and trailer simulator |
| [plans/telemetry-m1/](docs/plans/telemetry-m1/) | Implementation plan and progress for that design |
| [plans/cloud-m2/](docs/plans/cloud-m2/) | Plan for the cloud service, dashboard, and alerts (M2). Not started; awaiting the owner's decisions |

After cloning, enable the secret-scanning git hooks (requires Python 3.9+):

```
git config core.hooksPath .githooks
```
