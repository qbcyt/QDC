# Zero-VPS 路由器组件（OpenWrt / iStoreOS）

配合家庭 SIP 桥接服务使用。公开版需要本地配置，不含部署者域名、凭据、设备地址或状态文件。域名解析本身会公开您发布的地址和端口。请使用专门的子域名并控制访问范围。

| 命令 | 功能 |
|---|---|
| zero-vps-phone-dns-sync | 通过 Porkbun 同步前台 A、UDP SRV、推送 AAAA、UDP SRV。默认 TTL 600 秒，映射变化时更新，最长每 6 小时重新核对。 |
| zero-vps-phone-fw-sync | 按本地 IPv6 前缀和桥接地址尾部确认目标，更新 fw4 的 UDP 5060 转发与 OpenClash 回程直连规则。 |
| qdc-sipis-wifi-direct | 根据本地设备 MAC 更新 SIPIS 4998、APNs 5223、Acrobits 地址集合、网关 DNS 和网关网络直连规则。 |

## 安装前

- 需要 fw4、nft、ip、curl（可校验证书）、jsonfilter、awk、flock、sha256sum、logger 和支持 nftset 的 dnsmasq。使用可信 LAN 或 HTTPS 获取桥接状态。状态接口不应暴露到公网。
- 状态服务须提供 bridge-v4.json（ip、port、verified_at 或 updated，Unix 秒）与 bridge-v6.json（ipv6）。公开版 sipis_relay.py 的 stun-mapping.json 可由部署者映射为前者；还须自行提供后者与受限 HTTP 服务。路由器和网关均应校时。
- 原有 fw4 应具备 forward_wan 和 accept_to_lan。防火墙程序会允许符合条件的外部 UDP 流量到桥接主机的 SIP 端口，限速每秒 30 包、突发 60 包。限速不提供身份验证。先完成本地 SIP 鉴权、来源控制与外拨限制。不要对未配置的设备开放此入口。
- OpenClash 的链名必须与脚本一致；不存在的可选链会跳过。网关直连规则覆盖该设备全部匹配流量，请确认符合自己的分流策略。手机使用随机 MAC 时，填写该 Wi-Fi 实际使用的地址。
- 本地 DNS 同步使用独立 Porkbun API 密钥，无需读取其他 DDNS 程序的配置。限制密钥权限。只对自己管理的域名启用 API。预览不验证写权限。

## 部署

先在隔离路由器测试。以下命令在本目录执行，已存在的文件请先单独备份。不要把实际配置放入 Git 仓库。

```sh
mkdir -p /usr/libexec
cp qdc507-config.sh qdc507-router-common.sh qdc507-topology.awk /usr/libexec/
for f in zero-vps-phone-dns-sync zero-vps-phone-fw-sync qdc-sipis-wifi-direct; do
  cp "$f" /usr/bin/ && chmod 755 "/usr/bin/$f"
done
(umask 077; test -e /etc/qdc-router.json || cp qdc-router.json.example /etc/qdc-router.json)
chmod 600 /etc/qdc-router.json
```

配置文件须为 root 持有的普通文件，权限 0600。按样例替换以下值：

- zone 为已购买域名；host、push_host 使用相对名称，不含末尾点。前台代理指向 host.zone，使用 UDP SRV 发现映射端口；推送代理指向 push_host.zone 的 UDP 5060。
- state_base 是不含尾斜线的状态服务根地址。lan_interface 填 LAN 网桥。bridge_suffix 填完整 IPv6 地址最后 32 位的八个十六进制字符，包含前导零。脚本要求唯一匹配有效的 /60 或 /64 全局前缀。
- phone_mac、bridge_mac 对应手机和电话网关。fake4、fake6 分别填写实际代理使用的 IPv4 和 IPv6 Fake-IP 网段。
- api_key、secret_key 只填入路由器本机文件。不要将凭据写入计划任务、命令参数或工单。不要使用 sh -x。

将 40-qdc-phone.nft 合并到 fw4 的 inet fw4 表内定义（常见位置为 /etc/nftables.d/），避免重复定义。将 dnsmasq.conf.example 的规则合并到生效的 dnsmasq 配置。先检查 fw4 print、nft 检查模式与 dnsmasq 配置，再在维护窗口重新加载。确认两个集合已创建、手机确实使用该 DNS 服务。未使用 OpenClash 时可跳过 Wi-Fi 配套任务。

## 预览与定时任务

不带参数、--print 或 --dry-run 只读取本地状态并打印记录类型或规则标签。--apply 才会写入；DNS 的 --apply --force 可跳过缓存。多个同名同类型记录拒绝覆盖。四条记录逐条写入，失败可能留下部分变更，复核后再重试。首次执行前备份原记录。

```sh
zero-vps-phone-dns-sync --print
zero-vps-phone-fw-sync --print
qdc-sipis-wifi-direct --print
```

人工确认预览后才将所需任务加入 root 的 crontab。旧版无参任务升级时也要检查参数，避免只运行预览。

```cron
* * * * * /usr/bin/zero-vps-phone-dns-sync --apply
*/5 * * * * /usr/bin/zero-vps-phone-fw-sync --apply
* * * * * /usr/bin/qdc-sipis-wifi-direct --apply
```

配置错误通常返回 65，锁冲突、状态过期、上游故障或规则表变化通常返回 75。DNS 和规则分别持锁。防火墙应用前检查批处理语法和表快照。维护前暂停定时任务，等待在途任务完成，在现有 /var/run/qdc507-router 目录创建 root 持有、权限 0600 的 maintenance 文件可阻止后续应用。恢复时删除该标记。回退时停用任务、恢复备份的 DNS 和路由器配置、重载服务并核验。发布的 DNS 记录不会随脚本停用自动删除。

## 测试

在开发机执行 python3 router/test_router.py -v。使用模拟状态、域名商接口和 nft 命令，不访问外部服务。上线前独立核对公网 A、AAAA、两条 SRV、IPv6 前缀变化、重载后链规则和锁屏推送。
