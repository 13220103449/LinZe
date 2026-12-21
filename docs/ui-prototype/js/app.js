/* ==========================================================================
   LinZe 林泽 — Interactive Prototype Engine & State Manager
   ========================================================================== */

(function () {
  const state = {
    theme: "light", // light | dark
    platform: "mobile", // mobile | desktop | tablet | widgets | design-system
    mobileScreen: "chat-daily",
    desktopRightPanel: "browser",
    linzeSubTab: "profile",
    meSubTab: "memory",
    plusDrawerOpen: false,
    dailyAnalysisOpen: true,
    pendingUploads: [],
    extraMessages: [],
    draftText: "",
    callMode: "voice",
    callMuted: false,
    callSeconds: 198,
    voiceCallImgReady: true,
    floatingHelperOpen: false,
    activeFlow: null,
    toast: null
  };

  let callTimer = null;
  let toastTimer = null;

  const mobileIndexGroups = [
    {
      title: "核心聊天体验 (01–04)",
      items: [
        { id: "chat-daily", label: "01. 日常聊天首页" },
        { id: "chat-work", label: "02. 专业工作聊天" },
        { id: "chat-multimodal", label: "03. 多模态输入与上传" },
        { id: "voice-call", label: "04. 实时语音 / 视频通话" },
        { id: "chat-welcome", label: "空白新对话欢迎页" }
      ]
    },
    {
      title: "陪伴与主动智能 (05–06)",
      items: [
        { id: "linze", label: "05. 林泽个人主页与动态" },
        { id: "today", label: "06. 今天智能简报" }
      ]
    },
    {
      title: "专业智能体工作系统 (07–09)",
      items: [
        { id: "workbench", label: "07. 智能工作台" },
        { id: "agents", label: "08. 多 Agent 团队管理" },
        { id: "task-detail", label: "09. 任务执行详情" },
        { id: "chat-mac-remote", label: "跨设备远程控 Mac mini" }
      ]
    },
    {
      title: "应用、记忆与安全",
      items: [
        { id: "my-apps", label: "我的应用 (Agent as App)" },
        { id: "growth", label: "林泽成长中心" },
        { id: "echo", label: "回响 Echo 阅读集成" },
        { id: "approval", label: "授权与审批中心" },
        { id: "me", label: "我的：记忆 / 模型 / 成本" }
      ]
    }
  ];

  const flows = [
    { id: "A", label: "流程A：日常聊天→语音电话", run: () => { state.platform = "mobile"; state.mobileScreen = "voice-call"; state.callMode = "voice"; } },
    { id: "B", label: "流程B：Excel上传→派单分析", run: () => { state.platform = "mobile"; state.mobileScreen = "chat-work"; } },
    { id: "C", label: "流程C：手机控 Mac mini (Z Code)", run: () => { state.platform = "mobile"; state.mobileScreen = "chat-mac-remote"; } },
    { id: "D", label: "流程D：主动商机→确认执行", run: () => { state.platform = "mobile"; state.mobileScreen = "today"; } },
    { id: "E", label: "流程E：自然语言生成应用", run: () => { state.platform = "mobile"; state.mobileScreen = "my-apps"; } },
    { id: "F", label: "流程F：成长中心→新技能验收", run: () => { state.platform = "mobile"; state.mobileScreen = "growth"; } },
    { id: "G", label: "流程G：长期记忆纠错与撤权", run: () => { state.platform = "mobile"; state.mobileScreen = "me"; state.meSubTab = "memory"; } },
    { id: "H", label: "流程H：手机无缝切桌面端", run: () => { state.platform = "desktop"; state.desktopRightPanel = "browser"; } },
    { id: "I", label: "流程I：回响阅读同步分析", run: () => { state.platform = "mobile"; state.mobileScreen = "echo"; } },
    { id: "J", label: "流程J：上游4仓库每日追踪(Bot)", run: () => { state.platform = "mobile"; state.mobileScreen = "growth"; } }
  ];

  function showToast(msg) {
    state.toast = msg;
    renderToast();
    clearTimeout(toastTimer);
    toastTimer = setTimeout(() => {
      state.toast = null;
      renderToast();
    }, 2600);
  }

  function renderToast() {
    const el = document.getElementById("linzeToast");
    if (!el) return;
    if (!state.toast) {
      el.style.display = "none";
      return;
    }
    el.textContent = state.toast;
    el.style.display = "block";
  }

  function syncCallTimer() {
    clearInterval(callTimer);
    if (state.platform === "mobile" && state.mobileScreen === "voice-call") {
      callTimer = setInterval(() => {
        state.callSeconds += 1;
        render();
      }, 1000);
    }
  }

  function sendMobileMsg() {
    const input = document.getElementById("mobileChatInput");
    const val = (input ? input.value : state.draftText).trim();
    if (!val) return;
    state.extraMessages.push({ id: "u-" + Date.now(), sender: "user", text: val });
    state.extraMessages.push({
      id: "a-" + Date.now(),
      sender: "ai",
      text: `行，哥，「${val}」这事我记下了。我先按你的习惯拆一下步骤，需要调用电脑或发外部消息前会先找你确认。`
    });
    state.draftText = "";
    state.plusDrawerOpen = false;
    state.mobileScreen = "chat-daily";
    render();
    const body = document.querySelector(".mobile-body");
    if (body) body.scrollTop = body.scrollHeight;
  }

  function render() {
    document.documentElement.setAttribute("data-theme", state.theme);
    const I = window.LinZeIcons;

    const app = document.getElementById("app");
    let stageHtml = "";

    if (state.platform === "mobile") {
      stageHtml = `
        <div class="mobile-stage-wrap">
          <aside class="mobile-screen-index" aria-label="移动端页面目录">
            ${mobileIndexGroups.map(g => `
              <div class="screen-idx-group">
                <div class="screen-idx-title">${g.title}</div>
                ${g.items.map(it => `
                  <button class="screen-idx-btn ${state.mobileScreen === it.id ? 'active' : ''}" data-mobile-screen="${it.id}">
                    <span>${it.label}</span>
                  </button>
                `).join("")}
              </div>
            `).join("")}
          </aside>

          <div class="android-device">
            ${window.LinZeMobileScreens.render(state)}
          </div>
        </div>
      `;
    } else if (state.platform === "desktop") {
      stageHtml = window.LinZeDesktopTablet.renderDesktop(state);
    } else if (state.platform === "tablet") {
      stageHtml = window.LinZeDesktopTablet.renderTablet(state);
    } else if (state.platform === "widgets") {
      stageHtml = window.LinZeDesktopTablet.renderWidgets();
    } else {
      stageHtml = window.LinZeDesktopTablet.renderDesignSystem();
    }

    app.innerHTML = `
      <div class="studio-shell">
        <header class="studio-topbar">
          <div class="studio-brand">
            <div class="studio-logo-mark">LZ</div>
            <div>
              <div class="studio-title">LinZe 林泽 · 全平台高保真产品设计</div>
              <div class="studio-sub">Personal AI Companion & Autonomous Agent · 商业发布水准原型</div>
            </div>
          </div>

          <nav class="studio-nav" aria-label="平台切换">
            <button class="studio-nav-btn ${state.platform === 'mobile' ? 'active' : ''}" data-platform="mobile">Android 手机 (390×844)</button>
            <button class="studio-nav-btn ${state.platform === 'desktop' ? 'active' : ''}" data-platform="desktop">桌面 Web / 客户端</button>
            <button class="studio-nav-btn ${state.platform === 'tablet' ? 'active' : ''}" data-platform="tablet">Android 平板三栏</button>
            <button class="studio-nav-btn ${state.platform === 'widgets' ? 'active' : ''}" data-platform="widgets">小组件与通知</button>
            <button class="studio-nav-btn ${state.platform === 'design-system' ? 'active' : ''}" data-platform="design-system">Design System</button>
          </nav>

          <div class="studio-actions">
            <button class="btn btn-sm btn-secondary" data-action="toggle-theme">
              ${state.theme === 'light' ? I.moon : I.sun}
              <span>${state.theme === 'light' ? '深色主题' : '浅色主题'}</span>
            </button>
          </div>
        </header>

        <div class="studio-flow-bar">
          <span class="flow-label">核心交互流程演示：</span>
          ${flows.map(f => `
            <button class="flow-pill ${state.activeFlow === f.id ? 'active' : ''}" data-flow="${f.id}">${f.label}</button>
          `).join("")}
        </div>

        <main class="studio-stage">
          ${stageHtml}
        </main>
      </div>
      <div id="linzeToast" style="display:none;position:fixed;bottom:24px;left:50%;transform:translateX(-50%);background:#17181C;color:#FFFFFF;padding:10px 18px;border-radius:999px;font-size:13px;font-weight:500;box-shadow:var(--shadow-lg);z-index:999;"></div>
    `;
    renderToast();
  }

  document.addEventListener("click", (e) => {
    const btn = e.target.closest("[data-platform], [data-mobile-screen], [data-mobile-tab], [data-desktop-right], [data-linze-sub], [data-me-sub], [data-flow], [data-action]");
    if (!btn) return;

    if (btn.dataset.platform) {
      state.platform = btn.dataset.platform;
      if (btn.dataset.mobileScreen) state.mobileScreen = btn.dataset.mobileScreen;
      syncCallTimer();
      render();
      return;
    }

    if (btn.dataset.mobileScreen) {
      state.platform = "mobile";
      state.mobileScreen = btn.dataset.mobileScreen;
      state.plusDrawerOpen = btn.dataset.mobileScreen === "chat-multimodal";
      syncCallTimer();
      render();
      return;
    }

    if (btn.dataset.mobileTab) {
      const map = { chat: "chat-daily", today: "today", linze: "linze", workbench: "workbench", me: "me" };
      state.mobileScreen = map[btn.dataset.mobileTab] || "chat-daily";
      state.plusDrawerOpen = false;
      syncCallTimer();
      render();
      return;
    }

    if (btn.dataset.desktopRight) {
      state.desktopRightPanel = btn.dataset.desktopRight;
      render();
      return;
    }

    if (btn.dataset.linzeSub) {
      state.linzeSubTab = btn.dataset.linzeSub;
      render();
      return;
    }

    if (btn.dataset.meSub) {
      state.meSubTab = btn.dataset.meSub;
      render();
      return;
    }

    if (btn.dataset.flow) {
      const f = flows.find(x => x.id === btn.dataset.flow);
      if (f) {
        state.activeFlow = f.id;
        f.run();
        syncCallTimer();
        render();
        showToast("已切换至 " + f.label);
      }
      return;
    }

    const action = btn.dataset.action;
    if (action === "toggle-theme") {
      state.theme = state.theme === "light" ? "dark" : "light";
      render();
    } else if (action === "toggle-plus") {
      state.plusDrawerOpen = !state.plusDrawerOpen;
      render();
    } else if (action === "plus-pick") {
      showToast("已选择输入工具：" + btn.dataset.label);
    } else if (action === "toggle-daily-analysis") {
      state.dailyAnalysisOpen = !state.dailyAnalysisOpen;
      render();
    } else if (action === "open-voice-call") {
      state.platform = "mobile";
      state.mobileScreen = "voice-call";
      state.callMode = "voice";
      syncCallTimer();
      render();
    } else if (action === "open-video-call") {
      state.platform = "mobile";
      state.mobileScreen = "voice-call";
      state.callMode = "video";
      syncCallTimer();
      render();
    } else if (action === "toggle-call-mode") {
      state.callMode = state.callMode === "voice" ? "video" : "voice";
      render();
    } else if (action === "toggle-mute") {
      state.callMuted = !state.callMuted;
      render();
    } else if (action === "send-mobile-msg") {
      sendMobileMsg();
    } else if (action === "today-action") {
      showToast("林泽已收到：" + btn.dataset.label);
    } else if (action === "toggle-floating-helper") {
      state.floatingHelperOpen = !state.floatingHelperOpen;
      render();
    } else if (action === "show-toast") {
      showToast(btn.dataset.toast || "操作已完成");
    } else if (action === "switch-platform") {
      state.platform = btn.dataset.platform || "desktop";
      if (btn.dataset.mobileScreen) state.mobileScreen = btn.dataset.mobileScreen;
      syncCallTimer();
      render();
    }
  });

  document.addEventListener("keydown", (e) => {
    if (e.key === "Enter" && document.activeElement && document.activeElement.id === "mobileChatInput") {
      e.preventDefault();
      sendMobileMsg();
    }
  });

  render();
})();
