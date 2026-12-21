# 客户端体验预览

桌面浏览器按 Ctrl K 或 ⌘ K，手机点顶部放大镜。输入会话名、工作空间名或消息关键词。上下键选择，回车打开，Esc 退出。具名会话右侧的星标控制置顶。侧栏最多直列四个置顶会话。

林泽固定在左栏首位。点其他助手查看当前会话最近 50 条消息里的分工、草稿和验收意见。点「查看原消息」回到对话。手机点左上角展开助手列表。记忆、插件、模型等入口收在左下角「工作空间」。

以下截图来自本地隔离浏览器，使用虚构的旧书交换会和测试模型回调，未调用真实厂商。左上角月亮按钮切换主题。

![黑色主题](team-black.png)

![白色主题](team-white.png)

| 手机助手列表 | 查看助手进度 |
| --- | --- |
| ![助手](team-mobile.png) | ![活动](team-activity.png) |

助手按分工记录显示进度。离线任务标注「仅预演」，验收通过只代表林泽接受了文字成果。执行中的详情取自分区最近 40 条进度记录，按会话任务 ID 匹配。不会向助手单独发消息或新增外部模型请求。

## 使用边界

- 打开历史搜索结果可以直接定位旧消息，点击「回到最新」退出历史页。查询只在当前空间运行。
- 未发送的消息随会话暂存，切换分区、关闭或刷新页面后清除。附件和定时设置不随草稿转移。
- 私人空间可以把文件拖到对话区，逐个核对或移除。填写问题、主动提交后才上传。回复可以复制。单次听写插入到光标处，选中文本时会替换，可立即撤销。浏览器可能借助外部语音服务。
- 安卓源码支持筛选会话与较长的操作菜单。切换会话菜单可为当前具名会话设置置顶。旧服务器未提供该字段时隐藏该操作。原生系统听写在光标处插入，结果返回时检查连接代次和会话。
- 旧版 APK 不能操作置顶。网页和新版安卓在下次刷新列表时读取同一服务端的排序。回退时可保留新增表，先备份原目录。

## 参考和取舍

- [OpenClaw 安卓命令面板](https://github.com/openclaw/openclaw/blob/c72b3fc7755f13dc3f58e8db56e3e32bf40ef3f8/apps/android/app/src/main/java/ai/openclaw/app/ui/CommandPalette.kt) 提供了筛选和焦点交互的参考。
- [Hermes 桌面会话](https://github.com/NousResearch/hermes-agent/blob/53a00ef79512f73824687adc3bbb570b10a9faaa/apps/desktop/src/app/chat/sidebar/simplified-pinned-sessions.tsx) 提供了置顶区的参考。
- [OpenMausBot 快速查找](https://github.com/milind-soni/OpenMausBot/blob/a227aaf37b518e173c0a81a146ed89b6ae01c901/src/components/CommandPalette.tsx) 提供了定位命中消息的参考。
- [AirGlide 操作引导](https://github.com/castor639/airglide/blob/6f4d35b336a0e71707e3e335dca7c6b1edd54aac/Sources/Airglide/CoachingOverlay.swift) 提供了状态引导的参考。林泽使用输入框内的即时反馈，不获取系统级辅助控制权限。

上述能力由林泽自行实现，无上游资产或运行时依赖。截图只使用隔离预演数据。浏览器测试以合成回调验证识别文本处理，复制测试使用隔离剪贴板替身。安卓验证范围为 Java 编译、纯 Java 逻辑和手机接口；尚未生成新的签名 APK 或完成真机测试。
