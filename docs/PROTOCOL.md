# CW2 Watch 蓝牙协议（PROTOCOL_VERSION = 1）

实现镜像：电脑端 [`bridge/protocol.py`](../bridge/protocol.py) ↔ 手表端 [`ProtocolCodec.java`](../watch/src/com/kryon/cw2watch/ProtocolCodec.java)。

## GATT 服务

| 名称 | UUID | 方向 / 属性 |
| --- | --- | --- |
| 服务 | `c7a20001-3d8e-4b5a-9f61-2a4e8c1d5b70` | 128-bit 主服务 |
| RX 特征 | `c7a20002-3d8e-4b5a-9f61-2a4e8c1d5b70` | 电脑(central) → 手表：Write / Write Without Response |
| TX 特征 | `c7a20003-3d8e-4b5a-9f61-2a4e8c1d5b70` | 手表 → 电脑：Notify（可 Read） |
| CCCD | `00002902-0000-1000-8000-00805f9b34fb` | 手表端 TX 的订阅描述符 |

- 手表是 **GATT server / BLE peripheral**，广播时在 Advertisement 中带服务 UUID（不带名称以控制长度），Scan Response 中带设备名；应用名 `CW2-Watch` 用于人类识别，电脑端按**服务 UUID 或设备名前缀**发现。
- 电脑是 **GATT central**（`bleak`，Windows 用 WinRT 后端）：扫描到后连接 → 订阅 TX 通知 → 第 1 步发 `hello`（手表在 CCCD 被订阅后主动 notify）。
- MTU：由 central 协商；手表在 `onMtuChanged` 中记录。未协商时为 23，即每片 20 字节；上限 517 → 每片 514，现实实现里电脑端封顶 500。
- Write with response 的每个分片都必须回 GATT_SUCCESS；手表端不支持 Prepared Write（长写）。
- Notify 串行：手表端等 `onNotificationSent` 才发下一片，并有 1.2s 超时兜底；电脑端每片 `write_gatt_char(..., response=True)`。

## 帧格式

```text
+----------------+------------------------------+
| 4 bytes BE len | len bytes UTF-8 JSON object  |
+----------------+------------------------------+
```

- 长度不含 4 字节头；`1 ≤ len ≤ 524288`（512KB），超过或为 0 视为协议错误并清空缓冲。
- 一个 GATT write/notify 可以带一帧的一部分，也可以带多帧；`FrameDecoder` / `FrameAssembler` 前缀累积重组。
- JSON 必须是对象（`{...}`）。`ensure_ascii=False` 的 UTF-8；Java 端直接 `String.getBytes(UTF_8)`。

## 握手与配对

### 多台电脑（hostId）

每台电脑的插件配置里有一个稳定的 `host_id`（16 位 hex，保存在插件配置的 `host_id`）。BLE 订阅成功后电脑端**先发**：

```jsonc
{"t":"welcome","proto":1,"hostId":"<16位hex>","host":"PC-NAME","hostVersion":"0.1.0","app":"Class Widgets 2"}
```

手表按 `hostId` 从本机 `host_tokens_json` 取出那台电脑的 token。这台电脑还没绑定过而本机还留着旧版单 token 时，先用旧 token 走一次不带 hostId 的 hello 完成迁移；没有收到 welcome 的旧版电脑端由手表约 700ms 后回退成旧的单 token hello。`hello` / `hello_ok` / `pair_ok` / `pair_required` 都带 `hostId`：

```jsonc
{"t":"hello","proto":1,"device":"w-...","name":"OPPO Watch X2","token":"<这台电脑的 token>","hostId":"<16位hex>"}
```

- 电脑端只用自己的 `bound_devices[device_id]` 校验 token；`hello` 里的 `hostId` 对不上号时按未配对处理。
- 手表为每台电脑各存一份 token（`hostId → token`）与电脑名，家里电脑和班里电脑可以同时保持绑定，手表连到哪台就自动用哪台的 token。
- `pair_required` 只清掉发出该要求的那台电脑对应的 token，其它电脑不受影响。

### 双向解绑

手表端「解除与这台电脑的绑定」发：

```jsonc
{"t":"unpair","proto":1,"device":"w-...","hostId":"<16位hex>"}
```

