# FanVPN Private V1.0 完整实施方案与开发计划

## 一、项目目标

### 1.1 产品定位

FanVPN Private 是一款面向 Windows 10/11 的私有化浏览器代理工具。

用户在 Windows 电脑上安装 FanVPN Private 后，可以：

- 手动添加、编辑、删除代理节点。
- 使用本地 Xray Core 连接远程代理服务器。
- Chrome、Edge 分别启用或关闭代理。
- 不修改 Windows 系统代理设置。
- 不影响其他浏览器、Windows 应用和系统网络。
- 支持多个浏览器使用同一个节点。
- 支持不同浏览器使用不同节点。
- 通过图形界面管理节点和浏览器连接状态。

### 1.2 V1.0 目标范围

| 功能 | V1.0 |
|---|---|
| Windows 10/11 | 支持 |
| Chrome | 支持 |
| Edge Chromium | 支持 |
| Firefox | 仅预留架构，不纳入正式支持 |
| Xray Core | 本地打包 |
| VLESS | 支持 |
| VMess | 支持 |
| Trojan | 后续扩展 |
| Shadowsocks | 后续扩展 |
| 手动添加节点 | 支持 |
| 节点编辑、删除 | 支持 |
| 共享节点模式 | 支持 |
| 浏览器独立节点模式 | 支持 |
| 多浏览器同时连接 | 支持 |
| Windows 系统代理 | 不修改 |
| 节点订阅 | 支持（粘贴订阅内容或 URL；自动更新暂不支持） |
| 远程配置中心 | 不需要 |
| 用户账号系统 | 不需要 |

注意：V1.0 的协议支持以实际完成的节点解析、配置生成和真实连接测试为准，不能仅凭 URI 能够解析就认定协议已完整支持。

### 1.3 核心验收目标

最终必须实现以下场景：

1. Chrome 使用美国节点。
2. Edge 使用日本节点。
3. 两个浏览器同时连接。
4. Chrome、Edge 的出口 IP 不同。
5. 关闭 Chrome 代理，不影响 Edge。
6. 关闭 Edge 代理，不影响 Chrome。
7. v2rayN 系统代理关闭时，FanVPN 仍可正常工作。
8. Windows 系统代理设置保持原样。
9. 本机只运行一个 Xray Core 实例。

---

## 二、总体技术架构

### 2.1 架构设计

采用：

- Python：本地 Core Service。
- Xray Core：代理协议处理。
- SQLite：本地节点及浏览器配置数据库。
- Windows DPAPI：敏感配置加密。
- Chrome Manifest V3：浏览器扩展。
- Native Messaging：浏览器与本地服务通信。
- Inno Setup：Windows 安装程序。
- PyInstaller：Python 程序打包。

整体架构：

```text
                  Windows 10 / 11
                         |
        +----------------+----------------+
        |                                 |
   Google Chrome                      Microsoft Edge
        |                                 |
   FanVPN Chrome Extension          FanVPN Edge Extension
        |                                 |
        +---------- Native Messaging -----+
                         |
                    Native Host
                         |
                    Core Service
                  127.0.0.1:37651
                         |
              +----------+----------+
              |                     |
           SQLite               Xray Manager
              |                     |
       节点与浏览器配置          Xray Core 单实例
                                    |
                   +----------------+----------------+
                   |                |                |
                Inbound           Inbound          Inbound
                Chrome             Edge            Firefox预留
              127.0.0.1         127.0.0.1         127.0.0.1
               :10808            :10818            :10828
                   |                |                |
                   +----------------+----------------+
                                    |
                              Routing Rules
                                    |
                          对应节点 Outbound
                                    |
                              远程代理服务器
```

### 2.2 核心设计原则

**原则一：Xray 只有一个实例。**

不允许 Chrome、Edge 各自启动一个 Xray 进程。

Core Service 统一管理 Xray 生命周期。

**原则二：每个浏览器使用独立 SOCKS 入站端口。**

| 浏览器 | SOCKS 地址 | 端口 | inboundTag |
|---|---|---:|---|
| Chrome | 127.0.0.1 | 10808 | chrome-in |
| Edge | 127.0.0.1 | 10818 | edge-in |
| Firefox | 127.0.0.1 | 10828 | firefox-in |

**原则三：每个浏览器的流量通过 inboundTag 绑定到指定 outbound。**

不能仅仅根据浏览器是否连接来选择节点。

**原则四：浏览器代理和 Windows 系统代理完全隔离。**

只能通过当前浏览器扩展的代理 API 设置代理，不调用 Windows 系统代理配置接口。

---

## 三、节点管理与路由设计

### 3.1 两种节点管理模式

#### 模式 A：共享节点

所有已连接浏览器使用同一个节点。

例如：

```text
共享节点：美国节点

Chrome  -> 美国节点
Edge    -> 美国节点
Firefox -> 美国节点
```

#### 模式 B：浏览器独立节点

每个浏览器单独指定节点。

例如：

```text
Chrome -> 美国节点
Edge   -> 日本节点
Firefox -> 香港节点
```

#### 模式切换规则

建议采用以下逻辑：

```python
def resolve_browser_node(browser, mode, profile, shared_node_id):
    if mode == "shared":
        return shared_node_id

    if mode == "independent":
        return profile.node_id or shared_node_id

    raise ValueError("Unsupported mode")
```

