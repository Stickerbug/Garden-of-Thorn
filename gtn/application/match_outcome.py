"""Collect participant identities and the result used for match settlement."""

from collections.abc import Callable, Iterable, Mapping
from dataclasses import dataclass
from typing import Any, Literal


@dataclass(frozen=True)
class MatchParticipants:
    names: list[str]
    user_ids: list[int | str | None]
    registered_user_ids: list[int | str]
    profiles: list[Mapping[str, Any]]


@dataclass(frozen=True)
class MatchOutcome:
    winner_name: str
    winner_index: int | None
    winner_player_indices: list[int]
    winner_user_ids: list[int | str]
    result: Literal['win', 'draw']


def collect_match_participants(
    player_sids: Iterable[str],
    *,
    profile_for_sid: Callable[[str], Mapping[str, Any]],
) -> MatchParticipants:
    names = []
    user_ids = []
    profiles = []
    for sid in player_sids:
        profile = profile_for_sid(sid)
        names.append(profile.get('nickname', '?'))
        profiles.append(profile)
        uid = profile.get('user_id')
        user_ids.append(uid if uid is not None else None)

    registered_user_ids = []
    for profile in profiles:
        if profile.get('user_id'):
            registered_user_ids.append(profile['user_id'])
    return MatchParticipants(names, user_ids, registered_user_ids, profiles)


def resolve_match_outcome(engine: Any, participants: MatchParticipants) -> MatchOutcome:
    names = participants.names
    user_ids = participants.user_ids
    winner = getattr(engine, 'winner', None)
    if getattr(engine, 'winning_team', None) is not None and int(getattr(engine, 'winning_team', -1)) >= 0:
        winner_index = int(engine.winning_team)
        try:
            team_members = list(engine.teams[winner_index])
        except Exception:
            team_members = []
        winner_names = [names[i] for i in team_members if 0 <= i < len(names)]
        winner_player_indices = [i for i in team_members if 0 <= i < len(names)]
        winner_user_ids = [
            user_ids[i] for i in team_members if 0 <= i < len(user_ids) and user_ids[i] is not None
        ]
        winner_name = ' / '.join(winner_names) or f'team {winner_index + 1}'
        return MatchOutcome(winner_name, winner_index, winner_player_indices, winner_user_ids, 'win')

    if winner is None or winner == -1:
        return MatchOutcome('draw', None, [], [], 'draw')
    if isinstance(winner, int) and 0 <= winner < len(names):
        winner_name = names[winner]
        winner_user_ids = [user_ids[winner]] if 0 <= winner < len(user_ids) and user_ids[winner] is not None else []
        return MatchOutcome(winner_name, winner, [winner], winner_user_ids, 'win')
    return MatchOutcome(str(winner), None, [], [], 'win')
