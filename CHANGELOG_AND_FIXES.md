# 反重力哈基米记账桌宠 (Gemini Hakimi Widget) — 问题排查与架构更新文档 (v2.2)

> **更新时间**：2026-10-21  
> **适用目录**：
> - 项目源码目录：`e:\Antigravity\Gemini-Hakimi-Widget`
> - Antigravity 插件运行目录：`C:\Users\atri\.gemini\config\plugins\gemini-hakimi-widget`

---

## 一、 核心问题排查与根因定位 (Root Cause Analysis)

在本次深度排查中，针对**“桌面悬浮桌宠打不开/看不见”**、**“点一下桌宠乱飞”**、**“模型列表存在虚构模型”**以及**“5h/周限额百分比与反重力官方不一致”**四大核心问题，定位到了具体的底层系统级根因：

### 1. 为什么之前桌面悬浮桌宠“启动了却看不见”？（四大叠加根因）
1. **根因 A — Windows 沙盒虚拟桌面隔离 (`WinSta0\exebox-...` vs `WinSta0\Default`)**：
   - Antigravity 的 Agent 命令行工具（以及部分后台子进程）运行在沙盒隔离的隐藏 Win32 桌面 `WinSta0\exebox-*` 中，而用户真实肉眼可见的交互式桌面是 `WinSta0\Default`。
   - 如果直接通过普通 `subprocess.Popen` 或命令行启动 WPF 桌宠而不显式指定 `STARTUPINFOW.lpDesktop = "WinSta0\\Default"`，窗口会被创建在隐藏的 `exebox` 桌面上，导致进程虽然存活但屏幕上完全看不见。
2. **根因 B — 宿主窗口最小化时产生 `-32000` 屏幕外坐标污染 (`corner_offset_x: 33930`)**：
   - 当 Antigravity 主窗口最小化时，Windows API `GetWindowRect` 会返回 `(-32000, -32000)`。
   - 旧版 `RecordAnchorFromCurrentPhysicalRect()` 未过滤最小化状态（`IsIconic`）与异常负坐标，导致计算出 `wRect.Left - r.Right = +33930` 并写入 `config/config.json`。此后每次启动都会把桌宠瞬間移动到 `(35850, 34005)`（屏幕右下角三万像素之外）。
3. **根因 C — 旧版 Sidecar 僵尸进程占用端口并缺少 `-STA` 参数**：
   - 旧版 `server.py` 守护进程长期占用了 WebView 缓存端口 `54716`，且其内部调用 `powershell.exe` 启动 `HakimiWidget.ps1` 时遗漏了 WPF 必需的 `-STA`（单线程单元）参数，同时在 `config.json` 中残留了 `"speech_bubble_enabled": false`。
4. **根因 D — 瞬态命令 Job Object 生命周期回收**：
   - 在一次性命令或短生命周期 Hook 中直接启动的子进程，会在命令退出、Job Object 关闭时被操作系统连带终止。

### 2. 为什么限额百分比之前与反重力官方显示不一致？
1. **根因 A — 之前依赖本地 `transcript.jsonl` 估算而非反重力官方 RPC 状态**：
   - 本地 `transcript.jsonl` 只记录了当前机器已落盘的对话 step token，无法获知云端真实的滚动配额池剩余比例（`remainingFraction`）与精确重置时间（`resetTime`）。
2. **根因 B — Protobuf3 JSON 零值省略导致 `0%` 额度被误判为 `100%`**：
   - 当某个模型（如 `Claude Opus 5.5` 或 `Claude Sonnet 5.5`）剩余额度耗尽为 `0%` 时，Protobuf3 JSON 序列化会省略默认零值字段 `remainingFraction: 0`，仅返回 `quotaInfo: { "resetTime": "..." }`。若代码在字段缺失时默认回退到 `1.0`，就会把已耗尽（`0%`）的模型错误显示为 `100%`。
3. **根因 C — 内部模型占位符 (`MODEL_PLACEHOLDER_M*`) 映射偏差**：
   - 通过逆向查询 `language_server.exe` 的 `GetUserStatus` 接口，确认了反重力真实的内部模型占位符映射关系：
     - `Gemini 4 Argon` (`gemini-4-argon`)：`MODEL_PLACEHOLDER_M417` (High) / `M418` (Medium) / `M419` (Low)
     - `Gemini 3.8 Flash` (`gemini-3.8-flash`)：`MODEL_PLACEHOLDER_M318` (High) / `M319` (Medium) / `M320` (Low)
     - `Claude Opus 5.5` (`claude-opus-5-5`)：`MODEL_PLACEHOLDER_M400` (Low) / `M401` (Medium) / `M402` (High) / `M26`
     - `Claude Sonnet 5.5` (`claude-sonnet-5-5`)：`MODEL_PLACEHOLDER_M403` (Low) / `M404` (Medium) / `M405` (High)（此前误将 `M405` 归入 Gemini 4 Argon）

---

## 二、 核心修复与架构升级清单 (Changelog)

