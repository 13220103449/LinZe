# 林泽 LinZe v2.6.0 — 智能桌面操控、本地 GPT-SoVITS 专属声音、多 Bot 群聊 & 双端客户端

## 相比 v2.5.0 的主要新增

### 1. 智能双层桌面操控（`muse/computer.py`）
- **方案 1（优先，省 Token）**：macOS `AppleScript` 打开/切换 App + 快捷键 + 剪贴板 `pbcopy` / `cmd+v`（完美支持中文与表情）+ 可选回车发送。
- **方案 2（自动兜底）**：无法通过快捷键完成时，自动 `screencapture` 截屏并交给视觉模型识图定位点击（需 `cliclick` 与 Vision 模型）。
- 所有桌面操控工具（`desktop_smart_action`、`desktop_app_action`、`desktop_screenshot`）均强制 **`sensitive=True`**，执行前必须点「授权确认」卡片。

### 2. 专属声音支持本地 GPT-SoVITS v2Pro + 远程兜底（`muse/server.py`）
- 支持自定义 HTTP TTS 接口（`Authorization: Bearer ...`）、GPT-SoVITS `ref_audio_path` / `prompt_text` / `prompt_lang` 参数。
- 支持 **本地优先 + 远程兜底 + 内容哈希缓存**（`data/tts_cache/`），并保护密钥不暴露给前端。

### 3. 多 Bot 群聊（`muse/groups.py`）
- 左侧栏新增 **「群聊」** 分区，支持多 Bot 同群讨论、随时增减成员（`成员` 按钮）。
- Bot 发现需要同事或拉错群时，支持 **自动拉人（`[INVITE: 名称 | 原因]`）与自动退群（`[LEAVE: 原因]`）**，兼容中英文全角/半角标点。

### 4. 交接与导入全面升级（`muse/handover.py`、`muse/importer.py`）
- **直接上传 ChatGPT `.zip` 压缩包**，内存安全解压（不落盘、120MB 上限），修复此前 25 条截断问题（支持最多 200 条）。
- **只读交接摘要 & 自动脱敏**：读取 `SKILL.md` / `SOUL.md` / `MEMORY.md` / `README.md` 写入手账笔记与长期记忆，敏感文件名和正文密钥自动过滤/打码。
- **自动分配给 Bot**：交接或导入时自动匹配现有最合适的 Bot，否则自动创建专属 Bot。

### 5. 多厂商模型池自动识别档位 & 自主裁量准则
- `muse/llm_pool.py` 新增 **`✨ 自动识别档位`**（默认），自动判断 `strong` / `fast` / `free` 分工。
- `muse/persona.md` 整合「十一、决策与自主裁量准则（目标优先、规则弹性）」。

### 6. 全量代码审计与 Bug 修复（commit `d299f05`）
- 修复 Cookie 登录模式下 `/api/tts` 与语音通话 `401`（补全 `credentials: 'same-origin'`）。
- 新增 `_qint()` 防御非法查询参数 `500`，`_body()` 增加 160MB 上限与编码校验。
- 自动快照纳入 `vault.key` 并设压缩包权限 `0o600`。
- 修复群聊异常卡死提示、主聊天报错气泡重复、安全输入框复制反馈。

## 附件说明
- **`linze-v2.6.0-release.apk`**：正式 Release 签名安卓客户端（`versionCode 4` / `versionName 2.6.0`），支持离线提示与自动重连。
- **`linze-windows-v2.6.0.zip`**：Windows 桌面客户端包（Edge/Chrome 独立 `--app=` 窗口启动器直连 `https://linze.dhmip.cn` + 完整零依赖本地服务端源码；说明：本机为 macOS，故打包为即开即用 `.zip` 而非编译 `.exe`）。

## 验证记录
- `py_compile -W error::SyntaxWarning`、`node --check` 前端 JS 检查均通过。
- 单元测试：**`64/64` 通过**。
