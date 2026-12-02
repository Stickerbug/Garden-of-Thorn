"""批34 抽取：管理员控制台命令辅助函数。

只保留纯命令解析/输出/补全逻辑，依赖宿主能力经 AdminConsoleAuxPorts 惰性注入；
本模块只 import 标准库，绝不 import app。
"""

from __future__ import annotations

import json
import re
import shlex

from dataclasses import dataclass
from typing import Any, Callable


@dataclass(frozen=True)
class AdminConsoleAuxPorts:
    """宿主能力端口：字段均为惰性 lambda，测试可继续 patch 宿主全局。"""

    admin_command_tree: Callable[[], Any]
    admin_status_attrs: Callable[[], Any]
    card_defs: Callable[[], Any]
    db_available: Callable[[], Any]
    db_init_error: Callable[[], Any]
    title_color_tokens: Callable[[], Any]
    lock: Callable[[], Any]
    rank_monthly_next_run_utc: Callable[..., Any]
    admin_event: Callable[..., Any]
    admin_list_title_catalog: Callable[..., Any]
    command_error: Callable[..., Any]
    console_out: Callable[..., Any]
    db_module: Callable[[], Any]
    find_user_for_admin: Callable[..., Any]
    format_replay_id: Callable[..., Any]
    get_db_connection: Callable[[], Any]
    list_achievement_definitions: Callable[..., Any]
    list_active_moderation_records: Callable[..., Any]
    list_admin_users: Callable[..., Any]
    list_ip_bans: Callable[..., Any]
    list_replays: Callable[..., Any]
    list_reports: Callable[..., Any]
    list_user_titles: Callable[..., Any]
    load_all_mods: Callable[..., Any]
    players: Callable[[], Any]
    public_feedback: Callable[[], Any]
    rank_system: Callable[[], Any]
    rooms: Callable[[], Any]
    sort_mods_for_display: Callable[..., Any]
    story_admin_content_values: Callable[..., Any]


_PORTS: AdminConsoleAuxPorts | None = None


__all__ = [
    "AdminConsoleAuxPorts",
    "_rank_console_command",
    "admin_console_completion_items",
    "admin_completions",
    "install_admin_console_aux",
]


