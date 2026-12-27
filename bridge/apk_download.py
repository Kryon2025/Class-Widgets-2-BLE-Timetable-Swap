# -*- coding: utf-8 -*-
"""换课遥控端 APK 下载器（纯标准库，不依赖 Qt / 宿主）。

插件本身不再内置手机端 / 手表端的安装包（避免 .cwplugin 过大）。
设置页的「下载遥控端应用」通过这里下载：
  * 优先走中国镜像站（gh-proxy.com、ghproxy.net）；
  * 镜像失败时自动回退到 GitHub 直连；
  * 下完校验确实是 APK（zip 里有 AndroidManifest.xml 与 classes.dex），
    镜像返回错误页 / 限流页时会继续尝试下一个源。
下载在后台线程进行，状态通过 snapshot() 给 QML 轮询。
"""
from __future__ import annotations

import copy
import os
import threading
import urllib.request
import zipfile
from pathlib import Path
from typing import Callable, Optional

PLUGIN_REPO_URL = "https://github.com/Kryon2025/Class-Widgets-2-BLE-Timetable-Swap"
PHONE_REPO_URL = "https://github.com/Kryon2025/Class-Widgets-2-Phone-Swap-Remote"
WATCH_REPO_URL = "https://github.com/Kryon2025/Class-Widgets-2-Watch-Swap-Remote"

# 两个遥控端 APK 的下载信息。raw 是 GitHub 原始文件地址，github_raw 是网页版 raw 跳转地址。
APK_SPECS = {
    "phone": {
        "label": "手机端",
        "app": "CW2Phone",
        "filename": "CW2Phone.apk",
        "raw": "https://raw.githubusercontent.com/Kryon2025/Class-Widgets-2-Phone-Swap-Remote/main/CW2Phone.apk",
        "github_raw": "https://github.com/Kryon2025/Class-Widgets-2-Phone-Swap-Remote/raw/main/CW2Phone.apk",
        "repo": PHONE_REPO_URL,
    },
    "watch": {
        "label": "手表端",
        "app": "CW2Watch",
        "filename": "CW2Watch.apk",
        "raw": "https://raw.githubusercontent.com/Kryon2025/Class-Widgets-2-Watch-Swap-Remote/main/CW2Watch.apk",
        "github_raw": "https://github.com/Kryon2025/Class-Widgets-2-Watch-Swap-Remote/raw/main/CW2Watch.apk",
        "repo": WATCH_REPO_URL,
    },
}

# 中国镜像站：把完整 GitHub 原始地址接在前缀后面。按顺序尝试，失败自动换下一个。
MIRROR_PREFIXES = (
    ("gh-proxy.com", "https://gh-proxy.com/"),
    ("ghproxy.net", "https://ghproxy.net/"),
)

USER_AGENT = "CW2Watch-Plugin/0.1.0 (+https://github.com/Kryon2025/Class-Widgets-2-BLE-Timetable-Swap)"
MIN_APK_BYTES = 100 * 1024


def build_candidates(kind: str, use_mirror: bool = True) -> list[tuple[str, str]]:
    """返回 [(来源名称, URL)]，按优先级排列。"""
    spec = APK_SPECS[kind]
    out: list[tuple[str, str]] = []
    if use_mirror:
        for name, prefix in MIRROR_PREFIXES:
            out.append(("中国镜像 " + name, prefix + spec["raw"]))
    out.append(("GitHub 直连", spec["github_raw"]))
    out.append(("GitHub 直连", spec["raw"]))
    return out


def validate_apk(path: Path) -> None:
    """确认下载下来的是有效 APK，否则抛 ValueError。"""
    p = Path(path)
    if not p.is_file():
        raise ValueError("下载文件不存在")
    size = p.stat().st_size
    if size < MIN_APK_BYTES:
        raise ValueError("文件太小（%d 字节），可能不是安装包" % size)
    try:
        with zipfile.ZipFile(p) as zf:
            names = set(zf.namelist())
    except zipfile.BadZipFile as exc:
        raise ValueError("不是有效的 APK（压缩包损坏，可能下到了错误页）") from exc
    if "AndroidManifest.xml" not in names or "classes.dex" not in names:
        raise ValueError("不是有效的 APK（缺少 AndroidManifest.xml 或 classes.dex）")


