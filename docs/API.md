# GTN API 接口与权限

> 审计日期：2026-08-15
> 代码基准：<code>app.py</code> 中的 Flask 与 Flask-SocketIO 路由

本文记录当前游戏本体会使用的接口。它是开发文档，不是对外承诺的第三方 API：字段与事件可能随游戏规则调整，未经明确许可不应使用脚本批量调用。

本文有意不记录管理密码、访问密钥、管理命令语法、服务器文件路径和敏感响应字段。管理接口只列权限与用途。

## 通用约定

- HTTP 基址为当前网页同源地址，正文通常使用 UTF-8 JSON。
- 登录状态保存在服务端会话中，由同源 Cookie 关联；当前没有面向第三方的 Bearer Token 或 API Key。
- 客户端应使用 <code>credentials: same-origin</code>，不要自行保存或转发会话 Cookie。
- 成功响应通常包含 <code>{"success": true}</code>；失败响应通常包含 <code>{"success": false, "error": "..."}</code>。
- 常见状态码：<code>400</code> 参数错误、<code>401</code> 未登录、<code>403</code> 权限不足、<code>404</code> 资源不存在、<code>409</code> 状态冲突、<code>429</code> 请求过快、<code>503</code> 数据库或服务暂不可用。
- 客户端提交的房间、玩家、牌、目标、费用和状态都不可信。最终合法性由服务器根据会话、房间、阶段、回合和当前状态重新判断。
- HTTP 与 Socket.IO 均按同源部署设计；没有开放跨域调用约定。

## 权限级别

| 标记 | 含义 |
| --- | --- |
| 公开 | 登录前即可读取，或属于注册、登录入口 |
| 可选账号 | 未登录可读取；登录后会附带自己的数据 |
| 账号 | 必须登录注册账号，游客不可用 |
| 玩家会话 | 必须先通过 Socket.IO 的 <code>login</code> 建立当前连接；部分模式允许游客 |
| 受限会话 | 使用独立的导出器、内测或管理会话，不等于普通账号登录 |
| Staff | 账号身份必须为 <code>staff</code> 或 <code>admin</code> |
| Admin | 管理会话或账号身份必须满足对应管理员检查 |
| 本机 | 仅应用主机的直连健康检查可用；经反向代理的外部请求不算本机 |

## 公开与基础接口

| 方法 | 路径 | 权限 | 用途与主要参数 |
| --- | --- | --- | --- |
| GET | <code>/api/healthz</code> | 公开 | 轻量存活检查；只应用于负载均衡与部署探针 |
| GET | <code>/api/changelog</code> | 公开 | 更新日志；查询参数 <code>limit</code> |
| GET | <code>/api/auth/me</code> | 公开 | 检查当前账号会话；未登录返回 <code>authenticated=false</code> |
| GET | <code>/api/leaderboard</code> | 可选账号 | 排行榜；<code>scope=season|total</code>、<code>min_games</code>、<code>limit</code>，登录后可附自己的名次 |
| GET | <code>/api/cards</code> | 公开 | 卡牌目录；可传 <code>disabled_mods</code>、<code>include_all_mods</code>、<code>mode</code> 及社区模组选择 |
| GET | <code>/api/opening-events</code> | 公开 | 配装倾向/开局事件目录；模组参数与卡牌目录一致 |
| GET | <code>/api/mods</code> | 公开 | 内置模组目录；<code>summary=1</code> 返回精简信息 |
| GET | <code>/api/mod-studio/schema</code> | 公开 | 模组编辑器用的 op 契约（步骤白名单 + 仅运行时 op），只读 |
| POST | <code>/api/mod-studio/validate</code> | 公开（限流） | 只校验不执行：复用加载器合并 locales 后跑 v2 校验；请求体上限 256 KB，校验在线程池中运行 |
| GET | <code>/api/community-mods</code> | 可选账号 | 社区模组目录；登录后仅增加当前账号的管理标记 |
| GET | <code>/api/mod-assets/&lt;asset_id&gt;</code> | 公开 | 读取已登记的模组图片资源 |
| POST | <code>/api/font-subsets/community</code> | 公开、限流 | 为已登记社区模组准备缺字字体子集；仅接受模组选择数据 |
| GET | <code>/api/hidden-features/status</code> | 公开 | 当前会话是否已解锁隐藏入口 |
| GET | <code>/api/ai-1v1/status</code> | 公开 | Phelren 模型状态、公共入口开关与容量；`enabled` 表示模型功能，`public_entry_enabled` 表示玩家入口，只有登录账号且两者均开启时 `available=true` |

### 休闲花园 · 2048（内测，仅 staff / admin）

入口页面 <code>/minigame/2048</code>（未登录 401、无权限 403，均由服务端角色表判定；
普通账号知道地址也进不去）。规则与随机数在客户端与服务端同源，服务端会重放验证后才计分。

