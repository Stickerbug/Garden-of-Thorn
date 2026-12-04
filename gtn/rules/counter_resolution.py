"""Equipment threat checks, response windows, and counter settlement."""

from __future__ import annotations

import time
from collections.abc import Iterable, Iterator
from typing import TYPE_CHECKING, Any, Callable, Protocol

from cards import CardInstance
from gtn.rules.card_declarations import card_applies_hand_charge, response_resolution_declaration
from gtn.rules.card_movement import discard_or_exile_after_play
from gtn.rules.runtime_inputs import card_event_declaration
from mod_spec_v2 import RESPONSE_REQUIRES_LETHAL

if TYPE_CHECKING:
    from game_engine import GameEngine
    from game_engine_2v2 import GameEngine2v2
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


def can_pay_counter_card(self: GameEngine, player_id: int, card: CardInstance | None) -> bool:
    if not (0 <= player_id < len(self.players)) or card is None:
        return False
    ps = self.players[player_id]
    return int(getattr(card, 'cost_e', 0) or 0) <= int(ps.elixir or 0) and int(getattr(card, 'cost_m', 0) or 0) <= int(ps.magic or 0)


def counter_card_can_counter_pending(self: GameEngine, player_id: int, counter_card: CardInstance) -> bool:
    card_def = counter_card.card_def
    destroys_equipment = card_def.response_trigger == 'equipment_destroy'
    response = card_event_declaration(card_def, 'on_response') or {}
    requires_lethal = response.get(RESPONSE_REQUIRES_LETHAL) is True
    if not destroys_equipment and not requires_lethal:
        return True
    pending = self.pending_response or getattr(self, '_pending_response_preview', None) or {}
    try:
        source_id = int(pending.get('player_id', -1))
    except (TypeError, ValueError):
        return False
    if destroys_equipment:
        played_card_data = pending.get('card')
        try:
            played_card = (
                CardInstance.from_dict(played_card_data)
                if isinstance(played_card_data, dict)
                else None
            )
        except (TypeError, ValueError, KeyError):
            return False
        if played_card is None:
            return False
        eligible_owners = self._equipment_destroy_response_player_ids(
            source_id,
            played_card,
            pending.get('original_choice'),
        )
        if player_id not in eligible_owners:
            return False
    return not requires_lethal or (source_id != player_id and self._pending_response_would_be_lethal_for(player_id))


def execute_counter_effect(
    self: GameEngine, responder_id: int, counter_card: CardInstance, original_card: CardInstance,
    original_player_id: int | None = None, pending_damage_prediction: dict | None = None,
    *, bind_original_attacker: bool = False,
) -> None:
    """Run a counter's effects, settle its card and publish the usage event."""
    responder = self.players[responder_id]
    response_target_id = original_player_id if original_player_id is not None else 1 - responder_id
    resolution = response_resolution_declaration(counter_card)
    definition = counter_card.card_def
    if self._card_has_v2_event(definition, 'on_response'):
        prediction = pending_damage_prediction or {}
        damage = int(prediction.get('total') or 0)
        parts = prediction.get('parts') or ()
        first_hit = int(prediction.get('first_hit') or (parts[0] if parts else 0) or 0)
        context = {
            'event': 'response',
            'source_id': responder_id,
            'target_id': response_target_id,
            'response_target_id': response_target_id,
            'defender_id': responder_id,
            'target_player_explicit': True,
            'original_card_instance_id': getattr(original_card, 'instance_id', None),
            'original_card_def_id': getattr(original_card, 'def_id', ''),
            'original_card': original_card,
            'incoming_damage': damage,
            'first_damage': first_hit,
            'first_hit_damage': first_hit,
            'damage_amount': damage,
            'incoming_damage_parts': list(parts),
        }
        if bind_original_attacker:
            context['_counter_attacker_id'] = original_player_id
        self._run_v2_card_event(
            responder_id,
            counter_card,
            'on_response',
            {'target_player': response_target_id},
            context,
        )
    elif self._has_script_entry(definition, 'response'):
        self._run_effect_list(
            responder_id,
            counter_card,
            self._get_script_effects(definition, 'response'),
            None,
            {'event': 'response', 'source_id': responder_id, 'target_id': response_target_id},
        )
    elif definition.effects:
        counter_effects = [e for e in definition.effects
                           if (isinstance(e, dict) and e.get('type', '').startswith('counter_'))
                           or (isinstance(e, str) and e.startswith('counter_'))]
        for effect in counter_effects:
            if isinstance(effect, str):
                eff_type = effect
                params = {}
                log = ''
            else:
                eff_type = effect.get('type', '')
                params = effect.get('params', {})
                log = effect.get('log', '')
            handler = getattr(self, f'_atomic_{eff_type}', None)
            if handler:
                handler(responder_id, counter_card, params, log, None, 'counter')
    exile_responded = resolution.get('exile_responded')
    negate_responded = resolution.get('negate_responded')
    if exile_responded:
        original_card.instance_flags.add('exile')
    if negate_responded:
        original_card.instance_flags.add('ocean_nitro_negated')
    if negate_responded or exile_responded:
        log_template = resolution.get('log')
        if isinstance(log_template, str) and log_template:
            self.log_msg(self._format_step_log(
                log_template,
                source=self.pn(responder_id),
                target=self.pn(response_target_id),
                name=getattr(counter_card, 'name_cn', ''),
            ))
    discard_or_exile_after_play(self, responder, responder_id, counter_card)
    self._note_achievement_play(responder_id, counter_card)
    self._dispatch_card_event('card_used', responder_id, counter_card,
                              target_id=response_target_id)


