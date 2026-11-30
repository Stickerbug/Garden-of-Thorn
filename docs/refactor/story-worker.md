# S3｜故事经典 Worker 与合法检查点

**结论：两臂都通过，只有测试和记录。** 在冻结 `0e233ac09f5f1802488981a897b0900b59b7fc7d` 与当前候选运行真实经典 Edge Worker、原浏览器桥及原 Flask 路由；普通单人旅程首步的 Worker 原始摘要经真实服务重放校验、保存并恢复。未改内容代、规则、发布资产、生产入口或默认 rollout；此结果也不批准打开默认开关。

## 复跑与隔离

从候选仓库根目录执行（PowerShell；用本机已有的两个解释器，不安装、不联网）：

```powershell
$ServerPython = (Resolve-Path '../GTN-architecture-audit/scratch/runtime/Scripts/python.exe').Path
$Edge = 'C:/Program Files (x86)/Microsoft/Edge/Application/msedge.exe'
# 现有带 Playwright 1.65.2 的 CPython 3.12；这里用本机的 py -3.12。
py -3.12 -BI -X utf8 tests/compat/story-worker/run.py --server-python $ServerPython --edge $Edge
# 不占 Edge 窗口的静态/真实 Flask 登录与默认门禁验证；不是 Worker 通过。
& $ServerPython -BI -X utf8 tests/compat/story-worker/run.py --server-python $ServerPython --preflight-only
```

