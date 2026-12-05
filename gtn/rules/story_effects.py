"""Shared operations used by story cards, encounters, events and talents."""

import copy
from collections.abc import Iterable, Mapping, Sequence

from gtn.rules.pile_order import place_card_in_pile


STORY_EFFECT_TYPES = frozenset({
    'add', 'choose_cards', 'copy_card', 'damage_enemies', 'draw', 'elixir', 'enemy_gain',
    'gain_book', 'gain_card', 'gain_relic', 'gold',
    'heal', 'health_loss', 'magic', 'move_cards', 'pay_gold', 'schedule',
    'sequence', 'set', 'set_default', 'shield', 'shuffle_zone', 'status', 'upgrade_cards',
})


def story_effect_steps(steps: Iterable[dict]) -> Iterable[dict]:
    """Read authored steps in sequences, follow-ups and scheduled effects."""
    for step in steps:
        if step.get('type') == 'sequence':
            yield from story_effect_steps(step['steps'])
        else:
            yield step
            yield from story_effect_steps(step.get('then', ()))
            if step.get('type') == 'schedule':
                yield from story_effect_steps(step.get('steps', ()))


def story_effect_value(
    state: dict, value, *, results: Mapping[str, list[str]] | None = None,
    target: dict | None = None, parameters: Mapping[str, int] | None = None, rng=None,
) -> int:
    if isinstance(value, str):
        return int(parameters[value])
    if isinstance(value, tuple):
        return rng.randint(*value)
    if not isinstance(value, dict):
        return int(value)
    combat = state.get('combat') or {}
    if 'count' in value:
        card_ids = results[value['count']] if results is not None else ()
        if value.get('card_type') and card_ids:
            from gtn.rules.story_cards import _card_values

            by_id = {
                card['instance_id']: card
                for zone in value.get('zones', ('hand',))
                for card in (state['player'].get('deck', ()) if zone == 'deck' else combat.get(zone, ()))
            }
            total = sum(
                1 for card_id in card_ids if card_id in by_id
                and _card_values(by_id[card_id], read_only=True).get('type') == value['card_type']
            )
        else:
            total = len(card_ids)
    elif 'fields' in value:
        unit = target if value.get('unit') == 'target' else combat
        total = sum(int((unit or {}).get(field) or 0) for field in value['fields'])
    elif 'hand_space' in value:
        from gtn.rules.story_engine import STORY_RULES

        total = max(0, int(STORY_RULES['hand_limit']) - len(combat['hand']))
    else:
        raise ValueError(f'Unknown story effect value {value!r}')
    return total * value.get('factor', 1) + value.get('offset', 0)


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


def move_story_card(state, card, seed, events, *, origin, destination, position=None, rng=None):
    state['combat'][origin].remove(card)
    place_story_card(state, card, events, zone=destination, position=position, rng=rng)
    if destination == 'exile_pile':
        from gtn.rules import story_engine as engine

        engine._notify_exiled(state, card, events, seed)


_TURN_BONUSES = {'draw': 'next_turn_draw_delta', 'shield': 'next_turn_shield'}


def take_turn_bonus(combat, effect_type):
    return int(combat.pop(_TURN_BONUSES[effect_type], 0) or 0)


def resolve_turn_effects(state, seed, events):
    combat = state['combat']
    for entry in combat.pop('turn_effects', ()):
        entry['turns'] -= 1
        if entry['turns'] > 0:
            combat.setdefault('turn_effects', []).append(entry)
            continue
        apply_story_effects(
            state, entry['steps'], events, seed=seed, source=entry['source'],
            results=entry.get('results'), source_card=entry.get('card'),
        )
        if state.get('combat') is not combat:
            break


_COPY_TAG_FIELDS = ('extra_tags', 'remove_exile', 'force_exile', 'force_void', 'retain')


def place_story_copy(state, template, events, *, zone, position=None, source_card=None, rng=None, report=True):
    from gtn.rules.story_cards import _copy_card_instance

    created = _copy_card_instance(state, template, preserve_modifiers=True)
    place_story_card(state, created, events, zone=zone, position=position, rng=rng)
    if report and zone != 'hand':
        events.append({
            'type': 'card_created', 'card_instance_id': created['instance_id'],
            'def_id': created['def_id'], 'destination': zone, 'actor_id': 'player',
            'source_card_instance_id': source_card,
        })
    return created


