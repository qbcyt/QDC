# 通知队列（可选）

本组件将固定类型通知存入本地 SQLite，每个事件按渠道分别处理。不会接收或保存电话号码、SMS 正文、验证码、录音或通话文本。部署时不自动启用定时器，也不接入生产拨号计划。

## 配置与启动

安装组件后，管理员参考 deploy/notify.json.example 在本机建立 /etc/qdc/notify.json，归 qdc 用户所有、权限 0600。仅配置明确授权的通知目标。启用前确认接受事件类型与时间传输到外部平台。

先以 qdc 用户执行：

    sudo -u qdc /opt/qdc/.venv/bin/python /opt/qdc/notify_queue.py status

手动入队合成事件（执行会产生真实通知任务，只有在授权测试时使用）：

    sudo -u qdc /opt/qdc/.venv/bin/python /opt/qdc/notify_queue.py enqueue service_recovered

管理员明确选择后启动 qdc-notify.timer。每次运行最多处理 20 个渠道任务，失败指数退避，达到 5 次尝试后停止；成功渠道不因其他渠道失败而重发。支持传入随机 UUIDv4 作为同一事件的去重键。已结束的任务保留 7 天，在入队时清理；队列上限 5000 个渠道任务。

远端已接收但进程在提交本地状态之前崩溃时，仍可能重复通知。队列不是严格一次投递系统，也不能保证手机端收到消息。删除通知渠道后，该渠道未发任务标记失败。更换目标前应先停用定时器并检查待处理任务，避免旧事件发送给新目标。

## 尚未完成

自动通知为可选项。测试机将 contacts.env 的 QDC_ENABLE_AGI_NOTIFICATIONS 设为 1，在相关拨号计划里显式启用 /notify/sms_received 与 /notify/missed_call。前者只在短信通过 AGI 校验后调用；后者仅统计人工分机尝试后的 NOANSWER 或 BUSY，不代表全部未接来电。FastAGI 把固定事件写入队列，短信正文和来电号码不会进入队列或外部通知。

真实外部平台送达仍待验收。通知配置、数据库、日志不得纳入 Git。
