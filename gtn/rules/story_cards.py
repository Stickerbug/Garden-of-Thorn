"""Story card instances, values, and the relic reads used to build them."""

import copy
import math
from collections.abc import Callable

from gtn.content.story.card_registry import STORY_CARDS
from gtn.content.story.story_content import (
    STORY_PLAYER_ATTACK_EFFECT_TYPES,
    STORY_RELICS,
)
from gtn.rules.story_effects import modify_card
from gtn.rules.story_errors import _fail


# 反馈 #116：保护附魔书给的「坚毅」要覆盖所有护盾类效果——蜂蜡
# （shield_with_power）与冰（decaying_shield）都是护盾效果，之前只有 shield 吃加成。
_STORY_SHIELD_EFFECT_TYPES = frozenset({
    'shield', 'decaying_shield', 'shield_with_power',
})


_ENCHANTMENT_POWER_FIELDS = ('damage_bonus', 'enchantment_power')
_ENCHANTMENT_ADDITIONS = {
    'damage_bonus': _ENCHANTMENT_POWER_FIELDS,
    'shield_bonus_once': ('enchantment_shield_bonus_once',),
    'swift': ('swift',),
    'temporary_swift': ('swift', 'temporary_swift'),
    'electric_damage': ('enchantment_electric_damage',),
    'dense': _ENCHANTMENT_POWER_FIELDS,
    'health_cost': ('enchantment_health_cost',),
}
_ENCHANTMENT_FLAGS = {
    'remove_exile': ('remove_exile',),
    'armor_break': ('enchantment_armor_break',),
    'retain': ('retain',),
    'exile_void': ('force_exile', 'force_void'),
    'rebound': ('enchantment_rebound',),
}
_ENCHANTMENT_TAGS = {'wide': ('wide',)}
_ENCHANTMENT_CLEARED_ON_USE = (
    'shield_bonus_once', 'draw_to_full_once', 'disc_once', 'immunity_once', 'weak_once',
    'repeat_once', 'power_once', 'impact_once', 'retrieve_once', 'reflection_once', 'vulnerable_once',
)
_ENCHANTMENT_CONDITIONAL = ('fire_on_hit_once', 'repeat_on_kill', 'double_reward_on_kill')
_ENCHANTMENT_SET_ON_APPLY = frozenset((*_ENCHANTMENT_CLEARED_ON_USE, *_ENCHANTMENT_CONDITIONAL)) - {
    'shield_bonus_once',
}


def apply_enchantment_modifiers(card, definition, book_id):
    script = str(definition.get('script') or '')
    modifiers = card.setdefault('modifiers', {})
    modifiers.setdefault('enchantment_labels', {})[script or book_id] = book_id
    amount = max(0, int(definition.get('amount') or 0))
    add = [(field, amount) for field in _ENCHANTMENT_ADDITIONS.get(script, ())]
    assign = dict.fromkeys(_ENCHANTMENT_FLAGS.get(script, ()), True)
    if script == 'dense':
        heavy = max(0, int(definition.get('heavy') or 1))
        add.extend((('cost_e_delta', heavy), ('temporary_heavy', heavy)))
    elif script == 'health_cost':
        cost_e = _card_values(card).get('cost_e')
        field = 'cost_e_delta' if cost_e != 'X' and int(cost_e or 0) > 0 else 'cost_m_delta'
        add.insert(0, (field, -1))
    elif script in _ENCHANTMENT_SET_ON_APPLY:
        assign['enchantment_' + script] = amount or True
    modify_card(card, add=add, assign=assign, tags=_ENCHANTMENT_TAGS.get(script, ()))


def clear_used_enchantment_modifiers(card, modifiers):
    power = max(0, int(modifiers.pop('enchantment_power', 0) or 0))
    if power:
        remaining = int(modifiers.get('damage_bonus') or 0) - power
        if remaining > 0:
            modifiers['damage_bonus'] = remaining
        else:
            modifiers.pop('damage_bonus', None)
    retrieve = bool(modifiers.get('enchantment_retrieve_once'))
    for script in _ENCHANTMENT_CLEARED_ON_USE:
        modifiers.pop('enchantment_' + script, None)
    labels = modifiers.get('enchantment_labels')
    if isinstance(labels, dict):
        for script in (*_ENCHANTMENT_CLEARED_ON_USE, *_ENCHANTMENT_CONDITIONAL, 'damage_bonus'):
            labels.pop(script, None)
        if not labels:
            modifiers.pop('enchantment_labels', None)
    if not modifiers:
        card.pop('modifiers', None)
    return retrieve


