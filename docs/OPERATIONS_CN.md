# 运维组件预览

安装脚本提供只读健康检查和手动通知工具，不自动启动通知、告警定时器或修改拨号计划。

## 健康检查

在独立测试机执行：

    /opt/qdc/.venv/bin/python /opt/qdc/qdc_health.py

结果只显示本机语音、通讯录及中继 TCP 端口是否可连接。不是云端会话、SIP 注册、真实蜂窝通话或服务自愈的验收。连接探测可能产生空连接日志，不建议高频运行。自定义端口使用命令行选项。

## 通知

通知工具默认不自动运行。支持固定事件 missed_call、sms_received、service_unavailable、service_recovered。不传输号码、正文、验证码、录音或转录。管理员自行建立权限为 0600 的配置文件，禁止提交真实文件。参考 deploy/notify.json.example，Bark push_url 使用自己的 HTTPS 推送入口；Telegram 配置为 telegram 对象，包含 bot_token 和 chat_id。不要将 Token 放在命令行。

仅在管理员明确允许将事件类型发送给外部服务后手动测试：

    /opt/qdc/.venv/bin/python /opt/qdc/qdc_notify.py service_recovered --config /etc/qdc/notify.json

输出仅包括各目标服务的结果。服务端接受不证明手机实际收到通知。可选持久队列及定时消费见 [通知队列](NOTIFY_QUEUE_CN.md)。可选自动事件只在独立部署配置后启用。测试仅使用模拟 HTTP 响应，不会真实发送。

## 加密配置备份

管理员安装 age，生成独立公钥与私钥，将公钥写入收件人文件。私钥应离线保管。保存恢复使用：

    sudo /opt/qdc/.venv/bin/python /opt/qdc/qdc_backup.py save /etc/qdc AGE_RECIPIENTS ENCRYPTED.age
    /opt/qdc/.venv/bin/python /opt/qdc/qdc_backup.py restore ENCRYPTED.age AGE_IDENTITY NEW_PRIVATE_DIRECTORY

配置快照只读取内置清单中的 QDC 本机配置。加密文件才可复制到自管 NAS 等目标。恢复到新私有目录，由管理员在独立主机审核后安装所需文件和权限。通知队列、短信、录音和 API 日志不纳入备份，也不会在恢复中重放。Asterisk/代理的私有配置和 webhook 状态须由其管理员单独管理。

硬件自愈和通话记录后台见 [生产组件部署预览](PRODUCTION_COMPONENTS_CN.md)。

## 待完成

实际 SIP 和 modem 自愈、网络切换、录音授权与保留策略、端到端通知和整机部署验证。
