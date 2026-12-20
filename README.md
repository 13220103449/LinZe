![林泽 LinZe · 可独立部署的个人 AI 助手](docs/cover.svg)

**管理页重连**　服务重启会轮换管理令牌。如出现 401、403 或连接异常，请重新登录，使用终端入口时打开本次启动打印的完整链接。核对模型库后再重试，避免重复提交。详见[指南](GUIDE.md)。

[长期架构与任务进度](docs/life-audit.md) · [个人资料库](docs/life-data.md) · [0.24.1a1 更新说明](releases/v0.24.1a1/NOTES.md)

[开发交接](AGENTS.md) · [产品方向](VISION.md) · [能力与限制](FEATURES.md) · [路线图](ROADMAP.md) · [架构](ARCHITECTURE.md) · [验收](QUALITY.md) · [决策](DECISIONS.md)

<div align="center">

### 在路上想起的事，回到桌前接着做。

[0.23 dev3 网页全站预览与隔离验收](docs/0.23-dev3.md) · [0.23 dev2 跨设备模型管理、更新和界面预览](docs/0.23-dev2.md) · [首轮审查](docs/0.23-audit.md) · [0.24.0a1 会话与附件](releases/v0.24.0a1/NOTES.md) · 新安卓功能仅源码。

林泽是一个可独立部署的开源个人 AI 助手。你只跟林泽对话，由它记下线索、分配任务，帮你找回上次做到哪儿。

