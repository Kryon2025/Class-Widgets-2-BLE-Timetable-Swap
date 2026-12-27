# 更新日志

## 未发布

### 修复：优先连接手机不生效 / 手机停在“已连接，等待订阅”

- **电脑端扫描抢跑**：`BleTransport._scan` 原先是「扫到任意一台就立刻结束」，手表通常先广播，于是直接连了手表，`优先连接手机` 没机会等到手机。现在若还没扫到偏好类型，会继续等最多 `min(2.0s, scan_seconds)` 收集广播；扫到手机（或关闭偏好后扫到手表）立即结束，否则宽限期满回退已有设备。新增 `tests/test_ble_scan.py` 6 个异步用例。
- **手机端残留连接自恢复**（手机端仓库 v0.4.0-beta.2）：上一次电脑端异常退出后手机可能停在 STATE_CONNECTED 等订阅，既不广播又收不到消息；现在 12 秒内电脑仍未订阅通知会自动重置蓝牙并重新广播。
- 日志里的「手表已连接 / 收到手表 hello」等措辞不再区分设备类型，实际设备以设置页「当前/上次连接设备」为准。

### 改名、拆库与中国镜像下载（Class Widgets 2 BLE Timetable Swap · 蓝牙换课）

- **插件更名**：中文显示名「蓝牙换课」，英文名 Class Widgets 2 BLE Timetable Swap；描述改为「通过手机/手表遥控端实现蓝牙换课，手机端和手表端统称为“换课遥控端”。」；插件清单新增仓库地址 `https://github.com/Kryon2025/Class-Widgets-2-BLE-Timetable-Swap`。插件 id 仍为 `com.kryon.cw2watch`（已安装用户的配置、配对与 hostId 不受影响）。
- **仓库拆分**：本仓库只保留电脑端插件（`Class-Widgets-2-BLE-Timetable-Swap`）；手表端独立为 `Class-Widgets-2-Watch-Swap-Remote`（`watch/` 内容提升到仓库根目录）；手机端独立为 `Class-Widgets-2-Phone-Swap-Remote`。`watch/`、`phone/` 与 APK 不再随插件打包，`.cwplugin` 从约 10 MB 降到约 1 MB。
- **设置页新增「下载换课遥控端应用（手机 / 手表）」**：手机端 CW2Phone.apk 与手表端 CW2Watch.apk 各提供「使用中国镜像下载」（gh-proxy.com → ghproxy.net → GitHub 直连，自动回退；镜像返回错误页也会被跳过）与「GitHub 直连」。后台线程下载并显示当前来源/进度/结果，下载完校验 zip 里含 AndroidManifest.xml 与 classes.dex 后才保存到系统「下载/CW2Watch」，可一键打开下载文件夹；同一类 APK 同时只允许一个任务。新增 `bridge/apk_download.py` 与 8 个单元测试。
- **新图标**：手表端应用图标改为 CW2 官方图标 + 右下角手表角标；插件图标为 CW2 官方图标 + 右下角手表 + 左下角手机。
- **发布工作流**：不再把 `watch/CW2Watch.apk` 作为插件 Release 资产（改由手表端仓库自己发布）。

### 手机端 v0.3.0 / 电脑端连接修复

- **手机端连接后自动进入配对页**：GATT 一连上且未配对就自动切到「连接」标签并提示输入 6 位配对码；配对框在 STATE_CONNECTED 或 STATE_SUBSCRIBED 都显示。通知通道尚未就绪时可先填码，就绪/收到 pair_required 后自动补发（8 秒超时）。连接卡片额外显示电脑蓝牙名。
- **电脑端新增「优先连接手机」开关（默认开启）**：手机端广播加入 manufacturer id 0x4B57 + "CW2P" 标记，BleTransport._scan 按偏好（手机/手表）排序后再按地址选择；BridgeManager.set_prefer_phone() 在切换偏好且当前连着非偏好设备时自动重启扫描改连。根因是之前同时发现手机与手表时按蓝牙地址挑，日志显示电脑多次连到仍广播的手表。
- **手机端界面**：背景改为纯色 #070B12（删除极光/点阵的 BackgroundView）；应用图标与关于页图标换成 CW2 官方 logo；所有页面右下角（底栏上方）加入手机图案的液态玻璃圆钮，点击进入连接页。版本 0.3.0（versionCode 3）。

### 新增（手机端 v0.2.0）

