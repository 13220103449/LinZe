import base64
import hashlib
import io
import json
import tempfile
import threading
import unittest
from pathlib import Path
from unittest.mock import patch
from urllib.request import Request, urlopen
from linze.runtime import Runtime
from linze.memory import Ledger
from linze.mobile import Devices, mobile_server
from linze import provider
from linze.hub import Router


def encoded(raw):
    return base64.b64encode(raw).decode()


class MobileUpload(unittest.TestCase):
    def setUp(self):
        tmp=tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.calls=[]
        def response(req,timeout):
            self.calls.append(json.loads(req.data))
            return io.BytesIO(json.dumps(dict(choices=[dict(message=dict(content='{"answer":"测试答复"}'))])).encode())
        with patch.dict('os.environ',LINZE_URL="https://example.invalid",LINZE_KEY="testing",LINZE_MODEL="vision"),patch("linze.provider.build_opener") as client:
            client.return_value.open.side_effect=response
            vision=provider.from_env()
        self.rt=Runtime(Ledger(Path(tmp.name)/"app.db"),Router(None,vision=vision))
        self.d=Devices(self.rt.db,live=True)
        self.key=self.d.call("/pair","",dict(code=self.d.invite("private"),label="Android"))["token"]

    def send(self,files,question="做会议稿"):
        server=mobile_server(self.d,0)
        threading.Thread(target=server.serve_forever,daemon=True).start()
        self.addCleanup(server.server_close)
        self.addCleanup(server.shutdown)
        def post(**data):
            req=Request("http://127.0.0.1:%d/send"%server.server_port,json.dumps(dict(event="event",**data)).encode(),
                        {"Authorization":"Bearer "+self.key,"Content-Type":"application/json"})
            with urlopen(req,timeout=10) as result:
                return json.load(result)
        raw=json.dumps([dict(name=n,data=encoded(b)) for n,b in files]).encode()
        step=360*1024
        for i,offset in enumerate(range(0,len(raw),step)):
            self.assertEqual(post(part=i,chunk=encoded(raw[offset:offset+step])),{"part":i})
        return post(text=question,parts=i+1,digest=hashlib.sha256(raw).hexdigest())

    def test_duplicate_evidence(self):
        pic = b'\xff\xd8\xff'+b'a'*300+b'\xff\xd9'
        self.send([("a.jpg",pic),("b.jpg",pic),("a.csv",b"test,35"),("b.csv",b"test,35"),
                   ("c.csv",b"test,36")])
        self.rt.tick()
        content = self.calls[0]["messages"][1]["content"]
        docs = json.loads(content[0]["text"])["documents"]
        self.assertEqual(len(content),2)
        self.assertEqual(len(docs),3)
        self.assertEqual(docs[0]["also_in"],["b.jpg"])
        self.assertEqual(docs[1]["also_in"],["b.csv"])
        self.assertEqual(docs[2]["text"],"test,36")

    def test_mixed(self):
        pic=b'\xff\xd8\xff'+b'a'*400000+b'\xff\xd9'
        files=[("会议.jpg",pic),("数据.csv","单量,35".encode())]
        first=self.send(files)
        self.assertEqual(first,self.send(files))
        self.rt.tick()
        self.assertEqual(len(self.calls),1)
        content=self.calls[0]['messages'][1]['content']
        self.assertIn('单量,35',content[0]['text'])
        self.assertEqual(content[1]['image_url']['url'],'data:image/jpeg;base64,'+encoded(pic))
        self.assertFalse(provider.pictures.get())
        self.assertEqual(self.d.call('/history',self.key,{})['messages'][0]['answer'],'测试答复')
        with self.rt.db.db() as c:
            for table in ('inputs','pieces'):
                self.assertEqual(c.execute('SELECT count(*) FROM '+table).fetchone()[0],0)

    def test_reject(self):
        with self.assertRaises(PermissionError):
            self.d.call('/send','',dict(event='event',part=0,chunk='YWJj'))
        with self.assertRaises(ValueError):
            self.d.call('/send',self.key,dict(event='event',text='x',parts=1,digest='wrong'))
        for body in [b'password=not-a-real-password',b'a'*16001]:
            with self.assertRaises(Exception) as e:
                self.send([('a.txt',body)])
            self.assertEqual(e.exception.code,400)
        self.assertFalse(self.rt.tick())

    def test_office(self):
        import zipfile
        def office(path,xml):
            out=io.BytesIO()
            with zipfile.ZipFile(out,'w') as z:
                z.writestr(path,xml.encode())
            return out.getvalue()
        files=[
            ('周会.docx',office('word/document.xml','<doc><p><t>下周</t><t>开会</t></p></doc>')),
            ('计划.pptx',office('ppt/slides/slide2.xml','<slide><t>行动计划</t></slide>')),
            ('经营.xlsx',office('xl/worksheets/sheet1.xml','<sheet><c r="D5"><v>5566</v></c></sheet>'))]
        self.rt.model.primary=self.rt.model.vision
        self.send(files)
        self.rt.tick()
        content=self.calls[0]['messages'][1]['content']
        for label in ('下周开会','行动计划','D5=5566'):
            self.assertIn(label,content)
        self.assertNotIn("image_url",content)

    def test_retained(self):
        cloud={}
        def request(action,**params):
            if action=="uploadChunk":
                cloud[params["name"]]=base64.b64decode(params["content"])
            else:
                data=cloud[params["path"].split("/")[-1]]
                params["output"].write(data)
                return hashlib.sha256(data).hexdigest()
        with patch.dict("os.environ",AI_DRIVE_HOST="example.invalid",AI_DRIVE_TOKEN="test"),patch("linze.drive.request",request):
            job=self.send([("报表.csv",b"amount,3591")],"留存 看看数据")["job"]
            self.rt.model.primary=self.rt.model.vision
            self.rt.tick()
            self.assertEqual(len(cloud),1)
            other=self.d.call("/pair","",dict(code=self.d.invite("private"),label="Other"))["token"]
            def ask(key,event):
                self.d.call("/send",key,dict(event=event,text="追问附件 报表 数额是多少"))
                return self.rt.tick()
            self.assertFalse(ask(other,"b"))
            self.assertTrue(ask(self.key,"c"))
            self.assertIn("3591",str(self.calls[-1]))
            self.assertEqual(len(self.calls),2)
            cloud[next(iter(cloud))]=b"bad"
            self.assertTrue(ask(self.key,"d"))
            self.assertEqual(len(self.calls),2)
            self.d.call("/send",self.key,dict(event="e",text="移除附件 "+job[:10]))
            self.assertFalse(ask(self.key,"f"))
