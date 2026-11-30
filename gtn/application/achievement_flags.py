"""Shared progress flags for live and final match achievement collection."""

from collections.abc import Callable
from typing import TypeVar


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
