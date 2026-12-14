# LayerHUD — QMK/Vial 分层键盘悬浮显示

**A keyboard layer indicator for Windows** — an on-screen keyboard overlay
that pops up whenever you switch layers on a QMK/Vial keyboard (40% boards
in particular), showing that layer's keycaps and highlighting pressed keys
in real time. Works with the stock Vial firmware: no custom firmware needed,
the layout is read from a Vial backup JSON, caps are drawn with their real
key widths, and everything ships as a single exe.

按住层键（`MO` / `LT` / `TT`，或用 `TG` 切层到某一层）时，屏幕下方弹出悬浮键盘，
在屏幕上显示当前层的键位内容并实时高亮按下的键（按键高亮）；回到默认层自动淡出。
面向 40% 键盘（40 配列）这类靠分层的小键盘盲打用户：不用低头看键盘，也不会忘记
"Fn 层里那个键在哪"。参考 Windows 触摸键盘的悬浮形态与 Vial 的键帽样式。
与同类 layer overlay 工具的不同：只用键盘自带的 Vial 固件（不用刷固件、不用改
键位），键位直接读 Vial 备份，按真实键宽绘制，单个 exe、中文界面。

## 界面预览

| 默认层（开启"总是显示"时常驻） | 按住 Fn：Layer 4（模式/灯效） | 按住 LT2 键：数字符号层 | `TG(5)` 切换后：小键盘层 |
| --- | --- | --- | --- |
| ![默认层](docs/screenshots/default_layer.jpg) | ![Layer 4](docs/screenshots/layer4_fn.jpg) | ![Layer 2](docs/screenshots/layer2_lt.jpg) | ![Layer 5](docs/screenshots/layer5_tg.jpg) |

按下的键实时高亮（上图蓝色的 `MO(4)` / `LT 2` / `TG(5)`）；标题栏标明是哪个键
在维持这一层。更多界面：[解锁提示](docs/screenshots/unlock.jpg)、
[设置对话框](docs/screenshots/settings_dialog.jpg)、
[托盘菜单](docs/screenshots/tray_menu.jpg)。

实际切层输入的屏幕录像：按住 `LT 2`（空格）弹出第 2 层输入数字和符号，松开
回到默认层，按下的键全程实时高亮。

<p align="center"><img src="docs/screenshots/demo_typing.gif" width="392" alt="切层输入演示（屏幕录像）"></p>

## 三种实现方式对比

做一个"切层时显示键位"的工具，有三种可想到的路径。层键的特殊之处在于：
`MO(2)` 这类键按下时**不向电脑发送任何 USB 按键报文**，层切换完全发生在固件内部，
主机侧从标准键盘通道根本看不见它。

| | 方式一：被动监听按键<br>（Windows 触摸键盘 / Bongo Cat 这类） | 方式二：Vial 轮询矩阵<br>（**本程序当前方式**） | 方式三：固件广播哨兵键码<br>（已向商家提议） |
| --- | --- | --- | --- |
| 原理 | 监听 Windows 收到的每一个按键 | 经 Vial raw HID 主动读物理矩阵，本地复现层逻辑 | 固件在切层时额外发一个不常用键码（如 F13–F24） |
| 能否发现层键 | **不能**——层键不产生报文 | 能 | 能（被动监听哨兵键码即可） |
| 是否需要固件配合 | 不需要 | 不需要（但键盘需解锁） | **需要改固件** |
| 普通键高亮 | 可以 | 可以（同样走被动监听，见"混合模式"） | 可以 |
| 实际问题 | 对层键完全失效 | **这把键盘的固件有缺陷：读矩阵的请求会把它冻住约 1 秒**（详见[固件问题排查](docs/firmware-issue.md)），造成吞键、连打 | 无轮询、无干扰，是最干净的方案 |
| 本程序的态度 | 保留用于**普通键**的高亮 | 当前采用：轮询只喂层键，普通键交给方式一 | 提案中（[邮件](docs/vendor-email.md)），等待商家回应 |

所以当前程序是方式一 + 方式二的**混合**：被动监听负责看得见的键（精确到每次按下，
不发任何请求），轮询矩阵只负责看不见的层键——这也是把轮询频率放慢（默认 60 ms）
仍能实时高亮的原因。方式三若能实现，轮询可以彻底取消。

