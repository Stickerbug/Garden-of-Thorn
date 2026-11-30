# S0｜Sand 服务端出牌预测基线

冻结 Oracle：v0.5.17，`0e233ac09f5f1802488981a897b0900b59b7fc7d`。旧 `test_client_prediction_applies_armor_before_nazar` 仍搜已删除的 JS 预测函数，失败为 `ValueError: substring not found`；不是伤害规则失败。只替换[该断言](<../../tests/test_damage_reduction_order.py#L115>)，其余八个测试的用例和断言不变。独立运行也先装载随版本发布的牌与状态声明（如 Nazar 别名），不依赖其他测试顺序。

[合成用例](<../../tests/compat/prediction/scenario.py#L37>) 从同一 1v1 行动阶段快照出发：己方可见、能付费的 Sand（3D×4，威力 8 只加首段），显式选对方，两席装备区为空，对方无反制牌。分别执行 [`simulate_card_play_prediction`](<../../game_engine.py#L10821>) 与 [`play_card`](<../../game_engine.py#L9991>)；真实分支检查四段记录、生命/护甲/Nazar、付费和入弃牌堆。预测后比较原引擎和牌定义的内存快照、选择参数、随机状态与实例 ID 计数器；全局 RNG 的 `random`/`getrandbits` 调用均为 0。

| 两树相同 | 真实各段 | 预测 `damage_parts` / 总伤害 | 对方结算后 H / 护甲 / Nazar |
|---|---|---|---|
| 护甲 3、Nazar 1 | `[1, 0, 0, 0]` | `[1]` / 1 | 99 / 3 / 1 |
| 无护甲、无 Nazar | `[11, 3, 3, 3]` | `[11, 3, 3, 3]` / 20 | 80 / 0 / 0 |

首段 11 先扣 3 护甲，Nazar 处理的是 8，不到消耗门槛 10；其余三段被护甲全挡。保留旧口径：预测不列零伤害段，也不提供护甲/Nazar 差值；预测资源只计效果（0E），真实出牌扣 2E（30→28）。这些不是规则偏差。

## 实测

在候选仓库根目录，Windows / CPython 3.12.0：

~~~bash
python -B tests/compat/prediction/check.py --suite oracle
python -B tests/compat/prediction/check.py --suite candidate
python -B tests/compat/prediction/check.py
~~~

按顺序退出 **1 / 0 / 0**：冻结 9 个测试中只有上述旧断言报错，候选 9/9，通过的差分命令在两个独立子进程中确认 2 个用例的预测载荷和真实结算相同。[运行器](<../../tests/compat/prediction/check.py>) 校验 Oracle 提交和工作树，并复用 S0 规则门禁的最小环境与只读 audit hook（拒绝文件写入、SQLite、socket 和子进程）。仅本地合成，无服务、历史数据或生产接触。不验证 Socket.IO 接线、浏览器渲染、真实计时或装备/反制交互；未改生产规则。
