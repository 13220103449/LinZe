"""Entry point: python3 -m muse [serve|chat|worker|init|export-prompt|tick]"""
from __future__ import annotations

import argparse
import json
import sys
import threading
from pathlib import Path

from .config import PROVIDER_PRESETS, ROOT, load_config, llm_ready


def build(cfg):
    from .agent import Agent
    from .llm import make_llm
    from .store import Store

    store = Store(cfg["data_dir"])
    llm = make_llm(cfg["llm"])
    aux = make_llm(cfg["aux_llm"], fallback=cfg["llm"]) if cfg["aux_llm"].get("model") else llm
    return Agent(cfg, store, llm, aux)


def cmd_init(args):
    path = Path(args.config or ROOT / "config.json")
    data = json.loads(path.read_text(encoding="utf-8")) if path.exists() else {}
    print("配置 Muse 的模型（OpenAI 兼容接口）。直接回车保留当前值。\n")
    print("可选预设: mmx (复用本机 mmx 登录，免填 Key), " + ", ".join(PROVIDER_PRESETS) + "，或输入 custom")
    llm = data.setdefault("llm", {})
    default_preset = llm.get("_preset") or ("mmx" if llm.get("provider") == "mmx" else "ark")
    p = input(f"服务商 [{default_preset}]: ").strip() or default_preset
    if p == "mmx":
        llm["provider"] = "mmx"
        llm["_preset"] = "mmx"
        llm["model"] = input(f"模型名 [{llm.get('model') or 'MiniMax-M2.7'}]: ").strip() or llm.get("model") or "MiniMax-M2.7"
    else:
        llm["provider"] = "openai"
        prev = llm.get("_preset")
        if p in PROVIDER_PRESETS:
            if prev != p or not llm.get("base_url"):
                llm["base_url"] = PROVIDER_PRESETS[p]["base_url"]
                if prev != p:
                    llm["model"] = ""
            llm["_preset"] = p
        llm["base_url"] = input(f"base_url [{llm.get('base_url', '')}]: ").strip() or llm.get("base_url", "")
        default_model = llm.get("model") or PROVIDER_PRESETS.get(p, {}).get("model", "")
        llm["model"] = input(f"模型名 / Endpoint ID [{default_model}]: ").strip() or default_model
        masked = ("*" * 6 + llm["api_key"][-4:]) if llm.get("api_key") else "未设置"
        key = input(f"API Key [{masked}]: ").strip()
        if key:
            llm["api_key"] = key
    name = input(f"他的名字 [{data.get('bot_name', 'Muse')}]: ").strip()
    if name:
        data["bot_name"] = name
    path.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")
    try:
        path.chmod(0o600)
    except OSError:
        pass
    print(f"\n已保存到 {path}（权限 600）。运行 `python3 -m muse serve` 打开聊天页面。")


def cmd_chat(cfg):
    from .proactive import Scheduler

    agent = build(cfg)
    if not llm_ready(cfg):
        sys.exit("还没配置模型，先运行: python3 -m muse init")
    out_lock = threading.Lock()

    def on_msg(res):
        with out_lock:
            print(f"\n\033[33m{cfg['bot_name']}（主动）\033[0m: {res['reply']}\n你: ", end="", flush=True)

    sched = Scheduler(agent, on_message=on_msg)
    sched.start()
    print(f"和 {cfg['bot_name']} 聊天（/help 看命令，/quit 退出）\n")
    for m in agent.store.recent_messages(6):
        if m["role"] in ("user", "assistant"):
            who = "你" if m["role"] == "user" else cfg["bot_name"]
            print(f"\033[90m{who}: {m['content']}\033[0m")
    while True:
        try:
            text = input("你: ").strip()
        except (EOFError, KeyboardInterrupt):
            print()
            break
        if not text:
            continue
        if text in ("/quit", "/exit"):
            break
        res = agent.handle_command(text)
        if res is None:
            r = agent.chat(text)
            if r.get("error"):
                print(f"\033[31m[错误] {r['error']}\033[0m")
                continue
            for t in r.get("tools", []):
                print(f"\033[90m  🔧 {t['tool']} {json.dumps(t['args'], ensure_ascii=False)[:80]}\033[0m")
            res = r["reply"]
            for p in r.get("pending", []):
                res += f"\n\033[33m  🔐 授权请求 #{p['pending_id']}：输入 /approve {p['pending_id']} 允许，/reject {p['pending_id']} 拒绝\033[0m"
        with out_lock:
            print(f"\033[36m{cfg['bot_name']}\033[0m: {res}\n")
    sched.stop()


