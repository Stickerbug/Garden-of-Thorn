# task-83｜双模式共享威力后的攻击倍率

**范围。** 行为保持，不改数值、成就、费用或受众、不引入运行时开关。固定官方 main `0e233ac09f5f1802488981a897b0900b59b7fc7d`；只移动 task-79 已冻结的为单段攻击计算造成倍率的 13 行。[task-79 取证](<../../../GTN-architecture-audit/scratch/structure-batch3/damage-source/damage-source.md>)保留对照、反例及模式差异。

## 宿主内真实接线

[倍率核](<../../gtn/rules/attack_hit_scaling.py#L21-L42>)由[1v1 段循环](<../../game_engine.py#L19893-L19918>)和[2v2 段循环](<../../game_engine_2v2.py#L2488-L2512>)在加完威力、木板归零及 V2 修饰前，各调用一次。规则包使用结构化类型端口，无宿主、数据库或模式树反向依赖；包入口不改。

保留每次 `players` 索引／属性读取和输入 ID、不提前缓存攻击者或倍率；一次性倍率用 `ceil` 后当场重置，随后在原 `try/except Exception` 范围内读取并转换屠偶师常驻倍率，在该异常块外做第二次 `ceil`。然后依次调用旧腐化（仍 `log=False`）、旧装备修正。一次性倍率的错误处理不变，重置也不因木板遮挡或 V2 挂起而推迟。未改直接伤害、闪避估算、首段威力、预算、木板成就、伤害计数、时钟、战报、护甲/Nazar、暂停、终局或队友阵亡整理；2v2 和 1v1 仍各自负责这些阶段。

## 门禁、证据及回退

维护版[差分入口](<../../tests/compat/attack-hit-scaling/compare.py>)和[冻结金样](<../../tests/compat/attack-hit-scaling/oracle-digests.json>)都在候选仓库中，不依赖 scratch 夹具。金样逐字节等于 task-79 的固定 A/A 结果，不生成、更新或放宽；维护版复用既有规则差分的隔离器和逐步记录器。先核验固定源 pin／清洁度、正式跟踪模组内容、固定源行为及逐步摘要，再跑候选。只用合成内存/本地官方模组，禁止 worker 写文件、访问 DB 或联网。

在候选根目录，以现有隔离 CPython 3.12 运行：

```bash
../GTN-architecture-audit/scratch/runtime/Scripts/python.exe -I -B tests/compat/attack-hit-scaling/compare.py --source-check
../GTN-architecture-audit/scratch/runtime/Scripts/python.exe -I -B tests/compat/attack-hit-scaling/compare.py
```

* **静态接线通过。** 两模式只有各一个直接调用，函数 AST 展开共享核后，分别与固定源完整 `deal_attack_damage` 相同；公式 AST SHA-256 为 `2bdde5fccf7ecf0e2c726a9a84cab182b7cc0cce7fb65eda3c4c31090e7bae2b`。检查用于本次接线审阅；默认行为测试不靠静态断言。作用域内 `git diff --check` 通过。
* **实际固定源／候选行为差分通过。** 双臂均驱动两个真实模式，保留 task-79 的 17 例、21 步、1,483 个动作事件、2 次时钟读取、0 次动作 RNG。总 SHA-256 `82790c82326691315465cecf0a05279b42d0b499a5d2b2c7281bb881e79be618`，逐步比较无首差。冻结数值包括双模式 23D/77H 与成就 36／23、沙子 99H/Nazar 3、V2 确认后 88H／100H，以及预算和阵亡差异。
* **执行时限未获验证。** 向宿主提交 11.75 秒预算；包装层 27 秒超时，已完成的宿主作业另行返回完整摘要且确认 exit 0。宿主记录跨度 48.740 秒，不能当作 Python 耗时，也不称本次守住 12 秒。该时段已归还，没有重跑或遗留作业。
* **未覆盖。** 非声明对全部玩法／真实数据、额外商业模组、活跃 RNG、Worker 发布、浏览器或性能正反向结论。训练 Worker 的源清单和包内哈希由独立集成刷新；本切片不动打包或全局门禁，不能在新模块随包可导入前发布。动态首差、规则／预测或发布包门禁失败则停止，主代理协调把两个调用换回固定段并撤去单个模块及独立打包接线；不回滚数据。

### 冻结交付指纹（SHA-256 / 字节）

| 文件 | SHA-256 | 字节 |
| --- | --- | ---: |
| [1v1 引擎](<../../game_engine.py#L19903>) | `897f2c0a2a626c0b1519db3657296cb93133894b26a194e9f5376ca01a807da5` | 1,337,791 |
| [2v2 引擎](<../../game_engine_2v2.py#L2497>) | `4b40a7636534e8d9646121c75f05c549b83befecc0222a1b572d2cd6e2360f5f` | 151,394 |
| [倍率核](<../../gtn/rules/attack_hit_scaling.py>) | `bb81d0f93f3f728ceda5118de384fbbe08ee78731281d0e2204913eb826c04a2` | 1,592 |
