from pathlib import Path
from types import SimpleNamespace
from unittest import mock

import app as gtn
import db
from gtn.content.story.story_content import (
    STORY_BLESSINGS,
    STORY_CARDS,
    STORY_ENEMIES,
    STORY_RELICS,
    STORY_STATUSES,
    story_content_payload,
)
from gtn.application.story.story_discovery import collect_story_discoveries
from gtn.rules.story_mode import build_initial_story_state


def _keys(discoveries):
    return {
        (
            item['content_type'],
            item['content_id'],
            item.get('variant', 'base'),
        )
        for item in discoveries
    }


def test_initial_discoveries_include_owned_content_but_not_future_map_rooms():
    state = build_initial_story_state('story-discovery-initial')
    keys = _keys(collect_story_discoveries(state))

    assert ('card', 'basic', 'base') in keys
    assert ('card', 'rose', 'base') in keys
    assert ('card', 'amulet', 'base') in keys
    assert ('relic', 'energetic', 'base') in keys
    assert ('term', 'resource:D', 'base') in keys
    assert ('term', 'resource:H', 'base') in keys
    assert not any(content_type == 'enemy' for content_type, _, _ in keys)


def test_visible_reward_and_shop_options_are_discovered_without_being_chosen():
    state = build_initial_story_state('story-discovery-options')
    starter_ids = {card['def_id'] for card in state['player']['deck']}
    card_id = next(card_id for card_id in STORY_CARDS if card_id not in starter_ids)
    relic_id = next(relic_id for relic_id in STORY_RELICS if relic_id != 'energetic')
    state['reward'] = {
        'cards': [{'card_id': card_id, 'upgraded': True}],
        'relics': [relic_id],
    }

    keys = _keys(collect_story_discoveries(state))

    assert ('card', card_id, 'upgraded') in keys
    assert ('relic', relic_id, 'base') in keys
    assert all(card['def_id'] != card_id for card in state['player']['deck'])


def test_enemy_discovery_records_only_the_intent_currently_shown():
    state = build_initial_story_state('story-discovery-enemy')
    enemy_id, definition = next(
        (enemy_id, definition)
        for enemy_id, definition in STORY_ENEMIES.items()
        if len(definition.get('moves') or ()) >= 2
    )
    state['combat'] = {
        'hand': [],
        'draw_pile': [],
        'discard_pile': [],
        'exile_pile': [],
        'equipment': [],
        'enemies': [{
            'id': 'enemy-test',
            'def_id': enemy_id,
            'move_index': 1,
            'health': definition['max_health'],
        }],
    }

    keys = _keys(collect_story_discoveries(state))

    assert ('enemy', enemy_id, 'base') in keys
    assert ('enemy', enemy_id, 'intent:1') in keys
    assert ('enemy', enemy_id, 'intent:0') not in keys


def test_enemy_discovery_prefers_the_projected_intent_over_internal_move_index():
    state = build_initial_story_state('story-discovery-projected-intent')
    enemy_id, definition = next(
        (enemy_id, definition)
        for enemy_id, definition in STORY_ENEMIES.items()
        if len(definition.get('moves') or ()) >= 2
    )
    state['combat'] = {
        'hand': [],
        'draw_pile': [],
        'discard_pile': [],
        'exile_pile': [],
        'equipment': [],
        'enemies': [{
            'id': 'enemy-projected-intent',
            'def_id': enemy_id,
            'move_index': 0,
            'intent': {'name': definition['moves'][1]['name']},
            'health': definition['max_health'],
        }],
    }

    keys = _keys(collect_story_discoveries(state))

    assert ('enemy', enemy_id, 'intent:1') in keys
    assert ('enemy', enemy_id, 'intent:0') not in keys


def test_visible_traits_statuses_and_blessing_options_unlock_their_entries():
    state = build_initial_story_state('story-discovery-terms')
    enemy_id, definition = next(
        (enemy_id, definition)
        for enemy_id, definition in STORY_ENEMIES.items()
        if definition.get('traits')
    )
    status_id = next(iter(STORY_STATUSES))
    blessing_id = next(iter(STORY_BLESSINGS))
    state['combat'] = {
        'hand': [],
        'draw_pile': [],
        'discard_pile': [],
        'exile_pile': [],
        'equipment': [],
        status_id: -2,
        'enemies': [{
            'id': 'enemy-terms',
            'def_id': enemy_id,
            'move_index': 0,
            'health': definition['max_health'],
        }],
    }
    state['blessing_options'] = [blessing_id]

    keys = _keys(collect_story_discoveries(state))

    assert ('blessing', blessing_id, 'base') in keys
    assert ('term', f'status:{status_id}', 'base') in keys
    for trait_id in definition['traits']:
        assert ('term', f'trait:{trait_id}', 'base') in keys


