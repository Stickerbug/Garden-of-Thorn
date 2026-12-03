"""批36 抽取：app.py 会话/邀请/重连/离线 Socket 事件处理器。

从 app.py 迁出 9 个 socket 事件处理器（login、update_mod_settings、disconnect、
reconnect_accept、reconnect_decline、invite、accept_invite、decline_invite、
return_lobby）与仅由它们使用的 4 个 Phelren 重连辅助函数，以及 2 个重连等待
时序常量。宿主全局（socketio、锁、玩家/房间表、业务函数等）不在导入期捕获，
全部通过 AppSessionSocketPorts 端口对象在调用时惰性解析，保持迁移前的
monkeypatch 语义与模块初始化顺序。本模块只 import 标准库，绝不 import app。
"""
import random
import threading
import time

from collections.abc import Iterable, Iterator
from dataclasses import dataclass
from typing import TYPE_CHECKING, Any, Callable

if TYPE_CHECKING:
    from gtn.application.room import GameRoom

@dataclass(frozen=True)
class AppSessionSocketPorts:
    """宿主全局端口集合：每个字段是无参可调用对象，调用时读取宿主当前绑定。"""

    ADMIN_NICKNAME_RESERVED_REASON: Callable[[], Any]
    AFK_AUTO_MAX_SECONDS: Callable[[], Any]
    AFK_AUTO_MIN_SECONDS: Callable[[], Any]
    DB_AVAILABLE: Callable[[], Any]
    DEFAULT_PUBLIC_SKIN: Callable[[], Any]
    DEFAULT_SKIN_LOOK: Callable[[], Any]
    DUEL_INVITE_MODES: Callable[[], Any]
    GTN_INSTANCE_ID: Callable[[], Any]
    GTN_PORT: Callable[[], Any]
    GameRoom: Callable[[], Any]
    MOD_DRAW_MATCH_MODES: Callable[[], Any]
    RANKED_MATCH_MODES: Callable[[], Any]
    _ROOM_PORTS: Callable[[], Any]
    _abort_casual_room_to_lobby_locked: Callable[[], Any]
    _ai_test_match_key: Callable[[], Any]
    _b36_bump_next_room_id: Callable[[], Any]
    _begin_reality_ban_locked: Callable[[], Any]
    _can_take_over_online_session: Callable[[], Any]
    _cancel_game_over_cleanup_timer: Callable[[], Any]
    _cancel_room_reconnect_timers: Callable[[], Any]
    _client_ip: Callable[[], Any]
    _complete_mod_draw_locked: Callable[[], Any]
    _current_account_user: Callable[[], Any]
    _drop_solo_session_locked: Callable[[], Any]
    _emit_mod_settings_result: Callable[[], Any]
    _fancy_start_match: Callable[[], Any]
    _find_disconnected_sid_for_player: Callable[[], Any]
    _finish_room_by_forfeit: Callable[[], Any]
    _finish_room_by_health_tiebreak: Callable[[], Any]
    _force_2v2_disconnect_death: Callable[[], Any]
    _force_abandon_ai_test_session: Callable[[], Any]
    _handle_leave_spectate_internal: Callable[[], Any]
    _lock: Callable[[], Any]
    _mod_settings_result_payload: Callable[[], Any]
    _next_room_id: Callable[[], Any]
    _normalize_mod_settings_client_revision: Callable[[], Any]
    _ordered_start_match: Callable[[], Any]
    _phelren_native_completion_pending: Callable[[], Any]
    _phelren_reconnect_accept_reservation_locked: Callable[[], Any]
    _phelren_room_action_busy: Callable[[], Any]
    _phelren_room_mutation_pending: Callable[[], Any]
    _phelren_room_native_completion_pending: Callable[[], Any]
    _preserve_ai_test_session_for_reconnect_locked: Callable[[], Any]
    _rank_match_block_message: Callable[[], Any]
    _rank_match_block_reason: Callable[[], Any]
    _rekey_ai_test_session_locked: Callable[[], Any]
    _resolve_disconnect_blockers: Callable[[], Any]
    _room_disconnected_teams: Callable[[], Any]
    _room_is_terminal: Callable[[], Any]
    _room_player_dead: Callable[[], Any]
    _room_team_for_player: Callable[[], Any]
    _same_login_identity: Callable[[], Any]
    _security_illegal: Callable[[], Any]
    _security_record: Callable[[], Any]
    _take_over_online_session_locked: Callable[[], Any]
    _try_acquire_solo_action: Callable[[], Any]
    account_integrity: Callable[[], Any]
    admin_event: Callable[[], Any]
    ai_test_sessions: Callable[[], Any]
    ai_test_starting: Callable[[], Any]
    app: Callable[[], Any]
    apply_mod_loadout_to_player: Callable[[], Any]
    apply_v2_loadout_to_engine: Callable[[], Any]
    auth_user_payload: Callable[[], Any]
    ban_error_payload: Callable[[], Any]
    broadcast_game_state: Callable[[], Any]
    broadcast_lobby: Callable[[], Any]
    build_casual_mode_loadout: Callable[[], Any]
    build_mod_loadout: Callable[[], Any]
    capture_room_match_loadout: Callable[[], Any]
    casual_shared_mod_profile: Callable[[], Any]
    casual_shared_mod_signature: Callable[[], Any]
    check_nickname_risk: Callable[[], Any]
    clear_pending_match_invites_for_sids_locked: Callable[[], Any]
    drain_reject_payload: Callable[[], Any]
    emit: Callable[[], Any]
    emit_match_start_failed: Callable[[], Any]
    emit_mod_mismatch: Callable[[], Any]
    emit_pending_interaction_after_state_change: Callable[[], Any]
    emit_pending_response_requests: Callable[[], Any]
    emit_rematch_state: Callable[[], Any]
    emit_room_game_phase: Callable[[], Any]
    ensure_valid_disabled_mods: Callable[[], Any]
    find_reconnect_candidate_locked: Callable[[], Any]
    get_special_account_profile: Callable[[], Any]
    get_special_player_profile: Callable[[], Any]
    get_user_ban_status: Callable[[], Any]
    get_user_by_username: Callable[[], Any]
    gr_preview_payload_for_sids: Callable[[], Any]
    has_mod_loadout_payload: Callable[[], Any]
    has_reconnect_candidate_locked: Callable[[], Any]
    instance_payload: Callable[[], Any]
    invite_special_modes: Callable[[], Any]
    invites: Callable[[], Any]
    is_beta_authenticated: Callable[[], Any]
    is_beta_instance: Callable[[], Any]
    is_instance_draining: Callable[[], Any]
    is_release_instance: Callable[[], Any]
    is_reserved_special_nickname: Callable[[], Any]
    join_room: Callable[[], Any]
    leisure_ticket: Callable[[], Any]
    load_all_mods: Callable[[], Any]
    mark_player_session_last_seen_locked: Callable[[], Any]
    measure_socket_action: Callable[[], Any]
    minigame_2048_player_declines_invites: Callable[[], Any]
    mod_unlock_required_for_match_mode: Callable[[], Any]
    mod_unlocks: Callable[[], Any]
    normalize_disabled_mods_with_default: Callable[[], Any]
    normalize_pvp_match_mode: Callable[[], Any]
    normalize_skin_look: Callable[[], Any]
    normalize_username_key: Callable[[], Any]
    pending_team_matches: Callable[[], Any]
    player_accepts_game_invites: Callable[[], Any]
    player_is_admin_inviter: Callable[[], Any]
    player_is_lobby_match_available: Callable[[], Any]
    player_loadout_hash: Callable[[], Any]
    player_match_mode: Callable[[], Any]
    player_mod_match_payload: Callable[[], Any]
    player_mod_preference_payload: Callable[[], Any]
    player_mod_unlock_state: Callable[[], Any]
    players: Callable[[], Any]
    public_skin_config: Callable[[], Any]
    pvp_match_mode_parts: Callable[[], Any]
    ranked_match_eligibility: Callable[[], Any]
    rate_limiter: Callable[[], Any]
    reconnect_timeout: Callable[[], Any]
    record_account_game_entry_async: Callable[[], Any]
    record_room_replay_action: Callable[[], Any]
    record_room_replay_keyframe: Callable[[], Any]
    reject_new_match_if_draining: Callable[[], Any]
    request: Callable[[], Any]
    resolve_community_loadout: Callable[[], Any]
    resolve_disabled_mods_payload: Callable[[], Any]
    resolve_mod_loadout_payload: Callable[[], Any]
    resolve_pending_invite_for_sid: Callable[[], Any]
    room_event_context: Callable[[], Any]
    room_match_key: Callable[[], Any]
    room_match_mode: Callable[[], Any]
    room_match_payload: Callable[[], Any]
    room_match_type: Callable[[], Any]
    room_player_profile: Callable[[], Any]
    room_player_session_is_current: Callable[[], Any]
    rooms: Callable[[], Any]
    runtime_card_pool_issue: Callable[[], Any]
    runtime_scope_mismatch_message: Callable[[], Any]
    same_match_mod_preference: Callable[[], Any]
    same_runtime_scope_players: Callable[[], Any]
    sanitize_nickname: Callable[[], Any]
    schedule_ai_test_match_timer: Callable[[], Any]
    schedule_ai_test_pregame: Callable[[], Any]
    send_ai_test_pregame_state: Callable[[], Any]
    send_event_state: Callable[[], Any]
    send_game_state_to: Callable[[], Any]
    send_mod_draw_state: Callable[[], Any]
    send_solo_state_with_pending: Callable[[], Any]
    session: Callable[[], Any]
    socket_guard: Callable[[], Any]
    socketio: Callable[[], Any]
    soft_reject: Callable[[], Any]
    special_public_fields: Callable[[], Any]
    start_casual_room_or_event_select: Callable[[], Any]
    teams: Callable[[], Any]
    validate_int: Callable[[], Any]
    validate_nickname: Callable[[], Any]
    validate_socket_sid: Callable[[], Any]
    validate_str: Callable[[], Any]
    validated_match_allowed_card_ids: Callable[[], Any]

_PORTS = None
_duel_invite_timers: dict[str, threading.Timer] = {}

_PHELREN_RECONNECT_ACCEPT_RESERVATION_GRACE_SECONDS = 2.0
_PHELREN_RECONNECT_ACCEPT_WAIT_SECONDS = 35.0