切换模式时：

1. 先计算所有已连接浏览器的新节点分配。
2. 检查节点是否存在、配置是否合法。
3. 生成新的 Xray 配置。
4. 使用临时配置执行 Xray 配置测试。
5. 配置测试通过后应用新配置。
6. 更新数据库。
7. 通知各浏览器刷新代理状态。

任何一步失败，都不能让浏览器处于“显示已连接、实际没有正确代理”的状态。

### 3.2 SQLite 数据库设计

建议至少包含以下表。

#### app_settings

| 字段 | 类型 | 说明 |
|---|---|---|
| id | INTEGER | 主键 |
| mode | TEXT | shared / independent |
| shared_node_id | TEXT | 默认共享节点 |
| created_at | TEXT | 创建时间 |
| updated_at | TEXT | 更新时间 |

#### nodes

| 字段 | 类型 | 说明 |
|---|---|---|
| id | TEXT | UUID |
| name | TEXT | 节点名称 |
| protocol | TEXT | vless / vmess |
| server | TEXT | 服务器地址 |
| port | INTEGER | 服务器端口 |
| outbound_json_encrypted | BLOB | DPAPI 加密后的配置 |
| enabled | INTEGER | 是否启用 |
| created_at | TEXT | 创建时间 |
| updated_at | TEXT | 更新时间 |

#### browser_profiles

| 字段 | 类型 | 说明 |
|---|---|---|
| browser_id | TEXT | chrome / edge |
| enabled | INTEGER | 是否启用 |
| node_id | TEXT | 独立节点 |
| local_port | INTEGER | 本地 SOCKS 端口 |
| last_status | TEXT | 最近连接状态 |
| updated_at | TEXT | 更新时间 |

#### operation_logs

| 字段 | 类型 | 说明 |
|---|---|---|
| id | INTEGER | 主键 |
| operation | TEXT | 操作类型 |
| browser_id | TEXT | 浏览器 |
| result | TEXT | success / failed |
| message | TEXT | 操作摘要 |
| created_at | TEXT | 时间 |

数据库要求：

- SQLite 开启适当的事务与 WAL 模式。
- 节点配置敏感部分使用 DPAPI 加密。
- 数据库文件放在 `%LOCALAPPDATA%\FanVPNPrivate\data`。
- 日志不得记录节点 UUID、密码、私钥、Reality 密钥等敏感字段。
- 删除正在使用的节点时应拒绝删除。
- 数据库升级使用版本迁移机制。

---

## 四、Xray Core 配置设计

### 4.1 单实例多 Inbound

Xray 配置应由程序动态生成。

结构示意：

```json
{
  "inbounds": [
    {
      "tag": "chrome-in",
      "listen": "127.0.0.1",
      "port": 10808,
      "protocol": "socks",
      "settings": {
        "auth": "noauth",
        "udp": true
      }
    },
    {
      "tag": "edge-in",
      "listen": "127.0.0.1",
      "port": 10818,
      "protocol": "socks",
      "settings": {
        "auth": "noauth",
        "udp": true
      }
    },
    {
      "tag": "firefox-in",
      "listen": "127.0.0.1",
      "port": 10828,
      "protocol": "socks",
      "settings": {
        "auth": "noauth",
        "udp": true
      }
    }
  ],
  "outbounds": [],
  "routing": {
    "domainStrategy": "IPIfNonMatch",
    "rules": []
  }
}
```

这是结构示意，不是可以直接投入生产的完整配置。实际配置需要根据节点协议、Xray 版本及路由规则生成。

### 4.2 Outbound 生成

每个有效节点生成一个独立 outbound：

```text
node-us-001
node-jp-001
node-hk-001
```

命名规则：

```text
node-{节点ID}
```

节点 ID 应限制为安全字符，避免直接将用户输入拼接到配置标识中。

### 4.3 Routing 规则

例如：

```json
{
  "type": "field",
  "inboundTag": ["chrome-in"],
  "outboundTag": "node-us-001"
}
```

```json
{
  "type": "field",
  "inboundTag": ["edge-in"],
  "outboundTag": "node-jp-001"
}
```

路由生成规则：

1. 私有地址、回环地址等本地流量规则优先。
2. 国内直连规则按预设策略处理。
3. 浏览器 inboundTag 到指定 outbound 的映射必须明确。
4. 未匹配到有效节点时禁止意外走默认代理。
5. 必须保留 direct 和 block 等基础 outbound。
6. 不允许使用含糊的默认路由掩盖节点分配错误。

建议增加 `route_mode` 配置，至少预留：

- global：所有流量通过节点。
- smart：按国内外规则分流。

V1.0 可以先实现 smart 和 global 两种模式，但需要分别测试。

### 4.4 Xray 生命周期管理

XrayManager 应提供：

```python
start()
stop()
restart()
is_running()
build_config()
validate_config()
get_process_info()
cleanup_orphan_process()
```

关键要求：

- 只有 Core Service 能启动、停止 Xray。
- 启动前执行配置校验。
- 配置校验失败时不得替换当前运行配置。
- 配置更新时采用临时文件和原子替换。
- 启动失败应记录可诊断错误。
- 停止时优先正常退出，超时后再强制终止。
- 不能误杀其他目录中的 Xray 进程。
- 异常退出后允许恢复。
- 程序启动时检查残留进程，但必须验证进程路径、PID 和进程身份。
- 不要仅凭进程名称 `xray.exe` 就执行 taskkill。

