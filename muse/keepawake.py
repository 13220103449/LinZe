"""Keep macOS awake while background jobs are running (no-op on other OSes).

Adapted from milind-soni/OpenMausBot v0.1.218 ("Stay awake while bots work").
Holds a `caffeinate -i -w <pid>` assertion while at least one job is active,
and automatically releases it `linger_sec` (default 60s) after the last job ends.
"""
from __future__ import annotations

import os
import shutil
import subprocess
import sys
import threading


class KeepAwakeGuard:
    def __init__(self, *, enabled: bool = True, linger_sec: float = 60.0) -> None:
        self.enabled = bool(enabled)
        self.linger_sec = max(0.0, float(linger_sec))
        self._lock = threading.Lock()
        self._active = 0
        self._proc: subprocess.Popen | None = None
        self._timer: threading.Timer | None = None

    def _supported(self) -> bool:
        return self.enabled and sys.platform == "darwin" and shutil.which("caffeinate") is not None

    def acquire(self) -> None:
        if not self._supported():
            return
        with self._lock:
            self._active += 1
            if self._timer is not None:
                self._timer.cancel()
                self._timer = None
            if self._proc is None or self._proc.poll() is not None:
                try:
                    self._proc = subprocess.Popen(
                        ["caffeinate", "-i", "-w", str(os.getpid())],
                        stdout=subprocess.DEVNULL,
                        stderr=subprocess.DEVNULL,
                    )
                except OSError:
                    self._proc = None

    def release(self) -> None:
        with self._lock:
            if self._active > 0:
                self._active -= 1
            if self._active > 0 or self._proc is None:
                return
            if self.linger_sec <= 0:
                self._stop_locked()
                return
            if self._timer is not None:
                self._timer.cancel()
            self._timer = threading.Timer(self.linger_sec, self._delayed_stop)
            self._timer.daemon = True
            self._timer.start()

    def _delayed_stop(self) -> None:
        with self._lock:
            self._timer = None
            if self._active == 0:
                self._stop_locked()

    def _stop_locked(self) -> None:
        proc = self._proc
        self._proc = None
        if proc is not None and proc.poll() is None:
            try:
                proc.terminate()
                proc.wait(timeout=1.5)
            except Exception:  # noqa: BLE001
                try:
                    proc.kill()
                except Exception:  # noqa: BLE001
                    pass

    def stop(self) -> None:
        with self._lock:
            if self._timer is not None:
                self._timer.cancel()
                self._timer = None
            self._active = 0
            self._stop_locked()

    def is_holding(self) -> bool:
        with self._lock:
            return self._proc is not None and self._proc.poll() is None
