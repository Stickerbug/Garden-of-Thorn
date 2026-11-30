# 2048 与合成大花花：物理移出根目录

这一切片只改变 Python 模块位置。固定基线 0e233ac09f5f1802488981a897b0900b59b7fc7d 有 86 个根级 Python 文件，候选现有 82 个。四个旧根路径真实删除，无兼容转发文件、sys.modules 别名或新入口。URL、方法、JSON、模板/CSS/JS、票务、积分、排行榜、表及既有数据读写不变。

| 原根模块名 | 现在的真实实现 | 变化 |
|---|---|---|
| minigame_2048 | [2048 规则](<../../gtn/minigames/minigame_2048.py>) | 字节不变，仍可独立运行 |
| minigame_2048_service | [2048 服务](<../../gtn/minigames/minigame_2048_service.py#L28>) | 只改往同包棋盘模块的导入 |
| minigame_suika_service | [合成大花花服务](<../../gtn/minigames/minigame_suika_service.py#L27>) | 只改往同包共享服务的导入 |
| minigame_registry | [玩法注册](<../../gtn/minigames/minigame_registry.py>) | 字节不变 |

[组合入口](<../../app.py#L79-L84>)按原顺序绑定模块。[数据库初始化](<../../db.py#L1069-L1072>)和[休闲局结算](<../../gtn/minigames/leisure_sessions.py#L88-L109>)仍走按需导入，不移 SQL、持久化或路由鉴权。空的[包标记](<../../gtn/minigames/__init__.py>)不实例化服务；训练包不得收进此服务包。14 个已有文件只更新 Python 导入路径或别名来源；单独的[发布物料验收](<release-tree.md>)检查旧路径已消失、新模块实际从工件加载。

## 本地证据

从候选目录用固定审计 Python 跑 [隔离回归](<../../tests/compat/regression.py>)的 `--minigames`。使用临时 SQLite、无外网和无子进程的应用进程：**130 passed，5.74 s，退出 0**。覆盖选定规则、排行／票务、2048／合成大花花服务、真实 Flask 路由、返回大厅及权限合同；退出时有既有 Eventlet 日志清理诊断。此门禁刻意不执行另两个启动 Node 的用例，未用这些结果声称双端或 UI 性能改变。

[独立旧数据对照](<minigame-package-gate.md>)和[发布物料验收](<release-tree.md>)分别补旧版创建的合成库 A/A/B、完整新树导入；不能用当前源码静态 import 成功替代。此片仅获本地结构验收，不迁现有玩家数据、不发版。要撤销，仅恢复四个根模块以及本切片导入路径与发布清单；不回退数据库、记录或 UI，也不撤销独立回放/规则改造。
