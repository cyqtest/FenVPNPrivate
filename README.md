# 分窗代理 PerWindow

面向 Windows 10/11 的私有化浏览器代理工具：本地 Core Service + 单实例 Xray Core，
让 **每个浏览器实例拥有独立、互不影响的代理出口**，且完全不修改 Windows 系统代理。

```
Chrome → 美国节点
Edge   → 日本节点      两浏览器同时在线，出口 IP 各自独立，
其他程序 → 直连          关掉任何一个都不影响另一个
```

## 功能特性

- **按浏览器实例分流**：系统 Chrome / Edge，以及同一浏览器的多个独立配置
  （如 ChromeGo），各自加载扩展变体，节点库、订阅、连接状态完全隔离
- **多节点管理**：手动添加 / 编辑 / 删除节点；一键并行测速（按延迟排序）
- **订阅导入**：支持粘贴 `vless://` / `vmess://` 链接、整段 Base64 订阅内容、
  订阅 URL 或 Clash/Mihomo YAML，一次导入全部节点并自动去重
- **零系统侵入**：不写 Windows 系统代理、不需要管理员权限、不需要账号系统；
  服务仅监听 `127.0.0.1`
- **协议支持**：VLESS、VMess（Trojan / Shadowsocks 为后续扩展）

## 架构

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

端口规则：SOCKS = `11888 + 序号`、服务 = `11988 + 序号`，
已避开 v2rayN（10808/10809）、Clash（7890/7891）等常见默认端口。

## 仓库结构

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
├── tests/            pytest 全量测试
└── 分窗VPN开发计划.md  架构与验收标准（本地文档，不入库时见 git 历史）
```

## 从源码运行（开发）

1. 创建虚拟环境并安装依赖（Windows）：

   ```bat
   create_venv.bat
   venv\Scripts\pip install -r requirements.txt
   ```

2. 生成固定扩展签名密钥并注入 manifest（一次即可，私钥留在本地不入库）：

   ```bat
   venv\Scripts\python build\make_extension_keys.py
   ```

3. 启动 Core Service：

   ```bat
   venv\Scripts\python -m agent.main --instance chrome
   ```

   服务按需自动启动 / 空闲自动退出；扩展首次连接时无需手动拉起。

4. 在 Chrome 加载扩展：`chrome://extensions` → 开启「开发者模式」→
   「加载已解压的扩展程序」→ 选择 `extension\chrome`（Edge 同理选 `extension\edge`）。
   注意选择子目录本身，不要选 `extension` 上一级。

5. 点击工具栏「分窗代理」图标：导入节点 → 选中 → 打开连接开关。

## 测试

```bat
venv\Scripts\python -m pytest
```

测试覆盖协议解析、配置生成、存储、订阅导入、服务 HTTP 接口、
Native Host、路径与进程工具等模块。

## 下载便携包

免安装便携包随仓库分发：**`dist/PerWindow-Portable-v0.9.9.zip`**（35.7 MB，含 Xray 内核，
无需 Python 环境）。

完整性校验（SHA-256）：

```
A7E3341253923592B1AE732926AF362ABB05011C20AFAC6075D9515D652EC293
```

快速开始：

1. 解压到任意目录（建议路径不含中文）；
2. 双击 **`分窗代理-启动.cmd`**：自动注册 Native Messaging 宿主
   （当前用户级，免管理员，服务按需自动启动）；
3. 在浏览器加载扩展：Chrome 选 `extension\chrome`，Edge 选 `extension\edge`
   （开发者模式 → 加载已解压的扩展程序，选子目录而非 `extension` 本身）;
4. 点击工具栏「分窗代理」图标：导入节点 → 选中节点 → 打开连接开关。

同一浏览器需要第二个独立出口（如 ChromeGo）时，编辑 `instances.json` 加一行后
重新运行启动脚本，对应扩展目录会自动生成。详细说明、换机迁移与卸载步骤见包内
`README-Portable.md`。

## 便携打包

```bat
venv\Scripts\python build\build_portable.py
```

产物为免安装便携包（`CoreService.exe` + `NativeHost.exe` + Xray + 扩展），
双击包内「分窗代理-启动.cmd」注册宿主即可使用；细节见包内 `README-Portable.md`。

## 安全设计

- 服务与 SOCKS 入口仅监听 `127.0.0.1`，不对局域网开放
- 节点敏感配置（UUID、密码等）经 Windows DPAPI 按当前用户加密
- 日志不记录 UUID / 密码 / 令牌等敏感字段
- 扩展与宿主之间以固定扩展 ID（内置签名公钥）双向校验

## 状态

V1.0 目标范围见仓库中的开发计划文档。当前支持 Chrome / Edge（Chromium），
Firefox 仅预留架构。本项目为私有化工具，不含任何节点资源与订阅服务。
