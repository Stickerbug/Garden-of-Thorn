"""Resolve attack sequences and keep prepared hits across response windows."""

from __future__ import annotations

import math
from dataclasses import dataclass
from typing import TYPE_CHECKING

from cards import clamp_card_power, clamp_damage_hits
from gtn.rules.damage_types import DAMAGE_TAG_BATTERY, DAMAGE_TAG_PHYSICAL, DAMAGE_TYPE_MAGIC, DAMAGE_TYPE_PHYSICAL
from gtn.rules.direct_damage import apply_health_loss

if TYPE_CHECKING:
    from cards import CardInstance
    from game_engine import GameEngine


@dataclass(slots=True)
class _PreparedHit:
    damage: int
    before_modifiers: int
    context: dict
    precision_dodged: bool
    plank_blocks_attack: bool


@dataclass(slots=True)
class _Attack:
    target_id: int
    amount: int
    hits: int
    attacker_id: int
    source_card: CardInstance | None
    is_battery: bool
    is_precision: bool
    ignore_untargetable: bool
    crit_bonus_multiplier: float
    crit_bonus_damage: int
    next_hit: int = 0
    positive_hits: int = 0
    prepared_hit: _PreparedHit | None = None


def deal_attack_damage(
    engine: GameEngine, target_id: int, amount: int, hits: int,
    *, is_battery: bool, is_precision: bool, attacker_id: int, source_card: CardInstance | None,
    ignore_untargetable: bool, crit_bonus_multiplier: float, crit_bonus_damage: int,
    already_scaled: bool = False,
) -> int:
    if not 0 <= target_id < len(engine.players):
        return 0
    hits = clamp_damage_hits(hits)
    if source_card is not None:
        engine._clamp_card_layers(source_card)
    if not already_scaled and getattr(engine, 'reality_events', None):
        titan = engine.reality_damage_multiplier()
        if titan > 1.0:
            amount = int(round(amount * titan))
    if engine.players[target_id].health <= 0 and engine._game_over_defer_depth <= 0:
        return 0
    if not already_scaled:
        from gtn.rules.pending_card_effects import maybe_defer_attack_damage

        if maybe_defer_attack_damage(
            engine, target_id, amount, hits, attacker_id, source_card,
            is_battery=is_battery, is_precision=is_precision, ignore_untargetable=ignore_untargetable,
            crit_bonus_multiplier=crit_bonus_multiplier, crit_bonus_damage=crit_bonus_damage,
        ):
            return 0
    if attacker_id < 0:
        attacker_id = engine._default_attack_source(target_id)
    attack = _Attack(
        target_id, amount, hits, attacker_id, source_card, is_battery, is_precision,
        ignore_untargetable, crit_bonus_multiplier, crit_bonus_damage,
    )
    if getattr(engine, 'pending_v2_ui', None):
        _deferred_attacks(engine).append(attack)
        return 0
    return _resolve_attack(engine, attack)


def _deferred_attacks(engine: GameEngine) -> list[_Attack]:
    pending = getattr(engine, '_deferred_attack_hits', None)
    if isinstance(pending, list):
        return pending
    queue = []
    if isinstance(pending, dict) and isinstance(pending.get('target_id'), int) and pending.get('hits_left'):
        # Older in-memory suspensions store only the remaining arguments.
        target_id = pending['target_id']
        attacker_id = pending.get('attacker_id')
        attacker_id = -1 if attacker_id is None else int(attacker_id)
        if attacker_id < 0 and 0 <= target_id < len(engine.players):
            attacker_id = engine._default_attack_source(target_id)
        queue.append(_Attack(
            target_id, max(0, int(pending.get('amount', 0) or 0)),
            clamp_damage_hits(pending['hits_left']), attacker_id,
            pending.get('source_card'), bool(pending.get('is_battery')), bool(pending.get('is_precision')),
            bool(pending.get('ignore_untargetable')), float(pending.get('crit_bonus_multiplier', 1.0) or 1.0),
            max(0, int(pending.get('crit_bonus_damage', 0) or 0)),
        ))
    engine._deferred_attack_hits = queue
    return queue


def resume_deferred_attack_hits(engine: GameEngine) -> None:
    if not getattr(engine, '_deferred_attack_hits', None) or getattr(engine, 'pending_v2_ui', None):
        return
    queue = _deferred_attacks(engine)
    while queue and not engine.game_over and not getattr(engine, 'pending_v2_ui', None):
        attack = queue.pop(0)
        if not 0 <= attack.target_id < len(engine.players) or engine.players[attack.target_id].health <= 0:
            continue
        try:
            _resolve_attack(engine, attack)
        except Exception as exc:
            engine._log_mod_runtime_error('resume_deferred_attack_hits', exc, None, attack.source_card)
            queue.clear()
            break
    if engine.game_over or not queue:
        engine._deferred_attack_hits = None