def _apply_card_copy(state, step, seed, events, source_card):
    modifiers = source_card.get('modifiers') or {}
    preserve = step.get('preserve')
    if preserve == 'tags':
        modifiers = {key: modifiers[key] for key in _COPY_TAG_FIELDS if key in modifiers}
    elif preserve == 'none':
        modifiers = {}
    if step.get('modifiers'):
        modifiers = {**modifiers, **step['modifiers']}
    template = {
        'def_id': source_card['def_id'],
        'upgraded': bool(step.get('upgraded', source_card.get('upgraded'))),
    }
    if modifiers:
        template['modifiers'] = modifiers
    if source_card.get('generated') is not None:
        template['generated'] = source_card['generated']
    position = step.get('position')
    if step.get('after_turns'):
        state['combat'].setdefault('delayed_copies', []).append({
            'card': copy.deepcopy(template), 'turns': int(step['after_turns']),
            'zone': step['zone'], 'position': position, 'rng': step.get('rng', 'copy_card_position'),
            'source_card': source_card.get('instance_id'),
        })
        return None
    if position == 'random':
        from gtn.rules.story_engine import _rng

        rng = _rng(state, seed, step.get('rng', 'copy_card_position'))
    else:
        rng = None
    return place_story_copy(
        state, template, events, zone=step['zone'], position=position,
        source_card=source_card.get('instance_id'), rng=rng, report=not step.get('batch'),
    )


def resolve_delayed_copies(state, seed, events):
    from gtn.rules.story_engine import _rng

    queued = state['combat'].get('delayed_copies', [])
    for delayed in list(queued):
        delayed['turns'] -= 1
        if delayed['turns'] <= 0:
            position = delayed['position']
            rng = _rng(state, seed, delayed['rng']) if position == 'random' else None
            place_story_copy(
                state, delayed['card'], events, zone=delayed['zone'], position=position,
                source_card=delayed['source_card'], rng=rng,
            )
            queued.remove(delayed)


def _combat_card_pool(state, step):
    from gtn.rules import story_engine as engine

    character = state['player'].get('character_id') or 'common_flower'
    card_ids = engine.story_shop_card_ids(character)
    excluded_types = step.get('exclude_types', ())
    excluded_tags = set(step.get('exclude_tags', ()))
    card_type, rarity = step.get('card_type'), step.get('rarity')
    return [
        card_id for card_id in card_ids
        for definition in (engine.STORY_CARDS[card_id],)
        if definition['type'] not in excluded_types
        and (not card_type or definition['type'] == card_type)
        and (not rarity or definition['rarity'] == rarity)
        and not excluded_tags.intersection(definition.get('tags', ()))
        and (not step.get('positive_cost') or engine._is_positive_card_cost(definition.get(step['positive_cost'])))
    ]


def _gain_cards(state, step, seed, events, source):
    from gtn.rules import story_engine as engine

    zone = step.get('zone')
    fixed_id = step.get('card')
    pool = _combat_card_pool(state, step) if zone and not fixed_id else ()
    position = step.get('position')
    created = []
    for _ in range(step.get('count', 1)):
        card_id = fixed_id
        if zone and not card_id:
            if not pool:
                break
            card_id = engine._rng(state, seed, step['rng']).choice(pool)
        if not zone:
            card_id = card_id or engine._event_random_card(
                state, seed, source, rarity=step.get('rarity'), card_type=step.get('card_type'),
            )
            card = engine._gain_deck_card(state, card_id, events, upgraded=bool(step.get('upgraded')), source=source)
            created.append(card['instance_id'])
            continue
        upgraded = bool(step.get('upgraded') and engine.STORY_CARDS[card_id].get('upgrade'))
        card = engine._new_card(state, card_id, upgraded, step.get('modifiers'))
        rng = engine._rng(state, seed, step.get('position_rng', 'gain_card_position')) if position == 'random' else None
        place_story_card(state, card, events, zone=zone, position=position, rng=rng)
        created.append(card['instance_id'])
    return created


def _copy_deck_cards(state, step, count, seed, events, source, card, rng):
    from gtn.rules import story_engine as engine

    if card is None:
        rng = rng or engine._rng(state, seed, step.get('rng', 'copy_deck_cards'))
        choices = list(state['player']['deck'])
        if not choices and step.get('fallback_card'):
            choices.append(engine._new_card(state, step['fallback_card']))
        if not choices:
            return []
        card = rng.choice(choices)
    return [
        engine._gain_modified_deck_card(state, card, events, source)['instance_id']
        for _ in range(count)
    ]


