"""Resolve direct damage and apply shared PvP health loss."""

from __future__ import annotations

from typing import TYPE_CHECKING

from gtn.rules.card_events import dispatch_damage_taken, dispatch_equipment_health_loss
from gtn.rules.damage_types import (
    DAMAGE_TAG_DIRECT,
    DAMAGE_TAG_FIRE,
    DAMAGE_TAG_POISON,
    DAMAGE_TYPE_MAGIC,
    infer_damage_type,
    status_damage_tag,
)

if TYPE_CHECKING:
    from game_engine import GameEngine
    from gtn.rules.game_engine_state import PlayerState


def apply_health_loss(engine: GameEngine, player: PlayerState, player_id: int, amount: int) -> int:
    """Subtract health, apply the blood shield and notify health-loss listeners."""
    old_health = player.health
    player.health -= amount
    engine._apply_shield_clamp_to_health(player, player_id, old_health)
    health_lost = max(0, int(old_health or 0) - max(0, int(player.health or 0)))
    dispatch_equipment_health_loss(engine, player_id, health_lost)
    engine._note_achievement_health(player_id)
    return health_lost


def deal_direct_damage(
    engine: GameEngine, player_id: int, amount: int, source: str, source_id: int | None,
    *, damage_type: str | None, damage_tag: str | None, silent: bool, reason: str = '',
) -> int:
    """Scale the incoming hit before checking for damage responses."""
    from gtn.rules.pending_card_effects import maybe_defer_direct_damage

    # 操纵现实（事件6）：全局伤害倍率（含灼烧/中毒等状态伤害）。
    if getattr(engine, 'reality_events', None):
        titan = engine.reality_damage_multiplier()
        if titan > 1.0:
            amount = int(round(amount * titan))
    if maybe_defer_direct_damage(
        engine, player_id, amount, source, source_id, damage_type, damage_tag, silent=silent, reason=reason,
    ):
        return 0
    return settle_direct_damage(
        engine, player_id, amount, source, source_id,
        damage_type=damage_type, damage_tag=damage_tag, silent=silent, reason=reason,
    )


def settle_direct_damage(
    engine: GameEngine, player_id: int, amount: int, source: str, source_id: int | None,
    *, damage_type: str | None, damage_tag: str | None, silent: bool, reason: str = '',
) -> int:
    """Resolve a hit whose incoming amount is set, including hits resumed from a response."""
    from gtn.rules.declared_card_effects import blocks_special_effect_damage, try_declared_damage_absorb

    ps = engine.players[player_id]
    resolved_damage_type = infer_damage_type(source, 'direct', damage_tag or '', damage_type)
    resolved_damage_tag = damage_tag or (
        status_damage_tag(source) if resolved_damage_type == DAMAGE_TYPE_MAGIC else DAMAGE_TAG_DIRECT
    )
    invincible = ps.invincible
    if (
        not invincible
        and str(resolved_damage_tag).strip() in (DAMAGE_TAG_POISON, DAMAGE_TAG_FIRE, 'poison', '中毒', 'fire', 'burn', '灼烧')
        and engine._is_status_immune(player_id)
    ):
        engine._record_achievement_damage_output(source_id, amount)
        return 0
    actual = engine._apply_corruption_multiplier_to_damage(amount, log=not invincible)
    actual = engine._apply_damage_dealt_equipment_multiplier(
        actual,
        source_id,
        damage_type=resolved_damage_type,
        damage_tag=resolved_damage_tag,
    )
    if invincible:
        engine._record_achievement_damage_output(source_id, actual)
        if not silent:
            engine.log_msg(f"{engine.pn(player_id)}无敌，免疫{source}伤害！")
        return 0
    damage_context = engine._v2_damage_context(
        player_id,
        actual,
        source_id,
        damage_kind='direct',
        damage_tag=resolved_damage_tag,
        source=source,
        damage_type=resolved_damage_type,
    )
    before_v2_modifiers = max(0, int(actual or 0))
    actual = engine._run_v2_damage_modifiers(damage_context, actual)
    if getattr(engine, 'pending_v2_ui', None):
        return 0
    engine._record_achievement_damage_output(
        source_id,
        max(0, before_v2_modifiers - max(0, int(actual or 0))),
    )
    if actual <= 0:
        return 0
    if blocks_special_effect_damage(engine, player_id):
        engine._record_achievement_damage_output(source_id, actual)
        if not silent:
            engine.log_msg(f"{engine.pn(player_id)}的口罩免受{source}伤害")
        return 0
    if engine._bio_indictment_converts_damage(
        player_id,
        actual,
        resolved_damage_type,
        resolved_damage_tag,
        getattr(engine, '_active_v2_card', None),
    ):
        engine._record_achievement_damage_output(source_id, actual)
        return 0
    before_shields = max(0, int(actual or 0))
    actual = engine._apply_universal_damage_shields(
        player_id, actual, source_id, source, resolved_damage_type, damage_tag=resolved_damage_tag, reason=reason,
    )
    engine._record_achievement_damage_output(source_id, max(0, before_shields - actual))
    if actual <= 0:
        return 0
    if try_declared_damage_absorb(engine, player_id, actual, "direct"):
        engine._record_achievement_damage_output(source_id, actual)
        return 0
    old_health = ps.health
    health_lost = apply_health_loss(engine, ps, player_id, actual)
    engine._record_damage(
        player_id, actual, source_id,
        damage_type=resolved_damage_type, damage_tag=resolved_damage_tag, kind='direct',
        source=source, health_lost=health_lost,
    )
    if not silent:
        engine.log_msg(f"{engine.pn(player_id)}受到{actual}点{source}伤害（H={old_health}→{ps.health}）")
    dispatch_damage_taken(
        engine, player_id, source_id, actual,
        kind='direct', damage_type=resolved_damage_type, damage_tag=resolved_damage_tag,
        source=source, health_lost=health_lost, zone='hand',
    )
    if resolved_damage_tag == DAMAGE_TAG_POISON and health_lost > 0:
        engine._sewers_neem_after_poison_health_loss(player_id, health_lost)
    engine._run_v2_after_damage_hooks(damage_context, actual)
    dispatch_damage_taken(
        engine, player_id, source_id, actual,
        kind='direct',
        damage_type=resolved_damage_type,
        damage_tag=resolved_damage_tag,
        source=source,
        health_lost=health_lost,
    )
    if not getattr(engine, '_defer_turn_start_death_checks', False):
        engine._finish_direct_damage(player_id)
    return actual