| 方法 | 路径 | 权限 | 说明 |
|------|------|------|------|
| GET | <code>/minigame</code> | 登录账号 | 休闲花园列表页；<code>?from=lobby\|home</code> 决定返回去处（从大厅来的返回大厅） |
| GET | <code>/minigame/2048</code> | 登录账号 | Craft Eternal 页面；未登录返回 401 |
| GET | <code>/minigame/suika</code> | 管理员（admin/staff） | 合成大花花页面（内部测试中）；未登录 401、普通账号 403 |
| GET | <code>/minigame/suika/sw.js</code> | 同页面 | 局部 Service Worker（scope=/minigame/suika），只缓存页面外壳，不缓存接口/身份响应 |
| GET/POST | <code>/api/minigame/prefs</code> | 登录账号 | 小游戏通用偏好：<code>decline_invites</code> 是**账号级**开关（所有小游戏共用），在服务端邀请处理处生效 |
| GET | <code>/api/minigame/suika/state</code> | 管理员、限流 | 合成大花花的云端存档（没有活动局就开一局）；返回局数据、自己的名次与规则参数 |
| POST | <code>/api/minigame/suika/sync</code> | 管理员、限流 | 增量同步：<code>game_uid</code>、<code>from_index</code>、<code>drops</code>（`[{t,x}]`）、<code>claimed_score</code>、<code>claimed_max_tier</code>、<code>source</code>；**立刻落库** + 启发式校验（分数只增/单批增量上限/投放间隔≥400ms/游戏时间推进不超过墙钟 1.5 倍+2 分钟/累计投放上限），未通过则只存进度不入榜 |
| POST | <code>/api/minigame/suika/restart</code> | 管理员、限流（60/300s） | 关闭旧局并开新局（旧局记录与未同步投放保留） |
| GET | <code>/api/minigame/suika/leaderboard</code> | 管理员、限流（300/300s） | <code>window=14d|all</code>、<code>limit</code>（默认 100，1–100）；榜单 15 秒短缓存；行内含 <code>source</code>（离线申报的成绩会带 offline 标记）；最近奖期与奖池参数 |
| GET | <code>/minigame/2048/sw.js</code> | 同页面 | 局部 Service Worker（scope=/minigame/2048），只缓存页面外壳，不缓存接口/身份响应 |
| GET | <code>/api/minigame/2048/state</code> | 登录账号、限流 | 读取当前活动局（棋盘、分数、已验证进度、色板、偏好）；没有活动局时开一局 |
| POST | <code>/api/minigame/2048/sync</code> | 登录账号、限流 | 增量同步：<code>game_uid</code>、<code>from_index</code>、<code>ops</code>（l/r/u/d 串或数组）、可选 <code>claimed_score</code>/<code>claimed_cells</code>、<code>source=online|offline</code>；服务端从检查点重放验证，冲突返回 409 + 服务器分支快照 |
| POST | <code>/api/minigame/2048/restart</code> | 登录账号、限流（60/300s） | 关闭旧局并开新局（旧局记录与未同步操作保留） |
| GET/POST | <code>/api/minigame/2048/prefs</code> | 登录账号 | 读取/保存偏好：<code>decline_invites</code>（服务端邀请处生效）、<code>show_numbers</code> |
| GET | <code>/api/minigame/2048/leaderboard</code> | 登录账号、限流（300/300s） | <code>window=14d|all</code>、<code>limit</code>（默认 100，钳 1–100）；榜单 15 秒短缓存；返回榜单、自己的名次与最近奖期 |

公开读取只覆盖页面渲染所需资料，不包含账号私有数据、完整回放、服务器诊断或写入能力。

## 账号与身份

| 方法 | 路径 | 权限 | 主要请求字段 / 行为 |
| --- | --- | --- | --- |
| POST | <code>/api/auth/register</code> | 公开、限流 | <code>username</code>、<code>password</code>、<code>password_confirm</code> |
| POST | <code>/api/auth/login</code> | 公开、限流 | <code>username</code>、<code>password</code> |
| POST | <code>/api/auth/logout</code> | 当前会话 | 清除当前账号和记住登录状态 |
| POST | <code>/api/auth/change-password</code> | 账号 | <code>old_password</code>、<code>new_password</code>、<code>new_password_confirm</code>；成功后注销全部设备 |
| POST | <code>/api/auth/change-username</code> | 账号 | <code>username</code> 或 <code>new_username</code> |
| POST | <code>/api/auth/delete-account</code> | 账号 | 软注销当前账号 |
| POST | <code>/api/auth/skin</code> | 账号、限流 | 保存 <code>skin</code> |
| GET | <code>/api/auth/me</code> | 公开 | 返回当前会话的公开账号资料 |
| GET, POST | <code>/api/account/keybindings</code> | 账号 | 读取或保存 <code>keybindings</code>；保存可带 <code>expected_revision</code> 防止覆盖新版本 |

账号接口只允许操作当前会话对应的账号。玩家编号、用户名或请求体中的其他身份字段不能替代服务端会话。

## 信誉、举报与账号关联

