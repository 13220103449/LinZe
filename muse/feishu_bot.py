"""Real-time Feishu IM bidirectional bridge via official `lark-cli` (pure stdlib).

Consumes `im.message.receive_v1` as bot (`lark-cli event consume`), enforces a
strict sender `open_id` allowlist (defaulting to the authenticated `lark-cli`
owner user; fail-closed if unknown), routes text through `agent.chat()` sharing
the main LinZe memory/skills/bots/approval brain, and replies via
`lark-cli im +messages-reply --as bot --markdown -`.
"""
from __future__ import annotations

import collections
import hashlib
import json
import re
import subprocess
import threading
import time
from typing import Any

from .feishu import _cli_env, find_lark_cli
from .redact import redact_secrets

_MENTION_RE = re.compile(r"@_user_\d+\s*")


def _idemp_key(message_id: str) -> str:
    h = hashlib.sha256(f"linze-feishu:{message_id}".encode("utf-8")).hexdigest()[:24]
    return f"lz_{h}"


def _extract_reply_text(res: dict[str, Any]) -> str:
    if not isinstance(res, dict):
        return ""
    reply = str(res.get("reply") or "").strip()
    if reply:
        pending = res.get("pending") or []
        if pending:
            ids = "、".join(f"#{p.get('pending_id')}" for p in pending if p.get("pending_id"))
            if ids and ids not in reply:
                reply += f"\n\n（有待审批操作 {ids}，可回复 `/approve <编号>` 或 `/reject <编号>`，或在网页/App 确认。）"
        return reply
    if res.get("preempted"):
        return ""
    err = str(res.get("error") or "").strip()
    return f"处理出错：{redact_secrets(err)[:300]}" if err else "刚卡了一下，再发一次试试？"


def send_feishu_reply(message_id: str, text: str, *, as_identity: str = "bot", timeout: int = 30) -> tuple[bool, str]:
    cli = find_lark_cli()
    if not cli:
        return False, "lark-cli not found"
    body = (text or "").strip()
    if not body:
        return True, ""
    if len(body) > 12000:
        body = body[:11900] + "\n…（内容较长，已截断）"
    ikey = _idemp_key(message_id)
    env = _cli_env(cli)
    # Try rich markdown reply first; fall back to plain text if formatting fails
    for flag in ("--markdown", "--text"):
        cmd = [
            cli, "im", "+messages-reply",
            "--as", as_identity,
            "--message-id", message_id,
            flag, "-",
            "--idempotency-key", ikey,
            "--json",
        ]
        try:
            proc = subprocess.run(cmd, input=body, capture_output=True, text=True, timeout=timeout, env=env)
        except (OSError, subprocess.TimeoutExpired) as exc:
            return False, redact_secrets(str(exc))[:240]
        if proc.returncode == 0:
            return True, ""
        last_err = redact_secrets((proc.stderr or proc.stdout or f"exit {proc.returncode}").strip())[:240]
    return False, last_err


def _discover_owner_open_id() -> str:
    cli = find_lark_cli()
    if not cli:
        return ""
    try:
        proc = subprocess.run(
            [cli, "whoami", "--as", "user"],
            capture_output=True, text=True, timeout=15, env=_cli_env(cli),
        )
        raw = (proc.stdout or "").strip()
        if "{" in raw:
            data = json.loads(raw[raw.find("{"):])
            obo = data.get("onBehalfOf") if isinstance(data, dict) else None
            if isinstance(obo, dict) and str(obo.get("openId") or "").startswith("ou_"):
                return str(obo["openId"])
    except Exception:  # noqa: BLE001
        pass
    return ""


