"""Bounded, temporary mobile inputs. Never execute macros or resolve links."""
import base64
import hashlib
import io
import os
from . import drive
import json
import re
import time
import zipfile
import xml.etree.ElementTree as ET
from .vault import protect
from .limits import blocked

LIMIT=12*1024*1024


def init(db):
    with db.db() as c:
        c.executescript("""
        CREATE TABLE IF NOT EXISTS library(job TEXT PRIMARY KEY,owner TEXT,names TEXT,
          digest TEXT,raw BLOB,host TEXT,stamp REAL);
        CREATE INDEX IF NOT EXISTS library_owner ON library(owner,stamp);
        CREATE TABLE IF NOT EXISTS citations(job TEXT PRIMARY KEY,source TEXT);
        CREATE TABLE IF NOT EXISTS pieces(owner TEXT,event TEXT,part INTEGER,body TEXT,stamp REAL,
          PRIMARY KEY(owner,event,part));
        CREATE TABLE IF NOT EXISTS inputs(job TEXT PRIMARY KEY,body TEXT,stamp REAL);
        CREATE TABLE IF NOT EXISTS receipts(job TEXT PRIMARY KEY,digest TEXT);
        """)


def sweep(c):
    cutoff=time.time()-3600
    c.execute("DELETE FROM pieces WHERE stamp<?",(cutoff,))
    c.execute("DELETE FROM inputs WHERE stamp<?",(cutoff,))


def stage(c,owner,event,data):
    index=data["part"]
    body=data["chunk"]
    if type(index)!=int or not 0<=index<32 or not isinstance(body,str) or not 0<len(body)<=524288:
        raise ValueError()
    base64.b64decode(body,validate=True)
    sweep(c)
    if c.execute("SELECT total(length(body)) FROM pieces").fetchone()[0]>64*1024*1024:
        raise ValueError()
    c.execute("INSERT OR REPLACE INTO pieces VALUES(?,?,?,?,?)",(owner,event,index,body,time.time()))
    return {"part":index}


def office(raw,ext):
    with zipfile.ZipFile(io.BytesIO(raw)) as z:
        names=z.namelist()
        if len(names)>2048 or len(set(names))!=len(names):
            raise ValueError()
        remain=12*1024*1024
        def read(name):
            nonlocal remain
            remain-=z.getinfo(name).file_size
            if remain<0 or z.getinfo(name).file_size>6000000:
                raise ValueError()
            x=z.read(name)
            if b'<!' in x or b'\x00' in x or x.count(b'<')>180000:
                raise ValueError()
            root=ET.fromstring(x.decode('utf-8-sig'))
            for node in root.iter():
                node.tag=node.tag.split('}')[-1]
            return root
        if ext=='docx':
            for p in read("word/document.xml").iter("p"):
                yield ''.join(t.text or '' for t in p.iter('t'))
        elif ext=='pptx':
            for name in sorted((n for n in names if re.fullmatch(r'ppt/slides/slide\d+.xml',n)),key=lambda n:int(n[16:-4])):
                yield name
                for t in read(name).iter("t"):
                    yield t.text or ''
        else:
            strings=[]
            if 'xl/sharedStrings.xml' in names:
                strings=[''.join(t.text or '' for t in a.iter('t')) for a in read('xl/sharedStrings.xml').iter('si')]
            for name in sorted(n for n in names if re.fullmatch(r'xl/worksheets/sheet\d+.xml',n)):
                yield name
                for cell in read(name).iter("c"):
                    val=cell.findtext("v","")
                    if cell.get('t')=='s':
                        val=strings[int(val)]
                    elif cell.get('t')=='inlineStr':
                        val=''.join(t.text or '' for t in cell.iter('t'))
                    elif cell.find('f') is not None and not val:
                        val='[公式无缓存值]'
                    yield cell.get('r','')+'='+val


def prepare(c,owner,event,data,save=None):
    parts=data['parts']
    if type(parts)!=int or not 1<=parts<=32:
        raise ValueError()
    rows=c.execute("SELECT part,body FROM pieces WHERE owner=? AND event=? ORDER BY part",(owner,event)).fetchall()
    if [r[0] for r in rows]!=list(range(parts)):
        raise ValueError()
    raw=b''.join(base64.b64decode(r[1],validate=True) for r in rows)
    if len(raw)>LIMIT or hashlib.sha256(raw).hexdigest()!=data['digest']:
        raise ValueError()
    return retain(c,owner,save,raw,data["digest"])


def retain(c,owner,save,raw,digest):
    payload=parse(raw)
    if save:
        names="、".join(d["name"] for d in json.loads(payload)[0])
        used=c.execute("SELECT coalesce(sum(length(raw)),0) FROM library").fetchone()[0]
        if used+len(raw)>256*1024**2:
            raise ValueError("本地附件库已满")
        c.execute("INSERT INTO library VALUES(?,?,?,?,?,NULL,?)",
                  (save,owner,names,digest,raw,time.time()))
    return payload


