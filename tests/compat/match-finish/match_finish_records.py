"""Stable, read-only observations of the synthetic match's real receipts and replay."""

from contextlib import closing, contextmanager
from hashlib import sha256
import json
from pathlib import Path
import sqlite3
import zlib


ACCOUNT = ('id', 'games_played', 'wins', 'losses', 'draws', 'play_seconds',
           'thorn_dew_free', 'thorn_dew_paid', 'total_gr', 'season_gr',
           'total_ranked_games', 'season_ranked_games')
RESULT = ('mode', 'match_type', 'match_mode', 'ranked', 'players', 'player_ids',
          'winner_name', 'winner_index', 'winner_user_ids', 'result', 'rounds', 'phase',
          'mod_source', 'mod_hash', 'valid_for_stats', 'valid_for_ranking',
          'ranking_invalid_reason', 'ended_by_surrender', 'valid_action_counts_by_side')
TABLES = ('matches', 'match_replays', 'pvp_reward_settlements')


def subset(row, keys):
    return {key: row[key] for key in keys}


@contextmanager
def read_connection(path):
    # Path is the absolute, guarded, synthetic SQLite path. query_only also
    # prevents application-level writes by the observer on this connection.
    assert Path(path).is_file(), path
    with closing(sqlite3.connect(path)) as connection:
        connection.execute('PRAGMA query_only = ON')
        connection.row_factory = sqlite3.Row
        yield connection


def rows(conn, sql, params=()):
    return [dict(row) for row in conn.execute(sql, params)]


def accounts(conn, ids):
    result = rows(conn, f"SELECT {', '.join(ACCOUNT)} FROM users WHERE id IN (?,?) ORDER BY id", ids)
    assert [row['id'] for row in result] == ids
    return result


def before_match(db_path, ids):
    with read_connection(db_path) as conn:
        assert all(conn.execute(f'SELECT COUNT(*) FROM {table}').fetchone()[0] == 0 for table in TABLES)
        last_id = conn.execute('SELECT COALESCE(MAX(id), 0) FROM user_currency_transactions').fetchone()[0]
        return accounts(conn, ids), last_id


