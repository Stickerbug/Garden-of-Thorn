# S1：只读 Flask HTTP timing 接缝

本页说明独立适配器、合成测试和开销口径。候选已以缺省关闭接入现有 Flask/Eventlet 宿主；[三态回环合同](<host-baseline.md#L8-L27>)另行验证真实应用。除明确启用后指定响应多一条计时头，既有路由、状态、正文、重定向、鉴权/限流、缓存、ETag、Cookie 和安全头不改。

## 本地集成与撤回

入口是 [`install_http_timing(app, *, enabled: bool = False)`](<../../gtn/transport/http_timing.py#L13>)：

应用在 [Flask 创建后](<../../app.py#L706-L710>)、既有请求钩子前检查 `GTN_HTTP_TIMING`：仅在值为 `1` 时导入适配器并调用 `install_http_timing(app, enabled=True)`。适配器不自行读取环境，也不根据 URL/query/header 临时开启；只有字面布尔值 `True` 安装，重复安装不会重复注册。默认/关闭路径不导入适配器、不注册钩子、不包装 WSGI、无每请求检查或时钟读取。只在隔离本地实验开启；撤回时取消开关并重启，不需要迁移数据。尚无生产启用授权。

启用仅匹配 Flask 已解析的路由模板 `/api/maintenance/notice` 和 endpoint `api_maintenance_notice`，方法限 `GET`/`HEAD`。只给非直通、已缓冲、状态码 200 且还没有 `Server-Timing` 的响应添加一条 `Server-Timing: gtn_app;dur=1.2`（示例，毫秒，一位小数）。原有的 `Server-Timing`，包括重复 header 值，一律不合并、不替换；其他状态（含 304/429/5xx）、流式响应、动态模板、未匹配路由、OPTIONS / 写方法都不加值。计时只在请求私有的 WSGI environ 暂存单调时钟起点；不读取 URL、参数、正文、身份或客户端 header，除该响应头外不记录、聚合或另行发送数据，不改 CORS/Timing-Allow-Origin。

## 指标的边界

`gtn_app` 是从本适配器的 Flask `before_request` 到 `after_request` 的**本应用墙钟段**。按候选的注册顺序，它覆盖后续 before hook、业务分派/响应构建，以及现有 after hook（Flask 反序执行，包括安全头与 Cookie 补充）。不包含请求上下文建立、路由匹配、session 打开/保存、teardown 与响应体迭代/发送。实际区间内发生的 SQL、锁等待和调度停顿只包含在总量，**没有**各自的指标；进入 Flask 之前的代理/服务端排队、DNS/TCP/TLS、网络传输和浏览器端到端时间不在此段，也不能拿其差值推算各环节。Socket.IO/轮询和反代直出的静态文件不在此接缝的范围。

## 当前候选与排除项

根据冻结镜像 `0e233ac09f5f1802488981a897b0900b59b7fc7d` 静态审阅；GET/HEAD 不等于所有中间件均无副作用。 [静态版本刷新](<../../../GTN-audit-source/app.py#L934>)、[活动标签](<../../../GTN-audit-source/app.py#L3252>)和[限流/IP 检查](<../../../GTN-audit-source/app.py#L3274>)仍照旧。

| 固定路由 | 首轮决定与依据 |
|---|---|
| `GET/HEAD /api/maintenance/notice` | **唯一纳入。** [公开处理器](<../../../GTN-audit-source/app.py#L14611-L14615>)只返回[锁内复制的进程内公告快照](<../../../GTN-audit-source/app.py#L14537-L14540>)，已有 `Cache-Control: no-store`。偶发锁等待仍是总耗时的一部分。 |
| `GET/HEAD /api/version` | [版本处理器](<../../../GTN-audit-source/app.py#L24945-L24954>)只返回公开版本，适合作为下一候选；该处理器不设 Cache-Control。确认实际缓存链及 header 重播风险后再审，不能为计时修改缓存策略。 |
| `GET/HEAD /api/healthz` | [健康端点](<../../../GTN-audit-source/app.py#L25650-L25684>)有公开摘要与按直连回环/会话/staff 变化的详情分支；不要对整个模板加公开计时。`/api/health/full` 又有[特权、SQL 和锁探测](<../../../GTN-audit-source/app.py#L25742-L25779>)，排除。 |
| `GET/HEAD /api/cards`、`/api/mods`、`/api/changelog` | 不以 GET 自动入选：[卡表](<../../../GTN-audit-source/app.py#L29971-L29988>)会刷新 Mod 定义、处理内容状态及参数；[Mod 表](<../../../GTN-audit-source/app.py#L30148-L30160>)涉及内容状态与缓存；[更新日志](<../../../GTN-audit-source/app.py#L25875-L25895>)涉及账号、个性化 feed 和 CSRF。 |

启用会额外传输响应头并暴露单次应用时延信号；代理可能添加/折叠头，缓存可能重播旧值。[三态回环合同](<host-baseline.md#L8-L27>)已覆盖实际 Flask/Eventlet、HEAD、现有状态和标头；不能外推到生产代理缓存、负载或时延。保留默认关闭，不向线上发探测请求。

## 合成行为与开销复现

在当前仓库根目录用 Bash 和已配置的本地虚拟环境（不安装依赖）：

```bash
PYTEST_DISABLE_PLUGIN_AUTOLOAD=1 ../GTN-architecture-audit/scratch/runtime/Scripts/python.exe -B -m pytest -p no:cacheprovider -q tests/compat/transport/test_http_timing.py
PYTHONPATH=. ../GTN-architecture-audit/scratch/runtime/Scripts/python.exe -B tests/compat/transport/bench_http_timing.py --samples 1000 --rounds 10
```

[行为契约](<../../tests/compat/transport/test_http_timing.py>)以合成 Flask app/test client 比较原样响应，并注入确定性时钟验证钩子边界。无业务模块 import、socket、生产数据、数据库或社区模组。

[开销探针](<../../tests/compat/transport/bench_http_timing.py>)使用同一简单响应与已缓冲的进程内 Flask test client；五组各预热 200 请求，每轮轮转次序，合计每组 10,000 次；报告每请求 P50/P95/P99 和配对轮中位数差。`off/matched − bare/matched` 是近似 A/A（禁用时钩子未安装，两个独立 app 的噪声对照）；`on/matched` 与同路由裸样对比，`on/other` 与未匹配裸样对比。预设筛查值：两个开启分支的配对轮 P50 差中位数均不高于 +20 μs/请求；超过则重复并调查。若差值处于 A/A 抖动范围，只报告跑分，不能宣称有可分辨的净开销/改善。本探针不验证代理、网络、排队、真实负载或生产容量，不作为上线门禁。

### 本地实测

Python 3.12.0 / Flask 3.1.3 / Werkzeug 3.1.8 / pytest 9.2.0；Windows 11 10.0.26300、Intel64 Family 6 Model 186。合成契约 **22/22 通过**。同次开销结果（单位：μs/请求）：

| 模式 | P50 | P95 | P99 | 配对轮 P50 差的中位数 [min, max] |
|---|---:|---:|---:|---:|
| bare/matched | 120.80 | 248.40 | 386.10 | 基线 |
| off/matched | 124.20 | 262.00 | 427.70 | +2.25 [−15.45, +16.95] |
| on/matched | 132.90 | 280.10 | 442.10 | +7.25 [−3.10, +46.20] |
| bare/other | 121.00 | 253.30 | 404.70 | 基线 |
| on/other | 125.30 | 269.20 | 436.50 | +4.42 [−2.95, +18.75] |

两个开启分支的配对中位差低于筛查值，但都落在 A/A 的轮间波动范围内；匹配分支单轮差也曾达 +46.20 μs。不能据此声称测清了净开销、尾延迟或生产复杂流量表现。默认关闭无热路径插桩的结论来自注册表/时钟断言，而非跑分。

