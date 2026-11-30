# S2 / S4｜真实浏览器普通 1v1 回环门禁

**结论：严格门禁仍未通过。** 原四臂与修正观察器后的单次四臂均完成两席真实普通动作、状态应用、单帧遗漏后的定向补全与主动断联退回。两批都只有简洁触屏确认后、转入目标选择的即时焦点不同：原跑缺省 60 ms 臂不同，新跑实验 25 ms 臂不同。新跑连冻结臂也在确认区隐藏后短暂保留按钮焦点；四臂两次 rAF 后均回到 `BODY`。这支持即时取样落在 `focusout` 前后的解释，不证明候选回归或排除其他环境差异。保留原红灯和两处硬检查，不改变 60 ms 或回合时钟缺省，不以单样本计时推动发布。

## 复跑与隔离

从候选工作树根目录运行。使用已有 Python 3.12 driver 环境（Playwright）、已安装 Microsoft Edge 和相邻审计工具目录的独立宿主 Python 环境（Flask/Eventlet 等）；可用 `--edge`、`--host-python` 指定等价位置。`--run` 使用未占用的目录名。

```bash
python -B tests/compat/browser-match/run.py --smoke --run browser-match-smoke-next
python -B tests/compat/browser-match/run.py --aa --run browser-match-aa-next
python -B tests/compat/browser-match/run.py --run browser-match-four-arm-next
```

