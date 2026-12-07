# 隔离 SIP 实验配置

本步骤只适用于专用 Debian 测试机。未自动安装 Asterisk、驱动或公网 SIP 服务；不应覆盖已有 pjsip.conf / extensions.conf。以 Asterisk 22 的 PJSIP 端点、认证、AoR 和 AudioSocket 文档为依据。

## 预检

在已有可用 Asterisk 的独立测试机，使用有权限访问本机 CLI 的账号运行：

    python3 asterisk_preflight.py
    python3 asterisk_preflight.py --require-modem

仅输出指定模块是否处于 Running 状态，不输出配置、SIP 账户、号码或设备信息。第二个命令额外要求 chan_quectel。预检通过不代表 modem、通话或 SIP 注册成功。

## 生成实验 SIP 账户

运行 sip_setup.py --help，指定本机私有/VPN IPv4 地址、未占用 SIP 端口以及独立的本地 .conf 路径。生成随机密码，输出文件权限 0600，拒绝覆盖现有文件。生成器拒绝在 Git 工作树内生成凭据；不要把生成文件发给第三方；需要由管理员根据 Asterisk 用户权限安全安装。

示例使用 UDP，仅限受信任的专用实验网或加密 VPN；不得直接暴露到互联网。生产使用须另行设计 TLS/SRTP、VPN、防火墙、RTP 和防盗打策略。禁止端口转发至公网。实验端点 qdc-handset 只允许单一注册，拨号计划仅提供 Echo 测试，不提供任何蜂窝外呼入口。

审核并手工导入生成的 PJSIP 片段以及 deploy/extensions.qdc-handset.example.conf。将已有 QDC 实验拨号计划的 HUMAN_ENDPOINT 与 SMS_ENDPOINT 替换为 qdc-handset。不要将受限 handset context 包含进任何外呼或 trunk context。人工复核后在实验机加载配置；传输配置变更可能需要完整重启。不要对生产系统操作。

在 SIP 客户端填写本地生成的凭据，通过受信网络注册，拨打 9000 验证双向音频。随后另行测试从 Asterisk 发起的实验来电及 SMS MESSAGE。真实 SIM 的入站、出站、DTMF、短信重组、移动网络切换和故障自愈仍需实机验证。

## 官方参考

- [Asterisk PJSIP Configuration Examples](https://docs.asterisk.org/Configuration/Channel-Drivers/SIP/Configuring-res_pjsip/res_pjsip-Configuration-Examples/)
- [AudioSocket](https://docs.asterisk.org/Asterisk_22_Documentation/API_Documentation/Dialplan_Applications/AudioSocket/), [UUID](https://docs.asterisk.org/Asterisk_22_Documentation/API_Documentation/Dialplan_Functions/UUID/), [MessageSend](https://docs.asterisk.org/Asterisk_22_Documentation/API_Documentation/Dialplan_Applications/MessageSend/)
- [Asterisk CLI Syntax and Help Commands](https://docs.asterisk.org/Operation/Asterisk-Command-Line-Interface/CLI-Syntax-and-Help-Commands/)

## 可选 SIPIS 接入

向 Acrobits 获取合适的 SIPIS 授权及对应客户端配置。Groundwire 默认可使用 Acrobits 的 SIPIS 服务器，第三方托管注册意味着 SIPIS 需要该专用 SIP 账号凭据。使用 deploy/pjsip.qdc-sipis.example.conf 建立独立的 TLS/SRTP 端点，并加载其消息拒绝上下文。替换每个模板字段，在防火墙与 PJSIP ACL 同时限制所选网络及地址族，勿沿用 UDP 试验账号或允许公网任意来源注册。根据授权的 SIPIS 实例确认 TLS 证书、NAT、账号与媒体路径，先检查前台/后台注册互换，再验收锁屏唤醒、接听、双向 RTP 和挂机。

真实 SIPIS 登录及注册切换待验收。此配置依赖合法获取的 Acrobits 服务。独立的 UDP 中继与状态处理见 [生产组件部署预览](PRODUCTION_COMPONENTS_CN.md)。参见 [Acrobits SIPIS 安装文档](https://doc.acrobits.net/server-components/sipis/installation/)。
