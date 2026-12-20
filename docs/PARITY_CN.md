# 生产功能差异审计 · 2026-12-20

基线为公开提交 8e7e8ec。核对了该版本的文件清单、提交历史、网关当前拨号计划、驱动、服务与定时器、关联脚本及运行中的语音进程入口。表中“有”仅指存在可核对的实现。未将其他主机、云服务、历史停用分支或硬件固件视作已验收。未拨真实电话，未改线上配置。

| 现场能力或问题 | 公开版对应实现 | 边界与待办 |
|---|---|---|
| 机主拨 9900 接管 AI | 新增 extensions.qdc-owner.example.conf | 单线路，限定 PJSIP 端点，模板静态检查通过，未实拨 |
| 联系人优先、AI 预检、异常回人工 | contact_gate、qdc_health、AudioSocket | 新接管示例先测本机端口，无法断言云端可用 |
| 按 0、语音请求、机主主动接管 | audio_relay、voice_bridge、机主拨号计划 | 三种不同触发源。语音默认关闭，需要服务端最终转写 |
| 直连优先、推送回退 | 新增 qdc-direct-first | 使用明确配置的两个端点，不移植现场 IP 匹配规则 |
| SIPIS 注册、消息队列、IPv4 映射 | sipis_relay、sipis_config | 备用确认仅限信令；双向 RTP、移动网切换待测 |
| 健康检查、恢复通知 | 新增 qdc_watch、已有 notify_queue | 覆盖映射和指定 systemd 服务；缺少现场 IPv6 绑定、SIP 防护、设备细粒度检查 |
| 分流 DNS、隧道、状态同步 | 新增可选分流 DNS 与重试退避 | 已修复依赖旧分机媒体地址导致的启动失败。无证据认定为 STUN 根因。专有网络配置、隧道修复和状态发布未移植 |
| USB 串口、幽灵呼叫、断连与供电恢复 | Quectel 补丁、qdc_recover | 已有有限恢复；设备校准、供电控制、厂商命令与现场守护程序不同 |
| 通话分类、记录后台、检索与回放 | contact_gate 路由写入、qdc_call_history、qdc_history_web | 只关联本机 ID。机主接管仅在桥接返回成功且执行到结果分支时标记，提前挂机可能缺失 |
| 录音、保留与转写 | 新增 qdc_recordings | 仅管理已结束的录音；未启用自动录音、原始转写写入及清理 |
| 短信、通话通知和重试 | sms_agi、sms_codec、qdc_notify、notify_queue | 固定事件。未复制私人短信、联系人归属地查询、个人通知代理 |
| 手机外拨、短信外发、告警外呼 | qdc_outbound、qdc_tradingview | 仅授权目标，未复制现场通配路由、紧急号码规则或开放公网入口 |
| 实时语音、打断、超时、配送与临时规则 | voice_bridge、audio_relay、voice_policy、temporary_phone_rules | 现场多后端代理、私有知识、角色录音、回拨确认和管理进程未完整移植 |
| 调试分机、回环、混音及测试工具 | 隔离测试上下文与协议测试 | 未开放现场测试分机或复制抓包、音频、调试客户端 |

## 机主如何接管

1. 仅在隔离 Asterisk 测试机加载 deploy/extensions.qdc.example.conf 和 deploy/extensions.qdc-owner.example.conf。先设置 HUMAN_ENDPOINT 和 OWNER_ENDPOINT。后者必须是专属、已认证、不可被外线冒用的本机 PJSIP 端点名。不要依赖来电号码。不要让中继、匿名用户或共享终端进入 qdc-owner-only。
2. 只让机主专用端点进入 qdc-owner-only，或在它的专属上下文加入 include => qdc-owner-only。在 qdc-contact-test 的 unknown 分支把 Goto(qdc-ai-test,s,1) 改为 Goto(qdc-owner-ai,s,1)。保留联系人分流。检查 TrySystem 的解释器路径与本地监听端口。确保 Asterisk 用户可执行预检，能访问本机中继。
3. 使用 dialplan show 9900@qdc-owner-only 核对加载。分别测试无目标、非机主、两次并拨、第二路来电、AI 退出、对方先挂、接管双向声音、接管后 AI 停止。非机主必须拒绝。第二路不得覆盖已有目标。重定向失败释放占位，桥接失败尝试人工。
4. 可选直连优先。配置 DIRECT_ENDPOINT 与 PUSH_ENDPOINT，仅在需要的人工分支改用 Goto(qdc-direct-first,s,1)。直连不可用、拥塞或忙才尝试推送，未接不重复拨。确认忙线回退符合当地策略。
5. 回退时先恢复原 unknown 和人工分支，再移除专用 include 和新上下文。空闲时重新加载并核对。

