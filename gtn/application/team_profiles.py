"""Add the public profile fields for one seat in a live match."""

from collections.abc import Callable, Mapping, Sequence
from typing import Any


PlayerProfile = tuple[str, bool, Mapping[str, Any]]


def add_duel_profile_fields(
    state: dict[str, Any],
    player_sids: Sequence[str],
    viewer_sid: str,
    viewer_index: int,
    profile_for_sid: Callable[[str], PlayerProfile],
    *,
    include_opponent_lists: bool = False,
) -> None:
    opponent_index = 1 - viewer_index
    opponent_sid = player_sids[opponent_index]
    if include_opponent_lists:
        state['enemy_ids'] = [opponent_index]
    (
        state['opponent_name'], state['opponent_is_admin_player'], state['opponent_special'],
    ) = profile_for_sid(opponent_sid)
    if include_opponent_lists:
        state['opponent_names'] = [state['opponent_name']]
        state['opponent_admin_flags'] = [state['opponent_is_admin_player']]
        state['opponent_specials'] = [state['opponent_special']]
    state['your_name'], state['your_is_admin_player'], state['your_special'] = profile_for_sid(viewer_sid)


def add_team_profile_fields(
    state: dict[str, Any],
    player_sids: Sequence[str],
    viewer_sid: str,
    teammate_id: int,
    enemy_ids: Sequence[int],
    profile_for_sid: Callable[[str], PlayerProfile],
) -> None:
    state['your_name'], state['your_is_admin_player'], state['your_special'] = profile_for_sid(viewer_sid)
    if 0 <= teammate_id < len(player_sids):
        teammate_sid = player_sids[teammate_id]
        (
            state['teammate_name'], state['teammate_is_admin_player'], state['teammate_special'],
        ) = profile_for_sid(teammate_sid)
    state['opponent_names'] = []
    state['opponent_admin_flags'] = []
    state['opponent_specials'] = []
    for enemy_id in enemy_ids:
        if enemy_id < len(player_sids):
            name, is_admin, special = profile_for_sid(player_sids[enemy_id])
            state['opponent_names'].append(name)
            state['opponent_admin_flags'].append(is_admin)
            state['opponent_specials'].append(special)
