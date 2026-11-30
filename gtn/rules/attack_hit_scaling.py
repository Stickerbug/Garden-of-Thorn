"""Outgoing physical attack scaling, after power and before target-side effects."""

from __future__ import annotations

import math
from typing import Protocol, Sequence


class _Attacker(Protocol):
    damage_multiplier: float


class _AttackHitScalingEngine(Protocol):
    @property
    def players(self) -> Sequence[_Attacker]: ...

    def _apply_corruption_multiplier_to_damage(self, amount: int, /, *, log: bool) -> int: ...
    def _apply_damage_dealt_equipment_multiplier(self, amount: int, attacker_id: int, /) -> int: ...


def scale_outgoing_attack_hit_after_power(
    engine: _AttackHitScalingEngine, dmg: int, attacker_id: int
) -> int:
    """Consume the one-shot attacker multiplier in place, then scale this hit."""
    if 0 <= attacker_id < len(engine.players):
        multiplier = float(getattr(engine.players[attacker_id], 'damage_multiplier', 1.0) or 1.0)
        if multiplier != 1.0:
            dmg = int(math.ceil(dmg * multiplier))
            engine.players[attacker_id].damage_multiplier = 1.0
        try:
            puppeteer_multiplier = float(
                (getattr(engine.players[attacker_id], 'custom_vars', {}) or {}).get(
                    'void_puppeteer_damage_multiplier', 1.0
                ) or 1.0
            )
        except Exception:
            puppeteer_multiplier = 1.0
        if puppeteer_multiplier != 1.0:
            dmg = int(math.ceil(dmg * puppeteer_multiplier))
    dmg = engine._apply_corruption_multiplier_to_damage(dmg, log=False)
    dmg = engine._apply_damage_dealt_equipment_multiplier(dmg, attacker_id)
    return dmg
