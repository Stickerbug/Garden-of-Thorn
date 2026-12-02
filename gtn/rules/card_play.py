"""Shared input, payment, and play rules for cards from hand."""

from __future__ import annotations

import math
import random
from dataclasses import dataclass
from typing import TYPE_CHECKING

from cards import ERROR_CARD_ID, CardInstance
from gtn.rules.equipment_placement import equip_played_card
from gtn.rules.game_engine_state import reset_card_after_play
from gtn.rules.pile_placement import reorder_deck

if TYPE_CHECKING:
    from game_engine import GameEngine
    from gtn.rules.game_engine_state import PlayerState


def check_hand_play_start(
    engine: GameEngine, player: PlayerState, player_id: int, card: CardInstance, card_instance_id: int,
) -> dict | None:
    """Return an early play result before resolving or changing its target."""
    is_forced_auto_play = (
        getattr(engine, '_allow_out_of_turn_auto_play_for', None) == player_id
        or getattr(engine, '_auto_resolve_choices_for', None) == player_id
    )
    if is_forced_auto_play and engine._forced_auto_play_blocked(player_id):
        return {'success': False, 'error': '眩晕时无法自动打出卡牌'}
    if card.def_id == ERROR_CARD_ID:
        player.remove_hand_card(card_instance_id)
        return {'success': True, 'card': card.to_dict(), 'ignored': True}
    if engine.pending_response is not None:
        return {'success': False, 'error': '等待反制响应'}
    if getattr(engine, 'pending_v2_ui', None) is not None:
        return {'success': False, 'error': 'Waiting for mod UI response'}
    return None


def check_hand_play_permission(
    engine: GameEngine, player_id: int, card: CardInstance, *, no_cost: bool,
) -> dict | None:
    """Free automatic plays still require permission apart from resource costs."""
    allowed, reason = engine.can_play_card(player_id, card)
    if allowed or (no_cost and ('能量不足' in reason or '魔力不足' in reason)):
        return None
    return {'success': False, 'error': reason}


def generate_automatic_play_choice(
    engine: GameEngine, player_id: int, card: CardInstance, choice: dict | None,
    *, target_player_id: int = -1,
) -> tuple[dict | None, dict | None]:
    """Fill a missing choice for an automatic play, or return its rejection."""
    if (
        getattr(engine, '_auto_resolve_choices_for', None) != player_id
        or not engine._card_needs_choice(card)
        or engine._choice_satisfies_request(card, choice)
    ):
        return None, None
    request = engine._get_choice_request(card, choice)
    choice_type = engine._choice_type_for_effect(request, card)
    preview = {
        'card': card.to_dict(),
        'player_id': player_id,
        'choice_type': choice_type,
        'choice_params': engine._effect_params(request),
        'target_player_id': (
            target_player_id if target_player_id >= 0
            else engine._choice_target_id_for_request(player_id, request)
        ),
        'original_choice': dict(choice) if isinstance(choice, dict) else None,
    }
    generated = engine._default_choice_for_pending(preview)
    if not isinstance(generated, dict):
        return None, None
    # A separate hand picker identifies its own zone owner. Keep the play target.
    selected_target_id = (
        target_player_id if target_player_id >= 0 else engine._choice_target_from_choice(choice)
    )
    if (
        choice_type != 'choose_card_from_hand'
        or selected_target_id < 0
        or not engine._card_has_flag(card, 'combined_choice_target')
    ):
        return generated, None
    if not engine._target_can_be_selected(
        player_id, selected_target_id, alive_required=not engine._play_allows_dead_target(card),
    ):
        return None, {'success': False, 'error': '没有可选中的玩家'}
    return {
        **generated,
        'target_player': selected_target_id,
        'target_player_id': selected_target_id,
        'target_id': selected_target_id,
    }, None


def request_card_play_input(
    engine: GameEngine, player_id: int, card: CardInstance, choice: dict | None,
) -> dict | None:
    if engine._card_needs_choice(card) and not engine._choice_satisfies_request(card, choice):
        queued = engine._queue_card_choice(player_id, card, choice, already_paid=False)
        if queued:
            return queued
    if not engine._defer_v2_before_play_until_choice(card, choice):
        engine._run_v2_play_hook('before_play_card', player_id, card, choice)
        if getattr(engine, 'pending_v2_ui', None) is not None:
            return {'success': True, 'needs_v2_ui': True, 'card': card.to_dict()}
    return None


