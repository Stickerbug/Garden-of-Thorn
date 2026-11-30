"""Persist multiplayer settlement in the order used by match history."""

from collections.abc import Callable
from dataclasses import dataclass
from typing import Any

from .match_outcome import MatchOutcome, MatchParticipants


@dataclass(frozen=True)
class MatchSettlementPorts:
    save_match_summary: Callable[[dict[str, Any]], int]
    apply_match_penalty: Callable[..., Any]
    match_key: Callable[[Any], str]
    match_type: Callable[[Any], str]
    award_match_thorn_dew: Callable[[int, dict[str, Any]], dict[str, Any]]
    save_replay: Callable[[int, dict[str, Any]], int]
    increment_user_stats: Callable[[list[int | str], list[int | str], str], Any]
    notify_mod_unlocks: Callable[[Any], None]
    apply_gr_match_result: Callable[[int, dict[str, Any]], dict[str, Any]]
    process_match_achievements: Callable[[int, dict[str, Any]], dict[str, Any]]
    emit_achievement_unlocks: Callable[[Any, dict[str, Any]], None]
    add_user_play_seconds: Callable[[list[int | str], int], Any]
    draft_stats_mode: Callable[[Any], str]
    player_rank_tiers: Callable[[Any], list[int]]
    record_card_draft_win_result: Callable[..., Any]
    record_opening_event_win_result: Callable[..., Any]
    admin_event: Callable[[str, str], Any]


def persist_match_settlement(
    room: Any,
    engine: object,
    summary: dict[str, Any],
    history_entry: dict[str, Any],
    participants: MatchParticipants,
    outcome: MatchOutcome,
    player_draft_cards: list[list[Any]],
    *,
    replay_data: dict[str, Any],
    community_snapshots: list[dict[str, Any]],
    result: str,
    duration_seconds: int,
    valid_for_stats: bool,
    valid_for_ranking: bool,
    ranking_invalid_reason: str,
    ports: MatchSettlementPorts,
) -> None:
    """Save the match and replay, then apply their dependent results."""
    player_user_ids = participants.user_ids
    match_id = ports.save_match_summary(summary)
    summary['match_id'] = int(match_id)
    if summary['ended_by_surrender'] and duration_seconds < 60:
        for surrendered in summary['surrender_player_indices']:
            if 0 <= surrendered < len(player_user_ids) and player_user_ids[surrendered]:
                try:
                    ports.apply_match_penalty(
                        player_user_ids[surrendered], 'early_surrender',
                        f'reputation:early-surrender:{ports.match_key(room)}:{surrendered}',
                        ranked=ports.match_type(room) == 'ranked', match_id=match_id,
                    )
                except Exception as reputation_exc:
                    ports.admin_event('error', f'early surrender reputation failed: {reputation_exc}')
    try:
        dew_result = ports.award_match_thorn_dew(match_id, summary)
        summary['thorn_dew_result'] = dew_result
    except Exception as dew_exc:
        ports.admin_event('error', f'failed to award thorn dew: {dew_exc}')
    replay_id = ports.save_replay(
        match_id,
        {**summary, 'replay': replay_data, 'community_mod_snapshots': community_snapshots},
    )
    summary['replay_id'] = int(replay_id)
    history_entry['match_id'] = int(match_id)
    history_entry['replay_id'] = int(replay_id)

    should_update_stats = bool(valid_for_stats and getattr(engine, 'game_over', False) and room.mode in ('1v1', '2v2'))
    if should_update_stats:
        ports.increment_user_stats(participants.registered_user_ids, outcome.winner_user_ids, outcome.result)
        ports.notify_mod_unlocks(room)
    should_score_gr = bool(valid_for_ranking and getattr(engine, 'game_over', False) and room.mode in ('1v1', '2v2'))
    if should_score_gr:
        try:
            gr_result = ports.apply_gr_match_result(match_id, summary)
            summary['gr_result'] = gr_result
        except Exception as gr_exc:
            ports.admin_event('error', f'failed to apply GR result: {gr_exc}')
    elif getattr(engine, 'game_over', False) and room.mode in ('1v1', '2v2'):
        summary['gr_result'] = {
            'applied': False,
            'reason': ranking_invalid_reason or 'not_valid_for_ranking',
        }
    if result == 'finished' and getattr(engine, 'game_over', False):
        try:
            achievement_result = ports.process_match_achievements(match_id, summary)
            summary['achievement_result'] = achievement_result
            ports.emit_achievement_unlocks(room, achievement_result)
        except Exception as ach_exc:
            ports.admin_event('error', f'failed to process achievements: {ach_exc}')
    if result == 'finished' and getattr(engine, 'game_over', False):
        ports.add_user_play_seconds(participants.registered_user_ids, duration_seconds)
    if result == 'finished' and getattr(engine, 'game_over', False) and room.mode in ('1v1', '2v2'):
        ports.record_card_draft_win_result(
            ports.draft_stats_mode(room),
            player_draft_cards,
            outcome.winner_player_indices,
            'draw' if outcome.result == 'draw' else 'finished',
            player_rank_tiers=ports.player_rank_tiers(room),
        )
        ports.record_opening_event_win_result(
            ports.draft_stats_mode(room),
            summary.get('opening_event_ids_by_player') or [],
            outcome.winner_player_indices,
            'draw' if outcome.result == 'draw' else 'finished',
        )
