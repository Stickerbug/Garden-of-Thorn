"""Collect achievement flags for live play and match settlement."""

from collections.abc import Callable, Iterable, Mapping, Sequence
from typing import Any, TypeVar


_EngineT = TypeVar('_EngineT')


def append_match_progress_flags(
    flags: list[str],
    ps: object,
    engine: _EngineT,
    pidx: int,
    *,
    get_mode: Callable[[], object],
    duel_double_resources: Callable[[_EngineT, int], bool],
) -> None:
    """Append in lookup order, leaving earlier flags intact if a check raises.

    Read mode at the resource check: live collection reads the room there,
    whereas final collection supplies its already-captured mode.
    """
    if int(getattr(ps, 'achievement_max_single_damage_dealt', 0) or 0) >= 60:
        flags.append('flag_one_hit_60')
    if int(getattr(ps, 'achievement_max_cards_played_turn', 0) or 0) >= 15:
        flags.append('flag_15_cards_turn')
    if int(getattr(ps, 'achievement_max_turn_elixir_gained', 0) or 0) >= 15:
        flags.append('flag_15e_turn')
    if int(getattr(ps, 'achievement_total_healed', 0) or 0) >= 100:
        flags.append('flag_heal_100')
    if int(getattr(ps, 'achievement_max_same_instance_plays', 0) or 0) >= 7:
        flags.append('flag_same_card_10')
    if int(getattr(ps, 'achievement_max_same_name_streak', 0) or 0) >= 5:
        flags.append('flag_same_name_streak_5')
    if int(getattr(ps, 'achievement_max_enemy_fire', 0) or 0) >= 30:
        flags.append('flag_fire_30')
    if int(getattr(ps, 'achievement_max_enemy_poison', 0) or 0) >= 30:
        flags.append('flag_poison_30')
    if int(getattr(ps, 'achievement_max_enemy_status_types', 0) or 0) >= 6:
        flags.append('flag_enemy_6_statuses')
    if int(getattr(ps, 'achievement_equipment_destroyed', 0) or 0) >= 7:
        flags.append('flag_equipment_destroy_7')
    if int(getattr(ps, 'achievement_counter_successes', 0) or 0) >= 6:
        flags.append('flag_counter_6')
    if int(getattr(ps, 'achievement_max_enemy_poison_fire_min', 0) or 0) >= 15:
        flags.append('flag_poison_fire_dual_15')
    if int(getattr(ps, 'achievement_max_enemy_fire_frost_dual', 0) or 0) >= 30:
        flags.append('flag_fire_frost_dual')
    if int(getattr(ps, 'achievement_min_enemy_card_total', 999999) or 999999) <= 10:
        flags.append('flag_enemy_cards_10')
    if get_mode() != '2v2' and (
        bool(getattr(ps, 'achievement_team_double_resources', False))
        or duel_double_resources(engine, pidx)
    ):
        flags.append('flag_team_double_resources')
    if int(getattr(ps, 'achievement_max_enemy_attack_blocked', 0) or 0) >= 5:
        flags.append('flag_enemy_attack_blocked_5')
    if int(getattr(ps, 'achievement_max_untargetable', 0) or 0) >= 3:
        flags.append('flag_untargetable_3')
    if int(getattr(ps, 'achievement_max_equipment_count', 0) or 0) >= 4:
        flags.append('flag_max_equipment_5')
    if int(getattr(ps, 'achievement_max_armor', 0) or 0) >= 20:
        flags.append('flag_armor_20')
    if bool(getattr(ps, 'achievement_self_caused_death', False)):
        flags.append('flag_self_caused_death')
    if int((getattr(ps, 'custom_vars', {}) or {}).get('achievement_creative_mode_mana_pool', 0) or 0) > 0:
        flags.append('flag_creative_mode_mana_pool')


