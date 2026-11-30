# S3｜预测副本复制：证据和上线门禁

**结论：不接入运行，不增加开关。** 固定真值为相邻只读工作树的官方 main `0e233ac09f5f1802488981a897b0900b59b7fc7d`；本切片只加离线探针和此报告。可局部排除的是：对确定为内置 `list[str]` 的日志，逐元素通用深拷贝没有复制字符串内容的作用；**必须仍复制列表、保留完整前缀和原顺序**。尚无相对 A/A 噪声的耗时收益，不能称为性能优化，也不能据此省掉任意分支或其他字段。

## 实际执行链

| 路径 | 副本和行为边界 |
|---|---|
| 房间／服务端训练悬停 | [房间 `predict_hand` 路由及两支锁/缓存](<../../../GTN-audit-source/app.py#L38250-L38357>)最多取 12 项；房间、服务端训练各自使用旧缓存和可见性入口。命中不进入模拟。此处不改缓存键、授权、回包或锁。 |
| 本地训练 | [本地训练命令 `predict_hand`](<../../../GTN-audit-source/solo_local_runner.py#L723-L752>)单独限 12 项，只调用本地引擎自己的手牌预测；本次用 CPython，不是浏览器 Worker 实测。 |
| 出牌预测 | [`simulate_card_play_prediction`](<../../../GTN-audit-source/game_engine.py#L10821-L10912>)先验证玩家/手牌和隐藏过滤读取，通常一份副本。副本完成后才将 `pending_response`、`pending_choice`、`pending_v2_ui` 三个顶层槽置空；按派生类签名出牌，随后[有限驱动待决交互](<../../../GTN-audit-source/game_engine.py#L10680-L10741>)，按[日志后缀与状态前后差](<../../../GTN-audit-source/game_engine.py#L10743-L10781>)取结果。不能提前丢弃旧 pending 副本：字段可被其他状态引用，且反制走另一入口。 |
| 待反制预测 | [房间 payload](<../../../GTN-audit-source/app.py#L21559-L21605>)和[本地训练 payload](<../../../GTN-audit-source/solo_local_runner.py#L497-L531>)都用 [`build_response_damage_prediction`](<../../../GTN-audit-source/game_engine.py#L10914-L10940>)；baseline 加每个可转成整数的条目，各自[克隆并调用真实 `handle_response`](<../../../GTN-audit-source/game_engine.py#L10593-L10654>)。无待决直接返回；baseline 独自驱动后续交互并产生 outcome。伪装分支可另加[一份引擎副本和一次待决字典复制](<../../../GTN-audit-source/game_engine.py#L2567-L2580>)，本次未跑。 |
| 真实结算依赖 | 1v1 和 2v2 实际反制都会在清除 pending 前另跑一次不反制模拟：[1v1](<../../../GTN-audit-source/game_engine.py#L10373-L10389>)、[2v2](<../../../GTN-audit-source/game_engine_2v2.py#L884-L923>)。其总伤、首击和分段值进入 [v2 反制上下文](<../../../GTN-audit-source/game_engine.py#L10942-L10970>)。不是 UI 专用冗余，不可仅凭反制输出相等去重、重用 baseline、跳过或改顺序。 |

### 复制项及可证明的边界

| 项 | 证据 / 处置 |
|---|---|
| 八个已共享的配置字段 | [原 `__deepcopy__`](<../../../GTN-audit-source/game_engine.py#L1082-L1111>)按引用共享 `v2_loadout`、`v2_ui_components`、`v2_tag_defs`、`v2_status_defs`、`v2_opening_event_defs`、`v2_event_hooks`、`allowed_card_ids`、`available_builtin_setup_card_ids`；其中含可变容器，“共享”不是新承诺“全局冻结”。[`CardInstance.card_def`](<../../../GTN-audit-source/cards.py#L328-L334>)的定义动态查全局表；`custom_vars` 才在每个实例上。不要复制或缓存替代旧定义读取、变更字段的所有权，或跨规则版本复用。 |
| 已浅拷贝的历史 | 同一复制函数对 undo/redo deque 的处理等同于新 deque、旧条目共享；不是逐条重复制。复制入口还服务[旧服务器存档恢复](<../../../GTN-audit-source/app.py#L21037-L21063>)、[本地训练恢复](<../../../GTN-audit-source/solo_local_runner.py#L346-L375>)和[装备销毁预判](<../../../GTN-audit-source/game_engine.py#L10212-L10244>)，不能把全局 `__deepcopy__` 当悬停专用捷径。 |
| 玩家、牌、可变扩展状态 | 必须保留同一个 memo 和子类；先登记副本再向下复制。牌、待决、自定义容器可成环或跨字段别名；不可分批各建 memo 或浅拷贝。末尾[重绑四种玩家回调](<../../../GTN-audit-source/game_engine.py#L4945-L4950>)，且 [Infinite Fire 玩家反指引擎](<../../../GTN-audit-source/game_engine_urf.py#L122-L168>)必须改指副本。 |
| 完整日志列表 | [日志写入/代数](<../../../GTN-audit-source/game_engine.py#L4060-L4088>)、[可见前沿及尾部合并](<../../../GTN-audit-source/game_engine.py#L4133-L4193>)、[块压缩](<../../../GTN-audit-source/game_engine.py#L4752-L4875>)都依赖现存行和边界。两条预测记录 `log_start = len(sim.log)` 后还读日志，因此不能换成空表/最近几行/原表别名。服务器训练有[独立长度与 floor 校正](<../../../GTN-audit-source/app.py#L21158-L21170>)，[本地训练上限是 1200](<../../../GTN-audit-source/solo_local_runner.py#L31-L36>)并[校正已有位置](<../../../GTN-audit-source/solo_local_runner.py#L635-L642>)，不代表所有模式、旧恢复或所有反制分支的硬上界。 |
| 其他似乎与预测无关的字段 | 传输送达游标等不是已证明等价的跳过项；可能带进共同的复制、保存和别名图，未测每类字段/被跳过引用的私有状态差分，也没观测到各自占比。保持原样。 |

## 短探针：固定源结构及行为，不是跑分

[探针](<../../tests/compat/prediction-copy/compare_prediction_copy.py>)重用[已签认的 Sand 场景](<../../tests/compat/prediction/scenario.py#L24-L143>)及[只读 worker 的审计/净环境](<../../tests/compat/rules/compare.py#L28-L60>)；使用冻结源 tracked mod（拒绝未跟踪的 `.json`/`.gtnmod`），不读玩家存档、不启动 Flask 或浏览器。只在离线进程内 AST 替换一个 `copy.deepcopy(value, memo)` 调用；A1/A2 为原方法，B 仅对普通 dict memo、内置 list、最多 4096 个内置 str、且列表/元素未在 memo 中采用 `value.copy()` + 原 memo/保活语义。长度是探针保守阈值，不是运行上限；对超长、非内置类型、可变元素、在先引用/预填 memo 保留原实现。除了保留列表别名，还保留 CPython memo 的 keep-alive 记录；这项私有实现依赖本身是运行门禁。

**已实测：固定源 CPython 3.12.0，结构及行为断言 A1 = A2 = B（单次协调运行，未计时）。** A1/A2 是同一固定源的原实现；B 是进程内候选，不是下一代仓或发布包的运行路径。

| 检查 | 实测及边界 |
|---|---|
| 2v2 Basic→Bubble | **8D→0D**。同一有效反制以对象和字典各列一次，1 baseline + 2 外层 + 2 内层 = **5 次引擎克隆**，共触及 6000 行源日志。首轮 A1 已测得 5；原断言把内层漏算为 3，校正后完整 A/A/B 通过。重复条目是夹具，不表示实际 payload 必然含重复，也不是模式的克隆上限。 |
| Sand、普通悬停和旧 pending | 两组 Sand（含真实结算对照，共 4 次克隆）；普通悬停含旧 pending，1 次克隆、1200 行。活引擎、定义、输入和分配器不变，同 seed 和空 RNG primitive tape；不是“所有预测都不使用 RNG”的承诺。 |
| 副本类、定义及对象图 | 11 个图样本覆盖三类引擎、历史 deque、回调、Mod 定义、跨 pending/custom vars 循环、日志及 memo 别名、异常容器回退。真实日志写入：可见前沿保护旧行，4096→4097 行、代数仍为 7；未发布的尾行就地合并，仍 4096 行、代数 7→8，原引擎两种情况下均未改。 |
| 结构计数，不是收益 | 每臂共 21 次引擎克隆，源日志计数 19503 行；B 中 14 次走候选（涉及 15392 条字符串引用），7 次回退。仍须逐行检查并复制列表引用；没有 A/A 耗时、相对收益、内存、端到端或浏览器数据，不能据此估算加速比。 |

复跑（从下一代仓根；离线窗口、9 秒内部总预算、单 worker）：

~~~bash
python -B tests/compat/prediction-copy/compare_prediction_copy.py
~~~

## 新开关前的硬门槛（未满足）

1. **等价、容量和所有权**：固定版本的跨轮次完整碰撞场景要扩到合法历史、伪装反制、链式待决、相同长度日志重写、含非空 RNG 调用顺序/值、MOD/过界类型/老快照；同一输入/时间线/seed，逐步保留 RNG 与分配器、状态图、事件/错误/日志及各席应见输出。捕获或证明“检查→复制”期间拥有副本源状态的一致读取权；该测试只单线程，不能代替真实锁/Worker 证明。CPython 和已支持的训练 Worker/Pyodide 都须使用实际载荷单独验证。若依赖私有 memo 协议且不能证明兼容，保留旧调用。
2. **只测量实际热点**：先确认真实请求的命中率、每次克隆数量、区域卡牌/日志长度分布、分支/等待开销；分别测复制、整体预测及端到端，含零/小/1200/4096/超限、1v1/2v2、冷暖和不满足条件的回退支。预先登记 A/A 基线与尾数阈值，建议候选 scoped-copy P95 降幅超过 `max(15%, 2×A/A 相对差)` 且端到端 P95/独立 Worker 没有可重复回退；同时报告 RSS、P50/P99、样本和不足。每行 guard 可能吃掉全部收益，尤其是短日志；词法计数不是时间。
3. **保持现状与回退**：独立评审后才提议默认关闭、仅在验证过的预测调用窗口启用；不要替换所有 `__deepcopy__` 用途。任何可见性、规则、事件、RNG、类型或性能门禁差异即撤回。应由维护者控制开关/退回原复制；本次没有开关、部署、持久化或格式迁移。
