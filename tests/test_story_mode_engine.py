import copy
import json
from pathlib import Path
from random import Random

import pytest

from gtn.content.story.story_content import (
    STORY_BLESSINGS,
    STORY_CARD_IMAGE_URLS,
    STORY_CARDS,
    STORY_CARD_TYPES,
    STORY_ENCHANTMENT_BOOKS,
    STORY_ENCOUNTERS,
    STORY_ENEMIES,
    STORY_ENEMY_IMAGE_URLS,
    STORY_PLAYER_ATTACK_EFFECT_TYPES,
    STORY_RARITIES,
    STORY_RELICS,
    STORY_REWARD_CARD_IDS,
    STORY_STATUS_IMAGE_URLS,
    STORY_STATUSES,
    STORY_TRAITS,
    initial_story_player,
    validate_story_content,
)
from gtn.rules.story_engine import (
    StoryActionError,
    _card_values,
    _draw_cards,
    _enemy_intent,
    _enemy_physical_damage,
    _forge_story_cards,
    _gain_enchantment_book,
    _gain_elixir,
    _gain_magic,
    _is_card_playable,
    _new_card,
    _new_event_room,
    _refresh_combat_projections,
    _reward_choices,
    _run_turn_start_equipment,
    _start_combat,
    apply_story_action,
)
from gtn.rules.story_mode import (
    STORY_FLOOR_COUNT,
    _connect_floors,
    build_initial_story_state,
    generate_boss_rush_map,
    generate_story_map,
)


def _journey_state(seed='story-test', difficulty='normal', biome='garden'):
    state = build_initial_story_state(seed)
    state, _ = apply_story_action(
        state,
        'start_journey',
        {'biome': biome, 'difficulty': difficulty},
        seed,
    )
    state['blessing_options'] = list(STORY_BLESSINGS)
    return state


def _begin_combat(seed='story-test'):
    state = _journey_state(seed)
    state, _ = apply_story_action(
        state,
        'choose_blessing',
        {'blessing_id': 'max_health'},
        seed,
    )
    node = next(
        node
        for floor in state['map']['floors']
        for node in floor['nodes']
        if node['status'] == 'available'
    )
    state, events = apply_story_action(
        state,
        'enter_node',
        {'node_id': node['id']},
        seed,
    )
    return state, events


def _inject_hand_card(state, def_id, upgraded=False):
    card = _new_card(state, def_id, upgraded)
    state['combat']['hand'].append(card)
    return card


def test_story_choices_resume_remaining_steps_with_results_after_reload(monkeypatch):
    seed = 'persisted-effect-choices'
    state, _ = _begin_combat(seed)
    combat = state['combat']
    source = _new_card(state, 'rose')
    first = _new_card(state, 'basic')
    second = _new_card(state, 'rose')
    drawn = _new_card(state, 'glass')
    combat['hand'] = [source, first, second]
    combat['draw_pile'] = [drawn]
    monkeypatch.setitem(STORY_CARDS['rose'], 'effects', (
        {'type': 'draw', 'amount': 1, 'save': 'drawn'},
        {'type': 'choose_cards', 'kind': 'active_discard', 'amount': 1, 'zones': ('hand',),
         'title': {'zh': '选择要弃掉的牌'},
         'move': {'zone': 'discard_pile', 'active_discard': True}, 'save': 'discarded'},
        {'type': 'choose_cards', 'kind': 'hand_to_draw_top', 'amount': 1, 'zones': ('hand',),
         'title': {'zh': '选择放到牌堆顶的牌'},
         'move': {'zone': 'draw_pile', 'position': 'top'}},
        {'type': 'draw', 'amount': {'count': 'discarded'}},
        {'type': 'elixir', 'amount': {'count': 'drawn'}},
    ))
    state, _ = apply_story_action(state, 'play_card', {'card_instance_id': source['instance_id']}, seed)
    combat = state['combat']
    old_elixir = combat['elixir']
    assert combat['active_discards_this_turn'] == 0
    assert combat['draw_pile'] == []

    payload = {'selected_card_ids': [first['instance_id']]}
    state, events = apply_story_action(json.loads(json.dumps(state)), 'resolve_card_choice', payload, seed)
    assert any(event['type'] == 'card_discarded' for event in events)
    assert state['combat']['pending_card_choice']['kind'] == 'hand_to_draw_top'
    assert state['combat']['elixir'] == old_elixir

    payload = {'selected_card_ids': [second['instance_id']]}
    state, events = apply_story_action(json.loads(json.dumps(state)), 'resolve_card_choice', payload, seed)
    assert not state['combat'].get('pending_card_choice')
    assert state['combat']['hand'][-1]['instance_id'] == second['instance_id']
    assert state['combat']['active_discards_this_turn'] == 1
    assert state['combat']['elixir'] == old_elixir + 1
    assert any(event['type'] == 'draw' for event in events)


@pytest.mark.parametrize(
    ('character_id', 'relic_magic'),
    (('common_flower', 0), ('mage', 1)),
)
def test_story_magic_resets_between_combats_but_keeps_explicit_next_combat_bonus(
    character_id,
    relic_magic,
):
    seed = f'story-combat-magic-reset-{character_id}'
    state = build_initial_story_state(seed, character_id=character_id)
    state['player']['magic'] = 37
    state['player']['next_combat_magic_bonus'] = 2

    _start_combat(
        state,
        {'type': 'combat'},
        seed,
        [],
        encounter_override=[{'def_id': 'soldier_ant'}],
    )

    assert state['combat']['magic'] == 2 + relic_magic
    assert state['player']['magic'] == 0
    assert 'next_combat_magic_bonus' not in state['player']

    state['combat'] = None
    _start_combat(
        state,
        {'type': 'combat'},
        f'{seed}-second',
        [],
        encounter_override=[{'def_id': 'soldier_ant'}],
    )

    assert state['combat']['magic'] == relic_magic


def test_termite_mound_psionic_fountain_halves_linked_minion_max_health():
    seed = 'story-termite-psionic-fountain-half'
    state = build_initial_story_state(seed)
    _start_combat(
        state,
        {'type': 'combat'},
        seed,
        [],
        encounter_override=[
            {'def_id': 'termite_soldier'},
            {'def_id': 'termite_mound'},
        ],
    )
    soldier = next(
        enemy
        for enemy in state['combat']['enemies']
        if enemy['def_id'] == 'termite_soldier'
    )
    assert soldier.get('psionic_sustain') == 1
    assert soldier.get('psionic_connection', 0) == 0
    assert soldier['max_health'] == max(
        1,
        STORY_ENEMIES['termite_soldier']['max_health'] // 2,
    )
    assert soldier['health'] <= soldier['max_health']


def test_magic_assembler_random_bloom_pool_is_not_limited_to_one_card():
    seed = 'story-magic-assembler-pool'
    state = build_initial_story_state(seed)
    _start_combat(
        state,
        {'type': 'combat'},
        seed,
        [],
        encounter_override=[{'def_id': 'soldier_ant'}],
    )
    equipment = _new_card(state, 'magic_assembler')
    state['combat']['equipment'].append(equipment)
    generated = set()
    for index in range(200):
        events = []
        _run_turn_start_equipment(state, f'{seed}-{index}', events)
        for event in events:
            if event.get('type') == 'equipment_triggered' and event.get('generated_def_id'):
                generated.add(event['generated_def_id'])
        state['combat']['hand'] = []
    assert len(generated) > 5


def test_story_disc_halves_enemy_physical_damage_until_next_player_turn():
    state = build_initial_story_state('story-disc')
    _start_combat(
        state,
        {'type': 'combat'},
        'story-disc',
        [],
        encounter_override=[{'def_id': 'soldier_ant'}],
    )
    combat = state['combat']
    combat['hand'] = []
    combat['draw_pile'] = []
    combat['discard_pile'] = []
    combat['elixir'] = 10
    state['player']['health'] = 80
    disc = _inject_hand_card(state, 'disc')

    state, _ = apply_story_action(
        state,
        'play_card',
        {'card_instance_id': disc['instance_id']},
        'story-disc-play',
    )
    assert state['combat']['disc_active'] is True

    state, events = apply_story_action(state, 'end_turn', {}, 'story-disc-end')

    damage_events = [
        event for event in events
        if event.get('type') == 'player_damage'
    ]
    assert damage_events[0]['amount'] == 3
    assert state['player']['health'] == 77
    assert state['combat']['disc_active'] is False


def test_story_resources_can_exceed_legacy_display_maximums():
    state, _ = _begin_combat('unbounded-story-resources')
    events = []
    original_elixir = state['combat']['elixir']
    original_magic = state['combat']['magic']
    _gain_elixir(state, 25000, events)
    _gain_magic(state, 25000, events)
    assert state['combat']['elixir'] == original_elixir + 25000
    assert state['combat']['magic'] == original_magic + 25000
    assert state['combat']['elixir'] > state['player']['max_elixir']
    assert state['combat']['magic'] > state['player']['max_magic']
    assert any(
        event.get('type') == 'elixir'
        and event.get('amount') == 25000
        and event.get('before') == original_elixir
        and event.get('after') == original_elixir + 25000
        for event in events
    )
    assert any(
        event.get('type') == 'magic'
        and event.get('amount') == 25000
        and event.get('before') == original_magic
        and event.get('after') == original_magic + 25000
        for event in events
    )


def test_story_turn_start_resets_elixir_without_lowering_current_magic():
    seed = 'story-resource-reset'
    state, _ = _begin_combat(seed)
    state['combat']['opening_redraw_pending'] = False
    state['combat']['elixir'] = 41
    state['combat']['magic'] = 29
    state['player']['max_elixir'] = 7
    state['player']['magic'] = 3
    state['player']['health'] = state['player']['max_health'] = 999
    for enemy in state['combat']['enemies']:
        enemy['stun'] = 1

    state, _ = apply_story_action(state, 'end_turn', {}, seed)

    assert state['phase'] == 'combat'
    assert state['combat']['elixir'] == 7
    assert state['combat']['magic'] == 29


def test_story_turn_start_does_not_refill_magic_to_player_baseline():
    seed = 'story-magic-no-free-refill'
    state, _ = _begin_combat(seed)
    state['player']['health'] = state['player']['max_health'] = 999
    state['player']['magic'] = 9
    state['combat']['magic'] = 1
    for enemy in state['combat']['enemies']:
        enemy['stun'] = 1

    state, _ = apply_story_action(state, 'end_turn', {}, seed)

    assert state['phase'] == 'combat'
    assert state['combat']['magic'] == 1


def test_story_surrender_directly_ends_run_without_revive():
    seed = 'story-surrender'
    state, _ = _begin_combat(seed)
    state['player']['health'] = 17
    state['player']['relics'].append('world_tree_leaf')

    state, events = apply_story_action(state, 'surrender', {}, seed)

    assert state['phase'] == 'game_over'
    assert state['player']['health'] == 0
    assert state.get('recovery_checkpoint') is None
    assert state['combat'].get('turn') == 'ended'
    assert any(event.get('type') == 'story_surrender' for event in events)
    assert any(event.get('type') == 'game_over' for event in events)
    assert not any(event.get('type') == 'revive' for event in events)


def test_story_draw_reshuffles_discard_during_the_same_draw_action():
    seed = 'story-mid-draw-reshuffle'
    state, _ = _begin_combat(seed)
    combat = state['combat']
    combat['hand'] = []
    first = _new_card(state, 'basic')
    second = _new_card(state, 'rose')
    third = _new_card(state, 'heavy')
    combat['draw_pile'] = [first]
    combat['discard_pile'] = [second, third]
    events = []

    drawn = _draw_cards(state, 3, seed, events)

    assert set(drawn) == {
        first['instance_id'],
        second['instance_id'],
        third['instance_id'],
    }
    assert combat['draw_pile'] == []
    assert combat['discard_pile'] == []
    assert any(event.get('type') == 'reshuffle' for event in events)
    assert any(event.get('type') == 'draw' and event.get('count') == 3 for event in events)


def test_story_draw_stops_at_hand_limit_without_burning_or_reshuffling():
    seed = 'story-full-hand-stops-draw'
    state, _ = _begin_combat(seed)
    combat = state['combat']
    combat['hand'] = [_new_card(state, 'basic') for _ in range(10)]
    top_card = _new_card(state, 'rose')
    discard_card = _new_card(state, 'heavy')
    combat['draw_pile'] = [top_card]
    combat['discard_pile'] = [discard_card]
    streams_before = copy.deepcopy(state.get('rng_streams'))
    events = []

    drawn = _draw_cards(state, 4, seed, events)

    assert drawn == []
    assert len(combat['hand']) == 10
    assert combat['draw_pile'] == [top_card]
    assert combat['discard_pile'] == [discard_card]
    assert state.get('rng_streams') == streams_before
    assert not any(event.get('type') in {'draw', 'reshuffle', 'hand_overflow'} for event in events)


def test_story_batch_draw_only_fills_remaining_hand_capacity():
    seed = 'story-partial-hand-capacity'
    state, _ = _begin_combat(seed)
    combat = state['combat']
    combat['hand'] = [_new_card(state, 'basic') for _ in range(9)]
    lower_card = _new_card(state, 'rose')
    top_card = _new_card(state, 'heavy')
    combat['draw_pile'] = [lower_card, top_card]
    combat['discard_pile'] = []
    events = []

    drawn = _draw_cards(state, 3, seed, events)

    assert drawn == [top_card['instance_id']]
    assert len(combat['hand']) == 10
    assert combat['draw_pile'] == [lower_card]
    assert combat['discard_pile'] == []
    assert not any(event.get('type') == 'hand_overflow' for event in events)
    assert next(event for event in events if event.get('type') == 'draw')['count'] == 1


def test_story_card_draw_effect_does_not_burn_cards_while_hand_is_full():
    seed = 'story-full-hand-card-draw'
    state, _ = _begin_combat(seed)
    combat = state['combat']
    feather = _new_card(state, 'feather')
    combat['hand'] = [feather] + [_new_card(state, 'basic') for _ in range(9)]
    top_card = _new_card(state, 'rose')
    combat['draw_pile'] = [top_card]
    combat['discard_pile'] = []
    combat['elixir'] = 10

    state, events = apply_story_action(
        state,
        'play_card',
        {'card_instance_id': feather['instance_id']},
        seed,
    )

    combat = state['combat']
    assert len(combat['hand']) == 10
    assert combat['hand'][-1] == top_card
    assert combat['draw_pile'] == []
    assert any(card['instance_id'] == feather['instance_id'] for card in combat['discard_pile'])
    assert any(event.get('type') == 'draw' and event.get('count') == 1 for event in events)
    assert not any(event.get('type') == 'hand_overflow' for event in events)


def test_story_content_is_valid_and_reward_pool_excludes_special_cards():
    validate_story_content()
    assert len(STORY_CARDS) >= 60
    assert len(STORY_BLESSINGS) == 8
    assert all(not item['name']['zh'] for item in STORY_BLESSINGS.values())
    assert STORY_CARDS['startled']['type'] == 'curse'
    assert STORY_CARDS['slimed']['type'] == 'infect'
    assert STORY_CARDS['mark']['rarity'] == 'super'
    assert STORY_CARDS['mark']['owner'] == 'neutral'
    assert 'exile' in STORY_CARDS['mark']['tags']
    initial_player = initial_story_player()
    assert initial_player['relics'] == ['energetic']
    assert initial_player['gold'] == 99
    assert STORY_RELICS['energetic']['script'] == 'floor_heal'


