#!/usr/bin/env bash
set -euo pipefail

PROJECT_DIR="$(cd "$(dirname "$0")/.." && pwd)"
PLIST="$HOME/Library/LaunchAgents/com.linze.agent.plist"
PYTHON_BIN="$(command -v python3)"
LOG_DIR="$PROJECT_DIR/data"
mkdir -p "$HOME/Library/LaunchAgents" "$LOG_DIR"

# Include Homebrew/NVM paths so `mmx` works inside launchd
PATH_ENV="/opt/homebrew/bin:/usr/local/bin:/usr/bin:/bin:/usr/sbin:/sbin:$(dirname "$PYTHON_BIN"):$(dirname "$(command -v mmx 2>/dev/null || echo /opt/homebrew/bin/mmx)")"

cat > "$PLIST" <<EOF
<?xml version="1.0" encoding="UTF-8"?>
<!DOCTYPE plist PUBLIC "-//Apple//DTD PLIST 1.0//EN" "http://www.apple.com/DTDs/PropertyList-1.0.dtd">
<plist version="1.0">
<dict>
  <key>Label</key>
  <string>com.linze.agent</string>
  <key>ProgramArguments</key>
  <array>
    <string>${PYTHON_BIN}</string>
    <string>-m</string>
    <string>muse</string>
    <string>serve</string>
    <string>--port</string>
    <string>8765</string>
  </array>
  <key>WorkingDirectory</key>
  <string>${PROJECT_DIR}</string>
  <key>EnvironmentVariables</key>
  <dict>
    <key>PATH</key>
    <string>${PATH_ENV}</string>
  </dict>
  <key>RunAtLoad</key>
  <true/>
  <key>KeepAlive</key>
  <true/>
  <key>StandardOutPath</key>
  <string>${LOG_DIR}/launchd.out.log</string>
  <key>StandardErrorPath</key>
  <string>${LOG_DIR}/launchd.err.log</string>
</dict>
</plist>
EOF

# Stop any existing foreground instance on 8765 before loading launchd
lsof -ti :8765 | xargs -r kill 2>/dev/null || true
sleep 0.4
launchctl unload "$PLIST" 2>/dev/null || true
launchctl load -w "$PLIST"
sleep 1.2

LAN_IP="$(ipconfig getifaddr en0 2>/dev/null || ipconfig getifaddr en1 2>/dev/null || echo '<你的Mac局域网IP>')"
echo "✅ 林泽已设置为 macOS 开机自启（launchd: com.linze.agent）"
echo "   本机访问：http://127.0.0.1:8765/"
echo "   局域网IP：http://${LAN_IP}:8765/ （需在 config.json 中设 server.host 为 0.0.0.0 并配置 access_token）"
if command -v tailscale >/dev/null 2>&1; then
  TS_IP="$(tailscale ip -4 2>/dev/null || true)"
  [ -n "$TS_IP" ] && echo "   Tailscale：http://${TS_IP}:8765/"
else
  echo "   外网直连建议安装 Tailscale：brew install --cask tailscale"
fi
echo "   卸载自启：bash scripts/uninstall_launchd.sh"
