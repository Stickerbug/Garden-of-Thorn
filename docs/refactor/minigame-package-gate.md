# 小游戏运行与数据门禁（task-65）

## 目标和边界

只验证四个小游戏 Python 模块从根目录实际迁入 `gtn_minigames` 后，现有 Flask URL、运行导入链、合法游戏、结算与 SQLite 观测保持一致。固定真值为相邻只读 `GTN-audit-source` 的官方提交 `0e233ac09f5f1802488981a897b0900b59b7fc7d`，候选限定本地 `refactor/next`。不修改运行源、SQL 或旧测试，不开启外网/服务监听，不使用真实用户或生产数据。

## 复跑

从两个仓库的共同父目录执行，使用审计 venv；不加 `--oracle-only` 会另跑候选。不要把测试临时根指向实际数据库。

```bash
GTN-architecture-audit/scratch/runtime/Scripts/python.exe -I -B GTN-next/tests/compat/minigame-package/compare.py --oracle-only
GTN-architecture-audit/scratch/runtime/Scripts/python.exe -I -B GTN-next/tests/compat/minigame-package/compare.py
```

- [入口](<../../tests/compat/minigame-package/compare.py>) 启动一个冻结端造样进程：原生注册合成账号，调用原生服务种出两个已有 normal 存档，额外放入一条明确标记的合成 v1 已关闭局和成绩；通过 SQLite backup API 保存 WAL 可见状态。同一份备份逐字节复制给冻结 A/A 和候选 B，各用自己的数据库、WAL、Mod 资源、回放、附件及标题目录。根位于测试子目录的临时目录中，各端退出后自动清理。
- [运行场景](<../../tests/compat/minigame-package/scenario.py>) 经过真实 `import app`、真实 `Flask.test_client()`、真实账号登录；断言四个 app 别名来自预期路径，候选不允许根 shim 或同四个模块的根导入。应用进程先清理继承环境并安装审计：禁止所有 Python bind/connect/DNS（含 loopback）、创建子进程；文件变更及 SQLite 路径仅限自己的临时根。导入 Windows Flask/Click 所需的本地系统库未禁止；该审计不是 OS 沙盒。父进程只启动指定的本地测试进程和只读 Git 检查。
- 2048 的操作/棋盘/分数/RNG 期望只由冻结规则生成，候选重放同一输入。Suika 的 24 次投放从固定版浏览器物理内核生成，而非构造高分：用本地 Node.js 执行 `node GTN-next/tests/compat/minigame-package/suika-vector.mjs GTN-audit-source` 可重算 [向量](<../../tests/compat/minigame-package/suika-vector.mjs>)。服务端原有舍入（投放时间 0.1ms）保留，浏览器规则 v5 与服务器规则 v2/存档 v1 分属两层。
- 等值检查用完整 JSON（包括数组顺序），HTML/Service Worker 正文哈希及选定公共响应头，及目标业务表的 DDL/全行/序列号、账号 ID 与余额、入账记录。只消除 HTML 每请求 CSP nonce 和已校验为本次运行范围内的 SQLite 实时时钟关闭戳；测试固定业务时钟与 UUID 输入。首次差异会报告具体字段路径，而不只给汇总哈希。

## 验收面

| 验收面 | 正向证据 |
| --- | --- |
| 入口与身份 | 游客大厅及两页、回大厅来源、两游戏的 Service Worker URL 与 scope；游客存档读接口返回 401；正式登录后读取合成账号自己的存档。 |
| 旧档 | 备份内 2048 存档读回相同棋盘与验证进度；Suika 投放记录完整读回；代表性旧 v1 4×4 闭局的历史可读、16 格与规则版本未改变，且不进当前榜。未模拟停用版本的服务器。 |
| 玩一局 | 真实门票入口各扣 1 张、开 600 秒；先在无票状态验证普通业务拒绝。2048 两批累计 84 个合法移动、64 处检查点、尾段回读与重传不重放；Suika 8/16/24 投放增量能力与回读，精确核对分数和最高档。 |
| 隔离与结算 | 普通与限时存档不串，游戏和模式的榜单不串，账号历史不串；每游戏的强制退出各关闭一局、各一条奖励和荆露流水，重复退出不入账。核对 SQLite 快速完整性、外键、业务 schema、行/键/高水位及余额。 |

## 结果

审计环境 Python **3.12.0** / SQLite **3.42.0**；候选本地 `refactor/next` 工作树，HEAD 仍是固定提交。上述完整命令退出 **0**：`oracle_a_a=equal`、`oracle_candidate_a_b=equal`。三端在同一个种子快照上比较 **45 次 HTTP 观测、8 张小游戏/休闲业务表**，另核对合成玩家资产余额和流水。冻结端用根模块，候选用 `gtn_minigames.*` 且不需要根文件。四项审计自检（网络、进程、越界文件和 SQLite）均为 `blocked`；固定镜像前后干净。

- 归一化观测 SHA-256：`62a8df315da1a33cf94fd0a28a655831c81059aebea779ae39f78e2aa63cb10a`。
- 本次种子备份的物理文件 SHA-256：`d99c735dae48d118e5da237a47fedacba5e71404fb797c05a49ebba3749dc596` ；用来确认本次三端导入字节一致，不跨运行固定（账号盐与应用启动记录可变）。
- 2048 限时局 ID 3：84 操作/检查点 64、536 分、10 荆露；Suika 限时局 ID 2：24 投放、127 分、12 荆露。共 **2** 条结算流水，重复退出不加账。旧 v1 闭局 999 分保留，但不进入当前榜。
- 建立夹具时先遇 Windows Flask/Click 本地库导入误拦，再遇 2048 版本字段断言层级错误；修正的均是测试边界和夹具，不是应用。最终结果来自真正执行候选而非只做代码检查。

## 未覆盖

不是实机/浏览器跑图、离线 Service Worker 生命周期、Socket.IO 聊天邀约、实时 worker 超时或周榜批量结算、并发写锁、真实匿名历史/任一老 schema 迁移、真实账户数据或全库恢复的凭据。普通档由原生服务种入，实际新局走冻结版本当前启用的门票路径；未开启已关闭的免费时段。仅在本地隔离工作区内撤回迁包和测试切片，不涉及线上切换或数据回滚。