def test_duplicate_termite_soldiers_start_on_their_configured_moves():
    seed = 'termite-pair-intents'
    state = _journey_state(seed)
    state, _ = apply_story_action(
        state,
        'choose_blessing',
        {'blessing_id': 'max_health'},
        seed,
    )
    _start_combat(
        state,
        {'type': 'combat'},
        seed,
        [],
        encounter_override=[
            {'def_id': 'termite_soldier', 'move_index': 0},
            {'def_id': 'termite_soldier', 'move_index': 2},
        ],
    )
    enemies = state['combat']['enemies']
    assert len(enemies) == 2
    assert enemies[0]['move_step'] == 0
    assert enemies[1]['move_step'] == 2
    assert enemies[0]['intent']['move_index'] == 0
    assert enemies[1]['intent']['move_index'] == 2


def test_card_rewards_never_offer_the_same_card_twice():
    state = _journey_state('unique-card-rewards')
    choices = _reward_choices(state, 'unique-card-rewards', 'combat', count=6)
    assert len(choices) == 6
    card_ids = [choice['card_id'] for choice in choices]
    assert len(card_ids) == len(set(card_ids))


def test_rigid_uses_blockade_for_the_first_five_even_hand_slots():
    seed = 'rigid-not-deadlock'
    state = _journey_state(seed)
    state['player']['relics'].append('rigid')
    state, _ = apply_story_action(
        state,
        'choose_blessing',
        {'blessing_id': 'max_health'},
        seed,
    )
    _start_combat(
        state,
        {'type': 'combat'},
        seed,
        [],
        encounter_override=[{'def_id': 'soldier_ant'}],
    )
    hand = state['combat']['hand']
    assert len(hand) >= 1
    assert state['combat']['blockade'] == 5
    assert state['combat'].get('locked') is None
    for index, card in enumerate(hand):
        expected_blocked = index % 2 == 1 and index // 2 < 5
        assert _is_card_playable(state, card) == (not expected_blocked)


def test_story_attack_effect_types_share_one_calculation_contract():
    attack_effect_types = {
        str(effect.get('type') or '')
        for definition in STORY_CARDS.values()
        if definition.get('type') == 'thorn'
        for effect in (
            tuple(definition.get('effects') or ())
            + tuple((definition.get('upgrade') or {}).get('effects') or ())
        )
        if str(effect.get('type') or '').startswith('damage')
    }
    assert attack_effect_types == set(STORY_PLAYER_ATTACK_EFFECT_TYPES)


def test_story_infect_filter_uses_the_short_status_label():
    assert STORY_CARD_TYPES['infect']['name']['zh'] == '状态'


def test_story_statuses_use_their_dedicated_icons():
    expected = {
        'entangle': '/static/assets/story-status-icons/entangle.svg',
        'evil_eye': '/static/assets/status-icons/nazar.svg',
        'temporary_power': '/static/assets/story-status-icons/temporary-power.svg',
        'vulnerable': '/static/assets/story-status-icons/vulnerable.svg',
        'fragile': '/static/assets/story-status-icons/fragile.svg',
    }
    for status_id, image_url in expected.items():
        assert STORY_STATUS_IMAGE_URLS[status_id] == image_url
        assert STORY_STATUSES[status_id]['image_url'] == image_url
        assert (Path(__file__).resolve().parents[1] / image_url.removeprefix('/')).is_file()
    for trait_id in ('sturdy', 'hidden'):
        image_url = STORY_TRAITS[trait_id]['image_url']
        assert (Path(__file__).resolve().parents[1] / image_url.removeprefix('/')).is_file()
    for enemy_id in ('crab', 'turtle'):
        image_url = STORY_ENEMY_IMAGE_URLS[enemy_id]
        assert (Path(__file__).resolve().parents[1] / image_url.removeprefix('/')).is_file()
    assert all(
        STORY_CARDS[card_id]['type'] not in ('curse', 'infect')
        and STORY_CARDS[card_id]['rarity'] not in ('super', 'special')
        for card_id in STORY_REWARD_CARD_IDS
    )


def test_immediate_blessings_apply_the_latest_defined_rewards():
    seed = 'story-blessing-immediate'

    health_state = _journey_state(seed)
    initial_health = health_state['player']['health']
    initial_max_health = health_state['player']['max_health']
    health_state, _ = apply_story_action(
        health_state,
        'choose_blessing',
        {'blessing_id': 'max_health'},
        seed,
    )
    assert health_state['player']['max_health'] == initial_max_health + 15
    assert health_state['player']['health'] == initial_health + 15
    assert health_state['player']['blessings'] == ['max_health']

    rare_state = _journey_state(seed)
    initial_deck_size = len(rare_state['player']['deck'])
    rare_state, rare_events = apply_story_action(
        rare_state,
        'choose_blessing',
        {'blessing_id': 'rare_card'},
        seed,
    )
    gained_rare = next(
        event for event in rare_events
        if event.get('type') == 'card_gained'
    )
    assert len(rare_state['player']['deck']) == initial_deck_size + 1
    assert STORY_CARDS[gained_rare['card_id']]['rarity'] == 'ultra'

    gold_state = _journey_state(seed)
    gold_state, _ = apply_story_action(
        gold_state,
        'choose_blessing',
        {'blessing_id': 'gold'},
        seed,
    )
    assert gold_state['player']['gold'] == 199

    relic_state = _journey_state(seed)
    relic_state, _ = apply_story_action(
        relic_state,
        'choose_blessing',
        {'blessing_id': 'relic_and_fatigue'},
        seed,
    )
    assert len(relic_state['player']['relics']) == 2
    assert relic_state['player']['deck'][-1]['def_id'] == 'fatigued'

    wealth_state = _journey_state(seed)
    wealth_state, _ = apply_story_action(
        wealth_state,
        'choose_blessing',
        {'blessing_id': 'wealth_and_basics'},
        seed,
    )
    assert wealth_state['player']['gold'] == 349
    assert [card['def_id'] for card in wealth_state['player']['deck'][-2:]] == [
        'basic',
        'rose',
    ]


def test_blessing_can_transform_or_remove_the_selected_deck_instance():
    seed = 'story-blessing-deck-change'
    transform_state = _journey_state(seed)
    selected = transform_state['player']['deck'][0]
    selected['upgraded'] = True
    selected['modifiers'] = {'temporary': 3}
    instance_id = selected['instance_id']
    original_def_id = selected['def_id']
    transform_state, events = apply_story_action(
        transform_state,
        'choose_blessing',
        {
            'blessing_id': 'transform_card',
            'card_instance_id': instance_id,
        },
        seed,
    )
    transformed = next(
        card for card in transform_state['player']['deck']
        if card['instance_id'] == instance_id
    )
    assert transformed['def_id'] != original_def_id
    assert transformed['upgraded'] is False
    assert 'modifiers' not in transformed
    assert any(event.get('type') == 'card_transformed' for event in events)

    remove_state = _journey_state(seed)
    removed = remove_state['player']['deck'][0]
    initial_size = len(remove_state['player']['deck'])
    remove_state, events = apply_story_action(
        remove_state,
        'choose_blessing',
        {
            'blessing_id': 'remove_card',
            'card_instance_id': removed['instance_id'],
        },
        seed,
    )
    assert len(remove_state['player']['deck']) == initial_size - 1
    assert all(
        card['instance_id'] != removed['instance_id']
        for card in remove_state['player']['deck']
    )
    assert any(
        event.get('type') == 'card_removed'
        and event.get('source') == 'blessing'
        for event in events
    )


def test_eternal_cards_are_not_valid_blessing_transform_targets():
    seed = 'story-eternal-transform-lock'
    state = _journey_state(seed)
    eternal = _new_card(state, 'corruption')
    state['player']['deck'].append(eternal)

    with pytest.raises(StoryActionError) as error:
        apply_story_action(
            state,
            'choose_blessing',
            {
                'blessing_id': 'transform_card',
                'card_instance_id': eternal['instance_id'],
            },
            seed,
        )

    assert error.value.code == 'ETERNAL_CARD_LOCKED'


def test_double_card_reward_blessing_resolves_two_complete_reward_rounds():
    seed = 'story-blessing-double-reward'
    state = _journey_state(seed)
    state, _ = apply_story_action(
        state,
        'choose_blessing',
        {'blessing_id': 'double_card_reward'},
        seed,
    )
    assert state['phase'] == 'reward'
    assert state['reward']['source'] == 'blessing'
    assert state['reward']['round_index'] == 1
    assert state['reward']['round_total'] == 2
    assert state['player']['blessings'] == ['double_card_reward']

    first_card_id = state['reward']['cards'][0]['card_id']
    state, _ = apply_story_action(
        state,
        'choose_reward',
        {'reward_type': 'card', 'card_id': first_card_id},
        seed,
    )
    state, events = apply_story_action(
        state,
        'choose_reward',
        {'reward_type': 'continue'},
        seed,
    )
    assert state['phase'] == 'reward'
    assert state['reward']['round_index'] == 2
    assert any(
        event.get('type') == 'blessing_card_reward_started'
        and event.get('round_index') == 2
        for event in events
    )

    state, _ = apply_story_action(
        state,
        'choose_reward',
        {'reward_type': 'card', 'card_id': ''},
        seed,
    )
    state, _ = apply_story_action(
        state,
        'choose_reward',
        {'reward_type': 'continue'},
        seed,
    )
    assert state['phase'] == 'map'
    assert state['reward'] is None
    assert any(
        node['status'] == 'available'
        for floor in state['map']['floors']
        for node in floor['nodes']
    )


def test_updated_story_card_balance_matches_the_latest_design():
    assert STORY_CARDS['coffee']['effects'][0]['amount'] == 3
    assert STORY_CARDS['bur']['effects'][0]['amount'] == 9
    assert STORY_CARDS['shell']['upgrade']['cost_e'] == 1
    assert STORY_CARDS['sponge']['cost_e'] == 1
    assert STORY_CARDS['sponge']['upgrade']['cost_e'] == 0
    assert STORY_CARDS['light']['effects'][0] == {
        'type': 'damage',
        'amount': 3,
        'hits': 2,
    }
    assert STORY_CARDS['light']['upgrade']['effects'][0]['amount'] == 4
    assert 'exile' not in STORY_CARDS['heavy']['tags']
    assert STORY_CARDS['magic_shell']['effects'][1]['amount'] == 4
    assert STORY_CARDS['magic_shell']['upgrade']['effects'][1]['amount'] == 5
    assert STORY_CARDS['crystal_leaf']['cost_e'] == 3
    assert STORY_CARDS['crystal_leaf']['effects'][0]['amount'] == 2
    assert STORY_CARDS['magic_crystal_leaf']['type'] == 'root'
    assert STORY_CARDS['magic_crystal_leaf']['effects'][0]['amount'] == 3
    assert STORY_CARDS['dna']['type'] == 'root'
    assert STORY_CARDS['chromosome']['effects'][0]['amount'] == 7
    assert STORY_CARDS['moon_rock']['upgrade']['effects'][1]['amount'] == -1
    assert STORY_CARDS['nuke']['rarity'] == 'rare'
    assert STORY_CARDS['rmb']['effects'][0]['amount'] == 25
    assert STORY_CARDS['rmb']['upgrade']['effects'][0]['amount'] == 35
    assert STORY_CARDS['bubble']['rarity'] == 'ultra'
    assert STORY_CARDS['magic_bubble']['rarity'] == 'ultra'
    for card_id in ('rice', 'glass', 'dust', 'pyrite', 'feather'):
        assert STORY_CARDS[card_id]['rarity'] == 'rare'


def test_updated_story_relic_and_garden_enemy_balance():
    assert STORY_RELICS['bargaining']['amount'] == 50
    assert STORY_RELICS['world_tree_leaf']['rarity'] == 'special'
    assert STORY_RELICS['dandelion_blessing']['amount'] == 7
    assert STORY_ENEMIES['soldier_ant']['moves'][0]['effects'][0]['amount'] == 6
    assert STORY_ENEMIES['soldier_ant']['moves'][1]['effects'][0]['amount'] == 14
    assert STORY_ENEMIES['young_ant']['max_health'] == 11
    assert STORY_ENEMIES['worker_ant']['max_health'] == 32
    assert STORY_ENEMIES['wasp']['moves'][0]['effects'][0]['amount'] == 6
    assert STORY_ENEMIES['wasp']['moves'][0]['effects'][0]['lunatic_amount'] == 8
    # Workbook 同步（2026-10-23）：蜈蚣体节 HP 52 -> 41。
    assert STORY_ENEMIES['centipede']['max_health'] == 41
    assert STORY_ENEMIES['avocado']['moves'][0]['name']['en'] == 'Expand'
    assert STORY_ENEMIES['avocado']['moves'][0]['effects'][1]['amount'] == 2
    assert STORY_ENEMIES['spider_yoba']['moves'][1]['effects'][0]['amount'] == 13
    assert STORY_ENEMIES['digger']['max_health'] == 198
    assert STORY_ENEMIES['digger']['moves'][1]['effects'][0]['amount'] == 3
    assert STORY_ENEMIES['ant_queen']['max_health'] == 152
    assert STORY_ENEMIES['ant_queen']['moves'][2]['effects'][0]['amount'] == 5
    assert STORY_ENEMIES['ant_queen']['moves'][3]['effects'][0]['amount'] == 2
    assert STORY_ENEMIES['hive']['max_health'] == 172
    assert STORY_ENEMIES['hive']['moves'][0]['effects'][0]['wither'] == 4
    assert STORY_ENCOUNTERS['garden']['boss'][0] == (
            'ant_queen',
            'worker_ant',
            'worker_ant',
            'young_ant',
        )


def test_story_rarity_default_colors():
    assert {
        rarity: definition['color']
        for rarity, definition in STORY_RARITIES.items()
    } == {
        'primary': '#7EEF6D',
        'common': '#FFE65D',
        'rare': '#861FDE',
        'ultra': '#FF2B75',
        'super': '#2BFFA3',
        'unique': '#555555',
    }


def test_story_card_descriptions_do_not_end_with_full_stops():
    for card_id, definition in STORY_CARDS.items():
        descriptions = [definition.get('description')]
        descriptions.append((definition.get('upgrade') or {}).get('description'))
        for description in descriptions:
            if isinstance(description, dict):
                for language, text in description.items():
                    assert not str(text).rstrip().endswith(('。', '.')), (
                        card_id,
                        language,
                        text,
                    )


def test_every_story_enemy_has_a_packaged_image():
    project_root = Path(__file__).resolve().parents[1]
    for enemy_id, definition in STORY_ENEMIES.items():
        image_url = definition.get('image_url')
        assert image_url, enemy_id
        assert image_url.startswith('/static/assets/story-enemies/'), enemy_id
        assert (project_root / image_url.removeprefix('/')).is_file(), enemy_id


def test_story_patch_card_status_and_trait_images_are_packaged():
    project_root = Path(__file__).resolve().parents[1]
    image_groups = (
        (STORY_CARD_IMAGE_URLS, STORY_CARDS),
        (STORY_STATUS_IMAGE_URLS, STORY_STATUSES),
        (
            {
                trait_id: definition['image_url']
                for trait_id, definition in STORY_TRAITS.items()
            },
            STORY_TRAITS,
        ),
    )
    referenced_urls = set()
    for image_urls, definitions in image_groups:
        for definition_id, image_url in image_urls.items():
            assert image_url not in referenced_urls, definition_id
            referenced_urls.add(image_url)
            assert (project_root / image_url.removeprefix('/')).is_file(), definition_id
            if definitions is not None:
                assert definitions[definition_id]['image_url'] == image_url

    assert len(STORY_CARD_IMAGE_URLS) >= 16
    assert len(STORY_STATUS_IMAGE_URLS) >= 9
    assert len(STORY_TRAITS) >= 19


