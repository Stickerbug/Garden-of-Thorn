"""爬塔卡牌改版（2026-12-03）的运行时效果表。

数据分三层：
- `gtn/content/story/card_catalog_v2.py`：96 张卡的名字、费用、类型、稀有度、文案、闪击阈值（人类可读，来自策划表）；
- 本模块 `RUNTIME`：这些文案对应的引擎效果（机器可读），一卡一条；
- 引擎：`_card_values()` 把 `upgrade` 覆盖到基础值上，因此升级档只写差异键。

还没有引擎原语的卡集中在 `PENDING`，写明缺什么；`build_cards()` 会把三层拼成
`STORY_CARDS` 同形状的字典（键 = 卡 id），由内容装载方按版本开关决定是否启用。
"""

from typing import Any, Dict, List

from gtn.content.story.card_catalog_v2 import CARDS, CARDS_BY_ID
from gtn.content.story.story_content import STORY_TAGS


def _damage(amount: int, hits: int = 1) -> Dict[str, Any]:
    effect: Dict[str, Any] = {"type": "damage", "amount": amount}
    if hits != 1:
        effect["hits"] = hits
    return effect


def _shield(amount: int) -> Dict[str, Any]:
    return {"type": "gain_shield", "amount": amount}


def _draw(amount: int) -> Dict[str, Any]:
    return {"type": "draw", "amount": amount}


def _power(amount: int) -> Dict[str, Any]:
    return {"type": "power", "amount": amount}


def _self_status(status: str, amount: int) -> Dict[str, Any]:
    return {"type": "status_self", "status": status, "amount": amount}


def _enemy_status(status: str, amount: int) -> Dict[str, Any]:
    return {"type": "status", "status": status, "amount": amount}


def _elixir(amount: int) -> Dict[str, Any]:
    return {"type": "elixir", "amount": amount}



