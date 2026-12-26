"""Minimal OpenAI-compatible chat client (stdlib only) with tool calling."""
from __future__ import annotations

import json
import random
import re
import time
import urllib.error
import urllib.request

from .redact import redact_secrets

_THINK_RE = re.compile(r"<think>.*?</think>", re.S)
_RETRY_AFTER_CAP = 5.0


def _parse_retry_after(headers) -> float | None:
    if not headers:
        return None
    raw = headers.get("Retry-After") or headers.get("retry-after")
    if not raw:
        return None
    try:
        val = float(str(raw).strip())
        return val if val > 0 else None
    except (TypeError, ValueError):
        return None


def _backoff_delay(attempt: int, base: float = 1.0, cap: float = 4.0) -> float:
    exp = min(cap, base * (2 ** attempt))
    return round(exp * (0.8 + 0.4 * random.random()), 2)


class LLMError(Exception):
    def __init__(self, message: str, code: str = "LLM_ERROR", retry_after: float | None = None):
        super().__init__(redact_secrets(message))
        self.code = code
        self.retry_after = retry_after


def clean_content(text: str | None) -> str:
    if not text:
        return ""
    text = _THINK_RE.sub("", text)
    # Unterminated <think> block (some reasoning models)
    if "<think>" in text:
        text = text.split("<think>")[0]
    return text.strip()


class OpenAICompatLLM:
    def __init__(self, base_url: str, api_key: str, model: str, temperature: float = 0.85,
                 max_tokens: int = 1500, timeout: int = 120):
        self.base_url = base_url.rstrip("/")
        self.api_key = api_key
        self.model = model
        self.temperature = temperature
        self.max_tokens = max_tokens
        self.timeout = timeout

    @classmethod
    def from_cfg(cls, llm_cfg: dict, fallback: dict | None = None) -> "OpenAICompatLLM":
        fb = fallback or {}
        return cls(
            base_url=llm_cfg.get("base_url") or fb.get("base_url", ""),
            api_key=llm_cfg.get("api_key") or fb.get("api_key", ""),
            model=llm_cfg.get("model") or fb.get("model", ""),
            temperature=llm_cfg.get("temperature", fb.get("temperature", 0.85)),
            max_tokens=llm_cfg.get("max_tokens", fb.get("max_tokens", 1500)),
            timeout=llm_cfg.get("timeout", fb.get("timeout", 120)),
        )

    def chat(self, messages: list[dict], tools: list[dict] | None = None,
             temperature: float | None = None, max_tokens: int | None = None) -> dict:
        body = {
            "model": self.model,
            "messages": messages,
            "temperature": self.temperature if temperature is None else temperature,
            "max_tokens": max_tokens or self.max_tokens,
        }
        if tools:
            body["tools"] = tools
            body["tool_choice"] = "auto"
        headers = {"Content-Type": "application/json"}
        if self.api_key:
            headers["Authorization"] = f"Bearer {self.api_key}"
        data = json.dumps(body, ensure_ascii=False).encode("utf-8")
        last_err = None
        for attempt in range(3):
            req = urllib.request.Request(self.base_url + "/chat/completions", data=data,
                                         headers=headers, method="POST")
            try:
                with urllib.request.urlopen(req, timeout=self.timeout) as resp:
                    payload = json.loads(resp.read().decode("utf-8"))
                break
            except urllib.error.HTTPError as e:
                detail = redact_secrets(e.read().decode("utf-8", "replace")[:600])
                ra = _parse_retry_after(getattr(e, "headers", None))
                code = ("LLM_RATE_LIMIT" if e.code == 429
                        else ("LLM_AUTH" if e.code in (401, 403)
                        else ("LLM_SERVER_ERROR" if e.code >= 500 else "LLM_HTTP_ERROR")))
                last_err = LLMError(f"模型接口返回 HTTP {e.code}: {detail}", code=code, retry_after=ra)
                if e.code in (429, 500, 502, 503, 504) and attempt < 2:
                    if ra is not None and ra > _RETRY_AFTER_CAP:
                        # Long server cooldown: fail fast so pool can rotate to another healthy model
                        raise last_err
                    time.sleep(min(ra, _RETRY_AFTER_CAP) if ra is not None else _backoff_delay(attempt))
                    continue
                raise last_err
            except TimeoutError as e:
                last_err = LLMError(f"模型接口超时: {e}", code="LLM_TIMEOUT")
                if attempt < 2:
                    time.sleep(_backoff_delay(attempt))
                    continue
                raise last_err
            except (urllib.error.URLError, OSError) as e:
                code = "LLM_TIMEOUT" if "timed out" in str(e).lower() else "LLM_NETWORK"
                last_err = LLMError(f"连不上模型接口: {e}", code=code)
                if attempt < 2:
                    time.sleep(_backoff_delay(attempt))
                    continue
                raise last_err
        else:  # pragma: no cover
            raise last_err or LLMError("unknown error", code="LLM_ERROR")
        try:
            msg = payload["choices"][0]["message"]
        except (KeyError, IndexError, TypeError):
            raise LLMError(f"模型返回格式不对: {str(payload)[:400]}", code="LLM_BAD_RESPONSE")
        tool_calls = []
        for tc in msg.get("tool_calls") or []:
            fn = tc.get("function") or {}
            tool_calls.append({
                "id": tc.get("id") or f"call_{len(tool_calls)}",
                "type": "function",
                "function": {"name": fn.get("name", ""), "arguments": fn.get("arguments") or "{}"},
            })
        return {
            "content": msg.get("content") or "",
            "tool_calls": tool_calls,
            "reasoning_content": msg.get("reasoning_content") or "",
        }


