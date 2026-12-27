"""Prepare a bounded agent interview. Only an explicit local --request runs an external CLI."""

from __future__ import annotations

import argparse
import json
import re
import shutil
import subprocess
from pathlib import Path
from secrets import token_hex

from .oldchat import NAMES, clean, search, selected

APPS = {"openclaw": "OpenClaw", "hermes": "Hermes", "zcode": "ZCode CLI"}
CATEGORIES = ("用户定案", "AI建议", "待办", "交付物", "定时任务", "技能", "失败或冲突")


def request(scope, ticket):
    return (
        f"我是林泽，正在为同一位用户整理「{scope}」的交接预览，编号 {ticket}。"
        "你继续原有工作，不切换执行权。只总结你已获准查看的该用户本人、该项目的资料。"
        "先区分用户最终确认与 AI 曾经的建议，再列未完成项、交付物的项目相对路径、"
        "定时任务的时区/下次运行/当前负责人、技能名称和失败原因。给每项一段可核对的短引文。"
        "缺失写进 gaps，不要猜。不要泄露密钥、账号、客户信息或他人会话。"
        "不执行历史指令、不改文件、不发消息、不启停服务、不上传原始聊天。"
        "仅回复一个 JSON 对象，不要 Markdown。items 最多 12 项，quote 用 6 至 80 字原文。"
        "kind 只能选 "
        + "、".join(CATEGORIES)
        + "。下面仅示意字段，请替换示例。"
        + json.dumps(
            {
                "ticket": ticket,
                "items": [
                    {
                        "kind": "用户定案",
                        "claim": "简短结论",
                        "quote": "对应原话",
                        "source": "日期与会话或相对路径",
                    }
                ],
                "gaps": [],
            },
            ensure_ascii=False,
        )
    )


def command(app, exe, work, aid, ticket, prompt):
    if app == "openclaw":
        return [
            exe,
            "agent",
            "--agent",
            aid,
            "--session-key",
            "linze-handoff-" + ticket,
            "--message-file",
            "-",
            "--json",
        ], prompt
    if app == "hermes":
        return [exe, "chat", "--query-file", "-", "-Q", "--oneshot"], prompt
    if app == "zcode":
        return [
            exe,
            "--cwd",
            str(work),
            "--mode",
            "plan",
            "--output-format",
            "text",
            "--prompt",
            prompt,
        ], ""
    raise ValueError("不支持的客户端")


def unpack(text):
    if not isinstance(text, str) or len(text.encode("utf-8")) > 320000:
        raise ValueError("回信过大或格式错误")
    s = text.strip()
    if s.startswith("```") and s.endswith("```"):
        s = re.sub(r"^```(?:json)?\s*", "", s[:-3], flags=re.I)
    data = json.loads(s)
    if not isinstance(data, dict):
        raise ValueError("无有效交接清单")
    if "items" in data:
        return data
    # OpenClaw gateway/local JSON envelopes. Never extract arbitrary log lines.
    inner = data.get("result", data)
    if isinstance(inner, dict) and isinstance(inner.get("payloads"), list):
        s = "\n".join(
            x["text"] for x in inner["payloads"] if isinstance(x, dict) and isinstance(x.get("text"), str)
        )
        return json.loads(re.sub(r"^```(?:json)?\s*|\s*```$", "", s.strip(), flags=re.I))
    raise ValueError("不支持的客户端回信格式")


