"""`[闪击]` (flash) triggers for the 2026-12-03 story card redesign.

Design rules confirmed by the maintainer (2026-12-03):

* A card's flash text fires while the number of cards played **before** this one
  in the current turn is still below ``X`` (maintainer, 2026-12-04: 「当回合已
  打出牌数小于 X」, 不含刚打出的这张牌).  With the 1-based position that counts
  this card, that is ``position <= X`` — which is what :func:`pending` checks.
* Every entry whose threshold is satisfied fires, in ascending threshold order.
* The counter only advances for cards actually played from hand, and it resets
  at the start of every turn (extra turns included).
* ``水滴`` / ``枯枝`` raise the threshold of the cards in hand; that bonus is
  stored per card instance in ``combat['flash_bonus']``.
* Flash resolves after the card's own effects.

This module is deliberately side-effect free: :func:`pending` returns the
effect lists that the engine should resolve, and the engine runs them through
its normal ``_resolve_effect`` path.
"""

from typing import Any, Dict, Iterable, List

# card id -> tuple of entries. ``repeat`` means "run the whole card again";
# ``effects`` holds ordinary engine effect dicts resolved after the card itself.
FLASH_TABLE: Dict[str, tuple] = {
    "golden_leaf": (
        {"threshold": 1, "repeat": True, "upgrade_threshold": 3},
    ),
    "lightning": (
        {"threshold": 2, "effects": ({"type": "random_damage", "amount": 4, "hits": 1},)},
    ),
    "prism_stone": (
        {"threshold": 1, "effects": ({"type": "draw", "amount": 2},)},
        {"threshold": 3, "effects": ({"type": "elixir", "amount": 2},)},
        {"threshold": 5, "effects": ({"type": "gain_power", "amount": 3, "power": "temporary"},)},
    ),
    "brick": (
        {"threshold": 2, "effects": (
            {"type": "status", "status": "weak", "amount": 1},
            {"type": "status", "status": "vulnerable", "amount": 1},
        ), "upgrade_effects": (
            {"type": "status", "status": "weak", "amount": 2},
            {"type": "status", "status": "vulnerable", "amount": 2},
        )},
    ),
    "iron_shard": (
        {"threshold": 1, "upgrade_threshold": 3,
         "effects": ({"type": "draw", "amount": 1},)},
    ),
    "saw_blade": (
        {"threshold": 2, "effects": (
            {"type": "damage_other_enemies_same", "amount": 16},
        ), "upgrade_effects": (
            {"type": "damage_other_enemies_same", "amount": 21},
        )},
    ),
    "nail": (
        {"threshold": 2, "effects": ({"type": "gain_power", "amount": 2},)},
    ),
    "daisy": (
        {"threshold": 2, "effects": (
            {"type": "schedule", "source": "daisy", "steps": ({"type": "damage_enemies", "amount": 12},)},
        )},
    ),
    "vine": (
        {"threshold": 2, "effects": (
            {"type": "status", "status": "power", "amount": -2, "all_enemies": True, "temporary": True},
        ), "upgrade_effects": (
            {"type": "status", "status": "power", "amount": -3, "all_enemies": True, "temporary": True},
        )},
    ),
    "fragment": (
        {"threshold": 2, "effects": ({"type": "gain_power", "amount": 2},)},
    ),
    "chilly": (
        {"threshold": 2, "effects": ({"type": "elixir", "amount": 1},)},
    ),
    "feather": (
        {"threshold": 2, "effects": ({"type": "draw", "amount": 2},)},
    ),
    "sunflower": (
        {"threshold": 2, "effects": ({"type": "status", "recipient": "self", "status": "sturdy", "amount": 1},)},
    ),
    "wind": (
        {"threshold": 3, "effects": (
            {"type": "move_cards", "from_zone": "hand", "zone": "discard_pile",
             "active_discard": True, "filter": "positive_e", "save": "discarded",
             "then": ({"type": "draw", "amount": {"count": "discarded"}, "autoplay_depth": 0},)},
        )},
    ),
}

# Cards that merely react to a flash instead of carrying a threshold.
PASSIVE_TABLE: Dict[str, Dict[str, Any]] = {
    "silk_thread": {"on_flash": "draw", "amount": 1, "once_per_use": True},
    "pig_iron": {"on_flash": "power_by_type", "attack_power": 2, "skill_stamina": 1, "once_per_use": True},
    "dry_grass": {"on_flash": "replay_chosen_flash"},
    "dead_branch": {"on_flash": "threshold_bonus", "amount": 1},
    "water_drop": {"on_flash": "threshold_bonus", "amount": 3},
}


def flash_entries(card_id: str) -> tuple:
    """Raw entries for a card id (empty for cards without flash text)."""
    return FLASH_TABLE.get(str(card_id or ""), ())


def has_flash(card_id: str) -> bool:
    return bool(flash_entries(card_id))


def flash_thresholds(card_id: str) -> List[int]:
    return [int(entry["threshold"]) for entry in flash_entries(card_id)]


def threshold_bonus(combat: Dict[str, Any], instance_id: str) -> int:
    """Per-instance threshold bonus written by 水滴 / 枯枝."""
    bonus = (combat.get("flash_bonus") or {}).get(str(instance_id or ""))
    try:
        return max(0, int(bonus or 0))
    except (TypeError, ValueError):
        return 0


def played_position(combat: Dict[str, Any]) -> int:
    """How many cards the player has played this turn (1-based for 'this card')."""
    try:
        return max(0, int((combat or {}).get("cards_played_this_turn") or 0))
    except (TypeError, ValueError):
        return 0


def pending(combat: Dict[str, Any], card: Dict[str, Any]) -> List[Dict[str, Any]]:
    """Return the flash entries satisfied by ``card`` at its current position.

    ``card`` needs ``def_id`` and ``instance_id``; the returned list is ordered
    by threshold and already filtered by the per-instance bonus.
    """
    entries = flash_entries((card or {}).get("def_id"))
    if not entries:
        return []
    position = played_position(combat)
    if position <= 0:
        return []
    bonus = threshold_bonus(combat, (card or {}).get("instance_id"))
    upgraded = bool((card or {}).get("upgraded"))
    satisfied = []
    for entry in entries:
        base_threshold = int(entry["threshold"])
        if upgraded and entry.get("upgrade_threshold"):
            base_threshold = int(entry["upgrade_threshold"])
        threshold = base_threshold + bonus
        effects = entry.get("effects")
        if upgraded and entry.get("upgrade_effects"):
            effects = entry.get("upgrade_effects")
        if position <= threshold:
            satisfied.append({
                "threshold": base_threshold,
                "effective_threshold": threshold,
                "position": position,
                "repeat": bool(entry.get("repeat")),
                "effects": tuple(effects or ()),
            })
    return satisfied


def grant_threshold_bonus(combat: Dict[str, Any], instance_ids: Iterable[str], amount: int) -> None:
    """Raise thresholds for the given hand cards (水滴 / 枯枝)."""
    if amount <= 0:
        return
    bucket = combat.setdefault("flash_bonus", {})
    for instance_id in instance_ids:
        key = str(instance_id or "")
        if not key:
            continue
        bucket[key] = int(bucket.get(key) or 0) + int(amount)


def reset_turn(combat: Dict[str, Any]) -> None:
    """Called on turn start/end: the flash counter is per turn."""
    if isinstance(combat, dict):
        combat["cards_played_this_turn"] = 0
