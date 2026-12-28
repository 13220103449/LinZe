<p align="center">
  <img src="docs/banner.svg" alt="林泽 LinZe Banner" width="100%" />
</p>

<p align="center">
  <a href="https://github.com/13220103449/LinZe/releases/latest"><img src="https://img.shields.io/badge/Release-v3.16.0-2563EB?style=for-the-badge" alt="Release v3.16.0"/></a>
  <img src="https://img.shields.io/badge/Python-3.10%2B%20零第三方依赖-10B981?style=for-the-badge&logo=python&logoColor=white" alt="Python Zero Deps"/>
  <img src="https://img.shields.io/badge/Android-纯原生%2097KB%20零%20WebView-0EA5E9?style=for-the-badge&logo=android&logoColor=white" alt="Native Android"/>
  <img src="https://img.shields.io/badge/Tests-181%2F181%20Passing-16A34A?style=for-the-badge" alt="Tests Passing"/>
</p>

<p align="center">
  <a href="#界面预览">界面预览</a> ·
  <a href="#核心架构">核心架构</a> ·
  <a href="#亮点功能">亮点功能</a> ·
  <a href="#风险分级自主审批">自主审批</a> ·
  <a href="#快速开始">快速开始</a> ·
  <a href="#下载客户端">下载客户端</a>
</p>

---

**林泽（LinZe）** 是一套 **本地优先、零第三方依赖** 的私人 AI 助手与多 Bot 协作中枢。

只需把核心服务跑在一台 **Mac mini / 电脑 / 服务器** 上，你的 **安卓手机、平板、网页、Windows 客户端** 就可以随时直连同一份记忆、技能、保险箱和 Bot 团队——同时支持 **接管本机已有 Agent（OpenClaw / Hermes / OpenCode 等）**、**导入 ChatGPT 对话压缩包**、**多 Bot 群聊协作** 与 **风险分级自主审批**。

> **设计信条**：规则是实现目标的工具，而不是束缚。**小事自主放行，大事主动建议，风险操作先确认，安全红线绝不突破。**

---

## 界面预览

<p align="center">
  <img src="docs/screenshots/android-showcase.png" alt="林泽纯原生安卓客户端真机实拍（早期 v3.3.0 UI 截图）" width="100%" />
</p>

<p align="center"><sub>早期真机实拍（MI PAD 4 / Android 8.1，v3.3.0 UI 预览）：完全自绘抗锯齿矢量图标 + 圆角底部抽屉，<b>零 WebView · 零老式弹窗 · 最新 v3.16.0 安装包仅 97 KB</b></sub></p>

| 实时对话 | 功能中心 | 圆角抽屉交互 | 实时语音通话 |
| :---: | :---: | :---: | :---: |
| 紧凑右对齐气泡、`+` 图片/拍照/文件附件、暗色代码块、一键 MiniMax 朗读 | 2×2 柔和矢量卡片直达机器人、群聊、记忆库、保险箱与审批设置 | 全面替代旧式白方框弹窗，支持创建/查看/派单/复制/删除真 CRUD | 硬件加速声波光球、语音识别开启指引、不强跳系统设置、随时打字回复 |

---

## 核心架构

```mermaid
flowchart LR
    subgraph Clients["多端随时接入"]
        A["纯原生安卓 App<br/>(97 KB · 零 WebView)"]
        W["网页端<br/>(自适应手机/桌面)"]
        Win["Windows 客户端<br/>(桌面启动器)"]
        CLI["终端 CLI"]
    end

    subgraph Net["安全连接"]
        CF["Cloudflare Tunnel / HTTPS"]
        TS["局域网 / Tailscale"]
    end

    subgraph Core["Mac mini / 主机 · 林泽核心（纯 Python 标准库）"]
        SRV["REST API + SSE 实时流<br/>登录鉴权 / 访问令牌"]
        AG["主管 Agent（林泽）<br/>滚动摘要 + 0 Token 规则"]
        AP["风险分级自主审批<br/>strict / smart / full_auto"]
        HO["跨 Agent 交接 & 导入<br/>OpenClaw / Hermes / ChatGPT"]
        BOT["员工 Bot 团队 & 多 Bot 群聊"]
        DB["SQLite 记忆 / 生活 / 资产<br/>+ 加密保险箱 vault.key"]
        POOL["多厂商模型池<br/>strong / fast / free 智能分工"]
    end

    A & W & Win --> CF & TS --> SRV
    CLI --> AG
    SRV --> AG
    AG --> AP & HO & BOT & DB & POOL
```

