# 分窗代理（PerWindow）便携版

面向 Windows 10/11 的私有化浏览器代理工具：本地 Core Service + 单实例 Xray Core，
多个浏览器实例相互独立、互不影响，不修改 Windows 系统代理。

一个便携包支持同一台电脑上的多个浏览器（包括同一浏览器的多个独立配置，
例如系统 Chrome 和 ChromeGo）：每个浏览器加载自己的扩展变体，
节点、订阅、连接状态完全隔离。

## 目录结构

```
PerWindow-Portable/
├── CoreService.exe          本地控制服务（唯一管理节点与 Xray 的进程）
├── NativeHost.exe           浏览器 Native Messaging 宿主
├── 分窗代理-启动.cmd         一键：注册 Native Messaging 宿主（服务按需自动启动）
├── 分窗代理-卸载.cmd         一键：反注册宿主（卸载第一步）
├── xray.exe / geoip.dat / geosite.dat / wintun.dll
├── instances.json               实例表：每个浏览器实例一行（主机名 / SOCKS 端口 / 服务端口）
├── extension/
│   ├── chrome/              Chrome 扩展（系统 Chrome 用）
│   ├── chrome-b/            Chrome 扩展（同一浏览器的第二个配置用，如 ChromeGo）
│   ├── edge/                Edge 扩展（系统 Edge 用）
│   ├── edge-b/              Edge 扩展（同一浏览器的第二个配置用）
│   └── README.txt
├── perwindow-data/          首次运行后生成；每个实例一个子目录（数据库/日志/令牌）
├── native-host/             首次运行后生成；宿主清单与启动器
└── README-Portable.md
```

## 浏览器 ↔ 扩展对应关系

| 浏览器 | 加载的扩展目录 | 本地 SOCKS 端口 |
|---|---|---|
| 系统 Chrome（默认配置） | `extension\chrome` | 11888 |
| 同一 Chrome 的第二个配置（ChromeGo 等） | `extension\chrome-b` | 11889 |
| 系统 Edge（默认配置） | `extension\edge` | 11890 |
| 同一 Edge 的第二个配置 | `extension\edge-b` | 11891 |

端口规则：SOCKS = 11888 + 序号、服务 = 11988 + 序号。已避开 v2rayN（10808/10809）、
Clash（7890/7891）等常见默认端口，也低于 Windows 动态端口范围。

注意：`chrome` 与 `chrome-b` 的扩展 ID 相同（同一密钥），
**同一个浏览器配置里只能加载其中一个**；`edge` 与 `edge-b` 同理。

## 安装步骤

1. 解压到任意目录（路径建议不含中文）。
2. **双击 `分窗代理-启动.cmd`**：自动注册全部 Native Messaging 宿主
   （当前用户级，免管理员）。本包不需要常驻服务——
   每个实例的服务会在对应扩展首次连接时自动启动。
   以后每次启动服务都会自动纠正注册（例如包移动到新目录之后）。
3. 按上表在对应浏览器加载扩展：
   - Chrome：`chrome://extensions` → 开启「开发者模式」→「加载已解压的扩展程序」
     → 选择 `extension\chrome`（ChromeGo 选 `extension\chrome-b`）
   - Edge：`edge://extensions` → 同样选择 `extension\edge`（或 `extension\edge-b`）
   ⚠ 不要选上一级 `extension` 目录本身——`manifest.json` 在子目录里，
   选错会报「清单文件缺失或不可读取」（extension 目录下也有 README.txt 提示）。
4. 核对扩展 ID：浏览器显示的 ID 必须与 `native-host\*.json`
   中 `allowed_origins` 里的一致（本包已内置固定密钥，任何机器上加载 ID 都相同）：
   - Chrome（chrome 与 chrome-b 相同）：`kpeebmgeingaflmmcahkfajhnnncmbfc`
   - Edge（edge 与 edge-b 相同）：`fnoichlcijnfaggamomhciamjiebbpma`
