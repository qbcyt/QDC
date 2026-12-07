# 硬件与 Asterisk 安装前检查

生产参考环境为 Debian 13 / Asterisk 22 系列。公开仓库不含 modem 固件、私有驱动二进制、SIPIS/Groundwire 商业软件或生产配置。仓库提供 QDC 驱动补丁和独立构建，不自动安装模块。

在独立 Debian/PVE 测试环境先选择支持语音和短信的具体 modem、确认 USB 串口和音频接口、固定驱动来源与版本及其许可证。按该驱动文档配置串口权限；验证 Asterisk 的 chan_quectel 模块、PJSIP、AGI、AudioSocket、UUID、TryExec 和 MessageSend。分别验证来电、呼出、双方音频、DTMF、短信和失联恢复。不能仅凭 USB 识别成功认定语音功能正常。

将 SIP 客户端配置指向自己建立的 endpoint，并独立测试 NAT、RTP 双向流量、TLS、注册过期和移动网络切换。SIPIS 或 Groundwire 需用户自行安装及授权，不应重分发商业软件。现有生产路由继续保持不变。

将已审查的驱动源码独立检出到完整提交 SHA。作为普通用户，使用目标版本 Asterisk 的开发头文件及驱动所需的 autotools、编译器和依赖库，在新的空目录构建：

    sh deploy/build-quectel.sh --qdc-patch SOURCE_CHECKOUT 3d45c7f072131296a7e3c1a4faf5bb18751dbd87 22.11.0 EMPTY_BUILD_DIR ASTERISK_HEADERS

源码来自 [锁定的上游版本](https://github.com/IchthysMaranatha/asterisk-chan-quectel/tree/3d45c7f072131296a7e3c1a4faf5bb18751dbd87)。如已将 Asterisk 开发头安装在系统路径，可省略末尾的 ASTERISK_HEADERS。不带 --qdc-patch 则构建操作者自己锁定的上游源码。QDC 补丁库见 [第三方目录](../third_party/chan_quectel/README.md)。

此脚本仅在独立目录构建，不安装、不加载。驱动具体串口、ALSA 设备、固件和许可按上游核对。部署模板见 deploy/quectel.conf.example 和 deploy/extensions.qdc-modem.example.conf。USB 音频版使用上游的 UAC 配置，串口模板只用于匹配的驱动版本。先复核设备权限、模块 ABI 和单次通话，再做短信及长期运行验收。参见 [验收与第三方来源](RELEASE_CHECKS_CN.md)。

可先参考 [隔离 SIP 实验配置](SIP_LAB_CN.md)，验证 Asterisk 模块和 SIP 客户端。驱动来源、硬件安装和实机通话仍未完成验收。
