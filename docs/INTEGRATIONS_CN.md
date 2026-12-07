# 可选集成

各项在专用测试机独立配置。安装脚本不会启动 Asterisk、外呼、通知或 webhook。运行配置、证书、手机号和凭据仅保存在部署机。

## 蜂窝外呼和短信

加载与 Asterisk ABI 匹配的驱动，核对只读 CLI 的模块状态、`manager show command QuectelSendSMS` 和上游驱动的资源语法。通话及短信费用按SIM卡运营商规则计费。实验机使用本机 AMI，禁用 HTTP AMI，端口不向任何其他主机开放。私有账号模板见 `deploy/manager.qdc-operator.example.conf`。AMI 的 `call` 和 `originate` 权限涵盖多项操作，凭据只交给专用的可信本机账号。

按 `deploy/outbound.json.example` 创建该账号自有的 0600 配置，填入自己授权的号码、modem 名、手机 PJSIP endpoint 和随机 AMI 密码。电话和短信是两份独立的精确白名单，初始为空。语音回拨需要将 `deploy/extensions.qdc-operator.example.conf` 独立导入拨号计划，严禁将该上下文关联至任何 SIP 账户或来电入口。它先拨绑定的手机分机，接听之后才使用 SIM 卡拨目的号码。短信从本机管理员终端提交，不经过 SIP MESSAGE 或云端模型。

运行 `qdc_outbound.py --config PRIVATE_CONFIG voice`，将目标号码一行通过标准输入传入。发送短信把 `voice` 换成 `sms`，第一行填号码，其余 UTF-8 文本作为正文。避免把真实号码、正文写在命令行。默认只校验。明确核对授权和费用后才可加 `--send` 提交一次。返回 `outbound_submitted` 表示 Asterisk 接受，仍需核对电话接通、双向音频或短信实际收到。连接意外断开时，先查现场状态再决定是否重试。

## Hermes 临时转接

把 QDC 模块放入 Hermes Telegram adapter 的 Python 导入路径。在已认证的 Telegram 私聊消息处理分支、进入模型前挂接以下逻辑。使用 Telegram SDK 原始 Message，并从管理员私有设置读取机主用户 ID、时区和本机或共享规则库位置。

```python
from qdc_hermes import handle_transfer_rule

if await handle_transfer_rule(
    message, owner_id=owner_id, zone=local_zone, db_path=rules_db
):
    return
```

规则库放在 QDC 专用私有目录，运行账号应以 umask 0077 创建数据库。语音服务设置 `QDC_RULES_DB` 为同一数据库，授予它所需的读取权限。写入口只接收机主本人近期、未转发的私聊消息。支持当天的客服转接规则、查看和撤销。语音规则命中后请求已有人工 SIP 回退，来电者自报身份不能作为身份认证。服务不会向来电者披露规则内容。Hermes 插件生命周期及真实转接须在部署方版本实测。

## Gemini 或兼容文本备用

`phone_cloud_fallback.request_with_fallback` 可供本地优先的文本适配器调用。本地 HTTP 503 时，启用的备用服务只接收固定类别和通用指令，返回内容受本地检查约束。Gemini 模式提供 API 根地址、模型和 API Key。兼容模式提供完整 HTTPS chat completions 地址并设置 `protocol="openai"`。配置缺失、网络错误或回复不合规时使用本机固定话术。当前 Qwen 实时音频中断仍按原路径尝试人工 SIP 回退，文本备用不接收通话流。

## TradingView 电话告警

此模块待实机验证，仅在专用机上启用。准备权限 0700 的专用目录，并创建 0600 的 `tradingview.txt`，第一行是独立随机 webhook 密钥，第二行是本地语音白名单内的固定告警号码。启动命令为 `qdc_tradingview.py --network-enable --operator-config PRIVATE_CONFIG --state-dir PRIVATE_STATE`。将 HTTPS 反代的单一受限入口转交本机 `/alert`，过滤来源并设置请求体上限和连接限流，禁用请求体日志。Asterisk AMI 始终只通本机。

在 TradingView 中以 JSON 发送 `{"secret":"YOUR_PRIVATE_WEBHOOK_SECRET","sent_at":"{{timenow}}"}`。触发后由蜂窝模块拨固定号码，接听时播放 Asterisk 的 beep。请求不能提供收件号码、语音或命令。网关只接受近期事件，SQLite 持久化去重，至少间隔五分钟。网关不会自动补拨结果未知的请求。
