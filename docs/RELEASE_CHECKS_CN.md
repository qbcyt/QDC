# 验收与第三方来源

| 项目 | 可执行检查 |
| --- | --- |
| 组件 | 模拟 AudioSocket、FastAGI、AMI、通知和文本备用，加密备份往返 |
| Debian 安装 | GitHub Actions 用全新 Debian 容器执行安装、版本切换和回滚，确认配置保留 |
| Asterisk 与驱动 | 使用固定 Asterisk 版本及对应头文件构建候选驱动。验证实际加载、拨号计划解析和 modem 能力 |
| 手机与实体 SIM | 独立 PVE 测试机上验证来电、外呼、双向音频、按 0、长通话及 Unicode/多段短信 |
| SIPIS | 核对许可和注册授权，分别验证前台注册、锁屏推送、Wi-Fi 与蜂窝接听、双向媒体及正常挂机 |
| 扩展服务 | 实测 Hermes 授权入口、Telegram/Bark 到达、TradingView 告警、配置恢复及自愈边界 |

本仓库不附第三方发行包，也未选定首方源码发行许可。许可证审核需确认首方代码权属、生产驱动源码与发布二进制的对应关系、随附补丁及其版权声明。若以后分发驱动，需按该具体版本的许可满足源码与声明义务。

| 依赖或参考 | 来源与状态 |
| --- | --- |
| Asterisk | [Asterisk licensing](https://github.com/asterisk/asterisk/blob/22/COPYING)。终端用户独立安装，需核对 Asterisk 和模块 ABI |
| chan_quectel 候选 | [sparkcyf/asterisk-chan-quectel](https://github.com/sparkcyf/asterisk-chan-quectel)，此上游候选声明 GPLv2。当前没有证据表明它与生产驱动源码一致 |
| SIPIS、Groundwire | [Acrobits SIPIS](https://doc.acrobits.net/server-components/sipis/overview/)。按 Acrobits 对客户端、服务端和推送的授权条件获取 |
| Python WebSocket | [websockets 15.0.1](https://pypi.org/project/websockets/15.0.1/)，BSD |
| Python 音频兼容层 | [audioop-lts 0.2.2](https://pypi.org/project/audioop-lts/0.2.2/)，PSF-2.0；用于 Python 3.13 及更新版本 |
| 加密工具 | [age](https://github.com/FiloSottile/age)，BSD-3-Clause；由管理员或 Debian 包管理器单独安装 |
