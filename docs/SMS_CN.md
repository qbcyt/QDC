# 短信完整性与 SIP 转发预览

原有 QDC 的短信修复基于 chan_quectel 提供的 SMS_BASE64，而不是再次解析可能截断或含有特殊字符的 SMS 文本。公开版保留这一原则，不包含实际生产路由、账户、手机号或短信。

## 安装与接入

组件安装脚本安装 sms_agi.py 和 sms_codec.py。AGI 以 Asterisk 用户运行，仅读取当前通道变量、严格校验 Base64 和 UTF-8，再设置 QDC_SMS_VALID；不写数据库、不保存短信、不调用外部接口。仅在隔离测试机，核实当前 chan_quectel 确实提供 SMS_BASE64 后，审核 deploy/extensions.qdc-sms.example.conf，替换 SMS_ENDPOINT 为自己的 PJSIP endpoint，再从已有 sms 扩展使用 Gosub(qdc-sms-inbound,s,1)。不得直接替换整个生产拨号计划。

关闭 AGI debug、PJSIP logger 以及可能打印变量的调试日志；真实短信和验证码不得进入公开日志、测试或云端模型。MessageSend 的 SUCCESS 仅代表 Asterisk 的发送结果，不证明 Groundwire 已收到完整正文。当前只提供单向入站 SIP 转发；不提供发送蜂窝短信的 API，不自动向 Telegram 或 Bark 发送任何内容。

## 验收要求

使用合成中文、英文、emoji、换行和特殊字符测试，先核对 AGI 拒绝非法输入，再通过真实 modem 与 SIP 客户端逐字比较完整消息。还需实测长短信分段重组、重复投递、SIP 失败、客户端离线及不同编码。合成测试不能证明 modem、运营商或 Groundwire 的端到端完整性。
