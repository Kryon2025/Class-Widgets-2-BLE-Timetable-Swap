# -*- coding: utf-8 -*-
"""主机端业务逻辑测试：用真实宿主 ClassSwapManager / ScheduleServices + 最小 AppCentral 替身。"""
from __future__ import annotations

import unittest
from datetime import datetime
from types import SimpleNamespace

from _bootstrap import build_app

from bridge.host_service import HostError, HostService, generate_pair_code
from bridge.state import build_state, effective_context

T0 = datetime(2026, 12, 16, 8, 20)          # 周三，第 2 周，第 1 节物理进行中
T0_AFTER_NOON = datetime(2026, 12, 16, 15, 0)


class FakeConfig:
    def __init__(self, code="123456"):
        self.enabled = True
        self.pair_code = code
        self.bound_devices = {}
        self.device_names = {}


class HostLogicBase(unittest.TestCase):
    def setUp(self):
        self.app = build_app()
        self.config = FakeConfig()
        self.clock = {"now": T0}
        self.saved = {"plugin": 0}
        self.svc = HostService(self.app, self.config, plugin_version="0.1.0-test",
                               save=lambda: self.saved.__setitem__("plugin", self.saved["plugin"] + 1),
                               clock=lambda: self.clock["now"], host_name="TEST-PC")

    # helpers
    def hello(self):
        return self.svc.handle({"t": "hello", "proto": 1, "device": "watch-abc", "name": "OPPO Watch X2", "token": ""})

    def pair(self):
        out = self.svc.handle({"t": "pair", "proto": 1, "device": "watch-abc", "name": "OPPO Watch X2", "code": "123456"})
        self.assertEqual(out[0]["t"], "pair_ok", out)
        return out[0]["token"]

    def cmd(self, name, args=None, req_id=1):
        return self.svc.handle({"t": "cmd", "id": req_id, "cmd": name, "args": args or {}})

    def names(self, state=None):
        state = state or self.svc.build_state()
        return [e["name"] for e in state["today"]["entries"]]


class StateTests(HostLogicBase):
    def test_build_state_snapshot(self):
        st = self.svc.build_state()
        today = st["today"]
        self.assertEqual(today["date"], "2026-12-16")
        self.assertEqual(today["weekday"], 3)
        self.assertEqual(today["weekdayName"], "周三")
        self.assertEqual(today["effectiveWeekday"], 3)
        self.assertEqual(today["absoluteWeek"], 2)
        self.assertEqual(today["cycleWeek"], 2)
        self.assertEqual(today["maxWeekCycle"], 2)
        self.assertEqual(today["source"], "normal")
        self.assertEqual(self.names(st), ["物理", "化学", "生物", "眼保健操", "英语听说"])
        # break 被过滤，activity 保留
        self.assertNotIn("wed_break", [e["id"] for e in today["entries"]])
        self.assertEqual(today["entries"][0]["status"], "current")
        self.assertEqual(today["entries"][1]["status"], "next")
        self.assertEqual(today["entries"][2]["status"], "upcoming")
        self.assertEqual(today["entries"][3]["status"], "upcoming")
        self.assertEqual(st["current"]["id"], "wed_1")
        self.assertEqual(st["next"]["id"], "wed_2")
        self.assertAlmostEqual(st["current"]["progress"], 20 / 45, places=2)
        self.assertEqual(today["entries"][0]["color"], "#ffb74d")
        self.assertEqual(today["entries"][0]["teacher"], "赵老师")
        self.assertEqual(today["entries"][0]["location"], "B201")
        self.assertEqual(len(st["subjects"]), 9)
        self.assertEqual(len(st["days"]), 14)
        self.assertEqual(st["days"][0]["date"], "2026-12-16")
        self.assertEqual(st["server"]["protocol"], 1)
        self.assertEqual(st["server"]["host"], "TEST-PC")
        self.assertIsInstance(st["digest"], str)
        self.assertEqual(st["server"]["version"], "2.0.0.dev31546377.test")

    def test_state_tracks_clock(self):
        self.clock["now"] = T0_AFTER_NOON
        st = self.svc.build_state()
        self.assertEqual([e["status"] for e in st["today"]["entries"]], ["done"] * 5)
        self.assertEqual(st["current"]["id"], "")
        self.assertEqual(st["next"]["id"], "")

    def test_time_offset_comes_from_host_config(self):
        self.app.configs.schedule.time_offset = 3600  # 09:20
        st = self.svc.build_state()
        self.assertEqual(self.clock["now"], T0)  # 不改系统时钟
        self.assertEqual(st["today"]["entries"][1]["status"], "current")
        self.assertEqual(st["next"]["id"], "wed_3")

    def test_digest_changes_when_content_changes(self):
        a = self.svc.build_state()
        self.clock["now"] = T0_AFTER_NOON
        b = self.svc.build_state()
        self.assertNotEqual(a["digest"], b["digest"])
        c = self.svc.build_state()
        self.assertEqual(b["digest"], c["digest"])


