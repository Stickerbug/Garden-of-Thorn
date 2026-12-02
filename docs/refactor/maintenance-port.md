# S1/S6 维护公告投影与离线 HTTP 合同

**仅抽取只读 payload。** [冻结投影](<../../../GTN-audit-source/app.py#L14517-L14534>) 固定在 `0e233ac09f5f1802488981a897b0900b59b7fc7d`；新的[应用投影](<../../gtn/application/maintenance_notice.py#L20-L40>) `build_maintenance_notice_payload(notice, *, current)` 不 import 宿主、数据库或时钟。[真实宿主 wrapper](<../../app.py#L8498>)保留 `maintenance_notice_payload(notice, now=None)` 签名及首行 `current = time.time() if now is None else float(now)`，再直接 `return build_maintenance_notice_payload(notice, current=current)`；不移动取时位置、不二次转换。

- 原字典形状和顺序仍是 `active, message, started_at, expires_at, seconds_remaining, sequence`。保留 `(notice or {}).get(...)` 的短路、读取和转换顺序，不只接受普通字典、不吞转换错误。有效条件是消息非空且 `expires_at > current`，不以 `started_at` 为门禁。余量沿用 `int(max(0.0, expires_at - current) + 0.999)`，不改成 ceil：有效公告可剩 0 秒；结束时清空消息并置 0 秒，保留首尾时间及序号。
- [快照锁与管理端写入](<../../../GTN-audit-source/app.py#L14537-L14566>)及[系统广播/聊天持久化](<../../../GTN-audit-source/app.py#L14568-L14608>)仍由旧宿主独占。本切片不新增 writer、缓存、生产 route 或依赖；不移动锁、序号、通知发布、聊天、审计或数据库。现有 Flask 应用由 [HTTP 模块](<../../gtn/transport/site_shell_http.py>)注册同一公告入口。未来候选必须证明使用的是同一权威快照，不能让第二进程以自己的默认公告代替。

## 证据

1. [固定 Git 提交合同](<../../tests/compat/maintenance-port/test_maintenance_notice.py>)只读相邻 oracle 的 blob，禁用 lazy-fetch 和 replace。固定断言覆盖 14 个值场景、时钟和字典式访问顺序、6 类有序转换错误与非映射输入。启用 `--verify-current` 时，对照当前宿主 wrapper、快照读和系统广播，同时校验管理命令的实际归属与宿主端口。把六个延迟绑定读取还原成冻结版的全局名后，setter 函数体逐节点相同。
2. 离线 HTTP 夹具由冻结 Flask handler 和最小 Starlette 实现进行对照。启用 `--verify-current` 时再由当前的 `install_maintenance_notice_api` 注册真实 Flask 路由。三条路径共用固定快照输入，各做 GET 和 HEAD。Starlette 夹具显式使用旧 JSON 形式，HEAD 返回空 body 并保留 GET 表示长度。通过 WSGI test client 和直接调用 ASGI 协议执行，audit hook 阻断 socket、SQLite、进程和文件写，禁导入应用、DB 与 Eventlet。
3. **Windows CPython 3.12.0：4 个测试通过。** 用空公告、有效 UTF-8 内容、有效但余 0 秒、等时过期四组输入，两宿主各做 GET/HEAD（16 个响应）。每个断言 `200`、`Content-Type: application/json`、`Cache-Control: no-store`、准确的 `Content-Length`、夹具不发 Cookie；GET 核对完整固定字节，HEAD 为空。每请求读一次合成快照，快照不变。不是生产 HTTP、Socket.IO 或中间件等价声明。
4. [真实 Flask 宿主回归](<../../tests/compat/host/compare.py#L116-L189>)同时对照冻结、候选默认、候选 HTTP 计时启用，15 个 HTTP 合同用例全等（除计时头），实际三种回环 Socket.IO 传输照旧；有效/余 0 秒/到期的 GET+HEAD 通过真实路由与中间件，未启第二个权威进程。见[宿主记录](<host-baseline.md#L8-L27>)。

## 复跑与不通过时的处理

从工作树根目录运行；不需要安装依赖即可执行默认纯投影合同。HTTP 模式只用已有[隔离 venv 与固定依赖](<asgi-loopback.md#L22-L35>)，不要求 httpx，不改应用 requirements。`--verify-current` 只在旧宿主接上委托后使用，仍不会导入应用。

```powershell
& $probePython -I -B tests/compat/maintenance-port/test_maintenance_notice.py -v
& $probePython -I -B tests/compat/maintenance-port/test_maintenance_notice.py --http -v
& $probePython -I -B tests/compat/maintenance-port/test_maintenance_notice.py --http --verify-current -v
```

本机真实 GET/HEAD 与 OPTIONS/不支持方法已覆盖，但未验证生产代理/TLS/所有会话及错误条件、公告发布到浏览器、写入顺序/持久化、并发、容量或宿主排空回退。其余迁移必须另过 [S6 门禁](<asgi-readiness.md#s6-acceptance-and-recovery>)；旧 Flask 仍是权威。若合同失败，保留/恢复原 wrapper 内联体与原导入面，不换宿主或回滚数据。
