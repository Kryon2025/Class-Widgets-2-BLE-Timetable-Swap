# -*- coding: utf-8 -*-
"""把 CW2 宿主里的「今日课表 / 换课 / 调休」快照整理成手表端 JSON。

这里只读宿主状态，不修改任何东西。真正的课表计算（调休映射、临时换课、
override 优先级、多周轮换）全部交给宿主自己的 ScheduleServices.get_day_entries，
这样手表上看到的课表与电脑端组件显示的完全一致。
"""
from __future__ import annotations

import hashlib
import json
import socket
from datetime import date, datetime, timedelta
from typing import Any, Optional

from .protocol import PROTOCOL_VERSION

WEEKDAY_NAMES = ["周一", "周二", "周三", "周四", "周五", "周六", "周日"]
DAY_NAMES = ["周一", "周二", "周三", "周四", "周五", "周六", "周日"]


def weekday_name(weekday: int) -> str:
    """1..7 → 周一..周日。"""
    return WEEKDAY_NAMES[(int(weekday) - 1) % 7]


def week_number(start_date: str, now: datetime) -> int:
    """与宿主 src.core.utils.calculator.get_week_number 一致的绝对周次。"""
    try:
        start = datetime.strptime(str(start_date), "%Y-%m-%d")
    except (TypeError, ValueError):
        return 1
    delta_days = (now.date() - start.date()).days
    if delta_days >= 0:
        return delta_days // 7 + 1
    return -(((-delta_days) + 6) // 7)


def cycle_week(week: int, cycle: int) -> int:
    """与宿主 src.core.utils.calculator.get_cycle_week 一致的周期周。"""
    cycle = max(1, int(cycle or 1))
    if week >= 1:
        return ((week - 1) % cycle) + 1
    return (week % cycle) + 1


def _minutes(text: str) -> float:
    """'HH:MM' → 当天分钟数。"""
    try:
        hour, minute = str(text).strip().split(":")[:2]
        return int(hour) * 60 + int(minute)
    except (ValueError, AttributeError):
        return 0.0


def _schedule(app) -> Any:
    manager = getattr(app, "schedule_manager", None)
    return getattr(manager, "schedule", None) if manager is not None else None


def _app_version(app) -> str:
    try:
        from src import __version__  # type: ignore
        return str(__version__)
    except Exception:
        return ""


def read_reschedule_map(configs) -> dict[str, int]:
    """读取 configs.schedule.reschedule_day，过滤出合法的 date → weekday。"""
    raw = getattr(getattr(configs, "schedule", None), "reschedule_day", None)
    result: dict[str, int] = {}
    if isinstance(raw, dict):
        for key, value in raw.items():
            try:
                weekday = int(value)
            except (TypeError, ValueError):
                continue
            if 1 <= weekday <= 7 and isinstance(key, str):
                result[key] = weekday
    return result


def read_class_swap(configs) -> dict:
    raw = getattr(getattr(configs, "schedule", None), "class_swap", None)
    return raw if isinstance(raw, dict) else {}


def effective_context(app, now: Optional[datetime] = None) -> dict[str, Any]:
    """返回「现在」生效的 星期/周期周 与来源。

    优先级与宿主 ScheduleServices.get_day_entries 一致：
      1. 今天设置了临时换课选择（class_swap.date == 今天）→ 用选择器里的 day/week；
      2. 今天在调休映射表里 → 用映射表里的 weekday；
      3. 否则 → 自然星期。
    周期周：临时换课选择器里的 week 优先，否则自然周期周。
    """
    if now is None:
        now = datetime.now()
    configs = app.configs
    schedule = _schedule(app)
    max_cycle = 1
    start_date = ""
    if schedule is not None:
        meta = getattr(schedule, "meta", None)
        if meta is not None:
            max_cycle = max(1, int(getattr(meta, "maxWeekCycle", 1) or 1))
            start_date = getattr(meta, "startDate", "") or ""
    week = week_number(start_date, now) if start_date else 1
    cyc = cycle_week(week, max_cycle)
    date_str = now.strftime("%Y-%m-%d")
    iso_weekday = now.isoweekday()
    reschedule_map = read_reschedule_map(configs)
    swap_data = read_class_swap(configs)

    day = iso_weekday
    week_ctx = cyc
    source = "normal"
    picker_active = False

    if swap_data.get("date") == date_str:
        picker_day = swap_data.get("day_of_week")
        picker_week = swap_data.get("week_of_cycle")
        if isinstance(picker_day, int) and not isinstance(picker_day, bool) and 1 <= picker_day <= 7:
            picker_active = True
            day = picker_day
            source = "temporary"
            if isinstance(picker_week, int) and not isinstance(picker_week, bool) \
                    and 1 <= picker_week <= max_cycle:
                week_ctx = picker_week
        elif isinstance(picker_week, int) and not isinstance(picker_week, bool) \
                and 1 <= picker_week <= max_cycle:
            week_ctx = picker_week

    rescheduled_to = reschedule_map.get(date_str, 0)
    if not picker_active and rescheduled_to:
        day = rescheduled_to
        week_ctx = cyc
        source = "reschedule"

    records = swap_data.get("records")
    has_swaps = isinstance(records, list) and len(records) > 0
    return {
        "date": date_str,
        "isoWeekday": iso_weekday,
        "day": day,
        "week": week_ctx,
        "cycleWeek": cyc,
        "absoluteWeek": week,
        "maxWeekCycle": max_cycle,
        "startDate": start_date,
        "source": source,
        "pickerActive": picker_active,
        "rescheduledTo": rescheduled_to,
        "rescheduleMap": reschedule_map,
        "swapData": swap_data,
        "hasSwaps": has_swaps,
        "temporary": bool(picker_active or has_swaps),
    }


def build_state(app, config, plugin_version: str = "0.1.0",
                now: Optional[datetime] = None, host_name: Optional[str] = None) -> dict[str, Any]:
    """生成完整的今日快照（手表端 state）。"""
    configs = app.configs
    schedule = _schedule(app)
    if now is None:
        now = datetime.now()
    offset = int(getattr(getattr(configs, "schedule", None), "time_offset", 0) or 0)
    now = now + timedelta(seconds=offset)
    date_str = now.strftime("%Y-%m-%d")
    iso_weekday = now.isoweekday()

    ctx = effective_context(app, now)
    reschedule_map = ctx["rescheduleMap"]

    subjects_map: dict[str, Any] = {}
    subject_list: list[dict[str, Any]] = []
    if schedule is not None:
        for subject in getattr(schedule, "subjects", []) or []:
            subjects_map[subject.id] = subject
            subject_list.append({
                "id": subject.id,
                "name": subject.name or "",
                "color": subject.color or "",
                "teacher": subject.teacher or "",
                "location": subject.location or "",
                "icon": getattr(subject, "icon", "") or "",
            })

    entries: list[dict[str, Any]] = []
    day_obj = None
    if schedule is not None:
        try:
            from src.core.schedule.service import ScheduleServices  # type: ignore
            day_obj = ScheduleServices(app).get_day_entries(schedule, now)
        except Exception:
            day_obj = None

    raw_entries = []
    if day_obj is not None:
        for entry in getattr(day_obj, "entries", []) or []:
            entry_type = getattr(entry.type, "value", entry.type)
            entry_type = str(entry_type)
            if entry_type not in ("class", "activity"):
                continue
            raw_entries.append(entry)
    raw_entries.sort(key=lambda e: (_minutes(getattr(e, "startTime", "")), _minutes(getattr(e, "endTime", ""))))

    # 课表原始条目的科目 id（override 应用之前）。换课/替换/套用其它星期后，条目的 subjectId 会被
    # override 改掉，但标题可能仍是旧科目的（宿主的 override.title 只在“从未被 title override 过”时
    # 才会清空；导入的课表常带有原科目的 title override，于是出现“颜色是物理、名字还是周测”）。
    # 这里用原始 subjectId 与生效 subjectId 对比：科目被改过就忽略残留标题，统一显示新科目名。
    base_subject_by_id: dict[str, str] = {}
    if schedule is not None:
        for base_day in getattr(schedule, "days", []) or []:
            for base_entry in getattr(base_day, "entries", []) or []:
                base_subject_by_id[base_entry.id] = getattr(base_entry, "subjectId", None) or ""

    now_min = now.hour * 60 + now.minute + now.second / 60.0 + now.microsecond / 60_000_000.0
    next_assigned = False
    for entry in raw_entries:
        entry_type = str(getattr(entry.type, "value", entry.type))
        effective_subject_id = getattr(entry, "subjectId", "") or ""
        subject = subjects_map.get(effective_subject_id)
        title = getattr(entry, "title", None) or ""
        if entry.id in base_subject_by_id and base_subject_by_id[entry.id] != effective_subject_id:
            title = ""
        subject_name = (subject.name or "") if subject is not None else ""
        start_min = _minutes(entry.startTime)
        end_min = _minutes(entry.endTime)
        if now_min >= end_min:
            status = "done"
        elif start_min <= now_min < end_min:
            status = "current"
        elif not next_assigned:
            status = "next"
            next_assigned = True
        else:
            status = "upcoming"
        # 与宿主通知的取值顺序一致：条目自定义标题优先，其次科目名
        name = title or subject_name or ("活动" if entry_type == "activity" else "未命名")
        entries.append({
            "id": entry.id,
            "type": entry_type,
            "start": entry.startTime,
            "end": entry.endTime,
            "subjectId": getattr(entry, "subjectId", None) or "",
            "subjectName": subject_name,
            "title": title,
            "name": name,
            "color": (getattr(subject, "color", None) or "") if subject is not None else "",
            "teacher": (getattr(subject, "teacher", None) or "") if subject is not None else "",
            "location": (getattr(subject, "location", None) or "") if subject is not None else "",
            "status": status,
            "startMin": start_min,
            "endMin": end_min,
        })

    # 明日课表：同样走宿主 get_day_entries（会应用调休映射），供手表「明日课表」页使用。
    tomorrow_entries: list[dict[str, Any]] = []
    tomorrow_date = (now + timedelta(days=1)).date()
    if schedule is not None:
        try:
            from src.core.schedule.service import ScheduleServices  # type: ignore
            day_obj_t = ScheduleServices(app).get_day_entries(schedule, now + timedelta(days=1))
        except Exception:
            day_obj_t = None
        raw_t = []
        if day_obj_t is not None:
            for entry in getattr(day_obj_t, "entries", []) or []:
                entry_type = str(getattr(entry.type, "value", entry.type))
                if entry_type not in ("class", "activity"):
                    continue
                raw_t.append(entry)
        raw_t.sort(key=lambda e: (_minutes(getattr(e, "startTime", "")), _minutes(getattr(e, "endTime", ""))))
        for entry in raw_t:
            entry_type = str(getattr(entry.type, "value", entry.type))
            effective_subject_id = getattr(entry, "subjectId", "") or ""
            subject = subjects_map.get(effective_subject_id)
            title = getattr(entry, "title", None) or ""
            if entry.id in base_subject_by_id and base_subject_by_id[entry.id] != effective_subject_id:
                title = ""
            subject_name = (subject.name or "") if subject is not None else ""
            start_min = _minutes(entry.startTime)
            end_min = _minutes(entry.endTime)
            name = title or subject_name or ("活动" if entry_type == "activity" else "未命名")
            tomorrow_entries.append({
                "id": entry.id,
                "type": entry_type,
                "start": entry.startTime,
                "end": entry.endTime,
                "subjectId": getattr(entry, "subjectId", None) or "",
                "subjectName": subject_name,
                "title": title,
                "name": name,
                "color": (getattr(subject, "color", None) or "") if subject is not None else "",
                "teacher": (getattr(subject, "teacher", None) or "") if subject is not None else "",
                "location": (getattr(subject, "location", None) or "") if subject is not None else "",
                "status": "upcoming",
                "startMin": start_min,
                "endMin": end_min,
            })

    current = next((e for e in entries if e["status"] == "current"), None)
    next_entry = next((e for e in entries if e["status"] == "next"), None)
    progress = 0.0
    if current is not None:
        span = max(1.0, current["endMin"] - current["startMin"])
        progress = round(max(0.0, min(1.0, (now_min - current["startMin"]) / span)), 3)

    days: list[dict[str, Any]] = []
    today = now.date()
    for i in range(14):
        d = today + timedelta(days=i)
        ds = d.strftime("%Y-%m-%d")
        natural = d.isoweekday()
        r = reschedule_map.get(ds, 0)
        eff = r or natural
        if i == 0 and ctx["source"] == "temporary":
            eff = ctx["day"]
        days.append({
            "date": ds,
            "weekday": natural,
            "weekdayName": weekday_name(natural),
            "rescheduledTo": r,
            "effectiveWeekday": eff,
            "effectiveWeekdayName": weekday_name(eff),
            "isToday": i == 0,
        })

    server = {
        "now": now.isoformat(timespec="seconds"),
        "epoch": int(now.timestamp()),
        "minuteOfDay": round(now_min, 2),
        "app": "Class Widgets 2",
        "version": _app_version(app),
        "pluginVersion": plugin_version,
        "protocol": PROTOCOL_VERSION,
        "host": host_name or socket.gethostname(),
    }

    state: dict[str, Any] = {
        "server": server,
        "today": {
            "date": date_str,
            "weekday": iso_weekday,
            "weekdayName": weekday_name(iso_weekday),
            "effectiveWeekday": ctx["day"],
            "effectiveWeekdayName": weekday_name(ctx["day"]),
            "effectiveWeekOfCycle": ctx["week"],
            "cycleWeek": ctx["cycleWeek"],
            "absoluteWeek": ctx["absoluteWeek"],
            "maxWeekCycle": ctx["maxWeekCycle"],
            "source": ctx["source"],
            "rescheduledTo": ctx["rescheduledTo"],
            "temporary": ctx["temporary"],
            "pickerActive": ctx["pickerActive"],
            "hasSwaps": ctx["hasSwaps"],
            "entries": entries,
        },
        "current": {
            "id": current["id"] if current else "",
            "name": current["name"] if current else "",
            "end": current["end"] if current else "",
            "endMin": current["endMin"] if current else 0,
            "progress": progress,
        },
        "next": {
            "id": next_entry["id"] if next_entry else "",
            "name": next_entry["name"] if next_entry else "",
            "start": next_entry["start"] if next_entry else "",
            "startMin": next_entry["startMin"] if next_entry else 0,
        },
        "tomorrow": {
            "date": tomorrow_date.strftime("%Y-%m-%d"),
            "weekday": tomorrow_date.isoweekday(),
            "weekdayName": weekday_name(tomorrow_date.isoweekday()),
            "entries": tomorrow_entries,
        },
        "reschedule": {k: reschedule_map[k] for k in sorted(reschedule_map)},
        "days": days,
        "subjects": subject_list,
    }
    state["digest"] = state_digest(state)
    return state


def state_digest(state: dict[str, Any]) -> str:
    """只对「课表内容」做摘要，排除每秒变化的时间字段，用于判断是否需要推送。"""
    payload = {
        "today": state.get("today"),
        "tomorrow": state.get("tomorrow"),
        "reschedule": state.get("reschedule"),
        "subjects": state.get("subjects"),
    }
    raw = json.dumps(payload, ensure_ascii=False, sort_keys=True, separators=(",", ":")).encode("utf-8")
    return hashlib.sha1(raw).hexdigest()[:16]


def state_summary(state: dict[str, Any]) -> str:
    """一行中文摘要，用于设置页显示最近同步内容。"""
    today = state.get("today") or {}
    entries = today.get("entries") or []
    return f"{today.get('date', '')} {today.get('weekdayName', '')} · 第{today.get('absoluteWeek', '?')}周 · {len(entries)} 节"

def _week_rule_to_json(weeks: Any) -> Any:
    """把宿主 WeekRule（enum / int / list）转成手表端可解析的 JSON 值。"""
    if weeks is None:
        return "all"
    val = getattr(weeks, "value", weeks)
    if isinstance(val, (str, int, float, bool)):
        return val
    if isinstance(val, (list, tuple)):
        return list(val)
    return str(val)


def export_timetable(app) -> Optional[dict[str, Any]]:
    """导出整张官方课表（含全部星期与周次规则、科目图标），供手表保存为独立本机课表。

    只读；随 export_schedule 命令按需发送，不放进每秒/每次状态心跳里，避免 BLE 负载过大。
    """
    schedule = _schedule(app)
    if schedule is None:
        return None
    meta = getattr(schedule, "meta", None)
    subject_list_out: list[dict[str, Any]] = []
    for subject in getattr(schedule, "subjects", []) or []:
        subject_list_out.append({
            "id": getattr(subject, "id", "") or "",
            "name": getattr(subject, "name", "") or "",
            "simplifiedName": getattr(subject, "simplifiedName", "") or "",
            "teacher": getattr(subject, "teacher", "") or "",
            "location": getattr(subject, "location", "") or "",
            "icon": getattr(subject, "icon", "") or "",
            "color": getattr(subject, "color", "") or "",
        })
    days_out: list[dict[str, Any]] = []
    for day in getattr(schedule, "days", []) or []:
        raw_dow = getattr(day, "dayOfWeek", None)
        if raw_dow is None:
            continue
        if isinstance(raw_dow, int):
            dows = [raw_dow]
        else:
            try:
                dows = [int(x) for x in raw_dow]
            except (TypeError, ValueError):
                dows = []
        entries_out: list[dict[str, Any]] = []
        for entry in getattr(day, "entries", []) or []:
            entry_type = str(getattr(entry.type, "value", entry.type))
            if entry_type not in ("class", "activity"):
                continue
            entries_out.append({
                "type": entry_type,
                "start": getattr(entry, "startTime", "") or "",
                "end": getattr(entry, "endTime", "") or "",
                "subjectId": getattr(entry, "subjectId", None) or "",
                "title": getattr(entry, "title", None) or "",
            })
        entries_out.sort(key=lambda e: (_minutes(e["start"]), _minutes(e["end"])))
        days_out.append({
            "dayOfWeek": dows,
            "weeks": _week_rule_to_json(getattr(day, "weeks", None)),
            "date": getattr(day, "date", None),
            "entries": entries_out,
        })
    return {
        "name": getattr(schedule, "name", "") or getattr(meta, "name", "") or "",
        "maxWeekCycle": int(getattr(meta, "maxWeekCycle", 1) or 1),
        "startDate": str(getattr(meta, "startDate", "") or ""),
        "subjects": subject_list_out,
        "days": days_out,
    }
