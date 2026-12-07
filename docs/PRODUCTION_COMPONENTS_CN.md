# 生产组件的独立部署预览

本页适用于独立 Debian／PVE 测试机。组件安装只提供程序和示例，管理员可逐项配置和启用。各服务使用独立私有状态目录，切换版本前先停止已启用的组件与恢复定时器。真实 SIPIS、实体 SIM 和许可证验收仍在进行。

## SIPIS 中继

`sipis_relay.py` 移植了 IPv4／IPv6 SIP 中继、注册事务及过期状态、INVITE／ACK／CANCEL／BYE 路由、STUN 映射，以及可选的 SIP MESSAGE 投递队列。Acrobits SIPIS 本身需由部署者取得授权。生产域名、地址、帐号和路由器同步脚本均由部署者自己的环境提供。

1. 在隔离网络为 Asterisk 与中继预留独立 UDP 端口。在防火墙仅允许自有 Asterisk 端点和明确授权的 SIPIS 网络，SIP 注册仍由 Asterisk 处理。
2. 以 `deploy/sipis.json.example` 创建 0600 的本机配置，由中继运行账号持有。设置精确 Asterisk IPv4 地址和源端口、明确的中继 v4／v6 地址、PJSIP 账号，以及实际获准的 SIPIS IPv6 来源网段。启用直连 v4 手机时才填 `handset_sources`。
3. 运行 `python sipis_relay.py --config PRIVATE_CONFIG` 校验。使用 `--listen --state-dir PRIVATE_STATE` 才启动网络中继。状态目录应由运行账号创建、权限 0700。全新部署使用空目录，避免载入其他账号的绑定或队列。管理员可参考 `deploy/qdc-sipis.service.example`。
4. STUN 默认关闭。填写 `stun` 仅启用信令映射。另设 `rtp_interface` 才启用 Linux 原始套接字的 RTP 映射，要求隔离网卡和相应最小权限。校对 `rtp_ports` 与 Asterisk RTP 范围。中继处理信令，最终媒体路径仍须实机核对。
5. `message_queue` 默认关闭。启用后，SQLite 在部署机私有状态目录保存待发短信及传输状态。SIP 已接受和手机实际显示分开验收。中断后状态不确定的任务进入 `REVIEW_REQUIRED`，避免自动重放。日志只记录固定事件，状态文件既不进版本库也不用于其他设备恢复。

验证顺序为注册挑战、同事务确认、过期、响铃与接通、双向 RTP、挂机及短信送达。使用单独的测试 SIM 和授权手机。公开版仅提供明确配置的来源与目标，不依赖原现场路由器。参见 [Acrobits SIPIS 说明](https://doc.acrobits.net/server-components/sipis/overview/)。

## 硬件自愈

`qdc_recover.py` 默认只规划。它读取 Asterisk 通话和 Quectel 状态，支持持续断连／残留通话的模块重连、可选的 USB 音频接口修复，以及显式配置后的 ADB 重启。恢复程序不会重启 Asterisk。

1. 按 `deploy/recovery.json.example` 配置目标 modem。为通话准入和恢复器共用同一个已存在的锁，并配置音频预约标记。调用方须保留该共用锁和预约协议。配置文件由执行账号持有，权限 0600。
2. 先在独立测试机运行 `python qdc_recover.py --config PRIVATE_CONFIG --state-dir PRIVATE_STATE` 查看计划。配置 `usb` 时填入自己设备的 USB vendor/product，只操作唯一匹配设备的音频类接口。模块需完成优雅停止并复核无活动通话、无预约，执行硬件动作后再次等待 Free 状态。
3. ADB 重启是提高一级的动作，默认关闭。启用时配置 `adb_reboot.serial`、`adb_reboot.kernel` 和 `adb_reboot.snapshot_helper`。助手必须是绝对路径的可信 root 所有可执行文件，由部署者提供，用于在本机保全必要状态。设备的 ADB USB 路径需与选中的 sysfs 节点一致，且通过内核和 uptime 检查。恢复器检查重连后重复故障、共用冷却、每天最多两次及重启后较短的 uptime。
4. 只在完成独立测试后使用 `--apply`，可参考可选 systemd 服务和定时器。动作前持久化意图，超时、进程中断或结果不明后停在人工复核。确认现场状态后可用 `--acknowledge-reviewed`，它保留已记账的动作和冷却。恢复器日志和状态不含手机号、设备序列号或调试报文。
5. 现场专用语音校准、IPv6／DNS 自动修复由部署者自行配置。先验收实际模块 Free，再核对真实通话双向音频。

## 通话记录后台

`qdc_history_web.py` 默认只在本机 loopback 提供登录、列表、搜索和详情。通过精确 Asterisk 通话 ID 或 AudioSocket UUID 关联记录，并按配置读取现存转写和 WAV 文件。列表默认掩码号码。没有配置存储时，后台只读。

- 准备 Asterisk `cdr_csv`，在 `cdr.conf` 的 `[csv]` 段启用 `usegmtime` 和 `loguniqueid`。把接入 modem 的实际拨号上下文填入 `context`。后台只接收匹配该上下文且来自 Quectel 通道的 CDR。配置样例为 `deploy/history.json.example`。参见 [Asterisk CDR 配置](https://github.com/asterisk/asterisk/blob/22/configs/samples/cdr.conf.sample)。
- 准备独立、至少 24 字符的随机 URL-safe 访问密钥文件，设置 0600，并将所有者设为后台账号。为账号授予读相应文件的最小权限。运行 `python qdc_history_web.py --config PRIVATE_CONFIG`，在本机通过 `localhost:19038` 打开。远程访问使用受信隧道，或在同一主机另配 HTTPS 与精确的 `origin`。Cookie 会话、来源校验和 CSRF 检查在服务内生效。
- 可选 `routes` 指向现有 `routes(uid,ai_uuid,status)` SQLite，`conversations` 指向含 `calls` 和 `turns` 的同结构数据库。可选 `recordings` 只读取按 Asterisk 通话 ID 命名的普通 WAV 文件，并支持 Range 播放。
- 提供私有 `state_dir` 后可从后台隐藏单条通话，隐藏记录也无法继续经后台播放。隐藏记录保存在独立 SQLite，原 CDR、转写和录音仍由各自的保留策略维护。此版本不会自动开始录音、上传转写或导出私人记录。
