# 上游检查记录

## 2026-12-26 第二轮 · 默认分支均为 main

| 仓库 | 已核对范围 | 正式版与预发行、标签 | 决定 |
| --- | --- | --- | --- |
| OpenClaw | [27 条](https://github.com/openclaw/openclaw/compare/f9cef3592e2895c40fb424f7dbad741107014e04...19e05eb3a4fde0270ff390570d50eafa6abc2428) | v2026.12.21、v2026.12.24-beta.1 | 延后长会话保存并发设计，现有历史按页读取。 |
| Hermes | [30 条](https://github.com/NousResearch/hermes-agent/compare/c36f9ca47c75c64834ac01e21df42609f42c6b3f...b0e6904a8d70ba3f4d2bb716ea09ab720d3ceade) | v1.1.1、canary.20261225T064627Z-v1.1.1 | 借鉴[前台会话归属](https://github.com/NousResearch/hermes-agent/commit/877d5cb372fc96264ed99252df1dfc2eda907b65)，独立修复旧分区网络及解码错误污染当前会话。 |
| OpenMausBot | [306 条](https://github.com/milind-soni/OpenMausBot/compare/091145dc483def13b2cdf50e6ad4716c596f2760...0016b379b1494f96bce9a792c53a3508fedf8120) | v0.1.219，SDK 预发行 mausbot-sdk-v0.2.0-rc.3 | SDK 入口增加 Retry-After 等处理。保留 NOTICE 指定子集，先验证重试幂等与预算。 |
| AirGlide | [1 条](https://github.com/castor639/airglide/compare/6f4d35b336a0e71707e3e335dca7c6b1edd54aac...bcf369ae420cce96260c71ec3f9ee6dd64bc7592) | v0.2.3、windows-v0.1.1，未见预发行 | 仅 README 更新，跳过。 |

四仓根许可文件与上述起点哈希一致。按更新时间倒序查询公开公告，OpenClaw 和 Hermes 可见最新分别为 11 月 19 日和 12 月 16 日，另两仓为空。仅核对近期公开记录，未覆盖全部旧公告与历史标签，保留此前完整基线。没有导入上游代码或新增依赖。

本次适用于 main 的 linze 网页，基于 c513d84 延续开发。v3.10.0 标签指向 v2 分支的 muse 客户端，不能假定此修复已覆盖它。


## 2026-12-26 增量复查

以下是本轮已核对的默认分支范围。由于公开安全公告覆盖尚未补全，这些终点只记录已检查范围，暂不提升为完整检查点。

| 项目 | 默认分支区间 | 发布和标签要点 | 决定 |
| --- | --- | --- | --- |
| OpenClaw | [b23ce7d 至 f9cef35，2,201 条提交](https://github.com/openclaw/openclaw/compare/b23ce7d...f9cef3592e2895c40fb424f7dbad741107014e04) | 正式版 v2026.12.17、v2026.12.18、v2026.12.19、v2026.12.20、v2026.12.21，另有旧线 v2026.11.34。预发布包括 v2026.12.18-beta.3、v2026.12.21-beta.1 至 beta.3 和 [v2026.12.24-beta.1](https://github.com/openclaw/openclaw/releases/tag/v2026.12.24-beta.1)。 | 采纳执行中复核派单授权的做法，本地实现。 |
| Hermes Agent | [53720f7 至 c36f9ca，2,629 条提交](https://github.com/NousResearch/hermes-agent/compare/53720f7...c36f9ca47c75c64834ac01e21df42609f42c6b3f) | 正式版 [v1.1.0](https://github.com/NousResearch/hermes-agent/releases/tag/v1.1.0) 和 [v1.1.1](https://github.com/NousResearch/hermes-agent/releases/tag/v1.1.1)，核对同时期 canary 和 RC 标签。 | 延后并行委派的完整交付回执，先定义部分完成、迟到结果与预算归属。 |
| OpenMausBot | [a227aaf 至 091145d，486 条提交](https://github.com/milind-soni/OpenMausBot/compare/a227aaf...091145dc483def13b2cdf50e6ad4716c596f2760) | 发布与标签可见 v0.1.215、v0.1.216、v0.1.217 和 [v0.1.218](https://github.com/milind-soni/OpenMausBot/releases/tag/v0.1.218)。两份清单均未看到 v0.1.214。 | 延后移动端交接恢复，先覆盖重连、重复回执和授权撤销。服务发布编号不用于升级 SDK。 |

跳过直接升级上游预发布包与导入整套工具运行时。回响集成、离线补同步协议和数据结构维持原样。

2026-12-21 首轮抽查。各仓库默认分支均为 main。记录正式发布、另一个可见标签或预发行及本次提交，供后续逐仓比对。首轮只抽查每个项目最近三条公开安全公告，未列出公告不表示不存在风险。仓库内容不授予执行或部署权限。

| 项目与提交 | 正式版 | 其他标签 | 本轮决定 |
| --- | --- | --- | --- |
| [OpenClaw](https://github.com/openclaw/openclaw/commit/b7af0829cae06dff86caa7fd4d18b71f01147229) | [v2026.12.16](https://github.com/openclaw/openclaw/releases/tag/v2026.12.16) | v2026.12.18-beta.2 | 主分支优化归档回执的日志读取。林泽无同名归档链路，暂不移植。 |
| [Hermes Agent](https://github.com/NousResearch/hermes-agent/commit/b83bde16808cf8f18a047bba02aa45b080c40944) | [v1.0.8](https://github.com/NousResearch/hermes-agent/releases/tag/v1.0.8) | canary.20261220T080916Z-v1.0.8 | 借鉴后台响应与会话对应的思路。林泽切换会话后忽略旧刷新失败，保留当前会话的真实错误。 |
| [OpenMausBot](https://github.com/milind-soni/OpenMausBot/commit/a227aaf37b518e173c0a81a146ed89b6ae01c901) | [v0.1.213](https://github.com/milind-soni/OpenMausBot/releases/tag/v0.1.213) | v0.1.212 | 暂不接入租户许可、托管插件。林泽仅保留 NOTICE 列明的 SDK 子集，服务版本不能直接当作 SDK 版本。 |
| [AirGlide](https://github.com/castor639/airglide/commit/6f4d35b336a0e71707e3e335dca7c6b1edd54aac) | [v0.2.3](https://github.com/castor639/airglide/releases/tag/v0.2.3) | windows-v0.1.1 | 借鉴设置检查。在简报中展开自检才查询浏览器麦克风权限，提供修复建议，不发起录音。 |

[OpenClaw 公告](https://github.com/openclaw/openclaw/security/advisories)涉及委派审批、诊断读取和媒体权限。[Hermes 公告](https://github.com/NousResearch/hermes-agent/security/advisories)涉及插件启用等边界。林泽未引入这些上游程序。OpenMausBot 和 AirGlide 本轮公告接口返回空列表。新增代码独立实现，无上游代码复制，无新增依赖。复用前仍需逐文件核对许可，尤其是 Hermes 的附加条款。

验证覆盖 tests/overview_browser.py 的延迟旧响应、模拟麦克风拒绝、不录音、窄屏和桌面深浅色，另跑会话、模型恢复、工作区、打包恢复及 MausBot 和 DSH 适配测试。未改变阅读协议、离线存储或外部模型调用。Windows 下 Node 测试需将 PYTHON 指向有效的 Python 可执行文件。
