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
