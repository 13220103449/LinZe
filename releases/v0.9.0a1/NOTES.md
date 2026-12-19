## 林泽首个公开测试版

- 安卓手机安装 **LinZe-0.9.0a1.apk**（Android 8.0 及以上）。这是测试签名，后续更换签名可能需要卸载重装。尚未完成真机联调。
- 服务端下载 **linze.pyz**，使用 Python 3.10 或更新版本运行 `python linze.pyz serve --data ./trial --mobile-port 18797`。默认本地预演。外部模型需要另行配置。
- 管理页仅供本机使用。先通过 HTTPS 反向代理将 /pair、/send、/history 转给 127.0.0.1:18797，再从私人分区「通讯」生成配对码。授权设备可读取最近 30 条私人对话并发送消息。
- 支持分区记忆、素材收录、想法管理、任务拆分、插件文本导入和回响阅读事件接口。第三方通讯和 AI 网盘仍需账号配置及实测。网盘需设置 AI_DRIVE_HOST 和 AI_DRIVE_TOKEN。
- SHA256SUMS 包含两个安装文件的校验值。建议使用独立测试数据。升级前停止服务并备份数据目录，回退时恢复旧程序与备份。

[使用说明](https://github.com/13220103449/LinZe/blob/v0.9.0a1/README.md) · [通讯配置](https://github.com/13220103449/LinZe/blob/v0.9.0a1/CONNECT.md)
