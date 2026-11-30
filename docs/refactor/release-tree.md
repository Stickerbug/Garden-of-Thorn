# 干净 Git 物料与启动验证

目的：验证候选的改动、新包、前端构建源、兼容测试一起包含且退休根模块确实不存在时，独立物料仍能启动。**不是发布批准**：候选分支 HEAD 仍为冻结提交，变更未暂存/提交；只复制 tracked diff 会漏掉新包，用旧 HEAD 标识工作树复制品也不可靠。不要执行现行部署脚本来补证。

[独立烟测](<../../tests/compat/release-tree/check.py>)拒绝候选真实索引有暂存差异，精确检查已审查的修改集合、删除的四个小游戏、一个社区用例、一个天梯时段及两个卡组根路径和新文件白名单。它在临时仓库以固定源的只读对象为基底，写独立的 index、blob、tree；从该 index 写出新工作树，再逐项核对候选字节、增改删清单与文件数；不接受根级兼容壳。真实索引及两棵原树前后检查，临时仓库销毁。输出树 ID 标识验收输入，不是本地或远端 Git 提交。

从公共父目录执行：

    GTN-architecture-audit/scratch/runtime/Scripts/python.exe -B -X utf8 GTN-next/tests/compat/release-tree/check.py

从新树以独立进程先跑门禁调度和原生线程 WAL 合约。宿主测试以两个配置独立启动 Flask，使用合成 SQLite 检查 HTTP 和 Socket.IO polling、升级及直接 WebSocket。静态文件从物料按字节供给，保留社区、小游戏、模组、故事和现有业务接口校验。普通训练的旧脚本、打包模块以及三个 HTTP 路由列入退役清单，物料不含旧实现，路由返回 404。训练的真实动作验收由 solo-server-regression 执行。

前几次探针曾暴露 Windows 子进程诊断需显式 UTF-8、严格成员字典必须包含冻结压缩字段、跨进程 ZIP 比较需固定 manifest 创建时戳。另一次运行在公告 OPTIONS 的 `Allow` 读到 `GET, OPTIONS, HEAD` 与 `OPTIONS, HEAD, GET`：同一方法集合由 Werkzeug 集合生成，HTTP 列表顺序无语义。[公共宿主探针](<../../tests/compat/host/compare.py#L94-L117>)现只排序这个字段的 token、保留重复项；OPTIONS 和 405 仍各自断言恰有 GET、HEAD、OPTIONS，其他头和响应体按原有规则比较。这里仅修探针，不忽略方法、成员或放宽字节断言。收据在 [门禁指南](<local-gates.md>)所述的 JSON 里记录 IDs 和门禁结果。

随后如果维护者另行获准发布，应从同一受审查的干净提交生成/标识整套物料，再做适用系统、依赖、反向代理、进程配置、停写/排空和回滚排练。这一回环隔离实验没有全套系统级部署和真实历史，也没有执行项目原部署脚本。
