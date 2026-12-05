"""Shared operations used by story cards, encounters, events and talents."""

import copy
from collections.abc import Iterable, Mapping

from gtn.rules.pile_order import place_card_in_pile


def change_number(record: dict, field: str, amount: int, *, minimum: int | None = None) -> tuple[int, int]:
    before = int(record.get(field) or 0)
    after = before + amount
    if minimum is not None:
        after = max(minimum, after)
    record[field] = after
    return before, after


def advance_counter(record: dict, field: str, amount: int, every: int) -> int:
    """Return newly crossed thresholds and keep the progress to the next one."""
    triggers, record[field] = divmod(max(0, int(record.get(field) or 0)) + amount, every)
    return triggers


def modify_card(
    card: dict, *, add: Iterable[tuple[str, int]] = (),
    assign: Mapping[str, object] | None = None, tags: Iterable[str] = (),
) -> dict:
    modifiers = card.setdefault('modifiers', {})
    for field, amount in add:
        change_number(modifiers, field, amount)
    if assign:
        modifiers.update(assign)
    if tags:
        modifiers['extra_tags'] = sorted(set(modifiers.get('extra_tags') or ()) | set(tags))
    return modifiers


def place_story_card(state, card, events, *, zone, position=None, rng=None):
    if zone == 'hand':
        from gtn.rules import story_engine as engine

        return engine._put_in_hand(state, card, events, position=position, rng=rng)
    place_card_in_pile(
        state['combat'][zone], card, 'top' if position is None else position,
        randint=rng.randint if rng is not None else None, top_at_end=True,
    )
    return True


def move_story_card(state, card, seed, events, *, origin, destination, position=None):
    state['combat'][origin].remove(card)
    place_story_card(state, card, events, zone=destination, position=position)
    if destination == 'exile_pile':
        from gtn.rules import story_engine as engine

        engine._notify_exiled(state, card, events, seed)


_TURN_BONUSES = {'draw': 'next_turn_draw_delta', 'shield': 'next_turn_shield'}


def take_turn_bonus(combat, effect_type):
    return int(combat.pop(_TURN_BONUSES[effect_type], 0) or 0)


_COPY_TAG_FIELDS = ('extra_tags', 'remove_exile', 'force_exile', 'force_void', 'retain')


def place_story_copy(state, template, events, *, zone, position=None, source_card=None):
    from gtn.rules.story_cards import _copy_card_instance

    created = _copy_card_instance(state, template, preserve_modifiers=True)
    place_story_card(state, created, events, zone=zone, position=position)
    if zone != 'hand':
        events.append({
            'type': 'card_created', 'card_instance_id': created['instance_id'],
            'def_id': created['def_id'], 'destination': zone, 'actor_id': 'player',
            'source_card_instance_id': source_card,
        })


def _apply_card_copy(state, step, events, source_card):
    modifiers = source_card.get('modifiers') or {}
    if step.get('preserve') == 'tags':
        modifiers = {key: modifiers[key] for key in _COPY_TAG_FIELDS if key in modifiers}
    template = {
        'def_id': source_card['def_id'], 'upgraded': bool(source_card.get('upgraded')),
    }
    if modifiers:
        template['modifiers'] = modifiers
    if source_card.get('generated') is not None:
        template['generated'] = source_card['generated']
    if step.get('after_turns'):
        state['combat'].setdefault('delayed_copies', []).append({
            'card': copy.deepcopy(template), 'turns': int(step['after_turns']),
            'zone': step['zone'], 'position': step.get('position'),
        })
    else:
        place_story_copy(
            state, template, events, zone=step['zone'], position=step.get('position'),
            source_card=source_card.get('instance_id'),
        )