def _card_choice_options(state, step, seed):
    from gtn.rules import story_engine as engine

    combat = state['combat']
    if 'sample' in step:
        spec = step['sample']
        pool = _combat_card_pool(state, spec)
        selected = engine._rng(state, seed, spec['rng']).sample(pool, min(spec['count'], len(pool)))
        return [
            engine._new_card(state, card_id, bool(spec.get('upgraded') and engine.STORY_CARDS[card_id].get('upgrade')))
            for card_id in selected
        ]
    if 'look' in step:
        pile = combat['draw_pile']
        count = min(max(0, step['look']), len(pile))
        return [pile.pop() for _ in range(count)]
    options = []
    zones = step['zones']
    for zone in zones:
        for card in combat.get(zone, ()):
            tag = step.get('exclude_tag')
            if tag and engine._card_has_tag(card, tag):
                continue
            if step.get('filter') and not engine._draw_filter_matches(card, step['filter']):
                continue
            option = copy.deepcopy(card)
            if len(zones) > 1:
                option['source_pile'] = zone
            options.append(option)
    return options


def _move_chosen_cards(state, options, selected_ids, plan, seed, events, source):
    from gtn.rules import story_engine as engine

    combat = state['combat']
    by_id = {card['instance_id']: card for card in options}
    zones = plan.get('zones', ())
    target_zone = plan['zone']
    if plan.get('one_per_zone') and (
        {by_id[card_id]['source_pile'] for card_id in selected_ids}
        != {card['source_pile'] for card in options}
    ):
        engine._fail('CARD_SELECTION_REQUIRED', plan['group_message'])
    selected_set = set(selected_ids)
    ordered = [card['instance_id'] for card in options] if plan.get('rest_zone') else selected_ids
    if plan.get('reverse'):
        ordered = reversed(ordered)
    if plan.get('active_discard'):
        hand = {card['instance_id']: card for card in combat.get('hand', ())}
        if any(card_id not in hand for card_id in selected_ids):
            engine._fail('INVALID_CARD_SELECTION', '所选卡牌已不在手牌中')
        engine._actively_discard_cards(state, [hand[card_id] for card_id in selected_ids], seed, events, source=source)
        return
    for card_id in ordered:
        option = by_id[card_id]
        destination = target_zone if card_id in selected_set else plan['rest_zone']
        if zones:
            zone = option.get('source_pile') if len(zones) > 1 else zones[0]
            if zone not in zones:
                engine._fail('INVALID_CARD_SELECTION', '卡牌来源无效')
            card = engine.card_in_zone(combat.get(zone, ()), card_id)
            if card is None:
                message = '所选卡牌已不在手牌中' if zone == 'hand' else '所选卡牌已不在牌堆中'
                engine._fail('INVALID_CARD_SELECTION', message)
            move_story_card(state, card, seed, events, origin=zone, destination=destination, position=plan.get('position'))
        else:
            modifiers = plan.get('modifiers', {})
            minimums = plan.get('minimum_modifiers', {})
            if modifiers or minimums:
                existing = option.get('modifiers') or {}
                assigned = {**modifiers, **{key: max(value, int(existing.get(key) or 0)) for key, value in minimums.items()}}
                modify_card(option, assign=assigned)
            place_story_card(state, option, events, zone=destination, position=plan.get('position'))


def _choose_cards(state, step, amount, seed, events, source_card):
    options = _card_choice_options(state, step, seed)
    if not options:
        return []
    plan = {
        **step['move'], 'zones': step.get('zones', ()),
        'card_instance_id': (source_card or {}).get('instance_id'),
    }
    if plan.get('one_per_zone'):
        amount = len({card['source_pile'] for card in options})
    count = min(max(0, amount), len(options))
    source_id = (source_card or {}).get('def_id')
    if step.get('auto_all') and len(options) <= amount:
        selected = [card['instance_id'] for card in options]
        _move_chosen_cards(state, options, selected, plan, seed, events, source_id or 'card')
        return selected
    choice = {
        'kind': step['kind'],
        'title': {lang: label.format(count=count) for lang, label in step['title'].items()},
        'minimum': count, 'maximum': count, 'cards': options, 'choice_move': plan,
    }
    choice.update(step.get('metadata', {}))
    if step.get('show_source'):
        choice['source'] = source_id
    state['combat']['pending_card_choice'] = choice
    return None


