"""Shared input, payment, and destination rules for playing cards from hand."""

from __future__ import annotations

import random
from typing import TYPE_CHECKING

from cards import CardInstance
from gtn.rules.equipment_placement import equip_played_card
from gtn.rules.game_engine_state import reset_card_after_play

if TYPE_CHECKING:
    from game_engine import GameEngine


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
        id_to_card = {c.instance_id: c for c in target_ps.deck}
        new_deck = []
        for iid in new_order:
            if iid in id_to_card:
                new_deck.append(id_to_card.pop(iid))
        new_deck.extend(id_to_card.values())
        target_ps.deck = new_deck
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
    card._bio_pre_play_snapshot = card.to_dict()
    engine._bio_after_card_payment(player_id, card)
    engine._apply_magic_acceleration_after_play(player_id, card)
    engine._prepare_ocean_charge_for_play(card)
    engine._atomic_charge_self_damage(player_id, card, {}, '', choice, {'target_id': player_id})
    engine._trigger_card_target_reactions(player_id, card, choice)
    card._play_was_countered_this_play = False
    return True, choice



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
