"""Project saved replay frames and actions into the existing timeline format."""

from dataclasses import dataclass
import os
from typing import Any

_REPLAY_SETUP_ACTION_TYPES = {
    'draft_pick',
    'draft_reroll',
    'select_opening_event',
    'submit_event_sub_choice',
    'reroll_opening_event',
}
_REPLAY_SETUP_PHASES = {'draft', 'event_select', 'event_reveal', 'event_sub_choice', 'sub_choice'}
_OPENING_EVENT_NAMES_CN = {
    '1': '生命强化',
    '2': '魔力转化',
    '3': '光之洗礼',
    '4': '烈焰预兆',
    '5': '命运抽签',
    '6': '能量涌动',
    '7': '先手压制',
    '8': '绝境求生',
}

_native_apply_replay_state_delta = None
if os.getenv('GTN_RUST_RULES') == '1':
    import _gtn_rules

    _native_apply_replay_state_delta = getattr(_gtn_rules, 'apply_replay_state_delta', None)


def safe_int(value: Any, default: int = 0) -> int:
    try:
        return int(value)
    except Exception:
        return default


def _replay_state_from_item(item):
    if not isinstance(item, dict):
        return {}
    state = item.get('state')
    return state if isinstance(state, dict) else {}


def _find_replay_game_start_state(keyframes, actions):
    candidates = []
    for frame in keyframes:
        if isinstance(frame, dict):
            label = str(frame.get('label') or '')
            phase = str(frame.get('phase') or '')
            if label == 'game_start' or phase in ('playing', 'action', 'game_over'):
                candidates.append(frame)
    for action in actions:
        if isinstance(action, dict):
            phase = str(action.get('phase') or '')
            if action.get('type') == 'game_start' or phase in ('playing', 'action', 'game_over'):
                candidates.append(action)
    if candidates:
        first = min(candidates, key=lambda item: safe_int(item.get('t'), 0))
        return _replay_state_from_item(first)
    for action in actions:
        if isinstance(action, dict) and str(action.get('type') or '') not in _REPLAY_SETUP_ACTION_TYPES:
            state = _replay_state_from_item(action)
            if state:
                return state
    for frame in reversed(keyframes):
        state = _replay_state_from_item(frame)
        if state:
            return state
    return {}


def _perspective_for_player(state, player_index):
    perspectives = state.get('perspectives') if isinstance(state, dict) else None
    if not isinstance(perspectives, list):
        return {}
    if 0 <= player_index < len(perspectives) and isinstance(perspectives[player_index], dict):
        return perspectives[player_index]
    if perspectives and isinstance(perspectives[0], dict):
        players = perspectives[0].get('spectate_players')
        if isinstance(players, list) and 0 <= player_index < len(players):
            return perspectives[0]
    return {}


def _player_state_from_perspective(perspective, player_index):
    if not isinstance(perspective, dict):
        return {}
    players = perspective.get('spectate_players')
    if isinstance(players, list) and 0 <= player_index < len(players) and isinstance(players[player_index], dict):
        return players[player_index]
    if isinstance(perspective.get('you'), dict):
        return perspective.get('you') or {}
    return {}


def _card_summary(card):
    if not isinstance(card, dict):
        return {}
    result = {
        'def_id': card.get('def_id') or card.get('id') or '',
        'instance_id': card.get('instance_id'),
    }
    for key in (
        'instance_flags', 'disabled_flags', 'fission_level', 'fusion_level',
        'held_turns', 'bonus_damage', 'cost_e_override', 'cost_m_override',
        'mimic_discount', 'return_to_hand_turns', 'swift_value',
    ):
        if key in card:
            result[key] = card.get(key)
    return result


def _format_setup_change_value(value):
    if isinstance(value, dict):
        parts = []
        if value.get('source_def_id') or value.get('magic_def_id'):
            parts.append(f"{value.get('source_def_id') or '?'} -> {value.get('magic_def_id') or '?'}")
        elif value.get('target_def_id') or value.get('target_instance_id'):
            parts.append(str(value.get('target_def_id') or value.get('target_instance_id') or ''))
        else:
            for key in sorted(value.keys()):
                parts.append(f"{key}={value.get(key)}")
        return ', '.join(parts)
    if isinstance(value, list):
        return '; '.join(_format_setup_change_value(item) for item in value if item is not None)
    return str(value)


