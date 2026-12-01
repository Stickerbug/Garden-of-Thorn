"""Record and restore the resources and statuses used by in-match rollback effects."""

from __future__ import annotations

from typing import Any, TYPE_CHECKING

if TYPE_CHECKING:
    from gtn.rules.game_engine_state import PlayerState


def record_resources(player: PlayerState) -> dict[str, int]:
    return {
        'health': int(getattr(player, 'health', 0) or 0),
        'elixir': int(getattr(player, 'elixir', 0) or 0),
        'magic': int(getattr(player, 'magic', 0) or 0),
    }


def record_turn_start(player: PlayerState) -> None:
    if player.__dict__.pop('_turn_start_snapshot_is_placeholder', False):
        player.prev_turn_start_snapshot = None
        player.prev_turn_start_statuses = None
    else:
        player.prev_turn_start_snapshot = dict(getattr(player, 'turn_start_snapshot', {}) or {}) or None
        statuses = getattr(player, 'turn_start_statuses', None)
        player.prev_turn_start_statuses = dict(statuses) if isinstance(statuses, dict) else None
    player.turn_start_snapshot = record_resources(player)
    # An empty snapshot clears current statuses on restore. None denotes an older match
    # without a stored status snapshot.
    player.turn_start_statuses = dict(getattr(player, 'custom_statuses', {}) or {})


def _restore_resources(player: PlayerState, snapshot: dict[str, Any], extra_elixir_loss: int) -> None:
    if not snapshot:
        snapshot = {'health': player.health, 'elixir': player.elixir, 'magic': player.magic}
    player.health = max(0, min(int(snapshot.get('health', player.health)), int(player.max_health)))
    player.elixir = max(0, min(
        int(snapshot.get('elixir', player.elixir)) - max(0, int(extra_elixir_loss or 0)),
        int(player.max_elixir),
    ))
    player.magic = max(0, min(int(snapshot.get('magic', player.magic)), int(player.max_magic)))


def restore_turn_start(player: PlayerState, extra_elixir_loss: int, *, use_previous: bool) -> None:
    snapshot = dict(getattr(player, 'turn_start_snapshot', {}) or {})
    statuses = getattr(player, 'turn_start_statuses', None)
    if use_previous:
        previous = getattr(player, 'prev_turn_start_snapshot', None)
        if isinstance(previous, dict) and previous:
            snapshot = dict(previous)
            previous_statuses = getattr(player, 'prev_turn_start_statuses', None)
            if isinstance(previous_statuses, dict):
                statuses = dict(previous_statuses)
    _restore_resources(player, snapshot, extra_elixir_loss)
    if isinstance(statuses, dict):
        player.custom_statuses = dict(statuses)


def restore_match_start(player: PlayerState, extra_elixir_loss: int) -> None:
    snapshot = dict(getattr(player, 'match_start_snapshot', {}) or {})
    _restore_resources(player, snapshot, extra_elixir_loss)