| 方法 | 路径 | 权限 | 行为 |
| --- | --- | --- | --- |
| GET | <code>/api/account-integrity</code> | 账号 | 自己的信誉、流水、相关举报与10分钟内可举报的2v2对局 |
| POST | <code>/api/account-integrity/team-reports</code> | 账号 | <code>match_id</code>、<code>target_user_id</code>、<code>reason</code>；仅可举报刚结束对局中的队友 |
| POST | <code>/api/account-integrity/team-reports/&lt;report_id&gt;/&lt;action&gt;</code> | 账号 / Staff | 对手确认、本人撤回；Staff可撤销已成立举报并返还实际扣分 |
| POST | <code>/api/account-integrity/appeal</code> | 账号 | 提交自己的关联误判申诉，必须填写理由 |
| GET | <code>/api/account-integrity/staff</code> | Staff | 查看风险解释、待处理申诉与举报，不返回设备或网络标识 |
| POST | <code>/api/account-integrity/staff/&lt;action&gt;</code> | Staff | 有审计的合并、解除和申诉处理；解除时须明确起始信誉与理由 |
| GET | <code>/api/admin/reputation</code> | Admin | 按 <code>user_id</code> 查看目标信誉与信誉流水 |
| POST | <code>/api/admin/reputation/adjust</code> | Admin | 以 <code>user_id</code>、<code>delta</code>、<code>reason</code> 手动调整信誉并写入审计流水 |

写入采用严格字段白名单、当前会话身份与独立账号限流，受全局同源保护。对手确认期为结算后24小时；已过期、撤回或处理完毕的举报不能重新扣分。完整规则与自动识别方法见 [信誉与关联账号](ACCOUNT_INTEGRITY.md)。私有响应禁止缓存；公开身份只包含信誉等级及50分档关联花阶，不包含精确信誉流水、关联成员或识别摘要。

## 荆露、成就、称号与商店

| 方法 | 路径 | 权限 | 用途 |
| --- | --- | --- | --- |
| GET | <code>/api/thorn-dew</code> | 账号 | 荆露中心、签到和任务进度 |
| POST | <code>/api/thorn-dew/checkin</code> | 账号 | 领取当日签到 |
| GET | <code>/api/achievements</code> | 账号 | 成就、里程碑、称号与荆露摘要；可传 <code>lang</code> |
| POST | <code>/api/titles/equip</code> | 账号 | 按顺序保存最多三个 <code>title_ids</code> |
| POST | <code>/api/titles/name-style</code> | 账号 | 从自己拥有的称号中选择 <code>title_id</code> 与 <code>segment_id</code> 作为昵称颜色 |
| GET | <code>/api/title-shop</code> | 账号 | 当日称号商店 |
| POST | <code>/api/title-shop/refresh</code> | 账号 | 消耗荆露主动刷新 |
| POST | <code>/api/title-shop/lock</code> | 账号 | 设置 <code>locked</code> |
| POST | <code>/api/title-shop/purchase</code> | 账号 | 购买当前 <code>set_id</code> 中的 <code>slot</code> |

价格、库存、拥有数量和奖励全部由服务器计算；客户端显示值不能作为结算依据。

## 故事模式

故事模式的所有数据接口都要求登录账号。<code>run_id</code> 也必须属于当前账号。

| 方法 | 路径 | 用途与主要参数 |
| --- | --- | --- |
| POST | <code>/api/story/presence</code> | 页面心跳；<code>client_id</code>、<code>activity</code> |
| POST | <code>/api/story/afk-check</code> | 回答挂机检测；<code>client_id</code>、<code>id</code>、<code>hold_ms</code> |
| GET | <code>/api/story/discoveries</code> | 当前账号的故事图鉴发现记录 |
| POST | <code>/api/story/discoveries/read</code> | 标记新发现已读 |
| GET | <code>/api/story/run</code> | 获取当前旅程 |
| POST | <code>/api/story/run</code> | 创建旅程 |
| GET | <code>/api/story/content</code> | 当前故事内容与版本 |
| POST | <code>/api/story/run/action</code> | 提交原子操作；<code>run_id</code>、<code>action_id</code>、<code>action_type</code>、<code>state_version</code>、<code>payload</code>、<code>client_id</code> |
| POST | <code>/api/story/run/abandon</code> | 放弃当前旅程；返回是否实际放弃 |
| POST | <code>/api/story/run/reset-map</code> | 开发工具需已启用、账号有权且当前为开发局；否则返回 404 |

故事内容的两个实现细节（客户端可以依赖）：

- <code>GET /api/story/content</code> 带 <code>ETag</code> 与
  <code>Cache-Control: private, no-cache</code>；下次发送匹配的 <code>If-None-Match</code>
  可收到 304，不必重复下载内容。
- <code>POST /api/story/run/action</code> 在线程池完成引擎结算与存档写入；
  客户端仍按新 <code>run</code> 状态、再按 <code>events</code> 播放。

### 已退役的故事接口

以下旧路径仍保留响应契约：未登录返回 401；登录后（包括管理员）返回 410，不执行原操作。

