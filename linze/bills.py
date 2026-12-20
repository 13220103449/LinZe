"""Strict local CNY CSV adapter. Preserve original columns, never infer refunds."""
import csv
from datetime import datetime, timedelta, timezone
import hashlib
import io
import json
import re


FIELDS = {
    "编号": ("流水号","交易单号","交易订单号","交易号"),
    "时间": ("时间","交易时间","交易日期时间"),
    "方向": ("收/支","收支","方向"),
    "金额": ("金额(元)","金额（元）","人民币金额"),
}


def amount(value):
    if not re.fullmatch(r"[¥￥]?(?:[0-9]{1,12}|[0-9]{1,3}(?:,[0-9]{3}){1,3})(?:\.[0-9]{1,2})?",value):
        raise ValueError("Invalid CNY amount")
    whole,_,part = value.lstrip("¥￥").replace(",","").partition(".")
    return int(whole)*100+int(part.ljust(2,"0"))


def yuan(cents):
    return f"{cents//100}.{cents%100:02d}"


def prepare(c, source, text):
    if not isinstance(text,str) or len(text.encode())>512*1024 or "\0" in text:
        raise ValueError()
    rows=csv.reader(io.StringIO(text.removeprefix("\ufeff"),newline=""),strict=True)
    headers=next(rows,[])
    names=[h.strip() for h in headers]
    if (not 4<=len(names)<=50 or len(set(names))!=len(names) or not all(names)
            or any(not h.isprintable() for h in names)):
        raise ValueError()
    mapping={}
    for role,aliases in FIELDS.items():
        matching=[headers[i] for i,name in enumerate(names) if name in aliases]
        if len(matching)!=1:
            raise ValueError("Ambiguous or missing column")
        mapping[role]=matching[0]
    seen={}
    lines=[]
    income=expense=duplicates=0
    for row in rows:
        if not row:
            continue
        if len(row)!=len(headers):
            raise ValueError("Malformed row")
        original=dict(zip(headers,row))
        data={k:original[v].strip() for k,v in mapping.items()}
        for k,v in original.items():
            if k.strip() in ("状态","交易状态","当前状态") and v.strip() not in ("成功","已完成","交易成功","支付成功"):
                raise ValueError("Unsettled payment")
            if k.strip() in ("币种","货币","Currency") and v.strip() not in ("CNY","人民币","RMB"):
                raise ValueError()
        direction=data["方向"]
        if direction not in ("收入","支出") or not data["编号"]:
            raise ValueError()
        if not re.fullmatch(r"[0-9]{4}-[0-9]{2}-[0-9]{2} [0-9]{2}:[0-9]{2}:[0-9]{2}",data["时间"]):
            raise ValueError("Expected UTC+8 date and time")
        at=datetime.strptime(data["时间"],"%Y-%m-%d %H:%M:%S").replace(tzinfo=timezone(timedelta(hours=8)))
        cents=amount(data["金额"])*(1 if direction=="收入" else -1)
        key="cny:"+data["编号"]
        record=dict(id=key,version=1,kind="人民币流水",at=at.isoformat(),
                    data=dict(cents=cents,original=original))
        raw=json.dumps(record,ensure_ascii=False,sort_keys=True,separators=(",",":"))
        previous=seen.get(key)
        if previous is None:
            old=c.execute("SELECT raw,digest FROM life_entries WHERE source=? AND key=? AND version=1",
                          (source,key)).fetchone()
            if old:
                if hashlib.sha256(old["raw"].encode()).hexdigest()!=old["digest"]:
                    raise ValueError()
                previous=old["raw"]
        if previous is not None:
            if previous!=raw:
                raise ValueError("Conflicting transaction")
            duplicates+=1
            continue
        seen[key]=raw
        lines.append(raw)
        income+=max(0,cents)
        expense+=max(0,-cents)
    if not lines and not duplicates:
        raise ValueError("Empty file")
    summary=dict(mapping=mapping,added=len(lines),duplicates=duplicates,income=yuan(income),expense=yuan(expense))
    generation=c.execute("SELECT changed FROM life_sources WHERE name=?",(source,)).fetchone()[0]
    payload=json.dumps([source,generation,text,summary,lines],ensure_ascii=False).encode()
    summary["receipt"]=hashlib.sha256(payload).hexdigest()
    return summary,"\n".join(lines)
