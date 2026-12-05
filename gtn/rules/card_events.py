"""Dispatch battle card listeners and package hooks, including damage and draws."""

from __future__ import annotations

import math
from collections.abc import Callable, Iterable
from typing import TYPE_CHECKING, Any

from cards import CardInstance
from gtn.rules.card_declarations import card_resource_id
from gtn.rules.damage_types import (
    DAMAGE_TAG_BATTERY, DAMAGE_TAG_FIRE, DAMAGE_TAG_PHYSICAL, DAMAGE_TAG_POISON,
    DAMAGE_TYPE_MAGIC, DAMAGE_TYPE_PHYSICAL,
    damage_type_tag, infer_damage_type,
)
from gtn.rules.effect_targets import CHOSEN_EVENT_TARGET, event_target_references
from gtn.rules.equipment_draw_damage import settle_draw_damage
from gtn.rules.equipment_placement import TRANSFORMED_EQUIPMENT_CARD_ID
from gtn.rules.game_engine_state import apply_card_power_value
from gtn.rules.timed_effects import run_scheduled_event
from gtn.rules.runtime_inputs import (
    PLAYER_TARGET_KEYS, card_event_declaration, choice_card_instance_ids, first_numeric_player_target,
    iter_live_cards_by_instance_id,
)
from mod_runtime_v2 import event_condition_allows, run_v2_event
from mod_spec_v2 import (
    EQUIPMENT_ATTACK_DAMAGE_EVENT, EQUIPMENT_CARD_EXILED_EVENT, EQUIPMENT_CARD_SETTLED_EVENT,
    EQUIPMENT_CARD_USED_EVENT, EQUIPMENT_COMBINE_COPIES, DAMAGE_PRE_EVENT, DAMAGE_TAKEN_EVENT,
    EQUIPMENT_HEALTH_LOSS_EVENT, GAIN_PRE_EVENT, VALID_EVENT_HOOKS,
)

if TYPE_CHECKING:
    from game_engine import GameEngine
    from gtn.rules.game_engine_state import EquipmentInstance


_MISSING = object()
_EVENT_USES = '_event_uses'
PACKAGE_HOOK_NAMES = {
    'resource_spent': 'on_resource_spent',
    'player_stat_changed': 'on_player_stat_changed',
    'equipment_triggered': 'on_equipment_trigger',
    'equipment_destroyed': 'on_equipment_destroy',
}

EVENT_HOOK_SYNONYM_GROUPS = (
    ('after_play_card', 'on_card_play'),
    ('after_damage', 'on_damage', 'on_damage_taken', 'on_damage_dealt'),
    ('on_status_added', 'status_added'),
    ('turn_start', 'on_turn_start'),
    ('turn_end', 'on_turn_end'),
    ('on_game_start', 'on_match_start'),
)

_V2_HOOK_ALIASES = {
    **{name: frozenset((name,)) for name in VALID_EVENT_HOOKS},
    **{name: group for group in map(frozenset, EVENT_HOOK_SYNONYM_GROUPS) for name in group},
}


def _hook_order(hook: dict) -> tuple[int, str]:
    priority = hook.get('priority', 0)
    return (int(priority) if isinstance(priority, int) else 0, str(hook.get('_mod_id', '')))


def v2_hooks_for(engine: GameEngine, hook_name: str) -> list[dict]:
    """Select live registrations with their existing stable priority order."""
    registered = getattr(engine, 'v2_event_hooks', None)
    if not registered:
        return []
    wanted = _V2_HOOK_ALIASES.get(hook_name)
    if wanted is None:
        wanted = {hook_name}
    hooks = [hook for hook in registered if isinstance(hook, dict) and hook.get('hook') in wanted]
    hooks.sort(key=_hook_order)
    return hooks


def v2_hook_filter_matches(self: GameEngine, hook: dict, context: dict) -> bool:
    flt = hook.get('filter')
    if not isinstance(flt, dict) or not flt:
        return True
    action = context.get('current_action') if isinstance(context.get('current_action'), dict) else {}
    card = context.get('card')
    for key, expected in flt.items():
        if key == 'damage_tag':
            expected_tag = str(expected)
            damage_tags = action.get('damage_tags')
            if not isinstance(damage_tags, list):
                damage_tags = [action.get('damage_tag')]
            if expected_tag not in [str(tag) for tag in damage_tags if tag is not None]:
                return False
        elif key in ('damage_kind', 'kind'):
            if str(action.get('damage_kind') or '') != str(expected):
                return False
        elif key == 'exile_reason':
            if not self._event_requirement_matches({key: expected}, action):
                return False
        elif key == 'card_type':
            if not card or str(getattr(card, 'card_type', '')) != str(expected):
                return False
        elif key in ('card_tag', 'tag'):
            if str(expected) not in self._effective_card_flags(card):
                return False
        elif key == 'card_id':
            if not card or card_resource_id(card) != expected:
                return False
        elif key == 'card_var':
            if expected not in (getattr(card, 'custom_vars', None) or {}):
                return False
        elif key in ('source', 'source_player'):
            if str(context.get('source_player')) != str(expected):
                return False
        elif key in ('target', 'target_player'):
            if str(context.get('target_player')) != str(expected):
                return False
    return True


def v2_card_hook_context(
    self: GameEngine, hook_name: str, player_id: int, card: CardInstance, choice: dict | None = None,
) -> dict:
    target_id = first_numeric_player_target(choice)
    target_explicit = target_id is not None
    if target_id is None or not (0 <= target_id < len(self.players)):
        target_id = 1 - player_id if len(self.players) == 2 else -1
    if not (0 <= target_id < len(self.players)):
        target_id = -1
    return {
        'source_player': player_id,
        'target_player': target_id,
        'target_player_explicit': target_explicit,
        'card': card,
        'room': getattr(self, 'room', None),
        'loadout': getattr(self, 'v2_loadout', None),
        'vars': {
            'card_id': getattr(card, 'def_id', ''),
            'card_type': getattr(card, 'card_type', ''),
            'choice': choice or {},
        },
        'last_damage': 0,
        'current_event': hook_name,
        'current_action': {
            'card_id': getattr(card, 'def_id', ''),
            'card_type': getattr(card, 'card_type', ''),
            'choice': choice or {},
        },
    }