def card_in_zone(cards, instance_id):
    return next((card for card in cards if str(card.get('instance_id') or '') == instance_id), None)


def _next_card_serial(player):
    serial = int(player.get('next_card_serial') or 1)
    player['next_card_serial'] = serial + 1
    return serial


def _copy_card_instance(state, card, *, preserve_modifiers=False):
    """按原卡复制新实例（反馈 #368 根因：锻造卡 def_id 是 titan:XXXX 且依赖
    generated 字段，走 _new_card 会报「未知故事卡牌」把对局卡死——generated
    卡直接深拷贝原卡并换新 instance_id；普通卡维持旧行为按 def_id 重建）。"""
    if isinstance((card or {}).get('generated'), dict):
        copied = copy.deepcopy(card)
        serial = _next_card_serial(state['player'])
        copied['instance_id'] = f'sc-{serial:05d}'
        copied.pop('track_persistent', None)
        copied.pop('track_captured', None)
        return copied
    return _new_card(
        state,
        str((card or {}).get('def_id') or ''),
        bool((card or {}).get('upgraded')),
        card.get('modifiers') if preserve_modifiers else None,
    )


def _new_card(state, def_id, upgraded=False, modifiers=None):
    if def_id not in STORY_CARDS:
        _fail('UNKNOWN_CARD', '未知故事卡牌')
    serial = _next_card_serial(state['player'])
    card = {
        'instance_id': f'sc-{serial:05d}',
        'def_id': def_id,
        'upgraded': bool(upgraded),
    }
    if (STORY_CARDS[def_id].get('upgrade') or {}).get('infinite'):
        card['upgrade_level'] = 1 if upgraded else 0
    if modifiers:
        card['modifiers'] = copy.deepcopy(modifiers)
    if (
        state.get('phase') == 'combat'
        and _has_relic(state, 'steady')
        and STORY_CARDS[def_id].get('rarity') == 'primary'
    ):
        card.setdefault('modifiers', {})['primary_bonus'] = int(
            _relic_amount(state, 'steady')
        )
    if (
        _has_relic(state, 'return_to_origin')
        and STORY_CARDS[def_id].get('rarity') == 'primary'
    ):
        card.setdefault('modifiers', {})['primary_multiplier'] = _relic_multiplier(
            state,
            'return_to_origin',
        )
    return card


def _new_generated_card(player, generated):
    serial = _next_card_serial(player)
    return {
        'instance_id': f'sc-{serial:05d}',
        'def_id': f'titan:{serial:05d}',
        'upgraded': False,
        'generated': copy.deepcopy(generated),
    }


def _new_deck_card_copy(player, source_card):
    """Duplicate the owned card with a new ID and its persistent modifiers."""
    if isinstance(source_card.get('generated'), dict):
        card = _new_generated_card(player, source_card['generated'])
    else:
        serial = _next_card_serial(player)
        card = {
            'instance_id': f'sc-{serial:05d}',
            'def_id': str(source_card.get('def_id') or ''),
            'upgraded': bool(source_card.get('upgraded')),
        }
        if isinstance(source_card.get('upgrade_level'), int):
            card['upgrade_level'] = source_card['upgrade_level']
    if isinstance(source_card.get('modifiers'), dict) and source_card['modifiers']:
        card['modifiers'] = copy.deepcopy(source_card['modifiers'])
    return card


