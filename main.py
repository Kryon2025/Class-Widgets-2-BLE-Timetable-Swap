# -*- coding: utf-8 -*-
"""蓝牙换课 · Class Widgets 2 BLE Timetable Swap —— Class Widgets 2 电脑端插件入口。

通过手机/手表遥控端实现蓝牙换课，手机端和手表端统称为“换课遥控端”。
作用：CW2 装上这个插件后，会通过低功耗蓝牙（BLE）广播成一台可被遥控端发现的电脑端服务；
遥控端（手机 CW2Phone / 手表 CW2Watch）在设置页里通过中国镜像站下载安装后即可：
  * 查看今天的课表（与电脑端组件显示的一致，含调休/换课结果）
  * 交换今天两节课（复用宿主 ClassSwapManager.swapTwoEntries）
  * 对今天或未来某天设置 / 取消调休（复用 configs.schedule.reschedule_day）
  * 单节替换科目、今日套用其他星期的课表、撤销今天的临时换课

插件本身不再内置遥控端 APK（避免 .cwplugin 过大）：APK 在各自独立的 GitHub 仓库里发布，
设置页可一键下载（默认走中国镜像站，失败自动回退 GitHub 直连）。
"""
from __future__ import annotations

import logging
import os
import secrets
import sys
import time
from pathlib import Path
from typing import Any, Optional

from loguru import logger
from PySide6.QtCore import QStandardPaths, QTimer, QUrl, Slot
from PySide6.QtGui import QDesktopServices

# 与 musicborder 相同的兜底：确保能导入同目录的 bridge 包
PLUGIN_DIR = Path(__file__).resolve().parent
if str(PLUGIN_DIR) not in sys.path:
    sys.path.insert(0, str(PLUGIN_DIR))

from ClassWidgets.SDK import CW2Plugin, ConfigBaseModel, PluginAPI

from bridge.apk_download import APK_SPECS, PHONE_REPO_URL, PLUGIN_REPO_URL, WATCH_REPO_URL, ApkDownloadManager
from bridge.bridge_manager import BridgeManager
from bridge.host_service import HostService, generate_pair_code
from bridge.logbook import ALLOWED_RETENTION_DAYS, DEFAULT_RETENTION_DAYS, LogBook, normalize_retention_days
from bridge.protocol import describe_error

PLUGIN_ID = "com.kryon.cw2watch"
PLUGIN_VERSION = "0.4.0"


class _LoguruBridge(logging.Handler):
    """把 bridge/* 的 stdlib logging 转到宿主的 loguru 日志文件，方便设置页/日志排障。"""

    def __init__(self) -> None:
        super().__init__()
        self.enabled = True

    def emit(self, record: logging.LogRecord) -> None:
        if not getattr(self, "enabled", True):
            return
        try:
            level = record.levelname if record.levelname in ("DEBUG", "INFO", "WARNING", "ERROR", "CRITICAL") else "INFO"
            logger.opt(depth=1).log(level, "[cw2watch] " + record.getMessage())
        except Exception:
            pass


class WatchConfig(ConfigBaseModel):
    """插件配置（由主程序持久化在 configs.json 的 plugins.configs.<id>）。"""

    enabled: bool = True
    pair_code: str = ""
    host_id: str = ""
    bound_devices: dict[str, str] = {}
    device_names: dict[str, str] = {}
    # 同时发现手机与手表时优先连接哪一类：True=手机，False=手表
    prefer_phone: bool = True
    # 是否记录插件日志（蓝牙连接、配对、同步与错误）及自动清理保留天数
    record_logs: bool = True
    log_retention_days: int = DEFAULT_RETENTION_DAYS


