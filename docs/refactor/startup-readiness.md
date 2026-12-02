# S2｜首屏顺序与提前读试验

保留 Cards 和 Opening 的原消费顺序。隔离浏览器试验仅提前派发官模冷缓存的 Opening 请求。相同选择与缓存键下，提前读可能应用过期事件，即使最终画面相同。试验只运行冻结旧版页面 `0e233ac09f5f1802488981a897b0900b59b7fc7d`，结论约束这条提前读路径。

## 冻结版顺序和缓存

1. 启动先应用主题、语言和音频，等待 `document.fonts.ready` 后加载 Mods。`/api/mods?summary=1` 可命中页内请求；失败走内建默认列表。先恢复和协调已知、禁用及新发现的官模，再确定 Cards 和 Opening 使用的选择。非 PvP 启动用 `casual_1v1`。
2. 冷态 Cards 和 Opening 依次等待、应用和写缓存，分别显示进度 60 和 78。热态先应用各自的 localStorage，再静默刷新。Cards 发布卡牌定义并处理字体和视图，Opening 发布事件、magic pool、标签和状态。保留渲染、字体及持久化的发生次序。
3. `/api/auth/me` 之后绑定并显示主 UI，网络错误保留可用的缓存身份。社交、反馈和设置同步随后进行；真实 Auth 可以更新会话/remember cookie 或撤销令牌。登录、设置及 Cookie 沿原位置和私有缓存规则处理。

缓存身份分三层。页内 `publicDataRequests` 按精确 URL 合并在途请求，完成即删除。精确 URL 取决于 `disabled_mods`、`match_mode`、`mode`、`mod_source`，社区时还有 `community_mods`，图库另用 `v`。localStorage 的 `v12` 键则由 kind、模式、排序禁用表、官模/社区 hash 决定；旧读取不查 `ts`，写入应用响应时重新计算当前选择。浏览器及服务端的 private cache、ETag 和 304 还受实际官模签名、请求和运营禁用态影响。改变请求顺序前须分别核验请求身份、存储键和数据版本。 [浏览器适配器](../../tests/compat/startup/browser.js)

## 复跑

从 `GTN-next` 使用含 Playwright、Jinja2、Pillow 的隔离 Python 和本机 Edge。可用 `--edge` 指定其绝对路径。 [启动夹具](../../tests/compat/startup/startup_fixture.py) · [runner](../../tests/compat/startup/run.py)

```bash
python -B -m unittest discover -s tests/compat/startup -p test_startup_fixture.py -v
python -B tests/compat/startup/run.py --run startup-baseline
python -B tests/compat/startup/run.py --run startup-ab --experiment
python -B tests/compat/startup/run.py --run startup-repeat --experiment --repeat 3 --case cold-stable --case warm-mod
```

测试只读同父目录干净的 `GTN-audit-source` 模板和静态资源。新建浏览器配置和回环代理，拦截外网 HTTP/HTTPS，禁 Service Worker 和 WebSocket；账号及数据均为合成夹具，β 功能关闭。设置 PUT 仅在本地丢弃有界请求体。每臂用新上下文；390×844 / DPR2 / touch、2 GiB 内存与 2 核报告，CDP CPU×4、120 ms、200000 B/s 下行及 100000 B/s 上行。热态只预置应用 localStorage，HTTP 缓存关闭。

`report.json` 和 PNG 写入本地忽略目录 `tests/compat/startup/.runs/<run>/`，重复名称退出 2。退出 1 时查 `trace`、`consoleErrors`、`serverTimeline` 和 `comparison`。UI ready 为主应用样式可见且 `view-login` 不隐藏；遮罩移除单记。LCP 取结束前最后候选；截图为遮罩移除、数据稳定后比较 RGB。`epoch-rollover` 要求实际出现预期差异，缺失反例会失败。

## 历史结果

`startup-ab-b` 原运行 8 个场景、每臂一次（共 16 个浏览器样本）。Windows 11 build 26300、Edge 158.0.4370.45、Python 3.12.0、Playwright 1.65.2、Jinja2 3.1.6、Pillow 13.0.0。原运行退出 0，离线单测 3/3；代理拒绝 HTTP 和 HTTPS canary 各 2 次、浏览器其他外连尝试 64 次。本地原始收据名是 `tests/compat/startup/.runs/startup-ab-b/report.json`。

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

冷稳例从进度 78 到 Opening 完成用时 381.8 → 5.9 ms。热稳例基线 UI ready 14896.7 ms，Opening/Cards 静默刷新分别在 15673.0/15970.9 ms 完成。各场景遮罩比 UI ready 晚约 180–211 ms，`gtn-tips-text` LCP 比 ready 早 4.8–6.4 s。八场景最终 RGB 相同；前七个 ready、settled 和缓存相同，第八个在这三个阶段各有两个事件/magic ID 差异（合计 6）。观测范围为合成负载下的机制、失败路径和反例，真实设备性能及线上收益仍需独立测量。

## 重新试验的条件

仅在 Mods 解析成功、官模和两个数据缓存都冷时推导 Opening URL。先派发 Cards；提前读只暂存，到原消费点同时核验选择 revision、URL、存储键和权威数据代际后才采用。`epoch-rollover` 中 Cards 与提前读都为 e1，原时点请求却得到 e2；将同代判断绑定到原消费点，单看两条旧响应的 token 会误判。若改成整次启动钉住一个代际，应单独验收该语义。切换偏好、缺失/过期 token、失败或社区模式走原请求。响应落盘以捕获的请求身份为准。验收包含真实缓存及 304 的版本绑定、Cookie 和设置、社区字体、请求拒绝/超时/乱序、慢网冷暖、低端设备、各阶段遮罩时长、交互与像素。 [原貌验收](ui-baseline.md)

旧静态源码定位、精确缓存键及完整记录见 `git show 7d923b87c6cbacfe3a89b1dd3ca43200eeb25a5f:docs/refactor/startup-readiness.md`。
