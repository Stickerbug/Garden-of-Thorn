"""Application dispatch for the existing internal admin-console replay commands."""

from __future__ import annotations

from collections.abc import Callable, Sequence
from dataclasses import dataclass
from typing import Literal, Protocol, TypedDict, cast


class _ConsoleResult(TypedDict):
    success: bool
    output: str


class _ReplayListOptions(TypedDict):
    player: str
    mode: str
    limit: int


class _ReplayRow(TypedDict, total=False):
    id: int | str | None
    replay_prefix: str | None
    mode: str | None
    players: Sequence[str] | None
    player_names: Sequence[str] | None
    created_at: str | None


class _ReplayList(TypedDict, total=False):
    items: Sequence[_ReplayRow] | None
    has_more: bool


class _ReplayHold(TypedDict, total=False):
    expires_at: str | None
    reason: str | None


class _ReplayDetail(_ReplayRow, total=False):
    match_id: int | None
    player_ids: Sequence[int | str | None] | None
    hold: _ReplayHold | None
    result: str | None
    winner_name: str | None
    round_num: int | None
    duration_ms: int | str | None
    mod_source: str | None
    community_mod_name: str | None
    replay_size: int | None


class _ReplayExport(TypedDict, total=False):
    replay_ref: str | None
    path: str
    bytes: int
    sha256: str | None


class _ListReplays(Protocol):
    def __call__(self, *, limit: int, offset: int, mode: str, player: str) -> _ReplayList: ...


class _HoldReplay(Protocol):
    def __call__(
        self, replay_id: int, /, *, days: int | None, reason: str, created_by: str,
    ) -> _ReplayHold | None: ...


@dataclass(frozen=True)
class AdminReplayPorts:
    """Resolve each live host dependency only at its original use site."""

    db_available: Callable[[], bool]
    db_init_error: Callable[[], str]
    command_error: Callable[[], Callable[[str, int, str], str]]
    list_replays: Callable[[], _ListReplays]
    normalize_replay_id: Callable[[], Callable[[str], int]]
    get_replay_admin_detail: Callable[[], Callable[[int], _ReplayDetail | None]]
    format_replay_id: Callable[[], Callable[[int | str | None, str | None], str]]
    default_export_dir: Callable[[], str]
    configured_export_dir: Callable[[], str | None]
    export_replay_json_file: Callable[[], Callable[[int, str], _ReplayExport | None]]
    admin_event: Callable[[], Callable[[str, str], None]]
    release_replay_hold: Callable[[], Callable[[int], bool]]
    hold_replay: Callable[[], _HoldReplay]


def _format_replay_admin_detail(item: _ReplayDetail | None, ports: AdminReplayPorts) -> str:
    if not item:
        return '回放不存在或已被清理。'
    players = list(item.get('players') or [])
    player_ids = list(item.get('player_ids') or [])
    participants = []
    for index, name in enumerate(players):
        uid = player_ids[index] if index < len(player_ids) else None
        participants.append(f'{name} (uid={uid})' if uid not in (None, '') else str(name))
    hold = item.get('hold') or {}
    hold_text = '无'
    if hold:
        hold_text = hold.get('expires_at') or '永久'
        if hold.get('reason'):
            hold_text += f"，原因={hold.get('reason')}"
    return '\n'.join([
        f"{ports.format_replay_id()(item.get('id'), item.get('replay_prefix'))} | match={item.get('match_id')} | {item.get('mode') or '-'} | {item.get('created_at') or '-'}",
        f"玩家：{' / '.join(participants) or '-'}",
        f"结果：{item.get('result') or '-'} | 胜者={item.get('winner_name') or '-'} | 回合={item.get('round_num') or 0} | 时长={int(item.get('duration_ms') or 0) / 1000:.1f}s",
        f"模组：{item.get('mod_source') or 'official'} {item.get('community_mod_name') or ''}".rstrip(),
        f"大小：{item.get('replay_size') or 0} bytes | 保留：{hold_text}",
    ])


