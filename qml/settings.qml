import QtQuick
import QtQuick.Controls
import QtQuick.Layouts
import RinUI
import ClassWidgets.Plugins

// 蓝牙换课 · Class Widgets 2 BLE Timetable Swap —— 设置页（主程序：设置 → 插件 → 蓝牙换课）
// backend 由 PluginPage 自动注入（PluginBackendBridge.get_backend(pluginId)），
// 它就是 main.py 里的 Plugin 对象；下面所有数据都通过 backend.getWatchStatus() 定时拉取。
PluginPage {
    id: page
    pluginId: "com.kryon.cw2watch"
    title: "蓝牙换课"

    property var info: ({})
    property bool ready: false
    property string message: ""
    property bool messageOk: true

    Component.onCompleted: {
        reload()
        ready = true
    }
    onBackendChanged: {
        if (backend) reload()
    }

    // 蓝牙连接 / 最近同步时间都是后台线程异步变化的，每秒刷新一次即可
    Timer {
        interval: 1000
        running: true
        repeat: true
        onTriggered: page.reload()
    }

    function reload() {
        if (!backend) return
        var s = backend.getWatchStatus()
        if (s) info = s
    }

    function showMessage(ok, text) {
        messageOk = ok
        message = text
    }

    SettingCard {
        Layout.fillWidth: true
        icon.name: "ic_fluent_watch_20_regular"
        title: "蓝牙换课 · Class Widgets 2 BLE Timetable Swap"
        description: "通过手机/手表遥控端实现蓝牙换课，手机端和手表端统称为“换课遥控端”。电脑端通过低功耗蓝牙（BLE）等待遥控端连接：打开手机端 CW2Phone 或手表端 CW2Watch，即可查看今日课表、互换两节课、换成其他科目、设置调休。"

        Switch {
            id: enabledSwitch
            objectName: "enabledSwitch"
            checked: page.info.enabled === true
            onCheckedChanged: {
                if (page.ready && backend && checked !== (page.info.enabled === true)) {
                    backend.setEnabled(checked)
                    page.reload()
                }
            }
        }
    }

    SettingCard {
        Layout.fillWidth: true
        title: "连接状态"
        description: "电脑端广播 CW2 蓝牙服务，换课遥控端（手机端 CW2Phone 或手表端 CW2Watch）打开后会等待连接；同一时刻只连接一台设备。"

        ColumnLayout {
            Layout.fillWidth: true
            spacing: 6

            RowLayout {
                spacing: 8
                Rectangle {
                    width: 10
                    height: 10
                    radius: 5
                    color: page.info.authed === true
                           ? Theme.currentTheme.colors.systemSuccessColor
                           : (page.info.connected === true
                              ? Theme.currentTheme.colors.systemCautionColor
                              : Theme.currentTheme.colors.textSecondaryColor)
                }
                Text {
                    font.bold: true
                    text: page.info.statusLabel || "未启动"
                }
            }

            Text {
                Layout.fillWidth: true
                wrapMode: Text.Wrap
                color: Theme.currentTheme.colors.textColor
                text: "当前状态：" + (page.info.statusDetail || "—")
            }

            RowLayout {
                Layout.fillWidth: true
                spacing: 10
                ColumnLayout {
                    Layout.fillWidth: true
                    spacing: 2
                    Text {
                        text: "优先连接手机"
                        font.bold: true
                        color: Theme.currentTheme.colors.textColor
                    }
                    Text {
                        Layout.fillWidth: true
                        wrapMode: Text.Wrap
                        font.pixelSize: 12
                        color: Theme.currentTheme.colors.textSecondaryColor
                        text: "开启后同时搜索到手机和手表时优先连接手机（手机端 CW2 课表）；关闭则优先手表。切换后会自动重新连接。"
                    }
                }
                Switch {
                    id: preferPhoneSwitch
                    objectName: "preferPhoneSwitch"
                    checked: page.info.preferPhone === true
                    onCheckedChanged: {
                        if (page.ready && backend && checked !== (page.info.preferPhone === true)) {
                            backend.setPreferPhone(checked)
                            page.reload()
                        }
                    }
                }
            }

            Text {
                Layout.fillWidth: true
                wrapMode: Text.Wrap
                color: Theme.currentTheme.colors.textColor
                text: "当前/上次连接设备：" + (page.info.deviceName
                      ? page.info.deviceName + "（" + page.info.deviceId + "）"
                      : "无")
            }

            Text {
                Layout.fillWidth: true
                wrapMode: Text.Wrap
                color: Theme.currentTheme.colors.textSecondaryColor
                text: "最近同步：" + (page.info.lastSync || "尚未同步")
                      + ((page.info.commands || 0) > 0 ? "　已执行 " + page.info.commands + " 条遥控端命令" : "")
            }

            Text {
                Layout.fillWidth: true
                wrapMode: Text.Wrap
                visible: !!(page.info.lastError || "")
                color: Theme.currentTheme.colors.systemCriticalColor
                text: "最近错误：" + (page.info.lastError || "")
            }

            Text {
                Layout.fillWidth: true
                wrapMode: Text.Wrap
                visible: !!(page.info.runtimeError || "")
                color: Theme.currentTheme.colors.systemCriticalColor
                text: "" + (page.info.runtimeError || "")
            }
        }
    }

    SettingCard {
        Layout.fillWidth: true
        icon.name: "ic_fluent_password_20_regular"
        title: "配对码"
        description: "在换课遥控端（手机端 CW2Phone 或手表端 CW2Watch）的配对页输入这 6 位数字即可绑定。配对码不会随重启改变；重新生成后，已绑定的遥控端不受影响。"

        ColumnLayout {
            Layout.fillWidth: true
            spacing: 8

            RowLayout {
                spacing: 14
                Text {
                    font.family: "Consolas"
                    font.pixelSize: 30
                    font.bold: true
                    color: Theme.currentTheme.colors.primaryColor
                    text: page.info.pairCode || "······"
                }
                Button {
                    text: "换一个配对码"
                    onClicked: {
                        if (!backend) return
                        var code = backend.regeneratePairCode()
                        page.showMessage(true, "新的配对码：" + code)
                        page.reload()
                    }
                }
            }

            Text {
                Layout.fillWidth: true
                wrapMode: Text.Wrap
                color: Theme.currentTheme.colors.textSecondaryColor
                text: "电脑名：" + (page.info.hostName || "—")
            }
        }
    }

    SettingCard {
        Layout.fillWidth: true
        icon.name: "ic_fluent_phone_check_update_20_regular"
        title: "已配对的遥控端"
        description: "换手机/手表、或把设备送修前，可以在这里解除绑定。"

        ColumnLayout {
            Layout.fillWidth: true
            spacing: 8

            Text {
                visible: (page.info.boundDevices || []).length === 0
                color: Theme.currentTheme.colors.textSecondaryColor
                text: "还没有遥控端完成配对。"
            }

            Repeater {
                model: page.info.boundDevices || []
                delegate: RowLayout {
                    Layout.fillWidth: true
                    spacing: 10
                    Text {
                        Layout.fillWidth: true
                        wrapMode: Text.Wrap
                        color: Theme.currentTheme.colors.textColor
                        text: modelData.name + "（" + modelData.id + "）"
                    }
                    Button {
                        text: "解绑"
                        onClicked: {
                            if (!backend) return
                            page.showMessage(true, "已解绑 " + modelData.name)
                            backend.unbindDevice(modelData.id)
                            page.reload()
                        }
                    }
                }
            }

            Button {
                visible: (page.info.boundDevices || []).length > 0
                text: "解除全部绑定"
                onClicked: {
                    if (!backend) return
                    backend.clearBoundDevices()
                    page.showMessage(true, "已解除全部绑定")
                    page.reload()
                }
            }
        }
    }

    SettingCard {
        Layout.fillWidth: true
        icon.name: "ic_fluent_arrow_sync_20_regular"
        title: "下载换课遥控端应用（手机 / 手表）"
        description: "手机端 CW2Phone 与手表端 CW2Watch 是两个独立的安卓应用，已拆到各自仓库，不再打进插件包。点下面的按钮即可下载到本机「下载/CW2Watch」文件夹：默认走中国镜像站，镜像失败会自动回退到 GitHub 直连。手机直接安装 APK；手表用 adb install -r 或手表工具箱安装。"

        ColumnLayout {
            Layout.fillWidth: true
            spacing: 10

            Repeater {
                model: [
                    { key: "phone", title: "手机端 · CW2Phone.apk", desc: "安卓手机（Android 12 及以上）；装到手机后打开「CW2 课表」" },
                    { key: "watch", title: "手表端 · CW2Watch.apk", desc: "安卓手表（Android 8.0 及以上）；用 adb 或手表工具箱安装" }
                ]
                delegate: ColumnLayout {
                    id: apkRow
                    property var dl: (page.info.apkDownloads && page.info.apkDownloads[modelData.key]) ? page.info.apkDownloads[modelData.key] : ({ state: "idle", progress: 0, received: 0, total: 0, message: "尚未下载", source: "" })
                    Layout.fillWidth: true
                    spacing: 4

                    Text {
                        text: modelData.title
                        font.bold: true
                        color: Theme.currentTheme.colors.textColor
                    }
                    Text {
                        Layout.fillWidth: true
                        wrapMode: Text.Wrap
                        font.pixelSize: 12
                        color: Theme.currentTheme.colors.textSecondaryColor
                        text: modelData.desc
                    }
                    RowLayout {
                        spacing: 8
                        Button {
                            text: apkRow.dl.state === "downloading" ? "正在下载…" : "使用中国镜像下载"
                            enabled: apkRow.dl.state !== "downloading"
                            onClicked: {
                                if (!backend) return
                                var ok = backend.downloadApk(modelData.key, true)
                                page.showMessage(ok, ok ? "已开始下载 " + modelData.title + "（中国镜像优先）" : "下载任务已在进行中")
                                page.reload()
                            }
                        }
                        Button {
                            text: "GitHub 直连"
                            enabled: apkRow.dl.state !== "downloading"
                            onClicked: {
                                if (!backend) return
                                var ok = backend.downloadApk(modelData.key, false)
                                page.showMessage(ok, ok ? "已开始下载 " + modelData.title + "（GitHub 直连）" : "下载任务已在进行中")
                                page.reload()
                            }
                        }
                        Text {
                            Layout.fillWidth: true
                            wrapMode: Text.Wrap
                            font.pixelSize: 12
                            color: apkRow.dl.state === "error" ? Theme.currentTheme.colors.systemCriticalColor
                                   : (apkRow.dl.state === "done" ? Theme.currentTheme.colors.systemSuccessColor
                                      : Theme.currentTheme.colors.textSecondaryColor)
                            text: {
                                var d = apkRow.dl
                                if (d.state === "downloading") {
                                    if (d.progress >= 0 && d.total > 0) {
                                        return (d.source || "镜像") + " · " + d.progress + "%（" + (d.received / 1048576).toFixed(1) + " / " + (d.total / 1048576).toFixed(1) + " MB）"
                                    }
                                    return (d.source || "镜像") + " · 已下载 " + (d.received / 1048576).toFixed(1) + " MB"
                                }
                                return d.message || ""
                            }
                        }
                    }
                }
            }

            RowLayout {
                spacing: 10
                Button {
                    text: "打开下载文件夹"
                    onClicked: {
                        if (backend) {
                            var ok = backend.openApkFolder()
                            page.showMessage(ok, ok ? "已打开下载文件夹" : "打开下载文件夹失败")
                        }
                    }
                }
                Button {
                    text: "立即同步课表给遥控端"
                    enabled: page.info.authed === true
                    onClicked: {
                        if (!backend) return
                        var ok = backend.pushNow()
                        page.showMessage(ok, ok ? "已发送最新课表" : "遥控端尚未连接并配对")
                        page.reload()
                    }
                }
            }

            Text {
                Layout.fillWidth: true
                wrapMode: Text.Wrap
                color: Theme.currentTheme.colors.textSecondaryColor
                text: "下载文件夹：" + (page.info.downloadDir || "—")
            }

            Text {
                Layout.fillWidth: true
                wrapMode: Text.Wrap
                visible: page.message !== ""
                color: page.messageOk
                       ? Theme.currentTheme.colors.systemSuccessColor
                       : Theme.currentTheme.colors.systemCriticalColor
                text: page.message
            }
        }
    }

    SettingCard {
        Layout.fillWidth: true
        icon.name: "ic_fluent_document_text_20_regular"
        title: "日志记录"
        description: "由你决定是否记录蓝牙连接、配对、同步与错误日志；日志保存在插件目录的 logs 文件夹中，超过保留天数后自动清理旧日志。"

        ColumnLayout {
            Layout.fillWidth: true
            spacing: 10

            RowLayout {
                Layout.fillWidth: true
                spacing: 10
                ColumnLayout {
                    Layout.fillWidth: true
                    spacing: 2
                    Text {
                        text: "记录日志"
                        font.bold: true
                        color: Theme.currentTheme.colors.textColor
                    }
                    Text {
                        Layout.fillWidth: true
                        wrapMode: Text.Wrap
                        font.pixelSize: 12
                        color: Theme.currentTheme.colors.textSecondaryColor
                        text: page.info.recordLogs === true
                              ? "已开启：会记录并保存最近的蓝牙 / 配对 / 同步 / 错误日志。"
                              : "已关闭：不再新增日志；已有日志仍可在下方查看，并按保留时间自动清理。"
                    }
                }
                Switch {
                    id: recordLogsSwitch
                    objectName: "recordLogsSwitch"
                    checked: page.info.recordLogs === true
                    onCheckedChanged: {
                        if (page.ready && backend && checked !== (page.info.recordLogs === true)) {
                            backend.setRecordLogs(checked)
                            page.reload()
                        }
                    }
                }
            }

            Text {
                Layout.fillWidth: true
                wrapMode: Text.Wrap
                color: Theme.currentTheme.colors.textColor
                text: "日志自动清理：保留 " + (page.info.logRetentionDays || 7) + " 天（到期自动删除更早的日志）"
            }

            RowLayout {
                spacing: 8
                Repeater {
                    model: [
                        { days: 1, label: "1 天" },
                        { days: 3, label: "3 天" },
                        { days: 7, label: "7 天" },
                        { days: 14, label: "14 天" },
                        { days: 30, label: "30 天" }
                    ]
                    delegate: Button {
                        text: (page.info.logRetentionDays || 7) === modelData.days ? "✓ " + modelData.label : modelData.label
                        onClicked: {
                            if (!backend) return
                            backend.setLogRetentionDays(modelData.days)
                            page.showMessage(true, "日志自动清理：保留 " + modelData.label)
                            page.reload()
                        }
                    }
                }
            }

            RowLayout {
                spacing: 10
                Button {
                    text: "立即清空日志"
                    onClicked: {
                        if (!backend) return
                        var ok = backend.clearWatchLogs()
                        page.showMessage(ok, "已清空插件日志")
                        page.reload()
                    }
                }
                Text {
                    Layout.fillWidth: true
                    wrapMode: Text.Wrap
                    font.pixelSize: 12
                    color: Theme.currentTheme.colors.textSecondaryColor
                    text: page.info.logPath || ""
                }
            }
        }
    }

    SettingCard {
        Layout.fillWidth: true
        icon.name: "ic_fluent_document_text_20_regular"
        title: "最近日志"
        description: "排障时可以把下面几行发给开发者；旧日志会在到达保留天数后自动清理。"

        ColumnLayout {
            Layout.fillWidth: true
            spacing: 4

            Text {
                Layout.fillWidth: true
                wrapMode: Text.Wrap
                color: Theme.currentTheme.colors.textSecondaryColor
                text: "插件版本 " + (page.info.version || "—")
            }

            Text {
                Layout.fillWidth: true
                wrapMode: Text.Wrap
                visible: (page.info.log || []).length === 0
                color: Theme.currentTheme.colors.textSecondaryColor
                text: page.info.recordLogs === true ? "暂无日志。" : "暂无日志；记录日志已关闭，打开上方开关后才会继续记录。"
            }

            Repeater {
                model: page.info.log || []
                delegate: Text {
                    Layout.fillWidth: true
                    wrapMode: Text.Wrap
                    font.family: "Consolas"
                    font.pixelSize: 12
                    color: Theme.currentTheme.colors.textSecondaryColor
                    text: "" + modelData
                }
            }
        }
    }
}