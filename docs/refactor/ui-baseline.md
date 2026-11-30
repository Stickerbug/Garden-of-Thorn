# S0｜隔离 UI 基线

以相邻只读 `oracle` 的官方提交 `0e233ac09f5f1802488981a897b0900b59b7fc7d` 对比当前候选工作区。目标是固定这一条可执行的外观与交互哨兵，不是上线验收。方法来自[前端性能审计](<../../../GTN-architecture-audit/03-前端与性能.md>)和[路线图与性能验收](<../../../GTN-architecture-audit/06-路线图与性能验收.md>)：同宿主、浏览器、字体、窗口、主题和输入，分别看结构、截图、耗时，不用耗时通过代替兼容。

## 运行

从隔离仓库 `GTN-next` 根目录运行以下 Bash 命令，无需装包、下载浏览器、启动游戏服务或登录：

```bash
# Jinja/路由隔离的单元检查：用已存在的 audit venv。
../GTN-architecture-audit/scratch/runtime/Scripts/python.exe -B -m unittest discover -s tests/compat/ui -p test_fixture.py -v
# 已装 Playwright、Pillow、Jinja2 的独立 Python（不是打开真实 Edge 用户配置）。
python -B -m unittest discover -s tests/compat/ui -p test_compare.py -v
python -B tests/compat/ui/probe.py --run s0-ui-a --samples 12
python -B tests/compat/ui/probe.py --run s0-ui-b --samples 12
```

以上是本次实跑命令；重跑选新的 `--run` 名称，例如 `s0-ui-c`。运行目录必须不存在；无更新预期值的选项。若 Edge 安装在不同位置，用 `--edge` 指向已安装的本地可执行文件。audit venv 检出 Jinja2 3.1.6，未装 Playwright；实跑浏览器所用独立 Python 3.12.0、Jinja2 3.1.6、Playwright 1.65.2、Pillow 13.0.0、Windows 11 build 26300、Edge 158.0.4370.45。缺少运行时即失败，不计通过。

- [运行器和固定断言](<../../tests/compat/ui/probe.py>)要求 oracle 的 HEAD 等于固定提交且模板/静态工作树干净；候选直接加载工作树，报告记录两个 HEAD 和候选 UI 文件状态。两端共用本机 Edge 安装、同一无头浏览器进程；每个 case/版本都是新无状态上下文，按 case 交替旧先/新先。两轮的候选含另行批准的 `static/js/shared-chat-actions.js` 纯文本防护；本哨兵不执行聊天渲染，不为该防护背书。
- [测试固件](<../../tests/compat/ui/fixture.py>)仅绑定 `127.0.0.1` 随机端口，分别渲染两份原 Jinja 模板，提供允许清单内的本地样式、JS、字体等文件及少量合成 GET 数据。仅使用仓库 UI 路径（oracle 仅 Git 跟踪文件，不跟随链接）。不 import Flask、打开 DB 或加载 Mod；没有账户 cookie、凭据、余额、记录或实际对局。未定义本地请求失败，不代理到真实后端。
- 浏览器上下文禁 Service Worker、拦截 WebSocket，HTTP 只放行该 case 精确回环源的 GET/HEAD。浏览器代理只绕过两处固定固件端口，代理本身不转发；禁用 QUIC、后台联网和非代理 UDP，DNS 规则屏蔽外部主机。每轮先用保留的 `.invalid` 主机检测代理确实看到 HTTP GET 和 HTTPS CONNECT 且拒绝，浏览器自身的背景域名 CONNECT 同样只进拒绝日志。临时驱动与 Edge profile 位于本次运行目录内，不连接用户浏览器。

## 三种证据

**结构与输入**：中文浅色简式访客首页；classic 是干净存储默认，minimal 预置已明确选择。宽屏 1280×900 / DPR 1 / fine pointer（8 核、8 GB 的 motion 策略提示，实际 full）；窄屏 390×844 / DPR 2 / coarse touch（2 核、2 GB 提示，实际 low）。同字体文件和本机回退渲染，宽屏和窄屏布局分别记录有效 viewport。

- 首页检查标题、游客提示、昵称 label、多人与故事/训练/休闲入口，以及设置可见。宽屏从昵称字段按 Tab 到“多人游戏”，核对 `:focus-visible`；在已聚焦设置按钮按 Enter 打开设置。窄屏用触屏 tap 打开设置，观察显示的布局选择值。起始焦点由探针定位；不测试完整 Tab 路线、实际按键进房或切换偏好后的持久化。
- [浏览器探针](<../../tests/compat/ui/probe-browser.js>)调用原 `renderGame`，以同一合成 1v1 action、双方各一名玩家、己方十张固定实例 ID 手牌进入战场；验证 classic/minimal 对应容器的互斥可见性、双方名称、入口、牌序/名称/布局盒，以及由我方切到对方回合时结束回合按钮禁用。设置面板在进入战场前经原 `closeSettings()` 复位，不运行会尝试保存 Mod 设置的关闭点击处理器。没有发出真实出牌或结束回合命令。
- **继承限制**：窄屏禁用横屏画布（`gtn_landscape_mode=0`）。此固件下旧、新首页 Chromium 都将布局视口放宽到 557×1206，视觉缩放约 0.70018，保留这一现象。窄屏 classic 两端均挂载十张牌，但十张都没有正尺寸布局盒；旧版诊断中首张牌是 0×0，手牌容器宽 66px。这一工况下固定断言检测“已挂载”与“有布局盒”的差异，**不算窄屏 classic 手牌可用**；宽屏 classic 及两种尺寸的 minimal 均有十个手牌布局盒。保留原貌，不在 S0 改布局。

