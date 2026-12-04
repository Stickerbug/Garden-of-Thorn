import json
from pathlib import Path
import subprocess
import sys

import pytest


RUNNER = Path(__file__).resolve().parents[1] / 'tools' / 'mod_test_lab.py'


def run_lab(mode, generated_card, *, delayed=False, turns=0):
    create = {'op': 'create_card', 'card': generated_card, 'zone': 'deck', 'position': 2,
              'tags': ['vanilla:exile'], 'properties': {'charge_value': 2}}
    step = {'op': 'schedule', 'event': 'target_turn_end', 'body': [create]} if delayed else create
    request = {
        'mode': mode, 'card': 'lab:maker', 'turns': turns,
        'players': [{'elixir': 5, 'deck': ['vanilla:basic']}],
        'mod': {
            'format_version': 2,
            'manifest': {'id': 'lab', 'version': '1.0.0', 'api_version': '2.0', 'name': 'Lab'},
            'registries': {'cards': [{
                'id': 'lab:maker', 'name_cn': '试作', 'cost_e': 2,
                'events': {'on_play': {'steps': [step]}},
            }]},
        },
    }
    completed = subprocess.run([sys.executable, '-I', '-B', str(RUNNER)], input=json.dumps(request),
                               text=True, capture_output=True, timeout=15, check=True)
    return json.loads(completed.stdout)


@pytest.mark.parametrize('mode, seats', [('1v1', 2), ('2v2', 4)])
def test_lab_pays_for_and_resolves_a_play_with_the_real_engine(mode, seats):
    report = run_lab(mode, 'vanilla:manaorb')
    assert report['success'], report['errors']
    assert not report['pending']
    assert len(report['after']) == seats
    assert report['before'][0]['elixir'] == 5
    player = report['after'][0]
    assert player['elixir'] == 3 and not player['hand']
    assert [card['def_id'] for card in player['deck']] == ['Basic', 'ManaOrb']
    orb = player['deck'][1]
    assert orb['charge_value'] == 2 and set(orb['instance_flags']) == {'charge', 'exile'}
    assert any('试作' in line for line in report['log'])


def test_lab_reports_real_runtime_errors_from_the_draft():
    report = run_lab('1v1', 'lab:missing')
    assert not report['success']
    assert any('lab:missing' in error for error in report['errors'])


def test_lab_can_advance_a_turn_and_observe_a_scheduled_effect():
    staged = run_lab('1v1', 'vanilla:manaorb', delayed=True)
    resolved = run_lab('1v1', 'vanilla:manaorb', delayed=True, turns=1)
    assert staged['success'] and resolved['success']
    assert staged['scheduled'] == [{'event': 'target_turn_end', 'target': 0, 'after': 1, 'repeat': 1}]
    assert [card['def_id'] for card in staged['after'][0]['deck']] == ['Basic']
    assert resolved['scheduled'] == []
    assert [card['def_id'] for card in resolved['after'][0]['deck']] == ['Basic', 'ManaOrb']