def run_v2_play_hook(
    self: GameEngine, hook_name: str, player_id: int, card: CardInstance, choice: dict | None = None,
):
    if not getattr(self, 'v2_event_hooks', None):
        return None
    context = self._v2_card_hook_context(hook_name, player_id, card, choice)
    return self._run_v2_event_hooks(hook_name, context, None)


def run_v2_event_hooks(self: GameEngine, hook_name: str, context: dict | None = None, event_value=None):
    hooks = self._v2_hooks_for(hook_name)
    if not hooks:
        return event_value
    ctx = dict(context or {})
    ctx.setdefault('source_player', 0)
    ctx.setdefault('target_player', None)
    ctx.setdefault('card', None)
    ctx.setdefault('room', getattr(self, 'room', None))
    ctx.setdefault('loadout', getattr(self, 'v2_loadout', None))
    ctx.setdefault('vars', {})
    ctx.setdefault('last_damage', 0)
    ctx.setdefault('current_event', hook_name)
    ctx.setdefault('current_action', {})
    if event_value is not None:
        ctx['event_value'] = event_value
        ctx.setdefault('vars', {})['event_value'] = event_value
    for hook in hooks:
        if not self._v2_hook_filter_matches(hook, ctx):
            continue
        steps = hook.get('steps', [])
        if not isinstance(steps, list):
            continue
        ctx['current_hook'] = hook
        result = run_v2_event(self, ctx, {'steps': steps})
        if isinstance(result, dict) and result.get('needs_v2_ui'):
            self._log_mod_runtime_error(
                'v2_event_hook',
                RuntimeError('event_hooks cannot request UI; use card/status/opening_event events instead'),
                ctx.get('source_player'),
                ctx.get('card'),
            )
            break
        if getattr(self, 'game_over', False):
            break
    return ctx.get('event_value', event_value)


def dispatch_zone_entry_hook(
    self: GameEngine, hook_name: str, owner_id: int,
    subject: CardInstance | EquipmentInstance | None, *, equipment: bool = False, **fields: Any,
) -> None:
    """Publish the original zone hook payload after the card enters the zone."""
    if not getattr(self, 'v2_event_hooks', None):
        return
    card = getattr(subject, 'card_instance', None) if equipment else subject
    def_id = getattr(card, 'def_id', '')
    subject_key = 'equipment' if equipment else 'card'
    self._run_v2_event_hooks(
        hook_name,
        {
            'source_player': owner_id,
            'target_player': owner_id,
            'vars': {subject_key: subject, 'def_id': def_id, 'owner': owner_id, **fields},
            'current_action': {'def_id': def_id, **fields},
        },
        def_id,
    )


def note_equipment_equipped(self: GameEngine, owner_id: int, eq: EquipmentInstance | None) -> None:
    if eq is not None:
        dispatch_zone_entry_hook(self, 'on_equipment_equipped', owner_id, eq, equipment=True)


def draw_cards_with_v2_hooks(
    self: GameEngine, player_id: int, count: int, reason: str = '',
) -> list[CardInstance]:
    """Run the draw batch hooks around the ordinary per-card draw callbacks."""
    if not (0 <= player_id < len(self.players)):
        return []
    context = {
        'source_player': player_id,
        'target_player': player_id,
        'vars': {'count': count, 'reason': reason},
        'current_action': {'count': count, 'reason': reason},
    }
    next_count = self._run_v2_event_hooks('before_draw', context, count)
    try:
        next_count = max(0, int(next_count))
    except Exception:
        next_count = max(0, int(count or 0))
    if getattr(self, 'pending_v2_ui', None):
        return []
    drawn = self.players[player_id].draw_cards(next_count)
    context['vars']['drawn'] = len(drawn)
    context['current_action']['drawn'] = len(drawn)
    self._run_v2_event_hooks('after_draw', context, len(drawn))
    return drawn


def handle_draw_callback(self: GameEngine, player_id: int, card: CardInstance | None) -> None:
    """Run hand growth, the per-card draw hook and its damage in order."""
    if not (0 <= player_id < len(getattr(self, 'players', []))):
        return
    for hand_card in list(getattr(self.players[player_id], 'hand', []) or []):
        if self._card_has_flag(hand_card, 'grows_on_draw'):
            apply_card_power_value(hand_card, max(0, int(getattr(hand_card, 'power_value', 0) or 0)) + 1)
    self._run_v2_event_hooks('after_draw', {
        'source_player': player_id,
        'target_player': player_id,
        'vars': {'player_id': player_id, 'drawn_card': card.def_id if card else ''},
    })
    settle_draw_damage(self, player_id)


def _event_side_matches(engine: GameEngine, first_id: int, second_id: int, relation: str) -> bool:
    if relation in ('teammate', 'ally'):
        return engine._same_timer_side(first_id, second_id) and second_id != first_id
    if relation in ('friendly', 'same_side'):
        return engine._same_timer_side(first_id, second_id)
    if relation == 'enemy':
        return engine._opposite_timer_side(first_id, second_id)
    return False


def event_relation_matches(engine: GameEngine, listener_owner: int, actor_id: int, relation: str) -> bool:
    relation = str(relation or 'any')
    if relation in ('any', 'all', 'both'):
        return 0 <= actor_id < len(engine.players)
    if relation in ('self', 'owner'):
        return actor_id == listener_owner
    return _event_side_matches(engine, listener_owner, actor_id, relation)


def card_target_reaction_relation(engine: GameEngine, actor_id: int, target_id: int, relation: str) -> bool:
    relation = str(relation or 'any')
    if relation in ('any', 'all', 'both'):
        return engine._valid_player_id(actor_id)
    if relation in ('self', 'owner'):
        return actor_id == target_id
    return _event_side_matches(engine, actor_id, target_id, relation)


