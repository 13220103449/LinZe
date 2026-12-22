# 林泽 0.33.0a4 · 2026 视觉升级与全平台交互原型

本版本基于 Stitch 2026 设计规范对林泽 Web 客户端进行了整体视觉升级，同时在仓库内落地了跨平台高保真 UI/UX 设计系统与交互原型。

- **2026 无边框色调分层与连续大圆角**：在 `linze/design.html` 中统一浅色（`#f5f5f5` / `#ffffff`）与深色（`#0f0f0f` / `#141414` / `#1c1c1c`）纯中性灰画布，搭配钴蓝（`#1e54e5` / `#326bff`）强调色、悬浮胶囊输入框、圆角用户气泡与移动端高亮底部 Dock。
- **OpenClaw / Grok Bot 风格侧栏与工作面板**：优化「我的 Bot」联系人列表卡片、状态胶囊标签、右侧三栏 `#workPanel`、今日简报 `#overview` 等宽数字统计卡与个人中心 `#personalHub` 抽屉，并修复窄高屏侧栏底部 `#recent` 裁切问题。
- **跨平台高保真设计系统与原型**：新增 `docs/ui-prototype/`，包含 Android 手机端、桌面 Web/客户端、平板三栏、小组件、上游 4 仓库（OpenClaw / Hermes Agent / OpenMausBot / AirGlide）每日追踪视图及完整 `DESIGN_SPEC.md`。

[查看交互原型与设计规范](https://github.com/13220103449/LinZe/tree/v0.33.0a4/docs/ui-prototype)

## 下载与试用

**服务器、macOS 和 Linux 用户**下载 `linze.pyz`，使用 Python 3.10 或更高版本，在新目录运行以下命令：

```sh
python linze.pyz serve --data ./trial-033a4
```

默认启动本地预演，不会调用付费模型。Windows / macOS / Linux 便携包由推送 `main` 后的 GitHub Actions（`Portable clients`）自动构建。

## 升级与回退

现有服务器请先停止派单、核对在途任务并停服，保留原程序、完整数据目录和外部附件。校验下载包与 `SHA256SUMS` 后，在隔离副本试运行确认历史、附件和授权正常再切换。回退时先核对升级后的新记录，再用旧程序和升级前的数据副本恢复。

这是预览版。新版 Android 界面和桌面小组件仅提供源码，尚未在真机完成 ADB 验收，本次不提供新 APK。
