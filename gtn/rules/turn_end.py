"""Resolve the shared turn-end effects before the engine advances its seats."""

from __future__ import annotations

from typing import TYPE_CHECKING

from gtn.rules.card_events import EQUIPMENT_TURN_USES_KEY, dispatch_zone_owner_events, drain_turn_boundary_sources
from gtn.rules.damage_types import DAMAGE_TAG_BATTERY, DAMAGE_TYPE_MAGIC
from gtn.rules.effect_targets import ACTIVE_TARGET_EXCLUSIONS

if TYPE_CHECKING:
    from cards import CardInstance
    from game_engine import GameEngine


_TURN_END_EXILE_FLAGS = frozenset(('ethereal', 'void', 'nothingness'))


def _has_turn_end_exile_flag(card: CardInstance) -> bool:
    flags = card.flags
    return bool(flags) and not _TURN_END_EXILE_FLAGS.isdisjoint(flags)


def run_hand_owner_turn_end_events(engine: GameEngine, player_id: int) -> None:
    dispatch_zone_owner_events(engine, player_id, (('hand', 'hand_owner_turn_end'),))


def _void_exile_card(self: GameEngine, owner_id: int, card: CardInstance) -> None:
    if not (0 <= owner_id < len(self.players)) or card is None:
        return
    ps = self.players[owner_id]
    already_exiled = card in ps.exile
    self._put_card_in_exile(owner_id, card, trigger=False)
    self.log_msg(f"{self.pn(owner_id)}的{card.name_cn}因虚无被放逐")
    if not already_exiled:
        self._handle_card_exiled(owner_id, card)
    context = {
        'event': 'void_exile',
        'current_event': 'void_exile',
        'source_id': owner_id,
        'target_id': owner_id,
        'void_exiled_card': card,
    }
    if self._has_card_event(getattr(card, 'card_def', None), 'on_void_exile'):
        self._run_card_event(owner_id, card, 'on_void_exile', None, context)
    # Singularity listens globally for cards exiled by Void.
    for eq_owner_id, owner in enumerate(getattr(self, 'players', []) or []):
        for eq in list(getattr(owner, 'equipment', []) or []):
            if not self._card_has_flag(getattr(eq, 'card_instance', None), 'punish_void_exile'):
                continue
            if not self._non_stack_equipment_is_active(eq):
                continue
            target_id = int(getattr(eq, 'effect_target', eq_owner_id))
            if not self._valid_player_id(target_id):
                continue
            self._deal_direct_damage(
                target_id,
                2,
                '奇点',
                eq_owner_id,
                damage_type=DAMAGE_TYPE_MAGIC,
                damage_tag=DAMAGE_TAG_BATTERY,
            )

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
    engine._apply_equal_suffering_turn_end(player_id)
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
    player.custom_vars.pop('arctic_ready_queue', None)
    engine._clear_turn_scoped_effects(player_id)
    player.m_gained_last_turn = player.m_gained_this_turn
    player.m_gained_this_turn = False

    engine._return_cogwheel_cards_now(player_id)
    void_cards = [card for card in player.hand if _has_turn_end_exile_flag(card)]
    for card in void_cards:
        player.hand.remove(card)
        _void_exile_card(engine, player_id, card)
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
    player.custom_vars.pop(EQUIPMENT_TURN_USES_KEY, None)
    from gtn.rules.formal_logic_runtime import on_turn_end as formal_logic_turn_end

    formal_logic_turn_end(engine, player_id)
    engine._save_last_turn_damage_snapshot(player_id)
    engine._expire_bandages_after_action(player_id)
    engine._clear_turn_card_tracking(player_id)
    engine.reality_end_of_turn(player_id)
    return not engine.game_over
