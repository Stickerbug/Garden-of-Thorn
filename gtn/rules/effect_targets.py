"""Target selectors shared by the native 1v1 and 2v2 effect paths."""

from __future__ import annotations

from typing import Any, TYPE_CHECKING

if TYPE_CHECKING:
    from cards import CardInstance
    from game_engine import GameEngine
    from game_engine_2v2 import GameEngine2v2


IMPLICIT_EVENT_TARGET = 1
CHOSEN_EVENT_TARGET = 2
_ALL_EVENT_TARGET_TYPES = IMPLICIT_EVENT_TARGET | CHOSEN_EVENT_TARGET
_CHOICE_TARGET_ALIASES = ('choice_target', 'selected_target', 'chosen_target')
_SOURCE_TARGET_ALIASES = ('event_source', 'source', 'last_actor', 'damage_source')
_WIDE_TARGET_ALIASES = (*_CHOICE_TARGET_ALIASES, 'target')
_CONTEXT_TARGET_ALIASES = (*_WIDE_TARGET_ALIASES, 'event_target', *_SOURCE_TARGET_ALIASES)
_RANDOM_SELECTABLE_ALIASES = ('random_selectable', 'random_selectable_player')
LEGACY_BOUNCE_CHOICE_KEYS = ('_desert_marble_targets', '_arctic_ricochet_targets')

# Serialized player-state keys retained for existing replays and snapshots.
_PENDING_TARGET_EXCLUSIONS = 'bio_job_application_pending'
ACTIVE_TARGET_EXCLUSIONS = 'bio_job_application_active'


def exclude_targets_next_turn(
    engine: GameEngine, player_id: int, card: CardInstance | None,
    actor_selector: Any, excluded_selector: Any, context: dict | None,
) -> None:
    excluded = engine._list_effect_targets(player_id, card, excluded_selector, context)
    if not excluded:
        return
    for actor in engine._list_effect_targets(player_id, card, actor_selector, context):
        variables = engine.players[actor].custom_vars
        pending = variables.get(_PENDING_TARGET_EXCLUSIONS, [])
        if not isinstance(pending, list):
            pending = [pending]
        variables[_PENDING_TARGET_EXCLUSIONS] = pending + excluded


def begin_turn_target_exclusions(engine: GameEngine, player_id: int) -> None:
    variables = engine.players[player_id].custom_vars
    pending = variables.pop(_PENDING_TARGET_EXCLUSIONS, [])
    if not isinstance(pending, list):
        pending = [pending]
    variables[ACTIVE_TARGET_EXCLUSIONS] = [
        int(seat) for seat in pending
        if str(seat).lstrip('-').isdigit() and engine._valid_player_id(seat)
    ]


def target_is_excluded(engine: GameEngine, player_id: int, target_id: int) -> bool:
    if not 0 <= player_id < len(engine.players):
        return False
    excluded = engine.players[player_id].custom_vars.get(ACTIVE_TARGET_EXCLUSIONS)
    if excluded is None:
        return False
    if not isinstance(excluded, list):
        excluded = [excluded]
    try:
        return target_id in [int(seat) for seat in excluded]
    except (TypeError, ValueError, OverflowError):
        return False


def event_target_references(value: Any, *, stop_after_first: bool = False) -> int:
    """Read which target selectors occur in a card's effect tree."""
    return _scan_target_references(value, 0, True, stop_after_first)


def _scan_target_references(
    value: Any, depth: int, include_implicit: bool, stop_after_first: bool,
) -> int:
    if depth > 20:
        return 0
    if isinstance(value, str):
        if value in _CHOICE_TARGET_ALIASES:
            return CHOSEN_EVENT_TARGET
        if include_implicit and value in ('target', 'event_target'):
            return IMPLICIT_EVENT_TARGET
        return 0

    references = 0
    if isinstance(value, dict):
        for key, child in value.items():
            # A request's type and a step's name are not implicit target selectors.
            child_include_implicit = include_implicit and key not in ('op', 'type')
            references |= _scan_target_references(child, depth + 1, child_include_implicit, stop_after_first)
            if references and (stop_after_first or references == _ALL_EVENT_TARGET_TYPES):
                break
    elif isinstance(value, (list, tuple)):
        for child in value:
            references |= _scan_target_references(child, depth + 1, include_implicit, stop_after_first)
            if references and (stop_after_first or references == _ALL_EVENT_TARGET_TYPES):
                break
    return references


