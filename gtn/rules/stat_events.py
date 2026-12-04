"""Visible player stat snapshots and ordered resource and stat events."""

from __future__ import annotations

from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from cards import CardInstance
    from game_engine import GameEngine
    from gtn.rules.game_engine_state import PlayerState


TRACKED_PLAYER_STATS = (
    'health', 'max_health', 'elixir', 'max_elixir', 'magic', 'max_magic',
    'armor', 'dodge', 'poison', 'fire', 'toxic', 'equipment_protection', 'hand_limit',
)

IMMUNITY_SUPPRESSED_COUNTS = frozenset({
    'poison', 'fire', 'toxic', 'equipment_protection', 'attack_blocked', 'attack_only',
    'nazar_big_hits', 'sluggish', 'overload', 'foresight', 'fracture', 'stagnation',
    'blind', 'heal_block', 'weakness', 'bleed', 'dodge',
})

_TRACKED_PLAYER_STAT_SET = frozenset(TRACKED_PLAYER_STATS)

_DIRECT_STAT_ALIASES = {
    'health': 'health',
    'max_health': 'max_health',
    'elixir': 'elixir',
    'energy': 'elixir',
    'max_elixir': 'max_elixir',
    'max_energy': 'max_elixir',
    'magic': 'magic',
    'max_magic': 'max_magic',
    'armor': 'armor',
}

# Nested effects report their own mutations, including when delayed effects run.
CONTAINER_EFFECTS = frozenset({
    'if', 'if_else', 'repeat', 'repeat_until', 'for_each', 'for_each_selected_card',
    'for_each_list', 'schedule', 'defer_game_over',
})


def _read_tracked_stat(player: PlayerState, prop: str) -> int:
    if prop == 'hand_limit':
        return player.hand_limit()
    return int(getattr(player, prop, 0))


def read_player_property(
    self: GameEngine, target_id: int, prop: object, *, include_suppressed: bool = False,
) -> int:
    """Read a built-in or declared player property for the effect runtime."""
    if target_id < 0:
        return sum(
            self._get_player_property_value(pid, prop, include_suppressed=include_suppressed)
            for pid in range(len(self.players))
        )
    if not (0 <= target_id < len(self.players)):
        return 0
    ps = self.players[target_id]
    prop = str(prop or '')
    direct_stat = _DIRECT_STAT_ALIASES.get(prop)
    if direct_stat is not None:
        return _read_tracked_stat(ps, direct_stat)
    if prop == 'invincible':
        return 1 if bool(ps.invincible) else 0
    if prop in IMMUNITY_SUPPRESSED_COUNTS:
        if not include_suppressed and self._is_status_immune(target_id):
            return 0
        return _read_tracked_stat(ps, prop)
    if prop in ('untargetable', 'bandage_active', 'sponge_active', 'shovel_active',
                'negate_next_skill', 'nazar_active'):
        if not include_suppressed and self._is_status_immune(target_id):
            return 0
        return 1 if bool(getattr(ps, prop, False)) else 0
    if prop == 'skip_turn':
        if not include_suppressed and self._is_status_immune(target_id):
            return 0
        return int(getattr(ps, 'skip_turn', 0))
    if prop == 'base_max_health':
        return int(getattr(ps, 'base_max_health', 0))
    if prop == 'hand_size':
        return len(ps.hand)
    if prop == 'hand_limit':
        return _read_tracked_stat(ps, prop)
    if prop in ('extra_hand_limit_bonus', 'hand_limit_bonus'):
        return int(getattr(ps, 'extra_hand_limit_bonus', 0))
    if prop == 'deck_remaining':
        return len(ps.deck)
    if prop == 'deck_count':
        return len(ps.deck)
    if prop == 'discard_size':
        return len(ps.discard)
    if prop == 'discard_count':
        return len(ps.discard)
    if prop == 'exile_size':
        return len(ps.exile)
    if prop == 'exile_count':
        return len(ps.exile)
    if prop == 'equip_count':
        return len(ps.equipment)
    if prop == 'equipment_count':
        return len(ps.equipment)
    if prop in ('turn_damage_taken', 'turn_damage_dealt', 'last_turn_damage_taken',
                'last_turn_damage_dealt', 'total_damage_taken', 'total_damage_dealt'):
        return int(getattr(ps, prop, 0))
    # Round 69 / 批次 BH：**声明式自定义属性** —— 引擎不认识的属性名读玩家
    # ``custom_vars``（模组可自己定义计数器），写侧同一口径（见
    # ``_set_player_property_value``）。以前未知名字两边都静默无效。
    custom_vars = getattr(ps, 'custom_vars', None)
    if isinstance(custom_vars, dict) and prop:
        try:
            return int(self._scalar_value(custom_vars.get(prop, 0), 0) or 0)
        except (TypeError, ValueError):
            return 0
    return 0


