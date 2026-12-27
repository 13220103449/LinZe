#!/usr/bin/env bash
set -euo pipefail
cd "$(dirname "$0")/linze-sentinel"

if ! command -v wrangler >/dev/null 2>&1; then
  echo "❌ 未检测到 wrangler，请先运行：npm install -g wrangler"
  exit 1
fi

if ! wrangler whoami >/dev/null 2>&1; then
  echo "🔐 尚未登录 Cloudflare，正在打开浏览器授权…"
  wrangler login
fi

if grep -q "REPLACE_WITH_D1_DATABASE_ID" wrangler.toml; then
  echo "🗄️  正在创建 D1 数据库 linze-sentinel-db…"
  OUT="$(wrangler d1 create linze-sentinel-db 2>&1 || true)"
  echo "$OUT"
  DB_ID="$(echo "$OUT" | grep -Eo '[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}' | head -n 1 || true)"
  if [ -z "$DB_ID" ]; then
    echo "ℹ️  如数据库已存在，请运行：wrangler d1 list，并将 database_id 填入 cloudflare/linze-sentinel/wrangler.toml"
    exit 1
  fi
  python3 -c "
import pathlib
p = pathlib.Path('wrangler.toml')
p.write_text(p.read_text().replace('REPLACE_WITH_D1_DATABASE_ID', '$DB_ID'))
"
fi

echo "📐 应用 D1 schema…"
wrangler d1 execute linze-sentinel-db --remote --file=schema.sql

echo "🚀 部署 linze-sentinel Worker…"
wrangler deploy
echo "✅ 完成！可在 Cloudflare Dashboard → Workers → linze-sentinel → Domains & Routes 绑定 status.dhmip.cn"
