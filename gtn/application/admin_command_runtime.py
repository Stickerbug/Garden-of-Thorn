"""管理台命令引擎运行时模块（批35）。

从 app.py 迁出的 execute_admin_command 引擎及其 app.py 内独占辅助函数（共 71 个）。
宿主全局（数据库连接、socketio、业务服务、app.py 内工具函数等）不在导入期捕获，
全部通过 AdminCommandRuntimePorts 端口对象在调用时惰性解析，保持迁移前的
monkeypatch 语义、模块初始化顺序与旧版 __file__ 语义（APP_MODULE_FILE）。
"""

import json
import os
import re
import secrets
import shlex
import sqlite3
import subprocess
import time
from contextlib import closing
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from typing import Any, Callable


@dataclass(frozen=True)
class AdminCommandRuntimePorts:
    """宿主全局端口集合：每个字段是无参可调用对象，调用时读取宿主当前绑定。"""

    ADMIN_CARD_ZONE_ALIASES: Callable[[], Any]
    ADMIN_COMMAND_TREE: Callable[[], Any]
    ADMIN_EVENTS: Callable[[], Any]
    ADMIN_RESOURCE_ATTRS: Callable[[], Any]
    ADMIN_STATUS_ATTRS: Callable[[], Any]
    ADMIN_STATUS_CANONICAL: Callable[[], Any]
    APP_MODULE_FILE: Callable[[], Any]
    BUILTIN_SETUP_CARD_IDS: Callable[[], Any]
    CARD_DEFS: Callable[[], Any]
    CONTENT_DISABLE_FORCE_CARD_IDS: Callable[[], Any]
    CONTENT_DISABLE_SCOPES: Callable[[], Any]
    CardInstance: Callable[[], Any]
    DB_AVAILABLE: Callable[[], Any]
    DB_INIT_ERROR: Callable[[], Any]
    DEFAULT_RETENTION_DAYS: Callable[[], Any]
    GTN_DRAIN_FILE: Callable[[], Any]
    GTN_INSTANCE_ID: Callable[[], Any]
    GTN_PORT: Callable[[], Any]
    GTN_VERSION: Callable[[], Any]
    GameEngine: Callable[[], Any]
    MATCH_HISTORY: Callable[[], Any]
    VALID_MODERATION_ACTIONS: Callable[[], Any]
    VALID_REPORT_ACTIONS: Callable[[], Any]
    VANILLA_MOD_FILENAME: Callable[[], Any]
    _ADMIN_COMMUNITY_PORTS: Callable[[], Any]
    _ADMIN_REPLAY_PORTS: Callable[[], Any]
    _MAINTENANCE_NOTICE: Callable[[], Any]
    _MAINTENANCE_NOTICE_LOCK: Callable[[], Any]
    _STORY_PRESENCES: Callable[[], Any]
    _STORY_PRESENCE_LOCK: Callable[[], Any]
    _active_story_presences: Callable[[], Any]
    _apply_report_moderation_action: Callable[[], Any]
    _clear_ip_ban_status_cache: Callable[[], Any]
    _clear_room_pending_on_forfeit: Callable[[], Any]
    _disconnect_account_sockets: Callable[[], Any]
    _force_player_death_ignoring_saves: Callable[[], Any]
    _format_achievement_unlocked_items: Callable[[], Any]
    _lobby_chat_recent_locked: Callable[[], Any]
    _lock: Callable[[], Any]
    _notify_user_warning_record: Callable[[], Any]
    _player_uses_automatic_afk_check: Callable[[], Any]
    _rank_console_command: Callable[[], Any]
    _replay_cleanup_lock: Callable[[], Any]
    _schedule_game_over_cleanup: Callable[[], Any]
    _set_room_draw: Callable[[], Any]
    _translate_structured_admin_command: Callable[[], Any]
    account_integrity: Callable[[], Any]
    adjust_user_golden_dew: Callable[[], Any]
    adjust_user_thorn_dew: Callable[[], Any]
    admin_adjust_user_gr: Callable[[], Any]
    admin_change_user_password: Callable[[], Any]
    admin_change_username: Callable[[], Any]
    admin_clear_user_role: Callable[[], Any]
    admin_event: Callable[[], Any]
    admin_grant_user_achievement: Callable[[], Any]
    admin_grant_user_title: Callable[[], Any]
    admin_list_title_catalog: Callable[[], Any]
    admin_match_record: Callable[[], Any]
    admin_remove_user_title: Callable[[], Any]
    admin_restore_deleted_user: Callable[[], Any]
    admin_set_title_catalog_style: Callable[[], Any]
    admin_set_user_ban: Callable[[], Any]
    admin_set_user_gr: Callable[[], Any]
    admin_set_user_role: Callable[[], Any]
    admin_snapshot_user_gr: Callable[[], Any]
    afdian_service: Callable[[], Any]
    backfill_achievements_from_matches: Callable[[], Any]
    backfill_cards_played_achievements_from_matches: Callable[[], Any]
    backfill_match_thorn_dew_from_matches: Callable[[], Any]
    ban_error_payload: Callable[[], Any]
    battle_pass: Callable[[], Any]
    broadcast_game_state: Callable[[], Any]
    broadcast_lobby: Callable[[], Any]
    build_admin_players: Callable[[], Any]
    build_admin_rooms: Callable[[], Any]
    build_mod_loadout: Callable[[], Any]
    chat_mute_key: Callable[[], Any]
    checkpoint_db: Callable[[], Any]
    cleanup_old_replays: Callable[[], Any]
    cleanup_orphan_replay_blobs: Callable[[], Any]
    clear_leaderboard_cache: Callable[[], Any]
    command_error: Callable[[], Any]
    compensate_legacy_match_thorn_dew: Callable[[], Any]
    current_gr_season: Callable[[], Any]
    db_module: Callable[[], Any]
    deactivate_content_disable: Callable[[], Any]
    execute_admin_community_command: Callable[[], Any]
    execute_admin_replay_command: Callable[[], Any]
    execute_story_admin_command: Callable[[], Any]
    fill_room_draft_by_admin: Callable[[], Any]
    find_user_for_admin: Callable[[], Any]
    format_duration_zh: Callable[[], Any]
    get_admin_status_payload: Callable[[], Any]
    get_admin_status_payload_light: Callable[[], Any]
    get_db_connection: Callable[[], Any]
    get_report_detail: Callable[[], Any]
    get_user_achievement_center: Callable[[], Any]
    get_user_ban_status: Callable[[], Any]
    get_user_by_id: Callable[[], Any]
    get_user_golden_dew: Callable[[], Any]
    get_user_role_profile: Callable[[], Any]
    get_user_thorn_dew: Callable[[], Any]
    get_user_title_center: Callable[[], Any]
    invalidate_content_disable_cache: Callable[[], Any]
    is_instance_draining: Callable[[], Any]
    list_active_moderation_records: Callable[[], Any]
    list_admin_users: Callable[[], Any]
    list_card_draft_stats: Callable[[], Any]
    list_content_disables: Callable[[], Any]
    list_ip_bans: Callable[[], Any]
    list_leaderboard: Callable[[], Any]
    list_opening_event_stats: Callable[[], Any]
    list_reports: Callable[[], Any]
    list_repository_objects: Callable[[], Any]
    list_user_roles: Callable[[], Any]
    list_user_thorn_dew_transactions: Callable[[], Any]
    load_all_mods: Callable[[], Any]
    maintenance_notice_payload: Callable[[], Any]
    minigame_2048_service: Callable[[], Any]
    minigame_suika_service: Callable[[], Any]
    mute_user: Callable[[], Any]
    normalize_card_flag: Callable[[], Any]
    parse_title_style: Callable[[], Any]
    permanently_delete_repository_object: Callable[[], Any]
    player_loadout_hash: Callable[[], Any]
    players: Callable[[], Any]
    public_feedback: Callable[[], Any]
    rank_system: Callable[[], Any]
    rebuild_card_draft_win_stats_from_matches: Callable[[], Any]
    rebuild_gr_from_matches: Callable[[], Any]
    rebuild_user_play_seconds_from_matches: Callable[[], Any]
    rebuild_user_stats_from_matches: Callable[[], Any]
    recall_chat_messages_for_actor: Callable[[], Any]
    recall_chat_messages_from_sender: Callable[[], Any]
    recent_suspicious_events: Callable[[], Any]
    record_room_replay_action: Callable[[], Any]
    refresh_online_user_titles: Callable[[], Any]
    remove_player_by_admin: Callable[[], Any]
    render_admin_help: Callable[[], Any]
    resolve_report_entry: Callable[[], Any]
    room_mod_payload: Callable[[], Any]
    room_player_nickname: Callable[[], Any]
    rooms: Callable[[], Any]
    run_off_event_loop: Callable[[], Any]
    runtime_card_pool_issue: Callable[[], Any]
    runtime_disabled_mod_card_ids: Callable[[], Any]
    send_admin_game_chat_message: Callable[[], Any]
    send_afk_check_to_player: Callable[[], Any]
    send_system_broadcast: Callable[[], Any]
    set_instance_draining: Callable[[], Any]
    set_ip_ban: Callable[[], Any]
    set_room_player_attr: Callable[[], Any]
    set_user_equipped_titles: Callable[[], Any]
    set_user_title_name_style: Callable[[], Any]
    socketio: Callable[[], Any]
    spend_user_thorn_dew: Callable[[], Any]
    storage_summary: Callable[[], Any]
    title_style_json: Callable[[], Any]
    title_style_plain_text: Callable[[], Any]
    unknown_command_error: Callable[[], Any]
    update_user_warning: Callable[[], Any]
    upsert_content_disable: Callable[[], Any]
    vacuum_db: Callable[[], Any]


_PORTS = None


def install_admin_command_runtime(ports):
    """安装宿主端口对象；可重复安装（覆盖旧端口）。"""
    global _PORTS
    if not isinstance(ports, AdminCommandRuntimePorts):
        raise TypeError('ports must be an AdminCommandRuntimePorts instance')
    _PORTS = ports


def admin_display_time(value):
    try:
        if isinstance(value, (int, float)):
            dt = datetime.fromtimestamp(value, timezone.utc)
        else:
            text = str(value or '')
            if text.endswith('Z'):
                text = text[:-1] + '+00:00'
            dt = datetime.fromisoformat(text)
        if dt.tzinfo is not None:
            dt = dt.astimezone(timezone(timedelta(hours=8))).replace(tzinfo=None)
        else:
            dt = dt + timedelta(hours=8)
        return dt.strftime('%Y-%m-%d %H:%M:%S')
    except Exception:
        return str(value or '-')

def _update_story_presence_username(user_id, username):
    with _PORTS._STORY_PRESENCE_LOCK():
        for presence in _PORTS._STORY_PRESENCES().values():
            if int(presence.get('user_id') or 0) == int(user_id):
                presence['nickname'] = str(username)

def run_git_command(args, timeout=120):
    repo_dir = os.path.dirname(os.path.abspath(_PORTS.APP_MODULE_FILE()))
    proc = subprocess.run(
        ['git', '-C', repo_dir, *args],
        capture_output=True,
        text=True,
        encoding='utf-8',
        errors='replace',
        timeout=timeout,
        shell=False,
    )
    stdout = (proc.stdout or '').strip()
    stderr = (proc.stderr or '').strip()
    output = '\n'.join(part for part in (stdout, stderr) if part)
    return proc.returncode, output

def ensure_git_clean_tracked_worktree():
    checks = [
        (['diff', '--quiet', '--ignore-submodules', '--'], '存在未提交的工作区改动'),
        (['diff', '--cached', '--quiet', '--ignore-submodules', '--'], '存在已暂存但未提交的改动'),
    ]
    for args, message in checks:
        code, output = run_git_command(args, timeout=30)
        if code == 1:
            return False, message
        if code != 0:
            return False, output or message
    return True, ''

def run_admin_git_pull_main():
    remote = os.environ.get('GTN_GIT_REMOTE', 'origin').strip() or 'origin'
    branch = os.environ.get('GTN_GIT_BRANCH', 'main').strip() or 'main'
    if not re.fullmatch(r'[A-Za-z0-9._/-]+', remote) or not re.fullmatch(r'[A-Za-z0-9._/-]+', branch):
        return {'success': False, 'output': 'GTN_GIT_REMOTE 或 GTN_GIT_BRANCH 含有非法字符。'}

    code, inside = run_git_command(['rev-parse', '--is-inside-work-tree'], timeout=30)
    if code != 0 or inside.strip().lower() != 'true':
        return {'success': False, 'output': '当前代码目录不是 Git 仓库，无法拉取。'}

    code, current_branch = run_git_command(['rev-parse', '--abbrev-ref', 'HEAD'], timeout=30)
    if code != 0:
        return {'success': False, 'output': current_branch or '无法读取当前 Git 分支。'}
    current_branch = current_branch.strip()
    if current_branch != branch:
        return {
            'success': False,
            'output': f'当前分支是 {current_branch}，不是 {branch}。为避免误合并，已取消。',
        }

    clean, reason = ensure_git_clean_tracked_worktree()
    if not clean:
        return {'success': False, 'output': f'工作区不干净，已取消拉取：{reason}'}

    code, before = run_git_command(['rev-parse', '--short', 'HEAD'], timeout=30)
    if code != 0:
        return {'success': False, 'output': before or '无法读取当前提交。'}

    code, fetch_output = run_git_command(['fetch', '--prune', remote, branch], timeout=180)
    if code != 0:
        return {'success': False, 'output': f'fetch 失败：\n{fetch_output}'}

    target = f'{remote}/{branch}'
    code, merge_output = run_git_command(['merge', '--ff-only', target], timeout=180)
    if code != 0:
        return {'success': False, 'output': f'无法 fast-forward 到 {target}：\n{merge_output}'}

    code, after = run_git_command(['rev-parse', '--short', 'HEAD'], timeout=30)
    if code != 0:
        after = '?'
    before = before.strip()
    after = after.strip()
    changed = before != after
    output = [
        f'仓库：{os.path.dirname(os.path.abspath(_PORTS.APP_MODULE_FILE()))}',
        f'分支：{branch}',
        f'远程：{target}',
        f'提交：{before} -> {after}',
        merge_output or ('已更新。' if changed else '已经是最新。'),
    ]
    if changed:
        output.append('提示：代码已更新。如服务没有自动重启，请手动重启 Python 服务使新代码生效。')
    return {'success': True, 'output': '\n'.join(output)}

def find_player_sid(token):
    if token in _PORTS.players():
        return token
    exact = [sid for sid, p in _PORTS.players().items() if p.get('nickname') == token]
    if len(exact) == 1:
        return exact[0]
    lower = token.lower()
    fuzzy = [sid for sid, p in _PORTS.players().items() if lower in p.get('nickname', '').lower()]
    if len(fuzzy) == 1:
        return fuzzy[0]
    return None

def parse_int_token(value, name):
    try:
        return int(value)
    except Exception:
        raise ValueError(f'需要整数 <{name}>')

def resolve_admin_card_id(token):
    if token in _PORTS.CARD_DEFS():
        return token
    lowered = str(token or '').lower()
    matches = [cid for cid in _PORTS.CARD_DEFS() if cid.lower() == lowered]
    if len(matches) == 1:
        return matches[0]
    return None

def parse_givecard_options(tokens):
    count = 1
    tags = []
    fusion = 1
    fission = 1
    for token in tokens:
        if token.isdigit():
            count = parse_int_token(token, 'count')
            continue
        key, sep, value = token.partition('=')
        if not sep:
            raise ValueError(f'无法识别参数：{token}')
        key = key.lower().strip()
        value = value.strip()
        if key in ('count', 'n', '数量'):
            count = parse_int_token(value, 'count')
        elif key in ('tag', 'tags', 'flag', 'flags', '标签'):
            tags.extend([t.strip() for t in value.split(',') if t.strip()])
        elif key in ('fusion', 'fuse', '聚变'):
            fusion = parse_int_token(value, 'fusion')
        elif key in ('fission', 'split', '裂变'):
            fission = parse_int_token(value, 'fission')
        else:
            raise ValueError(f'未知参数：{key}')
    return {
        'count': max(1, min(count, 50)),
        'tags': tags,
        'fusion': max(1, fusion),
        'fission': max(1, fission),
    }

def _parse_bool_option(value):
    text = str(value or '').strip().lower()
    if text in ('1', 'true', 'yes', 'y', 'on', '是', '开'):
        return True
    if text in ('0', 'false', 'no', 'n', 'off', '否', '关'):
        return False
    raise ValueError(f'需要布尔值：{value}')

def parse_title_grant_options(tokens):
    options = {
        'title_id': '',
        'equip': False,
        'count': 1,
    }
    for token in tokens:
        key, sep, value = token.partition('=')
        if not sep:
            if token.lower() in ('equip', 'wear', '佩戴'):
                options['equip'] = True
                continue
            raise ValueError(f'无法识别参数：{token}')
        key = key.lower().strip()
        value = value.strip()
        if key in ('id', 'title_id', 'key', '称号id'):
            options['title_id'] = value
        elif key in ('equip', 'wear', '佩戴'):
            options['equip'] = _parse_bool_option(value)
        elif key in ('count', 'quantity', '数量'):
            try:
                options['count'] = max(1, min(int(value), 9999))
            except (TypeError, ValueError):
                raise ValueError('count 应为1至9999的整数')
        else:
            raise ValueError(f'未知参数：{key}')
    return options

def parse_report_resolution_options(tokens):
    options = {
        'target_action': 'none',
        'reporter_action': 'none',
        'duration_seconds': 0,
        'note': '',
    }
    note_parts = []
    for token in tokens:
        key, sep, value = str(token or '').partition('=')
        normalized_key = key.lower().strip()
        if not sep:
            note_parts.append(str(token))
            continue
        value = value.strip()
        if normalized_key in ('target', 'target_action', '被举报人'):
            options['target_action'] = value.lower()
        elif normalized_key in ('reporter', 'reporter_action', '举报人'):
            options['reporter_action'] = value.lower()
        elif normalized_key in ('duration', 'seconds', '时长'):
            try:
                options['duration_seconds'] = max(0, min(int(value), 60 * 60 * 24 * 1000))
            except (TypeError, ValueError):
                raise ValueError('duration 必须是0以上的秒数')
        elif normalized_key in ('note', 'reason', '备注', '原因'):
            if value:
                note_parts.append(value)
        else:
            raise ValueError(f'未知参数：{key}')
    for key in ('target_action', 'reporter_action'):
        if options[key] not in _PORTS.VALID_MODERATION_ACTIONS():
            raise ValueError('处罚动作必须是 none/warn/mute/ban/invalidate_match')
    options['note'] = ' '.join(note_parts).strip()[:500]
    return options

def format_role_profile(user, profile):
    if not profile:
        return f"{user['username']} (ID:{user.get('player_id') or '-'} 注册顺序：{user['id']}) 无特殊身份"
    perms = []
    if profile.get('is_admin_player'):
        perms.append('最高权限')
    if profile.get('can_direct_friend'):
        perms.append('直接加好友')
    if profile.get('chat_exempt'):
        perms.append('聊天无限制')
    return (
        f"{user['username']} (ID:{user.get('player_id') or '-'} 注册顺序：{user['id']}) "
        f"身份={profile.get('role_type')} "
        f"权限={','.join(perms) if perms else '-'}"
    )

def format_user_titles(user, center):
    items = list((center or {}).get('items') or [])
    header = f"{user['username']} (ID:{user.get('player_id') or '-'} 注册顺序：{user['id']})"
    if not items:
        return f'{header}\n暂无拥有的称号。'
    total = sum(max(0, int(item.get('quantity') or 0)) for item in items)
    lines = [header, f"称号 {len(items)} 种/{total} 个，最多佩戴 {(center or {}).get('max_equipped', 3)} 个："]
    for item in items:
        slots = list(item.get('equipped_slots') or [])
        worn = f"佩戴#{','.join(str(value) for value in slots)}" if slots else '未佩戴'
        lines.append(
            f"- {item.get('name') or '-'}  id={item.get('id') or '-'}  "
            f"数量={item.get('quantity') or 0}  color={item.get('color') or '-'}  {worn}  "
            f"来源={item.get('acquired_source') or item.get('source_type') or '-'}"
        )
    name_style = (center or {}).get('name_style') or {}
    if name_style:
        lines.append(
            f"昵称颜色：{name_style.get('title_name') or name_style.get('title_id')} / "
            f"{name_style.get('segment_text') or name_style.get('segment_id')}"
        )
    else:
        lines.append('昵称颜色：默认')
    return '\n'.join(lines)

def format_thorn_dew_user(user):
    if not user:
        return '账号不存在'
    free = int(user.get('thorn_dew_free') or 0)
    paid = int(user.get('thorn_dew_paid') or 0)
    total = free + paid
    return (
        f"{user.get('username')} (ID:{user.get('player_id') or '-'} 注册顺序：{user.get('id')})\n"
        f"荆露：{total}"
    )

def format_golden_dew_user(user):
    if not user:
        return '账号不存在'
    return (
        f"{user.get('username')} (ID:{user.get('player_id') or '-'} 注册顺序：{user.get('id')})\n"
        f"金露：{int(user.get('golden_dew') or 0)}"
    )

def format_rating_value(value):
    try:
        return str(int(round(float(value))))
    except (TypeError, ValueError):
        return '-'

def format_rating_user(user):
    if not user:
        return '账号不存在'
    season = _PORTS.current_gr_season()()
    return '\n'.join([
        f"{user.get('username')} (ID:{user.get('player_id') or '-'} 注册顺序：{user.get('id')})",
        f"赛季：{season.get('name')}（{admin_display_time(season.get('starts_at'))} 至 {admin_display_time(season.get('ends_at'))}）",
        f"赛季花阶分：{format_rating_value(user.get('season_gr'))} / 计分局：{int(user.get('season_ranked_games') or 0)}",
        f"总花阶分：{format_rating_value(user.get('total_gr'))} / 计分局：{int(user.get('total_ranked_games') or 0)}",
        f"历史最高：{format_rating_value(user.get('highest_gr'))}",
        f"有效对局：{user.get('games_played', 0)} 胜/负/平={user.get('wins', 0)}/{user.get('losses', 0)}/{user.get('draws', 0)}",
    ])

def format_reputation_user(user, context):
    if not user:
        return '账号不存在'
    profile = (context or {}).get('profile') or {}
    group = (context or {}).get('group')
    members = list((context or {}).get('members') or [])
    level_text = {
        'normal': '正常',
        'yellow': '低信誉（黄）',
        'orange': '低信誉（橙）',
        'red': '低信誉（红）',
    }.get(profile.get('level'), str(profile.get('level') or '-'))
    lines = [
        f"{user.get('username')} (ID:{user.get('player_id') or '-'} 注册顺序：{user.get('id')})",
        f"信誉：{profile.get('value', '-')}/100（{level_text}）",
        f"可排位：{'是' if profile.get('can_ranked') else '否'}  "
        f"可获成就：{'是' if profile.get('can_achievements') else '否'}  "
        f"荆露倍率：{profile.get('dew_multiplier', '-')}",
        f"关联组状态：{group.get('status') if group else '无关联'}",
    ]
    if group:
        lines.append(
            f"关联组信誉：{group.get('reputation')}/100  "
            f"最近恢复日期：{group.get('last_recovery_date') or '-'}"
        )
        if members:
            lines.append('关联组成员：' + '、'.join(
                f"{item.get('username')}#{item.get('user_id') or item.get('id')}"
                for item in members
            ))
    return '\n'.join(lines)

def format_reputation_ledger(user, rows):
    lines = [
        f"{user.get('username')} (ID:{user.get('player_id') or '-'} 注册顺序：{user.get('id')})",
        f"最近信誉流水 {len(rows)} 条：",
    ]
    if not rows:
        lines.append('暂无流水。')
    for row in rows:
        delta = int(row.get('delta') or 0)
        lines.append(
            f"{admin_display_time(row.get('created_at'))}  "
            f"{delta:+d}  {row.get('value_before')}→{row.get('value_after')}  "
            f"原因={row.get('reason_code') or '-'}"
            + (f"  对局={row.get('match_id')}" if row.get('match_id') else '')
        )
    return '\n'.join(lines)

def format_reputation_recover_preview(entities, detailed=False):
    if not entities:
        return '没有可执行每日恢复的目标。'
    total_days = sum(int(item.get('recoverable_days') or 0) for item in entities)
    total_amount = sum(int(item.get('recovery_amount') or 0) for item in entities)
    lines = [
        f'每日信誉恢复预览：目标 {len(entities)} 个，可恢复 {total_days} 天，预计共 +{total_amount} 信誉。',
    ]
    shown = entities if detailed else entities[:10]
    for item in shown:
        names = '、'.join(
            f"{member.get('username') or member.get('user_id')}#{member.get('user_id') or member.get('id')}"
            for member in (item.get('members') or [])
        ) or str(item.get('entity_id'))
        lines.append(
            f"- {names}：当前 {item.get('current')}，可恢复 {item.get('recoverable_days')} 天 "
            f"(+{item.get('recovery_amount') or 0})，最近恢复日期 {item.get('last_recovery_date') or '-'}"
        )
    if not detailed and len(entities) > 10:
        lines.append(f'… 其余 {len(entities) - 10} 个目标略。')
    lines.append('确认执行请输入：/account reputation recover <账号|all> confirm')
    return '\n'.join(lines)

def admin_rating_list_output(scope='season', limit=20):
    if not _PORTS.DB_AVAILABLE():
        return f'数据库不可用：{_PORTS.DB_INIT_ERROR() or "-"}'
    scope_text = 'total' if str(scope or '').lower() in ('total', 'all', '总榜') else 'season'
    try:
        safe_limit = max(1, min(int(limit or 20), 100))
    except (TypeError, ValueError):
        safe_limit = 20
    min_games = 20 if scope_text == 'total' else 8
    rows = _PORTS.list_leaderboard()(min_games=min_games, limit=safe_limit, scope=scope_text)
    if not rows:
        return '暂无符合条件的花阶分排行。'
    title = '总榜' if scope_text == 'total' else '赛季榜'
    lines = [f"花阶分{title}（最低计分局 {min_games}）", '排名  账号  花阶分  胜率  计分局  胜/负/平']
    for item in rows:
        ranked_games = item.get('total_ranked_games') if scope_text == 'total' else item.get('season_ranked_games')
        lines.append(
            f"{item.get('rank', '-'):<4}  {item.get('username', '-')}  {format_rating_value(item.get('gr'))}  "
            f"{float(item.get('win_rate') or 0):.1f}%  {ranked_games or 0}  "
            f"{item.get('wins', 0)}/{item.get('losses', 0)}/{item.get('draws', 0)}"
        )
    return '\n'.join(lines)