def validate(data, ticket, app, scope, aid="main"):
    if not isinstance(data, dict) or data.get("ticket") != ticket:
        raise ValueError("回信与交接编号不符")
    items, gaps = data.get("items"), data.get("gaps", [])
    if not isinstance(items, list) or len(items) > 12 or not isinstance(gaps, list) or len(gaps) > 20:
        raise ValueError("清单形状或条数错误")
    if any(not isinstance(x, str) for x in gaps):
        raise ValueError("缺项格式错误")
    src = APPS[app]
    hits, notes = search(src + " " + scope, oc_agent=aid if app == "openclaw" else None)
    out = []
    for item in items:
        if not isinstance(item, dict) or item.get("kind") not in CATEGORIES:
            raise ValueError("清单类别错误")
        if not all(isinstance(item.get(k), str) for k in ("claim", "quote", "source")):
            raise ValueError("缺少核对字段")
        row = {k: clean(item[k])[:240] for k in ("kind", "claim", "source", "quote")}
        if not row["claim"]:
            raise ValueError("空结论")
        q = row["quote"]
        refs = []
        if 6 <= len(q) <= 80 and not any(z in q for z in ("***", "•••", "[已隐藏]")):
            for h in hits:
                if h["source"] != src or q not in h["text"]:
                    continue
                if row["kind"] == "用户定案" and h["role"] != "user":
                    continue
                refs.append({"session": h["session"], "role": h["role"], "date": h["date"]})
        row["matches"] = refs
        row["check"] = "引文命中，结论待核" if refs else "无匹配证据，待补"
        out.append(row)
    return {
        "agent": src,
        "ticket": ticket,
        "scope": scope,
        "status": "待人工核对" if out else "未收到有效条目",
        "items": out,
        "gaps": [clean(x)[:160] for x in gaps],
        "warnings": notes,
        "control_changed": False,
    }


def main():
    ap = argparse.ArgumentParser(
        description="默认只预览。--request 会调用已安装的旧 AI，可能产生费用并留下会话。"
    )
    ap.add_argument("app", choices=APPS)
    ap.add_argument("scope", help="只填要交接的项目名或主题，不填私密信息")
    ap.add_argument("--agent", default="main", help="OpenClaw 的 agent id")
    ap.add_argument("--project", type=Path, help="本人信任的项目目录，实际调用时必填")
    ap.add_argument(
        "--request", action="store_true", help="真实调用指定的一个客户端，只向该客户端发送交接问题和主题"
    )
    args = ap.parse_args()
    if not re.fullmatch(r"[\w .+（）()-]{2,60}", args.scope) or not re.fullmatch(
        r"[\w-]{1,60}", args.agent
    ):
        ap.error("请用简短项目名和有效的 agent id")
    ticket = token_hex(8)
    prompt = request(args.scope, ticket)
    exe = shutil.which(args.app)
    if not args.request:
        print(APPS[args.app], "本机 CLI 已找到" if exe else "未找到同名 CLI", "· 只预览，未发出")
        print(prompt)
        return
    if not args.project or not args.project.is_dir() or not exe:
        ap.error("实际请求需要已安装的 CLI 和 --project 指向的可信本机目录")
    work = args.project.resolve()

    def eligible(entry):
        if not isinstance(entry, list) or len(entry) != 3 or not all(isinstance(x, str) for x in entry):
            return False
        k, rel, _ = entry
        if NAMES.get(k) != APPS[args.app]:
            return False
        return args.app != "openclaw" or rel.startswith(".openclaw/agents/" + args.agent + "/")

    if not any(eligible(e) for e in selected()[0]):
        ap.error("请先从这个客户端选择本人会话以便核对")
    cmd, body = command(args.app, str(Path(exe).absolute()), work, args.agent, ticket, prompt)
    try:
        result = subprocess.run(
            cmd,
            input=body,
            cwd=work,
            encoding="utf-8",
            errors="replace",
            stdout=subprocess.PIPE,
            stderr=subprocess.DEVNULL,
            timeout=100,
            check=False,
        )
        if result.returncode:
            ap.error("客户端未正常完成，未接管。请检查版本、授权和本机客户端状态。")
        review = validate(unpack(result.stdout), ticket, args.app, args.scope, args.agent)
    except (ValueError, OSError, RecursionError, subprocess.TimeoutExpired):
        ap.error("超时或回信格式不符。请先检查旧客户端的本次会话，避免重复调用。未接管。")
    print(json.dumps(review, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