## 工作原理

```
USB (Vial raw HID, usage 0xFF60/0x61)                     系统按键事件 (Raw Input, 只读)
  └─ 后台线程每隔固定间隔读一次物理矩阵 (VIA 0x02/0x03，默认 60 ms)      └─ 被动监听：键盘发给
       └── 只把层键 (MO/LT/TG/…) 的按下/松开喂给引擎                          Windows 的每一个按键
       └─ LayerEngine 按 QMK 规则复现层切换 (MO/LM/LT/TG/TO/TT/DF/OSL)       └── 反查出键位位置 →
            └─ 最高活动层 ≠ 默认层 → 弹出浮窗，按 Vial 备份 JSON 的键码绘制键帽      悬浮窗实时高亮
```

关键设计：

- 键码统一用 QMK 的数值编码：备份文件、键盘里实际存的键位、键帽标签走同一套
  编码（`layerhud/qmk_codes.py`，数值表由 QMK 头文件生成）。
- `LT`（按住切层、轻敲输出）按当前 QMK 默认行为模拟：按下后先"待定"，
  另一个键按下时立即视为按住，或按满 tapping term 后视为按住；快速轻敲不会弹层。
  tapping term 直接取自键盘（Vial 设置编号 7），也可在设置里手动指定。
  被动监听看到"当前层解释不了的键码"时，还会让引擎立即把待定的 tap-hold 键
  定格为按住（固件比引擎更早做了决定）。
- 被动监听按 **PS/2 扫描码**识别物理键（不依赖 Windows 布局派生的虚拟键），
  小键盘/导航双图例键按 NumLock 状态区分。
- 程序只在**启动时找一次键盘并连接**，之后既不自动重连，也不再探测键盘在不在、
  有没有解锁。连接期间只发一种请求（读矩阵）；需要再连一次时点托盘菜单
  "连接键盘"。
- 键盘锁定时只显示提示界面（高亮要按住的两个键），**不发任何请求**。点一下
  浮窗（或托盘菜单"解锁键盘"）才开始解锁倒计时。

**请求节奏（重要）**：程序对键盘很克制，普通按键的高亮不依赖轮询。

- **混合模式**：轮询只负责层键（MO/LT/TG/…，按下瞬间弹层）；普通按键的高亮
  来自系统侧的被动监听（Raw Input，只读，不发任何请求），精确到每次按下，
  不会漏掉快速点击；
- 连接期间只发"读矩阵"这一种请求，间隔固定（默认 60 ms，可在设置里改），
  不随状态变化：有键按住不加速；键盘没应答也不降速，按同样的间隔再问；
  （早期版本试过自适应降速档位，实测[无法避免失败](docs/firmware-issue.md)，
  后来删掉换成固定间隔）
- 键盘锁定时一个请求都不发，直到你点浮窗要求解锁；倒计时期间每 100 ms
  一个请求，走完为止；
- 用托盘菜单关掉"显示悬浮键盘"后，**一个请求都不发**，程序休眠，重新打开才
  恢复。回到默认层时浮窗自动淡出、或点右上角 ✕ 把它收起，都只是显示上收起，
  轮询照常进行；
- 键盘连续 3 秒没有应答，这次连接就结束，程序回到空闲，不会自己重试。

## 已实现功能

- 层键弹出：`MO` / `LM` / `LT` / `TG` / `TO` / `TT` / `DF` / `OSL` 八种层操作
  按 QMK 规则本地复现；标题栏标明维持该层的键（如 `Layer 4 · MO(4)`）。
- 实时高亮：普通键经被动监听逐次高亮（自动重复被过滤）；`LT` 快速轻敲键帽
  闪烁 350 ms 提示；`TT` 连按计数、`OSL` 5 秒一次性层。
