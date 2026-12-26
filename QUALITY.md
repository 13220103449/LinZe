# 交付与验收

tests/client_browser.py 在收到响应头后延迟读取旧会话定位结果，切换分区后分别返回正常和损坏的响应体。确认新分区无旧消息、历史页或错误提示。

tests/test_bots.py 覆盖助手在起草期间被暂停，以及验收结束至保存之间修改设置。测试要求停止后续模型调用、抛弃过期成果，并允许新派单使用新设置。已经发出的模型请求仍可能完成和计费。

0.33.0a3 的 tests/test_bots.py 检查创建、重启、分区隔离、预算、撤销、配置冲突与手机重放。tests/bots_browser.py 在三档宽度用回环 HTTP 测试服务验证网页创建、修改、暂停、派单和验收。

[0.33.0a2](releases/v0.33.0a2/NOTES.md) 发布前在三平台检查、Ubuntu 22.04 重试专项、浏览器和集成测试通过后，逐字节核对服务端归档。Windows 便携包从相同提交构建，发行附件另附双包校验和。

tests/team_browser.py 检查内嵌头像解码、三栏进度和移动导航。tests/workspace_browser.py 用隔离画面验证工作现场在独立页与侧栏之间切换。tests/test_build.py 比对 WebP 二进制资源与 Android 头像。Android 另需实测桌面快捷组件、通话、横屏和大字体。

tests/team_browser.py 在 320、390、1440 像素宽度下验证林泽置顶、处理到验收、离线预演、会话隔离、草稿保留、转义显示、切换分区及黑白主题背景。使用本机任务队列和合成模型回调。

客户端回归运行 tests/client_browser.py、tests/workspace_browser.py、tests/test_conversations.py 及 AndroidVoice.test_feedback。检查 320 像素宽度、旧记录定位、分区切换、取消置顶、附件移除、语音撤销和草稿隔离。[测试说明](docs/clients/README.md)

[0.33.0a1](releases/v0.33.0a1/NOTES.md) 新增 tests/test_overview.py、test_snapshot.py、test_settings.py 的分工与连续升级测试，以及 tests/overview_browser.py、tests/snapshot_smoke.py。归档测试使用打包程序启动两个临时服务，验证恢复后暂停、资料库和会话检索。禁止在真实数据目录演练。

[反馈 #4–#7 验收步骤和对照截图](docs/feedback/README.md) · 复测时使用临时数据库和合成内容，HTTP 失败与无效 JSON 由测试替身提供。

回归 [#2](https://github.com/13220103449/LinZe/issues/2) 用 tests/model_recovery.py 在原端口重启服务，覆盖旧页拒绝、同标签新链接、网络中断、登录页、无加密依赖与恢复保存。回归 [#3](https://github.com/13220103449/LinZe/issues/3) 用 tests/test_build.py 在两种行尾的临时副本中构建并比较整个包与逐文件源码。发布前另核对标签源码和包摘要。

tests/test_bills.py 覆盖金额精度、冲突、重复、撤权重授、文件变化、并发批次与币种状态拒绝。网页测试用合成 CSV 核对预览后确认写入，未使用真实账单。

Windows Python 3.10 曾在拒绝手机凭据访问网页导出时中断连接。tests/test_mobile.py 要求导出、资料库、取消与派单入口都实际返回 403，网络错误不能视为通过。

tests/test_reading_queue.py 验证两个时区的重叠进度、零秒回翻、积压 100 个问题后新进度仍能送达，以及恢复阅读队列备份。未在真实电纸书测试。

D1 执行 tests/test_life.py、tests/daily_browser.py 和 tests/workspace_browser.py。覆盖并发导入、冲突整体回滚、撤销后读写拒绝、摘要异常、备份恢复、导出重建、网页编辑和窄屏。合成数据边界及技能性能见[审计记录](docs/life-audit.md)。

R1 用 tests/test_web_delivery.py 验证四路并发、重启、请求冲突、回滚、旧客户端与分区隔离。tests/daily_browser.py 在服务端接受请求后中断响应，再刷新重发。降级时保留 web_receipts 并先核实所有未确认请求，旧程序不识别该表。

[0.24.0a1 日常会话预览](releases/v0.24.0a1/NOTES.md)　除 0.23 回归外，运行 python tests/daily_browser.py（设置 PYTHONPATH 为仓库路径并安装 Playwright Chromium），覆盖两个独立浏览器上下文的接续和模拟语音回调。tests/test_conversations.py 覆盖重放、授权和撤销。真机及付费项目保留未验收。

## 基础检查

在隔离的仓库副本、Python 3.10 或更新版本中，从根目录运行。构建会生成本地产物。仅文档改动检查链接、差异和敏感信息即可。

```sh
python -m unittest discover -s tests -v
python build.py
python linze.pyz --json "store website"
```

按改动范围补跑 [CI 中的专项检查](.github/workflows/check.yml)。网页使用装好浏览器依赖的 Linux 环境执行 `PYTHONPATH=. python tests/browser_smoke.py`，并检查手机、平板、桌面在深浅主题下的输入框、软键盘、滚动和错误状态。新模块要从打包后的程序复测。

## 必须覆盖的失败场景

|改动|验收样例|阻断条件|
|---|---|---|
|消息与派单|模拟请求已落库但响应丢失，两个并发重发，再重启服务|出现第二个任务、重复计费或外发|
|团队|一个助手超时，另一个返回无引用数字，用户中途改要求|旧结果被采纳、无证据仍宣称成功|
|记忆与模型|相互矛盾的偏好、预算耗尽、专家模型离线|覆盖已确认事实、越权外传、无限重试|
|安卓|旧版配对、拒绝麦克风、蓝牙切换、锁屏、来电、挂断、上传中断|挂断仍录音、重复派单或附件串设备|
|阅读|两设备离线编辑同一笔记，重复乱序上传，再撤销权限|丢修订、时长重复累计、撤权仍写入|
|存储|网盘不可达、校验失败、从空目录恢复|删除唯一副本、恢复后引用失效|

## 发布与回退

记录提交、客户端与服务端版本、操作系统、命令、通过数、失败数、跳过原因、未验证范围和脱敏证据。跨平台发布分别验证 Linux、Windows、macOS。真机缺席就标待测。预演、模型返回文字、任务入队均不能证明外部操作完成。

升级前暂停派单并核对在途动作，备份程序、配置、数据与附件索引，先在隔离副本演练恢复。优先关闭新增能力，保留未确认请求和去重记录。旧程序无法读取新结构时先用副本验证恢复流程，核对升级后新增事件再切换。恢复后抽查任务数、附件校验、授权撤销和重复外发。发布包附校验和与版本说明。

## [#8](https://github.com/13220103449/LinZe/issues/8) 瞬态重试

test_transient.py 覆盖关闭响应流抛出 AttributeError 时的 429、502、401 与付费 503。CI 增加 Ubuntu 22.04 和 Python 3.10.4 专项回归。