def test_enchantment_effects_and_card_modifiers_unlock_tags_and_statuses():
    state = build_initial_story_state('story-discovery-enchantment-terms')
    state['player']['enchantment_books'] = [
        {'book_id': 'binding_curse', 'instance_id': 'book-1'},
        {'book_id': 'attract_lightning', 'instance_id': 'book-2'},
        {'book_id': 'fall_cushioning', 'instance_id': 'book-3'},
    ]
    state['combat'] = {
        'hand': [{
            'def_id': 'bone',
            'instance_id': 'hand-1',
            'modifiers': {
                'retain': True,
                'damage_bonus': 15,
                'enchantment_electric_damage': 15,
                'enchantment_shield_bonus_once': 8,
                'enchantment_armor_break': True,
                'enchantment_rebound': True,
                'charge': 3,
                'enchantment_labels': {
                    'retain': 'binding_curse',
                    'electric_damage': 'attract_lightning',
                },
            },
        }],
        'draw_pile': [],
        'discard_pile': [],
        'exile_pile': [],
        'equipment': [],
        'enemies': [],
        'disc_active': True,
        'regeneration': 8,
        'invincible': 1,
        'sturdy': 1,
    }

    keys = _keys(collect_story_discoveries(state))

    for term_id in (
        'tag:retain',
        'tag:power',
        'tag:electric_power',
        'resource:electric_damage',
        'tag:firmness',
        'tag:armor_break',
        'tag:rebound',
        'tag:charge',
        'status:disc',
        'status:regeneration',
        'status:invincible',
        'status:sturdy',
    ):
        assert ('term', term_id, 'base') in keys


def test_explicit_talent_markers_unlock_the_referenced_talent():
    state = build_initial_story_state('story-discovery-talent-marker')
    state['player']['deck'].append({
        'def_id': 'dandelion_seed',
        'instance_id': 'dandelion-1',
    })

    keys = _keys(collect_story_discoveries(state))

    assert ('relic', 'dandelion_blessing', 'base') in keys


def test_repeated_card_definitions_keep_variant_and_instance_discoveries(monkeypatch):
    card_id = 'fixture_discovery_card'
    definition = {
        'description': {'zh': '[[status:weak]]'},
        'upgrade': {
            'description': {'zh': '[[status:vulnerable]] [[book:attract_lightning]]'},
        },
    }
    monkeypatch.setitem(STORY_CARDS, card_id, definition)
    state = {
        'player': {'deck': [{'def_id': card_id}]},
        'combat': {
            'hand': [{'def_id': card_id, 'upgraded': True}],
            'discard_pile': [{
                'def_id': card_id,
                'modifiers': {'extra_tags': ['sublime']},
            }],
            'exile_pile': [{
                'card_id': card_id,
                'upgraded': True,
                'modifiers': {'enchantment_labels': {'retain': 'binding_curse'}},
            }],
        },
    }

    result = collect_story_discoveries(state)

    expected = {
        ('card', card_id, 'base'),
        ('card', card_id, 'upgraded'),
        ('enchantment_book', 'attract_lightning', 'base'),
        ('enchantment_book', 'binding_curse', 'base'),
        ('term', 'resource:electric_damage', 'base'),
        ('term', 'status:vulnerable', 'base'),
        ('term', 'status:weak', 'base'),
        ('term', 'tag:electric_power', 'base'),
        ('term', 'tag:retain', 'base'),
        ('term', 'tag:sublime', 'base'),
    }
    assert result == [
        {'content_type': kind, 'content_id': item_id, 'variant': variant}
        for kind, item_id, variant in sorted(expected)
    ]


def test_repeated_description_parsing_keeps_live_terms_and_nested_legacy_events(monkeypatch):
    card_id = 'fixture_live_term_card'
    status_id = 'fixture_live_term'
    monkeypatch.setitem(STORY_CARDS, card_id, {'description': {'zh': f'[[status:{status_id}]]'}})
    state = {
        'player': {'deck': [{'def_id': card_id}]},
        'last_events': [{'details': [None, {'after': {'to_def_id': 'rose', 'book_id': 'impact'}}]}],
        'map': {'hidden': {'card_id': 'basic'}},
    }
    term = ('term', f'status:{status_id}', 'base')

    first = _keys(collect_story_discoveries(state))
    assert term not in first
    assert ('card', 'rose', 'base') in first
    assert ('enchantment_book', 'impact', 'base') in first
    assert ('card', 'basic', 'base') not in first

    monkeypatch.setitem(STORY_STATUSES, status_id, {'name': {'zh': '新状态'}})
    assert _keys(collect_story_discoveries(state)) == first | {term}
    monkeypatch.delitem(STORY_STATUSES, status_id)
    assert _keys(collect_story_discoveries(state)) == first


