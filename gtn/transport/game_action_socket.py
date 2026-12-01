"""批38 抽取：app.py 出牌/响应/选择/触发器/URF/回合结束/投降 Socket 事件处理器。

从 app.py 迁出 12 个 socket 事件处理器（predict_hand、play_card、response、
ally_consent_response、resolve_choice、v2_ui_response、use_trigger、
urf_replace_card、urf_sell_equipment、end_turn、surrender、
surrender_consent_response）与仅由它们使用的 6 个顶层辅助函数
（_room_action_precheck、_emit_classic_card_played、_play_prediction_cache_key、
_play_prediction_choice_for_target、_visible_hand_instance_ids、
_requester_prediction_view_pid）。宿主全局（socketio、玩家/房间表、业务函数等）
不在导入期捕获，全部通过 GameActionSocketPorts 端口对象在调用时惰性解析，
保持迁移前的 monkeypatch 语义与模块初始化顺序。本模块只 import 标准库，
绝不 import app/db/gtn。
"""
from copy import deepcopy
from dataclasses import dataclass
from typing import Any, Callable

@dataclass(frozen=True)
class GameActionSocketPorts:
    """宿主全局端口集合：每个字段是无参可调用对象，调用时读取宿主当前绑定。"""

    _PLAY_PREDICTION_CACHE: Callable[[], Any]
    _PLAY_PREDICTION_CACHE_MAX: Callable[[], Any]
    _PLAY_PREDICTION_MAX_PER_REQUEST: Callable[[], Any]
    _add_room_action_timer_bonus: Callable[[], Any]
    _ai_test_human_player: Callable[[], Any]
    _cancel_v2_ui_timeout: Callable[[], Any]
    _clear_room_action_timer: Callable[[], Any]
    _emit_ai_test_phase: Callable[[], Any]
    _force_abandon_ai_test_session: Callable[[], Any]
    _is_ordinary_solo_training: Callable[[], Any]
    _lock: Callable[[], Any]
    _pending_player_id: Callable[[], Any]
    _pending_response_responder_ids: Callable[[], Any]
    _phelren_native_completion_pending: Callable[[], Any]
    _record_ai_test_replay_action: Callable[[], Any]
    _response_window_hold_seconds: Callable[[], Any]
    _run_training_prediction: Callable[[], Any]
    _schedule_v2_ui_timeout: Callable[[], Any]
    _security_illegal: Callable[[], Any]
    _solo_action_lock_for_sid: Callable[[], Any]
    _solo_action_work_budget: Callable[[], Any]
    _solo_view_perspective: Callable[[], Any]
    _stamp_pending_interactions: Callable[[], Any]
    _sync_room_action_timer_after_state_change: Callable[[], Any]
    _try_acquire_room_action: Callable[[], Any]
    _try_acquire_solo_action: Callable[[], Any]
    admin_event: Callable[[], Any]
    ai_test_sessions: Callable[[], Any]
    broadcast_game_state: Callable[[], Any]
    build_choice_request_payload: Callable[[], Any]
    capture_room_ai_training_decision: Callable[[], Any]
    emit: Callable[[], Any]
    emit_or_resolve_pending_response: Callable[[], Any]
    emit_pending_interaction_after_state_change: Callable[[], Any]
    emit_room_game_phase: Callable[[], Any]
    emit_room_v2_ui_request: Callable[[], Any]
    emit_turn_timer_update: Callable[[], Any]
    enrich_replay_interaction_payload: Callable[[], Any]
    measure_socket_action: Callable[[], Any]
    normalize_soft_reject_code: Callable[[], Any]
    players: Callable[[], Any]
    record_room_replay_action: Callable[[], Any]
    record_valid_player_action: Callable[[], Any]
    reject_stale_room_event_context: Callable[[], Any]
    request: Callable[[], Any]
    room_event_context: Callable[[], Any]
    room_player_session_is_current: Callable[[], Any]
    rooms: Callable[[], Any]
    send_game_state_to: Callable[[], Any]
    send_solo_state: Callable[[], Any]
    socket_guard: Callable[[], Any]
    socketio: Callable[[], Any]
    soft_reject: Callable[[], Any]
    solo_sessions: Callable[[], Any]
    time: Callable[[], Any]
    validate_choice_payload: Callable[[], Any]
    validate_instance_id: Callable[[], Any]
    validate_int: Callable[[], Any]
    validate_str: Callable[[], Any]

_PORTS = None


def combat_action_precheck(engine, pidx, *, event_name):
    if getattr(engine, 'game_over', False):
        return 'NOT_ACTION_PHASE'
    if event_name not in ('response',) and getattr(engine, 'pending_response', None):
        return 'PENDING_RESPONSE'
    if event_name not in ('resolve_choice',) and getattr(engine, 'pending_choice', None):
        return 'PENDING_CHOICE'
    if event_name not in ('v2_ui_response',) and getattr(engine, 'pending_v2_ui', None):
        return 'PENDING_V2_UI'
    if event_name in ('play_card', 'use_trigger', 'end_turn'):
        if getattr(engine, 'phase', None) != 'action':
            return 'NOT_ACTION_PHASE'
        current_player = getattr(engine, 'current_player', None)
        if current_player != pidx:
            friendly_trigger = False
            if event_name == 'use_trigger':
                is_ally = getattr(engine, 'is_ally', None)
                if callable(is_ally):
                    try:
                        friendly_trigger = bool(is_ally(current_player, pidx))
                    except Exception:
                        friendly_trigger = False
            if not friendly_trigger:
                return 'NOT_YOUR_TURN'
    return None


def _emit_classic_card_played(room, pidx, card_dict, choice=None):
    """经典 UI 他人出牌动画（设计 2026-10-02）：打出完成即广播明牌事件。

    客户端中央展示 → 等反制窗结束 → 飞行弃牌。卡牌打出本就进战报公开，
    无隐藏信息泄露；自己座位由客户端按 actor_id 忽略（走既有出牌动画）。
    """
    try:
        engine = getattr(room, 'engine', None)
        has_window = engine is not None and getattr(engine, 'pending_response', None) is not None
        target_id = -1
        src_choice = choice if isinstance(choice, dict) else {}
        for key in ('target_player_id', 'target_player', 'target_id'):
            try:
                raw = int(src_choice.get(key, -1))
            except (TypeError, ValueError):
                raw = -1
            if raw >= 0:
                target_id = raw
                break
        payload = {
            'room_id': getattr(room, 'room_id', None),
            'actor_id': int(pidx),
            'card': card_dict or {},
            'target_id': target_id,
            'has_response_window': bool(has_window),
        }
        for sid in list(getattr(room, 'player_sids', []) or []):
            _PORTS.socketio().emit('card_played', payload, room=sid)
    except Exception:
        pass


def _play_prediction_cache_key(room, log_len, player_id, instance_id, target_id):
    return (
        str(getattr(room, 'room_id', '?')),
        int(log_len or 0),
        int(player_id),
        int(instance_id),
        int(target_id if target_id is not None else -1),
    )


def _play_prediction_choice_for_target(target_id):
    if target_id is None or int(target_id) < 0:
        return None
    tid = int(target_id)
    return {'target_player_id': tid, 'target_player': tid, 'target_id': tid}


def _visible_hand_instance_ids(engine, viewer_pid: int, owner_pid: int) -> set:
    try:
        owner_hand = getattr(engine.players[owner_pid], 'hand', []) or []
    except Exception:
        return set()
    if int(viewer_pid) == int(owner_pid):
        return {getattr(c, 'instance_id', None) for c in owner_hand}
    try:
        visible = engine._visible_card_dicts(owner_hand, int(viewer_pid), int(owner_pid)) or []
    except Exception:
        return set()
    ids = set()
    for entry in visible:
        try:
            ids.add(int(entry.get('instance_id')))
        except Exception:
            continue
    return ids


