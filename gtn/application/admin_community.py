"""Application dispatch for the existing internal admin-console community commands."""

from __future__ import annotations

from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass
from typing import TYPE_CHECKING, Any, Literal, Protocol, TypedDict

if TYPE_CHECKING:
    from sqlite3 import OperationalError

    from .community_ops import CommunityOpsError


class _ConsoleActor(TypedDict):
    user_id: None
    username: str
    role_type: Literal['adminconsole']


class _ConsoleResult(TypedDict):
    success: bool
    output: str


_Item = Mapping[str, object]
_MutateItem = Callable[[_ConsoleActor, str, str], tuple[_Item, bool]]


class _Workspace(TypedDict, total=False):
    announcements: Sequence[_Item] | None
    polls: Sequence[_Item] | None
    changelog_drafts: Sequence[_Item] | None


class _ListWorkspace(Protocol):
    def __call__(self, *, audit_limit: int) -> _Workspace: ...


class _CreateAnnouncement(Protocol):
    def __call__(
        self,
        actor: _ConsoleActor,
        /,
        *,
        title: str,
        body: str,
        starts_at: str | None,
        ends_at: str | None,
        pinned: bool,
        publish: bool,
        changelog_draft: bool,
    ) -> _Item: ...


class _CreatePoll(Protocol):
    def __call__(
        self,
        actor: _ConsoleActor,
        /,
        *,
        question: str,
        options: list[str],
        starts_at: str | None,
        ends_at: str | None,
        reminder_hours: int | str,
        publish: bool,
    ) -> _Item: ...


@dataclass(frozen=True)
class AdminCommunityPorts:
    """Resolve each live host dependency only at its original use site."""

    db_available: Callable[[], bool]
    db_init_error: Callable[[], str]
    command_error: Callable[[], Callable[[str, int, str], str]]
    community_ops_error: Callable[[], type[CommunityOpsError]]
    sqlite_operational_error: Callable[[], type[OperationalError]]
    list_community_ops_workspace: Callable[[], _ListWorkspace]
    create_community_announcement: Callable[[], _CreateAnnouncement]
    mutate_community_announcement: Callable[[], _MutateItem]
    create_community_poll: Callable[[], _CreatePoll]
    mutate_community_poll: Callable[[], _MutateItem]