class RescheduleTests(HostLogicBase):
    def setUp(self):
        super().setUp()
        self.pair()

    def test_reschedule_today(self):
        out = self.cmd("reschedule", {"date": "2026-12-16", "weekday": 1})
        res = out[0]
        self.assertTrue(res["ok"], res)
        self.assertIn("按「周一」", res["message"])
        self.assertEqual(self.app.configs.schedule.reschedule_day, {"2026-12-16": 1})
        st = res["state"]
        self.assertEqual(st["today"]["effectiveWeekday"], 1)
        self.assertEqual(st["today"]["source"], "reschedule")
        self.assertEqual(st["today"]["rescheduledTo"], 1)
        self.assertEqual(self.names(st), ["语文", "数学", "英语"])
        self.assertGreaterEqual(self.saved["plugin"], 1)
        self.assertGreaterEqual(self.app.configs.save_count, 1)
        self.assertGreaterEqual(self.app.update_count, 1)

    def test_clear_reschedule(self):
        self.cmd("reschedule", {"date": "2026-12-16", "weekday": 1})
        res = self.cmd("clear_reschedule", {"date": "2026-12-16"})[0]
        self.assertTrue(res["ok"], res)
        self.assertEqual(self.app.configs.schedule.reschedule_day, {})
        self.assertEqual(self.names(res["state"]), ["物理", "化学", "生物", "眼保健操", "英语听说"])
        self.assertEqual(res["state"]["today"]["source"], "normal")
        # 再清一次：幂等成功
        res2 = self.cmd("clear_reschedule", {"date": "2026-12-16"})[0]
        self.assertTrue(res2["ok"])
        self.assertIn("没有设置调休", res2["message"])

    def test_future_reschedule_shows_in_days(self):
        res = self.cmd("reschedule", {"date": "2026-12-21", "weekday": 1})[0]
        self.assertTrue(res["ok"], res)
        st = res["state"]
        self.assertEqual(st["today"]["source"], "normal")
        self.assertEqual(self.names(st), ["物理", "化学", "生物", "眼保健操", "英语听说"])
        row = next(d for d in st["days"] if d["date"] == "2026-12-21")
        self.assertEqual(row["weekday"], 1)
        self.assertEqual(row["rescheduledTo"], 1)
        self.assertEqual(row["effectiveWeekday"], 1)
        # 到那天真的按周一上课（顺带把周末也算进去）
        self.clock["now"] = datetime(2026, 12, 21, 8, 5)
        self.assertEqual(self.names(), ["语文", "数学", "英语"])
        self.assertEqual(self.svc.build_state()["today"]["source"], "reschedule")

    def test_reschedule_rejects_bad_input(self):
        for args in (
            {"date": "2026-12-15", "weekday": 1},       # 过去
            {"date": "2026-05-01", "weekday": 1},       # 过去
            {"date": "2026-12-17", "weekday": 0},
            {"date": "2026-12-17", "weekday": 8},
            {"date": "2026-12-17", "weekday": "x"},
            {"date": "2026/12/17", "weekday": 1},
            {"date": "2027-12-17", "weekday": 1},       # 超出 120 天
            {"weekday": 1},
        ):
            res = self.cmd("reschedule", args)[0]
            self.assertFalse(res["ok"], (args, res))
            self.assertEqual(res["t"], "res")
        self.assertEqual(self.app.configs.schedule.reschedule_day, {})

    def test_reschedule_today_discards_picker_swap_first(self):
        # 先换课（会设置 picker = 周三）
        swap = self.cmd("swap", {"a": "wed_1", "b": "wed_2"})[0]
        self.assertTrue(swap["ok"], swap)
        self.assertTrue(swap["state"]["today"]["temporary"])
        # 再把今天调休成周一：应先撤销临时换课，否则 class_swap 会盖过调休
        res = self.cmd("reschedule", {"date": "2026-12-16", "weekday": 1})[0]
        self.assertTrue(res["ok"], res)
        self.assertIn("已同时撤销", res["message"])
        self.assertEqual(res["state"]["today"]["source"], "reschedule")
        self.assertEqual(self.names(res["state"]), ["语文", "数学", "英语"])
        self.assertFalse(res["state"]["today"]["hasSwaps"])


