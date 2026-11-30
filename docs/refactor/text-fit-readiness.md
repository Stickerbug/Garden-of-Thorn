# S2｜卡牌文字 fit 分批门禁（不接运行时）

- Oracle：相邻 GTN-audit-source · 0e233ac09f5f1802488981a897b0900b59b7fc7d。候选仅由已封网的 Edge fixture 替换一处脚本响应；磁盘源码、模板和样式不变。
- 候选：AST 精确定位 [原 fitter](../../static/js/game.js#L13825-L13889) 和 [rAF 分发](../../static/js/game.js#L13892-L13903)。只在复刻的原算法里插入 reset / read / write 三个边界：同帧先重置，逐轮先读齐再写齐。原式、布局读值来源和缩小步长不改，皮肤对比度仍在全部 fit 后处理；任何非候选卡打断分批并走原函数。
- 仅冻结 fixture 的宽屏 classic 普通手牌进入候选：[手牌壳](../../static/css/style.css#L18559-L18594) 用 flex-end 和 viewport 宽度、[内卡](../../static/css/style.css#L8191-L8210) 有宽高比；这不是任意真实卡盒独立性的证明。极简手牌是 [flex stretch](../../static/css/style.css#L11338-L11365)，legacy 是 [显式高度](../../static/css/card_compat.css#L1-L8)，外场景、隐藏/分离、预设、皮肤、hover/选中及动效均不打批。
- 证据设计：两次原始 A/A 过门才做 A/B；每次 12 张，中英短长文字、定点预测回填、原 Kreadon 与正常 fallback、真实 viewport resize、预设。严格比较首个 fit 后 rAF/稳态 DOM、文字行矩形、尺寸、computed font/line-height/padding、scroll 与预测区；稳态全视口截图逐 RGB 像素，零容差。

## 实测：拒绝接入

[本地对照报告](../../tests/compat/text-fit/.runs/parity/report.json)（Edge 158.0.4370.45、Playwright 1.65.2、Python 3.12.0；两个 A 均为未改动的 oracle 脚本）：

| 12 张手牌场景 | A/A DOM / 几何 | A/A 全视口六幕 |
| --- | --- | --- |
| 宽屏经典 | 全同 | 6/6 不同，4,409–15,371 像素／幕 |
| 宽屏极简 | 全同 | 6/6 零差 |
| 宽屏经典＋强制旧尺寸 | resize 之后的首帧已不同（第 1 张计算高度 168.812px vs 168.891px） | 6/6 不同，2,166–11,651 像素／幕 |

HTTP/CONNECT 封网 canary 命中；浏览器后台的外域 CONNECT 被本地 deny-only 代理拒绝，未转发，页面无请求/运行错误。A/A 未过，门禁没有运行 B，也未采性能；不能声称经典卡盒的独立性或 flush 收益。保留原运行时和旧尺寸路径。不把截图漂移归因于候选，不裁图、不加容差。若重试，先在同一标尺下建立经典/legacy 的可重复 A/A 再考虑 B。

复核（在 GTN-next 内）：

```bash
py -3.12 -B tests/compat/text-fit/probe.py --check
# 正确性独占窗口内（非计时）：
py -3.12 -B tests/compat/text-fit/probe.py --run parity --only wide-classic --only wide-minimal --only wide-legacy
```
