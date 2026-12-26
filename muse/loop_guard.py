"""Single-turn LLM reply/reasoning repetition loop guard.

Ported from MiniMax-AI/minimax-code `packages/agent-core/src/pi-turn-runner/llm-reply-loop-guard.ts`
(MIT License, pure Python stdlib).

Splits streaming or completed text into line/sentence units (supporting Chinese
punctuation `。！？` and emoji). Trips when:
  1. Of the last LOOP_WINDOW (256) counted units, at most LOOP_DISTINCT (16)
     are distinct (ignoring code braces, rules, pure numbers/hex), OR
  2. A break-less run-on chunk reaches UNIT_MOST (4096) chars RUN_ON_UNITS (3)
     times in a row containing at most RUN_ON_DISTINCT (8) repeated words/emoji,
     or repeating marks alone (`>>>>`, `⇒⇒⇒`).
"""
from __future__ import annotations

import json
import re
from dataclasses import dataclass

LOOP_WINDOW = 256
LOOP_DISTINCT = 16
UNIT_MOST = 4096
UNIT_KEPT = 256
RUN_ON_UNITS = 3
RUN_ON_DISTINCT = 8

_UNIT_TAIL_RE = re.compile(r"[.!?。！？,，;；:：…\s]+$")
# Approximate emoji/pictograph Unicode blocks using stdlib `re`
_PICTOGRAPH_RE = re.compile(
    "["
    "\U0001F300-\U0001FAFF"
    "\U00002600-\U000027BF"
    "\U0001F000-\U0001F02F"
    "\U0001F0A0-\U0001F0FF"
    "]"
)
_TOKEN_RE = re.compile(
    r"[^\W\d_][\w]*|\d+|["
    "\U0001F300-\U0001FAFF"
    "\U00002600-\U000027BF"
    "]",
    re.UNICODE,
)


def _has_word(s: str) -> bool:
    letters = False
    digits = False
    for ch in s + " ":
        if ch.isalnum() or ch == "_":
            if ch.isalpha():
                letters = True
            elif ch.isdigit():
                digits = True
            continue
        if letters and not digits:
            return True
        letters = False
        digits = False
    return False


def _has_word_or_emoji(s: str) -> bool:
    return _has_word(s) or bool(_PICTOGRAPH_RE.search(s))


def _unit_key(raw: str) -> str | None:
    s = _UNIT_TAIL_RE.sub("", raw.strip())
    if not _has_word_or_emoji(s):
        return None
    low = s.lower()
    return low[:UNIT_KEPT] if len(low) > UNIT_KEPT else low


