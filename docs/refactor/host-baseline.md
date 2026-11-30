# S0/S1｜宿主合同与最小观察接缝

## 实施与回退

- 基线官方 main 0e233ac09f5f1802488981a897b0900b59b7fc7d，隔离候选 refactor/next。保留原 Flask/Eventlet 宿主和 Socket.IO 处理程序、会话、传输与房间所有权。[宿主](<../../app.py#L706-L710>)只在明确设置 GTN_HTTP_TIMING=1 时导入和安装[只读计时](<../../gtn/transport/http_timing.py#L13-L49>)，并先于其他 Flask 请求钩子安装。省略变量、其他值或恢复旧入口并重启，本接缝不运行。
- 只允许匹配 api_maintenance_notice 的 GET/HEAD、缓冲的 200 和不存在原头时增加一条 Server-Timing: gtn_app;dur=…；不收集 URL 参数、正文、个人标识或 SQL。不能测网络、WS 队列、实际写库、序列化后传输或 GPU；Flask 请求钩子跨度不是全请求时间。详见[适配器合同](<http-observability.md>)。

## 合同证据

[宿主探针](<../../tests/compat/host/compare.py>)在独立子进程分别加载冻结树、候选默认、候选启用；断言源 SHA 和干净状态，剥离继承服务参数，数据库/对象目录隔离，联网只限该进程建的 127.0.0.1 临时端口。当前三态比较 16 组状态码、正文哈希和标头（仅规范化随机 CSP nonce、静态文件元数据时标和无顺序语义的 `Allow` 方法排列；仍独立断言 OPTIONS/405 的方法集合及条件请求的 ETag）。在原 9 组之上，新增有效、有效但余 0 秒、等时过期三种具备真实 Flask hooks 的分别 GET/HEAD，只在合成子进程中装入锁保护的快照和固定时钟；不走管理写入通道。另外通过实际公开 Mod Studio GET 比较完整原子词表、模式与缓存头，不使用社区上传。轮询、升级到 WebSocket、直连 WebSocket 各运行同序的三次正常 echo。停掉与本烟测无关的房间定时和后台 worker，不用于生产容量推断。

从候选根用审计隔离 Python 3.12.0 执行：

~~~bash
../GTN-architecture-audit/scratch/runtime/Scripts/python.exe -B tests/compat/host/compare.py --wire --timing-enabled
../GTN-architecture-audit/scratch/runtime/Scripts/python.exe -B -m pytest -q tests/compat/transport/test_http_timing.py
~~~

本地 Windows、SQLite 3.42.0、Flask 3.1.3 / Eventlet 0.41.0 / python-socketio 5.16.2 / python-engineio 4.13.5 / websocket-client 1.8.0；三态合同相同（启用后 8 个匹配 GET/HEAD 响应额外具备计时头，随后仅在对照中去掉）。下表是最初 9 组合同烟测的附带时序，宿主进程启动各一次，HTTP 各 n=24，WS 每传输每态 n=3：

| 样本 | 冻结 | 候选关闭 | 候选启用 |
|---|---:|---:|---:|
| Flask 维护通知 P50 / P95，ms | 0.304 / 0.629 | 0.310 / 0.347 | 0.276 / 0.342 |
| 直连 WebSocket echo P50，ms | 14.889 | 15.079 | 15.837 |
| import 宿主、合成初始化一次，s | 7.312 | 7.370 | 7.348 |

扩为 15 组并接入[应用层投影](<maintenance-port.md>)后，三态再跑退出 0；Flask 维护通知 P50/P95（n=24）为冻结 0.2602/0.3771、候选关闭 0.2500/0.3536、候选启用 0.2658/0.3128 ms，三种实际回环传输均通过。小样本/顺序不能判定提速或 P99，计时接缝仍缺省关闭。首测遇 Windows 8.3 别名，修探针比较解析后的绝对目录，安全范围未放宽。**范围**：此切片本身不证明合法会话、房间、排队/DB/浏览器的关联、生产负载或代理；另见[回环重连](<reconnect-baseline.md>)及[真实房间](<match-wire-baseline.md>)，都不是切换运行时的证据。
