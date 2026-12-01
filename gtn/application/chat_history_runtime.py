"""Lobby, admin-game and match-room chat history.

The host owns locking, lobby/admin stores, presence, persistence and delivery.
Room operations mutate the supplied room only; no locks are acquired here.
"""

import copy
import os
from collections import deque
from collections.abc import Callable, Iterable, Mapping, MutableMapping
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from typing import Any


CHAT_CACHE_LIMIT = 1000
LOBBY_CHAT_VISIBLE_LIMIT = 300
ADMIN_GAME_CHAT_VISIBLE_LIMIT = 500


_ChatItem = dict[str, Any]
_ChatCache = deque[_ChatItem]

_copy_replay_json_tree = None
if os.getenv('GTN_RUST_RULES') == '1':
    from _gtn_rules import copy_replay_json_tree as _copy_replay_json_tree


@dataclass(frozen=True)
class ChatHistoryPorts:
    """Borrow existing host resources; resolve them when used, not at import."""

    lobby_cache: Callable[[], MutableMapping[str, _ChatCache]]
    lobby_sequence: Callable[[], MutableMapping[str, int]]
    admin_cache: Callable[[], _ChatCache]
    admin_sequence: Callable[[], int]
    set_admin_sequence: Callable[[int], None]
    players: Callable[[], Mapping[str, _ChatItem]]
    mention_candidates: Callable[[bool], Iterable[_ChatItem]]
    refresh_legacy_identity: Callable[[_ChatItem], _ChatItem]
    cache_limit: Callable[[], int]
    idle_separator_seconds: Callable[[], float]
    now: Callable[[], float]


def _chat_entry_signature(entry):
    if not isinstance(entry, dict) or entry.get('type') != 'chat':
        return None
    return (
        entry.get('nickname', ''),
        entry.get('text', ''),
        bool(entry.get('system')),
        entry.get('chat_channel', ''),
        entry.get('chat_target_name', ''),
        entry.get('chat_origin', ''),
        int(bool(entry.get('recalled'))),
    )


def _lobby_chat_scope_key(beta_mode=False):
    return 'beta' if bool(beta_mode) else 'release'


def _story_lobby_chat_room(beta_mode=False):
    return f'story-lobby-chat:{_lobby_chat_scope_key(beta_mode)}'


def _lobby_chat_time_label(ts):
    return datetime.fromtimestamp(ts, timezone(timedelta(hours=8))).strftime('%H:%M')


def _chat_time_iso(ts: float) -> str:
    return datetime.fromtimestamp(ts, timezone.utc).isoformat(timespec='seconds').replace('+00:00', 'Z')


def _time_separator(chat_id: int, iso_time: str, ts: float) -> _ChatItem:
    return {
        'type': 'time', 'id': chat_id, 'time': iso_time,
        'display_time': _lobby_chat_time_label(ts), 'ts': ts,
    }


def _default_lobby_origin(entry: _ChatItem) -> None:
    if not entry.get('system') and not entry.get('console_player') and not entry.get('chat_origin'):
        entry['chat_origin'] = 'multiplayer'


def _last_chat(cache: _ChatCache) -> _ChatItem | None:
    last = cache[-1] if cache else None
    return last if isinstance(last, dict) and last.get('type') == 'chat' else None


def _set_cached_message_id(entry: _ChatItem, message_id: Any) -> None:
    entry['message_id'] = message_id
    entry['messageId'] = message_id
    message_ids = entry.get('message_ids')
    message_ids = list(message_ids) if isinstance(message_ids, list) else []
    if message_id not in message_ids:
        message_ids.append(message_id)
    entry['message_ids'] = message_ids[-20:]


def _room_chat_next_id_locked(room):
    room.chat_sequence = int(getattr(room, 'chat_sequence', 0) or 0) + 1
    return room.chat_sequence


def _room_chat_visible_player_ids(room, recipients):
    visible = []
    for target_sid in recipients or []:
        try:
            pidx = room.player_index(target_sid)
        except Exception:
            pidx = -1
        if pidx >= 0 and pidx not in visible:
            visible.append(pidx)
    return visible


def update_room_chat_message_id_locked(room, local_chat_id, message_id):
    """把落库后的消息 id 补进房间聊天缓存（举报、撤回都依赖它）。

    折叠在一起的连续重复消息要累积 message_ids（与大厅一致），否则撤回
    只找得到最后一条，前面的 id 被覆盖丢失。
    """
    if room is None or local_chat_id is None or not message_id:
        return False
    for entry in reversed(list(getattr(room, 'chat_history', []) or [])):
        if not isinstance(entry, dict):
            continue
        if entry.get('id') == local_chat_id:
            _set_cached_message_id(entry, message_id)
            return True
    return False


