# CLAUDE.md

Monitoring and limited control for the SEM trailer battery and power system. Read `docs/VISION.md` before doing any work.

## This is a PUBLIC repository

Treat everything committed, pushed, or posted here as permanently public: code, docs, commit messages, branches, issues, PRs, logs, and images.

- **Never commit secrets.** This includes passwords, API keys, tokens, private keys, certificates' private material, WiFi credentials, MQTT credentials, and `.env` files.
- **Never commit sensitive details.** This includes server IPs and hostnames, SIM/IMEI/phone numbers, device serial numbers, trailer location or schedule, personal contact details, and names or contents of private repositories.
- Use obvious placeholders in examples, such as `YOUR_WIFI_PASSWORD`. Keep real values in git-ignored local files or on the server.
- Review `git diff --staged` for the items above before every commit.
- If a secret is committed, stop and tell the user at once. Deleting it in a later commit does not remove it from history; it must be revoked and replaced.
- If unsure whether something is safe to publish, ask first.

### Secret guard

`scripts/secret_guard.py` scans commits, commit messages, pushes, and agent git/gh commands, and blocks on a finding.

- Never bypass, weaken, or disable it. If it blocks you by mistake, tell the user. Marking a line `secret-guard: allow` needs the user's approval.
- It cannot read images, recognize every secret format, or detect hostnames and locations. You are still responsible for the review.
- Scan all tracked files: `python3 scripts/secret_guard.py all`
- Test it: `python3 -m unittest tests.test_secret_guard`

## Project rules

- Decisions in `docs/VISION.md` under "Fixed constraints" are settled. Do not change them without the user's approval.
- M1 (telemetry format and trailer simulator) is built. M2 (cloud software) is built from `docs/plans/cloud-m2/PLAN.md` and not deployed; later milestones are in planning. Do not write project code for them until the user asks.

## Multi-agent workflow

<!-- multi-agent-workflow policy v1.2. Update this copy when the source changes. -->

This repo uses a plan -> orchestrate -> slice -> integrate workflow.

- Planner (Opus or Fable): writes PLAN.md and the PROGRESS.md skeleton. Writes no code.
- Orchestrator (Sonnet, medium effort): runs the implement-plan skill. Dispatches, merges clean merges, runs targeted and contract tests, and updates PROGRESS.md. Never reads or edits source code.
- Integrator (Opus, medium effort): called by the orchestrator, fresh each time, for merge conflicts, cross-slice test failures, contract-test failures, and final integration.
- Slice agents (Opus, medium effort, by default; Sonnet, medium effort, for mechanical slices): implement one slice each, in their own worktree and branch. Haiku is not used for slices.

### Project commands

All agents use these exact commands. Telemetry, simulator, and cloud code is Python 3.9+. Cloud code is in `cloud/`; the dashboard is static files in `cloud/web/` with no build step. Third-party packages are allowed when pinned in `requirements.txt`. No firmware toolchain is chosen yet; update this section when one is.

- Install packages before tests: `python3 -m pip install -r requirements.txt`
- Targeted tests: `python3 -m unittest tests.test_<name>`
- Full suite: `python3 -m unittest discover tests`
- Lint and types: none configured
- Source-to-test mapping:
  - `scripts/<name>.py` -> `tests/test_<name>.py`
  - `telemetry/<name>.py` -> `tests/test_telemetry_<name>.py`
  - `sim/<name>.py` -> `tests/test_sim_<name>.py`
  - `sim/scenarios/*.json` -> `tests/test_sim_scn_*.py`
  - `cloud/<name>.py` -> `tests/test_cloud_<name>.py`
  - `cloud/web/*` -> `tests/test_cloud_static.py`
  - `deploy/*` -> `tests/test_cloud_deploy.py`

### Testing policy (all agents)

1. Slice agents run targeted tests only for the files they changed, once, after their final change. On failure, fix and run again. After 3 failed runs, stop and report the slice as blocked with the failing test names.
2. Do not run tests after intermediate edits. Do not re-run a passing test on unchanged code.
3. Only the integrator runs the full suite, and only during final integration: once, plus at most one re-run after fixes, with the `FULL_SUITE_OK=1` prefix. A hook blocks other full-suite runs.
4. A suspected flaky test may be re-run once. If it then passes, record it under Flaky in PROGRESS.md and move on.
5. Pipe test output through `2>&1 | tail -n 40`. Report results in 10 lines or fewer: pass and fail counts, and failing test names. Never paste full logs into reports or PROGRESS.md.
6. After each merge, the orchestrator runs targeted tests for the merge diff once and records the SHA and result in PROGRESS.md. Skip any run whose SHA already has a recorded pass.
7. At the end of a wave that included a slice exposing a shared interface, the orchestrator runs that slice's contract tests once. Failures go to the integrator. No full suite at wave boundaries.

### Review tiers

The planner assigns one tier per slice. Slice agents never change a tier. The orchestrator may raise a tier only when a trigger below applies, and must state which one.

- R0: tests and lint only. Default for docs, config, isolated UI, and diffs under 150 lines.
- R1: one Sonnet reviewer, read-only, report of 300 words or fewer against the slice's acceptance criteria.
- R2: deep review on Opus. Only for changes to shared interfaces or contracts, security or data-integrity code, diffs over 400 lines, or an R1 that found a blocking issue.
- R2 on Fable: only with the user's explicit approval, for unusual complexity or risk. The planner may request it in the slice (`R2-fable: <reason>`); the orchestrator asks the user before running it, uses Opus if not approved, and records the decision in PROGRESS.md.

### PROGRESS.md

- Lives next to the plan file. It and git are the record of run state; conversation history is not.
- Only the orchestrator edits it. Slice agents never touch it.
- Update and commit it after every slice state change, message `progress: <slice> <status>`, and push with the merge.
- Status values: todo, dispatched, merged, verified, blocked.
- Change requests that arrive mid-run go under Deferred, not to a running agent, unless the user says otherwise.
- On resume, rebuild state from PROGRESS.md and `git log` only. Do not re-read old transcripts or re-explore the codebase. If PROGRESS.md and git disagree, git wins.

### Plan format (planner)

Write the plan to `docs/plans/<plan-name>/PLAN.md` and a PROGRESS.md skeleton beside it. Put the branch name and plan path in the commit message. Each slice has:

- ID and title (S1, S2, ...)
- Goal: one or two sentences
- Files: exact paths to create or modify
- Interfaces: signatures or contracts the slice exposes or consumes
- Depends on: slice IDs, or none
- Wave: slices in the same wave are independent and can run in parallel
- Model: opus (default) or sonnet (mechanical: renames, boilerplate, config, docs, test scaffolding from a given spec). Both run at medium effort. No haiku.
- Review tier: R0, R1, R2, or R2-fable with a one-line reason
- Test targets: the test files or command the slice must pass
- Contract tests: for a slice that exposes a shared interface, the test file that later slices must also pass
- Acceptance: runnable commands and observable results, not prose
- Out of scope: what the slice must not touch

Each slice must be self-contained: an agent that reads only its slice and this file can finish it without exploring the codebase. Waves hold at most 3 slices by default.

Integration rules for the planner:
- Slices in the same wave must not list any of the same files. If two slices must touch one file, put them in different waves.
- Shared-interface slices go in the earliest wave and ship their contract tests with them.
- End the plan with an Integration notes section: the cross-slice touchpoints (shared files, registries, routes, config, migrations) and what the integrator should check at each.
