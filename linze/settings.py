"""Private owner settings. Only opaque ciphertext is kept in SQLite."""
import json
import os
import threading
from urllib.parse import urlsplit

from .hub import Router
from .provider import endpoint


def field(value, limit=160):
    if not isinstance(value, str) or not 0 < len(value.strip()) <= limit or not value.isprintable():
        raise ValueError()
    return value.strip()


def address(url, kind):
    url = field(url, 1024).rstrip("/")
    target = urlsplit(url)
    if (target.scheme != "https" or not target.hostname or target.username is not None
            or "?" in url or "#" in url or "\\" in url or " " in url or target.port == 0):
        raise ValueError()
    suffix = {"openai": "/chat/completions", "anthropic": "/messages"}[kind]
    if not target.path:
        url += "/v1"
    return url if url.endswith(suffix) else url + suffix


class Settings:
    def __init__(self, rt):
        self.rt = rt
        self.default = rt.model
        self.lock = threading.RLock()
        self.path = rt.db.path.with_suffix(".models.key")
        with rt.db.db() as c:
            c.execute("CREATE TABLE IF NOT EXISTS model_config(id INTEGER PRIMARY KEY, payload BLOB)")
            row = c.execute("SELECT payload FROM model_config WHERE id=1").fetchone()
        self.config = dict(vendors={}, active=None)
        self.locked = False
        if row:
            try:
                self.config = json.loads(self.cipher(False).decrypt(row[0]))
            except (ImportError, OSError, ValueError):
                self.locked = True
            except Exception as error:
                from cryptography.fernet import InvalidToken
                if not isinstance(error,InvalidToken):
                    raise
                self.locked = True
            self.apply(None if self.locked else self.resolve(self.config))

    def cipher(self, create):
        from cryptography.fernet import Fernet
        if create and not self.path.exists():
            with open(self.path, "xb", opener=lambda p,f: os.open(p,f,0o600)) as out:
                out.write(Fernet.generate_key())
                out.flush()
                os.fsync(out.fileno())
        return Fernet(self.path.read_bytes())

    def resolve(self, cfg):
        if not cfg["active"]:
            return self.default
        vendor, name = cfg["active"]
        v = cfg["vendors"][vendor]
        primary = endpoint(v["url"], v["key"], name, v["kind"])
        base = self.default
        return Router(primary, **{k:getattr(base,k,None) for k in
                                  ("fast","expert","specialists","vision","local")})

    def apply(self, model):
        self.rt.model = model
        self.rt.radar.model = self.rt.accounts.wrap(model, "机会分析")
        if hasattr(self.rt, "devices"):
            self.rt.devices.live = bool(model)

    def call(self, scope, op="list", vendor="", name="", url="", kind="", key=""):
        if scope != "private":
            raise PermissionError()
        with self.lock:
            if self.locked:
                raise RuntimeError("Model settings locked")
            cfg = json.loads(json.dumps(self.config))
            vendors = cfg["vendors"]
            if op != "list":
                if op != "reset":
                    vendor = field(vendor, 60)
                if op in ("create","add","use"):
                    name = field(name)
                if op == "create":
                    if vendor in vendors or len(vendors) >= 64:
                        raise ValueError()
                    secret = field(key,4096)
                    if not secret.isascii() or " " in secret:
                        raise ValueError()
                    vendors[vendor] = dict(url=address(url,kind),kind=kind,key=secret,models=[name])
                elif op == "add":
                    models = vendors[vendor]["models"]
                    if name not in models and len(models) < 100:
                        models.append(name)
                    elif name not in models:
                        raise ValueError()
                elif op == "use" and name in vendors[vendor]["models"]:
                    cfg["active"] = [vendor,name]
                elif op == "reset":
                    cfg["active"] = None
                elif op == "remove" and (not cfg["active"] or cfg["active"][0] != vendor):
                    del vendors[vendor]
                else:
                    raise ValueError()
                model = self.resolve(cfg)
                payload = self.cipher(True).encrypt(json.dumps(cfg).encode())
                with self.rt.db.db() as c:
                    c.execute("INSERT OR REPLACE INTO model_config VALUES(1,?)",(payload,))
                self.config = cfg
                self.apply(model)
            return dict(active=cfg["active"], vendors=[
                dict(vendor=k,url=v["url"],kind=v["kind"],models=v["models"])
                for k,v in vendors.items()])



def browser_page():
    """Reuse only the marked form and its client. No access to the owner API."""
    from importlib.resources import files
    ui = files("linze").joinpath("ui.html").read_text(encoding="utf8")
    css = ui.split("<style>")[1].split("</style>")[0]
    form = ui.split("<!--model-form-->")[1].split("<!--/model-form-->")[0]
    client = ui.split("// model-client-start")[1].split("// model-client-end")[0]
    return """<!doctype html><html lang="zh-CN"><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<title>林泽 · 模型管理</title><style>""" + css + """
body{display:block;height:auto}main{max-width:860px;margin:auto}.studio{padding:22px}
</style><main class="studio"><h2>林泽 · 模型管理</h2>
<p>仅在信任的设备使用。授权有效期为 10 分钟。</p>
<div id="login" class="card"><form id="auth" autocomplete="off">
<div class="fields"><label>一次性授权码<input id="code" type="password" required autocomplete="off"></label></div>
<button class="primary">连接</button></form><output id="notice"></output></div>
<div id="panel" hidden>""" + form + """<button id="exit">退出并撤销授权</button></div></main>
<script>
const $=id=>document.getElementById(id), ownerView=()=>!!session, refresh=()=>{}
let session='',timer
function button(label,fn){let b=document.createElement('button');b.textContent=label;b.onclick=fn;return b}
function lock(){
 resetModelView();session='';clearTimeout(timer);$('vendorForm').reset();$('vendorList').replaceChildren()
 $('login').hidden=false;$('panel').hidden=true;$('notice').textContent='连接已结束，请重新授权。'
}
async function api(action,data){
 if(location.protocol!=='https:')throw Error()
 const r=await fetch('/models',{method:'POST',redirect:'error',credentials:'omit',
  headers:{'Content-Type':'application/json','Authorization':'Bearer '+session},body:JSON.stringify(data)})
 if(r.status===401||r.status===403){lock();throw Error('授权过期，请重新连接。')}
 if(!r.ok)throw Error('请求未完成（HTTP '+r.status+'），请检查厂商名称、HTTPS 地址和服务端加密配置。')
 return r.json()
}
$('auth').onsubmit=async e=>{
 e.preventDefault();session=$('code').value.trim();$('code').value=''
 try{
  session=(await api('models',{op:'unlock'})).session
  timer=setTimeout(lock,600000);$('login').hidden=true;$('panel').hidden=false;await models()
 }catch(e){lock();$('notice').textContent='请检查 HTTPS 地址、授权码及有效期。'}
}
$('exit').onclick=async()=>{try{await api('models',{op:'logout'})}finally{lock()}}
window.addEventListener('pagehide',lock)
""" + client + "</script></html>"
