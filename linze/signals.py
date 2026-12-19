"""Explicitly configured, read-only signal adapters. No link following or model calls."""

import json
import re
import subprocess
from datetime import datetime, time, timedelta, timezone
from email import policy
from email.parser import BytesParser
from html.parser import HTMLParser
from pathlib import Path
from urllib.parse import urlsplit
from urllib.request import Request, build_opener

from .provider import NoRedirect

CN = timezone(timedelta(hours=8))
MAX = 2_000_000


def clock():
    return datetime.now(CN)


def local(x):
    if not isinstance(x, datetime):
        x = datetime.combine(x, time())
    return x.astimezone(CN) if x.tzinfo else x.replace(tzinfo=CN)


def date_in(text, now):
    for m in re.finditer(
        r"(?<!\d)(?:(20\d\d)[年./-])?(\d{1,2})[月./-](\d{1,2})(?:日|号)?(?!\d)(?:[ T]*(\d{1,2})[:：点](\d{2})?)?",
        text,
    ):
        y, mo, d, h, mi = m.groups()
        try:
            dt = datetime(
                int(y or now.year),
                int(mo),
                int(d),
                int(h or 0),
                int(mi or 0),
                tzinfo=CN,
            )
            if not y and now.month == 12 and dt.month == 1:
                dt = dt.replace(year=now.year + 1)
            return dt
        except ValueError:
            continue


def event(title, body="", start=None, end=None, link=""):
    return dict(
        title=str(title).strip()[:200],
        body=str(body)[:5000],
        start=start,
        end=end,
        link=link if str(link).startswith("https://") else "",
    )


def calendar(raw, now, busy=False):
    import recurring_ical_events
    from icalendar import Calendar

    rows = []
    for v in recurring_ical_events.of(Calendar.from_ical(raw)).between(
        now - timedelta(days=1), now + timedelta(days=61)
    ):
        if str(v.get("STATUS", "")).upper() == "CANCELLED":
            continue
        if busy and str(v.get("TRANSP", "")).upper() == "TRANSPARENT":
            continue
        a = local(v.decoded("DTSTART"))
        b = local(v.decoded("DTEND")) if "DTEND" in v else a + timedelta(hours=1)
        if busy:
            rows.append((a, b))
        else:
            rows.append(
                event(
                    v.get("SUMMARY", ""),
                    str(v.get("LOCATION", "")) + " " + str(v.get("DESCRIPTION", "")),
                    a,
                    b,
                    str(v.get("URL", "")),
                )
            )
        if len(rows) > 2000:
            raise ValueError("too many events")
    return rows


def eml(raw):
    msg = BytesParser(policy=policy.default).parsebytes(raw)
    body = msg.get_body(preferencelist=("plain", "html"))
    return event(
        msg.get("Subject", ""),
        re.sub("<[^>]+>", " ", body.get_content()) if body else "",
    )


def agently(executable):
    def read(*args):
        res = subprocess.run(
            [executable, "message", *args], capture_output=True, check=True, timeout=15
        )
        if len(res.stdout) > MAX:
            raise ValueError()
        value = json.loads(res.stdout)
        return value.get("data", value) if isinstance(value, dict) else value

    page = read("+list", "--dir", "inbox", "--limit", "20")
    items = (
        page
        if isinstance(page, list)
        else page.get("messages", page.get("items", page.get("list")))
    )
    if not isinstance(items, list):
        raise ValueError("unsupported mailbox response")
    out = []
    for row in items[:20]:
        key = row.get("id") or row.get("message_id")
        if not key or not re.fullmatch(r"[\w-]{1,200}", key):
            raise ValueError()
        value = read("+read", "--id", key)
        value = value.get("message", value)
        body = value.get("body", value.get("text", ""))
        if isinstance(body, dict):
            body = body.get("text") or body.get("plain") or body.get("html", "")
        out.append(
            event(
                value.get("subject") or row.get("subject", ""),
                re.sub("<[^>]+>", " ", str(body)),
            )
        )
    return out


class Structured(HTMLParser):
    def __init__(self):
        super().__init__()
        self.scripts = []
        self.active = False

    def handle_starttag(self, tag, attrs):
        if tag == "script" and dict(attrs).get("type") == "application/ld+json":
            self.active = True
            self.scripts.append("")

    def handle_endtag(self, tag):
        if tag == "script":
            self.active = False

    def handle_data(self, data):
        if self.active:
            self.scripts[-1] += data


def structured(raw):
    doc = Structured()
    doc.feed(raw.decode("utf8", "replace"))
    out = []

    def visit(x):
        if isinstance(x, list):
            for y in x:
                visit(y)
        elif isinstance(x, dict):
            if (
                "Event" in str(x.get("@type", ""))
                and "startDate" in x
                and "Cancelled" not in str(x.get("eventStatus"))
            ):

                def dt(k):
                    return (
                        local(datetime.fromisoformat(x[k].replace("Z", "+00:00")))
                        if x.get(k)
                        else None
                    )

                out.append(
                    event(
                        x.get("name", ""),
                        json.dumps(x.get("location", ""), ensure_ascii=False)
                        + " "
                        + str(x.get("description", "")),
                        dt("startDate"),
                        dt("endDate"),
                        x.get("url", ""),
                    )
                )
            for y in x.values():
                visit(y)

    for chunk in doc.scripts:
        visit(json.loads(chunk))
    return out


def fetch(source, now):
    kind = source["kind"]
    if kind == "agently":
        return agently(source.get("cli", "agently-cli"))
    if "url" in source:
        u = urlsplit(source["url"])
        if u.scheme != "https" or not u.hostname or u.username or u.password:
            raise ValueError()
        with build_opener(NoRedirect()).open(
            Request(source["url"], headers={"User-Agent": "LinZe/0.5"}), timeout=12
        ) as r:
            raw = r.read(MAX + 1)
    else:
        with Path(source["file"]).open("rb") as f:
            raw = f.read(MAX + 1)
    if len(raw) > MAX:
        raise ValueError()
    if kind in ("calendar", "busy", "agenda"):
        return calendar(raw, now, kind == "busy")
    if kind == "eml":
        return [eml(raw)]
    if kind == "events":
        return structured(raw)
    if kind == "feed":
        import feedparser

        f = feedparser.parse(raw)
        if not f.entries and f.bozo:
            raise ValueError()
        return [
            event(
                x.get("title", ""),
                re.sub("<[^>]+>", " ", x.get("summary", "")),
                link=x.get("link", ""),
            )
            for x in f.entries[:100]
        ]
    raise ValueError()