- **液态玻璃重制**：手机端改用开源的 [QWEA0/Liquid-Glass-Android](https://github.com/QWEA0/Liquid-Glass-Android) v2.0.11（MIT）——底栏换成 `LiquidGlassTabBar`（真实 SDF 折射 + 色散；选中指示是可按住拖动的玻璃滴，带液态拉伸、松手吸附最近标签）；刷新按钮换成 `LiquidGlassFab`，主操作按钮换成 `LiquidGlassButton`（自带按压液态回弹与拖动拉伸）。删除 v0.1.0 自绘的 `LiquidGlassBar`。
- **新增「关于」标签页**：应用版本信息、检查更新（GitHub Releases：`Kryon2025/CW2Watch`，仓库未发布时会提示未找到）、更新日志、开源致谢与许可证对话框、项目主页。
- 背景加入彩色极光、细点阵与光环，让玻璃透镜有可读的折射细节；手机端构建切换到 Gradle（AGP 8.13.2 + JDK 17 + compileSdk 36，JitPack 依赖），`phone/tools/build_phone_apk.py` 改为 ASCII 暂存目录的 Gradle 封装。

### 界面重写（Jetpack Compose for Wear OS + Wear Material 3）

- 不再手写平台 View：手表端界面改用 **Kotlin + Jetpack Compose for Wear OS + Wear Material 3（1.6.2）**：AppScaffold / ScreenScaffold / TimeText、ScalingLazyColumn（圆屏边缘缩放滚动）、HorizontalPager + 底部圆点、百分比布局边距；视觉对齐 WearQQ Next（纯黑底、胶囊列表项、淡蓝灰高亮选中、圆形科目头像）。
- 四个页面（今日课表 / 换课 / 调休 / 连接）全部用 Composable 重写；蓝牙层（WatchSession / GattServerManager / WatchService / WatchState / AppPrefs / ProtocolCodec）继续用 Java，未改动协议。
- 工程改为 Gradle 构建（AGP 8.13.2 + Kotlin 2.2.21 + Compose Compiler Plugin + compileSdk 36），沿用原调试签名；watch/tools/build_apk.py 改为 Gradle 封装（自动 ASCII 暂存目录）。APK 约 7.2 MB。


### 新增

- **手机端应用 CW2Phone（新分支 feat/phone-app）**：与手表端共用 `com.kryon.cw2watch` 插件和 BLE 协议。四个页面：课表 / 换课（两节互换、换成其他科目）/ 调休 / 连接；液态玻璃底栏（实时截取并磨砂背景、手指拖动时的玻璃透镜与水滴鼓起、图标高斯放大与弹簧回弹）；支持多电脑 hostId 令牌与双向解绑。安装包见 `phone/CW2Phone.apk`。

### 修复

- **解绑不彻底 / 只能绑定一台电脑**：电脑端新增稳定 `hostId`，连接就绪先发 `welcome`；手表按 `hostId` 分别保存每台电脑的 token 与电脑名，切换家里/班里电脑时自动选用对应 token（旧版单 token 自动迁移，旧电脑端保持兼容）。
- 手表端「解除与这台电脑的绑定」现在发 `unpair` 通知电脑端一起删除绑定记录（双向解绑），并且只清掉这台电脑的 token，不影响其它电脑；新增「清除本机全部配对」。`pair_required` 也只清对应电脑的凭据。

### 界面

- 手表端界面改为 WearQQ Next 同款的 Wear Material 3 Expressive 观感：纯黑底 + 整行胶囊形炭灰列表项 + 选中/当前项淡蓝灰高亮深色字 + 圆形科目色头像 + 底部页面指示圆点；支持左右滑动在今日课表/换课/调休/连接四页间切换（仍为平台自带 View 手写，无 AndroidX/Compose 依赖）。


## 0.1.0（2026-12-20）

- 首个版本：CW2 电脑端插件（BLE central，基于 bleak）+ 手表端安卓应用 CW2Watch。
- 手表查看今日课表（与电脑端一致，含调休/换课结果）、当前课进度。
- 换课（两节互换）、单节替换、调休（今天起 14 天可选，支持取消）、撤销今天的临时换课、套用某星期的课表。
- 6 位配对码绑定、解绑、重新生成配对码、连续失败锁定。
- 离线缓存上次课表；电脑端设置页（RinUI）显示连接状态、配对码、已绑定设备与最近日志。
- 手表端不用 AndroidX/Compose，APK 约 68 KB。

### 新增

- 手表端「换课」页新增「换成其他科目」模式：先选一节课，再从电脑端课表的全部科目中选一个新科目替换；确认后调用 `replace` 命令（宿主 `ClassSwapManager.replaceEntry`），可撤销。两节互换保留为「两节互换」模式。

### 修复

- 修复换课 / 替换后出现「颜色已经是新科目，名字却还是旧科目（如周测）」的问题：当条目的生效科目与原始课表科目不同时，忽略宿主保留的旧 `title` 覆盖，统一显示新科目名；正常未换课的条目标题仍照旧显示。新增 4 个回归测试（`TitleAfterChangeTests`）。

- 修复在插件目录含中文的便携版（如「二次插件测试」）里加载失败的问题：CW2 宿主 `CW2Plugin.on_load()` 的 `logger.debug(self.meta)` 对含中文的 QUrl 做 repr 时抛 `UnicodeDecodeError`。插件现在捕获该异常、补齐后端/上下文注册并补发 `initialized` 后继续加载；两个测试程序均已实测加载成功。
