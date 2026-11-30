# S4 日志分片适配器合同（task-13）

**状态：仅独立适配器与行为对照，未接入入口，不代表 S4 门禁通过。** 只处理已经按接收方投影的旧版状态包；不改变日志生成、日志可见性、状态事件、客户端或持久化。

## 委托接口与所有权

```python
from gtn_transport.log_delivery import slice_state_log_for_recipient

slice_state_log_for_recipient(state, engine, recipient_key, force_full=force_full)
```

[适配器](<../../gtn/transport/log_delivery.py#L6-L44>) 返回 `None`，在原状态字典与原引擎上更新。应在原调用点使用新鲜投影的完整日志窗口，不要将上次发送的切片再次作为输入；保留原来的引擎实例、调用顺序与 `p:{sid}`、`spec:{sid}`、`owner:{sid}` 键。调用方仍负责授权、投影、同步和发送；本函数不判断受众。

- `log` 缺失、为空或不是 `list`：不改载荷、不建游标，即使显式 `force_full=True`。
- 非空列表：内部以 `max(0, int(log_start or 0))` 为起点，`total = start + len(log)`；写 `log_gen = int(engine._log_rewrite_generation or 0)`（缺省为 `0`）。`log_total` 由调用方持有，包括是否存在；适配器不会重算入包。
- 同引擎同键且旧游标的 `gen` 相同、`start <= total_sent <= total`、没有 `force_full` 时，只保留 `total_sent` 起的新行；跳过量非零才替换 `log` 列表、更新 `log_start`，原列表不做原地删改。老游标等于 `total` 时，发的是定位到末端的空增量。
- 首发、旧游标不在窗口、代数不同或 `force_full`：保留调用方给的整个窗口（不承诺完整历史）。处理后写回引擎 `_log_sent_totals[recipient_key] = {"total": total, "gen": generation}`，重连的新键、不同受众与新引擎各自记账。不主动清理旧键或改变代数。若引擎不允许创建游标属性，旧行为是已写 `log_gen`、不裁剪、不建游标；其它字段转换仍沿用旧行为。

## 冻结对照与未验证边界

固定 oracle `0e233ac09f5f1802488981a897b0900b59b7fc7d`；[旧 helper](<../../../GTN-audit-source/app.py#L21356-L21392>) 的实际调用包括[玩家广播](<../../../GTN-audit-source/app.py#L19102-L19108>)、[玩家直发](<../../../GTN-audit-source/app.py#L19381-L19406>)、[solo 发包](<../../../GTN-audit-source/app.py#L21414-L21418>)、[观战发包](<../../../GTN-audit-source/app.py#L22362-L22377>)；[显式全量请求](<../../../GTN-audit-source/app.py#L19593-L19624>)仍由原入口决定。引擎自己的[日志代数变化规则](<../../../GTN-audit-source/game_engine.py#L4060-L4088>)及另一路[本地 solo runner](<../../../GTN-audit-source/solo_local_runner.py#L583-L614>)不在此切片。

[行为对照](<../../tests/compat/delivery/test_log_delivery.py>) 用 Git 从本地冻结提交读取源码，只编译 AST 中唯一的顶层无装饰函数定义，不导入两边的应用入口。使用合成字典/普通文本，从新状态重复调用，比较两边的返回、完整载荷、游标状态和列表替换；覆盖无日志、首发、追加、无新增、截断和滚动窗口、同长度换代、强制发送完整窗口、双受众、重连键、独立新局、游标初始化和写属性失败。

```text
python -B -m unittest discover -s tests/compat/delivery -v
```

在候选仓库根目录执行；本地 Python 3.12.0、Git 2.56.0，6 项通过，未启动应用、联网或读取线上/真实玩家数据。测试需要相邻冻结仓库，本地 Git 使用 `--no-lazy-fetch` 防止缺少对象时拉取。

只读核对 [客户端正常 merge](<../../../GTN-audit-source/static/js/game.js#L6481-L6509>)：累积为空、代数变化、窗口起点超过累积末端或 `total` 回缩时用整个窗口替换，否则跳过重叠前缀追加尾部。`force_full` 不是线上字段，不能保证客户端重置。接收方游标表示**准备发到哪里**，不是 ACK。没有加入缺包、乱序、重发或对局识别逻辑；Socket.IO、真实重连/切局、会话授权顺序、浏览器合并及渲染、旧端、长局负载、真实历史均未运行验证。

## 风险与回退

接入时如果误用已裁剪状态、跨局复用引擎游标、替换接收方键或改变发送顺序，可能产生缺行或重复。由主任务维护者在对应门禁后接入并保留旧 helper 默认路径。若新旧比较出现载荷/游标不符或正常路径日志异常，撤销委托回原 helper；不改授权，不迁移或重置数据库。本切片尚未接线，当前回退只需不采用本适配器。