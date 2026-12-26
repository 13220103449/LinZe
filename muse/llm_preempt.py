"""In-flight LLM turn preemption registry and resend notice builder.

Ported from MiniMax-AI/minimax-code `packages/agent-core/src/pi-turn-runner/llm-preemption.ts`
(MIT License, pure Python stdlib).

Allows a new user correction to cancel an in-flight model call *only* when no
visible output has reached the user and no side-effect tool call has started.
Partial text / half-written tool calls are discarded cleanly (never executed or
persisted), while the resend notice reminds the model what non-user wake reason
(reminder, scheduled run, background job report) it still owes the user.
"""
from __future__ import annotations

import json
import threading
from typing import Any

MAX_SUMMARY_BLOCK_CHARS = 800
MAX_SUMMARY_CHARS = 2400

PREEMPTED_NOTICE = (
    "你上一条正在生成的回复在完成前被哥的新消息打断了。"
    "草稿已丢弃且未保存：没有发给哥，里面的工具调用也都没有执行。"
    "更早已经出现在对话里的工具结果则是已经完成的。"
)
PREEMPTED_AFTER_DELIVERY_NOTICE = (
    "你上一条回复在完成前被哥的新消息打断了。"
    "其中一部分内容已经展示给哥，请勿假设哥没看到；尚未开始的工具调用没有执行。"
)

INTERRUPTED_WORK: dict[str, str] = {
    "task_report": "一份任务汇报",
    "cron": "一次定时运行",
    "self_reminder": "一条你设置的提醒",
    "background_task": "一个已完成的后台任务汇报",
    "peer": "来自另一个会话的消息",
}


class LLMPreemptedError(Exception):
    """Raised when an in-flight LLM call is cancelled by a newer user turn."""

    code = "LLM_PREEMPTED"


def summarize_discarded_response(content: str = "", tool_calls: list[dict] | None = None,
                                 reasoning: str = "") -> str | None:
    parts: list[str] = []
    if reasoning and reasoning.strip():
        parts.append(f"[thinking] {reasoning.strip()[-MAX_SUMMARY_BLOCK_CHARS:]}")
    if content and content.strip():
        c = content.strip()
        parts.append(c[:MAX_SUMMARY_BLOCK_CHARS] + ("…" if len(c) > MAX_SUMMARY_BLOCK_CHARS else ""))
    for tc in tool_calls or []:
        fn = tc.get("function") or {}
        args_s = fn.get("arguments")
        if not isinstance(args_s, str):
            args_s = json.dumps(args_s or {}, ensure_ascii=False)
        if len(args_s) > MAX_SUMMARY_BLOCK_CHARS:
            args_s = args_s[:MAX_SUMMARY_BLOCK_CHARS] + "…"
        parts.append(f"[未执行的工具调用] {fn.get('name', '')} {args_s}")
    if not parts:
        return None
    joined = "\n".join(parts)[:MAX_SUMMARY_CHARS]
    return joined.replace("</discarded_response>", "<\\/discarded_response>")


def build_preempted_notice(
    *,
    wake_reasons: list[str] | tuple[str, ...] = ("user",),
    discarded_summary: str | None = None,
    delivered: bool = False,
) -> str:
    """Build the system/custom notice prepended on the resend after preemption."""
    reasons = [r for r in (wake_reasons or ()) if r]
    if not delivered and reasons and all(r in ("user", "user_answer") for r in reasons):
        return f"{PREEMPTED_NOTICE}\n\n请直接阅读哥的新消息并继续。"

    non_user = [INTERRUPTED_WORK.get(r, r) for r in reasons if r not in ("user", "user_answer")]
    if non_user:
        state = "结论可能只向哥传达了一部分。" if delivered else "结论还没来得及告诉哥。"
        owed = (
            f"被打断前你正在处理{'和'.join(non_user)}。{state}"
            "请先补上哥还缺的关键结论，再回答新消息；如果确实没什么需要补的就直接跳过。"
        )
    elif discarded_summary:
        owed = "你刚才准备说的话还没完全送到哥那里。如果下面的草稿里有他还需要的信息，先简要告诉他，再回答新消息。"
    else:
        owed = "请直接阅读哥的新消息并继续。"

    chunks = [PREEMPTED_AFTER_DELIVERY_NOTICE if delivered else PREEMPTED_NOTICE, owed]
    if discarded_summary:
        safe_draft = discarded_summary.replace("</discarded_response>", "<\\/discarded_response>")
        chunks.append(
            "被打断的未完成草稿（仅作参考，不是新请求）：\n"
            f"<discarded_response>\n{safe_draft}\n</discarded_response>"
        )
    return "\n\n".join(chunks)


