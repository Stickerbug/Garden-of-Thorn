# S2｜首个严格 TypeScript 经典脚本：维护公告

## 范围和契约

- 对照相邻只读仓库的官方提交 `0e233ac09f5f1802488981a897b0900b59b7fc7d` 和[原公告脚本](<../../../GTN-audit-source/static/js/maintenance-banner.js>)。只迁移[这一支脚本](<../../web/src/maintenance-banner.ts>)，生成并保留[现有静态产物](<../../static/js/maintenance-banner.js>)。没有改变[首页 script](<../../templates/index.html#L1554>)、[故事页 defer script](<../../templates/story.html#L811>)、[原 CSS](<../../static/css/maintenance-banner.css>)、版本查询参数、[socket 调用](<../../static/js/game.js#L18698-L18699>)、服务端或其他资产。运行端不需要 TypeScript、pnpm、模块加载器、polyfill 或额外请求；原有根目录运行命令不变。
- 保留 `window.GtnMaintenanceBanner.show/hide/poll`、首读、15 秒轮询、same-origin / no-store 以及 JSON、非 2xx 和失败分支。入口从 `unknown` 做结构窄化；仍用旧的真值和 `String` / `Number` 转换，不把正常载荷或旧可接受的转换值强制成新 schema。不会修改 Socket.IO 订阅、屏蔽陈旧序列或改变请求完成顺序。
- 同序列可见时只更新到期值和时钟，不替换公告、不重新测高、不重启间隔。新序列按旧顺序更新 DOM、测高、tick、停旧间隔、设 1 秒间隔；保留新序列首次就过期时先隐藏、仍留下空转计时器的旧行为，以及缺失/不可转换到期值不刷新时钟的旧行为。窗口 resize 仍即时测量，CSS 底部浮层仍按公告高度让位。DOM 改成一个可空的节点组，避免对空值加非空断言。

## 本地构建和核验

在仓库根目录，使用已安装 Node 24.21.0、pnpm 11.28.5，并让 Node 在 PATH 中。只用已缓存依赖：

```bash
(cd web && pnpm install --offline --frozen-lockfile --ignore-scripts)
(cd web && pnpm run check)             # 重新编译并逐字节核对工作区产物，不改静态文件
node --expose-internals tests/compat/web-build/check-es5.cjs
```

- [包清单](<../../web/package.json>)只有开发依赖 TypeScript 5.9.3（Microsoft，Apache-2.0），[pnpm 锁](<../../web/pnpm-lock.yaml>)有精确版本和 SHA-512 完整性，无运行或传递依赖。[编译配置](<../../web/tsconfig.json>)：`strict: true`、`noEmitOnError: true`、`target: ES5`、`module: none`、UTF-8/LF。`alwaysStrict: false` 仅不增加全局指令；源 IIFE 内的 `'use strict'` 仍在，严格类型检查未放宽。无生成器或转译辅助代码进入浏览器。
- `pnpm run build` 只往忽略的 `web/dist` 输出；改源码后才在 Web 包内运行 `pnpm run update:static`，重编译并显式复制到[旧 URL 对应文件](<../../static/js/maintenance-banner.js>)。应一起评审源码和产物。校验在旧产物上按预期失败（`Static artifact differs from the TypeScript build`），更新及再次独立编译校验成功。产物应以 LF 检出，不能人为改换行来通过字节门禁。
- 实跑环境默认旧缓存目录触发 `ERR_PNPM_NO_OFFLINE_META`：pnpm 请求 v12 布局，但本机已有的是 v11。未联网、未关闭校验：只把同一已有 registry metadata 和 metadata-full 文件按新路径复制进项目忽略的私有缓存，源文件/内容未变。在本机 Bash 可复现：

```bash
runtime=/c/Users/HUAYUSHITING/.dsh/dsh-runtimes/dsh-primary-runtime/dependencies
export PATH="$runtime/node/bin:$PATH"
cd web
for kind in metadata metadata-full; do
    target=".cache/pnpm/v12/$kind/https%3A+registry.npmjs.org"
    mkdir -p "$target"
    cp "/c/Users/HUAYUSHITING/AppData/Local/pnpm-cache/v11/$kind/registry.npmjs.org/typescript.jsonl" "$target/"
done
node "$runtime/pnpm/bin/pnpm.mjs" install --offline --frozen-lockfile --ignore-scripts --cache-dir=.cache/pnpm
node "$runtime/pnpm/bin/pnpm.mjs" run check
```

  pnpm 输出 `Lockfile passes supply-chain policies`，复用缓存 1、下载 0；另从同一缓存空目录 `install --offline --lockfile-only` 重建，提交版锁与 pnpm 原生输出逐字节一致。若本机缺失缓存或校验失败，不改策略、不忽略失败，也不在本任务联网补取。

## 行为和显示证据

在根目录使用现有 Python 3.12.0、Playwright 1.65.2、Pillow 13.0.0、Jinja2 3.1.6 和本机独立无头 Edge 158.0.4370.45：

```bash
python -B tests/compat/web-build/probe.py --aa --run banner-aa
python -B tests/compat/web-build/probe.py --run banner-ab
```

[运行器](<../../tests/compat/web-build/probe.py>)把冻结脚本和候选脚本分别作为经典阻塞及 defer 脚本加载到独立真实 DOM，验证两份应用模板原标签、实际 CSS 字节及公开全局接口，但不启动整个游戏。脚本和 CSS 都用本地文件路由合成响应；[探针](<../../tests/compat/web-build/browser-fixture.js>)记录轮询 URL/选项、启动顺序、模拟定时器事件和真实 DOM，人工完成合成轮询和公开 `show` 调用。未放开真实网络：所有请求只由精确路由表从磁盘响应或阻断，禁 WebSocket/Service Worker，loopback 拒绝代理不转发且检测拒绝 canary。没有游戏服务、生产凭据或真实 Socket.IO。

- 固定断言及对照包含首读和 15 秒周期、1 秒倒计时取整、同序列到期延长不换文案、不重启计时器/测高、从 1120×720 缩到 360×680 换行与浮层平移、ARIA、非 2xx/网络/JSON/空值保持及乱序完成、到期隐藏、旧值转换、显式隐藏、节点断开重建、无公告。截图等待真实 CSS 滑入动画结束，未关闭动画或容差比较。
- 冻结 [A/A 报告](<../../tests/compat/web-build/.runs/banner-aa/report.json>)和候选 [A/B 报告](<../../tests/compat/web-build/.runs/banner-ab/report.json>)均退出 0：每轮两个入口各 **19/19** 状态与 **8/8** RGB 画面对完全相同，即每轮 **38 状态、16 截图对**；重跑用不同的 `--run` 目录名。DOM、几何、布局测量次数和定时/请求事件均纳入状态比较。
- [ES5 语法核验](<../../tests/compat/web-build/check-es5.cjs>)用上述 Node 随附的 Acorn 8.18.0（Node 内部模块，仅本地兼容性检查使用）以 ECMAScript 5 的 classic script 语法解析原件和候选；两端均只有一个内含严格指令的 IIFE。它不是旧设备实测：老浏览器仍需原本用到的 DOM、CSS、fetch/Promise 能力；未测整站、真实服务/Socket.IO、最老浏览器或低端实机。
- 产物不是 oracle 的逐字节复刻：编译器排版、节点组和载荷窄化改变输出；原 **4,779 B**（SHA-256 `e58ee1d80ffb297a91e68c08d02f95e30aa37d1c25a2a6928da5f56308f6f1f8`），候选 **5,051 B**（+272 B；SHA-256 `659e439c592e88e3d8de67f3c7b24aab9170c30569c76444fb73306d6d66c0fc`）。未测延迟、不宣称性能收益。

回退：如字节构建、行为或旧端门禁失败，本地维护者可撤回此单独切片并恢复[冻结 JS](<../../../GTN-audit-source/static/js/maintenance-banner.js>)到同一 URL；无需改 CSS、模板、API 或回迁数据。未进行上线或部署。
