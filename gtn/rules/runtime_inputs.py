"""Read player indices and card-event declarations from runtime inputs."""

from typing import Any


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