def choice_is_cancelled(choice: object) -> bool:
    return choice is None or (
        isinstance(choice, dict) and (bool(choice.get('cancelled')) or bool(choice.get('cancel')))
    )


def request_deck_reorder(
    engine: GameEngine, player_id: int, card: CardInstance | None, params: dict, log: str | None,
) -> None:
    """Queue the choice opened by an effect that reveals a deck for reordering."""
    target_id = engine._resolve_target(player_id, params.get('target', 'enemy'))
    deck_cards = [c.to_dict() for c in engine.players[target_id].deck]
    if not deck_cards:
        return
    engine._fire_window_open_hook(
        'on_choice_window', player_id, player_id, card,
        window='choice', choice_type='reorder_deck',
        def_id=getattr(card, 'def_id', ''),
    )
    engine.pending_choice = {
        'player_id': player_id,
        'choice_type': 'reorder_deck',
        'choice_params': {'cancellable': False},
        'card': card.to_dict() if card else {},
        'target_player_id': target_id,
        'deck_cards': deck_cards,
        'message': params.get('message', '调整对手牌堆顺序'),
    }
    engine.log_msg(log or f"{engine.pn(player_id)}查看并重排{engine.pn(target_id)}的牌堆")


def resolve_deck_reorder(engine: GameEngine, player_id: int, pending: dict, choice: dict | None) -> dict:
    """Apply the submitted order and finish the interrupted card play."""
    engine.pending_choice = None
    if choice_is_cancelled(choice):
        if (pending.get('choice_params') or {}).get('cancellable') is False:
            engine.pending_choice = pending
            return {'success': False, 'error': '此选择不能取消'}
        card_data = pending.get('card')
        card = CardInstance.from_dict(card_data) if isinstance(card_data, dict) else None
        if card:
            ps = engine.players[player_id]
            if ps.find_hand_card(card.instance_id) is None:
                ps.hand.insert(0, card)
        return {'success': False, 'cancelled': True, 'error': '选择已取消'}
    target_id = pending.get('target_player_id', 1 - player_id)
    target_ps = engine.players[target_id]
    new_order = (choice or {}).get('new_order', [])
    if new_order:
        target_ps.deck = reorder_deck(target_ps.deck, new_order)
        engine.log_msg(f"{engine.pn(player_id)}重排了对手的牌堆")
    # Settle the fees refunded when the choice opened.
    card_data = pending.get('card')
    card = CardInstance.from_dict(card_data) if card_data and isinstance(card_data, dict) else None
    if card:
        player = engine.players[player_id]
        dup_count = player.cards_played_this_turn.get(card.def_id, 0)
        extra_e = engine._get_extra_e_for_card(player_id, card)
        total_e = max(0, card.cost_e + extra_e)
        engine._spend_resource(player_id, 'elixir', total_e, card)
        engine._spend_resource(player_id, 'magic', card.cost_m, card)
        player.cards_played_this_turn[card.def_id] = dup_count + 1
        if getattr(card, 'card_type', '') == 'thorn':
            player.achievement_played_thorn = True
        if player.find_hand_card(card.instance_id):
            player.remove_hand_card(card.instance_id)
        if 'exile' in card.flags:
            engine._put_card_in_exile(player.player_id, card)
        else:
            engine._discard_card(player, card)
        engine._garden_return_first_played_card(player_id, card)
        engine._log_card_play(player_id, card)
        engine._dispatch_card_event('card_used', player_id, card, target_id=player_id, choice=choice)
        engine._run_v2_play_hook('after_play_card', player_id, card, choice)
    engine._enforce_unique_cards_for_all()
    return {'success': True, 'reordered': True}


def _run_card_payment_hooks(
    engine: GameEngine, player_id: int, card: CardInstance, choice: dict | None,
) -> None:
    card._bio_pre_play_snapshot = card.to_dict()
    engine._bio_after_card_payment(player_id, card)
    engine._apply_magic_acceleration_after_play(player_id, card)
    engine._prepare_ocean_charge_for_play(card)
    engine._atomic_charge_self_damage(player_id, card, {}, '', choice, {'target_id': player_id})
    engine._trigger_card_target_reactions(player_id, card, choice)


