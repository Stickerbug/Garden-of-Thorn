"""Compare a legitimate casual match finish in two isolated real app processes."""

from __future__ import annotations

import argparse
from collections import Counter
from contextlib import redirect_stdout
import hashlib
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile


HERE = Path(__file__).resolve().parent
CANDIDATE = HERE.parents[2]
sys.dont_write_bytecode = True
sys.path.insert(0, str(HERE.parent / 'host'))
# Import the shared host support under a distinct name: this script is also compare.py.
import match_wire as host  # noqa: E402
from compare import PIN, check_oracle, configure, install_audit  # noqa: E402

URL = 'http://127.0.0.1'
NAMES = ('FinishAmber', 'FinishViolet')
PASSWORD = 'SyntheticFinishOnly-17!'
OPENING_PREFERENCE = ('10', '7', '6', '4', '1')  # Built-in events with no setup prompt.
# Prefer ordinary energy-cost damage; unplayable magic cards can fill every
# hand slot and burn the arrival of usable attacks. All choices are public.
ATTACKS = ('Stinger', 'Wing', 'Sand', 'Bone', 'Triangle', 'Fang', 'Basic', 'Light', 'MagicStinger', 'MagicBone')
SUPPORT = ('ManaOrb', 'MagicLeaf', 'MagicYucca', 'GoldenLeaf', 'Leaf', 'Battery', 'Disc', 'Fries', 'Rose', 'Coffee')
DRAFT_PRIORITY = ATTACKS[:-2] + SUPPORT + ATTACKS[-2:]


def fields(mapping, *keys):
    return {key: mapping[key] for key in keys}


def read_json(response):
    assert response.status_code == 200, (response.status_code, response.get_data(as_text=True)[:300])
    data = response.get_json()
    assert data['success'], data
    return data


class MatchClients:
    def __init__(self, svc, sockets):
        self.svc = svc
        self.sockets = sockets
        self.pending = [[], []]

    def collect(self):
        for seat, client in enumerate(self.sockets):
            for packet in client.get_received():
                name = packet['name']
                if name in {'server_error', 'login_fail', 'action_rejected', 'soft_reject'}:
                    raise AssertionError((seat, name, packet['args']))
                self.pending[seat].append(packet)

    def wait(self, seat, event, predicate=lambda _: True, timeout=7):
        import time

        until = time.monotonic() + timeout
        while True:
            self.collect()
            queue = self.pending[seat]
            for i, packet in enumerate(queue):
                if packet['name'] == event and predicate(packet['args'][0]):
                    del queue[:i + 1]
                    return packet['args'][0]
            if time.monotonic() >= until:
                trail = [(packet['name'], fields(packet['args'][0], 'phase', 'current_player')
                          if packet['name'] == 'state_update' else None) for packet in queue[-12:]]
                raise AssertionError(f'seat {seat} timed out waiting for {event}; recent {trail}')
            self.svc.socketio.sleep(0.01)

    def both_states(self, predicate):
        return [self.wait(seat, 'state_update', predicate) for seat in (0, 1)]

    def emit(self, seat, name, **data):
        self.sockets[seat].emit(name, data)


def visible_board(state):
    players = {state['your_id']: state['you'], 1 - state['your_id']: state['opponent']}
    return {**fields(state, 'phase', 'round_num', 'current_player', 'game_over', 'winner'),
            'health': [players[i]['health'] for i in (0, 1)],
            'elixir': [players[i]['elixir'] for i in (0, 1)],
            'magic': [players[i]['magic'] for i in (0, 1)]}