def admin_rating_rebuild_output(result, dry_run=True):
    skip_reasons = result.get('skip_reasons') or {}
    changed = result.get('changed') or []
    user_names = {}
    if _PORTS.DB_AVAILABLE() and changed:
        try:
            for item in changed[:30]:
                user = _PORTS.get_user_by_id()(item.get('user_id'))
                if user:
                    user_names[int(item.get('user_id'))] = user.get('username') or str(item.get('user_id'))
        except Exception:
            user_names = {}
    lines = [
        '花阶分历史重建预览' if dry_run else '花阶分历史重建已完成',
        f"历史对局：{result.get('matches', 0)}",
        f"计入对局：{result.get('counted_matches', 0)}",
        f"跳过对局：{result.get('skipped_matches', 0)}",
        f"昵称/ID恢复引用：{result.get('recovered_player_refs', 0)}",
    ]
    if skip_reasons:
        lines.append('跳过原因：' + '，'.join(f"{k}={v}" for k, v in sorted(skip_reasons.items())))
    if changed:
        lines.append('')
        lines.append('变化最大的账号：')
        for item in changed[:10]:
            uid = int(item.get('user_id') or 0)
            name = user_names.get(uid, str(uid))
            lines.append(
                f"{name}#{uid} 总榜 {format_rating_value(item.get('total_gr'))} "
                f"赛季 {format_rating_value(item.get('season_gr'))} "
                f"Δ{float(item.get('delta') or 0):+.1f} 局数={int(item.get('total_ranked_games') or 0)}"
            )
    if dry_run:
        lines.append('')
        lines.append('确认覆盖当前花阶分请输入：/data rating rebuild confirm')
    return '\n'.join(lines)

def admin_dew_backfill_output(result):
    dry_run = bool(result.get('dry_run'))
    lines = [
        '荆露历史补发预览' if dry_run else '荆露历史补发已完成',
        f"扫描对局：{result.get('matches_seen', 0)}",
        f"可补发/已补发对局：{result.get('matches_awarded', 0)}",
        f"补发流水：{result.get('transactions', 0)}",
        f"荆露合计：{result.get('total_dew', 0)}",
        f"昵称恢复账号引用：{result.get('recovered_player_refs', 0)}",
    ]
    skipped = result.get('skipped') or {}
    if skipped:
        lines.append('跳过原因：' + '，'.join(f"{k}={v}" for k, v in sorted(skipped.items())))
    errors = result.get('errors') or []
    if errors:
        lines.append('')
        lines.append(f"错误：{len(errors)} 条")
        for item in errors[:8]:
            lines.append(f"  match#{item.get('match_id')}: {item.get('error')}")
        if len(errors) > 8:
            lines.append(f"  ... 另有 {len(errors) - 8} 条")
    if dry_run:
        lines.append('')
        lines.append('确认补发请输入：/data dewbackfill confirm')
    return '\n'.join(lines)

def admin_achievement_backfill_output(result):
    dry_run = bool(result.get('dry_run'))
    cards = result.get('cards_played_backfill') or {}
    lines = [
        '成就历史补发预览' if dry_run else '成就历史补发已完成',
        f"扫描对局：{result.get('matches_seen', 0)}",
        f"含成就标记的对局：{result.get('matches_with_flags', 0)}",
        f"可补发的一次性成就事件：{result.get('flag_events_seen', 0)}",
        f"已解锁成就：{result.get('unlocked', 0)}",
        f"跳过无成就标记对局：{result.get('skipped_no_flags', 0)}",
        f"跳过累计型隐藏成就事件：{result.get('incremental_flags_skipped', 0)}",
        f"错误：{result.get('skipped_errors', 0)}",
    ]
    if cards:
        lines.extend([
            '',
            '花牌流转补偿：',
            f"  补偿对局/玩家：{cards.get('matches_compensated', 0)}/{cards.get('players_compensated', 0)}",
            f"  恢复或补偿进度：{cards.get('cards_total', 0)}张",
            f"  摘要精确恢复：{cards.get('summary_players', 0)}人次",
            f"  回放精确恢复：{cards.get('replay_players', 0)}人次",
            f"  无法恢复按15张补偿：{cards.get('fallback_players', 0)}人次，共{cards.get('fallback_cards', 0)}张",
            f"  已处理跳过：{cards.get('already_processed_players', 0)}人次",
            f"  恢复历史账号引用：{cards.get('recovered_player_refs', 0)}处",
            (
                f"  预计解锁/奖励：{cards.get('would_unlock', 0)}项/{cards.get('would_reward_dew', 0)}荆露"
                if dry_run else
                f"  实际解锁/奖励：{cards.get('unlocked', 0)}项/{cards.get('reward_dew_awarded', 0)}荆露"
            ),
        ])
        card_errors = cards.get('errors') or []
        if card_errors:
            lines.append(f"  花牌流转补偿错误：{len(card_errors)}条")
        if cards.get('batch_limit_reached'):
            lines.append('  花牌流转仍有未处理对局；请重复执行同一命令继续下一批。')
    examples = result.get('examples') or []
    if examples:
        lines.append('')
        lines.append('示例：')
        for item in examples[:8]:
            if item.get('unlocked'):
                lines.append(f"  match#{item.get('match_id')}: {', '.join(str(v) for v in item.get('unlocked') or [])}")
            else:
                lines.append(f"  match#{item.get('match_id')}: {item.get('events', 0)} 个可补事件")
    if dry_run:
        lines.append('')
        lines.append('确认补发请输入：/data achievementbackfill confirm')
    return '\n'.join(lines)

def admin_cards_played_backfill_output(result, user=None):
    dry_run = bool(result.get('dry_run'))
    user_label = (
        f"{user.get('username')}#{user.get('id')}" if isinstance(user, dict) else
        str(result.get('target_user_id') or '全部账号')
    )
    lines = [
        '花牌流转校正预览' if dry_run else '花牌流转校正已完成',
        f'账号：{user_label}',
        f"本批对局：{result.get('matches_compensated', 0)}",
        f"本批恢复进度：{result.get('cards_total', 0)}张",
        f"摘要/回放精确恢复：{result.get('summary_players', 0)}/{result.get('replay_players', 0)}人次",
        f"固定15张补偿：{result.get('fallback_players', 0)}人次，共{result.get('fallback_cards', 0)}张",
        f"已处理跳过：{result.get('already_processed_players', 0)}人次",
        f"超限回放：{result.get('oversized_replays', 0)}",
        (
            f"预计解锁/奖励：{result.get('would_unlock', 0)}项/{result.get('would_reward_dew', 0)}荆露"
            if dry_run else
            f"实际解锁/奖励：{result.get('unlocked', 0)}项/{result.get('reward_dew_awarded', 0)}荆露"
        ),
    ]
    fallback_reasons = result.get('fallback_reasons') or {}
    if fallback_reasons:
        lines.append('回退原因：' + '，'.join(f'{key}={value}' for key, value in sorted(fallback_reasons.items())))
    errors = result.get('errors') or []
    if errors:
        lines.append(f'错误：{len(errors)}条')
    if result.get('batch_limit_reached'):
        lines.append('仍有未处理历史对局；请重复执行同一命令继续下一批。')
    if dry_run:
        confirm_target = user.get('username') if isinstance(user, dict) else 'all'
        lines.append('')
        lines.append(
            f"确认本批校正请输入：/data cardsbackfill confirm {confirm_target} "
            f"{result.get('batch_limit') or 20}"
        )
    return '\n'.join(lines)

def _short_hash(value, length=12):
    text = str(value or '')
    return text[:length] if text else '-'

def _format_loadout_from_meta(meta):
    if not meta:
        return '无模组信息'
    mods = meta.get('mods_list') or []
    order = meta.get('v2_load_order') or []
    lines = [
        f"source={meta.get('mod_source', 'official')}",
        f"loadout={_short_hash(meta.get('loadout_hash') or meta.get('mods_hash'))}",
        f"v2={_short_hash(meta.get('v2_loadout_hash'))}",
        f"disabled={','.join(meta.get('disabled_mods') or []) or '-'}",
        f"mods={', '.join(mods) if mods else '-'}",
    ]
    if order:
        lines.append(f"v2_order={', '.join(order)}")
    if meta.get('community_mods'):
        lines.append(f"community={json.dumps(meta.get('community_mods'), ensure_ascii=False)[:600]}")
    return '\n'.join(lines)

def _find_online_player_for_admin(token):
    sid = find_player_sid(str(token or ''))
    if sid and sid in _PORTS.players():
        return sid, _PORTS.players()[sid]
    lowered = str(token or '').strip().lower()
    if not lowered:
        return None, None
    for psid, player in _PORTS.players().items():
        if lowered in (
            str(player.get('account_player_id') or '').lower(),
            str(player.get('user_id') or '').lower(),
        ):
            return psid, player
    for presence in _PORTS._active_story_presences()():
        presence_sid = f"story:{presence.get('user_id')}"
        if lowered not in (
            presence_sid.lower(),
            str(presence.get('nickname') or '').lower(),
            str(presence.get('account_player_id') or '').lower(),
            str(presence.get('user_id') or '').lower(),
        ):
            continue
        return presence_sid, {
            'nickname': presence.get('nickname', '?'),
            'display_name': presence.get('nickname', '?'),
            'user_id': presence.get('user_id'),
            'account_player_id': presence.get('account_player_id') or '',
            'status': 'story',
            'mode': 'story',
            'room_id': None,
            'spectating_room': None,
            'beta_mode': bool(presence.get('beta_mode')),
            'mods_list': [],
            'ip': presence.get('ip') or '',
            'story_online': True,
        }
    return None, None

def _sync_admin_username_to_online_players(user):
    try:
        user_id = int(user.get('id'))
    except (TypeError, ValueError, AttributeError):
        return []
    username = str(user.get('username') or '').strip()
    if not username:
        return []
    updated_sids = []
    with _PORTS._lock():
        for sid, player in _PORTS.players().items():
            try:
                matches = int(player.get('user_id') or 0) == user_id
            except (TypeError, ValueError):
                matches = False
            if not matches:
                continue
            player['nickname'] = username
            player['display_name'] = username
            updated_sids.append(sid)
        for room in _PORTS.rooms().values():
            for player_index, sid in enumerate(getattr(room, 'player_sids', []) or []):
                profile = _PORTS.players().get(sid) or getattr(room, 'disconnected_players', {}).get(sid) or {}
                try:
                    matches = int(profile.get('user_id') or 0) == user_id
                except (TypeError, ValueError):
                    matches = False
                if not matches:
                    continue
                profile['nickname'] = username
                profile['display_name'] = username
                names = getattr(room.engine, 'player_names', []) or []
                if player_index < len(names):
                    names[player_index] = username
    _update_story_presence_username(user_id, username)
    return updated_sids

def _format_online_player_detail(sid, player):
    lines = [
        f"在线玩家：{player.get('nickname', '?')}",
        f"sid={sid}",
        f"账号ID={player.get('user_id') or '-'} 玩家ID={player.get('account_player_id') or '-'}",
        f"状态={zh_status(player.get('status'))} 模式={player.get('mode', '-')}",
        f"房间={player.get('room_id') if player.get('room_id') is not None else '-'} 观战={player.get('spectating_room') if player.get('spectating_room') is not None else '-'}",
        f"内测={bool(player.get('beta_mode'))}",
        f"loadout={_short_hash(_PORTS.player_loadout_hash()(player))}",
    ]
    return '\n'.join(lines)

def admin_user_deleted_suffix(user):
    """账号输出里的注销角标（未注销返回空串）。"""
    if not isinstance(user, dict) or not user.get('deleted'):
        return ''
    return f"（已注销 {admin_display_time(user.get('deleted_at'))}）"

def admin_player_get_output(identifier):
    sid, player = _find_online_player_for_admin(identifier)
    blocks = []
    if player:
        blocks.append(_format_online_player_detail(sid, player))
    if _PORTS.DB_AVAILABLE():
        user = _PORTS.find_user_for_admin()(identifier)
        if user:
            blocks.append(
                '\n'.join([
                    f"注册账号：{user.get('username')}{admin_user_deleted_suffix(user)}",
                    f"注册顺序={user.get('id')} 玩家ID={user.get('player_id') or '-'}",
                    f"状态={'已注销（' + admin_display_time(user.get('deleted_at')) + '），可用 account restore 恢复；原密码可登录' if user.get('deleted') else '正常'}",
                    f"有效对局={user.get('games_played', 0)} 胜/负/平={user.get('wins', 0)}/{user.get('losses', 0)}/{user.get('draws', 0)}",
                    f"花阶分：赛季 {format_rating_value(user.get('season_gr'))}（{int(user.get('season_ranked_games') or 0)}局）/ 总榜 {format_rating_value(user.get('total_gr'))}（{int(user.get('total_ranked_games') or 0)}局）",
                    f"总对局时长={_PORTS.format_duration_zh()(user.get('play_seconds') or 0)}",
                    f"荆露={user.get('thorn_dew_total', 0)}（普通 {user.get('thorn_dew_free', 0)}） 金露={user.get('golden_dew', 0)}",
                    f"创建={admin_display_time(user.get('created_at'))} 上次下线={admin_display_time(user.get('last_login_at'))}",
                ])
            )
    if not blocks:
        return f'找不到玩家或账号：{identifier}'
    return '\n\n'.join(blocks)

def admin_room_get_output(room_id):
    rid = int(room_id)
    if rid not in _PORTS.rooms():
        return f'不存在房间：{rid}'
    room = _PORTS.rooms()[rid]
    e = room.engine
    lines = [
        f"房间 #{rid} mode={room.mode} beta={bool(getattr(room, 'beta_mode', False))}",
        f"阶段={zh_phase(getattr(e, 'phase', ''))} 回合={getattr(e, 'round_num', 0)} 当前玩家={getattr(e, 'current_player', '-')}",
        f"game_over={bool(getattr(e, 'game_over', False))} winner={getattr(e, 'winner', '-')} winning_team={getattr(e, 'winning_team', '-')}",
        f"观战={len(getattr(room, 'spectators', []) or [])} 日志={len(getattr(e, 'log', []) or [])} 聊天={len(getattr(room, 'chat_history', []) or [])}",
        f"action_timer_player={getattr(room, 'action_timer_player', None)} remaining={int(getattr(room, 'action_timer_remaining', 0) or 0)}s",
        f"pending_response={bool(getattr(e, 'pending_response', None))} pending_choice={bool(getattr(e, 'pending_choice', None))} pending_v2_ui={bool(getattr(e, 'pending_v2_ui', None))}",
        f"disconnected={len(getattr(room, 'disconnected_players', {}) or {})} rematch_votes={len(getattr(room, '_rematch_votes', set()) or set())}",
        '',
        '玩家：',
    ]
    for pidx, psid in enumerate(getattr(room, 'player_sids', []) or []):
        ps = e.players[pidx] if pidx < len(getattr(e, 'players', []) or []) else None
        online = psid in _PORTS.players()
        name = _PORTS.room_player_nickname()(room, psid, '?')
        hp = f"H={ps.health}/{ps.max_health} E={ps.elixir}/{ps.max_elixir} M={ps.magic}/{ps.max_magic}" if ps else ''
        lines.append(f"  {pidx}: {name} sid={psid} {'在线' if online else '断线/离线'} {hp}")
    lines.extend(['', '模组：', _format_loadout_from_meta(_PORTS.room_mod_payload()(room))])
    return '\n'.join(lines)

def admin_room_log_output(room_id, count=40):
    rid = int(room_id)
    if rid not in _PORTS.rooms():
        return f'不存在房间：{rid}'
    try:
        safe_count = max(1, min(int(count or 40), 200))
    except Exception:
        safe_count = 40
    logs = list(getattr(_PORTS.rooms()[rid].engine, 'log', []) or [])[-safe_count:]
    return '\n'.join(logs) or '暂无战斗日志。'

def admin_room_chat_output(room_id, count=60):
    rid = int(room_id)
    if rid not in _PORTS.rooms():
        return f'不存在房间：{rid}'
    try:
        safe_count = max(1, min(int(count or 60), 200))
    except Exception:
        safe_count = 60
    items = list(getattr(_PORTS.rooms()[rid], 'chat_history', []) or [])[-safe_count:]
    lines = []
    for entry in items:
        if entry.get('type') == 'time':
            lines.append(f"--- {entry.get('display_time') or admin_display_time(entry.get('time'))} ---")
            continue
        repeat = int(entry.get('repeat_count') or 1)
        repeat_text = f" ×{repeat}" if repeat > 1 else ''
        lines.append(f"{admin_display_time(entry.get('time'))} [{entry.get('chat_channel') or 'public'}] {entry.get('nickname', '?')}: {entry.get('text', '')}{repeat_text}")
    return '\n'.join(lines) or '暂无房间聊天。'

def admin_room_state_output(room_id):
    rid = int(room_id)
    if rid not in _PORTS.rooms():
        return f'不存在房间：{rid}'
    room = _PORTS.rooms()[rid]
    e = room.engine
    payload = {
        'room_id': rid,
        'mode': room.mode,
        'phase': getattr(e, 'phase', ''),
        'round': getattr(e, 'round_num', 0),
        'current_player': getattr(e, 'current_player', None),
        'game_over': bool(getattr(e, 'game_over', False)),
        'winner': getattr(e, 'winner', None),
        'action_timer': {
            'player': getattr(room, 'action_timer_player', None),
            'remaining': int(getattr(room, 'action_timer_remaining', 0) or 0),
        },
        'pending': {
            'response': bool(getattr(e, 'pending_response', None)),
            'choice': bool(getattr(e, 'pending_choice', None)),
            'v2_ui': bool(getattr(e, 'pending_v2_ui', None)),
        },
        'players': [],
    }
    for pidx, psid in enumerate(getattr(room, 'player_sids', []) or []):
        ps = e.players[pidx] if pidx < len(getattr(e, 'players', []) or []) else None
        payload['players'].append({
            'index': pidx,
            'name': _PORTS.room_player_nickname()(room, psid, '?'),
            'sid': psid,
            'online': psid in _PORTS.players(),
            'health': getattr(ps, 'health', None),
            'max_health': getattr(ps, 'max_health', None),
            'hand': len(getattr(ps, 'hand', []) or []) if ps else None,
            'deck': len(getattr(ps, 'deck', []) or []) if ps else None,
            'equipment': len(getattr(ps, 'equipment', []) or []) if ps else None,
        })
    return json.dumps(payload, ensure_ascii=False, indent=2)

def admin_mod_list_output():
    mods = _PORTS.load_all_mods()()
    if not mods:
        return '没有已加载模组。'
    lines = ['模组  版本  作者  卡牌  来源']
    for mod in mods:
        info = getattr(mod, 'info', {}) or {}
        info_get = info.get if isinstance(info, dict) else lambda key, default=None: getattr(info, key, default)
        name = getattr(mod, 'name', '') or info_get('name_cn') or info_get('name') or getattr(mod, 'id', '?')
        version = getattr(mod, 'version', '') or info_get('version') or '-'
        author = getattr(mod, 'author', '') or info_get('author') or '-'
        cards = len(getattr(mod, 'cards', []) or [])
        source = getattr(mod, 'source', '') or getattr(mod, 'filepath', '') or '-'
        lines.append(f"{name}  {version}  {author}  {cards}  {source}")
    return '\n'.join(lines)

def admin_mod_loadout_output(identifier):
    token = str(identifier or '').strip()
    if not token:
        return '缺少 <sid|昵称|房间ID>'
    if token.isdigit() and int(token) in _PORTS.rooms():
        room = _PORTS.rooms()[int(token)]
        return f"房间 #{token} 模组组合：\n{_format_loadout_from_meta(_PORTS.room_mod_payload()(room))}"
    sid, player = _find_online_player_for_admin(token)
    if not player:
        return f'找不到在线玩家或房间：{identifier}'
    return f"{player.get('nickname', '?')} 模组组合：\n{_format_loadout_from_meta(player)}"

def admin_storage_summary_output():
    if not _PORTS.DB_AVAILABLE():
        return f'数据库不可用：{_PORTS.DB_INIT_ERROR() or "-"}'
    payload = _PORTS.storage_summary()()
    db = payload.get('db', {})
    replays = payload.get('replays', {})
    mods = payload.get('mod_blobs', {})
    cards = payload.get('card_snapshots', {})
    return '\n'.join([
        f"DB: {db.get('path', '-')} total={db.get('total_file_bytes', 0)} bytes sqlite={db.get('db_file_bytes', 0)} wal={db.get('wal_file_bytes', 0)} shm={db.get('shm_file_bytes', 0)}",
        f"Replays: count={replays.get('count', 0)} bytes={replays.get('bytes', 0)} old={replays.get('old_count', 0)} old_bytes={replays.get('old_bytes', 0)} retention={replays.get('retention_days', '-')}",
        f"Community mod snapshots: count={mods.get('community_count', 0)} bytes={mods.get('community_bytes', 0)} orphan={mods.get('orphan_count', 0)} orphan_bytes={mods.get('orphan_bytes', 0)}",
        f"Card snapshots: count={cards.get('count', 0)} bytes={cards.get('bytes', 0)} orphan={cards.get('orphan_count', 0)} orphan_bytes={cards.get('orphan_bytes', 0)}",
    ])

def admin_diagnose_stuck_output():
    lines = []
    now = time.time()
    for rid, room in _PORTS.rooms().items():
        e = room.engine
        reasons = []
        if getattr(e, 'pending_response', None):
            reasons.append('pending_response')
        if getattr(e, 'pending_choice', None):
            reasons.append('pending_choice')
        if getattr(e, 'pending_v2_ui', None):
            reasons.append('pending_v2_ui')
        if getattr(room, 'action_lock', None) and room.action_lock.locked():
            reasons.append('action_lock')
        if getattr(room, 'disconnected_players', None):
            reasons.append(f"disconnected={len(room.disconnected_players)}")
        if getattr(room, 'created_at', 0) and now - room.created_at > 7200 and not getattr(e, 'game_over', False):
            reasons.append('long_running')
        if reasons:
            lines.append(f"#{rid} {room.mode} phase={getattr(e, 'phase', '')} round={getattr(e, 'round_num', 0)} reasons={','.join(reasons)}")
    return '\n'.join(lines) or '没有发现明显卡住房间。'

def make_admin_card_instance(card_id, options):
    card = _PORTS.CardInstance()(def_id=card_id)
    tags = [t for t in options.get('tags', []) if t]
    if tags:
        card.instance_flags = set(getattr(card, 'instance_flags', set()) or set())
        card.instance_flags.update(_PORTS.normalize_card_flag()(tag) for tag in tags)
    fusion = int(options.get('fusion', 1) or 1)
    fission = int(options.get('fission', 1) or 1)
    card.fusion_level = max(1, fusion)
    card.fission_level = max(1, fission)
    card.fusion_multiplier = float(card.fusion_level)
    card.fission_count = max(0, card.fission_level - 1)
    # 管理台指定的裂变/聚变层数即该实例的卡面基线（双加数体系）。
    card.fission_base = card.fission_level
    card.fusion_base = card.fusion_level
    return card

def normalize_admin_card_zone(token):
    zone = _PORTS.ADMIN_CARD_ZONE_ALIASES().get(str(token or '').strip().lower())
    if not zone:
        raise ValueError('区域必须是 hand/deck/discard/exile/equipment/all')
    return zone

def parse_delcard_selector(token):
    text = str(token or '').strip()
    lowered = text.lower()
    if lowered in ('all', '*', '全部'):
        return {'type': 'all', 'value': None, 'label': 'all'}
    if lowered.startswith('#'):
        return {'type': 'index', 'value': parse_int_token(lowered[1:], 'index'), 'label': text}
    key, sep, value = text.partition('=')
    if sep:
        key = key.lower().strip()
        value = value.strip()
        if key in ('instance', 'instance_id', 'id', 'iid', '实例'):
            return {'type': 'instance', 'value': parse_int_token(value, 'instance_id'), 'label': text}
        if key in ('index', 'idx', 'i', 'pos', '序号'):
            return {'type': 'index', 'value': parse_int_token(value, 'index'), 'label': text}
        if key in ('card', 'card_id', 'def', 'def_id', '卡牌'):
            card_id = resolve_admin_card_id(value) or value
            return {'type': 'card', 'value': card_id, 'label': card_id}
        raise ValueError(f'未知选择器：{key}')
    if lowered.isdigit():
        return {'type': 'instance', 'value': parse_int_token(lowered, 'instance_id'), 'label': text}
    card_id = resolve_admin_card_id(text) or text
    return {'type': 'card', 'value': card_id, 'label': card_id}

def parse_delcard_count(tokens, selector):
    count = None if selector.get('type') == 'all' else 1
    for token in tokens:
        lowered = str(token or '').strip().lower()
        if lowered in ('all', '*', '全部'):
            count = None
            continue
        key, sep, value = lowered.partition('=')
        if sep:
            if key not in ('count', 'n', '数量'):
                raise ValueError(f'未知参数：{key}')
            lowered = value
        count = parse_int_token(lowered, 'count')
    if count is not None:
        count = max(1, min(int(count), 500))
    return count

def _admin_zone_items(ps, zone):
    if zone == 'equipment':
        return ps.equipment
    return getattr(ps, zone)

def _admin_card_from_item(item):
    return getattr(item, 'card_instance', item)

def _admin_card_label(card):
    if not card:
        return '?'
    cd = _PORTS.CARD_DEFS().get(getattr(card, 'def_id', ''), None)
    name = cd.name_cn if cd else getattr(card, 'def_id', '?')
    return f'{name}#{getattr(card, "instance_id", "?")}'

def _admin_room_player(room_id, pidx):
    room = _PORTS.rooms().get(int(room_id))
    if room is None:
        return None, None, f'不存在房间：{room_id}'
    try:
        player_index = int(pidx)
    except (TypeError, ValueError):
        return room, None, '玩家序号必须是整数'
    engine_players = getattr(room.engine, 'players', []) or []
    if player_index < 0 or player_index >= len(engine_players):
        return room, None, f'玩家序号必须在 0-{len(engine_players) - 1} 之间'
    return room, engine_players[player_index], ''

def admin_game_player_info_output(room_id, pidx):
    with _PORTS._lock():
        room, ps, error = _admin_room_player(room_id, pidx)
        if error:
            return error
        player_index = int(pidx)
        player_sids = getattr(room, 'player_sids', []) or []
        sid = player_sids[player_index] if player_index < len(player_sids) else None
        name = _PORTS.room_player_nickname()(room, sid, f'Player {player_index}')
        statuses = _admin_status_items(ps)
        return '\n'.join([
            f'房间 #{room_id} 玩家 {player_index}: {name}',
            f'H={ps.health}/{ps.max_health} E={ps.elixir}/{ps.max_elixir} M={ps.magic}/{ps.max_magic} 护甲={ps.armor}',
            f'手牌={len(ps.hand)} 抽牌堆={len(ps.deck)} 弃牌堆={len(ps.discard)} 放逐区={len(ps.exile)} 装备={len(ps.equipment)}',
            '状态：' + (', '.join(f'{key}={value}' for key, value in statuses) if statuses else '无'),
        ])

