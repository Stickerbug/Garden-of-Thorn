"""Run deterministic live recording hooks on separate, fenced oracle and candidate hosts."""
from __future__ import annotations

import argparse
from contextlib import redirect_stdout
from copy import deepcopy
from hashlib import sha256
from importlib import import_module
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
from types import SimpleNamespace
from unittest.mock import Mock, patch

HERE = Path(__file__).resolve().parent
CANDIDATE = HERE.parents[2]
sys.path.insert(0, str(HERE.parent / 'host'))
from compare import PIN, check_oracle, configure, install_audit, load_replay_module
sys.path.pop(0)


class Seat:
    def __init__(self, index):
        self.index = index

    def to_dict(self, *, include_private):
        assert include_private is True
        return {'hand': [{'def_id': f'fixture:card{self.index}'}], 'deck': [], 'health': 30 - self.index}


def exercise_mode(svc, training, replay_core, mode, seat_count):
    room = svc.GameRoom(701, [f'fixture-{i}' for i in range(seat_count)], None,
                        mode=mode, match_mode=f'ranked_{mode}')
    room.created_at = 1024.0  # stable room_match_key on both hosts
    projected = {'your_id': 0, 'board': {'tokens': [1, 2], 'removed': '旧'}, 'log': ['fixture log']}
    room.engine = SimpleNamespace(
        phase='draft', round_num=1, current_player=0, game_over=False, winner=None, winning_team=None,
        player_names=[f'Fixture {i}' for i in range(seat_count)],
        players=[Seat(i) for i in range(seat_count)],
        get_public_state=lambda perspective: deepcopy(projected),
        _redact_error_cards_from_payload=lambda payload: svc.GameEngine._redact_error_cards_from_payload(
            room.engine, payload,
        ),
    )
    now = [1024.0]
    clock = Mock(side_effect=lambda: now[0])
    trace = []
    real_project = svc.build_spectate_state
    real_history = svc.append_ai_training_public_history

    def project(target, *, perspective):
        assert target is room
        trace.append(['projection', perspective])
        return real_project(target, perspective=perspective)

    def history(target, actor, kind, payload, *, ai_decision):
        assert target is room and target._replay_actions[-1]['type'] == kind
        trace.append(['history', target._replay_actions[-1]['seq'], actor, kind, payload, ai_decision])
        real_history(target, actor, kind, payload, ai_decision=ai_decision)

    decision = {'observation': {'seat': 0}, 'selected_action': {'kind': 'end_turn', 'payload': {}}}
    with (patch.object(svc, 'time', SimpleNamespace(time=clock)),
          patch.object(svc, 'build_spectate_state', project),
          patch.object(svc, 'append_ai_training_public_history', history),
          patch.object(training, 'CAPTURE_ENABLED', True), patch.object(training, 'CAPTURE_MATCH_RATE', 1.0)):
        svc.reset_room_replay(room)
        now[0] += 0.125
        svc.record_room_replay_action(room, 'draft_pick', 0, {'def_id': 'fixture:card0'})
        first = room._replay_keyframes[0]
        assert first['seq'] == 0 and first['label'] == 'initial' and first['t'] == 125
        perspective = first['state']['perspectives'][0]
        assert perspective['replay_mode'] and perspective['spectating']
        assert all(key not in perspective for key in ('you', 'opponent', 'opponent2', 'teammate', 'room_chat_history'))
        assert len(perspective['spectate_players']) == seat_count
        assert perspective['spectate_players'][0]['hand'] == [{'def_id': 'fixture:card0'}]
        assert room._replay_actions[0]['state'] == {'delta': True, 'patch': {'$dict': {}}}

        room.engine.phase = 'action'
        room.engine.current_player = 1
        now[0] += 0.125
        svc.record_room_replay_action(room, 'end_turn', 0, {'auto': False}, ai_decision=decision)
        assert room._replay_actions[-1]['state']['phase'] == 'action'  # setup -> play forces full
        assert room._replay_actions[-1]['ai_decision'] == decision
        assert room._replay_actions[-1]['payload'] == {'auto': False}

        projected['board'] = {'tokens': [1, 3]}
        svc.record_room_replay_action(room, 'v2_ui_response', 1, {'choice_type': 'fixture', 'result': {'success': True}})
        projected['board']['tokens'].append(4)
        svc.record_room_replay_action(room, 'response', 0, {'target_player_id': 1})
        svc.record_room_replay_action(room, 'end_turn', 1, {'auto': True})  # exceeds the action cap
        for _ in range(16):  # sequence 5 through 20, even though the action stream is capped
            svc.record_room_replay_keyframe(room, 'state')

        replay = svc.room_replay_data(room)
        records = sorted(replay['keyframes'] + replay['actions'], key=lambda row: row['seq'])
        assert [row['seq'] for row in records] == list(range(21))
        assert [row['seq'] for row in records if not row['state'].get('delta')] == [0, 2, 20]
        assert replay['truncated'] is True and replay['max_actions'] == len(replay['actions']) == 4
        assert replay['full_state_frames'] == 3
        assert replay['state_bytes'] == sum(len(json.dumps(row['state'], ensure_ascii=False).encode()) for row in records)
        assert replay['match_mode'] == f'ranked_{mode}' and replay['ranked'] is True
        assert [row[1] for row in trace if row[0] == 'history'] == [1, 2, 3, 4]
        public_history = getattr(room, '_ai_training_public_history', [])
        assert [row['kind'] for row in public_history] == (['end_turn', 'v2_ui_response', 'respond'] if mode == '1v1' else [])
        assert replay['ai_training_capture']['selected'] is (mode == '1v1')

        timeline = replay_core._build_timeline_from_replay(replay)
        assert timeline[-1]['state']['perspectives'][0]['board'] == {'tokens': [1, 3, 4]}
        room._history_recorded = True
        svc.record_room_replay_action(room, 'end_turn', 1)
        svc.record_room_replay_keyframe(room, 'ignored')
        assert room._replay_frame_seq == 21 and svc.room_replay_data(room) == replay
        assert len(trace) == 25  # 21 projections + four history callbacks
        # Reset, then elapsed + the legacy disconnect projection clock read per frame.
        assert clock.call_count == 43, clock.call_count
        room._ai_training_enabled_mod_filenames = ('Fixture.json',)
        svc.reset_room_replay(room)
        for key in ('selected', 'stats'):
            assert not hasattr(room, f'_ai_training_capture_{key}')
        assert not hasattr(room, '_ai_training_enabled_mod_filenames')
        assert not hasattr(room, '_ai_training_public_history')
        cleared = svc.room_replay_data(room)
        assert not cleared['actions'] and not cleared['keyframes'] and not cleared['truncated']
        assert cleared['full_state_frames'] == cleared['state_bytes'] == 0
    return {'replay': replay, 'timeline': timeline, 'trace': trace, 'public_history': public_history, 'reset': cleared}