def clamp_response_props(self: GameEngine, responder_id: int, snapshot: dict | None) -> None:
    """Clamp response-granted props back to their pre-response value.

    Counter cards such as Bubble hand the responder a buff that must not
    protect them from the very card they countered; the declaration lists
    those props in ``on_response.resolution.clamp_responder_props``.
    """
    if not snapshot or not (0 <= responder_id < len(self.players)):
        return
    if self._is_status_immune(responder_id):
        return
    responder = self.players[responder_id]
    for prop, value in snapshot.items():
        current = int(getattr(responder, prop, 0) or 0)
        setattr(responder, prop, min(current, int(value)))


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


class _TeamCounterDeaths:
    """Track only health losses from the counter itself, before a possible reopen."""

    def __init__(self, engine: GameEngine2v2) -> None:
        self.engine = engine
        self.alive_before = [player.health > 0 for player in engine.players]
        self.dead_ids: list[int] = []

    def effect_resolved(self) -> None:
        self.dead_ids = [
            candidate
            for candidate, was_alive in enumerate(self.alive_before)
            if was_alive and self.engine.players[candidate].health <= 0
        ]

    def finalize(self) -> None:
        if not self.dead_ids:
            return
        engine = self.engine
        counter_death_mask = [candidate in self.dead_ids for candidate in range(len(engine.players))]
        engine._game_over_defer_depth += 1
        try:
            engine._finalize_deferred_card_deaths(counter_death_mask)
        finally:
            engine._game_over_defer_depth -= 1


def _resolve_unopposed_play(self: GameEngine, player_id: int, card: CardInstance, choice: dict | None) -> dict:
    return self._after_response_result(player_id, self._execute_card_effect(player_id, card, choice))


def resolve_forced_response(self: GameEngine) -> dict:
    """Settle a privacy wait after the host's existing deadline."""
    pending = self.pending_response
    if not isinstance(pending, dict) or not pending.get('forced_wait'):
        return {'success': False, 'error': '没有待结算的强制反制窗口'}
    self.pending_response = None
    player_id = int(pending['player_id'])
    card = restore_pending_play_card(pending)
    return _resolve_unopposed_play(self, player_id, card, pending.get('original_choice'))


def _admit_live_counter(
    self: GameEngine, responder: PlayerState, responder_id: int, instance_id: int,
    pending: dict, played_card: CardInstance, *, team_mode: bool,
) -> tuple[CardInstance | None, str]:
    counter = responder.find_hand_card(instance_id)
    if counter is None:
        return None, '反制牌已不在手牌中'
    cost_e = int(getattr(counter, 'cost_e', 0) or 0)
    cost_m = int(getattr(counter, 'cost_m', 0) or 0)
    if cost_e > responder.elixir or cost_m > responder.magic:
        return None, '资源不足，无法反制'
    previous_preview = getattr(self, '_pending_response_preview', None)
    self._pending_response_preview = pending
    try:
        if team_mode:
            # The team window had already validated this seat for the play.
            eligible = not self._card_blocks_response(played_card) and self._team_counter_matches_play(
                counter, played_card, responder_id, responder_is_target=True,
            )
        else:
            eligible = self._counter_card_can_counter_pending(responder_id, counter)
    finally:
        self._pending_response_preview = previous_preview
    if not team_mode and eligible:
        eligible = counter_trigger_matches(
            self, played_card, counter.card_def.response_trigger,
            responder_is_target=responder_id == pending.get('target_player_id'),
        )
    if not eligible:
        return None, '该牌不能反制当前行动'
    self._spend_resource(responder_id, 'elixir', cost_e, counter)
    self._spend_resource(responder_id, 'magic', cost_m, counter)
    removed = responder.remove_hand_card(instance_id)
    if removed is None:
        return None, '反制牌已不在手牌中'
    return removed, ''


def _settle_pending_response(
    self: GameEngine, pending: dict, responder_id: int, card_instance_id: int | None, *, team_mode: bool,
) -> dict:
    pending_damage_prediction = (
        self._simulate_pending_response_damage(responder_id, None)
        if card_instance_id is not None else None
    )
    self.pending_response = None
    player_id = pending['player_id']
    card = restore_pending_play_card(pending)
    choice = pending.get('original_choice')
    if card_instance_id is None:
        return _resolve_unopposed_play(self, player_id, card, choice)
    responder = self.players[responder_id]
    counter, error = _admit_live_counter(
        self, responder, responder_id, card_instance_id, pending, card, team_mode=team_mode,
    )
    if counter is None:
        # A stale duel counter settles as a pass. A team seat may still respond.
        if team_mode:
            self.pending_response = pending
            return {'success': False, 'error': error}
        return _resolve_unopposed_play(self, player_id, card, choice)
    return resolve_accepted_counter(
        self,
        player_id=player_id, responder_id=responder_id, responder=responder,
        card=card, counter=counter, pending=pending, choice=choice,
        pending_damage_prediction=pending_damage_prediction,
        watch_effect=(lambda: _TeamCounterDeaths(self)) if team_mode else None,
        reopen_window=self._reopen_response_for_others if team_mode else None,
        advance_turn=self._advance_dead_current_player_if_ready if team_mode else None,
    )


