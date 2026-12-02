# 故事 Worker 源码单包试验

第 49 批验证了把七份 Python 源码放进同代包的离线原型，项目后来未采用。故事模式继续用经典 Worker 启动 Pyodide 并顺序加载七份源码。独立浏览器门禁覆盖 Worker、checkpoint 和恢复。 [经典 Worker](../../static/story-engine/engine-worker.js) · [真实 Worker 门禁](story-worker.md)

- 冻结对照 `0e233ac09f5f1802488981a897b0900b59b7fc7d` 上，离线 A/A/B 得到相同的合法动作状态、事件顺序和摘要。19 种交付失配在解释器启动前被拒绝。另验证了写入失败后销毁试件 Worker，空 Worker 能从原路径恢复。
- 七份源码合计 1,010,777 B，单包为 1,011,657 B。离线 gzip 估算从 219,374 B 降到 218,129 B，减少 0.57%。离线试件把七次源码请求合成一次，真实网络延迟和浏览器兼容性当时未测。
- 试验依赖模板和静态文件与冻结树逐字节相等。模板后来发生变化，本地门禁已移除该试件。 [第 49 批完整记录](https://github.com/Stickerbug/Garden-of-Thorn/blob/a3d43a46964d185fe1c6ecc895e993ec5d052d01/docs/refactor/story-source-pack.md) · [历史试件](https://github.com/Stickerbug/Garden-of-Thorn/tree/a3d43a46964d185fe1c6ecc895e993ec5d052d01/tests/compat/story-source-pack)
