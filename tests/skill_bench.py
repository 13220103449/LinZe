"""Compare actual user packet content with mocked replies, excluding model framing."""

import json
import statistics
import tempfile
import time
from pathlib import Path
from unittest.mock import Mock

import tiktoken

from linze.memory import Ledger
from linze.runtime import Runtime

enc = tiktoken.get_encoding("o200k_base")
with tempfile.TemporaryDirectory() as tmp:
    db = Ledger(Path(tmp) / "test.sqlite")
    model = Mock(return_value={"answer": "ok"})
    rt = Runtime(db, model)
    rt.router.register(
        "operations",
        "按销售、成本、租金分别核对，缺少数据时明确标注。",
        ["亏损分析", "spc"],
    )
    last = 1
    baseline = None
    for n in (1, 50, 1000):
        for i in range(last, n):
            rt.router.register(
                "operations", "不应出现的技能正文" + str(i), [f"周报{i:04d}"]
            )
        last = n
        packets = []
        for q in ["帮我做本月亏损分析", "晚安"]:
            rt.submit("operations", q)
            rt.tick()
            packet = model.call_args.args[1]
            assert len(packet["approved_methods"]) == int(q != "晚安")
            packets.append(
                json.dumps(packet, ensure_ascii=False, separators=(",", ":"))
            )
        if baseline is None:
            baseline = packets
        assert baseline == packets
        times = []
        for _ in range(100):
            start = time.perf_counter()
            assert rt.router.route("operations", "帮我做本月亏损分析", True)[1]
            times.append(1000 * (time.perf_counter() - start))
        print(
            n, [len(enc.encode(x)) for x in packets], round(statistics.median(times), 3)
        )
