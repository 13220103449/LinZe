# 林泽 v2.3.0 — 正式 Release 签名、SSE 实时推送与自动备份

把最影响日常稳定性的 3 项商用级底座补齐了：

- **① 正式 Release 签名 + 离线自动重连的安卓 App v2.3.0**（附件 `linze-release.apk`）
  - 新增 `android/build_release.sh`，使用独立持久化 Release 签名证书（保存在 `~/.config/linze/linze-release.keystore`，仓库外 `chmod 600`）。
  - 断网/Wi-Fi 波动时**不再踢回配置页**：顶部显示红色「网络已断开，正在自动重连林泽…」提示条，后台每 5 秒探测 `/api/ping` 恢复后无缝重载。
- **② SSE 实时推送替代高频轮询（`GET /api/events`）**
  - `text/event-stream` 长连接推送新消息、待授权卡片、Bot 状态与多会话变化，带 15 秒 `: ping` 心跳保活。
  - 前端 `EventSource` 自动重连，仅在 SSE 断开时启用 15 秒慢兜底轮询。
- **③ 自动每日快照备份 + HTTPS / Tailscale 部署套件**
  - 新增 `muse/backup.py`，后台 `Scheduler` 每天自动做一次 SQLite 一致性 `.zip` 快照备份并自动轮转保留最近 14 份（`linze-auto-*.zip`）。
  - 新增 `deploy/Caddyfile`（自动 HTTPS 反向代理，已关闭 SSE 缓冲 `flush_interval -1`）。
  - 新增 `scripts/setup_tailscale.sh` 私有内网直连检测与引导脚本。

## 验证

- 单元测试：`51/51` 全部通过（含 SSE `text/event-stream` 推送断言、每日备份与轮转断言）
- 安卓包：`linze-release.apk`（`CN=LinZe Personal Agent, O=LinZe, C=CN`，v2.3.0 / `versionCode 3`，`apksigner verify` 通过）
