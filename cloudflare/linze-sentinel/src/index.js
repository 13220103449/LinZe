/**
 * LinZe Cloudflare Worker Sentinel + D1 Uptime Ledger (Free Tier friendly).
 *
 * - Cron Trigger (every 5 min): probes ORIGIN_URL/api/ping, records latency &
 *   version in D1, and prunes old rows to stay well under D1's 500 MB cap.
 * - HTTP `/_sentinel/status`: JSON uptime summary from D1.
 * - HTTP `/`: friendly mobile-ready status page (shows offline fallback if the
 *   Mac mini / Tunnel is restarting or disconnected instead of raw CF 1033/502).
 *
 * Note: keep this Worker on a dedicated status subdomain (e.g. status.dhmip.cn)
 * so long-lived SSE `/api/events` streams on linze.dhmip.cn are never capped
 * by the Free tier's 10 ms CPU limit.
 */

function escapeHtml(s) {
  return String(s || '')
    .replace(/&/g, '&amp;')
    .replace(/</g, '&lt;')
    .replace(/>/g, '&gt;')
    .replace(/"/g, '&quot;');
}

async function probeOrigin(env) {
  const base = (env.ORIGIN_URL || 'https://linze.dhmip.cn').replace(/\/+$/, '');
  const url = base + (env.PING_PATH || '/api/ping');
  const start = Date.now();
  try {
    const controller = new AbortController();
    const timer = setTimeout(() => controller.abort(), 6000);
    const resp = await fetch(url, {
      method: 'GET',
      headers: { 'User-Agent': 'LinZe-CF-Sentinel/1.0' },
      signal: controller.signal,
    });
    clearTimeout(timer);
    const latency = Date.now() - start;
    let version = '';
    let ok = resp.ok;
    if (resp.ok) {
      try {
        const data = await resp.json();
        version = String(data.version || '');
        ok = Boolean(data.ok !== false);
      } catch (_) {}
    }
    return {
      checked_at: new Date().toISOString(),
      ok: ok ? 1 : 0,
      http_status: resp.status,
      latency_ms: latency,
      version,
      note: ok ? 'online' : `http_${resp.status}`,
    };
  } catch (err) {
    return {
      checked_at: new Date().toISOString(),
      ok: 0,
      http_status: 0,
      latency_ms: Date.now() - start,
      version: '',
      note: String((err && err.message) || 'unreachable').slice(0, 120),
    };
  }
}

async function recordProbe(env, row) {
  if (!env.DB) return;
  await env.DB.prepare(
    'INSERT INTO health_checks (checked_at, ok, http_status, latency_ms, version, note) VALUES (?, ?, ?, ?, ?, ?)'
  ).bind(row.checked_at, row.ok, row.http_status, row.latency_ms, row.version, row.note).run();
  const maxKeep = Math.max(100, Number(env.MAX_KEEP_ROWS || 2000));
  await env.DB.prepare(
    'DELETE FROM health_checks WHERE id NOT IN (SELECT id FROM health_checks ORDER BY id DESC LIMIT ?)'
  ).bind(maxKeep).run();
}

async function loadRecent(env, limit = 24) {
  if (!env.DB) return [];
  const res = await env.DB.prepare(
    'SELECT checked_at, ok, http_status, latency_ms, version, note FROM health_checks ORDER BY id DESC LIMIT ?'
  ).bind(limit).all();
  return res.results || [];
}

function renderStatusHtml(originUrl, latest, recent) {
  const isUp = Boolean(latest && latest.ok);
  const color = isUp ? '#16a34a' : '#dc2626';
  const badge = isUp ? '在线正常' : '暂不可达 / 重启中';
  const upCount = recent.filter((r) => r.ok).length;
  const pct = recent.length ? ((upCount / recent.length) * 100).toFixed(1) : '--';
  const dots = [...recent].reverse().map((r) => {
    const bg = r.ok ? '#22c55e' : '#ef4444';
    const title = escapeHtml(`${r.checked_at} · ${r.ok ? r.latency_ms + 'ms' : r.note}`);
    return `<span title="${title}" style="flex:1;height:20px;border-radius:4px;background:${bg}"></span>`;
  }).join('');
  return `<!doctype html>
<html lang="zh-CN"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<meta http-equiv="refresh" content="30">
<title>林泽状态监控 · Cloudflare 哨兵</title>
<style>
body{margin:0;padding:24px;font-family:-apple-system,BlinkMacSystemFont,"Segoe UI",sans-serif;background:#f8fafc;color:#0f172a}
.card{max-width:520px;margin:10vh auto 0;background:#fff;border:1px solid #e2e8f0;border-radius:16px;padding:24px;box-shadow:0 8px 30px rgba(15,23,42,.06)}
.pill{display:inline-block;padding:4px 10px;border-radius:999px;font-size:13px;font-weight:600;color:#fff;background:${color}}
.bar{display:flex;gap:3px;margin:14px 0}
.btn{display:inline-block;margin-top:14px;padding:9px 16px;border-radius:10px;background:#2563eb;color:#fff;text-decoration:none;font-size:14px}
small{color:#64748b}
</style></head><body><div class="card">
<h2 style="margin:0 0 8px">林泽（LinZe）状态哨兵</h2>
<span class="pill">${badge}</span>
<p style="margin:12px 0 4px;font-size:14px">目标地址：<code>${escapeHtml(originUrl)}</code></p>
<p style="margin:4px 0;font-size:14px">当前版本：<b>${escapeHtml((latest && latest.version) || '未知')}</b> · 延迟：<b>${latest ? latest.latency_ms + ' ms' : '--'}</b></p>
<p style="margin:4px 0;font-size:14px">近 ${recent.length} 次可用率：<b>${pct}%</b></p>
<div class="bar">${dots}</div>
<small>最近探测：${escapeHtml((latest && latest.checked_at) || '暂无')} · 每 30 秒自动刷新</small><br>
<a class="btn" href="${escapeHtml(originUrl)}">${isUp ? '进入林泽' : '重试连接'}</a>
</div></body></html>`;
}

export default {
  async scheduled(_event, env, ctx) {
    ctx.waitUntil((async () => {
      const row = await probeOrigin(env);
      await recordProbe(env, row);
    })());
  },

  async fetch(request, env) {
    const url = new URL(request.url);
    const originUrl = (env.ORIGIN_URL || 'https://linze.dhmip.cn').replace(/\/+$/, '');
    if (url.pathname === '/_sentinel/probe') {
      const row = await probeOrigin(env);
      await recordProbe(env, row);
      return Response.json({ ok: true, probe: row });
    }
    const recent = await loadRecent(env, 24);
    const latest = recent[0] || await probeOrigin(env);
    if (url.pathname === '/_sentinel/status') {
      return Response.json({
        ok: Boolean(latest && latest.ok),
        origin: originUrl,
        latest,
        recent_count: recent.length,
        recent,
      });
    }
    return new Response(renderStatusHtml(originUrl, latest, recent), {
      headers: {
        'Content-Type': 'text/html; charset=utf-8',
        'Cache-Control': 'no-store',
        'X-Content-Type-Options': 'nosniff',
      },
    });
  },
};