电脑端在当前会话已配对时，删除 `bound_devices[device_id]` / `device_names[device_id]` 并保存配置，回 `{"t":"unpair_ok","hostId":"..."}`（未配对回 `unpair_fail`）。手表同时清掉本机这台电脑的 token，然后重新 hello，电脑端回 `pair_required`，界面进入配对码输入页。
电脑端插件设置页的「解绑」仍会删除记录并给手表发 `pair_required(reason=unbound)`，手表收到后只清掉对应电脑的 token。
手表端「清除本机全部配对」只清本机所有电脑的 token / 名字；离线时无法通知电脑端，电脑端旧记录可在其插件设置里移除，或在下次重新配对时被新 token 覆盖。


```jsonc
// 手表 → 电脑（CCCD 订阅后立即发；之后每 15s 心跳期间未配对会重发）
{"t":"hello","proto":1,"device":"w-1a2b3c4d5e6f","name":"OPPO Watch X2","token":"<上次配对得到的 token 或空>"}

// 电脑 → 手表
{"t":"hello_ok","proto":1,"paired":true,"token":"<token>","host":"PC-NAME","hostVersion":"0.1.0","app":"Class Widgets 2"}
{"t":"pair_required","proto":1,"reason":"new_device | token_mismatch | unbound","host":"PC-NAME",...}
```

- 未配对或 token 失效 → 电脑回 `pair_required`（手表会清空本地 token 并进入配对码输入页）。
- 首次配对：

```jsonc
// 手表 → 电脑
{"t":"pair","proto":1,"device":"w-xxx","name":"OPPO Watch X2","code":"123456"}
// 成功
{"t":"pair_ok","proto":1,"token":"<32 位 hex，每次配对重新生成>","host":"...",...}
// 失败
{"t":"pair_fail","message":"配对码错误，还可尝试 4 次"}
```

- 配对码是电脑端插件配置里的 6 位数字（`pair_code`），在 CW2 设置页显示，可重新生成；重新生成不影响已绑定设备。
- 一台设备重新用正确配对码配对会**轮换 token**，旧 token 立即失效。
- 连续输错 5 次锁定 60 秒（`pair_fail` 仍返回，但即使配对码正确也拒绝）。
- 绑定表保存在插件配置 `bound_devices: {device_id: token}` 与 `device_names`，最多 8 台；解绑会立刻对已连接的手表发 `pair_required(reason=unbound)` 并取消其鉴权。
- 所有非 `hello / pair / ping` 的消息在未通过鉴权时都会被拒绝。

## 命令

```jsonc
// 手表 → 电脑
{"t":"cmd","id":12,"cmd":"swap","args":{"a":"wed_1","b":"wed_2"}}
// 电脑 → 手表（成功或失败都带 id；带 state 时同时刷新手表缓存）
{"t":"res","id":12,"ok":true,"message":"已互换「物理」与「化学」","state":{...}}
{"t":"res","id":12,"ok":false,"message":"所选课程已不在今日课表中，请刷新后重试","state":{...}}
```

| cmd | args | 对应宿主操作 / 说明 |
| --- | --- | --- |
| `state` | `{}` | 只返回最新 `state`（手表每 30s 轮询、打开首页/点击刷新时调用） |
| `swap` | `a`, `b`：今日课表里的条目 id | `ClassSwapManager.swapTwoEntries(a, b, 生效星期, 生效周期周)`；只影响今天；成功后写入 `configs.schedule.class_swap` |
| `replace` | `entry`：条目 id，`subject`：科目 id | `ClassSwapManager.replaceEntry(entry, subject, 生效星期, 生效周期周)` |
| `apply_day` | `weekday`(1-7)，可选 `week`(1..maxWeekCycle) | `ClassSwapManager.applyPickerToToday(weekday, week)`：今天整体按某星期课表（临时） |
| `discard_swaps` | `{}` | `ClassSwapManager.discardTodaySwaps()`：撤销今天所有临时换课/换日 |
| `reschedule` | `date`(YYYY-MM-DD，今天~+120 天)，`weekday`(1-7) | 写 `configs.schedule.reschedule_day[date]=weekday`；若今天已有临时换课，先撤销它以免 `class_swap` 盖过调休 |
| `clear_reschedule` | `date` | 从 `reschedule_day` 移除该日期（幂等） |
| `refresh` | `{}` | `AppCentral.update()` 让电脑端重算运行态并返回 state |
| `ping` | —（顶层 `{"t":"ping"}` 也支持） | 回 `{"t":"pong","now":...}` |