def _extract_setup_actions(actions, player_count):
    selected = [{} for _ in range(player_count)]
    for action in actions:
        if not isinstance(action, dict):
            continue
        action_type = action.get('type')
        if action_type not in ('select_opening_event', 'submit_event_sub_choice'):
            continue
        actor = action.get('actor')
        if actor is None:
            continue
        actor = safe_int(actor, -1)
        if actor < 0 or actor >= player_count:
            continue
        payload = action.get('payload') if isinstance(action.get('payload'), dict) else {}
        if action_type == 'select_opening_event':
            event_id = payload.get('event_id')
            selected[actor]['event_id'] = event_id
            selected[actor]['event_name'] = _OPENING_EVENT_NAMES_CN.get(str(event_id), str(event_id or ''))
            if isinstance(payload.get('sub_choice'), dict) and payload.get('sub_choice'):
                selected[actor].setdefault('changes', []).append({
                    'label': '配装变化',
                    'text': _format_setup_change_value(payload.get('sub_choice')),
                })
        else:
            sub_choice = payload.get('sub_choice')
            if isinstance(sub_choice, dict) and sub_choice:
                selected[actor].setdefault('changes', []).append({
                    'label': '配装变化',
                    'text': _format_setup_change_value(sub_choice),
                })
    return selected


def _extract_setup_log_changes(state, player_count):
    perspectives = state.get('perspectives') if isinstance(state, dict) else []
    log_source = {}
    if isinstance(perspectives, list):
        log_source = next((p for p in perspectives if isinstance(p, dict) and isinstance(p.get('log'), list)), {}) or {}
    logs = log_source.get('log') if isinstance(log_source, dict) else []
    changes = [[] for _ in range(player_count)]
    if not isinstance(logs, list):
        return changes
    player_names = state.get('player_names') if isinstance(state.get('player_names'), list) else []
    for line in logs:
        text = str(line or '')
        if '【' not in text or '】' not in text:
            continue
        for idx in range(player_count):
            name = str(player_names[idx]) if idx < len(player_names) else ''
            if (
                (name and (text.startswith(f'{name}【') or name in text))
                or f'Player {chr(65 + idx)}' in text
                or f'P{idx + 1}' in text
            ):
                changes[idx].append(text)
                break
    return changes


def _build_setup_summary_frame(state, actions):
    player_names = state.get('player_names') if isinstance(state.get('player_names'), list) else []
    perspectives = state.get('perspectives') if isinstance(state.get('perspectives'), list) else []
    player_count = max(len(player_names), len(perspectives), 2)
    setup_actions = _extract_setup_actions(actions, player_count)
    log_changes = _extract_setup_log_changes(state, player_count)
    first_perspective = perspectives[0] if perspectives and isinstance(perspectives[0], dict) else {}
    picks = first_perspective.get('opening_event_picks') if isinstance(first_perspective.get('opening_event_picks'), list) else state.get('opening_event_picks')
    if not isinstance(picks, list):
        picks = []
    players = []
    for idx in range(player_count):
        perspective = _perspective_for_player(state, idx)
        player_state = _player_state_from_perspective(perspective, idx)
        hand = player_state.get('hand') if isinstance(player_state.get('hand'), list) else []
        event_id = setup_actions[idx].get('event_id')
        if event_id is None and idx < len(picks):
            event_id = picks[idx]
        event_name = setup_actions[idx].get('event_name') or _OPENING_EVENT_NAMES_CN.get(str(event_id), str(event_id or ''))
        changes = list(setup_actions[idx].get('changes') or [])
        for log_line in log_changes[idx]:
            changes.append({'label': '配装结果', 'text': log_line})
        players.append({
            'index': idx,
            'name': player_names[idx] if idx < len(player_names) else f'P{idx + 1}',
            'event_id': event_id,
            'event_name': event_name,
            'hand': [_card_summary(card) for card in hand if isinstance(card, dict)],
            'changes': changes,
        })
    return {
        'i': 0,
        't': 0,
        'phase': 'setup_summary',
        'round': 0,
        'current_player': state.get('current_player'),
        'label': '配装与起手',
        'state': state,
        'setup_summary': {
            'players': players,
            'note': '回放已跳过配装、选牌和开局抽牌过程。',
        },
        'log': [],
    }


def _is_replay_setup_noise_frame(frame):
    if not isinstance(frame, dict):
        return True
    label = str(frame.get('label') or '')
    phase = str(frame.get('phase') or '')
    if label in ('initial', 'event_select_start', 'draft_start', 'game_start'):
        return True
    return phase in _REPLAY_SETUP_PHASES


