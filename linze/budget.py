"""Estimate input locally. Provider measurements always take precedence."""

import json
import re
import time
from urllib.error import HTTPError

from .memory import terms

# Optional context characters, maximum calls, estimated task tokens, output per call.
POLICIES = {
    "eco": (1200, 6, 12000, 1400),
    "balanced": (3200, 12, 36000, 3200),
    "deep": (14800, 18, 120000, 8000),
}


class Pause(Exception):
    pass


def pack(goal, refs, skills, recent, mode):
    # Deduplicate before budgeting. Distinct revisions and source IDs remain visible.
    unique = {}
    for ref in refs:
        unique.setdefault(json.dumps(ref,sort_keys=True,ensure_ascii=False),ref)
    refs = list(unique.values())
    room = POLICIES[mode][0]
    out = {"question": goal, "facts": [], "approved_methods": [], "recent_dialogue": []}
    query = terms(goal)

    def add(k, v):
        nonlocal room
        size = len(json.dumps(v, ensure_ascii=False))
        if size <= room:
            out[k].append(v)
            room -= size

    def rank(v):
        return len(terms(str(v)) & query)

    follow = bool(
        re.search(
            "上次|刚才|继续|那[个些]|这[个些]|之前|再改|刚刚|接着|上面|上述|它|他|换成|缩短|再来|展开|第二|第一|重写",
            goal,
        )
    )
    if mode == "deep":
        return dict(
            question=goal, facts=refs, approved_methods=skills, recent_dialogue=recent
        )
    if recent and follow:
        room = max(room, len(json.dumps(recent[-1], ensure_ascii=False)) + 760)
        add("recent_dialogue", recent[-1])
    if len(skills) == 1:
        add("approved_methods", skills[0])
        skills = []
    for item in sorted(refs, key=rank, reverse=True):
        add("facts", item)
    for item in sorted(skills, key=rank, reverse=True):
        if rank(item) or len(skills) == 1:
            add("approved_methods", item)
    for item in reversed(recent):
        if (rank(item) or follow) and item not in out["recent_dialogue"]:
            if len(out["recent_dialogue"]) >= (2 if mode == "eco" else 4):
                break
            add("recent_dialogue", item)
    out["recent_dialogue"].reverse()
    return out


def estimate(text):
    # Heuristic only. Provider tokenizers and chat wrappers vary.
    return 16 + sum(1.5 if ord(c) > 127 else 0.4 for c in text).__ceil__()


class Meter:
    def __init__(self, model, mode, check=None):
        self.check = check
        self.model = model
        self.mode = mode
        self.calls = []
        self.used = 0
        self.reason = None
        self.ceiling=POLICIES[mode][2]

    def __call__(self, system, data, *, promote=False, retry=False):
        _, max_calls, ceiling, cap = POLICIES[self.mode]
        ceiling=min(ceiling,self.ceiling)
        stage = next(
            (
                s
                for k, s in [
                    ("draft", "验收"),
                    ("tasks", "整合"),
                    ("roles", "拆单"),
                    ("revision", "返工"),
                    ("brief", "执行"),
                ]
                if k in data
            ),
            "对话",
        )
        if stage in ("验收", "拆单"):
            cap = min(cap, 1200)
        n = estimate(
            system + json.dumps(data, ensure_ascii=False, separators=(",", ":"))
        )
        from .provider import pictures
        n+=1800*len(pictures.get())
        if "question" in data:
            n+=48  # reserve for the optional lightweight escalation instruction
        if len(self.calls) >= max_calls or self.used + n + cap > ceiling:
            self.reason = "预计超过单任务预算，已在下一次调用前暂停。可查看已有任务记录，选择更高档位重新提交。"
            raise Pause(self.reason)
        row = dict(stage=stage, policy=self.mode, estimated_input=n, output_cap=cap)
        if promote:
            row["promote"]=True
        self.calls.append(row)
        try:
            if getattr(self.model, "metered", None) is True:
                obj = self.model(system, data, cap, row)
            else:
                obj = self.model(system, data)
        except (json.JSONDecodeError, HTTPError) as exc:
            delay = 1
            if isinstance(exc, HTTPError):
                # A broken response stream must not replace the original HTTP error.
                try:
                    exc.close()
                except Exception:
                    pass
                if exc.code != 429 and not 500 <= exc.code < 600:
                    raise
                wait = (exc.headers or {}).get("Retry-After")
                if wait is not None:
                    if wait.strip() not in ("0", "1", "2"):
                        raise
                    delay = max(delay, int(wait))
            if retry or not row.get("free_retry") or not self.check:
                raise
            row["estimated_total"] = n + cap
            self.used += row.get("total", n + cap)
            if len(self.calls) >= max_calls or self.used + n + cap > ceiling:
                raise
            row["retry_failure"] = True
            time.sleep(delay)
            self.check()
            return self(system, data, promote=promote, retry=True)
        if "total" not in row:
            row["estimated_total"] = n + estimate(json.dumps(obj, ensure_ascii=False))
        self.used += row.get("total", row.get("estimated_total", 0))
        if row.get("can_promote") and not promote and (
                not isinstance(obj,dict) or obj.get("escalate") is True or
                not isinstance(obj.get("answer"),str) or not obj["answer"].strip()):
            return self(system,data,promote=True)
        return obj

    def summary(self):
        return dict(
            mode=self.mode,
            replayed_calls=sum(bool(r.get("replayed")) for r in self.calls),
            fresh_tokens=sum(r.get("total",r.get("estimated_total",r["estimated_input"])) for r in self.calls if not r.get("replayed")),
            calls=self.calls,
            total=sum(
                r.get("total", r.get("estimated_total", r["estimated_input"]))
                for r in self.calls
            ),
            estimated=any("total" not in r for r in self.calls),
            limit=self.ceiling,
        )


def compact(packet):
    """Remove only exact repeated exchanges, preserving last occurrence and all facts."""
    original=packet.get("recent_dialogue",[])
    if len(original)<2:
        return 0
    unique=[]
    for entry in reversed(original):
        if entry not in unique:
            unique.append(entry)
    if len(unique)==len(original):
        return 0
    new=dict(packet,recent_dialogue=unique[::-1])
    before,after=[estimate(json.dumps(p,ensure_ascii=False,separators=(",",":"))) for p in (packet,new)]
    if after*100>85*before:
        return 0
    packet.update(new)
    return before-after
