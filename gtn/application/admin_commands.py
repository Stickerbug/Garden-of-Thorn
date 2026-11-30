"""Pure admin-console command catalogue, help rendering, and syntax."""

import difflib
import shlex


ADMIN_COMMAND_TREE = {
    'help': {
        'summary': '显示命令帮助',
        'usage': 'help [一级命令] [二级命令]',
        'children': {},
    },
    'player': {
        'summary': '在线玩家与连接',
        'usage': 'player <list|get|kick|afkcheck> ...',
        'children': {
            'list': {'summary': '列出在线玩家', 'usage': 'player list'},
            'get': {'summary': '查看在线玩家或注册账号详情', 'usage': 'player get <sid|昵称|ID|注册顺序|用户名>'},
            'kick': {'summary': '踢出在线玩家', 'usage': 'player kick <sid|昵称>'},
            'afkcheck': {'summary': '向在线玩家发送挂机检测', 'usage': 'player afkcheck <sid|昵称|all> [confirm] [原因]'},
        },
    },
    'account': {
        'summary': '账号与持久数据',
        'usage': 'account <list|get|username|password|achievement|dew|rating|rank|rankmod|reputation|identity|title|ban|unban> ...',
        'children': {
            'list': {'summary': '搜索注册账号', 'usage': 'account list [搜索] [数量]'},
            'get': {'summary': '查看注册账号详情', 'usage': 'account get <ID|注册顺序|用户名>'},
            'username': {'summary': '修改账号用户名', 'usage': 'account username <ID|注册顺序|用户名> <新用户名>'},
            'password': {'summary': '修改账号密码并退出所有设备', 'usage': 'account password <ID|注册顺序|用户名> <新密码>'},
            'achievement': {
                'summary': '查看或发放成就',
                'usage': 'account achievement <list|grant> ...',
                'children': {
                    'list': {'summary': '查看账号成就', 'usage': 'account achievement list <账号>'},
                    'grant': {'summary': '向账号发放成就', 'usage': 'account achievement grant <账号> <成就ID>'},
                },
            },
            'dew': {
                'summary': '管理荆露与金露',
                'usage': 'account dew <get|getgolden|add|addgolden|addpaid|spend|tx|txgolden> ...',
                'children': {
                    'get': {'summary': '查看荆露余额', 'usage': 'account dew get <账号>'},
                    'getgolden': {'summary': '查看金露余额', 'usage': 'account dew getgolden <账号>'},
                    'add': {'summary': '增减普通荆露', 'usage': 'account dew add <账号> <数量> [原因]'},
                    'addgolden': {'summary': '调整金露（正数发放、负数扣除）', 'usage': 'account dew addgolden <账号> <数量> [原因]'},
                    'addpaid': {'summary': '调整金露（addgolden 的旧别名）', 'usage': 'account dew addpaid <账号> <数量> [原因]', 'hidden': True},
                    'spend': {'summary': '扣除荆露', 'usage': 'account dew spend <账号> <数量> [原因]'},
                    'tx': {'summary': '查看最近荆露流水', 'usage': 'account dew tx <账号>'},
                    'txgolden': {'summary': '查看最近金露流水', 'usage': 'account dew txgolden <账号>'},
                },
            },
            'xp': {
                'summary': '管理通行证经验（对局/爬塔/签到/通用）',
                'usage': 'account xp <get|add|spend|tx|getmatch|getstory|getcheckin|addmatch|addstory|addcheckin|txmatch|txstory|txcheckin> ...',
                'children': {
                    'get': {'summary': '查看通行证经验与分来源合计', 'usage': 'account xp get <账号>'},
                    'add': {'summary': '增减通行证经验（正数发放、负数扣除）', 'usage': 'account xp add <账号> <数量> [原因]'},
                    'spend': {'summary': '扣除通行证经验', 'usage': 'account xp spend <账号> <数量> [原因]'},
                    'tx': {'summary': '查看最近经验流水', 'usage': 'account xp tx <账号>'},
                    'getmatch': {'summary': '查看对局经验', 'usage': 'account xp getmatch <账号>'},
                    'getstory': {'summary': '查看爬塔经验', 'usage': 'account xp getstory <账号>'},
                    'getcheckin': {'summary': '查看签到经验', 'usage': 'account xp getcheckin <账号>'},
                    'addmatch': {'summary': '调整对局经验', 'usage': 'account xp addmatch <账号> <数量> [原因]'},
                    'addstory': {'summary': '调整爬塔经验', 'usage': 'account xp addstory <账号> <数量> [原因]'},
                    'addcheckin': {'summary': '调整签到经验', 'usage': 'account xp addcheckin <账号> <数量> [原因]'},
                    'txmatch': {'summary': '查看对局经验流水', 'usage': 'account xp txmatch <账号>'},
                    'txstory': {'summary': '查看爬塔经验流水', 'usage': 'account xp txstory <账号>'},
                    'txcheckin': {'summary': '查看签到经验流水', 'usage': 'account xp txcheckin <账号>'},
                },
            },
            'rating': {
                'summary': '管理花阶分',
                'usage': 'account rating <info|set|add|snapshot> ...',
                'children': {
                    'info': {'summary': '查看账号花阶分', 'usage': 'account rating info <账号>'},
                    'set': {'summary': '设置花阶分', 'usage': 'account rating set <账号> <season|total|both> <数值> [原因]'},
                    'add': {'summary': '增减花阶分', 'usage': 'account rating add <账号> <season|total|both> <数值> [原因]'},
                    'snapshot': {'summary': '写入今日分数快照', 'usage': 'account rating snapshot <账号>'},
                },
            },
            'reputation': {
                'summary': '管理信誉分',
                'usage': 'account reputation <info|ledger|add|set|recover> ...',
                'children': {
                    'info': {'summary': '查看账号信誉与关联组', 'usage': 'account reputation info <账号>'},
                    'ledger': {'summary': '查看信誉流水', 'usage': 'account reputation ledger <账号> [数量]'},
                    'add': {'summary': '增减信誉分', 'usage': 'account reputation add <账号> <±数值> [原因]'},
                    'set': {'summary': '设置信誉分', 'usage': 'account reputation set <账号> <0-100> [原因]'},
                    'recover': {'summary': '手动执行每日信誉恢复', 'usage': 'account reputation recover <账号|all> <preview|confirm>'},
                },
            },
            'identity': {
                'summary': '管理账号身份',
                'usage': 'account identity <list|get|set|clear> ...',
                'children': {
                    'list': {'summary': '列出特殊身份', 'usage': 'account identity list [搜索]'},
                    'get': {'summary': '查看账号身份', 'usage': 'account identity get <账号>'},
                    'set': {'summary': '设置账号身份', 'usage': 'account identity set <账号> <身份>'},
                    'clear': {'summary': '清除特殊身份', 'usage': 'account identity clear <账号>'},
                },
            },
            'title': {
                'summary': '管理玩家拥有的称号',
                'usage': 'account title <list|grant|remove|equip|namecolor|catalog|preview> ...',
                'children': {
                    'list': {'summary': '列出玩家拥有及佩戴的称号', 'usage': 'account title list <账号>'},
                    'grant': {
                        'summary': '给予称号',
                        'usage': 'account title grant <账号> <称号名称> <颜色或样式语法> [id=称号ID] [count=数量] [equip=true]',
                    },
                    'remove': {'summary': '删除玩家拥有的称号', 'usage': 'account title remove <账号> <称号ID|名称> [数量|all]'},
                    'equip': {'summary': '设置佩戴称号及顺序', 'usage': 'account title equip <账号> <称号ID1,称号ID2,称号ID3|none>'},
                    'namecolor': {'summary': '设置昵称使用的称号颜色段', 'usage': 'account title namecolor <账号> <称号ID> <样式段ID|none>'},
                    'catalog': {
                        'summary': '管理称号目录与富文本样式',
                        'usage': 'account title catalog <list|style> ...',
                        'children': {
                            'list': {'summary': '列出称号目录', 'usage': 'account title catalog list [搜索]'},
                            'style': {'summary': '修改称号富文本样式', 'usage': 'account title catalog style <称号ID|名称> <样式语法>'},
                        },
                    },
                    'preview': {'summary': '检查称号样式语法', 'usage': 'account title preview <样式语法>'},
                },
            },
            'ban': {'summary': '封禁账号并踢下线', 'usage': 'account ban <账号> [时长] [原因]'},
            'unban': {'summary': '解除账号封禁', 'usage': 'account unban <账号>'},
            'restore': {'summary': '恢复已注销账号（数据保留，原密码可登录）', 'usage': 'account restore <账号>'},
            'rank': {
                'summary': '段位系统（玩家可见的进度）',
                'usage': 'account rank <info|set|streak|reset|list|find|history|settle|next>',
                'children': {
                    'info': {'summary': '查看账号段位与特殊修正', 'usage': 'account rank info <ID|注册顺序|用户名>'},
                    'set': {'summary': '直接设置段位与段位分', 'usage': 'account rank set <ID|注册顺序|用户名> <段位序号1-44> [段位分]'},
                    'streak': {'summary': '查看或设置账号连胜次数', 'usage': 'account rank streak <ID|注册顺序|用户名> [连胜次数0-99]'},
                    'reset': {'summary': '重置账号段位到初始（Common Basic 0分）', 'usage': 'account rank reset <ID|注册顺序|用户名>'},
                    'list': {'summary': '段位排行榜前N', 'usage': 'account rank list [数量]'},
                    'find': {'summary': '按昵称/用户名模糊搜索段位', 'usage': 'account rank find <关键词>'},
                    'history': {'summary': '查看账号月度结算历史', 'usage': 'account rank history <ID|注册顺序|用户名> [数量]'},
                    'settle': {'summary': '手动触发段位月度结算（幂等）', 'usage': 'account rank settle [月份YYYY-MM]'},
                    'next': {'summary': '查看下次月度结算时间与上次结算月份', 'usage': 'account rank next'},
                    'recalc': {'summary': '段位分重算：花阶分新口径(−800)×4、每小段+10成本，叠加上线以来的段位净变化', 'usage': 'account rank recalc preview [since=YYYY-MM-DD] [权重0-1] | account rank recalc confirm [since] [权重]'},
                },
            },
            'rankmod': {
                'summary': '段位特殊修正（胜加负减公式里的附加项，全局与玩家可叠加）',
                'usage': 'account rankmod <global|player|view> ...',
                'children': {
                    'global': {'summary': '设置全局特殊修正', 'usage': 'account rankmod global <数值|clear>'},
                    'player': {'summary': '设置玩家特殊修正', 'usage': 'account rankmod player <账号> <数值|clear>'},
                    'view': {'summary': '查看全局/玩家特殊修正', 'usage': 'account rankmod view [账号]'},
                },
            },
        },
    },
    'story': {
        'summary': '查询、修改与修复故事模式存档',
        'usage': 'story <run|resource|card|relic|talent|book|jump|save|progress|discovery|content|audit|coop> ...',
        'children': {
            'run': {
                'summary': '管理单人旅程',
                'usage': 'story run <list|get|actions|create|validate|repair|recover|abandon> ...',
                'children': {
                    'list': {'summary': '列出旅程', 'usage': 'story run list <账号> [all]'},
                    'get': {'summary': '查看旅程摘要或完整状态', 'usage': 'story run get <账号> [run=旅程ID] [full]'},
                    'actions': {'summary': '查看旅程操作记录', 'usage': 'story run actions <账号> [数量] [run=旅程ID]'},
                    'create': {'summary': '创建新旅程', 'usage': 'story run create <账号> [character=角色] [seed=种子] <preview|confirm=令牌>'},
                    'validate': {'summary': '校验存档结构', 'usage': 'story run validate <账号> [run=旅程ID]'},
                    'repair': {'summary': '安全修复可确定的结构问题', 'usage': 'story run repair <账号> [run=旅程ID] <preview|confirm=令牌>'},
                    'recover': {'summary': '恢复节点或本层检查点', 'usage': 'story run recover <账号> <latest|floor> <preview|confirm=令牌>'},
                    'abandon': {'summary': '放弃生效旅程', 'usage': 'story run abandon <账号> <preview|confirm=令牌>'},
                },
            },
            'resource': {
                'summary': '查看或修改H、E、M与金币',
                'usage': 'story resource <get|set|add> ...',
                'children': {
                    'get': {'summary': '查看资源', 'usage': 'story resource get <账号>'},
                    'set': {'summary': '设置资源', 'usage': 'story resource set <账号> <资源> <数值> <preview|confirm=令牌>'},
                    'add': {'summary': '增减资源', 'usage': 'story resource add <账号> <资源> <数值> <preview|confirm=令牌>'},
                },
            },
            'card': {
                'summary': '管理永久牌组',
                'usage': 'story card <list|add|remove|upgrade|replace> ...',
                'children': {
                    'list': {'summary': '列出牌组', 'usage': 'story card list <账号>'},
                    'add': {'summary': '加入卡牌', 'usage': 'story card add <账号> <卡牌ID> [count=N] [upgraded=true] <preview|confirm=令牌>'},
                    'remove': {'summary': '按实例或卡牌ID删除', 'usage': 'story card remove <账号> <实例ID|卡牌ID> [count=N|all] <preview|confirm=令牌>'},
                    'upgrade': {'summary': '升级卡牌', 'usage': 'story card upgrade <账号> <实例ID|卡牌ID> [count=N|all] <preview|confirm=令牌>'},
                    'replace': {'summary': '替换卡牌实例', 'usage': 'story card replace <账号> <实例ID> <新卡牌ID> [upgraded=true] <preview|confirm=令牌>'},
                },
            },
            'relic': {
                'summary': '管理天赋与遗物',
                'usage': 'story relic <list|add|remove> ...',
                'children': {
                    'list': {'summary': '列出天赋与遗物', 'usage': 'story relic list <账号>'},
                    'add': {'summary': '加入天赋或遗物', 'usage': 'story relic add <账号> <ID> [count=N] <preview|confirm=令牌>'},
                    'remove': {'summary': '删除天赋或遗物', 'usage': 'story relic remove <账号> <ID> [count=N] <preview|confirm=令牌>'},
                },
            },
            'talent': {
                'summary': '天赋命令（relic 的别名）',
                'usage': 'story talent <list|add|remove> ...',
                'children': {
                    'list': {'summary': '列出天赋', 'usage': 'story talent list <账号>'},
                    'add': {'summary': '加入天赋', 'usage': 'story talent add <账号> <ID> [count=N] <preview|confirm=令牌>'},
                    'remove': {'summary': '删除天赋', 'usage': 'story talent remove <账号> <ID> [count=N] <preview|confirm=令牌>'},
                },
            },
            'book': {
                'summary': '管理附魔书',
                'usage': 'story book <list|add|remove> ...',
                'children': {
                    'list': {'summary': '列出附魔书', 'usage': 'story book list <账号>'},
                    'add': {'summary': '加入附魔书', 'usage': 'story book add <账号> <附魔书ID> [count=N] <preview|confirm=令牌>'},
                    'remove': {'summary': '删除附魔书', 'usage': 'story book remove <账号> <附魔书ID|实例ID> [count=N] <preview|confirm=令牌>'},
                },
            },
            'jump': {
                'summary': '直接跳转阶段、层或房间',
                'usage': 'story jump <stage|floor|node> ...',
                'children': {
                    'stage': {'summary': '跳转到阶段及指定层', 'usage': 'story jump stage <账号> <1|2|3> [floor=N] [biome=ID] [node=N] <preview|confirm=令牌>'},
                    'floor': {'summary': '跳转到当前或指定阶段的一层', 'usage': 'story jump floor <账号> <层> [stage=N] [biome=ID] [node=N] <preview|confirm=令牌>'},
                    'node': {'summary': '跳转到房间ID', 'usage': 'story jump node <账号> <房间ID> [stage=N] [floor=N] [biome=ID] <preview|confirm=令牌>'},
                },
            },
            'save': {
                'summary': '管理手动存档',
                'usage': 'story save <list|get|create|load|delete|copy> ...',
                'children': {
                    'list': {'summary': '列出手动存档', 'usage': 'story save list <账号> [run=旅程ID]'},
                    'get': {'summary': '查看手动存档', 'usage': 'story save get <账号> <存档ID> [full]'},
                    'create': {'summary': '从当前状态创建手动存档', 'usage': 'story save create <账号> <preview|confirm=令牌>'},
                    'load': {'summary': '载入手动存档', 'usage': 'story save load <账号> <存档ID> <preview|confirm=令牌>'},
                    'delete': {'summary': '删除手动存档', 'usage': 'story save delete <账号> <存档ID> <preview|confirm=令牌>'},
                    'copy': {'summary': '复制手动存档为最新槽位', 'usage': 'story save copy <账号> <存档ID> <preview|confirm=令牌>'},
                },
            },
            'progress': {
                'summary': '管理通关与解锁进度',
                'usage': 'story progress <get|set|add> ...',
                'children': {
                    'get': {'summary': '查看通关进度', 'usage': 'story progress get <账号>'},
                    'set': {'summary': '设置通关次数', 'usage': 'story progress set <账号> <角色> <难度> <standard|boss_rush> <数量> <preview|confirm=令牌>'},
                    'add': {'summary': '增减通关次数', 'usage': 'story progress add <账号> <角色> <难度> <standard|boss_rush> <数量> <preview|confirm=令牌>'},
                },
            },
            'discovery': {
                'summary': '管理故事图鉴发现',
                'usage': 'story discovery <list|add|remove|grant-all|read> ...',
                'children': {
                    'list': {'summary': '列出图鉴发现', 'usage': 'story discovery list <账号> [类型]'},
                    'add': {'summary': '加入图鉴发现', 'usage': 'story discovery add <账号> <类型> <内容ID> [variant=base] <preview|confirm=令牌>'},
                    'remove': {'summary': '删除图鉴发现', 'usage': 'story discovery remove <账号> <类型> <内容ID> [variant=base] <preview|confirm=令牌>'},
                    'grant-all': {'summary': '一键补全当前全部图鉴发现', 'usage': 'story discovery grant-all <账号> <preview|confirm=令牌>'},
                    'read': {'summary': '全部标为已读', 'usage': 'story discovery read <账号> <preview|confirm=令牌>'},
                },
            },
            'content': {
                'summary': '查询可用故事内容ID',
                'usage': 'story content list <类型> [搜索]',
                'children': {
                    'list': {'summary': '列出内容ID', 'usage': 'story content list <card|relic|book|character|biome|difficulty|enemy|blessing> [搜索]'},
                },
            },
            'audit': {
                'summary': '查看或撤销故事存档管理操作',
                'usage': 'story audit <list|show|undo> ...',
                'children': {
                    'list': {'summary': '列出操作记录', 'usage': 'story audit list <账号> [数量]'},
                    'show': {'summary': '查看操作前后状态', 'usage': 'story audit show <操作号>'},
                    'undo': {'summary': '安全撤销尚未被后续游戏覆盖的操作', 'usage': 'story audit undo <操作号> <preview|confirm=令牌>'},
                },
            },
            'coop': {
                'summary': '查询和校验协作故事存档',
                'usage': 'story coop <list|get|validate|repair> ...',
                'children': {
                    'list': {'summary': '列出协作旅程', 'usage': 'story coop list <账号>'},
                    'get': {'summary': '查看协作旅程摘要', 'usage': 'story coop get <账号> [run=旅程ID] [full]'},
                    'validate': {'summary': '严格校验协作存档', 'usage': 'story coop validate <账号> [run=旅程ID]'},
                    'repair': {'summary': '仅执行可证明无损的安全修复', 'usage': 'story coop repair <账号> [run=旅程ID]'},
                },
            },
        },
    },
    'game': {
        'summary': '房间、对局及对局内对象',
        'usage': 'game <list|info|log|chat|state|history|action|player|pending> ...',
        'children': {
            'list': {'summary': '列出当前对局', 'usage': 'game list'},
            'info': {'summary': '查看房间摘要', 'usage': 'game info <房间ID>'},
            'log': {'summary': '查看战斗日志', 'usage': 'game log <房间ID> [数量]'},
            'chat': {'summary': '查看对局聊天', 'usage': 'game chat <房间ID> [数量]'},
            'state': {'summary': '查看精简状态', 'usage': 'game state <房间ID>'},
            'history': {'summary': '查看最近历史对局', 'usage': 'game history [数量]'},
            'action': {
                'summary': '管理回合与对局',
                'usage': 'game action <skip|end|draftfill> ...',
                'children': {
                    'skip': {'summary': '跳过当前回合', 'usage': 'game action skip <房间ID>'},
                    'end': {'summary': '强制结束对局', 'usage': 'game action end <房间ID> <0|1|draw>'},
                    'draftfill': {'summary': '自动完成选牌和开局选择', 'usage': 'game action draftfill <房间ID>'},
                },
            },
            'player': {
                'summary': '修改对局内玩家',
                'usage': 'game player <房间ID> <玩家序号> <info|resource|status|card> ...',
                'children': {
                    'info': {'summary': '查看玩家完整对局状态', 'usage': 'game player <房间> <玩家> info'},
                    'resource': {
                        'summary': '设置或增减H/E/M等数值',
                        'usage': 'game player <房间> <玩家> resource <set|add> <属性> <数值>',
                        'children': {
                            'set': {'summary': '设置资源值', 'usage': 'game player <房间> <玩家> resource set <属性> <数值>'},
                            'add': {'summary': '增减资源值', 'usage': 'game player <房间> <玩家> resource add <属性> <数值>'},
                        },
                    },
                    'status': {
                        'summary': '查看、设置或清除状态',
                        'usage': 'game player <房间> <玩家> status <list|get|set|add|remove|clear> [...]',
                        'children': {
                            'list': {'summary': '列出状态', 'usage': 'game player <房间> <玩家> status list'},
                            'get': {'summary': '查看状态', 'usage': 'game player <房间> <玩家> status get <状态>'},
                            'set': {'summary': '设置状态层数', 'usage': 'game player <房间> <玩家> status set <状态> <层数>'},
                            'add': {'summary': '增减状态层数', 'usage': 'game player <房间> <玩家> status add <状态> <层数>'},
                            'remove': {'summary': '移除状态', 'usage': 'game player <房间> <玩家> status remove <状态>'},
                            'clear': {'summary': '清除全部状态', 'usage': 'game player <房间> <玩家> status clear'},
                        },
                    },
                    'card': {
                        'summary': '查看、加入或删除牌',
                        'usage': 'game player <房间> <玩家> card <list|add|remove> [...]',
                        'children': {
                            'list': {'summary': '列出卡牌', 'usage': 'game player <房间> <玩家> card list [区域]'},
                            'add': {'summary': '加入卡牌', 'usage': 'game player <房间> <玩家> card add <卡牌ID> [参数]'},
                            'remove': {'summary': '删除卡牌', 'usage': 'game player <房间> <玩家> card remove <区域> <选择器> [数量]'},
                        },
                    },
                },
            },
            'pending': {
                'summary': '查看待处理操作',
                'usage': 'game pending get <房间ID>',
                'children': {
                    'get': {'summary': '查看房间待处理操作', 'usage': 'game pending get <房间ID>'},
                },
            },
            'message': {'summary': '向所有对局发送控制台消息', 'usage': 'game message <内容>'},
        },
    },
    'maintenance': {
        'summary': '更新维护公告（页面顶部横幅 + 聊天广播）',
        'usage': 'maintenance notice <秒数> <内容>',
        'children': {
            'notice': {
                'summary': '在页面最顶端显示公告并广播',
                'usage': 'maintenance notice <秒数> <内容>',
                'internal_parts': ['maintenancenotice'],
            },
        },
    },
    'lobby': {
        'summary': '大厅、聊天与广播',
        'usage': 'lobby <chat|broadcast> ...',
        'children': {
            'chat': {'summary': '查看大厅聊天缓存', 'usage': 'lobby chat [数量]'},
            'broadcast': {'summary': '发送服务器广播', 'usage': 'lobby broadcast <内容>'},
        },
    },
    'publicfeedback': {
        'summary': '公开反馈中心的漏洞与建议管理',
        'usage': 'publicfeedback <list|get|status|priority|note|tags|link|unlink|fixversion|reopen|votes|hide|audit> ...',
        'children': {
            'list': {'summary': '列出公开反馈', 'usage': 'publicfeedback list <bug|suggestion> [状态] [数量]'},
            'get': {'summary': '查看公开反馈详情', 'usage': 'publicfeedback get <问题ID>'},
            'status': {'summary': '修改问题状态并写公开原因', 'usage': 'publicfeedback status <问题ID> <目标状态> [原因]'},
            'priority': {'summary': '设置优先级与人工排序', 'usage': 'publicfeedback priority <问题ID> <0-5> [sort=数值] [pin] [unpin]'},
            'note': {'summary': '添加 Staff 内部备注', 'usage': 'publicfeedback note <问题ID> <备注>'},
            'tags': {'summary': '替换问题标签', 'usage': 'publicfeedback tags <问题ID> <标签...>'},
            'link': {'summary': '添加关联问题', 'usage': 'publicfeedback link <来源ID> <目标ID> [related|duplicates|fix_caused] [原因]'},
            'unlink': {'summary': '删除关联问题', 'usage': 'publicfeedback unlink <关联ID>'},
            'fixversion': {'summary': '设置修复版本', 'usage': 'publicfeedback fixversion <问题ID> [版本]'},
            'reopen': {'summary': '处理仍未修复请求', 'usage': 'publicfeedback reopen <请求ID> <accept|reject> [原因]'},
            'votes': {
                'summary': '作废或恢复某账号的票',
                'usage': 'publicfeedback votes <invalid|restore> <问题ID> <账号ID|用户名>',
                'children': {
                    'invalid': {'summary': '作废某账号的票', 'usage': 'publicfeedback votes invalid <问题ID> <账号>'},
                    'restore': {'summary': '恢复某账号的票', 'usage': 'publicfeedback votes restore <问题ID> <账号>'},
                },
            },
            'hide': {
                'summary': '隐藏或恢复问题/评论',
                'usage': 'publicfeedback hide <issue|comment> <ID> [unhide]',
                'children': {
                    'issue': {'summary': '隐藏/恢复问题', 'usage': 'publicfeedback hide issue <ID> [unhide]'},
                    'comment': {'summary': '隐藏/恢复评论', 'usage': 'publicfeedback hide comment <ID> [unhide]'},
                },
            },
            'audit': {'summary': '查看投票事件与状态历史', 'usage': 'publicfeedback audit <问题ID>'},
            'oldfeedback': {
                'summary': '只读审计旧版公开反馈工单',
                'usage': 'publicfeedback oldfeedback list [数量]',
                'children': {
                    'list': {'summary': '列出旧 Bug/建议工单', 'usage': 'publicfeedback oldfeedback list [数量]'},
                },
            },
        },
    },
    'afdian': {
        'summary': '爱发电赞助（累计金额称号，不发放金露）',
        'usage': 'afdian <plans|plan|orders|credit|reconcile> ...',
        'children': {
            'plans': {'summary': '查看固定赞助档位', 'usage': 'afdian plans'},
            'plan': {
                'summary': '旧金露映射（仅兼容，不再用于发款）',
                'usage': 'afdian plan set <plan_id> <数值> [名称]',
                'children': {
                    'set': {'summary': '旧金露映射（不再用于发款）', 'usage': 'afdian plan set <plan_id> <数值> [名称]'},
                },
            },
            'sku': {
                'summary': '旧金露映射（仅兼容，不再用于发款）',
                'usage': 'afdian sku set <数值> <价格方案名称...>',
                'children': {
                    'set': {'summary': '旧金露映射（不再用于发款）', 'usage': 'afdian sku set <数值> <价格方案名称...>'},
                },
            },
            'orders': {'summary': '查看最近订单账本', 'usage': 'afdian orders [数量]'},
            'credit': {'summary': '人工确认赞助（不发金露）', 'usage': 'afdian credit <订单号> <账号ID> [原因]'},
            'reconcile': {'summary': '拉取爱发电订单对账补单', 'usage': 'afdian reconcile [页数]'},
            'pageurl': {'summary': '设置/查看爱发电主页链接（兑换页展示）', 'usage': 'afdian pageurl [https://afdian.com/a/…] （空=清除）'},
        },
    },
    'minigame': {
        'summary': '休闲花园小游戏（2048 / 合成大花花）管理',
        'usage': 'minigame <state|score|record|reset|top|periods|settle|history> <2048|suika> ...',
        'children': {
            'state': {'summary': '查看账号活动局与最近记录', 'usage': 'minigame state <2048|suika> <账号>'},
            'score': {'summary': '设置账号活动局分数（云端权威存档）', 'usage': 'minigame score <2048|suika> <账号> <分数>'},
            'record': {
                'summary': '榜单记录修正',
                'usage': 'minigame record <add|clear> <2048|suika> <账号> [分数] [最大档]',
                'children': {
                    'add': {'summary': '插入一条已验证榜单记录', 'usage': 'minigame record add <2048|suika> <账号> <分数> [最大档]'},
                    'clear': {'summary': '清除账号榜单记录（可指定分数）', 'usage': 'minigame record clear <2048|suika> <账号> [分数]'},
                },
            },
            'reset': {'summary': '关闭账号活动局（下次进入开新局）', 'usage': 'minigame reset <2048|suika> <账号>'},
            'top': {'summary': '查看榜单', 'usage': 'minigame top <2048|suika> [14d|all] [数量]'},
            'periods': {'summary': '查看周榜奖期历史', 'usage': 'minigame periods <2048|suika> [数量]'},
            'settle': {'summary': '立即结算到期奖期（幂等）', 'usage': 'minigame settle <2048|suika>'},
            'history': {'summary': '查看账号游玩记录（两游戏合并：种类/最终得分/结算荆露）', 'usage': 'minigame history <账号> [数量]'},
        },
    },
    'community': {
        'summary': '社区公告、投票与运营记录',
        'usage': 'community <list|announcement|poll> ...',
        'children': {
            'list': {'summary': '列出近期公告、投票和审计', 'usage': 'community list'},
            'announcement': {
                'summary': '管理公告',
                'usage': 'community announcement <create|publish|retract|pin|unpin> ...',
                'children': {
                    'create': {
                        'summary': '创建公告草稿或定时公告',
                        'usage': 'community announcement create <标题> <正文> [publish] [pin] [changelog] [start=ISO] [end=ISO]',
                    },
                    'publish': {'summary': '发布公告', 'usage': 'community announcement publish <ID>'},
                    'retract': {'summary': '撤回公告', 'usage': 'community announcement retract <ID>'},
                    'pin': {'summary': '置顶公告', 'usage': 'community announcement pin <ID>'},
                    'unpin': {'summary': '取消置顶', 'usage': 'community announcement unpin <ID>'},
                },
            },
            'poll': {
                'summary': '管理投票',
                'usage': 'community poll <create|publish|close|retract> ...',
                'children': {
                    'create': {
                        'summary': '创建投票草稿或定时投票',
                        'usage': 'community poll create <问题> <选项1> <选项2> [...] end=ISO [start=ISO] [reminder=24] [publish]',
                    },
                    'publish': {'summary': '发布投票', 'usage': 'community poll publish <ID>'},
                    'close': {'summary': '立即结束投票', 'usage': 'community poll close <ID>'},
                    'retract': {'summary': '撤回投票', 'usage': 'community poll retract <ID>'},
                },
            },
        },
    },
    'moderation': {
        'summary': '处罚与安全记录',
        'usage': 'moderation <mute|ban|unban|ip|warning|report|suspicious> ...',
        'children': {
            'mute': {'summary': '禁言在线玩家', 'usage': 'moderation mute <sid|昵称> [时长]'},
            'ban': {'summary': '封禁账号', 'usage': 'moderation ban <账号> [时长] [原因]'},
            'unban': {'summary': '解除账号封禁', 'usage': 'moderation unban <账号>'},
            'ip': {
                'summary': '管理 IP 封禁',
                'usage': 'moderation ip <list|ban|unban> ...',
                'children': {
                    'list': {'summary': '列出 IP 封禁', 'usage': 'moderation ip list [all]'},
                    'ban': {'summary': '封禁 IP', 'usage': 'moderation ip ban <IP> [时长秒] [原因]'},
                    'unban': {'summary': '解除 IP 封禁', 'usage': 'moderation ip unban <IP>'},
                },
            },
            'warning': {
                'summary': '查看或修改生效中的账号警告',
                'usage': 'moderation warning <list|edit|end> ...',
                'children': {
                    'list': {'summary': '列出生效中的警告', 'usage': 'moderation warning list [数量]'},
                    'edit': {
                        'summary': '修改警告原因并从现在起重新计时',
                        'usage': 'moderation warning edit <警告ID> <时长秒> <原因>',
                    },
                    'end': {'summary': '立即结束警告', 'usage': 'moderation warning end <警告ID>'},
                },
            },
            'report': {
                'summary': '查看或处理举报',
                'usage': 'moderation report <list|get|resolve> ...',
                'children': {
                    'list': {'summary': '列出举报', 'usage': 'moderation report list [pending|accepted|rejected|abusive|all] [数量]'},
                    'get': {'summary': '查看举报详情', 'usage': 'moderation report get <举报ID>'},
                    'resolve': {
                        'summary': '处理举报，并可分别处罚双方',
                        'usage': 'moderation report resolve <举报ID> <accept|reject|abusive> [target=处罚] [reporter=处罚] [duration=秒] [note=备注]',
                    },
                },
            },
            'suspicious': {'summary': '查看可疑安全事件', 'usage': 'moderation suspicious [数量]'},
        },
    },
    'content': {
        'summary': '临时停用卡牌或模组',
        'usage': 'content <disable|enable|disabled> ...',
        'children': {
            'disable': {
                'summary': '停用卡牌或模组（仅影响新对局）',
                'usage': 'content disable <card|mod> <对象> [duration=1h] [mode=all] [reason=原因] [force]',
            },
            'enable': {
                'summary': '恢复卡牌或模组',
                'usage': 'content enable <card|mod> <对象> [mode=all|all-scopes]',
            },
            'disabled': {
                'summary': '查看或修改停用项',
                'usage': 'content disabled <list|show|edit> ...',
                'children': {
                    'list': {'summary': '列出停用项', 'usage': 'content disabled list [card|mod|all] [active|all]'},
                    'show': {'summary': '查看停用详情', 'usage': 'content disabled show <card|mod> <对象>'},
                    'edit': {'summary': '修改原因、期限或范围', 'usage': 'content disabled edit <card|mod> <对象> [from=原范围] [duration=1h] [mode=新范围] [reason=原因]'},
                },
            },
        },
    },
    'replay': {
        'summary': '按回放 ID 查询和保留对局回放',
        'usage': 'replay <list|get|open|export|hold|release> ...',
        'children': {
            'list': {'summary': '搜索最近回放', 'usage': 'replay list [player=玩家] [mode=模式] [limit=数量]'},
            'get': {'summary': '查看回放摘要', 'usage': 'replay get <R-回放ID>'},
            'open': {'summary': '显示回放接口地址', 'usage': 'replay open <R-回放ID>'},
            'export': {'summary': '导出完整回放 JSON 到事故目录', 'usage': 'replay export <R-回放ID>'},
            'hold': {'summary': '延长回放保存期限', 'usage': 'replay hold <R-回放ID> [天数|permanent] [原因]'},
            'release': {'summary': '解除回放保留', 'usage': 'replay release <R-回放ID>'},
        },
    },
    'data': {
        'summary': '统计、回放与数据库维护',
        'usage': 'data <summary|draftstats|openingstats|draftwins|storage|rating|rebuildstats|dewbackfill|achievementbackfill|cardsbackfill> ...',
        'children': {
            'summary': {'summary': '查看数据库、回放和快照占用', 'usage': 'data summary'},
            'draftstats': {'summary': '查看卡牌选取统计', 'usage': 'data draftstats [1v1|2v2]'},
            'openingstats': {'summary': '查看配装倾向选取统计', 'usage': 'data openingstats [1v1|2v2]'},
            'draftwins': {'summary': '补齐卡牌和配装胜率统计', 'usage': 'data draftwins confirm'},
        'signinmod': {'summary': '查看/设置每日签到修正（加算 乘算 最终加算）', 'usage': 'data signinmod [set <加算> <乘算> <最终加算> | reset]'},
        'dewmod': {'summary': '查看/设置荆露获取全局倍率（对局/签到/成就/赛季/故事/休闲/段位）', 'usage': 'data dewmod [set <倍率> | reset]'},
            'storage': {
                'summary': '清理回放与数据库存储',
                'usage': 'data storage <cleanup-old|cleanup-orphans|vacuum|community-list|community-delete> ...',
                'children': {
                    'cleanup-old': {'summary': '清理过期回放', 'usage': 'data storage cleanup-old <preview|confirm> [保留天数]'},
                    'cleanup-orphans': {'summary': '清理孤立回放对象', 'usage': 'data storage cleanup-orphans <preview|confirm>'},
                    'vacuum': {'summary': '压缩 SQLite 数据库', 'usage': 'data storage vacuum confirm'},
                    'community-list': {
                        'summary': '列出社区模组存储对象',
                        'usage': 'data storage community-list [前缀] [数量]',
                    },
                    'community-delete': {
                        'summary': '永久删除社区模组存储对象',
                        'usage': 'data storage community-delete <对象Key> confirm',
                    },
                },
            },
            'rating': {
                'summary': '查看或重建花阶分数据',
                'usage': 'data rating <season|list|rebuild> ...',
                'children': {
                    'season': {'summary': '查看当前赛季', 'usage': 'data rating season'},
                    'list': {'summary': '查看花阶分排行', 'usage': 'data rating list [season|total] [数量]'},
                    'rebuild': {'summary': '从历史对局重建花阶分', 'usage': 'data rating rebuild <preview|confirm>'},
                },
            },
            'rebuildstats': {'summary': '重建账号统计', 'usage': 'data rebuildstats confirm'},
            'dewbackfill': {'summary': '补发历史对局荆露', 'usage': 'data dewbackfill <preview|confirm>'},
            'legacydew': {
                'summary': '旧对局荆露补偿（一次性）',
                'usage': 'data legacydew <preview|confirm> [cutoff=2026-09-01T13:56:28Z]',
            },
            'achievementbackfill': {'summary': '补发可重算成就', 'usage': 'data achievementbackfill <preview|confirm>'},
            'cardsbackfill': {'summary': '按账号或全服校正花牌流转进度', 'usage': 'data cardsbackfill <preview|confirm> <账号|all> [批次数]'},
        },
    },
    'room': {
        'summary': '房间与对局',
        'usage': 'room <list|get|players|log|chat|state|skip|end|set|history> ...',
        'children': {
            'list': {'summary': '列出当前对局', 'usage': 'room list'},
            'get': {'summary': '查看房间摘要、倒计时、模组和 pending 状态', 'usage': 'room get <房间ID>'},
            'players': {'summary': '显示房间内玩家编号、昵称和状态', 'usage': 'room players <房间ID>'},
            'log': {'summary': '查看房间最近战斗日志', 'usage': 'room log <房间ID> [数量]'},
            'chat': {'summary': '查看房间最近聊天', 'usage': 'room chat <房间ID> [数量]'},
            'state': {'summary': '查看精简房间状态 JSON', 'usage': 'room state <房间ID>'},
            'skip': {'summary': '尝试跳过当前回合', 'usage': 'room skip <房间ID>'},
            'end': {'summary': '强制结束对局', 'usage': 'room end <房间ID> <winner|draw>'},
            'set': {'summary': '修改玩家基础数值', 'usage': 'room set <房间ID> <玩家序号> <h|e|m|armor|dodge|poison|burn|toxic|vulnerable> <数值>'},
            'history': {'summary': '查看最近历史对局', 'usage': 'room history [数量]'},
        },
    },
    'card': {
        'summary': '对局内卡牌操作',
        'usage': 'card <add|remove> ...',
        'children': {
            'add': {'summary': '向玩家手牌加入卡牌', 'usage': 'card add <房间ID> <玩家序号> <卡牌ID> [数量] [tags=tag1,tag2] [fusion=层数] [fission=层数]'},
            'remove': {'summary': '删除玩家卡牌', 'usage': 'card remove <房间ID> <玩家序号> <hand|deck|discard|exile|equipment|all> <卡牌ID|all|#序号|instance=ID> [数量|all]'},
        },
    },
    'mod': {
        'summary': '模组与卡池',
        'usage': 'mod <list|loadout> ...',
        'children': {
            'list': {'summary': '列出已加载模组', 'usage': 'mod list'},
            'loadout': {'summary': '查看玩家或房间的模组组合', 'usage': 'mod loadout <sid|昵称|房间ID>'},
        },
    },
    'rating': {
        'summary': '花阶分与排行榜（后台）',
        'usage': 'rating <season|list|info|set|add|snapshot|rebuild> ...',
        'children': {
            'season': {'summary': '查看当前赛季信息', 'usage': 'rating season'},
            'list': {'summary': '查看花阶分排行榜', 'usage': 'rating list [season|total] [数量]'},
            'info': {'summary': '查看账号花阶分详情', 'usage': 'rating info <ID|注册顺序|用户名>'},
            'set': {'summary': '手动设置花阶分', 'usage': 'rating set <ID|注册顺序|用户名> <season|total|both> <数值> [原因]'},
            'add': {'summary': '手动增减花阶分', 'usage': 'rating add <ID|注册顺序|用户名> <season|total|both> <+/-数值> [原因]'},
            'snapshot': {'summary': '写入今天的花阶分曲线快照', 'usage': 'rating snapshot <ID|注册顺序|用户名>'},
            'rebuild': {'summary': '用历史 matches 摘要重建初始花阶分', 'usage': 'rating rebuild <preview|confirm>'},
        },
    },
    'chat': {
        'summary': '聊天与广播',
        'usage': 'chat <broadcast|lobby|mute> ...',
        'children': {
            'broadcast': {'summary': '发送服务器广播', 'usage': 'chat broadcast <内容>'},
            'lobby': {'summary': '查看大厅聊天缓存', 'usage': 'chat lobby [数量]'},
            'mute': {'summary': '禁言在线玩家', 'usage': 'chat mute <sid|昵称> [秒数]'},
        },
    },
    'server': {
        'summary': '服务器状态与维护',
        'usage': 'server <status|drain|pull|logs|suspicious|mod|diagnose|clear> ...',
        'children': {
            'status': {'summary': '显示服务器摘要', 'usage': 'server status'},
            'drain': {'summary': '设置/查看静默更新排空模式', 'usage': 'server drain [on|off|status]'},
            'pull': {'summary': '手动拉取 GitHub origin/main', 'usage': 'server pull confirm'},
            'logs': {'summary': '查看最近管理事件', 'usage': 'server logs [数量]'},
            'suspicious': {'summary': '查看最近可疑安全事件', 'usage': 'server suspicious [数量]'},
            'mod': {
                'summary': '查看模组与加载组合',
                'usage': 'server mod <list|loadout> ...',
                'children': {
                    'list': {'summary': '列出已加载模组', 'usage': 'server mod list'},
                    'loadout': {'summary': '查看玩家或房间的模组组合', 'usage': 'server mod loadout <玩家|房间ID>'},
                },
            },
            'diagnose': {
                'summary': '诊断服务器、房间或玩家',
                'usage': 'server diagnose <server|room|player|stuck> ...',
                'children': {
                    'server': {'summary': '诊断服务器', 'usage': 'server diagnose server'},
                    'room': {'summary': '诊断房间', 'usage': 'server diagnose room <房间ID>'},
                    'player': {'summary': '诊断玩家', 'usage': 'server diagnose player <玩家|账号>'},
                    'stuck': {'summary': '列出疑似卡住的房间', 'usage': 'server diagnose stuck'},
                },
            },
            'clear': {'summary': '清空终端输出', 'usage': 'server clear'},
        },
    },
    'storage': {
        'summary': '数据、统计与回放',
        'usage': 'storage <summary|draftstats|rebuildstats|dewbackfill|achievementbackfill> ...',
        'children': {
            'summary': {'summary': '查看数据库、回放和快照占用', 'usage': 'storage summary'},
            'draftstats': {'summary': '查看卡牌选牌抽取率统计', 'usage': 'storage draftstats [1v1|2v2]'},
            'rebuildstats': {'summary': '按永久 matches 摘要重算账号战绩和总对局时长', 'usage': 'storage rebuildstats confirm'},
            'dewbackfill': {'summary': '按历史 matches 摘要补发旧对局荆露', 'usage': 'storage dewbackfill <preview|confirm>'},
            'achievementbackfill': {'summary': '按历史 matches 摘要补发可重算成就', 'usage': 'storage achievementbackfill <preview|confirm>'},
        },
    },
    'report': {
        'summary': '举报与安全记录',
        'usage': 'report <suspicious> ...',
        'children': {
            'suspicious': {'summary': '查看最近可疑安全事件', 'usage': 'report suspicious [数量]'},
        },
    },
    'diagnose': {
        'summary': '一键诊断',
        'usage': 'diagnose <server|room|player|stuck> ...',
        'children': {
            'server': {'summary': '诊断服务器健康、锁、房间和数据库', 'usage': 'diagnose server'},
            'room': {'summary': '诊断指定房间是否卡住', 'usage': 'diagnose room <房间ID>'},
            'player': {'summary': '诊断玩家连接、账号、房间和模组', 'usage': 'diagnose player <sid|昵称|ID|用户名>'},
            'stuck': {'summary': '列出疑似卡住的房间', 'usage': 'diagnose stuck'},
        },
    },
}