def official_room(svc, db):
    import random

    http, sockets, ids = [], [], []
    for name in NAMES:
        user, error = db.create_user(name, PASSWORD)
        assert not error, error
        ids.append(user['id'])
        client = svc.app.test_client()
        read_json(client.post('/api/auth/login', base_url=URL, json={'username': name, 'password': PASSWORD}))
        socket = svc.socketio.test_client(svc.app, flask_test_client=client, headers={'Host': '127.0.0.1', 'Origin': URL})
        assert socket.is_connected(), 'Socket.IO connect rejected'
        http.append(client)
        sockets.append(socket)
    wire = MatchClients(svc, sockets)
    logins = []
    for seat, name in enumerate(NAMES):
        wire.emit(seat, 'login', account_login=True, match_mode='casual_1v1')
        payload = wire.wait(seat, 'login_ok')
        assert payload['authenticated'] and payload['nickname'] == name
        assert payload['match_mode'] == 'casual_1v1' and not payload.get('is_admin_player')
        logins.append(payload)

    random.seed(7313)
    wire.emit(0, 'invite', target_sid=logins[1]['sid'])
    prompt = wire.wait(0, 'invite_confirm_required')
    assert prompt['target_sid'] == logins[1]['sid'] and prompt['match_mode'] == 'casual_1v1'
    wire.emit(0, 'invite', target_sid=prompt['target_sid'], confirmed=True)
    invite = wire.wait(1, 'invite_received')
    assert invite['inviter_sid'] == logins[0]['sid'] and invite['match_mode'] == 'casual_1v1'
    wire.emit(1, 'accept_invite', inviter_sid=invite['inviter_sid'])
    openings = [wire.wait(i, 'event_select') for i in (0, 1)]
    context = fields(openings[0], 'room_id', 'match_key')
    assert all(fields(p, *context) == context for p in openings), openings
    assert [p['your_id'] for p in openings] == [0, 1]
    assert openings[0]['player_names'] == list(NAMES)
    room = svc.rooms[context['room_id']]
    assert room.match_mode == 'casual_1v1' and type(room) is svc.GameRoom and room.player_sids == [p['sid'] for p in logins]
    assert room.engine.phase == 'event_select' and not room.engine.game_over

    chosen = []
    for i, opening in enumerate(openings):
        offered = [str(item['id']) for item in opening['events']]
        event_id = next((key for key in OPENING_PREFERENCE if key in offered), None)
        assert event_id is not None, (i, offered)
        wire.emit(i, 'select_opening_event', event_id=event_id)
        chosen.append(event_id)
    drafts = [[], []]
    for i in (0, 1):
        wire.emit(i, 'confirm_opening_reveal')
        offer = wire.wait(i, 'draft_state')
        total = offer['total_rounds']
        for n in range(1, total + 1):
            assert offer['round'] == n and offer['picks'] == drafts[i], offer
            offered = [card['def_id'] for card in offer['options']]
            selected = next((key for key in DRAFT_PRIORITY if key in offered), offered[0])
            wire.emit(i, 'draft_pick', def_id=selected)
            drafts[i].append(selected)
            if n < total:
                offer = wire.wait(i, 'draft_state', lambda p: p['round'] == n + 1)
    mulligans = wire.both_states(lambda p: p['phase'] == 'mulligan')
    assert all(len(p['you']['hand']) > 0 for p in mulligans)
    for i in (0, 1):
        wire.emit(i, 'mulligan_submit', **context, instance_ids=[])
    states = wire.both_states(lambda p: p['phase'] == 'action')
    assert all(p['your_id'] == i and fields(p, *context) == context for i, p in enumerate(states))
    assert states[0]['round_num'] == 1
    return wire, http, ids, context, chosen, drafts, states