class FeishuBotBridge:
    def __init__(self, agent, cfg: dict | None = None) -> None:
        self.agent = agent
        self.cfg = cfg or getattr(agent, "cfg", {}) or {}
        fcfg = (self.cfg.get("feishu") or {}) if isinstance(self.cfg, dict) else {}
        self.enabled = bool(fcfg.get("bot_enabled", True))
        self.allow_groups = bool(fcfg.get("allow_groups", False))
        self.conversation_id = int(fcfg.get("conversation_id") or 1)
        explicit_allow = fcfg.get("allowed_open_ids")
        self._explicit_allow: set[str] | None = (
            {str(x).strip() for x in explicit_allow if str(x).strip()}
            if isinstance(explicit_allow, list) and explicit_allow
            else None
        )
        self._allowed: set[str] = set(self._explicit_allow or ())
        self._stop = threading.Event()
        self._thread: threading.Thread | None = None
        self._proc: subprocess.Popen | None = None
        self._seen: collections.deque[str] = collections.deque(maxlen=500)
        self._seen_set: set[str] = set()
        self._lock = threading.Lock()
        self._stats = {
            "running": False,
            "replied": 0,
            "ignored": 0,
            "errors": 0,
            "last_error": "",
            "last_message_at": "",
        }

    def status(self) -> dict[str, Any]:
        with self._lock:
            return {
                "enabled": self.enabled,
                "allowed_count": len(self._allowed),
                "conversation_id": self.conversation_id,
                "allow_groups": self.allow_groups,
                **self._stats,
            }

    def _remember_seen(self, message_id: str) -> bool:
        """Return True if newly seen; False if duplicate."""
        if not message_id:
            return False
        with self._lock:
            if message_id in self._seen_set:
                return False
            if len(self._seen) == self._seen.maxlen:
                oldest = self._seen.popleft()
                self._seen_set.discard(oldest)
            self._seen.append(message_id)
            self._seen_set.add(message_id)
            return True

    def _ensure_allowlist(self) -> bool:
        if self._explicit_allow is not None:
            self._allowed = set(self._explicit_allow)
            return bool(self._allowed)
        if self._allowed:
            return True
        oid = _discover_owner_open_id()
        if oid:
            self._allowed = {oid}
            return True
        return False

    def handle_event(self, ev: dict[str, Any]) -> dict[str, Any]:
        """Process one decoded `im.message.receive_v1` event dict."""
        if not isinstance(ev, dict):
            return {"handled": False, "reason": "invalid"}
        if str(ev.get("sender_type") or "") != "user":
            self._bump("ignored")
            return {"handled": False, "reason": "non_user"}
        msg_id = str(ev.get("message_id") or ev.get("id") or "").strip()
        sender_id = str(ev.get("sender_id") or "").strip()
        chat_type = str(ev.get("chat_type") or "p2p").strip().lower()
        if not msg_id or not sender_id:
            self._bump("ignored")
            return {"handled": False, "reason": "missing_ids"}
        if sender_id not in self._allowed:
            self._bump("ignored")
            return {"handled": False, "reason": "sender_not_allowed"}
        if chat_type != "p2p" and not self.allow_groups:
            mentions = ev.get("mentions") or []
            if not mentions:
                self._bump("ignored")
                return {"handled": False, "reason": "group_no_mention"}
        if not self._remember_seen(msg_id):
            self._bump("ignored")
            return {"handled": False, "reason": "duplicate"}

        raw_text = str(ev.get("content") or "").strip()
        text = _MENTION_RE.sub("", raw_text).strip()
        if not text:
            self._bump("ignored")
            return {"handled": False, "reason": "empty_content"}

        # Skip already-persisted messages after server restart (SQLite idempotency)
        cmid = f"feishu:{msg_id}"
        try:
            existing = self.agent.store.find_message_by_client_id(cmid)
            if existing:
                return {"handled": False, "reason": "already_processed"}
        except Exception:  # noqa: BLE001
            pass

        if text.startswith("/"):
            cmd_out = self.agent.handle_command(text, conversation_id=self.conversation_id)
            reply_text = cmd_out if cmd_out is not None else "不认识的命令，发 /help 看看。"
        else:
            res = self.agent.chat(text, conversation_id=self.conversation_id, client_msg_id=cmid)
            reply_text = _extract_reply_text(res)

        if not reply_text:
            return {"handled": True, "replied": False, "reason": "empty_reply"}
        ok, err = send_feishu_reply(msg_id, reply_text)
        with self._lock:
            if ok:
                self._stats["replied"] += 1
                self._stats["last_message_at"] = time.strftime("%Y-%m-%dT%H:%M:%S")
            else:
                self._stats["errors"] += 1
                self._stats["last_error"] = err
        return {"handled": True, "replied": ok, "error": err}

    def _bump(self, key: str) -> None:
        with self._lock:
            self._stats[key] += 1

    def start(self) -> bool:
        if not self.enabled:
            return False
        cli = find_lark_cli()
        if not cli:
            with self._lock:
                self._stats["last_error"] = "lark-cli not found"
            return False
        if self._thread and self._thread.is_alive():
            return True
        self._stop.clear()
        self._thread = threading.Thread(target=self._loop, name="linze-feishu-bot", daemon=True)
        self._thread.start()
        return True

    def stop(self, timeout: float = 3.0) -> None:
        self._stop.set()
        proc = self._proc
        if proc is not None and proc.poll() is None:
            try:
                proc.terminate()
                proc.wait(timeout=1.5)
            except Exception:  # noqa: BLE001
                try:
                    proc.kill()
                except Exception:  # noqa: BLE001
                    pass
        if self._thread and self._thread.is_alive():
            self._thread.join(timeout=timeout)
        with self._lock:
            self._stats["running"] = False

    def _loop(self) -> None:
        backoff = 2.0
        while not self._stop.is_set():
            if not self._ensure_allowlist():
                with self._lock:
                    self._stats["running"] = False
                    self._stats["last_error"] = "未获取到飞书授权用户 openId（fail-closed）"
                self._stop.wait(15.0)
                continue
            cli = find_lark_cli()
            if not cli:
                self._stop.wait(15.0)
                continue
            try:
                proc = subprocess.Popen(
                    [cli, "event", "consume", "im.message.receive_v1", "--as", "bot"],
                    stdin=subprocess.PIPE,  # keep stdin open so launchd /dev/null EOF doesn't exit consumer
                    stdout=subprocess.PIPE,
                    stderr=subprocess.PIPE,
                    text=True,
                    bufsize=1,
                    env=_cli_env(cli),
                )
                self._proc = proc
                with self._lock:
                    self._stats["running"] = True
                    self._stats["last_error"] = ""
                backoff = 2.0
                assert proc.stdout is not None
                for line in proc.stdout:
                    if self._stop.is_set():
                        break
                    s = line.strip()
                    if not s or not s.startswith("{"):
                        continue
                    try:
                        ev = json.loads(s)
                    except json.JSONDecodeError:
                        continue
                    # Run each reply off the reader loop so event bus never stalls during LLM calls
                    threading.Thread(target=self._safe_handle, args=(ev,), daemon=True).start()
                rc = proc.wait()
                err_txt = ""
                if proc.stderr is not None:
                    try:
                        err_txt = redact_secrets((proc.stderr.read() or "").strip())[:240]
                    except Exception:  # noqa: BLE001
                        pass
                with self._lock:
                    self._stats["running"] = False
                    if not self._stop.is_set() and rc != 0:
                        self._stats["errors"] += 1
                        self._stats["last_error"] = err_txt or f"consumer exit {rc}"
            except Exception as exc:  # noqa: BLE001
                with self._lock:
                    self._stats["running"] = False
                    self._stats["errors"] += 1
                    self._stats["last_error"] = redact_secrets(str(exc))[:240]
            finally:
                self._proc = None
            if not self._stop.is_set():
                self._stop.wait(backoff)
                backoff = min(30.0, backoff * 2.0)

    def _safe_handle(self, ev: dict[str, Any]) -> None:
        try:
            self.handle_event(ev)
        except Exception as exc:  # noqa: BLE001
            with self._lock:
                self._stats["errors"] += 1
                self._stats["last_error"] = redact_secrets(str(exc))[:240]