def commit_unpaid_choice_play(
    engine: GameEngine, player: PlayerState, player_id: int, card: CardInstance, choice: dict | None,
) -> None:
    """Pay for a hand play once its last outstanding choice is filled."""
    dup_count = player.cards_played_this_turn.get(card.def_id, 0)
    extra_e = engine._get_extra_e_for_card(player_id, card)
    total_e = max(0, card.cost_e + extra_e)
    card._paid_e_this_play = int(total_e)
    card._paid_m_this_play = int(card.cost_m)
    engine._spend_resource(player_id, 'elixir', total_e, card)
    engine._spend_resource(player_id, 'magic', card.cost_m, card)
    player.cards_played_this_turn[card.def_id] = dup_count + 1
    if getattr(card, 'card_type', '') == 'thorn':
        player.achievement_played_thorn = True
    hand_card = player.find_hand_card(card.instance_id)
    if hand_card:
        player.remove_hand_card(card.instance_id)
    player.cards_played_this_turn_instance_ids.append(int(getattr(card, 'instance_id', 0) or 0))
    _run_card_payment_hooks(engine, player_id, card, choice)


def commit_card_play(
    engine: GameEngine, player_id: int, card: CardInstance, choice: dict | None, *, no_cost: bool,
) -> tuple[bool, dict | None]:
    """Pay and record the accepted play before its response or effect stage."""
    player = engine.players[player_id]
    engine._prepare_ocean_spikeball_for_play(player_id, card)
    choice = engine._prepare_desert_play_state(player_id, card, choice)

    # The next paid card consumes the stacked temporary heavy effect.
    if isinstance(player.custom_vars, dict) and not no_cost:
        pending_heavy = max(0, int(player.custom_vars.get('pending_temp_heavy_next_play', 0) or 0))
        if pending_heavy > 0:
            card.temp_heavy_value = max(0, int(getattr(card, 'temp_heavy_value', 0) or 0)) + pending_heavy
            card.instance_flags.add('temp_heavy')
            player.custom_vars['pending_temp_heavy_next_play'] = 0
            engine.log_msg(f"{engine.pn(player_id)}的下一张牌获得{pending_heavy}层暂时沉重")

    extra_elixir = engine._get_extra_e_for_card(player_id, card)
    elixir = 0 if no_cost else max(0, card.cost_e + extra_elixir)
    magic = 0 if no_cost else int(card.cost_m)
    card._paid_e_this_play = int(elixir)
    card._paid_m_this_play = int(magic)
    player.custom_vars['void_current_previous_def_id'] = str(player.custom_vars.get('void_last_played_def_id', '') or '')
    engine._spend_resource(player_id, 'elixir', elixir, card)
    engine._spend_resource(player_id, 'magic', magic, card)

    player.cards_played_this_turn[card.def_id] = player.cards_played_this_turn.get(card.def_id, 0) + 1
    if getattr(card, 'card_type', '') == 'thorn':
        player.achievement_played_thorn = True
    engine._note_achievement_play(player_id, card)
    if player.remove_hand_card(card.instance_id) is None:
        return False, choice

    player.cards_played_this_turn_instance_ids.append(int(card.instance_id))
    _run_card_payment_hooks(engine, player_id, card, choice)
    card._play_was_countered_this_play = False
    return True, choice



def finish_negated_card_play(
    engine: GameEngine, player: PlayerState, player_id: int, card: CardInstance, choice: dict | None,
) -> None:
    """Finish an accepted play whose effect was negated."""
    engine._log_card_play(player_id, card)
    reset_card_after_play(card)
    if 'exile' in card.flags:
        engine._put_card_in_exile(player.player_id, card)
    else:
        engine._discard_card(player, card)
    engine._garden_return_first_played_card(player_id, card)
    engine._dispatch_card_event('card_used', player_id, card, target_id=player_id, choice=choice)
    engine._run_v2_play_hook('after_play_card', player_id, card, choice)