def _is_replay_setup_noise_action(action):
    if not isinstance(action, dict):
        return True
    action_type = str(action.get('type') or '')
    phase = str(action.get('phase') or '')
    return action_type in _REPLAY_SETUP_ACTION_TYPES or phase in _REPLAY_SETUP_PHASES


def build_timeline(replay: dict[str, Any]) -> list[dict[str, Any]]:
    refs = build_index(replay)
    return materialize_slice(replay, refs, 0, len(refs))


def _apply_replay_state_delta(previous, patch):
    if not isinstance(patch, dict):
        return previous
    if '$set' in patch:
        return patch.get('$set')
    if '$list' in patch:
        spec = patch.get('$list') if isinstance(patch.get('$list'), dict) else {}
        # Stored deltas can copy the retained prefix without cloning the old tail.
        if type(previous) is list and type(spec) is dict:
            raw_start = spec.get('start')
            items = spec.get('items')
            if type(raw_start) is int and type(items) is list:
                combined = previous[:max(0, raw_start)]
                combined.extend(items)
                return combined
        base = list(previous) if isinstance(previous, list) else []
        start = max(0, min(len(base), safe_int(spec.get('start'), 0)))
        items = spec.get('items') if isinstance(spec.get('items'), list) else []
        return base[:start] + items
    if '$items' in patch:
        base = list(previous) if isinstance(previous, list) else []
        changes = patch.get('$items') if isinstance(patch.get('$items'), dict) else {}
        for raw_index, child in changes.items():
            index = safe_int(raw_index, -1)
            if 0 <= index < len(base):
                base[index] = _apply_replay_state_delta(base[index], child)
        return base
    if '$dict' in patch:
        base = dict(previous) if isinstance(previous, dict) else {}
        for key in patch.get('$remove') or []:
            base.pop(key, None)
        changes = patch.get('$dict') if isinstance(patch.get('$dict'), dict) else {}
        for key, child in changes.items():
            base[key] = _apply_replay_state_delta(base.get(key), child)
        return base
    return previous


def merge_frame_state(previous_state: Any, frame_state: Any) -> Any:
    if not isinstance(frame_state, dict) or not frame_state:
        return previous_state or {}
    if frame_state.get('compact') and isinstance(previous_state, dict):
        merged = dict(previous_state)
        merged.update(frame_state)
        return merged
    if frame_state.get('delta') is True:
        previous = previous_state or {}
        patch = frame_state.get('patch') or {}
        if _native_apply_replay_state_delta is not None:
            merged = _native_apply_replay_state_delta(previous, patch)
            if merged is not None:
                return merged
        return _apply_replay_state_delta(previous, patch)
    return frame_state


def build_index(replay: dict[str, Any]) -> list[dict[str, Any]]:
    """Build a lightweight sorted frame index without copying full states."""
    keyframes = replay.get('keyframes') if isinstance(replay.get('keyframes'), list) else []
    actions = replay.get('actions') if isinstance(replay.get('actions'), list) else []
    refs = [{
        'kind': 'setup',
        'source_index': -1,
        't': 0,
        'order': 0,
        'sort_phase': 0,
    }]
    order = 1
    for source_index, frame in enumerate(keyframes):
        if isinstance(frame, dict) and not _is_replay_setup_noise_frame(frame):
            refs.append({
                'kind': 'frame',
                'source_index': source_index,
                't': int(frame.get('t') or 0),
                'seq': safe_int(frame.get('seq'), -1) if frame.get('seq') is not None else None,
                'order': order,
                'sort_phase': 1,
            })
            order += 1
    for source_index, action in enumerate(actions):
        if isinstance(action, dict) and not _is_replay_setup_noise_action(action):
            refs.append({
                'kind': 'action',
                'source_index': source_index,
                't': int(action.get('t') or 0),
                'seq': safe_int(action.get('seq'), -1) if action.get('seq') is not None else None,
                'order': order,
                'sort_phase': 1,
            })
            order += 1
    has_sequence = any(item.get('seq') is not None for item in refs if item.get('kind') != 'setup')
    if has_sequence:
        refs.sort(key=lambda item: (
            item.get('sort_phase', 1),
            item.get('seq') if item.get('seq') is not None else 10 ** 12 + item.get('order', 0),
        ))
    else:
        refs.sort(key=lambda item: (item.get('sort_phase', 1), item.get('t', 0), item.get('order', 0)))
    return refs


