# S3｜训练 Worker 打包边界

> 以下是第 51 批及以前的普通训练场历史证据。旧 Worker 和下载包已退役。复跑这些专项需使用迁移前的提交。

## 预登记

- 目标：定住下载、ZIP 条目与 Worker 初始化；只将同一打包请求的文件发现结果用于冷缓存构建（显式 opt-in）。默认保留旧双扫描；不改应用/Worker 调用、解释器、模组或原子注册；不触及数据库和外部网络。
- 基线：以固定 oracle 与改动前候选跑同一测试。稳定文件上冷构建的结构门槛为 Python AST、根目录枚举、Mod 目录枚举各减一套；暖命中不得增加这些工作。使用真实 ZIP 除本地测试固定 ZIP 清单时间外不改缓存语义。
- 单机性能目标：opt-in 冷 P50 小于默认；暖 P50/P95 不超过默认的 20% 或 A/A 差幅（取较大者）。20 样本尾值仅观察，不作为上线门禁。所有语义门槛先于计时。

## 不变接口与风险边界

- 服务端 [app.py](<../../app.py#L37309-L37324>) 仍以 `runtime_disabled_content('solo')` 给同一入口传牌与 Mod 禁用配置，以 Flask `send_file` 发送 ZIP 后才设 ETag。客户端 [solo-local.js](<../../static/js/solo-local.js#L40>) 仍启动 [solo-local-worker.js](<../../static/js/solo-local-worker.js#L8-L32>)，同源获取真实 ZIP、在 Pyodide 文件系统解包，再导入训练 runner。
- 根目录 Python 依赖闭包继续按 AST 的静态 `import` / `from … import` 首段匹配现存根文件，并按文件名排序；不是 Python 包级或动态依赖分析。`_python_dependencies()` 返回实时探测的新列表；默认键计算与冷打包都走它。ZIP 项序、DEFLATE 级别 9 与清单格式不变；按后缀筛选的本地 Mod 只被打包，内容及加载顺序由解释器侧实际模块决定。
- [atomic_registry.py](<../../atomic_registry.py#L20-L62>) 读相邻引擎源码，缺件忽略；[mod_spec_v2.py](<../../mod_spec_v2.py#L1879-L1883>) 再合并/扣除原子名。仅记录固定版本解包后的可见文件、注册集合和加载顺序，不据开局 smoke 推断全动态可达集，不改引擎/注册/委托加载。
- 旧 ETag 是 SHA-256 输入版本键，不是 ZIP 全字节摘要：Python 名与内容（含打包器自身），Mod 名/mtime_ns/大小，牌与 Mod 各自排序去重后 repr；同大小同时间戳的 Mod 重写等既有盲点不修。ZIP 仍使用真实文件 mtime 和生成清单时的本地时钟。禁用配置或有效键变化仍清掉进程内一次缓存；响应条件语义以旧入口测试为准。
- opt-in 只在稳定的代码与 Mod 集合中复用本次选择，不是原子文件快照，也不承诺热编辑期间文件/元数据与字节的事务一致。线上热编辑、最老浏览器、低端实机和全注册路径无证，不开默认；若此类场景必须试验，保留旧双扫描并另立门禁。

## 证据与复现

- 同一固定 oracle `0e233ac09f5f1802488981a897b0900b59b7fc7d`，候选分支 `refactor/next`。改生产文件前，旧/旧使用同一实现 SHA-256 `abaaad00f3c396cae5860b59d1fbb541c5ddaa7e2c1f9758de8110dc82afcbe2`，正式物料与合成物料都完成下载、解包、两种解释器的初始化与 `solo_start`。保留读到的原始 LF 字节，不重写换行或改归档时间规范。
- [对照器](<../../tests/compat/packaging/compare.py>) 编译两个 checkout 的真实 Flask 路由及装饰器到测试 app；只替换禁用配置读取，用 Flask test client，不导入会初始化数据库的整个应用，也不侦听端口。只加载 oracle/候选跟踪中的正式 Mod，另在临时目录制作真正的 `.gtnmod` ZIP 和 `.json`；无玩家数据，不运行社区/历史脚本。剥离应用环境，子进程 audit hook 禁止网络/SQLite/再起命令。计时线程不访问 DB 或公网。
- [CPython 探针](<../../tests/compat/packaging/probe_runtime.py>) 从实际 ZIP 解包到新目录；[Worker 探针](<../../tests/compat/packaging/probe_worker.mjs>) 在 Node VM 运行未改动的 Worker，提供同源 ZIP 的内存响应，并将解释器 URL 映射到本地 vendored ESM、WASM、stdlib、lock。Node 特有的可选 `ws` 只提供拒绝创建 socket 的桩；无安装、无 CDN、无浏览器/服务器账号。与真实浏览器或终端网络时延不同。
- [冻结清单](<../../tests/compat/packaging/frozen-oracle.json>) 来自改动前成功的旧/旧：20 个根 Python、生成清单、20 个跟踪 Mod，共 41 项（1,073,030 字节）；合成 ZIP 共 24 项（540,851 字节）。比较原顺序、未压缩字节数和 SHA-256、压缩方法；同机回放还比较归档的 mode。两树正式包 mtime 不同，不跨 checkout 对它的原始 ZIP 摘要或 ETag 做等值要求；合成树固定了每个条目 mtime 与生成清单时钟，同机跨版本原始 ZIP SHA-256 为 `7d28f7eb4976fcf392d8bab3cfef67afe15d0a7b56936d7cf2ac5115d8143b74`。固定时钟仅在测试。
- 正式物料初始化 353/353（定义/允许）；合成 49/7，ZIP 项序不等于注册顺序：`A Package.gtnmod` 在归档/显示上先于 `Z Base.json`，拓扑注册反向（`fixture_base` 再 `fixture_package`）。保留 `Upper.JSON` 打包但不加载；`Ignored.txt` 不打包。两个禁用字段按原格式排序去重、保留 Unicode，消除禁用牌与该 Mod 的可用牌但不删 ZIP 中的 Mod。两种解释器开局事件为 `game_phase` → `solo_state`。
- 此闭包里原子扫描只找到 `game_engine.py`，既不补齐 `game_engine_2v2.py`/`game_engine_urf.py`，也不删静态可达但 CPython smoke 未执行的模块。此次解包注册均见 46 个引擎原子、183 个合法逻辑名；精确集合 hash、注册顺序与观察到的模块导入序列见冻结清单。不能从这些样本推出任意 Mod 或分支的动态覆盖。

环境：Windows 11 build 26300 x86-64，i5-13500H（16 逻辑核）、16 GiB RAM，已有 CPython venv 3.12.0 / Flask 3.1.3 / Werkzeug 3.1.8 / zlib 1.2.13；Node v24.21.0，仓内 Pyodide 314.0.7（解释器 3.14.2）。仅测打包函数墙钟：冷是进程内单条 payload 缓存清空，**不是**冷 OS 缓存；暖为同一进程同键；包含正常 ZIP 读取/压缩（冷）与扫描计数开销，不量下载 RTT、浏览器渲染或内存/并发。每路每温度 20 个样本，P95/P99 用 nearest-rank，n=20 的 P99 是最大值。

在 `GTN-next` 内（本机 MSYS Bash，Node 路径换成已装的可执行文件）执行：

```bash
PY=../GTN-architecture-audit/scratch/runtime/Scripts/python.exe
NODE=/c/Users/HUAYUSHITING/.dsh/dsh-runtimes/dsh-primary-runtime/dependencies/node/bin/node.exe
"$PY" -B -X utf8 tests/compat/packaging/compare.py --samples 20 --node "$NODE"
# 改动前在当时的候选目录执行的 A/A：
"$PY" -B -X utf8 tests/compat/packaging/compare.py --baseline --samples 20 --inventory --node "$NODE"
```

修改后重放 A/A：从只读 oracle 克隆至独立临时 checkout（不使用共享 worktree），检出上述提交并保留 LF，用 `--candidate <临时 checkout>` 将同一 A/A 命令指向仍是旧实现的 checkout。脚本默认要求固定、干净的 oracle；`--inventory` 可输出有序条目；省略 `--node` 只能证明 CPython，不能证明 Worker。

### 改动前 A/A（毫秒）

| 实现 | 冷 AST/根枚举/Mod 枚举 | 冷 P50 / P95 / P99 | 暖 AST/根枚举/Mod 枚举 | 暖 P50 / P95 / P99 |
|---|---:|---|---:|---|
| 冻结 oracle | 40/2/2 | 2385.793 / 3110.065 / 3751.753 | 20/1/1 | 1041.045 / 1271.634 / 1279.055 |
| 改前候选 | 40/2/2 | 2452.582 / 4403.885 / 5241.303 | 20/1/1 | 1675.442 / 2024.374 / 2307.969 |

暖 A/A P50/P95 分别相差 634.397 / 752.740 ms。单机争用显著，结构计数作为硬证据；不外推生产或低端机收益。

## 选择、ETag 与回退

- [宿主打包入口](<../../gtn/content/solo_local_bundle.py#L13-L51>) 保留 `ROOT`、`_python_dependencies()`、`_cache_key(...)` 和 `runtime_bundle(disabled_card_ids=(), disabled_mod_files=()) → (bytes, etag)`。 [服务端打包边界](<../../gtn/content/worker_bundle.py#L19-L91>) 只依赖标准库；它和宿主入口都不进入固定 Worker ZIP。
- 默认未设置环境变量或值不精确等于 `1`：键计算仍实时发现、冷 miss 在原锁内重新发现；设置 `GTN_SOLO_BUNDLE_REUSE_INPUTS=1` 后，冷 miss 只重用本次请求的两个有序选择，暖命中不增加 AST/目录遍数。仍沿用原单条 payload 缓存，键在锁外计算；没有跨请求拓扑缓存、没有缓存规则或注册内容。
- 本报告的原阶段在 ETag 中加入了独立打包器路径和原字节。当前版本输入依次为[宿主入口](<../../gtn/content/solo_local_bundle.py>)与[打包器](<../../gtn/content/worker_bundle.py#L18>)，各取 UTF-8 路径和原字节。归包后旧 ETag 可失效一次，配方和 ZIP 成员不变。同一版本及输入的默认、启用、关闭模式完全相同；模式值不进键。测试按旧字段+此实现文件独立重算键、改变隔离副本的实现字节验证只换 tag 不换 ZIP。
- HTTP 合同仍是强 ETag 及 `Cache-Control: private, max-age=300`、`application/zip`、旧文件名；GET/HEAD 仍为 200，Range `bytes=0-15` 仍为 206。匹配与不匹配的 `If-None-Match` 都保留旧 200，不引入 304：真实路由先构造 `send_file` 响应，再附加输入键。
- 发现启用态失配、热改 Mod/源码无法排除、兼容验证不足或性能防退失败，由维护者移除该环境变量（或设 `0`）并按正常本地进程生命周期重启；现有默认双扫描路径保留。若需恢复打包器版本，由维护者回退本切片为旧入口版本，保留旧物料与 ZIP 清单合约。换回旧打包器仅重新获取对应版本 validator，不需改浏览器解包器或迁移数据。未批准任何部署/开关启用。

### 改动后四路对照（毫秒，差分退出码 0）

| 实现 | 冷 AST/根枚举/Mod 枚举 | 冷 P50 / P95 / P99 | 暖 AST/根枚举/Mod 枚举 | 暖 P50 / P95 / P99 |
|---|---:|---|---:|---|
| 冻结 oracle | 40/2/2 | 2948.466 / 4376.341 / 6219.773 | 20/1/1 | 1268.055 / 2361.149 / 2624.386 |
| 候选默认 | 40/2/2 | 2804.148 / 3390.697 / 4138.366 | 20/1/1 | 1405.033 / 2074.782 / 2384.870 |
| 候选启用 | 20/1/1 | 1531.286 / 2079.287 / 2232.570 | 20/1/1 | 1419.479 / 1861.367 / 2261.899 |
| 候选关闭重启 | 40/2/2 | 2710.066 / 4361.620 / 4430.132 | 20/1/1 | 1657.078 / 1925.052 / 2167.361 |

启用对同轮默认：冷 P50 -45.4%，暖 P50 +1.0% / P95 -10.3%，满足预登记门槛。四路均通过冻结条目、实际下载→解包→初始化、合成禁用、注册/顺序与开局对照。在固定 mtime 的合成样本，oracle ETag 为 `9a2a33d755758501dcca7f6ad492037b7c799e7444ec32bfc480a89b4646883d`，新版三路均为 `e577dab4cc1f8395bc09e90a880bf3648a92020cc978c48b5183046cb34cda38`，四路真实 ZIP 字节相同；同一候选 checkout 三路正式 ZIP 字节及 ETag 也相同。未测线上、浏览器真机、动态 Mod 热交换及部署环境，旗标继续默认关闭。

### 原有回归

```bash
export PYTHONUTF8=1 PYTHONIOENCODING=utf-8 PYTHONDONTWRITEBYTECODE=1
"$PY" -B -X utf8 -m unittest discover -s tests -p test_solo_local_frontend.py
GTN_SOLO_BUNDLE_REUSE_INPUTS=0 "$PY" -B -X utf8 -m unittest discover -s tests -p test_solo_local_bundle.py
GTN_SOLO_BUNDLE_REUSE_INPUTS=1 "$PY" -B -X utf8 -m unittest discover -s tests -p test_solo_local_bundle.py
```

前端契约 5 项通过，旧打包回归在关闭、开启各 1 项通过。Windows 上旧回归自启的解释器也必须继承 UTF-8；仅给父 Python `-X utf8` 曾使现有测试的 stdout UTF-8 解码失败，设置环境后通过，不更改该测试。
