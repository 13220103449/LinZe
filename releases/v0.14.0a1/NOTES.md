# 林泽 0.14.0a1 · 在不同设备上继续

[便携程序](linze.pyz) · [安卓测试包](LinZe-0.14.0a1.apk) · [校验值](SHA256SUMS) · [配对方法](../v0.12.0a1/NOTES.md) · [周期任务](../v0.13.0a1/NOTES.md)

Python 3.10+，使用新目录试运行。管理地址含令牌，仅供本机使用。

```sh
python linze.pyz serve --data ./trial14 --mobile-port 18797
```

安卓预览包使用独立包名 cn.linze.preview14 和临时测试签名。需重新配对。旧手机端仍可使用原接口。网页和安卓的连续对话支持识别、自动提交、朗读、再次收听。点击结束或说“停止”。切到后台会停止普通对话。系统语音可能联网，识别文字以「语音聊天」前缀提交，不直接解释成设备命令。采用轮流说话方式，无法在朗读过程中用语音打断。

## 电脑与云端

- 通过「设备 自动 保存草稿 文本」明确允许任一合适节点接收。原节点超过 40 秒没有心跳时，其他获得该能力的节点能接手未领取的自动任务。指定设备、已领取任务和已撤销配对的任务不自动迁移。回执丢失时请核实执行结果。
- Mac 上在终端配置可信的 LINZE_SHORTCUT_CODE 或 LINZE_SHORTCUT_CHAT 后，启动 `python linze.pyz node https://example.org --assist`。网页或已配对手机输入「设备 Mini 协作 帮我审阅网站方案」。仅当本机已授权的快捷指令能接收文本文件、调用相应应用并返回文本时有效。外部费用不进入林泽账本。返回内容仍需核实。
- 在专用 Linux 虚拟机使用普通账号，从源码根目录执行以下命令。先准备系统所需的 Chromium 依赖。示例域名替换成可信目标。不要在持有私人文件的机器试验。
```sh
python3 -m venv .venv
. .venv/bin/activate
python -m pip install playwright==1.62.0
python -m playwright install chromium
sh scripts/cloud-browser.sh example.org
```
从自己电脑用 SSH 本地转发连接主机的 127.0.0.1:18861。使用终端给出的本机链接进入工作现场，端口不对公网开放。云端脚本启动独立的测试服务，不复制原主服务记忆。需要自己准备虚拟机。若只需加入现有林泽，使用 node 模式。
- 免 Python 终端可在各平台运行 `python -m pip install pyinstaller==6.22.3` 和 `python scripts/portable_build.py` 构建。复制 dist 中的 LinZe 或 LinZe.exe 到 U 盘。用 `./LinZe node https://example.org --chat` 进入会话。基础包排除浏览器和图像依赖。运行服务时使用明确的数据路径，勿把凭据存放到未加密 U 盘。

## 通知与成本

- 在私人分区产生的提醒、团队状态和设备任务状态写入通知记录。Android「提醒」仍依赖系统定期检查，首次建立基线，之后能根据序号发现最近 30 条消息之外的变化。它不保证即时推送。
- 可选 LINZE_ALERT_URL 和 LINZE_ALERT_KEY，分别为自备 HTTPS 通知接收端和至少 24 字符的密钥。仅向指定接收端发送事件编号、类别、引用编号、状态和时间，不含聊天正文。接收端须校验 Bearer，并按 Idempotency-Key 去重。开启后会处理数据库内积压的 pending 事件。HTTP 结果不明确时标为 uncertain，不自动重发。每 30 秒检查已连接的渠道，持续异常约 5 分钟或存在超过五分钟积压时产生告警。远端已登录状态需要渠道自身确认。
- LINZE_AUTO_ECO=1 在日、月 Token 或估算费用达到设置限额 80% 后，将普通均衡问答切到已配置的本机或快速路由。计费估算沿用统一费率，无法保证节省金额。深度和团队任务维持原策略。仅当预计输入节省至少 15% 时才从请求移除完全重复的历史问答，不修改原始记录。

## 回响接入

在同一可信主机为服务端和回响后端配置 32 字符以上的独立 LINZE_ECHO_TOKEN。令牌代表一个人的全部阅读分区，持有者可以读取同步流中的所有设备记录，不要下发给移动客户端或公开接口。原 submit/result 保留。sync/changes 支持新增的笔记、问题、阅读进度及增量秒数。旧版未进入同步流的记录不会自动导入。

```python
import os
from linze.bridge import Outbox, transport
q = Outbox("echo-outbox.sqlite", "boox")
q.add("progress", event="session-01", book="海", location="第二章",
      seconds=480, at="2026-12-19T19:30:00+08:00")
q.add("note", event="note-01", book="海", location="第二章", note="记住这次转折")
# 联网后调用。端口替换成林泽管理端口
call = transport("http://127.0.0.1:18861", os.environ["LINZE_ECHO_TOKEN"])
report = q.sync(call)
print(report, q.progress("海"))
```

每个事件使用稳定且唯一的编号。同一编号的内容不可修改。重复同步可取回分析结果，more 为真时继续拉取。时长按事件累加，位置按带时区的观察时间选择，允许主动回读。设备时钟应准确。当前交付为 Python 接口和队列，阅读客户端仍需集成。未授权读取私人聊天、执行电脑指令或调用任意工具。

## 回退

先停服，保留数据目录副本、未同步队列和任务回执，再用旧程序与升级前备份恢复。关闭新增通知、协作与自动降级设置，撤销闲置配对。升级前后不要同时运行两份服务连接相同渠道。
