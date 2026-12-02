"""An in-memory exercise of the recording use case's explicit ports."""
import json
from types import SimpleNamespace

import pytest

from gtn.application import replay_capture
from gtn.application.replay_capture import ReplayCapture, ReplayLimits, replay_json_safe
from gtn.storage import replay_timeline


def test_replay_snapshot_detaches_each_occurrence_of_a_shared_subtree():
    row = {'cards': [7]}
    snapshot = replay_json_safe({'first': row, 'again': row})

    row['cards'].append(8)
    snapshot['first']['cards'].append(9)

    assert snapshot == {'first': {'cards': [7, 9]}, 'again': {'cards': [7]}}
    assert replay_json_safe({'legacy': {1: ('drawn',)}}) == {'legacy': {'1': ['drawn']}}


def test_native_replay_int_keys_match_json_without_changing_chat_copy(monkeypatch):
    native = pytest.importorskip('_gtn_rules')
    snapshot = getattr(native, 'copy_replay_json_snapshot', None)
    if snapshot is None:
        pytest.skip('installed Rust extension predates integer-key replay snapshots')

    shared = [1]
    data = {3: ['replaced'], 'middle': {7: 'value'}, '3': shared, -4: shared}
    copied = snapshot(data)
    assert list(copied.items()) == [('3', [1]), ('middle', {'7': 'value'}), ('-4', [1])]
    assert copied['3'] is not shared and copied['3'] is not copied['-4']
    assert native.copy_replay_json_tree(data) is None

    legacy = {1: ('drawn',), '1': 'replaced'}
    assert snapshot(legacy) is None
    monkeypatch.setattr(replay_capture, '_copy_replay_json_tree', snapshot)
    assert replay_json_safe(legacy) == {'1': 'replaced'}


def test_native_replay_budget_counts_the_same_utf8_bytes(monkeypatch):
    native = pytest.importorskip('_gtn_rules')
    count = getattr(native, 'replay_state_json_size', None)
    if count is None:
        pytest.skip('installed Rust extension predates replay byte accounting')

    monkeypatch.setattr(replay_capture, '_native_replay_json_size', count)
    state = {'hand': [{3: '花🌸\n'}], 'moves': (1, 2), 'power': -0.0}
    expected = len(json.dumps(state, ensure_ascii=False, default=str).encode('utf-8'))
    assert count(state) == replay_capture._state_size(state) == expected

    legacy = {'large': 2**83}
    assert count(legacy) is None
    assert replay_capture._state_size(legacy) == len(json.dumps(legacy).encode('utf-8'))


def test_native_replay_delta_preserves_patch_order_and_depth_fallback():
    native = pytest.importorskip('_gtn_rules')
    delta = getattr(native, 'replay_state_delta', None)
    if delta is None:
        pytest.skip('installed Rust extension predates replay state deltas')

    unchanged = replay_capture._DELTA_UNCHANGED
    before = {'items': [1, 2], 'equal': [True], 'drop_z': 0, 'drop_a': 0}
    after = {'items': [1, 3, 4], 'equal': [1], 'added': {'状态': 2}}
    assert json.dumps(delta(before, after, unchanged)) == json.dumps(replay_capture._state_delta(before, after))
    assert delta(after, after, unchanged) is unchanged

    deep_before, deep_after = 1, 2
    for _ in range(50):
        deep_before, deep_after = [deep_before], [deep_after]
    assert delta(deep_before, deep_after, unchanged) is None


def test_native_replay_merge_shares_unchanged_values_and_keeps_legacy_indices(monkeypatch):
    native = pytest.importorskip('_gtn_rules')
    apply = getattr(native, 'apply_replay_state_delta', None)
    if apply is None:
        pytest.skip('installed Rust extension predates replay patch application')
    monkeypatch.setattr(replay_timeline, '_native_apply_replay_state_delta', apply)

    untouched = {'deck': []}
    retained = {'id': 1}
    previous = {'log': ['first', 'second'], 'hand': [retained, {'id': 2}], 'keep': untouched, 'old': 1}
    patch = {'$dict': {
        'log': {'$list': {'start': 1, 'items': ['third', 'fourth']}},
        'hand': {'$items': {'1': {'$dict': {'id': {'$set': 3}}}}},
        'new': {'$set': None},
    }, '$remove': ['old', 'missing']}
    frame = {'delta': True, 'patch': patch}
    merged = replay_timeline.merge_frame_state(previous, frame)

    assert json.dumps(merged) == json.dumps(replay_timeline._apply_replay_state_delta(previous, patch))
    assert merged['keep'] is untouched and merged['hand'][0] is retained
    assert previous['hand'][1]['id'] == 2 and previous['old'] == 1

    legacy = {'$items': {' 1 ': {'$set': None}}}
    assert apply(previous['hand'], legacy) is None
    assert replay_timeline.merge_frame_state(previous['hand'], {'delta': True, 'patch': legacy}) == [retained, None]


def test_public_projection_fallback_and_expensive_delta_use_a_full_frame(monkeypatch):
    calls = []
    encodings = []
    board = {f'removed-token-{index:02d}': index for index in range(40)}

    state_size = replay_capture._state_size

    def measure_state_size(state):
        encodings.append('delta' if state.get('delta') else 'full')
        return state_size(state)

    monkeypatch.setattr(replay_capture, '_state_size', measure_state_size)

    def engine_projection(perspective):
        calls.append(('project', perspective))
        return {'board': dict(board)}

    room = SimpleNamespace(mode='1v1', player_sids=['p0', 'p1'], engine=SimpleNamespace(
        phase='action', round_num=1, get_public_state=engine_projection,
    ))
    clock = iter((10.0, 10.125, 10.25))
    payload = {'auto': False}

    def history(target, actor, kind, raw, *, ai_decision):
        assert target is room and raw is payload and ai_decision is None
        calls.append(('history', target._replay_actions[-1]['seq'], actor, kind))

    def summary(target):
        assert target is room
        calls.append(('summary',))
        return {'captured': 0}

    def metadata(target):
        assert target is room
        calls.append(('metadata',))
        return {'match_mode': 'casual_1v1'}

    recorder = ReplayCapture(
        project=lambda: None, match_metadata=metadata, record_public_history=history,
        capture_summary=summary, report_event=lambda *event: calls.append(event),
        clock=clock.__next__, limits=ReplayLimits(max_actions=1, max_state_bytes=8, full_state_interval=20),
    )
    recorder.reset(room)
    recorder.ensure_keyframe(room)
    board.clear()
    recorder.record_action(room, 'end_turn', 0, payload)
    recorder.record_action(room, 'end_turn', 1, payload)
    replay = recorder.data(room)

    first, = replay['keyframes']
    action, = replay['actions']
    assert (first['seq'], first['t'], action['seq'], action['t']) == (0, 125, 1, 250)
    assert len(first['state']['perspectives'][0]['board']) == 40
    assert action['state']['perspectives'] == [{'board': {}, 'your_id': 0, 'mode': '1v1'}]
    assert replay['full_state_frames'] == 2 and replay['truncated'] is True
    assert replay['match_mode'] == 'casual_1v1' and replay['ai_training_capture'] == {'captured': 0}
    assert encodings == ['full', 'delta', 'full']
    assert calls == [('project', 0), ('project', 0), ('history', 1, 0, 'end_turn'), ('summary',), ('metadata',)]
