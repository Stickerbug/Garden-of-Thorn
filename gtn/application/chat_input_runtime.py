"""Chat ingress normalization, rate bucketing, and violation escalation.

The host keeps resource ownership and resolves live bindings, including the
public helpers called by these operations. Nothing is registered at import.
"""

from __future__ import annotations

from collections import deque
from collections.abc import Callable, Container, Mapping, MutableMapping
from contextlib import AbstractContextManager
from dataclasses import dataclass
import re
from typing import Any, Protocol, TypedDict


# Legacy actor and moderation rows can carry more fields than this boundary uses.
_Row = Mapping[str, Any]


class _ChatRisk(TypedDict):
    risk: _Row
    risk_level: int
    risk_action: str
    matched_rules: list[str]
    normalized_message: str


class _ValidateString(Protocol):
    def __call__(self, value: object, /, *, max_len: int, name: str, truncate: bool) -> str: ...


class _NormalizeChatText(Protocol):
    def __call__(self, raw: object, exempt: bool = False) -> str: ...


@dataclass(frozen=True)
class ChatInputPorts:
    """Resolve host operations and resources at their original points of use."""

    display_width: Callable[[], Callable[[str], int]]
    trim_display_width: Callable[[], Callable[[str, int], str]]
    display_width_limit: Callable[[], int]
    exempt_names: Callable[[], Container[str]]
    is_limit_exempt: Callable[[], Callable[[_Row | None], bool]]
    rate_key: Callable[[], Callable[[str, _Row | None], str]]
    rate_buckets: Callable[[], MutableMapping[str, deque[float]]]
    new_rate_bucket: Callable[[], deque[float]]
    rate_window_seconds: Callable[[], int]
    rate_limit: Callable[[], int]
    db_available: Callable[[], bool]
    get_user_role_profile: Callable[[], Callable[[int | str], _Row | None]]
    validate_str: Callable[[], _ValidateString]
    normalize_chat_text: Callable[[], _NormalizeChatText]
    check_message_risk: Callable[[], Callable[[str], _Row]]
    normalize_message: Callable[[], Callable[[str], str]]
    now: Callable[[], float]
    violation_lock: Callable[[], AbstractContextManager[object]]
    violation_events: Callable[[], MutableMapping[str, list[float]]]
    violation_window_seconds: Callable[[], int]
    violation_max_keys: Callable[[], int]
    violation_mute_limit: Callable[[], int]
    violation_mute_seconds: Callable[[], int]
    violation_warn_limit: Callable[[], int]
    set_user_mute: Callable[[], Callable[[int, str, int, str, str], object]]
    admin_event: Callable[[], Callable[[str, str], object]]


class ChatInputRuntime:
    """Apply the existing chat policy; bound aliases retain legacy signatures."""

    def __init__(self, ports: ChatInputPorts) -> None:
        self._ports = ports

    def normalize_chat_text(self, raw, exempt=False):
        text = re.sub(r'[\x00-\x08\x0b\x0c\x0e-\x1f\x7f-\x9f]', '', str(raw or ''))
        text = re.sub(r'[\r\n\t]+', ' ', text).strip()
        if not exempt and self._ports.display_width()(text) > self._ports.display_width_limit():
            text = self._ports.trim_display_width()(text, self._ports.display_width_limit()).rstrip()
        return text

    def is_chat_limit_exempt(self, player):
        if not player:
            return False
        if player.get('chat_exempt') or player.get('is_admin_player'):
            return True
        role_type = str(player.get('role_type') or '').strip().lower()
        if role_type in ('admin', 'staff'):
            return True
        name = str(player.get('nickname') or '').strip().lower()
        return name in self._ports.exempt_names()

    def chat_rate_key(self, sid, player):
        if (player or {}).get('user_id'):
            return f"user:{player.get('user_id')}"
        return f"sid:{sid}"

    def check_chat_rate_locked(self, sid, player, now):
        if self._ports.is_limit_exempt()(player):
            return True
        key = self._ports.rate_key()(sid, player)
        bucket = self._ports.rate_buckets().setdefault(key, self._ports.new_rate_bucket())
        while bucket and now - bucket[0] >= self._ports.rate_window_seconds():
            bucket.popleft()
        if len(bucket) >= self._ports.rate_limit():
            return False
        bucket.append(now)
        return True

    def chat_mute_key(self, sid, player):
        return f"user:{player.get('user_id')}" if (player or {}).get('user_id') else f"sid:{sid}"

    def _chat_exempt_from_user_id(self, user_id):
        if not self._ports.db_available() or not user_id:
            return False
        try:
            profile = self._ports.get_user_role_profile()(user_id)
            return bool(profile and profile.get('chat_exempt'))
        except Exception:
            return False

    def _validate_chat_text_for_sender(self, raw_text, *, exempt=False):
        raw = self._ports.validate_str()(raw_text, max_len=1000 if exempt else 200, name='chat text', truncate=True)
        text = self._ports.normalize_chat_text()(raw, exempt=exempt)
        if not text.strip():
            return None, None
        risk = self._ports.check_message_risk()(text)
        risk_level = int(risk.get('risk_level') or 0)
        risk_action = str(risk.get('action') or '')
        normalized_message = risk.get('normalized_message') or self._ports.normalize_message()(text)
        if risk_action == 'mask_flag' or risk_level >= 3:
            text = risk.get('sanitized_text') or text
        chat_risk: _ChatRisk = {
            'risk': risk,
            'risk_level': risk_level,
            'risk_action': risk_action,
            'matched_rules': list(risk.get('matched_rules') or []),
            'normalized_message': normalized_message,
        }
        return text, chat_risk

    def record_chat_violation(self, actor_key, risk_level, *, user_id=None, username='', source='chat'):
        """同一账号/连接 10 分钟内多次命中违禁词 → 3 次警告、5 次短禁言。

        词表本身只负责打码/拒发；这里补一层升级处置，并把命中写进 admin 日志，
        方便处理台复盘。返回 None / 'warn' / 'mute'。
        """
        try:
            level = int(risk_level or 0)
        except (TypeError, ValueError):
            level = 0
        key = str(actor_key or '').strip()
        if not key or level < 2:
            return None
        now = self._ports.now()
        with self._ports.violation_lock():
            events = [
                ts for ts in self._ports.violation_events().get(key, [])
                if now - ts <= self._ports.violation_window_seconds()
            ]
            events.append(now)
            self._ports.violation_events()[key] = events
            if len(self._ports.violation_events()) > self._ports.violation_max_keys():
                stale_keys = [
                    item_key for item_key, item_events in self._ports.violation_events().items()
                    if not item_events or now - item_events[-1] > self._ports.violation_window_seconds()
                ]
                for item_key in stale_keys:
                    self._ports.violation_events().pop(item_key, None)
            count = len(events)
        if count >= self._ports.violation_mute_limit():
            if user_id:
                try:
                    self._ports.set_user_mute()(
                        int(user_id),
                        username or '',
                        self._ports.violation_mute_seconds(),
                        f'{source}: repeated banned words',
                        'system',
                    )
                except Exception as exc:
                    self._ports.admin_event()('error', f'chat violation mute failed: {exc}')
            self._ports.admin_event()('moderation', f'chat violation mute user={user_id or "-"} key={key} count={count} source={source}')
            return 'mute'
        if count >= self._ports.violation_warn_limit():
            self._ports.admin_event()('moderation', f'chat violation warn user={user_id or "-"} key={key} count={count} source={source}')
            return 'warn'
        return None
