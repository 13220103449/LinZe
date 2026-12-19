"""Opt-in Chat Completions transport. No redirect of credentials."""

import json
import os
from urllib.parse import urlsplit
from urllib.request import HTTPRedirectHandler, Request, build_opener


class NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, *args):
        return None


def from_env(prefix="LINZE_"):
    url, key, name = (
        os.getenv(prefix + k, "").strip() for k in ("URL", "KEY", "MODEL")
    )
    target = urlsplit(url)
    if (
        not key
        or not name
        or target.scheme != "https"
        or not target.hostname
        or target.username is not None
        or target.query
        or target.fragment
    ):
        raise ValueError("Set LINZE_URL (HTTPS), LINZE_KEY and LINZE_MODEL")
    client = build_opener(NoRedirect())

    def call(system, data, cap=None, row=None):
        body = {
            "model": name,
            "messages": [
                {"role": "system", "content": system},
                {
                    "role": "user",
                    "content": json.dumps(
                        data, ensure_ascii=False, separators=(",", ":")
                    ),
                },
            ],
        }
        if cap is not None:
            body["max_tokens"] = cap
        req = Request(
            url,
            json.dumps(body).encode(),
            {"Content-Type": "application/json", "Authorization": "Bearer " + key},
        )
        with client.open(req, timeout=60) as response:
            raw = response.read(2_000_001)
        if len(raw) > 2_000_000:
            raise ValueError("Response too large")
        response = json.loads(raw)
        usage = response.get("usage") or {}
        if row is not None:
            for k, v in [
                ("prompt_tokens", "input"),
                ("completion_tokens", "output"),
                ("total_tokens", "total"),
            ]:
                if type(usage.get(k)) is int:
                    row[v] = usage[k]
            if "input" in row and "output" in row:
                row.setdefault("total", row["input"] + row["output"])
            cached = (usage.get("prompt_tokens_details") or {}).get(
                "cached_tokens", usage.get("prompt_cache_hit_tokens")
            )
            if type(cached) is int:
                row["cached"] = cached
        choice = response["choices"][0]
        if choice.get("finish_reason") == "length":
            from .budget import Pause

            raise Pause("输出达到上限，未把截断内容当作完成。请提高档位或拆分任务。")
        obj = json.loads(choice["message"]["content"])
        if not isinstance(obj, dict):
            raise ValueError("Expected a JSON object")
        return obj

    call.metered = True
    return call