[**下载服务端**](https://github.com/13220103449/LinZe/raw/refs/heads/main/releases/v0.24.1a1/linze.pyz)　·　[安卓旧版 0.19](https://github.com/13220103449/LinZe/raw/refs/heads/main/releases/v0.19.0a1/LinZe-0.19.0a1.apk)　·　[安装指南](GUIDE.md)　·　[版本记录](https://github.com/13220103449/LinZe/releases)

[![构建检查](https://github.com/13220103449/LinZe/actions/workflows/check.yml/badge.svg?branch=main)](https://github.com/13220103449/LinZe/actions/workflows/check.yml)　[![License](https://img.shields.io/badge/license-Apache_2.0-165654)](LICENSE)　![Python](https://img.shields.io/badge/Python-3.10%2B-165654)

</div>

[![林泽网页版 · 桌面对话](releases/v0.24.0a1/desktop.png)](releases/v0.24.0a1/NOTES.md)

[0.24 会话与附件](releases/v0.24.0a1/NOTES.md) · [手机布局](releases/v0.24.0a1/mobile.png) · [深色主题](releases/v0.24.0a1/dark.png)

> **[0.21 服务端预览 · 日常任务用轻量模型，复杂问题交给专家](releases/v0.21.0a1/NOTES.md)**
> 发送「成长档案」看看林泽学会了哪些习惯，发送「模型用量」查看任务交给了谁。

> **[0.20 服务端预览 · 留存附件、执行中追加要求、语音记素材](releases/v0.20.0a1/NOTES.md)**
> 安卓沿用 0.19。上传时写「留存 分析报表」，下次发「追问附件 报表 人工成本占比是多少」。

> **[0.19 语音通话测试版](releases/v0.19.0a1/NOTES.md)**
> 说「交给团队」并确认派单，等团队处理时可以继续聊。锁屏与耳机表现待实机验收。

> **[0.18 手机上传图片、PDF、Word、Excel 和演示文稿](releases/v0.18.0a1/NOTES.md)**
> 先升级服务端，再在手机输入框旁点加号。图片与 PDF 需要视觉模型。

> **[0.15 预览 · 用手机接手电脑上的操作](releases/v0.15.0a1/NOTES.md)**
> 在电脑前授权十分钟，手机上点图操作。新增笔记分段接续、安卓即时提醒和独立离线阅读器。

> **[0.14 预览 · 说完一轮，林泽接着听](releases/v0.14.0a1/NOTES.md)**
> 新增网页和安卓连续对话、未领取任务跨机接续、回响离线同步接口。

> **[0.13 预览 · 每天八点，让林泽帮你记着](releases/v0.13.0a1/NOTES.md)**
> 试试「每天 08:00 提醒 查看日程」。计划、到期清单和执行记录都可以在私人会话里查看。

> **[0.12 预览 · 在手机上把草稿送到 Mac](releases/v0.12.0a1/NOTES.md)**
> 配对电脑后试试「设备 Mini 保存草稿 海边的邮局关门了」。同一个便携程序也能在自备云电脑或 U 盘里启动 CLI。

> **[0.11 预览版 · 从一句“我喜欢”开始](releases/v0.11.0a1/NOTES.md)**
> 让林泽先提出记忆建议，由你决定是否保存。现在还可以在手机上确认记忆、查看任务进度，在电脑上为模型设置每月预算。

## 如果你今晚只有十分钟

你想写一本书。开头写了三章，后来工作一忙，剩下的全散在聊天记录里。今天坐地铁时，你突然想到了结尾。

> 海边的邮局关门那天，主人公终于收到一封十年前寄给自己的信。

把这句话发给林泽，点 **「收为素材」**，项目填《潮汐来信》。下次坐到电脑前，搜“邮局”就能找回原话。攒够一章，也可以导出 Markdown，拿到自己的编辑器里接着写。

### 再往前走一步，给这本书做个网站

把下面这行发给林泽，看看它会怎样分工。

```text
任务 为《潮汐来信》做一个读书笔记网站
```

[![林泽网页工作台实拍，阅读与网站角色分别列出任务，右侧显示本次使用 0 Token](docs/workspace.jpg)](docs/workspace.jpg)

*0.10 网页端实际截图 · 本地预演 · 点击放大。此时没有调用模型，也没有创建网站。*

**阅读助手**先整理读者会问的问题，标出需要引用的原文。**网站助手**列出页面实现步骤、谁能看到笔记、怎么验收和回退。两个角色由同一个林泽调度，你可以输入 `团队进度` 查看最近的任务。

接入模型后，林泽还能把拆单、执行和验收交给不同模型。中途服务重启了？打开符合条件的文本任务，点 **「从检查点继续」**。输入仍然匹配的已保存步骤可以复用，外部操作不会自动重放。

## 一周后，书名改了

试着依次发送这三句话。默认的本地模式就能体验。

| 你说 | 林泽会怎么做 |
| --- | --- |
| `记住 书名=潮汐来信` | 保存书名，给这条记忆一个版本号 |
| `记住 书名=最后一班邮船` | 发现同名记录，先请你确认更正，保留旧值直到你明确修改 |
| `我的画像` | 列出当前有效的记录，方便你检查它到底记住了什么 |

还有些想法需要等一个时机。比如你在「想法」页把等待条件写成 **收到校样**。以后同一分区的消息里出现这几个字，林泽会提示你核实。它按文字匹配最近 100 条消息，是否真的收到了校样，由你判断。

## 在自己的电脑上试一试

**服务端 v0.24.1a1 · Alpha**　准备 Python 3.10 或更新版本，下载 [linze.pyz](https://github.com/13220103449/LinZe/raw/refs/heads/main/releases/v0.24.1a1/linze.pyz)，在下载目录执行以下命令。

```sh
python linze.pyz serve --data ./trial
```

打开终端显示的本机地址，发出上面的第一条记忆指令。默认使用本地预演，无需 API Key。请先用测试数据，**不要分享含管理令牌的地址**。

<details>
<summary><strong>想在 Android 手机上用？</strong></summary>

下载 [Android v0.19.0a1 测试签名 APK](https://github.com/13220103449/LinZe/raw/refs/heads/main/releases/v0.19.0a1/LinZe-0.19.0a1.apk)。可覆盖安装 0.16 预览版，0.15 用户需重新配对，附件需 0.18 服务端，新增控制和截图接口见 [手机说明](releases/v0.11.0a1/NOTES.md#手机与急停)，需要连接运行中的服务端，尚待真机联调。

先按 [安卓配对指南](GUIDE.md#安卓配对) 配置 HTTPS 手机接口，再到私人分区的「通讯」生成五分钟有效的配对码。管理端请保留在本机。

</details>

<details>
<summary><strong>想接入模型、控制用量或升级旧版本？</strong></summary>

从 [模型配置与升级说明](releases/v0.10.0a1/NOTES.md) 开始。可以先接一个模型，再按需给拆单、专业执行和验收指定不同模型。在工作台查看每次任务的调用和复用情况。升级前请停服并备份数据目录。

</details>

<details>
<summary><strong>想从源码运行？</strong></summary>

下载 [主分支源码 ZIP](https://github.com/13220103449/LinZe/archive/refs/heads/main.zip)，解压后在项目根目录运行以下命令。

```sh
python build.py
python linze.pyz serve --data ./trial
```

林泽可以单独运行。回响 Echo 是独立的阅读系统，接入进度见 [集成说明](CONNECT.md)。

</details>

---

### 你最想让林泽接住哪件半途搁下的事？

欢迎在 [Issues](https://github.com/13220103449/LinZe/issues) 留下一个具体场景。说说当时为什么停下，以及下次打开林泽时，你希望它帮你从哪一步继续。

[开发路线与验收条件](ROADMAP.md) · [测试用例](tests/) · [Apache 2.0](LICENSE)