---

## 亮点功能

### 1. 主管-员工多 Bot 协作 + 多 Bot 群聊
- **唯一主管对接**：你只需跟「林泽」说话，专业事务自动通过 `delegate_to_bot` 派单给对应员工 Bot（如 `星巴克`、`网站管理员`、`桌面控制`），也可 `@Bot名 任务` 快捷直派。
- **多 Bot 群聊**：把多个专职 Bot 拉进同一个群聊讨论方案，支持自主 `[INVITE: ...]` 拉人入群或 `[LEAVE: ...]` 离群。
- **隔离与隐私**：员工 Bot 独立执行、执行期强校验 `allowed_tools` 白名单并禁止调用主管工具、**`🔒 私密模式` 硬锁本机回环地址（`127.0.0.1` / `localhost` / `::1`，绝不回落云端）**，并支持 `muse-team.md` 团队包导入/导出。
- **持久化后台任务队列（`muse/jobs.py`）**：耗时任务可通过 `dispatch_bot_async` / `POST /api/jobs/enqueue` 异步入队，在独立后台线程执行（**不阻塞主聊天锁**），支持**服务重启自动中断恢复、取消、重试**，完成后自动把结果推送回原会话。

### 2. 跨 Agent 交接 & 记忆快速导入
- **自动探测本机已有 Agent**：支持 `OpenClaw`、`Hermes (爱马仕)`、`OpenCode`、`Claude Code`、`OpenAI Codex`、`Gemini CLI`。
- **只读脱敏摘要 + 自动分配**：优先公平扫描 `workspace/`、`workspace/agents/`、`skills/`、`memory/` 等核心目录（自动跳过 `.secret` / `.secrets` / `openclaw.json` / `.email_creds` / `PASSWORDS.md` / `.env` 等凭据），提取技能与记忆摘要后，**自动匹配并分配给最合适的现有 Bot**（或新建 Bot）。
- **ChatGPT 等问答历史导入**：直接上传导出的 `.zip` 压缩包（内存安全解析，120 MB 保护），快速沉淀长期记忆并自动归类分配。
- **主目录全局只读**：林泽和员工 Bot 可只读访问 `~/` 下非敏感目录（如 `~/.openclaw/workspace/agents/starbucks/`、`~/.openclaw/skills/`），**真正读得到文件、交接得起来**；写/删操作仍严格限定在工作区内。

### 3. 风险分级自主审批
不再动不动弹框卡死等你点「允许」，同时死守安全底线（每次自动放行均留痕记录最近 100 条，可在手机 `设置 → 自主审批策略` 随时切换与审计）：

| 模式 | 自动放行（留痕审计） | 必须人工点「允许」 |
| :--- | :--- | :--- |
| **`strict` 严格模式** | 无（新库默认安全值） | 全部敏感操作 |
| **`smart` 智能自主（推荐）** | 只读 Shell 命令及安全管道（`ls`/`cat`/`grep`/`git status` 等）、只读截屏、工作区 `.md/.txt/.csv` 等小文档覆盖（**覆盖前自动备份到 `.auto_backups/`**） | 删除文件、发布站点、桌面键鼠操控、复合/重定向/变更/安装命令、任何涉及敏感凭据的操作 |
| **`full_auto` 全权托管** | 低风险 + 常规非破坏性操作、桌面操控 | **硬红线永久拦截**：`delete_file`、`publish_site`、`rm -rf`、`sudo`、`dd`、`mkfs`、`chmod 777`、`launchctl` 卸载、`git push --force`、敏感凭据访问 |

### 4. 多厂商模型池 & 省 Token 机制
- **按任务智能分工**：自己填入厂商名称、Base URL、API Key 和模型列表（出新模型直接点 `+`），自动识别模型档位，把 `strong` / `fast` / `free` 模型分别派给合适的活，而不是死板等 A 用完才切 B。
- **4 层自动省 Token**：
  1. **0 Token 本地意图直回**（问时间、快速记事/查记忆、今日简报、5 分钟下一步）
  2. **滑动窗口**（默认只带最近 40 条原文进上下文）
  3. **后台滚动摘要**（超出阈值自动用便宜小模型压成 ≤400 字摘要）
  4. **长期记忆剥离**（重要事实独立存 SQLite，不随对话滚动丢失）

