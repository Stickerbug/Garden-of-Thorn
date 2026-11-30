"""Project terminal engine statistics into the match summary."""

from collections.abc import Sequence
from typing import Any


def collect_opening_event_ids(engine: Any, seat_count: int) -> list[str]:
    return [
        str(event_id) if event_id is not None else ''
        for event_id in (getattr(engine, 'opening_event_picks', []) or [])[:seat_count]
    ]


def add_match_summary_stats(
    summary: dict[str, Any],
    engine: Any,
    seat_count: int,
    player_user_ids: Sequence[int | str | None],
) -> list[list[Any]]:
    """Append per-seat and per-user statistics and return the recorded draft picks."""
    cards_played_by_player = []
    dodge_damage_prevented_by_player = []
    damage_output_by_player = []
    achievement_metric_deltas_by_user = {}
    for pidx in range(seat_count):
        try:
            card_plays = max(0, int(engine.achievement_total_card_plays(pidx)))
        except Exception:
            ps = engine.players[pidx] if pidx < len(getattr(engine, 'players', []) or []) else None
            card_plays = max(0, int(getattr(ps, 'achievement_total_card_plays', 0) or 0)) if ps else 0
        cards_played_by_player.append(card_plays)
        ps = engine.players[pidx] if pidx < len(getattr(engine, 'players', []) or []) else None
        dodge_prevented = max(
            0,
            int(getattr(ps, 'achievement_dodge_damage_prevented', 0) or 0),
        ) if ps else 0
        dodge_damage_prevented_by_player.append(dodge_prevented)
        damage_output = max(
            0,
            int(getattr(ps, 'achievement_total_damage_output', 0) or 0),
        ) if ps else 0
        damage_output_by_player.append(damage_output)
        uid = player_user_ids[pidx] if pidx < len(player_user_ids) else None
        if uid is None:
            continue
        if card_plays > 0 or dodge_prevented > 0 or damage_output > 0:
            user_metrics = achievement_metric_deltas_by_user.setdefault(str(uid), {})
            if card_plays > 0:
                user_metrics['cards_played_total'] = int(user_metrics.get('cards_played_total', 0) or 0) + card_plays
            if dodge_prevented > 0:
                user_metrics['dodge_damage_prevented_total'] = (
                    int(user_metrics.get('dodge_damage_prevented_total', 0) or 0)
                    + dodge_prevented
                )
            if damage_output > 0:
                user_metrics['damage_output_total'] = (
                    int(user_metrics.get('damage_output_total', 0) or 0)
                    + damage_output
                )
    summary['cards_played_by_player'] = cards_played_by_player
    summary['dodge_damage_prevented_by_player'] = dodge_damage_prevented_by_player
    summary['damage_output_by_player'] = damage_output_by_player
    summary['achievement_metric_deltas_by_user'] = achievement_metric_deltas_by_user
    raw_draft_picks = getattr(engine, 'draft_picks', []) or []
    player_draft_cards = []
    for pidx in range(seat_count):
        if isinstance(raw_draft_picks, dict):
            cards = raw_draft_picks.get(pidx, raw_draft_picks.get(str(pidx), []))
        elif pidx < len(raw_draft_picks):
            cards = raw_draft_picks[pidx]
        else:
            cards = []
        player_draft_cards.append(list(cards or []) if isinstance(cards, (list, tuple, set)) else [])
    summary['draft_card_ids_by_player'] = player_draft_cards
    summary['opening_event_ids_by_player'] = collect_opening_event_ids(engine, seat_count)
    return player_draft_cards
