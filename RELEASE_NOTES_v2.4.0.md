# 林泽 LinZe v2.4.0 — 本机 Agent 交接潜伏期 & AI 对话导入

## 新增功能

### 1. 检测本机状态 & 交接 / 潜伏期（Agent Handover & Shadow Mode）
- 新增 [`muse/handover.py`](muse/handover.py)，首次配置或随时可在「设置 → 交接与导入」点击 **检测本机状态**。
- 自动探测本机是否安装过：**OpenClaw**、**Hermes（爱马仕）**、**OpenCode**、**Claude Code**、**OpenAI Codex**、**Gemini CLI**、**OpenMausBot**。
- **只读结构扫描，零敏感读取**：自动跳过 `.env`、token、secret、password、apikey、credential、`auth`、`id_rsa`、`*.keystore` 等凭证文件，仅统计目录结构、`SKILL.md` 及 `SOUL.md` / `MEMORY.md` / `README.md` 等文档数量。
- **渐进式交接状态机**：`detected`（已发现）→ `shadowing`（潜伏观察中）→ `ready`（就绪待接管）→ `taken_over`（已正式接管），正式接管需二次确认且不会删除旧 Agent 任何文件。

### 2. 导入 AI 对话记录（ChatGPT / Gemini / 豆包）
- 新增 [`muse/importer.py`](muse/importer.py)，支持上传或粘贴：
  - OpenAI ChatGPT 标准导出 `conversations.json`（完整解析 `mapping` 对话树）
  - 通用 JSON 数组（Gemini / 豆包等 `{role, content}` 导出格式）
  - Markdown / 纯文本对话日志
- **先预览，再确认写入**：解析格式、对话数、消息数及样例标题，确认后将原始摘录永久写入「手账笔记（`notes`）」，并可选同步提炼主题至「长期记忆（`memories`，自动去重）」。

### 3. API & 前端
- 新增接口：`GET /api/handover`、`POST /api/handover/scan`、`POST /api/handover/status`、`POST /api/import/preview`、`POST /api/import/commit`。
- 设置弹窗新增 **「🔄 交接与导入」** 标签页。
- 单元测试覆盖：`54/54` 通过（含安全跳过凭证、生命周期、ChatGPT/通用 JSON/Markdown 解析、记忆去重及 HTTP 端点）。

## 验证记录
- 在 macOS mini 本机实测 `/api/handover/scan`：成功识别 6 个已装 Agent（OpenClaw、Hermes、OpenCode、Claude Code、Codex、Gemini CLI），并自动跳过敏感凭证文件。
- 附件 `linze-release.apk` 沿用已签名的 Release APK（`v2.3.0 / versionCode 3`），网页端更新即时生效。
