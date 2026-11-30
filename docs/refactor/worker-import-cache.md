# 训练场运行包：精确输入的解析缓存（S3）

## 修改边界

[包入口](<../../gtn/content/solo_local_bundle.py#L13-L51>)与[包组装模块](<../../gtn/content/worker_bundle.py#L21-L71>)保留根目录 Python 静态闭包、排序与 manifest 及 Mod 格式。
解析缓存定义在 [worker_bundle.py:30](<../../gtn/content/worker_bundle.py#L30-L53>)。键是 **文件名 + SHA-256（解析器实际读取的 UTF-8 文本，包括原有通用换行处理）**，值仅保存有序的字面导入文件名；不缓存源码、AST、文件清单、错误或内容结果。每次仍发现当前根文件、读当前内容；每项不超过 2,048 个名字且总字符数不超过 32,768，最多 64 项。锁只保护短元数据读写；并发首次可以重复解析，不共享部分结果。原字节参与 ZIP 校验键的规则未变；未替换 Mod 现行 mtime/size 规则，也不声称支持请求期间原地热改目录的原子快照。

候选默认仍走旧解析。单项试验设进程环境 `GTN_SOLO_BUNDLE_CACHE_IMPORTS=1`；与减少冷扫描的 `GTN_SOLO_BUNDLE_REUSE_INPUTS=1` 独立。去掉开关即走旧扫描，无新成员、无 SQLite 写入、无 Worker API 变化；跨进程切换保留旧版本可下载资源。默认关、不改变生产配置、不依赖外部缓存。

## 证据

从工作区公共父目录运行（固定的本地 Py3.12 宿主，非联网安装）：

    GTN-architecture-audit/scratch/runtime/Scripts/python.exe -X utf8 -B GTN-next/tests/compat/pack-cache/test_import_cache.py
    GTN-architecture-audit/scratch/runtime/Scripts/python.exe -X utf8 -B GTN-next/tests/compat/pack-cache/probe.py --samples 12

[单元合同](<../../tests/compat/pack-cache/test_import_cache.py>)四项通过：顺序与同名内容变化、最近最少使用与空结果、大元数据与错误不保留、四个线程扰动下不串键且守 64 项。[四臂 route/ZIP 差分](<../../tests/compat/pack-cache/probe.py>)不 import 真实宿主；提取固定 Flask route，在合成和官方目录对照实际 ZIP、常规与条件及 Range 响应。每臂 12 次冷和 12 次暖，依次为候选关、仅解析缓存、两个开关、回关。四臂的 41 个官方条目、ZIP 和同一候选的强校验键一致；冻结官方清单亦一致。合成八步覆盖根拓扑改变、同长原 mtime 的 Python 更新、换行、解析/UTF-8 错误。后两项证明没有仅靠 mtime 复用 Python 解析结论。

| 配置 | 冷 P50 ms | 暖 P50 / P95 ms | 解析次数（单次冷 / 暖） |
|---|---:|---:|---:|
| 关 | 2,589.925 | 1,075.767 / 1,141.441 | 40 / 20 |
| 仅缓存 | 1,336.638 | 15.016 / 17.149 | 20 / 0 |
| 两项 | 1,387.760 | 13.538 / 16.608 | 20 / 0 |
| 回关 | 2,390.596 | 991.553 / 1,381.966 | 40 / 20 |

同机 Windows 串行，表是生成器/已有 ZIP 的耗时而非用户页面时间；样本不足签 P99，不外推生产。完整 [Edge Worker](<worker-browser.md#L57-L70>)独立复跑也通过：冻结、候选关、仅复用、两项同时开启四臂使用 41 个有序成员、1,073,030 B 的实际 ZIP，各 12 步语义摘要一致，后一臂实路由的解析条目 0→20→20。本表仍不能推断 Pyodide 下载、初始化或首张牌耗时有同等变化。没有故事包、动态社区模组、长 soak、极端缓存驻留及部署预热结论。

## 第二十二批默认开启判定

默认不改。[隔离复测](<../../../GTN-architecture-audit/evidence/pack-default-b22.json#L1315>)先比较完全相同的两组关闭臂：暖 P50 为 2,179.176 和 2,928.426 ms，漂移 1.344× 超过预设 1.25×，因此诊断 A/B 不能作为默认开启的速度证据。诊断中 ZIP 原字节、32 个有序成员、强 ETag、HTTP 状态及依赖变更/错误恢复一致；暖解析 28→0、冷解析 56→28，这些是本地合成包的工作量，不是玩家延迟。未设置、`0`、空字符串及其他非 `1` 值仍走旧解析；仅精确 `1` 开启缓存，输入复用开关独立。
