# -*- coding: utf-8 -*-
"""电脑端业务处理：配对、鉴权、今日课表快照、换课 / 调休命令。

这个类不依赖 Qt 与 bleak：
  - 输入是手表经 BLE 发来的 JSON 消息（dict）
  - 输出是要回给手表的消息列表（dict）
  - 读写宿主（cw2 AppCentral）都发生在调用线程；主线里由 Qt 主线程轮询队列来调用，
    因此与宿主的模型/配置访问保持在主线程。

换课与调休全部复用 Class Widgets 2 宿主自己的 ClassSwapManager 与
configs.schedule.reschedule_day，保证与电脑端「换课」「调休」窗口的结果一致。
"""
from __future__ import annotations

import hmac
import logging
import os
import secrets
import time
from datetime import date, datetime, timedelta
from typing import Any, Callable, Optional

from .protocol import PROTOCOL_VERSION
from .state import (
    build_state,
    effective_context,
    export_timetable,
    read_reschedule_map,
    weekday_name,
)

log = logging.getLogger("cw2watch.host")

MAX_BOUND_DEVICES = 8
PAIR_MAX_FAILS = 5
PAIR_LOCK_SECONDS = 60
MAX_RESCHEDULE_DAYS = 120
DEVICE_ID_MAX_LEN = 64


class HostError(Exception):
    """可以直接展示给手表用户的中文错误。"""


def generate_pair_code() -> str:
    """生成 6 位数字配对码。"""
    return f"{secrets.randbelow(1_000_000):06d}"


def _valid_device_id(value: Any) -> str:
    text = str(value or "").strip()
    if not text or len(text) > DEVICE_ID_MAX_LEN:
        return ""
    if any(not (ch.isalnum() or ch in "-_.:") for ch in text):
        return ""
    return text


