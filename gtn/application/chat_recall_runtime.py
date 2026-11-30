"""Chat recall policy, persistence orchestration, history mutation, and audience notices.

The application owner borrows live resources from the host; it owns no cache,
lock, Socket.IO server, or database connection and does not register handlers.
"""

from __future__ import annotations

from collections.abc import Callable, Iterable, Mapping
from contextlib import AbstractContextManager
from dataclasses import dataclass
from typing import Any, Protocol, TypedDict


# Legacy account, presence, and repository rows carry more fields than recall uses.
_Row = Mapping[str, Any]


class _Actor(TypedDict):
    user_id: int
    name: str
    role: str


class _Notice(TypedDict):
    type: str
    scope: str
    room_id: str
    message_ids: list[int]
    actor_name: str
    actor_role: str
    target_name: str
    target_role: str
    self_recall: bool
    count: int
    ts: float


class _Room(Protocol):
    chat_history: Iterable[object]
    player_sids: Iterable[str]
    spectators: Iterable[str]


class _RoleLookup(Protocol):
    def __call__(self, user_id: int | str, fallback: _Row | None = None, /) -> str: ...


class _RecallUpdate(Protocol):
    def __call__(self, message_id: object, /, *, actor_user_id: int, actor_name: str) -> _Row | None: ...


class _Emit(Protocol):
    def __call__(self, event: str, notice: _Notice, /, *, room: str) -> None: ...


@dataclass(frozen=True)
class ChatRecallPorts:
    """Resolve current host resources and callable bindings where they are used."""

    players: Callable[[], Mapping[str, _Row]]
    rooms: Callable[[], Mapping[int, _Room]]
    current_account_user: Callable[[], Callable[[], _Row | None]]
    role_for_account: Callable[[], _RoleLookup]
    special_account_profile: Callable[[], Callable[[str | None], _Row | None]]
    now: Callable[[], float]
    recall_window_seconds: Callable[[], float]
    lock: Callable[[], AbstractContextManager[object]]
    lobby_cache_locked: Callable[[], Callable[[bool], Iterable[object]]]
    emit: Callable[[], _Emit]
    story_lobby_room: Callable[[], Callable[[bool], str]]
    admin_event: Callable[[], Callable[[str, str], object]]
    message_info: Callable[[], Callable[[object], _Row | None]]
    recall_message: Callable[[], _RecallUpdate]