def _has_shared_chat_containers(entry: _ChatItem) -> bool:
    """The native JSON copier cannot retain aliases between containers."""
    pending = [entry]
    seen = set()
    while pending:
        container = pending.pop()
        identity = id(container)
        if identity in seen:
            return True
        seen.add(identity)
        values = container.values() if type(container) is dict else container
        for value in values:
            kind = type(value)
            if kind is dict or kind is list:
                pending.append(value)
    return False


def _copy_room_chat_entry(entry: _ChatItem) -> _ChatItem:
    if type(entry) is dict and not _has_shared_chat_containers(entry):
        copied = _copy_replay_json_tree(entry)
        if copied is not None:
            return copied
    return copy.deepcopy(entry)


def room_chat_history_for_sid(room, sid=None, spectator=False, limit=CHAT_CACHE_LIMIT):
    if room is None:
        return {'items': [], 'limit': limit, 'total_cached': 0}
    items = list(getattr(room, 'chat_history', []) or [])
    try:
        pidx = room.player_index(sid) if sid is not None else -1
    except Exception:
        pidx = -1
    copy_entry = _copy_room_chat_entry if _copy_replay_json_tree is not None else copy.deepcopy
    visible = []
    for entry in items:
        if not isinstance(entry, dict):
            continue
        if spectator:
            if not (entry.get('spectator_visible') or entry.get('is_spectator')):
                continue
        elif pidx >= 0:
            ids = entry.get('visible_player_ids')
            if isinstance(ids, list) and ids and pidx not in ids:
                continue
        else:
            continue
        item = copy_entry(entry)
        item.pop('visible_player_ids', None)
        item.pop('spectator_visible', None)
        visible.append(item)
    if limit and limit > 0:
        visible = visible[-limit:]
    return {
        'items': visible,
        'limit': limit,
        'total_cached': len(items),
    }