def run_on_words(s: str) -> list[str] | None:
    """Detect break-less runs of repeated words, emoji, or identical mark sequences."""
    worded = _has_word_or_emoji(s)
    has_alnum = any(c.isalnum() for c in s)
    if not worded and (has_alnum or not s.strip()):
        return None
    # Exact short period repetition (e.g. `>>>>`, `⇒⇒⇒`, `mcpmcp...`)
    length = len(s)
    max_p = min(64, length // 4)
    for p in range(1, max_p + 1):
        i = p
        while i < length and s[i] == s[i - p]:
            i += 1
        if i == length:
            return [s[: min(3 * p, length)].strip()]
    if not worded:
        return None
    counts: dict[str, int] = {}
    words = 0
    for m in _TOKEN_RE.finditer(s.lower()):
        w = m.group(0)
        words += 1
        counts[w] = counts.get(w, 0) + 1
        if len(counts) > RUN_ON_DISTINCT:
            return None
    if words * 32 < length:
        return None
    return [w for w, _ in sorted(counts.items(), key=lambda kv: -kv[1])]


@dataclass(frozen=True)
class LoopTrip:
    reasoning: bool
    units: tuple[str, ...]
    window: int
    run_on: bool


def loop_trip_message(trip: LoopTrip) -> str:
    what = "思考过程" if trip.reasoning else "回复正文"
    quoted = " ".join(json.dumps(u, ensure_ascii=False) for u in trip.units[:6])
    if len(trip.units) > 6:
        quoted += " …"
    if trip.run_on:
        return (
            f"回复已熔断：模型的{what}陷入连续复读（最近 {trip.window} 字反复出现 {quoted}），"
            "继续生成只会耗尽输出上限。请重试或换一个模型。"
        )
    return (
        f"回复已熔断：模型的{what}陷入死循环（最近 {trip.window} 个句/行只包含 "
        f"{len(trip.units)} 种重复内容：{quoted}）。请重试或换一个模型。"
    )


class _UnitRun:
    def __init__(self) -> None:
        self._cur = ""
        self._stop = False
        self._lettered = False
        self._ring: list[str] = [""] * LOOP_WINDOW
        self._n = 0
        self._counts: dict[str, list] = {}  # key -> [count, display_text, first_at]
        self._run_on = 0

    def add(self, text: str) -> LoopTrip | None:
        for c in text:
            if c == "\n" or (self._stop and c.isspace()):
                trip = self._end()
                if trip:
                    return trip
                continue
            self._cur += c
            if c in ".!?":
                self._stop = self._lettered
            elif c in "。！？":
                trip = self._end()
                if trip:
                    return trip
                continue
            else:
                self._stop = False
                if c.isalpha():
                    self._lettered = True
            if len(self._cur) >= UNIT_MOST:
                words = run_on_words(self._cur)
                if words:
                    self._run_on += 1
                    if self._run_on >= RUN_ON_UNITS:
                        return LoopTrip(False, tuple(words), self._run_on * UNIT_MOST, True)
                else:
                    self._run_on = 0
                trip = self._end()
                if trip:
                    return trip
        return None

    def _end(self) -> LoopTrip | None:
        raw = self._cur
        if len(raw) < UNIT_MOST:
            if len(raw) < UNIT_MOST // 8 or not run_on_words(raw):
                self._run_on = 0
        self._cur = ""
        self._stop = False
        self._lettered = False
        key = _unit_key(raw)
        if key is None:
            return None
        slot = self._n % LOOP_WINDOW
        if self._n >= LOOP_WINDOW:
            old = self._ring[slot]
            ent = self._counts.get(old)
            if ent is not None:
                ent[0] -= 1
                if ent[0] <= 0:
                    del self._counts[old]
        self._ring[slot] = key
        ent = self._counts.get(key)
        if ent is None:
            trimmed = raw.strip()
            disp = (trimmed[:40] + "…") if len(trimmed) > 40 else trimmed
            ent = [0, disp, self._n]
            self._counts[key] = ent
        ent[0] += 1
        self._n += 1
        if self._n < LOOP_WINDOW or len(self._counts) > LOOP_DISTINCT:
            return None
        ordered = sorted(self._counts.values(), key=lambda e: (-e[0], e[2]))
        return LoopTrip(False, tuple(e[1] for e in ordered), LOOP_WINDOW, False)


class LLMReplyLoopGuard:
    """One guard per physical LLM attempt; tracks reasoning and text channels independently."""

    def __init__(self) -> None:
        self._think = _UnitRun()
        self._text = _UnitRun()
        self.spoke = False

    def feed_thinking(self, delta: str) -> LoopTrip | None:
        if not delta:
            return None
        trip = self._think.add(delta)
        return LoopTrip(True, trip.units, trip.window, trip.run_on) if trip else None

    def feed_text(self, delta: str) -> LoopTrip | None:
        if not delta:
            return None
        if delta.strip():
            self.spoke = True
        return self._text.add(delta)


def check_reply_loop(content: str, reasoning: str = "") -> LoopTrip | None:
    """Convenience checker for non-streaming LLM responses (checks reasoning + text)."""
    guard = LLMReplyLoopGuard()
    if reasoning:
        trip = guard.feed_thinking(reasoning)
        if trip:
            return trip
    if content:
        # Check inline <think>...</think> blocks separately if present
        m = re.search(r"<think>(.*?)(?:</think>|$)", content, re.S)
        if m:
            trip = guard.feed_thinking(m.group(1))
            if trip:
                return trip
            body = content[: m.start()] + content[m.end() :]
        else:
            body = content
        trip = guard.feed_text(body)
        if trip:
            return trip
    return None
