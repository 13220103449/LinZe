import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

from linze.life import Life


class Bills(unittest.TestCase):
    def setUp(self):
        temp = TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.life = Life(Path(temp.name)/"life.db")
        self.life.call("private","grant","账单")
        self.header = "流水号,交易时间,收/支,金额(元),摘要\n"
        self.line = '001,2026-01-02 10:20:30,支出,"1,002.03","茶,点"\n'
        self.text = self.header+self.line+self.line+"002,2026-01-03 09:00:00,收入,0.10,收款\n"

    def op(self,op,**kw):
        return self.life.call("private",op,"账单",**kw)

    def test_preview_and_commit(self):
        info=self.op("bill-preview",text=self.text)
        self.assertEqual(self.op("search"),[])
        self.assertEqual((info["added"],info["duplicates"],info["income"],info["expense"]),(2,1,"0.10","1002.03"))
        with self.assertRaises(ValueError):
            self.op("bill-commit",text=self.text.replace("0.10","0.20"),receipt=info["receipt"])
        self.assertEqual(self.op("search"),[])
        self.op("bill-commit",text=self.text,receipt=info["receipt"])
        raw=json.loads(self.op("search",query="茶,点")[0]["raw"])
        self.assertEqual(raw["data"]["original"]["流水号"],"001")
        self.assertEqual(raw["data"]["cents"],-100203)
        with self.assertRaises(ValueError):
            self.op("bill-commit",text=self.text,receipt=info["receipt"])
        again=self.op("bill-preview",text=self.text)
        self.assertEqual((again["added"],again["duplicates"],again["expense"]),(0,3,"0.00"))

    def test_regrant_and_interleaved_import(self):
        preview=self.op("bill-preview",text=self.text)
        self.op("revoke")
        self.op("grant")
        with self.assertRaises(ValueError):
            self.op("bill-commit",text=self.text,receipt=preview["receipt"])
        preview=self.op("bill-preview",text=self.text)
        partial=self.header+self.line
        info=self.op("bill-preview",text=partial)
        self.op("bill-commit",text=partial,receipt=info["receipt"])
        with self.assertRaises(ValueError):
            self.op("bill-commit",text=self.text,receipt=preview["receipt"])
        self.assertEqual(len(self.op("search")),1)
        for field,value in [("币种","USD"),("交易状态","已取消")]:
            with self.assertRaises(ValueError):
                self.op("bill-preview",text=f"流水号,交易时间,收/支,金额(元),{field}\n003,2026-01-03 09:00:00,收入,0.10,{value}")

    def test_invalid_and_revoked(self):
        for text in [self.text.replace("0.10",v) for v in ["1.999","-2","1e3","￥","NaN"]]+[
                self.text.replace("收入","退款"),self.text.replace("002","001"),
                self.text.replace("摘要","流水号"),self.text.replace("金额(元)","美元")]:
            with self.assertRaises(ValueError):
                self.op("bill-preview",text=text)
        preview=self.op("bill-preview",text=self.text)
        self.op("revoke")
        with self.assertRaises(ValueError):
            self.op("bill-commit",text=self.text,receipt=preview["receipt"])
