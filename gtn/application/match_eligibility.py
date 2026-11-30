"""Eligibility for ranked entry, terminal scoring and match statistics."""

from collections.abc import Callable, Iterable, Mapping
from dataclasses import dataclass
from typing import Any


@dataclass(frozen=True)
class MatchEligibilityPorts:
    player_profile: Callable[[Any, str], Mapping[str, Any]]
    match_type: Callable[[Any], str]
    ranked_admission: Callable[..., tuple[bool, str]]
    side_action_counts: Callable[[Any], list[int]]
    wall_time: Callable[[], float]
    minimum_duration: Callable[[], float]
    minimum_actions_per_side: Callable[[], int]


def room_valid_actions_by_side(room: Any) -> list[int]:
    counts = getattr(room, '_valid_action_counts', {}) or {}
    if getattr(room, 'mode', '') == '2v2' and hasattr(getattr(room, 'engine', None), 'teams'):
        return [
            sum(int(counts.get(pidx, 0)) for pidx in team)
            for team in getattr(room.engine, 'teams', [[0, 1], [2, 3]])
        ]
    return [int(counts.get(0, 0)), int(counts.get(1, 0))]


def ranked_admission(
    participants: Iterable[Mapping[str, Any]] | None,
    *,
    check_reputation: bool,
    check_availability: bool,
    ranked_is_open: Callable[[], bool],
    reputation_value: Callable[[Mapping[str, Any]], int],
) -> tuple[bool, str]:
    if check_availability and not ranked_is_open():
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
                value = reputation_value(meta)
            except Exception:
                return False, 'reputation_unavailable'
            if value < 40:
                return False, 'low_reputation'
    return True, ''


def _activity_rejection(room: Any, ports: MatchEligibilityPorts) -> str:
    if bool(getattr(room, '_ended_by_surrender', False)):
        return ''
    started_ts = getattr(room, 'started_at', None) or getattr(room, 'created_at', ports.wall_time())
    if ports.wall_time() - started_ts < ports.minimum_duration():
        return 'too_short'
    side_counts = ports.side_action_counts(room)
    if len(side_counts) < 2 or any(count < ports.minimum_actions_per_side() for count in side_counts[:2]):
        return 'not_enough_actions'
    return ''


def ranked_result_eligibility(
    room: Any, result: str, *, ports: MatchEligibilityPorts,
) -> tuple[bool, str]:
    if not room or str(result) != 'finished':
        return False, 'abnormal_result'
    if getattr(room, 'ai_match', False):
        return False, 'phelren_ai_match'
    if ports.match_type(room) != 'ranked':
        return False, 'casual_match'
    if not getattr(getattr(room, 'engine', None), 'game_over', False):
        return False, 'not_game_over'
    participant_meta = [ports.player_profile(room, psid) for psid in getattr(room, 'player_sids', [])]
    eligible, reason = ports.ranked_admission(
        participant_meta, check_reputation=False, check_availability=False,
    )
    if not eligible:
        return False, reason
    rejection = _activity_rejection(room, ports)
    return not rejection, rejection


def match_stats_eligibility(room: Any, result: str, *, ports: MatchEligibilityPorts) -> bool:
    if not room or str(result) != 'finished':
        return False
    if not getattr(getattr(room, 'engine', None), 'game_over', False):
        return False
    if getattr(room, 'ai_match', False):
        return False
    if getattr(room, 'mode', '') not in ('1v1', '2v2'):
        return False
    participant_meta = [ports.player_profile(room, psid) for psid in getattr(room, 'player_sids', [])]
    if not any(meta.get('is_registered_user') for meta in participant_meta):
        return False
    if any(meta.get('entertainment_mods') for meta in participant_meta):
        return False
    return not _activity_rejection(room, ports)