def _rank_console_command(cmd, parts, raw):
    """段位控制台（2026-10-02 设计；2026-10-04 移入 account 分组）。

    account rankmod global <数值|clear>          全局特殊修正
    account rankmod player <账号> <数值|clear>    玩家特殊修正（与全局叠加）
    account rankmod view [账号]                   查看全局/玩家特殊修正
    account rank set <账号> <段位序号1-44> [段位分] 管理员直接改段位
    account rank info <账号>                      查看玩家段位详情
    account rank list|find|reset|history|settle|next ...
    """
    if not _PORTS.db_available():
        return {'success': False, 'output': f'数据库不可用：{_PORTS.db_init_error() or "-"}'}
    if cmd == 'rank-info':
        if len(parts) < 2:
            return {'success': False, 'output': _PORTS.command_error(raw, len(raw), 'account rank info <账号>')}
        user = _PORTS.find_user_for_admin(parts[1])
        if not user:
            return {'success': False, 'output': '账号不存在'}
        payload = _PORTS.db_module().user_rank_payload(int(user['id']), include_special=True)
        global_special = _PORTS.db_module().get_rank_global_special()
        return {
            'success': True,
            **_PORTS.console_out(
                (user.get('username'), 'player'), (f" (ID:{user.get('player_id') or '-'})\n", 'id'),
                ('段位：', ''), (payload['label'], 'rank'),
                (f" {payload['points']}/{payload['cap']}", 'num'),
                (f"（序号 {payload['tier_index']}/44，连胜 {payload['streak']}）\n", 'num'),
                ('特殊修正：玩家 ', ''), (f"{payload['special']:+g}", 'num'),
                (' / 全局 ', ''), (f"{global_special:+g}", 'num'),
                    ('（合计 ', ''), (f"{payload['special'] + global_special:+g}", 'num'), ('）', ''),
            ),
        }
    if cmd == 'rank-list':
        try:
            limit = max(1, min(50, int(parts[1]))) if len(parts) >= 2 else 10
        except (TypeError, ValueError):
            return {'success': False, 'output': '数量必须是数字'}
        with _PORTS.db_module().get_db_connection() as conn:
            rows = conn.execute(
                'SELECT id, username, rank_tier, rank_points, rank_streak, wins, losses, draws '
                'FROM users WHERE deleted_at IS NULL AND rank_tier > 1 '
                'ORDER BY rank_tier DESC, rank_points DESC, rank_streak DESC, wins DESC LIMIT ?',
                (limit,),
            ).fetchall()
        if not rows:
            return {'success': True, **_PORTS.console_out(('暂无段位数据', 'muted'))}
        lines = []
        for index, row in enumerate(rows, 1):
            payload = _PORTS.rank_system().rank_payload(int(row['rank_tier']), int(row['rank_points']),
                                               streak=int(row['rank_streak'] or 0))
            lines.append(_PORTS.console_out(
                (f"{index}. ", 'num'), (row['username'], 'player'),
                (f" (ID:{row['id']}) ", 'id'), (payload['label'], 'rank'),
                (f" {payload['points']}/{payload['cap']} ", 'num'),
                (f"W/L/D={row['wins']}/{row['losses']}/{row['draws']}", 'num'),
            )['output_segments'])
        return {'success': True, 'output': '\n'.join(
            ''.join(seg['text'] for seg in line) for line in lines
        ), 'output_segments': [seg for i, line in enumerate(lines) for seg in
                               ([{'text': '\n', 'kind': ''}] if i else []) + line]}
    if cmd == 'rank-find':
        if len(parts) < 2:
            return {'success': False, 'output': _PORTS.command_error(raw, len(raw), 'account rank find <昵称/用户名关键词>')}
        keyword = f"%{parts[1].strip()}%"
        with _PORTS.db_module().get_db_connection() as conn:
            rows = conn.execute(
                'SELECT id, username, rank_tier, rank_points, rank_streak '
                'FROM users WHERE deleted_at IS NULL AND (username LIKE ? OR username_lower LIKE ?) '
                'ORDER BY rank_tier DESC, rank_points DESC LIMIT 10',
                (keyword, keyword.lower()),
            ).fetchall()
        if not rows:
            return {'success': True, **_PORTS.console_out(('没有匹配的玩家', 'muted'))}
        lines = []
        for row in rows:
            payload = _PORTS.rank_system().rank_payload(int(row['rank_tier']), int(row['rank_points']),
                                               streak=int(row['rank_streak'] or 0))
            lines.append(_PORTS.console_out(
                (row['username'], 'player'), (f" (ID:{row['id']}) ", 'id'),
                (payload['label'], 'rank'), (f" {payload['points']}/{payload['cap']}", 'num'),
            )['output_segments'])
        return {'success': True, 'output': '\n'.join(
            ''.join(seg['text'] for seg in line) for line in lines
        ), 'output_segments': [seg for i, line in enumerate(lines) for seg in
                               ([{'text': '\n', 'kind': ''}] if i else []) + line]}
    if cmd == 'rank-reset':
        if len(parts) < 2:
            return {'success': False, 'output': _PORTS.command_error(raw, len(raw), 'account rank reset <ID|注册顺序|用户名>')}
        user = _PORTS.find_user_for_admin(parts[1])
        if not user:
            return {'success': False, 'output': '账号不存在'}
        with _PORTS.db_module().get_db_connection() as conn:
            conn.execute(
                'UPDATE users SET rank_tier = 1, rank_points = 0, rank_streak = 0 WHERE id = ?',
                (int(user['id']),),
            )
            conn.commit()
        _PORTS.admin_event('admin', f'rank-reset {user["username"]}#{user["id"]}')
        payload = _PORTS.rank_system().rank_payload(1, 0)
        return {'success': True, **_PORTS.console_out(
            (user["username"], 'player'), (' 段位已重置为 ', ''),
            (payload["label"], 'rank'), (f" 0/{payload['cap']}", 'num'),
        )}
    if cmd == 'rank-history':
        if len(parts) < 2:
            return {'success': False, 'output': _PORTS.command_error(raw, len(raw), 'account rank history <ID|注册顺序|用户名> [数量]')}
        user = _PORTS.find_user_for_admin(parts[1])
        if not user:
            return {'success': False, 'output': '账号不存在'}
        try:
            limit = max(1, min(24, int(parts[2]))) if len(parts) >= 3 else 6
        except (TypeError, ValueError):
            return {'success': False, 'output': '数量必须是数字'}
        with _PORTS.db_module().get_db_connection() as conn:
            rows = conn.execute(
                'SELECT month_key, before_json, after_json, dew_granted, created_at '
                'FROM rank_monthly_settlements WHERE user_id = ? ORDER BY month_key DESC LIMIT ?',
                (int(user['id']), limit),
            ).fetchall()
        if not rows:
            return {'success': True, **_PORTS.console_out(
                (user["username"], 'player'), (' 暂无月度结算记录', 'muted'),
            )}
        lines = [_PORTS.console_out((user['username'], 'player'), (' 月度结算历史：', ''))['output_segments']]
        for row in rows:
            try:
                before = json.loads(row['before_json'])
                after = json.loads(row['after_json'])
                before_label = before.get('label') or '-'
                after_label = after.get('label') or '-'
            except Exception:
                before_label = after_label = '?'
            lines.append(_PORTS.console_out(
                (f"{row['month_key']}：", 'time'), (before_label, 'rank'), ' → ',
                (after_label, 'rank'), ('，荆露 +', ''), (str(row['dew_granted']), 'num'),
                (f"（{row['created_at']}）", 'muted'),
            )['output_segments'])
        return {'success': True, 'output': '\n'.join(
            ''.join(seg['text'] for seg in line) for line in lines
        ), 'output_segments': [seg for i, line in enumerate(lines) for seg in
                               ([{'text': '\n', 'kind': ''}] if i else []) + line]}
    if cmd == 'rank-next':
        next_run = _PORTS.rank_monthly_next_run_utc()
        with _PORTS.db_module().get_db_connection() as conn:
            row = conn.execute(
                'SELECT month_key, COUNT(*) AS entries, created_at FROM rank_monthly_settlements '
                'GROUP BY month_key ORDER BY month_key DESC LIMIT 1',
            ).fetchone()
        last_segs = [('尚无月度结算记录', 'muted')]
        if row:
            last_segs = [
                ('上次结算：', ''), (row['month_key'], 'time'),
                ('（', ''), (str(row['entries']), 'num'), (' 人，', ''), (row['created_at'], 'muted'), ('）', ''),
            ]
        return {
            'success': True,
            **_PORTS.console_out(
                ('下次月度结算：', ''), (next_run.strftime('%Y-%m-%d %H:%M'), 'time'), ' UTC\n', *last_segs,
            ),
        }
    if cmd == 'rank-recalc':
        if len(parts) < 2 or parts[1].lower() not in ('preview', 'confirm'):
            return {'success': False, 'output': _PORTS.command_error(
                raw, len(raw),
                'account rank recalc preview [since=YYYY-MM-DD] [权重0-1] | account rank recalc confirm [since] [权重]')}
        mode = parts[1].lower()
        since = parts[2] if len(parts) >= 3 and re.match(r'^\d{4}-\d{2}-\d{2}$', parts[2]) else None
        weight = 1.0
        weight_raw = parts[3] if len(parts) >= 4 else (parts[2] if len(parts) >= 3 and not since else None)
        if weight_raw is not None:
            try:
                weight = max(0.0, min(1.0, float(weight_raw)))
            except (TypeError, ValueError):
                return {'success': False, 'output': '权重必须是 0-1 之间的数字'}
        try:
            summary, rows = _PORTS.db_module().recalc_ranks_from_gr(
                since_iso=since,
                dry_run=(mode == 'preview'),
                recent_weight=weight,
            )
        except Exception as exc:
            return {'success': False, 'output': f'重算失败：{exc}'}
        if mode == 'confirm':
            _PORTS.admin_event(
                'admin',
                f'rank-recalc confirm since={summary["since"]} weight={summary["recent_weight"]} '
                f'players={summary["players"]} changed={summary["changed"]}',
            )
        moved = sorted(rows, key=lambda row: (row['final']['tier'], row['final']['points']), reverse=True)
        lines = [_PORTS.console_out(
            ('段位分重算 ', 'strong'), ('（', ''), (mode, 'rank'), ('）\n', ''),
            ('口径：P=(花阶分−800)×4，每小段 +10 成本；', 'muted'),
            (f"近期权重 {summary['recent_weight']:g}", 'num'),
            ('（since ', 'muted'), (summary['since'], 'time'), ('）\n', 'muted'),
            (f"{summary['players']}", 'num'), (' 个账号，', ''),
            (f"{summary['recent_affected']}", 'num'), (' 个有上线后段位净变化，', ''),
            (f"{summary['changed']}", 'num'), (' 个段位将变动', ''),
            ('（预览不落库）\n', 'muted') if mode == 'preview' else ('（已写入）\n', 'strong'),
        )['output_segments']]
        for row in moved[: int(20)]:
            old_label = _PORTS.rank_system().rank_payload(row['old']['tier'], row['old']['points'])['label']
            lines.append(_PORTS.console_out(
                (row['username'], 'player'), (f" #{row['id']}", 'id'),
                ('  花阶 ', ''), (f"{row['season_gr']:.1f}", 'num'),
                ('  ', ''), (old_label, 'muted'), (f" {row['old']['points']}", 'muted'),
                (' → ', ''), (row['final']['label'], 'rank'),
                (f" {row['final']['points']}/{row['cap']}", 'num'),
                (f"  Δ近期{row['delta_recent']:+d}", 'num'),
            )['output_segments'])
        if len(rows) > 20:
            lines.append(_PORTS.console_out((f'…… 其余 {len(rows) - 20} 个账号略', 'muted'))['output_segments'])
        return {
            'success': True,
            'output': '\n'.join(''.join(seg['text'] for seg in line) for line in lines),
            'output_segments': [seg for i, line in enumerate(lines) for seg in
                                ([{'text': '\n', 'kind': ''}] if i else []) + line],
        }
    if cmd == 'rankmod':
        if len(parts) < 2:
            return {'success': False, 'output': _PORTS.command_error(
                raw, len(raw),
                'account rankmod global <数值|clear> | account rankmod player <账号> <数值|clear> | account rankmod view [账号]')}
        sub = parts[1].lower()
        if sub == 'view':
            global_special = _PORTS.db_module().get_rank_global_special()
            lines = [_PORTS.console_out(('全局特殊修正：', ''), (f'{global_special:+g}', 'num'))['output_segments']]
            if len(parts) >= 3:
                user = _PORTS.find_user_for_admin(parts[2])
                if not user:
                    return {'success': False, 'output': '账号不存在'}
                payload = _PORTS.db_module().user_rank_payload(int(user['id']), include_special=True)
                lines.append(_PORTS.console_out(
                    (user.get('username'), 'player'), ('：玩家修正 ', ''),
                    (f"{payload['special']:+g}", 'num'),
                    ('（合计 ', ''), (f"{payload['special'] + global_special:+g}", 'num'), ('）', ''),
                )['output_segments'])
            return {'success': True, 'output': '\n'.join(
                ''.join(seg['text'] for seg in line) for line in lines
            ), 'output_segments': [seg for i, line in enumerate(lines) for seg in
                                   ([{'text': '\n', 'kind': ''}] if i else []) + line]}
        if sub == 'global':
            if len(parts) < 3:
                return {'success': False, 'output': _PORTS.command_error(raw, len(raw), 'account rankmod global <数值|clear>')}
            value = 0.0 if parts[2].lower() == 'clear' else parts[2]
            result, error = _PORTS.db_module().set_rank_global_special(value)
            if error:
                return {'success': False, 'output': error}
            _PORTS.admin_event('admin', f'rankmod global {parts[2]}')
            return {'success': True, **_PORTS.console_out(
                ('全局特殊修正已设置为 ', 'ok'), (f"{result['special_correction']:+g}", 'num'),
            )}
        if sub == 'player':
            if len(parts) < 4:
                return {'success': False, 'output': _PORTS.command_error(raw, len(raw), 'account rankmod player <账号> <数值|clear>')}
            value = 0.0 if parts[3].lower() == 'clear' else parts[3]
            result, error = _PORTS.db_module().set_user_rank_special(parts[2], value)
            if error:
                return {'success': False, 'output': error}
            _PORTS.admin_event('admin', f'rankmod player {result["username"]}#{result["id"]} {parts[3]}')
            return {'success': True, **_PORTS.console_out(
                (result["username"], 'player'), (' 的特殊修正已设置为 ', 'ok'),
                (f"{result['rank_special']:+g}", 'num'),
            )}
        return {'success': False, 'output': _PORTS.command_error(raw, len(raw), 'account rankmod global|player|view …')}
    if cmd == 'rankset':
        if len(parts) < 3:
            return {'success': False, 'output': _PORTS.command_error(raw, len(raw), 'account rank set <账号> <段位序号1-44> [段位分]')}
        user = _PORTS.find_user_for_admin(parts[1])
        if not user:
            return {'success': False, 'output': '账号不存在'}
        try:
            tier = _PORTS.rank_system().clamp_tier(int(parts[2]))
        except (TypeError, ValueError):
            return {'success': False, 'output': '段位序号必须是 1-44'}
        points = 0
        if len(parts) >= 4:
            try:
                points = max(0, min(_PORTS.rank_system().rank_cap(tier), int(parts[3])))
            except (TypeError, ValueError):
                return {'success': False, 'output': '段位分必须是数字'}
        with _PORTS.db_module().get_db_connection() as conn:
            conn.execute(
                'UPDATE users SET rank_tier = ?, rank_points = ?, rank_streak = 0 WHERE id = ?',
                (tier, points, int(user['id'])),
            )
            conn.commit()
        _PORTS.admin_event('admin', f'rankset {user["username"]}#{user["id"]} tier={tier} points={points}')
        payload = _PORTS.rank_system().rank_payload(tier, points)
        return {'success': True, **_PORTS.console_out(
            ('已设置：', 'ok'), (payload["label"], 'rank'),
            (f" {payload['points']}/{payload['cap']}", 'num'),
        )}
    if cmd == 'rank-streak':
        if len(parts) < 2:
            return {'success': False, 'output': _PORTS.command_error(raw, len(raw), 'account rank streak <账号> [连胜次数0-99]')}
        user = _PORTS.find_user_for_admin(parts[1])
        if not user:
            return {'success': False, 'output': '账号不存在'}
        uid = int(user['id'])
        payload = None
        with _PORTS.db_module().get_db_connection() as conn:
            if len(parts) >= 3:
                try:
                    streak = max(0, min(99, int(parts[2])))
                except (TypeError, ValueError):
                    return {'success': False, 'output': '连胜次数必须是 0-99 的整数'}
                conn.execute(
                    'UPDATE users SET rank_streak = ? WHERE id = ?',
                    (streak, uid),
                )
                conn.commit()
                _PORTS.admin_event('admin', f'rank streak set {user["username"]}#{uid} streak={streak}')
                row = conn.execute(
                    'SELECT rank_tier, rank_points, rank_streak FROM users WHERE id = ?', (uid,),
                ).fetchone()
            else:
                row = conn.execute(
                    'SELECT rank_tier, rank_points, rank_streak FROM users WHERE id = ?', (uid,),
                ).fetchone()
                streak = int(row['rank_streak'] or 0) if row is not None else 0
            if row is not None:
                payload = _PORTS.rank_system().rank_payload(
                    int(row['rank_tier'] or 1), int(row['rank_points'] or 0),
                    streak=int(row['rank_streak'] or 0),
                )
        label = payload.get('label') if isinstance(payload, dict) else None
        return {'success': True, **_PORTS.console_out(
            ('连胜次数：', 'ok'), (str(streak), 'num'),
            (label or '', 'rank'),
        )}
    return {'success': False, 'output': '未知段位命令'}


