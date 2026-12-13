# 分窗代理 PerWindow

面向 Windows 10/11 的私有化浏览器代理工具：**每个浏览器实例拥有独立、互不影响的
代理出口**，完全不修改 Windows 系统代理，不需要管理员权限。

```
Chrome → 美国节点
Edge   → 日本节点      两浏览器同时在线，出口 IP 各自独立，
其他程序 → 直连          关掉任何一个都不影响另一个
```

---

## 📦 下载便携包（大多数用户从这里开始）

免安装便携包：**`dist/PerWindow-Portable-v0.9.9.zip`**（35.7 MB，内置 Xray 内核，
无需 Python 环境，解压即用）。

完整性校验（SHA-256）：

```
A7E3341253923592B1AE732926AF362ABB05011C20AFAC6075D9515D652EC293
```

### 快速开始

1. **解压**到任意目录（建议路径不含中文）；
2. 双击 **`分窗代理-启动.cmd`**：自动注册 Native Messaging 宿主
   （当前用户级、免管理员；服务在扩展首次连接时按需自动启动）；
3. **加载扩展**（开发者模式 → 加载已解压的扩展程序，选子目录而非 `extension` 本身）：
   - Chrome：选择 `extension\chrome`
   - Edge：选择 `extension\edge`
4. 点击工具栏「分窗代理」图标 → **导入**框粘贴 `vless://` / `vmess://` 链接、
   Base64 订阅内容或订阅 URL → 点选节点 → 打开顶部连接开关。

核对扩展 ID（内置固定密钥，任何机器上加载都相同，须与浏览器显示的一致）：

| 浏览器 | 扩展目录 | 扩展 ID |
|---|---|---|
| 系统 Chrome | `extension\chrome` | `kpeebmgeingaflmmcahkfajhnnncmbfc` |
| 系统 Edge | `extension\edge` | `fnoichlcijnfaggamomhciamjiebbpma` |

### 日常使用

- **一键测速**：并行测试全部节点延迟，按速度排序，点选最快的即可；
- **删除节点**：点节点行旁的 `×` 删除单个，「清空」删除全部；
- **换节点**：直接点选另一个节点，无需断开重连。

### 同一浏览器要第二个独立出口？

例如系统 Chrome 和 ChromeGo（独立配置目录）各自走不同节点：

1. 用记事本编辑包根目录的 `instances.json`，照现有格式加一行：

   ```json
   { "id": "chrome-b", "browser": "chrome",
     "host_name": "com.perwindow.chrome.b", "socks_port": 11889, "service_port": 11989 }
   ```

2. 重新双击 `分窗代理-启动.cmd`，`extension\chrome-b\` 会自动生成；
3. 在第二个浏览器配置里加载 `extension\chrome-b\`
   （同品牌扩展 ID 相同，必须各用各的浏览器配置目录）。

每个实例的节点库、订阅、连接状态**完全隔离**，互不可见。
端口规则：SOCKS = `11888 + 序号`、服务 = `11988 + 序号`，已避开 v2rayN、Clash 常用端口。

### 数据与日志位置

按实例分隔（`<实例>` 为 `chrome` / `chrome-b` / `edge` / `edge-b`）：

- 数据库与令牌：`perwindow-data\<实例>\data\`（节点配置经 DPAPI 加密）
- 日志：`perwindow-data\<实例>\logs\`（已脱敏，不记录 UUID / 密码 / 令牌）

### 卸载

双击 **`分窗代理-卸载.cmd`**（反注册宿主），再在各浏览器移除扩展、删除包目录即可。
迁移到新电脑：整个文件夹复制过去，重新运行启动脚本即可，无需改任何配置。

### 常见问题

- **显示未运行 / 连接失败**：首次运行 Windows 可能询问防火墙——服务仅监听
  `127.0.0.1`，允许即可；
- **「清单文件缺失或不可读取」**：加载扩展时选错了目录——要选 `extension\chrome`
  这类**子目录**，不是 `extension` 本身；
- **扩展 ID 不匹配**：不要修改 `manifest.json` 中的 `key` 字段，修改后 ID 变化会被拒绝；
- **两个配置互不影响的前提**：同一浏览器的两个配置必须使用不同的 user-data-dir。

> 完整文档见包内 `README-Portable.md`。

---

## 🛠 从源码构建（开发者）

### 技术架构

```text
浏览器扩展 (Manifest V3)
   │  Native Messaging
   ▼
Native Host ──► Core Service (Python, 本地 HTTP)
                   │  管理 Xray 生命周期 + SQLite 节点库
                   ▼
               Xray Core（单实例，SOCKS 入口按实例分配端口）
```

| 组件 | 技术 |
|---|---|
| 本地服务 | Python + 标准库 HTTP 服务，SQLite 存储 |
| 敏感配置 | Windows DPAPI 按当前用户加密 |
| 代理内核 | Xray Core（本地打包） |
| 浏览器端 | Chrome/Edge Manifest V3 扩展 + Native Messaging |
| 分发 | PyInstaller 便携包 |

协议支持：VLESS、VMess（Trojan / Shadowsocks 为后续扩展）。

### 仓库结构

```
├── agent/            Core Service 与 Native Host（Python）
│   ├── main.py               服务入口（端口即单实例锁）
│   ├── core_service.py       服务编排：节点 / Xray / 连接状态
│   ├── protocols/            vless / vmess / clash 协议解析
│   ├── config_builder.py     生成 Xray 配置
│   ├── subscription.py       订阅导入（URI / Base64 / URL / Clash YAML）
│   ├── security.py           DPAPI 加密与访问令牌
│   └── storage.py            SQLite 节点与实例数据
├── extension/        浏览器扩展（chrome / edge 变体）
├── installer/        Native Messaging 宿主清单与开发用启动器
├── build/            PyInstaller 便携打包与扩展签名密钥工具
├── dist/             便携包发布产物（zip）
└── tests/            pytest 全量测试
```

### 开发运行

1. 创建虚拟环境并安装依赖（Windows）：

   ```bat
   create_venv.bat
   venv\Scripts\pip install -r requirements.txt
   ```

2. 生成固定扩展签名密钥并注入 manifest（一次即可，私钥留在本地不入库）：

   ```bat
   venv\Scripts\python build\make_extension_keys.py
   ```

3. 启动 Core Service（服务按需自动启动，通常无需手动拉起）：

   ```bat
   venv\Scripts\python -m agent.main --instance chrome
   ```

4. 加载扩展：`chrome://extensions` → 开发者模式 → 加载已解压的扩展程序
   → 选择 `extension\chrome`（Edge 同理选 `extension\edge`）。

### 测试

```bat
venv\Scripts\python -m pytest
```

覆盖协议解析、配置生成、存储、订阅导入、服务 HTTP 接口、Native Host、
路径与进程工具等模块。

### 打包便携版

```bat
venv\Scripts\python build\build_portable.py
```

产物为免安装便携包（`CoreService.exe` + `NativeHost.exe` + Xray + 扩展）。

---

## 🔒 安全设计

- 服务与 SOCKS 入口仅监听 `127.0.0.1`，不对局域网开放
- 节点敏感配置（UUID、密码等）经 Windows DPAPI 按当前用户加密
- 日志不记录 UUID / 密码 / 令牌等敏感字段
- 扩展与宿主之间以固定扩展 ID（内置签名公钥）双向校验

## 📋 状态

V1.0 当前支持 Chrome / Edge（Chromium），Firefox 仅预留架构。
本项目为私有化工具，不含任何节点资源与订阅服务。
