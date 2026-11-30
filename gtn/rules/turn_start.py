"""First common turn-start phase, after a mode's own V2 entry checks."""

from __future__ import annotations

from typing import Protocol


class _Participant(Protocol):
    untargetable: int


class _TurnStartEngine(Protocol):
    def _apply_jungle_turn_start_statuses(self, player_id: int, /) -> None: ...
    def _apply_declared_status_decay(self, player_id: int, timing: str, /) -> None: ...
    def _run_zone_owner_turn_start_events(self, player_id: int, /) -> None: ...
    def _run_timed_effects_for_turn(self, player_id: int, /) -> None: ...
    def pn(self, player_id: int, /) -> str: ...
    def log_msg(self, msg: str, /) -> None: ...


def apply_common_turn_start(engine: _TurnStartEngine, player_id: int, player: _Participant) -> None:
    """Settle the first status, owner-zone, timer and targetability pass in order.

    Keep the participant selected by the caller before mode hooks run. The
    mode owns V2 stops, later re-drains, shovel cleanup, equipment and draws.
    There is no stop check between these steps: the old pass still completed
    when an effect in it opened a choice.
    """
    engine._apply_jungle_turn_start_statuses(player_id)
    # Declared decay follows the earlier V2 and Jungle effects.
    engine._apply_declared_status_decay(player_id, 'turn_start')
    engine._run_zone_owner_turn_start_events(player_id)
    engine._run_timed_effects_for_turn(player_id)
    # Ordinary and URF targetability expires with the same layer and log convention.
    untargetable_layers = max(0, int(getattr(player, 'untargetable', 0) or 0))
    if untargetable_layers > 0:
        player.untargetable = max(0, untargetable_layers - 1)
        if player.untargetable <= 0:
            engine.log_msg(f"{engine.pn(player_id)}的不可选中效果结束")
