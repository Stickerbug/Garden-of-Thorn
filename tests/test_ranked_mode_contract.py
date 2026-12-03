import json
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

import app as gtn
import db


ROOT = Path(__file__).resolve().parents[1]


def _registered_player(user_id, *, match_mode='ranked_1v1', entertainment=None, mod_source='official'):
    engine_mode, match_type, canonical = gtn.pvp_match_mode_parts(match_mode)
    return {
        'nickname': f'Player {user_id}',
        'user_id': user_id,
        'is_registered_user': True,
        'mode': engine_mode,
        'match_type': match_type,
        'match_mode': canonical,
        'mod_source': mod_source,
        'entertainment_mods': list(entertainment or []),
    }


def test_match_mode_normalization_keeps_legacy_clients_casual():
    assert gtn.normalize_pvp_match_mode('1v1') == 'casual_1v1'
    assert gtn.normalize_pvp_match_mode('2v2') == 'casual_2v2'
    assert gtn.pvp_match_mode_parts('ranked_2v2') == ('2v2', 'ranked', 'ranked_2v2')
    assert set(gtn.RANKED_MATCH_MODES) == {'ranked_1v1', 'ranked_2v2'}


def test_room_snapshots_canonical_match_mode_and_rejects_topology_mismatch():
    room = gtn.GameRoom(97001, ['a', 'b'], None, mode='1v1', match_mode='ranked_1v1')
    assert room.mode == '1v1'
    assert room.match_type == 'ranked'
    assert room.match_mode == 'ranked_1v1'
    assert gtn.room_replay_data(room)['match_mode'] == 'ranked_1v1'

    try:
        gtn.GameRoom(97002, ['a', 'b'], None, mode='1v1', match_mode='ranked_2v2')
    except ValueError as exc:
        assert '引擎模式' in str(exc)
    else:
        raise AssertionError('mismatched topology must be rejected')


@patch.object(gtn.ranked_availability, 'ranked_is_open', lambda: True)
@patch.object(gtn.account_integrity, 'get_reputation_profile', lambda user_id: {'value': 85})
def test_ranked_eligibility_is_fail_closed_for_guests_and_mods():
    eligible = [_registered_player(1), _registered_player(2)]
    assert gtn.ranked_match_eligibility(eligible) == (True, '')
    assert gtn.ranked_match_eligibility([eligible[0], {'nickname': 'guest'}])[1] == 'guest_participant'
    assert gtn.ranked_match_eligibility([
        eligible[0],
        _registered_player(2, entertainment=['fun']),
    ])[1] == 'entertainment_mod'
    assert gtn.ranked_match_eligibility([
        eligible[0],
        _registered_player(2, mod_source='community'),
    ])[1] == 'community_mod'


def test_terminal_eligibility_checks_exact_thresholds_by_team(monkeypatch):
    profiles = {sid: _registered_player(idx) for idx, sid in enumerate('abcd', 1)}
    room = SimpleNamespace(
        mode='2v2', match_type='ranked', player_sids=list(profiles), started_at=81,
        engine=SimpleNamespace(game_over=True, teams=[[0, 2], [1, 3]]),
        _valid_action_counts={0: 2, 1: 1, 2: 1, 3: 2},
    )
    monkeypatch.setattr(gtn.time, 'time', lambda: 100)
    monkeypatch.setattr(gtn, 'RANKING_MIN_DURATION_SECONDS', 20)
    monkeypatch.setattr(gtn, 'RANKING_MIN_ACTIONS_PER_SIDE', 3)
    monkeypatch.setattr(gtn, 'room_player_profile', lambda room, sid: profiles[sid])
    with patch.object(gtn, 'room_valid_actions_by_side', wraps=gtn.room_valid_actions_by_side) as counts:
        assert gtn.is_room_valid_for_ranking(room) == (False, 'too_short')
        assert gtn.is_room_valid_for_stats(room) is False
        counts.assert_not_called()
        room.started_at = 80
        assert gtn.is_room_valid_for_ranking(room) == (True, '')
        assert gtn.is_room_valid_for_stats(room) is True
        assert counts.call_count == 2
        room._valid_action_counts[3] = 1
        assert gtn.is_room_valid_for_ranking(room) == (False, 'not_enough_actions')
        assert gtn.is_room_valid_for_stats(room) is False


