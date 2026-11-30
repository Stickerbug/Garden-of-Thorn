# S6｜同步 SQLite 工作的有界执行与排空

**独立基础设施原型，尚未接入宿主。** [有界 lane](<../../gtn/infrastructure/blocking_lane.py#L21-L103>)不 import Flask、Eventlet、GTN DB、HTTP/Socket 或应用层，不在 import 时启动线程；需要已运行的原生 asyncio loop。当前服务器和 SQLite 配置不变，也没有任何新路由、重试、DB 权限或部署依赖。

| 边界 | 含义 |
|---|---|
| 拒绝 | `LaneFull` / `LaneDraining` 在派发前抛出；未生成 receipt、未执行或写入。容量是未完成数 ≤ workers + queued，事件循环只做入队/统计；阻塞工作在专用池。 |
| 受理 | `submit(work)`返回 `AcceptedOperation`，表示本进程已接受工作，**不是**游戏收据、数据库已持久化或跨进程幂等令牌。worker 独立创建连接、提交/回滚并关闭，仅返回脱离连接的值；不得传连接和游标。 |
| 取消 | 等待方取消不会取消获准的活跃/排队工作或释放容量。工作完成后仍可读结果/错误；不可因断连、超时或没有返回值盲重发。结果中的异常或回滚不是成功。 |
| 排空 | `start_draining()`立即关闭入站，`aclose()`等待已接工作和线程 join，取消单个等待者并不取消排空；须在 loop 仍存活且所有权未转移时完成。不是自动设超时或强制终止线程。 |

## 结果与复跑

[原生线程合约](<../../tests/compat/blocking-lane/test_blocking_lane.py>)以独立临时 SQLite/WAL、线程事件和原生 asyncio 控制顺序。Windows CPython 3.12，**5/5 测试通过**（两次，末次 0.329 秒为测试总耗时，不是业务延迟）。

- 一个活跃写入在 WAL 提交前对独立读器不可见，一个写入已排队；取消两个等待者后，仍拒绝溢出请求。进入 drain 后立即拒绝新请求，包括此后关闭后的请求；取消首个 close 等待者不影响最终 join。两笔被接受写入各一次，结果 (1,29)、(2,2)，无其余写入、无存活池线程。
- 写到 999 后的约束错误回滚，重复取结果仍抛同类错误，下一笔从 29 写到 31；容量没有被失败操作占用。两原生 worker 同时运行，第三笔未派发；另验其他 loop 和无效容量拒绝。

从候选树用本机 Python 运行 `python -I -X utf8 -B tests/compat/blocking-lane/test_blocking_lane.py`，或用[统一门禁](<local-gates.md>)选 `--only blocking-lane`；不需 ASGI、SQLite 外部文件、服务或网络。

## 接入之前的必要条件

此原型只能作为 [S6 宿主](<asgi-readiness.md>)的一层。还必须冻结每条真实事务及线程边界，由同一写入所有者通过房间/事务队列运行；对不可判定的结果使用持久收据和查询，不以 in-memory receipt 作重试依据。强制宕机、失联、应用外部副作用、双宿主状态移交和优先级均未验证；线程持续阻塞就不会安全排空。真实混合负载下确定各 lane/SQLite 写者预算、局序、超时和拒绝语义，验证 P95/P99、SQLite busy、关停、同代恢复和旧端体验后方可提议接入。当前 rollback 是不引用此模块；不变更正在运行的宿主或数据库。