class ChatRecallRuntime:
    """Apply the existing recall operation with the host's current dependencies."""

    def __init__(self, ports: ChatRecallPorts) -> None:
        self._ports = ports

    def _chat_recall_actor(self, sid):
        """撤回发起者身份；未登录返回 None。玩家只能撤回自己的消息。"""
        player = self._ports.players().get(sid) or {}
        user = self._ports.current_account_user()() or {}
        user_id = user.get('id') or player.get('user_id')
        if not user_id:
            return None
        name = (
            player.get('nickname')
            or user.get('display_name')
            or user.get('username')
            or ''
        )
        role = self._ports.role_for_account()(user_id, player)
        if role == 'player' and not player:
            # 故事模式聊天是独立 socket，不在 players 里；老账号可能还没有角色行，
            # 这里再按内置身份兜底一次。
            try:
                profile = self._ports.special_account_profile()(user.get('username'))
            except Exception:
                profile = None
            if profile and profile.get('is_admin_player'):
                role = 'admin'
        return {
            'user_id': int(user_id),
            'name': str(name).strip() or '?',
            'role': role,
        }


    def _chat_recall_message_allowed(self, actor, info):
        """Staff 只能撤回玩家（含自己）的消息，Admin 可以撤回所有人。

        非管理员还受 CHAT_RECALL_WINDOW_SECONDS 时间窗限制：超过 2 分钟不能撤回。
        """
        if not actor or not info:
            return False
        actor_user_id = int(actor.get('user_id') or 0)
        target_user_id = int(info.get('sender_user_id') or 0)
        role = str(actor.get('role') or '')
        if actor_user_id and target_user_id and actor_user_id == target_user_id:
            base_allowed = True
        elif role == 'admin':
            base_allowed = True
        elif role == 'staff':
            if not target_user_id:
                base_allowed = False
            else:
                base_allowed = self._ports.role_for_account()(target_user_id) == 'player'
        else:
            base_allowed = False
        if not base_allowed:
            return False
        if role == 'admin':
            return True
        try:
            created_ts = float(info.get('created_ts') or 0)
        except (TypeError, ValueError):
            created_ts = 0.0
        if created_ts <= 0:
            return False
        return (self._ports.now() - created_ts) <= self._ports.recall_window_seconds()


    def _room_from_chat_scope(self, room_id):
        text = str(room_id or '')
        if not text.startswith('room:'):
            return None
        try:
            return self._ports.rooms().get(int(text.split(':', 1)[1]))
        except (TypeError, ValueError):
            return None


    def _mark_room_chat_history_recalled(self, room, message_ids, actor_name=''):
        """撤回后把房间内存历史里的对应条目原位标记为撤回（占位跨刷新保留）。

        折叠条目只命中一部分消息 id 时，从折叠里剔除被撤回的，其余照常显示。
        """
        if room is None or not message_ids:
            return
        ids = {str(item) for item in message_ids}
        history = getattr(room, 'chat_history', None)
        if history is None:
            return
        with self._ports.lock():
            for item in list(history):
                if not isinstance(item, dict) or item.get('type') != 'chat':
                    continue
                entry_ids = []
                for raw in (item.get('message_id'), item.get('messageId')):
                    if raw is not None:
                        entry_ids.append(str(raw))
                for raw in list(item.get('message_ids') or []):
                    entry_ids.append(str(raw))
                entry_ids = list(dict.fromkeys(entry_ids))
                if not entry_ids:
                    continue
                matched = [value for value in entry_ids if value in ids]
                if not matched:
                    continue
                remaining = [value for value in entry_ids if value not in ids]
                if remaining:
                    item['message_id'] = remaining[-1]
                    item['messageId'] = remaining[-1]
                    item['message_ids'] = remaining[-20:]
                    item['repeat_count'] = max(1, min(int(item.get('repeat_count') or 1), len(remaining)))
                    continue
                item['recalled'] = 1
                item['recalled_by'] = str(actor_name or '')
                item.pop('recalled_by_name', None)
                item['text'] = ''
                item.pop('mentions', None)
                item.pop('normalized_message', None)
                item['repeat_count'] = 1


    def _mark_lobby_chat_history_recalled_locked(self, beta_mode, message_ids, actor_name=''):
        """撤回后把大厅内存缓存里的对应条目原位标记（占位跨刷新/重启保留，
        重启后由 list_lobby_chat_entries 的 recalled 占位从数据库恢复）。

        折叠条目只命中一部分消息 id 时，从折叠里剔除被撤回的，其余照常显示。
        """
        ids = {str(item) for item in (message_ids or [])}
        ids.discard('')
        if not ids:
            return 0
        cache = self._ports.lobby_cache_locked()(beta_mode)
        changed = 0
        for entry in list(cache):
            if not isinstance(entry, dict) or entry.get('type') != 'chat':
                continue
            entry_ids = []
            for raw in (entry.get('message_id'), entry.get('messageId')):
                if raw is not None:
                    entry_ids.append(str(raw))
            for raw in list(entry.get('message_ids') or []):
                entry_ids.append(str(raw))
            entry_ids = list(dict.fromkeys(entry_ids))
            matched = [item for item in entry_ids if item in ids]
            if not matched:
                continue
            changed += len(matched)
            remaining = [item for item in entry_ids if item not in ids]
            if remaining:
                entry['message_id'] = remaining[-1]
                entry['messageId'] = remaining[-1]
                entry['message_ids'] = remaining[-20:]
                entry['repeat_count'] = max(1, min(int(entry.get('repeat_count') or 1), len(remaining)))
                continue
            entry['recalled'] = 1
            entry['recalled_by'] = str(actor_name or '')
            entry['text'] = ''
            entry.pop('mentions', None)
            entry['repeat_count'] = 1
        return changed


    def _normalize_chat_recall_actor(self, actor):
        if isinstance(actor, dict):
            return {
                'name': str(actor.get('name') or actor.get('actor_name') or ''),
                'user_id': int(actor.get('user_id') or 0),
                'role': str(actor.get('role') or 'admin'),
            }
        return {'name': str(actor or ''), 'user_id': 0, 'role': 'admin'}


    def broadcast_chat_recall(self, actor, groups):
        """把撤回结果广播给对应受众，并清掉房间/大厅内存里的副本。"""
        actor = self._normalize_chat_recall_actor(actor)
        total = 0
        for group in groups:
            message_ids = [int(item) for item in (group.get('message_ids') or []) if str(item).isdigit()]
            if not message_ids:
                continue
            total += len(message_ids)
            room_id = str(group.get('room_id') or '')
            scope = 'room' if room_id.startswith('room:') else 'lobby'
            target_user_id = int(group.get('sender_user_id') or 0)
            notice = {
                'type': 'chat_recall',
                'scope': scope,
                'room_id': room_id,
                'message_ids': message_ids,
                'actor_name': actor['name'],
                'actor_role': actor['role'],
                'target_name': str(group.get('sender_name') or ''),
                'target_role': self._ports.role_for_account()(target_user_id) if target_user_id else '',
                'self_recall': bool(
                    actor['user_id'] and target_user_id and actor['user_id'] == target_user_id
                ),
                'count': len(message_ids),
                'ts': self._ports.now(),
            }
            if scope == 'room':
                room = self._room_from_chat_scope(room_id)
                self._mark_room_chat_history_recalled(room, message_ids, actor['name'])
                recipients = []
                if room is not None:
                    recipients = (
                        list(getattr(room, 'player_sids', []) or [])
                        + list(getattr(room, 'spectators', []) or [])
                    )
                for target_sid in dict.fromkeys(recipients):
                    self._ports.emit()('chat_recall', notice, room=target_sid)
            else:
                beta_only = 'beta' in room_id
                with self._ports.lock():
                    self._mark_lobby_chat_history_recalled_locked(beta_only, message_ids, actor['name'])
                for target_sid, player in list(self._ports.players().items()):
                    if bool(player.get('beta_mode', False)) != beta_only:
                        continue
                    self._ports.emit()('chat_recall', notice, room=target_sid)
                # 故事模式聊天是独立 socket，也要收到撤回通知。
                self._ports.emit()('chat_recall', notice, room=self._ports.story_lobby_room()(beta_only))
            self._ports.admin_event()(
                'moderation',
                f'chat recall actor={actor["name"]}({actor["role"]}) room={room_id or "-"} '
                f'target={notice["target_name"] or "-"} count={notice["count"]}',
            )
        return total


    def recall_chat_messages_for_actor(self, actor, message_ids):
        """按身份逐条判定后撤回；返回 {'recalled': n, 'denied': n}。"""
        actor = self._normalize_chat_recall_actor(actor)
        groups = {}
        recalled = 0
        denied = 0
        for message_id in message_ids:
            info = self._ports.message_info()(message_id)
            if not info:
                continue
            if not self._chat_recall_message_allowed(actor, info):
                denied += 1
                continue
            result = self._ports.recall_message()(
                message_id,
                actor_user_id=actor['user_id'],
                actor_name=actor['name'],
            )
            if not result:
                continue
            recalled += 1
            key = (str(result.get('room_id') or ''), str(result.get('sender_name') or ''))
            entry = groups.setdefault(key, {
                'room_id': key[0],
                'sender_name': key[1],
                'sender_user_id': result.get('sender_user_id'),
                'message_ids': [],
            })
            entry['message_ids'].append(int(result['message_id']))
        if groups:
            self.broadcast_chat_recall(actor, list(groups.values()))
        return {'recalled': recalled, 'denied': denied}
