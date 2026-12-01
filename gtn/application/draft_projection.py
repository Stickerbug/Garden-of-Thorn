"""The draft progress fields shared by full and lightweight seat updates."""

from __future__ import annotations

from typing import Any, TYPE_CHECKING

if TYPE_CHECKING:
    from game_engine import GameEngine


def draft_progress_payload(
    engine: GameEngine, seat: int, mode: str, default_total: int,
) -> dict[str, Any]:
    target_count = getattr(engine, 'draft_target_count', None)
    total_rounds = target_count(seat) if target_count else default_total
    others = range(4) if mode == '2v2' else (1 - seat,)
    picks_count = {}
    status = {}
    totals = {}
    for other in others:
        if other == seat:
            continue
        picks_count[other] = len(engine.draft_picks[other])
        status[other] = engine.get_player_status(other)
        totals[other] = target_count(other) if target_count else default_total
    return {
        'round': len(engine.draft_picks[seat]) + 1,
        'total_rounds': total_rounds,
        'others_picks_count': picks_count,
        'others_status': status,
        'others_total_rounds': totals,
        'opponent_picks_count': next(iter(picks_count.values()), 0) if mode != '2v2' else 0,
    }
