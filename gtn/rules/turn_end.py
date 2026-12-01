"""Resolve the shared turn-end effects before the engine advances its seats."""

from __future__ import annotations

from typing import TYPE_CHECKING

from gtn.rules.card_events import dispatch_zone_owner_events, drain_turn_boundary_sources

if TYPE_CHECKING:
    from cards import CardInstance
    from game_engine import GameEngine


_TURN_END_EXILE_FLAGS = frozenset(('ethereal', 'void', 'nothingness'))


def _has_turn_end_exile_flag(card: CardInstance) -> bool:
    flags = card.flags
    if not flags:
        return False
    return bool(_TURN_END_EXILE_FLAGS & set(flags))


def run_hand_owner_turn_end_events(engine: GameEngine, player_id: int) -> None:
    dispatch_zone_owner_events(engine, player_id, (('hand', 'hand_owner_turn_end'),))


def _run_turn_end_event_pass(engine: GameEngine, player_id: int) -> None:
    engine._trigger_v2_status_events_for_player(player_id, 'on_turn_end', {'player_id': player_id})
    engine._run_hand_owner_turn_end_events(player_id)
    engine._run_owner_turn_end_equipment(player_id)


def settle_turn_end(engine: GameEngine, player_id: int) -> bool:
    """Return whether the mode may proceed to its next turn or round."""
    engine._start_new_turn_boundary()
    player = engine.players[player_id]
    engine._run_v2_event_hooks('turn_end', {
        'source_player': player_id,
        'target_player': player_id,
        'vars': {'player_id': player_id},
        'current_action': {'player_id': player_id},
    })
    if engine.game_over or getattr(engine, 'pending_v2_ui', None):
        return False
    engine._run_hand_owner_turn_end_events(player_id)
    if engine.game_over or getattr(engine, 'pending_v2_ui', None):
        return False
    engine._clear_ocean_card_hand_blind_turn_end(player_id)
    engine._trigger_v2_status_events_for_player(player_id, 'on_turn_end', {'player_id': player_id})
    if engine.game_over or getattr(engine, 'pending_v2_ui', None):
        return False
    engine._run_owner_turn_end_equipment(player_id)
    if engine.game_over or getattr(engine, 'pending_v2_ui', None):
        return False
    engine._run_garden_magic_pollen_owner_turn_end(player_id)
    if engine.game_over or getattr(engine, 'pending_v2_ui', None):
        return False
    drain_turn_boundary_sources(engine, player_id, _run_turn_end_event_pass)
    if engine.game_over or engine.pending_choice is not None or getattr(engine, 'pending_v2_ui', None):
        return False
    engine._apply_equal_suffering_turn_end(player_id)
    if engine.game_over:
        return False
    # Skipped turns also reach this pass once.
    engine._run_timed_effects_for_turn(player_id, 'turn_end')
    if engine.game_over or getattr(engine, 'pending_v2_ui', None):
        return False

    from gtn.rules.declared_card_effects import cleanup_turn_end

    cleanup_turn_end(engine, player_id)
    engine._decay_equipment_armor_end_turn(player_id)
    # Status immunity suppresses the effect, while Fracture still expires.
    if player.fracture > 0:
        player.fracture = 0
        engine.log_msg(f"{engine.pn(player_id)}的破损效果消失")
    if player.weakness > 0:
        player.weakness = max(0, player.weakness - 1)
        if player.weakness == 0:
            engine.log_msg(f"{engine.pn(player_id)}的虚弱效果消失")
    engine._decay_nazar_turn_end(player_id)
    if player.bleed > 0:
        player.bleed = max(0, player.bleed // 2)
        if player.bleed == 0:
            engine.log_msg(f"{engine.pn(player_id)}的流血效果消失")
    try:
        hel_turn_bonus = float((getattr(player, 'custom_vars', {}) or {}).get('hel_crit_multiplier_turn_bonus', 0) or 0)
    except Exception:
        hel_turn_bonus = 0
    if hel_turn_bonus != 0:
        player.custom_vars['hel_crit_multiplier_turn_bonus'] = 0
        engine._hel_sync_crit_multiplier_display(player_id)
        engine.log_msg(f"{engine.pn(player_id)}的临时暴击倍率结束")
    engine._decay_end_turn_layer_statuses(player_id)
    engine._apply_declared_status_decay(player_id, 'turn_end')
    player.custom_vars.pop('arctic_snowballs', None)
    player.custom_vars.pop('arctic_ready_queue', None)
    engine._clear_turn_scoped_effects(player_id)
    player.m_gained_last_turn = player.m_gained_this_turn
    player.m_gained_this_turn = False

    engine._return_cogwheel_cards_now(player_id)
    void_cards = [card for card in player.hand if _has_turn_end_exile_flag(card)]
    for card in void_cards:
        player.hand.remove(card)
        engine._void_exile_card(player_id, card)
    engine._decay_action_limit_status(player_id, 'attack_blocked', 'attack_blocked', '禁攻')
    engine._decay_action_limit_status(player_id, 'attack_only', 'attack_only', '仅攻击')
    engine._decay_action_limit_status(
        player_id, 'magic_blocked', 'magic_blocked', '魔力封锁', 'troll_cards:magic_blocked',
    )
    if (
        player.invincible
        and not player.bandage_death_pending
        and engine._should_expire_invincible_on_turn_end(player_id)
    ):
        engine._clear_invincible_state(player_id)
        engine.log_msg(f"{engine.pn(player_id)}的无敌效果结束")
    engine._decay_ocean_card_charge_turn_end(player_id)
    engine._bio_turn_end_cleanup(player_id)
    from gtn.rules.formal_logic_runtime import on_turn_end as formal_logic_turn_end

    formal_logic_turn_end(engine, player_id)
    engine._save_last_turn_damage_snapshot(player_id)
    engine._expire_bandages_after_action(player_id)
    engine._clear_turn_card_tracking(player_id)
    engine.reality_end_of_turn(player_id)
    return not engine.game_over
