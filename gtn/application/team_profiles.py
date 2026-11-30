"""Add the public profile fields for one seat in a team match."""

from collections.abc import Callable, Mapping, Sequence
from typing import Any


PlayerProfile = tuple[str, bool, Mapping[str, Any]]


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
