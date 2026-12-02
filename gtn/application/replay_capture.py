"""Record live match snapshots without owning a host, room registry, or storage."""
from __future__ import annotations

from dataclasses import dataclass
import json
from math import isfinite
import os
from typing import Any, Callable, Protocol


ReplayPayload = dict[str, Any]
_DELTA_UNCHANGED = object()
_SETUP_PHASES = frozenset(('draft', 'event_select', 'event_reveal', 'event_sub_choice', 'sub_choice'))
_STOCK_JSON_DUMPS = json.dumps
_STOCK_JSON_ENCODER = json.JSONEncoder

_copy_replay_json_tree = None
_native_replay_state_delta = None
_native_replay_json_size = None
if os.getenv('GTN_RUST_RULES') == '1':
    import _gtn_rules

    _copy_replay_json_tree = getattr(
        _gtn_rules, 'copy_replay_json_snapshot', _gtn_rules.copy_replay_json_tree,
    )
    _native_replay_state_delta = getattr(_gtn_rules, 'replay_state_delta', None)
    _native_replay_json_size = getattr(_gtn_rules, 'replay_state_json_size', None)


class _ReplayEngine(Protocol):
    def get_public_state(self, perspective: int, /) -> ReplayPayload: ...


class ReplayRoom(Protocol):
    """The host room remains the sole owner of its replay stream."""

    @property
    def engine(self) -> _ReplayEngine: ...

    _replay_zero_at: float
    _replay_keyframes: list[ReplayPayload]
    _replay_actions: list[ReplayPayload]
    _replay_truncated: bool
    _replay_full_state_frames: int
    _replay_state_bytes: int
    _replay_last_state: ReplayPayload | None
    _replay_frame_seq: int


class ReplayProjection(Protocol):
    def __call__(self, room: ReplayRoom, /, *, perspective: int) -> ReplayPayload: ...


class ReplayHistoryRecorder(Protocol):
    def __call__(self, room: ReplayRoom, actor: Any, action_type: str, payload: Any, /,
                 *, ai_decision: Any) -> None: ...


@dataclass(frozen=True)
class ReplayLimits:
    max_actions: int
    max_state_bytes: int
    full_state_interval: int


def replay_json_safe(value: Any) -> Any:
    kind = type(value)
    # Common action fields are already immutable JSON values.
    if value is None or kind is str or kind is bool:
        return value
    if kind is int and value.bit_length() <= 63:
        return value
    if kind is float and isfinite(value):
        return value
    try:
        if _copy_replay_json_tree is not None and (kind is dict or kind is list):
            copied = _copy_replay_json_tree(value)
            if copied is not None:
                return copied
        return json.loads(json.dumps(value, ensure_ascii=False, default=str))
    except Exception:
        return {'unserializable': True, 'repr': repr(value)[:500]}


def _round(engine: object) -> int:
    return int(getattr(engine, 'round_num', 0) or 0)


def _state_size(state: ReplayPayload) -> int:
    try:
        if (
            _native_replay_json_size is not None
            and json.dumps is _STOCK_JSON_DUMPS
            and json.JSONEncoder is _STOCK_JSON_ENCODER
        ):
            size = _native_replay_json_size(state)
            if size is not None:
                return size
        return len(json.dumps(state, ensure_ascii=False, default=str).encode('utf-8'))
    except Exception:
        return 0


def _state_delta(previous: Any, current: Any) -> object:
    if previous == current:
        return _DELTA_UNCHANGED
    return _changed_state_delta(previous, current)


def _changed_state_delta(previous: Any, current: Any) -> dict:
    """Build a patch after the caller has compared the two values."""
    if isinstance(previous, dict) and isinstance(current, dict):
        changed = {}
        removed = [key for key in previous if key not in current]
        for key, value in current.items():
            if key not in previous:
                changed[key] = {'$set': value}
                continue
            old_value = previous.get(key)
            if old_value == value:
                continue
            changed[key] = _changed_state_delta(old_value, value)
        patch = {'$dict': changed}
        if removed:
            patch['$remove'] = removed
        return patch
    if isinstance(previous, list) and isinstance(current, list):
        if len(previous) == len(current):
            changed = {}
            for index, value in enumerate(current):
                old_value = previous[index]
                if old_value == value:
                    continue
                changed[str(index)] = _changed_state_delta(old_value, value)
            return {'$items': changed}
        prefix = 0
        limit = min(len(previous), len(current))
        while prefix < limit and previous[prefix] == current[prefix]:
            prefix += 1
        return {'$list': {'start': prefix, 'items': current[prefix:]}}
    return {'$set': current}


