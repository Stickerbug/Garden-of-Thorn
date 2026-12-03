"""Select a stand-ready counter for the host to settle."""

from typing import TYPE_CHECKING, Any

from cards import CARD_DEFS

from .pending_response_projection import iter_response_counter_cards

if TYPE_CHECKING:
    from game_engine import GameEngine


def find_stand_ready_counter(
    engine: 'GameEngine', pending: dict[str, Any], mode: str,
) -> tuple[int, int] | None:
    if mode == '2v2':
        for entry in list(pending.get('counter_cards') or []):
            responder_id = int(entry.get('responder_id', -1))
            card_def = CARD_DEFS.get(str(entry.get('def_id', '') or ''))
            if card_def is None or 'stand_ready' not in (getattr(card_def, 'flags', set()) or set()):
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
            'stand_ready' in (getattr(counter_card.card_def, 'flags', set()) or set())
            and engine._can_pay_counter_card(responder_id, counter_card)
        ):
            return responder_id, counter_card.instance_id
    return None
