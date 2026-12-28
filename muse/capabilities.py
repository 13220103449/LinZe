"""Unified node capability registry and honest multi-stage verification (P0-03).

Separates 6 distinct facts so software presence is NEVER misrepresented as a verified capability:
- installed:           Binary/runtime exists on disk (`shutil.which`).
- configured:          Required env vars / API keys / config are present.
- auth_ok:             Credentials verified (or not required for zero-key actions).
- permission_ok:       Execution policy allows running this action (e.g. `allow_exec`).
- executor_registered: Worker actually implements this action handler in `WORKER_ACTIONS`.
- verified:            True ONLY when all required stages above pass for real execution.
"""
from __future__ import annotations

import os
import shutil
from pathlib import Path
from typing import Any

# Authoritative mapping of actions ACTUALLY implemented by `muse/worker.py::execute_worker_action`
WORKER_ACTIONS: frozenset[str] = frozenset({
    "ping",
    "health_check",
    "system_info",
    "web_search",
    "fetch_url",
    "list_dir",
    "read_text",
    "self_update",
})

# Explicit aliases so `chat` is NEVER falsely advertised unless a real LLM executor exists
_TOOL_BINS: tuple[tuple[str, str], ...] = (
    ("git", "git"),
    ("node", "node"),
    ("python3", "python"),
    ("docker", "docker"),
    ("ollama", "ollama"),
    ("ffmpeg", "media"),
    ("openclaw", "agent_openclaw"),
    ("hermes", "agent_hermes"),
    ("claude", "agent_claude"),
    ("codex", "agent_codex"),
    ("opencode", "agent_opencode"),
)


def detect_gpu_name() -> str:
    import platform
    import subprocess

    if shutil.which("nvidia-smi"):
        try:
            out = subprocess.check_output(
                ["nvidia-smi", "--query-gpu=name", "--format=csv,noheader"],
                text=True, timeout=3, stderr=subprocess.DEVNULL,
            ).strip()
            if out:
                return out.splitlines()[0][:120]
        except Exception:
            pass
    if platform.system() == "Darwin" and platform.machine() == "arm64":
        try:
            out = subprocess.check_output(
                ["sysctl", "-n", "machdep.cpu.brand_string"], text=True, timeout=2
            ).strip()
            if out:
                return f"{out} (Apple Silicon GPU)"
        except Exception:
            return "Apple Silicon GPU"
    return ""


def build_capability_report(
    *,
    role: str = "worker",
    allow_exec: bool = False,
    has_llm: bool = False,
    include_local_agents: bool = True,
) -> dict[str, Any]:
    """Return authoritative `verified_caps`, `installed_tools`, and per-capability stage details."""
    stages: dict[str, dict[str, Any]] = {}
    verified: set[str] = set()
    installed_tools: set[str] = set()

    def _reg(
        cap: str,
        *,
        installed: bool,
        configured: bool,
        auth_ok: bool,
        permission_ok: bool,
        executor_registered: bool,
        note: str = "",
    ) -> None:
        is_ver = bool(installed and configured and auth_ok and permission_ok and executor_registered)
        stages[cap] = {
            "installed": installed,
            "configured": configured,
            "auth_ok": auth_ok,
            "permission_ok": permission_ok,
            "executor_registered": executor_registered,
            "verified": is_ver,
            "note": note,
        }
        if is_ver:
            verified.add(cap)

    # Core worker actions actually implemented in `execute_worker_action`
    for core_act in ("ping", "health_check", "system_info", "web_search", "fetch_url", "list_dir", "read_text"):
        _reg(
            core_act,
            installed=True,
            configured=True,
            auth_ok=True,
            permission_ok=True,
            executor_registered=True,
            note="内置安全执行器已就绪",
        )

    # `chat` is ONLY verified on a node that actually has an LLM configured AND chat handler!
    llm_ready = bool(has_llm and role in ("hybrid", "controller"))
    _reg(
        "chat",
        installed=llm_ready,
        configured=llm_ready,
        auth_ok=llm_ready,
        permission_ok=llm_ready,
        executor_registered=llm_ready,
        note="仅主控/已配置模型节点可执行对话" if not llm_ready else "主控模型已配置",
    )

    # Search provider caps: never claim Google verified unless real Google API credentials are set!
    google_cse = bool(os.environ.get("GOOGLE_CSE_KEY") and os.environ.get("GOOGLE_CSE_CX"))
    serpapi = bool(os.environ.get("SERPAPI_KEY"))
    _reg(
        "search_google",
        installed=google_cse or serpapi,
        configured=google_cse or serpapi,
        auth_ok=google_cse or serpapi,
        permission_ok=True,
        executor_registered=True,
        note="已配置 Google Search API" if (google_cse or serpapi) else "未配置 GOOGLE_CSE_KEY/SERPAPI_KEY",
    )
    _reg(
        "search_ddg",
        installed=True, configured=True, auth_ok=True, permission_ok=True, executor_registered=True,
        note="免 Key DuckDuckGo HTML",
    )
    _reg(
        "search_bing",
        installed=True, configured=True, auth_ok=True, permission_ok=True, executor_registered=True,
        note="免 Key Bing 网页搜索",
    )
    tavily_ok = bool(os.environ.get("TAVILY_API_KEY"))
    _reg(
        "search_tavily",
        installed=tavily_ok, configured=tavily_ok, auth_ok=tavily_ok, permission_ok=True,
        executor_registered=True, note="已配置 TAVILY_API_KEY" if tavily_ok else "未配置 TAVILY_API_KEY",
    )

    # `exec` only when explicitly permitted
    _reg(
        "exec",
        installed=True, configured=True, auth_ok=True,
        permission_ok=bool(allow_exec), executor_registered=False,
        note="Worker 默认禁止任意 Shell 执行" if not allow_exec else "仅受限脚本场景",
    )

    # Detected software / tools are recorded honestly under `installed_tools` (NOT falsely marked verified!)
    for bin_name, cap_name in _TOOL_BINS:
        if not include_local_agents and cap_name.startswith("agent_"):
            continue
        if shutil.which(bin_name):
            installed_tools.add(cap_name)
            _reg(
                cap_name,
                installed=True, configured=False, auth_ok=False, permission_ok=False,
                executor_registered=False,
                note="仅检测到本机已安装程序，尚未通过 Worker 执行器/账号校验",
            )
    if shutil.which("java") and shutil.which("javac"):
        installed_tools.add("java")
    if shutil.which("adb") or os.environ.get("ANDROID_HOME") or os.environ.get("ANDROID_SDK_ROOT"):
        installed_tools.add("android_sdk")
    if detect_gpu_name():
        installed_tools.add("gpu")
    if shutil.which("say") or shutil.which("espeak") or shutil.which("mmx"):
        installed_tools.add("tts")
    if shutil.which("google-chrome") or shutil.which("chromium") or Path("/Applications/Google Chrome.app").exists():
        installed_tools.add("browser")

    return {
        "verified_caps": sorted(verified),
        "installed_tools": sorted(installed_tools),
        "stages": stages,
    }


def is_action_supported_on_worker(action: str) -> bool:
    return (action or "").strip().lower() in WORKER_ACTIONS