def _admin_status_items(ps):
    items = []
    for attr, name in sorted(_PORTS.ADMIN_STATUS_CANONICAL().items(), key=lambda item: item[1]):
        value = getattr(ps, attr, 0)
        numeric = int(bool(value)) if isinstance(value, bool) else int(value or 0)
        if numeric:
            items.append((name, numeric))
    for name, value in sorted((getattr(ps, 'custom_statuses', {}) or {}).items()):
        try:
            numeric = int(value or 0)
        except (TypeError, ValueError):
            continue
        if numeric:
            items.append((str(name), numeric))
    return items

def _admin_status_value(ps, status):
    status_key = str(status or '').strip()
    attr = _PORTS.ADMIN_STATUS_ATTRS().get(status_key.lower()) or _PORTS.ADMIN_STATUS_ATTRS().get(status_key)
    if attr:
        value = getattr(ps, attr, 0)
        return int(bool(value)) if isinstance(value, bool) else int(value or 0), attr
    custom = getattr(ps, 'custom_statuses', {}) or {}
    return int(custom.get(status_key, 0) or 0), None

def _set_admin_status_value(engine, ps, status, value):
    status_key = str(status or '').strip()
    attr = _PORTS.ADMIN_STATUS_ATTRS().get(status_key.lower()) or _PORTS.ADMIN_STATUS_ATTRS().get(status_key)
    value = max(0, int(value))
    if attr:
        current = getattr(ps, attr, 0)
        setattr(ps, attr, bool(value) if isinstance(current, bool) else value)
        return _PORTS.ADMIN_STATUS_CANONICAL().get(attr, status_key), value
    ps.custom_statuses = getattr(ps, 'custom_statuses', {}) or {}
    if status_key in ('status_immune', 'immune', '状态免疫'):
        for alias in ('status_immune', 'immune', '状态免疫'):
            ps.custom_statuses.pop(alias, None)
        if value:
            ps.custom_statuses['status_immune'] = 1
        return 'status_immune', 1 if value else 0
    if value:
        ps.custom_statuses[status_key] = value
    else:
        ps.custom_statuses.pop(status_key, None)
    try:
        engine._normalize_status_value(ps, status_key)
    except Exception:
        pass
    return status_key, value

def admin_game_status(room_id, pidx, action, status=None, value=None):
    action = str(action or 'list').lower()
    with _PORTS._lock():
        room, ps, error = _admin_room_player(room_id, pidx)
        if error:
            return False, error
        if action == 'list':
            items = _admin_status_items(ps)
            return True, '\n'.join(f'{name}={amount}' for name, amount in items) or '无状态。'
        if action == 'get':
            if not status:
                return False, '缺少状态ID'
            amount, _attr = _admin_status_value(ps, status)
            return True, f'{status}={amount}'
        if action == 'clear':
            for attr in _PORTS.ADMIN_STATUS_CANONICAL():
                current = getattr(ps, attr, 0)
                setattr(ps, attr, False if isinstance(current, bool) else 0)
            ps.custom_statuses = {}
            changed = '全部状态'
        elif action in ('set', 'add', 'remove'):
            if not status:
                return False, '缺少状态ID'
            current, _attr = _admin_status_value(ps, status)
            amount = 1 if value is None else int(value)
            target = amount if action == 'set' else current + amount if action == 'add' else current - amount
            normalized, final_value = _set_admin_status_value(room.engine, ps, status, target)
            changed = f'{normalized}={final_value}'
        else:
            return False, '操作必须是 list/get/set/add/remove/clear'
        _PORTS.record_room_replay_action()(room, 'admin_status_change', None, {
            'player_id': int(pidx), 'action': action, 'status': status, 'value': value,
        })
    _PORTS.broadcast_game_state()(room)
    return True, f'已修改房间 {room_id} 玩家 {pidx}：{changed}'

def admin_game_card_list_output(room_id, pidx, zone='all'):
    try:
        normalized_zone = normalize_admin_card_zone(zone or 'all')
    except ValueError as exc:
        return str(exc)
    with _PORTS._lock():
        _room, ps, error = _admin_room_player(room_id, pidx)
        if error:
            return error
        zones = ['hand', 'deck', 'discard', 'exile', 'equipment'] if normalized_zone == 'all' else [normalized_zone]
        lines = []
        for zone_name in zones:
            items = list(_admin_zone_items(ps, zone_name) or [])
            lines.append(f'[{zone_name}] {len(items)}')
            lines.extend(f'  #{index} {_admin_card_label(_admin_card_from_item(item))}' for index, item in enumerate(items))
        return '\n'.join(lines)

def admin_game_pending_output(room_id):
    with _PORTS._lock():
        room = _PORTS.rooms().get(int(room_id))
        if room is None:
            return f'不存在房间：{room_id}'
        engine = room.engine
        payload = {
            'phase': getattr(engine, 'phase', None),
            'current_player': getattr(engine, 'current_player', None),
            'pending_response': getattr(engine, 'pending_response', None),
            'pending_choice': getattr(engine, 'pending_choice', None),
            'pending_v2_ui': getattr(engine, 'pending_v2_ui', None),
            'action_lock': bool(getattr(room, 'action_lock', None) and room.action_lock.locked()),
            'timer_player': getattr(room, 'action_timer_player', None),
            'timer_remaining': getattr(room, 'action_timer_remaining', None),
        }
    return json.dumps(payload, ensure_ascii=False, indent=2, default=str)

def _admin_selector_matches(item, selector):
    card = _admin_card_from_item(item)
    if selector['type'] == 'all':
        return True
    if selector['type'] == 'instance':
        return getattr(card, 'instance_id', None) == selector['value']
    if selector['type'] == 'card':
        return getattr(card, 'def_id', None) == selector['value']
    return False

def zh_status(value):
    return {
        'lobby': '大厅',
        'in_game': '对局中',
        'spectating': '观战中',
        'minigame': '小游戏中',
        'reconnecting': '重连中',
        'solo': '单人训练',
        'story': '故事模式',
        'tutorial': '新手教程',
    }.get(value, value)

def zh_phase(value):
    return {
        'action': '行动',
        'draw': '抽牌',
        'response': '响应',
        'choice': '选择',
        'playing': '进行中',
        'draft': '选牌',
        'event_select': '配装倾向',
        'game_over': '结束',
    }.get(value, value)

def set_maintenance_notice(message, seconds, actor='adminconsole'):
    """在页面最顶端挂一条公告，并把同样的文案发进聊天广播。"""
    msg = str(message or '').strip()[:500]
    if not msg:
        raise ValueError('公告内容不能为空')
    try:
        duration = int(seconds)
    except (TypeError, ValueError):
        raise ValueError('公告时长必须是整数秒')
    duration = max(5, min(duration, 3600))
    now = time.time()
    with _PORTS._MAINTENANCE_NOTICE_LOCK():
        _PORTS._MAINTENANCE_NOTICE().update({
            'message': msg,
            'started_at': now,
            'expires_at': now + duration,
            'sequence': int(_PORTS._MAINTENANCE_NOTICE().get('sequence') or 0) + 1,
        })
        snapshot = dict(_PORTS._MAINTENANCE_NOTICE())
    payload = _PORTS.maintenance_notice_payload()(snapshot, now=now)
    _PORTS.socketio().emit('maintenance_banner', payload)
    sent = _PORTS.send_system_broadcast()(msg)
    _PORTS.admin_event()('admin', f'maintenance notice {duration}s: {msg} ({actor})')
    return {'notice': payload, 'sent': sent}

def _resolve_content_card(token):
    query = str(token or '').strip().casefold()
    matches = []
    for card_id, card_def in _PORTS.CARD_DEFS().items():
        values = {
            str(card_id).strip().casefold(),
            str(getattr(card_def, 'name_cn', '') or '').strip().casefold(),
            str(getattr(card_def, 'name_en', '') or '').strip().casefold(),
        }
        if query in values:
            matches.append((card_id, card_def))
    if not matches:
        return None, f'找不到卡牌：{token}'
    ids = {item[0] for item in matches}
    if len(ids) > 1:
        return None, '卡牌名称不唯一，请改用 ID：' + '、'.join(sorted(ids))
    return matches[0], None

def _resolve_content_mod(token):
    query = str(token or '').strip().casefold()
    matches = []
    for mod in _PORTS.load_all_mods()():
        info = getattr(mod, 'info', None)
        manifest = getattr(mod, 'manifest', None)
        values = {
            str(mod.filename or '').strip().casefold(),
            str(getattr(info, 'id', '') or '').strip().casefold(),
            str(getattr(manifest, 'id', '') or '').strip().casefold(),
            str(getattr(info, 'name', '') or '').strip().casefold(),
            str(getattr(info, 'name_cn', '') or '').strip().casefold(),
            str(getattr(info, 'name_en', '') or '').strip().casefold(),
        }
        if query in values:
            matches.append(mod)
    filenames = {mod.filename for mod in matches}
    if not matches:
        return None, f'找不到模组：{token}'
    if len(filenames) > 1:
        return None, '模组名称不唯一，请改用文件名：' + '、'.join(sorted(filenames))
    return matches[0], None

def _parse_content_duration(value):
    text = str(value or '').strip().lower()
    if text in ('', '0', 'permanent', 'forever', 'manual', '永久'):
        return None
    match = re.fullmatch(r'(\d+)(s|m|h|d|w)?', text)
    if not match:
        raise ValueError('时长格式应为 30m、2h、7d、1w 或 permanent')
    number = int(match.group(1))
    multiplier = {'s': 1, 'm': 60, 'h': 3600, 'd': 86400, 'w': 604800, None: 1}[match.group(2)]
    seconds = number * multiplier
    if seconds <= 0 or seconds > 10 * 365 * 86400:
        raise ValueError('时长必须大于0且不超过10年')
    return seconds

def _parse_content_options(tokens, default_scope='all'):
    options = {'scope': default_scope, 'source_scope': '', 'duration': None, 'reason': '', 'force': False, 'provided': set()}
    reason_parts = []
    for token in tokens:
        text = str(token or '').strip()
        lower = text.lower()
        if lower == 'force':
            options['force'] = True
        elif lower.startswith('mode='):
            options['scope'] = lower.split('=', 1)[1] or 'all'
            options['provided'].add('scope')
        elif lower.startswith('from='):
            options['source_scope'] = lower.split('=', 1)[1] or 'all'
        elif lower.startswith('duration='):
            options['duration'] = _parse_content_duration(lower.split('=', 1)[1])
            options['provided'].add('duration')
        elif lower.startswith('reason='):
            reason_parts.append(text.split('=', 1)[1])
            options['provided'].add('reason')
        elif re.fullmatch(r'\d+(?:s|m|h|d|w)', lower) or lower in ('permanent', 'forever', '永久'):
            options['duration'] = _parse_content_duration(lower)
            options['provided'].add('duration')
        else:
            reason_parts.append(text)
            options['provided'].add('reason')
    if options['scope'] not in _PORTS.CONTENT_DISABLE_SCOPES() and options['scope'] != 'all-scopes':
        raise ValueError('mode 必须是 ' + '、'.join(_PORTS.CONTENT_DISABLE_SCOPES()))
    if options['source_scope'] and options['source_scope'] not in _PORTS.CONTENT_DISABLE_SCOPES():
        raise ValueError('from 必须是 ' + '、'.join(_PORTS.CONTENT_DISABLE_SCOPES()))
    options['reason'] = ' '.join(part for part in reason_parts if part).strip()
    return options

def _content_object(kind, token):
    kind = str(kind or '').lower()
    if kind == 'card':
        resolved, error = _resolve_content_card(token)
        if error:
            return None, error
        card_id, card_def = resolved
        return {
            'kind': 'card', 'id': card_id,
            'label': f'{card_def.name_cn}/{card_def.name_en} ({card_id})',
            'requires_force': card_id in _PORTS.CONTENT_DISABLE_FORCE_CARD_IDS(),
        }, None
    if kind == 'mod':
        mod, error = _resolve_content_mod(token)
        if error:
            return None, error
        info = getattr(mod, 'info', None)
        label = getattr(info, 'name_cn', '') or getattr(info, 'name', '') or mod.filename
        return {
            'kind': 'mod', 'id': mod.filename,
            'label': f'{label} ({mod.filename})',
            'requires_force': mod.filename == _PORTS.VANILLA_MOD_FILENAME(),
        }, None
    return None, '类型必须是 card 或 mod'

def _format_content_disable(row):
    active = bool(row.get('active'))
    expires = row.get('expires_at') or '手动恢复前'
    expired = False
    if active and row.get('expires_at'):
        try:
            expired = datetime.fromisoformat(str(row['expires_at']).replace('Z', '+00:00')).timestamp() <= time.time()
        except Exception:
            expired = False
    state_label = '已过期' if expired else ('停用' if active else '已恢复')
    return (
        f"#{row.get('id')} [{state_label}] {row.get('content_type')} "
        f"{row.get('content_id')} mode={row.get('scope_mode')} 到期={expires}\n"
        f"原因：{row.get('reason') or '未填写'} | 操作者：{row.get('disabled_by') or '-'} | 更新：{row.get('updated_at') or '-'}"
    )