RUNTIME: Dict[str, Dict[str, Any]] = {'basic': {'target': 'enemy',
           'effects': [{'type': 'damage', 'amount': 6}],
           'upgrade': {'effects': [{'type': 'damage', 'amount': 9}]}},
 'double_basic': {'target': 'enemy',
                  'effects': [{'type': 'damage', 'amount': 15}],
                  'upgrade': {'effects': [{'type': 'damage', 'amount': 20}]}},
 'rose': {'target': 'self',
          'effects': [{'type': 'gain_shield', 'amount': 5}],
          'upgrade': {'effects': [{'type': 'gain_shield', 'amount': 8}]}},
 'double_rose': {'target': 'self',
                 'effects': [{'type': 'gain_shield', 'amount': 12}],
                 'upgrade': {'effects': [{'type': 'gain_shield', 'amount': 15}]}},
 'bone': {'target': 'enemy',
          'effects': [{'type': 'damage', 'amount': 11}, {'type': 'gain_shield', 'amount': 11}],
          'upgrade': {'effects': [{'type': 'damage', 'amount': 14},
                                  {'type': 'gain_shield', 'amount': 14}]}},
 'bur': {'target': 'enemy',
         'effects': [{'type': 'damage', 'amount': 6, 'hits': 2},
                     {'type': 'status', 'status': 'vulnerable', 'amount': 1}],
         'upgrade': {'effects': [{'type': 'damage', 'amount': 8, 'hits': 2},
                                 {'type': 'status', 'status': 'vulnerable', 'amount': 2}]}},
 'torch': {'target': 'enemy',
           'effects': [{'type': 'damage', 'amount': 7},
                       {'type': 'active_discard', 'amount': 1},
                       {'type': 'draw', 'amount': 1}],
           'upgrade': {'effects': [{'type': 'damage', 'amount': 10},
                                   {'type': 'active_discard', 'amount': 1},
                                   {'type': 'draw', 'amount': 2}]}},
 'rock': {'target': 'enemy',
          'effects': [{'type': 'damage', 'amount': 7},
                      {'type': 'status', 'status': 'weak', 'amount': 1}],
          'upgrade': {'effects': [{'type': 'damage', 'amount': 7},
                                  {'type': 'status', 'status': 'weak', 'amount': 1},
                                  {'type': 'status', 'status': 'temporary_power', 'amount': -2}]}},
 'sand': {'target': 'enemy',
          'effects': [{'type': 'damage', 'amount': 2, 'hits': 5}],
          'upgrade': {'effects': [{'type': 'damage', 'amount': 2, 'hits': 7}]}},
 'stinger': {'target': 'enemy',
             'effects': [{'type': 'damage', 'amount': 32}],
             'upgrade': {'effects': [{'type': 'damage', 'amount': 44}]}},
 'acid': {'target': 'enemy',
          'effects': [{'type': 'damage', 'amount': 11},
                      {'type': 'random_active_discard', 'amount': 1}],
          'upgrade': {'effects': [{'type': 'damage', 'amount': 15},
                                  {'type': 'random_active_discard', 'amount': 1}]}},
 'dust': {'target': 'enemy',
          'effects': [{'type': 'damage', 'amount': 5}, {'type': 'gain_shield', 'amount': 5}],
          'upgrade': {'effects': [{'type': 'damage', 'amount': 7},
                                  {'type': 'gain_shield', 'amount': 7}]}},
 'missile': {'target': 'enemy',
             'effects': [{'type': 'damage', 'amount': 6}, {'type': 'draw', 'amount': 2}],
             'upgrade': {'effects': [{'type': 'damage', 'amount': 6},
                                     {'type': 'draw', 'amount': 3}]}},
 'cutter': {'target': 'enemy',
            'effects': [{'type': 'damage_from_shield', 'amount': 1}],
            'upgrade': {'effects': [{'type': 'damage_from_shield', 'amount': 2}]}},
 'leaf': {'target': 'self',
          'effects': [{'type': 'gain_shield', 'amount': 6}],
          'upgrade': {'effects': [{'type': 'gain_shield', 'amount': 6},
                                  {'type': 'status_self', 'status': 'endurance', 'amount': 2}]}},
 'jelly': {'target': 'enemy',
           'effects': [{'type': 'damage', 'amount': 26},
                       {'type': 'status_self', 'status': 'attack_blocked', 'amount': 1}],
           'upgrade': {'effects': [{'type': 'damage', 'amount': 32},
                                   {'type': 'status_self',
                                    'status': 'attack_blocked',
                                    'amount': 1}]}},
 'fries': {'target': 'self',
           'effects': [{'type': 'gain_shield', 'amount': 22},
                       {'type': 'active_discard', 'amount': 2}],
           'upgrade': {'effects': [{'type': 'gain_shield', 'amount': 26},
                                   {'type': 'active_discard', 'amount': 2},
                                   {'type': 'draw', 'amount': 2}]}},
 'moon_rock': {'target': 'self',
               'effects': [{'type': 'gain_shield', 'amount': 30},
                           {'type': 'status_self', 'status': 'power', 'amount': -1}],
               'upgrade': {'effects': [{'type': 'gain_shield', 'amount': 35},
                                       {'type': 'status_self', 'status': 'power', 'amount': -1}]}},
 'magic_crystal_leaf': {'target': 'self',
                        'effects': [{'type': 'power', 'amount': 3}],
                        'upgrade': {'effects': [{'type': 'power', 'amount': 5}]}},
 'dna': {'target': 'self',
         'effects': [{'type': 'status_self', 'status': 'endurance', 'amount': 2}],
         'upgrade': {'effects': [{'type': 'status_self', 'status': 'endurance', 'amount': 3}]}},
 'sunflower': {'target': 'self',
               'effects': [{'type': 'gain_shield', 'amount': 14}],
               'upgrade': {'effects': [{'type': 'gain_shield', 'amount': 20}]}},
 'feather': {'target': 'self',
             'effects': [{'type': 'draw', 'amount': 2}],
             'upgrade': {'effects': [{'type': 'draw', 'amount': 3}]}},
 'bubble': {'target': 'self',
            'effects': [{'type': 'draw', 'amount': 3}],
            'upgrade': {'effects': [{'type': 'draw', 'amount': 4}]}},
 'magic_bubble': {'target': 'self',
                  'effects': [{'type': 'draw_to_limit'}],
                  'upgrade': {'cost_e': 0, 'effects': [{'type': 'draw_to_limit'}]}},
 'coffee': {'target': 'self',
            'effects': [{'type': 'elixir', 'amount': 4}],
            'upgrade': {'cost_e': 1, 'effects': [{'type': 'elixir', 'amount': 5}]}},
 'ice': {'target': 'self',
         'effects': [{'type': 'decaying_shield', 'amount': 13, 'decay': 5}],
         'upgrade': {'effects': [{'type': 'decaying_shield', 'amount': 16, 'decay': 5}]}},
 'antibody': {'target': 'enemy',
              'effects': [{'type': 'status', 'status': 'vulnerable', 'amount': 2},
                          {'type': 'draw_target_status', 'status': 'vulnerable'}],
              'upgrade': {'effects': [{'type': 'status', 'status': 'vulnerable', 'amount': 3},
                                      {'type': 'draw_target_status', 'status': 'vulnerable'}]}},
 'magic_bur': {'target': 'self',
               'effects': [{'type': 'power', 'amount': 1},
                           {'type': 'shield_with_power', 'amount': 5},
                           {'type': 'shield_with_power', 'amount': 0}],
               'upgrade': {'effects': [{'type': 'power', 'amount': 2},
                                       {'type': 'shield_with_power', 'amount': 5},
                                       {'type': 'shield_with_power', 'amount': 0}]}},
 'light': {'target': 'enemy',
           'effects': [{'type': 'damage', 'amount': 3, 'hits': 2},
                       {'type': 'create_draw_top_copies', 'amount': 1, 'force_void': True}],
           'upgrade': {'effects': [{'type': 'damage', 'amount': 3, 'hits': 3},
                                   {'type': 'create_draw_top_copies',
                                    'amount': 1,
                                    'force_void': True}]}},
 'glass': {'target': 'enemy',
           'effects': [{'type': 'damage', 'amount': 4}, {'type': 'delayed_copy'}],
           'upgrade': {'effects': [{'type': 'damage', 'amount': 6}, {'type': 'delayed_copy'}]}},
 'amulet': {'target': 'enemy',
            'effects': [{'type': 'damage', 'amount': 16},
                        {'type': 'active_discard', 'amount': 1},
                        {'type': 'power', 'amount': 1}],
            'upgrade': {'effects': [{'type': 'damage', 'amount': 21},
                                    {'type': 'active_discard', 'amount': 1},
                                    {'type': 'power', 'amount': 1}]}},
 'puppeter': {'target': 'self',
              'effects': [{'type': 'draw', 'amount': 3}, {'type': 'next_turn_draw', 'amount': -2}],
              'upgrade': {'effects': [{'type': 'draw', 'amount': 3},
                                      {'type': 'next_turn_draw', 'amount': -1}]}},
 'cogwhell': {'target': 'self',
              'effects': [{'type': 'draw', 'amount': 2},
                          {'type': 'draw_attack_power', 'amount': 3}],
              'upgrade': {'effects': [{'type': 'draw', 'amount': 3},
                                      {'type': 'draw_attack_power', 'amount': 3}]}},
 'antler': {'target': 'enemy',
            'effects': [{'type': 'damage_per_status', 'amount': 7, 'base_hits': 1}],
            'upgrade': {'effects': [{'type': 'damage_per_status', 'amount': 10, 'base_hits': 1}]}},
 'magic_trident': {'target': 'enemy',
                   'effects': [{'type': 'damage_per_active_discard', 'amount': 13}],
                   'upgrade': {'effects': [{'type': 'damage_per_active_discard', 'amount': 19}]}},
 'water_drop': {'target': 'self',
                'effects': [{'type': 'draw', 'amount': 2},
                            {'type': 'grant_flash_bonus', 'amount': 3}],
                'upgrade': {'effects': [{'type': 'draw', 'amount': 2},
                                        {'type': 'grant_flash_bonus', 'amount': 5}]}},
 'shell': {'target': 'self',
           'effects': [{'type': 'equipment', 'script': 'start_shield', 'amount': 7}],
           'upgrade': {'effects': [{'type': 'equipment', 'script': 'start_shield', 'amount': 10}]}},
 'crystal_leaf': {'target': 'self',
                  'effects': [{'type': 'equipment', 'script': 'start_power', 'amount': 2}],
                  'upgrade': {'effects': [{'type': 'equipment',
                                           'script': 'start_power',
                                           'amount': 3}]}},
 'pearl': {'target': 'self',
           'effects': [{'type': 'equipment', 'script': 'pearl', 'amount': 5}],
           'upgrade': {'effects': [{'type': 'equipment', 'script': 'pearl', 'amount': 7}]}},
 'magic_pearl': {'target': 'self',
                 'effects': [{'type': 'equipment', 'script': 'magic_pearl', 'amount': 3}],
                 'upgrade': {'effects': [{'type': 'equipment',
                                          'script': 'magic_pearl',
                                          'amount': 5}]}},
 'dead_branch': {'target': 'self',
                 'effects': [{'type': 'equipment', 'script': 'dead_branch', 'amount': 1}],
                 'upgrade': {'cost_e': 0,
                             'effects': [{'type': 'equipment',
                                          'script': 'dead_branch',
                                          'amount': 1}]}},
 'silk_thread': {'target': 'self',
                 'effects': [{'type': 'equipment', 'script': 'silk_thread', 'amount': 1}],
                 'upgrade': {'cost_e': 0,
                             'effects': [{'type': 'equipment',
                                          'script': 'silk_thread',
                                          'amount': 1}]}},
 'pig_iron': {'target': 'self',
              'effects': [{'type': 'equipment', 'script': 'pig_iron', 'amount': 2}],
              'upgrade': {'cost_e': 0,
                          'effects': [{'type': 'equipment', 'script': 'pig_iron', 'amount': 2}]}},
 'azalea': {'target': 'self',
            'effects': [{'type': 'gain_shield', 'amount': 11},
                        {'type': 'equipment', 'script': 'azalea5', 'amount': 5}],
            'upgrade': {'effects': [{'type': 'gain_shield', 'amount': 14},
                                    {'type': 'equipment', 'script': 'azalea6', 'amount': 6}]}},
 'chilly': {'target': 'self',
            'effects': [{'type': 'draw', 'amount': 1}],
            'upgrade': {'effects': [{'type': 'draw', 'amount': 1}]}},
 'yin_yang': {'target': 'self',
              'effects': [{'type': 'shuffle_hand_redraw', 'amount': 1}],
              'upgrade': {'effects': [{'type': 'shuffle_hand_redraw', 'amount': 2}]}},
 'fusion': {'target': 'self',
            'effects': [{'type': 'next_attack_multiplier', 'amount': 2}],
            'upgrade': {'effects': [{'type': 'next_attack_multiplier', 'amount': 3}]}},
 'fission': {'target': 'self',
             'effects': [{'type': 'next_skill_repeats', 'amount': 2}],
             'upgrade': {'effects': [{'type': 'next_skill_repeats', 'amount': 3}]}},
 'pyrite': {'target': 'self',
            'effects': [{'type': 'elixir', 'amount': 3},
                        {'type': 'random_active_discard', 'amount': 2}],
            'upgrade': {'effects': [{'type': 'elixir', 'amount': 3},
                                    {'type': 'active_discard', 'amount': 2}]}},
 'seed': {'target': 'self',
          'effects': [{'type': 'elixir', 'amount': 2}, {'type': 'self_swift', 'amount': 1}],
          'upgrade': {'cost_e': 2,
                      'effects': [{'type': 'elixir', 'amount': 2},
                                  {'type': 'self_swift', 'amount': 1}]}},
 'salt': {'target': 'self',
          'effects': [{'type': 'gain_shield', 'amount': 3}, {'type': 'salt', 'amount': 1}],
          'upgrade': {'effects': [{'type': 'gain_shield', 'amount': 3},
                                  {'type': 'salt', 'amount': 2}]}},
 'bamboo': {'target': 'enemy',
            'effects': [{'type': 'damage', 'amount': 8},
                        {'type': 'permanent_damage_growth', 'amount': 4}],
            'upgrade': {'effects': [{'type': 'damage', 'amount': 11},
                                    {'type': 'permanent_damage_growth', 'amount': 5}]}},
 'corn': {'target': 'enemy',
          'effects': [{'type': 'damage', 'amount': 12}],
          'upgrade': {'effects': [{'type': 'damage', 'amount': 12}]}},
 'redemption_money': {'target': 'self',
                      'effects': [{'type': 'health_loss', 'amount': 5},
                                  {'type': 'recover_exiled', 'amount': 1}],
                      'upgrade': {'effects': [{'type': 'health_loss', 'amount': 2},
                                              {'type': 'recover_exiled', 'amount': 1}]}},
 'antennae': {'target': 'self',
              'effects': [{'type': 'inspect_draw_choose', 'amount': 5, 'choose': 2}],
              'upgrade': {'effects': [{'type': 'inspect_draw_choose', 'amount': 6, 'choose': 3}]}},
 'mimic': {'target': 'self',
           'effects': [{'type': 'copy_hand_card', 'amount': 1, 'swift': 1}],
           'upgrade': {'effects': [{'type': 'copy_hand_card', 'amount': 1, 'swift': 99}]}},
 'chromosome': {'target': 'self',
                'effects': [{'type': 'gain_shield', 'amount': 4},
                            {'type': 'retrieve_from_piles', 'amount': 1}],
                'upgrade': {'cost_e': 1,
                            'effects': [{'type': 'gain_shield', 'amount': 4},
                                        {'type': 'retrieve_from_piles', 'amount': 1}]}},
 'magic_acid': {'target': 'self',
                'effects': [{'type': 'active_discard_all'}],
                'upgrade': {'effects': [{'type': 'active_discard_all'},
                                        {'type': 'active_discard_all'}]}},
 'powder': {'target': 'self',
            'effects': [{'type': 'equipment', 'script': 'turn_elixir', 'amount': 2}],
            'upgrade': {'effects': [{'type': 'equipment', 'script': 'turn_elixir', 'amount': 3}]}},
 'magic_assembler': {'target': 'self',
                     'effects': [{'type': 'equipment',
                                  'script': 'start_random_bloom',
                                  'amount': 1}],
                     'upgrade': {'effects': [{'type': 'equipment',
                                              'script': 'start_random_bloom',
                                              'amount': 1,
                                              'upgraded': True}]}},
 'sponge': {'target': 'self', 'effects': [{'type': 'equipment', 'script': 'sponge', 'amount': 1}]},
 'disc': {'target': 'self', 'effects': [{'type': 'temporary_effect', 'script': 'disc_active'}]},
 'cotton': {'target': 'self',
            'effects': [{'type': 'gain_shield', 'amount': 10},
                        {'type': 'swift_all_hand', 'amount': 1}],
            'upgrade': {'cost_e': 1,
                        'effects': [{'type': 'gain_shield', 'amount': 10},
                                    {'type': 'swift_all_hand', 'amount': 1}]}},
 'rice': {'target': 'enemy',
          'effects': [{'type': 'damage', 'amount': 7}, {'type': 'self_to_draw_top'}],
          'upgrade': {'effects': [{'type': 'damage', 'amount': 11}, {'type': 'self_to_draw_top'}]}},
 'trident': {'target': 'self',
             'effects': [{'type': 'equipment',
                          'script': 'draw_power_every',
                          'amount': 1,
                          'every': 5}],
             'upgrade': {'effects': [{'type': 'equipment',
                                      'script': 'draw_power_every',
                                      'amount': 1,
                                      'every': 4}]}},
 'magic_shell': {'target': 'self',
                 'effects': [{'type': 'grant_draw_shield', 'amount': 2},
                             {'type': 'draw', 'amount': 3}],
                 'upgrade': {'effects': [{'type': 'grant_draw_shield', 'amount': 2},
                                         {'type': 'draw', 'amount': 4}]}},
 'rmb': {'target': 'self',
         'effects': [{'type': 'equipment', 'script': 'combat_end_gold', 'amount': 25}],
         'upgrade': {'effects': [{'type': 'equipment',
                                  'script': 'combat_end_gold',
                                  'amount': 35}]}},
 'mark': {'target': 'enemy',
          'effects': [{'type': 'status', 'status': 'stun', 'amount': 1}],
          'upgrade': {'cost_e': 2, 'effects': [{'type': 'status', 'status': 'stun', 'amount': 1}]}},
 'triangle': {'target': 'enemy',
              'effects': [{'type': 'damage', 'amount': 12},
                          {'type': 'conditional_power', 'amount': 1, 'bonus': 1, 'threshold': 4}],
              'upgrade': {'effects': [{'type': 'damage', 'amount': 12},
                                      {'type': 'conditional_power',
                                       'amount': 2,
                                       'bonus': 1,
                                       'threshold': 4}]}},
 'fragment': {'target': 'self',
              'effects': [{'type': 'active_discard', 'amount': 1, 'exact': True}],
              'upgrade': {'effects': [{'type': 'active_discard', 'amount': 1, 'exact': True}]}},
 'chloroplast': {'target': 'self',
                 'effects': [{'type': 'gain_shield', 'amount': 8},
                             {'type': 'copy_self_to_draw_pile'}],
                 'upgrade': {'effects': [{'type': 'gain_shield', 'amount': 9},
                                         {'type': 'copy_self_to_draw_pile'}]}},
 'beeswax': {'target': 'self',
             'effects': [{'type': 'shield_with_power_and_endurance', 'amount': 13}],
             'upgrade': {'effects': [{'type': 'shield_with_power_and_endurance',
                                      'amount': 13,
                                      'double': True}]}},
 'rna': {'target': 'self',
         'effects': [{'type': 'equipment', 'script': 'rna_debuff_shield', 'amount': 4}],
         'upgrade': {'effects': [{'type': 'equipment',
                                  'script': 'rna_debuff_shield',
                                  'amount': 6}]}},
 'nuke': {'target': 'enemy',
          'effects': [{'type': 'damage', 'amount': 18},
                      {'type': 'copy_self_to_hand_penalty', 'power': 6, 'swift': 1}],
          'upgrade': {'effects': [{'type': 'damage', 'amount': 21},
                                  {'type': 'copy_self_to_hand_penalty', 'power': 6, 'swift': 1}]}},
 'magic_torch': {'target': 'self',
                 'effects': [{'type': 'discard_all_for_shield', 'amount': 7, 'draw': 2}],
                 'upgrade': {'effects': [{'type': 'discard_all_for_shield',
                                          'amount': 9,
                                          'draw': 3}]}},
 'golden_leaf': {'target': 'enemy',
                 'effects': [{'type': 'damage', 'amount': 6}, {'type': 'draw', 'amount': 1}],
                 'upgrade': {'effects': [{'type': 'damage', 'amount': 9},
                                         {'type': 'draw', 'amount': 1}]}},
 'lightning': {'target': 'enemy',
               'effects': [{'type': 'damage', 'amount': 4, 'hits': 3}],
               'upgrade': {'effects': [{'type': 'damage', 'amount': 4, 'hits': 4}]}},
 'brick': {'target': 'enemy',
           'effects': [{'type': 'damage', 'amount': 13}],
           'upgrade': {'effects': [{'type': 'damage', 'amount': 13}]}},
 'iron_shard': {'target': 'enemy',
                'effects': [{'type': 'damage', 'amount': 6}],
                'upgrade': {'effects': [{'type': 'damage', 'amount': 6}]}},
 'nail': {'target': 'self',
          'effects': [{'type': 'gain_power', 'amount': 5, 'power': 'temporary'}],
          'upgrade': {'effects': [{'type': 'gain_power', 'amount': 8, 'power': 'temporary'}]}},
 'vine': {'target': 'self',
          'effects': [{'type': 'gain_shield', 'amount': 8}],
          'upgrade': {'effects': [{'type': 'gain_shield', 'amount': 10}]}},
 'enchanted_amulet': {'target': 'enemy',
                      'effects': [{'type': 'damage', 'amount': 20},
                                  {'type': 'active_discard', 'amount': 3},
                                  {'type': 'draw_and_power_from_selected'}],
                      'upgrade': {'effects': [{'type': 'damage', 'amount': 25},
                                              {'type': 'active_discard', 'amount': 4},
                                              {'type': 'draw_and_power_from_selected'}]}},
 'heavy': {'target': 'enemy',
           'effects': [{'type': 'damage', 'amount': 32, 'power_scale': 6}],
           'upgrade': {'effects': [{'type': 'damage', 'amount': 36, 'power_scale': 8}]}},
 'maple': {'target': 'enemy',
           'effects': [{'type': 'damage', 'amount': 7},
                       {'type': 'random_damage_per_discards',
                        'amount': 7,
                        'divisor': 2,
                        'max_hits': 5}],
           'upgrade': {'effects': [{'type': 'damage', 'amount': 9},
                                   {'type': 'random_damage_per_discards',
                                    'amount': 9,
                                    'divisor': 2,
                                    'max_hits': 7}]}},
 'daisy': {'target': 'enemy',
           'effects': [{'type': 'damage', 'amount': 9}],
           'upgrade': {'effects': [{'type': 'damage', 'amount': 9}]}},
 'nitro': {'target': 'enemy',
           'effects': [{'type': 'damage', 'amount': 14},
                       {'type': 'immediate_extra_turn', 'amount': 2}],
           'upgrade': {'effects': [{'type': 'damage', 'amount': 18},
                                   {'type': 'immediate_extra_turn', 'amount': 1}]}},
 'magic_feather': {'target': 'self',
                   'effects': [{'type': 'elixir_from_hand', 'amount': 1}, {'type': 'cannot_draw'}],
                   'upgrade': {'effects': [{'type': 'elixir_from_hand', 'amount': 1}]}},
 'saw_blade': {'target': 'enemy',
               'effects': [{'type': 'damage', 'amount': 16}],
               'upgrade': {'effects': [{'type': 'damage', 'amount': 21}]}},
 'wind': {'target': 'self', 'effects': [], 'upgrade': {'effects': []}},
 'prism_stone': {'target': 'enemy',
                 'effects': [{'type': 'damage', 'amount': 3}],
                 'upgrade': {'effects': [{'type': 'damage', 'amount': 3}]}},
 'soul_splitter': {'target': 'self',
                   'effects': [{'type': 'equipment', 'script': 'soul_splitter', 'amount': 1}],
                   'upgrade': {'effects': [{'type': 'equipment',
                                            'script': 'soul_splitter',
                                            'amount': 2}]}},
 'ankh': {'target': 'self',
          'effects': [{'type': 'replay_last_turn_cards', 'amount': 2}],
          'upgrade': {'effects': [{'type': 'replay_last_turn_cards', 'amount': 3}]}},
 'assembler': {'target': 'self',
               'effects': [{'type': 'choose_random_generated', 'amount': 3}],
               'upgrade': {'effects': [{'type': 'choose_random_generated',
                                        'amount': 3,
                                        'upgraded': True}]}},
 'dry_grass': {'target': 'self',
               'effects': [{'type': 'gain_shield', 'amount': 2}, {'type': 'trigger_hand_flash'}],
               'upgrade': {'effects': [{'type': 'gain_shield', 'amount': 2},
                                       {'type': 'trigger_hand_flash'}]}},
 'mjolnir': {'target': 'enemy',
             'effects': [{'type': 'damage', 'amount': 22}],
             'upgrade': {'infinite_formula': {'kind': 'damage',
                                              'base': 22,
                                              'per': 8,
                                              'description': {'zh': '对目标造成{n}D；此牌可无限升级。',
                                                              'en': 'Deal {n} D. This card can be '
                                                                    'upgraded indefinitely.'}}}},
 'sewage': {'target': 'self',
            'effects': [{'type': 'temporary_effect', 'script': 'sewage'}],
            'upgrade': {'cost_e': 0}}}