class HostService:
    def __init__(self, app, config, *, plugin_version: str = "0.1.0",
                 save: Optional[Callable[[], Any]] = None,
                 clock: Optional[Callable[[], datetime]] = None,
                 host_name: Optional[str] = None) -> None:
        self.app = app
        self.config = config
        self.plugin_version = plugin_version
        self._save = save
        self._clock = clock or datetime.now
        self.host_name = host_name or self._hostname()
        # 本机插件实例的稳定标识：手表按 hostId 分别保存多台电脑的配对 token。
        host_id = str(getattr(self.config, "host_id", "") or "").strip()
        if not host_id:
            host_id = secrets.token_hex(8)
            try:
                self.config.host_id = host_id
            except Exception:
                pass
            self._persist()
        self.host_id = host_id

        # 当前 BLE 会话（同一时刻电脑只连一块手表）
        self.device_id = ""
        self.device_name = ""
        self.authed = False
        self.last_seen: Optional[float] = None
        self._pair_failures = 0
        self._pair_locked_until = 0.0
        self.commands_handled = 0
        # 最近一次配对成功事件（供设置页「添加设备」独立窗口轮询绑定结果）
        self.last_pair_at = 0.0
        self.last_paired_device_id = ""
        self.last_paired_device_name = ""

    # ── 基础工具 ────────────────────────────────────────────

    @staticmethod
    def _hostname() -> str:
        import socket
        try:
            return socket.gethostname() or "PC"
        except Exception:
            return "PC"

    def _bound(self) -> dict[str, str]:
        data = getattr(self.config, "bound_devices", None)
        return data if isinstance(data, dict) else {}

    def _device_names(self) -> dict[str, str]:
        data = getattr(self.config, "device_names", None)
        return data if isinstance(data, dict) else {}

    def _offset_now(self) -> datetime:
        now = self._clock()
        try:
            offset = int(getattr(self.app.configs.schedule, "time_offset", 0) or 0)
        except Exception:
            offset = 0
        return now + timedelta(seconds=offset)

    def _host_info(self) -> dict[str, Any]:
        return {"host": self.host_name, "hostVersion": self.plugin_version,
                "app": "Class Widgets 2", "protocol": PROTOCOL_VERSION,
                "hostId": self.host_id}

    def welcome_message(self) -> dict[str, Any]:
        """BLE 订阅建立后电脑端先发的欢迎帧：告诉手表「现在连的是哪台电脑」。

        手表按 hostId 选用对应的 token（多台电脑各自一份），没有 welcome 的旧版电脑
        则由手表在短暂等待后回退到旧的单 token hello。
        """
        return {"t": "welcome", "proto": PROTOCOL_VERSION, **self._host_info()}

    def _persist(self) -> None:
        if self._save is not None:
            try:
                self._save()
            except Exception:
                log.exception("保存插件配置失败")

    def _save_host_config(self) -> None:
        try:
            self.app.configs.save()
        except Exception:
            log.exception("保存 CW2 配置失败")

    def _refresh_runtime(self) -> None:
        """让电脑端组件立即按新的调休/换课重算。"""
        try:
            update = getattr(self.app, "update", None)
            if callable(update):
                update()
                return
            runtime = getattr(self.app, "runtime", None)
            if runtime is not None:
                runtime.refresh()
        except Exception:
            log.exception("刷新课表运行态失败")

    def _swap_manager(self):
        manager = getattr(self.app, "classSwapManager", None)
        if manager is None:
            manager = getattr(self.app, "_class_swap_manager", None)
        return manager

    def build_state(self) -> dict[str, Any]:
        return build_state(self.app, self.config, self.plugin_version, now=self._clock(),
                           host_name=self.host_name)

    # ── 会话 ─────────────────────────────────────────────────

    def reset_session(self) -> None:
        """BLE 断开时调用。"""
        self.device_id = ""
        self.device_name = ""
        self.authed = False
        self.last_seen = None

    @property
    def connected(self) -> bool:
        return bool(self.device_id)

    def status(self) -> dict[str, Any]:
        return {
            "connected": self.connected,
            "authed": self.authed,
            "deviceId": self.device_id,
            "deviceName": self.device_name,
            "commands": self.commands_handled,
        }

    # ── 消息入口 ─────────────────────────────────────────────

    def handle(self, msg: dict[str, Any]) -> list[dict[str, Any]]:
        """处理一条手表消息，返回要回给手表的消息列表。"""
        if not isinstance(msg, dict):
            return [{"t": "error", "message": "消息格式错误"}]
        kind = str(msg.get("t") or "")
        try:
            if kind == "hello":
                return self._on_hello(msg)
            if kind == "pair":
                return self._on_pair(msg)
            if kind == "unpair":
                return self._on_unpair(msg)
            if kind == "cmd":
                return self._on_cmd(msg)
            if kind == "ping":
                return [{"t": "pong", "now": self._clock().isoformat(timespec="seconds")}]
            if kind == "pong":
                return []
            return [{"t": "error", "message": f"未知消息类型: {kind[:24]}"}]
        except Exception as exc:  # noqa: BLE001 - 桥接层不能崩溃
            log.exception("处理手表消息失败: %r", kind)
            if kind == "cmd":
                return [{"t": "res", "id": msg.get("id"), "ok": False,
                         "message": f"电脑端处理失败: {exc.__class__.__name__}"}]
            return [{"t": "error", "message": f"电脑端处理失败: {exc.__class__.__name__}"}]

    def _valid_proto(self, msg: dict[str, Any]) -> bool:
        proto = msg.get("proto")
        return proto is None or proto == PROTOCOL_VERSION

    def _on_hello(self, msg: dict[str, Any]) -> list[dict[str, Any]]:
        if not self._valid_proto(msg):
            return [{"t": "hello_fail", "message": "协议版本不兼容，请同时更新电脑插件与手表端应用"}]
        device_id = _valid_device_id(msg.get("device"))
        if not device_id:
            return [{"t": "hello_fail", "message": "设备标识无效"}]
        name = str(msg.get("name") or "手表")[:48]
        token = str(msg.get("token") or "")
        self.device_id = device_id
        self.device_name = name
        self.last_seen = time.time()
        # 新版手表 hello 会带上它以为在对话的 hostId；对不上号时不能拿那台电脑的 token 来认证
        claimed_host = str(msg.get("hostId") or "")
        if claimed_host and claimed_host != self.host_id:
            token = ""
        expected = self._bound().get(device_id)
        if expected and hmac.compare_digest(token, str(expected)):
            self.authed = True
            names = dict(self._device_names())
            if names.get(device_id) != name:
                names[device_id] = name
                self.config.device_names = names
                self._persist()
            return [{"t": "hello_ok", "proto": PROTOCOL_VERSION, "paired": True,
                     "token": expected, **self._host_info()}]
        self.authed = False
        reason = "token_mismatch" if expected else "new_device"
        return [{"t": "pair_required", "proto": PROTOCOL_VERSION, "reason": reason,
                 **self._host_info()}]

    def _on_pair(self, msg: dict[str, Any]) -> list[dict[str, Any]]:
        if not self._valid_proto(msg):
            return [{"t": "pair_fail", "message": "协议版本不兼容"}]
        device_id = _valid_device_id(msg.get("device")) or self.device_id
        if not device_id:
            return [{"t": "pair_fail", "message": "缺少设备标识"}]
        name = str(msg.get("name") or self.device_name or "手表")[:48]
        now_mono = time.monotonic()
        if now_mono < self._pair_locked_until:
            remain = int(self._pair_locked_until - now_mono) + 1
            return [{"t": "pair_fail", "message": f"尝试次数过多，请 {remain} 秒后重试"}]
        code = str(msg.get("code") or "").strip()
        expected_code = str(getattr(self.config, "pair_code", "") or "")
        if not expected_code or not hmac.compare_digest(code, expected_code):
            self._pair_failures += 1
            if self._pair_failures >= PAIR_MAX_FAILS:
                self._pair_locked_until = now_mono + PAIR_LOCK_SECONDS
                self._pair_failures = 0
                return [{"t": "pair_fail", "message": "配对码错误次数过多，已锁定 60 秒"}]
            remain = PAIR_MAX_FAILS - self._pair_failures
            return [{"t": "pair_fail", "message": f"配对码错误，还可尝试 {remain} 次"}]

        bound = dict(self._bound())
        if device_id not in bound and len(bound) >= MAX_BOUND_DEVICES:
            return [{"t": "pair_fail", "message": f"最多绑定 {MAX_BOUND_DEVICES} 台设备，请先在电脑端解绑旧设备"}]
        token = secrets.token_hex(16)
        bound[device_id] = token
        names = dict(self._device_names())
        names[device_id] = name
        self.config.bound_devices = bound
        self.config.device_names = names
        self._pair_failures = 0
        self.device_id = device_id
        self.device_name = name
        self.authed = True
        self.last_seen = time.time()
        self._persist()
        self.last_pair_at = time.time()
        self.last_paired_device_id = device_id
        self.last_paired_device_name = name
        log.info("遥控端已配对: %s (%s)", name, device_id)
        return [{"t": "pair_ok", "proto": PROTOCOL_VERSION, "token": token, **self._host_info()}]

    def _on_unpair(self, msg: dict[str, Any]) -> list[dict[str, Any]]:
        """手表端点了「解除绑定」：电脑端也删除这台设备的绑定记录，做真正的双向解绑。"""
        if not self.authed:
            return [{"t": "unpair_fail", "message": "尚未与电脑配对"}]
        device_id = self.device_id
        bound = dict(self._bound())
        bound.pop(device_id, None)
        names = dict(self._device_names())
        names.pop(device_id, None)
        self.config.bound_devices = bound
        self.config.device_names = names
        self.authed = False
        self._pair_failures = 0
        self._persist()
        log.info("手表已解除绑定: %s (%s)", self.device_name, device_id)
        return [{"t": "unpair_ok", "hostId": self.host_id}]

    # ── 命令 ─────────────────────────────────────────────────

    def _on_cmd(self, msg: dict[str, Any]) -> list[dict[str, Any]]:
        req_id = msg.get("id")
        if not self.authed:
            return [{"t": "res", "id": req_id, "ok": False, "message": "尚未与电脑配对，请先输入配对码"}]
        name = str(msg.get("cmd") or "")
        args = msg.get("args")
        if not isinstance(args, dict):
            args = {}
        self.last_seen = time.time()
        self.commands_handled += 1
        try:
            handler = getattr(self, "_cmd_" + name, None)
            if handler is None or name.startswith("_"):
                raise HostError(f"电脑端不认识这个操作: {name[:32]}")
            message = handler(args)
            response: dict[str, Any] = {"t": "res", "id": req_id, "ok": True, "message": message or "完成",
                                        "state": self.build_state()}
            if name == "export_schedule":
                timetable = export_timetable(self.app)
                if timetable is not None:
                    response["timetable"] = timetable
            return [response]
        except HostError as exc:
            return self._error_response(req_id, str(exc))
        except (TypeError, ValueError, KeyError) as exc:
            log.warning("命令 %s 参数错误: %s", name, exc)
            return self._error_response(req_id, f"参数错误: {exc}")
        except Exception as exc:  # noqa: BLE001
            log.exception("命令 %s 执行失败", name)
            return self._error_response(req_id, f"电脑端执行失败: {exc.__class__.__name__}")

    def _error_response(self, req_id: Any, message: str) -> list[dict[str, Any]]:
        response: dict[str, Any] = {"t": "res", "id": req_id, "ok": False, "message": message}
        try:
            response["state"] = self.build_state()
        except Exception:
            pass
        return [response]

    def _today_entries(self, state: dict[str, Any]) -> list[dict[str, Any]]:
        return list(((state.get("today") or {}).get("entries")) or [])

    def _command_context(self, state: dict[str, Any]) -> dict[str, Any]:
        return effective_context(self.app, self._offset_now())

    @staticmethod
    def _parse_weekday(value: Any) -> int:
        try:
            weekday = int(value)
        except (TypeError, ValueError):
            raise HostError("请选择星期几")
        if not 1 <= weekday <= 7:
            raise HostError("星期几必须在 1 到 7 之间")
        return weekday

    @staticmethod
    def _parse_date(value: Any) -> str:
        text = str(value or "").strip()
        try:
            parsed = date.fromisoformat(text)
        except ValueError:
            raise HostError("日期格式应为 YYYY-MM-DD")
        if parsed.strftime("%Y-%m-%d") != text:
            raise HostError("日期格式应为 YYYY-MM-DD")
        return text

    # ── 各命令实现 ───────────────────────────────────────────


    # ── 翻页笔 / 导出课表（独立 CW2） ─────────────────────────
    def _cmd_flip_page(self, args: dict[str, Any]) -> str:
        """把翻页笔按键注入当前前台窗口（仅 Windows；使用 user32.keybd_event）。"""
        action = str(args.get("action") or "").strip().lower()
        if action in ("next", "pagedown", "下一页", "下一张"):
            vk, label = 0x22, "下一页"
        elif action in ("prev", "pageup", "previous", "上一页", "上一张"):
            vk, label = 0x21, "上一页"
        elif action in ("fullscreen", "f5"):
            vk, label = 0x74, "全屏（F5）"
        elif action in ("esc", "exit"):
            vk, label = 0x1B, "退出（Esc）"
        elif action in ("play", "space"):
            vk, label = 0x20, "播放/暂停（空格）"
        else:
            raise HostError("未知的翻页动作")
        if os.name != "nt":
            raise HostError("翻页笔目前只支持 Windows 电脑")
        try:
            import ctypes
            user32 = ctypes.windll.user32
            user32.keybd_event(vk, 0, 0, 0)
            user32.keybd_event(vk, 0, 2, 0)
        except Exception as exc:  # noqa: BLE001
            raise HostError(f"发送按键失败: {exc.__class__.__name__}")
        return "已发送：" + label

    def _cmd_export_schedule(self, args: dict[str, Any]) -> str:
        timetable = export_timetable(self.app)
        if timetable is None:
            raise HostError("电脑端当前没有已加载的课表")
        return "已导出课表：" + (timetable.get("name") or "当前课表")

    def _cmd_state(self, args: dict[str, Any]) -> str:
        return "已同步"

    def _cmd_refresh(self, args: dict[str, Any]) -> str:
        self._refresh_runtime()
        return "已重新同步"

    def _cmd_swap(self, args: dict[str, Any]) -> str:
        entry_a = str(args.get("a") or "")
        entry_b = str(args.get("b") or "")
        if not entry_a or not entry_b:
            raise HostError("请选择两节课")
        if entry_a == entry_b:
            raise HostError("请选择两节不同的课")
        state = self.build_state()
        entries = self._today_entries(state)
        by_id = {e["id"]: e for e in entries}
        if entry_a not in by_id or entry_b not in by_id:
            raise HostError("所选课程已不在今日课表中，请刷新后重试")
        manager = self._swap_manager()
        if manager is None:
            raise HostError("当前 Class Widgets 2 不支持换课功能")
        ctx = self._command_context(state)
        ok = bool(manager.swapTwoEntries(entry_a, entry_b, ctx["day"], ctx["week"]))
        if not ok:
            raise HostError("换课失败：宿主拒绝了这次操作")
        self._save_host_config()
        self._refresh_runtime()
        return f"已互换「{by_id[entry_a]['name']}」与「{by_id[entry_b]['name']}」"

    def _cmd_replace(self, args: dict[str, Any]) -> str:
        entry_id = str(args.get("entry") or "")
        subject_id = str(args.get("subject") or "")
        if not entry_id or not subject_id:
            raise HostError("请选择要替换的课程与科目")
        state = self.build_state()
        by_id = {e["id"]: e for e in self._today_entries(state)}
        if entry_id not in by_id:
            raise HostError("所选课程已不在今日课表中，请刷新后重试")
        subjects = {s["id"]: s for s in state.get("subjects") or []}
        if subject_id not in subjects:
            raise HostError("所选科目不存在")
        manager = self._swap_manager()
        if manager is None:
            raise HostError("当前 Class Widgets 2 不支持换课功能")
        ctx = self._command_context(state)
        ok = bool(manager.replaceEntry(entry_id, subject_id, ctx["day"], ctx["week"]))
        if not ok:
            raise HostError("替换课程失败：宿主拒绝了这次操作")
        self._save_host_config()
        self._refresh_runtime()
        return f"已把「{by_id[entry_id]['name']}」改为「{subjects[subject_id]['name']}」"

    def _cmd_apply_day(self, args: dict[str, Any]) -> str:
        weekday = self._parse_weekday(args.get("weekday"))
        state = self.build_state()
        ctx = self._command_context(state)
        max_cycle = max(1, int(ctx.get("maxWeekCycle") or 1))
        raw_week = args.get("week")
        if raw_week in (None, ""):
            week = ctx["cycleWeek"]
        else:
            try:
                week = int(raw_week)
            except (TypeError, ValueError):
                raise HostError("周次参数无效")
            if not 1 <= week <= max_cycle:
                raise HostError(f"周次必须在 1 到 {max_cycle} 之间")
        manager = self._swap_manager()
        if manager is None:
            raise HostError("当前 Class Widgets 2 不支持换课功能")
        ok = bool(manager.applyPickerToToday(weekday, week))
        if not ok:
            raise HostError("套用失败：宿主拒绝了这次操作")
        self._save_host_config()
        self._refresh_runtime()
        return f"今天已按「{weekday_name(weekday)}」的课表上课（临时）"

    def _cmd_discard_swaps(self, args: dict[str, Any]) -> str:
        manager = self._swap_manager()
        if manager is None:
            raise HostError("当前 Class Widgets 2 不支持换课功能")
        state = self.build_state()
        if not (state.get("today") or {}).get("temporary"):
            return "今天没有临时换课"
        manager.discardTodaySwaps()
        self._save_host_config()
        self._refresh_runtime()
        return "已撤销今天的临时换课"

    def _cmd_reschedule(self, args: dict[str, Any]) -> str:
        date_str = self._parse_date(args.get("date"))
        weekday = self._parse_weekday(args.get("weekday"))
        today = self._offset_now().date()
        parsed = date.fromisoformat(date_str)
        if parsed < today:
            raise HostError("不能修改已经过去的日期")
        if (parsed - today).days > MAX_RESCHEDULE_DAYS:
            raise HostError(f"只能设置 {MAX_RESCHEDULE_DAYS} 天以内的调休")
        note = ""
        state = self.build_state()
        ctx = self._command_context(state)
        if date_str == today.isoformat() and ctx["pickerActive"]:
            manager = self._swap_manager()
            if manager is not None:
                manager.discardTodaySwaps()
                note = "（已同时撤销今天的临时换课）"
        mapping = read_reschedule_map(self.app.configs)
        mapping[date_str] = weekday
        self.app.configs.set("schedule.reschedule_day", mapping)
        self._save_host_config()
        self._refresh_runtime()
        return f"{date_str} 已设为按「{weekday_name(weekday)}」的课表上课{note}"

    def _cmd_clear_reschedule(self, args: dict[str, Any]) -> str:
        date_str = self._parse_date(args.get("date"))
        mapping = read_reschedule_map(self.app.configs)
        if date_str not in mapping:
            return f"{date_str} 没有设置调休"
        mapping.pop(date_str, None)
        self.app.configs.set("schedule.reschedule_day", mapping)
        self._save_host_config()
        self._refresh_runtime()
        return f"已取消 {date_str} 的调休"