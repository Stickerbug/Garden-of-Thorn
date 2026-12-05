"""Account-level discovery extraction for the story-mode compendium."""

import re
from functools import lru_cache

from gtn.content.story.story_content import (
    STORY_BLESSINGS,
    STORY_STATUSES,
    STORY_TAGS,
    STORY_TRAITS,
    STORY_TRAITS_V2,
)
from gtn.rules.story_engine import (
    STORY_CARDS, STORY_ENEMIES, STORY_ENCHANTMENT_BOOKS, STORY_RELICS, story_rules_context,
)


_RESOURCE_PATTERN = re.compile(r"\[\[icon:([DHEM])\]\]|(?<![A-Za-z])([DHEM])(?![A-Za-z])")
_RESOURCE_ICON_PATTERN = re.compile(r"\[\[icon:([A-Za-z0-9_]+)\]\]")
_TERM_MARKER_PATTERN = re.compile(
    r"\[\[(tag|status|trait|relic|talent|enchantment_book|book|event|blessing|enemy|card):([a-z0-9_.:-]+)\]\]",
    re.IGNORECASE,
)
_CARD_COLLECTION_KEYS = (
    'deck', 'hand', 'draw_pile', 'discard_pile', 'exile_pile', 'equipment',
)
_RESOURCE_TERMS = frozenset(('D', 'H', 'E', 'M', 'electric_damage'))
_EFFECT_RESOURCE_HINTS = {
    'damage': 'D', 'damage_per_status': 'D', 'damage_from_shield': 'D',
    'damage_per_elixir': 'D', 'self_damage': 'D',
    'heal': 'H', 'self_heal': 'H', 'allies_heal': 'H', 'heal_to_full': 'H',
    'elixir': 'E', 'turn_elixir': 'E',
    'magic': 'M', 'turn_magic': 'M',
    'electric_damage': 'electric_damage',
    'magic_x_electric_damage': 'electric_damage',
    'random_electric_damage': 'electric_damage',
}
_ACTIVE_REFERENCE_KINDS = {
    'card_id': 'card', 'def_id': 'card', 'from_def_id': 'card', 'to_def_id': 'card',
    'relic': 'relic', 'relic_id': 'relic', 'selected_relic_id': 'relic',
    'blessing': 'blessing', 'blessing_id': 'blessing',
    'status': 'status', 'status_id': 'status',
    'trait': 'trait', 'trait_id': 'trait',
    'book_id': 'book', 'enchantment_book': 'book', 'selected_enchantment_book_id': 'book',
}
_WALKABLE_VALUES = (dict, list, tuple)

_ENCHANTMENT_TERM_GRANTS = {
    'damage_bonus': (('tag', 'power'),),
    'electric_damage': (('tag', 'electric_power'), ('resource', 'electric_damage')),
    'shield_bonus_once': (('tag', 'firmness'),),
    'armor_break': (('tag', 'armor_break'),),
    'swift': (('tag', 'swift'),),
    'temporary_swift': (('tag', 'temporary_swift'),),
    'dense': (('tag', 'power'), ('tag', 'temporary_heavy')),
    'rebound': (('tag', 'rebound'),),
    'wide': (('tag', 'wide'),),
    'retain': (('tag', 'retain'),),
    'exile_void': (('tag', 'exile'), ('tag', 'void')),
    'disc_once': (('status', 'disc'),),
    'fire_on_hit_once': (('status', 'fire'),),
    'immunity_once': (('status', 'negative_status_immunity'),),
    'weak_once': (('status', 'weak'),),
    'power_once': (('status', 'power'),),
    'impact_once': (('status', 'weak'), ('status', 'vulnerable')),
    'reflection_once': (('status', 'reflection'),),
    'vulnerable_once': (('status', 'vulnerable'),),
    'lethal_guard': (('status', 'invincible'), ('status', 'regeneration')),
}

