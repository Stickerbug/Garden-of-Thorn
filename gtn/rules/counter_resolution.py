"""Equipment threat checks, pending plays and accepted counter effects."""

from __future__ import annotations

from collections.abc import Iterable, Iterator
from typing import TYPE_CHECKING, Any, Callable, Protocol

from cards import CardInstance

if TYPE_CHECKING:
    from .game_engine_state import EquipmentInstance, PlayerState


def select_equipment_destruction_targets(
    equipment: Iterable[EquipmentInstance], *, target_instance_id: Any = None, destroy_all: bool = False,
) -> list[EquipmentInstance] | None:
    """Pick destructible equipment in order, returning None for an unparseable instance ID."""
    candidates = [item for item in equipment if 'indestructible' not in item.card_instance.flags]
    if target_instance_id is None:
        return candidates if destroy_all else candidates[:1]

    try:
        selected_id = int(target_instance_id)
    except (TypeError, ValueError):
        return None
    return [item for item in candidates if getattr(item.card_instance, 'instance_id', None) == selected_id]


def iter_unprotected_equipment(
    owner: PlayerState, candidates: Iterable[EquipmentInstance],
) -> Iterator[EquipmentInstance]:
    """Yield vulnerable targets in order without spending the owner's protection."""
    remaining = max(0, int(getattr(owner, 'equipment_protection', 0) or 0))
    for equipment in candidates:
        if int(getattr(equipment, 'armor', 0) or 0) > 0:
            continue
        if remaining > 0:
            remaining -= 1
            continue
        yield equipment


def restore_pending_play_card(pending: dict, *, restore_bio_snapshot: bool) -> CardInstance:
    """Rebuild the source card with the costs recorded when the window opened."""
    card = CardInstance.from_dict(pending['card'])
    card._paid_e_this_play = max(
        0,
        int(pending.get('paid_e', getattr(card, 'cost_e', 0)) or 0),
    )
    card._paid_m_this_play = max(
        0,
        int(pending.get('paid_m', getattr(card, 'cost_m', 0)) or 0),
    )
    if restore_bio_snapshot and isinstance(pending.get('bio_pre_play_snapshot'), dict):
        card._bio_pre_play_snapshot = dict(pending.get('bio_pre_play_snapshot') or {})
    return card


class _Responder(Protocol):
    untargetable: int


class _CounterEngine(Protocol):
    _game_over_defer_depth: int
    negated_card: bool

    def pn(self, player_id: int, /) -> str: ...
    def log_msg(self, msg: str, /) -> None: ...
    def _card_log_marker(self, card: CardInstance, /) -> str: ...
    def _note_achievement_counter_success(self, responder_id: int, /) -> None: ...
    def _dispatch_own_card_countered(self, player_id: int, responder_id: int, card: CardInstance, /) -> None: ...
    def _prepare_ocean_charge_for_play(self, card: CardInstance, /) -> None: ...
    def _atomic_charge_self_damage(
        self, player_id: int, card: CardInstance, params: dict, log: str, choice: dict | None, context: dict, /
    ) -> None: ...
    def _execute_counter_effect(
        self, responder_id: int, counter: CardInstance, card: CardInstance, player_id: int, prediction: dict, /
    ) -> None: ...
    def _is_status_immune(self, responder_id: int, /) -> bool: ...
    def _execute_card_effect(self, player_id: int, card: CardInstance, choice: dict | None, /) -> dict: ...
    def _execute_card_effect_half_damage(
        self, player_id: int, card: CardInstance, choice: dict | None, /, *, dodge_target_id: int
    ) -> dict: ...
    def _clamp_response_props(self, responder_id: int, snapshot: dict, /) -> None: ...
    def _after_response_result(self, player_id: int, result: dict, /) -> dict: ...
    def _check_game_over(self) -> object: ...


class CounterEffectWatch(Protocol):
    """Per-call mode state, captured before charge and sampled before reopening."""

    def effect_resolved(self) -> None: ...
    def finalize(self) -> None: ...


