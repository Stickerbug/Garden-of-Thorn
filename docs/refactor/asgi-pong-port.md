# S6 最小延迟回包负载接缝

**变更只到 payload。** [冻结 handler](<../../../GTN-audit-source/app.py#L30914-L30931>) 在 SID 预算和字典/空值门禁之后用 [实际整数校验](<../../../GTN-audit-source/security.py#L25-L38>) 取得安全回显值；可预期的校验失败回落为 `None`。然后发原事件 `latency_pong`。新的 [纯构造器](<../../gtn/transport/latency_pong.py#L7-L14>) 接收已决定的 `safe_t`，恰调用一次注入的 `now()`（Unix 秒），按原式 `int(now() * 1000)` 生成整数毫秒；每次返回新的、仅含 `t` 与 `server_time` 的字典。它不自行取时、不解析用户输入、不管理 SID 或诊断，也不发包。真实应用的调用应是 `emit('latency_pong', build_latency_pong(safe_t, now=time.time))`，不能提前读时钟；旧宿主保留预算、类型门禁、校验、诊断和发送者上下文。已在[现有真实宿主](<../../app.py#L30919-L30933>)接线，未更换其注册或发送路径。按下述 `--verify-current` 实测通过；另以[宿主门禁](<../../tests/compat/host/compare.py#L202-L252>)实际比较旧树、候选默认、候选启用 HTTP 计时的三种回环 transport，逐个验证正常回包的两个字段、值类型、回显与顺序。

## 两份相互独立的证据

- [离线 AST 合同](<../../tests/compat/asgi/test_latency_pong.py#L23-L173>)只读 Git 固定提交 `0e233ac09f5f1802488981a897b0900b59b7fc7d` 的 blob；只取并求值 `on_latency_ping` 与 `validate_int` 函数，不执行模块、注册器或安全全局初始化。实际旧函数与仅替换最后 emit 负载的拼接候选分别对固定用例断言。两项测试通过：固定的递进时钟、整数截断/空回包和新字典；另有 **12 个合成场景 × 2** 检查正常整数、旧转换/范围和缺省项，验证成功或 `ValueError` 回落后才取时一次，并在模拟格式/预算拒绝时不取时或发送。`--verify-current` 在 lead 接线后另查当前 handler AST 和导入，只接受预期拼接，不导入应用。
- [线程夹具](<../../tests/compat/asgi/compare.py#L218-L220>)和[原生 ASGI 夹具](<../../tests/compat/asgi/compare.py#L260-L262>)复用同一模块；[固定路径加载](<../../tests/compat/asgi/compare.py#L164-L179>)在子进程隔离检查后进行，不将工作树加入 `sys.path`。[客户端的独立断言](<../../tests/compat/asgi/compare.py#L463-L502>)仍检查固定回显值、形状、整数时间和收发边界，不能靠后端彼此相等通过。沿用 [原探针隔离和退出](<asgi-loopback.md#L5-L20>)：Windows CPython 3.12.0 下 **3/3** 成对回归通过，三传输双连接，共 **108/108** 正常回包；6 个子进程均正常退出、无 stderr；每宿主/轮 6 建立、6 断开、0 残留，不改探针依赖。

## 复跑与边界

从工作树根目录使用已有的隔离 CPython 3.12 环境；重新配置环境见[原探针说明](<asgi-loopback.md#L22-L35>)。

```powershell
& $probePython -I -B tests/compat/asgi/test_latency_pong.py -v
& $probePython -I -B tests/compat/asgi/compare.py
# 只在真实应用接线后：仍只读 AST，不启动应用
& $probePython -I -B tests/compat/asgi/test_latency_pong.py --verify-current -v
```

离线合成拒绝只在 stub 中观测，不在线发送；回环只走正常请求。未新增应用依赖、生产实例或初始业务状态；真实宿主短探针只校验普通回环回显；原生宿主仍未证明真实会话/Cookie、房间和数据、ACK、桥接/迁移或容量。若合同回归，回退仅恢复宿主原字典和去掉相应导入、一起回退测试夹具；不涉及数据迁移或运行实例切换。