class SwapTests(HostLogicBase):
    def setUp(self):
        super().setUp()
        self.pair()

    def test_swap_two_entries(self):
        before = self.names()
        res = self.cmd("swap", {"a": "wed_1", "b": "wed_2"})[0]
        self.assertTrue(res["ok"], res)
        self.assertIn("物理", res["message"])
        self.assertIn("化学", res["message"])
        st = res["state"]
        self.assertEqual(self.names(st)[:2], ["化学", "物理"])
        self.assertEqual(before[:2], ["物理", "化学"])
        self.assertTrue(st["today"]["hasSwaps"])
        self.assertTrue(st["today"]["temporary"])
        self.assertEqual(st["today"]["effectiveWeekday"], 3)
        records = self.app.configs.schedule.class_swap["records"]
        self.assertEqual(len(records), 1)
        self.assertEqual(records[0]["type"], "swap")
        self.assertEqual(records[0]["entry_a"], "wed_1")
        # 真实 override 已落到宿主课表模型
        overrides = [o for o in self.app.schedule_manager.schedule.overrides if o.id.startswith("swap_")]
        self.assertTrue(overrides)
        self.assertGreaterEqual(self.saved["plugin"], 1)

    def test_discard_swaps(self):
        self.cmd("swap", {"a": "wed_1", "b": "wed_2"})
        res = self.cmd("discard_swaps")[0]
        self.assertTrue(res["ok"], res)
        self.assertEqual(self.names(res["state"])[:2], ["物理", "化学"])
        self.assertEqual(res["state"]["today"]["source"], "normal")
        self.assertFalse(res["state"]["today"]["temporary"])
        rec = self.cmd("discard_swaps")[0]
        self.assertTrue(rec["ok"])
        self.assertIn("没有", rec["message"])

    def test_swap_after_reschedule_uses_effective_day(self):
        # 今天调休成周一；课表是周一的三节
        self.assertTrue(self.cmd("reschedule", {"date": "2026-12-16", "weekday": 1})[0]["ok"])
        res = self.cmd("swap", {"a": "mon_1", "b": "mon_2"})[0]
        self.assertTrue(res["ok"], res)
        self.assertEqual(self.names(res["state"])[:2], ["数学", "语文"])
        ctx = res["state"]["today"]
        self.assertEqual(ctx["effectiveWeekday"], 1)
        self.assertEqual(ctx["source"], "temporary")
        self.assertEqual(ctx["rescheduledTo"], 1)
        # 撤销换课后回到调休后的周一课表（不是自然周三）
        disc = self.cmd("discard_swaps")[0]
        self.assertEqual(self.names(disc["state"])[:2], ["语文", "数学"])
        self.assertEqual(disc["state"]["today"]["source"], "reschedule")
        self.assertEqual(self.names(disc["state"]), ["语文", "数学", "英语"])

    def test_replace_entry(self):
        res = self.cmd("replace", {"entry": "wed_1", "subject": "s_en"})[0]
        self.assertTrue(res["ok"], res)
        self.assertEqual(self.names(res["state"])[0], "英语")
        self.assertEqual(res["state"]["today"]["entries"][0]["subjectId"], "s_en")
        # 撤销替换
        self.cmd("discard_swaps")
        self.assertEqual(self.names()[0], "物理")

    def test_apply_day(self):
        res = self.cmd("apply_day", {"weekday": 5})[0]
        self.assertTrue(res["ok"], res)
        self.assertEqual(self.names(res["state"]), ["地理", "历史", "政治"])
        self.assertEqual(res["state"]["today"]["effectiveWeekday"], 5)
        self.assertEqual(res["state"]["today"]["source"], "temporary")
        self.assertEqual(res["state"]["today"]["hasSwaps"], False)
        self.assertTrue(res["state"]["today"]["temporary"])
        # 撤销后恢复
        back = self.cmd("discard_swaps")[0]
        self.assertEqual(self.names(back["state"])[:1], ["物理"])
        self.assertEqual(back["state"]["today"]["source"], "normal")

    def test_swap_errors(self):
        bad = [
            {"a": "wed_1", "b": "wed_1"},
            {"a": "wed_1", "b": ""},
            {"a": "wed_1", "b": "not_exist"},
            {"a": "wed_break", "b": "wed_1"},       # break 不在今日课表里
            {"a": "mon_1", "b": "mon_2"},           # 别的日子的条目
            {},
        ]
        for args in bad:
            res = self.cmd("swap", args)[0]
            self.assertFalse(res["ok"], (args, res))
            self.assertTrue(res["message"])
            self.assertEqual(res["id"], 1)
        bad_replace = [
            {"entry": "wed_1", "subject": "nope"},
            {"entry": "nope", "subject": "s_en"},
            {"entry": "wed_1"},
        ]
        for args in bad_replace:
            res = self.cmd("replace", args)[0]
            self.assertFalse(res["ok"], (args, res))
        # 未成功的操作不应写入记录
        self.assertEqual(self.app.configs.schedule.class_swap, {})

    def test_unknown_command_and_bad_args_type(self):
        res = self.cmd("shutdown", {})[0]
        self.assertFalse(res["ok"])
        self.assertIn("不认识", res["message"])
        res = self.svc.handle({"t": "cmd", "id": 9, "cmd": "state", "args": "oops"})[0]
        self.assertTrue(res["ok"], res)
        res = self.cmd("state")[0]
        self.assertTrue(res["ok"])
        self.assertIn("state", res)

    def test_swap_does_not_disturb_other_days(self):
        self.cmd("swap", {"a": "wed_1", "b": "wed_2"})
        self.clock["now"] = datetime(2026, 12, 18, 8, 10)   # 周五
        self.assertEqual(self.names(), ["地理", "历史", "政治"])
        self.assertEqual(self.svc.build_state()["today"]["source"], "normal")


