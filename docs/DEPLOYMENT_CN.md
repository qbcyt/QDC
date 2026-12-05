# QDC 可移植组件预览

本阶段不是整套生产电话系统的复刻。目标是在独立 Debian 测试机安装 Qwen 兼容实时语音桥接与 FastAGI 通讯录网关。没有自动安装 Asterisk、Quectel 驱动或 SIPIS；没有验证真实 SIM、短信、云端会话或人工转接。不要覆盖现有生产配置。

## 安装

需要 systemd、Python 3.10+、python3-venv、可访问依赖源的网络。管理员先安装系统依赖，再执行：

    sudo sh deploy/install-components.sh

脚本拒绝覆盖已有目录，不启动服务、不改动 Asterisk。若安装中断，请审查残留目录再手动清理；暂不支持自动升级。

## 本地配置

在 /etc/qdc/voice.env 设置 QDC_REALTIME_URL 为自己的 Qwen 兼容 TLS WebSocket 地址，按服务商文档配置模型与语音。将 API key 写入 /etc/qdc/realtime.key（qdc 用户、0600 权限）。可选本地 greeting 文件为 8 kHz 单声道 PCM16LE，20 ms 对齐。无 greeting 时等待来电者先说话。

通讯录使用 /etc/qdc/contacts.txt，每行一个完整规范化号码，不存姓名，qdc 用户拥有、0600 权限。号码按完整字符串精确匹配，不自动推断国家码。缺失、损坏或无效号码回退人工。请勿将真实通讯录、配置、音频或密钥提交到 Git。

业务规则默认关闭，只有明确设置 QDC_ENABLE_DELIVERY_POLICY=1 才启用示例规则。系统不接入私人任务库。云端模型会接收来电音频；启用前应确认告知、同意、隐私及留存要求。模型输出无法保证完全遵守规则。

## 隔离试验

配置完成后手动启动 qdc-contacts 和 qdc-voice 服务，用 systemctl status 核查。Asterisk 必须已经安装 AudioSocket 和 UUID 模块。deploy/extensions.qdc.example.conf 是单独的测试上下文示例，请手工审核、替换 SIP endpoint，并仅将测试分机关联到测试上下文。

现阶段没有完整的 AudioSocket 结束原因到人工转接映射，不能把按 0 自动转接视为已交付。陌生号码 AI 路由仅用于实验。停止服务不会恢复任何手工修改的 Asterisk 配置。

## 后续发布门槛

实际生产代码逐项比对，硬件驱动和 SIPIS 许可证审查、云端模型真实会话、PVE 干净系统安装、SIP/蜂窝双向音频、DTMF 和转人工、故障降级、完整短信、通知、备份与恢复必须逐项测试。
