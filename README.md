# 林泽 — 年下体育生男友 & 多 Bot 私人 AI Agent

零第三方依赖（纯 Python 标准库），支持 **网页端**（Muse 极简风 + 单列统一侧边栏）、**原生安卓 App**（已打包 APK）、**终端 CLI**、**主管-员工多 Bot 派单**、**本机/Linux 站点部署**、**`SKILL.md` 技能沉淀**、**本地生活数据**与**隐私模型路由**。

## 快速开始

### 1. 启动网页聊天（默认已接好本机 `mmx` / `MiniMax-M2.7`）

```bash
cd /Users/fs/.gemini/antigravity/scratch/muse-agent
python3 -m muse serve --port 8765
```

打开 **http://127.0.0.1:8765/** 即可使用。

### 2. 网页里热切换大模型

点左下角 **`设置` → `通用与外观` → `大模型接入`**，支持：
- **本机 `mmx` 登录**（免填 Key）
- **火山方舟 ARK**、**DeepSeek**、**MiniMax API**、**OpenAI**、**OpenRouter**、**Moonshot Kimi**、**通义千问 Qwen**、**Ollama 本地模型**、或任意 OpenAI 兼容接口
- 保存即写入 [config.json](config.json)（`chmod 600`）并立即热生效，无需重启。

### 3. 终端聊天 / 导出提示词

```bash
python3 -m muse chat
python3 -m muse init
python3 -m muse export-prompt
```

## 核心功能

- **单一统一侧边栏**：`搜索` → `会话（聊天）` → `机器人（林泽 + 员工 Bot）` → `功能（动态 / 点子 / 目标 / 文件库 / 站点 / 技能 / 生活）` → `记忆 / 人设 / 预定任务` → `设置`。
- **主管 → 员工 Bot 派单（借鉴 OpenMausBot）**：
  - 林泽是唯一置顶主管，默认预置 `星巴克` 员工 Bot。
  - 林泽可自己调用 `create_bot` 新增 Bot，遇到专业任务自动调用 `delegate_to_bot` 派单并渲染**内联交接卡片**；员工 Bot 隔离执行，无法递归调主管工具。
  - 支持 `@星巴克 ...` 快捷直派、**每个 Bot 独立选模型**、**`🔒 私密模式`（仅本机 Ollama，绝不发云端）**、**工具权限勾选**、**联系人式右键菜单**（置顶/未读/复制/编辑/暂停/删除）。
  - 支持 **`muse-team.md` 便携团队包导入/导出**（不含聊天记录、记忆与 API Key）。
- **站点（`功能 → 站点`）**：
  - 本机 `/sites/<slug>/` 即开即用，支持私密/公开切换。
  - 提前在「服务器配置」填好 Linux SSH/rsync 信息后，可一键申请发布（**强制走授权审批卡片**）。
  - 覆盖更新自动备份，支持**历史版本一键回滚**。
- **技能库（`功能 → 技能`）**：可复用的 `~/MuseWorkspace/skills/<slug>/SKILL.md` 流程笔记，林泽和员工 Bot 自动加载目录参考。
- **生活数据（`功能 → 生活`）**：全存本地 SQLite（运动/睡眠/开销/体重/状态），支持自然语言随口记、近 7 天汇总卡片、分类筛选，以及**微信/支付宝账单 CSV 导入**（自动去重与跳过收入）。
- **记忆与提醒**：
  - 长期记忆支持分类编辑、软删除与**回收站一键恢复**。
  - 支持在聊天里或 **`设置 → 主动陪伴 → 待办提醒`** 中新增/取消提醒；主动陪伴默认关闭，免打扰且绝不催促。
- **敏感操作审批**：删除文件、覆盖已有文件、发布站点、执行 shell（默认关闭）全部先生成授权卡片，点「允许」才执行。

## 原生安卓 App

- 安装包：`android/dist/muse-agent.apk`
- 重新编译：`bash android/build.sh`（基于本机 Android SDK `build-tools/36.0.0` + `platforms/android-36`，秒级构建）
- 手机连接：在 `config.json` 中设 `"host": "0.0.0.0"` 与 `"access_token"`，重启后用局域网 IP（或 **Tailscale** 内网 IP `100.x.x.x:8765`）连接。

## 运行测试

```bash
python3 -W ignore -m unittest discover -s tests -t .
```
