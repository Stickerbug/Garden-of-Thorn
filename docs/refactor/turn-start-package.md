# 训练 Worker：二号回合起始规则包物料合同

## 版本与边界

- 冻结源仍是相邻的 `GTN-audit-source@0e233ac09f5f1802488981a897b0900b59b7fc7d`。[原清单](<../../tests/compat/packaging/frozen-oracle.json>) SHA-256 `35931f90944165d5dc396fb500f581b541796b42aa9e2f8641e8d75a475c42f7`，一号[共享反制清单](<../../tests/compat/packaging/shared-counter-members.json>) SHA-256 `173961435f7362498b1c912a1f320c752d403f3e8ca9da546d3cf1f5df5b2d05`，均不重新生成。二号[增量](<../../tests/compat/packaging/turn-start-members.json>) SHA-256 `3aad3d01f4337daa61cec425c64ce114f0cf60a7d5b887e4b6507554018e2ca1`，显式绑定一号的 SHA，在一号上只替换 [game_engine.py](<../../game_engine.py>)（1,338,499 B / `04b9d2cbb413cbfc84d9bb2f7227238c801e26c8aa54b7ed46e8f0ce414e2bf2`）、新增 [turn_start.py](<../../gtn/rules/turn_start.py>)（1,780 B / `5cc1a56a2e3179449ea0c13cb77350cb592e046234ba752663df2fadb1a1bd8f`）。其他源、0 B 包入口、Mod、禁用清单和顺序按前一合同保持不变。
- [合同加载器](<../../tests/compat/packaging/package_contract.py#L53-L80>)只从固定回执得出有序成员/字节数/哈希，不从当前候选推断；可在无 Git 元数据的发布树内复核。无旗标、`--shared-counter`、`--turn-start` 分别要求 20/22/23 个 Python 源，正式 ZIP 41/43/44 项，合成 ZIP 24/26/27 项；选项互斥，仍可在相应历史树单独用旧版合同。不是生产旗标。[整树发布 smoke](<../../tests/compat/release-tree/check.py>) 与[本地串行门禁](<../../tests/compat/run_local_gates.py>)固定选择当前二号布局；其余入口由上述显式选项选择。
- 本切片不改引擎、打包器、URL、Worker/Vendor、缓存旗标、规则和 UI。绝对/相对 import 的选择仍受[既有静态打包边界](<worker-package-paths.md>)约束；另外两个玩法引擎不进入训练 ZIP。直接用真实 Flask 路由、ZIP 和冻结 Mod，不用目录存在替代解包后的执行证明。

## 可重复命令

从 `D:/Garden of Thorn/GTN-next` 用已安装环境串行执行；不下载、不连接公共或生产服务，不读旧侧或玩家 DB。前三条不启动浏览器。版本和实测列在下方；冷暖只观察，不作提速判定。

```bash
PY=../GTN-architecture-audit/scratch/runtime/Scripts/python.exe
NODE=C:/Users/HUAYUSHITING/.dsh/dsh-runtimes/dsh-primary-runtime/dependencies/node/bin/node.exe
BROWSER_PY=C:/Users/HUAYUSHITING/AppData/Local/Programs/Python/Python312/python.exe
EDGE='C:/Program Files (x86)/Microsoft/Edge/Application/msedge.exe'
"$PY" -B -X utf8 tests/compat/packaging/test_package_contract.py -v
"$PY" -B -X utf8 tests/compat/packaging/compare.py --turn-start --samples 1 --node "$NODE"
"$PY" -B -X utf8 tests/compat/pack-cache/probe.py --turn-start --samples 2
"$BROWSER_PY" -BI -X utf8 tests/compat/worker-browser/run.py \
  --edge "$EDGE" --packer-python "$PY" --with-import-cache --turn-start
"$PY" -BI -X utf8 tests/compat/release-tree/check.py
```

- [真 ZIP/解释器差分](<../../tests/compat/packaging/compare.py>)使用冻结、候选默认、请求内路径复用开、再关四个独立进程，正式和合成包都在运行前校验全部有序成员。正式牌组的 `solo_start → Basic 指向 B → B 用 Bubble → A 结束 → B 结束` 保留完整有序事件、合法视角/私区、HP/E、日志代与轮次。CPython 和原 Worker JS + 本地真实 Pyodide 分别比较冻结/候选，核对模块和函数来自确切解包位置；只在合法动作期间计调用。原 Worker 的 JavaScript Number 序列化差异仍按[上一份回执](<worker-package-paths.md#L31>)分语言保留，不过滤业务字段。运行加 `--inventory` 可输出完整清单和消息。
- [真 Edge 门禁](<../../tests/compat/worker-browser/run.py>)每臂新建 profile，同回环白名单、拒绝代理和 HTTP/HTTPS 哨兵、未改模块 Worker、12 个既有公开动作；另启第四臂双缓存。原始报告保留每臂 ZIP 实际字节数。只在数值分别等于原包实长后，跨布局比较使用统一个占位；不归一化其他 boot 字段、不注入 Worker 内的调用计数。
- [发布树 smoke](<../../tests/compat/release-tree/check.py>)从冻结 Git 对象、审过的 tracked diff/新增路径和临时索引，在独立临时目录物化，启动真实应用 test client（临时合成 SQLite、断网，非生产）。默认/双 packer opt-in 都检查实际下载 44 个有序成员、强 ETag、旧匹配条件 GET 200、ZIP 字节和 memo `0→23`。原仓库不 stage、不提交、不部署。

## 实测收据

- 二号合同纯离线单元 **3/3**，覆盖三个有序布局/非源区不变/0 B marker、双选择拒绝、三个回执各自被改动即失败。对照 CLI 互斥选项可用。
- 2026-11-27 独占、串行。Windows 11 26300，Intel64 Family 6 Model 186（i5-13500H），已安装 CPython 3.12.0、Flask 3.1.3、Werkzeug 3.1.8、zlib 1.2.13、Node 24.21.0、本地 Pyodide 314.0.7 / CPython 3.14.2。不把下列单次/两次观察当成延迟分布或性能改进。

### Flask 下载 + CPython / 原 Node/Pyodide Worker

收取 `bash-b3ee0b041b8942ee`，**exit 0**，305.447 s。冻结→二号正式 ZIP **41 / 1,073,030 B → 44 / 1,075,061 B**；合成 **24 / 540,851 B → 27 / 542,882 B**。相对一号两包均 +1 项、+782 B。仅清单列出的替换/新增源不同；正式卡/允许 353/353，合成 49/7，原子 46、有效指令 183，顺序不变。候选三臂固定时钟的实际 ZIP 字节一致；正式 ZIP SHA-256 `0d3447cbd86dfea62dcce604327424bec742ab7d4f4b88d993e7e3fccf48cbdd`、合成 `d261767e217778fd9eaa994ba1899a6c5e6273506edc6caa8d1df79d7f0f44bf`。候选正式强 ETag `5796663a3193bd1e8c6f7231b6e6e60a0c10b29a255f4d075d3b6738466b9d48`，合成 `64d06119ec41c9a8a6fc9131d00018104b9853f71d27d8b16d2989bb073cdbfe`。独立按输入验 ETag，跨树 Mod mtime 本来可不同，不要求强 ETag 同值。原路由 GET/HEAD 200、Range 206、匹配或不匹配 If-None-Match 200、`private, max-age=300`。

- 每种解释器内的有序完整消息与冻结一致；解释器间另比较业务 JSON 值。前段反制仍是事件 `[game_phase, solo_state] → [solo_state, response_request] → [solo_state]`，视角 `0→1→0`，B HP `100→100`、E `5→3`、日志代 `0→0→1`。每个候选解释器从确切 ZIP 内 `gtn_rules` 入口/模块调用反制 helper **1 次**。
- 随后两次交棒均只有 `[solo_state]`，视角 **1→0**，轮次 **1→2**，日志代 **1→1**，HP 和私区可见性保持。候选每次交棒从归档文件调用 `gtn_rules.turn_start.apply_common_turn_start` **1 次**（两次共 2），ABI `(engine: '_TurnStartEngine', player_id: 'int', player: '_Participant') -> 'None'`；冻结无子包且无该入口。两次交棒原消息摘要（仅验证后替换随机 match_key）：CPython `76e096cc931047aeb4affb06ead492884eda5a2f4d1d375e089387b4f24f0a32`；Pyodide Worker `38533b6f1714ae2bd57e0da90421da7551ff452a3c2f0e9ed863b1afb1608f17`。冻结与候选在各自解释器内相同。

| 样本臂 | 冷 / 热 AST 次数 | 冷 / 热 root 与 Mod 枚举次数（各） | 冷 / 热 ms，n=1 |
| --- | ---: | ---: | ---: |
| 冻结 | 40 / 20 | 2 / 1 | 3189.064 / 1631.104 |
| 候选默认 | 46 / 23 | 2 / 1 | 2812.561 / 1522.119 |
| 候选仅请求内路径复用 | 23 / 23 | 1 / 1 | 1263.105 / 1206.027 |
| 候选复用关闭（新进程） | 46 / 23 | 2 / 1 | 2754.958 / 1759.308 |

### 热包/导入缓存

收取 `bash-bf40af62ee214392`，**exit 0**，69.728 s。候选 `off → imports → both → off`：所有臂正式 44 个有序条目、固定时钟 ZIP 和强 ETag 相同，热拓扑 19 个转移逐项等值，含同大小同 mtime 的规则叶内容与 import 换边、不可达兄弟、语法错、删除/恢复、0 B 包入口。冷首 / 热 AST 数分别 **46/23 → 23/0 → 23/0 → 46/23**，热 P50 毫秒（n=2）**2145.8866 / 24.8788 / 30.2726 / 1483.8113**，未触发为更大样本设置的性能阈值。

### 实际 Edge

收取 `bash-7c2f683e4c94401a`，**exit 0**，作业 121.952 s / 探针 120.83 s。[本机完整回执](<../../tests/compat/worker-browser/.runs/compare-cache-vncbzn7t/report.json>) 及同目录各臂的真实归档和原消息另存，不覆盖旧回执。四臂实际 Edge **158.0.4370.45** / Playwright **1.65.2** / Pyodide **314.0.7**，未改 Worker SHA-256 `148dc2c5fb95aa8275725f2dae4e1efe402fea73043644e5ca76856598866a7a`。每臂只有 8 个允许的 GET（含一次 ZIP），两个 HTTP GET 和两个 HTTPS CONNECT 哨兵都被拒绝，另有 6 次后台代理拒绝记录。

- 正式 ZIP **41/1,073,030 B → 44/1,075,061 B**，各臂 `bundle_buffer.bytes` 与实际长度严格一致。保留长度后的原会话归一化摘要：旧 `2c0059d17c0491255cc13e0c7f55cc3ae3e2b0e7250a7f9673d8f2bda6f65adc`，候选三臂 `364ca1ddaf6c473884d9b9325fdd7a37ff304945e432336af980ae7f7fbf1c5c`；仅再替换已验证长度后，四臂完整比较 SHA-256 均为 `376f06e26b147afc2a9bcdabace465c9dca647e7466da3bea28823d686f09569`。候选头与强 ETag 三臂同上。
- **每臂 12 个动作**：正常开局、指南针选玫瑰、基本→泡泡反制、装备叶子、交棒给 B 后打基本（A HP 100→92）、交回 A（轮次 2，叶子加至 93）、第二响应窗等待后显式放弃（B HP 100→92），最终同一完整 16 行日志。两个交棒都只有 `solo_state`，视角 B→A，保留各自私区及对方公开计数。只有解包 CPython 和 Node/Pyodide 计 helper 调用；此 Edge 探针不注入 Python 探查，也不把页中等待当作真实 UI 倒计时覆盖。

| Edge 臂 | WSGI 空单槽 / 同进程命中 ms，n=1 | fresh Worker ready ms，n=1 |
| --- | ---: | ---: |
| 冻结 | 3922.794 / 1780.165 | 2888.2 |
| 候选默认 | 2913.777 / 1249.071 | 3140.7 |
| 候选仅请求内路径复用 | 1673.630 / 1687.830 | 3510.7 |
| 候选复用 + import memo | 2236.070 / 39.935 | 4036.6 |

双缓存臂只在预检之后打开 import memo，路由前后及第二请求条目 **0→23→23**、条目对象复用且第二次响应体完全相同。表格 WSGI 点值未包含 Edge；同一活 Worker 再 boot 只验 memo（无新 ZIP 请求），不是 HTTP/浏览器缓存性能或生产吞吐。

### 交接与未测范围

二号物料和三个独占作业均已验过；不单独启动发布整树门禁，主代理接管含社区切片的最终整树验证。未推广到全部对局/玩法、未知动态注册、公开宿主、别的设备或引擎版本。缓存两 opt-in 可独立移除；它们不切换规则结构。若回滚引擎公共回合起始提取，需回到相配的一号源码和一号验证选择，不把旧 ZIP 与新引擎混装。无生产启用、依赖下载、玩家或旧侧 DB 访问、提交。