def test_story_enemy_traits_reference_defined_visual_terms():
    expected = {
        'centipede': ('adjacent',),
        'sunflower': ('sturdy',),
        'avocado': ('swell',),
        'ant_queen': ('nourish',),
        'hive': ('summon_after_death',),
    }
    for enemy_id, trait_ids in expected.items():
        assert STORY_ENEMIES[enemy_id]['traits'] == trait_ids
        assert all(trait_id in STORY_TRAITS for trait_id in trait_ids)


def test_story_map_has_sixteen_floors_no_early_elites_and_no_crossing_edges():
    story_map = generate_story_map('map-test', stage=1, biome='garden')
    assert len(story_map['floors']) == STORY_FLOOR_COUNT
    assert story_map['floors'][0]['nodes'][0]['type'] == 'blessing'
    assert story_map['floors'][-1]['nodes'][0]['type'] == 'boss'
    assert all(
        3 <= floor['width'] <= 7
        for floor in story_map['floors'][1:14]
    )
    final_rest_floor = story_map['floors'][14]
    assert final_rest_floor['width'] == 3
    assert {node['type'] for node in final_rest_floor['nodes']} == {'rest'}
    boss_node = story_map['floors'][15]['nodes'][0]
    assert {
        (edge['from'], edge['to'])
        for edge in story_map['edges']
        if edge['from'] in {node['id'] for node in final_rest_floor['nodes']}
    } == {
        (node['id'], boss_node['id'])
        for node in final_rest_floor['nodes']
    }
    incoming_final_rest_ids = {
        edge['to']
        for edge in story_map['edges']
        if edge['to'] in {node['id'] for node in final_rest_floor['nodes']}
    }
    assert incoming_final_rest_ids == {node['id'] for node in final_rest_floor['nodes']}
    assert all(
        node['type'] != 'elite'
        for floor in story_map['floors'][:6]
        for node in floor['nodes']
    )
    nodes = {
        node['id']: node
        for floor in story_map['floors']
        for node in floor['nodes']
    }
    by_floor = {}
    for edge in story_map['edges']:
        source = nodes[edge['from']]
        target = nodes[edge['to']]
        by_floor.setdefault(source['floor'], []).append((source, target))
    for edges in by_floor.values():
        for index, (left_source, left_target) in enumerate(edges):
            for right_source, right_target in edges[index + 1:]:
                assert (
                    (left_source['x'] - right_source['x'])
                    * (left_target['x'] - right_target['x'])
                ) >= 0


def test_story_floor_links_preserve_seeded_edge_and_draw_order():
    rng = Random(3)
    positions = (0.2, 0.4, 0.6, 0.8)
    previous = [{'id': f'a{index}', 'x': x} for index, x in enumerate(positions)]
    following = [{'id': f'b{index}', 'x': x} for index, x in enumerate(positions)]

    edges = _connect_floors(rng, previous, following)

    assert [(edge['from'], edge['to']) for edge in edges] == [
        ('a0', 'b0'), ('a0', 'b1'), ('a1', 'b1'), ('a1', 'b2'),
        ('a2', 'b2'), ('a3', 'b2'), ('a3', 'b3'),
    ]
    assert rng.random() == 0.83746908209646


def test_story_map_avoids_adjacent_shop_rest_and_elite_nodes_across_many_seeds():
    restricted = {'shop', 'rest', 'elite'}
    generated_widths = set()
    for seed_index in range(96):
        story_map = generate_story_map(
            f'map-adjacency-{seed_index}',
            stage=1 + seed_index % 3,
            biome=('garden', 'desert', 'ocean', 'jungle', 'factory')[seed_index % 5],
            difficulty=('normal', 'hard', 'lunatic')[seed_index % 3],
        )
        nodes = {
            node['id']: node
            for floor in story_map['floors']
            for node in floor['nodes']
        }
        generated_widths.update(
            floor['width'] for floor in story_map['floors'][1:14]
        )
        for floor in story_map['floors']:
            for left, right in zip(floor['nodes'], floor['nodes'][1:]):
                if floor['floor'] == 15 and left['type'] == right['type'] == 'rest':
                    continue
                assert not (left['type'] == right['type'] and left['type'] in restricted)
        for edge in story_map['edges']:
            source = nodes[edge['from']]
            target = nodes[edge['to']]
            assert not (source['type'] == target['type'] and source['type'] in restricted)
    assert generated_widths == {3, 4, 5, 6, 7}


def test_boss_rush_map_is_an_eleven_room_fixed_single_route_block():
    story_map = generate_boss_rush_map(
        'boss-rush-map',
        block=3,
        biome='desert',
        difficulty='hard',
    )

    assert story_map['mode'] == 'boss_rush'
    assert story_map['floor_offset'] == 22
    assert story_map['floor_count'] == 33
    assert [floor['floor'] for floor in story_map['floors']] == list(range(23, 34))
    assert [floor['nodes'][0]['type'] for floor in story_map['floors']] == [
        'blessing', 'boss', 'rest', 'chest', 'boss', 'rest',
        'chest', 'boss', 'rest', 'chest', 'shop',
    ]
    assert all(floor['width'] == 1 for floor in story_map['floors'])
    assert len(story_map['edges']) == 10
    assert all(
        node['status'] == 'locked'
        for floor in story_map['floors']
        for node in floor['nodes']
    )


def test_visible_boss_node_freezes_and_runs_the_same_seeded_encounter():
    seed = 'boss-map-preview'
    state = _journey_state(seed)
    repeated = _journey_state(seed)
    boss_node = next(
        node
        for floor in state['map']['floors']
        for node in floor['nodes']
        if node['type'] == 'boss'
    )
    repeated_boss = next(
        node
        for floor in repeated['map']['floors']
        for node in floor['nodes']
        if node['type'] == 'boss'
    )
    assert boss_node['boss_def_id'] in STORY_ENEMIES
    assert boss_node['encounter_specs'] == repeated_boss['encounter_specs']
    assert boss_node['boss_def_id'] == boss_node['encounter_specs'][0]['def_id']

    state, _ = apply_story_action(
        state,
        'choose_blessing',
        {'blessing_id': 'max_health'},
        seed,
    )
    boss_node = next(
        node
        for floor in state['map']['floors']
        for node in floor['nodes']
        if node['type'] == 'boss'
    )
    encounter_counter = state['rng_streams']['encounter:boss']
    expected_ids = [spec['def_id'] for spec in boss_node['encounter_specs']]
    # dev_* 动作现在只接受“以开发人员模式开始的旅程”。
    state['dev_mode'] = True
    state, _ = apply_story_action(
        state,
        'dev_jump_node',
        {'node_id': boss_node['id']},
        seed,
    )

    assert [enemy['def_id'] for enemy in state['combat']['enemies']] == expected_ids
    assert state['rng_streams']['encounter:boss'] == encounter_counter


def test_boss_rush_opens_after_ten_card_rewards_and_one_talent():
    seed = 'boss-rush-opening'
    state = build_initial_story_state(seed)
    initial_relic_count = len(state['player']['relics'])

    state, _ = apply_story_action(
        state,
        'start_journey',
        {'biome': 'garden', 'difficulty': 'normal', 'mode': 'boss_rush'},
        seed,
    )

    assert state['journey_mode'] == 'boss_rush'
    assert state['phase'] == 'reward'
    assert state['reward']['source'] == 'boss_rush_start_cards'
    assert state['reward']['round_total'] == 10
    assert state['map']['floors'][0]['nodes'][0]['status'] == 'locked'
    assert [card['def_id'] for card in state['player']['deck']] == ['amulet']
    boss_nodes = [
        node
        for floor in state['map']['floors']
        for node in floor['nodes']
        if node['type'] == 'boss'
    ]
    assert len(boss_nodes) == 3
    assert all(node.get('boss_def_id') in STORY_ENEMIES for node in boss_nodes)
    assert state['rng_streams']['encounter:boss'] == len(boss_nodes)

    for round_index in range(1, 11):
        reward = state['reward']
        assert reward['round_index'] == round_index
        choice = reward['cards'][0]
        card_id = choice.get('card_id') if isinstance(choice, dict) else choice
        state, events = apply_story_action(
            state,
            'choose_reward',
            {'reward_type': 'card', 'card_id': card_id},
            seed,
        )
        assert any(event['type'] == 'reward_claimed' for event in events)
        if round_index < 10:
            assert state['reward']['source'] == 'boss_rush_start_cards'
            assert state['reward']['round_index'] == round_index + 1

    assert len(state['player']['deck']) == 11
    assert state['phase'] == 'reward'
    assert state['reward']['source'] == 'boss_rush_start_relic'
    relic_id = state['reward']['relic']
    state, _ = apply_story_action(
        state,
        'choose_reward',
        {'reward_type': 'relic', 'relic_id': relic_id},
        seed,
    )
    state, _ = apply_story_action(
        state,
        'choose_reward',
        {'reward_type': 'continue'},
        seed,
    )

    assert state['phase'] == 'map'
    assert state['current_floor'] == 1
    assert state['map']['floors'][0]['nodes'][0]['status'] == 'available'
    assert len(state['player']['relics']) == initial_relic_count + 1


def test_boss_rush_stage_choice_advances_endlessly_without_curses():
    seed = 'boss-rush-loop'
    state = build_initial_story_state(seed)
    assert 'curses' not in state
    state['journey_mode'] = 'boss_rush'
    state['difficulty'] = 'normal'

    for block in (2, 3):
        state['phase'] = 'stage_choice'
        state['room'] = {
            'type': 'stage_choice',
            'stage': block,
            'biomes': ['garden'],
            'boss_rush': True,
        }
        state, events = apply_story_action(
            state,
            'choose_stage',
            {'biome': 'garden'},
            seed,
        )

        first_node = state['map']['floors'][0]['nodes'][0]
        assert state['phase'] == 'map'
        assert state['stage'] == block
        assert state['current_floor'] == (block - 1) * 11 + 1
        assert state['map']['floor_count'] == block * 11
        assert first_node['status'] == 'available'
        assert 'curses' not in state
        assert any(
            event.get('type') == 'stage_started'
            and event.get('mode') == 'boss_rush'
            and 'curse_id' not in event
            for event in events
        )


def test_lunatic_stage_three_gate_boss_completes_without_reward():
    seed = 'lunatic-gate-boss'
    state = build_initial_story_state(seed)
    state['stage'] = 3
    state['biome'] = 'garden'
    state['difficulty'] = 'lunatic'
    state['journey_mode'] = 'standard'
    state['map'] = generate_story_map(seed, stage=3, biome='garden', difficulty='lunatic')
    node = state['map']['floors'][15]['nodes'][0]
    assert node['floor'] == 16
    assert node['type'] == 'boss'
    node['status'] = 'current'
    state['current_floor'] = node['floor']
    state['current_node_id'] = node['id']
    starting_gold = state['player']['gold']
    events = []
    _start_combat(
        state,
        node,
        seed,
        events,
        encounter_override=[{'def_id': 'soldier_ant'}],
    )
    state['combat']['opening_redraw_pending'] = False
    state['combat']['draw_pile'] = []
    state['combat']['discard_pile'] = []
    state['combat']['exile_pile'] = []
    target = state['combat']['enemies'][0]
    target['health'] = 1
    target['shield'] = 0
    state['combat']['hand'] = [_new_card(state, 'basic')]

    state, events = apply_story_action(
        state,
        'play_card',
        {
            'card_instance_id': state['combat']['hand'][0]['instance_id'],
            'target_id': target['id'],
        },
        seed,
    )

    assert state['phase'] == 'map'
    assert state['reward'] is None
    assert state['combat'] is None
    assert state['player']['gold'] == starting_gold
    completed_node = next(
        item
        for floor in state['map']['floors']
        for item in floor['nodes']
        if item['id'] == node['id']
    )
    assert completed_node['status'] == 'completed'
    assert any(
        event.get('type') == 'combat_victory'
        and event.get('source') == 'lunatic_gate_boss'
        and event.get('gold') == 0
        for event in events
    )


def test_entering_a_new_stage_restores_all_health():
    state = build_initial_story_state('stage-heal')
    state['player']['max_health'] = 120
    state['player']['health'] = 17
    state['phase'] = 'stage_choice'
    state['room'] = {
        'type': 'stage_choice',
        'stage': 2,
        'biomes': ['jungle'],
    }

    state, events = apply_story_action(
        state,
        'choose_stage',
        {'biome': 'jungle'},
        'stage-heal',
    )

    assert state['stage'] == 2
    assert state['player']['health'] == 120
    assert any(
        event.get('type') == 'heal'
        and event.get('amount') == 103
        and event.get('source') == 'stage_transition'
        for event in events
    )


def test_a_complete_three_stage_journey_can_reach_the_terminal_state():
    seed = 'full-journey'
    state = build_initial_story_state(seed)
    action_count = 0

    while state.get('phase') not in ('complete', 'game_over'):
        action_count += 1
        assert action_count < 1000
        operations = state.get('pending_deck_operations') or []
        if operations:
            operation = operations[0]
            minimum = int(operation.get('minimum', operation.get('count')) or 0)
            state, _ = apply_story_action(
                state,
                'resolve_deck_operation',
                {'selected_card_ids': operation.get('candidate_ids', [])[:minimum]},
                seed,
            )
            continue
        state['player']['health'] = max(100000, int(state['player']['health']))
        state['player']['max_health'] = max(
            100000,
            int(state['player']['max_health']),
        )
        state['player']['gold'] = max(100000, int(state['player']['gold']))
        phase = state['phase']

        if phase == 'journey_setup':
            state, _ = apply_story_action(
                state,
                'start_journey',
                {'biome': 'garden', 'difficulty': 'normal'},
                seed,
            )
            state['blessing_options'] = list(STORY_BLESSINGS)
        elif phase == 'blessing':
            state, _ = apply_story_action(
                state,
                'choose_blessing',
                {'blessing_id': state['blessing_options'][0]},
                seed,
            )
        elif phase == 'map':
            node = next(
                node
                for floor in state['map']['floors']
                for node in floor['nodes']
                if node['status'] == 'available'
            )
            state, _ = apply_story_action(
                state,
                'enter_node',
                {'node_id': node['id']},
                seed,
            )
        elif phase == 'combat':
            combat = state['combat']
            if combat.get('opening_redraw_pending'):
                state, _ = apply_story_action(
                    state,
                    'opening_redraw',
                    {'selected_card_ids': []},
                    seed,
                )
                continue
            combat['turn'] = 'player'
            combat['card_play_limit'] = None
            combat['elixir'] = 999
            combat['magic'] = 999
            living_enemies = [
                enemy for enemy in combat['enemies']
                if int(enemy['health']) > 0
            ]
            target = next(
                (
                    enemy for enemy in living_enemies
                    if enemy.get('def_id') == 'termite_mound'
                ),
                living_enemies[0],
            )
            target['health'] = 1
            target['shield'] = 0
            target['reflection'] = 0
            card = _new_card(state, 'basic')
            # Blockade now locks even-numbered hand slots, so inserting at the
            # front keeps the journey-driving card playable regardless of stacks.
            combat['hand'].insert(0, card)
            state, _ = apply_story_action(
                state,
                'play_card',
                {
                    'card_instance_id': card['instance_id'],
                    'target_id': target['id'],
                },
                seed,
            )
        elif phase == 'reward':
            reward_payload = {}
            if (
                'grab_every_card' in state['player'].get('relics', [])
                and state['reward'].get('cards')
            ):
                first_reward = state['reward']['cards'][0]
                reward_payload['card_id'] = (
                    first_reward.get('card_id')
                    if isinstance(first_reward, dict)
                    else first_reward
                )
            state, _ = apply_story_action(
                state,
                'choose_reward',
                reward_payload,
                seed,
            )
        elif phase == 'room':
            room = state['room']
            raw_options = list(room.get('options', []))
            options = [
                option.get('id') if isinstance(option, dict) else option
                for option in raw_options
            ]
            preferred = {
                'rest': 'heal',
                'chest': 'claim',
                'shop': 'leave',
            }.get(room.get('type'))
            if room.get('type') == 'event':
                raw_option = next(
                    (
                        value for value in raw_options
                        if not isinstance(value, dict) or not value.get('selection')
                    ),
                    raw_options[0],
                )
                option = raw_option.get('id') if isinstance(raw_option, dict) else raw_option
            else:
                option = preferred if preferred in options else next(
                    (
                        value for value in ('pass_by', 'leave', 'escape', 'observe')
                        if value in options
                    ),
                    options[0],
                )
            room_payload = {'option': option}
            if room.get('event_id') == 'card_trader' and option == 'trade_card':
                room_payload['card_instance_id'] = room['trade_candidates'][0]
            state, _ = apply_story_action(
                state,
                'resolve_room',
                room_payload,
                seed,
            )
        elif phase == 'stage_choice':
            state, _ = apply_story_action(
                state,
                'choose_stage',
                {
                    'biome': state['room']['biomes'][0],
                },
                seed,
            )
        else:
            raise AssertionError(f'Unhandled story phase: {phase}')

    assert state['phase'] == 'complete'
    assert state['stage'] == 3
    assert state['completed'] is True


