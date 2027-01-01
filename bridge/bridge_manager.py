# -*- coding: utf-8 -*-
"""把 BLE 传输线程与 HostService 串起来（运行在 Qt 主线程）。

- QTimer 每 200ms 从 events 队列取出 BLE 线程发来的状态与消息；
- 手表消息交给 HostService 处理，生成的回复通过 BleTransport.submit() 发回；
- 同时比较课表快照摘要，宿主课表/换课/调休变化时主动推送 event 给已配对的手表。
"""
from __future__ import annotations

import logging
import queue
import time
from collections import deque
from datetime import datetime
from typing import Any, Optional

from PySide6.QtCore import QObject, QTimer

from .ble_transport import (
    BleTransport,
    STATUS_CONNECTING,
    STATUS_DISCONNECTED,
    STATUS_ERROR,
    STATUS_READY,
    STATUS_SCANNING,
    STATUS_STARTING,
    STATUS_STOPPED,
)
from .host_service import HostService
from .protocol import PROTOCOL_VERSION, describe_error

log = logging.getLogger("cw2watch.bridge")

STATUS_LABELS = {
    STATUS_STOPPED: "已关闭",
    STATUS_STARTING: "正在启动蓝牙…",
    STATUS_SCANNING: "正在搜索手表广播…",
    STATUS_CONNECTING: "正在连接手表…",
    STATUS_READY: "已连接手表",
    STATUS_DISCONNECTED: "等待重新连接",
    STATUS_ERROR: "蓝牙异常",
}


