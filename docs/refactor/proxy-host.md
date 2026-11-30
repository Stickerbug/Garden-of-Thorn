# S6｜Flask/Eventlet 的受信回环 TLS 单跳合同

此切片补的是现有 Flask/Eventlet 路径：合法账号第一次 `GET /api/auth/me`，以及同一 Engine.IO 会话从 HTTPS polling 开始，经真实上游 `101` 升到 WSS，再按席位收到全量补全。**不切 ASGI，不改变应用、浏览器、部署或默认运行时。**

## 试验拓扑与边界

- `requests / python-socketio → HTTPS/WSS → 仅本试验的 TLS 桥 → 明文 HTTP/WS → 原 Flask-SocketIO/Eventlet`。本机两端均由 OS 分配不同的 `127.0.0.1` 端口。客户端核验临时测试 CA 与 127.0.0.1 IP SAN；[已有证书脚本](<../../tests/compat/reconnect/loopback-cert.ps1>)只生成临时文件，不改系统信任库。这个窄用途桥不是通用反代或部署配置。
- [入站校验](<../../tests/compat/proxy-host/bridge.py#L40-L129>)固定回环源、Host、同源 Origin、每 arm 临时准入值，且只放行注册、登录、首查与 Socket.IO 初始 polling/升级四条路径。桥验证真实 TLS 握手并按连接生成单跳 `X-Forwarded-Proto/For/Host`，不信任来客提供的转发头，也不把准入值交给应用。[上游检查](<../../tests/compat/proxy-host/bridge.py#L259-L279>)按实际连接端口配对并观察明文 WSGI scheme、Host、Origin、Cookie 名；不改写 WSGI scheme 或签发应用 Cookie。[回环约束](<../../tests/compat/proxy-host/bridge.py#L285-L348>)只接受指定合成凭据、同一 polling SID 和 Cookie 键值升级，有连接、请求、字节和时间上界，不能指定上游目标。
- [子进程夹具](<../../tests/compat/proxy-host/probe.py#L176-L254>)复用[真实应用与临时 SQLite、Mod 缓存](<../../tests/compat/host/match_wire.py#L315-L346>)和[本机回环及写入审计](<../../tests/compat/host/compare.py#L31-L84>)。每个 arm 用独立进程、临时库、测试 CA，无外部代理配置。审计钩子防误操作，不等同操作系统沙箱。正常账号和回放写入只发生在合成临时库；不导入生产数据或密钥，不安装依赖。夹具停用四个常驻后台循环，未测试其运行。
- 不增加允许 Origin，不关闭证书/主机名校验。测试把受信代理配置限制为 `127.0.0.1/32`、一跳；Host 只允许 `127.0.0.1`。沿用应用的[Cookie/Host](<../../app.py#L719-L729>)、[Socket.IO 同源缺省](<../../app.py#L1062-L1075>)和[可信来源与 HTTP 门禁](<../../app.py#L3208-L3254>)，让普通合成账号的同源 POST 经真实一跳到达应用。

## 固定检查

1. [首次账号查询](<../../tests/compat/proxy-host/probe.py#L57-L89>)：每轮从空 cookie jar 正常登录，在连 Socket.IO 前首次 GET；要求 200、JSON、已认证、库可用，用户名、显示名、账号 ID 和持久玩家 ID 与注册、登录及随后 Socket 登录一致。校验会话、记住我和设备三个 Cookie 均为 Secure、HttpOnly、SameSite=Lax、Host-only、路径 `/` 且持久；不记录 Cookie 值、签名或有效期。合同比较公开字段名、所选身份和 HTTP status/header，跨库仅将已核对的随机持久玩家 ID 替换为占位，不是整个用户资料的字节比较。应用入口：[注册、登录](<../../app.py#L26862-L26952>)、[首查](<../../app.py#L27190-L27210>)。
2. [实际升级](<../../tests/compat/proxy-host/probe.py#L91-L123>)：HTTPS polling 获得 200 Engine.IO OPEN，SID 和 Cookie 键值必须一起升级到同一上游；试验接力[上游实际返回的 101](<../../tests/compat/proxy-host/bridge.py#L367-L408>)和双向 WS 字节，客户端与 Engine.IO 服务端都必须判为 WebSocket。直连 WSS、手造响应或 `test_client` 不能替代此步骤；不把单独的握手状态算作升级成功。
3. [真实定向补全](<../../tests/compat/proxy-host/probe.py#L125-L156>)：合成 1v1 中，正常账号席与访客席各合法出牌并交回合，形成非初始日志增量。两席分别发一次 `request_game_state({})`，发起席必须按顺序收到 `game_phase → state_update`，对席在受观察事件内静默。核对原房/原局、轮次、席位和自己的手牌、对手手牌计数、`log_start=0` 完整日志及无新增回放动作。复用[真实席位投影](<../../tests/compat/host/match_wire.py#L125-L136>)和[全量断言](<../../tests/compat/reconnect/probe.py#L178-L204>)；不重排包。不是授权规则变更，也不是旧安全复现。

## 复跑与证据

在候选工作区根目录，用已有的 Python 和 PowerShell 7.4+。一个运行时段内只做一种回环测量。先以冻结树新进程做 A/A；A/B 会另做一次冻结对照，哈希先对上 A/A 才启动候选。

```bash
../GTN-architecture-audit/scratch/runtime/Scripts/python.exe -B -m unittest discover -s tests/compat/proxy-host -p test_bridge.py -v
../GTN-architecture-audit/scratch/runtime/Scripts/python.exe -B tests/compat/proxy-host/probe.py --stage aa
../GTN-architecture-audit/scratch/runtime/Scripts/python.exe -B tests/compat/proxy-host/probe.py --stage ab --expect-aa A_A_CONTRACT_SHA256
```

7 个[离线测试](<../../tests/compat/proxy-host/test_bridge.py>)通过；runner 的 `--help` 退出 0。这两项没有监听，不能证明真实 TLS 或升级。

**首次真实 A/A：失败（退出 1；该次未通过门禁，不运行 A/B）。** 首轮冻结 arm 实际接到注册请求，但止于明文上游配对观察，未得到合法账号首查或升级证据。保留原始诊断（job `bash-78a94fa8e1794e31`）：

```text
bridge witness: [('register', None, False)] issues: ['register: AssertionError: no matching request on the upstream listener']
AssertionError: ('register', 502)
```

该次未证明注册经过应用。静态检查定位到夹具的 WSGI 观察器：Eventlet 不会给无 `?` 的请求填 `QUERY_STRING`，原观察器直接索引该 key。现用 [WSGI 空串缺省](<../../tests/compat/proxy-host/bridge.py#L259-L279>) 比较原目标，仍校验真实连接端口、明文 scheme、Host、Origin 和 Cookie；离线用例同时校验错误端口和非空 query 不会被接受。修正后重新执行同一冻结 A/A 门禁。

**第二次冻结 A/A：失败（退出 1，仍未执行 A/B）。** 收集的 job `bash-13a4201bb330475c` 已到达真实上游注册 200、配对已观察；随后止于夹具旧的两 Cookie 名单。原诊断：

```text
bridge witness: [('register', 200, True)] issues: []
    assert {cookie.name for cookie in http.cookies} == expected
AssertionError
```

注册与登录均调用会话设置（`session.permanent = True`）及记住我 Cookie，正常响应另发 [设备 Cookie](<../../app.py#L25703-L25744>)。把夹具修正为核对三个持久 Cookie 的原有属性与实际收发，不改 Cookie 发行、信任或账号规则。

**修正后冻结 A/A：通过（job `bash-7baf21b4ac0b4cd0`，退出 0）。** 冻结提交 `0e233ac09f5f1802488981a897b0900b59b7fc7d`；两个独立 arm 的应用 SHA-256 均为 `ecf610e8310500a40d60423cb6b2882a72335560cdc2d6dceb5d4de8637aa4cf`。冻结合同 SHA-256：`a2c28abfe9eb0a1d67e4ad742c53019156c1692c61a6e2d1d6376ed6ed5d1fe9`。两个 arm 分别覆盖 1 次注册、3 次普通密码登录、3 次首次账号查询、3 个房、6 次 polling 与实际 101 升级、12 个合规动作、两席合计 6 次定向全量补全；合同与包序一致。

**门禁后 A/B：通过（job `bash-7a002cf3c0824924`，退出 0）。** 新冻结 arm 先重得 A/A 合同，随后才运行候选；两边均通过相同计数、逐字段与包序比较，再得到相同 SHA-256。候选应用文件实测 SHA-256 为 `08e3aa5bde57ba0200d73b2890bcb17e66e15d573929a8a96c44ce2bafc9b105`（候选工作树，不把 HEAD 当作实际文件版本）。[门禁与比较](<../../tests/compat/proxy-host/probe.py#L257-L308>)不将时延纳入哈希。Socket `login_ok` 比较所选公开字段，SID 与账号身份先原样校验；状态帧中的动态端口先校验再归一化。

实测环境：Python 3.12.0 / Eventlet 0.41.0 / python-socketio 5.16.2 / python-engineio 4.13.5 / websocket-client 1.8.0 / OpenSSL 3.0.11；保持 60 ms 合帧窗。下列仅是 A/B 的回环时延（毫秒，均为每 arm 三笔；p95 在此样本下就是最大值）：

| 指标 | 冻结 p50 / p95 | 候选 p50 / p95 |
| --- | ---: | ---: |
| 首次账号查询 | 76.8649 / 107.2197 | 79.7188 / 85.8154 |
| 账号席 polling → WSS | 21.6292 / 28.6696 | 27.7576 / 40.0633 |
| 访客席 polling → WSS | 17.4149 / 27.8446 | 33.6675 / 34.0322 |
| 账号席定向全量补全 | 19.8932 / 21.9657 | 12.6842 / 18.7290 |
| 访客席定向全量补全 | 12.8918 / 18.1210 | 12.0424 / 14.7607 |

未覆盖：商用反代配置、线上证书、外网/代理空闲超时、纯 polling 降级、浏览器 Cookie/旧设备、断线回接、路由切换、跨进程和正式常驻后台循环。结果只支撑这条 Flask/Eventlet 合同，不是原生 ASGI 的会话或房间权威、容量、提速或上线证据。