- 真实键宽：优先使用键盘内嵌定义（Vial definition，LZMA 分段下载后缓存到
  `%APPDATA%\LayerHUD\cache\`），读不到时按矩阵网格绘制。
- 键位比对：从键盘读出实际键位（VIA 分段读取，28 字节/次，偏移回显校验）
  与备份 JSON 比对，不一致时托盘气泡提醒；可切换为"直接读取键盘键位"。
- 按键音效（默认关）：每次按下播放一声打字音（内置 `assets/typewriter.mp3`，
  经随机音高/电平变体去重复感；层键来自轮询边沿，快速轻敲 LT 只响一声）。
  托盘开关 + 设置里调音量；无音频设备或库缺失时自动失效，不影响其它功能。
  启停与失败原因写入日志；打包所需的 hiddenimports 见"运行方式"一节。
- 解锁流程：识别 Vial 锁定状态，显示要按住的两个键，用户点击后才跑 5 秒
  倒计时；已解锁的键盘绝不补发解锁命令。
- 防呆：单实例锁（重复启动直接退出）；备份 JSON 被外部改写时自动重新载入；
  2.4G 接收器探测（提示改用有线）；与 `uid` 绑定（忽略同机其他 Vial 键盘）。
- 浮窗：自绘键帽（Vial 键帽样式，含 `LT2(KC_SPACE)`、`LSFT(KC_9)`、自定义
  USER 键等写法）、不抢焦点、可鼠标穿透、拖动标题栏记忆位置、淡入淡出、
  每显示器约束；右键浮窗弹出与托盘一致的菜单。
- 诊断：托盘气泡、日志轮转、逐键追踪（默认关闭，见下）、单元测试覆盖协议/
  引擎/监听/GUI/音效（143 个用例，全部离线，不需要硬件）。

## 架构与模块

```
layerhud/
  qmk_codes.py        数值键码 <-> Vial 字符串（LT2(KC_SPACE)、LSFT(KC_9) …）
  qmk_codes_data.py   生成的键码数值表（源自 QMK 头文件，GPL-2.0+）
  keymap.py           备份 JSON / 键盘实时键位 -> Key、层表、比对
  labels.py, labels_data.py   键码 -> 键帽文字（Vial 键帽样式）
  layer_engine.py     QMK 层状态模拟（含 LT 待定 / tapping term）
  vial_device.py      Vial/VIA raw HID 协议（清空迟到应答、分段读取带校验）
  device_worker.py    后台线程：发现设备、锁定状态、矩阵轮询、读取实时键位
  key_listener.py     Windows Raw Input 被动监听（扫描码 -> 键码，只读）
  keyboard_def.py     物理几何（设备定义解析 / 网格回退）
  overlay.py          悬浮窗（自绘键帽、不抢焦点、可穿透）
  tray.py             托盘菜单与气泡
  settings.py         设置持久化（%APPDATA%\LayerHUD\settings.json）
  settings_dialog.py  设置对话框
  sound.py            按键音效（采样变体去重复感、拉模型混音、miniaudio 播放）
  app.py              Controller（信号接线）、HeadlessHarness、DemoPlayer、run