def _suspend_attack(
    engine: GameEngine, attack: _Attack, hit_index: int, prepared: _PreparedHit | None = None,
) -> None:
    attack.next_hit = hit_index
    attack.positive_hits = engine._last_positive_damage_hits[attack.target_id]
    if prepared is not None:
        # Rule state can be copied by training history. Leave runtime owners on the engine.
        prepared.context.pop('room', None)
        prepared.context.pop('loadout', None)
    attack.prepared_hit = prepared
    _deferred_attacks(engine).insert(0, attack)


def _card_attack_power(card: CardInstance | None) -> int:
    try:
        return clamp_card_power(getattr(card, 'power_value', 0) or 0)
    except Exception:
        return 0


def _outgoing_equipment_bonus(
    engine: GameEngine, source_id: int | None, include_dizzy: bool, include_cutter: bool,
) -> tuple[int, int]:
    try:
        source_id = int(source_id)
    except Exception:
        return 0, 0
    if not 0 <= source_id < len(engine.players):
        return 0, 0
    dizzy_count, cutter_bonus = 0, 0
    for player in engine.players:
        for equipment in getattr(player, 'equipment', []):
            if not engine._non_stack_equipment_is_active(equipment):
                continue
            def_id = str(getattr(equipment, 'def_id', '') or '').lower()
            target_id = int(getattr(equipment, 'effect_target', getattr(equipment, 'owner', source_id)))
            if target_id != source_id:
                continue
            if include_dizzy and (def_id == 'dizzy' or def_id.endswith(':dizzy')):
                dizzy_count += 1
            elif include_cutter and (def_id == 'cutter' or def_id.endswith(':cutter')):
                cutter_bonus += 2
    return dizzy_count, cutter_bonus


def apply_damage_dealt_equipment_multiplier(
    engine: GameEngine, amount: int, source_id: int | None,
    include_flat_bonus: bool = True, include_dizzy_multiplier: bool = True,
) -> int:
    if not include_dizzy_multiplier:
        amount = max(0, int(amount or 0))
        if include_flat_bonus:
            _, cutter_bonus = _outgoing_equipment_bonus(engine, source_id, False, True)
            amount += cutter_bonus
        return amount
    dizzy_count, cutter_bonus = _outgoing_equipment_bonus(
        engine, source_id, True, include_flat_bonus,
    )
    amount = max(0, int(amount or 0))
    if dizzy_count:
        amount = int(math.ceil(float(amount) * (1.0 + 0.5 * dizzy_count)))
    return amount + cutter_bonus


def scale_outgoing_attack_hit_after_power(
    engine: GameEngine, dmg: int, attacker_id: int
) -> int:
    """Consume the one-shot attacker multiplier in place, then scale this hit."""
    if 0 <= attacker_id < len(engine.players):
        multiplier = float(getattr(engine.players[attacker_id], 'damage_multiplier', 1.0) or 1.0)
        if multiplier != 1.0:
            dmg = int(math.ceil(dmg * multiplier))
            engine.players[attacker_id].damage_multiplier = 1.0
        try:
            puppeteer_multiplier = float(
                (getattr(engine.players[attacker_id], 'custom_vars', {}) or {}).get(
                    'void_puppeteer_damage_multiplier', 1.0
                ) or 1.0
            )
        except Exception:
            puppeteer_multiplier = 1.0
        if puppeteer_multiplier != 1.0:
            dmg = int(math.ceil(dmg * puppeteer_multiplier))
    dmg = engine._apply_corruption_multiplier_to_damage(dmg, log=False)
    dmg = engine._apply_damage_dealt_equipment_multiplier(dmg, attacker_id)
    return dmg


