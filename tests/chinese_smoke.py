from pathlib import Path
from tempfile import TemporaryDirectory

from linze.index import MemIndex
from linze.memory import Ledger

with TemporaryDirectory() as d:
    p = Path(d)
    idx = MemIndex(p / "idx")
    try:
        db = Ledger(p / "test.db", idx)
        coffee = db.write("private", "饮品", "喜欢喝拿铁")
        transit = db.write("private", "通勤", "地铁")
        db.write("private", "编程", "Python")
        for q, ident in [("咖啡偏好", coffee), ("上下班乘坐什么交通工具", transit)]:
            print(q, idx.find("private", q))
            assert db.recall("private", q)[0]["id"] == ident
            assert not db.recall("web", q)
        db.write("private", "饮品", "绿茶")
        assert coffee not in [x["id"] for x in db.recall("private", "咖啡偏好")]
        assert not db.logs("private", "index_error")
    finally:
        idx.close()
    print("Chinese semantic retrieval OK")
