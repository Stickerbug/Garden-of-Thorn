# S2｜对手手牌原貌与节点变更门禁

固定旧版 `0e233ac09f5f1802488981a897b0900b59b7fc7d` 经 `renderGame` 调用 `renderOppHand`，同步清预览后重建手牌。Classic 可见瓦片走独立路径；隐藏 minimal 容器的变化单独记录。历史节点复用在验收后撤回，运行时无试验开关。 [原貌门禁](ui-baseline.md)

## 复跑

在 `GTN-next` 用装有 Playwright、Jinja2、Pillow 的隔离 Python 和本机 Edge，先跑冻结 A/A，再跑常规候选 A/B。

```bash
python -B tests/compat/render-hand/probe.py --aa --run opp-hand-aa
python -B tests/compat/render-hand/probe.py --run opp-hand-off
```

可用 `--edge` 指定本机可执行文件，`--samples 0` 仅跳过计时。由同父目录干净的 `GTN-audit-source` 提供固定原版模板和静态文件。每臂新建浏览器上下文，交替顺序，使用各自精确回环源，只走合成同源 GET/HEAD。拒绝代理拦 HTTP 和 HTTPS、禁止 WebSocket 和 Service Worker。裁剪图及 `report.json` 写入忽略的 `tests/compat/render-hand/.runs/<run>/`，每轮使用新名字。 [runner](../../tests/compat/render-hand/probe.py) · [浏览器探针](../../tests/compat/render-hand/probe-browser.js)

## 验收边界

- **结构与输入。** 比较 1280×900/DPR1 鼠标 minimal 和 classic、390×844/DPR2 粗指针 minimal、强制缺失 `1cqi` 的桌面 minimal。核对实际活动区域可见、牌序、牌背 URL、ARIA、布局盒和预览。合成场景覆盖仅血量、增数、同数换局或席、皮肤/关闭皮肤、三层盲视、半公开与完整公开、视角切换与回落、2v2 双对手和两种观战界面。对真实 hover 与窄屏长按检查预览及其同步清除。强制旧布局只比较初始和仅血量两幕；真实老设备及观战授权另验。
- **像素。** 同中文浅色主题和随机种子，等字体、图片解码、CSS 过渡和后续帧。对活动手牌和桌面预览的共同矩形留 2 CSS px，按设备像素逐 RGB 核对，不设掩码或容差。窄屏长按的短暂覆盖只比较结构和清除。排查先看 `comparison.structure` 和 `comparison.pixels`；整屏 HUD 与动画中间态另验。
- **节点。** 在同步调用前后记录 `childList` 条数、增删数及保留直子，覆盖两个旧容器和可监测的 classic 瓦片。创建 classic 容器前无观察值，记 `null`。计时单独两次预热后每臂 12 个合成血量样本，统计同步调用与后续两帧回调；真实上屏、FPS、INP、并发和尾时延另验。

## 历史实测

Windows 11、Edge 158.0.4370.45、Python 3.12.0、Playwright 1.65.2、Jinja2 3.1.6、Pillow 13.0.0。冻结 `opp-hand-aa-hover-legacy` 退出 0，宽 minimal 21/21、窄 minimal 19/19、宽 classic 20/20，共 60 对精确像素。另计两幕强制旧布局，共 63 对 DOM/几何及输入一致，节点记录全等。冻结端 `#opp-hand` 仅血量更新时为 6 条 child-list、+5 / −5 / 保留 0；宽 minimal hover 实测 `matrix(1, 0, 0, 1, 0, -3)` 且有阴影，预览清除为真→假。

| A/A 配置 | 同步 P50（范围）旧 / 对照，ms | 两帧 P50 旧 / 对照，ms |
|---|---:|---:|
| 宽 minimal | 6.55 (5.6–11.7) / 5.75 (5.3–7.8) | 33.35 / 33.20 |
| 窄 minimal | 5.55 (4.7–8.4) / 5.00 (4.5–6.7) | 33.00 / 33.15 |
| 宽 classic | 7.85 (7.3–9.1) / 8.30 (7.3–10.7) | 33.25 / 33.50 |

撤回前试验的门卫 blob 为 `209e81b49b0fa50071cec5cb142b86ac53327e93`，两臂以同一冻结 HEAD 对照，候选另含本地变更。原始报告在各轮 `report.json`，对应目录名如下。

| 本地运行目录 | 状态 | 结构/输入 | 精确裁剪场景 | 节点合同 |
|---|---|---:|---:|---|
| `opp-hand-candidate-off` | 退出 1 | 63/63 | 59/60 | 全同原版 |
| `opp-hand-candidate-off-repeat` | 退出 0 | 63/63 | 60/60 | 全同原版 |
| `opp-hand-candidate-on` | 退出 0 | 63/63 | 60/60 | 仅拟议分支保留节点 |

Off 首次宽 classic 的 `two-seat-health/classic2` 有 399 个像素不同，最大通道差 3；布局盒、牌序、DOM 和节点记录相同。重复未再观测，保留原失败及零容差，原因未证实。On 的两个 minimal 仅血量和同数预览清理从 **6 / +5 / −5 / 0** 变为 **0 / +0 / −0 / 5**，仍同步清除预览。真实 hover 和强制旧布局保持 6 / +5 / −5 / 0；宽 classic 可见第一席换瓦片行保持 2 / +1 / −1 / 0。

| A/B 配置 | Off 重跑：同步 P50 旧 / 候选，ms | On：同步 P50（范围）旧 / 候选，ms | On：两帧 P50 旧 / 候选，ms |
|---|---:|---:|---:|
| 宽 minimal | 6.6 / 5.7 | 6.30 (5.6–9.1) / 9.40 (5.8–14.2) | 33.10 / 33.20 |
| 窄 minimal | 4.9 / 6.1 | 4.80 (4.7–10.2) / 7.45 (5.2–10.8) | 33.25 / 33.35 |
| 宽 classic | 10.8 / 16.5 | 16.25 (10.4–19.4) / 12.25 (8.4–18.4) | 33.20 / 33.25 |

此次减少节点后，受试 minimal 的同步 P50 和两帧回调均无改善。`--enable-experiment` 只供将来另行接入且授权的试验，在候选上下文预置 `gtn_exp_stable_opp_hand=1`；移除该本地值并刷新即可撤回。真实低端、窄 classic 与横屏、完整键盘或触屏出牌、真实在线对局、回放和其他皮肤/语言/主题仍需另验。

旧源码定位、完整场景断言与原始报告名见 `git show 6f8fe708a1543fca96740ea4bccdd6a9f65c23be:docs/refactor/opponent-hand-parity.md`。
