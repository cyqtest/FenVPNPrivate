# 分窗代理 PerWindow

面向 Windows 10/11 的私有化浏览器代理工具：**每个浏览器实例拥有独立、互不影响的
代理出口**，完全不修改 Windows 系统代理，不需要管理员权限。

```
Chrome → 美国节点
Edge   → 日本节点      两浏览器同时在线，出口 IP 各自独立，
其他程序 → 直连          关掉任何一个都不影响另一个
```

---

## 📦 下载便携包

免安装便携包位于仓库 **`dist/*.zip`**（内置 Xray 内核，无需 Python 环境，解压即用）。

当前版本 `PerWindow-Portable-v0.9.9.zip` 的完整性校验（SHA-256）：

```
A7E3341253923592B1AE732926AF362ABB05011C20AFAC6075D9515D652EC293
```

### 使用步骤

解压到任意目录（建议路径不含中文），然后按下面四步操作。

#### 第 1 步：规划你要开启的浏览器出口（不需要就跳过）

包内 `instances.json` 已默认配好 4 个浏览器实例：

| 实例 id | 对应浏览器 | 本地 SOCKS 端口 |
|---|---|---|
| `chrome` | 系统 Chrome | 11888 |
| `chrome-b` | Chrome 的第二个配置（如 ChromeGo） | 11889 |
| `edge` | 系统 Edge | 11890 |
| `edge-b` | Edge 的第二个配置 | 11891 |

- **只用系统 Chrome 和 Edge**：不用改任何东西，直接去第 2 步；
- **想要更多或更少出口**：用记事本打开 `instances.json`，照现有格式增删行：
  - `id`：小写字母、数字、连字符（它会同时用作扩展目录名和数据目录名）；
  - `browser`：填 `chrome` 或 `edge`；
  - `socks_port` / `service_port`：不能与其他行重复（新行按 11892 / 11992 顺序往下排）；
- **在第二个配置里使用的前提**：同一浏览器的两个配置必须用各自的独立
  user-data-dir（例如 ChromeGo 自带 `--user-data-dir=...` 启动参数）。

#### 第 2 步：运行启动脚本

双击包根目录的 **`分窗代理-启动.cmd`**，它会自动完成两件事：

1. 注册 Native Messaging 宿主（当前用户级，免管理员）；
2. 按 `instances.json` 的每一行，自动生成对应的扩展目录 `extension\<id>\`。

完成后 `extension\` 下每个实例 id 都有对应子目录即成功。
以后把包移动到新位置，重新双击一次启动脚本即可自动纠正。

#### 第 3 步：在每个浏览器里安装扩展

打开对应浏览器，地址栏进入扩展管理页 → 开启右上角「开发者模式」→
点「加载已解压的扩展程序」→ 选择 `extension\<id>\` 子目录：

| 浏览器 | 扩展管理页地址 | 选择目录 |
|---|---|---|
| Chrome | `chrome://extensions` | `extension\chrome`（第二个配置选 `extension\chrome-b`） |
| Edge | `edge://extensions` | `extension\edge`（第二个配置选 `extension\edge-b`） |

⚠ 一定要选**子目录**，不要选 `extension` 目录本身——`manifest.json` 在子目录里，
选错会报「清单文件缺失或不可读取」。

安装后核对扩展 ID（内置固定密钥，任何机器上加载都相同，须与浏览器显示的一致）：

| 品牌 | 扩展 ID |
|---|---|
| Chrome（`chrome` 与 `chrome-b` 相同） | `kpeebmgeingaflmmcahkfajhnnncmbfc` |
| Edge（`edge` 与 `edge-b` 相同） | `fnoichlcijnfaggamomhciamjiebbpma` |

同一品牌的扩展 ID 相同，所以**同一个浏览器配置里只能加载其中一个**。

#### 第 4 步：导入节点、连接

点击浏览器工具栏的「分窗代理」图标：

1. 在「导入」框粘贴任意一种内容：`vless://` / `vmess://` 节点链接、整段 Base64
   订阅内容、订阅 URL 或 Clash/Mihomo YAML——一次导入全部节点，自动跳过重复；
2. 点选一个节点；
3. 打开顶部大开关连接。「一键测速」会并行测试全部节点延迟并按速度排序；
   点节点行旁的 `×` 删除单个节点，「清空」删除全部。

**每个浏览器实例各自导入自己的节点**——节点库、订阅、连接状态按实例完全隔离，
互不可见。端口规则：SOCKS = `11888 + 序号`、服务 = `11988 + 序号`，
已避开 v2rayN、Clash 常用端口。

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