def execute_admin_command(line, _internal=False, actor='adminconsole'):
    raw = (line or '').strip()
    if not raw:
        return {'success': False, 'output': _PORTS.command_error()('', 0, '指令')}
    if raw.startswith('/'):
        raw = raw[1:].lstrip()
        if not raw:
            return {'success': False, 'output': _PORTS.command_error()('/', 1, '指令')}
    try:
        parts = shlex.split(raw)
    except ValueError as exc:
        return {'success': False, 'output': f'指令解析失败：{exc}'}
    cmd = parts[0].lower()
    public_roots = {
        name for name, meta in _PORTS.ADMIN_COMMAND_TREE().items()
        if not meta.get('hidden')
    }
    if not _internal and cmd not in public_roots:
        return {'success': False, 'output': _PORTS.unknown_command_error()(raw, cmd)}
    if cmd == 'help':
        return {'success': True, 'output': _PORTS.render_admin_help()(parts[1:])}
    translated, structured_error = _PORTS._translate_structured_admin_command()(parts)
    if structured_error:
        return {'success': False, 'output': structured_error}
    if translated:
        return execute_admin_command(translated, _internal=True, actor=actor)
    if cmd == 'clear':
        return {'success': True, 'output': '', 'clear': True}
    if cmd == 'storyadmin':
        if not _PORTS.DB_AVAILABLE():
            return {'success': False, 'output': f'数据库不可用：{_PORTS.DB_INIT_ERROR() or "-"}'}
        result = _PORTS.execute_story_admin_command()(parts[1:], actor=actor)
        if result.get('success') and result.get('story_admin_audit'):
            _PORTS.admin_event()(
                'admin',
                f"story admin operation {result['story_admin_audit']} by {actor}",
            )
        return result
    community_result = _PORTS.execute_admin_community_command()(
        cmd, parts, raw, actor=actor, ports=_PORTS._ADMIN_COMMUNITY_PORTS(),
    )
    if community_result is not None:
        return community_result
    if cmd in {
        'publicfeedback-list',
        'publicfeedback-get',
        'publicfeedback-status',
        'publicfeedback-priority',
        'publicfeedback-note',
        'publicfeedback-tags',
        'publicfeedback-link',
        'publicfeedback-unlink',
        'publicfeedback-fixversion',
        'publicfeedback-reopen',
        'publicfeedback-votes',
        'publicfeedback-hide',
        'publicfeedback-audit',
        'publicfeedback-oldfeedback',
        'afdian-plans',
        'afdian-plan-set',
        'afdian-sku-set',
        'afdian-orders',
        'afdian-credit',
        'afdian-reconcile',
        'afdian-pageurl',
        'minigame-state',
        'minigame-score',
        'minigame-record-add',
        'minigame-record-clear',
        'minigame-reset',
        'minigame-top',
        'minigame-periods',
        'minigame-settle',
        'minigame-history',
    }:
        if not _PORTS.DB_AVAILABLE():
            return {'success': False, 'output': f'数据库不可用：{_PORTS.DB_INIT_ERROR() or "-"}'}
        if cmd.startswith('afdian-'):
            try:
                if cmd == 'afdian-plans':
                    plans = _PORTS.afdian_service().public_plans()
                    lines = [
                        f"  {plan['name']}：{('¥' + plan['price']) if plan['price'] else '自定金额'}"
                        for plan in plans
                    ]
                    return {
                        'success': True,
                        'output': '赞助档位（累计金额称号，不发放金露）：\n' + '\n'.join(lines),
                    }
                if cmd == 'afdian-plan-set':
                    if len(parts) < 5 or parts[2] != 'set':
                        return {'success': False, 'output': '用法：afdian plan set <plan_id> <荆露/月> [名称]'}
                    # parts: afdian plan set <plan_id> <dew> [name...]
                    result = _PORTS.afdian_service().admin_set_plan(parts[3], int(parts[4]), ' '.join(parts[5:])[:60])
                    if not result.get('ok'):
                        return {'success': False, 'output': str(result.get('error') or '配置失败')}
                    suffix = f"（{' '.join(parts[5:])[:60]}）" if len(parts) > 5 else ''
                    if not result.get('active', 1):
                        return {'success': True, 'output': f"已停用方案 {result['plan_id']} 的兑换映射"}
                    return {'success': True,
                            'output': f"已配置方案 {result['plan_id']} = {result['dew_amount']} 荆露/月{suffix}（配 0 = 停用）"}
                if cmd == 'afdian-sku-set':
                    # parts: afdian sku set <荆露/份> <价格方案名称...> [price=金额]
                    if len(parts) < 5 or parts[2] != 'set':
                        return {'success': False,
                                'output': '用法：afdian sku set <荆露/份> <价格方案名称...> [price=金额]'
                                          '（名称要与爱发电购买项里填的一致；price 供无 SKU 明细订单按总价兜底）'}
                    name_tokens = parts[4:]
                    price = ''
                    if name_tokens and name_tokens[-1].lower().startswith('price='):
                        price = name_tokens[-1][6:]
                        name_tokens = name_tokens[:-1]
                    result = _PORTS.afdian_service().admin_set_sku(int(parts[3]), ' '.join(name_tokens)[:80], price=price)
                    if not result.get('ok'):
                        return {'success': False, 'output': str(result.get('error') or '配置失败')}
                    suffix = f"、价格 ¥{result['price']}" if result.get('price') else ''
                    return {'success': True,
                            'output': f"已配置价格方案「{result['name']}」= {result['dew_amount']} 荆露/份{suffix}"}
                if cmd == 'afdian-orders':
                    try:
                        limit = int(parts[2]) if len(parts) >= 3 else 20
                    except (TypeError, ValueError):
                        limit = 20
                    orders = _PORTS.afdian_service().admin_list_orders(limit)
                    if not orders:
                        return {'success': True, 'output': '订单账本为空。'}
                    status_names = {'credited': '已确认', 'unmatched': '无绑定码', 'unmapped': '金额无效',
                                    'manual': '人工确认', 'pending': '处理中'}
                    lines = [
                        f"{o['out_trade_no']}  {o['status']}({status_names.get(o['status'], o['status'])})  "
                        f"{o['plan_name'] or o['plan_id']}×{o['month']}  ¥{o['total_amount']}  "
                        f"码={o['bind_code'] or '-'}  user={o['game_user_id'] or '-'}  {o['received_at'][:16]}"
                        for o in orders]
                    return {'success': True, 'output': f'最近 {len(orders)} 条订单：\n' + '\n'.join(lines)}
                if cmd == 'afdian-credit':
                    if len(parts) < 4:
                        return {'success': False, 'output': '用法：afdian credit <订单号> <账号ID> [原因]'}
                    result = _PORTS.afdian_service().admin_credit(
                        parts[2], int(parts[3]), reason=' '.join(parts[4:])[:120],
                    )
                    if not result.get('ok'):
                        return {'success': False, 'output': str(result.get('error') or '确认失败')}
                    return {'success': True,
                            'output': f"已人工确认赞助 {result['out_trade_no']}：¥{result['total_amount']}（未发放金露）"}
                if cmd == 'afdian-pageurl':
                    current = _PORTS.afdian_service().get_page_url()
                    if len(parts) < 3 or not parts[2].strip():
                        return {'success': True,
                                'output': f'当前爱发电主页链接：{current or "（未设置）"}'
                                          '。用法：afdian pageurl https://afdian.com/a/…（空串清除）'}
                    result = _PORTS.afdian_service().admin_set_page_url(parts[2])
                    if not result.get('ok'):
                        return {'success': False, 'output': str(result.get('error') or '设置失败')}
                    _PORTS.admin_event()('admin', f'afdian pageurl set by {actor}')
                    return {'success': True,
                            'output': f"已设置爱发电主页链接：{result['page_url'] or '（已清除）'}"}
                if cmd == 'afdian-reconcile':
                    try:
                        pages = int(parts[2]) if len(parts) >= 3 else 2
                    except (TypeError, ValueError):
                        pages = 2
                    result = _PORTS.afdian_service().requery_recent(pages=pages)
                    if not result.get('ok'):
                        return {'success': False, 'output': str(result.get('error') or '对账失败')}
                    counted = result.get('counted') or {}
                    detail = '，'.join(f"{k}×{v}" for k, v in counted.items()) or '无新订单'
                    return {'success': True, 'output': f"对账完成：拉取 {result.get('total', 0)} 条（{detail}）"}
            except sqlite3.OperationalError as exc:
                if 'locked' in str(exc).lower() or 'busy' in str(exc).lower():
                    return {'success': False, 'output': '数据库暂时繁忙，请稍后再试。'}
                raise
            except (TypeError, ValueError) as exc:
                return {'success': False, 'output': f'参数无效：{exc}'}
        if cmd.startswith('minigame-'):

            def _mg_service(game):
                if game == 'suika':
                    return _PORTS.minigame_suika_service(), 'minigame_suika_games'
                return _PORTS.minigame_2048_service(), 'minigame_2048_games'

            def _mg_resolve_account(conn, token):
                token = str(token or '').strip()
                if re.fullmatch(r'[0-9]+', token):
                    row = conn.execute('SELECT id, username FROM users WHERE id = ?',
                                       (int(token),)).fetchone()
                    if row is not None:
                        return row
                return conn.execute('SELECT id, username FROM users WHERE username_lower = ?',
                                    (token.lower(),)).fetchone()

            def _mg_active_game(conn, table, uid):
                return conn.execute(
                    'SELECT * FROM ' + table + " WHERE user_id = ? AND status = 'active'"
                    ' ORDER BY id DESC LIMIT 1', (uid,)).fetchone()

            try:
                if cmd == 'minigame-history':
                    # 休闲花园游玩记录（两游戏合并）：游戏种类 + 最终得分 + 结算荆露。
                    token = parts[1] if len(parts) >= 2 else ''
                    if not token:
                        return {'success': False, 'output': '用法：minigame history <账号> [数量]'}
                    limit = 20
                    if len(parts) >= 3 and re.fullmatch(r'[0-9]+', parts[2]):
                        limit = min(100, max(1, int(parts[2])))
                    with closing(_PORTS.get_db_connection()()) as conn:
                        _PORTS.minigame_2048_service().ensure_schema(conn)
                        _PORTS.minigame_suika_service().ensure_schema(conn)
                        account = _mg_resolve_account(conn, token)
                        if account is None:
                            return {'success': False, 'output': '账号不存在：' + token}
                        uid = int(account['id'])
                        rows = conn.execute(
                            '''
                            SELECT g.kind, g.game_id, g.score, g.best, g.play_mode, g.status, g.updated_at,
                                   (SELECT r.amount FROM minigame_2048_rewards r
                                    WHERE r.period_key = 'gameover-' || g.kind || '-' || g.game_id
                                      AND r.user_id = ?) AS dew
                            FROM (
                                SELECT '2048' AS kind, id AS game_id, score, max_tile AS best,
                                       play_mode, status, updated_at
                                FROM minigame_2048_games WHERE user_id = ?
                                UNION ALL
                                SELECT 'suika' AS kind, id AS game_id, score, max_tier AS best,
                                       play_mode, status, updated_at
                                FROM minigame_suika_games WHERE user_id = ?
                            ) AS g
                            ORDER BY g.updated_at DESC LIMIT ?
                            ''',
                            (uid, uid, uid, limit),
                        ).fetchall()
                    if not rows:
                        return {'success': True,
                                'output': account['username'] + '(#' + str(account['id']) + ') 没有休闲花园游玩记录'}
                    titles = {'2048': 'Craft Eternal', 'suika': '合成大花花'}
                    lines = [account['username'] + '(#' + str(account['id']) + ') 最近 '
                             + str(len(rows)) + ' 局游玩记录：']
                    for row in rows:
                        kind = str(row['kind'])
                        mode = '门票' if str(row['play_mode'] or '') == 'ticket' else '普通'
                        state = '进行中' if str(row['status'] or '') == 'active' else '已结束'
                        best = ('最高方块 ' + str(int(row['best'] or 0))) if kind == '2048' \
                            else ('最高档 ' + str(int(row['best'] or 0)))
                        dew_txt = ''
                        if int(row['dew'] or 0) > 0:
                            dew_txt = '，结算 +' + str(int(row['dew'])) + ' 荆露'
                        lines.append('  ' + titles.get(kind, kind) + ' ' + str(int(row['score'] or 0)) + '分（'
                                     + best + '）' + dew_txt + ' ' + mode + ' ' + state + ' '
                                     + str(row['updated_at'])[:16])
                    return {'success': True, 'output': chr(10).join(lines)}
                game_key = parts[1].lower() if len(parts) >= 2 else ''
                if game_key not in ('2048', 'suika'):
                    return {'success': False, 'output': '游戏必须是 2048 或 suika'}
                svc, games_table = _mg_service(game_key)
                with closing(_PORTS.get_db_connection()()) as conn:
                    svc.ensure_schema(conn)

                if cmd == 'minigame-state':
                    with closing(_PORTS.get_db_connection()()) as conn:
                        account = _mg_resolve_account(conn, parts[2])
                        if account is None:
                            return {'success': False, 'output': '账号不存在：' + parts[2]}
                        game = _mg_active_game(conn, games_table, account['id'])
                        records = conn.execute(
                            'SELECT score, max_tile, verified_at FROM minigame_2048_records '
                            'WHERE user_id = ? ORDER BY verified_at DESC LIMIT 5',
                            (account['id'],)).fetchall()
                    lines = ['账号 ' + account['username'] + '(#' + str(account['id']) + ') ' + game_key + ' 活动局：']
                    if game is None:
                        lines.append('  无活动局')
                    else:
                        lines.append('  uid=' + str(game['game_uid']) + ' score=' + str(game['score'])
                                     + ' ops=' + str(game['op_index']) + ' updated=' + str(game['updated_at'])[:16])
                    lines.append('最近记录：' + ('；'.join(
                        str(r['score']) + '分/' + str(r['max_tile']) + '档@' + str(r['verified_at'])[:10]
                        for r in records) or '无'))
                    return {'success': True, 'output': chr(10).join(lines)}
                if cmd == 'minigame-score':
                    if len(parts) < 4:
                        return {'success': False, 'output': '用法：minigame score <2048|suika> <账号> <分数>'}
                    new_score = max(0, int(parts[3]))
                    with closing(_PORTS.get_db_connection()()) as conn:
                        account = _mg_resolve_account(conn, parts[2])
                        if account is None:
                            return {'success': False, 'output': '账号不存在：' + parts[2]}
                        game = _mg_active_game(conn, games_table, account['id'])
                        if game is None:
                            return {'success': False, 'output': '该账号没有活动局'}
                        conn.execute(
                            'UPDATE ' + games_table + ' SET score = ?, updated_at = ? WHERE id = ?',
                            (new_score, _PORTS.minigame_2048_service().now_iso(), game['id']))
                        conn.commit()
                    _PORTS.admin_event()('game', 'minigame score set ' + game_key + ' '
                                + account['username'] + ' ' + str(game['score']) + ' -> ' + str(new_score))
                    return {'success': True,
                            'output': ('已把 ' + account['username'] + ' 的 ' + game_key + ' 活动局分数从 '
                                       + str(game['score']) + ' 改为 ' + str(new_score)
                                       + '（客户端分数更低时会被分数回退规则拒绝同步，追上后恢复）')}
                if cmd in ('minigame-record-add', 'minigame-record-clear'):
                    sub = 'add' if cmd == 'minigame-record-add' else 'clear'
                    token = parts[2] if len(parts) >= 3 else ''
                    with closing(_PORTS.get_db_connection()()) as conn:
                        account = _mg_resolve_account(conn, token)
                        if account is None:
                            return {'success': False, 'output': '账号不存在：' + token}
                        if sub == 'add':
                            if len(parts) < 4:
                                return {'success': False,
                                        'output': '用法：minigame record add <2048|suika> <账号> <分数> [最大档]'}
                            score = max(0, int(parts[3]))
                            max_tile = int(parts[4]) if len(parts) >= 5 else 0
                            game = _mg_active_game(conn, games_table, account['id'])
                            if game is None:
                                svc.load_state(conn, account['id'])
                                game = _mg_active_game(conn, games_table, account['id'])
                            max_op = conn.execute(
                                'SELECT COALESCE(MAX(op_index), 0) AS m FROM minigame_2048_records '
                                'WHERE game_id = ?', (game['id'],)).fetchone()['m']
                            stamp = _PORTS.minigame_2048_service().now_iso()
                            conn.execute(
                                'INSERT INTO minigame_2048_records'
                                ' (user_id, game_id, score, max_tile, op_index, rules_version,'
                                '  verified_at, source, created_at, game_key)'
                                " VALUES (?, ?, ?, ?, ?, ?, ?, 'manual', ?, ?)",
                                (account['id'], game['id'], score, max(0, max_tile),
                                 int(max_op) + 1, svc.RULES_VERSION, stamp, stamp, game_key))
                            conn.commit()
                        else:
                            if len(parts) >= 4:
                                cursor = conn.execute(
                                    'DELETE FROM minigame_2048_records WHERE user_id = ? AND score = ?',
                                    (account['id'], int(parts[3])))
                            else:
                                cursor = conn.execute(
                                    'DELETE FROM minigame_2048_records WHERE user_id = ?',
                                    (account['id'],))
                            conn.commit()
                            removed = cursor.rowcount
                    _PORTS.admin_event()('game', 'minigame record ' + sub + ' ' + game_key + ' ' + account['username']
                                + ' by ' + actor)
                    if sub == 'add':
                        return {'success': True,
                                'output': '已为 ' + account['username'] + ' 插入 ' + game_key
                                          + ' 榜单记录：' + str(score) + ' 分'}
                    return {'success': True,
                            'output': '已清除 ' + account['username'] + ' 的 ' + str(removed)
                                      + ' 条 ' + game_key + ' 榜单记录'}
                if cmd == 'minigame-reset':
                    token = parts[2] if len(parts) >= 3 else ''
                    with closing(_PORTS.get_db_connection()()) as conn:
                        account = _mg_resolve_account(conn, token)
                        if account is None:
                            return {'success': False, 'output': '账号不存在：' + token}
                        svc.restart_game(conn, account['id'])
                    _PORTS.admin_event()('game', 'minigame reset ' + game_key + ' ' + account['username'])
                    return {'success': True,
                            'output': '已关闭 ' + account['username'] + ' 的 ' + game_key + ' 活动局，下次进入开新局'}
                if cmd == 'minigame-top':
                    window = parts[2] if len(parts) >= 3 and parts[2] in ('14d', 'timed', 'all') else '14d'
                    try:
                        limit = int(parts[3]) if len(parts) >= 4 else 10
                    except ValueError:
                        limit = 10
                    limit = max(1, min(limit, 50))
                    with closing(_PORTS.get_db_connection()()) as conn:
                        table = svc.leaderboard_cached(conn, window=window, limit=limit)
                    lines = ['#' + str(e['rank']) + ' ' + str(e['username']) + ' ' + str(e['score'])
                             + '分（最高档 ' + str(e['max_tile']) + '）'
                             for e in table.get('entries') or []]
                    return {'success': True,
                            'output': game_key + ' 榜单（' + window + '）：' + chr(10) + (chr(10).join(lines) or '暂无')}
                if cmd == 'minigame-periods':
                    try:
                        limit = int(parts[2]) if len(parts) >= 3 else 8
                    except ValueError:
                        limit = 8
                    with closing(_PORTS.get_db_connection()()) as conn:
                        rows = (svc.period_history(conn, limit=limit, game_key=game_key)
                                if game_key == '2048'
                                else svc.period_history(conn, limit=limit))
                    if not rows:
                        return {'success': True, 'output': '暂无奖期记录'}
                    lines = [str(r['period_key']) + '  ' + str(r['status']) + '  参与者'
                             + str(r['participants']) + '  发放' + str(r['pool']) for r in rows]
                    return {'success': True, 'output': '奖期历史：' + chr(10) + chr(10).join(lines)}
                if cmd == 'minigame-settle':
                    with closing(_PORTS.get_db_connection()()) as conn:
                        results = svc.settle_due(conn)
                    summary = '、'.join(r['period_key'] + ':' + r['status'] for r in results) or '无到期奖期'
                    return {'success': True, 'output': '结算完成：' + summary}
            except sqlite3.OperationalError as exc:
                if 'locked' in str(exc).lower() or 'busy' in str(exc).lower():
                    return {'success': False, 'output': '数据库暂时繁忙，请稍后再试。'}
                raise
            except (TypeError, ValueError) as exc:
                return {'success': False, 'output': '参数无效：' + str(exc)}
        status_names = {
            'new': '待确认', 'needs_info': '需补充', 'confirmed': '已确认',
            'in_progress': '修复中', 'fixed': '已修复', 'duplicate': '重复',
            'unreproducible': '无法复现', 'by_design': '设计如此', 'invalid': '不予处理',
            'under_review': '审核中', 'accepted': '已采纳', 'partially_accepted': '采纳一半',
            'planned': '已规划',
            'rejected': '已拒绝',
        }
        try:
            if cmd == 'publicfeedback-oldfeedback':
                try:
                    limit = max(1, min(int(parts[2] if len(parts) >= 3 else '30'), 100))
                except (TypeError, ValueError):
                    limit = 30
                with closing(_PORTS.get_db_connection()()) as conn:
                    rows = conn.execute(
                        '''
                        SELECT t.id, t.user_id, t.category, t.title, t.status,
                               t.updated_at,
                               (SELECT COUNT(*) FROM feedback_messages m
                                WHERE m.thread_id = t.id AND m.hidden = 0) AS message_count,
                               (SELECT m.message FROM feedback_messages m
                                WHERE m.thread_id = t.id AND m.hidden = 0
                                ORDER BY m.id DESC LIMIT 1) AS last_message
                        FROM feedback_threads t
                        WHERE t.category IN ('bug', 'suggestion')
                        ORDER BY t.updated_at DESC, t.id DESC
                        LIMIT ?
                        ''',
                        (limit,),
                    ).fetchall()
                if not rows:
                    return {'success': True, 'output': '没有旧版 Bug/建议工单。'}
                lines = [f'旧版工单：{len(rows)} 条（只读审计，常规界面不可见）']
                for row in rows:
                    last = str(row['last_message'] or '').replace('\n', ' ')[:80]
                    lines.append(
                        f"  #{row['id']} [{row['category']}] user={row['user_id']} {row['title']} "
                        f"状态={row['status']} 消息={row['message_count']} 更新={row['updated_at']}"
                        + (f" 最新：{last}" if last else '')
                    )
                return {'success': True, 'output': '\n'.join(lines)}
            if cmd == 'publicfeedback-list':
                if len(parts) < 2 or str(parts[1]).lower() not in ('bug', 'suggestion', 'internal'):
                    return {
                        'success': False,
                        'output': _PORTS.command_error()(raw, len(raw), 'publicfeedback list <bug|suggestion|internal> [状态] [数量]'),
                    }
                kind = str(parts[1]).lower()
                status = parts[2] if len(parts) >= 3 and parts[2].lower() != 'all' else ''
                try:
                    per_page = max(1, min(int(parts[3] if len(parts) >= 4 else '20'), 50))
                except (TypeError, ValueError):
                    per_page = 20
                page = _PORTS.public_feedback().list_public_issues(
                    None,
                    kind=kind,
                    status=status,
                    include_hidden=True,
                    sort='priority',
                    page=1,
                    per_page=per_page,
                )
                items = page.get('items') or []
                if not items:
                    return {'success': True, 'output': f'没有 {kind} 公开反馈。'}
                lines = [f"{kind} 公开反馈：{page.get('total')} 条（显示前 {len(items)}）"]
                for item in items:
                    author = (item.get('author') or {}).get('username') or '已注销玩家'
                    hidden = ' [已隐藏]' if not item.get('visible') else ''
                    lines.append(
                        f"  #{item['id']} [{status_names.get(item['status'], item['status'])}] "
                        f"P{item.get('priority') or 0} {item.get('vote_count', 0)}票 {item.get('comment_count', 0)}评论 "
                        f"{author} {item.get('title')}{hidden}"
                    )
                return {'success': True, 'output': '\n'.join(lines)}

            if cmd == 'publicfeedback-get':
                if len(parts) < 2:
                    return {'success': False, 'output': _PORTS.command_error()(raw, len(raw), 'publicfeedback get <问题ID>')}
                detail = _PORTS.public_feedback().get_public_issue(None, parts[1], include_hidden=True)
                author = (detail.get('author') or {}).get('username') or '已注销玩家'
                body = detail.get('body') or ''
                if len(body) > 800:
                    body = body[:800] + '\n…（正文已截断）'
                lines = [
                    f"#{detail['id']} [{status_names.get(detail.get('status'), detail.get('status'))}] "
                    f"{detail.get('kind')}",
                    f"标题：{detail.get('title')}",
                    f"作者：{author} | 可见={detail.get('visible')} | 置顶={detail.get('pinned')} | "
                    f"优先级={detail.get('priority') or 0} | 票数={detail.get('vote_count')} | 评论={detail.get('comment_count')}",
                    f"创建={detail.get('created_at')} | 更新={detail.get('updated_at')}",
                ]
                if detail.get('replay_id'):
                    lines.append(f"回放：{detail['replay_id']}")
                lines.extend(['', body])
                if detail.get('status_history'):
                    lines.extend(['', '状态历史：'])
                    for entry in detail['status_history']:
                        actor = (entry.get('actor') or {}).get('username') or 'adminconsole'
                        reason = f"：{entry.get('reason')}" if entry.get('reason') else ''
                        lines.append(
                            f"  {actor} {status_names.get(entry.get('from_status'), entry.get('from_status') or '-')}"
                            f" → {status_names.get(entry.get('to_status'), entry.get('to_status'))}"
                            f"{reason} @ {entry.get('created_at')}"
                        )
                if detail.get('staff_notes'):
                    lines.extend([f"内部备注 {len(detail['staff_notes'])} 条（详情见网页端）"])
                return {'success': True, 'output': '\n'.join(lines)}

            if cmd == 'publicfeedback-status':
                if len(parts) < 3:
                    return {'success': False, 'output': _PORTS.command_error()(raw, len(raw), 'publicfeedback status <问题ID> <目标状态> [原因]')}
                reason = ' '.join(parts[3:]) if len(parts) > 3 else ''
                result = _PORTS.public_feedback().set_public_issue_status(actor, parts[1], parts[2], reason=reason)
                _PORTS.admin_event()('admin', f'publicfeedback status #{parts[1]} -> {parts[2]} by {actor}')
                return {
                    'success': True,
                    'output': f"问题 #{result.get('id')} 状态已改为 {status_names.get(result.get('status'), result.get('status'))}。",
                }

            if cmd == 'publicfeedback-priority':
                if len(parts) < 3:
                    return {'success': False, 'output': _PORTS.command_error()(raw, len(raw), 'publicfeedback priority <问题ID> <0-5> [sort=数值] [pin] [unpin]')}
                try:
                    priority = int(parts[2])
                except (TypeError, ValueError):
                    return {'success': False, 'output': '优先级必须为0-5的整数。'}
                pinned = None
                sort_order = None
                for token in parts[3:]:
                    key, sep, value = str(token).partition('=')
                    key = key.lower()
                    if not sep and key in ('pin', 'unpin'):
                        if pinned in (0, 1) and bool(pinned) != (key == 'pin'):
                            return {'success': False, 'output': 'pin 与 unpin 不能同时出现。'}
                        pinned = 1 if key == 'pin' else 0
                    elif sep and key == 'sort':
                        try:
                            sort_order = float(value)
                        except ValueError:
                            return {'success': False, 'output': 'sort 必须是数值。'}
                    else:
                        return {'success': False, 'output': f'未知参数：{token}'}
                result = _PORTS.public_feedback().set_public_issue_priority(
                    actor,
                    parts[1],
                    priority=priority,
                    pinned=pinned,
                    sort_order=sort_order,
                )
                _PORTS.admin_event()('admin', f'publicfeedback priority #{result.get("id")} = {priority} by {actor}')
                return {
                    'success': True,
                    'output': f"问题 #{result.get('id')} 优先级={result.get('priority')} 置顶={result.get('pinned')}。",
                }

            if cmd == 'publicfeedback-note':
                if len(parts) < 3:
                    return {'success': False, 'output': _PORTS.command_error()(raw, len(raw), 'publicfeedback note <问题ID> <备注>')}
                note = _PORTS.public_feedback()._add_staff_note(actor, parts[1], ' '.join(parts[2:]))
                _PORTS.admin_event()('admin', f'publicfeedback note #{note.get("issue_id")} by {actor}')
                return {'success': True, 'output': f"已为问题 #{note.get('issue_id')} 添加内部备注 #{note.get('id')}。"}

            if cmd == 'publicfeedback-tags':
                if len(parts) < 2:
                    return {'success': False, 'output': _PORTS.command_error()(raw, len(raw), 'publicfeedback tags <问题ID> <标签...>')}
                result = _PORTS.public_feedback().set_public_issue_tags(actor, parts[1], parts[2:])
                _PORTS.admin_event()('admin', f'publicfeedback tags issue={parts[1]} by {actor}')
                return {'success': True, 'output': f"问题 #{parts[1]} 标签：{'、'.join(result['tags']) or '（无）'}"}

            if cmd == 'publicfeedback-link':
                if len(parts) < 3:
                    return {'success': False, 'output': _PORTS.command_error()(raw, len(raw), 'publicfeedback link <来源ID> <目标ID> [related|duplicates|fix_caused] [原因]')}
                relation = parts[3] if len(parts) > 3 and parts[3] in ('related', 'duplicates', 'fix_caused') else 'related'
                note_index = 4 if len(parts) > 3 and parts[3] in ('related', 'duplicates', 'fix_caused') else 3
                result = _PORTS.public_feedback().link_public_issues(
                    actor,
                    parts[1],
                    parts[2],
                    relation=relation,
                    note=' '.join(parts[note_index:]) if len(parts) > note_index else '',
                )
                _PORTS.admin_event()('admin', f'publicfeedback link {result.get("from_issue_id")} -> {result.get("to_issue_id")} by {actor}')
                return {'success': True, 'output': f"已添加关联 #{result.get('link_id')}。"}

            if cmd == 'publicfeedback-unlink':
                if len(parts) < 2:
                    return {'success': False, 'output': _PORTS.command_error()(raw, len(raw), 'publicfeedback unlink <关联ID>')}
                result = _PORTS.public_feedback().unlink_public_issue(actor, parts[1])
                _PORTS.admin_event()('admin', f'publicfeedback unlink {parts[1]} by {actor}')
                return {'success': True, 'output': '关联已删除。'}

            if cmd == 'publicfeedback-fixversion':
                if len(parts) < 2:
                    return {'success': False, 'output': _PORTS.command_error()(raw, len(raw), 'publicfeedback fixversion <问题ID> [版本]')}
                result = _PORTS.public_feedback().set_public_issue_fix_version(
                    actor,
                    parts[1],
                    ' '.join(parts[2:]) if len(parts) > 2 else '',
                )
                _PORTS.admin_event()('admin', f'publicfeedback fixversion issue={parts[1]} by {actor}')
                return {'success': True, 'output': f"问题 #{result.get('issue_id')} 修复版本={result.get('fix_version') or '（未设置）'}"}

            if cmd == 'publicfeedback-reopen':
                if len(parts) < 3 or str(parts[2]).lower() not in ('accept', 'reject'):
                    return {'success': False, 'output': _PORTS.command_error()(raw, len(raw), 'publicfeedback reopen <请求ID> <accept|reject> [原因]')}
                result = _PORTS.public_feedback().review_public_reopen_request(
                    actor,
                    parts[1],
                    str(parts[2]).lower(),
                    reason=' '.join(parts[3:]) if len(parts) > 3 else '',
                )
                _PORTS.admin_event()('admin', f'publicfeedback reopen {parts[1]} {parts[2]} by {actor}')
                return {
                    'success': True,
                    'output': f"仍未修复请求 #{result.get('request_id')} 已{'接受并重新开启' if result.get('status') == 'accepted' else '拒绝'}。",
                }

            if cmd == 'publicfeedback-votes':
                if len(parts) < 4 or str(parts[1]).lower() not in ('invalid', 'restore'):
                    return {'success': False, 'output': _PORTS.command_error()(raw, len(raw), 'publicfeedback votes <invalid|restore> <问题ID> <账号>')}
                restore = str(parts[1]).lower() == 'restore'
                user = _PORTS.find_user_for_admin()(parts[3])
                if user is None:
                    return {'success': False, 'output': '找不到该账号。'}
                result = _PORTS.public_feedback().invalidate_public_vote(actor, parts[2], user['id'], restore=restore)
                _PORTS.admin_event()('admin', f'publicfeedback vote {parts[1]} issue={parts[2]} user={user["id"]} by {actor}')
                return {
                    'success': True,
                    'output': f"问题 #{parts[2]} 的账号 {user['username']}（#{user['id']}）投票已"
                    f"{'恢复' if restore else '作废'}。",
                }

            if cmd == 'publicfeedback-hide':
                if len(parts) < 3 or str(parts[1]).lower() not in ('issue', 'comment'):
                    return {'success': False, 'output': _PORTS.command_error()(raw, len(raw), 'publicfeedback hide <issue|comment> <ID> [unhide]')}
                object_kind = str(parts[1]).lower()
                hidden = not (len(parts) > 3 and str(parts[3]).lower() in ('unhide', 'restore', 'show'))
                if object_kind == 'issue':
                    result = _PORTS.public_feedback().hide_public_issue(actor, parts[2], hidden=hidden)
                else:
                    result = _PORTS.public_feedback().hide_public_comment(actor, parts[2], hidden=hidden)
                _PORTS.admin_event()('admin', f'publicfeedback hide {object_kind} #{parts[2]} hidden={hidden} by {actor}')
                return {'success': True, 'output': f"已{'隐藏' if hidden else '恢复'}{'问题' if object_kind == 'issue' else '评论'} #{parts[2]}。"}

            if cmd == 'publicfeedback-audit':
                if len(parts) < 2:
                    return {'success': False, 'output': _PORTS.command_error()(raw, len(raw), 'publicfeedback audit <问题ID>')}
                detail = _PORTS.public_feedback().get_public_issue(None, parts[1], include_hidden=True)
                lines = [f"问题 #{detail.get('id')} 审计", '']
                with closing(_PORTS.get_db_connection()()) as conn:
                    votes = conn.execute(
                        '''
                        SELECT id, user_id, active, created_at, invalidated_by, invalidated_at
                        FROM public_issue_votes WHERE issue_id = ?
                        ORDER BY id DESC LIMIT 100
                        ''',
                        (int(detail['id']),),
                    ).fetchall()
                    events = conn.execute(
                        '''
                        SELECT * FROM public_issue_vote_events
                        WHERE issue_id = ? ORDER BY id DESC LIMIT 200
                        ''',
                        (int(detail['id']),),
                    ).fetchall()
                    private_count = conn.execute(
                        'SELECT COUNT(*) AS count FROM public_issue_private_messages WHERE issue_id = ?',
                        (int(detail['id']),),
                    ).fetchone()[0]
                lines.append(f"投票记录：{len(votes)} 条")
                for row in votes[:30]:
                    lines.append(
                        f"  #{row['id']} user={row['user_id']} active={row['active']} "
                        f"created={row['created_at']} invalidated_by={row['invalidated_by'] or '-'}"
                    )
                lines.extend(['', f"投票事件：{len(events)} 条"])
                for row in events[:40]:
                    lines.append(
                        f"  #{row['id']} user={row['user_id']} {row['action']} "
                        f"{row['reason_code'] or ''} actor={row['actor_user_id'] or '-'} @ {row['created_at']}"
                    )
                lines.append(f"私密补充消息数：{private_count}")
                return {'success': True, 'output': '\n'.join(lines)}
        except _PORTS.public_feedback().PublicFeedbackError as exc:
            return {'success': False, 'output': exc.message}
        except sqlite3.OperationalError as exc:
            if 'locked' in str(exc).lower() or 'busy' in str(exc).lower():
                return {'success': False, 'output': '公开反馈数据库暂时繁忙，请稍后再试。'}
            raise
    replay_result = _PORTS.execute_admin_replay_command()(
        cmd, parts, raw, actor=actor, ports=_PORTS._ADMIN_REPLAY_PORTS(),
    )
    if replay_result is not None:
        return replay_result
    if cmd in ('contentdisable', 'contentenable', 'contentshow', 'contentedit'):
        if len(parts) < 3:
            usage = {
                'contentdisable': 'content disable <card|mod> <对象> [duration=1h] [mode=all] [reason=原因] [force]',
                'contentenable': 'content enable <card|mod> <对象> [mode=all|all-scopes]',
                'contentshow': 'content disabled show <card|mod> <对象>',
                'contentedit': 'content disabled edit <card|mod> <对象> [duration=1h] [mode=all] [reason=原因]',
            }[cmd]
            return {'success': False, 'output': _PORTS.command_error()(raw, len(raw), usage)}
        if not _PORTS.DB_AVAILABLE():
            return {'success': False, 'output': f'数据库不可用：{_PORTS.DB_INIT_ERROR() or "-"}'}
        obj, error = _content_object(parts[1], parts[2])
        if error:
            return {'success': False, 'output': error}
        try:
            options = _parse_content_options(parts[3:])
        except ValueError as exc:
            return {'success': False, 'output': str(exc)}
        if cmd == 'contentshow':
            rows = [
                row for row in _PORTS.list_content_disables()(include_inactive=True)
                if row.get('content_type') == obj['kind'] and row.get('content_id') == obj['id']
            ]
            return {'success': True, 'output': '\n\n'.join(_format_content_disable(row) for row in rows) or f'{obj["label"]} 没有停用记录。'}
        if cmd == 'contentenable':
            scope = options['scope'] if 'scope' in options['provided'] else 'all-scopes'
            count = _PORTS.deactivate_content_disable()(obj['kind'], obj['id'], scope)
            _PORTS.invalidate_content_disable_cache()()
            _PORTS.admin_event()('admin', f'content enabled type={obj["kind"]} id={obj["id"]} scope={scope} count={count}')
            return {'success': count > 0, 'output': f'已恢复 {obj["label"]}，停用记录 {count} 条。' if count else '没有匹配的生效中停用记录。'}
        existing_rows = [
            row for row in _PORTS.list_content_disables()(include_inactive=False)
            if row.get('content_type') == obj['kind'] and row.get('content_id') == obj['id']
        ]
        if cmd == 'contentdisable' and obj['requires_force'] and not options['force']:
            return {'success': False, 'output': (
                f'{obj["label"]} 是开局流程或基础牌池依赖。\n'
                '确认仍要停用时，在命令末尾加 force。'
            )}
        if cmd == 'contentdisable' and not options['force']:
            check_modes = ('1v1', '2v2', 'random_deck') if options['scope'] == 'all' else (options['scope'],)
            pool_errors = []
            for check_mode in check_modes:
                if check_mode not in ('1v1', '2v2', 'random_deck'):
                    continue
                candidate = set(_PORTS.build_mod_loadout()([], runtime_mode=check_mode)['allowed_card_ids'])
                if obj['kind'] == 'card':
                    candidate.discard(obj['id'])
                else:
                    candidate.difference_update(_PORTS.runtime_disabled_mod_card_ids()({obj['id']}))
                    if obj['id'] == _PORTS.VANILLA_MOD_FILENAME():
                        candidate.difference_update(_PORTS.BUILTIN_SETUP_CARD_IDS())
                issue = _PORTS.runtime_card_pool_issue()(candidate, check_mode)
                if issue:
                    pool_errors.append(f'{check_mode}: {issue}')
            if pool_errors:
                return {'success': False, 'output': '\n'.join(pool_errors) + '\n确认仍要停用时，在命令末尾加 force。'}
        if cmd == 'contentedit':
            source_scope = options['source_scope'] or (options['scope'] if 'scope' in options['provided'] else 'all')
            existing = next((row for row in existing_rows if row.get('scope_mode') == source_scope), None)
            if existing is None and len(existing_rows) == 1 and not options['source_scope']:
                existing = existing_rows[0]
                source_scope = existing.get('scope_mode') or 'all'
            if existing is None:
                return {'success': False, 'output': '找不到要修改的生效中停用记录，请先使用 content disabled show 查看范围。'}
            reason = options['reason'] if 'reason' in options['provided'] else existing.get('reason', '')
            duration = options['duration']
            if 'duration' not in options['provided'] and existing.get('expires_at'):
                try:
                    expires = datetime.fromisoformat(str(existing['expires_at']).replace('Z', '+00:00'))
                    duration = max(1, int(expires.timestamp() - time.time()))
                except Exception:
                    duration = None
            target_scope = options['scope'] if 'scope' in options['provided'] else source_scope
            if target_scope != source_scope:
                _PORTS.deactivate_content_disable()(obj['kind'], obj['id'], source_scope)
        else:
            reason = options['reason'] or '临时安全停用'
            duration = options['duration']
            target_scope = options['scope']
        actor = str(actor or 'adminconsole')
        row = _PORTS.upsert_content_disable()(
            obj['kind'], obj['id'], target_scope,
            reason=reason, disabled_by=actor, duration_seconds=duration,
        )
        _PORTS.invalidate_content_disable_cache()()
        action_label = '修改停用' if cmd == 'contentedit' else '停用'
        _PORTS.admin_event()('admin', f'content {action_label} type={obj["kind"]} id={obj["id"]} scope={target_scope} reason={reason}')
        return {'success': True, 'output': f'已{action_label}（仅影响之后创建的对局）：\n{obj["label"]}\n{_format_content_disable(row)}'}
    if cmd == 'contentlist':
        if not _PORTS.DB_AVAILABLE():
            return {'success': False, 'output': f'数据库不可用：{_PORTS.DB_INIT_ERROR() or "-"}'}
        kind = str(parts[1] if len(parts) > 1 else 'all').lower()
        state = str(parts[2] if len(parts) > 2 else 'active').lower()
        if kind not in ('all', 'card', 'mod') or state not in ('active', 'all'):
            return {'success': False, 'output': _PORTS.command_error()(raw, len(raw), 'content disabled list [card|mod|all] [active|all]')}
        rows = _PORTS.list_content_disables()('' if kind == 'all' else kind, include_inactive=state == 'all')
        return {'success': True, 'output': '\n\n'.join(_format_content_disable(row) for row in rows) or '当前没有匹配的停用项。'}
    if cmd in ('gitpull', 'pullmain', 'updatecode'):
        if len(parts) < 2 or parts[1].lower() not in ('confirm', '确认'):
            code, branch = run_git_command(['rev-parse', '--abbrev-ref', 'HEAD'], timeout=30)
            code2, commit = run_git_command(['rev-parse', '--short', 'HEAD'], timeout=30)
            return {
                'success': False,
                'output': (
                    '该操作会从远程仓库拉取并 fast-forward 当前代码目录，但不会自动重启服务。\n'
                    f"当前分支：{branch.strip() if code == 0 else '?'}\n"
                    f"当前提交：{commit.strip() if code2 == 0 else '?'}\n"
                    '确认执行请输入：/server pull confirm'
                ),
            }
        result = run_admin_git_pull_main()
        _PORTS.admin_event()('admin' if result.get('success') else 'error', f"gitpull: {result.get('output', '')[:240]}")
        return result
    if cmd == 'drain':
        action = (parts[1].lower() if len(parts) > 1 else 'status')
        if action in ('on', 'true', '1', 'start', 'enable'):
            _PORTS.set_instance_draining()(True)
            _PORTS.admin_event()('deploy', f'drain enabled from console instance={_PORTS.GTN_INSTANCE_ID()}')
        elif action in ('off', 'false', '0', 'stop', 'disable'):
            _PORTS.set_instance_draining()(False)
            _PORTS.admin_event()('deploy', f'drain disabled from console instance={_PORTS.GTN_INSTANCE_ID()}')
        elif action not in ('status', 'show'):
            return {'success': False, 'output': _PORTS.command_error()(raw, len(parts[0]) + 1, 'on|off|status')}
        with _PORTS._lock():
            room_count = len(_PORTS.rooms())
            player_count = len(_PORTS.build_admin_players()())
        return {'success': True, 'output': (
            f"Drain: {'ON' if _PORTS.is_instance_draining()() else 'OFF'}\n"
            f"Instance: {_PORTS.GTN_INSTANCE_ID()} | Version: {_PORTS.GTN_VERSION()} | Port: {_PORTS.GTN_PORT()}\n"
            f"Rooms: {room_count} | Players: {player_count}\n"
            f"Drain file: {_PORTS.GTN_DRAIN_FILE() or '-'}"
        )}
    if cmd == 'status':
        payload = _PORTS.get_admin_status_payload()()
        summary = payload['summary']
        metrics = payload['metrics']
        profile = metrics.get('server_profile', {})
        socket_metrics = metrics.get('socket', {})
        r2_metrics = metrics.get('r2', {})
        return {'success': True, 'output': (
            f"Instance: {profile.get('instance_id') or profile.get('id') or _PORTS.GTN_INSTANCE_ID()} | "
            f"Port: {profile.get('port', _PORTS.GTN_PORT())} | Drain: {'ON' if _PORTS.is_instance_draining()() else 'OFF'} | "
            f"Branch: {profile.get('git_branch', os.environ.get('GTN_GIT_BRANCH', 'main'))} | "
            f"Service: {profile.get('service_name') or '-'}\n"
            f"在线：{summary['online_players']} | 大厅：{summary['lobby_players']} | "
            f"对局：{summary['rooms']} | 观战：{summary['spectators']} | "
            f"故事：{summary.get('story_players', 0)}\n"
            f"运行时间：{metrics['uptime_seconds']} 秒 | "
            f"CPU：进程 {metrics['process']['cpu_percent']}% / 系统 {metrics['system']['cpu_percent']}% | "
            f"进程内存：{metrics['process']['memory_rss']} 字节\n"
            f"Socket RTT均值：{socket_metrics.get('latency', {}).get('avg_ms')} ms | "
            f"操作p95：{socket_metrics.get('actions', {}).get('p95_ms')} ms | "
            f"广播p95：{socket_metrics.get('broadcasts', {}).get('p95_ms')} ms\n"
            f"R2社区模组：{r2_metrics.get('mod_count')} | "
            f"Index均值：{r2_metrics.get('index_avg_ms')} ms | "
            f"上传失败：{r2_metrics.get('upload_failures')}"
        )}
    if cmd == 'players':
        with _PORTS._lock():
            rows = _PORTS.build_admin_players()()
        if not rows:
            return {'success': True, 'output': '当前没有在线玩家。'}
        return {'success': True, 'output': '\n'.join(
            f"{'[内测]' if p.get('beta_mode') else '[正式]'} {p['nickname']} ID:{p.get('player_id') or '-'} [{p['sid']}] 状态={zh_status(p['status'])} 房间={p.get('room_id')}" for p in rows
        )}
    if cmd == 'accountlist':
        if not _PORTS.DB_AVAILABLE():
            return {'success': False, 'output': f'数据库不可用：{_PORTS.DB_INIT_ERROR() or "-"}'}
        query = str(parts[1] if len(parts) > 1 else '').strip()
        try:
            limit = max(1, min(int(parts[2]), 50)) if len(parts) > 2 else 30
        except (TypeError, ValueError):
            return {'success': False, 'output': '数量必须是1-50的整数。'}
        data = _PORTS.list_admin_users()(query=query, sort='last_login_at', order='desc', limit=limit, offset=0)
        rows = data.get('users') or []
        if not rows:
            return {'success': True, 'output': '没有匹配的注册账号。'}
        deleted_count = sum(1 for user in rows if user.get('deleted'))
        header = f"注册账号：{len(rows)}/{data.get('total', len(rows))}"
        if deleted_count:
            header += f"（其中 {deleted_count} 个已注销，可用 account restore 恢复）"
        lines = [header, '用户名  ID  对局  胜/败/平  荆露  上次登录']
        for user in rows:
            thorn_dew = int(user.get('thorn_dew_total') or 0)
            username = f"{user.get('username') or '-'}[已注销]" if user.get('deleted') else (user.get('username') or '-')
            lines.append(
                f"{username}  {user.get('player_id') or '-'}  "
                f"{int(user.get('games_played') or 0)}  "
                f"{int(user.get('wins') or 0)}/{int(user.get('losses') or 0)}/{int(user.get('draws') or 0)}  "
                f"{thorn_dew}  {admin_display_time(user.get('last_login_at'))}"
            )
        return {'success': True, 'output': '\n'.join(lines)}
    if cmd == 'playerget':
        if len(parts) < 2:
            return {'success': False, 'output': _PORTS.command_error()(raw, len(raw), 'player get <sid|昵称|ID|注册顺序|用户名>')}
        return {'success': True, 'output': admin_player_get_output(parts[1])}
    if cmd == 'rooms':
        with _PORTS._lock():
            rows = _PORTS.build_admin_rooms()()
        if not rows:
            return {'success': True, 'output': '当前没有进行中的对局。'}
        return {'success': True, 'output': '\n'.join(
            f"#{r['room_id']} {r['mode']} 阶段={zh_phase(r['phase'])} 回合={r['round']} 观战={r['spectators']} 玩家={' vs '.join(r['players'])}"
            for r in rows
        )}
    if cmd == 'roomget':
        if len(parts) < 2:
            return {'success': False, 'output': _PORTS.command_error()(raw, len(raw), 'game info <房间ID>')}
        return {'success': True, 'output': admin_room_get_output(parse_int_token(parts[1], 'room_id'))}
    if cmd == 'roomlog':
        if len(parts) < 2:
            return {'success': False, 'output': _PORTS.command_error()(raw, len(raw), 'game log <房间ID> [数量]')}
        count = parse_int_token(parts[2], 'count') if len(parts) > 2 else 40
        return {'success': True, 'output': admin_room_log_output(parse_int_token(parts[1], 'room_id'), count)}
    if cmd == 'roomchat':
        if len(parts) < 2:
            return {'success': False, 'output': _PORTS.command_error()(raw, len(raw), 'game chat <房间ID> [数量]')}
        count = parse_int_token(parts[2], 'count') if len(parts) > 2 else 60
        return {'success': True, 'output': admin_room_chat_output(parse_int_token(parts[1], 'room_id'), count)}
    if cmd == 'roomstate':
        if len(parts) < 2:
            return {'success': False, 'output': _PORTS.command_error()(raw, len(raw), 'game state <房间ID>')}
        return {'success': True, 'output': admin_room_state_output(parse_int_token(parts[1], 'room_id'))}
    if cmd == 'gameplayerinfo':
        if len(parts) < 3:
            return {'success': False, 'output': _PORTS.command_error()(raw, len(raw), 'game player <房间> <玩家> info')}
        output = admin_game_player_info_output(parse_int_token(parts[1], 'room_id'), parse_int_token(parts[2], 'player_index'))
        return {'success': not output.startswith(('不存在房间', '玩家序号')), 'output': output}
    if cmd == 'gamecardlist':
        if len(parts) < 3:
            return {'success': False, 'output': _PORTS.command_error()(raw, len(raw), 'game player <房间> <玩家> card list [区域]')}
        output = admin_game_card_list_output(parts[1], parts[2], parts[3] if len(parts) > 3 else 'all')
        return {'success': not output.startswith(('不存在房间', '玩家序号', '区域必须')), 'output': output}
    if cmd == 'gamepending':
        room_token = parts[2] if len(parts) >= 3 and parts[1].lower() == 'get' else (parts[1] if len(parts) >= 2 else '')
        if not room_token:
            return {'success': False, 'output': _PORTS.command_error()(raw, len(raw), 'game pending get <房间ID>')}
        output = admin_game_pending_output(parse_int_token(room_token, 'room_id'))
        return {'success': not output.startswith('不存在房间'), 'output': output}
    if cmd == 'gamestatus':
        if len(parts) < 4:
            return {'success': False, 'output': _PORTS.command_error()(raw, len(raw), 'game player <房间> <玩家> status <list|get|set|add|remove|clear> [...]')}
        value = parse_int_token(parts[5], 'value') if len(parts) > 5 else None
        ok, output = admin_game_status(parts[1], parts[2], parts[3], parts[4] if len(parts) > 4 else None, value)
        if ok and parts[3].lower() not in ('list', 'get'):
            _PORTS.admin_event()('admin', f'game status room={parts[1]} player={parts[2]} action={parts[3]} status={parts[4] if len(parts) > 4 else "-"} value={value}')
        return {'success': ok, 'output': output}
    if cmd in ('roomplayers', 'rplayers', 'rp'):
        if len(parts) < 2:
            return {'success': False, 'output': _PORTS.command_error()(raw, len(raw), '<房间ID>')}
        room_id = parse_int_token(parts[1], 'room_id')
        with _PORTS._lock():
            if room_id not in _PORTS.rooms():
                return {'success': False, 'output': f'不存在房间：{room_id}'}
            room = _PORTS.rooms()[room_id]
            e = room.engine
            rows = []
            for pidx, sid in enumerate(room.player_sids):
                if sid in _PORTS.players():
                    nickname = _PORTS.players()[sid].get('nickname', '?')
                    account_player_id = _PORTS.players()[sid].get('account_player_id') or '-'
                    online = '在线'
                elif sid in room.disconnected_players:
                    nickname = room.disconnected_players[sid].get('nickname', '?')
                    account_player_id = room.disconnected_players[sid].get('account_player_id') or '-'
                    online = '断线'
                else:
                    nickname = '?'
                    account_player_id = '-'
                    online = '未知'
                ps = e.players[pidx] if pidx < len(e.players) else None
                team = ''
                if room.mode == '2v2' and hasattr(e, 'team_of'):
                    team = f" 队伍={e.team_of(pidx)}"
                if ps is not None:
                    rows.append(
                        f"{pidx}: {nickname} ID:{account_player_id} [{sid}] {online}{team} "
                        f"H={ps.health}/{ps.max_health} E={ps.elixir}/{ps.max_elixir} M={ps.magic}/{ps.max_magic} 手牌={len(ps.hand)}"
                    )
                else:
                    rows.append(f"{pidx}: {nickname} ID:{account_player_id} [{sid}] {online}{team}")
        return {'success': True, 'output': '\n'.join(rows) or '房间内没有玩家。'}
    if cmd == 'logs':
        count = parse_int_token(parts[1], 'count') if len(parts) > 1 else 20
        rows = list(_PORTS.ADMIN_EVENTS())[:max(1, min(count, 120))]
        return {'success': True, 'output': '\n'.join(f"{admin_display_time(e.get('time'))} [{e['kind']}] {e['message']}" for e in rows) or '暂无日志。'}
    if cmd == 'suspicious':
        count = parse_int_token(parts[1], 'count') if len(parts) > 1 else 30
        rows = _PORTS.recent_suspicious_events()(max(1, min(count, 200)))
        return {'success': True, 'output': '\n'.join(
            f"{admin_display_time(e.get('ts'))} [{e.get('severity')}] {e.get('kind')} sid={e.get('sid') or '-'} user={e.get('user_id') or '-'} ip={e.get('ip') or '-'} {e.get('message')}"
            for e in rows
        ) or '暂无可疑安全事件。'}
    if cmd == 'lobbychat':
        count = parse_int_token(parts[1], 'count') if len(parts) > 1 else 200
        with _PORTS._lock():
            rows = _PORTS._lobby_chat_recent_locked()(max(1, min(count, 200)))
        lines = []
        for entry in rows:
            if entry.get('type') == 'time':
                lines.append(f"--- {entry.get('display_time') or admin_display_time(entry.get('time'))} ---")
                continue
            channel = entry.get('chat_channel') or 'public'
            repeat = int(entry.get('repeat_count') or 1)
            repeat_text = f" x{repeat}" if repeat > 1 else ''
            system_prefix = '[系统]' if entry.get('system') else ''
            lines.append(
                f"{admin_display_time(entry.get('time'))} {system_prefix}{entry.get('nickname', '?')} "
                f"[{channel}]{repeat_text}: {entry.get('text', '')}"
            )
        return {'success': True, 'output': '\n'.join(lines) or '暂无大厅聊天。'}
    if cmd == 'history':
        count = parse_int_token(parts[1], 'count') if len(parts) > 1 else 20
        rows = list(_PORTS.MATCH_HISTORY())[:max(1, min(count, 80))]
        return {'success': True, 'output': '\n'.join(
            f"{admin_display_time(h.get('time'))} #{h['room_id']} {h['mode']} 回合={h['round']} 胜者={h['winner']} 玩家={' vs '.join(h['players'])}"
            for h in rows
        ) or '暂无历史对局。'}
    if cmd == 'rating-season':
        season = _PORTS.current_gr_season()()
        return {'success': True, 'output': '\n'.join([
            f"当前赛季：{season.get('name')}",
            f"开始：{admin_display_time(season.get('starts_at'))}",
            f"结束：{admin_display_time(season.get('ends_at'))}",
            '赛季软重置会在玩家数据读取或计分时自动执行。',
        ])}
    if cmd == 'rating-list':
        scope = parts[1] if len(parts) > 1 else 'season'
        count_token = parts[2] if len(parts) > 2 else (parts[1] if len(parts) > 1 and str(parts[1]).isdigit() else '20')
        if str(scope).isdigit():
            scope = 'season'
        count = parse_int_token(count_token, 'count') if str(count_token).strip() else 20
        return {'success': True, 'output': admin_rating_list_output(scope, count)}
    if cmd in ('reputation-info', 'reputation-ledger'):
        if len(parts) < 2:
            usage = (
                'account reputation info <账号>'
                if cmd == 'reputation-info'
                else 'account reputation ledger <账号> [数量]'
            )
            return {'success': False, 'output': _PORTS.command_error()(raw, len(raw), usage)}
        if not _PORTS.DB_AVAILABLE():
            return {'success': False, 'output': f'数据库不可用：{_PORTS.DB_INIT_ERROR() or "-"}'}
        user = _PORTS.find_user_for_admin()(parts[1])
        if not user:
            return {'success': False, 'output': '账号不存在'}
        if cmd == 'reputation-info':
            context = _PORTS.account_integrity().get_reputation_context(user['id'])
            return {'success': True, 'output': format_reputation_user(user, context)}
        limit = 20
        if len(parts) > 2:
            try:
                limit = max(1, min(100, int(parts[2])))
            except (TypeError, ValueError):
                return {'success': False, 'output': '数量必须是 1-100 的整数'}
        rows = _PORTS.account_integrity().get_reputation_ledger(user['id'], limit=limit)
        return {'success': True, 'output': format_reputation_ledger(user, rows)}
    if cmd in ('reputation-add', 'reputation-set'):
        usage = (
            'account reputation add <账号> <±数值> [原因]'
            if cmd == 'reputation-add'
            else 'account reputation set <账号> <0-100> [原因]'
        )
        if len(parts) < 3:
            return {'success': False, 'output': _PORTS.command_error()(raw, len(raw), usage)}
        if not _PORTS.DB_AVAILABLE():
            return {'success': False, 'output': f'数据库不可用：{_PORTS.DB_INIT_ERROR() or "-"}'}
        user = _PORTS.find_user_for_admin()(parts[1])
        if not user:
            return {'success': False, 'output': '账号不存在'}
        try:
            parsed = int(parts[2])
        except (TypeError, ValueError):
            return {'success': False, 'output': '数值必须是整数'}
        current = int((_PORTS.account_integrity().get_reputation_profile(user['id']) or {}).get('value') or 0)
        if cmd == 'reputation-add':
            delta = parsed
            action_label = '增加' if delta >= 0 else '扣除'
            if not -100 <= delta <= 100 or delta == 0:
                return {'success': False, 'output': '信誉增减必须是 -100~100 的非零整数'}
        else:
            action_label = '设置'
            if not 0 <= parsed <= 100:
                return {'success': False, 'output': '信誉值必须在 0-100 之间'}
            delta = parsed - current
            if delta == 0:
                context = _PORTS.account_integrity().get_reputation_context(user['id'])
                return {
                    'success': True,
                    'output': f'信誉已是 {current}，无需修改。\n{format_reputation_user(user, context)}',
                }
        reason = ' '.join(parts[3:]).strip() or 'admin command'
        business_id = f'reputation:console:{user["id"]}:{secrets.token_hex(8)}'
        try:
            result = _PORTS.account_integrity().change_reputation(
                user['id'],
                delta,
                reason,
                business_id,
                metadata={'admin_username': str(actor or 'console')[:120]},
            )
        except Exception as exc:
            return {'success': False, 'output': f'信誉修改失败：{exc}'}
        context = _PORTS.account_integrity().get_reputation_context(user['id'])
        group_count = len(context.get('members') or [])
        group_note = (
            f'已同步关联组，共影响 {group_count} 个成员。'
            if group_count
            else '该账号未关联其他账号。'
        )
        _PORTS.admin_event()(
            'admin',
            f"reputation {action_label} user={user['username']}#{user['id']} "
            f"delta={result.get('delta')} value={result.get('value_after')} reason={reason}",
        )
        return {
            'success': True,
            'output': (
                f"已{action_label}信誉：{result.get('value_before')}→{result.get('value_after')}"
                f"（实际增量 {result.get('delta'):+d}）\n{group_note}\n"
                f'{format_reputation_user(user, context)}'
            ),
        }
    if cmd == 'reputation-recover':
        if len(parts) < 3:
            return {
                'success': False,
                'output': _PORTS.command_error()(raw, len(raw), 'account reputation recover <账号|all> <preview|confirm>'),
            }
        if not _PORTS.DB_AVAILABLE():
            return {'success': False, 'output': f'数据库不可用：{_PORTS.DB_INIT_ERROR() or "-"}'}
        target = parts[1]
        is_all = str(target).lower() in ('all', '*', '全部', '全服')
        mode = str(parts[2]).lower()
        if mode not in ('preview', 'confirm', '确认'):
            return {
                'success': False,
                'output': _PORTS.command_error()(raw, len(raw), 'account reputation recover <账号|all> <preview|confirm>'),
            }
        user = None if is_all else _PORTS.find_user_for_admin()(target)
        if not is_all and not user:
            return {'success': False, 'output': '账号不存在'}
        try:
            if mode == 'preview':
                entities = _PORTS.account_integrity().preview_recover_reputation(
                    user_id=user['id'] if user is not None else None,
                )
                return {
                    'success': True,
                    'output': format_reputation_recover_preview(
                        entities,
                        detailed=user is not None,
                    ),
                }
            results = _PORTS.account_integrity().recover_reputation_daily(
                user_id=user['id'] if user is not None else None,
            )
        except Exception as exc:
            return {'success': False, 'output': f'信誉恢复失败：{exc}'}
        _PORTS.admin_event()(
            'admin',
            f"reputation recover target={'all' if is_all else user['username'] + '#' + str(user['id'])} "
            f"entries={len(results)}",
        )
        if is_all:
            return {
                'success': True,
                'output': f'全服每日信誉恢复已执行，新增流水 {len(results)} 条。',
            }
        context = _PORTS.account_integrity().get_reputation_context(user['id'])
        return {
            'success': True,
            'output': (
                f'每日信誉恢复已执行，新增流水 {len(results)} 条。\n'
                f'{format_reputation_user(user, context)}'
            ),
        }
    if cmd == 'rating-info':
        if len(parts) < 2:
            return {'success': False, 'output': _PORTS.command_error()(raw, len(raw), 'account rating info <账号>')}
        if not _PORTS.DB_AVAILABLE():
            return {'success': False, 'output': f'数据库不可用：{_PORTS.DB_INIT_ERROR() or "-"}'}
        user = _PORTS.find_user_for_admin()(parts[1])
        return {'success': bool(user), 'output': format_rating_user(user)}
    if cmd in ('rating-set', 'rating-add'):
        if len(parts) < 4:
            usage = 'account rating set <账号> <season|total|both> <数值> [原因]' if cmd == 'rating-set' else 'account rating add <账号> <season|total|both> <+/-数值> [原因]'
            return {'success': False, 'output': _PORTS.command_error()(raw, len(raw), usage)}
        if not _PORTS.DB_AVAILABLE():
            return {'success': False, 'output': f'数据库不可用：{_PORTS.DB_INIT_ERROR() or "-"}'}
        reason = ' '.join(parts[4:]).strip() or 'admin command'
        if cmd == 'rating-set':
            user, error = _PORTS.admin_set_user_gr()(parts[1], parts[2], parts[3], reason=reason)
            action_label = '设置'
        else:
            user, error = _PORTS.admin_adjust_user_gr()(parts[1], parts[2], parts[3], reason=reason)
            action_label = '调整'
        if error:
            return {'success': False, 'output': error}
        _PORTS.admin_event()('admin', f"GR {action_label} {user.get('username')}#{user.get('id')} scope={parts[2]} value={parts[3]} reason={reason}")
        return {'success': True, 'output': f'已{action_label}花阶分。\n{format_rating_user(user)}'}
    if cmd == 'rating-snapshot':
        if len(parts) < 2:
            return {'success': False, 'output': _PORTS.command_error()(raw, len(raw), 'account rating snapshot <账号>')}
        if not _PORTS.DB_AVAILABLE():
            return {'success': False, 'output': f'数据库不可用：{_PORTS.DB_INIT_ERROR() or "-"}'}
        user, error = _PORTS.admin_snapshot_user_gr()(parts[1])
        if error:
            return {'success': False, 'output': error}
        _PORTS.admin_event()('admin', f"GR snapshot written for {user.get('username')}#{user.get('id')}")
        return {'success': True, 'output': f'已写入今天的花阶分曲线快照。\n{format_rating_user(user)}'}
    if cmd in ('rankmod', 'rankset', 'rank-streak', 'rank-info', 'rank-list', 'rank-find', 'rank-reset', 'rank-history', 'rank-next'):
        return _PORTS._rank_console_command()(cmd, parts, raw)
    if cmd == 'rank-settle':
        # 手动触发段位月度结算（默认结算上个月；幂等）。
        if not _PORTS.DB_AVAILABLE():
            return {'success': False, 'output': f'数据库不可用：{_PORTS.DB_INIT_ERROR() or "-"}'}
        month_key = parts[1].strip() if len(parts) >= 2 else _PORTS.rank_system().beijing_month_key(
            datetime.now(timezone.utc) - timedelta(days=1),
        )
        result = _PORTS.db_module().settle_ranks_monthly(month_key)
        _PORTS.admin_event()('admin', f"rank-settle {month_key} users={result['users']} dew={result['dew_total']}")
        return {'success': True, 'output': f"段位月度结算完成：{month_key}\n玩家 {result['users']} 名，共发放荆露 {result['dew_total']}"}
    if cmd == 'rating-rebuild':
        if not _PORTS.DB_AVAILABLE():
            return {'success': False, 'output': f'数据库不可用：{_PORTS.DB_INIT_ERROR() or "-"}'}
        action = parts[1].lower() if len(parts) > 1 else 'preview'
        if action in ('preview', 'dryrun', 'dry-run', '试算'):
            try:
                result = _PORTS.rebuild_gr_from_matches()(dry_run=True)
                return {'success': True, 'output': admin_rating_rebuild_output(result, dry_run=True)}
            except Exception as exc:
                _PORTS.admin_event()('error', f'GR rebuild preview failed: {exc}')
                return {'success': False, 'output': f'花阶分重建预览失败：{exc}'}
        if action not in ('confirm', '确认'):
            return {'success': False, 'output': _PORTS.command_error()(raw, len(raw), 'data rating rebuild <preview|confirm>')}
        try:
            result = _PORTS.rebuild_gr_from_matches()(dry_run=False)
            _PORTS.admin_event()('admin', f"GR rebuilt from matches counted={result.get('counted_matches')} skipped={result.get('skipped_matches')}")
            return {'success': True, 'output': admin_rating_rebuild_output(result, dry_run=False)}
        except Exception as exc:
            _PORTS.admin_event()('error', f'GR rebuild failed: {exc}')
            return {'success': False, 'output': f'花阶分重建失败：{exc}'}
    if cmd in ('draftstats', 'draftstat', 'pickrate'):
        mode = parts[1] if len(parts) > 1 else ''
        if mode and mode not in ('1v1', '2v2'):
            return {'success': False, 'output': _PORTS.command_error()(raw, len(raw), '[1v1|2v2]')}
        if not _PORTS.DB_AVAILABLE():
            return {'success': False, 'output': f'数据库不可用：{_PORTS.DB_INIT_ERROR() or "-"}'}
        data = _PORTS.list_card_draft_stats()(mode=mode, sort='pick_rate', order='desc', limit=30)
        rows = data.get('items', [])
        if not rows:
            return {'success': True, 'output': '暂无选牌统计。'}
        lines = ['模式  卡牌ID  名称  抽取/刷出  抽取率']
        for item in rows:
            card_def = _PORTS.CARD_DEFS().get(item.get('card_id'))
            name = card_def.name_cn if card_def else item.get('card_id')
            lines.append(
                f"{item['mode']}  {item['card_id']}  {name}  "
                f"{item['picked_count']}/{item['shown_count']}  {item['pick_rate']:.1f}%"
            )
        return {'success': True, 'output': '\n'.join(lines)}
    if cmd == 'openingstats':
        mode = parts[1] if len(parts) > 1 else ''
        if mode and mode not in ('1v1', '2v2'):
            return {'success': False, 'output': _PORTS.command_error()(raw, len(raw), 'data openingstats [1v1|2v2]')}
        if not _PORTS.DB_AVAILABLE():
            return {'success': False, 'output': f'数据库不可用：{_PORTS.DB_INIT_ERROR() or "-"}'}
        data = _PORTS.list_opening_event_stats()(mode=mode, sort='pick_rate', order='desc', limit=30)
        rows = data.get('items', [])
        if not rows:
            return {'success': True, 'output': '暂无配装倾向统计。'}
        lines = ['模式  配装  选取/展示  选取率  胜率']
        for item in rows:
            event_id = item.get('event_id')
            event = (_PORTS.GameEngine().OPENING_EVENTS.get(int(event_id)) or _PORTS.GameEngine().LEGACY_OPENING_EVENTS.get(int(event_id))) if str(event_id).isdigit() else None
            event_name = (
                (event or {}).get('name_cn')
                or (event or {}).get('name')
                or str(event_id)
            )
            wins = int(item.get('winner_pick_count') or item.get('win_count') or 0)
            picked = int(item.get('picked_count') or 0)
            win_rate = (wins * 100.0 / picked) if picked else 0.0
            lines.append(
                f"{item.get('mode') or '-'}  {event_name}  "
                f"{picked}/{int(item.get('shown_count') or 0)}  "
                f"{float(item.get('pick_rate') or 0):.1f}%  {win_rate:.1f}%"
            )
        return {'success': True, 'output': '\n'.join(lines)}
    if cmd == 'draftwins':
        if len(parts) < 2 or parts[1].lower() not in ('confirm', '确认'):
            return {
                'success': False,
                'output': (
                    '该操作会按历史对局摘要重建卡牌与配装倾向胜率统计。\n'
                    '确认执行请输入：/data draftwins confirm'
                ),
            }
        if not _PORTS.DB_AVAILABLE():
            return {'success': False, 'output': f'数据库不可用：{_PORTS.DB_INIT_ERROR() or "-"}'}
        result = _PORTS.rebuild_card_draft_win_stats_from_matches()()
        _PORTS.admin_event()('admin', f'card/opening win stats rebuilt from console: {result}')
        return {'success': True, 'output': (
            '已补齐卡牌与配装倾向胜率统计。\n'
            f"对局：{result.get('matches', 0)}\n"
            f"卡牌：{result.get('cards', 0)}\n"
            f"配装：{result.get('opening_events', result.get('events', 0))}"
        )}

    if cmd == 'signinmod':
        if not _PORTS.DB_AVAILABLE():
            return {'success': False, 'output': f'数据库不可用：{_PORTS.DB_INIT_ERROR() or "-"}'}
        from db import get_signin_modifiers, set_signin_modifiers, THORN_DEW_SIGNIN_REWARDS
        mods = get_signin_modifiers()
        action = parts[1].lower() if len(parts) > 1 else 'show'
        if action == 'set':
            if len(parts) < 5:
                return {'success': False, 'output': (
                    '用法：data signinmod set <加算修正> <乘算修正> <最终加算修正>\n'
                    '例如：data signinmod set 10 1.5 5'
                )}
            mods, error = set_signin_modifiers(parts[2], parts[3], parts[4])
            if error:
                return {'success': False, 'output': error}
            _PORTS.admin_event()('admin', f'signin modifiers set: add={mods["additive"]} mult={mods["multiplicative"]} final={mods["final_additive"]}')
        elif action == 'reset':
            mods, error = set_signin_modifiers(0, 1.0, 0)
            if error:
                return {'success': False, 'output': error}
            _PORTS.admin_event()('admin', 'signin modifiers reset')
        elif action != 'show':
            return {'success': False, 'output': '用法：data signinmod [set <加算> <乘算> <最终加算> | reset]'}
        try:
            samples = ', '.join(
                f'{b}→{max(0, int((b + mods["additive"]) * mods["multiplicative"] + mods["final_additive"]))}'
                for b in (THORN_DEW_SIGNIN_REWARDS[0], THORN_DEW_SIGNIN_REWARDS[3], THORN_DEW_SIGNIN_REWARDS[6])
            )
        except Exception:
            samples = '-'
        return {'success': True, 'output': (
            '每日签到修正（公式：最终收益 = (基础 + 加算) × 乘算 + 最终加算）\n'
            f'  加算修正：{mods["additive"]}\n'
            f'  乘算修正：{mods["multiplicative"]}\n'
            f'  最终加算修正：{mods["final_additive"]}\n'
            f'  最近更新：{mods["updated_at"] or "-"}\n'
            f'  效果示例：{samples}\n'
            '调整：data signinmod set <加算> <乘算> <最终加算> | 重置：data signinmod reset'
        )}

    if cmd == 'dewmod':
        if not _PORTS.DB_AVAILABLE():
            return {'success': False, 'output': f'数据库不可用：{_PORTS.DB_INIT_ERROR() or "-"}'}
        from db import get_dew_gain_modifiers, set_dew_gain_modifiers
        mods = get_dew_gain_modifiers()
        action = parts[1].lower() if len(parts) > 1 else 'show'
        if action == 'set':
            if len(parts) < 3:
                return {'success': False, 'output': (
                    '用法：data dewmod set <倍率>\n'
                    '例如：data dewmod set 1.5（0.0~100.0，1.0 为不调整）'
                )}
            mods, error = set_dew_gain_modifiers(parts[2])
            if error:
                return {'success': False, 'output': error}
            _PORTS.admin_event()('admin', f'dew gain multiplier set: {mods["multiplicative"]}')
        elif action == 'reset':
            mods, error = set_dew_gain_modifiers(1.0)
            if error:
                return {'success': False, 'output': error}
            _PORTS.admin_event()('admin', 'dew gain multiplier reset')
        elif action != 'show':
            return {'success': False, 'output': '用法：data dewmod [set <倍率> | reset]'}
        mult = mods['multiplicative']
        return {'success': True, 'output': (
            '荆露获取全局倍率（入账 = round(获取量 × 倍率)，下限 0）\n'
            f'  当前倍率：{mult}\n'
            f'  最近更新：{mods["updated_at"] or "-"}\n'
            f'  生效范围：对局奖励 / 每日签到 / 成就 / 赛季活跃 / 故事通关 / 休闲花园与小游戏 / 段位结算\n'
            f'  不影响：管理员直发、消费扣减\n'
            f'  效果示例：100 → {max(0, int(round(100 * mult)))}，60 → {max(0, int(round(60 * mult)))}\n'
            '调整：data dewmod set <倍率> | 重置：data dewmod reset'
        )}
    if cmd == 'storagesummary':
        return {'success': True, 'output': admin_storage_summary_output()}
    if cmd == 'storage-community-list':
        prefix = str(parts[1] if len(parts) > 1 else 'community/').strip() or 'community/'
        try:
            limit = max(1, min(int(parts[2]), 1000)) if len(parts) > 2 else 100
        except (TypeError, ValueError):
            return {'success': False, 'output': '数量必须是1-1000的整数。'}
        try:
            # R2 是网络调用，慢时能挂 20 秒；别按住单进程事件循环。
            data = _PORTS.run_off_event_loop()(_PORTS.list_repository_objects(), prefix=prefix, max_keys=limit)
        except Exception as exc:
            _PORTS.admin_event()('error', f'community storage list failed from console: {exc}')
            return {'success': False, 'output': f'社区模组存储暂时不可用：{exc}'}
        rows = data.get('objects') or []
        lines = [
            f"社区模组对象：{len(rows)} 条{'（结果已截断）' if data.get('is_truncated') else ''}",
            '大小(bytes)  最后修改  Key',
        ]
        for item in rows:
            flags = []
            if item.get('is_trash'):
                flags.append('回收站')
            if item.get('is_index'):
                flags.append('索引')
            flag_text = f" [{'/'.join(flags)}]" if flags else ''
            lines.append(
                f"{int(item.get('size') or 0):>11}  "
                f"{admin_display_time(item.get('last_modified'))}  {item.get('key') or '-'}{flag_text}"
            )
        if not rows:
            lines.append('没有匹配对象。')
        return {'success': True, 'output': '\n'.join(lines)}
    if cmd == 'storage-community-delete':
        if len(parts) < 3 or parts[2].lower() not in ('confirm', '确认'):
            return {
                'success': False,
                'output': (
                    '该操作会永久删除 R2 中的对象，且不能恢复。\n'
                    '确认执行请输入：/data storage community-delete <对象Key> confirm'
                ),
            }
        key = str(parts[1] or '').strip()
        try:
            result = _PORTS.run_off_event_loop()(_PORTS.permanently_delete_repository_object(), key)
        except Exception as exc:
            _PORTS.admin_event()('error', f'community storage delete failed key={key}: {exc}')
            return {'success': False, 'output': f'删除失败：{exc}'}
        if not result.get('success'):
            return {'success': False, 'output': result.get('error') or '删除失败。'}
        _PORTS.admin_event()('admin', f'permanently deleted R2 object from console: {key}')
        return {'success': True, 'output': f'已永久删除：{key}'}
    if cmd in ('storage-cleanup-old', 'storage-cleanup-orphans', 'storage-vacuum'):
        if not _PORTS.DB_AVAILABLE():
            return {'success': False, 'output': f'数据库不可用：{_PORTS.DB_INIT_ERROR() or "-"}'}
        action = str(parts[1] if len(parts) > 1 else 'preview').lower()
        if cmd == 'storage-vacuum':
            if action not in ('confirm', '确认'):
                return {'success': False, 'output': 'VACUUM 会锁定数据库。确认执行请输入：/data storage vacuum confirm'}
        elif action not in ('preview', '预览', 'confirm', '确认'):
            usage = (
                'data storage cleanup-old <preview|confirm> [保留天数]'
                if cmd == 'storage-cleanup-old'
                else 'data storage cleanup-orphans <preview|confirm>'
            )
            return {'success': False, 'output': _PORTS.command_error()(raw, len(raw), usage)}
        if not _PORTS._replay_cleanup_lock().acquire(blocking=False):
            return {'success': False, 'output': '已有存储清理任务正在执行。'}
        try:
            if cmd == 'storage-cleanup-old':
                try:
                    retention_days = max(1, min(
                        int(parts[2]) if len(parts) > 2 else _PORTS.DEFAULT_RETENTION_DAYS(),
                        3650,
                    ))
                except (TypeError, ValueError):
                    return {'success': False, 'output': '保留天数必须是1-3650的整数。'}
                dry_run = action in ('preview', '预览')
                result = _PORTS.cleanup_old_replays()(retention_days=retention_days, dry_run=dry_run)
                label = '预览' if dry_run else '清理'
            elif cmd == 'storage-cleanup-orphans':
                dry_run = action in ('preview', '预览')
                result = _PORTS.cleanup_orphan_replay_blobs()(dry_run=dry_run)
                label = '预览' if dry_run else '清理'
            else:
                checkpoint = _PORTS.checkpoint_db()()
                result = {'checkpoint': checkpoint, 'vacuum': _PORTS.vacuum_db()()}
                label = '压缩'
            _PORTS.admin_event()('admin', f'storage {cmd} {label}: {result}')
            return {
                'success': True,
                'output': f'存储{label}完成：\n{json.dumps(result, ensure_ascii=False, indent=2, default=str)}',
            }
        finally:
            _PORTS._replay_cleanup_lock().release()
    if cmd == 'modlist':
        return {'success': True, 'output': admin_mod_list_output()}
    if cmd == 'modloadout':
        if len(parts) < 2:
            return {'success': False, 'output': _PORTS.command_error()(raw, len(raw), 'mod loadout <sid|昵称|房间ID>')}
        return {'success': True, 'output': admin_mod_loadout_output(parts[1])}
    if cmd == 'diagnose-server':
        payload = _PORTS.get_admin_status_payload_light()()
        lock_snapshot = _PORTS._lock().snapshot()
        summary = payload.get('summary', {})
        return {'success': True, 'output': '\n'.join([
            '服务器诊断：',
            f"db_ok={_PORTS.DB_AVAILABLE()} db_error={_PORTS.DB_INIT_ERROR() or '-'}",
            f"players={summary.get('online_players')} lobby={summary.get('lobby_players')} rooms={summary.get('rooms')} spectators={summary.get('spectators')} story={summary.get('story_players', 0)}",
            f"global_lock held={lock_snapshot.get('held')} held_seconds={lock_snapshot.get('held_seconds')} owner={lock_snapshot.get('owner')}",
            admin_diagnose_stuck_output(),
        ])}
    if cmd == 'diagnose-room':
        if len(parts) < 2:
            return {'success': False, 'output': _PORTS.command_error()(raw, len(raw), 'server diagnose room <房间ID>')}
        rid = parse_int_token(parts[1], 'room_id')
        return {'success': True, 'output': admin_room_get_output(rid) + '\n\n最近日志：\n' + admin_room_log_output(rid, 20)}
    if cmd == 'diagnose-player':
        if len(parts) < 2:
            return {'success': False, 'output': _PORTS.command_error()(raw, len(raw), 'diagnose player <sid|昵称|ID|用户名>')}
        return {'success': True, 'output': admin_player_get_output(parts[1])}
    if cmd == 'diagnose-stuck':
        return {'success': True, 'output': admin_diagnose_stuck_output()}
    if cmd in ('rebuildstats', 'recalcstats', '重算战绩'):
        if not _PORTS.DB_AVAILABLE():
            return {'success': False, 'output': f'数据库不可用：{_PORTS.DB_INIT_ERROR() or "-"}'}
        if len(parts) < 2 or parts[1].lower() not in ('confirm', '确认'):
            return {'success': False, 'output': (
                '这是覆盖式重算，会用 matches 摘要表重建账号战绩和总对局时长。\n'
                '它不依赖 3 个月回放，但如果未来删除了 matches 摘要，则不能再安全使用。\n'
                '确认执行请输入：/data rebuildstats confirm'
            )}
        try:
            result = _PORTS.rebuild_user_stats_from_matches()()
            play_result = _PORTS.rebuild_user_play_seconds_from_matches()()
            _PORTS.admin_event()('admin', f"user stats rebuilt from matches: stats={result} play={play_result}")
            return {'success': True, 'output': (
                '已按永久 matches 摘要重算账号统计和总对局时长。\n'
                f"账号数：{result.get('users', 0)}\n"
                f"历史对局：{result.get('matches', 0)}\n"
                f"计入有效对局：{result.get('counted_matches', 0)}\n"
                f"跳过：{result.get('skipped_matches', 0)}\n"
                f"回填对局时间的对局：{play_result.get('counted_matches', 0)}\n"
                f"累计对局秒数：{play_result.get('total_seconds', 0)}"
            )}
        except Exception as exc:
            _PORTS.admin_event()('error', f'rebuild user stats failed: {exc}')
            return {'success': False, 'output': f'重算失败：{exc}'}
    if cmd in ('dewbackfill', 'backfilldew', '补发荆露'):
        if not _PORTS.DB_AVAILABLE():
            return {'success': False, 'output': f'数据库不可用：{_PORTS.DB_INIT_ERROR() or "-"}'}
        sub = parts[1].lower() if len(parts) > 1 else 'preview'
        if sub in ('preview', 'dryrun', 'dry-run', '试算', '预览'):
            try:
                result = _PORTS.backfill_match_thorn_dew_from_matches()(dry_run=True)
                return {'success': True, 'output': admin_dew_backfill_output(result)}
            except Exception as exc:
                _PORTS.admin_event()('error', f'thorn dew backfill preview failed: {exc}')
                return {'success': False, 'output': f'荆露补发预览失败：{exc}'}
        if sub in ('confirm', '确认'):
            try:
                result = _PORTS.backfill_match_thorn_dew_from_matches()(dry_run=False)
                _PORTS.admin_event()(
                    'admin',
                    f"thorn dew backfill confirmed matches={result.get('matches_awarded', 0)} "
                    f"tx={result.get('transactions', 0)} total={result.get('total_dew', 0)}"
                )
                return {'success': True, 'output': admin_dew_backfill_output(result)}
            except Exception as exc:
                _PORTS.admin_event()('error', f'thorn dew backfill failed: {exc}')
                return {'success': False, 'output': f'荆露补发失败：{exc}'}
        return {'success': False, 'output': _PORTS.command_error()(raw, len(parts[0]) + 1, 'data dewbackfill <preview|confirm>')}
    if cmd in ('legacydew', '旧对局荆露补偿'):
        if not _PORTS.DB_AVAILABLE():
            return {'success': False, 'output': f'数据库不可用：{_PORTS.DB_INIT_ERROR() or "-"}'}
        sub = parts[1].lower() if len(parts) > 1 else 'preview'
        if sub not in ('preview', 'dryrun', 'dry-run', '试算', '预览', 'confirm', '确认'):
            return {
                'success': False,
                'output': _PORTS.command_error()(
                    raw,
                    len(parts[0]) + 1,
                    'data legacydew <preview|confirm> [cutoff=2026-09-01T13:56:28Z]',
                ),
            }
        cutoff_iso = None
        for token in parts[2:]:
            key, separator, value = str(token).partition('=')
            if separator and key.lower() == 'cutoff':
                cutoff_iso = value
        try:
            dry_run = sub in ('preview', 'dryrun', 'dry-run', '试算', '预览')
            result = _PORTS.compensate_legacy_match_thorn_dew()(
                dry_run=dry_run,
                cutoff_iso=cutoff_iso,
            )
        except Exception as exc:
            _PORTS.admin_event()('error', f'legacy match dew compensation failed: {exc}')
            return {'success': False, 'output': f'旧对局荆露补偿失败：{exc}'}
        prefix = '旧对局荆露补偿试算' if result.get('dry_run') else '旧对局荆露补偿已完成'
        lines = [
            prefix,
            f"截止：{result.get('cutoff_iso', '-')}",
            f"计入旧对局：{result.get('matches_counted', 0)}",
            f"补偿玩家：{result.get('players', 0)}",
            f"共补荆露：{result.get('total_dew', 0)}",
            f"已补偿跳过：{result.get('already_compensated', 0)}",
        ]
        skipped = result.get('skipped') or {}
        if skipped:
            lines.append(
                '无效/AI对局跳过：' + '、'.join(f"{key} {value}" for key, value in sorted(skipped.items()))
            )
        if result.get('errors'):
            lines.append(f"错误：{len(result['errors'])} 个")
        if result.get('dry_run'):
            lines.append('确认执行请输入：/data legacydew confirm')
        return {'success': True, 'output': '\n'.join(lines)}
    if cmd in ('cardsbackfill', 'backfillcards', '补发花牌流转'):
        if not _PORTS.DB_AVAILABLE():
            return {'success': False, 'output': f'数据库不可用：{_PORTS.DB_INIT_ERROR() or "-"}'}
        if len(parts) < 3:
            return {
                'success': False,
                'output': _PORTS.command_error()(raw, len(raw), 'data cardsbackfill <preview|confirm> <账号|all> [批次数]'),
            }
        sub = parts[1].lower()
        if sub not in ('preview', 'dryrun', 'dry-run', '试算', '预览', 'confirm', '确认'):
            return {
                'success': False,
                'output': _PORTS.command_error()(raw, len(parts[0]) + 1, 'data cardsbackfill <preview|confirm> <账号|all> [批次数]'),
            }
        target_token = str(parts[2] or '').strip()
        all_users = target_token.lower() in ('all', '全部', '全服')
        user = None if all_users else _PORTS.find_user_for_admin()(target_token)
        if not all_users and not user:
            return {'success': False, 'output': '账号不存在'}
        try:
            batch_limit = max(1, min(100, int(parts[3]))) if len(parts) > 3 else 20
        except (TypeError, ValueError):
            return {'success': False, 'output': '批次数必须是1-100的整数'}
        dry_run = sub in ('preview', 'dryrun', 'dry-run', '试算', '预览')
        try:
            result = _PORTS.backfill_cards_played_achievements_from_matches()(
                dry_run=dry_run,
                limit=batch_limit,
                user_id=None if all_users else user.get('id'),
            )
            if not dry_run:
                target_label = 'all' if all_users else f"{user.get('username')}#{user.get('id')}"
                _PORTS.admin_event()(
                    'admin',
                    f"cards played backfill user={target_label} "
                    f"matches={result.get('matches_compensated', 0)} cards={result.get('cards_total', 0)} "
                    f"fallback={result.get('fallback_players', 0)}",
                )
            return {'success': True, 'output': admin_cards_played_backfill_output(result, user=user)}
        except Exception as exc:
            _PORTS.admin_event()('error', f'cards played backfill failed user={"all" if all_users else user.get("id")}: {exc}')
            return {'success': False, 'output': f'花牌流转校正失败：{exc}'}
    if cmd in ('chat', '聊天'):
        if not _PORTS.DB_AVAILABLE():
            return {'success': False, 'output': f'数据库不可用：{_PORTS.DB_INIT_ERROR() or "-"}'}
        sub = parts[1].lower() if len(parts) > 1 else ''
        if sub in ('recall', '撤回') and len(parts) >= 3 and parts[2].lstrip('#').isdigit():
            recalled = recall_chat_messages_for_admin('adminconsole', [int(parts[2].lstrip('#'))])
            return {
                'success': True,
                'output': f'已撤回 {recalled} 条消息。' if recalled else '未找到该消息（或已经被撤回）。',
            }
        if sub in ('recall-user', 'recalluser', '撤回用户') and len(parts) >= 3:
            name = str(parts[2])
            limit = int(parts[3]) if len(parts) > 3 and parts[3].isdigit() else 20
            ids = _PORTS.recall_chat_messages_from_sender()(name, limit)
            recalled = recall_chat_messages_for_admin('adminconsole', ids)
            return {
                'success': True,
                'output': f'已撤回 {name} 的 {recalled} 条最近消息（最多 {limit} 条）。',
            }
        return {
            'success': False,
            'output': '用法：/chat recall <消息id>；/chat recall-user <昵称> [数量]',
        }
    if cmd in ('achievementbackfill', 'backfillachievements', 'achievementsbackfill', '补发成就'):
        if not _PORTS.DB_AVAILABLE():
            return {'success': False, 'output': f'数据库不可用：{_PORTS.DB_INIT_ERROR() or "-"}'}
        sub = parts[1].lower() if len(parts) > 1 else 'preview'
        if sub in ('preview', 'dryrun', 'dry-run', '试算', '预览'):
            try:
                result = _PORTS.backfill_achievements_from_matches()(dry_run=True, limit=20)
                return {'success': True, 'output': admin_achievement_backfill_output(result)}
            except Exception as exc:
                _PORTS.admin_event()('error', f'achievement backfill preview failed: {exc}')
                return {'success': False, 'output': f'成就补发预览失败：{exc}'}
        if sub in ('confirm', '确认'):
            try:
                result = _PORTS.backfill_achievements_from_matches()(dry_run=False, limit=20)
                cards = result.get('cards_played_backfill') or {}
                _PORTS.admin_event()(
                    'admin',
                    f"achievement backfill confirmed matches={result.get('matches_with_flags', 0)} "
                    f"unlocked={result.get('unlocked', 0)} cards_recovered={cards.get('cards_total', 0)} "
                    f"fallback_players={cards.get('fallback_players', 0)}"
                )
                return {'success': True, 'output': admin_achievement_backfill_output(result)}
            except Exception as exc:
                _PORTS.admin_event()('error', f'achievement backfill failed: {exc}')
                return {'success': False, 'output': f'成就补发失败：{exc}'}
        return {'success': False, 'output': _PORTS.command_error()(raw, len(parts[0]) + 1, 'data achievementbackfill <preview|confirm>')}
    if cmd == 'maintenancenotice':
        if len(parts) < 3:
            return {'success': False, 'output': _PORTS.command_error()(raw, len(raw), 'maintenance notice <秒数> <内容>')}
        try:
            seconds = int(parts[1])
        except ValueError:
            return {'success': False, 'output': _PORTS.command_error()(raw, len(raw), '<秒数>')}
        message = ' '.join(parts[2:]).strip()
        if not message:
            return {'success': False, 'output': _PORTS.command_error()(raw, len(raw), '<内容>')}
        try:
            notice_result = set_maintenance_notice(message, seconds, actor=actor)
        except ValueError as exc:
            return {'success': False, 'output': str(exc)}
        notice = notice_result['notice']
        return {
            'success': True,
            'output': f"已显示顶部公告（{notice['seconds_remaining']} 秒）：{notice['message']}（广播 {notice_result['sent']} 人）",
            'notice': notice,
        }
    if cmd == 'broadcast':
        msg = ' '.join(parts[1:]).strip()
        if not msg:
            return {'success': False, 'output': _PORTS.command_error()(raw, len(raw), '<内容>')}
        sent = _PORTS.send_system_broadcast()(msg)
        _PORTS.admin_event()('admin', f'broadcast: {msg}')
        return {'success': True, 'output': f'已发送广播：{msg}'}
    if cmd == 'gamechatmessage':
        msg = ' '.join(parts[1:]).strip()
        if not msg:
            return {'success': False, 'output': _PORTS.command_error()(raw, len(raw), 'game message <内容>')}
        result, error = _PORTS.send_admin_game_chat_message()(msg)
        if error:
            return {'success': False, 'output': error}
        return {
            'success': True,
            'output': f"已向对局中的玩家发送消息（接收会话 {result.get('sent', 0)} 个）：{result.get('text', '')}",
        }
    if cmd in ('identity', 'role', 'userrole'):
        if len(parts) < 2:
            return {'success': False, 'output': _PORTS.command_error()(raw, len(raw), 'account identity <list|get|set|clear>')}
        sub = parts[1].lower()
        if sub == 'list':
            query = parts[2] if len(parts) > 2 else ''
            rows = _PORTS.list_user_roles()(query=query, limit=120)
            if not rows:
                return {'success': True, 'output': '暂无特殊身份。'}
            lines = ['账号  ID  身份  权限']
            for row in rows:
                perms = []
                if row.get('role_type') == 'admin':
                    perms.append('最高权限')
                if row.get('can_direct_friend'):
                    perms.append('直接加好友')
                if row.get('chat_exempt'):
                    perms.append('聊天无限制')
                lines.append(
                    f"{row.get('username')}  {row.get('player_id') or '-'}  {row.get('role_type')}  "
                    f"{','.join(perms) if perms else '-'}"
                )
            return {'success': True, 'output': '\n'.join(lines)}
        if sub == 'get':
            if len(parts) < 3:
                return {'success': False, 'output': _PORTS.command_error()(raw, len(raw), '<ID|注册顺序|用户名>')}
            user = _PORTS.find_user_for_admin()(parts[2])
            if not user:
                return {'success': False, 'output': '账号不存在'}
            profile = _PORTS.get_user_role_profile()(user['id'])
            return {'success': True, 'output': format_role_profile(user, profile)}
        if sub == 'clear':
            if len(parts) < 3:
                return {'success': False, 'output': _PORTS.command_error()(raw, len(raw), '<ID|注册顺序|用户名>')}
            user, error = _PORTS.admin_clear_user_role()(parts[2])
            if error:
                return {'success': False, 'output': error}
            _PORTS.admin_event()('admin', f"cleared role for account {user['username']}#{user['id']}")
            _PORTS.refresh_online_user_titles()(user['id'])
            return {'success': True, 'output': f"已清除 {user['username']} 的特殊身份。"}
        if sub == 'set':
            if len(parts) != 4:
                return {
                    'success': False,
                    'output': _PORTS.command_error()(
                        raw,
                        len(raw),
                        'account identity set <ID|注册顺序|用户名> <admin|staff|tester|contributor|sponsor>',
                    ) + '\n身份不再设置称号、颜色或自定义权限；请使用 account title 管理称号。',
                }
            user, profile, error = _PORTS.admin_set_user_role()(
                parts[2],
                parts[3],
            )
            if error:
                return {'success': False, 'output': error}
            _PORTS.admin_event()('admin', f"set role for account {user['username']}#{user['id']} -> {profile.get('role_type') if profile else 'none'}")
            output = format_role_profile(user, profile)
            _PORTS.refresh_online_user_titles()(user['id'])
            return {'success': True, 'output': output}
        return {'success': False, 'output': _PORTS.command_error()(raw, len(raw), 'account identity <list|get|set|clear>')}
    if cmd in ('title', 'titles', '称号'):
        if len(parts) < 2:
            return {'success': False, 'output': _PORTS.command_error()(raw, len(raw), 'account title <list|grant|remove|equip|namecolor|catalog|preview> ...')}
        sub = parts[1].lower()
        if sub == 'preview':
            if len(parts) < 3:
                return {'success': False, 'output': _PORTS.command_error()(raw, len(raw), 'account title preview <样式语法>')}
            try:
                style = _PORTS.parse_title_style()(parts[2])
            except ValueError as exc:
                return {'success': False, 'output': str(exc)}
            segments = list(style.get('segments') or [])
            lines = [
                f"称号文字：{_PORTS.title_style_plain_text()(style)}",
                f"样式段：{len(segments)}",
            ]
            for item in segments:
                lines.append(
                    f"- id={item.get('id')} text={item.get('text')} "
                    f"paint={json.dumps(item.get('paint') or {}, ensure_ascii=False, separators=(',', ':'))}"
                )
            lines.append(f"JSON：{_PORTS.title_style_json()(style)}")
            return {'success': True, 'output': '\n'.join(lines)}
        if sub == 'catalog':
            if len(parts) < 3:
                return {'success': False, 'output': _PORTS.command_error()(raw, len(raw), 'account title catalog <list|style> ...')}
            action = parts[2].lower()
            if action == 'list':
                query = parts[3] if len(parts) > 3 else ''
                items = _PORTS.admin_list_title_catalog()(query=query, limit=100)
                lines = [f'称号目录：{len(items)} 项']
                for item in items:
                    lines.append(
                        f"- {item.get('name')} id={item.get('id')} color={item.get('color')} "
                        f"价格={item.get('price_free') or 0} 权重={item.get('shop_weight') or 0} "
                        f"状态={'启用' if item.get('active') else '停用'}"
                    )
                return {'success': True, 'output': '\n'.join(lines)}
            if action == 'style':
                if len(parts) < 5:
                    return {'success': False, 'output': _PORTS.command_error()(raw, len(raw), 'account title catalog style <称号ID|名称> <样式语法>')}
                item, error = _PORTS.admin_set_title_catalog_style()(parts[3], parts[4])
                if error:
                    return {'success': False, 'output': error}
                catalog_update = item.pop('_catalog_update', {}) if isinstance(item, dict) else {}
                affected_user_ids = {
                    int(user_id) for user_id in catalog_update.get('affected_user_ids') or []
                    if int(user_id) > 0
                }
                with _PORTS._lock():
                    for player in _PORTS.players().values():
                        if any(str(title.get('id') or '') == str(item.get('id') or '') for title in player.get('equipped_titles') or []):
                            try:
                                affected_user_ids.add(int(player.get('user_id') or 0))
                            except (TypeError, ValueError):
                                pass
                for affected_id in affected_user_ids:
                    if affected_id > 0:
                        _PORTS.refresh_online_user_titles()(affected_id)
                _PORTS.admin_event()('admin', f"updated title style {item.get('id')}")
                revision_text = (
                    f"，目录修订 #{catalog_update['revision_id']}"
                    if catalog_update.get('revision_id') else ''
                )
                backup_text = (
                    f"；警告：{len(catalog_update['backup_errors'])} 个备份写入失败"
                    if catalog_update.get('backup_errors') else ''
                )
                return {
                    'success': True,
                    'output': (
                        f"已更新 {item.get('name')} ({item.get('id')}) 的样式，共 "
                        f"{len((item.get('style') or {}).get('segments') or [])} 段"
                        f"{revision_text}{backup_text}。"
                    ),
                }
            return {'success': False, 'output': _PORTS.command_error()(raw, len(raw), 'account title catalog <list|style> ...')}
        if len(parts) < 3:
            return {'success': False, 'output': _PORTS.command_error()(raw, len(raw), f'account title {sub} <账号> ...')}
        user = _PORTS.find_user_for_admin()(parts[2])
        if not user:
            return {'success': False, 'output': '账号不存在'}
        if sub == 'list':
            return {'success': True, 'output': format_user_titles(user, _PORTS.get_user_title_center()(user['id']))}
        if sub == 'grant':
            if len(parts) < 5:
                return {
                    'success': False,
                    'output': _PORTS.command_error()(
                        raw,
                        len(raw),
                        'account title grant <账号> <称号名称> <颜色或样式语法> [id=称号ID] [count=数量] [equip=true]',
                    ),
                }
            try:
                options = parse_title_grant_options(parts[5:])
            except ValueError as exc:
                return {'success': False, 'output': str(exc)}
            actor = str(actor or 'adminconsole')
            granted_user, center, error = _PORTS.admin_grant_user_title()(
                user['id'],
                parts[3],
                parts[4],
                title_id=options.get('title_id', ''),
                equip=options.get('equip', False),
                source_type='admin',
                source_ref=actor,
                quantity=options.get('count', 1),
            )
            if error:
                return {'success': False, 'output': error}
            catalog_update = center.pop('_catalog_update', {}) if isinstance(center, dict) else {}
            _PORTS.refresh_online_user_titles()(granted_user['id'])
            for affected_id in catalog_update.get('affected_user_ids') or []:
                if int(affected_id) != int(granted_user['id']):
                    _PORTS.refresh_online_user_titles()(affected_id)
            _PORTS.admin_event()(
                'admin',
                f"granted title {parts[3]} to account {granted_user['username']}#{granted_user['id']}",
            )
            output = format_user_titles(granted_user, center)
            if catalog_update.get('revision_id'):
                output += f"\n称号目录修订：#{catalog_update['revision_id']}"
            if catalog_update.get('backup_errors'):
                output += f"\n警告：{len(catalog_update['backup_errors'])} 个目录备份写入失败。"
            return {'success': True, 'output': output}
        if sub == 'equip':
            if len(parts) < 4:
                return {
                    'success': False,
                    'output': _PORTS.command_error()(raw, len(raw), 'account title equip <账号> <称号ID1,称号ID2,称号ID3|none>'),
                }
            raw_ids = str(parts[3] or '').strip()
            title_ids = [] if raw_ids.lower() in ('none', 'clear', '无', '-') else [
                item.strip() for item in raw_ids.split(',') if item.strip()
            ]
            center, error = _PORTS.set_user_equipped_titles()(user['id'], title_ids)
            if error:
                return {'success': False, 'output': error}
            _PORTS.refresh_online_user_titles()(user['id'])
            _PORTS.admin_event()('admin', f"equipped titles for account {user['username']}#{user['id']}: {','.join(title_ids) or '-'}")
            return {'success': True, 'output': format_user_titles(user, center)}
        if sub in ('namecolor', 'name-color', '昵称颜色'):
            if len(parts) < 4:
                return {
                    'success': False,
                    'output': _PORTS.command_error()(raw, len(raw), 'account title namecolor <账号> <称号ID> <样式段ID|none>'),
                }
            if str(parts[3]).lower() in ('none', 'clear', '-', '无'):
                center, error = _PORTS.set_user_title_name_style()(user['id'], '', '')
            elif len(parts) < 5:
                return {
                    'success': False,
                    'output': _PORTS.command_error()(raw, len(raw), 'account title namecolor <账号> <称号ID> <样式段ID>'),
                }
            else:
                center, error = _PORTS.set_user_title_name_style()(user['id'], parts[3], parts[4])
            if error:
                return {'success': False, 'output': error}
            _PORTS.refresh_online_user_titles()(user['id'])
            _PORTS.admin_event()('admin', f"updated title name color for account {user['username']}#{user['id']}")
            return {'success': True, 'output': format_user_titles(user, center)}
        if sub in ('remove', 'revoke', 'delete'):
            if len(parts) < 4:
                return {'success': False, 'output': _PORTS.command_error()(raw, len(raw), 'account title remove <账号> <称号ID|名称> [数量|all]')}
            removed_user, center, error = _PORTS.admin_remove_user_title()(
                user['id'], parts[3], parts[4] if len(parts) > 4 else 1
            )
            if error:
                return {'success': False, 'output': error}
            _PORTS.refresh_online_user_titles()(removed_user['id'])
            _PORTS.admin_event()(
                'admin',
                f"removed title {parts[3]} from account {removed_user['username']}#{removed_user['id']}",
            )
            return {'success': True, 'output': format_user_titles(removed_user, center)}
        return {'success': False, 'output': _PORTS.command_error()(raw, len(raw), 'account title <list|grant|remove|equip|namecolor|catalog|preview> ...')}
    if cmd in ('dew', 'thorndew', 'jinglu', '荆露'):
        if len(parts) < 3 or parts[1].lower() not in ('get', 'getgolden', 'add', 'addgolden', 'addpaid', 'paid', 'spend', 'tx', 'txgolden', 'history'):
            return {'success': False, 'output': _PORTS.command_error()(raw, len(raw), 'account dew <get|getgolden|add|addgolden|addpaid|spend|tx|txgolden> <账号> [数量] [原因]')}
        sub = parts[1].lower()
        user = _PORTS.find_user_for_admin()(parts[2])
        if not user:
            return {'success': False, 'output': '账号不存在'}
        if sub == 'getgolden':
            user = dict(user)
            user['golden_dew'] = _PORTS.get_user_golden_dew()(user['id'])
            return {'success': True, 'output': format_golden_dew_user(user)}
        if sub == 'get':
            balance = _PORTS.get_user_thorn_dew()(user['id'])
            user = dict(user)
            user['thorn_dew_free'] = balance['free']
            user['thorn_dew_paid'] = balance['paid']
            return {'success': True, 'output': format_thorn_dew_user(user)}
        if sub == 'txgolden':
            rows = _PORTS.list_user_thorn_dew_transactions()(user['id'], limit=20, currency='golden_dew')
            lines = [format_golden_dew_user(user), '', '最近金露流水：']
            if not rows:
                lines.append('暂无流水。')
            for row in rows:
                delta = int(row.get('free_delta') or 0)
                lines.append(
                    f"{admin_display_time(row.get('created_at'))} 金露{delta:+d} "
                    f"余额={row.get('balance_total_after')} 原因={row.get('reason') or '-'}"
                )
            return {'success': True, 'output': '\n'.join(lines)}
        if sub in ('tx', 'history'):
            rows = _PORTS.list_user_thorn_dew_transactions()(user['id'], limit=20)
            lines = [format_thorn_dew_user(user), '', '最近流水：']
            if not rows:
                lines.append('暂无流水。')
            for row in rows:
                free_delta = int(row.get('free_delta') or 0)
                paid_delta = int(row.get('paid_delta') or 0)
                delta_text = []
                if free_delta:
                    delta_text.append(f"普通{free_delta:+d}")
                lines.append(
                    f"{admin_display_time(row.get('created_at'))} {'/'.join(delta_text) or '0'} "
                    f"余额={row.get('balance_total_after')} 原因={row.get('reason') or '-'}"
                )
            return {'success': True, 'output': '\n'.join(lines)}
        if len(parts) < 4:
            return {'success': False, 'output': _PORTS.command_error()(raw, len(raw), '<数量>')}
        try:
            amount = int(parts[3])
        except (TypeError, ValueError):
            return {'success': False, 'output': '数量必须是整数'}
        if sub == 'addgolden' and amount == 0:
            return {'success': False, 'output': '调整数量不能为0'}
        reason = ' '.join(parts[4:]).strip() or 'admin command'
        admin_name = 'console'
        if sub == 'addgolden':
            updated, error = _PORTS.adjust_user_golden_dew()(user['id'], amount, reason=reason, source_type='admin_command', admin_username=admin_name, allow_negative=True)
        elif sub == 'add':
            updated, error = _PORTS.adjust_user_thorn_dew()(user['id'], free_delta=amount, reason=reason, source_type='admin_command', admin_username=admin_name, allow_negative=True)
        elif sub in ('addpaid', 'paid'):
            updated, error = _PORTS.adjust_user_thorn_dew()(user['id'], paid_delta=amount, reason=reason, source_type='admin_command', admin_username=admin_name, allow_negative=True)
        else:
            updated, error = _PORTS.spend_user_thorn_dew()(user['id'], amount, reason=reason, source_type='admin_command', admin_username=admin_name, allow_negative=True)
        if error:
            return {'success': False, 'output': error}
        _PORTS.admin_event()('admin', f"thorn dew {sub} user={user['username']}#{user['id']} amount={amount} reason={reason}")
        output = format_thorn_dew_user(updated)
        if sub == 'addgolden':
            output += f"\n金露：{int(updated.get('golden_dew') or 0)}"
        return {'success': True, 'output': output}
    if cmd in ('xp', 'exp', 'passxp', '经验'):
        xp_usage = (
            'account xp <get|add|spend|tx|getmatch|getstory|getcheckin|'
            'addmatch|addstory|addcheckin|txmatch|txstory|txcheckin> <账号> [数量] [原因]'
        )
        xp_map = {
            'get': ('get', ''),
            'add': ('add', 'admin'),
            'spend': ('spend', 'admin'),
            'tx': ('tx', ''),
            'getmatch': ('get', 'match'),
            'getstory': ('get', 'story'),
            'getcheckin': ('get', 'checkin'),
            'addmatch': ('add', 'match'),
            'addstory': ('add', 'story'),
            'addcheckin': ('add', 'checkin'),
            'txmatch': ('tx', 'match'),
            'txstory': ('tx', 'story'),
            'txcheckin': ('tx', 'checkin'),
        }
        sub = parts[1].lower() if len(parts) > 1 else ''
        if len(parts) < 3 or sub not in xp_map:
            return {'success': False, 'output': _PORTS.command_error()(raw, len(raw), xp_usage)}
        xp_user = _PORTS.find_user_for_admin()(parts[2])
        if not xp_user:
            return {'success': False, 'output': '账号不存在'}
        action, xp_source = xp_map[sub]
        header = f"{xp_user['username']} (ID:{xp_user.get('player_id') or '-'} 注册顺序：{xp_user['id']})"
        if action == 'get':
            summary = _PORTS.battle_pass().admin_xp_summary(xp_user['id'])
            lines = [
                header,
                f"赛季：{summary['season_id']}  通行证等级：Lv.{summary['level']}",
                f"累计经验：{summary['xp_total']}（本级 {summary['xp_into_level']}/{summary['xp_per_level']}）",
                f"黄金之路：{'已解锁' if summary['golden'] else '未解锁'}",
                '',
                '经验来源：',
            ]
            for source_key in _PORTS.battle_pass().XP_SOURCES:
                if xp_source and source_key != xp_source:
                    continue
                item = summary['by_source'].get(source_key) or {}
                lines.append(
                    f"  {_PORTS.battle_pass().source_label(source_key)}：{int(item.get('xp') or 0)}"
                    f"（{int(item.get('entries') or 0)} 笔）"
                )
            return {'success': True, 'output': '\n'.join(lines)}
        if action == 'tx':
            rows = _PORTS.battle_pass().admin_list_xp_transactions(xp_user['id'], limit=20, source=xp_source or None)
            scope = _PORTS.battle_pass().source_label(xp_source) if xp_source else '全部'
            lines = [header, '', f'最近流水（{scope}）：']
            if not rows:
                lines.append('暂无流水。')
            for row in rows:
                lines.append(
                    f"{admin_display_time(row.get('created_at'))} "
                    f"{_PORTS.battle_pass().source_label(row.get('source'))}{int(row.get('xp') or 0):+d} "
                    f"基础={int(row.get('base_xp') or 0)} 倍率={row.get('multiplier')} "
                    f"凭证={row.get('source_key') or '-'}"
                )
            return {'success': True, 'output': '\n'.join(lines)}
        if len(parts) < 4:
            return {'success': False, 'output': _PORTS.command_error()(raw, len(raw), '<数量>')}
        try:
            amount = int(parts[3])
        except (TypeError, ValueError):
            return {'success': False, 'output': '数量必须是整数'}
        if action == 'spend':
            amount = -abs(amount)
        xp_reason = ' '.join(parts[4:]).strip() or 'admin command'
        result, error = _PORTS.battle_pass().admin_adjust_xp(
            xp_user['id'], amount, source=xp_source or 'admin',
            reason=xp_reason, admin_username='console',
        )
        if error:
            return {'success': False, 'output': error}
        _PORTS.admin_event()(
            'admin',
            f"pass xp {sub} user={xp_user['username']}#{xp_user['id']} "
            f"amount={amount} source={result['source']} reason={xp_reason}",
        )
        lines = [
            header,
            f"经验 {result['applied']:+d}（请求 {amount:+d}，{_PORTS.battle_pass().source_label(result['source'])}）",
            f"累计经验：{result['xp_total']}  等级：Lv.{result['level_before']} → Lv.{result['level_after']}",
        ]
        level_delta = result['level_after'] - result['level_before']
        if level_delta > 0:
            lines.append(f"两条轨道各新增 {level_delta} 个可领取格子。")
        elif level_delta < 0:
            lines.append(f"等级下降 {abs(level_delta)} 级；已领取的格子不受影响。")
        return {'success': True, 'output': '\n'.join(lines)}
    if cmd in ('userpass', 'passwd', 'setpass'):
        if len(parts) != 3:
            return {'success': False, 'output': _PORTS.command_error()(raw, len(raw), '<ID|注册顺序|用户名> <新密码>')}
        user, error = _PORTS.admin_change_user_password()(parts[1], parts[2])
        if error:
            return {'success': False, 'output': error}
        kicked = _PORTS._disconnect_account_sockets()(
            user.get('id'),
            '密码已由管理员修改，所有已登录设备已退出。\n请重新登录。',
            code='password_changed',
        )
        _PORTS.admin_event()('admin', f"changed password for account {user['username']}#{user['id']}")
        return {'success': True, 'output': f"已修改账号 {user['username']} (ID:{user.get('player_id') or '-'} 注册顺序：{user['id']}) 的密码。已退出在线设备 {kicked} 个。"}
    if cmd == 'userrename':
        if len(parts) < 3:
            return {'success': False, 'output': _PORTS.command_error()(raw, len(raw), 'account username <账号> <新用户名>')}
        old_user = _PORTS.find_user_for_admin()(parts[1])
        user, error = _PORTS.admin_change_username()(parts[1], parts[2])
        if error:
            return {'success': False, 'output': error}
        updated_sids = _sync_admin_username_to_online_players(user)
        if updated_sids:
            _PORTS.broadcast_lobby()()
        _PORTS.admin_event()(
            'admin',
            f"changed username for account #{user['id']} {old_user.get('username') if old_user else parts[1]} -> {user['username']}",
        )
        return {
            'success': True,
            'output': (
                f"已将账号用户名修改为 {user['username']}。\n"
                f"ID:{user.get('player_id') or '-'} 注册顺序：{user['id']} 在线同步：{len(updated_sids)} 个会话。"
            ),
        }
    if cmd == 'achievementgrant':
        if len(parts) < 3:
            return {'success': False, 'output': _PORTS.command_error()(raw, len(raw), 'account achievement grant <账号> <成就ID>')}
        result, error = _PORTS.admin_grant_user_achievement()(parts[1], parts[2])
        if error:
            return {'success': False, 'output': error}
        user = result['user']
        achievement = result['achievement']
        newly_unlocked = bool(result.get('newly_unlocked'))
        notified = 0
        if newly_unlocked:
            items = _PORTS._format_achievement_unlocked_items()([achievement])
            with _PORTS._lock():
                target_sids = [
                    sid for sid, player in _PORTS.players().items()
                    if str(player.get('user_id') or '') == str(user.get('id'))
                ]
            for sid in target_sids:
                _PORTS.socketio().emit('achievement_unlocked', {'items': items}, room=sid)
                notified += 1
        _PORTS.admin_event()(
            'admin',
            f"achievement grant user={user['username']}#{user['id']} achievement={achievement.get('id')} newly_unlocked={newly_unlocked}",
        )
        state = '已发放' if newly_unlocked else '此前已获得'
        return {
            'success': True,
            'output': (
                f"{state}成就：{achievement.get('name_cn') or achievement.get('id')} "
                f"({achievement.get('id')})\n账号：{user['username']} "
                f"(ID:{user.get('player_id') or '-'} 注册顺序：{user['id']})\n"
                f"荆露奖励：{int(achievement.get('reward_dew') or 0)} 在线提示：{notified} 个会话。"
            ),
        }
    if cmd == 'achievementlist':
        if len(parts) < 2:
            return {'success': False, 'output': _PORTS.command_error()(raw, len(raw), 'account achievement list <账号>')}
        if not _PORTS.DB_AVAILABLE():
            return {'success': False, 'output': f'数据库不可用：{_PORTS.DB_INIT_ERROR() or "-"}'}
        user = _PORTS.find_user_for_admin()(parts[1])
        if not user:
            return {'success': False, 'output': '账号不存在'}
        center = _PORTS.get_user_achievement_center()(user['id'], lang='zh') or {}
        items = center.get('achievements') or center.get('items') or []
        unlocked = [item for item in items if item.get('unlocked') or item.get('completed')]
        lines = [
            f"{user.get('username')} (ID:{user.get('player_id') or '-'} 注册顺序：{user.get('id')})",
            f"成就：{len(unlocked)}/{len(items)}",
        ]
        for item in unlocked:
            lines.append(f"  {item.get('name') or item.get('name_cn') or item.get('id')} ({item.get('id')})")
        return {'success': True, 'output': '\n'.join(lines)}
    if cmd == 'iplist':
        if not _PORTS.DB_AVAILABLE():
            return {'success': False, 'output': f'数据库不可用：{_PORTS.DB_INIT_ERROR() or "-"}'}
        active_only = not (len(parts) > 1 and parts[1].lower() == 'all')
        data = _PORTS.list_ip_bans()(active_only=active_only, limit=50, offset=0)
        rows = data.get('items') or []
        lines = [f"IP 封禁：{len(rows)}/{data.get('total', len(rows))}"]
        for row in rows:
            state = '生效中' if row.get('active') or row.get('banned') else '已解除'
            lines.append(f"{row.get('ip')}  {state}  {row.get('reason') or '-'}  {row.get('expires_at') or '永久'}")
        return {'success': True, 'output': '\n'.join(lines)}
    if cmd == 'ipban':
        if len(parts) < 2:
            return {'success': False, 'output': _PORTS.command_error()(raw, len(raw), 'moderation ip ban <IP> [时长秒] [原因]')}
        duration = None
        reason_start = 2
        if len(parts) > 2:
            try:
                duration = max(1, int(parts[2]))
                reason_start = 3
            except (TypeError, ValueError):
                duration = None
        reason = ' '.join(parts[reason_start:]).strip()
        row, error = _PORTS.set_ip_ban()(parts[1], True, reason, duration_seconds=duration, banned_by='console')
        if error:
            return {'success': False, 'output': error}
        _PORTS._clear_ip_ban_status_cache()()
        kicked = []
        with _PORTS._lock():
            for sid, player in list(_PORTS.players().items()):
                if str(player.get('ip') or '') == str(parts[1]):
                    kicked.append(sid)
                    _PORTS.remove_player_by_admin()(sid)
        for sid in kicked:
            _PORTS.socketio().emit('server_error', {'message': 'IP 已被封禁'}, room=sid)
            _PORTS.socketio().emit('kicked', {'reason': 'ip banned'}, room=sid)
            _PORTS.socketio().server.disconnect(sid)
        if kicked:
            _PORTS.broadcast_lobby()()
        _PORTS.admin_event()('moderation', f'console banned ip {parts[1]}: {reason or "-"}')
        return {'success': True, 'output': f'已封禁 IP {parts[1]}，已踢出 {len(kicked)} 个会话。'}
    if cmd == 'ipunban':
        if len(parts) < 2:
            return {'success': False, 'output': _PORTS.command_error()(raw, len(raw), 'moderation ip unban <IP>')}
        _row, error = _PORTS.set_ip_ban()(parts[1], False)
        if error:
            return {'success': False, 'output': error}
        _PORTS._clear_ip_ban_status_cache()()
        _PORTS.admin_event()('moderation', f'console unbanned ip {parts[1]}')
        return {'success': True, 'output': f'已解除 IP {parts[1]} 的封禁。'}
    if cmd == 'warninglist':
        if not _PORTS.DB_AVAILABLE():
            return {'success': False, 'output': f'数据库不可用：{_PORTS.DB_INIT_ERROR() or "-"}'}
        try:
            limit = max(1, min(parse_int_token(parts[1], 'count'), 100)) if len(parts) > 1 else 50
        except ValueError as exc:
            return {'success': False, 'output': str(exc)}
        data = _PORTS.list_active_moderation_records()(kind='warning', limit=limit, offset=0)
        rows = data.get('items') or []
        lines = [f"生效中的账号警告：{len(rows)}/{data.get('total', len(rows))}"]
        for row in rows:
            lines.append(
                f"#{row.get('id')}  {row.get('username') or '?'}  "
                f"剩余={_PORTS.format_duration_zh()(row.get('remaining_seconds'))}  "
                f"原因={row.get('reason') or '-'}  举报={row.get('related_report_id') or '-'}"
            )
        if not rows:
            lines.append('暂无生效中的警告。')
        return {'success': True, 'output': '\n'.join(lines)}
    if cmd in ('warningedit', 'warningend'):
        usage = (
            'moderation warning edit <警告ID> <时长秒> <原因>'
            if cmd == 'warningedit'
            else 'moderation warning end <警告ID>'
        )
        if len(parts) < (4 if cmd == 'warningedit' else 2):
            return {'success': False, 'output': _PORTS.command_error()(raw, len(raw), usage)}
        warning_id = parse_int_token(parts[1], 'warning_id')
        if cmd == 'warningedit':
            duration = parse_int_token(parts[2], 'duration_seconds')
            if duration <= 0 or duration > 60 * 60 * 24 * 1000:
                return {'success': False, 'output': '时长必须是1到86400000秒。'}
            reason = ' '.join(parts[3:]).strip()
            if not reason:
                return {'success': False, 'output': _PORTS.command_error()(raw, len(raw), usage)}
            item, error = _PORTS.update_user_warning()(warning_id, reason, duration, active=True)
            action_label = '修改'
            active = True
        else:
            item, error = _PORTS.update_user_warning()(warning_id, '', 0, active=False)
            action_label = '结束'
            active = False
        if error:
            return {'success': False, 'output': error}
        notified = _PORTS._notify_user_warning_record()(item, active=active)
        _PORTS.admin_event()('moderation', f'console {action_label} warning #{warning_id}: {(item or {}).get("reason") or "-"}')
        return {
            'success': True,
            'output': (
                f"已{action_label}警告 #{warning_id}：{item.get('username') or '?'}\n"
                f"到期：{item.get('expires_at') or '-'}\n"
                f"原因：{item.get('reason') or '-'}\n"
                f"已通知在线会话：{notified}"
            ),
        }
    if cmd == 'reportlist':
        if not _PORTS.DB_AVAILABLE():
            return {'success': False, 'output': f'数据库不可用：{_PORTS.DB_INIT_ERROR() or "-"}'}
        status = parts[1].lower() if len(parts) > 1 else 'pending'
        if status not in ('pending', 'accepted', 'rejected', 'abusive', 'all'):
            return {
                'success': False,
                'output': _PORTS.command_error()(raw, len(raw), 'moderation report list [pending|accepted|rejected|abusive|all] [数量]'),
            }
        limit = parse_int_token(parts[2], 'count') if len(parts) > 2 else 30
        data = _PORTS.list_reports()(status=status, limit=max(1, min(limit, 50)), offset=0)
        rows = data.get('items') or []
        lines = [f"举报：{len(rows)}/{data.get('total', len(rows))}"]
        for row in rows:
            lines.append(
                f"#{row.get('id')} [{row.get('status')}] {row.get('reporter_username') or '?'} -> "
                f"{row.get('target_username') or '?'}  {row.get('category') or '-'}  {row.get('reason_text') or '-'}"
            )
        return {'success': True, 'output': '\n'.join(lines)}
    if cmd == 'reportget':
        if len(parts) < 2:
            return {'success': False, 'output': _PORTS.command_error()(raw, len(raw), 'moderation report get <举报ID>')}
        detail = _PORTS.get_report_detail()(parse_int_token(parts[1], 'report_id'))
        if not detail:
            return {'success': False, 'output': '举报不存在'}
        return {'success': True, 'output': json.dumps(detail, ensure_ascii=False, indent=2, default=str)}
    if cmd == 'reportresolve':
        if len(parts) < 3:
            return {
                'success': False,
                'output': _PORTS.command_error()(
                    raw,
                    len(raw),
                    'moderation report resolve <举报ID> <accept|reject|abusive> [target=处罚] [reporter=处罚] [duration=秒] [note=备注]',
                ),
            }
        action = parts[2].lower()
        if action not in _PORTS.VALID_REPORT_ACTIONS():
            return {'success': False, 'output': '处理动作必须是 accept/reject/abusive'}
        try:
            options = parse_report_resolution_options(parts[3:])
        except ValueError as exc:
            return {'success': False, 'output': str(exc)}
        actor_name = str(actor or 'adminconsole')
        detail, error = _PORTS.resolve_report_entry()(
            parse_int_token(parts[1], 'report_id'),
            action,
            moderation_action='none',
            target_moderation_action=options['target_action'],
            reporter_moderation_action=options['reporter_action'],
            admin_username=actor_name,
            note=options['note'],
            duration_seconds=options['duration_seconds'],
        )
        if error:
            return {'success': False, 'output': error}
        _PORTS._apply_report_moderation_action()(
            detail,
            options['target_action'],
            duration_seconds=options['duration_seconds'],
            note=options['note'],
            party='target',
        )
        _PORTS._apply_report_moderation_action()(
            detail,
            options['reporter_action'],
            duration_seconds=options['duration_seconds'],
            note=options['note'],
            party='reporter',
        )
        _PORTS.admin_event()(
            'moderation',
            f"console report #{parts[1]} resolved action={action} "
            f"target={options['target_action']} reporter={options['reporter_action']}",
        )
        return {
            'success': True,
            'output': (
                f"已处理举报 #{parts[1]}：{action}\n"
                f"被举报人处罚：{options['target_action']}\n"
                f"举报人处罚：{options['reporter_action']}\n"
                f"时长：{_PORTS.format_duration_zh()(options['duration_seconds']) if options['duration_seconds'] else '按处罚默认值/永久'}\n"
                f"备注：{options['note'] or '-'}"
            ),
        }
    if cmd in ('banuser', 'banaccount'):
        if len(parts) < 2:
            return {'success': False, 'output': _PORTS.command_error()(raw, len(raw), '<ID|注册顺序|用户名> [秒数] [原因]')}
        duration = None
        reason_parts = parts[2:]
        if reason_parts:
            try:
                parsed_duration = int(reason_parts[0])
            except (TypeError, ValueError):
                parsed_duration = None
            if parsed_duration is not None and parsed_duration > 0:
                duration = parsed_duration
                reason_parts = reason_parts[1:]
        reason = ' '.join(reason_parts).strip()
        user, error = _PORTS.admin_set_user_ban()(parts[1], True, reason, duration_seconds=duration)
        if error:
            return {'success': False, 'output': error}
        _PORTS.clear_leaderboard_cache()()
        status = _PORTS.get_user_ban_status()(user_id=user['id'])
        kicked = []
        with _PORTS._lock():
            for sid, player in list(_PORTS.players().items()):
                if player.get('user_id') == user['id']:
                    room_id = player.get('room_id')
                    if room_id is not None and room_id in _PORTS.rooms():
                        _PORTS.admin_match_record()(_PORTS.rooms()[room_id], result='admin_ban')
                    kicked.append((sid, player.get('nickname', user['username'])))
                    _PORTS.remove_player_by_admin()(sid)
        for sid, _nickname in kicked:
            _PORTS.socketio().emit('server_error', {'message': _PORTS.ban_error_payload()(status).get('reason', '账号已被封禁')}, room=sid)
            _PORTS.socketio().emit('kicked', {'reason': 'account banned'}, room=sid)
        if kicked:
            _PORTS.broadcast_lobby()()
        _PORTS.admin_event()('admin', f"banned account {user['username']}#{user['id']}: {reason or '-'}")
        suffix = f" 原因：{reason}" if reason else ''
        duration_label = f"时长：{_PORTS.format_duration_zh()(duration)}。" if duration else "时长：永久。"
        return {'success': True, 'output': f"已封禁账号 {user['username']} (ID:{user.get('player_id') or '-'} 注册顺序：{user['id']})。{duration_label}已踢出在线会话 {len(kicked)} 个。{suffix}"}
    if cmd in ('unbanuser', 'unbanaccount'):
        if len(parts) < 2:
            return {'success': False, 'output': _PORTS.command_error()(raw, len(raw), '<ID|注册顺序|用户名>')}
        user, error = _PORTS.admin_set_user_ban()(parts[1], False, '')
        if error:
            return {'success': False, 'output': error}
        _PORTS.clear_leaderboard_cache()()
        _PORTS.admin_event()('admin', f"unbanned account {user['username']}#{user['id']}")
        output = f"已解除账号 {user['username']} (ID:{user.get('player_id') or '-'} 注册顺序：{user['id']}) 的封禁。"
        if user.get('deleted'):
            output += '\n' + f"注意：该账号已注销（{admin_display_time(user.get('deleted_at'))}），解封后仍无法登录；如需找回请用 account restore {user['username']}。"
        return {'success': True, 'output': output}
    if cmd in ('restoreuser', 'restoreaccount'):
        if len(parts) < 2:
            return {'success': False, 'output': _PORTS.command_error()(raw, len(raw), '<ID|注册顺序|用户名>')}
        user, error = _PORTS.admin_restore_deleted_user()(parts[1])
        if error:
            return {'success': False, 'output': error}
        _PORTS.clear_leaderboard_cache()()
        _PORTS.admin_event()('admin', f"restored deleted account {user['username']}#{user['id']}")
        return {'success': True, 'output': f"已恢复注销账号 {user['username']} (ID:{user.get('player_id') or '-'} 注册顺序：{user['id']})。数据完整保留，原密码可直接登录。"}
    if cmd == 'kick':
        if len(parts) < 2:
            return {'success': False, 'output': _PORTS.command_error()(raw, len(raw), '<sid|昵称>')}
        with _PORTS._lock():
            sid = find_player_sid(parts[1])
            if not sid:
                return {'success': False, 'output': f"未找到玩家：{parts[1]}"}
            nickname = _PORTS.players()[sid]['nickname']
            room_id = _PORTS.players()[sid].get('room_id')
        if room_id is not None and room_id in _PORTS.rooms():
            _PORTS.admin_match_record()(_PORTS.rooms()[room_id], result='admin_kick')
            _PORTS.remove_player_by_admin()(sid)
        _PORTS.socketio().emit('kicked', {'reason': 'kicked by admin'}, room=sid)
        _PORTS.broadcast_lobby()()
        _PORTS.admin_event()('admin', f'kicked {nickname}')
        return {'success': True, 'output': f'已踢出 {nickname}'}
    if cmd in ('afkcheck', 'afk'):
        if len(parts) < 2:
            return {'success': False, 'output': _PORTS.command_error()(raw, len(raw), '<sid|昵称|all> [confirm] [原因]')}
        target = parts[1]
        extra = parts[2:]
        confirmed = any(str(part).lower() in ('confirm', '--confirm', '-y', '确认') for part in extra)
        reason_parts = [part for part in extra if str(part).lower() not in ('confirm', '--confirm', '-y', '确认')]
        reason = ' '.join(reason_parts).strip() or 'admin command'
        with _PORTS._lock():
            if target.lower() in ('all', '*', 'online', 'all-online', '全部'):
                target_sids = list(_PORTS.players().keys())
            else:
                sid = find_player_sid(target)
                target_sids = [sid] if sid else []
            if not target_sids:
                return {'success': False, 'output': f"未找到玩家：{target}"}
            non_idle = [
                (sid, (_PORTS.players().get(sid) or {}).get('nickname', '?'), (_PORTS.players().get(sid) or {}).get('status', '?'))
                for sid in target_sids
                if not _PORTS._player_uses_automatic_afk_check()(_PORTS.players().get(sid))
            ]
        if non_idle and not confirmed:
            sample = ', '.join(f'{name}({status})' for _sid, name, status in non_idle[:8])
            more = f' 等 {len(non_idle)} 人' if len(non_idle) > 8 else ''
            return {
                'success': False,
                'output': f'目标中包含不在大厅或观战中的玩家：{sample}{more}。\n若确认要发送，请追加 confirm，例如：/player afkcheck {target} confirm {reason}',
            }
        sent = []
        failed = []
        for sid in target_sids:
            result, error = _PORTS.send_afk_check_to_player()(sid, reason=reason)
            if error:
                failed.append(f'{sid}:{error}')
            else:
                sent.append(result['nickname'])
        output = f"已向 {len(sent)} 名玩家发送挂机检测：{', '.join(sent[:12])}{'...' if len(sent) > 12 else ''}"
        if failed:
            output += f"\n失败 {len(failed)} 个：{'; '.join(failed[:5])}"
        return {'success': bool(sent), 'output': output}
    if cmd in ('mutechat', 'mute'):
        if len(parts) < 2:
            return {'success': False, 'output': _PORTS.command_error()(raw, len(raw), '<sid|昵称> [秒数]')}
        seconds = parse_int_token(parts[2], 'seconds') if len(parts) > 2 else 600
        with _PORTS._lock():
            sid = find_player_sid(parts[1])
            if not sid:
                return {'success': False, 'output': f"未找到玩家：{parts[1]}"}
            player = _PORTS.players()[sid]
            nickname = player.get('nickname', '?')
            key = _PORTS.chat_mute_key()(sid, player)
            _PORTS.mute_user()(key, max(1, min(seconds, 86400)), 'admin command')
        _PORTS.admin_event()('admin', f'muted chat for {nickname} {seconds}s')
        return {'success': True, 'output': f'已禁言 {nickname} {seconds} 秒。'}
    if cmd == 'draftfill':
        if len(parts) < 2:
            return {'success': False, 'output': _PORTS.command_error()(raw, len(raw), 'game action draftfill <房间ID>')}
        room_id = parse_int_token(parts[1], 'room_id')
        ok, result = _PORTS.fill_room_draft_by_admin()(room_id)
        if not ok:
            return {'success': False, 'output': result}
        _PORTS.admin_event()('admin', f"draft filled room={room_id} cards={result.get('filled', 0)} phase={result.get('phase')}")
        return {
            'success': True,
            'output': f"已自动完成房间 {room_id} 的选牌流程，补选 {result.get('filled', 0)} 张牌，当前阶段={result.get('phase')}",
        }
    if cmd == 'skip':
        if len(parts) < 2:
            return {'success': False, 'output': _PORTS.command_error()(raw, len(raw), 'game action skip <房间ID>')}
        room_id = parse_int_token(parts[1], 'room_id')
        with _PORTS._lock():
            if room_id not in _PORTS.rooms():
                return {'success': False, 'output': f'不存在房间：{room_id}'}
            room = _PORTS.rooms()[room_id]
            e = room.engine
            if e.game_over:
                return {'success': False, 'output': '无法跳过：对局已结束'}
            if e.phase not in ('action', 'draw'):
                return {'success': False, 'output': f'当前阶段不能跳过：{zh_phase(e.phase)}'}
            e._end_player_turn(e.current_player)
            _PORTS.broadcast_game_state()(room)
        _PORTS.admin_event()('admin', f'skipped room {room_id}')
        return {'success': True, 'output': f'已跳过房间 {room_id} 的当前行动'}
    if cmd == 'endgame':
        if len(parts) < 3:
            return {'success': False, 'output': _PORTS.command_error()(raw, len(raw), 'game action end <房间ID> <0|1|draw>')}
        room_id = parse_int_token(parts[1], 'room_id')
        winner_token = parts[2].lower()
        with _PORTS._lock():
            if room_id not in _PORTS.rooms():
                return {'success': False, 'output': f'不存在房间：{room_id}'}
            room = _PORTS.rooms()[room_id]
            e = room.engine
            if winner_token in ('draw', '-1'):
                _PORTS._clear_room_pending_on_forfeit()(room)
                for pidx in range(len(e.players)):
                    _PORTS._force_player_death_ignoring_saves()(room, pidx, e.pn(pidx), '被管理员强制结束', log=False, check_game_over=False)
                _PORTS._set_room_draw()(room, '管理员强制结束：平局')
            else:
                winner = parse_int_token(winner_token, 'winner')
                if room.mode == '2v2':
                    if winner not in (0, 1):
                        return {'success': False, 'output': '2v2 的胜者必须是队伍 0、队伍 1 或 draw'}
                    losing_team = 1 - winner
                    for pidx in e.teams[losing_team]:
                        _PORTS._force_player_death_ignoring_saves()(room, pidx, e.pn(pidx), '被管理员强制结束', log=False, check_game_over=False)
                else:
                    if winner not in (0, 1):
                        return {'success': False, 'output': '胜者必须是 0、1 或 draw'}
                    _PORTS._force_player_death_ignoring_saves()(room, 1 - winner, e.pn(1 - winner), '被管理员强制结束', log=False, check_game_over=False)
                e._check_game_over()
            _PORTS.admin_match_record()(room, result='admin_endgame')
            _PORTS.broadcast_game_state()(room)
            # 全员离线的房间里 broadcast 不会挂清扫定时器（没有接收者），
            # 显式补挂，否则强制的 game_over 房间会永远留着（幽灵房）。
            if getattr(e, 'game_over', False):
                _PORTS._schedule_game_over_cleanup()(room)
        _PORTS.admin_event()('admin', f'endgame room {room_id} winner={winner_token}')
        return {'success': True, 'output': f'已强制结束房间 {room_id}'}
    if cmd == 'set':
        if len(parts) < 5:
            return {'success': False, 'output': _PORTS.command_error()(raw, len(raw), 'game player <房间> <玩家> resource set <属性> <数值>')}
        room_id = parse_int_token(parts[1], 'room_id')
        pidx = parse_int_token(parts[2], 'player_index')
        key = parts[3].lower()
        val = parse_int_token(parts[4], 'value')
        ok, output = _PORTS.set_room_player_attr()(room_id, pidx, key, val)
        if ok:
            _PORTS.admin_event()('admin', f'set room {room_id} player {pidx} {key}={val}')
        return {'success': ok, 'output': output}
    if cmd == 'resourceadd':
        if len(parts) < 5:
            return {'success': False, 'output': _PORTS.command_error()(raw, len(raw), 'game player <房间> <玩家> resource add <属性> <数值>')}
        room_id = parse_int_token(parts[1], 'room_id')
        pidx = parse_int_token(parts[2], 'player_index')
        key = parts[3].lower()
        delta = parse_int_token(parts[4], 'value')
        ok, output = add_room_player_attr(room_id, pidx, key, delta)
        if ok:
            _PORTS.admin_event()('admin', f'add room {room_id} player {pidx} {key}{delta:+d}')
        return {'success': ok, 'output': output}
    if cmd in ('givecard', 'addcard', 'give'):
        if len(parts) < 4:
            return {'success': False, 'output': _PORTS.command_error()(raw, len(raw), 'game player <房间> <玩家> card add <卡牌ID> [数量] [tags=...] [fusion=...] [fission=...]')}
        room_id = parse_int_token(parts[1], 'room_id')
        pidx = parse_int_token(parts[2], 'player_index')
        card_id = resolve_admin_card_id(parts[3])
        if not card_id:
            return {'success': False, 'output': f'未知卡牌ID：{parts[3]}'}
        options = parse_givecard_options(parts[4:])
        ok, output = give_room_player_card(room_id, pidx, card_id, options)
        if ok:
            tag_text = ','.join(options['tags']) if options['tags'] else '-'
            _PORTS.admin_event()(
                'admin',
                f"givecard room {room_id} player {pidx} {card_id} x{options['count']} tags={tag_text} fusion={options['fusion']} fission={options['fission']}",
            )
        return {'success': ok, 'output': output}
    if cmd in ('delcard', 'remcard', 'rmcard', 'deletecard'):
        if len(parts) < 5:
            return {'success': False, 'output': _PORTS.command_error()(raw, len(raw), 'game player <房间> <玩家> card remove <区域> <卡牌ID|all|#序号|instance=ID> [数量|all]')}
        room_id = parse_int_token(parts[1], 'room_id')
        pidx = parse_int_token(parts[2], 'player_index')
        try:
            zone = normalize_admin_card_zone(parts[3])
            selector = parse_delcard_selector(parts[4])
            count = parse_delcard_count(parts[5:], selector)
        except ValueError as exc:
            return {'success': False, 'output': str(exc)}
        ok, output = delete_room_player_card(room_id, pidx, zone, selector, count)
        if ok:
            _PORTS.admin_event()(
                'admin',
                f"delcard room {room_id} player {pidx} zone={zone} selector={selector.get('label')} count={count if count is not None else 'all'}",
            )
        return {'success': ok, 'output': output}
    return {'success': False, 'output': _PORTS.unknown_command_error()(raw, cmd)}

