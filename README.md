# QDC — Self-hosted AI phone gateway

**Experimental component deployment preview; not a complete telephone gateway.**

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

The portable realtime bridge and contact gate have installation templates; see [Chinese deployment guide](docs/DEPLOYMENT_CN.md). Use a dedicated test host only. Hardware, production transfer, and real provider integration are not validated. License review remains pending.

## Relay preview

The loopback AudioSocket relay handles key zero, in-band DTMF, backend closure and bounded failures. The isolated dialplan attempts the human SIP route after a live channel returns from AI. No live Asterisk/SIP transfer has been verified; speech-triggered transfer remains disabled.

## SMS and hardware preview

An opt-in inbound SMS validation AGI and SIP MESSAGE template preserve the original Base64 payload. No SMS content storage, outgoing SMS API or cloud forwarding is enabled. See [SMS guide](docs/SMS_CN.md) and [hardware prerequisites](docs/HARDWARE_CN.md). Real modem and SIP client validation remains outstanding.

## Operations preview

Read-only loopback health checks and explicitly invoked metadata-only Bark/Telegram notification adapters are available. They are not wired to production events and do not send SMS contents. See [operations guide](docs/OPERATIONS_CN.md).