def on_login(data):
    global _next_room_id
    sid = _PORTS.request().sid
    data = _PORTS.socket_guard()('login', data, require_player=False, allow_empty=True, emit_error=False)
    if data is None:
        _PORTS.emit()('login_fail', {'reason': '请求过于频繁或参数错误'})
        return
    if not _PORTS.rate_limiter()(f'login-ip:{_PORTS._client_ip()()}', limit=20, window=60):
        _PORTS._security_record()('login_rate_ip', 'socket login IP rate limited', sid=sid, severity='high')
        _PORTS.emit()('login_fail', {'reason': '登录过于频繁，请稍后再试'})
        return
    account_user = _PORTS._current_account_user()() if _PORTS.DB_AVAILABLE() else None
    try:
        raw_name = _PORTS.validate_str()(data.get('nickname', ''), max_len=64, name='nickname')
        preferred_match_mode_raw = _PORTS.validate_str()(
            data.get('match_mode') or data.get('mode', '1v1'),
            max_len=32,
            name='match_mode',
        )
        desired_instance_id = _PORTS.validate_str()(data.get('desired_instance_id', ''), max_len=96, pattern=r'[A-Za-z0-9_.:\-]*', name='desired_instance_id')
        desired_instance_port = _PORTS.validate_str()(data.get('desired_instance_port', ''), max_len=8, pattern=r'[0-9]*', name='desired_instance_port')
        desired_room_text = _PORTS.validate_str()(data.get('desired_room_id', ''), max_len=12, pattern=r'[0-9]*', name='desired_room_id')
        desired_match_key = _PORTS.validate_str()(data.get('desired_match_key', ''), max_len=128, pattern=r'[A-Za-z0-9_.:\-]*', name='desired_match_key')
        desired_room_id = int(desired_room_text) if desired_room_text else None
    except ValueError as exc:
        _PORTS._security_illegal()(sid, 'login', str(exc), emit_error=False)
        _PORTS.emit()('login_fail', {'reason': '登录参数错误'})
        return
    if (
        desired_instance_id
        and desired_instance_id != _PORTS.GTN_INSTANCE_ID()
        and desired_instance_port
        and desired_instance_port != str(_PORTS.GTN_PORT())
    ):
        _PORTS.emit()('login_fail', {
            'reason': 'instance_mismatch',
            'message': '当前对局属于另一个服务实例，正在切回原实例。',
            'requested_instance_id': desired_instance_id,
            'requested_instance_port': desired_instance_port,
            **_PORTS.instance_payload()(),
        })
        return
    wants_account_login = bool(data.get('account_login'))
    client_beta_mode = bool(data.get('beta_mode'))
    is_beta_mode = _PORTS.is_beta_instance()()
    if _PORTS.is_beta_instance()() and not client_beta_mode:
        _PORTS.emit()('login_fail', {'reason': 'This server only accepts beta clients'})
        return
    if _PORTS.is_release_instance()() and client_beta_mode:
        _PORTS.emit()('login_fail', {'reason': 'This server only accepts release clients'})
        return
    if is_beta_mode and not _PORTS.is_beta_authenticated()():
        _PORTS.emit()('login_fail', {'reason': '内测登录已过期，请重新输入内测秘钥'})
        return
    if account_user and account_user.get('banned'):
        _PORTS.session().pop('user_id', None)
        _PORTS.session().pop('username', None)
        status = _PORTS.get_user_ban_status()(user_id=account_user.get('id'), username=account_user.get('username'))
        _PORTS.emit()('login_fail', _PORTS.ban_error_payload()(status) if status.get('banned') else {'reason': '账号已被封禁'})
        return
    if wants_account_login and not account_user:
        _PORTS.emit()('login_fail', {'reason': 'Account session expired'})
        return
    login_reputation_profile = {}
    if account_user and _PORTS.DB_AVAILABLE():
        try:
            login_reputation_profile = _PORTS.account_integrity().get_reputation_profile(account_user['id'])
        except Exception:
            _PORTS.app().logger.exception('Failed to load account reputation before socket login')
            _PORTS.emit()('login_fail', {'reason': '账号信誉服务暂不可用，请稍后重试'})
            return
    if account_user:
        special_profile = _PORTS.get_special_account_profile()(account_user['username'])
        name = special_profile['display_name'] if special_profile else account_user['username']
        is_admin_player = bool(special_profile and special_profile.get('is_admin_player'))
        user_id = account_user['id']
        is_registered_user = True
        skin_config = _PORTS.public_skin_config()(account_user.get('skin'))
    else:
        special_profile = _PORTS.get_special_player_profile()(raw_name)
        is_admin_player = bool(special_profile and special_profile.get('is_admin_player'))
        if special_profile:
            name = special_profile['display_name']
        else:
            name = _PORTS.sanitize_nickname()(raw_name)
        if not special_profile and not _PORTS.validate_nickname()(name):
            _PORTS.emit()('login_fail', {'reason': 'Invalid nickname. Use 1-16 display-width characters; avoid pure numbers, pure symbols, or repeated -/_.'})
            return
        if not special_profile and _PORTS.check_nickname_risk()(name, guest=True).get('blocked'):
            _PORTS.emit()('login_fail', {'reason': '昵称中包含违禁词'})
            return
        if not special_profile and _PORTS.DB_AVAILABLE() and _PORTS.get_user_by_username()(name):
            _PORTS.emit()('login_fail', {'reason': 'Registered nickname reserved'})
            return
        if not special_profile and _PORTS.is_reserved_special_nickname()(name):
            _PORTS.emit()('login_fail', {'reason': _PORTS.ADMIN_NICKNAME_RESERVED_REASON()})
            return
        user_id = None
        is_registered_user = False
        skin_config = _PORTS.public_skin_config()(data.get('skin'))
    if _PORTS.is_instance_draining()():
        reconnect_allowed = False
        if _PORTS._lock().acquire(timeout=0.2):
            try:
                reconnect_allowed = _PORTS.has_reconnect_candidate_locked()(
                    nickname=name,
                    user_id=user_id,
                    account_player_id=account_user.get('player_id') if account_user else '',
                    beta_mode=is_beta_mode,
                    desired_room_id=desired_room_id,
                    desired_match_key=desired_match_key,
                )
            finally:
                _PORTS._lock().release()
        if not reconnect_allowed:
            _PORTS.emit()('login_fail', _PORTS.drain_reject_payload()())
            return
    preferred_mode, preferred_match_type, preferred_match_mode = _PORTS.pvp_match_mode_parts()(preferred_match_mode_raw)
    if preferred_match_type == 'ranked' and not is_registered_user:
        preferred_match_type = 'casual'
        preferred_match_mode = _PORTS.normalize_pvp_match_mode()(f'casual_{preferred_mode}')
    disabled_mods = _PORTS.ensure_valid_disabled_mods()(_PORTS.normalize_disabled_mods_with_default()(data.get('disabled_mods')))
    try:
        if is_registered_user:
            login_mod_unlock_state = _PORTS.mod_unlocks().load_state(user_id)
        else:
            login_mod_unlock_state = _PORTS.mod_unlocks().guest_state()
    except Exception:
        # Missing bindings must fail closed to the vanilla-only state instead
        # of blocking an otherwise valid account session.
        _PORTS.app().logger.exception('Failed to load mod unlock state before socket login')
        login_mod_unlock_state = _PORTS.mod_unlocks().compute_state(0, ())
    try:
        if (
            preferred_match_mode in _PORTS.MOD_DRAW_MATCH_MODES()
            and not login_mod_unlock_state.get('community_unlocked')
        ):
            data = {
                **dict(data or {}),
                'mod_source': 'official',
                'community_mods': [],
                'community_mod_url': '',
                'community_mod_hash': '',
                'community_mod_name': '',
            }
        community_fields, community_mod = _PORTS.resolve_community_loadout()(data)
        if preferred_match_mode in _PORTS.MOD_DRAW_MATCH_MODES():
            login_preference = {
                'user_id': user_id,
                'is_registered_user': bool(is_registered_user),
                'mod_unlock_state': login_mod_unlock_state,
                'disabled_mods': disabled_mods,
                'preferred_disabled_mods': disabled_mods,
                'entertainment_mods': [],
                'mod_source': community_fields.get('mod_source', 'official') or 'official',
                'community_mods': list(community_fields.get('community_mods', []) or []),
                'community_mod_url': community_fields.get('community_mod_url', '') or '',
                'community_mod_hash': community_fields.get('community_mod_hash', '') or '',
                'community_mod_name': community_fields.get('community_mod_name', '') or '',
            }
            community_fields, loadout, disabled_mods = _PORTS.build_casual_mode_loadout()(
                login_preference,
                disabled_mods=disabled_mods,
                community_payload=community_fields,
                match_mode=preferred_match_mode,
            )
        else:
            loadout = _PORTS.build_mod_loadout()(
                disabled_mods,
                community_mod=community_mod,
                community_hash=community_fields.get('community_mod_hash', ''),
                runtime_mode=preferred_mode,
                match_mode=preferred_match_mode,
            )
    except Exception as exc:
        _PORTS.emit()('login_fail', {'reason': f'模组加载失败: {exc}'})
        return
    stale_disconnect_sessions = []
    if not _PORTS._lock().acquire(timeout=0.5):
        snapshot = _PORTS._lock().snapshot() if hasattr(_PORTS._lock(), 'snapshot') else {}
        _PORTS.admin_event()('warning', f'login skipped: global lock busy held={snapshot.get("held_seconds", 0)}s')
        _PORTS.emit()('login_fail', {'reason': '服务器正在处理上一项操作，请稍后重试'})
        return
    try:
        name_key = _PORTS.normalize_username_key()(name)
        takeover_sids = []
        account_player_id = account_user.get('player_id') if account_user else ''
        client_ip = _PORTS._client_ip()()
        for old_sid, p in list(_PORTS.players().items()):
            # Re-submitting login on an already connected socket is idempotent.
            # Treating the current sid as a takeover target makes the server
            # notify and disconnect the very session that just logged in.
            if old_sid == sid:
                continue
            if _PORTS._can_take_over_online_session()(
                p,
                name_key=name_key,
                user_id=user_id,
                account_player_id=account_player_id,
                beta_mode=is_beta_mode,
                client_ip=client_ip,
            ):
                takeover_sids.append(old_sid)
                continue
            if _PORTS._same_login_identity()(
                p,
                name_key=name_key,
                user_id=user_id,
                account_player_id=account_player_id,
                beta_mode=is_beta_mode,
            ):
                _PORTS.emit()('login_fail', {'reason': 'Nickname already exists'})
                return
        for old_sid in takeover_sids:
            takeover_info = _PORTS._take_over_online_session_locked()(old_sid, reason='login_takeover')
            if takeover_info:
                stale_disconnect_sessions.append(takeover_info)
        reconnect_room, reconnect_old_sid = _PORTS.find_reconnect_candidate_locked()(
            nickname=name,
            user_id=user_id,
            account_player_id=account_user.get('player_id') if account_user else '',
            beta_mode=is_beta_mode,
            desired_room_id=desired_room_id,
            desired_match_key=desired_match_key,
        )
        if reconnect_room and reconnect_old_sid not in reconnect_room.disconnected_players:
            profile = _PORTS.room_player_profile()(reconnect_room, reconnect_old_sid)
            profile['disconnect_time'] = time.time()
            reconnect_room.disconnected_players[reconnect_old_sid] = dict(profile)
            _PORTS.admin_event()('player', f'login restored reconnect metadata room={reconnect_room.room_id}', sid=reconnect_old_sid, room_id=reconnect_room.room_id)
        initial_status = 'reconnecting' if reconnect_room else 'lobby'
        login_now = time.time()
        next_lobby_afk_check_at = login_now + random.uniform(
            max(60, _PORTS.AFK_AUTO_MIN_SECONDS()),
            max(max(60, _PORTS.AFK_AUTO_MIN_SECONDS()), _PORTS.AFK_AUTO_MAX_SECONDS()),
        )
        _PORTS.players()[sid] = {
            'nickname': name,
            'ip': client_ip,
            '_coalesce_room_state': data.get('coalesce_room_state') is True,
            '_compact_live_decks': data.get('compact_live_decks') is True,
            '_room_chat_history_refs': data.get('room_chat_history_refs') is True,
            '_room_chat_history_team_refs': data.get('room_chat_history_team_refs') is True,
            # Older clients advertise spectator references for four seats only.
            '_compact_spectator_seats': data.get('compact_spectator_seats') is True,
            '_compact_duel_spectator_seats': data.get('compact_duel_spectator_seats') is True,
            '_compact_spectator_decks': data.get('compact_spectator_decks') is True,
            'room_id': None,
            'status': initial_status,
            'login_at': login_now,
            'last_lobby_activity_at': login_now,
            'next_lobby_afk_check_at': next_lobby_afk_check_at,
            'mods_hash': loadout['mods_hash'],
            'loadout_hash': loadout['loadout_hash'],
            'v2_loadout_hash': loadout.get('v2_loadout_hash', ''),
            'v2_load_order': loadout.get('v2_load_order', []),
            'v2_mod_hashes': loadout.get('v2_mod_hashes', {}),
            'v2_ui_components': loadout.get('v2_ui_components', {}),
            'v2_loadout': loadout.get('v2_loadout'),
            'mods_list': loadout['mods_list'],
            'entertainment_mods': list(loadout.get('entertainment_mods', [])),
            'disabled_mods': loadout['disabled_mods'],
            'preferred_disabled_mods': list(disabled_mods),
            'mod_unlock_state': login_mod_unlock_state,
            'allowed_card_ids': loadout['allowed_card_ids'],
            'mode': preferred_mode,
            'match_type': preferred_match_type,
            'match_mode': preferred_match_mode,
            'is_admin_player': is_admin_player,
            'user_id': user_id,
            'account_player_id': account_user.get('player_id') if account_user else '',
            'is_registered_user': is_registered_user,
            'accept_game_invites': bool(account_user.get('accept_game_invites', True)) if account_user else True,
            'allow_guest_spectators': bool(account_user.get('allow_guest_spectators')) if account_user else False,
            'rank': dict(account_user['rank']) if account_user and account_user.get('rank') else None,
            'reputation_profile': login_reputation_profile,
            'mod_source': community_fields.get('mod_source', 'official'),
            'community_mod_url': community_fields.get('community_mod_url', ''),
            'community_mod_hash': community_fields.get('community_mod_hash', ''),
            'community_mod_name': community_fields.get('community_mod_name', ''),
            'community_mods': community_fields.get('community_mods', []),
            '_mod_settings_latest_requested_revision': -1,
            '_mod_settings_applied_revision': -1,
            'beta_mode': is_beta_mode,
            'skin': skin_config,
            'skin_look': dict(_PORTS.DEFAULT_SKIN_LOOK()),
            'card_skin': str((account_user or {}).get('card_skin') or ''),
        }
        if _PORTS.players()[sid]['match_type'] == 'ranked':
            ranked_eligible, _ = _PORTS.ranked_match_eligibility()([_PORTS.players()[sid]])
            if not ranked_eligible:
                _PORTS.players()[sid]['match_type'] = 'casual'
                _PORTS.players()[sid]['match_mode'] = _PORTS.normalize_pvp_match_mode()(f'casual_{preferred_mode}')
                casual_loadout = _PORTS.build_mod_loadout()(
                    _PORTS.players()[sid].get('preferred_disabled_mods', disabled_mods),
                    community_mod=community_mod,
                    community_hash=community_fields.get('community_mod_hash', ''),
                    runtime_mode=preferred_mode,
                    match_mode=_PORTS.players()[sid]['match_mode'],
                )
                _PORTS.apply_mod_loadout_to_player()(_PORTS.players()[sid], casual_loadout, community_fields)
        if special_profile:
            _PORTS.players()[sid].update(_PORTS.special_public_fields()(special_profile))
        _PORTS.admin_event()(
            'player',
            f'{"[beta] " if is_beta_mode else ""}{name} joined as {initial_status}',
            sid=sid,
            mode=preferred_mode,
            match_mode=preferred_match_mode,
        )
    finally:
        _PORTS._lock().release()
    takeover_notice = {
        'reason': '账号在其他位置进入大厅。\n如果该操作不是由本人进行，请修改密码。',
        'code': 'account_entered_elsewhere',
        'replacement_sid': sid,
    }
    for takeover_info in stale_disconnect_sessions:
        old_sid = takeover_info.get('sid')
        if not old_sid or old_sid == sid:
            continue
        try:
            if takeover_info.get('user_id') or takeover_info.get('account_player_id'):
                _PORTS.socketio().emit('account_session_replaced', takeover_notice, room=old_sid)
                _PORTS.socketio().emit('kicked', takeover_notice, room=old_sid)
            _PORTS.socketio().server.disconnect(old_sid)
        except Exception as exc:
            _PORTS.admin_event()('error', f'login takeover disconnect old sid failed: {exc}', sid=old_sid)
    if reconnect_room:
        reconnect_info = (
            reconnect_room.disconnected_players.get(reconnect_old_sid)
            or _PORTS.room_player_profile()(reconnect_room, reconnect_old_sid)
            or {}
        )
        reconnect_pidx = int(reconnect_info.get('player_index', -1))
        opponent_nickname = '?'
        if reconnect_room.mode == '2v2' and hasattr(reconnect_room.engine, 'get_all_enemies'):
            enemy_ids = reconnect_room.engine.get_all_enemies(reconnect_pidx) if reconnect_pidx >= 0 else []
            opponent_nickname = ' / '.join(
                reconnect_room.engine.player_names[eid]
                for eid in enemy_ids
                if 0 <= eid < len(reconnect_room.engine.player_names)
            ) or '?'
        elif reconnect_pidx in (0, 1) and len(reconnect_room.engine.player_names) >= 2:
            opponent_nickname = reconnect_room.engine.player_names[1 - reconnect_pidx]
        _PORTS.emit()('reconnect_available', {
            'room_id': reconnect_room.room_id,
            'match_key': _PORTS.room_match_key()(reconnect_room),
            'mode': reconnect_room.mode,
            **_PORTS.room_match_payload()(reconnect_room),
            'old_sid': reconnect_old_sid,
            'opponent_nickname': opponent_nickname,
        })
    try:
        _PORTS.join_room()(sid)
    except KeyError:
        # The browser can disconnect between login validation and the room join.
        # Treat it as a stale login attempt instead of letting Flask-SocketIO
        # raise through the handler and add noise during network instability.
        try:
            with _PORTS._lock():
                _PORTS.players().pop(sid, None)
        except Exception:
            pass
        _PORTS.admin_event()('player', 'login aborted: socket disconnected before lobby join', sid=sid)
        return
    if is_registered_user:
        _PORTS.record_account_game_entry_async()(
            user_id,
            account_user.get('username') or name,
            client_ip,
        )
    login_payload = {
        'sid': sid,
        'nickname': name,
        'status': _PORTS.players().get(sid, {}).get('status', initial_status),
        'authenticated': bool(is_registered_user),
        'disabled_mods': _PORTS.players().get(sid, {}).get('disabled_mods', []),
        'preferred_disabled_mods': _PORTS.players().get(sid, {}).get('preferred_disabled_mods', []),
        'mods_hash': _PORTS.players().get(sid, {}).get('mods_hash', ''),
        'loadout_hash': _PORTS.players().get(sid, {}).get('loadout_hash', '') or _PORTS.players().get(sid, {}).get('mods_hash', ''),
        'v2_loadout_hash': _PORTS.players().get(sid, {}).get('v2_loadout_hash', ''),
        'v2_load_order': _PORTS.players().get(sid, {}).get('v2_load_order', []),
        'mods_list': _PORTS.players().get(sid, {}).get('mods_list', []),
        'mod_source': _PORTS.players().get(sid, {}).get('mod_source', 'official'),
        'community_mod_url': _PORTS.players().get(sid, {}).get('community_mod_url', ''),
        'community_mod_hash': _PORTS.players().get(sid, {}).get('community_mod_hash', ''),
        'community_mod_name': _PORTS.players().get(sid, {}).get('community_mod_name', ''),
        'community_mods': _PORTS.players().get(sid, {}).get('community_mods', []),
        'beta_mode': _PORTS.players().get(sid, {}).get('beta_mode', False),
        'skin': _PORTS.players().get(sid, {}).get('skin', _PORTS.DEFAULT_PUBLIC_SKIN()),
        'mode': _PORTS.players().get(sid, {}).get('mode', preferred_mode),
        'match_type': _PORTS.players().get(sid, {}).get('match_type', preferred_match_type),
        'match_mode': _PORTS.players().get(sid, {}).get('match_mode', preferred_match_mode),
        'mod_unlock_state': _PORTS.players().get(sid, {}).get('mod_unlock_state') or _PORTS.mod_unlocks().guest_state(),
    }
    if is_registered_user:
        login_payload['user'] = _PORTS.auth_user_payload()(account_user)
    login_payload.update(_PORTS.instance_payload()())
    login_payload.update(_PORTS.special_public_fields()(_PORTS.players().get(sid, {})))
    _PORTS.emit()('login_ok', login_payload)
    _PORTS.broadcast_lobby()()

