# S5｜外置回放与反馈附件必须跟 SQLite 同代

这是**拒绝条件见证**，不是备份或恢复命令。[S0 双树金样](<data-baseline.md>)证明停写期间能复制 SQLite/WAL 和本地对象，并用旧读器恢复；[合成 SQLite 包](<recovery-pack.md>)进一步验逻辑清单与不覆盖目标。本轮用同一合成造数结构，补足两种提交边界时差和大小相同但字节不同的证据。没有修改运行路径、生产配置、历史库或保存格式。

| 合成场景 | 冻结与候选共同结果 |
|---|---|
| 停写时同代数据库与对象 | 新根中 1 个外置回放、1 个反馈附件均正确；旧读器还恢复内嵌回放、对局与附件归属、称号备份。原快照未被覆盖。 |
| 先留对象副本，旧写入口提交新回放和新附件，再抓 DB | SQLite 完整性和 FK 检查仍通过，但新 DB 有两个参照键不在旧副本。实际写入了未 checkpoint 的 WAL。 |
| 先抓 DB，旧保留作业删除过期实验回放，再复制对象 | 混代有 1 个缺件。旧保留代码在临时 live 上确实删了 1 条回放和文件；live 自己可读，其附件及保留状态未被覆盖。 |
| 用另一个同样 68 B 的合法 1×1 PNG 替代待检副本的合成附件 | 外键、文件存在、大小和回放检查仍通过；预先锚定的附件字节 SHA-256 识别差异。原 DB 字段不足以确定字节属于正确代次。 |

[回放写入先发布文件再插 DB](<../../gtn/storage/replay_core.py#L501-L525>)；[保留清理先提交删除再删除文件](<../../gtn/storage/replay_core.py#L801-L816>)。SQLite backup 不包围对象。[反馈写入](<../../gtn/application/feedback/feedback_attachments.py#L57-L107>)保存 MIME、大小、文件名和归属，不保存原内容摘要。[R2 等外部资产](<../../../GTN-architecture-audit/02-通信与数据.md>)并非同一套机制；不对云版本、ACL 和保留期作结论。

[探针](<../../tests/compat/object-epoch/check.py>)复用 S0 的无网络/无子进程、临时绝对 DB 路径、临时写入限制；没有任意输入路径或真实存储。保留期只在夹具定时边界固定，清理代码未改。CPython 3.12.0、SQLite 3.42.0，两树均退出 0，仅打印合成计数：

~~~bash
GTN-architecture-audit/scratch/runtime/Scripts/python.exe -I -X utf8 -B GTN-next/tests/compat/object-epoch/check.py --source oracle
GTN-architecture-audit/scratch/runtime/Scripts/python.exe -I -X utf8 -B GTN-next/tests/compat/object-epoch/check.py --source candidate
~~~

**切换前**：数据负责人须标记停止写入/删除的水位，或证明 DB 快照期间的对象版本仍可恢复；记录构建、版本和配置，核必需对象引用覆盖、大小、真实摘要与 owner/ACL。有些未关联附件仍需保留，不能按已关联集合直接清理。先恢复到新根，跑旧读器与清单逐项对账并演练保全快照后的新写。不能保证同代或有缺件时停止，不用旧备份覆盖新写。不凭合成例承诺真实 RTO/RPO、资源授权或切换。
