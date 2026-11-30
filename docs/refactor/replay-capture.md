# 活局回放录制边界

此切片把**正在被正式对局、变体和 Phelren 调用的录制流程**移到 [录制应用服务](<../../gtn/application/replay_capture.py#L113-L283>)；仅计算本切片，根 [宿主](<../../app.py>) 净减 231 行。它是行为保持的提取，不是共用对战规则、改变观战权限或引入新录制格式。

## 边界和不变量

- [宿主组装及旧挂钩](<../../app.py#L2789-L2823>) 保留 `reset_room_replay`、`ensure_room_replay_keyframe`、`record_room_replay_keyframe`、`record_room_replay_action` 和 `room_replay_data`，也保留交互载荷仍引用的 `_replay_json_safe`。现有录制与初始帧挂钩仍可包装。AI 实时提交、保存时机和调用点没有移动。
- 服务注入既有投影、时钟、对局 metadata、AI 公共历史与摘要、诊断及三个原有效限制；没有房间注册表、Flask、Socket.IO、DB 或额外线程。宿主房间仍是唯一录制拥有者，保持旧字段、锁和重置。投影仍由宿主提供，旧的引擎投影后备、投影错误快照与诊断行为不变。用于回放的冗余视图和聊天字段仍按原样去除，不改观战受众策略。
- 保留混合关键帧/动作序号、首帧和入局完整帧、周期完整帧与增量格式、UTF-8 字节记账、动作上限和截断顺序。原来只读配置且未参与此路径预算的 `REPLAY_MAX_FULL_STATE_FRAMES`、`REPLAY_MAX_TOTAL_STATE_BYTES`、`REPLAY_COMPACT_STATE_INTERVAL` 未变成新限制。先追加动作，再追加 AI 公共历史；决策快照仍只在独立的 `ai_decision` 中。既有 [AI 载荷测试](<../../tests/test_ai_training_capture.py#L132-L165>) 改用显式投影端口，仍隔离初始帧并核对载荷，另验证投影调用与帧内容。
- 四个 HTTP 回放路由、读取/下载、分享和鉴权、DB、存储、回放解码以及音视频客户端未改。

## 本地证据

从候选根目录用已有审计 CPython 3.12.0 venv 执行（Git Bash；非相邻发布树可为第一条加 `--oracle <固定检出绝对路径>`）：

```bash
"../GTN-architecture-audit/scratch/runtime/Scripts/python.exe" -B tests/compat/replay-capture/probe.py
"../GTN-architecture-audit/scratch/runtime/Scripts/python.exe" -B tests/compat/replay-capture/probe.py --focused
"../GTN-architecture-audit/scratch/runtime/Scripts/python.exe" -B tests/compat/replay-errors/compare.py
```

[冻结差分](<../../tests/compat/replay-capture/probe.py>) 在独立临时目录装载固定 oracle `0e233ac09f5f1802488981a897b0900b59b7fc7d` 和候选。小型合成 1v1、2v2 各走真实宿主投影、21 帧及原解码器。比较完整录制 JSON、重放时间线、回调顺序、AI 行为和重置，不重排对象字段或事件。手工注入的回调和时钟失败检查保留的记录和诊断边界。不启服务器或浏览器。提取前、提取后均退出 0；三组字节哈希不变：

| 差分组 | SHA-256 |
|---|---|
| 1v1 | `391f71afb7e21898b012e0cdc87110c079f6a2712f9974c468f3d1a899b483da` |
| 2v2 | `4f159b744f09fc2b1cc502ae80f81d75f349ded559169c6a6dc78c0144a56b62` |
| 失败边界 | `3aaedded3f9493cd7ff9419c552e751dbaf3ca50e82872d5eaf74c13c20f56aa` |

[短测试选择](<../../tests/compat/replay-capture/probe.py#L186-L213>) **21 通过**：含 [脱离宿主的录制端口用例](<../../tests/compat/replay-capture/test_service.py>)、AI 决策载荷/公共历史与 native→hub 提交边界、截断以及回放读写/恢复。Eventlet 有弃用警告，进程退出仍有 `RuntimeError: greenlet is being finalized` 附带诊断，测试命令退出 0。复用 [合法 HTTP 行为及粗粒度错误探针](<../../tests/compat/replay-errors/compare.py>)：**24 个正常 HTTP 对照 + 2 个手工注入失败**通过。早期探针在冻结端漏计了观战投影里的断线时钟读取；修正夹具而未改实现；pytest 的日志改定向到隔离目录，没有放宽审计。

## 门禁和撤回

没有使用真实账号、历史数据、生产、外部网络或浏览器；oracle 只读且前后固定 SHA、干净。此证据不覆盖真实整局/各模式所有动作、完整宿主网络回归、实际浏览器音画与最老硬件、脱敏历史恢复或部署；完整宿主和临时发布树由 lead 集成门禁负责。若合法帧/时间线、序列、投影受众或资源上限有差异，停止集成，由 lead 单独撤回录制提取及相应测试适配；不撤回其他切片、改变持久化数据或恢复既有回放 HTTP 错误披露。