def exercise_failure_boundaries(svc):
    clock = Mock(side_effect=[12.0, 12.5, 13.0])
    room = SimpleNamespace(engine=SimpleNamespace(phase='action', round_num=1), created_at=12.0,
                           _replay_keyframes=[], _replay_actions=[])
    with (patch.object(svc, 'time', SimpleNamespace(time=clock)),
          patch.object(svc, 'build_spectate_state', side_effect=RuntimeError('fixture projection')),
          patch.object(svc, 'append_ai_training_public_history', side_effect=RuntimeError('fixture recorder')),
          patch.object(svc, 'admin_event') as report):
        svc.record_room_replay_action(room, 'end_turn', 0)  # one read for created_at default, then elapsed
        replay = svc.room_replay_data(room)
        assert replay['keyframes'][0]['state']['perspectives'] == [{'error': 'RuntimeError: fixture projection', 'your_id': 0}]
        assert replay['keyframes'][0]['t'] == 500 and replay['actions'] == []
        # The exhausted synthetic clock consumes the sequence and reports the action failure.
        report.assert_called_once_with('error', 'replay action failed: ')
        assert room._replay_frame_seq == 2
    with (patch.object(svc, 'time', SimpleNamespace(time=lambda: 14.0)),
          patch.object(svc, 'build_spectate_state', side_effect=RuntimeError('fixture projection')),
          patch.object(svc, 'append_ai_training_public_history', side_effect=RuntimeError('fixture recorder')),
          patch.object(svc, 'admin_event') as report):
        svc.record_room_replay_action(room, 'end_turn', 0)
        assert len(room._replay_actions) == 1 and room._replay_actions[0]['seq'] == 2
        report.assert_called_once_with('error', 'replay action failed: fixture recorder')
        snapshot = svc.room_replay_data(room)
    return snapshot


def worker_base():
    base = Path.cwd().resolve()
    if not base.name.startswith('gtn-replay-capture-') or base.parent != Path(tempfile.gettempdir()).resolve():
        raise RuntimeError('Run the parent replay capture launcher; the worker needs its disposable directory')
    return base


def load_capture_module(tree: Path):
    """Resolve exactly one reviewed capture implementation inside this worktree."""
    tree = tree.resolve()
    layouts = (
        ('ai_training_capture', tree / 'ai_training_capture.py'),
        ('gtn.application.ai_training_capture', tree / 'gtn/application/ai_training_capture.py'),
    )
    present = [(name, path) for name, path in layouts if path.exists() or path.is_symlink()]
    if len(present) != 1:
        raise RuntimeError('expected exactly one AI capture layout in ' + str(tree))
    name, path = present[0]
    if not path.is_file() or path.resolve() != path:
        raise RuntimeError('AI capture source is not a regular in-tree file: ' + str(path))
    capture = import_module(name)
    if Path(capture.__file__).resolve() != path:
        raise RuntimeError('AI capture loaded from outside its selected worktree: ' + name)
    if any(other != name and other in sys.modules for other, _ in layouts):
        raise RuntimeError('more than one AI capture layout was imported')
    return capture