「生效星期 / 周期周」与宿主 `ScheduleServices.get_day_entries` 的优先级一致：

1. 今天 `class_swap.date == 今天` 且 `day_of_week` 合法 → 用 `class_swap` 里的选择（说明今天正处于临时换课/换日状态）；
2. 否则若 `reschedule_day[今天]` 存在 → 用该 weekday；
3. 否则用自然 `isoweekday()`。周期周优先 `class_swap.week_of_cycle`，否则按开学日计算并取模轮换。

## 事件与心跳

- `{"t":"event","event":"state","state":{...}}`：电脑端在**鉴权通过后**主动推送。每次 `state.digest`（只对 today/reschedule/subjects 做的 sha1 前 16 位，不含时间字段）变化时发一次：配对成功、宿主课表被编辑、换课/调休生效、课程状态从 upcoming→current→done 等。手柄的条目状态变化导致 digest 变化也会触发。
- 手表每 15s 发 `{"t":"ping"}`；电脑回 `{"t":"pong","now":"..."}`。电脑发送队列空闲 20s 时也会主动发 `{"t":"ping"}`；手表回 pong（或直接忽略）。
- 心跳/轮询不消耗命令次数；`status.commands` 只统计 `t=cmd`。

## state 结构（节选）

```jsonc
{
  "server": {"now":"2026-12-20T12:30:00","epoch":1797309000,"minuteOfDay":750.0,"app":"Class Widgets 2","version":"2.0.0.dev...","pluginVersion":"0.1.0","protocol":1,"host":"PC-NAME"},
  "today": {
    "date":"2026-12-20","weekday":7,"weekdayName":"周日",
    "effectiveWeekday":1,"effectiveWeekdayName":"周一",   // 调休/临时调整后实际使用的课表
    "absoluteWeek":16,"cycleWeek":2,"maxWeekCycle":2,
    "source":"normal | reschedule | temporary",
    "rescheduledTo":1,"temporary":true,"pickerActive":true,"hasSwaps":true,
    "entries":[
      {"id":"...","type":"class","start":"08:00","end":"08:45","subjectId":"s_cn","subjectName":"语文","title":"","name":"语文","color":"#e57373","teacher":"张老师","location":"A101","status":"current","startMin":480,"endMin":525}
    ]
  },
  "current":{"id":"...","name":"语文","end":"08:45","endMin":525,"progress":0.44},
  "next":{"id":"...","name":"数学","start":"09:00","startMin":540},
  "reschedule":{"2026-12-21":1},
  "days":[{"date":"2026-12-21","weekday":1,"weekdayName":"周一","rescheduledTo":1,"effectiveWeekday":1,"effectiveWeekdayName":"周一","isToday":false}],
  "subjects":[{"id":"s_cn","name":"语文","color":"#e57373","teacher":"张老师","location":"A101"}],
  "digest":"0defc6404f5c0e1b"
}
```

- `entries` 只含 `class` 与 `activity`，按开始时间排序；`break` 等不返回。
- `name` = 条目标题（如「英语听说」）优先，否则科目名，再否则活动标题 / 「未命名」。
- `status`：`done`（已结束）/ `current`（start ≤ now < end）/ `next`（第一个尚未开始的）/ `upcoming`。
- `days` 固定给今天起 14 天，供手表调休页选择。
- 手表端 `WatchState.fromJson` 只读取它需要的字段；畸形/缺字段时尽量保留已解析部分，不崩溃。

## 错误处理

- 电脑端 `HostService.handle` 捕获所有异常：`cmd` 返回 `ok:false` + 中文 `message`（并尽量附带 state）；其它消息返回 `{"t":"error","message":...}`。
- 手表端对请求有 10s 超时（`res` 未到即失败），配对请求 8s 超时；断开时所有 pending 回调以「与电脑的连接已断开」失败。
- 帧长度非法：两端都清空缓冲并忽略后续半帧；下次 write 从新帧开始。

## 安全说明

- BLE 链路本身未加密（未强制配对加密）；业务层用 6 位码首次配对换取的 32 hex token 鉴权。局域网/近距离范围内的攻击者可尝试暴力猜测，受 5 次/60 秒锁定保护。
- 不暴露任何互联网服务；手表应用不申请 `INTERNET` 权限，只申请 BLE 常量权限与通知/前台服务/开机广播。
