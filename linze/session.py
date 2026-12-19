"""A local owner grants a single paired phone temporary access to the workbench."""
import secrets
import threading
import time
from .mobile_auth import authenticate


class Session:
    def __init__(self,db,desk):
        self.db=db
        self.desk=desk
        self.grant=None
        self.lock=threading.Lock()

    def authorize(self,scope,device=None,target="browser"):
        if scope!="private":
            raise PermissionError()
        with self.lock:
            self.grant=None
            if not device:
                return {"active":False}
            if target not in ("browser","desktop") or not self.desk or self.desk.halt.is_set():
                raise PermissionError()
            if target=="desktop" and not self.desk.desktop:
                raise PermissionError()
            if target=="browser" and not (self.desk.hosts or self.desk.fixture):
                raise PermissionError()
            with self.db.db() as c:
                if not c.execute("SELECT 1 FROM phones WHERE id=? AND expires>?",(device,time.time())).fetchone():
                    raise PermissionError()
                if c.execute("SELECT halted FROM interlock").fetchone()[0]:
                    raise PermissionError()
            self.grant=(device,target,time.monotonic()+600,secrets.token_hex(16))
            self.db.log("private","share_start",dict(device=device,target=target))
            return dict(active=True,seconds=600)

    def verify(self,key):
        with self.db.db() as c:
            device=authenticate(c,key)
            if (not self.grant or self.grant[0]!=device or self.grant[2]<=time.monotonic()
                    or c.execute("SELECT halted FROM interlock").fetchone()[0]):
                raise PermissionError()
        return self.grant

    def call(self,key,data):
        op=data["action"]
        if op not in ("view","click","key","text","end"):
            raise ValueError()
        with self.lock:
            device,target,deadline,nonce=self.verify(key)
            if op=="end":
                self.grant=None
                return {"ended":True}
            args={}
            if op!="view":
                if data.get("nonce")!=nonce:
                    raise ValueError("Refresh the image before another action")
                if op=="click":
                    args=dict(x=float(data["x"]),y=float(data["y"]))
                elif op=="key":
                    args=dict(key=data["key"])
                else:
                    args=dict(text=data["text"])
            self.grant=(device,target,deadline,secrets.token_hex(16))
            self.db.log("private","share_action",dict(device=device,target=target,action=op))
            result=self.desk.act(op,target=target,**args)
            current=self.verify(key)
            return dict(image=result["image"],nonce=current[3],target=target,
                        seconds=max(0,int(deadline-time.monotonic())))
