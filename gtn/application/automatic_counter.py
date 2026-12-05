"""Settle counters declared as automatic through the ordinary response action."""

from typing import TYPE_CHECKING, Any

from cards import CARD_DEFS
from gtn.rules.runtime_inputs import card_event_declaration
from mod_spec_v2 import RESPONSE_AUTOMATIC

from .pending_response_projection import iter_response_counter_cards

if TYPE_CHECKING:
    from game_engine import GameEngine


def _find_automatic_counter(
    engine: 'GameEngine', pending: dict[str, Any], mode: str,
) -> tuple[int, int] | None:
    if mode == '2v2':
        for entry in list(pending.get('counter_cards') or []):
            responder_id = int(entry.get('responder_id', -1))
            card_def = CARD_DEFS.get(str(entry.get('def_id', '') or ''))
            if not _is_automatic(card_def):
                continue
            responder = engine.players[responder_id] if 0 <= responder_id < len(engine.players) else None
            if responder is None:
                continue
            instance_id = int(entry.get('instance_id', -1))
            hand_card = responder.find_hand_card(instance_id)
            if hand_card is not None and engine._can_pay_counter_card(responder_id, hand_card):
                return responder_id, instance_id
        return None

    try:
        responder_id = 1 - int(pending.get('player_id', 0))
    except Exception:
        return None
    played_card = pending.get('card') or {}
    for counter_card in iter_response_counter_cards(engine, responder_id, played_card):
        if (
            _is_automatic(counter_card.card_def)
            and engine._can_pay_counter_card(responder_id, counter_card)
        ):
            return responder_id, counter_card.instance_id
    return None


def _is_automatic(card_def: Any) -> bool:
    declaration = card_event_declaration(card_def, 'on_response')
    return declaration is not None and declaration.get(RESPONSE_AUTOMATIC) is True


def settle_automatic_counter(engine: 'GameEngine', mode: str) -> dict | None:
    pending = getattr(engine, 'pending_response', None)
    if not isinstance(pending, dict) or getattr(engine, 'game_over', False):
        return None
    selection = _find_automatic_counter(engine, pending, mode)
    return engine.handle_response(*selection) if selection is not None else None