def test_surrender_preserves_separate_participant_rules_and_skips_activity(monkeypatch):
    profiles = {'a': _registered_player(1), 'b': {'nickname': 'guest'}}
    room = SimpleNamespace(
        mode='1v1', match_type='ranked', player_sids=list(profiles),
        engine=SimpleNamespace(game_over=True), _ended_by_surrender=True,
    )
    monkeypatch.setattr(gtn, 'room_player_profile', lambda room, sid: profiles[sid])
    with (
        patch.object(gtn.time, 'time', side_effect=AssertionError('surrender read the clock')),
        patch.object(gtn, 'room_valid_actions_by_side', side_effect=AssertionError('surrender read the counts')),
        patch.object(gtn.ranked_availability, 'ranked_is_open') as availability,
        patch.object(gtn.account_integrity, 'get_reputation_profile') as reputation,
    ):
        assert gtn.is_room_valid_for_ranking(room) == (False, 'guest_participant')
        assert gtn.is_room_valid_for_stats(room) is True
        profiles['b'] = _registered_player(2)
        assert gtn.is_room_valid_for_ranking(room) == (True, '')
        assert gtn.is_room_valid_for_stats(room) is True
        availability.assert_not_called()
        reputation.assert_not_called()


@patch.object(gtn.ranked_availability, 'ranked_is_open', lambda: True)
def test_guest_cannot_switch_into_ranked_lobby():
    client = gtn.socketio.test_client(gtn.app)
    sid = None
    try:
        client.emit('login', {'nickname': 'RankedGateGuest', 'match_mode': 'ranked_1v1'})
        login = next(event['args'][0] for event in client.get_received() if event['name'] == 'login_ok')
        sid = login['sid']
        assert login['match_mode'] == 'casual_1v1'
        client.emit('set_mode', {'match_mode': 'ranked_1v1'})
        errors = [event['args'][0] for event in client.get_received() if event['name'] == 'server_error']
        assert errors and errors[-1]['reason'] == 'guest_participant'
        assert gtn.players[sid]['match_mode'] == 'casual_1v1'
    finally:
        if client.is_connected():
            client.disconnect()
        if sid:
            with gtn._lock:
                gtn.players.pop(sid, None)


@patch.object(gtn.ranked_availability, 'ranked_is_open', lambda: True)
def test_ranked_silently_disables_entertainment_mods_and_restores_casual_preference():
    # 娱乐包的启用走 build_casual_mode_loadout：v2 构建层对部分 DLC 另有
    # 启用门槛，测试目标取实际能进入玩家 entertainment_mods 的稳定包。
    target_mod = 'Garden Cards DLC.gtnmod'
    entertainment_mods = [target_mod]
    assert target_mod in gtn.entertainment_mod_filenames(), '娱乐包清单变化，请同步测试目标'
    preferred_disabled = [
        filename for filename in gtn.default_disabled_mods()
        if filename != target_mod
    ]
    client = gtn.socketio.test_client(gtn.app)
    sid = None
    try:
        client.emit('login', {
            'nickname': 'RankedModGate',
            'match_mode': 'casual_1v1',
            'disabled_mods': preferred_disabled,
        })
        login = next(event['args'][0] for event in client.get_received() if event['name'] == 'login_ok')
        sid = login['sid']
        with gtn._lock:
            player = gtn.players[sid]
            player['is_registered_user'] = True
            player['user_id'] = 991337
            player['reputation'] = 85
            player['mod_unlock_state'] = gtn.mod_unlocks.compute_state(20, ())
            gtn.apply_casual_mode_loadout_to_player(
                player,
                disabled_mods=preferred_disabled,
                match_mode='casual_1v1',
            )
            assert target_mod in player['entertainment_mods']
        assert target_mod not in player['preferred_disabled_mods']
        gtn.invite_special_modes[sid] = {'reality': True, 'fancy': True, 'ordered': True}

        with patch.object(gtn, 'DB_AVAILABLE', False):
            client.emit('set_mode', {'match_mode': 'ranked_1v1'})
            ranked_events = client.get_received()
            assert not [event for event in ranked_events if event['name'] == 'server_error']
            with gtn._lock:
                player = gtn.players[sid]
                assert player['match_mode'] == 'ranked_1v1'
                assert sid not in gtn.invite_special_modes
                assert player['entertainment_mods'] == []
                assert set(entertainment_mods).issubset(player['disabled_mods'])
                assert target_mod not in player['preferred_disabled_mods']

            client.emit('update_mod_settings', {
                'request_id': 'ranked-entertainment-silent',
                'client_revision': 0,
                'disabled_mods': preferred_disabled,
                'mod_source': 'official',
            })
            update = next(
                event['args'][0]
                for event in client.get_received()
                if event['name'] == 'mod_settings_updated'
            )
            assert update['ok'] is True
            assert update['details']['ranked_downgraded'] is False
            assert target_mod in update['disabled_mods']
            assert target_mod not in update['preferred_disabled_mods']

            client.emit('set_mode', {'match_mode': 'casual_1v1'})
            client.get_received()
            with gtn._lock:
                player = gtn.players[sid]
                assert player['match_mode'] == 'casual_1v1'
                assert target_mod in player['entertainment_mods']
                assert target_mod not in player['disabled_mods']
                assert target_mod not in player['preferred_disabled_mods']
    finally:
        if client.is_connected():
            client.disconnect()
        if sid:
            with gtn._lock:
                gtn.players.pop(sid, None)
                gtn.invite_special_modes.pop(sid, None)


