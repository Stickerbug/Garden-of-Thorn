"""Select reconnect candidates from caller-owned rooms while the caller holds its lock."""

from collections.abc import Callable, Mapping
from dataclasses import dataclass
from typing import Protocol


class _ReconnectCandidateFinder(Protocol):
    def __call__(self, nickname='', user_id=None, account_player_id='', beta_mode=False,
                 desired_room_id=None, desired_match_key='') -> tuple[object | None, str | None]: ...


@dataclass(frozen=True)
class ReconnectCandidatePorts:
    """Borrow live registries and keep the host's replaceable call sites late-bound."""

    rooms: Callable[[], Mapping[int, object]]
    players: Callable[[], Mapping[str, object]]
    normalize_username_key: Callable[[object], str]
    room_match_key: Callable[[object], str]
    room_can_offer_reconnect: Callable[[object, bool], bool]
    profile_slot_is_reconnectable: Callable[[object, str, object], bool]
    room_sort_ts: Callable[[object], float]
    find_reconnect_candidate_locked: Callable[[], _ReconnectCandidateFinder]


def _matches_identity(record: Mapping[str, object], user_id: object, account_player_id: str,
                      name_key: str, normalize_username_key: Callable[[object], str]) -> bool | str:
    return (
        (user_id and record.get('user_id') == user_id)
        or (account_player_id and str(record.get('account_player_id') or '') == account_player_id)
        or (name_key and normalize_username_key(record.get('nickname', '')) == name_key)
    )


class ReconnectCandidates:
    """Read-only selection; the host owns session mutation, timers and delivery."""

    def __init__(self, ports: ReconnectCandidatePorts) -> None:
        self._ports = ports

    def has_reconnect_candidate_locked(self, nickname='', user_id=None, account_player_id='', beta_mode=False,
                                       desired_room_id=None, desired_match_key=''):
        room, old_sid = self._ports.find_reconnect_candidate_locked()(
            nickname=nickname,
            user_id=user_id,
            account_player_id=account_player_id,
            beta_mode=beta_mode,
            desired_room_id=desired_room_id,
            desired_match_key=desired_match_key,
        )
        return bool(room and old_sid)

    def _room_can_offer_reconnect(self, room, beta_mode=False):
        if not room or bool(getattr(room, 'beta_mode', False)) != bool(beta_mode):
            return False
        engine = getattr(room, 'engine', None)
        if engine is None or getattr(engine, 'game_over', False) or getattr(engine, 'phase', '') == 'game_over':
            return False
        return True

    def _profile_slot_is_reconnectable(self, room, profile_sid, profile):
        if not isinstance(profile, dict) or profile_sid in self._ports.players():
            return False
        try:
            pidx = int(profile.get('player_index', -1))
        except Exception:
            pidx = -1
        current_sids = list(getattr(room, 'player_sids', []) or [])
        if pidx < 0 or pidx >= len(current_sids):
            return False
        current_sid = current_sids[pidx]
        # A profile is only a reconnect hint for its original empty slot.  If the
        # slot is already occupied by an online sid, this is stale finished-match
        # metadata and must not steal reconnect from a current match.
        return current_sid == profile_sid or current_sid not in self._ports.players()

    def _room_sort_ts(self, room):
        for attr in ('started_at', 'created_at'):
            try:
                value = float(getattr(room, attr, 0) or 0)
                if value > 0:
                    return value
            except Exception:
                pass
        try:
            return float(getattr(room, 'room_id', 0) or 0)
        except Exception:
            return 0.0

    def find_reconnect_candidate_locked(self, nickname='', user_id=None, account_player_id='', beta_mode=False,
                                        desired_room_id=None, desired_match_key=''):
        name_key = self._ports.normalize_username_key(nickname or '')
        account_player_id = str(account_player_id or '')
        desired_match_key = str(desired_match_key or '').strip()
        try:
            desired_room_id = int(desired_room_id) if desired_room_id not in (None, '') else None
        except (TypeError, ValueError):
            desired_room_id = None
        candidates = []
        for room in self._ports.rooms().values():
            if not self._ports.room_can_offer_reconnect(room, beta_mode):
                continue
            if desired_room_id is not None and int(getattr(room, 'room_id', -1)) != desired_room_id:
                continue
            valid_match_keys = {
                self._ports.room_match_key(room),
                f'room:{getattr(room, "room_id", "")}',
            }
            if desired_match_key and desired_match_key not in valid_match_keys:
                continue
            room_ts = self._ports.room_sort_ts(room)
            for dc_sid, dc_info in list(getattr(room, 'disconnected_players', {}).items()):
                if not _matches_identity(dc_info, user_id, account_player_id, name_key, self._ports.normalize_username_key):
                    continue
                try:
                    disconnect_ts = float(dc_info.get('disconnect_time') or 0)
                except Exception:
                    disconnect_ts = 0.0
                candidates.append((2, disconnect_ts, room_ts, getattr(room, 'room_id', 0), room, dc_sid))
            for profile_sid, profile in list(getattr(room, 'player_profiles', {}).items()):
                if not self._ports.profile_slot_is_reconnectable(room, profile_sid, profile):
                    continue
                if not _matches_identity(profile, user_id, account_player_id, name_key, self._ports.normalize_username_key):
                    continue
                try:
                    disconnect_ts = float(profile.get('disconnect_time') or 0)
                except Exception:
                    disconnect_ts = 0.0
                candidates.append((1, disconnect_ts, room_ts, getattr(room, 'room_id', 0), room, profile_sid))
        if not candidates:
            return None, None
        candidates.sort(key=lambda item: (item[0], item[1], item[2], item[3]), reverse=True)
        return candidates[0][4], candidates[0][5]
