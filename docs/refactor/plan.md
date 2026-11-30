# GTN 分阶段重构执行台账

- 维护者已确认持续本地推进。实施目录仅 GTN-next，本地分支 refactor/next；基线官方 0e233ac09f5f1802488981a897b0900b59b7fc7d，源码镜像仍只读。不碰生产、旧游戏或训练目录、不推送部署。
- [审计总览](<../../../GTN-architecture-audit/00-审计总览.md>) · [规则矩阵](<../../../GTN-architecture-audit/01-规则与测试.md>) · [架构](<../../../GTN-architecture-audit/05-技术选型与目标架构.md>) · [验收路线图](<../../../GTN-architecture-audit/06-路线图与性能验收.md>) · [安全边界](<../../../GTN-architecture-audit/07-安全复核与修复边界.md>)
- 本地只用合成数据、临时 DB/对象及回环。禁用外部服务、社区模组脚本和历史攻击验证。各切片记录精确命令、环境、覆盖、不足和回退；局部通过不算阶段全部通过。

- **结构重写已获允许**：[重写顺序及语言决策](<architecture-rewrite.md>)。首批共用 [1v1／2v2 受理后反制](<shared-counter.md>)、移出[活局录制应用用例](<replay-capture.md>)、[四个小游戏根模块](<minigame-relocation.md>)，不是转发壳；[首批本地独立合格证明](<../../../GTN-architecture-audit/09-结构重写首批验证.md>)绑定首跑及定向复验，不宣称单次全绿。第二批已接入[三模式共用的回合开始](<turn-start.md>)且过 21 例纯规则差分；[第二批验收](<../../../GTN-architecture-audit/10-结构重写第二批验证.md>)绑定选中的 15 项门禁，真实四席和 44 成员训练另留收据。另拆出 [14 条社区与更新日志 HTTP 路由](<community-http.md>)，冻结 A/A 与候选 B 共同比较 40 项；权限、UI 和事务保持。第三批已将[社区用例无壳移根](<community-package.md>)、拆出[小游戏 3 页和 2 条 SW 路由](<minigame-http.md>)，并独立验过[显式原子目录](<atomic-catalog.md>)及[双模式威力后倍率共用](<attack-hit-scaling.md>)。联合收据另行绑定，专项通过不等于整个路线完成。

| 阶段 | 状态 | 当前落点 |
|---|---|---|
| S0 规则／画面／历史基准 | 合成门禁可复跑 | [逐动作规则](<rules-baseline.md>)、[真实服务端预测](<prediction-baseline.md>)、[故事、合作与 Mod v2](<content-baseline.md>)、[双布局 UI](<ui-baseline.md>)、[SQLite 基准](<data-baseline.md>)。固定版在相邻只读工作区；未用合成数据替代授权历史、实机及所有边缘玩法。 |
| S1 可观测接缝 | 狭窄接入，缺省关闭 | [HTTP 计时](<http-observability.md>)仅固定无副作用路由；[宿主](<host-baseline.md>)与[双席对局](<match-wire-baseline.md>)分开协议开销、出站合并、结算。不是跨地域 RTT 或上线容量。 |
| 防御性修补 | 两个独立切片 | [共享举报摘要](<security-v9.md>)把外部名称写成文本并保留合法交互；[回放意外错误](<replay-error-boundary.md>)只固定两处 500 对外文案，正常合同、管理诊断和权限不动。 |
| S2 首屏／DOM | 维护公告已迁；旧战场及首屏顺序保留 | [原生严格 TS 公告](<web-typescript.md>)仍由旧 URL 提供经典 ES5 脚本，无新请求。[四种卡牌能力输入](<card-capabilities.md>)在宽 classic／窄 minimal 均完成冻结 A/A 与候选对照，不视为旧端实机。[对手牌背](<opponent-hand-parity.md>)虽省 5 节点但没证明帧收益；[字体布局分批](<text-fit-readiness.md>)的经典/legacy A/A 不稳；[首屏前置读取](<startup-readiness.md>)未守住内容代次。均未留运行时变更，不声称双布局或低端首屏已全面优化。 |
| S3 规则／内容 | 共享双模式反制、三模式回合前段；各自准入与收尾保留 | [反制逐步差分](<shared-counter.md>)实际覆盖两种模式；训练源从冻结 20 个 Python 文件显式增加到 22 个，独立验证候选目录及其 Worker，不刷新旧金样。[训练 ZIP 冷扫描](<runtime-bundle.md>)和[暖解析缓存](<worker-import-cache.md>)两开关缺省关；[真 Edge Worker](<worker-browser.md>)和[首批本地独立合格证明](<../../../GTN-architecture-audit/09-结构重写首批验证.md>)验证 43 成员版；[二批回合包](<turn-start-package.md>)的 44 成员和[第三批训练物料](<training-structure-batch3.md>)的 46 成员均有新的独立合同，各自保留真实 CPython、Pyodide 和 Edge 证据。[故事的独立经典 Worker](<story-worker.md>)通过真实 checkpoint 与重载恢复特定合法步骤，未改变默认关闭；[七源同代单包](<story-source-pack.md>)只通过离线经典 VM/真实 WASM 及失败合同，无真实浏览器收益或发布绑定，不接线。[2v2 投影试验](<projection-readiness.md>)未过噪声门；[预测克隆](<prediction-copy.md>)只证明有限结构与行为，没有收益或通用安全性证据。保留 Mod v2 与两个 Pyodide 版本。第三批只共享已证实同序的威力后倍率段，不重写模式各自的整条伤害链、投影或回合时钟。 |
| S4 权威通信 | 普通局日志接缝缺省关，默认 60 ms | [日志接缝](<log-integration.md>)不改受众、完整回补或游标含义。[重连](<reconnect-baseline.md>)、[认可的对局时钟](<coalescer-timing.md>)、[两房动作混流](<coalescer-mix.md>)和[四席反制及定向回补](<team-wire.md>)仅回环；四席在 1v1 接缝开或关时均走原切片。[真实触屏](<browser-match.md>)在缺省 60 ms 独立通过自然失焦、可信目标、发包及回补合同；严格即时焦点仍有冻结 A/A 波动，未给 25 ms 切换许可。试验[状态增量](<state-delta-readiness.md>)仍有静默尾帧丢失与 CPU 代价，未接入；不改现有协议、2/5 s 规则窗和浏览器恢复入口。 |
| S5 存储／恢复 | 保留 SQLite，不迁真实数据 | [合法终局](<match-finish.md>)对照实际奖励、账本、历史及回放。[小游戏实迁](<minigame-package-gate.md>)的旧宿主种库 A/A/B 对照 45 项 HTTP、8 张业务表和两次合法结算，没有迁 schema。[合成恢复](<recovery-pack.md>)验证 WAL、清单和高水位；[对象同代反例](<object-epoch.md>)区分缺失、保留期错代、等长内容改变，[合成新写回流](<recovery-forward.md>)证实后代由冻结旧读器接续。[真实终局→WAL／回放物料→冻结旧宿主](<finish-recovery.md>)的冻结 A/A 与候选写／旧版读接续等价；旧奖励首读的原有可枚举初始化独立验证。不当真实迁移签收。两套[榜单批量](<leaderboard-batch.md>)／[页优先](<leaderboard-seek.md>)被防退或并发合同否决，保留 SQL 与 schema。 |
| S6 宿主 | 旧宿主仍权威，不切换 | 两条无状态边界，[延迟回包](<asgi-pong-port.md>)与[维护公告投影](<maintenance-port.md>)已在旧宿主接线。[原生 ASGI 三传输](<asgi-loopback.md>)仅验证一个延迟事件；公告原生试件不证明生产中间件。[现有真实 TLS 单跳](<proxy-host.md>)确认首查、真实升级及定向回补并冻结为后续宿主参照。[有界执行](<blocking-lane.md>)仅验证合成 WAL 派发、事务、取消与排空。会话、房间、事务、任务与关停仍留 Flask/Eventlet，待混合负载和排空门禁。 |
| S7 可选 | 不触发 | 需要独立 ADR 和实际收益，不新增 Rust、PostgreSQL、Redis、通用 WASM 或微服务。 |