def resolve_story_choice(state, choice, selected_ids, seed, events):
    plan = choice['choice_move']
    _move_chosen_cards(state, choice['cards'], selected_ids, plan, seed, events, choice.get('source') or 'card')
    event = {'type': 'card_choice_resolved', 'kind': choice['kind'], 'selected_card_ids': selected_ids}
    if plan.get('log_source'):
        event['source'] = plan['log_source']
    events.append(event)
    tail = choice.get('effect_resume')
    if tail:
        results = tail['results']
        if tail.get('save'):
            results[tail['save']] = selected_ids
        combat = state['combat']
        targets = {enemy['id']: enemy for enemy in combat['enemies']}
        targets['player'] = combat
        if tail['steps']:
            apply_story_effects(
                state, tail['steps'], events, source=tail['source'], seed=seed,
                target=targets.get(tail.get('target_id')), parameters=tail['parameters'],
                stacks=tail['stacks'], autoplay_depth=tail['autoplay_depth'], source_card=tail['source_card'],
                results=results, card_target=targets.get(tail.get('card_target_id')),
            )
        return results
    return None


def _effect_cards(combat, step, results, source_card, selected_cards):
    from gtn.rules import story_engine as engine

    if step.get('selection') is not None:
        return selected_cards
    zone = combat.get(step['from_zone'], ())
    if 'input' in step:
        by_id = {card['instance_id']: card for card in zone}
        return [by_id[card_id] for card_id in results[step['input']] if card_id in by_id]
    excluded_tag = step.get('exclude_tag')
    card_filter = step.get('filter')
    return [
        card for card in zone if card is not source_card
        and (not excluded_tag or not engine._card_has_tag(card, excluded_tag))
        and (not card_filter or engine._draw_filter_matches(card, card_filter))
    ]


