# S0 历史存储基准：合成 SQLite/WAL 与同代对象恢复

**结论：合成恢复和 Oracle/候选对照通过；历史数据迁移与上线回退未验收。** 固定只读 Oracle 为相邻工作树的官方提交 `0e233ac09f5f1802488981a897b0900b59b7fc7d`；本次候选为 `refactor/next`，HEAD 同提交。未改持久化实现。范围见[执行台账](<plan.md#L7-L19>)和[通信与数据审计](<../../../GTN-architecture-audit/02-通信与数据.md#L54-L79>)。

## 复现

从同时包含两份工作树和审计目录的父目录，用已存在的隔离审计解释器（本次 Windows，Python 3.12.0 / SQLite 3.42.0）运行：

```bash
git --no-optional-locks -C GTN-audit-source rev-parse HEAD
git --no-optional-locks -C GTN-next rev-parse HEAD
git --no-optional-locks -C GTN-next branch --show-current
GTN-architecture-audit/scratch/runtime/Scripts/python.exe -I -B GTN-next/tests/compat/data/snapshot_restore.py --source oracle
GTN-architecture-audit/scratch/runtime/Scripts/python.exe -I -B GTN-next/tests/compat/data/snapshot_restore.py --source candidate
```

两个命令各自新建和清理临时根，各自通过实际读取器恢复后才与[固定 Oracle 清单](<../../tests/compat/data/oracle_manifest.json>)逐项对比，分别退出 `0`、输出 `PASS`。可给任一命令加 `--details` 打印逻辑清单。最初连续两次 Oracle（A/A）及一次候选（A/B）清单相同；固化后用上述两个命令复验通过。固定清单不由运行器自动更新；差异应查明归因，不能仅因候选改变而覆盖金样。

[运行器](<../../tests/compat/data/snapshot_restore.py>)校验主要持久化模块来自所选工作树，不启动应用或服务，不运行部署／迁移 CLI。清空继承环境后仅配置临时根；`-I -B` 不在只读源码树写缓存。本地 CPython 审计钩子拒绝网络（含回环）、子进程、越界写及越界 SQLite 打开，四类合成审计事件均被拒绝；这是测试工作负载的防误用护栏，不是 OS 级沙箱。每次在授权测试目录下分配唯一 `.s0-snapshot-*`，其中 `live`、`snapshot`、`restored` 三根均各有独立 DB、反馈附件、回放对象与称号备份路径；没有复用真实数据或访问生产、外网。

## 可重复结果

| 核验 | 两份工作树的实际结果 |
|---|---|
| Schema、记录、版本 | WAL，`foreign_keys=1`，`quick_check=ok`，`foreign_key_check` 0 行；`user_version=0`、`application_id=0`。DDL、列/主键信息与外键清单的 SHA-256 为 `4c311b84f0f0230310cd1cf38240d019266ce35c390bdb77c6a1dfcb9742f033`。120 个业务表、149 个显式索引、79 个自动索引、无视图／触发器。29 个非空表逐表比较行数和行内容哈希；`sqlite_sequence` 单独逐表比较。 |
| WAL 与恢复水位 | 故事银行余额先为 `23`；保留打开的连接且不再次 checkpoint，提交 `29`。只复制主库读到 `23`，`Connection.backup` 的恢复副本读到 `29`。存量最大 `matches.id=2`，已删除的 `id=3` 仍为序列高水位，恢复副本的原有写入口生成 `id=4`。 |
| 账号与资产 | 用户 ID `1/2`、玩家 ID `704A82/704A83`、用户名查找键不变；默认 scrypt 和合成旧 PBKDF2 的存储哈希均保留字节指纹，原验证器正确密码通过、错密拒绝，未导出哈希原文。免费荆露 `37`、旧付费 `0`、金露 `11`；旧 `+250/-120` 流水保留，旧转换收据为 `250 // 100 = 2`。称号持有 `2` 份／装备 `1` 份，当前修订 `2`。 |
| 故事、历史与归属 | 活动单人 run 状态版 `2`、动作序号 `1`、手存槽 `0`/来源版 `2`，通关进度、银行和旧内容版的弃局历史可读，历史路线和牌组保留；非所有者读取动作／旧历史为空。两局匹配的历史与参与者 ID、回放元数据、Mod 引用均对得上。 |
| 回放及依赖 | 对局 `1/2` 对应两条回放；分别为 `428` 字节外置对象和 `436` 字节内嵌 blob。核 `GTNRPL1` 下载封包、压缩字节、解压 JSON 的独立 SHA-256、外置键的压缩内容指纹、回放时间线、卡定义／合成社区 Mod 依赖内容哈希和 holds。 |
| 反馈附件与称号备份 | 一条反馈、状态记录及一份 `68` 字节 PNG（SHA-256 `9415e46de451e21f5e2ab75d7700267c24cb851e97851a5fc00b883b1fbc5722`）一致；核对上传者、issue、回放引用、token、MIME、文件大小和读取器返回的路径。两份修订与一份每日称号 gzip 的解压内容哈希匹配相应 SQLite 版本；附件 SHA 是测试清单计算值，不是旧 DB 字段。 |

逻辑清单 SHA-256：`2dedc2bdbcf6aaa0d658a83a59682ee8d18277a875c49d1f4880de95106fee9a`。实际入口为 [DB 初始化](<../../db.py#L1058>)、[账号验证](<../../db.py#L8264>)、[旧付费露迁移](<../../db.py#L5961-L6021>)、[故事动作写入](<../../db.py#L5150>)、[对局写入](<../../db.py#L15448>)、[回放封包读取](<../../gtn/storage/replay_core.py#L1322>)、[附件读取](<../../gtn/application/feedback/feedback_attachments.py#L165>)。用[合成写入](<../../tests/compat/data/synthetic_fixture.py>)固定应用时钟、随机标识输入与密码盐；只有现时写接口无法生成的旧付费流水／旧哈希格式直接准备。由[读取校验](<../../tests/compat/data/synthetic_readers.py>)核对引用和内容，[快照辅助](<../../tests/compat/data/snapshot_support.py>)以稳定 JSON 排序比较关系表行多重集，BLOB 按长度和字节哈希比较，不对故事动作、回放或清单中有序数组重排。表数是直接 `init_db` 加已触发功能的合成库，不是审计里的完整应用启动／扩展库（各为 123／161 表）。

复制期间无其他写入者。在线备份 SQLite 后复制同代对象，再将已归档 DB 与对象复制到新根，在打开读取器前逐文件比较实际字节长度和 SHA-256；读取器不改变逻辑数据和外置对象。候选／Oracle 的跨运行清单比较逻辑内容，不比较 SQLite 页布局或 gzip 文件头中可能变动的时间／临时文件名。归档后 live 另写银行 `31`、一条新对局和一份新附件；恢复只含归档代，后置写仍在 live，不声称已回流。恢复副本的写入探针也不改变归档。

## 缺项、回退条件

- 未提供获授权、可脱敏的人工历史样本；未核生产库目录／历史孤儿或重键，不能用本夹具替代。未覆盖的类别包括真实旧账号／旧 Mod 及回放播放、R2 对象版本与 ACL、故事跨规则代／合作与本地 checkpoint、实际支付与排行及其它账本／成就、长期并发写入时 DB 和对象的一致性。这里的旧密码格式、历史流水、旧故事版本和内嵌回放均为独立合成样本。
- 未验证真实旧库反复升级、切换后增量回流／无损回退，或部署环境的备份、保留及恢复时间。这个点时恢复试验主动排除快照之后的写入，不能照搬为线上整库回拷方案。后续 S5 须由维护者／数据负责人另批授权样本及同代清单，并实测失败重跑与增量保全。
- 若 schema、关系键、水位、账本、对象哈希或原读取器不一致，停止对应切片，不切换读写、不更新金样掩盖差异，保留现行路径。此次仅新增测试和本文，撤回不涉及数据变更。