def resolve_bound_target(
    engine: GameEngine, player_id: int, selector: Any,
) -> int | list[int] | None:
    """Resolve selectors bound to a play, equipment, card, or effect value."""
    if not isinstance(selector, (str, dict)):
        return None
    ref = engine._selector_ref(selector)
    if ref in engine.BOUNCE_SELECTOR_REFS:
        return engine._resolve_bounce_sequence(player_id, selector)
    # This selector historically accepts ref/op/type in a mapping, while
    # `selector` alone is accepted for other bound operations such as bounce.
    if ref in _RANDOM_SELECTABLE_ALIASES and (
        isinstance(selector, str) or selector.get('ref') or selector.get('op') or selector.get('type')
    ):
        return engine._random_selectable_target(player_id, selector if isinstance(selector, dict) else {})
    if ref in engine.LOWEST_HEALTH_ENEMY_SELECTORS:
        return engine._jurassic_lowest_selectable_enemy(player_id)
    if ref in engine.EQUIPMENT_TARGET_SELECTORS:
        return engine._resolve_equipment_target_selector(player_id, selector)
    if ref in engine.EQUIPMENT_OWNER_SELECTORS:
        return engine._resolve_equipment_owner_selector(player_id)
    if ref in engine.TEAM_MEMBERS_SELECTORS:
        return engine._resolve_team_members_selector(player_id, selector)
    if not isinstance(selector, dict):
        return None
    context_target = engine._resolve_context_var_target(selector)
    if context_target is not None:
        return context_target
    raw_player = engine._resolve_raw_player_selector(selector)
    if raw_player is not None:
        return raw_player
    if selector.get('ref') == 'card_owner':
        card = engine._resolve_card_ref(player_id, selector.get('card'), None)
        owner_id, _, _ = engine._find_card_location(card)
        return player_id if owner_id is None else owner_id
    return None


def recorded_play_targets(engine: GameEngine, context: Any) -> list[int]:
    """Read the chosen seats in recorded order, ignoring invalid or repeated IDs."""
    wide = context.get('wide_strike_targets') if isinstance(context, dict) else None
    if not isinstance(wide, list):
        return []
    targets = []
    for raw_target in wide:
        try:
            target_id = int(raw_target)
        except (TypeError, ValueError):
            continue
        if engine._valid_player_id(target_id) and target_id not in targets:
            targets.append(target_id)
    return targets


def _single_effect_targets(
    engine: GameEngine, player_id: int, card: CardInstance | None, selector: Any, context: dict,
) -> list[int]:
    if isinstance(selector, str):
        key = selector.strip().lower()
        if key == 'wide_strike_targets':
            expanded = []
            for target_id in engine._wide_strike_target_ids(player_id, card):
                if target_id not in expanded:
                    expanded.append(target_id)
            if expanded:
                return expanded
        if key in ('target', 'event_target', 'chosen_target', 'choice_target', 'wide_strike_targets'):
            recorded = recorded_play_targets(engine, context)
            if recorded:
                return recorded
    try:
        raw_targets = engine._resolve_targets(player_id, selector)
    except Exception:
        return []
    return [target_id for target_id in raw_targets if engine._valid_player_id(target_id)]


def _append_effect_targets(
    engine: GameEngine, player_id: int, card: CardInstance | None, selectors: list | tuple | set,
    context: dict, targets: list[int],
) -> None:
    for item in selectors:
        if isinstance(item, (list, tuple, set)):
            _append_effect_targets(engine, player_id, card, item, context, targets)
            continue
        for target_id in _single_effect_targets(engine, player_id, card, item, context):
            if target_id not in targets:
                targets.append(target_id)


def list_effect_targets(
    engine: GameEngine, player_id: int, card: CardInstance | None, selector: Any, context: Any = None,
) -> list[int]:
    """Expand an engine selector, keeping the first occurrence from nested groups."""
    if not isinstance(context, dict):
        context = getattr(engine, '_active_effect_context', {}) or {}
    if isinstance(selector, (list, tuple, set)):
        targets: list[int] = []
        _append_effect_targets(engine, player_id, card, selector, context, targets)
        return targets
    return _single_effect_targets(engine, player_id, card, selector, context)