def settle_played_card_destination(
    engine: GameEngine, player_id: int, card: CardInstance, choice: dict | None,
) -> None:
    from gtn.rules.formal_logic_runtime import formal_proxy_suppresses_effect

    player = engine.players[player_id]
    placed_as_equipment = bool(getattr(card, '_placed_as_equipment', False))
    script_controls_play = engine._card_has_script(card.card_def) or formal_proxy_suppresses_effect(card)
    equip_owner_id = int(getattr(card, '_placed_as_equipment_owner', player_id))
    if not 0 <= equip_owner_id < len(engine.players):
        equip_owner_id = player_id
    blood_knife_return = bool((getattr(card, 'custom_vars', {}) or {}).pop('bio_blood_knife_return', False))
    reset_card_after_play(card)
    force_exile_after_auto_play = 'ocean_no_auto' in getattr(card, 'instance_flags', set()) and 'exile' in card.flags
    # A piece destroyed by its own play effects cannot equip itself again.
    destroyed_equipment = card.__dict__.pop('_equipment_destroyed_this_play', False)
    if (placed_as_equipment or (card.card_type == 'root' and not script_controls_play)) and not destroyed_equipment:
        equip_played_card(engine, equip_owner_id, card, choice)
        card.__dict__.pop('_placed_as_equipment', None)
        card.__dict__.pop('_placed_as_equipment_owner', None)
    elif force_exile_after_auto_play or 'exile' in card.flags or getattr(engine, '_ordered_all_exile', False):
        if force_exile_after_auto_play:
            card.instance_flags.discard('return_to_hand')
        owner_id, zone_name, _ = engine._find_card_location(card)
        if owner_id is None or zone_name is None:
            engine._put_card_in_exile(player.player_id, card)
    elif blood_knife_return:
        player.add_to_hand(card)
        engine.log_msg(f"{engine.pn(player_id)}的{card.name_cn}因实际回复能量回到手中")
    elif 'return_to_hand' in card.instance_flags:
        card.instance_flags.discard('return_to_hand')
        player.add_to_hand(card)
        custom = getattr(card, 'custom_vars', None)
        template = custom.pop('return_to_hand_log', None) if isinstance(custom, dict) else None
        if isinstance(template, str) and template:
            name = engine.pn(player_id)
            engine.log_msg(engine._format_step_log(
                template, player=name, card=card.name_cn, name=card.name_cn, target=name, source=name, amount=0,
            ))
        else:
            engine.log_msg(f"{engine.pn(player_id)}的{card.name_cn}立即回到手中")
    elif 'rebound' in card.flags:
        player.add_to_hand(card)
        engine.log_msg(f"{engine.pn(player_id)}的{card.name_cn}因回转回到手中")
    elif 'floating' in card.flags:
        owner_id, zone_name, _ = engine._find_card_location(card)
        if owner_id is None or zone_name is None:
            insert_at = random.randint(0, len(player.deck)) if player.deck else 0
            player.deck.insert(insert_at, card)
            engine.log_msg(f"{engine.pn(player_id)}的{card.name_cn}因漂浮洗入抽牌堆")
    else:
        owner_id, zone_name, _ = engine._find_card_location(card)
        if owner_id is None or zone_name is None:
            engine._discard_card(player, card)


@dataclass(frozen=True, slots=True)
class _LegacyAttack:
    name: str
    damage: int
    hits: int | None = None
    precision: bool = False
    log_after_damage: bool = False


@dataclass(frozen=True, slots=True)
class _LegacyStatus:
    status: str
    amount: int
    action: str
    status_name: str


_LEGACY_FANG = _LegacyAttack('尖牙', 8, log_after_damage=True)
_LEGACY_TRIANGLE = _LegacyAttack('三角形', 6)
_LEGACY_CANCER = _LegacyStatus('toxic', 1, '装备了癌细胞', '淬毒')
_LEGACY_PLAY_RULES = {
    'basic': _LegacyAttack('基本攻击', 6),
    'bone': _LegacyAttack('骨头', 12),
    'stinger': _LegacyAttack('刺', 20, precision=True),
    'sand': _LegacyAttack('沙子', 3, hits=4),
    'wing': _LegacyAttack('翅膀', 8, hits=2),
    'light': _LegacyAttack('轻', 2, hits=2),
    'fang': _LEGACY_FANG,
    'triangle': _LEGACY_TRIANGLE,
    'magicbone': _LegacyAttack('魔法骨头', 15, log_after_damage=True),
    'magicstinger': _LegacyAttack('魔法刺', 30, precision=True, log_after_damage=True),
    'iris': _LegacyStatus('poison', 10, '使用鸢尾', '中毒'),
    'fire': _LegacyStatus('fire', 2, '使用火', '灼烧'),
    'cancer': _LEGACY_CANCER,
}