本地交接见[候选验证与切换界线](<local-validation.md>)；运行命令与证据索引见 [离线兼容门禁](<local-gates.md>)，完整物料的复现方法见 [独立 Git 树烟测](<release-tree.md>)。本地通过不是 S2–S6 全阶段验收或上线确认；审批的安全文本修补独立于实验开关，不能以重开缺口回退。

普通单人训练改为在线运行。第 51 批关于训练 ZIP 与 Pyodide 的数据保留作为历史记录，后续训练延迟应从 Socket.IO 建局和动作往返重新测量。故事 Worker 的合同保持独立。

## 第 52 批战绩存储回归

工作基线为第 50 批 `0b2be4f6fdf69b3e9d99529b039345724e9dc75d`，固定旧行为基线仍为 `0e233ac09f5f1802488981a897b0900b59b7fc7d`。实时战绩和参赛者索引在同一个 SQLite 事务中保存。历史回填保留原高水位、姓名查找和提交位置，两个路径只合并正 ID 转换。无数据库迁移，回退该提交即可恢复旧实现。

`python -X utf8 -B tests/compat/regression.py --batch52-match-records` 在迁移前、迁移后各通过 74 项及 5 个子测试。合成样本覆盖老库回填、重复和无效席位、原始字段 JSON、第二位写入失败后的完整事务回滚、PvP 奖励和统计、回放与 Phelren 私有回放协议。Phelren 使用测试替身，真实模型、线上玩家数据和非本机运行环境未纳入。

第 51 批前置数据见[训练 Worker 首帧](<worker-browser.md>)、[训练包端点](<worker-import-cache.md>)和[并发房间基线](<match-wire-baseline.md>)。由独立 Git 物料运行的终局、干净发行树、终局恢复离线护栏均通过。原生 `finish-recovery` 在生成临时 TLS 证书时因缺少 PowerShell 7.4+ 停止。同一候选指纹以 OpenSSL 替代临时签发，保留主机名校验、原验证器和全部断言后，三臂对照通过。两席可经 HTTPS 读取恢复后的记录，SQLite 对局 ID 和回放 ID 均为 1，恢复后的下一局 ID 为 2。

## 未决条件

1. 休闲观战和历史回放的合法可见字段/分享策略未确定，保持现行入口和策略，不扩大公开。
2. 最低浏览器、真实低端设备、可授权脱敏历史（包括同代回放/附件）及类生产并发分布未提供。无据不缩减旧兼容、不改默认模式、不迁真实历史、不承诺容量。后续应签认 A/A 性能区间、真实低端 UI 及失败/回流后再提出独立切换。
3. 隐藏模式、已知旧玩法缺陷和奖励处置独立登记；不改变旧策略或现有资产。
