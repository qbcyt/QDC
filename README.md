# QDC — 自建 AI 电话网关 / Self-hosted AI Phone Gateway

**将国内实体 SIM 卡的电话和短信能力延伸到有网络的手机。**

**Bring a physical SIM's voice and SMS connectivity to an IP-connected handset.**

> 开发预览 / Development preview — 源码已公开，尚不是完整一键部署产品；许可证审核与真实硬件验收仍在进行。 Source is publicly available; a complete installation, hardware validation and licensing review are pending.

## 为什么做 QDC？

部分海外版 iPhone 无法直接开通中国大陆运营商的手机 eSIM。QDC 的设计思路是把实体 SIM 卡放在自建通信设备上，通过 Asterisk 和 SIP 将电话、短信接入手机；在这个基础上增加 AI 接听与智能路由。它不是 eSIM 破解、写卡工具，也不会修改手机的运营商限制。

## 技术架构 / Architecture

```mermaid
flowchart TD
    A["实体 SIM / Cellular network"] --> B["Quectel modem + chan_quectel"]
    B --> C["Asterisk"]
    C --> D["FastAGI contact gate"]
    D -->|Known contact / fallback| E["SIP client"]
    D -->|Unknown caller| F["AudioSocket relay"]
    F <--> G["Realtime voice bridge"]
    G <--> H["Qwen-compatible API"]
    F -->|DTMF 0 or fault| E
    B --> I["SMS_BASE64"]
    I --> J["Validation AGI"]
    J --> K["SIP MESSAGE"]
```

以上为目标架构；完整的 SIM、SIP 和云端服务集成仍需实机验收。AI 语音使用第三方云端时会传输通话音频，并非全程离线。

## 当前功能 / Current status

| 组件 | 公开仓库状态 |
| --- | --- |
| 联系人分流与异常回退 | 已移植，模拟测试通过 |
| 实时 AI 语音与 AudioSocket | 已移植，模拟双向音频通过 |
| 按 0 转人工与故障降级 | 中继测试通过，真实 SIP 待验收 |
| SMS_BASE64 短信校验 | 已移植，真实 modem 到手机待验收 |
| Bark / Telegram 通知 | 固定事件队列及定时消费，未接入生产事件 |
| 健康检查 | 本机 TCP 监听检查 |
| Debian / systemd | 组件安装模板，完整部署待验收 |
| 硬件驱动、外呼、SIPIS、备份恢复 | 后续工作 |

## English overview

QDC is a self-hosted cellular-to-IP telephony gateway project motivated by the eSIM compatibility limitations of some international iPhones in mainland China. A physical SIM remains in a modem; Asterisk routes calls to a SIP client or a realtime voice agent. The published preview includes portable routing, AudioSocket, SMS validation, and privacy-minimized notification components. It is not an eSIM unlock or a fully validated turnkey gateway.

Real caller data, credentials, production topology and private configurations are excluded from the public source. The project does not enable recording or external SMS-content forwarding by default. Review applicable telecom, privacy and consent requirements before deployment. Licensing review is pending; public visibility alone is not an open-source license.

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

Read-only loopback health checks and explicitly invoked metadata-only Bark/Telegram notification adapters are available. An opt-in SQLite outbox supports per-channel retries and deduplication; see [notification queue guide](docs/NOTIFY_QUEUE_CN.md). They are not wired to production events and do not send SMS contents. See [operations guide](docs/OPERATIONS_CN.md).

## Isolated SIP lab

Read-only Asterisk module preflight, private generated PJSIP credentials and a restricted handset echo context are provided; see [SIP lab guide](docs/SIP_LAB_CN.md). The lab permits no cellular dial-out.
