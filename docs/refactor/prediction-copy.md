# S3｜预测副本的边界与验证

固定旧行为来自相邻只读 `GTN-audit-source` 的 `0e233ac09f5f1802488981a897b0900b59b7fc7d`。历史离线试验只证明普通字符串日志可保留独立列表、完整前缀、顺序和 memo 行为。之后 `5c9fcf5`、`f8c2103` 单独接入可选原生复制。本文的历史次数和结论仍对应固定旧源码。 [当前副本实现](../../gtn/rules/card_state_copy.py)

## 当前调用与复制边界

- 房间和服务端训练的 `predict_hand` 各有缓存、授权和可见性入口；缓存命中不进入模拟。出牌预测在副本完成后才清理 `pending_response`、`pending_choice`、`pending_v2_ui`，再真实出牌、有限处理待决交互，并按状态与日志后缀取结果。旧 pending 可能与其他字段成环，仍需纳入复制。
- 反制为 baseline 和每个有效条目分别克隆并调用真实 `handle_response`。真实 1v1、2v2 的反制也在清除 pending 前模拟不反制一支，将伤害总量、首击及分段供 v2 反制。保留单独副本、顺序及上下文；改 UI 预测时须同时验真实结算。 [预测入口](../../gtn/rules/prediction.py)
- 副本维持原类型、同一 memo 和循环/跨字段别名。八个共享配置仍按引用访问 `v2_loadout`、`v2_ui_components`、`v2_tag_defs`、`v2_status_defs`、`v2_opening_event_defs`、`v2_event_hooks`、`allowed_card_ids`、`available_builtin_setup_card_ids`。牌定义仍动态查表；牌实例扩展、玩家回调和待决引用由各自副本持有。undo/redo 使用新 deque、保留条目引用。常规深复制还服务恢复及其他引擎用例。
- 日志保留整个前缀、可见屏障、代数和顺序。`GTN_RUST_RULES=1` 且扩展支持时，预测 memo 内至少 128 行的普通列表可尝试本机日志路径，仍需原 deepcopy 和列表/文本复制器、未登记该列表且原生后端接受内容。成功后登记同一 memo 并保活；其他情形走 Python 深复制。独立的 `GTN_NATIVE_CARD_COPY=1` 路径还要求 Linux CPython 3.12 与匹配 ABI。关于阶段、安全回退和真实预测验证，见现行测试。 [原生和回退断言](../../tests/test_native_card_state_copy.py)

## 历史冻结 A/A/B

只读 worker 加载已跟踪的官模，使用 Sand、出牌和反制合成输入。A1/A2 跑同一冻结原实现；B 在内存中替换一个 AST 调用，仅对普通 dict memo、至多 4096 个内置 str 的内置 list、且列表和元素未预填 memo 时用 `value.copy()`。覆盖超限、非内置类型、已有引用和可变值的 Python 回退，保留 CPython 私有 memo 保活。4096 是历史探针准入条件。单次 CPython 3.12.0 运行中 A1=A2=B，未做计时。

| 检查 | 实测及边界 |
|---|---|
| 2v2 Basic→Bubble | **8D→0D**。同一有效反制以对象和字典各列一次，1 baseline + 2 外层 + 2 内层 = **5 次引擎克隆**，共触及 6000 行源日志。首轮 A1 已测得 5；原断言把内层漏算为 3，校正后完整 A/A/B 通过。重复条目是夹具，不表示实际 payload 必然含重复，也不是模式的克隆上限。 |
| Sand、普通悬停和旧 pending | 两组 Sand（含真实结算对照，共 4 次克隆）；普通悬停含旧 pending，1 次克隆、1200 行。活引擎、定义、输入和分配器不变，同 seed 和空 RNG primitive tape；不是“所有预测都不使用 RNG”的承诺。 |
| 副本类、定义及对象图 | 11 个图样本覆盖三类引擎、历史 deque、回调、Mod 定义、跨 pending/custom vars 循环、日志及 memo 别名、异常容器回退。真实日志写入：可见前沿保护旧行，4096→4097 行、代数仍为 7；未发布的尾行就地合并，仍 4096 行、代数 7→8，原引擎两种情况下均未改。 |
| 结构计数，不是收益 | 每臂共 21 次引擎克隆，源日志计数 19503 行；B 中 14 次走候选（涉及 15392 条字符串引用），7 次回退。仍须逐行检查并复制列表引用；没有 A/A 耗时、相对收益、内存、端到端或浏览器数据，不能据此估算加速比。 |

在候选根复跑，9 秒是离线运行的控制预算。 [冻结探针](../../tests/compat/prediction-copy/compare_prediction_copy.py)

```bash
python -B tests/compat/prediction-copy/compare_prediction_copy.py
```

`47dd9b1` 移除 Infinite Fire 图样本后，现行探针覆盖 10 个图样本，精确核对 13 次进入候选、7 次回退。上表保留历史运行的原始结果。

## 扩围和撤回

变更共享字段或扩大副本场景前，比对合法历史、伪装反制、链式待决、日志重写、非空 RNG 轨迹、Mod、过界类型和老快照，核对状态、事件、失败顺序和各席受众。证明复制期间对源的锁/Worker 所有权，并独立验证所支持的运行环境。测热路径克隆数、日志规模、等待、RNG/规则和端到端，分冷暖并测回退；历史建议以 scoped-copy P95 收益超过 `max(15%, 2×A/A 相对差)` 且整体 P95 无可复现回退为扩围条件。报告样本、RSS 和 P50/P95/P99 能估计的范围。发生语义或性能差异时撤回对应的可选路径，保持原深复制及数据格式。

原逐入口源码定位、已退役本地训练模式和完整离线记录见 `git show fce053cd03e40c0db09070311be88acb1409881b:docs/refactor/prediction-copy.md`。
