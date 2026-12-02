# GTN 重构执行计划

在 `GTN-next` 的 `refactor/next` 分支持续推进。旧规则对照固定为相邻只读工作树 `GTN-audit-source` 的 `0e233ac09f5f1802488981a897b0900b59b7fc7d`。本地验证使用合成数据、临时 SQLite、临时回放和回环连接。推送、部署和生产数据操作由维护者另行授权。

## 当前重点

1. **共享对局规则。** 沿出牌、反制、回合和状态投影的实际入口收拢重复结算。训练场调用服务端 1v1 引擎。2v2 的共同规则以 1v1 为准，队友响应、四席目标等模式规则由各自入口明确提供。故事 Worker 继续走版本化内容及其独立验证。
2. **减小维护成本和仓库体积。** 优先拆出完整用例或规则，合并重复模块，清理没有调用或兼容义务的代码、资源与文档。新增模块或语言的收益按仓库跟踪字节、实际发布物和运行成本分别核对。
3. **继续渐进迁移。** Rust 可选路径已接入部分牌区操作、开局调度、回放快照和传输处理。按[架构与语言选择](architecture-rewrite.md)挑选下一条真实规则或数据路径。沿调用链比较算法、分配、转换、复制和发包。已有源与试验使用 `GTN_RUST_RULES` 选择运行路径。
4. **逐步缩小宿主职责。** Flask、Eventlet 和 SQLite 仍承担现有会话、对局与数据写入。先收拢事务和房间所有权，再验证连续结算、跨房间调度、重连及排空。

## 定向验证

| 改动 | 验收项和入口 |
|---|---|
| 规则、卡牌和模组 | 同输入、同 RNG、同动作顺序比对双席与四席的事件、私有视图和状态。参考[规则对照](rules-baseline.md)、[反制](shared-counter.md)、[原子目录](atomic-catalog.md)及[训练和故事](content-baseline.md)。 |
| UI、资源和通信 | 对照实际页面、宽窄布局、键鼠及触屏。通信核对 polling、WebSocket、断线补发、权限及回放。参考[画面对照](ui-baseline.md)、[触屏](browser-match.md)和[对局通信](team-wire.md)。 |
| 数据、发布和旧读器 | 核对事务、历史 ID、回放和对象同代，保留失败重试和旧记录读取。参考[旧库和发布树](release-tree.md)、[终局恢复](finish-recovery.md)及[新写回流](recovery-forward.md)。 |

```bash
python -B -X utf8 tests/compat/run_local_gates.py --list
python -B -X utf8 tests/compat/run_local_gates.py --only rule-oracle --only atomic-registry
```

按切片选择已安装工具和命中的[本地门禁](local-gates.md)。记录前后差分、测量条件、已覆盖入口和未测范围。CPU 或延迟收益用相同负载并计入基线波动。

## 待独立验证

- 最低支持浏览器、真实低端设备和脱敏历史数据由维护者确认。合成回归覆盖各自的输入与运行环境。
- 房间调度或宿主切换前，验证同房间串行、跨房间混合负载、排空、唯一写入者和旧读器接续。
- 观战及历史回放的可见字段继续沿用现行权限。可见性调整、玩法例外和奖励调整按各自证据确认。

## 历史记录

旧批次的测量、命令和结论可在 Git 历史中查阅。

```bash
git show b4fa74b:docs/refactor/plan.md
```