敏感配置只在运行所需时间内以明文存在。临时配置文件应设置合理 ACL，并在 Xray 加载完成后尽快删除；还应处理进程崩溃导致的残留文件。

---

## 五、Core Service 设计

### 5.1 服务职责

Core Service 是整个系统的控制中心。

负责：

1. 初始化 SQLite。
2. 读取节点和浏览器配置。
3. 启动、停止 Xray。
4. 生成 Xray 配置。
5. 管理节点。
6. 管理共享与独立模式。
7. 管理浏览器连接状态。
8. 检测本地代理端口。
9. 检测远程代理连通性。
10. 提供 Native Host 调用接口。

### 5.2 服务接口

建议统一使用 JSON 请求与响应。

| 接口 | 功能 |
|---|---|
| get_state | 获取全部状态 |
| add_node | 添加节点 |
| update_node | 编辑节点 |
| delete_node | 删除节点 |
| import_node | 导入节点 URI |
| set_mode | 切换模式 |
| set_shared_node | 设置共享节点 |
| set_browser_node | 设置浏览器独立节点 |
| connect_browser | 启用浏览器代理 |
| disconnect_browser | 关闭浏览器代理 |
| test_browser | 测试浏览器当前节点 |
| get_logs | 获取运行日志 |
| shutdown | 关闭服务 |

接口返回结构统一：

```json
{
  "success": true,
  "code": "OK",
  "message": "操作成功",
  "data": {}
}
```

错误返回：

```json
{
  "success": false,
  "code": "NODE_NOT_FOUND",
  "message": "指定节点不存在",
  "data": null
}
```

建议维护统一错误码：

- INVALID_REQUEST
- NODE_NOT_FOUND
- NODE_INVALID
- NODE_IN_USE
- XRAY_NOT_FOUND
- XRAY_CONFIG_INVALID
- XRAY_START_FAILED
- PROXY_TEST_FAILED
- BROWSER_NOT_SUPPORTED
- SERVICE_UNAVAILABLE
- AUTH_FAILED

### 5.3 服务安全

如果 Core Service 使用本机 HTTP：

- 只能监听 `127.0.0.1`。
- 不得监听 `0.0.0.0`。
- 使用随机高熵 Bearer Token。
- Token 使用 DPAPI 保存。
- 校验 Host 和 Origin。
- 关闭不必要的 CORS。
- 只接受明确允许的请求方法和路径。
- 请求体设置大小上限。
- 限制请求频率。
- 对所有操作执行参数验证。

更重要的是：Native Messaging Host 只能接受对应浏览器扩展的合法消息。不能让任意本机网页或其他程序轻易调用敏感管理接口。

建议 Core Service 和 Native Host 分离：

```text
Browser Extension
       |
Native Messaging
       |
Native Host
       |
Core Service
       |
Xray Manager
```

Native Host 负责验证消息、转发请求，不直接管理节点和 Xray。

---

## 六、Native Messaging 设计

### 6.1 Chrome / Edge 扩展通信

采用 Chrome Native Messaging。

Native Host 使用标准输入输出传递消息：

```text
4-byte message length
+
UTF-8 JSON message
```

必须正确处理：

- 消息长度。
- JSON 编码。
- 消息截断。
- 最大消息尺寸。
- 错误响应。
- Host 异常退出。
- Core Service 未启动。
- 请求超时。

### 6.2 Native Host 消息示例

请求：

```json
{
  "id": "request-001",
  "action": "connect_browser",
  "payload": {
    "browser": "chrome"
  }
}
```

响应：

```json
{
  "id": "request-001",
  "success": true,
  "data": {
    "browser": "chrome",
    "enabled": true,
    "node_id": "node-us-001"
  }
}
```

每个请求都应该有唯一 request ID，便于排查通信问题。

### 6.3 浏览器身份校验

Chrome 和 Edge 使用各自的 Native Messaging Host 注册信息。

不能通过客户端传入一个 `browser` 字段就信任浏览器身份。

应通过：

- 两个扩展各自的 Native Messaging Host 注册。
- Host 的 allowed_origins。
- 独立扩展 ID。
- 服务端允许的浏览器标识。

来建立浏览器身份边界。

---

## 七、Chrome / Edge 扩展设计

### 7.1 Manifest V3

主要权限：

```json
{
  "manifest_version": 3,
  "permissions": [
    "proxy",
    "storage",
    "nativeMessaging"
  ],
  "background": {
    "service_worker": "background.js"
  }
}
```

不申请无关权限。

### 7.2 扩展模块

建议目录：

```text
extension/
├── manifest.json
├── background.js
├── config.js
├── popup.html
├── popup.js
├── popup.css
├── native/
│   └── native-client.js
└── icons/
```

模块职责：

**background.js**

- 连接 Native Host。
- 管理当前浏览器代理。
- 处理扩展生命周期事件。
- 恢复代理状态。
- 接收本地服务状态。

**popup.js**

- 展示节点。
- 显示共享或独立模式。
- 连接和断开。
- 测试节点。
- 展示错误信息。

**native-client.js**

- 封装 Native Messaging。
- 处理消息 request ID。
- 处理超时与异常。

