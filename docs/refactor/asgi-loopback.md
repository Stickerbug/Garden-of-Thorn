# S6 原生 ASGI 回环小对照：`latency_ping` → `latency_pong`

**结果：正常事件的线协议小对照通过；S6 的真实应用迁移仍未验收。** 两个隔离宿主只实现冻结版本 [`latency_ping` 的正常路径](<../../../GTN-audit-source/app.py#L30914-L30931>)：默认 namespace，回发给发送 SID，原样回显正常整数 `t`，附上 Unix 毫秒整数 `server_time`。不导入冻结或现行应用，也不执行完整输入校验、预算或连接钩子。现行 Flask/Eventlet 仍是权威宿主；本对照不是 WSGI 桥接、灰度或切换。

## 怎么测

- [线程基线](<../../tests/compat/asgi/compare.py#L175-L224>)：Flask + Flask-SocketIO `threading` + Werkzeug，无 Eventlet patch；[原生候选](<../../tests/compat/asgi/compare.py#L227-L283>)：Uvicorn/wsproto + Socket.IO `AsyncServer(async_mode="asgi")`，非 Socket.IO 请求和 lifespan 交给 Starlette。各是一份独立的最小宿主，不互相包裹。
- [同一客户端夹具](<../../tests/compat/asgi/compare.py#L287-L482>)走真实 `/socket.io/`：先跑纯 HTTP polling，再从 polling 的 Engine.IO OPEN 取 SID，以同 SID 收到 WebSocket HTTP 101，完成 `PING probe`/`PONG probe` 和 `UPGRADE` 后才在 WS 上收发；直连 WS 则不请求初始 polling。每条路径同时有两个不同 Engine.IO/SIO SID；两端分别按序发 `20/21/22`、`30/31/32` 并轮流做发送者。每次检查一次对应的 `latency_pong`、精确字段和回显，且服务器时间落在发送至接收的本机 Unix 毫秒区间；另一端保持连接，检查两端在一次心跳读及额外 150 ms WS 观察窗内没有串发或重复。HTTP POST 的 `OK` 不是 Socket.IO ACK；未测试 callback、命令或持久化收据。
- [隔离与退出](<../../tests/compat/asgi/compare.py#L48-L132>)：Python 3.12 venv 禁用系统 site-packages，`-I -B`，校验探针依赖精确版本；父进程只向各子进程传 OS 所需环境键和 loopback proxy bypass。仅允许向本子进程自绑的 `127.0.0.1:0` 衍生的端口建连，不做外部 DNS/网络；拦截应用/Eventlet import、SQLite、文件写入和再起进程。该 guard 是对可信夹具的防误用检查，不是安全沙箱。客户端同步完成 polling 的最终 CLOSE POST（没有悬空 GET）或正常 WS 关闭；检查命名空间断开计数、Engine.IO 没有活动连接且清掉已关闭条目、监听与线程退出，原生候选还验证 Starlette lifespan 的 startup/shutdown 与 Uvicorn 跟踪的连接/任务为空。[父进程](<../../tests/compat/asgi/compare.py#L487-L523>)限 40 秒/宿主；等待及 I/O 通常单步限 4 秒，不将退出时限当成生产阈值。

## 观测结果

Windows、CPython **3.12.0**，使用[探针专用 pins](<../../tests/compat/asgi/requirements.txt>)；`pip check` 无冲突。修订后的夹具 **3/3** 次成对重复通过（6 个子进程均以 0 退出、stderr 为空）。每次的归一化结果一致，忽略随机 SID 和原始毫秒值但逐次校验它们的约束：

| 宿主（每次） | polling | polling → WS | 直连 WS | 已连接 / 已断开 / 剩余 | 已关闭的自绑套接字 |
| --- | ---: | ---: | ---: | ---: | ---: |
| Flask-SocketIO threading | 6/6 | 6/6 | 6/6 | 6 / 6 / 0 | 1 |
| Starlette + AsyncServer | 6/6 | 6/6 | 6/6 | 6 / 6 / 0 | 2 |

合计 **108/108** 个预期回包，最终重复无串发、重复、协议错误或超时。ASGI 的 2 个绑定包括此 Windows 环境的 loopback 唤醒 socket，并非第二个对外监听。早期草稿的常规并发 Python 客户端在 polling teardown 留下偶发的在途 GET/CLOSE，报过 `Session is disconnected`；改为服务端等待该已无接收者的队列曾碰到 40 秒超时。最终夹具发送的是同一套正常包，但串行关闭，不掩盖警告或把强制清理算作协议成功。Werkzeug 测试模式关闭 WS 升级后的 HTTP 连接复用，避免将关闭帧再当 HTTP 解析；这不是部署配置。

## 可选复跑（仅在新建的 scratch venv）

在工作树根目录运行，使用独立且不继承系统包的环境。不更改应用 Python、全局依赖或旧进程；下面的安装仅用于在其他地方重新创建探针环境，运行对照本身无需联网。

```powershell
$probe = Join-Path ([IO.Path]::GetTempPath()) ("gtn-asgi-probe-" + [guid]::NewGuid().ToString("N"))
py -3.12 -m venv $probe
$probePython = Join-Path $probe 'Scripts/python.exe'
& $probePython -I -B -m pip --isolated install --require-virtualenv -r tests/compat/asgi/requirements.txt
& $probePython -I -B -m pip --isolated check
& $probePython -I -B tests/compat/asgi/compare.py
```

成功输出单行 JSON（`result: normal-event parity`、两宿主三路径、连接/关闭计数与 pins）；发现不匹配、意外 stderr、未退出或超时即失败。已有独立 scratch 环境可以直接运行最后一行，跳过安装。

**不能推出：** Cookie、反代/TLS/WSS、浏览器/老端、真实认证与权限、房间/定时器/重连、业务 ACK、DB/对象、排空/回退或容量等价。样本只是有界的 wire 检查，不报告 P95/P99、不比较吞吐或资源，也不替代 [S6 的门禁与恢复路径](<asgi-readiness.md#s6-acceptance-and-recovery>)。