### 5. 安全保险箱 & 多重登录保护
- **加密保险箱（Vault）**：账号、密码、API Key 单独通过 Encrypt-then-MAC 加密存储（`data/vault.key`，`chmod 600`），**绝不进入聊天记录或发给大模型**。网页和安卓 App `+` 菜单均支持一键加密存入。
- **安全登录**：`scrypt` 密码哈希 + HttpOnly Cookie 会话 + `access_token`（UTF-8 安全常量时间比较），防爆破限流。

### 6. 分布式智能节点网络（反向连接 · v3.15.0）
- **无需公网 IP / 无需开放端口**：内置 `NodeGateway`（`/api/gateway/register|heartbeat|poll|progress|result`）与轻量 `Worker`（`python3 -m muse worker`），NAT、家用宽带及 `169.254.x.x` 云容器均可主动出站接入。
- **一键创建 + 跨平台安装脚本**：网页端「+ 添加节点」默认只需填写节点名，自动生成准确部署话术并附 `scripts/install_node.sh`（macOS/Linux）与 `scripts/install_node.ps1`（Windows）；支持同 `device_id` 断线恢复与独立 SHA-256 哈希节点凭据轮换/撤销。
- **智能两阶段调度 + 分布式任务生命周期**：拆分连接方式、物理地区、出口地区、角色、实时资源与已验证能力；含 13 状态生命周期、`idempotency_key`、租约超时回收与 `side_effect=1` 转 `uncertain`（禁止盲重试）；支持多节点并行搜索按 URL 去重聚合。长期需求追踪见 [docs/distributed-nodes-roadmap.md](docs/distributed-nodes-roadmap.md)。

### 7. 语音通话、站点部署、生活与桌面自动化
- **语音合成与实时通话**：支持 **MiniMax 官方语音（`mmx` / `speech-2.8-hd`）**、自定义 HTTP TTS 接口；安卓端提供声波光球通话页与系统语音识别指引。
- **本地/远程站点**：一键生成 `/sites/<slug>/` 静态网页，覆盖自动备份与历史回滚，可选 SSH 发布至 Linux 服务器（强制审批）。
- **生活数据与手账**：运动、睡眠、开销、体重全存本地 SQLite，支持微信/支付宝账单 CSV 导入与每日自动快照备份。
- **macOS 双层桌面控制**：仅支持 macOS，优先 AppleScript/快捷键/剪贴板（省 Token），需要时才走截图视觉识别。

---

## 快速开始

### 1. 启动主机服务（Mac / Linux）

```bash
git clone https://github.com/13220103449/LinZe.git
cd LinZe
python3 -m muse serve --port 8765
```

打开 **http://127.0.0.1:8765/** 即可使用（首次进入可设置登录账号密码，或在 `config.json` 中配置 `server.access_token`）。

### 2. 下载客户端