| 原接口 | 410 错误码 |
| --- | --- |
| <code>GET /api/story/run/saves</code>；<code>POST /api/story/run/save</code>、<code>/api/story/run/save/delete</code>、<code>/api/story/run/load</code> | <code>STORY_MANUAL_SAVES_REMOVED</code> |
| 原有的 <code>/api/story/coop/*</code> 接口 | <code>COOP_STORY_REMOVED</code>，并保留 <code>Cache-Control: private, no-store</code> |

退役未删除历史存档。经原有权限控制的管理员工具仍可处理历史数据；独立的网页合作演示不属于已退役接口。

## 社交、私信、反馈与举报

以下接口均要求登录账号，并继续执行好友关系、封禁、禁言、长度和频率检查。

| 方法 | 路径 | 用途与主要参数 |
| --- | --- | --- |
| GET | <code>/api/social/friends</code> | 好友与申请；<code>mark_read</code> |
| GET | <code>/api/social/unread</code> | 社交、私信、反馈未读数 |
| POST | <code>/api/social/friends/add</code> | 按 <code>identifier</code> 申请好友 |
| POST | <code>/api/social/friends/respond</code> | <code>request_id</code>、<code>action</code> |
| POST | <code>/api/social/friends/remove</code> | 删除 <code>user_id</code> |
| POST | <code>/api/social/settings</code> | 保存社交与游客观战设置 |
| GET | <code>/api/social/dm/threads</code> | 私信会话列表；<code>limit</code> |
| GET | <code>/api/social/dm/messages</code> | 只读获取；<code>thread_id</code>、<code>limit</code> |
| POST | <code>/api/social/dm/messages/read</code> | 显式标记 <code>thread_id</code> 已读 |
| POST | <code>/api/social/dm/send</code> | <code>identifier</code> 或 <code>target_user_id</code>、<code>text</code> |
| GET | <code>/api/feedback/summary</code> | 反馈摘要与未读数 |
| GET | <code>/api/feedback/threads</code> | 反馈工单列表；<code>status</code>、<code>limit</code>；Staff 可使用受控的 <code>staff</code> 视图 |
| GET | <code>/api/feedback/messages</code> | 只读获取；<code>thread_id</code>、<code>limit</code> |
| POST | <code>/api/feedback/messages/read</code> | 显式标记 <code>thread_id</code> 已读 |
| POST | <code>/api/feedback/send</code> | 新建或回复反馈；<code>thread_id</code>、<code>category</code>、<code>title</code>、<code>text</code>、<code>replay_id</code> |
| POST | <code>/api/feedback/status</code> | 更新自己有权处理的 <code>thread_id</code> 状态 |
| GET | <code>/api/public-feedback/summary</code> | 公开反馈中心摘要：是否登录、是否 Staff、作者/Staff 未读数 |
| GET | <code>/api/public-feedback/notifications</code> | 当前账号的未读通知（作者更新、关注更新、Staff 待处理请求） |
| GET | <code>/api/public-feedback/issues</code> | 公开问题列表；<code>kind</code>、<code>status</code>、<code>q</code>（标题/正文搜索）、<code>sort</code>、<code>page</code>、<code>per_page</code>；Staff 可带 <code>include_hidden</code> |
| POST | <code>/api/public-feedback/issues</code> | 登录后发布漏洞/建议；<code>kind</code>、<code>title</code>、<code>body</code>、可选 <code>replay_id</code> |
| GET | <code>/api/public-feedback/issues/&lt;issue_id&gt;</code> | 公开问题详情与状态历史；游客仅返回前 3 条评论 |
| POST | <code>/api/public-feedback/issues/&lt;issue_id&gt;/comments</code> | 发表公开评论 |
| PATCH | <code>/api/public-feedback/comments/&lt;comment_id&gt;</code> | 作者 5 分钟内编辑自己的评论 |
| DELETE | <code>/api/public-feedback/comments/&lt;comment_id&gt;</code> | 作者 5 分钟内删除自己的评论 |
| POST | <code>/api/public-feedback/issues/&lt;issue_id&gt;/vote</code> | 投票/取消投票；probable 及以上关联账号按同组拦截并实时去重 |
| POST | <code>/api/public-feedback/issues/&lt;issue_id&gt;/watch</code> | 关注/取消关注，返回关注数 |
| POST | <code>/api/public-feedback/issues/&lt;issue_id&gt;/not-fixed</code> | 玩家对已修复问题提交“仍未修复”，待 Staff 复核 |
| GET | <code>/api/public-feedback/issues/&lt;issue_id&gt;/private</code> | 作者/Staff 读取私密补充并标记已读 |
| POST | <code>/api/public-feedback/issues/&lt;issue_id&gt;/private</code> | 作者/Staff 发送私密补充 |
| POST | <code>/api/public-feedback/issues/&lt;issue_id&gt;/read</code> | 作者/Staff 标记当前问题已读 |
| POST | <code>/api/public-feedback/admin/issues/&lt;issue_id&gt;/status</code> | Staff 状态流转并写公开状态历史 |
| POST | <code>/api/public-feedback/admin/issues/&lt;issue_id&gt;/priority</code> | Staff 调整优先级、置顶、人工排序 |
| POST | <code>/api/public-feedback/admin/issues/&lt;issue_id&gt;/tags</code> | Staff 整体替换问题标签 |
| POST | <code>/api/public-feedback/admin/issues/&lt;issue_id&gt;/links</code> | Staff 添加关联问题 |
| DELETE | <code>/api/public-feedback/admin/links/&lt;link_id&gt;</code> | Staff 删除关联问题 |
| POST | <code>/api/public-feedback/admin/issues/&lt;issue_id&gt;/fix-version</code> | Staff 设置预计/实际修复版本 |
| POST | <code>/api/public-feedback/admin/reopen-requests/&lt;request_id&gt;</code> | Staff 接受/拒绝“仍未修复”请求并可重新开启 |
| POST | <code>/api/public-feedback/admin/issues/&lt;issue_id&gt;/hide</code> | Staff 隐藏/恢复公开问题 |
| POST | <code>/api/public-feedback/admin/comments/&lt;comment_id&gt;/hide</code> | Staff 隐藏/恢复评论 |
| GET, POST | <code>/api/public-feedback/admin/issues/&lt;issue_id&gt;/notes</code> | Staff 内部备注列表/新增 |
| POST | <code>/api/public-feedback/admin/issues/&lt;issue_id&gt;/votes/&lt;target_user_id&gt;</code> | Staff 作废/恢复指定账号的票 |
| POST | <code>/api/report</code> | 举报玩家、消息或对局；<code>object_type</code>、<code>object_id</code>、<code>category</code>、<code>reason_text</code> |

举报证据由服务器按对象重新收集。请求体中的目标昵称和说明不能直接变成处罚依据。

## 回放

所有回放接口都要求登录。普通账号默认读取自己的回放；使用 `scope=public` 可读取最近 31 天的公共回放列表，`replay_id` 可在同一窗口内按回放编号精确搜索。公共查看与 ID 搜索不再限制为对局参与者。

| 方法 | 路径 | 用途 |
| --- | --- | --- |
| GET | <code>/api/replays</code> | 回放列表；默认当前账号，<code>scope=public</code> 为最近 31 天公共列表，<code>replay_id</code> 按编号搜索；其余参数：<code>limit</code>、<code>offset</code>、<code>mode</code>、<code>mod_source</code> |
| GET | <code>/api/replays/&lt;replay_ref&gt;</code> | 回放元数据与快照 |
| GET | <code>/api/replays/&lt;replay_ref&gt;/timeline</code> | 时间线；可使用 <code>offset</code>、<code>limit</code> 分页 |
| GET | <code>/api/replays/&lt;replay_ref&gt;/download</code> | 下载 <code>.gtnreplay</code>；执行单账号/IP 限流 |

登录用户可以按回放编号查看或下载任一已保存回放；公共列表与编号搜索限定在最近 31 天内。

## 社区模组

| 方法 | 路径 | 权限 | 用途 |
| --- | --- | --- | --- |
| GET | <code>/api/community-mods</code> | 可选账号 | 公开目录；不会向普通调用方返回上传者账号编号 |
| POST | <code>/api/community-mods/upload-url</code> | 账号、限流 | 为 <code>filename</code>、<code>size_bytes</code> 创建绑定账号和大小的短期上传地址 |
| POST | <code>/api/community-mods/register</code> | 账号、限流 | 用 <code>upload_receipt</code> 登记绑定的 <code>key</code>、<code>public_url</code>；可带 <code>replace_sha256</code> |
| DELETE | <code>/api/community-mods/&lt;sha256&gt;</code> | 账号、限流 | 仅上传者或有全局管理权的账号可删除 |
| POST | <code>/api/community-mods/validate-url</code> | 账号、限流 | 校验当前 R2 公开域名中的 <code>public_url</code> |
| POST | <code>/api/font-subsets/community</code> | 账号、限流 | 生成/读取已登记内容所需字体子集 |
| POST | <code>/api/mods/save</code> | Staff | 开发环境写入内置 Mod Spec v2；不能由普通账号或游客调用 |

远程校验只允许配置中的社区模组公开域名，并限制文件尺寸与连接时间；它不是任意 URL 代理。

## 受限工具会话

这些入口不使用普通账号权限，且不应被当作公共 API。

| 方法 | 路径 | 权限 / 用途 |
| --- | --- | --- |
| GET | <code>/api/card-exporter/me</code> | 查看卡牌导出器会话状态 |
| POST | <code>/api/card-exporter/login</code> | 独立访问密钥、失败限流 |
| POST | <code>/api/card-exporter/logout</code> | 清除导出器会话 |
| GET | <code>/api/card-exporter/cards</code> | 导出器会话；读取完整卡牌渲染资料 |
| POST | <code>/api/beta/login</code> | 内测实例访问密钥、失败限流 |
| POST | <code>/api/beta/logout</code> | 清除内测会话 |
| POST | <code>/api/hidden-features/unlock</code> | 隐藏入口访问密钥、失败限流 |
| GET | <code>/api/hidden-features/status</code> | 仅返回本会话解锁状态 |

文档与前端代码中都不应写入这些会话的明文密钥。

## Staff 与 Admin 接口

### 称号编辑器

<code>/api/title-editor/*</code> 要求登录 Staff/Admin 账号，并在写操作中校验编辑器 CSRF 令牌。

| 方法 | 路径 | 权限 |
| --- | --- | --- |
| GET | <code>/api/title-editor/workspace</code> | Staff/Admin，目录、草稿和历史 |
| POST | <code>/api/title-editor/preview</code> | Staff/Admin，解析预览，不发布 |
| POST, DELETE | <code>/api/title-editor/draft</code> | Staff/Admin，保存或放弃自己的草稿 |
| POST | <code>/api/title-editor/publish</code> | Admin，显式确认后发布 |
| POST | <code>/api/title-editor/rollback</code> | Admin，显式确认后回退 |

### 反馈处理台

以下路径全部由统一前置检查限制为 Staff/Admin。这里只记录能力，不公开处罚请求细节。

- <code>GET /api/feedback/handling/reports</code>
- <code>GET /api/feedback/handling/reports/&lt;report_id&gt;</code>
- <code>POST /api/feedback/handling/reports/&lt;report_id&gt;/resolve</code>
- <code>GET /api/feedback/handling/users</code>
- <code>GET /api/feedback/handling/users/&lt;user_id&gt;</code>
- <code>POST, PATCH /api/feedback/handling/users/&lt;user_id&gt;/ban</code>
- <code>GET /api/feedback/handling/matches</code>
- <code>GET /api/feedback/handling/moderation</code>
- <code>PATCH, DELETE /api/feedback/handling/warnings/&lt;warning_id&gt;</code>
- <code>GET, POST /api/feedback/handling/ip-bans</code>
- <code>PATCH, DELETE /api/feedback/handling/ip-bans/&lt;ip&gt;</code>

### Web 管理页

除登录与会话状态检查外，所有 <code>/api/admin/*</code> 路径都由统一前置检查限制为管理会话：

- 会话：<code>GET /api/admin/me</code>、<code>POST /api/admin/login</code>、<code>POST /api/admin/logout</code>
- 运行状态：<code>GET /api/admin/status</code>、<code>GET, POST /api/admin/drain</code>、<code>GET /api/admin/security/suspicious</code>
- 举报：<code>GET /api/admin/reports</code>、<code>GET /api/admin/reports/&lt;report_id&gt;</code>、<code>POST /api/admin/reports/&lt;report_id&gt;/resolve</code>
- 账号：<code>GET /api/admin/users</code>、<code>GET /api/admin/users/&lt;user_id&gt;</code>
- 统计：<code>GET /api/admin/draft-stats</code>、<code>GET /api/admin/opening-event-stats</code>、<code>GET /api/admin/average-round-stats</code>、<code>POST /api/admin/draft-stats/rebuild-wins</code>
- 存储：<code>GET /api/admin/storage/summary</code>、<code>POST /api/admin/storage/cleanup-old</code>、<code>POST /api/admin/storage/cleanup-orphans</code>、<code>POST /api/admin/storage/vacuum</code>
- 社区文件：<code>GET /api/admin/community-mods/storage</code>、<code>POST /api/admin/community-mods/storage/delete</code>、<code>POST /api/admin/community-mods/storage/cleanup-uploads</code>（默认试算；实际删除要求 <code>confirm=true</code>）
- 命令：<code>POST /api/admin/command</code>、<code>GET /api/admin/complete</code>
- 对局维护：<code>GET /api/admin/ls</code>、<code>POST /api/admin/kick</code>、<code>POST /api/admin/broadcast</code>、<code>GET /api/admin/game-chat</code>、<code>POST /api/admin/game-chat/send</code>、<code>POST /api/admin/room/&lt;room_id&gt;/skip</code>、<code>POST /api/admin/room/&lt;room_id&gt;/endgame</code>、<code>POST /api/admin/room/&lt;room_id&gt;/draftfill</code>、<code>POST /api/admin/room/&lt;room_id&gt;/set</code>

### 独立管理终端

<code>/api/adminconsole/*</code> 使用独立管理会话；除登录和 <code>me</code> 外均由统一前置检查保护，命令写操作还要求 <code>X-Admin-Console-CSRF</code>。

- <code>GET /api/adminconsole/me</code>
- <code>POST /api/adminconsole/login</code>
- <code>POST /api/adminconsole/logout</code>
- <code>POST /api/adminconsole/command</code>
- <code>GET /api/adminconsole/complete</code>
- <code>GET /api/adminconsole/jobs/&lt;job_id&gt;</code>
- <code>POST /api/adminconsole/jobs/&lt;job_id&gt;/cancel</code>

### 详细健康诊断

<code>GET /api/health/full</code> 仅允许：

- 应用主机直接访问回环地址，且请求没有经过带 <code>X-Forwarded-For</code> 的反向代理；
- Staff/Admin 账号会话；
- Web 管理页或独立管理终端会话。

公网监控只应使用 <code>/api/healthz</code>。详细诊断含数据库、锁和待处理流程信息，不应公开。

排查「服务器没有响应」这类客户端超时时，健康诊断里还会给出两组卡顿信息：

- <code>loop_lag</code>：最近 5 分钟事件循环延迟的 <code>samples</code>、<code>last_ms</code>、
  <code>max_ms</code>、<code>avg_ms</code>、<code>p95_ms</code>、阈值 <code>warn_ms</code>，以及最后一次
  卡顿告警 <code>last_warning</code>（含 <code>ts</code>/<code>lag_ms</code>/<code>activity</code>）。
- <code>current_activity</code>：此刻在跑什么（<code>socket:play_card</code>、
  <code>http:POST /api/story/run/action</code> 之类）、已跑多久 <code>running_ms</code>，以及最近几条慢活动
  <code>recent_slow</code>。

同一份告警也会写进 journal（<code>admin_event</code> 的 <code>suspicious</code> 类型，带
<code>activity</code> 与 <code>lag_ms</code>），所以卡顿可以事后按时间检索归因。

## 社区公告、投票与运营后台

公开读取使用 <code>Cache-Control: private, no-store</code>，不会返回运营审计、创建人账号、投票指纹或尚未结束投票的选项票数。

- <code>GET /api/community/feed</code>：匿名可读当前公告、进行中投票及最近结束的投票；登录账号额外得到自己的已选选项、是否需要临近截止提醒及投票 CSRF。
- <code>POST /api/community/read</code>：仅登录账号，带 <code>X-Community-CSRF</code>；把当前可见公告与投票标记为已读并返回新的已读集合。
- <code>POST /api/community/polls/&lt;poll_id&gt;/vote</code>：仅登录账号；请求头 <code>X-Community-CSRF</code>，JSON 仅含整数 <code>option_id</code>。同一账号对同一选项重试是幂等成功，不能改票。
- <code>GET /community-ops</code> 与 <code>GET /api/community/ops/workspace</code>：仅 Staff/Admin；工作区返回公告、投票完整结果、更新日志草稿和最近审计。
- <code>POST /api/community/ops/announcements</code>
- <code>POST /api/community/ops/announcements/&lt;announcement_id&gt;/action</code>
- <code>POST /api/community/ops/polls</code>
- <code>POST /api/community/ops/polls/&lt;poll_id&gt;/action</code>
- <code>POST /api/community/ops/changelog-drafts/&lt;draft_id&gt;/action</code>
- <code>POST /api/community/chains/&lt;chain_id&gt;/join</code>：仅登录账号，带 <code>X-Community-CSRF</code>；为当前接龙追加一条内容，同一账号重复提交相同内容返回幂等结果。
- <code>POST /api/community/ops/chains</code>：仅 Staff/Admin；创建接龙，支持 <code>title</code>、<code>description</code>、带时区的 <code>starts_at</code>/<code>ends_at</code> 与 <code>publish</code>。
- <code>POST /api/community/ops/chains/&lt;chain_id&gt;/action</code>：仅 Staff/Admin；对接龙执行发布、修改、关闭等操作。

所有运营写接口要求 <code>X-Community-Ops-CSRF</code>，并再次在服务端检查 Staff/Admin 身份和独立限流。时间字段必须是包含时区的 ISO 8601；更新日志同步只生成数据库草稿，运行时不会写仓库文件。

管理员控制台对应命令为 <code>community list</code>、<code>community announcement ...</code> 与 <code>community poll ...</code>；控制台动作和网页动作写入同一审计表。

## Socket.IO

Socket.IO 使用默认命名空间与 <code>/socket.io/</code> 传输路径。连接本身公开，但除握手和延迟检测外，事件必须匹配当前 SID 的玩家、观战或账号状态。普通账号 Cookie 不会让任意 SID 自动获得房间权限。

### 客户端发送事件

| 类别 | 事件 |
| --- | --- |
| 连接与同步 | <code>connect</code>、<code>disconnect</code>、<code>latency_ping</code>、<code>latency_report</code>、<code>request_pregame_state</code>、<code>request_game_state</code> |
| 登录与挂机 | <code>login</code>、<code>afk_activity</code>、<code>afk_check_response</code>、<code>skin_look</code> |
| 大厅与模式 | <code>set_mode</code>、<code>update_mod_settings</code>、<code>choose_mod_unlock</code>、<code>draft_reroll</code> |
| 1v1 邀请 | <code>invite</code>、<code>accept_invite</code>、<code>decline_invite</code> |
| 2v2 队伍 | <code>form_team</code>、<code>accept_team</code>、<code>decline_team</code>、<code>leave_team</code>、<code>invite_team</code>、<code>accept_team_match</code>、<code>decline_team_match</code> |
| 断线重连 | <code>reconnect_accept</code>、<code>reconnect_decline</code> |
| 聊天 | <code>chat</code>、<code>admin_chat_recall</code>、<code>story_chat_join</code>、<code>story_chat_send</code> |
| 开局流程 | <code>mod_draw_update_bans</code>、<code>mod_draw_submit</code>、<code>draft_pick</code>、<code>select_opening_event</code>、<code>confirm_opening_reveal</code>、<code>reroll_opening_event</code>、<code>submit_event_sub_choice</code> |
| 正式对局 | <code>play_card</code>、<code>response</code>、<code>ally_consent_response</code>、<code>resolve_choice</code>、<code>v2_ui_response</code>、<code>use_trigger</code>、<code>end_turn</code> |
| 无限火力 | <code>urf_replace_card</code>、<code>urf_sell_equipment</code> |
| 投降与结算 | <code>surrender</code>、<code>surrender_consent_response</code>、<code>rematch</code>、<code>return_lobby</code> |
| 观战 | <code>spectate</code>、<code>leave_spectate</code>、<code>switch_spectate_perspective</code> |
| 单人训练 | <code>solo_start</code>、<code>solo_play_card</code>、<code>solo_response</code>、<code>solo_resolve_choice</code>、<code>solo_v2_ui_response</code>、<code>solo_use_trigger</code>、<code>solo_end_turn</code>、<code>solo_set_next_draw</code>、<code>solo_undo</code>、<code>solo_redo</code>、<code>solo_pause</code> |
| 新手教程 | <code>tutorial_start</code>、<code>tutorial_bot_action</code> |
| Phelren 测试 | <code>ai_1v1_start</code>、<code>ai_1v1_rematch</code>、<code>ai_1v1_mark_decision</code> |

客户端不应依赖某个事件“看起来能发送”来判断操作合法。比如 <code>play_card</code> 仍会检查玩家存活、当前回合、卡牌实例、费用、选择阶段、目标和等待中的反制。

### 主要服务端推送

服务端推送属于 UI 内部协议，字段不承诺稳定。当前事件包括：

- 状态：<code>lobby_update</code>、<code>state_update</code>、<code>solo_state</code>、<code>draft_state</code>、<code>game_phase</code>、<code>pregame_status_update</code>、<code>mod_draw_state</code>、<code>mod_draw_skipped</code>、<code>mod_unlock_required</code>、<code>mod_unlock_updated</code>。
- 休闲花园（2048，内测）：客户端发 <code>minigame_presence</code>（进入小游戏，标"小游戏中"）、<code>minigame_leave</code>（回到大厅）；服务端回 <code>minigame_status</code>，权限不足或处于对局/观战/重连中时回 <code>server_error</code>（<code>reason=minigame_denied</code> / <code>minigame_lower_priority</code>）。这两个事件只改在线状态，不参与登录接管。
- 选择：<code>choice_request</code>、<code>response_request</code>、<code>v2_ui_request</code>、<code>ally_consent_request</code>。
- 邀请/队伍：<code>invite_received</code>、<code>invite_confirm_required</code>、<code>invite_gr_preview</code>、<code>team_invite</code>、<code>team_match_invite</code>、<code>team_match_confirm_required</code>、<code>team_formed</code>、<code>team_disbanded</code>。
- 断线/计时：<code>opponent_disconnected</code>、<code>opponent_reconnected</code>、<code>reconnect_available</code>、<code>reconnect_timeout</code>、<code>turn_timer_update</code>、<code>pregame_timer_update</code>。
- 聊天/通知：<code>chat</code>、<code>lobby_chat_history</code>、<code>dm_update</code>、<code>achievement_unlocked</code>、<code>account_warning</code>、<code>server_broadcast</code>。
- 观战/AI：<code>spectate_enter</code>、<code>spectate_leave</code>、<code>ai_1v1_status</code>、<code>ai_1v1_decision_marked</code>。
- 结果/错误：<code>login_ok</code>、<code>login_fail</code>、<code>action_rejected</code>、<code>server_error</code>、<code>kicked</code>、<code>account_session_replaced</code>。

## 安全维护清单

新增接口时至少确认：

1. 默认要求账号、Staff/Admin 或已建立的玩家 SID；只有页面启动必需的只读资料才匿名开放。
2. 写接口不接受客户端指定“代表哪个账号”；从服务端会话取当前用户。
3. 房间操作重新检查 SID、房间、玩家索引、阶段和动作序列。
4. URL 下载、导出、搜索、聊天、登录和高成本生成接口必须限流，并设置尺寸/时间上限。
5. 管理接口不只依赖前端隐藏；必须有服务端前置检查。高风险管理写操作还应有 CSRF 与显式确认。
6. 错误响应不回传密码、哈希、数据库路径、堆栈或不必要的内部标识。
7. 新增或删除 HTTP 路由、Socket 事件时同步更新本文。

## 待确认的接口建议

以下均未实现，添加前需要确认：

- <code>GET /api/meta</code>：只返回公开版本、支持语言、内容版本和能力开关，减少前端从多个接口拼装。
- <code>GET /api/account/export</code>：登录账号下载自己的可携带数据，不包含管理记录、他人消息或内部风控字段。
- <code>GET /api/account/sessions</code> 与 <code>POST /api/account/sessions/revoke</code>：查看并注销自己的其他登录设备。
- 开发环境专用的 OpenAPI/路由清单：仅本机或 Staff 可见，用于自动检查文档，不在正式公网开放。

若以后提供真正的第三方 API，建议单独使用 <code>/api/v1/</code>、独立令牌、权限范围、审计日志和版本兼容策略，不要直接承诺当前游戏内部接口。