def _card_def(card, *, read_only=False):
    generated = card.get('generated') if isinstance(card, dict) else None
    if isinstance(generated, dict):
        return generated if read_only else copy.deepcopy(generated)
    definition = STORY_CARDS.get(str(card.get('def_id') or ''))
    if not definition:
        # 反馈 #368：泰坦锻造卡（titan:XXXX 依赖 generated 字段）在个别流转
        # 路径丢掉 generated 后，硬报 UNKNOWN_CARD 会把对局卡死。退化为一张
        # 无效果占位牌，对局可以继续。
        if str(card.get('def_id') or '').startswith('titan:'):
            return {
                'name': {'zh': '残缺的锻造卡', 'en': 'Damaged Forged Card'},
                'effects': (),
                'tags': (),
                'description': {
                    'zh': '锻造数据受损的卡牌，效果无法读取。',
                    'en': 'A forged card with damaged data; its effects are unreadable.',
                },
            }
        _fail('UNKNOWN_CARD', '未知故事卡牌')
    return definition


def _is_story_primary_card(card):
    if isinstance(card, dict) and isinstance(card.get('generated'), dict):
        return False
    return (
        STORY_CARDS.get(str(card.get('def_id') or ''), {}).get('rarity')
        == 'primary'
    )


def _enchantment_damage_effect(effect, damage_bonus):
    """把附魔书给的「伤害+D」挂到攻击效果上（反馈 #103，GB-206 改口径）。

    加成**不再直接折进 amount**：每段基础伤害在运行期才知道段数（damage 的
    hits、damage_per_status 的层数、damage_per_elixir 的 X 消耗），折进 amount
    会让每一段都吃满 D（3 段 +15 变 +45）。这里只挂 ``enchantment_damage_bonus``
    字段，由 ``_player_attack_effect_segment`` 按当次段数 ceil(D/段数) 分摊——
    与多人模式 ``ceil(power/hits)`` 同口径。``damage_from_shield`` 的 ``bonus``
    是一次性平添（段数为 1），同样走新字段。
    """
    effect_type = str(effect.get('type') or '')
    if effect_type == 'damage_from_shield' or effect_type in STORY_PLAYER_ATTACK_EFFECT_TYPES:
        bonus = max(0, int(damage_bonus or 0))
        if not bonus:
            return effect
        return {
            **effect,
            'enchantment_damage_bonus': max(0, int(effect.get('enchantment_damage_bonus') or 0)) + bonus,
        }
    return effect


def _adjust_primary_effects(
    values: dict, adjust_amount: Callable[[int], int], *, read_only: bool,
) -> None:
    effects = []
    for effect in values.get('effects') or ():
        if not read_only:
            effect = copy.deepcopy(effect)
        if effect.get('type') in ('damage', 'shield'):
            if read_only:
                effect = effect.copy()
            effect['amount'] = max(0, adjust_amount(int(effect.get('amount') or 0)))
        effects.append(effect)
    values['effects'] = tuple(effects)


def _card_upgrade_level(card: dict) -> int:
    level = int(card.get('upgrade_level') or 0)
    if level > 0:
        return level
    return 1 if card.get('upgraded') else 0