ADMIN_COMMAND_DIRECT_TRANSLATIONS = {
    ('player', 'list'): 'players',
    ('player', 'get'): 'playerget',
    ('player', 'kick'): 'kick',
    ('player', 'afkcheck'): 'afkcheck',
    ('account', 'list'): 'accountlist',
    ('account', 'get'): 'playerget',
    ('account', 'username'): 'userrename',
    ('account', 'password'): 'userpass',
    ('account', 'ban'): 'banuser',
    ('account', 'unban'): 'unbanuser',
    ('account', 'restore'): 'restoreuser',
    ('account', 'achievement', 'list'): 'achievementlist',
    ('account', 'achievement', 'grant'): 'achievementgrant',
    ('account', 'dew', 'get'): ('dew', 'get'),
    ('account', 'dew', 'getgolden'): ('dew', 'getgolden'),
    ('account', 'dew', 'add'): ('dew', 'add'),
    ('account', 'dew', 'addgolden'): ('dew', 'addgolden'),
    ('account', 'dew', 'addpaid'): ('dew', 'addpaid'),
    ('account', 'dew', 'spend'): ('dew', 'spend'),
    ('account', 'dew', 'tx'): ('dew', 'tx'),
    ('account', 'dew', 'txgolden'): ('dew', 'txgolden'),
    ('account', 'xp', 'get'): ('xp', 'get'),
    ('account', 'xp', 'add'): ('xp', 'add'),
    ('account', 'xp', 'spend'): ('xp', 'spend'),
    ('account', 'xp', 'tx'): ('xp', 'tx'),
    ('account', 'xp', 'getmatch'): ('xp', 'getmatch'),
    ('account', 'xp', 'getstory'): ('xp', 'getstory'),
    ('account', 'xp', 'getcheckin'): ('xp', 'getcheckin'),
    ('account', 'xp', 'addmatch'): ('xp', 'addmatch'),
    ('account', 'xp', 'addstory'): ('xp', 'addstory'),
    ('account', 'xp', 'addcheckin'): ('xp', 'addcheckin'),
    ('account', 'xp', 'txmatch'): ('xp', 'txmatch'),
    ('account', 'xp', 'txstory'): ('xp', 'txstory'),
    ('account', 'xp', 'txcheckin'): ('xp', 'txcheckin'),
    ('account', 'rating', 'info'): 'rating-info',
    ('account', 'rating', 'set'): 'rating-set',
    ('account', 'rating', 'add'): 'rating-add',
    ('account', 'rating', 'snapshot'): 'rating-snapshot',
    ('account', 'rank', 'info'): 'rank-info',
    ('account', 'rank', 'set'): 'rankset',
    ('account', 'rank', 'streak'): 'rank-streak',
    ('account', 'rank', 'reset'): 'rank-reset',
    ('account', 'rank', 'list'): 'rank-list',
    ('account', 'rank', 'find'): 'rank-find',
    ('account', 'rank', 'history'): 'rank-history',
    ('account', 'rank', 'settle'): 'rank-settle',
    ('account', 'rank', 'next'): 'rank-next',
    ('account', 'rank', 'recalc'): 'rank-recalc',
    ('account', 'rankmod', 'global'): ('rankmod', 'global'),
    ('account', 'rankmod', 'player'): ('rankmod', 'player'),
    ('account', 'rankmod', 'view'): ('rankmod', 'view'),
    ('account', 'reputation', 'info'): 'reputation-info',
    ('account', 'reputation', 'ledger'): 'reputation-ledger',
    ('account', 'reputation', 'add'): 'reputation-add',
    ('account', 'reputation', 'set'): 'reputation-set',
    ('account', 'reputation', 'recover'): 'reputation-recover',
    ('account', 'identity', 'list'): ('identity', 'list'),
    ('account', 'identity', 'get'): ('identity', 'get'),
    ('account', 'identity', 'set'): ('identity', 'set'),
    ('account', 'identity', 'clear'): ('identity', 'clear'),
    ('account', 'title', 'list'): ('title', 'list'),
    ('account', 'title', 'grant'): ('title', 'grant'),
    ('account', 'title', 'remove'): ('title', 'remove'),
    ('account', 'title', 'equip'): ('title', 'equip'),
    ('account', 'title', 'namecolor'): ('title', 'namecolor'),
    ('account', 'title', 'catalog', 'list'): ('title', 'catalog', 'list'),
    ('account', 'title', 'catalog', 'style'): ('title', 'catalog', 'style'),
    ('account', 'title', 'preview'): ('title', 'preview'),
    ('game', 'list'): 'rooms',
    ('game', 'info'): 'roomget',
    ('game', 'log'): 'roomlog',
    ('game', 'chat'): 'roomchat',
    ('game', 'state'): 'roomstate',
    ('game', 'history'): 'history',
    ('game', 'message'): 'gamechatmessage',
    ('game', 'action', 'skip'): 'skip',
    ('game', 'action', 'end'): 'endgame',
    ('game', 'action', 'draftfill'): 'draftfill',
    ('game', 'pending', 'get'): 'gamepending',
    ('lobby', 'broadcast'): 'broadcast',
    ('lobby', 'chat'): 'lobbychat',
    ('community', 'list'): 'community-list',
    ('community', 'announcement', 'create'): 'community-announcement-create',
    ('community', 'announcement', 'publish'): ('community-announcement-action', 'publish'),
    ('community', 'announcement', 'retract'): ('community-announcement-action', 'retract'),
    ('community', 'announcement', 'pin'): ('community-announcement-action', 'pin'),
    ('community', 'announcement', 'unpin'): ('community-announcement-action', 'unpin'),
    ('community', 'poll', 'create'): 'community-poll-create',
    ('community', 'poll', 'publish'): ('community-poll-action', 'publish'),
    ('community', 'poll', 'close'): ('community-poll-action', 'close'),
    ('community', 'poll', 'retract'): ('community-poll-action', 'retract'),
    ('publicfeedback', 'list'): 'publicfeedback-list',
    ('publicfeedback', 'get'): 'publicfeedback-get',
    ('publicfeedback', 'status'): 'publicfeedback-status',
    ('publicfeedback', 'priority'): 'publicfeedback-priority',
    ('publicfeedback', 'note'): 'publicfeedback-note',
    ('publicfeedback', 'tags'): 'publicfeedback-tags',
    ('publicfeedback', 'link'): 'publicfeedback-link',
    ('publicfeedback', 'unlink'): 'publicfeedback-unlink',
    ('publicfeedback', 'fixversion'): 'publicfeedback-fixversion',
    ('publicfeedback', 'reopen'): 'publicfeedback-reopen',
    ('publicfeedback', 'votes', 'invalid'): ('publicfeedback-votes', 'invalid'),
    ('publicfeedback', 'votes', 'restore'): ('publicfeedback-votes', 'restore'),
    ('afdian', 'plans'): 'afdian-plans',
    ('afdian', 'plan', 'set'): 'afdian-plan-set',
    ('afdian', 'sku', 'set'): 'afdian-sku-set',
    ('afdian', 'orders'): 'afdian-orders',
    ('afdian', 'credit'): 'afdian-credit',
    ('afdian', 'reconcile'): 'afdian-reconcile',
    ('afdian', 'pageurl'): 'afdian-pageurl',
    ('minigame', 'state'): 'minigame-state',
    ('minigame', 'score'): 'minigame-score',
    ('minigame', 'record', 'add'): 'minigame-record-add',
    ('minigame', 'record', 'clear'): 'minigame-record-clear',
    ('minigame', 'reset'): 'minigame-reset',
    ('minigame', 'top'): 'minigame-top',
    ('minigame', 'periods'): 'minigame-periods',
    ('minigame', 'settle'): 'minigame-settle',
    ('minigame', 'history'): 'minigame-history',
    ('publicfeedback', 'hide', 'issue'): ('publicfeedback-hide', 'issue'),
    ('publicfeedback', 'hide', 'comment'): ('publicfeedback-hide', 'comment'),
    ('publicfeedback', 'audit'): 'publicfeedback-audit',
    ('publicfeedback', 'oldfeedback', 'list'): ('publicfeedback-oldfeedback', 'list'),
    ('moderation', 'mute'): 'mutechat',
    ('moderation', 'ban'): 'banuser',
    ('moderation', 'unban'): 'unbanuser',
    ('moderation', 'suspicious'): 'suspicious',
    ('moderation', 'ip', 'list'): 'iplist',
    ('moderation', 'ip', 'ban'): 'ipban',
    ('moderation', 'ip', 'unban'): 'ipunban',
    ('moderation', 'warning', 'list'): 'warninglist',
    ('moderation', 'warning', 'edit'): 'warningedit',
    ('moderation', 'warning', 'end'): 'warningend',
    ('moderation', 'report', 'list'): 'reportlist',
    ('moderation', 'report', 'get'): 'reportget',
    ('moderation', 'report', 'resolve'): 'reportresolve',
    ('content', 'disable'): 'contentdisable',
    ('content', 'enable'): 'contentenable',
    ('content', 'disabled', 'list'): 'contentlist',
    ('content', 'disabled', 'show'): 'contentshow',
    ('content', 'disabled', 'edit'): 'contentedit',
    ('server', 'status'): 'status',
    ('server', 'drain'): 'drain',
    ('server', 'pull'): 'gitpull',
    ('server', 'logs'): 'logs',
    ('server', 'suspicious'): 'suspicious',
    ('server', 'clear'): 'clear',
    ('server', 'mod', 'list'): 'modlist',
    ('server', 'mod', 'loadout'): 'modloadout',
    ('server', 'diagnose', 'server'): 'diagnose-server',
    ('server', 'diagnose', 'room'): 'diagnose-room',
    ('server', 'diagnose', 'player'): 'diagnose-player',
    ('server', 'diagnose', 'stuck'): 'diagnose-stuck',
    ('data', 'summary'): 'storagesummary',
    ('data', 'draftstats'): 'draftstats',
    ('data', 'openingstats'): 'openingstats',
    ('data', 'draftwins'): 'draftwins',
    ('data', 'signinmod'): 'signinmod',
    ('data', 'dewmod'): 'dewmod',
    ('data', 'rebuildstats'): 'rebuildstats',
    ('data', 'dewbackfill'): 'dewbackfill',
    ('data', 'legacydew'): 'legacydew',
    ('data', 'achievementbackfill'): 'achievementbackfill',
    ('data', 'cardsbackfill'): 'cardsbackfill',
    ('data', 'rating', 'season'): 'rating-season',
    ('data', 'rating', 'list'): 'rating-list',
    ('data', 'rating', 'rebuild'): 'rating-rebuild',
    ('data', 'storage', 'cleanup-old'): 'storage-cleanup-old',
    ('data', 'storage', 'cleanup-orphans'): 'storage-cleanup-orphans',
    ('data', 'storage', 'vacuum'): 'storage-vacuum',
    ('data', 'storage', 'community-list'): 'storage-community-list',
    ('data', 'storage', 'community-delete'): 'storage-community-delete',
    ('replay', 'list'): 'replaylist',
    ('replay', 'get'): 'replayget',
    ('replay', 'open'): 'replayopen',
    ('replay', 'export'): 'replayexport',
    ('replay', 'hold'): 'replayhold',
    ('replay', 'release'): 'replayrelease',
    # 运维快捷命令族：与 /server、/data、/moderation 下的同名功能等价
    ('room', 'list'): 'rooms',
    ('room', 'get'): 'roomget',
    ('room', 'players'): 'roomplayers',
    ('room', 'log'): 'roomlog',
    ('room', 'chat'): 'roomchat',
    ('room', 'state'): 'roomstate',
    ('room', 'skip'): 'skip',
    ('room', 'end'): 'endgame',
    ('room', 'set'): 'set',
    ('room', 'history'): 'history',
    ('card', 'add'): 'givecard',
    ('card', 'remove'): 'delcard',
    ('mod', 'list'): 'modlist',
    ('mod', 'loadout'): 'modloadout',
    ('rating', 'season'): 'rating-season',
    ('rating', 'list'): 'rating-list',
    ('rating', 'info'): 'rating-info',
    ('rating', 'set'): 'rating-set',
    ('rating', 'add'): 'rating-add',
    ('rating', 'snapshot'): 'rating-snapshot',
    ('rating', 'rebuild'): 'rating-rebuild',
    ('chat', 'broadcast'): 'broadcast',
    ('chat', 'lobby'): 'lobbychat',
    ('chat', 'mute'): 'mutechat',
    ('storage', 'summary'): 'storagesummary',
    ('storage', 'draftstats'): 'draftstat',
    ('storage', 'rebuildstats'): 'rebuildstats',
    ('storage', 'dewbackfill'): 'dewbackfill',
    ('storage', 'achievementbackfill'): 'achievementbackfill',
    ('report', 'suspicious'): 'suspicious',
    ('diagnose', 'server'): 'diagnose-server',
    ('diagnose', 'room'): 'diagnose-room',
    ('diagnose', 'player'): 'diagnose-player',
    ('diagnose', 'stuck'): 'diagnose-stuck',
}


