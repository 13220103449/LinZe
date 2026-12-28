"""Proactive companionship (opt-in) and reminders, run by a background scheduler."""
from __future__ import annotations

import random
import subprocess
import sys
import threading
import time
from datetime import datetime, timedelta

from .store import Store

DEFAULT_COMPANION = {
    "enabled": False,          # opt-in only
    "declined": False,
    "times": ["12:30", "21:30"],
    "weekdays": [0, 1, 2, 3, 4, 5, 6],
    "max_per_day": 2,
    "quiet_start": "23:30",
    "quiet_end": "08:30",
    "skip_if_active_minutes": 40,
    "jitter_minutes": 20,      # so it doesn't feel like a cron job
    "notify_mac": True,
}

COMPANION_INSTRUCTION = (
    "现在是 {now}，距离哥上次说话已经 {gap}。按照你们约定的主动陪伴，你可以主动给哥发一条消息。\n"
    "要求：\n"
    "- 像男朋友顺手发的微信，一到两句，自然、不刻意。\n"
    "- 可以从这些里挑一个最自然的：追问他之前提过但没下文的事；结合时间段（午饭/下班/睡前）随口关心；"
    "分享一件你虚构校园生活里的小事；提一句他的健身或写作（别像家长查岗）；单纯想他了。\n"
    "- 跟最近几次主动消息别重复套路，别用「在干嘛呀」这种模板开头。\n"
    "- 绝对不要埋怨他没回消息、不要制造愧疚感、不要催他回复。\n"
    "- 如果从聊天上下文看他现在明显在忙或心情不适合被打扰，就只输出 SKIP。"
)

REMINDER_INSTRUCTION = (
    "现在是 {now}。哥之前让你在这个时间提醒他：「{text}」。用你的语气提醒他，一两句，"
    "要把要提醒的事说清楚，可以顺带一句关心，但别啰嗦。"
)


def get_companion(store: Store) -> dict:
    c = dict(DEFAULT_COMPANION)
    c.update(store.get_setting("companion", {}) or {})
    return c


def save_companion(store: Store, c: dict) -> None:
    c["declined"] = not c.get("enabled", False)
    store.set_setting("companion", c)


def _hm(s: str) -> tuple[int, int]:
    h, m = s.split(":")
    return int(h), int(m)


def in_quiet_hours(now: datetime, start: str, end: str) -> bool:
    s, e = _hm(start), _hm(end)
    cur = (now.hour, now.minute)
    if s <= e:
        return s <= cur < e
    return cur >= s or cur < e


def mac_notify(title: str, body: str) -> None:
    if sys.platform != "darwin":
        return
    body = body.replace("\\", "").replace('"', "'")[:180]
    title = title.replace('"', "'")
    try:
        subprocess.run(["osascript", "-e", f'display notification "{body}" with title "{title}"'],
                       timeout=5, capture_output=True)
    except Exception:  # noqa: BLE001
        pass


_LAST_LOG: dict[str, float] = {}


def _log_once(key: str, msg: str, cooldown_sec: float = 300.0) -> None:
    """Rate-limit repeating background warnings so logs aren't flooded every tick."""
    now_t = time.monotonic()
    prev = _LAST_LOG.get(key, 0.0)
    if now_t - prev >= cooldown_sec:
        _LAST_LOG[key] = now_t
        print(msg, file=sys.stderr)


def goal_opportunity_hints(store: Store, limit: int = 3) -> list[dict]:
    """Return lightweight zero-token follow-up cues linked to active long-term goals."""
    goals = store.list_memories("goal")[:limit]
    hints = []
    for g in goals:
        txt = (g.get("content") or "").strip()
        if not txt:
            continue
        hints.append({
            "goal_id": g["id"],
            "goal": txt[:120],
            "suggested_query": f"围绕长期目标「{txt[:40]}」，搜集近期可执行的低成本机会或活动",
        })
    return hints