def execute_admin_replay_command(
    cmd: str,
    parts: Sequence[str],
    raw: str,
    *,
    actor: object,
    ports: AdminReplayPorts,
) -> _ConsoleResult | None:
    """Handle an already translated internal command, or leave dispatch to its caller."""
    if cmd == 'replaylist':
        if not ports.db_available():
            return {'success': False, 'output': f'数据库不可用：{ports.db_init_error() or "-"}'}
        options: _ReplayListOptions = {'player': '', 'mode': '', 'limit': 30}
        for token in parts[1:]:
            key, sep, value = str(token).partition('=')
            if not sep or key.lower() not in options:
                return {
                    'success': False,
                    'output': ports.command_error()(raw, len(raw), 'replay list [player=玩家] [mode=模式] [limit=数量]'),
                }
            if key.lower() == 'limit':
                try:
                    options['limit'] = max(1, min(int(value), 100))
                except (TypeError, ValueError):
                    return {'success': False, 'output': 'limit 必须是1-100的整数。'}
            else:
                options[cast(Literal['player', 'mode'], key.lower())] = value.strip()
        data = ports.list_replays()(
            limit=options['limit'],
            offset=0,
            mode=options['mode'],
            player=options['player'],
        )
        rows = data.get('items') or []
        if not rows:
            return {'success': True, 'output': '没有匹配的回放。'}
        lines = [f"回放：{len(rows)} 条{'，还有更多' if data.get('has_more') else ''}"]
        for item in rows:
            players_text = ' / '.join(item.get('players') or item.get('player_names') or [])
            lines.append(
                f"{ports.format_replay_id()(item.get('id'), item.get('replay_prefix'))}  {item.get('mode') or '-'}  "
                f"{players_text or '-'}  {item.get('created_at') or '-'}"
            )
        return {'success': True, 'output': '\n'.join(lines)}
    if cmd in ('replayget', 'replayopen', 'replayexport', 'replayhold', 'replayrelease'):
        usage = {
            'replayget': 'replay get <R-回放ID>',
            'replayopen': 'replay open <R-回放ID>',
            'replayexport': 'replay export <R-回放ID>',
            'replayhold': 'replay hold <R-回放ID> [天数|permanent] [原因]',
            'replayrelease': 'replay release <R-回放ID>',
        }[cmd]
        if len(parts) < 2:
            return {'success': False, 'output': ports.command_error()(raw, len(raw), usage)}
        try:
            replay_id = ports.normalize_replay_id()(parts[1])
        except ValueError as exc:
            return {'success': False, 'output': str(exc)}
        detail = ports.get_replay_admin_detail()(replay_id)
        if not detail:
            return {'success': False, 'output': '回放不存在或已被清理。'}
        if cmd == 'replayget':
            return {'success': True, 'output': _format_replay_admin_detail(detail, ports)}
        replay_ref = ports.format_replay_id()(replay_id, detail.get('replay_prefix'))
        if cmd == 'replayopen':
            output = _format_replay_admin_detail(detail, ports)
            output += f'\n摘要接口：/api/replays/{replay_ref}?admin=1'
            output += f'\n时间线接口：/api/replays/{replay_ref}/timeline?admin=1'
            return {'success': True, 'output': output}
        actor = str(actor or 'adminconsole')
        if cmd == 'replayexport':
            default_dir = ports.default_export_dir()
            result = ports.export_replay_json_file()(replay_id, ports.configured_export_dir() or default_dir)
            ports.admin_event()('admin', f'replay {replay_id} exported path={result.get("path") if result else "-"}')
            return {
                'success': bool(result),
                'output': (
                    f"已导出 {result.get('replay_ref') or replay_ref}\n{result.get('path')}\n"
                    f"{result.get('bytes')} bytes | sha256={result.get('sha256')}"
                ) if result else '回放导出失败。',
            }
        if cmd == 'replayrelease':
            released = ports.release_replay_hold()(replay_id)
            ports.admin_event()('admin', f'replay {replay_id} hold released={released}')
            return {'success': True, 'output': f'{replay_ref} ' + ('已解除保留。' if released else '原本没有保留记录。')}
        duration = str(parts[2] if len(parts) >= 3 else '180').strip().lower()
        if duration in ('permanent', 'forever', '永久'):
            days = None
        else:
            duration = duration[:-1] if duration.endswith('d') else duration
            try:
                days = max(1, min(int(duration), 3650))
            except ValueError:
                return {'success': False, 'output': '保留期限应为天数或 permanent。'}
        reason = ' '.join(parts[3:]).strip() or '管理员保留'
        hold = ports.hold_replay()(replay_id, days=days, reason=reason, created_by=actor)
        ports.admin_event()('admin', f'replay {replay_id} held until={(hold or {}).get("expires_at") or "permanent"}')
        return {
            'success': bool(hold),
            'output': f"已保留 {replay_ref} 至 {(hold or {}).get('expires_at') or '永久'}。",
        }
    return None