### 7.3 浏览器代理设置

启用时：

```javascript
chrome.proxy.settings.set({
  value: {
    mode: "fixed_servers",
    rules: {
      singleProxy: {
        scheme: "socks5",
        host: "127.0.0.1",
        port: 10808
      },
      bypassList: [
        "127.0.0.1",
        "localhost",
        "<local>"
      ]
    }
  },
  scope: "regular"
});
```

Edge 使用 10818。

关闭时恢复扩展启用前记录的浏览器代理设置：

```javascript
chrome.proxy.settings.clear({
  scope: "regular"
});
```

注意：`clear()` 不是无条件安全的。需要先记录原有设置，并确认代理设置仍由 FanVPN 控制后再恢复，避免覆盖用户后来主动修改的设置。

还应检查浏览器是否存在更高优先级的企业策略或其他扩展代理控制，遇到冲突时明确提示，不应谎报连接成功。

### 7.4 扩展生命周期

Manifest V3 Service Worker 可能被浏览器休眠。

因此：

- 不依赖常驻内存状态。
- 关键状态持久化到 chrome.storage.local。
- 浏览器启动时重新读取状态。
- Service Worker 重启时重新检查代理设置。
- Native Messaging 连接断开后允许重连。
- 浏览器关闭时 Core Service 不应立即停止，因为其他浏览器可能仍在使用。

---

## 八、节点导入与解析

### 8.1 V1.0 支持格式

优先支持：

- `vless://`
- `vmess://`

后续增加：

- `trojan://`
- `ss://`

节点导入应采用独立模块：

```text
agent/
└── protocols/
    ├── base.py
    ├── vless.py
    ├── vmess.py
    ├── trojan.py
    └── shadowsocks.py
```

### 8.2 解析流程

```text
用户输入节点 URI
       |
识别协议
       |
解析参数
       |
参数校验
       |
转换成统一节点模型
       |
生成 Xray outbound
       |
保存 SQLite
```

### 8.3 节点参数校验

VLESS 至少考虑：

- UUID
- address
- port
- encryption
- flow
- network
- security
- SNI
- fingerprint
- Reality publicKey
- Reality shortId
- WebSocket path
- gRPC serviceName

VMess 至少考虑：

- UUID
- alterId
- cipher
- network
- TLS
- SNI
- WebSocket path
- Host

需要正确处理 URL 编码、IPv6 地址、默认值、缺失字段及非法端口。

不要把不同传输方式的参数混用。

### 8.4 统一节点模型

内部使用统一数据结构：

```python
class Node:
    id: str
    name: str
    protocol: str
    server: str
    port: int
    outbound: dict
```

协议解析器负责生成合法的 Xray outbound，XrayManager 不应该重复解析 URI。

---

## 九、界面设计

V1.0 建议使用本地桌面管理界面，不要把所有管理功能塞进浏览器插件。

建议主程序界面：

### 页面一：运行状态

显示：

- Core Service 状态。
- Xray Core 状态。
- 当前工作模式。
- Chrome 连接状态。
- Edge 连接状态。
- 当前使用节点。
- 本机 SOCKS 端口。

### 页面二：节点管理

功能：

- 添加节点。
- 粘贴 URI 导入。
- 编辑节点。
- 删除节点。
- 测试节点。
- 显示协议。
- 显示服务器地址。
- 显示节点名称。

不显示密码、UUID、私钥等敏感内容。

### 页面三：浏览器管理

```text
Chrome
状态：已连接
节点：美国节点
本地端口：10808
[断开连接]

Edge
状态：已连接
节点：日本节点
本地端口：10818
[断开连接]
```

### 页面四：模式管理

```text
工作模式：

( ) 共享节点
( ) 浏览器独立节点

共享节点：[美国节点 ▼]

Chrome：[美国节点 ▼]
Edge：[日本节点 ▼]
```

### 页面五：日志

显示：

- 服务启动。
- Xray 启动。
- Xray 配置测试。
- 节点连接测试。
- 浏览器启停。
- 错误信息。

日志必须脱敏。

如果 V1.0 暂时不开发独立桌面 GUI，可以先用 Core Service + Chrome/Edge Popup 完成核心功能，管理界面留到 V1.0.1。

---

## 十、项目目录结构

建议最终工程结构：

```text
FanVPN-Private/
│
├── agent/
│   ├── __init__.py
│   ├── main.py
│   ├── core_service.py
│   ├── native_host.py
│   ├── xray_manager.py
│   ├── storage.py
│   ├── security.py
│   ├── models.py
│   ├── config_builder.py
│   ├── node_manager.py
│   ├── connectivity.py
│   ├── logger.py
│   │
│   └── protocols/
│       ├── __init__.py
│       ├── base.py
│       ├── vless.py
│       └── vmess.py
│
├── extension/
│   ├── chrome/
│   │   ├── manifest.json
│   │   ├── background.js
│   │   ├── config.js
│   │   ├── popup.html
│   │   ├── popup.js
│   │   └── popup.css
│   │
│   └── edge/
│       ├── manifest.json
│       ├── background.js
│       ├── config.js
│       ├── popup.html
│       ├── popup.js
│       └── popup.css
│
├── build/
│   ├── build_windows.bat
│   ├── download_xray.ps1
│   ├── requirements-build.txt
│   └── version.txt
│
├── installer/
│   ├── FanVPNPrivate.iss
│   ├── Register-NativeHosts.ps1
│   ├── Unregister-NativeHosts.ps1
│   └── config/
│
├── tests/
│   ├── test_protocols.py
│   ├── test_storage.py
│   ├── test_security.py
│   ├── test_config_builder.py
│   ├── test_xray_manager.py
│   ├── test_core_service.py
│   └── test_native_host.py
│
├── docs/
│   ├── ARCHITECTURE.md
│   ├── DATABASE.md
│   ├── API.md
│   ├── SECURITY.md
│   ├── BUILD.md
│   ├── INSTALL.md
│   └── ACCEPTANCE.md
│
├── requirements.txt
├── README.md
├── RELEASE_NOTES.md
└── LICENSE
```