@patch.object(gtn.ranked_availability, 'ranked_is_open', lambda: True)
def test_delayed_casual_settings_cannot_replace_ranked_mode_settings():
    target_mod = 'Garden Cards DLC.gtnmod'
    ranked_disabled = gtn.default_disabled_mods()
    casual_disabled = [name for name in ranked_disabled if name != target_mod]
    client = gtn.socketio.test_client(gtn.app)
    try:
        client.emit('login', {'nickname': 'ModeSwitchTest', 'match_mode': 'casual_1v1'})
        login = next(event['args'][0] for event in client.get_received() if event['name'] == 'login_ok')
        sid = login['sid']
        with gtn._lock:
            gtn.players[sid].update(is_registered_user=True, user_id=991338, reputation=85)

        original_resolve = gtn.resolve_mod_loadout_payload

        def switch_mode_before_apply(*args, **kwargs):
            result = original_resolve(*args, **kwargs)
            assert target_mod in result[1]['entertainment_mods']
            gtn.on_set_mode({'match_mode': 'ranked_1v1', 'disabled_mods': ranked_disabled})
            assert gtn.players[sid]['match_mode'] == 'ranked_1v1'
            return result

        with patch.object(gtn, 'DB_AVAILABLE', False):
            with patch.object(gtn, 'resolve_mod_loadout_payload', side_effect=switch_mode_before_apply):
                client.emit('update_mod_settings', {
                    'request_id': 'casual-save-delayed',
                    'client_revision': 1,
                    'match_mode': 'casual_1v1',
                    'disabled_mods': casual_disabled,
                    'mod_source': 'official',
                })
            result = next(event['args'][0] for event in client.get_received() if event['name'] == 'mod_settings_updated')
            assert result['code'] == 'MOD_SETTINGS_MODE_CHANGED'
            assert gtn.players[sid]['match_mode'] == 'ranked_1v1'
            assert gtn.players[sid]['entertainment_mods'] == []
            assert target_mod in gtn.players[sid]['preferred_disabled_mods']

            client.emit('update_mod_settings', {
                'request_id': 'casual-save-after-switch',
                'client_revision': 2,
                'match_mode': 'casual_1v1',
                'disabled_mods': casual_disabled,
            })
            result = next(event['args'][0] for event in client.get_received() if event['name'] == 'mod_settings_updated')
            assert (result['code'], result['stage']) == ('MOD_SETTINGS_MODE_CHANGED', 'state')
            assert gtn.players[sid]['match_mode'] == 'ranked_1v1'

            client.emit('set_mode', {'match_mode': 'casual_1v1', 'disabled_mods': casual_disabled})
            assert gtn.players[sid]['match_mode'] == 'casual_1v1'
            assert target_mod in gtn.players[sid]['entertainment_mods']
            assert target_mod not in gtn.players[sid]['preferred_disabled_mods']
    finally:
        if client.is_connected():
            client.disconnect()


