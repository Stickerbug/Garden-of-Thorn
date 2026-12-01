"""Pending response and replay interaction payloads, without host orchestration."""
from collections.abc import Callable, Iterable, Iterator
from dataclasses import dataclass
from typing import TYPE_CHECKING, Any

from cards import CARD_DEFS, CardInstance

from .replay_capture import replay_json_safe as _replay_json_safe

if TYPE_CHECKING:
    from game_engine import GameEngine


def pending_response_player_id(pending: dict[str, Any]) -> int:
    try:
        return int(pending.get('player_id', -1))
    except Exception:
        return -1


def _counter_card_responder_id(counter_card: object) -> int:
    if not isinstance(counter_card, dict):
        return -1
    try:
        return int(counter_card.get('responder_id', -1))
    except Exception:
        return -1


def group_response_counter_cards(
    pending: dict[str, Any], responder_ids: Iterable[int], *, only_player_index: int | None = None,
) -> dict[int, list[dict[str, Any]]]:
    """Keep announced seats in order, including seats with no candidate cards."""
    by_responder = {
        responder_id: []
        for responder_id in responder_ids
        if only_player_index is None or responder_id == only_player_index
    }
    for counter_card in pending.get('counter_cards', []) or []:
        responder_id = _counter_card_responder_id(counter_card)
        if responder_id < 0:
            continue
        if only_player_index is not None and responder_id != only_player_index:
            continue
        by_responder.setdefault(responder_id, []).append(counter_card)
    return by_responder


def _response_destroy_target_equipments(engine, played_card, pending, responder_id):
    choice = pending.get('original_choice') if isinstance(pending, dict) else None
    try:
        source_card = CardInstance.from_dict(played_card)
        destroys_equipment = bool(engine._would_destroy_equipment(source_card))
    except (AttributeError, TypeError, ValueError, KeyError):
        return []
    if not destroys_equipment:
        return []
    try:
        player_state = getattr(engine, 'players', [])[responder_id]
    except (IndexError, TypeError):
        return []
    card_id = str(getattr(source_card, 'def_id', '') or '').lower()
    legacy_id = str(
        getattr(getattr(source_card, 'card_def', None), 'legacy_id', '') or ''
    ).lower()
    is_magic_sewage = (
        card_id in ('magicsewage', 'vanilla:magicsewage')
        or legacy_id == 'magicsewage'
    )
    candidates = [
        eq for eq in player_state.equipment
        if 'indestructible' not in eq.card_instance.flags
    ]
    if is_magic_sewage:
        pass
    else:
        target_instance_id = None
        if isinstance(choice, dict) and choice.get('target_instance_id') is not None:
            try:
                target_instance_id = int(choice['target_instance_id'])
            except (TypeError, ValueError):
                return []
        if target_instance_id is not None:
            candidates = [
                eq for eq in candidates
                if getattr(eq.card_instance, 'instance_id', None) == target_instance_id
            ]
        else:
            candidates = candidates[:1]

    remaining_protection = max(
        0,
        int(getattr(player_state, 'equipment_protection', 0) or 0),
    )
    destroyed = []
    for equipment in candidates:
        if int(getattr(equipment, 'armor', 0) or 0) > 0:
            continue
        if remaining_protection > 0:
            remaining_protection -= 1
            continue
        serialized = equipment.to_dict()
        serialized['owner_id'] = responder_id
        destroyed.append(serialized)
    return destroyed


def _response_trigger_types_for_card(engine, played_card):
    played_def = CARD_DEFS.get((played_card or {}).get('def_id', ''), None)
    trigger_types = []

    def add(trigger_type):
        if trigger_type and trigger_type not in trigger_types:
            trigger_types.append(trigger_type)

    if played_def:
        if played_def.card_type == 'thorn':
            add('thorn')
        elif played_def.card_type == 'bloom':
            add('bloom')
        elif played_def.card_type == 'root':
            add('root')
        try:
            card_instance = CardInstance.from_dict(played_card)
        except Exception:
            card_instance = None
        would_destroy = False
        destroy_checker = getattr(engine, '_would_destroy_equipment', None)
        if callable(destroy_checker) and card_instance is not None:
            try:
                would_destroy = bool(destroy_checker(card_instance))
            except Exception:
                would_destroy = False
        if would_destroy or played_def.id in ('Sewage', 'MagicSewage'):
            add('equipment_destroy')
        try:
            from engine_runtime_support import card_applies_hand_charge
            if card_instance is not None and card_applies_hand_charge(card_instance):
                add('hand_charge')
        except Exception:
            pass
        heal_checker = getattr(engine, '_would_heal', None)
        if callable(heal_checker) and card_instance is not None:
            try:
                if heal_checker(card_instance):
                    add('heal')
            except Exception:
                pass
        add('targeted')
        add('any')
    return trigger_types


def iter_response_counter_cards(
    engine: 'GameEngine', responder_id: int, played_card: dict[str, Any] | None,
) -> Iterator[CardInstance]:
    """Read each trigger's eligible cards only when the caller reaches it."""
    for trigger_type in _response_trigger_types_for_card(engine, played_card):
        yield from engine.get_counter_cards(responder_id, trigger_type)


