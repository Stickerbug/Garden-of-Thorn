"""Track story clients and their idle checks in the host's presence registry."""

from collections.abc import Callable, Mapping
from contextlib import AbstractContextManager
from dataclasses import dataclass
import random
import secrets
import time
from typing import Any


@dataclass(frozen=True)
class StoryPresenceSettings:
    presence_timeout_seconds: int
    client_limit: int
    afk_auto_min_seconds: int
    afk_auto_max_seconds: int
    afk_check_timeout_seconds: int
    afk_hold_min_ms: int
    afk_hold_max_ms: int


class StoryPresence:
    def __init__(
        self,
        presences: dict[tuple[int, str], dict[str, Any]],
        lock: AbstractContextManager[object],
        settings: StoryPresenceSettings,
        *,
        is_beta_instance: Callable[[], bool],
    ) -> None:
        self._presences = presences
        self._lock = lock
        self._settings = settings
        self._is_beta_instance = is_beta_instance

    def _prune_expired(self, now: float) -> None:
        cutoff = now - self._settings.presence_timeout_seconds
        stale_keys = [
            key
            for key, presence in self._presences.items()
            if float(presence.get('last_seen') or 0) < cutoff
        ]
        for key in stale_keys:
            self._presences.pop(key, None)

    def _next_afk_check(self, now: float) -> float:
        return float(now) + random.uniform(
            max(60, self._settings.afk_auto_min_seconds),
            max(max(60, self._settings.afk_auto_min_seconds), self._settings.afk_auto_max_seconds),
        )

    def touch(
        self, user: Mapping[str, Any], client_id: str | None, ip: str | None,
        activity: bool = False,
    ) -> bool:
        user_id = int(user.get('id'))
        client_token = str(client_id or '').strip()
        now = time.time()
        key = (user_id, client_token)
        with self._lock:
            self._prune_expired(now)
            is_new = key not in self._presences
            previous = self._presences.get(key) or {}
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
                self._next_afk_check(now)
                if reset_activity
                else float(previous.get('afk_next_check_at') or self._next_afk_check(now))
            )
            self._presences[key] = {
                'user_id': user_id,
                'nickname': str(user.get('display_name') or user.get('username') or '?'),
                'account_player_id': str(user.get('player_id') or ''),
                'skin': user.get('skin'),
                'client_id': client_token,
                'ip': str(ip or '').strip(),
                'entered_at': float(previous.get('entered_at') or now),
                'last_seen': now,
                'beta_mode': bool(self._is_beta_instance()),
                'afk_last_activity_at': last_activity_at,
                'afk_next_check_at': next_check_at,
                'afk_check': pending_check,
                'afk_timed_out_at': timed_out_at,
            }
            same_user = sorted(
                (
                    (presence_key, presence)
                    for presence_key, presence in self._presences.items()
                    if int(presence.get('user_id') or 0) == user_id
                ),
                key=lambda item: float(item[1].get('last_seen') or 0),
                reverse=True,
            )
            for presence_key, _ in same_user[self._settings.client_limit:]:
                self._presences.pop(presence_key, None)
        return is_new

    def mark_activity(self, user_id: int, client_id: str | None, now: float | None = None) -> bool:
        key = (int(user_id), str(client_id or '').strip())
        current = float(now if now is not None else time.time())
        with self._lock:
            presence = self._presences.get(key)
            if not presence or presence.get('afk_check') or presence.get('afk_timed_out_at'):
                return False
            presence['last_seen'] = current
            presence['afk_last_activity_at'] = current
            presence['afk_next_check_at'] = self._next_afk_check(current)
        return True

    def afk_state(self, user_id: int, client_id: str | None, now: float | None = None) -> dict[str, Any]:
        key = (int(user_id), str(client_id or '').strip())
        current = float(now if now is not None else time.time())
        with self._lock:
            presence = self._presences.get(key)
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
                presence['afk_next_check_at'] = self._next_afk_check(current)
                return {
                    'next_check_in_seconds': max(
                        0.0,
                        float(presence['afk_next_check_at']) - current,
                    ),
                }
            if current < next_check_at:
                return {'next_check_in_seconds': max(0.0, next_check_at - current)}
            timeout_seconds = max(1, int(self._settings.afk_check_timeout_seconds))
            pending = {
                'id': secrets.token_urlsafe(12),
                'created_at': current,
                'expires_at': current + timeout_seconds,
                'timeout_seconds': timeout_seconds,
                'min_ms': int(self._settings.afk_hold_min_ms),
                'max_ms': int(self._settings.afk_hold_max_ms),
                'reason': 'auto_story_idle',
            }
            presence['afk_check'] = pending
            return {'check': dict(pending)}

    def answer_afk_check(
        self, user_id: int, client_id: str | None, request_id: str | None,
        hold_ms: int, now: float | None = None,
    ) -> dict[str, Any]:
        key = (int(user_id), str(client_id or '').strip())
        current = float(now if now is not None else time.time())
        with self._lock:
            presence = self._presences.get(key)
            if not presence or presence.get('afk_timed_out_at'):
                return {'result': 'timed_out', 'timed_out': True}
            pending = presence.get('afk_check')
            if not isinstance(pending, dict) or pending.get('id') != str(request_id or ''):
                return {'result': 'invalid', 'retry': False}
            if current >= float(pending.get('expires_at') or 0):
                presence['afk_check'] = None
                presence['afk_timed_out_at'] = current
                return {'result': 'timed_out', 'timed_out': True}
            minimum = int(pending.get('min_ms') or self._settings.afk_hold_min_ms)
            maximum = int(pending.get('max_ms') or self._settings.afk_hold_max_ms)
            if int(hold_ms) < minimum:
                return {'result': 'too_short', 'retry': True}
            if int(hold_ms) > maximum:
                return {'result': 'too_long', 'retry': True}
            presence['afk_check'] = None
            presence['last_seen'] = current
            presence['afk_last_activity_at'] = current
            presence['afk_next_check_at'] = self._next_afk_check(current)
            return {'result': 'passed', 'passed': True}

    def active(self, beta_mode: bool | None = None) -> list[dict[str, Any]]:
        if beta_mode is None:
            beta_mode = self._is_beta_instance()
        now = time.time()
        with self._lock:
            self._prune_expired(now)
            rows = [
                dict(presence)
                for presence in self._presences.values()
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