def parse(raw):
    files=json.loads(raw)
    if not isinstance(files,list) or not 1<=len(files)<=8:
        raise ValueError()
    docs=[]
    images=[]
    size=0
    for f in files:
        name=f['name']
        if not isinstance(name,str) or not 1<=len(name)<=160 or not name.isprintable():
            raise ValueError()
        body=base64.b64decode(f['data'],validate=True)
        ext=name.lower().split('.')[-1]
        if not body or len(body)>8*1024*1024:
            raise ValueError()
        if ext in ('jpg','jpeg') and body.startswith(b'\xff\xd8\xff') and body.endswith(b'\xff\xd9'):
            if len(body)>1500000:
                raise ValueError()
            images.append(f['data'])
            docs.append(dict(name=name,image=len(images)))
            continue
        if ext in ('docx','xlsx','pptx'):
            buf=[]
            for line in office(body,ext):
                if line.strip():
                    buf.append(line)
                    size+=len(line)+1
                    if size>16000:
                        raise ValueError()
            text='\n'.join(buf)
        elif ext in ('txt','csv','md','json','tsv'):
            try:
                text=body.decode('utf-8-sig')
            except UnicodeDecodeError:
                text=body.decode('gb18030')
            size+=len(text)
        else:
            raise ValueError()
        if not text.strip() or size>16000 or '\x00' in text:
            raise ValueError()
        docs.append(dict(name=name,text=text))
    report=json.dumps(docs,ensure_ascii=False)
    if protect(report)!=report or blocked(report) or any(protect(d.get('text',''))!=d.get('text','') for d in docs):
        raise ValueError()
    return json.dumps([docs,images],ensure_ascii=False)


def unique_evidence(documents, images):
    """Coalesce exact extracted content only, keeping every original source label."""
    seen, docs, pictures = {}, [], []
    for item in documents:
        image = "image" in item
        content = images[item["image"]-1] if image else item["text"]
        key = (image,content)
        if key in seen:
            seen[key].setdefault("also_in",[]).append(item["name"])
            continue
        record = dict(item)
        if image:
            pictures.append(content)
            record["image"] = len(pictures)
        docs.append(record)
        seen[key] = record
    return docs,pictures


def reference(c,owner,job,goal):
    from .conversations import current
    chat=current(c,job)
    if goal=="附件列表":
        rows=c.execute("""SELECT substr(l.job,1,10),names,host FROM library l
                          LEFT JOIN chat_jobs m ON m.job=l.job WHERE owner=? AND coalesce(m.chat,'')=?
                          ORDER BY stamp DESC LIMIT 50""",(owner,chat))
        return "\n".join(f"{i} · {name} · {'网盘' if host else '本地'}" for i,name,host in rows) or "还没有留存的附件。"
    match=re.fullmatch(r"(追问附件|移除附件) (\S+)(?:\s+(.+))?",goal,re.S)
    if not match:
        return None
    action,key,question=match.groups()
    rows=c.execute("""SELECT l.job,host FROM library l LEFT JOIN chat_jobs m ON m.job=l.job
        WHERE owner=? AND coalesce(m.chat,'')=? AND
        (substr(l.job,1,10)=? OR instr(names,?)>0) LIMIT 2""",(owner,chat,key,key)).fetchall()
    if len(rows)!=1:
        return "找不到唯一附件，请发送「附件列表」并使用编号。"
    source,host=rows[0]
    if action=="移除附件":
        if question or key!=source[:10]:
            return "请用「移除附件 十位编号」。"
        c.execute("DELETE FROM library WHERE job=?",(source,))
        return "已移除本地留存和索引。网盘副本及历史对话需另行清理。"
    if not question:
        return "请在附件编号后写下问题。"
    c.execute("INSERT INTO citations VALUES(?,?)",(job,source))
    return None


class Buffer(io.BytesIO):
    def write(self,data):
        if self.tell()+len(data)>LIMIT:
            raise ValueError()
        return super().write(data)


def material(db,job):
    with db.db() as c:
        row=c.execute("""SELECT l.* FROM library l JOIN citations r ON r.source=l.job
                         LEFT JOIN shared_reads q ON q.job=r.job
                         LEFT JOIN shared_files s ON s.job=l.job
                         WHERE r.job=? AND (q.job IS NULL OR (q.grant_id=s.grant_id AND s.expires>strftime('%s','now')))""",(job,)).fetchone()
    if not row:
        raise ValueError()
    raw=row["raw"]
    if raw is None:
        if not row["host"] or row["host"]!=os.getenv("AI_DRIVE_HOST"):
            raise ValueError()
        out=Buffer()
        drive.request("download",path="/我的文档/LinZe-"+row["job"]+".bin",output=out)
        raw=out.getvalue()
    if hashlib.sha256(raw).hexdigest()!=row["digest"]:
        raise ValueError()
    return parse(raw)


def offload(db,job):
    host=os.getenv("AI_DRIVE_HOST")
    if not host or not os.getenv("AI_DRIVE_TOKEN"):
        return
    with db.db() as c:
        row=c.execute("SELECT raw,digest FROM library WHERE job=? AND host IS NULL AND owner!='web'",(job,)).fetchone()
    if not row:
        return
    raw,digest=row
    name="LinZe-"+job+".bin"
    total=(len(raw)+drive.BLOCK-1)//drive.BLOCK
    for i in range(total):
        drive.request("uploadChunk",path="/我的文档",name=name,uploadID=job,index=i,total=total,
                      content=base64.b64encode(raw[i*drive.BLOCK:(i+1)*drive.BLOCK]).decode())
    if drive.request("download",path="/我的文档/"+name,output=Buffer())!=digest:
        raise ValueError()
    with db.db() as c:
        c.execute("UPDATE library SET raw=NULL,host=? WHERE job=? AND digest=?",(host,job,digest))