def trigger_card_target_reactions(
    engine: GameEngine, player_id: int, card: CardInstance | None, choice: dict | None = None,
) -> None:
    """Run the ``card_targeted`` reactions of equipment on every selected target.

    The engine owns the event ("this play selected that player") and the
    packs own the reaction body and its relation filter, so cards like the
    Vampire Fang keep working without the engine matching the card id.
    """
    if card is None:
        return
    for selected_id in engine._selected_player_targets_for_play(player_id, card, choice):
        for owner_id, eq in list(engine._iter_equipment_targeting_player(selected_id)):
            reaction_def = engine._get_v2_event_def(eq.card_def, 'on_card_targeted')
            if not reaction_def:
                if not engine._has_card_event(eq.card_def, 'card_targeted'):
                    continue
                reaction_def = {}
            relation = reaction_def.get('relation', 'any') if isinstance(reaction_def, dict) else 'any'
            if not engine._card_target_reaction_relation(player_id, selected_id, relation):
                continue
            engine._run_card_event(owner_id, eq.card_instance, 'card_targeted', None, {
                'source_id': player_id,
                'target_id': selected_id,
                'target_player_explicit': True,
                'event_card': card,
                'event_choice': dict(choice or {}) if isinstance(choice, dict) else {},
            })


def event_wrapper_matches(
    engine: GameEngine, owner_id: int, event_name: str, params: dict, extra_context: dict | None,
) -> bool:
    context = extra_context or {}
    relation = str(params.get('relation', 'any') or 'any')
    actor_id = int(context.get('source_id', owner_id))
    if event_name in ('equipment_destroyed', 'player_stat_changed'):
        actor_id = int(context.get('target_id', actor_id))
    if not engine._event_relation_matches(owner_id, actor_id, relation):
        return False
    if event_name == 'card_used':
        expected_type = str(params.get('card_type', 'any') or 'any')
        actual_type = str(context.get('event_card_type', '') or '')
        if expected_type != 'any' and actual_type != expected_type:
            return False
    if event_name == 'resource_spent':
        expected_resource = str(params.get('resource', 'elixir') or 'elixir')
        actual_resource = str(context.get('resource', '') or '')
        if expected_resource != actual_resource:
            return False
        threshold = max(1, engine._eval_int(owner_id, params.get('amount', 1), None, 1))
        if int(context.get('amount', 0) or 0) < threshold:
            return False
    if event_name == 'player_stat_changed':
        expected_prop = str(params.get('property', 'health') or 'health')
        actual_prop = str(context.get('property', '') or '')
        if expected_prop != actual_prop:
            return False
        expected_dir = str(params.get('direction', 'change') or 'change')
        actual_dir = str(context.get('direction', 'change') or 'change')
        if expected_dir != 'change' and expected_dir != actual_dir:
            return False
    return True


