# S2｜对手手牌原貌与节点变更门禁

## 真值和范围

相邻只读 oracle 固定为官方提交 `0e233ac09f5f1802488981a897b0900b59b7fc7d`，以实际 [`renderGame` → `renderOppHand`](<../../../GTN-audit-source/static/js/game.js#L33453-L33467>) 调用为准。[原实现](<../../../GTN-audit-source/static/js/game.js#L33908-L33960>) 每次先清除悬浮预览，再重建对手手牌区域；classic 实际可见的[瓦片行](<../../../GTN-audit-source/static/js/game.js#L14718-L14779>)是独立渲染路径，不能把隐藏的 minimal 区域变化当成 classic 的上屏收益。本测试切片不动应用、模板、CSS、静态资产、业务规则或观战可见性政策。

## 复现

在 `GTN-next` 根目录，用装有 Playwright、Jinja2、Pillow 的现有 Python 和本机 Edge 运行：

```bash
# 冻结 oracle 对冻结 oracle；先跑，确认相同输入的结构、像素、节点观测都一致。
python -B tests/compat/render-hand/probe.py --aa --run opp-hand-aa
# 冻结 oracle 对当前候选工作树；默认关闭试验开关。
python -B tests/compat/render-hand/probe.py --run opp-hand-off
# 仅当独立候选接入试验开关后运行；只给候选上下文预置开关。
python -B tests/compat/render-hand/probe.py --enable-experiment --run opp-hand-on
```

重跑使用新名字；输出在 `tests/compat/render-hand/.runs/<run>/`（本地忽略，不覆盖历史）。可用 `--edge` 指定已安装的本地 Edge，`--samples 0` 跳过独立计时，不跳过兼容或节点门禁。运行器要求 oracle 的目标 HEAD 和模板、静态工作树干净；报告记录两端 HEAD、候选 UI 状态和工具版本。

[运行器](<../../tests/compat/render-hand/probe.py>)和[浏览器探针](<../../tests/compat/render-hand/probe-browser.js>)复用已封闭的 [S0 Jinja 固件](<../../tests/compat/ui/fixture.py>)和 [S0 浏览器比较工具](<../../tests/compat/ui/probe.py>)。原始 Jinja 模板、真实 JS/CSS/字体/跟踪资产从各自精确回环端口读取；拒绝代理只接收、不转发，保留域名 canary 检查 GET/CONNECT 均拒绝。禁 Service Worker、阻断 WebSocket、仅同源 GET/HEAD，断言需要的访客路由发出、无意外请求和页面错误。不导入游戏服务，不用生产账号/数据，不发动作，不打开已登录的 Edge 用户配置。每端每工况全新浏览器上下文，交替执行顺序；截图不跨宿主当黄金像素。

## 三份独立证据

1. **结构与输入**：宽 minimal（1280×900、DPR 1、fine pointer）、窄 minimal（390×844、DPR 2、coarse touch）、宽 classic。另开独立宽 minimal 上下文，只让 `CSS.supports('width', '1cqi')` 返回 false，断言实际兼容检测激活 `GTNCardCompatibility.active` 与根类 `gtn-card-layout-legacy`；仅比较该负对照的初始/仅血量两幕 DOM、几何和节点，不当作旧机实测。比较两席旧容器与 classic 瓦片区（存在时）的完整 DOM、牌序/牌背 URL/ARIA、元素布局盒、可见性/是否在视口及光标、视口和预览结构；固定断言活动布局确实有可见牌。匿名合成快照覆盖普通默认背面、仅血量更新、同局增数、同数默认背面换局、同局同数默认背面换席、实际皮肤读取与同皮肤重复、关闭他人皮肤回落、三层盲视、半公开排序/隐藏标签、完整公开顺序、回到背面、换视角席位/缺席位回落、2v2 双对手、2v2 观战 chip 和 1v1 观战完整牌。真实桌面 hover 或窄屏触摸长按打开半公开牌预览，核对标签仍在预览且公开重绘会同步清除；在固定截图前移开或释放按住的指针，避免新节点再次收到 hover。另用原预览函数打开独立预览，再直接调用原 `renderOppHand` 验证同数默认背面重绘仍清除此副作用。宽 minimal 另用真实鼠标停在默认背面，在收到仅血量快照的同步调用前记录原生 hover 位移/阴影，在移开指针后比较稳定画面，并要求重建。没有从 DOM 快照断言观战授权或发起真实观战。
2. **像素**：中文、浅色、同随机种子；等字体、可见牌图解码、实际短 CSS 过渡自然结束和后续帧，在结束态采集几何及设备像素截图。无头 Edge 加 `--run-all-compositor-stages-before-draw`，避免同代码不同渲染上下文出现的卡边合成差异；不改样式或停用游戏 CSS 动画。用对照端活动手牌（含 classic 瓦片内层）和桌面预览的盒子，各留 2 个 CSS px 边缘、换算至实际可视视口，裁两端同一个矩形，逐 RGB 精确比较；不重采样、不掩码、无容差。原始整屏图保留供排查，整屏 HUD 不在本门禁。窄屏独立的术语长按也会触发弹层：只核对触摸期间实测的预览结构、几何与同步清除，不将这个短暂截图计入比较；其余稳定窄屏场景保留截图。失败查报告的 `comparison.structure` 路径及 `comparison.pixels` 裁剪框、差异像素、边界和叠图。
3. **节点**：每次同步调用周围各自观察两个旧手牌容器与可监测的 classic 瓦片区，记 `childList` 记录数、记录中的节点增/删数、保留的直子节点数；不是整棵 DOM 的创建量，不含离树创建/异步绘制。首次 classic 建容器前无法挂该观察器，报 `null`。与结构/截图分别比较。试验模式仅给候选设置 `gtn_exp_stable_opp_hand=1`，预期符合条件的 minimal `health-only` 和同数预览清理两步保留 5 个直子节点且零 child-list 变化；换局/席位/数量/皮肤/盲视/公开/观战/双对手/悬停、宽 classic 和强制 legacy 仍遵循原变更记录。实验默认为关闭。如门禁失败，不开启；如需撤回本地试用，删除该 localStorage 项后刷新/重开，恢复原路径。是否推进由维护者另审。

计时另记录同一个真实 `renderGame` 同步调用和到后续两帧回调的间隔；三种正常配置各端两次预热后 12 次合成血量快照（只在独立计时阶段，不含前面截图/动画等待；强制 legacy 不计时），记录原始值、P50 与范围，非阈值、不作为通过条件。不做 CPU 限频、不报少样本的尾百分位。两帧回调不是实际上屏，也不据此宣称 FPS、INP 或端到端提升。

## 本地实跑

Windows 11 / 本机 Headless Edge 158.0.4370.45 / Python 3.12.0 / Playwright 1.65.2 / Jinja2 3.1.6 / Pillow 13.0.0。扩展后冻结 [A/A 原始报告](<../../tests/compat/render-hand/.runs/opp-hand-aa-hover-legacy/report.json>) 退出 0：宽 minimal 21/21、窄 minimal 19/19、宽 classic 20/20，合计 **60 对精确像素**；三种正常配置加两幕强制 legacy 共 **63 对 DOM/几何及相应输入**一致。所有手牌节点观测等同。曾有未同步的截图采集版本在同一冻结源码上出现圆角卡边偶发像素差异，先修正采集、跑过 A/A，再比较候选，没有设像素容差。拒绝代理日志中的 Edge 内建外域连接尝试均在回环被拒且不转发；各页无意外请求或页面错误。

冻结端每次仅血量重绘，`#opp-hand`（classic 中隐藏）为 **6 条 child-list 记录、加 5 / 删 5、保留 0**；宽 classic 的可见瓦片 slot 与其它手牌面分别入报告。宽 minimal 实测 hover 时变换为 `matrix(1, 0, 0, 1, 0, -3)`，有阴影；默认预览清理和转完整公开的清理均为真→假。

| A/A 配置 | 同步 P50（范围）旧 / 对照，ms | 两帧 P50 旧 / 对照，ms |
|---|---:|---:|
| 宽 minimal | 6.55 (5.6–11.7) / 5.75 (5.3–7.8) | 33.35 / 33.20 |
| 窄 minimal | 5.55 (4.7–8.4) / 5.00 (4.5–6.7) | 33.00 / 33.15 |
| 宽 classic | 7.85 (7.3–9.1) / 8.30 (7.3–10.7) | 33.25 / 33.50 |

历史候选试验门卫实测 Git blob 为 `209e81b49b0fa50071cec5cb142b86ac53327e93`。A/B 两侧 HEAD 仍为上述冻结提交；候选使用含本地修改的工作树（完整 UI 状态见报告）。各轮新开浏览器上下文，关/开开关独立执行。

| 候选场景 | 状态 | 结构/输入 | 精确裁剪场景 | 节点合同 |
|---|---|---:|---:|---|
| [A/B off 初次](<../../tests/compat/render-hand/.runs/opp-hand-candidate-off/report.json>) | 退出 1 | 63/63 | 59/60 | 全同原版 |
| [A/B off 原样重跑一次](<../../tests/compat/render-hand/.runs/opp-hand-candidate-off-repeat/report.json>) | 退出 0 | 63/63 | 60/60 | 全同原版 |
| [A/B on](<../../tests/compat/render-hand/.runs/opp-hand-candidate-on/report.json>) | 退出 0 | 63/63 | 60/60 | 仅下述拟议分支保留节点 |

Off 初次唯一失败是宽 classic 的 `two-seat-health/classic2`：399 个像素，最大通道差 3，牌序、布局盒、DOM 和节点记录均一致，页面无意外请求。冻结版采集排查中也出现过 classic 第二席边缘的变动；不能保证消除同机无头合成波动。原试次保留、不加容差、不重写预期结果。原样重跑未重现该差异；不把它说成所有重复都通过或已定位为游戏缺陷。

On 的宽/窄 minimal 中，首席 `#opp-hand` 的 `health-only` 与 `preview-cleanup` 从 **6 条 / +5 / −5 / 保留 0** 到 **0 条 / +0 / −0 / 保留 5**，记录顺序为 **child-list 条数 / 增 / 删 / 原直子保留**；后一步仍同步清除已打开的预览。宽 minimal 真实 hover、强制 legacy 的仅血量重绘仍是 **6 / +5 / −5 / 0**。宽 classic 的可见第一席瓦片容器仅血量重绘维持 **2 / +1 / −1 / 0**（替换瓦片行，不是单牌计数）；第二席和所有其它观测都与冻结版一致。

| A/B 配置 | Off 重跑：同步 P50 旧 / 候选，ms | On：同步 P50（范围）旧 / 候选，ms | On：两帧 P50 旧 / 候选，ms |
|---|---:|---:|---:|
| 宽 minimal | 6.6 / 5.7 | 6.30 (5.6–9.1) / 9.40 (5.8–14.2) | 33.10 / 33.20 |
| 窄 minimal | 4.9 / 6.1 | 4.80 (4.7–10.2) / 7.45 (5.2–10.8) | 33.25 / 33.35 |
| 宽 classic | 10.8 / 16.5 | 16.25 (10.4–19.4) / 12.25 (8.4–18.4) | 33.20 / 33.25 |

**结论与回退**：尽管局部复用减少了变更，受试 minimal 的同步 P50 均未下降，后续两帧也没有改善。为避免永久增加能力探测与动画边界，不保留运行时开关或优化分支；集成已验证游戏脚本与冻结版无 diff。上表是撤回**前**的结果，不是当前配置。命令中的 `--enable-experiment` 仅用于未来有候选实现时复测；当前只运行冻结 A/A 和候选常规 A/B。

未测：窄 classic 对手区域/横屏切换、旧端或真实低端设备、动画中间态、触屏出牌、完整键盘路线、真实 WebSocket 与对局/观战/回放、复杂皮肤目录、不同语言/主题及真实帧尾。该狭窄门禁不代替 S2 全面验收。
