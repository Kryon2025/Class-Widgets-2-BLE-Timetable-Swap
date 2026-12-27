# -*- coding: utf-8 -*-
"""bridge/apk_download.py 的单元测试：镜像优先、失败回退、APK 校验、并发保护。"""
from __future__ import annotations

import io
import sys
import tempfile
import threading
import time
import unittest
import urllib.error
import zipfile
from pathlib import Path

HERE = Path(__file__).resolve().parent
PLUGIN_DIR = HERE.parent
if str(PLUGIN_DIR) not in sys.path:
    sys.path.insert(0, str(PLUGIN_DIR))

from bridge.apk_download import (
    APK_SPECS,
    MIRROR_PREFIXES,
    ApkDownloadManager,
    build_candidates,
    validate_apk,
)


def make_apk(payload_size: int = 120 * 1024) -> bytes:
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_STORED) as zf:
        zf.writestr("AndroidManifest.xml", b"manifest")
        zf.writestr("classes.dex", b"d" * payload_size)
    return buf.getvalue()


class FakeResponse:
    def __init__(self, data: bytes, status: int = 200, chunk_delay: float = 0.0, gate: threading.Event | None = None):
        self._data = data
        self._pos = 0
        self.status = status
        self.headers = {"Content-Length": str(len(data))}
        self._delay = chunk_delay
        self._gate = gate
        self._first = True

    def __enter__(self):
        return self

    def __exit__(self, *args):
        return False

    def getcode(self):
        return self.status

    def read(self, n: int = -1) -> bytes:
        if self._gate is not None and self._first:
            self._first = False
            self._gate.wait(5)
        if self._delay:
            time.sleep(self._delay)
        if self._pos >= len(self._data):
            return b""
        end = len(self._data) if n is None or n < 0 else min(len(self._data), self._pos + n)
        chunk = self._data[self._pos:end]
        self._pos = end
        return chunk


