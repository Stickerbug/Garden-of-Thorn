from types import SimpleNamespace

import pytest

import app as gtn
import db
from game_engine import GameEngine
from game_engine_2v2 import GameEngine2v2


def test_retired_requests_do_not_change_mode_or_create_an_engine(monkeypatch):
    sid = 'retired-mode-fixture'
    player = {'mode': '1v1', 'match_type': 'casual', 'match_mode': 'casual_1v1'}
    notices = []
    monkeypatch.setitem(gtn.players, sid, player)
    monkeypatch.setattr(gtn, 'request', SimpleNamespace(sid=sid))
    monkeypatch.setattr(gtn, 'socket_guard', lambda _event, data, **_kw: data)
    monkeypatch.setattr(gtn, 'emit', lambda event, payload: notices.append((event, payload)))

    for mode in ('urf', 'random_deck', 'casual_urf', 'casual_random_deck', 'randomDeck', 'random-deck'):
        previous = dict(player)
        gtn.on_set_mode({'match_mode': mode})
        assert player == previous
        assert notices[-1][0] == 'server_error'
        assert notices[-1][1]['reason'] == 'unsupported_mode'
        with pytest.raises(ValueError):
            gtn.GameRoom(1001, [sid, 'other-fixture'], mode=mode)

    handlers = gtn.socketio.server.handlers['/']
    assert {'play_card', 'end_turn', 'set_mode'} <= handlers.keys()
    assert not {'urf_replace_card', 'urf_sell_equipment'} & handlers.keys()
    for mode, engine_cls, seats in (('1v1', GameEngine, 2), ('2v2', GameEngine2v2, 4)):
        room = gtn.GameRoom(1002, [str(i) for i in range(seats)], mode=mode)
        assert type(room.engine) is engine_cls
        assert room.engine.response_pacing is True


def test_only_previously_unlocked_retired_achievements_are_listed(tmp_path, monkeypatch):
    monkeypatch.setattr(db, 'DB_PATH', str(tmp_path / 'retired.sqlite'))
    db.init_db()
    now = '2026-11-30T18:00:00+00:00'
    earned, unearned = 'first_urf_win', 'first_random_deck_win'
    with db.get_db_connection() as conn:
        conn.execute(
            'INSERT INTO users(id,username,username_lower,password_hash,created_at) VALUES (1,?,?,?,?)',
            ('Retired fixture', 'retired fixture', 'unused test hash', now),
        )
        conn.executemany(
            '''INSERT INTO user_achievements
               (user_id, achievement_id, progress, unlocked, unlocked_at, reward_claimed, updated_at)
               VALUES (1, ?, 1, ?, ?, ?, ?)''',
            [(earned, 1, now, 1, now), (unearned, 0, None, 0, now)],
        )
        conn.commit()
        assert db._unlock_achievement_conn(conn, 1, unearned) is None

    center = db.get_user_achievement_center(1, lang='zh')
    rows = {item['id']: item for item in center['achievements']}
    assert rows[earned]['unlocked'] and rows[earned]['unlocked_at'] == now
    assert unearned not in rows
    assert center['total_count'] == len(rows)
    assert {earned, unearned}.isdisjoint(row['id'] for row in db.list_achievement_definitions())
    with db.get_db_connection() as conn:
        history = conn.execute('SELECT achievement_id, unlocked FROM user_achievements WHERE user_id = 1')
        assert {row['achievement_id']: row['unlocked'] for row in history if row['achievement_id'] in (earned, unearned)} == {
            earned: 1, unearned: 0,
        }