def resource_event_repeat_count(engine: GameEngine, owner_id: int, params: dict, extra_context: dict | None) -> int:
    if not extra_context:
        return 1
    amount = int(extra_context.get('amount', 0) or 0)
    threshold = max(1, engine._eval_int(owner_id, params.get('amount', 1), None, 1))
    return max(1, amount // threshold)


def event_requirement_matches(engine: GameEngine, requirement: object, context: dict) -> bool:
    """Evaluate a data declared event filter (``events.<hook>.require``).

    The block lists context fields that must match before the hook runs, for
    example ``{"damage_kind": "attack", "damage_type": "physical",
    "min_damage": 1}``.  Cards own their trigger conditions instead of the
    engine listing their names.
    """
    if not isinstance(requirement, dict) or not requirement:
        return True
    context = context if isinstance(context, dict) else {}
    for key, expected in requirement.items():
        if key == 'min_damage':
            actual_damage = int(context.get('damage_amount', context.get('damage', 0)) or 0)
            try:
                if actual_damage < int(expected):
                    return False
            except (TypeError, ValueError):
                return False
            continue
        actual = context.get(key)
        if isinstance(expected, (list, tuple, set)):
            if actual not in expected:
                return False
        elif str(actual if actual is not None else '') != str(expected):
            return False
    return True


def default_enemy_target_for_event(self: GameEngine, player_id: int) -> int:
    if hasattr(self, 'get_enemies'):
        try:
            enemies = list(self.get_enemies(player_id))
        except Exception:
            enemies = []
    else:
        enemies = [1 - player_id] if len(self.players) == 2 else []
    for target_id in enemies:
        if self._target_can_be_selected(player_id, target_id, allow_self=False):
            return target_id
    return -1


def infer_v2_event_target(
    self: GameEngine, player_id: int, card: CardInstance, event_name: str,
    choice: dict | None, extra_context: dict | None,
) -> int:
    if event_name != 'on_play':
        return -1
    events = getattr(card.card_def, 'v2_events', None) or {}
    event_def = events.get(event_name)
    targets = event_target_references(event_def)
    if not targets:
        return -1
    if self._card_is_self_only(card) and card.card_type != 'thorn':
        return player_id
    if card.card_type == 'guard':
        return player_id
    if isinstance(choice, dict):
        selected = self._selected_choice_target(-1)
        if 0 <= selected < len(self.players):
            return selected
        selected = first_numeric_player_target(choice, seat_count=len(self.players))
        if selected is not None:
            return selected
    if targets == CHOSEN_EVENT_TARGET and card.card_type not in ('thorn', 'guard'):
        return -1
    selected = self._default_enemy_target_for_event(player_id)
    if selected >= 0:
        return selected
    return -1


def run_v2_card_event(
    self: GameEngine, player_id: int, card: CardInstance, event_name: str,
    choice: dict | None = None, extra_context: dict | None = None, event_def_override: Any = None,
) -> Any:
    event_def = (
        event_def_override
        if event_def_override is not None
        else self._get_v2_event_def(card.card_def, event_name)
    )
    extra_context = extra_context if isinstance(extra_context, dict) else {}
    current_eq = self._find_equipment_for_card(player_id, card) if event_name != 'on_play' else None
    chosen_target = first_numeric_player_target(choice)
    target_explicit = chosen_target is not None
    target_id = chosen_target if chosen_target is not None else -1
    if target_id < 0:
        for key in PLAYER_TARGET_KEYS:
            if key in extra_context:
                try:
                    target_id = int(extra_context.get(key))
                    target_explicit = bool(extra_context.get('target_player_explicit', True))
                    break
                except Exception:
                    target_id = -1
    if target_id < 0 or target_id >= len(self.players):
        inferred_target = self._infer_v2_event_target(player_id, card, event_name, choice, extra_context)
        if 0 <= inferred_target < len(self.players):
            target_id = inferred_target
    if (target_id < 0 or target_id >= len(self.players)) and event_name != 'on_play':
        target_id = player_id
    context = {
        'source_player': player_id,
        'target_player': target_id,
        'source_id': extra_context.get('source_id', player_id),
        'target_id': extra_context.get('target_id', target_id) if chosen_target is None else chosen_target,
        'damage_source': extra_context.get('damage_source', extra_context.get('source_id', player_id)),
        'target_player_explicit': target_explicit,
        'card': card,
        'room': getattr(self, 'room', None),
        'loadout': getattr(self, 'v2_loadout', None),
        'vars': dict(extra_context),
        'last_damage': int(extra_context.get('last_damage', extra_context.get('damage', extra_context.get('damage_amount', 0))) or 0),
        'damage': int(extra_context.get('damage', extra_context.get('damage_amount', 0)) or 0),
        'damage_amount': int(extra_context.get('damage_amount', extra_context.get('damage', 0)) or 0),
        'event_value': extra_context.get('event_value', extra_context.get('damage_amount', extra_context.get('damage', 0))),
        'current_event': event_name,
        'current_action': {'choice': choice or {}, **extra_context},
    }
    context['vars']['listener_owner_id'] = player_id
    # A response may reference a detached card, while a listener may target
    # the event card by its live instance ID.
    for card_key in ('original_card', 'original_card_instance_id', 'original_card_def_id', 'event_card_instance_id'):
        if card_key in extra_context:
            context[card_key] = extra_context[card_key]
    # Cross-target equipment events run from the affected player's context,
    # but costs and choices still belong to the equipment owner.
    for equipment_key in (
        'selected_equipment_instance_id', 'selected_equipment_owner_id', TRANSFORMED_EQUIPMENT_CARD_ID,
    ):
        if equipment_key in extra_context:
            context[equipment_key] = extra_context[equipment_key]
    if event_name == 'on_play' and 'wide_strike' in self._effective_card_flags(card):
        wide_targets = self._wide_strike_target_ids(player_id, card)
        context['wide_strike_targets'] = wide_targets
        context['target_players'] = wide_targets
        context['vars']['wide_strike_targets'] = wide_targets
        context['current_action']['wide_strike_targets'] = wide_targets
        if wide_targets:
            context['target_player'] = wide_targets[0]
            context['target_id'] = wide_targets[0]
            context['target_player_explicit'] = False
    if current_eq is not None:
        context['current_equipment'] = current_eq
        context['selected_equipment_instance_id'] = current_eq.card_instance.instance_id
        context['selected_equipment_owner_id'] = player_id
    play_summary = {}
    if event_name == 'on_play':
        from gtn.rules.card_declarations import play_summary_declaration
        play_summary = play_summary_declaration(card)
        if play_summary.get('suppress_detail_logs'):
            context['suppress_detail_logs'] = True
    if isinstance(choice, dict) and (submitted_ids := choice_card_instance_ids(choice)):
        ordered_ids = {}
        for instance_id in submitted_ids:
            try:
                ordered_ids[int(instance_id)] = None
            except Exception:
                continue
        if ordered_ids:
            chosen_cards = [
                selected for selected in iter_live_cards_by_instance_id(self, list(ordered_ids))
                if selected is not None and self._card_selectable_by_action(selected)
            ]
            if chosen_cards:
                context['chosen_card'] = chosen_cards[0]
                context['chosen_cards'] = chosen_cards
    result = run_v2_event(self, context, event_def)
    if isinstance(result, dict) and result.get('needs_v2_ui'):
        self._store_v2_ui_pause(result.get('v2_ui_pause') or {}, card)
    elif event_name == 'on_play' and play_summary:
        chosen_cards = context.get('chosen_cards') if isinstance(context.get('chosen_cards'), list) else []
        self._log_card_play_summary(play_summary, player_id, bool(chosen_cards), len(chosen_cards))
    return result


def reset_event_uses(engine: GameEngine, boundary: str, player_id: int | None = None) -> None:
    players = engine.players if player_id is None else (engine.players[player_id],)
    for player in players:
        uses = player.custom_vars.get(_EVENT_USES)
        if not uses:
            continue
        for key in [key for key, use in uses.items() if boundary in use['reset']]:
            del uses[key]
        if not uses:
            del player.custom_vars[_EVENT_USES]


def _event_use(
    engine: GameEngine, limit: dict, owner_id: int, context: dict,
) -> dict:
    player_id = (context['target_id'] if limit['scope'] == 'target'
                 else context.get('selected_equipment_owner_id', owner_id))
    resets = limit['reset']
    if isinstance(resets, dict):
        resets = resets['2v2' if getattr(engine, 'teams', None) else '1v1']
    uses = engine.players[player_id].custom_vars.setdefault(_EVENT_USES, {})
    return uses.setdefault(limit['key'], {'count': 0, 'reset': resets})


def run_card_event(
    engine: GameEngine, owner_id: int, card: CardInstance, event_name: str,
    choice: dict | None = None, extra_context: dict | None = None,
) -> bool:
    equipped = engine._find_equipment_for_card(owner_id, card)
    if equipped is not None and not engine._equipment_runtime_active(equipped):
        return False
    v2_event_name = f'on_{event_name}'
    event_def = engine._get_v2_event_def(card.card_def, v2_event_name)
    if isinstance(event_def, dict) and event_def.get('require'):
        if not engine._event_requirement_matches(event_def.get('require'), extra_context or {}):
            return False
    if event_def:
        limit = event_def.get('limit') if isinstance(event_def, dict) else None
        use = _event_use(engine, limit, owner_id, extra_context or {}) if limit else None
        if use is not None and use['count'] >= limit['count']:
            return False
        if not engine._claim_turn_boundary_card_event(owner_id, card, event_name, extra_context):
            return True
        engine._run_v2_card_event(owner_id, card, v2_event_name, choice, extra_context)
        # Synchronous reactions finish before consuming this use.
        if use is not None:
            use['count'] += 1
        return True
    if engine._has_script_entry(card.card_def, event_name):
        effects = engine._get_script_effects(card.card_def, event_name)
        if not effects:
            return False
        if not engine._claim_turn_boundary_card_event(owner_id, card, event_name, extra_context):
            return True
        engine._run_effect_list(
            owner_id,
            card,
            effects,
            choice,
            {'event': event_name, **(extra_context or {})},
        )
        return True
    matching_params = []
    for effect in card.card_def.effects or []:
        if not isinstance(effect, dict) or effect.get('type') != v2_event_name:
            continue
        params = effect.get('params', {}) or {}
        if engine._event_wrapper_matches(owner_id, event_name, params, extra_context):
            matching_params.append(params)
    if not matching_params:
        return False
    if not engine._claim_turn_boundary_card_event(owner_id, card, event_name, extra_context):
        return True
    for params in matching_params:
        if v2_event_name == 'on_equipment_trigger' and params.get('destroy_self'):
            eq = engine._find_equipment_for_card(owner_id, card)
            if eq is not None and not engine._destroy_equipment(owner_id, eq):
                continue
        repeat_count = engine._resource_event_repeat_count(owner_id, params, extra_context) if event_name == 'resource_spent' else 1
        for repeat_index in range(repeat_count):
            engine._run_effect_list(
                owner_id,
                card,
                params.get('effects', []),
                choice,
                {'event': event_name, 'repeat_index': repeat_index + 1, **(extra_context or {}), 'listener_owner_id': owner_id},
            )
    return True


def _listener_roster(engine: GameEngine) -> list[tuple[int, CardInstance]]:
    roster = []
    seen = set()
    for owner_id, player in enumerate(engine.players):
        for equipment in player.equipment:
            if not engine._non_stack_equipment_is_active(equipment):
                continue
            card = getattr(equipment, 'card_instance', None)
            instance_id = getattr(card, 'instance_id', None)
            if card is not None and instance_id not in seen:
                roster.append((owner_id, card))
                seen.add(instance_id)
        for card in player.hand:
            instance_id = getattr(card, 'instance_id', None)
            if card is not None and instance_id not in seen:
                roster.append((owner_id, card))
                seen.add(instance_id)
    return roster


def _event_cost(card: CardInstance | None, paid_attr: str, cost_attr: str) -> int:
    if card is None:
        return 0
    paid = getattr(card, paid_attr, _MISSING)
    value = getattr(card, cost_attr, 0) if paid is _MISSING else paid
    return int(value or 0)


def _listener_context(
    source_id: int, target_id: int, event_card: CardInstance | None, equipment: EquipmentInstance | None,
    equipment_owner_id: int | None, choice: dict | None, extra_context: dict | None,
) -> dict:
    card_type = getattr(event_card, 'card_type', _MISSING)
    if card_type is _MISSING:
        card_type = getattr(getattr(event_card, 'card_def', None), 'card_type', '')
    context = {
        'source_id': source_id,
        'target_id': target_id,
        'event_card': event_card,
        'event_choice': dict(choice) if isinstance(choice, dict) else {},
        'event_card_instance_id': getattr(event_card, 'instance_id', None),
        'event_card_def_id': getattr(event_card, 'def_id', ''),
        'event_card_type': card_type,
        'event_card_cost_e': _event_cost(event_card, '_paid_e_this_play', 'cost_e'),
        'event_card_cost_m': _event_cost(event_card, '_paid_m_this_play', 'cost_m'),
    }
    if equipment is not None:
        context['selected_equipment_instance_id'] = getattr(getattr(equipment, 'card_instance', None), 'instance_id', None)
        context['selected_equipment_owner_id'] = source_id if equipment_owner_id is None else equipment_owner_id
    if isinstance(extra_context, dict):
        context.update(extra_context)
    return context


def dispatch_card_event(
    engine: GameEngine, event_name: str, source_id: int, event_card: CardInstance | None = None,
    target_id: int | None = None, equipment: EquipmentInstance | None = None,
    equipment_owner_id: int | None = None, choice: dict | None = None, extra_context: dict | None = None,
) -> None:
    engine._consume_action_work()
    try:
        card_user_id = int(source_id)
    except (TypeError, ValueError):
        card_user_id = -1
    card_used = event_name == 'card_used' and event_card is not None
    valid_card_use = card_used and engine._valid_player_id(card_user_id)
    default_target = source_id if target_id is None else target_id
    if valid_card_use:
        player = engine.players[card_user_id]
        player.achievement_total_card_plays = max(0, int(getattr(player, 'achievement_total_card_plays', 0) or 0)) + 1
        run_scheduled_event(engine, card_user_id, 'card_played', event_card=event_card)

    event_card_id = getattr(event_card, 'instance_id', None)
    context = None
    last_without_event = None
    for owner_id, card in _listener_roster(engine):
        engine._consume_action_work(2)
        if getattr(card, 'instance_id', None) == event_card_id:
            continue
        definition = card.card_def
        if definition is last_without_event:
            continue
        if not engine._has_card_event(definition, event_name):
            last_without_event = definition
            continue
        # Re-evaluate declarations after a callback can alter the live cards.
        last_without_event = None
        if context is None:
            context = _listener_context(
                source_id, default_target, event_card, equipment, equipment_owner_id, choice, extra_context,
            )
        listener_context = dict(context)
        listener_equipment = engine._find_equipment_for_card(owner_id, card)
        if listener_equipment is not None:
            listener_context['selected_equipment_instance_id'] = listener_equipment.card_instance.instance_id
            listener_context['selected_equipment_owner_id'] = owner_id
        engine._run_card_event(owner_id, card, event_name, choice, listener_context)

    if card_used:
        engine._run_play_listeners(card_user_id, event_card)
        if valid_card_use:
            dispatch_equipment_target_card_used(engine, card_user_id, event_card, choice)
            engine._bio_drain_auto_play_queue()
        from gtn.rules.formal_logic_runtime import finalize_card_used
        finalize_card_used(engine, card_user_id, event_card)
    elif event_name == 'equipment_triggered' and event_card is not None:
        from gtn.rules.formal_logic_runtime import on_equipment_triggered
        on_equipment_triggered(engine, card_user_id, event_card)

    hook_name = PACKAGE_HOOK_NAMES.get(event_name)
    if hook_name is not None:
        engine._run_card_event_package_hook(hook_name, event_card, source_id, target_id, extra_context)


def _target_equipment_listeners(
    engine: GameEngine, player_id: int, event: str,
) -> Iterable[tuple[int, EquipmentInstance, dict]]:
    for owner, equipment in engine._iter_equipment_targeting_player(player_id):
        declaration = engine._get_v2_event_def(equipment.card_def, event)
        if declaration and equipment in engine.players[owner].equipment:
            yield owner, equipment, declaration


def _grouped_target_equipment(engine: GameEngine, player_id: int, listeners):
    """Group listeners and check that each copy is still active before it runs."""
    batches = {}
    for owner, equipment, declaration in listeners:
        batch_id = equipment.def_id if declaration.get(EQUIPMENT_COMBINE_COPIES) else equipment.card_instance.instance_id
        if batch_id not in batches:
            batches[batch_id] = (declaration, [])
        batches[batch_id][1].append((owner, equipment))
    for declaration, candidates in batches.values():
        live = [(owner, eq) for owner, eq in candidates
                if eq in engine.players[owner].equipment and engine._non_stack_equipment_is_active(eq)
                and engine._equipment_effect_target_id(eq, owner) == player_id]
        if live:
            owner, equipment = live[0]
            yield owner, equipment, declaration, len(live)


def _modify_resource_gain(engine: GameEngine, player_id: int, resource: str, amount: int) -> int:
    """Settle a positive gain in status order, then in equipment order."""
    if not engine.players[player_id].custom_statuses and not any(player.equipment for player in engine.players):
        return amount
    active = getattr(engine, '_active_resource_gains', None)
    if active is None:
        active = engine._active_resource_gains = set()
    key = (player_id, resource)
    if key in active:
        return amount
    active.add(key)
    try:
        event_vars = {'resource': resource, 'gain_amount': amount}
        action = {'player_id': player_id, 'resource': resource, 'amount': amount}
        status_context = engine._run_status_phase_context(player_id, GAIN_PRE_EVENT, event_vars, action)
        if status_context is not None:
            amount = _gain_amount(status_context, amount)
        if not amount or engine.game_over:
            return amount

        listeners = sorted(
            (item for item in _target_equipment_listeners(engine, player_id, GAIN_PRE_EVENT)
             if item[2].get('resource') == resource),
            key=lambda item: item[2].get('priority', 0),
        )
        for owner, equipment, declaration, copies in _grouped_target_equipment(engine, player_id, listeners):
            card = equipment.card_instance
            context = {
                'source_player': player_id,
                'target_player': player_id,
                'source_id': player_id,
                'target_id': player_id,
                'card': card,
                'current_equipment': equipment,
                'room': getattr(engine, 'room', None),
                'loadout': getattr(engine, 'v2_loadout', None),
                'current_event': GAIN_PRE_EVENT,
                'current_action': action,
                'selected_equipment_owner_id': owner,
                'selected_equipment_instance_id': card.instance_id,
                'vars': {**event_vars, 'gain_amount': amount, 'equipment_copies': copies},
                '_defer_stat_events': True,
            }
            if event_condition_allows(engine, context, declaration):
                run_v2_event(engine, context, declaration)
                amount = _gain_amount(context, amount)
                if not amount or engine.game_over:
                    break
        return amount
    finally:
        active.remove(key)


def _gain_amount(context: dict, previous: int) -> int:
    try:
        return max(0, int(context['vars'].get('gain_amount', previous) or 0))
    except (TypeError, ValueError):
        return previous


def dispatch_equipment_target_card_used(
    engine: GameEngine, player_id: int, card: CardInstance, choice: dict | None,
) -> None:
    listeners = sorted(
        _target_equipment_listeners(engine, player_id, EQUIPMENT_CARD_USED_EVENT),
        key=lambda item: item[2].get('priority', 0),
    )
    if not listeners:
        return
    context = _listener_context(player_id, player_id, card, None, None, choice, {
        'event_card_name': card.name_cn,
        'paid_e': max(0, int(getattr(card, '_paid_e_this_play', 0) or 0)),
    })
    event = EQUIPMENT_CARD_USED_EVENT.removeprefix('on_')
    for owner, equipment, declaration in listeners:
        equipment_card = equipment.card_instance
        if 'filter' in declaration and not engine._card_matches_filter(card, declaration['filter'], owner, equipment_card):
            continue
        engine._run_card_event(owner, equipment_card, event, None, context)


def dispatch_damage_taken(
    engine: GameEngine, player_id: int, source_id: int | None, damage: int, *,
    kind: str, damage_type: str, damage_tag: str, source: str = '', health_lost: int = 0,
    stage: str = 'after_hooks',
) -> None:
    if damage <= 0 or not engine._valid_player_id(player_id):
        return
    event = DAMAGE_TAKEN_EVENT.removeprefix('on_')
    context = None
    for actor, card, owner in _damage_taken_listeners(engine, player_id, event, stage):
        if context is None:
            context = {
                'source_id': -1 if source_id is None else source_id,
                'target_id': player_id, 'damage': damage, 'damage_amount': damage,
                'damage_kind': kind, 'damage_type': damage_type, 'damage_tag': damage_tag,
                'health_lost': health_lost,
            }
            if kind == 'direct':
                context['damage_source_name'] = source
            if isinstance(source_id, int) and source_id >= 0:
                context['event_source_name'] = engine.pn(source_id)
        extra = context if owner is None else {
            **context, 'selected_equipment_instance_id': card.instance_id, 'selected_equipment_owner_id': owner,
        }
        engine._run_card_event(actor, card, event, None, extra)


def _damage_taken_listeners(
    engine: GameEngine, player_id: int, event: str, stage: str,
) -> Iterable[tuple[int, CardInstance, int | None]]:
    if stage in ('record', 'settled'):
        player = engine.players[player_id]
        for card in tuple(player.hand):
            declaration = card_event_declaration(card.card_def, DAMAGE_TAKEN_EVENT)
            if (declaration and declaration.get('zone') == 'hand'
                    and declaration.get('stage', 'settled') == stage and card in player.hand):
                yield player_id, card, None
    if stage == 'record':
        return
    listeners = _equipment_damage_listeners(engine, player_id, event, stage)
    if stage == 'after_hooks':
        listeners = list(listeners)
    for owner, actor, equipment in listeners:
        yield actor, equipment.card_instance, owner


def _equipment_damage_listeners(
    engine: GameEngine, player_id: int, event: str, stage: str,
) -> Iterable[tuple[int, int, EquipmentInstance]]:
    for owner_id, owner in enumerate(engine.players):
        for equipment in tuple(owner.equipment):
            declaration = card_event_declaration(equipment.card_def, DAMAGE_TAKEN_EVENT)
            if declaration is None:
                if stage != 'after_hooks' or not engine._has_card_event(equipment.card_def, event):
                    continue
                declaration = {}
            if declaration.get('zone', 'equipment') != 'equipment' or declaration.get('stage', 'after_hooks') != stage:
                continue
            scope = declaration.get('scope', 'target')
            targets_victim = engine._equipment_effect_target_id(equipment, owner_id) == player_id
            if (scope == 'target' and not targets_victim) or (scope == 'other_targets' and targets_victim):
                continue
            if engine._non_stack_equipment_is_active(equipment):
                yield owner_id, player_id if scope == 'target' else owner_id, equipment


def dispatch_equipment_health_loss(engine: GameEngine, player_id: int, amount: int) -> None:
    if amount <= 0:
        return
    event = EQUIPMENT_HEALTH_LOSS_EVENT.removeprefix('on_')
    context = {'source_id': player_id, 'target_id': player_id, 'health_lost': amount}
    for owner, equipment, _ in _target_equipment_listeners(engine, player_id, EQUIPMENT_HEALTH_LOSS_EVENT):
        engine._run_card_event(owner, equipment.card_instance, event, None, context)


def dispatch_equipment_card_exiled(
    engine: GameEngine, player_id: int, card: CardInstance, reason: str,
) -> None:
    """Notify equipped listeners after a card's own exile event."""
    event = EQUIPMENT_CARD_EXILED_EVENT.removeprefix('on_')
    for owner_id, player in enumerate(engine.players):
        for equipment in list(player.equipment):
            if not engine._card_has_v2_event(equipment.card_def, EQUIPMENT_CARD_EXILED_EVENT):
                continue
            if not engine._non_stack_equipment_is_active(equipment):
                continue
            target_id = int(getattr(equipment, 'effect_target', owner_id))
            if engine._valid_player_id(target_id):
                context = _listener_context(
                    player_id, target_id, card, equipment, owner_id, None, {'exile_reason': reason},
                )
                engine._run_card_event(owner_id, equipment.card_instance, event, None, context)


def dispatch_equipment_target_card_settled(engine: GameEngine, player_id: int, card: CardInstance) -> None:
    """Let an active equipment react after its target's played card reaches a zone."""
    event = EQUIPMENT_CARD_SETTLED_EVENT.removeprefix('on_')
    for owner, equipment, _ in _target_equipment_listeners(engine, player_id, EQUIPMENT_CARD_SETTLED_EVENT):
        zone_owner, zone, placed = engine._find_card_location(card)
        context = _listener_context(player_id, player_id, card, equipment, owner, None, {
            'during_own_turn': engine.current_player == player_id and engine.phase == 'action',
            'event_card_zone': zone,
            'in_own_zone': zone_owner == player_id,
            'event_card_name': (placed or card).name_cn,
            'turn_key': f'{engine._turn_boundary_id}:{player_id}',
        })
        engine._run_card_event(owner, equipment.card_instance, event, None, context)


def dispatch_zone_owner_events(
    engine: GameEngine, player_id: int, zone_events: Iterable[tuple[str, str]],
) -> None:
    if not (0 <= player_id < len(engine.players)):
        return
    player = engine.players[player_id]
    for zone_name, event in zone_events:
        zone = getattr(player, zone_name, [])
        for card in list(zone):
            # An earlier listener can move cards out of this snapshot's zone.
            if engine._has_card_event(card.card_def, event) and card in zone:
                engine._run_card_event(player_id, card, event, None,
                                       {'source_id': player_id, 'target_id': player_id, 'zone': zone_name})


def _turn_boundary_processed_count(engine: GameEngine) -> int:
    processed = getattr(engine, '_turn_boundary_processed_sources', None)
    return len(processed) if isinstance(processed, set) else 0


def drain_turn_boundary_sources(
    engine: GameEngine, player_id: int, dispatch: Callable[[GameEngine, int], None],
) -> None:
    """Let newly eligible events run in the same boundary, within the existing pass limit."""
    if not getattr(engine, '_turn_boundary_active', False):
        return
    for _ in range(64):
        before = _turn_boundary_processed_count(engine)
        dispatch(engine, player_id)
        if engine.game_over or engine.pending_choice is not None or getattr(engine, 'pending_v2_ui', None):
            return
        if _turn_boundary_processed_count(engine) <= before:
            return


# Keep the ordered legacy probes, including the repeated fire tag.
_V2_DAMAGE_TAG_SUFFIX = (DAMAGE_TAG_FIRE, DAMAGE_TAG_FIRE, DAMAGE_TAG_POISON, DAMAGE_TAG_BATTERY)


def v2_active_damage_card(engine: GameEngine) -> CardInstance | None:
    card = getattr(engine, '_active_v2_card', None)
    if isinstance(card, CardInstance):
        return card
    context = getattr(engine, '_active_effect_context', None)
    if isinstance(context, dict):
        for key in ('event_card', 'used_card', 'trigger_card', 'card'):
            value = context.get(key)
            if isinstance(value, CardInstance):
                return value
    return None


def v2_damage_tags(
    engine: GameEngine, damage_kind: str, damage_tag: str, source: str = '',
    damage_type: str = DAMAGE_TYPE_PHYSICAL,
) -> list[str]:
    tags = []
    type_tag = damage_type_tag(damage_type)
    for value in (type_tag, damage_tag, damage_kind):
        text = str(value or '').strip()
        if text and text not in tags:
            tags.append(text)
    source_text = str(source or '')
    source_tag = None
    if '灼' in source_text:
        source_tag = DAMAGE_TAG_FIRE
    elif '毒' in source_text:
        source_tag = DAMAGE_TAG_POISON
    elif '电池' in source_text or '電池' in source_text:
        source_tag = DAMAGE_TAG_BATTERY
    for tag in _V2_DAMAGE_TAG_SUFFIX:
        if tag not in tags:
            tags.append(tag)
    if source_tag is not None and source_tag not in tags:
        tags.append(source_tag)
    return tags


def v2_damage_context(
    engine: GameEngine, target_id: int, amount: int, source_id: int | None = None, *,
    damage_kind: str = 'attack', damage_tag: str = 'gtn:physical', source: str = '',
    is_battery: bool = False, is_precision: bool = False,
    card: CardInstance | None = None, damage_type: str | None = None,
) -> dict:
    if card is None:
        card = engine._v2_active_damage_card()
    source_player = source_id if isinstance(source_id, int) and 0 <= source_id < len(engine.players) else target_id
    resolved_damage_type = infer_damage_type(source, damage_kind, damage_tag, damage_type)
    tags = engine._v2_damage_tags(damage_kind, damage_tag, source, resolved_damage_type)
    primary_tag = str(damage_tag or '').strip() or (tags[0] if tags else '')
    room = getattr(engine, 'room', None)
    loadout = getattr(engine, 'v2_loadout', None)
    variables = {
        'amount': amount,
        'original_amount': amount,
        'damage_kind': damage_kind,
        'damage_type': resolved_damage_type,
        'damage_tag': primary_tag,
        'damage_tags': tags,
        'source': source,
        'is_battery': bool(is_battery),
        'is_precision': bool(is_precision),
    }
    action = variables.copy()
    # Custom arguments are coerced separately for each map.
    if type(is_battery) is not bool:
        action['is_battery'] = bool(is_battery)
    if type(is_precision) is not bool:
        action['is_precision'] = bool(is_precision)
    return {
        'source_player': source_player,
        'target_player': target_id,
        'card': card,
        'room': room,
        'loadout': loadout,
        'vars': variables,
        'last_damage': 0,
        'current_event': 'damage',
        'current_action': action,
    }


def coerce_v2_damage_value(engine: GameEngine, value: object, fallback: int) -> int:
    try:
        return max(0, int(math.floor(float(value))))
    except Exception:
        try:
            return max(0, int(fallback))
        except Exception:
            return 0


def run_v2_damage_modifiers(
    engine: GameEngine, context: dict, amount: int, *, resume_at_modify_damage: bool = False,
) -> int:
    action = context.get('current_action', {}) if isinstance(context, dict) else {}
    vars_dict = context.get('vars', {}) if isinstance(context, dict) else {}
    damage_type = action.get('damage_type') or vars_dict.get('damage_type')
    if infer_damage_type(damage_type=damage_type) == DAMAGE_TYPE_MAGIC:
        return max(0, int(amount or 0))
    if not getattr(engine, 'v2_event_hooks', None):
        return max(0, int(amount or 0))
    context.setdefault('vars', {})
    context.setdefault('current_action', {})
    for hook_name in (('modify_damage',) if resume_at_modify_damage else ('before_damage', 'modify_damage')):
        context['current_event'] = hook_name
        context['vars']['amount'] = amount
        context['vars']['event_value'] = amount
        context['current_action']['amount'] = amount
        value = engine._run_v2_event_hooks(hook_name, context, amount)
        amount = engine._coerce_v2_damage_value(value, amount)
        if getattr(engine, 'pending_v2_ui', None):
            break
    return max(0, int(amount or 0))


def run_v2_after_damage_hooks(engine: GameEngine, context: dict, dealt: int) -> None:
    if not getattr(engine, 'v2_event_hooks', None):
        return
    context.setdefault('vars', {})
    context.setdefault('current_action', {})
    context['last_damage'] = dealt
    context['vars']['dealt'] = dealt
    context['vars']['actual_damage'] = dealt
    context['vars']['event_value'] = dealt
    context['current_action']['dealt'] = dealt
    context['current_action']['actual_damage'] = dealt
    context['current_event'] = 'after_damage'
    engine._run_v2_event_hooks('after_damage', context, dealt)


def run_damage_pre_hooks(
    engine: GameEngine, context: dict, amount: int, source_id: int | None, card: CardInstance | None = None,
) -> int:
    hooks = engine._v2_hooks_for(DAMAGE_PRE_EVENT)
    if not hooks:
        return amount
    ctx = {
        **context,
        'card': card if card is not None else getattr(engine, '_active_v2_card', None),
    }
    if not any(engine._v2_hook_filter_matches(hook, ctx) for hook in hooks):
        return amount
    ctx['current_event'] = DAMAGE_PRE_EVENT
    ctx['_defer_stat_events'] = True
    ctx['vars'] = {**context['vars'], 'amount': amount}
    ctx['current_action'] = {**context['current_action'], 'amount': amount}
    result = engine._coerce_v2_damage_value(engine._run_v2_event_hooks('on_damage_pre', ctx, amount), amount)
    engine._record_achievement_damage_output(source_id, amount - result)
    return result


def dispatch_equipment_attack_damage(
    engine: GameEngine, attacker: int, defender: int, card: CardInstance | None, damage: int,
) -> None:
    """Dispatch positive physical attack hits to equipment affecting the attacker."""
    if damage <= 0 or not engine._valid_player_id(attacker):
        return
    listeners = list(_target_equipment_listeners(engine, attacker, EQUIPMENT_ATTACK_DAMAGE_EVENT))
    if not listeners:
        return
    relation = 'enemy' if engine._opposite_timer_side(attacker, defender) else 'ally'
    context = _listener_context(attacker, defender, card, None, None, None, {
        'damage': damage,
        'damage_amount': damage,
        'damage_kind': 'attack',
        'damage_type': DAMAGE_TYPE_PHYSICAL,
        'damage_tag': DAMAGE_TAG_PHYSICAL,
        'relation': 'self' if attacker == defender else relation,
    })
    event_name = EQUIPMENT_ATTACK_DAMAGE_EVENT.removeprefix('on_')
    for owner, equipment, _declaration, copies in _grouped_target_equipment(engine, attacker, listeners):
        engine._run_card_event(owner, equipment.card_instance, event_name, None, {
            **context, 'equipment_copies': copies,
        })