def apply_queued_statuses(state, events, *, enemies=False):
    from gtn.rules import story_engine as engine

    combat = state['combat']
    if enemies:
        delayed = combat.pop('delayed_enemy_statuses', [])
        if not delayed:
            return
        living = {enemy['id']: enemy for enemy in engine._living_enemies(combat)}
        for effect in delayed:
            target = living.get(effect.get('target_id'))
            if target is not None and int(target.get('health') or 0) > 0:
                engine._apply_status(
                    state, target, effect['status'], int(effect.get('amount') or 0),
                    events, source=str(effect.get('source') or 'enemy'),
                )
    else:
        for effect in combat.get('delayed_player_statuses', []):
            engine._apply_status(
                state, combat, effect.get('status'), int(effect.get('amount') or 0),
                events, source=str(effect.get('source') or 'delayed'),
            )
        combat['delayed_player_statuses'] = []


def apply_story_effects(
    state: dict, steps: Iterable[dict], events: list, *,
    source: str, seed=None, target: dict | None = None,
    parameters: Mapping[str, int] | None = None, stacks: int = 1, rng=None, autoplay_depth: int = 0, source_card=None,
) -> None:
    """Run authored steps in order through the story engine's settlement primitives."""
    from gtn.rules import story_engine as engine

    for step in steps:
        amount = step.get('amount', 0)
        if isinstance(amount, str):
            amount = parameters[amount]
        elif isinstance(amount, tuple):
            amount = rng.randint(*amount)
        amount = int(amount) * (stacks if step.get('per_stack') else 1)
        kind = step['type']
        if kind == 'heal':
            if target is None:
                engine._heal_player(state, amount, events, source=source)
            else:
                cap = int(target.get('max_health') or step.get('minimum_cap', 0))
                if step.get('percent'):
                    amount = (cap * amount + 99) // 100
                fields = {'source': source} if step.get('report_source') else {}
                engine._heal_enemy(target, amount, events, max_health=cap, **fields)
        elif kind == 'shield':
            engine._gain_shield(state, amount, events, source=source, enemy=target)
        elif kind == 'status':
            status = step['status']
            if step.get('timing') == 'turn_start':
                queued = {'status': status, 'amount': amount, 'source': source}
                key = 'delayed_player_statuses'
                if target is not None:
                    key = 'delayed_enemy_statuses'
                    queued['target_id'] = target['id']
                state['combat'].setdefault(key, []).append(queued)
            else:
                unit = state['combat'] if target is None else target
                engine._apply_status(state, unit, status, amount, events, source=source)
        elif kind == 'enemy_gain':
            field = step['field']
            before, after = change_number(target, field, amount)
            event = {
                'type': 'enemy_gain', 'enemy_id': target['id'],
                'effect_kind': field, 'amount': amount, 'before': before, 'after': after,
            }
            if step.get('report_source'):
                event['source'] = source
            events.append(event)
        elif kind == 'magic':
            engine._gain_magic(state, amount, events)
        elif kind == 'elixir':
            engine._gain_elixir(state, amount, events)
        elif kind == 'draw':
            engine._draw_cards(state, amount, seed, events, autoplay_depth)
        elif kind == 'schedule':
            slot = step['slot']
            if slot == 'shield':
                amount = max(0, amount)
            change_number(state['combat'], _TURN_BONUSES[slot], amount)
            if slot == 'shield':
                events.append({'type': 'next_turn_shield_queued', 'amount': amount})
        elif kind == 'copy_card':
            _apply_card_copy(state, step, events, source_card)
        elif kind == 'health_loss':
            engine._event_player_health_loss(state, amount, events, source)
        elif kind == 'pay_gold':
            engine._pay_gold(state['player'], amount)
        elif kind == 'gain_card':
            for _ in range(step.get('count', 1)):
                card_id = step.get('card') or engine._event_random_card(
                    state, seed, source, rarity=step.get('rarity'), card_type=step.get('card_type'),
                )
                engine._gain_deck_card(state, card_id, events, source=source)
        elif kind == 'gain_relic':
            relic_id = step.get('relic') or engine._random_relic(state, seed)
            engine._gain_relic(state, relic_id, seed, events)
        elif kind in ('add', 'set_default', 'set'):
            unit = state if step['scope'] == 'run' else state[step['scope']]
            if kind == 'add':
                change_number(unit, step['field'], amount)
            elif kind == 'set_default':
                unit.setdefault(step['field'], amount)
            else:
                unit[step['field']] = amount
        else:
            raise ValueError(f'Unsupported story effect {kind!r}')
