# 林泽 0.8.0a1 试用说明

## 隔离试用

Python 3.10+，在空目录运行 `python LinZe-0.8.0a1.pyz serve --data ./trial`。从终端提供的完整链接进入。源码包先运行 `python build.py`，生成的程序名为 linze.pyz。默认不接入任何真实账号。未加 --live 时只能本地记忆、规则和任务预演。授权外部模型后可能向模型发送输入与相关记忆。

## 私聊

测试账号在各自平台完成授权，凭据仅放本机环境变量。绑定同一个人的各平台 ID，均有私人分区读写权限。不要绑定群、陌生人、公共账号。首次试用单独使用测试数据。重启服务使变更生效，撤权需停进程并在平台撤销凭据。不要让多个客户端同时轮询同一微信账号。

|选项|环境变量|外部准备|
|---|---|---|
|--connect feishu|FEISHU_OWNER、FEISHU_APP_ID、FEISHU_APP_SECRET|安装 lark-oapi，配置机器人长连接、im.message.receive_v1 和私聊收发权限。OWNER 使用 open_id|
|--connect qq|QQ_OWNER、QQ_APP_ID、QQ_SECRET|安装 qq-botpy，开通单聊消息。OWNER 使用 user_openid|
|--connect weixin|WEIXIN_OWNER、WEIXIN_TOKEN|已有 iLink 机器人令牌及 from_user_id，当前无扫码向导。仅供协议测试|

可重复指定 --connect 选项。真实平台及可选 SDK 兼容性未验证。微信轮询游标只在内存中，启动时可能收到旧消息。只回复私聊文字。按平台、用户和消息 ID 去重。35 秒未完成先回状态，完整结果在网页查看。投递状态 sending 表示已认领，sent 表示请求完成，unconfirmed 表示发送异常，不代表对方已读。中断后不会自动重发。不要把真实账号或 Token 提交到仓库。

## 想法与网盘

「想法」页支持按分区开启关键词收录、修改阶段、按可用分钟建议一步。默认关闭。敏感词筛选不保证覆盖所有隐私。等待条件只记录，不执行。--archive-sync 启动时及每六小时扫描已导入的个人归档目录，使用 AI_DRIVE_TOKEN，不扫描电脑其他目录。与 drive sync 避免同时运行。

## 回响本地接口

通过 LINZE_ECHO_TOKEN 配置单独的随机凭据（至少 32 字符），服务仅监听本机。由本地受信任后端以 Bearer 凭据 POST JSON，不要在客户端嵌入。该凭据可提交阅读分析并获取同一接口下的结果。不要分发给多个用户。

- /echo/v1/submit 接收 {"device":"poke","event":"唯一事件号","book":"书名","location":"第一章","note":"原话"}
- /echo/v1/result 接收 {"device":"poke","event":"唯一事件号"}

客户端应先落盘，取得 job 且无 error 后再确认投递。重试复用事件号，修改内容用新事件号。服务端不提供电纸书本地队列。只在阅读分区存入原话，尚无音频、阅读时长或进度同步。

## 回退

先停服务，备份整个数据目录和个人归档目录。先用副本验证。恢复旧程序时使用旧目录副本，保留新版目录及单独的网盘索引，避免丢失新增资料。禁用渠道和定时归档只需去掉对应启动参数后重启。