def on_update_mod_settings(data):
    sid = _PORTS.request().sid
    data = _PORTS.socket_guard()('update_mod_settings', data, require_player=False, allow_empty=True)
    if data is None:
        return
    data = dict(data or {})
    request_id = str(data.get('request_id') or '')[:64]
    try:
        requested_disabled_mods = _PORTS.resolve_disabled_mods_payload()(data, require_explicit=True)
    except ValueError as exc:
        return _PORTS._emit_mod_settings_result()(
            sid,
            ok=False,
            code='MOD_SETTINGS_INVALID_PAYLOAD',
            stage='validate',
            reason=str(exc),
            request_id=request_id,
        )
    try:
        client_revision = _PORTS._normalize_mod_settings_client_revision()(data.get('client_revision'))
    except ValueError as exc:
        return _PORTS._emit_mod_settings_result()(
            sid,
            ok=False,
            code='MOD_SETTINGS_INVALID_REVISION',
            stage='validate',
            reason=str(exc),
            request_id=request_id,
            requested_disabled_mods=requested_disabled_mods,
        )

    with _PORTS._lock():
        player = _PORTS.players().get(sid)
        current_disabled_mods = list(player.get('disabled_mods', [])) if player else []
        runtime_mode = player.get('mode', '1v1') if player else '1v1'
        match_mode = _PORTS.player_match_mode()(player) if player else 'casual_1v1'
        mode_epoch = player.get('_mod_settings_mode_epoch', 0) if player else 0
        requested_mode = data.get('match_mode')
        mode_mismatch = requested_mode is not None and requested_mode != match_mode
        player_status = player.get('status') if player else ''
        user_id = player.get('user_id') if player else None
        latest_requested_revision = int(player.get('_mod_settings_latest_requested_revision', -1)) if player else -1
        stale_revision = client_revision is not None and client_revision < latest_requested_revision
        if player and client_revision is not None and not stale_revision and not mode_mismatch:
            player['_mod_settings_latest_requested_revision'] = client_revision

    if not player:
        return _PORTS._emit_mod_settings_result()(
            sid,
            ok=False,
            code='MOD_SETTINGS_SESSION_EXPIRED',
            stage='session',
            reason='连接已失效，请重新进入大厅后再保存模组设置。',
            request_id=request_id,
            disabled_mods=current_disabled_mods,
            requested_disabled_mods=requested_disabled_mods,
        )
    if mode_mismatch:
        return _PORTS._emit_mod_settings_result()(
            sid,
            ok=False,
            code='MOD_SETTINGS_MODE_CHANGED',
            stage='state',
            reason='大厅模式已切换，本次设置已保留在本机。',
            request_id=request_id,
            disabled_mods=current_disabled_mods,
            requested_disabled_mods=requested_disabled_mods,
            client_revision=client_revision,
        )
    if stale_revision:
        return _PORTS._emit_mod_settings_result()(
            sid,
            ok=False,
            code='MOD_SETTINGS_STALE_REQUEST',
            stage='ordering',
            reason='已忽略早于当前选择的模组设置请求。',
            request_id=request_id,
            disabled_mods=current_disabled_mods,
            requested_disabled_mods=requested_disabled_mods,
            client_revision=client_revision,
            details={'latest_revision': latest_requested_revision},
        )
    if player_status not in ('lobby', 'reconnecting'):
        return _PORTS._emit_mod_settings_result()(
            sid,
            ok=False,
            code='MOD_SETTINGS_NOT_IN_LOBBY',
            stage='state',
            reason='只能在大厅中更改模组设置，请先返回大厅。',
            request_id=request_id,
            disabled_mods=current_disabled_mods,
            requested_disabled_mods=requested_disabled_mods,
            details={'player_status': player_status},
        )

    data['_runtime_mode'] = runtime_mode
    data['_match_mode'] = match_mode
    try:
        if match_mode in _PORTS.MOD_DRAW_MATCH_MODES():
            community_fields, loadout, preferred_disabled = _PORTS.build_casual_mode_loadout()(
                player,
                disabled_mods=requested_disabled_mods,
                community_payload=data,
                match_mode=match_mode,
            )
        else:
            community_fields, loadout = _PORTS.resolve_mod_loadout_payload()(data, require_disabled_mods=True)
            preferred_disabled = None
    except Exception as exc:
        _PORTS.admin_event()(
            'error',
            f'mod_settings_update_failed code=MOD_SETTINGS_BUILD_FAILED stage=build '
            f'request_id={request_id or "-"} sid={sid} user_id={user_id or "-"} '
            f'error={type(exc).__name__}: {exc}',
        )
        return _PORTS._emit_mod_settings_result()(
            sid,
            ok=False,
            code='MOD_SETTINGS_BUILD_FAILED',
            stage='build',
            reason=f'无法生成所选模组组合：{exc}',
            request_id=request_id,
            disabled_mods=current_disabled_mods,
            requested_disabled_mods=requested_disabled_mods,
            details={'exception_type': type(exc).__name__},
        )

    known_mod_filenames = {
        str(getattr(mod, 'filename', '') or '')
        for mod in _PORTS.load_all_mods()()
        if getattr(mod, 'filename', None)
    }
    forced_enabled_mods = sorted(set(requested_disabled_mods) - set(loadout['disabled_mods']))
    unknown_mods = sorted(set(requested_disabled_mods) - known_mod_filenames)
    team_notifications = []
    apply_error = None
    result_payload = None

    with _PORTS._lock():
        player = _PORTS.players().get(sid)
        if not player:
            result_payload = _PORTS._mod_settings_result_payload()(
                ok=False,
                code='MOD_SETTINGS_SESSION_EXPIRED',
                stage='apply',
                reason='保存过程中连接已失效，请重新进入大厅后再试。',
                request_id=request_id,
                disabled_mods=current_disabled_mods,
                requested_disabled_mods=requested_disabled_mods,
            )
        elif player.get('status') not in ('lobby', 'reconnecting'):
            result_payload = _PORTS._mod_settings_result_payload()(
                ok=False,
                code='MOD_SETTINGS_STATE_CHANGED',
                stage='apply',
                reason='保存过程中玩家状态发生变化，请返回大厅后重试。',
                request_id=request_id,
                disabled_mods=player.get('disabled_mods', []),
                requested_disabled_mods=requested_disabled_mods,
                details={'player_status': player.get('status')},
            )
        elif (
            _PORTS.player_match_mode()(player) != match_mode
            or player.get('_mod_settings_mode_epoch', 0) != mode_epoch
        ):
            result_payload = _PORTS._mod_settings_result_payload()(
                ok=False,
                code='MOD_SETTINGS_MODE_CHANGED',
                stage='apply',
                reason='保存过程中大厅模式已切换，本次设置已保留在本机。',
                request_id=request_id,
                disabled_mods=player.get('disabled_mods', []),
                requested_disabled_mods=requested_disabled_mods,
                client_revision=client_revision,
            )
        elif (
            client_revision is not None
            and client_revision < int(player.get('_mod_settings_latest_requested_revision', -1))
        ):
            result_payload = _PORTS._mod_settings_result_payload()(
                ok=False,
                code='MOD_SETTINGS_STALE_REQUEST',
                stage='ordering',
                reason='已忽略早于当前选择的模组设置请求。',
                request_id=request_id,
                disabled_mods=player.get('disabled_mods', []),
                requested_disabled_mods=requested_disabled_mods,
                client_revision=client_revision,
                details={
                    'latest_revision': int(player.get('_mod_settings_latest_requested_revision', -1)),
                },
            )
        else:
            old_hash = _PORTS.player_loadout_hash()(player)
            try:
                _PORTS.apply_mod_loadout_to_player()(
                    player,
                    loadout,
                    community_fields,
                    preferred_disabled_mods=preferred_disabled,
                )
            except Exception as exc:
                apply_error = exc
                result_payload = _PORTS._mod_settings_result_payload()(
                    ok=False,
                    code='MOD_SETTINGS_APPLY_FAILED',
                    stage='apply',
                    reason=f'模组组合已生成，但应用到玩家失败：{exc}',
                    request_id=request_id,
                    disabled_mods=current_disabled_mods,
                    requested_disabled_mods=requested_disabled_mods,
                    details={'exception_type': type(exc).__name__},
                )
            else:
                if client_revision is not None:
                    player['_mod_settings_applied_revision'] = client_revision
                ranked_downgraded = False
                if player.get('match_type') == 'ranked':
                    eligible, _ = _PORTS.ranked_match_eligibility()([player])
                    if not eligible:
                        player['match_type'] = 'casual'
                        player['match_mode'] = _PORTS.normalize_pvp_match_mode()(f"casual_{player.get('mode', '1v1')}")
                        ranked_downgraded = True
                clear_duel_invites_for_sids_locked((sid,))
                if sid in _PORTS.teams() and (old_hash != loadout['loadout_hash'] or ranked_downgraded):
                    team = _PORTS.teams()[sid]
                    leader = team['leader']
                    members = list(team['members'])
                    for key in list(_PORTS.pending_team_matches()):
                        if key[0] == leader or key[1] == leader:
                            del _PORTS.pending_team_matches()[key]
                    for member_sid in members:
                        if member_sid in _PORTS.teams():
                            del _PORTS.teams()[member_sid]
                        if member_sid in _PORTS.players():
                            team_notifications.append(member_sid)
                result_payload = _PORTS._mod_settings_result_payload()(
                    ok=True,
                    code='MOD_SETTINGS_UPDATED',
                    stage='complete',
                    reason='',
                    request_id=request_id,
                    disabled_mods=loadout['disabled_mods'],
                    requested_disabled_mods=requested_disabled_mods,
                    preferred_disabled_mods=(
                        requested_disabled_mods
                        if preferred_disabled is None
                        else preferred_disabled
                    ),
                    client_revision=client_revision,
                    details={
                        'requested_count': len(requested_disabled_mods),
                        'applied_count': len(loadout['disabled_mods']),
                        'forced_enabled_mods': forced_enabled_mods,
                        'automatically_disabled_mods': loadout.get('automatically_disabled_mods', []),
                        'unknown_mods': unknown_mods,
                        'ranked_downgraded': ranked_downgraded,
                        'match_mode': _PORTS.player_match_mode()(player),
                    },
                    loadout_hash=loadout['loadout_hash'],
                    v2_loadout_hash=loadout.get('v2_loadout_hash', ''),
                    v2_load_order=loadout.get('v2_load_order', []),
                    mods_list=loadout['mods_list'],
                    entertainment_mods=list(loadout.get('entertainment_mods', [])),
                    mod_source=player['mod_source'],
                    community_mod_hash=player['community_mod_hash'],
                    community_mod_name=player['community_mod_name'],
                    community_mods=player.get('community_mods', []),
                )

    if apply_error is not None:
        _PORTS.admin_event()(
            'error',
            f'mod_settings_update_failed code=MOD_SETTINGS_APPLY_FAILED stage=apply '
            f'request_id={request_id or "-"} sid={sid} user_id={user_id or "-"} '
            f'error={type(apply_error).__name__}: {apply_error}',
        )
    if result_payload.get('ok') and forced_enabled_mods:
        _PORTS.admin_event()(
            'player',
            f'mod_settings_adjusted request_id={request_id or "-"} sid={sid} '
            f'user_id={user_id or "-"} forced_enabled={forced_enabled_mods}',
        )
    for member_sid in team_notifications:
        _PORTS.socketio().emit('team_disbanded', {}, room=member_sid)
    _PORTS.socketio().emit('mod_settings_updated', result_payload, room=sid)
    if result_payload.get('ok'):
        _PORTS.broadcast_lobby()()
    return result_payload

