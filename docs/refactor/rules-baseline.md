# S0｜逐命令规则金样（第一批）

Oracle：独立干净官方 worktree，SHA **0e233ac09f5f1802488981a897b0900b59b7fc7d**。候选是另一个 worktree，即 GTN-next。安装隔离的 Python 依赖后，从候选根目录运行（示例为当前本地环境，CI 可换成自己的 Python 3.12）：

~~~bash
PYTHONDONTWRITEBYTECODE=1 ../GTN-architecture-audit/scratch/runtime/Scripts/python.exe tests/compat/rules/compare.py
~~~

[对照入口](<../../tests/compat/rules/compare.py>) 先验证 Oracle commit 与工作区状态，并拒绝拿同一工作树自比。每树每场景单独启动 CPython 子进程，固定 PYTHONHASHSEED、MT 初始种子 410662、绝对测试时钟和 UUID 发放顺序；不启动 Flask，不使用存档或外部服务。Python audit hook 拒绝文件写、SQLite、网络和子进程，是防误操作而不是执行不可信代码的安全边界。仅加载随官方版本发布的声明接口；不加入社区脚本。

[场景](<../../tests/compat/rules/scenarios.py>) 复用实际已出货的 Python 训练加载器加载内容，按逻辑步记录命令返回、日志和触发顺序、权威运行状态、四区及各席投影。保留数组顺序、隐私遮挡、事件值与计时；仅规范映射键序、无序集合与数据类编码。记录规则动作和视图探针各自的随机原语、时钟、事件，视图在深拷贝上执行后还原 RNG 和实例 ID，避免旧投影更新派生字段影响下一个命令。这里只验证已记录的接口与状态字段，不是所有 Python 对象属性的序列化。将来换实现时保留旧 adapter，新 adapter 输出同一业务语义；不可移除差异字段、修改期望哈希来迁就新实现。

## 实测

Windows / CPython 3.12.0。逐个运行并在写入 [固定摘要](<../../tests/compat/rules/oracle-digests.json>) 后完整复跑：**6 场景、87 步一致，退出码 0**。下表 RNG、时钟、事件只统计动作带（总哈希也覆盖启动和各席视图带）。

| 场景 | 步数 | RNG | 时钟 | 事件 | 明确检验 |
|---|---:|---:|---:|---:|---|
| duel_to_lethal | 49 | 140 | 0 | 603 | 合成选秀牌组→换牌→轮次、普通攻击→致死；由真实规则自然抵达胜负。 |
| duel_armor_and_privacy | 2 | 0 | 1 | 46 | Sand power 6/fission 3，对 armor 2/Nazar 3；强制等待绝对截止 +2.0 秒，结算后扣 1 点且护符不耗。 |
| team_rounds | 18 | 112 | 0 | 122 | 四席换牌、按全局轮次同步衰减血盾，第 4 轮归零，投降后的队伍胜负。 |
| team_responders | 4 | 0 | 2 | 38 | 显式目标 2；仅该席可用 Bubble，跳过受伤，反制卡进弃牌堆。 |
| urf_native | 6 | 21 | 0 | 62 | 原生初始化与回合、跳过行动消耗蜂蜜控制；不经线上隐藏模式入口。 |
| training_dispatch | 8 | 0 | 0 | 163 | 单人 dispatch 开始、出牌、回应与预测事件、结束回合、撤销/重做、全量状态和暂停。 |

摘要不是来源替代品。[对照入口](<../../tests/compat/rules/compare.py>) 总是现场重放 Oracle 并检查固定摘要，也与候选逐字段摘要对照。不同值输出第一个 JSON 路径（最多短摘），便于查阶段。不要求为了“绿”去重基准，只有维护者明确批准的规则版本可以另建金样。新场景要先对固定 Oracle 独立测重现性，再增加条目，不更新既有条目。

## 任何模式切换前仍需满足

- 即使规则核心一致，这批合成样本不能证明所有卡牌或真实完整 2v2/URF 局。补选牌、装备连锁、状态相互作用、死亡和复活、AI 策略、结算和追踪更全的可授权输入；公开故事/合作和 Mod v2 另做真行为对照。
- 这里的 2 秒断言是引擎计算和结算，不启动调度器；还需测真实 Socket 定时、防窥、顺序、离线和重连、不同受众的网络包和回放对象，当前不改变权限或历史奖励。
- Pyodide Worker 的交互、冷暖与动作可重放需在浏览器单独测；Python dispatch 一致不代表 Worker 包或界面、音效一致。存档、玩家数据和低性能真机也要分别过相应门禁。