def _requester_prediction_view_pid(room, sid):
    """预测视角：目前仅支持玩家本人（观战者由 socket_guard 拒绝）。"""
    try:
        pidx = room.player_index(sid)
        if pidx >= 0:
            return int(pidx)
    except Exception:
        pass
    return None


def _training_hand_predictions(engine, viewer_pid, entries):
    visible_instances = _visible_hand_instance_ids(engine, viewer_pid, viewer_pid)
    predictions = {}
    for owner_pid, instance_id, target_id in entries:
        if owner_pid == viewer_pid and instance_id in visible_instances:
            predict_owned = getattr(engine, '_predict_play_from_owned_snapshot', None) if len(entries) == 1 else None
            if predict_owned is not None:
                prediction = predict_owned(owner_pid, instance_id, _play_prediction_choice_for_target(target_id))
            else:
                prediction = engine.simulate_card_play_prediction(
                    owner_pid, instance_id, _play_prediction_choice_for_target(target_id),
                )
        else:
            prediction = {'ok': False, 'error': 'not-visible'}
        predictions[f'{owner_pid}:{instance_id}:{target_id if target_id is not None else -1}'] = prediction
    return predictions


def _emit_training_predictions(sid, engine, entries, request_payload):
    def prepare():
        action_lock = _PORTS._solo_action_lock_for_sid()(sid, create=False)
        if action_lock is None or not action_lock.acquire(blocking=False):
            return None
        try:
            with _PORTS._lock():
                if _PORTS.solo_sessions().get(sid) is not engine:
                    return None
                revision = getattr(engine, '_solo_training_revision', None)
                match_key = getattr(engine, '_gtn_match_key_tag', None)
            if revision is None or not match_key:
                return None
            if request_payload.get('match_key', match_key) != match_key:
                return None
            if request_payload.get('solo_revision', revision) != revision:
                return None
            viewer_pid = _PORTS._solo_view_perspective()(sid, engine)
            snapshot = deepcopy(engine)
        finally:
            action_lock.release()

        def evaluate():
            try:
                snapshot._begin_action_work_budget(max(1, _PORTS._solo_action_work_budget() // len(entries)))
                source_log_len = len(snapshot.log) if len(entries) == 1 else None
                return {
                    'predictions': _training_hand_predictions(snapshot, viewer_pid, entries),
                    'log_len': source_log_len if source_log_len is not None else len(snapshot.log), 'room_id': None,
                    'match_key': match_key, 'solo_revision': revision,
                }
            finally:
                if snapshot is not engine:
                    release = getattr(snapshot, '_release_prediction_player_callbacks', None)
                    if release is not None:
                        release()


        return evaluate

    result = _PORTS._run_training_prediction()(prepare)
    if result is None:
        return
    with _PORTS._lock():
        if (
            _PORTS.solo_sessions().get(sid) is not engine
            or engine._solo_training_revision != result['solo_revision']
        ):
            return
    _PORTS.socketio().emit('play_predictions', result, room=sid)


def on_predict_hand(data):
    sid = _PORTS.request().sid
    data = _PORTS.socket_guard()('predict_hand', data, require_player=False)
    if data is None:
        return
    raw_cards = data.get('cards')
    if not isinstance(raw_cards, list) or not raw_cards:
        return
    entries = []
    for item in raw_cards[:_PORTS._PLAY_PREDICTION_MAX_PER_REQUEST()]:
        if not isinstance(item, dict):
            continue
        try:
            instance_id = int(item.get('instance_id'))
            owner_pid = int(item.get('player_id'))
        except (TypeError, ValueError):
            continue
        try:
            target_id = int(item.get('target_player_id', -1))
        except (TypeError, ValueError):
            target_id = -1
        entries.append((owner_pid, instance_id, target_id if target_id >= 0 else None))
    if not entries:
        return
    results = {}
    # Training and Phelren engines belong to the requesting Socket.IO SID.
    with _PORTS._lock():
        solo_engine = _PORTS.solo_sessions().get(sid)
        is_training = _PORTS._is_ordinary_solo_training()(sid)
    if is_training:
        _emit_training_predictions(sid, solo_engine, entries, data)
        return
    if solo_engine is not None:
        solo_lock = _PORTS._try_acquire_solo_action()(sid, 'predict_hand')
        if solo_lock is None:
            return
        try:
            with _PORTS._lock():
                if _PORTS.solo_sessions().get(sid) is not solo_engine:
                    return
            log_len = len(getattr(solo_engine, 'log', []) or [])
            human_pid = _PORTS._ai_test_human_player()(sid)
            if human_pid is None:
                human_pid = 0
            for owner_pid, instance_id, target_id in entries:
                key = (f'solo:{sid}', log_len, owner_pid, instance_id, int(target_id if target_id is not None else -1))
                cached = _PORTS._PLAY_PREDICTION_CACHE().get(key)
                if cached is not None:
                    _PORTS._PLAY_PREDICTION_CACHE().move_to_end(key)
                    prediction = cached
                elif owner_pid != human_pid:
                    prediction = {'ok': False, 'error': 'not-visible'}
                else:
                    prediction = solo_engine.simulate_card_play_prediction(
                        owner_pid,
                        instance_id,
                        _play_prediction_choice_for_target(target_id),
                    )
                    _PORTS._PLAY_PREDICTION_CACHE()[key] = prediction
                    while len(_PORTS._PLAY_PREDICTION_CACHE()) > _PORTS._PLAY_PREDICTION_CACHE_MAX():
                        _PORTS._PLAY_PREDICTION_CACHE().popitem(last=False)
                results[f'{owner_pid}:{instance_id}:{target_id if target_id is not None else -1}'] = prediction
        finally:
            solo_lock.release()
        _PORTS.socketio().emit('play_predictions', {'predictions': results, 'log_len': log_len, 'room_id': None}, room=sid)
        return
    results = {}
    with _PORTS._lock():
        if sid not in _PORTS.players():
            return
        player = _PORTS.players()[sid]
        room = _PORTS.rooms().get(player.get('room_id'))
        if room is None or getattr(room, 'engine', None) is None:
            return
        room_id = getattr(room, 'room_id', '?')
        log_len = len(getattr(room.engine, 'log', []) or [])
    for owner_pid, instance_id, target_id in entries:
        with _PORTS._lock():
            if sid not in _PORTS.players() or _PORTS.players()[sid].get('room_id') != player.get('room_id'):
                return
            room = _PORTS.rooms().get(player.get('room_id'))
            engine = getattr(room, 'engine', None) if room is not None else None
            if engine is None:
                return
            log_len = len(getattr(engine, 'log', []) or [])
            key = _play_prediction_cache_key(room, log_len, owner_pid, instance_id, target_id)
            cached = _PORTS._PLAY_PREDICTION_CACHE().get(key)
            if cached is not None:
                _PORTS._PLAY_PREDICTION_CACHE().move_to_end(key)
                prediction = cached
            else:
                viewer_pid = _requester_prediction_view_pid(room, sid)
                if viewer_pid is None:
                    prediction = {'ok': False, 'error': 'no-view'}
                elif instance_id not in _visible_hand_instance_ids(engine, viewer_pid, owner_pid):
                    prediction = {'ok': False, 'error': 'not-visible'}
                else:
                    prediction = engine.simulate_card_play_prediction(
                        owner_pid,
                        instance_id,
                        _play_prediction_choice_for_target(target_id),
                    )
                    _PORTS._PLAY_PREDICTION_CACHE()[key] = prediction
                    while len(_PORTS._PLAY_PREDICTION_CACHE()) > _PORTS._PLAY_PREDICTION_CACHE_MAX():
                        _PORTS._PLAY_PREDICTION_CACHE().popitem(last=False)
        results[f'{owner_pid}:{instance_id}:{target_id if target_id is not None else -1}'] = prediction
    _PORTS.socketio().emit(
        'play_predictions',
        {
            'predictions': results,
            'log_len': log_len,
            'room_id': room_id,
        },
        room=sid,
    )


def on_play_card(data):
    sid = _PORTS.request().sid
    data = _PORTS.socket_guard()('play_card', data, require_player=True)
    if data is None:
        return
    try:
        card_instance_id = _PORTS.validate_instance_id()(data.get('card_instance_id'), name='card_instance_id')
        choice = _PORTS.validate_choice_payload()(data.get('choice'))
        target_player_id = _PORTS.validate_int()(data.get('target_player_id', -1), default=-1, minimum=-1, maximum=16, name='target_player_id')
    except ValueError as exc:
        _PORTS._security_illegal()(sid, 'play_card', str(exc))
        return
    with _PORTS._lock():
        if sid not in _PORTS.players():
            return
        player = _PORTS.players()[sid]
        player_name = player.get('nickname', '?')
        room_id = player.get('room_id')
        room = _PORTS.rooms().get(room_id)
        if room is None:
            return
        pidx = room.player_index(sid)
        if pidx < 0:
            return
        engine = room.engine
    if _PORTS.reject_stale_room_event_context()(sid, 'play_card', data, room, pidx):
        return
    busy_lock = _PORTS._try_acquire_room_action()(room, sid, 'play_card', pidx)
    if busy_lock is None:
        return
    try:
        reject_code = combat_action_precheck(engine, pidx, event_name='play_card')
        if reject_code:
            _PORTS.soft_reject()(sid, 'play_card', reject_code, room=room, pidx=pidx, send_state=True)
            return
        hand = getattr(engine.players[pidx], 'hand', [])
        if not any(str(getattr(c, 'instance_id', '')) == str(card_instance_id) for c in hand):
            _PORTS.soft_reject()(sid, 'play_card', 'STATE_VERSION_OLD', room=room, pidx=pidx, send_state=True)
            return
        replay_def_id = ''
        try:
            replay_card = next((c for c in getattr(engine.players[pidx], 'hand', []) if str(getattr(c, 'instance_id', '')) == str(card_instance_id)), None)
            replay_def_id = getattr(replay_card, 'def_id', '') or ''
        except Exception:
            replay_def_id = ''
        capture_payload = {
            'card_instance_id': card_instance_id,
            'choice': choice,
        }
        if target_player_id >= 0:
            capture_payload['target_player_id'] = target_player_id
        ai_decision = _PORTS.capture_room_ai_training_decision()(
            room,
            pidx,
            'play_card',
            capture_payload,
        )
        if room.mode == '2v2':
            if target_player_id >= 0:
                choice = dict(choice or {})
                choice.setdefault('target_player', target_player_id)
                choice.setdefault('target_player_id', target_player_id)
                choice.setdefault('target_id', target_player_id)
            result = engine.play_card(pidx, card_instance_id, target_player_id=target_player_id, choice=choice)
        else:
            if target_player_id >= 0:
                choice = dict(choice or {})
                choice.setdefault('target_player', target_player_id)
                choice.setdefault('target_player_id', target_player_id)
                choice.setdefault('target_id', target_player_id)
            result = engine.play_card(pidx, card_instance_id, choice)
        # 反馈 #374 诊断：root 装备牌完整打出（无待选/待响应）后既没进装备区、
        # 反而出现在弃牌堆——偶发「装备被吞」目前无迹可查，先留痕定位路径。
        # 自毁型装备正常走这里也会记一条 warning，量小可接受。
        try:
            if (
                result.get('success')
                and not result.get('needs_choice')
                and not result.get('needs_response')
                and not result.get('needs_v2_ui')
                and not result.get('needs_ally_consent')
                and isinstance(result.get('card'), dict)
                and str(result['card'].get('card_type') or '') == 'root'
            ):
                played_iid = result['card'].get('instance_id')
                ps = engine.players[pidx]
                in_equip = any(
                    getattr(getattr(eq, 'card_instance', None), 'instance_id', None) == played_iid
                    for eq in (ps.equipment or [])
                )
                in_discard = any(
                    getattr(c, 'instance_id', None) == played_iid for c in (ps.discard or [])
                )
                in_hand = any(
                    getattr(c, 'instance_id', None) == played_iid for c in (ps.hand or [])
                )
                if in_discard and not in_equip:
                    _PORTS.admin_event()(
                        'warning',
                        f'root card landed in discard after play def={result["card"].get("def_id")!r} '
                        f'room={getattr(room, "room_id", "?")} player={pidx}',
                        room_id=getattr(room, 'room_id', None),
                    )
                elif not in_equip and not in_discard and not in_hand:
                    # R-29183 类问题（使用了花朵但不装备、卡也无去向）：
                    # 完整打出后装备区/弃牌堆/手牌都找不到——比"被吞"更严重，
                    # 必须留痕定位。
                    _PORTS.admin_event()(
                        'warning',
                        f'root card vanished after play def={result["card"].get("def_id")!r} '
                        f'room={getattr(room, "room_id", "?")} player={pidx}',
                        room_id=getattr(room, 'room_id', None),
                    )
        except Exception:
            pass
        _PORTS._stamp_pending_interactions()(room)
    finally:
        busy_lock.release()
    completed_play_for_timer = (
        result.get('needs_response')
        or (
            result.get('success')
            and not result.get('needs_choice')
            and not result.get('needs_v2_ui')
            and not result.get('needs_ally_consent')
        )
    )
    if completed_play_for_timer:
        _PORTS._add_room_action_timer_bonus()(room, expected_player=pidx)
        with _PORTS._lock():
            _PORTS._sync_room_action_timer_after_state_change()(room)
        _PORTS.emit_turn_timer_update()(room)
    if completed_play_for_timer:
        _PORTS.record_valid_player_action()(room, pidx, 'play_card')
    if result.get('success') and result.get('card') and not result.get('needs_choice'):
        _emit_classic_card_played(room, pidx, result.get('card') or {}, choice)
    if result.get('success') or result.get('needs_ally_consent') or result.get('needs_response') or result.get('needs_v2_ui'):
        replay_action_payload = {
            'card_instance_id': card_instance_id,
            'def_id': replay_def_id,
            'target_player_id': target_player_id,
            'choice': choice,
            'result': result,
        }
        if result.get('needs_ally_consent'):
            replay_action_payload['ally_consent_request'] = {
                'card': result.get('card') or {},
                'from_player': pidx,
                'from_name': player_name,
            }
        replay_action_payload = _PORTS.enrich_replay_interaction_payload()(room, replay_action_payload, result)
        _PORTS.record_room_replay_action()(
            room,
            'play_card',
            pidx,
            replay_action_payload,
            ai_decision=ai_decision,
        )
    if result.get('needs_ally_consent'):
        _PORTS.broadcast_game_state()(room)
        target_pidx = result.get('target_player_id')
        if isinstance(target_pidx, int) and 0 <= target_pidx < len(room.player_sids):
            target_sid = room.player_sids[target_pidx]
            if _PORTS.room_player_session_is_current()(room, target_sid):
                _PORTS.socketio().emit('ally_consent_request', {
                    'card': result.get('card'),
                    'from_player': pidx,
                    'from_name': player_name,
                    **_PORTS.room_event_context()(room),
                }, room=target_sid)
            else:
                room.engine.pending_ally_request = None
                _PORTS.emit()('server_error', {'message': 'Teammate is not online'})
    elif result.get('needs_response'):
        _PORTS.broadcast_game_state()(room)
        _PORTS.emit_or_resolve_pending_response()(room, reason='play_card')
    elif result.get('needs_choice'):
        _PORTS.broadcast_game_state()(room)
        # 反馈 #167：把真正的 pending_choice 作为请求内容（而不是用 resolve 的返回值），
        # 否则引擎只回 ``needs_choice`` 时这里会发出一份空的选择请求，把客户端上
        # 刚弹出的真实选择窗口顶掉。
        live_pending = getattr(engine, 'pending_choice', None)
        choice_payload = _PORTS.build_choice_request_payload()(
            live_pending if isinstance(live_pending, dict) and live_pending else result
        )
        choice_payload.update(_PORTS.room_event_context()(room))
        _PORTS.socketio().emit('choice_request', choice_payload, room=sid)
    elif result.get('needs_v2_ui'):
        _PORTS.broadcast_game_state()(room)
        _PORTS.emit_room_v2_ui_request()(room)
    elif result.get('success'):
        _PORTS.broadcast_game_state()(room)
    else:
        code = _PORTS.normalize_soft_reject_code()(result.get('error')) or 'CARD_NOT_PLAYABLE_NOW'
        _PORTS.soft_reject()(sid, 'play_card', code, result.get('error', 'Operation failed'), room=room, pidx=pidx, send_state=True)


def on_response(data):
    sid = _PORTS.request().sid
    data = _PORTS.socket_guard()('response', data, require_player=True)
    if data is None:
        return
    try:
        raw_card_id = data.get('card_instance_id')
        card_instance_id = None if raw_card_id in (None, '', 'none') else _PORTS.validate_instance_id()(raw_card_id, name='card_instance_id', required=False)
    except ValueError as exc:
        _PORTS._security_illegal()(sid, 'response', str(exc))
        return
    with _PORTS._lock():
        if sid not in _PORTS.players():
            return
        player = _PORTS.players()[sid]
        room_id = player.get('room_id')
        room = _PORTS.rooms().get(room_id)
        if room is None:
            return
        pidx = room.player_index(sid)
        if pidx < 0:
            return
        engine = room.engine
    if _PORTS.reject_stale_room_event_context()(sid, 'response', data, room, pidx):
        return
    # 反制窗口 2s 保底：窗口开启 2s 内到达的响应压到整 2s 再处理（2s 内
    # 完成响应也 2s 时结束暂停）；2s 后随到随结，5s 上限由服务端定时器兜底。
    with _PORTS._lock():
        pending_early = getattr(engine, 'pending_response', None)
        hold_seconds = _PORTS._response_window_hold_seconds()(pending_early)
    if hold_seconds > 0:
        _PORTS.socketio().sleep(hold_seconds)
    # 2s 点位可能多个响应同时醒来竞争房间锁：短暂重试，避免响应被静默丢弃
    busy_lock = None
    for _attempt in range(10):
        busy_lock = _PORTS._try_acquire_room_action()(room, sid, 'response', pidx)
        if busy_lock is not None:
            break
        _PORTS.socketio().sleep(0.2)
    if busy_lock is None:
        return
    try:
        pending_response = getattr(engine, 'pending_response', None)
        if not pending_response:
            _PORTS.soft_reject()(sid, 'response', 'RESPONSE_NOT_EXPECTED', room=room, pidx=pidx, send_state=True)
            return
        if pending_response.get('forced_wait'):
            # 强制等待窗不收响应（本就无人可反制）
            _PORTS.soft_reject()(sid, 'response', 'RESPONSE_NOT_EXPECTED', room=room, pidx=pidx, send_state=True)
            return
        if room.mode == '2v2':
            allowed = pidx in _PORTS._pending_response_responder_ids()(room, pending_response)
        else:
            try:
                allowed = pidx == 1 - int(pending_response.get('player_id', -1))
            except Exception:
                allowed = False
        if not allowed:
            _PORTS.soft_reject()(sid, 'response', 'RESPONSE_NOT_EXPECTED', room=room, pidx=pidx, send_state=True)
            return
        replay_def_id = ''
        try:
            replay_card = next((c for c in getattr(engine.players[pidx], 'hand', []) if str(getattr(c, 'instance_id', '')) == str(card_instance_id)), None)
            replay_def_id = getattr(replay_card, 'def_id', '') or ''
        except Exception:
            replay_def_id = ''
        ai_decision = _PORTS.capture_room_ai_training_decision()(
            room,
            pidx,
            'response',
            {'card_instance_id': card_instance_id},
        )
        result = engine.handle_response(pidx, card_instance_id)
        if not isinstance(result, dict) or not result.get('success'):
            error = result.get('error') if isinstance(result, dict) else None
            _PORTS.soft_reject()(
                sid,
                'response',
                _PORTS.normalize_soft_reject_code()(error) or 'CARD_NOT_PLAYABLE_NOW',
                error or '反制失败',
                room=room,
                pidx=pidx,
                send_state=True,
            )
            return
        _PORTS._stamp_pending_interactions()(room)
    finally:
        busy_lock.release()
    if card_instance_id:
        _PORTS.record_valid_player_action()(room, pidx, 'response')
    _PORTS.record_room_replay_action()(
        room,
        'response',
        pidx,
        _PORTS.enrich_replay_interaction_payload()(room, {
            'card_instance_id': card_instance_id,
            'def_id': replay_def_id,
        }),
        ai_decision=ai_decision,
    )
    with _PORTS._lock():
        _PORTS._sync_room_action_timer_after_state_change()(room)
    _PORTS.emit_turn_timer_update()(room)
    _PORTS.broadcast_game_state()(room)
    _PORTS.emit_pending_interaction_after_state_change()(room, reason='response_chain')


def on_ally_consent_response(data):
    sid = _PORTS.request().sid
    data = _PORTS.socket_guard()('ally_consent_response', data, require_player=True, allow_empty=True)
    if data is None:
        return
    accepted = bool(data.get('accepted')) if data else False
    with _PORTS._lock():
        if sid not in _PORTS.players():
            return
        player = _PORTS.players()[sid]
        room_id = player.get('room_id')
        room = _PORTS.rooms().get(room_id)
        if room is None:
            return
        if room.mode != '2v2':
            return
        pidx = room.player_index(sid)
        if pidx < 0:
            return
        engine = room.engine
    if _PORTS.reject_stale_room_event_context()(sid, 'ally_consent_response', data, room, pidx):
        return
    busy_lock = _PORTS._try_acquire_room_action()(room, sid, 'ally_consent_response', pidx)
    if busy_lock is None:
        return
    try:
        if not getattr(engine, 'pending_ally_request', None):
            _PORTS.soft_reject()(sid, 'ally_consent_response', 'NO_PENDING_CHOICE', '没有待同意的队友用牌', room=room, pidx=pidx, send_state=True)
            return
        requester_id = _PORTS._pending_player_id()(getattr(engine, 'pending_ally_request', None), None)
        result = engine.handle_ally_consent(pidx, accepted)
        _PORTS._stamp_pending_interactions()(room)
    finally:
        busy_lock.release()
    if result.get('success') or result.get('needs_response') or result.get('needs_choice') or result.get('needs_v2_ui') or not accepted:
        _PORTS.record_room_replay_action()(room, 'ally_consent_response', pidx, _PORTS.enrich_replay_interaction_payload()(room, {
            'accepted': accepted,
            'result': result,
        }, result))
    with _PORTS._lock():
        _PORTS._sync_room_action_timer_after_state_change()(room)
    _PORTS.emit_turn_timer_update()(room)
    if result.get('needs_response'):
        _PORTS._add_room_action_timer_bonus()(room, expected_player=requester_id)
        _PORTS.broadcast_game_state()(room)
        _PORTS.emit_or_resolve_pending_response()(room, reason='ally_consent')
    elif result.get('needs_choice'):
        _PORTS.broadcast_game_state()(room)
        requester_sid = room.player_sids[result.get('player_id', engine.current_player)] if result.get('player_id') is not None else sid
        if _PORTS.room_player_session_is_current()(room, requester_sid):
            choice_payload = _PORTS.build_choice_request_payload()(result)
            choice_payload.update(_PORTS.room_event_context()(room))
            _PORTS.socketio().emit('choice_request', choice_payload, room=requester_sid)
    elif result.get('needs_v2_ui'):
        _PORTS.broadcast_game_state()(room)
        _PORTS.emit_room_v2_ui_request()(room)
    elif not result.get('success'):
        _PORTS.emit()('server_error', {'message': result.get('error', 'Operation failed')})
    else:
        if accepted:
            _PORTS._add_room_action_timer_bonus()(room, expected_player=requester_id)
            _PORTS.emit_turn_timer_update()(room)
        _PORTS.broadcast_game_state()(room)


def on_resolve_choice(data):
    sid = _PORTS.request().sid
    data = _PORTS.socket_guard()('resolve_choice', data, require_player=True)
    if data is None:
        return
    try:
        choice = _PORTS.validate_choice_payload()(data.get('choice'))
    except ValueError as exc:
        _PORTS._security_illegal()(sid, 'resolve_choice', str(exc))
        return
    with _PORTS._lock():
        if sid not in _PORTS.players():
            return
        player = _PORTS.players()[sid]
        room_id = player.get('room_id')
        room = _PORTS.rooms().get(room_id)
        if room is None:
            return
        pidx = room.player_index(sid)
        if pidx < 0:
            return
        engine = room.engine
    if _PORTS.reject_stale_room_event_context()(sid, 'resolve_choice', data, room, pidx):
        return
    busy_lock = _PORTS._try_acquire_room_action()(room, sid, 'resolve_choice', pidx)
    if busy_lock is None:
        return
    try:
        pending = getattr(engine, 'pending_choice', None)
        if not pending:
            _PORTS.admin_event()('player', f'ignored stale resolve_choice without pending choice room={room_id}', sid=sid, room_id=room_id)
            _PORTS.send_game_state_to()(room, pidx)
            return
        try:
            pending_player_id = int(pending.get('player_id', pidx))
        except Exception:
            pending_player_id = pidx
        if pending_player_id != pidx:
            _PORTS.admin_event()('player', f'ignored resolve_choice from non-pending player room={room_id} pending={pending_player_id} got={pidx}', sid=sid, room_id=room_id)
            _PORTS.send_game_state_to()(room, pidx)
            return
        ai_decision = _PORTS.capture_room_ai_training_decision()(
            room,
            pidx,
            'resolve_choice',
            {'choice': choice},
        )
        result = engine.resolve_choice(pidx, choice)
        _PORTS._stamp_pending_interactions()(room)
    finally:
        busy_lock.release()
    if not result.get('cancelled'):
        _PORTS.record_valid_player_action()(room, pidx, 'resolve_choice')
    _PORTS.record_room_replay_action()(
        room,
        'resolve_choice',
        pidx,
        _PORTS.enrich_replay_interaction_payload()(room, {
            'choice': choice,
            'result': result,
        }, result),
        ai_decision=ai_decision,
    )
    with _PORTS._lock():
        _PORTS._sync_room_action_timer_after_state_change()(room)
    if result.get('needs_response'):
        _PORTS._add_room_action_timer_bonus()(room, expected_player=pidx)
        _PORTS.emit_turn_timer_update()(room)
        _PORTS.broadcast_game_state()(room)
        _PORTS.emit_or_resolve_pending_response()(room, reason='resolve_choice')
    elif result.get('needs_choice'):
        _PORTS.broadcast_game_state()(room)
        choice_payload = _PORTS.build_choice_request_payload()(result)
        choice_payload.update(_PORTS.room_event_context()(room))
        _PORTS.socketio().emit('choice_request', choice_payload, room=sid)
    elif result.get('needs_v2_ui'):
        _PORTS.broadcast_game_state()(room)
        _PORTS.emit_room_v2_ui_request()(room)
    elif result.get('success'):
        _PORTS._add_room_action_timer_bonus()(room, expected_player=pidx)
        _PORTS.emit_turn_timer_update()(room)
        _PORTS.broadcast_game_state()(room)
    elif result.get('cancelled'):
        _PORTS.broadcast_game_state()(room)
    else:
        code = _PORTS.normalize_soft_reject_code()(result.get('error')) or 'NO_PENDING_CHOICE'
        if code == 'NO_PENDING_CHOICE':
            _PORTS.admin_event()('player', f'ignored stale resolve_choice result room={room_id} error={result.get("error")}', sid=sid, room_id=room_id)
            _PORTS.send_game_state_to()(room, pidx)
            return
        _PORTS.soft_reject()(sid, 'resolve_choice', code, result.get('error', 'Operation failed'), room=room, pidx=pidx, send_state=True)


def on_v2_ui_response(data):
    sid = _PORTS.request().sid
    data = _PORTS.socket_guard()('v2_ui_response', data, require_player=True)
    if data is None:
        return
    try:
        request_id = _PORTS.validate_str()(data.get('request_id', ''), max_len=80, pattern=r'[A-Za-z0-9_.:\-]*', name='request_id')
        values = _PORTS.validate_choice_payload()(data.get('values'))
        button = _PORTS.validate_str()(data.get('button', ''), max_len=80, pattern=r'[A-Za-z0-9_.:\-]*', name='button')
        clean_data = dict(data)
        clean_data['request_id'] = request_id
        clean_data['values'] = values
        clean_data['button'] = button
    except ValueError as exc:
        _PORTS._security_illegal()(sid, 'v2_ui_response', str(exc))
        return
    with _PORTS._lock():
        if sid not in _PORTS.players():
            return
        player = _PORTS.players()[sid]
        room_id = player.get('room_id')
        room = _PORTS.rooms().get(room_id)
        if room is None:
            return
        pidx = room.player_index(sid)
        if pidx < 0:
            return
        engine = room.engine
    if _PORTS.reject_stale_room_event_context()(sid, 'v2_ui_response', data, room, pidx):
        return
    busy_lock = _PORTS._try_acquire_room_action()(room, sid, 'v2_ui_response', pidx)
    if busy_lock is None:
        return
    try:
        pending = getattr(engine, 'pending_v2_ui', None)
        if not pending:
            _PORTS.soft_reject()(sid, 'v2_ui_response', 'PENDING_V2_UI', '没有待处理窗口', room=room, pidx=pidx, send_state=True)
            return
        try:
            pending_player_id = int(pending.get('player_id', pidx))
        except Exception:
            pending_player_id = pidx
        if pending_player_id != pidx or str(pending.get('request_id', '')) != str(request_id):
            _PORTS.soft_reject()(sid, 'v2_ui_response', 'PENDING_V2_UI', '窗口状态已更新', room=room, pidx=pidx, send_state=True)
            return
        ai_decision = _PORTS.capture_room_ai_training_decision()(
            room,
            pidx,
            'v2_ui_response',
            {'button': button, 'values': values},
        )
        _PORTS._cancel_v2_ui_timeout()(('room', room.room_id), request_id)
        result = engine.handle_v2_ui_response(pidx, request_id, clean_data)
        _PORTS._stamp_pending_interactions()(room)
    finally:
        busy_lock.release()
    _PORTS.record_room_replay_action()(
        room,
        'v2_ui_response',
        pidx,
        _PORTS.enrich_replay_interaction_payload()(room, {
            'request_id': request_id,
            'button': button,
            'values': values,
            'result': result,
        }, result),
        ai_decision=ai_decision,
    )
    with _PORTS._lock():
        _PORTS._sync_room_action_timer_after_state_change()(room)
    _PORTS.emit_turn_timer_update()(room)
    if result.get('needs_v2_ui'):
        _PORTS.broadcast_game_state()(room)
        _PORTS.emit_room_v2_ui_request()(room)
    elif result.get('success'):
        if not result.get('cancelled') and str(button).lower() not in ('cancel', 'close', 'timeout'):
            _PORTS._add_room_action_timer_bonus()(room, expected_player=pidx)
            _PORTS.emit_turn_timer_update()(room)
        _PORTS.broadcast_game_state()(room)
    else:
        code = _PORTS.normalize_soft_reject_code()(result.get('error')) or 'PENDING_V2_UI'
        _PORTS.soft_reject()(sid, 'v2_ui_response', code, result.get('error', 'Operation failed'), room=room, pidx=pidx, send_state=True)
        # Round 85 / 批次 CG：校验失败的窗口不关，重新推给玩家改（超时也重新排）。
        if result.get('keep_window'):
            with _PORTS._lock():
                if getattr(engine, 'pending_v2_ui', None):
                    _PORTS.emit_room_v2_ui_request()(room)
                    _PORTS._schedule_v2_ui_timeout()(
                        ('room', room.room_id), engine,
                        engine.pending_v2_ui.get('player_id'),
                        engine.pending_v2_ui.get('request_id'),
                        engine.pending_v2_ui.get('timeout_ms', 0),
                    )


def on_use_trigger(data):
    sid = _PORTS.request().sid
    data = _PORTS.socket_guard()('use_trigger', data, require_player=True)
    if data is None:
        return
    try:
        equipment_instance_id = _PORTS.validate_instance_id()(data.get('equipment_instance_id'), name='equipment_instance_id')
        target_player_id = _PORTS.validate_int()(data.get('target_player_id', -1), default=-1, minimum=-1, maximum=16, name='target_player_id')
    except ValueError as exc:
        _PORTS._security_illegal()(sid, 'use_trigger', str(exc))
        return
    with _PORTS._lock():
        if sid not in _PORTS.players():
            return
        player = _PORTS.players()[sid]
        player_name = player.get('nickname', '?')
        room_id = player.get('room_id')
        room = _PORTS.rooms().get(room_id)
        if room is None:
            return
        pidx = room.player_index(sid)
        if pidx < 0:
            return
        engine = room.engine
    if _PORTS.reject_stale_room_event_context()(sid, 'use_trigger', data, room, pidx):
        return
    busy_lock = _PORTS._try_acquire_room_action()(room, sid, 'use_trigger', pidx)
    if busy_lock is None:
        return
    try:
        reject_code = combat_action_precheck(engine, pidx, event_name='use_trigger')
        if reject_code:
            _PORTS.soft_reject()(sid, 'use_trigger', reject_code, room=room, pidx=pidx, send_state=True)
            return
        replay_def_id = ''
        try:
            equipment = next((eq for eq in getattr(engine.players[pidx], 'equipment', []) if str(getattr(getattr(eq, 'card_instance', None), 'instance_id', '')) == str(equipment_instance_id)), None)
            replay_def_id = getattr(getattr(equipment, 'card_instance', None), 'def_id', '') or getattr(getattr(equipment, 'card_def', None), 'id', '') or ''
            if equipment is None:
                _PORTS.soft_reject()(sid, 'use_trigger', 'STATE_VERSION_OLD', room=room, pidx=pidx, send_state=True)
                return
        except Exception:
            replay_def_id = ''
        capture_payload = {'equipment_instance_id': equipment_instance_id}
        if target_player_id >= 0:
            capture_payload['target_player_id'] = target_player_id
        ai_decision = _PORTS.capture_room_ai_training_decision()(
            room,
            pidx,
            'use_trigger',
            capture_payload,
        )
        result = engine.use_trigger(pidx, equipment_instance_id, target_player_id=target_player_id)
        _PORTS._stamp_pending_interactions()(room)
    finally:
        busy_lock.release()
    if result.get('success') or result.get('needs_ally_consent') or result.get('needs_choice') or result.get('needs_response') or result.get('needs_v2_ui'):
        _PORTS.record_valid_player_action()(room, pidx, 'use_trigger')
        trigger_replay_payload = {
            'equipment_instance_id': equipment_instance_id,
            'def_id': replay_def_id,
            'target_player_id': target_player_id,
            'result': result,
        }
        if result.get('needs_ally_consent'):
            trigger_replay_payload['ally_consent_request'] = {
                'card': result.get('card') or {},
                'from_player': pidx,
                'from_name': player_name,
            }
        _PORTS.record_room_replay_action()(
            room,
            'use_trigger',
            pidx,
            _PORTS.enrich_replay_interaction_payload()(room, trigger_replay_payload, result),
            ai_decision=ai_decision,
        )
        with _PORTS._lock():
            _PORTS._sync_room_action_timer_after_state_change()(room)
        _PORTS.emit_turn_timer_update()(room)
    if result.get('needs_ally_consent'):
        _PORTS.broadcast_game_state()(room)
        target_pidx = result.get('target_player_id')
        if isinstance(target_pidx, int) and 0 <= target_pidx < len(room.player_sids):
            target_sid = room.player_sids[target_pidx]
            if _PORTS.room_player_session_is_current()(room, target_sid):
                _PORTS.socketio().emit('ally_consent_request', {
                    'card': result.get('card'),
                    'from_player': pidx,
                    'from_name': player_name,
                    **_PORTS.room_event_context()(room),
                }, room=target_sid)
            else:
                engine.pending_ally_request = None
                _PORTS.emit()('server_error', {'message': 'Teammate is not online'})
    elif result.get('needs_response'):
        _PORTS._add_room_action_timer_bonus()(room, expected_player=pidx)
        _PORTS.broadcast_game_state()(room)
        _PORTS.emit_or_resolve_pending_response()(room, reason='use_trigger')
    elif result.get('needs_v2_ui'):
        _PORTS.broadcast_game_state()(room)
        _PORTS.emit_room_v2_ui_request()(room)
    elif result.get('success'):
        _PORTS.broadcast_game_state()(room)
    else:
        code = _PORTS.normalize_soft_reject_code()(result.get('error')) or 'TRIGGER_NOT_PLAYABLE_NOW'
        _PORTS.soft_reject()(sid, 'use_trigger', code, result.get('error', 'Operation failed'), room=room, pidx=pidx, send_state=True)


def on_urf_replace_card(data):
    sid = _PORTS.request().sid
    data = _PORTS.socket_guard()('urf_replace_card', data, require_player=True)
    if data is None:
        return
    try:
        card_instance_id = _PORTS.validate_instance_id()(data.get('card_instance_id'), name='card_instance_id')
    except ValueError as exc:
        _PORTS._security_illegal()(sid, 'urf_replace_card', str(exc))
        return
    with _PORTS._lock():
        if sid not in _PORTS.players():
            return
        room_id = _PORTS.players()[sid].get('room_id')
        room = _PORTS.rooms().get(room_id)
        if room is None or room.mode != 'urf':
            return
        pidx = room.player_index(sid)
        if pidx < 0:
            return
    busy_lock = _PORTS._try_acquire_room_action()(room, sid, 'urf_replace_card', pidx)
    if busy_lock is None:
        return
    try:
        result = room.engine.replace_hand_card(pidx, card_instance_id)
        _PORTS._stamp_pending_interactions()(room)
    finally:
        busy_lock.release()
    if result.get('success'):
        _PORTS.record_valid_player_action()(room, pidx, 'urf_replace_card')
        _PORTS.record_room_replay_action()(room, 'urf_replace_card', pidx, {'card_instance_id': card_instance_id})
        _PORTS.broadcast_game_state()(room)
    else:
        code = _PORTS.normalize_soft_reject_code()(result.get('error')) or 'CARD_NOT_PLAYABLE_NOW'
        _PORTS.soft_reject()(sid, 'urf_replace_card', code, result.get('error', 'Operation failed'), room=room, pidx=pidx, send_state=True)


def on_urf_sell_equipment(data):
    sid = _PORTS.request().sid
    data = _PORTS.socket_guard()('urf_sell_equipment', data, require_player=True)
    if data is None:
        return
    try:
        equipment_instance_id = _PORTS.validate_instance_id()(data.get('equipment_instance_id'), name='equipment_instance_id')
    except ValueError as exc:
        _PORTS._security_illegal()(sid, 'urf_sell_equipment', str(exc))
        return
    with _PORTS._lock():
        if sid not in _PORTS.players():
            return
        room_id = _PORTS.players()[sid].get('room_id')
        room = _PORTS.rooms().get(room_id)
        if room is None or room.mode != 'urf':
            return
        pidx = room.player_index(sid)
        if pidx < 0:
            return
    busy_lock = _PORTS._try_acquire_room_action()(room, sid, 'urf_sell_equipment', pidx)
    if busy_lock is None:
        return
    try:
        result = room.engine.sell_equipment(pidx, equipment_instance_id)
        _PORTS._stamp_pending_interactions()(room)
    finally:
        busy_lock.release()
    if result.get('success'):
        _PORTS.record_valid_player_action()(room, pidx, 'urf_sell_equipment')
        _PORTS.record_room_replay_action()(room, 'urf_sell_equipment', pidx, {'equipment_instance_id': equipment_instance_id})
        _PORTS.broadcast_game_state()(room)
    else:
        code = _PORTS.normalize_soft_reject_code()(result.get('error')) or 'TRIGGER_NOT_PLAYABLE_NOW'
        _PORTS.soft_reject()(sid, 'urf_sell_equipment', code, result.get('error', 'Operation failed'), room=room, pidx=pidx, send_state=True)


def on_end_turn(data):
    sid = _PORTS.request().sid
    data = _PORTS.socket_guard()('end_turn', data, require_player=True, allow_empty=True)
    if data is None:
        return
    try:
        with _PORTS._lock():
            if sid not in _PORTS.players():
                player = None
            else:
                player = _PORTS.players()[sid]
        if player is None:
            _PORTS.emit()('server_error', {'message': '玩家不在对局中'})
            return
        with _PORTS._lock():
            room_id = player.get('room_id')
            room = _PORTS.rooms().get(room_id)
            if room is None:
                room = None
            else:
                pidx = room.player_index(sid)
                engine = room.engine if pidx >= 0 else None
        if room is None:
            _PORTS.emit()('server_error', {'message': '对局不存在'})
            return
        if pidx < 0:
            _PORTS.emit()('server_error', {'message': '你不是该对局的玩家'})
            return
        if _PORTS.reject_stale_room_event_context()(sid, 'end_turn', data, room, pidx):
            return
        busy_lock = _PORTS._try_acquire_room_action()(room, sid, 'end_turn', pidx)
        if busy_lock is None:
            return
        try:
            reject_code = combat_action_precheck(engine, pidx, event_name='end_turn')
            if reject_code:
                _PORTS.soft_reject()(sid, 'end_turn', reject_code, room=room, pidx=pidx, send_state=True)
                return
            ai_decision = _PORTS.capture_room_ai_training_decision()(room, pidx, 'end_turn', {})
            result = engine.end_turn(pidx)
            _PORTS._stamp_pending_interactions()(room)
        finally:
            busy_lock.release()
        if result.get('success'):
            _PORTS.record_valid_player_action()(room, pidx, 'end_turn')
            _PORTS.record_room_replay_action()(
                room,
                'end_turn',
                pidx,
                {},
                ai_decision=ai_decision,
            )
            with _PORTS._lock():
                _PORTS._clear_room_action_timer()(room)
                _PORTS._sync_room_action_timer_after_state_change()(room)
        _PORTS.broadcast_game_state()(room)
        if result.get('success') and getattr(engine, 'pending_response', None):
            _PORTS.emit_or_resolve_pending_response()(room, reason='end_turn')
        if result.get('success'):
            _PORTS.emit_turn_timer_update()(room)
        if not result.get('success'):
            code = _PORTS.normalize_soft_reject_code()(result.get('error')) or 'END_TURN_NOT_ALLOWED_NOW'
            _PORTS.soft_reject()(sid, 'end_turn', code, result.get('error', 'Operation failed'), room=room, pidx=pidx, send_state=False)
    except Exception as e:
        import traceback
        traceback.print_exc()
        _PORTS.emit()('server_error', {'message': '结束回合失败，请稍后重试'})


def on_surrender(data):
    sid = _PORTS.request().sid
    data = _PORTS.socket_guard()('surrender', data, require_player=True, allow_empty=True)
    if data is None:
        return
    if sid in _PORTS.ai_test_sessions():
        # AI 原生运算挂起期间也必须能投降：直接强制终结会话，
        # 迟到的运算结果会被身份校验丢弃——不再把玩家锁死在对局里。
        with _PORTS._lock():
            _pending_meta = _PORTS.ai_test_sessions().get(sid)
        if _PORTS._phelren_native_completion_pending()(_pending_meta):
            _PORTS._force_abandon_ai_test_session()(
                sid,
                reason='surrender_during_native_call',
                notify_message='已投降，对局结束',
            )
            return
        action_lock = _PORTS._try_acquire_solo_action()(sid, 'surrender')
        if action_lock is None:
            return
        try:
            with _PORTS._lock():
                engine = _PORTS.solo_sessions().get(sid)
                meta = _PORTS.ai_test_sessions().get(sid)
            if engine is None or not meta:
                _PORTS.emit()('server_error', {'message': 'AI 对局不存在'})
                return
            human_player_id = int(meta.get('human_player_id', 0))
            result = engine.surrender(human_player_id)
            if not result.get('success'):
                _PORTS.emit()('server_error', {'message': result.get('error', '投降失败')})
                return
            _PORTS._record_ai_test_replay_action()(
                sid,
                'surrender',
                human_player_id,
                {},
                result,
                engine=engine,
            )
            meta['thinking'] = False
            _PORTS._emit_ai_test_phase()(sid, meta, 'game_over')
            _PORTS.send_solo_state()(sid, human_player_id)
        finally:
            action_lock.release()
        return
    try:
        with _PORTS._lock():
            if sid not in _PORTS.players():
                _PORTS.emit()('server_error', {'message': '玩家不在对局中'})
                return
            player = _PORTS.players()[sid]
            room_id = player.get('room_id')
            if room_id is None or room_id not in _PORTS.rooms():
                _PORTS.emit()('server_error', {'message': '对局不存在'})
                return
            room = _PORTS.rooms()[room_id]
            pidx = room.player_index(sid)
            if pidx < 0:
                _PORTS.emit()('server_error', {'message': '你不是该对局的玩家'})
                return
            engine = room.engine
            if _PORTS.reject_stale_room_event_context()(sid, 'surrender', data, room, pidx):
                return
            def finalize_surrender(skip_reason=None):
                result = engine.surrender(pidx)
                if result.get('success'):
                    room._ended_by_surrender = True
                    room._surrender_player_indices = [pidx]
                    replay_payload = {'result': result}
                    if skip_reason:
                        replay_payload['teammate_consent_skipped'] = skip_reason
                    _PORTS.record_room_replay_action()(room, 'surrender', pidx, replay_payload)
                    _PORTS.broadcast_game_state()(room)
                    for psid in room.player_sids:
                        if _PORTS.room_player_session_is_current()(room, psid):
                            _PORTS.emit_room_game_phase()(room, psid, 'game_over')
                else:
                    _PORTS.emit()('server_error', {'message': result.get('error', '投降失败')})
                return result

            if room.mode == '2v2':
                teammate_id = engine.get_teammate(pidx) if hasattr(engine, 'get_teammate') else -1
                if teammate_id < 0 or teammate_id >= len(room.player_sids):
                    _PORTS.emit()('server_error', {'message': 'Surrender requires a teammate'})
                    return
                teammate_sid = room.player_sids[teammate_id]
                teammate_offline = (
                    not _PORTS.room_player_session_is_current()(room, teammate_sid)
                    or teammate_sid in room.disconnected_players
                )
                teammate_dead = False
                try:
                    teammate_dead = engine.players[teammate_id].health <= 0
                except Exception:
                    teammate_dead = teammate_id in getattr(room, 'disconnect_timeout_defeated', set())
                if teammate_offline and teammate_dead:
                    skip_reason = 'dead_teammate_offline'
                    if teammate_id in getattr(room, 'disconnect_timeout_defeated', set()):
                        skip_reason = 'disconnect_timeout_defeated'
                    finalize_surrender(skip_reason=skip_reason)
                    return
                if teammate_offline:
                    _PORTS.emit()('server_error', {'message': 'Teammate is not online'})
                    return
                now = _PORTS.time().time()
                pending = getattr(room, 'pending_surrender_request', None)
                if pending:
                    if now - float(pending.get('time', 0)) < 15:
                        _PORTS.emit()('server_error', {'message': 'A surrender request is already pending'})
                        return
                    room.pending_surrender_request = None
                room.pending_surrender_request = {
                    'player_id': pidx,
                    'target_player_id': teammate_id,
                    'time': now,
                }
                _PORTS.socketio().emit('surrender_consent_waiting', _PORTS.room_event_context()(room), room=sid)
                _PORTS.socketio().emit('surrender_consent_request', {
                    'from_player': pidx,
                    'from_name': player.get('nickname', f'Player {pidx + 1}'),
                    **_PORTS.room_event_context()(room),
                }, room=teammate_sid)
                return
            finalize_surrender()
    except Exception as e:
        import traceback
        traceback.print_exc()
        _PORTS.emit()('server_error', {'message': '投降失败，请稍后重试'})


def on_surrender_consent_response(data):
    sid = _PORTS.request().sid
    data = _PORTS.socket_guard()('surrender_consent_response', data, require_player=True, allow_empty=True)
    if data is None:
        return
    accepted = bool((data or {}).get('accepted'))
    try:
        with _PORTS._lock():
            if sid not in _PORTS.players():
                _PORTS.emit()('server_error', {'message': 'Player is not in a match'})
                return
            player = _PORTS.players()[sid]
            room_id = player.get('room_id')
            if room_id is None or room_id not in _PORTS.rooms():
                _PORTS.emit()('server_error', {'message': 'Match does not exist'})
                return
            room = _PORTS.rooms()[room_id]
            if room.mode != '2v2':
                _PORTS.emit()('server_error', {'message': 'Surrender consent is only used in 2v2'})
                return
            pidx = room.player_index(sid)
            if pidx < 0:
                _PORTS.emit()('server_error', {'message': 'You are not a player in this match'})
                return
            if _PORTS.reject_stale_room_event_context()(sid, 'surrender_consent_response', data, room, pidx):
                return
            pending = getattr(room, 'pending_surrender_request', None)
            if not pending or pending.get('target_player_id') != pidx:
                _PORTS.emit()('server_error', {'message': 'No pending surrender request'})
                return
            if _PORTS.time().time() - float(pending.get('time', 0)) > 15:
                room.pending_surrender_request = None
                _PORTS.emit()('server_error', {'message': 'No pending surrender request'})
                return
            room.pending_surrender_request = None
            requester_id = int(pending.get('player_id', -1))
            requester_sid = room.player_sids[requester_id] if 0 <= requester_id < len(room.player_sids) else None
            consent_payload = {
                'accepted': accepted,
                **_PORTS.room_event_context()(room),
            }
            if not accepted:
                if requester_sid and _PORTS.room_player_session_is_current()(room, requester_sid):
                    _PORTS.socketio().emit('surrender_consent_result', consent_payload, room=requester_sid)
                _PORTS.emit()('surrender_consent_result', consent_payload)
                return
            result = room.engine.surrender(requester_id)
            if result.get('success'):
                room._ended_by_surrender = True
                room._surrender_player_indices = [requester_id]
                _PORTS.record_room_replay_action()(room, 'surrender', requester_id, {
                    'consented_by': pidx,
                    'result': result,
                })
                if requester_sid and _PORTS.room_player_session_is_current()(room, requester_sid):
                    _PORTS.socketio().emit('surrender_consent_result', consent_payload, room=requester_sid)
                _PORTS.emit()('surrender_consent_result', consent_payload)
                _PORTS.broadcast_game_state()(room)
                for psid in room.player_sids:
                    if _PORTS.room_player_session_is_current()(room, psid):
                        _PORTS.emit_room_game_phase()(room, psid, 'game_over')
            else:
                message = result.get('error', 'Surrender failed')
                if requester_sid and _PORTS.room_player_session_is_current()(room, requester_sid):
                    _PORTS.socketio().emit('server_error', {'message': message}, room=requester_sid)
                _PORTS.emit()('server_error', {'message': message})
    except Exception as e:
        import traceback
        traceback.print_exc()
        _PORTS.emit()('server_error', {'message': 'Surrender failed'})


_EVENT_HANDLERS = {
    "predict_hand": on_predict_hand,
    "play_card": on_play_card,
    "response": on_response,
    "ally_consent_response": on_ally_consent_response,
    "resolve_choice": on_resolve_choice,
    "v2_ui_response": on_v2_ui_response,
    "use_trigger": on_use_trigger,
    "urf_replace_card": on_urf_replace_card,
    "urf_sell_equipment": on_urf_sell_equipment,
    "end_turn": on_end_turn,
    "surrender": on_surrender,
    "surrender_consent_response": on_surrender_consent_response,
}

_MEASURED_EVENTS = (
    "play_card",
    "response",
    "ally_consent_response",
    "resolve_choice",
    "v2_ui_response",
    "use_trigger",
    "urf_replace_card",
    "urf_sell_equipment",
    "end_turn",
    "surrender",
    "surrender_consent_response",
)


def install_game_action_socket(ports: GameActionSocketPorts) -> None:
    """按前像顺序把迁出的处理器注册回宿主 socketio，保持 measure 包装一致。"""
    global _PORTS
    _PORTS = ports
    socketio = ports.socketio()
    for event in _EVENT_HANDLERS:
        handler = _EVENT_HANDLERS[event]
        if event in _MEASURED_EVENTS:
            handler = ports.measure_socket_action()(event)(handler)
        socketio.on(event)(handler)
