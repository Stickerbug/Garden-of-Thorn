# 训练 Worker：显式规则包路径与冻结 ZIP 差分

> 以下是第 51 批及以前的普通训练场历史证据。旧 Worker 和下载包已退役。复跑这些专项需使用迁移前的提交。

**当前布局**：统一命名空间后，训练包仅沿显式的 `gtn/rules/` 规则包及其字面量导入扩展，并包含空的 `gtn/__init__.py`。当前验收使用 `--namespace-layout` 与独立清单；下面的旧包名、构建记录、统计和哈希均为原阶段的历史证据。

## 封装边界

- [宿主打包入口](<../../gtn/content/solo_local_bundle.py#L21-L51>)已归包，仍在原项目根发现输入；[下载路由](<../../app.py#L31195>)和[实际 Worker](<../../static/js/solo-local-worker.js#L8-L32>)行为不改。当 [单人引擎](<../../game_engine.py#L65>) 的静态 import 可达时，[依赖遍历](<../../gtn/content/worker_bundle.py#L23-L138>) 才选择规则包。保留旧 root `*.py` 首段模块规则（含旧的字面量相对语法行为）；当前子路径限明确的 `gtn/rules` 常规包及可达同包字面量绝对/相对 import，选中的各级 `__init__.py` 是普通源文件，即使为 0 B。
- 不作递归目录打包：隐式命名空间、未引用兄弟、其他包、跨顶级相对 import、动态 import 和规则源反向引用的宿主模块，都不会因此进入 ZIP。显式包路径检查解析后的文件仍是该实际树路径，不跟随连到树外的源链接。叶模块与同名正则包冲突时选择正则包；没有顶层正则包时保留旧同名 root 文件选择。无运行时动态注册扩展；共享 [反制解析函数](<../../gtn/rules/counter_resolution.py#L48-L76>) 的延迟运行支撑已由旧 root 图选择。
- 输出依然是排序的 POSIX Python 路径、紧凑 format=1 禁用清单、原有顺序/字节的 Mod，DEFLATE 9。无宿主或打包器源，也不额外引入战斗模式。初始化、Mod 注册/禁用、引擎原子指令及顺序由冻结合同继续比较，不用目录存在代替 ZIP 内加载。
- 输入 ETag 仍按[原配方](<../../gtn/content/worker_bundle.py#L156-L173>)：排序的源路径 UTF-8 + 原字节、入口与打包器版本字节、已选 Mod 名称/mtime_ns/size、禁用名集合。路径、字节、增删是候选输入变化，规则文件大小和 mtime 相同不等于缓存有效；未引用文件不参与键。URL、文件名、ZIP/Range 与 HTTP 验证语义未变：强 ETag、`private, max-age=300`，GET/HEAD 200、Range 206、匹配/不匹配的 If-None-Match 仍是 200（路由在 send_file 之后设置 ETag）。
- 既有两个精确值 `1` 的 opt-in 不改；LRU 只缓存源路径 + 文本摘要对应的字面量目标，不缓存解析后的拓扑或文件清单，所以无须重启或清空 import memo 才能发现稳定状态下的包新增/删除。请求内部路径复用仍假定发布输入稳定，不保证并发写文件或跨代发布时的原子性。

## 冻结清单与验证命令

- 冻结源固定为 `GTN-audit-source@0e233ac09f5f1802488981a897b0900b59b7fc7d`。旧 [frozen-oracle.json](<../../tests/compat/packaging/frozen-oracle.json>) 全文件 SHA-256 `35931f90944165d5dc396fb500f581b541796b42aa9e2f8641e8d75a475c42f7`，不改也不以候选生成值覆盖。规则模式仅允许 [候选 source overlay](<../../tests/compat/packaging/shared-counter-members.json>) 的三个明确路径、字节数与 SHA-256；[共享校验](<../../tests/compat/packaging/package_contract.py#L19-L59>) 不依赖 Git，可用于另一个已物化的发布树。实际 ZIP 仍核对每个有序成员，其他源和 Mod 均需逐项匹配旧冻结值。
- Windows 11 26300，已安装 CPython 3.12.0、Flask 3.1.3、Werkzeug 3.1.8、zlib 1.2.13、Node 24.21.0、树内 Pyodide 314.0.7 / CPython 3.14.2；测试入口均从 `D:/Garden of Thorn/GTN-next` 执行。以下无浏览器启动、无依赖下载；WSGI 用真实路由 AST + Flask test client，注入纯本地禁用设置而不导入宿主应用。解释器从确切 ZIP 解包；Node VM 使用原始 Worker 源、真实本地 WASM/stdlib、仅供本地 ZIP 的 fetch，拒绝网络和 DB 调用，非真实 Edge。

```bash
PY=../GTN-architecture-audit/scratch/runtime/Scripts/python.exe
NODE=C:/Users/HUAYUSHITING/.dsh/dsh-runtimes/dsh-primary-runtime/dependencies/node/bin/node.exe
"$PY" -BI -X utf8 tests/compat/pack-cache/test_import_cache.py -v
"$PY" -B -X utf8 tests/compat/pack-cache/probe.py --shared-counter --samples 2
"$PY" -B -X utf8 tests/compat/packaging/compare.py --shared-counter --samples 1 --node "$NODE"
```

改动前，在规则未引入且候选为当时的根文件扫描器时，使用同一 Python/Node 执行上面的 compare 命令，省略 `--shared-counter`。该旧布局对照真实 ZIP、CPython、Pyodide 四臂，作业 `bash-431632dbfdf74e70` exit 0。冻结条目：正式为 20 源 + 1 清单 + 20 Mods = 41，合成为 24；旧固定时钟合成 ZIP SHA-256 `7d28f7eb4976fcf392d8bab3cfef67afe15d0a7b56936d7cf2ac5115d8143b74`。无旗标仍严格要求旧清单；`--shared-counter` 不放宽旧合同，也不是生产旗标。已有缓存基准见 [原打包报告](<runtime-bundle.md>)，这里的小样本只作正确性和结构计数，不能推算速度。

## 候选实测

- 依赖闭包 / LRU 单元测试 **7/7**，含实际外部符号链接拒绝（未跳过）。
- 热拓扑门 `bash-b784c5f230984073` exit 0：候选 `off → imports → both → off` 每臂 19 个转移（旧 root 8 个、规则包 11 个），有序正式 ZIP、字节、原路由和 ETag 完全相同。规则拓扑覆盖缺入口、添加 0 B 入口、加入和删除叶、同大小同 mtime 的内容修改与 import 换边、不可达兄弟不在键中、可达语法错不走旧 payload、恢复旧命中、移除入口。构建首次 / 稳态 AST 次数 `44/22 → 22/0 → 22/0 → 44/22`，强 ETag `32f620450defe86dfb840687c5c00670fb35ecbd603ccd3eb62de0ce63fb71e0`（当前树 Mod 元数据，跨树值可不同）。热采样 n=2，P50 ms 931.2826 / 12.5033 / 13.2550 / 1053.1207，仅作本次门禁回执。

- 两边每种解释器保留各自的金样，不过滤或改写规则字段。只以原格式检查并占位随机的本地 `match_key`；对完整 JSON 排序对象键，不重排数组。冻结独立诊断与候选都保留 CPython 原派发摘要 `b8813cae2c3bfda823cef99cf0704ac42ded1af478d142747786b5443ffe928b` 与 Worker 消息摘要 `8c045fe56268e426aa9b17c3747c2f62fbdae350c6ffd0fc41c97824f56ea3e5`。逐字段诊断看到的差异仅 `damage_multiplier`、`fusion_multiplier` 的 `1.0` 与 `1`：原 Worker [JSON.parse](<../../static/js/solo-local-worker.js#L50-L53>) 消息进入 JavaScript Number 后再读出，不保留整数等值的浮点文本。金样仍以各自的完整类型/值记录做 SHA 检查，解释器间另比较整个 JSON 值；加 `--inventory` 可在输出查看完整合成回执。这个差异已存在于原包，不是本次规则变更。

- 最终四臂 `bash-baca39f1673f421e` exit 0，197.029 s。真实下载正式 ZIP 从 **41 / 1,073,030 B** 到 **43 / 1,074,279 B**（+2 项、+1,249 B）；合成 ZIP 从 **24 / 540,851 B** 到 **26 / 542,100 B**。除引擎文件替换和两个新规则路径，两个包均逐项核对未变成员。候选三臂真实 ZIP 字节、强 ETag 相同；固定时钟合成候选 ZIP SHA-256 `bc0e89715c8f64c2746123bad1444c1d1c1dcd8cecc6b86bd8cf029e3d9c6469`，强 ETag `aba332506b365a38724b20f02a120d0f0753f2751a39b87e06b42a9a9a6a4780`（旧合成 `9a2a33d755758501dcca7f6ad492037b7c799e7444ec32bfc480a89b4646883d`）。验证同尺寸同 mtime 源变更，以及合成 packer 版本、Mod mtime 和禁用输入变更分别带来正确 ETag；正式跨树 ETag 无需相等。
- CPython / Pyodide 均从 0 B 入口和新 checkout 的确切 ZIP 内规则文件导入，核对 `game_engine.resolve_accepted_counter` 是该函数，并在合法已受理反制上观察到**恰好 1 次实际调用**，两个解释器签名相同。冻结源无规则包、没有该入口调用。顺序：`solo_start` → `solo_play_card(Basic, B)` → `solo_response(Bubble)`；事件分别 `[game_phase, solo_state]`、`[solo_state, response_request]`、`[solo_state]`，视角 `0→1→0`，对方手牌/堆只见数量，B HP `100→100`、E `5→3`、日志代 `0→0→1`。正式初始化卡/允许 `353/353`，合成 `49/7`，引擎原子 `46`、有效指令 `183`，注册和禁用顺序均未变。这里不代表覆盖全部反制、全部对局或浏览器版本。

| 四臂 | 冷/热 AST 数 | 冷/热 root 与 Mod 探索次数（各） | 冷/热 ms，n=1 |
| --- | ---: | ---: | ---: |
| 冻结 | 40 / 20 | 2 / 1 | 2134.654 / 967.006 |
| 候选默认 | 44 / 22 | 2 / 1 | 2351.369 / 1114.778 |
| 候选仅启用请求内路径复用 | 22 / 22 | 1 / 1 | 1101.632 / 942.777 |
| 候选关闭复用（独立进程） | 44 / 22 | 2 / 1 | 2294.041 / 1428.007 |

此表冷样本只清理进程内单槽 ZIP 缓存（key、payload），热样本保留；此处 AST memo 始终关闭，开启见上方热拓扑门。单次点值不能外推 P95/P99。

## 回退与范围

出现清单、法定行动、导入 ABI、热变更或 ETag 失配不推进。两个缓存 opt-in 可分别移除/置 0 再在干净 venv 复验；它们不切换规则模块。若回退结构，须将引擎的共享规则引用、规则包与本打包切片一同恢复至兼容旧布局，不能单留新引擎却装旧 20 源 ZIP。浏览器入口/协议无需另改；随旧源与打包器输入重算 validator，不迁移数据。未部署、未提权、未提交，未读旧侧/玩家 DB，未运行公共或生产服务。真实 Edge 及发布树联测由独立 gate 负责。
