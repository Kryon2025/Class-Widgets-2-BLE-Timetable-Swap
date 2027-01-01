# -*- coding: utf-8 -*-
"""电脑端 BLE central：用 bleak 扫描并连接手表的 GATT 服务，完成消息收发。

运行在独立的后台线程（自己的 asyncio 事件循环），不直接触碰 Qt / 宿主对象。
与主线程之间通过两个线程安全队列交互：

  events  (BLE → 主线程)： {"type":"status", ...} / {"type":"message", "msg": {...}} / {"type":"disconnected"}
  submit() (主线程 → BLE)：把一条 JSON 消息编码成帧，按协商 MTU 分片写入 RX 特征值。

手表的 RX 特征由电脑写（write with response），TX 特征由手表 notify；电脑订阅 TX 的
notify，每次收到一段字节就交给 FrameDecoder 重组。MTU 未协商时的分片大小取 20 字节。
"""
from __future__ import annotations

import asyncio
import logging
import queue
import threading
import time
from typing import Any, Optional

from .protocol import (
    DEVICE_NAME_PREFIX,
    RX_CHAR_UUID,
    SERVICE_UUID,
    TX_CHAR_UUID,
    DEFAULT_CHUNK,
    FrameDecoder,
    ProtocolError,
    chunk_bytes,
    decode_payload,
    describe_error,
    encode_frame,
)

log = logging.getLogger("cw2watch.ble")

STATUS_STARTING = "starting"
STATUS_SCANNING = "scanning"
STATUS_CONNECTING = "connecting"
STATUS_READY = "ready"
STATUS_DISCONNECTED = "disconnected"
STATUS_ERROR = "error"
STATUS_STOPPED = "stopped"