def play_to_finish(svc, wire, context, states):
    import time
    from cards import CardInstance

    start = visible_board(states[0])
    assert start == visible_board(states[1]) and start['health'] == [100, 100], start
    # No clock stubs or eligibility overrides. Wait out the real floor while
    # still well within an ordinary first action window.
    room = svc.rooms[context['room_id']]
    assert svc.RANKING_MIN_DURATION_SECONDS == 20 and room.started_at is not None
    svc.socketio.sleep(max(0, room.started_at + 20.25 - time.time()))
    actions = []
    for _ in range(38):
        svc.socketio.sleep(0.2)
        actor = states[0]['current_player']
        assert actor in (0, 1) and states[actor]['phase'] == 'action'
        before = visible_board(states[actor])
        assert before == visible_board(states[1 - actor])
        visible_hand = states[actor]['you']['hand']
        # The socket carries card-instance fields, not the already calculated costs.
        # Use the shipped CardInstance only for the cost of each visible instance.
        legal = {c.def_id: c for c in map(CardInstance.from_dict, visible_hand)
                 if c.cost_e <= states[actor]['you']['elixir'] and c.cost_m <= states[actor]['you']['magic']}
        attack = next((legal[key] for key in ATTACKS if key in legal), None)
        card = attack or next((legal[key] for key in SUPPORT if key in legal), None)
        if not card:
            wire.emit(actor, 'end_turn', **context)
            states = wire.both_states(lambda p: p['game_over'] or p['current_player'] != actor)
            actions.append({'event': 'end_turn', 'actor': actor, 'board': visible_board(states[actor])})
            assert not states[actor]['game_over'], 'wanted a lethal card, not a round-end death'
            continue
        target = 1 - actor if attack else actor
        wire.collect()
        wire.pending = [[], []]  # Ignore already observed broadcasts, not new action errors.
        wire.emit(actor, 'play_card', **context, card_instance_id=card.instance_id, target_player_id=target)
        states = wire.both_states(lambda p: p['game_over'] or p['pending_response']
                                  or (p['phase'] == 'action' and (p['your_id'] != actor or all(
                                      c['instance_id'] != card.instance_id for c in p['you']['hand']))))
        pending = states[1 - actor]['pending_response']
        if pending:
            # Some response windows keep phase == action while still blocking play.
            assert pending['player_id'] == actor
            if not pending.get('forced_wait'):
                wire.emit(1 - actor, 'response', **context, card_instance_id=None)
            states = wire.both_states(lambda p: not p['pending_response'] and p['phase'] in ('action', 'game_over'))
        assert not any(p['pending_response'] for p in states)
        after = visible_board(states[actor])
        assert after == visible_board(states[1 - actor])
        if attack:
            assert before['health'][target] > after['health'][target]
        actions.append({'event': 'play_card', 'actor': actor, 'card': card.def_id, 'board': after})
        if after['game_over']:
            assert attack and target == 1 - actor, 'expected a confirmed attack on the opponent'
            assert after['phase'] == 'game_over' and after['winner'] == actor
            assert after['health'][1 - actor] <= 0 < after['health'][actor]
            return start, actions, states
    raise AssertionError(('no legal lethal play in the bounded fixture',
                          [step for step in actions if step['event'] == 'play_card'],
                          [visible_board(p) for p in states],
                          [[c['def_id'] for c in p['you']['hand']] for p in states]))


def run_case(svc, db):
    from match_finish_records import before_match, participant_replay, persisted

    wire, http, ids, context, chosen, drafts, start = official_room(svc, db)
    prior = before_match(db.DB_PATH, ids)
    before, actions, terminal = play_to_finish(svc, wire, context, start)
    summary = terminal[0]['match_summary']
    assert terminal[1]['match_summary'] == summary
    assert summary['valid_for_stats'] and not summary['valid_for_ranking']
    assert summary['ranking_invalid_reason'] == 'casual_match' and not summary['ended_by_surrender']
    assert summary['players'] == list(NAMES) and summary['player_ids'] == ids
    assert summary['duration_seconds'] >= 20 and min(summary['valid_action_counts_by_side']) >= 1
    assert summary['result'] == 'win' and summary['winner_index'] == terminal[0]['winner']
    print(f'legal finish: {len(actions)} actions, winner={summary["winner_index"]}, '
          f'rounds={summary["rounds"]}, ids={summary["match_id"]}/{summary["replay_id"]}', file=sys.stderr)
    records, replay_row, blob, saved = persisted(db.DB_PATH, prior, summary)
    replay = participant_replay(http, read_json, summary, visible_board(terminal[0]), actions, replay_row, blob, saved)
    return {'opening_event_ids': chosen, 'drafts': drafts, 'initial_board': before, 'actions': actions,
            'terminal': [visible_board(p) for p in terminal], 'records': records, 'replay': replay, 'summary': fields(
                summary, 'mode', 'match_type', 'match_mode', 'match_id', 'replay_id', 'players', 'player_ids',
                'winner_index', 'winner_name', 'result', 'rounds', 'valid_for_stats', 'valid_for_ranking',
                'ranking_invalid_reason', 'ended_by_surrender', 'valid_action_counts_by_side')}