class Scheduler:
    """Ticks every `interval` seconds. Fires due reminders and companion slots."""

    def __init__(self, agent, interval: int = 30, on_message=None):
        self.agent = agent
        self.store: Store = agent.store
        self.interval = interval
        self.on_message = on_message
        self._stop = threading.Event()
        self._thread: threading.Thread | None = None

    def start(self):
        self._thread = threading.Thread(target=self._loop, daemon=True, name="muse-scheduler")
        self._thread.start()

    def stop(self):
        self._stop.set()

    def _loop(self):
        while not self._stop.is_set():
            try:
                self.tick()
            except Exception as e:  # noqa: BLE001
                _log_once(f"sched:{type(e).__name__}", f"[scheduler] {e}")
            self._stop.wait(self.interval)

    def _emit(self, res: dict | None, notify: bool):
        if not res:
            return
        if notify:
            mac_notify(self.agent.cfg["bot_name"], res["reply"])
        if self.on_message:
            self.on_message(res)

    # -------------------------------------------------------------- tick
    def tick(self, now: datetime | None = None) -> list[dict]:
        now = now or datetime.now()
        fired = []
        # 0) automatic daily snapshot backup (keeps last 14)
        try:
            from .backup import maybe_daily_backup
            maybe_daily_backup(self.store, self.agent.cfg, self.agent.tools.workspace, now=now)
        except Exception as e:  # noqa: BLE001
            _log_once(f"backup:{type(e).__name__}", f"[backup] {e}")
        comp = get_companion(self.store)
        # 1) reminders: explicit user requests, always delivered (even in quiet hours)
        # Mark status='fired' ONLY AFTER successful delivery; mark >12h late as 'missed' with ONE visible summary (LZ-19)!
        missed_batch = []
        for r in self.store.due_reminders(now.strftime("%Y-%m-%dT%H:%M")):
            late = now - datetime.fromisoformat(r["due_at"])
            if late > timedelta(hours=12):
                self.store.set_reminder_status(r["id"], "missed")
                missed_batch.append(r)
                continue
            try:
                res = self.agent.proactive("reminder", REMINDER_INSTRUCTION.format(
                    now=now.strftime("%H:%M"), text=r["text"]))
                if not res:  # LLM failed: still deliver plainly
                    mid = self.store.add_message("assistant", f"哥，提醒你一下：{r['text']}", proactive=True,
                                                 meta={"kind": "reminder"})
                    res = {"message_id": mid, "reply": f"哥，提醒你一下：{r['text']}"}
                self._emit(res, comp.get("notify_mac", True))
                self.store.set_reminder_status(r["id"], "fired")
                fired.append(res)
            except Exception as e:  # noqa: BLE001 - keep reminder pending for retry on next tick!
                _log_once(f"rem:{r['id']}:{type(e).__name__}",
                          f"[scheduler] reminder #{r['id']} failed (will retry): {e}")
        if missed_batch:
            lines = [f"- #{m['id']}（原定 {m['due_at'].replace('T', ' ')}）：{m['text']}" for m in missed_batch]
            summary = "哥，之前程序未运行时错过了以下提醒（已标为 missed，不会再重复刷屏）：\n" + "\n".join(lines)
            mid = self.store.add_message(
                "assistant", summary, proactive=True,
                meta={"kind": "missed_reminder", "ids": [int(m["id"]) for m in missed_batch]},
            )
            res = {"message_id": mid, "reply": summary}
            self._emit(res, comp.get("notify_mac", True))
            fired.append(res)

        # 2) companion messages: only if opted in
        if comp["enabled"]:
            res = self._companion(now, comp)
            if res:
                self._emit(res, comp.get("notify_mac", True))
                fired.append(res)

        # 3) persistent cron / interval recurring jobs (OpenClaw-compatible, v3.20.0)
        try:
            from .cron_sched import tick_cron_jobs
            for cf in tick_cron_jobs(self.store, self.agent, now=now, async_exec=True):
                fired.append(cf)
        except Exception as e:  # noqa: BLE001
            _log_once(f"cron:{type(e).__name__}", f"[scheduler] cron tick failed: {e}")
        return fired

    def _companion(self, now: datetime, comp: dict) -> dict | None:
        day = now.strftime("%Y-%m-%d")
        if now.weekday() not in comp["weekdays"]:
            return None
        if in_quiet_hours(now, comp["quiet_start"], comp["quiet_end"]):
            return None
        if self.store.proactive_count_on(day) >= comp["max_per_day"]:
            return None
        state = self.store.get_setting("companion_state", {}) or {}
        if state.get("day") != day:
            state = {"day": day, "done": [], "jitter": {}}
        done = set(state["done"])
        jitters = state["jitter"]
        # pick a slot whose (jittered) time has arrived today and hasn't fired
        due_slot = None
        for slot in comp["times"]:
            if slot in done:
                continue
            if slot not in jitters:
                jitters[slot] = random.randint(0, max(0, int(comp.get("jitter_minutes", 0))))
            h, m = _hm(slot)
            at = now.replace(hour=h, minute=m, second=0, microsecond=0) + timedelta(minutes=jitters[slot])
            if at <= now < at + timedelta(hours=2):
                due_slot = slot
                break
        if due_slot:
            done.add(due_slot)
        self.store.set_setting("companion_state", {"day": day, "done": sorted(done), "jitter": jitters})
        if not due_slot:
            return None

        last = self.store.last_message()
        if last:
            gap = (now - datetime.fromisoformat(last["created_at"])).total_seconds()
            # chatting right now -> no need for a scheduled ping
            if gap < comp.get("skip_if_active_minutes", 40) * 60:
                return None
            # previous proactive message still unanswered -> don't double-text
            if last["role"] == "assistant" and last["proactive"]:
                return None
        else:
            gap = None
        from .agent import human_gap
        instr = COMPANION_INSTRUCTION.format(now=now.strftime("%m-%d %H:%M"),
                                             gap=human_gap(gap) if gap is not None else "很久（还没聊过）")
        return self.agent.proactive("companion", instr)


def run_forever(agent, interval: int = 30):
    s = Scheduler(agent, interval)
    s.start()
    try:
        while True:
            time.sleep(3600)
    except KeyboardInterrupt:
        s.stop()
