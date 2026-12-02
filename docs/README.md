# GTN 开发文档

- [API 与权限](API.md)记录 HTTP、Socket.IO、会话和安全边界。
- [卡牌描述规范](卡牌描述规范.md)和[模组数据步骤](引擎原子与数据步骤清单.md)涵盖卡面文案与卡牌效果。[卡图规范](卡图尺寸规范.md)涵盖绘制和导出。
- [部署流程](部署-更新流程.md)供维护者查阅。[重构执行计划](refactor/plan.md)记录阶段进度和验证入口。
- [历史更新日志](OLD_CHANGELOGS.txt)收录旧版本的更新内容。

原子参数表与原子清单按需读取。

```bash
python tools/atom_parameter_table.py --stdout
python tools/atom_full_inventory.py --stdout
```

接口文档面向 GTN 本体与开发组工具。调整接口时同步更新文档与鉴权说明。