def main(argv=None):
    ap = argparse.ArgumentParser(prog="muse", description="Muse — 你的年下体育生男友 & 私人 Agent")
    ap.add_argument("--config", help="config.json 路径")
    sub = ap.add_subparsers(dest="cmd")
    s = sub.add_parser("serve", help="启动网页聊天（默认）")
    s.add_argument("--host")
    s.add_argument("--port", type=int)
    s.add_argument("--no-scheduler", action="store_true")
    sub.add_parser("chat", help="终端聊天")
    sub.add_parser("init", help="交互式配置模型")
    sub.add_parser("export-prompt", help="导出完整人设提示词（可粘贴到其他平台）")
    sub.add_parser("tick", help="手动跑一次调度（调试用）")
    w = sub.add_parser("worker", help="以反向长轮询 Worker 模式加入主节点（无需公网 IP/开放端口）")
    w.add_argument("--hub", default="", help="主节点地址（如 https://linze.dhmip.cn）")
    w.add_argument("--hub-fallbacks", default="", help="备用 Gateway 地址，逗号分隔")
    w.add_argument("--transport", default="auto", choices=["auto", "ws", "poll"], help="传输模式：优先 WSS 自动回退长轮询")
    w.add_argument("--invite", default="", help="单次邀请码（首次接入必填，支持同设备断线恢复）")
    w.add_argument("--worker-config", default="", help="Worker 凭据配置路径（默认 ~/.linze/worker.json）")
    w.add_argument("--workspace", default="", help="Worker 隔离工作目录（默认 ~/LinZeWorker）")
    w.add_argument("--physical", default="unknown", help="物理所在地区（如 cn/us/jp/sg/hk/eu/unknown）")
    w.add_argument("--egress", default="unknown", help="网络出口地区（如 cn/us/jp/sg/hk/eu/unknown）")
    w.add_argument("--allow-exec", action="store_true", help="显式允许执行受控命令动作（默认关闭）")
    w.add_argument("--allow-self-update", action="store_true", help="显式允许主控下发受控更新（默认关闭）")
    w.add_argument("--max-concurrent", type=int, default=2, help="最大并发任务数")
    w.add_argument("--once", action="store_true", help="执行一次轮询后退出（用于自检或测试）")
    args = ap.parse_args(argv)
    if args.cmd == "worker":
        from .worker import install_signal_handlers, run_worker_loop
        stopper = threading.Event()
        install_signal_handlers(stopper)
        res = run_worker_loop(
            hub_url=args.hub,
            hub_fallbacks=[u.strip() for u in (args.hub_fallbacks or "").split(",") if u.strip()],
            invite_token=args.invite,
            config_path=args.worker_config,
            workspace=args.workspace,
            physical_region=args.physical,
            egress_region=args.egress,
            transport=args.transport,
            allow_exec=bool(args.allow_exec),
            allow_self_update=bool(args.allow_self_update),
            max_concurrent=max(1, int(args.max_concurrent or 2)),
            stop_event=stopper,
            once=bool(args.once),
        )
        print(json.dumps(res, ensure_ascii=False))
        code = int(res.get("exit_code") or (0 if res.get("ok") else 1))
        if code:
            sys.exit(code)
        return
    if args.cmd == "init":
        return cmd_init(args)
    cfg = load_config(args.config)
    if args.cmd == "chat":
        return cmd_chat(cfg)
    if args.cmd == "export-prompt":
        agent = build(cfg)
        print(agent.build_system())
        return
    if args.cmd == "tick":
        from .proactive import Scheduler
        print(Scheduler(build(cfg)).tick())
        return
    if getattr(args, "host", None):
        cfg["server"]["host"] = args.host
    if getattr(args, "port", None):
        cfg["server"]["port"] = args.port
    from .server import serve
    serve(build(cfg), cfg, scheduler=not getattr(args, "no_scheduler", False))


if __name__ == "__main__":
    main()