def give_room_player_card(room_id, pidx, card_id, options):
    with _PORTS._lock():
        if room_id not in _PORTS.rooms():
            return False, f'不存在房间：{room_id}'
        room = _PORTS.rooms()[room_id]
        e = room.engine
        if pidx < 0 or pidx >= len(e.players):
            return False, f'玩家序号必须在 0-{len(e.players) - 1} 之间'
        ps = e.players[pidx]
        count = int(options.get('count', 1))
        created = []
        for _ in range(max(1, min(count, 50))):
            card = make_admin_card_instance(card_id, options)
            ps.add_to_hand(card)
            created.append(card)
        _PORTS.broadcast_game_state()(room)
    layers = []
    if int(options.get('fusion', 1) or 1) > 1:
        layers.append(f"聚变{options['fusion']}")
    if int(options.get('fission', 1) or 1) > 1:
        layers.append(f"裂变{options['fission']}")
    if options.get('tags'):
        layers.append(f"标签={','.join(options['tags'])}")
    detail = f"（{'；'.join(layers)}）" if layers else ''
    card_name = _PORTS.CARD_DEFS()[card_id].name_cn if card_id in _PORTS.CARD_DEFS() else card_id
    return True, f'已向房间 {room_id} 的玩家 {pidx} 加入 {len(created)} 张 {card_name}{detail}'

