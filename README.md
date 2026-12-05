# QDC — Self-hosted AI phone gateway

**Pre-release source draft; not a deployable gateway.**

This draft contains selected existing QDC Python policy components for Chinese-language delivery intent, duplicate-reply suppression, human-handoff prompts, temporary call rules, task parsing and in-band DTMF detection. These are building blocks only; they do not establish live telephone connectivity.

## Local checks

Python 3.10+; run `python3 -m unittest discover -v`.

## Planned architecture

Cellular modem / chan_quectel → Asterisk → configurable call routing → SIP endpoint or real-time voice agent. Optional SMS, notification and recording services must be separately configured.

## Privacy and deployment

No production credentials, contact lists, call recordings, phone numbers, deployment backups or private network configuration are intentionally included. Do not commit live configuration or user records. Delivery handling is sample policy, not a recommended default; deployment must require explicit opt-in and never disclose verification codes without authorization.

## Release gates

- Match source against the deployed versions without exporting live records.
- Parameterize and audit the telephony, voice bridge, SIP, SMS, notifications, recording and deployment components.
- Review third-party licensing and select a license for first-party code before public release.
- Run an isolated clean deployment, integration tests and full secret/privacy review.
- Create a fresh Git repository without inherited production history.

This directory is a staging draft, not a complete or licensed public release.
