/* ==========================================================================
   LinZe 林泽 — Desktop Web/Client (10, 11), Tablet 3-Column (12),
   Android Widgets & Notifications, and Interactive Design System
   ========================================================================== */

window.LinZeDesktopTablet = (function () {
  const I = () => window.LinZeIcons;
  const D = () => window.LinZeData;

  /* ---- 10. Desktop Web Chat & 11. AI Browser / Cloud Computer / Canvas ---- */
  function renderDesktop(state) {
    const rightMode = state.desktopRightPanel || "browser"; // browser | canvas | companion | hidden
    return `
      <div style="width:100%;max-width:1400px;display:flex;flex-direction:column;gap:16px;">
        <div style="display:flex;align-items:center;justify-content:space-between;flex-wrap:wrap;gap:10px;">
          <div>
            <div style="font-size:16px;font-weight:700;">桌面 Web / macOS / Windows / Linux 客户端（1440 × 900）</div>
            <div style="font-size:12px;color:var(--text-tertiary);">默认纯净居中对话，右侧面板按需展开：AI 浏览器与云电脑、动态应用 Canvas、或林泽陪伴侧栏</div>
          </div>
          <div class="segmented">
            <button class="segmented-btn ${rightMode === 'hidden' ? 'active' : ''}" data-desktop-right="hidden">10. 纯净聊天首页</button>
            <button class="segmented-btn ${rightMode === 'browser' ? 'active' : ''}" data-desktop-right="browser">11. AI 浏览器与云电脑</button>
            <button class="segmented-btn ${rightMode === 'canvas' ? 'active' : ''}" data-desktop-right="canvas">动态生成仪表盘</button>
            <button class="segmented-btn ${rightMode === 'companion' ? 'active' : ''}" data-desktop-right="companion">林泽形象侧栏</button>
          </div>
        </div>

        <div class="desktop-frame">
          <div class="desktop-window-bar">
            <div style="display:flex;align-items:center;gap:12px;">
              <div class="mac-dots"><span class="mac-dot red"></span><span class="mac-dot yellow"></span><span class="mac-dot green"></span></div>
              <span style="font-size:12px;font-weight:600;color:var(--text-secondary);">LinZe 林泽 Desktop · macOS</span>
              <span class="badge badge-success">Mac mini 本地桥接已连接</span>
            </div>
            <div style="display:flex;align-items:center;gap:8px;font-size:12px;color:var(--text-tertiary);">
              <span>⌘K 命令面板</span>
              <span>·</span>
              <button class="btn btn-sm btn-secondary" data-action="toggle-floating-helper">桌面悬浮助手</button>
            </div>
          </div>

          <div class="desktop-workspace">
            <!-- Left Collapsible Sidebar -->
            <aside class="desktop-sidebar">
              <div style="display:flex;align-items:center;justify-content:space-between;margin-bottom:12px;padding:2px 4px;">
                <div style="display:flex;align-items:center;gap:8px;">
                  <div class="studio-logo-mark" style="width:26px;height:26px;font-size:11px;border-radius:7px;">LZ</div>
                  <span style="font-weight:700;font-size:14px;">林泽 LinZe</span>
                </div>
                <button class="icon-btn" style="width:28px;height:28px;" data-action="show-toast" data-toast="已新建空白对话">${I().plus}</button>
              </div>

              <div style="display:flex;align-items:center;gap:6px;background:var(--bg-surface);border:1px solid var(--border-light);border-radius:10px;padding:6px 10px;margin-bottom:12px;color:var(--text-muted);font-size:12px;">
                ${I().search}<span>搜索对话、文件与记忆...</span>
              </div>

              <div style="display:flex;flex-direction:column;gap:2px;margin-bottom:14px;">
                <button class="desktop-nav-item active">${I().chat}<span>当前对话</span></button>
                <button class="desktop-nav-item" data-action="switch-platform" data-platform="mobile" data-mobile-screen="today">${I().today}<span>今天简报</span><span class="badge badge-brand" style="margin-left:auto;">3</span></button>
                <button class="desktop-nav-item" data-action="switch-platform" data-platform="mobile" data-mobile-screen="linze">${I().linze}<span>林泽主页</span></button>
                <button class="desktop-nav-item" data-action="switch-platform" data-platform="mobile" data-mobile-screen="workbench">${I().workbench}<span>智能工作台</span></button>
                <button class="desktop-nav-item" data-desktop-right="canvas">${I().layers}<span>我的应用 (4)</span></button>
                <button class="desktop-nav-item" data-action="show-toast" data-toast="已打开 AI 网盘与统一文件中心">${I().cloud}<span>文件与网盘</span></button>
              </div>

              <div class="screen-idx-title">最近会话与项目</div>
              <div style="display:flex;flex-direction:column;gap:2px;flex:1;">
                <button class="desktop-nav-item active" style="font-size:12px;">FY27-P2 门店经营与798茶歇</button>
                <button class="desktop-nav-item" style="font-size:12px;">开发鲜度管家 2.0 (Z Code)</button>
                <button class="desktop-nav-item" style="font-size:12px;">回响 Echo · 纳瓦尔宝典笔记</button>
                <button class="desktop-nav-item" style="font-size:12px;">月度 AI 订阅与服务器巡检</button>
              </div>

              <div style="border-top:1px solid var(--border-light);padding-top:10px;display:flex;align-items:center;gap:8px;">
                <img src="${D().assets.avatar}" class="avatar avatar-sm" alt="林泽"/>
                <div style="min-width:0;flex:1;">
                  <div style="font-size:12px;font-weight:600;">林泽 · 在线</div>
                  <div style="font-size:11px;color:var(--text-tertiary);">均衡路由 · 5台设备</div>
                </div>
              </div>
            </aside>

            <!-- Center Main Chat Area -->
            <section class="desktop-main">
              <div style="height:52px;padding:0 16px;border-bottom:1px solid var(--border-light);display:flex;align-items:center;justify-content:space-between;gap:10px;flex-shrink:0;overflow:hidden;">
                <div style="display:flex;align-items:center;gap:10px;min-width:0;flex:1;">
                  <img src="${D().assets.avatar}" class="avatar avatar-sm" alt="林泽"/>
                  <div style="min-width:0;flex:1;">
                    <div style="font-size:14px;font-weight:700;white-space:nowrap;overflow:hidden;text-overflow:ellipsis;">林泽 <span style="font-weight:400;color:var(--text-tertiary);font-size:12px;margin-left:6px;">刚从手机端无缝接续 · FY27-P2 门店与 798 园区活动</span></div>
                  </div>
                </div>
                <div style="display:flex;align-items:center;gap:6px;flex-shrink:0;">
                  <button class="btn btn-sm btn-soft" data-desktop-right="browser">${I().globe}<span>浏览器/云电脑</span></button>
                  <button class="btn btn-sm btn-secondary" data-desktop-right="canvas">经营仪表盘</button>
                </div>
              </div>

              <div style="flex:1;overflow-y:auto;padding:20px 28px;max-width:780px;width:100%;margin:0 auto;display:flex;flex-direction:column;gap:14px;">
                <div class="msg-row">
                  <img src="${D().assets.avatar}" class="avatar avatar-sm" alt="林泽"/>
                  <div class="msg-col">
                    <div class="bubble bubble-ai">哥，你切到电脑端了正好。手机上刚传的那份《FY27-P2门店经营数据.xlsx》我已经同步展开在右侧，同时研究 Agent 正在内置浏览器里核对 798 园区本周六画廊开幕的主办方联系方式。</div>
                  </div>
                </div>

                <div class="msg-row user">
                  <div class="msg-col">
                    <div class="bubble bubble-user">好，顺便帮我让 Z Code 看一下鲜度管家 2.0 的数据库迁移脚本，没问题的话把测试结果给我。</div>
                  </div>
                </div>

                <div class="msg-row">
                  <img src="${D().assets.avatar}" class="avatar avatar-sm" alt="林泽"/>
                  <div class="msg-col" style="max-width:92%;">
                    <div class="bubble bubble-ai">行，这个交给我。两边并行跑，不耽误你喝口水歇会儿。</div>
                    <div class="task-card">
                      <div class="task-card-header">
                        <div class="task-card-title"><span class="status-dot running"></span><span>跨设备并行任务 · 2 项进行中</span></div>
                        <span class="badge badge-brand">Mac mini + 内置浏览器</span>
                      </div>
                      <div class="task-steps">
                        <div class="task-step-item">
                          <div class="task-step-left"><span style="color:var(--success);">✓</span><span>内置浏览器已提取 798 当代画廊开幕活动排期与邮箱</span></div>
                          <span class="task-step-agent">研究 Agent</span>
                        </div>
                        <div class="task-step-item">
                          <div class="task-step-left"><span style="color:var(--brand-primary);">●</span><span>Mac mini (Z Code) 正在执行 14 项数据库迁移回归测试</span></div>
                          <span class="task-step-agent">程序员 Agent</span>
                        </div>
                      </div>
                      <div class="task-card-footer">
                        <button class="btn btn-sm btn-primary" data-desktop-right="browser">查看浏览器实时操作</button>
                        <button class="btn btn-sm btn-secondary" data-desktop-right="canvas">打开动态经营仪表盘</button>
                      </div>
                    </div>
                  </div>
                </div>
              </div>

              <div style="padding:12px 24px 18px;max-width:780px;width:100%;margin:0 auto;">
                <div class="composer-bar" style="padding:6px 10px;">
                  <button class="icon-btn" style="width:34px;height:34px;">${I().plus}</button>
                  <input class="composer-input" placeholder="给林泽发消息、拖入文件，或输入 / 唤醒工具与专业 Agent..." />
                  <button class="icon-btn" style="width:34px;height:34px;">${I().mic}</button>
                  <button class="composer-send" data-action="show-toast" data-toast="桌面端消息已发送">${I().send}</button>
                </div>
              </div>
            </section>

            <!-- On-Demand Right Panel -->
            ${rightMode !== "hidden" ? `
              <aside class="desktop-right-panel">
                ${rightMode === "browser" ? `
                  <div style="padding:10px 14px;border-bottom:1px solid var(--border-light);display:flex;align-items:center;justify-content:space-between;background:var(--bg-surface);">
                    <div style="display:flex;align-items:center;gap:8px;">
                      <span class="status-dot running"></span>
                      <span style="font-size:13px;font-weight:700;">内置 AI 浏览器 · 独立会话</span>
                    </div>
                    <div style="display:flex;gap:6px;">
                      <button class="btn btn-sm btn-primary" data-action="show-toast" data-toast="已切换为用户人工接管模式">人工接管</button>
                      <button class="btn btn-sm btn-secondary" data-desktop-right="hidden">收起</button>
                    </div>
                  </div>
                  <div style="padding:8px 12px;border-bottom:1px solid var(--border-light);display:flex;align-items:center;gap:8px;background:var(--bg-page);">
                    <span class="badge badge-success">HTTPS</span>
                    <div style="flex:1;background:var(--bg-surface);border:1px solid var(--border-light);border-radius:8px;padding:5px 10px;font-size:12px;color:var(--text-secondary);white-space:nowrap;overflow:hidden;text-overflow:ellipsis;">
                      https://798artdistrict.cn/events/winter-photo-preview-2026
                    </div>
                  </div>
                  <div style="padding:16px;flex:1;overflow-y:auto;display:flex;flex-direction:column;gap:12px;">
                    <div class="card" style="background:var(--bg-surface);">
                      <div style="display:flex;justify-content:space-between;align-items:center;margin-bottom:8px;">
                        <span class="badge badge-brand">AI 正在提取页面结构化信息</span>
                        <span style="font-size:11px;color:var(--text-muted);">目标设备：云电脑 #02</span>
                      </div>
                      <div style="font-size:16px;font-weight:700;margin-bottom:4px;">2026 冬季当代摄影展 · 媒体与藏家开幕预展</div>
                      <div style="font-size:12px;color:var(--text-secondary);line-height:1.6;">
                        时间：2026年12月26日（周六）14:00 - 17:30<br/>
                        地点：北京 798 艺术区中二街 D08 空间（距门店步行 4 分钟）<br/>
                        预计规模：100 人（含开幕酒会与下午茶歇环节）<br/>
                        商务联系：events@798gallery.cn
                      </div>
                    </div>
                    <div class="card" style="padding:12px;">
                      <div style="font-size:12px;font-weight:600;margin-bottom:6px;">浏览器实时操作日志（可回放）</div>
                      <div style="font-size:12px;color:var(--text-secondary);display:flex;flex-direction:column;gap:5px;">
                        <span>21:50:12 · 打开 798 官方活动日历并筛选本周六开幕展</span>
                        <span>21:50:19 · 定位 D08 空间详情页，校验距离与人流规模</span>
                        <span style="color:var(--brand-primary);font-weight:500;">21:50:24 · 已截取页面证据并交由写作 Agent 生成合作邮件草稿</span>
                      </div>
                    </div>
                    <div class="card" style="background:var(--bg-surface);padding:12px;">
                      <div style="display:flex;justify-content:space-between;align-items:center;margin-bottom:6px;">
                        <span style="font-size:12px;font-weight:600;">远程终端预览 · Mac mini (Z Code)</span>
                        <span class="badge badge-success">14/14 Passed</span>
                      </div>
                      <pre style="font-family:var(--font-mono);font-size:11px;background:var(--bg-page);padding:10px;border-radius:8px;overflow-x:auto;color:var(--text-secondary);line-height:1.5;">$ pytest tests/test_migration_v2.py
✓ test_expiry_alert_batch ......... 120ms
✓ test_offline_sync_conflict ...... 210ms
✓ 14 passed in 4.18s — 等待确认合并 main</pre>
                    </div>
                  </div>
                ` : rightMode === "canvas" ? `
                  <div style="padding:10px 14px;border-bottom:1px solid var(--border-light);display:flex;align-items:center;justify-content:space-between;background:var(--bg-surface);">
                    <span style="font-size:13px;font-weight:700;">动态应用 · FY27-P2 门店经营分析台</span>
                    <button class="btn btn-sm btn-primary" data-action="show-toast" data-toast="已保存至「我的应用」">保存为应用</button>
                  </div>
                  <div style="padding:16px;flex:1;overflow-y:auto;display:flex;flex-direction:column;gap:12px;">
                    <div class="kpi-grid" style="margin:0;">
                      <div class="kpi-box"><div class="kpi-label">P2 净销售额</div><div class="kpi-val tabular-nums">¥486.2k</div><div class="kpi-delta up">+8.4%</div></div>
                      <div class="kpi-box"><div class="kpi-label">食品报损率</div><div class="kpi-val tabular-nums">4.8%</div><div class="kpi-delta down">+1.3%</div></div>
                      <div class="kpi-box"><div class="kpi-label">外送占比</div><div class="kpi-val tabular-nums">31.2%</div><div class="kpi-delta up">+4.0%</div></div>
                    </div>
                    <div class="card">
                      <div style="font-size:13px;font-weight:600;margin-bottom:8px;">各时段报损分布（点击可下钻）</div>
                      <div style="display:flex;flex-direction:column;gap:8px;font-size:12px;">
                        <div><div style="display:flex;justify-content:space-between;margin-bottom:3px;"><span>早高峰 07:30-10:30</span><span class="tabular-nums">1.2%</span></div><div class="progress-track"><div class="progress-fill success" style="width:24%;"></div></div></div>
                        <div><div style="display:flex;justify-content:space-between;margin-bottom:3px;"><span>午间 11:00-14:30</span><span class="tabular-nums">2.1%</span></div><div class="progress-track"><div class="progress-fill" style="width:42%;"></div></div></div>
                        <div><div style="display:flex;justify-content:space-between;margin-bottom:3px;"><span>周末下午 15:00-17:00（异常偏高）</span><span class="tabular-nums" style="color:var(--danger);font-weight:600;">6.4%</span></div><div class="progress-track"><div class="progress-fill warning" style="width:86%;"></div></div></div>
                      </div>
                    </div>
                    <div class="card">
                      <div style="font-size:13px;font-weight:600;margin-bottom:6px;">林泽的执行建议</div>
                      <div style="font-size:12px;color:var(--text-secondary);line-height:1.6;">
                        建议把周末下午 15:00 后的烘焙解冻批次下调 15%，同时用本周六 798 画廊茶歇团单消化高毛利冷餐与美式整壶。
                      </div>
                    </div>
                  </div>
                ` : `
                  <div style="padding:14px;display:flex;flex-direction:column;gap:12px;">
                    <img src="${D().assets.avatar}" alt="林泽" style="width:100%;height:260px;object-fit:cover;border-radius:16px;"/>
                    <div class="card">
                      <div style="font-size:15px;font-weight:700;">林泽 · 在你旁边</div>
                      <div style="font-size:12px;color:var(--text-secondary);margin-top:4px;">「哥，这个报表我看完了，周末下午糕点报损那块咱俩顺手改个解冻表就行，别太晚睡。」</div>
                    </div>
                  </div>
                `}
              </aside>
            ` : ''}
          </div>
        </div>

        ${state.floatingHelperOpen ? `
          <div class="card" style="position:fixed;bottom:24px;right:24px;width:320px;z-index:200;box-shadow:var(--shadow-float);border-color:var(--brand-border);">
            <div style="display:flex;align-items:center;justify-content:space-between;margin-bottom:10px;">
              <div style="display:flex;align-items:center;gap:8px;">
                <img src="${D().assets.avatar}" class="avatar avatar-sm" alt="林泽"/>
                <div><div style="font-size:13px;font-weight:700;">林泽 · 桌面悬浮助手</div><div style="font-size:11px;color:var(--text-tertiary);">快捷键 ⌥ + Space 唤起</div></div>
              </div>
              <button class="btn btn-sm btn-secondary" data-action="toggle-floating-helper">收起</button>
            </div>
            <div style="display:flex;gap:6px;flex-wrap:wrap;margin-bottom:10px;">
              <button class="btn btn-sm btn-soft" data-action="show-toast" data-toast="正在分析当前屏幕内容...">分析当前屏幕</button>
              <button class="btn btn-sm btn-secondary" data-action="show-toast" data-toast="已开启快速语音提问">语音快问</button>
            </div>
            <div class="composer-bar"><input class="composer-input" style="min-height:32px;font-size:13px;" placeholder="拖入文件或选中文字提问..." /></div>
          </div>
        ` : ''}
      </div>
    `;
  }

  /* ---- 12. Android Tablet 3-Column Workspace (1280 × 800) ---- */
  function renderTablet() {
    return `
      <div style="width:100%;max-width:1240px;display:flex;flex-direction:column;gap:14px;">
        <div>
          <div style="font-size:16px;font-weight:700;">12. Android 平板三栏工作界面（1280 × 800 横屏）</div>
          <div style="font-size:12px;color:var(--text-tertiary);">左栏会话与导航 · 中栏自然对话 · 右栏边聊边看经营报表 / 回响阅读 / 浏览器预览</div>
        </div>
        <div class="tablet-frame">
          <aside class="tablet-col-left">
            <div style="display:flex;align-items:center;gap:8px;padding:4px 6px 14px;">
              <img src="${D().assets.avatar}" class="avatar avatar-sm" alt="林泽"/>
              <div><div style="font-size:14px;font-weight:700;">林泽</div><div style="font-size:10px;color:var(--success);">● 在线</div></div>
            </div>
            <button class="desktop-nav-item active">${I().chat}<span>对话</span></button>
            <button class="desktop-nav-item">${I().today}<span>今天 (3)</span></button>
            <button class="desktop-nav-item">${I().linze}<span>林泽主页</span></button>
            <button class="desktop-nav-item">${I().workbench}<span>工作台</span></button>
            <button class="desktop-nav-item">${I().book}<span>回响阅读</span></button>
            <div class="screen-idx-title" style="margin-top:14px;">最近会话</div>
            <button class="desktop-nav-item active" style="font-size:12px;">798门店经营与讲稿</button>
            <button class="desktop-nav-item" style="font-size:12px;">鲜度管家 2.0 验收</button>
            <button class="desktop-nav-item" style="font-size:12px;">《纳瓦尔宝典》共读</button>
          </aside>

          <section class="tablet-col-mid">
            <div class="mobile-header">
              <div style="font-size:15px;font-weight:700;">798门店经营与讲稿</div>
              <div style="display:flex;gap:6px;">
                <button class="icon-btn">${I().phone}</button>
                <button class="icon-btn">${I().video}</button>
              </div>
            </div>
            <div style="flex:1;overflow-y:auto;padding:16px;display:flex;flex-direction:column;gap:12px;">
              <div class="msg-row user"><div class="msg-col"><div class="bubble bubble-user">把798门店本周报损异常和《伙伴会10分钟讲稿》并排给我看一下，我顺手改两句。</div></div></div>
              <div class="msg-row">
                <img src="${D().assets.avatar}" class="avatar avatar-sm" alt="林泽"/>
                <div class="msg-col" style="max-width:88%;">
                  <div class="bubble bubble-ai">已经摊在右边了哥。开场我按你平时跟伙伴说话的语气写的，不端着，重点讲清楚周末下午解冻量和 798 画廊茶歇团单两件事。你直接点右边改，改完我同步存成 PDF。</div>
                </div>
              </div>
            </div>
            <div class="chat-composer-wrap">
              <div class="composer-bar">
                <button class="icon-btn" style="width:34px;height:34px;">${I().plus}</button>
                <input class="composer-input" placeholder="边看右边文稿边跟林泽说修改意见..." />
                <button class="composer-send">${I().send}</button>
              </div>
            </div>
          </section>

          <aside class="tablet-col-right">
            <div class="mobile-header">
              <span style="font-size:13px;font-weight:700;">文档预览 · 伙伴周会10分钟讲稿.md</span>
              <span class="badge badge-brand">可编辑</span>
            </div>
            <div style="padding:16px;display:flex;flex-direction:column;gap:12px;font-size:13px;line-height:1.7;">
              <div style="font-size:16px;font-weight:700;">798门店 W48 伙伴周会提纲（10分钟）</div>
              <div class="card" style="padding:12px;">
                <div style="font-weight:600;margin-bottom:4px;">1. 开场肯定（2分钟）</div>
                <div style="color:var(--text-secondary);">这周净销售额环比涨了 8.4%，客单价稳在 ¥41.6，高峰期出品节奏非常稳，大家辛苦了。</div>
              </div>
              <div class="card" style="padding:12px;">
                <div style="font-weight:600;margin-bottom:4px;">2. 一个需要一起盯紧的点（4分钟）</div>
                <div style="color:var(--text-secondary);">周末 15:00-17:00 糕点报损率升到 6.4%。下周开始下午场解冻批次先减 15%，快售罄再补烤。</div>
              </div>
              <div class="card" style="padding:12px;">
                <div style="font-weight:600;margin-bottom:4px;">3. 本周六新增机会（4分钟）</div>
                <div style="color:var(--text-secondary);">对面 D08 画廊周六下午有百人摄影展开幕，我们正在谈茶歇团单，确认后提前排 1 位伙伴支援备料。</div>
              </div>
            </div>
          </aside>
        </div>
      </div>
    `;
  }

  /* ---- Android Widgets & System Notifications ---- */
  function renderWidgets() {
    return `
      <div class="showcase-container">
        <div>
          <div style="font-size:18px;font-weight:700;">Android 桌面小组件与系统通知</div>
          <div style="font-size:13px;color:var(--text-tertiary);">覆盖 1×1、2×2、4×2、4×4 桌面小组件、后台语音通话常驻通知与高风险操作审批通知</div>
        </div>

        <div class="widget-grid">
          <!-- 1x1 & 2x2 -->
          <div style="display:flex;gap:16px;align-items:flex-start;">
            <div class="card" style="width:92px;height:92px;padding:10px;display:flex;flex-direction:column;align-items:center;justify-content:center;gap:6px;border-radius:22px;">
              <img src="${D().assets.avatar}" class="avatar avatar-md" alt="林泽"/>
              <span style="font-size:11px;font-weight:600;">问林泽</span>
            </div>
            <div class="card" style="width:176px;height:176px;padding:0;overflow:hidden;position:relative;border-radius:24px;">
              <img src="${D().assets.avatar}" alt="林泽2x2小组件" style="width:100%;height:100%;object-fit:cover;"/>
              <div style="position:absolute;inset:0;background:linear-gradient(to top, rgba(16,17,20,0.8), transparent 55%);"></div>
              <div style="position:absolute;bottom:12px;left:12px;right:12px;color:#FFF;">
                <div style="font-size:13px;font-weight:700;">林泽 · 2×2</div>
                <div style="font-size:11px;opacity:0.9;">「哥，下班了没？」</div>
              </div>
            </div>
          </div>

          <!-- 4x2 Quick Chat & Voice Call -->
          <div class="card" style="border-radius:24px;padding:16px;">
            <div style="display:flex;align-items:center;justify-content:space-between;margin-bottom:12px;">
              <div style="display:flex;align-items:center;gap:10px;">
                <img src="${D().assets.avatar}" class="avatar avatar-md" alt="林泽"/>
                <div>
                  <div style="font-size:14px;font-weight:700;">林泽 · 4×2 快捷入口</div>
                  <div style="font-size:12px;color:var(--text-secondary);">「昨晚那份经营报告给你留着呢」</div>
                </div>
              </div>
            </div>
            <div style="display:grid;grid-template-columns:1fr 1fr;gap:8px;">
              <button class="btn btn-primary btn-sm" data-action="switch-platform" data-platform="mobile">${I().chat}<span>发消息</span></button>
              <button class="btn btn-soft btn-sm" data-action="switch-platform" data-platform="mobile" data-mobile-screen="voice-call">${I().phone}<span>语音电话</span></button>
            </div>
          </div>

          <!-- 4x4 Smart Brief & Task Status -->
          <div class="card" style="border-radius:24px;padding:16px;">
            <div style="display:flex;justify-content:space-between;align-items:center;margin-bottom:10px;">
              <span style="font-size:14px;font-weight:700;">4×4 智能简报与任务</span>
              <span class="badge badge-brand">今天 3 项</span>
            </div>
            <div style="display:flex;flex-direction:column;gap:8px;font-size:12px;">
              <div style="padding:8px 10px;background:var(--bg-page);border-radius:10px;display:flex;justify-content:space-between;">
                <span>● 798 画廊茶歇商机</span><span style="color:var(--brand-primary);font-weight:600;">周六</span>
              </div>
              <div style="padding:8px 10px;background:var(--bg-page);border-radius:10px;display:flex;justify-content:space-between;">
                <span>✓ 鲜度管家 2.0 迁移测试</span><span style="color:var(--success);font-weight:600;">待验收</span>
              </div>
              <div style="padding:8px 10px;background:var(--bg-page);border-radius:10px;display:flex;justify-content:space-between;">
                <span>! 2 个重复 AI 订阅提醒</span><span style="color:var(--warning);font-weight:600;">省¥148</span>
              </div>
            </div>
          </div>

          <!-- System Notification Banner -->
          <div class="card" style="border-radius:20px;padding:14px;box-shadow:var(--shadow-md);">
            <div style="display:flex;align-items:center;gap:10px;margin-bottom:8px;">
              <img src="${D().assets.avatar}" class="avatar avatar-sm" alt="林泽"/>
              <div style="flex:1;">
                <div style="font-size:13px;font-weight:700;">林泽 · 正在通话中 (03:18)</div>
                <div style="font-size:11px;color:var(--text-tertiary);">Mac mini 文件已发送至手机 · 点击返回通话</div>
              </div>
              <span class="badge badge-danger">挂断</span>
            </div>
          </div>
        </div>
      </div>
    `;
  }

  /* ---- Complete Design System Explorer ---- */
  function renderDesignSystem() {
    const swatches = [
      { name: "品牌蓝 Primary", hex: "#326BFF", dark: "#7197FF", bg: "var(--brand-primary)" },
      { name: "浅蓝 Brand Soft", hex: "#EAF1FF", dark: "14% Alpha", bg: "var(--brand-soft)" },
      { name: "主背景 Page", hex: "#FAFAFB", dark: "#101114", bg: "var(--bg-page)" },
      { name: "内容面 Surface", hex: "#FFFFFF", dark: "#191B20", bg: "var(--bg-surface)" },
      { name: "主文字 Text", hex: "#17181C", dark: "#F5F5F7", bg: "var(--text-primary)" },
      { name: "成功绿 Success", hex: "#20A675", dark: "#34D399", bg: "var(--success)" },
      { name: "提醒橙 Warning", hex: "#F59E0B", dark: "#FBBF24", bg: "var(--warning)" },
      { name: "危险红 Danger", hex: "#E5484D", dark: "#F87171", bg: "var(--danger)" }
    ];

    return `
      <div class="showcase-container">
        <!-- Brand Logos & App Icons -->
        <div class="card">
          <div style="font-size:16px;font-weight:700;margin-bottom:4px;">1. 品牌标识与全平台应用图标（Brand Identity）</div>
          <div style="font-size:12px;color:var(--text-tertiary);margin-bottom:16px;">极简运动感 LZ 字标 + 球衣号 #11 视觉基因 + 原创人物头像；无光球、无机器人、无紫光渐变</div>
          <div style="display:flex;flex-wrap:wrap;gap:20px;align-items:center;">
            <!-- Android Adaptive -->
            <div style="text-align:center;">
              <div style="width:68px;height:68px;border-radius:50%;background:#17181C;color:#FFF;display:flex;flex-direction:column;align-items:center;justify-content:center;font-weight:800;font-size:22px;letter-spacing:-0.05em;position:relative;overflow:hidden;margin:0 auto 6px;">
                <span>LZ</span><div style="position:absolute;bottom:0;left:0;right:0;height:6px;background:#326BFF;"></div>
              </div>
              <div style="font-size:11px;color:var(--text-secondary);">Android 自适应</div>
            </div>
            <!-- macOS Squircle -->
            <div style="text-align:center;">
              <div style="width:68px;height:68px;border-radius:16px;background:linear-gradient(160deg,#1F232B,#101114);color:#FFF;display:flex;align-items:center;justify-content:center;font-weight:800;font-size:22px;letter-spacing:-0.05em;box-shadow:var(--shadow-md);position:relative;overflow:hidden;margin:0 auto 6px;">
                <span>LZ</span><div style="position:absolute;bottom:0;left:0;right:0;height:5px;background:#326BFF;"></div>
              </div>
              <div style="font-size:11px;color:var(--text-secondary);">macOS / iOS</div>
            </div>
            <!-- Light Version -->
            <div style="text-align:center;">
              <div style="width:68px;height:68px;border-radius:16px;background:#FFFFFF;color:#17181C;border:1px solid var(--border-default);display:flex;align-items:center;justify-content:center;font-weight:800;font-size:22px;letter-spacing:-0.05em;position:relative;overflow:hidden;margin:0 auto 6px;">
                <span>LZ</span><div style="position:absolute;bottom:0;left:0;right:0;height:5px;background:#326BFF;"></div>
              </div>
              <div style="font-size:11px;color:var(--text-secondary);">浅色版 / Windows</div>
            </div>
            <!-- Mono Version -->
            <div style="text-align:center;">
              <div style="width:68px;height:68px;border-radius:14px;background:#17181C;color:#FFFFFF;display:flex;align-items:center;justify-content:center;font-weight:800;font-size:22px;letter-spacing:-0.05em;margin:0 auto 6px;">
                <span>LZ</span>
              </div>
              <div style="font-size:11px;color:var(--text-secondary);">黑白单色 / GitHub</div>
            </div>
            <!-- Character Avatar Icon -->
            <div style="text-align:center;">
              <img src="${D().assets.avatar}" alt="人物头像版" style="width:68px;height:68px;border-radius:16px;object-fit:cover;margin:0 auto 6px;box-shadow:var(--shadow-sm);"/>
              <div style="font-size:11px;color:var(--text-secondary);">人物头像版</div>
            </div>
            <!-- Wordmark -->
            <div style="padding-left:16px;border-left:1px solid var(--border-light);">
              <div style="font-size:26px;font-weight:800;letter-spacing:-0.03em;">LinZe <span style="color:var(--brand-primary);font-weight:600;">林泽</span></div>
              <div style="font-size:12px;color:var(--text-tertiary);">Personal AI Companion & Autonomous Agent · #11</div>
            </div>
          </div>
        </div>

        <!-- Character Consistency Sheet -->
        <div class="card">
          <div style="font-size:16px;font-weight:700;margin-bottom:4px;">2. 林泽人物视觉基准（Character Consistency Sheet）</div>
          <div style="font-size:12px;color:var(--text-tertiary);margin-bottom:14px;">22岁 · 187cm · 体育教育专业校篮球队 · 真实自然肤质与日光摄影，严禁磨皮、二次元与抽象光体</div>
          <div style="display:grid;grid-template-columns:repeat(auto-fit,minmax(240px,1fr));gap:16px;">
            <div class="card-subtle" style="padding:12px;">
              <img src="${D().assets.avatar}" alt="校园白T头像基准" style="width:100%;height:240px;object-fit:cover;object-position:50% 22%;border-radius:12px;margin-bottom:8px;"/>
              <div style="font-weight:600;font-size:13px;">基准场景 A：校园日光白T（头像 / 个人主页）</div>
              <div style="font-size:11px;color:var(--text-tertiary);margin-top:2px;">清爽短黑发、浓眉、阳光感染力微笑、自然肤质</div>
            </div>
            <div class="card-subtle" style="padding:12px;">
              <img src="${D().assets.voiceCallBg}" alt="球场训练后语音通话基准" style="width:100%;height:240px;object-fit:cover;object-position:50% 24%;border-radius:12px;margin-bottom:8px;"/>
              <div style="font-weight:600;font-size:13px;">基准场景 B：训练后篮球场边（实时语音 / 视频通话）</div>
              <div style="font-size:11px;color:var(--text-tertiary);margin-top:2px;">白色 #11 篮球背心、微湿短发、傍晚侧光、直视镜头</div>
            </div>
          </div>
        </div>

        <!-- Color Tokens -->
        <div class="card">
          <div style="font-size:16px;font-weight:700;margin-bottom:12px;">3. 色彩规范（Light & Dark Tokens）</div>
          <div class="ds-swatch-grid">
            ${swatches.map(s => `
              <div class="ds-swatch">
                <div class="ds-swatch-color" style="background:${s.bg};border-bottom:1px solid var(--border-light);"></div>
                <div class="ds-swatch-info">
                  <div style="font-weight:600;">${s.name}</div>
                  <div style="font-size:11px;color:var(--text-tertiary);" class="tabular-nums">浅: ${s.hex} · 深: ${s.dark}</div>
                </div>
              </div>
            `).join("")}
          </div>
        </div>

        <!-- System States -->
        <div class="card">
          <div style="font-size:16px;font-weight:700;margin-bottom:12px;">4. 关键系统状态（加载 / 空状态 / 离线 / 错误 / 成功）</div>
          <div style="display:grid;grid-template-columns:repeat(auto-fit,minmax(260px,1fr));gap:12px;">
            <div class="state-banner success"><span>✓</span><span>已同步 Mac mini 与群晖 NAS 最新快照</span></div>
            <div class="state-banner offline"><span>●</span><span>当前处于离线模式：本地模型 Ollama 可继续对话</span></div>
            <div class="state-banner error"><span>!</span><span>798 画廊页面访问超时，已自动切换备用检索通道</span></div>
            <div class="card-subtle" style="padding:10px;display:flex;flex-direction:column;gap:6px;">
              <div class="skeleton" style="height:12px;width:60%;"></div>
              <div class="skeleton" style="height:10px;width:90%;"></div>
            </div>
          </div>
        </div>
      </div>
    `;
  }

  return { renderDesktop, renderTablet, renderWidgets, renderDesignSystem };
})();