def delete_room_player_card(room_id, pidx, zone, selector, count):
    with _PORTS._lock():
        if room_id not in _PORTS.rooms():
            return False, f'不存在房间：{room_id}'
        room = _PORTS.rooms()[room_id]
        e = room.engine
        if pidx < 0 or pidx >= len(e.players):
            return False, f'玩家序号必须在 0-{len(e.players) - 1} 之间'
        if selector.get('type') == 'index' and zone == 'all':
            return False, '按序号删除时不能使用 all 区域，请指定 hand/deck/discard/exile/equipment'
        ps = e.players[pidx]
        zones = ['hand', 'deck', 'discard', 'exile', 'equipment'] if zone == 'all' else [zone]
        removed = []
        remaining_quota = count
        for zone_name in zones:
            items = _admin_zone_items(ps, zone_name)
            if selector.get('type') == 'index':
                idx = int(selector.get('value'))
                if idx < 0 or idx >= len(items):
                    return False, f'{zone_name} 序号必须在 0-{len(items) - 1} 之间'
                item = items.pop(idx)
                card = _admin_card_from_item(item)
                removed.append((zone_name, card))
                break
            kept = []
            for item in items:
                if _admin_selector_matches(item, selector) and (remaining_quota is None or remaining_quota > 0):
                    card = _admin_card_from_item(item)
                    removed.append((zone_name, card))
                    if remaining_quota is not None:
                        remaining_quota -= 1
                    continue
                kept.append(item)
            items[:] = kept
            if remaining_quota == 0:
                break
        if not removed:
            return False, f'未找到要删除的卡：区域={zone} 选择器={selector.get("label")}'
        _PORTS.record_room_replay_action()(room, 'admin_delete_card', None, {
            'player_id': pidx,
            'zone': zone,
            'selector': selector,
            'count': count if count is not None else 'all',
            'removed': [
                {'zone': zone_name, 'def_id': getattr(card, 'def_id', ''), 'instance_id': getattr(card, 'instance_id', None)}
                for zone_name, card in removed
            ],
        })
        _PORTS.broadcast_game_state()(room)
    grouped = {}
    for zone_name, card in removed:
        grouped.setdefault(zone_name, []).append(_admin_card_label(card))
    detail = '；'.join(f'{zone_name}: {", ".join(labels[:8])}{"" if len(labels) <= 8 else " ..."}' for zone_name, labels in grouped.items())
    return True, f'已从房间 {room_id} 的玩家 {pidx} 删除 {len(removed)} 张卡。{detail}'

def add_room_player_attr(room_id, pidx, key, delta):
    attr = _PORTS.ADMIN_RESOURCE_ATTRS().get(key)
    if not attr:
        return False, f'未知属性：{key}'
    with _PORTS._lock():
        room, ps, error = _admin_room_player(room_id, pidx)
        if error:
            return False, error
        current = int(getattr(ps, attr, 0) or 0)
    return _PORTS.set_room_player_attr()(room_id, pidx, key, current + int(delta))

def recall_chat_messages_for_admin(actor_name, message_ids, actor_user_id=0):
    """管理台/控制台撤回入口（视作 Admin：可撤回所有消息）。返回实际撤回条数。"""
    actor = {
        'name': str(actor_name or '管理员'),
        'user_id': int(actor_user_id or 0),
        'role': 'admin',
    }
    return _PORTS.recall_chat_messages_for_actor()(actor, message_ids)['recalled']
