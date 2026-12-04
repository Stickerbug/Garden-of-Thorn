"""Determine eligible PvP responders and publish their pending windows."""

from __future__ import annotations

import time
from typing import TYPE_CHECKING

from gtn.rules.card_declarations import card_applies_hand_charge, card_declares_opponent_affect
from gtn.rules.counter_resolution import record_pending_play_costs, team_counter_hand_card_is_payable

if TYPE_CHECKING:
    from cards import CardInstance
    from game_engine import GameEngine
    from game_engine_2v2 import GameEngine2v2


def _prepare_response_window(
    self: GameEngine, card: CardInstance, pending: dict, forced_wait: bool,
    *, responder_ids: list[int] | None = None,
) -> None:
    record_pending_play_costs(self, card, pending)
    if responder_ids is None and not forced_wait and not getattr(self, 'response_pacing', False):
        return
    pending['forced_wait'] = forced_wait
    if forced_wait:
        pending['forced_deadline'] = time.time() + self.FORCED_WAIT_SECONDS
        return
    if responder_ids is not None:
        pending['responder_ids'] = list(responder_ids)
        pending['passed_responder_ids'] = []
    pending['window_deadline'] = time.time() + self.FORCED_RESPONSE_WINDOW_SECONDS


def _publish_response_window(self: GameEngine, card: CardInstance, pending: dict) -> dict:
    self.pending_response = pending
    return {'success': True, 'needs_response': True, 'card': card.to_dict()}


def open_duel_response(
    self: GameEngine, player_id: int, card: CardInstance, choice: dict | None,
) -> dict | None:
    prev_choice = getattr(self, '_active_choice', None)
    prev_preview = getattr(self, '_pending_response_preview', None)
    if isinstance(choice, dict):
        self._active_choice = choice
    # Only attacks implicitly target the opponent.
    implicit_target = 1 - player_id if card.card_type == 'thorn' else -1
    response_target_id = self._choice_target_from_choice(choice, implicit_target)
    if not (0 <= response_target_id < len(self.players)):
        response_target_id = implicit_target
    # A declared opponent effect can also open a targeted response.
    if not (0 <= response_target_id < len(self.players)):
        if card.card_type != 'thorn' and card_declares_opponent_affect(card, player_id):
            response_target_id = 1 - player_id
    secondary_targets = self._secondary_attack_target_ids(card, choice)
    if response_target_id == player_id and 1 - player_id in secondary_targets:
        response_target_id = 1 - player_id
    card_snapshot = card.to_dict()
    flags = self._effective_card_flags(card)
    self._pending_response_preview = {
        'card': card_snapshot,
        'player_id': player_id,
        'target_player_id': response_target_id,
        'original_choice': choice,
        'is_precision': 'precision' in flags,
    }
    try:
        needs_response = _duel_response_needed(self, player_id, card, flags)
    finally:
        self._active_choice = prev_choice
        self._pending_response_preview = prev_preview
    forced_wait = False
    if needs_response:
        self._fire_window_open_hook(
            'on_response_window', player_id, response_target_id, card,
            window='response', def_id=getattr(card, 'def_id', ''),
        )
    else:
        # Non-equipment plays can open the short privacy window. No waiting
        # is needed when both of the opponent's public resources are empty.
        opponent = self.players[1 - player_id]
        opp_no_resources = (
            int(getattr(opponent, 'elixir', 0) or 0) <= 0
            and int(getattr(opponent, 'magic', 0) or 0) <= 0
        )
        if (
            not getattr(self, 'response_pacing', False)
            or getattr(card, 'card_type', '') == 'root'
            or self._card_blocks_response(card)
            or opp_no_resources
        ):
            return None
        forced_wait = True
    pending = {
        'card': card.to_dict(),
        'player_id': player_id,
        'target_player_id': response_target_id,
        'original_choice': choice,
        'is_precision': 'precision' in self._effective_card_flags(card),
    }
    _prepare_response_window(self, card, pending, forced_wait)
    return _publish_response_window(self, card, pending)


def _payable_duel_counter_exists(
    self: GameEngine, opponent_id: int, hand: list[CardInstance],
) -> bool:
    return any(
        self._can_pay_counter_card(opponent_id, candidate)
        and self._counter_card_can_counter_pending(opponent_id, candidate)
        for candidate in hand
    )


def _duel_response_needed(
    self: GameEngine, player_id: int, card: CardInstance, flags: set[str],
) -> bool:
    if 'stealth' in flags:
        return False
    opponent_id = 1 - player_id
    card_type = card.card_type
    precision = 'precision' in flags
    choice = getattr(self, '_active_choice', None)
    target_id = self._choice_target_from_choice(choice, opponent_id if precision or card_type == 'thorn' else -1)
    secondary_targets = self._secondary_attack_target_ids(card, choice)
    targets_opponent = target_id == opponent_id or opponent_id in secondary_targets
    hand = self.players[opponent_id].hand
    if precision:
        return targets_opponent and any(
            candidate.card_def.response_trigger in ('thorn', 'targeted')
            and self._can_pay_counter_card(opponent_id, candidate)
            and self._counter_card_can_counter_pending(opponent_id, candidate)
            for candidate in hand
        )
    if not targets_opponent and card_type != 'thorn':
        targets_opponent = card_declares_opponent_affect(card, player_id)
    if card_type == 'thorn' and 'wide_strike' not in flags and target_id == player_id and not targets_opponent:
        return False

    # Keep trigger priority and hand order. Ordinary hand cards need no cost checks.
    by_trigger: dict[str, list[CardInstance]] = {}
    for candidate in hand:
        trigger = candidate.card_def.response_trigger
        if isinstance(trigger, str) and trigger:
            by_trigger.setdefault(trigger, []).append(candidate)
    if targets_opponent:
        hand_charge = by_trigger.get('hand_charge')
        if hand_charge and card_applies_hand_charge(card) and _payable_duel_counter_exists(self, opponent_id, hand_charge):
            return True
        targeted = by_trigger.get('targeted')
        if targeted and _payable_duel_counter_exists(self, opponent_id, targeted):
            return True
    any_counter = by_trigger.get('any')
    if any_counter and _payable_duel_counter_exists(self, opponent_id, any_counter):
        return True
    matching_type = by_trigger.get(card_type) if card_type in ('thorn', 'bloom', 'root', 'guard') else None
    if matching_type and _payable_duel_counter_exists(self, opponent_id, matching_type):
        return True
    equipment = by_trigger.get('equipment_destroy')
    if equipment and self._would_destroy_equipment(card) and _payable_duel_counter_exists(self, opponent_id, equipment):
        return True
    heal = by_trigger.get('heal')
    return bool(heal and self._would_heal(card) and _payable_duel_counter_exists(self, opponent_id, heal))


