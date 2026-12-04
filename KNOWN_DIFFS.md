# 已知差异与观察项（KNOWN DIFFS）

记录本项目与外部规范/上游行为无法一致的地方：差异点 / 原因 / 影响 / 状态。

## D1：Clash 订阅的 `skip-cert-verify` 不映射（2026-12-04）

- **差异点**：Clash/Mihomo 订阅里 `skip-cert-verify: true` 的节点，导入后证书仍正常校验（Clash 客户端会跳过校验）。
- **原因**：本项目绑定的 Xray 26.11.9 已彻底移除 `allowInsecure` 特性（`xray -test` 报错：`The feature "allowInsecure" has been removed and migrated to "pinnedPeerCertSha256"(pcs) and "verifyPeerCertByName"(vcn)`）。带该字段的配置会被整批拒绝，因此解析层有意不生成它。
- **影响**：使用自签/无效证书的节点在连接阶段 TLS 握手失败；证书有效（如 Cloudflare 正规域名）的节点不受影响。
- **状态**：可接受（Xray 上游硬约束，无等价开关）。若未来 Xray 提供 skip 类参数可再评估。

## D2：无 TLS 的裸 VLESS 直连公网 IP 会被 Xray 拒绝（2026-12-04）

- **差异点**：Clash 订阅中 `type: vless` 且无 `tls`/`reality`、服务器为公网 IP 字面量的节点，导入时被计为 `failed` 跳过，不做连接。
- **原因**：Xray 26.11.9 拒绝生成该类 outbound（`vless without TLS or other encryption is prohibited unless the server address is a private IP or domain`）；若不预先过滤，一个这种节点会导致整批订阅导入被 `xray -test` 回滚。
- **影响**：这类节点不会出现在节点列表（UI 会显示「失败 N 个」）；指向域名或私有 IP 的裸 VLESS 不受影响。
- **状态**：可接受（跟随上游安全策略）。

## 观察项 O1：`import_nodes`/URI 单条导入对裸 VLESS 公网 IP 无同样过滤（2026-12-04）

- 粘贴 `vless://...@<公网IP>:443?type=tcp`（无 security 参数）仍会整批失败（XRAY_CONFIG_INVALID 回滚），与 D2 同类，但属于既有路径，本轮未改动。如需同样策略，另行确认后处理。
