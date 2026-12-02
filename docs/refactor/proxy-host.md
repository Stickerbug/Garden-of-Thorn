# S6｜Flask/Eventlet 回环 TLS 单跳合同

隔离探针覆盖合法账号首查、同一 Engine.IO 会话从 HTTPS polling 升级到 WSS，以及合成 1v1 的定向全量补全。Flask/Eventlet 保持房间和数据所有权。 [宿主验收边界](asgi-readiness.md)

## 拓扑和隔离

客户端经本机 HTTPS/WSS 桥接原 Flask/Eventlet HTTP/WS。两端分别绑定 `127.0.0.1` 的动态端口。客户端检查临时 CA 和 `127.0.0.1` IP SAN，保持证书和主机名校验。PowerShell 7.4+ 的证书脚本仅在临时目录生成测试文件。 [测试证书脚本](../../tests/compat/reconnect/loopback-cert.ps1)

每臂各用独立进程、合成账号、临时 SQLite 和 Mod/回放目录，子进程审计限制非回环网络与目录外写入。桥限本机固定上游、同源 Origin/Host 及场景路径，按连接派生单跳 `X-Forwarded-Proto/For/Host`，限制连接、请求、字节和时间。应用受信代理只含 `127.0.0.1/32` 一跳。明文上游观察实际 socket 与 WSGI scheme、Host、Origin、Cookie 名。临时准入值只在桥内使用。四个常驻后台循环停用。 [桥实现](../../tests/compat/proxy-host/bridge.py)

## 合同

1. **账号首查。** 从空 cookie jar 正常注册、登录，在 Socket.IO 连接前执行 `GET /api/auth/me`。验证 200 JSON、认证和数据库状态，以及用户名、显示名、账号 ID 和持久玩家 ID 与注册、登录、Socket 登录一致。检查会话、记住我和设备 Cookie 均持久、Secure、HttpOnly、SameSite=Lax、Host-only、路径 `/`。报告只保留名字和已校验的公开身份字段，跨库归一核实过的随机玩家 ID。
2. **同一会话真实升级。** 由 HTTPS polling 取得 Engine.IO OPEN，再用同一 SID 和 Cookie 升级。桥接力实际上游 `101` 和双向 WS 字节，客户端和服务器均报告 WebSocket。 [探针](../../tests/compat/proxy-host/probe.py)
3. **按席补全。** 账号和访客各出牌并交回合，随后各发一次 `request_game_state({})`。请求席按序收到 `game_phase → state_update`，对席无同类观测。核对原房/局、轮次、各席自己的手牌及对手计数、`log_start=0` 全量日志，且补全不新增回放动作。动态端口在原值核实后归一。

## 复跑

从候选根用已有项目 Python 和 PowerShell 7.4+。先在干净的相邻 `GTN-audit-source` 做冻结 A/A（`0e233ac09f5f1802488981a897b0900b59b7fc7d`）。A/B 先独立复跑冻结臂，哈希匹配成功的 A/A 收据后才启动候选。 [离线断言](../../tests/compat/proxy-host/test_bridge.py)

```bash
python -B -m unittest discover -s tests/compat/proxy-host -p test_bridge.py -v
python -B tests/compat/proxy-host/probe.py --stage aa
python -B tests/compat/proxy-host/probe.py --stage ab --expect-aa A_A_CONTRACT_SHA256
```

## 历史收据

首次 A/A 退出 1（`bash-78a94fa8e1794e31`）。注册到桥后，观察器将缺失的 `QUERY_STRING` 当异常，上游匹配失败并返回 502。修正为空串缺省，保留实际连接匹配。次轮 A/A 退出 1（`bash-13a4201bb330475c`）。注册已成功且匹配上游，但两项 Cookie 的旧断言漏了设备 Cookie。修正为验证实际三个持久 Cookie。两次均止于冻结臂。

修正后的冻结 A/A 退出 0（`bash-7baf21b4ac0b4cd0`）。两臂应用 SHA-256 均为 `ecf610e8310500a40d60423cb6b2882a72335560cdc2d6dceb5d4de8637aa4cf`，合同 SHA-256 为 `a2c28abfe9eb0a1d67e4ad742c53019156c1692c61a6e2d1d6376ed6ed5d1fe9`。随后 A/B 退出 0（`bash-7a002cf3c0824924`），得到同一合同哈希，候选应用实际 SHA-256 为 `08e3aa5bde57ba0200d73b2890bcb17e66e15d573929a8a96c44ce2bafc9b105`。每臂 1 注册、3 次密码登录、3 次首查、3 房、6 次 polling 和真实升级、12 个合规动作及 6 次定向补全。

历史 A/B 使用 Python 3.12.0、Eventlet 0.41.0、python-socketio 5.16.2、python-engineio 4.13.5、websocket-client 1.8.0、OpenSSL 3.0.11，合帧窗 60 ms。以下为本机毫秒，每臂 n=3，p95 是最大样本。时延独立于行为哈希。

| 指标 | 冻结 p50 / p95 | 候选 p50 / p95 |
| --- | ---: | ---: |
| 首次账号查询 | 76.8649 / 107.2197 | 79.7188 / 85.8154 |
| 账号席 polling → WSS | 21.6292 / 28.6696 | 27.7576 / 40.0633 |
| 访客席 polling → WSS | 17.4149 / 27.8446 | 33.6675 / 34.0322 |
| 账号席定向全量补全 | 19.8932 / 21.9657 | 12.6842 / 18.7290 |
| 访客席定向全量补全 | 12.8918 / 18.1210 | 12.0424 / 14.7607 |

商用反代、线上证书、外网与代理超时、纯 polling 降级、浏览器 Cookie/旧设备、断线回接、切流与跨进程须独立验证。本次文档复核通过 7 项离线测试和 CLI 帮助，当前环境缺少 PowerShell 7.4+，TLS 双臂在加载证书前停止。完整历史诊断和源码定位见 `git show ee0f98745139d2dd045deda6dd0a010cca01cc30:docs/refactor/proxy-host.md`。