class ApkDownloadManager:
    """管理手机端 / 手表端两个 APK 的后台下载。线程安全。"""

    def __init__(
        self,
        dest_dir: Path,
        *,
        urlopen: Optional[Callable] = None,
        timeout: float = 30.0,
        chunk_size: int = 64 * 1024,
        candidates: Optional[Callable[[str, bool], list[tuple[str, str]]]] = None,
    ) -> None:
        self.dest_dir = Path(dest_dir)
        self._urlopen = urlopen or urllib.request.urlopen
        self._timeout = timeout
        self._chunk_size = chunk_size
        self._candidates = candidates or build_candidates
        self._lock = threading.Lock()
        self._threads: dict[str, threading.Thread] = {}
        self._states: dict[str, dict] = {}
        for kind, spec in APK_SPECS.items():
            self._states[kind] = {
                "state": "idle",
                "progress": 0,
                "received": 0,
                "total": 0,
                "source": "",
                "message": "尚未下载",
                "path": str(self.dest_dir / spec["filename"]),
                "mirror": True,
            }

    # ── 状态 ──────────────────────────────────────────────
    def snapshot(self) -> dict:
        with self._lock:
            return copy.deepcopy(self._states)

    def _set(self, kind: str, **fields) -> None:
        with self._lock:
            self._states[kind].update(fields)

    def is_busy(self, kind: str) -> bool:
        with self._lock:
            return self._states[kind]["state"] == "downloading"

    # ── 启动 ──────────────────────────────────────────────
    def start(self, kind: str, use_mirror: bool = True) -> bool:
        """开始下载；同一类正在下载时返回 False。"""
        if kind not in APK_SPECS:
            return False
        with self._lock:
            if self._states[kind]["state"] == "downloading":
                return False
            self._states[kind].update({
                "state": "downloading",
                "progress": 0,
                "received": 0,
                "total": 0,
                "source": "",
                "message": "正在连接下载源…",
                "mirror": bool(use_mirror),
                "path": str(self.dest_dir / APK_SPECS[kind]["filename"]),
            })
        t = threading.Thread(target=self._run, args=(kind, bool(use_mirror)), name="cw2-apk-" + kind, daemon=True)
        self._threads[kind] = t
        t.start()
        return True

    def wait(self, kind: str, timeout: Optional[float] = None) -> dict:
        """等待某类下载结束并返回其状态（测试与工具用）。"""
        t = self._threads.get(kind)
        if t is not None:
            t.join(timeout)
        return self.snapshot()[kind]

    # ── 后台线程 ──────────────────────────────────────────
    def _run(self, kind: str, use_mirror: bool) -> None:
        spec = APK_SPECS[kind]
        errors: list[str] = []
        try:
            for label, url in self._candidates(kind, use_mirror):
                self._set(kind, source=label, message="正在从 %s 下载…" % label, received=0, total=0, progress=0)
                try:
                    self._fetch(kind, label, url)
                    return
                except Exception as exc:  # noqa: BLE001
                    errors.append("%s：%s" % (label, _short_error(exc)))
                    continue
            msg = "下载失败"
            if errors:
                msg += "（" + errors[-1] + "）"
            self._set(kind, state="error", progress=0, message=msg)
        except Exception as exc:  # noqa: BLE001
            self._set(kind, state="error", progress=0, message="下载失败：" + _short_error(exc))
        finally:
            # 清理可能残留的半成品
            try:
                tmp = self.dest_dir / (spec["filename"] + ".part")
                if tmp.exists():
                    tmp.unlink()
            except Exception:
                pass

    def _fetch(self, kind: str, label: str, url: str) -> None:
        spec = APK_SPECS[kind]
        self.dest_dir.mkdir(parents=True, exist_ok=True)
        final = self.dest_dir / spec["filename"]
        tmp = self.dest_dir / (spec["filename"] + ".part")
        if tmp.exists():
            tmp.unlink()
        req = urllib.request.Request(url, headers={
            "User-Agent": USER_AGENT,
            "Accept": "application/octet-stream,*/*",
        })
        try:
            with self._urlopen(req, timeout=self._timeout) as resp:
                status = getattr(resp, "status", None)
                if status is None:
                    status = resp.getcode()
                if status not in (200, 206):
                    raise ValueError("HTTP %s" % status)
                headers = getattr(resp, "headers", None)
                try:
                    total = int(headers.get("Content-Length") or 0) if headers is not None else 0
                except Exception:
                    total = 0
                if total < 0:
                    total = 0
                received = 0
                self._set(kind, total=total, received=0, progress=0)
                with open(tmp, "wb") as fh:
                    while True:
                        chunk = resp.read(self._chunk_size)
                        if not chunk:
                            break
                        fh.write(chunk)
                        received += len(chunk)
                        if total > 0:
                            progress = min(99, int(received * 100 / total))
                        else:
                            progress = -1
                        self._set(kind, received=received, progress=progress)
            validate_apk(tmp)
            os.replace(tmp, final)
            size_mb = final.stat().st_size / (1024 * 1024)
            self._set(
                kind,
                state="done",
                progress=100,
                received=final.stat().st_size,
                total=final.stat().st_size,
                source=label,
                path=str(final),
                message="已下载 %s（%.1f MB，来源：%s）" % (spec["filename"], size_mb, label),
            )
        except Exception:
            try:
                if tmp.exists():
                    tmp.unlink()
            except Exception:
                pass
            raise


def _short_error(exc: BaseException) -> str:
    text = str(exc) or exc.__class__.__name__
    text = " ".join(text.split())
    return text if len(text) <= 120 else text[:117] + "…"
