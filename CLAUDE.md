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

## Project rules

- Decisions in `docs/VISION.md` under "Fixed constraints" are settled. Do not change them without the user's approval.
- Status is planning. Do not write code until the user asks.