def data_step_targets(
    engine: GameEngine, player_id: int, card: CardInstance | None, selector: Any, context: Any = None,
) -> list[int]:
    """Resolve runtime context first, falling back to older engine selectors."""
    try:
        from mod_runtime_v2 import _as_player_list, resolve_v2_target

        runtime_context = dict(context) if isinstance(context, dict) else {}
        runtime_context.setdefault('source_player', player_id)
        targets = _as_player_list(engine, resolve_v2_target(engine, runtime_context, selector))
    except Exception:
        targets = []
    if not targets:
        targets = engine._list_effect_targets(player_id, card, selector, context)
    return [target_id for target_id in targets if engine._valid_player_id(target_id)]


def resolve_step_targets(
    engine: GameEngine, player_id: int, card: CardInstance | None, selector: Any, context: Any = None,
) -> list[int]:
    """Expand known groups while retaining single-target behavior for other selectors."""
    if isinstance(selector, (list, tuple, set)) or (
        isinstance(selector, str) and selector.strip().lower() in engine._MULTI_TARGET_SELECTORS
    ):
        return engine._list_effect_targets(player_id, card, selector, context)
    target_id = engine._resolve_target(player_id, selector)
    return [target_id] if engine._valid_player_id(target_id) else []


def _append_secondary_target_ids(
    targets: list[int], seats: int, raw_targets: Any,
    conversion_errors: type[Exception] | tuple[type[Exception], ...] = (TypeError, ValueError),
) -> None:
    for raw_target in raw_targets:
        try:
            target_id = int(raw_target)
        except conversion_errors:
            continue
        if 0 <= target_id < seats and target_id not in targets:
            targets.append(target_id)


def _prepared_bounce_targets(choice: dict) -> list | tuple:
    for key in ('_bounce_targets', '_arctic_ricochet_targets', '_desert_marble_targets'):
        candidate = choice.get(key)
        if isinstance(candidate, list) and candidate:
            return candidate
    return ()


def bounce_target_ids(engine: GameEngine, card: CardInstance | None, choice: dict | None) -> list[int]:
    """Read the prepared targets across all supported choice formats."""
    targets: list[int] = []
    if engine._bounce_params_for_card(card) and isinstance(choice, dict):
        _append_secondary_target_ids(targets, len(engine.players), _prepared_bounce_targets(choice))
    return targets


def secondary_attack_target_ids(engine: GameEngine, card: CardInstance | None, choice: dict | None) -> list[int]:
    """Resolve response seats in Marble, Ricochet and common bounce order."""
    params = engine._bounce_params_for_card(card)
    if not params:
        return []
    targets: list[int] = []
    seats = len(engine.players)
    if str(params.get('secondary_target_key') or '') == '_desert_marble_targets' and isinstance(choice, dict):
        _append_secondary_target_ids(targets, seats, choice.get('_desert_marble_targets', ()), Exception)
    spec = engine._bounce_selector_spec(params)
    # The historical Ricochet reader evaluates this expression even without a saved choice.
    repeats = 1 if spec['count_from'] == 'positive_hits' else engine._eval_int(0, spec['count'], card, 0)
    if isinstance(choice, dict):
        if repeats > 0:
            _append_secondary_target_ids(targets, seats, choice.get('_arctic_ricochet_targets', ()))
        _append_secondary_target_ids(targets, seats, _prepared_bounce_targets(choice))
    return targets


def prepare_play_bounce_targets(
    engine: GameEngine, player_id: int, card: CardInstance | None, choice: dict | None,
    *, declared_only: bool = False,
) -> dict | None:
    """Prepare the bounce sequence and its historical choice keys."""
    params = engine._bounce_params_for_card(card)
    if not params:
        return choice
    declared_key = str(params.get('secondary_target_key') or '')
    has_legacy_key = declared_key in engine.DECLARED_SECONDARY_KEYS
    if declared_only and not has_legacy_key:
        return choice

    updated = dict(choice or {})
    primary = engine._choice_target_from_choice(updated, -1)
    if has_legacy_key:
        if not isinstance(updated.get(declared_key), list):
            # Older declarations draw with self allowed and exclude the previous seat.
            updated[declared_key] = engine._random_nonrepeating_attack_targets(
                player_id, engine._bounce_prepare_count(player_id, card, params), primary,
            )
        card._desert_marble_bounce_cursor = 0
        card._desert_marble_previous_target = primary

    if not isinstance(updated.get('_bounce_targets'), list):
        for key in LEGACY_BOUNCE_CHOICE_KEYS:
            candidate = updated.get(key)
            if isinstance(candidate, list) and candidate:
                updated['_bounce_targets'] = list(candidate)
                break
        else:
            spec = engine._bounce_selector_spec(params)
            updated['_bounce_targets'] = engine._random_nonrepeating_attack_targets(
                player_id, engine._bounce_prepare_count(player_id, card, params), primary,
                allow_self=spec['allow_self'], exclude_previous=spec['exclude_previous'],
            )
    card._bounce_cursor = 0
    card._bounce_previous_target = primary
    if not declared_only and not isinstance(updated.get('_arctic_ricochet_targets'), list):
        updated['_arctic_ricochet_targets'] = list(updated['_bounce_targets'] or ())
    return updated


