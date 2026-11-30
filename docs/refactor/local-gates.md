# GTN 本地兼容与回归门禁

**当前候选布局**：独立发行树、训练缓存与训练 Worker 使用统一 `gtn/` 命名空间的独立 `--namespace-layout` 合同。旧分批清单和既往 JSON 不回填。

[分阶段台账](<plan.md>)是范围和切换状态；本页只说明怎样复跑。所有候选都与相邻、工作树干净的固定 [官方源码](<../../../GTN-audit-source/>) `0e233ac09f5f1802488981a897b0900b59b7fc7d` 比较。实际验证是独立 `GTN-next` 工作树，不以 HEAD 与基线相同来暗示它没有本地改动。

## 日常门禁

从两个 checkout 的公共父目录，使用已经准备好的 Python 3.12 和冻结依赖（Flask、SQLite/WAL、Eventlet、Flask-SocketIO、浏览器以外的测试包）：

```bash
py=GTN-architecture-audit/scratch/runtime/Scripts/python.exe
"$py" -X utf8 -B GTN-next/tests/compat/run_local_gates.py --list
"$py" -X utf8 -B GTN-next/tests/compat/run_local_gates.py
"$py" -X utf8 -B GTN-next/tests/compat/run_local_gates.py --only rule-oracle --only match-wire --verbose
```

[运行器](<../../tests/compat/run_local_gates.py>)逐门独立进程串行执行；允许列表不继承应用环境、密钥/代理/DSN、用户站点和挂钩插件。不会安装依赖、打开用户浏览器、读真实玩家数据或访问生产。隔离效果由各探针的短生命周期子进程、只读固定树、临时 SQLite 和经过校验的本机回环守卫提供，不是通用外网防火墙。不要绕过现有守卫，不要把独立计时试验与其他重负载并行。

- `PASS` 是该门按既有口径通过；出错、超时、可识别的意外跳过或仓状态前后不同为 `FAIL`，总退出码非零。未给可选工具或通过 `--only` 选掉的是 `NOT_RUN`，不是通过。
- 末尾 `SUMMARY` JSON 带冻结提交、候选 HEAD、候选差异 SHA-256、每门退出码和耗时。`--report 路径` 在两棵 Git 树之外独占创建新收据，不覆盖历史；含 [独立 Git 树烟测](<release-tree.md>)回执。`gtn-candidate-v2` 指纹覆盖 HEAD、Git 可见的暂存 blob／模式与工作树差异，以及发生变化的文件实际字节；暂存不同但工作树内容相同也会使指纹变化。不锁定文件，也不证明中途没有短暂改回。旧收据的无版本指纹不得与 v2 直接比较。不要在完整门禁运行期间编辑它覆盖的工作树。
- 失败时保留原 `SUMMARY` 与子探针结果。`--only 门名 --verbose` 定向复跑；不能用重复跑覆盖首次失败，也不能单方面调宽 UI 或规则容差。耗时是本地测试 wall time，不是站点 P95。

## 可选工具（路径为本机示例）