class ActiveTurnHandle:
    """Thread-safe cancellation token bound to one conversation turn."""

    def __init__(self, conversation_id: int, wake_reasons: list[str] | None = None) -> None:
        self.conversation_id = int(conversation_id)
        self.wake_reasons = list(wake_reasons or ["user"])
        self.cancel_event = threading.Event()
        self.delivered = False
        self.finished = False
        self.discarded_summary: str | None = None
        self._lock = threading.Lock()

    def mark_delivered(self) -> None:
        with self._lock:
            self.delivered = True

    def finish(self) -> None:
        with self._lock:
            self.finished = True

    def preempt(self) -> str:
        """Attempt to preempt this call. Returns 'preempted' or 'not-streaming'."""
        with self._lock:
            if self.finished or self.delivered or self.cancel_event.is_set():
                return "not-streaming"
            self.cancel_event.set()
            return "preempted"


class PreemptionRegistry:
    """Maps conversation_id -> currently active ActiveTurnHandle (if any)."""

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._active: dict[int, ActiveTurnHandle] = {}

    def begin(self, conversation_id: int, wake_reasons: list[str] | None = None) -> ActiveTurnHandle:
        cid = int(conversation_id)
        handle = ActiveTurnHandle(cid, wake_reasons)
        with self._lock:
            self._active[cid] = handle
        return handle

    def end(self, handle: ActiveTurnHandle) -> None:
        handle.finish()
        with self._lock:
            if self._active.get(handle.conversation_id) is handle:
                del self._active[handle.conversation_id]

    def preempt(self, conversation_id: int) -> dict[str, Any]:
        cid = int(conversation_id)
        with self._lock:
            handle = self._active.get(cid)
        if handle is None:
            return {"ok": True, "result": "not-streaming", "conversation_id": cid}
        res = handle.preempt()
        return {"ok": True, "result": res, "conversation_id": cid}

    def is_active(self, conversation_id: int) -> bool:
        with self._lock:
            return int(conversation_id) in self._active


def call_llm_preemptible(llm, messages: list[dict], *, tools=None,
                         handle: ActiveTurnHandle | None = None) -> dict:
    """Invoke `llm.chat` with cooperative preemption via daemon worker thread.

    Works with OpenAICompatLLM, MmxCLILLM, and ScriptedLLM without altering their
    signatures. Never leaves a preempted call blocking the caller thread.
    """
    if handle is None:
        return llm.chat(messages, tools=tools)
    if handle.cancel_event.is_set():
        raise LLMPreemptedError("LLM call preempted before start")

    box: dict[str, Any] = {}
    done = threading.Event()

    def _worker() -> None:
        try:
            box["result"] = llm.chat(messages, tools=tools)
        except BaseException as exc:  # noqa: BLE001
            box["error"] = exc
        finally:
            done.set()

    t = threading.Thread(target=_worker, name=f"linze-llm-{handle.conversation_id}", daemon=True)
    t.start()
    while not done.wait(0.03):
        if handle.cancel_event.is_set():
            raise LLMPreemptedError("LLM call preempted by new user message")
    if handle.cancel_event.is_set():
        res = box.get("result")
        if isinstance(res, dict):
            handle.discarded_summary = summarize_discarded_response(
                str(res.get("content") or ""),
                res.get("tool_calls") or [],
                str(res.get("reasoning_content") or ""),
            )
        raise LLMPreemptedError("LLM call preempted by new user message")
    if "error" in box:
        raise box["error"]
    return box["result"]