def resolve_duel_response(self: GameEngine, responder_id: int, card_instance_id: int | None) -> dict:
    pending = self.pending_response
    if pending is None:
        return {'success': False, 'error': '没有待响应的操作'}
    return _settle_pending_response(self, pending, responder_id, card_instance_id, team_mode=False)


def _team_counter_responder_id(entry: Any) -> int:
    if not isinstance(entry, dict):
        return -1
    try:
        return int(entry.get('responder_id', -1))
    except (TypeError, ValueError):
        return -1


def _team_counter_instance_id(entry: dict) -> int | None:
    try:
        return int(entry.get('instance_id'))
    except (AttributeError, TypeError, ValueError):
        return None


def team_counter_hand_card_is_payable(self: GameEngine2v2, responder_id: int, instance_id: Any) -> bool:
    """Read the first live instance with the counter ID in this seat's hand."""
    if not self._is_valid_player_id(responder_id):
        return False
    try:
        instance_id = int(instance_id)
    except (TypeError, ValueError):
        return False
    counter = self.players[responder_id].find_hand_card(instance_id)
    return counter is not None and self._can_pay_counter_card(responder_id, counter)


def _team_counter_is_payable(self: GameEngine2v2, entry: Any, responder_id: int) -> bool:
    return isinstance(entry, dict) and team_counter_hand_card_is_payable(self, responder_id, entry.get('instance_id'))


def pending_team_response_has_payable_counter(self: GameEngine2v2, pending: dict) -> bool:
    return any(
        _team_counter_is_payable(self, entry, _team_counter_responder_id(entry))
        for entry in pending.get('counter_cards') or ()
    )


def pass_pending_team_response(self: GameEngine2v2, responder_id: int, pending: dict) -> dict | None:
    remaining = []
    found = False
    for entry in pending.get('counter_cards') or ():
        if _team_counter_responder_id(entry) == responder_id:
            found = True
        else:
            remaining.append(entry)
    if not found:
        return {'success': False, 'error': '该玩家不在本次反制范围内'}
    pending['counter_cards'] = remaining
    passed = pending.setdefault('passed_responder_ids', [])
    if responder_id not in passed:
        passed.append(responder_id)
    if self._pending_response_has_payable_counter(pending):
        return {'success': True, 'response_passed': True, 'needs_response': True}
    return None


def resolve_team_response(self: GameEngine2v2, responder_id: int, card_instance_id: int | None) -> dict:
    pending = self.pending_response
    if pending is None:
        return {'success': False, 'error': '没有待响应的操作'}
    if not self._is_valid_player_id(responder_id):
        return {'success': False, 'error': '无效玩家'}
    if self.players[responder_id].health <= 0 and card_instance_id is not None:
        return {'success': False, 'error': '阵亡玩家无法进行反制'}
    if card_instance_id is None:
        result = self._pass_pending_response(responder_id, pending)
        if result is not None:
            return result
    else:
        eligible = (
            entry for entry in pending.get('counter_cards') or ()
            if _team_counter_responder_id(entry) == responder_id
        )
        first = next(eligible, None)
        if first is None:
            return {'success': False, 'error': '该玩家不在本次反制范围内'}
        try:
            selected_id = int(card_instance_id)
        except (TypeError, ValueError):
            return {'success': False, 'error': '无效反制牌'}
        if _team_counter_instance_id(first) != selected_id and not any(
            _team_counter_instance_id(entry) == selected_id for entry in eligible
        ):
            return {'success': False, 'error': '该牌不在本次反制范围内'}
    return _settle_pending_response(self, pending, responder_id, card_instance_id, team_mode=True)


def reopen_team_response_window(self: GameEngine2v2, pending: dict, responder_id: int) -> dict | None:
    """Continue a spread's response window with other seats that can still pay."""
    remaining = []
    for entry in pending.get('counter_cards') or ():
        owner_id = _team_counter_responder_id(entry)
        if owner_id not in (-1, int(responder_id)) and _team_counter_is_payable(self, entry, owner_id):
            remaining.append(entry)
    if not remaining:
        return None
    reopened = dict(pending)
    reopened['counter_cards'] = remaining
    reopened['forced_wait'] = False
    reopened['window_deadline'] = time.time() + self.FORCED_RESPONSE_WINDOW_SECONDS
    self.pending_response = reopened
    return {
        'success': True,
        'countered': True,
        'needs_response': True,
        'card': pending.get('card') or {},
    }