def test_only_explicit_ranked_room_is_valid_for_rating():
    def make_room(match_mode):
        room = gtn.GameRoom(97003, ['a', 'b'], None, mode='1v1', match_mode=match_mode)
        room.engine.game_over = True
        room.started_at = time.time() - gtn.RANKING_MIN_DURATION_SECONDS - 5
        room._valid_action_counts = {
            0: gtn.RANKING_MIN_ACTIONS_PER_SIDE,
            1: gtn.RANKING_MIN_ACTIONS_PER_SIDE,
        }
        room.store_player_profile('a', 0, _registered_player(1, match_mode=match_mode))
        room.store_player_profile('b', 1, _registered_player(2, match_mode=match_mode))
        return room

    casual = make_room('casual_1v1')
    ranked = make_room('ranked_1v1')
    assert gtn.is_room_valid_for_ranking(casual) == (False, 'casual_match')
    assert gtn.is_room_valid_for_stats(casual) is True
    assert gtn.is_room_valid_for_ranking(ranked) == (True, '')

    ranked.started_at = time.time()
    ranked._valid_action_counts = {}
    ranked._ended_by_surrender = True
    assert gtn.is_room_valid_for_ranking(ranked) == (True, '')
    assert gtn.is_room_valid_for_stats(ranked) is True
    assert db.award_match_thorn_dew(1, {
        'result': 'win',
        'valid_for_stats': True,
        'ended_by_surrender': True,
        'duration_seconds': 59,
    }) == {'awarded': [], 'xp_awarded': [], 'skipped': 'early_surrender'}


def test_database_rating_layer_rejects_casual_even_if_flag_is_forged():
    result = db.apply_gr_match_result(123, {
        'mode': '1v1',
        'match_type': 'casual',
        'match_mode': 'casual_1v1',
        'valid_for_ranking': True,
    })
    assert result == {'applied': False, 'reason': 'casual_match'}


def test_ranked_games_are_not_advertised_as_spectatable():
    room_id = 97004
    room = SimpleNamespace(
        room_id=room_id,
        mode='1v1',
        match_type='ranked',
        match_mode='ranked_1v1',
        beta_mode=False,
        player_sids=['a', 'b'],
        player_profiles={
            'a': _registered_player(1),
            'b': _registered_player(2),
        },
        disconnected_players={},
        engine=SimpleNamespace(phase='action', round_num=2),
    )
    original = gtn.rooms.get(room_id)
    gtn.rooms[room_id] = room
    try:
        game = next(item for item in gtn.get_ongoing_games(False) if item['room_id'] == room_id)
        assert game['ranked'] is True
        assert game['match_mode'] == 'ranked_1v1'
        assert game['can_spectate'] is False
        assert game['spectate_disabled_reason'] == 'ranked_no_spectators'
    finally:
        if original is None:
            gtn.rooms.pop(room_id, None)
        else:
            gtn.rooms[room_id] = original


def test_ranked_spectate_request_is_rejected_before_joining_room():
    client = gtn.socketio.test_client(gtn.app)
    room_id = 97005
    sid = None
    room = SimpleNamespace(
        room_id=room_id,
        match_seq=1,
        created_at=1,
        mode='1v1',
        match_type='ranked',
        match_mode='ranked_1v1',
        beta_mode=False,
        player_sids=[],
        spectators=[],
        engine=SimpleNamespace(phase='action', player_names=[]),
    )
    try:
        client.emit('login', {'nickname': 'RankedSpecGuest', 'mode': '1v1'})
        login = next(event['args'][0] for event in client.get_received() if event['name'] == 'login_ok')
        sid = login['sid']
        with gtn._lock:
            gtn.rooms[room_id] = room
        client.emit('spectate', {'room_id': room_id})
        errors = [event['args'][0] for event in client.get_received() if event['name'] == 'server_error']
        assert errors and errors[-1]['reason'] == 'ranked_no_spectators'
        assert gtn.players[sid]['status'] == 'lobby'
        assert sid not in room.spectators
    finally:
        if client.is_connected():
            client.disconnect()
        with gtn._lock:
            if sid:
                gtn.players.pop(sid, None)
            gtn.rooms.pop(room_id, None)


