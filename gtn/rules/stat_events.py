"""Visible player stat snapshots and ordered resource and stat events."""

from __future__ import annotations

from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from cards import CardInstance
    from game_engine import GameEngine


TRACKED_PLAYER_STATS = (
    'health', 'max_health', 'elixir', 'max_elixir', 'magic', 'max_magic',
    'armor', 'dodge', 'poison', 'fire', 'toxic', 'equipment_protection', 'hand_limit',
)

IMMUNITY_SUPPRESSED_COUNTS = frozenset({
    'poison', 'fire', 'toxic', 'equipment_protection', 'attack_blocked', 'attack_only',
    'nazar_big_hits', 'sluggish', 'overload', 'foresight', 'fracture', 'stagnation',
    'blind', 'heal_block', 'weakness', 'bleed', 'dodge',
})

# Nested effects report their own mutations, including when delayed effects run.
CONTAINER_EFFECTS = frozenset({
    'if', 'if_else', 'repeat', 'repeat_until', 'for_each', 'for_each_selected_card',
    'for_each_list', 'delayed_effect', 'defer_game_over',
})


def snapshot_player_stats(engine: GameEngine) -> list[dict[str, int]]:
    snapshots = []
    read = engine._get_player_property_value
    for target_id in range(len(engine.players)):
        values = {}
        immune = None
        for prop in engine.TRACKED_PLAYER_STATS:
            if prop in IMMUNITY_SUPPRESSED_COUNTS:
                if immune is None:
                    immune = engine._is_status_immune(target_id)
                values[prop] = 0 if immune else read(target_id, prop, include_suppressed=True)
            else:
                values[prop] = read(target_id, prop)
        snapshots.append(values)
    return snapshots


def dispatch_player_stat_changes(
    engine: GameEngine, before: list[dict[str, int]] | None, source_id: int,
    source_card: CardInstance | None = None,
) -> None:
    if not before:
        return
    depth = int(getattr(engine, '_stat_change_event_depth', 0))
    if depth >= 4:
        return
    engine._stat_change_event_depth = depth + 1
    try:
        read = engine._get_player_property_value
        for target_id in range(min(len(before), len(engine.players))):
            immune = None
            for prop, old_value in before[target_id].items():
                if prop in IMMUNITY_SUPPRESSED_COUNTS:
                    if immune is None:
                        immune = engine._is_status_immune(target_id)
                    new_value = 0 if immune else read(target_id, prop, include_suppressed=True)
                else:
                    new_value = read(target_id, prop)
                if new_value == old_value:
                    continue
                engine._dispatch_card_event(
                    'player_stat_changed', source_id, source_card, target_id=target_id,
                    extra_context={
                        'property': prop,
                        'old_value': old_value,
                        'new_value': new_value,
                        'delta': new_value - old_value,
                        'direction': 'increase' if new_value > old_value else 'decrease',
                    },
                )
                # A listener can change immunity before the next property is read.
                immune = None
    finally:
        engine._stat_change_event_depth = depth


def spend_resource(
    engine: GameEngine, player_id: int, resource: str, amount: int, source_card: CardInstance | None = None,
) -> int:
    if not 0 <= player_id < len(engine.players):
        return 0
    amount = max(0, int(amount or 0))
    if amount <= 0:
        return 0
    player = engine.players[player_id]
    attr = 'magic' if resource == 'magic' else 'elixir'
    before = engine._snapshot_player_stats()
    current = int(getattr(player, attr, 0))
    actual = min(amount, current)
    setattr(player, attr, max(0, current - amount))
    if actual > 0:
        engine._dispatch_card_event(
            'resource_spent', player_id, source_card, target_id=player_id,
            extra_context={'resource': attr, 'amount': actual},
        )
    engine._dispatch_player_stat_changes(before, player_id, source_card)
    return actual