def test_story_discovery_storage_is_idempotent_and_can_mark_unread(tmp_path, monkeypatch):
    monkeypatch.setattr(db, 'DB_PATH', str(tmp_path / 'story-discovery.sqlite3'))
    db.init_db()
    user, error = db.create_user('StoryDiscover', 'Aa1!aaaa')
    assert error is None
    discoveries = [
        {'content_type': 'card', 'content_id': 'basic', 'variant': 'base'},
        {'content_type': 'term', 'content_id': 'resource:D', 'variant': 'base'},
    ]

    inserted = db.record_story_discoveries(user['id'], discoveries, 'run-1')
    assert len(inserted) == 2
    assert all(item['viewed_at'] is None for item in inserted)
    assert db.record_story_discoveries(user['id'], discoveries, 'run-1') == []

    other_user, error = db.create_user('OtherExplorer', 'Aa1!aaaa')
    assert error is None
    upgraded = dict(discoveries[0], variant='upgraded')
    relic = {'content_type': 'relic', 'content_id': 'dandelion_blessing', 'variant': 'base'}
    db.record_story_discoveries(other_user['id'], [upgraded], 'other-run')
    followup = db.record_story_discoveries(
        user['id'], [relic, discoveries[0], upgraded, relic], 'run-2',
    )
    assert [(item['content_id'], item['variant']) for item in followup] == [
        ('dandelion_blessing', 'base'), ('basic', 'upgraded'),
    ]
    assert len(db.list_story_discoveries(user['id'])) == 4

    assert db.mark_story_discoveries_viewed(user['id']) == 4
    stored = db.list_story_discoveries(user['id'])
    assert all(item['viewed_at'] for item in stored)
    assert db.mark_story_discoveries_viewed(user['id']) == 0


def test_story_compendium_uses_the_existing_story_card_renderer():
    root = Path(__file__).resolve().parents[1]
    template = (root / 'templates' / 'story.html').read_text(encoding='utf-8')
    script = (root / 'static' / 'js' / 'story.js').read_text(encoding='utf-8')
    stylesheet = (root / 'static' / 'css' / 'story.css').read_text(encoding='utf-8')

    assert 'id="story-codex-dialog"' in template
    assert 'data-story-codex-mode="cards"' in template
    assert 'createStoryCard(card, {' in script
    assert 'allowedUpgradeStates' in script
    assert '/api/story/discoveries/read' in script
    assert '@media (max-width: 600px)' in stylesheet
    assert 'grid-template-rows: 112px minmax(0, 1fr);' in stylesheet


def test_story_effect_bar_ignores_missing_status_values():
    root = Path(__file__).resolve().parents[1]
    script = (root / 'static' / 'js' / 'story.js').read_text(encoding='utf-8')

    assert 'if (!Number.isFinite(amount) || amount === 0) return;' in script
    assert 'value.textContent = String(amount);' in script


def test_story_content_inherits_source_card_flavor_text():
    source = SimpleNamespace(
        image_url='',
        image='',
        upgraded_image_url='',
        upgraded_image='',
        description='玫瑰的趣味描述。',
        description_i18n={
            'zh': '玫瑰的趣味描述。',
            'en': 'Rose flavor text.',
        },
    )

    payload = story_content_payload({'Rose': source})

    assert payload['cards']['rose']['flavor'] == source.description_i18n
    assert 'curses' not in payload


def test_story_card_terms_show_rarity_and_plain_flavor_text():
    root = Path(__file__).resolve().parents[1]
    script = (root / 'static' / 'js' / 'story.js').read_text(encoding='utf-8')
    stylesheet = (root / 'static' / 'css' / 'story.css').read_text(encoding='utf-8')

    assert "rarity.className = 'story-card-terms-rarity';" in script
    assert 'flavor.textContent = flavorText;' in script
    assert 'appendStoryRichText(flavor' not in script
    assert '.story-card-terms-rarity {' in stylesheet
    assert '.story-card-terms-flavor {' in stylesheet


def test_duplicate_story_action_rehydrates_discoveries_after_a_lost_response():
    client = gtn.app.test_client()
    run = {
        'id': 'story-run-duplicate',
        'state_version': 3,
        'state': build_initial_story_state('story-run-duplicate'),
    }
    discoveries = [{
        'content_type': 'card',
        'content_id': 'basic',
        'variant': 'base',
        'viewed_at': None,
    }]
    with (
        mock.patch.object(gtn, '_require_account_json', return_value=(41, 'StoryTester', None)),
        mock.patch.object(gtn, 'get_story_run_action', return_value={'action_id': 'retry'}),
        mock.patch.object(gtn, '_current_story_run', return_value=run),
        mock.patch.object(gtn, '_list_story_discoveries_without_blocking', return_value=discoveries),
    ):
        response = client.post('/api/story/run/action', json={
            'run_id': run['id'],
            'state_version': run['state_version'],
            'action_id': 'retry',
            'action_type': 'play_card',
            'payload': {},
        })

    assert response.status_code == 200
    payload = response.get_json()
    assert payload['duplicate'] is True
    assert payload['discoveries'] == discoveries