def test_lobby_ui_exposes_four_core_match_modes_and_keeps_special_modes_casual():
    template = (ROOT / 'templates' / 'index.html').read_text(encoding='utf-8')
    source = (ROOT / 'static' / 'js' / 'game.js').read_text(encoding='utf-8')
    for match_mode in (
        'casual_1v1',
        'casual_2v2',
        'ranked_1v1',
        'ranked_2v2',
    ):
        assert f'data-mode="{match_mode}"' in template
    assert "match_mode: preferredMode" in source
    assert "isRankedMatchMode(currentMode)" in source
    assert "socket.emit('set_mode', {" in source
    assert 'disabled_mods: getDisabledMods(newMode)' in source
    assert "function entertainmentModsAvailableInSettings()" in source
    assert "kind === 'entertainment'" in source
    assert "!entertainmentAvailable" in source
    assert "preferred_disabled_mods" in source


def test_entertainment_mod_gate_follows_the_match_flow_not_a_stale_ranked_mode():
    """反馈 #79：打完天梯回到主页/单人训练场后，设置里的娱乐模组必须能选。

    天梯的娱乐模组门禁只在真正的多人流程（大厅匹配、开局、对局内）里跟随当前
    对局模式；离开流程（主页、单人训练场、故事）后按 casual 语义处理，否则
    残留的 ranked 模式会把娱乐模组页签与卡牌数据一起锁死。
    """
    source = (ROOT / 'static' / 'js' / 'game.js').read_text(encoding='utf-8')
    assert 'function isPvpMatchFlowActive()' in source
    assert 'function getSettingsModMatchMode()' in source
    phase_gate = source.split('const PVP_MATCH_FLOW_PHASES = new Set([', 1)[1].split(']);', 1)[0]
    for match_phase in ('lobby', 'draft', 'playing', 'game_over'):
        assert f"'{match_phase}'" in phase_gate
    # 单人训练场已经不是多人流程，不能被天梯门禁覆盖
    assert "'solo_edit'" not in phase_gate
    assert "return isPvpMatchFlowActive() ? getCurrentPvpMatchMode() : 'casual_1v1';" in source
    assert 'return !isRankedMatchMode(getSettingsModMatchMode());' in source
    # 设置面板与卡牌数据链路必须走新 helper，而不是会被天梯残留污染的旧入口
    # 模组抽选对调（天梯=随机抽选，娱乐=自选）后，抽选门槛统一走
    # isModDrawMatchMode / isRankedMatchMode 两个 helper
    for call_site in (
        "const show = isModDrawMatchMode(getSettingsModMatchMode()) && !!modUnlockState;",
        'const casualMode = isModDrawMatchMode(getSettingsModMatchMode());',
        'if (!isRankedMatchMode(getSettingsModMatchMode())) return disabled;',
    ):
        assert call_site in source


def test_ranked_mod_draw_completion_ignores_forged_reality_flag(monkeypatch):
    for match_mode, sids in (
        ('ranked_1v1', ['a', 'b']),
        ('ranked_2v2', ['a', 'b', 'c', 'd']),
    ):
        room = gtn.GameRoom(
            97006,
            sids,
            None,
            mode='1v1' if match_mode == 'ranked_1v1' else '2v2',
            match_mode=match_mode,
        )
        room.mod_draw_active = True
        room.reality_mode = True
        calls = []
        monkeypatch.setattr(gtn, 'casual_room_shared_profile_for_room', lambda _: {})
        monkeypatch.setattr(gtn, '_apply_casual_room_loadout_locked', lambda *args: None)
        monkeypatch.setattr(gtn, 'emit_room_game_phase', lambda *args, **kwargs: None)
        monkeypatch.setattr(gtn, '_begin_reality_ban_locked', lambda _: calls.append('reality'))
        monkeypatch.setattr(gtn, '_casual_room_begin_event_select', lambda _: calls.append('event'))

        assert gtn._complete_mod_draw_locked(room) is True
        assert calls == ['event']