def resolve_accepted_counter(
    engine: _CounterEngine,
    *,
    player_id: int,
    responder_id: int,
    responder: _Responder,
    card: CardInstance,
    counter: CardInstance,
    pending: dict,
    choice: dict | None,
    pending_damage_prediction: dict,
    watch_effect: Callable[[], CounterEffectWatch] | None = None,
    reopen_window: Callable[[dict, int], dict | None] | None = None,
    after_counter_card: Callable[[int, CardInstance], None] | None = None,
    advance_turn: Callable[[], bool] | None = None,
) -> dict:
    """Apply the shared phases without taking over admission or a mode's aftermath.

    Mode hooks are ordered: watch before deferral; sample the resolved counter
    (not the original play); try reopening; after deferral, clean up and check
    the win, then advance. The optional card tail is only for settled plays.
    """
    # The original play can inspect this flag through the declarative runtime.
    card._play_was_countered_this_play = True
    engine.log_msg(f"{engine.pn(responder_id)}使用{counter.name_cn}{engine._card_log_marker(counter)}进行反制！")
    engine._note_achievement_counter_success(responder_id)
    engine._dispatch_own_card_countered(player_id, responder_id, card)

    from engine_runtime_support import response_resolution_declaration, run_response_after_resolution

    resolution = response_resolution_declaration(counter)
    clamped_props = [
        str(prop) for prop in (resolution.get('clamp_responder_props') or [])
        if isinstance(prop, str)
    ]
    responder_prop_snapshot = {
        prop: int(getattr(responder, prop, 0) or 0) for prop in clamped_props
    }
    watch = watch_effect() if watch_effect is not None else None
    engine._game_over_defer_depth += 1
    try:
        engine._prepare_ocean_charge_for_play(counter)
        engine._atomic_charge_self_damage(responder_id, counter, {}, '', None, {'target_id': responder_id})
        engine._execute_counter_effect(responder_id, counter, card, player_id, pending_damage_prediction)
        if watch is not None:
            watch.effect_resolved()
        is_precision = pending.get('is_precision', False)
        reopened = reopen_window(pending, responder_id) if reopen_window is not None else None
        snapshot_card = False
        if reopened is not None:
            # Remaining targets may respond. Run this counter's declared tail,
            # but do not settle the original play or clamp its granted status yet.
            result = reopened
        elif resolution.get('halve_precision'):
            # Bubble still lets the original card reach its normal zone. Immunity
            # resolves it normally and deliberately skips the property clamp.
            if engine._is_status_immune(responder_id):
                result = engine._execute_card_effect(player_id, card, choice)
            else:
                result = {'success': True, 'countered': True}
                if is_precision:
                    engine._execute_card_effect_half_damage(player_id, card, choice, dodge_target_id=responder_id)
                    result['precision_halved'] = True
                else:
                    engine._execute_card_effect(player_id, card, choice)
                engine._clamp_response_props(responder_id, responder_prop_snapshot)
                snapshot_card = True
        else:
            if resolution.get('negate_bloom'):
                engine.negated_card = True
            if resolution.get('suppress_responder_untargetable'):
                old_untargetable = max(0, int(getattr(responder, 'untargetable', 0) or 0))
                responder.untargetable = 0
                try:
                    result = engine._execute_card_effect(player_id, card, choice)
                finally:
                    responder.untargetable = old_untargetable
            else:
                result = engine._execute_card_effect(player_id, card, choice)

        run_response_after_resolution(engine, responder_id, counter, card, resolution.get('after_resolution'))
        if reopened is None and after_counter_card is not None:
            after_counter_card(responder_id, counter)
        if snapshot_card:
            # Snapshot after both tails: declarative steps can change this card.
            result['card'] = card.to_dict()
        return engine._after_response_result(player_id, result)
    finally:
        engine._game_over_defer_depth -= 1
        if watch is not None:
            watch.finalize()
        engine._check_game_over()
        if advance_turn is not None:
            advance_turn()