def _card_values(card, *, read_only=False):
    definition = _card_def(card, read_only=True)
    # Projections only read nested values. Settlement still receives its own
    # nested data because the runtime can modify it.
    values = definition.copy() if read_only else copy.deepcopy(definition)
    upgrade_level = _card_upgrade_level(card)
    if upgrade_level:
        upgrade = definition.get('upgrade') or {}
        values.update(upgrade if read_only else copy.deepcopy(upgrade))
    if (definition.get('upgrade') or {}).get('infinite'):
        damage = 18 + 6 * upgrade_level
        values['effects'] = tuple(
            {**effect, 'amount': damage}
            if effect.get('type') == 'damage'
            else effect
            for effect in values.get('effects') or ()
        )
        values['description'] = {
            'zh': f'对目标造成{damage}D；此牌可无限升级。',
            'en': f'Deal {damage} D. This card can be upgraded indefinitely.',
        }
    # 表15 轨道使（正方形）：参数化无限升级——基础+每级增量作用于指定效果类型。
    infinite_formula = (definition.get('upgrade') or {}).get('infinite_formula')
    if isinstance(infinite_formula, dict):
        kind = str(infinite_formula.get('kind') or 'damage')
        total = int(infinite_formula.get('base') or 0) + int(infinite_formula.get('per') or 0) * upgrade_level
        values['effects'] = tuple(
            {**effect, 'amount': total}
            if effect.get('type') == kind
            else effect
            for effect in values.get('effects') or ()
        )
        template = infinite_formula.get('description') or {'zh': f'获得{total}层护盾；此牌可无限升级。', 'en': f'Gain {total} S. This card can be upgraded indefinitely.'}
        values['description'] = {
            'zh': str(template.get('zh') or '').format(n=total),
            'en': str(template.get('en') or '').format(n=total),
        }
    modifiers = card.get('modifiers') if isinstance(card.get('modifiers'), dict) else {}
    if modifiers:
        extra_tags = tuple(str(tag) for tag in modifiers.get('extra_tags') or ())
        if extra_tags:
            values['tags'] = tuple(dict.fromkeys(
                tuple(values.get('tags') or ()) + extra_tags
            ))
        if modifiers.get('remove_exile'):
            values['tags'] = tuple(
                tag for tag in values.get('tags') or ()
                if str(tag) not in ('exile', 'void')
            )
        if isinstance(values.get('cost_e'), (int, float)):
            values['cost_e'] = max(0, int(values['cost_e']) + int(modifiers.get('cost_e_delta') or 0))
        if isinstance(values.get('cost_m'), (int, float)):
            values['cost_m'] = max(
                0,
                int(values['cost_m'])
                + int(modifiers.get('cost_m_delta') or 0)
                + int(modifiers.get('temporary_cost_m_delta') or 0),
            )
        if int(modifiers.get('swift') or 0) > 0 and isinstance(values.get('cost_e'), (int, float)):
            values['cost_e'] = max(0, int(values['cost_e']) - int(modifiers['swift']))
        if int(modifiers.get('magic_swift') or 0) > 0 and isinstance(values.get('cost_m'), (int, float)):
            values['cost_m'] = max(0, int(values['cost_m']) - int(modifiers['magic_swift']))
        if modifiers.get('free_play'):
            values['cost_e'] = 0
            values['cost_m'] = 0
        if modifiers.get('temporary_free_e'):
            values['cost_e'] = 0
        if modifiers.get('temporary_swap_costs'):
            current_e = values.get('cost_e')
            current_m = values.get('cost_m')
            if isinstance(current_e, (int, float)) and isinstance(current_m, (int, float)):
                values['cost_e'], values['cost_m'] = int(current_m), int(current_e)
        primary_bonus = int(modifiers.get('primary_bonus') or 0)
        if primary_bonus:
            _adjust_primary_effects(values, lambda amount: amount + primary_bonus, read_only=read_only)
        damage_bonus = int(modifiers.get('damage_bonus') or 0)
        if damage_bonus:
            # 只挂字段，不折 amount：段数在运行期才知道，分摊在
            # _player_attack_effect_segment 里按 ceil(D/段数) 做（GB-206）。
            values['effects'] = tuple(
                _enchantment_damage_effect(effect, damage_bonus)
                for effect in values.get('effects') or ()
            )
        shield_bonus = int(modifiers.get('enchantment_shield_bonus_once') or 0)
        if shield_bonus:
            values['effects'] = tuple(
                {
                    **effect,
                    'amount': max(0, int(effect.get('amount') or 0) + shield_bonus),
                }
                if effect.get('type') in _STORY_SHIELD_EFFECT_TYPES
                else effect
                for effect in values.get('effects') or ()
            )
    if (
        values.get('rarity') == 'primary'
        and modifiers.get('primary_multiplier')
    ):
        multiplier = max(1.0, float(modifiers.get('primary_multiplier') or 1))
        _adjust_primary_effects(values, lambda amount: math.floor(amount * multiplier), read_only=read_only)
    return values


def _card_tags(values):
    return set(str(tag) for tag in values.get('tags', ()))


def _has_card_value_tag(values: dict, tag: str) -> bool:
    for value in values.get('tags', ()):
        if str(value) == tag:
            return True
    return False


