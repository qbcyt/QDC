# QDC · Self-hosted AI phone gateway

[简体中文](README_CN.md) · [Try it offline](#try-it-offline) · [Compatibility](docs/ALPHA.md) · [Roadmap](ROADMAP.md) · [Contribute](CONTRIBUTING.md)

[![Component tests](https://github.com/qbcyt/QDC/actions/workflows/test.yml/badge.svg?branch=main)](https://github.com/qbcyt/QDC/actions/workflows/test.yml)
[![Preview](https://img.shields.io/badge/preview-v0.1.0--alpha.1-965500)](docs/ALPHA.md)

Keep a physical SIM in a cellular modem and route incoming calls through Asterisk to a SIP handset or a voice assistant. A caller can press **0** to request a human. QDC also handles UTF-8 SMS and offers optional router helpers for direct connectivity without a VPS.

**Alpha preview.** The components have automated tests. A complete installation with a real SIM, handset and cloud voice provider still needs independent validation.

## Try it offline

On Linux or macOS with Python 3.11+, run from a checkout or extracted source directory. No packages, keys, modem or live phone numbers are needed.

```sh
python3 -B demo.py
```

```text
Known caller -> human
Unknown caller -> assistant
Simulated assistant (local policy) -> 您好，是送件还是上门取件呢？
Key 0 detected -> request human handoff
Missing contacts -> human
UTF-8 SMS -> 6 characters, 10 bytes
```

The assistant asks whether the courier is delivering or collecting a parcel. The demo uses the local reply policy, a temporary contacts file, a synthesized keypad tone and a sample message. It never calls a model, places a call or sends an SMS.

## How a call moves through QDC

```mermaid
flowchart LR
  SIM[SIM + Quectel modem] -->|chan_quectel| PBX[Asterisk]
  PBX -->|FastAGI| Gate{Contact check}
  Gate -->|Known or invalid data| SIP[SIP handset]
  Gate -->|Unknown| Relay[AudioSocket relay]
  Relay <--> Bridge[Voice bridge]
  Bridge <--> Cloud[Optional cloud model]
  Relay -->|Key 0 or fallback| SIP
  PBX -->|SMS_BASE64| SMS[SMS decoder]
```

Cloud voice services receive call audio when enabled. Review consent, retention and access controls before testing. Keep recording and forwarding disabled until explicitly authorized. See [Security](SECURITY.md).

## Build and operate

- [Alpha installation, upgrade and compatibility](docs/ALPHA.md) covers isolated Debian staging.
- [Hardware](docs/HARDWARE_CN.md), [SIP lab](docs/SIP_LAB_CN.md), [deployment](docs/DEPLOYMENT_CN.md) and [router helpers](router/README.md) provide detailed instructions in Chinese.
- [Validation checklist](docs/RELEASE_CHECKS_CN.md) and [deployment differences](docs/PARITY_CN.md) distinguish build checks from hardware acceptance.
- [Changelog](CHANGELOG.md) tracks releases. Use [synthetic reports](https://github.com/qbcyt/QDC/issues/new/choose) for reproducible issues.

## License

Original QDC code and documentation use the [MIT License](LICENSE). The [chan_quectel patch](third_party/chan_quectel/README.md) retains [GPLv2](third_party/chan_quectel/LICENSE.txt). Third-party services and software retain their own terms.
