"""Equipment contributions to the per-card draw damage settlement."""

from __future__ import annotations

from typing import TYPE_CHECKING

from gtn.rules.card_declarations import equipment_projection_declaration

if TYPE_CHECKING:
    from game_engine import GameEngine
    from gtn.rules.game_engine_state import EquipmentInstance


DRAW_DAMAGE_TOTALS = '_equipment_draw_damage_totals'
DRAW_DAMAGE_RECORD = '_equipment_draw_damage_record'


def draw_damage_key(source: str, damage_type: str, damage_tag: str) -> str:
    return f'{damage_type}:{damage_tag}:{source}'


def arm_draw_damage(engine: GameEngine, equipment: EquipmentInstance) -> None:
    """Add this equipment's contribution until the affected seat starts a turn."""
    declaration = equipment_projection_declaration(equipment).get('draw_damage')
    if not declaration:
        return
    target_id = engine._equipment_effect_target_id(equipment, equipment.owner)
    if not engine._valid_player_id(target_id):
        return
    amount = declaration['amount']
    source = declaration.get('source_text', equipment.card_def.name_cn)
    damage_type = declaration.get('damage_type', 'physical')
    damage_tag = declaration['damage_tag']
    key = draw_damage_key(source, damage_type, damage_tag)
    totals = engine.players[target_id].custom_vars.setdefault(DRAW_DAMAGE_TOTALS, {})
    previous_amount, *_ = totals.get(key, (0,))
    totals[key] = (previous_amount + amount, source, damage_type, damage_tag)

    # The affected seat keeps its total until its own expiry, including after retargeting.
    record = equipment.custom_vars.get(DRAW_DAMAGE_RECORD)
    accumulated = record[2] if record and record[1] == key else 0
    equipment.custom_vars[DRAW_DAMAGE_RECORD] = (target_id, key, accumulated + amount)


def remove_draw_damage(engine: GameEngine, equipment: EquipmentInstance) -> None:
    record = equipment.custom_vars.get(DRAW_DAMAGE_RECORD)
    if record is None:
        return
    target_id, key, amount = record
    if amount > 0 and engine._valid_player_id(target_id):
        totals = engine.players[target_id].custom_vars.get(DRAW_DAMAGE_TOTALS, {})
        current, *profile = totals.get(key, (0,))
        if current > amount:
            totals[key] = (current - amount, *profile)
        else:
            totals.pop(key, None)
    equipment.custom_vars[DRAW_DAMAGE_RECORD] = (-1, key, 0)


def expire_draw_damage(engine: GameEngine, player_id: int) -> None:
    engine.players[player_id].custom_vars[DRAW_DAMAGE_TOTALS] = {}
    for player in engine.players:
        for equipment in player.equipment:
            record = equipment.custom_vars.get(DRAW_DAMAGE_RECORD)
            if record and record[0] == player_id:
                equipment.custom_vars[DRAW_DAMAGE_RECORD] = (-1, record[1], 0)


def settle_draw_damage(engine: GameEngine, player_id: int) -> None:
    totals = engine.players[player_id].custom_vars.get(DRAW_DAMAGE_TOTALS)
    if not totals:
        return
    # A group receives one damage event even when several pieces contributed.
    for amount, source, damage_type, damage_tag in tuple(totals.values()):
        engine._deal_direct_damage(player_id, amount, source, damage_type=damage_type, damage_tag=damage_tag)
        if engine.game_over:
            break
