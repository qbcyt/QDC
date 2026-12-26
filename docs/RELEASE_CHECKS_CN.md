# 验收与第三方来源

| 项目 | 可执行检查 |
| --- | --- |
| 组件 | 模拟 AudioSocket、FastAGI、AMI、通知和文本备用，加密备份往返。本机 SIPIS 注册与事务、恢复保护及合成 CDR／录音后台 |
| Debian 安装 | GitHub Actions 用全新 Debian 容器执行安装、版本切换和回滚，确认配置保留 |
| Asterisk 与驱动 | CI 在 Asterisk 22.11.0 对应头文件上构建 QDC 驱动。实际加载、拨号计划解析和 modem 能力另行验收 |
| 手机与实体 SIM | 独立 PVE 测试机上验证来电、外呼、双向音频、按 0、长通话及 Unicode/多段短信 |
| SIPIS | 核对许可和注册授权，分别验证前台注册、锁屏推送、Wi-Fi 与蜂窝接听、双向媒体及正常挂机 |
| 扩展服务 | 实测 Hermes 授权入口、Telegram/Bark 到达、TradingView 告警、配置恢复及自愈边界 |

chan_quectel 补丁目录适用 GPLv2，并附上游许可及版权来源。QDC 自编代码和文档采用 [MIT 许可证](../LICENSE)，第三方商业服务仍按各自许可获取。若以后分发驱动二进制，还需核验对应源码与声明义务。

| 依赖或参考 | 来源与状态 |
| --- | --- |
| Asterisk | [Asterisk licensing](https://github.com/asterisk/asterisk/blob/22/COPYING)。终端用户独立安装，需核对 Asterisk 和模块 ABI |
| chan_quectel | [固定的上游源码及 QDC 补丁](../third_party/chan_quectel/README.md)，GPLv2。源代码已关联到实际维护的源码树，尚未证明与运行驱动二进制逐字节一致 |
| SIPIS、Groundwire | [Acrobits SIPIS](https://doc.acrobits.net/server-components/sipis/overview/)。按 Acrobits 对客户端、服务端和推送的授权条件获取 |
| Python WebSocket | [websockets 15.0.1](https://pypi.org/project/websockets/15.0.1/)，BSD |
| Python 音频兼容层 | [audioop-lts 0.2.2](https://pypi.org/project/audioop-lts/0.2.2/)，PSF-2.0；用于 Python 3.13 及更新版本 |
| 加密工具 | [age](https://github.com/FiloSottile/age)，BSD-3-Clause；由管理员或 Debian 包管理器单独安装 |