5. 点击浏览器工具栏的「分窗代理」图标：
   - 「导入」框里粘贴 `vless://`/`vmess://` 链接、整段 Base64 订阅内容或订阅 URL
     （一次导入全部节点，自动跳过重复）；
   - 点选节点；
   - 点击顶部大开关连接；「一键测速」并行测全部节点延迟（按速度排序，
     点节点行旁的 × 删除单个，「清空」删除全部）。

**每个浏览器实例各自导入自己的订阅**——节点库按实例完全隔离，互不可见。

## 新增一个浏览器（实例）

1. 用记事本打开 `instances.json`，照现有格式加一行，例如：

   ```json
   { "id": "chrome-c", "browser": "chrome",
     "host_name": "com.perwindow.chrome.c", "socks_port": 11892, "service_port": 11992 }
   ```

   - `id`：小写字母、数字、连字符（同时用作扩展目录名和数据目录名）；
   - `socks_port` / `service_port`：不能与其他行重复；
   - `browser`：目前支持 `chrome` / `edge`。

2. 重新双击 `分窗代理-启动.cmd`：自动生成 `extension\<id>\` 并注册宿主；
   从表中删除的行，其注册也会在此时清理。
3. 在新浏览器的独立配置目录里加载 `extension\<id>\`
   （同品牌扩展 ID 相同，必须各用各的配置目录）。

## 换电脑 / 复制

- 把整个 `PerWindow-Portable` 文件夹复制到新电脑，重复「安装步骤」即可，
  无需改任何配置；host 注册指向当前文件夹，每次启动自动纠正。
- 复制前如果已经在用，`perwindow-data\` 会连同各实例数据一起被带走；
  要干净分发请使用发布 zip（不含数据），或先删除 `perwindow-data\`。
- 升级已部署的包时，只覆盖程序文件、`instances.json` 和 `extension\`，
  **不要覆盖 `perwindow-data\`**（各实例的节点和订阅在里面）。
- 同一台电脑只保留一个 `PerWindow-Portable` 文件夹：
  宿主注册是当前用户全局的，后注册的包会覆盖先注册的。

## 卸载步骤

双击 **`分窗代理-卸载.cmd`**（反注册全部宿主），再手动完成三件事：

1. 在各浏览器中移除已加载的扩展；
2. 删除便携包目录（`perwindow-data\` 内是各实例的数据库、日志、令牌）；
3. 旧版本残留的用户数据目录 `%LOCALAPPDATA%\PerWindow` 可手动删除
   （新版本不再使用该目录）。

## 数据与日志位置

按实例分隔，`<实例>` 为 `chrome` / `chrome-b` / `edge` / `edge-b`：

- 数据库与令牌：`perwindow-data\<实例>\data\`（节点配置经 DPAPI 加密）
- 运行配置：`perwindow-data\<实例>\runtime\`
- 日志：`perwindow-data\<实例>\logs\`（服务日志与 xray 日志；日志已脱敏）
- 宿主清单与启动器：`native-host\`（全部实例共用）

## 常见问题

- **连接失败 / 显示未运行**：确认 `CoreService.exe` 可执行（首次运行 Windows 可能
  询问防火墙——仅监听 127.0.0.1，允许即可）。
- **端口占用**：SOCKS 端口从 11888 起、服务端口从 11988 起（见前表），已避开
  v2rayN（10808/10809）、Clash（7890/7891）等常见默认端口。若仍与个别程序冲突，
  在 `instances.json` 中调整该行端口后重新运行 `分窗代理-启动.cmd`。
- **扩展 ID 不匹配**：不要修改 `extension\*\manifest.json` 中的 `key` 字段；
  修改后 ID 会变化，Native Messaging 会被拒绝。
- **同一浏览器两个配置隔离的前提**：两个配置必须使用不同的
  user-data-dir（如 ChromeGo 用 `--user-data-dir=...` 指定的独立目录）。
- **安全边界**：仅监听 127.0.0.1；节点敏感配置使用 Windows DPAPI 按当前用户加密；
  日志不记录 UUID/密码/令牌等敏感字段。
