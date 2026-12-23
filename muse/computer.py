"""Smart two-tier macOS desktop control: Tier 1 (AppleScript/hotkeys/clipboard) -> Tier 2 (screenshot + vision).

Zero third-party dependencies. Safe argument handling (no shell injection).
Every tool exposed to the LLM is strictly approval-gated (`approval=True`).
"""
from __future__ import annotations

import base64
import json
import platform
import re
import shutil
import subprocess
import time
import urllib.request
from pathlib import Path

_KEY_CODES = {
    "enter": 36, "return": 36, "tab": 48, "space": 49, "esc": 53, "escape": 53,
    "delete": 51, "backspace": 51, "up": 126, "down": 125, "left": 123, "right": 124,
}
_MOD_MAP = {
    "cmd": "command down", "command": "command down", "win": "command down",
    "shift": "shift down", "ctrl": "control down", "control": "control down",
    "alt": "option down", "option": "option down", "opt": "option down",
}


def is_macos() -> bool:
    return platform.system() == "Darwin"


def _esc_as(s: str) -> str:
    return (s or "").replace("\\", "\\\\").replace('"', '\\"')


def build_hotkey_applescript(hotkey: str) -> str:
    """Parse 'cmd+shift+n' / 'enter' / 'cmd+v' into a safe AppleScript System Events snippet."""
    parts = [p.strip().lower() for p in (hotkey or "").split("+") if p.strip()]
    if not parts:
        raise ValueError("快捷键为空")
    key = parts[-1]
    mods = [_MOD_MAP[m] for m in parts[:-1] if m in _MOD_MAP]
    using = f" using {{{', '.join(mods)}}}" if mods else ""
    if key in _KEY_CODES:
        return f'tell application "System Events" to key code {_KEY_CODES[key]}{using}'
    if len(key) == 1 and key.isalnum():
        return f'tell application "System Events" to keystroke "{key}"{using}'
    raise ValueError(f"不支持的按键：{key}")


def _run_osascript(script: str, timeout: int = 15) -> tuple[bool, str]:
    if not is_macos():
        return False, "当前系统不是 macOS，无法执行 AppleScript"
    try:
        r = subprocess.run(["osascript", "-e", script], capture_output=True, text=True, timeout=timeout)
        if r.returncode != 0:
            err = (r.stderr or r.stdout).strip()
            if "not allowed" in err.lower() or "1002" in err:
                return False, "需要 macOS 权限：请在「系统设置 → 隐私与安全性 → 无障碍 / 自动化」允许 Python/终端。"
            return False, err[:240]
        return True, (r.stdout or "").strip()
    except subprocess.TimeoutExpired:
        return False, "AppleScript 执行超时"
    except FileNotFoundError:
        return False, "未找到 osascript"


def open_app(app_name: str) -> tuple[bool, str]:
    app_name = (app_name or "").strip()
    if not app_name:
        return False, "应用名称为空"
    if not is_macos():
        return False, "当前系统不是 macOS"
    r = subprocess.run(["open", "-a", app_name], capture_output=True, text=True, timeout=15)
    if r.returncode != 0:
        return False, f"打开应用「{app_name}」失败：{(r.stderr or r.stdout).strip()[:180]}"
    time.sleep(0.5)
    ok, msg = _run_osascript(f'tell application "{_esc_as(app_name)}" to activate')
    return (True, f"已打开并切换到「{app_name}」") if ok else (True, f"已启动「{app_name}」（激活提示：{msg}）")


def send_hotkey(hotkey: str) -> tuple[bool, str]:
    try:
        script = build_hotkey_applescript(hotkey)
    except ValueError as e:
        return False, str(e)
    ok, msg = _run_osascript(script)
    return (True, f"已发送快捷键 {hotkey}") if ok else (False, msg)


