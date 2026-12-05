"""怪物危险度标注（来源：「11 爬塔怪物设计改版」表里的（轻度/重度）危险）。

结构：`DANGER[enemy_id] = {"moves": {index: {...}}, "traits": {...}, "initial": [...]}`。
`moves[i]["scope"] == "action"` 表示这条危险属于整个行动（图标放在出招提示最末端），
`scope == "effect"` 表示只属于其中某个效果（图标作为该效果的背景），`statuses` 指明是哪些状态。
"""

from typing import Any, Dict

DANGER: Dict[str, Dict[str, Any]] = (
{'worker_ant': {'moves': {2: {'level': 'light', 'scope': 'effect', 'statuses': ['power']}}},
 'centipede': {'traits': {'adjacent': 'light'}},
 'avocado': {'traits': {'swell': 'light'}},
 'spider_yoba': {'moves': {2: {'level': 'heavy', 'scope': 'action', 'statuses': []}},
                 'traits': {'enrage': 'light'}},
 'ant_queen': {'moves': {3: {'level': 'heavy', 'scope': 'effect', 'statuses': ['power']}},
               'traits': {'for_the_queen': 'heavy', 'loyalty': 'heavy'}},
 'hive': {'traits': {'rage': 'heavy', 'nourish': 'light'}},
 'termite_soldier': {'moves': {3: {'level': 'light', 'scope': 'action', 'statuses': []}},
                     'traits': {'psionic_connection': 'light'}},
 'termite_worker': {'moves': {2: {'level': 'light', 'scope': 'effect', 'statuses': ['power']},
                              3: {'level': 'light', 'scope': 'action', 'statuses': []}},
                    'traits': {'psionic_connection': 'light'}},
 'termite_overmind': {'moves': {0: {'level': 'light',
                                    'scope': 'effect',
                                    'statuses': ['blockade']},
                                2: {'level': 'light', 'scope': 'action', 'statuses': []}},
                      'traits': {'psionic_connection': 'light'}},
 'leafbug': {'traits': {'sturdy': 'light'}},
 'jungle_firefly': {'moves': {0: {'level': 'light',
                                  'scope': 'effect',
                                  'statuses': ['reflection', 'bulb']}}},
 'jungle_fly': {'traits': {'stress_response': 'light'}},
 'spider_cave': {'traits': {'summon_after_death': 'light'}},
 'stick': {'traits': {'light': 'light'}},
 'termite_mound': {'traits': {'psionic_binding': 'heavy', 'nest_instinct': 'light'}},
 'magic_firefly': {'initial': [{'level': 'light', 'text': '7/9层[魔法护盾]'}]},
 'mechanical_flower': {'traits': {'machine_learning': 'light',
                                  'mechanical_track': 'heavy',
                                  'recycle': 'light',
                                  'electronic_shield': 'light'}},
 'mechanical_spider': {'traits': {'electric_web': 'light'}},
 'mechanical_crab': {'traits': {'super_beam': 'heavy'}},
 'reconstructor_enemy': {'moves': {3: {'level': 'heavy',
                                       'scope': 'effect',
                                       'statuses': ['fragment']},
                                   4: {'level': 'heavy',
                                       'scope': 'effect',
                                       'statuses': ['fragment']}},
                         'traits': {'reconstruct': 'light'}},
 'mechanical_wasp': {'moves': {3: {'level': 'light',
                                   'scope': 'effect',
                                   'statuses': ['power']}}},
 'mechanical_missile': {'moves': {1: {'level': 'heavy', 'scope': 'action', 'statuses': []}}},
 'mechanical_rat': {'traits': {'hiding': 'light'}},
 'chimney': {'traits': {'summon_when_hurt': 'heavy', 'deflagrate': 'light'}}}
)


def danger_for(enemy_id: str) -> Dict[str, Any]:
    return DANGER.get(str(enemy_id or ""), {})


def move_danger(enemy_id: str, index: int) -> Dict[str, Any]:
    return dict(danger_for(enemy_id).get("moves", {}).get(int(index)) or {})
