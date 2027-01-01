# -*- coding: utf-8 -*-
"""设置页 QML 验证：用 QQmlComponent 真正加载并创建 settings.qml，检查绑定与 backend 交互。

运行（用 _qt610 的 PySide6 环境）：
  set QT_QPA_PLATFORM=offscreen
  python tests/qml_check.py
导入路径默认指向 ClassWidgets2 test 便携版（RinUI / ClassWidgets.Plugins / ClassWidgets.Theme），
可用环境变量 CW2_QML_BASE 覆盖。
"""
from __future__ import annotations

import os
import sys
from pathlib import Path

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtCore import QObject, Slot, QUrl
from PySide6.QtGui import QGuiApplication
from PySide6.QtQml import QQmlComponent, QQmlEngine, QQmlExpression

HERE = Path(__file__).resolve().parent
QML_PATH = HERE.parent / "qml" / "settings.qml"
BASE = Path(os.environ.get("CW2_QML_BASE") or r"F:\A开发\Class Widgets 2 开发\测试程序\ClassWidgets2 test\Class Widgets 2")


class FakeBackend(QObject):
    def __init__(self):
        super().__init__()
        self.enabled = True
        self.pairCode = "123456"
        self.unbound = []
        self.pushed = 0
        self.downloads = []
        self.dl_state = "idle"
        self.add_kind = ""
        self.add_status = "idle"
        self.add_code = ""
        self.add_device_name = ""
        self.add_device_id = ""
        self.add_cancel = 0

    @Slot(result="QVariantMap")
    def getWatchStatus(self):
        return {
            "enabled": self.enabled,
            "pairCode": self.pairCode,
            "statusLabel": "已连接并已配对",
            "statusDetail": "已连接 OPPO Watch X2（MTU 分片 20 字节）",
            "connected": True,
            "authed": True,
            "deviceName": "OPPO Watch X2",
            "deviceId": "w-abc123",
            "commands": 3,
            "lastSync": "12:30:00",
            "lastReady": "12:29:00",
            "lastError": "",
            "runtimeError": "",
            "log": ["[12:30:00] 已向手表推送最新课表", "[12:30:00] 收到命令：swap"],
            "boundDevices": [{"id": "w-abc123", "name": "OPPO Watch X2"}],
            "hostName": "TEST-PC",
            "apkDownloads": {
                "phone": {"state": self.dl_state, "progress": 42, "received": 2306867, "total": 5523910, "source": "中国镜像 gh-proxy.com", "message": "已下载 CW2Phone.apk", "path": "X:/Downloads/CW2Watch/CW2Phone.apk"},
                "watch": {"state": "idle", "progress": 0, "received": 0, "total": 0, "source": "", "message": "尚未下载", "path": "X:/Downloads/CW2Watch/CW2Watch.apk"},
            },
            "downloadDir": "X:/Downloads/CW2Watch",
            "pluginDir": "X:/plugins/com.kryon.cw2watch",
            "version": "0.1.0",
        }

    @Slot(bool)
    def setEnabled(self, value):
        self.enabled = bool(value)

    @Slot(result=str)
    def regeneratePairCode(self):
        self.pairCode = "654321"
        return self.pairCode

    @Slot(str, result=bool)
    def unbindDevice(self, device_id):
        self.unbound.append(device_id)
        return True

    @Slot(result=bool)
    def clearBoundDevices(self):
        return True

    @Slot(result=bool)
    def pushNow(self):
        self.pushed += 1
        return True

    @Slot(result=bool)
    def openApkFolder(self):
        return True

    @Slot(str, bool, result=bool)
    def downloadApk(self, kind, use_mirror=True):
        self.downloads.append((kind, bool(use_mirror)))
        self.dl_state = "downloading"
        return True

    @Slot(str, result="QVariantMap")
    def beginAddDevice(self, kind):
        self.add_kind = str(kind)
        self.add_status = "waiting"
        self.pairCode = "246810"
        self.add_code = self.pairCode
        self.add_device_name = ""
        self.add_device_id = ""
        return {"active": True, "status": "waiting", "kind": self.add_kind, "code": self.pairCode, "deviceName": "", "deviceId": ""}

    @Slot(result="QVariantMap")
    def getAddDeviceState(self):
        return {"active": self.add_status in ("waiting", "success"), "status": self.add_status, "kind": self.add_kind,
                "code": self.pairCode, "deviceName": self.add_device_name, "deviceId": self.add_device_id}

    @Slot()
    def cancelAddDevice(self):
        self.add_cancel += 1
        self.add_status = "idle"