def prepare_declared_secondary_targets(
    engine: GameEngine, player_id: int, card: CardInstance | None, choice: dict | None,
) -> dict | None:
    return prepare_play_bounce_targets(engine, player_id, card, choice, declared_only=True)


def _resolution_targets_for_actor(engine: GameEngine, player_id: int) -> dict | None:
    snapshot = getattr(engine, '_card_resolution_target_snapshot', None)
    if (
        isinstance(snapshot, dict)
        and int(getattr(engine, '_card_resolution_depth', 0) or 0) > 0
        and snapshot.get('player_id') == player_id
    ):
        return snapshot
    return None


def is_locked_team_target(engine: GameEngine2v2, player_id: int, target_id: int) -> bool:
    snapshot = _resolution_targets_for_actor(engine, player_id)
    return bool(
        snapshot is not None and snapshot.get('selected_target') == target_id
        and engine._is_valid_player_id(target_id)
    )


def wide_strike_target_ids(
    engine: GameEngine, player_id: int, card: CardInstance | None, *, effective_flags: set[str] | None = None,
) -> list[int]:
    """Read a committed spread or select its seats in their original order."""
    num_players = len(getattr(engine, 'players', ()) or ())
    snapshot = _resolution_targets_for_actor(engine, player_id)
    locked_target = None
    if snapshot is not None:
        targets = snapshot.get('wide_targets')
        if isinstance(targets, list) and snapshot.get('card_instance_id') == getattr(card, 'instance_id', None):
            return [int(target_id) for target_id in targets if isinstance(target_id, int) and 0 <= target_id < num_players]
        if engine.KEEP_SELECTED_TARGET_DURING_RESOLUTION:
            locked_target = snapshot.get('selected_target')

    if effective_flags is None:
        effective_flags = engine._effective_card_flags(card)
    allow_self = 'self_target' in effective_flags
    return [
        target_id for target_id in range(num_players)
        if (target_id != player_id or allow_self)
        and (
            (target_id == locked_target and engine._is_valid_player_id(target_id))
            or engine._target_can_be_selected(player_id, target_id, allow_self=allow_self)
        )
    ]


def resolve_group_targets(engine: GameEngine, player_id: int, selector: str) -> list[int] | None:
    if selector in ('all_players', 'all'):
        return list(range(len(engine.players)))
    if selector in ('all_others', 'all_except_self', 'everyone_else'):
        return [
            target_id for target_id in range(len(engine.players))
            if engine._target_can_be_selected(player_id, target_id, allow_self=False)
        ]
    if selector in ('all_selectable', 'all_targets', 'every_selectable'):
        return [
            target_id for target_id in range(len(engine.players))
            if engine._target_can_be_selected(player_id, target_id, allow_self=True)
        ]
    if selector in ('play_targets', 'action_targets', 'chosen_targets', 'target_players'):
        recorded = recorded_play_targets(engine, getattr(engine, '_active_effect_context', None))
        if recorded:
            return recorded
        target_id = engine._resolve_target(player_id, 'target')
        return [target_id] if engine._valid_player_id(target_id) else []
    if selector == 'all_friendlies':
        # Team membership survives elimination. Only selectable groups filter it.
        return [
            target_id for target_id in range(len(engine.players))
            if engine._same_timer_side(player_id, target_id)
        ]
    return None


