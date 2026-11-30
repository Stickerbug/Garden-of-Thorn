# S5｜合成 SQLite 恢复包（未切换持久化）

在 [S0 合成存储基准](<data-baseline.md>)之后新增可独立调用的 SQLite 验证接缝。只使用调用方在隔离临时根中新建的合成数据；不接入应用、迁移、部署或恢复 CLI，不修改 schema、数据写入入口或原读取器。本切片没有验收生产恢复、增量回流或整个 S5。

## 边界与失败处理

- [`synthetic_sqlite_workspace`](<../../gtn/storage/synthetic_sqlite_pack.py#L271-L278>) 在调用者指定的本地测试目录下创建新的随机子根，退出时清理。调用者只能在这个子根中创建所需合成源；不要导入真实库或把包当作公开输入。检查规范路径、常规文件与链接数是防误用护栏，不能判断数据的来源，也不抵御能并发改动该目录的进程。
- [`capture`](<../../gtn/storage/synthetic_sqlite_pack.py#L221-L238>) 使用标准库 `sqlite3.Connection.backup` 写入新建包目录，不复制主库文件充当快照。已有 WAL/SHM 配对时以 `mode=ro` 读取已提交的 WAL 记录；调用方须保持这对文件可用。本用例不在备份期间写入或切换日志模式。无 sidecar 源必须保持静止，以 `mode=ro&immutable=1` 打开，避免为关闭的 WAL 库创建 sidecar。源主库和 WAL 不被写入或被此操作 checkpoint；普通 WAL 读可能使用 SHM 的读标记和锁。有 rollback journal、不完整/异常的 WAL/SHM 配对、SQLite 返回 busy/locked 或完整性不通过时拒绝，清理未完成的包。这里的 SQLite online backup 是本机 API，不联网。
- 包恰有 `snapshot.sqlite3` 与 `manifest.json` 两份常规文件。格式为 `gtn-synthetic-sqlite-pack-v1`：[清单生成](<../../gtn/storage/synthetic_sqlite_pack.py#L55-L128>)使用排序、紧凑的 UTF-8 JSON（末尾一个 LF），不写路径、时间或原始行。它记录 SQLite 文件长度和 SHA-256；DDL、列和外键的 schema 哈希；`user_version` 和 `application_id`；`integrity_check=ok`、外键检查零行；每表行数、逻辑行多重集和声明主键多重集的 SHA-256；以及排序后的 `sqlite_sequence` 水位。BLOB 使用字节长度和哈希，REAL 使用十六进制表示，与 INTEGER、TEXT、NULL 分别编码；保留重复行及复合主键顺序。清单不等于签名，页布局不同的逻辑等价库不必有相同的文件哈希。
- [`verify` / `restore_new`](<../../gtn/storage/synthetic_sqlite_pack.py#L240-L268>) 拒绝缺件、多文件、sidecar、文件哈希或逻辑清单不符的包。恢复时先把两件复制到同一隔离根的私有暂存目录，并在发布前用只读连接验证**暂存副本**。只接受简单的 `.sqlite3` 文件名；目标和 SQLite sidecar 必须不存在。用同文件系统的硬链接原子发布，已存在的目标（含竞争者先创建的文件）不会被替换，不支持硬链接时失败，不降级成普通复制或覆盖。发布前的失败不留下目标；如果文件系统在成功发布后阻止暂存清理，可能已经存在完整的目标，不能把错误当作回滚。退回时只丢弃隔离根；不把当前库指向旧快照。

## 复现与证据

从同时包含候选、固定 Oracle（官方提交 `0e233ac09f5f1802488981a897b0900b59b7fc7d`）和审计目录的父目录运行：

```bash
git --no-optional-locks -C GTN-audit-source rev-parse HEAD
GTN-architecture-audit/scratch/runtime/Scripts/python.exe -I -B GTN-next/tests/compat/recovery/check_synthetic_sqlite_pack.py --source oracle
GTN-architecture-audit/scratch/runtime/Scripts/python.exe -I -B GTN-next/tests/compat/recovery/check_synthetic_sqlite_pack.py --source candidate
```

[独立测试运行器](<../../tests/compat/recovery/check_synthetic_sqlite_pack.py>)只接收两个固定工作树选项，而不是数据库路径。每次运行分配独立临时目录，每项测试使用其下独立子根；清空继承环境，基于 Python 审计事件拒绝联网、子进程、越界连接及已覆盖的写操作（不是 OS 沙箱）。用 [S0 固定清单](<../../tests/compat/data/oracle_manifest.json>) 对照实际应用读取入口，没有更新金样。Windows / Python 3.12.0 / SQLite 3.42.0，最终两套并行运行：固定 Oracle 7 项通过（2.848 秒），候选 7 项通过（2.718 秒），均退出 0。原 [S0 运行器](<../../tests/compat/data/snapshot_restore.py>)另行复跑，两份工作树各 1 次 `PASS`，命令用时 6.760/5.533 秒（Oracle/候选）；逻辑清单仍为 `2dedc2bdbcf6aaa0d658a83a59682ee8d18277a875c49d1f4880de95106fee9a`。

| 核验 | 两份工作树的结果 |
|---|---|
| WAL 与序列 | 只复制主库为银行余额 `23`，含已提交 WAL 的包恢复为 `29`；原主库/WAL 字节未变。已删 `matches.id=3` 之后仍由原应用写入口在恢复副本生成 `4`，归档未变。 |
| 兼容读取 | 比对 S0 的 SQLite 逻辑 schema、行和序列；实际账号/验证、资产与称号、故事、内嵌回放封包和指纹与金样一致。 |
| 后置写入 | 原库随后提交余额 `31`、另一个对局及附件。恢复不包含这些后置写入；原库、WAL 和合成附件文件字节未变，后置记录仍在原库。 |
| 失败与重试 | 缺件/多件、坏 JSON、未知版本、字节损坏、匹配文件哈希但完整性失败、混代逻辑清单、外键失败和不完整源 sidecar 均拒绝；越界、链接源、已有目标/sidecar 和发布竞争不覆盖；清理失败的未发布包/暂存，合法重试通过。 |

## 未覆盖及停止条件

仅 SQLite；SQLite 内的外置对象引用作为普通记录保留，**不**归档或恢复外置回放、反馈附件、称号 gzip、Mod 内容、对象存储的版本/ACL 等。无真实历史样本、生产目录、线上服务或真实凭据；不测试跨组件一致性、长期并发、断电后的持久性、保留策略或生产 RTO。不回放或合并快照之后的写入，也不建议拿旧快照替换当前代。若清单、旧读器或后置写入保全有差异，停止此切片，不切流、不放宽金样；数据负责人须另行批准历史样本、同代对象验证和增量保全方案。
