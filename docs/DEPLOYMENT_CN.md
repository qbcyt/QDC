# QDC 可移植组件预览

本阶段不是整套生产电话系统的复刻。目标是在独立 Debian 测试机安装 Qwen 兼容实时语音桥接与 FastAGI 通讯录网关。没有自动安装 Asterisk、Quectel 驱动或 SIPIS；没有验证真实 SIM、短信、云端会话或人工转接。不要覆盖现有生产配置。

## 安装

需要 systemd、Python 3.10+、python3-venv、可访问依赖源的网络。管理员先安装系统依赖，再执行：

    sudo sh deploy/install-components.sh

脚本先准备独立代码目录和 Python 虚拟环境，再切换 /opt/qdc。它初始化本地配置但不启动服务、不改动 Asterisk，且会拒绝覆盖已有配置及旧版普通目录安装。

后续升级请先在测试机停止 QDC 定时器和各服务，然后从新版检出目录执行：

    sudo python3 deploy/release.py upgrade LOCAL_RELEASE_NAME

回到先前安装的版本：

    sudo python3 deploy/release.py rollback initial

版本切换保留 /etc/qdc 和本地业务状态。成功后由管理员按原启用情况重启对应服务。旧版普通目录安装应先在新测试机迁移和核验配置，避免覆盖运行中的部署。Debian 容器 CI 只执行组件文件树安装和版本切换，不启动 systemd 或 Asterisk。

## 本地配置

在 /etc/qdc/voice.env 设置 QDC_REALTIME_URL 为自己的 Qwen 兼容 TLS WebSocket 地址，按服务商文档配置模型与语音。将 API key 写入 /etc/qdc/realtime.key（qdc 用户、0600 权限）。可选本地 greeting 文件为 8 kHz 单声道 PCM16LE，20 ms 对齐。无 greeting 时等待来电者先说话。

通讯录使用 /etc/qdc/contacts.txt，每行一个完整规范化号码，不存姓名，qdc 用户拥有、0600 权限。号码按完整字符串精确匹配，不自动推断国家码。缺失、损坏或无效号码回退人工。请勿将真实通讯录、配置、音频或密钥提交到 Git。

业务规则默认关闭，只有明确设置 QDC_ENABLE_DELIVERY_POLICY=1 才启用示例规则。系统不接入私人任务库。云端模型会接收来电音频；启用前应确认告知、同意、隐私及留存要求。模型输出无法保证完全遵守规则。

## 隔离试验

配置完成后手动启动 qdc-contacts、qdc-voice 和 qdc-relay 服务，用 systemctl status 核查。Asterisk 必须已经安装 AudioSocket 和 UUID 模块。deploy/extensions.qdc.example.conf 是单独的测试上下文示例，请手工审核、替换 SIP endpoint，并仅将测试分机关联到测试上下文。

AudioSocket 接入本机中继（默认 19036），中继再连接本机语音桥（默认 5004）。按 0 的协议事件或有效带内 DTMF 结束 AI 中继；后端断开、故障或超时也结束中继。日志仅记原因，不保存号码、录音、转录或会话标识。后端发来的控制帧不被视为真实来电者转接指令。

示例拨号计划使用 TryExec(AudioSocket(...)) 后进入人工 SIP 路由：任何仍存活的通话退出 AI 都尝试人工，包括后端结束和错误，而不是仅限显式按 0。真实 Asterisk/SIP 通道能否继续、能否接通须在隔离环境实测。语音转人工默认关闭，启用条件与 9900 接管见[生产差异说明](PARITY_CN.md)。停止服务不会恢复任何手工修改的 Asterisk 配置。

协议层已覆盖模拟双向音频、按 0、带内 DTMF、后端异常/结束与来电者挂断，但不是实体 SIM 通话验收。

## 后续发布门槛

实际生产代码逐项比对，硬件驱动和 SIPIS 许可证审查、云端模型真实会话、PVE 干净系统安装、SIP/蜂窝双向音频、DTMF 和转人工、故障降级、完整短信、通知、备份与恢复必须逐项测试。