def test_first_battle_supports_multiple_enemies_and_explicit_targeting():
    state, events = _begin_combat('multi-target')
    assert state['phase'] == 'combat'
    assert 1 <= len(state['combat']['enemies']) <= 4
    assert events[-1]['type'] == 'combat_start'
    while len(state['combat']['enemies']) < 2:
        state['combat']['enemies'].append({
            **state['combat']['enemies'][0],
            'id': f"enemy-{len(state['combat']['enemies']) + 1}",
        })
    card = _inject_hand_card(state, 'basic')
    first, second = state['combat']['enemies'][:2]
    first_health = first['health']
    second_health = second['health']
    state, _ = apply_story_action(
        state,
        'play_card',
        {'card_instance_id': card['instance_id'], 'target_id': second['id']},
        'multi-target',
    )
    assert state['combat']['enemies'][0]['health'] == first_health
    assert state['combat']['enemies'][1]['health'] == second_health - 6


def test_wide_strike_hits_every_living_enemy():
    state, _ = _begin_combat('wide-strike')
    while len(state['combat']['enemies']) < 2:
        state['combat']['enemies'].append({
            **state['combat']['enemies'][0],
            'id': f"enemy-{len(state['combat']['enemies']) + 1}",
        })
    card = _inject_hand_card(state, 'lightning')
    before = [enemy['health'] for enemy in state['combat']['enemies']]
    state, _ = apply_story_action(
        state,
        'play_card',
        {'card_instance_id': card['instance_id']},
        'wide-strike',
    )
    after = [enemy['health'] for enemy in state['combat']['enemies']]
    assert after == [value - 6 for value in before]


def test_exact_hand_selection_is_server_validated_and_actively_discarded():
    state, _ = _begin_combat('selection')
    card = _inject_hand_card(state, 'amulet')
    other = next(item for item in state['combat']['hand'] if item is not card)
    target = state['combat']['enemies'][0]
    with pytest.raises(StoryActionError) as error:
        apply_story_action(
            state,
            'play_card',
            {'card_instance_id': card['instance_id'], 'target_id': target['id']},
            'selection',
        )
    assert error.value.code == 'CARD_SELECTION_REQUIRED'
    state, events = apply_story_action(
        state,
        'play_card',
        {
            'card_instance_id': card['instance_id'],
            'target_id': target['id'],
            'selected_card_ids': [other['instance_id']],
        },
        'selection',
    )
    assert any(item['instance_id'] == other['instance_id'] for item in state['combat']['discard_pile'])
    assert any(
        event.get('type') == 'card_discarded'
        and event.get('card_instance_id') == other['instance_id']
        and event.get('reason') == 'active'
        for event in events
    )


def test_sewage_makes_hand_free_without_an_initial_card_choice():
    state, _ = _begin_combat('sewage-selection')
    state['combat']['elixir'] = 10
    sewage = _inject_hand_card(state, 'sewage')
    selected = _inject_hand_card(state, 'basic')

    state, events = apply_story_action(
        state,
        'play_card',
        {'card_instance_id': sewage['instance_id']},
        'sewage-selection',
    )
    selected_after = next(
        card for card in state['combat']['hand']
        if card['instance_id'] == selected['instance_id']
    )
    assert state['combat']['sewage_active'] is True
    assert selected_after['modifiers']['temporary_free_e'] is True
    assert any(
        card['instance_id'] == sewage['instance_id']
        for card in state['combat']['exile_pile']
    )
    assert not any(event.get('type') == 'card_choice_required' for event in events)


def test_exact_story_card_choices_reject_sublime_cards_as_candidates():
    state, _ = _begin_combat('sublime-selection')
    state['combat']['elixir'] = 10
    amulet = _inject_hand_card(state, 'amulet')
    sublime = _inject_hand_card(state, 'mark')
    ordinary = _inject_hand_card(state, 'basic')
    state['combat']['hand'] = [amulet, sublime, ordinary]
    target = state['combat']['enemies'][0]

    with pytest.raises(StoryActionError) as error:
        apply_story_action(
            state,
            'play_card',
            {
                'card_instance_id': amulet['instance_id'],
                'target_id': target['id'],
                'selected_card_ids': [sublime['instance_id']],
            },
            'sublime-selection',
        )
    assert error.value.code == 'INVALID_CARD_SELECTION'


def test_end_turn_runs_enemy_actions_and_starts_a_fresh_player_turn():
    state, _ = _begin_combat('turn-cycle')
    state, events = apply_story_action(state, 'end_turn', {}, 'turn-cycle')
    assert state['phase'] in ('combat', 'game_over')
    assert any(event['type'] == 'enemy_action' for event in events)
    if state['phase'] == 'combat':
        assert state['combat']['turn'] == 'player'
        assert state['combat']['round'] == 2
        assert len(state['combat']['hand']) <= 10


def test_unrelenting_weak_stays_active_on_the_players_next_turn():
    seed = 'unrelenting-next-turn'
    state, _ = _begin_combat(seed)
    combat = state['combat']
    combat['hand'] = []
    combat['draw_pile'] = []
    combat['discard_pile'] = []
    combat['exile_pile'] = []
    combat['elixir'] = 10
    state['player']['health'] = state['player']['max_health'] = 999
    for enemy in combat['enemies']:
        enemy['stun'] = 1
    _inject_hand_card(state, 'unrelenting')

    state, _ = apply_story_action(state, 'end_turn', {}, seed)
    assert state['combat']['round'] == 2
    assert state['combat']['turn'] == 'player'
    assert state['combat']['weak'] == 1

    # 下一回合不再持有该诅咒时，虚弱在再下一个回合开始时正常衰减。
    state['combat']['hand'] = []
    state, _ = apply_story_action(state, 'end_turn', {}, f'{seed}:second')
    assert state['combat']['round'] == 3
    assert state['combat']['turn'] == 'player'
    assert state['combat']['weak'] == 0


def test_corruption_has_no_void_tag_and_punishes_at_end_of_turn():
    assert 'exile' in STORY_CARDS['corruption']['tags']
    assert 'eternal' in STORY_CARDS['corruption']['tags']
    assert 'void' not in STORY_CARDS['corruption']['tags']

    seed = 'corruption-end-of-turn'
    state, _ = _begin_combat(seed)
    combat = state['combat']
    combat['hand'] = []
    combat['draw_pile'] = [_new_card(state, 'basic') for _ in range(6)]
    combat['discard_pile'] = []
    combat['exile_pile'] = []
    combat['elixir'] = 10
    state['player']['health'] = 50
    state['player']['max_health'] = 100
    for enemy in combat['enemies']:
        enemy['stun'] = 1
    _inject_hand_card(state, 'corruption')

    state, events = apply_story_action(state, 'end_turn', {}, seed)
    assert state['player']['health'] == 47
    assert any(
        event.get('type') == 'player_damage'
        and event.get('amount') == 3
        and event.get('source') == 'corruption'
        for event in events
    )
    assert 'corruption' in [
        card['def_id'] for card in state['combat']['discard_pile']
    ]
    assert 'corruption' not in [
        card['def_id'] for card in state['combat']['hand']
    ]


def test_corruption_exiles_when_played():
    seed = 'corruption-play-exile'
    state, _ = _begin_combat(seed)
    combat = state['combat']
    combat['hand'] = []
    combat['draw_pile'] = []
    combat['discard_pile'] = []
    combat['exile_pile'] = []
    combat['elixir'] = 10
    for enemy in combat['enemies']:
        enemy['stun'] = 1
    corruption = _inject_hand_card(state, 'corruption')

    state, _ = apply_story_action(
        state,
        'play_card',
        {'card_instance_id': corruption['instance_id']},
        seed,
    )
    assert corruption['instance_id'] in {
        card['instance_id'] for card in state['combat']['exile_pile']
    }
    assert corruption['instance_id'] not in {
        card['instance_id'] for card in state['combat']['hand']
    }
    assert corruption['instance_id'] not in {
        card['instance_id'] for card in state['combat']['discard_pile']
    }


def test_daisy_delayed_damage_settles_when_the_next_turn_starts():
    seed = 'daisy-delayed-settlement'
    state, _ = _begin_combat(seed)
    combat = state['combat']
    combat['hand'] = []
    combat['draw_pile'] = []
    combat['discard_pile'] = []
    combat['elixir'] = 10
    state['player']['health'] = state['player']['max_health'] = 999
    for enemy in combat['enemies']:
        enemy['stun'] = 1
        enemy['health'] = enemy['max_health'] = 999
        enemy['shield'] = 0
    daisy = _inject_hand_card(state, 'daisy')
    target = combat['enemies'][0]

    state, _ = apply_story_action(
        state,
        'play_card',
        {
            'card_instance_id': daisy['instance_id'],
            'target_id': target['id'],
        },
        seed,
    )
    assert state['combat']['turn_effects']

    state, events = apply_story_action(state, 'end_turn', {}, f'{seed}:end')
    assert state['phase'] == 'combat'
    delayed_hits = [
        event for event in events
        if event.get('type') == 'enemy_damage'
        and event.get('source') == 'daisy'
        and event.get('amount') == 18
    ]
    assert delayed_hits
    assert not state['combat'].get('turn_effects')


def test_magic_acid_is_a_bloom_skill_not_an_equipment():
    assert STORY_CARDS['magic_acid']['type'] == 'bloom'
    assert STORY_CARDS['magic_acid']['effects'][0]['active_discard']
    assert STORY_CARDS['magic_acid']['tags'] == ('exile',)


def test_salt_returns_the_next_actual_damage_to_its_source_immediately():
    seed = 'salt-retaliation'
    state, _ = _begin_combat(seed)
    combat = state['combat']
    enemy = combat['enemies'][0]
    enemy.update({
                'def_id': 'soldier_ant',
        'name': {'zh': '兵蚁', 'en': 'Soldier Ant'},
                'health': 56,
                'max_health': 56,
        'shield': 0,
            'power': 4,
                'move_index': 0,
    })
    combat['enemies'] = [enemy]
    combat['hand'] = []
    combat['elixir'] = 10
    salt = _inject_hand_card(state, 'salt')

    state, _ = apply_story_action(
        state,
        'play_card',
        {'card_instance_id': salt['instance_id']},
        seed,
    )
    assert state['combat']['shield'] == 6
    assert state['combat']['salt_multipliers'] == [1]

    player_health = state['player']['health']
    enemy_health = state['combat']['enemies'][0]['health']
    state, events = apply_story_action(state, 'end_turn', {}, seed)

    assert state['player']['health'] == player_health - 4
    assert state['combat']['enemies'][0]['health'] == enemy_health - 4
    assert state['combat']['salt_multipliers'] == []
    returned = next(
        event
        for event in events
        if event.get('type') == 'enemy_damage' and event.get('source') == 'salt'
    )
    assert returned['amount'] == 4


def test_fission_does_not_consume_or_repeat_on_another_fission():
    seed = 'fission-excludes-itself'
    state, _ = _begin_combat(seed)
    combat = state['combat']
    combat['hand'] = []
    combat['elixir'] = 10
    first = _inject_hand_card(state, 'fission')
    second = _inject_hand_card(state, 'fission')
    rose = _inject_hand_card(state, 'rose')

    state, _ = apply_story_action(
        state,
        'play_card',
        {'card_instance_id': first['instance_id']},
        seed,
    )
    state, _ = apply_story_action(
        state,
        'play_card',
        {'card_instance_id': second['instance_id']},
        seed,
    )
    assert state['combat']['next_skill_repeats'] == 1

    state, _ = apply_story_action(
        state,
        'play_card',
        {'card_instance_id': rose['instance_id']},
        seed,
    )
    assert state['combat']['shield'] == 10
    assert state['combat']['next_skill_repeats'] == 0


def test_fission_resolves_chromosome_card_moves_sequentially_without_duplicates():
    seed = 'fission-chromosome-sequential-move'
    state, _ = _begin_combat(seed)
    combat = state['combat']
    combat['hand'] = []
    combat['draw_pile'] = [
        _new_card(state, 'basic'),
        _new_card(state, 'rose'),
    ]
    first_discard = _new_card(state, 'bur')
    second_discard = _new_card(state, 'leaf')
    combat['discard_pile'] = [first_discard, second_discard]
    combat['elixir'] = 10
    fission = _inject_hand_card(state, 'fission')
    chromosome = _inject_hand_card(state, 'chromosome', upgraded=True)

    state, _ = apply_story_action(
        state,
        'play_card',
        {'card_instance_id': fission['instance_id']},
        seed,
    )
    state, _ = apply_story_action(
        state,
        'play_card',
        {
            'card_instance_id': chromosome['instance_id'],
            'selected_discard_ids': [first_discard['instance_id']],
        },
        seed,
    )

    combat = state['combat']
    pending = combat.get('pending_card_choice') or {}
    option_ids = {
        option['instance_id']
        for option in pending.get('cards', [])
    }
    assert pending.get('kind') == 'repeat_card_play'
    assert first_discard['instance_id'] not in option_ids
    assert second_discard['instance_id'] in option_ids
    assert combat['shield'] == 7

    state, _ = apply_story_action(
        state,
        'resolve_card_choice',
        {'selected_card_ids': [second_discard['instance_id']]},
        seed,
    )

    combat = state['combat']
    assert not combat.get('pending_card_choice')
    assert combat['shield'] == 14
    assert combat['draw_pile'][-1]['instance_id'] == second_discard['instance_id']
    assert any(
        card['instance_id'] == first_discard['instance_id']
        for card in combat['hand']
    )
    pile_cards = [
        card
        for pile_name in ('hand', 'draw_pile', 'discard_pile', 'exile_pile', 'equipment')
        for card in combat.get(pile_name, [])
    ]
    instance_ids = [card['instance_id'] for card in pile_cards]
    assert len(instance_ids) == len(set(instance_ids))


def test_dandelion_seed_can_be_planted_at_a_rest_site():
    seed = 'plant-dandelion'
    state = _journey_state(seed)
    seed_card = _new_card(state, 'dandelion_seed')
    state['player']['deck'].append(seed_card)
    state['phase'] = 'room'
    state['room'] = {
        'type': 'rest',
        'options': ['plant_dandelion'],
    }

    state, events = apply_story_action(
        state,
        'resolve_room',
        {'option': 'plant_dandelion'},
        seed,
    )

    assert all(
        card['instance_id'] != seed_card['instance_id']
        for card in state['player']['deck']
    )
    assert 'dandelion_blessing' in state['player']['relics']
    assert any(
        event.get('type') == 'card_removed'
        and event.get('source') == 'plant_dandelion'
        for event in events
    )
    node = next(
        node
        for floor in state['map']['floors']
        for node in floor['nodes']
        if node['status'] == 'available'
    )
    state, _ = apply_story_action(
        state,
        'enter_node',
        {'node_id': node['id']},
        seed,
    )
    assert state['combat']['shield'] == 7


