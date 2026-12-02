"""Equipment threat checks, pending plays and accepted counter effects."""

from __future__ import annotations

from collections.abc import Iterable, Iterator
from typing import TYPE_CHECKING, Any, Callable, Protocol

from cards import CardInstance
from gtn.rules.card_declarations import card_applies_hand_charge

if TYPE_CHECKING:
    from game_engine import GameEngine
    from .game_engine_state import EquipmentInstance, PlayerState


DEFERRED_COUNTER_FLAGS = '_deferred_counter_flags'


def counter_trigger_matches(
    engine: GameEngine, played_card: CardInstance, trigger: str, *, responder_is_target: bool,
) -> bool:
    """Check the played card against a counter's trigger after choosing the responding seat."""
    if trigger == 'any':
        return True
    if trigger in ('thorn', 'bloom', 'root'):
        return trigger == played_card.card_def.card_type
    if trigger == 'targeted':
        return responder_is_target
    if trigger == 'hand_charge':
        return responder_is_target and card_applies_hand_charge(played_card)
    if trigger == 'heal':
        return engine._would_heal(played_card)
    if trigger == 'equipment_destroy':
        return engine._would_destroy_equipment(played_card)
    return False


def record_pending_play_costs(engine: GameEngine, card: CardInstance, pending: dict) -> None:
    """Keep the pre-payment snapshot and the actual costs across an interrupted play."""
    pending['bio_pre_play_snapshot'] = getattr(card, '_bio_pre_play_snapshot', None)
    pending['paid_e'] = engine._actual_card_elixir_cost(card)
    pending['paid_m'] = max(0, int(getattr(card, '_paid_m_this_play', getattr(card, 'cost_m', 0)) or 0))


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


def equipment_owner_has_imminent_destruction(
    engine: GameEngine, owner_id: int, *, target_instance_id=None, destroy_all: bool = False,
) -> bool:
    """Check actual equipment loss without spending armor or protection."""
    if not engine._valid_player_id(owner_id):
        return False
    owner = engine.players[owner_id]
    candidates = select_equipment_destruction_targets(
        owner.equipment, target_instance_id=target_instance_id, destroy_all=destroy_all,
    )
    return bool(candidates) and next(iter_unprotected_equipment(owner, candidates), None) is not None


def equipment_destroy_response_player_ids(
    engine: GameEngine, player_id: int, card: CardInstance | None, choice: dict | None = None,
    *, team_mode: bool = False,
) -> list[int]:
    """Find owners whose equipment loss could open a counter window."""
    if card is None or not engine._would_destroy_equipment(card):
        return []
    destroy_all = engine._card_has_flag(card, 'destroys_all_equipment')
    if destroy_all:
        owner_ids = range(len(engine.players))
        target_instance_id = None
    else:
        if team_mode:
            target_id = engine._selected_effect_target(player_id, choice)
            valid_target = engine._is_valid_player_id(target_id)
        else:
            target_id = engine._choice_target_from_choice(choice, 1 - player_id)
            valid_target = engine._valid_player_id(target_id)
        if not valid_target:
            return []
        owner_ids = (target_id,)
        target_instance_id = choice.get('target_instance_id') if isinstance(choice, dict) else None
    owners = []
    for owner_id in owner_ids:
        if not engine._equipment_owner_has_imminent_destruction(
            owner_id, target_instance_id=target_instance_id, destroy_all=destroy_all,
        ):
            continue
        if team_mode and (
            not engine._is_valid_player_id(owner_id) or engine.players[owner_id].health <= 0
        ):
            continue
        owners.append(owner_id)
    return owners


def restore_pending_play_card(pending: dict) -> CardInstance:
    """Rebuild the source card with its recorded costs and pre-play state."""
    card = CardInstance.from_dict(pending['card'])
    deferred_flags = pending.get(DEFERRED_COUNTER_FLAGS)
    if deferred_flags:
        card.instance_flags.update(deferred_flags)
    card._paid_e_this_play = max(
        0,
        int(pending.get('paid_e', getattr(card, 'cost_e', 0)) or 0),
    )
    card._paid_m_this_play = max(
        0,
        int(pending.get('paid_m', getattr(card, 'cost_m', 0)) or 0),
    )
    snapshot = pending.get('bio_pre_play_snapshot')
    if isinstance(snapshot, dict):
        card._bio_pre_play_snapshot = dict(snapshot)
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
        self, responder_id: int, counter: CardInstance, card: CardInstance, player_id: int, prediction: dict, /,
        *, bind_original_attacker: bool = False,
    ) -> None: ...
    def _is_status_immune(self, responder_id: int, /) -> bool: ...
    def _execute_card_effect(self, player_id: int, card: CardInstance, choice: dict | None, /) -> dict: ...
    def _execute_card_effect_half_damage(
        self, player_id: int, card: CardInstance, choice: dict | None, /, *, dodge_target_id: int
    ) -> dict: ...
    def _clamp_response_props(self, responder_id: int, snapshot: dict, /) -> None: ...
    def _counter_card_after_resolution(self, responder_id: int, counter: CardInstance, /) -> None: ...
    def _after_response_result(self, player_id: int, result: dict, /) -> dict: ...
    def _check_game_over(self) -> object: ...


class CounterEffectWatch(Protocol):
    """Per-call mode state, captured before charge and sampled before reopening."""

    def effect_resolved(self) -> None: ...
    def finalize(self) -> None: ...


def counter_card_after_resolution(engine: _CounterEngine, responder_id: int, counter_removed: CardInstance) -> None:
    """Apply Nitro's next-use cost after the play has reset temporary tags."""
    try:
        if 'mark:ocean:nitro' in (getattr(counter_removed.card_def, 'flags', ()) or ()):
            counter_removed.temp_heavy_value = max(0, int(getattr(counter_removed, 'temp_heavy_value', 0) or 0)) + 1
            counter_removed.instance_flags.add('temp_heavy')
            engine.log_msg(f"{counter_removed.name_cn}获得1层暂时沉重（下次打出费用+1）")
    except Exception:
        pass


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
    advance_turn: Callable[[], bool] | None = None,
) -> dict:
    """Apply the shared phases without taking over admission or a mode's aftermath.

    Mode hooks are ordered: watch before deferral; sample the resolved counter
    (not the original play); try reopening; after deferral, clean up and check
    the win, then advance. The counter card settles even if other seats still
    have their response window open.
    """
    # The original play can inspect this flag through the declarative runtime.
    card._play_was_countered_this_play = True
    engine.log_msg(f"{engine.pn(responder_id)}使用{counter.name_cn}{engine._card_log_marker(counter)}进行反制！")
    engine._note_achievement_counter_success(responder_id)
    engine._dispatch_own_card_countered(player_id, responder_id, card)

    from gtn.rules.card_declarations import response_resolution_declaration
    from gtn.rules.declared_card_effects import run_response_after_resolution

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
        engine._execute_counter_effect(
            responder_id, counter, card, player_id, pending_damage_prediction, bind_original_attacker=True,
        )
        if watch is not None:
            watch.effect_resolved()
        is_precision = pending.get('is_precision', False)
        reopened = None
        if reopen_window is not None:
            if resolution.get('exile_responded') or resolution.get('negate_responded'):
                # Carry the settled counter's flags across later passes or responses.
                flags = [flag for flag in ('exile', 'ocean_nitro_negated') if flag in card.instance_flags]
                pending = {**pending, DEFERRED_COUNTER_FLAGS: flags}
            reopened = reopen_window(pending, responder_id)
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
        engine._counter_card_after_resolution(responder_id, counter)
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