def legacy_play_rule(effect_id: str) -> _LegacyAttack | _LegacyStatus | None:
    """Look up the pre-spec fallback for a card without a declared play effect."""
    return _LEGACY_PLAY_RULES.get(effect_id)


def _log_legacy_attack(
    engine: GameEngine, player_id: int, target_id: int, show_target: bool,
    rule: _LegacyAttack, damage: int, hits: int,
) -> None:
    actor = engine.pn(player_id)
    target = f'对{engine.pn(target_id)}' if show_target else ''
    amount = f'{damage}x{hits}' if rule.hits is not None else str(damage)
    engine.log_msg(f'{actor}使用{rule.name}！{target}造成{amount}伤害')


def _play_legacy_status(
    engine: GameEngine, player_id: int, target_id: int, show_target: bool, rule: _LegacyStatus,
) -> None:
    # The duel Cancer fallback resolves its player object before the status guard.
    read_target_first = rule is _LEGACY_CANCER and not show_target
    player = engine.players[target_id] if read_target_first else None
    if engine._status_application_blocked(target_id, rule.status):
        return
    if not read_target_first:
        player = engine.players[target_id]
    amount = getattr(player, rule.status)
    amount += rule.amount
    setattr(player, rule.status, amount)
    actor = engine.pn(player_id)
    target = engine.pn(target_id) if show_target else '敌方'
    engine.log_msg(f'{actor}{rule.action}！{target}+{rule.amount}{rule.status_name}')


def _settle_legacy_fang_lifesteal(engine: GameEngine, player_id: int, dealt: int) -> None:
    """Resolve the legacy Fang heal from actual damage in either match mode."""
    if dealt > 0:
        # 反馈 #389：按实际伤害的一半治疗，与官方模组的步骤一致。
        heal = max(0, int(math.floor(int(dealt or 0) * 0.5)))
        if heal > 0:
            engine.players[player_id].heal(heal)
        engine.log_msg(f"{engine.pn(player_id)}使用尖牙！造成{dealt}伤害，回复{heal}H")
    else:
        engine.log_msg(f"{engine.pn(player_id)}使用尖牙！未造成伤害")


def play_legacy_card_effect(
    engine: GameEngine, player_id: int, card: CardInstance, choice: dict | None,
    rule: _LegacyAttack | _LegacyStatus,
) -> None:
    select_target = getattr(engine, '_attack_target', None)
    show_target = select_target is not None
    target_id = select_target(player_id, choice) if show_target else 1 - player_id
    if isinstance(rule, _LegacyStatus):
        _play_legacy_status(engine, player_id, target_id, show_target, rule)
        return
    if rule is _LEGACY_TRIANGLE:
        player = engine.players[player_id]
        immune = engine._is_status_immune(player_id)
        damage = engine._modified_attack_damage(rule.damage + (0 if immune else 3 * player.triangle_stacks), card)
        if int(getattr(card, 'fission_hit', 0) or 0) == 0:
            engine._log_card_play(player_id, card)
        dealt = engine.deal_attack_damage(target_id, damage, attacker_id=player_id, source_card=card)
        if dealt > 0 and not immune and player.triangle_stacks < 4:
            player.triangle_stacks += 1
        return

    damage = engine._modified_attack_damage(rule.damage, card)
    hits = engine._card_total_hits(card, rule.hits) if rule.hits is not None else 1
    if not rule.log_after_damage:
        _log_legacy_attack(engine, player_id, target_id, show_target, rule, damage, hits)
    dealt = engine.deal_attack_damage(
        target_id, damage, hits, is_precision=rule.precision, attacker_id=player_id, source_card=card,
    )
    if rule is _LEGACY_FANG:
        _settle_legacy_fang_lifesteal(engine, player_id, dealt)
    elif rule.log_after_damage:
        _log_legacy_attack(engine, player_id, target_id, show_target, rule, damage, hits)
