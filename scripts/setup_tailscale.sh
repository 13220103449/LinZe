#!/usr/bin/env bash
set -euo pipefail

# Helper to verify/guide Tailscale private HTTPS/mesh access for LinZe
if ! command -v tailscale >/dev/null 2>&1; then
  echo "未检测到 Tailscale，请先安装："
  echo "  brew install --cask tailscale"
  echo "安装后打开 Tailscale 登录，与你的手机/平板保持同一账号。"
  exit 0
fi

TS_IP="$(tailscale ip -4 2>/dev/null || true)"
if [ -z "$TS_IP" ]; then
  echo "Tailscale 已安装，但当前未登录或未启动，请先运行：tailscale up"
  exit 0
fi

echo "✅ Tailscale 在线 IP: $TS_IP"
echo "   安卓 App 填入地址: http://${TS_IP}:8765"
echo "   如要启用 Tailscale 自动 HTTPS（仅你的私有网可见），可运行："
echo "     tailscale serve --bg 8765"
