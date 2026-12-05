"""Resolve the shared turn-end effects before the engine advances its seats."""

from __future__ import annotations

from typing import TYPE_CHECKING

from gtn.rules.card_events import dispatch_zone_owner_events, drain_turn_boundary_sources, reset_event_uses
from gtn.rules.effect_targets import ACTIVE_TARGET_EXCLUSIONS
from gtn.rules.match_opening import run_opening_event
from gtn.rules.queued_auto_play import HAND_AUTO_PLAY_QUEUE
from mod_spec_v2 import OPENING_TURN_END_EVENT, VOID_EXILE_REASON

if TYPE_CHECKING:
    from cards import CardInstance
    from game_engine import GameEngine


_TURN_END_EXILE_FLAGS = frozenset(('ethereal', 'void', 'nothingness'))


def _has_turn_end_exile_flag(card: CardInstance) -> bool:
    flags = card.flags
    return bool(flags) and not _TURN_END_EXILE_FLAGS.isdisjoint(flags)


def run_hand_owner_turn_end_events(engine: GameEngine, player_id: int) -> None:
    dispatch_zone_owner_events(engine, player_id, (('hand', 'hand_owner_turn_end'),))


def run_equipment_turn_end(engine: GameEngine, player_id: int, event_name: str) -> None:
    if not engine._valid_player_id(player_id):
        return
    if event_name == 'owner_turn_end':
        equipment = ((player_id, eq) for eq in list(engine.players[player_id].equipment)
                     if engine._non_stack_equipment_is_active(eq))
    else:
        equipment = engine._iter_equipment_targeting_player(player_id)
    for owner_id, eq in equipment:
        if not engine._has_card_event(eq.card_def, event_name) or eq not in engine.players[owner_id].equipment:
            continue
        engine._run_card_event(owner_id, eq.card_instance, event_name, None, {
            'event': event_name,
            'source_id': owner_id,
            'target_id': engine._equipment_effect_target_id(eq, owner_id),
            'current_equipment': eq,
            'selected_equipment_instance_id': eq.card_instance.instance_id,
            'selected_equipment_owner_id': owner_id,
        })

def _decay_equipment_armor_end_turn(self: GameEngine, player_id: int) -> None:
    if not (0 <= player_id < len(self.players)):
        return
    for eq in list(self.players[player_id].equipment):
        armor = int(getattr(eq, 'armor', 0) or 0)
        if armor > 0:
            eq.armor = max(0, armor - 1)
        if self.game_over or getattr(self, 'pending_v2_ui', None):
            return


def _run_turn_end_event_pass(engine: GameEngine, player_id: int) -> None:
    engine._trigger_v2_status_events_for_player(player_id, 'on_turn_end', {'player_id': player_id})
    engine._run_hand_owner_turn_end_events(player_id)
    engine._run_equipment_turn_end(player_id, 'target_turn_end')


def settle_turn_end(engine: GameEngine, player_id: int) -> bool:
    """Return whether the mode may proceed to its next turn or round."""
    engine._start_new_turn_boundary()
    engine._begin_timed_turn_event(player_id, 'turn_end')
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
    engine._run_equipment_turn_end(player_id, 'target_turn_end')
    if engine.game_over or getattr(engine, 'pending_v2_ui', None):
        return False
    engine._run_equipment_turn_end(player_id, 'owner_turn_end')
    if engine.game_over or getattr(engine, 'pending_v2_ui', None):
        return False
    drain_turn_boundary_sources(engine, player_id, _run_turn_end_event_pass)
    if engine.game_over or engine.pending_choice is not None or getattr(engine, 'pending_v2_ui', None):
        return False
    run_opening_event(engine, player_id, OPENING_TURN_END_EVENT)
    if engine.game_over:
        return False
    # Skipped turns also reach this pass once.
    engine._run_timed_effects_for_turn(player_id, 'turn_end')
    if engine.game_over or getattr(engine, 'pending_v2_ui', None):
        return False

    from gtn.rules.declared_card_effects import cleanup_turn_end

    cleanup_turn_end(engine, player_id)
    _decay_equipment_armor_end_turn(engine, player_id)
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
    player.custom_vars.pop(HAND_AUTO_PLAY_QUEUE, None)
    engine._clear_turn_scoped_effects(player_id)
    player.m_gained_last_turn = player.m_gained_this_turn
    player.m_gained_this_turn = False

    engine._return_cogwheel_cards_now(player_id)
    void_cards = [card for card in player.hand if _has_turn_end_exile_flag(card)]
    for card in void_cards:
        if card not in player.hand:
            continue
        player.hand.remove(card)
        engine._put_card_in_exile(player_id, card, reason=VOID_EXILE_REASON)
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
    player.custom_vars.pop(ACTIVE_TARGET_EXCLUSIONS, None)
    reset_event_uses(engine, 'turn_end', player_id)
    from gtn.rules.formal_logic_runtime import on_turn_end as formal_logic_turn_end

    formal_logic_turn_end(engine, player_id)
    engine._save_last_turn_damage_snapshot(player_id)
    engine._expire_bandages_after_action(player_id)
    engine._clear_turn_card_tracking(player_id)
    engine.reality_end_of_turn(player_id)
    return not engine.game_over