class SessionTests(HostLogicBase):
    def test_requires_pairing(self):
        out = self.hello()
        self.assertEqual(out[0]["t"], "pair_required")
        self.assertEqual(out[0]["reason"], "new_device")
        self.assertFalse(self.svc.authed)
        res = self.cmd("state")[0]
        self.assertFalse(res["ok"])
        self.assertIn("尚未与电脑配对", res["message"])
        res = self.cmd("swap", {"a": "wed_1", "b": "wed_2"})[0]
        self.assertFalse(res["ok"])

    def test_pair_flow_and_relogin(self):
        self.hello()
        wrong = self.svc.handle({"t": "pair", "device": "watch-abc", "name": "OPPO Watch X2", "code": "000000"})[0]
        self.assertEqual(wrong["t"], "pair_fail")
        self.assertIn("还可尝试", wrong["message"])
        token = self.pair()
        self.assertEqual(len(token), 32)
        self.assertTrue(self.svc.authed)
        self.assertEqual(self.config.bound_devices, {"watch-abc": token})
        self.assertEqual(self.config.device_names, {"watch-abc": "OPPO Watch X2"})
        self.assertGreater(self.svc.last_pair_at, 0)
        self.assertEqual(self.svc.last_paired_device_id, "watch-abc")
        self.assertEqual(self.svc.last_paired_device_name, "OPPO Watch X2")
        self.assertGreaterEqual(self.saved["plugin"], 1)
        # 已配对后 hello 带 token
        out = self.svc.handle({"t": "hello", "proto": 1, "device": "watch-abc", "name": "我的表", "token": token})
        self.assertEqual(out[0]["t"], "hello_ok")
        self.assertTrue(out[0]["paired"])
        self.assertEqual(self.config.device_names["watch-abc"], "我的表")
        # 错 token
        out = self.svc.handle({"t": "hello", "proto": 1, "device": "watch-abc", "name": "x", "token": "bad"})
        self.assertEqual(out[0]["t"], "pair_required")
        self.assertEqual(out[0]["reason"], "token_mismatch")
        self.assertFalse(self.svc.authed)
        # 重新输入配对码 → 新 token 覆盖旧 token
        out = self.svc.handle({"t": "pair", "device": "watch-abc", "name": "x", "code": "123456"})[0]
        self.assertEqual(out["t"], "pair_ok")
        self.assertNotEqual(out["token"], token)
        self.assertEqual(self.config.bound_devices["watch-abc"], out["token"])
        # 旧 token 失效
        old = self.svc.handle({"t": "hello", "proto": 1, "device": "watch-abc", "name": "x", "token": token})[0]
        self.assertEqual(old["t"], "pair_required")

    def test_lockout_after_five_failures(self):
        self.hello()
        last = None
        for _ in range(5):
            last = self.svc.handle({"t": "pair", "device": "watch-abc", "name": "x", "code": "999999"})[0]
        self.assertIn("锁定", last["message"])
        # 锁定期内即使配对码正确也拒绝
        ok = self.svc.handle({"t": "pair", "device": "watch-abc", "name": "x", "code": "123456"})[0]
        self.assertEqual(ok["t"], "pair_fail")
        self.assertIn("秒后重试", ok["message"])
        self.assertFalse(self.svc.authed)

    def test_devices_isolated(self):
        token_a = self.pair()
        # 另一台设备用自己的配对码绑定
        out = self.svc.handle({"t": "pair", "device": "watch-two", "name": "另一块表", "code": "123456"})[0]
        self.assertEqual(out["t"], "pair_ok")
        token_b = out["token"]
        self.assertNotEqual(token_a, token_b)
        out = self.svc.handle({"t": "hello", "proto": 1, "device": "watch-two", "name": "另一块表", "token": token_a})
        self.assertEqual(out[0]["t"], "pair_required")
        out = self.svc.handle({"t": "hello", "proto": 1, "device": "watch-two", "name": "另一块表", "token": token_b})
        self.assertEqual(out[0]["t"], "hello_ok")

    def test_bound_limit(self):
        bound = {f"dev-{i}": f"tok-{i}" for i in range(8)}
        self.config.bound_devices = bound
        out = self.svc.handle({"t": "pair", "device": "dev-new", "name": "new", "code": "123456"})[0]
        self.assertEqual(out["t"], "pair_fail")
        self.assertIn("最多绑定", out["message"])
        # 已有设备重新配对不受限
        out = self.svc.handle({"t": "pair", "device": "dev-0", "name": "old", "code": "123456"})[0]
        self.assertEqual(out["t"], "pair_ok")

    def test_proto_and_bad_hello(self):
        out = self.svc.handle({"t": "hello", "proto": 99, "device": "watch-abc"})[0]
        self.assertEqual(out["t"], "hello_fail")
        out = self.svc.handle({"t": "hello", "proto": 1, "device": "bad id with spaces"})[0]
        self.assertEqual(out["t"], "hello_fail")
        self.assertEqual(self.svc.handle({"t": "ping"}), [{"t": "pong", "now": "2026-12-16T08:20:00"}])
        self.assertEqual(self.svc.handle({"t": "pong"}), [])
        self.assertEqual(self.svc.handle({"t": "what"})[0]["t"], "error")
        self.assertEqual(self.svc.handle("not a dict")[0]["t"], "error")

    def test_reset_session(self):
        token = self.pair()
        self.assertTrue(self.svc.authed)
        self.svc.reset_session()
        self.assertFalse(self.svc.authed)
        self.assertFalse(self.svc.connected)
        res = self.cmd("state")[0]
        self.assertFalse(res["ok"])
        # 重连 hello 带 token 恢复
        out = self.svc.handle({"t": "hello", "proto": 1, "device": "watch-abc", "name": "OPPO Watch X2", "token": token})
        self.assertEqual(out[0]["t"], "hello_ok")
        self.assertTrue(self.svc.authed)

    def test_generate_pair_code(self):
        for _ in range(20):
            code = generate_pair_code()
            self.assertEqual(len(code), 6)
            self.assertTrue(code.isdigit())