### 1. 接入反重力官方 `language_server.exe` ConnectRPC 实时配额引擎
- **涉及文件**：
  - [`src/AntigravityMonitor.ps1`](file:///e:/Antigravity/Gemini-Hakimi-Widget/src/AntigravityMonitor.ps1)
  - [`sidecars/hakimi_panel/server.py`](file:///e:/Antigravity/Gemini-Hakimi-Widget/sidecars/hakimi_panel/server.py)
- **实现机制**：
  - 自动发现本地运行的 `language_server.exe` 进程命令行中的 `--csrf_token` 与监听端口，并将可用端点缓存至 `config/ls_bridge.json`（避免重复进程扫描开销）。
  - 通过 `POST http://127.0.0.1:<port>/exa.language_server_pb.LanguageServerService/GetUserStatus`（携带 `Connect-Protocol-Version: 1` 与 `x-codeium-csrf-token`）实时拉取 `userStatus.cascadeModelConfigData.clientModelConfigs`。
  - 精确解析每个模型的 `quotaInfo.remainingFraction` 与 `quotaInfo.resetTime`：
    - 当存在 `resetTime` 但省略 `remainingFraction` 时，严格判定为 **`0%` 剩余额度**。
    - 根据 `resetTime` 距离当前时间的跨度（`> 24h` 为 7 天周限额窗口，`<= 24h` 为 5 小时滚动限额窗口）自动归类并格式化本地重置时间（如 `重置 10-28 20:26`、`重置 03:29`）。

### 2. 跨桌面突围启动 (`WinSta0\Default`) 与坐标防飞保护
- **涉及文件**：
  - [`sidecars/hakimi_panel/server.py`](file:///e:/Antigravity/Gemini-Hakimi-Widget/sidecars/hakimi_panel/server.py)
  - [`src/HakimiWidget.ps1`](file:///e:/Antigravity/Gemini-Hakimi-Widget/src/HakimiWidget.ps1)
- **实现机制**：
  - 在 `server.py` 的 `start_desktop_pet()` 中使用 `ctypes.windll.kernel32.CreateProcessW` 并显式指定 `STARTUPINFOW.lpDesktop = "WinSta0\\Default"`，确保无论 Sidecar 守护进程运行在何种沙盒桌面下，WPF 桌宠永远直接呈现在用户的真实主桌面上。
  - 在 `HakimiWidget.ps1` 顶部加入 **STA 线程模式自检与自动重拉起**逻辑，杜绝因缺少 `-STA` 导致的 WPF 静默崩溃。
  - 在 `HakimiHostFollower.TryGetBounds()` 中过滤 `IsIconic(hwnd)` 与 `< -10000` 的最小化坐标，并在配置加载与锚点记录时对 `corner_offset_x/y` 强制施加 `[-1200, 600]` 边界钳制（Clamp），彻底根除最小化后桌宠飞出屏幕的问题。
  - 拖拽、贴边吸附与四象限翻转全程使用 **100% 物理像素 (`GetWindowRect` + `SetWindowPos`)**，气泡显隐采用 `Opacity + IsHitTestVisible` 零重排切换，彻底消除点击瞬间因 WPF DIP 与物理像素混用导致的乱跳。

### 3. 严格锁定反重力四大真实可用模型
- **涉及文件**：
  - [`src/Pricing.json`](file:///e:/Antigravity/Gemini-Hakimi-Widget/src/Pricing.json)
  - [`src/AntigravityMonitor.ps1`](file:///e:/Antigravity/Gemini-Hakimi-Widget/src/AntigravityMonitor.ps1)
  - [`sidecars/hakimi_panel/server.py`](file:///e:/Antigravity/Gemini-Hakimi-Widget/sidecars/hakimi_panel/server.py)
  - [`sidecars/hakimi_panel/ui.html`](file:///e:/Antigravity/Gemini-Hakimi-Widget/sidecars/hakimi_panel/ui.html)
- **模型清单**：
  1. **Gemini 4 Argon** (`gemini-4-argon`)
  2. **Gemini 3.8 Flash** (`gemini-3.8-flash`)
  3. **Claude Opus 5.5** (`claude-opus-5-5`)
  4. **Claude Sonnet 5.5** (`claude-sonnet-5-5`)
- 彻底移除了所有非反重力环境的虚构/旧版模型条目。

### 4. 交互手势分级、气泡美化与音效独立开关
- **涉及文件**：
  - [`src/WidgetWindow.xaml`](file:///e:/Antigravity/Gemini-Hakimi-Widget/src/WidgetWindow.xaml)
  - [`src/HakimiWidget.ps1`](file:///e:/Antigravity/Gemini-Hakimi-Widget/src/HakimiWidget.ps1)
  - [`sidecars/hakimi_panel/ui.html`](file:///e:/Antigravity/Gemini-Hakimi-Widget/sidecars/hakimi_panel/ui.html)
- **手势与音效优化**：
  - **单击桌宠**：触发大肥鱼原版摸头音效（`press.wav` + `release.wav`）+ 脸红 Q 弹形变 + 随机台词。
  - **单击两次桌宠（270ms ~ 950ms）或点击气泡右上角 `×` / 底部 `💬`**：独立开关头顶基础气泡。
  - **快速双击桌宠（`<= 270ms`）或点击底部 `📊` / 气泡底栏 `详情 ↗`**：展开或收起四象限自适应详情面板。
  - **缓存命中提示音独立开关 (`cache_sound_enabled`)**：默认静音免打扰，可在详情面板、右键菜单及内置 WebUI 面板中随时单独开启或关闭。


### 5. 摸头动画全面流畅化与切模型容错加固 (v2.3)
- **卡顿根因**：
  - 旧版摸头交互仅在 `MouseDown` 时瞬时写入 `ScaleX=1.06, ScaleY=0.88`，`MouseUp` 时写入 `0.96, 1.04`，随后依赖 450ms 定时器瞬间跳回 `1.0, 1.0`。全过程仅有 3 次无补间的离散阶跃（0fps 抽帧定格），导致视觉感知严重卡顿、僵硬。
- **流畅重构**：
  - 在 [`src/HakimiWidget.ps1`](file:///e:/Antigravity/Gemini-Hakimi-Widget/src/HakimiWidget.ps1) 中重构为 **WPF 原生硬件加速 60FPS Q弹物理果冻回弹引擎**（基于 `DoubleAnimationUsingKeyFrames` + `CubicEase` / `SineEase` 样条插值）：
    - **按下 (MouseDown, 95ms)**：平滑下压形变（`ScaleX: 1.0 -> 1.14`, `ScaleY: 1.0 -> 0.84`），头顶爱心气泡轻盈上浮。
    - **松开 (MouseUp, 480ms)**：4 关键帧连续弹性多级回弹（拉伸过冲 `0.91, 1.13` -> 二级压缩 `1.055, 0.955` -> 微阻尼收敛 `0.986, 1.014` -> 完美静止 `1.0, 1.0`），全程由 WPF GPU 合成器渲染，丝滑无停顿。
  - **切模型防炸加固**：
    - 加固 [`sidecars/hakimi_panel/server.py`](file:///e:/Antigravity/Gemini-Hakimi-Widget/sidecars/hakimi_panel/server.py) 中的模型索引与默认定价表，当用户切换至 `Gemini 3.8 Flash` 等任意模型时，提供完整的默认回退兜底，杜绝 `KeyError`。

### 6. 伴随 Antigravity 宿主窗口最小化隐藏与关闭联动 (v2.4)
- **核心功能**：
  - **伴随最小化隐藏**：当 Antigravity 主窗口最小化或按下 Win+D 显示桌面时，桌宠主窗口与详情面板自动无感隐藏（`Visibility = Collapsed`），不遮挡桌面。
  - **伴随还原无缝复位**：当用户从任务栏还原或点击 Antigravity 窗口时，桌宠立即同步重现，并通过 0ms `SyncNow()` 精确复位到 Antigravity 吸附角，无缝贴合。
  - **伴随关闭自动退出**：当 Antigravity 窗口关闭或主进程退出后，桌宠自动识别宿主销毁事件，在短暂确认后优雅退出并清理所有钩子与 PID 锁文件。
  - **全端开关与托盘增强**：
    - 桌宠右键菜单：`🙈 伴随 Antigravity 最小化隐藏与关闭联动`
    - 内置侧边栏 WebUI：`🙈 伴随最小化隐藏与退出` 复选框
    - 系统托盘图标支持右键呼出菜单与左键唤醒隐藏状态下的桌宠。

### 7. 轮次完成提示音彻底独立静音与关闭再开自启闭环 (v2.5)
- **轮次提示音独立开关修复**：
  - 排查发现 `sidecars/hakimi_panel/ui.html` 在每轮对话结束（`lastSeenStepIndex` 增长）时无条件执行了 `playSound('chime')`，且在 `playSound` 过滤条件中仅检查了 `['task', 'cost']` 而遗漏了 `chime`。导致用户在保留“摸头音效”而关闭“轮次提示音”时，每轮仍会收到响铃打扰。
  - 修复后：在 `ui.html` 与 [`src/HakimiWidget.ps1`](file:///e:/Antigravity/Gemini-Hakimi-Widget/src/HakimiWidget.ps1) 中将所有自动提示音（`chime`, `task`, `cost`, `coin`）完全受控于 `cache_sound_enabled`，摸头音效仅响应用户主动 Rua 头的 `press`/`release`。
- **关闭再开自启闭环 (Companion Auto-Revive)**：
  - **伴随退出更迅速**：在 `HakimiWidget.ps1` 中将宿主关闭判定容错时间缩短至 750ms / 300ms，宿主窗口关闭后桌宠快速随同退出。
  - **伴随再开自动拉起**：在 [`sidecars/hakimi_panel/server.py`](file:///e:/Antigravity/Gemini-Hakimi-Widget/sidecars/hakimi_panel/server.py) 中新增后台宿主伴随守护线程 `_companion_watcher_loop`，当用户重新打开 Antigravity 时，守护线程检测到 Antigravity 窗口打开且桌宠未在运行时，自动跨桌面在 `WinSta0\Default` 重新拉起桌宠，彻底形成“打开自启 -> 最小化隐形 -> 还原复位 -> 关闭退出 -> 再开重连”的全生命周期伴随闭环！


### 8. 伴随生命周期与 Win32 状态机隔离升级 (v2.6)
- **最小化与关闭状态混淆根治**：
  - 排查发现 Win32 中最小化（`IsIconic(hwnd)`）仍保持窗口可见性，而 Electron 窗口关闭时会先执行 `ShowWindow(SW_HIDE)`（使 `IsWindowVisible == 0` 但 `IsIconic == 0`）。旧版代码将非可见窗口误判为最小化，导致窗口关闭时桌宠误陷入“睡眠折叠”等待还原状态。
  - 重构后严格区分状态机：`IsHostMinimized()` 仅在 `IsIconic` 时判定；`IsHostWindowAlive()` 必须满足 `IsWindowVisible || IsIconic`。宿主关闭后 500ms 内确定性退出。
  - 窗口标题模糊匹配增强：通过 `IndexOf("Antigrav", ...)` 兼容带前缀或被截断的窗口标题（如 `Antigrav...`）。
  - 用户手动退出标志（`USER_MANUALLY_STOPPED`）：区分用户在 UI 上的主动关闭操作，避免误自动重新唤醒，直到下一次 Antigravity 会话重启。

### 9. 台词哈基米更名为 Gemini、专属定制台词与摸头台词池修复 (v2.7)
- **台词库全量更新**：
  - 在 [`assets/quotes.json`](file:///e:/Antigravity/Gemini-Hakimi-Widget/assets/quotes.json) 中将所有“哈基米”全部统一更名为“Gemini”。
  - 新增定制专属台词：
    - `"本猫有权对任何人哈气 哈！"`
    - `"我将用最深邃的话告诉你极其极其极其极其极其极其"`
  - 将定制台词同步纳入闲置（`idle`）与摸头互动（`pet`）台词库。
- **摸头随机台词池修复**：
  - 排查发现 [`src/HakimiWidget.ps1`](file:///e:/Antigravity/Gemini-Hakimi-Widget/src/HakimiWidget.ps1) 中原本引用了 `$Quotes.headpat`（而 JSON 中键名为 `pet`），导致摸头时台词池为空。
  - 修复后将 `$Quotes.pet` 与 `$Quotes.idle` 联合并集构建随机池，每次摸头点击均能 100% 随机触发台词气泡展示（持续 4 秒）。
  - 同步更新内置 WebUI 面板（[`sidecars/hakimi_panel/ui.html`](file:///e:/Antigravity/Gemini-Hakimi-Widget/sidecars/hakimi_panel/ui.html)）摸头点击台词池。

### 10. 速率监控全新接入 TPS (Tokens Per Second) 实时吞吐指标 (v2.8)
- **多端速率监控指标升级**：
  - 在 Sidecar 服务层（[`sidecars/hakimi_panel/server.py`](file:///e:/Antigravity/Gemini-Hakimi-Widget/sidecars/hakimi_panel/server.py)）与桌面监控层（[`src/AntigravityMonitor.ps1`](file:///e:/Antigravity/Gemini-Hakimi-Widget/src/AntigravityMonitor.ps1)）中新增 `current_tps` 与 `max_tps` 指标计算（基于 60s 滑动窗口平滑折算，严格对应 TPM 与层级限额）。
  - **内置 WebUI 面板**（[`sidecars/hakimi_panel/ui.html`](file:///e:/Antigravity/Gemini-Hakimi-Widget/sidecars/hakimi_panel/ui.html)）：在“⚡ 实时速率与上下文限额”卡片中新增 **TPS (每秒 Token 速率)** 独立进度条与数值显示（采用亮粉-紫霓虹渐变），支持动态 K/M 单位自适应。
  - **桌面悬浮挂件**（[`src/HakimiWidget.ps1`](file:///e:/Antigravity/Gemini-Hakimi-Widget/src/HakimiWidget.ps1)）：将详情窗口的第二区域扩展为 4 列自适应网格（`RPM 每分请求` / `TPM 每分Token` / `TPS 每秒Token` / `上下文占比`），保持 352px 紧凑美观与高信息密度。

### 11. 整体架构深度解耦重构与伴随生命周期彻底根治 (v3.0)
- **根目录冗余脚手架脚本收敛**：
  - 移除了根目录下与 `scripts/` 重复的 6 个历史遗留脚本（`Create-Desktop-Shortcut.ps1`, `Disable-AutoStart.bat`, `Enable-AutoStart.bat`, `Launch-Hakimi.vbs`, `Start-Widget.bat`, `Stop-Widget.bat`），统一收敛至 `scripts/` 目录，根目录保持规范纯粹。
- **宿主窗口精准识别与误判彻底根治**：
  - **根因发现**：此前宿主探测因使用粗粒度标题模糊匹配（`IndexOf("Antigrav")`），极易将打开了项目文件夹的 Windows 资源管理器 `explorer.exe`（标题带有 `Antigravity` 且后台窗口处于最小化）误判为 Antigravity 宿主，导致桌宠绑定错对象、拒绝跟随真实主窗口最小化或退出！
  - **重构加固**：在 [`src/HakimiWidget.ps1`](file:///e:/Antigravity/Gemini-Hakimi-Widget/src/HakimiWidget.ps1) 与 [`sidecars/hakimi_panel/server.py`](file:///e:/Antigravity/Gemini-Hakimi-Widget/sidecars/hakimi_panel/server.py) 中，对宿主识别引入三级强校验：
    1. 进程名称必须严格包含 `antigravity.exe`（排除 powershell / explorer / chrome 等）；
    2. 窗口类名必须精准匹配 Electron 主窗口专用类名 `Chrome_WidgetWin_1`；
    3. 过滤桌宠自身与空面积窗口。
  - **伴随生命周期闭环**：
    - 最小化判定：结合 Win32 `IsIconic(hwnd)` 与屏幕外坐标边界（`rect.Left <= -10000`），确保最小化或 Win+D 时桌宠 100% 同步隐藏；还原时立即复现并吸附复位。
    - 退出判定：宿主窗口关闭或进程退出后 400ms 内，桌宠确定性自动调用 `$window.Close()` 优雅退出并释放资源。
- **数据总线单一事实来源 (SSOT) 收敛**：
  - 在 [`src/AntigravityMonitor.ps1`](file:///e:/Antigravity/Gemini-Hakimi-Widget/src/AntigravityMonitor.ps1) 中重构数据获取层：桌宠轮询优先通过本地 REST API（`http://127.0.0.1:54716/api/stats`）极速拉取 Sidecar 聚合数据，两端指标（Token、费用、5h/周配额、RPM/TPM/TPS）永久 100% 保持严格一致，同时避免重复扫描磁盘日志与重复进程端口探测。保留离线独立启动降级容灾能力。

---

### 12. 新增 Gemini 4 Hydrogen / 4 Carbon 与独立额度池重置时间彻底修复 (v3.1)
- **新增反重力新模型支持**：
  - **Gemini 4 Hydrogen** (`gemini-4-hydrogen` / `MODEL_PLACEHOLDER_M525~M528`)：在 [`src/Pricing.json`](file:///e:/Antigravity/Gemini-Hakimi-Widget/src/Pricing.json)、[`sidecars/hakimi_panel/server.py`](file:///e:/Antigravity/Gemini-Hakimi-Widget/sidecars/hakimi_panel/server.py) 与 [`src/AntigravityMonitor.ps1`](file:///e:/Antigravity/Gemini-Hakimi-Widget/src/AntigravityMonitor.ps1) 中正式接入，识别为与 **Gemini 3.8 Flash** 共用 **`Flash/H 共享池`**。
  - **Gemini 4 Carbon** (`gemini-4-carbon` / `MODEL_PLACEHOLDER_M670`)：支持识别 `GetUserStatus` 返回的 `disabled: true` 与 `Unavailable` 状态；在账号未解锁 Ultra 权限时清晰展示“暂不可用 · 需 Ultra / 未解锁”徽标，若未来权限开启且下发 `quotaInfo` 将自动无缝切换为实时额度。
- **根因定位与修复 A — ConnectRPC HTTPS 自签名协议与陈旧桥接缓存**：
  - 排查实测发现新版 `language_server.exe` 启动参数使用 `--https_server_port 0`，在随机本地端口（如 `14157`）暴露 **HTTPS** ConnectRPC 服务（使用自签名证书），而旧版代码仅尝试 `http://` 请求，且只要旧 `ls_bridge.json` 文件存在就不会重新扫描活跃进程，导致全部模型退回本地日志估算。
  - 修复方案：在 [`sidecars/hakimi_panel/server.py`](file:///e:/Antigravity/Gemini-Hakimi-Widget/sidecars/hakimi_panel/server.py) 与 [`src/AntigravityMonitor.ps1`](file:///e:/Antigravity/Gemini-Hakimi-Widget/src/AntigravityMonitor.ps1) 中同时支持 **HTTPS（允许本地自签名证书）+ HTTP** 双协议探测；一旦缓存端点失效，立即穿透扫描当前活跃的 `language_server*` 进程并自动重写最新 `config/ls_bridge.json`。
- **根因定位与修复 B — 跨额度池重置时间交叉污染与 `SyncFromSidecar()` 字段错配**：
  - 修复了旧版 `server.py` 与 `AntigravityMonitor.ps1` 全局抓取首个 `weekly_live_reset` / `five_live_reset` 并覆盖写入所有模型卡片的严重 Bug——彻底杜绝 **Flash/Hydrogen**、**Argon 独立池** 与 **Claude 独立池** 互相串用重置时间或伪造重复进度条的问题。
  - 重构多端展示 UI（[`sidecars/hakimi_panel/ui.html`](file:///e:/Antigravity/Gemini-Hakimi-Widget/sidecars/hakimi_panel/ui.html)、[`src/WidgetWindow.xaml`](file:///e:/Antigravity/Gemini-Hakimi-Widget/src/WidgetWindow.xaml)、[`src/HakimiWidget.ps1`](file:///e:/Antigravity/Gemini-Hakimi-Widget/src/HakimiWidget.ps1)）：每张模型卡片改为独立单池展示（带清晰池标识胶囊与精确到秒/天的独立倒计时），桌宠头顶气泡双行改为主池与伴生独立池对比。
  - 修复了 `AntigravityMonitor.ps1` `SyncFromSidecar()` 同步 `$ModelQuotas` 字典键名（`Key`/`DisplayName`/`FiveHourRemainingPct` 等）与 `HakimiWidget.ps1` 不一致导致的字段错配问题。

---

### 13. 桌宠点击卡顿与 UI 线程高占用根治 (v3.1.1)
- **核心根因定位**：
  1. **`IsHostProcessAlive()` / `FindAntigravityWindow()` 在 50ms UI 定时器内高频调用 `.NET Process.GetProcessById`**：在 [`src/HakimiWidget.ps1`](file:///e:/Antigravity/Gemini-Hakimi-Widget/src/HakimiWidget.ps1) 的 `HakimiHostFollower.IsHostProcessAlive()` 中，每次 `50ms` `$animTimer` tick 均在 WPF UI 线程调用 `Process.GetProcessById((int)_targetPid).HasExited` 且未调用 `.Dispose()`。基准实测单次耗时约 `100.76ms`（大于 `50ms` 帧间隔），导致 UI 线程长期处于 100% 阻塞排队状态（进程 5 分钟内累积 CPU 超 `250s`、内存约 `277MB`、句柄泄漏至 `1960+`），点击与拖拽事件被严重积压卡顿。
  2. **`Update-UI` 每 1.5s 全量重建细节卡片树与可变画刷**：`$pollTimer` 每次触发无论详情窗口是否打开或数据是否变化，都会清空 `$ModelQuotaStack` 并重建全部 6 组卡片控件、事件闭包及未冻结画刷。
  3. **本地环回 HTTP 请求未绕过系统代理**：[`src/AntigravityMonitor.ps1`](file:///e:/Antigravity/Gemini-Hakimi-Widget/src/AntigravityMonitor.ps1) 中的 `WebRequest` 未显式设置 `$req.Proxy = $null`，首包触发系统代理探测耗时约 `55ms`。
- **修复与优化**：
  - 将 `HakimiHostFollower` 存活与进程名探测替换为纯 Win32 P/Invoke（`OpenProcess(PROCESS_QUERY_LIMITED_INFORMATION)` + `GetExitCodeProcess` + `QueryFullProcessImageName` + `CloseHandle`），单次耗时从 `100.76ms` 降至约 `0.033ms`（零句柄泄漏），并在 `FindAntigravityWindow` 中前置便宜的 `Chrome_WidgetWin_1` 类名/标题/尺寸过滤与 `250ms` 重扫节流。
  - 在 `OnWinEvent` 与 `MoveWidgetPhysical` / `MoveDetailPhysical` 中增加宿主区域与目标坐标去重，避免未发生位移时的冗余 `SetWindowPos` 重绘；宿主隐藏时跳过呼吸动画更新。
  - 在 [`src/HakimiWidget.ps1`](file:///e:/Antigravity/Gemini-Hakimi-Widget/src/HakimiWidget.ps1) 中新增 `Get-FrozenBrush` 冻结画刷缓存与 `$ModelQuotaStack` 内容签名增量更新，仅在详情窗打开且配额数据实际变化时重绘卡片；在 `Set-BubbleVisible` 中跳过无变更磁盘写盘，并将退出请求与 [`src/AntigravityMonitor.ps1`](file:///e:/Antigravity/Gemini-Hakimi-Widget/src/AntigravityMonitor.ps1) 的 `SyncFromSidecar()` / `CallLanguageServerGetUserStatus()` 统一设置为 `$req.Proxy = $null` 直连。

---

### 14. Orchestrator 模式逐轮真实调用模型 ID 抓取与精准分步计价 (v3.2)
- **核心问题**：
  - Antigravity 新增 **Orchestrator 模式**（如 `Orchestrator (Argon)` -> `MODEL_PLACEHOLDER_M668`），同一会话中会在规划轮调用旗舰规划模型 `gemini-pro-orchestrator-g1-pro`（按 `gemini-4-argon` `$2/$10`、命中 `$0.10` 及 `argon` 独立池计费），在执行轮自动下发给高速执行模型 `gemini-flash-worker-agy`（`MODEL_PLACEHOLDER_M669`，按 `gemini-4-hydrogen` `$0.75/$3.75`、命中 `$0.075` 及 `flash_hydrogen` 池计费）。
  - 旧版记账逻辑（[`sidecars/hakimi_panel/server.py`](file:///e:/Antigravity/Gemini-Hakimi-Widget/sidecars/hakimi_panel/server.py) 与 [`src/AntigravityMonitor.ps1`](file:///e:/Antigravity/Gemini-Hakimi-Widget/src/AntigravityMonitor.ps1)）仅按单个全局 `active_model` 或整会话单一缓存 `get_conv_model(conv_id)` 统算 `today` / `session` / `last_turn` / `recent_turns` 账单，且未映射 `MODEL_PLACEHOLDER_M668` / `M669` / `M322`。
- **修复与升级**：
  - **逐轮真实调用模型 ID 提取 (`get_conv_step_models`)**：在 [`sidecars/hakimi_panel/server.py`](file:///e:/Antigravity/Gemini-Hakimi-Widget/sidecars/hakimi_panel/server.py) 中通过只读 SQLite 增量查询 `conversations/<conv_id>.db` 的 `gen_metadata` 表（解码二进制头部 packed varints `step_index` 与尾部 `last_step_index`、`model_enum` 及真实后端模型 ID 字符串），精准建立每一步 `step_index -> (canonical_model, invoked_model_id, model_enum)` 映射，并按文件 `mtime + size + last_idx` 增量缓存。
  - **新增映射规则**：在 `server.py` 的 `_MODEL_MATCH_RULES` 与 [`src/AntigravityMonitor.ps1`](file:///e:/Antigravity/Gemini-Hakimi-Widget/src/AntigravityMonitor.ps1) 的 `MapRawModelKey` 中加入：
    - `MODEL_PLACEHOLDER_M669` / `gemini-flash-worker-agy` -> `gemini-4-hydrogen`
    - `MODEL_PLACEHOLDER_M668` / `gemini-pro-orchestrator-g1-pro` -> `gemini-4-argon`
    - `MODEL_PLACEHOLDER_M322` / `gemini-3.8-flash-tiered` -> `gemini-3.8-flash`
  - **逐 Step 独立计费与额度池归属**：`last_turn`、`recent_turns`、`session` 累计与 `today` 累计均按各自 `step_index` 实际调用的模型费率逐条结算未舍入 USD 后汇总；7 天/5 小时本地估算 `pool_buckets` 同步按每条 step 自身模型池分别入账。
  - **前端展示透传**（[`sidecars/hakimi_panel/ui.html`](file:///e:/Antigravity/Gemini-Hakimi-Widget/sidecars/hakimi_panel/ui.html)）：在 **最新一轮 (Last Turn)** 标题栏与 **最近轮次明细 (Turn Ledger)** 每行中显示每轮真实模型徽标（悬停可查看完整 `invoked_model_id`）。

---

### 15. 新增 Gemini 4 Neon 与 Orchestrator (Neon) 支持 (v3.3)
- **新增模型与精确费率配置**：
  - 在 [`src/Pricing.json`](file:///e:/Antigravity/Gemini-Hakimi-Widget/src/Pricing.json) 与 [`sidecars/hakimi_panel/server.py`](file:///e:/Antigravity/Gemini-Hakimi-Widget/sidecars/hakimi_panel/server.py) 默认费率表首项接入 **`Gemini 4 Neon`** (`gemini-4-neon`)：未命中输入 `$3.00 / 1M tokens`、缓存命中输入 `$0.15 / 1M tokens`（95% 折扣）、输出 `$15.00 / 1M tokens`。
- **真实占位符与调用 ID 映射（优先级防冲突）**：
  - 通过在线 `language_server` `GetUserStatus` 与 `gen_metadata` 验证确认：`Gemini 4 Neon (High/Medium/Low/XHigh)` 对应 `MODEL_PLACEHOLDER_M532 ~ M535`，`Orchestrator (Neon)` 对应 `MODEL_PLACEHOLDER_M537` 及后端实际调用模型 ID `gemini-pro-orchestrator-neon`。
  - 在 [`sidecars/hakimi_panel/server.py`](file:///e:/Antigravity/Gemini-Hakimi-Widget/sidecars/hakimi_panel/server.py) `_MODEL_MATCH_RULES` 与 [`src/AntigravityMonitor.ps1`](file:///e:/Antigravity/Gemini-Hakimi-Widget/src/AntigravityMonitor.ps1) `MapRawModelKey` 中，将 `gemini-4-neon`（含 `M532~M535`、`M537`、`gemini-pro-orchestrator-neon`）置顶于 `gemini-4-argon` 的通用 `orchestrator` 规则之前，避免 `Orchestrator (Neon)` 被误判为 Argon，同时保持 `M668 / gemini-pro-orchestrator-g1-pro` 准确归入 `gemini-4-argon`。
- **实时共享额度池同步 (`Neon/H/F 共享池`)**：
  - 实测 `Gemini 4 Neon`、`Gemini 4 Hydrogen` 与 `Gemini 3.8 Flash` 在反重力后台共享同一 `5h 周期池`，已在 [`src/Pricing.json`](file:///e:/Antigravity/Gemini-Hakimi-Widget/src/Pricing.json)、[`server.py`](file:///e:/Antigravity/Gemini-Hakimi-Widget/sidecars/hakimi_panel/server.py) (`_SHARED_POOL_PARTNERS`、`featured_models`、`companion_target`) 与 [`src/AntigravityMonitor.ps1`](file:///e:/Antigravity/Gemini-Hakimi-Widget/src/AntigravityMonitor.ps1) (`$realModels`、`$compKey`) 中同步扩展为 7 模型列表，池标签更新为 `Neon/H/F 共享池` / `Neon/H/F`。
- **多端 UI 与下拉菜单动态刷新**：
  - [`sidecars/hakimi_panel/ui.html`](file:///e:/Antigravity/Gemini-Hakimi-Widget/sidecars/hakimi_panel/ui.html) 的 `#modelSelect` 由仅首轮填充改为当后端模型数量变更时自动重建下拉列表，并同 [`src/HakimiWidget.ps1`](file:///e:/Antigravity/Gemini-Hakimi-Widget/src/HakimiWidget.ps1) 补充 `neon` 配色徽标。

---

### 16. 桌宠点击卡顿与 Antigravity 2.34.0 Sidecar 超时连锁阻塞彻底根治 (v3.3.1)
- **核心根因定位**：
  1. **Antigravity 2.34.0 `language_server.exe` 移除 CLI `--csrf_token` 导致 Sidecar 每次轮询阻塞 `1.6s–2.6s`**：
     - 新版 `language_server.exe` 改用 `--host_bridge_url` 与标准输入鉴权，不再于命令行暴露 `--csrf_token`；而 [`sidecars/hakimi_panel/server.py`](file:///e:/Antigravity/Gemini-Hakimi-Widget/sidecars/hakimi_panel/server.py) 中 `_LS_CACHE` 仅在 `quotas` 非空时命中缓存，且旧 `config/ls_bridge.json` 指向已退出的陈旧端口/PID，导致每次 `/api/stats` 请求均耗时 `1.6s+`（反复 HTTPS+HTTP 端口超时并拉起 `powershell.exe` 探测），超出 [`src/AntigravityMonitor.ps1`](file:///e:/Antigravity/Gemini-Hakimi-Widget/src/AntigravityMonitor.ps1) `1500ms` HTTP 超时限制。
  2. **桌宠 WPF UI 线程同步轮询网络与 `42.77 MB` 日志全量重扫（单次冻结 `~6 秒`）**：
     - [`src/HakimiWidget.ps1`](file:///e:/Antigravity/Gemini-Hakimi-Widget/src/HakimiWidget.ps1) 原在 UI 线程 `$pollTimer` 中直接调用 `$Monitor.PollUpdates()`：一旦 Sidecar 超时失败，随即在 UI 线程同步回退执行 `ScanAllWindows()`，逐行 `Get-Content` + `ConvertFrom-Json` 解析近 7 天共 `42.77 MB`（41 份）`transcript.jsonl`，同时在 [`src/AntigravityMonitor.ps1`](file:///e:/Antigravity/Gemini-Hakimi-Widget/src/AntigravityMonitor.ps1) 内再度触发 `2s+` 死端口扫描，导致主线程周期性冻结与点击响应严重卡顿。
  3. **桌面分层窗口点击重绘与位图重采样开销**：
     - 原点击摸头通过替换 `CharacterImg.Source`（`610x610` `HighQuality` 缩放）并动态创建未冻结的 `DoubleAnimation` 触发 WPF 分层透明窗口重排与高阶重采样，外加 `server.py` 的 `has_antigravity_window()` 先对所有桌面窗口调用 `OpenProcess` 再筛选类名造成高句柄占用。
- **修复与架构升级**：
  - **Sidecar 极速非阻塞化（[`sidecars/hakimi_panel/server.py`](file:///e:/Antigravity/Gemini-Hakimi-Widget/sidecars/hakimi_panel/server.py)）**：
    - 优先读取 Antigravity 官方注入的 Sidecar 环境变量 `ANTIGRAVITY_LS_ADDRESS` 与 `ANTIGRAVITY_CSRF_TOKEN`。
    - 引入 `80ms` 本地回环 TCP 预检（`_is_loopback_port_open`）、陈旧 PID 过滤、`15s–60s` 失败指数退避缓存及后台线程刷新，实测 `/api/stats` 响应由超时 `>3000ms` 降至 **1ms（缓存命中）/ 91ms（首次请求）**。
    - `has_antigravity_window()` 改为先过滤 `Chrome_WidgetWin_1` 类名/标题/尺寸再调用 `_is_antigravity_process` 并用 `try...finally` 保证 `CloseDesktop`，同时为 `HakimiHTTPServer` 启用 `daemon_threads = True`。
  - **UI 线程与数据轮询彻底解耦（[`src/HakimiWidget.ps1`](file:///e:/Antigravity/Gemini-Hakimi-Widget/src/HakimiWidget.ps1) & [`src/AntigravityMonitor.ps1`](file:///e:/Antigravity/Gemini-Hakimi-Widget/src/AntigravityMonitor.ps1)）**：
    - 将 `$Monitor.PollUpdates()` 与 `POST /api/config` 模型切换全部迁入独立 MTA 后台 `Runspace`（通过线程安全 `$script:BgSync` 原子快照通知 UI）；WPF UI 线程仅每 `250ms` 比对版本号做 `0ms I/O` 刷新，点击、拖拽与摸头弹跳永不被网络或磁盘 I/O 阻塞。
    - 为 `AntigravityMonitor` 增加 `TestLoopbackPort` (`80ms`)、失败退避及按文件 `Length + LastWriteTimeUtc` 缓存的 `StreamReader` + 正则步级提取（`ScanAllWindows` 从 `5286ms` 降至 `513ms`）。
  - **零布局重排点击动效（[`src/WidgetWindow.xaml`](file:///e:/Antigravity/Gemini-Hakimi-Widget/src/WidgetWindow.xaml) & [`src/HakimiWidget.ps1`](file:///e:/Antigravity/Gemini-Hakimi-Widget/src/HakimiWidget.ps1)）**：
    - 位图解码缩放为 `DecodePixelWidth = 312` + `BitmapScalingMode="Linear"`，叠加独立 `CharacterBlushImg` 图层以 `Opacity` 切换脸红状态，预冻结所有缓动与 Q 弹关键帧动画对象，并为阴影添加 `RenderingBias="Performance"`。

---

### 17. Gemini 全家桶额度池合并、4 Carbon 全量开放与新 Orchestrator 映射升级 (v3.4)
- **实时 `GetUserStatus` 验证结论**：
  - 经实时查询 `language_server` `GetUserStatus` 与实际扣费验证，**Gemini 家族全部 5 个模型已正式合并为同一 `5h` 共享配额池 (`Gemini 共享池`)**：`Gemini 4 Neon`、`Gemini 4 Carbon`、`Gemini 4 Hydrogen`、`Gemini 4 Argon`（原多日独立池已并入 5h 池，并标记 11 月 30 日下线）与 `Gemini 3.8 Flash` 同涨同落（实测使用 Carbon 后 5 者同步降至 `83%`，重置时间一致）。
  - **`Gemini 4 Carbon` 已向 Pro 订阅开放**：取消了硬编码 `disabled = True` 与“需 Ultra”锁定，新增识别 `MODEL_PLACEHOLDER_M427` (High) / `M437` (Medium) / `M438` (Low) 与 `Orchestrator (Carbon)` (`MODEL_PLACEHOLDER_M667` / `gemini-pro-orchestrator`)。
  - **Claude 家族独立**：`Claude Opus 5.5` 与 `Claude Sonnet 5.5` 保持在独立 `Claude 独立池`（5h 周期与 Gemini 池各自独立计数与重置）。
- **核心改动**：
  - **双池统一模型配置（[`src/Pricing.json`](file:///e:/Antigravity/03_哈基米记账插件_2a7e3170/Gemini-Hakimi-Widget/src/Pricing.json)、[`sidecars/hakimi_panel/server.py`](file:///e:/Antigravity/03_哈基米记账插件_2a7e3170/Gemini-Hakimi-Widget/sidecars/hakimi_panel/server.py)、[`src/AntigravityMonitor.ps1`](file:///e:/Antigravity/03_哈基米记账插件_2a7e3170/Gemini-Hakimi-Widget/src/AntigravityMonitor.ps1)）**：
    - 全部 5 个 Gemini 模型统一归入 `quota_pool: "gemini"`（`Gemini 共享池`），并将 `_SHARED_POOL_PARTNERS` 与 `$pair` 同步覆盖全部 Gemini 兄弟模型；`featured_models` / `$realModels` 将 `gemini-4-carbon` 提升至前排正常展示。
    - 重排 `_MODEL_MATCH_RULES` 与 `MapRawModelKey` 优先级：`gemini-4-neon`（`M537` / `gemini-pro-orchestrator-neon`）与 `gemini-4-argon`（`M681` / `gemini-pro-orchestrator-argon` / `M668` / `gemini-pro-orchestrator-g1-pro`）优先匹配，随后将通用 `gemini-pro-orchestrator` / `M667` / `M427` / `M437` / `M438` 准确映射至 `gemini-4-carbon`。
  - **面板与桌宠双池对照 UI（[`sidecars/hakimi_panel/ui.html`](file:///e:/Antigravity/03_哈基米记账插件_2a7e3170/Gemini-Hakimi-Widget/sidecars/hakimi_panel/ui.html)、[`src/WidgetWindow.xaml`](file:///e:/Antigravity/03_哈基米记账插件_2a7e3170/Gemini-Hakimi-Widget/src/WidgetWindow.xaml)、[`src/HakimiWidget.ps1`](file:///e:/Antigravity/03_哈基米记账插件_2a7e3170/Gemini-Hakimi-Widget/src/HakimiWidget.ps1)）**：
    - 桌宠头顶气泡双行额度对比升级为 **`Gemini 池` vs `Claude 池`**（调整左侧标签列宽至 `62px`、进度条宽度 `108px` 防裁切，并在 `server.py` 与 `AntigravityMonitor.ps1` 同步输出 `row_label` / `short_label`）。
    - Sidecar 卡片标题更新为 `Gemini 共享池 & Claude 独立池`，新增 `gemini` 翡翠绿胶囊样式。

---

### 18. 总额度 vs 5H 额度实时双窗同步与一键切换，桌宠气泡改为「上 5H / 下总额度」(v3.5)
- **官方 `RetrieveUserQuotaSummary` RPC 双窗实测**：
  - 经验证 Antigravity `language_server` 同时提供 `RetrieveUserQuotaSummary` 接口，为 **Gemini Models**（`gemini-5h` / `gemini-weekly`）与 **Claude and GPT models**（`3p-5h` / `3p-weekly`）分别返回官方真实的 **5 小时限额 (`5h`)** 与 **每周总额度 (`weekly`)** 剩余百分比与重置时间。
- **核心改动**：
  - **Sidecar & 监控引擎双窗采集（[`sidecars/hakimi_panel/server.py`](file:///e:/Antigravity/03_哈基米记账插件_2a7e3170/Gemini-Hakimi-Widget/sidecars/hakimi_panel/server.py)、[`src/AntigravityMonitor.ps1`](file:///e:/Antigravity/03_哈基米记账插件_2a7e3170/Gemini-Hakimi-Widget/src/AntigravityMonitor.ps1)）**：
    - 新增 `_call_ls_rpc` / `CallLanguageServerRpc` 与 `_parse_quota_summary_groups` / `ParseQuotaSummaryGroups`，在拉取 `GetUserStatus` 后联动查询 `RetrieveUserQuotaSummary`，同时填充每个模型的 `five_hour_*` 与 `weekly_*` 实时官方数据。
    - 新增持久化配置项 `quota_view_mode`（`"5h"` / `"weekly"`），通过 `POST /api/config` 与 `GET /api/stats` 在内置面板与桌面宠物之间实时双向同步。
  - **Sidecar 面板与桌宠详情窗切换开关（[`sidecars/hakimi_panel/ui.html`](file:///e:/Antigravity/03_哈基米记账插件_2a7e3170/Gemini-Hakimi-Widget/sidecars/hakimi_panel/ui.html)、[`src/HakimiWidget.ps1`](file:///e:/Antigravity/03_哈基米记账插件_2a7e3170/Gemini-Hakimi-Widget/src/HakimiWidget.ps1)）**：
    - 在内置面板模型池卡片顶部新增 `⏱️ 5H 额度 | 📊 总额度` 分段切换按钮，并在每张模型卡片同时透传主进度条与另一周期的对比徽标（`总额 xx%` / `5H xx%`）。
    - 在桌面宠物的自适应详情弹窗（`$detailWindow`）顶部与右键菜单同步加入 `5H额度 | 总额度` 切换按钮与菜单项。
  - **桌宠气泡改版：上面 5H 额度，下面 总额度（[`src/WidgetWindow.xaml`](file:///e:/Antigravity/03_哈基米记账插件_2a7e3170/Gemini-Hakimi-Widget/src/WidgetWindow.xaml)、[`src/HakimiWidget.ps1`](file:///e:/Antigravity/03_哈基米记账插件_2a7e3170/Gemini-Hakimi-Widget/src/HakimiWidget.ps1)）**：
    - 气泡标题动态显示当前所选模型所属配额池（`Gemini 共享池` / `Claude 独立池` + 模型胶囊），第一行固定展示当前池 **`5H 额度`**（绿色进度条 + 5h 重置倒计时），第二行固定展示当前池 **`总额度`**（蓝色进度条 + 周额度重置时间）。

---

### 19. New API 风格全量 Token 总计价看板、自定义时间线与 CSV 导出 (v3.6.0)
- **核心能力**：
  - **增量 SQLite 历史账本引擎（[`sidecars/hakimi_panel/server.py`](file:///C:/Users/atri/.gemini/config/plugins/gemini-hakimi-widget/sidecars/hakimi_panel/server.py)）**：
    - 新增 `config/ledger_cache.db`（WAL 模式），按 `(conv_id, mtime, size)` 增量同步全量 `transcript.jsonl` 历史会话，不删除已归档旧记录，永久留存总计价账本；若 `Pricing.json` 模型单价变更则自动重算历史费用。
    - 解析 `transcript.jsonl` 时优先提取每轮记录自带的 `model` 字段（`raw_model`），再回退至 `conversations/<conv_id>.db` 步级模型映射与默认模型。
    - 新增 `GET /api/timeline`（支持 `range=24h|today|7d|30d|all|custom`、`start` / `end` 自定义起止时间与起止倒置自动纠偏、`granularity=auto|hour|day|week`、`model=all|<model_id>`、`refresh=1`），毫秒级返回全量总计 `all_time`、区间汇总 `summary`、连续零填充时间桶 `buckets` 与模型排行 `models_breakdown`。
    - 新增 `GET /api/export.csv` 与 `POST /api/export-csv`，支持包括 `custom` 在内的任意筛选区间导出带 UTF-8 BOM 的 Excel 兼容账单 CSV，并自动落盘至用户 `Downloads` 目录。
  - **顶部 Tab 切换与 New API 风格数据看板（[`sidecars/hakimi_panel/ui.html`](file:///C:/Users/atri/.gemini/config/plugins/gemini-hakimi-widget/sidecars/hakimi_panel/ui.html)）**：
    - 顶部新增 `⚡ 实时监控` / `📊 统计看板` 分段切换 Tab，保持原有实时面板与 1.5s 轮询零干扰。
    - 统计看板内建 **All-Time 历史总计横幅**、**时间跨度（24H/今日/7天/30天/全部/自定义日期时间选择器 + 聚合粒度切换）+ 模型筛选 + Token/计价指标切换 + CSV 导出栏**、**区间 4 格 KPI 卡片**、**纯原生 SVG 多模型堆叠柱状图（含自适应坐标与悬浮明细 Tooltip）**及**模型消费分布排行**。
  - **版本与仓库规范化（[`plugin.json`](file:///C:/Users/atri/.gemini/config/plugins/gemini-hakimi-widget/plugin.json)、[`README.md`](file:///C:/Users/atri/.gemini/config/plugins/gemini-hakimi-widget/README.md)）**：
    - 升级插件版本至 `3.6.0`，更新 `README.md` 版本徽章并在 `.gitignore` 中忽略 `ledger_cache.db` 与导出目录。

---

### 20. 桌宠后台轮询跨 Runspace 死锁与小气泡额度卡显示修复 (v3.6.1)
- **根因定位**：
  - **Windows PowerShell 5.1 类方法 Runspace 亲和性死锁**：[`src/HakimiWidget.ps1`](file:///C:/Users/atri/.gemini/config/plugins/gemini-hakimi-widget/src/HakimiWidget.ps1) 原在 UI 主线程（`Runspace 1` STA）定义并实例化 `[AntigravityMonitor]`，随后将其传入后台 MTA `Runspace 2`（`$script:BgPowerShell`）并在循环中调用 `$mon.PollUpdates()` / `$mon.SetModel()`。由于 PowerShell 5.1 类方法绑定创建时的 `Runspace 1` 会话状态，第 2 轮轮询进入 `PollUpdates()` 时（此时主线程正阻塞在 `[void]$app.Run()` 消息循环中）发生跨 Runspace 锁死，导致后台自动刷新永久停滞、UI 定时器卡死、且单次摸头后气泡无法自动切回额度卡片。
  - **气泡显隐状态未复位视图层**：`Set-BubbleVisible($true)` 仅修改 `$Bubble.Opacity`，未将 `$QuoteViewGrid` 切回 `$QuotaViewGrid`。
  - **短连接读超时保护缺失**：[`src/AntigravityMonitor.ps1`](file:///C:/Users/atri/.gemini/config/plugins/gemini-hakimi-widget/src/AntigravityMonitor.ps1) 的 `SyncFromSidecar()` 与 `HakimiWidget.ps1` 的配置/退出请求未显式设置 `ReadWriteTimeout` 与 `KeepAlive = $false`。
- **修复措施**：
  - 将 `AntigravityMonitor.ps1` 的加载与 `[AntigravityMonitor]::new(...)` 实例化彻底迁入后台 MTA `Runspace 2` 内部（`-CheckOnly` 模式仍保留同步校验），UI 主线程仅通过 `Read-PricingModelsMap` 与 `New-DefaultUiSnapshot` 完成瞬时首屏渲染并消费纯哈希快照 `$script:BgSync.Snapshot`，彻底消除跨 Runspace 类亲和性死锁。
  - 在 `Set-BubbleVisible($true)` 中强制复位 `$QuoteViewGrid.Opacity = 0`、`$QuotaViewGrid.Opacity = 1` 与 `$state.QuoteRevertTime`，保证打开气泡时必定展示实时额度卡片。
  - 为 `SyncFromSidecar()`、`Send-SidecarConfigPatch` 与退出请求补充 `KeepAlive = $false` 与 `ReadWriteTimeout` 超时限制。

---

### 21. 新增 Gemini Helium（氦基米），移除 Gemini 4 Argon 与 Gemini 3.8 Flash (v3.7.0)
- **实时 `GetUserStatus` / `RetrieveUserQuotaSummary` / `gen_metadata` 验证**：
  - **新增 `Gemini Helium` (`gemini-helium`)**：`MODEL_PLACEHOLDER_M556` (High) / `M557` (Medium) / `M558` (Low) / `M559` (XHigh)，后端实际调用 ID `gemini-4-helium`，并入 `Gemini 共享池`（`gemini`）；官方 API 单价为输入 `$1.50 / 1M`、缓存命中 `$0.075 / 1M`（95% 折扣）、输出 `$7.50 / 1M`，上下文窗口 `1M`。
  - **Orchestrator 更新**：`Orchestrator (Neon)` (`M537`) 与 `Orchestrator (Carbon)` (`M667`) 已自动改为将常规步骤 offload 至 **Helium**。
  - **下线移除**：`Gemini 4 Argon`（含 `Orchestrator (Argon)`）与 `Gemini 3.8 Flash` 已从 Antigravity `GetUserStatus` 移除，同步从活跃模型池、费率配置与下拉列表中清理（仅在 `MODEL_COLOR_MAP` / `MODEL_FALLBACK_COLORS` 保留历史归档色值供统计看板兼容旧记录）。
- **核心改动**：
  - 更新 [`src/Pricing.json`](file:///e:/Antigravity/03_哈基米记账插件_2a7e3170/Gemini-Hakimi-Widget/src/Pricing.json)：新增 `gemini-helium` 并设为 `default_model`，将 `gemini-4-hydrogen` 标记为 `LEGACY`（Helium 前身），移除 `gemini-4-argon` 与 `gemini-3.8-flash`（现为 6 个活跃模型）。
  - 更新 [`sidecars/hakimi_panel/server.py`](file:///e:/Antigravity/03_哈基米记账插件_2a7e3170/Gemini-Hakimi-Widget/sidecars/hakimi_panel/server.py) 与 [`src/AntigravityMonitor.ps1`](file:///e:/Antigravity/03_哈基米记账插件_2a7e3170/Gemini-Hakimi-Widget/src/AntigravityMonitor.ps1)：同步 `_MODEL_MATCH_RULES` / `MapRawModelKey`、`_SHARED_POOL_PARTNERS`、`featured_models` / `$realModels` 与默认模型回退。
  - 更新 [`sidecars/hakimi_panel/ui.html`](file:///e:/Antigravity/03_哈基米记账插件_2a7e3170/Gemini-Hakimi-Widget/sidecars/hakimi_panel/ui.html)、[`src/HakimiWidget.ps1`](file:///e:/Antigravity/03_哈基米记账插件_2a7e3170/Gemini-Hakimi-Widget/src/HakimiWidget.ps1) 与 [`src/WidgetWindow.xaml`](file:///e:/Antigravity/03_哈基米记账插件_2a7e3170/Gemini-Hakimi-Widget/src/WidgetWindow.xaml)：补充 `gemini-helium` 配色（`#38bdf8`）、更新默认徽标为 `Helium`。