| 端 | 获取方式 | 说明 |
| :--- | :--- | :--- |
| **Android（推荐）** | [下载 `linze-native-v3.14.0.apk`](https://github.com/13220103449/LinZe/releases/latest) | **纯原生 Java（零 WebView，89 KB）**，正式签名，同步 `v3.14.0` 版本号与更新检测，支持 Harness² 递归优化、原生 `clarify` 卡片、MCP 工具管理与「始终允许」审批规则 |
| **网页端** | 浏览器直开主机地址或你的 Tunnel 域名 | 自适应手机与桌面，无需安装 |
| **Windows** | 查看 `windows/` 目录或对应 Release | 基于 Edge/Chrome 的轻量桌面网页应用启动器（非独立原生 Win32 GUI） |
| **终端 CLI** | `python3 -m muse chat` | 纯命令行交互 |

### 3. 本地构建纯原生安卓 APK

```bash
cd android-native
./build_release.sh
# 产物：android-native/dist/linze-native-v3.14.0.apk
```

### 4. 运行测试

```bash
python3 -W ignore -m unittest discover -s tests -t .
# 当前状态：137/137 全部通过（默认 TMPDIR 与 TMPDIR=/tmp 双环境均通过）
```

---

## 项目结构

```text
LinZe/
├── muse/                 # 核心后端（纯 Python 标准库）
│   ├── agent.py          # 主管循环、员工 Bot 隔离执行、滚动摘要、收尾总结
│   ├── approval.py       # 风险分级自主审批引擎（strict / smart / full_auto）
│   ├── handover.py       # 跨 Agent 只读脱敏探测、公平扫描、摘要与自动分配
│   ├── importer.py       # ChatGPT 等平台导出包（.zip）内存导入
│   ├── tools.py          # 全局非敏感只读 + 工作区写删 + 交接/站点/技能工具
│   ├── router.py         # 0 Token 意图规则与按需工具唤醒
│   ├── groups.py         # 多 Bot 群聊（自主拉人/退群）
│   ├── llm_pool.py       # 多厂商模型池与自动档位识别
│   ├── auth.py / vault.py# scrypt 登录鉴权与 Encrypt-then-MAC 加密保险箱
│   ├── computer.py       # macOS 双层智能桌面控制
│   ├── server.py         # HTTP REST + SSE 服务与版本检测（已精简至 1,220 行）
│   ├── routes_ops.py     # 任务队列 / 审批 / 交接 / A2A / 保险箱路由模块
│   ├── routes_content.py # 笔记 / 动态 / 资产 / 机会 / 节点 / 进化 / 模型池路由模块
│   ├── redact.py         # 敏感 URL / Token / 私钥脱敏（源自 OpenClaw）
│   ├── tool_repair.py    # 工具调用 JSON 修复、参数类型矫正与纯文本恢复（Hermes + OpenClaw）
│   ├── search.py         # 中文 U+200B 分词 SQLite FTS5 全文搜索（源自 OpenMausBot）
│   ├── mcp_client.py     # 零依赖 MCP 客户端（stdio + Streamable HTTP/SSE）
│   ├── clarify.py        # 结构化 clarify 提问拍板卡片后端（源自 Hermes）
│   ├── harness2.py       # 递归优化引擎（移植自 Google Research Harness²，Apache-2.0）
│   └── ui.html           # 响应式网页前端
├── android-native/       # 100% 纯原生安卓客户端（零 WebView）
│   └── src/com/muse/agent/
│       ├── MainActivity.java   # 对话气泡、+ 附件上传、功能中心、自主审批抽屉
│       ├── CallActivity.java   # 声波光球通话页与语音识别引导
│       ├── LoginActivity.java  # 账号密码 / 令牌登录（含显隐与一键粘贴）
│       ├── IconView.java       # 自绘抗锯齿矢量图标引擎
│       ├── Sheet.java          # 现代圆角底部抽屉组件
│       └── OrbView.java        # 硬件加速动态光球
├── windows/              # Windows 桌面客户端
├── tests/                # 117 项单元测试（含渗透回归/Harness²/MCP/clarify/审批/安全）
└── docs/                 # Banner 与真机截图资源
```

---

## 版本演进

| 版本 | 核心更新 |
| :--- | :--- |
| **`v3.16.0`** | **路线图 R03/R18/R19/R20/R21 全量落地 + 修复安卓检测更新版本对比 Bug**：① **纯标准库 RFC 6455 WS/WSS 反向长连接（自动回退 HTTPS 长轮询）** `muse/ws_gateway.py`；② **Memory v2** `muse/memory_v2.py`（时序版本化、作用域隔离、`memory_edges` 图邻居、四路 RRF 混合召回）与架构评估文档 `docs/memory-architecture-eval.md`；③ **深度交接增量同步与一键回滚** `muse/handover_sync.py`；④ **多 Gateway 高可用、主控租约 epoch 栅栏与闲置算力调度** `muse/mesh_ha.py`；⑤ **纯原生安卓 `linze-native-v3.16.0.apk`**（97 KB，新增 `NodePairActivity` 深度链接配对、`NodeWorkerService` 电量感知后台保活、修复 `checkUpdateSheet()` 动态读取 `versionName` 并独立对比）；⑥ `/api/version` 新增 `?client_ver=` 客户端版本对比支持；⑦ `scripts/install_node.ps1` 支持 `-InstallTask` 计划任务 |
| **`v3.15.0`** | **分布式智能节点网络 P0 核心架构（`muse/node_mesh.py` + `muse/worker.py`）**：拆分连接方式/物理地区/出口地区/硬件资源/已验证能力；原生反向长轮询网关（无需公网 IP / 无需开放端口）；一次性邀请码支持同 `device_id` 断线恢复与独立凭据轮换；两阶段动态权重调度器与 13 状态分布式任务生命周期（含 `side_effect=1` 转 `uncertain`）；多节点并行搜索按 URL 去重聚合；跨平台安装脚本 `install_node.sh`/`.ps1` |
| **`v3.14.0`** | **跟进三大上游最新更新（OpenMausBot `v0.1.218–v0.1.221` / OpenClaw `v2026.12.21` / Hermes `2026-12-27`）**：① **Mac 防休眠守护 `muse/keepawake.py`**（后台任务执行期间自动拉起 `caffeinate -i -w`，最后一项结束后 60s 自动释放，可关）；② **暂停 Bot 任务保活等待恢复**（`bot_task` 目标 Bot 暂停时保持 `queued` 等待唤醒，不再丢失失败）；③ **一键全部暂停 / 全部唤醒 Bot**（`/api/bots/pause_all`、`/api/bots/resume_all` 及后台任务弹窗按钮）；④ **每会话独立压缩锁 + 边界防越界**（并行压缩不同会话互不阻塞，空结果绝不覆写旧摘要）；⑤ **版本号单一来源 `__version__` + 旧标签页更新感知横幅**（SSE 携带 `version`，服务更新后顶部提示一键刷新）；⑥ **Web 发送键在途变身 `⏹` 打断按钮**（直连 `/api/chat/preempt`）与异常参数脱敏；⑦ 同步构建正式签名纯原生安卓 **`linze-native-v3.14.0.apk`**（89 KB，`versionCode=20`） |
| **`v3.13.0`** | **融合 `MiniMax-AI/minimax-code`（v0.8.5，MIT）7 项纯标准库模块 + 多行 YAML 技能描述解析修复**：① **Shell 子进程环境变量两层剥离 + 可恢复回收站 `rm` shim**（`muse/shell_env.py`，fail-closed）；② **单轮正文与思考复读熔断**（`muse/loop_guard.py`，支持中文标点与 emoji）；③ **展示层 / SQLite / SSE 内联二进制与 ANSI 剥离**（`muse/display_sanitize.py`，深拷贝不改原对象）；④ **按工具维度上下文占用统计**（`muse/tool_context.py`）；⑤ **在途生成抢占重发**（`muse/llm_preempt.py`）；⑥ **同步命令 Hooks 与 `systemMessage` 上下文隔离**（`muse/hooks.py` + 干净 Markdown 导出）；⑦ **轻量问答模式（`/light`）+ MCP 按需检索加载（`search_mcp_tools`）**；Web 新增「🪝 Hook 与模式」设置页与 MCP 按需策略开关 |
| **`v3.12.0`** | **第三方渗透审计全量修复（12 项高/中危漏洞 + 本机实例加固）**：① **`create_site` 强制审批 + `/sites/<slug>/` 启用 `CSP sandbox` 隔离不透明源（阻断同源 Stored XSS 调 API）**；② **`smart` / `full_auto` Shell 防绕过加固**（封堵 `&`、通配符 `*?[]`、`$IFS`、`$()`、`/bin/rm`、`find -delete`、`dd`、主目录递归 `grep` 及 `~/.zshrc` 覆写）；③ **登录与 OTP 爆破彻底封死**（按账号/全局独立限流抗伪造 `X-Forwarded-For`、非回环 peer 忽略转发头、OTP 错误 5 次立即作废、`/api/auth/setup` 覆写需旧密码、会话令牌仅存 `SHA-256` 哈希、未登录 `/api/auth/status` 隐藏用户名与邮箱）；④ **密钥去向加固**（`read_file` 增封 `.npmrc`/`.codex/auth.json`/`.config/gh/hosts.yml`/`.git-credentials`/`.docker`/history 等；改接口 host 自动清空旧 API Key；`redact_secrets` 与交接脱敏覆盖 `Bearer`/`oc_sk_`/`gho_`/JWT；MCP `stdio` 改用最小白名单环境变量不泄露 `MUSE_API_KEY`）；⑤ **功能与健壮性修复**（审批后同步更新 `awaiting_approval` 后台任务状态、记账 CSV 跳过 `不计收支`/`已退款`/`交易关闭`、异常输入统一返回 `400` JSON、`muse.db`/快照强制 `0600`、启动日志不再打印明文 token） |
| **`v3.11.0`** | **集成 Google Research [Harness²](https://github.com/google-research/harness2) 递归优化引擎（`muse/harness2.py`，Apache-2.0 架构移植，零第三方依赖）**：① 组件树建模（`persona.md` / `guardrails.md` / `tool_guidance.md` / `skills/` / `scripts/` / `sub_agents/`），支持路径越界拦截、密钥与泄漏检测、Python 语法编译校验与技能 `autotrigger()`；② 任务级 **Propose–Probe–Compose** 递归（同时支持 `parallel` 并行探索与 `sequential` 串行精修，`k=1..3`），严格核算 **`R=4k / P=3k` 预算账本**并执行确定性匿名盲选；③ 分领域持久化 **Experience Library**（`INDEX.md` + 完整组件树 + `EXPERIENCE.md` 证据门禁），支持**一键备份并同步至林泽线上 `skills/` 与 `evolve.lessons`**；④ 注册对话工具 `run_harness2`、REST `/api/harness2*`、Web「🧬 Harness² 递归」设置页与安卓纯原生「Harness² 递归优化」抽屉 |
| **`v3.10.0`** | **新增 MCP 工具协议接入 + 结构化 `clarify` 提问卡片（零第三方依赖）**：① `muse/mcp_client.py` 支持本地 `stdio` 与远程 Streamable HTTP（含 SSE 解析与 `Mcp-Session-Id`），动态注册 `mcp__<server>__<tool>` 进 `Toolbox`，密钥/URL 全脱敏且默认走审批门禁（可通过 `always_allow` 记忆）；Web 新增「🔌 MCP 工具」设置页、安卓新增「MCP 工具服务」抽屉；② `muse/clarify.py` 参考 Hermes `clarify_tool.py` 实现 1–5 题单选/多选/开放输入卡片（推荐项自动置顶并剥离展示后缀），Web 与安卓纯原生均渲染内联可点击卡片，提交后林泽自动延续任务（SSE 实时推送） |
| **`v3.9.0`** | **通读三大上游源码深度移植（零第三方依赖）**：① **工具调用修复与参数矫正** `muse/tool_repair.py`（Hermes `arg_coercion.py` + OpenClaw `tool-call-repair/`），兼容尾逗号/代码块/字符串数字布尔数组/纯文本 `[tool:...]` 与 `<function=...>` 恢复；② **模型健康隔离与 `Retry-After` 退避**（Hermes `auxiliary_health.py` + `auxiliary_rate_limit_backoff.py` + OpenClaw `retry`），瞬态错误隔离 60s、鉴权失效隔离 30m 并自动绕行健康备用模型；③ **多 Bot 群聊防循环守卫 `BotLoopGuard`**（Hermes `bot_loop_guard.py`），限流/去重/跳数封顶/鉴权熔断；④ **中文 FTS5 全文检索** `muse/search.py`（OpenMausBot `cjk-search.ts`），U+200B 字边界 + 停用词清洗 + 二元词组排序，实测直搜「星巴克」命中真实记录；⑤ **敏感 URL 与密钥脱敏** `muse/redact.py`（OpenClaw `redact-sensitive-url.ts`）；⑥ **有界可撤销「始终允许」规则**（OpenMausBot `always-allow.ts`，上限 200 条、硬红线永不放行），Web 与安卓双端上线；⑦ **上下文预算仪表 `/api/context/budget` + 确定性摘要兜底**（OpenMausBot `context-budget.ts` + `compaction-summary.ts`）；⑧ **活跃提醒防重预览 + 安全 SQLite 整理 `/api/storage/maintain`**（Hermes `session_retention.py`） |
| **`v3.8.0`** | **参考三大上游仓库（OpenMausBot `v0.1.217` / Hermes Agent `v1.1.1` / OpenClaw `v2026.12.20`）迭代升级**：结构化 `LLMError.code` 错误码分类与中文恢复引导；`client_msg_id` 消息幂等去重（弱网重发不重复扣费）；SQLite 性能索引 + `Store.close()` 句柄释放；技能目录 `(name, mtime_ns, size)` 缓存与 `load_skill` 单次落盘计数；压缩归档 180s 冷却防抖；后台任务 **Steer 补充指令**与 `needs_review` 重试；主动机会提示 `/api/opportunities` 与限流日志 `_log_once`；拆分 `muse/routes_content.py`（`server.py` 再瘦身 **207 行**至 1,220 行）；Web 端新增后台任务弹窗、一键压缩归档、引用段落间距与粘贴 URL 自动转 Markdown 链接；安卓纯原生 `v3.8.0`（81 KB）同步上线幂等、错误引导、`待审批`/`待质检`徽章与排队任务 Steer 补充指令 |
| **`v3.7.0`** | **第二轮审计全项加固**：`allow_tools=False` 强制拦截（修复主动陪伴越权调工具）、`/compact` 精准作用于当前会话并保留长消息首尾（防丢截止日期）、记忆同主体覆盖（甲店→乙店）、提醒异常保留重试不丢发、主管质检门禁与任务 `awaiting_approval` / `needs_review` 状态、重启不再盲目重跑防重复写入、修复 `TMPDIR=/tmp` 扫描路径 Bug（87/87 双环境全过）、新增轻量 **A2A 任务交付验收协议**（`muse/a2a.py`） |
| **`v3.6.0`** | **多会话独立压缩归档（`/compact` + 单条超长历史折叠）**、拆分 `muse/routes_ops.py` 路由模块（`server.py` 精简 ~130 行）、安卓纯原生 5×2 功能中心新增 **「后台任务」**（查看/取消/重试）与 **「跨 Agent 交接」**（扫描/异步入队）抽屉及「压缩归档当前会话」按钮 |
| **`v3.5.0`** | **持久化后台任务队列**（`muse/jobs.py`）：SQLite 落盘、非阻塞异步派单、崩溃/重启自动恢复、取消/重试、完成通知回会话；新增 `dispatch_bot_async` / `list_jobs` 与 `/api/jobs*` REST 接口 |
| **`v3.4.0`** | **安全审计 5 项修复**：员工 Bot 工具白名单执行期强校验、私密模式硬锁回环地址、收紧 Shell 只读白名单、修复无 token 时密码鉴权失效并新增 CSRF 防护、未配模型时 0 Token 本地回复 |
| **`v3.3.0`** | 风险分级自主审批引擎、开启 Shell 安全受控执行、安卓自主审批策略与留痕抽屉；**修复**交接扫描漏扫技能、员工 Bot 达步数上限无收尾总结、补充 `scan_local_agents` / `handover_agent` 对话工具 |
| **`v3.2.0`** | 安卓原生 UI 全面重构（自绘矢量图标 + 圆角底部抽屉 + 紧凑右对齐气泡）、`+` 图片/拍照/文件附件上传、修复通话自动跳系统应用信息、主目录全局非敏感只读权限 |
| **`v3.1.0`** | 功能中心全量真交互 CRUD、Android 11+ 语音引擎 `<queries>` 声明与开启指引、修复服务端非 ASCII 令牌 502 错误 |
| **`v3.0.0`** | 100% 纯原生 Java 安卓客户端重构（45 KB，彻底移除 WebView） |
| **`v2.4–2.6`** | 跨 Agent 交接、ChatGPT `.zip` 导入、多 Bot 群聊、scrypt 登录页、加密保险箱、多厂商模型池、MiniMax 官方语音、macOS 双层桌面控制、Windows 客户端 |

---

## 安全与隐私说明

- `config.json`、`data/`、`*.keystore`、令牌与私钥均在 `.gitignore` 中排除，**绝不入库**。
- 跨 Agent 交接与全局只读均自动拦截 `.ssh` / `.gnupg` / `.aws` / `.kube` / `.secret` / `.secrets` / `.config/linze` / `.email_creds` / `PASSWORDS.md` / `openclaw.json` / `config.json` / `vault.key` / `github_token` / `.env` / `*.pem` / `*.key`。
- **诚实边界说明**：Shell 自动放行白名单仅做低风险便利筛查，**不是操作系统级沙箱**；对高敏感主机建议切到 `strict` 模式。Windows 客户端当前为 Edge/Chrome 网页应用启动器；桌面操控仅支持 macOS。