class TitleAfterChangeTests(HostLogicBase):
    """条目自带 title、原课表又带同名 override 时（真实课表常见），换课/替换后的显示名必须跟随新科目。"""

    def _make_titled(self):
        from _bootstrap import install_host_stubs
        model, _, _ = install_host_stubs()
        sched = self.app.schedule_manager.schedule
        wed = next(d for d in sched.days if d.id == "d_wed")
        for e in wed.entries:
            if e.id == "wed_1":
                e.subjectId = "s_phy"
                e.title = "物理自习"
            elif e.id == "wed_2":
                e.subjectId = "s_chem"
                e.title = "化学测验"
        # 模拟导入课表自带的 override（subjectId 与 title 都存在，所以宿主不会自动清掉 title）
        sched.overrides.append(model.Timetable(id="orig1", entryId="wed_1", dayOfWeek=[3], weeks="all",
                                               subjectId="s_phy", title="物理自习"))
        sched.overrides.append(model.Timetable(id="orig2", entryId="wed_2", dayOfWeek=[3], weeks="all",
                                               subjectId="s_chem", title="化学测验"))

    def test_base_title_still_shown_without_changes(self):
        self._make_titled()
        st = self.svc.build_state()
        self.assertEqual(self.names(st)[:2], ["物理自习", "化学测验"])   # 没换课时标题应当保留

    def test_replace_ignores_stale_title(self):
        self._make_titled()
        self.pair()
        res = self.cmd("replace", {"entry": "wed_2", "subject": "s_phy"})[0]
        self.assertTrue(res["ok"], res)
        e = res["state"]["today"]["entries"][1]
        self.assertEqual(e["subjectId"], "s_phy")
        self.assertEqual(e["subjectName"], "物理")
        self.assertEqual(e["title"], "")
        self.assertEqual(e["name"], "物理")
        self.assertEqual(e["color"], "#ffb74d")
        self.assertEqual(self.names(res["state"])[:2], ["物理自习", "物理"])

    def test_two_replaces_in_a_row_keep_both_names_consistent(self):
        self._make_titled()
        self.pair()
        self.assertTrue(self.cmd("replace", {"entry": "wed_1", "subject": "s_en"})[0]["ok"])
        res = self.cmd("replace", {"entry": "wed_2", "subject": "s_phy"})[0]
        self.assertTrue(res["ok"], res)
        entries = res["state"]["today"]["entries"]
        # 第二次替换时宿主会重新投射整日快照，不能把第一次的旧标题带回来
        self.assertEqual([e["name"] for e in entries[:2]], ["英语", "物理"])
        self.assertEqual([e["color"] for e in entries[:2]], ["#81c784", "#ffb74d"])
        self.assertEqual([e["title"] for e in entries[:2]], ["", ""])
        self.assertEqual(entries[0]["subjectId"], "s_en")
        self.assertEqual(entries[1]["subjectId"], "s_phy")

    def test_swap_titles_follow_new_subject(self):
        self._make_titled()
        self.pair()
        res = self.cmd("swap", {"a": "wed_1", "b": "wed_2"})[0]
        self.assertTrue(res["ok"], res)
        entries = res["state"]["today"]["entries"]
        self.assertEqual([e["name"] for e in entries[:2]], ["化学", "物理"])
        self.assertEqual([e["color"] for e in entries[:2]], ["#ba68c8", "#ffb74d"])
        self.assertEqual([e["subjectId"] for e in entries[:2]], ["s_chem", "s_phy"])


