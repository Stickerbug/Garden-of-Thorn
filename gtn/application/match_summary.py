"""Build the administrative history entry and multiplayer match summary."""

import copy
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass
from datetime import datetime, timezone
from typing import Any

from .match_mode import room_special_modes
from .match_outcome import MatchOutcome, MatchParticipants


@dataclass(frozen=True)
class MatchSummaryPorts:
    wall_time: Callable[[], float]
    iso_now: Callable[[], str]
    ranking_eligibility: Callable[[Any, str], tuple[bool, str]]
    stats_eligibility: Callable[[Any, str], bool]
    match_payload: Callable[[Any], Mapping[str, Any]]
    match_key: Callable[[Any], str]
    player_card_skin: Callable[[str, Any], Any]
    valid_actions_by_side: Callable[[Any], list[int]]
    capture_summary: Callable[[Any], Any]
    player_rank_tiers: Callable[[Any], list[int]]
    achievement_flags: Callable[[Any, Sequence[int | str | None], list[int]], dict[str, Any]]


@dataclass(frozen=True)
class MatchRecord:
    history_entry: dict[str, Any]
    summary: dict[str, Any]
    player_draft_cards: list[list[Any]]


def _iso_timestamp(timestamp: float) -> str:
    return datetime.fromtimestamp(timestamp, timezone.utc).isoformat(timespec='seconds').replace('+00:00', 'Z')


def build_match_record(
    room: Any,
    engine: Any,
    participants: MatchParticipants,
    outcome: MatchOutcome,
    result: str,
    *,
    append_history: Callable[[dict[str, Any]], None],
    ports: MatchSummaryPorts,
) -> MatchRecord:
    """Publish the history entry before gathering the detailed settlement summary."""
    names = participants.names
    player_user_ids = participants.user_ids
    started_ts = getattr(room, 'started_at', None) or getattr(room, 'created_at', ports.wall_time())
    created_at = _iso_timestamp(getattr(room, 'created_at', ports.wall_time()))
    started_at = _iso_timestamp(started_ts)
    ended_at = ports.iso_now()
    duration_seconds = int(ports.wall_time() - started_ts)
    first_meta = participants.profiles[0] if participants.profiles else {}
    room_match_profile = getattr(room, 'match_mod_profile', {}) or {}
    if room_match_profile:
        first_meta = {
            **first_meta,
            'disabled_mods': list(room_match_profile.get('disabled_mods', []) or []),
            'mods_hash': room_match_profile.get('mods_hash', '') or '',
            'loadout_hash': room_match_profile.get('loadout_hash', '') or '',
            'mods_list': list(room_match_profile.get('mods_list', []) or []),
            'entertainment_mods': list(room_match_profile.get('entertainment_mods', []) or []),
            'mod_source': room_match_profile.get('mod_source', 'official') or 'official',
            'community_mod_url': room_match_profile.get('community_mod_url', '') or '',
            'community_mod_hash': room_match_profile.get('community_mod_hash', '') or '',
            'community_mod_name': room_match_profile.get('community_mod_name', '') or '',
            'community_mods': list(room_match_profile.get('community_mods', []) or []),
        }
    mod_source = first_meta.get('mod_source', 'official')
    mod_hash = first_meta.get('loadout_hash') or first_meta.get('community_mod_hash') or first_meta.get('mods_hash') or ''
    community_mod_url = first_meta.get('community_mod_url', '')
    community_mod_name = first_meta.get('community_mod_name', '')
    community_mods = first_meta.get('community_mods', []) if isinstance(first_meta.get('community_mods', []), list) else []
    entertainment_mods = list(first_meta.get('entertainment_mods', []) or [])
    valid_for_ranking, ranking_invalid_reason = ports.ranking_eligibility(room, result)
    valid_for_stats = ports.stats_eligibility(room, result)
    history_entry = {
        'time': ports.iso_now(),
        'room_id': room.room_id,
        'mode': room.mode,
        **ports.match_payload(room),
        'special_modes': room_special_modes(room),
        'players': names,
        'winner': outcome.winner_name,
        'round': getattr(engine, 'round_num', 0),
        'phase': getattr(engine, 'phase', ''),
        'result': result,
        'created_at': created_at,
        'started_at': started_at,
        'ended_at': ended_at,
        'duration_seconds': duration_seconds,
        'valid_for_ranking': valid_for_ranking,
        'valid_for_stats': valid_for_stats,
        'ended_by_surrender': bool(getattr(room, '_ended_by_surrender', False)),
        'ranking_invalid_reason': ranking_invalid_reason,
        'entertainment_mods': entertainment_mods,
    }
    append_history(history_entry)
    summary = {
        'room_id': room.room_id,
        'match_key': ports.match_key(room),
        'mode': room.mode,
        **ports.match_payload(room),
        'special_modes': room_special_modes(room),
        'players': names,
        'player_card_skins': [ports.player_card_skin(psid, room) for psid in room.player_sids],
        'player_ids': player_user_ids,
        'teams': copy.deepcopy(getattr(engine, 'teams', [[0], [1]])),
        'surrender_player_indices': list(getattr(room, '_surrender_player_indices', []) or []),
        'winner_name': outcome.winner_name,
        'winner_user_ids': outcome.winner_user_ids,
        'winner_index': outcome.winner_index,
        'rounds': getattr(engine, 'round_num', 0),
        'phase': getattr(engine, 'phase', ''),
        'result': outcome.result if result == 'finished' else result,
        'started_at': started_at,
        'ended_at': ended_at,
        'duration_seconds': duration_seconds,
        'mod_source': mod_source,
        'mod_hash': mod_hash,
        'community_mod_url': community_mod_url,
        'community_mod_name': community_mod_name,
        'community_mods': community_mods,
        'entertainment_mods': entertainment_mods,
        'valid_for_ranking': valid_for_ranking,
        'valid_for_stats': valid_for_stats,
        'ended_by_surrender': bool(getattr(room, '_ended_by_surrender', False)),
        'ranking_invalid_reason': ranking_invalid_reason,
        'valid_action_counts': getattr(room, '_valid_action_counts', {}) or {},
        'valid_action_counts_by_side': ports.valid_actions_by_side(room),
        'ai_training_capture': ports.capture_summary(room),
    }
    player_draft_cards = add_match_summary_stats(summary, engine, len(names), player_user_ids)
    summary['winner_player_indices'] = outcome.winner_player_indices
    # 保存对局时段位快照，历史统计重建可保持与实时写入相同的段位维度。
    summary['player_rank_tiers'] = ports.player_rank_tiers(room)
    summary['achievement_flags_by_user'] = ports.achievement_flags(room, player_user_ids, outcome.winner_player_indices)
    return MatchRecord(history_entry, summary, player_draft_cards)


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