def worker(tree, base):
    base = base.resolve()
    configure(base, False)
    os.environ['GTN_INSTANCE_ID'] = 'synthetic-match-finish'
    install_audit(base)
    sys.path.insert(0, str(tree))
    with redirect_stdout(sys.stderr):
        import eventlet

        eventlet.monkey_patch()
        import mod_loader

        mod_loader.STATIC_MOD_ASSET_DIR = str(base / 'mod-card-art')
        import app as svc
        import db

        assert Path(svc.__file__).resolve().parent == tree and svc.DB_AVAILABLE
        assert Path(db.DB_PATH).resolve() == base / 'synthetic.sqlite'
        assert any((base / 'mod-card-art').glob('*.svg')), 'asset extraction must use the temp cache'
        assert svc.socketio.async_mode == 'eventlet'
        result = run_case(svc, db)
    print(json.dumps(result, ensure_ascii=False, sort_keys=True))


def child(tree):
    keep = {'PATH', 'SYSTEMROOT', 'WINDIR', 'SYSTEMDRIVE', 'COMSPEC', 'PATHEXT', 'TEMP', 'TMP'}
    env = {key: val for key, val in os.environ.items() if key.upper() in keep}
    env.update(PYTHONHASHSEED='0', PYTHONUTF8='1', PYTHONDONTWRITEBYTECODE='1', PYTHONNOUSERSITE='1')
    with tempfile.TemporaryDirectory(prefix='gtn-match-finish-') as directory:
        proc = subprocess.run((sys.executable, '-B', str(Path(__file__).resolve()), '--worker', str(tree)),
                              cwd=directory, env=env, encoding='utf-8', capture_output=True, timeout=150)
    if proc.returncode:
        raise RuntimeError(f'{tree.name}: exit {proc.returncode}\n{proc.stderr[-10000:]}')
    return json.loads(proc.stdout)


def result_summary(trace):
    match, records, replay = (trace[key] for key in ('summary', 'records', 'replay'))
    return {
        'match': {**fields(match, 'match_id', 'match_mode', 'rounds', 'winner_index', 'valid_for_stats',
                           'valid_for_ranking', 'ranking_invalid_reason', 'valid_action_counts_by_side'),
                  'terminal_notices': len(trace['terminal']), 'initial_health': trace['initial_board']['health'],
                  'final_health': trace['terminal'][0]['health'], 'lethal_card': trace['actions'][-1]['card'],
                  'commands': dict(Counter(action['event'] for action in trace['actions']))},
        'ledger': {'participants': records['match']['participants'], 'account_deltas': records['deltas'],
                   'gr_rows': records['gr_rows'], 'transactions': records['new_currency_transactions']},
        'replay': {**fields(replay, 'rules', 'download', 'storage', 'blob_integrity'),
                   'replay_id': match['replay_id'], 'ref': replay['detail']['replay_ref'],
                   'frames': len(replay['frames']), 'actions': len(replay['replay_action_order'])},
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--oracle', type=Path, default=CANDIDATE.parent / 'GTN-audit-source')
    parser.add_argument('--candidate', type=Path, default=CANDIDATE)
    parser.add_argument('--aa', action='store_true', help='also repeat the frozen oracle in a third process')
    parser.add_argument('--trace', action='store_true', help='include the normalized ordered trace in the output')
    args = parser.parse_args()
    old, new = args.oracle.resolve(), args.candidate.resolve()
    assert old != new, 'need separate worktrees'
    check_oracle(old)
    baseline = child(old)
    print('oracle: finished', file=sys.stderr, flush=True)
    comparisons = [('oracle_repeat', old), ('candidate', new)] if args.aa else [('candidate', new)]
    for label, tree in comparisons:
        difference = host.first_diff(baseline, child(tree))
        assert difference is None, f'{label} ({tree.name}): {difference}'
        print(f'{label}: equal', file=sys.stderr, flush=True)
    check_oracle(old)
    canonical = json.dumps(baseline, sort_keys=True, ensure_ascii=False, separators=(',', ':')).encode('utf-8')
    output = {'oracle': PIN, 'aa': args.aa, 'trace_sha256': hashlib.sha256(canonical).hexdigest(),
              'equal': True, **result_summary(baseline)}
    if args.trace:
        output['trace'] = baseline
    print(json.dumps(output, indent=2, sort_keys=True))


if __name__ == '__main__':
    if len(sys.argv) == 3 and sys.argv[1] == '--worker':
        worker(Path(sys.argv[2]), Path.cwd())
    else:
        main()