Chrome 和 Edge 可以共用大部分源码，但建议构建时分别生成扩展包，配置不同的 Native Messaging Host 名称及扩展 ID。

---

## 十一、Windows 安装与构建

### 11.1 构建流程

```text
Python 源码
    |
PyInstaller
    |
CoreService.exe
NativeHost.exe
    |
下载并校验 Xray Core
    |
组装浏览器扩展
    |
生成 Native Messaging Host 配置
    |
Inno Setup
    |
FanVPNPrivate-Setup.exe
```

### 11.2 安装目录

建议：

```text
%LOCALAPPDATA%\Programs\FanVPNPrivate\
    CoreService.exe
    NativeHost.exe
    xray.exe
    extension\
    config\
    logs\
```

用户数据：

```text
%LOCALAPPDATA%\FanVPNPrivate\
    data\
    logs\
    runtime\
```

不要把用户数据库、Token 和节点配置放在安装目录。

### 11.3 安装程序功能

Inno Setup 负责：

1. 安装程序文件。
2. 安装 Xray Core。
3. 安装 Chrome 扩展文件。
4. 安装 Edge 扩展文件。
5. 注册 Native Messaging Host。
6. 写入 Chrome 和 Edge 注册表。
7. 创建开始菜单快捷方式。
8. 配置卸载逻辑。

### 11.4 扩展 ID

Chrome 和 Edge 扩展需要稳定的 Extension ID。

开发阶段可以通过固定的 manifest key 或稳定的开发配置保持 ID 一致。

正式发布时必须：

- 为扩展固定发布密钥。
- 确定 Chrome Extension ID。
- 确定 Edge Extension ID。
- 将准确 ID 写入 Native Messaging Host 的 allowed_origins。
- 安装程序注册对应 Host。

不能在安装程序里随意猜测扩展 ID。

### 11.5 Xray Core 下载

构建时从官方 Xray-core Release 获取对应 Windows 版本。

要求：

- 固定版本。
- 校验 SHA256。
- 保存版本信息。
- 记录下载来源。
- 不允许无校验直接执行下载文件。

正式发布时应锁定已验证的 Xray Core 版本，不要每次构建都自动拉取最新版本。

---

## 十二、安全设计

### 12.1 节点信息保护

敏感字段包括：

- UUID。
- 密码。
- 私钥。
- Reality 参数。
- 节点完整 outbound JSON。
- IPC Token。

使用 Windows DPAPI 加密。

建议按当前 Windows 用户加密，并限制本地文件 ACL。

### 12.2 日志脱敏

禁止记录：

- 完整节点 URI。
- UUID。
- 密码。
- 私钥。
- Bearer Token。
- 完整 outbound JSON。

### 12.3 本地端口安全

SOCKS 端口只绑定：

```text
127.0.0.1
```

不能绑定：

```text
0.0.0.0
```

### 12.4 防止配置泄露

- 临时配置文件限制访问权限。
- 不将节点 URI 放在命令行参数中。
- 不把敏感参数写入日志。
- 退出时清理运行时配置文件。
- 崩溃恢复时清理遗留临时文件。
- 数据库和日志目录设置合适 ACL。

### 12.5 故障安全

连接失败时：

1. 不得显示连接成功。
2. 恢复浏览器原有代理设置。
3. 回滚数据库连接状态。
4. 记录脱敏错误。
5. 提示用户检查节点和网络。

如果 Xray Core 崩溃：

- 检测到本地 SOCKS 端口失效。
- 通知浏览器代理状态异常。
- 尝试恢复 Core。
- 恢复失败时关闭 FanVPN 设置的浏览器代理。
- 不影响其他浏览器的原有代理配置。

---

## 十三、测试与验收

### 13.1 单元测试

| 测试模块 | 测试内容 |
|---|---|
| Protocol | VLESS、VMess URI 解析 |
| Storage | 节点保存、读取、删除 |
| Security | DPAPI 加解密 |
| ConfigBuilder | Inbound、Outbound、Routing |
| XrayManager | 启停、重启、配置测试 |
| CoreService | 模式切换、节点分配 |
| NativeHost | 消息收发、异常处理 |
| Extension | 代理启停与状态恢复 |

### 13.2 集成测试

必须在 Windows 10/11 实机完成：