[驱动](<../../tests/compat/story-worker/run.py>)复用[训练探针](<../../tests/compat/worker-browser/run.py#L72-L164>)的拒绝代理和临时浏览器配置方法，但只提供独立故事资产和四条合法 POST。每臂独立进程、独立从零创建的 SQLite、独立浏览器与配置；Flask test client 接收浏览器同源 JSON、Origin、Cookie，并把原路由生成的签名 Cookie 放回浏览器，不替换鉴权、规则、seed、复演或提交。仅绑定 `127.0.0.1`，代理从不转发，另有 HTTP/HTTPS `.invalid` canary、Host/路径/方法白名单和禁 Service Worker；应用子进程限制 DNS、非回环 socket、DB 路径和写范围。只检查固定 checkout 的追踪部署文件、根源及 20 个官方 Mod 路径，不读玩家/旧个人 DB，不接受外来 Mod。每臂 Flask 进程开始时没有 `GTN_STORY_LOCAL_MODE`、本地 mode 文件不存在：匿名 start **401**，实际合成账号登录 **200**，带会话 start **403 local_mode_disabled**。随后才在这一临时进程中用原生环境变量设置 `all`，退出即消失；没有写开关文件。

- 本次：Windows 11 26300，Edge **158.0.4370.45**、Playwright **1.65.2**、两个本机 CPython **3.12.0**，Flask **3.1.3**、Werkzeug **3.1.8**、SQLite **3.42.0**。
- [静态与 Flask 预检](<../../tests/compat/story-worker/.runs/preflight-k6v7n9eu/report.json>)、[完整报告](<../../tests/compat/story-worker/.runs/compare-wicck_mx/report.json>)、[冻结轨迹](<../../tests/compat/story-worker/.runs/compare-wicck_mx/frozen/transcript.json>)、[候选轨迹](<../../tests/compat/story-worker/.runs/compare-wicck_mx/candidate/transcript.json>)均为忽略的本机合成产物；复跑打印新的目录。冻结树验证前后干净。

统一入口用 Python 隔离模式 `-I`。首轮串行门禁先在导入本地同目录夹具时报 `ModuleNotFoundError: No module named 'api_fixture'`，未执行故事场景；驱动现按明确文件路径加载同一夹具，保留 `-I`、子进程守卫和场景断言。第二轮串行因故事站还直接调用旧 `FixtureHTTP(content)` 而在构造时退出，未触发 Worker；现与训练探针统一走 `bind_fixture(content)`，仅分配浏览器允许的高位回环端口，不改端口安全策略或场景。

## 真实调用合同及结果

1. 原[浏览器桥](<../../static/js/story-local.js#L73-L99>)调用 `new Worker(url)`（无 module 选项）。[故事 Worker](<../../static/story-engine/engine-worker.js#L69-L82>)走其独立 [Pyodide 0.26.4](<../../static/pyodide/pyodide-lock.json>)（WASM CPython **3.12.1**、Emscripten **3.1.58**），不是训练 ZIP 或训练 Pyodide。两臂各实际 GET 五个解释器资产，以及七个 Python 源各一次，按 [Worker 声明](<../../static/story-engine/engine-worker.js#L10-L19>)的顺序：story_verify → story_content_model → story_character_content → story_events_12 → story_content → story_engine → story_mode。页面与桥在刷新前后各取两次，Worker 脚本只取一次，共每臂 **17 GET**。两臂 deny proxy 各观察到 HTTP GET/HTTPS CONNECT 拒绝 canary（各 2 次）；另 6 次背景尝试也仅到不转发代理。
2. 真[登录](<../../app.py#L24276-L24320>)后原桥调用真实 [start/resume/checkpoint 路由](<../../gtn/transport/story_http.py#L136-L171>)，新 run 的普通花花（`common_flower`）通过原[桥 apply](<../../static/js/story-local.js#L192-L218>)发 `start_journey(garden, normal, standard)`。正常状态由 `journey_setup@1` 到 `blessing@1`，有 3 个祝福选项、唯一事件 `journey_started`、Worker 主轨迹 `ready → result → ready`；没有升层，所以由原桥[显式 checkpoint](<../../static/js/story-local.js#L221-L244>)。探针仅用原生 Worker 子类附加监听来读原始消息，未替换 Worker 发送、资源或结果。[本地场景](<../../tests/compat/story-worker/case.js>)要求实发 JSON 只含这一正常动作、`seq=1, kind=floor, floor=1, prev_digest=''` 和原始摘要。
3. 原[服务校验](<../../gtn/application/story/story_local.py#L218-L325>)调用真实[确定性重放与摘要比较](<../../gtn/rules/story_verify.py#L115-L177>)，在临时库以 `verified` 状态[写入检查点](<../../gtn/storage/story_checkpoints.py#L205-L276>)。两臂均接受 200、seq 1、action_count 1，`client_digest == server_digest == 原 Worker digest`；收据的完整 JSON 状态及[显式 resume](<../../gtn/application/story/story_local.py#L328-L352>)的完整 JSON 状态都与 Worker 相同。桥待上传动作数 1→0。随后 [刷新再 start](<../../tests/compat/story-worker/restore.js>)，原桥在新 document 透过自己的 resume 恢复已保存的 seq 1、floor 1、blessing 和相同摘要；不启动新 Worker 或重算动作。真实浏览器 POST 序列 login→start→resume→checkpoint→resume→start→resume，每个 200，登录后确带 Flask session Cookie。
4. 两个真实 Flask run 保留原随机 seed，故各自摘要不要求相等；额外给候选同一个真实 Worker 送冻结 arm 的**完全相同**初始态、seed 和普通动作，仅去运输计时字段，完整状态/有序事件/phase/floor/digest 都相等，不把该对照动作另送 Flask。固定输入摘要是 `sha256:0da97a72af47fc0600656fd2890ef8eab788a6ba3a01b3fae8fbdf8e3ccfe4b9`（也是此轮冻结的实际已校验摘要）；候选自己真实 run 的已校验摘要是 `sha256:bae3175a63c00ea1b194c3b699c0f4fc750bf443924f58df5a720ac0798bb68a`。逐臂原始摘要/chain、HTTP 轨迹及资源 SHA-256 见完整报告；不把真实随机内容跨局归一化。

## 冻结部署副本的历史差异

两树交付 Worker SHA-256 `49841765339bba033ec12c97568d5558717c65689b498f4ef0b5108bfaf9e4db`、桥和七个交付 Python 及五个解释器文件字节各自相同。**该轮历史验收中，交付副本与当时同树宿主源**只有 5/7 一致，这是冻结版已经存在的现象；不覆盖、不新拷贝、不修：

| 文件 | 交付 SHA-256 | 当时宿主源 SHA-256 | 精确边界 |
|---|---|---|---|
| [浏览器摘要](<../../static/story-engine/src/story_verify.py>) / [服务端验证器](<../../gtn/rules/story_verify.py#L87-L177>) | `5557f79284a8be5e58c0b99316af6c58382adb5079710c0baf986a5ec24aefbf` | `3ef40d878328e4d0952908ce3ef5c42e42531c06e17c56db5137a4be005737a2` | 公共摘要帮助函数共享，服务端额外有动作规范化和重放。 |
| [交付内容](<../../static/story-engine/src/story_content.py>) / [宿主故事内容](<../../gtn/content/story/story_content.py#L4698-L4758>) | `efe3121511f2a561a16319225e8c39ad47e8328e6ea45ce20291fee9cea35c04` | `d5b33b9cb0531ee492accccd28d85d7ef1d6a776451ff9d63579bf559457fae1` | 宿主额外在内容 payload 副本补天赋贴图 URL，不改 `STORY_RELICS` 本体。 |

此用例两树的内容代均是 `story-redesign-10-4debdf6ac928`；不据此宣称整局、所有内容或更多代次等价。

## 单次观测和未覆盖

每臂 n=1，毫秒。冷为独立进程新建 Worker；暖 boot 是**同一个** live Worker 的 memoized ready，未重新取七个源，不是 HTTP 缓存命中；热 step 是已就绪 Worker。Worker `bootMs` 在开始取七个源**之前**结算；页面 cold boot 包含串行资源请求、写文件/导入、浏览器调度等，不能用两数相减认定单项成本。

| 样本 | 冻结 | 候选 |
|---|---:|---:|
| 页面 cold boot | 1792.2 | 2095.8 |
| Worker 解释器 bootMs（取源前） | 1433 | 1537 |
| 页面同 Worker warm boot | 0.4 | 1.0 |
| 页面 warm step / Worker apply | 8.3 / 6 | 17.9 / 13 |
| 页面 checkpoint / 服务 verify | 16.9 / 2 | 34.3 / 6 |
| 页面显式 resume / 新文档重新 start+resume | 29.8 / 34.0 | 49.4 / 44.1 |

不做性能判定（无尾样/线上网络/低端设备）；不是完整游戏页面、真实浏览器矩阵、真实历史存档、进程重启后恢复、战斗结束/跨层自动上传、故意拒绝、异常控制字段、结算或奖励的验证。保留原流程和默认 off；若门禁未来失败，先保持原资产/路由与 off、保留首个差异，独立检验，不以 regenerated assets 或修改摘要放行。本切片仅新增可删除的测试/文档，无生产切换或数据迁移需回退。
