try:
    import eventlet
    eventlet.monkey_patch()
except Exception:
    eventlet = None

import sys
import os
import io
import re
import time
import json
import math
import random
import threading
import copy
import pickle
import zlib
import shutil
import shlex
import hashlib
import hmac
import ipaddress
import secrets
import uuid
import platform
import subprocess
import sqlite3
import traceback
import mimetypes

mimetypes.add_type('text/javascript', '.mjs')
mimetypes.add_type('application/wasm', '.wasm')

from gtn.rules import rank_system
from gtn.application import ranked_availability
from gtn.storage import fancy_decks, ordered_decks
import db as db_module
from functools import wraps
from contextlib import closing
from collections import deque, OrderedDict
from datetime import datetime, timedelta, timezone
from urllib.parse import urlencode, urlsplit

try:
    # Phelren work runs inside Eventlet's native tpool threads.  Capacity
    # ownership must therefore use the unpatched threading primitives: a
    # request greenlet may disappear after disconnect, while the native worker
    # still has to be able to return its permit independently.
    _NATIVE_THREADING = eventlet.patcher.original('threading') if eventlet is not None else threading
except Exception:
    _NATIVE_THREADING = threading
    if eventlet is not None:
        print(
            '[startup] WARNING: native threading primitives unavailable; '
            'Phelren capacity isolation is degraded',
            flush=True,
        )

from flask import Flask, render_template, jsonify, request, send_from_directory, send_file, session, g, redirect
from flask_socketio import SocketIO, emit, join_room, leave_room
from werkzeug.security import check_password_hash, generate_password_hash
from gtn.application.achievement_flags import append_match_progress_flags
from gtn.application.admin_community import AdminCommunityPorts, execute_admin_community_command
from gtn.application.admin_console_aux import (
    AdminConsoleAuxPorts,
    _rank_console_command,
    admin_completions,
    install_admin_console_aux,
)
from gtn.application.admin_commands import (
    _install_admin_command_translations,
    _quote_admin_parts,
    _translate_structured_admin_command,
    _usage_for_command,
    ADMIN_COMMAND_DIRECT_TRANSLATIONS,
    ADMIN_COMMAND_TREE,
    admin_console_command_runs_in_background,
    admin_console_command_tokens,
    command_error,
    console_out,
    redact_admin_command_line,
    render_admin_help,
    unknown_command_error,
)
from gtn.application.admin_jobs import AdminJob, AdminJobPorts, AdminJobs
from gtn.application.admin_replay import AdminReplayPorts, execute_admin_replay_command
from gtn.application.admin_command_runtime import (
    AdminCommandRuntimePorts,
    admin_player_get_output as admin_player_get_output,
    execute_admin_command as _execute_admin_command_runtime,
    install_admin_command_runtime as _install_admin_command_runtime,
    parse_report_resolution_options as parse_report_resolution_options,
    set_maintenance_notice as set_maintenance_notice,
    zh_status as zh_status,
)
from gtn.application.chat_history_runtime import (
    ADMIN_GAME_CHAT_VISIBLE_LIMIT,
    CHAT_CACHE_LIMIT,
    LOBBY_CHAT_VISIBLE_LIMIT,
    ChatHistoryPorts,
    ChatHistoryRuntime,
    _chat_entry_signature,
    _lobby_chat_scope_key,
    _story_lobby_chat_room,
    _lobby_chat_time_label,
    _room_chat_next_id_locked,
    _room_chat_visible_player_ids,
    update_room_chat_message_id_locked,
    room_chat_history_for_sid,
)
from gtn.application.chat_input_runtime import ChatInputPorts, ChatInputRuntime
from gtn.application.chat_recall_runtime import ChatRecallPorts, ChatRecallRuntime
from gtn.application.maintenance_notice import build_maintenance_notice_payload
from gtn.application.replay_capture import ReplayCapture, ReplayLimits, replay_json_safe as _replay_json_safe
from gtn.application.spectator_projection import project_spectator_state
from gtn.transport.latency_pong import build_latency_pong
from gtn.transport.leisure_ticket_http import install_leisure_ticket_api
from gtn.minigames import leisure_ticket, leisure_ticket_settlement
from gtn.storage.cosmetics import card_skins
from gtn.application import battle_pass
from gtn.storage.cosmetics import player_skins, eye_styles, mouth_styles
from gtn.storage.cosmetics import backgrounds
from gtn.application.story import story_local
from gtn.application.feedback import feedback_attachments
from gtn.minigames import (
    minigame_2048,
    minigame_2048_service,
    minigame_registry,
    minigame_suika_service,
)
from gtn.application import afdian_service
from gtn.infrastructure.ai_local_bridge import LocalAiBridgeError, get_local_ai_worker
from gtn.application.ai_training_capture import (
    append_public_history as append_ai_training_public_history,
    capture_decision as capture_human_training_decision,
    room_is_capture_eligible,
    room_capture_summary,
)
from game_engine import GameEngine, qualifies_backwater_achievement
from game_engine_2v2 import GameEngine2v2
from game_engine_urf import GameEngineInfiniteFire
from gtn.application import match_launch as _match_launch
from gtn.application.match_mode import (
    DUEL_INVITE_MODES,
    MOD_DRAW_MATCH_MODES,
    PVP_MATCH_MODES,
    PVP_MODES,
    RANKED_MATCH_MODES,
    normalize_pvp_match_mode,
    player_match_mode,
    pvp_match_mode_parts,
    room_match_key,
    room_match_mode,
    room_match_payload,
    room_match_type,
)
from gtn.application.mod_loadout_runtime import (
    ModLoadoutPorts,
    ModLoadoutRuntime,
    _community_source_hash,
    _community_source_uploaded_at,
    _community_source_upload_order,
    _v2_int,
    _v2_card_type,
    _v2_card_name_from_id,
    has_mod_loadout_payload,
)
from gtn.application.rematch import RematchPorts, RematchRejection, restart_voted_room_locked
from gtn.application.room import GameRoom, RoomPorts
from gtn.application.seat_refill import SeatRefillPorts, send_game_state_to as _send_game_state_to_with_ports
from cards import (
    CardDef, CardInstance, CARD_DEFS, DRAFT_RATIO, DECK_SIZE, build_draft_pool, generate_draft_options,
    create_random_weighted_deck_def_ids, fixed_same_type_draw_ratio, same_type_draw_probabilities,
    ALL_MOD_SHARED_CARD_IDS,
    INITIAL_HEALTH, INITIAL_ELIXIR, INITIAL_MAGIC, FIRST_PLAYER_ELIXIR,
    SECOND_PLAYER_HEALTH, INITIAL_HAND_SIZE, FIRST_PLAYER_HAND_SIZE, ERROR_CARD_ID,
    normalize_card_flag, normalize_card_flags,
    card_trigger_ready_turns,
)
from mod_loader import (
    GAME_VERSION,
    get_mod_asset,
    invalidate_mod_cache,
    load_all_mods,
    merge_mod_cards_to_card_defs,
    mod_category,
    mod_display_order_key,
    sort_mods_for_display,
)
from mod_loadout_v2 import build_v2_loadout
from mod_spec_v2 import sha256_json
from gtn.content.font_subsets import ensure_community_font_subset
from gtn.content.card_i18n import apply_card_i18n_defaults, card_text, event_text
from gtn.infrastructure.runtime_errors import set_mod_runtime_error_logger
from gtn.infrastructure.runtime_budget import ActionWorkBudgetExceeded
from gtn.content.title_styles import (
    parse_title_style,
    title_style_fallback_color,
    title_style_plain_text,
    title_style_json,
)
from gtn.content.story.story_content import STORY_CHARACTERS, story_content_payload
from gtn.application.story.solo_runs import SoloRunPorts, SoloStoryRuns
from gtn.application.story.story_discovery import collect_story_discoveries
from gtn.rules.story_engine import StoryActionError, apply_story_action
from gtn.rules.story_mode import (
    STORY_CONTENT_VERSION,
    STORY_RULES_VERSION,
    build_initial_story_state,
)
from gtn.application.story.story_admin import (
    execute_story_admin_command,
    story_admin_content_values,
)
from gtn.rules.story_progress import (
    story_character_is_unlocked,
    story_journey_is_unlocked,
)
from gtn.rules.story_coop_live import COOP_STORY_CONTENT_VERSION
from gtn.infrastructure.r2_mods import (
    R2ConfigError,
    cleanup_orphaned_community_uploads,
    create_presigned_mod_upload,
    delete_community_mod,
    get_community_index,
    get_r2_health_snapshot,
    list_repository_objects,
    load_community_mod,
    permanently_delete_repository_object,
    record_r2_failure,
    register_community_mod,
    validate_community_mod_url,
    fetch_json_from_public_url,
)
from db import (
    DB_PATH,
    TITLE_COLOR_TOKENS,
    abandon_story_run,
    add_user_play_seconds,
    admin_change_username,
    admin_clear_user_role,
    admin_grant_user_title,
    admin_list_title_catalog,
    admin_grant_user_achievement,
    admin_remove_user_title,
    admin_set_title_catalog_style,
    admin_adjust_user_gr,
    admin_change_user_password,
    admin_set_user_gr,
    admin_set_user_ban,
    admin_set_user_role,
    admin_restore_deleted_user,
    admin_snapshot_user_gr,
    adjust_user_thorn_dew,
    adjust_user_golden_dew,
    get_user_golden_dew,
    award_match_thorn_dew,
    add_friend_request,
    apply_gr_match_result,
    change_username,
    change_user_password,
    cleanup_expired_friend_requests_once,
    cleanup_expired_content_disables_once,
    cleanup_old_dm_messages_once,
    commit_story_run_action,
    create_story_run,
    record_story_play,
    create_report_entry,
    create_remember_token,
    create_user,
    current_gr_season,
    db_slow_log,
    find_user_for_admin,
    format_duration_zh,
    feedback_is_staff,
    feedback_unread_count,
    get_dm_messages,
    get_client_settings,
    save_client_settings,
    get_feedback_messages,
    get_admin_user_detail,
    get_active_story_run,
    get_chat_message_info,
    get_story_run_action,
    get_story_progress,
    get_story_bank,
    get_chat_message_with_context,
    get_db_connection,
    get_leaderboard_rank,
    get_ip_ban_status,
    get_active_user_warnings,
    get_user_ban_status,
    get_user_keybindings,
    get_user_thorn_dew,
    get_user_title_center,
    get_user_title_shop,
    get_title_editor_workspace,
    get_report_detail,
    get_user_by_id,
    get_user_by_id_for_session,
    get_user_role_profile,
    user_role_type,
    get_user_by_username,
    get_user_thorn_dew_center,
    get_user_achievement_center,
    is_user_muted_db,
    list_friends,
    list_content_disables,
    list_lobby_chat_entries,
    list_dm_threads,
    list_feedback_threads,
    list_leaderboard,
    list_user_gr_snapshots,
    list_card_draft_stats,
    list_average_round_stats,
    list_opening_event_stats,
    list_story_discoveries,
    list_ip_bans,
    list_active_moderation_records,
    list_user_recent_ips,
    list_reports,
    search_handling_matches,
    list_user_roles,
    list_user_titles,
    list_user_thorn_dew_transactions,
    claim_user_daily_checkin,
    begin_user_online_session,
    mark_user_last_seen,
    mark_story_discoveries_viewed,
    mark_friend_notifications_read_for_user,
    normalize_skin_config,
    normalize_username_key,
    preview_gr_match_result,
    preview_rank_match_result,
    process_live_achievement_flags,
    public_identity_batch_conn,
    process_match_achievements,
    record_chat_message,
    recall_chat_message,
    recall_chat_messages_from_sender,
    record_user_ip_event,
    record_card_draft_counts,
    record_card_draft_win_result,
    get_user_rank_states,
    get_user_rank_tiers,
    record_opening_event_pick_counts,
    record_opening_event_win_result,
    record_story_discoveries,
    rebuild_card_draft_win_stats_from_matches,
    backfill_achievements_from_matches,
    backfill_cards_played_achievements_from_matches,
    backfill_match_thorn_dew_from_matches,
    compensate_legacy_match_thorn_dew,
    rebuild_gr_from_matches,
    rebuild_user_stats_from_matches,
    rebuild_user_play_seconds_from_matches,
    remove_friend,
    reset_story_run_map,
    revoke_remember_token,
    resolve_report_entry,
    respond_friend_request,
    increment_user_stats,
    hold_wal_open,
    init_db,
    list_admin_users,
    list_achievement_definitions,
    save_match_summary,
    send_dm_message,
    send_feedback_message,
    social_unread_counts,
    set_ip_ban,
    set_user_mute,
    clear_user_mute,
    list_reputation_ledger_entries,
    set_story_bank,
    spend_user_thorn_dew,
    set_user_equipped_titles,
    set_user_title_name_style,
    set_user_title_shop_locked,
    refresh_user_title_shop,
    get_card_skin_shop,
    refresh_card_skin_shop,
    purchase_card_skin_offer,
    set_user_card_skin,
    purchase_user_title_shop_offer,
    publish_title_editor_draft,
    rollback_title_catalog_revision,
    save_title_editor_draft,
    discard_title_editor_draft,
    soft_delete_user,
    upsert_content_disable,
    deactivate_content_disable,
    update_user_skin,
    update_user_keybindings,
    update_user_social_settings,
    update_feedback_status,
    update_active_ip_ban,
    update_active_user_ban,
    update_user_warning,
    verify_remember_token,
    verify_user,
)
from gtn.application.community_ops import (
    CommunityOpsError,
    create_community_announcement,
    create_community_poll,
    list_community_ops_workspace,
    mutate_community_announcement,
    mutate_community_poll,
)
from gtn.transport.account_integrity_http import (
    AccountIntegrityHttpPorts,
    install_account_integrity_api,
)
from gtn.transport.account_progression_http import (
    AccountProgressionHttpPorts,
    AchievementHttpPorts,
    install_account_progression_api,
    install_achievement_api,
)
from gtn.transport.admin_auth_http import AdminAuthHttpPorts, install_admin_auth_api
from gtn.transport.admin_console_http import AdminConsoleHttpPorts, install_admin_console_api
from gtn.transport.admin_ops_http import (
    AdminOpsHttpPorts,
    install_admin_health_full_api,
    install_admin_roster_api,
    install_admin_room_actions_api,
    install_admin_room_set_api,
    install_admin_status_health_api,
)
from gtn.transport.admin_stats_http import AdminStatsHttpPorts, install_admin_stats_api
from gtn.transport.afdian_http import AfdianHttpPorts, install_afdian_api, install_afdian_page
from gtn.transport.app_session_socket import (
    _PHELREN_RECONNECT_ACCEPT_RESERVATION_GRACE_SECONDS as _PHELREN_RECONNECT_ACCEPT_RESERVATION_GRACE_SECONDS,
    _PHELREN_RECONNECT_ACCEPT_WAIT_SECONDS as _PHELREN_RECONNECT_ACCEPT_WAIT_SECONDS,
    _phelren_reconnect_identity_matches as _phelren_reconnect_identity_matches,
    _release_phelren_reconnect_accept_reservation_locked as _release_phelren_reconnect_accept_reservation_locked,
    _reserve_phelren_reconnect_accept_locked as _reserve_phelren_reconnect_accept_locked,
    _wait_for_phelren_staging_handoff as _wait_for_phelren_staging_handoff,
    AppSessionSocketPorts,
    install_app_session_socket as _install_app_session_socket,
)
from gtn.transport.auth_http import (
    AuthHttpPorts,
    AuthSessionHttpPorts,
    install_auth_api,
    install_auth_session_api,
)
from gtn.transport.battle_pass_http import BattlePassHttpPorts, install_battle_pass_api
from gtn.transport.chat_socket import ChatSocketPorts, install_chat_socket
from gtn.transport.community_http import install_changelog_api, install_community_api, install_community_page
from gtn.transport.content_http import ContentHttpPorts, install_content_api
from gtn.transport.coop_demo_http import CoopDemoHttpPorts, install_coop_demo_api
from gtn.transport.cosmetics_http import install_cosmetics_api
from gtn.transport.deck_http import DeckHttpPorts, install_deck_api, install_deck_ordered_api
from gtn.transport.feedback_handling_http import (
    FeedbackHandlingHttpPorts,
    install_feedback_handling_api,
)
from gtn.transport.feedback_pages_http import (
    FeedbackPagePorts,
    install_feedback_issue_page,
    install_feedback_pages,
)
from gtn.transport.game_action_socket import (
    GameActionSocketPorts, combat_action_precheck, install_game_action_socket,
)
from gtn.transport.keybindings_http import KeybindingsHttpPorts, install_keybindings_api
from gtn.transport.leaderboard_http import LeaderboardHttpPorts, install_leaderboard_api
from gtn.transport.legacy_feedback_http import LegacyFeedbackPorts, install_legacy_feedback_api
from gtn.transport.minigame_http import (
    MinigameApiPorts,
    install_minigame_2048_api,
    install_minigame_api,
    install_minigame_pages,
    install_minigame_service_workers,
)
from gtn.transport.public_feedback_http import PublicFeedbackPorts, install_public_feedback_api
from gtn.transport.rank_http import RankHttpPorts, install_rank_api
from gtn.transport.replay_http import ReplayHttpPorts, install_replay_api
from gtn.transport.site_shell_http import (
    BetaAccessHttpPorts,
    CardExporterHttpPorts,
    LegacyAdminPagesHttpPorts,
    MaintenanceNoticeHttpPorts,
    ShellAssetsHttpPorts,
    SiteShellPagesHttpPorts,
    VersionHttpPorts,
    install_beta_access_api,
    install_card_exporter_api,
    install_legacy_admin_pages_api,
    install_maintenance_notice_api,
    install_shell_assets_api,
    install_site_shell_pages_api,
    install_version_api,
)
from gtn.transport.social_http import SocialDmPorts, SocialPorts, install_social_api, install_social_dm_api
from gtn.transport.story_http import (
    StoryContentHttpPorts,
    StoryHistoryHttpPorts,
    StoryLiveHttpPorts,
    StoryPresenceHttpPorts,
    StoryRunHttpPorts,
    install_retired_story_coop_routes,
    install_story_content_route,
    install_story_history_routes,
    install_story_live_routes,
    install_story_presence_routes,
    install_story_run_abandon_route,
    install_story_run_action_route,
    install_story_run_create_route,
    install_story_run_reset_map_route,
)
from gtn.transport.thorn_dew_http import ThornDewHttpPorts, install_thorn_dew_api
from gtn.transport.title_http import TitleHttpPorts, TitleShopHttpPorts, install_title_api, install_title_shop_api
from gtn.application import account_integrity
from gtn.application import mod_unlocks
from gtn.application.feedback import public_feedback
from gtn.content.text_moderation import (
    REPORT_CATEGORIES,
    VALID_MODERATION_ACTIONS,
    VALID_REPORT_ACTIONS,
    VALID_REPORT_OBJECT_TYPES,
    check_message_risk,
    check_nickname_risk,
    normalize_message,
    report_category_allowed,
)
from gtn.storage.replay_core import (
    build_replay_download_package,
    CLEANUP_HOUR,
    CLEANUP_MINUTE,
    DEFAULT_RETENTION_DAYS,
    checkpoint_db,
    cleanup_old_replays,
    cleanup_orphan_replay_blobs,
    export_replay_json_file,
    format_replay_id,
    get_replay,
    get_replay_admin_detail,
    hold_replay,
    list_replays,
    normalize_replay_id,
    release_replay_hold,
    replay_visible_to_user,
    replay_timeline,
    save_replay_snapshot,
    storage_summary,
    vacuum_db,
)
from gtn.infrastructure.security import (
    clear_rate_limit,
    is_muted,
    mute_remaining_seconds,
    mute_user,
    rate_limiter,
    recent_suspicious_events,
    record_illegal_operation,
    record_suspicious_event,
    validate_int,
    validate_str,
)

BASE_CARD_IDS = set(CARD_DEFS.keys())
BASE_CARD_DEFS = copy.deepcopy(CARD_DEFS)
VANILLA_MOD_FILENAME = 'Vanilla Cards.gtnmod'
RETIRED_OFFICIAL_MOD_FILENAMES = {
    'Troll Cards.gtnmod',
    'Thorn Cards.gtnmod',
    'Ocean Cards DLC.gtnmod',
    'Hel Cards DLC.gtnmod',
    'Arctic Cards DLC.gtnmod',
}
# 设计组 2026-09 批量数值重做：生化 / 管道 / 虚空三个模组暂时停用（不可勾选）。
# 2026-09-30 增补：极地同批停用。
# 2026-10-27 娱乐模式解禁所有模组：设计锁定清空（Bio/Sewers/Void/Arctic 恢复可用）。
DESIGN_LOCKED_MOD_FILENAMES = set()
DESIGN_LOCKED_MOD_REASON = ''
# 入口隐藏的模式（列表页移除，set_mode 拒绝；进行中的对局不受影响）。
HIDDEN_MATCH_MODES = {'casual_urf', 'casual_random_deck'}
DEFAULT_ENABLED_OFFICIAL_MOD_FILENAMES = {
    VANILLA_MOD_FILENAME,
}
BUILTIN_SETUP_CARD_IDS = set(GameEngine.BUILTIN_SETUP_CARD_IDS)
REQUIRED_CARD_TYPES = ('thorn', 'bloom', 'root', 'guard')
MOD_DRAW_CANDIDATE_LIMIT = 4   # 设计 2026-10-02：天梯抽选 4 个候选（原版恒开兜底 ban 空场景）
MOD_DRAW_TIMEOUT_SECONDS = 40
MOD_DRAW_BAN_LIMITS = {'1v1': 3, '2v2': 2}
# 2026-10-18：每人可保留 1 个模组（阻止其被任何人禁用）。
MOD_DRAW_PROTECT_LIMIT = 1

try:
    merged = merge_mod_cards_to_card_defs()
    apply_card_i18n_defaults(CARD_DEFS)
    print(f'[startup] mods loaded, merged {len(merged)} cards')
    # 反馈 #328：启动兜底——重抽 static/assets/mod-card-art 里丢失的包内
    # 资产（卡数据仍指向 URL 但文件缺失时，卡面退化成灰底问号）。
    from mod_loader import ensure_static_mod_assets
    restored_assets = ensure_static_mod_assets()
    if restored_assets:
        print(f'[startup] restored {restored_assets} missing mod card art assets')
except Exception as e:
    apply_card_i18n_defaults(CARD_DEFS)
    print(f'[startup] mod loading failed: {type(e).__name__}: {e}')
    import traceback
    traceback.print_exc()

_MODS_SIGNATURE = None
COMMUNITY_CARD_SOURCES = {}

_PUBLIC_DATA_CACHE_SECONDS = 300.0
_PUBLIC_DATA_CACHE_MAX_ENTRIES = 20
_PUBLIC_DATA_CACHE = OrderedDict()
_PUBLIC_DATA_CACHE_LOCK = threading.Lock()
_PUBLIC_DATA_CACHE_LOCK_TIMEOUT = 3.0


def _green_wait_acquire(primitive, timeout, poll_seconds=0.02):
    """Acquire a lock or semaphore without Eventlet cross-thread timers.

    Eventlet's patched ``threading`` primitives schedule timeout timers on the
    hub.  When a waiter can be owned by another OS thread (native tpool or a
    migrated greenlet), that timer can raise
    ``greenlet.error: Cannot switch to a different thread`` and leave the
    process in a poisoned state.  Polling non-blocking acquires lets every
    greenlet keep control while the actual owner releases from any thread.
    """
    timeout = max(0.0, float(timeout or 0.0))
    if eventlet is None:
        return bool(primitive.acquire(timeout=timeout))
    deadline = time.monotonic() + timeout
    while True:
        if primitive.acquire(blocking=False):
            return True
        if time.monotonic() >= deadline:
            return False
        eventlet.sleep(max(0.001, float(poll_seconds or 0.02)))


def public_feedback_max_attachments():
    return feedback_attachments.ATTACHMENT_MAX_PER_ISSUE


def _public_data_query_key():
    return tuple(
        (key, tuple(request.args.getlist(key)))
        for key in sorted(request.args.keys())
    )


def _public_data_disable_key(rows):
    return tuple(sorted(
        (
            str(row.get('content_type') or ''),
            str(row.get('content_id') or ''),
            str(row.get('scope_mode') or ''),
            str(row.get('expires_at') or ''),
            str(row.get('reason') or ''),
        )
        for row in (rows or [])
    ))


def _public_data_cache_get(namespace, key):
    full_key = (namespace, key)
    now = time.monotonic()
    if not _green_wait_acquire(
        _PUBLIC_DATA_CACHE_LOCK,
        _PUBLIC_DATA_CACHE_LOCK_TIMEOUT,
    ):
        admin_event('error', 'public data cache read lock timed out')
        return None
    try:
        entry = _PUBLIC_DATA_CACHE.get(full_key)
        if entry is None or now - float(entry.get('at') or 0) >= _PUBLIC_DATA_CACHE_SECONDS:
            if entry is not None:
                _PUBLIC_DATA_CACHE.pop(full_key, None)
            return None
        _PUBLIC_DATA_CACHE.move_to_end(full_key)
        cached = dict(entry)
    finally:
        _PUBLIC_DATA_CACHE_LOCK.release()
    etag = str(cached.get('etag') or '')
    if etag and request.if_none_match.contains(etag):
        response = app.response_class(status=304)
    else:
        response = app.response_class(cached.get('body') or b'{}', mimetype='application/json')
    if etag:
        response.set_etag(etag)
    # 公开数据（卡牌/开局事件…）都带 ETag：拉长 max-age 只是减少 304 往返，
    # 数据变了 ETag 会变、客户端立刻重下。反馈：进大厅时 /api/cards 2.18MB。
    response.headers['Cache-Control'] = 'private, max-age=300, stale-while-revalidate=600'
    response.headers['X-GTN-Data-Cache'] = 'hit'
    return response


def _public_data_cache_put(namespace, key, payload):
    body = app.json.dumps(payload, separators=(',', ':')).encode('utf-8')
    etag = hashlib.sha256(body).hexdigest()
    full_key = (namespace, key)
    acquired = _green_wait_acquire(
        _PUBLIC_DATA_CACHE_LOCK,
        _PUBLIC_DATA_CACHE_LOCK_TIMEOUT,
    )
    if acquired:
        try:
            _PUBLIC_DATA_CACHE[full_key] = {
                'at': time.monotonic(),
                'body': body,
                'etag': etag,
            }
            _PUBLIC_DATA_CACHE.move_to_end(full_key)
            while len(_PUBLIC_DATA_CACHE) > _PUBLIC_DATA_CACHE_MAX_ENTRIES:
                _PUBLIC_DATA_CACHE.popitem(last=False)
        finally:
            _PUBLIC_DATA_CACHE_LOCK.release()
    else:
        admin_event('error', 'public data cache write lock timed out; serving uncached response')
    if request.if_none_match.contains(etag):
        response = app.response_class(status=304)
    else:
        response = app.response_class(body, mimetype='application/json')
    response.set_etag(etag)
    response.headers['Cache-Control'] = 'private, max-age=300, stale-while-revalidate=600'
    response.headers['X-GTN-Data-Cache'] = 'miss'
    return response


def current_mods_signature():
    mods_dir = os.path.join(os.path.dirname(os.path.abspath(__file__)), 'mods')
    if not os.path.isdir(mods_dir):
        return ()
    items = []
    for filename in sorted(os.listdir(mods_dir)):
        if not filename.endswith(('.json', '.gtnmod')):
            continue
        path = os.path.join(mods_dir, filename)
        try:
            stat = os.stat(path)
            items.append((filename, stat.st_mtime_ns, stat.st_size))
        except OSError:
            items.append((filename, 0, 0))
    return tuple(items)


def reload_mod_card_defs(force=False):
    global _MODS_SIGNATURE
    signature = current_mods_signature()
    if not force and signature == _MODS_SIGNATURE:
        return []
    # File signatures and parsed-package caches are independent. Clear both so
    # replaced locale documents are visible without restarting the process.
    invalidate_mod_cache()
    CARD_DEFS.clear()
    CARD_DEFS.update(copy.deepcopy(BASE_CARD_DEFS))
    COMMUNITY_CARD_SOURCES.clear()
    merged = merge_mod_cards_to_card_defs()
    apply_card_i18n_defaults(CARD_DEFS)
    _MODS_SIGNATURE = signature
    return merged


_MODS_SIGNATURE = current_mods_signature()

app = Flask(__name__)
if os.environ.get('GTN_HTTP_TIMING') == '1':
    from gtn.transport.http_timing import install_http_timing

    install_http_timing(app, enabled=True)
_configured_secret_key = os.environ.get('SECRET_KEY', '')
if not _configured_secret_key:
    _configured_secret_key = secrets.token_urlsafe(48)
    print(
        '[startup] WARNING: SECRET_KEY is not configured; using an ephemeral key. '
        'Sessions will be invalidated on restart.',
        flush=True,
    )
app.config['SECRET_KEY'] = _configured_secret_key
app.config['SESSION_COOKIE_SAMESITE'] = 'Lax'
app.config['SESSION_COOKIE_HTTPONLY'] = True
app.config['SESSION_COOKIE_SECURE'] = str(
    os.environ.get('GTN_SESSION_COOKIE_SECURE', '1')
).strip().lower() not in {'0', 'false', 'no', 'off'}
_trusted_hosts_raw = str(os.environ.get('GTN_TRUSTED_HOSTS', '') or '').strip()
if _trusted_hosts_raw:
    app.config['TRUSTED_HOSTS'] = [
        host.strip() for host in _trusted_hosts_raw.split(',') if host.strip()
    ]
try:
    app.config['MAX_CONTENT_LENGTH'] = max(
        64 * 1024,
        min(int(os.environ.get('GTN_MAX_REQUEST_BYTES', str(1024 * 1024))), 8 * 1024 * 1024),
    )
except (TypeError, ValueError):
    app.config['MAX_CONTENT_LENGTH'] = 1024 * 1024
app.config['PERMANENT_SESSION_LIFETIME'] = timedelta(days=int(os.environ.get('GTN_SESSION_DAYS', '30')))
REMEMBER_COOKIE_NAME = 'gtn_remember'


def _request_csp_nonce():
    nonce = str(getattr(g, '_csp_nonce', '') or '')
    if not nonce:
        nonce = secrets.token_urlsafe(24)
        g._csp_nonce = nonce
    return nonce


@app.context_processor
def inject_csp_nonce():
    return {'csp_nonce': _request_csp_nonce()}


def _normalize_instance(value):
    normalized = str(value or 'release').strip().lower()
    return normalized if normalized in {'release', 'beta'} else 'release'


GTN_INSTANCE = _normalize_instance(os.environ.get('GTN_INSTANCE', 'release'))
GTN_RELEASE_PUBLIC_URL = os.environ.get('GTN_RELEASE_PUBLIC_URL', '').strip()
GTN_BETA_PUBLIC_URL = os.environ.get('GTN_BETA_PUBLIC_URL', '').strip()
_default_bind_host = '127.0.0.1'
GTN_BIND_HOST = os.environ.get('GTN_BIND_HOST', _default_bind_host).strip() or _default_bind_host
GTN_PORT = int(os.environ.get('PORT', os.environ.get('GTN_PORT', '5000')) or 5000)
GTN_INSTANCE_ID = os.environ.get('GTN_INSTANCE_ID', f'{GTN_INSTANCE}-{GTN_PORT}').strip() or f'{GTN_INSTANCE}-{GTN_PORT}'


def current_public_game_version():
    beijing = datetime.now(timezone(timedelta(hours=8))).date().isoformat()
    if GTN_INSTANCE != 'release':
        configured = os.environ.get('GTN_PUBLIC_VERSION', '').strip()
        if configured:
            return f'本地-{configured}'
        return f'本地-{beijing}'
    try:
        with get_db_connection() as conn:
            row = conn.execute(
                'SELECT last_version, last_git_sha '
                'FROM public_release_states WHERE id = 1'
            ).fetchone()
        last_version = str((row['last_version'] if row else '') or '')
        last_git_sha = str((row['last_git_sha'] if row else '') or '')
    except Exception:
        last_version = ''
        last_git_sha = ''
    current_git_sha = str(GTN_GIT_SHA or '').strip()
    if not last_version:
        return beijing
    if current_git_sha and (
        last_git_sha != current_git_sha
        or not last_version.startswith(beijing)
    ):
        match = re.fullmatch(
            re.escape(beijing) + r'-(\d+)',
            last_version,
        )
        next_suffix = int(match.group(1)) + 1 if match else 2
        return f'{beijing}-{next_suffix}'
    if not current_git_sha and not last_version.startswith(beijing):
        return beijing
    return last_version


GTN_VERSION = os.environ.get('GTN_VERSION', GAME_VERSION).strip() or GAME_VERSION
GTN_GIT_SHA = os.environ.get('GTN_GIT_SHA', '').strip()
GTN_STATIC_CACHE_BUST = 'ui-20260727-fated-draw-timeout-log-i18n-story-input-6-story-resources-same-name-cleanup-light-baptism-feedback-handling-sapphire-preflight-nuke-x-spectator-status-story-upgrade-preview-story-room-tabs-spectator-afk-story-p3-shortcut-slots-3-changelog-receipt-story-modal-motion-no-music-notice-settings-persistence-spectate-escape-heal-zero-log-computed-text-color-bio-diamond-swift2-custom-status-color-desert-cards-name-wrap-story-public-warning-long-card-name-story-presence-spectate-reentry-storage-cookie-sync-self-login-takeover-minimal-hand-wrap-urf-unique-draw-spectator-hand-readonly-card-source-probability-gallery-dynamic-draw-probability-story-run-deck-view-story-afk-check-story-online-count-shared-story-chat-story-formal-ui-afk-parity-story-fixed-footer-chat-layout-shared-lobby-chat-ui-mod-dlc-split-grid-balance-story-save-chat-parity-mentions-story-compendium-1-story-status-nan-1-story-card-term-rarity-flavor-1-story-live-intent-sync-1-story-intent-labels-round-1-story-single-choice-switch-1-response-equipment-target-1-magic-nazar-response-preview-1-sapphire-choice-atomic-1-story-load-recovery-1-20260807-story-main-font-1-story-card-type-colors-1-story-multi-enemy-portrait-1-story-setup-localize-center-1-story-card-selection-layout-1-story-bandage-once-1-story-rarity-order-1-story-player-hurt-mouth-1-story-equipment-preview-size-1-story-run-tools-combat-1-story-scroll-preserve-1-story-dynamic-traits-1-status-immunity-icon-spectate-leave-merged-mod-v110-1-story-rarity-frame-tint-2-gallery-entertainment-filter-1-story-surrender-1-gallery-mod-scroll-1-story-save-delete-1-story-creature-terms-1-story-codex-intent-icon-scale-1-story-cjk-bold-synthesis-1-story-run-curses-removed-1'
_GTN_STATIC_VERSION_BASE = os.environ.get('GTN_STATIC_VERSION', GTN_VERSION).strip() or GTN_VERSION
GTN_STATIC_VERSION = f'{_GTN_STATIC_VERSION_BASE}-{GTN_STATIC_CACHE_BUST}-formal-logic-mod-1-feedback-handling-search-1-story-card-font-parity-1-replay-export-bridge-13-changelog-version-guard-1-ai-local-test-5-ai-replay-1-formal-timers-1-title-shop-rich-titles-2-title-editor-1-ai-public-account-1-ai-spectate-room-1-phelren-avatar-2-ai-mark-button-removed-1-phelren-surrender-result-1-story-title-identity-1-descender-safe-text-1-fullscreen-setting-1-title-solid-color-1-phelren-reconnect-1-player-name-descender-2-battle-chat-gradient-1-story-coop-headless-2-story-coop-lobby-1-pvp-damage-prediction-parity-1-story-coop-combat-1-story-coop-progression-1-story-coop-stage1-garden-1-story-coop-opening-1-story-coop-content-1-story-coop-enemy-content-1-story-coop-relic-content-1-story-coop-card-effects-1-security-hardening-1-story-coop-shared-events-1-ai-public-entry-toggle-1-csp-nonce-1-story-seeded-background-2-story-character-details-1-story-coop-mage-1-dead-multihit-1-story-card-motion-1-story-persistent-hud-1-story-all-phase-saves-1-story-boss-node-portraits-1-story-map-columns-1-story-codex-links-1-story-map-room-icons-1-story-mage-card-art-1-story-card-browser-nav-1-pvp-gallery-card-browser-nav-1-community-ops-1-community-announcement-icon-1-proxy-origin-1-story-contract-reset-1-ranked-modes-1-story-coop-full-journey-1-replay-scope-tabs-1-story-status-rich-9'
GTN_STATIC_VERSION += '-account-integrity-1-pvp-economy-1-story-terminal-stage-copy-1-story-coop-biome-label-1'
GTN_STATIC_VERSION += '-story-workbook-v9-ui-1'
GTN_STATIC_VERSION += '-story-enchantment-books-1'
GTN_STATIC_VERSION += '-story-shared-card-flight-1'
GTN_STATIC_VERSION += '-story-combat-seeded-backdrop-1'
GTN_STATIC_VERSION += '-card-legacy-compat-1'
GTN_STATIC_VERSION += '-fusion-original-cost-1'
GTN_STATIC_VERSION += '-story-enchantment-reward-scope-1'
GTN_STATIC_VERSION += '-afdian-shop-entry-2'
GTN_STATIC_VERSION += '-community-announcement-icon-2'
GTN_STATIC_VERSION += '-community-announcement-unread-1-community-ops-no-changelog-1'
GTN_STATIC_VERSION += '-community-poll-unread-1'
GTN_STATIC_VERSION += '-community-ops-refresh-button-1'
GTN_STATIC_VERSION += '-community-poll-voter-toggle-1'
GTN_STATIC_VERSION += '-community-server-reads-1'
GTN_STATIC_VERSION += '-story-prediction-fit-isolation-1'
GTN_STATIC_VERSION += '-story-card-i18n-tokens-1'
GTN_STATIC_VERSION += '-story-manual-map-choice-1'
GTN_STATIC_VERSION += '-story-hud-card-play-unlock-1'
GTN_STATIC_VERSION += '-story-external-save-surrender-1'
GTN_STATIC_VERSION += '-story-card-effect-fit-floor-1'
GTN_STATIC_VERSION += '-ranked-entertainment-auto-disable-1'
GTN_STATIC_VERSION += '-story-card-effect-fit-cache-1'
GTN_STATIC_VERSION += '-story-explicit-icon-markers-1-story-tag-codex-1-story-usain-name-fit-1-story-static-status-1-community-announcement-home-1'
GTN_STATIC_VERSION += '-public-feedback-center-1'
GTN_STATIC_VERSION += '-public-feedback-center-2-standalone'
GTN_STATIC_VERSION += '-public-feedback-mojira-css-1'
GTN_STATIC_VERSION += '-public-feedback-split-mojira-1'
GTN_STATIC_VERSION += '-public-feedback-skin-zh-1'
GTN_STATIC_VERSION += '-public-feedback-kind-tabs-1'
GTN_STATIC_VERSION += '-public-feedback-internal-kind-1'
GTN_STATIC_VERSION += '-story-reputation-badges-1'
GTN_STATIC_VERSION += '-feedback-center-route-full-info-1'
GTN_STATIC_VERSION += '-feedback-admin-wording-1'
GTN_STATIC_VERSION += '-feedback-center-appeal-tab-1'
GTN_STATIC_VERSION += '-gb-fixes-log-accum-1'
GTN_STATIC_VERSION += '-community-chain-1-story-trait-chip-size-1-story-bush-cycle-1'
GTN_STATIC_VERSION += '-feedback-account-popover-avatar-look-1'
GTN_STATIC_VERSION += '-feedback-titles-avatar-size-1'
GTN_STATIC_VERSION += '-feedback-list-status-1'
GTN_STATIC_VERSION += '-feedback-status-key-colors-1'
GTN_STATIC_VERSION += '-feedback-messages-page-read-avatar-invert-1'
GTN_STATIC_VERSION += '-feedback-font-idle-1'
GTN_STATIC_VERSION += '-leaderboard-hide-titles-1'
GTN_STATIC_VERSION += '-feedback-fixes-phelren-rigid-termite-1'
GTN_STATIC_VERSION += '-story-term-center-1'
GTN_STATIC_VERSION += '-story-status-colors-1'
GTN_STATIC_VERSION += '-magic-sewage-response-equipment-list-1'
GTN_STATIC_VERSION += '-story-multilingual-ui-content-1'
GTN_STATIC_VERSION += '-story-modifier-tags-status-codex-1'
GTN_STATIC_VERSION += '-story-term-inline-refs-1'
GTN_STATIC_VERSION += '-story-talent-event-option-terms-1'
GTN_STATIC_VERSION += '-story-card-machine-offer-cards-1'
GTN_STATIC_VERSION += '-solo-response-perspective-reset-1'
GTN_STATIC_VERSION += '-storage-session-before-persistent-1'
GTN_STATIC_VERSION += '-new-player-entertainment-default-fix-1'
GTN_STATIC_VERSION += '-casual-mod-draw-1'
GTN_STATIC_VERSION += '-v2-ui-select-default-1'
GTN_STATIC_VERSION += '-minigame-2048-sync-cache-fix-1'
GTN_STATIC_VERSION += '-minigame-2048-boot-reconcile-1'
GTN_STATIC_VERSION += '-minigame-2048-leaderboard-cache-1'
GTN_STATIC_VERSION += '-leisure-ticket-1-chat-links-1-tdz-fix-1-ai-demo-3-v2'
GTN_STATIC_VERSION += '-sts2-card-motion-5-pile-stack-1'
GTN_STATIC_VERSION += '-card-skin-render-6'
GTN_STATIC_VERSION += '-card-skin-shop-busyfix-1'
GTN_STATIC_VERSION += '-gallery-blood-shield-1'
GTN_STATIC_VERSION += '-player-attr-1'
GTN_STATIC_VERSION += '-player-attr-2'
GTN_STATIC_VERSION += '-card-skin-art-2'
GTN_STATIC_VERSION += '-triangle-retired-1'
GTN_STATIC_VERSION += '-nitro-drawfix-1'
GTN_STATIC_VERSION += '-antennae-uifix-1'
GTN_STATIC_VERSION += '-skin-card-ratio-1'
GTN_STATIC_VERSION += '-server-play-prediction-1'
GTN_STATIC_VERSION += '-skin-text-contrast-15-inkmap-linesplit-1-gallery-prob-1-preview-modal-mobile-1-preview-side-toggle-1-skin-darkband-1-skin-pale-2-skin-pale-3-skin-parity-4-targetpick-controls-1-handling-rebuild-1-poker-moddraw-1-r28782-fix-1-feedback-batch2-1-fc-scroll-1-moddraw-swap-1-sawblade-bleed-1-chip-modifiers-1-zone-restore-1-bandage-lighten-1-feedback-batch3-1-ach-fix-1-mg2048-sync--ratelimit-1'
GTN_STATIC_VERSION += '-skin-preview-modal-1'
GTN_STATIC_VERSION += '-card-tag-dedup-1'
GTN_STATIC_VERSION += '-rank-system-4'
GTN_STATIC_VERSION += '-home-ui-touhou-23'
GTN_STATIC_VERSION += '-cards-desc-1'
GTN_STATIC_VERSION += '-yggdrasil-desc-1'
GTN_STATIC_VERSION += '-feedback-batch4-1'
GTN_STATIC_VERSION += '-guest-chat-phelren-rate-1'
GTN_STATIC_VERSION += '-hfc-dedup-3'
# 2026-10-04 修复：上面历史累积的版本后缀把静态资源 URL 的 ?v= 撑到近 6KB，
# 过长的请求行在部分浏览器/中间网络（新接入的 Cloudflare、杀软 HTTPS 扫描、
# 某些代理）下会被丢弃，表现为页面加载不出 CSS。这里统一收敛为短版本；
# 今后需要让客户端换缓存时，只改 static_version.txt（免重启热加载），
# 不要再往上面追加 tag。
GTN_STATIC_CACHE_BUST = 'static-20261004-urlshorten'
GTN_STATIC_VERSION = f'{_GTN_STATIC_VERSION_BASE}-{GTN_STATIC_CACHE_BUST}'
# —— 纯静态部署免重启机制 ——
# 上面这串是“启动时基线”。日常静态改动把增量后缀写进 static_version.txt
# （随 git 部署），下面这个 before_request 钩子检测到文件变化后直接改写
# GTN_STATIC_VERSION 模块全局——所有模板引用点读的都是这个全局，因此
# 改静态文件 + 版本文件即可让客户端换缓存，不需要重启服务（在线有人也不受影响）。
_GTN_STATIC_VERSION_BOOT = GTN_STATIC_VERSION
_GTN_STATIC_VERSION_FILE = os.environ.get(
    'GTN_STATIC_VERSION_FILE',
    os.path.join(os.path.dirname(os.path.abspath(__file__)), 'static_version.txt'),
)
_gtn_static_version_file_state = {'live': '', 'mtime': None}


def _refresh_static_version_from_file():
    global GTN_STATIC_VERSION
    try:
        mtime = os.path.getmtime(_GTN_STATIC_VERSION_FILE)
    except OSError:
        return
    if _gtn_static_version_file_state['mtime'] == mtime:
        return
    try:
        with open(_GTN_STATIC_VERSION_FILE, encoding='utf-8') as handle:
            live = handle.read().strip()
    except (OSError, UnicodeDecodeError):
        return
    _gtn_static_version_file_state['mtime'] = mtime
    if not live or live == _gtn_static_version_file_state['live']:
        return
    full_version = _GTN_STATIC_VERSION_BOOT + live
    # 缓存标识只需唯一，不公开历史功能名、修复编号或内部实现标记。
    public_version = hashlib.sha256(full_version.encode('utf-8')).hexdigest()[:20]
    GTN_STATIC_VERSION = f'{_GTN_STATIC_VERSION_BOOT}-b{public_version}'
    _gtn_static_version_file_state['live'] = live
    try:
        app.logger.info('static version refreshed: %s', GTN_STATIC_VERSION)
    except Exception:
        pass


@app.before_request
def _touch_static_version_file():
    _refresh_static_version_from_file()


STORY_DEV_TOOLS_ENABLED = os.environ.get('GTN_STORY_DEV_TOOLS', '1').strip().lower() not in ('0', 'false', 'off', 'no')
STORY_COOP_ENABLED = os.environ.get('GTN_STORY_COOP_ENABLED', '1').strip().lower() not in ('0', 'false', 'off', 'no')
GTN_AI_1V1_TEST_ENABLED = os.environ.get('GTN_AI_1V1_TEST_ENABLED', '1').strip().lower() in ('1', 'true', 'yes', 'on')
GTN_AI_PUBLIC_ENTRY_ENABLED = os.environ.get('GTN_AI_PUBLIC_ENTRY_ENABLED', '0').strip().lower() in ('1', 'true', 'yes', 'on')
AI_TEMPORARILY_DISABLED_CODE = 'AI_TEMPORARILY_DISABLED'
AI_TEMPORARILY_DISABLED_MESSAGE = 'Phelren 正在进行平衡性调整，暂时不可进入'
GTN_DRAIN_FILE = os.environ.get('GTN_DRAIN_FILE', os.path.join('/tmp', f'gtn-{GTN_INSTANCE_ID}.drain')).strip()
GTN_DRAINING_ENV = os.environ.get('GTN_DRAINING', '').strip().lower()
_DRAIN_OVERRIDE = None
CHANGELOG_PATH = os.environ.get('GTN_CHANGELOG_PATH', os.path.join(os.path.dirname(__file__), 'CHANGELOG.txt')).strip()


def is_beta_instance():
    return GTN_INSTANCE == 'beta'


def is_release_instance():
    return GTN_INSTANCE == 'release'


_CHANGELOG_DATE_RE = re.compile(r'^\s*(\d{4}-\d{2}-\d{2})\s*$')


def read_changelog_items(limit=20):
    try:
        limit = max(1, min(int(limit or 20), 50))
    except (TypeError, ValueError):
        limit = 20
    try:
        with open(CHANGELOG_PATH, 'r', encoding='utf-8') as fh:
            lines = fh.read().splitlines()
    except FileNotFoundError:
        return []
    except OSError as exc:
        admin_event('error', f'changelog_read_failed path={CHANGELOG_PATH} error={exc}')
        return []

    items = []
    current = None
    body = []
    for line in lines:
        match = _CHANGELOG_DATE_RE.match(line)
        if match:
            if current:
                content = '\n'.join(body).strip()
                if content:
                    items.append({'date': current, 'content': content})
            current = match.group(1)
            body = []
            continue
        if current:
            body.append(line.rstrip())
    if current:
        content = '\n'.join(body).strip()
        if content:
            items.append({'date': current, 'content': content})

    items.sort(key=lambda item: item.get('date', ''), reverse=True)
    return items[:limit]


def changelog_version():
    try:
        with open(CHANGELOG_PATH, 'rb') as fh:
            return hashlib.sha256(fh.read()).hexdigest()[:20]
    except (OSError, ValueError):
        return ''


def is_instance_draining():
    if _DRAIN_OVERRIDE is not None:
        return bool(_DRAIN_OVERRIDE)
    if GTN_DRAINING_ENV in {'1', 'true', 'yes', 'on', 'drain', 'draining'}:
        return True
    if GTN_DRAIN_FILE:
        try:
            return os.path.exists(GTN_DRAIN_FILE)
        except OSError:
            return False
    return False


def set_instance_draining(value: bool):
    global _DRAIN_OVERRIDE
    _DRAIN_OVERRIDE = bool(value)
    if GTN_DRAIN_FILE:
        try:
            if value:
                with open(GTN_DRAIN_FILE, 'w', encoding='utf-8') as fh:
                    fh.write(f'{iso_now()} {GTN_INSTANCE_ID}\n')
            elif os.path.exists(GTN_DRAIN_FILE):
                os.remove(GTN_DRAIN_FILE)
        except OSError as exc:
            admin_event('warning', f'failed to update drain file {GTN_DRAIN_FILE}: {exc}')


def drain_reject_payload():
    return {
        'reason': '服务器正在静默更新，旧实例不再接收新对局。请刷新进入新版。',
        'draining': True,
        'instance_id': GTN_INSTANCE_ID,
        'instance_port': GTN_PORT,
        'version': GTN_VERSION,
    }


def instance_payload():
    return {
        'instance': GTN_INSTANCE,
        'instance_id': GTN_INSTANCE_ID,
        'instance_port': GTN_PORT,
        'version': GTN_VERSION,
        'static_version': GTN_STATIC_VERSION,
        'draining': is_instance_draining(),
    }


_socket_allowed_origins_raw = str(os.environ.get('GTN_SOCKET_ALLOWED_ORIGINS', '') or '').strip()
SOCKET_ALLOWED_ORIGINS = (
    [origin.strip() for origin in _socket_allowed_origins_raw.split(',') if origin.strip()]
    if _socket_allowed_origins_raw
    else None
)


socketio = SocketIO(
    app,
    # None keeps Flask-SocketIO's same-origin protection. Additional explicit
    # HTTPS origins may be supplied as a comma-separated environment value.
    cors_allowed_origins=SOCKET_ALLOWED_ORIGINS,
    async_mode='eventlet' if eventlet is not None else 'threading',
    ping_interval=int(os.environ.get('GTN_SOCKET_PING_INTERVAL', '25')),
    ping_timeout=int(os.environ.get('GTN_SOCKET_PING_TIMEOUT', '60')),
)

class TrackedLock:
    """Small wrapper around Lock that exposes non-blocking diagnostics."""

    def __init__(self, name):
        self.name = name
        self._lock = threading.Lock()
        self._meta_lock = threading.Lock()
        self._owner = None
        self._depth = 0
        self._acquired_at = None
        self._stack = None

    def acquire(self, *args, **kwargs):
        owner = threading.get_ident()
        with self._meta_lock:
            if self._owner == owner and self._acquired_at is not None:
                self._depth += 1
                return True
        acquired = self._lock.acquire(*args, **kwargs)
        if acquired:
            try:
                stack = traceback.format_stack(limit=10)
            except Exception:
                stack = []
            with self._meta_lock:
                self._owner = owner
                self._depth = 1
                self._acquired_at = time.time()
                self._stack = stack
        return acquired

    def release(self):
        owner = threading.get_ident()
        with self._meta_lock:
            if self._owner == owner and self._depth > 1:
                self._depth -= 1
                return
            if self._owner is not None and self._owner != owner:
                raise RuntimeError(f'{self.name} lock released by non-owner')
            self._owner = None
            self._depth = 0
            self._acquired_at = None
            self._stack = None
        return self._lock.release()

    def __enter__(self):
        self.acquire()
        return self

    def __exit__(self, exc_type, exc, tb):
        self.release()
        return False

    def snapshot(self):
        with self._meta_lock:
            acquired_at = self._acquired_at
            stack = list(self._stack or [])
            return {
                'name': self.name,
                'busy': acquired_at is not None,
                'owner': self._owner,
                'depth': self._depth,
                'held_seconds': round(max(0, time.time() - acquired_at), 3) if acquired_at else 0,
                'stack': stack[-8:],
            }


DB_AVAILABLE = True
DB_INIT_ERROR = ''
try:
    init_db(
        STORY_CONTENT_VERSION,
        COOP_STORY_CONTENT_VERSION,
        STORY_RULES_VERSION,
    )
except Exception as exc:
    DB_AVAILABLE = False
    DB_INIT_ERROR = str(exc)
    print(f'[startup] database init failed: {type(exc).__name__}: {exc}')

if DB_AVAILABLE:
    try:
        _sponsor_title_sync = afdian_service.sync_all_sponsor_titles()
        if _sponsor_title_sync.get('granted_titles'):
            print(f'[startup] sponsor titles backfilled: {_sponsor_title_sync}', flush=True)
    except Exception as exc:
        print(f'[startup] sponsor title sync failed: {type(exc).__name__}: {exc}', flush=True)
    try:
        # 保持一条空闲连接，避免每次命中后关闭连接时触发 WAL checkpoint
        # （实测写操作单次能省 6-10ms，全局写路径受益）。
        hold_wal_open()
    except Exception as exc:
        print(f'[startup] WAL keeper connection failed: {type(exc).__name__}: {exc}')
    try:
        _release_result = public_feedback.finalize_public_release_fixes(
            current_public_game_version(),
            git_sha=GTN_GIT_SHA,
        )
        if _release_result.get('changed'):
            print(
                f'[startup] public feedback auto-fixed {_release_result.get("changed")} '
                f'issues in version {_release_result.get("version")}',
                flush=True,
            )
    except Exception as exc:
        print(f'[startup] public feedback release finalize failed: {exc}', flush=True)

_lock = TrackedLock('global_state')
_replay_cleanup_lock = threading.Lock()
_replay_cleanup_started = False
_lobby_idle_cleanup_started = False
_friend_request_cleanup_started = False
_dm_cleanup_started = False
_event_loop_watchdog_started = False
_pending_interaction_watchdog_started = False
_room_timer_worker_started = False
_next_room_id = 0


def _b36_bump_next_room_id(step):
    '''批36 迁移辅助：在 app 模块全局上执行 _next_room_id += step，返回新值。'''
    global _next_room_id
    _next_room_id += step
    return _next_room_id


def _b37_set_pending_interaction_watchdog_started(value):
    '''批37 迁移辅助：在 app 模块全局上写入 _pending_interaction_watchdog_started。'''
    global _pending_interaction_watchdog_started
    _pending_interaction_watchdog_started = value


def _b37_set_room_timer_worker_started(value):
    '''批37 迁移辅助：在 app 模块全局上写入 _room_timer_worker_started。'''
    global _room_timer_worker_started
    _room_timer_worker_started = value


PENDING_AFK_CHECKS: dict = {}
SERVER_STARTED_AT = time.time()
RECONNECT_TIMEOUT_SEQUENCE = tuple(
    max(0, int(value.strip()))
    for value in os.environ.get('RECONNECT_TIMEOUT_SEQUENCE', '120,60,30,20,10,5').split(',')
    if value.strip()
) or (120, 60, 30, 20, 10, 5)
RECONNECT_TIMEOUT_SECONDS = int(RECONNECT_TIMEOUT_SEQUENCE[0])
BOTH_DISCONNECTED_CLEANUP_SECONDS = int(os.environ.get('BOTH_DISCONNECTED_CLEANUP_SECONDS', '60'))
GAME_OVER_CLEANUP_SECONDS = int(os.environ.get('GAME_OVER_CLEANUP_SECONDS', '300'))
LOBBY_IDLE_TIMEOUT_SECONDS = int(os.environ.get('LOBBY_IDLE_TIMEOUT_SECONDS', '600'))
LOBBY_IDLE_CHECK_SECONDS = int(os.environ.get('LOBBY_IDLE_CHECK_SECONDS', '60'))
AFK_CHECK_TIMEOUT_SECONDS = int(os.environ.get('AFK_CHECK_TIMEOUT_SECONDS', '60'))
AFK_CHECK_HOLD_MIN_MS = int(os.environ.get('AFK_CHECK_HOLD_MIN_MS', '750'))
AFK_CHECK_HOLD_MAX_MS = int(os.environ.get('AFK_CHECK_HOLD_MAX_MS', '2200'))
AFK_AUTO_MIN_SECONDS = int(os.environ.get('AFK_AUTO_MIN_SECONDS', '300'))
AFK_AUTO_MAX_SECONDS = int(os.environ.get('AFK_AUTO_MAX_SECONDS', '600'))
AFK_AUTO_STATUSES = frozenset({'lobby', 'spectating'})
AFK_ACTIVITY_IGNORED_EVENTS = frozenset({
    'afk_check_response',
    'request_game_state',
    'request_pregame_state',
    'set_mode',
})
def _configured_credential_hash(name, *, fallback_name=None):
    configured = str(os.environ.get(name, '') or '').strip()
    if configured:
        return configured
    if fallback_name:
        fallback = str(os.environ.get(fallback_name, '') or '').strip()
        if fallback:
            print(
                f'[startup] INFO: {name} is not configured; using {fallback_name}.',
                flush=True,
            )
            return fallback
    print(
        f'[startup] WARNING: {name} is not configured; this login surface is disabled '
        'until the environment variable is set.',
        flush=True,
    )
    return generate_password_hash(secrets.token_urlsafe(48))


ADMIN_PASSWORD_HASH = _configured_credential_hash('ADMIN_PASSWORD_HASH')
ADMIN_CONSOLE_PASSWORD_HASH = _configured_credential_hash(
    'ADMIN_CONSOLE_PASSWORD_HASH',
    fallback_name='ADMIN_PASSWORD_HASH',
)
ADMIN_IDLE_TIMEOUT_SECONDS = max(300, int(os.environ.get('ADMIN_IDLE_TIMEOUT_SECONDS', '1800')))
ADMIN_MAX_SESSION_SECONDS = max(
    ADMIN_IDLE_TIMEOUT_SECONDS,
    int(os.environ.get('ADMIN_MAX_SESSION_SECONDS', '28800')),
)
ADMIN_CONSOLE_IDLE_TIMEOUT_SECONDS = max(300, int(os.environ.get('ADMIN_CONSOLE_IDLE_TIMEOUT_SECONDS', '1800')))
ADMIN_CONSOLE_MAX_SESSION_SECONDS = max(
    ADMIN_CONSOLE_IDLE_TIMEOUT_SECONDS,
    int(os.environ.get('ADMIN_CONSOLE_MAX_SESSION_SECONDS', '28800')),
)
_ADMIN_CONSOLE_COMMAND_LOCKS = {}
_ADMIN_CONSOLE_COMMAND_LOCKS_GUARD = threading.Lock()
_ADMIN_CONSOLE_JOBS: OrderedDict[str, AdminJob] = OrderedDict()
_ADMIN_CONSOLE_JOBS_GUARD = threading.Lock()
ADMIN_CONSOLE_JOB_RETENTION_SECONDS = max(
    300,
    int(os.environ.get('ADMIN_CONSOLE_JOB_RETENTION_SECONDS', '3600')),
)
BETA_ACCESS_KEY_HASH = _configured_credential_hash('BETA_ACCESS_KEY_HASH')
CARD_EXPORTER_PASSWORD_HASH = _configured_credential_hash(
    'CARD_EXPORTER_PASSWORD_HASH',
    fallback_name='BETA_ACCESS_KEY_HASH',
)
ADMIN_PLAYER_DISPLAY_NAME = 'Stickerbug'
ADMIN_NICKNAME_RESERVED_REASON = 'Admin nickname reserved'
SPECIAL_ACCOUNT_PROFILES = [
    {
        'key': 'admin',
        'display_name': ADMIN_PLAYER_DISPLAY_NAME,
        'special_role': 'admin',
        'special_role_color': 'admin',
        'special_role_sort': 0,
        'is_admin_player': True,
    },
    {
        'key': 'chief_designer_netherdog',
        'display_name': 'NetherDog',
        'special_role': 'chief_designer',
        'special_role_color': 'bloom',
        'special_role_sort': 1,
        'is_admin_player': False,
    },
    {
        'key': 'chief_designer_eric',
        'display_name': 'Eric',
        'special_role': 'chief_designer',
        'special_role_color': 'bloom',
        'special_role_sort': 1,
        'is_admin_player': False,
    },
    {
        'key': 'right_angle_person_winniepooh',
        'display_name': 'WinniePooh',
        'special_role': 'right_angle_person',
        'special_role_color': 'guard',
        'special_role_sort': 2,
        'is_admin_player': False,
    },
]
SPECIAL_PLAYER_PROFILES = SPECIAL_ACCOUNT_PROFILES
BUILTIN_SPECIAL_ACCOUNT_NAMES = {profile['display_name'].lower() for profile in SPECIAL_ACCOUNT_PROFILES}
ADMIN_EVENTS = deque(maxlen=300)
MATCH_HISTORY = deque(maxlen=120)
LOBBY_CHAT_CACHE = {
    'release': deque(maxlen=500),
    'beta': deque(maxlen=500),
}
ADMIN_GAME_CHAT_CACHE = deque(maxlen=500)
SOCIAL_DM_THREADS_CACHE = {}
AUTH_SKIN_SAVE_LAST_AT = {}
LOBBY_CHAT_RATE = {}
LOBBY_CHAT_SEQUENCE = {
    'release': 0,
    'beta': 0,
}
ADMIN_GAME_CHAT_SEQUENCE = 0
CHAT_RATE_WINDOW_SECONDS = 60
CHAT_RATE_LIMIT = 10
CHAT_DISPLAY_WIDTH_LIMIT = 200
CHAT_IDLE_SEPARATOR_SECONDS = 300
MENTION_RATE_LIMIT = 5
CHAT_EXEMPT_NAMES = set()


def _env_float(name, default):
    try:
        return float(os.environ.get(name, default))
    except (TypeError, ValueError):
        return float(default)


def _env_int(name, default):
    try:
        return int(os.environ.get(name, default))
    except (TypeError, ValueError):
        return int(default)


def _env_bool(name, default=True):
    value = os.environ.get(name)
    if value is None:
        return bool(default)
    return str(value).strip().lower() not in {'0', 'false', 'no', 'off'}


HTTP_RATE_WINDOW_SECONDS = max(1, _env_int('GTN_HTTP_RATE_WINDOW_SECONDS', 60))
HTTP_SERVER_LIMIT = max(100, _env_int('GTN_HTTP_SERVER_LIMIT', 6000))
HTTP_GLOBAL_IP_LIMIT = max(10, _env_int('GTN_HTTP_GLOBAL_IP_LIMIT', 300))
HTTP_GLOBAL_USER_LIMIT = max(10, _env_int('GTN_HTTP_GLOBAL_USER_LIMIT', 360))
HTTP_DB_SERVER_LIMIT = max(50, _env_int('GTN_HTTP_DB_SERVER_LIMIT', 1800))
HTTP_DB_IP_LIMIT = max(10, _env_int('GTN_HTTP_DB_IP_LIMIT', 180))
HTTP_DB_USER_LIMIT = max(10, _env_int('GTN_HTTP_DB_USER_LIMIT', 180))
HTTP_UNREAD_SERVER_LIMIT = max(10, _env_int('GTN_HTTP_UNREAD_SERVER_LIMIT', 600))
HTTP_UNREAD_IP_LIMIT = max(2, _env_int('GTN_HTTP_UNREAD_IP_LIMIT', 30))
HTTP_UNREAD_USER_LIMIT = max(2, _env_int('GTN_HTTP_UNREAD_USER_LIMIT', 20))
GTN_TRUSTED_PROXY_HOPS = max(0, min(_env_int('GTN_TRUSTED_PROXY_HOPS', 1), 8))
GTN_TRUSTED_PROXY_CIDRS = tuple(
    token.strip()
    for token in os.environ.get('GTN_TRUSTED_PROXY_CIDRS', '127.0.0.0/8,::1/128').split(',')
    if token.strip()
)


def _trusted_proxy_networks(cidrs):
    networks = []
    for token in cidrs:
        try:
            networks.append(ipaddress.ip_network(str(token), strict=False))
        except ValueError:
            print(f'[startup] WARNING: ignoring invalid trusted proxy CIDR: {token!r}', flush=True)
    return tuple(networks)


_TRUSTED_PROXY_NETWORKS = _trusted_proxy_networks(GTN_TRUSTED_PROXY_CIDRS)

_IP_BAN_CACHE = OrderedDict()
_IP_BAN_CACHE_LOCK = threading.Lock()
_IP_BAN_CACHE_SECONDS = max(0.25, _env_float('GTN_IP_BAN_CACHE_SECONDS', 2.0))
_IP_BAN_CACHE_MAX_ENTRIES = max(128, _env_int('GTN_IP_BAN_CACHE_MAX_ENTRIES', 4096))
_SOCIAL_UNREAD_CACHE = OrderedDict()
_SOCIAL_UNREAD_CACHE_LOCK = threading.Lock()
_SOCIAL_UNREAD_CACHE_SECONDS = max(0.25, _env_float('GTN_SOCIAL_UNREAD_CACHE_SECONDS', 3.0))
_SOCIAL_UNREAD_CACHE_MAX_ENTRIES = max(128, _env_int('GTN_SOCIAL_UNREAD_CACHE_MAX_ENTRIES', 4096))


def db_maintenance_enabled():
    return _env_bool('GTN_DB_MAINTENANCE_ENABLED', True)


_RESOURCE_BREAKDOWN_CACHE = {'ts': 0.0, 'data': None}
_RESOURCE_BREAKDOWN_CACHE_SECONDS = _env_float('GTN_RESOURCE_BREAKDOWN_CACHE_SECONDS', 120)
_RESOURCE_BREAKDOWN_MAX_FILES = _env_int('GTN_RESOURCE_BREAKDOWN_MAX_FILES', 8000)
_RUNTIME_METRICS_CACHE = {'ts': 0.0, 'data': None}
_RUNTIME_METRICS_LOCK = threading.Lock()
_RUNTIME_METRICS_CACHE_SECONDS = _env_float('GTN_RUNTIME_METRICS_CACHE_SECONDS', 2)
_ADMIN_STATUS_CACHE = {'ts': 0.0, 'data': None}
_ADMIN_STATUS_LOCK = threading.Lock()
_ADMIN_STATUS_CACHE_SECONDS = _env_float('GTN_ADMIN_STATUS_CACHE_SECONDS', 5)
_LEADERBOARD_CACHE_SECONDS = 300
_LEADERBOARD_CACHE = {}
_LEADERBOARD_SELF_RANK_CACHE = {}
_LEADERBOARD_CACHE_LOCK = threading.Lock()
# 段位差规则的例外白名单：总榜前 N 名之间互相对战不受「升段局/0分局」限制。
# 匹配路径上会频繁判断，所以缓存一小会儿，不每次查库。
RANK_GUARDIAN_LIMIT = _env_int('GTN_RANK_GUARDIAN_LIMIT', 10)
_RANK_GUARDIAN_CACHE_SECONDS = _env_float('GTN_RANK_GUARDIAN_CACHE_SECONDS', 60)
_RANK_GUARDIAN_CACHE = {'ts': 0.0, 'ids': frozenset()}
_RANK_GUARDIAN_CACHE_LOCK = threading.Lock()


def clear_leaderboard_cache():
    try:
        with _LEADERBOARD_CACHE_LOCK:
            _LEADERBOARD_CACHE.clear()
            _LEADERBOARD_SELF_RANK_CACHE.clear()
        with _RANK_GUARDIAN_CACHE_LOCK:
            _RANK_GUARDIAN_CACHE['ts'] = 0.0
            _RANK_GUARDIAN_CACHE['ids'] = frozenset()
    except Exception as exc:
        print(f"[leaderboard] clear cache failed: {exc}", flush=True)
_ADMIN_API_SLOW_MS = _env_float('GTN_ADMIN_API_SLOW_MS', 1000)
_SOCKET_ACTION_SLOW_MS = _env_float('GTN_SOCKET_ACTION_SLOW_MS', 500)
_ROOM_ACTION_LOCK_WAIT_SECONDS = _env_float('GTN_ROOM_ACTION_LOCK_WAIT_SECONDS', 0.25)
RANKING_MIN_DURATION_SECONDS = _env_float('GTN_RANKING_MIN_DURATION_SECONDS', 20)
RANKING_MIN_ACTIONS_PER_SIDE = _env_int('GTN_RANKING_MIN_ACTIONS_PER_SIDE', 1)
ACTION_TURN_SECONDS = _env_float('GTN_ACTION_TURN_SECONDS', 60)
ACTION_TURN_CARD_BONUS_SECONDS = _env_float('GTN_ACTION_TURN_CARD_BONUS_SECONDS', 5)
# 响应窗口的服务端时限：客户端「不反制」倒计时是 5 秒（买不起牌时 2 秒），
# 但客户端挂起/掉线时那次倒计时不会跑，所以服务端必须自己兜底，
# 否则出牌方会一直停在「等待响应」，直到 120 秒的挂起看门狗。
RESPONSE_WINDOW_SECONDS = _env_float('GTN_RESPONSE_WINDOW_SECONDS', 12)
DRAFT_INITIAL_TIMEOUT_SECONDS = _env_float('GTN_DRAFT_INITIAL_TIMEOUT_SECONDS', 90)
DRAFT_PICK_BONUS_SECONDS = _env_float('GTN_DRAFT_PICK_BONUS_SECONDS', 10)
DRAFT_TIMEOUT_SECONDS = _env_float('GTN_DRAFT_TIMEOUT_SECONDS', 240)
EVENT_SELECT_TIMEOUT_SECONDS = _env_float('GTN_EVENT_SELECT_TIMEOUT_SECONDS', 40)
EVENT_REVEAL_TIMEOUT_SECONDS = _env_float('GTN_EVENT_REVEAL_TIMEOUT_SECONDS', 40)
EVENT_SUB_CHOICE_TIMEOUT_SECONDS = _env_float('GTN_EVENT_SUB_CHOICE_TIMEOUT_SECONDS', 60)
FLORAL_ARRANGEMENT_TIMEOUT_BONUS_SECONDS = 30
ROOM_TIMER_TICK_SECONDS = _env_float('GTN_ROOM_TIMER_TICK_SECONDS', 1)
# pregame（选牌/配装等）阶段断线的兜底：部分断线超过 FORCE 秒即由系统代替其完成；
# 全员离线超过 CLOSE 秒直接关房。此前断线会无限期暂停 pregame 倒计时 → 幽灵房。
PREGAME_DISCONNECT_FORCE_SECONDS = _env_float('GTN_PREGAME_DISCONNECT_FORCE_SECONDS', 90)
PREGAME_DISCONNECT_CLOSE_SECONDS = _env_float('GTN_PREGAME_DISCONNECT_CLOSE_SECONDS', 300)
PREGAME_STATE_RESEND_SECONDS = _env_float('GTN_PREGAME_STATE_RESEND_SECONDS', 8)
_LOBBY_BROADCAST_LOCK = threading.Lock()
_LOBBY_BROADCAST_PENDING = False
_LOBBY_BROADCAST_DIRTY = False
_LOBBY_BROADCAST_DELAY_SECONDS = _env_float('GTN_LOBBY_BROADCAST_DELAY_SECONDS', 0.12)
LAST_LOBBY_UPDATE_AT = None
RESOURCE_HISTORY = deque(maxlen=720)
_RESOURCE_HISTORY_LAST_TS = 0.0
SOCKET_LATENCY_SAMPLES = deque(maxlen=2000)
SOCKET_ACTION_SAMPLES = deque(maxlen=2000)
SOCKET_BROADCAST_SAMPLES = deque(maxlen=1000)
EVENT_LOOP_LAG_SAMPLES = deque(maxlen=1000)
DRAFT_STATS_FLUSH_SECONDS = _env_float('GTN_DRAFT_STATS_FLUSH_SECONDS', 5)
DRAFT_STATS_FLUSH_MAX_PENDING = _env_int('GTN_DRAFT_STATS_FLUSH_MAX_PENDING', 200)
_DRAFT_STATS_LOCK = threading.Lock()
_DRAFT_STATS_PENDING = {}
_OPENING_EVENT_STATS_PENDING = {}
_DRAFT_STATS_PENDING_EVENTS = 0
_DRAFT_STATS_WORKER_STARTED = False
LAST_SEEN_FLUSH_SECONDS = _env_float('GTN_LAST_SEEN_FLUSH_SECONDS', 10)
LAST_SEEN_FLUSH_MAX_PENDING = _env_int('GTN_LAST_SEEN_FLUSH_MAX_PENDING', 100)
_LAST_SEEN_LOCK = threading.Lock()
_LAST_SEEN_PENDING = set()
_LAST_SEEN_WORKER_STARTED = False
ACCOUNT_GAME_ENTRY_IP_DEDUPE_SECONDS = max(
    0,
    _env_int('GTN_ACCOUNT_GAME_ENTRY_IP_DEDUPE_SECONDS', 60),
)
STORY_PRESENCE_HEARTBEAT_SECONDS = max(
    10,
    _env_int('GTN_STORY_PRESENCE_HEARTBEAT_SECONDS', 25),
)
STORY_PRESENCE_TIMEOUT_SECONDS = max(
    STORY_PRESENCE_HEARTBEAT_SECONDS * 3,
    _env_int('GTN_STORY_PRESENCE_TIMEOUT_SECONDS', 80),
)
STORY_PRESENCE_CLIENT_LIMIT = max(
    1,
    _env_int('GTN_STORY_PRESENCE_CLIENT_LIMIT', 6),
)

try:
    import psutil
    _PSUTIL_PROCESS = psutil.Process(os.getpid())
    psutil.cpu_percent(interval=None)
    _PSUTIL_PROCESS.cpu_percent(interval=None)
except Exception:
    psutil = None
    _PSUTIL_PROCESS = None

players = {}
rooms = {}
invites = {}
# 操纵现实（2026-10-25）：邀请携带的特殊模式旗标（inviter_sid -> {'reality': bool}）。
invite_special_modes = {}
solo_sessions = {}
tutorial_sessions = set()
ai_test_sessions = {}
ai_test_starting = set()
GTN_AI_1V1_MAX_ACTIVE = max(1, _env_int('GTN_AI_1V1_MAX_ACTIVE', 5))
_STORY_PRESENCE_LOCK = threading.Lock()
_STORY_PRESENCES = {}
SOLO_HISTORY_LIMIT = 100
SOLO_MAX_CONCURRENT_ACTIONS = max(1, _env_int('GTN_SOLO_MAX_CONCURRENT_ACTIONS', 1))
SOLO_ACTION_QUEUE_WAIT_SECONDS = max(0.0, _env_float('GTN_SOLO_ACTION_QUEUE_WAIT_SECONDS', 0.2))
PHELREN_MAX_CONCURRENT_ACTIONS = max(
    1,
    _env_int('GTN_PHELREN_MAX_CONCURRENT_ACTIONS', GTN_AI_1V1_MAX_ACTIVE),
)
PHELREN_ACTION_QUEUE_WAIT_SECONDS = max(
    0.0,
    _env_float('GTN_PHELREN_ACTION_QUEUE_WAIT_SECONDS', 3.0),
)
PHELREN_ACTION_STALE_SECONDS = max(
    30.0,
    _env_float('GTN_PHELREN_ACTION_STALE_SECONDS', 120.0),
)
PHELREN_CAPACITY_RECOVERY_COOLDOWN_SECONDS = max(
    30.0,
    _env_float('GTN_PHELREN_CAPACITY_RECOVERY_COOLDOWN_SECONDS', 300.0),
)
PHELREN_CAPACITY_MAX_RECOVERIES = max(
    0,
    _env_int('GTN_PHELREN_CAPACITY_MAX_RECOVERIES', 2),
)
# 原生运算完成项的硬超时：到期仍未完成就强制终结该 AI 对局会话，
# 保证玩家永远能投降/退出（运算繁忙或 worker 卡死不再锁人）。
PHELREN_COMPLETION_HARD_DEADLINE_SECONDS = max(
    30.0,
    _env_float('GTN_PHELREN_COMPLETION_HARD_DEADLINE_SECONDS', 120.0),
)
SOLO_ACTION_SLOW_MS = max(1.0, _env_float('GTN_SOLO_ACTION_SLOW_MS', 250))
SOLO_ACTION_WORK_BUDGET = max(1000, _env_int('GTN_SOLO_ACTION_WORK_BUDGET', 20000))
SOLO_LOG_LIMIT = max(200, _env_int('GTN_SOLO_LOG_LIMIT', 1200))
SOLO_ACTION_SAMPLES = deque(maxlen=500)
_SOLO_ACTION_LOCKS = {}
_SOLO_ACTION_CAPACITY = _NATIVE_THREADING.BoundedSemaphore(SOLO_MAX_CONCURRENT_ACTIONS)
_SOLO_PREDICTION_CAPACITY = _NATIVE_THREADING.BoundedSemaphore(1)
_SOLO_ACTION_INFLIGHT_LOCK = threading.Lock()
_SOLO_ACTION_INFLIGHT = {'training': 0}
_PHELREN_ACTION_STATE_LOCK = _NATIVE_THREADING.Lock()
_PHELREN_ACTION_CAPACITY = _NATIVE_THREADING.BoundedSemaphore(PHELREN_MAX_CONCURRENT_ACTIONS)
_PHELREN_ACTION_GENERATION = 1
_PHELREN_ACTION_TOKEN = 0
_PHELREN_ACTION_INFLIGHT = {}
_PHELREN_RETIRED_IDENTITIES = set()
_PHELREN_CAPACITY_RECOVERY_COUNT = 0
_PHELREN_CAPACITY_LAST_RECOVERY_AT = 0.0
_SOLO_SLOW_LOG_LAST = {}
_SOLO_LOADOUT_CACHE = OrderedDict()
_SOLO_LOADOUT_CACHE_LOCK = threading.Lock()
_SOLO_LOADOUT_CACHE_LIMIT = 16
teams = {}
pending_team_matches = {}
v2_ui_timers = {}


def iso_now():
    return datetime.now(timezone.utc).isoformat(timespec='seconds').replace('+00:00', 'Z')




def admin_event(kind, message, **extra):
    entry = {
        'time': iso_now(),
        'kind': kind,
        'message': message,
    }
    if extra:
        entry.update(extra)
    ADMIN_EVENTS.appendleft(entry)
    # 反馈 #157/#162：玩家只会看到「模组执行出现了一个意外错误」这类字样，
    # 而 ADMIN_EVENTS 只是内存里的环形缓冲，进程一重启就没了。把重要的
    # 事件同时写进 stdout（systemd 落盘 journal），事后才查得到原因。
    if kind in ADMIN_EVENT_DURABLE_KINDS:
        try:
            print(admin_event_log_line(entry), flush=True)
        except Exception:
            pass


# 'suspicious'：事件循环卡顿看门狗的告警，必须能在日志里事后检索（带 activity 归因）。
ADMIN_EVENT_DURABLE_KINDS = frozenset({'error', 'warning', 'mod_error', 'suspicious'})
_ADMIN_EVENT_TRACEBACK_LINES = 8


def admin_event_log_line(entry):
    """把一条 admin 事件压成单行，便于直接进 journal 检索。"""
    parts = [f"[admin:{entry.get('kind') or '-'}] {entry.get('message') or ''}"]
    for key, value in entry.items():
        if key in ('time', 'kind', 'message') or value is None or value == '':
            continue
        text = str(value)
        if key == 'traceback':
            text = ' | '.join(
                line.strip()
                for line in text.strip().splitlines()[-_ADMIN_EVENT_TRACEBACK_LINES:]
                if line.strip()
            )
        parts.append(f'{key}={text}')
    return ' '.join(parts)


def _admin_identity_for_log():
    user_id = session.get('user_id')
    username = session.get('username') or ('admin' if session.get('admin_authenticated') else '')
    return user_id, username


def log_admin_api_timing(endpoint, elapsed_ms, **extra):
    try:
        g._admin_api_timing_logged = True
    except Exception:
        pass
    user_id, username = _admin_identity_for_log()
    payload = {
        'endpoint': endpoint,
        'elapsed_ms': round(float(elapsed_ms), 1),
        'user_id': user_id,
        'admin': username,
    }
    payload.update(extra)
    line = 'admin_api ' + ' '.join(f'{k}={v}' for k, v in payload.items() if v is not None and v != '')
    if elapsed_ms >= _ADMIN_API_SLOW_MS:
        admin_event('perf', line, **payload)
    print(line, flush=True)


set_mod_runtime_error_logger(
    lambda message, **extra: admin_event('mod_error', message, **extra)
)


def run_off_event_loop(fn, *args, **kwargs):
    """把低频但很重的只读工作放到 eventlet 线程池，别按住整条事件循环。

    这个项目是单进程 eventlet（`eventlet.monkey_patch()` + `socketio.run`），
    同步 SQLite 查询在 C 层阻塞时不会让出绿色协程——历史上一次好友列表查询
    2.8 秒就让所有房间一起卡。管理台搜索/统计、回放打包这类"低频重读"走这里，
    等待期间主循环继续服务其他玩家；线程池不可用（非 eventlet 环境）时直接执行。
    """
    execute = None
    try:
        from eventlet import tpool
        execute = tpool.execute
    except Exception:
        execute = None
    if execute is None:
        return fn(*args, **kwargs)
    return execute(fn, *args, **kwargs)


def _run_training_prediction(prepare):
    if eventlet is not None:
        from eventlet import tpool
        # Startup can yield before submission. Reserve capacity only afterwards.
        tpool.setup()
    if not _SOLO_PREDICTION_CAPACITY.acquire(blocking=False):
        return None
    work = None
    try:
        work = prepare()
    finally:
        if work is None:
            _SOLO_PREDICTION_CAPACITY.release()
    if work is None:
        return None

    def evaluate():
        try:
            return work()
        finally:
            # A disconnected caller may stop waiting before native work ends.
            _SOLO_PREDICTION_CAPACITY.release()

    return run_off_event_loop(evaluate)


def build_match_achievement_flags(room, player_user_ids, winner_player_indices):
    flags = {}
    try:
        engine = getattr(room, 'engine', None)
        if engine is None:
            return flags
        mode = getattr(room, 'mode', '')
        winner_set = {int(v) for v in (winner_player_indices or [])}
        for pidx in range(len(player_user_ids or [])):
            if not (0 <= pidx < len(player_user_ids)):
                continue
            uid = player_user_ids[pidx]
            if uid is None:
                continue
            user_flags = []
            ps = engine.players[pidx] if hasattr(engine, 'players') and pidx < len(engine.players) else None
            is_winner = pidx in winner_set
            if qualifies_backwater_achievement(mode, is_winner, ps):
                user_flags.append('flag_backwater_win')
            if ps is not None:
                try:
                    engine._note_achievement_status_peak(pidx)
                except Exception:
                    pass
                try:
                    min_health = int(getattr(ps, 'achievement_min_health', getattr(ps, 'health', 999)) or 999)
                except (TypeError, ValueError):
                    min_health = 999
                try:
                    start_health = int((getattr(ps, 'match_start_snapshot', {}) or {}).get('health', getattr(ps, 'max_health', 0)) or 0)
                except (TypeError, ValueError):
                    start_health = 0
                try:
                    final_health = int(getattr(ps, 'health', 0) or 0)
                except (TypeError, ValueError):
                    final_health = 0
                if is_winner and min_health <= 5 and not bool(getattr(ps, 'achievement_invincible_triggered', False)):
                    user_flags.append('flag_one_hp_win')
                if is_winner and bool(getattr(ps, 'achievement_yggdrasil_revived', False)):
                    user_flags.append('flag_revive_leaf_win')
                enemy_defeated_for_win = False
                try:
                    if mode == '2v2' and hasattr(engine, 'team_of'):
                        own_team = engine.team_of(pidx)
                        enemy_indices = [
                            idx for idx in range(len(engine.players))
                            if idx != pidx and engine.team_of(idx) != own_team
                        ]
                    else:
                        enemy_indices = [idx for idx in range(len(engine.players)) if idx != pidx]
                    enemy_defeated_for_win = any(
                        int(getattr(engine.players[idx], 'health', 1) or 0) <= 0
                        for idx in enemy_indices
                    )
                except Exception:
                    enemy_defeated_for_win = False
                if is_winner and enemy_defeated_for_win and not bool(getattr(ps, 'achievement_played_thorn', False)):
                    user_flags.append('flag_no_thorn_win')
                if is_winner and final_health >= start_health > 0:
                    user_flags.append('flag_a_plus_win')
                if is_winner and min_health >= start_health > 0 and int(getattr(engine, 'round_num', 0) or 0) >= 5:
                    user_flags.append('flag_first_five_rounds_clean')
                if is_winner and int(getattr(engine, 'round_num', 0) or 0) <= 4:
                    user_flags.append('flag_blitz_win')
                append_match_progress_flags(
                    user_flags,
                    ps,
                    engine,
                    pidx,
                    get_mode=lambda: mode,
                    duel_double_resources=_achievement_duel_double_resources,
                )
                if is_winner and mode == '1v1':
                    enemies = [eid for eid in range(len(engine.players)) if eid != pidx]
                    if any(int(getattr(engine.players[eid], 'health', 1) or 0) == 0 for eid in enemies):
                        user_flags.append('flag_perfect_zero_win')
                    if (
                        any(int(getattr(engine.players[eid], 'health', 1) or 0) <= 0 for eid in enemies)
                        and int(getattr(ps, 'elixir', 0) or 0) == 0
                        and int(getattr(ps, 'magic', 0) or 0) == 0
                    ):
                        user_flags.append('flag_1v1_zero_resources_win')
                if is_winner and mode == '2v2' and hasattr(engine, 'teams') and hasattr(engine, 'team_of'):
                    try:
                        team = engine.teams[engine.team_of(pidx)]
                        if any(
                            mate != pidx
                            and getattr(engine.players[mate], 'achievement_death_round', None) is not None
                            and int(getattr(engine.players[mate], 'achievement_death_round')) <= 6
                            for mate in team
                        ):
                            user_flags.append('flag_last_one_win')
                    except Exception:
                        pass
            flags[str(uid)] = user_flags
    except Exception as exc:
        admin_event('error', f'achievement flag collection failed: {exc}')
    return flags


def _achievement_duel_double_resources(engine, pidx):
    try:
        if engine is None or len(getattr(engine, 'players', []) or []) != 2:
            return False
        if pidx not in (0, 1):
            return False
        enemy_idx = 1 - int(pidx)

        def _stat(idx, attr):
            try:
                return max(0, int(getattr(engine.players[idx], attr, 0) or 0))
            except (TypeError, ValueError):
                return 0

        achieved = (
            _stat(pidx, 'health') >= 2 * _stat(enemy_idx, 'health')
            and _stat(pidx, 'elixir') >= 2 * _stat(enemy_idx, 'elixir')
            and _stat(pidx, 'magic') >= 2 * _stat(enemy_idx, 'magic')
        )
        if achieved:
            try:
                engine.players[pidx].achievement_team_double_resources = True
            except Exception:
                pass
        return achieved
    except Exception:
        return False


LIVE_ACHIEVEMENT_FLAGS = {
    'flag_one_hit_60',
    'flag_15_cards_turn',
    'flag_15e_turn',
    'flag_heal_100',
    'flag_same_card_10',
    'flag_same_name_streak_5',
    'flag_fire_30',
    'flag_poison_30',
    'flag_enemy_6_statuses',
    'flag_equipment_destroy_7',
    'flag_counter_6',
    'flag_poison_fire_dual_15',
    'flag_fire_frost_dual',
    'flag_enemy_cards_10',
    'flag_team_double_resources',
    'flag_enemy_attack_blocked_5',
    'flag_untargetable_3',
    'flag_max_equipment_5',
    'flag_armor_20',
    'flag_self_caused_death',
    'flag_creative_mode_mana_pool',
}


def build_live_achievement_flags(room):
    flags = {}
    try:
        engine = getattr(room, 'engine', None)
        if engine is None or getattr(engine, 'game_over', False):
            return flags
        for pidx, psid in enumerate(getattr(room, 'player_sids', []) or []):
            profile = room_player_profile(room, psid)
            uid = profile.get('user_id')
            if uid is None:
                continue
            ps = engine.players[pidx] if hasattr(engine, 'players') and pidx < len(engine.players) else None
            if ps is None:
                continue
            try:
                engine._note_achievement_status_peak(pidx)
            except Exception:
                pass
            user_flags = []
            append_match_progress_flags(
                user_flags,
                ps,
                engine,
                pidx,
                get_mode=lambda: getattr(room, 'mode', ''),
                duel_double_resources=_achievement_duel_double_resources,
            )
            if user_flags:
                flags[str(int(uid))] = user_flags
    except Exception as exc:
        admin_event('error', f'live achievement flag collection failed: {exc}', room_id=getattr(room, 'room_id', None))
    return flags


def check_live_achievements(room):
    if not DB_AVAILABLE or room is None:
        return
    try:
        raw_flags = build_live_achievement_flags(room)
        if not raw_flags:
            return
        seen = getattr(room, '_live_achievement_flags_seen', None)
        if seen is None:
            seen = set()
            room._live_achievement_flags_seen = seen
        pending = {}
        for uid, flags in raw_flags.items():
            for flag in flags:
                if flag not in LIVE_ACHIEVEMENT_FLAGS:
                    continue
                key = (str(uid), str(flag))
                if key in seen:
                    continue
                seen.add(key)
                pending.setdefault(str(uid), []).append(str(flag))
        if not pending:
            return
        result = process_live_achievement_flags(pending)
        emit_achievement_unlocks(room, result)
    except Exception as exc:
        admin_event('error', f'live achievement check failed: {exc}', room_id=getattr(room, 'room_id', None))


def emit_achievement_unlocks(room, achievement_result):
    try:
        unlocked = (achievement_result or {}).get('unlocked') or []
        if not unlocked:
            return
        by_user = {}
        for item in unlocked:
            try:
                uid = int(item.get('user_id'))
            except (TypeError, ValueError):
                continue
            by_user.setdefault(uid, []).append({
                'id': item.get('id') or '',
                'name_cn': item.get('name_cn') or item.get('id') or '',
                'name_en': item.get('name_en') or item.get('name_cn') or item.get('id') or '',
                'name_i18n': dict(item.get('name_i18n') or {}),
                'description_cn': item.get('description_cn') or '',
                'description_en': item.get('description_en') or item.get('description_cn') or '',
                'description_i18n': dict(item.get('description_i18n') or {}),
                'type': item.get('type') or ('hidden' if item.get('hidden') else ''),
                'type_color': item.get('type_color') or item.get('color') or '',
                'hidden': bool(item.get('hidden')),
                'reward_dew': int(item.get('reward_dew') or 0),
            })
        if not by_user:
            return
        for sid in getattr(room, 'player_sids', []) or []:
            player = players.get(sid)
            if not player:
                continue
            try:
                uid = int(player.get('user_id') or 0)
            except (TypeError, ValueError):
                continue
            items = by_user.get(uid)
            if items:
                socketio.emit('achievement_unlocked', {'items': items}, room=sid)
    except Exception as exc:
        admin_event('error', f'achievement unlock emit failed: {exc}', room_id=getattr(room, 'room_id', None))


def _format_achievement_unlocked_items(unlocked):
    items = []
    for item in unlocked or []:
        items.append({
            'id': item.get('id') or '',
            'name_cn': item.get('name_cn') or item.get('id') or '',
            'name_en': item.get('name_en') or item.get('name_cn') or item.get('id') or '',
            'name_i18n': dict(item.get('name_i18n') or {}),
            'description_cn': item.get('description_cn') or '',
            'description_en': item.get('description_en') or item.get('description_cn') or '',
            'description_i18n': dict(item.get('description_i18n') or {}),
            'type': item.get('type') or ('hidden' if item.get('hidden') else ''),
            'type_color': item.get('type_color') or item.get('color') or '',
            'hidden': bool(item.get('hidden')),
            'reward_dew': int(item.get('reward_dew') or 0),
        })
    return items


def _positive_int(value):
    try:
        return max(0, int(value or 0))
    except (TypeError, ValueError):
        return 0


SOLO_STATUS_TOTAL_ATTRS = (
    'poison', 'fire', 'dodge', 'toxic', 'triangle_stacks', 'overload',
    'foresight', 'fracture', 'stagnation', 'blind', 'heal_block',
    'weakness', 'bleed', 'skip_turn', 'attack_blocked', 'attack_only',
    'magic_blocked', 'honey_control_turns', 'untargetable',
)
SOLO_STATUS_TOTAL_EXCLUDED_CUSTOM_KEYS = {
    'jungle:root', 'jungle:root_status', 'root_status',
    'equipment_protection', 'armor',
}
SOLO_STATUS_ACHIEVEMENT_REQUIRED_TYPES = 30


def _solo_player_status_type_count(ps):
    total = 0
    for attr in SOLO_STATUS_TOTAL_ATTRS:
        if _positive_int(getattr(ps, attr, 0)) > 0:
            total += 1
    if bool(getattr(ps, 'bandage_active', False)):
        total += 1
    if bool(getattr(ps, 'bandage_death_pending', False)):
        total += 1
    custom = getattr(ps, 'custom_statuses', {}) or {}
    if isinstance(custom, dict):
        for key, value in custom.items():
            if str(key) in SOLO_STATUS_TOTAL_EXCLUDED_CUSTOM_KEYS:
                continue
            if _positive_int(value) > 0:
                total += 1
    return total


def check_solo_achievements(sid, engine):
    if not DB_AVAILABLE or not sid or engine is None or sid in tutorial_sessions:
        return
    player = players.get(sid) or {}
    try:
        uid = int(player.get('user_id') or 0)
    except (TypeError, ValueError):
        uid = 0
    if uid <= 0:
        return
    try:
        total = sum(_solo_player_status_type_count(ps) for ps in getattr(engine, 'players', []) or [])
        if total < SOLO_STATUS_ACHIEVEMENT_REQUIRED_TYPES:
            return
        seen = getattr(engine, '_solo_achievement_flags_seen', None)
        if seen is None:
            seen = set()
            engine._solo_achievement_flags_seen = seen
        key = (uid, 'flag_solo_status_25')
        if key in seen:
            return
        seen.add(key)
        result = process_live_achievement_flags({str(uid): ['flag_solo_status_25']})
        items = _format_achievement_unlocked_items((result or {}).get('unlocked') or [])
        if items:
            socketio.emit('achievement_unlocked', {'items': items}, room=sid)
    except Exception as exc:
        admin_event('error', f'solo achievement check failed: {exc}')


def admin_match_record(room, result='finished'):
    try:
        if getattr(room, '_history_recorded', False):
            return
        e = room.engine
        names = []
        player_user_ids = []
        registered_user_ids = []
        participant_meta = []
        for psid in room.player_sids:
            p = room_player_profile(room, psid)
            names.append(p.get('nickname', '?'))
            participant_meta.append(p)
            uid = p.get('user_id')
            player_user_ids.append(uid if uid is not None else None)
        for meta in participant_meta:
            if meta.get('user_id'):
                registered_user_ids.append(meta['user_id'])
        winner = getattr(e, 'winner', None)
        winner_index = None
        stats_winners = []
        stats_winner_user_ids = []
        stats_winner_player_indices = []
        stats_result = 'draw'
        if getattr(e, 'winning_team', None) is not None and int(getattr(e, 'winning_team', -1)) >= 0:
            winner_index = int(e.winning_team)
            team_members = []
            try:
                team_members = list(e.teams[winner_index])
            except Exception:
                team_members = []
            stats_winners = [names[i] for i in team_members if 0 <= i < len(names)]
            stats_winner_player_indices = [i for i in team_members if 0 <= i < len(names)]
            stats_winner_user_ids = [player_user_ids[i] for i in team_members if 0 <= i < len(player_user_ids) and player_user_ids[i] is not None]
            winner_label = ' / '.join(stats_winners) or f"team {winner_index + 1}"
            stats_result = 'win'
        elif winner is None or winner == -1:
            winner_label = 'draw'
            stats_result = 'draw'
        elif isinstance(winner, int) and 0 <= winner < len(names):
            winner_index = winner
            winner_label = names[winner]
            stats_winners = [winner_label]
            stats_winner_player_indices = [winner]
            if 0 <= winner < len(player_user_ids) and player_user_ids[winner] is not None:
                stats_winner_user_ids = [player_user_ids[winner]]
            stats_result = 'win'
        else:
            winner_label = str(winner)
            stats_winners = [winner_label]
            stats_result = 'win'
        started_ts = getattr(room, 'started_at', None) or getattr(room, 'created_at', time.time())
        created_at = datetime.fromtimestamp(getattr(room, 'created_at', time.time()), timezone.utc).isoformat(timespec='seconds').replace('+00:00', 'Z')
        started_at = datetime.fromtimestamp(started_ts, timezone.utc).isoformat(timespec='seconds').replace('+00:00', 'Z')
        ended_at = iso_now()
        duration_seconds = int(time.time() - started_ts)
        first_meta = participant_meta[0] if participant_meta else {}
        room_match_profile = getattr(room, 'match_mod_profile', {}) or {}
        if room_match_profile:
            first_meta = {
                **first_meta,
                'disabled_mods': list(room_match_profile.get('disabled_mods', []) or []),
                'mods_hash': room_match_profile.get('mods_hash', '') or '',
                'loadout_hash': room_match_profile.get('loadout_hash', '') or '',
                'mods_list': list(room_match_profile.get('mods_list', []) or []),
                'entertainment_mods': list(room_match_profile.get('entertainment_mods', []) or []),
                'mod_source': room_match_profile.get('mod_source', 'official') or 'official',
                'community_mod_url': room_match_profile.get('community_mod_url', '') or '',
                'community_mod_hash': room_match_profile.get('community_mod_hash', '') or '',
                'community_mod_name': room_match_profile.get('community_mod_name', '') or '',
                'community_mods': list(room_match_profile.get('community_mods', []) or []),
            }
        mod_source = first_meta.get('mod_source', 'official')
        mod_hash = first_meta.get('loadout_hash') or first_meta.get('community_mod_hash') or first_meta.get('mods_hash') or ''
        community_mod_url = first_meta.get('community_mod_url', '')
        community_mod_name = first_meta.get('community_mod_name', '')
        community_mods = first_meta.get('community_mods', []) if isinstance(first_meta.get('community_mods', []), list) else []
        entertainment_mods = list(first_meta.get('entertainment_mods', []) or [])
        valid_for_ranking, ranking_invalid_reason = is_room_valid_for_ranking(room, result)
        valid_for_stats = is_room_valid_for_stats(room, result)
        history_entry = {
            'time': iso_now(),
            'room_id': room.room_id,
            'mode': room.mode,
            **room_match_payload(room),
            'special_modes': [mode for mode in ('reality', 'fancy', 'ordered') if bool(getattr(room, f'{mode}_mode', False))],
            'players': names,
            'winner': winner_label,
            'round': getattr(e, 'round_num', 0),
            'phase': getattr(e, 'phase', ''),
            'result': result,
            'created_at': created_at,
            'started_at': started_at,
            'ended_at': ended_at,
            'duration_seconds': duration_seconds,
            'valid_for_ranking': valid_for_ranking,
            'valid_for_stats': valid_for_stats,
            'ended_by_surrender': bool(getattr(room, '_ended_by_surrender', False)),
            'ranking_invalid_reason': ranking_invalid_reason,
            'entertainment_mods': entertainment_mods,
        }
        MATCH_HISTORY.appendleft(history_entry)
        summary = {
            'room_id': room.room_id,
            'match_key': room_match_key(room),
            'mode': room.mode,
            **room_match_payload(room),
            'special_modes': [mode for mode in ('reality', 'fancy', 'ordered') if bool(getattr(room, f'{mode}_mode', False))],
            'players': names,
            'player_card_skins': [player_card_skin_for_sid(psid, room) for psid in room.player_sids],
            'player_ids': player_user_ids,
            'teams': copy.deepcopy(getattr(e, 'teams', [[0], [1]])),
            'surrender_player_indices': list(getattr(room, '_surrender_player_indices', []) or []),
            'winner_name': winner_label,
            'winner_user_ids': stats_winner_user_ids,
            'winner_index': winner_index,
            'rounds': getattr(e, 'round_num', 0),
            'phase': getattr(e, 'phase', ''),
            'result': stats_result if result == 'finished' else result,
            'started_at': started_at,
            'ended_at': ended_at,
            'duration_seconds': duration_seconds,
            'mod_source': mod_source,
            'mod_hash': mod_hash,
            'community_mod_url': community_mod_url,
            'community_mod_name': community_mod_name,
            'community_mods': community_mods,
            'entertainment_mods': entertainment_mods,
            'valid_for_ranking': valid_for_ranking,
            'valid_for_stats': valid_for_stats,
            'ended_by_surrender': bool(getattr(room, '_ended_by_surrender', False)),
            'ranking_invalid_reason': ranking_invalid_reason,
            'valid_action_counts': getattr(room, '_valid_action_counts', {}) or {},
            'valid_action_counts_by_side': room_valid_actions_by_side(room),
            'ai_training_capture': room_capture_summary(room),
        }
        cards_played_by_player = []
        dodge_damage_prevented_by_player = []
        damage_output_by_player = []
        achievement_metric_deltas_by_user = {}
        for pidx in range(len(names)):
            try:
                card_plays = max(0, int(e.achievement_total_card_plays(pidx)))
            except Exception:
                ps = e.players[pidx] if pidx < len(getattr(e, 'players', []) or []) else None
                card_plays = max(0, int(getattr(ps, 'achievement_total_card_plays', 0) or 0)) if ps else 0
            cards_played_by_player.append(card_plays)
            ps = e.players[pidx] if pidx < len(getattr(e, 'players', []) or []) else None
            dodge_prevented = max(
                0,
                int(getattr(ps, 'achievement_dodge_damage_prevented', 0) or 0),
            ) if ps else 0
            dodge_damage_prevented_by_player.append(dodge_prevented)
            damage_output = max(
                0,
                int(getattr(ps, 'achievement_total_damage_output', 0) or 0),
            ) if ps else 0
            damage_output_by_player.append(damage_output)
            uid = player_user_ids[pidx] if pidx < len(player_user_ids) else None
            if uid is None:
                continue
            if card_plays > 0 or dodge_prevented > 0 or damage_output > 0:
                user_metrics = achievement_metric_deltas_by_user.setdefault(str(uid), {})
                if card_plays > 0:
                    user_metrics['cards_played_total'] = int(user_metrics.get('cards_played_total', 0) or 0) + card_plays
                if dodge_prevented > 0:
                    user_metrics['dodge_damage_prevented_total'] = (
                        int(user_metrics.get('dodge_damage_prevented_total', 0) or 0)
                        + dodge_prevented
                    )
                if damage_output > 0:
                    user_metrics['damage_output_total'] = (
                        int(user_metrics.get('damage_output_total', 0) or 0)
                        + damage_output
                    )
        summary['cards_played_by_player'] = cards_played_by_player
        summary['dodge_damage_prevented_by_player'] = dodge_damage_prevented_by_player
        summary['damage_output_by_player'] = damage_output_by_player
        summary['achievement_metric_deltas_by_user'] = achievement_metric_deltas_by_user
        raw_draft_picks = getattr(e, 'draft_picks', []) or []
        player_draft_cards = []
        for pidx in range(len(names)):
            if isinstance(raw_draft_picks, dict):
                cards = raw_draft_picks.get(pidx, raw_draft_picks.get(str(pidx), []))
            elif pidx < len(raw_draft_picks):
                cards = raw_draft_picks[pidx]
            else:
                cards = []
            player_draft_cards.append(list(cards or []) if isinstance(cards, (list, tuple, set)) else [])
        summary['draft_card_ids_by_player'] = player_draft_cards
        summary['opening_event_ids_by_player'] = [
            str(event_id) if event_id is not None else ''
            for event_id in (getattr(e, 'opening_event_picks', []) or [])[:len(names)]
        ]
        summary['winner_player_indices'] = stats_winner_player_indices
        # 保存对局时段位快照，历史统计重建可保持与实时写入相同的段位维度。
        summary['player_rank_tiers'] = _room_player_rank_tiers(room)
        summary['achievement_flags_by_user'] = build_match_achievement_flags(room, player_user_ids, stats_winner_player_indices)
        if getattr(e, 'game_over', False):
            replay_actions = getattr(room, '_replay_actions', []) or []
            if not replay_actions or replay_actions[-1].get('type') != 'game_over':
                record_room_replay_action(room, 'game_over', None, {
                    'result': result,
                    'winner_name': winner_label,
                    'winner_index': winner_index,
                })
        replay_data = room_replay_data(room)
        community_snapshots = build_community_replay_snapshots(community_mods) if mod_source == 'community' else []
        if DB_AVAILABLE:
            try:
                match_id = save_match_summary(summary)
                summary['match_id'] = int(match_id)
                if summary['ended_by_surrender'] and duration_seconds < 60:
                    for surrendered in summary['surrender_player_indices']:
                        if 0 <= surrendered < len(player_user_ids) and player_user_ids[surrendered]:
                            try:
                                account_integrity.apply_match_penalty(
                                    player_user_ids[surrendered], 'early_surrender',
                                    f'reputation:early-surrender:{room_match_key(room)}:{surrendered}',
                                    ranked=room_match_type(room) == 'ranked', match_id=match_id,
                                )
                            except Exception as reputation_exc:
                                admin_event('error', f'early surrender reputation failed: {reputation_exc}')
                try:
                    dew_result = award_match_thorn_dew(match_id, summary)
                    summary['thorn_dew_result'] = dew_result
                except Exception as dew_exc:
                    admin_event('error', f'failed to award thorn dew: {dew_exc}')
                replay_id = save_replay_snapshot(
                    match_id,
                    {**summary, 'replay': replay_data, 'community_mod_snapshots': community_snapshots},
                    card_defs=CARD_DEFS,
                    game_version=GAME_VERSION,
                )
                summary['replay_id'] = int(replay_id)
                history_entry['match_id'] = int(match_id)
                history_entry['replay_id'] = int(replay_id)
                should_update_stats = bool(valid_for_stats and getattr(e, 'game_over', False) and room.mode in ('1v1', '2v2'))
                if should_update_stats:
                    increment_user_stats(registered_user_ids, stats_winner_user_ids, stats_result)
                    for stats_sid in room.player_sids:
                        if stats_sid in players:
                            stats_state = refresh_player_mod_unlock_state(players[stats_sid], force=True)
                            if stats_state.get('has_pending_choice'):
                                socketio.emit('mod_unlock_required', {
                                    'match_mode': room_match_mode(room),
                                    **stats_state,
                                }, room=stats_sid)
                            else:
                                socketio.emit('mod_unlock_updated', stats_state, room=stats_sid)
                should_score_gr = bool(valid_for_ranking and getattr(e, 'game_over', False) and room.mode in ('1v1', '2v2'))
                if should_score_gr:
                    try:
                        gr_result = apply_gr_match_result(match_id, summary)
                        summary['gr_result'] = gr_result
                    except Exception as gr_exc:
                        admin_event('error', f'failed to apply GR result: {gr_exc}')
                elif getattr(e, 'game_over', False) and room.mode in ('1v1', '2v2'):
                    summary['gr_result'] = {
                        'applied': False,
                        'reason': ranking_invalid_reason or 'not_valid_for_ranking',
                    }
                if result == 'finished' and getattr(e, 'game_over', False):
                    try:
                        achievement_result = process_match_achievements(match_id, summary)
                        summary['achievement_result'] = achievement_result
                        emit_achievement_unlocks(room, achievement_result)
                    except Exception as ach_exc:
                        admin_event('error', f'failed to process achievements: {ach_exc}')
                if result == 'finished' and getattr(e, 'game_over', False):
                    add_user_play_seconds(registered_user_ids, duration_seconds)
                if result == 'finished' and getattr(e, 'game_over', False) and room.mode in ('1v1', '2v2'):
                    record_card_draft_win_result(
                        room_card_draft_stats_mode(room),
                        player_draft_cards,
                        stats_winner_player_indices,
                        'draw' if stats_result == 'draw' else 'finished',
                        player_rank_tiers=_room_player_rank_tiers(room),
                    )
                    record_opening_event_win_result(
                        room_card_draft_stats_mode(room),
                        summary.get('opening_event_ids_by_player') or [],
                        stats_winner_player_indices,
                        'draw' if stats_result == 'draw' else 'finished',
                    )
            except Exception as db_exc:
                admin_event('error', f'failed to persist match summary: {db_exc}')
        room._match_summary = summary
        room._history_recorded = True
        if DB_AVAILABLE and registered_user_ids:
            socketio.start_background_task(refresh_online_reputation, registered_user_ids)
    except Exception as exc:
        admin_event('error', f'failed to record match history: {exc}')


def _clear_admin_session():
    for key in (
        'admin_authenticated',
        'admin_login_time',
        'admin_last_seen',
        'admin_csrf',
    ):
        session.pop(key, None)


def is_admin_authenticated():
    if not session.get('admin_authenticated'):
        return False
    now = time.time()
    try:
        login_time = float(session.get('admin_login_time') or 0)
        last_seen = float(session.get('admin_last_seen') or login_time or 0)
    except (TypeError, ValueError):
        _clear_admin_session()
        return False
    if (
        login_time <= 0
        or now - login_time > ADMIN_MAX_SESSION_SECONDS
        or now - last_seen > ADMIN_IDLE_TIMEOUT_SECONDS
    ):
        _clear_admin_session()
        return False
    if now - last_seen >= 30:
        session['admin_last_seen'] = now
    return True


def admin_csrf_token():
    token = str(session.get('admin_csrf') or '')
    if not token:
        token = secrets.token_urlsafe(24)
        session['admin_csrf'] = token
    return token


def admin_csrf_valid():
    expected = str(session.get('admin_csrf') or '')
    provided = str(request.headers.get('X-Admin-CSRF') or '')
    return bool(expected and provided and secrets.compare_digest(expected, provided))


def _clear_admin_console_session():
    console_session_id = str(session.get('admin_console_session_id') or '')
    for key in (
        'admin_console_authenticated',
        'admin_console_login_time',
        'admin_console_last_seen',
        'admin_console_session_id',
        'admin_console_csrf',
    ):
        session.pop(key, None)
    if console_session_id:
        with _ADMIN_CONSOLE_COMMAND_LOCKS_GUARD:
            _ADMIN_CONSOLE_COMMAND_LOCKS.pop(console_session_id, None)


def is_admin_console_authenticated():
    if not session.get('admin_console_authenticated'):
        return False
    now = time.time()
    try:
        login_time = float(session.get('admin_console_login_time') or 0)
        last_seen = float(session.get('admin_console_last_seen') or login_time or 0)
    except (TypeError, ValueError):
        _clear_admin_console_session()
        return False
    if (
        login_time <= 0
        or now - login_time > ADMIN_CONSOLE_MAX_SESSION_SECONDS
        or now - last_seen > ADMIN_CONSOLE_IDLE_TIMEOUT_SECONDS
    ):
        _clear_admin_console_session()
        return False
    if now - last_seen >= 30:
        session['admin_console_last_seen'] = now
    return True


def admin_console_csrf_token():
    token = str(session.get('admin_console_csrf') or '')
    if not token:
        token = secrets.token_urlsafe(24)
        session['admin_console_csrf'] = token
    return token


def admin_console_csrf_valid():
    expected = str(session.get('admin_console_csrf') or '')
    provided = str(request.headers.get('X-Admin-Console-CSRF') or '')
    return bool(expected and provided and secrets.compare_digest(expected, provided))


def admin_console_command_lock_for_session(session_id):
    session_id = str(session_id or '')
    if not session_id:
        raise ValueError('admin console session id is required')
    with _ADMIN_CONSOLE_COMMAND_LOCKS_GUARD:
        lock = _ADMIN_CONSOLE_COMMAND_LOCKS.get(session_id)
        if lock is None:
            lock = threading.Lock()
            _ADMIN_CONSOLE_COMMAND_LOCKS[session_id] = lock
        return lock


def admin_console_command_lock():
    session_id = str(session.get('admin_console_session_id') or '')
    if not session_id:
        session_id = secrets.token_urlsafe(18)
        session['admin_console_session_id'] = session_id
    return admin_console_command_lock_for_session(session_id)


def is_feedback_handling_authenticated():
    user_id = session.get('user_id')
    if not user_id:
        return False
    try:
        return bool(feedback_is_staff(user_id))
    except Exception:
        return False


def feedback_handling_csrf_token():
    token = str(session.get('feedback_handling_csrf') or '')
    if not token:
        token = secrets.token_urlsafe(24)
        session['feedback_handling_csrf'] = token
    return token


def feedback_handling_csrf_valid():
    expected = str(session.get('feedback_handling_csrf') or '')
    provided = str(request.headers.get('X-Feedback-Handling-CSRF') or '')
    return bool(expected and provided and secrets.compare_digest(expected, provided))


def title_editor_actor(require_admin=False):
    user = _current_account_user(allow_remember=False)
    if not user:
        return None
    try:
        profile = get_user_role_profile(user.get('id')) or {}
    except Exception:
        return None
    role_type = str(profile.get('role_type') or '').strip().lower()
    if role_type not in {'admin', 'staff'}:
        return None
    if require_admin and role_type != 'admin':
        return None
    return {
        'user_id': int(user.get('id')),
        'username': str(user.get('username') or ''),
        'role_type': role_type,
        'ip': _client_ip(),
    }


def title_editor_csrf_token():
    token = str(session.get('title_editor_csrf') or '')
    if not token:
        token = secrets.token_urlsafe(24)
        session['title_editor_csrf'] = token
    return token


def title_editor_csrf_valid():
    expected = str(session.get('title_editor_csrf') or '')
    provided = str(request.headers.get('X-Title-Editor-CSRF') or '')
    return bool(expected and provided and secrets.compare_digest(expected, provided))


def community_csrf_token():
    token = str(session.get('community_csrf') or '')
    if not token:
        token = secrets.token_urlsafe(24)
        session['community_csrf'] = token
    return token


def community_csrf_valid():
    expected = str(session.get('community_csrf') or '')
    provided = str(request.headers.get('X-Community-CSRF') or '')
    return bool(expected and provided and secrets.compare_digest(expected, provided))


def community_ops_csrf_token():
    token = str(session.get('community_ops_csrf') or '')
    if not token:
        token = secrets.token_urlsafe(24)
        session['community_ops_csrf'] = token
    return token


def community_ops_csrf_valid():
    expected = str(session.get('community_ops_csrf') or '')
    provided = str(request.headers.get('X-Community-Ops-CSRF') or '')
    return bool(expected and provided and secrets.compare_digest(expected, provided))


def is_beta_authenticated():
    return bool(session.get('beta_authenticated'))


def admin_unauthorized():
    return jsonify({'success': False, 'error': 'unauthorized'}), 401


def feedback_handling_unauthorized():
    return jsonify({'success': False, 'error': '权限不足'}), 403


def _login_failure_key(surface, identity):
    return f'login-failure:{str(surface or "unknown")}:{str(identity or "unknown")}'


def _login_failure_limited(surface, identity, *, limit):
    return not rate_limiter(
        _login_failure_key(surface, identity),
        limit=limit,
        window=300,
        consume=False,
    )


def _record_login_failure(surface, identity, *, limit):
    rate_limiter(
        _login_failure_key(surface, identity),
        limit=limit,
        window=300,
        consume=True,
    )


def _clear_login_failures(surface, identity):
    clear_rate_limit(_login_failure_key(surface, identity))


def should_rate_limit_admin_login(identity):
    return _login_failure_limited('admin', identity, limit=8)


def record_admin_login_failure(identity):
    _record_login_failure('admin', identity, limit=8)


def clear_admin_login_failures(identity):
    _clear_login_failures('admin', identity)


def should_rate_limit_beta_login(identity):
    return _login_failure_limited('beta', identity, limit=10)


def record_beta_login_failure(identity):
    _record_login_failure('beta', identity, limit=10)


def clear_beta_login_failures(identity):
    _clear_login_failures('beta', identity)


def should_rate_limit_auth_login(identity):
    return _login_failure_limited('account', identity, limit=10)


def record_auth_login_failure(identity):
    _record_login_failure('account', identity, limit=10)


def clear_auth_login_failures(identity):
    _clear_login_failures('account', identity)


def moderation_duration_text(remaining_seconds=None, permanent=False):
    if permanent or remaining_seconds is None:
        return '永久'
    return format_duration_zh(max(0, int(remaining_seconds or 0)))


def ban_error_payload(status, *, reason_key='reason'):
    reason = (status or {}).get('reason') or ''
    remaining = (status or {}).get('remaining_seconds')
    permanent = bool((status or {}).get('permanent')) or remaining is None
    duration_text = moderation_duration_text(remaining, permanent)
    message = f'账号已被封禁（剩余{duration_text}）：{reason}' if not permanent and reason else (
        f'账号已被封禁（永久）：{reason}' if reason else (
            f'账号已被封禁（剩余{duration_text}）' if not permanent else '账号已被封禁（永久）'
        )
    )
    payload = {
        reason_key: message,
        'remaining_seconds': remaining,
        'permanent': permanent,
        'ban_until': (status or {}).get('ban_until'),
    }
    if reason:
        payload['ban_reason'] = reason
    return payload


def muted_error_payload(remaining_seconds=0, *, message='你已被禁言，请稍后再试'):
    remaining = max(0, int(remaining_seconds or 0))
    text = f'{message}（剩余{format_duration_zh(remaining)}）' if remaining else message
    return {'message': text, 'remaining_seconds': remaining}


def db_unavailable_response():
    return jsonify({'success': False, 'error': f'数据库不可用: {DB_INIT_ERROR or "unknown"}'}), 503


def replay_api_allowed():
    return bool(is_admin_authenticated() or is_admin_console_authenticated() or session.get('user_id'))


def replay_admin_context_requested():
    requested = str(request.args.get('admin', '')).lower() in ('1', 'true', 'yes')
    return requested and bool(is_admin_authenticated() or is_admin_console_authenticated())


def replay_item_visible_to_current_user(item, admin_context=False):
    user_id = session.get('user_id')
    if admin_context or is_admin_console_authenticated() or (user_id and feedback_is_staff(user_id)):
        return True
    username = str(session.get('username') or '').lower()
    if user_id and (item or {}).get('id'):
        try:
            return replay_visible_to_user(item.get('id'), user_id, username)
        except Exception:
            pass
    if not username:
        return False
    return any(str(name or '').lower() == username for name in (item or {}).get('players', []))


def _replay_download_rate_limit_response(replay_id, item=None, admin_context=False):
    ip = _client_ip()
    user_id = session.get('user_id')
    is_admin_download = bool(admin_context or is_admin_authenticated() or is_admin_console_authenticated())
    replay_size = 0
    try:
        replay_size = int((item or {}).get('replay_size') or 0)
    except Exception:
        replay_size = 0
    if REPLAY_DOWNLOAD_MAX_BYTES and replay_size > REPLAY_DOWNLOAD_MAX_BYTES and not is_admin_download:
        admin_event(
            'warning',
            f'replay_download_blocked_large replay_id={replay_id} size={replay_size} ip={ip} user_id={user_id}',
            user_id=user_id,
        )
        return jsonify({'success': False, 'error': '回放文件过大，请联系管理员下载'}), 413

    actor_key = f'user:{user_id}' if user_id else f'ip:{ip}'
    repeat_window = 5 if is_admin_download else REPLAY_DOWNLOAD_REPEAT_SECONDS
    limits = [
        (f'replay-download:repeat:{actor_key}:{replay_id}', 1, repeat_window),
        (f'replay-download:ip-minute:{ip}', 20 if is_admin_download else REPLAY_DOWNLOAD_IP_PER_MINUTE, 60),
        (f'replay-download:ip-hour:{ip}', 200 if is_admin_download else REPLAY_DOWNLOAD_IP_PER_HOUR, 3600),
    ]
    if user_id:
        limits.extend([
            (f'replay-download:user-minute:{user_id}', 20 if is_admin_download else REPLAY_DOWNLOAD_USER_PER_MINUTE, 60),
            (f'replay-download:user-hour:{user_id}', 200 if is_admin_download else REPLAY_DOWNLOAD_USER_PER_HOUR, 3600),
        ])
    for key, limit, window in limits:
        if not rate_limiter(key, limit=limit, window=window):
            admin_event(
                'warning',
                f'replay_download_rate_limited replay_id={replay_id} key={key} limit={limit}/{window}s ip={ip} user_id={user_id}',
                user_id=user_id,
            )
            return jsonify({'success': False, 'error': '下载过于频繁，请稍后再试'}), 429
    return None


REPLAY_MAX_ACTIONS = int(os.environ.get('GTN_REPLAY_MAX_ACTIONS', '1500') or 1500)
REPLAY_MAX_STATE_BYTES = int(os.environ.get('GTN_REPLAY_MAX_STATE_BYTES', '750000') or 750000)
REPLAY_MAX_FULL_STATE_FRAMES = int(os.environ.get('GTN_REPLAY_MAX_FULL_STATE_FRAMES', '260') or 260)
REPLAY_MAX_TOTAL_STATE_BYTES = int(os.environ.get('GTN_REPLAY_MAX_TOTAL_STATE_BYTES', '18000000') or 18000000)
REPLAY_COMPACT_STATE_INTERVAL = max(1, int(os.environ.get('GTN_REPLAY_COMPACT_STATE_INTERVAL', '8') or 8))
REPLAY_FULL_STATE_INTERVAL = max(20, int(os.environ.get('GTN_REPLAY_FULL_STATE_INTERVAL', '80') or 80))
REPLAY_DOWNLOAD_USER_PER_MINUTE = max(1, int(os.environ.get('GTN_REPLAY_DOWNLOAD_USER_PER_MINUTE', '3') or 3))
REPLAY_DOWNLOAD_USER_PER_HOUR = max(1, int(os.environ.get('GTN_REPLAY_DOWNLOAD_USER_PER_HOUR', '30') or 30))
REPLAY_DOWNLOAD_IP_PER_MINUTE = max(1, int(os.environ.get('GTN_REPLAY_DOWNLOAD_IP_PER_MINUTE', '5') or 5))
REPLAY_DOWNLOAD_IP_PER_HOUR = max(1, int(os.environ.get('GTN_REPLAY_DOWNLOAD_IP_PER_HOUR', '50') or 50))
REPLAY_DOWNLOAD_REPEAT_SECONDS = max(1, int(os.environ.get('GTN_REPLAY_DOWNLOAD_REPEAT_SECONDS', '30') or 30))
REPLAY_DOWNLOAD_MAX_BYTES = max(0, int(os.environ.get('GTN_REPLAY_DOWNLOAD_MAX_BYTES', str(20 * 1024 * 1024)) or 0))


# Keep these hooks as host adapters: match, AI, and compatibility callers wrap them.
_REPLAY_CAPTURE = ReplayCapture(
    project=lambda: globals().get('build_spectate_state'),
    match_metadata=lambda room: room_match_payload(room),
    record_public_history=lambda *args, **kwargs: append_ai_training_public_history(*args, **kwargs),
    capture_summary=lambda room: room_capture_summary(room),
    report_event=lambda kind, message: admin_event(kind, message),
    clock=lambda: time.time(),
    limits=ReplayLimits(
        max_actions=REPLAY_MAX_ACTIONS,
        max_state_bytes=REPLAY_MAX_STATE_BYTES,
        full_state_interval=REPLAY_FULL_STATE_INTERVAL,
    ),
)


def reset_room_replay(room):
    _REPLAY_CAPTURE.reset(room)


def record_room_replay_keyframe(room, label='state'):
    _REPLAY_CAPTURE.record_keyframe(room, label)


def ensure_room_replay_keyframe(room):
    _REPLAY_CAPTURE.ensure_keyframe(room, record_keyframe=record_room_replay_keyframe)


def record_room_replay_action(room, action_type, actor=None, payload=None, ai_decision=None):
    _REPLAY_CAPTURE.record_action(
        room, action_type, actor, payload, ai_decision, ensure_keyframe=ensure_room_replay_keyframe,
    )


def room_replay_data(room):
    return _REPLAY_CAPTURE.data(room)


def build_community_replay_snapshots(community_mods):
    snapshots = []
    for entry in community_mods or []:
        if not isinstance(entry, dict):
            continue
        sha256 = str(entry.get('sha256') or '').strip()
        public_url = str(entry.get('public_url') or '').strip()
        if not sha256 or not public_url:
            continue
        try:
            mod = load_community_mod(public_url, sha256)
            data = getattr(mod, 'community_data', None)
            if not isinstance(data, dict):
                data = fetch_json_from_public_url(public_url)
            manifest = data.get('manifest') if isinstance(data.get('manifest'), dict) else {}
            info = data.get('info') if isinstance(data.get('info'), dict) else {}
            snapshots.append({
                'sha256': sha256,
                'source': 'community',
                'public_url': public_url,
                'name': entry.get('name') or manifest.get('name') or info.get('name') or 'Community Mod',
                'author': manifest.get('author') or info.get('author') or '',
                'version': manifest.get('version') or info.get('version') or '',
                'json': data,
            })
        except Exception as exc:
            admin_event('error', f'community mod replay snapshot failed: {exc}', public_url=public_url, sha256=sha256)
            snapshots.append({
                'sha256': sha256,
                'source': 'community',
                'public_url': public_url,
                'name': entry.get('name') or 'Community Mod',
                'author': entry.get('author') or '',
                'version': entry.get('version') or '',
                'json': None,
                'snapshot_error': str(exc),
            })
    return snapshots


def _rate_limit_response(message='请求过于频繁，请稍后再试', *, retry_after=None):
    response = jsonify({'success': False, 'error': str(message), 'rate_limited': True})
    response.status_code = 429
    response.headers['Retry-After'] = str(max(1, int(retry_after or HTTP_RATE_WINDOW_SECONDS)))
    response.headers['Cache-Control'] = 'no-store'
    return response


def _direct_request_is_loopback():
    if request.headers.get('X-Forwarded-For'):
        return False
    try:
        return ipaddress.ip_address(str(request.remote_addr or '').split('%', 1)[0]).is_loopback
    except ValueError:
        return False


def _http_request_rate_limit(path):
    if request.method == 'OPTIONS':
        return None
    if app.testing and not app.config.get('GTN_TEST_HTTP_RATE_LIMITS', False):
        return None
    if (
        path.startswith('/static/')
        or path.startswith('/fonts/')
        or path.startswith('/socket.io')
        or path == '/favicon.ico'
    ):
        return None
    if path in {'/api/healthz', '/api/health/full'} and _direct_request_is_loopback():
        return None

    ip = _client_ip()
    checks = [
        ('http:server:all', HTTP_SERVER_LIMIT),
        (f'http:ip:{ip}:all', HTTP_GLOBAL_IP_LIMIT),
    ]
    user_id = session.get('user_id')
    if user_id:
        checks.append((f'http:user:{user_id}:all', HTTP_GLOBAL_USER_LIMIT))

    db_heavy = (
        path.startswith('/api/social/')
        or path.startswith('/api/feedback/')
        or path.startswith('/api/replays')
        or path.startswith('/api/story/')
    )
    if db_heavy:
        checks.append(('http:server:db', HTTP_DB_SERVER_LIMIT))
        checks.append((f'http:ip:{ip}:db', HTTP_DB_IP_LIMIT))
        if user_id:
            checks.append((f'http:user:{user_id}:db', HTTP_DB_USER_LIMIT))
    if path == '/api/social/unread':
        checks.append(('http:server:social-unread', HTTP_UNREAD_SERVER_LIMIT))
        checks.append((f'http:ip:{ip}:social-unread', HTTP_UNREAD_IP_LIMIT))
        if user_id:
            checks.append((f'http:user:{user_id}:social-unread', HTTP_UNREAD_USER_LIMIT))

    for key, limit in checks:
        if not rate_limiter(key, limit=limit, window=HTTP_RATE_WINDOW_SECONDS):
            return _rate_limit_response()
    return None


def _get_ip_ban_status_cached(ip):
    token = str(ip or 'unknown')
    if token == 'unknown':
        return {'banned': False}
    now = time.monotonic()
    with _IP_BAN_CACHE_LOCK:
        cached = _IP_BAN_CACHE.get(token)
        if cached and cached[0] > now:
            _IP_BAN_CACHE.move_to_end(token)
            return dict(cached[1])
        if cached:
            _IP_BAN_CACHE.pop(token, None)
    status = get_ip_ban_status(token)
    safe_status = dict(status or {'banned': False})
    with _IP_BAN_CACHE_LOCK:
        _IP_BAN_CACHE[token] = (now + _IP_BAN_CACHE_SECONDS, safe_status)
        _IP_BAN_CACHE.move_to_end(token)
        while len(_IP_BAN_CACHE) > _IP_BAN_CACHE_MAX_ENTRIES:
            _IP_BAN_CACHE.popitem(last=False)
    return dict(safe_status)


def _clear_ip_ban_status_cache(ip=None):
    with _IP_BAN_CACHE_LOCK:
        if ip is None:
            _IP_BAN_CACHE.clear()
        else:
            _IP_BAN_CACHE.pop(str(ip), None)


def _normalized_http_origin(value):
    try:
        parsed = urlsplit(str(value or '').strip())
    except ValueError:
        return ''
    if parsed.scheme.lower() not in {'http', 'https'} or not parsed.netloc:
        return ''
    if parsed.username is not None or parsed.password is not None:
        return ''
    host = (parsed.hostname or '').lower()
    try:
        port = parsed.port
    except ValueError:
        return ''
    default_port = 443 if parsed.scheme.lower() == 'https' else 80
    port_suffix = '' if port in (None, default_port) else f':{port}'
    return f'{parsed.scheme.lower()}://{host}{port_suffix}'


def _trusted_forwarded_request_origin():
    """Return the external origin supplied by a configured trusted proxy."""
    direct_ip = str(request.remote_addr or '').strip()
    if (
        GTN_TRUSTED_PROXY_HOPS <= 0
        or not direct_ip
        or not _ip_is_trusted_proxy(direct_ip)
    ):
        return ''
    forwarded = [
        token.strip().lower()
        for token in str(request.headers.get('X-Forwarded-Proto') or '').split(',')
        if token.strip()
    ]
    if len(forwarded) < GTN_TRUSTED_PROXY_HOPS:
        return ''
    scheme = forwarded[len(forwarded) - GTN_TRUSTED_PROXY_HOPS]
    if scheme not in {'http', 'https'}:
        return ''
    return _normalized_http_origin(f'{scheme}://{request.host}')


def _same_origin_mutation_allowed():
    if request.method not in {'POST', 'PUT', 'PATCH', 'DELETE'}:
        return True
    fetch_site = str(request.headers.get('Sec-Fetch-Site') or '').strip().lower()
    if fetch_site == 'cross-site':
        return False
    configured = str(os.environ.get('GTN_HTTP_ALLOWED_ORIGINS', '') or '')
    allowed = {
        _normalized_http_origin(value)
        for value in configured.split(',')
        if str(value or '').strip()
    }
    for value in (GTN_RELEASE_PUBLIC_URL, GTN_BETA_PUBLIC_URL):
        normalized = _normalized_http_origin(value)
        if normalized:
            allowed.add(normalized)
    allowed.add(_normalized_http_origin(request.host_url))
    allowed.add(_trusted_forwarded_request_origin())
    allowed.discard('')
    origin = str(request.headers.get('Origin') or '').strip()
    if origin:
        return _normalized_http_origin(origin) in allowed
    referer = str(request.headers.get('Referer') or '').strip()
    if referer:
        return _normalized_http_origin(referer) in allowed
    return True


@app.before_request
def begin_request_activity_scope():
    """事件循环归因：HTTP 请求也打上标签（静态资源由 nginx 直出，不走这里）。"""
    try:
        scope = activity_scope(f'http:{request.method} {request.path}')
        scope.__enter__()
        g._gtn_activity_scope = scope
    except Exception:
        g._gtn_activity_scope = None


@app.teardown_request
def end_request_activity_scope(_exc=None):
    scope = getattr(g, '_gtn_activity_scope', None)
    if scope is not None:
        g._gtn_activity_scope = None
        try:
            scope.__exit__(None, None, None)
        except Exception:
            pass


@app.before_request
def protect_admin_api():
    path = request.path.rstrip('/')
    if not _same_origin_mutation_allowed():
        response = jsonify({'success': False, 'error': 'cross-site request rejected'})
        response.status_code = 403
        response.headers['Cache-Control'] = 'no-store'
        return response
    rate_error = _http_request_rate_limit(path)
    if rate_error is not None:
        return rate_error
    if path.startswith('/api/admin/'):
        g._admin_api_started = time.perf_counter()
        g._admin_api_timing_logged = False
    admin_surface = (
        path.startswith('/api/admin/')
        or path.startswith('/api/adminconsole/')
        or path.startswith('/api/feedback/handling/')
        or path in {'/admin', '/adminpage', '/admin-stats', '/adminconsole', '/feedback/handling-pane', '/handling'}
    )
    if DB_AVAILABLE and not admin_surface and not path.startswith('/static/') and not path.startswith('/fonts/') and path != '/favicon.ico':
        try:
            ip_status = _get_ip_ban_status_cached(_client_ip())
        except Exception as exc:
            admin_event('error', f'ip ban check failed: {exc}')
            ip_status = {'banned': False}
        if ip_status.get('banned'):
            reason = ip_status.get('reason') or 'IP 已被封禁'
            remaining = ip_status.get('remaining_seconds')
            suffix = '永久' if ip_status.get('permanent') else f'剩余{format_duration_zh(remaining)}'
            if path.startswith('/api/') or request.headers.get('Accept', '').find('application/json') >= 0:
                return jsonify({'success': False, 'error': f'IP 已被封禁（{suffix}）：{reason}', 'ip_banned': True}), 403
            return (f'IP 已被封禁（{suffix}）：{reason}', 403, {'Content-Type': 'text/plain; charset=utf-8'})
    public_paths = {'/api/admin/login', '/api/admin/me'}
    if path.startswith('/api/admin/') and path not in public_paths and not is_admin_authenticated():
        return admin_unauthorized()
    if (
        path.startswith('/api/admin/')
        and path != '/api/admin/login'
        and request.method in {'POST', 'PUT', 'PATCH', 'DELETE'}
        and not admin_csrf_valid()
    ):
        return jsonify({'success': False, 'error': 'csrf validation failed'}), 403
    console_public_paths = {'/api/adminconsole/login', '/api/adminconsole/me'}
    if path.startswith('/api/adminconsole/') and path not in console_public_paths and not is_admin_console_authenticated():
        return admin_unauthorized()
    if path.startswith('/api/feedback/handling/') and not is_feedback_handling_authenticated():
        return feedback_handling_unauthorized()
    if (
        path.startswith('/api/feedback/handling/')
        and request.method in {'POST', 'PUT', 'PATCH', 'DELETE'}
        and not feedback_handling_csrf_valid()
    ):
        return jsonify({'success': False, 'error': 'csrf validation failed'}), 403


@app.after_request
def log_slow_admin_api(response):
    try:
        path = request.path.rstrip('/')
        if path.startswith('/api/admin/') and not getattr(g, '_admin_api_timing_logged', False):
            started = getattr(g, '_admin_api_started', None)
            if started is not None:
                elapsed = (time.perf_counter() - started) * 1000
                if elapsed >= _ADMIN_API_SLOW_MS:
                    log_admin_api_timing(
                        path,
                        elapsed,
                        status=response.status_code,
                        query_count=len(request.args or {}),
                    )
    except Exception:
        pass
    response.headers['X-Content-Type-Options'] = 'nosniff'
    response.headers['X-Frame-Options'] = 'SAMEORIGIN'
    response.headers['Referrer-Policy'] = 'strict-origin-when-cross-origin'
    response.headers['Permissions-Policy'] = 'camera=(), microphone=(), geolocation=(), payment=(), usb=()'
    response.headers['Content-Security-Policy'] = (
        f"default-src 'self'; base-uri 'self'; object-src 'none'; frame-ancestors 'self'; "
        f"form-action 'self'; script-src 'self' 'wasm-unsafe-eval' 'nonce-{_request_csp_nonce()}'; script-src-attr 'none'; "
        f"style-src-elem 'self' 'nonce-{_request_csp_nonce()}'; style-src-attr 'unsafe-inline'; "
        "img-src 'self' data: blob:; font-src 'self' data:; connect-src 'self'; "
        "frame-src 'self'; media-src 'self' data: blob:; worker-src 'self' blob:"
    )
    # BREACH 缓解：动态 HTML / JSON 不压缩；独立静态资源可在 nginx 开启 gzip。
    dynamic_response = request.path.startswith('/api/') or not request.path.startswith(('/static/', '/fonts/', '/mods/'))
    if dynamic_response and not response.headers.get('Content-Encoding'):
        response.headers['Content-Encoding'] = 'identity'
    if request.is_secure or str(request.headers.get('X-Forwarded-Proto') or '').lower() == 'https':
        response.headers['Strict-Transport-Security'] = 'max-age=31536000; includeSubDomains'
    return response


# Resolve host policies at their original use sites, including compatibility hooks.
_ROOM_PORTS = RoomPorts(
    filter_content=lambda ids, mode: apply_runtime_content_filter(
        BUILTIN_SETUP_CARD_IDS if ids is None else ids, mode,
    ),
    chat_cache_limit=lambda: CHAT_CACHE_LIMIT,
    action_turn_seconds=lambda: ACTION_TURN_SECONDS,
    wall_now=lambda: time.time(),
    reset_replay=lambda room: reset_room_replay(room),
    reconnect_timeouts=lambda: RECONNECT_TIMEOUT_SEQUENCE,
    get_live_profile=lambda sid: players.get(sid),
    lookup_live_profile=lambda sid: (True, players[sid]) if sid in players else (False, None),
    build_profile=lambda source, **fields: make_room_player_profile(source, **fields),
)
# Compatibility fixtures construct this same class with the original arguments.
GameRoom.default_ports = _ROOM_PORTS


def room_player_session_is_current(room, sid):
    """Return whether this live sid still belongs to this exact room."""
    player = players.get(sid)
    if room is None or not player:
        return False
    room_id = getattr(room, 'room_id', None)
    current_room_id = player.get('room_id')
    return (
        current_room_id is not None
        and str(current_room_id) == str(room_id)
        and sid in (getattr(room, 'player_sids', []) or [])
    )


def room_spectator_session_is_current(room, sid):
    """Return whether this live sid is still spectating this exact room."""
    player = players.get(sid)
    if room is None or not player:
        return False
    room_id = getattr(room, 'room_id', None)
    spectating_room = player.get('spectating_room')
    return (
        spectating_room is not None
        and str(spectating_room) == str(room_id)
        and player.get('status') == 'spectating'
        and sid in (getattr(room, 'spectators', []) or [])
    )


def repair_stale_spectator_state_locked(sid):
    """Return a stale spectator session to the lobby.

    Callers must hold ``_lock``. A valid room participant is never repaired
    here, even if its public status was corrupted.
    """
    player = players.get(sid)
    if not player or player.get('status') != 'spectating':
        return False
    spectating_room_id = player.get('spectating_room')
    spectating_room = rooms.get(spectating_room_id)
    if (
        spectating_room is not None
        and sid in (getattr(spectating_room, 'spectators', []) or [])
    ):
        return False
    active_room_id = player.get('room_id')
    active_room = rooms.get(active_room_id)
    if (
        active_room is not None
        and sid in (getattr(active_room, 'player_sids', []) or [])
    ):
        return False
    player['room_id'] = None
    player['spectating_room'] = None
    player['spectate_perspective'] = 0
    player['status'] = 'lobby'
    admin_event(
        'player',
        f'repaired stale spectator state room={spectating_room_id}',
        sid=sid,
        room_id=spectating_room_id,
    )
    return True


def room_event_context(room):
    payload = {
        'room_id': getattr(room, 'room_id', None),
        'match_key': room_match_key(room),
    }
    payload.update(room_match_payload(room))
    return payload


def room_mod_payload(room):
    first = dict(getattr(room, 'match_mod_profile', {}) or {})
    if not first:
        for psid in getattr(room, 'player_sids', []) or []:
            if psid in players:
                first = players[psid]
                break
            profile = room_player_profile(room, psid)
            if profile and profile.get('nickname') not in ('?', ''):
                first = profile
                break
    if not first:
        return room_match_payload(room)
    payload = {
        'disabled_mods': list(first.get('disabled_mods', [])),
        'mods_hash': first.get('mods_hash', ''),
        'loadout_hash': first.get('loadout_hash', '') or first.get('mods_hash', ''),
        'v2_loadout_hash': first.get('v2_loadout_hash', ''),
        'v2_load_order': list(first.get('v2_load_order', [])),
        'mods_list': list(first.get('mods_list', [])),
        'entertainment_mods': list(first.get('entertainment_mods', [])),
        'mod_source': first.get('mod_source', 'official'),
        'community_mod_url': first.get('community_mod_url', ''),
        'community_mod_hash': first.get('community_mod_hash', ''),
        'community_mod_name': first.get('community_mod_name', ''),
        'community_mods': list(first.get('community_mods', [])),
        'beta_mode': bool(getattr(room, 'beta_mode', False)),
    }
    payload.update(room_match_payload(room))
    return payload


def apply_v2_loadout_to_engine(engine, player_meta=None, runtime_mode=None):
    player_meta = player_meta or {}
    engine.v2_loadout = player_meta.get('v2_loadout')
    registries = {}
    v2_loadout = engine.v2_loadout
    if v2_loadout is not None:
        registries = getattr(v2_loadout, 'registries', {}) or {}
    event_hooks = list(getattr(v2_loadout, 'event_hooks', []) or []) if v2_loadout is not None else []
    disabled_mod_files = runtime_disabled_content(runtime_mode)['mods']
    disabled_mod_ids = set()
    if disabled_mod_files:
        for mod in load_all_mods():
            if mod.filename not in disabled_mod_files:
                continue
            manifest = getattr(mod, 'manifest', None)
            disabled_mod_ids.add(str(getattr(manifest, 'id', '') or '').strip())
        event_hooks = [hook for hook in event_hooks if str(hook.get('_mod_id') or '') not in disabled_mod_ids]
    def enabled_registry(source):
        return {
            key: value for key, value in dict(source or {}).items()
            if str((value or {}).get('_mod_id') or '') not in disabled_mod_ids
        }
    engine.v2_ui_components = enabled_registry(player_meta.get('v2_ui_components') or {})
    engine.v2_tag_defs = enabled_registry(registries.get('tags') or {})
    engine.v2_status_defs = enabled_registry(registries.get('statuses') or {})
    engine.v2_opening_event_defs = enabled_registry(registries.get('opening_events') or {})
    engine.v2_event_hooks = event_hooks


def v2_registry_payload(v2_loadout):
    registries = getattr(v2_loadout, 'registries', {}) if v2_loadout is not None else {}
    return {
        'custom_tags': list((registries.get('tags') or {}).values()),
        'custom_statuses': list((registries.get('statuses') or {}).values()),
        'custom_opening_events': list((registries.get('opening_events') or {}).values()),
    }


def v2_opening_event_payload(resource):
    if not isinstance(resource, dict):
        return None
    event_id = str(resource.get('id') or '').strip()
    if not event_id:
        return None
    name_cn = str(resource.get('name_cn') or resource.get('name') or event_id)
    name_en = str(resource.get('name_en') or resource.get('name') or name_cn)
    desc_cn = str(resource.get('description_cn') or resource.get('description') or resource.get('desc_cn') or resource.get('desc') or '')
    desc_en = str(resource.get('description_en') or resource.get('desc_en') or desc_cn)
    name_i18n = resource.get('name_i18n') if isinstance(resource.get('name_i18n'), dict) else {'zh': name_cn, 'en': name_en}
    desc_i18n = resource.get('description_i18n') if isinstance(resource.get('description_i18n'), dict) else {'zh': desc_cn, 'en': desc_en}
    try:
        position = int(resource.get('position', 2))
    except Exception:
        position = 2
    return {
        'id': event_id,
        'name': name_cn,
        'name_cn': name_cn,
        'name_en': name_en,
        'name_i18n': name_i18n,
        'desc': desc_cn,
        'description': desc_cn,
        'desc_cn': desc_cn,
        'desc_en': desc_en,
        'desc_i18n': desc_i18n,
        'position': position,
        'weight': resource.get('weight', 1),
        'v2': True,
    }


def emit_room_game_phase(room, sid, phase, **extra):
    if sid in (getattr(room, 'player_sids', []) or []) and not room_player_session_is_current(room, sid):
        return False
    payload = {
        'phase': phase,
        'mode': room.mode,
        'room_id': room.room_id,
        'match_key': room_match_key(room),
    }
    payload.update(room_match_payload(room))
    payload.update(instance_payload())
    payload.update(room_mod_payload(room))
    payload.update(extra)
    socketio.emit('game_phase', payload, room=sid)
    return True


def build_choice_request_payload(source):
    source = source or {}
    payload = {
        'choice_type': source.get('choice_type', ''),
        'card': source.get('card', {}),
        'choice_params': source.get('choice_params', {}),
        'target_player_id': source.get('target_player_id'),
    }
    for key in (
        'hand_cards', 'deck_cards', 'discard_cards', 'exile_cards',
        'equipment_cards', 'top_cards', 'max_replace', 'message',
    ):
        value = source.get(key)
        if value is not None and value != [] and value != '':
            payload[key] = value
    return payload


def emit_pending_choice_request(room):
    pending = getattr(getattr(room, 'engine', None), 'pending_choice', None)
    if not pending or getattr(room.engine, 'game_over', False):
        return
    try:
        pidx = int(pending.get('player_id', -1))
    except Exception:
        return
    if pidx < 0 or pidx >= len(getattr(room, 'player_sids', []) or []):
        return
    sid = room.player_sids[pidx]
    if room_player_session_is_current(room, sid):
        payload = build_choice_request_payload(pending)
        payload.update(room_event_context(room))
        socketio.emit('choice_request', payload, room=sid)


from gtn.application.room_disconnect import (
    RoomDisconnect,
    _room_player_dead,
    _mark_player_defeated_state,
    _room_blocking_player_sids,
    _room_all_blocking_players_disconnected,
    _room_has_blocking_disconnect,
    _counter_card_responder_id,
    _clear_engine_turn_card_tracking,
    _force_player_death_ignoring_saves,
    _force_2v2_disconnect_death,
    _clear_room_pending_on_forfeit,
    _cancel_room_reconnect_timers,
    _room_team_for_player,
    _room_disconnected_teams,
    _set_room_draw,
    _finish_room_by_health_tiebreak,
    _finish_room_by_forfeit,
)


_room_disconnect = RoomDisconnect(
    wall_now=lambda: time.time(),
    get_player_nickname=lambda: room_player_nickname,
    default_timeout_seconds=lambda: RECONNECT_TIMEOUT_SECONDS,
    get_online_player_indices=lambda: _online_room_player_indices,
    get_pending_response_responders=lambda: _pending_response_responder_ids,
    get_admin_event=lambda: admin_event,
    get_clear_mulligan_pause=lambda: _clear_mulligan_deadline_pause,
    get_record_replay_keyframe=lambda: record_room_replay_keyframe,
)
_resolve_pending_response_for_disconnect = _room_disconnect._resolve_pending_response_for_disconnect
_resolve_pending_ally_request_for_disconnect = _room_disconnect._resolve_pending_ally_request_for_disconnect
_resolve_disconnect_blockers = _room_disconnect._resolve_disconnect_blockers
_apply_pregame_disconnect_timeout_deaths = _room_disconnect._apply_pregame_disconnect_timeout_deaths
_disconnect_info_timeout = _room_disconnect._disconnect_info_timeout
_room_timed_out_disconnected_teams = _room_disconnect._room_timed_out_disconnected_teams
_room_disconnect_state_payload = _room_disconnect._room_disconnect_state_payload


def _player_matches_room_participant(room, nickname):
    if not nickname:
        return False
    for psid in room.player_sids:
        if room_player_nickname(room, psid, '') == nickname:
            return True
    for name in getattr(room.engine, 'player_names', []) or []:
        if name == nickname:
            return True
    return False


def _find_disconnected_sid_for_player(room, player):
    """Find a disconnected room slot that belongs to this freshly connected player."""
    if not room or not player:
        return None
    player_user_id = player.get('user_id')
    player_account_id = str(player.get('account_player_id') or '')
    player_name_key = normalize_username_key(player.get('nickname', ''))
    for old_sid, dc_info in list(getattr(room, 'disconnected_players', {}).items()):
        if player_user_id and dc_info.get('user_id') == player_user_id:
            return old_sid
        if player_account_id and player_account_id == str(dc_info.get('account_player_id') or ''):
            return old_sid
        if player_name_key and player_name_key == normalize_username_key(dc_info.get('nickname', '')):
            return old_sid
    for old_sid, profile in list(getattr(room, 'player_profiles', {}).items()):
        if not _profile_slot_is_reconnectable(room, old_sid, profile):
            continue
        if player_user_id and profile.get('user_id') == player_user_id:
            admin_event('player', f'reconnect matched by room profile user_id room={getattr(room, "room_id", "?")}', sid=old_sid)
            return old_sid
        if player_account_id and player_account_id == str(profile.get('account_player_id') or ''):
            admin_event('player', f'reconnect matched by room profile account_id room={getattr(room, "room_id", "?")}', sid=old_sid)
            return old_sid
        if player_name_key and player_name_key == normalize_username_key(profile.get('nickname', '')):
            admin_event('player', f'reconnect matched by room profile nickname room={getattr(room, "room_id", "?")}', sid=old_sid)
            return old_sid
    return None


def _online_room_player_indices(room):
    online = set()
    for idx, psid in enumerate(getattr(room, 'player_sids', []) or []):
        if psid in players:
            online.add(idx)
    return online


def _start_reconnect_timer_for_disconnected_player(room, old_sid, notify=True):
    if room is None or old_sid not in getattr(room, 'disconnected_players', {}):
        return False
    dc_info = room.disconnected_players.get(old_sid) or {}
    try:
        pidx = int(dc_info.get('player_index', -1))
    except Exception:
        pidx = -1
    if pidx < 0:
        return False
    if getattr(room, 'mode', None) == '2v2' and _room_player_dead(room, pidx):
        return False
    if old_sid in getattr(room, 'reconnect_timers', {}):
        return False
    if 'reconnect_timeout' not in dc_info:
        attempt, timeout = room.allocate_reconnect_timeout(pidx)
        dc_info['disconnect_attempt'] = attempt
        dc_info['reconnect_timeout'] = timeout
    timeout = _disconnect_info_timeout(dc_info)
    dc_info['disconnect_time'] = time.time()
    room.disconnected_players[old_sid] = dict(dc_info)
    timer = threading.Timer(timeout, reconnect_timeout, args=[room.room_id, old_sid])
    room.reconnect_timers[old_sid] = timer
    timer.daemon = True
    timer.start()
    if notify and timeout > 0:
        nickname = dc_info.get('nickname') or room_player_nickname(room, old_sid, f'P{pidx + 1}')
        for other_sid in getattr(room, 'player_sids', []) or []:
            if other_sid != old_sid and room_player_session_is_current(room, other_sid):
                try:
                    socketio.emit('opponent_disconnected', {
                        'reconnect_timeout': int(timeout),
                        'disconnect_attempt': int(dc_info.get('disconnect_attempt', 1) or 1),
                        'wait_forever': False,
                        'opponent_nickname': nickname,
                        **room_event_context(room),
                    }, room=other_sid)
                except Exception as exc:
                    admin_event('error', f'revive reconnect timer notify failed: {exc}', room_id=getattr(room, 'room_id', None))
    return True


def _sync_disconnected_revived_players(room):
    """If a dead disconnected 2v2 player is revived, make the slot blocking again."""
    if room is None or getattr(room, 'mode', None) != '2v2':
        return False
    changed = False
    timeout_defeated = getattr(room, 'disconnect_timeout_defeated', set())
    for old_sid, dc_info in list((getattr(room, 'disconnected_players', {}) or {}).items()):
        try:
            pidx = int(dc_info.get('player_index', -1))
        except Exception:
            pidx = -1
        if pidx < 0 or _room_player_dead(room, pidx):
            continue
        if pidx in timeout_defeated:
            timeout_defeated.discard(pidx)
            changed = True
        if _start_reconnect_timer_for_disconnected_player(room, old_sid, notify=True):
            admin_event('player', f'room {getattr(room, "room_id", "?")} revived disconnected player starts reconnect timer p{pidx + 1}', room_id=getattr(room, 'room_id', None))
            changed = True
    room.disconnect_timeout_defeated = timeout_defeated
    return changed


def _display_width(s):
    w = 0
    for ch in s:
        if ('\u4e00' <= ch <= '\u9fff' or '\u3040' <= ch <= '\u30ff' or
                '\uac00' <= ch <= '\ud7af' or '\uff00' <= ch <= '\uffef' or
                '\u2000' <= ch <= '\u206f'):
            w += 2
        else:
            w += 1
    return w


def sanitize_nickname(raw):
    name = re.sub(r'[\x00-\x1f\x7f-\x9f]', '', raw)
    name = re.sub(r'[\u3000\s]+', '', name)
    name = re.sub(r'[^\w\u4e00-\u9fff\u3040-\u30ff\uac00-\ud7af\-]', '', name)
    return name.strip()


def _trim_display_width(text, limit):
    if limit <= 0:
        return ''
    out = []
    width = 0
    for ch in str(text or ''):
        ch_width = _display_width(ch)
        if width + ch_width > limit:
            break
        out.append(ch)
        width += ch_width
    return ''.join(out)


CHAT_VIOLATION_WINDOW_SECONDS = 600
CHAT_VIOLATION_WARN_LIMIT = 3
CHAT_VIOLATION_MUTE_LIMIT = 5
CHAT_VIOLATION_MUTE_SECONDS = 300
_CHAT_VIOLATION_LOCK = threading.Lock()
_CHAT_VIOLATION_EVENTS = {}
_CHAT_VIOLATION_MAX_KEYS = 5000


_chat_input = ChatInputRuntime(ChatInputPorts(
    display_width=lambda: _display_width,
    trim_display_width=lambda: _trim_display_width,
    display_width_limit=lambda: CHAT_DISPLAY_WIDTH_LIMIT,
    exempt_names=lambda: CHAT_EXEMPT_NAMES,
    is_limit_exempt=lambda: is_chat_limit_exempt,
    rate_key=lambda: chat_rate_key,
    rate_buckets=lambda: LOBBY_CHAT_RATE,
    new_rate_bucket=lambda: deque(),
    rate_window_seconds=lambda: CHAT_RATE_WINDOW_SECONDS,
    rate_limit=lambda: CHAT_RATE_LIMIT,
    db_available=lambda: DB_AVAILABLE,
    get_user_role_profile=lambda: get_user_role_profile,
    validate_str=lambda: validate_str,
    normalize_chat_text=lambda: normalize_chat_text,
    check_message_risk=lambda: check_message_risk,
    normalize_message=lambda: normalize_message,
    now=lambda: time.time(),
    violation_lock=lambda: _CHAT_VIOLATION_LOCK,
    violation_events=lambda: _CHAT_VIOLATION_EVENTS,
    violation_window_seconds=lambda: CHAT_VIOLATION_WINDOW_SECONDS,
    violation_max_keys=lambda: _CHAT_VIOLATION_MAX_KEYS,
    violation_mute_limit=lambda: CHAT_VIOLATION_MUTE_LIMIT,
    violation_mute_seconds=lambda: CHAT_VIOLATION_MUTE_SECONDS,
    violation_warn_limit=lambda: CHAT_VIOLATION_WARN_LIMIT,
    set_user_mute=lambda: set_user_mute,
    admin_event=lambda: admin_event,
))

normalize_chat_text = _chat_input.normalize_chat_text
is_chat_limit_exempt = _chat_input.is_chat_limit_exempt
chat_rate_key = _chat_input.chat_rate_key
check_chat_rate_locked = _chat_input.check_chat_rate_locked
chat_mute_key = _chat_input.chat_mute_key
_chat_exempt_from_user_id = _chat_input._chat_exempt_from_user_id
_validate_chat_text_for_sender = _chat_input._validate_chat_text_for_sender
record_chat_violation = _chat_input.record_chat_violation


def _public_feedback_mute_error(user_id, message=''):
    muted, mute_info = is_user_muted_db(user_id)
    if not muted:
        return None
    remaining = 0
    try:
        until_dt = datetime.fromisoformat(str(mute_info.get('muted_until') or '').replace('Z', '+00:00'))
        remaining = max(0, int((until_dt - datetime.now(timezone.utc)).total_seconds()))
    except Exception:
        remaining = 0
    return jsonify({
        'success': False,
        **muted_error_payload(remaining, message=message),
    }), 403


def _validate_public_feedback_content(
    user_id,
    user,
    raw_text,
    *,
    maximum,
    label='内容',
    allow_newlines=True,
):
    if not isinstance(raw_text, str):
        raise public_feedback.PublicFeedbackError('INVALID_CONTENT', f'{label}格式无效')
    if allow_newlines:
        text = re.sub(r'[\x00-\x08\x0b\x0c\x0e-\x1f\x7f-\x9f]', '', raw_text)
    else:
        text = re.sub(r'[\x00-\x08\x0b\x0c\x0e-\x1f\x7f-\x9f\r\n\t]+', ' ', raw_text)
    text = text.strip()
    if not text or len(text) > maximum:
        raise public_feedback.PublicFeedbackError(
            'INVALID_CONTENT',
            f'{label}长度必须为1-{maximum}个字符',
        )
    exempt = bool(_chat_exempt_from_user_id(user_id))
    risk = check_message_risk(text)
    risk_level = int(risk.get('risk_level') or 0)
    risk_action = str(risk.get('action') or '')
    if risk_action == 'reject_mute' or risk_level >= 4:
        try:
            set_user_mute(user_id, user or '', 300, 'severe public feedback risk', 'system')
        except Exception as exc:
            admin_event('error', f'failed to persist severe public feedback mute: {exc}')
        raise public_feedback.PublicFeedbackError(
            'RISK_REJECTED',
            '消息包含高风险内容，已被拦截并临时禁言',
            403,
        )
    if risk_action == 'mask_flag' or risk_level >= 3:
        text = risk.get('sanitized_text') or text
    return text, risk.get('normalized_message') or normalize_message(text), risk_level


def _public_feedback_error_response(exc):
    return jsonify({
        'success': False,
        'error': exc.message if hasattr(exc, 'message') else str(exc),
        'code': getattr(exc, 'code', 'PUBLIC_FEEDBACK_ERROR'),
    }), int(getattr(exc, 'status', 400) or 400)


def _online_lobby_mention_candidates(beta_mode=False):
    items = []
    seen = set()

    def append_candidate(*, sid='', user_id=None, nickname='', player_id=''):
        name = str(nickname or '').strip()
        if not name:
            return
        identity = (
            f'user:{user_id}' if user_id not in (None, '')
            else f'name:{normalize_username_key(name)}'
        )
        if identity in seen:
            return
        seen.add(identity)
        items.append({
            'sid': sid,
            'user_id': user_id,
            'nickname': name,
            'player_id': str(player_id or ''),
            'key': normalize_username_key(name),
        })

    for target_sid, target in players.items():
        # 休闲花园（status='minigame'）里的人也在这条大厅聊天里，同样要能被 @ 到，
        # 否则 @ 不出来（服务端识别不到 → 客户端不给变蓝）。
        if target.get('status') not in {'lobby', 'spectating', 'minigame'}:
            continue
        if bool(target.get('beta_mode', False)) != bool(beta_mode):
            continue
        append_candidate(
            sid=target_sid,
            user_id=target.get('user_id'),
            nickname=target.get('nickname'),
            player_id=target.get('player_id'),
        )
    for presence in _active_story_presences(beta_mode):
        append_candidate(
            sid=f"story:{presence.get('user_id')}",
            user_id=presence.get('user_id'),
            nickname=presence.get('nickname'),
            player_id=presence.get('account_player_id'),
        )
    return items


def _extract_lobby_mentions(text, beta_mode=False):
    mentions = []
    if not text or '@' not in text:
        return mentions
    candidates = _online_lobby_mention_candidates(beta_mode)
    seen = set()
    for candidate in candidates:
        names = [candidate.get('nickname') or '', candidate.get('player_id') or '']
        for raw_name in names:
            token = str(raw_name or '').strip()
            if not token:
                continue
            pattern = re.compile(r'(?<!\S)@' + re.escape(token) + r'(?![\w\u4e00-\u9fff\u3040-\u30ff\uac00-\ud7af-])', re.IGNORECASE)
            if not pattern.search(text):
                continue
            key = candidate.get('user_id') or candidate.get('sid') or candidate.get('nickname')
            if key in seen:
                continue
            seen.add(key)
            mentions.append({
                'sid': candidate.get('sid'),
                'user_id': candidate.get('user_id'),
                'nickname': candidate.get('nickname'),
                'player_id': candidate.get('player_id'),
            })
            break
    return mentions


def _social_unread_counts_cached(user_id, *, force=False):
    key = str(user_id or '')
    if not key:
        return {}, '账号不存在'
    now = time.monotonic()
    if not force:
        with _SOCIAL_UNREAD_CACHE_LOCK:
            cached = _SOCIAL_UNREAD_CACHE.get(key)
            if cached and cached[0] > now:
                _SOCIAL_UNREAD_CACHE.move_to_end(key)
                return dict(cached[1]), None
            if cached:
                _SOCIAL_UNREAD_CACHE.pop(key, None)
    data, error = social_unread_counts(user_id)
    if error:
        return data, error
    safe_data = dict(data or {})
    with _SOCIAL_UNREAD_CACHE_LOCK:
        _SOCIAL_UNREAD_CACHE[key] = (now + _SOCIAL_UNREAD_CACHE_SECONDS, safe_data)
        _SOCIAL_UNREAD_CACHE.move_to_end(key)
        while len(_SOCIAL_UNREAD_CACHE) > _SOCIAL_UNREAD_CACHE_MAX_ENTRIES:
            _SOCIAL_UNREAD_CACHE.popitem(last=False)
    return dict(safe_data), None


def _emit_dm_update_for_user(user_id):
    if not user_id:
        return
    try:
        counts, error = _social_unread_counts_cached(user_id, force=True) if DB_AVAILABLE else ({}, None)
        if error:
            return
    except Exception as exc:
        try:
            admin_event('error', f'failed to load social unread counts user_id={user_id}: {exc}')
        except Exception:
            print(f'[social] failed to load unread counts user_id={user_id}: {exc}', flush=True)
        return
    payload = {
        'unread_count': int((counts or {}).get('dm_unread_count') or 0),
        'dm_unread_count': int((counts or {}).get('dm_unread_count') or 0),
        'friend_unread_count': int((counts or {}).get('friend_unread_count') or 0),
    }
    for target_sid, target in list(players.items()):
        if str(target.get('user_id') or '') == str(user_id or ''):
            try:
                socketio.emit('dm_update', payload, room=target_sid)
            except Exception as exc:
                print(f'[social] failed to emit unread update sid={target_sid}: {exc}', flush=True)


def _pop_social_notify_user_ids(result):
    if not isinstance(result, dict):
        return []
    raw_ids = result.pop('_notify_user_ids', [])
    notify_ids = []
    for value in raw_ids if isinstance(raw_ids, (list, tuple, set)) else []:
        try:
            notify_ids.append(int(value))
        except (TypeError, ValueError):
            continue
    return list(dict.fromkeys(notify_ids))


def _set_admin_game_chat_sequence(value):
    global ADMIN_GAME_CHAT_SEQUENCE
    ADMIN_GAME_CHAT_SEQUENCE = value


_chat_history = ChatHistoryRuntime(ChatHistoryPorts(
    lobby_cache=lambda: LOBBY_CHAT_CACHE,
    lobby_sequence=lambda: LOBBY_CHAT_SEQUENCE,
    admin_cache=lambda: ADMIN_GAME_CHAT_CACHE,
    admin_sequence=lambda: ADMIN_GAME_CHAT_SEQUENCE,
    set_admin_sequence=_set_admin_game_chat_sequence,
    players=lambda: players,
    mention_candidates=lambda beta_mode: _online_lobby_mention_candidates(beta_mode),
    refresh_legacy_identity=lambda item: refresh_chat_special_fields(item),
    cache_limit=lambda: CHAT_CACHE_LIMIT,
    idle_separator_seconds=lambda: CHAT_IDLE_SEPARATOR_SECONDS,
    now=lambda: time.time(),
))

_lobby_chat_cache_locked = _chat_history._lobby_chat_cache_locked
_lobby_chat_next_id_locked = _chat_history._lobby_chat_next_id_locked
_lobby_chat_recent_locked = _chat_history._lobby_chat_recent_locked
_lobby_chat_history_payload_locked = _chat_history._lobby_chat_history_payload_locked
_chat_item_ts = _chat_history._chat_item_ts
restore_lobby_chat_item_locked = _chat_history.restore_lobby_chat_item_locked
lobby_chat_would_fold_locked = _chat_history.lobby_chat_would_fold_locked
append_lobby_chat_locked = _chat_history.append_lobby_chat_locked
update_lobby_chat_message_id_locked = _chat_history.update_lobby_chat_message_id_locked
lobby_chat_history_payloads_locked = _chat_history.lobby_chat_history_payloads_locked
append_admin_game_chat_locked = _chat_history.append_admin_game_chat_locked
admin_game_chat_recent_locked = _chat_history.admin_game_chat_recent_locked
append_room_chat_locked = _chat_history.append_room_chat_locked


def load_persisted_lobby_chat_cache():
    if not DB_AVAILABLE:
        return
    try:
        loaded_counts = {}
        with _lock:
            for beta_mode in (False, True):
                key = _lobby_chat_scope_key(beta_mode)
                cache = _lobby_chat_cache_locked(beta_mode)
                cache.clear()
                max_id = 0
                for item in list_lobby_chat_entries(beta_mode=beta_mode, limit=CHAT_CACHE_LIMIT):
                    if not isinstance(item, dict) or item.get('type') != 'chat':
                        continue
                    restore_lobby_chat_item_locked(item, beta_mode)
                    try:
                        max_id = max(max_id, int(item.get('id') or 0))
                    except (TypeError, ValueError):
                        pass
                LOBBY_CHAT_SEQUENCE[key] = max(int(LOBBY_CHAT_SEQUENCE.get(key) or 0), max_id)
                loaded_counts[key] = len(cache)
        print(f"[startup] restored lobby chat cache: {loaded_counts}", flush=True)
    except Exception as exc:
        print(f"[startup] restore lobby chat cache failed: {type(exc).__name__}: {exc}", flush=True)
        try:
            admin_event('error', f'restore lobby chat cache failed: {exc}')
        except Exception:
            pass


def emit_lobby_chat_history_payloads(payloads):
    for sid, payload in payloads or []:
        socketio.emit('lobby_chat_history', payload, room=sid)


def console_chat_payload(text):
    return {
        'nickname': ADMIN_PLAYER_DISPLAY_NAME,
        'text': text,
        'is_spectator': False,
        'is_admin_player': True,
        'is_special_player': True,
        'special_role': 'console',
        'special_role_color': 'admin',
        'special_role_sort': 0,
        'console_player': True,
        'sender_role': 'admin',
        'chat_channel': 'public',
    }


def get_special_player_profile(raw):
    # Legacy secret-nickname login has been removed. Special display is now tied
    # to registered account usernames through get_special_account_profile().
    return None


def get_special_account_profile(username):
    if DB_AVAILABLE:
        try:
            profile = get_user_role_profile(username)
            if profile:
                return profile
        except Exception as exc:
            admin_event('error', f'failed to load account identity for {username}: {exc}')
    lower = str(username or '').strip().lower()
    for profile in SPECIAL_ACCOUNT_PROFILES:
        if lower == profile['display_name'].lower():
            return profile
    return None


def reputation_public_payload(user_id):
    if not DB_AVAILABLE or not user_id:
        return None
    try:
        reputation = account_integrity.get_reputation_profile(int(user_id))
    except Exception as exc:
        admin_event('error', f'failed to load reputation for story identity {user_id}: {exc}')
        return None
    if not isinstance(reputation, dict):
        return None
    payload = {key: reputation.get(key) for key in ('level', 'label', 'linked_gr_band')}
    payload['newcomer'] = {'is_newcomer': bool((reputation.get('newcomer') or {}).get('is_newcomer'))}
    return payload


def special_public_fields(player_or_profile):
    source = player_or_profile or {}
    role = source.get('special_role')
    equipped_titles = []
    for raw_title in list(source.get('equipped_titles') or [])[:3]:
        if not isinstance(raw_title, dict):
            continue
        title_id = str(raw_title.get('id') or '').strip()
        title_name = str(raw_title.get('name') or '').strip()
        title_color = str(raw_title.get('color') or '').strip()
        title_style = raw_title.get('style') if isinstance(raw_title.get('style'), dict) else None
        if not title_id or not title_name:
            continue
        equipped_titles.append({
            'id': title_id,
            'name': title_name,
            'color': title_color or 'neutral',
            'style': title_style,
            'equipped_slot': len(equipped_titles) + 1,
        })
    name_style = source.get('name_style') if isinstance(source.get('name_style'), dict) else None
    name_color = str(source.get('name_color') or '').strip()
    fields = {
        'is_admin_player': bool(source.get('is_admin_player')),
        'is_special_player': bool(role or equipped_titles),
        'special_role': role or None,
        'role_type': source.get('role_type') or ('admin' if source.get('is_admin_player') else None),
        'special_role_label': None,
        'special_role_color': source.get('special_role_color') or None,
        'special_role_sort': int(source.get('special_role_sort', 99)),
        'can_direct_friend': bool(source.get('can_direct_friend')),
        'chat_exempt': bool(source.get('chat_exempt')),
        'equipped_titles': equipped_titles,
        'name_style': name_style,
        'name_color': name_color or None,
    }
    reputation = source.get('reputation_profile')
    if isinstance(reputation, dict):
        fields['reputation_profile'] = {key: reputation.get(key) for key in ('level','label','linked_gr_band')}
        fields['reputation_profile']['newcomer'] = {'is_newcomer': bool((reputation.get('newcomer') or {}).get('is_newcomer'))}
    return fields


def refresh_online_user_titles(user_id):
    try:
        uid = int(user_id)
    except (TypeError, ValueError):
        return
    profile = get_user_role_profile(uid) if DB_AVAILABLE else None
    fields = special_public_fields(profile or {})
    affected_rooms = []
    def belongs_to_user(source):
        try:
            return int((source or {}).get('user_id') or 0) == uid
        except (TypeError, ValueError):
            return False
    with _lock:
        for player in players.values():
            if belongs_to_user(player):
                player.update(fields)
        for room in rooms.values():
            room_changed = False
            for sid, stored in list(getattr(room, 'player_profiles', {}).items()):
                if belongs_to_user(stored):
                    stored.update(fields)
                    room_changed = True
            for sid, stored in list(getattr(room, 'disconnected_players', {}).items()):
                if belongs_to_user(stored):
                    stored.update(fields)
                    room_changed = True
            if room_changed:
                affected_rooms.append(room)
    clear_leaderboard_cache()
    for cache_key in list(SOCIAL_DM_THREADS_CACHE.keys()):
        try:
            if int(cache_key[0]) == uid:
                SOCIAL_DM_THREADS_CACHE.pop(cache_key, None)
        except (TypeError, ValueError, IndexError):
            continue
    broadcast_lobby()
    for room in affected_rooms:
        try:
            broadcast_game_state(room)
        except Exception as exc:
            admin_event('error', f'failed to refresh title display room={getattr(room, "room_id", None)}: {exc}')


def _online_reputation_profiles(online_user_ids, recompute_user_ids=None):
    """纯数据库阶段放到真实线程，避免账号关联计算冻结所有 Socket.IO 对局。"""
    for uid in set(recompute_user_ids or []):
        account_integrity.recompute_account_links(uid)
    return {
        uid: account_integrity.get_reputation_profile(uid)
        for uid in set(online_user_ids or [])
    }


def refresh_online_reputation(recompute_user_ids=None):
    if not DB_AVAILABLE:
        return
    try:
        with _lock:
            online = {p.get('user_id') for p in players.values() if p.get('is_registered_user') and p.get('user_id')}
        profiles = run_off_event_loop(
            _online_reputation_profiles,
            online,
            recompute_user_ids,
        )
        changed = []
        with _lock:
            for sid, player in players.items():
                profile = profiles.get(player.get('user_id'))
                if profile and player.get('reputation_profile') != profile:
                    player['reputation_profile'] = profile
                    changed.append((sid,profile))
            for room in rooms.values():
                for stored in list(getattr(room,'player_profiles',{}).values()) + list(getattr(room,'disconnected_players',{}).values()):
                    profile = profiles.get(stored.get('user_id'))
                    if profile:
                        stored['reputation_profile'] = profile
        for sid,profile in changed:
            socketio.emit('reputation_updated', {'profile':profile}, room=sid)
        if changed:
            broadcast_lobby()
    except Exception as exc:
        admin_event('error', f'account integrity refresh failed: {type(exc).__name__}')


def refresh_chat_special_fields(chat_payload):
    payload = copy.deepcopy(chat_payload or {})
    if not isinstance(payload, dict):
        return {}
    if payload.get('console_player'):
        payload.update(special_public_fields(console_chat_payload(payload.get('text', ''))))
        return payload
    if payload.get('system'):
        return payload
    profile = None
    identifier = payload.get('user_id') or payload.get('sender_user_id') or payload.get('nickname')
    if identifier:
        profile = get_special_account_profile(identifier)
    if profile:
        payload.update(special_public_fields(profile))
        payload['nickname'] = profile.get('display_name') or payload.get('nickname', '')
    else:
        payload.update(special_public_fields({}))
    return payload


def make_room_player_profile(source=None, sid=None, player_index=-1, room=None):
    source = source or {}
    nickname = source.get('nickname') or source.get('name') or ''
    if not nickname and room is not None:
        try:
            names = list(getattr(room.engine, 'player_names', []) or [])
            if 0 <= int(player_index) < len(names):
                nickname = names[int(player_index)]
        except Exception:
            pass
    if not nickname:
        nickname = f'P{int(player_index) + 1}' if isinstance(player_index, int) and player_index >= 0 else '?'
    profile = {
        'sid': sid or source.get('sid') or '',
        'nickname': nickname,
        'player_index': int(player_index) if isinstance(player_index, int) else source.get('player_index', -1),
        'user_id': source.get('user_id'),
        'account_player_id': source.get('account_player_id') or '',
        'is_registered_user': bool(source.get('is_registered_user')),
        'allow_guest_spectators': bool(source.get('allow_guest_spectators')),
        'mod_source': source.get('mod_source', 'official'),
        'disabled_mods': list(source.get('disabled_mods', []) or []),
        'mods_list': list(source.get('mods_list', []) or []),
        'entertainment_mods': list(source.get('entertainment_mods', []) or []),
        'community_mod_hash': source.get('community_mod_hash', ''),
        'community_mod_url': source.get('community_mod_url', ''),
        'community_mod_name': source.get('community_mod_name', ''),
        'community_mods': list(source.get('community_mods', []) or []),
        'mods_hash': source.get('mods_hash', ''),
        'loadout_hash': source.get('loadout_hash', '') or source.get('mods_hash', ''),
        'v2_loadout_hash': source.get('v2_loadout_hash', ''),
        'v2_load_order': list(source.get('v2_load_order', []) or []),
        'skin': public_skin_config(source.get('skin')),
        'skin_look': normalize_skin_look(source.get('skin_look')),
        'avatar_kind': 'phelren' if str(source.get('avatar_kind') or '').strip().lower() == 'phelren' else '',
        'card_skin': str(source.get('card_skin') or ''),
        'mode': source.get('mode', getattr(room, 'mode', '1v1') if room is not None else '1v1'),
        'match_type': source.get('match_type', room_match_type(room) if room is not None else 'casual'),
        'match_mode': source.get('match_mode', room_match_mode(room) if room is not None else 'casual_1v1'),
    }
    profile.update(special_public_fields(source))
    return profile


def room_player_profile(room, sid):
    if room is not None and hasattr(room, 'get_player_profile'):
        return room.get_player_profile(sid)
    if sid in players:
        return make_room_player_profile(players[sid], sid=sid, player_index=-1, room=room)
    if room is not None and sid in getattr(room, 'disconnected_players', {}):
        return make_room_player_profile(room.disconnected_players[sid], sid=sid, player_index=-1, room=room)
    return make_room_player_profile({}, sid=sid, player_index=-1, room=room)


def player_special_fields(sid, room=None):
    return special_public_fields(room_player_profile(room, sid))


def room_player_nickname(room, sid, fallback='?'):
    profile = room_player_profile(room, sid)
    return profile.get('nickname') or fallback


def room_allows_guest_spectators(room):
    for psid in list(getattr(room, 'player_sids', []) or []):
        profile = room_player_profile(room, psid)
        if not bool(profile.get('allow_guest_spectators')):
            return False
    return True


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
    for inviter_sid, invited_sid in (invites or {}).items():
        if invited_sid != target_sid:
            continue
        if player_is_admin_inviter(players.get(inviter_sid)):
            return True
    return False


def minigame_2048_player_declines_invites(player) -> bool:
    """小游戏里的「拒绝对局邀请」偏好：**按账号存，所有小游戏共用**。

    用户 2026-09-22 决定：这个开关是账号级的（不是每个小游戏各一份），在哪个小游戏里
    打开都生效。存储沿用已有的 minigame_2048_prefs.decline_invites（本来就是按 user_id
    存的一行），只是语义扩成"整个休闲花园共用"；以后加了新小游戏也读同一个开关。

    仍然只在"当前正在玩小游戏"（status='minigame'）时读取；回到大厅恢复正常邀请行为。
    数据库不可用时按"不拒绝"处理（宁可放行也不误伤）。
    """

    if not isinstance(player, dict) or player.get('status') != 'minigame':
        return False
    user_id = player.get('user_id')
    if not user_id or not DB_AVAILABLE:
        return False
    try:
        with get_db_connection() as conn:
            return minigame_2048_service.prefs_decline_invites(conn, int(user_id))
    except Exception as exc:
        admin_event('error', f'minigame invite preference check failed: {exc}')
        return False


def player_is_lobby_match_available(sid):
    """Return whether a connected player is genuinely free for a lobby invite.

    Status and room membership can briefly arrive out of order during reconnects,
    so invitation checks must not rely on the public lobby status alone.

    Round 110：在大厅里玩小游戏（``status='minigame'``）的玩家**默认可被邀请**，
    只要他没有真正在房间里（下面几条检查照旧）。是否接受由邀请处理处再按
    小游戏偏好（拒绝对局邀请）判定。
    Callers hold ``_lock`` while using this helper.
    """
    player = players.get(sid)
    if not player or player.get('status') not in ('lobby', 'minigame'):
        return False
    if player.get('room_id') is not None or player.get('spectating_room') is not None:
        return False
    if sid in solo_sessions or sid in tutorial_sessions:
        return False
    for room in rooms.values():
        if sid not in (getattr(room, 'player_sids', []) or []):
            continue
        if getattr(getattr(room, 'engine', None), 'phase', '') != 'game_over':
            return False
    return True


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


def resolve_invite_target_for(current_sid, inviter_sid):
    """当前会话能不能替这个邀请接受/拒绝；能就返回"被邀请的那个 sid"。

    自己就是被邀请方时原样返回；如果是**同账号的另一个标签页**（例如 2048 小游戏页），
    也允许，并把邀请改绑到当前 sid（这样接受后建的房间属于当前会话，
    旧标签页导航回大厅时按现有重连逻辑接上）。
    """

    sid = current_sid
    invited_sid = invites.get(inviter_sid)
    if not invited_sid:
        return None
    if invited_sid == sid:
        return sid
    invited_player = players.get(invited_sid)
    current_player = players.get(sid)
    if invited_player is None or current_player is None:
        return None
    if not players_share_account(invited_player, current_player):
        return None
    invites[inviter_sid] = sid
    return sid


def resolve_pending_invite_for_sid(inviter_sid):
    """socket 处理处的薄封装（拿 ``request.sid`` 当前会话）。"""

    return resolve_invite_target_for(request.sid, inviter_sid)


def clear_pending_match_invites_for_sids_locked(sids):
    participant_sids = {sid for sid in (sids or []) if sid}
    if not participant_sids:
        return
    team_leaders = set(participant_sids)
    for sid in participant_sids:
        team = teams.get(sid)
        if team and team.get('leader'):
            team_leaders.add(team['leader'])
    for inviter_sid, target_sid in list(invites.items()):
        if inviter_sid in participant_sids or target_sid in participant_sids:
            del invites[inviter_sid]
            invite_special_modes.pop(inviter_sid, None)
    for match_key in list(pending_team_matches):
        if any(leader_sid in team_leaders for leader_sid in match_key):
            del pending_team_matches[match_key]


def is_admin_player_secret(raw):
    return False


def is_reserved_special_nickname(name):
    lower = str(name or '').lower()
    special_names = set(BUILTIN_SPECIAL_ACCOUNT_NAMES)
    return ('sticker' in lower and 'bug' in lower) or lower in special_names


def is_exact_special_account_name(name):
    lower = str(name or '').strip().lower()
    profile = get_special_account_profile(name)
    return bool(profile) or lower in BUILTIN_SPECIAL_ACCOUNT_NAMES


def auth_user_payload(user):
    if not user:
        return None
    payload = dict(user)
    # 认证响应只保留玩家端所需字段。旧 GR、审核/封禁/删除与登录元数据
    # 由各自专用接口管理，不随注册、登录、会话或资料响应重复暴露。
    for hidden_field in (
        'season_gr', 'total_gr', 'highest_gr', 'gr_season_id', 'gr_history', 'team_reports',
        'false_report_count', 'banned', 'ban_reason', 'banned_at', 'ban_until',
        'deleted_at', 'deleted', 'created_at', 'last_login_at',
        'online_seconds', 'online_session_started_at', 'online_seconds_total', 'password_changed_at', 'password_hash',
    ):
        payload.pop(hidden_field, None)
    if DB_AVAILABLE and user.get('id'):
        account_integrity.recover_reputation_daily(user_id=user['id'])
        payload['reputation_profile'] = account_integrity.get_reputation_profile(user['id'])
        payload['reputation'] = payload['reputation_profile']['value']
    profile = get_special_account_profile(payload.get('username', ''))
    if profile:
        payload['display_name'] = profile['display_name']
        payload.update(special_public_fields(profile))
    else:
        payload['display_name'] = payload.get('username', '')
        payload.update(special_public_fields({}))
    try:
        payload['warnings'] = get_active_user_warnings(payload.get('id'), limit=3) if DB_AVAILABLE else []
    except Exception as exc:
        admin_event('error', f'failed to load user warnings: {exc}')
        payload['warnings'] = []
    return payload


DEFAULT_PUBLIC_SKIN = normalize_skin_config({})
DEFAULT_SKIN_LOOK = {'x': 0.707, 'y': -0.707}


def public_skin_config(value=None):
    return normalize_skin_config(value or {})


def normalize_skin_look(value=None):
    if not isinstance(value, dict):
        return dict(DEFAULT_SKIN_LOOK)
    try:
        x = float(value.get('x', 0) or 0)
        y = float(value.get('y', 0) or 0)
    except (TypeError, ValueError):
        return dict(DEFAULT_SKIN_LOOK)
    if not (abs(x) < 1000 and abs(y) < 1000):
        return dict(DEFAULT_SKIN_LOOK)
    length = (x * x + y * y) ** 0.5
    if length < 0.001:
        return dict(DEFAULT_SKIN_LOOK)
    return {
        'x': round(max(-1.0, min(1.0, x / length)), 3),
        'y': round(max(-1.0, min(1.0, y / length)), 3),
    }


def player_card_skin_for_sid(sid, room=None):
    profile = room_player_profile(room, sid)
    skin_id = str(profile.get('card_skin') or '').strip()
    if skin_id:
        return skin_id
    uid = profile.get('user_id')
    if uid:
        try:
            with get_db_connection() as conn:
                return card_skins.get_equipped_card_skin(conn, uid)
        except Exception:
            return ''
    return ''


def player_skin_for_sid(sid, room=None):
    return public_skin_config(room_player_profile(room, sid).get('skin'))


def player_skin_look_for_sid(sid, room=None):
    return normalize_skin_look(room_player_profile(room, sid).get('skin_look'))


def player_avatar_kind_for_sid(sid, room=None):
    kind = str(room_player_profile(room, sid).get('avatar_kind') or '').strip().lower()
    return kind if kind == 'phelren' else ''


def build_player_skin_payload(room):
    """构建一次房间共享皮肤数组；卡牌皮肤可能带数据库读取，不能按接收者重复做。"""
    player_sids = getattr(room, 'player_sids', []) or []
    return {
        'player_skins': [player_skin_for_sid(psid, room) for psid in player_sids],
        'player_skin_looks': [player_skin_look_for_sid(psid, room) for psid in player_sids],
        'player_avatar_kinds': [player_avatar_kind_for_sid(psid, room) for psid in player_sids],
        'player_card_skins': [player_card_skin_for_sid(psid, room) for psid in player_sids],
    }


def inject_player_skins(state, room, perspective, shared_payload=None):
    if not isinstance(state, dict) or room is None:
        return state
    payload = shared_payload or build_player_skin_payload(room)
    # 每个状态保留独立列表，避免后续按座位修改时影响其他接收者。
    player_skins = list(payload['player_skins'])
    player_skin_looks = list(payload['player_skin_looks'])
    player_avatar_kinds = list(payload['player_avatar_kinds'])
    state['player_skins'] = player_skins
    state['player_skin_looks'] = player_skin_looks
    state['player_avatar_kinds'] = player_avatar_kinds
    state['player_card_skins'] = list(payload['player_card_skins'])
    try:
        pidx = int(perspective)
    except (TypeError, ValueError):
        pidx = -1
    if 0 <= pidx < len(player_skins):
        if isinstance(state.get('you'), dict):
            state['you']['skin'] = player_skins[pidx]
            state['you']['skin_look'] = player_skin_looks[pidx]
            state['you']['avatar_kind'] = player_avatar_kinds[pidx]
    if getattr(room, 'mode', '') == '2v2':
        engine = getattr(room, 'engine', None)
        teammate_id = getattr(engine, 'get_teammate', lambda _p: -1)(pidx) if pidx >= 0 else -1
        enemy_ids = getattr(engine, 'get_all_enemies', lambda _p: [])(pidx) if pidx >= 0 else []
        if isinstance(state.get('teammate'), dict) and 0 <= teammate_id < len(player_skins):
            state['teammate']['skin'] = player_skins[teammate_id]
            state['teammate']['skin_look'] = player_skin_looks[teammate_id]
            state['teammate']['avatar_kind'] = player_avatar_kinds[teammate_id]
        if isinstance(state.get('opponent'), dict) and len(enemy_ids) > 0 and 0 <= enemy_ids[0] < len(player_skins):
            state['opponent']['skin'] = player_skins[enemy_ids[0]]
            state['opponent']['skin_look'] = player_skin_looks[enemy_ids[0]]
            state['opponent']['avatar_kind'] = player_avatar_kinds[enemy_ids[0]]
        if isinstance(state.get('opponent2'), dict) and len(enemy_ids) > 1 and 0 <= enemy_ids[1] < len(player_skins):
            state['opponent2']['skin'] = player_skins[enemy_ids[1]]
            state['opponent2']['skin_look'] = player_skin_looks[enemy_ids[1]]
            state['opponent2']['avatar_kind'] = player_avatar_kinds[enemy_ids[1]]
    else:
        opp_pidx = 1 - pidx
        if isinstance(state.get('opponent'), dict) and 0 <= opp_pidx < len(player_skins):
            state['opponent']['skin'] = player_skins[opp_pidx]
            state['opponent']['skin_look'] = player_skin_looks[opp_pidx]
            state['opponent']['avatar_kind'] = player_avatar_kinds[opp_pidx]
    return state


def inject_solo_skins(state, owner_skin=None, perspective=0, owner_card_skin=''):
    if not isinstance(state, dict):
        return state
    skins = [public_skin_config(owner_skin), dict(DEFAULT_PUBLIC_SKIN)]
    looks = [dict(DEFAULT_SKIN_LOOK), dict(DEFAULT_SKIN_LOOK)]
    state['player_skins'] = skins
    state['player_skin_looks'] = looks
    # 卡牌皮肤：单人训练场里对手也用自己的皮肤（用户要求：看对面的卡背卡框与自己一致）。
    own_skin = str(owner_card_skin or '').strip()
    state['player_card_skins'] = [own_skin, own_skin]
    try:
        pidx = int(perspective)
    except (TypeError, ValueError):
        pidx = 0
    if isinstance(state.get('you'), dict) and 0 <= pidx < len(skins):
        state['you']['skin'] = skins[pidx]
        state['you']['skin_look'] = looks[pidx]
    opp = 1 - pidx
    if isinstance(state.get('opponent'), dict) and 0 <= opp < len(skins):
        state['opponent']['skin'] = skins[opp]
        state['opponent']['skin_look'] = looks[opp]
    return state


def _user_has_active_player_session_locked(user_id, exclude_sid=None):
    try:
        uid = int(user_id)
    except (TypeError, ValueError):
        return False
    exclude_sid = str(exclude_sid or '')
    for sid, player in players.items():
        if exclude_sid and str(sid) == exclude_sid:
            continue
        try:
            if int(player.get('user_id') or 0) == uid and player.get('is_registered_user'):
                return True
        except (TypeError, ValueError):
            continue
    return False


def _user_has_active_player_session(user_id, exclude_sid=None):
    with _lock:
        return _user_has_active_player_session_locked(user_id, exclude_sid=exclude_sid)


def mark_player_session_last_seen_locked(player, exclude_sid=None):
    if not DB_AVAILABLE or not player:
        return
    if not player.get('is_registered_user') or not player.get('user_id'):
        return
    if _user_has_active_player_session_locked(player.get('user_id'), exclude_sid=exclude_sid):
        return
    try:
        enqueue_user_last_seen(player.get('user_id'))
    except Exception as exc:
        admin_event('error', f"failed to enqueue last seen for user {player.get('user_id')}: {exc}")


def mark_player_session_last_seen(player, exclude_sid=None):
    with _lock:
        mark_player_session_last_seen_locked(player, exclude_sid=exclude_sid)


def public_player_info(sid, player=None):
    p = player if player is not None else players.get(sid, {})
    status = p.get('status', '')
    spectating_room = p.get('spectating_room')
    spectating_mode = None
    if status == 'spectating' and spectating_room is not None:
        spectated_room = rooms.get(spectating_room)
        if spectated_room is not None:
            spectating_mode = getattr(spectated_room, 'mode', None)
    _, match_type, match_mode = pvp_match_mode_parts(player_match_mode(p))
    spectating_match_mode = None
    if status == 'spectating' and spectating_room is not None:
        spectated_room = rooms.get(spectating_room)
        if spectated_room is not None:
            spectating_match_mode = room_match_mode(spectated_room)
    pending_special_modes = invite_special_modes.get(sid) or {}
    special_modes = [
        mode
        for mode in ('reality', 'fancy', 'ordered')
        if bool(pending_special_modes.get(mode))
    ]
    info = {
        'sid': sid,
        'nickname': p.get('nickname', '?'),
        'mode': p.get('mode', '1v1'),
        'status': status,
        'minigame': p.get('minigame') if status == 'minigame' else None,
        'spectating_room': spectating_room,
        'spectating_mode': spectating_mode,
        'match_type': match_type,
        'match_mode': match_mode,
        'spectating_match_mode': spectating_match_mode,
        # 娱乐 1v1 的特殊模式在正式建房前暂存在邀请状态中，供大厅展示。
        'special_modes': special_modes,
        'user_id': p.get('user_id'),
        'is_registered_user': bool(p.get('is_registered_user')),
        # 2026-10-02：大厅展示段位；花阶分不再对玩家下发。
        'rank': dict(p['rank']) if p.get('rank') else None,
        'skin': public_skin_config(p.get('skin')),
        'skin_look': normalize_skin_look(p.get('skin_look')),
        'reputation_profile': {
            **{key: (p.get('reputation_profile') or {}).get(key)
               for key in ('level', 'label', 'linked_gr_band')},
            'newcomer': {'is_newcomer':bool(((p.get('reputation_profile') or {}).get('newcomer') or {}).get('is_newcomer'))},
        },
        'mod_unlock_blocked': bool(mod_unlock_required_for_match_mode(p)),
    }
    info.update(special_public_fields(p))
    return info


def _player_uses_automatic_afk_check(player):
    return bool(player and player.get('status') in AFK_AUTO_STATUSES)


def mark_afk_activity(sid, now=None):
    player = players.get(sid)
    if not _player_uses_automatic_afk_check(player):
        return
    ts = float(now or time.time())
    player['last_lobby_activity_at'] = ts
    player['next_lobby_afk_check_at'] = ts + random.uniform(
        max(60, AFK_AUTO_MIN_SECONDS),
        max(max(60, AFK_AUTO_MIN_SECONDS), AFK_AUTO_MAX_SECONDS),
    )


def _lobby_idle_cleanup_worker():
    while True:
        try:
            try:
                socketio.sleep(max(5, int(LOBBY_IDLE_CHECK_SECONDS)))
            except Exception:
                time.sleep(max(5, int(LOBBY_IDLE_CHECK_SECONDS)))
            now = time.time()
            check_sids = []
            with _lock:
                for sid, player in list(players.items()):
                    if not _player_uses_automatic_afk_check(player):
                        continue
                    if sid in PENDING_AFK_CHECKS:
                        continue
                    # 2026-10-19 管理员豁免：有待处理管理员邀请的玩家不发送AFK检测
                    # （邀请不被打扰），并把计时器推后到邀请结束再算。
                    if sid_has_pending_admin_invite(sid):
                        mark_afk_activity(sid, now)
                        continue
                    # 2026-10-19 管理员本体同样豁免自动挂机检测。
                    if player_is_admin_inviter(player):
                        continue
                    next_at = float(player.get('next_lobby_afk_check_at') or 0)
                    if not next_at:
                        mark_afk_activity(sid, now)
                        continue
                    if now >= next_at:
                        check_sids.append((sid, player.get('status')))
            if not check_sids:
                continue
            sent = 0
            for sid, status in check_sids:
                reason = 'auto_spectator_idle' if status == 'spectating' else 'auto_lobby_idle'
                result, error = send_afk_check_to_player(sid, reason=reason, lobby_only=True)
                if result:
                    sent += 1
                elif error:
                    app.logger.warning('auto afk check failed for %s: %s', sid, error)
        except Exception as exc:
            app.logger.warning('auto afk check worker error: %s', exc)


def ensure_lobby_idle_cleanup_started():
    global _lobby_idle_cleanup_started
    if _lobby_idle_cleanup_started:
        return
    _lobby_idle_cleanup_started = True
    try:
        socketio.start_background_task(_lobby_idle_cleanup_worker)
    except Exception:
        threading.Thread(target=_lobby_idle_cleanup_worker, name='lobby-afk-check', daemon=True).start()


def _afk_check_timeout_worker(sid, request_id, timeout_seconds):
    try:
        try:
            socketio.sleep(max(1, int(timeout_seconds)))
        except Exception:
            time.sleep(max(1, int(timeout_seconds)))
        should_kick = False
        nickname = '?'
        with _lock:
            pending = PENDING_AFK_CHECKS.get(sid)
            if pending and pending.get('id') == request_id:
                PENDING_AFK_CHECKS.pop(sid, None)
                player = players.get(sid) or {}
                nickname = player.get('nickname', '?')
                should_kick = (
                    sid in players
                    and not (
                        pending.get('lobby_only')
                        and not _player_uses_automatic_afk_check(player)
                    )
                )
        if should_kick:
            socketio.emit('kicked', {'reason': '挂机检测超时，已断开连接'}, room=sid)
            socketio.server.disconnect(sid)
    except Exception as exc:
        app.logger.warning('afk check timeout worker failed: %s', exc)


def send_afk_check_to_player(sid, reason='admin command', timeout_seconds=None, lobby_only=False):
    timeout_seconds = int(timeout_seconds or AFK_CHECK_TIMEOUT_SECONDS)
    now = time.time()
    request_id = secrets.token_urlsafe(12)
    with _lock:
        player = players.get(sid)
        if not player:
            return None, '未找到在线玩家'
        if lobby_only and not _player_uses_automatic_afk_check(player):
            return None, None
        nickname = player.get('nickname', '?')
        PENDING_AFK_CHECKS[sid] = {
            'id': request_id,
            'created_at': now,
            'expires_at': now + timeout_seconds,
            'reason': reason,
            'min_ms': AFK_CHECK_HOLD_MIN_MS,
            'max_ms': AFK_CHECK_HOLD_MAX_MS,
            'lobby_only': bool(lobby_only),
        }
    payload = {
        'id': request_id,
        'timeout_seconds': timeout_seconds,
        'expires_at': now + timeout_seconds,
        'min_ms': AFK_CHECK_HOLD_MIN_MS,
        'max_ms': AFK_CHECK_HOLD_MAX_MS,
        'reason': reason,
    }
    socketio.emit('afk_check', payload, room=sid)
    try:
        socketio.start_background_task(_afk_check_timeout_worker, sid, request_id, timeout_seconds)
    except Exception:
        threading.Thread(target=_afk_check_timeout_worker, args=(sid, request_id, timeout_seconds), daemon=True).start()
    return {'nickname': nickname, 'sid': sid, 'request_id': request_id, 'timeout_seconds': timeout_seconds}, None


def _friend_request_cleanup_worker():
    while True:
        try:
            try:
                socketio.sleep(600)
            except Exception:
                time.sleep(600)
            if not DB_AVAILABLE:
                continue
            # 反馈（玩家「对局中突然无响应、十几秒后恢复」）：这一批维护要全库扫描
            # （recover_reputation_daily 会遍历所有账号 + 每天一份 ledger），1.16GB 库上实测
            # 每 10 分钟把事件循环按住 17~18 秒（看门狗记录 17078/18169/18117/18072/18168/18649ms，
            # 间隔正好 10 分 19 秒）。它们只碰数据库，所以整批丢线程池，循环继续服务玩家。
            expired_count, disable_error = run_off_event_loop(_account_integrity_maintenance_once)
            refresh_online_reputation()
            if disable_error:
                admin_event('db', f'content disable cleanup skipped: {disable_error}')
            elif expired_count:
                invalidate_content_disable_cache()
                admin_event('admin', f'expired content disables cleared: {expired_count}')
        except Exception as exc:
            admin_event('error', f'friend request cleanup worker error: {exc}')


def _account_integrity_maintenance_once():
    """账户健康度与好友请求的批量维护（纯数据库，放线程池里跑）。"""
    account_integrity.recover_reputation_daily()
    account_integrity.expire_team_reports()
    account_integrity.refresh_recent_account_links()
    ok, error = cleanup_expired_friend_requests_once(force=True)
    if not ok and error:
        admin_event('db', f'friend request cleanup skipped: {error}')
    return cleanup_expired_content_disables_once()


def ensure_friend_request_cleanup_started():
    global _friend_request_cleanup_started
    if _friend_request_cleanup_started:
        return
    if not db_maintenance_enabled():
        admin_event('db', 'friend request cleanup disabled by GTN_DB_MAINTENANCE_ENABLED=0')
        return
    _friend_request_cleanup_started = True
    try:
        socketio.start_background_task(_friend_request_cleanup_worker)
    except Exception:
        threading.Thread(target=_friend_request_cleanup_worker, name='friend-request-cleanup', daemon=True).start()


def _dm_cleanup_worker():
    while True:
        try:
            try:
                socketio.sleep(1800)
            except Exception:
                time.sleep(1800)
            if not DB_AVAILABLE:
                continue
            # 同上一批维护：批量删旧私信也是全库操作，放线程池别按住事件循环。
            ok, error = run_off_event_loop(cleanup_old_dm_messages_once)
            if not ok and error:
                admin_event('db', f'dm cleanup skipped: {error}')
        except Exception as exc:
            admin_event('error', f'dm cleanup worker error: {exc}')


def ensure_dm_cleanup_started():
    global _dm_cleanup_started
    if _dm_cleanup_started:
        return
    if not db_maintenance_enabled():
        admin_event('db', 'dm cleanup disabled by GTN_DB_MAINTENANCE_ENABLED=0')
        return
    _dm_cleanup_started = True
    try:
        socketio.start_background_task(_dm_cleanup_worker)
    except Exception:
        threading.Thread(target=_dm_cleanup_worker, name='dm-cleanup', daemon=True).start()


from gtn.application.room_timing import (
    _add_draft_pick_time_bonus,
    _add_room_action_timer_bonus,
    _auto_complete_draft_locked,
    _auto_complete_timed_out_pregame_player_locked,
    _auto_confirm_opening_reveal_locked,
    _auto_select_opening_event_locked,
    _auto_submit_event_sub_choice_locked,
    _clear_mulligan_deadline_pause,
    _clear_pregame_deadline_pause,
    _clear_room_action_timer,
    _default_event_sub_choice,
    _draft_timer_total_for_player,
    _ensure_room_action_timer_locked,
    _event_sub_choice_sequence_issue,
    _event_sub_choice_timeout_for_player,
    _mulligan_force_due_locked,
    _pause_mulligan_deadline_locked,
    _pause_pregame_deadlines_locked,
    _pending_created_at,
    _pending_interaction_watchdog_worker,
    _pending_player_id,
    _pregame_security_details,
    _pregame_timeout_for_status,
    _pregame_timer_payload,
    _recover_started_room_action_phase,
    _reset_pregame_deadline,
    _room_action_timer_paused,
    _room_current_action_player_disconnected,
    _room_is_terminal,
    _room_timer_payload,
    _room_timer_worker,
    _selected_opening_event_names,
    _sync_room_action_timer_after_state_change,
    _tick_room_action_timer_locked,
    _watched_pregame_timer_payload,
    emit_pregame_timer_update,
    emit_turn_timer_update,
    ensure_pending_interaction_watchdog_started,
    ensure_room_timer_worker_started,
    RoomTimingPorts,
    install_room_timing as _install_room_timing,
)


_ROOM_TIMING_PORTS = RoomTimingPorts(
    ACTION_TURN_CARD_BONUS_SECONDS=lambda: ACTION_TURN_CARD_BONUS_SECONDS,
    ACTION_TURN_SECONDS=lambda: ACTION_TURN_SECONDS,
    DB_AVAILABLE=lambda: DB_AVAILABLE,
    DECK_SIZE=lambda: DECK_SIZE,
    DRAFT_INITIAL_TIMEOUT_SECONDS=lambda: DRAFT_INITIAL_TIMEOUT_SECONDS,
    DRAFT_PICK_BONUS_SECONDS=lambda: DRAFT_PICK_BONUS_SECONDS,
    DRAFT_TIMEOUT_SECONDS=lambda: DRAFT_TIMEOUT_SECONDS,
    EVENT_REVEAL_TIMEOUT_SECONDS=lambda: EVENT_REVEAL_TIMEOUT_SECONDS,
    EVENT_SELECT_TIMEOUT_SECONDS=lambda: EVENT_SELECT_TIMEOUT_SECONDS,
    EVENT_SUB_CHOICE_TIMEOUT_SECONDS=lambda: EVENT_SUB_CHOICE_TIMEOUT_SECONDS,
    FLORAL_ARRANGEMENT_TIMEOUT_BONUS_SECONDS=lambda: FLORAL_ARRANGEMENT_TIMEOUT_BONUS_SECONDS,
    PREGAME_DISCONNECT_CLOSE_SECONDS=lambda: PREGAME_DISCONNECT_CLOSE_SECONDS,
    PREGAME_DISCONNECT_FORCE_SECONDS=lambda: PREGAME_DISCONNECT_FORCE_SECONDS,
    PREGAME_STATE_RESEND_SECONDS=lambda: PREGAME_STATE_RESEND_SECONDS,
    ROOM_TIMER_TICK_SECONDS=lambda: ROOM_TIMER_TICK_SECONDS,
    _cancel_v2_ui_timeout=lambda: _cancel_v2_ui_timeout,
    _complete_mod_draw_locked=lambda: _complete_mod_draw_locked,
    _complete_reality_ban_locked=lambda: _complete_reality_ban_locked,
    _disconnect_info_timeout=lambda: _disconnect_info_timeout,
    _expire_pending_response_locked=lambda: _expire_pending_response_locked,
    _lock=lambda: _lock,
    _opening_event_by_id=lambda: _opening_event_by_id,
    _pending_interaction_watchdog_started=lambda: _pending_interaction_watchdog_started,
    _pending_response_responder_ids=lambda: _pending_response_responder_ids,
    _phelren_room_native_completion_pending=lambda: _phelren_room_native_completion_pending,
    _recover_stale_phelren_capacity=lambda: _recover_stale_phelren_capacity,
    _room_has_blocking_disconnect=lambda: _room_has_blocking_disconnect,
    _room_player_dead=lambda: _room_player_dead,
    _room_rank_tier_for=lambda: _room_rank_tier_for,
    _room_timer_worker_started=lambda: _room_timer_worker_started,
    _schedule_game_over_cleanup=lambda: _schedule_game_over_cleanup,
    _stamp_pending_interactions=lambda: _stamp_pending_interactions,
    admin_event=lambda: admin_event,
    broadcast_game_state=lambda: broadcast_game_state,
    emit_pending_interaction_after_state_change=lambda: emit_pending_interaction_after_state_change,
    emit_pending_response_requests=lambda: emit_pending_response_requests,
    enqueue_card_draft_pick=lambda: enqueue_card_draft_pick,
    enqueue_opening_event_pick=lambda: enqueue_opening_event_pick,
    fancy_decks=lambda: fancy_decks,
    players=lambda: players,
    reconnect_timeout=lambda: reconnect_timeout,
    record_player_timeout_reputation=lambda: record_player_timeout_reputation,
    record_room_replay_action=lambda: record_room_replay_action,
    record_room_replay_keyframe=lambda: record_room_replay_keyframe,
    room_card_draft_stats_mode=lambda: room_card_draft_stats_mode,
    room_match_key=lambda: room_match_key,
    room_player_session_is_current=lambda: room_player_session_is_current,
    room_spectator_session_is_current=lambda: room_spectator_session_is_current,
    rooms=lambda: rooms,
    schedule_pregame_state=lambda: schedule_pregame_state,
    schedule_start_game=lambda: schedule_start_game,
    send_mod_draw_state=lambda: send_mod_draw_state,
    set_pending_interaction_watchdog_started=lambda: _b37_set_pending_interaction_watchdog_started,
    set_room_timer_worker_started=lambda: _b37_set_room_timer_worker_started,
    socketio=lambda: socketio,
)
_install_room_timing(_ROOM_TIMING_PORTS)


def player_is_admin(sid, room=None):
    return bool(player_special_fields(sid, room).get('is_admin_player'))


def validate_nickname(name):
    if not name or _display_width(name) > 16:
        return False
    if re.match(r'^[\d]+$', name):
        return False
    if re.match(r'^[\-_]+$', name):
        return False
    if re.search(r'[\-_]{2,}', name):
        return False
    return True


def normalize_disabled_mods(value):
    if value is None:
        return sorted(DESIGN_LOCKED_MOD_FILENAMES)
    if isinstance(value, str):
        normalized = [x.strip() for x in value.split(',') if x.strip()]
        normalized = [x for x in normalized if x not in RETIRED_OFFICIAL_MOD_FILENAMES]
    elif isinstance(value, (list, tuple, set)):
        normalized = [str(x).strip() for x in value if str(x).strip()]
        normalized = [x for x in normalized if x not in RETIRED_OFFICIAL_MOD_FILENAMES]
    else:
        return sorted(DESIGN_LOCKED_MOD_FILENAMES)
    # 设计锁定模组一律视为禁用（已勾选的存量偏好也会在这里被纠正）。
    return sorted(set(normalized) | DESIGN_LOCKED_MOD_FILENAMES)


def default_disabled_mods():
    disabled = []
    for mod in load_all_mods():
        filename = str(getattr(mod, 'filename', '') or '')
        if filename and filename not in DEFAULT_ENABLED_OFFICIAL_MOD_FILENAMES:
            disabled.append(filename)
    return sorted(set(disabled))


def normalize_disabled_mods_with_default(value):
    if value is None:
        return default_disabled_mods()
    return normalize_disabled_mods(value)


def normalize_mod_source(value):
    return 'community' if str(value or '').strip().lower() == 'community' else 'official'


def _normalize_community_hash(value):
    text = str(value or '').strip().lower()
    return text if re.fullmatch(r'[0-9a-f]{64}', text) else ''


def _normalize_community_mod_entries(value):
    if value is None or value == '':
        return []
    if isinstance(value, str):
        text = value.strip()
        if not text:
            return []
        try:
            value = json.loads(text)
        except Exception:
            return []
    if not isinstance(value, list):
        return []
    entries = []
    seen = set()
    for item in value:
        if not isinstance(item, dict):
            continue
        public_url = str(item.get('public_url') or item.get('url') or '').strip()
        sha256 = _normalize_community_hash(item.get('sha256') or item.get('hash'))
        if not public_url or not sha256 or sha256 in seen:
            continue
        seen.add(sha256)
        entries.append({
            'public_url': public_url,
            'sha256': sha256,
            'name': str(item.get('name') or '').strip()[:80],
            'uploaded_at': str(item.get('uploaded_at') or '').strip()[:40],
        })
    return entries[:12]


def _community_combined_hash(entries):
    hashes = sorted(str(item.get('sha256') or '').strip().lower() for item in entries if item.get('sha256'))
    if not hashes:
        return ''
    return hashlib.sha256(('|'.join(hashes)).encode('utf-8')).hexdigest()


def _community_combined_names(entries):
    names = [str(item.get('name') or item.get('sha256') or '').strip() for item in entries]
    return ' / '.join([name for name in names if name])[:240]


def _canonical_ip(raw):
    token = str(raw or '').strip()
    if not token:
        return None
    try:
        address = ipaddress.ip_address(token.split('%', 1)[0])
    except ValueError:
        return None
    if isinstance(address, ipaddress.IPv6Address) and address.ipv4_mapped is not None:
        address = address.ipv4_mapped
    return str(address)


def _ip_is_trusted_proxy(ip):
    try:
        address = ipaddress.ip_address(str(ip))
    except ValueError:
        return False
    return any(address in network for network in _TRUSTED_PROXY_NETWORKS)


def _client_ip():
    direct_ip = _canonical_ip(request.remote_addr) or 'unknown'
    forwarded = request.headers.get('X-Forwarded-For', '')
    if (
        not forwarded
        or GTN_TRUSTED_PROXY_HOPS <= 0
        or direct_ip == 'unknown'
        or not _ip_is_trusted_proxy(direct_ip)
    ):
        return direct_ip
    forwarded_ips = [_canonical_ip(part) for part in forwarded.split(',')]
    if any(ip is None for ip in forwarded_ips) or len(forwarded_ips) < GTN_TRUSTED_PROXY_HOPS:
        return direct_ip
    candidate_index = len(forwarded_ips) - GTN_TRUSTED_PROXY_HOPS
    # Every forwarded hop closer to us than the selected client must itself be
    # a trusted proxy.  Otherwise an unexpected intermediary cannot choose the
    # rate-limit or ban identity.
    if any(not _ip_is_trusted_proxy(ip) for ip in forwarded_ips[candidate_index + 1:]):
        return direct_ip
    return forwarded_ips[candidate_index] or direct_ip


def record_account_ip_event_async(user_id, username, ip, source='game_enter'):
    if not DB_AVAILABLE or not user_id:
        return
    ip_token = str(ip or '').strip()
    if not ip_token or ip_token.lower() == 'unknown':
        return
    source_token = str(source or 'game_enter').strip()[:40] or 'game_enter'

    def _record():
        try:
            recorded = record_user_ip_event(
                user_id,
                username,
                ip_token,
                source=source_token,
                dedupe_seconds=ACCOUNT_GAME_ENTRY_IP_DEDUPE_SECONDS,
            )
            if not recorded:
                admin_event(
                    'warning',
                    f'account IP record skipped source={source_token} user_id={user_id}',
                    user_id=user_id,
                )
        except Exception as exc:
            admin_event(
                'error',
                f'account IP record failed source={source_token}: {exc}',
                user_id=user_id,
            )

    _start_socket_background_task(_record)


def record_account_game_entry_async(user_id, username, ip):
    record_account_ip_event_async(user_id, username, ip, source='game_enter')


SOCKET_EVENT_LIMITS = {
    'login': (8, 60),
    'chat': (10, 60),
    'invite': (12, 60),
    'form_team': (12, 60),
    'invite_team': (10, 60),
    'accept_invite': (12, 60),
    'decline_invite': (20, 60),
    'accept_team': (12, 60),
    'decline_team': (20, 60),
    'leave_team': (12, 60),
    'accept_team_match': (8, 60),
    'decline_team_match': (12, 60),
    'reconnect_accept': (8, 60),
    'reconnect_decline': (8, 60),
    'set_mode': (20, 60),
    'update_mod_settings': (30, 60),
    'draft_pick': (40, 60),
    'draft_reroll': (8, 60),
    'select_opening_event': (10, 60),
    'confirm_opening_reveal': (12, 60),
    'submit_event_sub_choice': (12, 60),
    'reroll_opening_event': (8, 60),
    'request_pregame_state': (12, 60),
    'request_game_state': (30, 60),
    'play_card': (30, 30),
    'response': (30, 30),
    'ally_consent_response': (20, 30),
    'resolve_choice': (30, 30),
    'v2_ui_response': (30, 30),
    'use_trigger': (30, 30),
    'urf_replace_card': (12, 60),
    'urf_sell_equipment': (12, 60),
    'end_turn': (20, 30),
    'surrender': (6, 60),
    'surrender_consent_response': (10, 60),
    'rematch': (10, 60),
    'return_lobby': (12, 60),
    'spectate': (20, 60),
    'leave_spectate': (20, 60),
    'switch_spectate_perspective': (30, 60),
    'solo_start': (8, 60),
    'tutorial_start': (6, 60),
    'tutorial_bot_action': (60, 60),
    'solo_play_card': (60, 60),
    'solo_response': (60, 60),
    'solo_resolve_choice': (60, 60),
    'solo_v2_ui_response': (60, 60),
    'solo_use_trigger': (60, 60),
    'solo_end_turn': (60, 60),
    'solo_set_next_draw': (20, 60),
    'solo_undo': (30, 60),
    'solo_redo': (30, 60),
    'solo_pause': (12, 60),
    'ai_1v1_start': (6, 60),
    'ai_1v1_rematch': (6, 60),
    'ai_1v1_mark_decision': (30, 60),
    'skin_look': (80, 10),
}
SOCKET_DEFAULT_LIMIT = (80, 60)
SOCKET_TOTAL_SERVER_LIMIT = max(500, _env_int('GTN_SOCKET_TOTAL_SERVER_LIMIT', 6000))
SOCKET_CONNECT_SERVER_LIMIT = max(30, _env_int('GTN_SOCKET_CONNECT_SERVER_LIMIT', 300))
SOCKET_TOTAL_SID_LIMIT = max(60, _env_int('GTN_SOCKET_TOTAL_SID_LIMIT', 240))
SOCKET_TOTAL_USER_LIMIT = max(120, _env_int('GTN_SOCKET_TOTAL_USER_LIMIT', 480))
SOCKET_TOTAL_IP_LIMIT = max(240, _env_int('GTN_SOCKET_TOTAL_IP_LIMIT', 1200))
SOCKET_ILLEGAL_KICK_LIMIT = 12
SOCKET_ILLEGAL_WINDOW = 300
SOCKET_ISOLATED_EVENT_SERVER_LIMITS = {
    # Eye tracking is a lossy cosmetic stream.  Keep it out of the aggregate
    # action buckets so ordinary pointer movement cannot block gameplay.
    'skin_look': (max(1000, _env_int('GTN_SOCKET_SKIN_LOOK_SERVER_LIMIT', 24000)), 60),
}
SILENT_RATE_LIMIT_EVENT_NAMES = {
    'skin_look',
}
SOFT_REJECT_EVENT_NAMES = {
    'play_card',
    'response',
    'resolve_choice',
    'v2_ui_response',
    'use_trigger',
    'end_turn',
    'ally_consent_response',
    'request_game_state',
    'draft_pick',
    'select_opening_event',
    'confirm_opening_reveal',
    'submit_event_sub_choice',
    'tutorial_bot_action',
    'solo_play_card',
    'solo_response',
    'solo_resolve_choice',
    'solo_v2_ui_response',
    'solo_use_trigger',
    'solo_end_turn',
    'solo_set_next_draw',
    'solo_undo',
    'solo_redo',
}
AI_TEST_FORMAL_COMBAT_EVENTS = frozenset({
    'play_card',
    'response',
    'resolve_choice',
    'v2_ui_response',
    'use_trigger',
    'end_turn',
})
SOFT_REJECT_CODES = {
    'WAITING_FOR_RESPONSE',
    'PENDING_RESPONSE',
    'PENDING_CHOICE',
    'PENDING_V2_UI',
    'ACTION_BUSY',
    'ACTION_TOO_FAST',
    'NOT_YOUR_TURN',
    'NOT_ACTION_PHASE',
    'STATE_VERSION_OLD',
    'NO_PENDING_CHOICE',
    'CHOICE_CANCELLED',
    'RESPONSE_NOT_EXPECTED',
    'CARD_NOT_PLAYABLE_NOW',
    'TRIGGER_NOT_PLAYABLE_NOW',
    'END_TURN_NOT_ALLOWED_NOW',
    'PREGAME_SEQUENCE_INVALID',
}
SOFT_REJECT_MESSAGES = {
    'WAITING_FOR_RESPONSE': '正在等待反制响应',
    'PENDING_RESPONSE': '正在等待反制响应',
    'PENDING_CHOICE': '正在等待选择操作',
    'PENDING_V2_UI': '正在等待窗口操作',
    'ACTION_BUSY': '对局正在处理上一个操作，请稍后',
    'ACTION_TOO_FAST': '操作过于频繁，请稍后',
    'NOT_YOUR_TURN': '还没轮到你',
    'NOT_ACTION_PHASE': '当前阶段不能这样操作',
    'STATE_VERSION_OLD': '状态已更新，请按当前界面操作',
    'NO_PENDING_CHOICE': '没有待选择操作',
    'CHOICE_CANCELLED': '选择已取消',
    'RESPONSE_NOT_EXPECTED': '没有待响应的操作',
    'CARD_NOT_PLAYABLE_NOW': '这张牌现在不能打出',
    'TRIGGER_NOT_PLAYABLE_NOW': '这个装备现在不能触发',
    'END_TURN_NOT_ALLOWED_NOW': '当前不能结束回合',
    'PREGAME_SEQUENCE_INVALID': '配装或选牌阶段已更新，请按当前界面操作',
}


def _security_player_for_sid(sid):
    return players.get(sid) or {}


def _security_user_id_for_sid(sid):
    player = _security_player_for_sid(sid)
    return player.get('user_id')


def _security_record(kind, message, *, sid=None, severity='medium', extra=None):
    player = _security_player_for_sid(sid)
    user_id = player.get('user_id') if player else None
    event = record_suspicious_event(
        kind,
        message,
        sid=sid,
        user_id=user_id,
        ip=_client_ip(),
        severity=severity,
        extra=extra,
    )
    try:
        admin_event('suspicious', f"{event['severity']} {event['kind']}: {event['message']}", sid=sid, user_id=user_id)
    except Exception:
        pass
    return event


def _security_illegal(
    sid,
    event_name,
    message,
    *,
    severity='medium',
    emit_error=True,
    extra=None,
    count_toward_kick=None,
):
    user_id = _security_user_id_for_sid(sid)
    player = _security_player_for_sid(sid)
    room_id = player.get('room_id') if player else None
    engine_phase = None
    if room_id is not None and room_id in rooms:
        engine_phase = getattr(getattr(rooms.get(room_id), 'engine', None), 'phase', None)
    if count_toward_kick is None:
        count_toward_kick = str(severity or '').strip().lower() not in ('info', 'low')
    count = 0
    should_kick = False
    if count_toward_kick:
        key = f'user:{user_id}' if user_id else f'sid:{sid}'
        count, should_kick = record_illegal_operation(
            key,
            limit=SOCKET_ILLEGAL_KICK_LIMIT,
            window=SOCKET_ILLEGAL_WINDOW,
        )
    extra_payload = dict(extra or {})
    extra_payload.update({
        'hard_illegal': bool(count_toward_kick),
        'counts_toward_kick': bool(count_toward_kick),
        'illegal_count': count,
        'event_name': event_name,
        'room_id': room_id,
        'engine_phase': engine_phase,
    })
    _security_record(
        event_name,
        f'{message} (illegal={count})',
        sid=sid,
        severity=severity,
        extra=extra_payload,
    )
    if emit_error:
        emit('server_error', {'message': message})
    if should_kick:
        _security_record('auto_kick', f'frequent illegal operations after {event_name}', sid=sid, severity='high')
        def _kick_later(target_sid):
            try:
                time.sleep(0.05)
                socketio.emit('kicked', {'reason': f'非法操作过多：{event_name}'}, room=target_sid)
                socketio.server.disconnect(target_sid)
            except Exception:
                pass
        socketio.start_background_task(_kick_later, sid)
        return True
    return False


def _security_rate_limited(sid, event_name):
    """Record a throttled diagnostic without treating rate pressure as tampering."""
    if rate_limiter(f'security-log-rate:{sid}:{event_name}', limit=1, window=10):
        _security_record(
            f'{event_name}_rate',
            'socket event rate limited',
            sid=sid,
            severity='low',
            extra={
                'hard_illegal': False,
                'counts_toward_kick': False,
                'event_name': event_name,
            },
        )


def _soft_reject_context(room=None, pidx=None):
    engine = getattr(room, 'engine', None) if room is not None else None
    return {
        'room_id': getattr(room, 'room_id', None),
        'pidx': pidx,
        'phase': getattr(engine, 'phase', None),
        'current_player': getattr(engine, 'current_player', None),
        'has_pending_response': bool(getattr(engine, 'pending_response', None)) if engine is not None else False,
        'has_pending_choice': bool(getattr(engine, 'pending_choice', None)) if engine is not None else False,
        'has_pending_v2_ui': bool(getattr(engine, 'pending_v2_ui', None)) if engine is not None else False,
    }


def soft_reject(sid, event_name, code, message=None, room=None, pidx=None, send_state=False):
    code = str(code or 'ACTION_BUSY').strip().upper()
    if code not in SOFT_REJECT_CODES:
        code = 'ACTION_BUSY'
    msg = message or SOFT_REJECT_MESSAGES.get(code, '当前操作暂不可用')
    ctx = _soft_reject_context(room, pidx)
    player = players.get(sid) or {}
    user_id = player.get('user_id')
    try:
        admin_event(
            'player',
            (
                f"soft_reject event={event_name} code={code} sid={sid} "
                f"user_id={user_id or '-'} room={ctx.get('room_id')} pidx={pidx} "
                f"phase={ctx.get('phase')} current={ctx.get('current_player')} "
                f"pending_response={ctx.get('has_pending_response')} "
                f"pending_choice={ctx.get('has_pending_choice')} "
                f"pending_v2_ui={ctx.get('has_pending_v2_ui')}"
            ),
            sid=sid,
            user_id=user_id,
            room_id=ctx.get('room_id'),
        )
    except Exception:
        pass
    def _emit_later(target_sid, target_room, target_pidx):
        try:
            socketio.sleep(0)
        except Exception:
            time.sleep(0.01)
        socketio.emit('action_rejected', {'event': event_name, 'code': code, 'message': msg}, room=target_sid)
        socketio.emit('server_error', {'message': msg, 'code': code}, room=target_sid)
        if send_state and target_room is not None:
            if target_pidx is not None and isinstance(target_pidx, int) and target_pidx >= 0:
                send_game_state_to(target_room, target_pidx)
            else:
                broadcast_game_state(target_room)

    try:
        socketio.start_background_task(_emit_later, sid, room, pidx)
    except Exception:
        threading.Thread(target=_emit_later, args=(sid, room, pidx), daemon=True).start()
    return None


def reject_stale_room_event_context(sid, event_name, data, room, pidx=None):
    """Soft-reject an action emitted by UI that belongs to another match."""
    if room is None or not isinstance(data, dict):
        return False
    supplied_room_id = data.get('room_id')
    supplied_match_key = str(data.get('match_key') or '').strip()
    if supplied_room_id in (None, '') and not supplied_match_key:
        return False
    room_id_matches = (
        supplied_room_id in (None, '')
        or str(supplied_room_id) == str(getattr(room, 'room_id', None))
    )
    match_key_matches = (
        not supplied_match_key
        or supplied_match_key == room_match_key(room)
    )
    if room_id_matches and match_key_matches:
        return False
    soft_reject(
        sid,
        event_name,
        'STATE_VERSION_OLD',
        message='旧对局操作已忽略',
        room=room,
        pidx=pidx,
        send_state=True,
    )
    return True


def normalize_soft_reject_code(error):
    text = str(error or '').strip()
    if not text:
        return 'ACTION_BUSY'
    lowered = text.lower()
    if text in ('没有待选择操作', 'No pending choice'):
        return 'NO_PENDING_CHOICE'
    if text in ('选择已取消', 'Choice cancelled'):
        return 'CHOICE_CANCELLED'
    if text in ('没有待响应的操作', 'No pending response'):
        return 'RESPONSE_NOT_EXPECTED'
    if '等待对手反制' in text or '等待反制' in text or 'pending response' in lowered or 'response' in lowered and 'waiting' in lowered:
        return 'PENDING_RESPONSE'
    if '待选择' in text or 'pending choice' in lowered:
        return 'PENDING_CHOICE'
    if '窗口' in text or 'pending ui' in lowered or 'v2' in lowered:
        return 'PENDING_V2_UI'
    if '不是你的回合' in text or 'not your turn' in lowered or '还没轮到' in text:
        return 'NOT_YOUR_TURN'
    if '当前阶段' in text or 'phase' in lowered:
        return 'NOT_ACTION_PHASE'
    if '不能打出' in text or '无法打出' in text or 'not playable' in lowered or 'cannot play' in lowered:
        return 'CARD_NOT_PLAYABLE_NOW'
    if '不能触发' in text or '无法触发' in text or 'trigger' in lowered:
        return 'TRIGGER_NOT_PLAYABLE_NOW'
    if '结束回合' in text or 'end turn' in lowered:
        return 'END_TURN_NOT_ALLOWED_NOW'
    return None


def _try_acquire_room_action(room, sid, event_name, pidx=None):
    lock = getattr(room, 'action_lock', None)
    if lock is None:
        lock = threading.Lock()
        room.action_lock = lock
    if not lock.acquire(timeout=max(0.0, _ROOM_ACTION_LOCK_WAIT_SECONDS)):
        soft_reject(sid, event_name, 'ACTION_BUSY', room=room, pidx=pidx, send_state=True)
        return None
    return lock


def _stamp_pending_interactions(room):
    now = time.time()
    engine = getattr(room, 'engine', None)
    if engine is None:
        return
    for attr in ('pending_response', 'pending_choice', 'pending_v2_ui'):
        pending = getattr(engine, attr, None)
        if isinstance(pending, dict) and '_created_at' not in pending:
            pending['_created_at'] = now


def _socket_rate_allowed(sid, event_name, *, exempt=False):
    isolated_server_limit = SOCKET_ISOLATED_EVENT_SERVER_LIMITS.get(event_name)
    if isolated_server_limit is not None:
        limit, window = SOCKET_EVENT_LIMITS.get(event_name, SOCKET_DEFAULT_LIMIT)
        if not rate_limiter(f'socket:sid:{sid}:{event_name}', limit=limit, window=window):
            return False
        user_id = _security_user_id_for_sid(sid)
        if user_id and not rate_limiter(f'socket:user:{user_id}:{event_name}', limit=limit * 2, window=window):
            return False
        server_limit, server_window = isolated_server_limit
        return rate_limiter(
            f'socket:server:{event_name}',
            limit=server_limit,
            window=server_window,
        )
    if not rate_limiter('socket:server:all', limit=SOCKET_TOTAL_SERVER_LIMIT, window=60):
        return False
    if exempt:
        return True
    if not rate_limiter(f'socket:sid:{sid}:all', limit=SOCKET_TOTAL_SID_LIMIT, window=60):
        return False
    ip = _client_ip()
    if not rate_limiter(f'socket:ip:{ip}:all', limit=SOCKET_TOTAL_IP_LIMIT, window=60):
        return False
    user_id = _security_user_id_for_sid(sid)
    if user_id and not rate_limiter(
        f'socket:user:{user_id}:all',
        limit=SOCKET_TOTAL_USER_LIMIT,
        window=60,
    ):
        return False
    limit, window = SOCKET_EVENT_LIMITS.get(event_name, SOCKET_DEFAULT_LIMIT)
    if not rate_limiter(f'socket:sid:{sid}:{event_name}', limit=limit, window=window):
        return False
    if user_id and not rate_limiter(f'socket:user:{user_id}:{event_name}', limit=limit * 2, window=window):
        return False
    return True


def _mod_settings_result_payload(
    *,
    ok,
    code,
    stage,
    reason,
    request_id='',
    disabled_mods=None,
    requested_disabled_mods=None,
    details=None,
    **extra,
):
    payload = {
        'ok': bool(ok),
        'code': str(code or ''),
        'stage': str(stage or ''),
        'reason': str(reason or ''),
        'request_id': str(request_id or '')[:64],
        'disabled_mods': list(disabled_mods or []),
        'requested_disabled_mods': list(requested_disabled_mods or []),
    }
    if isinstance(details, dict) and details:
        payload['details'] = details
    payload.update(extra)
    return payload


def _emit_mod_settings_result(sid, **kwargs):
    payload = _mod_settings_result_payload(**kwargs)
    socketio.emit('mod_settings_updated', payload, room=sid)
    return payload


def _normalize_mod_settings_client_revision(value):
    if value is None or value == '':
        return None
    if isinstance(value, bool):
        raise ValueError('client_revision must be an integer')
    try:
        revision = int(value)
    except (TypeError, ValueError) as exc:
        raise ValueError('client_revision must be an integer') from exc
    if revision < 0 or revision > 2_147_483_647:
        raise ValueError('client_revision is out of range')
    return revision


def socket_guard(event_name, data=None, *, require_player=True, allow_empty=False, emit_error=True):
    sid = request.sid
    if data is None:
        payload = {}
    elif isinstance(data, dict):
        payload = data
    else:
        _security_illegal(sid, event_name, '参数格式错误', emit_error=emit_error, extra={'data_type': type(data).__name__})
        if event_name == 'update_mod_settings':
            _emit_mod_settings_result(
                sid,
                ok=False,
                code='MOD_SETTINGS_INVALID_PAYLOAD',
                stage='guard',
                reason='模组设置数据格式错误，请刷新页面后重试。',
            )
            return None
        return None
    player = _security_player_for_sid(sid)
    if require_player and sid not in players:
        if event_name == 'update_mod_settings':
            _emit_mod_settings_result(
                sid,
                ok=False,
                code='MOD_SETTINGS_SESSION_EXPIRED',
                stage='guard',
                reason='连接已失效，请重新进入大厅后再保存模组设置。',
            )
            return None
        _security_illegal(sid, event_name, '玩家未登录', emit_error=emit_error)
        return None
    if sid in ai_test_sessions and event_name in AI_TEST_FORMAL_COMBAT_EVENTS:
        socketio.emit('action_rejected', {
            'event': event_name,
            'code': 'STATE_VERSION_OLD',
            'message': '对局状态已更新，请按当前界面操作',
        }, room=sid)
        send_solo_state_with_pending(sid)
        return None
    if not allow_empty and data is None:
        _security_illegal(sid, event_name, '缺少参数', emit_error=emit_error)
        return None
    exempt = is_chat_limit_exempt(player) if event_name == 'chat' else bool(player.get('is_admin_player'))
    if not _socket_rate_allowed(sid, event_name, exempt=exempt):
        if event_name == 'update_mod_settings':
            payload = payload if isinstance(payload, dict) else {}
            _emit_mod_settings_result(
                sid,
                ok=False,
                code='MOD_SETTINGS_RATE_LIMITED',
                stage='guard',
                reason='模组设置操作过于频繁，请稍后再试。',
                request_id=payload.get('request_id'),
                disabled_mods=player.get('disabled_mods', []) if player else [],
                requested_disabled_mods=normalize_disabled_mods(payload.get('disabled_mods')),
            )
            return None
        if event_name in SOFT_REJECT_EVENT_NAMES:
            soft_reject(sid, event_name, 'ACTION_TOO_FAST')
        else:
            _security_rate_limited(sid, event_name)
            if emit_error and event_name not in SILENT_RATE_LIMIT_EVENT_NAMES:
                emit('server_error', {'message': '操作过于频繁', 'code': 'ACTION_TOO_FAST'})
        return None
    if (
        _player_uses_automatic_afk_check(player)
        and event_name not in AFK_ACTIVITY_IGNORED_EVENTS
    ):
        mark_afk_activity(sid)
    return payload


MAX_INSTANCE_ID = 10**12
MAX_CHOICE_INTEGER = 10**6


def validate_instance_id(value, *, name='instance_id', required=True):
    text = validate_str(value, min_len=1 if required else 0, max_len=80, name=name)
    if text and not re.fullmatch(r'[A-Za-z0-9_.:\-]+', text):
        raise ValueError(f'{name} format is invalid')
    if re.fullmatch(r'\d+', text or ''):
        return validate_int(text, minimum=0, maximum=MAX_INSTANCE_ID, name=name)
    return text


def validate_socket_sid(value, *, name='sid'):
    return validate_str(value, min_len=1, max_len=120, pattern=r'[A-Za-z0-9_.:\-]+', name=name)


def validate_card_def_id(value, *, name='def_id'):
    return validate_str(value, min_len=1, max_len=80, pattern=r'[A-Za-z0-9_.:\-/]+', name=name)


def validate_tag_id_list(value, *, name='tags', maximum=12):
    if value is None:
        return []
    if not isinstance(value, list) or len(value) > maximum:
        raise ValueError(f'{name} format is invalid')
    return [
        validate_str(item, min_len=1, max_len=80, pattern=r'[A-Za-z0-9_.:\-/]+', name=name)
        for item in value
    ]

SOLO_TRAINING_MIN_DECK_SIZE = 0
SOLO_TRAINING_MAX_DECK_SIZE = 50


def validate_solo_deck_entries(value, *, name='deck'):
    if (
        not isinstance(value, list)
        or len(value) < SOLO_TRAINING_MIN_DECK_SIZE
        or len(value) > SOLO_TRAINING_MAX_DECK_SIZE
    ):
        raise ValueError(f'{name} must contain {SOLO_TRAINING_MIN_DECK_SIZE}-{SOLO_TRAINING_MAX_DECK_SIZE} cards')
    clean = []
    for index, entry in enumerate(value):
        if isinstance(entry, dict):
            clean.append({
                'def_id': validate_card_def_id(entry.get('def_id'), name=f'{name}[{index}].def_id'),
                'instance_flags': validate_tag_id_list(entry.get('instance_flags'), name=f'{name}[{index}].instance_flags'),
                'disabled_flags': validate_tag_id_list(entry.get('disabled_flags'), name=f'{name}[{index}].disabled_flags'),
            })
        else:
            clean.append(validate_card_def_id(entry, name=f'{name}[{index}]'))
    return clean


def _choice_integer_limit(field_name):
    key = str(field_name or '').rsplit('.', 1)[-1].lower()
    if key == 'instance_id' or key.endswith('_instance_id') or key.endswith('_instance_ids'):
        return MAX_INSTANCE_ID
    return MAX_CHOICE_INTEGER


def validate_choice_payload(choice, *, depth=0, field_name='choice'):
    if choice is None:
        return None
    if depth > 4:
        raise ValueError('choice too deep')
    if isinstance(choice, bool):
        return bool(choice)
    if isinstance(choice, int):
        return validate_int(
            choice,
            minimum=-1,
            maximum=_choice_integer_limit(field_name),
            name=field_name,
        )
    if isinstance(choice, str):
        return validate_str(choice, max_len=120, name=field_name)
    if isinstance(choice, list):
        if len(choice) > 60:
            raise ValueError('choice list too long')
        return [
            validate_choice_payload(item, depth=depth + 1, field_name=field_name)
            for item in choice
        ]
    if isinstance(choice, dict):
        if len(choice) > 30:
            raise ValueError('choice object too large')
        clean = {}
        for key, value in choice.items():
            safe_key = validate_str(key, min_len=1, max_len=64, pattern=r'[A-Za-z0-9_.:\-]+', name='choice key')
            clean[safe_key] = validate_choice_payload(
                value,
                depth=depth + 1,
                field_name=f'{field_name}.{safe_key}',
            )
        return clean
    raise ValueError('choice contains unsupported value')


def record_valid_player_action(room, player_index, action):
    if room is None or player_index is None or player_index < 0:
        return
    counts = getattr(room, '_valid_action_counts', None)
    if not isinstance(counts, dict):
        counts = {}
        room._valid_action_counts = counts
    counts[player_index] = int(counts.get(player_index, 0)) + 1
    if action == 'end_turn':
        getattr(room, '_reputation_timeout_streaks', {}).pop(player_index, None)
    room._last_valid_action = {
        'player_index': player_index,
        'action': action,
        'time': time.time(),
    }


def room_valid_actions_by_side(room):
    counts = getattr(room, '_valid_action_counts', {}) or {}
    if getattr(room, 'mode', '') == '2v2' and hasattr(getattr(room, 'engine', None), 'teams'):
        return [
            sum(int(counts.get(pidx, 0)) for pidx in team)
            for team in getattr(room.engine, 'teams', [[0, 1], [2, 3]])
        ]
    return [int(counts.get(0, 0)), int(counts.get(1, 0))]


def record_player_timeout_reputation(room, player_index):
    if not DB_AVAILABLE or getattr(room, 'ai_match', False):
        return
    streaks = getattr(room, '_reputation_timeout_streaks', None)
    if not isinstance(streaks, dict):
        streaks = room._reputation_timeout_streaks = {}
    streaks[player_index] = int(streaks.get(player_index, 0)) + 1
    if streaks[player_index] < 2:
        return
    profile = room_player_profile(room, room.player_sids[player_index])
    if not profile.get('user_id'):
        return
    serials = getattr(room, '_reputation_timeout_serials', None)
    if not isinstance(serials, dict):
        serials = room._reputation_timeout_serials = {}
    serial = int(serials.get(player_index, 0)) + 1
    account_integrity.apply_match_penalty(
        profile['user_id'], 'consecutive_timeouts',
        f'reputation:timeout:{room_match_key(room)}:{player_index}:{serial}',
        ranked=room_match_type(room) == 'ranked',
    )
    serials[player_index] = serial
    streaks[player_index] = 0
    socketio.start_background_task(refresh_online_reputation)


def ranked_match_eligibility(participants, check_reputation=True, check_availability=True):
    if check_availability and not ranked_availability.ranked_is_open():
        return False, 'ranked_closed'
    participant_meta = list(participants or [])
    if not participant_meta:
        return False, 'missing_participants'
    if any(not meta.get('is_registered_user') or not meta.get('user_id') for meta in participant_meta):
        return False, 'guest_participant'
    if any(str(meta.get('mod_source') or 'official') != 'official' for meta in participant_meta):
        return False, 'community_mod'
    if any(meta.get('entertainment_mods') for meta in participant_meta):
        return False, 'entertainment_mod'
    if check_reputation:
        for meta in participant_meta:
            try:
                value = (account_integrity.get_reputation_profile(meta['user_id'])['value']
                         if DB_AVAILABLE else int(meta.get('reputation', 85)))
            except Exception:
                return False, 'reputation_unavailable'
            if value < 40:
                return False, 'low_reputation'
    return True, ''


def ranked_match_eligibility_for_sids(sids):
    return ranked_match_eligibility([players.get(psid) or {} for psid in sids or []])


def is_room_valid_for_ranking(room, result='finished'):
    if not room or str(result) != 'finished':
        return False, 'abnormal_result'
    if getattr(room, 'ai_match', False):
        return False, 'phelren_ai_match'
    if room_match_type(room) != 'ranked':
        return False, 'casual_match'
    if not getattr(getattr(room, 'engine', None), 'game_over', False):
        return False, 'not_game_over'
    participant_meta = [room_player_profile(room, psid) for psid in getattr(room, 'player_sids', [])]
    eligible, reason = ranked_match_eligibility(
        participant_meta, check_reputation=False, check_availability=False,
    )
    if not eligible:
        return False, reason
    if not bool(getattr(room, '_ended_by_surrender', False)):
        started_ts = getattr(room, 'started_at', None) or getattr(room, 'created_at', time.time())
        if time.time() - started_ts < RANKING_MIN_DURATION_SECONDS:
            return False, 'too_short'
        side_counts = room_valid_actions_by_side(room)
        if len(side_counts) < 2 or any(count < RANKING_MIN_ACTIONS_PER_SIDE for count in side_counts[:2]):
            return False, 'not_enough_actions'
    return True, ''


def is_room_valid_for_stats(room, result='finished'):
    if not room or str(result) != 'finished':
        return False
    if not getattr(getattr(room, 'engine', None), 'game_over', False):
        return False
    if getattr(room, 'ai_match', False):
        return False
    if getattr(room, 'mode', '') not in ('1v1', '2v2'):
        return False
    participant_meta = [room_player_profile(room, psid) for psid in getattr(room, 'player_sids', [])]
    if not any(meta.get('is_registered_user') for meta in participant_meta):
        return False
    if any(meta.get('entertainment_mods') for meta in participant_meta):
        return False
    if bool(getattr(room, '_ended_by_surrender', False)):
        return True
    started_ts = getattr(room, 'started_at', None) or getattr(room, 'created_at', time.time())
    if time.time() - started_ts < RANKING_MIN_DURATION_SECONDS:
        return False
    side_counts = room_valid_actions_by_side(room)
    return len(side_counts) >= 2 and all(count >= RANKING_MIN_ACTIONS_PER_SIDE for count in side_counts[:2])


def _set_account_session(user):
    if not user:
        return
    session.permanent = True
    session['user_id'] = user['id']
    session['username'] = user['username']
    session['password_changed_at'] = user.get('password_changed_at') or ''


def _clear_account_session():
    session.pop('user_id', None)
    session.pop('username', None)
    session.pop('password_changed_at', None)
    session.pop('feedback_handling_csrf', None)
    session.pop('title_editor_csrf', None)
    session.pop('community_csrf', None)
    session.pop('community_ops_csrf', None)


def _account_session_is_current(user):
    if not user:
        return False
    session_stamp = str(session.get('password_changed_at') or '')
    user_stamp = str(user.get('password_changed_at') or '')
    return session_stamp == user_stamp


def _disconnect_account_sockets(user_id, reason, code='account_session_invalidated'):
    try:
        uid = int(user_id)
    except (TypeError, ValueError):
        return 0
    with _lock:
        sids = [sid for sid, player in players.items() if player.get('user_id') == uid]
    payload = {'reason': reason, 'code': code}
    for sid in sids:
        try:
            socketio.emit('account_session_replaced', payload, room=sid)
            socketio.emit('kicked', payload, room=sid)
            socketio.server.disconnect(sid)
        except Exception as exc:
            admin_event('error', f'account session disconnect failed: {exc}', sid=sid)
    return len(sids)


def _attach_remember_cookie(response, user):
    if not DB_AVAILABLE or not user:
        return response
    token = create_remember_token(user.get('id'))
    if token:
        response.set_cookie(
            REMEMBER_COOKIE_NAME,
            token,
            max_age=60 * 60 * 24 * 60,
            httponly=True,
            secure=bool(app.config.get('SESSION_COOKIE_SECURE')),
            samesite='Lax',
        )
    return response


def _clear_remember_cookie(response):
    if DB_AVAILABLE:
        try:
            revoke_remember_token(request.cookies.get(REMEMBER_COOKIE_NAME, ''))
        except Exception as exc:
            admin_event('error', f'failed to revoke remember token: {exc}')
    response.delete_cookie(
        REMEMBER_COOKIE_NAME,
        secure=bool(app.config.get('SESSION_COOKIE_SECURE')),
        samesite='Lax',
    )
    return response


def _current_account_user(allow_remember=True):
    if not DB_AVAILABLE:
        return None
    user = get_user_by_id_for_session(session.get('user_id'))
    if user:
        if user.get('deleted') or user.get('banned'):
            _clear_account_session()
            return None
        if not _account_session_is_current(user):
            _clear_account_session()
            return None
        _set_account_session(user)
        return user
    _clear_account_session()
    if not allow_remember:
        return None
    user = verify_remember_token(request.cookies.get(REMEMBER_COOKIE_NAME, ''))
    if user:
        if user.get('deleted') or user.get('banned'):
            return None
        _set_account_session(user)
        return user
    return None


def _rate_limited(ip, bucket, limit=3, window=60):
    return not rate_limiter(
        f'community:{str(bucket or "unknown")}:{str(ip or "unknown")}',
        limit=limit,
        window=window,
    )


def _json_error(message, status=400, **extra):
    payload = {'success': False, 'error': str(message)}
    payload.update(extra)
    return jsonify(payload), status


def _bounded_credential_from_request(field, *, max_length=128):
    data = request.get_json(silent=True)
    if not isinstance(data, dict):
        return None
    value = data.get(field, '')
    if not isinstance(value, str) or len(value) > max_length:
        return None
    return value


def _current_account_identity():
    user = _current_account_user()
    if not user:
        return None, ''
    return user.get('id'), str(user.get('username') or '')


def _current_account_can_manage_all_community_mods():
    profile = get_special_account_profile(session.get('username') or '')
    return bool(profile and profile.get('is_admin_player'))


def _require_account_json():
    user_id, username = _current_account_identity()
    if not user_id:
        return None, None, _json_error('请先登录账号', 401)
    return user_id, username, None


def _require_staff_account_json():
    user_id, username, error = _require_account_json()
    if error:
        return None, None, error
    try:
        allowed = bool(feedback_is_staff(user_id))
    except Exception:
        allowed = False
    if not allowed:
        return None, None, _json_error('权限不足', 403)
    return user_id, username, None


def _report_target_user(target_user_id=None, target_username=''):
    target = None
    if target_user_id not in (None, ''):
        target = get_user_by_id(target_user_id)
    if target is None and target_username:
        target = get_user_by_username(target_username)
    if target:
        return target.get('id'), target.get('username')
    try:
        return int(target_user_id), str(target_username or '')
    except (TypeError, ValueError):
        return None, str(target_username or '')[:80]


def _collect_report_evidence(object_type, object_id, reporter_user_id=None):
    evidence = [{
        'evidence_type': 'request',
        'data': {
            'object_type': object_type,
            'object_id': object_id,
            'reporter_user_id': reporter_user_id,
            'ip': _client_ip(),
            'time': iso_now(),
        },
    }]
    try:
        if object_type == 'chat_message':
            context = get_chat_message_with_context(object_id, context_limit=10)
            if context:
                evidence.append({'evidence_type': 'chat_context', 'data': context})
        elif object_type in ('match', 'replay'):
            oid = str(object_id)
            with _lock:
                history_match = next((item for item in MATCH_HISTORY if str(item.get('room_id')) == oid or str(item.get('id', '')) == oid), None)
                if history_match:
                    evidence.append({'evidence_type': 'match_summary', 'data': history_match})
                if oid.isdigit() and int(oid) in rooms:
                    room = rooms[int(oid)]
                    evidence.append({'evidence_type': 'active_room', 'data': {
                        'room_id': room.room_id,
                        'mode': room.mode,
                        'phase': getattr(room.engine, 'phase', ''),
                        'round': getattr(room.engine, 'round_num', 0),
                        'players': [room_player_nickname(room, psid) for psid in room.player_sids],
                    }})
        elif object_type == 'player':
            with _lock:
                target = str(object_id)
                for psid, player in players.items():
                    if target in {psid, str(player.get('user_id') or ''), str(player.get('nickname') or '')}:
                        evidence.append({'evidence_type': 'player_snapshot', 'data': public_player_info(psid, player)})
                        break
    except Exception as exc:
        evidence.append({'evidence_type': 'collection_error', 'data': {'error': str(exc)[:300]}})
    return evidence


def _online_sids_for_user(user_id=None, username=''):
    found = []
    key = normalize_username_key(username) if username else ''
    for sid, player in players.items():
        if user_id and player.get('user_id') == user_id:
            found.append(sid)
        elif key and normalize_username_key(player.get('nickname', '')) == key:
            found.append(sid)
    return found


def _apply_report_moderation_action(report_detail, moderation_action, duration_seconds=0, note='', party='target'):
    action = str(moderation_action or 'none').strip().lower()
    if action == 'none' or not report_detail:
        return
    party = 'reporter' if str(party or '').strip().lower() == 'reporter' else 'target'
    target_user_id = report_detail.get(f'{party}_user_id')
    target_username = report_detail.get(f'{party}_username') or ''
    if action == 'mute' and target_user_id:
        seconds = max(60, min(int(duration_seconds or 600), 60 * 60 * 24 * 1000))
        set_user_mute(target_user_id, target_username, seconds, note, session.get('username') or ADMIN_PLAYER_DISPLAY_NAME)
        for sid in _online_sids_for_user(target_user_id, target_username):
            mute_user(chat_mute_key(sid, players.get(sid, {})), seconds, note)
            socketio.emit('server_error', muted_error_payload(seconds, message='你已被管理员禁言'), room=sid)
    elif action == 'ban' and (target_user_id or target_username):
        target = target_user_id or target_username
        try:
            duration = int(duration_seconds or 0) if str(duration_seconds or '').strip() else None
        except (TypeError, ValueError):
            duration = None
        user, _ = admin_set_user_ban(target, True, note, duration_seconds=duration)
        clear_leaderboard_cache()
        status = get_user_ban_status(user_id=(user or {}).get('id'), username=target_username) if user else {'banned': True, 'reason': note, 'remaining_seconds': duration, 'permanent': duration is None}
        for sid in _online_sids_for_user(target_user_id, target_username):
            socketio.emit('server_error', {'message': ban_error_payload(status).get('reason', '账号已被封禁')}, room=sid)
            socketio.emit('kicked', {'reason': 'account banned'}, room=sid)
            socketio.server.disconnect(sid)
    elif action == 'warn':
        try:
            duration = int(duration_seconds or 0)
        except (TypeError, ValueError):
            duration = 0
        if duration <= 0:
            duration = 60 * 60
        try:
            expires_at = (datetime.now(timezone.utc).replace(microsecond=0) + timedelta(seconds=duration)).isoformat().replace('+00:00', 'Z')
        except Exception:
            expires_at = ''
        payload = {
            'message': note or '请注意游戏内行为',
            'expires_at': expires_at,
            'duration_seconds': duration,
        }
        for sid in _online_sids_for_user(target_user_id, target_username):
            socketio.emit('account_warning', payload, room=sid)
            socketio.emit('server_error', {'message': f'管理员警告：{payload["message"]}'}, room=sid)


def _notify_user_warning_record(item, active=True):
    if not item:
        return 0
    payload = {
        'id': item.get('id'),
        'message': item.get('reason') or '请注意游戏内行为',
        'expires_at': item.get('expires_at'),
        'created_at': item.get('created_at'),
    }
    with _lock:
        target_sids = list(_online_sids_for_user(item.get('user_id'), item.get('username') or ''))
    event_name = 'account_warning' if active else 'account_warning_removed'
    for sid in target_sids:
        socketio.emit(event_name, payload, room=sid)
    return len(target_sids)


CONTENT_DISABLE_SCOPES = ('all', '1v1', '2v2', 'urf', 'random_deck', 'solo', 'tutorial')
CONTENT_DISABLE_CACHE_SECONDS = 5.0
CONTENT_DISABLE_FORCE_CARD_IDS = frozenset(BUILTIN_SETUP_CARD_IDS | {'Sewage'})
_CONTENT_DISABLE_CACHE = {'ts': 0.0, 'rows': []}
_CONTENT_DISABLE_CACHE_LOCK = threading.Lock()


def resolve_disabled_mods_payload(data, fallback=None, require_explicit=False):
    if not isinstance(data, dict):
        raise ValueError('模组设置格式错误')
    if 'disabled_mods' not in data:
        if require_explicit:
            raise ValueError('模组设置缺少 disabled_mods')
        return normalize_disabled_mods(fallback) if fallback is not None else default_disabled_mods()
    value = data.get('disabled_mods')
    if not isinstance(value, (str, list, tuple, set)):
        raise ValueError('disabled_mods 必须是列表或逗号分隔文本')
    return normalize_disabled_mods(value)


# Resolve live host bindings at call time, as these functions did before the split.
_mod_loadout_runtime = ModLoadoutRuntime(ModLoadoutPorts(
    card_defs=lambda: CARD_DEFS,
    community_card_sources=lambda: COMMUNITY_CARD_SOURCES,
    content_disable_cache=lambda: _CONTENT_DISABLE_CACHE,
    content_disable_lock=lambda: _CONTENT_DISABLE_CACHE_LOCK,
    content_disable_lock_timeout=lambda: _PUBLIC_DATA_CACHE_LOCK_TIMEOUT,
    content_disable_cache_seconds=lambda: CONTENT_DISABLE_CACHE_SECONDS,
    wait_acquire=lambda lock, timeout: _green_wait_acquire(lock, timeout),
    db_available=lambda: DB_AVAILABLE,
    list_content_disables=lambda: list_content_disables(),
    now=lambda: time.time(),
    parse_isoformat=lambda text: datetime.fromisoformat(text),
    admin_event=lambda kind, message: admin_event(kind, message),
    error_card_id=lambda: ERROR_CARD_ID,
    shared_card_ids=lambda: ALL_MOD_SHARED_CARD_IDS,
    builtin_setup_card_ids=lambda: BUILTIN_SETUP_CARD_IDS,
    vanilla_mod_filename=lambda: VANILLA_MOD_FILENAME,
    required_card_types=lambda: REQUIRED_CARD_TYPES,
    draft_ratio=lambda: DRAFT_RATIO,
    card_def_type=lambda: CardDef,
    apply_card_i18n_defaults=lambda cards: apply_card_i18n_defaults(cards),
    deepcopy_names=lambda names: copy.deepcopy(names),
    load_all_mods=lambda: load_all_mods(),
    sort_mods_for_display=lambda mods: sort_mods_for_display(mods),
    mod_category=lambda mod: mod_category(mod),
    normalize_community_mod_entries=lambda value: _normalize_community_mod_entries(value),
    normalize_community_hash=lambda value: _normalize_community_hash(value),
    normalize_mod_source=lambda value: normalize_mod_source(value),
    community_combined_hash=lambda entries: _community_combined_hash(entries),
    community_combined_names=lambda entries: _community_combined_names(entries),
    reload_mod_card_defs=lambda: reload_mod_card_defs(),
    load_community_mod=lambda url, digest: load_community_mod(url, digest),
    normalize_disabled_mods=lambda value: normalize_disabled_mods(value),
    normalize_pvp_match_mode=lambda value: normalize_pvp_match_mode(value),
    player_match_mode=lambda player: player_match_mode(player),
    pvp_match_mode_parts=lambda mode: pvp_match_mode_parts(mode),
    normalize_card_flags=lambda flags: normalize_card_flags(flags),
    normalize_card_flag=lambda flag: normalize_card_flag(flag),
    build_v2_loadout=lambda mods: build_v2_loadout(mods),
    sha256_json=lambda payload: sha256_json(payload),
    resolve_community_loadout=lambda data: resolve_community_loadout(data),
    runtime_disabled_content=lambda mode: runtime_disabled_content(mode),
    apply_runtime_content_filter=lambda cards, mode: apply_runtime_content_filter(cards, mode),
    resolve_disabled_mods_payload=lambda data, fallback=None, require_explicit=False: resolve_disabled_mods_payload(
        data, fallback=fallback, require_explicit=require_explicit,
    ),
    build_mod_loadout=lambda: build_mod_loadout,
))

_community_request_fields = _mod_loadout_runtime._community_request_fields
_community_upload_order = _mod_loadout_runtime._community_upload_order
merge_community_mod_to_card_defs = _mod_loadout_runtime.merge_community_mod_to_card_defs
resolve_community_loadout = _mod_loadout_runtime.resolve_community_loadout
invalidate_content_disable_cache = _mod_loadout_runtime.invalidate_content_disable_cache
active_content_disables = _mod_loadout_runtime.active_content_disables
runtime_disabled_content = _mod_loadout_runtime.runtime_disabled_content
runtime_disabled_mod_card_ids = _mod_loadout_runtime.runtime_disabled_mod_card_ids
apply_runtime_content_filter = _mod_loadout_runtime.apply_runtime_content_filter
runtime_card_pool_issue = _mod_loadout_runtime.runtime_card_pool_issue
get_enabled_mod_card_type_counts = _mod_loadout_runtime.get_enabled_mod_card_type_counts
has_required_mod_card_types = _mod_loadout_runtime.has_required_mod_card_types
ensure_valid_disabled_mods = _mod_loadout_runtime.ensure_valid_disabled_mods
get_allowed_card_ids = _mod_loadout_runtime.get_allowed_card_ids
get_card_mod_sources = _mod_loadout_runtime.get_card_mod_sources
entertainment_mod_filenames = _mod_loadout_runtime.entertainment_mod_filenames
disabled_entertainment_mod_filenames = _mod_loadout_runtime.disabled_entertainment_mod_filenames
hidden_disabled_entertainment_card_ids = _mod_loadout_runtime.hidden_disabled_entertainment_card_ids
get_all_mod_shared_card_memberships = _mod_loadout_runtime.get_all_mod_shared_card_memberships
register_v2_loadout_cards = _mod_loadout_runtime.register_v2_loadout_cards
build_mod_loadout = _mod_loadout_runtime.build_mod_loadout
apply_mod_loadout_to_player = _mod_loadout_runtime.apply_mod_loadout_to_player
resolve_mod_loadout_payload = _mod_loadout_runtime.resolve_mod_loadout_payload
player_mod_preference_payload = _mod_loadout_runtime.player_mod_preference_payload


def resolve_player_match_mode_loadout(player, match_mode):
    return resolve_mod_loadout_payload(
        {},
        fallback_payload=player_mod_preference_payload(player, match_mode),
    )


def refresh_player_mod_unlock_state(player, force=False):
    """Refresh the cached casual-unlock state for one online player."""
    if not player:
        return mod_unlocks.guest_state()
    if not force and isinstance(player.get('mod_unlock_state'), dict):
        return player['mod_unlock_state']
    user_id = player.get('user_id') if player.get('is_registered_user') else None
    try:
        state = mod_unlocks.load_state(user_id)
    except Exception as exc:
        admin_event('error', f"failed to load mod unlock state user={user_id or '-'}: {exc}")
        state = player.get('mod_unlock_state') if isinstance(player.get('mod_unlock_state'), dict) else mod_unlocks.guest_state()
    player['mod_unlock_state'] = state
    return state


def player_mod_unlock_state(player, refresh=False):
    return refresh_player_mod_unlock_state(player, force=bool(refresh))


def player_has_pending_mod_unlock(player):
    return bool(player_mod_unlock_state(player).get('has_pending_choice'))


def mod_unlock_required_for_match_mode(player, match_mode=None):
    canonical = normalize_pvp_match_mode(match_mode or player_match_mode(player))
    if canonical not in MOD_DRAW_MATCH_MODES:
        return False
    return player_has_pending_mod_unlock(player)


from gtn.application.room_match_loadout import RoomMatchLoadoutPorts, RoomMatchLoadoutRuntime


# Like the previous global lookups, resolve each host binding at the point of use.
_room_match_loadout_runtime = RoomMatchLoadoutRuntime(RoomMatchLoadoutPorts(
    player_mod_unlock_state=lambda: player_mod_unlock_state,
    entertainment_mod_filenames=lambda: entertainment_mod_filenames,
    casual_shared_mod_profile=lambda: casual_shared_mod_profile,
    players=lambda: players,
    casual_shared_mod_signature=lambda: casual_shared_mod_signature,
    normalize_pvp_match_mode=lambda: normalize_pvp_match_mode,
    mod_draw_match_modes=lambda: MOD_DRAW_MATCH_MODES,
    same_casual_shared_mod_preference=lambda: same_casual_shared_mod_preference,
    player_loadout_hash=lambda: player_loadout_hash,
    player_match_mode=lambda: player_match_mode,
    pvp_match_mode_parts=lambda: pvp_match_mode_parts,
    normalize_disabled_mods=lambda: normalize_disabled_mods,
    official_mod_filenames=lambda: mod_unlocks.official_mod_filenames,
    load_all_mods=lambda: load_all_mods,
    resolve_community_loadout=lambda: resolve_community_loadout,
    build_mod_loadout=lambda: build_mod_loadout,
    build_casual_mode_loadout=lambda: build_casual_mode_loadout,
    apply_mod_loadout_to_player=lambda: apply_mod_loadout_to_player,
    deepcopy=lambda: copy.deepcopy,
    validated_match_allowed_card_ids=lambda: validated_match_allowed_card_ids,
    capture_room_match_loadout=lambda: capture_room_match_loadout,
    apply_runtime_content_filter=lambda: apply_runtime_content_filter,
    room_match_mode=lambda: room_match_mode,
))

casual_shared_mod_profile = _room_match_loadout_runtime.casual_shared_mod_profile
casual_shared_mod_signature = _room_match_loadout_runtime.casual_shared_mod_signature
same_casual_shared_mod_preference = _room_match_loadout_runtime.same_casual_shared_mod_preference


def _rank_tier_of_player(player):
    """段位：注册用户取 users.rank_tier（缓存于 player），否则按最低段。"""
    try:
        tier = int(player.get('rank_tier') or 0)
    except (TypeError, ValueError):
        tier = 0
    return tier if tier > 0 else 1


def _rank_state_of_player(player):
    """(段位序号, 段位分)：升段局/0分局段位差规则用。player 缓存段位，分数查库。"""
    tier = _rank_tier_of_player(player)
    uid = player.get('user_id') or player.get('id')
    try:
        if DB_AVAILABLE and uid:
            states = get_user_rank_states([int(uid)])
            state = states.get(int(uid))
            if state:
                return int(state[0] or tier), int(state[1] or 0)
    except Exception:
        pass
    return tier, 0


def _rank_player_user_id(player):
    try:
        return int((player or {}).get('user_id') or (player or {}).get('id') or 0)
    except (TypeError, ValueError):
        return 0


def rank_guardian_ids():
    """总榜前 N 名的 user_id 集合（段位差规则的例外白名单）。

    榜单口径与 /api/leaderboard?scope=total 完全一致（同一个 list_leaderboard）。
    查库失败时返回空集合——例外失效、退回原来的限制，不会放开规则。
    """
    now = time.time()
    with _RANK_GUARDIAN_CACHE_LOCK:
        if _RANK_GUARDIAN_CACHE['ids'] and now - float(_RANK_GUARDIAN_CACHE['ts'] or 0.0) < _RANK_GUARDIAN_CACHE_SECONDS:
            return _RANK_GUARDIAN_CACHE['ids']
    try:
        ids = frozenset(db_module.list_leaderboard_ids(limit=RANK_GUARDIAN_LIMIT, scope='total'))
    except Exception as exc:
        print(f"[rank] guardian list failed: {exc}", flush=True)
        return frozenset()
    with _RANK_GUARDIAN_CACHE_LOCK:
        _RANK_GUARDIAN_CACHE['ts'] = now
        _RANK_GUARDIAN_CACHE['ids'] = ids
    return ids


def _rank_guardian_pair_exempt(player_a, player_b):
    """总榜前十之间互相对战：升段局/0分局的段位差限制不生效。

    只放行「双方都在前十」的情况；任一方掉出前十就恢复原限制。
    """
    uid_a = _rank_player_user_id(player_a)
    uid_b = _rank_player_user_id(player_b)
    if not uid_a or not uid_b or uid_a == uid_b:
        return False
    guardians = rank_guardian_ids()
    return bool(guardians) and uid_a in guardians and uid_b in guardians


def _rank_match_block_reason(player_a, player_b):
    """排位段位差拦截原因：None=允许。

    - rank_tier_gap（2026-10-02，2026-10-21 取消）：legendary 与 common 的
      对战限制已移除——任何段位都可以互相邀战。
    - rank_risk_gap（2026-10-18，10-19 调整为 3 小段）：升段局（段位分打满）或
      0分局（段位分为0）不得与低于自己超过 3 小段的对战——低段方主动邀请同样拦截。
      例外（2026-11-11）：总榜前十之间互相对战不受此限（前十本来就互相打，
      段位差再大也允许），任一方掉出前十即恢复限制。
    1v1 直比；2v2 由调用方取「双方最高与最低」两侧各比一次。"""
    from gtn.rules import rank_system as _rs
    if _rank_guardian_pair_exempt(player_a, player_b):
        return None
    sa, sb = _rank_state_of_player(player_a), _rank_state_of_player(player_b)
    for (my_tier, my_points), (opp_tier, _opp_points) in ((sa, sb), (sb, sa)):
        at_risk = my_points >= _rs.rank_cap(my_tier) or my_points <= 0
        if at_risk and my_tier - opp_tier > 3:
            return 'rank_risk_gap'
    return None


def _rank_match_blocked(player_a, player_b):
    return _rank_match_block_reason(player_a, player_b) is not None


def _rank_match_block_message(reason):
    return {
        'rank_tier_gap': '段位差距过大：传奇及以上不能与普通段位对战',
        'rank_risk_gap': '升段局与0分局不能与低于自己超过3小段的玩家对战',
    }.get(str(reason or ''), '段位差距过大，无法开始对局')


same_match_mod_preference = _room_match_loadout_runtime.same_match_mod_preference
build_casual_mode_loadout = _room_match_loadout_runtime.build_casual_mode_loadout
apply_casual_mode_loadout_to_player = _room_match_loadout_runtime.apply_casual_mode_loadout_to_player


def validated_match_allowed_card_ids(player, runtime_mode):
    player = player or {}
    stored = set(player.get('allowed_card_ids') or [])
    if str(player.get('mod_source') or 'official') != 'community':
        disabled_value = player.get('disabled_mods') if 'disabled_mods' in player else None
        disabled_mods = normalize_disabled_mods_with_default(disabled_value)
        expected = set(get_allowed_card_ids(disabled_mods))
        stored = expected
    elif not stored:
        raise ValueError('社区模组牌池尚未加载，请重新进入大厅')
    return apply_runtime_content_filter(stored, runtime_mode)


def player_loadout_hash(player):
    if not player:
        return ''
    return player.get('loadout_hash') or player.get('mods_hash') or ''


player_mod_match_payload = _room_match_loadout_runtime.player_mod_match_payload
capture_room_match_loadout = _room_match_loadout_runtime.capture_room_match_loadout
resolve_room_rematch_loadout = _room_match_loadout_runtime.resolve_room_rematch_loadout
casual_room_shared_profile_for_room = _room_match_loadout_runtime.casual_room_shared_profile_for_room


def mod_draw_ban_limit(room):
    return int(MOD_DRAW_BAN_LIMITS.get(getattr(room, 'mode', '1v1'), 1))


def mod_draw_protect_limit(room):
    return int(MOD_DRAW_PROTECT_LIMIT)


def _normalize_mod_draw_selection(room, raw_bans, raw_protections, pidx):
    """归一化禁用/保留选择：候选内去重、限上限；同一模组同席不可既禁又留（保留优先）。"""
    candidates = set(getattr(room, 'mod_draw_candidates', []) or [])
    protections = []
    for item in (raw_protections if isinstance(raw_protections, (list, tuple)) else ()):
        name = str(item or '').strip()
        if not name or name not in candidates or name in protections:
            continue
        protections.append(name)
    protections = protections[:mod_draw_protect_limit(room)]
    banned = []
    for item in (raw_bans if isinstance(raw_bans, (list, tuple)) else ()):
        name = str(item or '').strip()
        if not name or name not in candidates or name in banned or name in protections:
            continue
        banned.append(name)
    banned = banned[:mod_draw_ban_limit(room)]
    return banned, protections


def mod_draw_mod_payload(filename):
    name = filename
    name_cn = filename
    name_en = filename
    info = None
    for mod in load_all_mods():
        if str(getattr(mod, 'filename', '') or '') != filename:
            continue
        info = getattr(mod, 'info', None)
        break
    if info is not None:
        name = str(getattr(info, 'name', '') or filename)
        name_cn = str(getattr(info, 'name_cn', '') or name)
        name_en = str(getattr(info, 'name_en', '') or name)
    return {
        'filename': filename,
        'name': name,
        'name_cn': name_cn,
        'name_en': name_en,
    }


def mod_draw_state_payload(room, pidx, *, skipped=False, only_vanilla=False, now=None):
    now = float(now if now is not None else time.time())
    deadline = None
    if hasattr(room, 'pregame_deadlines'):
        deadline = room.pregame_deadlines.get((-1, 'mod_draw'))
    remaining = None
    if deadline is not None:
        remaining = int(math.ceil(max(0.0, float(deadline) - now)))
    bans = getattr(room, 'mod_draw_bans', {}) or {}
    protections = getattr(room, 'mod_draw_protections', {}) or {}
    submitted = getattr(room, 'mod_draw_submitted', {}) or {}
    return {
        'room_id': room.room_id,
        'match_key': room_match_key(room),
        'mode': room.mode,
        **room_match_payload(room),
        'your_id': pidx,
        'player_names': list(getattr(room.engine, 'player_names', []) or []),
        'candidates': [
            mod_draw_mod_payload(filename)
            for filename in (getattr(room, 'mod_draw_candidates', []) or [])
        ],
        'bans': {
            # 只下发自己的禁用清单——不再向对局双方泄露彼此的选择；
            # 其他玩家只给数量（ban_counts），最终启用清单由服务器结算
            str(pidx): list(bans.get(pidx, []) or []),
        },
        'ban_counts': {
            str(index): len(list(values or []))
            for index, values in bans.items()
        },
        'protections': {
            str(pidx): list(protections.get(pidx, []) or []),
        },
        'protection_counts': {
            str(index): len(list(values or []))
            for index, values in protections.items()
        },
        'submitted': {
            str(index): bool(value)
            for index, value in submitted.items()
        },
        'max_bans': mod_draw_ban_limit(room),
        'max_protections': mod_draw_protect_limit(room),
        'your_bans': list(bans.get(pidx, []) or []),
        'your_protections': list(protections.get(pidx, []) or []),
        'remaining': remaining,
        'total': MOD_DRAW_TIMEOUT_SECONDS,
        'paused': _room_has_blocking_disconnect(room),
        'skipped': bool(skipped),
        'only_vanilla': bool(only_vanilla),
        **room_mod_payload(room),
    }


def send_mod_draw_state(room, targets=None):
    if not getattr(room, 'mod_draw_active', False):
        return
    if targets is None:
        targets = range(len(getattr(room, 'player_sids', []) or []))
    for pidx in targets:
        if pidx < 0 or pidx >= len(room.player_sids):
            continue
        sid = room.player_sids[pidx]
        if not room_player_session_is_current(room, sid):
            continue
        socketio.emit('mod_draw_state', mod_draw_state_payload(room, pidx), room=sid)




# ---------------------------------------------------------------------------
# 操纵现实（2026-10-24）：开局随机三个全局事件，双方各可 ban 一个。
# ---------------------------------------------------------------------------

REALITY_BAN_SECONDS = 30


def _begin_reality_ban_locked(room):
    import random as _random
    from gtn.rules.reality_events import REALITY_EVENTS, REALITY_EVENT_COUNT
    candidates = sorted(_random.sample(list(REALITY_EVENTS.keys()), REALITY_EVENT_COUNT))
    room.reality_ban_active = True
    room.reality_candidates = candidates
    room.reality_bans = {}
    room.reality_submitted = {}
    if hasattr(room, 'pregame_deadlines'):
        room.pregame_deadlines[(-1, 'reality_ban')] = time.time() + REALITY_BAN_SECONDS
    record_room_replay_keyframe(room, 'reality_ban_start')
    for pidx in range(len(room.player_sids)):
        send_reality_ban_state(room, pidx)


def send_reality_ban_state(room, pidx=None):
    from gtn.rules.reality_events import REALITY_EVENTS
    candidates = list(getattr(room, 'reality_candidates', []) or [])
    payload = {
        'candidates': [
            {'id': cid, **{k: v for k, v in REALITY_EVENTS.get(cid, {}).items()}}
            for cid in candidates
        ],
        'submitted': dict(getattr(room, 'reality_submitted', {}) or {}),
        'bans': {str(k): v for k, v in (getattr(room, 'reality_bans', {}) or {}).items()},
        'deadline': (getattr(room, 'pregame_deadlines', {}) or {}).get((-1, 'reality_ban')),
    }
    targets = range(len(room.player_sids)) if pidx is None else [pidx]
    for index in targets:
        sid = room.player_sids[index]
        emit_room_game_phase(room, sid, 'reality_ban', **payload)


def _complete_reality_ban_locked(room):
    if not getattr(room, 'reality_ban_active', False):
        return False
    room.reality_ban_active = False
    candidates = list(getattr(room, 'reality_candidates', []) or [])
    banned = set()
    for ban in (getattr(room, 'reality_bans', {}) or {}).values():
        if ban:
            banned.add(int(ban))
    active = [cid for cid in candidates if cid not in banned]
    room.reality_last_result = {
        'candidates': candidates,
        'banned': sorted(banned),
        'active': active,
        'completed_at': iso_now(),
    }
    if hasattr(room, 'pregame_deadlines'):
        room.pregame_deadlines.pop((-1, 'reality_ban'), None)
    room.reality_candidates = []
    room.reality_bans = {}
    room.reality_submitted = {}
    try:
        room.engine.reality_events = set(int(x) for x in active)
    except Exception as exc:
        admin_event('error', f'reality apply failed: {exc}')
    for sid in room.player_sids:
        emit_room_game_phase(room, sid, 'reality_ban_complete', **{
            'candidates': candidates,
            'banned': sorted(banned),
            'active': list(active),
        })
    record_room_replay_action(room, 'reality_events', None, {'active': list(active)})
    _casual_room_begin_event_select(room)
    return True


@socketio.on('reality_ban_pick')
def on_reality_ban_pick(data):
    sid = request.sid
    data = socket_guard('reality_ban_pick', data, require_player=True, allow_empty=True)
    if data is None:
        return
    with _lock:
        player = players.get(sid)
        room = rooms.get(player.get('room_id')) if player else None
        if room is None or not getattr(room, 'reality_ban_active', False):
            emit('server_error', {'message': '本局不在操纵现实阶段', 'reason': 'reality_ban_inactive'})
            return
        pidx = room.player_index(sid)
        if pidx < 0 or not room_player_session_is_current(room, sid):
            return
        if (getattr(room, 'reality_submitted', {}) or {}).get(pidx):
            emit('server_error', {'message': '已提交禁用，无法再修改', 'reason': 'reality_ban_submitted'})
            return
        raw = (data or {}).get('ban')
        try:
            ban_id = int(raw) if raw else 0
        except (TypeError, ValueError):
            ban_id = 0
        if ban_id and ban_id not in (getattr(room, 'reality_candidates', []) or []):
            emit('server_error', {'message': '无效的禁用事件', 'reason': 'reality_ban_invalid'})
            return
        # 每人最多 ban 一个（0 = 跳过）。
        room.reality_bans[pidx] = ban_id or None
        room.reality_submitted[pidx] = True
        send_reality_ban_state(room)
        submitted = getattr(room, 'reality_submitted', {}) or {}
        if all(bool(submitted.get(index)) for index in range(len(room.player_sids))):
            _complete_reality_ban_locked(room)


# Late-bound callbacks preserve app's existing hook and monkeypatch points.
_EVENT_SELECT_PORTS = _match_launch.EventSelectPorts(
    record_replay_keyframe=lambda room, label: record_room_replay_keyframe(room, label),
    emit_game_phase=lambda room, sid, phase: emit_room_game_phase(room, sid, phase),
    send_event_state=lambda room, pidx: send_event_state(room, pidx),
    broadcast_lobby=lambda: broadcast_lobby(),
)


def _casual_room_begin_event_select(room):
    _match_launch.begin_event_select(room, ports=_EVENT_SELECT_PORTS)


def _abort_casual_room_to_lobby_locked(room, message, reason='mod_loadout_unavailable'):
    sids = list(getattr(room, 'player_sids', []) or [])
    rooms.pop(getattr(room, 'room_id', None), None)
    for psid in sids:
        player = players.get(psid)
        if player:
            player['room_id'] = None
            player['status'] = 'lobby'
    emit_match_start_failed(sids, message, reason=reason)
    broadcast_lobby()


def _apply_casual_room_loadout_locked(room, shared_profile, official_enabled):
    payload = {
        'mod_source': shared_profile.get('mod_source', 'official') or 'official',
        'community_mods': list(shared_profile.get('community_mods', []) or []),
        'community_mod_url': shared_profile.get('community_mod_url', '') or '',
        'community_mod_hash': shared_profile.get('community_mod_hash', '') or '',
        'community_mod_name': shared_profile.get('community_mod_name', '') or '',
        '_runtime_mode': room.mode,
        '_match_mode': room.match_mode,
    }
    community_fields, community_mod = resolve_community_loadout(payload)
    all_filenames = [
        str(getattr(mod, 'filename', '') or '')
        for mod in load_all_mods()
        if getattr(mod, 'filename', None)
    ]
    keep_enabled = {VANILLA_MOD_FILENAME}
    keep_enabled.update(name for name in official_enabled if name)
    keep_enabled.update(str(name) for name in (shared_profile.get('entertainment_mods') or []) if name)
    disabled = sorted(name for name in all_filenames if name and name not in keep_enabled)
    loadout = build_mod_loadout(
        disabled,
        community_mod=community_mod,
        community_hash=community_fields.get('community_mod_hash', ''),
        runtime_mode=room.mode,
        match_mode=room.match_mode,
    )
    allowed = set(loadout['allowed_card_ids'])
    pool_issue = runtime_card_pool_issue(allowed, room.mode)
    if pool_issue:
        raise ValueError(pool_issue)
    room.engine.allowed_card_ids = allowed
    room.match_allowed_card_ids = frozenset(allowed)
    profile = {
        'disabled_mods': list(loadout['disabled_mods']),
        'preferred_disabled_mods': list(loadout['disabled_mods']),
        'mods_hash': loadout['mods_hash'],
        'loadout_hash': loadout['loadout_hash'],
        'v2_loadout_hash': loadout.get('v2_loadout_hash', ''),
        'v2_load_order': list(loadout.get('v2_load_order', []) or []),
        'v2_mod_hashes': dict(loadout.get('v2_mod_hashes', {}) or {}),
        'v2_ui_components': copy.deepcopy(loadout.get('v2_ui_components', {}) or {}),
        'v2_loadout': loadout.get('v2_loadout'),
        'v2_tag_defs': copy.deepcopy(loadout.get('v2_tag_defs', {}) or {}),
        'v2_status_defs': copy.deepcopy(loadout.get('v2_status_defs', {}) or {}),
        'v2_opening_event_defs': copy.deepcopy(loadout.get('v2_opening_event_defs', {}) or {}),
        'mods_list': list(loadout.get('mods_list', []) or []),
        'entertainment_mods': list(loadout.get('entertainment_mods', []) or []),
        'allowed_card_ids': set(allowed),
        'mod_source': community_fields.get('mod_source', 'official') or 'official',
        'community_mod_url': community_fields.get('community_mod_url', '') or '',
        'community_mod_hash': community_fields.get('community_mod_hash', '') or '',
        'community_mod_name': community_fields.get('community_mod_name', '') or '',
        'community_mods': copy.deepcopy(community_fields.get('community_mods', []) or []),
    }
    capture_room_match_loadout(room, profile)
    apply_v2_loadout_to_engine(room.engine, profile, room.mode)
    room.casual_final_official_mods = list(official_enabled)
    return loadout


def _complete_mod_draw_locked(room):
    if not getattr(room, 'mod_draw_active', False):
        return False
    candidates = list(getattr(room, 'mod_draw_candidates', []) or [])
    banned = set()
    for values in (getattr(room, 'mod_draw_bans', {}) or {}).values():
        banned.update(str(name) for name in (values or []) if name)
    # 2026-10-18：任一玩家保留的模组不可被禁用（保留优先于禁用）
    protected = set()
    for values in (getattr(room, 'mod_draw_protections', {}) or {}).values():
        protected.update(str(name) for name in (values or []) if name)
    banned -= protected
    official_enabled = [name for name in candidates if name not in banned]
    shared_profile = casual_room_shared_profile_for_room(room)
    try:
        _apply_casual_room_loadout_locked(room, shared_profile, official_enabled)
    except Exception as exc:
        admin_event('error', f'mod draw loadout failed room={getattr(room, "room_id", "?")}: {exc}')
        _abort_casual_room_to_lobby_locked(room, f'本局模组组合无法生成：{exc}')
        return False
    room.mod_draw_active = False
    room.mod_draw_candidates = []
    room.mod_draw_bans = {}
    room.mod_draw_protections = {}
    room.mod_draw_submitted = {}
    room.mod_draw_last_tick = 0.0
    if hasattr(room, 'pregame_deadlines'):
        room.pregame_deadlines.pop((-1, 'mod_draw'), None)
    room.mod_draw_last_result = {
        'official_mods': list(official_enabled),
        'banned_mods': sorted(banned),
        'protected_mods': sorted(protected),
        'completed_at': iso_now(),
    }
    for pidx, sid in enumerate(room.player_sids):
        emit_room_game_phase(room, sid, 'mod_draw_complete', **{
            'official_mods': list(official_enabled),
            'banned_mods': sorted(banned),
            'protected_mods': sorted(protected),
        })
    # 操纵现实：模组抽取完成后先进入全局事件 ban 阶段（未开启则直接配装）。
    if room_match_mode(room) == 'casual_1v1' and getattr(room, 'reality_mode', False):
        _begin_reality_ban_locked(room)
        return True
    _casual_room_begin_event_select(room)
    return True


def _refresh_launch_mod_unlock(psid: str) -> dict[str, object]:
    player = players.get(psid, {})
    return refresh_player_mod_unlock_state(player, force=True)


_MATCH_LAUNCH_PORTS = _match_launch.MatchLaunchPorts(
    match_mode=lambda room: room_match_mode(room),
    mod_draw_modes=lambda: MOD_DRAW_MATCH_MODES,
    begin_reality_ban=lambda room: _begin_reality_ban_locked(room),
    begin_event_select=lambda room: _casual_room_begin_event_select(room),
    resolve_shared_profile=lambda room: casual_room_shared_profile_for_room(room),
    copy_profile=lambda profile: copy.deepcopy(profile),
    abort_to_lobby=lambda: _abort_casual_room_to_lobby_locked,
    official_filenames=lambda: mod_unlocks.official_mod_filenames(),
    refresh_unlock=_refresh_launch_mod_unlock,
    seat_emitter=lambda: socketio.emit,
    vanilla_filename=lambda: mod_unlocks.VANILLA_MOD_FILENAME,
    retired_official_mods=lambda: RETIRED_OFFICIAL_MOD_FILENAMES,
    design_locked_mods=lambda: DESIGN_LOCKED_MOD_FILENAMES,
    match_key=lambda room: room_match_key(room),
    match_payload=lambda room: room_match_payload(room),
    apply_loadout=lambda room, profile, enabled: _apply_casual_room_loadout_locked(room, profile, enabled),
    candidate_limit=lambda: MOD_DRAW_CANDIDATE_LIMIT,
    sample_candidates=lambda candidates, count: random.sample(candidates, count),
    wall_now=lambda: time.time(),
    draw_timeout_seconds=lambda: MOD_DRAW_TIMEOUT_SECONDS,
    emit_game_phase=lambda room, sid, phase: emit_room_game_phase(room, sid, phase),
    send_mod_draw_state=lambda room: send_mod_draw_state(room),
    broadcast_lobby=lambda: broadcast_lobby(),
)


def start_casual_room_or_event_select(room, shared_profile=None, *, rematch=False):
    """Compatibility entry for ranked Mod draw and direct pregame start."""
    _match_launch.start_match_pregame(room, shared_profile, rematch=rematch, ports=_MATCH_LAUNCH_PORTS)


def emit_mod_mismatch(target_sid, other_player=None, message='模组组合不一致，无法开始对局'):
    if target_sid not in players:
        return
    payload = {
        'message': message,
        'reason': 'mod_mismatch',
        'your_mods': player_mod_match_payload(players.get(target_sid, {})),
        'other_mods': player_mod_match_payload(other_player or {}),
    }
    socketio.emit('mod_mismatch', payload, room=target_sid)
    socketio.emit('server_error', {'message': message, 'reason': 'mod_mismatch'}, room=target_sid)


def runtime_scope_key(beta_mode=False):
    return 'beta' if bool(beta_mode) else 'release'


def player_runtime_scope(player):
    return runtime_scope_key((player or {}).get('beta_mode', False))


def room_runtime_scope(room):
    return runtime_scope_key(getattr(room, 'beta_mode', False))


def same_runtime_scope_players(*items):
    scopes = set()
    for item in items:
        if isinstance(item, str):
            player = players.get(item)
            if player is None:
                return False
            scopes.add(player_runtime_scope(player))
        elif isinstance(item, dict):
            scopes.add(player_runtime_scope(item))
        elif isinstance(item, GameRoom):
            scopes.add(room_runtime_scope(item))
        else:
            scopes.add(runtime_scope_key(bool(item)))
    return len(scopes) <= 1


def same_runtime_scope_sids(sids):
    return same_runtime_scope_players(*list(sids or []))


def runtime_scope_mismatch_message():
    return '内测版和正式版不能互相联机，请切换到相同入口后再开始对局'


def same_mod_loadout(sids):
    hashes = []
    for sid in sids:
        if sid not in players:
            return False
        hashes.append(player_loadout_hash(players[sid]))
    return len(set(hashes)) <= 1


def emit_match_start_failed(sids, message, reason='mod_mismatch'):
    payload = {'message': message, 'reason': reason}
    for psid in set(sids or []):
        if psid in players:
            socketio.emit('match_start_failed', payload, room=psid)


from gtn.application.reconnect_candidates import ReconnectCandidatePorts, ReconnectCandidates

_reconnect_candidates = ReconnectCandidates(ReconnectCandidatePorts(
    rooms=lambda: rooms,
    players=lambda: players,
    normalize_username_key=lambda raw: normalize_username_key(raw),
    room_match_key=lambda room: room_match_key(room),
    room_can_offer_reconnect=lambda room, beta_mode: _room_can_offer_reconnect(room, beta_mode),
    profile_slot_is_reconnectable=lambda room, sid, profile: _profile_slot_is_reconnectable(room, sid, profile),
    room_sort_ts=lambda room: _room_sort_ts(room),
    find_reconnect_candidate_locked=lambda: find_reconnect_candidate_locked,
))
has_reconnect_candidate_locked = _reconnect_candidates.has_reconnect_candidate_locked
_room_can_offer_reconnect = _reconnect_candidates._room_can_offer_reconnect
_profile_slot_is_reconnectable = _reconnect_candidates._profile_slot_is_reconnectable
_room_sort_ts = _reconnect_candidates._room_sort_ts
find_reconnect_candidate_locked = _reconnect_candidates.find_reconnect_candidate_locked


def _same_login_identity(player, name_key='', user_id=None, account_player_id='', beta_mode=False):
    if not player or bool(player.get('beta_mode', False)) != bool(beta_mode):
        return False
    if user_id and player.get('user_id') == user_id:
        return True
    account_player_id = str(account_player_id or '')
    if account_player_id and str(player.get('account_player_id') or '') == account_player_id:
        return True
    return bool(name_key and normalize_username_key(player.get('nickname', '')) == name_key)


def _can_take_over_online_session(player, name_key='', user_id=None, account_player_id='', beta_mode=False, client_ip=''):
    if not _same_login_identity(player, name_key, user_id, account_player_id, beta_mode):
        return False
    if user_id or account_player_id:
        return True
    # Guests have no stable account identity.  Only allow replacing a same-IP
    # stale session, which covers network hiccups without letting another user
    # steal an active guest nickname immediately.
    if client_ip and player.get('ip') == client_ip:
        if player.get('status') in {'in_game', 'reconnecting', 'spectating', 'solo', 'tutorial'}:
            return True
        last_seen = float(player.get('last_lobby_activity_at') or player.get('login_at') or 0)
        return time.time() - last_seen >= 15
    return False


def _take_over_online_session_locked(old_sid, reason='login_reconnect'):
    """Remove a stale online sid while preserving room reconnect metadata."""
    if old_sid not in players:
        return None
    player = players[old_sid]
    mark_player_session_last_seen_locked(player, exclude_sid=old_sid)
    room_id = player.get('room_id')
    spectating_room = player.get('spectating_room')
    takeover_info = {
        'sid': old_sid,
        'nickname': player.get('nickname', ''),
        'user_id': player.get('user_id'),
        'account_player_id': player.get('account_player_id') or '',
        'had_room': False,
        'prepared_reconnect': False,
    }
    if room_id is not None and room_id in rooms:
        room = rooms[room_id]
        pidx = room.player_index(old_sid)
        room_terminal = _room_is_terminal(room)
        preserve_pending = _phelren_room_mutation_pending(room)
        if pidx >= 0 and (not room_terminal or preserve_pending):
            takeover_info['had_room'] = True
            profile = room.store_player_profile(old_sid, pidx, player)
            profile['disconnect_time'] = time.time()
            room.disconnected_players[old_sid] = dict(profile)
            takeover_info['prepared_reconnect'] = True
            admin_event('player', f'{reason}: prepared stale session for reconnect room={room_id}', sid=old_sid, room_id=room_id)
        elif pidx < 0:
            player['room_id'] = None
    if spectating_room is not None and spectating_room in rooms:
        room = rooms[spectating_room]
        if old_sid in room.spectators:
            room.spectators.remove(old_sid)
    if not (takeover_info['prepared_reconnect'] and _preserve_ai_test_session_for_reconnect_locked(old_sid)):
        _drop_solo_session_locked(old_sid)
    for inv_sid, target_sid in list(invites.items()):
        if inv_sid == old_sid or target_sid == old_sid:
            del invites[inv_sid]
    if old_sid in teams:
        team = teams[old_sid]
        for member_sid in list(team.get('members', [])):
            if member_sid in teams:
                del teams[member_sid]
    del players[old_sid]
    return takeover_info


def reject_new_match_if_draining(sids=None, event_name='match_start'):
    if not is_instance_draining():
        return False
    payload = drain_reject_payload()
    payload['message'] = payload['reason']
    for psid in set(sids or []):
        if psid:
            socketio.emit('match_start_failed', payload, room=psid)
            socketio.emit('server_error', {'message': payload['reason'], 'draining': True}, room=psid)
    admin_event('deploy', f'drain rejected {event_name}', sids=list(set(sids or [])))
    return True


def get_lobby_list(beta_mode=None):
    lobby = []
    for sid, p in players.items():
        if beta_mode is not None and bool(p.get('beta_mode')) != bool(beta_mode):
            continue
        # 'minigame'（休闲花园）跟 'spectating' 同级：仍然出现在大厅里，状态另标。
        if p.get('status') in {'lobby', 'spectating', 'minigame'}:
            lobby.append(public_player_info(sid, p))
    lobby.sort(key=lambda item: (
        item.get('status') == 'spectating',
        item.get('special_role_sort', 99),
        item.get('nickname', '').lower(),
    ))
    return lobby


def get_ongoing_games(beta_mode=None):
    games = []
    spectatable_phases = {'action', 'draw', 'playing', 'response', 'choice'}
    for rid, room in rooms.items():
        if beta_mode is not None and bool(getattr(room, 'beta_mode', False)) != bool(beta_mode):
            continue
        phase = 'mod_draw' if getattr(room, 'mod_draw_active', False) else room.engine.phase
        if phase in ('action', 'draw', 'response', 'choice', 'playing', 'draft', 'event_select', 'event_reveal', 'mod_draw'):
            player_names = []
            for s in room.player_sids:
                name = room_player_nickname(room, s, '?')
                if name == '?':
                    admin_event('error', f'room {rid} missing player metadata for sid={s}', room_id=rid)
                player_names.append(name)
            both_disconnected = _room_all_blocking_players_disconnected(room)
            game_info = {
                'room_id': rid,
                'player1': player_names[0] if len(player_names) > 0 else '?',
                'player2': player_names[1] if len(player_names) > 1 else '?',
                'round': room.engine.round_num,
                'phase': phase,
                'both_disconnected': both_disconnected,
                'mode': room.mode,
                **room_match_payload(room),
                'beta_mode': bool(getattr(room, 'beta_mode', False)),
                'can_spectate': (
                    phase in spectatable_phases
                    and phase != 'mod_draw'
                    and room_match_type(room) != 'ranked'
                ),
            }
            if room_match_type(room) == 'ranked':
                game_info['spectate_disabled_reason'] = 'ranked_no_spectators'
            if getattr(room, 'ai_match', False):
                game_info.update({
                    'ai_match': True,
                    'match_kind': 'phelren',
                    'ai_policy_label': str(getattr(room, 'ai_policy_label', None) or 'Phelren V2.2'),
                })
            if room.mode == '2v2':
                game_info['player3'] = player_names[2] if len(player_names) > 2 else '?'
                game_info['player4'] = player_names[3] if len(player_names) > 3 else '?'
            games.append(game_info)
    return games


def _prune_story_presences_locked(now=None):
    current = float(now if now is not None else time.time())
    cutoff = current - STORY_PRESENCE_TIMEOUT_SECONDS
    stale_keys = [
        key
        for key, presence in _STORY_PRESENCES.items()
        if float(presence.get('last_seen') or 0) < cutoff
    ]
    for key in stale_keys:
        _STORY_PRESENCES.pop(key, None)


def _next_story_afk_check_at(now):
    return float(now) + random.uniform(
        max(60, AFK_AUTO_MIN_SECONDS),
        max(max(60, AFK_AUTO_MIN_SECONDS), AFK_AUTO_MAX_SECONDS),
    )


def _touch_story_presence(user, client_id, ip, activity=False):
    user_id = int(user.get('id'))
    client_token = str(client_id or '').strip()
    now = time.time()
    key = (user_id, client_token)
    with _STORY_PRESENCE_LOCK:
        _prune_story_presences_locked(now)
        is_new = key not in _STORY_PRESENCES
        previous = _STORY_PRESENCES.get(key) or {}
        pending_check = previous.get('afk_check')
        if not isinstance(pending_check, dict):
            pending_check = None
        timed_out_at = float(previous.get('afk_timed_out_at') or 0)
        reset_activity = is_new or (bool(activity) and not pending_check and not timed_out_at)
        last_activity_at = (
            now
            if reset_activity
            else float(previous.get('afk_last_activity_at') or previous.get('entered_at') or now)
        )
        next_check_at = (
            _next_story_afk_check_at(now)
            if reset_activity
            else float(previous.get('afk_next_check_at') or _next_story_afk_check_at(now))
        )
        _STORY_PRESENCES[key] = {
            'user_id': user_id,
            'nickname': str(user.get('display_name') or user.get('username') or '?'),
            'account_player_id': str(user.get('player_id') or ''),
            'client_id': client_token,
            'ip': str(ip or '').strip(),
            'entered_at': float(previous.get('entered_at') or now),
            'last_seen': now,
            'beta_mode': bool(is_beta_instance()),
            'afk_last_activity_at': last_activity_at,
            'afk_next_check_at': next_check_at,
            'afk_check': pending_check,
            'afk_timed_out_at': timed_out_at,
        }
        same_user = sorted(
            (
                (presence_key, presence)
                for presence_key, presence in _STORY_PRESENCES.items()
                if int(presence.get('user_id') or 0) == user_id
            ),
            key=lambda item: float(item[1].get('last_seen') or 0),
            reverse=True,
        )
        for presence_key, _ in same_user[STORY_PRESENCE_CLIENT_LIMIT:]:
            _STORY_PRESENCES.pop(presence_key, None)
    return is_new


def _mark_story_afk_activity(user_id, client_id, now=None):
    key = (int(user_id), str(client_id or '').strip())
    current = float(now if now is not None else time.time())
    with _STORY_PRESENCE_LOCK:
        presence = _STORY_PRESENCES.get(key)
        if not presence or presence.get('afk_check') or presence.get('afk_timed_out_at'):
            return False
        presence['last_seen'] = current
        presence['afk_last_activity_at'] = current
        presence['afk_next_check_at'] = _next_story_afk_check_at(current)
    return True


def _story_afk_state(user_id, client_id, now=None):
    key = (int(user_id), str(client_id or '').strip())
    current = float(now if now is not None else time.time())
    with _STORY_PRESENCE_LOCK:
        presence = _STORY_PRESENCES.get(key)
        if not presence:
            return {}
        if presence.get('afk_timed_out_at'):
            return {'timed_out': True}
        pending = presence.get('afk_check')
        if isinstance(pending, dict):
            if current >= float(pending.get('expires_at') or 0):
                presence['afk_check'] = None
                presence['afk_timed_out_at'] = current
                return {'timed_out': True}
            return {'check': dict(pending)}
        next_check_at = float(presence.get('afk_next_check_at') or 0)
        if not next_check_at:
            presence['afk_next_check_at'] = _next_story_afk_check_at(current)
            return {
                'next_check_in_seconds': max(
                    0.0,
                    float(presence['afk_next_check_at']) - current,
                ),
            }
        if current < next_check_at:
            return {'next_check_in_seconds': max(0.0, next_check_at - current)}
        timeout_seconds = max(1, int(AFK_CHECK_TIMEOUT_SECONDS))
        pending = {
            'id': secrets.token_urlsafe(12),
            'created_at': current,
            'expires_at': current + timeout_seconds,
            'timeout_seconds': timeout_seconds,
            'min_ms': int(AFK_CHECK_HOLD_MIN_MS),
            'max_ms': int(AFK_CHECK_HOLD_MAX_MS),
            'reason': 'auto_story_idle',
        }
        presence['afk_check'] = pending
        return {'check': dict(pending)}


def _answer_story_afk_check(user_id, client_id, request_id, hold_ms, now=None):
    key = (int(user_id), str(client_id or '').strip())
    current = float(now if now is not None else time.time())
    with _STORY_PRESENCE_LOCK:
        presence = _STORY_PRESENCES.get(key)
        if not presence or presence.get('afk_timed_out_at'):
            return {'result': 'timed_out', 'timed_out': True}
        pending = presence.get('afk_check')
        if not isinstance(pending, dict) or pending.get('id') != str(request_id or ''):
            return {'result': 'invalid', 'retry': False}
        if current >= float(pending.get('expires_at') or 0):
            presence['afk_check'] = None
            presence['afk_timed_out_at'] = current
            return {'result': 'timed_out', 'timed_out': True}
        minimum = int(pending.get('min_ms') or AFK_CHECK_HOLD_MIN_MS)
        maximum = int(pending.get('max_ms') or AFK_CHECK_HOLD_MAX_MS)
        if int(hold_ms) < minimum:
            return {'result': 'too_short', 'retry': True}
        if int(hold_ms) > maximum:
            return {'result': 'too_long', 'retry': True}
        presence['afk_check'] = None
        presence['last_seen'] = current
        presence['afk_last_activity_at'] = current
        presence['afk_next_check_at'] = _next_story_afk_check_at(current)
        return {'result': 'passed', 'passed': True}


def _active_story_presences(beta_mode=None):
    if beta_mode is None:
        beta_mode = is_beta_instance()
    now = time.time()
    with _STORY_PRESENCE_LOCK:
        _prune_story_presences_locked(now)
        rows = [
            dict(presence)
            for presence in _STORY_PRESENCES.values()
            if bool(presence.get('beta_mode', False)) == bool(beta_mode)
            and not presence.get('afk_timed_out_at')
        ]
    latest_by_user = {}
    for presence in rows:
        user_id = int(presence.get('user_id') or 0)
        previous = latest_by_user.get(user_id)
        if previous is None or float(presence.get('last_seen') or 0) > float(previous.get('last_seen') or 0):
            latest_by_user[user_id] = presence
    return list(latest_by_user.values())




def build_admin_players(beta_mode=None):
    if beta_mode is None:
        beta_mode = is_beta_instance()
    result = []
    socket_rows_by_user_id = {}
    for sid, p in players.items():
        if bool(p.get('beta_mode', False)) != bool(beta_mode):
            continue
        row = {
            'sid': sid,
            'nickname': p.get('nickname', '?'),
            'user_id': p.get('user_id'),
            'player_id': p.get('account_player_id') or '',
            'status': p.get('status', ''),
            'room_id': p.get('room_id'),
            'spectating_room': p.get('spectating_room'),
            'mode': p.get('mode', '1v1'),
            'beta_mode': bool(p.get('beta_mode')),
            'mods': p.get('mods_list', []),
            'ip': p.get('ip') or '',
            'kickable': True,
            'story_online': False,
        }
        result.append(row)
        try:
            user_id = int(p.get('user_id') or 0)
        except (TypeError, ValueError):
            user_id = 0
        if user_id and user_id not in socket_rows_by_user_id:
            socket_rows_by_user_id[user_id] = row
    for presence in _active_story_presences(beta_mode):
        user_id = int(presence.get('user_id') or 0)
        socket_row = socket_rows_by_user_id.get(user_id)
        if socket_row is not None:
            socket_row['story_online'] = True
            socket_row['story_last_seen'] = presence.get('last_seen')
            socket_row['story_ip'] = presence.get('ip') or ''
            continue
        result.append({
            'sid': f'story:{user_id}',
            'nickname': presence.get('nickname', '?'),
            'user_id': user_id,
            'player_id': presence.get('account_player_id') or '',
            'status': 'story',
            'room_id': None,
            'spectating_room': None,
            'mode': 'story',
            'beta_mode': bool(presence.get('beta_mode')),
            'mods': [],
            'ip': presence.get('ip') or '',
            'kickable': False,
            'story_online': True,
            'story_last_seen': presence.get('last_seen'),
        })
    return result


def build_admin_rooms(beta_mode=None):
    if beta_mode is None:
        beta_mode = is_beta_instance()
    result = []
    for rid, room in rooms.items():
        if bool(getattr(room, 'beta_mode', False)) != bool(beta_mode):
            continue
        e = room.engine
        names = []
        disconnected = []
        for psid in room.player_sids:
            names.append(room_player_nickname(room, psid, '?'))
            disconnected.append(psid not in players)
        result.append({
            'room_id': rid,
            'mode': room.mode,
            'beta_mode': bool(getattr(room, 'beta_mode', False)),
            'players': names,
            'player_sids': list(room.player_sids),
            'disconnected': disconnected,
            'phase': getattr(e, 'phase', ''),
            'round': getattr(e, 'round_num', 0),
            'current_player': getattr(e, 'current_player', None),
            'game_over': bool(getattr(e, 'game_over', False)),
            'winner': getattr(e, 'winner', None),
            'winning_team': getattr(e, 'winning_team', None),
            'spectators': len(room.spectators),
            'log_total': len(getattr(e, 'log', [])),
        })
    return result


def _file_size(path):
    try:
        return os.path.getsize(path) if path and os.path.exists(path) else 0
    except OSError:
        return 0


def _dir_size(path, max_files=None):
    max_files = _RESOURCE_BREAKDOWN_MAX_FILES if max_files is None else max_files
    total = 0
    files = 0
    if not path or not os.path.exists(path):
        return {'path': path, 'bytes': 0, 'files': 0, 'truncated': False}
    for root, dirs, filenames in os.walk(path):
        dirs[:] = [
            d for d in dirs
            if d not in {'.git', '__pycache__', 'node_modules', '.venv', 'venv', '.pytest_cache', '.mypy_cache'}
        ]
        for filename in filenames:
            try:
                total += os.path.getsize(os.path.join(root, filename))
            except OSError:
                pass
            files += 1
            if files >= max_files:
                return {'path': path, 'bytes': total, 'files': files, 'truncated': True}
    return {'path': path, 'bytes': total, 'files': files, 'truncated': False}


def _db_storage_usage():
    db_path = DB_PATH
    files = [
        {'name': 'sqlite', 'path': db_path, 'bytes': _file_size(db_path)},
        {'name': 'wal', 'path': f'{db_path}-wal', 'bytes': _file_size(f'{db_path}-wal')},
        {'name': 'shm', 'path': f'{db_path}-shm', 'bytes': _file_size(f'{db_path}-shm')},
    ]
    return {
        'path': db_path,
        'bytes': sum(item['bytes'] for item in files),
        'files': files,
    }


def _resource_breakdown():
    now = time.time()
    cached = _RESOURCE_BREAKDOWN_CACHE.get('data')
    if cached is not None and now - float(_RESOURCE_BREAKDOWN_CACHE.get('ts') or 0) < _RESOURCE_BREAKDOWN_CACHE_SECONDS:
        return cached
    base_dir = os.path.dirname(os.path.abspath(__file__))
    static_dir = os.path.join(base_dir, 'static')
    mods_dir = os.path.join(base_dir, 'mods')
    templates_dir = os.path.join(base_dir, 'templates')
    logs_dir = os.path.join(base_dir, 'logs')
    data = {
        'base_dir': base_dir,
        'database': _db_storage_usage(),
        'directories': [
            {'label': '项目代码目录', **_dir_size(base_dir)},
            {'label': '静态资源 static', **_dir_size(static_dir)},
            {'label': '官方模组 mods', **_dir_size(mods_dir)},
            {'label': '页面模板 templates', **_dir_size(templates_dir)},
            {'label': '日志目录 logs', **_dir_size(logs_dir)},
        ],
    }
    _RESOURCE_BREAKDOWN_CACHE['ts'] = now
    _RESOURCE_BREAKDOWN_CACHE['data'] = data
    return data


def _avg(values):
    values = [float(v) for v in values if v is not None]
    return round(sum(values) / len(values), 2) if values else None


def _p95(values):
    values = sorted(float(v) for v in values if v is not None)
    if not values:
        return None
    index = min(len(values) - 1, int(len(values) * 0.95))
    return round(values[index], 2)


def _record_resource_sample(metrics):
    global _RESOURCE_HISTORY_LAST_TS
    now = time.time()
    if now - _RESOURCE_HISTORY_LAST_TS < 5:
        return
    _RESOURCE_HISTORY_LAST_TS = now
    system = metrics.get('system', {})
    process = metrics.get('process', {})
    disk = metrics.get('disk', {})
    RESOURCE_HISTORY.append({
        'ts': now,
        'time': iso_now(),
        'cpu': system.get('cpu_percent'),
        'process_cpu': process.get('cpu_percent'),
        'memory': system.get('memory_percent'),
        'process_memory': process.get('memory_rss'),
        'disk': disk.get('percent'),
        'online': len(players),
        'rooms': len(rooms),
    })


def _resource_history_payload():
    now = time.time()
    windows = {}
    for minutes in (5, 15, 60):
        cutoff = now - minutes * 60
        windows[f'{minutes}m'] = [item for item in RESOURCE_HISTORY if item.get('ts', 0) >= cutoff]
    return {
        'sample_interval_seconds': 5,
        'windows': windows,
    }


def record_socket_latency(sid, rtt_ms, transport=''):
    try:
        value = float(rtt_ms)
    except (TypeError, ValueError):
        return
    if value < 0 or value > 60000:
        return
    SOCKET_LATENCY_SAMPLES.append({
        'ts': time.time(),
        'sid': str(sid or ''),
        'nickname': players.get(sid, {}).get('nickname', '') if sid in players else '',
        'rtt_ms': round(value, 2),
        'transport': str(transport or '')[:24],
    })


def record_socket_action(event_name, duration_ms, sid='', room_id=None, ok=True):
    try:
        value = float(duration_ms)
    except (TypeError, ValueError):
        return
    SOCKET_ACTION_SAMPLES.append({
        'ts': time.time(),
        'event': str(event_name or '')[:40],
        'duration_ms': round(value, 2),
        'sid': str(sid or ''),
        'room_id': room_id,
        'ok': bool(ok),
    })


def record_socket_broadcast(room, duration_ms, recipients=0):
    try:
        value = float(duration_ms)
    except (TypeError, ValueError):
        return
    SOCKET_BROADCAST_SAMPLES.append({
        'ts': time.time(),
        'room_id': getattr(room, 'room_id', None),
        'mode': getattr(room, 'mode', ''),
        'duration_ms': round(value, 2),
        'recipients': int(recipients or 0),
    })



def _room_player_rank_tiers(room):
    """房间当前对局各座位（按 player_sids 顺序）的段位快照。

    以 engine 对象为缓存令牌——同房间重赛换引擎后自动重查；游客/未登录
    座位为 0（未知段位口径，与历史数据一致）。
    """
    engine = getattr(room, 'engine', None)
    token = id(engine)
    cached = getattr(room, '_player_rank_tiers_cache', None)
    if cached and cached[0] == token:
        return cached[1]
    tiers = []
    if DB_AVAILABLE:
        uids = []
        for psid in getattr(room, 'player_sids', []) or []:
            profile = room_player_profile(room, psid) or {}
            try:
                uids.append(int(profile.get('user_id') or 0))
            except (TypeError, ValueError):
                uids.append(0)
        lookup = get_user_rank_tiers([u for u in uids if u])
        tiers = [lookup.get(u, 0) if u else 0 for u in uids]
    room._player_rank_tiers_cache = (token, tiers)
    return tiers


def _room_rank_tier_for(room, pidx):
    try:
        pidx = int(pidx)
    except (TypeError, ValueError):
        return 0
    tiers = _room_player_rank_tiers(room)
    return tiers[pidx] if 0 <= pidx < len(tiers) else 0


def room_card_draft_stats_mode(room):
    """把房间的天梯/娱乐及特殊模式映射到统计模式键。"""
    base = str(getattr(room, 'mode', '') or '').strip().lower()
    if base not in ('1v1', '2v2'):
        return ''
    canonical = room_match_mode(room)
    if canonical.startswith('ranked_'):
        suffix = 'ranked'
    else:
        active = []
        if canonical == 'casual_1v1':
            active = [mode for mode in ('reality', 'fancy', 'ordered') if bool(getattr(room, f'{mode}_mode', False))]
        suffix = '+'.join(active) if active else 'original'
    return db_module.card_draft_stats_mode_key(f'{base}:{suffix}')


def enqueue_card_draft_pick(mode, option_ids, picked_id, rank_tier=0):
    global _DRAFT_STATS_PENDING_EVENTS
    if not DB_AVAILABLE:
        return False
    mode_key = db_module.card_draft_stats_mode_key(mode)
    if not mode_key:
        return False
    picked = str(picked_id or '').strip()
    if not picked:
        return False
    try:
        rank_value = max(0, int(rank_tier or 0))
    except (TypeError, ValueError):
        rank_value = 0
    counts = {}
    for raw_id in option_ids or []:
        card_id = str(raw_id or '').strip()
        if not card_id:
            continue
        counts[card_id] = counts.get(card_id, 0) + 1
    if not counts:
        return False
    with _DRAFT_STATS_LOCK:
        # 段位维度（2026-10-11）：pending 按 (mode, rank_tier) 分桶，落库时
        # 分别写入对应段位行；0 = 未知（游客/旧数据口径）。
        bucket = _DRAFT_STATS_PENDING.setdefault((mode_key, rank_value), {})
        for card_id, shown_inc in counts.items():
            current = bucket.setdefault(card_id, [0, 0])
            current[0] += int(shown_inc)
            if card_id == picked:
                current[1] += 1
        _DRAFT_STATS_PENDING_EVENTS += 1
    start_draft_stats_worker()
    if _DRAFT_STATS_PENDING_EVENTS >= DRAFT_STATS_FLUSH_MAX_PENDING:
        flush_draft_stats_async()
    return True


def enqueue_opening_event_pick(mode, option_ids, picked_id):
    global _DRAFT_STATS_PENDING_EVENTS
    if not DB_AVAILABLE:
        return False
    mode_key = db_module.card_draft_stats_mode_key(mode)
    if not mode_key:
        return False
    picked = str(picked_id or '').strip()
    if not picked:
        return False
    counts = {}
    for raw_id in option_ids or []:
        event_id = str(raw_id or '').strip()
        if not event_id:
            continue
        counts[event_id] = counts.get(event_id, 0) + 1
    if not counts:
        return False
    with _DRAFT_STATS_LOCK:
        bucket = _OPENING_EVENT_STATS_PENDING.setdefault(mode_key, {})
        for event_id, shown_inc in counts.items():
            current = bucket.setdefault(event_id, [0, 0])
            current[0] += int(shown_inc)
            if event_id == picked:
                current[1] += 1
        _DRAFT_STATS_PENDING_EVENTS += 1
    start_draft_stats_worker()
    if _DRAFT_STATS_PENDING_EVENTS >= DRAFT_STATS_FLUSH_MAX_PENDING:
        flush_draft_stats_async()
    return True


def _drain_draft_stats_pending():
    global _DRAFT_STATS_PENDING_EVENTS
    with _DRAFT_STATS_LOCK:
        pending = {(mode, rank): {card_id: list(counts) for card_id, counts in cards.items()} for (mode, rank), cards in _DRAFT_STATS_PENDING.items()}
        event_pending = {mode: {event_id: list(counts) for event_id, counts in events.items()} for mode, events in _OPENING_EVENT_STATS_PENDING.items()}
        _DRAFT_STATS_PENDING.clear()
        _OPENING_EVENT_STATS_PENDING.clear()
        _DRAFT_STATS_PENDING_EVENTS = 0
    return pending, event_pending


def flush_draft_stats_once():
    pending, event_pending = _drain_draft_stats_pending()
    if not pending and not event_pending:
        return 0
    written = 0
    for (mode, rank_value), card_counts in pending.items():
        try:
            if record_card_draft_counts(mode, card_counts, rank_tier=rank_value):
                written += len(card_counts)
        except Exception as exc:
            admin_event('error', f'draft stats flush failed: {exc}')
            with _DRAFT_STATS_LOCK:
                bucket = _DRAFT_STATS_PENDING.setdefault((mode, rank_value), {})
                for card_id, counts in card_counts.items():
                    current = bucket.setdefault(card_id, [0, 0])
                    current[0] += int((counts or [0, 0])[0] or 0)
                    current[1] += int((counts or [0, 0])[1] or 0)
    for mode, event_counts in event_pending.items():
        try:
            if record_opening_event_pick_counts(mode, event_counts):
                written += len(event_counts)
        except Exception as exc:
            admin_event('error', f'opening event stats flush failed: {exc}')
            with _DRAFT_STATS_LOCK:
                bucket = _OPENING_EVENT_STATS_PENDING.setdefault(mode, {})
                for event_id, counts in event_counts.items():
                    current = bucket.setdefault(event_id, [0, 0])
                    current[0] += int((counts or [0, 0])[0] or 0)
                    current[1] += int((counts or [0, 0])[1] or 0)
    return written


def flush_draft_stats_async():
    try:
        socketio.start_background_task(run_off_event_loop, flush_draft_stats_once)
    except Exception:
        threading.Thread(target=flush_draft_stats_once, name='draft-stats-flush', daemon=True).start()


def _draft_stats_worker():
    while True:
        try:
            try:
                socketio.sleep(max(1, DRAFT_STATS_FLUSH_SECONDS))
            except Exception:
                time.sleep(max(1, DRAFT_STATS_FLUSH_SECONDS))
            run_off_event_loop(flush_draft_stats_once)
        except Exception as exc:
            admin_event('error', f'draft stats worker error: {exc}')


def start_draft_stats_worker():
    global _DRAFT_STATS_WORKER_STARTED
    if _DRAFT_STATS_WORKER_STARTED:
        return
    _DRAFT_STATS_WORKER_STARTED = True
    try:
        socketio.start_background_task(_draft_stats_worker)
    except Exception:
        threading.Thread(target=_draft_stats_worker, name='draft-stats-worker', daemon=True).start()


def enqueue_user_last_seen(user_id):
    if not DB_AVAILABLE:
        return False
    try:
        uid = int(user_id)
    except (TypeError, ValueError):
        return False
    with _LAST_SEEN_LOCK:
        _LAST_SEEN_PENDING.add(uid)
        pending_count = len(_LAST_SEEN_PENDING)
    start_last_seen_worker()
    if pending_count >= LAST_SEEN_FLUSH_MAX_PENDING:
        flush_last_seen_async()
    return True


def _drain_last_seen_pending():
    with _LAST_SEEN_LOCK:
        pending = set(_LAST_SEEN_PENDING)
        _LAST_SEEN_PENDING.clear()
    return pending


def flush_last_seen_once():
    pending = _drain_last_seen_pending()
    if not pending:
        return 0
    failed = set()
    for uid in pending:
        try:
            if _user_has_active_player_session(uid):
                continue
            mark_user_last_seen(uid)
        except Exception as exc:
            failed.add(uid)
            admin_event('error', f'last seen flush failed user={uid}: {exc}')
    if failed:
        with _LAST_SEEN_LOCK:
            _LAST_SEEN_PENDING.update(failed)
    return len(pending) - len(failed)


def flush_last_seen_async():
    try:
        socketio.start_background_task(run_off_event_loop, flush_last_seen_once)
    except Exception:
        threading.Thread(target=flush_last_seen_once, name='last-seen-flush', daemon=True).start()


def _last_seen_worker():
    while True:
        try:
            try:
                socketio.sleep(max(1, LAST_SEEN_FLUSH_SECONDS))
            except Exception:
                time.sleep(max(1, LAST_SEEN_FLUSH_SECONDS))
            run_off_event_loop(flush_last_seen_once)
        except Exception as exc:
            admin_event('error', f'last seen worker error: {exc}')


def start_last_seen_worker():
    global _LAST_SEEN_WORKER_STARTED
    if _LAST_SEEN_WORKER_STARTED:
        return
    _LAST_SEEN_WORKER_STARTED = True
    try:
        socketio.start_background_task(_last_seen_worker)
    except Exception:
        threading.Thread(target=_last_seen_worker, name='last-seen-worker', daemon=True).start()


def record_event_loop_lag(lag_ms):
    try:
        value = float(lag_ms)
    except (TypeError, ValueError):
        return
    if value < 0 or value > 10 * 60 * 1000:
        return
    EVENT_LOOP_LAG_SAMPLES.append({
        'ts': time.time(),
        'lag_ms': round(value, 2),
    })


# ---- 事件循环归因 -------------------------------------------------------------
# 单进程 eventlet 里所有请求共用一条事件循环：任何一个「在循环里跑的慢活」都会让
# 别人的 socket 动作排队、客户端 6 秒超时弹「服务器没有响应」。这里记录「此刻在跑
# 什么、跑了多久」，看门狗超时时就能直接说出原因，而不是只报一个 lag 数字。
_CURRENT_ACTIVITY = {'label': '', 'started': 0.0, 'depth': 0}
_ACTIVITY_RECENT = deque(maxlen=40)
_ACTIVITY_SLOW_MS = _env_float('GTN_ACTIVITY_SLOW_MS', 300)
_LAST_LOOP_LAG_EVENT = {}


class activity_scope:
    """with activity_scope('socket:play_card'): ... —— 给当前这段工作打标签。"""

    __slots__ = ('label',)

    def __init__(self, label):
        self.label = str(label or '')

    def __enter__(self):
        if int(_CURRENT_ACTIVITY.get('depth') or 0) <= 0:
            _CURRENT_ACTIVITY['label'] = self.label
            _CURRENT_ACTIVITY['started'] = time.perf_counter()
        _CURRENT_ACTIVITY['depth'] = int(_CURRENT_ACTIVITY.get('depth') or 0) + 1
        return self

    def __exit__(self, *_exc):
        depth = max(0, int(_CURRENT_ACTIVITY.get('depth') or 0) - 1)
        _CURRENT_ACTIVITY['depth'] = depth
        if depth == 0:
            started = float(_CURRENT_ACTIVITY.get('started') or 0.0)
            elapsed_ms = (time.perf_counter() - started) * 1000.0 if started else 0.0
            if elapsed_ms >= _ACTIVITY_SLOW_MS:
                _ACTIVITY_RECENT.append({
                    'ts': iso_now(),
                    'label': self.label or str(_CURRENT_ACTIVITY.get('label') or ''),
                    'ms': round(elapsed_ms, 1),
                })
            _CURRENT_ACTIVITY['label'] = ''
            _CURRENT_ACTIVITY['started'] = 0.0
        return False


def current_activity_snapshot():
    """返回当前活动与最近几条慢活动，供看门狗和 /api/health/full 使用。"""
    label = str(_CURRENT_ACTIVITY.get('label') or '')
    started = float(_CURRENT_ACTIVITY.get('started') or 0.0)
    running_ms = round((time.perf_counter() - started) * 1000.0, 1) if label and started else 0.0
    return {
        'label': label or 'idle',
        'running_ms': running_ms,
        'recent_slow': [dict(item) for item in list(_ACTIVITY_RECENT)[-5:]],
    }


def loop_lag_health_payload(window_seconds=300):
    samples = [
        float(item.get('lag_ms') or 0.0)
        for item in _recent_samples(EVENT_LOOP_LAG_SAMPLES, window_seconds)
    ]
    payload = {
        'samples': len(samples),
        'warn_ms': _env_float('GTN_EVENT_LOOP_LAG_WARN_MS', 3000),
        'window_seconds': window_seconds,
    }
    if samples:
        ordered = sorted(samples)
        payload.update({
            'last_ms': round(samples[-1], 1),
            'max_ms': round(ordered[-1], 1),
            'avg_ms': round(sum(samples) / len(samples), 1),
            'p95_ms': round(ordered[max(0, int(len(ordered) * 0.95) - 1)], 1),
        })
    if _LAST_LOOP_LAG_EVENT:
        payload['last_warning'] = dict(_LAST_LOOP_LAG_EVENT)
    return payload


def _event_loop_watchdog_worker():
    interval = _env_float('GTN_EVENT_LOOP_WATCHDOG_INTERVAL', 1.0)
    warn_ms = _env_float('GTN_EVENT_LOOP_LAG_WARN_MS', 3000)
    last_warn = 0.0
    last_ai_reap = 0.0
    expected = time.monotonic() + interval
    while True:
        try:
            try:
                socketio.sleep(interval)
            except Exception:
                time.sleep(interval)
            now = time.monotonic()
            lag_ms = max(0.0, (now - expected) * 1000.0)
            record_event_loop_lag(lag_ms)
            if lag_ms >= warn_ms and time.time() - last_warn >= 30:
                last_warn = time.time()
                # 卡顿要能事后查：带上「当时在跑什么」，并落进 journal（kind 见
                # ADMIN_EVENT_DURABLE_KINDS）。以前只有一句 lag 警告，无从归因。
                activity = current_activity_snapshot()
                detail = str(activity.get('label') or 'idle')
                if activity.get('running_ms'):
                    detail = f"{detail} running={activity['running_ms']:.0f}ms"
                _LAST_LOOP_LAG_EVENT.update({
                    'ts': iso_now(),
                    'lag_ms': round(lag_ms, 1),
                    'activity': detail,
                })
                admin_event(
                    'suspicious',
                    f'event loop lag {lag_ms:.0f}ms (during {detail}); Socket.IO may disconnect clients',
                    activity=detail,
                    lag_ms=round(lag_ms, 1),
                )
            if now - last_ai_reap >= 30.0:
                last_ai_reap = now
                try:
                    with _lock:
                        _reap_orphaned_ai_rooms_locked(time.time())
                except Exception as exc:
                    admin_event('error', f'AI orphan reaper failed: {exc}')
            expected = now + interval
        except Exception as exc:
            admin_event('error', f'event loop watchdog error: {exc}')
            expected = time.monotonic() + interval


def ensure_event_loop_watchdog_started():
    global _event_loop_watchdog_started
    if _event_loop_watchdog_started:
        return
    _event_loop_watchdog_started = True
    try:
        socketio.start_background_task(_event_loop_watchdog_worker)
    except Exception:
        threading.Thread(target=_event_loop_watchdog_worker, name='event-loop-watchdog', daemon=True).start()


def _recent_samples(samples, seconds=300):
    cutoff = time.time() - seconds
    return [item for item in samples if item.get('ts', 0) >= cutoff]


def socket_metrics_payload():
    latency = _recent_samples(SOCKET_LATENCY_SAMPLES, 300)
    actions = _recent_samples(SOCKET_ACTION_SAMPLES, 300)
    broadcasts = _recent_samples(SOCKET_BROADCAST_SAMPLES, 300)
    loop_lag = _recent_samples(EVENT_LOOP_LAG_SAMPLES, 300)
    solo_actions = _recent_samples(SOLO_ACTION_SAMPLES, 300)
    action_by_name = {}
    for item in actions:
        bucket = action_by_name.setdefault(item.get('event') or '?', [])
        bucket.append(item.get('duration_ms'))
    return {
        'latency': {
            'count': len(latency),
            'avg_ms': _avg(item.get('rtt_ms') for item in latency),
            'p95_ms': _p95(item.get('rtt_ms') for item in latency),
            'latest_ms': latency[-1].get('rtt_ms') if latency else None,
            'latest_transport': latency[-1].get('transport') if latency else '',
        },
        'actions': {
            'count': len(actions),
            'avg_ms': _avg(item.get('duration_ms') for item in actions),
            'p95_ms': _p95(item.get('duration_ms') for item in actions),
            'slowest': sorted(actions, key=lambda item: item.get('duration_ms') or 0, reverse=True)[:5],
            'by_event': {
                name: {
                    'count': len(values),
                    'avg_ms': _avg(values),
                    'p95_ms': _p95(values),
                }
                for name, values in sorted(action_by_name.items())
            },
        },
        'broadcasts': {
            'count': len(broadcasts),
            'avg_ms': _avg(item.get('duration_ms') for item in broadcasts),
            'p95_ms': _p95(item.get('duration_ms') for item in broadcasts),
            'latest_ms': broadcasts[-1].get('duration_ms') if broadcasts else None,
        },
        'event_loop': {
            'lag_count': len(loop_lag),
            'lag_avg_ms': _avg(item.get('lag_ms') for item in loop_lag),
            'lag_p95_ms': _p95(item.get('lag_ms') for item in loop_lag),
            'lag_latest_ms': loop_lag[-1].get('lag_ms') if loop_lag else None,
            'lag_max_ms': max([float(item.get('lag_ms') or 0) for item in loop_lag] or [0]),
        },
        'solo_actions': {
            'active_sessions': len(solo_sessions),
            'max_concurrent': SOLO_MAX_CONCURRENT_ACTIONS,
            'phelren_max_concurrent': PHELREN_MAX_CONCURRENT_ACTIONS,
            'phelren_queue_wait_seconds': PHELREN_ACTION_QUEUE_WAIT_SECONDS,
            'work_budget': SOLO_ACTION_WORK_BUDGET,
            'count': len(solo_actions),
            'by_scope': {
                scope: sum(1 for item in solo_actions if item.get('scope', 'training') == scope)
                for scope in ('training', 'phelren')
            },
            'outcomes': {
                outcome: sum(1 for item in solo_actions if item.get('outcome') == outcome)
                for outcome in ('ok', 'budget_exceeded', 'exception')
            },
            'avg_ms': _avg(item.get('elapsed_ms') for item in solo_actions),
            'p95_ms': _p95(item.get('elapsed_ms') for item in solo_actions),
            'slowest': sorted(
                solo_actions,
                key=lambda item: item.get('elapsed_ms') or 0,
                reverse=True,
            )[:5],
        },
    }


def measure_socket_action(event_name):
    def decorator(fn):
        @wraps(fn)
        def wrapper(*args, **kwargs):
            start = time.perf_counter()
            sid = getattr(request, 'sid', '')
            watched = event_name in {'login', 'play_card', 'end_turn', 'response', 'resolve_choice'}
            ok = True
            if watched:
                try:
                    print(f'event_start event={event_name} sid={sid}', flush=True)
                except Exception:
                    pass
            try:
                # 事件循环归因：慢 socket 处理器会被看门狗直接点名。
                with activity_scope(f'socket:{event_name}'):
                    return fn(*args, **kwargs)
            except Exception as exc:
                ok = False
                traceback.print_exc()
                room_id = None
                user_id = None
                try:
                    if sid in players:
                        room_id = players[sid].get('room_id')
                        user_id = players[sid].get('user_id')
                except Exception:
                    pass
                try:
                    admin_event(
                        'error',
                        f'socket_event_failed event={event_name} sid={sid} room={room_id} error={type(exc).__name__}: {exc}',
                        user_id=user_id,
                        room_id=room_id,
                    )
                except Exception:
                    traceback.print_exc()
                try:
                    socketio.emit('server_error', {'message': '操作失败，请重试。'}, room=sid)
                except Exception:
                    traceback.print_exc()
                return None
            finally:
                elapsed_ms = (time.perf_counter() - start) * 1000
                room_id = None
                try:
                    if sid in players:
                        room_id = players[sid].get('room_id')
                except Exception:
                    room_id = None
                try:
                    record_socket_action(event_name, elapsed_ms, sid=sid, room_id=room_id, ok=ok)
                except Exception:
                    traceback.print_exc()
                try:
                    if watched:
                        print(f'event_done event={event_name} sid={sid} room={room_id} ok={ok} elapsed_ms={elapsed_ms:.1f}', flush=True)
                    if elapsed_ms >= _SOCKET_ACTION_SLOW_MS:
                        admin_event('perf', f'socket_event event={event_name} elapsed_ms={elapsed_ms:.1f} sid={sid} room={room_id} ok={ok}')
                        print(f'socket_event event={event_name} elapsed_ms={elapsed_ms:.1f} sid={sid} room={room_id} ok={ok}', flush=True)
                except Exception:
                    traceback.print_exc()
        return wrapper
    return decorator


def _collect_runtime_metrics():
    uptime = max(0, int(time.time() - SERVER_STARTED_AT))
    metrics_errors = []
    try:
        root_usage = shutil.disk_usage('/')
        disk_payload = {
            'path': '/',
            'total': root_usage.total,
            'used': root_usage.used,
            'free': root_usage.free,
            'percent': round(root_usage.used / root_usage.total * 100, 1) if root_usage.total else None,
            'ephemeral': False,
        }
    except Exception as exc:
        metrics_errors.append(f'disk_usage: {exc}')
        disk_payload = {
            'path': '/',
            'total': None,
            'used': None,
            'free': None,
            'percent': None,
            'ephemeral': False,
            'error': str(exc),
        }
    loadavg = None
    if hasattr(os, 'getloadavg'):
        try:
            loadavg = list(os.getloadavg())
        except OSError:
            loadavg = None
    try:
        storage_breakdown = _resource_breakdown()
    except Exception as exc:
        metrics_errors.append(f'resource_breakdown: {exc}')
        storage_breakdown = {
            'base_dir': os.path.dirname(os.path.abspath(__file__)),
            'database': {'bytes': 0, 'files': []},
            'directories': [],
            'error': str(exc),
        }
    metrics = {
        'time': iso_now(),
        'uptime_seconds': uptime,
        'server_profile': {
            'instance': GTN_INSTANCE,
            'instance_id': GTN_INSTANCE_ID,
            'version': GTN_VERSION,
            'git_sha': GTN_GIT_SHA,
            'static_version': GTN_STATIC_VERSION,
            'draining': is_instance_draining(),
            'drain_file': GTN_DRAIN_FILE,
            'port': GTN_PORT,
            'bind_host': GTN_BIND_HOST,
            'git_branch': os.environ.get('GTN_GIT_BRANCH', 'main').strip() or 'main',
            'service_name': os.environ.get('GTN_SYSTEMD_SERVICE', '').strip(),
            'base_dir': os.path.dirname(os.path.abspath(__file__)),
            'release_url': GTN_RELEASE_PUBLIC_URL,
            'beta_url': GTN_BETA_PUBLIC_URL,
            'provider': os.environ.get('GTN_SERVER_PROVIDER', 'Aliyun'),
            'os': platform.platform(),
            'python': platform.python_version(),
            'machine': platform.machine(),
            'cpu_target': os.environ.get('GTN_SERVER_CPU', '2 Core'),
            'memory_target': os.environ.get('GTN_SERVER_MEMORY', '2G'),
            'disk_target': os.environ.get('GTN_SERVER_DISK', '40G'),
        },
        'disk': disk_payload,
        'loadavg': loadavg,
        'process': {
            'pid': os.getpid(),
            'cpu_percent': None,
            'memory_rss': None,
            'memory_vms': None,
            'threads': None,
            'fds': None,
        },
        'system': {
            'cpu_percent': None,
            'cpu_count': os.cpu_count(),
            'cpu_count_physical': None,
            'memory_total': None,
            'memory_used': None,
            'memory_available': None,
            'memory_percent': None,
            'swap_total': None,
            'swap_used': None,
            'swap_percent': None,
        },
        'network': {
            'bytes_sent': None,
            'bytes_recv': None,
        },
        'storage_breakdown': storage_breakdown,
        'psutil_available': psutil is not None,
    }
    if psutil is not None and _PSUTIL_PROCESS is not None:
        try:
            mem = _PSUTIL_PROCESS.memory_info()
            vm = psutil.virtual_memory()
            swap = psutil.swap_memory()
            try:
                fds = _PSUTIL_PROCESS.num_fds()
            except Exception:
                fds = None
            try:
                net = psutil.net_io_counters()
            except Exception:
                net = None
            metrics['process'].update({
                'cpu_percent': _PSUTIL_PROCESS.cpu_percent(interval=None),
                'memory_rss': mem.rss,
                'memory_vms': getattr(mem, 'vms', None),
                'threads': _PSUTIL_PROCESS.num_threads(),
                'fds': fds,
            })
            metrics['system'].update({
                'cpu_percent': psutil.cpu_percent(interval=None),
                'cpu_count': psutil.cpu_count(logical=True),
                'cpu_count_physical': psutil.cpu_count(logical=False),
                'memory_total': vm.total,
                'memory_used': vm.used,
                'memory_available': vm.available,
                'memory_percent': vm.percent,
                'swap_total': swap.total,
                'swap_used': swap.used,
                'swap_percent': swap.percent,
            })
            if net is not None:
                metrics['network'].update({
                    'bytes_sent': net.bytes_sent,
                    'bytes_recv': net.bytes_recv,
                })
        except Exception as exc:
            metrics_errors.append(f'psutil: {exc}')
    _record_resource_sample(metrics)
    metrics['resource_history'] = _resource_history_payload()
    metrics['socket'] = socket_metrics_payload()
    try:
        metrics['r2'] = get_r2_health_snapshot()
    except Exception as exc:
        metrics_errors.append(f'r2_health: {exc}')
        metrics['r2'] = {'last_error': str(exc)}
    if metrics_errors:
        metrics['metrics_error'] = '; '.join(metrics_errors)
    return metrics


def get_runtime_metrics():
    now = time.time()
    cached = _RUNTIME_METRICS_CACHE.get('data')
    cache_ts = float(_RUNTIME_METRICS_CACHE.get('ts') or 0)
    if cached is not None and now - cache_ts < _RUNTIME_METRICS_CACHE_SECONDS:
        payload = copy.deepcopy(cached)
        payload['cached'] = True
        return payload
    acquired = _RUNTIME_METRICS_LOCK.acquire(blocking=False)
    if not acquired:
        if cached is not None:
            payload = copy.deepcopy(cached)
            payload['cached'] = True
            payload['stale'] = True
            return payload
        _RUNTIME_METRICS_LOCK.acquire()
        acquired = True
    try:
        now = time.time()
        cached = _RUNTIME_METRICS_CACHE.get('data')
        cache_ts = float(_RUNTIME_METRICS_CACHE.get('ts') or 0)
        if cached is not None and now - cache_ts < _RUNTIME_METRICS_CACHE_SECONDS:
            payload = copy.deepcopy(cached)
            payload['cached'] = True
            return payload
        metrics = _collect_runtime_metrics()
        _RUNTIME_METRICS_CACHE['ts'] = now
        _RUNTIME_METRICS_CACHE['data'] = copy.deepcopy(metrics)
        return metrics
    finally:
        if acquired:
            _RUNTIME_METRICS_LOCK.release()


def get_admin_status_payload():
    status_errors = []
    try:
        metrics = get_runtime_metrics()
    except Exception as exc:
        status_errors.append(f'metrics: {exc}')
        metrics = {
            'time': now_iso_z(),
            'uptime_seconds': int(time.time() - SERVER_START_TIME),
            'process': {},
            'system': {},
            'disk': {},
            'metrics_error': str(exc),
        }
    with _lock:
        try:
            player_list = build_admin_players()
        except Exception as exc:
            status_errors.append(f'players: {exc}')
            player_list = []
        try:
            room_list = build_admin_rooms()
        except Exception as exc:
            status_errors.append(f'rooms: {exc}')
            room_list = []
        try:
            spectator_count = sum(1 for p in players.values() if p.get('status') == 'spectating')
        except Exception as exc:
            status_errors.append(f'spectators: {exc}')
            spectator_count = 0
        try:
            events = list(ADMIN_EVENTS)[:120]
        except Exception as exc:
            status_errors.append(f'events: {exc}')
            events = []
        try:
            suspicious = recent_suspicious_events(120)
        except Exception as exc:
            status_errors.append(f'suspicious: {exc}')
            suspicious = []
        try:
            history = list(MATCH_HISTORY)[:80]
        except Exception as exc:
            status_errors.append(f'history: {exc}')
            history = []
    if status_errors:
        metrics['status_errors'] = status_errors
    return {
        'success': True,
        'instance': {
            'name': GTN_INSTANCE,
            'id': GTN_INSTANCE_ID,
            'version': GTN_VERSION,
            'git_sha': GTN_GIT_SHA,
            'port': GTN_PORT,
            'bind_host': GTN_BIND_HOST,
            'draining': is_instance_draining(),
            'drain_file': GTN_DRAIN_FILE,
            'git_branch': os.environ.get('GTN_GIT_BRANCH', 'main').strip() or 'main',
            'service_name': os.environ.get('GTN_SYSTEMD_SERVICE', '').strip(),
            'base_dir': os.path.dirname(os.path.abspath(__file__)),
        },
        'metrics': metrics,
        'summary': {
            'online_players': len(player_list),
            'lobby_players': sum(1 for p in player_list if p.get('status') == 'lobby'),
            'story_players': sum(1 for p in player_list if p.get('story_online')),
            'rooms': len(room_list),
            'spectators': spectator_count,
            'history_count': len(history),
        },
        'players': player_list,
        'rooms': room_list,
        'events': events,
        'suspicious_events': suspicious,
        'history': history,
    }


def get_admin_status_payload_light():
    status_errors = []
    try:
        metrics = get_runtime_metrics()
    except Exception as exc:
        status_errors.append(f'metrics: {exc}')
        metrics = {
            'time': now_iso_z(),
            'uptime_seconds': int(time.time() - SERVER_START_TIME),
            'process': {},
            'system': {},
            'disk': {},
            'metrics_error': str(exc),
        }
    with _lock:
        try:
            player_list = build_admin_players()
            online_players = len(player_list)
            lobby_players = sum(1 for p in player_list if p.get('status') == 'lobby')
            story_players = sum(1 for p in player_list if p.get('story_online'))
            spectator_count = sum(1 for p in player_list if p.get('status') == 'spectating')
            room_count = len(rooms)
        except Exception as exc:
            status_errors.append(f'summary: {exc}')
            online_players = lobby_players = story_players = spectator_count = room_count = 0
        try:
            history_count = len(MATCH_HISTORY)
        except Exception:
            history_count = 0
    if status_errors:
        metrics['status_errors'] = status_errors
    return {
        'success': True,
        'light': True,
        'instance': {
            'name': GTN_INSTANCE,
            'id': GTN_INSTANCE_ID,
            'version': GTN_VERSION,
            'git_sha': GTN_GIT_SHA,
            'port': GTN_PORT,
            'bind_host': GTN_BIND_HOST,
            'draining': is_instance_draining(),
            'drain_file': GTN_DRAIN_FILE,
            'git_branch': os.environ.get('GTN_GIT_BRANCH', 'main').strip() or 'main',
            'service_name': os.environ.get('GTN_SYSTEMD_SERVICE', '').strip(),
            'base_dir': os.path.dirname(os.path.abspath(__file__)),
        },
        'metrics': metrics,
        'summary': {
            'online_players': online_players,
            'lobby_players': lobby_players,
            'story_players': story_players,
            'rooms': room_count,
            'spectators': spectator_count,
            'history_count': history_count,
        },
    }


def room_rematch_payload(room, sid=None):
    returned_sids = set(getattr(room, '_returned_lobby_sids', set()) or set())
    returned_names = dict(getattr(room, '_returned_lobby_names', {}) or {})
    first_returned_name = ''
    if returned_sids:
        first_sid = next(iter(returned_sids))
        first_returned_name = returned_names.get(first_sid, '')
    return {
        'rematch_votes': len(getattr(room, '_rematch_votes', set()) or set()),
        'rematch_total': len(getattr(room, 'player_sids', []) or []),
        'rematch_has_voted': bool(sid is not None and sid in (getattr(room, '_rematch_votes', set()) or set())),
        'rematch_blocked': bool(returned_sids),
        'rematch_blocked_reason': 'player_returned_lobby' if returned_sids else '',
        'rematch_returned_player_name': first_returned_name,
    }


def get_admin_status_payload_cached():
    now = time.time()
    cached = _ADMIN_STATUS_CACHE.get('data')
    cache_ts = float(_ADMIN_STATUS_CACHE.get('ts') or 0)
    if cached is not None and now - cache_ts < _ADMIN_STATUS_CACHE_SECONDS:
        payload = copy.deepcopy(cached)
        payload['cached'] = True
        return payload
    acquired = _ADMIN_STATUS_LOCK.acquire(blocking=False)
    if not acquired:
        if cached is not None:
            payload = copy.deepcopy(cached)
            payload['cached'] = True
            payload['stale'] = True
            return payload
        _ADMIN_STATUS_LOCK.acquire()
        acquired = True
    try:
        now = time.time()
        cached = _ADMIN_STATUS_CACHE.get('data')
        cache_ts = float(_ADMIN_STATUS_CACHE.get('ts') or 0)
        if cached is not None and now - cache_ts < _ADMIN_STATUS_CACHE_SECONDS:
            payload = copy.deepcopy(cached)
            payload['cached'] = True
            return payload
        payload = get_admin_status_payload()
        _ADMIN_STATUS_CACHE['ts'] = now
        _ADMIN_STATUS_CACHE['data'] = copy.deepcopy(payload)
        return payload
    finally:
        if acquired:
            _ADMIN_STATUS_LOCK.release()




def format_gr_delta_value(value):
    try:
        num = float(value)
    except (TypeError, ValueError):
        num = 0.0
    if abs(num) < 0.05:
        return '±0'
    return f"{num:+.1f}"


install_admin_console_aux(
    ports=AdminConsoleAuxPorts(
        admin_command_tree=lambda: ADMIN_COMMAND_TREE,
        admin_status_attrs=lambda: ADMIN_STATUS_ATTRS,
        card_defs=lambda: CARD_DEFS,
        db_available=lambda: DB_AVAILABLE,
        db_init_error=lambda: DB_INIT_ERROR,
        title_color_tokens=lambda: TITLE_COLOR_TOKENS,
        lock=lambda: _lock,
        rank_monthly_next_run_utc=lambda *args, **kwargs: _rank_monthly_next_run_utc(*args, **kwargs),
        admin_event=lambda *args, **kwargs: admin_event(*args, **kwargs),
        admin_list_title_catalog=lambda *args, **kwargs: admin_list_title_catalog(*args, **kwargs),
        command_error=lambda *args, **kwargs: command_error(*args, **kwargs),
        console_out=lambda *args, **kwargs: console_out(*args, **kwargs),
        db_module=lambda: db_module,
        find_user_for_admin=lambda *args, **kwargs: find_user_for_admin(*args, **kwargs),
        format_replay_id=lambda *args, **kwargs: format_replay_id(*args, **kwargs),
        list_achievement_definitions=lambda *args, **kwargs: list_achievement_definitions(*args, **kwargs),
        list_active_moderation_records=lambda *args, **kwargs: list_active_moderation_records(*args, **kwargs),
        list_admin_users=lambda *args, **kwargs: list_admin_users(*args, **kwargs),
        list_ip_bans=lambda *args, **kwargs: list_ip_bans(*args, **kwargs),
        list_replays=lambda *args, **kwargs: list_replays(*args, **kwargs),
        list_reports=lambda *args, **kwargs: list_reports(*args, **kwargs),
        list_user_titles=lambda *args, **kwargs: list_user_titles(*args, **kwargs),
        load_all_mods=lambda *args, **kwargs: load_all_mods(*args, **kwargs),
        players=lambda: players,
        public_feedback=lambda: public_feedback,
        rank_system=lambda: rank_system,
        rooms=lambda: rooms,
        sort_mods_for_display=lambda *args, **kwargs: sort_mods_for_display(*args, **kwargs),
        story_admin_content_values=lambda *args, **kwargs: story_admin_content_values(*args, **kwargs),
    ),
)


def gr_preview_text_for_sids(mode, sids, viewer_sid):
    payload = gr_preview_payload_for_sids(mode, sids, viewer_sid)
    return payload.get('text', '') if payload else ''


def gr_preview_payload_for_sids(mode, sids, viewer_sid):
    engine_mode, match_type, match_mode = pvp_match_mode_parts(mode)
    if match_type != 'ranked':
        return {
            'applied': False,
            'reason': 'casual_match',
            'match_mode': match_mode,
            'text': '娱乐赛不计段位',
        }
    if not DB_AVAILABLE:
        return {}
    user_ids = []
    for psid in sids or []:
        player = players.get(psid) or {}
        user_ids.append(player.get('user_id') if player.get('is_registered_user') else None)
    if any(uid is None for uid in user_ids):
        return {
            'applied': False,
            'reason': 'guest_participant',
            'text': '本局包含游客，不计段位',
        }
    if any((players.get(psid) or {}).get('entertainment_mods') for psid in sids or []):
        return {
            'applied': False,
            'reason': 'entertainment_mod',
            'text': '本局使用娱乐模组，不计段位',
        }
    viewer = players.get(viewer_sid) or {}
    viewer_user_id = viewer.get('user_id') if viewer.get('is_registered_user') else None
    try:
        preview = preview_rank_match_result(engine_mode, user_ids, viewer_user_id=viewer_user_id)
    except Exception as exc:
        admin_event('error', f'failed to preview rank invite: {exc}')
        return {}
    if not preview.get('applied'):
        reason = preview.get('reason') or ''
        if reason in ('missing_player_ids', 'unknown_user'):
            return {}
        return {
            'applied': False,
            'reason': reason,
            'text': '本局不计段位',
        }
    viewer_preview = preview.get('viewer') or {}
    if not viewer_preview:
        return {}
    win_delta = int(viewer_preview.get('win_delta') or 0)
    loss_delta = int(viewer_preview.get('loss_delta') or 0)
    mods = []
    if viewer_preview.get('daily_double_active'):
        mods.append('今日双倍×2' if not viewer_preview.get('double_card_active') else '今日双倍+双倍卡×3')
    elif viewer_preview.get('double_card_active'):
        mods.append('双倍卡×2')
    if viewer_preview.get('shield_card_active'):
        mods.append('保分卡')
    mod_text = f"（{'，'.join(mods)}）" if mods else ''
    text = f"段位预估{mod_text}：胜 +{win_delta} / 负 -{loss_delta}"
    return {
        'applied': True,
        'text': text,
        'viewer': {
            'label': viewer_preview.get('label'),
            'tier': viewer_preview.get('tier'),
            'sub_tier': viewer_preview.get('sub_tier'),
            'color': viewer_preview.get('color'),
            'points': viewer_preview.get('points'),
            'cap': viewer_preview.get('cap'),
            'win_delta': win_delta,
            'draw_delta': 0,
            'loss_delta': loss_delta,
            'double_card_active': bool(viewer_preview.get('double_card_active')),
            'daily_double_active': bool(viewer_preview.get('daily_double_active')),
            'shield_card_active': bool(viewer_preview.get('shield_card_active')),
            'win_after': viewer_preview.get('win_after') or {},
            'loss_after': viewer_preview.get('loss_after') or {},
        },
    }




ADMIN_CARD_ZONE_ALIASES = {
    'hand': 'hand', 'h': 'hand', '手牌': 'hand',
    'deck': 'deck', 'draw': 'deck', 'drawpile': 'deck', 'd': 'deck', '牌堆': 'deck', '抽牌堆': 'deck',
    'discard': 'discard', 'discardpile': 'discard', 'grave': 'discard', '弃牌': 'discard', '弃牌堆': 'discard',
    'exile': 'exile', 'banish': 'exile', '放逐': 'exile', '放逐区': 'exile',
    'equipment': 'equipment', 'equip': 'equipment', 'root': 'equipment', '装备': 'equipment', '装备区': 'equipment',
    'all': 'all', '*': 'all', '全部': 'all',
}




ADMIN_RESOURCE_ATTRS = {
    'h': 'health', 'health': 'health',
    'maxh': 'max_health', 'max_health': 'max_health',
    'e': 'elixir', 'elixir': 'elixir',
    'maxe': 'max_elixir', 'max_elixir': 'max_elixir',
    'm': 'magic', 'magic': 'magic',
    'maxm': 'max_magic', 'max_magic': 'max_magic',
    'armor': 'armor',
    'invincible': 'invincible', '无敌': 'invincible',
}

ADMIN_STATUS_ATTRS = {
    'poison': 'poison', '中毒': 'poison',
    'fire': 'fire', 'burn': 'fire', '灼烧': 'fire',
    'toxic': 'toxic', '淬毒': 'toxic',
    'triangle': 'triangle_stacks', 'triangle_stacks': 'triangle_stacks', '三角形': 'triangle_stacks',
    'dodge': 'dodge', '闪避': 'dodge',
    'equipment_protection': 'equipment_protection', '装备护甲': 'equipment_protection',
    'skip_turn': 'skip_turn', 'dizzy': 'skip_turn', '眩晕': 'skip_turn',
    'attack_blocked': 'attack_blocked', '禁攻': 'attack_blocked',
    'untargetable': 'untargetable', '无法选中': 'untargetable',
    'sluggish': 'sluggish', '迟缓': 'sluggish',
    'overload': 'overload', '超载': 'overload',
    'foresight': 'foresight', '预知': 'foresight',
    'fracture': 'fracture', '破损': 'fracture',
    'stagnation': 'stagnation', '滞留': 'stagnation',
    'blind': 'blind', '失明': 'blind',
    'heal_block': 'heal_block', '禁疗': 'heal_block',
    'weakness': 'weakness', '虚弱': 'weakness',
    'bleed': 'bleed', '流血': 'bleed',
    'fragment': 'fragment_stacks', 'fragment_stacks': 'fragment_stacks', '碎片': 'fragment_stacks',
}

ADMIN_STATUS_CANONICAL = {
    attr: next(name for name, mapped in ADMIN_STATUS_ATTRS.items() if mapped == attr and name.isascii())
    for attr in set(ADMIN_STATUS_ATTRS.values())
}




_MAINTENANCE_NOTICE_LOCK = threading.Lock()
_MAINTENANCE_NOTICE = {'message': '', 'started_at': 0.0, 'expires_at': 0.0, 'sequence': 0}


def maintenance_notice_payload(notice, now=None):
    """把内部公告状态投影成客户端载荷（纯函数，便于测试）。"""
    current = time.time() if now is None else float(now)
    return build_maintenance_notice_payload(notice, current=current)


def current_maintenance_notice():
    with _MAINTENANCE_NOTICE_LOCK:
        snapshot = dict(_MAINTENANCE_NOTICE)
    return maintenance_notice_payload(snapshot)



def send_system_broadcast(message):
    msg = str(message or '').strip()[:500]
    if not msg:
        return 0
    payload = {
        'nickname': '系统',
        'text': msg,
        'system': True,
        'is_spectator': False,
    }
    now = time.time()
    with _lock:
        append_lobby_chat_locked(payload, now, beta_mode=False)
        append_lobby_chat_locked(payload, now, beta_mode=True)
        append_admin_game_chat_locked(payload, now, scope='system')
        lobby_history_payloads = lobby_chat_history_payloads_locked(LOBBY_CHAT_VISIBLE_LIMIT)
        recipients = [(sid, p.get('status')) for sid, p in players.items()]
    if DB_AVAILABLE:
        for beta_mode in (False, True):
            try:
                record_chat_message(
                    f'lobby:{_lobby_chat_scope_key(beta_mode)}',
                    'system',
                    None,
                    payload.get('nickname', '系统'),
                    payload.get('text', ''),
                    json.dumps({**payload, 'type': 'chat', 'beta_mode': bool(beta_mode)}, ensure_ascii=False),
                    0,
                    hidden=False,
                )
            except Exception as exc:
                admin_event('error', f'failed to persist system lobby chat: {exc}')
    sent = 0
    for sid, status in recipients:
        if status == 'lobby':
            continue
        socketio.emit('chat', payload, room=sid)
        sent += 1
    emit_lobby_chat_history_payloads(lobby_history_payloads)
    socketio.emit('server_broadcast', {'message': f'[系统]{msg}'})
    return sent


# Keep host dependencies late-bound so request-time configuration and patches are honored.
_maintenance_notice_ports = MaintenanceNoticeHttpPorts(
    current_maintenance_notice=lambda *args, **kwargs: current_maintenance_notice(*args, **kwargs),
)
install_maintenance_notice_api(app, ports=_maintenance_notice_ports)




# Resolve the host globals (and export settings) lazily at their original use sites.
_ADMIN_REPLAY_PORTS = AdminReplayPorts(
    db_available=lambda: DB_AVAILABLE,
    db_init_error=lambda: DB_INIT_ERROR,
    command_error=lambda: command_error,
    list_replays=lambda: list_replays,
    normalize_replay_id=lambda: normalize_replay_id,
    get_replay_admin_detail=lambda: get_replay_admin_detail,
    format_replay_id=lambda: format_replay_id,
    default_export_dir=lambda: (
        '/root/gtn-incidents' if os.name != 'nt'
        else os.path.join(os.path.dirname(os.path.abspath(__file__)), 'tmp', 'replay-exports')
    ),
    configured_export_dir=lambda: os.environ.get('GTN_REPLAY_EXPORT_DIR'),
    export_replay_json_file=lambda: export_replay_json_file,
    admin_event=lambda: admin_event,
    release_replay_hold=lambda: release_replay_hold,
    hold_replay=lambda: hold_replay,
)


# Resolve the host globals lazily, including the exception classes during matching.
_ADMIN_COMMUNITY_PORTS = AdminCommunityPorts(
    db_available=lambda: DB_AVAILABLE,
    db_init_error=lambda: DB_INIT_ERROR,
    command_error=lambda: command_error,
    community_ops_error=lambda: CommunityOpsError,
    sqlite_operational_error=lambda: sqlite3.OperationalError,
    list_community_ops_workspace=lambda: list_community_ops_workspace,
    create_community_announcement=lambda: create_community_announcement,
    mutate_community_announcement=lambda: mutate_community_announcement,
    create_community_poll=lambda: create_community_poll,
    mutate_community_poll=lambda: mutate_community_poll,
)


def execute_admin_command(line, _internal=False, actor='adminconsole'):
    return _execute_admin_command_runtime(line, _internal=_internal, actor=actor)


# 批35：管理台命令引擎已迁至 gtn/application/admin_command_runtime.py。
# 宿主全局由下方端口对象在调用时惰性解析；命令集合、解析、输出与审计不变。
_ADMIN_COMMAND_RUNTIME_PORTS = AdminCommandRuntimePorts(
    ADMIN_CARD_ZONE_ALIASES=lambda: ADMIN_CARD_ZONE_ALIASES,
    ADMIN_COMMAND_TREE=lambda: ADMIN_COMMAND_TREE,
    ADMIN_EVENTS=lambda: ADMIN_EVENTS,
    ADMIN_RESOURCE_ATTRS=lambda: ADMIN_RESOURCE_ATTRS,
    ADMIN_STATUS_ATTRS=lambda: ADMIN_STATUS_ATTRS,
    ADMIN_STATUS_CANONICAL=lambda: ADMIN_STATUS_CANONICAL,
    APP_MODULE_FILE=lambda: __file__,
    BUILTIN_SETUP_CARD_IDS=lambda: BUILTIN_SETUP_CARD_IDS,
    CARD_DEFS=lambda: CARD_DEFS,
    CONTENT_DISABLE_FORCE_CARD_IDS=lambda: CONTENT_DISABLE_FORCE_CARD_IDS,
    CONTENT_DISABLE_SCOPES=lambda: CONTENT_DISABLE_SCOPES,
    CardInstance=lambda: CardInstance,
    DB_AVAILABLE=lambda: DB_AVAILABLE,
    DB_INIT_ERROR=lambda: DB_INIT_ERROR,
    DEFAULT_RETENTION_DAYS=lambda: DEFAULT_RETENTION_DAYS,
    GTN_DRAIN_FILE=lambda: GTN_DRAIN_FILE,
    GTN_INSTANCE_ID=lambda: GTN_INSTANCE_ID,
    GTN_PORT=lambda: GTN_PORT,
    GTN_VERSION=lambda: GTN_VERSION,
    GameEngine=lambda: GameEngine,
    MATCH_HISTORY=lambda: MATCH_HISTORY,
    VALID_MODERATION_ACTIONS=lambda: VALID_MODERATION_ACTIONS,
    VALID_REPORT_ACTIONS=lambda: VALID_REPORT_ACTIONS,
    VANILLA_MOD_FILENAME=lambda: VANILLA_MOD_FILENAME,
    _ADMIN_COMMUNITY_PORTS=lambda: _ADMIN_COMMUNITY_PORTS,
    _ADMIN_REPLAY_PORTS=lambda: _ADMIN_REPLAY_PORTS,
    _MAINTENANCE_NOTICE=lambda: _MAINTENANCE_NOTICE,
    _MAINTENANCE_NOTICE_LOCK=lambda: _MAINTENANCE_NOTICE_LOCK,
    _STORY_PRESENCES=lambda: _STORY_PRESENCES,
    _STORY_PRESENCE_LOCK=lambda: _STORY_PRESENCE_LOCK,
    _active_story_presences=lambda: _active_story_presences,
    _apply_report_moderation_action=lambda: _apply_report_moderation_action,
    _clear_ip_ban_status_cache=lambda: _clear_ip_ban_status_cache,
    _clear_room_pending_on_forfeit=lambda: _clear_room_pending_on_forfeit,
    _disconnect_account_sockets=lambda: _disconnect_account_sockets,
    _force_player_death_ignoring_saves=lambda: _force_player_death_ignoring_saves,
    _format_achievement_unlocked_items=lambda: _format_achievement_unlocked_items,
    _lobby_chat_recent_locked=lambda: _lobby_chat_recent_locked,
    _lock=lambda: _lock,
    _notify_user_warning_record=lambda: _notify_user_warning_record,
    _player_uses_automatic_afk_check=lambda: _player_uses_automatic_afk_check,
    _rank_console_command=lambda: _rank_console_command,
    _replay_cleanup_lock=lambda: _replay_cleanup_lock,
    _schedule_game_over_cleanup=lambda: _schedule_game_over_cleanup,
    _set_room_draw=lambda: _set_room_draw,
    _translate_structured_admin_command=lambda: _translate_structured_admin_command,
    account_integrity=lambda: account_integrity,
    adjust_user_golden_dew=lambda: adjust_user_golden_dew,
    adjust_user_thorn_dew=lambda: adjust_user_thorn_dew,
    admin_adjust_user_gr=lambda: admin_adjust_user_gr,
    admin_change_user_password=lambda: admin_change_user_password,
    admin_change_username=lambda: admin_change_username,
    admin_clear_user_role=lambda: admin_clear_user_role,
    admin_event=lambda: admin_event,
    admin_grant_user_achievement=lambda: admin_grant_user_achievement,
    admin_grant_user_title=lambda: admin_grant_user_title,
    admin_list_title_catalog=lambda: admin_list_title_catalog,
    admin_match_record=lambda: admin_match_record,
    admin_remove_user_title=lambda: admin_remove_user_title,
    admin_restore_deleted_user=lambda: admin_restore_deleted_user,
    admin_set_title_catalog_style=lambda: admin_set_title_catalog_style,
    admin_set_user_ban=lambda: admin_set_user_ban,
    admin_set_user_gr=lambda: admin_set_user_gr,
    admin_set_user_role=lambda: admin_set_user_role,
    admin_snapshot_user_gr=lambda: admin_snapshot_user_gr,
    afdian_service=lambda: afdian_service,
    backfill_achievements_from_matches=lambda: backfill_achievements_from_matches,
    backfill_cards_played_achievements_from_matches=lambda: backfill_cards_played_achievements_from_matches,
    backfill_match_thorn_dew_from_matches=lambda: backfill_match_thorn_dew_from_matches,
    ban_error_payload=lambda: ban_error_payload,
    battle_pass=lambda: battle_pass,
    broadcast_game_state=lambda: broadcast_game_state,
    broadcast_lobby=lambda: broadcast_lobby,
    build_admin_players=lambda: build_admin_players,
    build_admin_rooms=lambda: build_admin_rooms,
    build_mod_loadout=lambda: build_mod_loadout,
    chat_mute_key=lambda: chat_mute_key,
    checkpoint_db=lambda: checkpoint_db,
    cleanup_old_replays=lambda: cleanup_old_replays,
    cleanup_orphan_replay_blobs=lambda: cleanup_orphan_replay_blobs,
    clear_leaderboard_cache=lambda: clear_leaderboard_cache,
    command_error=lambda: command_error,
    compensate_legacy_match_thorn_dew=lambda: compensate_legacy_match_thorn_dew,
    current_gr_season=lambda: current_gr_season,
    db_module=lambda: db_module,
    deactivate_content_disable=lambda: deactivate_content_disable,
    execute_admin_community_command=lambda: execute_admin_community_command,
    execute_admin_replay_command=lambda: execute_admin_replay_command,
    execute_story_admin_command=lambda: execute_story_admin_command,
    fill_room_draft_by_admin=lambda: fill_room_draft_by_admin,
    find_user_for_admin=lambda: find_user_for_admin,
    format_duration_zh=lambda: format_duration_zh,
    get_admin_status_payload=lambda: get_admin_status_payload,
    get_admin_status_payload_light=lambda: get_admin_status_payload_light,
    get_db_connection=lambda: get_db_connection,
    get_report_detail=lambda: get_report_detail,
    get_user_achievement_center=lambda: get_user_achievement_center,
    get_user_ban_status=lambda: get_user_ban_status,
    get_user_by_id=lambda: get_user_by_id,
    get_user_golden_dew=lambda: get_user_golden_dew,
    get_user_role_profile=lambda: get_user_role_profile,
    get_user_thorn_dew=lambda: get_user_thorn_dew,
    get_user_title_center=lambda: get_user_title_center,
    invalidate_content_disable_cache=lambda: invalidate_content_disable_cache,
    is_instance_draining=lambda: is_instance_draining,
    list_active_moderation_records=lambda: list_active_moderation_records,
    list_admin_users=lambda: list_admin_users,
    list_card_draft_stats=lambda: list_card_draft_stats,
    list_content_disables=lambda: list_content_disables,
    list_ip_bans=lambda: list_ip_bans,
    list_leaderboard=lambda: list_leaderboard,
    list_opening_event_stats=lambda: list_opening_event_stats,
    list_reports=lambda: list_reports,
    list_repository_objects=lambda: list_repository_objects,
    list_user_roles=lambda: list_user_roles,
    list_user_thorn_dew_transactions=lambda: list_user_thorn_dew_transactions,
    load_all_mods=lambda: load_all_mods,
    maintenance_notice_payload=lambda: maintenance_notice_payload,
    minigame_2048_service=lambda: minigame_2048_service,
    minigame_suika_service=lambda: minigame_suika_service,
    mute_user=lambda: mute_user,
    normalize_card_flag=lambda: normalize_card_flag,
    parse_title_style=lambda: parse_title_style,
    permanently_delete_repository_object=lambda: permanently_delete_repository_object,
    player_loadout_hash=lambda: player_loadout_hash,
    players=lambda: players,
    public_feedback=lambda: public_feedback,
    rank_system=lambda: rank_system,
    rebuild_card_draft_win_stats_from_matches=lambda: rebuild_card_draft_win_stats_from_matches,
    rebuild_gr_from_matches=lambda: rebuild_gr_from_matches,
    rebuild_user_play_seconds_from_matches=lambda: rebuild_user_play_seconds_from_matches,
    rebuild_user_stats_from_matches=lambda: rebuild_user_stats_from_matches,
    recall_chat_messages_for_actor=lambda: recall_chat_messages_for_actor,
    recall_chat_messages_from_sender=lambda: recall_chat_messages_from_sender,
    recent_suspicious_events=lambda: recent_suspicious_events,
    record_room_replay_action=lambda: record_room_replay_action,
    refresh_online_user_titles=lambda: refresh_online_user_titles,
    remove_player_by_admin=lambda: remove_player_by_admin,
    render_admin_help=lambda: render_admin_help,
    resolve_report_entry=lambda: resolve_report_entry,
    room_mod_payload=lambda: room_mod_payload,
    room_player_nickname=lambda: room_player_nickname,
    rooms=lambda: rooms,
    run_off_event_loop=lambda: run_off_event_loop,
    runtime_card_pool_issue=lambda: runtime_card_pool_issue,
    runtime_disabled_mod_card_ids=lambda: runtime_disabled_mod_card_ids,
    send_admin_game_chat_message=lambda: send_admin_game_chat_message,
    send_afk_check_to_player=lambda: send_afk_check_to_player,
    send_system_broadcast=lambda: send_system_broadcast,
    set_instance_draining=lambda: set_instance_draining,
    set_ip_ban=lambda: set_ip_ban,
    set_room_player_attr=lambda: set_room_player_attr,
    set_user_equipped_titles=lambda: set_user_equipped_titles,
    set_user_title_name_style=lambda: set_user_title_name_style,
    socketio=lambda: socketio,
    spend_user_thorn_dew=lambda: spend_user_thorn_dew,
    storage_summary=lambda: storage_summary,
    title_style_json=lambda: title_style_json,
    title_style_plain_text=lambda: title_style_plain_text,
    unknown_command_error=lambda: unknown_command_error,
    update_user_warning=lambda: update_user_warning,
    upsert_content_disable=lambda: upsert_content_disable,
    vacuum_db=lambda: vacuum_db,
)
_install_admin_command_runtime(_ADMIN_COMMAND_RUNTIME_PORTS)


# 批34：admin_completions 已迁至 gtn/application/admin_console_aux.py（由 install_admin_console_aux 注入端口）。


def _deleted_account_tokens(values):
    """返回补全值里属于已注销账号的令牌集合（一次查询，供下拉详情标记）。"""
    if not DB_AVAILABLE or not values:
        return set()
    tokens = {str(value or '') for value in values if str(value or '').strip()}
    if not tokens:
        return set()
    try:
        with get_db_connection() as conn:
            rows = conn.execute(
                'SELECT id, player_id, username FROM users WHERE deleted_at IS NOT NULL LIMIT 500',
            ).fetchall()
    except Exception:
        return set()
    deleted = set()
    for row in rows or []:
        for raw in (str(row['id']), str(row['player_id'] or ''), str(row['username'] or '')):
            if raw and raw in tokens:
                deleted.add(raw)
    return deleted


def admin_console_completion_items(line):
    values = admin_completions(line)
    deleted_tokens = _deleted_account_tokens(values)
    raw = str(line or '')
    if raw.lstrip().startswith('/'):
        leading = len(raw) - len(raw.lstrip())
        raw = raw[:leading] + raw.lstrip()[1:].lstrip()
    try:
        parts = shlex.split(raw)
    except ValueError:
        parts = raw.split()
    trailing_space = raw.endswith(' ')
    position = len(parts) if trailing_space else max(0, len(parts) - 1)
    node = {'children': {
        name: meta for name, meta in ADMIN_COMMAND_TREE.items()
        if not meta.get('hidden')
    }}
    # help 路径：定位到 help 的展示子树（help <命令> <子命令>…）
    is_help = bool(parts) and str(parts[0]).lower() == 'help'
    walk_parts = parts[1:position] if is_help else parts[:position]
    for token in walk_parts:
        child = (node.get('children', {}) or {}).get(str(token).lower())
        if child and not child.get('hidden'):
            node = child
    items = []
    for value in values:
        text_value = str(value or '')
        meta = (node.get('children', {}) or {}).get(text_value.lower())
        if meta and not meta.get('hidden'):
            detail = meta.get('summary', '')
            kind = 'command'
        elif re.fullmatch(r'\d+', text_value):
            detail = '数值或序号'
            kind = 'number'
        elif text_value.startswith('R-'):
            detail = '回放'
            kind = 'replay'
        elif text_value.startswith('#'):
            detail = '序号'
            kind = 'index'
        elif '=' in text_value:
            detail = '可选参数'
            kind = 'option'
        elif db_module.PLAYER_ID_RE.fullmatch(text_value.upper()):
            detail = '已注销账号' if text_value in deleted_tokens else '玩家ID'
            kind = 'player'
        else:
            detail = '已注销账号' if text_value in deleted_tokens else ''
            kind = 'value'
        items.append({'value': text_value, 'detail': detail, 'kind': kind})
    return items


def remove_player_by_admin(sid):
    if sid not in players:
        return None
    mark_player_session_last_seen_locked(players[sid], exclude_sid=sid)
    nickname = players[sid]['nickname']
    room_id = players[sid].get('room_id')
    spectating_room = players[sid].get('spectating_room')
    if room_id is not None and room_id in rooms:
        room = rooms[room_id]
        for other_sid in room.player_sids:
            if other_sid != sid and room_player_session_is_current(room, other_sid):
                socketio.emit('opponent_disconnected', room_event_context(room), room=other_sid)
                players[other_sid]['room_id'] = None
                players[other_sid]['status'] = 'lobby'
        for spid in list(room.spectators):
            if room_spectator_session_is_current(room, spid):
                players[spid]['spectating_room'] = None
                players[spid]['status'] = 'lobby'
                socketio.emit('spectate_leave', room_event_context(room), room=spid)
        for t in room.reconnect_timers.values():
            t.cancel()
        _cancel_game_over_cleanup_timer(room)
        del rooms[room_id]
    elif spectating_room is not None and spectating_room in rooms:
        room = rooms[spectating_room]
        if sid in room.spectators:
            room.spectators.remove(sid)
    for inv_sid, target_sid in list(invites.items()):
        if inv_sid == sid or target_sid == sid:
            del invites[inv_sid]
    if sid in teams:
        team = teams[sid]
        for member_sid in list(team.get('members', [])):
            if member_sid in teams:
                del teams[member_sid]
            if member_sid in players and member_sid != sid:
                socketio.emit('team_disbanded', {}, room=member_sid)
    del players[sid]
    return nickname




def set_room_player_attr(room_id, pidx, key, val):
    attr = ADMIN_RESOURCE_ATTRS.get(key)
    if not attr:
        return False, f'未知属性：{key}'
    with _lock:
        if room_id not in rooms:
            return False, f'不存在房间：{room_id}'
        room = rooms[room_id]
        e = room.engine
        if pidx < 0 or pidx >= len(e.players):
            return False, f'玩家序号必须在 0-{len(e.players) - 1} 之间'
        ps = e.players[pidx]
        if not hasattr(ps, attr):
            return False, f'玩家没有属性：{attr}'
        if attr == 'health':
            if val <= 0:
                _force_player_death_ignoring_saves(room, pidx, e.pn(pidx), '被管理员强制设为0H', log=True)
            else:
                setattr(ps, attr, val)
                ps.max_health = max(ps.max_health, val)
                e._check_game_over()
        elif attr == 'elixir':
            setattr(ps, attr, val)
            ps.max_elixir = max(ps.max_elixir, val)
        elif attr == 'magic':
            setattr(ps, attr, val)
            ps.max_magic = max(ps.max_magic, val)
        elif attr == 'max_health':
            ps.max_health = max(1, val)
            ps.base_max_health = ps.max_health
            ps.health = min(ps.health, ps.max_health)
        elif attr == 'max_elixir':
            ps.max_elixir = max(0, val)
            ps.elixir = min(ps.elixir, ps.max_elixir)
        elif attr == 'max_magic':
            ps.max_magic = max(0, val)
            ps.magic = min(ps.magic, ps.max_magic)
        elif attr == 'invincible':
            if val > 0:
                e._set_invincible_until_next_own_turn_end(pidx)
            else:
                e._clear_invincible_state(pidx)
        else:
            setattr(ps, attr, max(0, val))
        broadcast_game_state(room)
    return True, f'已设置房间 {room_id} 的玩家 {pidx}：{key}={val}'




def enforce_ranked_availability_locked():
    """关闭时仅把大厅中的天梯玩家切到娱乐，不触碰已创建的对局。"""
    availability = ranked_availability.ranked_status()
    if availability['open']:
        return availability
    for sid, player in list(players.items()):
        if player.get('status') != 'lobby' or player.get('match_type') != 'ranked':
            continue
        player['match_type'] = 'casual'
        player['match_mode'] = normalize_pvp_match_mode(f"casual_{player.get('mode', '1v1')}")
        try:
            apply_casual_mode_loadout_to_player(
                player,
                disabled_mods=player.get('preferred_disabled_mods', player.get('disabled_mods', [])),
                match_mode=player['match_mode'],
            )
        except Exception as exc:
            admin_event('error', f'ranked closed casual loadout failed sid={sid}: {exc}')
        socketio.emit('lobby_mode_confirmed', {
            'mode': player.get('mode'),
            'match_type': 'casual',
            'match_mode': player['match_mode'],
            'reason': 'ranked_closed',
        }, room=sid)
    return availability


def _build_lobby_update_payloads_locked():
    availability = enforce_ranked_availability_locked()
    scope_payload_cache = {}

    def mode_counts_for_scope(beta_mode):
        counts = {mode: 0 for mode in PVP_MATCH_MODES}
        counts.update({mode: 0 for mode in PVP_MODES})
        excluded_statuses = {'solo', 'tutorial', 'spectating'}
        for player in players.values():
            if bool(player.get('beta_mode', False)) != bool(beta_mode):
                continue
            if player.get('status') in excluded_statuses:
                continue
            mode = player.get('mode', '1v1')
            match_mode = player_match_mode(player)
            if mod_unlock_required_for_match_mode(player, match_mode):
                continue
            counts[match_mode] += 1
            if mode in counts:
                counts[mode] += 1
        return counts

    def team_list_for_scope(beta_mode):
        team_list = []
        seen_teams = set()
        for team in teams.values():
            team_id = id(team)
            if team_id in seen_teams:
                continue
            seen_teams.add(team_id)
            member_sids = [ms for ms in team['members'] if ms in players]
            if not member_sids:
                continue
            if any(bool(players[ms].get('beta_mode')) != bool(beta_mode) for ms in member_sids):
                continue
            member_infos = [public_player_info(ms, players[ms]) for ms in member_sids]
            team_list.append({
                'leader': team['leader'],
                'members': [info['nickname'] for info in member_infos],
                'member_infos': member_infos,
                'member_sids': member_sids,
                'has_admin_player': any(info.get('is_admin_player') for info in member_infos),
                'special_role_sort': min([info.get('special_role_sort', 99) for info in member_infos] or [99]),
            })
        team_list.sort(key=lambda item: (
            item.get('special_role_sort', 99),
            ' '.join(item.get('members') or []).lower()
        ))
        return team_list

    def payload_base_for_scope(beta_mode):
        key = runtime_scope_key(beta_mode)
        if key not in scope_payload_cache:
            scope_payload_cache[key] = {
                'players': get_lobby_list(beta_mode),
                'ongoing_games': get_ongoing_games(beta_mode),
                'teams': team_list_for_scope(beta_mode),
                'mode_counts': mode_counts_for_scope(beta_mode),
                'chat_history': _lobby_chat_history_payload_locked(LOBBY_CHAT_VISIBLE_LIMIT, beta_mode),
            }
        return scope_payload_cache[key]

    payloads = []
    for sid, p in players.items():
        if p['status'] == 'lobby':
            base = copy.deepcopy(payload_base_for_scope(p.get('beta_mode', False)))
            payloads.append((sid, {
                'players': base['players'],
                'your_sid': sid,
                'ongoing_games': base['ongoing_games'],
                'teams': base['teams'],
                'mode_counts': base['mode_counts'],
                'your_team': teams[sid]['members'] if sid in teams else None,
                'your_team_leader': teams[sid]['leader'] if sid in teams else None,
                'your_mode': p.get('mode', '1v1'),
                'your_match_type': p.get('match_type', 'casual'),
                'your_match_mode': player_match_mode(p),
                'season': current_gr_season(),
                'ranked_availability': availability,
                'beta_mode': bool(p.get('beta_mode', False)),
                'chat_history': base['chat_history'],
            }))
    return payloads


def _broadcast_lobby_worker():
    global _LOBBY_BROADCAST_PENDING, _LOBBY_BROADCAST_DIRTY, LAST_LOBBY_UPDATE_AT
    try:
        while True:
            if _LOBBY_BROADCAST_DELAY_SECONDS > 0:
                try:
                    socketio.sleep(_LOBBY_BROADCAST_DELAY_SECONDS)
                except Exception:
                    time.sleep(_LOBBY_BROADCAST_DELAY_SECONDS)
            try:
                started = time.perf_counter()
                with _lock:
                    payloads = _build_lobby_update_payloads_locked()
                for sid, payload in payloads:
                    socketio.emit('lobby_update', payload, room=sid)
                LAST_LOBBY_UPDATE_AT = iso_now()
                record_socket_broadcast(None, (time.perf_counter() - started) * 1000, recipients=len(payloads))
            except Exception as exc:
                admin_event('error', f'lobby broadcast failed: {exc}')
            with _LOBBY_BROADCAST_LOCK:
                if _LOBBY_BROADCAST_DIRTY:
                    _LOBBY_BROADCAST_DIRTY = False
                    continue
                _LOBBY_BROADCAST_PENDING = False
                break
    except Exception as exc:
        # Ensure _LOBBY_BROADCAST_PENDING is reset even on unexpected errors
        admin_event('error', f'lobby broadcast worker crashed: {exc}')
        with _LOBBY_BROADCAST_LOCK:
            _LOBBY_BROADCAST_PENDING = False


def broadcast_lobby():
    global _LOBBY_BROADCAST_PENDING, _LOBBY_BROADCAST_DIRTY
    with _LOBBY_BROADCAST_LOCK:
        if _LOBBY_BROADCAST_PENDING:
            _LOBBY_BROADCAST_DIRTY = True
            return
        _LOBBY_BROADCAST_PENDING = True
        _LOBBY_BROADCAST_DIRTY = False
    try:
        socketio.start_background_task(_broadcast_lobby_worker)
    except Exception:
        threading.Thread(target=_broadcast_lobby_worker, name='lobby-broadcast', daemon=True).start()


def _reality_banner_payload(room):
    """操纵现实：本局生效事件（供选牌/配装界面顶部横幅）。"""
    engine = getattr(room, 'engine', None)
    events = sorted(int(x) for x in (getattr(engine, 'reality_events', None) or set()))
    if not events:
        return {}
    from gtn.rules.reality_events import REALITY_EVENTS
    return {
        'reality_events': [
            {'id': cid, 'name': REALITY_EVENTS.get(cid, {}).get('name', str(cid)),
             'desc': REALITY_EVENTS.get(cid, {}).get('desc', '')}
            for cid in events
        ],
    }


def send_draft_state(room, pidx):
    sid = room.player_sids[pidx]
    if not room_player_session_is_current(room, sid):
        return
    engine = room.engine
    your_status = engine.get_player_status(pidx)
    options = engine.draft_options[pidx]
    picks = engine.draft_picks[pidx]
    rerolls = engine.draft_rerolls[pidx]
    total_rounds = engine.draft_target_count(pidx) if hasattr(engine, 'draft_target_count') else DECK_SIZE
    others_picks_count = {}
    others_status = {}
    others_total_rounds = {}
    if room.mode == '2v2':
        for i in range(4):
            if i != pidx:
                others_picks_count[i] = len(engine.draft_picks[i])
                others_status[i] = engine.get_player_status(i)
                others_total_rounds[i] = engine.draft_target_count(i) if hasattr(engine, 'draft_target_count') else DECK_SIZE
    else:
        opp_pidx = 1 - pidx
        others_picks_count[opp_pidx] = len(engine.draft_picks[opp_pidx])
        others_status[opp_pidx] = engine.get_player_status(opp_pidx)
        others_total_rounds[opp_pidx] = engine.draft_target_count(opp_pidx) if hasattr(engine, 'draft_target_count') else DECK_SIZE
    # 2v2：给队友看彼此已选的牌（不含对手），方便协同构筑。
    teammate_pidx = None
    if room.mode == '2v2' and hasattr(engine, 'teams'):
        for pair in (engine.teams or []):
            if pidx in pair:
                teammate_pidx = next((i for i in pair if i != pidx), None)
                break
    teammate_picks = (
        list(engine.draft_picks[teammate_pidx] or [])
        if teammate_pidx is not None and teammate_pidx < len(engine.draft_picks)
        else []
    )
    payload = {
        'options': [c.to_dict() for c in options],
        'picks': picks,
        'setup_preview_cards': engine.preview_setup_cards(pidx) if hasattr(engine, 'preview_setup_cards') else [],
        'rerolls': rerolls,
        'teammate_pidx': teammate_pidx,
        'teammate_picks': teammate_picks,
        'round': len(picks) + 1,
        'total_rounds': total_rounds,
        'others_picks_count': others_picks_count,
        'others_status': others_status,
        'others_total_rounds': others_total_rounds,
        'opponent_picks_count': next(iter(others_picks_count.values()), 0) if room.mode != '2v2' else 0,
        'mode': room.mode,
        'player_names': engine.player_names,
        'room_id': room.room_id,
        'match_key': room_match_key(room),
        'your_id': pidx,
        'your_status': your_status,
        'enemy_ids': engine.get_all_enemies(pidx) if room.mode == '2v2' and hasattr(engine, 'get_all_enemies') else ([1 - pidx] if pidx in (0, 1) else []),
        'player_skins': [player_skin_for_sid(psid, room) for psid in room.player_sids],
        'player_skin_looks': [player_skin_look_for_sid(psid, room) for psid in room.player_sids],
        'player_avatar_kinds': [player_avatar_kind_for_sid(psid, room) for psid in room.player_sids],
        'player_card_skins': [player_card_skin_for_sid(psid, room) for psid in room.player_sids],
        'selected_opening_events': _selected_opening_event_names(engine),
        'room_chat_history': room_chat_history_for_sid(room, sid),
        **_pregame_timer_payload(room, pidx, your_status),
        **_reality_banner_payload(room),
    }
    payload.update(_watched_pregame_timer_payload(room, pidx))
    payload.update(instance_payload())
    payload.update(room_mod_payload(room))
    payload.update(_room_disconnect_state_payload(room, sid))
    socketio.emit('draft_state', payload, room=sid)


def send_pregame_status_update(room, targets=None):
    """Update draft/setup progress without rebuilding another player's UI."""
    engine = room.engine
    if targets is None:
        targets = range(len(room.player_sids))
    for pidx in targets:
        if pidx < 0 or pidx >= len(room.player_sids):
            continue
        sid = room.player_sids[pidx]
        if not room_player_session_is_current(room, sid):
            continue
        total_rounds = engine.draft_target_count(pidx) if hasattr(engine, 'draft_target_count') else DECK_SIZE
        others_picks_count = {}
        others_status = {}
        others_total_rounds = {}
        if room.mode == '2v2':
            for i in range(4):
                if i != pidx:
                    others_picks_count[i] = len(engine.draft_picks[i])
                    others_status[i] = engine.get_player_status(i)
                    others_total_rounds[i] = engine.draft_target_count(i) if hasattr(engine, 'draft_target_count') else DECK_SIZE
        else:
            opp_pidx = 1 - pidx
            others_picks_count[opp_pidx] = len(engine.draft_picks[opp_pidx])
            others_status[opp_pidx] = engine.get_player_status(opp_pidx)
            others_total_rounds[opp_pidx] = engine.draft_target_count(opp_pidx) if hasattr(engine, 'draft_target_count') else DECK_SIZE
        payload = {
            'round': len(engine.draft_picks[pidx]) + 1,
            'total_rounds': total_rounds,
            'others_picks_count': others_picks_count,
            'others_status': others_status,
            'others_total_rounds': others_total_rounds,
            'opponent_picks_count': next(iter(others_picks_count.values()), 0) if room.mode != '2v2' else 0,
            'mode': room.mode,
            'player_names': engine.player_names,
            'room_id': room.room_id,
            'match_key': room_match_key(room),
            'your_id': pidx,
            'your_status': engine.get_player_status(pidx),
            'selected_opening_events': _selected_opening_event_names(engine),
            'room_chat_history': room_chat_history_for_sid(room, sid),
            **_pregame_timer_payload(room, pidx, engine.get_player_status(pidx)),
        }
        payload.update(_watched_pregame_timer_payload(room, pidx))
        payload.update(instance_payload())
        payload.update(_room_disconnect_state_payload(room, sid))
        socketio.emit('pregame_status_update', payload, room=sid)


def _start_socket_background_task(fn, *args, **kwargs):
    try:
        socketio.start_background_task(fn, *args, **kwargs)
    except Exception:
        threading.Thread(target=fn, args=args, kwargs=kwargs, daemon=True).start()


def schedule_pregame_state(room, pidx, allow_sub_choice=False):
    _start_socket_background_task(send_pregame_state, room, pidx, allow_sub_choice=allow_sub_choice)


def schedule_pregame_status_update(room, targets=None):
    _start_socket_background_task(send_pregame_status_update, room, targets=targets)


def schedule_event_state(room, pidx):
    _start_socket_background_task(send_event_state, room, pidx)


def schedule_start_game(room):
    if getattr(room, '_start_game_scheduled', False):
        return
    room._start_game_scheduled = True
    _start_socket_background_task(start_game, room)


def send_event_state(room, pidx):
    sid = room.player_sids[pidx]
    if not room_player_session_is_current(room, sid):
        return
    engine = room.engine
    events = []
    for event in engine.opening_event_options[pidx]:
        payload = dict(event) if isinstance(event, dict) else event
        event_id = payload.get('id') if isinstance(payload, dict) else None
        if isinstance(payload, dict) and str(event_id).isdigit() and int(event_id) in GameEngine.OPENING_EVENTS:
            payload = event_text(int(event_id), payload)
        events.append(payload)
    others_selected = {}
    if room.mode == '2v2':
        for i in range(4):
            if i != pidx:
                others_selected[i] = engine.opening_event_picks[i] is not None
    else:
        opp_idx = 1 - pidx
        others_selected[opp_idx] = engine.opening_event_picks[opp_idx] is not None
    payload = {
        'events': events,
        'others_selected': others_selected,
        'my_pick': engine.opening_event_picks[pidx],
        'magic_options': engine.opening_event_magic_options[pidx],
        'rerolls': engine.draft_rerolls[pidx],
        'draft_picks': engine.draft_picks[pidx],
        'mode': room.mode,
        'player_names': engine.player_names,
        'room_id': room.room_id,
        'match_key': room_match_key(room),
        'your_id': pidx,
        'enemy_ids': engine.get_all_enemies(pidx) if room.mode == '2v2' and hasattr(engine, 'get_all_enemies') else ([1 - pidx] if pidx in (0, 1) else []),
        'player_skins': [player_skin_for_sid(psid, room) for psid in room.player_sids],
        'player_skin_looks': [player_skin_look_for_sid(psid, room) for psid in room.player_sids],
        'player_avatar_kinds': [player_avatar_kind_for_sid(psid, room) for psid in room.player_sids],
        'player_card_skins': [player_card_skin_for_sid(psid, room) for psid in room.player_sids],
        'selected_opening_events': _selected_opening_event_names(engine),
        'room_chat_history': room_chat_history_for_sid(room, sid),
        **_pregame_timer_payload(room, pidx, 'event_select'),
        **_reality_banner_payload(room),
    }
    payload.update(_watched_pregame_timer_payload(room, pidx))
    payload.update(instance_payload())
    payload.update(room_mod_payload(room))
    payload.update(_room_disconnect_state_payload(room, sid))
    socketio.emit('event_select', payload, room=sid)


def _opening_event_by_id(engine, event_id):
    if event_id is None:
        return None
    text_id = str(event_id)
    for options in getattr(engine, 'opening_event_options', []) or []:
        for ev in options or []:
            if ev and str(ev.get('id')) == text_id:
                payload = dict(ev)
                if text_id.isdigit() and int(text_id) in GameEngine.OPENING_EVENTS:
                    payload = event_text(int(text_id), payload)
                return payload
    base = getattr(engine, 'OPENING_EVENTS', {}).get(int(event_id)) if str(event_id).isdigit() else None
    return event_text(int(event_id), dict(base)) if base else None


def send_event_reveal_state(room, pidx):
    sid = room.player_sids[pidx]
    if sid not in players:
        return
    engine = room.engine
    picks = []
    for idx, picked_id in enumerate(engine.opening_event_picks):
        ev = _opening_event_by_id(engine, picked_id)
        picks.append({
            'player_id': idx,
            'player_name': engine.player_names[idx] if idx < len(engine.player_names) else f'P{idx + 1}',
            'event': ev,
            'ready': bool(getattr(engine, 'player_draft_started', [False] * len(engine.opening_event_picks))[idx]),
        })
    payload = {
        'picks': picks,
        'my_pick': engine.opening_event_picks[pidx],
        'my_ready': bool(getattr(engine, 'player_draft_started', [False] * len(engine.opening_event_picks))[pidx]),
        'mode': room.mode,
        'player_names': engine.player_names,
        'room_id': room.room_id,
        'match_key': room_match_key(room),
        'your_id': pidx,
        'enemy_ids': engine.get_all_enemies(pidx) if room.mode == '2v2' and hasattr(engine, 'get_all_enemies') else ([1 - pidx] if pidx in (0, 1) else []),
        'room_chat_history': room_chat_history_for_sid(room, sid),
    }
    payload.update(_watched_pregame_timer_payload(room, pidx))
    payload.update(instance_payload())
    payload.update(room_mod_payload(room))
    payload.update(_room_disconnect_state_payload(room, sid))
    socketio.emit('event_reveal', payload, room=sid)


ROOM_STATE_BROADCAST_DELAY_SECONDS = _env_float('GTN_ROOM_STATE_BROADCAST_DELAY_SECONDS', 0.06)
_CASUAL_1V1_LOG_SLICE = None
if os.environ.get('GTN_CASUAL_1V1_LOG_ADAPTER') == '1':
    from gtn.transport.log_delivery import slice_state_log_for_recipient as _CASUAL_1V1_LOG_SLICE


def room_spectator_count(room):
    try:
        return sum(1 for sid in (getattr(room, 'spectators', []) or []) if sid in players)
    except Exception:
        return len(getattr(room, 'spectators', []) or [])


def room_spectator_players(room):
    result = []
    seen = set()
    room_id = getattr(room, 'room_id', None)
    for sid in (getattr(room, 'spectators', []) or []):
        if sid in seen:
            continue
        seen.add(sid)
        player = players.get(sid)
        if not player:
            continue
        if player.get('status') != 'spectating' or player.get('spectating_room') != room_id:
            continue
        result.append(public_player_info(sid, player))
    result.sort(key=lambda item: (
        item.get('special_role_sort', 99),
        item.get('nickname', '').lower(),
    ))
    return result


def _broadcast_game_state_now(room, *, action_lock_held=False):
    _broadcast_started = time.perf_counter()
    _broadcast_recipients = 0
    if getattr(room, 'ai_match', False):
        with _lock:
            owner_sid = getattr(room, 'ai_owner_sid', None)
            owner_meta = ai_test_sessions.get(owner_sid)
            if _phelren_native_completion_unfinalized(owner_meta):
                owner_meta['_phelren_refresh_after_completion'] = True
                return False
        if not action_lock_held and _phelren_room_action_busy(room):
            broadcast_game_state(room)
            return False
        if owner_sid and room_player_session_is_current(room, owner_sid):
            send_solo_state(
                owner_sid,
                getattr(room, 'ai_human_player_id', None),
                broadcast_spectators=False,
            )
            _broadcast_recipients += 1
        if getattr(room.engine, 'game_over', False):
            if owner_sid in ai_test_sessions:
                _maybe_finish_ai_test_session(owner_sid, room.engine, 'game_over')
            _schedule_game_over_cleanup(room)
        broadcast_spectate_state(
            room,
            action_lock_held=action_lock_held,
        )
        _broadcast_recipients += room_spectator_count(room)
        record_socket_broadcast(
            room,
            (time.perf_counter() - _broadcast_started) * 1000,
            _broadcast_recipients,
        )
        return
    _sync_disconnected_revived_players(room)
    _sync_room_action_timer_after_state_change(room)
    if room.engine.game_over and not getattr(room, '_history_recorded', False):
        admin_match_record(room)
        room._history_recorded = True
        admin_event('game', f'room {room.room_id} finished')
    elif not room.engine.game_over:
        check_live_achievements(room)
    recipients = [
        (pidx, sid)
        for pidx, sid in enumerate(room.player_sids)
        if room_player_session_is_current(room, sid)
    ]
    if recipients:
        # 这些字段在同一轮广播里对所有座位完全相同。此前 1v1 构建两遍、
        # 2v2 构建四遍；观战者列表还会重复排序并复制公开资料。
        shared_match_key = room_match_key(room)
        shared_spectator_count = room_spectator_count(room)
        shared_spectator_players = room_spectator_players(room)
        shared_instance = instance_payload()
        shared_timer = _room_timer_payload(room)
        shared_mod = room_mod_payload(room)
        shared_skin_payload = build_player_skin_payload(room)
        log_slice = _slice_state_log_for_recipient
        if (
            _CASUAL_1V1_LOG_SLICE is not None
            and room.mode == '1v1'
            and getattr(room, 'match_mode', None) == 'casual_1v1'
            and not getattr(room, 'beta_mode', False)
            and room.engine.phase == 'action'
            and not room.engine.game_over
        ):
            log_slice = _CASUAL_1V1_LOG_SLICE
        # 昵称和特殊资料也按座位复用，避免同一玩家的资料在一轮广播里
        # 因“自己／队友／对手／管理员标记”被重复展开十余次。
        shared_player_names = {}
        shared_player_specials = {}
        shared_player_admins = {}
        for player_sid in room.player_sids:
            profile = room_player_profile(room, player_sid)
            special = special_public_fields(profile)
            shared_player_names[player_sid] = profile.get('nickname') or '?'
            shared_player_specials[player_sid] = special
            shared_player_admins[player_sid] = bool(special.get('is_admin_player'))
    for pidx, sid in recipients:
        state = room.engine.get_public_state(pidx)
        state['your_id'] = pidx
        state['mode'] = room.mode
        state['room_id'] = room.room_id
        state['match_key'] = shared_match_key
        log_slice(state, room.engine, f'p:{sid}')
        state['spectator_count'] = shared_spectator_count
        state['spectator_players'] = shared_spectator_players
        state['room_chat_history'] = room_chat_history_for_sid(room, sid)
        state.update(shared_instance)
        state.update(shared_timer)
        state.update(shared_mod)
        if room.engine.phase == 'game_over' or room.engine.game_over:
            state['match_summary'] = getattr(room, '_match_summary', None)
        if room.engine.phase == 'game_over':
            state.update(room_rematch_payload(room, sid))
        _mark_player_defeated_state(room, pidx, state)
        if room.mode == '2v2':
            engine = room.engine
            teammate_id = engine.get_teammate(pidx)
            enemy_ids = engine.get_all_enemies(pidx)
            state['your_name'] = shared_player_names[sid]
            state['your_is_admin_player'] = shared_player_admins[sid]
            state['your_special'] = shared_player_specials[sid]
            if teammate_id >= 0 and teammate_id < len(room.player_sids):
                tm_sid = room.player_sids[teammate_id]
                state['teammate_name'] = shared_player_names[tm_sid]
                state['teammate_is_admin_player'] = shared_player_admins[tm_sid]
                state['teammate_special'] = shared_player_specials[tm_sid]
            state['opponent_names'] = []
            state['opponent_admin_flags'] = []
            state['opponent_specials'] = []
            for eid in enemy_ids:
                if eid < len(room.player_sids):
                    e_sid = room.player_sids[eid]
                    state['opponent_names'].append(shared_player_names[e_sid])
                    state['opponent_admin_flags'].append(shared_player_admins[e_sid])
                    state['opponent_specials'].append(shared_player_specials[e_sid])
        else:
            opp_pidx = 1 - pidx
            opp_sid = room.player_sids[opp_pidx]
            state['enemy_ids'] = [opp_pidx]
            state['opponent_name'] = shared_player_names[opp_sid]
            state['opponent_is_admin_player'] = shared_player_admins[opp_sid]
            state['opponent_special'] = shared_player_specials[opp_sid]
            state['opponent_names'] = [state['opponent_name']]
            state['opponent_admin_flags'] = [state['opponent_is_admin_player']]
            state['opponent_specials'] = [state['opponent_special']]
            state['your_name'] = shared_player_names[sid]
            state['your_is_admin_player'] = shared_player_admins[sid]
            state['your_special'] = shared_player_specials[sid]
        inject_player_skins(state, room, pidx, shared_payload=shared_skin_payload)
        socketio.emit('state_update', state, room=sid)
        _broadcast_recipients += 1
    emit_pending_choice_request(room)
    broadcast_spectate_state(room)
    _broadcast_recipients += len(getattr(room, 'spectators', []) or [])
    record_socket_broadcast(room, (time.perf_counter() - _broadcast_started) * 1000, _broadcast_recipients)
    if room.engine.game_over:
        _schedule_game_over_cleanup(room)


def _room_state_broadcast_worker(room):
    try:
        while True:
            if ROOM_STATE_BROADCAST_DELAY_SECONDS > 0:
                try:
                    socketio.sleep(ROOM_STATE_BROADCAST_DELAY_SECONDS)
                except Exception:
                    time.sleep(ROOM_STATE_BROADCAST_DELAY_SECONDS)
            try:
                with _lock:
                    if rooms.get(getattr(room, 'room_id', None)) is not room:
                        return
                    guarded_phelren = _phelren_room_native_completion_pending(room)
                if guarded_phelren:
                    with room.state_broadcast_lock:
                        room.state_broadcast_dirty = True
                    if ROOM_STATE_BROADCAST_DELAY_SECONDS <= 0:
                        try:
                            socketio.sleep(0.05)
                        except Exception:
                            time.sleep(0.05)
                    continue
                action_lock = getattr(room, 'action_lock', None)
                acquired_action_lock = False
                if action_lock is not None:
                    acquired_action_lock = action_lock.acquire(blocking=False)
                    if not acquired_action_lock:
                        with room.state_broadcast_lock:
                            room.state_broadcast_dirty = True
                        continue
                try:
                    _broadcast_game_state_now(
                        room,
                        action_lock_held=acquired_action_lock,
                    )
                finally:
                    if acquired_action_lock:
                        action_lock.release()
                if (
                    not getattr(room, 'ai_match', False)
                    and not getattr(room, '_live_achievement_checking', False)
                ):
                    room._live_achievement_checking = True
                    try:
                        check_live_achievements(room)
                    finally:
                        room._live_achievement_checking = False
            except Exception as exc:
                admin_event('error', f'room state broadcast failed room={getattr(room, "room_id", "?")}: {exc}', room_id=getattr(room, 'room_id', None))
            with room.state_broadcast_lock:
                if room.state_broadcast_dirty:
                    room.state_broadcast_dirty = False
                    continue
                room.state_broadcast_pending = False
                break
    except Exception as exc:
        admin_event('error', f'room state broadcast worker crashed room={getattr(room, "room_id", "?")}: {exc}', room_id=getattr(room, 'room_id', None))
        try:
            with room.state_broadcast_lock:
                room.state_broadcast_pending = False
        except Exception:
            pass


def broadcast_game_state(room):
    if room is None:
        return
    lock = getattr(room, 'state_broadcast_lock', None)
    if lock is None:
        room.state_broadcast_lock = threading.Lock()
        room.state_broadcast_pending = False
        room.state_broadcast_dirty = False
        lock = room.state_broadcast_lock
    with lock:
        if getattr(room, 'state_broadcast_pending', False):
            room.state_broadcast_dirty = True
            return
        room.state_broadcast_pending = True
        room.state_broadcast_dirty = False
    try:
        socketio.start_background_task(_room_state_broadcast_worker, room)
    except Exception:
        threading.Thread(target=_room_state_broadcast_worker, args=(room,), name=f'room-state-broadcast-{getattr(room, "room_id", "?")}', daemon=True).start()


def _schedule_game_over_cleanup(room):
    def _cleanup():
        pending_emits = []
        retry_guarded = False
        try:
            with _lock:
                rid = room.room_id
                if (
                    rooms.get(rid) is not room
                    or getattr(room, '_game_over_cleanup_timer', None) is not timer
                ):
                    return
                if not _room_is_terminal(room):
                    room._game_over_cleanup_timer = None
                    return
                if (
                    getattr(room, 'ai_match', False)
                    and _phelren_room_native_completion_pending(room)
                ):
                    retry_guarded = True
                elif getattr(room, 'ai_match', False):
                    owner_sid = getattr(room, 'ai_owner_sid', None)
                    if owner_sid and room_player_session_is_current(room, owner_sid):
                        players[owner_sid]['room_id'] = None
                        players[owner_sid]['status'] = 'lobby'
                        pending_emits.append(('game_phase', {
                            'phase': 'lobby',
                            **room_event_context(room),
                        }, owner_sid))
                    if owner_sid:
                        _drop_solo_session_locked(owner_sid)
                    if rooms.get(rid) is room:
                        rooms.pop(rid, None)
                else:
                    for psid in room.player_sids:
                        if room_player_session_is_current(room, psid):
                            players[psid]['room_id'] = None
                            players[psid]['status'] = 'lobby'
                            pending_emits.append(('game_phase', {
                                'phase': 'lobby',
                                **room_event_context(room),
                            }, psid))
                    for spid in list(room.spectators):
                        if room_spectator_session_is_current(room, spid):
                            players[spid]['spectating_room'] = None
                            players[spid]['spectate_perspective'] = 0
                            players[spid]['status'] = 'lobby'
                            pending_emits.append(('spectate_leave', room_event_context(room), spid))
                    rooms.pop(rid, None)
                if not retry_guarded:
                    admin_event('game', f'room {rid} auto-cleaned after game_over timeout')
            if retry_guarded:
                retry_timer = threading.Timer(0.25, _cleanup)
                retry_timer.daemon = True
                retry_timer.start()
                return
        except Exception as exc:
            admin_event('error', f'game_over_cleanup error: {exc}')
            with _lock:
                if getattr(room, '_game_over_cleanup_timer', None) is timer:
                    room._game_over_cleanup_timer = None
            return
        for emit_item in pending_emits:
            try:
                socketio.emit(emit_item[0], emit_item[1], room=emit_item[2])
            except Exception as exc:
                admin_event('error', f'game_over_cleanup emit error: {exc}')
        broadcast_lobby()
    timer = threading.Timer(float(GAME_OVER_CLEANUP_SECONDS), _cleanup)
    timer.daemon = True
    # The watchdog, reconnect timeout, and state broadcaster may all discover
    # the same terminal room.  Claim the timer under the registry lock before
    # starting it so a zero-delay timer and concurrent callers remain
    # idempotent.
    with _lock:
        rid = getattr(room, 'room_id', None)
        if rooms.get(rid) is not room:
            return False
        if getattr(room, '_game_over_cleanup_timer', None) is not None:
            return False
        room._game_over_cleanup_timer = timer
    try:
        timer.start()
    except Exception:
        with _lock:
            if getattr(room, '_game_over_cleanup_timer', None) is timer:
                room._game_over_cleanup_timer = None
        raise
    return True


def _cancel_game_over_cleanup_timer(room):
    timer = getattr(room, '_game_over_cleanup_timer', None)
    if timer is not None:
        timer.cancel()
        room._game_over_cleanup_timer = None


# Resolve host callbacks when sending, preserving the same live slot and test seams.
_SEAT_REFILL_PORTS = SeatRefillPorts(
    room_player_session_is_current=lambda room, sid: room_player_session_is_current(room, sid),
    emit_room_game_phase=lambda room, sid, phase: emit_room_game_phase(room, sid, phase),
    send_mod_draw_state=lambda room, targets: send_mod_draw_state(room, targets),
    send_pregame_state=lambda room, pidx, *, allow_sub_choice: send_pregame_state(
        room, pidx, allow_sub_choice=allow_sub_choice,
    ),
    sync_disconnected_revived_players=lambda room: _sync_disconnected_revived_players(room),
    sync_room_action_timer_after_state_change=lambda room: _sync_room_action_timer_after_state_change(room),
    room_match_key=lambda room: room_match_key(room),
    room_spectator_count=lambda room: room_spectator_count(room),
    room_spectator_players=lambda room: room_spectator_players(room),
    room_chat_history_for_sid=lambda room, sid: room_chat_history_for_sid(room, sid),
    room_timer_payload=lambda room: _room_timer_payload(room),
    room_mod_payload=lambda room: room_mod_payload(room),
    slice_state_log_for_recipient=lambda state, engine, recipient_key, *, force_full: _slice_state_log_for_recipient(
        state, engine, recipient_key, force_full=force_full,
    ),
    room_disconnect_state_payload=lambda room, sid: _room_disconnect_state_payload(room, sid),
    room_rematch_payload=lambda room, sid: room_rematch_payload(room, sid),
    mark_player_defeated_state=lambda room, pidx, state: _mark_player_defeated_state(room, pidx, state),
    room_player_nickname=lambda room, sid: room_player_nickname(room, sid),
    player_is_admin=lambda sid, room: player_is_admin(sid, room),
    player_special_fields=lambda sid, room: player_special_fields(sid, room),
    inject_player_skins=lambda state, room, pidx: inject_player_skins(state, room, pidx),
    emit_state_update=lambda state, sid: socketio.emit('state_update', state, room=sid),
    emit_pending_response_requests=lambda room, *, only_player_index: emit_pending_response_requests(
        room, only_player_index=only_player_index,
    ),
    emit_pending_choice_request=lambda room: emit_pending_choice_request(room),
    emit_room_v2_ui_request=lambda room: emit_room_v2_ui_request(room),
)


def send_game_state_to(room, pidx, recover_pending=True, force_full_log=False):
    return _send_game_state_to_with_ports(
        room, pidx, recover_pending=recover_pending, force_full_log=force_full_log, ports=_SEAT_REFILL_PORTS,
    )


def emit_rematch_state(room):
    for psid in room.player_sids:
        if not room_player_session_is_current(room, psid):
            continue
        payload = room_rematch_payload(room, psid)
        payload.update({
            'votes': payload['rematch_votes'],
            'total': payload['rematch_total'],
            'has_voted': payload['rematch_has_voted'],
            'mode': room.mode,
            **room_event_context(room),
        })
        socketio.emit('rematch_state', payload, room=psid)


def start_event_select(room):
    room.pregame_deadlines = {}
    for pi in range(len(room.player_sids)):
        send_event_state(room, pi)


def send_event_sub_choice_state(room, pidx):
    """Send sub-choice state for opening events after draft."""
    sid = room.player_sids[pidx]
    if not room_player_session_is_current(room, sid):
        return
    engine = room.engine
    event_id = engine.opening_event_picks[pidx]
    needs_sub = engine.needs_sub_choice(pidx)
    # Find the slot index of the selected event to get its magic_options
    selected_slot = None
    magic_options_for_event = []
    if event_id is not None:
        for j, ev in enumerate(engine.opening_event_options[pidx]):
            if ev and str(ev.get('id')) == str(event_id):
                selected_slot = j
                break
        if selected_slot is not None:
            magic_options_for_event = engine.opening_event_magic_options[pidx][selected_slot]
    payload = {
        'event_id': event_id,
        'needs_sub_choice': needs_sub,
        'draft_picks': engine.draft_picks[pidx],
        'fated_draw_pool': [CardInstance(def_id=def_id).to_dict() for def_id in engine.fated_draw_pool_defs()] if str(event_id) == '5' else [],
        'magic_options': magic_options_for_event,
        'mode': room.mode,
        'player_names': engine.player_names,
        'room_id': room.room_id,
        'match_key': room_match_key(room),
        'your_id': pidx,
        'selected_opening_events': _selected_opening_event_names(engine),
        'room_chat_history': room_chat_history_for_sid(room, sid),
        **_pregame_timer_payload(room, pidx, 'sub_choice'),
    }
    payload.update(_watched_pregame_timer_payload(room, pidx))
    payload.update(instance_payload())
    payload.update(room_mod_payload(room))
    payload.update(_room_disconnect_state_payload(room, sid))
    socketio.emit('event_sub_choice', payload, room=sid)


def send_pregame_state(room, pidx, allow_sub_choice=False):
    """Send the correct pre-game UI for one player.

    Opening setup now allows players in the same room to be in different
    states: one can still be choosing setup while another is already drafting.
    Do not broadcast draft_state blindly, or the setup UI disappears.
    """
    sid = room.player_sids[pidx]
    if not room_player_session_is_current(room, sid):
        return
    engine = room.engine
    if getattr(engine, 'phase', None) not in ('event_select', 'event_reveal', 'draft'):
        return
    status = engine.get_player_status(pidx)
    if status == 'event_select':
        emit_room_game_phase(room, sid, 'event_select')
        send_event_state(room, pidx)
        return
    if status == 'event_reveal':
        if not all(pick is not None for pick in getattr(engine, 'opening_event_picks', [])):
            emit_room_game_phase(room, sid, 'event_select')
            send_event_state(room, pidx)
            return
        emit_room_game_phase(room, sid, 'event_reveal')
        send_event_reveal_state(room, pidx)
        return
    if status == 'sub_choice':
        emit_room_game_phase(room, sid, 'draft')
        send_event_sub_choice_state(room, pidx)
        return
    emit_room_game_phase(room, sid, 'draft')
    send_draft_state(room, pidx)


@socketio.on('request_pregame_state')
@measure_socket_action('request_pregame_state')
def on_request_pregame_state(data=None):
    sid = request.sid
    data = socket_guard('request_pregame_state', data, require_player=True, allow_empty=True)
    if data is None:
        return
    if send_ai_test_pregame_state(sid):
        return
    recover_live_state = False
    with _lock:
        player = players.get(sid)
        if not player:
            return
        room_id = player.get('room_id')
        room = rooms.get(room_id)
        if room is None:
            return
        pidx = room.player_index(sid)
        if pidx < 0:
            return
        engine = getattr(room, 'engine', None)
        if engine is None:
            return
        engine_phase = getattr(engine, 'phase', None)
        if engine_phase not in ('event_select', 'event_reveal', 'draft'):
            recover_live_state = engine_phase in ('playing', 'action', 'draw', 'response', 'choice', 'game_over')
            if not recover_live_state:
                return
    if recover_live_state:
        send_game_state_to(room, pidx)
    else:
        schedule_pregame_state(room, pidx, allow_sub_choice=True)


@socketio.on('request_game_state')
@measure_socket_action('request_game_state')
def on_request_game_state(data=None):
    sid = request.sid
    with _lock:
        has_training_session = _is_ordinary_solo_training(sid)
    data = socket_guard(
        'request_game_state', data, require_player=not has_training_session, allow_empty=True,
    )
    if data is None:
        return
    if sid in ai_test_sessions and sid in solo_sessions:
        send_solo_state_with_pending(sid, force_full_log=True)
        return
    if has_training_session:
        action_lock = _try_acquire_solo_action(sid, 'request_game_state')
        if action_lock is None:
            return
        try:
            with _lock:
                engine = solo_sessions.get(sid)
            if engine is None:
                return
            response_payload = None
            if getattr(engine, 'pending_response', None):
                ok, response_payload = _solo_safe_cpu_call(
                    sid, 'request_game_state', lambda: _build_solo_pending_response_payload(engine),
                )
                if not ok:
                    return
            send_solo_state_with_pending(sid, response_payload=response_payload, force_full_log=True)
        finally:
            action_lock.release()
        return
    room = None
    pidx = -1
    spectating = False
    with _lock:
        player = players.get(sid)
        if not player:
            return
        room_id = player.get('room_id')
        if room_id is not None:
            room = rooms.get(room_id)
            if room is not None:
                pidx = room.player_index(sid)
        if room is None:
            spectate_room_id = player.get('spectating_room')
            room = rooms.get(spectate_room_id)
            spectating = room is not None and sid in (getattr(room, 'spectators', []) or [])
    if room is None:
        return
    if spectating:
        send_spectate_state_to(room, sid, force_full_log=True)
    elif pidx >= 0:
        send_game_state_to(room, pidx, force_full_log=True)


def emit_initial_pending_interaction(room):
    """Deliver interactions created while the opening turn is settling."""
    engine = getattr(room, 'engine', None)
    if engine is None or getattr(engine, 'game_over', False):
        return
    if getattr(engine, 'pending_response', None):
        emit_or_resolve_pending_response(room, reason='game_start')
    elif getattr(engine, 'pending_v2_ui', None):
        emit_room_v2_ui_request(room)
    # _broadcast_game_state_now already emits an ordinary pending choice.


def start_game(room):
    try:
        if (
            room_match_mode(room) == 'casual_1v1'
            and (getattr(room, 'fancy_mode', False) or getattr(room, 'ordered_mode', False))
        ):
            _fancy_start_game(room)
            return
        if getattr(room.engine, 'phase', None) not in ('event_select', 'event_reveal', 'draft'):
            return
        validator = getattr(room.engine, 'validate_pregame_ready', None)
        if callable(validator):
            valid, reason, details = validator()
            if not valid:
                admin_event(
                    'warning',
                    f'blocked invalid pregame start room={room.room_id} reason={reason} details={details}',
                    room_id=room.room_id,
                )
                for pidx in range(len(getattr(room, 'player_sids', []) or [])):
                    schedule_pregame_state(room, pidx, allow_sub_choice=True)
                return
        for sid in getattr(room, 'player_sids', []) or []:
            if sid in players:
                players[sid]['status'] = 'in_game'
                players[sid]['room_id'] = room.room_id
        if hasattr(room.engine, 'log'):
            room.engine.log = []
        if hasattr(room.engine, '_log_compaction_floor'):
            room.engine._log_compaction_floor = 0
        if room.engine.start_game() is False:
            admin_event('warning', f'ignored duplicate game start room={room.room_id}', room_id=room.room_id)
            return
        if getattr(room.engine, 'phase', None) == 'mulligan':
            # 新开局调度阶段：客户端 30s 倒计时自动提交，这里兜底 60s 强制完成。
            room._mulligan_deadline = time.time() + 60.0
        _apply_pregame_disconnect_timeout_deaths(room)
        room.started_at = time.time()
        admin_event('game', f'room {room.room_id} started mode={room.mode}')
        record_room_replay_keyframe(room, 'game_start')
        for sid in room.player_sids:
            if sid in players:
                emit_room_game_phase(room, sid, 'playing')
        _broadcast_game_state_now(room)
        emit_initial_pending_interaction(room)
        broadcast_lobby()
    finally:
        room._start_game_scheduled = False


def start_random_deck_room(room):
    deck_def_ids = create_random_weighted_deck_def_ids(DECK_SIZE, getattr(room.engine, 'allowed_card_ids', None))
    if len(deck_def_ids) < DECK_SIZE:
        raise ValueError('当前模组没有足够可用卡牌生成随机卡组')
    if hasattr(room.engine, 'log'):
        room.engine.log = []
    if hasattr(room.engine, '_log_compaction_floor'):
        room.engine._log_compaction_floor = 0
    room.engine.opening_event_picks = [None, None]
    room.engine.opening_event_sub_choices = [None, None]
    room.engine.draft_picks = [list(deck_def_ids), list(deck_def_ids)]
    room.engine.player_ready = [True, True]
    room.engine.player_draft_started = [True, True]
    if room.engine.start_game(skip_pregame_validation=True, mulligan=False) is False:
        raise RuntimeError('随机卡组引擎启动失败')
    room.started_at = time.time()
    admin_event('game', f'room {room.room_id} started mode={room.mode} random_deck={deck_def_ids}')
    record_room_replay_keyframe(room, 'game_start')
    for sid in room.player_sids:
        if sid in players:
            players[sid]['status'] = 'in_game'
            players[sid]['room_id'] = room.room_id
            emit_room_game_phase(room, sid, 'playing')
    _broadcast_game_state_now(room)
    emit_initial_pending_interaction(room)
    broadcast_lobby()
    # 反馈 #341：天梯对局开始时向每位玩家发送段位预估（三列前后徽章+消耗卡）
    if getattr(room, 'match_mode', '') in RANKED_MATCH_MODES:
        try:
            all_sids = list(room.player_sids)
            user_ids = []
            for s in all_sids:
                p = players.get(s) or {}
                user_ids.append(p.get('user_id') if p.get('is_registered_user') else None)
            if all(uid is not None for uid in user_ids):
                for pidx, s in enumerate(all_sids):
                    if s not in players:
                        continue
                    p = players[s]
                    try:
                        preview = gr_preview_payload_for_sids(room.mode, all_sids, s)
                        if preview.get('text'):
                            socketio.emit('invite_gr_preview', {
                                'text': preview.get('text'),
                                'gr_preview': preview,
                            }, room=s)
                    except Exception:
                        pass
        except Exception:
            pass


def _build_solo_card(entry):
    if isinstance(entry, dict):
        card = CardInstance(def_id=entry.get('def_id'))
        card.instance_flags = set(entry.get('instance_flags', []))
        card.disabled_flags = set(entry.get('disabled_flags', []))
        return card
    return CardInstance(def_id=entry)


def _reset_player_for_solo(ps, deck_entries, is_first):
    ps.health = INITIAL_HEALTH if is_first else SECOND_PLAYER_HEALTH
    ps.max_health = ps.health
    ps.base_max_health = ps.health
    ps.elixir = FIRST_PLAYER_ELIXIR if is_first else INITIAL_ELIXIR
    ps.max_elixir = 10
    ps.magic = INITIAL_MAGIC
    ps.max_magic = 10
    ps.armor = 0
    ps.poison = 0
    ps.fire = 0
    ps.vulnerable = 0
    ps.toxic = 0
    ps.triangle_stacks = 0
    ps.dodge = 0
    ps.nazar_active = False
    ps.nazar_big_hits = 0
    ps.equipment_protection = 0
    ps.magic_battery_m_this_turn = 0
    ps.coffee_first_use = True
    ps.invincible = False
    ps.skip_turn = False
    ps.damage_multiplier = 1.0
    ps.bandage_active = False
    ps.bandage_death_pending = False
    ps.attack_blocked = 0
    ps.untargetable = False
    ps.sponge_active = False
    ps.shovel_active = False
    ps.attack_only = 0
    ps.enemy_draw_reduction = 0
    ps.enemy_e_reduction = 0
    ps.hand = []
    ps.deck = []
    for entry in deck_entries:
        def_id = entry.get('def_id') if isinstance(entry, dict) else entry
        if def_id in CARD_DEFS:
            ps.deck.append(_build_solo_card(entry))
    ps.discard = []
    ps.exile = []
    ps.equipment = []
    ps.cards_played_this_turn = {}
    ps.custom_vars = {
        '\u5496\u5561\u9996\u6b21\u4f7f\u7528': 1,
        '\u4e09\u89d2\u5f62\u5c42\u6570': 0,
        '\u9b54\u6cd5\u7535\u6c60\u672c\u56de\u5408\u56de\u9b54': 0,
    }
    ps.negate_next_skill = False
    ps.is_first_player = is_first


def _new_solo_engine(loadout=None, player_names=None):
    engine = GameEngine()
    engine.available_builtin_setup_card_ids = apply_runtime_content_filter(BUILTIN_SETUP_CARD_IDS, 'solo')
    if loadout is not None:
        apply_v2_loadout_to_engine(engine, loadout, 'solo')
        engine.allowed_card_ids = set(loadout.get('allowed_card_ids') or []) or None
    engine.player_names = list(player_names) if player_names else ['Player A', 'Player B']
    return engine


def create_solo_engine(deck0, deck1, event0=None, event1=None, sub0=None, sub1=None, player_names=None, start_label='单人训练场开始', loadout=None):
    engine = _new_solo_engine(loadout=loadout, player_names=player_names)
    engine.phase = 'playing'
    force_first = [idx for idx, event_id in enumerate((event0, event1)) if str(event_id) == '7']
    engine.first_player = force_first[0] if len(force_first) == 1 else 0
    engine.current_player = engine.first_player
    engine.round_num = 1
    engine.opening_event_picks = [event0, event1]
    engine.opening_event_sub_choices = [sub0, sub1]
    engine.log = []
    engine.pending_response = None
    engine.pending_choice = None
    _reset_player_for_solo(engine.players[0], deck0, engine.first_player == 0)
    _reset_player_for_solo(engine.players[1], deck1, engine.first_player == 1)
    if engine.allowed_card_ids is not None:
        for ps in engine.players:
            ps.deck = [card for card in ps.deck if card.def_id in engine.allowed_card_ids]
    for i in range(2):
        if engine.opening_event_picks[i] is not None:
            engine._apply_opening_event(i)
    for i in range(2):
        if i == engine.first_player:
            hand_size = FIRST_PLAYER_HAND_SIZE
            if str(engine.opening_event_picks[i]) == '7' and len(force_first) == 1:
                hand_size = 4
                engine.players[i].elixir += 3
            if str(engine.opening_event_picks[i]) == '5':
                hand_size = max(0, hand_size - 1)
            engine.players[i].draw_cards(hand_size)
        else:
            hand_size = INITIAL_HAND_SIZE
            if str(engine.opening_event_picks[i]) == '5':
                hand_size = max(0, hand_size - 1)
            engine.players[i].draw_cards(hand_size)
    engine.log_msg(f"{start_label}！{engine.pn(engine.first_player)}先手。")
    engine.log_msg(f"=== 第{engine.round_num}回合 ===")
    engine.phase = 'action'
    engine._start_player_turn(engine.first_player)
    init_solo_history(engine)
    return engine


def _cached_official_solo_loadout(disabled_mods):
    cache_key = (
        tuple(sorted(set(disabled_mods or []))),
        current_mods_signature(),
        _public_data_disable_key(active_content_disables('any')),
    )
    with _SOLO_LOADOUT_CACHE_LOCK:
        cached = _SOLO_LOADOUT_CACHE.get(cache_key)
        if cached is not None:
            _SOLO_LOADOUT_CACHE.move_to_end(cache_key)
            return cached
    loadout = build_mod_loadout(disabled_mods, runtime_mode='solo')
    with _SOLO_LOADOUT_CACHE_LOCK:
        _SOLO_LOADOUT_CACHE[cache_key] = loadout
        _SOLO_LOADOUT_CACHE.move_to_end(cache_key)
        while len(_SOLO_LOADOUT_CACHE) > _SOLO_LOADOUT_CACHE_LIMIT:
            _SOLO_LOADOUT_CACHE.popitem(last=False)
    return loadout


def init_solo_history(engine):
    if engine is None:
        return
    engine._solo_undo_stack = deque(maxlen=SOLO_HISTORY_LIMIT)
    engine._solo_redo_stack = deque(maxlen=SOLO_HISTORY_LIMIT)


def _solo_history_enabled(sid):
    return sid not in tutorial_sessions and sid not in ai_test_sessions


def _is_ordinary_solo_training(sid):
    return sid in solo_sessions and _solo_history_enabled(sid)


_SOLO_SNAPSHOT_MAGIC = b'GTNS1\0'
_SOLO_SNAPSHOT_SHARED_ATTRS = GameEngine.DEEPCOPY_SHARED_ATTRS
_SOLO_SNAPSHOT_DETACHED_ATTRS = (
    '_solo_undo_stack',
    '_solo_redo_stack',
    *_SOLO_SNAPSHOT_SHARED_ATTRS,
)


def _solo_action_lock_for_sid(sid, *, create=True):
    with _lock:
        lock = _SOLO_ACTION_LOCKS.get(sid)
        if lock is None and create:
            lock = threading.Lock()
            _SOLO_ACTION_LOCKS[sid] = lock
        return lock


def _phelren_native_completion_pending(meta):
    return bool(
        isinstance(meta, dict)
        and isinstance(meta.get('_phelren_native_completion'), dict)
    )


def _phelren_native_completion_unfinalized(meta):
    completion = (
        meta.get('_phelren_native_completion')
        if isinstance(meta, dict)
        else None
    )
    return bool(
        isinstance(completion, dict)
        and not completion.get('replay_finalized')
    )


def _phelren_room_native_completion_pending(room):
    if room is None or not getattr(room, 'ai_match', False):
        return False
    owner_sid = getattr(room, 'ai_owner_sid', None)
    return _phelren_native_completion_pending(ai_test_sessions.get(owner_sid))


def _phelren_room_action_busy(room):
    if room is None or not getattr(room, 'ai_match', False):
        return False
    action_lock = getattr(room, 'action_lock', None)
    if action_lock is None:
        return False
    acquired = action_lock.acquire(blocking=False)
    if not acquired:
        return True
    action_lock.release()
    return False


def _phelren_room_mutation_pending(room):
    return bool(
        _phelren_room_native_completion_pending(room)
        or _phelren_room_action_busy(room)
    )


def _try_acquire_solo_action(sid, event_name):
    lock = _solo_action_lock_for_sid(sid)
    if lock.acquire(blocking=False):
        with _lock:
            ai_meta = ai_test_sessions.get(sid)
            native_pending = _phelren_native_completion_pending(ai_meta)
        if not native_pending:
            return lock
        lock.release()
    else:
        with _lock:
            ai_meta = ai_test_sessions.get(sid)
    if ai_meta is not None:
        message = (
            'Phelren 正在思考，请稍后'
            if ai_meta.get('thinking')
            else 'Phelren 正在处理上一项操作，请稍后重试'
        )
    else:
        message = '训练场正在处理上一项操作，请稍后重试'
    soft_reject(
        sid,
        event_name,
        'ACTION_BUSY',
        message=message,
    )
    return None


def _begin_solo_engine_action(sid, event_name):
    lock = _try_acquire_solo_action(sid, event_name)
    if lock is None:
        return None, None
    with _lock:
        engine = solo_sessions.get(sid)
    if engine is None:
        lock.release()
        socketio.emit('server_error', {'message': '训练场尚未开始'}, room=sid)
        return None, None
    if _is_ordinary_solo_training(sid) and event_name in ('solo_play_card', 'solo_use_trigger', 'solo_end_turn'):
        rejection = combat_action_precheck(engine, engine.current_player, event_name=event_name.removeprefix('solo_'))
        if rejection:
            lock.release()
            soft_reject(sid, event_name, rejection)
            return None, None
    human_player = _ai_test_human_player(sid)
    if human_player is not None and _solo_decision_player(engine, human_player) != human_player:
        lock.release()
        socketio.emit('action_rejected', {
            'code': 'AI_THINKING',
            'message': '正在等待 AI 完成操作',
        }, room=sid)
        return None, None
    return lock, engine


def _drop_solo_session_locked(sid):
    solo_sessions.pop(sid, None)
    tutorial_sessions.discard(sid)
    ai_test_starting.discard(sid)
    ai_meta = ai_test_sessions.pop(sid, None)
    _SOLO_ACTION_LOCKS.pop(sid, None)
    ai_room = ai_meta.get('replay_room') if isinstance(ai_meta, dict) else None
    if isinstance(ai_room, GameRoom):
        room_id = getattr(ai_room, 'room_id', None)
        if rooms.get(room_id) is ai_room:
            rooms.pop(room_id, None)
        _cancel_game_over_cleanup_timer(ai_room)
        _cancel_room_reconnect_timers(ai_room)
        for spectator_sid in list(getattr(ai_room, 'spectators', []) or []):
            spectator = players.get(spectator_sid)
            if spectator and str(spectator.get('spectating_room')) == str(room_id):
                spectator['spectating_room'] = None
                spectator['spectate_perspective'] = 0
                spectator['status'] = 'lobby'
                socketio.emit('spectate_leave', {
                    **room_event_context(ai_room),
                    'reason': 'ai_match_closed',
                }, room=spectator_sid)
        ai_room.spectators = []
        owner = players.get(sid)
        if owner and str(owner.get('room_id')) == str(room_id):
            owner['room_id'] = None
    if ai_meta and not ai_meta.get('diagnostic_finished'):
        _start_socket_background_task(
            _finish_ai_test_diagnostics,
            ai_meta,
            {'reason': 'session_dropped'},
        )


def _force_abandon_ai_test_session(sid, *, reason='abandoned', notify_message=None):
    """立即终结 AI 对局会话（投降中断 / 原生运算硬超时自愈）。

    不强行杀正在跑的原生线程：完成项标记 ABANDONED 并解除会话守卫，
    迟到的结果经身份校验后丢弃；引擎随会话作废，玩家不会再触达，
    不存在并发写风险。必须在 hub 绿色线程上调用。"""
    with _lock:
        meta = ai_test_sessions.get(sid)
        if not isinstance(meta, dict):
            return False
        completion = meta.get('_phelren_native_completion')
        if isinstance(completion, dict):
            if not completion['done'].is_set():
                completion['status'] = _PHELREN_CALL_ABANDONED
                completion['value'] = None
                completion['done'].set()
            meta.pop('_phelren_native_completion', None)
        _drop_solo_session_locked(sid)
        if sid in players:
            players[sid]['status'] = 'lobby'
            players[sid]['room_id'] = None
    broadcast_lobby()
    try:
        socketio.emit('ai_match_force_closed', {
            'reason': str(reason or 'abandoned'),
            'message': str(notify_message or 'AI 对局已结束'),
        }, room=sid)
    except Exception:
        pass
    admin_event('game', f'AI session force-abandoned sid={sid} reason={reason}', sid=sid)
    return True


def _watch_phelren_completion_deadline(identity, completion):
    """原生运算硬超时看门狗：到期仍未完成即强制终结会话，让玩家脱困。"""
    deadline = float(completion.get('deadline') or 0.0)
    if deadline <= 0.0:
        return
    while not completion['done'].is_set():
        socketio.sleep(1.0)
        if completion['done'].is_set():
            return
        with _lock:
            current = _find_phelren_identity_locked(identity)
            if current is None:
                return
            sid, meta, _engine, _room = current
            if meta.get('_phelren_native_completion') is not completion:
                return
        if time.monotonic() >= deadline:
            _force_abandon_ai_test_session(
                sid,
                reason='completion_hard_timeout',
                notify_message='AI 运算超时，对局已自动结束，请重新开始',
            )
            return


def _arm_phelren_completion_watchdog(identity, completion):
    if completion is None or not completion.get('deadline'):
        return
    _start_socket_background_task(_watch_phelren_completion_deadline, identity, completion)


def _drop_orphaned_ai_room_locked(room):
    """Remove an AI room that has no connected player or spectator anymore."""
    if room is None or not getattr(room, 'ai_match', False):
        return False
    if any(psid in players for psid in getattr(room, 'player_sids', []) or []):
        return False
    if getattr(room, 'spectators', []):
        return False
    room_id = getattr(room, 'room_id', None)
    _cancel_game_over_cleanup_timer(room)
    _cancel_room_reconnect_timers(room)
    owner_sid = getattr(room, 'ai_owner_sid', None)
    if owner_sid in ai_test_sessions:
        _drop_solo_session_locked(owner_sid)
    elif rooms.get(room_id) is room:
        rooms.pop(room_id, None)
    admin_event('game', f'orphaned AI room {room_id} cleaned', room_id=room_id)
    return True


def _reap_orphaned_ai_rooms_locked(now=None):
    now = time.time() if now is None else float(now)
    reaped = 0
    for room in list(rooms.values()):
        if not getattr(room, 'ai_match', False):
            continue
        if any(psid in players for psid in getattr(room, 'player_sids', []) or []):
            continue
        if getattr(room, 'spectators', []):
            continue
        reconnect_waiting = False
        for dc_info in (getattr(room, 'disconnected_players', {}) or {}).values():
            try:
                disconnected_at = float(dc_info.get('disconnect_time') or now)
            except (TypeError, ValueError):
                disconnected_at = now
            timeout = _disconnect_info_timeout(dc_info)
            if timeout > 0 and now - disconnected_at < timeout:
                reconnect_waiting = True
                break
        if reconnect_waiting:
            continue
        if _drop_orphaned_ai_room_locked(room):
            reaped += 1
    if reaped:
        admin_event('game', f'AI orphan reaper cleaned {reaped} room(s)')
    return reaped


def _preserve_ai_test_session_for_reconnect_locked(sid):
    """Keep an active Phelren room alive while its human socket is replaced."""
    meta = ai_test_sessions.get(sid)
    engine = solo_sessions.get(sid)
    room = meta.get('replay_room') if isinstance(meta, dict) else None
    valid_room = (
        isinstance(room, GameRoom)
        and getattr(room, 'ai_match', False)
        and rooms.get(getattr(room, 'room_id', None)) is room
        and engine is not None
    )
    if not valid_room:
        return False
    if (
        (
            getattr(engine, 'game_over', False)
            or getattr(engine, 'phase', '') == 'game_over'
        )
        and not _phelren_room_mutation_pending(room)
    ):
        return False
    meta['owner_disconnected'] = True
    return True


def _rekey_ai_test_session_locked(old_sid, new_sid, room, player_index):
    """Move a live Phelren session to the socket accepted by normal reconnect."""
    if not getattr(room, 'ai_match', False):
        return False
    meta = ai_test_sessions.get(old_sid)
    engine = solo_sessions.get(old_sid)
    if not isinstance(meta, dict) or engine is None or meta.get('replay_room') is not room:
        return False

    action_lock = _SOLO_ACTION_LOCKS.pop(old_sid, None) or getattr(room, 'action_lock', None)
    ai_test_sessions.pop(old_sid, None)
    solo_sessions.pop(old_sid, None)
    ai_test_sessions[new_sid] = meta
    solo_sessions[new_sid] = engine
    if action_lock is not None:
        _SOLO_ACTION_LOCKS[new_sid] = action_lock
        room.action_lock = action_lock

    meta['owner_disconnected'] = False
    # Background tasks are keyed by sid. The old tasks stop after the rekey;
    # these flags let the new sid start replacements immediately.
    meta['thinking'] = False
    meta['timer_running'] = False
    meta['pregame_ai_running'] = False
    if _phelren_native_completion_pending(meta):
        meta['_phelren_refresh_after_completion'] = True
    room.ai_owner_sid = new_sid
    room.player_sids[int(player_index)] = new_sid
    room.engine = engine
    return True


def _record_solo_action_sample(sid, event_name, elapsed_ms, ok, outcome='ok', scope='training'):
    sample = {
        'ts': time.time(),
        'sid': sid,
        'event': event_name,
        'elapsed_ms': round(float(elapsed_ms), 2),
        'ok': bool(ok),
        'outcome': str(outcome or ('ok' if ok else 'error')),
        'scope': str(scope or 'training'),
    }
    SOLO_ACTION_SAMPLES.append(sample)
    if elapsed_ms < SOLO_ACTION_SLOW_MS:
        return
    key = (sid, event_name)
    now = time.time()
    if now - float(_SOLO_SLOW_LOG_LAST.get(key, 0) or 0) < 10:
        return
    _SOLO_SLOW_LOG_LAST[key] = now
    try:
        admin_event(
            'perf',
            (
                f'solo_action event={event_name} elapsed_ms={elapsed_ms:.1f} '
                f'ok={bool(ok)} outcome={sample["outcome"]} scope={sample["scope"]}'
            ),
            sid=sid,
            event_name=event_name,
            elapsed_ms=round(float(elapsed_ms), 1),
            outcome=sample['outcome'],
        )
    except Exception as exc:
        print(
            f'solo action perf log failed event={event_name}: {type(exc).__name__}: {exc}',
            flush=True,
        )


def _change_solo_action_inflight(scope, delta):
    if str(scope) != 'training':
        return
    with _SOLO_ACTION_INFLIGHT_LOCK:
        current = int(_SOLO_ACTION_INFLIGHT.get('training', 0) or 0)
        _SOLO_ACTION_INFLIGHT['training'] = max(0, current + int(delta))


def _phelren_action_identity_locked(sid):
    meta = ai_test_sessions.get(sid)
    engine = solo_sessions.get(sid)
    if not isinstance(meta, dict) or engine is None:
        return None
    room = meta.get('replay_room')
    return {
        'sid': sid,
        'session_id': str(meta.get('session_id') or ''),
        'room_id': getattr(room, 'room_id', None),
        'engine_id': id(engine),
    }


def _find_phelren_identity_locked(identity):
    if not isinstance(identity, dict):
        return None
    expected_session_id = str(identity.get('session_id') or '')
    expected_engine_id = identity.get('engine_id')
    expected_room_id = identity.get('room_id')
    for current_sid, meta in list(ai_test_sessions.items()):
        if not isinstance(meta, dict):
            continue
        if str(meta.get('session_id') or '') != expected_session_id:
            continue
        engine = solo_sessions.get(current_sid)
        if engine is None or id(engine) != expected_engine_id:
            continue
        room = meta.get('replay_room')
        if expected_room_id is not None and getattr(room, 'room_id', None) != expected_room_id:
            continue
        return current_sid, meta, engine, room
    return None


def _phelren_identity_recoverable_locked(identity):
    current = _find_phelren_identity_locked(identity)
    if current is None:
        room = rooms.get(identity.get('room_id')) if isinstance(identity, dict) else None
        # A reused or otherwise still-active room id is never safe to detach.
        if room is not None and not _room_is_terminal(room):
            return False, None
        return True, None
    current_sid, meta, engine, room = current
    terminal = _room_is_terminal(room) if room is not None else bool(
        getattr(engine, 'game_over', False)
        or getattr(engine, 'phase', '') == 'game_over'
    )
    player = players.get(current_sid)
    disconnected = bool(
        meta.get('owner_disconnected')
        or player is None
        or player.get('status') == 'reconnecting'
    )
    return bool(terminal and disconnected), current


def _register_phelren_action_waiter(identity, event_name):
    global _PHELREN_ACTION_TOKEN
    with _PHELREN_ACTION_STATE_LOCK:
        _PHELREN_ACTION_TOKEN += 1
        token = _PHELREN_ACTION_TOKEN
        capacity = _PHELREN_ACTION_CAPACITY
        generation = _PHELREN_ACTION_GENERATION
        identity_key = (
            str(identity.get('session_id') or ''),
            identity.get('engine_id'),
        )
        retired = identity_key in _PHELREN_RETIRED_IDENTITIES
        _PHELREN_ACTION_INFLIGHT[token] = {
            'token': token,
            'sid': identity.get('sid'),
            'session_id': identity.get('session_id'),
            'room_id': identity.get('room_id'),
            'engine_id': identity.get('engine_id'),
            'event': str(event_name or ''),
            'generation': generation,
            'capacity': capacity,
            'state': 'waiting',
            'queued_at': time.monotonic(),
            'started_at': None,
            'abandoned': retired,
        }
        return token, capacity, generation


_PHELREN_CALL_OK = 'ok'
_PHELREN_CALL_BUSY = 'busy'
_PHELREN_CALL_ABANDONED = 'abandoned'


def _run_phelren_capacity_call(identity, event_name, fn):
    """Run inside a native tpool worker, which owns and releases the permit."""
    token, capacity, generation = _register_phelren_action_waiter(identity, event_name)
    acquired = False
    try:
        with _PHELREN_ACTION_STATE_LOCK:
            record = _PHELREN_ACTION_INFLIGHT.get(token)
            if record is None or record.get('abandoned'):
                return _PHELREN_CALL_ABANDONED, None
        acquired = capacity.acquire(timeout=PHELREN_ACTION_QUEUE_WAIT_SECONDS)
        if not acquired:
            return _PHELREN_CALL_BUSY, None
        with _PHELREN_ACTION_STATE_LOCK:
            record = _PHELREN_ACTION_INFLIGHT.get(token)
            if (
                record is None
                or record.get('abandoned')
                or generation != _PHELREN_ACTION_GENERATION
                or capacity is not _PHELREN_ACTION_CAPACITY
            ):
                return _PHELREN_CALL_ABANDONED, None
            record['state'] = 'running'
            record['started_at'] = time.monotonic()
        try:
            value = fn()
        except Exception:
            with _PHELREN_ACTION_STATE_LOCK:
                record = _PHELREN_ACTION_INFLIGHT.get(token)
                abandoned = bool(
                    record is None
                    or record.get('abandoned')
                    or generation != _PHELREN_ACTION_GENERATION
                )
            if abandoned:
                return _PHELREN_CALL_ABANDONED, None
            raise
        with _PHELREN_ACTION_STATE_LOCK:
            record = _PHELREN_ACTION_INFLIGHT.get(token)
            abandoned = bool(
                record is None
                or record.get('abandoned')
                or generation != _PHELREN_ACTION_GENERATION
            )
        if abandoned:
            return _PHELREN_CALL_ABANDONED, None
        return _PHELREN_CALL_OK, value
    finally:
        with _PHELREN_ACTION_STATE_LOCK:
            _PHELREN_ACTION_INFLIGHT.pop(token, None)
            if acquired:
                # Always release the semaphore captured by this generation.
                # A recovered call must never add a permit to the replacement.
                capacity.release()


def _phelren_action_state_snapshot(now=None):
    check_time = time.monotonic() if now is None else float(now)
    with _PHELREN_ACTION_STATE_LOCK:
        generation = _PHELREN_ACTION_GENERATION
        records = [dict(item) for item in _PHELREN_ACTION_INFLIGHT.values()]
        recovery_count = _PHELREN_CAPACITY_RECOVERY_COUNT
        retired_identity_count = len(_PHELREN_RETIRED_IDENTITIES)
    current = [item for item in records if item.get('generation') == generation and not item.get('abandoned')]
    running = [item for item in current if item.get('state') == 'running' and item.get('started_at') is not None]
    waiting = [item for item in current if item.get('state') == 'waiting']
    retired = [item for item in records if item.get('generation') != generation or item.get('abandoned')]
    ages = [max(0.0, check_time - float(item['started_at'])) for item in running]
    stale_count = sum(1 for age in ages if age >= PHELREN_ACTION_STALE_SECONDS)
    return {
        'generation': generation,
        'total_count': len(records),
        'current_running_count': len(running),
        'current_waiting_count': len(waiting),
        'retired_count': len(retired),
        'retired_identity_count': retired_identity_count,
        'stale_count': stale_count,
        'oldest_running_age_seconds': round(max(ages), 1) if ages else None,
        'recovery_count': recovery_count,
        'recovery_exhausted': bool(
            PHELREN_CAPACITY_MAX_RECOVERIES >= 0
            and recovery_count >= PHELREN_CAPACITY_MAX_RECOVERIES
        ),
    }


def _recover_stale_phelren_capacity(now=None):
    """Detach terminal orphan sessions and rotate a fully wedged generation."""
    global _PHELREN_ACTION_CAPACITY
    global _PHELREN_ACTION_GENERATION
    global _PHELREN_CAPACITY_RECOVERY_COUNT
    global _PHELREN_CAPACITY_LAST_RECOVERY_AT

    check_time = time.monotonic() if now is None else float(now)
    dropped_sessions = []
    old_generation = None
    with _lock:
        with _PHELREN_ACTION_STATE_LOCK:
            if PHELREN_CAPACITY_MAX_RECOVERIES <= 0:
                return False
            if _PHELREN_CAPACITY_RECOVERY_COUNT >= PHELREN_CAPACITY_MAX_RECOVERIES:
                return False
            if (
                _PHELREN_CAPACITY_LAST_RECOVERY_AT
                and check_time - _PHELREN_CAPACITY_LAST_RECOVERY_AT
                < PHELREN_CAPACITY_RECOVERY_COOLDOWN_SECONDS
            ):
                return False
            generation = _PHELREN_ACTION_GENERATION
            running = [
                record
                for record in _PHELREN_ACTION_INFLIGHT.values()
                if (
                    record.get('generation') == generation
                    and not record.get('abandoned')
                    and record.get('state') == 'running'
                    and record.get('started_at') is not None
                )
            ]
            # Only recover proven full exhaustion.  Partial degradation keeps
            # serving and is safer to clear with the next controlled restart.
            if len(running) < PHELREN_MAX_CONCURRENT_ACTIONS:
                return False
            if any(
                check_time - float(record.get('started_at') or check_time)
                < PHELREN_ACTION_STALE_SECONDS
                for record in running
            ):
                return False
            recoverable = []
            for record in running:
                safe, current = _phelren_identity_recoverable_locked(record)
                if not safe:
                    return False
                recoverable.append(current)
            replacement_capacity = _NATIVE_THREADING.BoundedSemaphore(
                PHELREN_MAX_CONCURRENT_ACTIONS
            )
            old_generation = generation
            for record in running:
                _PHELREN_RETIRED_IDENTITIES.add((
                    str(record.get('session_id') or ''),
                    record.get('engine_id'),
                ))
            for record in _PHELREN_ACTION_INFLIGHT.values():
                if record.get('generation') == generation:
                    record['abandoned'] = True
            _PHELREN_ACTION_CAPACITY = replacement_capacity
            _PHELREN_ACTION_GENERATION = old_generation + 1
            _PHELREN_CAPACITY_RECOVERY_COUNT += 1
            _PHELREN_CAPACITY_LAST_RECOVERY_AT = check_time

        # Capacity rotation is already committed.  Session detachment is
        # best-effort and cannot leave the semaphore state half-transitioned.
        # Retired logical identities keep pre-existing tpool submissions from
        # executing against these engines while cleanup runs.
        seen_session_ids = set()
        for current in recoverable:
            if current is None:
                continue
            current_sid, meta, _engine, _room = current
            session_id = str(meta.get('session_id') or '')
            if session_id in seen_session_ids:
                continue
            seen_session_ids.add(session_id)
            try:
                player = players.get(current_sid)
                _drop_solo_session_locked(current_sid)
                if player is not None:
                    player['room_id'] = None
                    player['status'] = 'lobby'
                dropped_sessions.append(session_id)
            except Exception as exc:
                admin_event(
                    'error',
                    f'Phelren recovered session detach failed: {type(exc).__name__}: {exc}',
                )

        admin_event(
            'warning',
            (
                f'Phelren capacity generation recovered '
                f'{old_generation}->{_PHELREN_ACTION_GENERATION}; '
                f'detached_sessions={len(dropped_sessions)}'
            ),
        )
    if dropped_sessions:
        broadcast_lobby()
    return True


def _solo_action_inflight_snapshot():
    with _SOLO_ACTION_INFLIGHT_LOCK:
        training_count = int(_SOLO_ACTION_INFLIGHT.get('training', 0) or 0)
    phelren = _phelren_action_state_snapshot()
    return {
        'training': training_count,
        'phelren': phelren['total_count'],
        'phelren_state': phelren,
    }


def _phelren_replay_result(value):
    if isinstance(value, tuple) and value:
        value = value[0]
    return value if isinstance(value, dict) else None


def _finalize_phelren_replay_after_native_call(identity, value=None, *, accepted=False):
    """Flush staged replay work only after returning to the Eventlet hub thread."""
    try:
        with _lock:
            current = _find_phelren_identity_locked(identity)
            if current is None:
                return False
            current_sid, meta, engine, _room = current
            has_pending = isinstance(meta.get('_pending_human_replay_action'), dict)
        if has_pending:
            return bool(_flush_ai_test_human_replay_action(
                current_sid,
                engine,
                _phelren_replay_result(value) if accepted else None,
            ))
        return True
    except Exception as exc:
        traceback.print_exc()
        admin_event(
            'error',
            f'Phelren replay finalization failed: {type(exc).__name__}: {exc}',
        )
        return False


def _new_phelren_call_completion():
    return {
        'started': _NATIVE_THREADING.Event(),
        'done': _NATIVE_THREADING.Event(),
        'status': None,
        'value': None,
        'error': None,
        'claimed': False,
        'finalized': False,
        'replay_finalized': False,
        'staging': False,
        'owner_greenlet_id': None,
        'refresh_after_finalize': False,
        'finalization_retry_scheduled': False,
        # 硬超时死线：_watch_phelren_completion_deadline 到期强制终结会话
        'deadline': time.monotonic() + PHELREN_COMPLETION_HARD_DEADLINE_SECONDS,
    }


def _run_phelren_with_completion(completion, runner):
    completion['started'].set()
    try:
        status, value = runner()
    except BaseException as exc:
        completion['error'] = exc
        completion['done'].set()
        raise
    completion['status'] = status
    completion['value'] = value
    completion['done'].set()
    return status, value


def _finish_phelren_completion_guard(identity, completion, *, accepted):
    if not completion.get('replay_finalized'):
        if not _finalize_phelren_replay_after_native_call(
            identity,
            completion.get('value'),
            accepted=accepted,
        ):
            completion['refresh_after_finalize'] = True
            return False
        completion['replay_finalized'] = True

    refresh_sid = None
    refresh_room = None
    while True:
        with _lock:
            current = _find_phelren_identity_locked(identity)
            if current is None:
                completion['finalized'] = True
                return True
            current_sid, meta, _engine, room = current
            if meta.get('_phelren_native_completion') is not completion:
                completion['finalized'] = True
                return True
            refresh_requested = bool(
                completion.get('refresh_after_finalize')
                or meta.get('_phelren_refresh_after_completion')
            )
            owner_disconnected = bool(meta.get('owner_disconnected'))
            if not refresh_requested or owner_disconnected:
                meta.pop('_phelren_refresh_after_completion', None)
                meta.pop('_phelren_native_completion', None)
                completion['refresh_after_finalize'] = False
                break
            refresh_sid = current_sid
            refresh_room = room

        try:
            refreshed = send_ai_test_pregame_state(refresh_sid)
        except Exception as exc:
            admin_event(
                'error',
                f'Phelren post-completion refresh failed: {type(exc).__name__}: {exc}',
                sid=refresh_sid,
            )
            return False
        if refreshed is False:
            return False

        # Rekey may occur while the emit yields.  Only consume the refresh
        # request and clear the guard if the state went to the current owner;
        # otherwise loop and send the stable state to the new sid as well.
        with _lock:
            latest = _find_phelren_identity_locked(identity)
            if latest is None:
                completion['finalized'] = True
                return True
            latest_sid, latest_meta, _engine, latest_room = latest
            if latest_meta.get('_phelren_native_completion') is not completion:
                completion['finalized'] = True
                return True
            if latest_sid != refresh_sid:
                continue
            latest_meta.pop('_phelren_refresh_after_completion', None)
            latest_meta.pop('_phelren_native_completion', None)
            completion['refresh_after_finalize'] = False
            refresh_room = latest_room
            break

    completion['finalized'] = True
    if refresh_sid is not None and not owner_disconnected:
        def _resume_after_refresh():
            schedule_ai_test_match_timer(refresh_sid)
            schedule_ai_test_pregame(refresh_sid)
            schedule_ai_test_turn(refresh_sid)
            if refresh_room is not None:
                broadcast_game_state(refresh_room)
            broadcast_lobby()

        if eventlet is not None:
            eventlet.spawn(_resume_after_refresh)
        else:
            _resume_after_refresh()
    return True


def _retry_phelren_call_finalization(identity, completion):
    completion['finalization_retry_scheduled'] = False
    if completion.get('finalized') or not completion['done'].is_set():
        return
    try:
        _finalize_phelren_call_completion(identity, completion)
    except BaseException:
        # _finalize_phelren_call_completion schedules the next independent
        # retry before propagating cancellation or another transient failure.
        return


def _schedule_phelren_call_finalization_retry(identity, completion):
    if completion.get('finalization_retry_scheduled') or completion.get('finalized'):
        return False
    if eventlet is None:
        return False
    completion['finalization_retry_scheduled'] = True
    eventlet.spawn_after(
        0.05,
        _retry_phelren_call_finalization,
        identity,
        completion,
    )
    return True


def _finalize_phelren_call_completion(identity, completion):
    if not completion['done'].is_set():
        return False
    owns_claim = False
    try:
        with _lock:
            # The preliminary read cannot live outside this critical section:
            # two hub consumers may both observe claimed=False and then queue
            # here.  Recheck and claim atomically after acquiring the lock.
            if completion.get('claimed'):
                return True
            if _find_phelren_identity_locked(identity) is None:
                completion['claimed'] = True
                completion['finalized'] = True
                return True
            completion['claimed'] = True
            owns_claim = True
        accepted = (
            completion.get('error') is None
            and completion.get('status') == _PHELREN_CALL_OK
        )
        finished = _finish_phelren_completion_guard(
            identity,
            completion,
            accepted=accepted,
        )
        if not finished:
            completion['claimed'] = False
            completion['refresh_after_finalize'] = True
            _schedule_phelren_call_finalization_retry(identity, completion)
            return False
    except BaseException:
        if owns_claim:
            completion['claimed'] = False
        if not completion.get('finalized'):
            completion['refresh_after_finalize'] = True
            _schedule_phelren_call_finalization_retry(identity, completion)
        raise
    return True


def _reject_incomplete_phelren_call(identity, completion):
    if completion.get('finalized'):
        return True
    if not completion['done'].is_set():
        completion['status'] = _PHELREN_CALL_ABANDONED
        completion['value'] = None
        completion['done'].set()
    return _finalize_phelren_call_completion(identity, completion)


def _reject_staged_phelren_call_on_owner_exit(_owner, identity, completion):
    if completion.get('staging') and not completion.get('claimed'):
        try:
            _reject_incomplete_phelren_call(identity, completion)
        except BaseException:
            return


def _wait_for_phelren_native_completion(identity, completion):
    while not completion['done'].is_set():
        with _lock:
            if _find_phelren_identity_locked(identity) is None:
                return False
        eventlet.sleep(0.05)
    return True


def _wait_for_phelren_call_completion(identity, completion):
    """Finish replay on the hub if the original request greenlet disappears."""
    if _wait_for_phelren_native_completion(identity, completion):
        _finalize_phelren_call_completion(identity, completion)


def _solo_safe_cpu_call(sid, event_name, fn, *, offload=True):
    phelren_completion = None
    phelren_guard_busy = False
    with _lock:
        is_phelren = sid in ai_test_sessions
    if is_phelren and eventlet is not None:
        # Eventlet's first tpool setup yields before a job is submitted.  Do it
        # before installing the stable-session guard so cancellation in that
        # one-time setup window cannot leave a completion that will never run.
        from eventlet import tpool
        tpool.setup()
    with _lock:
        is_phelren = sid in ai_test_sessions
        phelren_identity = _phelren_action_identity_locked(sid) if is_phelren else None
        if phelren_identity is not None:
            meta = ai_test_sessions.get(sid)
            current_completion = meta.get('_phelren_native_completion')
            if isinstance(current_completion, dict):
                if (
                    current_completion.get('staging')
                    and current_completion.get('owner_greenlet_id') == threading.get_ident()
                ):
                    phelren_completion = current_completion
                    phelren_completion['staging'] = False
                else:
                    phelren_guard_busy = True
            else:
                phelren_completion = _new_phelren_call_completion()
                meta['_phelren_native_completion'] = phelren_completion
    if phelren_completion is not None:
        _arm_phelren_completion_watchdog(phelren_identity, phelren_completion)
    scope = 'phelren' if is_phelren else 'training'
    if is_phelren and phelren_identity is None:
        soft_reject(
            sid,
            event_name,
            'ACTION_BUSY',
            message='Phelren 对局状态已变化，请重试',
        )
        return False, None
    if phelren_guard_busy:
        soft_reject(
            sid,
            event_name,
            'ACTION_BUSY',
            message='Phelren 正在处理上一项操作，请稍后重试',
        )
        return False, None
    capacity = None
    acquired = False
    if not is_phelren:
        capacity = _SOLO_ACTION_CAPACITY
        acquired = _green_wait_acquire(
            capacity,
            SOLO_ACTION_QUEUE_WAIT_SECONDS,
        )
        if not acquired:
            soft_reject(
                sid,
                event_name,
                'ACTION_BUSY',
                message='训练场运算繁忙，请稍后重试',
            )
            return False, None
        _change_solo_action_inflight(scope, 1)
    started = time.perf_counter()
    ok = False
    outcome = 'error'
    wait_for_phelren_completion = False
    try:
        if is_phelren:
            runner = lambda: _run_phelren_with_completion(
                phelren_completion,
                lambda: _run_phelren_capacity_call(
                    phelren_identity,
                    event_name,
                    fn,
                ),
            )
            # Phelren capacity is owned by the native worker even for timer
            # callbacks that request inline handling; blocking a native
            # semaphore on the Eventlet hub would stall the whole site.
            try:
                if eventlet is not None:
                    from eventlet import tpool
                    call_status, value = tpool.execute(runner)
                else:
                    call_status, value = runner()
            except BaseException as exc:
                delivery_error = isinstance(exc, Exception)
                if (
                    delivery_error
                    and not phelren_completion['done'].is_set()
                    and phelren_completion['started'].is_set()
                    and eventlet is not None
                ):
                    # An infrastructure error while the worker is already
                    # running cannot safely release the room lock or report a
                    # result yet. Keep this hub greenlet alive until the native
                    # outcome is known or the stable session is detached.
                    _wait_for_phelren_native_completion(
                        phelren_identity,
                        phelren_completion,
                    )
                if (
                    delivery_error
                    and phelren_completion['done'].is_set()
                    and phelren_completion.get('error') is None
                ):
                    # The native result is authoritative if only tpool's
                    # delivery back to the hub failed. Reporting failure here
                    # would invite the client to submit an already committed
                    # action a second time.
                    call_status = phelren_completion.get('status')
                    value = phelren_completion.get('value')
                    admin_event(
                        'warning',
                        (
                            'Phelren recovered completed native result after '
                            f'tpool delivery error: {type(exc).__name__}: {exc}'
                        ),
                        sid=sid,
                        event_name=event_name,
                    )
                else:
                    worker_error = phelren_completion.get('error')
                    if delivery_error and isinstance(worker_error, BaseException):
                        raise worker_error
                    # Greenlet cancellation does not cancel a tpool worker.
                    # Keep the stable-session guard until the actual result is
                    # consumed on the hub.
                    wait_for_phelren_completion = bool(
                        not phelren_completion['done'].is_set()
                        and (
                            not delivery_error
                            or phelren_completion['started'].is_set()
                        )
                    )
                    raise
            if call_status == _PHELREN_CALL_BUSY:
                outcome = 'busy'
                soft_reject(
                    sid,
                    event_name,
                    'ACTION_BUSY',
                    message='Phelren 运算繁忙，请稍后重试',
                )
                return False, None
            if call_status == _PHELREN_CALL_ABANDONED:
                outcome = 'abandoned'
                admin_event(
                    'warning',
                    f'discarded retired Phelren action event={event_name}',
                    sid=sid,
                    event_name=event_name,
                )
                return False, None
            with _lock:
                if _find_phelren_identity_locked(phelren_identity) is None:
                    outcome = 'stale_session'
                    return False, None
        elif offload and eventlet is not None:
            from eventlet import tpool
            value = tpool.execute(fn)
        else:
            value = fn()
        ok = True
        outcome = 'ok'
        return True, value
    except ActionWorkBudgetExceeded:
        outcome = 'budget_exceeded'
        admin_event(
            'warning',
            f'solo action budget exceeded event={event_name} budget={SOLO_ACTION_WORK_BUDGET}',
            sid=sid,
            event_name=event_name,
            work_budget=SOLO_ACTION_WORK_BUDGET,
        )
        socketio.emit(
            'server_error',
            {
                'message': (
                    '本次 Phelren 对局结算过于复杂，已撤销该操作'
                    if is_phelren
                    else '本次训练场结算过于复杂，已撤销该操作'
                ),
                'code': 'SOLO_ACTION_TOO_COMPLEX',
            },
            room=sid,
        )
        return False, None
    except Exception as exc:
        outcome = 'exception'
        traceback.print_exc()
        admin_event(
            'error',
            f'solo action failed event={event_name}: {type(exc).__name__}: {exc}',
            sid=sid,
            event_name=event_name,
        )
        socketio.emit(
            'server_error',
            {
                'message': (
                    'Phelren 对局操作失败，已恢复操作前状态'
                    if is_phelren
                    else '训练场操作失败，已恢复操作前状态'
                ),
                'code': 'SOLO_ACTION_FAILED',
            },
            room=sid,
        )
        return False, None
    finally:
        if is_phelren and not _finalize_phelren_call_completion(
            phelren_identity,
            phelren_completion,
        ):
            if phelren_completion['done'].is_set():
                phelren_completion['refresh_after_finalize'] = True
                _schedule_phelren_call_finalization_retry(
                    phelren_identity,
                    phelren_completion,
                )
            elif wait_for_phelren_completion and eventlet is not None:
                # This is deliberately an Eventlet greenlet: replay/timer work
                # must never fall back to an OS thread that could touch _lock.
                phelren_completion['refresh_after_finalize'] = True
                eventlet.spawn(
                    _wait_for_phelren_call_completion,
                    phelren_identity,
                    phelren_completion,
                )
            else:
                _reject_incomplete_phelren_call(
                    phelren_identity,
                    phelren_completion,
                )
        elapsed_ms = (time.perf_counter() - started) * 1000
        if acquired and capacity is not None:
            capacity.release()
            _change_solo_action_inflight(scope, -1)
        _record_solo_action_sample(sid, event_name, elapsed_ms, ok, outcome, scope)


def _solo_engine_snapshot(engine):
    if engine is None:
        return None
    saved = {}
    for attr in _SOLO_SNAPSHOT_DETACHED_ATTRS:
        if hasattr(engine, attr):
            saved[attr] = getattr(engine, attr)
            try:
                delattr(engine, attr)
            except Exception:
                pass
    try:
        payload = pickle.dumps(engine, protocol=pickle.HIGHEST_PROTOCOL)
        return _SOLO_SNAPSHOT_MAGIC + zlib.compress(payload, level=1)
    except Exception:
        restored = copy.deepcopy(engine)
        for attr in _SOLO_SNAPSHOT_SHARED_ATTRS:
            if attr in saved:
                setattr(restored, attr, saved[attr])
        return {'kind': 'deepcopy', 'engine': restored}
    finally:
        for attr, value in saved.items():
            setattr(engine, attr, value)


def _solo_capture_undo_snapshot(sid, engine):
    # Phelren engines keep this stable marker across socket rekeys.  Check it
    # first so their native tpool mutation never consults Eventlet-owned global
    # session dictionaries using an obsolete sid.
    if getattr(engine, '_solo_history_disabled', False) or not _solo_history_enabled(sid):
        return None
    if not hasattr(engine, '_solo_undo_stack') or not hasattr(engine, '_solo_redo_stack'):
        init_solo_history(engine)
    return _solo_engine_snapshot(engine)


def _solo_commit_undo_snapshot(engine, snapshot):
    if engine is None or snapshot is None:
        return
    if not hasattr(engine, '_solo_undo_stack') or not hasattr(engine, '_solo_redo_stack'):
        init_solo_history(engine)
    engine._solo_undo_stack.append(snapshot)
    engine._solo_redo_stack.clear()


def _solo_restore_snapshot(engine, snapshot):
    if engine is None or snapshot is None:
        return False
    undo_stack = getattr(engine, '_solo_undo_stack', deque(maxlen=SOLO_HISTORY_LIMIT))
    redo_stack = getattr(engine, '_solo_redo_stack', deque(maxlen=SOLO_HISTORY_LIMIT))
    training_revision = getattr(engine, '_solo_training_revision', None)
    shared = {
        attr: getattr(engine, attr)
        for attr in _SOLO_SNAPSHOT_SHARED_ATTRS
        if hasattr(engine, attr)
    }
    if isinstance(snapshot, (bytes, bytearray)) and bytes(snapshot).startswith(_SOLO_SNAPSHOT_MAGIC):
        restored = pickle.loads(zlib.decompress(bytes(snapshot)[len(_SOLO_SNAPSHOT_MAGIC):]))
        for attr, value in shared.items():
            setattr(restored, attr, value)
    elif isinstance(snapshot, dict) and snapshot.get('kind') == 'deepcopy':
        memo = {id(value): value for value in shared.values()}
        restored = copy.deepcopy(snapshot.get('engine'), memo)
        for attr, value in shared.items():
            setattr(restored, attr, value)
    else:
        memo = {id(value): value for value in shared.values()}
        restored = copy.deepcopy(snapshot, memo)
    engine.__dict__.clear()
    engine.__dict__.update(restored.__dict__)
    if training_revision is not None:
        engine._solo_training_revision = training_revision + 1
    engine._solo_undo_stack = undo_stack
    engine._solo_redo_stack = redo_stack
    try:
        engine._bind_player_callbacks()
    except Exception as exc:
        admin_event('error', f'solo restore callbacks failed: {exc}')
    return True


def _build_solo_pending_response_payload(engine):
    pending = getattr(engine, 'pending_response', None)
    if not isinstance(pending, dict) or getattr(engine, 'game_over', False):
        return None
    try:
        source_id = int(pending.get('player_id', getattr(engine, 'current_player', 0)))
    except (TypeError, ValueError):
        source_id = int(getattr(engine, 'current_player', 0) or 0)
    responder_id = 1 - source_id
    played_card = pending.get('card') or {}
    counter_cards = []
    seen_instances = set()
    for trigger_type in _response_trigger_types_for_card(engine, played_card):
        for counter_card in engine.get_counter_cards(responder_id, trigger_type):
            key = getattr(counter_card, 'instance_id', None)
            if key in seen_instances:
                continue
            seen_instances.add(key)
            counter_cards.append(counter_card)
    engine._consume_action_work(250)
    return build_response_request_payload(
        engine,
        responder_id,
        played_card,
        source_id,
        counter_cards,
        pending.get('target_player_id', responder_id),
    )


def _solo_mutate_engine(sid, engine, fn, *, record_history=True):
    history_snapshot = _solo_capture_undo_snapshot(sid, engine) if record_history else None
    rollback_snapshot = history_snapshot if history_snapshot is not None else _solo_engine_snapshot(engine)
    engine._begin_action_work_budget(SOLO_ACTION_WORK_BUDGET)
    if hasattr(engine, '_solo_training_revision'):
        engine._solo_training_revision += 1
    try:
        result = fn()
        if _is_ordinary_solo_training(sid):
            _settle_training_automatic_responses(engine)
        if isinstance(result, dict) and getattr(engine, 'pending_response', None):
            result['_solo_response_request_payload'] = _build_solo_pending_response_payload(engine)
        log = getattr(engine, 'log', None)
        if isinstance(log, list) and len(log) > SOLO_LOG_LIMIT:
            trim_count = len(log) - SOLO_LOG_LIMIT
            del log[:trim_count]
            engine._solo_log_offset = max(
                0,
                int(getattr(engine, '_solo_log_offset', 0) or 0),
            ) + trim_count
            engine._log_compaction_floor = max(
                0,
                int(getattr(engine, '_log_compaction_floor', 0) or 0) - trim_count,
            )
    except Exception:
        if rollback_snapshot is not None:
            _solo_restore_snapshot(engine, rollback_snapshot)
        raise
    finally:
        engine._end_action_work_budget()
    return result, history_snapshot


def _solo_emit_pending_after_state(sid, engine, response_payload=None):
    if not engine or getattr(engine, 'game_over', False):
        return
    if sid in ai_test_sessions and not _ai_test_pending_is_human(sid, engine):
        schedule_ai_test_turn(sid)
        return
    pending = getattr(engine, 'pending_response', None)
    if pending:
        # GB-400：蓄势待发（导弹）在单人对局同样立即自动结算——不弹响应窗。
        if not _is_ordinary_solo_training(sid) and _fire_stand_ready_counters_for_engine(engine):
            send_solo_state(sid)
            _solo_emit_pending_after_state(sid, solo_sessions.get(sid))
            return
        if isinstance(response_payload, dict):
            socketio.emit('response_request', response_payload, room=sid)
            return
        try:
            pending_player = int(pending.get('player_id', getattr(engine, 'current_player', 0)))
            emit_solo_response_request(sid, engine, pending_player, pending.get('card') or {})
        except Exception as exc:
            admin_event('error', f'solo pending response emit failed: {exc}')
        return
    pending_v2 = getattr(engine, 'pending_v2_ui', None)
    if pending_v2:
        try:
            emit_v2_ui_request_to_sid(sid, engine, ('solo', sid))
        except Exception as exc:
            admin_event('error', f'solo pending v2 emit failed: {exc}')


def send_solo_state_with_pending(sid, perspective=None, response_payload=None, force_full_log=False):
    if send_solo_state(sid, perspective, force_full_log=force_full_log) is False:
        return False
    _solo_emit_pending_after_state(
        sid,
        solo_sessions.get(sid),
        response_payload=response_payload,
    )
    return True


TUTORIAL_PROGRESS_KEYS = (
    'attack_played',
    'healed_self',
    'equipped_self',
    'turn_ended',
    'counter_used',
    'trigger_used',
    'fission_applied',
    'fissioned_attack_played',
    'fusion_applied',
    'fusioned_attack_played',
)


def _tutorial_progress(engine):
    progress = getattr(engine, 'tutorial_progress', None)
    if not isinstance(progress, dict):
        progress = {}
        engine.tutorial_progress = progress
    for key in TUTORIAL_PROGRESS_KEYS:
        progress[key] = bool(progress.get(key, False))
    return progress


def _tutorial_mark(engine, key):
    if key in TUTORIAL_PROGRESS_KEYS:
        _tutorial_progress(engine)[key] = True


def _tutorial_refresh_progress(engine):
    progress = _tutorial_progress(engine)
    if not getattr(engine, 'players', None):
        return progress
    for card in list(getattr(engine.players[0], 'hand', []) or []):
        if getattr(card, 'card_type', '') != 'thorn':
            continue
        if int(getattr(card, 'fission_level', 1) or 1) > 1:
            progress['fission_applied'] = True
        if int(getattr(card, 'fusion_level', 1) or 1) > 1:
            progress['fusion_applied'] = True
    return progress


def _tutorial_card_before_action(engine, player_id, card_instance_id):
    if not engine or not (0 <= player_id < len(getattr(engine, 'players', []) or [])):
        return None
    card = engine.players[player_id].find_hand_card(card_instance_id)
    return card.to_dict() if card is not None else None


def _tutorial_choice_target(choice, default=-1):
    if not isinstance(choice, dict):
        return default
    for key in ('target_player_id', 'target_player', 'target_id'):
        try:
            if choice.get(key) is not None:
                return int(choice.get(key))
        except (TypeError, ValueError):
            continue
    return default


def _tutorial_note_card_action(engine, player_id, card_before, choice, result):
    if player_id != 0 or not isinstance(card_before, dict) or not isinstance(result, dict):
        return
    if not (
        result.get('success')
        or result.get('needs_response')
        or result.get('needs_choice')
        or result.get('needs_v2_ui')
    ):
        return
    def_id = str(card_before.get('def_id', '') or '')
    card_def = CARD_DEFS.get(def_id)
    card_type = getattr(card_def, 'card_type', '') if card_def else ''
    target_id = _tutorial_choice_target(choice)
    if card_type == 'thorn':
        _tutorial_mark(engine, 'attack_played')
        if int(card_before.get('fission_level', 1) or 1) > 1:
            _tutorial_mark(engine, 'fissioned_attack_played')
        if int(card_before.get('fusion_level', 1) or 1) > 1:
            _tutorial_mark(engine, 'fusioned_attack_played')
    if def_id == 'Rose' and target_id == 0:
        _tutorial_mark(engine, 'healed_self')
    if def_id == 'Leaf' and target_id == 0:
        _tutorial_mark(engine, 'equipped_self')
    _tutorial_refresh_progress(engine)


def _solo_decision_player(engine, default=None):
    if engine is None or getattr(engine, 'game_over', False):
        return default
    pending = getattr(engine, 'pending_response', None)
    if isinstance(pending, dict):
        try:
            source = int(pending.get('player_id', -1))
            target = int(pending.get('target_player_id', -1))
        except (TypeError, ValueError):
            source, target = -1, -1
        if target in (0, 1) and target != source:
            return target
        if source in (0, 1):
            return 1 - source
    for attr in ('pending_choice', 'pending_v2_ui'):
        pending = getattr(engine, attr, None)
        if isinstance(pending, dict):
            try:
                actor = int(pending.get('player_id', -1))
            except (TypeError, ValueError):
                actor = -1
            if actor in (0, 1):
                return actor
    current = getattr(engine, 'current_player', default)
    return int(current) if current in (0, 1) else default


def _ai_test_human_player(sid):
    meta = ai_test_sessions.get(sid)
    if not isinstance(meta, dict):
        return None
    value = meta.get('human_player_id')
    return int(value) if value in (0, 1) else None


def _solo_response_view_perspective(sid, responder_perspective):
    human_player = _ai_test_human_player(sid)
    if human_player in (0, 1):
        return human_player
    return responder_perspective


def _solo_view_perspective(sid, engine):
    if sid in tutorial_sessions:
        return 0
    human_player = _ai_test_human_player(sid)
    if human_player is not None:
        return human_player
    return _solo_decision_player(engine, default=0)


def _ai_test_pending_is_human(sid, engine):
    human_player = _ai_test_human_player(sid)
    return human_player is None or _solo_decision_player(engine) == human_player


def _slice_state_log_for_recipient(state, engine, recipient_key, *, force_full=False):
    """状态日志增量下发：只发该接收方尚未收到的行。

    长对局日志（含每张牌的 base64 快照）可达数百 KB，此前每次操作/
    每个 AI 动作都全量重发给玩家和每名观战者——高血量 Phelren 与观战
    卡顿的主要来源。客户端本就按 log_start/log_total 做差量合并
    （getNewBattleLogLines / mergeIncomingBattleLog），这里按接收方
    记账剪掉已发部分；窗口对不上（首发/重连/换对局/主动请求）时回退
    全量并重置记账。"""
    log = state.get('log')
    if not isinstance(log, list) or not log:
        return
    start = max(0, int(state.get('log_start') or 0))
    total = start + len(log)
    # GB-387/392：日志重写代数——压缩/并入会重写同位置的行（行数可能不变），
    # 仅按行数切片会把内容替换当成“无新行”。代数变化时整体重发并重置记账。
    generation = int(getattr(engine, '_log_rewrite_generation', 0) or 0)
    state['log_gen'] = generation
    sent = getattr(engine, '_log_sent_totals', None)
    if not isinstance(sent, dict):
        sent = {}
        try:
            engine._log_sent_totals = sent
        except Exception:
            return
    last = sent.get(recipient_key)
    if (
        not force_full
        and isinstance(last, dict)
        and start <= int(last.get('total') or 0) <= total
        and int(last.get('gen') or 0) == generation
    ):
        skip = int(last.get('total') or 0) - start
        if skip:
            state['log'] = log[skip:]
            state['log_start'] = int(last.get('total') or 0)
    sent[recipient_key] = {'total': total, 'gen': generation}


def send_solo_state(sid, perspective=None, *, broadcast_spectators=True, force_full_log=False):
    with _lock:
        engine = solo_sessions.get(sid)
        if not engine:
            return False
        is_tutorial = sid in tutorial_sessions
        ai_meta = ai_test_sessions.get(sid)
        if _phelren_native_completion_unfinalized(ai_meta):
            ai_meta['_phelren_refresh_after_completion'] = True
            return False
    if ai_meta and engine.game_over:
        _maybe_finish_ai_test_session(sid, engine)
    if perspective is None:
        perspective = _solo_view_perspective(sid, engine)
    state = engine.get_public_state(perspective)
    log_offset = max(0, int(getattr(engine, '_solo_log_offset', 0) or 0))
    state['log_start'] = log_offset
    state['log_total'] = log_offset + len(state.get('log') or [])
    _slice_state_log_for_recipient(state, engine, f'owner:{sid}', force_full=force_full_log)
    state['your_id'] = perspective
    # GB-387：solo 的 match_key 不能用 id(engine)——旧引擎被回收后新引擎可能
    # 复用同一地址，客户端会把它当成同一局，战斗日志跨局累积。给引擎实例
    # 挂一次性 uuid 标签（首见时分配，之后稳定）。
    if ai_meta:
        state['match_key'] = _ai_test_match_key(ai_meta)
    else:
        engine_tag = getattr(engine, '_gtn_match_key_tag', None)
        if not engine_tag:
            engine_tag = f"solo:{uuid.uuid4().hex[:12]}"
            try:
                engine._gtn_match_key_tag = engine_tag
            except Exception:
                engine_tag = f"solo:{id(engine)}"
        state['match_key'] = engine_tag
        training_revision = getattr(engine, '_solo_training_revision', None)
        if training_revision is not None:
            state['solo_revision'] = training_revision
    ai_room = _ai_test_replay_room(sid) if ai_meta else None
    if is_tutorial:
        state['your_name'] = '你'
        state['opponent_name'] = '练习对手'
        state['tutorial'] = True
        state['tutorial_progress'] = dict(_tutorial_refresh_progress(engine))
        state['tutorial_step_total'] = len(TUTORIAL_PROGRESS_KEYS) + 1
    elif ai_meta:
        state['your_name'] = str(ai_meta.get('human_name') or engine.player_names[perspective])
        state['opponent_name'] = str(ai_meta.get('ai_name') or engine.player_names[1 - perspective])
        state['mode'] = '1v1'
        state['ai_test'] = True
        state['ai_player_id'] = int(ai_meta.get('ai_player_id', 1))
        state['ai_thinking'] = bool(ai_meta.get('thinking'))
        state['ai_policy_label'] = str(ai_meta.get('policy_label') or 'Phelren V2.2')
        state['ai_diagnostic_session_id'] = str(ai_meta.get('session_id') or '')
        if engine.game_over and isinstance(ai_meta.get('match_summary'), dict):
            state['match_summary'] = dict(ai_meta['match_summary'])
            state['replay_id'] = ai_meta['match_summary'].get('replay_id')
            state['replay_prefix'] = ai_meta['match_summary'].get('replay_prefix', 'P')
        if ai_room is not None:
            with _lock:
                ai_room.engine = engine
                _sync_room_action_timer_after_state_change(ai_room)
                state['room_id'] = ai_room.room_id
                state['spectator_count'] = room_spectator_count(ai_room)
                state['spectator_players'] = room_spectator_players(ai_room)
                state['room_chat_history'] = room_chat_history_for_sid(ai_room, sid)
                state.update(_room_timer_payload(ai_room))
                state.update(room_mod_payload(ai_room))
                state.update(_room_disconnect_state_payload(ai_room, sid))
            human_sid = ai_room.player_sids[perspective]
            opponent_sid = ai_room.player_sids[1 - perspective]
            state['your_is_admin_player'] = player_is_admin(human_sid, ai_room)
            state['your_special'] = player_special_fields(human_sid, ai_room)
            state['opponent_is_admin_player'] = player_is_admin(opponent_sid, ai_room)
            state['opponent_special'] = player_special_fields(opponent_sid, ai_room)
            state['player_names'] = [
                room_player_nickname(ai_room, player_sid, f'P{index + 1}')
                for index, player_sid in enumerate(ai_room.player_sids)
            ]
            state.update(instance_payload())
    else:
        state['your_name'] = 'Player A' if perspective == 0 else 'Player B'
        state['opponent_name'] = 'Player B' if perspective == 0 else 'Player A'
    if ai_room is not None:
        inject_player_skins(state, ai_room, perspective)
    else:
        owner_skin = players.get(sid, {}).get('skin') if sid in players else None
        owner_card_skin = str((players.get(sid) or {}).get('card_skin') or '')
        inject_solo_skins(state, owner_skin=owner_skin, owner_card_skin=owner_card_skin, perspective=perspective)
    state['solo'] = True
    if not ai_meta:
        check_solo_achievements(sid, engine)
    socketio.emit('solo_state', state, room=sid)
    # Check if engine has a pending choice (e.g. foresight_replace) and send choice_request
    pending = getattr(engine, 'pending_choice', None)
    if pending and not engine.game_over and _ai_test_pending_is_human(sid, engine):
        socketio.emit('choice_request', build_choice_request_payload(pending), room=sid)
    if ai_meta and not engine.game_over:
        schedule_ai_test_turn(sid)
    if ai_room is not None and broadcast_spectators:
        broadcast_spectate_state(ai_room)
    return True


from gtn.application.pending_response_projection import (
    PendingResponseProjection,
    _response_destroy_target_equipments,
    _response_trigger_types_for_card,
)


_pending_response_projection = PendingResponseProjection(
    report_event=lambda kind, message: admin_event(kind, message),
    pending_responder_ids=lambda room, pending: _pending_response_responder_ids(room, pending),
    choice_request_payload=lambda source: build_choice_request_payload(source),
)
build_response_request_payload = _pending_response_projection.build_response_request_payload
build_replay_pending_response_requests = _pending_response_projection.build_replay_pending_response_requests
enrich_replay_interaction_payload = _pending_response_projection.enrich_replay_interaction_payload


def emit_pending_response_requests(room, only_player_index=None):
    engine = room.engine
    pending = getattr(engine, 'pending_response', None)
    if not pending:
        return 0
    played_card = pending.get('card') or {}
    try:
        player_id = int(pending.get('player_id', -1))
    except Exception:
        player_id = -1
    sent = 0
    if room.mode == '2v2':
        by_responder = {
            responder_id: []
            for responder_id in _pending_response_responder_ids(room, pending)
            if only_player_index is None or responder_id == only_player_index
        }
        for counter_card in pending.get('counter_cards', []) or []:
            if not isinstance(counter_card, dict):
                continue
            try:
                responder_id = int(counter_card.get('responder_id', -1))
            except Exception:
                responder_id = -1
            if responder_id < 0:
                continue
            if only_player_index is not None and responder_id != only_player_index:
                continue
            by_responder.setdefault(responder_id, []).append(counter_card)
        for responder_id, counter_cards in by_responder.items():
            if 0 <= responder_id < len(room.player_sids):
                responder_sid = room.player_sids[responder_id]
                if room_player_session_is_current(room, responder_sid) and responder_sid not in getattr(room, 'disconnected_players', {}):
                    payload = build_response_request_payload(
                        engine,
                        responder_id,
                        played_card,
                        player_id,
                        counter_cards,
                        pending.get('target_player_id'),
                    )
                    payload.update(room_event_context(room))
                    socketio.emit('response_request', payload, room=responder_sid)
                    sent += 1
        return sent

    responder_id = 1 - player_id
    if only_player_index is not None and responder_id != only_player_index:
        return 0
    if not (0 <= responder_id < len(room.player_sids)):
        return 0
    trigger_types = _response_trigger_types_for_card(engine, played_card)
    counter_cards = []
    seen_instances = set()
    for trigger_type in trigger_types:
        for counter_card in engine.get_counter_cards(responder_id, trigger_type):
            key = getattr(counter_card, 'instance_id', None)
            if key in seen_instances:
                continue
            seen_instances.add(key)
            counter_cards.append(counter_card)
    responder_sid = room.player_sids[responder_id]
    if room_player_session_is_current(room, responder_sid) and responder_sid not in getattr(room, 'disconnected_players', {}):
        payload = build_response_request_payload(
            engine,
            responder_id,
            played_card,
            player_id,
            counter_cards,
            pending.get('target_player_id', responder_id),
        )
        payload.update(room_event_context(room))
        socketio.emit('response_request', payload, room=responder_sid)
        sent += 1
    return sent


def _pending_response_responder_ids(room, pending):
    if not pending:
        return []
    if getattr(room, 'mode', '') == '2v2':
        responders = []
        for raw_responder_id in pending.get('responder_ids', []) or []:
            try:
                responder_id = int(raw_responder_id)
            except Exception:
                continue
            if responder_id >= 0 and responder_id not in responders:
                responders.append(responder_id)
        for counter_card in pending.get('counter_cards', []) or []:
            responder_id = _counter_card_responder_id(counter_card)
            if responder_id >= 0 and responder_id not in responders:
                responders.append(responder_id)
        return responders
    try:
        player_id = int(pending.get('player_id', -1))
    except Exception:
        player_id = -1
    responder_id = 1 - player_id
    return [responder_id] if 0 <= responder_id < len(getattr(room, 'player_sids', []) or []) else []


def _room_player_index_responder_reachable(room, player_index):
    """响应者是否真的能收到响应请求：还在线，且 session 仍指向这个房间。"""
    try:
        player_index = int(player_index)
    except Exception:
        return False
    sids = getattr(room, 'player_sids', []) or []
    if not (0 <= player_index < len(sids)):
        return False
    sid = sids[player_index]
    if sid not in players or sid in getattr(room, 'disconnected_players', {}):
        return False
    return room_player_session_is_current(room, sid)


def _expire_pending_response_locked(room, now=None):
    """响应窗口超时（服务端时限）就自动替他「不反制」，不依赖客户端倒计时。"""
    now = now or time.time()
    engine = getattr(room, 'engine', None)
    pending = getattr(engine, 'pending_response', None) if engine is not None else None
    created = _pending_created_at(pending)
    if not pending or not created:
        return False
    age = now - created
    if age < RESPONSE_WINDOW_SECONDS:
        return False
    if pending.get('forced_wait'):
        # 强制窗口到点兜底（正常路径由 schedule_forced_response_resolution 结算）。
        result = engine.resolve_forced_response()
        admin_event(
            'warning',
            f'expire_forced_pending_response room={getattr(room, "room_id", "?")} age={age:.1f} result={bool(isinstance(result, dict) and result.get("success"))}',
            room_id=getattr(room, 'room_id', None),
        )
        return True
    try:
        while getattr(engine, 'pending_response', None) is pending:
            responders = _pending_response_responder_ids(room, pending)
            if not responders:
                admin_event(
                    'warning',
                    f'auto_expire_pending_response room={getattr(room, "room_id", "?")} age={age:.1f} no-responder',
                    room_id=getattr(room, 'room_id', None),
                )
                engine.pending_response = None
                return True
            before_count = len(pending.get('counter_cards') or [])
            result = engine.handle_response(int(responders[0]), None)
            if getattr(room, 'mode', '') != '2v2':
                break
            if (
                getattr(engine, 'pending_response', None) is pending
                and (
                    not isinstance(result, dict)
                    or not result.get('success')
                    or len(pending.get('counter_cards') or []) >= before_count
                )
            ):
                raise RuntimeError('2v2 response timeout pass made no progress')
        admin_event(
            'warning',
            f'auto_expire_pending_response room={getattr(room, "room_id", "?")} age={age:.1f}',
            room_id=getattr(room, 'room_id', None),
        )
        return True
    except Exception as exc:
        admin_event(
            'error',
            f'auto_expire_pending_response failed room={getattr(room, "room_id", "?")}: {exc}',
            room_id=getattr(room, 'room_id', None),
        )
        engine.pending_response = None
        return True


def _auto_resolve_unreachable_pending_response(room, reason='unreachable'):
    engine = getattr(room, 'engine', None)
    pending = getattr(engine, 'pending_response', None) if engine is not None else None
    if not pending:
        return False
    try:
        while getattr(engine, 'pending_response', None) is pending:
            responders = _pending_response_responder_ids(room, pending)
            if any(_room_player_index_responder_reachable(room, ridx) for ridx in responders):
                return False
            if not responders:
                try:
                    player_id = int(pending.get('player_id', -1))
                except Exception:
                    player_id = -1
                responders = [1 - player_id] if player_id in (0, 1) else [player_id]
            responder_id = responders[0] if responders else 0
            before_count = len(pending.get('counter_cards') or [])
            result = engine.handle_response(responder_id, None)
            admin_event('warning', f'auto_resolve_unreachable_pending_response room={getattr(room, "room_id", "?")} responder={responder_id} reason={reason}', room_id=getattr(room, 'room_id', None))
            if getattr(room, 'mode', '') != '2v2':
                break
            if (
                getattr(engine, 'pending_response', None) is pending
                and (
                    not isinstance(result, dict)
                    or not result.get('success')
                    or len(pending.get('counter_cards') or []) >= before_count
                )
            ):
                raise RuntimeError('2v2 response pass made no progress')
    except Exception as exc:
        admin_event('error', f'auto_resolve_unreachable_pending_response failed room={getattr(room, "room_id", "?")}: {exc}', room_id=getattr(room, 'room_id', None))
        engine.pending_response = None
    return True


def _response_window_hold_seconds(pending):
    """反制窗口 2s 保底（真实对局）：窗口开启 2s 内不结算——2s 内完成的
    响应也压到整 2s 才结束暂停。返回还需等待的秒数（不适用则 0）。
    以 window_deadline 的存在性识别服务端窗口节奏（solo/AI 的 pending
    没有该字段，保持即时）。"""
    if not isinstance(pending, dict) or pending.get('forced_wait'):
        return 0.0
    if not pending.get('window_deadline'):
        return 0.0
    created = _pending_created_at(pending)
    if not created:
        return 0.0
    return max(0.0, created + 2.0 - time.time())


def schedule_forced_response_resolution(room):
    """反制窗口服务端时限（1v1/2v2 同口径）：有人可反制的窗口到点（5s）替
    所有未响应者「不反制」并结算；无人可反制的强制等待窗到点（2s）直接
    执行被打出的牌。"""
    engine = getattr(room, 'engine', None)
    pending = getattr(engine, 'pending_response', None) if engine is not None else None
    if not isinstance(pending, dict):
        return
    if not (pending.get('forced_wait') or pending.get('window_deadline')):
        return
    try:
        deadline = float(
            pending.get('window_deadline')
            or pending.get('forced_deadline')
            or 0
        )
    except (TypeError, ValueError):
        deadline = 0.0
    delay = max(0.05, deadline - time.time()) if deadline else 2.0

    def _worker():
        socketio.sleep(delay)
        engine_now = getattr(room, 'engine', None)
        if engine_now is None:
            return
        pending_now = getattr(engine_now, 'pending_response', None)
        if pending_now is not pending:
            return
        busy = None
        for _attempt in range(4):
            busy = _try_acquire_room_action(room, None, 'forced_response', -1)
            if busy is not None:
                break
            socketio.sleep(0.25)
            if getattr(engine_now, 'pending_response', None) is not pending:
                return
        if busy is None:
            admin_event(
                'warning',
                f'forced_response_lock_busy room={getattr(room, "room_id", "?")}',
                room_id=getattr(room, 'room_id', None),
            )
            return
        try:
            if getattr(engine_now, 'pending_response', None) is not pending:
                return
            for _pass_guard in range(8):
                if getattr(engine_now, 'pending_response', None) is not pending:
                    break
                responders = _pending_response_responder_ids(room, pending)
                if not responders:
                    break
                before_count = len(pending.get('counter_cards') or [])
                engine_now.handle_response(int(responders[0]), None)
                after_count = len(pending.get('counter_cards') or [])
                if (
                    getattr(engine_now, 'pending_response', None) is pending
                    and after_count >= before_count
                ):
                    break
            if getattr(engine_now, 'pending_response', None) is pending:
                if pending.get('forced_wait'):
                    result = engine_now.resolve_forced_response()
                    if not isinstance(result, dict) or not result.get('success'):
                        admin_event(
                            'warning',
                            f'forced_response_resolve_failed room={getattr(room, "room_id", "?")} result={result}',
                            room_id=getattr(room, 'room_id', None),
                        )
                else:
                    admin_event(
                        'warning',
                        f'response_window_deadline_stuck room={getattr(room, "room_id", "?")}',
                        room_id=getattr(room, 'room_id', None),
                    )
        finally:
            busy.release()
        with _lock:
            _sync_room_action_timer_after_state_change(room)
        emit_turn_timer_update(room)
        broadcast_game_state(room)
        emit_pending_interaction_after_state_change(room, reason='forced_response')

    _start_socket_background_task(_worker)


def emit_or_resolve_pending_response(room, reason='emit'):
    _stamp_pending_interactions(room)
    pending_now = getattr(getattr(room, 'engine', None), 'pending_response', None)
    if isinstance(pending_now, dict):
        # GB-400：蓄势待发（导弹）必须在**所有**响应窗入口立即自动结算。
        # 此前自动打出只接在 emit_pending_interaction_after_state_change，
        # 而 play_card / resolve_choice / end_turn 等主路径直接调本函数——
        # 真实对局里导弹照样弹 5s 窗口而不是即时生效。
        if _fire_stand_ready_counters_now(room):
            broadcast_game_state(room)
            return emit_or_resolve_pending_response(room, reason=f'{reason}:stand_ready')
        # 反制窗口节奏（设计 2026-09-28，1v1/2v2 同口径）：有人可反制最长 5s，
        # 到点自动替未响应者「不反制」；2s 内到达的响应由 on_response 压到
        # 整 2s 再结算。forced_wait（无人可反制）是纯等待窗：不发响应请求，
        # 固定 2s 后直接结算。
        schedule_forced_response_resolution(room)
        if pending_now.get('forced_wait'):
            return 0
    sent = emit_pending_response_requests(room)
    if sent > 0 or not getattr(getattr(room, 'engine', None), 'pending_response', None):
        return sent
    if _auto_resolve_unreachable_pending_response(room, reason=reason):
        with _lock:
            _sync_room_action_timer_after_state_change(room)
        emit_turn_timer_update(room)
        broadcast_game_state(room)
        if getattr(room.engine, 'pending_response', None):
            emit_or_resolve_pending_response(room, reason=f'{reason}:chain')
        elif getattr(room.engine, 'pending_choice', None):
            emit_pending_choice_request(room)
        elif getattr(room.engine, 'pending_v2_ui', None):
            emit_room_v2_ui_request(room)
    return sent


def _fire_stand_ready_counters_for_engine(engine, mode='1v1', room_id=None):
    """蓄势待发的引擎级自动结算，房间与单人对局共用。

    GB-400：此前只有房间（多人/联机）路径会自动打出，单人（训练场/AI 对局）
    的 pending_response 从不触发——玩家手里的导弹永远只弹响应窗。"""
    pending = getattr(engine, 'pending_response', None) if engine is not None else None
    if not isinstance(pending, dict) or getattr(engine, 'game_over', False):
        return False
    try:
        if mode == '2v2':
            for entry in list(pending.get('counter_cards') or []):
                responder_id = int(entry.get('responder_id', -1))
                card_def = CARD_DEFS.get(str(entry.get('def_id', '') or ''))
                if card_def is None or 'stand_ready' not in (getattr(card_def, 'flags', set()) or set()):
                    continue
                responder = engine.players[responder_id] if 0 <= responder_id < len(engine.players) else None
                if responder is None:
                    continue
                instance_id = int(entry.get('instance_id', -1))
                hand_card = responder.find_hand_card(instance_id)
                if hand_card is None or not engine._can_pay_counter_card(responder_id, hand_card):
                    continue
                result = engine.handle_response(responder_id, instance_id)
                if isinstance(result, dict) and result.get('success'):
                    return True
                return False
        else:
            try:
                responder_id = 1 - int(pending.get('player_id', 0))
            except Exception:
                return False
            # _response_trigger_types_for_card 期待 dict 载荷（读 def_id 等），
            # 此前误传 CardInstance 导致 AttributeError 被吞、自动打出从未触发。
            played_card = pending.get('card') or {}
            for trigger_type in _response_trigger_types_for_card(engine, played_card):
                for counter_card in engine.get_counter_cards(responder_id, trigger_type):
                    card_def = counter_card.card_def
                    if 'stand_ready' not in (getattr(card_def, 'flags', set()) or set()):
                        continue
                    result = engine.handle_response(responder_id, counter_card.instance_id)
                    if isinstance(result, dict) and result.get('success'):
                        return True
                    return False
    except ActionWorkBudgetExceeded:
        raise
    except Exception as exc:
        admin_event('error', f'stand_ready_autofire_failed room={room_id or "?"}: {exc}', room_id=room_id)
    return False


def _settle_training_automatic_responses(engine):
    while _fire_stand_ready_counters_for_engine(engine):
        engine._consume_action_work(250)


def _fire_stand_ready_counters_now(room):
    engine = getattr(room, 'engine', None)
    if not isinstance(engine, GameEngine):
        return False
    return _fire_stand_ready_counters_for_engine(
        engine,
        mode=str(getattr(room, 'mode', '1v1') or '1v1'),
        room_id=getattr(room, 'room_id', None),
    )


def emit_pending_interaction_after_state_change(room, reason='state_change'):
    engine = getattr(room, 'engine', None)
    if engine is None or getattr(engine, 'game_over', False):
        return
    if getattr(engine, 'pending_response', None):
        # 蓄势待发的自动结算已并入 emit_or_resolve_pending_response，
        # 这里不再单独打一遍（避免双发 handle_response）。
        emit_or_resolve_pending_response(room, reason=reason)
        return
    if getattr(engine, 'pending_choice', None):
        emit_pending_choice_request(room)
        return
    if getattr(engine, 'pending_v2_ui', None):
        emit_room_v2_ui_request(room)


def emit_solo_response_request(sid, engine, pidx, played_card, payload=None):
    if not _ai_test_pending_is_human(sid, engine):
        schedule_ai_test_turn(sid)
        return
    if isinstance(payload, dict):
        socketio.emit('response_request', payload, room=sid)
        return
    opp_pidx = 1 - pidx
    trigger_types = _response_trigger_types_for_card(engine, played_card)
    counter_cards = []
    seen_instances = set()
    for tt in trigger_types:
        for counter_card in engine.get_counter_cards(opp_pidx, tt):
            key = getattr(counter_card, 'instance_id', None)
            if key in seen_instances:
                continue
            seen_instances.add(key)
            counter_cards.append(counter_card)
    socketio.emit('response_request', build_response_request_payload(
        engine,
        opp_pidx,
        played_card,
        pidx,
        counter_cards,
        (engine.pending_response or {}).get('target_player_id', opp_pidx),
    ), room=sid)


def _schedule_v2_ui_timeout(scope, engine, player_id, request_id, timeout_ms):
    try:
        timeout_ms = int(timeout_ms or 0)
    except Exception:
        timeout_ms = 0
    if timeout_ms <= 0 or not request_id or not scope:
        return
    timer_key = (scope[0], scope[1], request_id)
    if timer_key in v2_ui_timers:
        return

    def _timeout():
        with _lock:
            v2_ui_timers.pop(timer_key, None)
        if scope[0] == 'solo':
            sid = scope[1]
            action_lock = _solo_action_lock_for_sid(sid)
            if not action_lock.acquire(timeout=0.2):
                _schedule_v2_ui_timeout(scope, engine, player_id, request_id, 250)
                return
            try:
                with _lock:
                    is_current = solo_sessions.get(sid) is engine
                pending = getattr(engine, 'pending_v2_ui', None)
                if not is_current or not pending or str(pending.get('request_id')) != str(request_id):
                    return
                ok, outcome = _solo_safe_cpu_call(
                    sid,
                    'solo_v2_ui_timeout',
                    lambda: _solo_mutate_engine(
                        sid,
                        engine,
                        lambda: engine.handle_v2_ui_response(
                            player_id,
                            request_id,
                            {'button': 'cancel', 'values': {}},
                        ),
                        record_history=False,
                    ),
                    offload=False,
                )
                if not ok or not outcome:
                    if getattr(engine, 'pending_v2_ui', None):
                        _schedule_v2_ui_timeout(scope, engine, player_id, request_id, 250)
                    return
                result, _ = outcome
                send_solo_state(sid)
                if result.get('needs_v2_ui'):
                    emit_v2_ui_request_to_sid(sid, engine, ('solo', sid))
            finally:
                action_lock.release()
            return

        with _lock:
            pending = getattr(engine, 'pending_v2_ui', None)
            if not pending or str(pending.get('request_id')) != str(request_id):
                return
            result = engine.handle_v2_ui_response(player_id, request_id, {'button': 'cancel', 'values': {}})
            if scope[0] == 'room':
                room = rooms.get(scope[1])
                if room and room.engine is engine:
                    broadcast_game_state(room)
                    if result.get('needs_v2_ui'):
                        emit_room_v2_ui_request(room)

    timer = threading.Timer(timeout_ms / 1000.0, _timeout)
    timer.daemon = True
    v2_ui_timers[timer_key] = timer
    timer.start()


def _cancel_v2_ui_timeout(scope, request_id):
    if not scope or not request_id:
        return
    timer = v2_ui_timers.pop((scope[0], scope[1], request_id), None)
    if timer:
        timer.cancel()


def emit_v2_ui_request_to_sid(sid, engine, timeout_scope=None, room=None):
    pending = getattr(engine, 'pending_v2_ui', None)
    if not pending:
        return False
    request_id = pending.get('request_id')
    payload = {
        'request_id': request_id,
        'component': pending.get('component') or {},
        'card': pending.get('card'),
        'timeout_ms': pending.get('timeout_ms', 0),
        'player_id': pending.get('player_id'),
    }
    if room is not None:
        payload.update(room_event_context(room))
    socketio.emit('v2_ui_request', payload, room=sid)
    _schedule_v2_ui_timeout(timeout_scope, engine, pending.get('player_id'), request_id, pending.get('timeout_ms', 0))
    return True


def emit_room_v2_ui_request(room):
    pending = getattr(room.engine, 'pending_v2_ui', None)
    if not pending:
        return False
    pidx = pending.get('player_id')
    if isinstance(pidx, int) and 0 <= pidx < len(room.player_sids):
        target_sid = room.player_sids[pidx]
        if room_player_session_is_current(room, target_sid):
            return emit_v2_ui_request_to_sid(target_sid, room.engine, ('room', room.room_id), room=room)
    return False


def broadcast_spectate_state(room, *, action_lock_held=False):
    # Snapshot the shared battle once; project the selected seat for each viewer.
    frame = None
    for spid in list(room.spectators):
        if not room_spectator_session_is_current(room, spid):
            continue
        if frame is None:
            frame = _build_spectate_frame(room)
        send_spectate_state_to(
            room,
            spid,
            action_lock_held=action_lock_held,
            prebuilt_base=frame,
        )


def _defer_phelren_spectate_state(room, *, action_lock_held=False):
    if room is None or not getattr(room, 'ai_match', False):
        return False
    owner_sid = getattr(room, 'ai_owner_sid', None)
    meta = ai_test_sessions.get(owner_sid)
    native_unfinalized = _phelren_native_completion_unfinalized(meta)
    action_busy = bool(
        not action_lock_held
        and _phelren_room_action_busy(room)
    )
    if not native_unfinalized and not action_busy:
        return False
    if native_unfinalized and isinstance(meta, dict):
        meta['_phelren_refresh_after_completion'] = True
    # The broadcast worker is guard-aware and remains dirty until the engine is
    # stable, so spectators receive a complete state after finalization.
    broadcast_game_state(room)
    return True


def send_spectate_state_to(room, sid, *, action_lock_held=False, force_full_log=False, prebuilt_base=None):
    if not room_spectator_session_is_current(room, sid):
        return
    if _defer_phelren_spectate_state(
        room,
        action_lock_held=action_lock_held,
    ):
        return False
    perspective = players[sid].get('spectate_perspective', 0)
    if isinstance(prebuilt_base, dict):
        state = _project_spectate_frame(room, prebuilt_base, perspective)
    else:
        state = build_spectate_state(room, perspective=perspective)
    _slice_state_log_for_recipient(state, room.engine, f'spec:{sid}', force_full=force_full_log)
    state['your_id'] = -1
    state['spectating'] = True
    if room.engine.phase == 'game_over' or room.engine.game_over:
        state['match_summary'] = getattr(room, '_match_summary', None)
    state['room_chat_history'] = room_chat_history_for_sid(room, sid, spectator=True)
    for i, psid in enumerate(room.player_sids):
        state[f'player{i + 1}_name'] = room_player_nickname(room, psid, '?')
    socketio.emit('state_update', state, room=sid)
    return True


def redact_error_cards_from_player_payload(payload):
    if not isinstance(payload, dict):
        return payload
    for zone in ('hand', 'deck', 'discard', 'exile'):
        cards = payload.get(zone)
        if isinstance(cards, list):
            payload[zone] = [
                card for card in cards
                if not (isinstance(card, dict) and card.get('def_id') == ERROR_CARD_ID)
            ]
            payload[f'{zone}_count'] = len(payload[zone])
    return payload


def _build_spectate_frame(room):
    engine = room.engine
    base = engine.get_public_state(0)
    full_players = []
    for i, ps in enumerate(engine.players):
        if i >= len(room.player_sids):
            break
        psid = room.player_sids[i]
        pdata = ps.to_dict(include_private=True)
        redact_error_cards_from_player_payload(pdata)
        pdata['player_id'] = i
        pdata['name'] = room_player_nickname(room, psid, f'P{i + 1}')
        pdata['skin'] = player_skin_for_sid(psid, room)
        pdata['skin_look'] = player_skin_look_for_sid(psid, room)
        pdata['avatar_kind'] = player_avatar_kind_for_sid(psid, room)
        pdata['is_admin_player'] = player_is_admin(psid, room)
        pdata.update(player_special_fields(psid, room))
        full_players.append(pdata)
    base['spectate_players'] = full_players
    base['player_skin_looks'] = [player_skin_look_for_sid(psid, room) for psid in room.player_sids]
    base['player_avatar_kinds'] = [player_avatar_kind_for_sid(psid, room) for psid in room.player_sids]
    base['player_names'] = [p.get('name', f'P{i + 1}') for i, p in enumerate(full_players)]
    for i, pdata in enumerate(full_players):
        base[f'player{i + 1}_name'] = pdata.get('name', f'P{i + 1}')
    base['mode'] = room.mode
    base.update(room_match_payload(room))
    base['room_id'] = room.room_id
    base['match_key'] = room_match_key(room)
    base['spectator_count'] = room_spectator_count(room)
    base['spectator_players'] = room_spectator_players(room)
    base['room_chat_history'] = room_chat_history_for_sid(room, spectator=True)
    base.update(room_mod_payload(room))
    base.update(_room_disconnect_state_payload(room))
    if getattr(room, 'ai_match', False):
        base['ai_match'] = True
        base['ai_test'] = True
        base['ai_player_id'] = int(getattr(room, 'ai_player_id', 1))
        base['ai_policy_label'] = str(getattr(room, 'ai_policy_label', None) or 'Phelren V2.2')
    if getattr(engine, 'game_over', False) or getattr(engine, 'phase', None) == 'game_over':
        base['match_summary'] = getattr(room, '_match_summary', None)
    return base


def _project_spectate_frame(room, frame, perspective):
    return project_spectator_state(
        frame,
        frame['spectate_players'],
        perspective,
        mode=room.mode,
        special_fields=special_public_fields,
        get_teammate=getattr(room.engine, 'get_teammate', None),
        get_all_enemies=getattr(room.engine, 'get_all_enemies', None),
    )


def build_spectate_state(room, perspective=0):
    return _project_spectate_frame(room, _build_spectate_frame(room), perspective)


def _mark_disconnect_timeout_loss(room, player_index, nickname):
    e = room.engine
    if getattr(e, 'game_over', False):
        return False
    if player_index < 0 or player_index >= len(getattr(e, 'players', [])):
        return False
    # In 2v2 a player who was already dead may leave without blocking or
    # forfeiting the rest of the match. Alive players still use the normal
    # reconnect timeout path in every phase, including draft/setup.
    if getattr(room, 'mode', None) == '2v2' and _room_player_dead(room, player_index):
        return False
    if getattr(room, 'mode', None) == '2v2':
        if getattr(e, 'phase', None) in ('event_select', 'event_reveal', 'draft'):
            if not hasattr(room, 'disconnect_timeout_defeated'):
                room.disconnect_timeout_defeated = set()
            room.disconnect_timeout_defeated.add(int(player_index))
            _auto_complete_timed_out_pregame_player_locked(room, player_index)
            return False
        changed = _force_2v2_disconnect_death(room, player_index, nickname, '断线超时')
        if changed:
            if not hasattr(room, 'disconnect_timeout_defeated'):
                room.disconnect_timeout_defeated = set()
            room.disconnect_timeout_defeated.add(int(player_index))
        return bool(getattr(e, 'game_over', False)) if changed else False
    disconnected_teams = _room_timed_out_disconnected_teams(room)
    if len(disconnected_teams) >= 2:
        return _finish_room_by_health_tiebreak(room, '双方断线超时')
    return _finish_room_by_forfeit(room, player_index, nickname, '断线超时')


def reconnect_timeout(room_id, old_sid):
    global _next_room_id
    pending_emits = []
    terminal_room = None
    try:
        with _lock:
            if room_id not in rooms:
                return
            room = rooms[room_id]
            if old_sid not in room.disconnected_players:
                return
            if getattr(room, 'ai_match', False):
                reconnect_arrived = bool(
                    _phelren_reconnect_accept_reservation_locked(room, old_sid)
                )
                if reconnect_arrived:
                    retry = threading.Timer(
                        0.25,
                        reconnect_timeout,
                        args=[room_id, old_sid],
                    )
                    retry.daemon = True
                    room.reconnect_timers[old_sid] = retry
                    retry.start()
                    return
                if _phelren_room_mutation_pending(room):
                    now = time.time()
                    deadline = getattr(room, '_ai_mutation_cleanup_at', None)
                    if deadline is None:
                        deadline = now + 30.0
                        room._ai_mutation_cleanup_at = deadline
                    if now < deadline:
                        retry = threading.Timer(
                            0.5,
                            reconnect_timeout,
                            args=[room_id, old_sid],
                        )
                        retry.daemon = True
                        room.reconnect_timers[old_sid] = retry
                        retry.start()
                        return
                    # The AI operation stayed busy well past the human reconnect
                    # window with nobody left to rejoin. Remove the orphaned
                    # room instead of retrying forever.
                    if _drop_orphaned_ai_room_locked(room):
                        broadcast_lobby()
                        return
            dc_info = room.disconnected_players[old_sid]
            timed_out_timer = room.reconnect_timers.pop(old_sid, None)
            if timed_out_timer:
                timed_out_timer.cancel()
            was_pregame = (
                getattr(room.engine, 'phase', None) in ('event_select', 'event_reveal', 'draft')
                or bool(getattr(room, 'mod_draw_active', False))
            )
            ended = _mark_disconnect_timeout_loss(
                room,
                int(dc_info.get('player_index', -1)),
                dc_info.get('nickname', '?'),
            )
            if ended:
                terminal_room = room
            record_room_replay_action(room, 'disconnect_timeout', int(dc_info.get('player_index', -1)), {
                'nickname': dc_info.get('nickname', '?'),
                'game_over': ended,
                'disconnect_attempt': int(dc_info.get('disconnect_attempt', 1) or 1),
                'reconnect_timeout': int(_disconnect_info_timeout(dc_info)),
            })
            if room.mode == '2v2':
                pregame_timeout = was_pregame and not getattr(room.engine, 'game_over', False)
                if ended:
                    _cancel_room_reconnect_timers(room)
                    for other_sid in room.player_sids:
                        if room_player_session_is_current(room, other_sid):
                            pending_emits.append(('opponent_disconnected', {
                                'timeout': True,
                                'game_over': True,
                                **room_event_context(room),
                            }, other_sid, room))
                            pending_emits.append(('game_phase', {'phase': 'game_over'}, other_sid, room))
                else:
                    for other_sid in room.player_sids:
                        if room_player_session_is_current(room, other_sid):
                            pending_emits.append(('opponent_disconnected', {
                                'timeout': True,
                                'game_over': False,
                                'stay': True,
                                'player_defeated': True,
                                'opponent_nickname': dc_info.get('nickname', '?'),
                                **room_event_context(room),
                            }, other_sid, room))
                admin_event('game', f'room {room_id} disconnect timeout result: {dc_info.get("nickname", "?")}')
                if pregame_timeout:
                    if getattr(room, 'mod_draw_active', False):
                        _complete_mod_draw_locked(room)
                    else:
                        for pidx in range(len(room.player_sids)):
                            schedule_pregame_state(room, pidx, allow_sub_choice=True)
                        schedule_pregame_status_update(room)
                        if all(room.engine.player_ready[pidx] for pidx in range(len(room.player_sids))):
                            schedule_start_game(room)
                else:
                    pending_emits.append(('broadcast_game_state', room, None))
                pending_emits.append(('broadcast_lobby', None, None))
            else:
                _cancel_room_reconnect_timers(room)
                if ended:
                    for other_sid in room.player_sids:
                        if room_player_session_is_current(room, other_sid):
                            pending_emits.append(('opponent_disconnected', {
                                'timeout': True,
                                'game_over': True,
                                **room_event_context(room),
                            }, other_sid, room))
                            pending_emits.append(('game_phase', {'phase': 'game_over'}, other_sid, room))
                    admin_event('game', f'room {room_id} disconnect timeout result: {dc_info.get("nickname", "?")}')
                    pending_emits.append(('broadcast_game_state', room, None))
                for sid, p in players.items():
                    if p['status'] == 'reconnecting' and p['nickname'] == dc_info['nickname']:
                        p['status'] = 'lobby'
                        pending_emits.append(('reconnect_timeout', {}, sid))
    except Exception as exc:
        admin_event('error', f'reconnect_timeout error: {exc}')
    # Perform all emits outside the lock
    for emit_item in pending_emits:
        try:
            target_room = emit_item[3] if len(emit_item) > 3 else None
            target_sid = emit_item[2] if len(emit_item) > 2 else None
            if target_room is not None and target_sid is not None and not room_player_session_is_current(target_room, target_sid):
                continue
            if emit_item[0] == 'opponent_disconnected':
                socketio.emit('opponent_disconnected', emit_item[1], room=emit_item[2])
            elif emit_item[0] == 'game_phase':
                emit_room_game_phase(target_room, emit_item[2], emit_item[1].get('phase', 'game_over'))
            elif emit_item[0] == 'reconnect_timeout':
                socketio.emit('reconnect_timeout', emit_item[1], room=emit_item[2])
            elif emit_item[0] == 'broadcast_game_state':
                broadcast_game_state(emit_item[1])
            elif emit_item[0] == 'broadcast_lobby':
                broadcast_lobby()
        except Exception as exc:
            admin_event('error', f'reconnect_timeout emit error: {exc}')
    # Do not rely on a state broadcast to arm cleanup.  A timed-out Phelren
    # turn may still own the action lock, which is precisely the failure mode
    # that used to leave invisible game-over rooms behind.  Arm the timer only
    # after terminal notifications so a deliberately short cleanup interval
    # cannot suppress them.
    if terminal_room is not None:
        _schedule_game_over_cleanup(terminal_room)
    if not pending_emits:
        broadcast_lobby()


def both_disconnected_cleanup(room_id):
    global _next_room_id
    pending_emits = []
    try:
        with _lock:
            if room_id not in rooms:
                return
            room = rooms[room_id]
            _cancel_room_reconnect_timers(room)
            ended = _finish_room_by_health_tiebreak(room, '双方中途退出')
            if ended:
                record_room_replay_action(room, 'both_disconnected_result', None, {'game_over': True})
                admin_event('game', f'room {room_id} both disconnected: health tiebreak')
                pending_emits.append(('broadcast_game_state', room, None))
            if not any(psid in players for psid in room.player_sids) and not getattr(room, 'spectators', []):
                _cancel_game_over_cleanup_timer(room)
                rooms.pop(room_id, None)
    except Exception as exc:
        admin_event('error', f'both_disconnected_cleanup error: {exc}')
    for emit_item in pending_emits:
        try:
            if emit_item[0] == 'broadcast_game_state':
                broadcast_game_state(emit_item[1])
        except Exception as exc:
            admin_event('error', f'both_disconnected_cleanup emit error: {exc}')
    broadcast_lobby()


# Keep host dependencies late-bound so request-time configuration and patches are honored.
_site_shell_pages_ports = SiteShellPagesHttpPorts(
    is_beta_authenticated=lambda *args, **kwargs: is_beta_authenticated(*args, **kwargs),
    minigame_2048_enabled=lambda: MINIGAME_2048_ENABLED,
    gtn_static_version=lambda: GTN_STATIC_VERSION,
    gtn_instance_id=lambda: GTN_INSTANCE_ID,
    gtn_port=lambda: GTN_PORT,
    gtn_version=lambda: GTN_VERSION,
    changelog_version=lambda *args, **kwargs: changelog_version(*args, **kwargs),
    gtn_ai_public_entry_enabled=lambda: GTN_AI_PUBLIC_ENTRY_ENABLED,
    is_beta_instance=lambda *args, **kwargs: is_beta_instance(*args, **kwargs),
    current_account_user=lambda *args, **kwargs: _current_account_user(*args, **kwargs),
    public_skin_config=lambda *args, **kwargs: public_skin_config(*args, **kwargs),
    get_user_role_profile=lambda *args, **kwargs: get_user_role_profile(*args, **kwargs),
    db_available=lambda: DB_AVAILABLE,
    special_public_fields=lambda *args, **kwargs: special_public_fields(*args, **kwargs),
    reputation_public_payload=lambda *args, **kwargs: reputation_public_payload(*args, **kwargs),
    story_dev_tools_allowed=lambda *args, **kwargs: _story_dev_tools_allowed(*args, **kwargs),
    story_coop_allowed=lambda *args, **kwargs: _story_coop_allowed(*args, **kwargs),
)
install_site_shell_pages_api(app, ports=_site_shell_pages_ports)


def _story_dev_tools_allowed(user_id):
    if not STORY_DEV_TOOLS_ENABLED or not user_id:
        return False
    try:
        # 测试人员（tester）也可使用故事开发工具（2026-10-13）。
        return user_role_type(user_id) in {'admin', 'staff', 'tester'}
    except Exception as exc:
        app.logger.warning('failed to resolve story developer permission for user %s: %s', user_id, exc)
        return False


def _story_coop_allowed(user_id):
    # “协作故事实验”已移除；多人爬塔的 /api/coop-demo/* 权限独立，不受影响。
    return False


install_retired_story_coop_routes(
    app,
    require_account_json=lambda: _require_account_json(),
    json_error=lambda message, status=400, **extra: _json_error(message, status, **extra),
)


# Keep host dependencies late-bound so request-time configuration and patches are honored.
_story_presence_http_ports = StoryPresenceHttpPorts(
    STORY_PRESENCE_HEARTBEAT_SECONDS=lambda: STORY_PRESENCE_HEARTBEAT_SECONDS,
    answer_story_afk_check=lambda *args, **kwargs: _answer_story_afk_check(*args, **kwargs),
    build_admin_players=lambda *args, **kwargs: build_admin_players(*args, **kwargs),
    client_ip=lambda *args, **kwargs: _client_ip(*args, **kwargs),
    current_account_user=lambda *args, **kwargs: _current_account_user(*args, **kwargs),
    json_error=lambda *args, **kwargs: _json_error(*args, **kwargs),
    lock=lambda: _lock,
    rate_limiter=lambda *args, **kwargs: rate_limiter(*args, **kwargs),
    record_account_ip_event_async=lambda *args, **kwargs: record_account_ip_event_async(*args, **kwargs),
    story_afk_state=lambda *args, **kwargs: _story_afk_state(*args, **kwargs),
    touch_story_presence=lambda *args, **kwargs: _touch_story_presence(*args, **kwargs),
)
install_story_presence_routes(app, ports=_story_presence_http_ports)

def _current_story_run(user_id):
    return _story_run_with_compatibility(get_active_story_run(user_id))


def _story_run_with_compatibility(run):
    if run is None:
        return None
    payload = dict(run)
    stored_version = str(payload.get('content_version') or '')
    state = payload.get('state')
    state_content_version = (
        str(state.get('content_version') or '') if isinstance(state, dict) else ''
    )
    payload['compatible'] = (
        stored_version == STORY_CONTENT_VERSION
        and state_content_version == stored_version
    )
    payload['expected_content_version'] = STORY_CONTENT_VERSION
    return payload


def _sync_story_discoveries(user_id, run):
    if (
        not run
        or run.get('compatible') is False
        or not isinstance(run.get('state'), dict)
    ):
        return []
    # 开发人员模式的旅程不写图鉴/发现记录（永久数据）。
    if run['state'].get('dev_mode'):
        return []
    # 记录图鉴是 SQLite 写：留在主循环会在写锁竞争时 C 层阻塞整个 hub，
    # 挪进 tpool（纯函数，返回值不受影响）。
    try:
        discoveries = run_off_event_loop(
            collect_story_discoveries, run.get('state') or {},
        )
        return run_off_event_loop(
            record_story_discoveries, user_id, discoveries, run.get('id'),
        )
    except sqlite3.OperationalError as exc:
        if 'locked' not in str(exc).lower():
            raise
        app.logger.warning(
            'story discovery sync skipped because database is locked user=%s run=%s',
            user_id,
            run.get('id'),
        )
        return []


def _list_story_discoveries_without_blocking(user_id):
    # 名副其实的「不阻塞」：SQLite 读在 eventlet 主循环（绿色线程）里 C 层
    # 阻塞时不会让出协程，写锁竞争下整个 hub 会冻结数秒（2026-10-04 实测
    # 8 个故事旅程并行时 event loop lag 6137ms）。这里把读挪进 tpool。
    try:
        return run_off_event_loop(list_story_discoveries, user_id)
    except sqlite3.OperationalError as exc:
        if 'locked' not in str(exc).lower():
            raise
        app.logger.warning(
            'story discovery list skipped because database is locked user=%s',
            user_id,
        )
        return []


def _story_progress_without_blocking(user_id):
    try:
        return run_off_event_loop(get_story_progress, user_id)
    except sqlite3.OperationalError as exc:
        if 'locked' not in str(exc).lower():
            raise
        app.logger.warning(
            'story progress read skipped because database is locked user=%s',
            user_id,
        )
        from gtn.rules.story_progress import build_story_progress_payload

        return build_story_progress_payload()


install_story_live_routes(
    app,
    ports=StoryLiveHttpPorts(
        require_account_json=lambda: _require_account_json(),
        json_error=lambda message, status=400, **extra: _json_error(message, status, **extra),
        current_story_run=lambda user_id: _current_story_run(user_id),
        sync_story_discoveries=lambda user_id, run: _sync_story_discoveries(user_id, run),
        list_story_discoveries_without_blocking=lambda user_id: _list_story_discoveries_without_blocking(user_id),
        story_progress_without_blocking=lambda user_id: _story_progress_without_blocking(user_id),
        mark_story_discoveries_viewed=lambda user_id: mark_story_discoveries_viewed(user_id),
        get_run_off_event_loop=lambda: run_off_event_loop,
        story_local=lambda: story_local,
        feedback_is_staff=lambda user_id: feedback_is_staff(user_id),
    ),
)


_story_run_ports = SoloRunPorts(
    current_story_run=lambda user_id: _current_story_run(user_id),
    get_active_story_run=lambda user_id: get_active_story_run(user_id),
    run_with_compatibility=lambda run: _story_run_with_compatibility(run),
    story_character=lambda character_id: STORY_CHARACTERS.get(character_id),
    story_progress=lambda user_id: _story_progress_without_blocking(user_id),
    character_is_unlocked=lambda progress, character_id: story_character_is_unlocked(progress, character_id),
    journey_is_unlocked=lambda progress, character_id, difficulty, mode: story_journey_is_unlocked(
        progress, character_id, difficulty, mode,
    ),
    new_seed=lambda: secrets.token_hex(16),
    dev_tools_allowed=lambda user_id: _story_dev_tools_allowed(user_id),
    build_initial_state=lambda seed, character_id: build_initial_story_state(seed, character_id=character_id),
    content_version=lambda: STORY_CONTENT_VERSION,
    get_story_bank=lambda user_id: get_story_bank(user_id),
    get_set_story_bank=lambda: set_story_bank,
    create_story_run=lambda user_id, seed, version, state: create_story_run(user_id, seed, version, state),
    record_story_play=lambda user_id, character_id: record_story_play(user_id, character_id),
    sync_story_discoveries=lambda user_id, run: _sync_story_discoveries(user_id, run),
    list_story_discoveries=lambda user_id: _list_story_discoveries_without_blocking(user_id),
    get_story_run_action=lambda user_id, run_id, action_id: get_story_run_action(user_id, run_id, action_id),
    apply_story_action=lambda state, action_type, payload, seed: apply_story_action(state, action_type, payload, seed),
    commit_story_run_action=lambda user_id, run_id, version, action_id, action_type, payload, state: (
        commit_story_run_action(user_id, run_id, version, action_id, action_type, payload, state)
    ),
    get_run_off_event_loop=lambda: run_off_event_loop,
    get_logger=lambda: app.logger,
)
_story_run_http_ports = StoryRunHttpPorts(
    require_account_json=lambda: _require_account_json(),
    json_error=lambda message, status=400, **extra: _json_error(message, status, **extra),
    runs=SoloStoryRuns(_story_run_ports),
    get_story_action_error=lambda: StoryActionError,
    dev_tools_allowed=_story_run_ports.dev_tools_allowed,
    mark_story_afk_activity=lambda user_id, client_id: _mark_story_afk_activity(user_id, client_id),
    current_story_run=_story_run_ports.current_story_run,
    abandon_story_run=lambda user_id, run_id: abandon_story_run(user_id, run_id),
    list_story_discoveries=_story_run_ports.list_story_discoveries,
)
install_story_run_create_route(app, ports=_story_run_http_ports)


# 故事内容约 2.8MB、每次现建要 ~150ms（deepcopy 全部卡牌/敌人/事件），而它只跟内容版本、
# 静态资源版本和模组签名有关，与玩家无关。这里按版本缓存「序列化好的 JSON 字符串」，
# 并用 ETag 让浏览器复用（304 只回几十字节），冷构建则丢到线程池，别占事件循环。
_STORY_CONTENT_CACHE = {'key': None, 'json': '', 'etag': ''}


def _story_content_cached_json():
    try:
        reload_mod_card_defs()
    except Exception as exc:
        admin_event('error', f'failed to reload mod card defs for story content: {exc}')
    key = (STORY_CONTENT_VERSION, GTN_STATIC_VERSION, current_mods_signature())
    cached = _STORY_CONTENT_CACHE
    if cached.get('key') == key and cached.get('json'):
        return cached['json'], cached['etag']
    payload = story_content_payload(CARD_DEFS, asset_version=GTN_STATIC_VERSION)
    content_json = json.dumps(payload, ensure_ascii=False, separators=(',', ':'))
    etag = hashlib.sha256(content_json.encode('utf-8')).hexdigest()[:32]
    cached.update({'key': key, 'json': content_json, 'etag': etag})
    return content_json, etag


# Keep host dependencies late-bound so request-time configuration and patches are honored.
_story_content_http_ports = StoryContentHttpPorts(
    STORY_CONTENT_VERSION=lambda: STORY_CONTENT_VERSION,
    app=lambda: app,
    list_story_discoveries_without_blocking=lambda *args, **kwargs: _list_story_discoveries_without_blocking(*args, **kwargs),
    require_account_json=lambda *args, **kwargs: _require_account_json(*args, **kwargs),
    run_off_event_loop=lambda *args, **kwargs: run_off_event_loop(*args, **kwargs),
    story_content_cached_json=lambda *args, **kwargs: _story_content_cached_json(*args, **kwargs),
    story_progress_without_blocking=lambda *args, **kwargs: _story_progress_without_blocking(*args, **kwargs),
)
install_story_content_route(app, ports=_story_content_http_ports)

install_story_run_action_route(app, ports=_story_run_http_ports)
install_story_run_abandon_route(app, ports=_story_run_http_ports)


def _story_history_store():
    from gtn.storage import story_history

    return story_history


def _claim_story_clear_settlement_animation(conn, user_id, run_id):
    from gtn.application.story.story_score import claim_story_clear_settlement_animation

    return claim_story_clear_settlement_animation(conn, user_id, run_id)


install_story_history_routes(
    app,
    ports=StoryHistoryHttpPorts(
        require_account_json=lambda: _require_account_json(),
        json_error=lambda message, status=400, **extra: _json_error(message, status, **extra),
        get_db_connection=lambda: get_db_connection(),
        story_history=_story_history_store,
        claim_story_clear_settlement_animation=_claim_story_clear_settlement_animation,
    ),
)


install_story_run_reset_map_route(app, ports=_story_run_http_ports)


# Keep host dependencies late-bound so request-time configuration and patches are honored.
_card_exporter_ports = CardExporterHttpPorts(
    client_ip=lambda *args, **kwargs: _client_ip(*args, **kwargs),
    rate_limited=lambda *args, **kwargs: _rate_limited(*args, **kwargs),
    admin_event=lambda *args, **kwargs: admin_event(*args, **kwargs),
    bounded_credential_from_request=lambda *args, **kwargs: _bounded_credential_from_request(*args, **kwargs),
    card_exporter_password_hash=lambda: CARD_EXPORTER_PASSWORD_HASH,
    reload_mod_card_defs=lambda *args, **kwargs: reload_mod_card_defs(*args, **kwargs),
    get_card_mod_sources=lambda *args, **kwargs: get_card_mod_sources(*args, **kwargs),
    same_type_draw_probabilities=lambda *args, **kwargs: same_type_draw_probabilities(*args, **kwargs),
    card_defs=lambda: CARD_DEFS,
    fixed_same_type_draw_ratio=lambda *args, **kwargs: fixed_same_type_draw_ratio(*args, **kwargs),
    card_trigger_ready_turns=lambda *args, **kwargs: card_trigger_ready_turns(*args, **kwargs),
    card_text=lambda *args, **kwargs: card_text(*args, **kwargs),
    mod_display_order_key=lambda *args, **kwargs: mod_display_order_key(*args, **kwargs),
)
install_card_exporter_api(app, ports=_card_exporter_ports)


# Keep host dependencies late-bound so request-time configuration and patches are honored.
_beta_access_ports = BetaAccessHttpPorts(
    is_release_instance=lambda *args, **kwargs: is_release_instance(*args, **kwargs),
    gtn_beta_public_url=lambda: GTN_BETA_PUBLIC_URL,
    client_ip=lambda *args, **kwargs: _client_ip(*args, **kwargs),
    should_rate_limit_beta_login=lambda *args, **kwargs: should_rate_limit_beta_login(*args, **kwargs),
    admin_event=lambda *args, **kwargs: admin_event(*args, **kwargs),
    bounded_credential_from_request=lambda *args, **kwargs: _bounded_credential_from_request(*args, **kwargs),
    beta_access_key_hash=lambda: BETA_ACCESS_KEY_HASH,
    clear_beta_login_failures=lambda *args, **kwargs: clear_beta_login_failures(*args, **kwargs),
    record_beta_login_failure=lambda *args, **kwargs: record_beta_login_failure(*args, **kwargs),
    rate_limited=lambda *args, **kwargs: _rate_limited(*args, **kwargs),
    state_lock=lambda: _lock,
    ai_test_active_count_locked=lambda *args, **kwargs: _ai_test_active_count_locked(*args, **kwargs),
    gtn_ai_public_entry_enabled=lambda: GTN_AI_PUBLIC_ENTRY_ENABLED,
    gtn_ai_1v1_test_enabled=lambda: GTN_AI_1V1_TEST_ENABLED,
    gtn_ai_1v1_max_active=lambda: GTN_AI_1V1_MAX_ACTIVE,
)
install_beta_access_api(app, ports=_beta_access_ports)


# Keep host dependencies late-bound so request-time configuration and patches are honored.
_shell_assets_ports = ShellAssetsHttpPorts(
    get_mod_asset=lambda *args, **kwargs: get_mod_asset(*args, **kwargs),
    host_static_dir=lambda: os.path.dirname(os.path.abspath(__file__)),
)
install_shell_assets_api(app, ports=_shell_assets_ports)


# Keep host dependencies late-bound so request-time configuration and patches are honored.
_legacy_admin_pages_ports = LegacyAdminPagesHttpPorts(
    title_editor_actor=lambda *args, **kwargs: title_editor_actor(*args, **kwargs),
    gtn_static_version=lambda: GTN_STATIC_VERSION,
)
install_legacy_admin_pages_api(app, ports=_legacy_admin_pages_ports)


# Keep host dependencies late-bound so request-time configuration and patches are honored.
_feedback_page_ports = FeedbackPagePorts(
    current_account_user=lambda: _current_account_user(),
    feedback_is_staff=lambda user_id: feedback_is_staff(user_id),
    static_version=lambda: GTN_STATIC_VERSION,
    render_template=lambda template, **context: render_template(template, **context),
    redirect=lambda location: redirect(location),
)
install_feedback_pages(
    app,
    pages=_feedback_page_ports,
    db_available=lambda: DB_AVAILABLE,
    db_init_error=lambda: DB_INIT_ERROR,
    save_attachment=lambda user_id, data, *, declared_name: feedback_attachments.save_attachment(
        user_id, data, declared_name=declared_name,
    ),
    open_attachment_file=lambda token: feedback_attachments.open_attachment_file(token),
    public_feedback_error=lambda: public_feedback.PublicFeedbackError,
    admin_event=lambda kind, message: admin_event(kind, message),
    handling_authenticated=lambda: is_feedback_handling_authenticated(),
    handling_csrf_token=lambda: feedback_handling_csrf_token(),
    current_request=lambda: request,
    jsonify=lambda payload: jsonify(payload),
)


# ---------------------------------------------------------------- 爱发电赞助兑换

install_afdian_page(
    app,
    static_version=lambda: GTN_STATIC_VERSION,
    render_template=lambda: render_template,
)


# Keep host dependencies late-bound so request-time configuration and patches are honored.
_version_ports = VersionHttpPorts(
    gtn_static_version=lambda: GTN_STATIC_VERSION,
)
install_version_api(app, ports=_version_ports)


install_afdian_api(
    app,
    ports=AfdianHttpPorts(
        service=lambda: afdian_service,
        db_available=lambda: DB_AVAILABLE,
        db_unavailable_response=lambda: db_unavailable_response(),
        require_account_json=lambda: _require_account_json(),
        db_busy_response=lambda exc: _db_busy_response(exc),
        rate_limited=lambda key, bucket, *, limit, window: _rate_limited(key, bucket, limit=limit, window=window),
        json_error=lambda message, status: _json_error(message, status),
        current_request=lambda: request,
        jsonify=lambda: jsonify,
        log_exception=lambda message: app.logger.exception(message),
    ),
)


install_feedback_issue_page(
    app,
    pages=_feedback_page_ports,
    get_db_connection=lambda: get_db_connection(),
)


install_community_page(
    app,
    title_editor_actor=lambda: title_editor_actor(),
    static_version=lambda: GTN_STATIC_VERSION,
)


# Keep host dependencies late-bound so request-time configuration and patches are honored.
_admin_auth_ports = AdminAuthHttpPorts(
    is_admin_authenticated=lambda *args, **kwargs: is_admin_authenticated(*args, **kwargs),
    admin_csrf_token=lambda *args, **kwargs: admin_csrf_token(*args, **kwargs),
    admin_idle_timeout_seconds=lambda: ADMIN_IDLE_TIMEOUT_SECONDS,
    admin_max_session_seconds=lambda: ADMIN_MAX_SESSION_SECONDS,
    client_ip=lambda *args, **kwargs: _client_ip(*args, **kwargs),
    should_rate_limit_admin_login=lambda *args, **kwargs: should_rate_limit_admin_login(*args, **kwargs),
    admin_event=lambda *args, **kwargs: admin_event(*args, **kwargs),
    bounded_credential_from_request=lambda *args, **kwargs: _bounded_credential_from_request(*args, **kwargs),
    admin_password_hash=lambda: ADMIN_PASSWORD_HASH,
    clear_admin_login_failures=lambda *args, **kwargs: clear_admin_login_failures(*args, **kwargs),
    record_admin_login_failure=lambda *args, **kwargs: record_admin_login_failure(*args, **kwargs),
    clear_admin_session=lambda *args, **kwargs: _clear_admin_session(*args, **kwargs),
    is_admin_console_authenticated=lambda *args, **kwargs: is_admin_console_authenticated(*args, **kwargs),
    admin_console_csrf_token=lambda *args, **kwargs: admin_console_csrf_token(*args, **kwargs),
    admin_console_idle_timeout_seconds=lambda: ADMIN_CONSOLE_IDLE_TIMEOUT_SECONDS,
    admin_console_max_session_seconds=lambda: ADMIN_CONSOLE_MAX_SESSION_SECONDS,
    admin_console_password_hash=lambda: ADMIN_CONSOLE_PASSWORD_HASH,
    admin_console_csrf_valid=lambda *args, **kwargs: admin_console_csrf_valid(*args, **kwargs),
    clear_admin_console_session=lambda *args, **kwargs: _clear_admin_console_session(*args, **kwargs),
)
install_admin_auth_api(app, ports=_admin_auth_ports)


# Keep host dependencies late-bound so request-time configuration and patches are honored.
_feedback_handling_http_ports = FeedbackHandlingHttpPorts(
    db_available=lambda: DB_AVAILABLE,
    db_unavailable_response=lambda: db_unavailable_response(),
    admin_event=lambda *args, **kwargs: admin_event(*args, **kwargs),
    log_admin_api_timing=lambda *args, **kwargs: log_admin_api_timing(*args, **kwargs),
    validate_int=lambda *args, **kwargs: validate_int(*args, **kwargs),
    validate_str=lambda *args, **kwargs: validate_str(*args, **kwargs),
    json_error=lambda message, status: _json_error(message, status),
    run_off_event_loop=lambda *args, **kwargs: run_off_event_loop(*args, **kwargs),
    iso_now=lambda: iso_now(),
    get_db_connection=lambda: get_db_connection(),
    db_module=lambda: db_module,
    state_lock=lambda: _lock,
    players=lambda: players,
    socketio=lambda: socketio,
    admin_online_user_map=lambda: _admin_online_user_map(),
    valid_report_actions=lambda: VALID_REPORT_ACTIONS,
    valid_moderation_actions=lambda: VALID_MODERATION_ACTIONS,
    list_reports=lambda *args, **kwargs: list_reports(*args, **kwargs),
    get_report_detail=lambda *args, **kwargs: get_report_detail(*args, **kwargs),
    resolve_report_entry=lambda *args, **kwargs: resolve_report_entry(*args, **kwargs),
    apply_report_moderation_action=lambda *args, **kwargs: _apply_report_moderation_action(*args, **kwargs),
    list_admin_users=lambda *args, **kwargs: list_admin_users(*args, **kwargs),
    list_user_recent_ips=lambda *args, **kwargs: list_user_recent_ips(*args, **kwargs),
    admin_set_user_ban=lambda *args, **kwargs: admin_set_user_ban(*args, **kwargs),
    update_active_user_ban=lambda *args, **kwargs: update_active_user_ban(*args, **kwargs),
    get_user_ban_status=lambda *args, **kwargs: get_user_ban_status(*args, **kwargs),
    ban_error_payload=lambda *args, **kwargs: ban_error_payload(*args, **kwargs),
    broadcast_lobby=lambda *args, **kwargs: broadcast_lobby(*args, **kwargs),
    clear_leaderboard_cache=lambda *args, **kwargs: clear_leaderboard_cache(*args, **kwargs),
    online_sids_for_user=lambda *args, **kwargs: _online_sids_for_user(*args, **kwargs),
    get_admin_user_detail=lambda *args, **kwargs: get_admin_user_detail(*args, **kwargs),
    list_reputation_ledger_entries=lambda *args, **kwargs: list_reputation_ledger_entries(*args, **kwargs),
    update_user_warning=lambda *args, **kwargs: update_user_warning(*args, **kwargs),
    notify_user_warning_record=lambda *args, **kwargs: _notify_user_warning_record(*args, **kwargs),
    list_ip_bans=lambda *args, **kwargs: list_ip_bans(*args, **kwargs),
    set_ip_ban=lambda *args, **kwargs: set_ip_ban(*args, **kwargs),
    update_active_ip_ban=lambda *args, **kwargs: update_active_ip_ban(*args, **kwargs),
    clear_ip_ban_status_cache=lambda *args, **kwargs: _clear_ip_ban_status_cache(*args, **kwargs),
    remove_player_by_admin=lambda *args, **kwargs: remove_player_by_admin(*args, **kwargs),
    set_user_mute=lambda *args, **kwargs: set_user_mute(*args, **kwargs),
    clear_user_mute=lambda *args, **kwargs: clear_user_mute(*args, **kwargs),
    search_handling_matches=lambda *args, **kwargs: search_handling_matches(*args, **kwargs),
    list_active_moderation_records=lambda *args, **kwargs: list_active_moderation_records(*args, **kwargs),
)
install_feedback_handling_api(app, ports=_feedback_handling_http_ports)


# Keep host dependencies late-bound so request-time configuration and patches are honored.
_admin_ops_http_ports = AdminOpsHttpPorts(
    ADMIN_EVENTS=lambda: ADMIN_EVENTS,
    ADMIN_GAME_CHAT_CACHE=lambda: ADMIN_GAME_CHAT_CACHE,
    ADMIN_GAME_CHAT_VISIBLE_LIMIT=lambda: ADMIN_GAME_CHAT_VISIBLE_LIMIT,
    DB_AVAILABLE=lambda: DB_AVAILABLE,
    GTN_DRAIN_FILE=lambda: GTN_DRAIN_FILE,
    GTN_GIT_SHA=lambda: GTN_GIT_SHA,
    GTN_INSTANCE=lambda: GTN_INSTANCE,
    GTN_INSTANCE_ID=lambda: GTN_INSTANCE_ID,
    GTN_PORT=lambda: GTN_PORT,
    GTN_STATIC_VERSION=lambda: GTN_STATIC_VERSION,
    GTN_VERSION=lambda: GTN_VERSION,
    LAST_LOBBY_UPDATE_AT=lambda: LAST_LOBBY_UPDATE_AT,
    MATCH_HISTORY=lambda: MATCH_HISTORY,
    PHELREN_MAX_CONCURRENT_ACTIONS=lambda: PHELREN_MAX_CONCURRENT_ACTIONS,
    SERVER_STARTED_AT=lambda: SERVER_STARTED_AT,
    _current_account_user=lambda *args, **kwargs: _current_account_user(*args, **kwargs),
    _direct_request_is_loopback=lambda *args, **kwargs: _direct_request_is_loopback(*args, **kwargs),
    _force_player_death_ignoring_saves=lambda *args, **kwargs: _force_player_death_ignoring_saves(*args, **kwargs),
    _lock=lambda: _lock,
    _room_is_terminal=lambda *args, **kwargs: _room_is_terminal(*args, **kwargs),
    _solo_action_inflight_snapshot=lambda *args, **kwargs: _solo_action_inflight_snapshot(*args, **kwargs),
    admin_event=lambda *args, **kwargs: admin_event(*args, **kwargs),
    admin_game_chat_recent_locked=lambda *args, **kwargs: admin_game_chat_recent_locked(*args, **kwargs),
    admin_match_record=lambda *args, **kwargs: admin_match_record(*args, **kwargs),
    broadcast_game_state=lambda *args, **kwargs: broadcast_game_state(*args, **kwargs),
    broadcast_lobby=lambda *args, **kwargs: broadcast_lobby(*args, **kwargs),
    current_activity_snapshot=lambda *args, **kwargs: current_activity_snapshot(*args, **kwargs),
    feedback_is_staff=lambda *args, **kwargs: feedback_is_staff(*args, **kwargs),
    fill_room_draft_by_admin=lambda *args, **kwargs: fill_room_draft_by_admin(*args, **kwargs),
    get_admin_status_payload_cached=lambda *args, **kwargs: get_admin_status_payload_cached(*args, **kwargs),
    get_admin_status_payload_light=lambda *args, **kwargs: get_admin_status_payload_light(*args, **kwargs),
    get_db_connection=lambda *args, **kwargs: get_db_connection(*args, **kwargs),
    is_admin_authenticated=lambda *args, **kwargs: is_admin_authenticated(*args, **kwargs),
    is_admin_console_authenticated=lambda *args, **kwargs: is_admin_console_authenticated(*args, **kwargs),
    is_instance_draining=lambda *args, **kwargs: is_instance_draining(*args, **kwargs),
    iso_now=lambda *args, **kwargs: iso_now(*args, **kwargs),
    log_admin_api_timing=lambda *args, **kwargs: log_admin_api_timing(*args, **kwargs),
    loop_lag_health_payload=lambda *args, **kwargs: loop_lag_health_payload(*args, **kwargs),
    players=lambda: players,
    psutil=lambda: psutil,
    recent_suspicious_events=lambda *args, **kwargs: recent_suspicious_events(*args, **kwargs),
    remove_player_by_admin=lambda *args, **kwargs: remove_player_by_admin(*args, **kwargs),
    room_player_nickname=lambda *args, **kwargs: room_player_nickname(*args, **kwargs),
    rooms=lambda: rooms,
    send_admin_game_chat_message=lambda *args, **kwargs: send_admin_game_chat_message(*args, **kwargs),
    send_system_broadcast=lambda *args, **kwargs: send_system_broadcast(*args, **kwargs),
    set_instance_draining=lambda *args, **kwargs: set_instance_draining(*args, **kwargs),
    set_room_player_attr=lambda *args, **kwargs: set_room_player_attr(*args, **kwargs),
    socketio=lambda: socketio,
    validate_int=lambda *args, **kwargs: validate_int(*args, **kwargs),
)
install_admin_status_health_api(app, ports=_admin_ops_http_ports)


def _account_identity_key():
    configured = os.environ.get('GTN_ACCOUNT_LINK_HMAC_KEY')
    if configured:
        return configured.encode('utf-8')
    secret = app.secret_key
    if not secret:
        raise RuntimeError('account identity requires a configured signing secret')
    raw = secret if isinstance(secret, bytes) else str(secret).encode('utf-8')
    return hmac.new(raw, b'gtn-account-link-key-v1', hashlib.sha256).digest()


def _prepare_account_identity(user, source):
    key = _account_identity_key()
    cookie = str(request.cookies.get('gtn_device', ''))
    token, separator, signature = cookie.partition('.')
    expected = hmac.new(key, ('cookie:' + token).encode(), hashlib.sha256).hexdigest()
    if not separator or not re.fullmatch(r'[A-Za-z0-9_-]{43}', token) or not hmac.compare_digest(expected, signature):
        token = secrets.token_urlsafe(32)
        signature = hmac.new(key, ('cookie:' + token).encode(), hashlib.sha256).hexdigest()
    g.account_device_cookie = token + '.' + signature
    device_hash = hmac.new(key, ('device:' + token).encode(), hashlib.sha256).hexdigest()
    network_hash = ''
    try:
        address = ipaddress.ip_address(_client_ip())
        network = str(address) if address.version == 4 else str(ipaddress.ip_network(f'{address}/64', strict=False))
        network_hash = hmac.new(key, ('network:' + network).encode(), hashlib.sha256).hexdigest()
    except ValueError:
        pass
    online_user_ids = set()
    with _lock:
        for player in players.values():
            if player.get('is_registered_user') and player.get('user_id'):
                try:
                    online_user_ids.add(int(player['user_id']))
                except (TypeError, ValueError):
                    continue
    account_integrity.record_identity_event(
        user['id'],
        device_hash,
        network_hash,
        source=source,
        online_user_ids=sorted(online_user_ids),
    )


@app.after_request
def _attach_account_device_cookie(response):
    cookie = getattr(g, 'account_device_cookie', None)
    if cookie:
        response.set_cookie('gtn_device', cookie, max_age=365*86400, httponly=True,
                            secure=bool(request.is_secure or app.config.get('SESSION_COOKIE_SECURE')), samesite='Lax')
        response.headers['Cache-Control'] = 'private, no-store'
    return response


install_admin_health_full_api(app, ports=_admin_ops_http_ports)


install_changelog_api(
    app,
    db_available=lambda: DB_AVAILABLE,
    current_account_user=lambda: _current_account_user(),
    community_csrf_token=community_csrf_token,
    changelog_version=changelog_version,
    read_changelog_items=read_changelog_items,
)


@app.route('/api/report', methods=['POST'])
def api_report():
    if not DB_AVAILABLE:
        return db_unavailable_response()
    user_id, username, error_response = _require_account_json()
    if error_response:
        return error_response
    data = request.get_json(silent=True) or {}
    try:
        object_type = validate_str(data.get('object_type', ''), min_len=1, max_len=40, pattern=r'[A-Za-z0-9_.:\-]+', name='object_type')
        object_id = validate_str(data.get('object_id', ''), min_len=1, max_len=120, name='object_id')
        category = validate_str(data.get('category', ''), min_len=1, max_len=60, pattern=r'[A-Za-z0-9_.:\-]+', name='category')
        reason_text = validate_str(data.get('reason_text', ''), max_len=300, name='reason_text', truncate=True)
    except ValueError as exc:
        return _json_error(str(exc), 400)
    if object_type not in VALID_REPORT_OBJECT_TYPES:
        return _json_error('举报对象类型无效', 400)
    if not report_category_allowed(object_type, category):
        return _json_error('举报分类无效', 400)
    target_user_id, target_username = _report_target_user(data.get('target_user_id'), data.get('target_username', ''))
    risk_level = 0
    evidence = _collect_report_evidence(object_type, object_id, reporter_user_id=user_id)
    for item in evidence:
        if item.get('evidence_type') != 'chat_context':
            continue
        message = (item.get('data') or {}).get('message') or {}
        risk_level = max(risk_level, int(message.get('risk_level') or 0))
        if not target_user_id and message.get('sender_user_id'):
            target_user_id = message.get('sender_user_id')
        if not target_username and message.get('sender_name'):
            target_username = message.get('sender_name')
    report, error = create_report_entry(
        user_id,
        object_type,
        object_id,
        category,
        reason_text=reason_text,
        target_user_id=target_user_id,
        target_username=target_username,
        risk_level=risk_level,
        evidence=evidence,
    )
    if error:
        record_suspicious_event('report_rejected', error, user_id=user_id, ip=_client_ip(), severity='low', extra={
            'object_type': object_type,
            'object_id': object_id,
            'category': category,
        })
        return _json_error(error, 429 if '频繁' in error or '上限' in error or '重复' in error else 400)
    admin_event('report', f"{username} reported {object_type}:{object_id} category={category}", user_id=user_id)
    return jsonify({'success': True, 'report': report})


# Keep host dependencies late-bound so request-time configuration and patches are honored.
_account_integrity_http_ports = AccountIntegrityHttpPorts(
    db_available=lambda: DB_AVAILABLE,
    db_unavailable_response=lambda: db_unavailable_response(),
    require_account_json=lambda: _require_account_json(),
    require_staff_account_json=lambda: _require_staff_account_json(),
    rate_limiter=lambda key, *, limit, window: rate_limiter(key, limit=limit, window=window),
    rate_limit_response=lambda message, retry_after: _rate_limit_response(message, retry_after=retry_after),
    account_integrity=account_integrity,
    socketio=socketio,
    refresh_online_reputation=lambda: refresh_online_reputation(),
)
install_account_integrity_api(app, ports=_account_integrity_http_ports)


def _admin_online_user_map():
    online = {}
    for player in build_admin_players():
        nickname = player.get('nickname')
        if not nickname:
            continue
        online[str(nickname).lower()] = {
            'sid': player.get('sid'),
            'status': player.get('status', ''),
            'mode': player.get('mode', '1v1'),
            'room_id': player.get('room_id'),
            'spectating_room': player.get('spectating_room'),
            'ip': player.get('ip') or player.get('story_ip') or '',
            'story_online': bool(player.get('story_online')),
        }
    return online


# Keep host dependencies late-bound so request-time configuration and patches are honored.
_admin_stats_http_ports = AdminStatsHttpPorts(
    db_available=lambda: DB_AVAILABLE,
    db_unavailable_response=lambda: db_unavailable_response(),
    is_admin_authenticated=lambda: is_admin_authenticated(),
    admin_event=lambda *args, **kwargs: admin_event(*args, **kwargs),
    log_admin_api_timing=lambda *args, **kwargs: log_admin_api_timing(*args, **kwargs),
    validate_int=lambda *args, **kwargs: validate_int(*args, **kwargs),
    validate_str=lambda *args, **kwargs: validate_str(*args, **kwargs),
    json_error=lambda message, status: _json_error(message, status),
    run_off_event_loop=lambda *args, **kwargs: run_off_event_loop(*args, **kwargs),
    state_lock=lambda: _lock,
    admin_online_user_map=lambda: _admin_online_user_map(),
    base_card_ids=lambda: BASE_CARD_IDS,
    admin_player_display_name=lambda: ADMIN_PLAYER_DISPLAY_NAME,
    valid_report_actions=lambda: VALID_REPORT_ACTIONS,
    valid_moderation_actions=lambda: VALID_MODERATION_ACTIONS,
    card_defs=lambda: CARD_DEFS,
    default_retention_days=lambda: DEFAULT_RETENTION_DAYS,
    replay_cleanup_lock=lambda: _replay_cleanup_lock,
    game_engine=lambda: GameEngine,
    account_integrity=lambda: account_integrity,
    list_reports=lambda *args, **kwargs: list_reports(*args, **kwargs),
    get_report_detail=lambda *args, **kwargs: get_report_detail(*args, **kwargs),
    resolve_report_entry=lambda *args, **kwargs: resolve_report_entry(*args, **kwargs),
    apply_report_moderation_action=lambda *args, **kwargs: _apply_report_moderation_action(*args, **kwargs),
    list_admin_users=lambda *args, **kwargs: list_admin_users(*args, **kwargs),
    get_admin_user_detail=lambda *args, **kwargs: get_admin_user_detail(*args, **kwargs),
    get_user_by_id=lambda *args, **kwargs: get_user_by_id(*args, **kwargs),
    list_card_draft_stats=lambda *args, **kwargs: list_card_draft_stats(*args, **kwargs),
    list_opening_event_stats=lambda *args, **kwargs: list_opening_event_stats(*args, **kwargs),
    list_average_round_stats=lambda *args, **kwargs: list_average_round_stats(*args, **kwargs),
    rebuild_card_draft_win_stats_from_matches=lambda *args, **kwargs: rebuild_card_draft_win_stats_from_matches(*args, **kwargs),
    storage_summary=lambda *args, **kwargs: storage_summary(*args, **kwargs),
    cleanup_old_replays=lambda *args, **kwargs: cleanup_old_replays(*args, **kwargs),
    cleanup_orphan_replay_blobs=lambda *args, **kwargs: cleanup_orphan_replay_blobs(*args, **kwargs),
    checkpoint_db=lambda *args, **kwargs: checkpoint_db(*args, **kwargs),
    vacuum_db=lambda *args, **kwargs: vacuum_db(*args, **kwargs),
    list_repository_objects=lambda *args, **kwargs: list_repository_objects(*args, **kwargs),
    permanently_delete_repository_object=lambda *args, **kwargs: permanently_delete_repository_object(*args, **kwargs),
    cleanup_orphaned_community_uploads=lambda *args, **kwargs: cleanup_orphaned_community_uploads(*args, **kwargs),
    record_r2_failure=lambda *args, **kwargs: record_r2_failure(*args, **kwargs),
)
install_admin_stats_api(app, ports=_admin_stats_http_ports)


# Resolve the replay helpers and host policy when the request is handled.
install_replay_api(
    app,
    ports=ReplayHttpPorts(
        db_available=lambda: DB_AVAILABLE,
        db_unavailable_response=lambda: db_unavailable_response(),
        replay_api_allowed=lambda: replay_api_allowed(),
        replay_admin_context_requested=lambda: replay_admin_context_requested(),
        replay_item_visible_to_current_user=lambda item: replay_item_visible_to_current_user(item),
        normalize_replay_id=lambda replay_ref: normalize_replay_id(replay_ref),
        list_replays=lambda **kwargs: list_replays(**kwargs),
        get_replay=lambda replay_ref: get_replay(replay_ref),
        replay_timeline=lambda replay_id, *, offset, limit: replay_timeline(replay_id, offset=offset, limit=limit),
        replay_download_limit_response=lambda replay_id, *, item, admin_context: (
            _replay_download_rate_limit_response(replay_id, item=item, admin_context=admin_context)
        ),
        build_replay_download_off_loop=lambda replay_id: run_off_event_loop(build_replay_download_package, replay_id),
        admin_event=lambda kind, message: admin_event(kind, message),
    ),
)


# The legacy registry and guard also remain visible to host cleanup callers.
_admin_console_job_service = AdminJobs(
    jobs=_ADMIN_CONSOLE_JOBS,
    guard=_ADMIN_CONSOLE_JOBS_GUARD,
    ports=AdminJobPorts(
        wall_time=lambda: time.time(),
        perf_counter=lambda: time.perf_counter(),
        retention_seconds=lambda: ADMIN_CONSOLE_JOB_RETENTION_SECONDS,
        token_hex=lambda nbytes: secrets.token_hex(nbytes),
        start_background_task=lambda target, job_id: socketio.start_background_task(target, job_id),
        command_lock_for_session=lambda session_id: admin_console_command_lock_for_session(session_id),
        app_context=lambda: app.app_context(),
        execute_admin_command=lambda line, *, actor: execute_admin_command(line, actor=actor),
        redact_admin_command_line=lambda line: redact_admin_command_line(line),
        admin_event=lambda kind, message: admin_event(kind, message),
        report_exception=lambda: traceback.print_exc(),
    ),
)


install_admin_console_api(
    app,
    ports=AdminConsoleHttpPorts(
        execute_admin_command=lambda line, **kwargs: execute_admin_command(line, **kwargs),
        admin_completions=lambda line: admin_completions(line),
        admin_event=lambda kind, message: admin_event(kind, message),
        redact_admin_command_line=lambda line: redact_admin_command_line(line),
        admin_console_csrf_valid=lambda: admin_console_csrf_valid(),
        token_hex=lambda nbytes: secrets.token_hex(nbytes),
        client_ip=lambda: _client_ip(),
        rate_limiter=lambda key, *, limit, window: rate_limiter(key, limit=limit, window=window),
        admin_console_command_runs_in_background=lambda line: admin_console_command_runs_in_background(line),
        admin_console_command_lock=lambda: admin_console_command_lock(),
        jobs=_admin_console_job_service,
        perf_counter=lambda: time.perf_counter(),
        admin_console_completion_items=lambda line: admin_console_completion_items(line),
    ),
)


install_auth_api(
    app,
    ports=AuthHttpPorts(
        db_available=lambda: DB_AVAILABLE,
        db_unavailable_response=lambda: db_unavailable_response(),
        client_ip=lambda: _client_ip(),
        rate_limiter=lambda key, *, limit, window: rate_limiter(key, limit=limit, window=window),
        rate_limit_response=lambda message, *, retry_after=None: _rate_limit_response(
            message, retry_after=retry_after,
        ),
        record_suspicious_event=lambda *args, **kwargs: record_suspicious_event(*args, **kwargs),
        admin_event=lambda kind, message: admin_event(kind, message),
        count_ip_newbie_accounts=lambda ip: db_module.count_ip_newbie_accounts(ip),
        create_user=lambda username, password: create_user(username, password),
        verify_user=lambda username, password: verify_user(username, password),
        normalize_username_key=lambda raw: normalize_username_key(raw),
        should_rate_limit_auth_login=lambda identity: should_rate_limit_auth_login(identity),
        record_auth_login_failure=lambda identity: record_auth_login_failure(identity),
        clear_auth_login_failures=lambda identity: clear_auth_login_failures(identity),
        get_user_ban_status=lambda **kwargs: get_user_ban_status(**kwargs),
        ban_error_payload=lambda status, *, reason_key='reason': ban_error_payload(status, reason_key=reason_key),
        begin_user_online_session=lambda user_id: begin_user_online_session(user_id),
        record_user_ip_event=lambda *args, **kwargs: record_user_ip_event(*args, **kwargs),
        get_user_by_id=lambda user_id: get_user_by_id(user_id),
        set_account_session=lambda user: _set_account_session(user),
        current_account_user=lambda **kwargs: _current_account_user(**kwargs),
        clear_account_session=lambda: _clear_account_session(),
        prepare_account_identity=lambda user, source: _prepare_account_identity(user, source),
        auth_user_payload=lambda user: auth_user_payload(user),
        attach_remember_cookie=lambda response, user: _attach_remember_cookie(response, user),
        clear_remember_cookie=lambda response: _clear_remember_cookie(response),
        disconnect_account_sockets=lambda *args, **kwargs: _disconnect_account_sockets(*args, **kwargs),
        change_user_password=lambda user_id, old_password, new_password: change_user_password(
            user_id, old_password, new_password,
        ),
        change_username=lambda user_id, new_username: change_username(user_id, new_username),
        soft_delete_user=lambda user_id, password: soft_delete_user(user_id, password),
        update_user_skin=lambda user_id, skin: update_user_skin(user_id, skin),
        public_skin_config=lambda value: public_skin_config(value),
        broadcast_lobby=lambda: broadcast_lobby(),
        user_has_active_player_session=lambda user_id: _user_has_active_player_session(user_id),
        enqueue_user_last_seen=lambda user_id: enqueue_user_last_seen(user_id),
        auth_skin_save_last_at=lambda: AUTH_SKIN_SAVE_LAST_AT,
        players=lambda: players,
        lobby_lock=lambda: _lock,
    ),
)


# Resolve host account and database dependencies at request time.
install_rank_api(
    app,
    ports=RankHttpPorts(
        db_available=lambda: DB_AVAILABLE,
        db_unavailable_response=lambda: db_unavailable_response(),
        current_account_user=lambda: _current_account_user(),
        get_rank_season_settlement=lambda user_id: db_module.get_rank_season_settlement(user_id),
        claim_rank_season_settlement_animation=lambda user_id, month_key: (
            db_module.claim_rank_season_settlement_animation(user_id, month_key)
        ),
        rank_cards_payload=lambda user_id: db_module.rank_cards_payload(user_id),
        purchase_rank_card=lambda user_id, card_type: db_module.purchase_rank_card(user_id, card_type),
        use_rank_card=lambda user_id, card_type: db_module.use_rank_card(user_id, card_type),
        disarm_rank_card=lambda user_id, card_type: db_module.disarm_rank_card(user_id, card_type),
    ),
)


install_auth_session_api(
    app,
    ports=AuthSessionHttpPorts(
        db_available=lambda: DB_AVAILABLE,
        db_init_error=lambda: DB_INIT_ERROR,
        current_account_user=lambda **kwargs: _current_account_user(**kwargs),
        clear_account_session=lambda: _clear_account_session(),
        clear_remember_cookie=lambda response: _clear_remember_cookie(response),
        get_user_ban_status=lambda **kwargs: get_user_ban_status(**kwargs),
        ban_error_payload=lambda status, *, reason_key='reason': ban_error_payload(status, reason_key=reason_key),
        get_user_by_id=lambda user_id: get_user_by_id(user_id),
        set_account_session=lambda user: _set_account_session(user),
        prepare_account_identity=lambda user, source: _prepare_account_identity(user, source),
        auth_user_payload=lambda user: auth_user_payload(user),
        attach_remember_cookie=lambda response, user: _attach_remember_cookie(response, user),
        remember_cookie_name=lambda: REMEMBER_COOKIE_NAME,
    ),
)


install_account_progression_api(
    app,
    ports=AccountProgressionHttpPorts(
        db_available=lambda: DB_AVAILABLE,
        db_init_error=lambda: DB_INIT_ERROR,
        current_account_user=lambda: _current_account_user(),
        require_account_json=lambda: _require_account_json(),
        get_client_settings=lambda uid: get_client_settings(uid),
        save_client_settings=lambda uid, settings: save_client_settings(uid, settings),
        rate_limiter=lambda key, *, limit, window: rate_limiter(key, limit=limit, window=window),
        rate_limit_response=lambda message, *, retry_after=None: _rate_limit_response(
            message, retry_after=retry_after,
        ),
        json_error=lambda message, status=400, **extra: _json_error(message, status, **extra),
        admin_event=lambda kind, message: admin_event(kind, message),
        sqlite_operational_error=lambda: sqlite3.OperationalError,
        db_module=lambda: db_module,
        get_db_connection=lambda: get_db_connection(),
        leisure_ticket=lambda: leisure_ticket,
        card_skins=lambda: card_skins,
        battle_pass=lambda: battle_pass,
        get_user_title_center=lambda user_id: get_user_title_center(user_id),
        load_mod_unlock_state=lambda user_id: mod_unlocks.load_state(user_id),
        get_story_progress=lambda user_id: get_story_progress(user_id),
        story_characters=lambda: STORY_CHARACTERS,
    ),
)


install_thorn_dew_api(
    app,
    ports=ThornDewHttpPorts(
        db_available=lambda: DB_AVAILABLE,
        db_init_error=lambda: DB_INIT_ERROR,
        current_account_user=lambda: _current_account_user(),
        get_user_thorn_dew_center=lambda user_id: get_user_thorn_dew_center(user_id),
        convert_user_dew=lambda user_id, direction, amount: db_module.convert_user_dew(user_id, direction, amount),
        claim_user_daily_checkin=lambda user_id: claim_user_daily_checkin(user_id),
        get_user_by_id=lambda user_id: get_user_by_id(user_id),
        set_account_session=lambda user: _set_account_session(user),
        auth_user_payload=lambda user: auth_user_payload(user),
        admin_event=lambda kind, message: admin_event(kind, message),
    ),
)


install_battle_pass_api(
    app,
    ports=BattlePassHttpPorts(
        db_available=lambda: DB_AVAILABLE,
        db_init_error=lambda: DB_INIT_ERROR,
        current_account_user=lambda: _current_account_user(),
        get_db_connection=lambda: get_db_connection(),
        get_user_by_id=lambda user_id: get_user_by_id(user_id),
        set_account_session=lambda user: _set_account_session(user),
        auth_user_payload=lambda user: auth_user_payload(user),
        admin_event=lambda kind, message: admin_event(kind, message),
        battle_pass=lambda: battle_pass,
    ),
)


install_achievement_api(
    app,
    ports=AchievementHttpPorts(
        db_available=lambda: DB_AVAILABLE,
        db_init_error=lambda: DB_INIT_ERROR,
        current_account_user=lambda: _current_account_user(),
        get_user_achievement_center=lambda user_id, *, lang: get_user_achievement_center(
            user_id, lang=lang,
        ),
        get_user_thorn_dew_center=lambda user_id: get_user_thorn_dew_center(user_id),
        get_user_title_center=lambda user_id: get_user_title_center(user_id),
        admin_event=lambda kind, message: admin_event(kind, message),
        sqlite_operational_error=lambda: sqlite3.OperationalError,
    ),
)


install_title_api(
    app,
    ports=TitleHttpPorts(
        db_available=lambda: DB_AVAILABLE,
        db_init_error=lambda: DB_INIT_ERROR,
        current_account_user=lambda: _current_account_user(),
        get_user_by_id=lambda user_id: get_user_by_id(user_id),
        set_account_session=lambda user: _set_account_session(user),
        auth_user_payload=lambda user: auth_user_payload(user),
        refresh_online_user_titles=lambda user_id: refresh_online_user_titles(user_id),
        admin_event=lambda kind, message: admin_event(kind, message),
        set_user_equipped_titles=lambda user_id, title_ids: set_user_equipped_titles(user_id, title_ids),
        set_user_title_name_style=lambda user_id, title_id, segment_id: (
            set_user_title_name_style(user_id, title_id, segment_id)
        ),
        title_editor_actor=lambda **kwargs: title_editor_actor(**kwargs),
        title_editor_csrf_token=lambda: title_editor_csrf_token(),
        title_editor_csrf_valid=lambda: title_editor_csrf_valid(),
        rate_limiter=lambda key, *, limit, window: rate_limiter(key, limit=limit, window=window),
        get_title_editor_workspace=lambda user_id, *, history_limit: (
            get_title_editor_workspace(user_id, history_limit=history_limit)
        ),
        discard_title_editor_draft=lambda user_id, *, actor: discard_title_editor_draft(user_id, actor=actor),
        save_title_editor_draft=lambda user_id, revision_id, catalog: (
            save_title_editor_draft(user_id, revision_id, catalog)
        ),
        publish_title_editor_draft=lambda user_id, *, actor, message: (
            publish_title_editor_draft(user_id, actor=actor, message=message)
        ),
        rollback_title_catalog_revision=lambda user_id, revision_id, *, actor, message: (
            rollback_title_catalog_revision(user_id, revision_id, actor=actor, message=message)
        ),
        title_color_tokens=lambda: TITLE_COLOR_TOKENS,
        parse_title_style=lambda markup, *, fallback_color: parse_title_style(markup, fallback_color=fallback_color),
        title_style_plain_text=lambda style: title_style_plain_text(style),
        title_style_fallback_color=lambda style: title_style_fallback_color(style),
        title_style_json=lambda style: title_style_json(style),
    ),
)


install_community_api(
    app,
    db_available=lambda: DB_AVAILABLE,
    db_init_error=lambda: DB_INIT_ERROR,
    current_account_user=lambda: _current_account_user(),
    require_account_json=lambda: _require_account_json(),
    title_editor_actor=lambda: title_editor_actor(),
    community_csrf_token=community_csrf_token,
    community_csrf_valid=community_csrf_valid,
    community_ops_csrf_token=community_ops_csrf_token,
    community_ops_csrf_valid=community_ops_csrf_valid,
    rate_limiter=rate_limiter,
    client_ip=_client_ip,
)


install_title_shop_api(
    app,
    ports=TitleShopHttpPorts(
        db_available=lambda: DB_AVAILABLE,
        db_init_error=lambda: DB_INIT_ERROR,
        current_account_user=lambda: _current_account_user(),
        get_user_by_id=lambda user_id: get_user_by_id(user_id),
        set_account_session=lambda user: _set_account_session(user),
        auth_user_payload=lambda user: auth_user_payload(user),
        refresh_online_user_titles=lambda user_id: refresh_online_user_titles(user_id),
        admin_event=lambda kind, message: admin_event(kind, message),
        get_user_title_shop=lambda user_id: get_user_title_shop(user_id),
        refresh_user_title_shop=lambda user_id: refresh_user_title_shop(user_id),
        set_user_title_shop_locked=lambda user_id, locked: set_user_title_shop_locked(user_id, locked),
        purchase_user_title_shop_offer=lambda user_id, set_id, slot: purchase_user_title_shop_offer(user_id, set_id, slot),
    ),
)



install_cosmetics_api(
    app,
    db_available=lambda: DB_AVAILABLE,
    db_init_error=lambda: DB_INIT_ERROR,
    current_account_user=lambda: _current_account_user(),
    get_user_by_id=lambda user_id: get_user_by_id(user_id),
    set_account_session=lambda user: _set_account_session(user),
    auth_user_payload=lambda user: auth_user_payload(user),
    get_db_connection=lambda: get_db_connection(),
    public_skin_config=lambda value: public_skin_config(value),
    live_players_lock=lambda: _lock,
    live_player_items=lambda: players.items(),
    admin_event=lambda kind, message: admin_event(kind, message),
    player_skins=player_skins,
    eye_styles=eye_styles,
    mouth_styles=mouth_styles,
    backgrounds=backgrounds,
    get_card_skin_shop=lambda user_id: get_card_skin_shop(user_id),
    refresh_card_skin_shop=lambda user_id: refresh_card_skin_shop(user_id),
    purchase_card_skin_offer=lambda user_id, set_id, slot: purchase_card_skin_offer(user_id, set_id, slot),
    set_user_card_skin=lambda user_id, skin_id: set_user_card_skin(user_id, skin_id),
    card_skins=card_skins,
)


install_leaderboard_api(
    app,
    ports=LeaderboardHttpPorts(
        db_available=lambda: DB_AVAILABLE,
        db_init_error=lambda: DB_INIT_ERROR,
        current_account_user=lambda: _current_account_user(),
        list_leaderboard=lambda *, min_games, limit, scope: list_leaderboard(
            min_games=min_games, limit=limit, scope=scope,
        ),
        get_leaderboard_rank=lambda user_id, *, min_games, scope: get_leaderboard_rank(
            user_id, min_games=min_games, scope=scope,
        ),
        cache_seconds=lambda: _LEADERBOARD_CACHE_SECONDS,
        cache=lambda: _LEADERBOARD_CACHE,
        self_rank_cache=lambda: _LEADERBOARD_SELF_RANK_CACHE,
        cache_lock=lambda: _LEADERBOARD_CACHE_LOCK,
        perf_counter=lambda: time.perf_counter(),
        wall_clock=lambda: time.time(),
        admin_event=lambda kind, message: admin_event(kind, message),
        db_slow_log=lambda context, elapsed, detail: db_slow_log(context, elapsed, detail),
    ),
)


def _db_busy_response(exc):
    admin_event('db', f'database busy: {exc}')
    return jsonify({'success': False, 'error': '数据库正忙，请稍后再试'}), 503


install_social_api(
    app,
    ports=SocialPorts(
        db_available=lambda: DB_AVAILABLE,
        db_unavailable_response=lambda: db_unavailable_response(),
        require_account_json=lambda: _require_account_json(),
        db_busy_response=lambda exc: _db_busy_response(exc),
        db_slow_log=lambda context, elapsed, detail: db_slow_log(context, elapsed, detail),
        perf_counter=lambda: time.perf_counter(),
        list_friends_off_loop=lambda user_id, mark_read: run_off_event_loop(list_friends, user_id, mark_read),
        mark_friend_notifications_read_for_user=lambda user_id: mark_friend_notifications_read_for_user(user_id),
        social_unread_counts_cached=lambda user_id: _social_unread_counts_cached(user_id),
        add_friend_request=lambda user_id, identifier: add_friend_request(user_id, identifier),
        respond_friend_request=lambda user_id, request_id, action: respond_friend_request(user_id, request_id, action),
        remove_friend=lambda user_id, friend_id: remove_friend(user_id, friend_id),
        pop_social_notify_user_ids=lambda result: _pop_social_notify_user_ids(result),
        emit_dm_update_for_user=lambda user_id: _emit_dm_update_for_user(user_id),
        update_user_social_settings=lambda user_id, settings: update_user_social_settings(user_id, settings),
        state_lock=lambda: _lock,
        players=lambda: players,
        get_user_by_id=lambda user_id: get_user_by_id(user_id),
        auth_user_payload=lambda user: auth_user_payload(user),
    ),
)


install_keybindings_api(
    app,
    ports=KeybindingsHttpPorts(
        db_available=lambda: DB_AVAILABLE,
        db_unavailable_response=lambda: db_unavailable_response(),
        require_account_json=lambda: _require_account_json(),
        get_user_keybindings=lambda user_id: get_user_keybindings(user_id),
        update_user_keybindings=lambda user_id, payload, expected_revision: update_user_keybindings(
            user_id, payload, expected_revision,
        ),
        get_user_by_id=lambda user_id: get_user_by_id(user_id),
        auth_user_payload=lambda user: auth_user_payload(user),
        db_busy_response=lambda exc: _db_busy_response(exc),
    ),
)


# Resolve account, moderation, replay and storage helpers at request time.
install_legacy_feedback_api(
    app,
    ports=LegacyFeedbackPorts(
        db_available=lambda: DB_AVAILABLE,
        db_unavailable_response=lambda: db_unavailable_response(),
        require_account_json=lambda: _require_account_json(),
        db_busy_response=lambda exc: _db_busy_response(exc),
        feedback_is_staff=lambda user_id: feedback_is_staff(user_id),
        feedback_unread_count=lambda user_id: feedback_unread_count(user_id),
        list_feedback_threads=lambda user_id, *, staff_view, status, limit: list_feedback_threads(
            user_id, staff_view=staff_view, status=status, limit=limit,
        ),
        get_feedback_messages=lambda user_id, thread_id, *, mark_read, limit: get_feedback_messages(
            user_id, thread_id, mark_read=mark_read, limit=limit,
        ),
        is_user_muted_db=lambda user_id: is_user_muted_db(user_id),
        parse_mute_until=lambda value: datetime.fromisoformat(value),
        utc_now=lambda: datetime.now(timezone.utc),
        muted_error_payload=lambda remaining, **kwargs: muted_error_payload(remaining, **kwargs),
        chat_exempt_from_user_id=lambda user_id: _chat_exempt_from_user_id(user_id),
        rate_limiter=lambda key, *, limit, window: rate_limiter(key, limit=limit, window=window),
        normalize_replay_id=lambda raw: normalize_replay_id(raw),
        replay_visible_to_user=lambda replay_id, user_id, user: replay_visible_to_user(replay_id, user_id, user),
        validate_chat_text_for_sender=lambda raw, *, exempt: _validate_chat_text_for_sender(raw, exempt=exempt),
        record_chat_violation=lambda key, level, *, user_id, username, source: record_chat_violation(
            key, level, user_id=user_id, username=username, source=source,
        ),
        chat_violation_mute_seconds=lambda: CHAT_VIOLATION_MUTE_SECONDS,
        set_user_mute=lambda user_id, user, seconds, reason, by: set_user_mute(user_id, user, seconds, reason, by),
        admin_event=lambda kind, message, **kwargs: admin_event(kind, message, **kwargs),
        send_feedback_message=lambda user_id, text, **kwargs: send_feedback_message(user_id, text, **kwargs),
        format_replay_id=lambda replay_id: format_replay_id(replay_id),
        normalize_message=lambda text: normalize_message(text),
        hold_replay=lambda replay_id, *, days, reason, created_by: hold_replay(
            replay_id, days=days, reason=reason, created_by=created_by,
        ),
        update_feedback_status=lambda user_id, thread_id, status: update_feedback_status(user_id, thread_id, status),
    ),
)


# Resolve host dependencies when called, including the shared service error type.
install_public_feedback_api(
    app,
    ports=PublicFeedbackPorts(
        feedback=lambda: public_feedback,
        db_available=lambda: DB_AVAILABLE,
        db_unavailable_response=lambda: db_unavailable_response(),
        db_busy_response=lambda exc: _db_busy_response(exc),
        current_account_user=lambda: _current_account_user(),
        require_account_json=lambda: _require_account_json(),
        require_staff_account_json=lambda: _require_staff_account_json(),
        feedback_is_staff=lambda user_id: feedback_is_staff(user_id),
        current_public_game_version=lambda: current_public_game_version(),
        public_feedback_mute_error=lambda user_id, *, message: _public_feedback_mute_error(user_id, message=message),
        chat_exempt_from_user_id=lambda user_id: _chat_exempt_from_user_id(user_id),
        rate_limiter=lambda key, *, limit, window: rate_limiter(key, limit=limit, window=window),
        validate_public_feedback_content=lambda user_id, user, text, *, maximum, label, allow_newlines: (
            _validate_public_feedback_content(
                user_id, user, text, maximum=maximum, label=label, allow_newlines=allow_newlines,
            )
        ),
        normalize_replay_id=lambda replay_id: normalize_replay_id(replay_id),
        replay_visible_to_user=lambda replay_id, user_id, user: replay_visible_to_user(replay_id, user_id, user),
        public_feedback_max_attachments=lambda: public_feedback_max_attachments(),
        attach_to_issue=lambda attachment_id, issue_id: feedback_attachments.attach_to_issue(attachment_id, issue_id),
        hold_replay=lambda replay_id, *, days, reason, created_by: (
            hold_replay(replay_id, days=days, reason=reason, created_by=created_by)
        ),
        admin_event=lambda kind, message, *, user_id: admin_event(kind, message, user_id=user_id),
        public_feedback_error_response=lambda exc: _public_feedback_error_response(exc),
    ),
)


install_social_dm_api(
    app,
    ports=SocialDmPorts(
        db_available=lambda: DB_AVAILABLE,
        db_unavailable_response=lambda: db_unavailable_response(),
        require_account_json=lambda: _require_account_json(),
        db_busy_response=lambda exc: _db_busy_response(exc),
        db_slow_log=lambda context, elapsed, detail: db_slow_log(context, elapsed, detail),
        perf_counter=lambda: time.perf_counter(),
        monotonic=lambda: time.monotonic(),
        dm_threads_cache=lambda: SOCIAL_DM_THREADS_CACHE,
        list_dm_threads=lambda user_id, *, limit: list_dm_threads(user_id, limit=limit),
        get_dm_messages=lambda user_id, thread_id, *, mark_read, limit: get_dm_messages(
            user_id, thread_id, mark_read=mark_read, limit=limit,
        ),
        send_dm_message=lambda user_id, **kwargs: send_dm_message(user_id, **kwargs),
        emit_dm_update_for_user=lambda user_id: _emit_dm_update_for_user(user_id),
        is_user_muted_db=lambda user_id: is_user_muted_db(user_id),
        parse_mute_until=lambda value: datetime.fromisoformat(value),
        utc_now=lambda: datetime.now(timezone.utc),
        muted_error_payload=lambda remaining, **kwargs: muted_error_payload(remaining, **kwargs),
        chat_exempt_from_user_id=lambda user_id: _chat_exempt_from_user_id(user_id),
        rate_limiter=lambda key, *, limit, window: rate_limiter(key, limit=limit, window=window),
        chat_rate_limit=lambda: CHAT_RATE_LIMIT,
        chat_rate_window_seconds=lambda: CHAT_RATE_WINDOW_SECONDS,
        validate_chat_text_for_sender=lambda text, *, exempt: _validate_chat_text_for_sender(text, exempt=exempt),
        normalize_message=lambda text: normalize_message(text),
        record_chat_violation=lambda key, level, *, user_id, username, source: record_chat_violation(
            key, level, user_id=user_id, username=username, source=source,
        ),
        chat_violation_mute_seconds=lambda: CHAT_VIOLATION_MUTE_SECONDS,
        set_user_mute=lambda user_id, username, seconds, reason, actor: set_user_mute(
            user_id, username, seconds, reason, actor,
        ),
        admin_event=lambda kind, message: admin_event(kind, message),
    ),
)


# Keep host dependencies late-bound so request-time configuration and patches are honored.
_content_http_ports = ContentHttpPorts(
    ALL_MOD_SHARED_CARD_IDS=lambda: ALL_MOD_SHARED_CARD_IDS,
    CARD_DEFS=lambda: CARD_DEFS,
    COMMUNITY_CARD_SOURCES=lambda: COMMUNITY_CARD_SOURCES,
    DESIGN_LOCKED_MOD_FILENAMES=lambda: DESIGN_LOCKED_MOD_FILENAMES,
    DESIGN_LOCKED_MOD_REASON=lambda: DESIGN_LOCKED_MOD_REASON,
    GameEngine=lambda: GameEngine,
    R2ConfigError=lambda: R2ConfigError,
    REQUIRED_CARD_TYPES=lambda: REQUIRED_CARD_TYPES,
    VANILLA_MOD_FILENAME=lambda: VANILLA_MOD_FILENAME,
    _client_ip=lambda *args, **kwargs: _client_ip(*args, **kwargs),
    _community_source_hash=lambda *args, **kwargs: _community_source_hash(*args, **kwargs),
    _current_account_can_manage_all_community_mods=lambda *args, **kwargs: _current_account_can_manage_all_community_mods(*args, **kwargs),
    _current_account_identity=lambda *args, **kwargs: _current_account_identity(*args, **kwargs),
    _json_error=lambda *args, **kwargs: _json_error(*args, **kwargs),
    _public_data_cache_get=lambda *args, **kwargs: _public_data_cache_get(*args, **kwargs),
    _public_data_cache_put=lambda *args, **kwargs: _public_data_cache_put(*args, **kwargs),
    _public_data_disable_key=lambda *args, **kwargs: _public_data_disable_key(*args, **kwargs),
    _public_data_query_key=lambda *args, **kwargs: _public_data_query_key(*args, **kwargs),
    _rate_limited=lambda *args, **kwargs: _rate_limited(*args, **kwargs),
    _require_account_json=lambda *args, **kwargs: _require_account_json(*args, **kwargs),
    _require_staff_account_json=lambda *args, **kwargs: _require_staff_account_json(*args, **kwargs),
    active_content_disables=lambda *args, **kwargs: active_content_disables(*args, **kwargs),
    admin_event=lambda *args, **kwargs: admin_event(*args, **kwargs),
    app=lambda: app,
    build_mod_loadout=lambda *args, **kwargs: build_mod_loadout(*args, **kwargs),
    card_text=lambda *args, **kwargs: card_text(*args, **kwargs),
    card_trigger_ready_turns=lambda *args, **kwargs: card_trigger_ready_turns(*args, **kwargs),
    create_presigned_mod_upload=lambda *args, **kwargs: create_presigned_mod_upload(*args, **kwargs),
    current_mods_signature=lambda *args, **kwargs: current_mods_signature(*args, **kwargs),
    delete_community_mod=lambda: delete_community_mod,
    disabled_entertainment_mod_filenames=lambda *args, **kwargs: disabled_entertainment_mod_filenames(*args, **kwargs),
    ensure_community_font_subset=lambda *args, **kwargs: ensure_community_font_subset(*args, **kwargs),
    event_text=lambda *args, **kwargs: event_text(*args, **kwargs),
    eventlet=lambda: eventlet,
    fixed_same_type_draw_ratio=lambda *args, **kwargs: fixed_same_type_draw_ratio(*args, **kwargs),
    get_all_mod_shared_card_memberships=lambda *args, **kwargs: get_all_mod_shared_card_memberships(*args, **kwargs),
    get_card_mod_sources=lambda *args, **kwargs: get_card_mod_sources(*args, **kwargs),
    get_community_index=lambda: get_community_index,
    hidden_disabled_entertainment_card_ids=lambda *args, **kwargs: hidden_disabled_entertainment_card_ids(*args, **kwargs),
    host_file=lambda: __file__,
    load_all_mods=lambda *args, **kwargs: load_all_mods(*args, **kwargs),
    mod_category=lambda *args, **kwargs: mod_category(*args, **kwargs),
    rate_limiter=lambda *args, **kwargs: rate_limiter(*args, **kwargs),
    record_r2_failure=lambda *args, **kwargs: record_r2_failure(*args, **kwargs),
    register_community_mod=lambda: register_community_mod,
    reload_mod_card_defs=lambda *args, **kwargs: reload_mod_card_defs(*args, **kwargs),
    resolve_community_loadout=lambda *args, **kwargs: resolve_community_loadout(*args, **kwargs),
    run_off_event_loop=lambda *args, **kwargs: run_off_event_loop(*args, **kwargs),
    same_type_draw_probabilities=lambda *args, **kwargs: same_type_draw_probabilities(*args, **kwargs),
    v2_opening_event_payload=lambda *args, **kwargs: v2_opening_event_payload(*args, **kwargs),
    v2_registry_payload=lambda *args, **kwargs: v2_registry_payload(*args, **kwargs),
    validate_community_mod_url=lambda: validate_community_mod_url,
)
install_content_api(app, ports=_content_http_ports)


install_admin_roster_api(app, ports=_admin_ops_http_ports)


def send_admin_game_chat_message(raw_text):
    text = normalize_chat_text(raw_text, exempt=True)[:500]
    if not text.strip():
        return None, 'empty message'
    payload = console_chat_payload(text)
    now = time.time()
    with _lock:
        append_lobby_chat_locked(payload, now, beta_mode=False)
        append_lobby_chat_locked(payload, now, beta_mode=True)
        append_admin_game_chat_locked(payload, now, scope='console')
        lobby_history_payloads = lobby_chat_history_payloads_locked(LOBBY_CHAT_VISIBLE_LIMIT)
        recipients = [(sid, p.get('status')) for sid, p in players.items()]
    if DB_AVAILABLE:
        for beta_mode in (False, True):
            try:
                record_chat_message(
                    f'lobby:{_lobby_chat_scope_key(beta_mode)}',
                    'console',
                    None,
                    payload.get('nickname', '控制台'),
                    payload.get('text', ''),
                    json.dumps({**payload, 'type': 'chat', 'beta_mode': bool(beta_mode)}, ensure_ascii=False),
                    0,
                    hidden=False,
                )
            except Exception as exc:
                admin_event('error', f'failed to persist console lobby chat: {exc}')
    sent = 0
    for sid, status in recipients:
        if status == 'lobby':
            continue
        socketio.emit('chat', payload, room=sid)
        sent += 1
    emit_lobby_chat_history_payloads(lobby_history_payloads)
    admin_event('admin', f'game chat: {text}')
    return {'sent': sent, 'text': text}, None


install_admin_room_actions_api(app, ports=_admin_ops_http_ports)


def fill_room_draft_by_admin(room_id):
    with _lock:
        if room_id not in rooms:
            return False, 'room not found'
        room = rooms[room_id]
        e = room.engine
        if e.phase not in ('draft', 'event_select', 'event_reveal'):
            return False, f'cannot fill draft during phase {e.phase}'
        filled = 0
        while e.phase == 'draft':
            made_progress = False
            for pidx in range(2):
                target_count = e.draft_target_count(pidx) if hasattr(e, 'draft_target_count') else DECK_SIZE
                if len(e.draft_picks[pidx]) < target_count:
                    options = e.draft_options[pidx]
                    if options:
                        pick = options[0]
                        e.draft_pick(pidx, pick.def_id)
                        filled += 1
                        made_progress = True
            if not made_progress:
                break
        if e.phase == 'event_select':
            for pidx in range(2):
                options = e.opening_event_options[pidx]
                if options and options[0]:
                    e.select_opening_event(pidx, options[0]['id'])
            start_game(room)
        return True, {'filled': filled, 'phase': e.phase}


install_admin_room_set_api(app, ports=_admin_ops_http_ports)


@socketio.on('connect')
def on_connect():
    started = time.perf_counter()
    sid = request.sid
    ok = True
    try:
        ensure_event_loop_watchdog_started()
        ensure_lobby_idle_cleanup_started()
        ensure_pending_interaction_watchdog_started()
        ensure_room_timer_worker_started()
        ip = _client_ip()
        if (
            not rate_limiter('socket:connect:server', limit=SOCKET_CONNECT_SERVER_LIMIT, window=60)
            or not rate_limiter(f'connect-ip:{ip}', limit=30, window=60)
        ):
            ok = False
            record_suspicious_event('connect_rate', 'Socket connect rate limited', sid=sid, ip=ip, severity='high')
            socketio.server.disconnect(sid)
            return
        if DB_AVAILABLE:
            try:
                ip_status = _get_ip_ban_status_cached(ip)
            except Exception as exc:
                admin_event('error', f'socket ip ban check failed: {exc}')
                ip_status = {'banned': False}
            if ip_status.get('banned'):
                ok = False
                record_suspicious_event('connect_ip_banned', 'banned IP tried to connect', sid=sid, ip=ip, severity='high')
                socketio.server.disconnect(sid)
                return
        join_room(sid)
    finally:
        elapsed_ms = (time.perf_counter() - started) * 1000
        record_socket_action('connect', elapsed_ms, sid=sid, room_id=None, ok=ok)
        if elapsed_ms >= _SOCKET_ACTION_SLOW_MS:
            admin_event('perf', f'socket_event event=connect elapsed_ms={elapsed_ms:.1f} sid={sid} ok={ok}')
            print(f'socket_event event=connect elapsed_ms={elapsed_ms:.1f} sid={sid} ok={ok}', flush=True)


@socketio.on('minigame_presence')
def on_minigame_presence(data=None):
    """休闲花园小游戏的在线状态（Round 110 / 用户第九节）。

    * 小游戏白名单来自 minigame_registry，以后加小游戏不用改这里；
    * 只标状态，不参与登录接管：后台的小游戏标签页不能把正在对局的人改回可邀请；
    * 权限用 **服务端会话 + 角色表** 判定，客户端自报的角色无效；
    * 断线时走正常 disconnect 清理，不会为了支持离线游玩伪造在线。
    """

    sid = request.sid
    payload = data if isinstance(data, dict) else {}
    game_key = str(payload.get('game') or '').strip()[:32]
    # 小游戏注册表是唯一的事实来源：登记过就认，没登记过一律拒绝。
    # 以后加小游戏只要在 minigame_registry.MINIGAMES 里加一行，presence / 邀请自动支持。
    if not minigame_registry.is_minigame(game_key):
        _security_illegal(sid, 'minigame_presence', '未知小游戏', emit_error=False, severity='low')
        return
    user_id = session.get('user_id')
    username = str(session.get('username') or '')
    if not user_id:
        emit('server_error', {'message': '请先登录', 'reason': 'minigame_login_required'})
        return
    if not MINIGAME_2048_ENABLED:
        emit('server_error', {'message': '小游戏暂不可用', 'reason': 'minigame_disabled'})
        return
    try:
        allowed = minigame_2048_service.can_access_minigame(user_id, username)
    except Exception as exc:
        admin_event('error', f'2048 presence permission check failed: {exc}')
        allowed = False
    if not allowed:
        emit('server_error', {'message': '小游戏暂时不可用，请稍后再试',
                              'reason': 'minigame_denied'})
        return
    changed = False
    blocked_reason = ''
    with _lock:
        player = players.get(sid)
        if player is None:
            return
        status = player.get('status')
        if status == 'lobby':
            player['status'] = 'minigame'
            player['minigame'] = game_key
            player['minigame_since'] = time.time()
            changed = True
        elif status == 'minigame':
            player['minigame'] = game_key
            player['minigame_since'] = time.time()
        else:
            # 正式对局 / 观战 / 重连中优先：小游戏标签页不许改写这些状态
            blocked_reason = 'minigame_lower_priority'
    if blocked_reason:
        emit('server_error', {
            'message': '当前状态优先于小游戏（对局 / 观战 / 重连中），小游戏状态未生效',
            'reason': blocked_reason,
        })
        return
    # 休闲花园门票（设计 2026-09-26）：免费时段直通；否则必须有 10 分钟活动会话。
    if user_id and not leisure_ticket.is_free_entry_now():
        try:
            leisure_ticket.resume_play_session(user_id)
            with get_db_connection() as conn:
                remaining = leisure_ticket.session_remaining_seconds(conn, user_id)
        except Exception as exc:
            admin_event('error', f'leisure session check failed: {exc}')
            remaining = None
        if remaining is None or remaining <= 0:
            emit('server_error', {
                'message': '休闲花园需要门票：请先使用门票进入',
                'reason': 'leisure_ticket_required',
            })
            return
    emit('minigame_status', {'ok': True, 'game': game_key, 'status': 'minigame'})
    # 小游戏和大厅共用同一条聊天：进入时补推一次历史，否则打开时聊天是空的
    # （大厅玩家的历史随 lobby_update 下发，小游戏玩家不在那份名单里）。
    with _lock:
        player = players.get(sid)
        chat_scope_beta = bool((player or {}).get('beta_mode', False))
        chat_history_payload = _lobby_chat_history_payload_locked(LOBBY_CHAT_VISIBLE_LIMIT, chat_scope_beta)
    emit('lobby_chat_history', chat_history_payload)
    if changed:
        broadcast_lobby()


@socketio.on('minigame_leave')
def on_minigame_leave(data=None):
    """离开小游戏（页面内返回大厅时）：状态回到大厅并按需要广播。"""

    sid = request.sid
    user_id = session.get('user_id')
    changed = False
    with _lock:
        player = players.get(sid)
        if player and player.get('status') == 'minigame':
            player['status'] = 'lobby'
            player.pop('minigame', None)
            player.pop('minigame_since', None)
            changed = True
    if changed:
        broadcast_lobby()
    # 休闲花园门票：离开页面暂停 10 分钟会话倒计时（重连恢复）。
    if user_id:
        try:
            leisure_ticket.pause_play_session(user_id)
        except Exception as exc:
            admin_event('error', f'leisure session pause failed: {exc}')


@socketio.on('latency_ping')
def on_latency_ping(data=None):
    sid = request.sid
    if not rate_limiter(f'socket:sid:{sid}:latency_ping', limit=120, window=60):
        _security_record('latency_ping_rate', 'latency ping rate limited', sid=sid, severity='low')
        return
    if data is not None and not isinstance(data, dict):
        _security_illegal(sid, 'latency_ping', '参数格式错误', emit_error=False, severity='low')
        return
    safe_t = None
    try:
        safe_t = validate_int((data or {}).get('t'), default=None, minimum=0, maximum=10**16, name='t') if (data or {}).get('t') is not None else None
    except ValueError:
        safe_t = None
    emit('latency_pong', build_latency_pong(safe_t, now=time.time))


@socketio.on('latency_report')
def on_latency_report(data=None):
    sid = request.sid
    if not rate_limiter(f'socket:sid:{sid}:latency_report', limit=60, window=60):
        _security_record('latency_report_rate', 'latency report rate limited', sid=sid, severity='low')
        return
    if data is not None and not isinstance(data, dict):
        _security_illegal(sid, 'latency_report', '参数格式错误', emit_error=False, severity='low')
        return
    data = data or {}
    try:
        rtt_ms = validate_int(data.get('rtt_ms'), default=0, minimum=0, maximum=60000, name='rtt_ms')
        transport = validate_str(data.get('transport', ''), max_len=32, pattern=r'[A-Za-z0-9_.:\-]*', name='transport')
    except ValueError as exc:
        _security_illegal(sid, 'latency_report', str(exc), emit_error=False, severity='low')
        return
    record_socket_latency(sid, rtt_ms, transport)


@socketio.on('afk_check_response')
def on_afk_check_response(data=None):
    data = socket_guard('afk_check_response', data, require_player=True, allow_empty=False, emit_error=False)
    if data is None:
        return
    sid = request.sid
    request_id = str(data.get('id') or '')
    try:
        hold_ms = int(data.get('hold_ms') or 0)
    except Exception:
        hold_ms = 0
    now = time.time()
    result_payload = None
    passed = False
    nickname = '?'
    with _lock:
        pending = PENDING_AFK_CHECKS.get(sid)
        player = players.get(sid)
        nickname = (player or {}).get('nickname', '?')
        if not pending or pending.get('id') != request_id:
            result_payload = {'success': False, 'retry': False, 'message': '挂机检测已失效'}
        elif now > float(pending.get('expires_at') or 0):
            PENDING_AFK_CHECKS.pop(sid, None)
            result_payload = {'success': False, 'retry': False, 'message': '挂机检测已超时'}
        else:
            min_ms = int(pending.get('min_ms') or AFK_CHECK_HOLD_MIN_MS)
            max_ms = int(pending.get('max_ms') or AFK_CHECK_HOLD_MAX_MS)
            if hold_ms < min_ms:
                result_payload = {'success': False, 'retry': True, 'message': '按得太短了，请重试'}
            elif hold_ms > max_ms:
                result_payload = {'success': False, 'retry': True, 'message': '按得太久了，请重试'}
            else:
                PENDING_AFK_CHECKS.pop(sid, None)
                if _player_uses_automatic_afk_check(player):
                    player['last_lobby_activity_at'] = now
                    player['next_lobby_afk_check_at'] = now + random.uniform(
                        max(60, AFK_AUTO_MIN_SECONDS),
                        max(max(60, AFK_AUTO_MIN_SECONDS), AFK_AUTO_MAX_SECONDS),
                    )
                result_payload = {'success': True, 'message': '挂机检测已通过'}
                passed = True
    emit('afk_check_result', result_payload or {'success': False, 'retry': False, 'message': '挂机检测失败'})


@socketio.on('afk_activity')
def on_afk_activity(data=None):
    sid = request.sid
    if data is not None and not isinstance(data, dict):
        return
    if not rate_limiter(f'afk-activity:{sid}', limit=12, window=60):
        return
    with _lock:
        mark_afk_activity(sid)


@socketio.on('skin_look')
def on_skin_look(data=None):
    sid = request.sid
    # A reconnect may make the browser's cosmetic pointer stream arrive just
    # before login has rebuilt ``players[sid]``.  That race is harmless and
    # must not be counted as an authentication violation.
    data = socket_guard('skin_look', data, require_player=False, emit_error=False)
    if data is None:
        return
    look = normalize_skin_look(data)
    targets = set()
    payload = None
    with _lock:
        player = players.get(sid)
        if not player:
            return
        player['skin_look'] = look
        room_id = player.get('room_id')
        if room_id is None or room_id not in rooms:
            return
        room = rooms[room_id]
        pidx = room.player_index(sid)
        if pidx < 0:
            return
        payload = {'player_id': pidx, 'look': look}
        targets = {tsid for tsid in room.player_sids if tsid in players}
        targets.update(tsid for tsid in getattr(room, 'spectators', []) if tsid in players)
    for target_sid in targets:
        socketio.emit('skin_look_update', payload, room=target_sid)


@socketio.on('draft_reroll')
@measure_socket_action('draft_reroll')
def on_draft_reroll(data=None):
    sid = request.sid
    data = socket_guard('draft_reroll', data, require_player=True, allow_empty=True)
    if data is None:
        return
    if _handle_ai_test_draft_reroll(sid):
        return
    pending_state = None
    pending_status_targets = None
    reject_message = None
    try:
        with _lock:
            if sid not in players:
                return
            player = players[sid]
            room_id = player.get('room_id')
            if room_id is None or room_id not in rooms:
                return
            room = rooms[room_id]
            pidx = room.player_index(sid)
            if pidx < 0:
                return
            engine = room.engine
            ai_decision = capture_room_ai_training_decision(room, pidx, 'draft_reroll', {})
            result = engine.draft_reroll(pidx)
            success = bool(result.get('success')) if isinstance(result, dict) else bool(result)
            if success:
                record_room_replay_action(room, 'draft_reroll', pidx, {}, ai_decision=ai_decision)
                pending_state = (room, pidx)
                pending_status_targets = (
                    room,
                    [pi for pi in range(len(room.player_sids)) if pi != pidx],
                )
            else:
                reject_message = '无法刷新：当前不是选牌阶段或刷新次数已用完'
    except Exception as e:
        import traceback
        traceback.print_exc()
        return
    if pending_state:
        send_pregame_state(pending_state[0], pending_state[1])
    if pending_status_targets:
        send_pregame_status_update(pending_status_targets[0], targets=pending_status_targets[1])
    if reject_message:
        emit('server_error', {'message': reject_message})


_APP_SESSION_SOCKET_PORTS = AppSessionSocketPorts(
    ADMIN_NICKNAME_RESERVED_REASON=lambda: ADMIN_NICKNAME_RESERVED_REASON,
    AFK_AUTO_MAX_SECONDS=lambda: AFK_AUTO_MAX_SECONDS,
    AFK_AUTO_MIN_SECONDS=lambda: AFK_AUTO_MIN_SECONDS,
    DB_AVAILABLE=lambda: DB_AVAILABLE,
    DEFAULT_PUBLIC_SKIN=lambda: DEFAULT_PUBLIC_SKIN,
    DEFAULT_SKIN_LOOK=lambda: DEFAULT_SKIN_LOOK,
    DUEL_INVITE_MODES=lambda: DUEL_INVITE_MODES,
    GTN_INSTANCE_ID=lambda: GTN_INSTANCE_ID,
    GTN_PORT=lambda: GTN_PORT,
    GameRoom=lambda: GameRoom,
    MOD_DRAW_MATCH_MODES=lambda: MOD_DRAW_MATCH_MODES,
    RANKED_MATCH_MODES=lambda: RANKED_MATCH_MODES,
    _ROOM_PORTS=lambda: _ROOM_PORTS,
    _abort_casual_room_to_lobby_locked=lambda: _abort_casual_room_to_lobby_locked,
    _ai_test_match_key=lambda: _ai_test_match_key,
    _b36_bump_next_room_id=lambda: _b36_bump_next_room_id,
    _begin_reality_ban_locked=lambda: _begin_reality_ban_locked,
    _can_take_over_online_session=lambda: _can_take_over_online_session,
    _cancel_game_over_cleanup_timer=lambda: _cancel_game_over_cleanup_timer,
    _cancel_room_reconnect_timers=lambda: _cancel_room_reconnect_timers,
    _client_ip=lambda: _client_ip,
    _complete_mod_draw_locked=lambda: _complete_mod_draw_locked,
    _current_account_user=lambda: _current_account_user,
    _drop_solo_session_locked=lambda: _drop_solo_session_locked,
    _emit_mod_settings_result=lambda: _emit_mod_settings_result,
    _fancy_start_match=lambda: _fancy_start_match,
    _find_disconnected_sid_for_player=lambda: _find_disconnected_sid_for_player,
    _finish_room_by_forfeit=lambda: _finish_room_by_forfeit,
    _finish_room_by_health_tiebreak=lambda: _finish_room_by_health_tiebreak,
    _force_2v2_disconnect_death=lambda: _force_2v2_disconnect_death,
    _force_abandon_ai_test_session=lambda: _force_abandon_ai_test_session,
    _handle_leave_spectate_internal=lambda: _handle_leave_spectate_internal,
    _lock=lambda: _lock,
    _mod_settings_result_payload=lambda: _mod_settings_result_payload,
    _next_room_id=lambda: _next_room_id,
    _normalize_mod_settings_client_revision=lambda: _normalize_mod_settings_client_revision,
    _ordered_start_match=lambda: _ordered_start_match,
    _phelren_native_completion_pending=lambda: _phelren_native_completion_pending,
    _phelren_reconnect_accept_reservation_locked=lambda: _phelren_reconnect_accept_reservation_locked,
    _phelren_room_action_busy=lambda: _phelren_room_action_busy,
    _phelren_room_mutation_pending=lambda: _phelren_room_mutation_pending,
    _phelren_room_native_completion_pending=lambda: _phelren_room_native_completion_pending,
    _preserve_ai_test_session_for_reconnect_locked=lambda: _preserve_ai_test_session_for_reconnect_locked,
    _rank_match_block_message=lambda: _rank_match_block_message,
    _rank_match_block_reason=lambda: _rank_match_block_reason,
    _rekey_ai_test_session_locked=lambda: _rekey_ai_test_session_locked,
    _resolve_disconnect_blockers=lambda: _resolve_disconnect_blockers,
    _room_disconnected_teams=lambda: _room_disconnected_teams,
    _room_is_terminal=lambda: _room_is_terminal,
    _room_player_dead=lambda: _room_player_dead,
    _room_team_for_player=lambda: _room_team_for_player,
    _same_login_identity=lambda: _same_login_identity,
    _security_illegal=lambda: _security_illegal,
    _security_record=lambda: _security_record,
    _take_over_online_session_locked=lambda: _take_over_online_session_locked,
    _try_acquire_solo_action=lambda: _try_acquire_solo_action,
    account_integrity=lambda: account_integrity,
    admin_event=lambda: admin_event,
    ai_test_sessions=lambda: ai_test_sessions,
    ai_test_starting=lambda: ai_test_starting,
    app=lambda: app,
    apply_mod_loadout_to_player=lambda: apply_mod_loadout_to_player,
    apply_v2_loadout_to_engine=lambda: apply_v2_loadout_to_engine,
    auth_user_payload=lambda: auth_user_payload,
    ban_error_payload=lambda: ban_error_payload,
    broadcast_game_state=lambda: broadcast_game_state,
    broadcast_lobby=lambda: broadcast_lobby,
    build_casual_mode_loadout=lambda: build_casual_mode_loadout,
    build_mod_loadout=lambda: build_mod_loadout,
    capture_room_match_loadout=lambda: capture_room_match_loadout,
    casual_shared_mod_profile=lambda: casual_shared_mod_profile,
    casual_shared_mod_signature=lambda: casual_shared_mod_signature,
    check_nickname_risk=lambda: check_nickname_risk,
    clear_pending_match_invites_for_sids_locked=lambda: clear_pending_match_invites_for_sids_locked,
    drain_reject_payload=lambda: drain_reject_payload,
    emit=lambda: emit,
    emit_match_start_failed=lambda: emit_match_start_failed,
    emit_mod_mismatch=lambda: emit_mod_mismatch,
    emit_pending_interaction_after_state_change=lambda: emit_pending_interaction_after_state_change,
    emit_pending_response_requests=lambda: emit_pending_response_requests,
    emit_rematch_state=lambda: emit_rematch_state,
    emit_room_game_phase=lambda: emit_room_game_phase,
    ensure_valid_disabled_mods=lambda: ensure_valid_disabled_mods,
    find_reconnect_candidate_locked=lambda: find_reconnect_candidate_locked,
    get_special_account_profile=lambda: get_special_account_profile,
    get_special_player_profile=lambda: get_special_player_profile,
    get_user_ban_status=lambda: get_user_ban_status,
    get_user_by_username=lambda: get_user_by_username,
    gr_preview_payload_for_sids=lambda: gr_preview_payload_for_sids,
    has_mod_loadout_payload=lambda: has_mod_loadout_payload,
    has_reconnect_candidate_locked=lambda: has_reconnect_candidate_locked,
    instance_payload=lambda: instance_payload,
    invite_special_modes=lambda: invite_special_modes,
    invites=lambda: invites,
    is_beta_authenticated=lambda: is_beta_authenticated,
    is_beta_instance=lambda: is_beta_instance,
    is_instance_draining=lambda: is_instance_draining,
    is_release_instance=lambda: is_release_instance,
    is_reserved_special_nickname=lambda: is_reserved_special_nickname,
    join_room=lambda: join_room,
    leisure_ticket=lambda: leisure_ticket,
    load_all_mods=lambda: load_all_mods,
    mark_player_session_last_seen_locked=lambda: mark_player_session_last_seen_locked,
    measure_socket_action=lambda: measure_socket_action,
    minigame_2048_player_declines_invites=lambda: minigame_2048_player_declines_invites,
    mod_unlock_required_for_match_mode=lambda: mod_unlock_required_for_match_mode,
    mod_unlocks=lambda: mod_unlocks,
    normalize_disabled_mods_with_default=lambda: normalize_disabled_mods_with_default,
    normalize_pvp_match_mode=lambda: normalize_pvp_match_mode,
    normalize_skin_look=lambda: normalize_skin_look,
    normalize_username_key=lambda: normalize_username_key,
    pending_team_matches=lambda: pending_team_matches,
    player_accepts_game_invites=lambda: player_accepts_game_invites,
    player_is_admin_inviter=lambda: player_is_admin_inviter,
    player_is_lobby_match_available=lambda: player_is_lobby_match_available,
    player_loadout_hash=lambda: player_loadout_hash,
    player_match_mode=lambda: player_match_mode,
    player_mod_match_payload=lambda: player_mod_match_payload,
    player_mod_preference_payload=lambda: player_mod_preference_payload,
    player_mod_unlock_state=lambda: player_mod_unlock_state,
    players=lambda: players,
    public_skin_config=lambda: public_skin_config,
    pvp_match_mode_parts=lambda: pvp_match_mode_parts,
    ranked_match_eligibility=lambda: ranked_match_eligibility,
    rate_limiter=lambda: rate_limiter,
    reconnect_timeout=lambda: reconnect_timeout,
    record_account_game_entry_async=lambda: record_account_game_entry_async,
    record_room_replay_action=lambda: record_room_replay_action,
    record_room_replay_keyframe=lambda: record_room_replay_keyframe,
    reject_new_match_if_draining=lambda: reject_new_match_if_draining,
    request=lambda: request,
    resolve_community_loadout=lambda: resolve_community_loadout,
    resolve_disabled_mods_payload=lambda: resolve_disabled_mods_payload,
    resolve_mod_loadout_payload=lambda: resolve_mod_loadout_payload,
    resolve_pending_invite_for_sid=lambda: resolve_pending_invite_for_sid,
    room_event_context=lambda: room_event_context,
    room_match_key=lambda: room_match_key,
    room_match_mode=lambda: room_match_mode,
    room_match_payload=lambda: room_match_payload,
    room_match_type=lambda: room_match_type,
    room_player_profile=lambda: room_player_profile,
    room_player_session_is_current=lambda: room_player_session_is_current,
    rooms=lambda: rooms,
    runtime_card_pool_issue=lambda: runtime_card_pool_issue,
    runtime_scope_mismatch_message=lambda: runtime_scope_mismatch_message,
    same_match_mod_preference=lambda: same_match_mod_preference,
    same_runtime_scope_players=lambda: same_runtime_scope_players,
    sanitize_nickname=lambda: sanitize_nickname,
    schedule_ai_test_match_timer=lambda: schedule_ai_test_match_timer,
    schedule_ai_test_pregame=lambda: schedule_ai_test_pregame,
    send_ai_test_pregame_state=lambda: send_ai_test_pregame_state,
    send_event_state=lambda: send_event_state,
    send_game_state_to=lambda: send_game_state_to,
    send_mod_draw_state=lambda: send_mod_draw_state,
    send_solo_state_with_pending=lambda: send_solo_state_with_pending,
    session=lambda: session,
    socket_guard=lambda: socket_guard,
    socketio=lambda: socketio,
    soft_reject=lambda: soft_reject,
    special_public_fields=lambda: special_public_fields,
    start_casual_room_or_event_select=lambda: start_casual_room_or_event_select,
    start_random_deck_room=lambda: start_random_deck_room,
    teams=lambda: teams,
    validate_int=lambda: validate_int,
    validate_nickname=lambda: validate_nickname,
    validate_socket_sid=lambda: validate_socket_sid,
    validate_str=lambda: validate_str,
    validated_match_allowed_card_ids=lambda: validated_match_allowed_card_ids,
)

_install_app_session_socket(socketio, _APP_SESSION_SOCKET_PORTS, ("login",))


@socketio.on('form_team')
def on_form_team(data):
    sid = request.sid
    data = socket_guard('form_team', data, require_player=True)
    if data is None:
        return
    try:
        target_sid = validate_socket_sid(data.get('target_sid'), name='target_sid')
    except ValueError as exc:
        _security_illegal(sid, 'form_team', str(exc))
        return
    with _lock:
        if sid not in players or target_sid not in players:
            return
        if not player_is_lobby_match_available(sid) or not player_is_lobby_match_available(target_sid):
            emit('server_error', {'message': '只有大厅中的玩家可以组队'})
            return
        if not player_accepts_game_invites(players[target_sid]):
            emit('server_error', {'message': '该玩家已关闭对局邀请', 'reason': 'game_invites_disabled'})
            return
        if (
            players[sid].get('mode') != '2v2'
            or players[target_sid].get('mode') != '2v2'
            or player_match_mode(players[sid]) != player_match_mode(players[target_sid])
        ):
            return
        match_mode = player_match_mode(players[sid])
        if (
            mod_unlock_required_for_match_mode(players[sid], match_mode)
            or mod_unlock_required_for_match_mode(players[target_sid], match_mode)
        ):
            for blocked_sid in (sid, target_sid):
                blocked_player = players.get(blocked_sid, {})
                if mod_unlock_required_for_match_mode(blocked_player, match_mode):
                    socketio.emit('mod_unlock_required', {
                        'match_mode': match_mode,
                        **player_mod_unlock_state(blocked_player),
                    }, room=blocked_sid)
            emit('server_error', {
                'message': '需要先选择要解锁的官方模组，才能组队进入天梯 2v2。',
                'reason': 'mod_unlock_choice_required',
            })
            return
        if not same_runtime_scope_players(sid, target_sid):
            emit('server_error', {'message': runtime_scope_mismatch_message()})
            return
        if sid in teams or target_sid in teams:
            return
        socketio.emit('team_invite', {'from_sid': sid, 'from_name': players[sid]['nickname']}, room=target_sid)


@socketio.on('set_mode')
def on_set_mode(data):
    sid = request.sid
    data = socket_guard('set_mode', data, require_player=True)
    if data is None:
        return
    try:
        requested = validate_str(
            data.get('match_mode') or data.get('mode', '1v1'),
            min_len=1,
            max_len=32,
            name='match_mode',
        )
    except ValueError as exc:
        _security_illegal(sid, 'set_mode', str(exc))
        return
    with _lock:
        if sid not in players:
            return
        mode, match_type, match_mode = pvp_match_mode_parts(requested)
        if match_mode in HIDDEN_MATCH_MODES:
            emit('server_error', {
                'message': '该模式已下线维护。',
                'reason': 'mode_hidden',
            })
            return
        if match_mode not in PVP_MATCH_MODES:
            return
        try:
            if match_mode in MOD_DRAW_MATCH_MODES:
                community_fields, mode_loadout, preferred_disabled = build_casual_mode_loadout(
                    players[sid],
                    match_mode=match_mode,
                )
            else:
                community_fields, mode_loadout = resolve_player_match_mode_loadout(players[sid], match_mode)
                preferred_disabled = None
        except Exception as exc:
            emit('server_error', {
                'message': f'切换模式时无法生成有效模组配置：{exc}',
                'reason': 'mod_loadout_build_failed',
            })
            return
        candidate_player = dict(players[sid])
        apply_mod_loadout_to_player(
            candidate_player,
            mode_loadout,
            community_fields,
            preferred_disabled_mods=preferred_disabled,
        )
        candidate_player['mode'] = mode
        candidate_player['match_type'] = match_type
        candidate_player['match_mode'] = match_mode
        if match_type == 'ranked':
            eligible, reason = ranked_match_eligibility([candidate_player])
            if not eligible:
                messages = {
                    'ranked_closed': '天梯当前未开放，请在开放时段进入',
                    'guest_participant': '游客不能进入天梯模式，请先登录账号',
                    'community_mod': '天梯模式仅允许官方模组配置',
                    'low_reputation': '信誉低于40，暂时不能参加天梯',
                    'reputation_unavailable': '信誉服务暂不可用，请稍后再试',
                }
                emit('server_error', {
                    'message': messages.get(reason, '当前配置不能进入天梯模式'),
                    'reason': reason,
                })
                return
        previous_match_mode = player_match_mode(players[sid])
        if previous_match_mode != match_mode:
            # 特殊模式仅属于娱乐 1v1；切换后不再展示或携带旧邀请标记。
            invite_special_modes.pop(sid, None)
        apply_mod_loadout_to_player(
            players[sid],
            mode_loadout,
            community_fields,
            preferred_disabled_mods=preferred_disabled,
        )
        players[sid]['mode'] = mode
        players[sid]['match_type'] = match_type
        players[sid]['match_mode'] = match_mode
        refresh_player_mod_unlock_state(players[sid], force=True)
        if (mode != '2v2' or previous_match_mode != match_mode) and sid in teams:
            team = teams[sid]
            leader = team['leader']
            members = list(team['members'])
            keys_to_remove = [k for k in pending_team_matches if k[0] == leader or k[1] == leader]
            for k in keys_to_remove:
                del pending_team_matches[k]
            for member_sid in members:
                if member_sid in teams:
                    del teams[member_sid]
                if member_sid in players:
                    socketio.emit('team_disbanded', {}, room=member_sid)
        broadcast_lobby()
        if mod_unlock_required_for_match_mode(players[sid]):
            socketio.emit('mod_unlock_required', {
                'match_mode': match_mode,
                **player_mod_unlock_state(players[sid]),
            }, room=sid)
        socketio.emit('lobby_mode_confirmed', {
            'mode': players[sid].get('mode'),
            'match_type': players[sid].get('match_type'),
            'match_mode': players[sid].get('match_mode'),
            'mod_unlock_state': player_mod_unlock_state(players[sid]),
        }, room=sid)


@socketio.on('choose_mod_unlock')
def on_choose_mod_unlock(data):
    sid = request.sid
    data = socket_guard('choose_mod_unlock', data, require_player=True)
    if data is None:
        return
    try:
        mod_filename = validate_str(
            data.get('mod_filename') or data.get('filename'),
            min_len=1,
            max_len=160,
            name='mod_filename',
        )
    except ValueError as exc:
        _security_illegal(sid, 'choose_mod_unlock', str(exc))
        return
    with _lock:
        player = players.get(sid)
        if not player:
            return
        user_id = player.get('user_id') if player.get('is_registered_user') else None
        if not user_id:
            emit('server_error', {
                'message': '游客没有模组解锁进度，无法选择解锁。',
                'reason': 'mod_unlock_guest',
            })
            return
        player_room = rooms.get(player.get('room_id'))
        game_over_room = bool(
            player_room is not None
            and getattr(getattr(player_room, 'engine', None), 'phase', '') == 'game_over'
        )
        if player.get('status') not in ('lobby', 'reconnecting') and not game_over_room:
            emit('server_error', {
                'message': '只能在大厅中选择要解锁的官方模组。',
                'reason': 'mod_unlock_not_in_lobby',
            })
            return
    if str(mod_filename or '') in DESIGN_LOCKED_MOD_FILENAMES:
        emit('server_error', {
            'message': '该模组正在数值重做，暂时无法选择。',
            'reason': 'mod_design_locked',
        })
        return
    try:
        state = mod_unlocks.choose_unlock(int(user_id), mod_filename)
    except ValueError as exc:
        with _lock:
            current = player_mod_unlock_state(players.get(sid, {}), refresh=True)
        emit('server_error', {
            'message': str(exc),
            'reason': 'mod_unlock_invalid',
        })
        socketio.emit('mod_unlock_updated', current, room=sid)
        return
    except Exception as exc:
        admin_event('error', f'choose_mod_unlock failed sid={sid} user_id={user_id}: {exc}')
        emit('server_error', {
            'message': '模组解锁保存失败，请稍后重试。',
            'reason': 'mod_unlock_failed',
        })
        return
    with _lock:
        player = players.get(sid)
        if not player:
            return
        player['mod_unlock_state'] = state
        if player_match_mode(player) in MOD_DRAW_MATCH_MODES:
            try:
                apply_casual_mode_loadout_to_player(
                    player,
                    disabled_mods=player.get('preferred_disabled_mods', []),
                    match_mode=player_match_mode(player),
                )
            except Exception as exc:
                admin_event('error', f'choose_mod_unlock loadout refresh failed sid={sid}: {exc}')
        state = player_mod_unlock_state(player)
    socketio.emit('mod_unlock_updated', state, room=sid)
    broadcast_lobby()


@socketio.on('mod_draw_update_bans')
def on_mod_draw_update_bans(data):
    sid = request.sid
    data = socket_guard('mod_draw_update_bans', data, require_player=True, allow_empty=True)
    if data is None:
        return
    raw_bans = (data or {}).get('bans')
    if not isinstance(raw_bans, (list, tuple)):
        emit('server_error', {'message': '禁用选择格式错误', 'reason': 'mod_draw_invalid_bans'})
        return
    with _lock:
        player = players.get(sid)
        room = rooms.get(player.get('room_id')) if player else None
        if room is None or not getattr(room, 'mod_draw_active', False):
            emit('server_error', {'message': '本局不在模组抽取阶段', 'reason': 'mod_draw_inactive'})
            return
        pidx = room.player_index(sid)
        if pidx < 0 or not room_player_session_is_current(room, sid):
            return
        if (getattr(room, 'mod_draw_submitted', {}) or {}).get(pidx):
            emit('server_error', {'message': '已提交禁用选择，无法再修改', 'reason': 'mod_draw_already_submitted'})
            return
        banned, protections = _normalize_mod_draw_selection(
            room, raw_bans, (data or {}).get('protections'), pidx)
        room.mod_draw_bans[pidx] = banned
        if not hasattr(room, 'mod_draw_protections'):
            room.mod_draw_protections = {}
        room.mod_draw_protections[pidx] = protections
        send_mod_draw_state(room)


@socketio.on('mod_draw_submit')
def on_mod_draw_submit(data):
    sid = request.sid
    data = socket_guard('mod_draw_submit', data, require_player=True, allow_empty=True)
    if data is None:
        return
    with _lock:
        player = players.get(sid)
        room = rooms.get(player.get('room_id')) if player else None
        if room is None or not getattr(room, 'mod_draw_active', False):
            emit('server_error', {'message': '本局不在模组抽取阶段', 'reason': 'mod_draw_inactive'})
            return
        pidx = room.player_index(sid)
        if pidx < 0 or not room_player_session_is_current(room, sid):
            return
        if (getattr(room, 'mod_draw_submitted', {}) or {}).get(pidx):
            emit('server_error', {'message': '已提交禁用选择，无法再修改', 'reason': 'mod_draw_already_submitted'})
            return
        raw_bans = (data or {}).get('bans')
        if isinstance(raw_bans, (list, tuple)) or isinstance((data or {}).get('protections'), (list, tuple)):
            banned, protections = _normalize_mod_draw_selection(
                room, raw_bans, (data or {}).get('protections'), pidx)
            room.mod_draw_bans[pidx] = banned
            if not hasattr(room, 'mod_draw_protections'):
                room.mod_draw_protections = {}
            room.mod_draw_protections[pidx] = protections
        room.mod_draw_submitted[pidx] = True
        send_mod_draw_state(room)
        submitted = getattr(room, 'mod_draw_submitted', {}) or {}
        if all(bool(submitted.get(index)) for index in range(len(room.player_sids))):
            _complete_mod_draw_locked(room)


_install_app_session_socket(socketio, _APP_SESSION_SOCKET_PORTS, ("update_mod_settings",))


@socketio.on('accept_team')
def on_accept_team(data):
    sid = request.sid
    data = socket_guard('accept_team', data, require_player=True)
    if data is None:
        return
    try:
        leader_sid = validate_socket_sid(data.get('from_sid'), name='from_sid')
    except ValueError as exc:
        _security_illegal(sid, 'accept_team', str(exc))
        return
    pending_loadout = None
    with _lock:
        current_player = players.get(sid)
        fallback_mod_payload = player_mod_preference_payload(current_player) if current_player else None
    if has_mod_loadout_payload(data):
        try:
            pending_loadout = resolve_mod_loadout_payload(data, fallback_payload=fallback_mod_payload)
        except Exception as exc:
            emit('server_error', {'message': f'模组设置保存失败：{exc}'})
            return
    with _lock:
        if sid not in players or leader_sid not in players:
            return
        if not player_is_lobby_match_available(sid) or not player_is_lobby_match_available(leader_sid):
            emit('server_error', {'message': '组队邀请已失效'})
            return
        if pending_loadout:
            community_fields, loadout = pending_loadout
            apply_mod_loadout_to_player(players[sid], loadout, community_fields)
        if (
            players[sid].get('mode') != '2v2'
            or players[leader_sid].get('mode') != '2v2'
            or player_match_mode(players[sid]) != player_match_mode(players[leader_sid])
        ):
            emit('server_error', {'message': '组队邀请已失效：双方模式不一致'})
            return
        if player_match_mode(players[sid]) == 'ranked_2v2':
            eligible, reason = ranked_match_eligibility([players[sid], players[leader_sid]])
            if not eligible:
                emit('server_error', {'message': '当前玩家或模组配置不符合天梯资格', 'reason': reason})
                return
        if not same_runtime_scope_players(sid, leader_sid):
            emit('server_error', {'message': runtime_scope_mismatch_message()})
            return
        team_match_mode = player_match_mode(players[sid])
        if (
            mod_unlock_required_for_match_mode(players[sid], team_match_mode)
            or mod_unlock_required_for_match_mode(players[leader_sid], team_match_mode)
        ):
            for blocked_sid in (sid, leader_sid):
                blocked_player = players.get(blocked_sid, {})
                if mod_unlock_required_for_match_mode(blocked_player, team_match_mode):
                    socketio.emit('mod_unlock_required', {
                        'match_mode': team_match_mode,
                        **player_mod_unlock_state(blocked_player),
                    }, room=blocked_sid)
            emit('server_error', {
                'message': '需要先选择要解锁的官方模组，才能组队进入娱乐 1v1/2v2。',
                'reason': 'mod_unlock_choice_required',
            })
            return
        if not same_match_mod_preference(team_match_mode, [players[sid], players[leader_sid]]):
            emit_mod_mismatch(sid, players[leader_sid])
            return
        if sid in teams or leader_sid in teams:
            return
        clear_pending_match_invites_for_sids_locked([leader_sid, sid])
        team_id = f"team_{leader_sid}"
        teams[leader_sid] = {'members': [leader_sid, sid], 'leader': leader_sid}
        teams[sid] = teams[leader_sid]
        for member_sid in [leader_sid, sid]:
            socketio.emit('team_formed', {
                'team_id': team_id,
                'members': [players[ms]['nickname'] for ms in teams[leader_sid]['members']],
                'member_sids': teams[leader_sid]['members'],
                'leader': leader_sid,
            }, room=member_sid)
        broadcast_lobby()


@socketio.on('decline_team')
def on_decline_team(data):
    sid = request.sid
    data = socket_guard('decline_team', data, require_player=True)
    if data is None:
        return
    try:
        leader_sid = validate_socket_sid(data.get('from_sid'), name='from_sid')
    except ValueError as exc:
        _security_illegal(sid, 'decline_team', str(exc))
        return
    with _lock:
        if leader_sid not in players:
            return
        socketio.emit('team_declined', {'from_name': players[sid]['nickname'] if sid in players else '?'}, room=leader_sid)


@socketio.on('leave_team')
def on_leave_team(data=None):
    sid = request.sid
    data = socket_guard('leave_team', data, require_player=True, allow_empty=True)
    if data is None:
        return
    with _lock:
        if sid not in teams:
            return
        team = teams[sid]
        leader = team['leader']
        members = list(team['members'])
        keys_to_remove = [k for k in pending_team_matches if k[0] == leader or k[1] == leader]
        for k in keys_to_remove:
            del pending_team_matches[k]
        for member_sid in members:
            if member_sid in teams:
                del teams[member_sid]
            if member_sid in players:
                socketio.emit('team_disbanded', {}, room=member_sid)
        broadcast_lobby()


@socketio.on('invite_team')
def on_invite_team(data):
    sid = request.sid
    data = socket_guard('invite_team', data, require_player=True)
    if data is None:
        return
    if reject_new_match_if_draining([sid], 'invite_team'):
        return
    try:
        target_team_leader = validate_socket_sid(data.get('target_team_leader'), name='target_team_leader')
    except ValueError as exc:
        _security_illegal(sid, 'invite_team', str(exc))
        return
    with _lock:
        if sid not in teams or target_team_leader not in teams:
            return
        my_team = teams[sid]
        target_team = teams[target_team_leader]
        all_invite_sids = list(my_team['members']) + list(target_team['members'])
        if any(not player_is_lobby_match_available(member_sid) for member_sid in all_invite_sids):
            emit('server_error', {'message': '只有全部位于大厅时才能邀请队伍'})
            return
        # 2026-10-19 管理员豁免：管理员可邀请含已关闭对局邀请玩家的队伍。
        if any(
            member_sid in players and not player_accepts_game_invites(players[member_sid])
            for member_sid in target_team['members']
        ) and not player_is_admin_inviter(players.get(sid)):
            emit('server_error', {'message': '对方队伍中有玩家已关闭对局邀请', 'reason': 'game_invites_disabled'})
            return
        if not same_runtime_scope_sids(all_invite_sids):
            emit('server_error', {'message': runtime_scope_mismatch_message()})
            return
        all_match_sids = my_team['members'] + target_team['members']
        match_modes = {player_match_mode(players.get(ms)) for ms in all_match_sids if ms in players}
        if (
            len(match_modes) != 1
            or next(iter(match_modes), '') not in ('casual_2v2', 'ranked_2v2')
            or any(players.get(ms, {}).get('mode') != '2v2' for ms in all_match_sids)
        ):
            return
        match_mode = next(iter(match_modes))
        if match_mode == 'ranked_2v2':
            eligible, reason = ranked_match_eligibility_for_sids(all_match_sids)
            if not eligible:
                emit('server_error', {'message': '当前玩家或模组配置不符合天梯资格', 'reason': reason})
                return
        blocked_mod_unlock_sids = [
            msid for msid in all_match_sids
            if mod_unlock_required_for_match_mode(players.get(msid, {}), match_mode)
        ]
        if blocked_mod_unlock_sids:
            for blocked_sid in blocked_mod_unlock_sids:
                socketio.emit('mod_unlock_required', {
                    'match_mode': match_mode,
                    **player_mod_unlock_state(players.get(blocked_sid, {})),
                }, room=blocked_sid)
            emit('server_error', {
                'message': '需要先选择要解锁的官方模组，才能进入天梯 1v1/2v2。',
                'reason': 'mod_unlock_choice_required',
            })
            return
        # 设计 2026-10-02：legendary+ 不得与 common 匹配；2v2 取双方最高与最低
        team_a_players = [players.get(msid, {}) for msid in my_team['members']]
        team_b_players = [players.get(msid, {}) for msid in target_team['members']]
        if (
            team_a_players and team_b_players
            and (
                _rank_match_block_reason(max(team_a_players, key=_rank_tier_of_player), min(team_b_players, key=_rank_tier_of_player))
                or _rank_match_block_reason(max(team_b_players, key=_rank_tier_of_player), min(team_a_players, key=_rank_tier_of_player))
            )
        ):
            emit_match_start_failed(
                all_match_sids,
                _rank_match_block_message(_rank_match_block_reason(max(team_a_players, key=_rank_tier_of_player), min(team_b_players, key=_rank_tier_of_player))
                    or _rank_match_block_reason(max(team_b_players, key=_rank_tier_of_player), min(team_a_players, key=_rank_tier_of_player))))
            return
        if not same_match_mod_preference(match_mode, all_match_sids):
            reference_sid = my_team['leader']
            reference_player = players.get(reference_sid, {})
            for msid in all_match_sids:
                if msid in players and player_loadout_hash(players[msid]) != player_loadout_hash(reference_player):
                    emit_mod_mismatch(msid, reference_player)
            emit_mod_mismatch(sid, players.get(target_team['leader'], reference_player))
            return
        match_key = (min(my_team['leader'], target_team['leader']),
                     max(my_team['leader'], target_team['leader']))
        if match_key in pending_team_matches:
            return
        inviter_preview = gr_preview_payload_for_sids(match_mode, all_match_sids, sid)
        if not bool(data.get('confirmed')):
            socketio.emit('team_match_confirm_required', {
                'target_team_leader': target_team_leader,
                'target_team': [players[ms]['nickname'] for ms in target_team['members'] if ms in players],
                'target_team_sids': target_team['members'],
                'gr_preview': inviter_preview,
                'gr_preview_text': inviter_preview.get('text', ''),
                'match_mode': match_mode,
            }, room=sid)
            return
        pending_team_matches[match_key] = True
        for member_sid in my_team['members']:
            if member_sid in players:
                preview = gr_preview_payload_for_sids(match_mode, all_match_sids, member_sid)
                if preview.get('text'):
                    socketio.emit('invite_gr_preview', {'text': preview.get('text'), 'gr_preview': preview}, room=member_sid)
        for member_sid in target_team['members']:
            if member_sid in players:
                preview = gr_preview_payload_for_sids(match_mode, all_match_sids, member_sid)
                socketio.emit('team_match_invite', {
                    'from_leader': my_team['leader'],
                    'from_team': [players[ms]['nickname'] for ms in my_team['members'] if ms in players],
                    'from_team_sids': my_team['members'],
                    'gr_preview_text': preview.get('text', ''),
                    'gr_preview': preview,
                    'match_mode': match_mode,
                }, room=member_sid)


@socketio.on('accept_team_match')
def on_accept_team_match(data):
    global _next_room_id
    sid = request.sid
    data = socket_guard('accept_team_match', data, require_player=True)
    if data is None:
        return
    try:
        from_leader = validate_socket_sid(data.get('from_leader'), name='from_leader')
    except ValueError as exc:
        _security_illegal(sid, 'accept_team_match', str(exc))
        return
    if reject_new_match_if_draining([sid, from_leader], 'accept_team_match'):
        return
    with _lock:
        if sid not in teams or from_leader not in teams:
            return
        my_team = teams[sid]
        other_team = teams[from_leader]
        if sid not in my_team['members']:
            return
        if from_leader not in other_team['members']:
            return
        match_key = (min(my_team['leader'], other_team['leader']),
                     max(my_team['leader'], other_team['leader']))
        all_sids = other_team['members'] + my_team['members']
        if any(not player_is_lobby_match_available(player_sid) for player_sid in all_sids):
            pending_team_matches.pop(match_key, None)
            emit_match_start_failed(all_sids, '队伍邀请已失效：有玩家已离开大厅')
            return
        pending_team_matches.pop(match_key, None)
        if not same_runtime_scope_sids(all_sids):
            emit_match_start_failed(all_sids, runtime_scope_mismatch_message(), reason='runtime_scope_mismatch')
            return
        match_modes = {player_match_mode(players.get(psid)) for psid in all_sids if psid in players}
        if len(match_modes) != 1 or next(iter(match_modes), '') not in ('casual_2v2', 'ranked_2v2'):
            emit_match_start_failed(all_sids, '队伍邀请已失效：对局类型不一致', reason='match_mode_mismatch')
            return
        match_mode = next(iter(match_modes))
        _, match_type, match_mode = pvp_match_mode_parts(match_mode)
        if match_type == 'ranked':
            eligible, reason = ranked_match_eligibility_for_sids(all_sids)
            if not eligible:
                emit_match_start_failed(all_sids, '当前玩家或模组配置不符合天梯资格', reason=reason)
                return
            # 邀请与接受之间段位可能变化，成局前再强制一次段位差规则（2v2 取双方最高与最低）。
            other_players = [players.get(msid, {}) for msid in other_team['members']]
            my_players = [players.get(msid, {}) for msid in my_team['members']]
            _rank_reason = (
                _rank_match_block_reason(
                    max(other_players, key=_rank_tier_of_player),
                    min(my_players, key=_rank_tier_of_player),
                )
                or _rank_match_block_reason(
                    max(my_players, key=_rank_tier_of_player),
                    min(other_players, key=_rank_tier_of_player),
                )
            ) if other_players and my_players else None
            if _rank_reason:
                emit_match_start_failed(
                    all_sids,
                    _rank_match_block_message(_rank_reason),
                    reason=_rank_reason,
                )
                return
        blocked_mod_unlock_sids = [
            psid for psid in all_sids
            if mod_unlock_required_for_match_mode(players.get(psid, {}), match_mode)
        ]
        if blocked_mod_unlock_sids:
            for blocked_sid in blocked_mod_unlock_sids:
                socketio.emit('mod_unlock_required', {
                    'match_mode': match_mode,
                    **player_mod_unlock_state(players.get(blocked_sid, {})),
                }, room=blocked_sid)
            emit_match_start_failed(
                all_sids,
                '需要先选择要解锁的官方模组，才能进入天梯 1v1/2v2。',
                reason='mod_unlock_choice_required',
            )
            return
        pair_blocked = False
        if len(all_sids) >= 2:
            others = [players.get(msid, {}) for msid in all_sids[1:]]
            me = players.get(all_sids[0], {})
            pair_blocked = any(_rank_match_blocked(me, other) for other in others)
        if pair_blocked:
            pair_reason = next(
                (_rank_match_block_reason(me, other) for other in others if _rank_match_block_reason(me, other)),
                'rank_risk_gap',
            )
            emit_match_start_failed(all_sids, _rank_match_block_message(pair_reason), reason=pair_reason)
            return
        if not same_match_mod_preference(match_mode, all_sids):
            reference_sid = all_sids[0]
            reference_player = players.get(reference_sid, {})
            for msid in all_sids:
                if msid in players and player_loadout_hash(players[msid]) != player_loadout_hash(reference_player):
                    emit_mod_mismatch(msid, reference_player)
            emit_match_start_failed(all_sids, '模组组合不一致，无法开始对局')
            return
        for member_sid in my_team['members']:
            if member_sid != sid and member_sid in players:
                socketio.emit('team_match_accepted', {}, room=member_sid)
        room_id = _next_room_id
        _next_room_id += 1
        first_sid = all_sids[0]
        casual_mod_draw = match_mode in MOD_DRAW_MATCH_MODES
        allowed = None
        if not casual_mod_draw:
            try:
                allowed = validated_match_allowed_card_ids(players.get(first_sid), '2v2')
            except ValueError as exc:
                emit_match_start_failed(all_sids, str(exc), reason='mod_loadout_unavailable')
                return
            pool_issue = runtime_card_pool_issue(allowed, '2v2')
            if pool_issue:
                emit_match_start_failed(all_sids, pool_issue, reason='content_temporarily_disabled')
                return
        clear_pending_match_invites_for_sids_locked(all_sids)
        room = GameRoom(
            room_id,
            all_sids,
            allowed,
            mode='2v2',
            beta_mode=bool(players[first_sid].get('beta_mode', False)),
            match_type=match_type,
            match_mode=match_mode,
            ports=_ROOM_PORTS,
        )
        if not casual_mod_draw:
            capture_room_match_loadout(room, players[first_sid])
            apply_v2_loadout_to_engine(room.engine, players.get(first_sid, {}), room.mode)
        rooms[room_id] = room
        admin_event('game', f"room {room_id} created mode={match_mode}: {' / '.join(players[s]['nickname'] for s in all_sids)}")
        for s in all_sids:
            players[s]['status'] = 'in_game'
            players[s]['room_id'] = room_id
            join_room(room_id)
            if s in teams:
                del teams[s]
        room.engine.player_names = [players[s]['nickname'] for s in all_sids]
        for idx, psid in enumerate(all_sids):
            room.store_player_profile(psid, idx, players.get(psid))
        if casual_mod_draw:
            shared_profile = casual_shared_mod_profile(players.get(first_sid, {}))
            if not same_casual_shared_mod_preference(all_sids):
                for msid in all_sids:
                    if msid in players:
                        emit_mod_mismatch(msid, players.get(first_sid))
                rooms.pop(room_id, None)
                for psid in all_sids:
                    player = players.get(psid)
                    if player:
                        player['room_id'] = None
                        player['status'] = 'lobby'
                emit_match_start_failed(all_sids, '模组组合不一致，无法开始对局')
                broadcast_lobby()
                return
            room.casual_shared_mod_profile = shared_profile
            room.reality_mode = bool((data or {}).get('reality')) and match_type == 'casual'
            start_casual_room_or_event_select(room, shared_profile)
        else:
            room.engine.start_event_select_first()
            record_room_replay_keyframe(room, 'event_select_start')
            for i, s in enumerate(all_sids):
                emit_room_game_phase(room, s, 'event_select')
                send_event_state(room, i)
        broadcast_lobby()


@socketio.on('decline_team_match')
def on_decline_team_match(data):
    sid = request.sid
    data = socket_guard('decline_team_match', data, require_player=True)
    if data is None:
        return
    try:
        from_leader = validate_socket_sid(data.get('from_leader'), name='from_leader')
    except ValueError as exc:
        _security_illegal(sid, 'decline_team_match', str(exc))
        return
    with _lock:
        if from_leader not in teams:
            return
        other_team = teams[from_leader]
        my_team = teams.get(sid)
        if my_team:
            match_key = (min(my_team['leader'], other_team['leader']),
                         max(my_team['leader'], other_team['leader']))
            pending_team_matches.pop(match_key, None)
        for member_sid in other_team['members']:
            if member_sid in players:
                socketio.emit('team_match_declined', {'from_name': players[sid]['nickname'] if sid in players else '?'}, room=member_sid)


_install_app_session_socket(
    socketio,
    _APP_SESSION_SOCKET_PORTS,
    (
        "disconnect",
        "reconnect_accept",
        "reconnect_decline",
        "invite",
        "accept_invite",
        "decline_invite",
    ),
)


def _phelren_reconnect_accept_reservation_locked(room, old_sid):
    reservations = getattr(room, '_phelren_reconnect_accept_pending', None)
    if not isinstance(reservations, dict):
        return None
    reservation = reservations.get(old_sid)
    if not isinstance(reservation, dict):
        reservations.pop(old_sid, None)
        return None
    try:
        expires_at = float(reservation.get('expires_at') or 0.0)
    except (TypeError, ValueError):
        expires_at = 0.0
    if expires_at <= time.monotonic():
        reservations.pop(old_sid, None)
        return None
    return reservation




def _story_chat_sender_profile(user):
    source = dict(user or {})
    reputation = reputation_public_payload(
        source.get('id') or (user or {}).get('id')
    )
    if reputation:
        source['reputation_profile'] = reputation
    try:
        role_profile = get_special_account_profile(
            source.get('username') or source.get('display_name')
        )
    except Exception:
        role_profile = None
    if role_profile:
        source.update(role_profile)
    nickname = str(
        source.get('display_name')
        or source.get('username')
        or (user or {}).get('display_name')
        or (user or {}).get('username')
        or '?'
    ).strip()
    source.update({
        'nickname': nickname,
        'display_name': nickname,
        'user_id': source.get('id') or (user or {}).get('id'),
        'is_registered_user': True,
        'beta_mode': bool(is_beta_instance()),
        # 段位缓存（匹配禁令用；结算后由 rank 更新路径刷新）
        'rank_tier': int(source.get('rank_tier') or (user or {}).get('rank_tier') or 1),
    })
    source.update(special_public_fields(source))
    return source


install_chat_socket(
    socketio,
    ports=ChatSocketPorts(
        chat_idle_separator_seconds=lambda: CHAT_IDLE_SEPARATOR_SECONDS,
        chat_recall_max_ids=lambda: CHAT_RECALL_MAX_IDS,
        chat_replay_ref_recheck_max=lambda: CHAT_REPLAY_REF_RECHECK_MAX,
        chat_violation_mute_seconds=lambda: CHAT_VIOLATION_MUTE_SECONDS,
        db_available=lambda: DB_AVAILABLE,
        lobby_chat_visible_limit=lambda: LOBBY_CHAT_VISIBLE_LIMIT,
        mention_rate_limit=lambda: MENTION_RATE_LIMIT,
        coop_demo_lock=lambda: _COOP_DEMO_LOCK,
        chat_recall_actor=lambda *args, **kwargs: _chat_recall_actor(*args, **kwargs),
        chat_role_for_account=lambda *args, **kwargs: _chat_role_for_account(*args, **kwargs),
        coop_chat_history_payload=lambda *args, **kwargs: _coop_chat_history_payload(*args, **kwargs),
        coop_chat_room_entry=lambda *args, **kwargs: _coop_chat_room_entry(*args, **kwargs),
        coop_chat_room_key=lambda *args, **kwargs: _coop_chat_room_key(*args, **kwargs),
        current_account_user=lambda *args, **kwargs: _current_account_user(*args, **kwargs),
        extract_lobby_mentions=lambda *args, **kwargs: _extract_lobby_mentions(*args, **kwargs),
        lobby_chat_history_payload_locked=lambda *args, **kwargs: _lobby_chat_history_payload_locked(*args, **kwargs),
        lobby_chat_scope_key=lambda *args, **kwargs: _lobby_chat_scope_key(*args, **kwargs),
        lobby_chat_time_label=lambda *args, **kwargs: _lobby_chat_time_label(*args, **kwargs),
        lock=lambda: _lock,
        mark_story_afk_activity=lambda *args, **kwargs: _mark_story_afk_activity(*args, **kwargs),
        security_illegal=lambda *args, **kwargs: _security_illegal(*args, **kwargs),
        security_record=lambda *args, **kwargs: _security_record(*args, **kwargs),
        story_chat_sender_profile=lambda *args, **kwargs: _story_chat_sender_profile(*args, **kwargs),
        story_lobby_chat_room=lambda *args, **kwargs: _story_lobby_chat_room(*args, **kwargs),
        validate_chat_text_for_sender=lambda *args, **kwargs: _validate_chat_text_for_sender(*args, **kwargs),
        admin_event=lambda *args, **kwargs: admin_event(*args, **kwargs),
        append_admin_game_chat_locked=lambda *args, **kwargs: append_admin_game_chat_locked(*args, **kwargs),
        append_lobby_chat_locked=lambda *args, **kwargs: append_lobby_chat_locked(*args, **kwargs),
        append_room_chat_locked=lambda *args, **kwargs: append_room_chat_locked(*args, **kwargs),
        attach_chat_replay_refs=lambda *args, **kwargs: attach_chat_replay_refs(*args, **kwargs),
        chat_mute_key=lambda *args, **kwargs: chat_mute_key(*args, **kwargs),
        chat_rate_key=lambda *args, **kwargs: chat_rate_key(*args, **kwargs),
        check_chat_rate_locked=lambda *args, **kwargs: check_chat_rate_locked(*args, **kwargs),
        emit=lambda *args, **kwargs: emit(*args, **kwargs),
        emit_lobby_chat_history_payloads=lambda *args, **kwargs: emit_lobby_chat_history_payloads(*args, **kwargs),
        is_beta_instance=lambda *args, **kwargs: is_beta_instance(*args, **kwargs),
        is_chat_limit_exempt=lambda *args, **kwargs: is_chat_limit_exempt(*args, **kwargs),
        is_muted=lambda *args, **kwargs: is_muted(*args, **kwargs),
        is_user_muted_db=lambda *args, **kwargs: is_user_muted_db(*args, **kwargs),
        join_room=lambda *args, **kwargs: join_room(*args, **kwargs),
        leave_room=lambda *args, **kwargs: leave_room(*args, **kwargs),
        lobby_chat_history_payloads_locked=lambda *args, **kwargs: lobby_chat_history_payloads_locked(*args, **kwargs),
        lobby_chat_would_fold_locked=lambda *args, **kwargs: lobby_chat_would_fold_locked(*args, **kwargs),
        measure_socket_action=lambda *args, **kwargs: measure_socket_action(*args, **kwargs),
        mute_remaining_seconds=lambda *args, **kwargs: mute_remaining_seconds(*args, **kwargs),
        mute_user=lambda *args, **kwargs: mute_user(*args, **kwargs),
        muted_error_payload=lambda *args, **kwargs: muted_error_payload(*args, **kwargs),
        normalize_message=lambda *args, **kwargs: normalize_message(*args, **kwargs),
        players=lambda: players,
        rate_limiter=lambda *args, **kwargs: rate_limiter(*args, **kwargs),
        recall_chat_messages_for_actor=lambda *args, **kwargs: recall_chat_messages_for_actor(*args, **kwargs),
        record_chat_message=lambda *args, **kwargs: record_chat_message(*args, **kwargs),
        record_chat_violation=lambda *args, **kwargs: record_chat_violation(*args, **kwargs),
        refresh_chat_special_fields=lambda *args, **kwargs: refresh_chat_special_fields(*args, **kwargs),
        request=lambda: request,
        room_player_nickname=lambda *args, **kwargs: room_player_nickname(*args, **kwargs),
        rooms=lambda: rooms,
        set_user_mute=lambda *args, **kwargs: set_user_mute(*args, **kwargs),
        socket_guard=lambda *args, **kwargs: socket_guard(*args, **kwargs),
        socketio=lambda: socketio,
        special_public_fields=lambda *args, **kwargs: special_public_fields(*args, **kwargs),
        update_lobby_chat_message_id_locked=lambda *args, **kwargs: update_lobby_chat_message_id_locked(*args, **kwargs),
        update_room_chat_message_id_locked=lambda *args, **kwargs: update_room_chat_message_id_locked(*args, **kwargs),
        validate_chat_replay_refs=lambda *args, **kwargs: validate_chat_replay_refs(*args, **kwargs),
        validate_int=lambda *args, **kwargs: validate_int(*args, **kwargs),
    ),
)


# 批34：on_chat_check_replay_refs 已迁至 gtn/transport/chat_socket.py（由 install_chat_socket 统一注册）。


def _coop_chat_room_key(code):
    return f'coop-team:{str(code or "")}'


def _coop_chat_room_entry(user):
    """当前用户的联机对局（含聊天环形缓冲）。"""
    if not user:
        return None, None
    uid = int(user.get('id'))
    with _COOP_DEMO_LOCK:
        code = _COOP_DEMO_USER_ROOM.get(uid)
        if not code or code not in _COOP_DEMO_ROOMS:
            return None, None
        room = _COOP_DEMO_ROOMS[code]
        if uid not in (room.get('members') or {}):
            return None, None
        room.setdefault('chat', [])
        return code, room


def _coop_chat_history_payload(room):
    items = list(room.get('chat') or [])[-50:]
    return {
        'items': items,
        'team_chat': True,
        'title': '队伍',
    }


# 批34：on_coop_chat_join 已迁至 gtn/transport/chat_socket.py（由 install_chat_socket 统一注册）。


# 批34：on_coop_chat_send 已迁至 gtn/transport/chat_socket.py（由 install_chat_socket 统一注册）。


# 批34：on_story_chat_send 已迁至 gtn/transport/chat_socket.py（由 install_chat_socket 统一注册）。


CHAT_RECALL_MAX_IDS = 50
# 玩家（含 staff）只能在发送后 2 分钟内撤回自己的（或普通玩家的）消息；管理员不限时。
CHAT_RECALL_WINDOW_SECONDS = 120


def _chat_role_for_account(user_id=None, fallback=None):
    """聊天身份：admin / staff / player（撤回权限与撤回提示的称呼都用它）。"""
    if user_id:
        try:
            role = user_role_type(int(user_id))
        except Exception:
            role = 'none'
        if role in ('admin', 'staff'):
            return role
    if (fallback or {}).get('is_admin_player'):
        return 'admin'
    return 'player'


# —— 聊天对局编号校验（2026-10-06 设计）——
# 聊天里的 R-12345 / P-12345 只在「真实存在 + 前缀正确 + 30 天内」时识别为
# 可点 chip；格式正确但暂不存在的（未来编号）存为 pending，客户端拉历史时
# 批量复检，对局生成后自动升级。正则与客户端 shared-chat-actions 保持一致。
CHAT_REPLAY_REF_PATTERN = re.compile(r'(?<![\w-])[RP]-\d{5}(?![\w-])')
CHAT_REPLAY_REF_MAX_PER_MESSAGE = 8
CHAT_REPLAY_REF_RECHECK_MAX = 25
CHAT_REPLAY_RECENT_WINDOW_DAYS = 30


def validate_chat_replay_refs(refs):
    """批量校验对局编号，返回 {REF: bool}（键为大写规范形）。

    判定 = match_replays 里存在该 id 且 replay_prefix 匹配且 created_at 在
    30 天窗口内。DB 不可用/查询异常时按「未验证」处理（不识别）。
    """
    result = {}
    ordered = []
    for raw in refs:
        ref = str(raw or '').strip().upper()
        if not ref or ref in result or not CHAT_REPLAY_REF_PATTERN.fullmatch(ref):
            continue
        result[ref] = False
        ordered.append(ref)
    if not ordered or not DB_AVAILABLE:
        return result
    cutoff = (datetime.now(timezone.utc) - timedelta(days=CHAT_REPLAY_RECENT_WINDOW_DAYS)) \
        .strftime('%Y-%m-%dT%H:%M:%SZ')
    try:
        with get_db_connection() as conn:
            for ref in ordered:
                row = conn.execute(
                    'SELECT 1 FROM match_replays'
                    ' WHERE id = ? AND replay_prefix = ? AND created_at > ? LIMIT 1',
                    (int(ref[2:]), ref[0], cutoff),
                ).fetchone()
                result[ref] = row is not None
    except Exception as exc:
        admin_event('error', f'chat replay ref validation failed: {exc}')
    return result


def attach_chat_replay_refs(chat_data, text):
    """发送时扫描消息文本，把编号校验结果挂到聊天载荷上。

    chat_data['replay_refs'] = {'v': [已验证], 'p': [待定]}，随载荷一起
    持久化（normalized_message 存的就是这份 JSON）并在历史恢复时回带。
    """
    try:
        refs = CHAT_REPLAY_REF_PATTERN.findall(str(text or ''))[:CHAT_REPLAY_REF_MAX_PER_MESSAGE]
        if not refs:
            return chat_data
        validity = validate_chat_replay_refs(refs)
        if not validity:
            return chat_data
        chat_data['replay_refs'] = {
            'v': [ref for ref, ok in validity.items() if ok],
            'p': [ref for ref, ok in validity.items() if not ok],
        }
    except Exception as exc:
        admin_event('error', f'attach chat replay refs failed: {exc}')
    return chat_data


_chat_recall = ChatRecallRuntime(ChatRecallPorts(
    players=lambda: players,
    rooms=lambda: rooms,
    current_account_user=lambda: _current_account_user,
    role_for_account=lambda: _chat_role_for_account,
    special_account_profile=lambda: get_special_account_profile,
    now=lambda: time.time(),
    recall_window_seconds=lambda: CHAT_RECALL_WINDOW_SECONDS,
    lock=lambda: _lock,
    lobby_cache_locked=lambda: _lobby_chat_cache_locked,
    emit=lambda: socketio.emit,
    story_lobby_room=lambda: _story_lobby_chat_room,
    admin_event=lambda: admin_event,
    message_info=lambda: get_chat_message_info,
    recall_message=lambda: recall_chat_message,
))
_chat_recall_actor = _chat_recall._chat_recall_actor
_chat_recall_message_allowed = _chat_recall._chat_recall_message_allowed
_room_from_chat_scope = _chat_recall._room_from_chat_scope
_mark_room_chat_history_recalled = _chat_recall._mark_room_chat_history_recalled
_mark_lobby_chat_history_recalled_locked = _chat_recall._mark_lobby_chat_history_recalled_locked
_normalize_chat_recall_actor = _chat_recall._normalize_chat_recall_actor
broadcast_chat_recall = _chat_recall.broadcast_chat_recall
recall_chat_messages_for_actor = _chat_recall.recall_chat_messages_for_actor




# 批34：on_admin_chat_recall 已迁至 gtn/transport/chat_socket.py（由 install_chat_socket 统一注册）。


# 批34：on_chat 已迁至 gtn/transport/chat_socket.py（由 install_chat_socket 统一注册）。


@socketio.on('draft_pick')
@measure_socket_action('draft_pick')
def on_draft_pick(data):
    global _next_room_id
    sid = request.sid
    data = socket_guard('draft_pick', data, require_player=True)
    if data is None:
        return
    try:
        def_id = validate_card_def_id(data.get('def_id'), name='def_id')
    except ValueError as exc:
        _security_illegal(sid, 'draft_pick', str(exc))
        return
    if _handle_ai_test_draft_pick(sid, def_id):
        return
    with _lock:
        if sid not in players:
            return
        player = players[sid]
        room_id = player.get('room_id')
        if room_id is None or room_id not in rooms:
            return
        room = rooms[room_id]
        pidx = room.player_index(sid)
        if pidx < 0:
            return
        engine = room.engine
        if not def_id:
            return
        draft_options_before = [card.def_id for card in (engine.draft_options[pidx] or [])]
        ai_decision = capture_room_ai_training_decision(
            room,
            pidx,
            'draft_pick',
            {'def_id': def_id},
        )
        pick_result = engine.draft_pick(pidx, def_id)
        success = bool(pick_result.get('success')) if isinstance(pick_result, dict) else bool(pick_result)
        if not success:
            if not engine.draft_options[pidx]:
                engine._generate_draft_options_for_player(pidx)
            draft_options_before = [card.def_id for card in (engine.draft_options[pidx] or [])]
            ai_decision = capture_room_ai_training_decision(
                room,
                pidx,
                'draft_pick',
                {'def_id': def_id},
            )
            pick_result = engine.draft_pick(pidx, def_id)
        success = bool(pick_result.get('success')) if isinstance(pick_result, dict) else bool(pick_result)
        if success:
            _add_draft_pick_time_bonus(room, pidx)
            if DB_AVAILABLE and room.mode in ('1v1', '2v2'):
                try:
                    enqueue_card_draft_pick(room_card_draft_stats_mode(room), draft_options_before, def_id, rank_tier=_room_rank_tier_for(room, pidx))
                except Exception as exc:
                    admin_event('error', f'draft stats enqueue failed: {exc}')
            record_room_replay_action(
                room,
                'draft_pick',
                pidx,
                {'def_id': def_id},
                ai_decision=ai_decision,
            )
            # Check if THIS player finished drafting
            target_count = engine.draft_target_count(pidx) if hasattr(engine, 'draft_target_count') else DECK_SIZE
            if len(engine.draft_picks[pidx]) >= target_count:
                _reset_pregame_deadline(room, pidx, 'drafting')
                if engine.needs_sub_choice(pidx):
                    # This player needs sub-choice; the per-player pregame
                    # update below will send the correct prompt only to them.
                    pass
                else:
                    # No sub-choice needed, mark as ready
                    engine.player_ready[pidx] = True
            # Check if all players are ready
            if all(engine.player_ready[pi] for pi in range(len(room.player_sids))):
                schedule_start_game(room)
            else:
                # Only the actor needs their full draft/sub-choice UI rebuilt.
                # Other players may still be drafting, so update their progress
                # text without replacing their cards or current setup prompt.
                schedule_pregame_state(room, pidx, allow_sub_choice=True)
                schedule_pregame_status_update(room, targets=[pi for pi in range(len(room.player_sids)) if pi != pidx])
        else:
            socketio.emit('server_error', {'message': '无法选择这张牌'}, room=sid)


@socketio.on('select_opening_event')
@measure_socket_action('select_opening_event')
def on_select_opening_event(data):
    sid = request.sid
    data = socket_guard('select_opening_event', data, require_player=True)
    if data is None:
        return
    try:
        event_id = validate_str(data.get('event_id'), min_len=1, max_len=80, pattern=r'[A-Za-z0-9_.:\-/]+', name='event_id')
        sub_choice = validate_choice_payload(data.get('sub_choice'))
    except ValueError as exc:
        _security_illegal(sid, 'select_opening_event', str(exc))
        return
    if _handle_ai_test_select_opening_event(sid, event_id):
        return
    with _lock:
        if sid not in players:
            return
        player = players[sid]
        room_id = player.get('room_id')
        if room_id is None or room_id not in rooms:
            return
        room = rooms[room_id]
        pidx = room.player_index(sid)
        if pidx < 0:
            return
        engine = room.engine
        if event_id is None:
            return
        option_ids = [str(ev.get('id')) for ev in (getattr(engine, 'opening_event_options', [[]])[pidx] or []) if ev and ev.get('id') is not None]
        ai_decision = capture_room_ai_training_decision(
            room,
            pidx,
            'select_opening_event',
            {'event_id': event_id},
        )
        success = engine.select_opening_event(pidx, event_id)
        if success:
            enqueue_opening_event_pick(room_card_draft_stats_mode(room), option_ids, event_id)
            _reset_pregame_deadline(room, pidx, 'event_select')
            record_room_replay_action(room, 'select_opening_event', pidx, {
                'event_id': event_id,
                # Setup choices are accepted only after this player finishes drafting.
                'sub_choice': None,
            }, ai_decision=ai_decision)
            if all(pick is not None for pick in engine.opening_event_picks):
                record_room_replay_keyframe(room, 'event_reveal')
            for pi in range(len(room.player_sids)):
                schedule_pregame_state(room, pi)


@socketio.on('mulligan_submit')
@measure_socket_action('mulligan_submit')
def on_mulligan_submit(data):
    sid = request.sid
    data = socket_guard('mulligan_submit', data, require_player=True)
    if data is None:
        return
    raw_ids = data.get('instance_ids')
    if raw_ids is None:
        raw_ids = []
    if not isinstance(raw_ids, list) or len(raw_ids) > 30:
        _security_illegal(sid, 'mulligan_submit', 'bad instance_ids payload')
        return
    instance_ids = []
    for raw_id in raw_ids:
        try:
            instance_ids.append(int(raw_id))
        except (TypeError, ValueError):
            _security_illegal(sid, 'mulligan_submit', 'bad instance id')
            return
    with _lock:
        if sid not in players:
            return
        player = players[sid]
        room_id = player.get('room_id')
        if room_id is None or room_id not in rooms:
            return
        room = rooms[room_id]
        pidx = room.player_index(sid)
        if pidx < 0:
            return
        engine = room.engine
        if getattr(engine, 'phase', None) != 'mulligan':
            soft_reject(sid, 'mulligan_submit', 'MULLIGAN_NOT_ACTIVE', room=room, pidx=pidx, send_state=True)
            return
    busy_lock = _try_acquire_room_action(room, sid, 'mulligan_submit', pidx)
    if busy_lock is None:
        return
    try:
        result = engine.submit_mulligan(pidx, instance_ids)
        if not isinstance(result, dict) or not result.get('success'):
            error = result.get('error') if isinstance(result, dict) else None
            soft_reject(
                sid,
                'mulligan_submit',
                normalize_soft_reject_code(error) or 'MULLIGAN_REJECTED',
                error or '调度失败',
                room=room,
                pidx=pidx,
                send_state=True,
            )
            return
        record_room_replay_action(
            room,
            'mulligan_submit',
            pidx,
            {'instance_ids': instance_ids},
        )
        if result.get('resolved'):
            room._mulligan_deadline = None
            record_room_replay_keyframe(room, 'mulligan_done')
            _stamp_pending_interactions(room)
    finally:
        busy_lock.release()
    with _lock:
        _sync_room_action_timer_after_state_change(room)
    if result.get('resolved'):
        emit_turn_timer_update(room)
        emit_initial_pending_interaction(room)
    broadcast_game_state(room)


@socketio.on('confirm_opening_reveal')
@measure_socket_action('confirm_opening_reveal')
def on_confirm_opening_reveal(data=None):
    sid = request.sid
    data = socket_guard('confirm_opening_reveal', data, require_player=True, allow_empty=True)
    if data is None:
        return
    if _handle_ai_test_confirm_opening_reveal(sid):
        return
    with _lock:
        if sid not in players:
            return
        player = players[sid]
        room_id = player.get('room_id')
        if room_id is None or room_id not in rooms:
            return
        room = rooms[room_id]
        pidx = room.player_index(sid)
        if pidx < 0:
            return
        engine = room.engine
        if engine.opening_event_picks[pidx] is None:
            return
        if not all(pick is not None for pick in engine.opening_event_picks):
            schedule_pregame_state(room, pidx)
            return
        already_started = bool(getattr(engine, 'player_draft_started', [False] * len(room.player_sids))[pidx])
        if not already_started:
            _reset_pregame_deadline(room, pidx, 'event_reveal')
            ai_decision = capture_room_ai_training_decision(
                room,
                pidx,
                'confirm_opening_reveal',
                {},
            )
            engine.start_draft_for_player(pidx)
            record_room_replay_action(
                room,
                'confirm_opening_reveal',
                pidx,
                {},
                ai_decision=ai_decision,
            )
            record_room_replay_keyframe(room, 'draft_start')
        for pi in range(len(room.player_sids)):
            schedule_pregame_state(room, pi)


@socketio.on('reroll_opening_event')
@measure_socket_action('reroll_opening_event')
def on_reroll_opening_event(data=None):
    sid = request.sid
    data = socket_guard('reroll_opening_event', data, require_player=True, allow_empty=True)
    if data is None:
        return
    if _handle_ai_test_opening_reroll(sid):
        return
    with _lock:
        if sid not in players:
            return
        player = players[sid]
        room_id = player.get('room_id')
        if room_id is None or room_id not in rooms:
            return
        room = rooms[room_id]
        pidx = room.player_index(sid)
        if pidx < 0:
            return
        engine = room.engine
        ai_decision = capture_room_ai_training_decision(
            room,
            pidx,
            'reroll_opening_event',
            {},
        )
        success = engine.reroll_opening_event(pidx)
        if success:
            record_room_replay_action(
                room,
                'reroll_opening_event',
                pidx,
                {},
                ai_decision=ai_decision,
            )
            schedule_event_state(room, pidx)


@socketio.on('submit_event_sub_choice')
@measure_socket_action('submit_event_sub_choice')
def on_submit_event_sub_choice(data):
    sid = request.sid
    data = socket_guard('submit_event_sub_choice', data, require_player=True)
    if data is None:
        return
    try:
        sub_choice = validate_choice_payload(data.get('sub_choice'))
    except ValueError as exc:
        _security_illegal(sid, 'submit_event_sub_choice', str(exc))
        return
    if _handle_ai_test_event_sub_choice(sid, sub_choice):
        return
    room = None
    pidx = -1
    reject_reason = None
    resend_only = False
    should_start = False
    status_targets = []
    stale_completion = False
    recover_live_state = False
    with _lock:
        if sid not in players:
            return
        player = players[sid]
        room_id = player.get('room_id')
        if room_id is None or room_id not in rooms:
            return
        room = rooms[room_id]
        pidx = room.player_index(sid)
        if pidx < 0:
            return
        engine = room.engine
        reject_reason = _event_sub_choice_sequence_issue(engine, pidx)
        engine_phase = getattr(engine, 'phase', None)
        stale_completion = (
            reject_reason == 'already_ready'
            or (
                reject_reason == 'not_draft_phase'
                and engine_phase in ('playing', 'action', 'draw', 'response', 'choice', 'game_over')
            )
        )
        recover_live_state = stale_completion and engine_phase not in ('event_select', 'event_reveal', 'draft')
        if reject_reason is None and str(engine.opening_event_picks[pidx]) == '3':
            raw_ids = []
            if isinstance(sub_choice, dict):
                raw_ids = list(sub_choice.get('convert_def_ids') or sub_choice.get('def_ids') or [])
            remaining = [str(def_id) for def_id in list(engine.draft_picks[pidx] or [])]
            valid_ids = []
            for def_id in raw_ids[:5]:
                def_id = str(def_id)
                if def_id not in remaining or not engine._opening_light_source_allowed(def_id):
                    continue
                remaining.remove(def_id)
                valid_ids.append(def_id)
            sub_choice = {'convert_def_ids': valid_ids}
        if reject_reason is None and str(engine.opening_event_picks[pidx]) == '5':
            raw_ids = []
            if isinstance(sub_choice, dict):
                raw_ids = list(sub_choice.get('add_def_ids') or sub_choice.get('def_ids') or [])
            valid_ids = []
            for def_id in raw_ids[:1]:
                if engine._card_allowed_for_fated_draw(str(def_id)):
                    valid_ids.append(str(def_id))
            if len(valid_ids) != 1:
                resend_only = True
            else:
                sub_choice = {'add_def_ids': valid_ids}
        if reject_reason is None and not resend_only and str(engine.opening_event_picks[pidx]) == '11':
            available = list(engine.opening_event_topdeck_candidates(pidx)) if hasattr(engine, 'opening_event_topdeck_candidates') else []
            full_order = isinstance(sub_choice, dict) and 'deck_order_def_ids' in sub_choice
            if full_order:
                raw_ids = list(sub_choice.get('deck_order_def_ids') or [])
                required = len(available)
            else:
                raw_ids = list(sub_choice.get('topdeck_def_ids') or sub_choice.get('def_ids') or []) if isinstance(sub_choice, dict) else []
                required = min(3, len(available))
            valid_ids = []
            remaining = list(available)
            for def_id in raw_ids[:required]:
                def_id = str(def_id)
                if def_id not in remaining:
                    continue
                remaining.remove(def_id)
                valid_ids.append(def_id)
            if len(valid_ids) != required or len(raw_ids) != required:
                resend_only = True
            else:
                sub_choice = {
                    'deck_order_def_ids' if full_order else 'topdeck_def_ids': valid_ids,
                }
        if reject_reason is None and not resend_only:
            event_id_text = str(engine.opening_event_picks[pidx])
            # Built-in setup choices allow an explicit empty confirmation.
            if sub_choice is None and event_id_text in ('2', '3', '5', '8', '11'):
                sub_choice = {}
            if sub_choice is None and engine.needs_sub_choice(pidx):
                resend_only = True
            else:
                engine.opening_event_sub_choices[pidx] = sub_choice or {}
                _reset_pregame_deadline(room, pidx, 'sub_choice')
                record_room_replay_action(room, 'submit_event_sub_choice', pidx, {
                    'event_id': engine.opening_event_picks[pidx],
                    'sub_choice': sub_choice or {},
                })
                engine.player_ready[pidx] = True
                should_start = all(engine.player_ready[pi] for pi in range(len(room.player_sids)))
                status_targets = [pi for pi in range(len(room.player_sids)) if pi != pidx]

    if stale_completion:
        if recover_live_state:
            send_game_state_to(room, pidx)
        else:
            schedule_pregame_state(room, pidx, allow_sub_choice=True)
        return
    if reject_reason is not None:
        details = _pregame_security_details(room.engine, pidx, reject_reason)
        _security_record(
            'pregame_sequence',
            f'rejected out-of-order event sub-choice room={room.room_id} reason={reject_reason}',
            sid=sid,
            severity='high',
            extra=details,
        )
        soft_reject(
            sid,
            'submit_event_sub_choice',
            'PREGAME_SEQUENCE_INVALID',
            room=room,
            pidx=pidx,
        )
        schedule_pregame_state(room, pidx, allow_sub_choice=True)
        return
    if resend_only:
        schedule_pregame_state(room, pidx, allow_sub_choice=True)
        return
    if should_start:
        schedule_start_game(room)
    else:
        schedule_pregame_state(room, pidx)
        schedule_pregame_status_update(room, targets=status_targets)


AI_TEST_ACTION_DELAY_SECONDS = max(0.05, _env_float('GTN_AI_ACTION_DELAY_SECONDS', 0.38))
AI_TEST_CARD_DELAY_MIN_SECONDS = max(0.05, _env_float('GTN_AI_CARD_DELAY_MIN_SECONDS', 1.0))
AI_TEST_CARD_DELAY_MAX_SECONDS = max(
    AI_TEST_CARD_DELAY_MIN_SECONDS,
    _env_float('GTN_AI_CARD_DELAY_MAX_SECONDS', 2.0),
)
AI_TEST_PREGAME_DELAY_MIN_SECONDS = max(0.05, _env_float('GTN_AI_PREGAME_DELAY_MIN_SECONDS', 1.0))
AI_TEST_PREGAME_DELAY_MAX_SECONDS = max(
    AI_TEST_PREGAME_DELAY_MIN_SECONDS,
    _env_float('GTN_AI_PREGAME_DELAY_MAX_SECONDS', 4.0),
)
AI_TEST_RECENT_DECISION_LIMIT = max(3, min(12, _env_int('GTN_AI_RECENT_DECISION_LIMIT', 8)))
AI_TEST_MAX_CHAIN_ACTIONS = max(4, _env_int('GTN_AI_MAX_CHAIN_ACTIONS', 64))
# AI 死机防护网：连续这么多个 AI 动作后引擎状态指纹仍无变化（回合、日志、
# 选择窗口都没动），就用默认选项强制结算当前窗口。动作间有 ~450ms 可见
# 延迟，默认 12 意味着最快约 5 秒后自救，玩家不会再看到无限卡住的 AI 回合。
AI_TEST_STALL_ACTION_LIMIT = max(4, _env_int('GTN_AI_STALL_ACTION_LIMIT', 12))
# GB-406：AI 决策层连续失败这么多次后停止自动推进（兜底动作虽能推状态，
# 但决策一直挂意味着对局已不可信，继续跑只会高频刷状态、拒绝玩家操作）。
AI_TEST_DECISION_FAIL_LIMIT = max(3, _env_int('GTN_AI_DECISION_FAIL_LIMIT', 8))


def _ai_test_stall_fingerprint(engine):
    """AI 回合停滞检测指纹：任何真正推进对局的动作都会改变其中至少一项。"""
    pending = getattr(engine, 'pending_choice', None)
    if isinstance(pending, dict):
        pending_key = (
            str(pending.get('player_id') or ''),
            str(pending.get('choice_type') or ''),
            str(pending.get('choice_id') or pending.get('id') or ''),
        )
    else:
        pending_key = ()
    current = getattr(engine, 'current_player', None)
    current = int(current) if current in (0, 1) else -1
    return (
        int(getattr(engine, 'round_num', 0) or 0),
        current,
        len(getattr(engine, 'log', None) or []),
        pending_key,
    )


def _ai_test_action_target(action):
    payload = (action or {}).get('payload') or {}
    choice = payload.get('choice') if isinstance(payload.get('choice'), dict) else payload
    for key in ('target_player_id', 'target_player', 'target_id'):
        try:
            if choice.get(key) is not None:
                return int(choice[key])
        except (AttributeError, TypeError, ValueError):
            continue
    return None


def _ai_test_decision_summary(engine, player_id, action, decision_id, action_index):
    payload = (action or {}).get('payload') or {}
    kind = str((action or {}).get('kind') or '')
    card_def_id = ''
    if kind in ('play_card', 'respond') and payload.get('hand_slot') is not None:
        try:
            card_def_id = str(engine.players[player_id].hand[int(payload['hand_slot'])].def_id)
        except (AttributeError, IndexError, TypeError, ValueError):
            pass
    elif kind == 'use_trigger' and payload.get('equipment_slot') is not None:
        try:
            equipment = engine.players[player_id].equipment[int(payload['equipment_slot'])]
            card_def_id = str(equipment.card_instance.def_id)
        except (AttributeError, IndexError, TypeError, ValueError):
            pass
    target_player_id = _ai_test_action_target(action)
    return {
        'decision_id': decision_id,
        'action_index': int(action_index),
        'kind': kind,
        'card_def_id': card_def_id,
        'target_player_id': target_player_id,
        'target_relation': (
            'self' if target_player_id == int(player_id)
            else 'opponent' if target_player_id in (0, 1)
            else ''
        ),
    }


def _remember_ai_test_decision(meta, summary):
    if not isinstance(meta, dict) or summary.get('decision_id') is None:
        return
    recent = list(meta.get('recent_ai_decisions') or [])
    recent.append(dict(summary))
    meta['recent_ai_decisions'] = recent[-AI_TEST_RECENT_DECISION_LIMIT:]
    meta['latest_ai_decision_id'] = summary.get('decision_id')
    meta['latest_decision_id'] = summary.get('decision_id')


def _ai_test_visible_action_delay(action):
    if str((action or {}).get('kind') or '') == 'play_card':
        return random.uniform(AI_TEST_CARD_DELAY_MIN_SECONDS, AI_TEST_CARD_DELAY_MAX_SECONDS)
    return AI_TEST_ACTION_DELAY_SECONDS


def _ai_test_pregame_delay(action_kind='opening_event'):
    if action_kind == 'draft_pick':
        return random.uniform(AI_TEST_CARD_DELAY_MIN_SECONDS, AI_TEST_CARD_DELAY_MAX_SECONDS)
    return random.uniform(AI_TEST_PREGAME_DELAY_MIN_SECONDS, AI_TEST_PREGAME_DELAY_MAX_SECONDS)


def _ai_test_enabled_mod_filenames(disabled_mods):
    disabled = set(disabled_mods or [])
    return [
        mod.filename for mod in sort_mods_for_display(load_all_mods())
        if not mod.errors
        and mod_category(mod) == 'official'
        and mod.filename not in disabled
    ]


def _room_ai_training_enabled_mod_filenames(room):
    cached = getattr(room, '_ai_training_enabled_mod_filenames', None)
    if isinstance(cached, tuple):
        return list(cached)
    profile = dict(getattr(room, 'match_mod_profile', {}) or {})
    enabled = tuple(_ai_test_enabled_mod_filenames(profile.get('disabled_mods') or []))
    room._ai_training_enabled_mod_filenames = enabled
    return list(enabled)


def capture_room_ai_training_decision(room, actor, action_kind, payload=None):
    """Capture one pre-action human decision without involving the AI worker."""

    if not room_is_capture_eligible(room):
        return None
    before = int((getattr(room, '_ai_training_capture_stats', {}) or {}).get('failed', 0) or 0)
    snapshot = capture_human_training_decision(
        room,
        actor,
        action_kind,
        payload,
        enabled_mods=_room_ai_training_enabled_mod_filenames(room),
        game_root=os.path.dirname(os.path.abspath(__file__)),
    )
    after_stats = getattr(room, '_ai_training_capture_stats', {}) or {}
    after = int(after_stats.get('failed', 0) or 0)
    if after > before and (after == 1 or after & (after - 1) == 0):
        admin_event(
            'warning',
            f'ai_training_capture_failed count={after} error={after_stats.get("last_error", "")}',
            room_id=getattr(room, 'room_id', None),
        )
    return snapshot


def _ai_test_loadout_for_player(sid):
    # Phelren matches are vanilla-only: ignore the player's selected mod
    # combination and disable every package except the official vanilla set.
    disabled = {
        mod.filename
        for mod in load_all_mods()
        if mod.filename != VANILLA_MOD_FILENAME or mod.errors
    }
    loadout = build_mod_loadout(sorted(disabled), runtime_mode='1v1')
    return loadout, _ai_test_enabled_mod_filenames(disabled)


def _ai_test_match_key(meta):
    room = (meta or {}).get('replay_room') if isinstance(meta, dict) else None
    if isinstance(room, GameRoom):
        return room_match_key(room)
    return f"solo-ai:{str((meta or {}).get('session_id') or '')}"


def _ai_test_mod_payload(sid):
    player = players.get(sid) or {}
    keys = (
        'disabled_mods', 'mods_hash', 'loadout_hash', 'v2_loadout_hash',
        'v2_load_order', 'mods_list', 'entertainment_mods', 'mod_source',
        'community_mod_url', 'community_mod_hash', 'community_mod_name',
        'community_mods', 'beta_mode',
    )
    return {key: copy.deepcopy(player.get(key)) for key in keys if key in player}


def _create_ai_test_replay_room(sid, engine, meta, room_id=None):
    """Build the replay surface shared by the live AI room and its spectators."""
    engine._solo_history_disabled = True
    human_player_id = int(meta.get('human_player_id', 0))
    ai_player_id = int(meta.get('ai_player_id', 1))
    ai_sid = f"__phelren__:{str(meta.get('session_id') or secrets.token_hex(4))}"
    seat_sids = [ai_sid, ai_sid]
    seat_sids[human_player_id] = sid
    seat_sids[ai_player_id] = ai_sid
    room = GameRoom(
        room_id if room_id is not None else f"phelren:{str(meta.get('session_id') or secrets.token_hex(4))}",
        seat_sids,
        allowed_card_ids=getattr(engine, 'allowed_card_ids', None),
        mode='1v1',
        beta_mode=bool((players.get(sid) or {}).get('beta_mode')),
        ports=_ROOM_PORTS,
    )
    room.engine = engine
    room.created_at = float(meta.get('created_at_ts') or time.time())
    room.started_at = None
    room.ai_match = True
    room.ai_owner_sid = sid
    room.ai_human_player_id = human_player_id
    room.ai_player_id = ai_player_id
    room.ai_sid = ai_sid
    room.ai_policy_label = str(meta.get('policy_label') or 'Phelren V2.2')
    room.action_lock = _solo_action_lock_for_sid(sid)
    room.record_pregame_stats = False
    room.match_mod_profile = copy.deepcopy(_ai_test_mod_payload(sid))
    room.player_profiles[sid] = make_room_player_profile(
        players.get(sid) or {},
        sid=sid,
        player_index=human_player_id,
        room=room,
    )
    room.player_profiles[ai_sid] = make_room_player_profile(
        {
            'nickname': str(meta.get('ai_name') or 'Phelren'),
            'is_registered_user': False,
            'allow_guest_spectators': True,
            'mod_source': 'official',
            'avatar_kind': 'phelren',
        },
        sid=ai_sid,
        player_index=ai_player_id,
        room=room,
    )
    reset_room_replay(room)
    record_room_replay_keyframe(room, 'event_select_start')
    return room


def _ai_test_replay_room(sid):
    meta = ai_test_sessions.get(sid)
    room = meta.get('replay_room') if isinstance(meta, dict) else None
    return room if isinstance(room, GameRoom) else None


def _ai_test_public_engine_result(result):
    if not isinstance(result, dict):
        return result
    return {
        key: value
        for key, value in result.items()
        if not str(key).startswith('_')
    }


def _ai_test_replay_action_type(action_kind):
    kind = str(action_kind or '')
    if kind == 'respond':
        return 'response'
    if kind in ('select_choice', 'default_choice', 'submit_choice'):
        return 'resolve_choice'
    return kind


def _ai_test_enrich_replay_action_payload(engine, actor, action_kind, payload=None):
    data = copy.deepcopy(payload or {})
    kind = str(action_kind or '')
    try:
        actor = int(actor)
        player_state = engine.players[actor]
    except (AttributeError, IndexError, TypeError, ValueError):
        return data
    if kind in ('play_card', 'respond') and data.get('hand_slot') is not None:
        try:
            card = player_state.hand[int(data['hand_slot'])]
            data['card_instance_id'] = int(card.instance_id)
            data['def_id'] = str(card.def_id)
        except (AttributeError, IndexError, TypeError, ValueError):
            pass
    elif kind in ('play_card', 'respond') and data.get('card_instance_id') not in (None, ''):
        try:
            card = next(
                card for card in player_state.hand
                if str(card.instance_id) == str(data['card_instance_id'])
            )
            data['def_id'] = str(card.def_id)
        except (AttributeError, StopIteration, TypeError, ValueError):
            pass
    elif kind == 'use_trigger' and data.get('equipment_slot') is not None:
        try:
            equipment = player_state.equipment[int(data['equipment_slot'])]
            data['equipment_instance_id'] = int(equipment.card_instance.instance_id)
            data['def_id'] = str(equipment.card_instance.def_id)
        except (AttributeError, IndexError, TypeError, ValueError):
            pass
    elif kind == 'use_trigger' and data.get('equipment_instance_id') not in (None, ''):
        try:
            equipment = next(
                equipment for equipment in player_state.equipment
                if str(equipment.card_instance.instance_id) == str(data['equipment_instance_id'])
            )
            data['def_id'] = str(equipment.card_instance.def_id)
        except (AttributeError, StopIteration, TypeError, ValueError):
            pass
    target_player_id = _ai_test_action_target({'payload': data})
    if target_player_id is not None:
        data['target_player_id'] = target_player_id
    return data


def _record_ai_test_replay_action(sid, action_kind, actor, payload=None, result=None, engine=None):
    meta = ai_test_sessions.get(sid)
    room = _ai_test_replay_room(sid)
    current_engine = engine or solo_sessions.get(sid)
    if not meta or room is None or current_engine is None:
        return False
    room.engine = current_engine
    data = copy.deepcopy(payload or {})
    public_result = _ai_test_public_engine_result(result)
    if isinstance(public_result, dict):
        data['result'] = public_result
    data = enrich_replay_interaction_payload(
        room,
        data,
        public_result if isinstance(public_result, dict) else None,
    )
    record_room_replay_action(
        room,
        _ai_test_replay_action_type(action_kind),
        actor,
        data,
    )
    if not getattr(current_engine, 'game_over', False):
        completed_card = (
            str(action_kind or '') == 'play_card'
            and isinstance(public_result, dict)
            and (
                bool(public_result.get('needs_response'))
                or (
                    bool(public_result.get('success'))
                    and not public_result.get('needs_choice')
                    and not public_result.get('needs_v2_ui')
                    and not public_result.get('needs_ally_consent')
                )
            )
        )
        try:
            timer_actor = int(actor)
        except (TypeError, ValueError):
            timer_actor = actor
        with _lock:
            room.engine = current_engine
            timer_player = _sync_room_action_timer_after_state_change(room)
            if completed_card and timer_player == timer_actor:
                room.action_timer_remaining = max(
                    0.0,
                    float(room.action_timer_remaining or 0)
                    + float(ACTION_TURN_CARD_BONUS_SECONDS),
                )
    return True


def _flush_ai_test_human_replay_action(sid, engine, result):
    meta = ai_test_sessions.get(sid)
    pending = meta.get('_pending_human_replay_action') if isinstance(meta, dict) else None
    if not isinstance(pending, dict):
        return True
    accepted = result is not None
    if isinstance(result, dict):
        accepted = any(bool(result.get(key)) for key in (
            'success', 'needs_response', 'needs_choice', 'needs_v2_ui',
            'needs_ally_consent', 'cancelled',
        ))
    if not accepted:
        if meta.get('_pending_human_replay_action') is pending:
            meta.pop('_pending_human_replay_action', None)
        return True

    commit_token = str(pending.get('_phelren_replay_commit_token') or '')
    if not commit_token:
        commit_token = secrets.token_hex(12)
        pending['_phelren_replay_commit_token'] = commit_token
    room = _ai_test_replay_room(sid)

    def _already_committed():
        if room is None:
            return False
        actions = list(getattr(room, '_replay_actions', []) or [])
        if (
            getattr(room, '_history_recorded', False)
            or getattr(room, '_replay_truncated', False)
            or len(actions) >= REPLAY_MAX_ACTIONS
        ):
            if len(actions) >= REPLAY_MAX_ACTIONS:
                room._replay_truncated = True
            return True
        return any(
                str((action.get('payload') or {}).get('_phelren_replay_commit_token') or '')
                == commit_token
                for action in actions
                if isinstance(action, dict)
        )

    if not _already_committed():
        replay_payload = copy.deepcopy(pending.get('payload') or {})
        replay_payload['_phelren_replay_commit_token'] = commit_token
        if not _record_ai_test_replay_action(
            sid,
            pending.get('kind'),
            pending.get('actor'),
            replay_payload,
            result,
            engine=engine,
        ):
            return False
        if not _already_committed():
            return False
    if meta.get('_pending_human_replay_action') is pending:
        meta.pop('_pending_human_replay_action', None)
    return True


def _ai_test_pregame_common_payload(sid, engine, meta, timer_status=None):
    human_player_id = int(meta.get('human_player_id', 0))
    ai_player_id = int(meta.get('ai_player_id', 1))
    room = _ai_test_replay_room(sid)
    payload = {
        'solo': True,
        'ai_test': True,
        'mode': '1v1',
        'match_key': _ai_test_match_key(meta),
        'your_id': human_player_id,
        'enemy_ids': [ai_player_id],
        'player_names': list(getattr(engine, 'player_names', []) or []),
        'selected_opening_events': _selected_opening_event_names(engine),
        'room_chat_history': room_chat_history_for_sid(room, sid) if room is not None else [],
    }
    if room is not None:
        room.engine = engine
        payload['room_id'] = room.room_id
        payload['spectator_count'] = room_spectator_count(room)
        payload['spectator_players'] = room_spectator_players(room)
        status = timer_status or engine.get_player_status(human_player_id)
        payload.update(_pregame_timer_payload(room, human_player_id, status))
        payload.update(_watched_pregame_timer_payload(room, human_player_id))
        payload['player_skins'] = [
            player_skin_for_sid(player_sid, room) for player_sid in room.player_sids
        ]
        payload['player_skin_looks'] = [
            player_skin_look_for_sid(player_sid, room) for player_sid in room.player_sids
        ]
        payload['player_avatar_kinds'] = [
            player_avatar_kind_for_sid(player_sid, room) for player_sid in room.player_sids
        ]
        payload['ai_player_id'] = ai_player_id
    else:
        payload.update({
            'pregame_timer_remaining': None,
            'pregame_timer_total': None,
            'pregame_timer_status': timer_status,
            'pregame_timer_paused': False,
        })
    payload.update(instance_payload())
    payload.update(_ai_test_mod_payload(sid))
    return payload


def _emit_ai_test_phase(sid, meta, phase):
    payload = {
        'phase': phase,
        'solo': True,
        'ai_test': True,
        'mode': '1v1',
        'match_key': _ai_test_match_key(meta),
    }
    room = meta.get('replay_room') if isinstance(meta, dict) else None
    if isinstance(room, GameRoom):
        payload['room_id'] = room.room_id
    payload.update(instance_payload())
    payload.update(_ai_test_mod_payload(sid))
    socketio.emit('game_phase', payload, room=sid)


def _send_ai_test_event_select(sid, engine, meta):
    human_player_id = int(meta.get('human_player_id', 0))
    ai_player_id = int(meta.get('ai_player_id', 1))
    events = []
    for event in list(engine.opening_event_options[human_player_id] or []):
        payload = dict(event) if isinstance(event, dict) else event
        event_id = payload.get('id') if isinstance(payload, dict) else None
        if isinstance(payload, dict) and str(event_id).isdigit() and int(event_id) in GameEngine.OPENING_EVENTS:
            payload = event_text(int(event_id), payload)
        events.append(payload)
    payload = _ai_test_pregame_common_payload(sid, engine, meta, 'event_select')
    payload.update({
        'events': events,
        'others_selected': {
            ai_player_id: engine.opening_event_picks[ai_player_id] is not None,
        },
        'my_pick': engine.opening_event_picks[human_player_id],
        'magic_options': engine.opening_event_magic_options[human_player_id],
        'rerolls': engine.draft_rerolls[human_player_id],
        'draft_picks': engine.draft_picks[human_player_id],
        'your_status': engine.get_player_status(human_player_id),
    })
    socketio.emit('event_select', payload, room=sid)


def _send_ai_test_event_reveal(sid, engine, meta):
    human_player_id = int(meta.get('human_player_id', 0))
    picks = []
    for player_id, picked_id in enumerate(engine.opening_event_picks):
        picks.append({
            'player_id': player_id,
            'player_name': engine.player_names[player_id],
            'event': _opening_event_by_id(engine, picked_id),
            'ready': bool(engine.player_draft_started[player_id]),
        })
    payload = _ai_test_pregame_common_payload(sid, engine, meta, 'event_reveal')
    payload.update({
        'picks': picks,
        'my_pick': engine.opening_event_picks[human_player_id],
        'my_ready': bool(engine.player_draft_started[human_player_id]),
        'your_status': engine.get_player_status(human_player_id),
    })
    socketio.emit('event_reveal', payload, room=sid)


def _send_ai_test_draft_state(sid, engine, meta):
    human_player_id = int(meta.get('human_player_id', 0))
    ai_player_id = int(meta.get('ai_player_id', 1))
    target_count = engine.draft_target_count(human_player_id)
    payload = _ai_test_pregame_common_payload(sid, engine, meta)
    payload.update({
        'options': [card.to_dict() for card in (engine.draft_options[human_player_id] or [])],
        'picks': list(engine.draft_picks[human_player_id]),
        'setup_preview_cards': engine.preview_setup_cards(human_player_id),
        'rerolls': engine.draft_rerolls[human_player_id],
        'round': min(len(engine.draft_picks[human_player_id]) + 1, target_count),
        'total_rounds': target_count,
        'others_picks_count': {ai_player_id: len(engine.draft_picks[ai_player_id])},
        'others_status': {ai_player_id: engine.get_player_status(ai_player_id)},
        'others_total_rounds': {ai_player_id: engine.draft_target_count(ai_player_id)},
        'opponent_picks_count': len(engine.draft_picks[ai_player_id]),
        'your_status': engine.get_player_status(human_player_id),
    })
    socketio.emit('draft_state', payload, room=sid)


def _send_ai_test_sub_choice(sid, engine, meta):
    human_player_id = int(meta.get('human_player_id', 0))
    event_id = engine.opening_event_picks[human_player_id]
    selected_slot = next((
        slot for slot, event in enumerate(engine.opening_event_options[human_player_id] or [])
        if event and str(event.get('id')) == str(event_id)
    ), None)
    magic_options = []
    if selected_slot is not None:
        magic_options = engine.opening_event_magic_options[human_player_id][selected_slot]
    payload = _ai_test_pregame_common_payload(sid, engine, meta, 'sub_choice')
    payload.update({
        'event_id': event_id,
        'needs_sub_choice': engine.needs_sub_choice(human_player_id),
        'draft_picks': list(engine.draft_picks[human_player_id]),
        'fated_draw_pool': [
            CardInstance(def_id=def_id).to_dict()
            for def_id in engine.fated_draw_pool_defs()
        ] if str(event_id) == '5' else [],
        'magic_options': magic_options,
        'your_status': engine.get_player_status(human_player_id),
    })
    socketio.emit('event_sub_choice', payload, room=sid)


def send_ai_test_pregame_state(sid):
    with _lock:
        meta = ai_test_sessions.get(sid)
        engine = solo_sessions.get(sid)
        if not meta or engine is None:
            return False
        if _phelren_native_completion_unfinalized(meta):
            meta['_phelren_refresh_after_completion'] = True
            return False
        human_player_id = int(meta.get('human_player_id', 0))
        phase = str(getattr(engine, 'phase', '') or '')
        status = engine.get_player_status(human_player_id) if phase in ('event_select', 'event_reveal', 'draft') else ''
        if phase == 'event_select' and not all(
            pick is not None for pick in (getattr(engine, 'opening_event_picks', []) or [])
        ):
            status = 'event_select'
    if phase not in ('event_select', 'event_reveal', 'draft'):
        _emit_ai_test_phase(sid, meta, 'playing')
        send_solo_state_with_pending(sid, human_player_id)
        return True
    if status == 'event_select':
        _emit_ai_test_phase(sid, meta, 'event_select')
        _send_ai_test_event_select(sid, engine, meta)
    elif status == 'event_reveal':
        _emit_ai_test_phase(sid, meta, 'event_reveal')
        _send_ai_test_event_reveal(sid, engine, meta)
    elif status == 'sub_choice':
        _emit_ai_test_phase(sid, meta, 'draft')
        _send_ai_test_sub_choice(sid, engine, meta)
    else:
        _emit_ai_test_phase(sid, meta, 'draft')
        _send_ai_test_draft_state(sid, engine, meta)
    return True


def _emit_ai_test_pregame_timer_update(sid):
    with _lock:
        meta = ai_test_sessions.get(sid)
        engine = solo_sessions.get(sid)
        room = _ai_test_replay_room(sid)
        if not meta or engine is None or room is None:
            return False
        if getattr(engine, 'phase', None) not in ('event_select', 'event_reveal', 'draft'):
            return False
        human_player_id = int(meta.get('human_player_id', 0))
        status = engine.get_player_status(human_player_id)
        room.engine = engine
        payload = {
            'solo': True,
            'ai_test': True,
            'mode': '1v1',
            'room_id': room.room_id,
            'match_key': _ai_test_match_key(meta),
            'your_id': human_player_id,
            'your_status': status,
            **_pregame_timer_payload(room, human_player_id, status),
        }
        payload.update(_watched_pregame_timer_payload(room, human_player_id))
        payload.update(instance_payload())
    socketio.emit('pregame_timer_update', payload, room=sid)
    return True


def _emit_ai_test_turn_timer_update(sid):
    with _lock:
        meta = ai_test_sessions.get(sid)
        engine = solo_sessions.get(sid)
        room = _ai_test_replay_room(sid)
        if not meta or engine is None or room is None:
            return False
        room.engine = engine
        payload = {
            'solo': True,
            'ai_test': True,
            'mode': '1v1',
            'room_id': room.room_id,
            'match_key': _ai_test_match_key(meta),
            'phase': getattr(engine, 'phase', None),
            'current_player': getattr(engine, 'current_player', None),
            **_room_timer_payload(room),
        }
    socketio.emit('turn_timer_update', payload, room=sid)
    for spectator_sid in list(getattr(room, 'spectators', []) or []):
        if room_spectator_session_is_current(room, spectator_sid):
            socketio.emit('turn_timer_update', payload, room=spectator_sid)
    return True


def _tick_ai_test_match_timer(sid, now=None):
    now = time.time() if now is None else float(now)
    action_lock = _solo_action_lock_for_sid(sid)
    if not action_lock.acquire(blocking=False):
        return {'kind': 'guarded'}
    try:
        with _lock:
            meta = ai_test_sessions.get(sid)
            engine = solo_sessions.get(sid)
            room = _ai_test_replay_room(sid)
            if not meta or engine is None or room is None:
                return {'stop': True}
            if _phelren_native_completion_pending(meta):
                return {'kind': 'guarded'}
            room.engine = engine
            if getattr(engine, 'game_over', False):
                return {'stop': True}
            if _room_has_blocking_disconnect(room):
                return {'kind': 'paused_disconnect'}
            phase = str(getattr(engine, 'phase', '') or '')
            if phase in ('event_select', 'event_reveal', 'draft'):
                human_player_id = int(meta.get('human_player_id', 0))
                status = engine.get_player_status(human_player_id)
                timeout = _pregame_timeout_for_status(status, room, human_player_id)
                if timeout is None:
                    return {'kind': 'pregame', 'status': status, 'advanced': False}
                key = (human_player_id, status)
                deadline = room.pregame_deadlines.get(key)
                if deadline is None:
                    deadline = now + float(timeout)
                    room.pregame_deadlines[key] = deadline
                if now < float(deadline):
                    return {'kind': 'pregame', 'status': status, 'advanced': False}

                if status == 'event_select':
                    advanced = _auto_select_opening_event_locked(room, human_player_id)
                elif status == 'event_reveal':
                    advanced = _auto_confirm_opening_reveal_locked(room, human_player_id)
                    if advanced:
                        _ai_test_prepare_ai_draft(engine, meta)
                        _reset_pregame_deadline(room, int(meta.get('ai_player_id', 1)), 'event_reveal')
                elif status == 'drafting':
                    advanced = _auto_complete_draft_locked(room, human_player_id)
                elif status == 'sub_choice':
                    advanced = _auto_submit_event_sub_choice_locked(room, human_player_id)
                else:
                    advanced = False

                started = False
                error = ''
                if advanced and all(bool(value) for value in engine.player_ready):
                    started, error = _ai_test_start_game_if_ready(engine, meta)
                return {
                    'kind': 'pregame',
                    'status': status,
                    'advanced': bool(advanced),
                    'started': bool(started),
                    'error': error,
                    'schedule_ai': bool(advanced and _ai_test_pending_pregame_action(engine, meta)),
                }
            if phase == 'action':
                return {
                    'kind': 'action',
                    'expired': bool(_tick_room_action_timer_locked(room, now)),
                }
            _sync_room_action_timer_after_state_change(room, now)
            return {'kind': 'other'}
    finally:
        action_lock.release()


def _expire_ai_test_action_turn(sid):
    action_lock = _solo_action_lock_for_sid(sid)
    if not action_lock.acquire(blocking=False):
        return False
    try:
        with _lock:
            meta = ai_test_sessions.get(sid)
            engine = solo_sessions.get(sid)
            room = _ai_test_replay_room(sid)
            if not meta or engine is None or room is None:
                return False
            if _phelren_native_completion_pending(meta):
                return False
            if (
                getattr(engine, 'game_over', False)
                or getattr(engine, 'phase', None) != 'action'
                or _room_action_timer_paused(engine, room)
            ):
                return False
            player_id = int(getattr(engine, 'current_player', -1))
            if player_id not in (0, 1):
                return False

        def _timeout_action():
            pending_choice = getattr(engine, 'pending_choice', None)
            if isinstance(pending_choice, dict) and _pending_player_id(pending_choice, player_id) == player_id:
                engine.resolve_choice(player_id, {'cancelled': True})
                if getattr(engine, 'pending_choice', None) is not None:
                    return {'success': False, 'error': 'pending_choice'}
            pending_ui = getattr(engine, 'pending_v2_ui', None)
            if isinstance(pending_ui, dict) and _pending_player_id(pending_ui, player_id) == player_id:
                request_id = str(pending_ui.get('request_id') or '')
                if request_id:
                    _cancel_v2_ui_timeout(('solo', sid), request_id)
                engine.handle_v2_ui_response(
                    player_id,
                    request_id,
                    {'button': 'cancel', 'values': {}},
                )
                if getattr(engine, 'pending_v2_ui', None) is not None:
                    return {'success': False, 'error': 'pending_v2_ui'}
            return engine.end_turn(player_id)

        result, _ = _solo_mutate_engine(
            sid,
            engine,
            _timeout_action,
            record_history=False,
        )
        if not isinstance(result, dict) or not result.get('success'):
            return False
        _record_ai_test_replay_action(
            sid,
            'end_turn',
            player_id,
            {'auto': True},
            result,
            engine=engine,
        )
        send_solo_state_with_pending(sid, player_id)
        return True
    except Exception as exc:
        admin_event('error', f'Phelren turn timeout failed: {exc}', sid=sid)
        return False
    finally:
        action_lock.release()


def _run_ai_test_match_timer(sid):
    try:
        while True:
            try:
                socketio.sleep(max(0.25, ROOM_TIMER_TICK_SECONDS))
            except Exception:
                time.sleep(max(0.25, ROOM_TIMER_TICK_SECONDS))
            tick = _tick_ai_test_match_timer(sid)
            if tick.get('stop'):
                return
            if tick.get('kind') == 'pregame':
                if tick.get('started') or tick.get('advanced') or tick.get('error'):
                    _finish_ai_test_pregame_action(
                        sid,
                        started=bool(tick.get('started')),
                        error=str(tick.get('error') or ''),
                    )
                    if tick.get('schedule_ai') and not tick.get('started'):
                        schedule_ai_test_pregame(sid)
                else:
                    _emit_ai_test_pregame_timer_update(sid)
            elif tick.get('kind') == 'action':
                if tick.get('expired'):
                    _expire_ai_test_action_turn(sid)
                else:
                    _emit_ai_test_turn_timer_update(sid)
    finally:
        with _lock:
            meta = ai_test_sessions.get(sid)
            if meta:
                meta['timer_running'] = False


def schedule_ai_test_match_timer(sid):
    with _lock:
        meta = ai_test_sessions.get(sid)
        if (
            not meta
            or meta.get('timer_running')
            or _phelren_native_completion_pending(meta)
        ):
            return False
        meta['timer_running'] = True
    _start_socket_background_task(_run_ai_test_match_timer, sid)
    return True


def _ai_test_prepare_ai_draft(engine, meta):
    ai_player_id = int(meta.get('ai_player_id', 1))
    if not engine.player_draft_started[ai_player_id]:
        if not engine.start_draft_for_player(ai_player_id):
            raise RuntimeError('AI 无法开始选牌')


def _ai_test_start_game_if_ready(engine, meta):
    if not all(bool(value) for value in engine.player_ready):
        return False, ''
    validator = getattr(engine, 'validate_pregame_ready', None)
    if callable(validator):
        valid, reason, details = validator()
        if not valid:
            return False, f'{reason}: {details}'
    if hasattr(engine, 'log'):
        engine.log = []
    if hasattr(engine, '_log_compaction_floor'):
        engine._log_compaction_floor = 0
    if engine.start_game(mulligan=False) is False:
        return False, '引擎拒绝开始对局'
    human_player_id = int(meta.get('human_player_id', 0))
    meta['diagnostic_metadata'].update({
        'opening_events': list(engine.opening_event_picks),
        'human_draft': list(engine.draft_picks[human_player_id]),
        'ai_draft': list(engine.draft_picks[int(meta.get('ai_player_id', 1))]),
    })
    meta['pregame_complete'] = True
    room = meta.get('replay_room')
    if isinstance(room, GameRoom):
        room.engine = engine
        room.started_at = time.time()
        _sync_room_action_timer_after_state_change(room)
        record_room_replay_keyframe(room, 'game_start')
    return True, ''


def _ai_test_pending_pregame_action(engine, meta):
    ai_player_id = int(meta.get('ai_player_id', 1))
    phase = str(getattr(engine, 'phase', '') or '')
    if phase == 'event_select' and engine.opening_event_picks[ai_player_id] is None:
        return 'opening_event'
    if phase == 'draft' and engine.player_draft_started[ai_player_id]:
        if len(engine.draft_picks[ai_player_id]) < engine.draft_target_count(ai_player_id):
            return 'draft_pick'
    return ''


def _run_ai_test_pregame(sid):
    try:
        while True:
            with _lock:
                meta = ai_test_sessions.get(sid)
                engine = solo_sessions.get(sid)
                if not meta or engine is None:
                    return
                pending_action = _ai_test_pending_pregame_action(engine, meta)
            if not pending_action:
                return

            socketio.sleep(_ai_test_pregame_delay(pending_action))
            action_lock = _solo_action_lock_for_sid(sid)
            if not action_lock.acquire(timeout=2.0):
                continue
            started = False
            error = ''
            try:
                with _lock:
                    meta = ai_test_sessions.get(sid)
                    engine = solo_sessions.get(sid)
                    if not meta or engine is None:
                        return
                    if _phelren_native_completion_pending(meta):
                        continue
                    pending_action = _ai_test_pending_pregame_action(engine, meta)
                    if not pending_action:
                        continue
                    ai_player_id = int(meta.get('ai_player_id', 1))
                    if pending_action == 'opening_event':
                        event_id = meta.get('ai_opening_event_id')
                        if event_id is None or not engine.select_opening_event(ai_player_id, event_id):
                            raise RuntimeError('AI 配装倾向选择失败')
                        room = _ai_test_replay_room(sid)
                        if room is not None:
                            _reset_pregame_deadline(room, ai_player_id, 'event_select')
                        _record_ai_test_replay_action(
                            sid,
                            'select_opening_event',
                            ai_player_id,
                            {'event_id': event_id},
                            {'success': True},
                            engine=engine,
                        )
                    else:
                        options = list(engine.draft_options[ai_player_id] or [])
                        if not options:
                            engine._generate_draft_options_for_player(ai_player_id)
                            options = list(engine.draft_options[ai_player_id] or [])
                        if not options:
                            raise RuntimeError('AI 没有可选择的牌')
                        pick_index = len(engine.draft_picks[ai_player_id])
                        rng = random.Random(
                            int(meta.get('seed', 0))
                            ^ 0x47544E
                            ^ ((pick_index + 1) * 0x9E3779B1)
                        )
                        selected = options[rng.randrange(len(options))]
                        result = engine.draft_pick(ai_player_id, selected.def_id)
                        success = bool(result.get('success')) if isinstance(result, dict) else bool(result)
                        if not success:
                            raise RuntimeError(f'AI 无法选择卡牌 {selected.def_id}')
                        room = _ai_test_replay_room(sid)
                        if room is not None:
                            _add_draft_pick_time_bonus(room, ai_player_id)
                        _record_ai_test_replay_action(
                            sid,
                            'draft_pick',
                            ai_player_id,
                            {'def_id': selected.def_id},
                            result if isinstance(result, dict) else {'success': True},
                            engine=engine,
                        )
                        if len(engine.draft_picks[ai_player_id]) >= engine.draft_target_count(ai_player_id):
                            if room is not None:
                                _reset_pregame_deadline(room, ai_player_id, 'drafting')
                            if engine.needs_sub_choice(ai_player_id):
                                engine.opening_event_sub_choices[ai_player_id] = _default_event_sub_choice(
                                    engine,
                                    ai_player_id,
                                )
                                if room is not None:
                                    _reset_pregame_deadline(room, ai_player_id, 'sub_choice')
                            engine.player_ready[ai_player_id] = True
                            started, error = _ai_test_start_game_if_ready(engine, meta)
                    meta['pregame_action_index'] = int(meta.get('pregame_action_index', 0)) + 1
            except Exception as exc:
                error = f'AI 选择失败：{exc}'
            finally:
                action_lock.release()

            _finish_ai_test_pregame_action(sid, started=started, error=error)
            if started or error:
                return
    finally:
        with _lock:
            meta = ai_test_sessions.get(sid)
            if meta:
                meta['pregame_ai_running'] = False


def schedule_ai_test_pregame(sid):
    with _lock:
        meta = ai_test_sessions.get(sid)
        engine = solo_sessions.get(sid)
        if (
            not meta
            or engine is None
            or meta.get('pregame_ai_running')
            or _phelren_native_completion_pending(meta)
        ):
            return False
        if not _ai_test_pending_pregame_action(engine, meta):
            return False
        meta['pregame_ai_running'] = True
    _start_socket_background_task(_run_ai_test_pregame, sid)
    return True


def _create_ai_test_engine(sid, human_player_id, seed=0, ai_health=None):
    player = players.get(sid) or {}
    loadout, enabled_mods = _ai_test_loadout_for_player(sid)
    allowed_ids = set(loadout.get('allowed_card_ids') or ())
    if runtime_card_pool_issue(allowed_ids, '1v1'):
        raise ValueError('当前官方模组组合无法完成1v1选牌')
    human_name = str(player.get('nickname') or 'Player')
    ai_name = 'Phelren'
    names = [ai_name, ai_name]
    names[int(human_player_id)] = human_name
    engine = GameEngine()
    engine.available_builtin_setup_card_ids = apply_runtime_content_filter(BUILTIN_SETUP_CARD_IDS, '1v1')
    apply_v2_loadout_to_engine(engine, loadout, '1v1')
    engine.allowed_card_ids = apply_runtime_content_filter(allowed_ids, '1v1')
    engine.player_names = names
    # AI 入口自选血量（仅 AI 一侧；start_game 初始化血量时生效）
    validated_health = _validate_ai_test_health(ai_health)
    if validated_health is not None:
        engine.player_health_overrides = {1 - int(human_player_id): validated_health}
    engine.start_event_select_first()
    ai_player_id = 1 - int(human_player_id)
    ai_options = [event for event in (engine.opening_event_options[ai_player_id] or []) if event]
    if not ai_options:
        raise ValueError('AI 没有可选择的配装倾向')
    selected_event = random.Random(int(seed) ^ 0x4149).choice(ai_options)
    return engine, loadout, enabled_mods, human_name, ai_name, selected_event.get('id')


def _ai_test_pregame_context(sid):
    with _lock:
        meta = ai_test_sessions.get(sid)
        engine = solo_sessions.get(sid)
        if not meta or engine is None:
            return None
        if getattr(engine, 'phase', None) not in ('event_select', 'event_reveal', 'draft'):
            return None
        return meta, engine, int(meta.get('human_player_id', 0))


def _finish_ai_test_pregame_action(sid, started=False, error=''):
    if error:
        socketio.emit('server_error', {'message': error}, room=sid)
    if started:
        with _lock:
            meta = ai_test_sessions.get(sid)
        if meta:
            _emit_ai_test_phase(sid, meta, 'playing')
        send_solo_state_with_pending(sid)
    else:
        send_ai_test_pregame_state(sid)


def _handle_ai_test_select_opening_event(sid, event_id):
    context = _ai_test_pregame_context(sid)
    if context is None:
        return False
    action_lock = _try_acquire_solo_action(sid, 'select_opening_event')
    if action_lock is None:
        return True
    error = ''
    try:
        meta, engine, human_player_id = context
        if engine.get_player_status(human_player_id) != 'event_select':
            error = '当前不能选择配装倾向'
        else:
            offered = {
                str(event.get('id')) for event in (engine.opening_event_options[human_player_id] or [])
                if event and event.get('id') is not None
            }
            if str(event_id) not in offered or not engine.select_opening_event(human_player_id, event_id):
                error = '无法选择该配装倾向'
            else:
                room = _ai_test_replay_room(sid)
                if room is not None:
                    _reset_pregame_deadline(room, human_player_id, 'event_select')
                _record_ai_test_replay_action(
                    sid,
                    'select_opening_event',
                    human_player_id,
                    {'event_id': event_id},
                    {'success': True},
                    engine=engine,
                )
    finally:
        action_lock.release()
    _finish_ai_test_pregame_action(sid, error=error)
    return True


def _handle_ai_test_confirm_opening_reveal(sid):
    context = _ai_test_pregame_context(sid)
    if context is None:
        return False
    action_lock = _try_acquire_solo_action(sid, 'confirm_opening_reveal')
    if action_lock is None:
        return True
    error = ''
    schedule_pregame = False
    try:
        meta, engine, human_player_id = context
        if engine.get_player_status(human_player_id) != 'event_reveal':
            error = '当前不能进入选牌阶段'
        elif not all(pick is not None for pick in engine.opening_event_picks):
            error = '正在等待 AI 选择配装倾向'
        elif not engine.start_draft_for_player(human_player_id):
            error = '无法开始选牌'
        else:
            room = _ai_test_replay_room(sid)
            if room is not None:
                _reset_pregame_deadline(room, human_player_id, 'event_reveal')
            _ai_test_prepare_ai_draft(engine, meta)
            if room is not None:
                _reset_pregame_deadline(room, int(meta.get('ai_player_id', 1)), 'event_reveal')
            _record_ai_test_replay_action(
                sid,
                'confirm_opening_reveal',
                human_player_id,
                {},
                {'success': True},
                engine=engine,
            )
            schedule_pregame = True
    except Exception as exc:
        error = f'AI 选牌失败：{exc}'
    finally:
        action_lock.release()
    _finish_ai_test_pregame_action(sid, error=error)
    if schedule_pregame and not error:
        schedule_ai_test_pregame(sid)
    return True


def _handle_ai_test_draft_pick(sid, def_id):
    context = _ai_test_pregame_context(sid)
    if context is None:
        return False
    action_lock = _try_acquire_solo_action(sid, 'draft_pick')
    if action_lock is None:
        return True
    started = False
    error = ''
    try:
        meta, engine, human_player_id = context
        if engine.get_player_status(human_player_id) != 'drafting':
            error = '当前不能选择卡牌'
        else:
            offered = [card.def_id for card in (engine.draft_options[human_player_id] or [])]
            if def_id not in offered:
                error = '这张牌不在当前选项中'
            else:
                result = engine.draft_pick(human_player_id, def_id)
                success = bool(result.get('success')) if isinstance(result, dict) else bool(result)
                if not success:
                    error = '无法选择这张牌'
                else:
                    room = _ai_test_replay_room(sid)
                    if room is not None:
                        _add_draft_pick_time_bonus(room, human_player_id)
                    _record_ai_test_replay_action(
                        sid,
                        'draft_pick',
                        human_player_id,
                        {'def_id': def_id},
                        result if isinstance(result, dict) else {'success': True},
                        engine=engine,
                    )
                    if len(engine.draft_picks[human_player_id]) >= engine.draft_target_count(human_player_id):
                        if room is not None:
                            _reset_pregame_deadline(room, human_player_id, 'drafting')
                        if not engine.needs_sub_choice(human_player_id):
                            engine.player_ready[human_player_id] = True
                            started, error = _ai_test_start_game_if_ready(engine, meta)
    except Exception as exc:
        error = f'选择卡牌失败：{exc}'
    finally:
        action_lock.release()
    _finish_ai_test_pregame_action(sid, started=started, error=error)
    return True


def _handle_ai_test_opening_reroll(sid):
    context = _ai_test_pregame_context(sid)
    if context is None:
        return False
    action_lock = _try_acquire_solo_action(sid, 'reroll_opening_event')
    if action_lock is None:
        return True
    error = ''
    try:
        _, engine, human_player_id = context
        if not engine.reroll_opening_event(human_player_id):
            error = '无法刷新配装倾向'
        else:
            _record_ai_test_replay_action(
                sid,
                'reroll_opening_event',
                human_player_id,
                {},
                {'success': True},
                engine=engine,
            )
    finally:
        action_lock.release()
    _finish_ai_test_pregame_action(sid, error=error)
    return True


def _handle_ai_test_draft_reroll(sid):
    context = _ai_test_pregame_context(sid)
    if context is None:
        return False
    action_lock = _try_acquire_solo_action(sid, 'draft_reroll')
    if action_lock is None:
        return True
    error = ''
    try:
        _, engine, human_player_id = context
        result = engine.draft_reroll(human_player_id)
        success = bool(result.get('success')) if isinstance(result, dict) else bool(result)
        if not success:
            error = '无法刷新：当前不是选牌阶段或刷新次数已用完'
        else:
            _record_ai_test_replay_action(
                sid,
                'draft_reroll',
                human_player_id,
                {},
                result if isinstance(result, dict) else {'success': True},
                engine=engine,
            )
    finally:
        action_lock.release()
    _finish_ai_test_pregame_action(sid, error=error)
    return True


def _handle_ai_test_event_sub_choice(sid, sub_choice):
    context = _ai_test_pregame_context(sid)
    if context is None:
        return False
    action_lock = _try_acquire_solo_action(sid, 'submit_event_sub_choice')
    if action_lock is None:
        return True
    started = False
    error = ''
    try:
        meta, engine, human_player_id = context
        if engine.get_player_status(human_player_id) != 'sub_choice':
            error = '当前没有待处理的配装选择'
        else:
            previous_choice = engine.opening_event_sub_choices[human_player_id]
            engine.opening_event_sub_choices[human_player_id] = sub_choice or {}
            engine.player_ready[human_player_id] = True
            room = _ai_test_replay_room(sid)
            if room is not None:
                _reset_pregame_deadline(room, human_player_id, 'sub_choice')
            _record_ai_test_replay_action(
                sid,
                'submit_event_sub_choice',
                human_player_id,
                {'sub_choice': copy.deepcopy(sub_choice or {})},
                {'success': True},
                engine=engine,
            )
            started, error = _ai_test_start_game_if_ready(engine, meta)
            if error:
                engine.player_ready[human_player_id] = False
                engine.opening_event_sub_choices[human_player_id] = previous_choice
    except Exception as exc:
        error = f'配装处理失败：{exc}'
    finally:
        action_lock.release()
    _finish_ai_test_pregame_action(sid, started=started, error=error)
    return True


def _ai_test_outcome(engine, human_player_id, reason='game_over'):
    winner = getattr(engine, 'winner', None)
    if winner not in (0, 1):
        alive = [idx for idx, ps in enumerate(getattr(engine, 'players', []) or []) if ps.health > 0]
        winner = alive[0] if len(alive) == 1 else None
    return {
        'reason': str(reason),
        'winner': winner,
        'human_player_id': int(human_player_id),
        'human_won': winner == int(human_player_id),
        'rounds': int(getattr(engine, 'round_num', 0) or 0),
    }


def _finalize_ai_test_replay(sid, engine, meta, reason='game_over'):
    if not DB_AVAILABLE or not getattr(engine, 'game_over', False):
        return None
    if meta.get('replay_saved') and isinstance(meta.get('match_summary'), dict):
        return meta['match_summary']
    if meta.get('_replay_save_in_progress'):
        return meta.get('match_summary')
    room = meta.get('replay_room')
    if not isinstance(room, GameRoom):
        return None
    meta['_replay_save_in_progress'] = True
    try:
        room.engine = engine
        names = list(getattr(engine, 'player_names', []) or [])
        while len(names) < 2:
            names.append('Phelren' if len(names) == int(meta.get('ai_player_id', 1)) else 'Player')
        winner = getattr(engine, 'winner', None)
        if winner not in (0, 1):
            alive = [
                index for index, player_state in enumerate(getattr(engine, 'players', []) or [])
                if int(getattr(player_state, 'health', 0) or 0) > 0
            ]
            winner = alive[0] if len(alive) == 1 else None
        winner_name = names[winner] if winner in (0, 1) else 'draw'
        human_player_id = int(meta.get('human_player_id', 0))
        human_profile = players.get(sid) or room.player_profiles.get(sid) or {}
        try:
            human_user_id = int(human_profile.get('user_id') or 0) or None
        except (TypeError, ValueError):
            human_user_id = None
        player_ids = [None, None]
        player_ids[human_player_id] = human_user_id
        started_ts = room.started_at or room.created_at
        ended_at = iso_now()
        mod_profile = dict(room.match_mod_profile or {})
        summary = {
            'room_id': room.room_id,
            'mode': '1v1',
            'match_kind': 'phelren',
            'ai_match': True,
            'ai_name': str(meta.get('ai_name') or 'Phelren'),
            'ai_policy_label': str(meta.get('policy_label') or 'Phelren V2.2'),
            'players': names[:2],
            'player_ids': player_ids,
            'winner_name': winner_name,
            'winner_index': winner,
            'rounds': int(getattr(engine, 'round_num', 0) or 0),
            'phase': str(getattr(engine, 'phase', '') or ''),
            'result': 'draw' if winner is None else 'win',
            'reason': str(reason or 'game_over'),
            'started_at': datetime.fromtimestamp(started_ts, timezone.utc).isoformat(timespec='seconds').replace('+00:00', 'Z'),
            'ended_at': ended_at,
            'duration_seconds': max(0, int(time.time() - started_ts)),
            'mod_source': mod_profile.get('mod_source') or 'official',
            'mod_hash': mod_profile.get('loadout_hash') or mod_profile.get('mods_hash') or '',
            'community_mod_url': mod_profile.get('community_mod_url') or '',
            'community_mod_name': mod_profile.get('community_mod_name') or '',
            'community_mods': list(mod_profile.get('community_mods') or []),
            'entertainment_mods': list(mod_profile.get('entertainment_mods') or []),
            'valid_for_ranking': False,
            'ranking_invalid_reason': 'phelren_ai_match',
            'replay_prefix': 'P',
            'draft_card_ids_by_player': [
                list(cards or []) for cards in (getattr(engine, 'draft_picks', []) or [])[:2]
            ],
            'opening_event_ids_by_player': [
                str(event_id) if event_id is not None else ''
                for event_id in (getattr(engine, 'opening_event_picks', []) or [])[:2]
            ],
        }
        actions = getattr(room, '_replay_actions', []) or []
        if not actions or actions[-1].get('type') != 'game_over':
            record_room_replay_action(room, 'game_over', None, {
                'result': summary['result'],
                'winner_name': winner_name,
                'winner_index': winner,
            })
        match_id = meta.get('match_id')
        if not match_id:
            match_id = save_match_summary(summary)
            meta['match_id'] = int(match_id)
        replay_id = save_replay_snapshot(
            int(match_id),
            {**summary, 'replay': room_replay_data(room)},
            card_defs=CARD_DEFS,
            game_version=GAME_VERSION,
        )
        summary['match_id'] = int(match_id)
        summary['replay_id'] = int(replay_id)
        summary['replay_ref'] = format_replay_id(replay_id, 'P')
        meta['match_summary'] = summary
        meta['replay_id'] = int(replay_id)
        meta['replay_saved'] = True
        room._match_summary = summary
        room._history_recorded = True
        return summary
    except Exception as exc:
        meta['replay_save_error'] = f'{type(exc).__name__}: {exc}'
        admin_event('error', f'failed to persist Phelren replay: {exc}', sid=sid)
        return None
    finally:
        meta['_replay_save_in_progress'] = False


def _finish_ai_test_diagnostics(meta, outcome=None):
    if not isinstance(meta, dict) or not meta.get('session_id'):
        return
    try:
        result = get_local_ai_worker().finish(
            session_id=str(meta['session_id']),
            outcome=dict(outcome or {}),
        )
        meta['diagnostic_export'] = result.get('export')
    except Exception as exc:
        admin_event('error', f'AI diagnostic finish failed: {exc}')


def _maybe_finish_ai_test_session(sid, engine, reason='game_over'):
    meta = ai_test_sessions.get(sid)
    if not meta:
        return
    if getattr(engine, 'game_over', False) and not meta.get('replay_saved'):
        _finalize_ai_test_replay(sid, engine, meta, reason)
    if meta.get('diagnostic_finished'):
        return
    meta['diagnostic_finished'] = True
    outcome = _ai_test_outcome(engine, meta.get('human_player_id', 0), reason)
    _start_socket_background_task(_finish_ai_test_diagnostics, meta, outcome)


def _ai_test_fallback_action(engine, ai_player_id):
    pending = getattr(engine, 'pending_response', None)
    if isinstance(pending, dict):
        return engine.handle_response(ai_player_id, None), 'respond', {'hand_slot': None}
    pending = getattr(engine, 'pending_choice', None)
    if isinstance(pending, dict):
        choice = engine._default_choice_for_pending(pending)
        if not isinstance(choice, dict):
            choice = {'cancelled': True}
        return engine.resolve_choice(ai_player_id, choice), 'resolve_choice', {'choice': choice}
    pending = getattr(engine, 'pending_v2_ui', None)
    if isinstance(pending, dict):
        payload = {
            'request_id': str(pending.get('request_id') or ''),
            'button': 'cancel',
            'values': {},
        }
        return engine.handle_v2_ui_response(
            ai_player_id,
            payload['request_id'],
            payload,
        ), 'v2_ui_response', payload
    return engine.end_turn(ai_player_id), 'end_turn', {}


def _wait_for_ai_test_action_lock(sid):
    """Yield until the human action that scheduled this AI turn is committed."""

    action_lock = _solo_action_lock_for_sid(sid)
    started = time.monotonic()
    reported_wait = False
    while True:
        acquired = action_lock.acquire(blocking=False)
        with _lock:
            meta = ai_test_sessions.get(sid)
            engine = solo_sessions.get(sid)
            if not meta or engine is None:
                if acquired:
                    action_lock.release()
                return None
            native_pending = _phelren_native_completion_pending(meta)
            ai_player_id = int(meta.get('ai_player_id', 1))
            if (
                getattr(engine, 'game_over', False)
                or _solo_decision_player(engine) != ai_player_id
            ):
                meta['thinking'] = False
                if acquired:
                    action_lock.release()
                return None
        if acquired and not native_pending:
            return action_lock
        if acquired:
            action_lock.release()
        if not reported_wait and time.monotonic() - started >= 5.0:
            reported_wait = True
            admin_event(
                'warning',
                'Phelren waited more than 5 seconds for the session action lock',
                sid=sid,
            )
        try:
            socketio.sleep(0.05)
        except Exception:
            time.sleep(0.05)


def _run_ai_test_turn(sid):
    action_lock = _wait_for_ai_test_action_lock(sid)
    if action_lock is None:
        return
    try:
        for _ in range(AI_TEST_MAX_CHAIN_ACTIONS):
            stop_reason = None
            with _lock:
                meta = ai_test_sessions.get(sid)
                engine = solo_sessions.get(sid)
                if not meta or engine is None:
                    return
                ai_player_id = int(meta.get('ai_player_id', 1))
                if getattr(engine, 'game_over', False):
                    meta['thinking'] = False
                    stop_reason = 'game_over'
                elif _solo_decision_player(engine) != ai_player_id:
                    meta['thinking'] = False
                    stop_reason = 'human_decision'
                else:
                    action_seed = int(meta.get('seed', 0)) + int(meta.get('action_index', 0))
                    session_id = str(meta.get('session_id') or '')
                    enabled_mods = list(meta.get('enabled_mods') or [])
                    session_metadata = dict(meta.get('diagnostic_metadata') or {})
            if stop_reason == 'game_over':
                _maybe_finish_ai_test_session(sid, engine)
                action_lock.release()
                action_lock = None
                send_solo_state(sid)
                return
            if stop_reason == 'human_decision':
                # The browser may act as soon as it receives this state.  Do not
                # advertise the human turn while the AI still owns the action
                # lock, otherwise a fast click is rejected as ACTION_BUSY and
                # can leave the client waiting for an acknowledgement forever.
                action_lock.release()
                action_lock = None
                send_solo_state_with_pending(sid)
                return
            try:
                decision_engine = engine
                updated_engine, result = get_local_ai_worker().decide_and_execute(
                    engine,
                    session_id=session_id,
                    player_id=ai_player_id,
                    seed=action_seed,
                    enabled_mods=enabled_mods,
                    session_metadata=session_metadata,
                )
                if not isinstance(updated_engine, GameEngine):
                    raise LocalAiBridgeError('worker returned an invalid engine type')
                updated_engine._solo_history_disabled = True
                raw_action = dict(result.get('action') or {})
                raw_kind = str(raw_action.get('kind') or '')
                replay_payload = _ai_test_enrich_replay_action_payload(
                    decision_engine,
                    ai_player_id,
                    raw_kind,
                    raw_action.get('payload') or {},
                )
                engine_result = (result.get('step_info') or {}).get('engine_result')
                decision_summary = _ai_test_decision_summary(
                    decision_engine,
                    ai_player_id,
                    raw_action,
                    result.get('decision_id'),
                    int(meta.get('action_index', 0)),
                )
                with _lock:
                    if solo_sessions.get(sid) is not engine or ai_test_sessions.get(sid) is not meta:
                        return
                    solo_sessions[sid] = updated_engine
                    engine = updated_engine
                    meta['action_index'] = int(meta.get('action_index', 0)) + 1
                    _remember_ai_test_decision(meta, decision_summary)
                    meta['last_ai_elapsed_ms'] = result.get('elapsed_ms')
                    meta['last_ai_action'] = result.get('action')
                _record_ai_test_replay_action(
                    sid,
                    raw_kind,
                    ai_player_id,
                    replay_payload,
                    engine_result,
                    engine=updated_engine,
                )
                # AI 死机防护网：worker 侧已修掉 selection-only 跨请求丢进度
                # 的死循环根因，这里再兜一层——无论 worker 将来出什么回归，
                # 连续无进展的动作到达阈值后强制用默认选项推进，对局绝不
                # 可能永远卡在 AI 回合。
                stall_fp = _ai_test_stall_fingerprint(engine)
                with _lock:
                    meta['_ai_decision_fail_streak'] = 0
                    if meta.get('_ai_stall_fp') == stall_fp:
                        meta['_ai_stall_count'] = int(meta.get('_ai_stall_count', 0)) + 1
                    else:
                        meta['_ai_stall_fp'] = stall_fp
                        meta['_ai_stall_count'] = 0
                    stalled = int(meta.get('_ai_stall_count', 0)) >= AI_TEST_STALL_ACTION_LIMIT
                if stalled:
                    admin_event('warning', 'AI 回合长时间无进展，已用默认选项强制推进', sid=sid)
                    try:
                        fallback_result, fallback_kind, fallback_payload = _ai_test_fallback_action(
                            engine, ai_player_id,
                        )
                        _record_ai_test_replay_action(
                            sid,
                            fallback_kind,
                            ai_player_id,
                            fallback_payload,
                            fallback_result,
                            engine=engine,
                        )
                        with _lock:
                            meta['action_index'] = int(meta.get('action_index', 0)) + 1
                            meta['_ai_stall_fp'] = None
                            meta['_ai_stall_count'] = 0
                    except Exception as stall_exc:
                        admin_event('error', f'AI stall force-progress failed: {stall_exc}', sid=sid)
            except Exception as exc:
                admin_event('error', f'AI local decision failed: {type(exc).__name__}: {exc}', sid=sid)
                # GB-406（Phelren 无限刷新复发）：决策层持续异常时，兜底动作
                # 仍在推进状态广播——链上限耗尽又立刻 reschedule，玩家侧表现
                # 为界面高频刷新且自己的操作全被拒。决策失败连续达到阈值就
                # 停车：交还控制权并明确报错，不再自动续跑。
                with _lock:
                    meta['_ai_decision_fail_streak'] = int(meta.get('_ai_decision_fail_streak', 0)) + 1
                    fail_streak = int(meta['_ai_decision_fail_streak'])
                if fail_streak >= AI_TEST_DECISION_FAIL_LIMIT:
                    with _lock:
                        meta['thinking'] = False
                        meta['last_ai_error'] = str(exc)
                    admin_event(
                        'warning',
                        f'AI 决策连续失败 {fail_streak} 次，已暂停自动推进（sid={sid}）',
                        sid=sid,
                    )
                    socketio.emit('server_error', {
                        'message': 'AI 决策连续失败，已暂停自动行动；可稍后再试或投降本局。',
                    }, room=sid)
                    send_solo_state(sid)
                    return
                try:
                    fallback_result, fallback_kind, fallback_payload = _ai_test_fallback_action(engine, ai_player_id)
                    _record_ai_test_replay_action(
                        sid,
                        fallback_kind,
                        ai_player_id,
                        fallback_payload,
                        fallback_result,
                        engine=engine,
                    )
                    with _lock:
                        meta['action_index'] = int(meta.get('action_index', 0)) + 1
                        meta['last_ai_error'] = str(exc)
                        meta['last_ai_action'] = {'kind': 'fallback', 'payload': {}}
                except Exception as fallback_exc:
                    with _lock:
                        meta['thinking'] = False
                    socketio.emit('server_error', {
                        'message': f'AI 操作失败：{fallback_exc}',
                    }, room=sid)
                    send_solo_state(sid)
                    return
            socketio.sleep(_ai_test_visible_action_delay(meta.get('last_ai_action')))
            with _lock:
                current_meta = ai_test_sessions.get(sid)
                current_engine = solo_sessions.get(sid)
                game_over = bool(current_engine and getattr(current_engine, 'game_over', False))
                human_decision = bool(
                    current_meta
                    and current_engine
                    and _solo_decision_player(current_engine) != int(current_meta.get('ai_player_id', 1))
                )
                if current_meta and (game_over or human_decision):
                    current_meta['thinking'] = False
            if game_over:
                _maybe_finish_ai_test_session(sid, current_engine)
                action_lock.release()
                action_lock = None
                send_solo_state(sid)
                return
            if human_decision:
                action_lock.release()
                action_lock = None
                send_solo_state_with_pending(sid)
                return
            send_solo_state(sid)
        with _lock:
            meta = ai_test_sessions.get(sid)
            engine = solo_sessions.get(sid)
            if meta:
                meta['thinking'] = False
        # 连击上限耗尽时若仍是 AI 的决策回合，不能只「暂停」——那等于把对局
        # 永久卡死（玩家点任何操作都会被 AI_THINKING 拒绝之外还无 AI 推进）。
        # 用默认选项强推一步再提示，让对局总能继续。
        if (
            isinstance(meta, dict)
            and engine is not None
            and not getattr(engine, 'game_over', False)
            and _solo_decision_player(engine) == int(meta.get('ai_player_id', 1))
            # GB-406：决策层正在连续失败时不再自动续跑，避免兜底+重调度
            # 变成高频刷新循环；由断路器报错后交还控制权。
            and int(meta.get('_ai_decision_fail_streak', 0)) < AI_TEST_DECISION_FAIL_LIMIT
        ):
            try:
                fallback_result, fallback_kind, fallback_payload = _ai_test_fallback_action(
                    engine, int(meta.get('ai_player_id', 1)),
                )
                _record_ai_test_replay_action(
                    sid,
                    fallback_kind,
                    int(meta.get('ai_player_id', 1)),
                    fallback_payload,
                    fallback_result,
                    engine=engine,
                )
                with _lock:
                    meta['action_index'] = int(meta.get('action_index', 0)) + 1
                # 锁外调度下一轮（schedule_ai_test_turn 自身取 _lock，不可重入）
                schedule_ai_test_turn(sid)
            except Exception as cap_exc:
                admin_event('error', f'AI chain-cap force-progress failed: {cap_exc}', sid=sid)
        socketio.emit('server_error', {'message': 'AI 连续操作过多，已强制推进当前行动'}, room=sid)
        send_solo_state(sid)
    finally:
        if action_lock is not None:
            action_lock.release()


def schedule_ai_test_turn(sid):
    with _lock:
        meta = ai_test_sessions.get(sid)
        engine = solo_sessions.get(sid)
        if not meta or engine is None or meta.get('thinking'):
            return False
        if _phelren_native_completion_pending(meta):
            return False
        if getattr(engine, 'game_over', False):
            _maybe_finish_ai_test_session(sid, engine)
            return False
        if _solo_decision_player(engine) != int(meta.get('ai_player_id', 1)):
            return False
        meta['thinking'] = True
    _start_socket_background_task(_run_ai_test_turn, sid)
    return True


def _record_ai_test_human_action(sid, engine, action_kind, payload=None):
    with _lock:
        meta = ai_test_sessions.get(sid)
        identity = _phelren_action_identity_locked(sid) if meta else None
    if not meta or engine is None or identity is None:
        return False
    human_player_id = int(meta.get('human_player_id', 0))
    if _solo_decision_player(engine, human_player_id) != human_player_id:
        return False
    staged_action = {
        'kind': str(action_kind),
        'actor': human_player_id,
        'payload': _ai_test_enrich_replay_action_payload(
            engine,
            human_player_id,
            action_kind,
            payload,
        ),
    }
    with _lock:
        current = _find_phelren_identity_locked(identity)
        if current is None or current[2] is not engine:
            return False
        current_sid, meta, _engine, _room = current
        if _phelren_native_completion_pending(meta):
            return False
        completion = _new_phelren_call_completion()
        completion['staging'] = True
        completion['owner_greenlet_id'] = threading.get_ident()
        meta['_phelren_native_completion'] = completion
        meta['_pending_human_replay_action'] = staged_action
        _arm_phelren_completion_watchdog(identity, completion)

    if eventlet is not None:
        owner_greenlet = eventlet.getcurrent()
        if hasattr(owner_greenlet, 'link'):
            owner_greenlet.link(
                _reject_staged_phelren_call_on_owner_exit,
                identity,
                completion,
            )
    try:
        result = get_local_ai_worker().record_external(
            engine,
            session_id=str(meta.get('session_id') or ''),
            player_id=human_player_id,
            action={'kind': str(action_kind), 'payload': dict(payload or {})},
            seed=int(meta.get('seed', 0)) + int(meta.get('action_index', 0)),
            actor_kind='human',
            session_metadata=dict(meta.get('diagnostic_metadata') or {}),
        )
        meta['latest_recorded_decision_id'] = result.get('decision_id')
        meta['action_index'] = int(meta.get('action_index', 0)) + 1
    except Exception as exc:
        admin_event('error', f'AI human decision record failed: {exc}', sid=current_sid)
    except BaseException:
        _reject_incomplete_phelren_call(identity, completion)
        raise
    return True


def _start_ai_test_session(sid, ai_health=None):
    global _next_room_id
    action_lock = _try_acquire_solo_action(sid, 'ai_1v1_start')
    if action_lock is None:
        with _lock:
            ai_test_starting.discard(sid)
        socketio.emit('ai_1v1_status', {
            'status': 'error',
            'message': '上一项操作尚未完成，请稍后重试',
        }, room=sid)
        return
    installed_session = False
    try:
        get_local_ai_worker().start()
        with _lock:
            player = players.get(sid)
            if sid not in ai_test_starting:
                return
            if not player or player.get('status') != 'lobby' or player.get('room_id') is not None:
                raise RuntimeError('玩家已离开大厅，已取消 Phelren 对局')
            if not _is_registered_ai_player_locked(sid):
                raise RuntimeError('请登录账号后再与 Phelren 对战')
        human_player_id = secrets.randbelow(2)
        seed = secrets.randbits(31)
        engine, loadout, enabled_mods, human_name, ai_name, ai_opening_event_id = _create_ai_test_engine(
            sid,
            human_player_id,
            seed,
            ai_health=ai_health,
        )
        session_id = f'ai-{int(time.time())}-{secrets.token_hex(4)}'
        created_at_ts = time.time()
        meta = {
            'session_id': session_id,
            'created_at_ts': created_at_ts,
            'seed': seed,
            'human_player_id': human_player_id,
            'ai_player_id': 1 - human_player_id,
            'human_name': human_name,
            'ai_name': ai_name,
            'ai_health': _validate_ai_test_health(ai_health),
            'enabled_mods': enabled_mods,
            'action_index': 0,
            'thinking': False,
            'ai_opening_event_id': ai_opening_event_id,
            'pregame_action_index': 0,
            'pregame_ai_running': False,
            'recent_ai_decisions': [],
            'latest_ai_decision_id': None,
            'policy_label': 'Phelren V2.2',
            'diagnostic_metadata': {
                'mode': 'formal_1v1_local_test',
                'human_seat': human_player_id,
                'official_mods': enabled_mods,
                'loadout_hash': str(loadout.get('loadout_hash') or ''),
                'ai_health': _validate_ai_test_health(ai_health),
            },
        }
        with _lock:
            player = players.get(sid)
            if sid not in ai_test_starting:
                return
            if not player or player.get('status') != 'lobby' or player.get('room_id') is not None:
                raise RuntimeError('玩家已离开大厅，已取消 Phelren 对局')
            if not _is_registered_ai_player_locked(sid):
                raise RuntimeError('请登录账号后再与 Phelren 对战')
            room_id = _next_room_id
            _next_room_id += 1
            room = _create_ai_test_replay_room(sid, engine, meta, room_id=room_id)
            meta['replay_room'] = room
            clear_pending_match_invites_for_sids_locked([sid])
            tutorial_sessions.discard(sid)
            ai_test_sessions[sid] = meta
            solo_sessions[sid] = engine
            rooms[room_id] = room
            if sid in players:
                players[sid]['status'] = 'in_game'
                players[sid]['room_id'] = room_id
            installed_session = True
            admin_event(
                'game',
                f'room {room_id} created mode=1v1 ai=Phelren: {human_name} vs {ai_name}',
                room_id=room_id,
            )
        broadcast_lobby()
        send_ai_test_pregame_state(sid)
        socketio.emit('ai_1v1_status', {
            'status': 'ready',
            'session_id': session_id,
        }, room=sid)
        schedule_ai_test_match_timer(sid)
        schedule_ai_test_pregame(sid)
    except Exception as exc:
        if installed_session:
            with _lock:
                _drop_solo_session_locked(sid)
                if sid in players:
                    players[sid]['status'] = 'lobby'
                    players[sid]['room_id'] = None
            broadcast_lobby()
        admin_event('error', f'AI test start failed: {type(exc).__name__}: {exc}', sid=sid)
        socketio.emit('ai_1v1_status', {
            'status': 'error',
            'message': str(exc),
        }, room=sid)
        socketio.emit('server_error', {'message': f'AI 测试启动失败：{exc}'}, room=sid)
    finally:
        with _lock:
            ai_test_starting.discard(sid)
        action_lock.release()


def _start_ai_test_background_task(sid, ai_health=None):
    thread = threading.Thread(
        target=_start_ai_test_session,
        args=(sid, ai_health),
        name=f'ai-test-start-{str(sid)[-8:]}',
        daemon=True,
    )
    thread.start()


def _ai_test_active_sids_locked():
    active = set(ai_test_starting)
    for session_sid in ai_test_sessions:
        engine = solo_sessions.get(session_sid)
        if engine is not None and not (
            getattr(engine, 'game_over', False)
            or getattr(engine, 'phase', '') == 'game_over'
        ):
            active.add(session_sid)
    return active


def _ai_test_active_count_locked():
    return len(_ai_test_active_sids_locked())


def _is_registered_ai_player_locked(sid):
    player = players.get(sid) or {}
    return bool(player.get('is_registered_user') and player.get('user_id'))


def _ai_public_match_enabled():
    return bool(GTN_AI_1V1_TEST_ENABLED and GTN_AI_PUBLIC_ENTRY_ENABLED)


def _emit_ai_public_entry_disabled(sid):
    socketio.emit('ai_1v1_status', {
        'status': 'error',
        'code': AI_TEMPORARILY_DISABLED_CODE,
        'message': AI_TEMPORARILY_DISABLED_MESSAGE,
    }, room=sid)


def _validate_ai_test_health(value):
    """AI 入口自选血量：50-1000 整数，非法输入返回 None。"""
    try:
        parsed = int(value)
    except (TypeError, ValueError):
        return None
    if 50 <= parsed <= 1000:
        return parsed
    return None


def _queue_ai_test_start(sid, ai_health=None):
    if not _ai_public_match_enabled():
        _emit_ai_public_entry_disabled(sid)
        return False
    with _lock:
        player = players.get(sid)
        if not player or player.get('status') != 'lobby' or player.get('room_id') is not None:
            socketio.emit('server_error', {'message': '只有在大厅中才能开始 Phelren 对局'}, room=sid)
            return False
        if not _is_registered_ai_player_locked(sid):
            socketio.emit('ai_1v1_status', {
                'status': 'error',
                'code': 'account_required',
                'message': '请登录账号后再与 Phelren 对战',
            }, room=sid)
            return False
        if sid in ai_test_starting:
            socketio.emit('ai_1v1_status', {'status': 'loading'}, room=sid)
            return True
        if _ai_test_active_count_locked() >= GTN_AI_1V1_MAX_ACTIVE:
            socketio.emit('ai_1v1_status', {
                'status': 'error',
                'code': 'capacity',
                'message': 'Phelren 当前正在对战，请稍后再试',
                'capacity': GTN_AI_1V1_MAX_ACTIVE,
            }, room=sid)
            return False
        ai_test_starting.add(sid)
    socketio.emit('ai_1v1_status', {'status': 'loading'}, room=sid)
    try:
        _start_ai_test_background_task(sid, ai_health=_validate_ai_test_health(ai_health))
    except Exception as exc:
        with _lock:
            ai_test_starting.discard(sid)
        socketio.emit('ai_1v1_status', {
            'status': 'error',
            'message': str(exc),
        }, room=sid)
        return False
    return True


@socketio.on('ai_1v1_start')
def on_ai_1v1_start(data=None):
    sid = request.sid
    data = socket_guard('ai_1v1_start', data, require_player=True, allow_empty=True)
    if data is None:
        return
    if not _ai_public_match_enabled():
        _emit_ai_public_entry_disabled(sid)
        return
    with _lock:
        registered = _is_registered_ai_player_locked(sid)
    if not registered:
        _security_illegal(sid, 'ai_1v1_start', '登录账号方可开始 AI 对局')
        socketio.emit('ai_1v1_status', {
            'status': 'error',
            'code': 'account_required',
            'message': '请登录账号后再与 Phelren 对战',
        }, room=sid)
        return
    if reject_new_match_if_draining([sid], 'ai_1v1_start'):
        socketio.emit('ai_1v1_status', {
            'status': 'error',
            'message': '服务器正在更新，暂时不能开始新对局',
        }, room=sid)
        return
    ai_health_raw = (data or {}).get('ai_health')
    if ai_health_raw is not None and _validate_ai_test_health(ai_health_raw) is None:
        socketio.emit('ai_1v1_status', {
            'status': 'error',
            'message': 'AI 血量必须是 50-1000 的整数',
        }, room=sid)
        return
    _queue_ai_test_start(sid, ai_health=ai_health_raw)


@socketio.on('ai_1v1_rematch')
def on_ai_1v1_rematch(data=None):
    sid = request.sid
    data = socket_guard('ai_1v1_rematch', data, require_player=True, allow_empty=True)
    if data is None:
        return
    if not _ai_public_match_enabled():
        _emit_ai_public_entry_disabled(sid)
        return
    with _lock:
        registered = _is_registered_ai_player_locked(sid)
    if not registered:
        _security_illegal(sid, 'ai_1v1_rematch', '登录账号方可开始 AI 对局')
        socketio.emit('ai_1v1_status', {
            'status': 'error',
            'code': 'account_required',
            'message': '请登录账号后再与 Phelren 对战',
        }, room=sid)
        return
    if reject_new_match_if_draining([sid], 'ai_1v1_rematch'):
        socketio.emit('ai_1v1_status', {
            'status': 'error',
            'message': '服务器正在更新，暂时不能开始新对局',
        }, room=sid)
        return
    action_lock = _try_acquire_solo_action(sid, 'ai_1v1_rematch')
    if action_lock is None:
        return
    should_queue = False
    try:
        with _lock:
            player = players.get(sid)
            engine = solo_sessions.get(sid)
            if not player or sid not in ai_test_sessions or engine is None:
                socketio.emit('server_error', {'message': '当前没有 Phelren 对局'}, room=sid)
                return
            if not getattr(engine, 'game_over', False):
                socketio.emit('server_error', {'message': '对局尚未结束'}, room=sid)
                return
            _drop_solo_session_locked(sid)
            player['room_id'] = None
            player['status'] = 'lobby'
            should_queue = True
    finally:
        action_lock.release()
    if should_queue:
        ai_health_raw = (data or {}).get('ai_health')
        if ai_health_raw is not None and _validate_ai_test_health(ai_health_raw) is None:
            socketio.emit('ai_1v1_status', {
                'status': 'error',
                'message': 'AI 血量必须是 50-1000 的整数',
            }, room=sid)
            return
        _queue_ai_test_start(sid, ai_health=ai_health_raw)


@socketio.on('ai_1v1_mark_decision')
def on_ai_1v1_mark_decision(data=None):
    sid = request.sid
    data = socket_guard('ai_1v1_mark_decision', data, require_player=True, allow_empty=True)
    if data is None:
        return
    with _lock:
        meta = ai_test_sessions.get(sid)
        recent = list((meta or {}).get('recent_ai_decisions') or [])
    if not meta:
        emit('server_error', {'message': '当前没有 AI 测试对局'})
        return
    decision_id = data.get('decision_id')
    if decision_id is None:
        decision_id = meta.get('latest_ai_decision_id')
    allowed_ids = {item.get('decision_id') for item in recent}
    if decision_id not in allowed_ids:
        emit('server_error', {'message': '该 AI 操作已不在最近记录中'})
        return
    try:
        result = get_local_ai_worker().mark(
            session_id=str(meta.get('session_id') or ''),
            decision_id=decision_id,
            label=str(data.get('label') or 'review'),
            note=str(data.get('note') or ''),
        )
        emit('ai_1v1_decision_marked', result)
    except Exception as exc:
        emit('server_error', {'message': f'标记失败：{exc}'})


@socketio.on('solo_start')
def on_solo_start(data):
    sid = request.sid
    data = socket_guard('solo_start', data, require_player=False)
    if data is None:
        return
    if reject_new_match_if_draining([sid], 'solo_start'):
        return
    try:
        deck0 = validate_solo_deck_entries(data.get('deck0', []), name='deck0')
        deck1 = validate_solo_deck_entries(data.get('deck1', []), name='deck1')
    except ValueError as exc:
        _security_illegal(sid, 'solo_start', str(exc))
        emit('server_error', {'message': '训练场牌组必须各为0-50张'})
        return
    disabled_mods = ensure_valid_disabled_mods(normalize_disabled_mods_with_default(data.get('disabled_mods') if data else None))
    action_lock = _try_acquire_solo_action(sid, 'solo_start')
    if action_lock is None:
        return
    try:
        def _prepare_solo_start():
            # 训练场是按模组折叠的沙盒：全部已安装的官方模组都可用于配牌，
            # 不再看当前模式（天梯/娱乐）里哪些模组是启用的，因此这里不传
            # 玩家侧的 disabled_mods。运行时禁卡表仍在下面的内容过滤里生效。
            try:
                requested_community = _community_request_fields(data or {})
                if requested_community.get('mod_source') == 'community':
                    community_fields, community_mod = resolve_community_loadout(data or {})
                    loadout = build_mod_loadout(
                        [],
                        community_mod=community_mod,
                        community_hash=community_fields.get('community_mod_hash', ''),
                        runtime_mode='solo',
                    )
                else:
                    loadout = _cached_official_solo_loadout([])
            except Exception as exc:
                return {'error': f'训练场模组加载失败: {exc}'}
            allowed_card_ids = set(loadout.get('allowed_card_ids') or [])

            def _valid_entry(entry):
                def_id = entry.get('def_id') if isinstance(entry, dict) else entry
                return def_id in CARD_DEFS and def_id in allowed_card_ids

            if any(not _valid_entry(entry) for entry in deck0 + deck1):
                return {'error': '训练场牌组中包含当前不可用的卡牌'}
            engine = _new_solo_engine(loadout=loadout)
            training_decks = (
                [_build_solo_card(entry) for entry in deck0],
                [_build_solo_card(entry) for entry in deck1],
            )
            engine._begin_action_work_budget(SOLO_ACTION_WORK_BUDGET)
            try:
                started = engine.start_game(
                    skip_pregame_validation=True, mulligan=False, training_decks=training_decks,
                )
                if started:
                    _settle_training_automatic_responses(engine)
            finally:
                engine._end_action_work_budget()
            if not started:
                return {'error': '训练场创建失败'}
            engine._solo_training_revision = 0
            init_solo_history(engine)
            return {
                'engine': engine,
                'allowed_card_ids': allowed_card_ids,
            }

        ok, prepared = _solo_safe_cpu_call(
            sid,
            'solo_start',
            _prepare_solo_start,
        )
        if not ok or not prepared:
            return
        if prepared.get('error'):
            emit('server_error', {'message': prepared['error']})
            return
        engine = prepared.get('engine')
        allowed_card_ids = prepared.get('allowed_card_ids') or set()
        if engine is None:
            emit('server_error', {'message': '训练场创建失败'})
            return
        old_ai_meta = None
        with _lock:
            if (
                _SOLO_ACTION_LOCKS.get(sid) is not action_lock
                or not socketio.server.manager.is_connected(sid, '/')
            ):
                return
            player = players.get(sid)
            if player and (
                player.get('spectating_room') is not None
                or (player.get('room_id') is not None and sid not in ai_test_sessions)
            ):
                emit('server_error', {'message': '请先离开当前对局再开始训练'})
                return
            clear_pending_match_invites_for_sids_locked([sid])
            tutorial_sessions.discard(sid)
            old_ai_meta = ai_test_sessions.pop(sid, None)
            solo_sessions[sid] = engine
            if sid in players:
                players[sid]['disabled_mods'] = disabled_mods
                players[sid]['allowed_card_ids'] = allowed_card_ids
                players[sid]['status'] = 'solo'
        if old_ai_meta:
            _start_socket_background_task(
                _finish_ai_test_diagnostics,
                old_ai_meta,
                {'reason': 'replaced_by_solo'},
            )
        socketio.emit('game_phase', {'phase': 'playing', 'solo': True}, room=sid)
        send_solo_state_with_pending(sid)
    finally:
        action_lock.release()


@socketio.on('tutorial_start')
def on_tutorial_start(data=None):
    sid = request.sid
    data = socket_guard('tutorial_start', data, require_player=False, allow_empty=True)
    if data is None:
        return
    if reject_new_match_if_draining([sid], 'tutorial_start'):
        return
    deck0 = [
        'Basic', 'Rose', 'Leaf', 'Bubble', 'Bone',
        'Fission', 'Triangle', 'Basic', 'Basic', 'Fusion',
        'Rose', 'Leaf', 'Basic', 'Bone', 'Bubble',
    ]
    deck1 = [
        'Basic', 'Battery', 'Leaf', 'Basic', 'Bone',
        'Stinger', 'Fire', 'Disc', 'Bubble', 'Mine',
        'Basic', 'Bone', 'Mark', 'Sewage', 'MagicBubble',
    ]
    tutorial_allowed = apply_runtime_content_filter(CARD_DEFS.keys(), 'tutorial')
    action_lock = _try_acquire_solo_action(sid, 'tutorial_start')
    if action_lock is None:
        return
    try:
        def _create_tutorial_engine():
            engine = create_solo_engine(
                deck0,
                deck1,
                None,
                None,
                None,
                None,
                player_names=['你', '练习对手'],
                start_label='新手教程开始',
            )
            engine.tutorial_progress = {key: False for key in TUTORIAL_PROGRESS_KEYS}
            engine.players[0].health = min(int(engine.players[0].max_health), 90)
            engine.players[0].elixir = max(int(engine.players[0].elixir), 5)
            engine.allowed_card_ids = tutorial_allowed
            for ps in engine.players:
                ps.deck = [card for card in ps.deck if card.def_id in tutorial_allowed]
            return engine

        ok, engine = _solo_safe_cpu_call(sid, 'tutorial_start', _create_tutorial_engine)
        if not ok or engine is None:
            return
        old_ai_meta = None
        with _lock:
            clear_pending_match_invites_for_sids_locked([sid])
            old_ai_meta = ai_test_sessions.pop(sid, None)
            tutorial_sessions.add(sid)
            solo_sessions[sid] = engine
            if sid in players:
                players[sid]['status'] = 'tutorial'
        if old_ai_meta:
            _start_socket_background_task(
                _finish_ai_test_diagnostics,
                old_ai_meta,
                {'reason': 'replaced_by_tutorial'},
            )
        socketio.emit('game_phase', {'phase': 'playing', 'solo': True, 'tutorial': True}, room=sid)
        send_solo_state(sid, 0)
    finally:
        action_lock.release()


def _pick_tutorial_bot_card(engine):
    if engine.current_player != 1 or engine.phase != 'action' or engine.game_over:
        return None
    ps = engine.players[1]
    if sum(ps.cards_played_this_turn.values()) >= 1:
        return None
    safe_card_ids = {'Basic', 'Bone', 'Stinger', 'Battery'}
    order = ('thorn', 'root')
    for card_type in order:
        for card in ps.hand:
            card_def = card.card_def
            if card.def_id not in safe_card_ids or card_def.card_type != card_type:
                continue
            if card_def.card_type == 'guard':
                continue
            if card_def.card_type == 'root' and len(ps.equipment) >= 4:
                continue
            can_play, _ = engine.can_play_card(1, card)
            if can_play:
                return card
    return None


@socketio.on('tutorial_bot_action')
def on_tutorial_bot_action(data=None):
    sid = request.sid
    data = socket_guard('tutorial_bot_action', data, require_player=False, allow_empty=True, emit_error=False)
    if data is None:
        return
    action_lock, engine = _begin_solo_engine_action(sid, 'tutorial_bot_action')
    if action_lock is None:
        return
    try:
        if sid not in tutorial_sessions or engine.game_over:
            send_solo_state(sid, 0)
            return
        if engine.current_player != 1 or engine.pending_response is not None:
            send_solo_state(sid, 0)
            return

        def _bot_action():
            def _mutate():
                card = _pick_tutorial_bot_card(engine)
                if card is None:
                    return {'kind': 'end_turn', 'result': engine.end_turn(1)}
                result = engine.play_card(1, card.instance_id)
                if result.get('needs_choice'):
                    engine.end_turn(1)
                return {'kind': 'play', 'result': result}
            return _solo_mutate_engine(sid, engine, _mutate, record_history=False)[0]

        ok, outcome = _solo_safe_cpu_call(sid, 'tutorial_bot_action', _bot_action)
        if not ok:
            send_solo_state(sid, 0)
            return
        result = (outcome or {}).get('result') or {}
        send_solo_state(sid, 0)
        if result.get('needs_response'):
            emit_solo_response_request(
                sid,
                engine,
                1,
                result['card'],
                payload=(outcome or {}).get('_solo_response_request_payload'),
            )
    finally:
        action_lock.release()


@socketio.on('solo_play_card')
def on_solo_play_card(data):
    sid = request.sid
    data = socket_guard('solo_play_card', data, require_player=False)
    if data is None:
        return
    try:
        card_instance_id = validate_instance_id(data.get('card_instance_id'), name='card_instance_id')
        choice = validate_choice_payload(data.get('choice'))
        target_player_id = validate_int(data.get('target_player_id', -1), default=-1, minimum=-1, maximum=16, name='target_player_id')
    except ValueError as exc:
        _security_illegal(sid, 'solo_play_card', str(exc))
        return
    action_lock, engine = _begin_solo_engine_action(sid, 'solo_play_card')
    if action_lock is None:
        return
    try:
        pidx = engine.current_player
        if target_player_id >= 0:
            choice = dict(choice or {})
            choice.setdefault('target_player', target_player_id)
            choice.setdefault('target_player_id', target_player_id)
            choice.setdefault('target_id', target_player_id)
        _record_ai_test_human_action(sid, engine, 'play_card', {
            'card_instance_id': card_instance_id,
            'choice': dict(choice or {}),
            'target_player_id': target_player_id,
        })
        tutorial_card_before = _tutorial_card_before_action(engine, pidx, card_instance_id) if sid in tutorial_sessions else None

        def _play():
            def _mutate():
                result = engine.play_card(pidx, card_instance_id, choice)
                if sid in tutorial_sessions:
                    _tutorial_note_card_action(engine, pidx, tutorial_card_before, choice, result)
                    if result.get('needs_response') and pidx == 0:
                        engine.handle_response(1, None)
                        result = dict(result)
                        result['_tutorial_auto_responded'] = True
                return result
            return _solo_mutate_engine(sid, engine, _mutate)

        ok, outcome = _solo_safe_cpu_call(sid, 'solo_play_card', _play)
        if not ok or not outcome:
            send_solo_state(sid)
            return
        result, undo_snapshot = outcome
        if _is_ordinary_solo_training(sid):
            if any(result.get(key) for key in ('success', 'needs_response', 'needs_choice', 'needs_v2_ui')):
                _solo_commit_undo_snapshot(engine, undo_snapshot)
                send_solo_state_with_pending(sid, response_payload=result.get('_solo_response_request_payload'))
            else:
                emit('server_error', {'message': result.get('error', 'Operation failed')})
                send_solo_state(sid)
            return
        if result.get('needs_response'):
            _solo_commit_undo_snapshot(engine, undo_snapshot)
            if result.get('_tutorial_auto_responded'):
                send_solo_state(sid, 0)
                return
            send_solo_state(
                sid,
                _solo_response_view_perspective(
                    sid,
                    0 if sid in tutorial_sessions else 1 - pidx,
                ),
            )
            emit_solo_response_request(
                sid,
                engine,
                pidx,
                result['card'],
                payload=result.get('_solo_response_request_payload'),
            )
        elif result.get('needs_choice'):
            _solo_commit_undo_snapshot(engine, undo_snapshot)
            send_solo_state(sid)
            socketio.emit('choice_request', build_choice_request_payload(result), room=sid)
        elif result.get('needs_v2_ui'):
            _solo_commit_undo_snapshot(engine, undo_snapshot)
            send_solo_state(sid)
            emit_v2_ui_request_to_sid(sid, engine, ('solo', sid))
        elif result.get('success'):
            _solo_commit_undo_snapshot(engine, undo_snapshot)
            send_solo_state(sid)
        else:
            emit('server_error', {'message': result.get('error', 'Operation failed')})
    finally:
        action_lock.release()


@socketio.on('solo_response')
def on_solo_response(data):
    sid = request.sid
    data = socket_guard('solo_response', data, require_player=False, allow_empty=True)
    if data is None:
        return
    try:
        raw_card_id = data.get('card_instance_id') if data else None
        card_instance_id = None if raw_card_id in (None, '', 'none') else validate_instance_id(raw_card_id, name='card_instance_id', required=False)
    except ValueError as exc:
        _security_illegal(sid, 'solo_response', str(exc))
        return
    action_lock, engine = _begin_solo_engine_action(sid, 'solo_response')
    if action_lock is None:
        return
    try:
        had_pending_response = bool(getattr(engine, 'pending_response', None))
        responder = 1 - engine.pending_response['player_id'] if had_pending_response else engine.current_player
        _record_ai_test_human_action(sid, engine, 'respond', {
            'card_instance_id': card_instance_id,
        })
        if sid in tutorial_sessions and responder != 0:
            card_instance_id = None
        tutorial_counter = (
            _tutorial_card_before_action(engine, responder, card_instance_id)
            if sid in tutorial_sessions and card_instance_id is not None
            else None
        )

        def _respond():
            def _mutate():
                response_result = engine.handle_response(responder, card_instance_id)
                if (
                    sid in tutorial_sessions
                    and responder == 0
                    and isinstance(tutorial_counter, dict)
                    and tutorial_counter.get('def_id') == 'Bubble'
                    and isinstance(response_result, dict)
                    and response_result.get('success')
                ):
                    _tutorial_mark(engine, 'counter_used')
                pending = getattr(engine, 'pending_response', None)
                if pending and sid in tutorial_sessions:
                    pending_player = int(pending.get('player_id', engine.current_player))
                    if (1 - pending_player) != 0:
                        engine.handle_response(1 - pending_player, None)
                return response_result
            return _solo_mutate_engine(
                sid,
                engine,
                _mutate,
                record_history=had_pending_response,
            )

        ok, outcome = _solo_safe_cpu_call(sid, 'solo_response', _respond)
        if not ok or not outcome:
            send_solo_state(sid)
            return
        response_result, undo_snapshot = outcome
        if had_pending_response:
            _solo_commit_undo_snapshot(engine, undo_snapshot)
        if _is_ordinary_solo_training(sid):
            send_solo_state_with_pending(sid, response_payload=response_result.get('_solo_response_request_payload'))
            return
        pending = getattr(engine, 'pending_response', None)
        if pending:
            pending_player = int(pending.get('player_id', engine.current_player))
            send_solo_state(
                sid,
                _solo_response_view_perspective(
                    sid,
                    0 if sid in tutorial_sessions else 1 - pending_player,
                ),
            )
            emit_solo_response_request(
                sid,
                engine,
                pending_player,
                pending.get('card') or {},
                payload=response_result.get('_solo_response_request_payload'),
            )
        elif getattr(engine, 'pending_choice', None):
            send_solo_state(sid)
            socketio.emit('choice_request', build_choice_request_payload(engine.pending_choice), room=sid)
        elif getattr(engine, 'pending_v2_ui', None):
            send_solo_state(sid)
            emit_v2_ui_request_to_sid(sid, engine, ('solo', sid))
        else:
            send_solo_state(sid)
    finally:
        action_lock.release()


@socketio.on('solo_resolve_choice')
def on_solo_resolve_choice(data):
    sid = request.sid
    data = socket_guard('solo_resolve_choice', data, require_player=False, allow_empty=True)
    if data is None:
        return
    try:
        choice = validate_choice_payload(data.get('choice') if data else None)
    except ValueError as exc:
        _security_illegal(sid, 'solo_resolve_choice', str(exc))
        return
    action_lock, engine = _begin_solo_engine_action(sid, 'solo_resolve_choice')
    if action_lock is None:
        return
    try:
        if not getattr(engine, 'pending_choice', None):
            send_solo_state(sid)
            return
        pidx = engine.pending_choice.get('player_id', engine.current_player) if engine.pending_choice else engine.current_player
        _record_ai_test_human_action(sid, engine, 'resolve_choice', {
            'choice': dict(choice or {}),
        })

        def _resolve():
            def _mutate():
                result = engine.resolve_choice(pidx, choice)
                if sid in tutorial_sessions and pidx == 0 and result.get('success'):
                    _tutorial_refresh_progress(engine)
                if sid in tutorial_sessions and pidx == 0 and result.get('needs_response'):
                    engine.handle_response(1, None)
                    result = dict(result)
                    result['_tutorial_auto_responded'] = True
                return result
            return _solo_mutate_engine(sid, engine, _mutate)

        ok, outcome = _solo_safe_cpu_call(sid, 'solo_resolve_choice', _resolve)
        if not ok or not outcome:
            send_solo_state(sid)
            return
        result, undo_snapshot = outcome
        if _is_ordinary_solo_training(sid):
            _solo_commit_undo_snapshot(engine, undo_snapshot)
            if result.get('error'):
                emit('server_error', {'message': result['error']})
            send_solo_state_with_pending(sid, response_payload=result.get('_solo_response_request_payload'))
            return
        if result.get('needs_response'):
            _solo_commit_undo_snapshot(engine, undo_snapshot)
            if result.get('_tutorial_auto_responded'):
                send_solo_state(sid, 0)
                return
            send_solo_state(
                sid,
                _solo_response_view_perspective(
                    sid,
                    0 if sid in tutorial_sessions else 1 - pidx,
                ),
            )
            emit_solo_response_request(
                sid,
                engine,
                pidx,
                result['card'],
                payload=result.get('_solo_response_request_payload'),
            )
        elif result.get('needs_choice'):
            _solo_commit_undo_snapshot(engine, undo_snapshot)
            send_solo_state(sid)
            socketio.emit('choice_request', build_choice_request_payload(result), room=sid)
        elif result.get('needs_v2_ui'):
            _solo_commit_undo_snapshot(engine, undo_snapshot)
            send_solo_state(sid)
            emit_v2_ui_request_to_sid(sid, engine, ('solo', sid))
        else:
            _solo_commit_undo_snapshot(engine, undo_snapshot)
            send_solo_state(sid)
    finally:
        action_lock.release()


@socketio.on('solo_v2_ui_response')
def on_solo_v2_ui_response(data):
    sid = request.sid
    data = socket_guard('solo_v2_ui_response', data, require_player=False)
    if data is None:
        return
    try:
        request_id = validate_str(data.get('request_id', ''), max_len=80, pattern=r'[A-Za-z0-9_.:\-]*', name='request_id')
        values = validate_choice_payload(data.get('values'))
        button = validate_str(data.get('button', ''), max_len=80, pattern=r'[A-Za-z0-9_.:\-]*', name='button')
        clean_data = dict(data)
        clean_data['request_id'] = request_id
        clean_data['values'] = values
        clean_data['button'] = button
    except ValueError as exc:
        _security_illegal(sid, 'solo_v2_ui_response', str(exc))
        return
    action_lock, engine = _begin_solo_engine_action(sid, 'solo_v2_ui_response')
    if action_lock is None:
        return
    try:
        pending = getattr(engine, 'pending_v2_ui', None)
        if not pending:
            return
        pidx = int(pending.get('player_id', engine.current_player))
        _record_ai_test_human_action(sid, engine, 'v2_ui_response', clean_data)
        _cancel_v2_ui_timeout(('solo', sid), request_id)

        ok, outcome = _solo_safe_cpu_call(
            sid,
            'solo_v2_ui_response',
            lambda: _solo_mutate_engine(
                sid,
                engine,
                lambda: engine.handle_v2_ui_response(pidx, request_id, clean_data),
            ),
        )
        if not ok or not outcome:
            send_solo_state(sid)
            return
        result, undo_snapshot = outcome
        if result.get('needs_v2_ui'):
            _solo_commit_undo_snapshot(engine, undo_snapshot)
            send_solo_state(sid)
            emit_v2_ui_request_to_sid(sid, engine, ('solo', sid))
        elif result.get('success'):
            _solo_commit_undo_snapshot(engine, undo_snapshot)
            send_solo_state_with_pending(
                sid,
                response_payload=result.get('_solo_response_request_payload'),
            )
        else:
            emit('server_error', {'message': result.get('error', 'Operation failed')})
            # Round 85 / 批次 CG：回应**校验**失败（越界/必填/文本格式）时窗口不关，
            # 把同一个窗口重新推给玩家改（顺带重新排超时）。
            if result.get('keep_window') and getattr(engine, 'pending_v2_ui', None):
                emit_v2_ui_request_to_sid(sid, engine, ('solo', sid))
            send_solo_state(sid)
    finally:
        action_lock.release()


@socketio.on('solo_use_trigger')
def on_solo_use_trigger(data):
    sid = request.sid
    data = socket_guard('solo_use_trigger', data, require_player=False)
    if data is None:
        return
    try:
        equipment_instance_id = validate_instance_id(data.get('equipment_instance_id'), name='equipment_instance_id')
        target_player_id = validate_int(data.get('target_player_id', -1), default=-1, minimum=-1, maximum=16, name='target_player_id')
    except ValueError as exc:
        _security_illegal(sid, 'solo_use_trigger', str(exc))
        return
    action_lock, engine = _begin_solo_engine_action(sid, 'solo_use_trigger')
    if action_lock is None:
        return
    try:
        tutorial_equipment_def_id = ''
        _record_ai_test_human_action(sid, engine, 'use_trigger', {
            'equipment_instance_id': equipment_instance_id,
            'target_player_id': target_player_id,
        })
        if sid in tutorial_sessions and engine.current_player == 0:
            for eq in list(getattr(engine.players[0], 'equipment', []) or []):
                if int(getattr(eq.card_instance, 'instance_id', -1)) == equipment_instance_id:
                    tutorial_equipment_def_id = str(getattr(eq.card_instance, 'def_id', '') or '')
                    break

        def _trigger():
            def _mutate():
                result = engine.use_trigger(
                    engine.current_player,
                    equipment_instance_id,
                    target_player_id=target_player_id,
                )
                if sid in tutorial_sessions and tutorial_equipment_def_id == 'Leaf' and result.get('success'):
                    _tutorial_mark(engine, 'trigger_used')
                return result
            return _solo_mutate_engine(sid, engine, _mutate)

        ok, outcome = _solo_safe_cpu_call(sid, 'solo_use_trigger', _trigger)
        if not ok or not outcome:
            send_solo_state(sid)
            return
        result, undo_snapshot = outcome
        if result.get('success') or result.get('needs_response') or result.get('needs_choice') or result.get('needs_v2_ui'):
            _solo_commit_undo_snapshot(engine, undo_snapshot)
        if not result.get('success'):
            emit('server_error', {'message': result.get('error', 'Operation failed')})
        send_solo_state_with_pending(
            sid,
            response_payload=result.get('_solo_response_request_payload'),
        )
    finally:
        action_lock.release()


@socketio.on('solo_end_turn')
def on_solo_end_turn(data=None):
    sid = request.sid
    data = socket_guard('solo_end_turn', data, require_player=False, allow_empty=True)
    if data is None:
        return
    action_lock, engine = _begin_solo_engine_action(sid, 'solo_end_turn')
    if action_lock is None:
        return
    try:
        tutorial_player_id = engine.current_player
        _record_ai_test_human_action(sid, engine, 'end_turn', {})

        def _end_turn():
            def _mutate():
                result = engine.end_turn(engine.current_player)
                if sid in tutorial_sessions and tutorial_player_id == 0 and result.get('success'):
                    _tutorial_mark(engine, 'turn_ended')
                return result
            return _solo_mutate_engine(sid, engine, _mutate)

        ok, outcome = _solo_safe_cpu_call(sid, 'solo_end_turn', _end_turn)
        if not ok or not outcome:
            send_solo_state(sid)
            return
        result, undo_snapshot = outcome
        if result.get('success'):
            _solo_commit_undo_snapshot(engine, undo_snapshot)
        if not result.get('success'):
            emit('server_error', {'message': result.get('error', 'Operation failed')})
        send_solo_state_with_pending(
            sid,
            response_payload=result.get('_solo_response_request_payload'),
        )
    finally:
        action_lock.release()


@socketio.on('solo_set_next_draw')
def on_solo_set_next_draw(data):
    sid = request.sid
    data = socket_guard('solo_set_next_draw', data, require_player=False)
    if data is None:
        return
    def_ids = []
    try:
        if isinstance(data.get('def_ids'), list):
            if len(data.get('def_ids')) > 10:
                raise ValueError('def_ids too long')
            def_ids = [validate_card_def_id(x, name='def_ids') for x in data.get('def_ids') if x]
        elif data.get('def_id'):
            def_ids = [validate_card_def_id(data.get('def_id'), name='def_id')]
    except ValueError as exc:
        _security_illegal(sid, 'solo_set_next_draw', str(exc))
        return
    if not def_ids:
        return
    action_lock, engine = _begin_solo_engine_action(sid, 'solo_set_next_draw')
    if action_lock is None:
        return
    try:
        def _set_next_draw():
            def _mutate():
                ps = engine.players[engine.current_player]
                picked = []
                for did in def_ids:
                    idx2 = next((i for i, c in enumerate(ps.deck) if c.def_id == did), -1)
                    if idx2 >= 0:
                        picked.append(ps.deck.pop(idx2))
                if not picked:
                    return {'success': False, 'error': '设置失败：牌堆中没有这些牌'}
                for card in reversed(picked):
                    ps.deck.insert(0, card)
                names = '、'.join(card.name_cn for card in picked)
                engine.log_msg(f"训练场：{engine.pn(engine.current_player)} 设置下次抽牌：{names}")
                return {'success': True}
            return _solo_mutate_engine(sid, engine, _mutate)

        ok, outcome = _solo_safe_cpu_call(sid, 'solo_set_next_draw', _set_next_draw)
        if not ok or not outcome:
            send_solo_state(sid)
            return
        result, undo_snapshot = outcome
        if not result.get('success'):
            emit('server_error', {'message': result.get('error', '设置失败')})
            if _is_ordinary_solo_training(sid):
                send_solo_state_with_pending(sid, response_payload=result.get('_solo_response_request_payload'))
            return
        _solo_commit_undo_snapshot(engine, undo_snapshot)
        send_solo_state(sid)
    finally:
        action_lock.release()


@socketio.on('solo_undo')
def on_solo_undo(data=None):
    sid = request.sid
    data = socket_guard('solo_undo', data, require_player=False, allow_empty=True)
    if data is None:
        return
    action_lock, engine = _begin_solo_engine_action(sid, 'solo_undo')
    if action_lock is None:
        return
    try:
        if sid in tutorial_sessions:
            emit('server_error', {'message': '新手教程不能撤销'})
            return

        def _undo():
            if not hasattr(engine, '_solo_undo_stack') or not hasattr(engine, '_solo_redo_stack'):
                init_solo_history(engine)
            if not engine._solo_undo_stack:
                return {'success': False, 'error': '没有可撤销操作'}
            current = _solo_engine_snapshot(engine)
            snapshot = engine._solo_undo_stack.pop()
            if current is not None:
                engine._solo_redo_stack.append(current)
            _solo_restore_snapshot(engine, snapshot)
            result = {'success': True}
            if getattr(engine, 'pending_response', None):
                result['_solo_response_request_payload'] = _build_solo_pending_response_payload(engine)
            return result

        ok, result = _solo_safe_cpu_call(sid, 'solo_undo', _undo)
        if not ok:
            send_solo_state_with_pending(sid)
            return
        if not result.get('success'):
            emit('server_error', {'message': result.get('error', '没有可撤销操作')})
            return
        send_solo_state_with_pending(
            sid,
            response_payload=result.get('_solo_response_request_payload'),
        )
    finally:
        action_lock.release()


@socketio.on('solo_redo')
def on_solo_redo(data=None):
    sid = request.sid
    data = socket_guard('solo_redo', data, require_player=False, allow_empty=True)
    if data is None:
        return
    action_lock, engine = _begin_solo_engine_action(sid, 'solo_redo')
    if action_lock is None:
        return
    try:
        if sid in tutorial_sessions:
            emit('server_error', {'message': '新手教程不能重做'})
            return

        def _redo():
            if not hasattr(engine, '_solo_undo_stack') or not hasattr(engine, '_solo_redo_stack'):
                init_solo_history(engine)
            if not engine._solo_redo_stack:
                return {'success': False, 'error': '没有可重做操作'}
            current = _solo_engine_snapshot(engine)
            snapshot = engine._solo_redo_stack.pop()
            if current is not None:
                engine._solo_undo_stack.append(current)
            _solo_restore_snapshot(engine, snapshot)
            result = {'success': True}
            if getattr(engine, 'pending_response', None):
                result['_solo_response_request_payload'] = _build_solo_pending_response_payload(engine)
            return result

        ok, result = _solo_safe_cpu_call(sid, 'solo_redo', _redo)
        if not ok:
            send_solo_state_with_pending(sid)
            return
        if not result.get('success'):
            emit('server_error', {'message': result.get('error', '没有可重做操作')})
            return
        send_solo_state_with_pending(
            sid,
            response_payload=result.get('_solo_response_request_payload'),
        )
    finally:
        action_lock.release()


@socketio.on('solo_pause')
def on_solo_pause(data=None):
    sid = request.sid
    data = socket_guard('solo_pause', data, require_player=False, allow_empty=True)
    if data is None:
        return
    action_lock = _try_acquire_solo_action(sid, 'solo_pause')
    if action_lock is None:
        return
    try:
        with _lock:
            _drop_solo_session_locked(sid)
            if sid in players:
                players[sid]['status'] = 'lobby'
        socketio.emit('solo_paused', {}, room=sid)
    finally:
        action_lock.release()
        with _lock:
            if solo_sessions.get(sid) is None:
                _SOLO_ACTION_LOCKS.pop(sid, None)


# ---------------------------------------------------------------------------
# 出牌预测（2026-09-29 通用方案）：客户端手牌/悬停预测统一走服务端
# deepcopy 模拟（与反制窗口同一机制），跑真实引擎不漂移。按
# (房间, 日志长度, 玩家, 卡, 目标) 做 LRU；日志长度随任何操作增长，
# 即天然的缓存失效版本号。
# ---------------------------------------------------------------------------
_PLAY_PREDICTION_CACHE: "OrderedDict[tuple, dict]" = OrderedDict()
_PLAY_PREDICTION_CACHE_MAX = 512
_PLAY_PREDICTION_MAX_PER_REQUEST = 12


_GAME_ACTION_SOCKET_PORTS = GameActionSocketPorts(
    _PLAY_PREDICTION_CACHE=lambda: _PLAY_PREDICTION_CACHE,
    _PLAY_PREDICTION_CACHE_MAX=lambda: _PLAY_PREDICTION_CACHE_MAX,
    _PLAY_PREDICTION_MAX_PER_REQUEST=lambda: _PLAY_PREDICTION_MAX_PER_REQUEST,
    _add_room_action_timer_bonus=lambda: _add_room_action_timer_bonus,
    _ai_test_human_player=lambda: _ai_test_human_player,
    _cancel_v2_ui_timeout=lambda: _cancel_v2_ui_timeout,
    _clear_room_action_timer=lambda: _clear_room_action_timer,
    _emit_ai_test_phase=lambda: _emit_ai_test_phase,
    _force_abandon_ai_test_session=lambda: _force_abandon_ai_test_session,
    _is_ordinary_solo_training=lambda: _is_ordinary_solo_training,
    _lock=lambda: _lock,
    _pending_player_id=lambda: _pending_player_id,
    _pending_response_responder_ids=lambda: _pending_response_responder_ids,
    _phelren_native_completion_pending=lambda: _phelren_native_completion_pending,
    _record_ai_test_replay_action=lambda: _record_ai_test_replay_action,
    _response_window_hold_seconds=lambda: _response_window_hold_seconds,
    _run_training_prediction=lambda: _run_training_prediction,
    _schedule_v2_ui_timeout=lambda: _schedule_v2_ui_timeout,
    _security_illegal=lambda: _security_illegal,
    _solo_action_lock_for_sid=lambda: _solo_action_lock_for_sid,
    _solo_action_work_budget=lambda: SOLO_ACTION_WORK_BUDGET,
    _solo_view_perspective=lambda: _solo_view_perspective,
    _stamp_pending_interactions=lambda: _stamp_pending_interactions,
    _sync_room_action_timer_after_state_change=lambda: _sync_room_action_timer_after_state_change,
    _try_acquire_room_action=lambda: _try_acquire_room_action,
    _try_acquire_solo_action=lambda: _try_acquire_solo_action,
    admin_event=lambda: admin_event,
    ai_test_sessions=lambda: ai_test_sessions,
    broadcast_game_state=lambda: broadcast_game_state,
    build_choice_request_payload=lambda: build_choice_request_payload,
    capture_room_ai_training_decision=lambda: capture_room_ai_training_decision,
    emit=lambda: emit,
    emit_or_resolve_pending_response=lambda: emit_or_resolve_pending_response,
    emit_pending_interaction_after_state_change=lambda: emit_pending_interaction_after_state_change,
    emit_room_game_phase=lambda: emit_room_game_phase,
    emit_room_v2_ui_request=lambda: emit_room_v2_ui_request,
    emit_turn_timer_update=lambda: emit_turn_timer_update,
    enrich_replay_interaction_payload=lambda: enrich_replay_interaction_payload,
    measure_socket_action=lambda: measure_socket_action,
    normalize_soft_reject_code=lambda: normalize_soft_reject_code,
    players=lambda: players,
    record_room_replay_action=lambda: record_room_replay_action,
    record_valid_player_action=lambda: record_valid_player_action,
    reject_stale_room_event_context=lambda: reject_stale_room_event_context,
    request=lambda: request,
    room_event_context=lambda: room_event_context,
    room_player_session_is_current=lambda: room_player_session_is_current,
    rooms=lambda: rooms,
    send_game_state_to=lambda: send_game_state_to,
    send_solo_state=lambda: send_solo_state,
    socket_guard=lambda: socket_guard,
    socketio=lambda: socketio,
    soft_reject=lambda: soft_reject,
    solo_sessions=lambda: solo_sessions,
    time=lambda: time,
    validate_choice_payload=lambda: validate_choice_payload,
    validate_instance_id=lambda: validate_instance_id,
    validate_int=lambda: validate_int,
    validate_str=lambda: validate_str,
)

install_game_action_socket(_GAME_ACTION_SOCKET_PORTS)




# ---------------------------------------------------------------------------
# 花样百出（2026-10-26）：自组卡组娱乐1v1。
# ---------------------------------------------------------------------------

def _fancy_deck_error(message, status=400, code='FANCY_DECK_ERROR'):
    return jsonify({'success': False, 'error': message, 'code': code}), status


# Keep host dependencies late-bound so request-time configuration and patches are honored.
_deck_http_ports = DeckHttpPorts(
    GameEngine=lambda: GameEngine,
    db_busy_response=lambda *args, **kwargs: _db_busy_response(*args, **kwargs),
    fancy_deck_error=lambda *args, **kwargs: _fancy_deck_error(*args, **kwargs),
    fancy_decks=lambda: fancy_decks,
    get_db_connection=lambda *args, **kwargs: get_db_connection(*args, **kwargs),
    ordered_deck_error=lambda *args, **kwargs: _ordered_deck_error(*args, **kwargs),
    ordered_decks=lambda: ordered_decks,
    require_account_json=lambda *args, **kwargs: _require_account_json(*args, **kwargs),
)
install_deck_api(app, ports=_deck_http_ports)

def _ordered_deck_error(message, status=400):
    return jsonify({'success': False, 'error': message, 'code': 'ORDERED_DECK_ERROR'}), status


install_deck_ordered_api(app, ports=_deck_http_ports)

def _fancy_start_game(room):
    """Start a prepared fancy match after event setup choices are complete."""
    engine = room.engine
    if getattr(engine, 'phase', None) not in ('event_select', 'event_reveal', 'draft'):
        return False
    if not all(bool(engine.player_ready[pidx]) for pidx in range(len(room.player_sids))):
        return False
    for sid in getattr(room, 'player_sids', []) or []:
        if sid in players:
            players[sid]['status'] = 'in_game'
            players[sid]['room_id'] = room.room_id
    if hasattr(engine, 'log'):
        engine.log = []
    if hasattr(engine, '_log_compaction_floor'):
        engine._log_compaction_floor = 0
    if engine.start_game(skip_pregame_validation=True, mulligan=True) is False:
        admin_event('warning', f'ignored duplicate fancy game start room={room.room_id}', room_id=room.room_id)
        return False
    if getattr(engine, 'phase', None) == 'mulligan':
        room._mulligan_deadline = time.time() + 60.0
    room.started_at = time.time()
    record_room_replay_keyframe(room, 'game_start')
    mode_name = 'ordered' if room_match_mode(room) == 'casual_1v1' and getattr(room, 'ordered_mode', False) else 'fancy'
    admin_event('game', f'room {room.room_id} started mode={mode_name}')
    for psid in room.player_sids:
        emit_room_game_phase(room, psid, 'playing')
    _broadcast_game_state_now(room)
    emit_initial_pending_interaction(room)
    broadcast_lobby()
    return True


def _fancy_start_match(room):
    """Prepare custom decks while retaining normal event setup processing."""
    engine = room.engine
    engine.start_event_select_first()
    engine._fancy_prebuilt_deck = True
    engine.draft_picks = [[], []]
    engine.draft_pool = []
    engine.opening_event_picks = [None, None]
    for pidx, psid in enumerate(room.player_sids):
        player = players.get(psid) or {}
        uid = player.get('user_id')
        deck = None
        if uid:
            with closing(get_db_connection()) as conn:
                deck = fancy_decks.get_active_fancy_deck_conn(conn, uid)
        if not deck:
            emit_match_start_failed(
                [psid], '你没有启用中的花样百出卡组，请先在娱乐1v1邀请窗口组卡组并启用',
                reason='fancy_deck_missing',
            )
            return False
        from cards import CARD_DEFS
        unknown = [c for c in deck['cards'] if c not in CARD_DEFS]
        if len(deck['cards']) != fancy_decks.FANCY_DECK_SIZE or unknown:
            emit_match_start_failed(
                [psid], '你的花样百出卡组包含当前不可用的卡牌，请重新保存',
                reason='fancy_deck_invalid',
            )
            return False
        engine.draft_picks[pidx] = list(deck['cards'])
        try:
            event_id = int(deck.get('opening_event_id') or 0) or None
        except (TypeError, ValueError):
            event_id = None
        if event_id is not None:
            options = engine.opening_event_options[pidx] or []
            if not any(str(option.get('id')) == str(event_id) for option in options if isinstance(option, dict)):
                base_event = engine.OPENING_EVENTS.get(event_id)
                if not base_event:
                    emit_match_start_failed(
                        [psid], '你的花样百出卡组包含当前不可用的配装，请重新保存',
                        reason='fancy_deck_invalid',
                    )
                    return False
                engine.opening_event_options[pidx] = [*options, dict(base_event)]
            engine.opening_event_picks[pidx] = event_id
        engine.player_draft_started[pidx] = True

    # The custom deck replaces the draft. Setup sub-choices remain interactive.
    engine.phase = 'draft'
    for pidx in range(len(room.player_sids)):
        engine.player_ready[pidx] = not engine.needs_sub_choice(pidx)
    record_room_replay_keyframe(room, 'fancy_setup_start')
    for pidx in range(len(room.player_sids)):
        schedule_pregame_state(room, pidx, allow_sub_choice=True)
    if all(engine.player_ready):
        _fancy_start_game(room)
    return True


def _ordered_start_match(room):
    """乱中有序：40 张自组卡组，无天赋、无选卡，直接开局。"""
    engine = room.engine
    engine._ordered_all_exile = True
    engine._ordered_skip_opening_events = True
    engine.draft_picks = [[], []]
    engine.draft_pool = []
    engine.opening_event_options = [[], []]
    engine.opening_event_picks = [None, None]
    engine.opening_event_sub_choices = [{}, {}]
    for pidx, psid in enumerate(room.player_sids):
        player = players.get(psid) or {}
        uid = player.get('user_id')
        deck = None
        if uid:
            with closing(get_db_connection()) as conn:
                deck = ordered_decks.get_active_ordered_deck_conn(conn, uid)
        if not deck:
            emit_match_start_failed(
                [psid], '你没有启用中的乱中有序卡组，请先组40张卡组并启用',
                reason='ordered_deck_missing',
            )
            return False
        validation_error = ordered_decks.validate_ordered_cards(deck['cards'])
        if validation_error:
            emit_match_start_failed(
                [psid], f'你的乱中有序卡组无效：{validation_error}',
                reason='ordered_deck_invalid',
            )
            return False
        engine.draft_picks[pidx] = list(deck['cards'])
        engine.player_draft_started[pidx] = True
        engine.player_ready[pidx] = True
    engine.phase = 'draft'
    record_room_replay_keyframe(room, 'ordered_setup_start')
    return _fancy_start_game(room)


def _start_rematch_random_deck(room: GameRoom) -> None:
    try:
        start_random_deck_room(room)
    except Exception as exc:
        admin_event('error', f'random deck rematch failed room={room.room_id}: {exc}')
        for psid in room.player_sids:
            if psid in players:
                socketio.emit('server_error', {'message': f'随机卡组生成失败：{exc}'}, room=psid)


def _publish_rematch_playing(room: GameRoom) -> None:
    for psid in room.player_sids:
        if psid in players:
            emit_room_game_phase(room, psid, 'playing')


def _publish_rematch_pregame(room: GameRoom) -> None:
    for pidx, psid in enumerate(room.player_sids):
        if psid in players:
            send_pregame_state(room, pidx)


def _publish_rematch_rejection(room: GameRoom, rejection: RematchRejection) -> None:
    if rejection.reason == 'mod_unlock_choice_required':
        for pending_sid, state in rejection.pending_unlocks:
            socketio.emit('mod_unlock_required', {
                'match_mode': room_match_mode(room),
                'rematch': True,
                **state,
            }, room=pending_sid)
        for other_sid in room.player_sids:
            socketio.emit('server_error', {
                'message': '有玩家需要先选择要解锁的官方模组，之后才能再来一局。',
                'reason': 'mod_unlock_choice_required',
            }, room=other_sid)
    elif rejection.reason != 'setup_already_reported':
        emit_match_start_failed(room.player_sids, rejection.message, reason=rejection.reason)
    emit_rematch_state(room)


@socketio.on('rematch')
@measure_socket_action('rematch')
def on_rematch(data=None):
    sid = request.sid
    data = socket_guard('rematch', data, require_player=True, allow_empty=True)
    if data is None:
        return
    try:
        with _lock:
            if sid not in players:
                return
            player = players[sid]
            room_id = player.get('room_id')
            if room_id is None or room_id not in rooms:
                return
            room = rooms[room_id]
            pidx = room.player_index(sid)
            if reject_stale_room_event_context(sid, 'rematch', data, room, pidx):
                return
            if room.engine.phase != 'game_over':
                return
            if is_instance_draining():
                socketio.emit('server_error', {'message': drain_reject_payload()['reason'], 'draining': True}, room=sid)
                emit_rematch_state(room)
                return
            if getattr(room, '_returned_lobby_sids', set()):
                socketio.emit('server_error', {'message': '有玩家已返回大厅'}, room=sid)
                emit_rematch_state(room)
                return
            if room_match_mode(room) in RANKED_MATCH_MODES and not ranked_availability.ranked_is_open():
                room._rematch_votes = set()
                socketio.emit('server_error', {
                    'message': '天梯当前未开放，请在开放时段进入',
                    'reason': 'ranked_closed',
                }, room=sid)
                emit_rematch_state(room)
                return
            already_voted = sid in room._rematch_votes
            room._rematch_votes.add(sid)
            emit_rematch_state(room)
            if not already_voted and room.mode != '2v2':
                for other_sid in room.player_sids:
                    if other_sid != sid and room_player_session_is_current(room, other_sid):
                        socketio.emit('rematch_requested', {
                            'player_name': player['nickname'],
                            'mode': room.mode,
                            'votes': len(room._rematch_votes),
                            'total': len(room.player_sids),
                            **room_event_context(room),
                        }, room=other_sid)
            if len(room._rematch_votes) == len(room.player_sids):
                rejection = restart_voted_room_locked(room, ports=RematchPorts(
                    refresh_mod_unlock=lambda psid: refresh_player_mod_unlock_state(players.get(psid, {}), force=True),
                    resolve_mod_snapshot=resolve_room_rematch_loadout,
                    card_pool_issue=runtime_card_pool_issue,
                    builtin_setup_card_ids=lambda mode: apply_runtime_content_filter(BUILTIN_SETUP_CARD_IDS, mode),
                    apply_mod_snapshot=apply_v2_loadout_to_engine,
                    player_nickname=room_player_nickname,
                    cancel_game_over_cleanup=_cancel_game_over_cleanup_timer,
                    wall_now=time.time,
                    reset_replay=reset_room_replay,
                    record_replay_keyframe=record_room_replay_keyframe,
                    begin_mod_draw=lambda active_room: start_casual_room_or_event_select(active_room, rematch=True),
                    start_random_deck=_start_rematch_random_deck,
                    start_ordered=_ordered_start_match,
                    start_fancy=_fancy_start_match,
                    begin_reality_ban=_begin_reality_ban_locked,
                    publish_playing=_publish_rematch_playing,
                    broadcast_game_state=broadcast_game_state,
                    publish_pregame=_publish_rematch_pregame,
                ))
                if rejection is not None:
                    _publish_rematch_rejection(room, rejection)
    except Exception as e:
        import traceback
        traceback.print_exc()

_install_app_session_socket(socketio, _APP_SESSION_SOCKET_PORTS, ("return_lobby",))


@socketio.on('spectate')
def on_spectate(data):
    sid = request.sid
    data = socket_guard('spectate', data, require_player=True)
    if data is None:
        return
    try:
        raw_room_id = data.get('room_id')
        room_id = validate_int(
            raw_room_id,
            minimum=0,
            maximum=10**9,
            name='room_id',
        )
    except ValueError:
        # Phelren replay rooms use a stable string key such as
        # ``phelren:<session>`` while ordinary matches use numeric ids.
        room_id = str(raw_room_id or '').strip()
        if not re.fullmatch(r'[A-Za-z0-9:_-]{1,96}', room_id):
            _security_illegal(sid, 'spectate', 'invalid room id')
            return
    previous_spectate_room = None
    with _lock:
        if sid not in players:
            return
        player = players[sid]
        repair_stale_spectator_state_locked(sid)
        if player['status'] not in ('lobby', 'spectating'):
            emit('server_error', {'message': '只有在大厅中才能观战'})
            return
        if room_id is None or room_id not in rooms:
            emit('server_error', {'message': '对局不存在'})
            return
        room = rooms[room_id]
        if room_match_type(room) == 'ranked':
            viewer_is_staff = bool(
                player.get('is_admin_player')
                or (player.get('user_id') and feedback_is_staff(player.get('user_id')))
            )
            if not viewer_is_staff:
                emit('server_error', {
                    'message': '天梯对局不允许观战',
                    'reason': 'ranked_no_spectators',
                })
                return
        if bool(getattr(room, 'beta_mode', False)) != bool(player.get('beta_mode', False)):
            emit('server_error', {'message': runtime_scope_mismatch_message()})
            return
        if _player_matches_room_participant(room, player.get('nickname')):
            emit('server_error', {'message': '请返回自己的对局，不能观战自己的对局'})
            return
        if not player.get('user_id') and not room_allows_guest_spectators(room):
            emit('server_error', {'message': '本场对局有玩家开启了禁止游客观战'})
            return
        phase = room.engine.phase
        if phase in ('draft', 'event_select', 'event_reveal'):
            emit('server_error', {'message': '选牌或配装倾向阶段暂不能观战'})
            return
        if phase not in ('action', 'draw', 'playing', 'response', 'choice'):
            emit('server_error', {'message': '该对局当前不能观战'})
            return
        if player['status'] == 'spectating':
            previous_spectate_room = _handle_leave_spectate_internal(sid)
        player['status'] = 'spectating'
        player['spectating_room'] = room_id
        player['spectate_perspective'] = 0
        if sid not in room.spectators:
            room.spectators.append(sid)
        p1 = '?'
        p2 = '?'
        if len(room.player_sids) > 0:
            p1 = room_player_nickname(room, room.player_sids[0], '?')
        if len(room.player_sids) > 1:
            p2 = room_player_nickname(room, room.player_sids[1], '?')
        emit('spectate_enter', {
            'room_id': room_id,
            'match_key': room_match_key(room),
            'player1': p1,
            'player2': p2,
        })
        _send_spectate_state_internal(sid, room)
    if previous_spectate_room is not None and previous_spectate_room is not room:
        broadcast_game_state(previous_spectate_room)
    broadcast_game_state(room)
    broadcast_lobby()


def _send_spectate_state_internal(spid, room):
    if not room_spectator_session_is_current(room, spid):
        return
    if _defer_phelren_spectate_state(room):
        return False
    perspective = players.get(spid, {}).get('spectate_perspective', 0)
    state = build_spectate_state(room, perspective=perspective)
    state['your_id'] = -1
    state['spectating'] = True
    state['room_chat_history'] = room_chat_history_for_sid(room, spid, spectator=True)
    for i, psid in enumerate(room.player_sids):
        state[f'player{i + 1}_name'] = room_player_nickname(room, psid, '?')
        state[f'player{i + 1}_is_admin_player'] = player_is_admin(psid, room)
        state[f'player{i + 1}_special'] = player_special_fields(psid, room)
    socketio.emit('state_update', state, room=spid)
    return True


def _handle_leave_spectate_internal(sid):
    if sid not in players:
        return None
    player = players[sid]
    room_id = player.get('spectating_room')
    room = None
    if room_id is not None and room_id in rooms:
        room = rooms[room_id]
        if sid in room.spectators:
            room.spectators.remove(sid)
    player['spectating_room'] = None
    player['spectate_perspective'] = 0
    player['status'] = 'lobby'
    return room


@socketio.on('leave_spectate')
def on_leave_spectate(data=None):
    sid = request.sid
    data = socket_guard('leave_spectate', data, require_player=True, allow_empty=True)
    if data is None:
        return
    with _lock:
        player = players.get(sid)
        room_id = player.get('spectating_room') if player else None
        room = _handle_leave_spectate_internal(sid)
    payload = room_event_context(room) if room is not None else {}
    socketio.emit('spectate_leave', payload, room=sid)
    if room is not None:
        broadcast_game_state(room)
    broadcast_lobby()


@socketio.on('switch_spectate_perspective')
def on_switch_spectate_perspective(data=None):
    sid = request.sid
    data = socket_guard('switch_spectate_perspective', data, require_player=True, allow_empty=True)
    if data is None:
        return
    with _lock:
        player = players.get(sid)
        if not player:
            return
        room_id = player.get('spectating_room')
        if room_id not in rooms:
            emit('server_error', {'message': 'not_spectating'})
            return
        room = rooms[room_id]
        if reject_stale_room_event_context(
            sid,
            'switch_spectate_perspective',
            data,
            room,
            -1,
        ):
            return
        total = len(room.player_sids)
        if total <= 0:
            return
        current = player.get('spectate_perspective', 0)
        try:
            current = int(current or 0)
        except (TypeError, ValueError):
            current = 0
        next_index = None
        if isinstance(data, dict) and data.get('perspective') is not None:
            try:
                requested = validate_int(data.get('perspective'), minimum=0, maximum=16, name='perspective')
                if 0 <= requested < total:
                    next_index = requested
            except (TypeError, ValueError):
                next_index = None
        if next_index is None:
            next_index = (current + 1) % total
        player['spectate_perspective'] = next_index
        _send_spectate_state_internal(sid, room)


def _seconds_until_cleanup_time():
    now = datetime.now()
    target = now.replace(hour=CLEANUP_HOUR, minute=CLEANUP_MINUTE, second=0, microsecond=0)
    if target <= now:
        target += timedelta(days=1)
    return max(60, int((target - now).total_seconds()))


def _replay_cleanup_worker():
    time.sleep(60)
    while True:
        try:
            if DB_AVAILABLE and _replay_cleanup_lock.acquire(blocking=False):
                try:
                    result = cleanup_old_replays(retention_days=DEFAULT_RETENTION_DAYS, dry_run=False)
                    if result.get('deleted_replays') or result.get('deleted_mod_blobs') or result.get('deleted_card_snapshots'):
                        admin_event('admin', f'自动清理旧回放: {result}')
                finally:
                    _replay_cleanup_lock.release()
        except Exception as exc:
            admin_event('error', f'auto replay cleanup failed: {exc}')
        time.sleep(_seconds_until_cleanup_time())


def start_replay_cleanup_thread():
    global _replay_cleanup_started
    if _replay_cleanup_started:
        return
    if not db_maintenance_enabled():
        admin_event('db', 'replay cleanup disabled by GTN_DB_MAINTENANCE_ENABLED=0')
        return
    cleanup_enabled = str(os.environ.get('GTN_REPLAY_CLEANUP_ENABLED', '1')).strip().lower()
    if cleanup_enabled in {'0', 'false', 'no', 'off'}:
        return
    if os.environ.get('WERKZEUG_RUN_MAIN') == 'false':
        return
    _replay_cleanup_started = True
    thread = threading.Thread(target=_replay_cleanup_worker, name='replay-cleanup', daemon=True)
    thread.start()


load_persisted_lobby_chat_cache()
start_replay_cleanup_thread()
ensure_friend_request_cleanup_started()
ensure_dm_cleanup_started()


def _prewarm_public_cache_one(match_mode, disabled_mods):
    engine_mode, _, _ = pvp_match_mode_parts(match_mode)
    common_params = {
        'disabled_mods': ','.join(list(disabled_mods or [])),
        'match_mode': match_mode,
        'mode': engine_mode,
        'mod_source': 'official',
    }
    for path, handler in (
        ('/api/cards', app.view_functions['api_cards']),
        ('/api/opening-events', app.view_functions['api_opening_events']),
    ):
        query = urlencode(common_params)
        with app.test_request_context(f'{path}?{query}'):
            handler()


def _prewarm_public_card_cache_worker():
    if str(os.environ.get('GTN_DISABLE_PUBLIC_CACHE_PREWARM', '')).strip().lower() in {
        '1', 'true', 'yes', 'on',
    }:
        return
    try:
        time.sleep(0.5)
        default_disabled = default_disabled_mods()
        warmed = []
        for match_mode in PVP_MATCH_MODES:
            warmed.append((match_mode, default_disabled))
        # A large share of players use the "all bundled mods" casual setup;
        # cover the two most common casual modes as well.
        for match_mode in ('casual_1v1', 'casual_2v2'):
            warmed.append((match_mode, []))
        for match_mode, disabled_mods in warmed:
            _prewarm_public_cache_one(match_mode, disabled_mods)
            # 每套组合之间让出一次，避免纯 Python 构包长期占着 GIL 把事件循环按死。
            time.sleep(0.05)
        admin_event(
            'info',
            f'public data cache prewarmed: {len(warmed)} loadout combinations',
        )
    except Exception as exc:
        admin_event('error', f'public data cache prewarm failed: {type(exc).__name__}: {exc}')


def _prewarm_local_ai_worker():
    try:
        get_local_ai_worker().start()
        admin_event('ai', 'Phelren worker prewarmed')
    except Exception as exc:
        # The test entry remains usable: a later click retries startup and
        # reports the concrete error to that player.
        admin_event('error', f'Phelren prewarm failed: {type(exc).__name__}: {exc}')


"""--------------------------------------------------------------- 休闲花园：2048

已对全部登录账号开放（只要服务端会话里有账号即可，不看客户端自报）。
规则核心在 ``minigame_2048.py``，存档 / 同步 / 排行榜 / 每周冠军荆露在
``minigame_2048_service.py``；这一层只做会话归属、限流与 JSON 编解码。
"""

MINIGAME_2048_ENABLED = str(os.environ.get('GTN_MINIGAME_2048', '1')).lower() not in (
    '0', 'false', 'no', 'off')

_MINIGAME_2048_SETTLEMENT_STARTED = False
_MINIGAME_2048_SETTLE_INTERVAL = 900        # 15 分钟扫一次（补做也走这条）


def _minigame_2048_identity():
    user_id = session.get('user_id')
    username = str(session.get('username') or '').strip()
    if not user_id or not username:
        return None
    return int(user_id), username


def _leisure_play_mode_for(user_id):
    """2048 战绩归属（GS 反馈：限时模式同步不了——此函数被引用却从未定义，
    sync/state 全部 NameError 500）。有活动门票会话 → ticket（限时榜）；
    免费时段/无会话 → normal（14 天普通榜）。会话表不存在时按 normal。"""
    try:
        with get_db_connection() as conn:
            leisure_ticket._session_table(conn)
            row = conn.execute(
                'SELECT active FROM leisure_play_sessions WHERE user_id = ?',
                (int(user_id),),
            ).fetchone()
        if row is not None and int(row['active'] or 0) == 1:
            return 'ticket'
    except Exception:
        pass
    return 'normal'


def _minigame_2048_guard():
    """返回 ``(identity, None)`` 或 ``(None, 响应)``：页面与所有接口共用。"""

    if not MINIGAME_2048_ENABLED:
        return None, _json_error('小游戏暂不可用', 503)
    identity = _minigame_2048_identity()
    if identity is None:
        return None, _json_error('请先登录', 401)
    try:
        allowed = minigame_2048_service.can_access_minigame(identity[0], identity[1])
    except Exception as exc:
        admin_event('error', f'2048 permission check failed: {exc}')
        allowed = False
    if not allowed:
        # 门槛已放开：走到这里只可能是数据库不可用之类的基建问题
        return None, _json_error('小游戏暂时不可用，请稍后再试', 403)
    return identity, None

def _minigame_guest_guard():
    """游客可进版守卫：页面用这个，未登录返回 (None, None) 而不是 401。
    API 仍用 _minigame_2048_guard / _minigame_suika_guard（游客 401）。"""

    if not MINIGAME_2048_ENABLED:
        return None, _json_error('小游戏暂不可用', 503)
    identity = _minigame_2048_identity()
    if identity is None:
        return None, None  # 游客：页面允许进
    try:
        allowed = minigame_2048_service.can_access_minigame(identity[0], identity[1])
    except Exception:
        allowed = False
    if not allowed:
        return None, None
    return identity, None


def _minigame_2048_rate_limited(identity_key, key, limit, window=300):
    """限流键按**账号**分桶。

    这些接口都已经过登录校验，用账号做键比用 ``request.remote_addr`` 正确：
    线上 nginx 反代到 127.0.0.1，所有玩家在进程里看到的 remote_addr 都是回环，
    按 IP 分桶会变成全站共用一个桶（几个人同时玩就会互相把对方打成 429）。
    """

    try:
        return _rate_limited(identity_key, key, limit=limit, window=window)
    except Exception:
        return False


def _minigame_suika_guard():
    """合成大花花与 2048 同口径：登录账号即可（2026-09-23 起对全员开放，
    此前的「仅管理员内测」门槛已移除；保留这一层是为了统一登录校验入口）。"""

    return _minigame_2048_guard()


_LEISURE_SESSION_WORKER_STARTED = False


def _leisure_session_worker():
    """休闲花园会话守卫：每 5 秒扫一遍，超时（10 分钟）/失联（心跳超时）强制结算。"""
    from gtn.minigames import leisure_sessions
    while True:
        try:
            # 到期结算包含同步 SQLite 写入；没有到期会话时也只产生一次极小的
            # 线程池调度，避免每 5 秒扫描在锁竞争时卡住所有房间。
            for outcome in run_off_event_loop(leisure_sessions.sweep):
                if outcome.get('settled'):
                    print(f"[leisure] force settled reason={outcome.get('reason_code')} "
                          f"service={outcome.get('service')}", flush=True)
        except Exception as exc:
            admin_event('error', f'leisure session worker error: {exc}')
        time.sleep(5)


def ensure_leisure_session_worker():
    global _LEISURE_SESSION_WORKER_STARTED
    if _LEISURE_SESSION_WORKER_STARTED:
        return
    _LEISURE_SESSION_WORKER_STARTED = True
    try:
        socketio.start_background_task(_leisure_session_worker)
    except Exception:
        threading.Thread(target=_leisure_session_worker,
                         name='leisure-session-guard', daemon=True).start()


def _minigame_2048_settlement_once():
    """在真实线程里执行同步 SQLite 结算，避免阻塞 eventlet 的所有对局。"""
    if not DB_AVAILABLE:
        return [], []
    with get_db_connection() as conn:
        minigame_2048_service.ensure_schema(conn)
        results = minigame_2048_service.settle_due(conn)
        # 休闲花园里的小游戏共用同一套奖期表（靠 `suika-` 前缀分账）：
        # 同一个 worker 里顺带把合成大花花的奖期也结掉。
        try:
            suika_results = minigame_suika_service.settle_due(conn)
        except Exception as exc:
            suika_results = []
            admin_event('error', f'suika settlement failed: {exc}')
    return results, suika_results


def _minigame_2048_settlement_worker():
    while True:
        try:
            results, suika_results = run_off_event_loop(_minigame_2048_settlement_once)
            for item in results:
                if item.get("status") == "paid":
                    print(f"[minigame2048] settled {item['period_key']} "
                          f"participants={item.get('participants')}", flush=True)
            for item in suika_results:
                if item.get("status") == "paid":
                    print(f"[minigamesuika] settled {item['period_key']} "
                          f"participants={item.get('participants')}", flush=True)
        except Exception as exc:
            admin_event('error', f'2048 settlement worker error: {exc}')
        time.sleep(max(60, _MINIGAME_2048_SETTLE_INTERVAL))


def ensure_minigame_2048_settlement_worker():
    """起一次后台结算线程（幂等；多实例下靠数据库唯一约束兜底）。"""

    global _MINIGAME_2048_SETTLEMENT_STARTED
    if _MINIGAME_2048_SETTLEMENT_STARTED or not MINIGAME_2048_ENABLED:
        return
    _MINIGAME_2048_SETTLEMENT_STARTED = True
    try:
        socketio.start_background_task(_minigame_2048_settlement_worker)
    except Exception:
        threading.Thread(target=_minigame_2048_settlement_worker,
                         name='minigame2048-settlement', daemon=True).start()


_RANK_MONTHLY_SETTLEMENT_STARTED = False


def _rank_monthly_next_run_utc(now=None):
    """下一次月度结算时刻（UTC）：北京下月 1 日 00:00（即上月末 23:59 后一刻）。"""
    from datetime import datetime, timedelta
    now = now or datetime.now(timezone.utc)
    beijing = now + timedelta(hours=8)
    first_of_month = beijing.replace(day=1, hour=0, minute=0, second=0, microsecond=0)
    next_first = (first_of_month.replace(day=28) + timedelta(days=5)).replace(day=1)
    return next_first - timedelta(hours=8)


def _rank_monthly_settlement_worker():
    """段位月度结算（设计 2026-10-02）：北京月末 23:59 锁定。

    到点结算上一赛季（按 30/100 局发奖、段内分置 10、按 ultra 分界掉段）；
    幂等由 rank_settled_month + rank_monthly_settlements 唯一键保证，
    重启/多实例重复执行不会重复发奖。
    """
    while True:
        try:
            delay = (_rank_monthly_next_run_utc() - datetime.now(timezone.utc)).total_seconds()
            delay = max(1.0, min(delay, 3600.0))
            try:
                socketio.sleep(delay)
            except Exception:
                time.sleep(delay)
            if datetime.now(timezone.utc) < _rank_monthly_next_run_utc() - timedelta(seconds=1):
                continue   # 被长睡截断，重算
            from datetime import timedelta as _td
            month_key = rank_system.beijing_month_key(
                datetime.now(timezone.utc) - _td(days=1),
            )
            result = run_off_event_loop(db_module.settle_ranks_monthly, month_key)
            admin_event(
                'admin',
                f'rank monthly settlement month={month_key} users={result["users"]} '
                f'dew={result["dew_total"]}',
            )
        except Exception as exc:
            admin_event('error', f'rank monthly settlement failed: {exc}')
            try:
                socketio.sleep(60)
            except Exception:
                time.sleep(60)


def ensure_rank_monthly_settlement_worker():
    global _RANK_MONTHLY_SETTLEMENT_STARTED
    if _RANK_MONTHLY_SETTLEMENT_STARTED:
        return
    _RANK_MONTHLY_SETTLEMENT_STARTED = True
    try:
        socketio.start_background_task(_rank_monthly_settlement_worker)
    except Exception:
        threading.Thread(target=_rank_monthly_settlement_worker,
                         name='rank-monthly-settlement', daemon=True).start()


_RANKED_AVAILABILITY_WORKER_STARTED = False


def _ranked_availability_worker():
    previous_open = None
    while True:
        try:
            current_open = ranked_availability.ranked_is_open()
            if previous_open is None or current_open != previous_open:
                broadcast_lobby()
            previous_open = current_open
        except Exception as exc:
            admin_event('error', f'ranked availability worker failed: {exc}')
        try:
            socketio.sleep(2)
        except Exception:
            time.sleep(2)


def ensure_ranked_availability_worker():
    global _RANKED_AVAILABILITY_WORKER_STARTED
    if _RANKED_AVAILABILITY_WORKER_STARTED:
        return
    _RANKED_AVAILABILITY_WORKER_STARTED = True
    try:
        socketio.start_background_task(_ranked_availability_worker)
    except Exception:
        threading.Thread(target=_ranked_availability_worker,
                         name='ranked-availability', daemon=True).start()


# ---------------------------------------------------------------- 双人爬塔引擎演示
# 合作重写第2-4步的可玩切片：真实主引擎（席位化）驱动，单账号操控双席。
# 仅 staff/admin 可见（演示用途，正式入口走后续的编排层）。
_COOP_DEMO_RUNS = {}
_COOP_DEMO_ROOMS = {}      # 邀请码 -> {'state','version','members':{user_id:seat}}
_COOP_DEMO_USER_ROOM = {}  # user_id -> 邀请码
_COOP_DEMO_LOCK = threading.Lock()


def _coop_demo_allowed(user_id):
    try:
        # 与 _story_dev_tools_allowed / _story_coop_allowed 同口径：
        # 测试人员（tester）也可使用合作爬塔演示（2026-10-14 修复——此前
        # 本函数仍只认 admin/staff，测试人员看得到入口但所有联机接口 403）。
        return DB_AVAILABLE and user_id and user_role_type(int(user_id)) in {
            'admin', 'staff', 'tester',
        }
    except Exception:
        return False


def _coop_demo_session_user():
    user_id = session.get('user_id')
    if not user_id:
        return None
    try:
        with get_db_connection() as conn:
            row = conn.execute(
                'SELECT id, username FROM users WHERE id = ?', (int(user_id),)
            ).fetchone()
        return {'id': int(row['id']), 'username': row['username']} if row else None
    except Exception:
        return None


def _coop_demo_snapshot(user_id):
    from gtn.rules.story_engine import _mount_seat, _card_values
    entry = _COOP_DEMO_RUNS.get(int(user_id))
    if not entry:
        return None
    state, active = entry['state'], entry['active_seat']
    state = entry['state']
    _mount_seat(state, active)
    combat = state.get('combat') or {}
    seats = []
    for seat in range(len(state['players'])):
        _mount_seat(state, seat)
        seats.append({
            'hp': int(state['players'][seat].get('health') or 0),
            'max_hp': int(state['players'][seat].get('max_health') or 0),
            'elixir': int(combat.get('elixir') or 0),
            'shield': int(combat.get('shield') or 0),
            'hand_count': len(combat.get('hand') or []),
            'ready': seat in (combat.get('ready_seats') or []),
        })
    _mount_seat(state, active)
    hand = []
    for card in (combat.get('hand') or []):
        values = _card_values(card)
        hand.append({
            'instance_id': card['instance_id'],
            'name': (values.get('name') or {}).get('zh', card['def_id']),
            'cost_e': int(card.get('cost_e') or values.get('cost_e') or 0),
            'desc': '',
        })
    enemy = None
    for e in combat.get('enemies') or []:
        if int(e.get('health') or 0) > 0:
            intent = (e.get('intent') or {})
            enemy = {
                'name': (intent.get('name') or {}).get('zh', e['def_id']) if isinstance(intent.get('name'), dict) else e['def_id'],
                'hp': int(e['health']), 'max_hp': int(e['max_health']),
                'shield': int(e.get('shield') or 0),
                'intent': '眩晕' if int(e.get('stun') or 0) > 0 else str((intent.get('name') or {}).get('zh', '') if isinstance(intent.get('name'), dict) else ''),
            }
            break
    return {
        'phase': state.get('phase'),
        'round': combat.get('round'),
        'active_seat': active,
        'my_ready': active in (combat.get('ready_seats') or []),
        'seats': seats,
        'enemy': enemy,
        'hand': hand,
    }


def _coop_demo_event_lines(events):
    lines = []
    for e in events or []:
        t = e.get('type')
        if t == 'enemy_damage':
            lines.append(f"⚔ 席{e.get('seat', '?')}打出的牌对敌造成 {e.get('amount')} 伤害")
        elif t == 'player_damage':
            seat_tag = f"席{e.get('seat')}" if e.get('seat') is not None else '?'
            lines.append(f"💔 {seat_tag} 受到 {e.get('amount')} 伤害（剩 {e.get('after')}H）")
        elif t == 'combat_seat_ready':
            lines.append(f"席{e.get('seat')} {'就绪' if e.get('ready') else '撤回就绪'}" + ('——全员就绪，敌方回合！' if e.get('all_ready') else ''))
        elif t == 'seat_downed':
            lines.append(f"💀 席{e.get('seat')} 倒地！")
        elif t == 'seat_revived':
            lines.append(f"✨ 席{e.get('seat')} 胜利复活至 {e.get('after')}H")
        elif t == 'enemy_skipped':
            lines.append('💤 敌人被眩晕跳过')
        elif t == 'combat_start':
            lines.append('🏁 战斗开始')
        elif t == 'game_over':
            lines.append('💀 全席倒地，战斗失败')
    return lines[-12:]


def _coop_demo_seat_skins(entry, user_id):
    """各席账号身份投影：皮肤 + 称号/信誉/名字样式（前端队友克隆体按席位
    渲染真实身份；仅展示，不入引擎结算）。"""
    try:
        state = entry.get('state') or {}
        members = entry.get('members')
        skins = {}
        identity = {}
        if members:
            pairs = [(uid, int(s)) for uid, s in members.items()]
        else:
            # 非房间演示：所有席位同属当前账号
            pairs = [(int(user_id), seat) for seat in range(len(state.get('players') or []))]
        for uid, seat in pairs:
            u = get_user_by_id_for_session(uid) if DB_AVAILABLE else None
            if u:
                skins[seat] = public_skin_config(u.get('skin'))
                profile = get_user_role_profile(uid) if DB_AVAILABLE else None
                ident = special_public_fields(profile or {})
                ident['reputation_profile'] = reputation_public_payload(uid) or None
                ident['display_name'] = u.get('display_name') or u.get('username')
                identity[seat] = ident
            else:
                skins[seat] = {}
                identity[seat] = None
        state['seat_skins'] = skins
        state['seat_identity'] = identity
    except Exception as exc:
        admin_event('warning', f'coop seat skins projection failed: {exc}')


# Keep host dependencies late-bound so request-time configuration and patches are honored.
_coop_http_ports = CoopDemoHttpPorts(
    COOP_DEMO_LOCK=lambda: _COOP_DEMO_LOCK,
    COOP_DEMO_ROOMS=lambda: _COOP_DEMO_ROOMS,
    COOP_DEMO_RUNS=lambda: _COOP_DEMO_RUNS,
    COOP_DEMO_USER_ROOM=lambda: _COOP_DEMO_USER_ROOM,
    STORY_CONTENT_VERSION=lambda: STORY_CONTENT_VERSION,
    coop_demo_allowed=lambda *args, **kwargs: _coop_demo_allowed(*args, **kwargs),
    coop_demo_event_lines=lambda *args, **kwargs: _coop_demo_event_lines(*args, **kwargs),
    coop_demo_seat_skins=lambda *args, **kwargs: _coop_demo_seat_skins(*args, **kwargs),
    coop_demo_session_user=lambda *args, **kwargs: _coop_demo_session_user(*args, **kwargs),
    coop_demo_snapshot=lambda *args, **kwargs: _coop_demo_snapshot(*args, **kwargs),
    json_error=lambda *args, **kwargs: _json_error(*args, **kwargs),
)
install_coop_demo_api(app, ports=_coop_http_ports)

install_minigame_pages(
    app,
    guest_guard=_minigame_guest_guard,
    chat_role_for_account=_chat_role_for_account,
    admin_event=admin_event,
    static_version=lambda: GTN_STATIC_VERSION,
)


# Keep host dependencies late-bound so request-time configuration and patches are honored.
_minigame_api_ports = MinigameApiPorts(
        admin_event=lambda *args, **kwargs: admin_event(*args, **kwargs),
        db_busy_response=lambda exc: _db_busy_response(exc),
        get_db_connection=lambda: get_db_connection(),
        json_error=lambda *args, **kwargs: _json_error(*args, **kwargs),
        leisure_ticket=lambda: leisure_ticket,
        minigame_2048_guard=lambda: _minigame_2048_guard(),
        minigame_2048_service=lambda: minigame_2048_service,
        minigame_guest_guard=lambda: _minigame_guest_guard(),
        minigame_suika_guard=lambda: _minigame_suika_guard(),
        minigame_suika_service=lambda: minigame_suika_service,
        play_mode_for=lambda user_id: _leisure_play_mode_for(user_id),
        public_identity_batch_conn=lambda *args, **kwargs: public_identity_batch_conn(*args, **kwargs),
        rate_limited=lambda *args, **kwargs: _minigame_2048_rate_limited(*args, **kwargs),
)
install_minigame_api(app, ports=_minigame_api_ports)


install_minigame_service_workers(
    app,
    static_root=os.path.join(os.path.dirname(os.path.abspath(__file__)), 'static'),
)


install_leisure_ticket_api(
    app,
    db_available=lambda: DB_AVAILABLE,
    db_init_error=lambda: DB_INIT_ERROR,
    current_account_user=lambda: _current_account_user(),
    get_db_connection=lambda: get_db_connection(),
    admin_event=lambda kind, message: admin_event(kind, message),
    json_error=lambda message, status: _json_error(message, status),
    ticket_service=lambda: leisure_ticket,
    ticket_settlement=lambda: leisure_ticket_settlement,
)


install_minigame_2048_api(app, ports=_minigame_api_ports)


if __name__ == '__main__':
    print(
        f"Starting GTN instance={GTN_INSTANCE} id={GTN_INSTANCE_ID} "
        f"version={GTN_VERSION} sha={GTN_GIT_SHA or '-'} "
        f"bind={GTN_BIND_HOST}:{GTN_PORT} draining={is_instance_draining()}",
        flush=True,
    )
    # 休闲花园 2048 的周结算：不依赖有人打开小游戏，错过时点会补做。
    ensure_minigame_2048_settlement_worker()
    ensure_leisure_session_worker()
    # 段位月度结算（2026-10-02）：北京月末 23:59 锁定，错点补做、幂等。
    ensure_rank_monthly_settlement_worker()
    ensure_ranked_availability_worker()
    threading.Thread(
        target=_prewarm_public_card_cache_worker,
        name='public-cache-prewarm',
        daemon=True,
    ).start()
    # 卡顿看门狗从启动就开始跑：第一次连接/预热的卡顿也要有记录，
    # 而不是等第一个 socket 连上才有样本。
    ensure_event_loop_watchdog_started()
    if GTN_AI_1V1_TEST_ENABLED:
        threading.Thread(
            target=_prewarm_local_ai_worker,
            name='phelren-prewarm',
            daemon=True,
        ).start()
    socketio.run(app, host=GTN_BIND_HOST, port=GTN_PORT, debug=False)
