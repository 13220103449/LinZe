"""Synthetic content-only comparison. Requires optional tiktoken."""

import json

import tiktoken

from linze.budget import pack

enc = tiktoken.get_encoding("o200k_base")
q = "把上面的会议通知缩短至两句，保留日期和地点"
history = [
    dict(question=topic, answer=content * 15)
    for topic, content in [
        ("库存分析", "测试库存明细，按品类、数量汇总，周五补货。"),
        ("开发排期", "完成登录界面，提交后检查移动端兼容性。"),
        ("差旅计划", "本月预留交通费用，比较两家酒店的预算。"),
        ("外文学习", "本阶段练习听力，逐步增加练习难度。"),
        ("招聘", "优先考虑符合要求的人选，安排面试。"),
    ]
]
history.append(
    dict(
        question="写一份会议通知",
        answer="本周五12月18日14点在二楼会议室组织复盘。请提前准备数据，会上讨论下一步安排。",
    )
)
facts = [dict(id=1, name="会议通知", value="语气自然")]
for mode in ["deep", "balanced", "eco"]:
    x = pack(q, facts, [], history, mode)
    assert (
        history[-1] in x["recent_dialogue"]
        and x["facts"] == facts
        and x["question"] == q
    )
    print(mode, len(enc.encode(json.dumps(x, ensure_ascii=False))))
