from pathlib import Path
from tempfile import TemporaryDirectory

from linze.index import MemIndex
from linze.memory import Ledger


def embed(s):
    return [1.0, 0.0, 0.0] if "咖啡" in s or "拿铁" in s else [0.0, 1.0, 0.0]


with TemporaryDirectory() as d:
    p = Path(d)
    idx = MemIndex(p / "idx", embed)
    db = Ledger(p / "test.db", idx)
    db.index = None
    db.write("general", "口味", "咖啡")
    db.index = idx
    idx.sync(db, ["general"])
    idx.sync(db, ["general"])
    assert idx.find("general", "拿铁")
    assert not idx.find("web", "拿铁")
    assert db.recall("general", "拿铁")
    db.write("general", "口味", "茶")
    assert not db.recall("general", "拿铁")
    assert not db.logs("general", "index_error")
    idx.engine.vector_store.client.close()
    idx.engine._telemetry_vector_store.client.close()
    idx.engine.db.connection.close()
    print("Mem0/Qdrant OK")
