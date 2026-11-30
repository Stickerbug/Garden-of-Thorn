# Mod v2：显式原子发现目录

[目录](<../../gtn/rules/atomic_catalog.py#L1-L18>)保存固定的 46 个引擎原子名；[发现接口](<../../atomic_registry.py#L12-L54>)读这个不可变元组，不再根据引擎源码目录用正则发现名字。保留 `engine_atomic_ops()` 的新 set、缓存、`clear_cache()`、`merge_public_ops()`、空的附加名列表，以及旧抽取检查仍读取的 `ENGINE_MODULES`。该常量现在只描述物料布局，不参与发现。分派、合法输入、现有诊断、模式／引擎路径和挂起恢复没有修改；新增处理器也不再隐式登记。

## 固定合同

- 基线为官方固定源码 `0e233ac09f5f1802488981a897b0900b59b7fc7d`。本次精确使用任务 76 冻结的完整 A/A 指纹 `29151272c5e071bc69b715c27353074289107357f6410654a7f3260fa560fb64`，不从候选生成或重录。
- 区分引擎原子 **46**、验证词 **183**、策展 **190**、公开步骤 **45**、内部 **8**、未登记 **0**。原有七个退役私有实现仍在目录中。仍允许已被标为内部的 `deck_catalog_pick_resume` 作为校验输入，不将下划线版本放入白名单；`damage` 仍可用，`defer_death_checks` 仍是宏元数据而不是合法步骤。`cogwheel_mark` 和 `copy_card_instance` 保留分别的改名和移除诊断；不在此批删除方法或解释为玩法变更。
- [独立对照](<../../tests/compat/atomic-registry/compare.py#L383-L412>)按固定旧、固定旧、真实候选的顺序在隔离 Python 中运行；先核对两个旧臂与独立指纹，再导入实际候选，不改其函数。准确比较词表、五分类、宏及退役提示；[16 个真实合成校验](<../../tests/compat/atomic-registry/compare.py#L226-L256>)保留规范数据和完整诊断，[138 个绑定](<../../tests/compat/atomic-registry/compare.py#L259-L280>)在 1v1／2v2／URF 实际继承类核对归属和签名，不构造对局。发现时禁止候选读取三引擎源码，[字面量反例](<../../tests/compat/atomic-registry/compare.py#L96-L134>)检查遗漏、重复、重排、非法或等数错名，以及计算式和额外导入；只在测试中拒绝这些形状，不新增运行时启动规则。无宿主、网络或 DB。

从工作区根目录，用已有隔离 Python 执行：

    ./GTN-architecture-audit/scratch/runtime/Scripts/python.exe -I -B -X utf8 ./GTN-next/tests/compat/atomic-registry/compare.py

路径中的解释器可替换为隔离的本机 Python；测试不读取审计 scratch 代码或期望文件。独立检查其他工件时可以显式传入干净固定树 `--oracle`。

## 本次离线候选回执

单一前台作业退出码 **0**，没有首差，A1、A2、B 均等于上述完整冻结指纹。候选禁读引擎源码的冷发现检查通过；七项静态反例拒绝符合预期。16 个校验输入中 **9 接受、7 拒绝**，三模式 **138** 个方法绑定一致。两次目录快照相同，旧／候选输入集合 SHA-256 分别为 `c065778307bda121abb530c53061eb5213d412707bf381b37b2d5783a444b66b`、`e03ec2074fb1651b1a3a1fd4d4bd25572c44a87b5ee5ed51c3b59ee781e04089`。计时不作性能结论。

| 运行时物料 | 字节数 | SHA-256 |
|---|---:|---|
| [注册入口](<../../atomic_registry.py>) | 2,514 | `867cc5bc7898350f03aa0b4b13642ad6fe207727a8c99935588c81fa3d46587c` |
| [原子目录](<../../gtn/rules/atomic_catalog.py>) | 1,035 | `21dd67d80b3eea92956031b77bb2ea1738a33e0a0a02325800368dd20e5c404a` |

## 发布与回退边界

本切片不改宿主、训练打包或引擎；公开 schema 的完整 HTTP、真实训练 ZIP 和 Worker、干净工件及后续物理移动均分别验收。训练包装应通过旧的普通字面引入机制多收一个新目录成员，精确候选 overlay 另审，旧包收据不改；不是 ZIP 或 ETag 字节相同的声明。独立故事 Worker 仍用原物料。任一阻断项不通过，退回原发现实现并一并退回这一批相应包工件，不把两个发布代次混装。