def build_match_achievement_flags(
    room: Any,
    player_user_ids: Sequence[int | str | None] | None,
    winner_player_indices: Iterable[int | str] | None,
    *,
    qualifies_backwater_achievement: Callable[[str, bool, object], bool],
    duel_double_resources: Callable[[Any, int], bool],
    admin_event: Callable[..., object],
) -> dict[str, list[str]]:
    """Collect flags for settlement in the order in which the match checks them."""
    flags = {}
    try:
        engine = getattr(room, 'engine', None)
        if engine is None:
            return flags
        mode = getattr(room, 'mode', '')
        winner_set = {int(v) for v in (winner_player_indices or [])}
        for pidx in range(len(player_user_ids or [])):
            if not (0 <= pidx < len(player_user_ids)):
                continue
            uid = player_user_ids[pidx]
            if uid is None:
                continue
            user_flags = []
            ps = engine.players[pidx] if hasattr(engine, 'players') and pidx < len(engine.players) else None
            is_winner = pidx in winner_set
            if qualifies_backwater_achievement(mode, is_winner, ps):
                user_flags.append('flag_backwater_win')
            if ps is not None:
                try:
                    engine._note_achievement_status_peak(pidx)
                except Exception:
                    pass
                try:
                    min_health = int(getattr(ps, 'achievement_min_health', getattr(ps, 'health', 999)) or 999)
                except (TypeError, ValueError):
                    min_health = 999
                try:
                    start_health = int((getattr(ps, 'match_start_snapshot', {}) or {}).get('health', getattr(ps, 'max_health', 0)) or 0)
                except (TypeError, ValueError):
                    start_health = 0
                try:
                    final_health = int(getattr(ps, 'health', 0) or 0)
                except (TypeError, ValueError):
                    final_health = 0
                if is_winner and min_health <= 5 and not bool(getattr(ps, 'achievement_invincible_triggered', False)):
                    user_flags.append('flag_one_hp_win')
                if is_winner and (ps.custom_vars.get('achievement_revive_leaf_win')
                                  or getattr(ps, 'achievement_yggdrasil_revived', False)):
                    user_flags.append('flag_revive_leaf_win')
                enemy_defeated_for_win = False
                try:
                    if mode == '2v2' and hasattr(engine, 'team_of'):
                        own_team = engine.team_of(pidx)
                        enemy_indices = [
                            idx for idx in range(len(engine.players))
                            if idx != pidx and engine.team_of(idx) != own_team
                        ]
                    else:
                        enemy_indices = [idx for idx in range(len(engine.players)) if idx != pidx]
                    enemy_defeated_for_win = any(
                        int(getattr(engine.players[idx], 'health', 1) or 0) <= 0
                        for idx in enemy_indices
                    )
                except Exception:
                    enemy_defeated_for_win = False
                if is_winner and enemy_defeated_for_win and not bool(getattr(ps, 'achievement_played_thorn', False)):
                    user_flags.append('flag_no_thorn_win')
                if is_winner and final_health >= start_health > 0:
                    user_flags.append('flag_a_plus_win')
                if is_winner and min_health >= start_health > 0 and int(getattr(engine, 'round_num', 0) or 0) >= 5:
                    user_flags.append('flag_first_five_rounds_clean')
                if is_winner and int(getattr(engine, 'round_num', 0) or 0) <= 4:
                    user_flags.append('flag_blitz_win')
                append_match_progress_flags(
                    user_flags,
                    ps,
                    engine,
                    pidx,
                    get_mode=lambda: mode,
                    duel_double_resources=duel_double_resources,
                )
                if is_winner and mode == '1v1':
                    enemies = [eid for eid in range(len(engine.players)) if eid != pidx]
                    if any(int(getattr(engine.players[eid], 'health', 1) or 0) == 0 for eid in enemies):
                        user_flags.append('flag_perfect_zero_win')
                    if (
                        any(int(getattr(engine.players[eid], 'health', 1) or 0) <= 0 for eid in enemies)
                        and int(getattr(ps, 'elixir', 0) or 0) == 0
                        and int(getattr(ps, 'magic', 0) or 0) == 0
                    ):
                        user_flags.append('flag_1v1_zero_resources_win')
                if is_winner and mode == '2v2' and hasattr(engine, 'teams') and hasattr(engine, 'team_of'):
                    try:
                        team = engine.teams[engine.team_of(pidx)]
                        if any(
                            mate != pidx
                            and getattr(engine.players[mate], 'achievement_death_round', None) is not None
                            and int(getattr(engine.players[mate], 'achievement_death_round')) <= 6
                            for mate in team
                        ):
                            user_flags.append('flag_last_one_win')
                    except Exception:
                        pass
            flags[str(uid)] = user_flags
    except Exception as exc:
        admin_event('error', f'achievement flag collection failed: {exc}')
    return flags


