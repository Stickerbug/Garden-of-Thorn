# S3｜故事冷启动：交付源码同代单包（仅离线试件）

**结果：离线 A/A/B 与拒绝用例通过；保留原经典 Worker 和默认路径，不接入单包。** 一份包可取代七个 **源码**请求，但当前 HTML、桥、Worker 和静态源没有可验证的同代绑定，也没有真实浏览器时延、兼容或运营回退证据。与[训练 ZIP](<runtime-bundle.md>)及其 Pyodide 不是同一路径。

## 现行合同与取材

- [实际页面模板](<../../templates/story.html#L806-L809>)的桥是 `/static/js/story-local.js?v={{ static_version }}`；[应用的静态版本](<../../app.py#L893-L936>)是可刷新的缓存标识，不是整代发布收据。[原桥](<../../static/js/story-local.js#L73-L99>)只传一个固定 `/static/story-engine/engine-worker.js` URL 给经典 Worker，不传 module 选项或版本。Worker 的[解释器路径和顺序表](<../../static/story-engine/engine-worker.js#L10-L19>)也是固定的：[启动](<../../static/story-engine/engine-worker.js#L69-L82>)先启动 Pyodide，然后按序 GET、解码和写入七份源，最后导入；保留[消息和异常合同](<../../static/story-engine/engine-worker.js#L110-L133>)。给桥加查询参数不能钉住它后续打开的 Worker 或 Worker 打开的源。
- 只从相邻冻结工作区的 Git blob `0e233ac09f5f1802488981a897b0900b59b7fc7d` 取包。两树的[物料预检](<../../tests/compat/story-source-pack/run.py#L42-L59>)要求源码目录恰为七个追踪文件，模板、桥、Worker、五个解释器文件及七源均与固定版本逐字节相等；冻结树前后干净。交付的验证器和内容文件与同名根源历来不同（[真实 Worker 承接证据](<story-worker.md#L32-L41>)），不从根源重建，不含 Mod 或第三方下载。

| 次序 | 原样携带的交付成员 | 原始字节 |
|---:|---|---:|
| 1 | [story_verify.py](<../../static/story-engine/src/story_verify.py>) | 3,066 |
| 2 | [story_content_model.py](<../../static/story-engine/src/story_content_model.py>) | 24,075 |
| 3 | [story_character_content.py](<../../static/story-engine/src/story_character_content.py>) | 52,198 |
| 4 | [story_events_12.py](<../../static/story-engine/src/story_events_12.py>) | 19,690 |
| 5 | [story_content.py](<../../static/story-engine/src/story_content.py>) | 334,281 |
| 6 | [story_engine.py](<../../static/story-engine/src/story_engine.py>) | 564,913 |
| 7 | [story_mode.py](<../../static/story-engine/src/story_mode.py>) | 12,554 |

## 可重复运行

在 GTN-next 根目录，用现有审计 venv 和本机 Node；不安装软件、不联网、不启 Edge 或应用、不打开任何库：

```powershell
$Python = '../GTN-architecture-audit/scratch/runtime/Scripts/python.exe'
$Node = 'C:/Users/HUAYUSHITING/.dsh/dsh-runtimes/dsh-primary-runtime/dependencies/node/bin/node.exe'
& $Python -BI -X utf8 tests/compat/story-source-pack/run.py --node $Node --baseline-only
& $Python -BI -X utf8 tests/compat/story-source-pack/run.py --node $Node
```

- Windows 11 26300，宿主 CPython **3.12.0**、Node **v24.21.0**，冻结故事 Pyodide **0.26.4** / WASM CPython **3.12.1** / Emscripten **3.1.58**。命令打印全新的忽略目录，此次[实现前基线](<../../tests/compat/story-source-pack/.runs/baseline-tpfaryp3/report.json>)与[完整对照](<../../tests/compat/story-source-pack/.runs/compare-3cyhmoyg/report.json>)均 exit 0；产物和完整合成状态不入 Git。
- [驱动](<../../tests/compat/story-source-pack/run.py#L85-L140>)另起 Node，Node 只获夹具目录和本次运行目录的读取权限，无宿主写入、子进程或 worker_threads 权限。[适配](<../../tests/compat/story-source-pack/classic.cjs#L26-L95>)切断宿主常用 Node 网络入口（观察尝试 0），VM 无 Node API；内部按精确路径在内存响应原始浏览器版 JS、asm、WASM、stdlib 和 lock 文件。没有监听 socket，也没有请求真实 URL。这是对已知固定代码的离线探针，不是可运行不可信代码的通用沙箱。初始把解释器当 Node 原生包加载因 `process.binding` 被 Node 权限拒绝而失败；改用浏览器模式、补当中的 `structuredClone` 后跑通，未放宽权限或替换 WASM。

## 构造、失配和回退

[构造器](<../../tests/compat/story-source-pack/run.py#L70-L77>)以 `GTNSTORYSRC\x01` magic、4 字节大端索引长度、紧凑规范 JSON v1（键排序，成员含 name/bytes/sha256），再接七份**原始 bytes**，不转码、不改行尾、不填路径。两次构建完全相同。独立可信的**试件构建输入** `descriptor` 绑定模板源、桥、Worker、解释器五件及 pack 长度、整包摘要和七成员；epoch 为规范描述符 SHA-256，包路径同时绑定 epoch 和 pack SHA-256。模板源 hash 不是个性化 HTML 响应体 hash；真实页面是否从可信发布选择取得该 epoch 仍未证明。散列证明与预先可信描述符相等，不认证发包方，不给相同旧 URL 加任意信任。试件 pack 为 **1,011,657 B**，SHA-256 `064f79007c94d959c696c84b0fca0e19b350effec217df30ef9751e4eda3947f`，epoch `aa7bc60b3c0f11d29f3e8861a426d35111430c75da8c25a650d9a48bae86616b`。

[只暂存的校验器](<../../tests/compat/story-source-pack/source-pack.cjs#L28-L82>)先校验页面、桥和 Worker 三处代次及实际物料，再取固定路径；校验期望状态/最终路径、不接受重定向，检查包长（上限 2 MiB）、整包 SHA-256、magic、索引长度（上限 4 KiB）、规范索引及精确成员名称、次序、长度、SHA-256、无尾随数据。七件完整通过才向 Worker 适配器交付只读接口；修改运输缓冲或读取所得的副本不改变已验证内容。真实客户端仍需安全地限制**接收过程**的字节和中止行为；本地只校验已缓冲响应。

| 对照 | 观察与断言 |
|---|---|
| **A/A 冻结旧路径** | 两个新 VM 各启动冻结原 Worker JS 和真实 WASM，各为 7 次按序源码读取与 7 次真实私有 FS 写入，之后才导入。原桥探针确认模板引用/单参数 classic URL。第三源 404 时遗留 **2** 次源码写入、无 Python 调用；同一 Worker 再 boot 复用该拒绝，不重新取。 |
| **B 先验包再启动** | 只向内存传输请求 **1** 次包；验证结束才启动同一字节的经典 Worker + WASM。原 Worker 的 **7** 个 fetch 由测试适配器在内存返回已验成员，不是额外网络请求。每份写入后从真实 FS 读回原始字节核对。A/A/B 均重复同一 live Worker boot，新增源码读取 **0**；这是 memoized ready，不是 HTTP 暖缓存。 |
| **19 个交付反例** | 错/缺代次、描述符标记与实物不符、成员顺序变更（**7** 例，0 次包请求）；缺包、传输失败、跳到或直接返回前代 URL（字节相同也拒绝）、截断、等长改动（**6** 例，各尝试 1 次）；外层 hash/长度已改成与错误产物一致时，仍拒绝错 magic、越界/非规范索引、成员不匹配/短读及尾随数据（**6** 例，各 1 次）。全部在启动前拒绝，Worker/FS 源写/Python 调用均 **0**，不逐文件补取或混代。所谓前代只是不同标签的合成描述符，不尝试公开或历史服务。 |
| **已验包后的第三次写失败** | 不证明 FS 写事务原子性：故障的独立 VM 内确有已写 **2** 件、无 Python 导入、无 ready；同 VM 不重跑也不补取。不再使用失败 VM，另起旧路径 VM 并核对真实 FS 不含这七件，重新取 **7** 件、FS 逐件同哈希，合法动作结果和有序事件完全恢复。测试没有自动把坏包转旧 URL 或把私有 FS/模块搬过去。 |

[合法对照](<../../tests/compat/story-source-pack/classic.cjs#L178-L211>)用交付构造器和[此前真实 Edge 的 checkpoint 场景](<story-worker.md#L25-L30>)固定输入：普通花花，`journey_setup@1 → start_journey(garden, normal, standard) → blessing@1`，3 个祝福、唯一事件 `journey_started`，消息 `ready → result → ready`。只排除已断言形状的 Worker 运输计时，比较完整 state、事件顺序、phase/floor 和原摘要；内容版 `story-redesign-10-4debdf6ac928`，固定输入 SHA-256 `d445862b06adec1a7288ac079f65ae411088b594dcc3f4280c2b63901b10e50c`，全结果 SHA-256 `3c884ad1fca42ac19f34b74ac7edfc277b9addc13ac2aca9604c314ce3d4b19d`，Worker 摘要 `sha256:0da97a72af47fc0600656fd2890ef8eab788a6ba3a01b3fae8fbdf8e3ccfe4b9`。本次没重跑 HTTP checkpoint/resume，不把此前独立合法浏览器证据外推成单包已通过真实浏览器。

## 可期收益与不得预先认定的事项

- 仅源码段：原始七件 **1,010,777 B** → 单包 **1,011,657 B**（+880 B）；以 CPython `gzip.compress(..., mtime=0)` 离线估算，分别压缩共 **219,374 B** → 单包 **218,129 B**（−1,245 B，约 **0.57%**）。不代表 HTTP 协商后网络字节。解释器五件（磁盘合计 **13,780,118 B**）未动。收益假设是降低冷启动源码瀑布的请求依赖，而非压缩率或规则执行变快。
- **7 → 1** 是按独立源码请求模型，不是 6 个实测 RTT，更非整页请求差。HTTP/2/3、已有连接、缓存、多路复用和拥塞窗口会改变结果；并行取七件也可能去掉串行等待，但必须同代、先集齐再写，仍有七个请求。单包会放大单件失效后的重新下载与峰值内存；校验、拷贝和整包末字节等待可能抵消收益。`bootMs` 在取源码前结束，不是本优化的判据。
- 冷（新浏览器配置或清缓存）、跨 Worker HTTP 暖（新 Worker、有缓存）、同 Worker 暖（只 memo）分开。若任何页面/桥/Worker/锁定物料不一致，不能在现有页面手上偷换新版；未批准新旧选择合同前，继续原默认和既有版本路径，无数据或模式迁移。

## 后续真实 Worker A/A/B（设计，未运行）

1. 单独获批后复用[既有真实 Edge 夹具](<../../tests/compat/story-worker/run.py>)的受限回环、拒绝代理、新 profile、不可对外及固定合成账号/旧真实服务 checkpoint/resume。**A** 用冻结页面/桥/原经典 Worker + 七源，**A′** 用候选默认旧路径；守住本次已有的 URL、跨页、鉴权、完整 JSON 和原摘要兼容，另采 A/A 噪声。**B** 仅试验服务器服务独立的同代静态入口，仍 classic、同五份解释器；拿绑定到本地发布目录的可信描述符，真实 HTTP GET 一包并全验，可靠写入新的私有 FS 后才执行同样的 Python imports 和消息协议（不能用 Playwright 拦截七个 GET 假装减少了实际请求）。生产模板、Worker 与部署不因这一轮变更。
2. 同浏览器、相同固定输入比较完整逐动作事件/phase/floor/digest，真实 login → start → 合法动作 → checkpoint/verify → resume → 新文档恢复，再覆盖跨层自动上传、正常战斗/重放、独立合法存档以及页面的 ready/error/retry。模拟页面、桥、Worker、解释器/包错代、老缓存、缺包、短传输、慢网/超时、解码/写/导入故障与回退；核对无部分可用状态、无混代的 FS/模块及无额外写入服务器。失败只允许停止，或销毁新 Worker 后由**已批准并整组保留**的旧入口在匹配页面重新启动；没有全套旧物料或服务端读兼容则不自动回退，不照搬半途状态。试件只证明空 VM 旧路径回退，没测发布窗口、旧端真实 cache 和恢复寿命。
3. 如果另批计时，以相同 SDK、页面和动作预登记 A/A 容差及 B 退化门，记录资源调度、连接/请求响应阶段、校验及 FS/import、页面可操作时间、字节、内存、错误和回退率。在同机低端/旧浏览器与有限带宽/有延迟配置中随机交替 A/A/B 足够样本，分别列冷/HTTP 暖/同 Worker 暖的 P50/P95/P99 和支持区间。要决定采用单包或有界并发七件，只能以同代和错误兼容先通过、再有端到端指标改善为依据；没有通过便保留原路径。发布绑定、切换和保留旧代由维护者另行签认。
