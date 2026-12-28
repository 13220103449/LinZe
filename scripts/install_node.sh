#!/usr/bin/env bash
# 林泽（LinZe）轻量反向连接执行节点一键安装脚本（macOS / Linux，无需公网 IP / 端口映射）
# 用法：bash scripts/install_node.sh --hub https://linze.dhmip.cn --invite lz_join_xxx [--dir ~/LinZe] [--egress cn|us|jp|sg|eu]
set -euo pipefail

HUB=""
INVITE=""
INSTALL_DIR="${HOME}/LinZe"
BRANCH="v2"
REPO="https://github.com/13220103449/LinZe.git"
EGRESS="unknown"
PHYS="unknown"

while [[ $# -gt 0 ]]; do
  case "$1" in
    --hub) HUB="$2"; shift 2 ;;
    --invite) INVITE="$2"; shift 2 ;;
    --dir) INSTALL_DIR="$2"; shift 2 ;;
    --branch) BRANCH="$2"; shift 2 ;;
    --egress) EGRESS="$2"; shift 2 ;;
    --physical) PHYS="$2"; shift 2 ;;
    *) echo "未知参数: $1" >&2; exit 2 ;;
  esac
done

if [[ -z "$HUB" ]]; then
  echo "错误：必须指定 --hub <主节点地址>" >&2
  exit 2
fi

PY_BIN=""
for cand in python3.13 python3.12 python3.11 python3.10 python3; do
  if command -v "$cand" >/dev/null 2>&1; then
    ver="$("$cand" -c 'import sys; print(f"{sys.version_info[0]}.{sys.version_info[1]}")')"
    major="${ver%%.*}"; minor="${ver#*.}"
    if (( major > 3 || (major == 3 && minor >= 10) )); then
      PY_BIN="$(command -v "$cand")"
      break
    fi
  fi
done
if [[ -z "$PY_BIN" ]]; then
  echo "错误：未找到 Python 3.10+，请先安装 Python 3.10+。" >&2
  exit 1
fi
echo "[1/4] 使用 Python: $PY_BIN ($("$PY_BIN" --version))"

if [[ -d "$INSTALL_DIR/.git" ]]; then
  echo "[2/4] 更新已有林泽目录: $INSTALL_DIR ($BRANCH)"
  git -C "$INSTALL_DIR" fetch origin "$BRANCH"
  git -C "$INSTALL_DIR" checkout "$BRANCH"
  git -C "$INSTALL_DIR" pull --ff-only origin "$BRANCH"
else
  echo "[2/4] 克隆林泽仓库: $REPO ($BRANCH) -> $INSTALL_DIR"
  git clone -b "$BRANCH" "$REPO" "$INSTALL_DIR"
fi

LOG_DIR="${HOME}/.linze"
mkdir -p "$LOG_DIR"
chmod 700 "$LOG_DIR"
CFG_PATH="${LOG_DIR}/worker.json"

WORKER_ARGS=(worker --hub "$HUB" --worker-config "$CFG_PATH" --egress "$EGRESS" --physical "$PHYS")
if [[ -n "$INVITE" ]]; then
  WORKER_ARGS+=(--invite "$INVITE")
fi

echo "[3/4] 启动反向连接 Worker 并校验真实配对与轮询（无需开放入站端口）..."
cd "$INSTALL_DIR"
ONCE_OUT="$("$PY_BIN" -m muse "${WORKER_ARGS[@]}" --once)"
echo "$ONCE_OUT"
"$PY_BIN" - "$ONCE_OUT" <<'PY'
import json, sys
raw = sys.argv[1].strip().splitlines()[-1]
obj = json.loads(raw)
if not obj.get("ok"):
    raise SystemExit(f"Worker 自检失败：{obj}")
print(f"[校验通过] node_id={obj.get('node_id')} delivered={obj.get('delivered')} status={obj.get('status')}")
PY

# 配置持久化后台运行（macOS launchd / Linux nohup 或 systemd）
OS_NAME="$(uname -s)"
if [[ "$OS_NAME" == "Darwin" ]]; then
  PLIST="${HOME}/Library/LaunchAgents/com.linze.worker.plist"
  mkdir -p "${HOME}/Library/LaunchAgents"
  cat > "$PLIST" <<EOF
<?xml version="1.0" encoding="UTF-8"?>
<!DOCTYPE plist PUBLIC "-//Apple//DTD PLIST 1.0//EN" "http://www.apple.com/DTDs/PropertyList-1.0.dtd">
<plist version="1.0"><dict>
  <key>Label</key><string>com.linze.worker</string>
  <key>WorkingDirectory</key><string>${INSTALL_DIR}</string>
  <key>ProgramArguments</key><array>
    <string>${PY_BIN}</string><string>-m</string><string>muse</string>
    <string>worker</string><string>--hub</string><string>${HUB}</string>
    <string>--worker-config</string><string>${CFG_PATH}</string>
  </array>
  <key>RunAtLoad</key><true/>
  <key>KeepAlive</key><true/>
  <key>StandardOutPath</key><string>${LOG_DIR}/worker.log</string>
  <key>StandardErrorPath</key><string>${LOG_DIR}/worker.err.log</string>
</dict></plist>
EOF
  launchctl bootout "gui/$(id -u)/com.linze.worker" 2>/dev/null || true
  launchctl bootstrap "gui/$(id -u)" "$PLIST"
  echo "[4/4] 已配置 macOS LaunchAgent 持久化运行: com.linze.worker"
else
  pkill -f "muse worker --hub" 2>/dev/null || true
  nohup "$PY_BIN" -m muse worker --hub "$HUB" --worker-config "$CFG_PATH" >> "${LOG_DIR}/worker.log" 2>&1 &
  echo "[4/4] 已在后台拉起 Linux Worker (PID $!), 日志: ${LOG_DIR}/worker.log"
fi
echo "✅ 完成！节点已主动接入 $HUB（凭据保存在 $CFG_PATH，权限 0600，不包含主节点管理员密钥）。"
