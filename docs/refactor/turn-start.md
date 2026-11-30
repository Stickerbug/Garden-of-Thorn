# 三模式共用回合开始的五步

[权威规则原语](<../../gtn/rules/turn_start.py#L21-L39>)接到实际[1v1](<../../game_engine.py#L19438-L19452>)、[2v2](<../../game_engine_2v2.py#L2084-L2100>)和[URF](<../../game_engine_urf.py#L437-L450>)入口。父包不 import 宿主、DB、卡池或 Flask，调用者传入已经选定的参与者。以后这五步只在一处维护：Jungle 状态 → 回合开始声明衰减 → 所有者牌区事件 → 到期计时 → 不可选中层衰减与原文日志。

- 不改旧阶段边界：1v1 先跑通用 hook 和本人状态 hook 再判断暂停；2v2/URF 在两者之间也判断。若共用段内部打开选择，仍执行当次旧定义的全部余步。铲子、齿轮、装备、抽牌、回能、死亡推进及追加计时器排空留在各自入口；URF 仍未开启公开入口。
- [冻结对照](<../../tests/compat/turn-start/oracle.json>)在修改前建立并逐字复制。[真实引擎探针](<../../tests/compat/turn-start/probe.py>)分别启动两个固定旧进程和一个独立候选进程，不启动宿主／开库。每一模式有七例：合法结束回合、零层、有余层、铲子、通用 hook 暂停、状态触发终局、牌区暂停；手／弃／牌组三个真实 Mod v2 事件，命中／不命中的计时器，所有席位视图和旧尾部反复排空均比对。
- 本地 A/A/B 退出 0：**21 例／115 个捕获事件，0 RNG 读／0 时钟读**；合同 SHA-256 194c0e4cd70bb0b8efb86996527a657b21daba6681392c61e4c3aaa2fe3e19bc。固定依赖见[提取前基线](<../../../GTN-architecture-audit/scratch/structure-batch2/turn-start/readiness.md>)。从工作区根执行：

    ./GTN-architecture-audit/scratch/runtime/Scripts/python.exe -I -B -X utf8 ./GTN-next/tests/compat/turn-start/probe.py

这是当前三模式本地规则证据，不等同于真训练、宿主或发布。训练 ZIP 必须显式包含新规则源，另有物料与实际浏览器门禁。若任何未覆盖模式、动作、包键或旧端对照失败，优先撤回三处调用、规则文件与本批候选物料清单；不回填运行时复制、不改前一批独立清单，不改变默认调度。