class ChatHistoryRuntime:
    """Apply chat retention, sequencing, folding and audience projection."""

    def __init__(self, ports: ChatHistoryPorts) -> None:
        self._ports = ports

    def _next_admin_id(self) -> int:
        sequence = self._ports.admin_sequence()
        sequence += 1
        self._ports.set_admin_sequence(sequence)
        return sequence

    def _lobby_chat_cache_locked(self, beta_mode=False):
        key = _lobby_chat_scope_key(beta_mode)
        caches = self._ports.lobby_cache()
        if key not in caches:
            caches[key] = deque(maxlen=self._ports.cache_limit())
        return caches[key]

    def _lobby_chat_next_id_locked(self, beta_mode=False):
        key = _lobby_chat_scope_key(beta_mode)
        sequence = self._ports.lobby_sequence()
        if not isinstance(sequence.get(key), int):
            sequence[key] = 0
        sequence[key] += 1
        return sequence[key]

    def _lobby_chat_recent_locked(self, limit=LOBBY_CHAT_VISIBLE_LIMIT, beta_mode=None):
        if beta_mode is None:
            items = []
            for cache in self._ports.lobby_cache().values():
                items.extend(list(cache))
            items.sort(key=lambda item: float(item.get('ts', 0)) if isinstance(item, dict) else 0)
        else:
            items = list(self._lobby_chat_cache_locked(beta_mode))
        if limit and limit > 0:
            items = items[-limit:]
        return [copy.deepcopy(item) for item in items]

    def _lobby_chat_history_payload_locked(self, limit=LOBBY_CHAT_VISIBLE_LIMIT, beta_mode=False):
        cache = self._lobby_chat_cache_locked(beta_mode)
        return {
            'items': self._lobby_chat_recent_locked(limit, beta_mode),
            'mention_candidates': [
                {
                    'user_id': item.get('user_id'),
                    'nickname': item.get('nickname'),
                    'player_id': item.get('player_id'),
                }
                for item in self._ports.mention_candidates(beta_mode)
            ],
            'limit': limit,
            'total_cached': len(cache),
            'beta_mode': bool(beta_mode),
        }

    def _chat_item_ts(self, item, default=None):
        default = self._ports.now() if default is None else float(default)
        if isinstance(item, dict):
            for key in ('ts', 'time', 'created_at', 'createdAt'):
                value = item.get(key)
                if value is None or value == '':
                    continue
                try:
                    if isinstance(value, (int, float)):
                        return float(value)
                    return datetime.fromisoformat(str(value).replace('Z', '+00:00')).timestamp()
                except Exception:
                    continue
        return default

    def restore_lobby_chat_item_locked(self, item, beta_mode=False):
        if not isinstance(item, dict) or item.get('type') != 'chat':
            return
        cache = self._lobby_chat_cache_locked(beta_mode)
        chat_payload = copy.deepcopy(item)
        if chat_payload.get('recalled'):
            # 已撤回的占位条目：不需要身份刷新/折叠合并，直接回填缓存。
            chat_payload['beta_mode'] = bool(beta_mode)
            item_ts = self._chat_item_ts(chat_payload)
            chat_payload['ts'] = item_ts
            chat_payload['time'] = _chat_time_iso(item_ts)
            cache.append(chat_payload)
            return
        # Restored history shows the sender snapshot that was persisted when the
        # message was sent. Only pre-snapshot legacy rows (no persisted identity
        # payload) fall back to the current account profile so they still render.
        if not chat_payload.get('reputation_profile'):
            chat_payload = self._ports.refresh_legacy_identity(chat_payload)
        chat_payload['type'] = 'chat'
        chat_payload['beta_mode'] = bool(beta_mode)
        _default_lobby_origin(chat_payload)
        item_ts = self._chat_item_ts(chat_payload)
        chat_payload['ts'] = item_ts
        chat_payload['time'] = _chat_time_iso(item_ts)
        chat_payload.setdefault('repeat_count', 1)
        last_chat = _last_chat(cache)
        idle = item_ts - float((last_chat or {}).get('ts', item_ts))
        if (
            last_chat is not None
            and idle >= 0
            and idle < self._ports.idle_separator_seconds()
            and _chat_entry_signature(last_chat) == _chat_entry_signature(chat_payload)
        ):
            last_chat['repeat_count'] = int(last_chat.get('repeat_count') or 1) + int(chat_payload.get('repeat_count') or 1)
            last_chat['time'] = chat_payload['time']
            last_chat['ts'] = item_ts
            return
        if last_chat is not None and idle >= self._ports.idle_separator_seconds():
            cache.append(_time_separator(self._lobby_chat_next_id_locked(beta_mode), chat_payload['time'], item_ts))
        cache.append(chat_payload)

    def lobby_chat_would_fold_locked(self, payload, now=None, beta_mode=False):
        now = self._ports.now() if now is None else float(now)
        cache = self._lobby_chat_cache_locked(beta_mode)
        last = cache[-1] if cache else None
        if not isinstance(last, dict) or last.get('type') != 'chat':
            return False
        probe = copy.deepcopy(payload or {})
        probe['type'] = 'chat'
        idle = now - float(last.get('ts', now))
        return idle < self._ports.idle_separator_seconds() and _chat_entry_signature(last) == _chat_entry_signature(probe)

    def append_lobby_chat_locked(self, payload, now=None, beta_mode=False):
        """把一条大厅聊天写入内存缓存，返回它（或折叠目标）的本地 id。

        落库拿到的 message_id 需要回填到缓存条目上（举报、撤回都依赖它），
        所以折叠连续重复消息时返回被折叠那一条的本地 id。
        """
        now = self._ports.now() if now is None else float(now)
        cache = self._lobby_chat_cache_locked(beta_mode)
        chat_payload = copy.deepcopy(payload or {})
        chat_payload['type'] = 'chat'
        chat_payload['beta_mode'] = bool(beta_mode)
        _default_lobby_origin(chat_payload)
        chat_payload['time'] = _chat_time_iso(now)
        chat_payload.setdefault('repeat_count', 1)
        last_chat = _last_chat(cache)
        idle = now - float((last_chat or {}).get('ts', now))
        can_fold = (
            last_chat is not None
            and idle < self._ports.idle_separator_seconds()
            and _chat_entry_signature(last_chat) == _chat_entry_signature(chat_payload)
        )
        if can_fold:
            last_chat['repeat_count'] = int(last_chat.get('repeat_count') or 1) + 1
            last_chat['time'] = chat_payload['time']
            last_chat['ts'] = now
            return last_chat.get('id')
        if last_chat is not None and idle >= self._ports.idle_separator_seconds():
            cache.append(_time_separator(self._lobby_chat_next_id_locked(beta_mode), chat_payload['time'], now))
        chat_payload['id'] = self._lobby_chat_next_id_locked(beta_mode)
        chat_payload['ts'] = now
        cache.append(chat_payload)
        return chat_payload.get('id')

    def update_lobby_chat_message_id_locked(self, beta_mode, local_chat_id, message_id):
        """把落库后的消息 id 补进大厅聊天缓存（举报与撤回都依赖它）。"""
        if local_chat_id is None or not message_id:
            return False
        cache = self._lobby_chat_cache_locked(beta_mode)
        for entry in reversed(list(cache)):
            if not isinstance(entry, dict) or entry.get('type') != 'chat':
                continue
            if entry.get('id') != local_chat_id:
                continue
            _set_cached_message_id(entry, message_id)
            return True
        return False

    def lobby_chat_history_payloads_locked(self, limit=LOBBY_CHAT_VISIBLE_LIMIT, beta_mode=None):
        histories = {}
        payloads = []
        for sid, player in self._ports.players().items():
            # 休闲花园（status='minigame'）用的是**同一条大厅聊天**：收消息靠历史推送，
            # 所以这里也要把它算进接收名单，否则小游戏里的人只发不接。
            if player.get('status') not in ('lobby', 'minigame'):
                continue
            player_beta = bool(player.get('beta_mode', False))
            if beta_mode is not None and player_beta != bool(beta_mode):
                continue
            key = _lobby_chat_scope_key(player_beta)
            if key not in histories:
                histories[key] = self._lobby_chat_history_payload_locked(limit, player_beta)
            payloads.append((sid, copy.deepcopy(histories[key])))
        story_scopes = (bool(beta_mode),) if beta_mode is not None else (False, True)
        for story_beta in story_scopes:
            key = _lobby_chat_scope_key(story_beta)
            if key not in histories:
                histories[key] = self._lobby_chat_history_payload_locked(limit, story_beta)
            payloads.append((_story_lobby_chat_room(story_beta), copy.deepcopy(histories[key])))
        return payloads

    def append_admin_game_chat_locked(self, payload, now=None, scope='global', room_id=None):
        now = self._ports.now() if now is None else float(now)
        chat_payload = copy.deepcopy(payload or {})
        chat_payload['type'] = 'chat'
        chat_payload['time'] = _chat_time_iso(now)
        chat_payload.setdefault('repeat_count', 1)
        chat_payload.setdefault('scope', scope or 'global')
        if room_id is not None:
            chat_payload['room_id'] = room_id
        last_chat = _last_chat(self._ports.admin_cache())
        idle = now - float((last_chat or {}).get('ts', now))
        if (
            last_chat is not None
            and idle < self._ports.idle_separator_seconds()
            and _chat_entry_signature(last_chat) == _chat_entry_signature(chat_payload)
            and last_chat.get('scope') == chat_payload.get('scope')
            and last_chat.get('room_id') == chat_payload.get('room_id')
        ):
            last_chat['repeat_count'] = int(last_chat.get('repeat_count') or 1) + 1
            last_chat['time'] = chat_payload['time']
            last_chat['ts'] = now
            return False
        if last_chat is not None and idle >= self._ports.idle_separator_seconds():
            separator_id = self._next_admin_id()
            self._ports.admin_cache().append(_time_separator(separator_id, chat_payload['time'], now))
        chat_payload['id'] = self._next_admin_id()
        chat_payload['ts'] = now
        self._ports.admin_cache().append(chat_payload)
        return True

    def admin_game_chat_recent_locked(self, limit=ADMIN_GAME_CHAT_VISIBLE_LIMIT):
        items = list(self._ports.admin_cache())
        if limit and limit > 0:
            items = items[-limit:]
        return [copy.deepcopy(item) for item in items]

    def append_room_chat_locked(self, room, payload, now=None, recipients=None, spectator_visible=False, pregame=False):
        if room is None:
            return None
        now = self._ports.now() if now is None else float(now)
        if not hasattr(room, 'chat_history') or room.chat_history is None:
            room.chat_history = deque(maxlen=self._ports.cache_limit())
        chat_payload = copy.deepcopy(payload or {})
        chat_payload['type'] = 'chat'
        chat_payload['time'] = _chat_time_iso(now)
        chat_payload['ts'] = now
        chat_payload.setdefault('repeat_count', 1)
        chat_payload['pregame'] = bool(pregame)
        chat_payload['spectator_visible'] = bool(spectator_visible)
        chat_payload['visible_player_ids'] = _room_chat_visible_player_ids(room, recipients)
        try:
            chat_payload['log_anchor'] = int(getattr(room.engine, 'log_total', len(getattr(room.engine, 'log', []) or [])) or 0)
        except Exception:
            chat_payload['log_anchor'] = 0
        last_chat = _last_chat(room.chat_history)
        can_fold = (
            last_chat is not None
            and _chat_entry_signature(last_chat) == _chat_entry_signature(chat_payload)
            and bool(last_chat.get('spectator_visible')) == bool(chat_payload.get('spectator_visible'))
            and list(last_chat.get('visible_player_ids') or []) == list(chat_payload.get('visible_player_ids') or [])
            and bool(last_chat.get('pregame')) == bool(chat_payload.get('pregame'))
            and int(last_chat.get('log_anchor') or 0) == int(chat_payload.get('log_anchor') or 0)
        )
        if can_fold:
            last_chat['repeat_count'] = int(last_chat.get('repeat_count') or 1) + 1
            last_chat['time'] = chat_payload['time']
            last_chat['ts'] = now
            return last_chat.get('id')
        chat_payload['id'] = _room_chat_next_id_locked(room)
        room.chat_history.append(chat_payload)
        return chat_payload.get('id')