1. 安装程序首次安装。
2. Chrome 扩展连接 Native Host。
3. Edge 扩展连接 Native Host。
4. 两个浏览器同时连接。
5. 不同节点分别连接。
6. 共享节点模式。
7. 独立节点模式。
8. 节点切换。
9. 连接失败回滚。
10. Xray 异常退出恢复。
11. 浏览器重启。
12. Core Service 重启。
13. 卸载程序。
14. Windows 系统代理未改变。

### 13.3 网络测试

使用不同节点分别访问 IP 查询服务，验证：

- Chrome 出口 IP。
- Edge 出口 IP。
- 本地 SOCKS 是否正常。
- DNS 是否按照预期解析。
- HTTPS 是否正常。
- UDP 是否符合配置预期。
- WebRTC 是否存在 IP 泄露。
- 国内直连策略是否正确。

注意：浏览器代理设置不等于完整的系统级流量保护。WebRTC、DNS、QUIC 等行为必须单独测试，不能默认认为全部流量都被代理。

### 13.4 最终验收标准

| 验收项目 | 合格标准 |
|---|---|
| Xray 实例 | 同时只有一个 |
| Chrome 代理 | 可独立启停 |
| Edge 代理 | 可独立启停 |
| 浏览器节点 | 可以分别指定 |
| 共享模式 | 两浏览器使用同一节点 |
| 独立模式 | 两浏览器使用不同节点 |
| 系统代理 | 不被修改 |
| Native Messaging | 两浏览器均正常 |
| 节点保存 | 重启后保留 |
| Core 崩溃 | 能检测并恢复或安全断开 |
| 卸载 | 清理注册信息及程序文件 |
| 安全 | 无明文 Token 和节点凭据日志 |

---

## 十四、开发计划

建议采用 6 个阶段推进。以下时间为开发估算，取决于实际 Windows 环境和测试条件。

### 阶段一：工程整理与协议基础（1～2 天）

目标：建立稳定的节点数据模型。

任务：

- 整理原始 FanVPN 工程。
- 清除原有公版远程配置和嵌入式私钥逻辑。
- 建立统一 Node 模型。
- 完成 VLESS 解析器。
- 完成 VMess 解析器。
- 完成 SQLite 数据库。
- 完成 DPAPI 封装。
- 完成基础单元测试。

交付：

- 节点管理模块。
- 数据库模块。
- 协议解析模块。
- 基础测试。

### 阶段二：Xray Manager（2～3 天）

目标：一个 Xray Core 支持多个浏览器入站。

任务：

- 下载并固定 Xray Core 版本。
- 实现动态配置生成。
- 创建 Chrome、Edge、Firefox 预留 Inbound。
- 实现多节点 Outbound。
- 实现 inboundTag 路由。
- 实现配置测试。
- 实现启动、停止、重启。
- 实现进程异常检测。
- 实现残留进程清理。

交付：

- XrayManager。
- ConfigBuilder。
- Xray 配置测试。
- 本地 SOCKS 测试。

### 阶段三：Core Service（2～3 天）

目标：完成统一控制中心。

任务：

- 实现 Core Service。
- 实现节点 CRUD。
- 实现共享模式。
- 实现独立模式。
- 实现节点分配。
- 实现浏览器连接管理。
- 实现连通性测试。
- 实现状态查询。
- 实现安全认证。
- 实现日志脱敏。

交付：

- CoreService.exe。
- 完整 API。
- 数据库事务。
- 服务状态管理。

### 阶段四：Native Messaging 与浏览器扩展（2～3 天）

目标：Chrome、Edge 分别控制代理。

任务：

- 实现 Native Host。
- 实现消息协议。
- 实现 Chrome MV3 扩展。
- 实现 Edge MV3 扩展。
- 实现浏览器独立端口。
- 实现代理设置与恢复。
- 实现状态同步。
- 实现扩展休眠恢复。
- 实现错误提示。

交付：

- NativeHost.exe。
- Chrome 扩展。
- Edge 扩展。

### 阶段五：安装程序与打包（1～2 天）

目标：形成可安装版本。

任务：

- PyInstaller 打包。
- 下载并校验 Xray。
- 固定扩展 ID。
- 生成 Native Messaging Host 配置。
- 注册 Chrome、Edge。
- 编写 Inno Setup。
- 编写卸载逻辑。
- 编写安装说明。

交付：

- FanVPNPrivate-Setup.exe。
- 安装包说明。
- 卸载说明。

### 阶段六：Windows 实机测试（2～3 天）

目标：确保真实网络环境可用。

任务：

- Windows 10 安装测试。
- Windows 11 安装测试。
- Chrome 测试。
- Edge 测试。
- 双浏览器不同节点测试。
- 系统代理隔离测试。
- Xray 崩溃测试。
- Core Service 崩溃测试。
- 卸载与重新安装测试。
- 安全测试。

交付：

- 测试报告。
- 问题修复清单。
- V1.0 Release。

### 预计开发周期

| 阶段 | 预计时间 |
|---|---:|
| 工程整理与协议基础 | 1～2 天 |
| Xray Manager | 2～3 天 |
| Core Service | 2～3 天 |
| Native Messaging 与扩展 | 2～3 天 |
| 安装程序与打包 | 1～2 天 |
| 实机测试 | 2～3 天 |
| **合计** | **10～16 个工作日** |

这是单人使用 OpenCode 辅助开发的初步估算，不包含较大规模的 UI 重构和复杂协议兼容问题。

---

## 十五、OpenCode 开发执行规范

