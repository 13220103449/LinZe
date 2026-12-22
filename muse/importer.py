"""Chat Export Importer: ChatGPT conversations.json, Gemini/Doubao JSON, and Markdown chat logs."""
from __future__ import annotations

import io
import json
import re
import zipfile
from datetime import datetime

MAX_ZIP_JSON_BYTES = 120 * 1024 * 1024  # 120 MB guard against zip bombs


def _extract_chatgpt_conversations(data: list) -> list[dict]:
    """Parse standard OpenAI ChatGPT `conversations.json` export."""
    items = []
    for conv in data:
        if not isinstance(conv, dict):
            continue
        title = (conv.get("title") or "未命名对话").strip()
        mapping = conv.get("mapping")
        user_texts = []
        msg_count = 0
        if isinstance(mapping, dict):
            for node in mapping.values():
                msg = (node or {}).get("message") or {}
                author = (msg.get("author") or {}).get("role")
                parts = ((msg.get("content") or {}).get("parts")) or []
                txt = " ".join(str(p) for p in parts if isinstance(p, str)).strip()
                if not txt:
                    continue
                msg_count += 1
                if author == "user":
                    user_texts.append(txt)
        create_ts = conv.get("create_time")
        created = (datetime.fromtimestamp(float(create_ts)).strftime("%Y-%m-%d")
                   if create_ts else "")
        items.append({
            "source": "chatgpt",
            "title": title,
            "date": created,
            "message_count": msg_count,
            "user_samples": user_texts[:6],
            "raw_excerpt": "\n".join(user_texts[:10])[:1500],
        })
    return items


def _extract_generic_json(data) -> list[dict]:
    if isinstance(data, dict):
        data = data.get("conversations") or data.get("messages") or [data]
    if not isinstance(data, list):
        return []
    # Check if looks like ChatGPT export
    if data and isinstance(data[0], dict) and "mapping" in data[0]:
        return _extract_chatgpt_conversations(data)
    items = []
    # List of {role, content} messages -> group into one importable record
    if data and isinstance(data[0], dict) and ("content" in data[0] or "text" in data[0]):
        user_texts = []
        for m in data:
            if not isinstance(m, dict):
                continue
            role = str(m.get("role") or m.get("sender") or "").lower()
            txt = str(m.get("content") or m.get("text") or "").strip()
            if txt and role in ("user", "human", "me", "你", "我", ""):
                user_texts.append(txt)
        if user_texts:
            items.append({
                "source": "json",
                "title": user_texts[0][:30],
                "date": datetime.now().strftime("%Y-%m-%d"),
                "message_count": len(data),
                "user_samples": user_texts[:6],
                "raw_excerpt": "\n".join(user_texts[:12])[:1500],
            })
    return items


def _extract_markdown(text: str) -> list[dict]:
    lines = [ln.strip() for ln in (text or "").splitlines() if ln.strip()]
    if not lines:
        return []
    title = re.sub(r"^#+\s*", "", lines[0])[:40] or "导入的对话记录"
    return [{
        "source": "markdown",
        "title": title,
        "date": datetime.now().strftime("%Y-%m-%d"),
        "message_count": len(lines),
        "user_samples": lines[:6],
        "raw_excerpt": "\n".join(lines)[:1500],
    }]


def preview_import(raw_text: str, filename: str = "") -> dict:
    """Parse pasted or uploaded AI export data and return a safe preview without writing DB."""
    txt = (raw_text or "").lstrip("\ufeff").strip()
    if not txt:
        raise ValueError("导入内容为空")
    items: list[dict] = []
    fmt = "markdown"
    if txt.startswith(("[", "{")) or filename.lower().endswith(".json"):
        data = json.loads(txt)
        if isinstance(data, list) and data and isinstance(data[0], dict) and "mapping" in data[0]:
            fmt = "chatgpt"
            items = _extract_chatgpt_conversations(data)
        else:
            fmt = "json"
            items = _extract_generic_json(data)
    else:
        items = _extract_markdown(txt)

    return {
        "format": fmt,
        "total_conversations": len(items),
        "total_messages": sum(i["message_count"] for i in items),
        "preview": items[:25],
    }


def extract_conversations_from_zip(raw_bytes: bytes) -> tuple[str, str]:
    """Safely extract conversations JSON from an exported ChatGPT .zip archive in memory."""
    if not raw_bytes:
        raise ValueError("压缩包为空")
    try:
        zf = zipfile.ZipFile(io.BytesIO(raw_bytes))
    except zipfile.BadZipFile as e:
        raise ValueError(f"不是有效的 zip 压缩包：{e}") from e
    with zf:
        names = [n for n in zf.namelist() if not n.startswith("__MACOSX/") and n.lower().endswith(".json")]
        target = next((n for n in names if n.lower().endswith("conversations.json")), None)
        if not target:
            target = next((n for n in names if "chat" in n.lower() or "conv" in n.lower()), None)
        if not target:
            raise ValueError("压缩包内未找到 conversations.json（请确认是 ChatGPT 官方导出的压缩包）")
        info = zf.getinfo(target)
        if info.file_size > MAX_ZIP_JSON_BYTES:
            raise ValueError("conversations.json 超过 120MB 安全上限，请先解压后再导入")
        return zf.read(target).decode("utf-8", errors="replace"), target


def preview_import_zip(raw_bytes: bytes, filename: str = "") -> dict:
    txt, inner = extract_conversations_from_zip(raw_bytes)
    res = preview_import(txt, inner)
    res["zip_inner"] = inner
    res["filename"] = filename
    return res


def commit_import_zip(store, raw_bytes: bytes, filename: str = "", save_memories: bool = True) -> dict:
    txt, inner = extract_conversations_from_zip(raw_bytes)
    res = commit_import(store, txt, inner, save_memories=save_memories)
    res["zip_inner"] = inner
    return res


def commit_import(store, raw_text: str, filename: str = "", save_memories: bool = True) -> dict:
    """Import conversations into `notes` (preserving raw excerpts forever) + summary facts into `memories`."""
    from .journal import add_note

    parsed = preview_import(raw_text, filename)
    notes_added = 0
    memories_added = 0
    existing_mem = {m["content"] for m in store.list_memories()}
    for it in parsed["preview"]:
        tag = f"import,{it['source']}"
        title = f"[{it['source']}] {it['title']}"[:60]
        raw_body = it["raw_excerpt"] or it["title"]
        add_note(store, "diary", title, raw_body,
                 summary=f"从 {it['source']} 导入，共 {it['message_count']} 条消息", tags=tag)
        notes_added += 1
        if save_memories and it["title"] and it["title"] != "未命名对话":
            mem_text = f"哥曾在 {it['source']} 深度讨论过「{it['title']}」" + (f"（{it['date']}）" if it["date"] else "")
            if mem_text not in existing_mem:
                store.add_memory("experience", mem_text, importance=2)
                existing_mem.add(mem_text)
                memories_added += 1
    return {
        "ok": True,
        "format": parsed["format"],
        "notes_added": notes_added,
        "memories_added": memories_added,
        "total_conversations": parsed["total_conversations"],
    }
