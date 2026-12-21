import argparse
import json
import sys

from linze.budget import POLICIES, Meter, Pause
from linze.core import run
from linze.provider import from_env


def main():
    for stream in (sys.stdout, sys.stderr):
        if hasattr(stream, "reconfigure"):
            stream.reconfigure(encoding="utf-8", errors="backslashreplace")
    if sys.argv[1:2] == ["snapshot"]:
        from linze.snapshot import main as snapshot
        del sys.argv[1]
        return snapshot()
    if sys.argv[1:2] == ["vault"]:
        from linze.vault import main as vault
        del sys.argv[1]
        return vault()
    if sys.argv[1:2] == ["node"]:
        from linze.nodes import main as node
        del sys.argv[1]
        return node()
    if sys.argv[1:2] == ["drive"]:
        from linze.drive import main as drive
        del sys.argv[1]
        return drive()
    if sys.argv[1:2] == ["serve"]:
        from linze.server import main as serve

        del sys.argv[1]
        return serve()
    parser = argparse.ArgumentParser(description="LinZe | 林泽")
    parser.add_argument("goal", nargs="?")
    parser.add_argument(
        "--live", action="store_true", help="send task to configured paid model"
    )
    parser.add_argument("--json", action="store_true")
    parser.add_argument("--mode", choices=POLICIES, default="balanced")
    args = parser.parse_args()
    try:
        goal = args.goal or input("林泽 › ")

        def progress(event):
            if not args.json:
                print(event["role"], event["stage"], event.get("brief", ""), flush=True)

        meter = Meter(from_env() if args.live else None, args.mode)
        try:
            result = run(
                goal,
                meter if args.live else None,
                on_event=progress,
                reuse_single=args.mode != "deep",
            )
        except Pause as e:
            result = dict(status="paused", answer=str(e))
        result["usage"] = meter.summary()
    except (ValueError, OSError, KeyError, IndexError, TypeError, EOFError):
        parser.exit(2, "任务中止。请检查输入、模型配置、网络或模型 JSON 格式。\n")
    if args.json:
        print(json.dumps(result, ensure_ascii=False, indent=2))
    else:
        print(result["answer"])
        if result["status"] == "needs_review":
            for event in result["events"]:
                if event.get("ok") is False:
                    print(event["role"], event["reason"])
    if result["status"] in ("needs_review", "paused"):
        raise SystemExit(3)


if __name__ == "__main__":
    main()
