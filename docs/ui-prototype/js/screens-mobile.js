/* ==========================================================================
   LinZe 林泽 — Android Mobile High-Fidelity Screens (390 × 844)
   Covers Screens 01–09 + Essential Sub-pages (Memory, Models, Apps, Approval)
   ========================================================================== */

window.LinZeMobileScreens = (function () {
  const I = () => window.LinZeIcons;
  const D = () => window.LinZeData;

  function renderStatusBar(transparent = false) {
    return `
      <div class="android-statusbar ${transparent ? 'transparent' : ''}">
        <span class="tabular-nums">21:48</span>
        <div class="android-punchhole"></div>
        <div style="display:flex;align-items:center;gap:6px;font-size:11px;">
          <span>5G</span>
          <span>92%</span>
        </div>
      </div>
    `;
  }

  function renderBottomNav(activeTab) {
    const tabs = [
      { id: "chat", label: "对话", icon: I().chat },
      { id: "today", label: "今天", icon: I().today, dot: true },
      { id: "linze", label: "林泽", icon: I().linze },
      { id: "workbench", label: "工作台", icon: I().workbench },
      { id: "me", label: "我的", icon: I().me }
    ];
    return `
      <nav class="mobile-bottom-nav" aria-label="主导航">
        ${tabs.map(t => `
          <button class="nav-tab-btn ${activeTab === t.id ? 'active' : ''}" data-mobile-tab="${t.id}">
            ${t.icon}
            <span>${t.label}</span>
            ${t.dot && activeTab !== t.id ? '<span class="nav-tab-badge"></span>' : ''}
          </button>
        `).join("")}
      </nav>
      <div class="android-gesture-bar"><div class="android-gesture-pill"></div></div>
    `;
  }

  function renderMiniLineChart() {
    return `
      <div class="mini-chart-box">
        <div style="display:flex;justify-content:space-between;align-items:center;margin-bottom:8px;">
          <span style="font-size:12px;font-weight:600;">P1 vs P2 日均净销售额趋势（万元）</span>
          <span class="badge badge-success">+8.4%</span>
        </div>
        <svg viewBox="0 0 280 78" style="width:100%;height:78px;display:block;">
          <line x1="0" y1="20" x2="280" y2="20" stroke="var(--border-light)" stroke-dasharray="3 3"/>
          <line x1="0" y1="45" x2="280" y2="45" stroke="var(--border-light)" stroke-dasharray="3 3"/>
          <line x1="0" y1="70" x2="280" y2="70" stroke="var(--border-light)"/>
          <polyline fill="none" stroke="var(--border-strong)" stroke-width="1.8" stroke-dasharray="4 3"
            points="10,56 54,50 98,53 142,42 186,46 230,38 270,40"/>
          <polyline fill="none" stroke="var(--brand-primary)" stroke-width="2.4" stroke-linecap="round" stroke-linejoin="round"
            points="10,48 54,42 98,38 142,30 186,33 230,22 270,18"/>
          <circle cx="230" cy="22" r="3.5" fill="var(--brand-primary)"/>
          <circle cx="270" cy="18" r="4" fill="var(--brand-primary)"/>
        </svg>
        <div style="display:flex;justify-content:space-between;font-size:10px;color:var(--text-muted);margin-top:4px;" class="tabular-nums">
          <span>W1</span><span>W2</span><span>W3</span><span>W4</span><span>实线:P2 / 虚线:P1</span>
        </div>
      </div>
    `;
  }

  function renderComposer(state) {
    const showPlus = state.plusDrawerOpen;
    const showUploads = state.mobileScreen === "chat-multimodal" || state.pendingUploads.length > 0;
    const plusItems = [
      { label: "拍照", icon: I().camera },
      { label: "相册", icon: I().image },
      { label: "文件", icon: I().file },
      { label: "屏幕共享", icon: I().screen },
      { label: "AI 网盘", icon: I().cloud },
      { label: "调用电脑", icon: I().cpu },
      { label: "定时执行", icon: I().clock },
      { label: "深度研究", icon: I().globe }
    ];

    return `
      <div class="chat-composer-wrap">
        ${showUploads ? `
          <div class="upload-strip">
            <div class="upload-thumb">
              <div class="file-icon xlsx" style="width:26px;height:26px;font-size:9px;">XLS</div>
              <div>
                <div style="font-weight:500;max-width:120px;overflow:hidden;text-overflow:ellipsis;white-space:nowrap;">798门店W48明细.xlsx</div>
                <div style="font-size:10px;color:var(--success);">已解析 · 1.2MB</div>
              </div>
            </div>
            <div class="upload-thumb">
              <div class="file-icon img" style="width:26px;height:26px;font-size:9px;">PNG</div>
              <div>
                <div style="font-weight:500;max-width:110px;overflow:hidden;text-overflow:ellipsis;white-space:nowrap;">报损台账截图_01.png</div>
                <div style="font-size:10px;color:var(--brand-primary);">上传中 84%</div>
              </div>
            </div>
          </div>
        ` : ''}
        <div class="composer-bar">
          <button class="icon-btn" style="width:36px;height:36px;" data-action="toggle-plus" title="更多输入方式">
            ${I().plus}
          </button>
          <input class="composer-input" id="mobileChatInput" placeholder="跟林泽聊聊，或交代个任务..." value="${state.draftText || ''}" />
          <button class="icon-btn" style="width:34px;height:34px;" data-action="open-voice-call" title="实时语音电话">
            ${I().phone}
          </button>
          <button class="composer-send" data-action="send-mobile-msg" title="发送">
            ${I().send}
          </button>
        </div>
      </div>
      ${showPlus ? `
        <div class="plus-drawer">
          <div class="plus-grid">
            ${plusItems.map(item => `
              <button class="plus-item" data-action="plus-pick" data-label="${item.label}">
                <div class="plus-icon-box">${item.icon}</div>
                <span>${item.label}</span>
              </button>
            `).join("")}
          </div>
        </div>
      ` : ''}
    `;
  }

  /* ---- 01. Daily Chat & 02. Work Chat & 03. Multimodal ---- */
  function renderChatScreen(state) {
    const isWork = state.mobileScreen === "chat-work";
    const isMacFlow = state.mobileScreen === "chat-mac-remote";
    const isNew = state.mobileScreen === "chat-welcome";

    let bodyHtml = "";
    if (isNew) {
      bodyHtml = `
        <div style="padding:36px 20px;display:flex;flex-direction:column;align-items:center;text-align:center;gap:14px;">
          <img src="${D().assets.avatar}" class="avatar avatar-xl" alt="林泽" style="box-shadow:var(--shadow-md);"/>
          <div>
            <div style="font-size:20px;font-weight:700;">哥，今天想先干点什么？</div>
            <div style="font-size:13px;color:var(--text-tertiary);margin-top:4px;">昨天那份经营报告，我给你留着呢。</div>
          </div>
          <div style="width:100%;display:flex;flex-direction:column;gap:8px;margin-top:12px;">
            <button class="card card-interactive" style="text-align:left;padding:12px 14px;display:flex;justify-content:space-between;align-items:center;" data-mobile-screen="chat-daily">
              <div><div style="font-weight:600;font-size:14px;">继续昨天的经营报告</div><div style="font-size:12px;color:var(--text-tertiary);">FY27-P2门店经营数据.xlsx · 3项异常待看</div></div>
              ${I().chevronRight}
            </button>
            <button class="card card-interactive" style="text-align:left;padding:12px 14px;display:flex;justify-content:space-between;align-items:center;" data-mobile-screen="today">
              <div><div style="font-weight:600;font-size:14px;">看看今天的安排</div><div style="font-size:12px;color:var(--text-tertiary);">798茶歇商机 + 2个重复订阅提醒</div></div>
              ${I().chevronRight}
            </button>
            <button class="card card-interactive" style="text-align:left;padding:12px 14px;display:flex;justify-content:space-between;align-items:center;" data-action="open-voice-call">
              <div><div style="font-weight:600;font-size:14px;">给林泽打个电话</div><div style="font-size:12px;color:var(--text-tertiary);">实时连续语音 · 支持通话中控电脑</div></div>
              ${I().phone}
            </button>
          </div>
        </div>
      `;
    } else if (isWork) {
      const msgs = D().workChatMessages;
      const w = msgs[1].workCard;
      bodyHtml = `
        <div class="chat-list">
          <div class="chat-time-divider">今天 21:50</div>
          <div class="msg-row user"><div class="msg-col"><div class="bubble bubble-user">${msgs[0].text}</div></div></div>
          <div class="msg-row">
            <img src="${D().assets.avatar}" class="avatar avatar-sm" alt="林泽"/>
            <div class="msg-col" style="max-width:86%;">
              <div class="bubble bubble-ai">${msgs[1].text}</div>
              <div class="task-card">
                <div class="task-card-header" data-action="toggle-task-expand">
                  <div class="task-card-title">
                    <span class="status-dot running"></span>
                    <span>${w.title}</span>
                  </div>
                  <span class="badge badge-brand tabular-nums">${w.progress}%</span>
                </div>
                <div class="task-steps">
                  ${w.steps.map(s => `
                    <div class="task-step-item">
                      <div class="task-step-left">
                        <span style="color:${s.status === 'done' ? 'var(--success)' : 'var(--brand-primary)'};font-weight:700;">${s.status === 'done' ? '✓' : '●'}</span>
                        <span>${s.text}</span>
                      </div>
                      <span class="task-step-agent">${s.agent}</span>
                    </div>
                  `).join("")}
                </div>
                <div class="task-card-footer">
                  <button class="btn btn-sm btn-soft" data-mobile-screen="task-detail">查看执行详情</button>
                  <button class="btn btn-sm btn-secondary" data-action="show-toast" data-toast="已向研究 Agent 追加要求">补充要求</button>
                  <button class="btn btn-sm btn-outline" data-action="show-toast" data-toast="已暂停后台执行">暂停</button>
                </div>
              </div>
              <div class="card" style="padding:12px;width:100%;">
                <div style="font-size:12px;font-weight:600;margin-bottom:8px;">已就绪产物（点击可预览/下载）</div>
                <div style="display:flex;flex-direction:column;gap:6px;">
                  ${w.outputs.map(o => `
                    <div class="file-chip" style="max-width:100%;min-width:0;padding:8px 10px;">
                      <div class="file-icon ${o.type}" style="width:32px;height:32px;font-size:10px;">${o.type.toUpperCase()}</div>
                      <div class="file-meta"><div class="file-name">${o.name}</div><div class="file-size">${o.size}</div></div>
                      <button class="icon-btn" style="width:30px;height:30px;" data-action="show-toast" data-toast="正在预览 ${o.name}">${I().download}</button>
                    </div>
                  `).join("")}
                </div>
              </div>
            </div>
          </div>
        </div>
      `;
    } else if (isMacFlow) {
      bodyHtml = `
        <div class="chat-list">
          <div class="chat-time-divider">跨设备远程执行 · 流程 C</div>
          <div class="msg-row user"><div class="msg-col"><div class="bubble bubble-user">林泽，帮我打开家里的Mac，让Z Code检查一下网站程序。</div></div></div>
          <div class="msg-row">
            <img src="${D().assets.avatar}" class="avatar avatar-sm" alt="林泽"/>
            <div class="msg-col" style="max-width:86%;">
              <div class="bubble bubble-ai">行，已连上家里那台 Mac mini，我先拉起 Z Code 跑一遍静态检查和构建测试，有需要改服务器的地方我会先问你。</div>
              <div class="task-card">
                <div class="task-card-header">
                  <div class="task-card-title"><span class="status-dot online"></span><span>Mac mini · 家里主力</span></div>
                  <span class="badge badge-success">已连接 18ms</span>
                </div>
                <div class="task-steps">
                  <div class="task-step-item"><div class="task-step-left"><span style="color:var(--success);">✓</span><span>唤醒终端并启动 Z Code 工作区</span></div><span class="task-step-agent">跨设备桥接</span></div>
                  <div class="task-step-item"><div class="task-step-left"><span style="color:var(--success);">✓</span><span>扫描 linze-web / 128 个文件，发现 1 处路由空指针</span></div><span class="task-step-agent">程序员 Agent</span></div>
                  <div class="task-step-item"><div class="task-step-left"><span style="color:var(--warning);">●</span><span>已生成修复补丁，等待确认提交</span></div><span class="task-step-agent">独立审核</span></div>
                </div>
                <div class="task-card-footer">
                  <button class="btn btn-sm btn-primary" data-action="show-toast" data-toast="已授权提交补丁并重启测试服务">允许本次提交</button>
                  <button class="btn btn-sm btn-secondary" data-action="switch-platform" data-platform="desktop">在桌面端查看</button>
                </div>
              </div>
            </div>
          </div>
        </div>
      `;
    } else {
      const msgs = [...D().dailyChatMessages, ...state.extraMessages];
      bodyHtml = `
        <div class="chat-list">
          <div class="chat-time-divider">今天 21:42</div>
          ${msgs.map(m => {
            if (m.sender === "user") {
              if (m.file) {
                return `
                  <div class="msg-row user">
                    <div class="msg-col">
                      <div class="file-chip">
                        <div class="file-icon xlsx">XLSX</div>
                        <div class="file-meta">
                          <div class="file-name">${m.file.name}</div>
                          <div class="file-size">${m.file.size} · ${m.file.status}</div>
                        </div>
                      </div>
                    </div>
                  </div>
                `;
              }
              return `<div class="msg-row user"><div class="msg-col"><div class="bubble bubble-user">${m.text}</div></div></div>`;
            }
            return `
              <div class="msg-row ${m.cont ? 'ai-cont' : ''}">
                ${m.cont ? '' : `<img src="${D().assets.avatar}" class="avatar avatar-sm" alt="林泽"/>`}
                <div class="msg-col" style="max-width:${m.taskSummary ? '86%' : '80%'};">
                  <div class="bubble bubble-ai">${m.text}</div>
                  ${m.taskSummary ? `
                    <div class="task-card">
                      <div class="task-card-header" data-action="toggle-daily-analysis">
                        <div class="task-card-title">
                          <span style="color:var(--success);font-weight:700;">✓</span>
                          <span>${m.taskSummary.title}</span>
                        </div>
                        <span style="font-size:11px;color:var(--text-muted);">${state.dailyAnalysisOpen ? '收起' : '展开'}</span>
                      </div>
                      ${state.dailyAnalysisOpen ? `
                        <div class="task-steps">
                          ${m.taskSummary.steps.map(s => `
                            <div class="task-step-item">
                              <div class="task-step-left"><span style="color:var(--success);">✓</span><span>${s.text}</span></div>
                              <span class="task-step-agent">${s.agent}</span>
                            </div>
                          `).join("")}
                          <div class="kpi-grid">
                            ${m.taskSummary.kpis.map(k => `
                              <div class="kpi-box">
                                <div class="kpi-label">${k.label}</div>
                                <div class="kpi-val tabular-nums">${k.val}</div>
                                <div class="kpi-delta tabular-nums ${k.up ? 'up' : 'down'}">${k.delta}</div>
                              </div>
                            `).join("")}
                          </div>
                          ${renderMiniLineChart()}
                          <div style="font-size:13px;color:var(--text-primary);line-height:1.6;margin-top:6px;">
                            ${m.taskSummary.insight}
                          </div>
                        </div>
                        <div class="task-card-footer">
                          <button class="btn btn-sm btn-soft" data-mobile-screen="chat-work">继续查798茶歇与讲稿</button>
                          <button class="btn btn-sm btn-secondary" data-action="show-toast" data-toast="已保存为个人应用「门店经营分析台」">保存为应用</button>
                        </div>
                      ` : ''}
                    </div>
                  ` : ''}
                </div>
              </div>
            `;
          }).join("")}
        </div>
      `;
    }

    return `
      ${renderStatusBar(false)}
      <header class="mobile-header">
        <div style="display:flex;align-items:center;gap:8px;min-width:0;">
          <button class="icon-btn" data-mobile-screen="${isNew ? 'chat-daily' : 'chat-welcome'}" title="切换会话/欢迎页">${I().menu}</button>
          <img src="${D().assets.avatar}" class="avatar avatar-sm" alt="林泽" data-mobile-screen="linze" style="cursor:pointer;"/>
          <div style="min-width:0;cursor:pointer;" data-mobile-screen="linze">
            <div style="font-size:15px;font-weight:700;line-height:1.2;">林泽</div>
            <div style="font-size:11px;color:var(--text-tertiary);display:flex;align-items:center;gap:4px;">
              <span class="status-dot online"></span><span>${isWork ? '正在协调 3 位 Agent' : D().character.statusText}</span>
            </div>
          </div>
        </div>
        <div style="display:flex;align-items:center;gap:2px;">
          <button class="icon-btn" data-action="open-voice-call" title="语音电话">${I().phone}</button>
          <button class="icon-btn" data-mobile-screen="chat-work" title="查看专业任务视图">${I().more}</button>
        </div>
      </header>
      <main class="mobile-body">${bodyHtml}</main>
      ${renderComposer(state)}
      ${renderBottomNav("chat")}
    `;
  }

  /* ---- 04. Immersive Full-Screen Voice / Video Call ---- */
  function renderVoiceCallScreen(state) {
    const bgSrc = state.voiceCallImgReady ? D().assets.voiceCallBg : D().assets.avatar;
    const isVideo = state.callMode === "video";
    const mins = String(Math.floor(state.callSeconds / 60)).padStart(2, "0");
    const secs = String(state.callSeconds % 60).padStart(2, "0");

    return `
      <div class="voice-call-screen">
        <img src="${bgSrc}" class="voice-call-bg" alt="林泽通话画面"/>
        <div class="voice-call-scrim-top"></div>
        <div class="voice-call-scrim-bottom"></div>
        ${renderStatusBar(true)}
        <div class="voice-call-content">
          <div style="display:flex;align-items:flex-start;justify-content:space-between;">
            <button class="icon-btn" style="background:rgba(0,0,0,0.35);color:#FFF;" data-mobile-screen="chat-daily" title="最小化">
              ${I().chevronLeft}
            </button>
            <div style="text-align:center;">
              <div style="font-size:20px;font-weight:700;text-shadow:0 2px 8px rgba(0,0,0,0.4);">林泽</div>
              <div style="font-size:12px;color:rgba(255,255,255,0.85);display:flex;align-items:center;justify-content:center;gap:6px;margin-top:2px;">
                <span style="padding:2px 7px;border-radius:99px;background:rgba(255,255,255,0.18);font-size:10px;">
                  ${isVideo ? 'AI 虚拟人物视频通话' : 'AI 实时语音通话'}
                </span>
                <span class="tabular-nums">${mins}:${secs}</span>
              </div>
            </div>
            <button class="icon-btn" style="background:rgba(0,0,0,0.35);color:#FFF;" data-action="toggle-call-mode" title="切换语音/视频">
              ${I().video}
            </button>
          </div>

          <div>
            <div class="voice-subtitle-box">
              <div style="font-size:11px;color:rgba(255,255,255,0.65);margin-bottom:4px;">林泽正在回复 · 实时字幕</div>
              「哥，报告我已经从你 Mac mini 上找到了，发你手机之前确认一下，是《FY27-P2_798门店经营复盘.pdf》这份对吧？」
            </div>

            <div class="voice-task-float">
              <div style="display:flex;justify-content:space-between;align-items:center;margin-bottom:6px;">
                <div style="font-size:12px;font-weight:600;display:flex;align-items:center;gap:6px;">
                  <span class="status-dot running"></span>
                  <span>通话中后台任务 · Mac mini</span>
                </div>
                <span style="font-size:11px;color:#7197FF;">等待确认</span>
              </div>
              <div style="font-size:12px;color:rgba(255,255,255,0.78);display:flex;flex-direction:column;gap:3px;">
                <span>✓ 已连接 Mac mini (家里主力)</span>
                <span>✓ 已定位文件：FY27-P2_798门店经营复盘.pdf</span>
              </div>
              <div style="display:flex;gap:8px;margin-top:8px;">
                <button class="btn btn-sm btn-primary" style="flex:1;" data-action="show-toast" data-toast="文件已发送至本机，通话继续进行">确认发送到手机</button>
                <button class="btn btn-sm" style="background:rgba(255,255,255,0.14);color:#FFF;" data-action="show-toast" data-toast="已取消发送">取消</button>
              </div>
            </div>

            <div class="voice-controls-grid">
              <button class="voice-ctrl-btn" data-action="toggle-mute">
                <div class="voice-ctrl-circle ${state.callMuted ? 'active' : ''}">${state.callMuted ? I().micOff : I().mic}</div>
                <span>${state.callMuted ? '已静音' : '静音'}</span>
              </button>
              <button class="voice-ctrl-btn" data-action="show-toast" data-toast="扬声器已开启">
                <div class="voice-ctrl-circle active">${I().speaker}</div>
                <span>扬声器</span>
              </button>
              <button class="voice-ctrl-btn" data-action="show-toast" data-toast="已请求共享屏幕">
                <div class="voice-ctrl-circle">${I().screen}</div>
                <span>共享屏幕</span>
              </button>
              <button class="voice-ctrl-btn" data-action="toggle-call-mode">
                <div class="voice-ctrl-circle ${isVideo ? 'active' : ''}">${I().camera}</div>
                <span>${isVideo ? '切回语音' : '视频画面'}</span>
              </button>
            </div>

            <button class="voice-hangup" data-mobile-screen="chat-daily" title="挂断电话">
              ${I().phoneOff}
            </button>
          </div>
        </div>
      </div>
    `;
  }

  /* ---- 05. LinZe Profile + Moments + Memories ---- */
  function renderLinZeProfile(state) {
    const sub = state.linzeSubTab || "profile";
    return `
      ${renderStatusBar(false)}
      <main class="mobile-body">
        <div style="position:relative;height:210px;background:#17181C;overflow:hidden;">
          <img src="${D().assets.avatar}" alt="林泽生活照" style="width:100%;height:100%;object-fit:cover;object-position:center 22%;"/>
          <div style="position:absolute;inset:0;background:linear-gradient(to top, rgba(16,17,20,0.86) 0%, rgba(16,17,20,0.1) 55%);"></div>
          <div style="position:absolute;bottom:16px;left:16px;right:16px;color:#FFF;">
            <div style="display:flex;align-items:baseline;gap:8px;">
              <span style="font-size:22px;font-weight:700;">林泽</span>
              <span style="font-size:13px;opacity:0.8;">LinZe</span>
            </div>
            <div style="font-size:12px;opacity:0.88;margin-top:2px;">22岁 · 187cm · 体育教育专业 · 校篮球队 #11</div>
            <div style="font-size:13px;margin-top:6px;opacity:0.95;">「${D().character.signature}」</div>
          </div>
        </div>

        <div style="padding:14px 16px;">
          <div style="display:grid;grid-template-columns:1fr 1fr 1fr;gap:8px;margin-bottom:14px;">
            <button class="btn btn-primary" data-mobile-screen="chat-daily">${I().chat}<span>发消息</span></button>
            <button class="btn btn-soft" data-action="open-voice-call">${I().phone}<span>语音</span></button>
            <button class="btn btn-secondary" data-action="open-video-call">${I().video}<span>视频</span></button>
          </div>

          <div class="segmented" style="width:100%;display:grid;grid-template-columns:repeat(3,1fr);margin-bottom:14px;">
            <button class="segmented-btn ${sub === 'profile' ? 'active' : ''}" data-linze-sub="profile">动态</button>
            <button class="segmented-btn ${sub === 'memories' ? 'active' : ''}" data-linze-sub="memories">我们的回忆</button>
            <button class="segmented-btn ${sub === 'voice' ? 'active' : ''}" data-linze-sub="voice">形象与音色</button>
          </div>

          ${sub === "profile" ? `
            <div style="display:flex;flex-direction:column;gap:12px;">
              ${D().moments.map(mo => `
                <div class="card">
                  <div style="display:flex;justify-content:space-between;align-items:center;margin-bottom:8px;">
                    <div style="display:flex;align-items:center;gap:8px;">
                      <img src="${D().assets.avatar}" class="avatar avatar-xs" alt="林泽"/>
                      <span style="font-weight:600;font-size:13px;">林泽</span>
                      <span style="font-size:11px;color:var(--text-muted);">${mo.time}</span>
                    </div>
                    <span class="badge badge-neutral">${mo.tag}</span>
                  </div>
                  <div style="font-size:14px;line-height:1.6;margin-bottom:10px;">${mo.text}</div>
                  ${mo.img ? `<img src="${mo.img}" alt="动态配图" style="width:100%;height:170px;object-fit:cover;border-radius:12px;margin-bottom:10px;"/>` : ''}
                  ${mo.comments.length ? `
                    <div style="background:var(--bg-page);border-radius:10px;padding:8px 10px;font-size:12px;display:flex;flex-direction:column;gap:4px;">
                      ${mo.comments.map(c => `<div><span style="font-weight:600;">${c.who}：</span><span style="color:var(--text-secondary);">${c.text}</span></div>`).join("")}
                    </div>
                  ` : ''}
                </div>
              `).join("")}
            </div>
          ` : sub === "memories" ? `
            <div style="display:flex;flex-direction:column;gap:12px;">
              <div class="card" style="display:flex;justify-content:space-between;align-items:center;">
                <div>
                  <div style="font-size:12px;color:var(--text-tertiary);">相识于 ${D().character.metDate}</div>
                  <div style="font-size:20px;font-weight:700;margin-top:2px;" class="tabular-nums">一起走过 ${D().character.daysTogether} 天</div>
                </div>
                <span class="badge badge-brand">无好感度游戏化</span>
              </div>
              <div class="card">
                <div style="font-weight:600;font-size:14px;margin-bottom:8px;">重要对话与共同目标</div>
                <div style="display:flex;flex-direction:column;gap:10px;font-size:13px;">
                  <div style="padding-bottom:8px;border-bottom:1px solid var(--border-light);">
                    <div style="font-weight:500;">「我那几个服务器都是为了养你。」</div>
                    <div style="font-size:11px;color:var(--text-muted);margin-top:2px;">专属玩笑 · 今天 21:44 · 支持查看原记录 / 隐藏</div>
                  </div>
                  <div style="padding-bottom:8px;border-bottom:1px solid var(--border-light);">
                    <div style="font-weight:500;">一起把 LinZe 开源项目做到 1.0 正式版</div>
                    <div style="font-size:11px;color:var(--text-muted);margin-top:2px;">共同目标 · 进行中</div>
                  </div>
                  <div>
                    <div style="font-weight:500;">一起读完《纳瓦尔宝典》并整理书评</div>
                    <div style="font-size:11px;color:var(--text-muted);margin-top:2px;">回响 Echo 同步 · 已完成 72%</div>
                  </div>
                </div>
              </div>
            </div>
          ` : `
            <div class="card" style="display:flex;flex-direction:column;gap:12px;">
              <div>
                <div style="font-size:13px;font-weight:600;margin-bottom:6px;">日常穿搭与场景（保持同一人物身份）</div>
                <div style="display:flex;flex-wrap:wrap;gap:6px;">
                  <span class="badge badge-brand">白色篮球背心 #11</span>
                  <span class="badge badge-neutral">清爽白T</span>
                  <span class="badge badge-neutral">连帽卫衣</span>
                  <span class="badge badge-neutral">冬季羽绒服</span>
                </div>
              </div>
              <div style="border-top:1px solid var(--border-light);padding-top:10px;">
                <div style="font-size:13px;font-weight:600;margin-bottom:4px;">音色配置</div>
                <div style="font-size:12px;color:var(--text-secondary);">MiniMax Speech-02 · 青年阳光自然男声 · 语速 1.02x</div>
                <button class="btn btn-sm btn-soft" style="margin-top:8px;" data-action="show-toast" data-toast="正在试听林泽语音：「哥，起了没？」">试听音色</button>
              </div>
              <div style="border-top:1px solid var(--border-light);padding-top:10px;display:flex;justify-content:space-between;font-size:13px;">
                <span>对用户的称呼</span><span style="font-weight:600;">哥（自然语境使用）</span>
              </div>
            </div>
          `}
        </div>
      </main>
      ${renderBottomNav("linze")}
    `;
  }

  /* ---- 06. Today Smart Brief ---- */
  function renderTodayScreen(state) {
    const t = D().todayBrief;
    return `
      ${renderStatusBar(false)}
      <header class="mobile-header">
        <div>
          <div style="font-size:17px;font-weight:700;">今天</div>
          <div style="font-size:11px;color:var(--text-tertiary);">${t.date}</div>
        </div>
        <button class="btn btn-sm btn-secondary" data-action="show-toast" data-toast="已进入专注模式：仅保留高优先级提醒">免打扰设置</button>
      </header>
      <main class="mobile-body" style="padding:14px 16px 24px;">
        <div class="card" style="display:flex;align-items:center;gap:12px;margin-bottom:14px;">
          <img src="${D().assets.avatar}" class="avatar avatar-md" alt="林泽"/>
          <div>
            <div style="font-size:15px;font-weight:600;">${t.greeting}</div>
            <div style="font-size:12px;color:var(--text-tertiary);margin-top:2px;">已为你过滤 11 条低优通知</div>
          </div>
        </div>

        <div class="section-head">
          <span class="section-title">碎片时间 · 现在有空做什么？</span>
        </div>
        <div style="display:flex;gap:8px;overflow-x:auto;padding-bottom:12px;">
          ${["5分钟", "15分钟", "30分钟", "今天有空"].map((min, idx) => `
            <button class="btn btn-sm ${idx === 0 ? 'btn-soft' : 'btn-secondary'}" data-action="show-toast" data-toast="林泽推荐(${min})：审阅 798 茶歇合作邮件草稿">我有${min}</button>
          `).join("")}
        </div>

        <div style="display:flex;flex-direction:column;gap:12px;">
          ${t.cards.map(c => `
            <div class="card">
              <div style="display:flex;justify-content:space-between;align-items:center;margin-bottom:6px;">
                <span class="badge badge-${c.tagType}">${c.tag}</span>
              </div>
              <div style="font-size:15px;font-weight:600;line-height:1.4;margin-bottom:6px;">${c.title}</div>
              <div style="font-size:13px;color:var(--text-secondary);line-height:1.55;margin-bottom:10px;">${c.desc}</div>
              <div style="background:var(--bg-page);border-radius:10px;padding:8px 10px;font-size:11px;color:var(--text-tertiary);margin-bottom:10px;">
                <div><strong>提醒原因：</strong>${c.reason}</div>
                <div style="margin-top:2px;"><strong>来源：</strong>${c.source}</div>
              </div>
              <div style="display:flex;gap:8px;flex-wrap:wrap;">
                ${c.actions.map((act, i) => `
                  <button class="btn btn-sm ${i === 0 ? 'btn-primary' : 'btn-secondary'}" data-action="today-action" data-label="${act}">${act}</button>
                `).join("")}
              </div>
            </div>
          `).join("")}
        </div>
      </main>
      ${renderBottomNav("today")}
    `;
  }

  /* ---- 07. Smart Workbench ---- */
  function renderWorkbenchScreen() {
    const modules = [
      { title: "Agent 团队", sub: "7 位专业成员 · 4 运行中", screen: "agents", icon: I().users },
      { title: "任务指挥中心", sub: "鲜度管家 2.0 待验收", screen: "task-detail", icon: I().layers },
      { title: "我的应用", sub: "4 个自然语言生成应用", screen: "my-apps", icon: I().workbench },
      { title: "跨设备控制", sub: "Mac mini / NAS / 服务器", screen: "chat-mac-remote", icon: I().cpu },
      { title: "AI 网盘与文件", sub: "本地优先 · NAS 冷备", screen: "task-detail", icon: I().cloud },
      { title: "回响阅读集成", sub: "已同步 12 条新划线", screen: "echo", icon: I().book },
      { title: "审批与授权", sub: "1 项高危操作待确认", screen: "approval", icon: I().shield },
      { title: "林泽成长中心", sub: "发现 1 个新候选技能", screen: "growth", icon: I().zap }
    ];
    return `
      ${renderStatusBar(false)}
      <header class="mobile-header">
        <div style="font-size:17px;font-weight:700;">工作台</div>
        <button class="btn btn-sm btn-soft" data-mobile-screen="chat-work">自然语言派单</button>
      </header>
      <main class="mobile-body" style="padding:14px 16px 24px;">
        <div class="card card-interactive" style="margin-bottom:14px;border-color:var(--brand-border);" data-mobile-screen="task-detail">
          <div style="display:flex;justify-content:space-between;align-items:center;margin-bottom:6px;">
            <span class="badge badge-brand">进行中 · 重点任务</span>
            <span style="font-size:11px;color:var(--text-muted);" class="tabular-nums">38分14秒</span>
          </div>
          <div style="font-size:15px;font-weight:700;">开发鲜度管家 2.0</div>
          <div style="font-size:12px;color:var(--text-secondary);margin:4px 0 10px;">林泽总负责 · 3/4 子任务完成 · 等待代码合并确认</div>
          <div class="progress-track"><div class="progress-fill" style="width:78%;"></div></div>
        </div>

        <div class="section-head"><span class="section-title">核心工作模块</span></div>
        <div style="display:grid;grid-template-columns:1fr 1fr;gap:10px;margin-bottom:16px;">
          ${modules.map(m => `
            <button class="card card-interactive" style="text-align:left;padding:13px;" data-mobile-screen="${m.screen}">
              <div style="color:var(--brand-primary);margin-bottom:8px;">${m.icon}</div>
              <div style="font-size:14px;font-weight:600;">${m.title}</div>
              <div style="font-size:11px;color:var(--text-tertiary);margin-top:3px;">${m.sub}</div>
            </button>
          `).join("")}
        </div>

        <div class="section-head"><span class="section-title">在线设备（5 台已连接）</span></div>
        <div class="card" style="padding:10px 14px;">
          ${D().devices.slice(0, 3).map((dev, i) => `
            <div style="display:flex;justify-content:space-between;align-items:center;padding:8px 0;${i < 2 ? 'border-bottom:1px solid var(--border-light);' : ''}">
              <div>
                <div style="font-size:13px;font-weight:600;display:flex;align-items:center;gap:6px;">
                  <span class="status-dot online"></span><span>${dev.name}</span>
                </div>
                <div style="font-size:11px;color:var(--text-tertiary);margin-top:2px;">${dev.task}</div>
              </div>
              <span class="badge badge-neutral tabular-nums">CPU ${dev.cpu}</span>
            </div>
          `).join("")}
        </div>
      </main>
      ${renderBottomNav("workbench")}
    `;
  }

  /* ---- 08. Multi-Agent Team ---- */
  function renderAgentsScreen() {
    return `
      ${renderStatusBar(false)}
      <header class="mobile-header">
        <div style="display:flex;align-items:center;gap:6px;">
          <button class="icon-btn" data-mobile-screen="workbench">${I().chevronLeft}</button>
          <div style="font-size:16px;font-weight:700;">多 Agent 团队</div>
        </div>
        <button class="btn btn-sm btn-primary" data-action="show-toast" data-toast="创建专业 Agent 向导已打开">新建 Agent</button>
      </header>
      <main class="mobile-body" style="padding:14px 16px 24px;">
        <div class="card" style="display:flex;align-items:center;gap:12px;margin-bottom:14px;background:var(--brand-soft);border-color:var(--brand-border);">
          <img src="${D().assets.avatar}" class="avatar avatar-md" alt="林泽"/>
          <div>
            <div style="font-size:14px;font-weight:700;">总指挥：林泽 LinZe</div>
            <div style="font-size:12px;color:var(--text-secondary);">你只需跟林泽沟通，以下专业团队由林泽在后台按需调度与验收。</div>
          </div>
        </div>

        <div style="display:flex;flex-direction:column;gap:10px;">
          ${D().agents.map(a => `
            <div class="card">
              <div style="display:flex;justify-content:space-between;align-items:flex-start;margin-bottom:6px;">
                <div>
                  <div style="font-size:14px;font-weight:700;display:flex;align-items:center;gap:6px;">
                    <span class="status-dot ${a.status}"></span><span>${a.name}</span>
                  </div>
                  <div style="font-size:11px;color:var(--text-tertiary);margin-top:2px;">${a.role}</div>
                </div>
                <span class="badge badge-neutral">${a.model}</span>
              </div>
              <div style="font-size:12px;color:var(--text-secondary);background:var(--bg-page);padding:7px 10px;border-radius:8px;margin-bottom:8px;">
                当前：${a.task}
              </div>
              <div style="display:flex;justify-content:space-between;font-size:11px;color:var(--text-tertiary);" class="tabular-nums">
                <span>Skills: ${a.skills} 项</span>
                <span>成功率: ${a.rate}</span>
                <span>预算: ${a.budget}</span>
              </div>
            </div>
          `).join("")}
        </div>
      </main>
      ${renderBottomNav("workbench")}
    `;
  }

  /* ---- 09. Task Execution Detail ---- */
  function renderTaskDetailScreen() {
    const t = D().featuredTask;
    return `
      ${renderStatusBar(false)}
      <header class="mobile-header">
        <div style="display:flex;align-items:center;gap:6px;">
          <button class="icon-btn" data-mobile-screen="workbench">${I().chevronLeft}</button>
          <div style="font-size:16px;font-weight:700;">任务执行详情</div>
        </div>
        <span class="badge badge-warning">${t.status}</span>
      </header>
      <main class="mobile-body" style="padding:14px 16px 24px;">
        <div class="card" style="margin-bottom:12px;">
          <div style="font-size:11px;color:var(--text-muted);" class="tabular-nums">${t.id}</div>
          <div style="font-size:18px;font-weight:700;margin:4px 0 8px;">${t.title}</div>
          <div class="kpi-grid">
            <div class="kpi-box"><div class="kpi-label">总负责人</div><div class="kpi-val" style="font-size:14px;">${t.owner}</div></div>
            <div class="kpi-box"><div class="kpi-label">实际耗时</div><div class="kpi-val tabular-nums" style="font-size:14px;">${t.elapsed}</div></div>
            <div class="kpi-box"><div class="kpi-label">估算费用</div><div class="kpi-val tabular-nums" style="font-size:14px;">${t.estCost}</div></div>
          </div>
          <div style="font-size:11px;color:var(--text-muted);">* Token 消耗 ${t.tokens}（费用按模型单价估算，非正式账单）</div>
        </div>

        <div class="section-head"><span class="section-title">分派进度与操作记录（可追溯）</span></div>
        <div class="card" style="display:flex;flex-direction:column;gap:12px;margin-bottom:14px;">
          ${t.subtasks.map(st => `
            <div style="display:flex;justify-content:space-between;align-items:flex-start;gap:10px;">
              <div style="display:flex;gap:8px;align-items:flex-start;">
                <span style="color:${st.status === 'done' ? 'var(--success)' : 'var(--warning)'};font-weight:700;margin-top:1px;">
                  ${st.status === 'done' ? '✓' : '●'}
                </span>
                <div>
                  <div style="font-size:13px;font-weight:500;">${st.title}</div>
                  <div style="font-size:11px;color:var(--text-tertiary);margin-top:2px;">${st.agent} · ${st.time}</div>
                </div>
              </div>
            </div>
          `).join("")}
        </div>

        <div class="approval-card">
          <div class="approval-header">
            <span>等待你的验收与授权</span>
            <span class="badge badge-warning">高风险操作</span>
          </div>
          <div class="approval-body">
            <div class="approval-row"><span>目标设备</span><span>Mac mini (家里主力)</span></div>
            <div class="approval-row"><span>操作范围</span><span>合并分支 feat/v2.0 → main</span></div>
            <div class="approval-row"><span>回滚保障</span><span>已自动创建快照 snap-1221</span></div>
          </div>
          <div class="approval-actions">
            <button class="btn btn-primary btn-sm" style="flex:1;" data-action="show-toast" data-toast="已验收并授权合并，林泽正在收尾">允许本次执行</button>
            <button class="btn btn-secondary btn-sm" data-action="show-toast" data-toast="已退回程序员 Agent 重做">退回修改</button>
          </div>
        </div>
      </main>
      ${renderBottomNav("workbench")}
    `;
  }

  /* ---- Me / Memory / Models / My Apps / Growth / Echo / Approval ---- */
  function renderSubFeatureScreen(screen, state) {
    if (screen === "my-apps") {
      return `
        ${renderStatusBar(false)}
        <header class="mobile-header">
          <div style="display:flex;align-items:center;gap:6px;">
            <button class="icon-btn" data-mobile-screen="workbench">${I().chevronLeft}</button>
            <div style="font-size:16px;font-weight:700;">我的应用 (Agent as App)</div>
          </div>
          <button class="btn btn-sm btn-primary" data-action="show-toast" data-toast="已开启自然语言创建应用流程">新建应用</button>
        </header>
        <main class="mobile-body" style="padding:14px 16px 24px;">
          <div class="card" style="margin-bottom:14px;background:var(--brand-soft);border-color:var(--brand-border);">
            <div style="font-size:13px;font-weight:600;">一句话生成专属软件</div>
            <div style="font-size:12px;color:var(--text-secondary);margin-top:4px;">需求描述 → 方案预览 → 页面与数据结构生成 → 运行测试 → 权限确认 → 安装</div>
          </div>
          <div style="display:flex;flex-direction:column;gap:10px;">
            ${D().myApps.map(app => `
              <div class="card card-interactive" data-action="show-toast" data-toast="正在打开「${app.name}」独立工作空间">
                <div style="display:flex;justify-content:space-between;align-items:center;">
                  <div style="font-size:15px;font-weight:700;">${app.name}</div>
                  <span class="badge badge-neutral">${app.ver}</span>
                </div>
                <div style="font-size:12px;color:var(--text-secondary);margin:4px 0 8px;">${app.desc}</div>
                <div style="display:flex;justify-content:space-between;font-size:11px;color:var(--text-tertiary);">
                  <span>权限：${app.perms}</span><span>更新：${app.updated}</span>
                </div>
              </div>
            `).join("")}
          </div>
        </main>
        ${renderBottomNav("workbench")}
      `;
    }

    if (screen === "growth") {
      return `
        ${renderStatusBar(false)}
        <header class="mobile-header">
          <div style="display:flex;align-items:center;gap:6px;">
            <button class="icon-btn" data-mobile-screen="workbench">${I().chevronLeft}</button>
            <div style="font-size:16px;font-weight:700;">林泽成长中心</div>
          </div>
        </header>
        <main class="mobile-body" style="padding:14px 16px 24px;">
          <div class="kpi-grid" style="margin-top:0;margin-bottom:14px;">
            <div class="kpi-box"><div class="kpi-label">本周成功率</div><div class="kpi-val tabular-nums" style="color:var(--success);">98.1%</div></div>
            <div class="kpi-box"><div class="kpi-label">Token 节省</div><div class="kpi-val tabular-nums">34%</div></div>
            <div class="kpi-box"><div class="kpi-label">新增技能</div><div class="kpi-val tabular-nums">2 项</div></div>
          </div>
          <div class="card" style="border-color:var(--brand-border);margin-bottom:14px;">
            <span class="badge badge-brand" style="margin-bottom:8px;">待验证候选工作流</span>
            <div style="font-size:15px;font-weight:700;margin-bottom:6px;">「我发现你每周都需要整理伙伴会讲稿，已经生成了一个候选工作流程。」</div>
            <div style="font-size:12px;color:var(--text-secondary);line-height:1.5;margin-bottom:10px;">
              自动汇总本周 BOH 报损表 + 客单价波动 + 3条表扬案例，生成 10 分钟口语化讲稿。已在过去 3 周历史数据上回归测试通过。
            </div>
            <div style="display:flex;gap:8px;">
              <button class="btn btn-sm btn-primary" data-action="show-toast" data-toast="已启用候选工作流，默认静默按需唤醒">启用技能</button>
              <button class="btn btn-sm btn-secondary" data-action="show-toast" data-toast="正在查看测试报告">查看测试</button>
              <button class="btn btn-sm btn-outline" data-action="show-toast" data-toast="已拒绝该候选技能">拒绝</button>
            </div>
          </div>

          <div class="section-head">
            <span class="section-title">上游生态每日追踪（Bot 与核心能力演进）</span>
            <span class="badge badge-neutral">每天 07:30 巡检</span>
          </div>
          <div style="display:flex;flex-direction:column;gap:10px;">
            ${D().upstreamRepos.map(u => `
              <div class="card">
                <div style="display:flex;justify-content:space-between;align-items:center;gap:8px;margin-bottom:4px;">
                  <div style="font-size:13px;font-weight:700;font-family:var(--font-mono);">${u.repo}</div>
                  <span class="badge badge-${u.badgeType}">${u.status}</span>
                </div>
                <div style="font-size:11px;color:var(--brand-primary);margin-bottom:6px;">借鉴重点：${u.focus}</div>
                <div style="font-size:12px;color:var(--text-secondary);line-height:1.5;margin-bottom:10px;">${u.diff}</div>
                <div style="display:flex;justify-content:space-between;align-items:center;">
                  <span style="font-size:11px;color:var(--text-muted);">上次巡检：${u.lastCheck}</span>
                  <button class="btn btn-sm btn-soft" data-action="show-toast" data-toast="林泽正在为 ${u.repo} 生成 Bot 功能适配 PR 草案">${u.action}</button>
                </div>
              </div>
            `).join("")}
          </div>
        </main>
        ${renderBottomNav("workbench")}
      `;
    }

    if (screen === "echo") {
      return `
        ${renderStatusBar(false)}
        <header class="mobile-header">
          <div style="display:flex;align-items:center;gap:6px;">
            <button class="icon-btn" data-mobile-screen="workbench">${I().chevronLeft}</button>
            <div style="font-size:16px;font-weight:700;">回响 Echo 连接器</div>
          </div>
          <span class="badge badge-success">已同步</span>
        </header>
        <main class="mobile-body" style="padding:14px 16px 24px;">
          <div class="card" style="margin-bottom:12px;">
            <div style="font-size:14px;font-weight:700;">独立阅读系统 · 授权只读 + 笔记回写</div>
            <div style="font-size:12px;color:var(--text-secondary);margin-top:4px;">设备：小米平板 7 Pro · 离线补同步已完成，无冲突</div>
          </div>
          <div class="card">
            <div style="font-size:13px;font-weight:600;margin-bottom:6px;">最新跨书关联洞察</div>
            <div style="font-size:13px;color:var(--text-secondary);line-height:1.6;">
              你在《纳瓦尔宝典》里划线的「用代码和媒体构建杠杆」，与你上周在林泽项目 ROADMAP 里写的「Agent as App 架构」高度一致。林泽已整理成 3 条写作素材。
            </div>
            <button class="btn btn-sm btn-soft" style="margin-top:10px;" data-action="show-toast" data-toast="已写回回响 Echo 笔记库">将分析写回回响</button>
          </div>
        </main>
        ${renderBottomNav("workbench")}
      `;
    }

    if (screen === "approval") {
      return `
        ${renderStatusBar(false)}
        <header class="mobile-header">
          <div style="display:flex;align-items:center;gap:6px;">
            <button class="icon-btn" data-mobile-screen="workbench">${I().chevronLeft}</button>
            <div style="font-size:16px;font-weight:700;">授权与审批中心</div>
          </div>
        </header>
        <main class="mobile-body" style="padding:14px 16px 24px;display:flex;flex-direction:column;gap:12px;">
          <div class="approval-card">
            <div class="approval-header"><span>对外发送合作邮件</span><span class="badge badge-warning">待确认</span></div>
            <div class="approval-body">
              <div class="approval-row"><span>收件人</span><span>events@798gallery.cn</span></div>
              <div class="approval-row"><span>主题</span><span>798 冬季摄影展咖啡茶歇合作方案</span></div>
              <div class="approval-row"><span>发起 Agent</span><span>林泽（经写作 Agent 起草）</span></div>
            </div>
            <div class="approval-actions">
              <button class="btn btn-sm btn-primary" style="flex:1;" data-action="show-toast" data-toast="已允许一次发送">允许一次</button>
              <button class="btn btn-sm btn-danger" data-action="show-toast" data-toast="已拒绝发送">拒绝</button>
            </div>
          </div>
        </main>
        ${renderBottomNav("workbench")}
      `;
    }

    /* Default: "Me" Page (Memory + Model Routing + Token Cost + Security) */
    const meTab = state.meSubTab || "memory";
    return `
      ${renderStatusBar(false)}
      <header class="mobile-header">
        <div style="font-size:17px;font-weight:700;">我的</div>
        <button class="btn btn-sm btn-danger" data-action="show-toast" data-toast="紧急停止已就绪：可一键暂停全部 Agent 与远程控制">紧急停止</button>
      </header>
      <main class="mobile-body" style="padding:14px 16px 24px;">
        <div class="segmented" style="width:100%;display:grid;grid-template-columns:repeat(3,1fr);margin-bottom:14px;">
          <button class="segmented-btn ${meTab === 'memory' ? 'active' : ''}" data-me-sub="memory">林泽眼中的我</button>
          <button class="segmented-btn ${meTab === 'models' ? 'active' : ''}" data-me-sub="models">模型与路由</button>
          <button class="segmented-btn ${meTab === 'cost' ? 'active' : ''}" data-me-sub="cost">成本与隐私</button>
        </div>

        ${meTab === "memory" ? `
          <div style="display:flex;flex-direction:column;gap:10px;">
            ${D().memories.map(m => `
              <div class="card">
                <div style="display:flex;justify-content:space-between;align-items:center;margin-bottom:6px;">
                  <span class="badge ${m.kind === 'fact' ? 'badge-success' : 'badge-warning'}">${m.kind === 'fact' ? '明确事实' : 'AI 推测 · 待确认'}</span>
                  <span style="font-size:11px;color:var(--text-muted);">${m.cat} · ${m.date}</span>
                </div>
                <div style="font-size:13px;line-height:1.55;margin-bottom:8px;">${m.content}</div>
                <div style="display:flex;justify-content:space-between;align-items:center;">
                  <span style="font-size:11px;color:var(--text-tertiary);">来源：${m.source}</span>
                  <div style="display:flex;gap:6px;">
                    <button class="btn btn-sm btn-secondary" data-action="show-toast" data-toast="已打开记忆纠错编辑">纠错</button>
                    <button class="btn btn-sm btn-outline" data-action="show-toast" data-toast="已删除该条记忆并撤销关联授权">删除</button>
                  </div>
                </div>
              </div>
            `).join("")}
          </div>
        ` : meTab === "models" ? `
          <div class="card" style="margin-bottom:12px;">
            <div style="font-size:13px;font-weight:600;margin-bottom:8px;">当前智能路由策略</div>
            <div style="display:flex;flex-wrap:wrap;gap:6px;">
              <span class="badge badge-brand">均衡模式（当前）</span>
              <span class="badge badge-neutral">极致省钱</span>
              <span class="badge badge-neutral">本地优先</span>
              <span class="badge badge-neutral">隐私优先</span>
            </div>
          </div>
          <div class="card" style="display:flex;flex-direction:column;gap:10px;font-size:13px;">
            <div style="display:flex;justify-content:space-between;"><span>主对话模型</span><strong>DeepSeek-V3 / Claude 3.7</strong></div>
            <div style="display:flex;justify-content:space-between;"><span>编程与工具调用</span><strong>Claude 3.7 Sonnet</strong></div>
            <div style="display:flex;justify-content:space-between;"><span>本地兜底模型</span><strong>Ollama Qwen2.5-14B</strong></div>
            <div style="display:flex;justify-content:space-between;"><span>语音合成 (TTS)</span><strong>MiniMax Speech-02</strong></div>
          </div>
        ` : `
          <div class="kpi-grid" style="margin-top:0;margin-bottom:12px;">
            <div class="kpi-box"><div class="kpi-label">今日估算</div><div class="kpi-val tabular-nums">¥6.40</div></div>
            <div class="kpi-box"><div class="kpi-label">本月估算</div><div class="kpi-val tabular-nums">¥128.5</div></div>
            <div class="kpi-box"><div class="kpi-label">缓存命中</div><div class="kpi-val tabular-nums" style="color:var(--success);">62%</div></div>
          </div>
          <div class="card" style="font-size:13px;display:flex;flex-direction:column;gap:10px;">
            <div style="display:flex;justify-content:space-between;"><span>月度预算上限</span><strong class="tabular-nums">¥300.00</strong></div>
            <div style="display:flex;justify-content:space-between;"><span>凭据保险箱</span><span class="badge badge-success">端侧加密</span></div>
            <div style="display:flex;justify-content:space-between;"><span>整机迁移快照</span><span class="badge badge-brand">昨日已备份至 NAS</span></div>
          </div>
        `}
      </main>
      ${renderBottomNav("me")}
    `;
  }

  function render(state) {
    switch (state.mobileScreen) {
      case "voice-call": return renderVoiceCallScreen(state);
      case "linze": return renderLinZeProfile(state);
      case "today": return renderTodayScreen(state);
      case "workbench": return renderWorkbenchScreen();
      case "agents": return renderAgentsScreen();
      case "task-detail": return renderTaskDetailScreen();
      case "me":
      case "my-apps":
      case "growth":
      case "echo":
      case "approval":
        return renderSubFeatureScreen(state.mobileScreen, state);
      default:
        return renderChatScreen(state);
    }
  }

  return { render };
})();
