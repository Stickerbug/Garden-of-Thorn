# 训练 Worker：第三批规则包物料合同

## 版本与边界

冻结只读源为 `0e233ac09f5f1802488981a897b0900b59b7fc7d`。[固定物料读取器](<../../tests/compat/packaging/package_contract.py>)不从当前工作树重新生成期望值：旧 [冻结清单](<../../tests/compat/packaging/frozen-oracle.json>)、[一号共享反制增量](<../../tests/compat/packaging/shared-counter-members.json>)、[二号回合起始增量](<../../tests/compat/packaging/turn-start-members.json>)的字节保持不变。`--structure-batch3` 是第四套清单的显式、互斥选择；[三号增量](<../../tests/compat/packaging/structure-batch3-members.json>)固定二号基线及这四条路径，两个替换、两个新增：

| 路径 | 相对二号 | 字节 | SHA-256 |
| --- | --- | ---: | --- |
| [单人引擎](<../../game_engine.py>) | 替换 | 1,337,791 | `897f2c0a2a626c0b1519db3657296cb93133894b26a194e9f5376ca01a807da5` |
| [原子注册入口](<../../atomic_registry.py>) | 替换 | 2,514 | `867cc5bc7898350f03aa0b4b13642ad6fe207727a8c99935588c81fa3d46587c` |
| [原子名字表](<../../gtn/rules/atomic_catalog.py>) | 新增 | 1,035 | `21dd67d80b3eea92956031b77bb2ea1738a33e0a0a02325800368dd20e5c404a` |
| [命中缩放规则](<../../gtn/rules/attack_hit_scaling.py>) | 新增 | 1,592 | `bb81d0f93f3f728ceda5118de384fbbe08ee78731281d0e2204913eb826c04a2` |

正式依赖 **20 / 22 / 23 / 25**，正式 ZIP **41 / 43 / 44 / 46** 成员，合成 ZIP **24 / 26 / 27 / 29** 成员。上述增量外成员按原顺序、字节、压缩合同和过滤规则核对：20 个正式 Mod、原格式 1 禁用清单、0 B 包初始化文件仍真实存在；不引入 2v2/URF 或不在清单内的文件。未改打包器、游戏/注册实现、静态 Worker/解释器、实际 Flask 路由或中央门禁。项目根的真实 Mod 和前端资产未修改；冻结树干净。

## 复现

在 GTN-next 执行 Bash；下面的解释器、Node、Edge 均为已有安装，不下载；从固定源及已审核三号源码取字节。仅用 Git 跟踪的正式 Mod、本探针产生的临时合成 Mod/牌组和带拒绝代理的 `127.0.0.1`。不读玩家、旧侧/生产 DB，不启动应用或发布整树。保留实际 Flask 路由函数、ZIP 解包与解释器调用；旧合同仍用无布局旗标，旧一号/二号仍分别用 `--shared-counter` / `--turn-start`，需配套源码。

```bash
PY=../GTN-architecture-audit/scratch/runtime/Scripts/python.exe
NODE=C:/Users/HUAYUSHITING/.dsh/dsh-runtimes/dsh-primary-runtime/dependencies/node/bin/node.exe
BROWSER_PY=C:/Users/HUAYUSHITING/AppData/Local/Programs/Python/Python312/python.exe
EDGE='C:/Program Files (x86)/Microsoft/Edge/Application/msedge.exe'
"$PY" -B -X utf8 tests/compat/packaging/test_package_contract.py -v
"$NODE" --check tests/compat/packaging/probe_worker.mjs
"$PY" -B -X utf8 tests/compat/packaging/compare.py --structure-batch3 --samples 1 --node "$NODE" --inventory
"$PY" -BI -X utf8 tests/compat/pack-cache/probe.py --structure-batch3 --samples 2
"$BROWSER_PY" -BI -X utf8 tests/compat/worker-browser/run.py --edge "$EDGE" --packer-python "$PY" --structure-batch3 --with-import-cache
```

环境：Windows 11 build 26300、i5-13500H / 16 逻辑核 / 16 GiB，宿主 CPython **3.12.0**、Flask **3.1.3**、Werkzeug **3.1.8**、zlib **1.2.13**、Node **24.21.0**，原 Pyodide **314.0.7** / CPython **3.14.2**。以隔离子进程和 fresh Worker 分臂，不承接默认旗标；缓存旗标仍精确 `=1`，不是切换规则版本。

### Flask、解包 CPython 与原 Node/Pyodide Worker

`bash-baf54292bb534f4b` **exit 0，253.593 s**：合同 **3/3**（顺序/非源码物料、互斥、各旧新收据篡改拒绝），Node 语法检查通过，四臂真实响应和两个解释器全通过。在不导入应用的 Flask test client 中运行实际 [路由函数](<../../app.py>)的 AST，先验证返回的 ZIP 有序路径与逐项 SHA 再解包，独立计算强 ETag。正式 **41 / 1,073,030 B → 46 / 1,076,120 B**；禁用合成 **24 / 540,851 B → 29 / 543,941 B**。固定 manifest 时钟时，三候选臂正式 ZIP SHA-256 同为 `473e7f389d1f5153a9859ebc67c5554946c5fc173f0fb8a590ce664f0db2d45c`，合成同为 `55e78a2077d4245e71c43227b04c54d7f3afea445fc0bab72dbd2b6541d9b023`；**不**要求冻结 ZIP 与候选 raw bytes 相等。三候选臂同一检出树正式强 ETag `5d15c32f2bc4aac5be9cc76281a8f058086f9a637d859fd567c0d51a49f0a247`。新包仍保留 `GET/HEAD 200`、范围 `206`、原条件请求 `200` 以及 `private, max-age=300`；不把设置标记后的既有行为改成 `304`。

