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
- Test it: `python3 -m unittest discover tests`

## Project rules

- Decisions in `docs/VISION.md` under "Fixed constraints" are settled. Do not change them without the user's approval.
- Status is planning. Do not write project code until the user asks.