def _parse_completion_line(line: str | None) -> tuple[list[str], int, str]:
    raw = line or ''
    if raw.lstrip().startswith('/'):
        leading = len(raw) - len(raw.lstrip())
        raw = raw[:leading] + raw.lstrip()[1:].lstrip()
    try:
        parts = shlex.split(raw)
    except ValueError:
        parts = raw.split()
    trailing_space = raw.endswith(' ')
    token = '' if trailing_space else (parts[-1] if parts else '')
    position = len(parts) if trailing_space else max(0, len(parts) - 1)
    return parts, position, token


def admin_completions(line: str | None) -> list[str]:
    return _completion_values(*_parse_completion_line(line))


def _completion_values(parts: list[str], position: int, token: str) -> list[str]:
    def filtered(values, limit=40):
        needle = token.lower()
        seen = set()
        result = []
        for value in values:
            text_value = str(value or '')
            if not text_value or text_value in seen or not text_value.lower().startswith(needle):
                continue
            seen.add(text_value)
            result.append(text_value)
            if len(result) >= limit:
                break
        return result

    def visible_children(node):
        return [name for name, meta in (node.get('children', {}) or {}).items() if not meta.get('hidden')]

    def account_values(*, deleted_only: bool = False):
        if not _PORTS.db_available():
            return []
        filters = {'deleted': True} if deleted_only else {}
        try:
            rows = _PORTS.list_admin_users(query=token, sort='username', order='asc', limit=30, **filters).get('users', [])
        except Exception:
            return []
        values = []
        for user in rows:
            values.extend((user.get('player_id'), user.get('id'), user.get('username')))
        return values

    def title_values(account_token):
        if not _PORTS.db_available():
            return []
        try:
            user = _PORTS.find_user_for_admin(account_token)
            if not user:
                return []
            values = []
            for item in _PORTS.list_user_titles(user['id']):
                values.extend((item.get('id'), item.get('name')))
            return values
        except Exception:
            return []

    def title_catalog_values():
        if not _PORTS.db_available():
            return []
        try:
            values = []
            for item in _PORTS.admin_list_title_catalog(query=token, limit=40):
                values.extend((item.get('id'), item.get('name')))
            return values
        except Exception:
            return []

    def title_segment_values(account_token, title_token):
        if not _PORTS.db_available():
            return []
        try:
            user = _PORTS.find_user_for_admin(account_token)
            if not user:
                return []
            target = str(title_token or '').strip().lower()
            for item in _PORTS.list_user_titles(user['id']):
                if target not in {str(item.get('id') or '').lower(), str(item.get('name') or '').lower()}:
                    continue
                return [
                    str(segment.get('id') or '')
                    for segment in (item.get('style') or {}).get('segments') or []
                    if segment.get('id')
                ]
        except Exception:
            pass
        return []

    def online_values(include_all=False):
        values = ['all'] if include_all else []
        with _PORTS.lock():
            for sid, player in _PORTS.players().items():
                values.extend((player.get('nickname'), sid, player.get('account_player_id')))
        return values

    def room_values():
        with _PORTS.lock():
            return [str(room_id) for room_id in _PORTS.rooms()]

    def room_player_values(room_token):
        try:
            room_id = int(room_token)
        except (TypeError, ValueError):
            return []
        with _PORTS.lock():
            room = _PORTS.rooms().get(room_id)
            if not room:
                return []
            return [str(index) for index in range(len(getattr(room.engine, 'players', []) or []))]

    def report_values():
        if not _PORTS.db_available():
            return []
        try:
            rows = _PORTS.list_reports(status='all', limit=30, offset=0).get('items', [])
            return [str(row.get('id')) for row in rows if row.get('id') is not None]
        except Exception:
            return []

    def public_feedback_issue_values():
        if not _PORTS.db_available():
            return []
        try:
            page = _PORTS.public_feedback().list_public_issues(
                None,
                include_hidden=True,
                per_page=30,
            )
            return [str(item.get('id')) for item in (page.get('items') or []) if item.get('id') is not None]
        except Exception:
            return []

    def warning_values():
        if not _PORTS.db_available():
            return []
        try:
            rows = _PORTS.list_active_moderation_records(kind='warning', limit=40, offset=0).get('items', [])
            return [str(row.get('id')) for row in rows if row.get('id') is not None]
        except Exception:
            return []

    def ip_ban_values():
        if not _PORTS.db_available():
            return []
        try:
            rows = _PORTS.list_ip_bans(active_only=True, limit=40, offset=0).get('items', [])
            return [str(row.get('ip') or '') for row in rows]
        except Exception:
            return []

    def replay_values():
        if not _PORTS.db_available():
            return []
        try:
            rows = _PORTS.list_replays(limit=30, offset=0).get('items', [])
            return [
                _PORTS.format_replay_id(row.get('id'), row.get('replay_prefix'))
                for row in rows if row.get('id') is not None
            ]
        except Exception:
            return []

    def card_values():
        needle = token.lower()
        matches = []
        for card_id, card_def in _PORTS.card_defs().items():
            haystacks = (
                str(card_id).lower(),
                str(getattr(card_def, 'name_cn', '') or '').lower(),
                str(getattr(card_def, 'name_en', '') or '').lower(),
            )
            if not needle or any(needle in text_value for text_value in haystacks):
                matches.append(card_id)
        return sorted(matches)

    def status_values():
        values = set(_PORTS.admin_status_attrs()) | {'status_immune'}
        try:
            for mod in _PORTS.load_all_mods():
                for status in getattr(mod, 'custom_statuses', []) or []:
                    if not isinstance(status, dict):
                        continue
                    values.update(
                        str(status.get(key) or '').strip()
                        for key in ('id', 'name_cn')
                    )
        except Exception:
            pass
        return sorted(value for value in values if value)

    def mod_values():
        values = []
        for mod in _PORTS.sort_mods_for_display(_PORTS.load_all_mods()):
            info = getattr(mod, 'info', None)
            mod_id = str(getattr(info, 'id', '') or '').strip()
            values.append(mod_id if mod_id and ' ' not in mod_id else shlex.quote(mod.filename))
        return values

    public_roots = [name for name, meta in _PORTS.admin_command_tree().items() if not meta.get('hidden')]
    if position == 0:
        return filtered(public_roots)
    cmd = parts[0].lower() if parts else ''
    if cmd not in public_roots:
        return []

    if cmd == 'help':
        node = {'children': {name: _PORTS.admin_command_tree()[name] for name in public_roots}}
        for path_part in parts[1:position]:
            child = (node.get('children', {}) or {}).get(path_part.lower())
            if not child or child.get('hidden'):
                return []
            node = child
        return filtered(visible_children(node))

    root = _PORTS.admin_command_tree()[cmd]
    if position == 1:
        return filtered(visible_children(root))
    sub = parts[1].lower() if len(parts) > 1 else ''

    if cmd == 'minigame':
        if position == 2:
            return filtered(['state', 'score', 'record', 'reset', 'top', 'periods', 'settle'])
        if position == 3:
            return filtered(['2048', 'suika'])
        if cmd_parts_len_ok(position, 4) and parts[2] in ('record',):
            return filtered(['add', 'clear'])
        if position == 4 and parts[2] == 'top':
            return filtered(['14d', 'timed', 'all'])
        if position == 4 and parts[2] in ('state', 'score', 'reset', 'periods', 'settle', 'record'):
            return filtered(account_values())

    if cmd == 'afdian':
        if position == 2:
            return filtered(['plans', 'plan', 'sku', 'orders', 'credit', 'reconcile', 'pageurl'])
        if sub == 'plan' and position == 3:
            return filtered(['set'])
        if sub == 'sku' and position == 3:
            return filtered(['set'])

    if cmd == 'publicfeedback':
        if position == 2:
            if sub == 'list':
                return filtered(['bug', 'suggestion'])
            if sub == 'get':
                return filtered(public_feedback_issue_values())
            if sub == 'status':
                return filtered(public_feedback_issue_values())
            if sub == 'priority':
                return filtered(public_feedback_issue_values())
            if sub == 'note':
                return filtered(public_feedback_issue_values())
            if sub == 'audit':
                return filtered(public_feedback_issue_values())
            if sub == 'votes':
                return filtered(['invalid', 'restore'])
            if sub == 'hide':
                return filtered(['issue', 'comment'])
            if sub == 'oldfeedback':
                return filtered(['list'])
        if sub == 'votes':
            if position == 3:
                return filtered(public_feedback_issue_values())
            if position == 4:
                return filtered(account_values())
        if sub == 'hide' and position == 3:
            return filtered(['issue', 'comment'])
        if sub in ('status', 'priority', 'note', 'audit') and position == 3:
            return filtered(public_feedback_issue_values())
        if sub == 'list' and position == 3:
            return filtered(['all', 'new', 'needs_info', 'confirmed', 'in_progress', 'fixed', 'duplicate', 'unreproducible', 'by_design', 'invalid', 'under_review', 'accepted', 'partially_accepted', 'planned', 'rejected'])

    if cmd == 'player' and position == 2:
        values = online_values(include_all=sub == 'afkcheck')
        if sub == 'get':
            values.extend(account_values())
        return filtered(values)

    if cmd == 'account':
        if sub == 'restore' and position == 2:
            return filtered(account_values(deleted_only=True))
        if sub == 'list' and position == 2:
            return filtered(account_values())
        if sub == 'achievement':
            if position == 2:
                return filtered(['list', 'grant'])
            if position == 3:
                return filtered(account_values())
            if position == 4 and len(parts) > 2 and parts[2].lower() == 'grant':
                return filtered([item.get('id') for item in _PORTS.list_achievement_definitions()])
        if sub == 'rating':
            if position == 2:
                return filtered(['info', 'set', 'add', 'snapshot'])
            if position == 3:
                return filtered(account_values())
            if position == 4 and len(parts) > 2 and parts[2].lower() in ('set', 'add'):
                return filtered(['season', 'total', 'both'])
        if sub == 'rank':
            if position == 2:
                return filtered(['info', 'set', 'streak', 'reset', 'list', 'find', 'history', 'settle', 'next'])
            action = parts[2].lower() if len(parts) > 2 else ''
            if action in ('info', 'set', 'reset', 'history') and position == 3:
                return filtered(account_values())
            if action == 'set' and position == 4:
                return filtered([str(tier) for tier in range(1, 45)])
            if action == 'set' and position == 5:
                return filtered(['0'])
            if action == 'list' and position == 3:
                return filtered(['5', '10', '20', '50'])
            if action == 'history' and position == 4:
                return filtered(['6', '12', '24'])
        if sub == 'rankmod':
            if position == 2:
                return filtered(['global', 'player', 'view'])
            action = parts[2].lower() if len(parts) > 2 else ''
            if action == 'global' and position == 3:
                return filtered(['clear'])
            if action == 'player' and position == 3:
                return filtered(account_values())
            if action == 'player' and position == 4:
                return filtered(['clear'])
            if action == 'view' and position == 3:
                return filtered(account_values())
        if sub == 'reputation':
            if position == 2:
                return filtered(['info', 'ledger', 'add', 'set', 'recover'])
            if position == 3:
                values = account_values()
                if parts[2].lower() == 'recover':
                    values.insert(0, 'all')
                return filtered(values)
            if position == 4 and len(parts) > 2 and parts[2].lower() == 'recover':
                return filtered(['preview', 'confirm'])
        if sub == 'dew':
            if position == 2:
                return filtered(['get', 'getgolden', 'add', 'addgolden', 'addpaid', 'spend', 'tx', 'txgolden'])
            if position == 3:
                return filtered(account_values())
        if sub == 'identity':
            if position == 2:
                return filtered(['list', 'get', 'set', 'clear'])
            if position == 3 and len(parts) > 2 and parts[2].lower() != 'list':
                return filtered(account_values())
            if position == 4 and len(parts) > 2 and parts[2].lower() == 'set':
                return filtered(['admin', 'staff', 'contributor', 'sponsor'])
        if sub == 'title':
            if position == 2:
                return filtered(['list', 'grant', 'remove', 'equip', 'namecolor', 'catalog', 'preview'])
            action = parts[2].lower() if len(parts) > 2 else ''
            if action == 'catalog':
                if position == 3:
                    return filtered(['list', 'style'])
                catalog_action = parts[3].lower() if len(parts) > 3 else ''
                if catalog_action == 'style' and position == 4:
                    return filtered(title_catalog_values())
                if catalog_action == 'style' and position == 5:
                    return filtered([
                        '{color:#FF0000}称号{/}',
                        '{gradient:90deg,#FF0000>#0000FF}称号{/}',
                        '{rainbow}称号{/}',
                        '{theme:light=#FFFFFF;dark=#000000}称号{/}',
                    ])
                return []
            if action == 'preview':
                if position == 3:
                    return filtered([
                        '{color:#FF0000}称号{/}',
                        '{gradient:90deg,#FF0000>#0000FF}称号{/}',
                        '{rainbow}称号{/}',
                        '{theme:light=#FFFFFF;dark=#000000}称号{/}',
                    ])
                return []
            if position == 3:
                return filtered(account_values())
            account_token = parts[3] if len(parts) > 3 else ''
            if action == 'remove' and position == 4:
                return filtered(title_values(account_token))
            if action == 'equip' and position == 4:
                return filtered(['none', *title_values(account_token)])
            if action == 'namecolor' and position == 4:
                return filtered(['none', *title_values(account_token)])
            if action == 'namecolor' and position == 5:
                return filtered(title_segment_values(account_token, parts[4] if len(parts) > 4 else ''))
            if action == 'grant' and position == 5:
                title_name = str(parts[4] if len(parts) > 4 else '称号')
                return filtered([
                    *_PORTS.title_color_tokens(),
                    '#2F80C8',
                    'RGB(47,128,200)',
                    'HSV(207,77,78)',
                    f'{{color:#FF0000}}{title_name}{{/}}',
                    f'{{gradient:90deg,#FF0000>#0000FF}}{title_name}{{/}}',
                    f'{{rainbow}}{title_name}{{/}}',
                    f'{{theme:light=#FFFFFF;dark=#000000}}{title_name}{{/}}',
                ])
            if action == 'grant' and position >= 6:
                return filtered(['id=', 'count=', 'equip=true', 'equip=false'])
        if sub in ('get', 'username', 'password', 'ban', 'unban') and position == 2:
            return filtered(account_values())

    if cmd == 'story':
        domain = sub
        domain_node = (root.get('children', {}) or {}).get(domain) or {}
        if position == 2:
            return filtered(visible_children(domain_node))
        action = parts[2].lower() if len(parts) > 2 else ''
        if domain == 'content':
            if action == 'list' and position == 3:
                return filtered(['card', 'relic', 'book', 'character', 'biome', 'difficulty', 'enemy', 'blessing'])
            if action == 'list' and position == 4 and len(parts) > 3:
                return _PORTS.story_admin_content_values(parts[3], token)[:40]
            return []
        if domain == 'audit':
            if action == 'list' and position == 3:
                return filtered(account_values())
            if action == 'undo' and position >= 4:
                return filtered(['preview', 'confirm='])
            return []
        if domain == 'coop':
            if position == 3:
                return filtered(account_values())
            if position >= 4:
                return filtered(['run=', 'full'])
            return []
        if position == 3:
            return filtered(account_values())
        if domain == 'run':
            if action == 'recover' and position == 4:
                return filtered(['latest', 'floor'])
            if action == 'create' and position >= 4:
                return filtered(['character=common_flower', 'character=mage', 'seed=', 'preview', 'confirm='])
            if action in {'repair', 'recover', 'abandon'} and position >= 4:
                return filtered(['run=', 'preview', 'confirm='])
            if action in {'get', 'actions', 'validate', 'list'} and position >= 4:
                return filtered(['run=', 'full', 'all'])
        if domain == 'resource':
            if action in {'set', 'add'} and position == 4:
                return filtered(['health', 'max_health', 'elixir', 'max_elixir', 'magic', 'max_magic', 'gold'])
            if action in {'set', 'add'} and position >= 6:
                return filtered(['preview', 'confirm='])
        if domain == 'card':
            if action == 'add' and position == 4:
                return _PORTS.story_admin_content_values('card', token)[:40]
            if action == 'replace' and position == 5:
                return _PORTS.story_admin_content_values('card', token)[:40]
            if action in {'add', 'remove', 'upgrade', 'replace'} and position >= 5:
                return filtered(['count=1', 'count=all', 'upgraded=true', 'upgraded=false', 'preview', 'confirm='])
        if domain in {'relic', 'talent'}:
            if action in {'add', 'remove'} and position == 4:
                return _PORTS.story_admin_content_values('relic', token)[:40]
            if action in {'add', 'remove'} and position >= 5:
                return filtered(['count=1', 'preview', 'confirm='])
        if domain == 'book':
            if action == 'add' and position == 4:
                return _PORTS.story_admin_content_values('book', token)[:40]
            if action in {'add', 'remove'} and position >= 5:
                return filtered(['count=1', 'preview', 'confirm='])
        if domain == 'jump':
            if position == 4:
                if action == 'stage':
                    return filtered(['1', '2', '3'])
                if action == 'floor':
                    return filtered([str(value) for value in range(1, 18)])
            if position >= 5:
                return filtered(['stage=1', 'stage=2', 'stage=3', 'floor=', 'biome=garden', 'biome=desert', 'biome=ocean', 'biome=jungle', 'biome=factory', 'node=0', 'preview', 'confirm='])
        if domain == 'save':
            if action in {'create', 'load', 'delete', 'copy'} and position >= 4:
                return filtered(['run=', 'preview', 'confirm='])
            if action in {'list', 'get'} and position >= 4:
                return filtered(['run=', 'full'])
        if domain == 'progress':
            if action in {'set', 'add'} and position == 4:
                return _PORTS.story_admin_content_values('character', token)[:40]
            if action in {'set', 'add'} and position == 5:
                return filtered(['easy', 'normal', 'hard', 'lunatic'])
            if action in {'set', 'add'} and position == 6:
                return filtered(['standard', 'boss_rush'])
            if action in {'set', 'add'} and position >= 8:
                return filtered(['preview', 'confirm='])
        if domain == 'discovery':
            if action in {'add', 'remove'} and position == 4:
                return filtered(['card', 'relic', 'blessing', 'enemy', 'enchantment_book', 'term'])
            if action in {'add', 'remove'} and position == 5 and len(parts) > 4:
                return _PORTS.story_admin_content_values(parts[4], token)[:40]
            if action == 'grant-all' and position >= 4:
                return filtered(['preview', 'confirm='])
            if action in {'add', 'remove', 'read'} and position >= 5:
                return filtered(['variant=base', 'variant=upgraded', 'preview', 'confirm='])

    if cmd == 'replay':
        if sub == 'list' and position >= 2:
            return filtered(['player=', 'mode=1v1', 'mode=2v2', 'mode=urf', 'mode=random_deck', 'limit=30', 'limit=100'])
        if sub in ('get', 'open', 'export', 'hold', 'release') and position == 2:
            return filtered(replay_values())

    if cmd == 'game':
        room_subcommands = ('info', 'log', 'chat', 'state')
        if sub in room_subcommands and position == 2:
            return filtered(room_values())
        if sub == 'action':
            if position == 2:
                return filtered(['skip', 'end', 'draftfill'])
            if position == 3:
                return filtered(room_values())
            if position == 4 and len(parts) > 2 and parts[2].lower() == 'end':
                return filtered(['0', '1', 'draw'])
        if sub == 'pending':
            if position == 2:
                return filtered(['get'])
            if position == 3:
                return filtered(room_values())
        if sub == 'player':
            if position == 2:
                return filtered(room_values())
            if position == 3 and len(parts) > 2:
                return filtered(room_player_values(parts[2]))
            if position == 4:
                return filtered(['info', 'resource', 'status', 'card'])
            domain = parts[4].lower() if len(parts) > 4 else ''
            if domain == 'resource':
                if position == 5:
                    return filtered(['set', 'add'])
                if position == 6:
                    return filtered(['h', 'maxh', 'e', 'maxe', 'm', 'maxm', 'armor'])
            if domain == 'status':
                if position == 5:
                    return filtered(['list', 'get', 'set', 'add', 'remove', 'clear'])
                if position == 6:
                    return filtered(status_values())
            if domain == 'card':
                action = parts[5].lower() if len(parts) > 5 else ''
                if position == 5:
                    return filtered(['list', 'add', 'remove'])
                if action == 'list' and position == 6:
                    return filtered(['hand', 'deck', 'discard', 'exile', 'equipment', 'all'])
                if action == 'add' and position == 6:
                    return card_values()[:40]
                if action == 'add' and position >= 7:
                    return filtered(['count=', 'tags=', 'fusion=', 'fission='])
                if action == 'remove' and position == 6:
                    return filtered(['hand', 'deck', 'discard', 'exile', 'equipment', 'all'])
                if action == 'remove' and position == 7:
                    special = filtered(['all', 'instance=', 'index=', '#0'])
                    return (special + card_values())[:40]

    if cmd == 'lobby' and sub == 'chat' and position == 2:
        return filtered(['50', '100', '300'])
    if cmd == 'content':
        if sub in ('disable', 'enable'):
            if position == 2:
                return filtered(['card', 'mod'])
            if position == 3 and len(parts) > 2:
                return card_values()[:40] if parts[2].lower() == 'card' else filtered(mod_values())
            if position >= 4:
                values = ['mode=all', 'mode=1v1', 'mode=2v2', 'mode=solo', 'mode=tutorial']
                if sub == 'disable':
                    values += ['duration=30m', 'duration=2h', 'duration=1d', 'duration=7d', 'duration=permanent', 'reason=', 'force']
                else:
                    values += ['mode=all-scopes']
                return filtered(values)
        if sub == 'disabled':
            if position == 2:
                return filtered(['list', 'show', 'edit'])
            action = parts[2].lower() if len(parts) > 2 else ''
            if action == 'list':
                if position == 3:
                    return filtered(['all', 'card', 'mod'])
                if position == 4:
                    return filtered(['active', 'all'])
            if action in ('show', 'edit'):
                if position == 3:
                    return filtered(['card', 'mod'])
                if position == 4 and len(parts) > 3:
                    return card_values()[:40] if parts[3].lower() == 'card' else filtered(mod_values())
                if action == 'edit' and position >= 5:
                    return filtered(['from=all', 'from=1v1', 'from=2v2', 'mode=all', 'mode=1v1', 'mode=2v2', 'mode=solo', 'duration=30m', 'duration=2h', 'duration=1d', 'duration=7d', 'duration=permanent', 'reason='])
    if cmd == 'moderation':
        if sub == 'mute' and position == 2:
            return filtered(online_values())
        if sub in ('ban', 'unban') and position == 2:
            return filtered(account_values())
        if sub == 'ip':
            if position == 2:
                return filtered(['list', 'ban', 'unban'])
            if position == 3 and len(parts) > 2 and parts[2].lower() == 'list':
                return filtered(['all'])
            if position == 3 and len(parts) > 2 and parts[2].lower() == 'unban':
                return filtered(ip_ban_values())
        if sub == 'warning':
            if position == 2:
                return filtered(['list', 'edit', 'end'])
            if position == 3 and len(parts) > 2 and parts[2].lower() in ('edit', 'end'):
                return filtered(warning_values())
            if position == 3 and len(parts) > 2 and parts[2].lower() == 'list':
                return filtered(['20', '50', '100'])
            if position == 4 and len(parts) > 2 and parts[2].lower() == 'edit':
                return filtered(['600', '3600', '86400', '604800'])
        if sub == 'report':
            if position == 2:
                return filtered(['list', 'get', 'resolve'])
            if position == 3 and len(parts) > 2 and parts[2].lower() == 'list':
                return filtered(['pending', 'accepted', 'rejected', 'abusive', 'all'])
            if position == 3 and len(parts) > 2 and parts[2].lower() in ('get', 'resolve'):
                return filtered(report_values())
            if position == 4 and len(parts) > 2 and parts[2].lower() == 'resolve':
                return filtered(['accept', 'reject', 'abusive'])
            if position >= 5 and len(parts) > 2 and parts[2].lower() == 'resolve':
                return filtered([
                    'target=none', 'target=warn', 'target=mute', 'target=ban', 'target=invalidate_match',
                    'reporter=none', 'reporter=warn', 'reporter=mute', 'reporter=ban',
                    'duration=3600', 'duration=86400', 'duration=604800', 'note=',
                ])
    if cmd == 'server':
        if sub == 'drain' and position == 2:
            return filtered(['status', 'on', 'off'])
        if sub == 'pull' and position == 2:
            return filtered(['confirm'])
        if sub in ('logs', 'suspicious') and position == 2:
            return filtered(['20', '50', '100'])
        if sub == 'mod':
            if position == 2:
                return filtered(['list', 'loadout'])
            if position == 3 and len(parts) > 2 and parts[2].lower() == 'loadout':
                return filtered([*room_values(), *online_values()])
        if sub == 'diagnose':
            if position == 2:
                return filtered(['server', 'room', 'player', 'stuck'])
            if position == 3 and len(parts) > 2:
                action = parts[2].lower()
                if action == 'room':
                    return filtered(room_values())
                if action == 'player':
                    return filtered([*online_values(), *account_values()])
    if cmd == 'data':
        if sub in ('draftstats', 'openingstats') and position == 2:
            return filtered(['1v1', '2v2'])
        if sub == 'draftwins' and position == 2:
            return filtered(['confirm'])
        if sub == 'storage':
            if position == 2:
                return filtered(['cleanup-old', 'cleanup-orphans', 'vacuum', 'community-list', 'community-delete'])
            if position == 3:
                storage_action = len(parts) > 2 and parts[2].lower()
                if storage_action == 'vacuum':
                    return filtered(['confirm'])
                if storage_action == 'community-list':
                    return filtered(['community/', 'community/trash/'])
                return filtered(['preview', 'confirm']) if storage_action != 'community-delete' else []
            if position == 4 and len(parts) > 2 and parts[2].lower() == 'community-delete':
                return filtered(['confirm'])
        if sub == 'signinmod' and position == 2:
            return filtered(['set', 'reset'])
        if sub == 'dewmod' and position == 2:
            return filtered(['set', 'reset'])
        if sub in ('rebuildstats', 'dewbackfill', 'achievementbackfill', 'cardsbackfill') and position == 2:
            return filtered(['preview', 'confirm'] if sub != 'rebuildstats' else ['confirm'])
        if sub == 'cardsbackfill' and position == 3:
            return filtered(['all', *account_values()])
        if sub == 'rating':
            if position == 2:
                return filtered(['season', 'list', 'rebuild'])
            if position == 3 and len(parts) > 2 and parts[2].lower() == 'list':
                return filtered(['season', 'total'])
            if position == 3 and len(parts) > 2 and parts[2].lower() == 'rebuild':
                return filtered(['preview', 'confirm'])
    return []