def persisted(db_path, prior, summary):
    prior_accounts, last_tx_id = prior
    match_id, replay_id = summary['match_id'], summary['replay_id']
    ids = summary['player_ids']
    winner, duration = summary['winner_index'], summary['duration_seconds']
    with read_connection(db_path) as conn:
        assert all(conn.execute(f'SELECT COUNT(*) FROM {table}').fetchone()[0] == 1 for table in TABLES)
        match, = rows(conn, 'SELECT * FROM matches WHERE id = ?', (match_id,))
        saved_summary = json.loads(match.pop('summary_json'))
        assert subset(saved_summary, RESULT) == subset(summary, RESULT)
        assert json.loads(match.pop('player_ids_json')) == ids
        assert json.loads(match.pop('player_names_json')) == summary['players']
        assert subset(match, ('started_at', 'ended_at', 'duration_seconds')) == subset(
            summary, ('started_at', 'ended_at', 'duration_seconds'))
        match_cols = ('mode', 'winner_name', 'winner_index', 'rounds', 'mod_source', 'mod_hash', 'result')
        assert subset(match, match_cols) == subset(summary, match_cols)
        participants = rows(conn, 'SELECT user_id FROM match_participants WHERE match_id = ? ORDER BY user_id', (match_id,))
        assert [row['user_id'] for row in participants] == ids

        settlement, = rows(conn, '''SELECT settlement_key, result_json FROM pvp_reward_settlements
                                    WHERE match_id = ?''', (match_id,))
        reward = json.loads(settlement['result_json'])
        assert reward == summary['thorn_dew_result'] and not reward['skipped']
        result_rows = rows(conn, '''SELECT user_id, opponent_ids_json, amount, outcome FROM pvp_reward_participants
                                    WHERE settlement_key = ? ORDER BY user_id''', (settlement['settlement_key'],))
        ledger = rows(conn, '''SELECT user_id, currency, source_type, source_id, free_delta, paid_delta,
                                      balance_free_after, balance_paid_after
                               FROM user_currency_transactions
                               WHERE id > ? AND user_id IN (?,?) ORDER BY id''', (last_tx_id, *ids))
        tx = [row for row in ledger if row['source_type'] == 'match_reward']
        assert [row['user_id'] for row in result_rows] == sorted(row['user_id'] for row in tx) == ids
        tx_by_user = {row['user_id']: row for row in tx}
        awards = {row['user_id']: row['amount'] for row in reward['awarded']}
        assert set(awards) == set(ids) and all(amount > 0 for amount in awards.values()), reward
        current = accounts(conn, ids)
        changes = []
        for seat, (start, end, settlement_row) in enumerate(zip(prior_accounts, current, result_rows, strict=True)):
            uid = ids[seat]
            receipt = tx_by_user[uid]
            won = seat == winner
            assert settlement_row['outcome'] == ('win' if won else 'loss')
            assert json.loads(settlement_row.pop('opponent_ids_json')) == [ids[1 - seat]]
            assert receipt['currency'] == 'thorn_dew' and receipt['source_id'] == f'match:{match_id}:u:{uid}:pvp-v1'
            assert awards[uid] == settlement_row['amount'] == receipt['free_delta']
            # Legitimate achievements can credit extra free dew before or after
            # the match receipt. Reconcile the entire observed ledger.
            free, paid = start['thorn_dew_free'], start['thorn_dew_paid']
            for entry in (row for row in ledger if row['user_id'] == uid):
                assert entry['currency'] == 'thorn_dew' and entry['paid_delta'] == 0, entry
                free += entry['free_delta']
                paid += entry['paid_delta']
                assert (free, paid) == (entry['balance_free_after'], entry['balance_paid_after']), entry
            assert (free, paid) == (end['thorn_dew_free'], end['thorn_dew_paid'])
            assert end['play_seconds'] - start['play_seconds'] == duration
            delta = {key: end[key] - start[key] for key in ACCOUNT if key not in {'id', 'play_seconds'}}
            assert subset(delta, ('games_played', 'wins', 'losses', 'draws')) == {
                'games_played': 1, 'wins': int(won), 'losses': int(not won), 'draws': 0}
            assert all(delta[key] == 0 for key in ('total_gr', 'season_gr', 'total_ranked_games', 'season_ranked_games'))
            changes.append({'user_id': uid, 'delta': delta, 'play_seconds_matches_duration': True})
        economy_accounts = rows(conn, '''SELECT user_id, valid_games, win_streak FROM pvp_economy_accounts
                                         WHERE user_id IN (?,?) ORDER BY user_id''', ids)
        assert economy_accounts == [{'user_id': uid, 'valid_games': 1, 'win_streak': int(i == winner)}
                                    for i, uid in enumerate(ids)]
        gr_rows = {table: conn.execute(f'SELECT COUNT(*) FROM {table} WHERE match_id = ?', (match_id,)).fetchone()[0]
                   for table in ('gr_match_results', 'gr_match_settlements')}
        assert not any(gr_rows.values()) and summary['gr_result'] == {'applied': False, 'reason': 'casual_match'}

        replay, = rows(conn, 'SELECT * FROM match_replays WHERE id = ? AND match_id = ?', (replay_id, match_id))
        deps = rows(conn, '''SELECT dep_type, dep_hash FROM replay_dependencies WHERE replay_id = ?
                             ORDER BY dep_type, dep_hash''', (replay_id,))
        assert [item['dep_type'] for item in deps] == ['card_defs']
        card_snapshot, = rows(conn, '''SELECT game_version, json_size, json_blob FROM replay_card_def_snapshots
                                        WHERE sha256 = ?''', (deps[0]['dep_hash'],))
        assert len(card_snapshot['json_blob']) == card_snapshot['json_size']
        assert sha256(card_snapshot['json_blob']).hexdigest() == deps[0]['dep_hash']
    assert replay['duration_ms'] == 1000 * duration and replay['round_num'] == summary['rounds']
    assert json.loads(replay['player_names_json']) == summary['players']
    assert subset(replay, ('mode', 'winner_name', 'winner_index', 'mod_source', 'mod_hash')) == subset(
        match, ('mode', 'winner_name', 'winner_index', 'mod_source', 'mod_hash'))
    blob_root = Path(db_path).parent / 'replay'
    blob_path = (blob_root / (replay['replay_blob_path'] or '')).resolve()
    assert blob_path.is_relative_to(blob_root.resolve()) and blob_path.is_file() and not replay['replay_blob']
    blob = blob_path.read_bytes()
    raw = zlib.decompress(blob)
    assert len(blob) == replay['replay_size'] and sha256(raw).hexdigest() == replay['replay_sha256']
    saved_replay = json.loads(raw)
    assert saved_replay['version'] == replay['replay_version']
    assert not saved_replay['meta']['truncated']
    assert saved_replay['rules']['game_version'] == card_snapshot['game_version']
    evidence = {
        'match': {'id': match_id, 'summary': subset(saved_summary, RESULT), 'participants': ids},
        'deltas': changes, 'economy_accounts': economy_accounts, 'reward_participants': result_rows,
        'new_currency_transactions': ledger, 'gr_rows': gr_rows, 'gr_result': summary['gr_result'],
        # The full receipt, including XP, was checked against the live summary
        # above. XP amounts depend on actual wall-clock duration.
        'settlement': subset(reward, ('awarded', 'leisure_ticket_awarded', 'skipped')),
        'replay_dependencies': deps,
    }
    return evidence, replay, blob, saved_replay