def test_ranked_start_game_ignores_forged_deck_mode_flags(monkeypatch):
    room = gtn.GameRoom(97007, ['a', 'b'], None, mode='1v1', match_mode='ranked_1v1')
    room.engine.phase = 'action'
    room.fancy_mode = True
    room.ordered_mode = True
    monkeypatch.setattr(
        gtn,
        '_fancy_start_game',
        lambda _: (_ for _ in ()).throw(AssertionError('天梯不得进入特殊卡组启动')),
    )

    gtn.start_game(room)


def test_ranked_mode_tabs_are_rendered_before_casual_mode_tabs():
    template = (ROOT / 'templates' / 'index.html').read_text(encoding='utf-8')
    ordered_modes = (
        'ranked_1v1',
        'ranked_2v2',
        'casual_1v1',
        'casual_2v2',
    )

    positions = [template.index(f'data-mode="{mode}"') for mode in ordered_modes]
    assert positions == sorted(positions)


def test_new_ranked_era_archives_legacy_rating_without_resetting_it(tmp_path):
    old_path = db.DB_PATH
    db.DB_PATH = str(tmp_path / 'ranked-era.sqlite3')
    try:
        db.init_db()
        user, error = db.create_user('RankedEraUser', 'Aa1!aaaa')
        assert error is None
        with db.get_db_connection() as conn:
            conn.execute(
                '''
                UPDATE users
                SET season_gr = 1375, total_gr = 1420, highest_gr = 1500,
                    season_ranked_games = 31, total_ranked_games = 85,
                    gr_season_id = 'S202608'
                WHERE id = ?
                ''',
                (user['id'],),
            )
            conn.commit()
        season = {
            'id': 'R1-S202609',
            'name': 'R1 · 2026-09',
            'starts_at': '2026-08-31T16:00:00Z',
            'ends_at': '2026-09-30T15:59:59Z',
            'next_starts_at': '2026-09-30T16:00:00Z',
        }
        with patch.object(db, 'current_gr_season', return_value=season):
            db.ensure_current_gr_season([user['id']])
            db.ensure_current_gr_season([user['id']])
        with db.get_db_connection() as conn:
            current = conn.execute('SELECT * FROM users WHERE id = ?', (user['id'],)).fetchone()
            archives = conn.execute(
                'SELECT * FROM gr_rating_archives WHERE user_id = ?',
                (user['id'],),
            ).fetchall()
        assert current['season_gr'] == 1375
        assert current['total_gr'] == 1420
        assert current['season_ranked_games'] == 31
        assert current['total_ranked_games'] == 85
        assert current['highest_gr'] == 1500
        assert current['gr_season_id'] == season['id']
        assert len(archives) == 1
        assert archives[0]['season_gr'] == 1375
        assert archives[0]['total_gr'] == 1420
        assert archives[0]['total_ranked_games'] == 85
    finally:
        db.DB_PATH = old_path