'引擎还没有对应原语、或需要新机制的卡：写明缺什么，避免静默丢失。'
PENDING: Dict[str, str] = {}


# 引擎的奖励/商店池按 'common'/'rare'/'ultra' 过滤，所以「究极」要映射成 ultra。
_RARITY = {'basic': 'primary', 'super': 'super', 'common': 'common', 'rare': 'rare', 'ultimate': 'ultra'}

# 引擎的标签 id（STORY_TAGS）与设计表里的中文标签名不同；这里做一次归一化，
# 未登记的标签会在 build_cards() 里直接报错，避免静默丢失机制。
_KNOWN_TAGS = frozenset(STORY_TAGS)
TAG_ALIASES = {
    "放逐": "exile",
    "虚无": "void",
    "崇高": "sublime",
    "广域打击": "wide",
    "蓄势待发": "ready",
    "迅捷": "swift",
    "暂时迅捷": "temporary_swift",
    "魔力迅捷": "magic_swift",
    "固有": "innate",
    "保留": "retain",
    "钟爱": "favorite",
    "精确": "precise",
    "破甲": "armor_break",
    "反弹": "rebound",
}


def _tags(entry) -> List[str]:
    tags = []
    for tag in entry.get("tags") or ():
        mapped = TAG_ALIASES.get(tag, tag)
        if mapped not in _KNOWN_TAGS:
            raise ValueError(f"UNKNOWN_CARD_TAG:{entry.get('id')}:{tag}")
        tags.append(mapped)
    return tags


