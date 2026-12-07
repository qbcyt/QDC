# 硬件与 Asterisk 安装前检查

生产参考环境为 Debian 13 / Asterisk 22 系列。公开仓库不含 modem 固件、私有驱动二进制、SIPIS/Groundwire 商业软件或生产配置。当前尚无经过验证的通用 Quectel 驱动安装程序。

在独立 Debian/PVE 测试环境先选择支持语音和短信的具体 modem、确认 USB 串口和音频接口、固定驱动来源与版本及其许可证。按该驱动文档配置串口权限；验证 Asterisk 的 chan_quectel 模块、PJSIP、AGI、AudioSocket、UUID、TryExec 和 MessageSend。分别验证来电、呼出、双方音频、DTMF、短信和失联恢复。不能仅凭 USB 识别成功认定语音功能正常。

将 SIP 客户端配置指向自己建立的 endpoint，并独立测试 NAT、RTP 双向流量、TLS、注册过期和移动网络切换。SIPIS 或 Groundwire 需用户自行安装及授权，不应重分发商业软件。现有生产路由继续保持不变。

待完成：固定可再现的驱动构建来源、独立 Asterisk 配置与安装脚本，以及真实 SIM / SIP 测试矩阵。不得在未验收前称为完整部署版。

可先参考 [隔离 SIP 实验配置](SIP_LAB_CN.md)，验证 Asterisk 模块和 SIP 客户端。驱动来源、硬件安装和实机通话仍未完成验收。