def on_disconnect():
    global _next_room_id
    sid = _PORTS.request().sid
    pending_emits = []  # Collect emits to perform outside the lock
    _disconnected_minigame_user = None
    try:
        with _PORTS._lock():
            if sid not in _PORTS.players():
                _PORTS._drop_solo_session_locked()(sid)
                return
            player = _PORTS.players()[sid]
            _PORTS.mark_player_session_last_seen_locked()(player, exclude_sid=sid)
            # 休闲花园门票：断线玩家暂停 10 分钟会话并退回大厅状态（重连恢复倒计时）。
            if player.get('status') == 'minigame':
                player['status'] = 'lobby'
                player.pop('minigame', None)
                player.pop('minigame_since', None)
                _disconnected_minigame_user = _PORTS.session().get('user_id')
            else:
                _disconnected_minigame_user = None
            preserved_ai = _PORTS._preserve_ai_test_session_for_reconnect_locked()(sid)
            if not preserved_ai:
                _PORTS._drop_solo_session_locked()(sid)
            room_id = player.get('room_id')
            nickname = player['nickname']
            _PORTS.admin_event()('player', f'{nickname} disconnected', sid=sid, room_id=room_id)
            if room_id is not None and room_id in _PORTS.rooms():
                room = _PORTS.rooms()[room_id]
                pidx = room.player_index(sid)
                phelren_mutation_pending = _PORTS._phelren_room_mutation_pending()(room)
                if pidx >= 0 and (
                    not _PORTS._room_is_terminal()(room)
                    or phelren_mutation_pending
                ):
                    profile = room.store_player_profile(sid, pidx, player)
                    profile['disconnect_time'] = time.time()
                    dead_2v2_player = room.mode == '2v2' and _PORTS._room_player_dead()(room, pidx)
                    if not dead_2v2_player:
                        disconnect_attempt, reconnect_timeout_seconds = room.allocate_reconnect_timeout(pidx)
                        profile['disconnect_attempt'] = disconnect_attempt
                        profile['reconnect_timeout'] = reconnect_timeout_seconds
                    room.disconnected_players[sid] = dict(profile)
                    current_phase = getattr(room.engine, 'phase', '')
                    pregame_disconnect = (
                        current_phase in ('draft', 'event_select', 'event_reveal')
                        or bool(getattr(room, 'mod_draw_active', False))
                    )
                    unblocked_pending = False
                    if not dead_2v2_player and not phelren_mutation_pending:
                        unblocked_pending = _PORTS._resolve_disconnect_blockers()(room, pidx)
                    _PORTS.admin_event()(
                        'player',
                        f'{nickname} disconnect flow room={room_id} phase={current_phase} pregame={pregame_disconnect} '
                        f'dead_2v2={dead_2v2_player} attempt={profile.get("disconnect_attempt", 0)} '
                        f'timeout={profile.get("reconnect_timeout", 0)}',
                        sid=sid,
                        room_id=room_id,
                    )
                    if not dead_2v2_player:
                        if reconnect_timeout_seconds > 0:
                            for other_sid in room.player_sids:
                                if other_sid != sid and _PORTS.room_player_session_is_current()(room, other_sid):
                                    pending_emits.append(('opponent_disconnected', {
                                        'reconnect_timeout': reconnect_timeout_seconds,
                                        'disconnect_attempt': disconnect_attempt,
                                        'wait_forever': False,
                                        'opponent_nickname': nickname,
                                        **_PORTS.room_event_context()(room),
                                    }, other_sid, room))
                        timer = threading.Timer(float(reconnect_timeout_seconds), _PORTS.reconnect_timeout(), args=[room_id, sid])
                        room.reconnect_timers[sid] = timer
                        timer.daemon = True
                        timer.start()
                    del _PORTS.players()[sid]
                    if dead_2v2_player or unblocked_pending:
                        pending_emits.append(('broadcast_game_state', room, None))
                        pending_emits.append(('emit_pending_response_requests', room, None))
                    pending_emits.append(('broadcast_lobby', None, None))
                elif pidx >= 0 and _PORTS._room_is_terminal()(room):
                    room._rematch_votes.discard(sid)
                    for other_sid in room.player_sids:
                        if other_sid != sid and _PORTS.room_player_session_is_current()(room, other_sid):
                            pending_emits.append(('opponent_disconnected', {
                                'timeout': True,
                                **_PORTS.room_event_context()(room),
                            }, other_sid, room))
                    if not any(s in room.disconnected_players for s in room.player_sids if s != sid):
                        for t in room.reconnect_timers.values():
                            t.cancel()
                        _PORTS._cancel_game_over_cleanup_timer()(room)
                        del _PORTS.rooms()[room_id]
                    else:
                        for other_sid in room.player_sids:
                            if other_sid != sid and _PORTS.room_player_session_is_current()(room, other_sid):
                                _PORTS.players()[other_sid]['room_id'] = None
                                _PORTS.players()[other_sid]['status'] = 'lobby'
                        for t in room.reconnect_timers.values():
                            t.cancel()
                        _PORTS._cancel_game_over_cleanup_timer()(room)
                        del _PORTS.rooms()[room_id]
            spec_room_id = player.get('spectating_room')
            if spec_room_id is not None:
                spec_room = _PORTS.rooms().get(spec_room_id)
                if spec_room is not None and sid in spec_room.spectators:
                    spec_room.spectators.remove(sid)
                    pending_emits.append(('broadcast_game_state', spec_room, None))
                player['spectating_room'] = None
                player['spectate_perspective'] = 0
                pending_emits.append(('broadcast_lobby', None, None))
            clear_duel_invites_for_sids_locked((sid,))
            if sid in _PORTS.players():
                del _PORTS.players()[sid]
    except Exception as exc:
        _PORTS.admin_event()('error', f'on_disconnect error: {exc}')
    # 休闲花园门票：断线暂停倒计时（锁外做 DB 操作）。
    if _disconnected_minigame_user:
        try:
            _PORTS.leisure_ticket().pause_play_session(_disconnected_minigame_user)
        except Exception as exc:
            _PORTS.admin_event()('error', f'leisure session pause on disconnect failed: {exc}')
    # Perform all emits outside the lock
    for emit_item in pending_emits:
        try:
            target_room = emit_item[3] if len(emit_item) > 3 else None
            target_sid = emit_item[2] if len(emit_item) > 2 else None
            if target_room is not None and target_sid is not None and not _PORTS.room_player_session_is_current()(target_room, target_sid):
                continue
            if emit_item[0] == 'opponent_disconnected':
                _PORTS.socketio().emit('opponent_disconnected', emit_item[1], room=emit_item[2])
            elif emit_item[0] == 'server_error':
                _PORTS.socketio().emit('server_error', emit_item[1], room=emit_item[2])
            elif emit_item[0] == 'game_phase':
                _PORTS.socketio().emit('game_phase', emit_item[1], room=emit_item[2])
            elif emit_item[0] == 'broadcast_game_state':
                _PORTS.broadcast_game_state()(emit_item[1])
            elif emit_item[0] == 'emit_pending_response_requests':
                _PORTS.emit_pending_response_requests()(emit_item[1])
            elif emit_item[0] == 'broadcast_lobby':
                _PORTS.broadcast_lobby()()
        except Exception as exc:
            _PORTS.admin_event()('error', f'on_disconnect emit error: {exc}')

def _wait_for_phelren_staging_handoff(room_id, timeout=35.0):
    deadline = time.monotonic() + max(0.0, float(timeout))
    while True:
        with _PORTS._lock():
            room = _PORTS.rooms().get(room_id)
            if room is None or not getattr(room, 'ai_match', False):
                return True
            owner_sid = getattr(room, 'ai_owner_sid', None)
            meta = _PORTS.ai_test_sessions().get(owner_sid)
            completion = (
                meta.get('_phelren_native_completion')
                if isinstance(meta, dict)
                else None
            )
            staging = bool(
                isinstance(completion, dict)
                and completion.get('staging')
            )
        if not staging:
            return True
        if time.monotonic() >= deadline:
            return False
        try:
            _PORTS.socketio().sleep(0.05)
        except Exception:
            time.sleep(0.05)