class BleTransport(threading.Thread):
    def __init__(self, events: "queue.Queue[dict[str, Any]]", *, name_prefix: str = DEVICE_NAME_PREFIX,
                 scan_seconds: float = 5.0) -> None:
        super().__init__(name="cw2watch-ble", daemon=True)
        self.events = events
        self.name_prefix = name_prefix
        self.scan_seconds = float(scan_seconds)
        # True：同时发现手机与手表时优先手机；False：优先手表。手机端 v0.3.0+ 的广播带 0x4B57 厂商标记。
        self.prefer_phone = True
        self._stop_flag = threading.Event()
        self._stop_evt: Optional[asyncio.Event] = None
        self._loop: Optional[asyncio.AbstractEventLoop] = None
        self._out_q: Optional[asyncio.Queue] = None
        self._client: Any = None
        self._connected = threading.Event()
        self._devices_seen: dict[str, str] = {}
        self._device_kinds: dict[str, str] = {}
        self._connected_kind = ""
        self._connected_name = ""
        self._sent_messages = 0
        self._recv_messages = 0
        self._scan_attempts = 0
        self.bleak = None

    # ── 线程安全的外部接口 ─────────────────────────────────────

    def submit(self, msg: dict[str, Any]) -> bool:
        """主线程调用：排入一条要发给手表的 JSON 消息。未连接时返回 False。"""
        loop, q = self._loop, self._out_q
        if loop is None or q is None or not self._connected.is_set():
            return False
        try:
            loop.call_soon_threadsafe(q.put_nowait, msg)
            return True
        except RuntimeError:
            return False

    @property
    def connected(self) -> bool:
        return self._connected.is_set()

    def stop(self) -> None:
        """请求停止（幂等），不阻塞；结束等待交给 join()。"""
        self._stop_flag.set()
        loop, stop_evt = self._loop, self._stop_evt
        if loop is not None and stop_evt is not None:
            try:
                loop.call_soon_threadsafe(stop_evt.set)
            except RuntimeError:
                pass

    def stats(self) -> dict[str, Any]:
        return {"sent": self._sent_messages, "recv": self._recv_messages,
                "devicesSeen": dict(self._devices_seen)}

    # ── 线程主体 ───────────────────────────────────────────────

    def run(self) -> None:
        try:
            self._loop = asyncio.new_event_loop()
            asyncio.set_event_loop(self._loop)
            self._loop.run_until_complete(self._amain())
        except Exception as exc:  # noqa: BLE001
            log.exception("BLE 线程异常退出")
            self._emit_status(STATUS_ERROR, describe_error(exc))
        finally:
            try:
                if self._loop is not None:
                    pending = asyncio.all_tasks(self._loop)
                    for task in pending:
                        task.cancel()
                    if pending:
                        self._loop.run_until_complete(asyncio.gather(*pending, return_exceptions=True))
                    self._loop.close()
            except Exception:
                pass
            self._connected.clear()
            self._loop = None
            self._emit_status(STATUS_STOPPED, "")

    def _emit_status(self, state: str, detail: str = "") -> None:
        try:
            if state in (STATUS_STARTING, STATUS_READY, STATUS_ERROR, STATUS_STOPPED):
                log.info("BLE %s %s", state, detail)
            elif state == STATUS_SCANNING:
                log.debug("BLE scanning")
            self.events.put({"type": "status", "state": state, "detail": detail, "ts": time.time(),
                             "deviceKind": getattr(self, "_connected_kind", ""),
                             "deviceName": getattr(self, "_connected_name", "")})
        except Exception:
            pass

    async def _amain(self) -> None:
        try:
            import bleak as bleak_module
        except Exception as exc:  # noqa: BLE001
            self._emit_status(STATUS_ERROR, f"无法加载 bleak 蓝牙库: {describe_error(exc)}")
            return
        self.bleak = bleak_module
        BleakScanner = bleak_module.BleakScanner
        BleakClient = bleak_module.BleakClient
        self._stop_evt = asyncio.Event()
        self._out_q = asyncio.Queue()
        self._emit_status(STATUS_STARTING, "")
        failures = 0
        while not self._stop_flag.is_set():
            self._emit_status(STATUS_SCANNING, "")
            try:
                device = await self._scan(BleakScanner)
            except Exception as exc:  # noqa: BLE001
                failures += 1
                self._emit_status(STATUS_ERROR, f"蓝牙扫描失败: {describe_error(exc)}")
                await self._sleep_or_stop(min(10.0, 2.0 * failures))
                continue
            if device is None:
                # 扫描是持续 5 秒开、0.8 秒关的节奏；没找到手表时稍微歇一下，别让蓝牙适配器一直满载
                await self._sleep_or_stop(0.8)
                continue
            failures = 0
            try:
                await self._session(BleakClient, device)
            except Exception as exc:  # noqa: BLE001
                log.exception("BLE 会话异常")
                self._emit_status(STATUS_ERROR, describe_error(exc))
            finally:
                self._connected.clear()
                self._client = None
                self._drain_queue()
                try:
                    self.events.put({"type": "disconnected", "ts": time.time()})
                except Exception:
                    pass
            if not self._stop_flag.is_set():
                self._emit_status(STATUS_DISCONNECTED, "连接已断开，正在重新搜索手表…")
                await self._sleep_or_stop(1.5)

    def _drain_queue(self) -> None:
        q = self._out_q
        if q is None:
            return
        while True:
            try:
                q.get_nowait()
            except asyncio.QueueEmpty:
                break

    async def _sleep_or_stop(self, seconds: float) -> None:
        stop_evt = self._stop_evt
        if stop_evt is None:
            return
        try:
            await asyncio.wait_for(stop_evt.wait(), timeout=seconds)
        except asyncio.TimeoutError:
            pass

    async def _scan(self, BleakScanner) -> Any:
        """扫描到一块名字以 CW2-Watch 开头或广播了服务 UUID 的手表。"""
        found: dict[str, Any] = {}
        phone_addrs: set[str] = set()

        def on_detect(device, advertisement_data) -> None:
            try:
                name = (
                    getattr(device, "name", None)
                    or getattr(advertisement_data, "local_name", None)
                    or ""
                )
                uuids = [str(u).lower() for u in (getattr(advertisement_data, "service_uuids", None) or [])]
                matched = name.startswith(self.name_prefix) or SERVICE_UUID in uuids
                if not matched:
                    return
                addr = getattr(device, "address", name)
                is_phone = False
                try:
                    mfr = getattr(advertisement_data, "manufacturer_data", None) or {}
                    for cid, payload in mfr.items():
                        if int(cid) == 0x4B57 and bytes(payload)[:4] == b"CW2P":
                            is_phone = True
                            break
                except Exception:
                    is_phone = False
                found[addr] = device
                if is_phone:
                    phone_addrs.add(addr)
                kind = "phone" if is_phone else ("watch" if name.startswith(self.name_prefix) else "device")
                self._device_kinds[addr] = kind
                is_new = addr not in self._devices_seen
                self._devices_seen[addr] = name + ("（手机）" if is_phone else "")
                if is_new:
                    # 只对本次运行中首次遇到的地址提示一次，避免每轮扫描重复弹通知
                    self.events.put({"type": "discovered", "name": name or addr,
                                     "address": addr, "kind": kind, "ts": time.time()})
            except Exception:
                pass

        scanner = BleakScanner(detection_callback=on_detect)
        try:
            await scanner.start()
        except Exception as exc:  # noqa: BLE001
            raise RuntimeError(f"无法启动 BLE 扫描（请确认电脑蓝牙已打开）: {describe_error(exc)}") from exc
        self._scan_attempts += 1
        if self._scan_attempts == 1:
            log.info("BLE 扫描已开始，等待换课遥控端（手机 CW2Phone / 手表 CW2Watch）广播…")
        prefer_phone = bool(getattr(self, "prefer_phone", True))
        # 之前只要扫到任意一台就立刻结束（常常是手表先广播），「优先连接手机」实际没机会等到手机。
        # 现在：若还没看到偏好类型的设备，最多再等 preferred_grace 秒，让手机/手表都有机会出现在广播里。
        started_at = time.monotonic()
        deadline = started_at + self.scan_seconds
        preferred_grace = min(2.0, self.scan_seconds)
        grace_deadline = started_at + preferred_grace
        try:
            while time.monotonic() < deadline and not self._stop_flag.is_set():
                if found:
                    has_preferred = any((addr in phone_addrs) == prefer_phone for addr in found)
                    if has_preferred or time.monotonic() >= grace_deadline:
                        break
                await asyncio.sleep(0.15)
        finally:
            try:
                await scanner.stop()
            except Exception:
                pass
        if not found:
            if self._scan_attempts == 1 or self._scan_attempts % 12 == 0:
                log.info("BLE 已扫描 %d 次，暂未发现换课遥控端广播，继续等待…", self._scan_attempts)
            else:
                log.debug("BLE 扫描 %d 次，未发现遥控端", self._scan_attempts)
            return None
        # 先按「手机/手表」偏好分组（由插件设置的优先连接手机开关决定），再优先名字匹配的，最后按地址稳定排序。
        # 旧版手机端没有 0x4B57 标记时会被归为手表一类。

        def _rank(d: Any) -> tuple[int, int, str]:
            addr = getattr(d, "address", "")
            is_phone = addr in phone_addrs
            return (
                0 if is_phone == prefer_phone else 1,
                0 if (getattr(d, "name", "") or "").startswith(self.name_prefix) else 1,
                addr,
            )

        candidates = sorted(found.values(), key=_rank)
        return candidates[0]

    @staticmethod
    def _chunk_size(client: Any) -> int:
        try:
            mtu = int(getattr(client, "mtu_size", 23) or 23)
        except Exception:
            mtu = 23
        return max(DEFAULT_CHUNK, min(500, mtu - 3))

    async def _session(self, BleakClient, device: Any) -> None:
        disconnected = asyncio.Event()
        device_label = getattr(device, "name", None) or getattr(device, "address", None) or "手表"

        def on_disconnect(_client) -> None:
            disconnected.set()

        self._emit_status(STATUS_CONNECTING, f"正在连接 {device_label} …")
        client = BleakClient(device, disconnected_callback=on_disconnect, timeout=20.0)
        self._client = client
        try:
            await asyncio.wait_for(client.connect(), timeout=25.0)
        except Exception as exc:  # noqa: BLE001
            self._emit_status(STATUS_DISCONNECTED, f"连接失败: {describe_error(exc)}")
            return
        self._out_q = asyncio.Queue()  # 每次会话新的发送队列
        decoder = FrameDecoder()
        protocol_errors = [0]

        def on_notify(_characteristic, data: bytearray) -> None:
            try:
                for payload in decoder.feed(bytes(data)):
                    try:
                        msg = decode_payload(payload)
                    except ProtocolError as exc:
                        log.warning("手表消息不是合法 JSON 对象: %s", exc)
                        continue
                    self._recv_messages += 1
                    self.events.put({"type": "message", "msg": msg, "ts": time.time()})
            except ProtocolError as exc:
                protocol_errors[0] += 1
                log.warning("帧解码失败，已清空缓冲: %s", exc)
                decoder.reset()
                self._emit_status(STATUS_ERROR, f"收到损坏的数据帧: {exc}")

        # GATT 表刚注册完时个别手机/系统会短暂缺少 TX 特征（CharacteristicNotFound）；
        # 不立刻判死，连续重试几次（错开服务可见的瞬间），失败后才报错并断开重连。
        notify_error: Exception | None = None
        for attempt in range(4):
            try:
                await client.start_notify(TX_CHAR_UUID, on_notify)
                notify_error = None
                break
            except Exception as exc:  # noqa: BLE001
                notify_error = exc
                if self._stop_flag.is_set():
                    break
                await asyncio.sleep(0.28)
        if notify_error is not None:
            self._emit_status(STATUS_ERROR, f"订阅遥控端通知失败: {describe_error(notify_error)}")
            try:
                await client.disconnect()
            except Exception:
                pass
            return

        self._connected.set()
        self._sent_messages = 0
        mtu = self._chunk_size(client)
        addr = getattr(device, "address", "")
        self._connected_kind = self._device_kinds.get(addr, "watch" if str(device_label).startswith(self.name_prefix) else "device")
        self._connected_name = str(device_label)
        self._emit_status(STATUS_READY, f"已连接 {device_label}（MTU 分片 {mtu} 字节）")
        log.info("BLE 已连接 %s", device_label)

        sender = asyncio.create_task(self._sender(client, disconnected, mtu))
        try:
            while not disconnected.is_set() and not self._stop_flag.is_set():
                await asyncio.sleep(0.1)
        finally:
            sender.cancel()
            try:
                await sender
            except BaseException:
                pass
            try:
                await asyncio.wait_for(client.disconnect(), timeout=5.0)
            except Exception:
                pass
            self._connected.clear()

    async def _sender(self, client: Any, disconnected: asyncio.Event, mtu: int) -> None:
        q = self._out_q
        assert q is not None
        last_ping = time.monotonic()
        while not disconnected.is_set() and not self._stop_flag.is_set():
            try:
                msg = await asyncio.wait_for(q.get(), timeout=1.0)
            except asyncio.TimeoutError:
                now = time.monotonic()
                if now - last_ping >= 20.0:
                    last_ping = now
                    msg = {"t": "ping"}
                else:
                    continue
            try:
                data = encode_frame(msg)
                for chunk in chunk_bytes(data, mtu):
                    if disconnected.is_set():
                        return
                    await client.write_gatt_char(RX_CHAR_UUID, chunk, response=True)
                self._sent_messages += 1
            except Exception as exc:  # noqa: BLE001
                if isinstance(exc, asyncio.CancelledError):
                    raise
                log.warning("发送 BLE 消息失败: %s", describe_error(exc))
                disconnected.set()
                self._emit_status(STATUS_ERROR, f"发送失败: {describe_error(exc)}")
                return