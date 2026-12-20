"""Offline desktop reader. Sync is enabled by an explicit click only."""
import os
import sqlite3
from contextlib import closing
from datetime import datetime, timezone
from pathlib import Path
from concurrent.futures import ThreadPoolExecutor
from uuid import uuid4

from linze.bridge import Outbox, transport


def library(folder):
    folder.mkdir(mode=0o700,parents=True,exist_ok=True)
    path=folder/"reader.sqlite"
    with closing(sqlite3.connect(path)) as c,c:
        c.execute("CREATE TABLE IF NOT EXISTS identity(id INTEGER PRIMARY KEY,device TEXT)")
        c.execute("INSERT OR IGNORE INTO identity VALUES(1,?)",(uuid4().hex,))
        device=c.execute("SELECT device FROM identity").fetchone()[0]
    return Outbox(path,device)


def entries(q,book):
    import json
    items={}
    for r in q.changes():
        if r["kind"]!="progress" and r["body"]["book"]==book:
            items[r["device"],r["event"]]=r["body"]["note"]
    with closing(sqlite3.connect(q.path)) as c:
        for event,raw,result in c.execute("SELECT event,body,result FROM outgoing WHERE device=?",(q.device,)):
            data=json.loads(raw)["fields"]
            if data["book"]==book and "note" in data:
                answer=json.loads(result or "{}").get("answer")
                items[q.device,event]=data["note"]+("\n林泽 · "+answer if answer else "")
    return "\n\n".join(items.values())


def main():
    import tkinter as tk
    from tkinter import filedialog,messagebox,simpledialog
    root=tk.Tk()
    root.title("回响 · 离线阅读")
    q=library(Path.home()/".echo-reader")
    pool=ThreadPoolExecutor(1)
    bar=tk.Frame(root)
    bar.pack(fill="x")
    status=tk.StringVar(value="打开 UTF-8 文本或 Markdown")
    tk.Label(root,textvariable=status).pack(side="bottom")
    page=tk.Text(root,wrap="char",font=("",16),padx=36,pady=24,spacing3=8,state="disabled")
    page.pack(fill="both",expand=True)
    book=""
    elapsed=0
    last=""
    def save():
        nonlocal elapsed,last
        loc=page.index("@0,0")
        if book and (elapsed or loc!=last):
            q.add("progress",book=book,location=loc,seconds=elapsed,at=datetime.now(timezone.utc).isoformat())
            elapsed=0
            last=loc
    def tick():
        nonlocal elapsed
        if book and root.focus_displayof()==page:
            elapsed+=1
            if elapsed>=30:
                save()
        root.after(1000,tick)
    def restore():
        nonlocal last
        progress=q.progress(book)
        if progress:
            import re
            loc=progress["location"]
            if re.fullmatch(r"[0-9]{1,8}\.[0-9]{1,8}",loc):
                page.yview(loc)
                last=page.index("@0,0")
            status.set(f"{book} · 合并重叠时段后约 {progress['seconds']} 秒")
    def choose():
        nonlocal book,last
        name=filedialog.askopenfilename(filetypes=[("文本","*.txt *.md")])
        if not name:
            return
        try:
            text=Path(name).read_text(encoding="utf-8-sig")
        except (OSError,UnicodeError):
            return messagebox.showerror("回响","读取失败，请使用 UTF-8 文本")
        import hashlib
        save()
        book=Path(name).stem+" · "+hashlib.sha256(text.encode()).hexdigest()[:12]
        last="1.0"
        page.config(state="normal")
        page.delete("1.0","end")
        page.insert("1.0",text)
        page.config(state="disabled")
        page.yview("1.0")
        page.focus_set()
        status.set(book)
        restore()
    def capture(kind):
        if not book:
            return
        selected=bool(page.tag_ranges("sel"))
        loc=page.index("sel.first" if selected else "@0,0")
        quote=page.get("sel.first","sel.last") if selected else ""
        body=simpledialog.askstring("回响","你的想法或问题")
        if body is None:
            return
        note=(quote+"\n"+body).strip()
        if not 0<len(note)<=3000:
            return messagebox.showerror("回响","摘录和想法共需 1 至 3000 字")
        q.add(kind,book=book,location=loc,note=note)
        status.set("已保存到本机 · "+loc)
    def show():
        panel=tk.Toplevel(root)
        panel.title("笔记与回答")
        notes=tk.Text(panel,wrap="char",padx=20,pady=16)
        notes.pack(fill="both",expand=True)
        notes.insert("1.0",entries(q,book))
        notes.config(state="disabled")
    def sync():
        token=os.getenv("LINZE_ECHO_TOKEN","")
        if len(token)<32:
            return status.set("未设置 LINZE_ECHO_TOKEN，继续离线保存")
        if not messagebox.askokcancel("同步到林泽","提交所有待同步进度、摘录、笔记和问题，笔记与问题可能交给配置的模型处理。"):
            return
        save()
        button.config(state="disabled")
        future=pool.submit(q.sync,transport("http://127.0.0.1:18861",token))
        def finish():
            if not future.done():
                return root.after(250,finish)
            button.config(state="normal")
            if future.exception() or future.result().get("offline"):
                return status.set("连接失败，记录已保留，请稍后同步")
            r=future.result()
            status.set(f"提交 {r['sent']} · 收到 {r['received']} · 失败 {len(r['failed'])} · 未完成 {r['outstanding']} · 再次同步获取后续回答")
        finish()
    for label,fn in [("打开",choose),("记想法",lambda:capture("note")),("问林泽",lambda:capture("question")),("笔记",show),("恢复进度",restore),("同步",sync)]:
        button=tk.Button(bar,text=label,command=fn)
        button.pack(side="left")
    root.protocol("WM_DELETE_WINDOW",lambda:(save(),root.destroy()))
    tick()
    root.mainloop()


if __name__=="__main__":
    main()