### 15.1 不要一次性让 AI 重写整个项目

建议采用：

```text
读取工程
  ↓
分析现有代码
  ↓
确定修改文件
  ↓
编写实现
  ↓
运行测试
  ↓
检查差异
  ↓
确认后进入下一阶段
```

每个阶段完成后必须保留可运行版本。

### 15.2 每阶段必须有交付标准

不能只要求 OpenCode 输出代码。

每阶段必须提供：

- 修改文件列表。
- 新增文件列表。
- 架构变化说明。
- 测试命令。
- 测试结果。
- 未解决问题。
- 下一阶段依赖。

### 15.3 代码修改约束

- 不随意重构无关模块。
- 不删除原有可复用功能。
- 不改变已经确认的架构。
- 不引入没有必要的第三方依赖。
- 不硬编码节点信息。
- 不硬编码扩展 ID。
- 不把敏感数据写入日志。
- 不允许测试失败后直接进入下一阶段。
- 不允许通过 Mock 测试替代真实 Xray 测试。
- 不允许将尚未实测的功能标记为已完成。

### 15.4 Git 版本管理

每个阶段完成后提交一次：

```bash
git add .
git commit -m "feat: complete protocol and storage modules"
```

建议版本：

```text
v0.1.0  节点模型和数据库
v0.2.0  Xray Manager
v0.3.0  Core Service
v0.4.0  Native Messaging
v0.5.0  Chrome / Edge 扩展
v0.6.0  Windows 安装程序
v1.0.0  正式版本
```

---

## 十六、V1.0 之后的扩展规划

V1.1：

- Trojan。
- Shadowsocks。
- 节点批量导入。
- 节点延迟测试。
- 节点连通性检测。
- 节点分组。

V1.2：

- 节点订阅。
- 自动更新节点。
- 节点测速。
- 自动选择最优节点。
- 连接历史。

V2.0：

- Firefox 扩展。
- 多用户配置。
- 浏览器多 Profile。
- 节点规则管理。
- 自定义分流规则。
- 多设备配置同步。

---

## 十七、最终开发优先级

严格按照以下顺序：

1. 节点解析和数据库。
2. Xray 单实例与多 Inbound。
3. 浏览器 inboundTag 到 outbound 路由。
4. Core Service。
5. Native Messaging。
6. Chrome 扩展。
7. Edge 扩展。
8. 共享和独立节点模式。
9. 故障恢复和安全加固。
10. Windows 安装程序。
11. 实机验收。

**最重要的技术原则：先确保 Xray 单实例多入站路由正确，再开发浏览器界面。**

只要 Xray 路由和浏览器端口隔离正确，Chrome、Edge 的独立节点选择就有可靠的底层基础。

## 十八、单包多实例（v0.9.5）

便携包升级为「一个包、多个隔离实例」：同一台电脑上的多个浏览器
（含同一浏览器的多个独立 user-data-dir 配置，如系统 Chrome 与 ChromeGo）
各自运行一个独立实例，节点/订阅/连接状态完全隔离；整包拷贝到其他电脑即可使用。

### 18.1 实例表（内置，无需用户配置）

| 实例 id | 服务对象 | Native host | SOCKS | service_port | 扩展目录 |
|---|---|---|---|---|---|
| `chrome` | 系统 Chrome | `com.perwindow.chrome` | 11888 | 11988 | `extension\chrome` |
| `chrome-b` | 同一 Chrome 的第二个配置 | `com.perwindow.chrome.b` | 11889 | 11989 | `extension\chrome-b` |
| `edge` | 系统 Edge | `com.perwindow.edge` | 11890 | 11990 | `extension\edge` |
| `edge-b` | 同一 Edge 的第二个配置 | `com.perwindow.edge.b` | 11891 | 11991 | `extension\edge-b` |

约束：同一浏览器的两个变体扩展 ID 相同（同一 manifest key），
**必须装在同一个浏览器的不同 user-data-dir/profile 中**；同一 profile 只能装一个。
（v0.9.6 起实例表外置为包根目录的 instances.json，端口与新增实例见 §18.5；上表为 v0.9.5 的初始值。）

### 18.2 实例身份与数据

- 实例身份链路：扩展 → wrapper（`--instance <id> --service-url <端口>`）
  → NativeHost（按实例读 token、拉起服务）→ CoreService（`--instance <id>`）。
- 数据根：frozen 构建 = `<包>\perwindow-data\<实例>\{data,runtime,logs}`；
  开发构建保持 `%LOCALAPPDATA%\PerWindow`（单实例）。