def worker(tree):
    base = worker_base()
    sys.path.insert(0, str(tree))
    configure(base, False)
    os.environ.update(GTN_REPLAY_MAX_ACTIONS='4', GTN_REPLAY_FULL_STATE_INTERVAL='20',
                      GTN_REPLAY_MAX_STATE_BYTES='128', GTN_REPLAY_MAX_FULL_STATE_FRAMES='1',
                      GTN_REPLAY_MAX_TOTAL_STATE_BYTES='1', GTN_REPLAY_COMPACT_STATE_INTERVAL='1')
    install_audit(base)
    with redirect_stdout(sys.stderr):
        import app as svc
        import db

        training = load_capture_module(tree)
        assert svc.room_capture_summary is training.room_capture_summary
        replay_core = load_replay_module(tree)

        assert Path(svc.__file__).resolve() == tree / 'app.py'
        assert svc.DB_AVAILABLE and Path(db.DB_PATH).resolve() == base / 'synthetic.sqlite'
        result = {mode: exercise_mode(svc, training, replay_core, mode, seats)
                  for mode, seats in (('1v1', 2), ('2v2', 4))}
        result['failure_boundaries'] = exercise_failure_boundaries(svc)
    print(wire(result), file=sys.__stdout__)


def wire(value):
    return json.dumps(value, ensure_ascii=False, separators=(',', ':'))


FOCUSED = (
    'tests/compat/replay-capture/test_service.py',
    'tests/test_ai_training_capture.py::test_replay_action_keeps_decision_snapshot_outside_public_action_payload',
    'tests/test_ai_training_capture.py::test_replay_reset_starts_a_fresh_match_capture_budget',
    'tests/test_ai_training_capture.py::test_successful_replay_actions_feed_anonymous_public_history',
    'tests/test_solo_isolation.py::SoloIsolationTests::test_truncated_replay_does_not_leave_completion_guard',
    'tests/test_solo_isolation.py::SoloIsolationTests::test_phelren_replay_finalizes_on_hub_after_real_tpool_mutation',
    'tests/test_ai_local_session.py::test_ai_turn_executes_atomically_then_returns_control_to_human',
    'tests/test_replay_card_play_recovery.py',
    'tests/test_replay_external_storage.py',
)


def focused_worker(tree):
    base = worker_base()
    tempfile.tempdir = str(base)
    os.environ.update(TEMP=str(base), TMP=str(base), TMPDIR=str(base))
    configure(base, False)
    install_audit(base)
    sys.path.insert(0, str(tree))
    import mod_loader
    import pytest

    with patch.object(mod_loader, 'STATIC_MOD_ASSET_DIR', str(base / 'mod-assets')):
        return int(pytest.main(['-q', '-p', 'no:cacheprovider', '-ra',
                                '-o', 'log_file=' + str(base / 'pytest.log'),
                                '--basetemp=' + str(base / 'pytest-results'),
                                *(str(tree / node) for node in FOCUSED)]))


def child(tree, *, focused=False):
    keep = {'PATH', 'SYSTEMROOT', 'WINDIR', 'SYSTEMDRIVE', 'COMSPEC', 'PATHEXT', 'TEMP', 'TMP'}
    env = {key: val for key, val in os.environ.items() if key.upper() in keep}
    env.update(PYTHONHASHSEED='0', PYTHONUTF8='1', PYTHONDONTWRITEBYTECODE='1', PYTHONNOUSERSITE='1',
               PYTEST_DISABLE_PLUGIN_AUTOLOAD='1')
    worker_flag = '--focused-worker' if focused else '--worker'
    with tempfile.TemporaryDirectory(prefix='gtn-replay-capture-') as directory:
        result = subprocess.run((sys.executable, '-B', str(Path(__file__).resolve()), worker_flag, str(tree)),
                                cwd=directory, env=env, encoding='utf-8', capture_output=not focused, timeout=60)
    if focused:
        return result.returncode
    if result.returncode:
        raise RuntimeError(f'{tree.name}: exit {result.returncode}\n{result.stderr[-6000:]}')
    return json.loads(result.stdout)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--worker', type=Path, help=argparse.SUPPRESS)
    parser.add_argument('--focused-worker', type=Path, help=argparse.SUPPRESS)
    parser.add_argument('--focused', action='store_true', help='Run the fenced candidate-only pytest selection')
    parser.add_argument('--oracle', type=Path, default=CANDIDATE.parent / 'GTN-audit-source',
                        help='Path to the clean pinned oracle (for a non-adjacent release tree)')
    args = parser.parse_args()
    if args.focused_worker:
        return focused_worker(args.focused_worker)
    if args.worker:
        return worker(args.worker)
    if args.focused:
        return child(CANDIDATE, focused=True)
    oracle = args.oracle.resolve()
    check_oracle(oracle)
    expected, actual = child(oracle), child(CANDIDATE)
    assert expected.keys() == actual.keys()
    for key, value in expected.items():
        assert wire(value) == wire(actual[key]), f'replay capture differs: {key}'
    check_oracle(oracle)
    print(json.dumps({'oracle': PIN, 'identical': {name: sha256(wire(value).encode()).hexdigest()
                                                  for name, value in actual.items()}}, indent=2))


if __name__ == '__main__':
    raise SystemExit(main())
