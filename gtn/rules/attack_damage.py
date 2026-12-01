"""Resolve one attack hit after outgoing hooks, before the mode checks for deaths."""

from __future__ import annotations

import math
from typing import TYPE_CHECKING

from gtn.rules.damage_types import DAMAGE_TAG_BATTERY, DAMAGE_TAG_PHYSICAL, DAMAGE_TYPE_MAGIC, DAMAGE_TYPE_PHYSICAL

if TYPE_CHECKING:
    from cards import CardInstance
    from game_engine import GameEngine


def settle_attack_hit(
    engine: GameEngine, target_id: int, attacker_id: int, dmg: int,
    source_card: CardInstance | None, damage_context: dict,
    *, immune: bool, precision_dodged: bool, is_battery: bool,
    crit_bonus_damage: int, crit_bonus_multiplier: float,
) -> int | None:
    """Apply defenses and damage events in order. None means the hit was absorbed or converted."""
    ps = engine.players[target_id]
    # Weakness belongs to the attacker: it reduces physical damage they deal to others.
    attacker_state = engine.players[attacker_id] if 0 <= attacker_id < len(engine.players) else None
    attacker_immune = engine._is_status_immune(attacker_id) if attacker_state is not None else False
    if dmg > 0 and attacker_state is not None and attacker_state.weakness > 0 and not attacker_immune:
        # 设计 9.22：虚弱改为无论层数固定 -20%。
        reduction = 0.2
        dmg = max(1, int(dmg * (1.0 - reduction)))
    dmg, critical = engine._hel_apply_lucky_crit_to_damage(
        attacker_id, dmg, source_card, crit_bonus_damage
    )
    before_halving = max(0, int(dmg or 0))
    dmg = engine._apply_attack_damage_halving(target_id, dmg, precision_dodged)
    engine._record_achievement_damage_output(attacker_id, max(0, before_halving - dmg))
    # 护甲的被动增减（树根 +层数、易损 -层数）由状态声明的
    # ``modifiers.armor`` 提供；免疫时自动读 0。
    effective_armor = engine._effective_armor(target_id)
    before_armor = max(0, int(dmg or 0))
    dmg = max(0, dmg - effective_armor)
    engine._record_achievement_damage_output(attacker_id, max(0, before_armor - dmg))
    # Nazar transforms the physical damage remaining after armor and Fragile.
    nazar_stacks = 0 if immune else engine._nazar_status_value(target_id)
    if dmg > 0 and nazar_stacks > 0:
        original_dmg = dmg
        dmg = max(1, dmg - 9)
        engine._record_achievement_damage_output(attacker_id, original_dmg - dmg)
        if original_dmg >= 10:
            engine._set_nazar_status_value(target_id, nazar_stacks - 1)
    if engine._bio_indictment_converts_damage(
        target_id,
        dmg,
        DAMAGE_TYPE_PHYSICAL,
        DAMAGE_TAG_PHYSICAL,
        source_card,
    ):
        engine._record_achievement_damage_output(attacker_id, dmg)
        return None
    if ps.sponge_active and dmg > 0 and not immune:
        converted = min(10, dmg // 2)
        ps.poison += converted
        engine._record_achievement_damage_output(attacker_id, dmg)
        dmg = 0
    before_shields = max(0, int(dmg or 0))
    dmg = engine._apply_universal_damage_shields(target_id, dmg, attacker_id, '攻击', DAMAGE_TYPE_PHYSICAL)
    engine._record_achievement_damage_output(attacker_id, max(0, before_shields - dmg))
    if critical and crit_bonus_multiplier != 1.0:
        dmg = max(0, int(math.ceil(int(dmg) * crit_bonus_multiplier)))
    if (
        dmg > 0
        and getattr(engine, '_prediction_capture_target_id', None) == target_id
        and int(getattr(engine, '_prediction_first_attack_damage', 0) or 0) <= 0
    ):
        engine._prediction_first_attack_damage = int(dmg)
    if dmg > 0:
        if engine._consume_absorb_attack_damage(target_id, source_card, dmg, attacker_id):
            engine._record_achievement_damage_output(attacker_id, dmg)
            return None
        from gtn.rules.declared_card_effects import try_declared_damage_absorb
        if try_declared_damage_absorb(engine, target_id, dmg, "attack"):
            engine._record_achievement_damage_output(attacker_id, dmg)
            return None
    old_health = ps.health
    ps.health -= dmg
    engine._apply_shield_clamp_to_health(ps, target_id, old_health)
    health_lost = max(0, int(old_health or 0) - max(0, int(ps.health or 0)))
    engine._bio_stem_cell_after_health_loss(target_id, health_lost)
    engine._note_achievement_health(target_id)
    if dmg > 0:
        engine._last_positive_damage_hits[target_id] += 1
    engine._record_damage(
        target_id, dmg, attacker_id,
        damage_type=DAMAGE_TYPE_PHYSICAL, damage_tag=DAMAGE_TAG_PHYSICAL,
    )
    engine.log_msg(f"{engine.pn(target_id)}受到{dmg}点伤害（H={ps.health}）")
    if critical and dmg > 0:
        engine._hel_rebound_discard_after_crit(attacker_id, source_card)
    if dmg > 0:
        engine._sewers_grow_toilet_paper_power(target_id)
        engine._garden_magic_cutter_after_hit(attacker_id, target_id, dmg)
    engine._run_v2_after_damage_hooks(damage_context, dmg)
    # 血债走 ``on_damage_taken`` 状态事件，树根扣装备层走 Root 卡的
    # ``on_damage_taken`` 装备事件；引擎不再在这里特判。
    if dmg > 0 and ps.toxic > 0 and not immune:
        from gtn.rules.status_projection import effective_poison_coating
        ps.poison += effective_poison_coating(engine, target_id)
    engine._game_over_defer_depth += 1
    try:
        engine._check_yggdrasil(target_id)
        if dmg > 0 and not is_battery:
            for equipment_owner_id, eq in list(engine._iter_equipment_targeting_player(target_id)):
                if engine._card_has_flag(eq.card_instance, 'retaliate_on_attack_hit') and attacker_id >= 0:
                    dealt = engine._deal_direct_damage(
                        attacker_id, 3, '电池电击', target_id,
                        damage_type=DAMAGE_TYPE_MAGIC,
                        damage_tag=DAMAGE_TAG_BATTERY,
                    )
                    if dealt > 0:
                        engine.log_msg(f"{engine.pn(target_id)}的电池效果：对{engine.pn(attacker_id)}造成{dealt}电伤")
                    else:
                        engine.log_msg(f"{engine.pn(target_id)}的电池触发，但{engine.pn(attacker_id)}未受到电伤")
                elif engine._card_has_flag(eq.card_instance, 'mana_on_attack_hit'):
                    owner_state = engine.players[equipment_owner_id]
                    if owner_state.magic_battery_m_this_turn < 3:
                        owner_state.gain_magic(1)
                        owner_state.magic_battery_m_this_turn += 1
                        owner_state.custom_vars['魔法电池本回合回魔'] = owner_state.magic_battery_m_this_turn
                        engine.log_msg(f"{engine.pn(equipment_owner_id)}的魔法电池效果：+1M")
                elif engine._has_card_event(eq.card_def, 'damage_taken') and engine._run_card_event(
                        target_id, eq.card_instance, 'damage_taken', None,
                        {
                            'source_id': attacker_id,
                            'target_id': target_id,
                            'damage': dmg,
                            'damage_amount': dmg,
                            'damage_kind': 'attack',
                            'damage_type': DAMAGE_TYPE_PHYSICAL,
                            'damage_tag': DAMAGE_TAG_PHYSICAL,
                            'selected_equipment_instance_id': eq.card_instance.instance_id,
                            'selected_equipment_owner_id': equipment_owner_id,
                        }):
                    continue
    finally:
        engine._game_over_defer_depth -= 1
    return dmg
