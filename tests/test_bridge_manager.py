# -*- coding: utf-8 -*-
"""桥接层联调：用假 BLE 传输 + 真实 HostService + 真实协议编解码，模拟一块手表的完整交互。"""
from __future__ import annotations

import queue
import tempfile
import unittest
from datetime import datetime
from pathlib import Path

from _bootstrap import build_app, PLUGIN_DIR, FrozenDateTime

from bridge.bridge_manager import BridgeManager
from bridge.host_service import HostService
from bridge.protocol import FrameDecoder, decode_payload, encode_frame

T0 = datetime(2026, 12, 16, 8, 20)


class FakeConfig:
    enabled = True
    pair_code = "123456"
    bound_devices = {}
    device_names = {}


class FakeTransport:
    def __init__(self, events):
        self.events = events
        self.submitted = []
        self.connected = False
        self.started = False
        self.stopped = False

    def start(self):
        self.started = True

    def stop(self):
        self.stopped = True
        self.connected = False

    def join(self, timeout=None):
        pass

    def submit(self, msg):
        if not self.connected:
            return False
        self.submitted.append(msg)
        return True


class BridgeTests(unittest.TestCase):
    def setUp(self):
        self.app = build_app(T0)
        FrozenDateTime.current = T0
        self.clock = {"now": T0}
        self.config = FakeConfig()
        self.svc = HostService(self.app, self.config, plugin_version="0.1.0-test",
                               clock=lambda: self.clock["now"], host_name="TEST-PC")
        self.manager = BridgeManager(self.svc)
        self.fake = FakeTransport(self.manager.events)
        self.manager._transport = self.fake
        self.manager._running = True
        self.watch_decoder = FrameDecoder()   # 模拟手表端收到的数据
        self.host_decoder = FrameDecoder()    # 模拟电脑端收到的数据

    # ── 模拟手表：把消息编码分片后送进电脑端 events 队列 ─────────────
    def watch_send(self, msg, chunk=20):
        data = encode_frame(msg)
        decoder = FrameDecoder()
        payloads = []
        for i in range(0, len(data), chunk):
            payloads.extend(decoder.feed(data[i:i + chunk]))
        self.assertEqual(len(payloads), 1)
        self.manager.events.put({"type": "message", "msg": decode_payload(payloads[0])})
        self.manager.process_events()

    def watch_receive(self, include_welcome=False):
        """取出电脑端 submit 给手表的全部消息（经真实帧编解码）。

        连接就绪时电脑端会先发一条 welcome（带 hostId）；默认过滤掉，测试里需要检查时传 include_welcome=True。
        """
        out = []
        for msg in self.fake.submitted:
            data = encode_frame(msg)
            for i in range(0, len(data), 17):   # 故意用很小、非对齐的分片
                self.watch_decoder.feed(data[i:i + 17])
            if not include_welcome and msg.get("t") == "welcome":
                continue
            out.append(msg)
        self.fake.submitted.clear()
        return out

    def test_welcome_carries_host_id_and_hello_can_use_it(self):
        self.fake.connected = True
        self.manager.events.put({"type": "status", "state": "ready", "detail": "已连接 测试表"})
        self.manager.process_events()
        msgs = self.watch_receive(include_welcome=True)
        self.assertEqual(len(msgs), 1)
        welcome = msgs[0]
        self.assertEqual(welcome["t"], "welcome")
        self.assertEqual(welcome["hostId"], self.svc.host_id)
        self.assertEqual(welcome["host"], "TEST-PC")
        self.assertEqual(welcome["proto"], 1)
        # 按欢迎帧里的 hostId 配对后再带 hostId 重连
        self.watch_send({"t": "hello", "proto": 1, "device": "watch-abc", "name": "OPPO Watch X2", "token": "", "hostId": welcome["hostId"]})
        self.assertEqual(self.watch_receive()[0]["t"], "pair_required")
        self.watch_send({"t": "pair", "proto": 1, "device": "watch-abc", "name": "OPPO Watch X2", "code": "123456", "hostId": welcome["hostId"]})
        ok = self.watch_receive()[0]
        self.assertEqual(ok["t"], "pair_ok")
        self.assertEqual(ok["hostId"], welcome["hostId"])
        token = ok["token"]
        self.watch_receive()   # 可能还有配对后的 push event
        self.manager.events.put({"type": "disconnected"})
        self.manager.process_events()
        self.fake.connected = True
        self.manager.events.put({"type": "status", "state": "ready", "detail": "重连"})
        self.manager.process_events()
        self.assertEqual(self.watch_receive(include_welcome=True)[0]["t"], "welcome")
        self.watch_send({"t": "hello", "proto": 1, "device": "watch-abc", "name": "OPPO Watch X2", "token": token, "hostId": welcome["hostId"]})
        h = self.watch_receive()[0]
        self.assertEqual(h["t"], "hello_ok")
        self.assertEqual(h["hostId"], welcome["hostId"])
        # 拿着这台电脑的 token 却谎称是另一台电脑（hostId 不同）→ 不能通过
        self.manager.events.put({"type": "disconnected"})
        self.manager.process_events()
        self.fake.connected = True
        self.manager.events.put({"type": "status", "state": "ready", "detail": "重连"})
        self.manager.process_events()
        self.watch_receive(include_welcome=True)
        self.watch_send({"t": "hello", "proto": 1, "device": "watch-abc", "name": "OPPO Watch X2", "token": token, "hostId": "other-pc-hostid"})
        self.assertEqual(self.watch_receive()[0]["t"], "pair_required")

    def test_unpair_removes_host_record(self):
        token = self.pair()
        self.watch_receive()   # 清空配对后的 state 推送
        self.assertTrue(self.svc.authed)
        self.watch_send({"t": "unpair", "proto": 1, "device": "watch-abc", "hostId": self.svc.host_id})
        msgs = self.watch_receive()
        self.assertEqual(msgs[0]["t"], "unpair_ok")
        self.assertFalse(self.svc.authed)
        self.assertEqual(self.config.bound_devices, {})
        self.assertEqual(self.config.device_names, {})
        # 旧 token 已失效，再 hello 会被要求重新配对
        self.watch_send({"t": "hello", "proto": 1, "device": "watch-abc", "name": "OPPO Watch X2", "token": token, "hostId": self.svc.host_id})
        self.assertEqual(self.watch_receive()[0]["t"], "pair_required")

    def connect(self):
        self.fake.connected = True
        self.manager.events.put({"type": "status", "state": "ready", "detail": "已连接 测试表"})
        self.manager.process_events()

    def pair(self):
        self.connect()
        self.watch_send({"t": "hello", "proto": 1, "device": "watch-abc", "name": "OPPO Watch X2", "token": ""})
        msgs = self.watch_receive()
        self.assertEqual(msgs[0]["t"], "pair_required")
        self.watch_send({"t": "pair", "proto": 1, "device": "watch-abc", "name": "OPPO Watch X2", "code": "123456"})
        msgs = self.watch_receive()
        self.assertEqual(msgs[0]["t"], "pair_ok")
        self.last_pair_msgs = msgs
        return msgs[0]["token"]

    def test_full_flow(self):
        token = self.pair()
        self.assertTrue(self.svc.authed)
        snap = self.manager.status_snapshot()
        self.assertEqual(snap["state"], "ready")
        self.assertIn("已配对", snap["label"])
        self.assertTrue(snap["authed"])
        self.assertEqual(snap["deviceName"], "OPPO Watch X2")
        self.assertEqual(snap["commands"], 0)

        # 1) 手表请求今日课表
        self.watch_send({"t": "cmd", "id": 11, "cmd": "state", "args": {}})
        msgs = self.watch_receive()
        self.assertEqual(len(msgs), 1)
        res = msgs[0]
        self.assertEqual(res["t"], "res")
        self.assertEqual(res["id"], 11)
        self.assertTrue(res["ok"])
        names = [e["name"] for e in res["state"]["today"]["entries"]]
        self.assertEqual(names[:3], ["物理", "化学", "生物"])
        self.assertEqual(res["state"]["today"]["weekdayName"], "周三")

        # 2) 换课
        self.watch_send({"t": "cmd", "id": 12, "cmd": "swap", "args": {"a": "wed_1", "b": "wed_2"}})
        msgs = self.watch_receive()
        res = msgs[0]
        self.assertTrue(res["ok"], res)
        self.assertEqual([e["name"] for e in res["state"]["today"]["entries"]][:2], ["化学", "物理"])
        self.assertEqual(self.manager.status_snapshot()["commands"], 2)

        # 3) 调休：明天按周五课表
        self.watch_send({"t": "cmd", "id": 13, "cmd": "reschedule", "args": {"date": "2026-12-17", "weekday": 5}})
        res = self.watch_receive()[0]
        self.assertTrue(res["ok"], res)
        row = next(d for d in res["state"]["days"] if d["date"] == "2026-12-17")
        self.assertEqual(row["rescheduledTo"], 5)

        # 4) 撤销换课
        self.watch_send({"t": "cmd", "id": 14, "cmd": "discard_swaps", "args": {}})
        res = self.watch_receive()[0]
        self.assertTrue(res["ok"], res)
        self.assertEqual([e["name"] for e in res["state"]["today"]["entries"]][:2], ["物理", "化学"])

        # 5) 重新连接：hello 带 token 直接通过
        self.manager.events.put({"type": "disconnected"})
        self.manager.process_events()
        self.assertFalse(self.svc.authed)
        self.fake.connected = True
        self.manager.events.put({"type": "status", "state": "ready", "detail": "重连"})
        self.manager.process_events()
        self.watch_send({"t": "hello", "proto": 1, "device": "watch-abc", "name": "OPPO Watch X2", "token": token})
        msgs = self.watch_receive()
        self.assertEqual(msgs[0]["t"], "hello_ok")
        self.assertTrue(msgs[0]["paired"])

    def test_state_push_on_host_change_and_dedupe(self):
        self.pair()
        self.manager.process_events()
        pushed = self.last_pair_msgs[1:]   # 配对成功后同一次处理里主动推的 state
        self.assertTrue(pushed, "配对成功后应主动推一次 state")
        self.assertEqual(pushed[-1]["t"], "event")
        self.assertEqual(pushed[-1]["event"], "state")
        digest = pushed[-1]["state"]["digest"]

        # 无变化：不重复推
        self.manager.process_events()
        self.assertEqual(self.watch_receive(), [])

        # 时钟走到下午 → 条目状态变化 → 摘要变化 → 推送
        self.clock["now"] = datetime(2026, 12, 16, 15, 0)
        self.manager.process_events()
        pushed = self.watch_receive()
        self.assertEqual(len(pushed), 1)
        self.assertEqual(pushed[0]["t"], "event")
        self.assertNotEqual(pushed[0]["state"]["digest"], digest)
        self.assertEqual(pushed[0]["state"]["current"]["id"], "")

        # 宿主课表本身变了（直接改模型）→ 也会推
        schedule = self.app.schedule_manager.schedule
        schedule.days[1].entries[0].subjectId = "s_en"
        self.manager.process_events()
        pushed = self.watch_receive()
        self.assertEqual(len(pushed), 1)
        self.assertEqual(pushed[0]["state"]["today"]["entries"][0]["name"], "英语")

    def test_no_push_before_auth(self):
        self.connect()
        self.manager.process_events()
        self.assertEqual(self.watch_receive(), [])
        self.watch_send({"t": "hello", "proto": 1, "device": "watch-abc", "name": "表", "token": ""})
        msgs = self.watch_receive()
        self.assertEqual(msgs[0]["t"], "pair_required")
        self.manager.process_events()
        self.assertEqual(self.watch_receive(), [])
        # 未配对发命令
        self.watch_send({"t": "cmd", "id": 1, "cmd": "swap", "args": {"a": "wed_1", "b": "wed_2"}})
        res = self.watch_receive()[0]
        self.assertFalse(res["ok"])
        self.assertIn("尚未与电脑配对", res["message"])
        self.assertEqual(self.app.schedule_manager.schedule.overrides, [])

    def test_push_now_and_unbind(self):
        token = self.pair()
        self.watch_receive()
        self.assertTrue(self.manager.push_state())
        pushed = self.watch_receive()
        self.assertEqual(pushed[-1]["t"], "event")
        self.assertTrue(self.svc.authed)
        self.manager.notify_pair_required("unbound")
        self.svc.authed = False
        msgs = self.watch_receive()
        self.assertEqual(msgs[-1]["t"], "pair_required")
        self.assertEqual(msgs[-1]["reason"], "unbound")
        # 未连接时 push 返回 False
        self.fake.connected = False
        self.assertFalse(self.manager.push_state())
        # 未连接时通知应安全地什么都不做
        self.manager.notify_pair_required("x")

    def test_error_status_and_log(self):
        self.manager.events.put({"type": "status", "state": "error", "detail": "BleakError: Bluetooth off"})
        self.manager.process_events()
        snap = self.manager.status_snapshot()
        self.assertEqual(snap["state"], "error")
        self.assertIn("Bluetooth off", snap["lastError"])
        self.assertTrue(any("Bluetooth off" in line for line in snap["log"]))
        self.manager.events.put({"type": "status", "state": "scanning", "detail": ""})
        self.manager.process_events()
        self.assertEqual(self.manager.status_snapshot()["state"], "scanning")
        self.assertFalse(self.manager.connected)

    def test_lindong_notifications_for_discovery_and_connection(self):
        notes = []
        self.manager.set_notify_callback(lambda title, message, level, duration: notes.append((title, message, level, duration)))
        self.manager.events.put({"type": "discovered", "name": "CW2-Watch", "address": "AA:01", "kind": "watch"})
        self.manager.events.put({"type": "discovered", "name": "realme", "address": "BB:02", "kind": "phone"})
        self.manager.events.put({"type": "discovered", "name": "Mystery", "address": "CC:03", "kind": "device"})
        self.manager.process_events()
        self.assertEqual([n[0] for n in notes], ["发现疑似 CW2 手表端", "发现疑似 CW2 手机端", "发现疑似 CW2 设备"])
        self.assertIn("AA:01", notes[0][1])
        self.assertNotIn("手表", notes[1][1])
        # 已连接手表 / 手机时分别提示
        self.fake.connected = True
        self.manager.events.put({"type": "status", "state": "ready", "detail": "已连接 CW2-Watch（MTU 分片 20 字节）",
                                 "deviceKind": "watch", "deviceName": "CW2-Watch"})
        self.manager.process_events()
        self.assertEqual(notes[-1][0], "已连接手表")
        self.assertIn("CW2-Watch", notes[-1][1])
        self.manager.events.put({"type": "status", "state": "ready", "detail": "已连接 realme（MTU 分片 500 字节）",
                                 "deviceKind": "phone", "deviceName": "realme RMX5200"})
        self.manager.process_events()
        self.assertEqual(notes[-1][0], "已连接手机")
        self.assertIn("realme RMX5200", notes[-1][1])
        self.assertEqual(notes[-1][2], 1)

    def test_last_error_cleared_after_ready(self):
        self.manager.events.put({"type": "status", "state": "error", "detail": "BleakCharacteristicNotFoundError"})
        self.manager.process_events()
        self.assertIn("CharacteristicNotFound", self.manager.status_snapshot()["lastError"])
        self.fake.connected = True
        self.manager.events.put({"type": "status", "state": "ready", "detail": "已连接 遥控端"})
        self.manager.process_events()
        snap = self.manager.status_snapshot()
        self.assertEqual(snap["lastError"], "")
        self.assertEqual(snap["state"], "ready")
        self.assertIn("已连接", snap["label"])

    def test_logging_toggle_persists_and_restores_history(self):
        from bridge.logbook import LogBook
        with tempfile.TemporaryDirectory() as tmp:
            book = LogBook(tmp, enabled=True, retention_days=7)
            self.manager.configure_logging(book, True)
            self.manager._log("first line")
            self.assertIn("first line", book.path.read_text(encoding="utf-8"))
            self.manager.configure_logging(book, False)
            self.manager._log("while disabled")
            self.assertNotIn("while disabled", book.path.read_text(encoding="utf-8"))
            self.assertTrue(any("first line" in line for line in self.manager.status_snapshot()["log"]))
            fresh = BridgeManager(self.svc)
            fresh.configure_logging(book, False)
            self.assertTrue(any("first line" in line for line in fresh.status_snapshot()["log"]))

    def test_stop(self):
        self.manager.start  # noqa: B018 - 仅确认方法存在
        # 使用真实 start/stop 会启动线程，这里用 fake 验证 stop 清理路径
        self.manager.stop()
        self.assertFalse(self.manager.running)
        self.assertTrue(self.fake.stopped)
        self.assertFalse(self.svc.connected)


class RuntimeLibTests(unittest.TestCase):
    def test_archive_extracts_both_abi_wheels(self):
        from bridge.runtime_libs import ensure_runtime, READY_MARKER
        with tempfile.TemporaryDirectory() as tmp:
            target = ensure_runtime(PLUGIN_DIR, Path(tmp))
            self.assertTrue((target / READY_MARKER).is_file())
            self.assertTrue((target / "bleak" / "__init__.py").is_file())
            pyds = sorted(p.name for p in (target / "winrt").glob("*.pyd"))
            self.assertIn("_winrt.cp312-win_amd64.pyd", pyds)
            self.assertIn("_winrt.cp313-win_amd64.pyd", pyds)
            # 幂等：第二次不重复解包
            again = ensure_runtime(PLUGIN_DIR, Path(tmp))
            self.assertEqual(again, target)
            self.assertTrue((again / "winrt" / "_winrt.cp313-win_amd64.pyd").is_file())


if __name__ == "__main__":
    unittest.main()