class ApkDownloadTests(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.dest = Path(self._tmp.name) / "downloads"

    def tearDown(self):
        self._tmp.cleanup()

    def test_candidates_put_china_mirrors_first(self):
        c = build_candidates("watch", True)
        labels = [x[0] for x in c]
        self.assertEqual(labels[0], "中国镜像 gh-proxy.com")
        self.assertEqual(labels[1], "中国镜像 ghproxy.net")
        self.assertTrue(c[0][1].startswith("https://gh-proxy.com/https://raw.githubusercontent.com/"))
        self.assertTrue(c[0][1].endswith("/Class-Widgets-2-Watch-Swap-Remote/main/CW2Watch.apk"))
        self.assertEqual(labels[-2:], ["GitHub 直连", "GitHub 直连"])
        # 不使用镜像时只有 GitHub 直连
        direct = build_candidates("phone", False)
        self.assertEqual(len(direct), 2)
        self.assertTrue(all(x[0] == "GitHub 直连" for x in direct))
        self.assertIn("Class-Widgets-2-Phone-Swap-Remote/raw/main/CW2Phone.apk", direct[0][1])
        self.assertEqual(len(MIRROR_PREFIXES), 2)

    def test_mirror_success_first_source(self):
        apk = make_apk()
        seen = []

        def urlopen(req, timeout=None):
            seen.append(req.full_url)
            return FakeResponse(apk)

        mgr = ApkDownloadManager(self.dest, urlopen=urlopen)
        self.assertTrue(mgr.start("phone", True))
        st = mgr.wait("phone", 10)
        self.assertEqual(st["state"], "done", st)
        self.assertEqual(st["progress"], 100)
        self.assertEqual(st["source"], "中国镜像 gh-proxy.com")
        self.assertEqual(st["path"], str(self.dest / "CW2Phone.apk"))
        self.assertTrue((self.dest / "CW2Phone.apk").is_file())
        self.assertEqual(Path(st["path"]).read_bytes(), apk)
        self.assertFalse((self.dest / "CW2Phone.apk.part").exists())
        self.assertEqual(len(seen), 1)
        self.assertTrue(seen[0].startswith("https://gh-proxy.com/"))
        # 完成消息包含文件名、大小与来源
        self.assertIn("CW2Phone.apk", st["message"])
        self.assertIn("gh-proxy.com", st["message"])

    def test_mirror_failure_falls_back_to_next_mirror(self):
        apk = make_apk()
        calls = []

        def urlopen(req, timeout=None):
            calls.append(req.full_url)
            if len(calls) == 1:
                raise urllib.error.URLError("连接被重置")
            return FakeResponse(apk)

        mgr = ApkDownloadManager(self.dest, urlopen=urlopen)
        mgr.start("watch", True)
        st = mgr.wait("watch", 10)
        self.assertEqual(st["state"], "done", st)
        self.assertEqual(st["source"], "中国镜像 ghproxy.net")
        self.assertEqual(len(calls), 2)
        self.assertIn("ghproxy.net", calls[1])
        self.assertEqual(st["path"], str(self.dest / "CW2Watch.apk"))

    def test_invalid_page_from_mirror_is_rejected_then_direct_used(self):
        apk = make_apk()
        calls = []

        def urlopen(req, timeout=None):
            calls.append(req.full_url)
            if len(calls) <= 2:   # 两个镜像都返回错误页
                return FakeResponse(b"<html>rate limited</html>")
            return FakeResponse(apk)

        mgr = ApkDownloadManager(self.dest, urlopen=urlopen)
        mgr.start("phone", True)
        st = mgr.wait("phone", 10)
        self.assertEqual(st["state"], "done", st)
        self.assertEqual(st["source"], "GitHub 直连")
        self.assertEqual(len(calls), 3)
        self.assertTrue(calls[2].startswith("https://github.com/Kryon2025/Class-Widgets-2-Phone-Swap-Remote/raw/main/"))
        self.assertEqual(Path(st["path"]).read_bytes(), apk)

    def test_direct_mode_skips_mirrors(self):
        apk = make_apk()
        calls = []

        def urlopen(req, timeout=None):
            calls.append(req.full_url)
            return FakeResponse(apk)

        mgr = ApkDownloadManager(self.dest, urlopen=urlopen)
        mgr.start("watch", False)
        st = mgr.wait("watch", 10)
        self.assertEqual(st["state"], "done", st)
        self.assertEqual(len(calls), 1)
        self.assertTrue(calls[0].startswith("https://github.com/Kryon2025/Class-Widgets-2-Watch-Swap-Remote/raw/main/"))

    def test_all_sources_fail_reports_error_and_cleans_part(self):
        calls = []

        def urlopen(req, timeout=None):
            calls.append(req.full_url)
            if len(calls) % 2 == 0:
                raise TimeoutError("timed out")
            return FakeResponse(b"not an apk")

        mgr = ApkDownloadManager(self.dest, urlopen=urlopen)
        mgr.start("watch", True)
        st = mgr.wait("watch", 10)
        self.assertEqual(st["state"], "error", st)
        self.assertEqual(st["progress"], 0)
        self.assertIn("下载失败", st["message"])
        self.assertEqual(len(calls), 4)  # 2 镜像 + 2 直连
        self.assertFalse((self.dest / "CW2Watch.apk").exists())
        self.assertFalse((self.dest / "CW2Watch.apk.part").exists())

    def test_apk_validation(self):
        good = self.dest / "good.apk"
        self.dest.mkdir(parents=True, exist_ok=True)
        good.write_bytes(make_apk())
        validate_apk(good)
        bad = self.dest / "bad.apk"
        bad.write_bytes(b"<html>not a zip</html>" * 10000)
        with self.assertRaises(ValueError):
            validate_apk(bad)
        small = self.dest / "small.apk"
        small.write_bytes(b"PK\x03\x04tiny")
        with self.assertRaises(ValueError):
            validate_apk(small)
        # 缺少 classes.dex 的 zip 也不是 APK
        buf = io.BytesIO()
        with zipfile.ZipFile(buf, "w") as zf:
            zf.writestr("AndroidManifest.xml", b"m")
            zf.writestr("padding.bin", b"x" * (110 * 1024))
        wrong = self.dest / "wrong.apk"
        wrong.write_bytes(buf.getvalue())
        with self.assertRaises(ValueError):
            validate_apk(wrong)
        with self.assertRaises(ValueError):
            validate_apk(self.dest / "missing.apk")

    def test_progress_and_busy_guard(self):
        apk = make_apk()
        gate = threading.Event()

        def urlopen(req, timeout=None):
            return FakeResponse(apk, gate=gate)

        mgr = ApkDownloadManager(self.dest, urlopen=urlopen, chunk_size=32 * 1024)
        self.assertTrue(mgr.start("phone", True))
        self.assertFalse(mgr.start("phone", True))      # 正在下载时拒绝重复启动
        self.assertTrue(mgr.start("watch", False))      # 另一类可并行
        gate.set()
        st = mgr.wait("phone", 10)
        self.assertEqual(st["state"], "done", st)
        self.assertEqual(st["received"], len(apk))
        self.assertEqual(st["total"], len(apk))
        self.assertEqual(mgr.wait("watch", 10)["state"], "done")
        self.assertFalse(mgr.start("unknown", True))
        # 快照是副本，改不动内部状态
        snap = mgr.snapshot()
        snap["phone"]["state"] = "hacked"
        self.assertEqual(mgr.snapshot()["phone"]["state"], "done")


if __name__ == "__main__":
    unittest.main()