- `PERWINDOW_DATA_ROOT` 环境变量仍然最高优先（多实例共享同一目录时自行承担后果）。
- host 清单与 wrapper 生成在 `<包>\native-host\`（全部实例共用一份），
  由 `CoreService.exe --register-hosts` / 服务启动时一次性注册全部 4 个实例。
- 服务端口 bind 仍是每个实例的单实例锁；`启动.cmd` 只注册、不常驻，
  各实例服务由对应扩展首次连接时自动拉起。

### 18.3 孤儿 Xray 清理（多实例共享同一 xray.exe）

四个实例共用包内同一个 `xray.exe`，镜像路径相同，旧的
「按完整路径杀孤儿」会互杀其他实例正在运行的 Xray。因此清理规则收紧为：

1. 只考虑镜像名与包内 xray.exe 相同的进程（外部 xray，如 v2rayN，仍然不碰）；
2. **父进程存活且父进程镜像名等于本服务镜像名（frozen 为 `CoreService.exe`，
   开发为解释器名）的进程视为其他实例的活进程，跳过**；
3. 只有父进程已死（或父 PID 被无关进程复用）的才是真孤儿，才终止。

### 18.4 构建与分发

- `build/build_portable.py` 在 staging 目录组装并打 zip（zip 永不含运行数据），
  再把 staging 覆盖到 `dist\PerWindow-Portable\`（保留其中的 `perwindow-data\`
  与 `native-host\`，重建不清数据）。
- `extension\chrome-b`、`extension\edge-b` 由构建从基础变体生成：
  manifest（含 key → 扩展 ID）原样复制，仅 `config.js` 的
  `nativeHostName` / `socksPort` 不同。
- 分发 zip 解压后即为完整包；升级已部署的包时直接覆盖文件即可，实例数据不丢。
- 弹窗不再显示「共享节点 / 浏览器独立」切换（扩展 0.4.1）：每个实例只服务一个浏览器，
  该开关失去跨浏览器共享的含义，且未选共享节点时切换会导致断网。
  服务端 `set_mode` 接口保留，实例默认停在 `shared` 模式，选节点/连接功能不变。
- 一键测速改为单次请求（扩展 0.4.2）：popup 不再按 10 个节点分批，一次 `test_nodes` 最多带 200 个节点
  （服务端上限 `_MAX_SPEEDTEST_NODES`），探测并发上限 `_SPEEDTEST_WORKERS = 64`；
  结果在请求返回后一次性显示。
- 操作类消息的响应直接携带最新状态（`{state, enabled, lastError}` 加各接口自身字段），
  popup 成功时直接渲染，不再追加 `ui-state` 刷新；仅失败时重新同步一次。
  点击节点不再预检 `get_state`（模式取自 `chrome.storage.local` 缓存，无缓存时才回源）。

### 18.5 实例表外置与端口迁移（v0.9.6）

- **实例表外置**：`paths.py` 不再内置实例清单，改为读取 exe 旁边的
  `instances.json`（开发模式在 `%LOCALAPPDATA%\PerWindow\`；缺失时按内置默认
  生效）。客户加一行即可新增浏览器实例：`id`（小写字母/数字/连字符，同时用作
  扩展目录名和数据目录名）、`browser`（chrome/edge）、`host_name`、`socks_port`、
  `service_port`；id、host_name 与两个端口都必须唯一，非法表直接报错拒绝启动，
  绝不静默回退。
- **扩展目录改为注册时生成**：`extension/<id>\` 在注册时（`启动.cmd` / 服务启动
  自动注册）从品牌基础目录（`extension\chrome` / `extension\edge`）自动同步生成，
  `config.js` 一律由表生成——变体目录的 manifest 损坏也会被基础目录自动修复，
  扩展 ID 保持稳定。构建产物只包含两个品牌基础目录和默认 `instances.json`。
- **删除实例**：从表中删除一行后，其宿主清单与注册表项在下次注册/卸载时自动
  清理；只认注册目录里的清单文件，其他应用的注册不受影响。
- **端口迁移**：SOCKS = 11888 + n、服务 = 11988 + n。原 10808/10809 与 v2rayN
  默认端口冲突；原 3765x 服务端口落在 Windows 动态端口范围内（本机 32768 起），
  可能被随机外连占用导致绑定失败并被误报为「已有实例」。新段低于动态端口范围
  下限，且避开 Clash（7890/7891）、Tor（9050）、Hiddify（12334）等常见默认值。
- **迁移注意**：升级后必须重新加载扩展——浏览器残留的代理设置仍指向旧端口，
  处于断开状态的实例不会被清掉，重新连接一次即可修正；随后双击 `启动.cmd`
  重新生成宿主清单（服务端口已变更）。
- `config_builder.BROWSER_INBOUNDS` 的端口只是旧式单实例默认值，生产路径一律
  使用实例表端口；表缺失时冻结构建写入默认表，开发模式仅使用默认值不落盘。

### 18.6 服务随连接状态自动退出（v0.9.7）

- `CoreService.exe` 启动一个看门狗线程：本实例没有任何浏览器处于连接状态、
  没有进行中的请求、且空闲超过 30 秒（`IDLE_EXIT_SECONDS`）时，写一条 INFO
  日志并正常退出（`service.close()` 顺带停 xray、关数据库）。已连接状态下
  永不自动退出。
- 只认「连接状态」这一个信号：宿主管道断开（弹窗关闭约 30 秒后必然发生）
  不作为退出依据，避免浏览网页期间服务反复启停。浏览器在连接状态下关闭时，
  服务保留，重开浏览器自动恢复连接（原「浏览器关闭时不应立即停止」原则不变）。
- 断开状态下管理节点、导入、测速等操作会重置空闲计时；服务退出后下次操作由
  NativeHost 自动重新拉起（冷启动约 1.4 秒，弹窗有进度文字）。长操作（如
  全量测速）期间有在途请求计数保护，不会中途退出。
- `unregister_all`/`register_all` 的清理语义见 §18.5；`shutdown` 接口保持不变。