LEGACY_ART: Dict[str, str] = {
    # 复用重置前已有的卡面（`static/assets/story-card-art/`）。
    # 只收录中文名、英文名或 slug 与新表完全一致的九张；
    # 其余 87 张在重置后的仓库里没有任何可复用美术。
    "enchanted_amulet": "/static/assets/story-card-art/enchanted-amulet.svg",
    "shell": "/static/assets/story-card-art/shell.svg",
    "magic_shell": "/static/assets/story-card-art/magic-shell.svg",
    "magic_acid": "/static/assets/story-card-art/magic-acid.svg",
    "moon_rock": "/static/assets/story-card-art/moon-rock.svg",
    "soul_splitter": "/static/assets/story-card-art/soul-splitter.svg",
    "magic_feather": "/static/assets/story-card-art/magic-feather.svg",
    "magic_assembler": "/static/assets/story-card-art/magic-assembler.svg",
    "rmb": "/static/assets/story-card-art/rmb.svg",
}


def build_cards() -> Dict[str, Dict[str, Any]]:
    """把目录（人类可读）与 RUNTIME（机器可读）拼成 STORY_CARDS 同形状的卡表。

    upgrade 以 RUNTIME 里的定义为准，只补 description / effects 的默认值，
    这样 infinite_formula 这类扩展键不会被丢掉。
    """

    cards: Dict[str, Dict[str, Any]] = {}
    for entry in CARDS:
        card_id = entry["id"]
        runtime = RUNTIME.get(card_id)
        if not runtime:
            continue
        upgrade = dict(runtime.get("upgrade") or {})
        upgrade.setdefault("effects", runtime["effects"])
        upgrade.setdefault(
            "description",
            {
                "zh": entry.get("upgrade") or entry.get("effect") or "",
                "en": entry.get("upgrade") or entry.get("effect") or "",
            },
        )
        description = {"zh": entry.get("effect") or "", "en": entry.get("effect") or ""}
        cards[card_id] = {
            "source_card_id": card_id,
            "name": {"zh": entry["name_cn"], "en": entry["name_en"]},
            "type": entry["type"],
            "rarity": _RARITY.get(entry.get("rarity") or "common", "common"),
            "owner": "neutral" if entry.get("pool") == "neutral" else "primary",
            "cost_e": entry["cost_e"],
            "cost_m": entry["cost_m"],
            "description": description,
            "effects": runtime["effects"],
            "tags": _tags(entry),
            "target": runtime.get("target") or "none",
            "upgrade": upgrade,
        }
        art = LEGACY_ART.get(card_id)
        if art:
            cards[card_id]["image_url"] = art
    return cards


def coverage() -> Dict[str, List[str]]:
    """返回已实现 / 待实现的卡 id，两者互斥且并集等于目录全集。"""

    implemented = sorted(RUNTIME)
    pending = sorted(PENDING)
    return {"implemented": implemented, "pending": pending}