def needs_container_snapshot(engine: GameEngine) -> bool:
    # Reading immunity can initialize the order of non-stacking equipment in
    # an older room. Keep that pre-effect pass even when the values are unused.
    return (
        any(player.equipment for player in engine.players)
        or engine.TRACKED_PLAYER_STATS is not TRACKED_PLAYER_STATS
        or getattr(engine._snapshot_player_stats, '__func__', None) is not snapshot_player_stats
        or getattr(engine._get_player_property_value, '__func__', None) is not read_player_property
    )


def snapshot_player_stats(engine: GameEngine) -> list[dict[str, int]]:
    snapshots = []
    read = engine._get_player_property_value
    stats = engine.TRACKED_PLAYER_STATS
    use_fields = getattr(read, '__func__', None) is read_player_property and stats is TRACKED_PLAYER_STATS
    for target_id, player in enumerate(engine.players):
        values = {}
        immune = None
        for prop in stats:
            if prop in IMMUNITY_SUPPRESSED_COUNTS:
                if immune is None:
                    immune = engine._is_status_immune(target_id)
                if immune:
                    values[prop] = 0
                    continue
                values[prop] = _read_tracked_stat(player, prop) if use_fields else read(
                    target_id, prop, include_suppressed=True,
                )
            else:
                values[prop] = _read_tracked_stat(player, prop) if use_fields else read(target_id, prop)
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
        use_fields = getattr(read, '__func__', None) is read_player_property
        for target_id in range(min(len(before), len(engine.players))):
            player = engine.players[target_id]
            immune = None
            for prop, old_value in before[target_id].items():
                suppressed = prop in IMMUNITY_SUPPRESSED_COUNTS
                if suppressed and immune is None:
                    immune = engine._is_status_immune(target_id)
                if suppressed and immune:
                    new_value = 0
                elif use_fields and player is not None and prop in _TRACKED_PLAYER_STAT_SET:
                    new_value = _read_tracked_stat(player, prop)
                elif suppressed:
                    new_value = read(target_id, prop, include_suppressed=True)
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
                player = engine.players[target_id] if 0 <= target_id < len(engine.players) else None
    finally:
        engine._stat_change_event_depth = depth


def notify_resource_changed(
    engine: GameEngine, source_id: int, target_id: int, resource: str, delta: int,
) -> None:
    if not delta or not getattr(engine, 'v2_event_hooks', None):
        return
    magnitude = abs(delta)
    engine._run_v2_event_hooks(
        'on_resource_changed',
        {
            'source_player': source_id,
            'target_player': target_id,
            'vars': {'resource': resource, 'delta': delta, 'amount': magnitude, 'target': target_id},
            'current_action': {'resource': resource, 'delta': delta},
        },
        magnitude,
    )


def transfer_resource(
    engine: GameEngine, player_id: int, card: CardInstance | None, params: dict,
    resource: str, log: str | bool | None, context: dict | None,
) -> None:
    """Move resources between two seats before dispatching either stat change."""
    from mod_runtime_v2 import _as_player_list, resolve_v2_target

    context = {**(context or {}), 'source_player': player_id}
    sources = _as_player_list(engine, resolve_v2_target(engine, context, params['source']))
    targets = _as_player_list(engine, resolve_v2_target(engine, context, params['target']))
    if len(sources) != 1 or len(targets) != 1 or sources == targets:
        return
    amount = engine._eval_int(player_id, params['amount'], card)
    received = engine._eval_int(player_id, params.get('receive', amount), card)
    if amount <= 0 or received <= 0:
        raise ValueError('resource transfer amounts must be positive')
    donor, recipient = engine.players[sources[0]], engine.players[targets[0]]
    available = getattr(donor, resource)
    if available < amount:
        return
    setattr(donor, resource, available - amount)
    if resource == 'magic':
        recipient.gain_magic(received)
    else:
        recipient.gain_elixir(received)
    if log:
        engine.log_msg(engine._format_step_log(log, donor=engine.pn(sources[0]), received=received))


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