def test_archived_rating_restore_replays_current_era_matches_and_is_idempotent(tmp_path):
    old_path = db.DB_PATH
    db.DB_PATH = str(tmp_path / 'ranked-restore.sqlite3')
    season = {
        'id': 'R1-S202609',
        'name': 'R1 · 2026-09',
        'starts_at': '2026-08-31T16:00:00Z',
        'ends_at': '2026-09-30T15:59:59Z',
        'next_starts_at': '2026-09-30T16:00:00Z',
    }
    try:
        db.init_db()
        user_a, error_a = db.create_user('RestoreA', 'Aa1!aaaa')
        user_b, error_b = db.create_user('RestoreB', 'Aa1!aaaa')
        assert error_a is None and error_b is None
        summary = {
            'mode': '1v1',
            'match_type': 'ranked',
            'match_mode': 'ranked_1v1',
            'player_ids': [user_a['id'], user_b['id']],
            'winner_user_ids': [],
            'winner_index': -1,
            'result': 'draw',
            'valid_for_ranking': True,
            'ended_at': '2026-09-01T01:00:00Z',
        }
        with db.get_db_connection() as conn:
            conn.execute(
                '''
                UPDATE users
                SET season_gr = 1000, total_gr = 1000, highest_gr = 1300,
                    season_ranked_games = 0, total_ranked_games = 0,
                    gr_season_id = ?
                WHERE id IN (?, ?)
                ''',
                (season['id'], user_a['id'], user_b['id']),
            )
            conn.executemany(
                '''
                INSERT INTO gr_rating_archives (
                    user_id, era_id, season_id, season_gr, total_gr, highest_gr,
                    season_ranked_games, total_ranked_games, archived_at
                ) VALUES (?, 'legacy', 'S202608', ?, ?, ?, ?, ?, '2026-09-01T00:00:00Z')
                ''',
                [
                    (user_a['id'], 1100, 1200, 1300, 10, 100),
                    (user_b['id'], 900, 800, 1000, 12, 150),
                ],
            )
            cursor = conn.execute(
                '''
                INSERT INTO matches (
                    mode, started_at, ended_at, duration_seconds,
                    player_names_json, player_ids_json, winner_index, result, summary_json
                ) VALUES ('1v1', '2026-09-01T00:55:00Z', '2026-09-01T01:00:00Z', 300,
                          '[]', ?, -1, 'draw', ?)
                ''',
                (json.dumps(summary['player_ids']), json.dumps(summary)),
            )
            match_id = int(cursor.lastrowid)
            conn.commit()
        with patch.object(db, 'current_gr_season', return_value=season):
            db.apply_gr_match_result(match_id, summary)
            preview = db.restore_legacy_gr_archives(dry_run=True)
            assert preview['dry_run'] is True
            assert preview['archived_users'] == 2
            assert preview['matches_replayed'] == 1
            with db.get_db_connection() as conn:
                untouched = conn.execute(
                    'SELECT season_gr, total_gr FROM users WHERE id = ?',
                    (user_a['id'],),
                ).fetchone()
            assert untouched['season_gr'] == 1000
            assert untouched['total_gr'] == 1000

            applied = db.restore_legacy_gr_archives(dry_run=False)
            assert applied['dry_run'] is False
            first_state = []
            with db.get_db_connection() as conn:
                for uid in (user_a['id'], user_b['id']):
                    first_state.append(dict(conn.execute(
                        '''
                        SELECT season_gr, total_gr, highest_gr,
                               season_ranked_games, total_ranked_games, gr_season_id
                        FROM users WHERE id = ?
                        ''',
                        (uid,),
                    ).fetchone()))
                result_row = conn.execute(
                    'SELECT before_json, after_json FROM gr_match_results WHERE match_id = ?',
                    (match_id,),
                ).fetchone()
                settlement = json.loads(conn.execute(
                    'SELECT result_json FROM gr_match_settlements WHERE match_id = ?',
                    (match_id,),
                ).fetchone()['result_json'])
                stored_summary = json.loads(conn.execute(
                    'SELECT summary_json FROM matches WHERE id = ?',
                    (match_id,),
                ).fetchone()['summary_json'])
            assert first_state[0]['season_ranked_games'] == 11
            assert first_state[0]['total_ranked_games'] == 101
            assert first_state[1]['season_ranked_games'] == 13
            assert first_state[1]['total_ranked_games'] == 151
            assert first_state[0]['gr_season_id'] == season['id']
            assert first_state[0]['season_gr'] < 1100
            assert first_state[0]['total_gr'] < 1200
            assert first_state[1]['season_gr'] > 900
            assert first_state[1]['total_gr'] > 800
            before = json.loads(result_row['before_json'])
            assert before[str(user_a['id'])] == {'season_gr': 1100.0, 'total_gr': 1200.0}
            assert before[str(user_b['id'])] == {'season_gr': 900.0, 'total_gr': 800.0}
            assert settlement == stored_summary['gr_result']
            assert settlement['after'] == json.loads(result_row['after_json'])

            db.restore_legacy_gr_archives(dry_run=False)
            with db.get_db_connection() as conn:
                second_state = [dict(conn.execute(
                    '''
                    SELECT season_gr, total_gr, highest_gr,
                           season_ranked_games, total_ranked_games, gr_season_id
                    FROM users WHERE id = ?
                    ''',
                    (uid,),
                ).fetchone()) for uid in (user_a['id'], user_b['id'])]
            assert second_state == first_state
    finally:
        db.DB_PATH = old_path