class MmxCLILLM:
    """Backend that reuses the user's logged-in MiniMax `mmx` CLI (no key copying).

    Converts OpenAI-style messages/tools to the Anthropic-style Messages API that
    `mmx text chat --messages-file` accepts.
    """

    def __init__(self, model: str = "MiniMax-M2.7", temperature: float = 0.85, max_tokens: int = 1500,
                 timeout: int = 180, binary: str = "mmx"):
        self.model = model or "MiniMax-M2.7"
        self.temperature = temperature
        self.max_tokens = max_tokens
        self.timeout = timeout
        self.binary = binary

    @staticmethod
    def convert(messages: list[dict]) -> tuple[str, list[dict]]:
        system_parts, out = [], []

        def push(role, blocks):
            if out and out[-1]["role"] == role:
                out[-1]["content"].extend(blocks)
            else:
                out.append({"role": role, "content": list(blocks)})

        for m in messages:
            role = m["role"]
            if role == "system":
                system_parts.append(m["content"])
            elif role == "user":
                push("user", [{"type": "text", "text": m["content"] or " "}])
            elif role == "assistant":
                blocks = []
                if m.get("content"):
                    blocks.append({"type": "text", "text": m["content"]})
                for tc in m.get("tool_calls") or []:
                    try:
                        args = json.loads(tc["function"].get("arguments") or "{}")
                    except json.JSONDecodeError:
                        args = {}
                    blocks.append({"type": "tool_use", "id": tc["id"], "name": tc["function"]["name"], "input": args})
                push("assistant", blocks or [{"type": "text", "text": "…"}])
            elif role == "tool":
                push("user", [{"type": "tool_result", "tool_use_id": m["tool_call_id"], "content": m["content"]}])
        return "\n\n".join(system_parts), out

    def chat(self, messages, tools=None, temperature=None, max_tokens=None) -> dict:
        import os
        import subprocess
        import tempfile

        system, msgs = self.convert(messages)
        temp = self.temperature if temperature is None else temperature
        temp = min(1.0, max(0.01, float(temp)))
        with tempfile.NamedTemporaryFile("w", suffix=".json", delete=False, encoding="utf-8") as f:
            json.dump(msgs, f, ensure_ascii=False)
            path = f.name
        cmd = [self.binary, "text", "chat", "--model", self.model, "--messages-file", path,
               "--max-tokens", str(max_tokens or self.max_tokens), "--temperature", str(temp), "--output", "json"]
        if system:
            cmd += ["--system", system]
        for t in tools or []:
            fn = t["function"]
            cmd += ["--tool", json.dumps({"name": fn["name"], "description": fn["description"],
                                          "input_schema": fn["parameters"]}, ensure_ascii=False)]
        try:
            r = subprocess.run(cmd, capture_output=True, text=True, timeout=self.timeout)
        except (OSError, subprocess.TimeoutExpired) as e:
            raise LLMError(f"mmx 调用失败: {e}")
        finally:
            os.unlink(path)
        raw = r.stdout.strip()
        try:
            data = json.loads(raw[raw.find("{"):]) if "{" in raw else {}
        except json.JSONDecodeError:
            data = {}
        if r.returncode != 0 or not isinstance(data.get("content"), list):
            raise LLMError(f"mmx 返回异常 (exit {r.returncode}): {(r.stderr or raw)[:400]}")
        text, calls = [], []
        for b in data["content"]:
            if b.get("type") == "text":
                text.append(b.get("text", ""))
            elif b.get("type") == "tool_use":
                calls.append({"id": b.get("id") or f"call_{len(calls)}", "type": "function",
                              "function": {"name": b.get("name", ""),
                                           "arguments": json.dumps(b.get("input") or {}, ensure_ascii=False)}})
        return {"content": "".join(text), "tool_calls": calls}


def make_llm(llm_cfg: dict, fallback: dict | None = None):
    provider = (llm_cfg.get("provider") or (fallback or {}).get("provider") or "openai").lower()
    if provider in ("mmx", "mmx-cli", "minimax-cli"):
        fb = fallback or {}
        return MmxCLILLM(model=llm_cfg.get("model") or fb.get("model") or "MiniMax-M2.7",
                         temperature=llm_cfg.get("temperature", fb.get("temperature", 0.85)),
                         max_tokens=llm_cfg.get("max_tokens", fb.get("max_tokens", 1500)),
                         timeout=llm_cfg.get("timeout", fb.get("timeout", 180)))
    return OpenAICompatLLM.from_cfg(llm_cfg, fallback)


class ScriptedLLM:
    """Deterministic fake used by tests and offline demos.

    `script` is a list of responses (dicts with content/tool_calls) or a callable
    receiving (messages, tools) and returning such a dict.
    """

    def __init__(self, script=None):
        self.script = script if script is not None else []
        self.calls: list[list[dict]] = []

    def chat(self, messages, tools=None, temperature=None, max_tokens=None):
        self.calls.append(messages)
        if callable(self.script):
            return self.script(messages, tools)
        if not self.script:
            return {"content": "嗯。", "tool_calls": []}
        item = self.script.pop(0)
        if isinstance(item, str):
            return {"content": item, "tool_calls": []}
        return {"content": item.get("content", ""), "tool_calls": item.get("tool_calls", [])}


def tool_call(name: str, args: dict, call_id: str = "c1") -> dict:
    return {"id": call_id, "type": "function",
            "function": {"name": name, "arguments": json.dumps(args, ensure_ascii=False)}}
