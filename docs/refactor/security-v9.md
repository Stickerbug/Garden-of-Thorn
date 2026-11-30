# V9｜共享聊天举报摘要只按文本渲染

## 范围与保持项

- 独立本地安全切片，基线为官方 main `0e233ac09f5f1802488981a897b0900b59b7fc7d`，工作分支为 `refactor/next`。对应[审计 07 的 V9](<../../../GTN-architecture-audit/07-安全复核与修复边界.md#L24>)。未修改只读镜像。
- [共享举报弹窗](<../../static/js/shared-chat-actions.js#L225-L294>)先组装原有结构，再把消息的 `(entry.text || '').slice(0, 60)` 写入原有的 `<strong>` 节点的 `textContent`，随后挂到页面。摘要不进入 HTML 解析；保留原有的空值回退和 JavaScript 字符串截取规则。标签仍由原调用方提供，服务端错误仍通过原有文本路径显示。
- 不改外层 DOM 和类、CSS、类别及顺序、说明框的 300 上限、焦点与关闭操作、提交/失败重试逻辑或 `POST /api/report` 合同。不改[故事模式的 DOM 举报按钮](<../../static/js/story.js#L5244-L5251>)或[两款小游戏的点击委托](<../../static/js/minigame-chat.js#L426-L456>)。不改撤回、权限、规则、数据和配置。

## 本地行为验证

[离线浏览器测试](<../../tests/compat/security/test_shared_chat_report.py>)渲染仓库中的[故事模板](<../../templates/story.html#L795-L810>)、[2048 模板](<../../templates/minigame_2048.html#L157-L192>)和[合成大花花模板](<../../templates/minigame_suika.html#L85-L97>)并加载原页面脚本。浏览器拦截 HTTP 与 WebSocket：只由本地模板、资产与合成响应满足请求，替代 Socket 传输播送一条正常 `lobby_chat_history`；未启应用服务或读库。测试从各页聊天行打开真实共享弹窗，不直接调用弹窗函数。

| 入口 | 用例 |
| --- | --- |
| 故事模式 | 键盘 Enter 打开后焦点不转移；选择框到说明框的 Tab 顺序、键盘取消；长摘要截到 60 |
| 2048 | 鼠标打开；短摘要完整，委托选中正确的消息 |
| 合成大花花（Suika） | 390×844 触屏模拟下点击打开；长摘要截到 60 |

三路都检查原节点层次和类、关键 CSS、标题和可访问标签、类别/默认值、原有 `<strong>` 内仅有一个符合预期的文本节点、取消和背景关闭不发请求，以及提交请求体、接口报错后可重试、成功关闭。样本只使用中文、普通标点和带比较符号的算式；不含攻击载荷。旧版和候选均通过是正常文本兼容性的证据，不是对旧版或生产安全性的验证。

从工作区 `GTN-next` 执行（Windows Bash）：

~~~bash
python -X utf8 -B tests/compat/security/test_shared_chat_report.py
git diff --check -- static/js/shared-chat-actions.js
~~~

- 全局 Python 3.12.0（Playwright 1.65.2、Jinja2 3.1.6），使用已安装的无头 Chromium 159.0.8154.6。相同浏览器命令：源码修改前 3/3 通过（2.928 秒），修改后 3/3 通过（3.408 秒），退出码均为 0。限定源码路径的 `git diff --check` 退出码 0。
- 隔离 audit venv 的 Python 3.12.0 未安装 Playwright，直接运行测试时跳过浏览器用例（0 个执行，退出码 5）；因此浏览器使用独立全局解释器，未安装或下载依赖。
- 未运行旧端实机、其他浏览器或生产 CSP/真实传输、后端鉴权与持久化；未运行全仓测试或性能采样。未复现漏洞，未接入外网、生产或真实账号/数据。
- 若后续实机发现合法输入回归，由维护者调整文本节点实现并重跑三路合同；如需临时停用受影响入口，须另行审批，不以恢复 HTML 插值作为回退方式。