def _phelren_reconnect_identity_matches(player, disconnected_info):
    if not isinstance(player, dict) or not isinstance(disconnected_info, dict):
        return False
    return bool(
        (
            player.get('user_id')
            and disconnected_info.get('user_id') == player.get('user_id')
        )
        or (
            player.get('account_player_id')
            and str(disconnected_info.get('account_player_id') or '')
            == str(player.get('account_player_id') or '')
        )
        or _PORTS.normalize_username_key()(disconnected_info.get('nickname', ''))
        == _PORTS.normalize_username_key()(player.get('nickname', ''))
    )

def _release_phelren_reconnect_accept_reservation_locked(room, old_sid, new_sid):
    reservations = getattr(room, '_phelren_reconnect_accept_pending', None)
    if not isinstance(reservations, dict):
        return
    reservation = reservations.get(old_sid)
    if isinstance(reservation, dict) and reservation.get('sid') == new_sid:
        reservations.pop(old_sid, None)

def _reserve_phelren_reconnect_accept_locked(
    room_id,
    requested_old_sid,
    new_sid,
    wait_timeout,
):
    """Reserve an authenticated Phelren reconnect before waiting on staging."""
    player = _PORTS.players().get(new_sid)
    room = _PORTS.rooms().get(room_id)
    if (
        not isinstance(player, dict)
        or room is None
        or not getattr(room, 'ai_match', False)
        or bool(getattr(room, 'beta_mode', False))
        != bool(player.get('beta_mode', False))
    ):
        return requested_old_sid, False, False, False

    old_sid = requested_old_sid
    if old_sid not in room.disconnected_players:
        fallback_old_sid = _PORTS._find_disconnected_sid_for_player()(room, player)
        if fallback_old_sid:
            old_sid = fallback_old_sid
    disconnected_info = room.disconnected_players.get(old_sid)
    if not _phelren_reconnect_identity_matches(player, disconnected_info):
        return old_sid, False, False, False

    guarded = _PORTS._phelren_room_native_completion_pending()(room)
    if _PORTS._room_is_terminal()(room) and not guarded:
        return old_sid, False, False, False

    owner_sid = getattr(room, 'ai_owner_sid', None)
    meta = _PORTS.ai_test_sessions().get(owner_sid)
    completion = (
        meta.get('_phelren_native_completion')
        if isinstance(meta, dict)
        else None
    )
    wait_for_staging = bool(
        isinstance(completion, dict)
        and completion.get('staging')
    )

    reservations = getattr(room, '_phelren_reconnect_accept_pending', None)
    if not isinstance(reservations, dict):
        reservations = {}
        room._phelren_reconnect_accept_pending = reservations
    existing = _PORTS._phelren_reconnect_accept_reservation_locked()(room, old_sid)
    if isinstance(existing, dict) and existing.get('sid') != new_sid:
        return old_sid, False, wait_for_staging, True

    now = time.monotonic()
    reservations[old_sid] = {
        'sid': new_sid,
        'arrived_at': now,
        'expires_at': now
        + max(0.0, float(wait_timeout))
        + _PHELREN_RECONNECT_ACCEPT_RESERVATION_GRACE_SECONDS,
    }
    return old_sid, True, wait_for_staging, False


def _cancel_reconnect_timer_for_sid(room: "GameRoom", old_sid: str) -> None:
    if old_sid in room.reconnect_timers:
        room.reconnect_timers[old_sid].cancel()
        del room.reconnect_timers[old_sid]


def iter_disconnect_outcome_notices(
    room: "GameRoom", *, game_over: bool, nickname: Callable[[], str | None] | None = None,
) -> Iterator[tuple[str, dict[str, Any]]]:
    """Build each notice lazily for the current seats in room order."""
    for sid in room.player_sids:
        if not _PORTS.room_player_session_is_current()(room, sid):
            continue
        payload = {'timeout': True, 'game_over': game_over}
        if not game_over:
            payload.update({
                'stay': True,
                'player_defeated': True,
                'opponent_nickname': nickname() if nickname is not None else '?',
            })
        payload.update(_PORTS.room_event_context()(room))
        yield sid, payload


def _emit_reconnect_decline_outcome_locked(
    room: "GameRoom", *, game_over: bool, nickname: Callable[[], str | None] | None = None,
) -> None:
    for sid, payload in iter_disconnect_outcome_notices(room, game_over=game_over, nickname=nickname):
        _PORTS.socketio().emit('opponent_disconnected', payload, room=sid)
        if game_over:
            _PORTS.emit_room_game_phase()(room, sid, 'game_over')


def on_reconnect_accept(data):
    global _next_room_id
    sid = _PORTS.request().sid
    data = _PORTS.socket_guard()('reconnect_accept', data, require_player=True)
    if data is None:
        return
    try:
        room_id = _PORTS.validate_int()(data.get('room_id'), minimum=0, maximum=10**9, name='room_id')
        old_sid = _PORTS.validate_socket_sid()(data.get('old_sid'), name='old_sid')
    except ValueError as exc:
        _PORTS._security_illegal()(sid, 'reconnect_accept', str(exc))
        return

    reservation_old_sid = old_sid
    reconnect_reserved = False
    wait_for_staging = False
    reservation_conflict = False
    with _PORTS._lock():
        (
            reservation_old_sid,
            reconnect_reserved,
            wait_for_staging,
            reservation_conflict,
        ) = _reserve_phelren_reconnect_accept_locked(
            room_id,
            old_sid,
            sid,
            _PHELREN_RECONNECT_ACCEPT_WAIT_SECONDS,
        )
    if reservation_conflict:
        _PORTS.soft_reject()(
            sid,
            'reconnect_accept',
            'ACTION_BUSY',
            message='已有同一账号的重连请求正在处理中',
        )
        return
    if reconnect_reserved:
        old_sid = reservation_old_sid
    if wait_for_staging and not _wait_for_phelren_staging_handoff(
        room_id,
        _PHELREN_RECONNECT_ACCEPT_WAIT_SECONDS,
    ):
        with _PORTS._lock():
            waiting_room = _PORTS.rooms().get(room_id)
            if waiting_room is not None:
                _release_phelren_reconnect_accept_reservation_locked(
                    waiting_room,
                    reservation_old_sid,
                    sid,
                )
        _PORTS.soft_reject()(
            sid,
            'reconnect_accept',
            'ACTION_BUSY',
            message='Phelren 正在记录上一项操作，请稍后重试重连',
        )
        return
    room = None
    pidx = -1
    other_sids = []
    ai_reconnected = False
    ai_reconnect_deferred = False
    with _PORTS._lock():
        if reconnect_reserved:
            reserved_room = _PORTS.rooms().get(room_id)
            reservation = (
                _PORTS._phelren_reconnect_accept_reservation_locked()(
                    reserved_room,
                    reservation_old_sid,
                )
                if reserved_room is not None
                else None
            )
            if not isinstance(reservation, dict) or reservation.get('sid') != sid:
                _PORTS.soft_reject()(
                    sid,
                    'reconnect_accept',
                    'ACTION_BUSY',
                    message='重连请求已失效，请重新尝试',
                )
                return
            _release_phelren_reconnect_accept_reservation_locked(
                reserved_room,
                reservation_old_sid,
                sid,
            )
        if sid not in _PORTS.players():
            return
        player = _PORTS.players()[sid]
        if room_id is None or room_id not in _PORTS.rooms():
            player['status'] = 'lobby'
            return
        room = _PORTS.rooms()[room_id]
        if bool(getattr(room, 'beta_mode', False)) != bool(player.get('beta_mode', False)):
            player['status'] = 'lobby'
            return
        room_guarded = _PORTS._phelren_room_native_completion_pending()(room)
        if _PORTS._room_is_terminal()(room) and not room_guarded:
            player['status'] = 'lobby'
            player['room_id'] = None
            return
        if (
            getattr(room, 'ai_match', False)
            and _PORTS._phelren_room_action_busy()(room)
            and not room_guarded
        ):
            _PORTS.socketio().emit('action_rejected', {
                'event': 'reconnect_accept',
                'code': 'ACTION_BUSY',
                'message': 'Phelren 正在完成上一项操作，请稍后重试重连',
            }, room=sid)
            return
        if old_sid not in room.disconnected_players:
            fallback_old_sid = _PORTS._find_disconnected_sid_for_player()(room, player)
            if fallback_old_sid:
                old_sid = fallback_old_sid
        if old_sid not in room.disconnected_players:
            profile = _PORTS.room_player_profile()(room, old_sid)
            if old_sid in getattr(room, 'player_sids', []) and profile.get('nickname') not in ('?', ''):
                room.disconnected_players[old_sid] = dict(profile)
                room.disconnected_players[old_sid]['disconnect_time'] = time.time()
                _PORTS.admin_event()('player', f'restored missing disconnected profile for reconnect room={room_id}', sid=old_sid, room_id=room_id)
            else:
                player['status'] = 'lobby'
                _PORTS.admin_event()('error', f'reconnect_accept failed: no metadata for old_sid={old_sid} room={room_id}', sid=sid, room_id=room_id)
                return
        dc_info = room.disconnected_players[old_sid]
        same_identity = _phelren_reconnect_identity_matches(player, dc_info)
        if not same_identity:
            player['status'] = 'lobby'
            return
        _cancel_reconnect_timer_for_sid(room, old_sid)
        if hasattr(room, 'both_dc_timer') and room.both_dc_timer:
            room.both_dc_timer.cancel()
            room.both_dc_timer = None
        pidx = dc_info['player_index']
        if getattr(room, 'ai_match', False):
            ai_reconnected = _PORTS._rekey_ai_test_session_locked()(old_sid, sid, room, pidx)
            if not ai_reconnected:
                player['status'] = 'lobby'
                player['room_id'] = None
                _PORTS.admin_event()(
                    'error',
                    f'Phelren reconnect failed: missing live session old_sid={old_sid}',
                    sid=sid,
                    room_id=room_id,
                )
                return
            ai_reconnect_deferred = _PORTS._phelren_room_native_completion_pending()(room)
        else:
            room.player_sids[pidx] = sid
        player['mode'] = room.mode
        player['match_type'] = _PORTS.room_match_type()(room)
        player['match_mode'] = _PORTS.room_match_mode()(room)
        room.player_profiles.pop(old_sid, None)
        room.store_player_profile(sid, pidx, player)
        del room.disconnected_players[old_sid]
        player['room_id'] = room_id
        player['status'] = 'in_game'
        player['skin_look'] = _PORTS.normalize_skin_look()(dc_info.get('skin_look'))
        player.update(_PORTS.special_public_fields()(dc_info))
        other_sids = [
            other_sid for other_sid in room.player_sids
            if other_sid != sid and other_sid in _PORTS.players()
        ]
    # Socket emits and pending-interaction recovery can yield or acquire the
    # global lock again. Keep them outside the state-mutation critical section.
    _PORTS.join_room()(room_id)
    if ai_reconnected:
        if ai_reconnect_deferred:
            _PORTS.socketio().emit('ai_1v1_status', {
                'status': 'processing',
                'code': 'ACTION_BUSY',
                'message': '正在恢复上一项操作，完成后会自动同步对局',
            }, room=sid)
            _PORTS.broadcast_lobby()()
            return
        _PORTS.send_ai_test_pregame_state()(sid)
        _PORTS.schedule_ai_test_match_timer()(sid)
        _PORTS.schedule_ai_test_pregame()(sid)
        _PORTS.broadcast_lobby()()
        return
    for other_sid in other_sids:
        _PORTS.socketio().emit('opponent_reconnected', {}, room=other_sid)
    _PORTS.send_game_state_to()(room, pidx, recover_pending=False)
    if getattr(room, 'mod_draw_active', False):
        _PORTS.emit_room_game_phase()(room, sid, 'mod_draw')
        _PORTS.send_mod_draw_state()(room, [pidx])
    _PORTS.emit_pending_interaction_after_state_change()(room, reason='player_reconnected')
    _PORTS.broadcast_lobby()()