def test_yin_yang_shuffles_the_other_hand_and_draws_one_extra_card():
    seed = 'yin-yang'
    state, _ = _begin_combat(seed)
    combat = state['combat']
    combat['hand'] = []
    combat['draw_pile'] = []
    combat['discard_pile'] = []
    yin_yang = _inject_hand_card(state, 'yin_yang')
    others = [
        _inject_hand_card(state, 'basic'),
        _inject_hand_card(state, 'rose'),
    ]
    for card_id in ('bone', 'rock', 'triangle'):
        combat['draw_pile'].append(_new_card(state, card_id))

    state, events = apply_story_action(
        state,
        'play_card',
        {'card_instance_id': yin_yang['instance_id']},
        seed,
    )

    assert len(state['combat']['hand']) == 3
    assert yin_yang in state['combat']['exile_pile']
    assert any(event.get('type') == 'hand_shuffled' for event in events)
    assert all(
        card not in state['combat']['discard_pile']
        for card in others
    )


def test_elemental_force_upgrade_asks_for_a_repeat_choice_and_applies_it():
    seed = 'elemental-force-repeat'
    state, _ = _begin_combat(seed)
    combat = state['combat']
    combat['opening_redraw_pending'] = False
    combat['elixir'] = 3
    combat['magic'] = 3
    combat['draw_pile'] = [_new_card(state, 'basic') for _ in range(3)]
    elemental = _inject_hand_card(state, 'elemental_force', upgraded=True)

    state, _ = apply_story_action(
        state,
        'play_card',
        {'card_instance_id': elemental['instance_id']},
        seed,
    )
    pending = state['combat'].get('pending_card_choice') or {}
    assert pending.get('kind') == 'elemental_repeat_choice'

    power_before = int(state['combat'].get('power') or 0)
    state, _ = apply_story_action(
        state,
        'resolve_card_choice',
        {'selected_card_ids': ['power']},
        f'{seed}-choose',
    )
    assert state['combat'].get('pending_card_choice') is None
    assert int(state['combat'].get('power') or 0) == power_before + 1


def test_occultist_life_choice_loses_thirty_percent_max_health():
    seed = 'occultist-life'
    state = _journey_state(seed)
    state['phase'] = 'room'
    state['room'] = {
        'type': 'event',
        'event_id': 'occultist',
        'options': ['occult_life'],
    }
    state['player']['max_health'] = 100
    state['player']['health'] = 100

    state, _ = apply_story_action(
        state,
        'resolve_room',
        {'option': 'occult_life'},
        seed,
    )

    assert state['player']['max_health'] == 70
    assert state['player']['health'] == 70
    assert 'world_tree_leaf' in state['player']['relics']


def test_magic_is_preserved_through_extra_and_skipped_story_turns():
    state, _ = _begin_combat('turn-resources')
    state['player']['health'] = 999
    state['player']['max_health'] = 999
    state['combat']['elixir'] = 7
    state['combat']['magic'] = 14
    splitter = _new_card(state, 'soul_splitter')
    splitter['turns_equipped'] = 1
    state['combat']['equipment'] = [splitter]

    state, events = apply_story_action(state, 'end_turn', {}, 'turn-resources')

    assert state['phase'] == 'combat'
    assert state['combat']['turn_kind'] == 'extra'
    assert state['combat']['elixir'] == state['player']['max_elixir'] == 3
    assert state['combat']['magic'] == 14
    assert any(
        event.get('type') == 'elixir'
        and event.get('amount') == 3
        and event.get('before') == 0
        and event.get('after') == 3
        for event in events
    )

    # End the equipment-granted extra turn, then make the following normal
    # player turn auto-skip through Stun.  Neither boundary may rewrite M.
    state, _ = apply_story_action(state, 'end_turn', {}, 'turn-resources-extra')
    state['combat']['stun'] = 1
    state, skipped_events = apply_story_action(
        state,
        'end_turn',
        {},
        'turn-resources-stunned',
    )

    assert state['phase'] == 'combat'
    assert state['combat']['turn'] == 'player'
    assert state['combat']['magic'] == 14
    assert any(event.get('type') == 'player_skipped' for event in skipped_events)


def test_nuke_spends_all_elixir_and_hits_once_per_point():
    state, _ = _begin_combat('nuke')
    state['combat']['elixir'] = 3
    card = _inject_hand_card(state, 'nuke')
    target = state['combat']['enemies'][0]
    before = target['health']
    state, events = apply_story_action(
        state,
        'play_card',
        {'card_instance_id': card['instance_id'], 'target_id': target['id']},
        'nuke',
    )
    assert state['combat']['elixir'] == 0
    damage = [event for event in events if event['type'] == 'enemy_damage']
    assert len(damage) == 3
    assert [event['hit_index'] for event in damage] == [1, 2, 3]
    assert all(event['hit_count'] == 3 for event in damage)
    assert before - state['combat']['enemies'][0]['health'] == 27


def test_nuke_at_zero_elixir_deals_no_damage():
    state, _ = _begin_combat('nuke-zero')
    state['combat']['elixir'] = 0
    card = _inject_hand_card(state, 'nuke')
    target = state['combat']['enemies'][0]
    before = target['health']

    state, events = apply_story_action(
        state,
        'play_card',
        {'card_instance_id': card['instance_id'], 'target_id': target['id']},
        'nuke-zero',
    )

    assert state['combat']['elixir'] == 0
    assert state['combat']['enemies'][0]['health'] == before
    assert not any(event['type'] == 'enemy_damage' for event in events)
    assert any(event['type'] == 'card_played' for event in events)


def test_nuke_damage_and_prediction_receive_fusion_multiplier():
    state, _ = _begin_combat('nuke-fusion')
    state['combat']['elixir'] = 2
    state['combat']['next_attack_multiplier'] = 2
    card = _inject_hand_card(state, 'nuke')
    target = state['combat']['enemies'][0]
    target['shield'] = 0
    before = target['health']
    _refresh_combat_projections(state)

    prediction = state['combat']['damage_predictions'][card['instance_id']]
    assert prediction['by_target'][target['id']]['hits'] == [18, 18]
    assert prediction['by_target'][target['id']]['total'] == 36

    state, events = apply_story_action(
        state,
        'play_card',
        {'card_instance_id': card['instance_id'], 'target_id': target['id']},
        'nuke-fusion',
    )

    damage = [event for event in events if event['type'] == 'enemy_damage']
    assert [event['amount'] for event in damage] == [18, 18]
    assert before - state['combat']['enemies'][0]['health'] == 36
    assert state['combat']['next_attack_multiplier'] == 1


def test_blind_hides_damage_predictions_from_state():
    state, _ = _begin_combat('blind-prediction')
    state['combat']['elixir'] = 3
    card = _inject_hand_card(state, 'nuke')
    state['combat']['enemies'][0]['shield'] = 0
    _refresh_combat_projections(state)
    assert card['instance_id'] in state['combat']['damage_predictions']

    state['combat']['blind_active'] = True
    _refresh_combat_projections(state)
    assert state['combat']['damage_predictions'] == {}


def test_multihit_stops_at_lethal_hit_without_dead_target_reactions():
    seed = 'story-multihit-lethal-stop'
    state, _ = _begin_combat(seed)
    state['combat']['opening_redraw_pending'] = False
    state['combat']['elixir'] = 3
    state['combat']['shield'] = 0
    state['player']['health'] = state['player']['max_health'] = 100
    target = state['combat']['enemies'][0]
    target.update({
        'health': 10,
        'max_health': 10,
        'shield': 0,
        'reflection': 2,
        'evade': 0,
        'hidden': 0,
        'evil_eye': 0,
        'vulnerable': 0,
    })
    card = _inject_hand_card(state, 'nuke')

    state, events = apply_story_action(
        state,
        'play_card',
        {'card_instance_id': card['instance_id'], 'target_id': target['id']},
        seed,
    )

    damage = [
        event for event in events
        if event.get('type') == 'enemy_damage'
        and event.get('enemy_id') == target['id']
    ]
    reflected = [
        event for event in events
        if event.get('type') == 'player_damage'
        and event.get('source') == 'reflection'
    ]
    defeat = next(
        event for event in events
        if event.get('type') == 'enemy_defeated'
        and event.get('enemy_id') == target['id']
    )

    assert [event['hit_index'] for event in damage] == [1, 2]
    assert len(reflected) == 1
    assert damage[-1]['lethal'] is True
    assert damage[-1]['presentation'] == {'motion': 'none', 'float': 'none'}
    assert damage[-1]['sequence'] < defeat['sequence']
    assert defeat['presentation']['motion'] == 'defeat'


def test_enemy_dodge_consumes_one_stack_per_multihit_segment():
    state, _ = _begin_combat('story-enemy-dodge-multihit')
    enemy = state['combat']['enemies'][0]
    enemy.update({
        'health': 100,
        'max_health': 100,
        'shield': 0,
        'evade': 1,
        'hidden': 0,
        'evil_eye': 0,
        'vulnerable': 0,
    })
    events = []

    dealt = _enemy_physical_damage(
        state,
        enemy,
        5,
        3,
        events,
        'dodge-test',
        values={'tags': ()},
    )

    damage = [event for event in events if event.get('type') == 'enemy_damage']
    assert dealt == 10
    assert enemy['health'] == 90
    assert enemy['evade'] == 0
    assert [event['amount'] for event in damage] == [0, 5, 5]
    assert [event['hit_index'] for event in damage] == [1, 2, 3]


def test_multiple_enemy_dodge_stacks_each_prevent_one_multihit_segment():
    state, _ = _begin_combat('story-enemy-dodge-stacks')
    enemy = state['combat']['enemies'][0]
    enemy.update({
        'health': 100,
        'max_health': 100,
        'shield': 0,
        'evade': 2,
        'hidden': 0,
        'evil_eye': 0,
        'vulnerable': 0,
    })
    events = []

    dealt = _enemy_physical_damage(
        state,
        enemy,
        5,
        3,
        events,
        'dodge-stack-test',
        values={'tags': ()},
    )

    damage = [event for event in events if event.get('type') == 'enemy_damage']
    assert dealt == 5
    assert enemy['health'] == 95
    assert enemy['evade'] == 0
    assert [event['amount'] for event in damage] == [0, 0, 5]


def test_precision_consumes_one_enemy_dodge_stack_and_halves_only_that_hit():
    state, _ = _begin_combat('story-enemy-precision-dodge')
    enemy = state['combat']['enemies'][0]
    enemy.update({
        'health': 100,
        'max_health': 100,
        'shield': 0,
        'evade': 1,
        'hidden': 0,
        'evil_eye': 0,
        'vulnerable': 0,
    })
    events = []

    dealt = _enemy_physical_damage(
        state,
        enemy,
        5,
        2,
        events,
        'precision-dodge-test',
        values={'tags': ('precise',)},
    )

    damage = [event for event in events if event.get('type') == 'enemy_damage']
    assert dealt == 8
    assert enemy['health'] == 92
    assert enemy['evade'] == 0
    assert [event['amount'] for event in damage] == [3, 5]


def test_story_damage_prediction_consumes_dodge_per_hit():
    state, _ = _begin_combat('story-dodge-prediction')
    card = _inject_hand_card(state, 'lightning')
    enemy = state['combat']['enemies'][0]
    enemy.update({
        'health': 100,
        'max_health': 100,
        'shield': 0,
        'evade': 1,
        'hidden': 0,
        'evil_eye': 0,
        'vulnerable': 0,
    })

    _refresh_combat_projections(state)

    prediction = state['combat']['damage_predictions'][card['instance_id']]
    assert prediction['by_target'][enemy['id']]['hits'] == [0, 3]
    assert prediction['by_target'][enemy['id']]['total'] == 3


def test_player_damage_applies_power_before_multiplier_and_vulnerable_last():
    seed = 'story-player-damage-order'
    state, _ = _begin_combat(seed)
    state['combat']['power'] = 3
    state['combat']['next_attack_multiplier'] = 2
    card = _inject_hand_card(state, 'basic')
    target = state['combat']['enemies'][0]
    target['health'] = target['max_health'] = 999
    target['shield'] = 0
    target['vulnerable'] = 1
    _refresh_combat_projections(state)

    prediction = state['combat']['damage_predictions'][card['instance_id']]
    assert prediction['by_target'][target['id']]['hits'] == [27]

    state, events = apply_story_action(
        state,
        'play_card',
        {'card_instance_id': card['instance_id'], 'target_id': target['id']},
        seed,
    )
    damage = [event for event in events if event['type'] == 'enemy_damage']
    assert [event['amount'] for event in damage] == [27]


def test_player_power_boosts_every_hit_of_a_multi_hit_attack():
    """设计 2026-10-13：力量增强全部攻击段（此前 2026-10-07 口径只加首段）。"""
    seed = 'story-power-every-hit'
    state, _ = _begin_combat(seed)
    state['combat']['power'] = 3
    card = _inject_hand_card(state, 'sand')  # 2D×4（沙）
    target = state['combat']['enemies'][0]
    target['health'] = target['max_health'] = 999
    target['shield'] = 0
    _refresh_combat_projections(state)

    prediction = state['combat']['damage_predictions'][card['instance_id']]
    hits = prediction['by_target'][target['id']]['hits']
    assert hits == [2 + 3, 2 + 3, 2 + 3, 2 + 3]  # 每一段都吃满力量

    state, events = apply_story_action(
        state,
        'play_card',
        {'card_instance_id': card['instance_id'], 'target_id': target['id']},
        seed,
    )
    damage = [event['amount'] for event in events if event['type'] == 'enemy_damage']
    assert damage == [5, 5, 5, 5]


def test_acid_actively_discarding_azalea_runs_azalea_effect():
    seed = 'story-acid-azalea'
    state, _ = _begin_combat(seed)
    acid = _new_card(state, 'acid')
    azalea = _new_card(state, 'azalea')
    state['combat']['hand'] = [acid, azalea]
    target = state['combat']['enemies'][0]
    target['health'] = target['max_health'] = 999
    state['combat']['shield'] = 0

    state, events = apply_story_action(
        state,
        'play_card',
        {'card_instance_id': acid['instance_id'], 'target_id': target['id']},
        seed,
    )

    assert state['combat']['shield'] == 4
    assert any(
        card['instance_id'] == azalea['instance_id']
        for card in state['combat']['discard_pile']
    )
    assert any(
        event.get('type') == 'card_discarded'
        and event.get('card_instance_id') == azalea['instance_id']
        and event.get('reason') == 'active'
        for event in events
    )


def test_cutter_damage_and_prediction_receive_fusion_multiplier():
    state, _ = _begin_combat('cutter-fusion')
    state['combat']['shield'] = 12
    state['combat']['next_attack_multiplier'] = 2
    card = _inject_hand_card(state, 'cutter')
    target = state['combat']['enemies'][0]
    target['health'] = 200
    target['max_health'] = 200
    target['shield'] = 0
    _refresh_combat_projections(state)

    prediction = state['combat']['damage_predictions'][card['instance_id']]
    assert prediction['by_target'][target['id']]['hits'] == [24]
    assert prediction['by_target'][target['id']]['total'] == 24

    state, events = apply_story_action(
        state,
        'play_card',
        {'card_instance_id': card['instance_id'], 'target_id': target['id']},
        'cutter-fusion',
    )

    damage = [event for event in events if event['type'] == 'enemy_damage']
    assert [event['amount'] for event in damage] == [24]
    assert state['combat']['enemies'][0]['health'] == 176
    assert state['combat']['next_attack_multiplier'] == 1


