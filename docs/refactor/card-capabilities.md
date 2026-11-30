# S2｜卡牌 cqi 与嵌套 flex 能力门禁

目的：在真实卡牌渲染中分别证明 cqi 检测未通过、嵌套 flex 居中检测未通过以及两者同时未通过时的兼容路径。只增加测试与证据，不改运行时检测、CSS、界面、资产或缺省。冻结 oracle 为相邻只读工作树的官方 `0e233ac09f5f1802488981a897b0900b59b7fc7d`，前后校验提交和清洁状态。

## 测试合同

| 输入 | 真实 `containerUnits` | 真实 `flexCenter` | `gtn-card-layout-legacy`／px 尺寸 | `gtn-card-flex-legacy`／绝对定位牌头 |
|---|---|---|---|---|
| 原生 | true | true | 否 | 否 |
| 仅缺 cqi | false | true | 是 | 否 |
| 仅 flex 失准 | true | false | 是 | 是 |
| 同时缺失 | false | false | 是 | 是 |

- [测试注入](<../../tests/compat/card-capabilities/capability-init.js>)保留 native `container-type: inline-size` 查询，只在缺 cqi 组令精确的两参数 `CSS.supports('width', '1cqi')` 返回 false。flex 组只给[真实 offscreen 三列 detector](<../../../GTN-audit-source/static/js/card_compat.js#L82-L114>)的 10px 中央 label 返回原生矩形向右偏 8 CSS px 的副本；正常矩形和返回矩形分别记录。生产代码自己应用 1px 阈值、选根类并安装尺寸观察，测试不设置根类或 `GTNCardCompatibility` 输出。检测后、战场渲染前恢复两个原生方法，复测 cqi 原生查询。任一输入不能单独触发、任一根类／真实观察输出不符，门禁失败。
- 复用 [S0 Jinja/Edge 封网固件](<ui-baseline.md>)：只读回环 GET/HEAD、封闭代理不转发且先验 HTTP/CONNECT canary、禁 Service Worker、拦 HTTP 越界和 WebSocket。每臂独立匿名浏览上下文，不连接真实服务、房间、用户或数据库。新鲜宽 classic（1280×900／DPR 1／fine pointer）和窄 minimal（390×844／DPR 2／coarse touch），中文浅色。窄 classic 是 S0 已知的零布局盒，不能在本夹具作为有效画面。
- 用[原 S0 合成快照适配器](<../../tests/compat/ui/probe-browser.js#L55-L78>)调用实际 `renderGame` 并切到对手回合，消除自己的 End Turn 脉冲这一非测量因素。观察十张有实际盒的朝上手牌、顺序、文本与费用、布局几何、可见性和禁用的回合按钮；同时断言[原尺寸兼容](<../../../GTN-audit-source/static/js/card_compat.js#L173-L194>)的正值内联 px、[原 flex CSS](<../../../GTN-audit-source/static/css/card_compat.css#L60-L103>)的牌头 display 与子项 position，而非仅根类。读取计算样式/几何和完整手牌 DOM，不改画面。
- 先等字号和自然有限过渡，再沿用 S0 静态截图设置（截图期间关闭动画、隐藏插入光标）保存**未经裁剪的全视口设备像素 PNG**。各场景比较同一个能力输入下的 A1 对 A2，对 JSON 结构/几何和逐 RGB 像素均不加容差；八个冻结场景全部通过才实际读取候选页面并做 A1 对 B。比较不同能力行本来就可能有可见差异，不要求现代与兼容互相等图。没有改阈值、参考重录、忽略不稳定区域或性能测量。

## 复跑

在候选工作区根目录，使用已有 Python 3.12、Playwright/Edge、Jinja2 和 Pillow。前一条不启动 Edge；后一条需要独占的本地浏览器验证窗口，重跑须用新目录名：

```bash
python -B tests/compat/card-capabilities/probe.py --check
python -B tests/compat/card-capabilities/probe.py --run card-capabilities-task50-fixture-fixed
```

## 实测

- 离线检查退出 0：Node 在 stub DOM 中执行**冻结 detector 源脚本**，四种输入与恢复检查通过；Python 三项检查覆盖原合成牌文本回退，以及“没触发所选能力”、DOM 不同或单一通道差 1 均被拒绝。stub 不是浏览器布局证据。
- [首轮原始报告](<../../tests/compat/card-capabilities/.runs/card-capabilities-task50/report.json>)（Windows 11 26300／Edge 158.0.4370.45／Python 3.12.0／Playwright 1.65.2）退出 1，**未执行 B**。冻结两遍共 16 个上下文，八组检测输入、根类、真实 px/牌头分支都被触发和观测；八组 A/A 的结构差异皆空，宽 1280×900、窄 780×1687 全视口 RGB 均为 **0 改变像素**。例如[仅 flex 失准](<../../tests/compat/card-capabilities/.runs/card-capabilities-task50/report.json#L12437-L12498>)保留原生 cqi=true，真实探针中心 0→+8px；[窄屏双缺](<../../tests/compat/card-capabilities/.runs/card-capabilities-task50/report.json#L43248-L43301>)为两检测 false 且两根类 true。页内无意外请求/WS 或错误；HTTP／CONNECT canary 各命中两次，Edge 自身 CONNECT 留在拒绝日志未转发。
- 首轮**唯一硬断言失败**是每张牌的 effect 被探针错误预期为夹具的 `desc_cn`。实际上[冻结定位](<../../../GTN-audit-source/static/js/game.js#L4099-L4107>)只读 `effect_text_i18n`／`effect_text`，二者在[合成字典](<../../tests/compat/ui/fixture.py#L24-L29>)不存在，因此用 `name_en`；冻结牌面[实际 effect](<../../tests/compat/card-capabilities/.runs/card-capabilities-task50/report.json#L538-L549>)是 `S0 fixture card`，费用 1／0 与中文名也一致。已改为严格断言这个精确回退，并加离线正负例；首轮报告未覆盖，RGB、DOM 及检测门槛不变。

- 修正夹具预期后，[新跑原始报告](<../../tests/compat/card-capabilities/.runs/card-capabilities-task50-fixture-fixed/report.json>)退出 **0**。八组冻结 A/A **8/8**，均通过后才开始候选 A/B，亦 **8/8**。三臂共 24 个新鲜上下文、每臂每组 10 张卡；所有结构/几何差异为空。16 组比较均是未裁剪全视口严格 RGB：**0 改变像素、最大通道差 0**（[宽 classic 原生](<../../tests/compat/card-capabilities/.runs/card-capabilities-task50-fixture-fixed/report.json#L9243-L9270>)、[窄 minimal 双缺](<../../tests/compat/card-capabilities/.runs/card-capabilities-task50-fixture-fixed/report.json#L73725-L73752>)）。全部上下文无门禁失败、页错误或 WebSocket；HTTP、CONNECT 拒绝 canary 各两次，[运行元数据与拒绝日志](<../../tests/compat/card-capabilities/.runs/card-capabilities-task50-fixture-fixed/report.json#L73756-L73776>)完整保留。只代表当次候选工作树和这两种有效布局；未更改或简化兼容分支。

## 边界与停止条件

这是当前 Edge 中的能力输入模拟。CSS 引擎实际仍支持 cqi，嵌套 flex 对卡牌仍由现代 Edge 布局；不等于旧 WebKit／旧 WebView 的解析、字体栈、盒模型或真实设备结果。仅静止常规对手回合；未测窄 classic、动画中帧、横屏、滚动/旋转、选中与交互、其他模式/语言及真实性能。冻结不稳、无法独立触发或 A/B 有任一差异，保留原路径，不能据此准许简化检测或退役兼容。
