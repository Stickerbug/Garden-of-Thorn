"""Shared status, draw and resource settlement at the start of a turn."""

from __future__ import annotations

from typing import TYPE_CHECKING, Protocol

from cards import DRAW_PER_TURN, ELIXIR_RECOVERY
from gtn.rules.damage_types import DAMAGE_TAG_FIRE, DAMAGE_TAG_POISON, DAMAGE_TYPE_MAGIC

if TYPE_CHECKING:
    from game_engine import GameEngine


class _Participant(Protocol):
    untargetable: int


class _TurnStartEngine(Protocol):
    def _apply_jungle_turn_start_statuses(self, player_id: int, /) -> None: ...
    def _apply_declared_status_decay(self, player_id: int, timing: str, /) -> None: ...
    def _run_zone_owner_turn_start_events(self, player_id: int, /) -> None: ...
    def _run_timed_effects_for_turn(self, player_id: int, /) -> None: ...
    def pn(self, player_id: int, /) -> str: ...
    def log_msg(self, msg: str, /) -> None: ...


def apply_common_turn_start(engine: _TurnStartEngine, player_id: int, player: _Participant) -> None:
    """Settle the first status, owner-zone, timer and targetability pass in order.

    Keep the participant selected by the caller before mode hooks run. The
    mode owns V2 stops, later re-drains, shovel cleanup, equipment and draws.
    There is no stop check between these steps: the old pass still completed
    when an effect in it opened a choice.
    """
    engine._apply_jungle_turn_start_statuses(player_id)
    # Declared decay follows the earlier V2 and Jungle effects.
    engine._apply_declared_status_decay(player_id, 'turn_start')
    engine._run_zone_owner_turn_start_events(player_id)
    engine._run_timed_effects_for_turn(player_id)
    # Targetability expires on the active player’s turn boundary.
    untargetable_layers = max(0, int(getattr(player, 'untargetable', 0) or 0))
    if untargetable_layers > 0:
        player.untargetable = max(0, untargetable_layers - 1)
        if player.untargetable <= 0:
            engine.log_msg(f"{engine.pn(player_id)}的不可选中效果结束")


def turn_start_draw_count(engine: GameEngine, player_id: int, sluggish_reduction: int) -> int:
    from gtn.rules.formal_logic_runtime import consume_draw_reduction

    reduction = consume_draw_reduction(engine, player_id)
    return max(0, DRAW_PER_TURN - sluggish_reduction - reduction) + engine.reality_extra_draw_count(player_id)


def draw_turn_start_cards(
    engine: GameEngine, player_id: int, count: int, sluggish_reduction: int | None = None,
) -> None:
    drawn = engine._draw_cards_with_v2_hooks(player_id, count, 'turn_start')
    engine.log_msg(f"{engine.pn(player_id)}抽{len(drawn)}张牌")
    if sluggish_reduction is None:
        player = engine.players[player_id]
        sluggish_reduction = player.sluggish if player.sluggish > 0 and not engine._is_status_immune(player_id) else 0
    if sluggish_reduction > 0:
        engine.log_msg(f"{engine.pn(player_id)}的迟缓减少{min(sluggish_reduction, DRAW_PER_TURN)}张抽牌")
    engine._clear_sluggish_after_draw(player_id)


def resume_turn_start_draw(engine: GameEngine, player_id: int, pending_draw_count: int) -> None:
    from gtn.rules.formal_logic_runtime import consume_draw_reduction

    count = max(0, pending_draw_count - consume_draw_reduction(engine, player_id))
    draw_turn_start_cards(engine, player_id, count)


def settle_turn_start_after_draw(engine: GameEngine, player_id: int, *, equipment_events: bool) -> bool:
    """Resolve timers even on the first turn, when there is no normal draw."""
    engine._run_timed_effects_for_turn(player_id, 'after_turn_start_draw')
    if equipment_events:
        engine._run_target_turn_start_after_draw_equipment(player_id)
    if engine.game_over or getattr(engine, 'pending_v2_ui', None) or engine.pending_choice is not None:
        engine._defer_turn_start_death_checks = False
        return False
    return True


def settle_turn_start_status_damage(engine: GameEngine, player_id: int) -> None:
    player = engine.players[player_id]
    if player.poison > 0:
        if not engine._is_status_immune(player_id):
            engine._deal_direct_damage(
                player_id, player.poison, '中毒', damage_type=DAMAGE_TYPE_MAGIC, damage_tag=DAMAGE_TAG_POISON,
            )
        engine._decay_poison_after_turn_start(player_id)
        engine._trigger_v2_status_events_for_player(player_id, 'on_poison_resolved', {'player_id': player_id})
    if player.fire > 0 and not engine._is_status_immune(player_id):
        engine._deal_direct_damage(
            player_id, player.fire, '灼烧', damage_type=DAMAGE_TYPE_MAGIC, damage_tag=DAMAGE_TAG_FIRE,
        )


def recover_turn_start_elixir(engine: GameEngine, player_id: int) -> None:
    from gtn.rules.declared_card_effects import declared_elixir_recovery_aura

    player = engine.players[player_id]
    elixir_recovery = ELIXIR_RECOVERY
    # An aura belongs to the equipment's target, which can be its owner.
    for owner_id, owner in enumerate(engine.players):
        for equipment in list(owner.equipment):
            if not engine._equipment_runtime_active(equipment):
                continue
            if getattr(equipment, 'effect_target', owner_id) != player_id:
                continue
            elixir_recovery += engine._declared_aura_elixir_bonus(equipment, owner_id)
            aura = declared_elixir_recovery_aura(engine, equipment, owner_id)
            elixir_recovery += aura.elixir
            if aura.overload > 0:
                player.overload += aura.overload
                engine.log_msg(engine._format_step_log(
                    aura.log or '{target}获得{amount}层超载',
                    target=engine.pn(player_id), amount=aura.overload, player=engine.pn(player_id),
                ))
    elixir_recovery += engine._opening_event_elixir_recovery_bonus(player_id)
    elixir_recovery = max(0, elixir_recovery + engine.reality_elixir_recovery_modifier(player_id))
    if engine.round_num <= 1:
        if player_id == engine.first_player:
            elixir_recovery = max(0, elixir_recovery - 2)
        picks = getattr(engine, 'opening_event_picks', []) or []
        if player_id < len(picks) and str(picks[player_id]) == '7':
            elixir_recovery += 4
    if engine.reality_active(5):
        elixir_recovery += 5
    extra_magic = engine.reality_extra_magic_recovery(player_id)
    if extra_magic:
        player.magic = min(int(getattr(player, 'max_magic', 10) or 10), player.magic + extra_magic)
        engine.log_msg(f"{engine.pn(player_id)}的操纵现实：额外回复{extra_magic}M")
    engine.reality_turn_start_advance_ramps(player_id)
    engine.reality_advance_titan_multiplier()
    player.gain_elixir(elixir_recovery)
    engine.log_msg(f"{engine.pn(player_id)}回复{elixir_recovery}E")
    engine._trigger_v2_status_events_for_player(player_id, 'on_turn_start_after_recovery', {'player_id': player_id})


def settle_turn_start_overload(engine: GameEngine, player_id: int) -> None:
    player = engine.players[player_id]
    if player.overload > 0:
        if not engine._is_status_immune(player_id):
            deduction = min(player.overload, player.elixir)
            player.elixir -= deduction
            engine.log_msg(f"{engine.pn(player_id)}的超载扣除{deduction}E")
        player.overload = 0