- [解包探针](<../../tests/compat/packaging/probe_runtime.py>)将候选的新 ABI 凭据与真实模块路径逐项匹配：正式注册 **353/353**、禁用合成 **49/7**，原子名字及公开操作集合不变，**46** 个引擎名与 **183** 个有效逻辑操作。注册入口真实引用原子名字元组（同一对象）；合法 Basic→Bubble 的反制 helper **1** 次，两个交棒的回合起始 helper **各 1** 次，第二次 Basic 报出合法反制窗、明确放弃后生命 **100→92**，实测命中缩放 helper **1** 次。视角顺序、私区/对手计数、能量、日志代数/文本及全部事件等值。
- 每个解释器都独立与冻结比较全序列。命中序列 CPython/Pyodide SHA 分别 `c8dd1a927519c8363c7044993ff3091af975aa5a02e5fc0937a607feea3d7c65` / `289b892d637580bca2e9d57e4af68ffbf7a932457d8837771ad8176ab7885302`；使用未被禁用的 `fixture_base:allowed` 正常开局，合成有序状态序列 `fe85730ccda990fe08f736af95f82bfa7720d7181efbf422eb2035f33bcced8e` / `6924aec8282c52b8c9b3d56c2160c5290721e40eb19b6f6df3d325253f3fd8a3`。逐解释器的 SHA 保留原表示；跨解释器核对 JSON 值，不把 Python 的 `1.0` / JS 的 `1` 宣称为原串等字节。
- [Node 驱动](<../../tests/compat/packaging/probe_worker.mjs>)使用原 Worker，保留两次 boot、initialize、全部阶段通知、动作 envelope 与完整回复。比较时只换掉已独立核对等于真实 ZIP 字节数的 `bundle_buffer.bytes`，局键只规范化已验格式的随机部分；逐解释器的完整事件序列、实际包长度和 SHA 仍在 `--inventory` stdout。

| 本机一次空/同进程稳态 | AST 解析数 | 根/Mod glob 各自次数 | 打包 ms（n=1） |
| --- | ---: | ---: | ---: |
| 冻结 | 40 / 20 | 2 / 1 | 6872.238 / 2832.137 |
| 候选 off | 50 / 25 | 2 / 1 | 2595.649 / 995.521 |
| 候选 reuse | 25 / 25 | 1 / 1 | 1425.184 / 1491.851 |
| 候选 both | 25 / 0 | 1 / 1 | 1382.214 / 17.770 |

### 热拓扑与实际 Edge

- `bash-e9b59350a1b242d7` **exit 0，56.306 s**：[缓存夹具](<../../tests/compat/pack-cache/probe.py>) `off → imports → both → off` 四臂 n=2、正式 46 项同序同 hash/强 ETag；**19** 个合成热转移逐项等值，覆盖同尺寸同 mtime 的规则字节/导入、叶子和初始化文件出现/消失、未达路径、语法错误恢复。首冷/稳态 AST **50/25、25/0、25/0、50/25**；本次稳态 P50 **1517.252 / 18.882 / 19.282 / 1554.024 ms**，不可当作长期性能或服务承诺。
- `bash-ac7d749784e1489b` **exit 0，123.918 s**：[本轮 Edge 原始回执](<../../tests/compat/worker-browser/.runs/batch3-compare-cache-fae_z38v/report.json>)，probe 122.91 s，Edge **158.0.4370.45** / Playwright **1.65.2**。每臂 fresh profile，原 [模块 Worker](<../../static/js/solo-local-worker.js>) SHA-256 `148dc2c5fb95aa8275725f2dae4e1efe402fea73043644e5ca76856598866a7a`，恰好 8 个既定 GET（一次 ZIP），两个 HTTP GET 和两个 HTTPS CONNECT 哨兵全部拒绝，另有每臂六次后台拒绝。每臂 **12** 个实际 Worker 合法动作（指南针选牌、泡泡反制、叶子两交棒、第二窗等待后显式不反制、全量日志），阶段通知和原 replies 保留。比较前分别核对 `bundle_buffer.bytes` **1,073,030 / 1,076,120**；保留尺寸的摘要旧 `2c0059d17c0491255cc13e0c7f55cc3ae3e2b0e7250a7f9673d8f2bda6f65adc`、候选 `a0cd32bfd502576c525cd9444a386b0fdcaf7e1b178a6356b02124e0f2a50031`，只将核准尺寸换标记后四臂共同 `376f06e26b147afc2a9bcdabace465c9dca647e7466da3bea28823d686f09569`。
- Edge 用真实 Flask 响应体经受控回环供给，未经固定 manifest 时钟，原始 ZIP SHA 按臂保留，不声称彼此相等。双缓存的真实路由前/后/命中 memo **0→25→25**、条目对象重用、同进程第二个响应体相同。Edge fresh ready n=1 为 **3614.8 / 2580.9 / 2875.1 / 2242.1 ms**；测试页同一活 Worker 再 boot 仅验 memo，不是 HTTP/浏览器缓存、UI 自动读秒或真实吞吐测量。其余环境/时序见原报告。

回滚只选择同套审核过的源码和配套清单；缓存两旗标仍可独立关。未重跑历史工件、未覆盖旧回执、未启动中央发布树、未改规则/前端/生产设置或提交；不推及未知 Mod 或所有游戏玩法。