def on_reconnect_decline(data):
    global _next_room_id
    sid = _PORTS.request().sid
    data = _PORTS.socket_guard()('reconnect_decline', data, require_player=True)
    if data is None:
        return
    try:
        room_id = _PORTS.validate_int()(data.get('room_id'), minimum=0, maximum=10**9, name='room_id')
        old_sid = _PORTS.validate_socket_sid()(data.get('old_sid'), name='old_sid')
    except ValueError as exc:
        _PORTS._security_illegal()(sid, 'reconnect_decline', str(exc))
        return
    ai_action_lock = None
    try:
        with _PORTS._lock():
            if sid not in _PORTS.players():
                return
            player = _PORTS.players()[sid]
            if room_id is None or room_id not in _PORTS.rooms():
                player['status'] = 'lobby'
                return
            room = _PORTS.rooms()[room_id]
            if bool(getattr(room, 'beta_mode', False)) != bool(player.get('beta_mode', False)):
                player['status'] = 'lobby'
                player['room_id'] = None
                return
            if getattr(room, 'ai_match', False):
                if _PORTS._phelren_room_native_completion_pending()(room):
                    _PORTS.soft_reject()(
                        sid,
                        'reconnect_decline',
                        'ACTION_BUSY',
                        message='Phelren 正在完成上一项操作，请稍后重试',
                    )
                    return
                ai_action_lock = getattr(room, 'action_lock', None)
                if ai_action_lock is not None and not ai_action_lock.acquire(blocking=False):
                    ai_action_lock = None
                    _PORTS.soft_reject()(
                        sid,
                        'reconnect_decline',
                        'ACTION_BUSY',
                        message='Phelren 正在完成上一项操作，请稍后重试',
                    )
                    return
            if room.mode == '2v2':
                dc_info = room.disconnected_players.get(old_sid, {})
                dc_pidx = int(dc_info.get('player_index', -1)) if dc_info else -1
                if _PORTS._room_player_dead()(room, dc_pidx):
                    _cancel_reconnect_timer_for_sid(room, old_sid)
                    room.disconnected_players.pop(old_sid, None)
                    player['status'] = 'lobby'
                    player['room_id'] = None
                    _PORTS.broadcast_lobby()()
                    return
            if old_sid in room.disconnected_players:
                dc_info = room.disconnected_players.get(old_sid, {})
                dc_pidx = int(dc_info.get('player_index', -1)) if dc_info else -1
                _cancel_reconnect_timer_for_sid(room, old_sid)
                dc_name = dc_info.get('nickname', player.get('nickname', '?'))
                if room.mode == '2v2':
                    room.disconnected_players.pop(old_sid, None)
                    _PORTS._force_2v2_disconnect_death()(room, dc_pidx, dc_name, '放弃重连')
                    ended = bool(getattr(room.engine, 'game_over', False))
                    _PORTS.record_room_replay_action()(room, 'reconnect_decline', dc_pidx, {
                        'nickname': dc_name,
                        'game_over': ended,
                        'player_defeated': True,
                    })
                    if not ended and getattr(room, 'mod_draw_active', False):
                        _PORTS._complete_mod_draw_locked()(room)
                    if ended:
                        _PORTS._cancel_room_reconnect_timers()(room)
                    _emit_reconnect_decline_outcome_locked(room, game_over=bool(ended), nickname=lambda: dc_name)
                    _PORTS.broadcast_game_state()(room)
                else:
                    room.disconnected_players.pop(old_sid, None)
                    disconnected_teams = _PORTS._room_disconnected_teams()(room)
                    if len(disconnected_teams) >= 2:
                        ended = _PORTS._finish_room_by_health_tiebreak()(room, '双方放弃重连')
                    else:
                        ended = _PORTS._finish_room_by_forfeit()(
                            room,
                            dc_pidx,
                            dc_name,
                            '放弃重连',
                        )
                    _PORTS.record_room_replay_action()(room, 'reconnect_decline', dc_pidx, {
                        'nickname': dc_name,
                        'game_over': ended,
                    })
                    if ended:
                        _PORTS._cancel_room_reconnect_timers()(room)
                        _emit_reconnect_decline_outcome_locked(room, game_over=True)
                        _PORTS.broadcast_game_state()(room)
            player['status'] = 'lobby'
            player['room_id'] = None
    finally:
        if ai_action_lock is not None:
            ai_action_lock.release()
    _PORTS.broadcast_lobby()()


def player_accepts_game_invites(player):
    return bool(player) and player.get('accept_game_invites', True) is not False


def player_is_admin_inviter(player):
    """管理员身份（大厅邀请豁免用）：账号角色 admin 或管理员标记。"""
    if not player:
        return False
    if player.get('is_admin_player'):
        return True
    return str(player.get('role_type') or '').strip().lower() == 'admin'


def sid_has_pending_admin_invite(target_sid):
    """该玩家是否有管理员发来的待处理对局邀请（AFK检测豁免用）。

    Callers hold ``_lock``."""
    for inviter_sid, invited_sid in (_PORTS.invites() or {}).items():
        if invited_sid != target_sid:
            continue
        if _PORTS.player_is_admin_inviter()(_PORTS.players().get(inviter_sid)):
            return True
    return False


def players_share_account(one, two) -> bool:
    """两个在线会话是否属于同一个账号（Round 110：同账号多标签页）。

    注册账号比 ``user_id``；游客沿用现有约定——同一个昵称视为同一账号
    （``_same_login_identity`` 也是这么比的）。调用方自行持锁。
    """
    if not isinstance(one, dict) or not isinstance(two, dict):
        return False
    user_a, user_b = one.get('user_id'), two.get('user_id')
    try:
        if user_a and user_b and int(user_a) == int(user_b):
            return True
    except (TypeError, ValueError):
        pass
    name_a = str(one.get('nickname') or '').strip().lower()
    name_b = str(two.get('nickname') or '').strip().lower()
    return bool(name_a) and name_a == name_b


def resolve_invite_target_for(current_sid, inviter_sid, same_account):
    """Allow the invited session or a sibling tab on the same account to respond."""
    invited_sid = _PORTS.invites().get(inviter_sid)
    if not invited_sid:
        return None
    if invited_sid == current_sid:
        return current_sid
    invited_player = _PORTS.players().get(invited_sid)
    current_player = _PORTS.players().get(current_sid)
    if invited_player is None or current_player is None:
        return None
    if not same_account(invited_player, current_player):
        return None
    _PORTS.invites()[inviter_sid] = current_sid
    return current_sid


def _remove_duel_invite_locked(inviter_sid: str) -> dict[str, bool]:
    _PORTS.invites().pop(inviter_sid, None)
    timer = _duel_invite_timers.pop(inviter_sid, None)
    if timer is not None:
        timer.cancel()
    return _PORTS.invite_special_modes().pop(inviter_sid, None) or {}


def clear_duel_invites_for_sids_locked(sids: Iterable[str]) -> None:
    participant_sids = set(sids)
    for inviter_sid, target_sid in list(_PORTS.invites().items()):
        if inviter_sid in participant_sids or target_sid in participant_sids:
            _remove_duel_invite_locked(inviter_sid)


def clear_pending_match_invites_for_sids_locked(sids):
    participant_sids = {sid for sid in (sids or []) if sid}
    if not participant_sids:
        return
    team_leaders = set(participant_sids)
    for sid in participant_sids:
        team = _PORTS.teams().get(sid)
        if team and team.get('leader'):
            team_leaders.add(team['leader'])
    clear_duel_invites_for_sids_locked(participant_sids)
    for match_key in list(_PORTS.pending_team_matches()):
        if any(leader_sid in team_leaders for leader_sid in match_key):
            del _PORTS.pending_team_matches()[match_key]


def disband_team_for_sid_locked(sid):
    """Disband after a voluntary leave or a lobby mode change."""
    if sid not in _PORTS.teams():
        return False
    team = _PORTS.teams()[sid]
    leader = team['leader']
    members = list(team['members'])
    pending_team_matches = _PORTS.pending_team_matches()
    keys_to_remove = [key for key in pending_team_matches if key[0] == leader or key[1] == leader]
    for key in keys_to_remove:
        del pending_team_matches[key]
    for member_sid in members:
        if member_sid in _PORTS.teams():
            del _PORTS.teams()[member_sid]
        if member_sid in _PORTS.players():
            _PORTS.socketio().emit('team_disbanded', {}, room=member_sid)
    return True


_INVITE_MOD_UNLOCK_MESSAGE = '需要先选择要解锁的官方模组，才能进入天梯 1v1/2v2。'


def _ranked_invite_failure(
    inviter: dict[str, Any], other: dict[str, Any],
) -> tuple[str, str | None] | None:
    """Check ranked eligibility before applying the duel's rank-gap rule."""
    eligible, reason = _PORTS.ranked_match_eligibility()([inviter, other])
    if not eligible:
        return '当前玩家或模组配置不符合天梯资格', reason
    rank_reason = _PORTS._rank_match_block_reason()(inviter, other)
    if rank_reason:
        return _PORTS._rank_match_block_message()(rank_reason), rank_reason
    return None


def _emit_invite_mod_unlock_notices(
    sids: Iterable[str], match_mode: str, *, recheck: bool = False,
) -> None:
    for sid in sids:
        player = _PORTS.players().get(sid, {})
        if recheck and not _PORTS.mod_unlock_required_for_match_mode()(player, match_mode):
            continue
        _PORTS.socketio().emit('mod_unlock_required', {
            'match_mode': match_mode,
            **_PORTS.player_mod_unlock_state()(player),
        }, room=sid)


