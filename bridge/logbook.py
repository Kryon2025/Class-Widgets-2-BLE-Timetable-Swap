# -*- coding: utf-8 -*-
"""蓝牙换课 · 本地插件日志簿。

- 由用户在插件设置中决定是否写入日志（默认开启）；
- 每条日志带完整时间戳，写入插件目录 logs/cw2watch.log；
- 超过保留天数的旧日志自动清理（默认 7 天，可选 1/3/7/14/30 天）；
- 清理在写入、启动和状态轮询时节流执行，即使关闭记录也会清理已有旧日志。
"""
from __future__ import annotations

import re
import threading
import time
from datetime import datetime, timedelta
from pathlib import Path
from typing import Optional

ALLOWED_RETENTION_DAYS = (1, 3, 7, 14, 30)
DEFAULT_RETENTION_DAYS = 7
_TS_RE = re.compile(r"^\[(\d{4}-\d{2}-\d{2} \d{2}:\d{2}:\d{2})\]")
_CLEANUP_INTERVAL_SECONDS = 60.0


def normalize_retention_days(value: object) -> int:
    try:
        days = int(value)
    except (TypeError, ValueError):
        return DEFAULT_RETENTION_DAYS
    return days if days in ALLOWED_RETENTION_DAYS else DEFAULT_RETENTION_DAYS


class LogBook:
    def __init__(self, directory: Path | str, enabled: bool = True, retention_days: int = DEFAULT_RETENTION_DAYS) -> None:
        self.directory = Path(directory)
        self.path = self.directory / "cw2watch.log"
        self.enabled = bool(enabled)
        self.retention_days = normalize_retention_days(retention_days)
        self._lock = threading.RLock()
        self._last_cleanup = 0.0
        self.cleanup()

    def configure(self, enabled: Optional[bool] = None, retention_days: Optional[int] = None) -> None:
        with self._lock:
            if enabled is not None:
                self.enabled = bool(enabled)
            if retention_days is not None:
                self.retention_days = normalize_retention_days(retention_days)
            self._last_cleanup = 0.0
            self._cleanup_locked()

    def append(self, text: str) -> bool:
        """记录一行日志；关闭记录时不落盘并返回 False。"""
        with self._lock:
            if not self.enabled:
                return False
            self._maybe_cleanup_locked()
            try:
                self.directory.mkdir(parents=True, exist_ok=True)
                line = str(text)
                if not _TS_RE.match(line):
                    line = f"[{datetime.now().strftime('%Y-%m-%d %H:%M:%S')}] {line}"
                with self.path.open("a", encoding="utf-8", newline="\n") as f:
                    f.write(line + "\n")
                return True
            except OSError:
                return False

    def cleanup(self, now: Optional[datetime] = None) -> int:
        """删除超过保留天数的日志行，返回删除行数。"""
        with self._lock:
            self._last_cleanup = time.monotonic()
            return self._cleanup_locked(now)

    def _maybe_cleanup_locked(self, now: Optional[datetime] = None) -> int:
        if time.monotonic() - self._last_cleanup < _CLEANUP_INTERVAL_SECONDS:
            return 0
        self._last_cleanup = time.monotonic()
        return self._cleanup_locked(now)

    def _cleanup_locked(self, now: Optional[datetime] = None) -> int:
        if not self.path.exists():
            return 0
        cutoff = (now or datetime.now()) - timedelta(days=self.retention_days)
        try:
            lines = self.path.read_text(encoding="utf-8", errors="replace").splitlines()
        except OSError:
            return 0
        kept = []
        removed = 0
        for line in lines:
            match = _TS_RE.match(line)
            if match:
                try:
                    ts = datetime.strptime(match.group(1), "%Y-%m-%d %H:%M:%S")
                except ValueError:
                    ts = None
                if ts is not None and ts < cutoff:
                    removed += 1
                    continue
            kept.append(line)
        if removed:
            try:
                self.path.write_text("\n".join(kept) + ("\n" if kept else ""), encoding="utf-8", newline="\n")
            except OSError:
                pass
        return removed

    def tail(self, limit: int = 60) -> list[str]:
        with self._lock:
            self._maybe_cleanup_locked()
            if not self.path.exists():
                return []
            try:
                lines = self.path.read_text(encoding="utf-8", errors="replace").splitlines()
            except OSError:
                return []
            return lines[-max(1, int(limit)):]

    def maintain(self) -> None:
        """状态轮询时调用：节流地清理过期日志，不新增记录。"""
        with self._lock:
            self._maybe_cleanup_locked()

    def clear(self) -> bool:
        with self._lock:
            try:
                if self.path.exists():
                    self.path.unlink()
                return True
            except OSError:
                return False
