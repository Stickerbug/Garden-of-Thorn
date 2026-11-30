# 社区用例：移除根模块而不留壳

原先 1,247 行的社区服务原字节移到[应用领域包](<../../gtn/application/community_ops.py>)；候选旧根文件已移除，不留别名、fallback 或包再导出。SHA-256 与[固定旧实现](<../../../GTN-audit-source/community_ops.py>)一致：`f73935b189bdf8c4cbced0c982d4fbed38e111127ebbf7ee86150be297a069a9`。这个梯次把根级 Python 从 82 减至 **81**；并不自称改变架构中仍留在宿主的功能。

实际调用者仅改三个 import：[宿主与原控制台入口](<../../app.py#L368-L376>)、[社区 HTTP 适配器](<../../gtn/transport/community_http.py#L11-L24>)及[数据库行为测试](<../../tests/test_community_ops_db.py#L7-L21>)。服务仍使用同一 DB 模块；宿主和适配器捕获的是同一个真实 `CommunityOpsError` 类。没有改权限、返回、交互、SQL、数据或管理命令含义。

## 独立迁移回执

- 使用[新的模块身份合同](<../../../GTN-architecture-audit/scratch/structure-batch2/community-leaf/contract.py>)实际两次启动固定 Flask WSGI、合成账号／WAL、无监听。旧 A/A 作业 `bash-bd3ed632bfb240ce` 已收取、退出 0；[新旧树绑定的 A/A JSON](<../../../GTN-architecture-audit/scratch/structure-batch2/community-leaf/leaf-aa.json>)先独占冻结，没有改上一切片的[路由 A/A](<../../../GTN-architecture-audit/scratch/structure-batch2/community/frozen-route-aa.json>)。
- [实际候选 B](<../../../GTN-architecture-audit/scratch/structure-batch2/community-leaf/leaf-b-package.json>)作业 `bash-8dd69dfb5c9948f0` 已收取、退出 0。固定旧与候选为 **14 个实际注册路由、40 个 HTTP 合同**与合成写读等值，摘要 `a7ffc3c2f5e64ec73f0b921aa2a405aa9c3aac4d01de10bd9ae3cb5ee8696738`。B 只载入应用叶子，旧根 spec 不可见，断言身份：宿主六绑定、适配器十二绑定、同一个 DB、同一个异常类。收据绑定当时的五份应用输入源码；以后若宿主又改，按新 SHA 重跑，不能把 B 当新工件。
- [独立发布树守卫](<../../tests/compat/release-tree/check.py>)显式包含新路径、排除旧路径，启动时查真实模块、同一异常和 DB，且仍查 14 个 HTTP 的归属及真实更新日志头。向前恢复签名跟踪包路径；最终联合新批组须重跑，不借用[第二批冻结发布证据](<../../../GTN-architecture-audit/10-结构重写第二批验证.md>)。

**回退只撤销这一刀。** 将物料原字节移回根、恢复三处 import，并随之撤回该删除／新增发布范围和恢复签名。保留已经独立验收的[社区 HTTP 拆分](<community-http.md>)，不加兼容壳、不回退数据、不改变现有防御逻辑。合成结果不等同于全量业务或生产批准。
