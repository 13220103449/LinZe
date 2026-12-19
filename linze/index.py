"""Optional local Mem0 index. Vector results never bypass ledger visibility."""

import os
from threading import Lock


class MemIndex:
    def __init__(self, root, embedder=None):
        root.mkdir(parents=True, exist_ok=True, mode=0o700)
        os.environ["MEM0_DIR"] = str(root.resolve())
        os.environ["MEM0_TELEMETRY"] = "false"
        from mem0 import Memory

        if embedder is None:
            from pathlib import Path

            from model2vec import StaticModel

            path = Path(os.environ["LINZE_ENCODER"]).resolve(strict=True)
            encoder = StaticModel.from_pretrained(str(path))
            embedder = lambda s: encoder.encode(s).tolist()

        class Local:
            def embed(self, text, *args, **kw):
                return embedder(text)

        dims = len(embedder("林泽"))
        self.lock = Lock()
        self.engine = Memory.from_config(
            {
                "vector_store": {
                    "provider": "qdrant",
                    "config": {
                        "collection_name": "linze",
                        "embedding_model_dims": dims,
                        "path": str(root / "vectors"),
                        "on_disk": True,
                    },
                },
                "history_db_path": str(root / "history.sqlite"),
                "llm": {
                    "provider": "openai",
                    "config": {
                        "api_key": "disabled",
                        "openai_base_url": "http://127.0.0.1:1/v1",
                    },
                },
                "embedder": {
                    "provider": "openai",
                    "config": {
                        "api_key": "disabled",
                        "openai_base_url": "http://127.0.0.1:1/v1",
                    },
                },
            }
        )
        Local.config = self.engine.embedding_model.config
        Local.config.embedding_dims = dims
        self.engine.embedding_model = Local()

    def add(self, scope, ident, text):
        with self.lock:
            self.engine.add(
                text, user_id=scope, metadata={"revision": ident}, infer=False
            )

    def find(self, scope, text):
        with self.lock:
            hits = self.engine.search(text, user_id=scope, limit=30, rerank=False)[
                "results"
            ]
        return {
            int(x["metadata"]["revision"]): float(x["score"])
            for x in hits
            if x.get("score", 0) >= 0.4 and "revision" in (x.get("metadata") or {})
        }

    def close(self):
        with self.lock:
            self.engine.vector_store.client.close()
            self.engine._telemetry_vector_store.client.close()
            self.engine.db.connection.close()

    def sync(self, ledger, scopes):
        """Backfill the current revisions that were written during keyword-only mode."""
        for scope in scopes:
            facts = ledger.recall(scope, limit=100000)
            rows = self.engine.get_all(user_id=scope, limit=100000)["results"]
            seen = {(r.get("metadata") or {}).get("revision") for r in rows}
            for f in facts:
                if f["id"] not in seen:
                    self.add(scope, f["id"], f["name"] + " " + f["value"])
