"""Read player indices, live card references and card-event declarations."""

from collections.abc import Iterable
from typing import Any


_CARD_PILES = ("hand", "deck", "discard", "exile")
_LIVE_CARD_ZONES = (*_CARD_PILES, "equipment")
PLAYER_TARGET_KEYS = ("target_player", "target_player_id", "target_id")


def first_player_target(choice: object) -> Any:
    """Read the first submitted alias, even when later aliases are usable."""
    if isinstance(choice, dict):
        for key in PLAYER_TARGET_KEYS:
            if key in choice:
                return choice.get(key)
    return -1


def first_numeric_player_target(choice: object, *, seat_count: int | None = None) -> int | None:
    """Read the first usable alias for a card event or hook."""
    if isinstance(choice, dict):
        for key in PLAYER_TARGET_KEYS:
            if key not in choice:
                continue
            try:
                target = int(choice.get(key))
            except Exception:
                continue
            if seat_count is None or 0 <= target < seat_count:
                return target
    return None


def choice_card_instance_ids(choice: dict) -> list[Any]:
    """Collect single and multiple selection fields in submission order."""
    single = choice.get("target_instance_id")
    multiple = choice.get("target_instance_ids")
    ids = [] if single is None else [single]
    if isinstance(multiple, list):
        ids.extend(multiple)
    return ids


def find_live_card_by_instance_id(engine: Any, instance_id: Any) -> Any:
    try:
        instance_id = int(instance_id)
    except Exception:
        return None
    for player in getattr(engine, "players", ()):
        for zone in _CARD_PILES:
            for card in getattr(player, zone, ()):
                if getattr(card, "instance_id", None) == instance_id:
                    return card
        for equipment in getattr(player, "equipment", ()):
            card = getattr(equipment, "card_instance", None)
            if getattr(card, "instance_id", None) == instance_id:
                return card
    return None


def find_live_card_location(engine: Any, needle: Any) -> tuple[int | None, str, Any]:
    if needle is None:
        return None, "", None
    needle_id = getattr(needle, "instance_id", None)
    for owner_id, player in enumerate(engine.players):
        for zone in _CARD_PILES:
            for card in getattr(player, zone, ()):
                if card is needle or (needle_id is not None and getattr(card, "instance_id", None) == needle_id):
                    return owner_id, zone, card
        for equipment in getattr(player, "equipment", ()):
            card = getattr(equipment, "card_instance", None)
            if card is needle or (needle_id is not None and getattr(card, "instance_id", None) == needle_id):
                return owner_id, "equipment", card
    return None, "", None


def _find_live_card_batch(players: Any, instance_ids: list[int]) -> dict[int, Any] | None:
    if type(players) not in (list, tuple):
        return None
    matches = dict.fromkeys(instance_ids)
    remaining = len(matches)
    for player in players:
        for zone in _LIVE_CARD_ZONES:
            cards = getattr(player, zone, ())
            # Leave unusual iterators untouched so the caller can scan in request order.
            if type(cards) not in (list, tuple):
                return None
            if zone == "equipment":
                cards = (getattr(equipment, "card_instance", None) for equipment in cards)
            for card in cards:
                instance_id = getattr(card, "instance_id", None)
                # Saved IDs can use other equality semantics or be unhashable.
                if type(instance_id) is not int:
                    return None
                if instance_id in matches and matches[instance_id] is None:
                    matches[instance_id] = card
                    remaining -= 1
                    if not remaining:
                        return matches
    return matches


def iter_live_cards_by_instance_id(engine: Any, instance_ids: list[Any]) -> Iterable[Any]:
    """Resolve IDs in request order; the first occurrence in seat/zone order wins."""
    find_one = engine._find_card_by_instance_id
    if (
        len(instance_ids) >= 4
        and getattr(find_one, "__func__", None) is find_live_card_by_instance_id
        and all(type(iid) is int for iid in instance_ids)
    ):
        matches = _find_live_card_batch(engine.players, instance_ids)
        if matches is not None:
            return map(matches.__getitem__, instance_ids)
    return map(find_one, instance_ids)


def valid_player_index(engine: Any, player_id: Any) -> bool:
    try:
        player_id = int(player_id)
    except (TypeError, ValueError):
        return False
    return 0 <= player_id < len(getattr(engine, "players", []) or [])


def _card_event_block(card_def: Any, event_name: str) -> Any:
    events = getattr(card_def, "v2_events", None)
    return events.get(event_name) if isinstance(events, dict) else None


def card_event_declaration(card_def: Any, event_name: str) -> dict | None:
    """Return a single declaration, as required by single-block events."""
    block = _card_event_block(card_def, event_name)
    return block if isinstance(block, dict) else None


def card_event_declarations(card_def: Any, event_name: str) -> list[dict]:
    """Return all dictionaries in the declared order for recurring events."""
    block = _card_event_block(card_def, event_name)
    if isinstance(block, dict):
        return [block]
    if isinstance(block, list):
        return [item for item in block if isinstance(item, dict)]
    return []



def equipment_trigger_parameters(card_def: Any) -> dict:
    """Read manual trigger settings from the current event or the first legacy effect."""
    declaration = card_event_declaration(card_def, 'on_equipment_trigger')
    if declaration is not None:
        return declaration
    for effect in getattr(card_def, 'effects', []) or []:
        if isinstance(effect, dict) and effect.get('type') == 'on_equipment_trigger':
            return effect.get('params') or {}
    return {}



def equipment_trigger_ready_turns(params: dict) -> int:
    value = params.get('ready_turns', params.get('requires_equipped_turns', 1))
    try:
        return max(0, int(value))
    except (TypeError, ValueError):
        return 1
