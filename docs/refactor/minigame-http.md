# 小游戏公开 HTTP 移根（task-84）

从 [task-78 审查候选](<../../../GTN-architecture-audit/scratch/structure-batch3/minigame-http/README.md>) 落地三张公开页面和两个 Service Worker 脚本处理器。仅迁 transport 归属，不改玩家逻辑、客户端、模板、资产、票务、结算、Socket.IO 或宿主 worker。实际 Flask 实例保持不变；[新模块](<../../gtn/transport/minigame_http.py>) 定义五个完整 handler，根没有同名转发壳、重复路由或 Blueprint 名称前缀。

| 原注册顺序 | URL | endpoint | 候选 handler | 冻结源码 |
| --- | --- | --- | --- | --- |
| 1 | `/minigame` | `minigame_hub_page` | [minigame_http.py:29–55](<../../gtn/transport/minigame_http.py#L29-L55>) | [app.py:41058–41084](<../../../GTN-audit-source/app.py#L41058-L41084>) |
| 2 | `/minigame/2048` | `minigame_2048_page` | [minigame_http.py:58–86](<../../gtn/transport/minigame_http.py#L58-L86>) | [app.py:41087–41115](<../../../GTN-audit-source/app.py#L41087-L41115>) |
| 3 | `/minigame/suika` | `minigame_suika_page` | [minigame_http.py:89–118](<../../gtn/transport/minigame_http.py#L89-L118>) | [app.py:41118–41147](<../../../GTN-audit-source/app.py#L41118-L41147>) |
| 4 | `/minigame/suika/sw.js` | `minigame_suika_service_worker` | [minigame_http.py:122–133](<../../gtn/transport/minigame_http.py#L122-L133>) | [app.py:41406–41417](<../../../GTN-audit-source/app.py#L41406-L41417>) |
| 5 | `/minigame/2048/sw.js` | `minigame_2048_service_worker` | [minigame_http.py:136–147](<../../gtn/transport/minigame_http.py#L136-L147>) | [app.py:41420–41431](<../../../GTN-audit-source/app.py#L41420-L41431>) |

[页面组组合点](<../../app.py#L40495-L40501>) 保持在 coop demo action 与 Suika state 之间；[SW 组组合点](<../../app.py#L40760-L40763>) 保持在 Suika leaderboard 与门票 status 之间，先 Suika 后 2048。五条保持 `GET/HEAD/OPTIONS`、原 endpoint 和 strict slash；宿主根 41,263 → 41,159 行（−104），transport 147 行。页面使用原游客守卫、聊天角色、审计函数及热读静态版本；开关关闭回 503，未登录仍可游玩但不能读取账号存档/排名同步。登录玩家仍用原一票 600 秒入口，未启用休眠免票窗口。脚本按原目录响应原文件字节、`application/javascript`、`Cache-Control: no-cache`、`Service-Worker-Allowed: /minigame/<游戏>`，不增加 scope。原 [宿主 Cookie 与 CSP](<../../app.py#L705-L750>)、[安全响应头](<../../app.py#L3120-L3137>) 和 [启动顺序](<../../app.py#L41132-L41159>) 不动。

## 真实隔离门禁

沿用 [compare](<../../tests/compat/minigame-package/compare.py#L194-L240>) 和 [scenario](<../../tests/compat/minigame-package/scenario.py#L173-L323>)。一份冻结端原生合成 SQLite 备份逐字节复制到各独立臂；比较器在两冻结臂实际相等后才启动候选。所有 HTTP 使用真实 Flask test client 在进程内模拟同源 HTTPS、真实合成账号登录，无监听、浏览器或真实环境访问。原 [Python 审计守卫](<../../tests/compat/minigame-package/compare.py#L29-L63>) 及业务/SQL 断言不变；候选 [所有权检查](<../../tests/compat/minigame-package/compare.py#L113-L121>) 核对五个实际 view 的模块、名字、根无同名别名。两端都观察三个游客页和三个账号页的完整正文哈希（只归一化 CSP nonce）、原返回链接、登录 Cookie 属性、每个页面 nonce 与头匹配、安全头与 Cache/Vary、关闭开关后的三页 503／两脚本 200。两条 SW 验 GET 原始字节、HEAD、OPTIONS Allow、条件请求 304 及原 scope；ETag、Last-Modified 和长度在同一臂的 GET/HEAD 内核对，避免将不同物理 checkout 元数据当成行为差异。

从两树共同父目录运行（隔离审计 venv、事先获准独占窗口）：

```bash
GTN-architecture-audit/scratch/runtime/Scripts/python.exe -I -B GTN-next/tests/compat/minigame-package/compare.py --oracle-only
GTN-architecture-audit/scratch/runtime/Scripts/python.exe -I -B GTN-next/tests/compat/minigame-package/compare.py
```

| 收据 | 退出码 | 实测工具耗时 | 结果 |
| --- | --- | --- | --- |
| 单独冻结 A/A（迁运行源前） | 0 | 149 s | A/A equal；不导入候选 |
| 完整 A/A → B（迁运行源后） | 0 | 62.2 s | A/A equal；A/B equal；B 原生挂载 `gtn_transport.minigame_http` |

- 冻结 SHA `0e233ac09f5f1802488981a897b0900b59b7fc7d`；候选本地 `refactor/next`，HEAD 同 SHA，实际工作文件见下。Python 3.12.0 / SQLite 3.42.0；两次干净退出，无留存运行作业；各次网络、进程、文件越界、SQLite 审计自检均 `blocked`。两个窗口耗时不同，不作为性能指标。
- **57 HTTP / 8 SQLite 表**（另核对资产与流水），两次归一化观测 SHA-256 同为 `e206f1d92711eafd38093e1bf70c9b3f1d899961079f6c2bf233ac9776faee11`。各次按同源备份派生各臂；备份本身含注册盐等，不要求跨运行相等：独立 A/A `e9e7d433887d3dcd19a2d19e921bbe3e36df76fa16ed32cee1b5f40540f5837f`，完整 A/B `d6acc4cbdb335e4fbbaea6a7d65e0db85b30890b91d5f13e3fdf2ffed479c0d5`。
- 合法 2048 限时局：84 个动作、检查点 64、536 分、10 荆露；Suika：24 次投放、127 分、12 荆露。两条结算流水，重复退出不重复入账。旧 v1 的 16 格棋盘与 999 分留存、不进现榜。原普通存档、票务拒绝/恢复、归属和隔离断言不变。
- 静态 `git apply --reverse --check`、`git diff --check`、UTF-8 AST、provider 与原审查补丁逐行一致均通过。运行 B 前后这四个输入 SHA-256 相同：

| 文件 | SHA-256 |
| --- | --- |
| [app.py](<../../app.py>) | `bf2e494224972317d3968a0c5332d10f1c1302869898cf3f4360fd10ca09dbfa` |
| [minigame_http.py](<../../gtn/transport/minigame_http.py>) | `8cc10468590afdaf9bb43b0e31f1b2817bd71f5fe309bf6c5d121292ae54afda` |
| [scenario.py](<../../tests/compat/minigame-package/scenario.py>) | `193f14ad6c42e342ff80338dcc6f38467d5788be87429830185e7240a5adc97b` |
| [compare.py](<../../tests/compat/minigame-package/compare.py>) | `7e6777e1fd58da70660b1071c976b17ed941c40111aa3969044efe34b1d5d843` |

## 未覆盖、发布与撤回

- 非浏览器/代理实测：没有证明 SW install/activate、同源缓存共存、离线首次启动、弱网、边缘 HTTPS 头或宿主定时 worker 的实际时序。继承风险：两个 SW 激活都可能清除对方的同源缓存（[2048](<../../static/minigame-2048/sw.js#L48-L53>)、[Suika](<../../static/minigame-suika/sw.js#L57-L62>)），窄 scope 不隔离 CacheStorage；现状仍不缓存账号 HTML 或 API，不应宣称离线刷新可开局。本切片不修策略，不修改处于关闭状态的免票窗口。
- 不改中央 runner / [release-tree](<../../tests/compat/release-tree/check.py>)。收据时 [NEW_SOURCE](<../../tests/compat/release-tree/check.py#L43-L55>) 及 [模块收录](<../../tests/compat/release-tree/check.py#L190-L201>) 尚无此 provider；交由中央集成者登记 `gtn_transport/minigame_http.py`、确认原脚本字节并单独收发布树凭据。本切片的 A/B 不能替代该门禁。
- 如撤回：成组撤回两处 installer 与 provider，并撤掉依赖该模块的候选 fixture 所有权检查或同时回撤本增量；释放已登记的中央发布项须由其负责人处理。无 schema、游戏数据和缓存版本变更，无数据迁移需逆转。
