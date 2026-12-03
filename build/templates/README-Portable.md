# FanVPN Private 便携版

面向 Windows 10/11 的私有化浏览器代理工具：本地 Core Service + 单实例 Xray Core，
Chrome 与 Edge 各自独立连接、互不影响，不修改 Windows 系统代理。

## 目录结构

```
FanVPNPrivate-Portable/
├── CoreService.exe        本地控制服务（唯一管理节点与 Xray 的进程）
├── NativeHost.exe         浏览器 Native Messaging 宿主
├── xray.exe / geoip.dat / geosite.dat / wintun.dll
├── hosts/                 Native Messaging 注册清单与包装器
│   ├── com.fanvpnprivate.chrome.json   （已写死本包扩展 ID）
│   ├── com.fanvpnprivate.edge.json
│   ├── native-host-chrome.cmd / native-host-edge.cmd
│   ├── Register-NativeHosts.ps1
│   └── Unregister-NativeHosts.ps1
├── extension/chrome/      Chrome 扩展（加载解包目录）
├── extension/edge/        Edge 扩展（加载解包目录）
└── README-Portable.md
```

## 安装步骤

1. 解压到任意目录（路径建议不含中文）。
2. 注册 Native Messaging 宿主（当前用户级，免管理员）：

   ```powershell
   powershell -ExecutionPolicy Bypass -File .\hosts\Register-NativeHosts.ps1
   ```

3. Chrome：打开 `chrome://extensions` → 开启「开发者模式」→「加载已解压的扩展程序」
   → 选择 **`extension\chrome`** 这个文件夹；Edge：打开 `edge://extensions`
   → 同样选择 **`extension\edge`**。
   ⚠ 不要选上一级 `extension` 目录本身——`manifest.json` 在 chrome\ 与 edge\ 子目录里，
   选错会报「清单文件缺失或不可读取」（extension 目录下也有 README.txt 提示）。
4. 核对扩展 ID：浏览器显示的 ID 必须与 `hosts\*.json` 中 `allowed_origins` 里的一致
   （本包已内置固定密钥，任何机器上加载 ID 都相同）。
   - Chrome：`kpeebmgeingaflmmcahkfajhnnncmbfc`
   - Edge：`fnoichlcijnfaggamomhciamjiebbpma`
5. 点击浏览器工具栏的 FanVPN 图标：
   - 先「添加节点」——粘贴 `vless://` 或 `vmess://` 链接导入；
   - 选择共享节点（或切换浏览器独立节点模式）；
   - 「连接」后 popup 显示已连接即可；「测试节点」可验证连通性。

Core Service 会在扩展首次调用时自动启动；也可以手动双击 `CoreService.exe`
提前启动（重复双击不会启动第二个实例）。

## 卸载步骤

```powershell
powershell -ExecutionPolicy Bypass -File .\hosts\Unregister-NativeHosts.ps1
```

再手动完成三件事：

1. 在浏览器中移除两个已加载的扩展；
2. 删除便携包目录；
3. 删除用户数据目录 `%LOCALAPPDATA%\FanVPNPrivate`（数据库、日志、令牌）。

## 数据与日志位置

- 数据库与令牌：`%LOCALAPPDATA%\FanVPNPrivate\data\`（节点配置经 DPAPI 加密）
- 运行配置：`%LOCALAPPDATA%\FanVPNPrivate\runtime\`
- 日志：`%LOCALAPPDATA%\FanVPNPrivate\logs\`（服务日志与 xray 日志；日志已脱敏）

## 常见问题

- **连接失败 / 显示未运行**：确认 `CoreService.exe` 可执行（首次运行 Windows 可能
  询问防火墙——仅监听 127.0.0.1，允许即可）。
- **端口占用**：Chrome/Edge 分别使用本地 SOCKS 端口 10808 / 10818（10828 为 Firefox
  预留）。若与 v2rayN 等工具冲突，请调整对方端口后重试。
- **扩展 ID 不匹配**：不要修改 `extension\*\manifest.json` 中的 `key` 字段；
  修改后 ID 会变化，Native Messaging 会被拒绝。
- **安全边界**：仅监听 127.0.0.1；节点敏感配置使用 Windows DPAPI 按当前用户加密；
  日志不记录 UUID/密码/令牌等敏感字段。