def test_status_count_attack_uses_shared_fusion_calculation():
    state, _ = _begin_combat('antler-fusion')
    state['combat']['next_attack_multiplier'] = 2
    card = _inject_hand_card(state, 'antler')
    target = state['combat']['enemies'][0]
    target['health'] = 200
    target['max_health'] = 200
    target['shield'] = 0
    for status in (
        'power',
        'temporary_power',
        'endurance',
        'weak',
        'vulnerable',
        'fragile',
        'evade',
        'poison',
        'stun',
        'reflection',
        'wither',
        'broken',
        'rockfall',
    ):
        target[status] = 0
    target['poison'] = 1
    _refresh_combat_projections(state)

    prediction = state['combat']['damage_predictions'][card['instance_id']]
    assert prediction['by_target'][target['id']]['hits'] == [10]

    state, events = apply_story_action(
        state,
        'play_card',
        {'card_instance_id': card['instance_id'], 'target_id': target['id']},
        'antler-fusion',
    )

    damage = [event for event in events if event['type'] == 'enemy_damage']
    assert [event['amount'] for event in damage] == [10]
    assert state['combat']['enemies'][0]['health'] == 190


def test_enemy_applied_broken_survives_until_the_player_uses_it():
    state, _ = _begin_combat('broken-duration')
    enemy = state['combat']['enemies'][0]
    enemy.update({
        'def_id': 'bee',
        'name': {'zh': '蜜蜂', 'en': 'Bee'},
        'health': 39,
        'max_health': 39,
        'move_index': 0,
    })
    state['combat']['enemies'] = [enemy]
    state, _ = apply_story_action(state, 'end_turn', {}, 'broken-duration')
    assert state['combat']['broken'] == 2
    state['combat']['shield'] = 2
    health = state['player']['health']
    card = _inject_hand_card(state, 'basic')
    state, events = apply_story_action(
        state,
        'play_card',
        {'card_instance_id': card['instance_id'], 'target_id': enemy['id']},
        'broken-duration',
    )
    assert state['player']['health'] == health
    assert state['combat']['shield'] == 0
    broken_damage = next(
        event
        for event in events
        if event.get('type') == 'player_damage' and event.get('source') == 'broken'
    )
    target_damage_index = next(
        index
        for index, event in enumerate(events)
        if event.get('type') == 'enemy_damage'
    )
    broken_damage_index = events.index(broken_damage)
    assert target_damage_index < broken_damage_index
    assert broken_damage['amount'] == 0
    assert broken_damage['history'] == [{
        'before': health,
        'after': health,
        'blocked': 2,
    }]
    assert broken_damage['presentation_patch']['combat']['effects']['shield'] == 0
    assert broken_damage['presentation_patch'].get('player', {}).get(
        'health', health
    ) == health


def test_player_shield_also_blocks_poison_damage():
    state, _ = _begin_combat('poison-shield')
    combat = state['combat']
    combat['shield'] = 3
    combat['poison'] = 5
    for enemy in combat['enemies']:
        enemy['stun'] = 1
    health = state['player']['health']

    state, events = apply_story_action(
        state,
        'end_turn',
        {},
        'poison-shield',
    )

    assert state['player']['health'] == health - 2
    assert state['combat']['poison'] == 2
    poison_damage = next(
        event
        for event in events
        if event.get('type') == 'player_damage' and event.get('source') == 'poison'
    )
    assert poison_damage['amount'] == 2
    assert poison_damage['history'] == [{
        'before': health,
        'after': health - 2,
        'blocked': 3,
    }]
    assert poison_damage['presentation_patch']['combat']['effects']['shield'] == 0
    assert any(
        event.get('presentation_patch', {}).get('combat', {}).get('effects', {}).get('poison') == 2
        for event in events
    )


def test_broken_damage_defeats_player_even_when_the_card_kills_last_enemy():
    state, _ = _begin_combat('broken-double-defeat')
    enemy = state['combat']['enemies'][0]
    enemy['health'] = 1
    enemy['shield'] = 0
    enemy['reflection'] = 0
    state['combat']['enemies'] = [enemy]
    state['combat']['broken'] = 3
    state['combat']['shield'] = 0
    state['player']['health'] = 2
    card = _inject_hand_card(state, 'basic')

    state, events = apply_story_action(
        state,
        'play_card',
        {'card_instance_id': card['instance_id'], 'target_id': enemy['id']},
        'broken-double-defeat',
    )

    assert state['player']['health'] == 0
    assert state['phase'] == 'game_over'
    assert 'recovery_checkpoint' not in state
    assert any(event.get('type') == 'game_over' for event in events)
    assert not any(event.get('type') == 'combat_victory' for event in events)
    terminal_state = copy.deepcopy(state)
    with pytest.raises(StoryActionError) as error:
        apply_story_action(state, 'end_turn', {}, 'broken-double-defeat')
    assert error.value.code == 'END_TURN_NOT_ALLOWED'
    assert state == terminal_state


def test_rockfall_grows_and_triggers_before_the_rock_action():
    state, _ = _begin_combat('rockfall')
    enemy = state['combat']['enemies'][0]
    enemy.update({
        'def_id': 'garden_rock',
        'name': {'zh': '岩石', 'en': 'Rock'},
        'health': 52,
        'max_health': 52,
        'move_index': 0,
        'rockfall': 0,
    })
    state['combat']['enemies'] = [enemy]
    state, _ = apply_story_action(state, 'end_turn', {}, 'rockfall')
    assert state['combat']['enemies'][0]['rockfall'] == 3
    health = state['player']['health']
    state, events = apply_story_action(state, 'end_turn', {}, 'rockfall')
    assert state['player']['health'] == health - 3
    assert any(event.get('source') == '落石' for event in events)
    assert state['combat']['enemies'][0]['move_index'] == 1


def test_hive_death_summons_a_withering_wasp_instead_of_ending_combat():
    state, _ = _begin_combat('hive-death')
    enemy = state['combat']['enemies'][0]
    enemy.update({
        'def_id': 'hive',
        'name': {'zh': '蜂巢', 'en': 'Hive'},
        'health': 1,
        'max_health': 172,
        'move_index': 0,
    })
    state['combat']['enemies'] = [enemy]
    card = _inject_hand_card(state, 'basic')
    state, events = apply_story_action(
        state,
        'play_card',
        {'card_instance_id': card['instance_id'], 'target_id': enemy['id']},
        'hive-death',
    )
    wasps = [
        item for item in state['combat']['enemies']
        if item['def_id'] == 'wasp' and item['health'] > 0
    ]
    assert state['phase'] == 'combat'
    assert len(wasps) == 1
    assert wasps[0]['move_index'] == 1
    assert wasps[0]['wither'] == 4
    assert any(event['type'] == 'enemy_death_trigger' for event in events)
    defeat = next(event for event in events if event['type'] == 'enemy_defeated')
    summon = next(event for event in events if event['type'] == 'enemy_summoned')
    assert defeat['enemy_id'] == enemy['id']
    assert defeat['presentation']['motion'] == 'defeat'
    assert summon['actor_id'] == enemy['id']
    assert summon['target_ids'] == [wasps[0]['id']]
    assert summon['enemy']['id'] == wasps[0]['id']
    assert summon['enemy']['health'] == wasps[0]['max_health']
    assert summon['presentation']['motion'] == 'summon'
    assert defeat['sequence'] < summon['sequence']


def test_enemy_defeat_events_are_emitted_once_and_parallelized():
    seed = 'enemy-defeat-contract'
    state, _ = _begin_combat(seed)
    state['combat']['opening_redraw_pending'] = False
    first = state['combat']['enemies'][0]
    first['health'] = 1
    first['shield'] = 0
    second = copy.deepcopy(first)
    second['id'] = 'enemy-defeat-2'
    state['combat']['enemies'] = [first, second]
    card = _inject_hand_card(state, 'lightning')

    state, events = apply_story_action(
        state,
        'play_card',
        {'card_instance_id': card['instance_id']},
        seed,
    )

    defeats = [
        event for event in events
        if event.get('type') == 'enemy_defeated'
    ]
    assert state['phase'] == 'reward'
    assert [event['enemy_id'] for event in defeats] == [first['id'], second['id']]
    assert len({event['enemy_id'] for event in defeats}) == 2
    assert len({event['parallel_group'] for event in defeats}) == 1
    assert defeats[0]['parallel_group'] is not None
    assert all(event['actor_id'] == 'player' for event in defeats)
    assert all(event['source_card_instance_id'] == card['instance_id'] for event in defeats)
    assert all(event['source_definition_id'] == card['def_id'] for event in defeats)
    assert all(event['after'] == 0 for event in defeats)
    assert all(event['presentation']['motion'] == 'defeat' for event in defeats)


def test_cooldown_relic_blocks_actions_until_opening_redraw_is_resolved():
    seed = 'cooldown'
    state = _journey_state(seed)
    state['player']['relics'].append('cooldown')
    state, _ = apply_story_action(state, 'choose_blessing', {'blessing_id': 'max_health'}, seed)
    node = next(
        node
        for floor in state['map']['floors']
        for node in floor['nodes']
        if node['status'] == 'available'
    )
    state, _ = apply_story_action(state, 'enter_node', {'node_id': node['id']}, seed)
    assert state['combat']['opening_redraw_pending'] is True
    card = state['combat']['hand'][0]
    target = state['combat']['enemies'][0]
    with pytest.raises(StoryActionError) as error:
        apply_story_action(
            state,
            'play_card',
            {'card_instance_id': card['instance_id'], 'target_id': target['id']},
            seed,
        )
    assert error.value.code == 'CARD_NOT_PLAYABLE'
    selected = [item['instance_id'] for item in state['combat']['hand'][:2]]
    state, events = apply_story_action(
        state,
        'opening_redraw',
        {'selected_card_ids': selected},
        seed,
    )
    assert state['combat']['opening_redraw_pending'] is False
    assert any(event['type'] == 'opening_redraw_resolved' for event in events)


def test_opening_lightning_emits_parallel_damage_for_combat_entrance():
    seed = 'opening-lightning-animation'
    state = _journey_state(seed)
    state['player']['relics'].append('opening_lightning')
    state, _ = apply_story_action(state, 'choose_blessing', {'blessing_id': 'max_health'}, seed)
    node = next(
        node
        for floor in state['map']['floors']
        for node in floor['nodes']
        if node['status'] == 'available'
    )
    state, events = apply_story_action(
        state,
        'enter_node',
        {'node_id': node['id']},
        seed,
    )
    damage_events = [
        event
        for event in events
        if event.get('type') == 'enemy_damage'
        and event.get('source') == 'opening_lightning'
    ]
    assert damage_events
    assert len(damage_events) == len(state['combat']['enemies'])
    assert all(event.get('amount') == 9 for event in damage_events)
    assert all(event.get('parallel_group') == 'opening_lightning' for event in damage_events)


def test_opening_talents_resolve_after_enemy_entrances_and_lightning_hits_shield():
    seed = 'opening-effects-after-enemy-entrance'
    state = _journey_state(seed)
    state['player']['relics'].append('opening_lightning')
    events = []

    _start_combat(
        state,
        {'type': 'elite'},
        seed,
        events,
        encounter_override=[
            {'def_id': 'mechanical_flower'},
            {'def_id': 'leafbug'},
        ],
    )

    leafbug = next(enemy for enemy in state['combat']['enemies'] if enemy['def_id'] == 'leafbug')
    lightning = next(
        event for event in events
        if event.get('type') == 'enemy_damage'
        and event.get('source') == 'opening_lightning'
        and event.get('enemy_id') == leafbug['id']
    )
    entrance_index = next(
        index for index, event in enumerate(events)
        if event.get('type') == 'mechanical_track_initialized'
    )
    lightning_index = events.index(lightning)

    assert entrance_index < lightning_index
    assert leafbug['health'] == leafbug['max_health'] - 4
    assert leafbug['shield'] == 0
    assert lightning['amount'] == 4
    assert lightning['history'][0]['blocked'] == 5


def test_occultist_event_adds_the_defined_cards_and_completes():
    seed = 'occultist-event'
    state = _journey_state(seed)
    state, _ = apply_story_action(state, 'choose_blessing', {'blessing_id': 'max_health'}, seed)
    state['phase'] = 'room'
    state['room'] = {
        'type': 'event',
        'event_id': 'occultist',
        'options': ['occult_power'],
    }
    state, events = apply_story_action(
        state,
        'resolve_room',
        {'option': 'occult_power'},
        seed,
    )
    gained = [event.get('card_id') for event in events if event['type'] == 'card_gained']
    assert gained.count('mark') == 1
    assert gained.count('startled') == 1
    assert state['phase'] == 'map'


def test_midas_coin_can_be_touched_repeatedly_with_increasing_max_health_loss():
    seed = 'midas-repeat'
    state = _journey_state(seed)
    state, _ = apply_story_action(state, 'choose_blessing', {'blessing_id': 'max_health'}, seed)
    state['phase'] = 'room'
    state['room'] = _new_event_room('midas_coin')
    starting_max = int(state['player']['max_health'])
    starting_gold = int(state['player']['gold'])

    state, _ = apply_story_action(
        state,
        'resolve_room',
        {'option': 'touch'},
        seed,
    )
    assert state['phase'] == 'room'
    assert state['player']['max_health'] == starting_max - 1
    assert state['player']['gold'] == starting_gold + 60

    state, _ = apply_story_action(
        state,
        'resolve_room',
        {'option': 'touch'},
        seed,
    )
    assert state['phase'] == 'room'
    assert state['player']['max_health'] == starting_max - 6
    assert state['player']['gold'] == starting_gold + 120


def test_midas_coin_only_appears_when_current_health_is_above_six():
    from gtn.rules.story_engine import _new_event_eligible

    state = _journey_state('midas-eligible')
    state['player']['health'] = 6
    state['player']['max_health'] = 20
    assert _new_event_eligible(state, 'midas_coin') is False
    state['player']['health'] = 7
    assert _new_event_eligible(state, 'midas_coin') is True


def test_midas_coin_smash_can_reduce_health_to_zero_and_end_the_run():
    state = _journey_state('midas-lethal')
    state['player']['health'] = 4
    state['player']['max_health'] = 4
    state['phase'] = 'room'
    state['room'] = _new_event_room('midas_coin')
    state, events = apply_story_action(
        state,
        'resolve_room',
        {'option': 'smash'},
        'midas-lethal-smash',
    )
    assert state['phase'] == 'game_over'
    assert state['player']['health'] <= 0
    assert any(event.get('type') == 'player_health_lost' for event in events)


def test_crusher_machine_copies_preserve_added_tags_and_modifiers():
    state = _journey_state('crusher-modifiers')
    source = next(
        card for card in state['player']['deck']
        if card.get('def_id') == 'basic'
    )
    source.setdefault('modifiers', {})['favorite'] = 0
    state['phase'] = 'room'
    state['room'] = _new_event_room('crusher_machine')
    state, _ = apply_story_action(
        state,
        'resolve_room',
        {
            'option': 'copy_card',
            'card_instance_id': source['instance_id'],
        },
        'crusher-modifiers-copy',
    )
    copies = [
        card for card in state['player']['deck']
        if card.get('def_id') == 'basic'
        and (card.get('modifiers') or {}).get('favorite') is not None
        and card['instance_id'] != source['instance_id']
    ]
    assert len(copies) == 4