def paste_text(text: str, press_enter: bool = False) -> tuple[bool, str]:
    """Copy UTF-8 text (Chinese/emoji safe) to clipboard via pbcopy and send Cmd+V (+ optional Enter)."""
    if not is_macos():
        return False, "当前系统不是 macOS"
    if not text:
        return False, "输入文本为空"
    try:
        subprocess.run(["pbcopy"], input=text.encode("utf-8"), check=True, timeout=5)
    except Exception as e:
        return False, f"写入剪贴板失败：{e}"
    ok, msg = send_hotkey("cmd+v")
    if not ok:
        return False, msg
    if press_enter:
        time.sleep(0.15)
        ok2, msg2 = send_hotkey("enter")
        if not ok2:
            return False, msg2
    return True, f"已输入 {len(text)} 个字符" + (" 并回车发送" if press_enter else "")


def tier1_app_action(app_name: str = "", hotkey: str = "", text: str = "", press_enter: bool = False) -> dict:
    """Tier 1: Fast, low-token AppleScript + hotkey + clipboard paste workflow."""
    steps = []
    if app_name:
        ok, msg = open_app(app_name)
        steps.append(msg)
        if not ok:
            return {"ok": False, "tier": "tier1_applescript", "steps": steps, "error": msg}
    if hotkey:
        ok, msg = send_hotkey(hotkey)
        steps.append(msg)
        if not ok:
            return {"ok": False, "tier": "tier1_applescript", "steps": steps, "error": msg}
        time.sleep(0.25)
    if text:
        ok, msg = paste_text(text, press_enter=press_enter)
        steps.append(msg)
        if not ok:
            return {"ok": False, "tier": "tier1_applescript", "steps": steps, "error": msg}
    if not steps:
        return {"ok": False, "tier": "tier1_applescript", "steps": [], "error": "未指定任何操作（应用/快捷键/文本）"}
    return {"ok": True, "tier": "tier1_applescript", "steps": steps}


def take_screenshot(data_dir: str | Path) -> tuple[bool, str]:
    if not is_macos():
        return False, "当前系统不是 macOS"
    sdir = Path(data_dir) / "screenshots"
    sdir.mkdir(parents=True, exist_ok=True)
    out = sdir / f"screen-{int(time.time() * 1000)}.png"
    r = subprocess.run(["screencapture", "-x", str(out)], capture_output=True, text=True, timeout=15)
    if r.returncode != 0 or not out.is_file() or out.stat().st_size == 0:
        return False, "截屏失败：请在「系统设置 → 隐私与安全性 → 录屏与系统录音」允许 Python/终端。"
    return True, str(out)


def _find_vision_llm(store, cfg: dict) -> dict | None:
    """Find an OpenAI-compatible vision-capable model from llm_pool or config.json."""
    from .llm_pool import get_pool
    vis_pat = re.compile(r"(gpt-4o|gpt-5|claude|gemini|vl|vision|qwen.*vl|minimax-m2)", re.I)
    for p in get_pool(store):
        if not p.get("enabled", True):
            continue
        for m in p.get("models") or []:
            if m.get("enabled", True) and vis_pat.search(m["id"]):
                return {"base_url": p["base_url"], "api_key": p.get("api_key", ""), "model": m["id"]}
    llm = (cfg or {}).get("llm") or {}
    if llm.get("base_url") and llm.get("model"):
        return {"base_url": llm["base_url"], "api_key": llm.get("api_key", ""), "model": llm["model"]}
    return None


