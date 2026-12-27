# -*- coding: utf-8 -*-
"""测试引导：只加载 CW2 宿主里与课表相关的真实模块（不启动 Qt / 主程序）。

宿主 src/core/__init__.py 会拉起整个 AppCentral，测试里用轻量包壳绕开它，
但仍然加载真实的 schedule.model / schedule.service / schedule.swapper，
保证换课、调休与 override 的断言走的是宿主本体的逻辑。
"""
from __future__ import annotations

import importlib
import importlib.util
import os
import sys
import types
from datetime import datetime
from pathlib import Path
from types import SimpleNamespace

HERE = Path(__file__).resolve().parent
PLUGIN_DIR = HERE.parent
HOST_REPO = Path(os.environ.get("CW2_HOST_REPO", r"F:\A开发\Class Widgets 2 开发\Class-Widgets-2-Kryon-Maintained"))

if str(PLUGIN_DIR) not in sys.path:
    sys.path.insert(0, str(PLUGIN_DIR))


def _load_real(module_name: str, rel_path: str):
    spec = importlib.util.spec_from_file_location(module_name, str(HOST_REPO / rel_path))
    module = importlib.util.module_from_spec(spec)
    sys.modules[module_name] = module
    spec.loader.exec_module(module)
    return module


def install_host_stubs():
    """构造最小 src.* 包壳并加载宿主真实课表模块；返回 (model, service, swapper)。"""
    if "src.core.schedule.swapper" in sys.modules:
        return (sys.modules["src.core.schedule.model"], sys.modules["src.core.schedule.service"],
                sys.modules["src.core.schedule.swapper"])

    src_pkg = types.ModuleType("src")
    src_pkg.__path__ = [str(HOST_REPO / "src")]
    src_pkg.__version__ = "2.0.0.dev31546377.test"
    src_pkg.__SCHEDULE_SCHEMA_VERSION__ = 1
    sys.modules["src"] = src_pkg

    for name, rel in [("src.core", "src/core"), ("src.core.schedule", "src/core/schedule"),
                      ("src.core.utils", "src/core/utils")]:
        pkg = types.ModuleType(name)
        pkg.__path__ = [str(HOST_REPO / rel)]
        sys.modules[name] = pkg

    calc = _load_real("src.core.utils.calculator", "src/core/utils/calculator.py")
    utils_pkg = sys.modules["src.core.utils"]
    utils_pkg.get_week_number = calc.get_week_number
    utils_pkg.get_cycle_week = calc.get_cycle_week
    utils_pkg.generate_id = lambda prefix="id": f"{prefix}_" + os.urandom(8).hex()

    model = _load_real("src.core.schedule.model", "src/core/schedule/model.py")
    service = _load_real("src.core.schedule.service", "src/core/schedule/service.py")
    swapper = _load_real("src.core.schedule.swapper", "src/core/schedule/swapper.py")
    # 宿主的 ClassSwapManager 内部用 datetime.now() 写 class_swap.date / timestamp。
    # 测试用固定日期（2026-12-16）而不是系统今天，所以把 swapper 里的 datetime 换成可冻结的。
    swapper.datetime = FrozenDateTime
    return model, service, swapper


class FrozenDateTime(datetime):
    """可冻结的 datetime：swapper.datetime.now() 返回 current。"""

    current = datetime(2026, 12, 16, 8, 20)

    @classmethod
    def now(cls, tz=None):
        return cls.current


# ── 轻量 AppCentral 替身 ────────────────────────────────────────

class StubConfigs:
    """复刻宿主 ConfigManager 对 schedule.reschedule_day / class_swap 的 set 行为。"""

    def __init__(self):
        self.schedule = SimpleNamespace(
            reschedule_day={},
            class_swap={},
            time_offset=0,
            current_schedule="default",
            preparation_time=2,
        )
        self.save_count = 0

    def set(self, key: str, value):
        keys = key.split(".")
        cfg = self
        for part in keys[:-1]:
            cfg = getattr(cfg, part)
        last = keys[-1]
        if isinstance(cfg, dict):
            cfg[last] = value
        else:
            setattr(cfg, last, value)

    def save(self) -> bool:
        self.save_count += 1
        return True


