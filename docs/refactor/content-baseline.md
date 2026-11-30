# S0 内容行为基线：故事、合作、Mod v2

## 独立复跑

在两个 checkout 的公共父目录用已安装项目依赖的 Python 执行：

```bash
python -X utf8 -B GTN-next/tests/compat/content/compare_content.py
```

默认跑四项。可附加 `--scenario story-solo`、`--scenario coop-public`、`--scenario coop-engine` 或 `--scenario mod-v2`（可重复）。冻结侧默认为相邻的 `GTN-audit-source`，也可用 `--reference` 提供该 checkout 的路径。开始和结束均要求冻结 HEAD 为 `0e233ac09f5f1802488981a897b0900b59b7fc7d` 且工作树干净。用默认断言设置运行。

[对照驱动](<../../tests/compat/content/compare_content.py>)对每项启动两个独立 Python 进程，分别从冻结侧和候选侧加载生产模块，共用夹具、不共用内存或数据库。工作目录、SQLite/WAL 和轨迹均在一次性临时目录；剔除继承的业务环境，不启动 HTTP 服务、浏览器或额外子进程，拒绝外部连接和 DNS（允许 Windows Eventlet 进程内唤醒所用的数字回环）。不访问玩家数据、旧工作区或线上。

按步骤比较请求/命令、观察到的状态、事件/错误及随机记录。列表、牌堆和事件顺序原样比较；对象只按键比较，保留值类型；大体量故事目录以规范 JSON 的 SHA-256 比较，保留目录版本、ETag、缓存响应和数组顺序。失败退出非零并给出首个不同字段或子进程断言；轨迹不落入任一 checkout。

## 实测对照

初始对照在 4 项、77 步上逐字段一致。第 60 批为第 49 批已验收的单人故事提示补齐明确的双侧预期。冻结响应须为 409、`STORY_CONTENT_VERSION_OLD` 和含原自动清理说明的完整文案。候选同一路径须为已验收的短文案，余下字段、事件、缓存及随机调用仍逐步严比。新断言核对旧版读取和拒绝后存档行、动作收据与银行余额，三者都与请求前一致。

| 场景 | 步数 | 结果与证据 |
| --- | ---: | --- |
| 单人故事 `story-solo` | 14 | 真实登录态门禁、Flask 路由及合成 SQLite：目录 ETag/304，开档并按花园普通流程选择赐福 `wealth_and_basics`，进入 `s1-f02-n0`，出牌产生 `elixir_spent → card_played → enemy_damage`，结束回合 10 个事件，重读获得相同作战检查点。重复动作零新事件，过时修订被 409 `STATE_VERSION_OLD` 拒绝；库内 5 条已受理动作回执。schema 9、规则 1、内容 `story-redesign-10-4debdf6ac928`；合成 `story-redesign-8` 仍能作为不兼容旧档读取，动作被 409 `STORY_CONTENT_VERSION_OLD` 拒绝且未新增动作回执。 |
| 公开合作入口 `coop-public` | 5 | 普通合成账号的 `GET bootstrap`、`GET party`、`POST party`、`POST party/start`（均在 `/api/story/coop/` 下）都是 HTTP 410 / `COOP_STORY_REMOVED`；SQLite 中队伍、旅程均为零。冻结版本此处没有可以成功开局的公开 HTTP 流程。 |
| 合作保留下游 `coop-engine` | 48 | 两席使用正式合作状态构造器及命令/战斗解析器，走普通难度开局、各自赐福、全票选择 `s1-f02-n0`、30 次出牌、5 次敌方阶段、首战胜利。逐步比较权威状态、回执、有序事件、公开事件及两席投影；单方投票只公开是否提交，未到齐不触发敌方阶段。分别将 `magic_shell` 加入自己牌组、跳过且不改牌组，两席完成才回地图。schema 10、规则 1、内容 `story-redesign-10-4debdf6ac928-coop-full-journey-1-a9692b92a081`。 |
| 声明式 Mod v2 `mod-v2` | 10 | 通过实际加载器与服务端引擎使用合成包（format 2 / API 2.0 / 包版本 1.3.0），同入口拒绝 format 1、API 3.0。牌的 `on_play` 消耗 1 点 `elixir`、加自定义状态并挂起为仅行动者可见的确认；确认后恰调用一次随机原语、实扣 3 点生命；交棒后换另一席取消，走取消日志分支、无额外随机或伤害；最终重新同步。比较有序事件、双方状态、全日志、装载顺序与散列。 |

- 单人故事使用[公开建档](<../../gtn/transport/story_http.py#L262>)、[目录](<../../gtn/transport/story_http.py#L533>)和[动作](<../../gtn/transport/story_http.py#L286>)。夹具固定 UTC `2026-11-01T00:00:00Z`、建档 ID 和种子；旧内容标记只写入本场景临时库。用真实种子 PRNG，记录 `story_engine`、`story_mode` 的初始化及随机原语（454 条）。
- 合作的[公开门禁](<../../app.py#L22736-L22747>)未改动。下游用例独立复用[普通合作建档适配器](<../../app.py#L23299-L23308>)的构造与设置，以及[公开动作适配器所保留的调用顺序](<../../app.py#L23600-L23638>)：战斗命令使用真实出牌、轮次、敌方解析器，胜利后才推进并重编序事件，再按适配器形状投影。不经 staff demo、不改开关、不注入战斗状态。记录地图 PRNG 及夹具 seed 前缀的散列输入和输出（530 条，含确定性标识生成，并非每条均为随机抽样）。故事与合作用例见[故事与合作探针](<../../tests/compat/content/probe_story.py>)。
- [当前 Mod 探针](<../../tests/compat/content/probe_mod_v2.py>)直接调用 Mod 加载器及服务端 1v1 引擎，比较包校验结果、装载顺序、规则散列和各席状态。种子 `23591` 驱动真实 `randint`，记录区间、结果和交互顺序。素材为声明式合成包。

## 未覆盖

- 合作公开路由当前按关闭处理；不把下游规则一致当作合作 HTTP 开局、动作持久化、幂等重连或跨版本恢复已测。分歧投票未测（这条首战后自然路线只有一个选项），未走其它角色、分支、难度或完整多阶段旅程。
- 单人故事未完成整局；旧版本用例是旧内容标记的读/动作门禁，不是历史真实档案的回放、迁移或回流验证。未验证跨账号经济、线上奖惩或持久数据迁移。
- 本探针覆盖 Flask 测试客户端与服务端规则入口。JS/DOM、浏览器 Worker、真机、网络断线、市场发布、旧 Mod 留存与重放、跨包冲突和全部声明式操作超出这组样本范围。
