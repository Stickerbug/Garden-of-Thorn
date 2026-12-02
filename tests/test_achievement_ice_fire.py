"""冰火两重天：10 层灼烧 + 30 层霜冻（同一名敌方玩家）。"""

import gzip
import json
from types import SimpleNamespace

import db
from game_engine import GameEngine, qualifies_backwater_achievement
from gtn.application.achievement_flags import (
    achievement_duel_double_resources, build_live_achievement_flags, build_match_achievement_flags,
)
from gtn.content import achievement_catalog


def make_engine():
    engine = GameEngine()
    engine.phase = 'action'
    engine.current_player = 0
    for player in engine.players:
        player.health = 100
        player.max_health = 100
        player.fire = 0
        player.custom_statuses = {}
    return engine


def test_achievement_definition_and_locales():
    definition = db.ACHIEVEMENT_DEF_MAP['fire_frost_dual']
    assert definition['reward_dew'] == 800
    assert definition['metric'] == 'flag_fire_frost_dual'
    assert definition['target'] == 1
    assert definition['name_i18n']['zh'] == '冰火两重天'
    for lang in ('zh', 'en', 'fr', 'ja'):
        assert definition['name_i18n'][lang]
        assert definition['description_i18n'][lang]


def test_achievement_locale_archive_takes_precedence_over_legacy_json(tmp_path, monkeypatch):
    monkeypatch.setattr(achievement_catalog, '__file__', str(tmp_path / 'achievement_catalog.py'))
    entry = {'id': 'example'}
    monkeypatch.setattr(achievement_catalog, 'ACHIEVEMENT_DEFS', [entry])
    raw = tmp_path / 'achievement_i18n.json'
    payload = {'achievements': {'example': {'name': {'zh': '旧版'}}}}
    raw.write_text(json.dumps(payload), encoding='utf-8')
    achievement_catalog._load_achievement_i18n()
    assert entry['name_i18n']['zh'] == '旧版'

    payload['achievements']['example']['name']['zh'] = '当前版'
    raw.with_suffix('.json.gz').write_bytes(gzip.compress(json.dumps(payload).encode('utf-8')))
    achievement_catalog._load_achievement_i18n()
    assert entry['name_i18n']['zh'] == '当前版'


def test_metric_reaches_threshold_at_10_fire_and_30_frost():
    engine = make_engine()
    engine.players[1].fire = 10
    engine.players[1].custom_statuses['arctic:frost'] = 30

    engine._note_achievement_status_peak(1)

    assert engine.players[0].achievement_max_enemy_fire_frost_dual >= 30
    assert engine.players[0].achievement_max_enemy_frost == 30


def test_metric_stays_below_threshold_when_either_side_is_short():
    engine = make_engine()
    engine.players[1].fire = 9
    engine.players[1].custom_statuses['arctic:frost'] = 100
    engine._note_achievement_status_peak(1)
    assert engine.players[0].achievement_max_enemy_fire_frost_dual < 30

    engine = make_engine()
    engine.players[1].fire = 100
    engine.players[1].custom_statuses['arctic:frost'] = 29
    engine._note_achievement_status_peak(1)
    assert engine.players[0].achievement_max_enemy_fire_frost_dual < 30


def test_flag_is_emitted_by_live_and_match_end_builders():
    engine = make_engine()
    engine.players[1].fire = 10
    engine.players[1].custom_statuses['arctic:frost'] = 30
    # Exercise both collectors with the tracked damage/status value from the engine.
    engine._note_achievement_status_peak(1)
    room = SimpleNamespace(engine=engine, mode='1v1', player_sids=['registered', 'guest'])

    def unexpected_log(*args, **kwargs):
        raise AssertionError((args, kwargs))

    live = build_live_achievement_flags(
        room, room_player_profile=lambda _, sid: {'user_id': 15 if sid == 'registered' else None},
        duel_double_resources=achievement_duel_double_resources, admin_event=unexpected_log,
    )
    final = build_match_achievement_flags(
        room, [15, None], [0], qualifies_backwater_achievement=qualifies_backwater_achievement,
        duel_double_resources=achievement_duel_double_resources, admin_event=unexpected_log,
    )
    assert 'flag_fire_frost_dual' in live['15']
    assert 'flag_fire_frost_dual' in final['15']