## 其他可选配置

- 在语音环境将 QDC_SPOKEN_HANDOFF 设为 1 才处理 conversation.item.input_audio_transcription.completed。没有该事件时功能不生效。未自动开启云端转写。先验证否定句、误识别和隐私要求。关闭时设为 0。
- 如需记录，在联系人服务账号下建立权限 0700 的 /var/lib/qdc/routes，设置 QDC_ROUTE_DIR 指向该目录，取消 qdc-owner-result 中 route 行的注释。后台 routes 指向目录内的 routes.sqlite3。仅存通话 ID、AI UUID 和状态，不存号码或文本。按需另开固定通知，见 NOTIFY_QUEUE_CN.md。快速挂机或 FastAGI 故障可能漏记。
- 用 SIPIS 状态文件有读取权限的本机账号定期运行下列单次检查。状态目录由执行账号持有且权限 0700。每次异常返回非零，连续三次异常、连续两次恢复分别产生一次状态变化。需要通知时同时提供 --notify-config 和 --outbox，并启用队列消费者。未配置时只打印状态。不要为此放宽状态目录权限。
- 录音工具仅用于专属、权限 0700、无并发写入的已完成录音目录。先确认录音授权与保留政策。按期限、容量及剩余空间从旧到新选择，仅接受通话 ID 命名的单链接普通 WAV，跳过最近一小时的文件。默认仅预览；--ready 只检查可写性与空间；--apply 会实际删除，不能撤销。清理后需复核空间。

```sh
python qdc_watch.py --state-dir WATCH_DIR --mapping SIPIS_DIR/stun-mapping.json --unit asterisk.service
python qdc_recordings.py --directory CLOSED_WAV_DIR --days DAYS --max-mib CAP --reserve-mib FREE
```

## 复核

运行 python -m unittest discover -v、python tools/privacy_scan.py --staged 和 git diff --cached --check。历史扫描曾命中文档及 test_stun_backup.py 中的保留示例地址。保留扫描规则并逐项复核。公开迁移不包含现场日志、真实端点、注册记录、私有数据库、密钥或媒体。

## Split DNS

仅用于可信 Tailscale 网络。示例服务默认不启用。先在隔离机确认 qdc 账号能读取 Tailscale 状态，且只有授权设备可通过隧道访问 TCP 和 UDP 53。不要向公网开放。重试退避示例使用线上 systemd 257 的配置，安装前检查本机支持情况。

在 /etc/qdc/splitdns.env 设置下列变量。只在本机替换占位符，环境文件由 root 持有且权限 0600。

```ini
QDC_SIP_NAME=sip.example.invalid
QDC_SIP_PORT=45060
QDC_TRANSPORT=transport-udp
QDC_TRANSPORT_FILE=/etc/qdc/sip-transport.conf
QDC_LAN_CIDR=LAN_HOST_WITH_PREFIX
QDC_LAN_INTERFACE=LAN_INTERFACE
```

QDC_LAN_CIDR 使用服务器内网主机地址加前缀长度。传输文件只提供指定的 PJSIP 传输段及 external_signaling_address、external_signaling_port 两项，建议由部署程序从生效配置生成，只授予 qdc 组读取该文件的权限。不要复制认证段。解析器不展开 include、模板或变量。公网信令地址与端口必须和 Asterisk 运行值一致，变更后重新生成并重启该组件。

安装组件后将 deploy/qdc-sip-splitdns.service.example 复制为同名 .service 单元并重新加载 systemd。启动后先直接查询服务的 Tailscale 地址，核对 SIP 主机 A、_sip._udp 的 SRV、TCP 查询及无关域名拒绝，再仅为该 SIP 域名启用分流。服务本机自测固定返回内网地址，外地手机需另测。回退先撤销该域名的分流指向，确认替代解析正常后再停用服务。
