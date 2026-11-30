"""Apply the legacy selected-seat overlay to an already authorized spectator frame."""

from collections.abc import Callable, Iterable, Mapping, Sequence
from typing import SupportsIndex, SupportsInt


SpectatorState = dict[str, object]
Perspective = str | bytes | bytearray | SupportsInt | SupportsIndex | None


def project_spectator_state(
    frame: Mapping[str, object],
    full_players: Sequence[SpectatorState],
    perspective: Perspective,
    *,
    mode: str,
    special_fields: Callable[[SpectatorState], SpectatorState],
    get_teammate: Callable[[int], int] | None = None,
    get_all_enemies: Callable[[int], Iterable[int]] | None = None,
) -> SpectatorState:
    """Return a fresh top-level state; nested snapshots are shared and read-only here."""
    base = dict(frame)
    try:
        seat = int(perspective or 0)
    except (TypeError, ValueError):
        seat = 0
    if seat < 0 or seat >= len(full_players):
        seat = 0
    base['spectate_perspective'] = seat
    if mode == '2v2' and len(full_players) >= 4:
        teammate_id = get_teammate(seat) if get_teammate is not None else (seat ^ 1)
        enemy_ids = (
            get_all_enemies(seat) if get_all_enemies is not None
            else [i for i in range(4) if i not in (seat, teammate_id)]
        )
        enemy_ids = [i for i in enemy_ids if 0 <= i < len(full_players)]
        if len(enemy_ids) < 2:
            enemy_ids = [i for i in range(len(full_players)) if i not in (seat, teammate_id)]
        base['you'] = full_players[seat]
        base['teammate'] = full_players[teammate_id] if 0 <= teammate_id < len(full_players) else {}
        base['opponent'] = full_players[enemy_ids[0]]
        base['opponent2'] = full_players[enemy_ids[1]]
        base['your_id'] = seat
        base['teammate_id'] = teammate_id
        base['enemy_ids'] = enemy_ids[:2]
        base['your_name'] = full_players[seat]['name']
        base['your_is_admin_player'] = full_players[seat].get('is_admin_player', False)
        base['your_special'] = special_fields(full_players[seat])
        teammate_payload = full_players[teammate_id] if 0 <= teammate_id < len(full_players) else {}
        base['teammate_name'] = teammate_payload.get('name', '?')
        base['teammate_is_admin_player'] = teammate_payload.get('is_admin_player', False)
        base['teammate_special'] = special_fields(teammate_payload)
        base['opponent_names'] = [full_players[enemy_ids[0]]['name'], full_players[enemy_ids[1]]['name']]
        base['opponent_admin_flags'] = [full_players[enemy_ids[0]].get('is_admin_player', False), full_players[enemy_ids[1]].get('is_admin_player', False)]
        base['opponent_specials'] = [special_fields(full_players[enemy_ids[0]]), special_fields(full_players[enemy_ids[1]])]
    elif len(full_players) >= 2:
        opponent_id = 1 - seat if seat in (0, 1) else 1
        base['you'] = full_players[seat]
        base['opponent'] = full_players[opponent_id]
        base['your_id'] = seat
        base['your_name'] = full_players[seat]['name']
        base['your_is_admin_player'] = full_players[seat].get('is_admin_player', False)
        base['your_special'] = special_fields(full_players[seat])
        base['opponent_name'] = full_players[opponent_id]['name']
        base['opponent_is_admin_player'] = full_players[opponent_id].get('is_admin_player', False)
        base['opponent_special'] = special_fields(full_players[opponent_id])
    return base
