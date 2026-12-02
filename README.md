# 荆棘花园 · Garden of Thorn

荆棘花园是一款浏览器回合制卡牌游戏。选牌组成自己的牌组，用能量和魔力打出攻击、技能与装备，也可以留下一张反制牌，等对手出招再反击。

**[在线开玩](https://gtn.stickerbug.top/)** · [游戏反馈](https://gtn.stickerbug.top/feedback-center/bug) · [模组编辑器](https://github.com/Stickerbug/gtnmod-editor) · [开发文档](docs/README.md)

## 游玩

- **多人对战** · 和好友约一场娱乐 1v1，或组队打 2v2。两种模式都有天梯，也可以观战或登录查看回放。
- **训练场** · 用与多人 1v1 共用的规则测试组合。双方牌组都能自定义，支持撤销、重做和调整抽牌顺序。
- **故事模式** · 登录后踏上标准旅程或挑战 Boss Rush。沿地图战斗，升级牌组，收集赐福，旅程进度会自动保存。
- **休闲花园** · 在对局间隙玩一局合成大花花，或到 Craft Eternal 做点新东西。

## 本地启动

推荐使用 Python 3.12。克隆仓库、安装依赖，并指定一个本地 SQLite 文件。

```bash
git clone https://github.com/Stickerbug/Garden-of-Thorn.git
cd Garden-of-Thorn
python3.12 -m venv .venv
.venv/bin/python -m pip install -r requirements.txt
GTN_DB_PATH=./gtn-dev.sqlite3 .venv/bin/python app.py
```

Windows PowerShell 在仓库目录中运行以下命令。

```powershell
py -3.12 -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements.txt
$env:GTN_DB_PATH = './gtn-dev.sqlite3'
.\.venv\Scripts\python.exe app.py
```

启动后打开 [http://127.0.0.1:5000](http://127.0.0.1:5000)。应用使用 Flask 和 Socket.IO，官方 `.gtnmod` 内容包位于 `mods/`。

## 一起建设花园

欢迎试玩、设计卡牌、翻译文本、提供美术素材或提交 Pull Request。也欢迎来 QQ 群 **1101610320** 聊聊你的牌组和点子。

- **制作模组** · [卡牌描述规范](docs/卡牌描述规范.md) · [效果数据步骤](docs/引擎原子与数据步骤清单.md)
- **参与开发** · [项目约定](AGENTS.md) · [开发文档](docs/README.md)

## 制作人员

- **开发** · Stickerbug
- **设计** · Eric、NetherDog、Stickerbug、champion、huanxiang0273、901__randoom、AArcC
- **美术** · NetherDog、CommonGoldIngot

## 许可

© 2026 Stickerbug 与 Garden of Thorn 贡献者，保留所有权利。[项目许可](LICENSE) · [第三方声明](third_party/NOTICES.md)
