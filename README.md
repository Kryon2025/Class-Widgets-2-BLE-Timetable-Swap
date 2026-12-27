<div align="center">

<img src="icon.png" height="120" alt="蓝牙换课">
<h1>蓝牙换课</h1>

<p>Class Widgets 2 BLE Timetable Swap —— 通过手机/手表遥控端实现蓝牙换课，手机端和手表端统称为“换课遥控端”。</p>

</div>

> [!NOTE]
> 当前版本 **0.1.0**，要求 Class Widgets 2 的插件 API `~=0.7.0`。
> 本插件是「换课遥控端」的**电脑端部分**。手机端 **CW2Phone**（[Class-Widgets-2-Phone-Swap-Remote](https://github.com/Kryon2025/Class-Widgets-2-Phone-Swap-Remote)）与手表端 **CW2Watch**（[Class-Widgets-2-Watch-Swap-Remote](https://github.com/Kryon2025/Class-Widgets-2-Watch-Swap-Remote)）已各自独立成库，插件包不再内置 APK；设置页可一键从中国镜像站下载。

## 功能

- **今日课表**：遥控端（手机 / 手表）上显示与电脑端组件一致的今日课表（含调休、临时换课后的结果）：科目、时间、地点、当前课进度与「上课中 / 下一节」标记。
- **换课（两种方式）**：遥控端的「换课」页有「两节互换」与「换成其他科目」两个模式——前者选两节课互换（复用 CW2 的 `ClassSwapManager.swapTwoEntries`），后者先选一节课、再从课表全部科目中点选新科目替换（复用 `ClassSwapManager.replaceEntry`）。都只影响今天，可一键撤销。
- **调休**：选择今天起 14 天内的任一天，让它按另一个星期的课表上课（写入 `configs.schedule.reschedule_day`）；可随时取消。修改「今天」时会先撤销今天的临时换课，保证调休真正生效。
- **今日临时套用**：`apply_day` 协议命令可把今天整体套用为某个星期的课表。
- **离线缓存**：遥控端会保留上次同步的课表；电脑不在身边时也能翻看。
- **多台电脑自动识别**：每台电脑的插件有独立的 `hostId`，遥控端按 `hostId` 分别保存各电脑的配对 token —— 家里电脑和班里电脑都绑一次之后，连到哪台就自动用哪台的令牌。遥控端「解除与这台电脑的绑定」会通知电脑端一起删除记录（双向解绑）；也可「清除本机全部配对」（离线时只清本机，电脑端记录在插件设置里移除）。
- **配对码绑定**：电脑端设置页显示 6 位配对码，首次在遥控端上输入即可绑定；支持解绑、重新生成配对码、8 台设备上限、连续输错锁定 60 秒。

## 组成与工作原理

```text
┌────────────────────────────┐        BLE (GATT)        ┌────────────────────────────┐
│ Class Widgets 2 + 本插件    │  电脑 = central (bleak)   │ 遥控端 = peripheral         │
│  - 读取宿主课表/换课/调休   │ ── write RX 特征 ──────▶ │  CW2Phone / CW2Watch        │
│  - HostService 执行命令     │ ◀─ notify TX 特征 ────── │  GATT Server + 前台服务     │
└────────────────────────────┘                          └────────────────────────────┘
```

- 电脑端插件（`main.py` + `bridge/`）在 CW2 进程内运行，用 `bleak` 扫描并连接遥控端广播的 `CW2-Watch` 服务；手机端带 `CW2P` 厂商标记，设置页可切换「优先连接手机」（默认开启）。
- 手机端（`CW2Phone`）与手表端（`CW2Watch`）在各自仓库里，用 Android 自带的 `BluetoothGattServer` + `BluetoothLeAdvertiser` 建服务并广播；所有业务计算都在电脑端完成，遥控端只负责显示与发命令。
- 帧格式：`4 字节大端长度 + UTF-8 JSON`；超过 MTU 时由两端各自按 `MTU-3` 分片 / 重组。
- 协议细节见 [`docs/PROTOCOL.md`](docs/PROTOCOL.md)。

## 安装

### 1. 电脑端

1. 在 Class Widgets 2 中导入本插件包 `com.kryon.cw2watch.cwplugin`（插件广场 / 设置 → 插件 → 导入），重启 CW2。
2. 打开「设置 → 插件 → 蓝牙换课」，确认总开关已开；页面显示「正在搜索…」即已就绪。
3. 电脑需有可用的蓝牙适配器并已开启蓝牙。

> 插件内置了 `bleak` 与 Windows 的 `winrt` 运行库（支持宿主 Python 3.12 / 3.13），首次启动会解包到数据目录下的 `watchbridge_runtime`，不需要另外 `pip install`。
> 若数据目录里缺少/损坏了运行库，删除该 `watchbridge_runtime` 目录后重启 CW2 即可重新解包。

### 2. 手机端 / 手表端（换课遥控端）

插件不再内置安装包。打开 CW2「设置 → 插件 → 蓝牙换课」的「下载换课遥控端应用（手机 / 手表）」卡片：

- **手机端 CW2Phone.apk**（Android 12 / API 31 及以上）：点「使用中国镜像下载」→ 把 APK 传到手机安装 → 打开「CW2 课表」。手机端仓库：<https://github.com/Kryon2025/Class-Widgets-2-Phone-Swap-Remote>
- **手表端 CW2Watch.apk**（Android 8.0 / API 26 及以上）：点「使用中国镜像下载」→ 在电脑上执行 `adb install -r CW2Watch.apk`（也可以用手表工具箱安装）。手表端仓库：<https://github.com/Kryon2025/Class-Widgets-2-Watch-Swap-Remote>

下载默认走中国镜像站（`gh-proxy.com`、`ghproxy.net`，按顺序自动尝试），镜像失败或返回错误页时会自动回退到 GitHub 直连；也可以直接点「GitHub 直连」。下载在后台进行，卡片上会显示当前来源与进度；完成后校验 APK 并保存到本机 `下载/CW2Watch` 文件夹，点「打开下载文件夹」即可定位。

### 3. 配对

1. 打开遥控端（手表 **CW2 手表** 或手机 **CW2 课表**），允许「附近的设备」与通知权限；应用会启动后台前台服务并广播 BLE 服务。
2. 电脑上打开 CW2 的「设置 → 插件 → 蓝牙换课」，页面会显示 **6 位配对码**。
3. 在遥控端进入「连接」页（手表点首页连接状态胶囊 / 底部圆点，手机点底栏「连接」），输完 6 位配对码即自动提交；连上后会自动同步今日课表。
4. 之后只要两边蓝牙打开、CW2 在运行，遥控端打开应用即会自动重连（不需要同一网络，也无需互联网）。

## 使用

手机端与手表端功能一致：手机端底栏为「课表 / 换课 / 调休 / 连接 / 关于」，手表端左右滑动或点底部圆点切换四页。

- **今日课表**：首页。点顶部「已连接电脑 · 点此刷新」可手动同步；顶部横幅会提示「今日调休」「今日临时换课」。当前课带有进度条。
- **换课**：「换课」页顶部可切换模式：
  - **两节互换**：依次点两节课 → 「互换」→ 确认；
  - **换成其他科目**：点选要更换的那节课 → 在科目列表里点选新的科目 → 「更换」→ 「确认更换」。课表有多少科目都会列出（两列排布，可上下滚动）。
  成功后自动回首页并显示结果（例如「已把「自习」改为「英语」」）；首页底部会出现「撤销今天的临时调整」。
- **调休**：「调休」页 → 选日期（今天起 14 天，横向滑动）→ 选「按哪一天的课表上课」→ 「应用」→ 确认。已设置过调休的日期会标「·调」，页面下方可「取消这天的调休」。
- **连接**：查看蓝牙状态、当前连接的电脑、本机设备标识与已保存的电脑数量；可「重新启动蓝牙」「解除与这台电脑的绑定」（双向，电脑端同步删除记录）或「清除本机全部配对」。

> 注意：换课、单节替换、调休都会真实修改 CW2 的课程表覆盖/调休配置，并在电脑端立即生效。手表的「撤销」只撤销换课记录，不会清除调休；调休需在调休页单独取消。

## 性能与界面（针对手表的取舍）

参考 OPPO Watch X2（46mm）：Snapdragon W5 Gen 1 + BES2800BP 双芯片，2GB RAM + 32GB 存储，1.5 英寸 LTPO AMOLED 466×466（310 PPI，折合约 233dp 宽），648mAh 电池。硬件跑得动 Compose，但对全天佩戴的手表，**耗电大户通常是屏幕常亮、动画与后台唤醒**，而不是"是否 Material 风格"。

所以手表端这样实现：

- 界面使用 **Jetpack Compose for Wear OS + Wear Material 3**（androidx.wear.compose:compose-material3 / compose-foundation 1.6.2）重写：AppScaffold + ScreenScaffold + TimeText 提供顶部时间/日期与滚动指示，ScalingLazyColumn 负责圆屏上的边缘缩放滚动，HorizontalPager + 底部圆点支持左右滑动切换四页（今日课表 / 换课 / 调休 / 连接）；
- 视觉对齐 WearQQ Next：纯黑底、整行胶囊形炭灰列表项、选中/当前项淡蓝灰高亮+深色文字、圆形科目头像、大字号层级；布局边距用 **百分比**（按 BoxWithConstraints 的 maxWidth/maxHeight 计算），而不是写死左边距；
- Compose 状态只在会话变化时重组；不做常驻动画或每秒 UI 刷新；
- BLE **仅在未连接时广播**，连上立即停广播；命令结果/状态变化才 notify，平时只有 15s 心跳 + 30s 一次的 state 轮询；
- 前景服务只做等待连接与 GATT 收发，不持有唤醒锁，不拉高屏幕刷新率；
- Compose 版 APK 约 **7.2 MB**（含 Compose/Wear 运行时），在 OPPO Watch X2 上安装与启动正常。

## 目录结构

```text
com.kryon.cw2watch/                     本仓库 = 电脑端插件（Class-Widgets-2-BLE-Timetable-Swap）
├─ cwplugin.json / main.py / qml/settings.qml   CW2 插件入口、配置模型、设置页（含镜像下载卡片）
├─ bridge/        电脑端：protocol / state / host_service / ble_transport / bridge_manager / runtime_libs / apk_download
├─ vendor/winrt_runtime.cwlib                  随插件分发的 bleak + winrt 运行库（zip）
├─ tests/         电脑端单元测试（含 test_apk_download）+ QML 加载/交互验证（Python）
├─ docs/PROTOCOL.md                            协议与命令说明
└─ README.md / CHANGELOG.md / LICENSE
```

独立仓库（不在本仓库内）：

- **手机端 CW2Phone**：<https://github.com/Kryon2025/Class-Widgets-2-Phone-Swap-Remote> —— 源码 `src/com/kryon/cw2phone/`（Java），安装包 `CW2Phone.apk` 在仓库根目录。
- **手表端 CW2Watch**：<https://github.com/Kryon2025/Class-Widgets-2-Watch-Swap-Remote> —— Kotlin + Jetpack Compose for Wear OS 界面 + Java 蓝牙层，安装包 `CW2Watch.apk` 在仓库根目录。

## 构建与测试

```powershell
# 用 CW2 测试环境（_qt610，带 PySide6 3.13）跑电脑端测试
cd tests
python -m unittest test_protocol test_host_logic test_bridge_manager test_apk_download test_ble_scan
set QT_QPA_PLATFORM=offscreen
python qml_check.py

# 官方打包：插件包只含插件本体（约 1 MB），不再打进手机端 / 手表端 APK
cw-plugin-pack
```

手表端（Kotlin + Compose for Wear OS）与手机端的构建、互通测试分别在各自仓库的 README 中说明。

## 已知限制

- 已在 **OPPO Watch X2（OWW251，Android 11）** 真机验证蓝牙连接（MTU 517）、配对、课表同步、换课/替换、撤销与解绑；本 Compose 界面版已安装到真机，并通过 Android 14 模拟器验证渲染、权限流程与左右滑动切页。首版 Compose UI 尚需在真实手表上完成观感调校；若遇到 ColorOS Watch 对 BLE 外设广播/前台服务的额外限制，请把电脑端设置页最下方「最近日志」反馈给开发者。
- BLE 外设角色要求电脑蓝牙适配器支持 BLE；Windows 上由 `bleak`（WinRT）发起连接与 MTU 协商，不要求电脑和手表在同一个 Wi‑Fi。
- 电脑同一时刻只连接一台遥控端（手机或手表）；已绑定列表可保存多台，但新的连接会替换当前会话。
- 调休日期最多可设到未来 120 天；只能设置今天及以后。
- 遥控端 APK 通过第三方中国镜像站（gh-proxy.com / ghproxy.net）下载，镜像是否可用取决于服务商；不可用时会自动回退 GitHub 直连。插件设置页的下载状态每秒刷新一次，同一类 APK 同时只允许一个下载任务。
- 便携版数据目录含中文（例如「二次插件测试」）时，CW2 宿主 `CW2Plugin.on_load()` 的 `logger.debug(self.meta)` 会因 QUrl repr 抛 `UnicodeDecodeError`；本插件在 `on_load` 里捕获该异常并继续加载，已在两个测试程序中验证可用。

## 许可

MIT，见 [LICENSE](LICENSE)。
