# -*- coding: utf-8 -*-
"""bridge/ble_transport.py 扫描阶段的单元测试（不依赖真实蓝牙/bleak）。

重点：「优先连接手机」开启时，即使手表先广播，也要给手机留出发现窗口（最多约 2 秒），
扫到手机就用手机；没有手机时才退回手表。
"""
from __future__ import annotations

import asyncio
import queue
import sys
import time
import unittest
from pathlib import Path

HERE = Path(__file__).resolve().parent
PLUGIN_DIR = HERE.parent
if str(PLUGIN_DIR) not in sys.path:
    sys.path.insert(0, str(PLUGIN_DIR))

from bridge.ble_transport import BleTransport
from bridge.protocol import SERVICE_UUID


class FakeDevice:
    def __init__(self, name: str, address: str):
        self.name = name
        self.address = address


class FakeAdv:
    def __init__(self, local_name="", service_uuids=None, manufacturer_data=None):
        self.local_name = local_name
        self.service_uuids = service_uuids or []
        self.manufacturer_data = manufacturer_data or {}


def watch():
    return FakeDevice("CW2-Watch", "AA:AA:AA:AA:AA:01"), FakeAdv("CW2-Watch", [SERVICE_UUID], {})


def phone():
    return FakeDevice("CW2Phone", "BB:BB:BB:BB:BB:02"), FakeAdv("realme", [SERVICE_UUID], {0x4B57: b"CW2P"})


class FakeScanner:
    script = []
    created = []

    def __init__(self, detection_callback=None):
        self.cb = detection_callback
        self._tasks = []
        self._stopped = False
        FakeScanner.created.append(self)

    async def start(self):
        for delay, dev, adv in FakeScanner.script:
            self._tasks.append(asyncio.create_task(self._emit(delay, dev, adv)))

    async def _emit(self, delay, dev, adv):
        await asyncio.sleep(delay)
        if not self._stopped and self.cb is not None:
            self.cb(dev, adv)

    async def stop(self):
        self._stopped = True
        for t in self._tasks:
            t.cancel()
        await asyncio.gather(*self._tasks, return_exceptions=True)


class BleScanTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        FakeScanner.created.clear()

    async def test_watch_first_then_phone_prefers_phone(self):
        wd, wa = watch()
        pd, pa = phone()
        # 手表立刻广播，手机 0.3 秒后才出现
        FakeScanner.script = [(0.0, wd, wa), (0.3, pd, pa)]
        transport = BleTransport(queue.Queue(), scan_seconds=1.5)
        transport.prefer_phone = True
        t0 = time.monotonic()
        dev = await transport._scan(FakeScanner)
        elapsed = time.monotonic() - t0
        self.assertIsNotNone(dev)
        self.assertEqual(dev.address, pd.address, "应等待到手机广播并优先选手机")
        self.assertGreaterEqual(elapsed, 0.25)
        self.assertLess(elapsed, 1.4, "扫到手机后应立即结束，不必等满扫描窗口")

    async def test_only_watch_waits_grace_then_uses_watch(self):
        wd, wa = watch()
        FakeScanner.script = [(0.0, wd, wa)]
        transport = BleTransport(queue.Queue(), scan_seconds=0.6)
        transport.prefer_phone = True
        t0 = time.monotonic()
        dev = await transport._scan(FakeScanner)
        elapsed = time.monotonic() - t0
        self.assertEqual(dev.address, wd.address)
        self.assertGreaterEqual(elapsed, 0.45, "没有手机时应等待宽限窗口后再回退手表")
        self.assertLess(elapsed, 1.2)

    async def test_phone_first_prefer_phone_returns_fast(self):
        pd, pa = phone()
        wd, wa = watch()
        FakeScanner.script = [(0.0, pd, pa), (0.3, wd, wa)]
        transport = BleTransport(queue.Queue(), scan_seconds=2.0)
        transport.prefer_phone = True
        t0 = time.monotonic()
        dev = await transport._scan(FakeScanner)
        elapsed = time.monotonic() - t0
        self.assertEqual(dev.address, pd.address)
        self.assertLess(elapsed, 1.2, "手机先出现且偏好手机，应立即选手机")

    async def test_prefer_watch_waits_for_watch_when_phone_seen_first(self):
        pd, pa = phone()
        wd, wa = watch()
        FakeScanner.script = [(0.0, pd, pa), (0.3, wd, wa)]
        transport = BleTransport(queue.Queue(), scan_seconds=1.5)
        transport.prefer_phone = False
        dev = await transport._scan(FakeScanner)
        self.assertEqual(dev.address, wd.address, "关闭优先手机后，应等手表广播并优先手表")

    async def test_prefer_watch_only_phone_falls_back_after_grace(self):
        pd, pa = phone()
        FakeScanner.script = [(0.0, pd, pa)]
        transport = BleTransport(queue.Queue(), scan_seconds=0.6)
        transport.prefer_phone = False
        dev = await transport._scan(FakeScanner)
        self.assertEqual(dev.address, pd.address)

    async def test_discovery_notification_events_emitted_once_per_address(self):
        wd, wa = watch()
        pd, pa = phone()
        FakeScanner.script = [(0.0, wd, wa), (0.2, pd, pa)]
        events = queue.Queue()
        transport = BleTransport(events, scan_seconds=1.2)
        transport.prefer_phone = True
        await transport._scan(FakeScanner)
        discovered = []
        while not events.empty():
            ev = events.get_nowait()
            if ev.get("type") == "discovered":
                discovered.append(ev)
        self.assertEqual([e["kind"] for e in discovered], ["watch", "phone"])
        self.assertEqual(discovered[0]["name"], "CW2-Watch")
        self.assertEqual(discovered[1]["address"], pd.address)
        # 同一地址第二轮不再重复发发现事件
        FakeScanner.script = [(0.0, wd, wa)]
        await transport._scan(FakeScanner)
        repeated = []
        while not events.empty():
            ev = events.get_nowait()
            if ev.get("type") == "discovered":
                repeated.append(ev)
        self.assertEqual(repeated, [])

    async def test_nothing_found_returns_none(self):
        FakeScanner.script = []
        transport = BleTransport(queue.Queue(), scan_seconds=0.4)
        dev = await transport._scan(FakeScanner)
        self.assertIsNone(dev)


if __name__ == "__main__":
    unittest.main()