def _install_admin_command_translations():
    for path, internal_command in ADMIN_COMMAND_DIRECT_TRANSLATIONS.items():
        node = ADMIN_COMMAND_TREE
        meta = None
        for part in path:
            meta = node.get(part) if isinstance(node, dict) else None
            if not meta:
                raise RuntimeError(f'admin command translation has no help node: {" ".join(path)}')
            node = meta.get('children', {})
        meta['internal_parts'] = list(internal_command) if isinstance(internal_command, (tuple, list)) else [internal_command]

    def install_story_leaves(children, path=()):
        for name, meta in children.items():
            current = (*path, name)
            nested = meta.get('children', {}) or {}
            if nested:
                install_story_leaves(nested, current)
            else:
                meta['internal_parts'] = ['storyadmin', *current]

    install_story_leaves(ADMIN_COMMAND_TREE['story']['children'])


_install_admin_command_translations()


def _usage_for_command(command_path):
    node = ADMIN_COMMAND_TREE
    current = None
    for part in command_path:
        current = node.get(part) if isinstance(node, dict) else None
        if not current:
            return ''
        node = current.get('children', {})
    return (current or {}).get('usage', '')


def render_admin_help(parts=None):
    parts = [str(p or '').lower() for p in (parts or []) if str(p or '').strip()]
    if not parts:
        lines = ['可用一级命令：']
        for name, meta in ADMIN_COMMAND_TREE.items():
            if meta.get('hidden'):
                continue
            lines.append(f"/{name:<8} {meta.get('summary', '')}")
        lines.append('')
        lines.append('运维快捷命令：/room /chat /card /mod /rating /report /diagnose /storage')
        lines.append('（与 /server、/data、/moderation 下的同名功能等价，用法见 /help <命令>）')
        lines.append('')
        lines.append('输入 /help <命令> 逐级查看子命令，例如：/help game player')
        return '\n'.join(lines)
    visible_roots = {name: meta for name, meta in ADMIN_COMMAND_TREE.items() if not meta.get('hidden')}
    first = parts[0]
    # 显式查询允许命中隐藏命令（帮助列表不展示，但 /help <名字> 可查用法）
    meta = ADMIN_COMMAND_TREE.get(first)
    if meta is None:
        suggestion = difflib.get_close_matches(first, visible_roots.keys(), n=1)
        extra = f"\n你是不是想输入：/{suggestion[0]}" if suggestion else ''
        return f"未知命令：/{first}{extra}"
    path = [first]
    for token in parts[1:]:
        children = meta.get('children', {})
        child = children.get(token)
        if not child:
            visible_children = [name for name, item in children.items() if not item.get('hidden')]
            suggestion = difflib.get_close_matches(token, visible_children, n=1)
            extra = f"\n你是不是想输入：/{' '.join(path + [suggestion[0]])}" if suggestion else ''
            return f"未知子命令：/{' '.join(path + [token])}{extra}"
        meta = child
        path.append(token)
    command_path = ' '.join(path)
    lines = [f"/{command_path} - {meta.get('summary', '')}", '', f"用法：/{meta.get('usage', command_path)}"]
    if meta.get('hidden'):
        lines.extend(['（该命令为隐藏/兼容命令，不出现在帮助列表中）'])
    children = {name: item for name, item in meta.get('children', {}).items() if not item.get('hidden')}
    if children:
        lines.extend(['', '子命令：'])
        for name, child in children.items():
            lines.append(f"  {name:<12} {child.get('summary', '')}")
        lines.extend(['', f"输入 /help {command_path} <子命令> 继续查看。"])
    return '\n'.join(lines)