def test_ranked_settlement_is_idempotent_and_conflicting_retry_is_rejected(tmp_path):
    old_path = db.DB_PATH
    db.DB_PATH = str(tmp_path / 'ranked-settlement.sqlite3')
    try:
        db.init_db()
        user_a, error_a = db.create_user('RankedSettleA', 'Aa1!aaaa')
        user_b, error_b = db.create_user('RankedSettleB', 'Aa1!aaaa')
        assert error_a is None and error_b is None
        summary = {
            'mode': '1v1',
            'match_type': 'ranked',
            'match_mode': 'ranked_1v1',
            'players': ['RankedSettleA', 'RankedSettleB'],
            'player_ids': [user_a['id'], user_b['id']],
            'winner_user_ids': [user_a['id']],
            'winner_index': 0,
            'result': 'win',
            'valid_for_ranking': True,
            'started_at': '2026-08-31T12:00:00Z',
            'ended_at': '2026-08-31T12:01:00Z',
            'duration_seconds': 60,
        }
        match_id = db.save_match_summary(summary)
        with ThreadPoolExecutor(max_workers=2) as pool:
            first, second = list(pool.map(
                lambda _: db.apply_gr_match_result(match_id, summary),
                range(2),
            ))
        conflict = db.apply_gr_match_result(match_id, {**summary, 'winner_index': 1, 'winner_user_ids': [user_b['id']]})
        assert first['applied'] is True and second['applied'] is True
        assert sorted(bool(item.get('duplicate')) for item in (first, second)) == [False, True]
        assert conflict == {'applied': False, 'reason': 'settlement_conflict'}
        with db.get_db_connection() as conn:
            users = conn.execute(
                'SELECT id, total_ranked_games FROM users WHERE id IN (?, ?) ORDER BY id',
                (user_a['id'], user_b['id']),
            ).fetchall()
            settlements = conn.execute('SELECT * FROM gr_match_settlements').fetchall()
        assert [row['total_ranked_games'] for row in users] == [1, 1]
        assert len(settlements) == 1
    finally:
        db.DB_PATH = old_path


def test_ranked_2v2_settlement_updates_each_account_once(tmp_path):
    old_path = db.DB_PATH
    db.DB_PATH = str(tmp_path / 'ranked-settlement-2v2.sqlite3')
    try:
        db.init_db()
        users = []
        for index in range(4):
            user, error = db.create_user(f'RankedTeam{index}', 'Aa1!aaaa')
            assert error is None
            users.append(user)
        ids = [user['id'] for user in users]
        summary = {
            'mode': '2v2',
            'match_type': 'ranked',
            'match_mode': 'ranked_2v2',
            'players': [user['username'] for user in users],
            'player_ids': ids,
            'winner_user_ids': ids[:2],
            'winner_index': 0,
            'result': 'win',
            'valid_for_ranking': True,
            'started_at': '2026-09-01T00:00:00Z',
            'ended_at': '2026-09-01T00:01:00Z',
            'duration_seconds': 60,
        }
        match_id = db.save_match_summary(summary)
        first = db.apply_gr_match_result(match_id, summary)
        duplicate = db.apply_gr_match_result(match_id, summary)
        assert first['applied'] is True
        assert duplicate['duplicate'] is True
        with db.get_db_connection() as conn:
            rows = conn.execute(
                f"SELECT total_ranked_games FROM users WHERE id IN ({','.join(['?'] * 4)})",
                ids,
            ).fetchall()
        assert [row['total_ranked_games'] for row in rows] == [1, 1, 1, 1]
    finally:
        db.DB_PATH = old_path
