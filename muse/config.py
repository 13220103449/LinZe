"""Configuration loading.

Priority: environment variables > config.json > defaults.
"""
from __future__ import annotations

import copy
import json
import os
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent

# Common OpenAI-compatible providers, for convenience in `python -m muse init`.
PROVIDER_PRESETS = {
    "ark": {"base_url": "https://ark.cn-beijing.volces.com/api/v3", "model": "doubao-seed-1-6-250615"},
    "deepseek": {"base_url": "https://api.deepseek.com/v1", "model": "deepseek-chat"},
    "minimax": {"base_url": "https://api.minimaxi.com/v1", "model": "MiniMax-M2"},
    "openai": {"base_url": "https://api.openai.com/v1", "model": "gpt-4o"},
    "openrouter": {"base_url": "https://openrouter.ai/api/v1", "model": "anthropic/claude-sonnet-4"},
    "moonshot": {"base_url": "https://api.moonshot.cn/v1", "model": "kimi-k2-0711-preview"},
    "qwen": {"base_url": "https://dashscope.aliyuncs.com/compatible-mode/v1", "model": "qwen-plus"},
    "ollama": {"base_url": "http://127.0.0.1:11434/v1", "model": "qwen2.5:14b"},
}

DEFAULTS = {
    "bot_name": "林泽",
    "user_call": "哥",
    "timezone_note": "Asia/Shanghai",
    "llm": {
        "provider": "openai",   # openai = any OpenAI-compatible API; mmx = use local `mmx` CLI login
        "base_url": "",
        "api_key": "",
        "model": "",
        "temperature": 0.85,
        "max_tokens": 4096,
        "timeout": 120,
    },
    # Optional cheaper model for summaries / proactive messages. Empty = reuse main.
    "aux_llm": {"base_url": "", "api_key": "", "model": ""},
    "history_messages": 40,
    "max_tool_steps": 8,
    "data_dir": str(ROOT / "data"),
    "workspace_dir": str(Path.home() / "MuseWorkspace"),
    "allow_shell": False,
    "shell": {
        "env_mode": "scrub",      # off | scrub | strict
        "env_allowlist": [],
        "trash_shim": True,       # recoverable rm -> .linze_trash on POSIX
    },
    "search": {"tavily_api_key": "", "provider": "auto"},
    "routing": {
        "local_zero_token": True,
        "lazy_tools": True,
        "mcp_direct_limit": 12,   # above this count, MCP tools switch to on-demand search_mcp_tools
        "mcp_lazy": False,        # force on-demand MCP loading even below limit
        "max_calls_per_day": 0,   # 0 = unlimited
    },
    "tts": {
        "enabled": True,
        "provider": "mmx",
        "model": "speech-2.8-hd",
        "voice": "junlang_nanyou",
        "speed": 1.0,
    },
    "sites": {
        "mode": "local",        # local | ssh
        "ssh_host": "",
        "ssh_port": 22,
        "ssh_user": "root",
        "ssh_key_path": "",
        "remote_dir": "/var/www/sites",
        "public_base_url": "",
    },
    "server": {"host": "127.0.0.1", "port": 8765, "access_token": "", "keep_awake": True},
    "feishu": {
        "bot_enabled": True,
        "allow_groups": False,
        "conversation_id": 1,
        "allowed_open_ids": [],   # empty = auto-restrict to logged-in lark-cli owner user
    },
}


def _deep_merge(base: dict, extra: dict) -> dict:
    out = copy.deepcopy(base)
    for k, v in (extra or {}).items():
        if isinstance(v, dict) and isinstance(out.get(k), dict):
            out[k] = _deep_merge(out[k], v)
        else:
            out[k] = v
    return out


def load_config(path: str | os.PathLike | None = None) -> dict:
    path = Path(path or os.environ.get("MUSE_CONFIG") or ROOT / "config.json")
    data = {}
    if path.exists():
        data = json.loads(path.read_text(encoding="utf-8"))
    cfg = _deep_merge(DEFAULTS, data)
    env = os.environ
    if env.get("MUSE_API_KEY"):
        cfg["llm"]["api_key"] = env["MUSE_API_KEY"]
    if env.get("MUSE_BASE_URL"):
        cfg["llm"]["base_url"] = env["MUSE_BASE_URL"]
    if env.get("MUSE_PROVIDER"):
        cfg["llm"]["provider"] = env["MUSE_PROVIDER"]
    if env.get("MUSE_MODEL"):
        cfg["llm"]["model"] = env["MUSE_MODEL"]
    if env.get("MUSE_DATA_DIR"):
        cfg["data_dir"] = env["MUSE_DATA_DIR"]
    if env.get("MUSE_WORKSPACE"):
        cfg["workspace_dir"] = env["MUSE_WORKSPACE"]
    if env.get("MUSE_TOKEN"):
        cfg["server"]["access_token"] = env["MUSE_TOKEN"]
    if env.get("TAVILY_API_KEY") and not cfg["search"].get("tavily_api_key"):
        cfg["search"]["tavily_api_key"] = env["TAVILY_API_KEY"]
    cfg["_config_path"] = str(path)
    return cfg


def llm_ready(cfg: dict) -> bool:
    llm = cfg["llm"]
    if (llm.get("provider") or "").lower() in ("mmx", "mmx-cli", "minimax-cli"):
        import shutil
        return shutil.which("mmx") is not None
    if not llm.get("base_url") or not llm.get("model"):
        return False
    # Local servers such as Ollama don't need a key.
    local = llm["base_url"].startswith(("http://127.0.0.1", "http://localhost"))
    return bool(llm.get("api_key")) or local