def _materialize_timeline_ref(frames, actions, ref, display_index, fallback_state, opening_state):
    kind = ref.get('kind')
    if kind == 'setup':
        item = _build_setup_summary_frame(opening_state, actions)
        has_stored_state = False
    elif kind == 'frame':
        frame = frames[int(ref.get('source_index') or 0)]
        stored_state = frame.get('state')
        has_stored_state = bool(stored_state)
        item = {
            't': int(frame.get('t') or 0),
            'phase': frame.get('phase') or 'summary',
            'round': frame.get('round') or 0,
            'current_player': frame.get('current_player'),
            'state': stored_state if has_stored_state else (fallback_state or {}),
            'log': [],
        }
    else:
        action = actions[int(ref.get('source_index') or 0)]
        stored_state = action.get('state')
        has_stored_state = bool(stored_state)
        item = {
            't': int(action.get('t') or 0),
            'phase': action.get('phase') or '',
            'round': action.get('round') or 0,
            'current_player': action.get('current_player'),
            'action': action,
            'state': stored_state if has_stored_state else (fallback_state or {}),
            'log': [],
        }
    item['i'] = display_index
    return item, has_stored_state


@dataclass
class PrefixCursor:
    """Opening state and verified restart positions for one decoded replay."""

    restart_index: int = -1
    visible_restart_index: int = -1
    opening_state: dict[str, Any] | None = None


def _prefix_state(ref: dict[str, Any], frames: list, actions: list) -> Any:
    kind = ref.get('kind')
    if kind == 'setup':
        return None
    records = frames if kind == 'frame' else actions
    index = int(ref.get('source_index') or 0)
    source = records[index] if index < len(records) else None
    return source.get('state') if isinstance(source, dict) else None


def _is_full_state(state: Any) -> bool:
    return isinstance(state, dict) and bool(state) and not state.get('compact') and state.get('delta') is not True


def materialize_slice(
    replay: dict[str, Any], refs: list[dict[str, Any]], offset: int, limit: int,
    *, cursor: PrefixCursor | None = None,
) -> list[dict[str, Any]]:
    end = min(len(refs), offset + limit)
    frames = replay.get('keyframes') if isinstance(replay.get('keyframes'), list) else []
    actions = replay.get('actions') if isinstance(replay.get('actions'), list) else []
    opening_state = cursor.opening_state if cursor is not None else None
    if opening_state is None:
        opening_state = _find_replay_game_start_state(frames, actions)
        if cursor is not None:
            cursor.opening_state = opening_state
    last_state = opening_state or {}
    prefix_end = min(offset, end)
    restart = cursor.restart_index if cursor is not None else -1
    visible_restart = cursor.visible_restart_index if cursor is not None else -1
    start = 0
    bookmark = restart if 0 <= restart < prefix_end else -1
    if bookmark < visible_restart < prefix_end:
        bookmark = visible_restart
    if bookmark >= 0:
        state = _prefix_state(refs[bookmark], frames, actions)
        if _is_full_state(state):
            last_state = state
            start = bookmark + 1
            restart = max(restart, bookmark)
    for index in range(start, prefix_end):
        state = _prefix_state(refs[index], frames, actions)
        if state:
            last_state = merge_frame_state(last_state, state)
            if cursor is not None and index > restart and last_state is state and _is_full_state(state):
                restart = index

    timeline = []
    # Displaying a missing state can merge the fallback again. Only promote a
    # visible full frame while this page agrees with the skipped-prefix fold.
    matches_prefix = cursor is not None
    for index in range(max(0, offset), end):
        previous = last_state
        item, has_stored_state = _materialize_timeline_ref(
            frames, actions, refs[index], index, last_state, opening_state,
        )
        state = item.get('state')
        if state:
            last_state = merge_frame_state(last_state, state)
            item['state'] = last_state
        if matches_prefix:
            if not has_stored_state:
                matches_prefix = last_state is previous
            elif (
                index > visible_restart and last_state is state
                and type(state) is dict and _is_full_state(state)
            ):
                visible_restart = index
        timeline.append(item)
    if cursor is not None:
        cursor.restart_index = max(cursor.restart_index, restart)
        cursor.visible_restart_index = max(cursor.visible_restart_index, visible_restart)
    return timeline