def on_invite(data):
    sid = _PORTS.request().sid
    data = _PORTS.socket_guard()('invite', data, require_player=True)
    if data is None:
        return
    if _PORTS.reject_new_match_if_draining()([sid], 'invite'):
        return
    try:
        target_sid = _PORTS.validate_socket_sid()(data.get('target_sid'), name='target_sid')
    except ValueError as exc:
        _PORTS._security_illegal()(sid, 'invite', str(exc))
        return
    target_name = '?'
    inviter_name = '?'
    inviter_mode = '1v1'
    inviter_match_mode = 'casual_1v1'
    match_sids = [sid, target_sid]
    mod_mismatch_payload = None
    with _PORTS._lock():
        if sid not in _PORTS.players() or target_sid not in _PORTS.players():
            _PORTS._security_illegal()(sid, 'invite', '目标玩家不存在', severity='low')
            _PORTS.emit()('server_error', {'message': '目标玩家不存在'})
            return
        if sid == target_sid:
            _PORTS._security_illegal()(sid, 'invite', '不能邀请自己', severity='low')
            return
        if sid in _PORTS.invites():
            return
        inviter = _PORTS.players()[sid]
        if not _PORTS.player_is_lobby_match_available()(sid):
            _PORTS.emit()('server_error', {'message': '只有大厅中的玩家可以发送邀请'})
            return
        target = _PORTS.players()[target_sid]
        if not _PORTS.player_is_lobby_match_available()(target_sid):
            _PORTS.emit()('server_error', {'message': '目标玩家不在大厅'})
            return
        # 2026-10-19 管理员豁免：管理员可邀请已关闭对局邀请的玩家。
        if not _PORTS.player_accepts_game_invites()(target) and not _PORTS.player_is_admin_inviter()(inviter):
            _PORTS.emit()('server_error', {'message': '该玩家已关闭对局邀请', 'reason': 'game_invites_disabled'})
            return
        # 小游戏内的「拒绝对局邀请」：服务端在邀请处理处执行，不是把按钮变灰。
        if _PORTS.minigame_2048_player_declines_invites()(target):
            _PORTS.emit()('server_error', {
                'message': '对方在休闲花园里，暂不接受对局邀请',
                'reason': 'minigame_invites_declined',
            })
            return
        if not _PORTS.same_runtime_scope_players()(inviter, target):
            _PORTS.emit()('server_error', {'message': _PORTS.runtime_scope_mismatch_message()()})
            return
        inviter_mode = inviter.get('mode', '1v1')
        inviter_match_mode = _PORTS.player_match_mode()(inviter)
        target_mode = target.get('mode', '1v1')
        if (
            inviter_mode not in _PORTS.DUEL_INVITE_MODES()
            or target_mode != inviter_mode
            or _PORTS.player_match_mode()(target) != inviter_match_mode
        ):
            _PORTS.emit()('server_error', {'message': '双方模式不一致，无法邀请'})
            return
        blocked_mod_unlock_sids = [
            psid for psid, player in ((sid, inviter), (target_sid, target))
            if _PORTS.mod_unlock_required_for_match_mode()(player, inviter_match_mode)
        ]
        if blocked_mod_unlock_sids:
            _emit_invite_mod_unlock_notices(blocked_mod_unlock_sids, inviter_match_mode)
            _PORTS.emit()('server_error', {
                'message': _INVITE_MOD_UNLOCK_MESSAGE,
                'reason': 'mod_unlock_choice_required',
            })
            return
        # 操纵现实：娱乐1v1邀请可携带特殊模式旗标。确认弹窗的二次提交
        # （confirmed=true）不带 reality 键时保留首次存储，避免覆盖丢失。
        if 'reality' in (data or {}) or sid not in _PORTS.invite_special_modes():
            _PORTS.invite_special_modes()[sid] = {
                'reality': bool(data.get('reality')) and inviter_match_mode == 'casual_1v1',
                'fancy': bool(data.get('fancy')) and inviter_match_mode == 'casual_1v1',
                'ordered': bool(data.get('ordered')) and inviter_match_mode == 'casual_1v1',
            }

        if inviter_match_mode in _PORTS.RANKED_MATCH_MODES():
            failure = _ranked_invite_failure(inviter, target)
            if failure is not None:
                message, reason = failure
                _PORTS.emit()('server_error', {'message': message, 'reason': reason})
                return
        if not _PORTS.same_match_mod_preference()(inviter_match_mode, [inviter, target]):
            message = '模组组合不一致，无法开始对局'
            mod_mismatch_payload = {
                'message': message,
                'reason': 'mod_mismatch',
                'your_mods': _PORTS.player_mod_match_payload()(inviter),
                'other_mods': _PORTS.player_mod_match_payload()(target),
            }
        else:
            inviter_name = inviter.get('nickname', '?')
            target_name = target.get('nickname', '?')
    if mod_mismatch_payload is not None:
        _PORTS.socketio().emit('mod_mismatch', mod_mismatch_payload, room=sid)
        _PORTS.socketio().emit('server_error', {'message': mod_mismatch_payload['message'], 'reason': 'mod_mismatch'}, room=sid)
        return

    inviter_gr_preview = _PORTS.gr_preview_payload_for_sids()(inviter_match_mode, match_sids, sid)
    target_gr_preview = _PORTS.gr_preview_payload_for_sids()(inviter_match_mode, match_sids, target_sid)
    if not bool(data.get('confirmed')):
        _PORTS.socketio().emit('invite_confirm_required', {
            'target_sid': target_sid,
            'target_name': target_name,
            'mode': inviter_mode,
            'match_mode': inviter_match_mode,
            'gr_preview_text': inviter_gr_preview.get('text', ''),
            'gr_preview': inviter_gr_preview,
        }, room=sid)
        _PORTS.broadcast_lobby()()
        return

    def expire_invite() -> None:
        with _PORTS._lock():
            # A queued callback may still run after cancellation.
            if _duel_invite_timers.get(sid) is not timer:
                return
            timed_out_target = _PORTS.invites().get(sid)
            _remove_duel_invite_locked(sid)
            if timed_out_target is None:
                return
            _PORTS.socketio().emit('invite_expired', {
                'inviter_sid': sid,
                'message': '邀请已超时，请让邀请方重新发起',
            }, room=timed_out_target)
            _PORTS.socketio().emit('invite_expired', {
                'target_sid': timed_out_target,
                'message': '对方没有及时回应，邀请已超时',
            }, room=sid)
        _PORTS.broadcast_lobby()()

    with _PORTS._lock():
        if sid not in _PORTS.players() or target_sid not in _PORTS.players():
            _PORTS.emit()('server_error', {'message': '目标玩家不存在'})
            return
        if sid in _PORTS.invites():
            return
        inviter = _PORTS.players()[sid]
        target = _PORTS.players()[target_sid]
        if not _PORTS.player_is_lobby_match_available()(sid):
            _PORTS.emit()('server_error', {'message': '只有大厅中的玩家可以发送邀请'})
            return
        if not _PORTS.player_is_lobby_match_available()(target_sid):
            _PORTS.emit()('server_error', {'message': '目标玩家不在大厅'})
            return
        # 2026-10-19 管理员豁免：管理员可邀请已关闭对局邀请的玩家。
        if not _PORTS.player_accepts_game_invites()(target) and not _PORTS.player_is_admin_inviter()(inviter):
            _PORTS.emit()('server_error', {'message': '该玩家已关闭对局邀请', 'reason': 'game_invites_disabled'})
            return
        if not _PORTS.same_runtime_scope_players()(inviter, target):
            _PORTS.emit()('server_error', {'message': _PORTS.runtime_scope_mismatch_message()()})
            return
        if (
            inviter.get('mode', '1v1') != inviter_mode
            or target.get('mode', '1v1') != inviter_mode
            or _PORTS.player_match_mode()(inviter) != inviter_match_mode
            or _PORTS.player_match_mode()(target) != inviter_match_mode
        ):
            _PORTS.emit()('server_error', {'message': '双方模式不一致，无法邀请'})
            return
        if (
            _PORTS.mod_unlock_required_for_match_mode()(inviter, inviter_match_mode)
            or _PORTS.mod_unlock_required_for_match_mode()(target, inviter_match_mode)
        ):
            _emit_invite_mod_unlock_notices((sid, target_sid), inviter_match_mode, recheck=True)
            _PORTS.emit()('server_error', {
                'message': _INVITE_MOD_UNLOCK_MESSAGE,
                'reason': 'mod_unlock_choice_required',
            })
            return
        if inviter_match_mode in _PORTS.RANKED_MATCH_MODES():
            failure = _ranked_invite_failure(inviter, target)
            if failure is not None:
                message, reason = failure
                _PORTS.emit()('server_error', {'message': message, 'reason': reason})
                return
        if not _PORTS.same_match_mod_preference()(inviter_match_mode, [inviter, target]):
            _PORTS.emit()('server_error', {'message': '模组组合不一致，无法开始对局', 'reason': 'mod_mismatch'})
            return
        timer = threading.Timer(30.0, expire_invite)
        timer.daemon = True
        _duel_invite_timers[sid] = timer
        _PORTS.invites()[sid] = target_sid
        invite_flags = _PORTS.invite_special_modes().get(sid) or {}
        inviter_name = inviter.get('nickname', inviter_name)

    _PORTS.broadcast_lobby()()

    if inviter_gr_preview.get('text'):
        _PORTS.socketio().emit('invite_gr_preview', {'text': inviter_gr_preview.get('text'), 'gr_preview': inviter_gr_preview}, room=sid)
    _PORTS.socketio().emit('invite_received', {
        'inviter_sid': sid,
        'inviter_name': inviter_name,
        'gr_preview_text': target_gr_preview.get('text', ''),
        'gr_preview': target_gr_preview,
        'mode': inviter_mode,
        'match_mode': inviter_match_mode,
        'reality': bool(invite_flags.get('reality')),
        'fancy': bool(invite_flags.get('fancy')),
        'ordered': bool(invite_flags.get('ordered')),
    }, room=target_sid)
    timer.start()


def validate_invited_card_pool(
    player_sids: list[str],
    first_player: Callable[[], dict[str, Any] | None],
    runtime_mode: Callable[[], str],
) -> tuple[bool, set[str] | None]:
    try:
        allowed_card_ids = _PORTS.validated_match_allowed_card_ids()(first_player(), runtime_mode())
    except ValueError as exc:
        _PORTS.emit_match_start_failed()(player_sids, str(exc), reason='mod_loadout_unavailable')
        return False, None
    pool_issue = _PORTS.runtime_card_pool_issue()(allowed_card_ids, runtime_mode())
    if pool_issue:
        _PORTS.emit_match_start_failed()(player_sids, pool_issue, reason='content_temporarily_disabled')
        return False, None
    return True, allowed_card_ids


def register_invited_room_locked(
    room_id: int, player_sids: list[str], allowed_card_ids: set[str] | None, *,
    mode: str, match_type: str, match_mode: str, defer_loadout: bool,
    first_player: Callable[[], dict[str, Any]],
    loadout_player: Callable[[], dict[str, Any]] | None = None,
) -> "GameRoom":
    """Register a room after the caller's invite checks and cleanup."""
    room = _PORTS.GameRoom()(
        room_id,
        player_sids,
        allowed_card_ids,
        mode=mode,
        beta_mode=bool(first_player().get('beta_mode', False)),
        match_type=match_type,
        match_mode=match_mode,
        ports=_PORTS._ROOM_PORTS(),
    )
    if not defer_loadout:
        _PORTS.capture_room_match_loadout()(room, first_player())
        if loadout_player is None:
            loadout_player = first_player
        _PORTS.apply_v2_loadout_to_engine()(room.engine, loadout_player(), room.mode)
    _PORTS.rooms()[room_id] = room
    return room


def on_accept_invite(data):
    global _next_room_id
    sid = _PORTS.request().sid
    data = _PORTS.socket_guard()('accept_invite', data, require_player=True)
    if data is None:
        return
    try:
        inviter_sid = _PORTS.validate_socket_sid()(data.get('inviter_sid'), name='inviter_sid')
    except ValueError as exc:
        _PORTS._security_illegal()(sid, 'accept_invite', str(exc))
        return
    if _PORTS.reject_new_match_if_draining()([sid, inviter_sid], 'accept_invite'):
        return
    pending_loadout = None
    with _PORTS._lock():
        current_player = _PORTS.players().get(sid)
        fallback_mod_payload = _PORTS.player_mod_preference_payload()(current_player) if current_player else None
    if _PORTS.has_mod_loadout_payload()(data):
        try:
            pending_loadout = _PORTS.resolve_mod_loadout_payload()(data, fallback_payload=fallback_mod_payload)
        except Exception as exc:
            _PORTS.emit()('server_error', {'message': f'模组设置保存失败：{exc}'})
            return
    with _PORTS._lock():
        if inviter_sid not in _PORTS.players() or sid not in _PORTS.players():
            # 2026-11-18：邀请方/接受方会话已经不在了，以前这里直接 return，
            # 被邀请方点了「接受」却什么提示都没有。
            _PORTS.emit()('server_error', {'message': '邀请已失效：有玩家已离开大厅', 'reason': 'invite_expired'})
            return
        # 同账号的另一个标签页（例如 2048 小游戏页）也可以接受这条邀请。
        if _PORTS.resolve_pending_invite_for_sid()(inviter_sid) is None:
            # 邀请不存在或已超过 30 秒自动作废：必须给接受方一个提示。
            _PORTS.emit()('server_error', {'message': '邀请已失效，请让邀请方重新发起', 'reason': 'invite_expired'})
            return
        invite_flags = _remove_duel_invite_locked(inviter_sid)
        inviter = _PORTS.players()[inviter_sid]
        accepter = _PORTS.players()[sid]
        if not _PORTS.player_is_lobby_match_available()(inviter_sid) or not _PORTS.player_is_lobby_match_available()(sid):
            _PORTS.emit()('server_error', {'message': '邀请已失效：有玩家已离开大厅'})
            return
        if pending_loadout:
            community_fields, loadout = pending_loadout
            _PORTS.apply_mod_loadout_to_player()(accepter, loadout, community_fields)
        inviter_match_mode = _PORTS.player_match_mode()(inviter)
        # 挂在休闲花园小游戏页的接受者只是一个"在线占位"：presence 登录写死的
        # casual_1v1 不代表真实偏好（GB-205：邀请方在其它模式时被"双方模式
        # 不一致"静默拒绝）。接受时以邀请方的模式为准，人反正要离开小游戏页。
        if str(accepter.get('status') or '') == 'minigame':
            accepter['match_mode'] = inviter_match_mode
            accepter['mode'] = inviter.get('mode')
        if _PORTS.player_match_mode()(accepter) != inviter_match_mode:
            _PORTS.emit_match_start_failed()([inviter_sid, sid], '邀请已失效：双方模式不一致', reason='match_mode_mismatch')
            return
        engine_mode, match_type, canonical_match_mode = _PORTS.pvp_match_mode_parts()(inviter_match_mode)
        if engine_mode != inviter.get('mode') or engine_mode != accepter.get('mode'):
            _PORTS.emit_match_start_failed()([inviter_sid, sid], '邀请已失效：对局类型不一致', reason='match_mode_mismatch')
            return
        if match_type == 'ranked':
            # 邀请与接受之间段位可能变化，成局前再强制一次段位差规则。
            failure = _ranked_invite_failure(inviter, accepter)
            if failure is not None:
                message, reason = failure
                _PORTS.emit_match_start_failed()([inviter_sid, sid], message, reason=reason)
                return
        if not _PORTS.same_runtime_scope_players()(inviter, accepter):
            _PORTS.emit_match_start_failed()([inviter_sid, sid], _PORTS.runtime_scope_mismatch_message()(), reason='runtime_scope_mismatch')
            return
        if (
            _PORTS.mod_unlock_required_for_match_mode()(inviter, inviter_match_mode)
            or _PORTS.mod_unlock_required_for_match_mode()(accepter, inviter_match_mode)
        ):
            _emit_invite_mod_unlock_notices((inviter_sid, sid), inviter_match_mode, recheck=True)
            _PORTS.emit_match_start_failed()(
                [inviter_sid, sid],
                _INVITE_MOD_UNLOCK_MESSAGE,
                reason='mod_unlock_choice_required',
            )
            return
        if not _PORTS.same_match_mod_preference()(inviter_match_mode, [inviter, accepter]):
            _PORTS.emit_mod_mismatch()(inviter_sid, accepter)
            _PORTS.emit_mod_mismatch()(sid, inviter)
            return
        room_id = _PORTS._next_room_id()
        _PORTS._b36_bump_next_room_id()(1)
        casual_mod_draw = canonical_match_mode in _PORTS.MOD_DRAW_MATCH_MODES()
        allowed_card_ids = None
        if not casual_mod_draw:
            valid_pool, allowed_card_ids = validate_invited_card_pool(
                [inviter_sid, sid], lambda: inviter, lambda: inviter.get('mode', '1v1'),
            )
            if not valid_pool:
                return
        room_reality_mode = bool(invite_flags.get('reality')) and canonical_match_mode == 'casual_1v1'
        room_fancy_mode = bool(invite_flags.get('fancy')) and canonical_match_mode == 'casual_1v1'
        room_ordered_mode = bool(invite_flags.get('ordered')) and canonical_match_mode == 'casual_1v1'
        _PORTS.clear_pending_match_invites_for_sids_locked()([inviter_sid, sid])
        room = register_invited_room_locked(
            room_id, [inviter_sid, sid], allowed_card_ids, mode=engine_mode,
            match_type=match_type, match_mode=canonical_match_mode, defer_loadout=casual_mod_draw,
            first_player=lambda: inviter,
        )
        _PORTS.admin_event()('game', f"room {room_id} created mode={room.match_mode}: {inviter['nickname']} vs {accepter['nickname']}")
        inviter['room_id'] = room_id
        inviter['status'] = 'in_game'
        accepter['room_id'] = room_id
        accepter['status'] = 'in_game'
        room.engine.player_names = [inviter['nickname'], accepter['nickname']]
        # 操纵现实：建房即落位（修复2026-10-25：此前只在模组抽取分支内赋值，
        # 娱乐1v1走 elif 分支时属性从未被设置）。
        room.reality_mode = room_reality_mode
        room.fancy_mode = room_fancy_mode
        room.ordered_mode = room_ordered_mode
        room.store_player_profile(inviter_sid, 0, inviter)
        room.store_player_profile(sid, 1, accepter)
        if casual_mod_draw:
            try:
                shared_profile = _PORTS.casual_shared_mod_profile()(inviter)
                if _PORTS.casual_shared_mod_signature()(shared_profile) != _PORTS.casual_shared_mod_signature()(_PORTS.casual_shared_mod_profile()(accepter)):
                    raise ValueError('娱乐模组或社区模组选择不一致')
                room.casual_shared_mod_profile = shared_profile
                _PORTS.start_casual_room_or_event_select()(room, shared_profile)
            except Exception as exc:
                _PORTS._abort_casual_room_to_lobby_locked()(room, str(exc), reason='mod_mismatch')
                return
        elif _PORTS.room_match_mode()(room) == 'casual_1v1' and getattr(room, 'ordered_mode', False):
            if not _PORTS._ordered_start_match()(room):
                _PORTS._abort_casual_room_to_lobby_locked()(
                    room, '乱中有序卡组无效，无法开始对局', reason='ordered_deck_invalid',
                )
                return
        elif _PORTS.room_match_mode()(room) == 'casual_1v1' and getattr(room, 'fancy_mode', False):
            # 花样百出：使用双方启用卡组，仍保留配装处理子选择。
            if not _PORTS._fancy_start_match()(room):
                _PORTS._abort_casual_room_to_lobby_locked()(
                    room, '花样百出卡组无效，无法开始对局', reason='fancy_deck_invalid',
                )
                return
        elif _PORTS.room_match_mode()(room) == 'casual_1v1' and getattr(room, 'reality_mode', False):
            # 操纵现实（修复 2026-10-25）：娱乐1v1不经过模组抽取链，
            # 此前 reality ban 从未被触发——在这里直接进入 ban 阶段。
            _PORTS._begin_reality_ban_locked()(room)
        else:
            room.engine.start_event_select_first()
            _PORTS.record_room_replay_keyframe()(room, 'event_select_start')
            for pidx in range(len(room.player_sids)):
                psid = room.player_sids[pidx]
                _PORTS.emit_room_game_phase()(room, psid, 'event_select')
                _PORTS.send_event_state()(room, pidx)
    _PORTS.broadcast_lobby()()

