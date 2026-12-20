"""Offline skill lookup baseline, including SQLite connection cost."""
import json
from pathlib import Path
from statistics import median
from tempfile import TemporaryDirectory
from time import perf_counter_ns

from linze.budget import estimate
from linze.memory import Ledger
from linze.skills import Router, configure


def bench(size):
    with TemporaryDirectory() as tmp:
        db = Ledger(Path(tmp)/"bench.sqlite")
        router = Router(db)
        with db.db() as c:
            for i in range(size):
                ident = c.execute("INSERT INTO skills VALUES(NULL,?,?,?,'approved')",
                                  ("private",f"核对第{i:04d}组数据",str(i))).lastrowid
                configure(c,"private",ident,[f"整理资料{i:04d}"])
        elapsed, tokens, correct, hits = [], [], 0, 0
        for i in range(100):
            n = (i*37)%size
            case = i%4
            goal = (f"请整理资料{n:04d}。","无关的天气查询",f"整理资料{n:04d}",f"不用技能 整理资料{n:04d}")[case]
            start = perf_counter_ns()
            match, bodies = router.route("web" if case==2 else "private",goal,load=True)
            elapsed.append((perf_counter_ns()-start)/1e6)
            expected = [f"核对第{n:04d}组数据"] if case==0 else []
            hits += bool(bodies)
            correct += bodies==expected and bool(match)==bool(expected)
            tokens.append(estimate(bodies[0])-estimate("") if bodies else 0)
        if correct!=100 or hits!=25:
            raise AssertionError((size,correct,hits))
        return dict(skills=size,cases=100,correct=correct,hits=hits,
                    p50_ms=round(median(elapsed),3),p95_ms=round(sorted(elapsed)[94],3),
                    max_estimated_body_tokens=max(tokens))


if __name__=="__main__":
    for size in (1,50,1000):
        print(json.dumps(bench(size)))