def test_secret_passage_offers_rest_and_leave_choices():
    from gtn.content.story import story_events_12 as events12

    definition = events12.STORY_EVENTS_12['secret_passage']
    option_ids = {option['id'] for option in definition['options']}
    assert {'enter', 'rest', 'leave'} <= option_ids

    state = _journey_state('secret-passage-rest')
    state['phase'] = 'room'
    state['room'] = _new_event_room('secret_passage')
    health_before = int(state['player']['health'])
    state, _ = apply_story_action(
        state,
        'resolve_room',
        {'option': 'rest'},
        'secret-passage-rest',
    )
    assert int(state['player']['health']) == min(
        int(state['player']['max_health']),
        health_before + 16,
    )


def test_card_giftpack_previews_five_cards_before_charging_gold():
    state = _journey_state('giftpack')
    state['player']['gold'] = 100
    state['phase'] = 'room'
    state['room'] = _new_event_room('card_giftpack')

    state, _ = apply_story_action(
        state,
        'resolve_room',
        {'option': 'buy'},
        'giftpack-preview',
    )
    room = state['room']
    assert state['phase'] == 'room'
    assert state['player']['gold'] == 100
    assert len(room['giftpack_offers']) == 5
    assert 'buy_confirm' in {
        option.get('id') for option in room['choices']
    }

    deck_count_before = len(state['player']['deck'])
    state, _ = apply_story_action(
        state,
        'resolve_room',
        {'option': 'buy_confirm'},
        'giftpack-confirm',
    )
    assert state['phase'] == 'map'
    assert state['player']['gold'] == 50
    assert len(state['player']['deck']) == deck_count_before + 5


def test_titan_forge_merges_two_same_type_cards_into_a_generated_card():
    seed = 'titan-forge'
    state = _journey_state(seed)
    state, _ = apply_story_action(state, 'choose_blessing', {'blessing_id': 'max_health'}, seed)
    basics = [
        card for card in state['player']['deck']
        if card.get('def_id') == 'basic'
    ]
    assert len(basics) >= 2
    state['phase'] = 'room'
    state['room'] = _new_event_room('titan')

    state, _ = apply_story_action(
        state,
        'resolve_room',
        {'option': 'forge'},
        seed,
    )
    assert state['phase'] == 'room'
    operation = state['pending_deck_operations'][0]
    assert operation['kind'] == 'titan_forge'

    state, _ = apply_story_action(
        state,
        'resolve_deck_operation',
        {'selected_card_ids': [basics[0]['instance_id'], basics[1]['instance_id']]},
        seed,
    )
    assert state['phase'] == 'map'
    forged = [
        card for card in state['player']['deck']
        if card.get('generated')
    ]
    assert len(forged) == 1
    assert forged[0]['generated']['type'] == 'thorn'
    assert forged[0]['generated']['cost_e'] == 2
    assert forged[0]['generated']['rarity'] == 'unique'
    assert len(forged[0]['generated']['image_halves']) == 2
    assert forged[0]['generated']['source_card_defs'] == [
        {'def_id': 'basic', 'upgraded': False},
        {'def_id': 'basic', 'upgraded': False},
    ]
    assert '对目标造成6D' in forged[0]['generated']['description']['zh']
    assert len(forged[0]['generated']['image_halves']) == 2
    assert sum(
        1
        for card in state['player']['deck']
        if card.get('def_id') == 'basic'
    ) == len(basics) - 2


def test_titan_forge_rejects_a_pair_with_different_types():
    seed = 'titan-forge-type-mismatch'
    state = _journey_state(seed)
    state, _ = apply_story_action(
        state,
        'choose_blessing',
        {'blessing_id': 'max_health'},
        seed,
    )
    state['phase'] = 'room'
    state['room'] = _new_event_room('titan')
    state, _ = apply_story_action(
        state,
        'resolve_room',
        {'option': 'forge'},
        seed,
    )
    basics = [
        card for card in state['player']['deck']
        if card.get('def_id') == 'basic'
    ]
    roses = [
        card for card in state['player']['deck']
        if card.get('def_id') == 'rose'
    ]
    with pytest.raises(StoryActionError):
        apply_story_action(
            state,
            'resolve_deck_operation',
            {
                'selected_card_ids': [
                    basics[0]['instance_id'],
                    roses[0]['instance_id'],
                ]
            },
            f'{seed}-resolve',
        )


def test_titan_forged_attack_keeps_enemy_targeting_with_wide_strike():
    """反馈 #127：锻造牌丢失 target 后，广域打击只结算护盾、不结算伤害。"""
    seed = 'titan-forge-targeting'
    state = build_initial_story_state(seed)
    _start_combat(
        state,
        {'type': 'combat'},
        seed,
        [],
        encounter_override=[{'def_id': 'soldier_ant'}],
    )
    combat = state['combat']
    combat['hand'] = []
    combat['elixir'] = 50
    combat['magic'] = 9
    first = _new_card(state, 'dust')
    second = _new_card(state, 'mage_orange')
    state['player']['deck'].extend([first, second])

    forged = _forge_story_cards(state, first, second, [], 'titan-forge-test')
    forged.setdefault('modifiers', {})['extra_tags'] = ['wide']
    combat['hand'] = [forged]

    assert _card_values(forged).get('target') == 'enemy'
    enemy = combat['enemies'][0]
    enemy_health_before = int(enemy['health'])
    shield_before = int(combat.get('shield') or 0)

    state, events = apply_story_action(
        state,
        'play_card',
        {'card_instance_id': forged['instance_id']},
        seed,
    )

    assert int(state['combat']['enemies'][0]['health']) < enemy_health_before
    assert any(
        event.get('type') == 'shield' and int(event.get('amount') or 0) > 0
        for event in events
    )
    assert int(state['combat'].get('shield') or 0) > shield_before


def test_brutal_reuses_an_attack_after_it_kills_a_creature():
    seed = 'brutal-repeat'
    state, _ = _begin_combat(seed)
    state['player']['relics'].append('brutal')
    combat = state['combat']
    low = combat['enemies'][0]
    if len(combat['enemies']) < 2:
        combat['enemies'].append({
            **low,
            'id': 'brutal-high',
            'health': 999,
            'max_health': 999,
            'shield': 0,
            'reflection': 0,
        })
    high = combat['enemies'][1]
    high['health'] = 999
    high['max_health'] = 999
    high['shield'] = 0
    high['reflection'] = 0
    low['health'] = 1
    low['shield'] = 0
    low['reflection'] = 0
    high_health_before = int(high['health'])
    card = _inject_hand_card(state, 'basic')

    state, _ = apply_story_action(
        state,
        'play_card',
        {'card_instance_id': card['instance_id'], 'target_id': low['id']},
        seed,
    )
    result_enemies = {
        enemy['id']: enemy for enemy in state['combat']['enemies']
    }
    assert result_enemies[low['id']]['health'] <= 0
    assert result_enemies[high['id']]['health'] < high_health_before
    assert any(
        event.get('type') == 'relic_repeat'
        and event.get('source') == 'brutal'
        for event in state.get('last_events') or []
    )


def test_talent_lottery_offers_refresh_and_accepts_one_chosen_talent():
    seed = 'talent-lottery-flow'
    state = _journey_state(seed)
    state['player']['gold'] = 500
    state, _ = apply_story_action(
        state,
        'choose_blessing',
        {'blessing_id': 'max_health'},
        seed,
    )
    state['phase'] = 'room'
    state['room'] = _new_event_room('talent_lottery')

    state, _ = apply_story_action(
        state,
        'resolve_room',
        {'option': 'talent_draw'},
        seed,
    )
    assert state['phase'] == 'room'
    offered = state['room'].get('talent_offer')
    assert offered in STORY_RELICS
    assert state['player']['gold'] == 400  # 500 - 100G（表15：抽奖100G）

    state, _ = apply_story_action(
        state,
        'resolve_room',
        {'option': 'accept_talent'},
        seed,
    )
    assert state['phase'] == 'map'
    assert offered in state['player']['relics']


def test_card_machine_chooses_type_rarity_then_one_of_three_offers():
    seed = 'card-machine-flow'
    state = _journey_state(seed)
    state['player']['gold'] = 500
    state, _ = apply_story_action(
        state,
        'choose_blessing',
        {'blessing_id': 'max_health'},
        seed,
    )
    state['phase'] = 'room'
    state['room'] = _new_event_room('card_machine')

    state, _ = apply_story_action(
        state,
        'resolve_room',
        {'option': 'machine_type_thorn'},
        seed,
    )
    assert state['phase'] == 'room'
    assert state['room'].get('machine_type') == 'thorn'
    assert state['player']['gold'] == 500

    state, _ = apply_story_action(
        state,
        'resolve_room',
        {'option': 'machine_rarity_rare'},
        seed,
    )
    assert state['phase'] == 'room'
    assert state['player']['gold'] == 475
    offers = state['room'].get('machine_offers') or []
    assert len(offers) == 3

    state, _ = apply_story_action(
        state,
        'resolve_room',
        {'option': 'machine_offer_0'},
        seed,
    )
    assert state['phase'] == 'map'
    assert offers[0] in {card['def_id'] for card in state['player']['deck']}


def test_library_loses_a_chosen_book_and_removes_a_chosen_card():
    seed = 'library-book-flow'
    state = _journey_state(seed)
    state, _ = apply_story_action(
        state,
        'choose_blessing',
        {'blessing_id': 'max_health'},
        seed,
    )
    book_id = next(iter(STORY_ENCHANTMENT_BOOKS))
    _gain_enchantment_book(state, book_id, [], source='test-library')
    first_book = state['player']['enchantment_books'][0]
    card = next(
        card for card in state['player']['deck']
        if card.get('def_id') == 'basic'
    )
    state['phase'] = 'room'
    state['room'] = _new_event_room('library')

    state, _ = apply_story_action(
        state,
        'resolve_room',
        {'option': 'use_magic'},
        seed,
    )
    assert state['phase'] == 'room'
    option_ids = {
        option['id'] for option in state['room']['choices']
    }
    assert 'library_book_0' in option_ids

    state, _ = apply_story_action(
        state,
        'resolve_room',
        {'option': 'library_book_0'},
        seed,
    )
    assert state['phase'] == 'room'
    assert state['room']['choices'][0]['id'] == 'library_remove_card'

    state, _ = apply_story_action(
        state,
        'resolve_room',
        {
            'option': 'library_remove_card',
            'card_instance_id': card['instance_id'],
        },
        seed,
    )
    assert state['phase'] == 'map'
    assert first_book['instance_id'] not in {
        book['instance_id']
        for book in state['player'].get('enchantment_books') or []
    }
    assert card['instance_id'] not in {
        deck_card['instance_id'] for deck_card in state['player']['deck']
    }


def test_crusher_machine_copies_the_chosen_card_four_times():
    seed = 'crusher-copy-card'
    state = _journey_state(seed)
    state, _ = apply_story_action(
        state,
        'choose_blessing',
        {'blessing_id': 'max_health'},
        seed,
    )
    card = next(
        card for card in state['player']['deck']
        if card.get('def_id') == 'basic'
    )
    before = sum(
        1 for deck_card in state['player']['deck']
        if deck_card.get('def_id') == 'basic'
    )
    state['phase'] = 'room'
    state['room'] = _new_event_room('crusher_machine')

    state, _ = apply_story_action(
        state,
        'resolve_room',
        {
            'option': 'copy_card',
            'card_instance_id': card['instance_id'],
        },
        seed,
    )
    after = sum(
        1 for deck_card in state['player']['deck']
        if deck_card.get('def_id') == 'basic'
    )
    assert state['phase'] == 'map'
    assert after == before + 6
    assert sum(
        1 for deck_card in state['player']['deck']
        if deck_card.get('def_id') == 'rose'
    ) >= 2


def test_creature_struggle_starts_the_selected_custom_encounter():
    seed = 'creature-event'
    state = _journey_state(seed)
    state, _ = apply_story_action(state, 'choose_blessing', {'blessing_id': 'max_health'}, seed)
    state['phase'] = 'room'
    state['room'] = {
        'type': 'event',
        'event_id': 'creature_struggle',
        'options': ['fight_help_spider'],
    }
    state, _ = apply_story_action(
        state,
        'resolve_room',
        {'option': 'fight_help_spider'},
        seed,
    )
    assert state['phase'] == 'combat'
    assert state['combat']['event_resolution'] == 'fight_help_spider'
    assert [enemy['def_id'] for enemy in state['combat']['enemies']] == ['spider_yoba']
    assert state['combat']['enemies'][0]['health'] == 51


def test_yoba_spider_identifiers_and_asset_use_the_correct_spelling():
    obsolete_id = 'spider_' + 'yu' + 'ba'
    assert obsolete_id not in STORY_ENEMIES
    assert obsolete_id not in STORY_ENEMY_IMAGE_URLS
    assert STORY_ENEMIES['spider_yoba']['name']['en'] == 'Yoba Spider'
    image_url = STORY_ENEMY_IMAGE_URLS['spider_yoba']
    assert image_url.endswith('/spider-yoba.svg')
    assert (Path(__file__).resolve().parents[1] / image_url.lstrip('/')).is_file()


def test_light_only_sprouts_one_exile_copy_from_a_non_exile_card():
    seed = 'light-sprout'
    state, _ = _begin_combat(seed)
    combat = state['combat']
    combat['hand'] = []
    combat['draw_pile'] = []
    combat['discard_pile'] = []
    combat['elixir'] = 10
    enemy = combat['enemies'][0]
    enemy['health'] = 999
    enemy['max_health'] = 999

    light = _inject_hand_card(state, 'light')
    state, _ = apply_story_action(
        state,
        'play_card',
        {'card_instance_id': light['instance_id'], 'target_id': enemy['id']},
        seed,
    )
    generated = state['combat']['draw_pile']
    assert len(generated) == 1
    assert generated[0]['def_id'] == 'light'
    assert generated[0]['modifiers']['force_exile'] is True

    state['combat']['hand'].append(state['combat']['draw_pile'].pop())
    copied_light = state['combat']['hand'][0]
    state, _ = apply_story_action(
        state,
        'play_card',
        {'card_instance_id': copied_light['instance_id'], 'target_id': enemy['id']},
        seed,
    )
    assert state['combat']['draw_pile'] == []
    assert [card['def_id'] for card in state['combat']['exile_pile']] == ['light']


def test_refresh_checkpoint_restores_the_initial_combat_state():
    seed = 'combat-checkpoint'
    state, _ = _begin_combat(seed)
    checkpoint = state.get('recovery_checkpoint')
    assert checkpoint
    assert checkpoint['kind'] == 'combat_entry'
    expected_combat = copy.deepcopy(checkpoint['state']['combat'])

    state['combat']['round'] = 99
    state['combat']['elixir'] = 0
    state['player']['health'] = 1

    state, events = apply_story_action(state, 'resume_node', {}, seed)

    assert state['combat'] == expected_combat
    assert state['recovery_checkpoint']['kind'] == 'combat_entry'
    assert any(event.get('type') == 'checkpoint_restored' for event in events)


def test_exile_pile_survives_turn_boundary_and_refresh_recovery():
    seed = 'persistent-exile-checkpoint'
    state, _ = _begin_combat(seed)
    combat = state['combat']
    combat['opening_redraw_pending'] = False
    target = combat['enemies'][0]
    mark = _inject_hand_card(state, 'mark')

    state, _ = apply_story_action(
        state,
        'play_card',
        {'card_instance_id': mark['instance_id'], 'target_id': target['id']},
        seed,
    )
    assert [card['instance_id'] for card in state['combat']['exile_pile']] == [
        mark['instance_id'],
    ]
    assert state['recovery_checkpoint']['kind'] == 'combat_progress'

    state, _ = apply_story_action(state, 'end_turn', {}, seed)
    assert state['combat']['round'] == 2
    assert [card['instance_id'] for card in state['combat']['exile_pile']] == [
        mark['instance_id'],
    ]
    assert state['recovery_checkpoint']['kind'] == 'combat_progress'

    state['combat']['exile_pile'] = []
    state, _ = apply_story_action(state, 'resume_node', {}, seed)
    assert state['combat']['round'] == 2
    assert [card['instance_id'] for card in state['combat']['exile_pile']] == [
        mark['instance_id'],
    ]


