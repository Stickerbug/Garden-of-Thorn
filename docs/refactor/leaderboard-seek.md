# S5｜榜单页优先的称号偏好读试验

## 范围、假设与对照

- task-31 依赖已撤回的 [task-21](<leaderboard-batch.md>)。只写本报告及 [隔离探针](<../../tests/compat/leaderboard-seek/probe.py>) 所在目录；不改应用、schema、索引、统计、排名、缓存、分页协议或读写一致性。固定 oracle 为 [0e233ac09f5f1802488981a897b0900b59b7fc7d](<../../../GTN-audit-source/db.py#L8091>)，GTN-next 是候选。
- 对比 [榜单 reader](<../../db.py#L8091>) 已取出的 0–100 个排名行；这里的“页”只指当前调用已有的有限名单（实测 top-N），并非新建 OFFSET/keyset 接口。只替换试验进程内的 [逐人偏好读取](<../../db.py#L9887>)，保留原装备、称号解析和列表 payload；空页/单行走原行为。榜单排序与原事务边界不参与替换。
- 仅试一个 SQL 形状：以本页绑定 ID 的 VALUES 关系为外层，CROSS JOIN 按 user_title_preferences 的 INTEGER PRIMARY KEY 逐个 seek，再查拥有量及称号主键。不迭代目录候选，不以改变 schema 或缓存掩盖成本。选 VALUES 而非可被重排的目录 IN join，是为能从计划确认每次查找由本页 ID 驱动。有符号整数（含 0/负值）与旧偏好查找同样合法。

## 事先登记的门禁

1. 先核对冻结 oracle A/A 与旧 reader；四臂对照为旧 A/B、未改候选、只在测试进程内替换偏好读取的 seek。沿用 [既有行为夹具](<../../tests/compat/leaderboard/fixture.py>) 与锚点：排名 ties/门槛、缺省/赛季/总榜、封禁/注销、NULL、主题/渐变/坏 AST、无装备偏好、失效/未拥有/零数量称号、装备顺序/重复、非正 ID、空页、单行、跨季归档/快照。完整有序 JSON（含类型）与提交后全库逻辑摘要一致；除偏好 SELECT 外 SQL 轨迹逐条相同，常态 query_only，往季 BEGIN/COMMIT 不动。另用两个本地 WAL 连接定序交错，在两次逐用户 SELECT 之间、及一条页优先 SELECT 仍在读取时分别提交成对偏好变更，核对可见结果。即使常态等价，也不能把旧逐语句观察改成统一快照。
2. 定量矩阵：10k 用户 × 无偏好/部分偏好/全部偏好 × top 2/10/50/100，另有审计稀疏 total50 min=5、满称号 season50 min=8 及 total1 对照。部分库按 user_id mod 17 分组，0–4 为有效偏好、5–7 为已拥有但禁用的称号、8–10 为不存在的段、11–16 无偏好；0–8 有装备。全量统计完整调用 SELECT、SQLite VM 计数及实际偏好查询计划。多行页必须减少 SELECT 且确认 VALUES → 偏好 PK → 库存复合键 → 目录主键；所有多行规模/密度组的 VM 严格减少才叫稳健减工（旧门禁至少不增加）；单行 SQL/VM 必须相同。若任何一组失败，不调松门禁或另试实现。
3. 暖本地时间组事先定为稀疏 2/审计 50、部分 10/50、满称号 1/2/50/100、满称号 season50。旧 A/A 与两候选各分支四轮轮换顺序，每组每轮 10 次预热 + 32 次样本，P50/P95/P99（后者只参考）。量完整调用含连接、排名、装备和样式解析，不含埋点或断言。沿用 [非退阈值](<leaderboard-batch.md#L14>)：P50/P95 各 ≤ max(旧 A、旧 B、未改候选) × (1 + max(10%, 2×|旧 A−旧 B|/旧 A))，A/A 噪声内不报提速。单写者交错只属语义见证，不混入时间数据。全部数据与 WAL 都是临时合成副本，无生产、玩家数据或浏览器。

## 实测与决策

### 结论：不接入

- **双 WAL 连接见证了可观察的语义差异。** 当前赛季无显式读事务时，写者在旧路径两次偏好 SELECT 之间一次提交，榜单样式读到 `[ink-night, prism-first]`（旧、新）；在页 seek 的 SELECT 已开始、下一行还未消费时提交，读到 `[ink-night, prism-dusk]`（旧、旧）。新读均看到 `[prism-first, prism-first]`，两次写者均为一次 `BEGIN`/`COMMIT`。读者没有增加显式事务；差异来自两条旧语句与一条试验语句的 SQLite 快照边界。这里验证的是实际偏好字段的交错读取，不是生产事件，也不把新快照视为旧行为的修复。
- 查询计划通过，但 **VM 减工门禁失败**：14 个多行组有 5 组增加，另外 9 组小幅下降。减 SELECT 不能证明完整调用减工，也没有改动排名读取。
- 因结构工作量与交错可见性均不满足准入，**未启动时钟**，P50/P95/P99 无样本，不宣称提速或非退。保留的探针只复放确定性证据，无长时计时入口。不采用试验、不连接 [运行时榜单](<../../db.py#L8091>)、不添加开关/索引/事务；无需运行时回退。

### 不交错的合同

四臂为冻结旧 A、同一 oracle 的旧 B、未改候选、仅测试进程内 seek。10 个小合同和 15 个工作组的完整有序 JSON（含字段和值类型）均相同；旧 A/B/未改候选的整条 SQL 轨迹及 VM 计数一致。试验仅变更多行的偏好 SELECT；空榜仍 2 SELECT，单行仍 4；总榜/赛季当前样例由 12/13 降至 4，有符号 ID 样例 14→4。往季两例各 18→8，保持原排名/装备/写语句顺序与 `BEGIN`/`COMMIT`，另用独立连接核对提交后的全库逻辑摘要。常态合成副本 `query_only`。

[WAL 见证](<../../tests/compat/leaderboard-seek/wal_witness.py#L14>) 从同一合成库各复制一份，用真实旧读取函数及同一 [seek SQL 与样式投影](<../../tests/compat/leaderboard-seek/seek.py#L23>)。在用户 1、3 的两次偏好读取间定序，更新两人已拥有的启用称号 `prism` 的偏好段。该隔离见证针对常态读取，不覆盖所有生产交错或跨季写事务。

### 实际计划和总工作量

在 Windows 11（10.0.26300）、Python 3.12.0、SQLite 3.42.0 上，每组 10,000 合成用户，同一份 checkpoint 后的模板独立复制。`set_progress_handler(..., 1)` 统计完整榜单 reader 的 SQLite VM 工作，不将 `EXPLAIN QUERY PLAN` 纳入计数。旧查询单人直接 `SEARCH p USING INTEGER PRIMARY KEY (rowid=?)`，再查 `ut` 拥有表复合键与 `c` 目录主键。seek 的实际计划示例（满配总榜 top50）：

```text
CO-ROUTINE page
SCAN 50 CONSTANT ROWS
SCAN page
SEARCH p USING INTEGER PRIMARY KEY (rowid=?)
SEARCH ut USING INDEX sqlite_autoindex_user_titles_1 (user_id=? AND title_id=?)
SEARCH c USING INDEX sqlite_autoindex_title_catalog_1 (title_id=?)
```

各组都确认查询从当页 ID 出发，没有目录扫描。下表单元格为旧 A（与旧 B/未改候选相同）→seek，差值为 seek 减旧 A。

| 合成组 | 有效样式 / 有装备行 | SELECT | VM 指令 | Δ VM |
| --- | ---: | ---: | ---: | ---: |
| 稀疏总榜 top2 | 0 / 0 | 5→4 | 361641→361679 | **+38** |
| 稀疏总榜 top10 | 0 / 0 | 13→4 | 363668→363650 | −18 |
| 稀疏总榜 top50 | 0 / 0 | 53→4 | 368403→368105 | −298 |
| 稀疏总榜 top100 | 0 / 0 | 103→4 | 372908→372260 | −648 |
| 部分总榜 top2 | 0 / 1 | 5→4 | 361792→361833 | **+41** |
| 部分总榜 top10 | 5 / 8 | 13→4 | 371245→371257 | **+12** |
| 部分总榜 top50 | 14 / 28 | 53→4 | 405923→405742 | −181 |
| 部分总榜 top100 | 25 / 54 | 103→4 | 448023→447601 | −422 |
| 满配总榜 top2 | 2 / 2 | 5→4 | 361977→362023 | **+46** |
| 满配总榜 top10 | 10 / 10 | 13→4 | 371681→371703 | **+22** |
| 满配总榜 top50 | 50 / 50 | 53→4 | 410376→410278 | −98 |
| 满配总榜 top100 | 100 / 100 | 103→4 | 457331→457083 | −248 |
| 审计稀疏总榜 top50（min=5） | 0 / 0 | 53→4 | 397833→397535 | −298 |
| 满配赛季榜 top50（min=8） | 50 / 50 | 53→4 | 443417→443319 | −98 |
| 满配单行（不切换） | 1 / 1 | 4→4 | 361660→361660 | 0 |

### 复跑

在 GTN-next 根目录，用已有隔离工具链：

```bash
../GTN-architecture-audit/scratch/runtime/Scripts/python.exe -I -B tests/compat/leaderboard-seek/probe.py
git diff --exit-code 0e233ac09f5f1802488981a897b0900b59b7fc7d -- db.py
```

探针退出 0 表示对照完整、见证可复现，**不表示优化准入**。看 JSON 的 `gate.multirow_vm_not_lower`（五组）、`gate.same_interleaved_visibility=false`、`gate.timing_measured=false`，以及工作组详细数值。探针和进程内覆盖都不被应用导入；无生成文件、数据、网络、浏览器或生产验证。
