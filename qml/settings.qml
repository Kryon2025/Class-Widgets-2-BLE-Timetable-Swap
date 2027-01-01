import QtQuick
import QtQuick.Controls
import QtQuick.Layouts
import QtQuick.Window 2.15 as QuickWindow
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

    // 添加设备独立窗口状态（绑定到窗口，供页面/测试读取）
    property bool addWindowVisible: addDeviceWindow.visible
    property string addWindowStep: addDeviceWindow.step
    property string addWindowCode: addDeviceWindow.code
    property string addWindowDeviceName: addDeviceWindow.deviceName
    property int addWindowKindCount: addDeviceWindow.kindOptions.length
    property string addWindowKind0: addDeviceWindow.kindOptions[0].key
    property string addWindowKind1: addDeviceWindow.kindOptions[1].key
    property string addWindowKind2: addDeviceWindow.kindOptions[2].key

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

    function openAddDeviceWindow() {
        if (!addDeviceWindow.visible) addDeviceWindow.openWindow()
    }

    // 供宿主/测试从插件页访问独立窗口状态与动作
    function addDeviceWindowState() {
        var keys = []
        for (var i = 0; i < addDeviceWindow.kindOptions.length; i++) keys.push(addDeviceWindow.kindOptions[i].key)
        return {
            visible: addDeviceWindow.visible,
            step: addDeviceWindow.step,
            code: addDeviceWindow.code,
            selectedKind: addDeviceWindow.selectedKind,
            kindCount: addDeviceWindow.kindOptions.length,
            kindKeys: keys,
            deviceName: addDeviceWindow.deviceName
        }
    }
    function addDeviceSelectKind(key) { addDeviceWindow.selectedKind = key }
    function addDeviceNext() { addDeviceWindow.nextFromKind() }
    function addDevicePoll() { addDeviceWindow.pollState() }
    function closeAddDeviceWindow() { addDeviceWindow.closeWindow() }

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
        description: "点击「添加设备」在新窗口中按步骤绑定手机、手表或其他设备；换设备或送修前可以在这里解除绑定。"

        ColumnLayout {
            Layout.fillWidth: true
            spacing: 8

            Button {
                text: "添加设备"
                highlighted: true
                onClicked: page.openAddDeviceWindow()
            }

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

    // ── 添加设备：独立模态窗口（不嵌在插件页里）────────────────────
    QuickWindow.Window {
        id: addDeviceWindow
        width: 620
        height: 640
        minimumWidth: 520
        minimumHeight: 560
        visible: false
        title: "添加设备"
        modality: Qt.ApplicationModal
        flags: Qt.Dialog | Qt.WindowTitleHint | Qt.WindowCloseButtonHint
        color: Theme.currentTheme.colors.backgroundColor

        property string step: "kind"          // kind → code → success
        property string selectedKind: ""
        property string code: ""
        property string deviceName: ""
        property string errorText: ""
        property var kindOptions: [
            { key: "watch", title: "手表", glyph: "⌚", desc: "OPPO Watch X2 等智能手表\n使用 CW2Watch 应用" },
            { key: "phone", title: "手机", glyph: "▯", desc: "Android 手机\n使用 CW2 课表（CW2Phone）" },
            { key: "other", title: "其他", glyph: "◇", desc: "其他支持蓝牙换课协议的设备\n与手表 / 手机共用配对流程" }
        ]

        function kindTitle(key) {
            for (var i = 0; i < kindOptions.length; i++) {
                if (kindOptions[i].key === key) return kindOptions[i].title
            }
            return "设备"
        }

        function openWindow() {
            step = "kind"
            selectedKind = ""
            code = ""
            deviceName = ""
            errorText = ""
            visible = true
        }

        function nextFromKind() {
            if (!backend || !selectedKind) return
            if (page.info.enabled !== true) {
                errorText = "请先打开插件页顶部的「蓝牙换课」总开关，再添加设备。"
                return
            }
            var s = backend.beginAddDevice(selectedKind)
            if (s && s.code && s.code.length > 0) {
                code = s.code
                step = "code"
                errorText = ""
            } else {
                errorText = "无法开始添加设备，请确认插件已启用"
            }
        }

        function pollState() {
            if (!backend) return
            var s = backend.getAddDeviceState()
            if (!s) return
            if (s.code) code = s.code
            if (s.status === "success") {
                deviceName = s.deviceName || "新设备"
                step = "success"
                addSuccessTimer.restart()
            }
        }

        function closeWindow() {
            if (page.ready && backend) {
                backend.cancelAddDevice()
                page.reload()
            }
            visible = false
        }

        onVisibleChanged: {
            if (!visible && page.ready && backend) {
                backend.cancelAddDevice()
                page.reload()
            }
        }

        // 等待绑定时轮询后端：新设备配对成功即进入成功页，随后自动关闭回到插件页
        Timer {
            interval: 500
            repeat: true
            running: addDeviceWindow.visible && addDeviceWindow.step === "code"
            onTriggered: addDeviceWindow.pollState()
        }

        Timer {
            id: addSuccessTimer
            interval: 1300
            repeat: false
            onTriggered: addDeviceWindow.closeWindow()
        }

        Rectangle {
            anchors.fill: parent
            color: Theme.currentTheme.colors.backgroundColor

            ColumnLayout {
                anchors.fill: parent
                anchors.margins: 28
                spacing: 14

                RowLayout {
                    Layout.fillWidth: true
                    ColumnLayout {
                        Layout.fillWidth: true
                        spacing: 3
                        Text {
                            text: "添加设备"
                            font.pixelSize: 24
                            font.bold: true
                            color: Theme.currentTheme.colors.textColor
                        }
                        Text {
                            Layout.fillWidth: true
                            wrapMode: Text.Wrap
                            font.pixelSize: 12
                            color: Theme.currentTheme.colors.textSecondaryColor
                            text: addDeviceWindow.step === "kind"
                                  ? "选择设备类型，下一步会生成随机配对码"
                                  : (addDeviceWindow.step === "code"
                                     ? "请在 " + addDeviceWindow.kindTitle(addDeviceWindow.selectedKind) + " 上输入配对码"
                                     : "设备已绑定到当前电脑")
                        }
                    }
                    Button {
                        text: "关闭"
                        onClicked: addDeviceWindow.closeWindow()
                    }
                }

                Rectangle {
                    Layout.fillWidth: true
                    height: 1
                    color: Theme.currentTheme.colors.controlBorderColor
                }

                // 步骤条
                RowLayout {
                    Layout.fillWidth: true
                    spacing: 10
                    Text {
                        text: (addDeviceWindow.step === "kind" ? "● " : "✓ ") + "1 选择类型"
                        color: addDeviceWindow.step === "kind" ? Theme.currentTheme.colors.primaryColor : Theme.currentTheme.colors.systemSuccessColor
                        font.bold: addDeviceWindow.step === "kind"
                    }
                    Text { text: "›"; color: Theme.currentTheme.colors.textSecondaryColor }
                    Text {
                        text: (addDeviceWindow.step === "code" ? "● " : (addDeviceWindow.step === "success" ? "✓ " : "○ ")) + "2 配对码"
                        color: addDeviceWindow.step === "code" ? Theme.currentTheme.colors.primaryColor : (addDeviceWindow.step === "success" ? Theme.currentTheme.colors.systemSuccessColor : Theme.currentTheme.colors.textSecondaryColor)
                        font.bold: addDeviceWindow.step === "code"
                    }
                    Text { text: "›"; color: Theme.currentTheme.colors.textSecondaryColor }
                    Text {
                        text: (addDeviceWindow.step === "success" ? "✓ " : "○ ") + "3 绑定完成"
                        color: addDeviceWindow.step === "success" ? Theme.currentTheme.colors.primaryColor : Theme.currentTheme.colors.textSecondaryColor
                        font.bold: addDeviceWindow.step === "success"
                    }
                }

                // ── 第 1 步：分类选择 ───────────────────────────────
                ColumnLayout {
                    Layout.fillWidth: true
                    Layout.fillHeight: true
                    spacing: 12
                    visible: addDeviceWindow.step === "kind"

                    Text {
                        text: "选择要添加的设备分类"
                        font.pixelSize: 14
                        font.bold: true
                        color: Theme.currentTheme.colors.textColor
                    }

                    Repeater {
                        model: addDeviceWindow.kindOptions
                        delegate: Rectangle {
                            Layout.fillWidth: true
                            Layout.preferredHeight: 96
                            radius: 12
                            color: addDeviceWindow.selectedKind === modelData.key
                                   ? Theme.currentTheme.colors.controlSecondaryColor
                                   : Theme.currentTheme.colors.backgroundAcrylicColor
                            border.width: addDeviceWindow.selectedKind === modelData.key ? 2 : 1
                            border.color: addDeviceWindow.selectedKind === modelData.key
                                          ? Theme.currentTheme.colors.primaryColor
                                          : Theme.currentTheme.colors.controlBorderColor

                            RowLayout {
                                anchors.fill: parent
                                anchors.margins: 16
                                spacing: 14
                                Rectangle {
                                    width: 48
                                    height: 48
                                    radius: 10
                                    color: Theme.currentTheme.colors.controlColor
                                    Text {
                                        anchors.centerIn: parent
                                        text: modelData.glyph
                                        font.pixelSize: 24
                                        color: Theme.currentTheme.colors.primaryColor
                                    }
                                }
                                ColumnLayout {
                                    Layout.fillWidth: true
                                    spacing: 3
                                    Text {
                                        text: modelData.title
                                        font.pixelSize: 16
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
                                }
                                Text {
                                    visible: addDeviceWindow.selectedKind === modelData.key
                                    text: "✓"
                                    font.pixelSize: 20
                                    font.bold: true
                                    color: Theme.currentTheme.colors.primaryColor
                                }
                            }
                            MouseArea {
                                anchors.fill: parent
                                hoverEnabled: true
                                cursorShape: Qt.PointingHandCursor
                                onClicked: addDeviceWindow.selectedKind = modelData.key
                            }
                        }
                    }

                    Item { Layout.fillHeight: true }

                    RowLayout {
                        Layout.fillWidth: true
                        Text {
                            Layout.fillWidth: true
                            wrapMode: Text.Wrap
                            visible: addDeviceWindow.errorText !== ""
                            text: addDeviceWindow.errorText
                            color: Theme.currentTheme.colors.systemCriticalColor
                        }
                        Button {
                            text: "下一步"
                            highlighted: true
                            enabled: addDeviceWindow.selectedKind !== ""
                            onClicked: addDeviceWindow.nextFromKind()
                        }
                    }
                }

                // ── 第 2 步：随机配对码 + 等待绑定动画 ──────────────
                ColumnLayout {
                    Layout.fillWidth: true
                    Layout.fillHeight: true
                    spacing: 14
                    visible: addDeviceWindow.step === "code"

                    Text {
                        Layout.fillWidth: true
                        wrapMode: Text.Wrap
                        text: "正在添加" + addDeviceWindow.kindTitle(addDeviceWindow.selectedKind) + "。请在设备应用「连接」页输入下面的 6 位配对码："
                        color: Theme.currentTheme.colors.textColor
                    }

                    Rectangle {
                        Layout.alignment: Qt.AlignHCenter
                        Layout.preferredWidth: 360
                        Layout.preferredHeight: 118
                        radius: 16
                        color: Theme.currentTheme.colors.backgroundAcrylicColor
                        border.width: 1
                        border.color: Theme.currentTheme.colors.controlBorderColor
                        Text {
                            anchors.centerIn: parent
                            text: addDeviceWindow.code || "······"
                            font.family: "Consolas"
                            font.pixelSize: 44
                            font.bold: true
                            font.letterSpacing: 8
                            color: Theme.currentTheme.colors.primaryColor
                        }
                    }

                    RowLayout {
                        Layout.fillWidth: true
                        Layout.alignment: Qt.AlignHCenter
                        spacing: 12
                        Button {
                            text: "更换配对码"
                            onClicked: {
                                if (!backend) return
                                var c = backend.regeneratePairCode()
                                if (c) addDeviceWindow.code = c
                                page.reload()
                            }
                        }
                        Text {
                            Layout.fillWidth: true
                            wrapMode: Text.Wrap
                            font.pixelSize: 12
                            color: Theme.currentTheme.colors.textSecondaryColor
                            text: "配对码每台电脑同一时间只有一个；更换后请让设备输入新码。"
                        }
                    }

                    Rectangle {
                        Layout.fillWidth: true
                        height: 1
                        color: Theme.currentTheme.colors.controlBorderColor
                    }

                    ColumnLayout {
                        Layout.fillWidth: true
                        Layout.alignment: Qt.AlignHCenter
                        spacing: 10
                        ProgressRing {
                            Layout.alignment: Qt.AlignHCenter
                            size: 64
                            strokeWidth: 6
                            indeterminate: true
                        }
                        Text {
                            Layout.alignment: Qt.AlignHCenter
                            text: "正在等待设备绑定…"
                            font.pixelSize: 15
                            font.bold: true
                            color: Theme.currentTheme.colors.textColor
                        }
                        Text {
                            Layout.fillWidth: true
                            wrapMode: Text.Wrap
                            horizontalAlignment: Text.AlignHCenter
                            font.pixelSize: 12
                            color: Theme.currentTheme.colors.textSecondaryColor
                            text: "请保持手机 / 手表蓝牙开启并打开换课遥控端，输入上面的配对码后会自动进入下一步；绑定成功后将自动返回插件页。"
                        }
                    }

                    Item { Layout.fillHeight: true }

                    RowLayout {
                        Layout.fillWidth: true
                        Button {
                            text: "上一步"
                            onClicked: {
                                if (backend) backend.cancelAddDevice()
                                addDeviceWindow.step = "kind"
                                addDeviceWindow.code = ""
                            }
                        }
                        Item { Layout.fillWidth: true }
                    }
                }

                // ── 第 3 步：绑定成功 ────────────────────────────────
                ColumnLayout {
                    Layout.fillWidth: true
                    Layout.fillHeight: true
                    Layout.alignment: Qt.AlignHCenter
                    spacing: 12
                    visible: addDeviceWindow.step === "success"

                    Item { Layout.fillHeight: true }
                    Rectangle {
                        Layout.alignment: Qt.AlignHCenter
                        width: 76
                        height: 76
                        radius: 38
                        color: Theme.currentTheme.colors.systemSuccessColor
                        Text {
                            anchors.centerIn: parent
                            text: "✓"
                            font.pixelSize: 40
                            font.bold: true
                            color: "#ffffff"
                        }
                    }
                    Text {
                        Layout.alignment: Qt.AlignHCenter
                        text: "绑定成功"
                        font.pixelSize: 24
                        font.bold: true
                        color: Theme.currentTheme.colors.textColor
                    }
                    Text {
                        Layout.fillWidth: true
                        horizontalAlignment: Text.AlignHCenter
                        wrapMode: Text.Wrap
                        text: (addDeviceWindow.deviceName || "新设备") + " 已添加到当前电脑"
                        font.pixelSize: 14
                        color: Theme.currentTheme.colors.textSecondaryColor
                    }
                    Text {
                        Layout.alignment: Qt.AlignHCenter
                        text: "即将返回插件页…"
                        font.pixelSize: 12
                        color: Theme.currentTheme.colors.textSecondaryColor
                    }
                    Item { Layout.fillHeight: true }
                }
            }
        }
    }
}