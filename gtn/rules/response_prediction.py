"""Simulate a pending response with the same rules as the live match."""

from __future__ import annotations

import copy
from collections.abc import Iterable
from typing import Any, TYPE_CHECKING

from cards import CardInstance
from gtn.rules.card_state_copy import copy_response_engine

if TYPE_CHECKING:
    from game_engine import GameEngine


def _response_prediction_target_id(engine: GameEngine, responder_id: int) -> int:
    pending = engine.pending_response or {}
    target_id = pending.get('target_player_id')
    try:
        target_id = int(target_id)
    except Exception:
        target_id = responder_id
    if not (0 <= target_id < len(engine.players)):
        target_id = responder_id
    if not (0 <= target_id < len(engine.players)):
        target_id = 0
    return target_id


def _restrict_response_to_seat(pending: Any, responder_id: int, *, passing: bool) -> None:
    if not isinstance(pending, dict):
        return
    # A prediction answers one seat's window. Preserve the existing pass path
    # that offers only this seat's counters when confirming an unopposed play.
    if passing:
        entries = pending.get('counter_cards') or []
        if any(isinstance(entry, dict) and 'responder_id' in entry for entry in entries):
            pending['counter_cards'] = [
                entry for entry in entries
                if isinstance(entry, dict) and str(entry.get('responder_id')) == str(responder_id)
            ]

    explicit_responders = {
        int(item) for item in pending.get('responder_ids') or []
        if isinstance(item, int) or str(item).lstrip('-').isdigit()
    }
    if explicit_responders:
        seat = int(responder_id)
        pending['responder_ids'] = [seat] if seat in explicit_responders else []


def simulate_pending_response_damage(
    engine: GameEngine, responder_id: int, card_instance_id: int | None, *, include_outcome: bool,
) -> dict:
    if engine.pending_response is None:
        return {'total': 0, 'parts': [], 'display': ''}
    target_id = _response_prediction_target_id(engine, responder_id)
    sim = None
    try:
        sim = copy_response_engine(engine)
        sim_target_id = _response_prediction_target_id(sim, responder_id)
        before_health = int(getattr(sim.players[sim_target_id], 'health', 0))
        before_poison = int(getattr(sim.players[sim_target_id], 'poison', 0))
        sim._prediction_capture_target_id = sim_target_id
        sim._prediction_first_attack_damage = 0
        outcome_before = sim._prediction_outcome_snapshot() if include_outcome else None
        outcome_names = sim._prediction_name_map() if include_outcome else None
        log_start = len(sim.log)
        _restrict_response_to_seat(sim.pending_response, responder_id, passing=card_instance_id is None)
        sim.handle_response(responder_id, card_instance_id)
        parts = sim._prediction_damage_parts_from_log(log_start, sim_target_id)
        total = sum(parts)
        first_hit = int(getattr(sim, '_prediction_first_attack_damage', 0) or 0)
        if total <= 0:
            after_health = int(getattr(sim.players[sim_target_id], 'health', before_health))
            total = max(0, before_health - after_health)
            parts = [total] if total > 0 else []
            if first_hit <= 0:
                first_hit = total
        after_poison = int(getattr(sim.players[sim_target_id], 'poison', before_poison))
        result = {
            'target_player_id': target_id,
            'total': int(total),
            'parts': parts,
            'first_hit': int(first_hit),
            'poison': max(0, after_poison - before_poison),
            'display': engine._format_damage_parts(parts) if parts else ('0D' if total == 0 else f'{total}D'),
        }
        if include_outcome:
            sim._prediction_drive_pending(int(responder_id))
            result['outcome'] = sim._prediction_extract_outcome(log_start, outcome_before, outcome_names)
        return result
    except Exception:
        return {'target_player_id': target_id, 'total': 0, 'parts': [], 'display': ''}
    finally:
        engine._release_prediction_copy_callbacks(sim)


def build_response_damage_prediction(
    engine: GameEngine, responder_id: int, counter_cards: Iterable[CardInstance | dict] | None,
) -> dict:
    baseline = engine._simulate_pending_response_damage(responder_id, None, include_outcome=True)
    base_total = int(baseline.get('total') or 0)
    predictions = {}
    for entry in counter_cards or []:
        if isinstance(entry, CardInstance):
            instance_id = entry.instance_id
        elif isinstance(entry, dict):
            instance_id = entry.get('instance_id')
        else:
            instance_id = None
        try:
            instance_id = int(instance_id)
        except Exception:
            continue
        after = engine._simulate_pending_response_damage(responder_id, instance_id)
        after_total = int(after.get('total') or 0)
        reduction = max(0, base_total - after_total)
        predictions[str(instance_id)] = {
            'after': after,
            'reduction': reduction,
            'reduction_display': f'-{engine._format_damage_parts([reduction])}' if reduction > 0 else '',
        }
    return {
        'no_counter': baseline,
        'counters': predictions,
    }


def build_disguised_response_prediction(
    engine: GameEngine, responder_id: int, played_card: dict, counter_cards: Iterable[CardInstance | dict] | None,
) -> dict:
    disguised = engine._sewers_confusion_disguise(responder_id, played_card)
    if not disguised:
        return engine.build_response_damage_prediction(responder_id, counter_cards or [])
    sim = copy.deepcopy(engine)
    try:
        if isinstance(getattr(sim, 'pending_response', None), dict):
            sim.pending_response = copy.deepcopy(sim.pending_response)
            sim.pending_response['card'] = disguised
            try:
                fake_card = CardInstance.from_dict(disguised)
                sim.pending_response['is_precision'] = 'precision' in sim._effective_card_flags(fake_card)
            except Exception:
                pass
        return sim.build_response_damage_prediction(responder_id, counter_cards or [])
    finally:
        engine._release_prediction_copy_callbacks(sim)


def pending_response_would_be_lethal_for(engine: GameEngine, player_id: int) -> bool:
    pending = engine.pending_response or getattr(engine, '_pending_response_preview', None)
    if pending is None or not (0 <= player_id < len(engine.players)):
        return False
    if int(getattr(engine.players[player_id], 'health', 0) or 0) <= 0:
        return False
    sim = None
    try:
        sim = copy.deepcopy(engine)
        if sim.pending_response is None:
            preview = getattr(sim, '_pending_response_preview', None)
            if preview is not None:
                sim.pending_response = preview
        if sim.pending_response is None or not (0 <= player_id < len(sim.players)):
            return False
        before = int(getattr(sim.players[player_id], 'health', 0) or 0)
        if before <= 0:
            return False
        sim.handle_response(player_id, None)
        after = int(getattr(sim.players[player_id], 'health', before) or 0)
        return after <= 0
    except Exception:
        return False
    finally:
        engine._release_prediction_copy_callbacks(sim)