def collect_response_counter_cards(
    engine: 'GameEngine', responder_id: int, played_card: dict[str, Any] | None,
) -> list[CardInstance]:
    """Collect the engine's eligible counters in trigger order, keeping the first occurrence."""
    counter_cards = []
    seen_instances = set()
    for counter_card in iter_response_counter_cards(engine, responder_id, played_card):
        key = getattr(counter_card, 'instance_id', None)
        if key in seen_instances:
            continue
        seen_instances.add(key)
        counter_cards.append(counter_card)
    return counter_cards


@dataclass(frozen=True)
class PendingResponseProjection:
    """Use the host's existing pending-seat, choice and diagnostic callbacks.

    The host owns audience selection, dispatch and recording. Engine preview
    methods retain their existing behavior; this code never settles a live window.
    """

    report_event: Callable[[str, str], None]
    pending_responder_ids: Callable[[Any, dict[str, Any]], list[int]]
    choice_request_payload: Callable[[Any], dict[str, Any]]

    def build_response_request_payload(self, engine, responder_id, played_card, player_id, counter_cards, target_player_id=None):
        serialized_cards = [
            c.to_dict() if hasattr(c, 'to_dict') else c
            for c in (counter_cards or [])
        ]
        pending = getattr(engine, 'pending_response', None) or {}
        if target_player_id is None:
            target_player_id = pending.get('target_player_id')
        display_card = played_card
        is_confusion_disguise = False
        disguise_builder = getattr(engine, '_sewers_confusion_disguise', None)
        if callable(disguise_builder):
            try:
                display_card = disguise_builder(responder_id, played_card) or played_card
                is_confusion_disguise = bool(
                    isinstance(display_card, dict) and display_card.get('sewers_confusion_disguise')
                )
            except Exception as exc:
                self.report_event('mod_error', f'confusion response disguise failed: {exc}')
        payload = {
            'card': display_card,
            'player_id': player_id,
            'target_player_id': target_player_id,
            'counter_cards': serialized_cards,
        }
        destroy_target_equipments = _response_destroy_target_equipments(
            engine,
            played_card,
            pending,
            responder_id,
        )
        if destroy_target_equipments:
            payload['destroy_target_equipments'] = destroy_target_equipments
            if len(destroy_target_equipments) == 1:
                payload['destroy_target_equipment'] = destroy_target_equipments[0]
        predictor = getattr(engine, 'build_response_damage_prediction', None)
        if is_confusion_disguise:
            predictor = getattr(engine, 'build_sewers_confusion_damage_prediction', predictor)
        if callable(predictor):
            try:
                if is_confusion_disguise:
                    payload['damage_prediction'] = predictor(responder_id, played_card, counter_cards or serialized_cards)
                else:
                    payload['damage_prediction'] = predictor(responder_id, counter_cards or serialized_cards)
            except Exception as exc:
                self.report_event('mod_error', f'response damage prediction failed: {exc}')
        return payload


    def build_replay_pending_response_requests(self, room):
        """Capture the response windows players saw without emitting anything."""
        engine = room.engine
        pending = getattr(engine, 'pending_response', None)
        if not pending:
            return []
        played_card = pending.get('card') or {}
        player_id = pending_response_player_id(pending)
        requests = []
        if room.mode == '2v2':
            by_responder = group_response_counter_cards(pending, self.pending_responder_ids(room, pending))
            for responder_id, counter_cards in by_responder.items():
                requests.append({
                    'responder_id': responder_id,
                    'data': self.build_response_request_payload(
                        engine,
                        responder_id,
                        played_card,
                        player_id,
                        counter_cards,
                        pending.get('target_player_id'),
                    ),
                })
            return requests

        responder_id = 1 - player_id
        if responder_id < 0:
            return []
        counter_cards = collect_response_counter_cards(engine, responder_id, played_card)
        requests.append({
            'responder_id': responder_id,
            'data': self.build_response_request_payload(
                engine,
                responder_id,
                played_card,
                player_id,
                counter_cards,
                pending.get('target_player_id', responder_id),
            ),
        })
        return requests


    def enrich_replay_interaction_payload(self, room, payload, result=None):
        """Attach exact client-visible interaction data for future replay export."""
        data = dict(payload or {})
        result = result if isinstance(result, dict) else {}
        engine = getattr(room, 'engine', None)
        if result.get('needs_response') or getattr(engine, 'pending_response', None):
            try:
                data['response_requests'] = self.build_replay_pending_response_requests(room)
            except Exception as exc:
                self.report_event('error', f'replay response window capture failed: {exc}')
        pending_choice = getattr(engine, 'pending_choice', None) if engine is not None else None
        choice_source = pending_choice or (result if result.get('choice_type') or result.get('needs_choice') else None)
        if choice_source:
            try:
                data['choice_request'] = self.choice_request_payload(choice_source)
            except Exception as exc:
                self.report_event('error', f'replay choice window capture failed: {exc}')
        pending_v2 = getattr(engine, 'pending_v2_ui', None) if engine is not None else None
        if pending_v2:
            data['v2_ui_request'] = _replay_json_safe(pending_v2)
        return data