def tier2_vision_click(goal: str, store, cfg: dict, dry_run: bool = False) -> dict:
    """Tier 2 fallback: screenshot + vision model coordinate lookup + click (via cliclick if installed)."""
    ok, path_or_err = take_screenshot(cfg["data_dir"])
    if not ok:
        return {"ok": False, "tier": "tier2_vision", "error": path_or_err}
    vis = _find_vision_llm(store, cfg)
    if not vis:
        return {
            "ok": False,
            "tier": "tier2_vision",
            "screenshot": path_or_err,
            "error": "已截屏，但未配置支持看图的 Vision 模型（请在「多厂商模型池」添加 GPT-4o / Claude / Gemini / Qwen-VL 等模型）。",
        }
    img_b64 = base64.b64encode(Path(path_or_err).read_bytes()).decode("ascii")
    payload = {
        "model": vis["model"],
        "max_tokens": 300,
        "messages": [{
            "role": "user",
            "content": [
                {"type": "text", "text": (
                    f"你要帮用户在 macOS 屏幕截图中找到目标并点击：{goal}\n"
                    '只返回一个 JSON：{"x_pct": 0到100的数字, "y_pct": 0到100的数字, "reason": "简短说明"}'
                )},
                {"type": "image_url", "image_url": {"url": f"data:image/png;base64,{img_b64}"}},
            ],
        }],
    }
    url = vis["base_url"].rstrip("/") + "/chat/completions"
    hdrs = {"Content-Type": "application/json"}
    if vis["api_key"]:
        hdrs["Authorization"] = f"Bearer {vis['api_key']}"
    try:
        req = urllib.request.Request(url, data=json.dumps(payload).encode("utf-8"), headers=hdrs, method="POST")
        with urllib.request.urlopen(req, timeout=45) as resp:
            data = json.loads(resp.read().decode("utf-8"))
        raw = data["choices"][0]["message"]["content"]
        m = re.search(r"\{.*\}", raw, re.S)
        coords = json.loads(m.group(0)) if m else {}
        xp, yp = float(coords.get("x_pct", -1)), float(coords.get("y_pct", -1))
        if not (0 <= xp <= 100 and 0 <= yp <= 100):
            return {"ok": False, "tier": "tier2_vision", "screenshot": path_or_err, "error": f"视觉模型未给出有效坐标：{raw[:160]}"}
    except Exception as e:
        return {"ok": False, "tier": "tier2_vision", "screenshot": path_or_err, "error": f"视觉模型识别失败：{e}"}

    if dry_run:
        return {"ok": True, "tier": "tier2_vision", "screenshot": path_or_err, "coords": coords}

    # Resolve logical screen size via AppKit/system_profiler if cliclick exists
    cliclick = shutil.which("cliclick")
    if not cliclick:
        return {
            "ok": False,
            "tier": "tier2_vision",
            "screenshot": path_or_err,
            "coords": coords,
            "error": "已识别目标坐标，但本机未安装 cliclick（`brew install cliclick` 后可自动执行点击）。",
        }
    ok_sz, sz_out = _run_osascript('tell application "Finder" to get bounds of window of desktop')
    if not ok_sz:
        return {"ok": False, "tier": "tier2_vision", "screenshot": path_or_err, "coords": coords, "error": f"获取屏幕尺寸失败：{sz_out}"}
    nums = [int(n.strip()) for n in sz_out.split(",") if n.strip().lstrip("-").isdigit()]
    if len(nums) != 4:
        return {"ok": False, "tier": "tier2_vision", "screenshot": path_or_err, "coords": coords, "error": f"无法解析屏幕尺寸：{sz_out}"}
    x = int(nums[2] * xp / 100.0)
    y = int(nums[3] * yp / 100.0)
    r = subprocess.run([cliclick, f"c:{x},{y}"], capture_output=True, text=True, timeout=10)
    if r.returncode != 0:
        return {"ok": False, "tier": "tier2_vision", "screenshot": path_or_err, "error": f"点击失败：{r.stderr or r.stdout}"}
    return {"ok": True, "tier": "tier2_vision", "screenshot": path_or_err, "clicked": [x, y], "reason": coords.get("reason", "")}


def smart_desktop_action(goal: str, store, cfg: dict, app_name: str = "",
                         hotkey: str = "", text: str = "", press_enter: bool = False) -> dict:
    """Smart router: try Tier 1 (AppleScript/hotkey/paste) first; fall back to Tier 2 (vision) when needed."""
    if app_name or hotkey or text:
        t1 = tier1_app_action(app_name=app_name, hotkey=hotkey, text=text, press_enter=press_enter)
        if t1.get("ok"):
            return t1
        # If Tier 1 failed due to missing accessibility permission, don't waste vision tokens
        err = t1.get("error") or ""
        if "无障碍" in err or "自动化" in err:
            return t1
    t2 = tier2_vision_click(goal, store, cfg)
    return t2