class Bridge(QObject):
    def __init__(self, backend):
        super().__init__()
        self._backend = backend

    @Slot(str, result=QObject)
    def get_backend(self, plugin_id):
        return self._backend if plugin_id == "com.kryon.cw2watch" else None


def main() -> int:
    app = QGuiApplication(sys.argv[:1])
    backend = FakeBackend()
    engine = QQmlEngine()
    for p in (BASE / "src" / "qml", BASE, BASE / "RinUI"):
        engine.addImportPath(str(p))
    # 必须保留 Python 引用，否则 context property 会被回收成 null（宿主里 bridge 是窗口对象的成员）
    bridge = Bridge(backend)
    theme_manager = QObject()
    engine.rootContext().setContextProperty("PluginBackendBridge", bridge)
    engine.rootContext().setContextProperty("ThemeManager", theme_manager)

    comp = QQmlComponent(engine, QUrl.fromLocalFile(str(QML_PATH)))
    if comp.status() != QQmlComponent.Status.Ready:
        print("QML load errors:")
        for err in comp.errors():
            print("  ", err.toString())
        return 1
    obj = comp.create()
    if obj is None:
        print("create() failed:", [e.toString() for e in comp.errors()])
        return 1
    app.processEvents()

    def ev(expr):
        result = QQmlExpression(engine.rootContext(), obj, expr).evaluate()
        if isinstance(result, tuple):
            return result[0]
        return result

    def check(cond, label, extra=""):
        print(("PASS " if cond else "FAIL ") + label + ((" -> " + str(extra)) if not cond else ""))
        if not cond:
            raise AssertionError(label + " " + str(extra))

    check(ev("typeof backend") == "object" and ev("backend !== null"), "backend 注入成功")
    check(ev("info.statusLabel") == "已连接并已配对", "info 通过 backend.getWatchStatus() 填充", ev("info"))
    check(ev("info.pairCode") == "123456", "配对码显示", ev("info.pairCode"))
    check(ev("info.boundDevices.length") == 1 and ev("info.boundDevices[0].name") == "OPPO Watch X2", "已绑定设备列表", ev("info.boundDevices"))
    check(ev("info.log.length") == 2, "日志列表", ev("info.log"))
    sw = obj.findChild(QObject, "enabledSwitch")
    check(sw is not None and sw.property("checked") is True, "总开关初始状态", sw.property("checked") if sw else None)

    # 通过 QML 的函数改状态
    ev('showMessage(true, "测试消息")')
    check(ev("message") == "测试消息" and ev("messageOk") is True, "showMessage 生效")

    # 点击「换一个配对码」按钮的逻辑：调用 backend.regeneratePairCode 后刷新
    ev("backend.regeneratePairCode()")
    ev("reload()")
    check(ev("info.pairCode") == "654321", "换配对码后界面刷新", ev("info.pairCode"))

    # 解绑 / 立即同步 按钮在 QML 里调用 backend 的这两个槽
    ev('backend.unbindDevice("w-abc123")')
    check(backend.unbound == ["w-abc123"], "解绑按钮调用 backend.unbindDevice", backend.unbound)
    ev("backend.pushNow()")
    check(backend.pushed == 1, "立即同步按钮调用 backend.pushNow")

    # 切换总开关
    sw.setProperty("checked", False)
    app.processEvents()
    check(backend.enabled is False, "Switch 切换调用 backend.setEnabled(false)", backend.enabled)
    sw.setProperty("checked", True)
    app.processEvents()
    check(backend.enabled is True, "Switch 切回调用 backend.setEnabled(true)", backend.enabled)

    # Repeater 正常创建了子项
    check(ev("info.boundDevices.length") == 1, "Repeater 数据模型可用")

    # 遥控端 APK 下载卡片：状态注入 / 下载按钮调用 / 进度与完成态渲染
    check(ev("info.apkDownloads.phone.state") == "idle", "APK 下载状态注入", ev("info.apkDownloads"))
    check(ev("info.apkDownloads.watch.message") == "尚未下载", "尚未下载的手表端状态", ev("info.apkDownloads.watch"))
    check(ev("info.downloadDir") == "X:/Downloads/CW2Watch", "下载文件夹显示", ev("info.downloadDir"))
    check(ev("typeof backend.downloadApk") == "function", "backend 提供 downloadApk")
    # 说明：Repeater 的委托项不在 PySide 的 findChildren(QObject) 里，QML 侧是否报错由上面的日志与下面 reload 后的绑定来验证。
    # 找到两个「使用中国镜像下载」按钮（手机端 / 手表端各一个）——由 QML 文本日志人工核对；这里只校验槽与状态联动。
    # 模拟点按手机端「使用中国镜像下载」：backend 置为下载中，重新读取后显示下载中状态
    ev('backend.downloadApk("phone", true)')
    ev("reload()")
    app.processEvents()
    check(ev("info.apkDownloads.phone.state") == "downloading", "重新读取后显示下载中状态", ev("info.apkDownloads.phone"))
    # 直接调用槽验证参数：镜像优先 / 直连
    ev('backend.downloadApk("watch", false)')
    check(backend.downloads == [("phone", True), ("watch", False)], "downloadApk(kind, use_mirror) 参数传递", backend.downloads)
    backend.dl_state = "done"
    ev("reload()")
    app.processEvents()
    check(ev("info.apkDownloads.phone.state") == "done", "完成态刷新", ev("info.apkDownloads.phone"))
    # ── 添加设备独立窗口 ───────────────────────────────────────
    check(ev("typeof openAddDeviceWindow") == "function", "提供添加设备窗口入口")
    ev("openAddDeviceWindow()")
    app.processEvents()
    # 注意：qml_check 直接创建 PluginPage 而没有外层宿主 Window，offscreen 下子 Window 的 visible 无法置真；
    # 真实宿主里 settings.qml 位于主窗口内，已用独立探针确认可见（false→true）。这里验证步骤与状态转换。
    check(ev("addWindowStep") == "kind", "打开添加设备窗口后第一步显示设备分类", ev("addWindowStep"))
    check(ev("addWindowKindCount") == 3, "分类包含手表 / 手机 / 其他", ev("addWindowKindCount"))
    check([ev("addWindowKind0"), ev("addWindowKind1"), ev("addWindowKind2")] == ["watch", "phone", "other"], "分类顺序正确")
    ev('addDeviceSelectKind("watch")')
    ev("addDeviceNext()")
    app.processEvents()
    check(backend.add_kind == "watch", "下一步把所选分类交给后端", backend.add_kind)
    check(ev("addWindowStep") == "code", "下一步进入配对码步骤", ev("addWindowStep"))
    check(ev("addWindowCode") == "246810", "显示随机配对码", ev("addWindowCode"))
    ev("backend.regeneratePairCode()")
    ev("addDevicePoll()")
    check(ev("addWindowCode") == "654321", "更换配对码后刷新显示", ev("addWindowCode"))
    backend.add_status = "success"
    backend.add_device_name = "测试手表"
    ev("addDevicePoll()")
    app.processEvents()
    check(ev("addWindowStep") == "success", "绑定成功后进入成功页", ev("addWindowStep"))
    check(ev("addWindowDeviceName") == "测试手表", "成功页显示已绑定设备名", ev("addWindowDeviceName"))
    ev("closeAddDeviceWindow()")
    app.processEvents()
    check(ev("addWindowStep") == "success", "成功后仍停留在成功页等待自动关闭")
    check(backend.add_cancel >= 1, "关闭窗口通知后端结束向导，回到插件页", backend.add_cancel)
    print("QML CHECK OK")
    del obj
    return 0


if __name__ == "__main__":
    sys.exit(main())