def _card_has_tag(card, tag):
    tag = str(tag)
    modifiers = card.get('modifiers')
    if isinstance(card.get('generated'), dict) or (isinstance(modifiers, dict) and modifiers):
        return _has_card_value_tag(_card_values(card, read_only=True), tag)
    # An unmodified built-in can only change tags through its upgrade definition.
    definition = _card_def(card, read_only=True)
    if _card_upgrade_level(card):
        upgraded = definition.get('upgrade') or {}
        if 'tags' in upgraded:
            definition = upgraded
    return _has_card_value_tag(definition, tag)


def _card_is_upgradable(card):
    if isinstance(card.get('generated'), dict):
        return False
    upgrade = STORY_CARDS.get(str(card.get('def_id') or ''), {}).get('upgrade')
    if not upgrade:
        return False
    # 无限升级两式：旧式 upgrade.infinite 与表15参数化 upgrade.infinite_formula
    if upgrade.get('infinite') or upgrade.get('infinite_formula'):
        return True
    return not bool(card.get('upgraded'))


def _ensure_card_removable(card):
    if _card_has_tag(card, 'eternal'):
        _fail('CARD_ETERNAL', '带有永恒的牌无法从牌组中删除')


def _handled_by_new_layer(relic_id):
    """该 id 是否已有 `gtn.rules.story_relics` 的新处理器。

    v2 下这些天赋由新层负责结算，引擎里按旧 id 写死的分支要让位，
    否则同一个天赋会被新旧两套逻辑各结算一次。
    """
    from gtn.rules import story_relics

    return relic_id in story_relics.HANDLED


def _relic_owned_ids(state, relic_id):
    """按遗物 id 返回「实际持有」的 id 列表。

    2026-12-03 改版把多数天赋改了名；引擎的既有分支仍按旧 id 查询，因此改版模式下把
    对应的新 id 也视作持有。旧内容（`card_rules_version` < 2）保持原样。
    2026-12-04：已被新层（`story_relics.HANDLED`）接管的天赋不再参与别名映射，
    避免同一效果在新旧两端各触发一次。
    """
    relics = state.get('player', {}).get('relics', [])
    owned = []
    if relic_id in relics:
        owned.append(relic_id)
    if int(state.get('card_rules_version') or 0) >= 2:
        from gtn.rules import story_relics

        for alias_id in story_relics.legacy_equivalents(relic_id):
            if alias_id in relics and alias_id != relic_id and not _handled_by_new_layer(alias_id):
                owned.append(alias_id)
    return owned


def _has_relic(state, relic_id):
    return bool(_relic_owned_ids(state, relic_id))


def _relic_count(state, relic_id):
    # 同一天赋可以叠多层，计数必须按「实际持有份数」而不是去重后的 id 数。
    relics = state.get('player', {}).get('relics', [])
    count = sum(1 for item in relics if item == relic_id)
    if int(state.get('card_rules_version') or 0) >= 2:
        from gtn.rules import story_relics

        for alias_id in story_relics.legacy_equivalents(relic_id):
            if alias_id != relic_id and not _handled_by_new_layer(alias_id):
                count += sum(1 for item in relics if item == alias_id)
    return count


def _relic_amount(state, relic_id):
    relics = state.get('player', {}).get('relics', [])
    owned = _relic_owned_ids(state, relic_id)
    if not owned:
        return 0
    if int(state.get('card_rules_version') or 0) >= 2:
        from gtn.rules import story_relics

        total = 0
        for owned_id in owned:
            params = story_relics.PARAMS.get(owned_id) or {}
            if 'amount' in params:
                total += int(params['amount'] or 0)
            elif owned_id in story_relics.LEGACY_ALIAS:
                total += int((STORY_RELICS.get(relic_id) or {}).get('amount') or 0)
            else:
                total += int((STORY_RELICS.get(owned_id) or {}).get('amount') or 0)
        return total
    relic = STORY_RELICS.get(relic_id) or {}
    return int(relic.get('amount') or 0) * _relic_count(state, relic_id)



def _relic_multiplier(state, relic_id):
    relic = STORY_RELICS.get(relic_id) or {}
    count = _relic_count(state, relic_id)
    if count <= 0:
        return 1.0
    return max(1.0, float(relic.get('amount') or 1)) ** count