tests/                单元测试（协议、解析、层引擎、几何、监听、音效、离屏 GUI、端到端）
tools/                诊断工具与键码表生成器（见下）
docs/                 固件问题排查报告、给商家的邮件草稿、截图
sample/               开发用的示例备份 JSON
backup/               已废弃的自适应轮询策略（poll_policy.py）；旧版 exe 只留在本地
```

线程模型：GUI 线程（浮窗/托盘/设置）不碰设备；`DeviceWorker`（QThread）独占
键盘连接，层引擎只归它改动，GUI 通过信号接收状态；`RawKeyListener`（QThread）
只收 Windows 按键，与设备零交互。一次会话的时序：
发现设备（`FE 00`）→ 读锁定状态（`FE 05`）→ （锁定时等用户点击 → `FE 06`/`FE 07`
倒计时）→ 几何先给网格、后台下载定义 → 读实时键位（`11`+`12`+`FE 0A`）→
进入矩阵轮询（`02 03`）直至会话结束。

## 固件冻结（当前最大问题）

这把键盘的固件有一个缺陷：通过 Vial 接口**读取矩阵**（VIA `0x02/0x03`）
的请求会把固件主循环冻住约 1 秒——请求要等约 1 秒才被处理，期间固件既不
扫描矩阵，也不收发按键的 USB 报告。不读矩阵的命令（读状态、读 uptime 等）
几乎不会触发；风暴状态下每几秒冻一次，任何轮询间隔都躲不掉，连 1 秒一次
也会失败。

**为什么表现为吞键和长按**：LayerHUD 为了知道当前在哪一层，必须周期性地
读一次物理矩阵，而冻结窗口什么时候出现是随机的——正好落在你敲键的瞬间，
就会出现两种情况：

- **按下和抬起都落在这约 1 秒里**（快速敲一下）：固件解冻后第一次扫描矩阵
  时，键已经抬起来了，从头到尾没有产生"按下"事件——这个键就被吞掉了
  （下表右图）；
- **按下在冻结前、抬起落在窗口里**："按下"已正常上报，但"抬起"要等固件
  解冻后才补发，Windows 在约 1 秒里收不到松开，就把这把键当作一直按住，
  触发系统自动重复（默认按下 500 ms 后每秒约 30 次）——一下变成一串
  （下表左图）。

实际效果（屏幕录像，画面下方就是 LayerHUD 浮窗）：

| 只按一次，却连出一串（收不到"抬起"） | 按下了，字符却没出现（收不到"按下"） |
| --- | --- |
| ![只按一次被持续按下](docs/screenshots/bug_single_press_repeats.gif) | ![按下但吞字](docs/screenshots/bug_press_swallowed.gif) |

完整的分级证据、按间隔的失败率、已排除的解释和对照上游固件的分析见
[docs/firmware-issue.md](docs/firmware-issue.md)。已向商家反馈并提议固件侧
方案（[docs/vendor-email.md](docs/vendor-email.md)）。

在固件修正之前：出现连续重复按键时，把设置里的轮询间隔调大，或者用托盘菜单
关掉悬浮显示（程序完全休眠，一个请求都不发）。调大间隔只能减少，不能根除。

**欢迎一起交流解决方案**：如果你也在用这把键盘（或任何 Vial 键盘）遇到类似的
打字卡顿/连打问题，或者对固件侧的解决思路有想法——比如本程序向商家提议的
"切层时固件广播一个不常用键码（F13–F24），让软件被动监听、彻底取消轮询"
（见[邮件草案](docs/vendor-email.md)）——欢迎提
[issue](https://github.com/ChengZikuang/40-float-keyboard/issues) 或参与讨论。
排查数据与复现方法都整理在[排查报告](docs/firmware-issue.md)里，可直接取用。

## 首次使用

1. 准备你的 Vial 备份 JSON（Vial 图形界面 → File → Download this layout）。
   启动时必须提供一份：矩阵尺寸等基本信息来自它（开发源码运行时默认用
   `sample/` 里的示例）。
2. 运行 `LayerHUD.exe`。首次运行会弹出文件选择框选择备份 JSON。
3. **解锁键盘**：键盘每次重新上电后都需要解锁一次（Vial 固件的设计）。
   LayerHUD 连接后会显示高亮 Esc 和 Q 的界面，但不会自己动。**点一下浮窗**
   （或托盘菜单"解锁键盘"），然后按住这两个键约 5 秒，进度条走完就开始工作。
   开始之后请按完：中途放弃会让键盘停在"解锁进行中"，Vial 就连不上了，
   只能断电重插恢复。

   <p align="center"><img src="docs/screenshots/unlock.jpg" width="396" alt="解锁提示界面：高亮要按住的键，进度条走完即解锁"></p>
4. 也可以在 Vial 里解锁（Security → Unlock，之后关掉 Vial 也不会重新上锁），
   再点托盘菜单"连接键盘"。
5. 之后按住层键即可看到对应层弹出。标题栏会写明是哪个键在维持这一层，
   例如 `Layer 4 · MO(4)`。

连线后程序会从键盘读出实际键位并与备份文件比对；不一致时在托盘气泡里提醒
（悬浮显示可能与实际不符），此时请在 Vial 里重新导出备份，或开启
"直接读取键盘键位"。

## 托盘菜单

- 设备状态（未连接 / 已锁定 / 正在解锁 / 已连接 / 休眠）
- 连接键盘（再找一次键盘并连接；除此之外程序不会自动探测）
- 解锁键盘（开始解锁倒计时；点浮窗也一样）
- 选择键位文件… / 重新载入键位
  （文件被 Vial 或编辑器改写时会自动重新载入，不用手动点）
- 显示悬浮键盘（关掉后程序休眠，一个请求都不发；打开后恢复）
- 鼠标穿透悬浮窗（开着时浮窗不拦截点击，也不能拖动）
- 总是显示（默认层也常驻显示）
- 直接读取键盘键位（显示以键盘里存的键位为准；启动时仍需一份 JSON 提供矩阵尺寸）
- 按键音效（打字声；每次按下响一声，默认关闭，音量在设置里调）
- 退出程序

悬浮窗右上角的 ✕ 只是收起当前这一次，下一次切层照常出现；要长期不显示请用
托盘里的"显示悬浮键盘"。**右键点悬浮窗（或标题栏空白处）会弹出和托盘一样的
菜单**，里面同样有"退出程序"。浮窗左上角齿轮打开设置；在标题栏外双击也能打开。

<p align="center"><img src="docs/screenshots/tray_menu.jpg" width="254" alt="托盘菜单"></p>

## 设置（浮窗左上角齿轮）

| 项目 | 说明 |
| --- | --- |
| 轮询间隔 | 两次读矩阵请求之间的间隔，默认 60 ms，所有状态下保持不变。混合模式下普通键高亮不受它影响，调大只会让层键响应变慢；但**层键本身靠轮询发现**，快速轻敲 TG 这类键若整个落在两次轮询之间会被漏掉，所以不建议大于 100 ms。间隔越小越容易触发这把键盘的固件冻结（见上文） |
| 缩放 | 1.0 = 每个键位 64 逻辑像素；与屏幕宽度无关 |
| 不透明度 | 默认 100%（完全不透明）。调低后底下的文字会透出来 |
| 按住切层的判定时间 | 默认"自动"：取键盘里的 Vial 设置，其次取备份文件 |
| 鼠标穿透 | 与托盘菜单同一开关 |
| 默认层也一直显示 | 与托盘菜单同一开关 |
| 不读 JSON，直接显示键盘里存的键位 | 与托盘菜单同一开关 |
| 按键音效 | 与托盘菜单同一开关。它监听的是 Windows 收到的所有键盘：笔记本内置键盘按下去也会响 |
| 音效音量 | 0–150%，默认 100%（采样已归一到 -6 dBFS，多个声音重叠时自动混音） |
| 悬浮窗位置 | 拖动标题栏移动，松手即保存。**注意："恢复默认位置"按钮目前是坏的**（见"已知缺陷"），点击后确定会报错且位置不恢复 |

<p align="center"><img src="docs/screenshots/settings_dialog.jpg" width="380" alt="设置对话框"></p>

## 运行方式（开发）

```bash
python -m venv .venv
.venv\Scripts\pip install -r requirements.txt
# 单元测试（协议/引擎/监听/GUI/音效/端到端，143 个用例，全部离线，不需要硬件）
.venv\Scripts\python -m unittest discover -s tests
# 离屏截图（不连键盘）；--geometry device 使用缓存的键盘定义（真实键宽）
.venv\Scripts\python -m layerhud --screenshot out.png --layer 2 --geometry device
# 模拟按键演示：真实窗口里依次按住 MO / LT / TG，约 8 秒后退出，不需要键盘
.venv\Scripts\python -m layerhud --demo
# 打包
build.bat   # 产物 dist\LayerHUD.exe
```

命令行参数：`--json <备份>`（等同首次选择，会记住）、`--screenshot`、
`--layer`、`--geometry grid|device`、`--pressed "行:列,…"`（截图里模拟按下）、
`--demo`。

打包注意：`LayerHUD.spec` 的 `hiddenimports` 里 `cffi` / `_cffi_backend`
是按键音效所依赖的 miniaudio（cffi 扩展）必需的——源码没有任何地方静态
`import cffi`，漏掉它们会让 exe 里 `import miniaudio` 静默失败，音效提示
"no audio decoder or sample"（2026-12-11 踩过）。给可选功能加依赖后，用
`pyi-archive_viewer -l dist\LayerHUD.exe` 核对二进制是否真的进包；纯 Python
模块在 PYZ 里，TOC 只列二进制扩展。

诊断工具（`tools/`）：

| 工具 | 用途 |
| --- | --- |
| `probe_keyboard.py` | 读出键盘实际键位、解锁状态，并记录矩阵轮询的时序 |
| `probe_rawinput.py` | 纯被动打印每个按键的原始字段（make code / flags）和换算出的键码，核对扫描码表（不发送任何东西，Ctrl+C 结束） |
| `keytrace.py` | 被动记录按键的按下/松开时间戳，统计"自动重复"（不发送任何东西） |
| `poll_patterns.py` | 分阶段对比不同轮询频率下的卡顿和自动重复（需打字配合） |
| `trace_layer_highlight.py` | 实时打印矩阵按键、层切换和悬浮窗应收到的高亮事件（排查高亮丢失） |
| `hid_stall_ab.py` | 分命令、分间隔对比键盘无应答的频率；`--retry` 在超时后立即重发，
  区分"固件冻住"和"丢包"；通过 uptime 检测 MCU 复位。`matrix` 阶段需要先在 Vial 里
  解锁；本工具和程序一样不会发起解锁 |
| `stall_probe.py` | 把"Windows 收到的按键（含自动重复）"和"矩阵轮询成败、USB 插拔"
  放在同一条时间线上（需要配合打字），验证卡顿是否造成连续打字；
  `--plan off:120` 是纯被动模式，一个请求都不发，用来做"不轮询时键盘本身正不正常"的基线 |
| `autoquit_run.py <秒>` | 运行真实程序一段时间后按托盘"退出"的流程结束，打印状态变化 |
| `demo_shots.py <输出目录>` | 模拟演示并在关键时刻抓取屏幕上的浮窗 |
| `opacity_probe2.py` / `opacity_probe3.py` | 测量浮窗在真实桌面上的不透明度 |
| `winorder.py` | 查看浮窗在 Windows Z 序中的位置 |
| `gen_qmk_codes.py` | 由 QMK / vial-qmk 头文件重新生成 `layerhud/qmk_codes_data.py` |

所有工具都在仓库根目录、用项目 venv 启动。例如纯被动监听的 `probe_rawinput.py`
（打印每个按键的原始字段和换算出的键码，不连键盘、不发任何请求，Ctrl+C 结束）：

```bash
.venv\Scripts\python.exe -I tools\probe_rawinput.py
```

注意：`probe_keyboard.py` 轮询很密（约 10 ms），按已掌握的规律这会诱发冻结态；
用它测"正不正常"时要多加解读。`hid_stall_ab.py` 的 write-failed 分支有一个
未定义变量（`extra`）会在设备真掉线时崩掉工具本身；`poll_patterns.py` 对
"未找到键盘"的判空位置不对。这两个小毛病尚未修，不影响主程序。

日志在 `%APPDATA%\LayerHUD\layerhud.log`（超过 512KB 轮转），记录连接、锁定状态
变化、切层和通信异常，以及按键音效的启用/关闭/失败原因（音效失败时气泡转瞬
即逝，日志是唯一留痕）。逐键记录（每个按键的原始键码、扫描码和高亮去向）默认
关闭——那等于记录用户敲过的每个键；设环境变量 `LAYERHUD_KEYTRACE=1` 再启动
才会写入，排查"高亮和按的键对不上"时用。

## 已知问题与缺陷

按责任分层。固件问题占大头，细节见
[docs/firmware-issue.md](docs/firmware-issue.md)。

**固件（无法在程序侧修复）**

- 读矩阵请求冻住主循环约 1 秒（上文"固件冻结"）。
- "解锁进行中"是粘滞状态：只应答少数 Vial 命令，Vial GUI 会认不出键盘，
  `vial_lock` 清不掉，只能完成解锁或断电重插。所以点浮窗后请把两个键按够 5 秒；
  程序在你没有点击时绝不发起解锁。
- 无线（2.4G / 蓝牙）下读不到矩阵：层状态只在固件里，接收器不转发。
  程序检测到接收器会提示改用有线。
- 与 Vial 图形界面同时用会互相干扰：两者共用同一条请求-应答通道，应答会串到
  对方那里。用 Vial 之前先关掉悬浮显示（休眠），用完再打开。

**方式固有（当前方案的代价）**

- 层键靠轮询发现：完全落在两次轮询之间的快速轻敲（TG 等）会被漏掉；
  引擎复现的层状态无法与固件对账自校正。
- 被动监听只认基本键码 0x04–0x73 与修饰键码 0xE0–0xE7：物理修饰键按下/松开
  会高亮，但固件自己按住的修饰键（如 mod-tap 粘出的 shift）没有按键事件，
  不会高亮；媒体/鼠标键不高亮；且它监听的是 Windows 收到的所有键盘，不区分
  是不是这把 40% 键盘。
- 按键音效继承被动路径的视野：只响 Windows 收到的键，且**所有键盘都响**
  （笔记本内置键盘按下去也会响，不分设备）；层键那一声来自轮询边沿，轻敲
  整个落在两次轮询之间时无声（此时固件若补发空格，空格声正常）；被固件冻结
  吞掉的键不会响（键没到 Windows，程序无从得知）。逐键发声延迟未实测，
  设计为一次信号跳转 + 30 ms 回调缓冲。
- 层逻辑按 QMK 默认行为复现，`OSL` / `LM` / `TT` 未在这把键盘上逐一验证；
  不支持 layer-lock、tri-layer、swap-hands、tap-dance、combos。

**程序已知缺陷（代码级，尚未修）**

- 设置里"恢复默认位置"按钮是坏的：确定时抛 `AttributeError`
  （`Overlay` 缺少 `reset_position` 方法），位置不恢复，其后设置步骤也不执行。
- mod-tap 键码基值写错：`qmk_codes.py` 里 `QK_MOD_TAP = 0x6000`，QMK 实际是
  `0x2000`。`LCTL_T(KC_ESC)` 这类键从备份解析出的数值、与键盘实际键位的比对
  都会错（层键不受影响；未实机验证）。
- 解锁倒计时的轮询间隔是 100 ms，与固件判定阈值（`timer_elapsed > 100`）
  相同、余量为零；官方 Vial 用 200 ms。理论上可能因一次请求晚到而重置倒计时。
- `assets/typewriter.mp3` 授权不明：内嵌 XMP 显示 2016-05-07 由 Adobe
  Audition CC 2015（Macintosh）保存，早于本项目十年，仓库里没有授权记录。
  公开发布视频或分发 exe 前应替换为自有采样（顺带更贴近真实键盘音色）。
- 无应用图标和版本资源；`requirements.txt` 未锁版本；`qmk_codes_data.py` 由
  QMK 头文件生成（GPL-2.0-or-later），本仓库尚未声明自己的许可证。

## 目录结构 / 数据位置

| 路径 | 内容 |
| --- | --- |
| `dist\LayerHUD.exe` | 打包产物（PyInstaller one-file，隐藏导入 `hid` / `cffi`，内嵌音效采样） |
| `%APPDATA%\LayerHUD\settings.json` | 设置（轮询间隔、缩放、不透明度、位置、uid…） |
| `%APPDATA%\LayerHUD\layerhud.log(.old)` | 日志（512 KB 轮转） |
| `%APPDATA%\LayerHUD\cache\def_<uid>.json` | 键盘内嵌定义缓存（真实键宽） |
| `docs\firmware-issue.md` | 固件冻结问题的完整排查报告 |
| `docs\vendor-email.md` | 给商家的邮件草稿与截图清单 |
| `docs\screenshots\` | 邮件用的浮窗截图 |

## 许可

本项目代码以 [GPL-2.0](LICENSE) 发布。`layerhud/qmk_codes_data.py` 的数值键码表
由 QMK 的头文件生成（QMK 固件为 GPL-2.0+，见 `tools/gen_qmk_codes.py`），随本项目
一并按 GPL-2.0 分发。按键音效依赖的 `miniaudio`（PyPI 包，含捆绑的 miniaudio C
库与解码器）为 MIT 许可。`assets/typewriter.mp3` 来源与授权未明（见"已知问题
与缺陷"），分发前需处理。