def command_error(command, pointer=0, expected='', kind='参数错误'):
    caret = ' ' * max(0, pointer) + '^'
    usage = f'\n用法：/{expected}' if expected else ''
    return f'{kind}\n{command}\n{caret}{usage}'


def unknown_command_error(command, cmd):
    public_commands = [name for name, meta in ADMIN_COMMAND_TREE.items() if not meta.get('hidden')]
    suggestion = difflib.get_close_matches(cmd, public_commands, n=1)
    extra = f'\n你是不是想输入：/{suggestion[0]}' if suggestion else ''
    return f'未知命令：/{cmd}{extra}\n输入 /help 查看可用命令。'


# —— 控制台结构化输出（2026-10-04）——
# 涂色语义 kind 与客户端 .console-token.* 类名对应：
#   cmd 命令路径 / player 玩家名 / rank 段位 / num 数值 / id 账号ID /
#   ok 成功 / err 错误 / warn 警告 / muted 弱化
def console_out(*chunks):
    """接受 str（无语义）或 (文本, kind) 元组，返回
    {'output': 纯文本, 'output_segments': [{'text','kind'}, ...]}。
    处理器用 **console_out(...) 展开进返回 dict；客户端优先渲染 segments，
    旧客户端/无 segments 时回退纯文本正则涂色。"""
    segments = []
    for chunk in chunks:
        if isinstance(chunk, tuple):
            text, kind = chunk
            segments.append({'text': str(text), 'kind': str(kind or '')})
        else:
            segments.append({'text': str(chunk), 'kind': ''})
    return {
        'output': ''.join(segment['text'] for segment in segments),
        'output_segments': segments,
    }