另需独立浏览器 Python（Playwright、Pillow、Jinja2 预装）、现有 Edge、DSH 捆绑 Node/pnpm、已锁定且已装好的 [ASGI 专用虚拟环境](<../../tests/compat/asgi/requirements.txt>)、PATH 上的 PowerShell 7.4+。若缺任一工具，按 `--list` 仅跑现有门，不下载或污染应用环境。TypeScript 私有离线包的准备见 [本地构建](<web-typescript.md#L9-L36>)。

```bash
py=GTN-architecture-audit/scratch/runtime/Scripts/python.exe
runtime=/c/Users/HUAYUSHITING/.dsh/dsh-runtimes/dsh-primary-runtime/dependencies
edge="C:/Program Files (x86)/Microsoft/Edge/Application/msedge.exe"
"$py" -X utf8 -B GTN-next/tests/compat/run_local_gates.py \
  --browser-python "$(command -v python)" --edge "$edge" \
  --node "$runtime/node/bin/node.exe" --pnpm "$runtime/pnpm/bin/pnpm.mjs" \
  --asgi-python GTN-architecture-audit/scratch/asgi/Scripts/python.exe --with-reconnect --with-finish-recovery \
  --report GTN-architecture-audit/evidence/refactor-gates-new.json
```

Edge 使用新开的无头进程与上下文；`card-capabilities` 强制分别触发 cqi 和嵌套 flex 缺失，冻结 A/A 后才跑当前树。`--with-reconnect` 包括四席实际 WS，以及直连和单跳的真实 TLS 回环，临时 CA 只精确验证本机对端，不新增系统信任。`team-wire-ab` 也只在本轮 `team-wire-aa` 按固定摘要通过后运行；每臂验证实际反制、八次定向回补和 2v2 未调用 1v1 接缝。统一入口只在本轮 `proxy-host-aa` 输出固定摘要且通过后运行 `proxy-host-ab`；失败时候选为 `NOT_RUN`。用 `--only` 选候选时须同时选冻结 A/A。A/B 自身仍先用另一独立冻结臂复核固定摘要，通过才启动候选。`training-worker` 跑四臂：旧真值明确使用原 41 成员合同，候选三臂用当前独立规则包增量合同（第四批 48 成员、27 个 Python 输入）并继续比较逐步动作；首批 43、第二批 44、第三批 46 成员的独立回执保留。`shared-counter` 对照 1v1 / 2v2 的受理后共享结算，`turn-start` 对照三个模式的首段语义；`atomic-registry` 冻结词表、校验与实例绑定；`attack-hit-scaling` 验证两个模式共用倍率前后的完整次序。`training-pack` 另在 CPython 和 Node Pyodide 验证包、显式词表、实际攻击与规则 ABI（当前首用／稳态各 1）。`minigame-package` 先比两冻结臂，再比当前树的 57 个 HTTP 观测和 8 张表；`community-regression` 在同一临时数据库守卫下执行四个社区相关测试文件；[完整 HTTP 冻结差分](<community-http.md>)与[社区用例的实迁差分](<community-package.md>)另留收据。`structure-regression` 同样以临时数据库执行房间／重赛、天梯及卡组、键位、战报和治疗日志的直接测试，不启动浏览器。故事分别测真实 Edge Worker 与 checkpoint，以及需要 Node 24+ 的纯离线同代七源包；两者不是同一次浏览器迁移。`browser-match-default` 严格比较三个 60 ms 臂；`browser-match-lifecycle` 单独验证[自然失焦到可信触屏目标及真实发包](<browser-match.md#L67>)，仍输出原即时比较和红灯，不替代前一门。[25 ms 的完整比较及红灯](<browser-match.md#L30-L53>)原样保留。`--with-finish-recovery` 另选[真实终局→旧版 HTTPS 读与接续](<finish-recovery.md>)；默认只跑其离线护栏，实际三臂需独占时段和同一临时证书工具，探针内冻结两臂不等价即停。无容量压力测试、部署或证书替换。工具路径不同请替换，不解封网络或接管用户会话。

## 如何读结果

| 本地证据 | 可用结论 | 不能替代 |
|---|---|---|
| [冻结规则](<rules-baseline.md>)、[预测](<prediction-baseline.md>)、[内容](<content-baseline.md>)、行为回归 | 指定模式的命令、各席视图、随机轨迹、事件与设置保持 | 全牌集与每种隐藏模式、所有历史内容版本 |
| [实际宿主](<host-baseline.md>)、[双席 WS](<match-wire-baseline.md>)、[四席 WS](<team-wire.md>)、[反制时钟](<coalescer-timing.md>)、[两房混流](<coalescer-mix.md>)、[登录重连](<reconnect-baseline.md>)、[单跳 TLS](<proxy-host.md>) | 选定合法动作、受众、规则时钟、会话升级、完整回补和终局 | 真实地区/慢网、多角色长时承载和协议切流 |
| [SQL 基准](<data-baseline.md>)、[WAL 恢复](<recovery-pack.md>)、[对象同代](<object-epoch.md>)、[新写回流](<recovery-forward.md>)、[奖励与回放](<match-finish.md>)、[真实终局回流](<finish-recovery.md>) | 合成恢复与旧读器接续、终局实写和错代反例，不覆盖现有目标 | 授权真实历史、真实迁移的新写回流、值班演练 |
| [截图与输入](<ui-baseline.md>)、[四种卡牌能力输入](<card-capabilities.md>)、[保留旧启动](<startup-readiness.md>)、[TS 公告](<web-typescript.md>) | 同环境原貌、模拟旧端分支、范围内经典脚本行为 | 最低旧端真机、所有主题/设备/动画或整站提速 |
| [训练运行包](<runtime-bundle.md>)、[暖缓存](<worker-import-cache.md>)、[训练 Worker](<worker-browser.md>)、[故事 Worker](<story-worker.md>) | 训练 ZIP CPU 工作量与合成动作等价、故事验证恢复 | 实际用户冷启、动态 Mod、全旅程和脱敏真实样本 |
| [ASGI 三传输](<asgi-loopback.md>)、[有界 SQLite 执行](<blocking-lane.md>) | 原生只读事件、sender-only、连接升级和任务清理；独立 WAL 线程池受理/拒绝、请求取消、提交/回滚、排空 | 生产宿主、会话、共享房间、真实写入所有权、宕机和部署 |

每个专项文档保留命令、环境和已测/未测；浏览器原始大文件和 probe 输出写到本地忽略目录，不作为源附件提交。若没有旧端真机、授权历史副本和类生产环境，应沿用当前入口，而不是把合成通过写成全面迁移。
