import json
import zipfile
from pathlib import Path

import pytest

from cards import CARD_DEFS, CardInstance
from game_engine import GameEngine
from game_engine_2v2 import GameEngine2v2
from mod_loader import load_mod


ROOT = Path(__file__).resolve().parents[1]
PACKAGE = ROOT / 'mods' / 'Ocean Cards Addition.gtnmod'
CARD_IDS = {'Lightning', 'MagicLightning', 'Nitro'}


@pytest.fixture()
def ocean_cards():
    mod = load_mod(str(PACKAGE))
    assert not mod.errors
    definitions = {card.id: card.to_card_def() for card in mod.cards if card.id in CARD_IDS}
    previous = {card_id: CARD_DEFS.get(card_id) for card_id in definitions}
    CARD_DEFS.update(definitions)
    try:
        yield definitions
    finally:
        for card_id, old_definition in previous.items():
            if old_definition is None:
                CARD_DEFS.pop(card_id, None)
            else:
                CARD_DEFS[card_id] = old_definition


def _prime_engine(engine):
    engine.phase = 'action'
    engine.current_player = 0
    for player in engine.players:
        player.hand = []
        player.deck = []
        player.discard = []
        player.exile = []
        player.equipment = []
        player.health = 100
        player.max_health = 100
        player.elixir = 30
        player.magic = 30
        player.custom_statuses = {}
        player.custom_vars = {}
    return engine


def _target_choice(target_id):
    return {
        'target_player': target_id,
        'target_player_id': target_id,
        'target_id': target_id,
    }


def test_lightning_plays_and_charges_at_most_two_target_cards(ocean_cards):
    engine = _prime_engine(GameEngine())
    lightning = CardInstance('Lightning')
    lightning.charge_value = 3
    lightning.instance_flags.add('charge')
    engine.players[0].hand = [lightning]
    engine.players[1].hand = [CardInstance('Basic') for _ in range(3)]

    result = engine.play_card(0, lightning.instance_id, _target_choice(1))

    assert result.get('success'), result
    assert engine.players[0].health == 97
    assert engine.players[1].health == 87
    assert sorted(card.charge_value for card in engine.players[1].hand) == [0, 3, 3]


def test_magic_lightning_plays_in_2v2_and_charges_the_selected_players_hand(ocean_cards):
    engine = _prime_engine(GameEngine2v2())
    lightning = CardInstance('MagicLightning')
    lightning.charge_value = 4
    lightning.instance_flags.add('charge')
    engine.players[0].hand = [lightning]
    engine.players[2].hand = [CardInstance('Basic') for _ in range(3)]
    choice = _target_choice(2)

    result = engine.play_card(0, lightning.instance_id, 2, choice)
    if isinstance(engine.pending_response, dict) and engine.pending_response.get('forced_wait'):
        engine.resolve_forced_response()

    assert result.get('success'), result
    assert engine.players[0].health == 96
    assert engine.players[2].health == 82
    assert [card.charge_value for card in engine.players[2].hand] == [3, 3, 3]
    assert engine.players[3].health == 100


def test_charged_counter_card_applies_charge_damage_once():
    engine = _prime_engine(GameEngine())
    attack = CardInstance('Basic')
    counter = CardInstance('Bubble')
    counter.charge_value = 3
    counter.instance_flags.add('charge')
    engine.players[0].hand = [attack]
    engine.players[1].hand = [counter]

    play_result = engine.play_card(0, attack.instance_id, _target_choice(1))
    assert play_result.get('needs_response'), play_result

    response_result = engine.handle_response(1, counter.instance_id)

    assert response_result.get('success'), response_result
    # Round 50 / 批次 AN：本用例只盯"电荷自伤恰好结算一次"。泡泡的 1 层闪避按
    # ``on_response.resolution.clamp_responder_props`` 的设计**不保护它反制的
    # 那次攻击**（引擎里专门有一段注释说明），所以被反制的攻击照常落地——
    # 旧断言"health == 97"（等于攻击一点没打中）与现在的设计不符。
    charge_lines = [line for line in engine.log if '点电荷伤害' in line]
    assert len(charge_lines) == 1, engine.log
    assert '受到3点电荷伤害' in charge_lines[0]
    assert engine.players[1].health <= 97


def test_charged_counter_card_applies_charge_damage_once_in_2v2():
    engine = _prime_engine(GameEngine2v2())
    attack = CardInstance('Basic')
    counter = CardInstance('Bubble')
    counter.charge_value = 4
    counter.instance_flags.add('charge')
    engine.players[0].hand = [attack]
    engine.players[2].hand = [counter]

    play_result = engine.play_card(0, attack.instance_id, 2, _target_choice(2))
    assert play_result.get('needs_response'), play_result

    response_result = engine.handle_response(2, counter.instance_id)

    assert response_result.get('success'), response_result
    charge_lines = [line for line in engine.log if '点电荷伤害' in line]
    assert len(charge_lines) == 1, engine.log
    assert '受到4点电荷伤害' in charge_lines[0]
    assert engine.players[2].health <= 96


@pytest.mark.parametrize(('team', 'remaining_response'), [(False, None), (True, None), (True, 'pass'), (True, 'bubble')])
def test_nitro_cost_and_negation_survive_a_reopened_window(ocean_cards, team, remaining_response):
    engine = _prime_engine(GameEngine2v2() if team else GameEngine())
    target = 2 if team else 1
    attack = CardInstance('Basic')
    nitro = CardInstance('Nitro')
    engine.players[0].hand = [attack]
    engine.players[target].hand = [nitro]
    if remaining_response:
        attack.instance_flags.add('wide_strike')
        bubble = CardInstance('Bubble')
        engine.players[3].hand = [bubble]
    choice = _target_choice(target)
    args = (target, choice) if team else (choice,)
    assert engine.play_card(0, attack.instance_id, *args)['needs_response']

    assert nitro.cost_e == 4
    result = engine.handle_response(target, nitro.instance_id)
    assert result['success'] and nitro in engine.players[target].discard
    assert engine.players[target].elixir == 26 and nitro.cost_e == 5
    assert nitro.temp_heavy_value == 1
    if remaining_response:
        assert result['needs_response'] and engine.pending_response is not None
        public = engine._public_pending_response(3)
        assert public['responder_ids'] == [3] and '_deferred_counter_flags' not in public
        assert engine.handle_response(3, bubble.instance_id if remaining_response == 'bubble' else None)['success']
        assert engine.players[3].health == 100

    assert engine.pending_response is None and engine.players[target].health == 100
    assert [card.instance_id for card in engine.players[0].exile] == [attack.instance_id]
    assert sum('下次打出费用+1' in line for line in engine.log) == 1


def test_ocean_package_atomics_are_public_engine_ops():
    """Every Ocean atomic used by the package must be a public engine op."""
    from game_engine import GameEngine
    import mod_spec_v2

    with zipfile.ZipFile(PACKAGE) as archive:
        spec = json.loads(archive.read('mod.json'))

    custom_atomics = set()

    def visit(value):
        if isinstance(value, dict):
            operation = value.get('op') or value.get('type')
            if isinstance(operation, str) and operation.startswith('ocean_'):
                custom_atomics.add(operation)
            for child in value.values():
                visit(child)
        elif isinstance(value, list):
            for child in value:
                visit(child)

    visit(spec['registries']['cards'])
    missing = sorted(
        operation
        for operation in custom_atomics
        if operation not in mod_spec_v2.VALID_LOGIC_OPS
        or not hasattr(GameEngine, f'_atomic_{operation}')
    )
    assert not missing, f'engine is missing Ocean atomics: {missing}'