def redact_admin_command_line(line):
    raw = str(line or '').strip()
    try:
        parts = shlex.split(raw[1:].lstrip() if raw.startswith('/') else raw)
    except ValueError:
        parts = []
    if len(parts) >= 3 and parts[0].lower() == 'account' and parts[1].lower() == 'password':
        prefix = f"{'/' if raw.startswith('/') else ''}account password {shlex.quote(parts[2])}"
        return f'{prefix} ********'
    return raw[:1000]


def admin_console_command_tokens(line):
    raw = str(line or '').strip()
    if raw.startswith('/'):
        raw = raw[1:].lstrip()
    try:
        return [str(part).lower() for part in shlex.split(raw)]
    except ValueError:
        return raw.lower().split()


def admin_console_command_runs_in_background(line):
    parts = admin_console_command_tokens(line)
    path = tuple(parts[:3])
    if path[:2] in {
        ('server', 'pull'),
        ('replay', 'export'),
        ('data', 'draftwins'),
        ('data', 'rebuildstats'),
        ('data', 'dewbackfill'),
        ('data', 'achievementbackfill'),
        ('data', 'cardsbackfill'),
    }:
        return True
    return path in {
        ('data', 'rating', 'rebuild'),
        ('data', 'storage', 'cleanup-old'),
        ('data', 'storage', 'cleanup-orphans'),
        ('data', 'storage', 'vacuum'),
        ('data', 'storage', 'community-delete'),
    }