def _resolve_attack(engine: GameEngine, attack: _Attack) -> int:
    target_id = attack.target_id
    attacker_id = attack.attacker_id
    source_card = attack.source_card
    player = engine.players[target_id]
    if (
        attack.next_hit == 0 and attack.prepared_hit is None
        and player.untargetable and not attack.is_battery and not attack.ignore_untargetable
        and not engine._is_status_immune(target_id)
    ):
        engine.log_msg(f"{engine.pn(target_id)}无法被攻击选中")
        return 0
    positive_hits = getattr(engine, '_last_positive_damage_hits', None)
    if not isinstance(positive_hits, list) or len(positive_hits) != len(engine.players):
        engine._last_positive_damage_hits = [0] * len(engine.players)
    engine._last_positive_damage_hits[target_id] = attack.positive_hits
    immune = engine._is_status_immune(target_id)
    total_dealt = 0
    for hit_index in range(attack.next_hit, attack.hits):
        prepared = attack.prepared_hit
        attack.prepared_hit = None
        if prepared is not None:
            dmg = prepared.damage
            before_v2_modifiers = prepared.before_modifiers
            damage_context = prepared.context
            damage_context['room'] = getattr(engine, 'room', None)
            damage_context['loadout'] = getattr(engine, 'v2_loadout', None)
            precision_dodged = prepared.precision_dodged
            plank_blocks_attack = prepared.plank_blocks_attack
            if damage_context.get('current_event') == 'before_damage':
                dmg = engine._run_v2_damage_modifiers(damage_context, dmg, resume_at_modify_damage=True)
        else:
            if engine.ATTACK_HIT_WORK_COST:
                engine._consume_action_work(engine.ATTACK_HIT_WORK_COST)
            precision_dodged = False
            if player.dodge > 0 and not immune:
                player.dodge -= 1
                if not attack.is_precision:
                    prevented = engine._estimate_avoided_attack_damage(attack.amount, attack.hits, attacker_id, source_card)
                    engine.log_msg(f"{engine.pn(target_id)}闪避了攻击")
                    engine._record_dodge_damage_prevented(target_id, prevented)
                    engine._record_achievement_damage_output(attacker_id, prevented)
                    continue
                precision_dodged = True
                if not getattr(engine, '_suppress_next_precision_dodge_log', False):
                    engine.log_msg(f"{engine.pn(target_id)}的闪避被精准消耗")
            if player.invincible:
                prevented = engine._estimate_avoided_attack_damage(attack.amount, attack.hits, attacker_id, source_card)
                engine._record_achievement_damage_output(attacker_id, prevented)
                engine.log_msg(f"{engine.pn(target_id)}无敌，免疫伤害")
                continue
            if attack.amount <= 0 and attack.hits <= 1 and _card_attack_power(source_card) <= 0:
                break
            plank_blocks_attack = False
            if source_card is not None and engine._equipment_flag_or_legacy_mark(target_id, 'blocks_cheap_attacks'):
                try:
                    plank_blocks_attack = (
                        source_card.card_type == 'thorn' and engine._actual_card_elixir_cost(source_card) <= 1
                    )
                except Exception:
                    pass
            dmg = attack.amount
            # Power belongs to segment zero of the first fission iteration.
            if hit_index == 0:
                power = _card_attack_power(source_card)
                if power and int(getattr(source_card, 'fission_hit', 0) or 0) == 0:
                    dmg = max(0, dmg + power)
            dmg = scale_outgoing_attack_hit_after_power(engine, dmg, attacker_id)
            if plank_blocks_attack:
                engine._record_achievement_damage_output(attacker_id, dmg)
                dmg = 0
            damage_context = engine._v2_damage_context(
                target_id, dmg, attacker_id, damage_kind='attack',
                damage_tag=DAMAGE_TAG_PHYSICAL, damage_type=DAMAGE_TYPE_PHYSICAL,
                is_battery=attack.is_battery, is_precision=attack.is_precision,
            )
            before_v2_modifiers = max(0, int(dmg or 0))
            dmg = engine._run_v2_damage_modifiers(damage_context, dmg)
        if getattr(engine, 'pending_v2_ui', None):
            _suspend_attack(engine, attack, hit_index, _PreparedHit(
                dmg, before_v2_modifiers, damage_context, precision_dodged, plank_blocks_attack,
            ))
            break
        engine._record_achievement_damage_output(attacker_id, max(0, before_v2_modifiers - max(0, int(dmg or 0))))
        dealt = settle_attack_hit(
            engine, target_id, attacker_id, dmg, source_card, damage_context,
            immune=immune, precision_dodged=precision_dodged, is_battery=attack.is_battery,
            plank_blocks_attack=plank_blocks_attack,
            crit_bonus_damage=attack.crit_bonus_damage, crit_bonus_multiplier=attack.crit_bonus_multiplier,
        )
        if dealt is not None:
            total_dealt += dealt
            if engine._finish_attack_hit(target_id):
                break
        if getattr(engine, 'pending_v2_ui', None):
            if hit_index + 1 < attack.hits:
                _suspend_attack(engine, attack, hit_index + 1)
            break
    return total_dealt


def settle_attack_hit(
    engine: GameEngine, target_id: int, attacker_id: int, dmg: int,
    source_card: CardInstance | None, damage_context: dict,
    *, immune: bool, precision_dodged: bool, is_battery: bool,
    plank_blocks_attack: bool,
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
    # Armor can be negative. A hit blocked by Plank still deals zero damage.
    before_armor = max(0, int(dmg or 0))
    dmg = 0 if plank_blocks_attack else max(0, dmg - engine._effective_armor(target_id))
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
    apply_health_loss(engine, ps, target_id, dmg)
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
        engine._resolve_fatal_reactions(target_id)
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
