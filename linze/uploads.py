"""Bounded, temporary mobile inputs. Never execute macros or resolve links."""
import base64
import hashlib
import io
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


def prepare(c,owner,event,data):
    parts=data['parts']
    if type(parts)!=int or not 1<=parts<=32:
        raise ValueError()
    rows=c.execute("SELECT part,body FROM pieces WHERE owner=? AND event=? ORDER BY part",(owner,event)).fetchall()
    if [r[0] for r in rows]!=list(range(parts)):
        raise ValueError()
    raw=b''.join(base64.b64decode(r[1],validate=True) for r in rows)
    if len(raw)>LIMIT or hashlib.sha256(raw).hexdigest()!=data['digest']:
        raise ValueError()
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
        if ext=='jpg' and body.startswith(b'\xff\xd8\xff') and body.endswith(b'\xff\xd9'):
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