def _next_seq(room: ReplayRoom) -> int:
    seq = int(getattr(room, '_replay_frame_seq', 0) or 0)
    room._replay_frame_seq = seq + 1
    return seq


def _action_payload(payload: Any) -> ReplayPayload:
    if not isinstance(payload, dict):
        return {}
    return {key: replay_json_safe(value) for key, value in payload.items()}


@dataclass(frozen=True)
class ReplayCapture:
    """Injected operations over one caller-owned room at a time.

    Projection can be late-bound; an absent hook keeps the original engine
    fallback. Callers retain ownership of locking, capture policy and writes.
    """

    project: Callable[[], ReplayProjection | None]
    match_metadata: Callable[[ReplayRoom], ReplayPayload]
    record_public_history: ReplayHistoryRecorder
    capture_summary: Callable[[ReplayRoom], ReplayPayload]
    report_event: Callable[[str, str], None]
    clock: Callable[[], float]
    limits: ReplayLimits

    def _elapsed_ms(self, room: ReplayRoom) -> int:
        # The created_at default reads the clock eagerly if there is no replay zero.
        started = getattr(room, '_replay_zero_at', None) or getattr(room, 'created_at', self.clock())
        return max(0, int((self.clock() - started) * 1000))

    def _capture_state(self, room: ReplayRoom) -> ReplayPayload:
        engine = getattr(room, 'engine', None)
        if engine is None:
            return {}
        try:
            project = self.project()
            if project is not None:
                state = project(room, perspective=0)
                state['spectating'] = True
                state['replay_mode'] = True
                # The per-seat snapshots already live in spectate_players.
                for key in ('you', 'opponent', 'opponent2', 'teammate'):
                    state.pop(key, None)
                state.pop('room_chat_history', None)
            else:
                state = engine.get_public_state(0)
                state['your_id'] = 0
                state['mode'] = getattr(room, 'mode', '')
        except Exception as exc:
            state = {'error': f'{type(exc).__name__}: {exc}', 'your_id': 0}
        return replay_json_safe({
            'mode': getattr(room, 'mode', ''),
            'phase': getattr(engine, 'phase', ''),
            'round_num': _round(engine),
            'current_player': getattr(engine, 'current_player', None),
            'game_over': bool(getattr(engine, 'game_over', False)),
            'winner': getattr(engine, 'winner', None),
            'winning_team': getattr(engine, 'winning_team', None),
            'player_names': list(getattr(engine, 'player_names', []) or []),
            'perspective_count': len(getattr(room, 'player_sids', []) or []),
            'perspectives': [state],
        })

    def _capture_budgeted_state(self, room: ReplayRoom, frame_index: int) -> ReplayPayload:
        current = self._capture_state(room)
        previous = getattr(room, '_replay_last_state', None)
        current_phase = str(current.get('phase') or '') if isinstance(current, dict) else ''
        previous_phase = str(previous.get('phase') or '') if isinstance(previous, dict) else ''
        entering_play = previous_phase in _SETUP_PHASES and current_phase not in _SETUP_PHASES
        force_full = previous is None or entering_play or frame_index % self.limits.full_state_interval == 0
        stored = current
        stored_bytes = None
        is_full = True
        if not force_full:
            patch = None
            if _native_replay_state_delta is not None:
                patch = _native_replay_state_delta(previous, current, _DELTA_UNCHANGED)
            if patch is None:
                patch = _state_delta(previous, current)
            if patch is _DELTA_UNCHANGED:
                patch = {'$dict': {}}
            delta = {'delta': True, 'patch': patch}
            delta_bytes = _state_size(delta)
            fits_budget = delta_bytes <= self.limits.max_state_bytes
            if not fits_budget:
                stored_bytes = _state_size(current)
            if stored_bytes is None or delta_bytes < stored_bytes:
                stored = delta
                stored_bytes = delta_bytes
                is_full = False

        room._replay_last_state = current
        full_frames = int(getattr(room, '_replay_full_state_frames', 0) or 0)
        total_bytes = int(getattr(room, '_replay_state_bytes', 0) or 0)
        state_bytes = stored_bytes if stored_bytes is not None else _state_size(stored)
        if is_full:
            room._replay_full_state_frames = full_frames + 1
        room._replay_state_bytes = total_bytes + state_bytes
        return stored

    def reset(self, room: ReplayRoom) -> None:
        room._replay_zero_at = self.clock()
        room._replay_keyframes = []
        room._replay_actions = []
        room._replay_truncated = False
        room._replay_full_state_frames = 0
        room._replay_state_bytes = 0
        room._replay_last_state = None
        room._replay_frame_seq = 0
        room.__dict__.pop('_ai_training_capture_selected', None)
        room.__dict__.pop('_ai_training_capture_stats', None)
        room.__dict__.pop('_ai_training_enabled_mod_filenames', None)
        room.__dict__.pop('_ai_training_public_history', None)

    def record_keyframe(self, room: ReplayRoom, label: str = 'state') -> None:
        try:
            if getattr(room, '_history_recorded', False):
                return
            seq = _next_seq(room)
            frame = {
                'i': len(getattr(room, '_replay_keyframes', []) or []),
                'seq': seq,
                't': self._elapsed_ms(room),
                'label': label,
                'phase': getattr(room.engine, 'phase', ''),
                'round': _round(room.engine),
                'current_player': getattr(room.engine, 'current_player', None),
                'state': self._capture_budgeted_state(room, seq),
            }
            room._replay_keyframes.append(frame)
        except Exception as exc:
            self.report_event('error', f'replay keyframe failed: {exc}')

    def ensure_keyframe(self, room: ReplayRoom, *,
                        record_keyframe: Callable[[ReplayRoom, str], None] | None = None) -> None:
        if not getattr(room, '_replay_keyframes', None):
            write = self.record_keyframe if record_keyframe is None else record_keyframe
            write(room, 'initial')

    def record_action(self, room: ReplayRoom, action_type: str, actor: Any = None,
                      payload: Any = None, ai_decision: Any = None, *,
                      ensure_keyframe: Callable[[ReplayRoom], None] | None = None) -> None:
        try:
            if getattr(room, '_history_recorded', False):
                return
            ensure = self.ensure_keyframe if ensure_keyframe is None else ensure_keyframe
            ensure(room)
            actions = getattr(room, '_replay_actions', None)
            if actions is None:
                room._replay_actions = []
                actions = room._replay_actions
            if len(actions) >= self.limits.max_actions:
                room._replay_truncated = True
                return
            seq = _next_seq(room)
            action = {
                'i': len(actions),
                'seq': seq,
                't': self._elapsed_ms(room),
                'type': action_type,
                'actor': actor,
                'phase': getattr(room.engine, 'phase', ''),
                'round': _round(room.engine),
                'current_player': getattr(room.engine, 'current_player', None),
                'payload': _action_payload(payload or {}),
                'state': self._capture_budgeted_state(room, seq),
            }
            if isinstance(ai_decision, dict):
                action['ai_decision'] = replay_json_safe(ai_decision)
            actions.append(action)
            self.record_public_history(room, actor, action_type, payload, ai_decision=ai_decision)
        except Exception as exc:
            self.report_event('error', f'replay action failed: {exc}')

    def data(self, room: ReplayRoom) -> ReplayPayload:
        payload = {
            'keyframes': getattr(room, '_replay_keyframes', []) or [],
            'actions': getattr(room, '_replay_actions', []) or [],
            'truncated': bool(getattr(room, '_replay_truncated', False)),
            'max_actions': self.limits.max_actions,
            'state_bytes': int(getattr(room, '_replay_state_bytes', 0) or 0),
            'full_state_frames': int(getattr(room, '_replay_full_state_frames', 0) or 0),
            'ai_training_capture': self.capture_summary(room),
        }
        payload.update(self.match_metadata(room))
        return payload
