# S3｜训练 Worker 实浏览器动作与打包差分

> 以下是第 51 批及以前的普通训练场历史证据。旧 Worker 和下载包已退役。复跑这些专项需使用迁移前的提交。

## 边界与运行方法

本切片只新增验证夹具与文档，不改应用、Worker、引擎、打包器或 Mod，不启用部署开关。固定 oracle 为相邻的 `GTN-audit-source`，提交 `0e233ac09f5f1802488981a897b0900b59b7fc7d`。默认三路是 **oracle 旧打包器、候选默认、候选 `GTN_SOLO_BUNDLE_REUSE_INPUTS=1`**；每路新起一个 CPython 打包子进程、一个临时 profile 的真正 headless Edge 和一个独立的训练页/模块 Worker。

- [打包输入适配器](<../../tests/compat/worker-browser/bundle_input.py>)复用 [task-12 固定清单](<../../tests/compat/packaging/frozen-oracle.json>)、原路由 AST 和预检。运行实际已装饰的 `GET /api/solo-local-runtime`，Flask test client 中只注入合成设置（禁用牌/Mod 均为空）；不 import 全应用、不初始化 DB。验证 41 个有序 ZIP 成员/解压校验/成员 SHA-256、强 ETag 独立计算、原内容类型/文件名/缓存头、同进程第二次请求命中同一缓存对象。产出是真实 ZIP，不重新压缩/替换任何成员、不固定生产时间戳。正式 Mod 和 Python 输入全部是冻结清单相同字节；运行设置和开局牌组为合成输入。
- [回环探针](<../../tests/compat/worker-browser/run.py>)只向 Edge 提供这份原始 ZIP、测试空页、原样 Worker 和本地 vendored Pyodide 五个必需资产（ESM 入口、WASM glue、WASM、stdlib、lock）；验证 Worker 和各资产两树相同且为追踪文件。Edge 的专用 deny-only 代理永不转发；默认所有目的地（包括其他 loopback）经代理，仅本次 fixture 的 `127.0.0.1:临时端口` 绕过，并限制 Host、路径、方法。另有限制性 CSP、主机解析失败规则、禁 QUIC/非代理 WebRTC UDP/后台联网与 service worker。每路先用保留 `.invalid` 的 HTTP GET 与 HTTPS CONNECT 验证代理确实看见并拒绝，再断言 fixture 只收到每个白名单路径一次 GET。没有公共/生产服务、旧 DB、玩家数据、未知 Mod、自装依赖或普通桌面 profile。本机端口从 `49152–65535` 直接绑定，最多尝试 32 个不重复端口，仅端口已占用可重选；权限错误立即失败。报告另记该次两端口。改动前的[串行收据](<../../../GTN-architecture-audit/evidence/refactor-gates-final-v2.json>)保留初次失败：OS 分配端口 `6665` 被 Edge 报 `net::ERR_UNSAFE_PORT`，候选页尚未执行 Worker；修正未覆盖浏览器的安全限制，仍以原合同复验。
- [动作探针](<../../tests/compat/worker-browser/actions.js>)用原 URL 的 `new Worker(..., {type:'module'})`，原 Worker 原样 import Pyodide、fetch、解包、import 真实运行器。页面按队列发送原请求 ID/类型并检查响应，记录原始有序事件与所有合法投影字段；同一 Worker 第二次 `boot` 不重新发阶段事件、不重新 GET ZIP。未用 Node VM、Worker 替身、WASM stub、Python eval/injection，也不在浏览器拦截替换 fetch。

从 GTN-next 用现有环境执行（Bash，`python` 是已安装 `playwright` 的系统 CPython，不是 Flask venv）：

```bash
python -BI -X utf8 tests/compat/worker-browser/run.py \
  --edge 'C:/Program Files (x86)/Microsoft/Edge/Application/msedge.exe' \
  --packer-python ../GTN-architecture-audit/scratch/runtime/Scripts/python.exe
```

在同一命令末尾追加 `--with-import-cache`，在原三路之后增加 `candidate-reuse-plus-import-cache`，同时启用 `GTN_SOLO_BUNDLE_REUSE_INPUTS=1` 与 `GTN_SOLO_BUNDLE_CACHE_IMPORTS=1`。两旗标在打包子进程按 arm 配置而非继承；后三路只在候选实现字节与 HTTP 头（含强 ETag）相同时过门。第四路在预检之后才开导入缓存，确认第一次真实路由调用前空、调用后每个官方依赖都有条目；同进程第二次调用重用这些条目及原 ZIP 缓存对象。验证冷/暖响应逐字节相同后，将第二次实际响应体送给原 Worker 执行同一完整轨迹。

