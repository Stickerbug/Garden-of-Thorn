# S2 首屏：当前链路、回环证据与发布门禁

**结论：保留当前启动顺序。** 只在测试浏览器中试验了官模冷缓存的开局数据提前读；没有修改应用脚本、模板、CSS、依赖锁，也没有对生产、外网、真实账号或真实数据库执行请求。试验不是可上线补丁。只对照相同的原版页面，避免并行重构污染启动因果对照。

## 当前启动依赖（原版 `0e233ac09f5f1802488981a897b0900b59b7fc7d`）

| 阶段 | 真正阻塞/依赖 | 可见或持久状态 |
| --- | --- | --- |
| 文档 → 主题/语言/音频 → 字体 | Jinja 载入原静态脚本，`init` 在 DOMContentLoaded 后应用主题、UI 风格、语言；等待 `document.fonts.ready`（异常可继续）。 | 启动遮罩 10→24→36→48。仅有 FCP/LCP 不代表登录页可用。[模板](../../../GTN-audit-source/templates/index.html#L1528-L1564) · [init](../../../GTN-audit-source/static/js/game.js#L43175-L43194) |
| Mods | `GET /api/mods?summary=1`，可能页内命中；初始化先 rehydrate/reconcile，再跳过隐藏 settings panel 的绘制。失败回退内建默认列表。 | `gtn_known_official_mods`、`gtn_disabled_mods` 以及一次性迁移标记可能在首个数据 URL 前被更新。即使存了天梯偏好，非 PvP 启动是 `casual_1v1`。不能在 Mods 前猜官模选择。[加载](../../../GTN-audit-source/static/js/game.js#L41859-L41891) · [选择/迁移](../../../GTN-audit-source/static/js/game.js#L42727-L42842) · [模式](../../../GTN-audit-source/static/js/game.js#L3180-L3193) |
| Cards | `GET /api/cards?<effective query>`。冷：等待响应并应用、缓存，再完成社区字体检查/视图刷新。热：先应用对应 localStorage，再起静默刷新，不等网络才进入下一阶段。 | 冷显示 60。发布 `CARD_DEFS` 和 active cache key，写 localStorage、触发卡库/训练/Tips 相关渲染。社区可能有字体 POST；不可合并成纯查询。[读取/应用](../../../GTN-audit-source/static/js/game.js#L12563-L12607) · [字体](../../../GTN-audit-source/static/js/game.js#L12413-L12434) |
| Opening | `GET /api/opening-events?<effective query>`，同样冷阻塞、热先应用 seed 后静默刷新。不把发布事件、magic pool/custom registries 提到 Cards 之前。 | 冷显示 78。发布事件、magic pool、custom tags 和 statuses，写缓存、再刷新共用视图；错误保留可用缓存或空回退。[读取/应用](../../../GTN-audit-source/static/js/game.js#L12738-L12779) |
| Auth → UI | `GET /api/auth/me` 等到答复/错误，错误回退现有或缓存身份。本身不等后续社交、反馈与设置同步；成功身份触发的最新设置可能落盘、上传或刷新文档。 | Auth GET 在真实 Flask 中也可更新会话/remember cookie、撤销令牌；绝不提前或以公共缓存处理。主 UI 在绑定阶段 90 后显示，100 后约 180ms 遮罩才移去。[客户端](../../../GTN-audit-source/static/js/game.js#L23867-L23919) · [同步](../../../GTN-audit-source/static/js/game.js#L23655-L23689) · [服务端会话](../../../GTN-audit-source/app.py#L27185-L27205) · [显示](../../../GTN-audit-source/static/js/game.js#L43785-L43795) · [遮罩](../../../GTN-audit-source/static/js/game.js#L6518-L6536) |

**三个不同的缓存/身份边界。** 启动 URL 由 `disabled_mods`、`match_mode`、`mode`、`mod_source`（社区再加 `community_mods`）组成；不带图库查询使用的 `v`。页内 `publicDataRequests` 只按**精确 URL**合并在途 fetch，完成就删除，不是已解析结果缓存。localStorage key 是 kind + `v12` schema + 模式 + 排序后的禁用列表 + 官模/社区 hash；读不检查 `ts`，写用响应应用时的**当前**选择重算 key。两者都不能证明响应属于同一数据代。生产还另有浏览器/服务端 private cache、ETag/304，内容随官模签名/请求和运营禁用快照变化，资源路径相同不等于当前内容相同。社区包会远程取回并合并数据，不纳入试验。[URL](../../../GTN-audit-source/static/js/game.js#L41780-L41791) · [图库版本](../../../GTN-audit-source/static/js/game.js#L12609-L12621) · [前端缓存](../../../GTN-audit-source/static/js/game.js#L12475-L12532) · [私有缓存](../../../GTN-audit-source/app.py#L583-L665) · [Cards](../../../GTN-audit-source/app.py#L29971-L30004) · [Opening](../../../GTN-audit-source/app.py#L30106-L30145) · [社区](../../../GTN-audit-source/app.py#L8448-L8474)

## 复现

从 `GTN-next` 执行（Windows MSYS Bash）。隔离 audit venv 使用现有 Jinja2，不装依赖；其无 Playwright，浏览器步骤使用已存在且有 Playwright/Jinja2/Pillow 的独立 Python（这里为 `python`）。不运行 Flask 或 Worker，不用登录；若独立解释器未在 PATH，只替换命令开头的 `python`。默认使用系统 Edge 安装的可执行文件，也可传 `--edge` 指向本机相同版本。

```bash
../GTN-architecture-audit/scratch/runtime/Scripts/python.exe -B -m unittest discover -s tests/compat/startup -p test_startup_fixture.py -v
python -B tests/compat/startup/run.py --run startup-baseline
python -B tests/compat/startup/run.py --run startup-ab --experiment
python -B tests/compat/startup/run.py --run startup-repeat --experiment --repeat 3 --case cold-stable --case warm-mod
```

- [runner](../../tests/compat/startup/run.py) 只读取相邻源镜像已跟踪且干净的 templates/static。复用 [S0 HTML / asset fixture](../../tests/compat/ui/fixture.py) 和 [S0 proxy guard](../../tests/compat/ui/probe.py#L336-L347)：专用 Edge 临时配置、deny-only 本地代理、保留域名 HTTP/HTTPS 反向探针必须拦截、仅该回环 origin 可达、禁 Service Worker/WebSocket。不会接管已有浏览器；synthetic session 仅用本地 cookie 与内存假身份。唯一可写请求是该场景中本地 `PUT /api/client-settings` 的有界 body 丢弃，不落盘、不回显。
- 两臂同一原版 Jinja、同一 Edge/字体、390×844 / DPR2 / touch、`deviceMemory=2` / 2 核报告、CDP CPU×4、120ms / 200000 B/s 下载 / 100000 B/s 上传。交替 A/B 先后，新上下文避免串缓存。专用路由按设计禁用 HTTP 磁盘/内存缓存；这里的“热”只指合成的应用 localStorage，不测浏览器 ETag/304，也不等同真实移动机。夹具注入延迟/503、生成 ID 及期望缓存键；真实数据处理/DOM 从旧页面执行。[场景](../../tests/compat/startup/startup_fixture.py)
- [浏览器适配器](../../tests/compat/startup/browser.js) 两臂同样标记网络 dispatch/headers、主调用/数据应用、持久 localStorage read/write、视图刷新、遮罩和 paint。探针观测原生持久写入，不改应用内部的 session/cookie/内存回退；没有模拟存储被禁用或配额耗尽。**UI ready** = 主应用样式可见且 `view-login` 不隐藏的首次观察；遮罩实际移除另记。**LCP** = 没有输入干扰时截至采样结束的最后 LCP 候选（导航起点），不是内容全部加载，也不是生产 RUM/真实手机指标。截图只判断遮罩移除且数据 settle 后的 RGB；不代表启动遮罩持续时间的像素等价。
- `report.json` 和各 case/arm PNG 位于新建 `tests/compat/startup/.runs/<run>/`，同名退出 2，不改固定预期。非预期端点/写请求/JS 错误、stage 或请求顺序、cache key/body/次数、ready/settled 状态和稳定场景像素断言失败皆退出 1；按报错定位到 case/arm，再查 `trace`、`consoleErrors`、`serverTimeline` 和 `comparison`。`epoch-rollover` 的预期不等价是专门的 negative control：缺少反例才失败，PASS 不是上线许可。

## 可选试验与下一道门

只在 Mods 已完成有结果、官模、两个 localStorage data cache 均冷时，从**真 Cards URL**推导同选型 Opening URL。Cards 原请求先派发，提前读 Opening 并隔离暂存；直到原 Opening 消费点、URL + localStorage key + preference revision 仍相同才交给原消费者，按原顺序应用/渲染/落盘及处理错误；选择变化丢弃结果并走原请求。不提前 Auth；不写生产缓存，不把提前读直接并入生产 pending map。此 guard **只有选择身份，没有真实版本围栏**，探针故意不信任夹具诊断 epoch header 为生产契约。

**下一门仍未满足：** 如果要动应用，先规定 Cards/Opening 共享的不可混用版本 token（官模文件版本、有效模式/选择、运营禁用态和资源 schema；服务端包括缓存/304 也返回或明确绑定它）。不能只比两个响应的 token：负对照中 Cards 与提前 Opening 都是 e1，却从原消费点本应得到 e2。若严格保留旧语义，要在原消费点向权威来源重新校验代际（不可被 stale HTTP 缓存替代），仅在选择 revision、原消费点代际与暂存结果都吻合时复用；若改为整次启动钉同一代，则是另需核准与对照的语义变更。将有效响应的落盘绑定捕获的请求身份而不是完成时重新算，缺失/过期/变化/失败/社区模式一律无副作用回到原路径，不改 auth/cookie、错误与渲染顺序。重新在 S0 交互与像素对照、慢网冷/暖、多冻结版本/选择变化、拒绝/超时/乱序、匿名/合成用户/同步偏好场景测试，另外单列遮罩阶段时长；采样够大才做性能收益结论。不要把本实验的差网时差外推到真实设备、HTTP 缓存或生产吞吐。

## 实测（最终 startup-ab-b，8 个 case / 每臂各 1 次）

[完整 report.json](../../tests/compat/startup/.runs/startup-ab-b/report.json) 来自 `python -B tests/compat/startup/run.py --run startup-ab-b --experiment`，退出 **0**；上面的 audit venv 单测 **3/3**。Windows 11 build 26300，Edge 158.0.4370.45，Python 3.12.0 / Playwright 1.65.2 / Jinja2 3.1.6 / Pillow 13.0.0。16 个浏览器样本无意外 HTTP、WebSocket 或页面错误；代理看到并拒绝 HTTP 和 HTTPS canary 各 2 次，并拒绝 Edge 自身 64 次其他外连尝试。重复 run 名退出 2。

| 场景 | 机制与断言结果 | UI ready：基线 → 试验（ms） | LCP：基线 → 试验（ms） |
| --- | --- | ---: | ---: |
| `cold-stable` | 官模游客；Mods 完成后才计算选择，Opening 只提请求不提前应用。 | 16039.8 → 15363.1 | 9672 → 9596 |
| `warm-mod` | 游客显式启用合成官方扩展；对应缓存命中，两份缓存数据先可见、刷新随后落盘；跳过提前读。 | 14896.7 → 14726.5 | 9592 → 9900 |
| `cold-opening-503` | 提前读失败仍由原 Opening 阶段消费/降级；未重复派发、不写失败缓存。 | 16046.8 → 15390.1 | 9780 → 9808 |
| `cold-upstream-503` | Mods/Cards 503：Mods 用应用默认列表，Cards 不写缓存，原 Opening/Auth 链继续，跳过提前读。 | 15994.8 → 16024.2 | 9940 → 10008 |
| `warm-fault-session` | Cards/Opening/Auth 503：两份 seed 和缓存的合成身份保留，不写失败数据。 | 14920.6 → 14941.3 | 9760 → 9856 |
| `reconcile-session` | 合成 cookie 成功；Mods 首次发现扩展并写禁用偏好，两个数据 GET 才用更新后的选择；Auth 原位置。 | 16132.7 → 15633.1 | 9772 → 10124 |
| `selection-shift` | Cards 消费后切换选择：丢弃第一个 Opening，按新 URL 重取，只写新 Opening key；基线同样使用新选型。 | 15846.4 → 16109.0 | 9792 → 10032 |
| `epoch-rollover` | 相同 URL、缓存 key 与选择 revision；数据代切换让基线 Opening 得 e2，提前读错误复用 e1。**负对照证实不等价。** | 15943.7 → 15612.6 | 10092 → 9972 |

- **请求与渲染**：冷稳例基线进度 78 到 Opening 完成 381.8ms，试验 5.9ms（已完成的提前读仍在 78 后消费）。热稳例基线 ready 14896.7ms，Opening/Cards 静默刷新分别在 15673.0/15970.9ms 完成；没有 60/78。所有样本遮罩移除比 UI ready 晚约 180–211ms。LCP 候选均为 `gtn-tips-text`，发生在 ready 之前约 4.8–6.4s。单次观测只支持机制与反例，不报告生产提速。
- **数据与像素不是同一门**：7 个稳定/故障/选择场景 ready 与 settled 状态、缓存值及最终 RGB 全等；第 8 个负对照也为 0 变化像素，但 event 与 magic ID 在 ready、settled 和持久缓存各有两处差异（合计 6）。两臂写入同一个 `gtn_opening_events_cache_v12_casual_1v1_Startup Fixture Expansion.gtnmod_official`：原路径为 `startup-event-base-e2` / `startup-magic-base-e2`，提前读为对应 e1。基线 Cards 也仍为 e1，这不是基线存在跨端点原子快照的证据，而是提前移请求改变了旧客户端实际消费与缓存的内容。**不能据截图通过就修改启动顺序。**
- **未覆盖**：真实 HTTP 缓存/304、生产 Cookie/数据库事务与设置同步落盘/刷新、社区包或社区字体、传输层 timeout/断网、真实设备性能和遮罩动画像素。试验用合成失效和 β 关闭的官模页面，不证明其他路径。