_CARD_MODIFIER_TERM_GRANTS = {
    'retain': (('tag', 'retain'),),
    'favorite': (('tag', 'favorite'),),
    'infect': (('tag', 'infect'),),
    'force_exile': (('tag', 'exile'),),
    'force_void': (('tag', 'void'),),
    'charge': (('tag', 'charge'),),
    'damage_bonus': (('tag', 'power'),),
    'enchantment_electric_damage': (
        ('tag', 'electric_power'),
        ('resource', 'electric_damage'),
    ),
    'enchantment_shield_bonus_once': (('tag', 'firmness'),),
    'enchantment_armor_break': (('tag', 'armor_break'),),
    'enchantment_rebound': (('tag', 'rebound'),),
    'swift': (('tag', 'swift'),),
    'temporary_swift': (('tag', 'temporary_swift'),),
    'magic_swift': (('tag', 'magic_swift'),),
    'temporary_heavy': (('tag', 'temporary_heavy'),),
}


def _localized_values(value):
    if isinstance(value, dict):
        return tuple(str(item or '') for item in value.values())
    return (str(value or ''),)


@lru_cache(maxsize=2048)
def _text_discovery_references(text: str) -> tuple[tuple[str, str], ...]:
    # Only cache parsing. Reference resolution uses the current catalogs.
    references = [('resource', match.group(1)) for match in _RESOURCE_ICON_PATTERN.finditer(text)]
    references.extend(
        ('resource', match.group(1) or match.group(2)) for match in _RESOURCE_PATTERN.finditer(text)
    )
    references.extend(
        (match.group(1).lower(), match.group(2)) for match in _TERM_MARKER_PATTERN.finditer(text)
    )
    return tuple(references)


def _walk_values(value, fields=None):
    if isinstance(value, dict):
        for raw_key, item in value.items():
            key = str(raw_key)
            if fields is None or key in fields:
                yield key, item
            if isinstance(item, _WALKABLE_VALUES):
                yield from _walk_values(item, fields)
    elif isinstance(value, (list, tuple)):
        for item in value:
            if isinstance(item, _WALKABLE_VALUES):
                yield from _walk_values(item, fields)


def _effective_card_definition(card_id, upgraded=False):
    definition = STORY_CARDS.get(str(card_id or ''))
    if not definition:
        return None
    if upgraded and isinstance(definition.get('upgrade'), dict):
        return definition | definition['upgrade']
    return definition


def _status_is_visible(value):
    try:
        return float(value or 0) != 0
    except (TypeError, ValueError):
        return bool(value)


def collect_story_discoveries(state):
    """Return normalized discoveries that are currently visible in ``state``.

    The extractor deliberately ignores the generated route map. Future rooms may
    already exist in the server state, but they have not been shown to the player.
    """
    state = state if isinstance(state, dict) else {}
    with story_rules_context(state):
        return _collect_story_discoveries(state)


