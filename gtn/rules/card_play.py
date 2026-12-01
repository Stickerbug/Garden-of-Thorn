"""Shared input and payment stages for playing a card from hand."""

from __future__ import annotations

from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from cards import CardInstance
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