def _deleted_account_tokens(values: list[str]) -> set[str]:
    """返回补全值里属于已注销账号的令牌集合（一次查询，供下拉详情标记）。"""
    if not _PORTS.db_available() or not values:
        return set()
    tokens = {str(value or '') for value in values if str(value or '').strip()}
    if not tokens:
        return set()
    try:
        with _PORTS.get_db_connection() as conn:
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


def admin_console_completion_items(line: str | None) -> list[dict[str, str]]:
    parts, position, token = _parse_completion_line(line)
    values = _completion_values(parts, position, token)
    deleted_tokens = _deleted_account_tokens(values)
    node = {'children': {
        name: meta for name, meta in _PORTS.admin_command_tree().items()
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
        elif _PORTS.db_module().PLAYER_ID_RE.fullmatch(text_value.upper()):
            detail = '已注销账号' if text_value in deleted_tokens else '玩家ID'
            kind = 'player'
        else:
            detail = '已注销账号' if text_value in deleted_tokens else ''
            kind = 'value'
        items.append({'value': text_value, 'detail': detail, 'kind': kind})
    return items


def install_admin_console_aux(
    ports: AdminConsoleAuxPorts,
) -> None:
    """注入宿主能力端口；由 app.py 在原定义位置调用一次。"""
    global _PORTS
    _PORTS = ports