def test_event_progress_checkpoint_restores_the_latest_stable_stage():
    seed = 'event-progress-checkpoint'
    state = _journey_state(seed)
    state, _ = apply_story_action(
        state,
        'choose_blessing',
        {'blessing_id': 'max_health'},
        seed,
    )
    lottery_choice = {
        'id': 'lottery_draw',
        'label': {'zh': '抽奖', 'en': 'Draw'},
        'description': {'zh': '花费50G。', 'en': 'Pay 50 G.'},
    }
    state['phase'] = 'room'
    state['player']['gold'] = 200
    state['room'] = {
        'type': 'event',
        'event_id': 'mystery_lottery',
        'attempts': 0,
        'stage_id': 'intro',
        'history': [],
        'choices': [lottery_choice],
        'options': [lottery_choice],
    }

    state, _ = apply_story_action(
        state,
        'resolve_room',
        {'option': 'lottery_draw'},
        seed,
    )
    expected_gold = state['player']['gold']
    expected_health = state['player']['health']
    assert state['room']['attempts'] == 1
    assert state['room']['stage_id'] == 'attempt_1'
    assert len(state['room']['history']) == 1
    assert state['recovery_checkpoint']['kind'] == 'room_progress'

    state['room']['attempts'] = 99
    state['player']['gold'] = 999
    state['player']['health'] = 1
    state, _ = apply_story_action(state, 'resume_node', {}, seed)

    assert state['room']['attempts'] == 1
    assert state['room']['stage_id'] == 'attempt_1'
    assert state['player']['gold'] == expected_gold
    assert state['player']['health'] == expected_health


def test_shop_progress_checkpoint_does_not_restore_a_removed_card():
    seed = 'shop-progress-checkpoint'
    state = _journey_state(seed)
    state, _ = apply_story_action(
        state,
        'choose_blessing',
        {'blessing_id': 'max_health'},
        seed,
    )
    removed = state['player']['deck'][0]
    state['phase'] = 'room'
    state['player']['gold'] = 100
    state['room'] = {
        'type': 'shop',
        'options': ['remove_card', 'leave'],
        'cards': [],
        'relics': [],
        'remove_price': 25,
        'upgrade_price': 25,
    }

    state, _ = apply_story_action(
        state,
        'resolve_room',
        {
            'option': 'remove_card',
            'card_instance_id': removed['instance_id'],
        },
        seed,
    )
    assert all(
        card['instance_id'] != removed['instance_id']
        for card in state['player']['deck']
    )
    assert state['player']['gold'] == 75
    assert state['recovery_checkpoint']['kind'] == 'room_progress'

    state['player']['deck'].append(copy.deepcopy(removed))
    state['player']['gold'] = 999
    state, _ = apply_story_action(state, 'resume_node', {}, seed)

    assert all(
        card['instance_id'] != removed['instance_id']
        for card in state['player']['deck']
    )
    assert state['player']['gold'] == 75


def test_legacy_reward_state_does_not_grant_its_gold_twice():
    seed = 'legacy-layered-reward'
    state = _journey_state(seed)
    state, _ = apply_story_action(
        state,
        'choose_blessing',
        {'blessing_id': 'max_health'},
        seed,
    )
    state['phase'] = 'reward'
    state['player']['gold'] = 75
    state['reward'] = {
        'gold': 75,
        'cards': [],
        'relic': None,
        'room_type': 'combat',
    }

    state, _ = apply_story_action(state, 'choose_reward', {}, seed)

    assert state['player']['gold'] == 75
    assert state['phase'] == 'map'


def test_legacy_combat_without_checkpoint_remains_playable():
    seed = 'legacy-combat-without-checkpoint'
    state, _ = _begin_combat(seed)
    state.pop('recovery_checkpoint', None)
    state.pop('presentation_event_counter', None)
    state['combat']['opening_redraw_pending'] = False
    target = state['combat']['enemies'][0]
    card = _inject_hand_card(state, 'basic')

    state, events = apply_story_action(
        state,
        'play_card',
        {'card_instance_id': card['instance_id'], 'target_id': target['id']},
        seed,
    )

    assert state['phase'] in ('combat', 'reward')
    assert events
    assert all(event['event_id'].startswith('story-event-') for event in events)
    assert int(state['presentation_event_counter']) == len(events)


def test_layered_rewards_are_claimed_once_and_survive_checkpoint_restore():
    seed = 'layered-reward'
    state = build_initial_story_state(seed)
    state['phase'] = 'reward'
    state['reward'] = {
        'gold': 18,
        'cards': [{'card_id': 'basic', 'upgraded': False}],
        'relic': None,
        'room_type': 'combat',
        'claims': {'gold': False, 'card': False, 'relic': True},
        'selected_card_id': None,
        'card_skipped': False,
    }
    initial_gold = state['player']['gold']

    state, events = apply_story_action(
        state,
        'choose_reward',
        {'reward_type': 'gold'},
        seed,
    )
    assert state['phase'] == 'reward'
    assert state['player']['gold'] == initial_gold + 18
    assert state['reward']['claims']['gold'] is True
    assert state['recovery_checkpoint']['kind'] == 'reward_progress'
    assert any(
        event.get('type') == 'reward_claimed'
        and event.get('reward_type') == 'gold'
        for event in events
    )

    state['player']['gold'] += 999
    state, _ = apply_story_action(state, 'resume_node', {}, seed)
    assert state['player']['gold'] == initial_gold + 18

    with pytest.raises(StoryActionError) as exc_info:
        apply_story_action(
            state,
            'choose_reward',
            {'reward_type': 'gold'},
            seed,
        )
    assert exc_info.value.code == 'REWARD_ALREADY_CLAIMED'

    state, _ = apply_story_action(
        state,
        'choose_reward',
        {'reward_type': 'card'},
        seed,
    )
    assert state['reward']['card_skipped'] is True
    state, _ = apply_story_action(
        state,
        'choose_reward',
        {'reward_type': 'continue'},
        seed,
    )
    assert state['phase'] == 'map'
    assert 'recovery_checkpoint' not in state


@pytest.mark.parametrize('claim_option', ('claim_gold', 'claim_relic'))
def test_chest_rewards_can_be_claimed_independently_or_left_behind(claim_option):
    seed = f'optional-chest:{claim_option}'
    state = _journey_state(seed)
    state, _ = apply_story_action(
        state,
        'choose_blessing',
        {'blessing_id': 'max_health'},
        seed,
    )
    node = next(
        node
        for floor in state['map']['floors']
        for node in floor['nodes']
        if node['status'] == 'available'
    )
    node['type'] = 'chest'
    state, _ = apply_story_action(
        state,
        'enter_node',
        {'node_id': node['id']},
        seed,
    )
    state['room']['relic'] = 'ruthless'
    initial_gold = state['player']['gold']
    initial_relics = list(state['player']['relics'])
    room_gold = state['room']['gold']

    state, events = apply_story_action(
        state,
        'resolve_room',
        {'option': claim_option},
        seed,
    )

    assert state['phase'] == 'room'
    assert state['room']['claims'][claim_option.removeprefix('claim_')] is True
    if claim_option == 'claim_gold':
        assert state['player']['gold'] == initial_gold + room_gold
        assert state['player']['relics'] == initial_relics
    else:
        assert state['player']['gold'] == initial_gold
        assert len(state['player']['relics']) == len(initial_relics) + 1
    assert any(
        event.get('type') == 'chest_claimed'
        and event.get('reward_type') == claim_option.removeprefix('claim_')
        for event in events
    )

    state, events = apply_story_action(
        state,
        'resolve_room',
        {'option': 'leave'},
        seed,
    )
    assert state['phase'] == 'map'
    assert any(event.get('type') == 'room_left' for event in events)


def test_directly_leaving_a_reward_skips_every_unclaimed_part():
    seed = 'optional-combat-reward'
    state, _ = _begin_combat(seed)
    initial_gold = state['player']['gold']
    initial_deck_size = len(state['player']['deck'])
    initial_relics = list(state['player']['relics'])
    state['phase'] = 'reward'
    state['combat'] = None
    state['reward'] = {
        'gold': 40,
        'cards': [{'card_id': 'basic', 'upgraded': False}],
        'relic': 'ruthless',
        'claims': {'gold': False, 'card': False, 'relic': False},
        'room_type': 'combat',
    }

    state, events = apply_story_action(
        state,
        'choose_reward',
        {'reward_type': 'leave'},
        seed,
    )

    assert state['phase'] == 'map'
    assert state['player']['gold'] == initial_gold
    assert len(state['player']['deck']) == initial_deck_size
    assert state['player']['relics'] == initial_relics
    reward_left = next(event for event in events if event.get('type') == 'reward_left')
    assert set(reward_left['skipped']) == {'gold', 'card', 'relic'}


def test_story_events_expose_order_and_card_source_metadata():
    seed = 'presentation-contract'
    state, _ = _begin_combat(seed)
    state['combat']['opening_redraw_pending'] = False
    target = state['combat']['enemies'][0]
    target['health'] = 999
    target['max_health'] = 999
    card = _inject_hand_card(state, 'basic')

    _, events = apply_story_action(
        state,
        'play_card',
        {'card_instance_id': card['instance_id'], 'target_id': target['id']},
        seed,
    )

    assert [event['sequence'] for event in events] == list(range(1, len(events) + 1))
    assert len({event['event_id'] for event in events}) == len(events)
    assert all(isinstance(event.get('target_ids'), list) for event in events)
    assert all(event.get('kind') == event.get('type') for event in events)
    assert all('hit_index' in event and 'hit_count' in event for event in events)
    assert all('before' in event and 'after' in event for event in events)
    assert all('parallel_group' in event for event in events)
    assert all(isinstance(event.get('presentation'), dict) for event in events)
    damage = next(event for event in events if event.get('type') == 'enemy_damage')
    assert damage['source_card_instance_id'] == card['instance_id']
    assert damage['source_definition_id'] == card['def_id']
    assert damage['actor_id'] == 'player'
    assert damage['before'] == 999
    assert damage['after'] < damage['before']


def test_wide_multihit_events_parallelize_matching_hits_only():
    seed = 'presentation-parallel'
    state, _ = _begin_combat(seed)
    state['combat']['opening_redraw_pending'] = False
    first = state['combat']['enemies'][0]
    first['health'] = first['max_health'] = 999
    second = copy.deepcopy(first)
    second['id'] = 'enemy-parallel-2'
    state['combat']['enemies'] = [first, second]
    card = _inject_hand_card(state, 'lightning')

    _, events = apply_story_action(
        state,
        'play_card',
        {'card_instance_id': card['instance_id']},
        seed,
    )

    damage = [event for event in events if event.get('type') == 'enemy_damage']
    assert len(damage) == 4
    groups_by_hit = {
        hit_index: {
            event['parallel_group']
            for event in damage
            if event['hit_index'] == hit_index
        }
        for hit_index in (1, 2)
    }
    assert all(len(groups) == 1 and None not in groups for groups in groups_by_hit.values())
    assert groups_by_hit[1] != groups_by_hit[2]
    assert {
        tuple(event['target_ids'])
        for event in damage
        if event['hit_index'] == 1
    } == {(first['id'],), (second['id'],)}


def test_enemy_intent_uses_structured_entries_and_current_damage_modifiers():
    state, _ = _begin_combat('structured-intent')
    enemy = state['combat']['enemies'][0]
    definition = STORY_ENEMIES[enemy['def_id']]
    move_index = next(
        index
        for index, move in enumerate(definition['moves'])
        if any(effect.get('type') == 'damage' for effect in move['effects'])
    )
    move = definition['moves'][move_index]
    damage_effect = next(effect for effect in move['effects'] if effect.get('type') == 'damage')
    enemy['move_index'] = move_index
    enemy['power'] = 4
    state['combat']['vulnerable'] = 1

    intent = _enemy_intent(state, enemy)
    attack = next(entry for entry in intent['entries'] if entry['kind'] == 'attack')
    expected = int((int(damage_effect['amount']) + 4) * 1.5)

    assert attack['amount'] == expected
    assert attack['hits'] == int(damage_effect.get('hits') or 1)
    assert attack['target'] == 'player'
    assert attack['summary'] in intent['summary']


def test_summon_intent_names_the_enemy_that_will_be_summoned():
    state, _ = _begin_combat('summon-intent-name')
    enemy = state['combat']['enemies'][0]
    enemy['def_id'] = 'hive'
    enemy['name'] = STORY_ENEMIES['hive']['name']
    enemy['move_index'] = 0

    intent = _enemy_intent(state, enemy)
    summon = next(entry for entry in intent['entries'] if entry['kind'] == 'summon')

    assert summon['enemy_id'] == 'bee'
    assert summon['enemy_name'] == STORY_ENEMIES['bee']['name']
    assert summon['amount'] == 1
    assert '蜜蜂' in intent['summary']


def test_clear_status_intent_is_structured_instead_of_leaking_internal_effect_name():
    state, _ = _begin_combat('clear-status-intent')
    enemy = state['combat']['enemies'][0]
    enemy['def_id'] = 'cactus'
    enemy['name'] = STORY_ENEMIES['cactus']['name']
    enemy['forced_move_index'] = 1

    intent = _enemy_intent(state, enemy)
    clear = next(entry for entry in intent['entries'] if entry['kind'] == 'clear_status')

    assert clear['status'] == 'reflection'
    assert 'clear_status' not in intent['summary']


def test_story_favorite_applies_cost_reduction_and_hand_penalty():
    """反馈 #131/#132：钟爱标记曾写成 0，导致费用 -1 和手中惩罚都不触发。"""
    seed = 'story-favorite'
    state, _ = _begin_combat(seed)
    combat = state['combat']
    combat['hand'] = []
    combat['elixir'] = 10
    # 用旧存档的写法（0）验证兼容：按“键是否存在”判断。
    favorite = _new_card(state, 'basic', modifiers={'favorite': 0})
    other = _new_card(state, 'basic')
    combat['hand'] = [favorite, other]
    enemy = combat['enemies'][0]
    health_before = int(state['player']['health'])

    state, events = apply_story_action(
        state,
        'play_card',
        {'card_instance_id': other['instance_id'], 'target_id': enemy['id']},
        f'{seed}-other',
    )
    penalty = [
        event for event in events
        if event.get('type') == 'player_damage' and event.get('source') == 'favorite'
    ]
    assert penalty and int(penalty[0]['amount']) == 2
    assert int(state['player']['health']) == health_before - 2

    state, events = apply_story_action(
        state,
        'play_card',
        {'card_instance_id': favorite['instance_id'], 'target_id': enemy['id']},
        f'{seed}-favorite',
    )
    assert any(
        event.get('type') == 'card_cost_reduced' and event.get('source') == 'favorite'
        for event in events
    )

def test_developer_actions_require_a_developer_run():
    seed = 'dev-mode-guard'
    state = build_initial_story_state(seed)
    state, _ = apply_story_action(
        state,
        'start_journey',
        {'biome': 'garden', 'difficulty': 'normal', 'mode': 'standard'},
        seed,
    )
    with pytest.raises(StoryActionError) as error:
        apply_story_action(state, 'dev_set_values', {'gold': 123}, seed)
    assert error.value.code == 'DEV_TOOLS_DISABLED'

    state['dev_mode'] = True
    updated, _ = apply_story_action(state, 'dev_set_values', {'gold': 123}, seed)
    assert updated['player']['gold'] == 123