默认每次生成独立的忽略目录 `tests/compat/worker-browser/.runs/compare-*/`，四路另起 `compare-cache-*/`，不覆盖以前的三路报告。stdout 报实际路径，保留 `report.json`（环境、证据及错误）和各路 `runtime.zip`、`transcript.json`（未经归一化的合成原消息）。临时浏览器 profile 清理；不共享常规浏览器缓存。重复运行要求冻结输入仍完全一致；异常会非零退出，不静默变成 smoke。

## 动作与比较合同

给两边各输入 15 张官方牌，不选开局事件，不调随机种子/资源、不指定额外牌状态。A 的牌组为 `Compass, Basic, Leaf, Basic×8, Rose, Basic×3`；B 为 `Basic, Bubble×14`。按真实公开状态的 instance id 选牌、目标和反制：

1. `solo_start` 正常开局（A 视角，`game_phase → solo_state`），A 用指南针打开选牌窗（`solo_state → choice_request`），选自己牌堆的玫瑰，验证移到手牌、窗口消失和能量消耗。
2. A 的基本指定 B，返回 B 视角及 `response_request`，验证泡泡在 B 合法手牌、伤害预测在消息中。B 用泡泡，校验伤害被防止、响应支付消耗并回到 A 视角。
3. A 给自己装叶子，结束回合，验证 B 视角。B 的基本打 A（无可用反制）确实掉 8 血，B 结束归 A 第 2 回合，验证叶子回合开始治疗 1 点。
4. A 再打基本，转 B 反制窗；测试页用实际单调时钟等至少 5.1 秒，再显式发 `solo_response({card_instance_id:null})`，验证窗口确实结算 8 伤害及视角收回。只覆盖 Worker 消息与显式「不反制」，**未运行游戏 UI 的倒计时、自动下发、前台节流或服务端超时**。
5. `request_game_state` 取全量日志，等于按消息传入的 `log_gen` 选择代数重置或顺序追加的日志。同一代要求连续 `log_start/log_total`，代数变更要从 0 全量发（老版本反制结算确实重写已发日志）。不重排、不预删任何日志条目。

每个状态都验证 seat/current/round 与各席实际受众；拥有者 hand/deck/discard/exile 完整、对方只收到 count（本夹具没有窥视效果），手牌的 `owner_id` 匹配，反制窗口按实测在双方视角间切换。跨路严格比较所有有序状态和事件（含操作输入、消息请求 ID、牌实例 ID、状态及日志代数/文本、伤害预测、开局、初始化和 boot 消息）。JSON 对象键序不属于协议；**局内唯一归一化字段**是每局的 `solo_state.match_key`（随机 UUID 截断，先断言格式及局内稳定）；时长、浏览器与网络出处单独记录，不进入语义相等。ZIP 原始 SHA-256 是单次见证，不当作跨路恒值：现有 manifest ZIP 条目含创建时间，验等价依据是有序成员及内容/压缩方式，不改 ETag 语义。

### 结构首批工件的内部尺寸回执

核对本批新增的共享反制规则时，使用 `--shared-counter --with-import-cache`。冻结版仍按原始 41 成员验；三个候选臂独立检查 [精确源码增量](<../../tests/compat/packaging/shared-counter-members.json>) 和有序 43 成员，所有未列入增量的成员保持原字节。当前同机实际响应旧／新分别为 **1,073,030／1,074,279 B**。相同候选的三个开关状态仍要求成员数、实际字节长度及强 ETag 相同。