def action_projection(action):
    result = subset(action, ('i', 'seq', 'type', 'actor', 'phase', 'round', 'current_player'))
    payload = action['payload']
    for key in ('def_id', 'target_player_id', 'winner_name', 'winner_index', 'result', 'auto'):
        if key in payload and isinstance(payload[key], (str, int, bool, type(None))):
            result[key] = payload[key]
    return result


def participant_replay(http, read_json, summary, terminal_board, applied, row, blob, saved):
    match_id, replay_id = summary['match_id'], summary['replay_id']
    headers = {'base_url': 'http://127.0.0.1'}
    ref = f"{row['replay_prefix']}-{replay_id}"
    expected = {'id': replay_id, 'match_id': match_id, 'players': summary['players'],
                'mode': summary['mode'], 'winner_name': summary['winner_name'],
                'winner_index': summary['winner_index'], 'round_num': summary['rounds'],
                'replay_prefix': row['replay_prefix'], 'replay_ref': ref,
                'mod_source': row['mod_source'], 'mod_hash': row['mod_hash']}
    lists = []
    for client in http:
        response = read_json(client.get('/api/replays?scope=mine', **headers))
        listed, = response['items']
        assert subset(listed, expected) == expected and listed['replay_size'] == len(blob)
        lists.append(subset(listed, expected))
    path = f'/api/replays/{ref}'
    detail = read_json(http[0].get(path, **headers))['replay']
    assert detail == listed and detail['duration_ms'] == row['duration_ms']
    timeline = read_json(http[0].get(path + '/timeline', **headers))
    frames = timeline['timeline']
    assert timeline['total_frames'] == len(frames) and not timeline['has_more'] and not timeline['mismatches']
    assert timeline['replay']['replay_ref'] == ref and timeline['replay']['id'] == replay_id
    assert timeline['replay']['meta'] == saved['meta'] and timeline['replay']['rules'] == saved['rules']
    meta_keys = ('match_id', 'mode', 'players', 'winner_name', 'winner_index', 'round_num', 'result', 'mod_source', 'mod_hash')
    assert subset(saved['meta'], meta_keys) == {**subset(expected, [key for key in meta_keys if key != 'result']),
                                               'result': summary['result']}
    assert saved['meta']['duration_ms'] == row['duration_ms']
    assert frames[0]['phase'] == 'setup_summary' and frames[-1]['phase'] == 'game_over'
    state = frames[-1]['state']
    assert state['game_over'] and state['winner'] == terminal_board['winner']
    assert state['round_num'] == terminal_board['round_num']
    health = [player['health'] for player in state['perspectives'][0]['spectate_players']]
    assert health == terminal_board['health']
    raw_actions = [action_projection(a) for a in saved['actions']]
    timeline_actions = [action_projection(frame['action']) for frame in frames if 'action' in frame]
    assert raw_actions[-1] == timeline_actions[-1]
    game_over = raw_actions[-1]
    assert game_over['type'] == 'game_over' and game_over['winner_index'] == terminal_board['winner']
    actual_plays = [(a['type'], a['actor'], a.get('def_id')) for a in timeline_actions
                    if a['type'] in {'end_turn', 'play_card'}]
    assert actual_plays == [(a['event'], a['actor'], a.get('card')) for a in applied]

    download = http[0].get(path + '/download', **headers)
    assert download.status_code == 200 and download.mimetype == 'application/vnd.gtn.replay'
    payload = download.data
    magic = b'GTNRPL1\n'
    assert payload.startswith(magic)
    start = len(magic) + 4
    end = start + int.from_bytes(payload[len(magic):start], 'big')
    manifest = json.loads(payload[start:end])
    assert manifest['replay_sha256'] == download.headers['X-GTN-Replay-SHA256'] == row['replay_sha256']
    assert manifest['replay_size'] == len(blob) and payload[end:] == blob
    assert subset(manifest, ('match_id', 'replay_id', 'replay_ref', 'replay_version')) == {
        'match_id': match_id, 'replay_id': replay_id, 'replay_ref': ref, 'replay_version': saved['version']}
    return {'mine_both_seats': lists, 'detail': subset(detail, expected), 'rules': saved['rules'],
            'storage': 'external-zlib', 'blob_integrity': True,
            'download': subset(manifest, ('format', 'format_version', 'encoding', 'replay_version')),
            'frames': [[frame['i'], frame['phase'], frame['round']] for frame in frames],
            'replay_action_order': raw_actions, 'timeline_terminal_health': health}