class Plugin(CW2Plugin):
    def __init__(self, api: PluginAPI) -> None:
        super().__init__(api)
        self._config = WatchConfig()
        self._service: Optional[HostService] = None
        self._manager: Optional[BridgeManager] = None
        self._settings_page = PLUGIN_DIR / "qml" / "settings.qml"
        self._runtime_error = ""
        self._start_timer: Optional[QTimer] = None
        self._log_handler: Optional[_LoguruBridge] = None
        self._apk_downloads: Optional[ApkDownloadManager] = None
        self._logbook: Optional[LogBook] = None
        self._add_device: Optional[dict[str, Any]] = None
        self._notify_provider: Any = None

    # ── 生命周期 ─────────────────────────────────────────────

    def on_load(self) -> None:
        # 主程序 CW2Plugin.on_load() 会 logger.debug(self.meta)，其中 meta["icon"] 是
        # QUrl.fromLocalFile(...)；插件目录含中文（如「二次插件测试」便携版的数据目录）时
        # PySide6 的 QUrl.__repr__ 会抛 UnicodeDecodeError，打断基类 on_load
        # （此时 pid / 后端注册 / 当前插件上下文都已设置好，只是 initialized 还没发）。
        # 捕获后补齐上下文并补发 initialized，再继续插件自己的加载。
        try:
            super().on_load()
        except (UnicodeDecodeError, UnicodeEncodeError):
            try:
                if not self.pid:
                    self.pid = self.meta.get("id")
                if self.pid:
                    from src.core.plugin.bridge import PluginBackendBridge
                    PluginBackendBridge.register_backend(self.pid, self)
                    self.api.set_current_plugin(self)
            except Exception:
                pass
            try:
                self.initialized.emit()
            except Exception:
                pass
        if not self.pid:
            logger.warning("[cw2watch] 缺少插件 id，未启动")
            return
        try:
            handler = _LoguruBridge()
            bridge_logger = logging.getLogger("cw2watch")
            bridge_logger.setLevel(logging.INFO)
            bridge_logger.propagate = False
            bridge_logger.addHandler(handler)
            self._log_handler = handler
        except Exception:
            pass
        try:
            self.api.config.register_plugin_model(self.pid, self._config)
        except Exception as exc:  # noqa: BLE001
            logger.exception(f"[cw2watch] 注册配置模型失败: {exc}")
        self._normalize_config()
        # 注册官方灵动通知提供者（供扫描发现 / 已连接提示使用）；不镜像为系统通知
        try:
            self._notify_provider = self.api.notification.register_provider(
                provider_id=getattr(self, "pid", None) or PLUGIN_ID,
                name="蓝牙换课",
                icon="icon.png",
                use_system_notify=False,
            )
        except Exception as exc:  # noqa: BLE001
            self._notify_provider = None
            logger.warning(f"[cw2watch] 注册灵动通知提供者失败: {exc}")
        try:
            self._logbook = LogBook(
                PLUGIN_DIR / "logs",
                enabled=bool(getattr(self._config, "record_logs", True)),
                retention_days=normalize_retention_days(getattr(self._config, "log_retention_days", DEFAULT_RETENTION_DAYS)),
            )
            if self._log_handler is not None:
                self._log_handler.enabled = bool(getattr(self._config, "record_logs", True))
        except Exception as exc:  # noqa: BLE001
            self._logbook = None
            logger.warning(f"[cw2watch] 初始化日志簿失败: {exc}")
        try:
            self._service = HostService(
                app=self.api._app,
                config=self._config,
                plugin_version=PLUGIN_VERSION,
                save=self._save_config,
            )
            self._manager = BridgeManager(self._service, parent=self)
            self._manager.configure_logging(self._logbook, bool(getattr(self._config, "record_logs", True)))
            self._manager.set_notify_callback(self._notify)
        except Exception as exc:  # noqa: BLE001
            logger.exception(f"[cw2watch] 初始化桥接失败: {exc}")
            self._runtime_error = describe_error(exc)
        try:
            self.api.ui.register_settings_page(
                qml_path=str(self._settings_page),
                title="蓝牙换课",
                icon="ic_fluent_watch_20_regular",
            )
        except Exception as exc:  # noqa: BLE001
            logger.warning(f"[cw2watch] 注册设置页失败: {exc}")
        if self._config.enabled:
            self._start_timer = QTimer(self)
            self._start_timer.setSingleShot(True)
            self._start_timer.timeout.connect(self._start_bridge)
            self._start_timer.start(1200)
        logger.info("[cw2watch] 插件已加载")

    def on_unload(self) -> None:
        try:
            if self._start_timer is not None:
                self._start_timer.stop()
                self._start_timer = None
        except Exception:
            pass
        try:
            if self._manager is not None:
                self._manager.stop()
        except Exception as exc:  # noqa: BLE001
            logger.warning(f"[cw2watch] 停止桥接失败: {exc}")
        try:
            self.api.ui.unregister_settings_page(str(self._settings_page))
        except Exception:
            pass
        self._manager = None
        self._service = None
        self._notify_provider = None
        try:
            if self._log_handler is not None:
                logging.getLogger("cw2watch").removeHandler(self._log_handler)
                self._log_handler = None
        except Exception:
            pass
        logger.info("[cw2watch] 插件已卸载")

    # ── 内部 ────────────────────────────────────────────────

    def _normalize_config(self) -> None:
        changed = False
        code = str(getattr(self._config, "pair_code", "") or "")
        if len(code) != 6 or not code.isdigit():
            self._config.pair_code = generate_pair_code()
            changed = True
        host_id = str(getattr(self._config, "host_id", "") or "").strip()
        if len(host_id) < 8:
            # 每台电脑一个稳定 ID；手表按它保存多台电脑各自的配对 token
            self._config.host_id = secrets.token_hex(8)
            changed = True
        if not isinstance(getattr(self._config, "bound_devices", None), dict):
            self._config.bound_devices = {}
            changed = True
        if not isinstance(getattr(self._config, "device_names", None), dict):
            self._config.device_names = {}
            changed = True
        if not isinstance(getattr(self._config, "prefer_phone", None), bool):
            self._config.prefer_phone = True
            changed = True
        if not isinstance(getattr(self._config, "record_logs", None), bool):
            self._config.record_logs = True
            changed = True
        days = normalize_retention_days(getattr(self._config, "log_retention_days", DEFAULT_RETENTION_DAYS))
        if getattr(self._config, "log_retention_days", None) != days:
            self._config.log_retention_days = days
            changed = True
        if changed:
            self._save_config()

    def _apply_logging_settings(self) -> None:
        enabled = bool(getattr(self._config, "record_logs", True))
        days = normalize_retention_days(getattr(self._config, "log_retention_days", DEFAULT_RETENTION_DAYS))
        if self._logbook is not None:
            try:
                self._logbook.configure(enabled, days)
            except Exception:
                pass
        if self._manager is not None:
            try:
                self._manager.configure_logging(self._logbook, enabled)
            except Exception:
                pass
        if self._log_handler is not None:
            self._log_handler.enabled = enabled

    def _save_config(self) -> None:
        try:
            self.api.config.save()
        except Exception as exc:  # noqa: BLE001
            logger.warning(f"[cw2watch] 保存配置失败: {exc}")

    def _start_bridge(self) -> None:
        if self._manager is None or not self._config.enabled:
            return
        if self._manager.running:
            return
        try:
            from bridge.runtime_libs import activate_runtime
            ok, info = activate_runtime(PLUGIN_DIR)
            if ok:
                self._runtime_error = ""
                logger.info(f"[cw2watch] 蓝牙运行库就绪: {info}")
            else:
                self._runtime_error = f"蓝牙运行库解包失败: {info}"
                logger.error(f"[cw2watch] {self._runtime_error}")
        except Exception as exc:  # noqa: BLE001
            self._runtime_error = describe_error(exc)
            logger.exception("[cw2watch] 准备蓝牙运行库失败")
        try:
            self._manager.start()
        except Exception as exc:  # noqa: BLE001
            self._runtime_error = describe_error(exc)
            logger.exception("[cw2watch] 启动蓝牙桥接失败")

    # ── 设置页 backend（QML 里通过 backend.xxx() 调用）────────────

    def _notify(self, title: str, message: str = "", level: int = 0, duration: int = 4000) -> None:
        """向官方灵动通知提供者推送一条通知；由宿主通知设置统一管控是否显示/播放提示音。"""
        provider = self._notify_provider
        if provider is None:
            return
        try:
            provider.push(level=int(level), title=str(title), message=str(message or ""), duration=int(duration), closable=True)
        except Exception as exc:  # noqa: BLE001
            logger.warning(f"[cw2watch] 发送灵动通知失败: {exc}")

    def _add_device_state(self) -> dict[str, Any]:
        """添加设备向导的当前状态；pair_ok 且晚于本次向导开始即视为绑定成功。"""
        session = self._add_device
        if not session:
            return {"active": False, "status": "idle", "kind": "", "code": "", "deviceName": "", "deviceId": ""}
        if session.get("status") == "waiting" and self._service is not None:
            try:
                paired_at = float(getattr(self._service, "last_pair_at", 0.0) or 0.0)
            except (TypeError, ValueError):
                paired_at = 0.0
            if paired_at >= float(session.get("started_at", 0.0)):
                session["status"] = "success"
                session["deviceName"] = str(getattr(self._service, "last_paired_device_name", "") or "新设备")
                session["deviceId"] = str(getattr(self._service, "last_paired_device_id", "") or "")
        return {
            "active": True,
            "status": str(session.get("status", "waiting")),
            "kind": str(session.get("kind", "other")),
            "code": str(getattr(self._config, "pair_code", "") or session.get("code", "")),
            "deviceName": str(session.get("deviceName", "")),
            "deviceId": str(session.get("deviceId", "")),
        }

    @Slot(str, result="QVariantMap")
    def beginAddDevice(self, kind: str) -> dict[str, Any]:
        """打开添加设备窗口的下一步：建立随机配对码并开始等待新设备绑定。"""
        category = str(kind or "other")
        if category not in ("watch", "phone", "other"):
            category = "other"
        self._config.pair_code = generate_pair_code()
        self._save_config()
        self._add_device = {
            "kind": category,
            "code": str(self._config.pair_code),
            "started_at": time.time(),
            "status": "waiting",
            "deviceName": "",
            "deviceId": "",
        }
        if self._config.enabled:
            try:
                self._start_bridge()
            except Exception:
                pass
        return self._add_device_state()

    @Slot(result="QVariantMap")
    def getAddDeviceState(self) -> dict[str, Any]:
        return self._add_device_state()

    @Slot()
    def cancelAddDevice(self) -> None:
        self._add_device = None

    @Slot(result="QVariantMap")
    def getWatchStatus(self) -> dict[str, Any]:
        snap: dict[str, Any] = {}
        if self._manager is not None:
            try:
                snap = self._manager.status_snapshot()
            except Exception as exc:  # noqa: BLE001
                snap = {"label": "状态读取失败", "detail": describe_error(exc)}
        names = self._config.device_names if isinstance(self._config.device_names, dict) else {}
        bound = []
        for device_id in (self._config.bound_devices or {}):
            bound.append({"id": device_id, "name": names.get(device_id, "遥控端")})
        if self._logbook is not None:
            try:
                self._logbook.maintain()
            except Exception:
                pass
        download_dir = self._download_dir()
        try:
            downloads = self._apk_download_manager().snapshot()
        except Exception:
            downloads = {}
        return {
            "enabled": bool(self._config.enabled),
            "pairCode": str(self._config.pair_code or ""),
            "statusLabel": snap.get("label", "未启动"),
            "statusDetail": snap.get("detail", ""),
            "connected": bool(snap.get("connected")),
            "authed": bool(snap.get("authed")),
            "deviceName": snap.get("deviceName", ""),
            "deviceId": snap.get("deviceId", ""),
            "commands": int(snap.get("commands", 0)),
            "lastSync": snap.get("lastSync", ""),
            "lastReady": snap.get("lastReady", ""),
            "lastError": snap.get("lastError", ""),
            "runtimeError": self._runtime_error,
            "log": snap.get("log", []),
            "boundDevices": bound,
            "hostName": self._service.host_name if self._service else "",
            "hostId": str(self._config.host_id or ""),
            "apkDownloads": downloads,
            "downloadDir": str(download_dir),
            "repos": {"plugin": PLUGIN_REPO_URL, "phone": PHONE_REPO_URL, "watch": WATCH_REPO_URL},
            "pluginDir": str(PLUGIN_DIR),
            "version": PLUGIN_VERSION,
            "preferPhone": bool(getattr(self._config, "prefer_phone", True)),
            "recordLogs": bool(getattr(self._config, "record_logs", True)),
            "logRetentionDays": int(self._logbook.retention_days if self._logbook is not None else normalize_retention_days(getattr(self._config, "log_retention_days", DEFAULT_RETENTION_DAYS))),
            "logPath": str(self._logbook.path) if self._logbook is not None else "",
        }

    @Slot(bool)
    def setPreferPhone(self, value: bool) -> None:
        # 设置优先连接手机（True）还是手表（False）；切换后自动重连偏好设备。
        value = bool(value)
        if bool(getattr(self._config, "prefer_phone", True)) == value:
            return
        self._config.prefer_phone = value
        self._save_config()
        if self._manager is not None:
            self._manager.set_prefer_phone(value)

    @Slot(bool)
    def setRecordLogs(self, value: bool) -> None:
        """允许用户决定是否记录插件日志；关闭只停止新增，已有日志仍按保留天数清理。"""
        value = bool(value)
        if bool(getattr(self._config, "record_logs", True)) == value:
            return
        self._config.record_logs = value
        self._save_config()
        self._apply_logging_settings()

    @Slot(int)
    def setLogRetentionDays(self, days: int) -> None:
        """设置日志自动清理的保留天数（1/3/7/14/30 天）。"""
        try:
            value = int(days)
        except (TypeError, ValueError):
            return
        if value not in ALLOWED_RETENTION_DAYS:
            value = DEFAULT_RETENTION_DAYS
        if int(getattr(self._config, "log_retention_days", DEFAULT_RETENTION_DAYS)) == value:
            return
        self._config.log_retention_days = value
        self._save_config()
        self._apply_logging_settings()

    @Slot(result=bool)
    def clearWatchLogs(self) -> bool:
        """立即清空已有日志（不改变是否记录日志的设置）。"""
        ok = False
        if self._logbook is not None:
            try:
                ok = self._logbook.clear()
            except Exception:
                ok = False
        if self._manager is not None:
            try:
                self._manager.recent_log.clear()
            except Exception:
                pass
        return ok

    @Slot(bool)
    def setEnabled(self, value: bool) -> None:
        value = bool(value)
        if self._config.enabled == value:
            return
        self._config.enabled = value
        self._save_config()
        if value:
            self._start_bridge()
        elif self._manager is not None:
            self._manager.stop()

    @Slot(result=str)
    def regeneratePairCode(self) -> str:
        self._config.pair_code = generate_pair_code()
        self._save_config()
        return self._config.pair_code

    @Slot(str, result=bool)
    def unbindDevice(self, device_id: str) -> bool:
        device_id = str(device_id or "")
        bound = dict(self._config.bound_devices or {})
        if device_id not in bound:
            return False
        bound.pop(device_id, None)
        names = dict(self._config.device_names or {})
        names.pop(device_id, None)
        self._config.bound_devices = bound
        self._config.device_names = names
        self._save_config()
        if self._service is not None and self._service.device_id == device_id:
            self._service.authed = False
        if self._manager is not None:
            self._manager.notify_pair_required("unbound")
        return True

    @Slot(result=bool)
    def clearBoundDevices(self) -> bool:
        self._config.bound_devices = {}
        self._config.device_names = {}
        self._save_config()
        if self._service is not None:
            self._service.authed = False
        if self._manager is not None:
            self._manager.notify_pair_required("unbound")
        return True

    @Slot(result=bool)
    def pushNow(self) -> bool:
        if self._manager is None:
            return False
        return self._manager.push_state(force=True)

    # ── 遥控端 APK 下载（中国镜像站优先）────────────────────────

    def _download_dir(self) -> Path:
        """下载目录：系统「下载」文件夹下的 CW2Watch（失败时退回用户主目录的 Downloads）。"""
        base = ""
        try:
            base = QStandardPaths.writableLocation(QStandardPaths.DownloadLocation) or ""
        except Exception:
            base = ""
        if not base:
            base = str(Path.home() / "Downloads")
        return Path(base) / "CW2Watch"

    def _apk_download_manager(self) -> ApkDownloadManager:
        if self._apk_downloads is None:
            self._apk_downloads = ApkDownloadManager(self._download_dir())
        return self._apk_downloads

    @Slot(str, bool, result=bool)
    def downloadApk(self, kind: str, use_mirror: bool = True) -> bool:
        """下载遥控端 APK。kind: phone=手机端 CW2Phone / watch=手表端 CW2Watch。
        use_mirror=True 优先走中国镜像站，失败自动回退 GitHub 直连；False 直接 GitHub 直连。"""
        kind = str(kind or "")
        if kind not in APK_SPECS:
            return False
        try:
            started = self._apk_download_manager().start(kind, bool(use_mirror))
            if started:
                logger.info(f"[cw2watch] 开始下载 {APK_SPECS[kind]['filename']}（mirror={bool(use_mirror)}）")
            return started
        except Exception as exc:  # noqa: BLE001
            logger.warning(f"[cw2watch] 启动 APK 下载失败: {exc}")
            return False

    @Slot(result=bool)
    def openApkFolder(self) -> bool:
        """打开遥控端 APK 的下载文件夹（不存在时自动创建）。"""
        folder = self._download_dir()
        try:
            folder.mkdir(parents=True, exist_ok=True)
            return bool(QDesktopServices.openUrl(QUrl.fromLocalFile(str(folder))))
        except Exception as exc:  # noqa: BLE001
            logger.warning(f"[cw2watch] 打开下载文件夹失败: {exc}")
            return False

    @Slot(result=str)
    def getWatchApkPath(self) -> str:
        return str(self._download_dir() / APK_SPECS["watch"]["filename"])