def _collect_story_discoveries(state):
    found = set()
    scanned_card_definitions = set()
    term_catalogs = {
        'tag': STORY_TAGS,
        'status': STORY_STATUSES,
        'trait': STORY_TRAITS | STORY_TRAITS_V2 if state.get('card_rules_version') == 2 else STORY_TRAITS,
        'resource': _RESOURCE_TERMS,
    }

    def add(content_type, content_id, variant='base'):
        content_type = str(content_type or '').strip().lower()
        content_id = str(content_id or '').strip()
        variant = str(variant or 'base').strip().lower()
        if content_type and content_id:
            found.add((content_type, content_id, variant))

    def add_term(kind, term_id):
        term_id = str(term_id or '').strip()
        catalog = term_catalogs.get(kind)
        if catalog is not None and term_id in catalog:
            found.add(('term', f'{kind}:{term_id}', 'base'))

    def add_definition_terms(definition):
        if not isinstance(definition, dict):
            return
        for tag_id in definition.get('tags') or ():
            add_term('tag', tag_id)
        text_values = []
        for field in ('description', 'flavor', 'name'):
            text_values.extend(_localized_values(definition.get(field)))
        if definition.get('cost_e') is not None:
            add_term('resource', 'E')
        if definition.get('cost_m') is not None:
            add_term('resource', 'M')
        for text in text_values:
            for marker_kind, marker_id in _text_discovery_references(text):
                if marker_kind in {'tag', 'status', 'trait', 'resource'}:
                    add_term(marker_kind, marker_id)
                elif marker_kind in {'relic', 'talent'}:
                    add('relic', marker_id)
                elif marker_kind in {'enchantment_book', 'book'}:
                    add_enchantment_book(marker_id)
                elif marker_kind in {'card', 'enemy', 'event', 'blessing'}:
                    add(marker_kind, marker_id)
        for key, value in _walk_values(definition.get('effects') or ()):
            if isinstance(value, str):
                if value in STORY_STATUSES:
                    add_term('status', value)
                if value in STORY_TAGS and key in ('tag', 'tags'):
                    add_term('tag', value)
            if key == 'type':
                resource = _EFFECT_RESOURCE_HINTS.get(value)
                if resource is not None:
                    add_term('resource', resource)

    def add_card(card_or_id, upgraded=None):
        card_object = None
        if isinstance(card_or_id, dict):
            card_object = card_or_id
            card_id = card_or_id.get('def_id') or card_or_id.get('card_id')
            is_upgraded = bool(card_or_id.get('upgraded'))
        else:
            card_id = card_or_id
            is_upgraded = bool(upgraded)
        card_id = str(card_id or '')
        definition_key = (card_id, is_upgraded)
        if definition_key not in scanned_card_definitions:
            definition = _effective_card_definition(card_id, is_upgraded)
            if not definition:
                return
            add('card', card_id, 'upgraded' if is_upgraded else 'base')
            add_definition_terms(definition)
            scanned_card_definitions.add(definition_key)
        # Copies of the same card can still have different discovered modifiers.
        if isinstance(card_object, dict) and isinstance(
            card_object.get('modifiers'), dict
        ):
            modifiers = card_object['modifiers']
            for tag_id in modifiers.get('extra_tags') or ():
                add_term('tag', tag_id)
            for key, grants in _CARD_MODIFIER_TERM_GRANTS.items():
                value = modifiers.get(key)
                if key == 'charge':
                    try:
                        active = int(value or 0) > 0
                    except (TypeError, ValueError):
                        active = False
                else:
                    active = bool(value)
                if active:
                    for kind, term_id in grants:
                        add_term(kind, term_id)
            labels = modifiers.get('enchantment_labels')
            if isinstance(labels, dict):
                for book_id in labels.values():
                    add_enchantment_book(book_id)

    def add_relic(relic_id):
        relic_id = str(relic_id or '')
        definition = STORY_RELICS.get(relic_id)
        if not definition:
            return
        add('relic', relic_id)
        add_definition_terms(definition)

    def add_blessing(blessing_id):
        blessing_id = str(blessing_id or '')
        definition = STORY_BLESSINGS.get(blessing_id)
        if not definition:
            return
        add('blessing', blessing_id)
        add_definition_terms(definition)

    def add_enchantment_book(book_or_id):
        book_id = (
            book_or_id.get('book_id')
            if isinstance(book_or_id, dict)
            else book_or_id
        )
        book_id = str(book_id or '')
        definition = STORY_ENCHANTMENT_BOOKS.get(book_id)
        if not definition:
            return
        add('enchantment_book', book_id)
        add_definition_terms(definition)
        for kind, term_id in _ENCHANTMENT_TERM_GRANTS.get(
            definition.get('script') or '', ()
        ):
            add_term(kind, term_id)

    def add_enemy(enemy):
        if not isinstance(enemy, dict):
            return
        enemy_id = str(enemy.get('def_id') or '')
        definition = STORY_ENEMIES.get(enemy_id)
        if not definition:
            return
        add('enemy', enemy_id)
        intent = enemy.get('intent') if isinstance(enemy.get('intent'), dict) else {}
        move_index = intent.get('move_index')
        if not isinstance(move_index, int) and intent.get('name') is not None:
            move_index = next(
                (
                    index
                    for index, move in enumerate(definition.get('moves') or ())
                    if move.get('name') == intent.get('name')
                ),
                None,
            )
        if not isinstance(move_index, int):
            move_index = enemy.get('move_index')
        if isinstance(move_index, int) and 0 <= move_index < len(definition.get('moves') or ()):
            add('enemy', enemy_id, f'intent:{move_index}')
            add_definition_terms(definition['moves'][move_index])
        for trait_id in definition.get('traits') or ():
            add_term('trait', trait_id)
        for status_id in STORY_STATUSES:
            if _status_is_visible(enemy.get(status_id)):
                add_term('status', status_id)

    player = state.get('player') if isinstance(state.get('player'), dict) else {}
    for card in player.get('deck') or ():
        add_card(card)
    for relic_id in player.get('relics') or ():
        add_relic(relic_id)
    for blessing_id in player.get('blessings') or ():
        add_blessing(blessing_id)
    if player.get('blessing'):
        add_blessing(player.get('blessing'))
    for book in player.get('enchantment_books') or ():
        add_enchantment_book(book)

    combat = state.get('combat') if isinstance(state.get('combat'), dict) else {}
    for key in _CARD_COLLECTION_KEYS:
        for card in combat.get(key) or ():
            add_card(card)
    for enemy in combat.get('enemies') or ():
        add_enemy(enemy)
    for status_id in STORY_STATUSES:
        status_value = combat.get(status_id)
        if status_id == 'disc' and combat.get('disc_active'):
            status_value = 1
        if _status_is_visible(status_value):
            add_term('status', status_id)

    reward = state.get('reward') if isinstance(state.get('reward'), dict) else {}
    for card in reward.get('cards') or ():
        add_card(card)
    for relic_id in reward.get('relics') or ():
        add_relic(relic_id)
    add_relic(reward.get('relic'))
    add_relic(reward.get('selected_relic_id'))
    add_enchantment_book(reward.get('enchantment_book'))
    add_enchantment_book(reward.get('selected_enchantment_book_id'))
    selected_card_id = reward.get('selected_card_id')
    if selected_card_id:
        selected = next(
            (
                card for card in reward.get('cards') or ()
                if isinstance(card, dict) and card.get('card_id') == selected_card_id
            ),
            selected_card_id,
        )
        add_card(selected)

    room = state.get('room') if isinstance(state.get('room'), dict) else {}
    for card in room.get('cards') or ():
        add_card(card)
    for relic in room.get('relics') or ():
        add_relic(relic.get('relic_id') if isinstance(relic, dict) else relic)
    add_relic(room.get('relic'))
    for book in room.get('enchantment_books') or ():
        add_enchantment_book(
            book.get('book_id') if isinstance(book, dict) else book
        )

    # Current event results may reveal generated content without adding it to
    # the deck. Restrict this recursive scan to the active room and last events.
    for visible in (room, state.get('last_events') or ()):
        for key, value in _walk_values(visible, _ACTIVE_REFERENCE_KINDS):
            kind = _ACTIVE_REFERENCE_KINDS[key]
            if kind == 'card':
                add_card(value)
            elif kind == 'relic':
                add_relic(value)
            elif kind == 'blessing':
                add_blessing(value)
            elif kind == 'book':
                add_enchantment_book(value)
            else:
                add_term(kind, value)

    for blessing_id in state.get('blessing_options') or ():
        add_blessing(blessing_id)

    return [
        {'content_type': kind, 'content_id': content_id, 'variant': variant}
        for kind, content_id, variant in sorted(found)
    ]