def _quote_admin_parts(parts):
    return ' '.join(shlex.quote(str(part)) for part in parts if str(part) != '')


def _translate_structured_admin_command(parts):
    if not parts:
        return None, None
    cmd = parts[0].lower()
    meta = ADMIN_COMMAND_TREE.get(cmd)
    if not meta or meta.get('hidden') or cmd == 'help':
        return None, None
    sub = parts[1].lower() if len(parts) > 1 else ''
    if not sub:
        return None, render_admin_help([cmd])
    if cmd == 'story':
        return _quote_admin_parts(['storyadmin', *parts[1:]]), None
    if cmd == 'game' and sub == 'player':
        rest = parts[2:]
        if len(rest) < 3:
            return None, render_admin_help(['game', 'player'])
        room_id, player_index, domain = rest[0], rest[1], str(rest[2]).lower()
        args = rest[3:]
        if domain == 'info':
            return _quote_admin_parts(['gameplayerinfo', room_id, player_index]), None
        if domain == 'resource' and args:
            action = str(args[0]).lower()
            if action == 'set':
                return _quote_admin_parts(['set', room_id, player_index, *args[1:]]), None
            if action == 'add':
                return _quote_admin_parts(['resourceadd', room_id, player_index, *args[1:]]), None
        if domain == 'status':
            return _quote_admin_parts(['gamestatus', room_id, player_index, *args]), None
        if domain == 'card' and args:
            action = str(args[0]).lower()
            if action == 'add':
                return _quote_admin_parts(['givecard', room_id, player_index, *args[1:]]), None
            if action == 'remove':
                return _quote_admin_parts(['delcard', room_id, player_index, *args[1:]]), None
            if action == 'list':
                return _quote_admin_parts(['gamecardlist', room_id, player_index, *args[1:]]), None
        return None, render_admin_help(['game', 'player'])

    node = meta
    path = [cmd]
    index = 1
    while index < len(parts):
        token = str(parts[index]).lower()
        child = (node.get('children', {}) or {}).get(token)
        if not child or child.get('hidden'):
            break
        node = child
        path.append(token)
        index += 1
    internal_parts = list(node.get('internal_parts') or [])
    if internal_parts:
        return _quote_admin_parts([*internal_parts, *parts[index:]]), None
    if index < len(parts):
        return None, render_admin_help([*path, str(parts[index]).lower()])
    return None, render_admin_help(path)