def open_team_response(
    self: GameEngine2v2, player_id: int, card: CardInstance, choice: dict | None,
) -> dict | None:
    pending = self._build_pending_response_for_card(player_id, card, choice)
    if pending is None:
        return None
    return _publish_response_window(self, card, pending)


def team_response_target_ids(
    self: GameEngine2v2, player_id: int, card: CardInstance | None, choice: dict | None = None,
    *, effective_flags: set[str] | None = None,
) -> list[int]:
    if card is None:
        return []
    flags = effective_flags if effective_flags is not None else self._effective_card_flags(card)
    if 'wide_strike' in flags:
        return self._wide_strike_target_ids(player_id, card, effective_flags=flags)
    if getattr(card, 'card_type', '') == 'thorn':
        explicit_target_id = self._choice_target_from_choice(choice, -1)
        if explicit_target_id == player_id and 'self_target' in flags:
            target_id = player_id
        else:
            target_id = self._selected_attack_target(player_id, choice)
    else:
        target_id = self._selected_effect_target(player_id, choice)
    targets = [target_id] if self._is_valid_player_id(target_id) else []
    for secondary_target_id in self._secondary_attack_target_ids(card, choice):
        if self._is_valid_player_id(secondary_target_id) and secondary_target_id not in targets:
            targets.append(secondary_target_id)
    return targets


def build_team_response_window(
    self: GameEngine2v2, player_id: int, card: CardInstance, choice: dict | None = None,
) -> dict | None:
    flags = self._effective_card_flags(card)
    if 'stealth' in flags:
        return None
    target_ids = self._response_target_ids_for_card(player_id, card, choice, effective_flags=flags)
    # Prefer the chosen seat for the panel and prediction, then the first enemy.
    chosen_target_id = self._choice_target_from_choice(choice, -1)
    if chosen_target_id in target_ids:
        target_id = chosen_target_id
    elif target_ids:
        target_id = next((tid for tid in target_ids if self.is_enemy(player_id, tid)), target_ids[0])
    else:
        target_id = self._selected_effect_target(player_id, choice)
    prev_preview = getattr(self, '_pending_response_preview', None)
    self._pending_response_preview = {
        'player_id': player_id,
        'target_player_id': target_id,
        'card': card.to_dict(),
        'original_choice': choice,
        'is_precision': 'precision' in flags,
    }
    equipment_destroy_responders = self._equipment_destroy_response_player_ids(player_id, card, choice)
    candidates = []
    # Attacks allow the targeted seats to respond. Other cards allow enemies.
    # Owners whose equipment could be destroyed may also defend it.
    if getattr(card, 'card_type', '') == 'thorn':
        responder_ids = [
            tid for tid in (target_ids or [target_id])
            if self._is_valid_player_id(tid)
            and tid != player_id
            and self.players[tid].health > 0
        ]
    else:
        responder_ids = [
            responder_id for responder_id in range(len(self.players))
            if responder_id != player_id
            and self.players[responder_id].health > 0
            and self.is_enemy(player_id, responder_id)
        ]
    for responder_id in equipment_destroy_responders:
        if (
            self._is_valid_player_id(responder_id)
            and responder_id != player_id
            and self.players[responder_id].health > 0
            and responder_id not in responder_ids
        ):
            responder_ids.append(responder_id)

    try:
        response_targets = target_ids or [target_id]
        precision = 'precision' in flags
        for responder_id in responder_ids:
            if not self._is_valid_player_id(responder_id) or self.players[responder_id].health <= 0:
                continue
            responder_is_target = (
                responder_id in response_targets or responder_id in equipment_destroy_responders
            )
            for candidate in self.players[responder_id].hand:
                if precision and getattr(candidate.card_def, 'response_trigger', '') not in ('thorn', 'targeted'):
                    continue
                if self._team_counter_matches_play(
                    candidate, card, responder_id, responder_is_target=responder_is_target,
                ):
                    candidates.append((responder_id, candidate))
    finally:
        self._pending_response_preview = prev_preview
    forced_wait = not any(
        team_counter_hand_card_is_payable(self, responder_id, candidate.instance_id)
        for responder_id, candidate in candidates
    )
    if forced_wait and getattr(card, 'card_type', '') == 'root':
        return None
    counter_cards = []
    if not forced_wait:
        for responder_id, candidate in candidates:
            entry = candidate.to_dict()
            entry['responder_id'] = responder_id
            counter_cards.append(entry)
    pending = {
        'player_id': player_id,
        'target_player_id': target_id,
        'card': card.to_dict(),
        'original_choice': choice,
        'counter_cards': counter_cards,
        'is_precision': precision,
    }
    _prepare_response_window(self, card, pending, forced_wait, responder_ids=responder_ids)
    return pending