首跑 [未通过收据](<../../../GTN-architecture-audit/evidence/structure-batch1.log#L2438-L2447>) 的两臂各完整执行 12 个真实 Worker 请求；逐字段对照原记录，排除计时和原有随机局键后仅 `$.notices[3].bytes` 不同。原 [页面适配器](<../../static/js/solo-local.js#L38-L52>) 只向页面传 `type` 对应的阶段，不传字节；[实际提示](<../../static/js/game.js#L29278-L29314>) 只用阶段选择固定文字。

仅在显式结构工件选择（`--shared-counter`、`--turn-start` 或 `--structure-batch3`）下，[探针](<../../tests/compat/worker-browser/run.py>) 先分别验证实际 ZIP 的成员、字节与 SHA，再严格核对第 4 条 `status / bundle_buffer` 消息确实报告该臂原长，才在跨版比较中用尺寸标记代替这一个字段。`transcript.json`、原有 `normalized_sha256`、真实 `official_zip_notice_bytes` 全保留；`comparison_sha256` 只代表选定的结构等价合同。所有其余消息、字段、状态及事件顺序仍严格，默认的旧归档合同不使用此规则。不改 Worker 或 UI，也不代表更快下载。

相同命令配套使用二号 `--turn-start --with-import-cache` 或三号 `--structure-batch3 --with-import-cache` 时，同样先严格验证各自固定成员合同，不从当下工作树接受新路径。二号复现与证据见[回合起始包](<turn-start-package.md>)；三号见[第三批训练包](<training-structure-batch3.md>)（**46 条目 / 1,076,120 B**，四臂每臂 12 动作）。三号另写 `batch3-compare-cache-*`，不覆盖旧报告。

## 三路通过记录（2026-11-27，本地 n=1/路）

[本轮报告](<../../tests/compat/worker-browser/.runs/compare-xned_rit/report.json>)（忽略目录，按上面的命令重建），退出码 0，总用时 85.74 s（含三次分别等待约 5.1 s、打包、冷启动与代理检查）。主机 Windows 11 build 26300、i5-13500H / 16 逻辑核 / 16 GiB，已装 Playwright 1.65.2 与 Edge 158.0.4370.45；驱动和打包 CPython 均为 3.12.0，打包 Flask 3.1.3 / Werkzeug 3.1.8 / zlib 1.2.13，vendored Pyodide 314.0.7（WASM Python 3.14.2 / Emscripten 5.0.3）。浏览器 UA 含 `HeadlessChrome/158` 与 `Edg/158`。

- 每路实际下载 1,073,030 字节、41 条目，初始化定义/可用均 353。八个回环白名单资源全部恰好 GET 一次，HTTP 和 HTTPS 拒绝 canary 均被代理记录。每路夹具期间另有 6 次代理拒绝；不声称浏览器未尝试后台请求，代理没有转发功能。
- 三路各 **12 个动作请求**，完整对应事件/状态逐步一致，规范 transcript SHA-256 为 `2c0059d17c0491255cc13e0c7f55cc3ae3e2b0e7250a7f9673d8f2bda6f65adc`。首次 Basic→Bubble 后 B HP 100、E 5→3；第二回合前 B 的 Basic 使 A HP 100→92，A 回合开始叶子回复到 93。后续同窗等待 5101.3 / 5111.1 / 5106.9 ms 再主动不反制，B HP 100→92；最终 A/B HP 93/92，日志代数 0→1→2，重同步从 0 取满同样 16 行。
- `GET` 路由 AST 在三路相同（SHA-256 `024ba5c15facf6f1985b86187d2a1906036694926be3903f13d3302f8fd2e3a2`）；两树原 [Worker](<../../static/js/solo-local-worker.js>) SHA-256 `148dc2c5fb95aa8275725f2dae4e1efe402fea73043644e5ca76856598866a7a`。旧实现入口 SHA-256 `abaaad00f3c396cae5860b59d1fbb541c5ddaa7e2c1f9758de8110dc82afcbe2`；本轮候选入口 SHA-256 `c675a94623d1fa8a9688f70b67e1ce7b53d3a9649538ad58476c717b5047add6`、打包 helper `ee8166c62d8cf3b6768a05fed662af7d78b4bb2bb264ece75b3e9aa3100ea432`，限定在此打包器快照。
- 旧强 ETag `c6035f13eb5f595cf1f9f628b300b7014c2b4bbed3470f4fac597a2831b6e6c5`；候选默认和启用强 ETag 相同，均为 `caf6020e939428ccc4dc032c164be5886f75994f5848d105bf334015ad838716`，`private, max-age=300`、MIME 和文件名一致。原始包 SHA-256 旧/默认/启用分别 `4904c62e4917943ef9a2fa0011f4b8ec0af57ed38a0ee5f35a3d8ec1fe0f4a73`、`b265682a2f57fd5c70f1b6c0c117451a0e3001c0110748c7935fef03ad3993e8`、`0986a16347b518ff6c4e960a56c04a033a9d17b059a554b2bf8334112c564bf8`；有序成员清单/原内容三路相同，未用原始 ZIP SHA 判跨路失配。

| 单次观测（ms） | 冻结旧版 | 候选默认 | 候选启用 |
|---|---:|---:|---:|
| Flask 空打包缓存 / 同进程命中 | 3053.413 / 1440.777 | 2832.462 / 1152.871 | 1401.162 / 1567.228 |
| 页→Worker 冷 boot / 同 Worker 二次 boot | 2909.0 / 0.2 | 2540.2 / 0.0 | 2656.2 / 0.1 |
| 解释器加载收到阶段差 | 1716.2 | 1586.6 | 1607.1 |
| ZIP 响应头 / 读 buffer 收到阶段差 | 6.0 / 24.5 | 6.6 / 2.3 | 4.3 / 23.3 |
| ZIP 解包 / 运行器 import 收到阶段差 | 30.9 / 1115.9 | 21.4 / 912.0 | 25.8 / 981.3 |
| 初始化 / 正常开局往返 | 586.1 / 78.0 | 522.0 / 83.5 | 593.5 / 94.1 |
| 首次目标攻击→请求 / Bubble 结算往返 | 53.0 / 13.0 | 40.2 / 8.6 | 50.7 / 7.2 |
| 主动不反制处理往返（不含等待） | 3.7 | 4.7 | 11.2 |

0.0 ms 为单次计时器分辨率/四舍五入，不代表零开销。

## 四路通过记录（有界导入缓存，2026-11-27，本地 n=1/路）

按上面的命令追加 `--with-import-cache` 单独运行，退出码 0，总用时 116.20 s。[四路报告](<../../tests/compat/worker-browser/.runs/compare-cache-_5swodgt/report.json>)保存每路原始 SHA、事件顺序和时长；原三路报告未覆盖。仍为 Windows 11 build 26300、Edge 158.0.4370.45、Playwright 1.65.2、双方宿主 CPython 3.12.0、Flask 3.1.3 / Werkzeug 3.1.8 / zlib 1.2.13、Pyodide 314.0.7 / WASM Python 3.14.2（Emscripten 5.0.3）。

- 四路都是同一冻结有序清单的 41 个成员、实际下载 1,073,030 字节、353/353 定义/可用牌、每路 12 个动作。包括两席视角、指南针选牌、泡泡反制、装备与轮转、等待后的主动不反制及 16 行日志重同步；最后 A/B HP 93/92。只归一化局内随机 `match_key` 后，四路全量 transcript SHA-256 均为 `2c0059d17c0491255cc13e0c7f55cc3ae3e2b0e7250a7f9673d8f2bda6f65adc`，与前轮相同。原 Worker 与路由 AST 指纹也与前轮相同。
- 第四路经真实路由观察到导入条目 **0 → 20 → 20**，同进程第二次请求的条目值及 ZIP 缓存对象身份未变，ZIP 响应体与第一次逐字节相同，所验 MIME、文件名、缓存头及强 ETag 也相同；Edge 使用的就是第二次响应体。其余路不启用导入缓存。后三路同一强 ETag `9a765f060c95e91ab0f6c57f7d0bf8d3d0e14e4541f50b494f7d54fb10f00f05` 与 `private, max-age=300`，冻结旧版强 ETag 仍为 `c6035f13eb5f595cf1f9f628b300b7014c2b4bbed3470f4fac597a2831b6e6c5`。候选入口 SHA-256 为 `3060eb126b18269da83795d7484977dbc5ec6101930b9bda9625f46e356ec717`，打包 helper 为 `b187e1c7f2b91d608d5b38e5608137c238271fd03002b90c853f2c8c524ed595`，限定在本轮快照。
- 每路八个白名单 GET 各一次；两种代理 canary 均被拒绝，每路另有 6 次拒绝。没有对外转发，也不接触生产或旧侧数据。

| 单次观测（ms） | 冻结旧版 | 候选默认 | 仅复用路径 | 复用路径 + 导入缓存 |
|---|---:|---:|---:|---:|
| Flask 空打包缓存 / 同进程命中 | 2820.886 / 1264.490 | 2995.616 / 1675.990 | 1662.192 / 1360.041 | 1833.662 / 24.821 |
| 页→Worker 冷 boot / 同 Worker 二次 boot | 3129.7 / 0.3 | 3532.3 / 0.2 | 2775.4 / 0.1 | 3016.4 / 0.1 |

上述计时仅为四路证据的单次样本：打包冷/暖测的不是 Edge 访问的 HTTP 缓存，也不用于推断浏览器、线上或并发收益。

## 性能样本的含义与未覆盖项

页面 `performance.now()` 从 Worker 创建记录收到 `python → bundle → bundle_response → bundle_buffer → bundle_unpack → bundle_import → ready` 的时间。相邻阶段能分别观测解释器加载、请求到响应头、读 ZIP buffer、解包、运行器 import；包括 Worker→页消息排队，不是内部 CPU 分段。初始化、实际动作、同 Worker 重复 `boot` 单独量页→Worker→页往返。Flask 的空/热缓存样本是**事先**在子进程的请求时间，不含浏览器下载，也不能加总估算线上 RTT。各路新 profile 的单次冷 Worker 加载与同 Worker 的 readyPromise 复用不是浏览器 HTTP 缓存冷暖 AB；没有新页/重载 200/304 判定、OS 缓存清空、并发或稳定重复样本，不计算 P50/P95/P99、不做性能上线结论。

本差分只覆盖 Windows 11 上的单一 headless Edge、指定官方牌的这段普通训练轨迹，并非 GUI 显示、输入节奏、完整对局、动态/社区 Mod、资源故障回退、最老浏览器/低端设备或生产测量。[打包/ETag/回退门槛](<runtime-bundle.md>)仍保持；这不是启用旗标的授权，未改变默认，遇语义失配先保留旧路径由维护者审查。

## 第 51 批训练场首帧与并行下载试验

以第 50 批 `0b2be4f6fdf69b3e9d99529b039345724e9dc75d` 为对照。正式 Flask 路由在隔离夹具中生成同一份 52 成员 ZIP（1,079,360 字节）。Linux x86-64 容器中用 Chromium 156.0.8078.79、仓内 Pyodide 314.0.7 与新浏览器配置，守卫只放行本机白名单。回环不额外限速，限速链路对每个资源响应加入 125 ms 延迟，所有请求共享 1.5 MB/s。两次 A/A 与三次 A/B 配对每种链路分别测量，轮换先跑哪一臂。开发夹具是 `tests/compat/worker-browser/run.py`，本轮额外计时脚本和原始 A/A、A/B 记录位于工作区 `scratch/work/gtn-batch51/worker-profile/`。

| A/B 中位耗时 | 回环基线 → 并行请求 | 限速基线 → 并行请求 |
|---|---:|---:|
| Pyodide 就绪到收到 ZIP 响应头 | 27.2 → 4.5 ms | 865.3 → 1.4 ms |
| 创建 Worker 到首个合法 `solo_state` | 8.08 → 9.43 s | 16.27 → 16.34 s |

限速首帧的 A/A 差幅为 0.24 s 和 2.15 s，A/B 三个配对的差为 −1.70 s 至 +0.57 s。候选未达到预定的限速收益及回环防退门槛。提前发送请求还会提前读取[训练运行包路由](<../../gtn/transport/solo_local_http.py>)当时生效的禁用牌和模组列表，固定 ZIP 的计时夹具无法约束这项差异。Worker 已逐字节恢复原实现。早期网络拒绝、HTTP 503 和 Pyodide 失败的报告次序经过定向检查，候选的完整多步轨迹未运行。

四个 A/A 样本的阶段中位耗时（回环／限速）分别为 Pyodide 加载 3.74／11.86 s，ZIP 请求与接收 0.02／0.86 s，ZIP 解包 0.05／0.05 s，Python 运行器导入 1.84／1.51 s，初始化往返 1.37／0.96 s。同一 Worker 已启动后请求完整状态的中位耗时为 2.6／2.3 ms。分段中位值不相加。若继续核查首帧，优先把 Pyodide 资源加载、解释器初始化和运行器导入拆开测。

这里的首帧指 Worker 收到开局状态，尚未测 DOM 上屏、首次进入训练界面时重叠的预热、真实用户网络或低端设备。样本用于核查 GB-610 在本机的冷链路，尚缺反馈场景的修复证据。
