# QDC — 自建 AI 电话网关 / Self-hosted AI Phone Gateway

[English](README.md) · [路线图](ROADMAP.md) · [参与贡献](CONTRIBUTING.md)

**将国内实体 SIM 卡的电话和短信能力延伸到有网络的手机。**

**Bring a physical SIM's voice and SMS connectivity to an IP-connected handset.**

> 开发预览 / Development preview — 源码已公开，尚不是完整一键部署产品；真实硬件验收仍在进行。 Source is publicly available; full installation and hardware validation are pending.

[版本更新 / Changelog](CHANGELOG.md) · v0.1.0-alpha.1 新增离线演示。

## 无硬件快速体验

在 macOS 或 Linux 的仓库根目录运行 `python3 -B demo.py`（Python 3.11+）。脚本使用临时通讯录和合成音频，依次展示熟人直转、陌生来电、模拟助手追问、按 0 请求人工、通讯录缺失回退和短信统计。无需 SIM、密钥或网络。助手使用固定规则，未接通真人或云模型。

[生产差异审计与 9900 启用指南](docs/PARITY_CN.md) · [历史修复](CHANGELOG.md)

[Zero-VPS 路由器配套程序与部署指南](router/README.md) · 动态 DNS、IPv6 防火墙和 Wi-Fi 推送直连。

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
| 机主拨 9900 主动接管 | 可选单线路拨号计划，真实接管待验收 |
| 映射健康告警与录音保留 | 可选本机检查和清理工具，默认不发送、不删除 |
| SMS_BASE64 短信校验 | 已移植，真实 modem 到手机待验收 |
| Bark / Telegram 通知 | 固定事件队列、可选 FastAGI 事件入口及定时消费 |
| Quectel 与 SIPIS | Quectel GPLv2 补丁、独立构建及 SIPIS TLS 配置，实机待验收 |
| 外呼、出站短信及 TradingView | 可选本机 AMI 接入，按本地号码白名单配置 |
| Hermes、Gemini | 机主临时转接入口、固定类别文本备用 |
| Debian 与恢复 | 组件安装、升级、回滚和加密配置备份 |
| 生产组件 | 可配置 SIPIS 中继、有限硬件自愈和私有通话记录后台，待独立实机验收 |

## English overview

QDC is a self-hosted cellular-to-IP telephony gateway project motivated by the eSIM compatibility limitations of some international iPhones in mainland China. A physical SIM remains in a modem; Asterisk routes calls to a SIP client or a realtime voice agent. The published preview includes portable routing, AudioSocket, SMS validation, and privacy-minimized notification components. It is not an eSIM unlock or a fully validated turnkey gateway.

Real caller data, credentials, production topology and private configurations are excluded from the public source. The project does not enable recording or external SMS-content forwarding by default. Review applicable telecom, privacy and consent requirements before deployment.

## 许可证 / License

QDC 自编代码和文档采用 [MIT 许可证](LICENSE)。[chan_quectel 驱动补丁](third_party/chan_quectel/README.md)适用 [GPLv2](third_party/chan_quectel/LICENSE.txt)。其他第三方软件和服务遵循各自的许可条款。

Original QDC code and documentation are licensed under the [MIT License](LICENSE). The chan_quectel driver patch remains under [GPLv2](third_party/chan_quectel/LICENSE.txt). Other third-party software and services retain their own terms.

## Local checks

Python 3.10+; run `python3 -m unittest discover -v`.

## Planned architecture

Cellular modem / chan_quectel → Asterisk → configurable call routing → SIP endpoint or real-time voice agent. Optional SMS, notification and recording services must be separately configured.

## Privacy and deployment

No production credentials, contact lists, call recordings, phone numbers, deployment backups or private network configuration are intentionally included. Do not commit live configuration or user records. Delivery handling is sample policy, not a recommended default; deployment must require explicit opt-in and never disclose verification codes without authorization.

## 部署与验收 / Deployment and verification

- [Debian 安装、升级及回滚](docs/DEPLOYMENT_CN.md)
- [Quectel 硬件](docs/HARDWARE_CN.md)、[SIPIS 实验环境](docs/SIP_LAB_CN.md)及[短信路由](docs/SMS_CN.md)
- [外呼、短信、Hermes、Gemini 与 TradingView](docs/INTEGRATIONS_CN.md)
- [可选通知队列](docs/NOTIFY_QUEUE_CN.md)和[加密备份](docs/OPERATIONS_CN.md)
- [SIPIS 中继、硬件自愈和通话记录后台](docs/PRODUCTION_COMPONENTS_CN.md)
- [实机验收与第三方来源](docs/RELEASE_CHECKS_CN.md)
