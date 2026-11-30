# 社区与更新日志：真实 HTTP 组拆分

社区和更新日志的 **14 个完整处理器**（4 GET、10 POST）与五个相邻适配助手，搬到 [社区 HTTP 模块](<../../gtn/transport/community_http.py>)。根 [应用入口](<../../app.py>)比搬迁前净减 **337 行**。没有旧处理器的转发壳、重复注册或新 Blueprint 前缀；根入口按原顺序安装 [运营页面](<../../app.py#L24832>)、[更新日志读取](<../../app.py#L25640>)和[社区 API](<../../app.py#L27526-L27539>)。公开模板、资源、路由名和浏览器处理均未改。

原宿主仍拥有 Flask 进程、全局钩子、实际会话／角色以及账号拒绝规则。新模块用具名依赖读取当前 DB 可用性、模板版本和登录上下文，保留两套 CSRF、限流、客户端地址与认证顺序；不从适配器反向 import 宿主。更新日志的文件读取、哈希与版本继续由主壳和观看壳共享；公告／投票／接龙继续调用[同一社区用例](<../../gtn/application/community_ops.py>)（[后续原字节移根](<community-package.md>)）。没有修改 SQL、账号、账本、对象存储或权限范围。现有控制台入口仍直接调用同一业务实现；它的重设计不属于本切片。

## 证据

- [旧 A/A](<../../../GTN-architecture-audit/scratch/structure-batch2/community/frozen-route-aa.json>)先独立固定；[实际候选 B](<../../../GTN-architecture-audit/evidence/community-http-b.json>)再通过 **14 条真实 Flask 注册、40 个 HTTP 合同**，摘要 `a7ffc3c2f5e64ec73f0b921aa2a405aa9c3aac4d01de10bd9ae3cb5ee8696738`。同一正常 Flask/WSGI 入点，真实合成 SQLite WAL 与账号会话；不启动 HTTP 监听器，不访问外部网络。旧收据未改写。
- 保留端点、相邻注册、转换器、OPTIONS／HEAD／405 与响应头；合法匿名读取、正常用户读取及幂等已读、受限角色和一项实际授权发布，连带比十张社区表、序列、读标记与审计。只对已验证的 nonce、令牌、日期及无排序语义列表做夹具归一；没有数据行或业务结果豁免。
- 原来依赖处理器在根文件的字面断言，以[实际匿名日志缓存语义与已读合流](<../../tests/test_community_api.py>)替代，UI 资源版本哨兵保留。独立[发布树](<../../tests/compat/release-tree/check.py#L187-L215>)额外查实 14 条端点的实际包所有者和实际日志缓存头；不把旧发布回执当成新树验证。

## 复跑与回退

从工作区根使用已安装的 audit 解释器，不下载依赖；真实宿主需独占窗口：

```bash
GTN-architecture-audit/scratch/runtime/Scripts/python.exe -I -B -X utf8 GTN-architecture-audit/scratch/structure-batch2/community/contract.py --against-aa frozen-route-aa.json --lease-confirmed
GTN-architecture-audit/scratch/runtime/Scripts/python.exe -B -X utf8 GTN-next/tests/compat/regression.py --community
```

四个测试文件覆盖 API、业务 DB、现有 UI 资产合同和更新日志。先验独占 A/A/B 不等于所有投票、接龙管理写入／DB 失败路径、浏览器全视觉、线上流量或真实历史迁移。整体撤销此切片时，恢复原三个注册槽和对应测试／物料清单，然后移除新适配器；不能同时注册两套。没有需要回滚的 schema 或数据格式；不随这次撤销撤掉已有安全修补。
