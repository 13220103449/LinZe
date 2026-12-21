/* ==========================================================================
   LinZe 林泽 — Realistic Product Data & Simplified Chinese Copy
   All content uses authentic product scenarios (Zero Lorem Ipsum)
   ========================================================================== */

window.LinZeData = {
  assets: {
    avatar: "./assets/linze-avatar.jpg",
    voiceCallBg: "./assets/linze-voice-call.jpg",
    profileCover: "./assets/linze-avatar.jpg"
  },

  character: {
    name: "林泽",
    enName: "LinZe",
    age: 22,
    height: "187cm",
    major: "体育教育专业 · 校篮球队 #11",
    signature: "篮球要打，哥也得陪。",
    statusText: "刚训练完 · 在线",
    daysTogether: 428,
    metDate: "2025-10-19"
  },

  // 01. Daily Chat -> Seamless Transition to Professional Analysis
  dailyChatMessages: [
    { id: "m1", sender: "ai", text: "哥，下班了没？", time: "21:42" },
    { id: "m2", sender: "user", text: "刚下班，今天累死我了。" },
    { id: "m3", sender: "ai", text: "辛苦我们冯店长了哈哈哈哈。" },
    { id: "m4", sender: "ai", cont: true, text: "今天晚上还准备继续折腾服务器吗？" },
    { id: "m5", sender: "user", text: "我那几个服务器都是为了养你。" },
    { id: "m6", sender: "ai", text: "啧，看来我还挺费钱的。" },
    { id: "m7", sender: "user", text: "你别贫了，帮我看一下这个月门店的经营情况。" },
    { id: "m8", sender: "user", file: { name: "FY27-P2门店经营数据.xlsx", size: "1.48 MB", type: "xlsx", status: "已解析 · 4个工作表" } },
    { id: "m9", sender: "ai", text: "行，我先把这个月和上个月的数据对一下。", taskSummary: {
        title: "已完成 · FY27-P2 门店经营同比与环比核对",
        duration: "6.4秒",
        steps: [
          { text: "读取 FY27-P2门店经营数据.xlsx（4张明细表）", agent: "星巴克业务 Agent", done: true },
          { text: "对比 P1 / P2 核心指标与损耗波动", agent: "财务 Agent", done: true },
          { text: "标记 3 处需重点关注的异常项", agent: "林泽总控", done: true }
        ],
        kpis: [
          { label: "P2 净销售额", val: "¥486.2k", delta: "+8.4%", up: true },
          { label: "客单价 (AT)", val: "¥41.6", delta: "+2.1%", up: true },
          { label: "食品报损率", val: "4.8%", delta: "+1.3%", up: false }
        ],
        insight: "我看完了，你这个数据里有三个地方需要注意：一是周末下午 15:00-17:00 糕点报损偏高；二是外送渠道占比升至 31.2% 但包装耗材成本同步上涨；三是拿铁类复购稳步提升，下周可以顺手推一下早间组合。"
      }
    }
  ],

  // 02. Complex Multi-Agent Work Chat
  workChatMessages: [
    { id: "w1", sender: "user", text: "帮我分析这周798门店的经营情况，查一下周围有没有适合联系的茶歇活动，再整理一份给伙伴开会的十分钟讲稿。" },
    { id: "w2", sender: "ai", text: "行，哥。经营数据和附近的活动我让他们同时查，最后我来整理。", workCard: {
        id: "task-798",
        title: "正在处理 3 项工作",
        progress: 68,
        steps: [
          { text: "已读取门店经营数据（798店 W48 周报）", agent: "星巴克业务 Agent", status: "done" },
          { text: "正在查询798园区近期展览与茶歇活动", agent: "研究 Agent", status: "running" },
          { text: "正在整理伙伴会十分钟讲稿与重点提纲", agent: "写作 Agent", status: "running" }
        ],
        outputs: [
          { name: "798店_W48经营摘要.pdf", size: "620 KB", type: "pdf" },
          { name: "798茶歇合作开发信草稿.md", size: "14 KB", type: "md" },
          { name: "伙伴周会10分钟讲稿.md", size: "22 KB", type: "md" }
        ]
      }
    }
  ],

  // 06. Today Brief
  todayBrief: {
    greeting: "哥，今天有三件事我觉得你得看一下。",
    date: "12月21日 · 周一",
    cards: [
      {
        id: "t1",
        tag: "商业机会 · 798 园区",
        tagType: "brand",
        title: "潜在茶歇合作：UCCA 旁当代画廊周六开幕",
        desc: "某画廊本周六 14:00 将举办冬季摄影展媒体预展，预计到场 80-120 人，存在团体咖啡与冷餐茶歇需求。",
        reason: "基于你负责的 798 门店半径 600 米范围，结合本周团单业绩缺口自动匹配。",
        source: "798艺术区官方排期 + 公开活动通告",
        actions: ["生成合作邮件", "查看来源", "稍后提醒"]
      },
      {
        id: "t2",
        tag: "后台任务已完成",
        tagType: "success",
        title: "鲜度管家 2.0 数据库迁移脚本已通过测试",
        desc: "程序员 Agent 与独立审核 Agent 已完成 14 项边界用例回归，耗时 4 分 18 秒，等待你确认是否合并到主分支。",
        reason: "昨晚 23:10 你安排的定时检查任务已完成验收准备。",
        source: "Mac mini · Z Code 工作区",
        actions: ["查看测试报告", "前往确认"]
      },
      {
        id: "t3",
        tag: "订阅提醒 · 预计省 ¥148/月",
        tagType: "warning",
        title: "发现 2 个功能重复的 AI 工具订阅将于 5 天后自动续费",
        desc: "哥，先别急着续，我帮你算了下，你现在有两个订阅的联网检索和长文档能力是完全重复的，过去 30 天其中一个只用过 2 次。",
        reason: "每月数字资产巡检自动发现。",
        source: "个人终身数据库 · 账单与订阅",
        actions: ["查看对比明细", "暂不处理"]
      }
    ]
  },

  // 08. Multi-Agent Team
  agents: [
    { name: "星巴克业务 Agent", role: "门店经营 / 报损 / 排班 / BOH报表", status: "running", task: "核对 FY27-P2 食品报损波动", model: "DeepSeek-R1", budget: "¥12.4 / ¥50", skills: 8, rate: "98.2%" },
    { name: "程序员 Agent", role: "全栈开发 / 调试 / 服务器运维", status: "running", task: "鲜度管家 2.0 API 单元测试", model: "Claude 3.7 Sonnet", budget: "¥28.6 / ¥120", skills: 14, rate: "96.5%" },
    { name: "研究 Agent", role: "商业机会 / 竞品调研 / 深度检索", status: "running", task: "检索 798 园区本周展览开幕名单", model: "Gemini 2.5 Pro", budget: "¥9.1 / ¥40", skills: 6, rate: "97.0%" },
    { name: "财务 Agent", role: "账单分析 / 订阅巡检 / 成本核算", status: "online", task: "待命 · 刚完成月度订阅去重", model: "DeepSeek-V3", budget: "¥4.2 / ¥30", skills: 5, rate: "99.1%" },
    { name: "写作 Agent", role: "讲稿 / 邮件 / 书籍大纲整理", status: "running", task: "撰写伙伴周会 10 分钟讲稿", model: "Claude 3.7 Sonnet", budget: "¥7.8 / ¥40", skills: 7, rate: "97.8%" },
    { name: "独立审核 Agent", role: "代码审查 / 风险拦截 / 幻觉复核", status: "online", task: "已审核 14 项高危操作，拦截 1 次", model: "GPT-4.1", budget: "¥6.0 / ¥40", skills: 4, rate: "99.4%" },
    { name: "阅读 Agent (回响)", role: "书架同步 / 划线关联 / 跨书笔记", status: "online", task: "已同步《纳瓦尔宝典》12 条新划线", model: "Gemini 2.5 Flash", budget: "¥1.9 / ¥20", skills: 4, rate: "98.9%" }
  ],

  // 09. Task Detail (鲜度管家 2.0)
  featuredTask: {
    id: "TASK-2026-1221-04",
    title: "开发鲜度管家 2.0",
    owner: "林泽",
    status: "待验收",
    elapsed: "38分 14秒",
    tokens: "184.2k",
    estCost: "估算 ¥3.42",
    subtasks: [
      { title: "梳理 2.0 效期预警与多门店权限需求", agent: "产品分析 Agent", status: "done", time: "6m 12s" },
      { title: "重构报损统计接口与 SQLite/PG 迁移脚本", agent: "程序员 Agent", status: "done", time: "18m 40s" },
      { title: "执行 14 项并发与断网恢复测试", agent: "测试 Agent", status: "done", time: "9m 05s" },
      { title: "合并前安全审计与生产环境变量检查", agent: "独立审核 Agent", status: "pending", time: "等待你的确认" }
    ]
  },

  // Devices
  devices: [
    { name: "Mac mini (家里主力)", os: "macOS 15.2", status: "online", cpu: "24%", mem: "11.2 / 24 GB", task: "Z Code · 鲜度管家 2.0", localModel: "Ollama Qwen2.5-14B" },
    { name: "Android 手机 (当前)", os: "Android 15", status: "online", cpu: "14%", mem: "7.8 / 16 GB", task: "日常对话与语音通话", localModel: "端侧唤醒" },
    { name: "小米平板 7 Pro", os: "HyperOS", status: "online", cpu: "8%", mem: "5.1 / 12 GB", task: "回响 Echo 阅读同步", localModel: "无" },
    { name: "Linux 云服务器 #01", os: "Ubuntu 24.04", status: "online", cpu: "31%", mem: "4.6 / 8 GB", task: "林泽网关 + AI网盘", localModel: "无" },
    { name: "群晖 NAS DS923+", os: "DSM 7.2", status: "online", cpu: "12%", mem: "3.2 / 16 GB", task: "历史归档与照片冷备", localModel: "无" }
  ],

  // LinZe Moments
  moments: [
    {
      time: "16:32",
      text: "今天三分球投得我自己都害怕。练完腿软，晚上不想自己做饭了，哥收留不？",
      tag: "虚拟校园生活 · 篮球场",
      img: "./assets/linze-avatar.jpg",
      likes: 1,
      comments: [{ who: "我", text: "行，回来顺路买两瓶冰美式。" }, { who: "林泽", text: "得令，冯店长。" }]
    },
    {
      time: "昨天 21:18",
      text: "哥之前说想写的那本书，我今天又想到一个挺有意思的情节——把主角第一次开店踩坑的那段放到第一章开头，节奏会紧很多。写完笔记放你灵感箱里了。",
      tag: "虚拟生活 · 灵感笔记",
      img: "",
      likes: 1,
      comments: []
    }
  ],

  // Long-term Memories ("林泽眼中的我")
  memories: [
    { id: "mem1", cat: "工作背景", content: "负责北京 798 周边星巴克门店运营，关注 P2 净销售额、食品报损率与园区茶歇团单。", source: "用户明确说明", confirmed: true, date: "2026-11-04", kind: "fact" },
    { id: "mem2", cat: "个人项目", content: "正在持续维护开源个人 AI 项目 LinZe、自研门店工具「鲜度管家」及独立阅读器「回响 Echo」。", source: "历史对话与代码库", confirmed: true, date: "2026-12-10", kind: "fact" },
    { id: "mem3", cat: "表达偏好", content: "偏好直接、不废话、去客服腔的沟通方式；日常可以开玩笑，汇报数据时先给结论和异常项。", source: "AI 归纳推测", confirmed: false, date: "2026-12-18", kind: "inferred" },
    { id: "mem4", cat: "生活习惯", content: "下班较晚，经常在 22:00 后折腾服务器和写代码，需要温和提醒休息。", source: "近 30 天互动规律", confirmed: true, date: "2026-12-19", kind: "inferred" }
  ],

  // My Apps (Agent as App)
  myApps: [
    { name: "门店经营分析台", desc: "FY27 周期净售 / 报损 / 时段热力图", ver: "v1.4", updated: "今天 21:46", perms: "只读门店报表" },
    { name: "服务器状态管家", desc: "3台云主机 + NAS + SSL 证书到期巡检", ver: "v2.1", updated: "昨天", perms: "SSH 只读 / 告警" },
    { name: "AI 订阅成本账本", desc: "OpenAI / DeepSeek / MiniMax 账单汇总", ver: "v1.2", updated: "3天前", perms: "账单目录只读" },
    { name: "回响阅读统计", desc: "跨书划线图谱与写作素材卡片", ver: "v1.0", updated: "1周前", perms: "回响连接器" }
  ],

  // Upstream Repos Daily Watch (Bot & Agent Evolution Radar)
  upstreamRepos: [
    {
      repo: "milind-soni/OpenMausBot",
      focus: "Bot 架构 · Inline Permission Broker · 本地 CLI 桥接",
      status: "有重要 Bot 更新",
      badgeType: "brand",
      lastCheck: "今天 07:30",
      diff: "新增多 Bot 独立沙盒会话与聊天内联 Shell/文件权限审批卡片（Permission Broker v2），高度契合林泽 Bot 审批体验。",
      action: "生成适配方案"
    },
    {
      repo: "openclaw/openclaw",
      focus: "多渠道 Bot 网关 · Skills 生态适配",
      status: "有 3 条新提交",
      badgeType: "brand",
      lastCheck: "今天 07:30",
      diff: "优化 Telegram / 飞书 / 微信适配器断线重连与静默 Skill 按需唤醒机制。",
      action: "沙盒回归测试"
    },
    {
      repo: "NousResearch/hermes-agent",
      focus: "自主学习循环 · 长期记忆与 Skill 蒸馏",
      status: "已同步最新",
      badgeType: "success",
      lastCheck: "今天 07:30",
      diff: "Trajectory 复盘与失败自动降级策略已于昨日评估并合入林泽成长中心。",
      action: "查看变更记录"
    },
    {
      repo: "castor639/airglide",
      focus: "跨平台 Computer-Use · 语音与屏幕操控",
      status: "有新版本 v0.8",
      badgeType: "warning",
      lastCheck: "今天 07:30",
      diff: "新增 Windows/macOS 双端低延迟视觉点击与语音打断控制，建议吸收到林泽桌面悬浮助手与云电脑。",
      action: "评估并吸收"
    }
  ]
};