**像素**：等待 boot 遮罩退出、`document.fonts.ready` 和两帧；相同主题/语言/随机种子，截图禁用 CSS/Web Animations、隐藏文本光标，使用软件渲染和彩色 sRGB。首页、己方回合战场每场景各一区域（整个视口），同 case 旧/新逐 RGB 像素比较：无容差、掩码或自动重录。宽屏 PNG 1280×900，窄屏 Edge PNG 实测 780×1687。只断言稳定截图，不断言动画中的画面或时长。

**计时**：每场景/每版本冷上下文首页记录应用可见耗时、FCP、DOMContentLoaded；每个战场预热两次，随后 12 次合成血量快照更新。记录 `renderGame` 同步调用时间、从同一起点到后续两个 rAF 回调的耗时、同步 child-list 新增/移除节点数（非整棵子树计数）。计时不作为本门禁，两个 rAF **不是**真实上屏、FPS 或 INP。没有 CPU/网络限速，软件渲染环境与审计原有低端组合压测不可直接比；样本少、不报尾百分位或收益结论。

## 实跑结果与失败定位

见 [A 轮原始报告](<../../tests/compat/ui/.runs/s0-ui-a/report.json>)、[B 轮原始报告](<../../tests/compat/ui/.runs/s0-ui-b/report.json>)（本地忽略文件，随上述命令重新生成）。两轮各 4 个 case / 8 对截图全部通过，结构差异数均 0、像素差异均 0；同一场景的旧版 PNG 跨两轮逐文件 SHA-256 也全部一致。每轮各 2 次宽屏键盘和 2 次窄屏触屏差分通过。两组单元检查各 2/2 通过；合成 RGB 单一通道差 1 的负例会返回一个差异像素和边框/叠图，结构负例返回具体差异路径。浏览器代理 canary 两轮均通过，case 内没有意外本地路由或 WebSocket。

| 战场 | A 轮旧 → 新：同步 P50 / 双 rAF P50（ms） | B 轮旧 → 新：同步 P50 / 双 rAF P50（ms） | 每次节点增/删（P50，旧=新） |
| --- | ---: | ---: | ---: |
| 宽 classic | 25.9/48.1 → 17.1/43.5 | 13.1/33.5 → 13.9/34.5 | +132/−132 |
| 宽 minimal | 19.0/50.5 → 12.6/37.0 | 17.2/48.9 → 16.9/44.8 | +66/−66 |
| 窄 classic | 17.3/33.3 → 25.4/39.1 | 18.7/33.0 → 17.4/33.7 | +132/−132 |
| 窄 minimal | 10.2/33.5 → 12.8/33.6 | 11.7/33.1 → 18.7/48.8 | +66/−66 |

16 个首页样本中，应用可见约 291–896 ms、FCP 144–412 ms；每个端/场景/轮次各 1 个，完整原始值在报告。启动、帧时间均有明显噪声；不能当作重构前后性能提升或退化结论。

- 退出码 1：先查对应 `cases.<profile>-<style>.<side>.failures`、`pageErrors`、`unexpectedRequests`，再查 `comparison.structure` 中的路径和旧/新值。结构失败可与像素一致同时发生。检查 `timingError` 区分缺样；计时差异不导致该兼容检查失败。
- 像素失败：对应 case 目录有 `old-home.png`、`candidate-home.png` 或战场两份截图；若尺寸相同则生成 `diff-home.png` / `diff-battle.png`，并在报告列出差异数、边框和最大通道差；尺寸不同时先查 DPR/viewport/字体和布局。若 old 自身不满足固定断言，先查 oracle、环境和固件；不得以更新预期、忽略新错误或改应用让测试通过。
- 启动/封网失败查 `harnessError`、`denyProxy`（若代理已启动）和运行时信息。不同平台/Edge 版本应先做相同旧版的重复观察，不把截图文件当跨平台黄金像素。

**未测**：真账号、真实多人与 WebSocket/服务器 API、生产、真实数据、存档、Worker/离线、故事/小游戏流程、东方首页或实验壳、暗色/其他语言、滚动/旋转/软键盘、完整键盘可达性、牌拖拽/触屏出招、音效表现、动态动效、最旧端或真实低端实机、带宽/CPU 限速、GPU 上屏和真实性能尾延迟。S2 扩展时先补同输入/同状态的对应基线，不能用这一小矩阵代替其门禁。