def achievement_duel_double_resources(engine: Any, pidx: int) -> bool:
    """Record the legacy double-resource milestone for a two-seat engine."""
    try:
        if engine is None or len(getattr(engine, 'players', []) or []) != 2:
            return False
        if pidx not in (0, 1):
            return False
        enemy_idx = 1 - int(pidx)

        def _stat(idx, attr):
            try:
                return max(0, int(getattr(engine.players[idx], attr, 0) or 0))
            except (TypeError, ValueError):
                return 0

        achieved = (
            _stat(pidx, 'health') >= 2 * _stat(enemy_idx, 'health')
            and _stat(pidx, 'elixir') >= 2 * _stat(enemy_idx, 'elixir')
            and _stat(pidx, 'magic') >= 2 * _stat(enemy_idx, 'magic')
        )
        if achieved:
            try:
                engine.players[pidx].achievement_team_double_resources = True
            except Exception:
                pass
        return achieved
    except Exception:
        return False


LIVE_ACHIEVEMENT_FLAGS = {
    'flag_one_hit_60',
    'flag_15_cards_turn',
    'flag_15e_turn',
    'flag_heal_100',
    'flag_same_card_10',
    'flag_same_name_streak_5',
    'flag_fire_30',
    'flag_poison_30',
    'flag_enemy_6_statuses',
    'flag_equipment_destroy_7',
    'flag_counter_6',
    'flag_poison_fire_dual_15',
    'flag_fire_frost_dual',
    'flag_enemy_cards_10',
    'flag_team_double_resources',
    'flag_enemy_attack_blocked_5',
    'flag_untargetable_3',
    'flag_max_equipment_5',
    'flag_armor_20',
    'flag_self_caused_death',
    'flag_creative_mode_mana_pool',
}


def build_live_achievement_flags(
    room: Any,
    *,
    room_player_profile: Callable[[Any, str], Mapping[str, Any]],
    duel_double_resources: Callable[[Any, int], bool],
    admin_event: Callable[..., object],
) -> dict[str, list[str]]:
    """Collect progress flags for the currently registered seats in an active match."""
    flags = {}
    try:
        engine = getattr(room, 'engine', None)
        if engine is None or getattr(engine, 'game_over', False):
            return flags
        for pidx, psid in enumerate(getattr(room, 'player_sids', []) or []):
            profile = room_player_profile(room, psid)
            uid = profile.get('user_id')
            if uid is None:
                continue
            ps = engine.players[pidx] if hasattr(engine, 'players') and pidx < len(engine.players) else None
            if ps is None:
                continue
            try:
                engine._note_achievement_status_peak(pidx)
            except Exception:
                pass
            user_flags = []
            append_match_progress_flags(
                user_flags,
                ps,
                engine,
                pidx,
                get_mode=lambda: getattr(room, 'mode', ''),
                duel_double_resources=duel_double_resources,
            )
            if user_flags:
                flags[str(int(uid))] = user_flags
    except Exception as exc:
        admin_event('error', f'live achievement flag collection failed: {exc}', room_id=getattr(room, 'room_id', None))
    return flags
