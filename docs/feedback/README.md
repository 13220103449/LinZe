# GitHub 反馈修复记录

基线为 0.24.1a1 后的 `b0b84cd`。本页只记录开发分支的隔离测试。没有部署到生产，也没有调用付费模型。

## 服务与客户端

- [#4 模型请求](https://github.com/13220103449/LinZe/issues/4) · OpenRouter 免费主模型非流式调用遇到 429、5xx 或 JSON 解析失败时，等待 1 秒后最多重试一次。Retry-After 为 2 秒时等待 2 秒，更长或无法解析时停止。任务取消、预算不足、鉴权失败、付费或其他来源模型均不会触发这次重试。输出截断保持暂停，团队任务提示如何继续。旧记录的异常类名在聊天界面转为中文，保留原始数据库记录。
- [#5 上传](https://github.com/13220103449/LinZe/issues/5) · 保留 /send 的 530000 字节限制。普通超限请求在 1 MiB 内最多花 2 秒分块读完并丢弃，再返回 413。更大请求及 Expect 请求直接拒绝，慢速或中断连接不保证收到响应。测试中直连与 20 次本地 Nginx HTTPS 转发均收到 413。转发路径仅存在于测试配置，生产示例仍然只开放模型管理。
- [#6 安卓反馈](https://github.com/13220103449/LinZe/issues/6) · 分开提示协议、地址、配对码格式、配对拒绝与已有授权失效。任务状态和旧版失败原因支持中文。同步忙时点击共享截图、历史、任务控制等会提示。前台提醒服务启动成功后给出确认。Java 测试覆盖文案和输入判断，点击、通知和厂商后台策略待真机验证。
- [#7 界面](https://github.com/13220103449/LinZe/issues/7) · 网页合并重复样式与图标属性，增加日期分组和双方气泡。保留离线单文件、窄屏抽屉和明暗主题。安卓增加自适应图标、系统深色配色、气泡和最小 48 dp 按钮高度。Java 源码编译及 AAPT2 资源编译和链接通过，尚未签名安装。

## 网页截图

使用本地预演与合成展览记录。点击图片可查看原图。两次采集时间不同。

| 视口与主题 | 修改前 | 修改后 |
| --- | --- | --- |
| 390 浅色 | ![手机浅色原版](before-390-light.png) | ![手机浅色新版](after-390-light.png) |
| 390 深色 | ![手机深色原版](before-390-dark.png) | ![手机深色新版](after-390-dark.png) |
| 1440 浅色 | ![桌面浅色原版](before-1440-light.png) | ![桌面浅色新版](after-1440-light.png) |
| 1440 深色 | ![桌面深色原版](before-1440-dark.png) | ![桌面深色新版](after-1440-dark.png) |

## 复验

在仓库根目录运行，设置 PYTHONPATH 包含项目目录。浏览器用 Playwright 和本机 Chrome，反代测试需把 LINZE_TEST_NGINX 指向本机 Nginx。Java 测试需 javac 或 LINZE_ECJ_JAR。

```sh
python -m unittest discover -s tests -v
python tests/remote_models.py
python tests/workspace_browser.py
python tests/browser_smoke.py
python tests/settings_browser.py
python tests/daily_browser.py
python tests/model_recovery.py
python build.py
python linze.pyz --json "store website"
```

重点检查 test_transient.py 的无效响应、鉴权、限流、取消和恢复，以及 test_mobile.py 的超限上传。工作区测试覆盖 320、390、768、1280、1440 五档宽度和两个主题。远程模型协议测试使用临时证书和本地模拟服务，不能推断真实厂商可用性。