class StubRuntime:
    def __init__(self, app):
        self.app = app
        self.refresh_count = 0

    def refresh(self, schedule=None):
        self.refresh_count += 1


class StubScheduleManager:
    def __init__(self, schedule):
        self.schedule = schedule
        self.readonly = False

    def modify(self, schedule):
        self.schedule = schedule
        return True


class StubApp:
    def __init__(self, schedule):
        self.configs = StubConfigs()
        self.schedule_manager = StubScheduleManager(schedule)
        self.runtime = StubRuntime(self)
        self.update_count = 0
        self._swap_manager = None

    def update(self):
        self.update_count += 1
        self.runtime.refresh()
        if self._swap_manager is not None:
            # 换课管理器 updated 信号在宿主里连到 AppCentral.update；这里等价处理
            pass

    @property
    def classSwapManager(self):
        return self._swap_manager


def build_app(now: datetime = datetime(2026, 12, 16, 8, 20)):
    """两天轮换的测试课表（2026-12-07 为第 1 周；2026-12-16 周三属于第 2 周）。"""
    model, service, swapper = install_host_stubs()
    S = model.Subject
    E = model.Entry
    T = model.Timeline
    subjects = [
        S(id="s_cn", name="语文", color="#e57373", teacher="张老师", location="A101"),
        S(id="s_math", name="数学", color="#64b5f6", teacher="李老师", location="A102"),
        S(id="s_en", name="英语", color="#81c784", teacher="王老师", location="A103"),
        S(id="s_phy", name="物理", color="#ffb74d", teacher="赵老师", location="B201"),
        S(id="s_chem", name="化学", color="#ba68c8", teacher="周老师", location="B202"),
        S(id="s_bio", name="生物", color="#4db6ac", teacher="吴老师", location="B203"),
        S(id="s_geo", name="地理", color="#a1887f", teacher="郑老师", location="C301"),
        S(id="s_hist", name="历史", color="#90a4ae", teacher="钱老师", location="C302"),
        S(id="s_pol", name="政治", color="#f06292", teacher="孙老师", location="C303"),
    ]

    def cls(eid, start, end, sid, title=None):
        return E(id=eid, type=model.EntryType.CLASS, startTime=start, endTime=end, subjectId=sid, title=title)

    days = [
        T(id="d_mon", dayOfWeek=[1], weeks="all", entries=[
            cls("mon_1", "08:00", "08:45", "s_cn"),
            cls("mon_2", "09:00", "09:45", "s_math"),
            cls("mon_3", "10:00", "10:45", "s_en"),
        ]),
        T(id="d_wed", dayOfWeek=[3], weeks="all", entries=[
            cls("wed_1", "08:00", "08:45", "s_phy"),
            E(id="wed_break", type=model.EntryType.BREAK, startTime="08:45", endTime="08:55"),
            cls("wed_2", "09:00", "09:45", "s_chem"),
            cls("wed_3", "10:00", "10:45", "s_bio"),
            E(id="wed_act", type=model.EntryType.ACTIVITY, startTime="11:00", endTime="11:20", title="眼保健操"),
        ]),
        T(id="d_fri", dayOfWeek=[5], weeks="all", entries=[
            cls("fri_1", "08:00", "08:45", "s_geo"),
            cls("fri_2", "09:00", "09:45", "s_hist"),
            cls("fri_3", "10:00", "10:45", "s_pol"),
        ]),
        # 只在第 2 周生效的周三加课：验证 weeks 规则仍由宿主处理
        T(id="d_wed_even", dayOfWeek=[3], weeks=2, entries=[
            cls("wed_even_4", "14:00", "14:45", "s_en", title="英语听说"),
        ]),
    ]
    schedule = model.ScheduleData(
        meta=model.MetaInfo(id="meta_test", maxWeekCycle=2, startDate="2026-12-07"),
        subjects=subjects,
        days=days,
        overrides=[],
    )
    FrozenDateTime.current = now
    app = StubApp(schedule)
    app._swap_manager = swapper.ClassSwapManager(app)
    return app
