# v0.1.0-alpha.1 · Release notes / 发布说明

First tagged preview of the call routing, voice bridge and SMS components. Run the new offline demo before setting up a lab. No production migration is included.

首个带版本标签的组件预览。新增离线演示、误触发回归测试和双语入口。未包含生产迁移或全套电话服务安装。

## Compatibility / 兼容性

| Component | Evidence | Limit |
| --- | --- | --- |
| Python 3.11 and 3.13 | Linux CI component tests | Other versions outside CI |
| Debian 13 | Container installation, switch and rollback | Live systemd services require a lab |
| Asterisk 22.11.0 | Driver build against pinned headers | Module load and dialplan pending |
| Quectel modem + SIM | Synthetic audio and SMS only | Carrier calls, long SMS and audio pending |
| SIP handset, SIPIS and cloud voice | Component tests | Push, live handoff and end-to-end speech pending |

## Install and upgrade / 安装与升级

Verify the attached source archive against SHA256SUMS in the same directory.

```sh
shasum -a 256 -c SHA256SUMS
tar -xzf QDC-v0.1.0-alpha.1.tar.gz
cd QDC-v0.1.0-alpha.1
python3 -B demo.py
```

For component staging only, use a fresh disposable Debian 13 VM with systemd, Python, python3-venv and dependency access. Review [deployment steps](DEPLOYMENT_CN.md) first.

```sh
sudo sh deploy/install-components.sh v0.1.0-alpha.1
```

The installer does not supply Asterisk, the modem driver or SIPIS. For an existing lab, back up private configuration and record the previous release path first. Stage a unique version, inspect the active symlink and validate configuration before starting services. Restore the prior version and configuration if checks fail. Never overwrite a live gateway with this preview.

仅在独立 Debian 13 测试机安装。升级前备份配置并记录旧版本，按[部署指南](DEPLOYMENT_CN.md)切换和回滚。驱动编译通过不代表通话、短信、推送或真人接管已通过实机验收。
