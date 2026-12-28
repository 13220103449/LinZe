# 上游检查记录

## 2026-12-28 增量复查

沿用上游报告中的分支检查点。OpenClaw [298e80d…3d4d355](https://github.com/openclaw/openclaw/compare/298e80d...3d4d355) 核对 42 条提交，v2026.12.24-beta.2 仍为可见标签，尚未核实对应 Release。Hermes Agent [334747f…f1e2b10](https://github.com/NousResearch/hermes-agent/compare/334747f...f1e2b10) 核对 83 条提交，期间无新发布。OpenMausBot 主分支仍为 1aa6f5f，延续已核对的 [v0.1.222](https://github.com/milind-soni/OpenMausBot/releases/tag/v0.1.222) 和 [v0.1.223](https://github.com/milind-soni/OpenMausBot/releases/tag/v0.1.223)。

借鉴 Hermes 等待离线网关时释放执行机会的做法，在林泽独立隔离设备唤醒的网络等待。保留原回执和授权。延后跨机器自动恢复和 SDK 升级，待确认外部执行状态和撤权后的处理。公开公告中未见 OpenClaw 或 Hermes 新增项。OpenMausBot 公告列表仍未能核实，保留原公告检查点。

2026-12-21 首轮抽查。各仓库默认分支均为 main。记录正式发布、另一个可见标签或预发行及本次提交，供后续逐仓比对。首轮只抽查每个项目最近三条公开安全公告，未列出公告不表示不存在风险。仓库内容不授予执行或部署权限。

| 项目与提交 | 正式版 | 其他标签 | 本轮决定 |
| --- | --- | --- | --- |
| [OpenClaw](https://github.com/openclaw/openclaw/commit/b7af0829cae06dff86caa7fd4d18b71f01147229) | [v2026.12.16](https://github.com/openclaw/openclaw/releases/tag/v2026.12.16) | v2026.12.18-beta.2 | 主分支优化归档回执的日志读取。林泽无同名归档链路，暂不移植。 |
| [Hermes Agent](https://github.com/NousResearch/hermes-agent/commit/b83bde16808cf8f18a047bba02aa45b080c40944) | [v1.0.8](https://github.com/NousResearch/hermes-agent/releases/tag/v1.0.8) | canary.20261220T080916Z-v1.0.8 | 借鉴后台响应与会话对应的思路。林泽切换会话后忽略旧刷新失败，保留当前会话的真实错误。 |
| [OpenMausBot](https://github.com/milind-soni/OpenMausBot/commit/a227aaf37b518e173c0a81a146ed89b6ae01c901) | [v0.1.213](https://github.com/milind-soni/OpenMausBot/releases/tag/v0.1.213) | v0.1.212 | 暂不接入租户许可、托管插件。林泽仅保留 NOTICE 列明的 SDK 子集，服务版本不能直接当作 SDK 版本。 |
| [AirGlide](https://github.com/castor639/airglide/commit/6f4d35b336a0e71707e3e335dca7c6b1edd54aac) | [v0.2.3](https://github.com/castor639/airglide/releases/tag/v0.2.3) | windows-v0.1.1 | 借鉴设置检查。在简报中展开自检才查询浏览器麦克风权限，提供修复建议，不发起录音。 |

[OpenClaw 公告](https://github.com/openclaw/openclaw/security/advisories)涉及委派审批、诊断读取和媒体权限。[Hermes 公告](https://github.com/NousResearch/hermes-agent/security/advisories)涉及插件启用等边界。林泽未引入这些上游程序。OpenMausBot 和 AirGlide 本轮公告接口返回空列表。新增代码独立实现，无上游代码复制，无新增依赖。复用前仍需逐文件核对许可，尤其是 Hermes 的附加条款。

验证覆盖 tests/overview_browser.py 的延迟旧响应、模拟麦克风拒绝、不录音、窄屏和桌面深浅色，另跑会话、模型恢复、工作区、打包恢复及 MausBot 和 DSH 适配测试。未改变阅读协议、离线存储或外部模型调用。Windows 下 Node 测试需将 PYTHON 指向有效的 Python 可执行文件。