def on_decline_invite(data):
    sid = _PORTS.request().sid
    data = _PORTS.socket_guard()('decline_invite', data, require_player=True)
    if data is None:
        return
    try:
        inviter_sid = _PORTS.validate_socket_sid()(data.get('inviter_sid'), name='inviter_sid')
    except ValueError as exc:
        _PORTS._security_illegal()(sid, 'decline_invite', str(exc))
        return
    changed = False
    with _PORTS._lock():
        # 同账号的另一个标签页也可以拒绝（与接受同一条规则）。
        if _PORTS.resolve_pending_invite_for_sid()(inviter_sid) is not None:
            _remove_duel_invite_locked(inviter_sid)
            changed = True
            if inviter_sid in _PORTS.players():
                _PORTS.socketio().emit('invite_declined', {'target_sid': sid}, room=inviter_sid)
    if changed:
        _PORTS.broadcast_lobby()()

def on_return_lobby(data=None):
    global _next_room_id
    sid = _PORTS.request().sid
    data = _PORTS.socket_guard()('return_lobby', data, require_player=True, allow_empty=True)
    if data is None:
        return
    ai_returned = False
    ai_stale_context = False
    with _PORTS._lock():
        ai_context = bool(
            _PORTS.players().get(sid) is not None
            and (sid in _PORTS.ai_test_sessions() or sid in _PORTS.ai_test_starting())
        )
    if ai_context:
        # 原生运算挂起期间也必须能退出对局——强制终结，别把玩家锁死。
        with _PORTS._lock():
            _pending_meta = _PORTS.ai_test_sessions().get(sid)
        if _PORTS._phelren_native_completion_pending()(_pending_meta):
            _PORTS._force_abandon_ai_test_session()(
                sid,
                reason='return_lobby_during_native_call',
                notify_message='已退出对局',
            )
            return
        action_lock = _PORTS._try_acquire_solo_action()(sid, 'return_lobby')
        if action_lock is None:
            return
        try:
            with _PORTS._lock():
                player = _PORTS.players().get(sid)
                ai_meta = _PORTS.ai_test_sessions().get(sid)
                if player is not None and (ai_meta is not None or sid in _PORTS.ai_test_starting()):
                    supplied_match_key = str(data.get('match_key') or '').strip()
                    current_match_key = _PORTS._ai_test_match_key()(ai_meta) if ai_meta else ''
                    if supplied_match_key and current_match_key and supplied_match_key != current_match_key:
                        ai_stale_context = True
                    else:
                        _PORTS._drop_solo_session_locked()(sid)
                        player['room_id'] = None
                        player['status'] = 'lobby'
                        ai_returned = True
        finally:
            action_lock.release()
    if ai_stale_context:
        _PORTS.socketio().emit('action_rejected', {
            'event': 'return_lobby',
            'code': 'STATE_VERSION_OLD',
            'message': '旧对局的返回操作已忽略',
        }, room=sid)
        _PORTS.send_solo_state_with_pending()(sid)
        return
    if ai_returned:
        payload = {
            'phase': 'lobby',
            'solo': False,
            'ai_test': False,
            'mode': '1v1',
        }
        payload.update(_PORTS.instance_payload()())
        _PORTS.socketio().emit('game_phase', payload, room=sid)
        _PORTS.broadcast_lobby()()
        return
    left_spectate = False
    left_spectate_room = None
    with _PORTS._lock():
        if sid not in _PORTS.players():
            return
        player = _PORTS.players()[sid]
        _PORTS.admin_event()(
            'player',
            f'{player.get("nickname", "?")} requested return_lobby status={player.get("status")} room_id={player.get("room_id")}',
            sid=sid,
            room_id=player.get('room_id'),
        )
        if player.get('spectating_room') is not None:
            spectating_room_id = player.get('spectating_room')
            spectating_room = _PORTS.rooms().get(spectating_room_id)
            if spectating_room is not None:
                supplied_room_id = data.get('room_id')
                supplied_match_key = str(data.get('match_key') or '').strip()
                if (
                    supplied_room_id not in (None, '')
                    and str(supplied_room_id) != str(spectating_room_id)
                ) or (
                    supplied_match_key
                    and supplied_match_key != _PORTS.room_match_key()(spectating_room)
                ):
                    _PORTS.soft_reject()(
                        sid,
                        'return_lobby',
                        'STATE_VERSION_OLD',
                        room=spectating_room,
                        pidx=-1,
                        send_state=False,
                    )
                    return
            left_spectate = True
            left_spectate_room = _PORTS._handle_leave_spectate_internal()(sid)
        room_id = player.get('room_id')
        if room_id is not None and room_id in _PORTS.rooms():
            room = _PORTS.rooms()[room_id]
            room_phase = getattr(room.engine, 'phase', '')
            _PORTS.admin_event()(
                'player',
                f'return_lobby handling room={room_id} room_phase={room_phase} game_over={getattr(room.engine, "game_over", False)}',
                sid=sid,
                room_id=room_id,
            )
            pidx = room.player_index(sid)
            supplied_room_id = data.get('room_id')
            supplied_match_key = str(data.get('match_key') or '').strip()
            context_supplied = supplied_room_id not in (None, '') or bool(supplied_match_key)
            room_id_matches = (
                supplied_room_id in (None, '')
                or str(supplied_room_id) == str(room_id)
            )
            match_key_matches = (
                not supplied_match_key
                or supplied_match_key == _PORTS.room_match_key()(room)
            )
            if not room_id_matches or not match_key_matches:
                _PORTS.soft_reject()(
                    sid,
                    'return_lobby',
                    'STATE_VERSION_OLD',
                    room=room,
                    pidx=pidx,
                    send_state=True,
                )
                return
            if pidx >= 0 and not getattr(room.engine, 'game_over', False) and not context_supplied:
                _PORTS.soft_reject()(
                    sid,
                    'return_lobby',
                    'STATE_VERSION_OLD',
                    message='旧对局的返回操作已忽略',
                    room=room,
                    pidx=pidx,
                    send_state=True,
                )
                return
            if pidx >= 0 and not getattr(room.engine, 'game_over', False):
                current_team = _PORTS._room_team_for_player()(room, pidx)
                disconnected_teams = set(_PORTS._room_disconnected_teams()(room))
                if current_team >= 0:
                    disconnected_teams.add(current_team)
                if len(disconnected_teams) >= 2:
                    ended = _PORTS._finish_room_by_health_tiebreak()(room, '双方中途退出')
                else:
                    ended = _PORTS._finish_room_by_forfeit()(room, pidx, player.get('nickname', '?'), '中途退出')
                _PORTS.record_room_replay_action()(room, 'player_exit', pidx, {
                    'nickname': player.get('nickname', '?'),
                    'game_over': ended,
                })
                if ended:
                    _PORTS._cancel_room_reconnect_timers()(room)
                    for other_sid in room.player_sids:
                        if _PORTS.room_player_session_is_current()(room, other_sid):
                            payload = {
                                'timeout': True,
                                'game_over': True,
                                **_PORTS.room_event_context()(room),
                            }
                            if other_sid != sid:
                                _PORTS.socketio().emit('opponent_disconnected', payload, room=other_sid)
                            _PORTS.emit_room_game_phase()(room, other_sid, 'game_over')
                    _PORTS.broadcast_game_state()(room)
            elif pidx >= 0 and getattr(room.engine, 'game_over', False):
                room._rematch_votes.discard(sid)
                if sid not in getattr(room, '_returned_lobby_sids', set()):
                    room._returned_lobby_sids.add(sid)
                    room._returned_lobby_names[sid] = player.get('nickname', '?')
                    payload = {
                        'player_name': player.get('nickname', '?'),
                        'reason': 'player_returned_lobby',
                        **_PORTS.room_event_context()(room),
                    }
                    for other_sid in room.player_sids:
                        if other_sid != sid and _PORTS.room_player_session_is_current()(room, other_sid):
                            _PORTS.socketio().emit('player_returned_lobby', payload, room=other_sid)
                    _PORTS.emit_rematch_state()(room)
            if not any(psid != sid and psid in _PORTS.players() and _PORTS.players()[psid].get('room_id') == room_id for psid in room.player_sids) and not getattr(room, 'spectators', []):
                _PORTS._cancel_game_over_cleanup_timer()(room)
                _PORTS.rooms().pop(room_id, None)
        player['room_id'] = None
        player['status'] = 'lobby'
    if left_spectate:
        payload = _PORTS.room_event_context()(left_spectate_room) if left_spectate_room is not None else {}
        _PORTS.socketio().emit('spectate_leave', payload, room=sid)
    if left_spectate_room is not None:
        _PORTS.broadcast_game_state()(left_spectate_room)
    _PORTS.broadcast_lobby()()


_EVENT_HANDLERS = {
    "login": on_login,
    "update_mod_settings": on_update_mod_settings,
    "disconnect": on_disconnect,
    "reconnect_accept": on_reconnect_accept,
    "reconnect_decline": on_reconnect_decline,
    "invite": on_invite,
    "accept_invite": on_accept_invite,
    "decline_invite": on_decline_invite,
    "return_lobby": on_return_lobby,
}

_MEASURED_EVENTS = ("login", "update_mod_settings")

def install_app_session_socket(socketio, ports: AppSessionSocketPorts, events) -> None:
    """按 events 顺序把迁移出的处理器注册回宿主 socketio，保持前像注册顺序与包装。"""
    global _PORTS
    _PORTS = ports
    for event in events:
        handler = _EVENT_HANDLERS[event]
        if event in _MEASURED_EVENTS:
            handler = ports.measure_socket_action()(event)(handler)
        socketio.on(event)(handler)