def _wide_strike_effect_card(self: GameEngine) -> CardInstance | None:
    context = getattr(self, '_active_effect_context', None)
    if isinstance(context, dict):
        card = context.get('card') or context.get('event_card')
        if card is not None:
            return card
    return self._v2_active_damage_card()


def is_duel_reference_target(self: GameEngine, player_id: int, target_id: int) -> bool:
    """An explicit duel seat stays addressable even if it cannot be selected."""
    return 0 <= target_id < len(self.players)


def resolve_mode_targets(self: GameEngine, player_id: int, target_str: Any) -> list[int]:
    """Expand mode selectors after the shared bound and group selectors."""
    if isinstance(target_str, int):
        return [target_str] if self._is_valid_effect_target(player_id, target_str) else []
    if target_str in _WIDE_TARGET_ALIASES:
        context = getattr(self, '_active_effect_context', None)
        wide_targets = context.get('wide_strike_targets') if isinstance(context, dict) else None
        if isinstance(wide_targets, list):
            valid_target = self._is_valid_effect_target
            return [int(tid) for tid in wide_targets if isinstance(tid, int) and valid_target(player_id, tid)]
    if target_str in _CONTEXT_TARGET_ALIASES:
        # Bound selectors were already handled before entering mode resolution.
        tid = self._resolve_mode_target(player_id, target_str)
        return [] if tid < 0 else [tid]
    return self._resolve_relative_targets(player_id, target_str)


def resolve_duel_target(self: GameEngine, player_id: int, target_str: Any) -> int:
    if isinstance(target_str, int):
        return target_str if 0 <= target_str < len(self.players) else -1
    context = getattr(self, '_active_effect_context', {}) or {}
    if target_str in _WIDE_TARGET_ALIASES:
        target_id = self._selected_choice_target(-1)
        if target_str == 'target':
            valid_choice = self._target_can_be_selected(player_id, target_id, allow_self=True)
        else:
            valid_choice = 0 <= target_id < len(self.players)
        if valid_choice:
            return target_id
        try:
            context_target = int(context.get('target_id', -1))
        except Exception:
            context_target = -1
        return context_target if 0 <= context_target < len(self.players) else -1
    if target_str == 'event_target':
        return int(context.get('target_id', player_id))
    if target_str in _SOURCE_TARGET_ALIASES:
        return int(context.get('source_id', player_id))
    if not target_str or target_str == 'self':
        return player_id
    if target_str == 'enemy':
        enemy_id = 1 - player_id
        return enemy_id if self._target_can_be_selected(player_id, enemy_id, allow_self=False) else -1
    if target_str == 'both':
        return -1
    if target_str == 'random':
        from gtn.rules.declared_card_effects import forced_random_target
        return forced_random_target(self, player_id, [player_id, 1 - player_id])
    if target_str == 'wide_strike_targets':
        active_card = _wide_strike_effect_card(self)
        for target_id in self._wide_strike_target_ids(player_id, active_card):
            if self._valid_player_id(target_id):
                return target_id
        return player_id
    # Round 72 / 批次 BM：不认识的选择器照旧返回自己（单目标调用方遍地都是，
    # 返回 -1 会引出越界访问），但会报一条模组运行错误提示写法有问题。
    self._is_unknown_target_selector(target_str)
    return player_id


def resolve_duel_relative_targets(self: GameEngine, player_id: int, target_str: Any) -> list[int]:
    if target_str in ('both', 'random_side'):
        return [0, 1]
    if target_str == 'wide_strike_targets':
        active_card = _wide_strike_effect_card(self)
        return [
            tid for tid in self._wide_strike_target_ids(player_id, active_card)
            if self._valid_player_id(tid)
        ]
    if target_str in ('friendly', 'self', None, '', 'teammate', 'random_friendly'):
        return [player_id]
    if target_str in ('enemy', 'all_enemies', 'random_enemy'):
        enemy_id = 1 - player_id
        return [enemy_id] if self._target_can_be_selected(player_id, enemy_id, allow_self=False) else []
    if target_str == 'random_player':
        from gtn.rules.declared_card_effects import forced_random_target
        target_id = forced_random_target(self, player_id, [0, 1])
        return [target_id] if target_id >= 0 else []
    # Unrecognized plural selectors hit nobody and still report their error.
    if self._is_unknown_target_selector(target_str):
        return []
    rid = self._resolve_target(player_id, target_str)
    return [] if rid == -1 else [rid]