- [运行器](<../../tests/compat/browser-match/run.py>)用真实 Flask 首页、随版本提供的脚本和样式、Socket.IO handler、游戏引擎。冻结官方工作树锁定 `0e233ac09f5f1802488981a897b0900b59b7fc7d`，启动前和完整四臂结束后比较前检查 SHA 和工作树整洁；本次保留失败报告之外也独立复查过。每臂新宿主、新 Edge 实例；冻结和候选缺省均不设置合并节拍变量，仅候选 25 ms 设 `GTN_ROOM_STATE_BROADCAST_DELAY_SECONDS=0.025`，并逐臂断言实际加载值。60 ms/25 ms 是状态合并节拍，不是 60 s 回合时钟；后者及 1 s tick 配置未改变。
- [宿主](<../../tests/compat/browser-match/host_worker.py>)复用[合成数据库和文件／联网审计](<../../tests/compat/host/compare.py#L30-L84>)、[种子房间](<../../tests/compat/host/match_wire.py#L88-L114>)。两名匿名访客使用普通前端登录，新房间从可操作的普通 1v1 `action` 阶段开始，手牌和实例 ID 固定。种房、只丢一帧和主动断开使用私有文件控制通道，不新增 HTTP 路由、不替换应用和动作规则。与既有宿主相同，仅关闭四个无关全局周期 worker（包括周期回合 tick），保留动作定时事件、调度、状态、引擎与回放动作。临时 SQLite、数据、回放和解包资产只写入私有目录；宿主审计防误操作，不是 OS 沙箱。
- 两个隔离 Edge context：座 0 为 390 × 844、DPR 2、2 核提示、触屏简洁；座 1 为 1280 × 900、DPR 1、8 核提示、桌面经典。不是低端真机，未做 CPU 节流或设备性能推断。网页只允许本臂本机端口的同源 GET/HEAD 和明确 Engine.IO 4 WebSocket 路径，禁 Service Worker，保留真实 CSP。复用[拒绝转发的本机代理](<../../tests/compat/ui/fixture.py#L157-L191>)，仅放行当臂回环端口直连；本机 HTTP GET 和 HTTPS CONNECT 的 `.invalid` canary 都必须到拒绝代理。DNS 映射只保留回环，禁 QUIC 和非代理 WebRTC UDP；Edge 控制面有被代理拒绝的后台 CONNECT，不把它们当页面请求或已外连。四臂各两席均为一次本地 WebSocket、无 polling、无被拦页面请求或 JS pageerror。冻结已有匿名 API 401（四条路径）、初始卡面装饰 SVG 404、换音乐请求取消；仅白名单这些已知响应，不替换它们。
- [观察器](<../../tests/compat/browser-match/observer.js>)对指定 Socket.IO 应用事件保留原包，在真实状态处理后读取 `gameState` 与 DOM：视图、座位、昵称、己方牌实例和选中、可操作牌、对手牌背数、回合键、挂起状态和焦点。双方均未收到对方私有手牌。报告保留两席包和 DOM 投影；合同仅在验明端口后归一 `instance_port`，不将时间、传输层帧或未监听事件混入等值比较。输入事件按实况执行，不以测试脚本手工 emit：简洁点 Leaf → 确认 → 自己、再点交回合；经典用数字键选择 Leaf、`E` 选自己、聚焦实际回合键后原生 `Space` 交回合。交回合键持续脉冲，采用本身支持的键盘动作而不强制点击或改 CSS。

## 原始实测：四臂、七阶段、两席

Windows 11 26300 / Edge 158.0.4370.45 / driver CPython 3.12.0 + Playwright 1.65.2；宿主 CPython 3.12.0 / Flask 3.1.3 / Eventlet 0.41.0 / python-socketio 5.16.2 / python-engineio 4.13.5。候选是当时工作树，HEAD 同冻结 SHA 且有并行改动；原始报告记有状态，不能当作给某个后续提交签收。已确认当次与冻结的游戏客户端脚本、模板和 CSS 无 Git 差异，但这不足以归因焦点差异。

实跑 `python -B tests/compat/browser-match/run.py --run browser-match-four-arm`，顺序为冻结 60 → 候选缺省 60 → 候选实验 25 → 冻结 60 复跑。[原始报告](<../../tests/compat/browser-match/.runs/browser-match-four-arm/report.json#L53340-L53373>)（本地忽略目录）退出 **1**。两个冻结臂严格相同；实验 25 臂这一次与冻结严格相同。缺省 60 臂首差为 `contract/inputViews/minimal_play_card/targeting/focus/id: old=None new='mobile-play-ok'`。原始冻结及实验是 `BODY`；候选缺省为已隐藏确认区内的 `BUTTON#mobile-play-ok`，两目标顺序同为 `[1,0]`，无选中牌且确认区不可见。离线重算只为定位：保留严格结果不变，仅去掉这一个即时 checkpoint 的焦点 `id`／`tag` 时，其余规范化字段（包括之后阶段实际焦点）四臂确切相同。不能把这个离线诊断当作放宽后的通过。

- **普通动作：** 进入时两席各 4 张官方 Leaf；座 0 合法装备给自己后变 3 张，座 1 同步显示 3 个牌背，后续独立验证座 1 经典键盘装备和换手；叶牌装备观测为两席公开状态。双席所见出牌顺序 `turn_timer_update → card_played → state_update`，普通交回合 `turn_timer_update → state_update`；动作生效、轮流操作和四条回放动作记录均经断言。
- **单次遗漏后恢复：** 座 1 真实交回给座 0，仅拦截座 0 原本应收的一条 `state_update`。座 1 正常应用新局面；座 0 虽从计时包得知轮到自己，DOM 仍无可操作牌、结束回合不可用，且日志仍是 3（本场没有应抽手牌，不虚报手牌计数差异）。座 0 按真实键盘 `R` 发 `request_game_state({})`，只向该席发 `game_phase → state_update`、`log_start=0`／全量日志 6，并恢复原房原席和 UI 可操作状态；另一席未收到补全包。
- **主动断联退回：** 座 0 收到 `io server disconnect`，清除房间/局标识和状态并显示登录页；座 1 保持已连接且对局可见，收到一次原局 `opponent_disconnected`（首次断开，120 s）。这是明确服务端断开，不是短断重连、游客换机或心跳计时测试。持久账号重连有独立[同机 TLS 线协议合同](<reconnect-baseline.md>)，不把它算成这组浏览器覆盖。

## 焦点补采：已观测到短暂保留，严格门禁仍红

原任务的[首次补采](<../../tests/compat/browser-match/.runs/browser-match-focus-followup/report.json#L2739-L2741>)退出 **1**，点击确认前抛 `Page.evaluate: Error: Missing touch surfaces`，没有焦点样本。原因是探针错把对手标签也查在 `.player-section` 下；实际[模板对手区](<../../templates/index.html#L959-L970>)和[目标绑定](<../../static/js/game.js#L34382-L34388>)为 `.opp-half.opp-left`。之后已静态修正为可选观察器，不改默认即时焦点门禁。

task-45 在独占 Edge 窗口，使用已修正的探针只跑一次，不再重试、不改探针、应用或阈值：

```bash
python -B tests/compat/browser-match/run.py --trace-touch-focus --run browser-match-focus-task45
```

[新四臂原始报告](<../../tests/compat/browser-match/.runs/browser-match-focus-task45/report.json#L54122-L54159>)退出 **1**。冻结两臂与候选缺省 60 ms 等同；候选实验 25 ms 首差 `contract/inputViews/minimal_play_card/targeting/focus/id: old='mobile-play-ok' new=None`，同时 `tag` 为 `BUTTON` 对 `BODY`。逐字段复核完整合同，只有同一即时检查点这两个字段不同；并未在实际门禁中舍弃它们。冻结工作树仍为指定 SHA 且干净，候选为实测时工作树状态。

四臂确认前均为 `BODY`、确认区可见且目标区未启用；随后真实 `focusin` 到确认按钮，观察到确认区隐藏、双方目标区启用时焦点仍是按钮，再观察到真实 `focusout` 回 `BODY`。表中时间差为同一浏览器的 `focusout` 减即时 `target-visible`，负值表示离焦先发生。

| 臂（链接至原始 trace） | 目标可见时即时焦点 | `focusout` 相对即时检查 | 两次 rAF 后（点目标前） |
|---|---|---:|---|
| [冻结 60](<../../tests/compat/browser-match/.runs/browser-match-focus-task45/report.json#L40451-L40593>) | `BUTTON#mobile-play-ok` | +3.0 ms | `BODY` |
| [候选缺省 60](<../../tests/compat/browser-match/.runs/browser-match-focus-task45/report.json#L26924-L27066>) | `BUTTON#mobile-play-ok` | +7.6 ms | `BODY` |
| [候选实验 25](<../../tests/compat/browser-match/.runs/browser-match-focus-task45/report.json#L13393-L13535>) | `BODY` | −7.4 ms | `BODY` |
| [冻结 60 复跑](<../../tests/compat/browser-match/.runs/browser-match-focus-task45/report.json#L53978-L54120>) | `BUTTON#mobile-play-ok` | +6.6 ms | `BODY` |

两个检查点在四臂的确认区均不可见、无选中牌、目标顺序均为 `[1,0]`。原跑冻结 A/A 在即时点是 `BODY`，这次冻结 A/A 是按钮；新 trace 直接显示差异发生在真正点目标并发出 `play_card` 前，且即时取样有时落在自然离焦前，有时落在后。说明本轮所见的是已收敛的短暂保留；普通跑和带观察器的复测并非同一采样条件，不能进一步归因给候选或合并节拍，也不等于所有设备上的焦点合同已通过。

新跑四臂各完成两席七阶段；合法简洁触屏及经典键盘动作、两个座位的状态/包序、丢帧后座 0 的 `R` 定向补全（日志 3→6、操作恢复、座 1 无补全）及主动断开退回/对手 120 s 通知均复验。每席一次本地 WebSocket，无 polling、被拒页面请求或 pageerror，代理 GET/CONNECT 拒绝 canary 均观察到。观察器不改焦点，原跑与新跑的严格失败均保留。

## 单样本计时，不是发布指标

每格为原四臂报告的一次正常动作，单位 ms，按 **发送 → 发起席最终状态 dispatch / dispatch → 同席 microtask / 发送 → 同席第二次 rAF**，各段严格按同一个浏览器时钟。microtask 读到已应用状态；两次 rAF 是浏览器绘制机会代理，不是物理呈现。回放、定向补全和主动断开不混算。

| 动作 | 冻结 60 | 候选缺省 60 | 候选 25 | 冻结 60 复跑 |
|---|---:|---:|---:|---:|
| 窄简洁触屏出 Leaf | 146.4 / 38.0 / 193.4 | 111.0 / 16.7 / 134.8 | 94.7 / 22.0 / 122.0 | 126.5 / 22.4 / 159.0 |
| 窄简洁交回合 | 74.5 / 28.3 / 109.0 | 119.6 / 16.9 / 144.7 | 41.1 / 17.8 / 65.5 | 89.3 / 22.7 / 119.6 |
| 宽经典键盘出 Leaf | 169.8 / 29.2 / 217.1 | 79.7 / 33.7 / 128.4 | 80.7 / 31.9 / 121.8 | 137.2 / 37.4 / 188.0 |

冻结两次的动作耗时也明显变化；经典状态 dispatch 在本次 25 ms 臂不是更快。单场、每臂每动作 n=1、浏览器本地软渲染且含观测与客户端处理开销；不推导 P95、整体 FPS、稳定迟延收益、默认切换或上线承诺。不覆盖大厅配对、选牌、认证、观战、反制窗口、长时丢包、网络短断后成功回连、多房并发、移动真机或逐帧像素/物理显示。

## 补充合同：原生失焦 → 目标触屏 → 实际发送（缺省 60 ms）

为把原始即时采样和实际可操作性分开验证，[被动观察器](<../../tests/compat/browser-match/observer.js>)记录真正的焦点和目标事件。新合同只在明确指定时运行，原始 `rawPassed` 与 `differences` 同时完整保留且不改变 `browser-match-default`：

~~~bash
python -B tests/compat/browser-match/run.py --candidate-default --touch-lifecycle-contract --run native-touch-new
~~~

[生命周期校验](<../../tests/compat/browser-match/touch_lifecycle.py#L13-L67>)在同一浏览器时钟下要求：确认区可见、`BODY` 起始 → 真实按钮 `focusin` → 确认区隐藏且两个目标启用 → 自然 `focusout` → 两次 rAF 后 `BODY` → 真实可信的座 0 触屏目标事件。只允许外围的“目标可见”取样落在 `focusout` 前或后；其即时焦点必须与所处顺序相符。目标、牌选择、发包和结果其余字段照旧比较；需要仅一次 `play_card` 指向实点目标，且发生在目标等待以后、首个回包以前。代码原本有 [90 ms 目标反馈](<../../static/js/game.js#L34483-L34502>)；仅保留 1 ms 时标粒度的比较边界，不改规则、点击、焦点或延时。Playwright tap 返回不是发包回执。首轮补充试验错误把 tap 返回当发包上界，[原失败保留](<../../tests/compat/browser-match/.runs/native-touch-lifecycle-round4/report.json#L40584-L40609>)。

[真实三臂收据](<../../tests/compat/browser-match/.runs/native-touch-lifecycle-pointer/report.json#L40636-L40719>)退出 0；冻结、候选、冻结复跑各两席七阶段。新合同候选与冻结复跑差异均为空；**同一次严格原始比较仍失败**：候选等同，冻结复跑的即时焦点为 `BUTTON#mobile-play-ok`，首个冻结为 `BODY`。三臂的失焦相对即时采样分别是 −7.5/−10.3/+13.4 ms，真实目标事件至发包 106.5/108.8/101.8 ms；均为单次事件诊断，不是时延基准。两次 rAF 后三臂都自然落在 `BODY`；13 项单测覆盖顺序、错误焦点、无效目标、无真实事件、过早发包等反例。

这是原互动及真实全量回补的附加通过证据，不替代严格即时门禁，不签收 25 ms、多浏览器/真机、全部模式或线上发布。默认仍为 60 ms。