def execute_admin_community_command(
    cmd: str,
    parts: Sequence[str],
    raw: str,
    *,
    actor: object,
    ports: AdminCommunityPorts,
) -> _ConsoleResult | None:
    """Handle an already translated internal command, or leave dispatch to its caller."""
    if cmd in {
        'community-list',
        'community-announcement-create',
        'community-announcement-action',
        'community-poll-create',
        'community-poll-action',
    }:
        if not ports.db_available():
            return {'success': False, 'output': f'数据库不可用：{ports.db_init_error() or "-"}'}
        console_actor: _ConsoleActor = {
            'user_id': None,
            'username': str(actor or 'adminconsole')[:80] or 'adminconsole',
            'role_type': 'adminconsole',
        }
        try:
            if cmd == 'community-list':
                workspace = ports.list_community_ops_workspace()(audit_limit=20)
                lines = [
                    f"公告 {len(workspace.get('announcements') or [])} 条｜投票 {len(workspace.get('polls') or [])} 条｜更新日志草稿 {len(workspace.get('changelog_drafts') or [])} 条",
                    '',
                    '近期公告：',
                ]
                announcements = (workspace.get('announcements') or [])[:10]
                lines.extend(
                    f"  #{item.get('id')} [{item.get('state')}] {'[置顶] ' if item.get('pinned') else ''}{item.get('title')}"
                    for item in announcements
                )
                if not announcements:
                    lines.append('  （无）')
                lines.extend(['', '近期投票：'])
                polls = (workspace.get('polls') or [])[:10]
                lines.extend(
                    f"  #{item.get('id')} [{item.get('effective_state')}] {item.get('question')}｜{item.get('total_votes', 0)} 票"
                    for item in polls
                )
                if not polls:
                    lines.append('  （无）')
                return {'success': True, 'output': '\n'.join(lines)}

            if cmd == 'community-announcement-create':
                if len(parts) < 3:
                    return {
                        'success': False,
                        'output': ports.command_error()(raw, len(raw), 'community announcement create <标题> <正文> [publish] [pin] [changelog] [start=ISO] [end=ISO]'),
                    }
                flags: dict[str, Any] = {'publish': False, 'pin': False, 'changelog': False, 'start': None, 'end': None}
                for token in parts[3:]:
                    key, separator, value = str(token).partition('=')
                    key = key.lower()
                    if separator and key in {'start', 'end'}:
                        flags[key] = value
                    elif not separator and key in {'publish', 'pin', 'changelog'}:
                        flags[key] = True
                    else:
                        raise ports.community_ops_error()('INVALID_REQUEST', f'未知公告参数：{token}')
                item = ports.create_community_announcement()(
                    console_actor,
                    title=parts[1],
                    body=parts[2],
                    starts_at=flags['start'],
                    ends_at=flags['end'],
                    pinned=flags['pin'],
                    publish=flags['publish'],
                    changelog_draft=flags['changelog'],
                )
                return {
                    'success': True,
                    'output': f"公告 #{item.get('id')} 已创建，状态={item.get('state')}，开始={item.get('starts_at')}。",
                }

            if cmd == 'community-announcement-action':
                if len(parts) != 3:
                    return {
                        'success': False,
                        'output': ports.command_error()(raw, len(raw), 'community announcement <publish|retract|pin|unpin> <ID>'),
                    }
                item, duplicate = ports.mutate_community_announcement()(
                    console_actor,
                    parts[2],
                    parts[1],
                )
                return {
                    'success': True,
                    'output': f"公告 #{item.get('id')} 已{parts[1]}{'（状态未变化）' if duplicate else ''}。",
                }

            if cmd == 'community-poll-create':
                if len(parts) < 5:
                    return {
                        'success': False,
                        'output': ports.command_error()(raw, len(raw), 'community poll create <问题> <选项1> <选项2> [...] end=ISO [start=ISO] [reminder=24] [publish]'),
                    }
                options = []
                flags = {'publish': False, 'start': None, 'end': None, 'reminder': 24}
                for token in parts[2:]:
                    key, separator, value = str(token).partition('=')
                    key = key.lower()
                    if separator and key in {'start', 'end', 'reminder'}:
                        flags[key] = value
                    elif not separator and key == 'publish':
                        flags['publish'] = True
                    elif separator:
                        raise ports.community_ops_error()('INVALID_REQUEST', f'未知投票参数：{token}')
                    else:
                        options.append(token)
                item = ports.create_community_poll()(
                    console_actor,
                    question=parts[1],
                    options=options,
                    starts_at=flags['start'],
                    ends_at=flags['end'],
                    reminder_hours=flags['reminder'],
                    publish=flags['publish'],
                )
                return {
                    'success': True,
                    'output': f"投票 #{item.get('id')} 已创建，状态={item.get('state')}，截止={item.get('ends_at')}。",
                }

            if len(parts) != 3:
                return {
                    'success': False,
                    'output': ports.command_error()(raw, len(raw), 'community poll <publish|close|retract> <ID>'),
                }
            item, duplicate = ports.mutate_community_poll()(
                console_actor,
                parts[2],
                parts[1],
            )
            return {
                'success': True,
                'output': f"投票 #{item.get('id')} 已{parts[1]}{'（状态未变化）' if duplicate else ''}。",
            }
        except ports.community_ops_error() as exc:
            return {'success': False, 'output': exc.message}
        except ports.sqlite_operational_error() as exc:
            if 'locked' in str(exc).lower() or 'busy' in str(exc).lower():
                return {'success': False, 'output': '社区运营数据库暂时繁忙，请稍后再试。'}
            raise
    return None