def resolve_team_target(self: GameEngine2v2, player_id: int, target_str: Any) -> int:
    if isinstance(target_str, int):
        return target_str if self._is_valid_effect_target(player_id, target_str) else -1
    context = getattr(self, '_active_effect_context', {}) or {}
    if target_str in _CHOICE_TARGET_ALIASES:
        target_id = self._selected_choice_target(player_id)
        return target_id if self._is_valid_effect_target(player_id, target_id) else -1
    if target_str == 'target':
        selected = self._selected_choice_target(-1)
        if self._is_valid_effect_target(player_id, selected):
            return selected
        target_id = self._normalize_player_id(context.get('target_id', player_id))
        return target_id if self._is_valid_effect_target(player_id, target_id) else -1
    if target_str == 'event_target':
        target_id = self._normalize_player_id(context.get('target_id', player_id))
        return target_id if self._is_valid_effect_target(player_id, target_id) else -1
    if target_str in _SOURCE_TARGET_ALIASES:
        source_id = self._normalize_player_id(context.get('source_id', player_id))
        return source_id if self._is_valid_player_id(source_id) and self.players[source_id].health > 0 else -1
    if target_str in ('friendly', 'enemy') and getattr(self, '_active_choice', None):
        selected = self._active_choice.get('target_player')
        if self._is_valid_effect_target(player_id, selected):
            return selected
    if target_str is None or target_str == '' or target_str == 'self':
        return player_id if self._is_valid_effect_target(player_id, player_id) else -1
    if target_str == 'enemy':
        enemies = self.get_enemies(player_id)
        for enemy_id in enemies:
            if self._is_valid_enemy_target(player_id, enemy_id):
                return enemy_id
        return -1
    if target_str == 'both':
        return -1
    if target_str == 'random':
        enemies = self.get_enemies(player_id)
        enemies = [enemy_id for enemy_id in enemies if self._is_valid_enemy_target(player_id, enemy_id)]
        from gtn.rules.declared_card_effects import forced_random_target
        return forced_random_target(self, player_id, enemies)
    if target_str == 'teammate':
        teammate_id = self.get_teammate(player_id)
        return teammate_id if self._is_valid_effect_target(player_id, teammate_id) else -1
    return player_id if self._is_valid_effect_target(player_id, player_id) else -1


def resolve_team_relative_targets(self: GameEngine2v2, player_id: int, target_str: Any) -> list[int]:
    if target_str in ('friendly', 'enemy') and getattr(self, '_active_choice', None):
        selected = self._active_choice.get('target_player')
        if self._is_valid_effect_target(player_id, selected):
            return [selected]
    if target_str in ('both', 'random_side'):
        return [i for i, p in enumerate(self.players) if p.health > 0]
    if target_str in ('friendly', 'self', None, ''):
        return [player_id] if self._is_valid_effect_target(player_id, player_id) else []
    if target_str == 'teammate':
        mate = self.get_teammate(player_id)
        return [mate] if self._is_valid_effect_target(player_id, mate) else []
    if target_str == 'enemy':
        return [i for i in self.get_enemies(player_id) if self._is_valid_enemy_target(player_id, i)]
    if target_str == 'all_enemies':
        return [i for i in self.get_all_enemies(player_id) if self._is_valid_enemy_target(player_id, i)]
    if target_str == 'random_friendly':
        team = self.teams[self.team_of(player_id)]
        alive = [p for p in team if self.players[p].health > 0]
        from gtn.rules.declared_card_effects import forced_random_target
        target_id = forced_random_target(self, player_id, alive)
        return [target_id] if target_id >= 0 else []
    if target_str == 'random_enemy':
        enemies = [i for i in self.get_enemies(player_id) if self._is_valid_enemy_target(player_id, i)]
        from gtn.rules.declared_card_effects import forced_random_target
        target_id = forced_random_target(self, player_id, enemies)
        return [target_id] if target_id >= 0 else []
    if target_str == 'random_player':
        alive = [i for i, p in enumerate(self.players) if p.health > 0]
        from gtn.rules.declared_card_effects import forced_random_target
        target_id = forced_random_target(self, player_id, alive)
        return [target_id] if target_id >= 0 else []
    tid = self._resolve_target(player_id, target_str)
    if tid == -1:
        return []
    return [tid] if self._is_valid_effect_target(player_id, tid) else []