def _apply_card_move(state, step, seed, events, source, cards, amount):
    from gtn.rules import story_engine as engine

    if 'random' in step:
        rng = engine._rng(state, seed, step['random'])
        cards = rng.sample(cards, min(max(0, amount), len(cards)))
    if step.get('active_discard'):
        return engine._actively_discard_cards(state, cards, seed, events, source=source)
    position = step.get('position')
    rng = engine._rng(state, seed, step.get('rng', 'move_card_position')) if position == 'random' else None
    for card in cards:
        if step.get('modifiers'):
            modify_card(card, assign=step['modifiers'])
        if (step.get('selection') or {}).get('reserve'):
            place_story_card(state, card, events, zone=step['zone'], position=position, rng=rng)
        else:
            move_story_card(
                state, card, seed, events, origin=step['from_zone'], destination=step['zone'],
                position=position, rng=rng,
            )
    return cards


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
    parameters: Mapping[str, int] | None = None, stacks: int = 1, rng=None,
    autoplay_depth: int = 0, source_card: dict | None = None,
    results: dict[str, list[str]] | None = None, card_target: dict | None = None,
    selected_cards: Sequence[dict] = (),
) -> None:
    """Run authored steps in order through the story engine's settlement primitives."""
    from gtn.rules import story_engine as engine

    results = {} if results is None else results
    value_target = card_target if card_target is not None else target
    combat = state.get('combat')
    pending = list(reversed(tuple(steps)))
    while pending:
        step = pending.pop()
        save = step.get('save')
        if 'when' in step and story_effect_value(
            state, step['when'], results=results, target=value_target, parameters=parameters, rng=rng,
        ) <= 0:
            if save:
                results[save] = []
            continue
        kind = step['type']
        if kind == 'sequence':
            pending.extend(reversed(step['steps']))
            continue
        amount = story_effect_value(
            state, step.get('amount', 1 if kind == 'copy_card' else 0),
            results=results, target=value_target, parameters=parameters, rng=rng,
        ) * (stacks if step.get('per_stack') else 1)
        if not amount and step.get('skip_zero'):
            if save:
                results[save] = []
            continue
        card_ids = []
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
            card_ids = engine._draw_cards(
                state, amount, seed, events, step.get('autoplay_depth', autoplay_depth), step.get('filter'),
            )
        elif kind == 'choose_cards':
            card_ids = _choose_cards(state, step, amount, seed, events, source_card)
            if card_ids is None:
                remaining = [*step.get('then', ()), *reversed(pending)]
                if remaining or save:
                    combat['pending_card_choice']['effect_resume'] = copy.deepcopy({
                        'steps': remaining, 'save': save, 'results': results, 'source': source,
                        'source_card': source_card, 'autoplay_depth': autoplay_depth,
                        'target_id': (target.get('id') or 'player') if target is not None else None,
                        'card_target_id': (card_target.get('id') or 'player') if card_target is not None else None,
                        'parameters': parameters, 'stacks': stacks,
                    })
                return
        elif kind == 'schedule':
            if 'steps' in step:
                entry = {'steps': step['steps'], 'turns': step.get('after_turns', 1),
                         'source': step.get('source', source)}
                if results:
                    entry['results'] = results
                if source_card is not None:
                    entry['card'] = source_card
                state['combat'].setdefault('turn_effects', []).append(copy.deepcopy(entry))
            else:
                slot = step['slot']
                if slot == 'shield':
                    amount = max(0, amount)
                change_number(state['combat'], _TURN_BONUSES[slot], amount)
                if slot == 'shield':
                    events.append({'type': 'next_turn_shield_queued', 'amount': amount})
        elif kind == 'damage_enemies':
            for enemy in engine._living_enemies(state['combat']):
                engine._enemy_physical_damage(state, enemy, amount, step.get('hits', 1), events, source, seed=seed)
        elif kind == 'copy_card' and step['zone'] == 'deck':
            card_ids = _copy_deck_cards(state, step, amount, seed, events, source, source_card, rng)
        elif kind == 'copy_card':
            cards = (
                _effect_cards(state['combat'], step, results, source_card, selected_cards)
                if 'from_zone' in step else [source_card]
            )
            for card in cards[:step.get('limit', len(cards))]:
                for _ in range(amount):
                    created = _apply_card_copy(state, step, seed, events, card)
                    if (save or step.get('batch')) and created is not None:
                        card_ids.append(created['instance_id'])
            if step.get('batch') and card_ids:
                events.append({
                    'type': 'cards_created', 'card_instance_ids': card_ids,
                    'def_id': source_card['def_id'], 'destination': step['zone'],
                })
        elif kind == 'move_cards':
            move_source = step.get('source') or (source_card or {}).get('def_id') or source
            cards = _effect_cards(state['combat'], step, results, source_card, selected_cards)
            moved = _apply_card_move(state, step, seed, events, move_source, cards, amount)
            if save:
                card_ids = [card['instance_id'] for card in moved]
        elif kind == 'health_loss':
            if step.get('nonlethal'):
                before, after = change_number(state['player'], 'health', -max(0, amount), minimum=1)
                events.append({'type': 'player_health_lost', 'amount': max(0, before - after), 'source': source})
            else:
                engine._event_player_health_loss(state, amount, events, source)
        elif kind == 'gold':
            amount = max(0, amount)
            change_number(state['player'], 'gold', amount)
            events.append({'type': 'gold_gained', 'amount': amount, 'source': source})
        elif kind == 'pay_gold':
            engine._pay_gold(state['player'], amount)
        elif kind == 'gain_card':
            card_ids = _gain_cards(state, step, seed, events, source)
        elif kind == 'gain_book':
            rarity = step.get('rarity')
            pool = [book_id for book_id, book in engine.STORY_ENCHANTMENT_BOOKS.items()
                    if not rarity or book.get('rarity') == rarity]
            if amount and pool:
                chooser = rng or engine._rng(state, seed, step.get('rng', 'gain_book'))
                card_ids = [
                    engine._gain_enchantment_book(state, chooser.choice(pool), events, source=source)['instance_id']
                    for _ in range(amount)
                ]
        elif kind == 'upgrade_cards':
            before = len(events)
            if source_card is None:
                engine._upgrade_random_cards(state, amount, seed, events, source)
            else:
                if not engine._card_is_upgradable(source_card):
                    engine._fail('CARD_NOT_UPGRADABLE', '请选择一张可升级的牌')
                engine._upgrade_cards(state, [source_card], seed, events, source)
            card_ids = [event['card_instance_id'] for event in events[before:] if event['type'] == 'card_upgraded']
        elif kind == 'shuffle_zone':
            engine._rng(state, seed, step['rng']).shuffle(state['combat'][step['zone']])
        elif kind == 'gain_relic':
            relic_id = step.get('relic') or engine._random_relic(state, seed)
            engine._gain_relic(state, relic_id, seed, events)
        elif kind in ('add', 'set_default', 'set'):
            unit = state if step['scope'] == 'run' else state[step['scope']]
            if kind == 'add':
                before, after = change_number(unit, step['field'], amount)
                report = step.get('event')
                if isinstance(report, dict):
                    event = {'type': report['type'], report['amount_key']: amount}
                    if source_card is not None:
                        event['card_instance_id'] = source_card.get('instance_id')
                    events.append(event)
                elif report:
                    events.append({
                        'type': report, 'target_id': 'player', 'status': step['field'],
                        'amount': amount, 'before': before, 'after': after,
                        'source': source_card.get('def_id') if source_card is not None else source,
                    })
            elif kind == 'set_default':
                unit.setdefault(step['field'], amount)
            else:
                unit[step['field']] = amount
        else:
            raise ValueError(f'Unsupported story effect {kind!r}')
        if save:
            results[save] = card_ids
        if source_card is not None and state.get('combat') is not combat:
            break
        if 'then' in step:
            pending.extend(reversed(step['then']))