class MultiHostTests(unittest.TestCase):
    """一台手表可以同时记住多台电脑：每台电脑独立 hostId / token / 绑定表；解绑只影响本机。"""

    def setUp(self):
        self.app_a = build_app()
        self.app_b = build_app()
        self.cfg_a = FakeConfig()
        self.cfg_b = FakeConfig()
        self.svc_a = HostService(self.app_a, self.cfg_a, plugin_version="0.1.0-test", clock=lambda: T0, host_name="HOME-PC")
        self.svc_b = HostService(self.app_b, self.cfg_b, plugin_version="0.1.0-test", clock=lambda: T0, host_name="SCHOOL-PC")

    def _hello(self, svc, token="", host_id=None):
        msg = {"t": "hello", "proto": 1, "device": "watch-abc", "name": "OPPO Watch X2", "token": token}
        if host_id is not None:
            msg["hostId"] = host_id
        return svc.handle(msg)[0]

    def _pair(self, svc, code="123456"):
        out = svc.handle({"t": "pair", "proto": 1, "device": "watch-abc", "name": "OPPO Watch X2", "code": code})[0]
        self.assertEqual(out["t"], "pair_ok", out)
        return out

    def test_host_ids_are_stable_and_announced(self):
        self.assertTrue(self.svc_a.host_id and len(self.svc_a.host_id) == 16)
        self.assertNotEqual(self.svc_a.host_id, self.svc_b.host_id)
        self.assertEqual(self.cfg_a.host_id, self.svc_a.host_id)
        w = self.svc_a.welcome_message()
        self.assertEqual(w["t"], "welcome")
        self.assertEqual(w["hostId"], self.svc_a.host_id)
        self.assertEqual(w["host"], "HOME-PC")
        self.assertEqual(w["proto"], 1)
        out = self._hello(self.svc_a)
        self.assertEqual(out["t"], "pair_required")
        self.assertEqual(out["hostId"], self.svc_a.host_id)
        ok = self._pair(self.svc_a)
        self.assertEqual(ok["hostId"], self.svc_a.host_id)
        # 重新创建 HostService（模拟电脑端重启）后 hostId 不变
        again = HostService(self.app_a, self.cfg_a, host_name="HOME-PC")
        self.assertEqual(again.host_id, self.svc_a.host_id)

    def test_two_computers_get_independent_tokens(self):
        a = self._pair(self.svc_a)["token"]
        b = self._pair(self.svc_b)["token"]
        self.assertNotEqual(a, b)
        self.assertEqual(self.cfg_a.bound_devices, {"watch-abc": a})
        self.assertEqual(self.cfg_b.bound_devices, {"watch-abc": b})
        # 手表拿着家里电脑的 token 找班里电脑：hostId 不同 → 不能认证
        out = self._hello(self.svc_b, token=a, host_id=self.svc_a.host_id)
        self.assertEqual(out["t"], "pair_required")
        # 各自正确的 hostId + token 正常通过
        self.assertEqual(self._hello(self.svc_a, token=a, host_id=self.svc_a.host_id)["t"], "hello_ok")
        self.assertEqual(self._hello(self.svc_b, token=b, host_id=self.svc_b.host_id)["t"], "hello_ok")
        # 即使 hostId 对得上，拿另一台的 token 也不行
        self.assertEqual(self._hello(self.svc_a, token=b, host_id=self.svc_a.host_id)["t"], "pair_required")

    def test_legacy_hello_without_hostid_still_works(self):
        a = self._pair(self.svc_a)["token"]
        # 旧版手表只发 token、不带 hostId
        out = self._hello(self.svc_a, token=a)
        self.assertEqual(out["t"], "hello_ok")
        self.assertEqual(out["hostId"], self.svc_a.host_id)

    def test_unpair_only_removes_current_computer(self):
        a = self._pair(self.svc_a)["token"]
        b = self._pair(self.svc_b)["token"]
        self.assertTrue(self.svc_b.authed)
        out = self.svc_b.handle({"t": "unpair", "proto": 1, "device": "watch-abc", "hostId": self.svc_b.host_id})[0]
        self.assertEqual(out["t"], "unpair_ok")
        self.assertFalse(self.svc_b.authed)
        self.assertEqual(self.cfg_b.bound_devices, {})
        self.assertEqual(self.cfg_b.device_names, {})
        # 班里电脑的记录删了，家里电脑的绑定仍完好
        self.assertEqual(self.cfg_a.bound_devices, {"watch-abc": a})
        self.assertEqual(self._hello(self.svc_a, token=a, host_id=self.svc_a.host_id)["t"], "hello_ok")
        out = self._hello(self.svc_b, token=b, host_id=self.svc_b.host_id)
        self.assertEqual(out["t"], "pair_required")
        self.assertEqual(out["reason"], "new_device")

    def test_unpair_requires_auth_and_saves(self):
        before = self.svc_a._save
        calls = []
        self.svc_a._save = lambda: calls.append(1)
        out = self.svc_a.handle({"t": "unpair", "device": "watch-abc"})[0]
        self.assertEqual(out["t"], "unpair_fail")
        self._pair(self.svc_a)
        self.svc_a.handle({"t": "hello", "proto": 1, "device": "watch-abc", "name": "OPPO Watch X2",
                           "token": self.cfg_a.bound_devices["watch-abc"], "hostId": self.svc_a.host_id})
        n = len(calls)
        out = self.svc_a.handle({"t": "unpair", "device": "watch-abc"})[0]
        self.assertEqual(out["t"], "unpair_ok")
        self.assertGreater(len(calls), n)


if __name__ == "__main__":
    unittest.main()