class BridgeManager(QObject):
    def __init__(self, service: HostService, parent: Optional[QObject] = None) -> None:
        super().__init__(parent)
        self.service = service
        self.events: "queue.Queue[dict[str, Any]]" = queue.Queue()
        self._transport: Optional[BleTransport] = None
        self.state = STATUS_STOPPED
        self.detail = ""
        self.last_error = ""
        self.last_ready_at: Optional[float] = None
        self.last_message_at: Optional[float] = None
        self.last_sync_at: Optional[float] = None
        self._last_digest: Optional[str] = None
        self._running = False
        self.recent_log: deque[str] = deque(maxlen=60)
        self._logbook: Any = None
        self._log_enabled = True
        self._timer = QTimer(self)
        self._timer.setInterval(200)
        self._timer.timeout.connect(self.process_events)
        self._transport_factory = BleTransport
        self._prefer_phone = True
        self._notify_callback: Any = None

    # ── 生命周期 ─────────────────────────────────────────────

    def start(self) -> None:
        if self._running:
            return
        self._running = True
        self._last_digest = None
        self.last_error = ""
        self.events = queue.Queue()
        self._transport = self._transport_factory(self.events)
        try:
            self._prefer_phone = bool(getattr(self.service.config, "prefer_phone", True))
            self._transport.prefer_phone = self._prefer_phone
        except Exception:
            pass
        self._transport.start()
        self._timer.start()
        self._log("蓝牙桥接已启动")

    def stop(self) -> None:
        if not self._running and self._transport is None:
            return
        self._running = False
        self._timer.stop()
        transport, self._transport = self._transport, None
        if transport is not None:
            try:
                transport.stop()
                transport.join(timeout=4.0)
            except Exception as exc:  # noqa: BLE001
                self._log(f"停止蓝牙线程时出错: {describe_error(exc)}")
        self.state = STATUS_STOPPED
        self.detail = ""
        self.service.reset_session()
        self._log("蓝牙桥接已停止")

    @property
    def running(self) -> bool:
        return self._running

    @property
    def connected(self) -> bool:
        transport = self._transport
        return bool(transport is not None and transport.connected)

    def configure_logging(self, logbook: Any = None, enabled: bool = True) -> None:
        """设置是否记录日志，并从持久日志簿恢复最近几行（关闭时不读取新记录）。"""
        self._logbook = logbook
        self._log_enabled = bool(enabled)
        self.recent_log.clear()
        # 已有日志始终可查看（并受自动清理约束）；关闭时只是不再追加新日志。
        if self._logbook is not None:
            try:
                self.recent_log.extend(self._logbook.tail(self.recent_log.maxlen or 60))
            except Exception:
                pass

    def _log(self, text: str) -> None:
        if not getattr(self, "_log_enabled", True):
            return
        stamp = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
        line = f"[{stamp}] {text}"
        self.recent_log.append(line)
        book = self._logbook
        if book is not None:
            try:
                book.append(line)
            except Exception:
                pass
        try:
            log.info(text)
        except Exception:
            pass

    def set_notify_callback(self, callback: Any) -> None:
        """设置宿主灵动通知回调：callback(title, message, level, duration)。"""
        self._notify_callback = callback

    def _notify(self, title: str, message: str, level: int = 0, duration: int = 4000) -> None:
        callback = self._notify_callback
        if callback is None:
            return
        try:
            callback(title, message, level, duration)
        except Exception:
            pass

    def set_prefer_phone(self, value: bool) -> None:
        # 更新「优先连接手机」偏好；若当前连着非偏好设备则重启扫描以改连。
        value = bool(value)
        transport = self._transport
        changed = self._prefer_phone != value
        self._prefer_phone = value
        if transport is None:
            return
        try:
            old = bool(getattr(transport, "prefer_phone", not value))
            transport.prefer_phone = value
            changed = changed or old != value
        except Exception:
            pass
        if self._running and transport.connected and changed:
            self.stop()
            self.start()

    # ── 事件处理 ─────────────────────────────────────────────

    def process_events(self) -> None:
        """定时器回调（测试里也可以直接调用）。"""
        self._drain_events()
        self._maybe_push_state()

    def _drain_events(self) -> None:
        for _ in range(80):
            try:
                event = self.events.get_nowait()
            except queue.Empty:
                break
            kind = event.get("type")
            if kind == "status":
                self._on_status(event.get("state", ""), event.get("detail", ""),
                                event.get("deviceKind", ""), event.get("deviceName", ""))
            elif kind == "message":
                self._on_message(event.get("msg"))
            elif kind == "discovered":
                self._on_discovered(event)
            elif kind == "disconnected":
                self.service.reset_session()
                self._last_digest = None
                self.last_ready_at = None

    def _on_discovered(self, event: dict[str, Any]) -> None:
        """扫描到疑似 CW2 手表/手机时发一条灵动通知（每个地址每次桥接只提示一次）。"""
        kind = str(event.get("kind") or "device")
        name = str(event.get("name") or "CW2 设备")
        address = str(event.get("address") or "")
        if kind == "phone":
            title = "发现疑似 CW2 手机端"
            kind_label = "手机端"
        elif kind == "watch":
            title = "发现疑似 CW2 手表端"
            kind_label = "手表端"
        else:
            title = "发现疑似 CW2 设备"
            kind_label = "设备"
        message = name + ((" · " + address) if address else "") + "，正在尝试连接…"
        self._log(f"扫描到疑似 CW2 {kind_label}：{name}" + (f"（{address}）" if address else ""))
        self._notify(title, message, level=0, duration=4000)

    def _on_status(self, state: str, detail: str, device_kind: str = "", device_name: str = "") -> None:
        self.state = state or STATUS_STOPPED
        self.detail = detail or ""
        if state == STATUS_READY:
            self.last_ready_at = time.time()
            # 新连接成功即清除上一次订阅失败等旧错误，避免成功状态旁边继续显示过期错误
            self.last_error = ""
            self._log(f"遥控端已连接：{detail}")
            if device_kind == "phone":
                title = "已连接手机"
            elif device_kind == "watch":
                title = "已连接手表"
            else:
                title = "已连接遥控端"
            self._notify(title, device_name or detail or "设备已连接", level=1, duration=4000)
            transport = self._transport
            if transport is not None:
                try:
                    # 先告诉手表「现在连的是哪台电脑」，手表据此选用这台电脑的配对 token
                    transport.submit(self.service.welcome_message())
                except Exception as exc:  # noqa: BLE001
                    self._log(f"发送 welcome 失败: {describe_error(exc)}")
        elif state == STATUS_ERROR:
            self.last_error = detail
            self._log(f"蓝牙错误：{detail}")
        elif state == STATUS_DISCONNECTED:
            self.service.reset_session()
            self._last_digest = None
            self._log(detail or "连接已断开")
        elif state == STATUS_STOPPED:
            self.last_ready_at = None
        else:
            if detail:
                self._log(detail)

    def _on_message(self, msg: Any) -> None:
        if not isinstance(msg, dict):
            return
        self.last_message_at = time.time()
        kind = msg.get("t")
        if kind == "hello":
            self._log(f"收到手表 hello：{msg.get('name', '手表')}")
        elif kind == "pair":
            self._log("收到手表配对请求")
        elif kind == "unpair":
            self._log("收到手表解绑请求")
        elif kind == "cmd":
            self._log(f"收到命令：{msg.get('cmd', '?')}")
        responses = self.service.handle(msg)
        transport = self._transport
        for response in responses:
            if not isinstance(response, dict):
                continue
            rtype = response.get("t")
            if rtype == "res":
                ok = response.get("ok")
                self._log(f"命令结果：{'成功' if ok else '失败'} - {response.get('message', '')}")
            elif rtype == "pair_fail":
                self._log(f"配对失败：{response.get('message', '')}")
            elif rtype == "pair_ok":
                self._log("手表配对成功")
            elif rtype == "unpair_ok":
                self._log("已解除这台手表的绑定（电脑端记录已删除）")
            elif rtype == "unpair_fail":
                self._log(f"解绑失败：{response.get('message', '')}")
            if "state" in response and isinstance(response.get("state"), dict):
                self._last_digest = response["state"].get("digest")
                self.last_sync_at = time.time()
            if transport is not None and not transport.submit(response):
                self._log("蓝牙尚未就绪，回复未发出（可让手表重新同步）")

    def _maybe_push_state(self) -> None:
        transport = self._transport
        if transport is None or not self._running:
            return
        if not transport.connected or not self.service.authed:
            return
        try:
            state = self.service.build_state()
        except Exception as exc:  # noqa: BLE001
            self.last_error = describe_error(exc)
            return
        digest = state.get("digest")
        if digest is not None and digest == self._last_digest:
            return
        self._last_digest = digest
        if transport.submit({"t": "event", "event": "state", "state": state}):
            self.last_sync_at = time.time()
            self._log("已向手表推送最新课表")

    def push_state(self, force: bool = True) -> bool:
        """主动给手表发一次 state 事件（设置页的「立即同步」）。"""
        transport = self._transport
        if transport is None or not transport.connected or not self.service.authed:
            return False
        state = self.service.build_state()
        if transport.submit({"t": "event", "event": "state", "state": state}):
            self._last_digest = state.get("digest")
            self.last_sync_at = time.time()
            return True
        return False

    def notify_pair_required(self, reason: str = "unbound") -> None:
        """解绑后立即告诉已连接的手表重新配对。"""
        transport = self._transport
        if transport is not None and transport.connected:
            transport.submit({
                "t": "pair_required", "proto": PROTOCOL_VERSION, "reason": reason,
                "host": self.service.host_name, "hostVersion": self.service.plugin_version,
            })

    # ── 给设置页的状态 ─────────────────────────────────────────

    def status_snapshot(self) -> dict[str, Any]:
        transport = self._transport
        svc = self.service.status()
        label = STATUS_LABELS.get(self.state, self.state)
        if self.state == STATUS_READY and svc.get("authed"):
            label = "已连接并已配对"
        elif self.state == STATUS_READY:
            label = "已连接 · 等待手表配对"
        return {
            "running": self._running,
            "state": self.state,
            "label": label,
            "detail": self.detail,
            "connected": self.connected,
            "authed": bool(svc.get("authed")),
            "deviceId": svc.get("deviceId", ""),
            "deviceName": svc.get("deviceName", ""),
            "commands": int(svc.get("commands", 0)),
            "lastError": self.last_error,
            "lastSync": _fmt_time(self.last_sync_at),
            "lastReady": _fmt_time(self.last_ready_at),
            "lastMessage": _fmt_time(self.last_message_at),
            "log": list(self.recent_log)[-12:],
        }


def _fmt_time(ts: Optional[float]) -> str:
    if not ts:
        return ""
    try:
        return datetime.fromtimestamp(ts).strftime("%H:%M:%S")
    except Exception:
        return ""