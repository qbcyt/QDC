# Roadmap / 路线图

These are acceptance goals, not release dates. Each hardware report should name the public commit, lab versions and observed result using synthetic identifiers.

- [x] **Offline preview** · Run the call and SMS walkthrough without hardware. 无硬件演示与自动测试。
- [ ] **Modem lab** · Load the patched module on an isolated host. Verify two-way audio and multipart Unicode SMS with test devices. 独立设备验证驱动、通话及多段短信。
- [ ] **Handoff** · Compare key 0 and owner takeover during a test call. Confirm the assistant disconnects and record failure behavior. 验证人工接管和异常回退。
- [ ] **Mobility** · Check foreground registration, locked-screen push and hangup on Wi-Fi and cellular. 验证不同网络的接听和挂机。
- [ ] **Release candidate** · Reproduce clean installation, configuration preservation and recovery on a second lab host. Publish a redacted compatibility report. 第二台测试机复验安装升级并发布脱敏结果。

See the [checklist](docs/RELEASE_CHECKS_CN.md) and [contribution guide](CONTRIBUTING.md).
