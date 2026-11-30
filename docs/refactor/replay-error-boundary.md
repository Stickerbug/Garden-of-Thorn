# 回放列表／时间线：意外失败的公共响应边界

## 范围与兼容合同

- task-24，本地候选 `refactor/next`；固定只读 oracle 为官方 main `0e233ac09f5f1802488981a897b0900b59b7fc7d`。只改 [列表原有 catch](<../../app.py#L26652-L26654>) 和 [时间线原有 catch](<../../app.py#L26739-L26741>) 的公开正文。原先返回捕获异常的字符串；现在仍为 HTTP 500 和 JSON `{"success":false,"error":"请稍后重试"}`，不增加字段或配置开关。原有两类管理事件保持不变，本切片没有新增任何日志字段、正文或敏感记录。
- 旧玩家端 [authRequest](<../../static/js/game.js#L23869-L23885>) 将 `data.error` 用作错误消息；[列表与搜索](<../../static/js/game.js#L23261-L23327>) 和 [播放器](<../../static/js/game.js#L23546-L23564>) 已显示「回放加载失败」前缀。后台 [api](<../../static/js/admin.js#L107-L124>) 同样传递 `data.error`，[后台列表](<../../static/js/admin.js#L1620-L1636>) 与 [播放器](<../../static/js/admin.js#L2037-L2083>) 也有各自的失败提示。使用「请稍后重试」作为短补充，不重复前缀，不修改客户端。
- 保持 401「unauthorized」、路径 ID 校验的 400「回放 ID 格式无效」、查无记录或编号前缀不符的 404「回放不存在」。登录／管理上下文、个人列表过滤、公开检索范围及保留期、分页、R/P 编号、完整或分页时间线、详情和下载原样；不动 SQL、授权、请求解析规则或回放数据。原先进入两个 catch 的条件和状态码不变，不将解析报错新归类为 400。DB 初始化失败的 503、时间线查找阶段（在该 catch 外）以及其他 API 均不在此补丁内。

## 隔离验收

运行 [回放 HTTP 对照](<../../tests/compat/replay-errors/compare.py>)，沿用 [宿主隔离护栏](<../../tests/compat/host/compare.py#L30-L84>)。oracle 和候选分别在新的临时子进程中用不同的合成 SQLite 和 blob 目录，以正常用户登录和 Flask test client 走实际请求钩子、路由、查询与下载打包。不启动 HTTP 服务器，不继承服务配置；护栏限制外连和临时目录外的写入。

从候选根目录运行（本地隔离 Python 3.12.0）：

~~~bash
../GTN-architecture-audit/scratch/runtime/Scripts/python.exe -B tests/compat/replay-errors/compare.py --legal-only
../GTN-architecture-audit/scratch/runtime/Scripts/python.exe -B tests/compat/replay-errors/compare.py
~~~

- 两条命令均退出 0。改动前、改动后的候选都与 oracle 的 24 例状态码、正文 SHA-256 及标头一致。只归一化随机 CSP nonce、滚动会话签发时间／签名和 HTTP 时间戳。覆盖访客 401、普通误填编号 400、无记录／前缀不符 404，个人／公开列表翻页和按编号搜索、公开 31 天边界两侧的样本、详情、完整／分页时间线、下载内容与附件名／私有缓存／校验头。
- 候选的两个故障用例重用已通过的合法请求，在测试进程中分别把内层列表／时间线依赖换成抛出同一人工标记的 `RuntimeError`；两例均通过：返回固定 500 JSON，正文和标头均不含标记。oracle 仅执行正常合同用例。不使用专门构造的异常输入、漏洞复现材料或真实故障数据。

## 拒绝／待决门禁

不做漏洞复现、攻击探测、生产登录／压测／部署，不接触真实玩家数据、不写旧树。回放/观战的合法可见字段和分享政策仍由维护者决定；管理端实浏览器、最老浏览器／低端真机、脱敏历史样本和部署代理未验证。本地结果不代替这些门禁，也不宣称通用异常脱敏（包含原有管理日志和 DB 初始化错误）。若合法合同有差异，停止合入并由维护者复核这两个 catch；沿用旧宿主与数据，不用重新公开异常文本作为回退。
