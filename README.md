<div align="center">

![林泽 LinZe · 上次说到哪儿了？](docs/home/harbor.png)

# 林泽 LinZe

**日常像黏人的搭档，办事像靠谱的主管。**

一个**零第三方依赖、本地优先**的个人多 Bot 智能体系统。  
你只需要跟 **林泽** 一个人说话——至于记下你的长期目标、把活儿派给哪个员工 Bot、把想法做成一个网页站点、还是提醒你晚上去健身，他都会接手。

[**下载 v2.0.0 安卓 APK**](https://github.com/13220103449/LinZe/releases/download/v2.0.0/muse-agent.apk)　·　[**查看 v2.0.0 Release**](https://github.com/13220103449/LinZe/releases/tag/v2.0.0)　·　[**浏览 v2 分支源码**](https://github.com/13220103449/LinZe/tree/v2)　·　[旧版 1.0 安装指南](GUIDE.md)

</div>

---

## 我为什么做林泽

我越来越常用 AI，也越来越常做一件奇怪的事：每次开新窗口，我都得先给它写一份「交接说明」。  
上周发过的报表要重找一遍，聊过的目标要再解释一遍，换个更好用的模型，还得重新介绍自己。

**林泽想省下的，就是这十分钟。**

你的会话、长期记忆、员工 Bot、工作区文件和生活记录，全都安静地躺在**你自己的电脑里**。模型可以随时热切换，但那个越来越懂你的搭档一直都在。

---

## 一眼看懂：打开就是这样

极简中性灰阶设计、**单列统一侧边栏**，把所有常用入口收在一处：  
`搜索` → `会话（多会话）` → `机器人（林泽 + 员工 Bot）` → `功能（动态 / 点子 / 目标 / 文件库 / 站点 / 技能 / 生活）` → `记忆 / 人设 / 预定任务` → `设置`。

![林泽 v2.0.0 首页：统一极简侧边栏、主对话流与右侧伴侣详情面板](docs/v2/home-chat.png)

> 右侧伴侣面板集成了 **动态（预定任务与工具时间线）**、**批准（敏感操作授权记录）**、**身份（人设与记忆快捷卡片）**。支持 **浅色 / 深色 / 系统** 切换、**9 款主题气泡色**，每条回复点一下 **`🔊 朗读`** 就能听林泽开口说话。

---

## 你是老板，林泽是主管，底下是一群员工 Bot

不再把所有活儿塞进一个臃肿的提示词里。参考 [OpenMausBot](https://github.com/milind-soni/OpenMausBot) 的 **主管-员工派单架构**：

- 你平时只跟置顶的 **林泽** 说话；
- 提到星巴克销售、报损、库存、BOH？林泽会自动派单给 **`星巴克` Bot** 在隔离上下文里执行，跑完渲染**内联交接卡片**，再用自己的语气向你汇报；
- 你也可以直接让林泽「**新建一个健身教练 Bot**」，它会自己把新员工挂到左侧 `机器人` 列表里；
- **每个 Bot 都可以独立选大脑**（跟随主管 / `mmx` / 方舟 / DeepSeek / OpenAI / Ollama）、勾选工具权限，还能开启 **`🔒 私密模式`（仅允许本机 Ollama，绝不发云端）**；
- 右键任意 Bot：**置顶 / 标未读 / 编辑 / 复制副本 / 暂停 / 删除**。

<table>
  <tr>
    <td width="50%" valign="top">
      <img src="docs/v2/bot-starbucks.png" alt="星巴克员工 Bot 详情与派单台" width="100%">
      <p align="center"><sub><b>员工 Bot 详情与派单台</b>：独立大脑徽章、职责标签、工作 SOP、历史派单与直接指派输入框</sub></p>
    </td>
    <td width="50%" valign="top">
      <img src="docs/v2/team-pack.png" alt="便携 Markdown 团队包导入导出" width="100%">
      <p align="center"><sub><b><code>linze-team.md</code> 便携团队包</b>：一键导出或导入整套员工团队（不含聊天记录、记忆与 API Key）</sub></p>
    </td>
  </tr>
</table>

---

## 不只陪聊，真的能帮你管住生活和项目

<table>
  <tr>
    <td width="50%" valign="top">
      <img src="docs/v2/daily-briefing.png" alt="动态与今日简报" width="100%">
      <p align="center"><sub><b>今日简报 &amp; 动态</b>：今日提醒、昨晚睡眠、7 天运动/开销与推荐的 5 分钟下一步一眼看全</sub></p>
    </td>
    <td width="50%" valign="top">
      <img src="docs/v2/goals-5min.png" alt="目标与我有 5 分钟下一步筛选" width="100%">
      <p align="center"><sub><b>「我有 5 分钟」下一步筛选</b>（林泽 1.0 招牌功能）：碎片时间也能立刻往前推一小步</sub></p>
    </td>
  </tr>
  <tr>
    <td width="50%" valign="top">
      <img src="docs/v2/sites.png" alt="站点托管与 Linux SSH 发布" width="100%">
      <p align="center"><sub><b>站点</b>：有想法直接做成 <code>/sites/&lt;名称&gt;/</code> 本机可访问网页；配好 Linux SSH 后一键发布并支持<b>历史版本回滚</b></sub></p>
    </td>
    <td width="50%" valign="top">
      <img src="docs/v2/skills.png" alt="SKILL.md 技能库" width="100%">
      <p align="center"><sub><b><code>SKILL.md</code> 技能库</b>：把跑通的流程（如星巴克周报分析口径）沉淀下来，林泽和员工 Bot 自动参考复用</sub></p>
    </td>
  </tr>
</table>

### 全存本地的「生活」数据 & 账单 CSV 导入

随口说一句「今天练胸 50 分钟」「昨晚睡了 6.5 小时」「午饭花了 35 块」，林泽就会记进本地 SQLite；也支持直接导入**微信 / 支付宝账单 CSV**（自动跳过表头、收入与重复记录）。

![生活数据页：近 7 天运动、平均睡眠、开销汇总卡片](docs/v2/life.png)

---

## 电脑、手机、平板都能连

- **macOS 开机自启**：运行 `bash scripts/install_launchd.sh`，重启电脑自动在后台守护；
- **外网直连（Tailscale）**：Mac 与手机/平板安装免费版 Tailscale 登录同一账号，外出用流量也能安全直连家里电脑上的林泽；
- **原生安卓 App v2.0.0**：支持深浅色状态栏自动联动、原生 **`POST_NOTIFICATIONS` 提醒/主动问候通知**、长按图标快捷「切换服务器」、文件选择与麦克风权限。

<div align="center">
  <img src="docs/v2/android-tablet.png" alt="林泽原生安卓 App 在小米平板 4 上实机运行" width="320">
  <p><sub><b>MI PAD 4 真机实拍</b>：原生安卓 App v2.0.0（<a href="https://github.com/13220103449/LinZe/releases/download/v2.0.0/muse-agent.apk">下载 APK</a>）</sub></p>
</div>

---

## 核心能力一览

| 模块 | 现在能做什么 |
| --- | --- |
| **多会话 & 附件** | 新建、切换、删除独立会话（保护主聊天）；拖入/上传报表或文档直存 `uploads/`，立刻让林泽或员工 Bot 读取分析 |
| **大模型热切换** | 网页设置里随时切换 **本机 `mmx`（免 Key）**、火山方舟、DeepSeek、MiniMax API、OpenAI、Kimi、通义、Ollama 或任意 OpenAI 兼容接口，保存即生效 |
| **语音朗读（TTS）** | 接入本机 `mmx speech synthesize`（默认 `junlang_nanyou` 俊朗男友音色，5 款男声可选，缓存 MP3，无 `mmx` 自动浏览器兜底） |
| **记忆与授权审批** | 长期记忆分类编辑、软删除与回收站一键恢复；删除文件、覆盖文件、发布站点、执行命令**一律先弹授权卡片** |
| **用量统计 & 快照** | 按主管/员工 Bot 统计近 7 天调用次数与平均耗时；SQLite 一致性 `.zip` 快照备份与一键恢复 |

---

## 30 秒跑起来（v2.0.0）

```bash
git clone -b v2 https://github.com/13220103449/LinZe.git linze-v2
cd linze-v2
python3 -m muse serve --port 8765
```

浏览器打开 **http://127.0.0.1:8765/** 即可使用（**零 `pip install`，纯 Python 标准库**）。

- 切换大模型：点左下角 **`设置` → `通用与外观` → `大模型接入`**
- 设 macOS 开机自启：`bash scripts/install_launchd.sh`
- 运行单元测试：`python3 -W ignore -m unittest discover -s tests -t .`（当前 **`43/43` 全部通过**）

---

## 隐私与安全边界

- 配置文件 `config.json`（含 API Key 与 SSH 配置）默认被 `.gitignore` 忽略，保存时自动设为 `chmod 600`，接口永不回传明文 Key。
- 监听非本机地址（`0.0.0.0`）时，**必须**设置 `server.access_token`，否则拒绝启动。
- 开启 **`🔒 私密模式`** 的员工 Bot 强制只走本机 Ollama（`127.0.0.1:11434`），本机未启动时直接拦截报错，绝不悄悄发往云端。

## 历史版本（1.0）

如果你在找旧版 LinZe 1.0 文档与便携包：  
[v0.33.0a3 Windows 便携包](https://github.com/13220103449/LinZe/releases/download/v0.33.0a3/LinZe-Windows-x64.zip)　·　[linze.pyz 服务端](https://github.com/13220103449/LinZe/releases/download/v0.33.0a3/linze.pyz)　·　[旧版安装指南](GUIDE.md)　·　[功能现状矩阵](FEATURES.md)

## License

[Apache-2.0](LICENSE)
