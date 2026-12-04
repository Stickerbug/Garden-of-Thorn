"""Shared input, payment, and play rules for cards from hand."""

from __future__ import annotations

import math
import random
from dataclasses import dataclass
from typing import TYPE_CHECKING

from cards import ERROR_CARD_ID, CardDef, CardInstance
from gtn.rules.card_declarations import card_has_flag, card_resource_id
from gtn.rules.card_movement import discard_or_exile_after_play
from gtn.rules.equipment_placement import equip_played_card
from gtn.rules.game_engine_state import reset_card_after_play
from gtn.rules.pile_placement import reorder_deck
from gtn.rules.runtime_inputs import card_event_declaration, choice_card_instance_ids, iter_live_cards_by_instance_id
from mod_spec_v2 import SELECTION_PRICE_RESOURCES

if TYPE_CHECKING:
    from game_engine import GameEngine
    from gtn.rules.game_engine_state import PlayerState


def selection_price(card: CardInstance | None) -> dict:
    event = card_event_declaration(card.card_def, 'on_play') if card is not None else None
    return (event or {}).get('selection_price', {})


def selection_costs(engine: GameEngine, player_id: int, price: dict, candidate: CardInstance) -> dict[str, int]:
    return {
        resource: max(0, engine._eval_int(player_id, price[resource], candidate))
        for resource in SELECTION_PRICE_RESOURCES if resource in price
    }


def selection_payment_error(
    engine: GameEngine, player_id: int, costs: dict[str, int], reserve: CardInstance | None = None,
) -> str:
    player = engine.players[player_id]
    reserved_e = max(0, reserve.cost_e + engine._get_extra_e_for_card(player_id, reserve)) if reserve else 0
    reserved_m = reserve.cost_m if reserve else 0
    if player.elixir < costs.get('elixir', 0) + reserved_e:
        return '能量不足'
    if player.magic < costs.get('magic', 0) + reserved_m:
        return '魔力不足'
    return ''


def check_hand_play_start(
    engine: GameEngine, player: PlayerState, player_id: int, card: CardInstance, card_instance_id: int,
) -> dict | None:
    """Return an early play result before resolving or changing its target."""
    is_forced_auto_play = (
        getattr(engine, '_allow_out_of_turn_auto_play_for', None) == player_id
        or getattr(engine, '_auto_resolve_choices_for', None) == player_id
    )
    if is_forced_auto_play and engine._forced_auto_play_blocked(player_id):
        return {'success': False, 'error': '眩晕时无法自动打出卡牌'}
    if card.def_id == ERROR_CARD_ID:
        player.remove_hand_card(card_instance_id)
        return {'success': True, 'card': card.to_dict(), 'ignored': True}
    if engine.pending_response is not None:
        return {'success': False, 'error': '等待反制响应'}
    if getattr(engine, 'pending_v2_ui', None) is not None:
        return {'success': False, 'error': 'Waiting for mod UI response'}
    return None


def can_play_card(self: GameEngine, player_id: int, card: CardInstance) -> tuple[bool, str]:
    """Check the play context, card-specific restrictions and current resources."""
    if not self._valid_player_id(player_id):
        return False, "无效玩家"
    from gtn.rules.declared_card_effects import refresh_dynamic_costs
    refresh_dynamic_costs(self)
    ps = self.players[player_id]
    if ps.health <= 0:
        return False, "阵亡玩家无法行动"
    card_def = card.card_def
    if (
        card_def.card_type == 'guard'
        and not self._has_script_entry(card_def, 'play')
        and not card_def.effects
        and not self._card_has_v2_event(card_def, 'on_play')
    ):
        return False, "反制牌只能通过响应机制使用"
    auto_play_actor = getattr(self, '_allow_out_of_turn_auto_play_for', None)
    if self.phase != 'action' or (self.current_player != player_id and auto_play_actor != player_id):
        return False, "不是你的回合"
    if not self._is_status_immune(player_id):
        if card_def.card_type == 'thorn':
            if self._action_limit_status_value(player_id, 'attack_blocked', 'attack_blocked', '禁攻') > 0:
                return False, "本回合无法使用攻击牌"
        elif self._action_limit_status_value(player_id, 'attack_only', 'attack_only', '仅攻击') > 0:
            return False, "本回合只能使用攻击牌"
        if self._action_limit_status_value(
            player_id, 'magic_blocked', 'magic_blocked', '魔力封锁', 'troll_cards:magic_blocked',
        ) > 0 and card.cost_m > 0:
            return False, "本回合无法使用带有魔力消耗的卡牌"
    if ps.shovel_active:
        return False, "链子效果中，无法使用卡牌"
    requirements_ok, requirements_reason = self._satisfies_play_requirements(player_id, card)
    if not requirements_ok:
        return False, requirements_reason
    if not self._card_play_requirements(card):
        # Cards without a declaration can still opt into a built-in gate by mark.
        fallback_reason = self._builtin_play_requirement_failure(player_id, card)
        if fallback_reason:
            return False, fallback_reason
    from gtn.rules.formal_logic_runtime import can_play_formal_card
    formal_allowed, formal_reason = can_play_formal_card(self, player_id, card)
    if not formal_allowed:
        return False, formal_reason
    extra_e = self._get_extra_e_for_card(player_id, card)
    total_e = max(0, card.cost_e + extra_e)
    if total_e > ps.elixir:
        return False, f"能量不足（需要{total_e}E，当前{ps.elixir}E）"
    magic_cost = card.cost_m
    if magic_cost > ps.magic:
        return False, f"魔力不足（需要{magic_cost}M，当前{ps.magic}M）"
    return True, ""


def check_hand_play_permission(
    engine: GameEngine, player_id: int, card: CardInstance, *, no_cost: bool,
) -> dict | None:
    """Free automatic plays still require permission apart from resource costs."""
    allowed, reason = engine.can_play_card(player_id, card)
    if allowed or (no_cost and ('能量不足' in reason or '魔力不足' in reason)):
        return None
    return {'success': False, 'error': reason}


def card_local_id_values(engine: GameEngine, card_or_def: CardInstance | CardDef | None) -> set[str]:
    """Collect the stored, legacy, and runtime IDs used by existing play counts."""
    values = set()
    if card_or_def is None:
        return values
    for value in (
        getattr(card_or_def, 'def_id', ''),
        getattr(card_or_def, 'id', ''),
        getattr(card_or_def, 'legacy_id', ''),
    ):
        if value:
            values.add(str(value))
    card_def = getattr(card_or_def, 'card_def', None)
    if card_def is not None and card_def is not card_or_def:
        values.update(engine._card_local_id_values(card_def))
        # A normal definition's resource IDs were already read in the recursive call.
        if type(card_def) is CardDef and 'card_def' not in vars(card_def):
            return values
    resource = getattr(card_def or card_or_def, 'v2_resource', {}) or {}
    if isinstance(resource, dict):
        for key in ('id', 'legacy_id', 'runtime_id'):
            value = resource.get(key)
            if value:
                values.add(str(value))
    return values


def cards_played_this_turn_count(engine: GameEngine, player: PlayerState, card: CardInstance) -> int:
    played = getattr(player, 'cards_played_this_turn', None)
    if not played:
        return 0
    identifiers = engine._card_local_id_values(card)
    if not identifiers:
        identifiers = {str(getattr(card, 'def_id', '') or '')}
    total = 0
    for identifier in identifiers:
        try:
            total += int(played.get(identifier, 0) or 0)
        except Exception:
            continue
    return total


def extra_elixir_cost(engine: GameEngine, player_id: int, card: CardInstance) -> int:
    """Apply the repeat-play surcharge, hand discounts and declared cost events."""
    player = engine.players[player_id]
    extra = 0
    if getattr(player, 'cards_played_this_turn', None):
        symbiosis = (
            card_has_flag(card, 'symbiosis') if type(card) is CardInstance
            else 'symbiosis' in card.flags
        )
        if not symbiosis:
            extra = engine._cards_played_this_turn_count(player, card)
    if engine._card_has_flag(card, 'reduce_extra_e_per_copy'):
        try:
            copies_in_hand = sum(
                1 for other in player.hand
                if other is not card and engine._card_has_flag(other, 'reduce_extra_e_per_copy')
            )
        except Exception:
            copies_in_hand = 0
        extra -= copies_in_hand
    # Frost and custom statuses share the same declared on_cost event.
    return extra + engine._run_declared_cost_modifiers(player_id, card, 'e')


def generate_automatic_play_choice(
    engine: GameEngine, player_id: int, card: CardInstance, choice: dict | None,
    *, target_player_id: int = -1,
) -> tuple[dict | None, dict | None]:
    """Fill a missing choice for an automatic play, or return its rejection."""
    if (
        getattr(engine, '_auto_resolve_choices_for', None) != player_id
        or not engine._card_needs_choice(card)
        or engine._choice_satisfies_request(card, choice)
    ):
        return None, None
    request = engine._get_choice_request(card, choice)
    choice_type = engine._choice_type_for_effect(request, card)
    preview = {
        'card': card.to_dict(),
        'player_id': player_id,
        'choice_type': choice_type,
        'choice_params': engine._effect_params(request),
        'target_player_id': (
            target_player_id if target_player_id >= 0
            else engine._choice_target_id_for_request(player_id, request)
        ),
        'original_choice': dict(choice) if isinstance(choice, dict) else None,
    }
    generated = engine._default_choice_for_pending(preview)
    if not isinstance(generated, dict):
        return None, None
    # A separate hand picker identifies its own zone owner. Keep the play target.
    selected_target_id = (
        target_player_id if target_player_id >= 0 else engine._choice_target_from_choice(choice)
    )
    if (
        choice_type != 'choose_card_from_hand'
        or selected_target_id < 0
        or not engine._card_has_flag(card, 'combined_choice_target')
    ):
        return generated, None
    if not engine._target_can_be_selected(
        player_id, selected_target_id, alive_required=not engine._play_allows_dead_target(card),
    ):
        return None, {'success': False, 'error': '没有可选中的玩家'}
    return {
        **generated,
        'target_player': selected_target_id,
        'target_player_id': selected_target_id,
        'target_id': selected_target_id,
    }, None


def request_card_play_input(
    engine: GameEngine, player_id: int, card: CardInstance, choice: dict | None,
) -> dict | None:
    if engine._card_needs_choice(card) and not engine._choice_satisfies_request(card, choice):
        queued = engine._queue_card_choice(player_id, card, choice, already_paid=False)
        if queued:
            return queued
    if not engine._defer_v2_before_play_until_choice(card, choice):
        engine._run_v2_play_hook('before_play_card', player_id, card, choice)
        if getattr(engine, 'pending_v2_ui', None) is not None:
            return {'success': True, 'needs_v2_ui': True, 'card': card.to_dict()}
    return None


def typed_hand_choice_matches(
    engine: GameEngine, player_id: int, owner_id: int | None, card: CardInstance,
    params: dict, choice: dict,
) -> bool:
    if not isinstance(choice, dict):
        return False
    selection = choice_card_instance_ids(choice)
    minimum = max(0, engine._eval_int(player_id, params.get('min_count', 1), card, 1))
    maximum = max(minimum, engine._eval_int(player_id, params.get('max_count', minimum), card, minimum))
    if not minimum <= len(selection) <= maximum:
        return False
    try:
        selected_ids = {int(instance_id) for instance_id in selection}
    except (TypeError, ValueError, OverflowError):
        return False
    if len(selected_ids) != len(selection):
        return False
    candidates = engine._choice_request_candidate_cards(
        'choose_cards_from_hand', params, player_id, card, owner_id,
    )
    return selected_ids.issubset(candidate.instance_id for candidate in candidates)


def choice_request_satisfied(
    self: GameEngine, effect: dict | None, choice: dict | None, card: CardInstance | None = None,
) -> bool:
    """Validate a submitted play choice against the live card zones."""
    if not isinstance(effect, dict):
        return True
    params = self._effect_params(effect)
    choice_type = self._choice_type_for_effect(effect, card)
    current_iid = getattr(card, 'instance_id', None)
    if choice_type in ('choose_card_from_hand', 'choose_cards_from_hand', 'choose_card_to_discard'):
        # Resolve the zone owner even for mandatory picks: a selector can consume RNG.
        request_owner = self._choice_target_from_choice(choice, -1)
        if self._valid_player_id(request_owner):
            owner_id = request_owner
        else:
            owner_id, _, _ = self._find_card_location(card)
            request_owner = self._choice_target_id_for_request(
                owner_id if owner_id is not None else 0, effect,
            )
            if self._valid_player_id(request_owner):
                owner_id = request_owner
        if params.get('continue_on_cancel'):
            owner = self.players[owner_id] if owner_id is not None and 0 <= owner_id < len(self.players) else None
            has_selectable_card = any(
                getattr(hand_card, 'instance_id', None) != current_iid
                and self._card_selectable_by_action(hand_card)
                for hand_card in getattr(owner, 'hand', [])
            )
            if not has_selectable_card:
                return True
    if not isinstance(choice, dict):
        return False
    if choice.get('cancelled') and params.get('continue_on_cancel'):
        return True
    if choice_type == 'choose_cards_from_hand' and params.get('card_type') not in (None, '', 'any'):
        player_id, _, _ = self._find_card_location(card)
        if player_id is None:
            player_id = self.current_player
        owner_id = self._choice_target_id_for_request(player_id, effect)
        if not typed_hand_choice_matches(self, player_id, owner_id, card, params, choice):
            return False
    request_kind = self._request_kind_of(effect)
    if request_kind == 'target' or choice_type == 'choose_target':
        return self._choice_target_from_choice(choice) >= 0
    if request_kind == 'confirm' or choice_type == 'confirm':
        return any(key in choice for key in ('confirmed', 'accepted'))
    single_id = choice.get('target_instance_id')
    if current_iid is not None:
        if single_id == current_iid:
            return False
        ids = choice.get('target_instance_ids')
        if isinstance(ids, list) and current_iid in ids:
            return False
    first_selected = None
    submitted_ids = choice_card_instance_ids(choice)
    for selected_card in iter_live_cards_by_instance_id(self, submitted_ids):
        if selected_card is None or not self._card_selectable_by_action(selected_card):
            return False
        if first_selected is None:
            first_selected = selected_card
    filter_spec = params.get('filter') if isinstance(params, dict) else None
    if isinstance(filter_spec, dict) and filter_spec and request_kind == 'card':
        owner_id, _, _ = self._find_card_location(card)
        if owner_id is None:
            owner_id = int(getattr(self, 'current_player', 0) or 0)
        if single_id is None or first_selected is None or not self._card_matches_filter(
            first_selected, filter_spec, owner_id, source_card=card,
        ):
            return False
    if choice_type == 'choose_same_attacks_from_hand':
        ids = choice.get('target_instance_ids')
        return isinstance(ids, list) and bool(ids)
    if choice_type == 'choose_cards_from_hand':
        ids = choice.get('target_instance_ids')
        if isinstance(ids, list) and bool(ids):
            if self._card_has_flag(card, 'fusion_pair_request'):
                try:
                    normalized_ids = [int(instance_id) for instance_id in ids]
                except (TypeError, ValueError):
                    return False
                if len(normalized_ids) != 2 or len(set(normalized_ids)) != 2:
                    return False
                selected_cards = [self._find_card_by_instance_id(instance_id) for instance_id in normalized_ids]
                if any(selected_card is None for selected_card in selected_cards):
                    return False
                selected_locations = [self._find_card_location(selected_card) for selected_card in selected_cards]
                selected_owner_ids = {location[0] for location in selected_locations}
                if len(selected_owner_ids) != 1 or any(location[1] != 'hand' for location in selected_locations):
                    return False
                source_owner_id, _, _ = self._find_card_location(card)
                selected_owner_id = next(iter(selected_owner_ids))
                if source_owner_id is not None and selected_owner_id != source_owner_id:
                    return False
                if any(selected_card.card_type != 'thorn' for selected_card in selected_cards):
                    return False
                if selected_cards[0].def_id != selected_cards[1].def_id:
                    return False
            return True
        # Round 84 / 批次 CF：``min_count`` 的缺省**按窗口类型分流**（不是两条路径冲突）：
        # "手牌多选"= 必须选，缺省 1；"牌堆/弃牌堆多选"= 可以一张都不选，缺省 0。
        # 两个默认值都具名了，免得以后再被当成"不一致"来"统一"。
        min_count = self._eval_int(
            0, params.get('min_count', self.MIN_COUNT_DEFAULT_MUST_PICK), card,
            self.MIN_COUNT_DEFAULT_MUST_PICK,
        ) if params else self.MIN_COUNT_DEFAULT_MUST_PICK
        max_count = self._eval_int(0, params.get('max_count', min_count), card, min_count) if params else self.MIN_COUNT_DEFAULT_MUST_PICK
        if min_count <= 0 and isinstance(ids, list):
            return True
        if min_count <= 1 and max_count <= 1 and choice.get('target_instance_id') is not None:
            return True
        return False
    if choice_type == 'choose_cards_from_discard':
        raw_ids = choice.get('target_instance_ids')
        if not isinstance(raw_ids, list):
            return False
        ids = []
        for raw_id in raw_ids:
            try:
                ids.append(int(raw_id))
            except Exception:
                return False
        min_count = max(0, self._eval_int(
            0, params.get('min_count', self.MIN_COUNT_DEFAULT_OPTIONAL), card,
            self.MIN_COUNT_DEFAULT_OPTIONAL,
        ))
        max_count = max(min_count, self._eval_int(0, params.get('max_count', len(ids)), card, len(ids)))
        if not (min_count <= len(ids) <= max_count) or len(ids) != len(set(ids)):
            return False
        owner_id, _, _ = self._find_card_location(card)
        if owner_id is None:
            owner_id = int(getattr(self, 'current_player', -1) or 0)
        if not (0 <= owner_id < len(self.players)):
            return False
        remaining = set(ids)
        if not remaining:
            return True
        for candidate in self.players[owner_id].discard:
            instance_id = getattr(candidate, 'instance_id', None)
            if instance_id in remaining and self._card_selectable_by_action(candidate):
                remaining.remove(instance_id)
                if not remaining:
                    return True
        return False
    if choice_type == 'choose_ocean_sapphire':
        owner_id, _, _ = self._find_card_location(card)
        if owner_id is None:
            try:
                selected_iid = int(choice.get('target_instance_id'))
            except (TypeError, ValueError):
                return False
            selected_card = self._find_card_by_instance_id(selected_iid)
            owner_id, zone_name, _ = self._find_card_location(selected_card)
            if owner_id is None or zone_name != 'hand':
                return False
        if not self._valid_player_id(owner_id):
            return False
        return self._ocean_sapphire_choice_is_valid(owner_id, card, choice)
    if choice_type == 'choose_arctic_ruby':
        owner_id, zone_name, _ = self._find_card_location(card)
        if owner_id is None or zone_name != 'hand':
            try:
                selected_iid = int(choice.get('target_instance_id'))
            except (TypeError, ValueError):
                return False
            selected_card = self._find_card_by_instance_id(selected_iid)
            owner_id, zone_name, _ = self._find_card_location(selected_card)
            if owner_id is None or zone_name != 'hand':
                return False
        return self._arctic_ruby_choice_is_valid(owner_id, card, choice)
    if choice_type in ('choose_card_from_discard',):
        return choice.get('target_def_id') is not None or choice.get('target_instance_id') is not None
    if choice_type in (
        'choose_attack_from_hand', 'choose_card_from_hand', 'choose_card_to_discard',
        'choose_from_deck', 'choose_from_discard', 'choose_from_exile',
        'choose_equipment', 'choose_enemy_equipment', 'choose_from_enemy_hand',
    ):
        return choice.get('target_instance_id') is not None or choice.get('target_def_id') is not None
    return bool(choice)


def choice_is_cancelled(choice: object) -> bool:
    return choice is None or (
        isinstance(choice, dict) and (bool(choice.get('cancelled')) or bool(choice.get('cancel')))
    )


def request_deck_reorder(
    engine: GameEngine, player_id: int, card: CardInstance | None, params: dict, log: str | None,
) -> None:
    """Queue the choice opened by an effect that reveals a deck for reordering."""
    target_id = engine._resolve_target(player_id, params.get('target', 'enemy'))
    deck_cards = [c.to_dict() for c in engine.players[target_id].deck]
    if not deck_cards:
        return
    engine._fire_window_open_hook(
        'on_choice_window', player_id, player_id, card,
        window='choice', choice_type='reorder_deck',
        def_id=getattr(card, 'def_id', ''),
    )
    engine.pending_choice = {
        'player_id': player_id,
        'choice_type': 'reorder_deck',
        'choice_params': {'cancellable': False},
        'card': card.to_dict() if card else {},
        'target_player_id': target_id,
        'deck_cards': deck_cards,
        'message': params.get('message', '调整对手牌堆顺序'),
    }
    engine.log_msg(log or f"{engine.pn(player_id)}查看并重排{engine.pn(target_id)}的牌堆")


def resolve_deck_reorder(engine: GameEngine, player_id: int, pending: dict, choice: dict | None) -> dict:
    """Apply the submitted order and finish the interrupted card play."""
    engine.pending_choice = None
    if choice_is_cancelled(choice):
        if (pending.get('choice_params') or {}).get('cancellable') is False:
            engine.pending_choice = pending
            return {'success': False, 'error': '此选择不能取消'}
        card_data = pending.get('card')
        card = CardInstance.from_dict(card_data) if isinstance(card_data, dict) else None
        if card:
            ps = engine.players[player_id]
            if ps.find_hand_card(card.instance_id) is None:
                ps.hand.insert(0, card)
        return {'success': False, 'cancelled': True, 'error': '选择已取消'}
    target_id = pending.get('target_player_id', 1 - player_id)
    target_ps = engine.players[target_id]
    new_order = (choice or {}).get('new_order', [])
    if new_order:
        target_ps.deck = reorder_deck(target_ps.deck, new_order)
        engine.log_msg(f"{engine.pn(player_id)}重排了对手的牌堆")
    # Settle the fees refunded when the choice opened.
    card_data = pending.get('card')
    card = CardInstance.from_dict(card_data) if card_data and isinstance(card_data, dict) else None
    if card:
        player = engine.players[player_id]
        dup_count = player.cards_played_this_turn.get(card.def_id, 0)
        extra_e = engine._get_extra_e_for_card(player_id, card)
        total_e = max(0, card.cost_e + extra_e)
        engine._spend_resource(player_id, 'elixir', total_e, card)
        engine._spend_resource(player_id, 'magic', card.cost_m, card)
        player.cards_played_this_turn[card.def_id] = dup_count + 1
        if getattr(card, 'card_type', '') == 'thorn':
            player.achievement_played_thorn = True
        if player.find_hand_card(card.instance_id):
            player.remove_hand_card(card.instance_id)
        if 'exile' in card.flags:
            engine._put_card_in_exile(player.player_id, card)
        else:
            engine._discard_card(player, card)
        engine._garden_return_first_played_card(player_id, card)
        engine._log_card_play(player_id, card)
        engine._dispatch_card_event('card_used', player_id, card, target_id=player_id, choice=choice)
        engine._run_v2_play_hook('after_play_card', player_id, card, choice)
    engine._enforce_unique_cards_for_all()
    return {'success': True, 'reordered': True}


def _run_card_payment_hooks(
    engine: GameEngine, player_id: int, card: CardInstance, choice: dict | None,
) -> None:
    card._bio_pre_play_snapshot = card.to_dict()
    engine._bio_after_card_payment(player_id, card)
    engine._apply_magic_acceleration_after_play(player_id, card)
    engine._prepare_ocean_charge_for_play(card)
    engine._atomic_charge_self_damage(player_id, card, {}, '', choice, {'target_id': player_id})
    engine._trigger_card_target_reactions(player_id, card, choice)


def commit_unpaid_choice_play(
    engine: GameEngine, player: PlayerState, player_id: int, card: CardInstance, choice: dict | None,
) -> None:
    """Pay for a hand play once its last outstanding choice is filled."""
    dup_count = player.cards_played_this_turn.get(card.def_id, 0)
    extra_e = engine._get_extra_e_for_card(player_id, card)
    total_e = max(0, card.cost_e + extra_e)
    card._paid_e_this_play = int(total_e)
    card._paid_m_this_play = int(card.cost_m)
    engine._spend_resource(player_id, 'elixir', total_e, card)
    engine._spend_resource(player_id, 'magic', card.cost_m, card)
    player.cards_played_this_turn[card.def_id] = dup_count + 1
    if getattr(card, 'card_type', '') == 'thorn':
        player.achievement_played_thorn = True
    hand_card = player.find_hand_card(card.instance_id)
    if hand_card:
        player.remove_hand_card(card.instance_id)
    player.cards_played_this_turn_instance_ids.append(int(getattr(card, 'instance_id', 0) or 0))
    _run_card_payment_hooks(engine, player_id, card, choice)


def commit_card_play(
    engine: GameEngine, player_id: int, card: CardInstance, choice: dict | None, *, no_cost: bool,
) -> tuple[bool, dict | None]:
    """Pay and record the accepted play before its response or effect stage."""
    player = engine.players[player_id]
    engine._prepare_ocean_spikeball_for_play(player_id, card)
    choice = engine._prepare_desert_play_state(player_id, card, choice)

    # The next paid card consumes the stacked temporary heavy effect.
    if isinstance(player.custom_vars, dict) and not no_cost:
        pending_heavy = max(0, int(player.custom_vars.get('pending_temp_heavy_next_play', 0) or 0))
        if pending_heavy > 0:
            card.temp_heavy_value = max(0, int(getattr(card, 'temp_heavy_value', 0) or 0)) + pending_heavy
            card.instance_flags.add('temp_heavy')
            player.custom_vars['pending_temp_heavy_next_play'] = 0
            engine.log_msg(f"{engine.pn(player_id)}的下一张牌获得{pending_heavy}层暂时沉重")

    extra_elixir = engine._get_extra_e_for_card(player_id, card)
    elixir = 0 if no_cost else max(0, card.cost_e + extra_elixir)
    magic = 0 if no_cost else int(card.cost_m)
    card._paid_e_this_play = int(elixir)
    card._paid_m_this_play = int(magic)
    player.custom_vars['previous_played_card_id'] = player.custom_vars.get('last_played_card_id', '')
    engine._spend_resource(player_id, 'elixir', elixir, card)
    engine._spend_resource(player_id, 'magic', magic, card)

    player.cards_played_this_turn[card.def_id] = player.cards_played_this_turn.get(card.def_id, 0) + 1
    if getattr(card, 'card_type', '') == 'thorn':
        player.achievement_played_thorn = True
    engine._note_achievement_play(player_id, card)
    if player.remove_hand_card(card.instance_id) is None:
        return False, choice

    player.cards_played_this_turn_instance_ids.append(int(card.instance_id))
    _run_card_payment_hooks(engine, player_id, card, choice)
    card._play_was_countered_this_play = False
    return True, choice


def remember_played_card(player: PlayerState, card: CardInstance) -> None:
    player.custom_vars['last_played_card_id'] = card_resource_id(card)
    player.custom_vars.pop('previous_played_card_id', None)


def _prepare_duel_target(
    self: GameEngine, player_id: int, card: CardInstance, choice: dict | None, forced_target_id: int | None,
) -> tuple[dict | None, str | None]:
    card_flags = self._effective_card_flags(card)
    if self._ocean_spikeball_should_boost(player_id, card):
        card_flags.update({'precision', 'wide_strike'})
    if card.card_type == 'thorn' and 'wide_strike' not in card_flags:
        target_id = self._choice_target_from_choice(choice, 1 - player_id)
        if not self._target_can_be_selected(
            player_id,
            target_id,
            allow_self=(
                self.reality_cancel_target_restrictions()
                or 'self_target' in card_flags
                or forced_target_id == target_id
            ),
        ):
            return choice, '没有可选中的玩家'
        # Reality event 20 redirects a repeated target to another selectable seat.
        if (
            self.reality_forces_distinct_target()
            and isinstance(choice, dict)
            and self._choice_target_from_choice(choice, -1) >= 0
        ):
            last_target = self.reality_last_target(player_id)
            if last_target is not None and int(last_target) == int(target_id):
                alternatives = [
                    index for index in range(len(self.players))
                    if index != target_id
                    and self._target_can_be_selected(player_id, index, allow_self=True)
                ]
                if alternatives:
                    target_id = alternatives[0]
                    self.log_msg(f'{self.pn(player_id)}的操纵现实：目标强制改为{self.pn(target_id)}')
            self.reality_record_last_target(player_id, target_id)
        # A later zone picker can have its own target_player_id.
        choice = dict(choice or {})
        choice['target_player'] = target_id
        choice['target_player_id'] = target_id
        choice['target_id'] = target_id
    elif 'wide_strike' not in card_flags and (self._v2_play_requires_choice_target(card) or self._root_play_requires_owner_target(card)):
        target_id = self._choice_target_from_choice(choice, -1)
        allow_dead_target = self._play_allows_dead_target(card)
        if target_id >= 0 and not self._target_can_be_selected(
            player_id,
            target_id,
            allow_self=True,
            alive_required=not allow_dead_target,
        ):
            return choice, '没有可选中的玩家'
    return choice, None


def _prepare_team_target(
    self: GameEngine, player_id: int, card: CardInstance, choice: dict | None,
    target_player_id: int, forced_target_id: int | None,
) -> tuple[dict | None, int, str | None]:
    validation_target_id = target_player_id
    if validation_target_id < 0 and self._card_has_flag(card, 'combined_choice_target'):
        validation_target_id = self._choice_target_from_choice(choice)
    requires_target = (
        self._card_requires_target(card, target_supplied=validation_target_id >= 0)
        and not self._ocean_spikeball_should_boost(player_id, card)
    )
    if ('self_only' in card.flags and card.card_type != 'thorn') or card.card_type == 'guard':
        target_player_id = player_id
    elif requires_target:
        allow_self = True
        alive_required = True
        if card.card_type == 'thorn':
            allow_self = (
                forced_target_id == validation_target_id
                or 'self_target' in self._effective_card_flags(card)
            )
            if validation_target_id == player_id and not allow_self:
                return choice, target_player_id, '攻击牌不能选择自己作为目标'
        else:
            alive_required = not self._play_allows_dead_target(card)
        # A new play checks current eligibility even during a nested card resolution.
        if not self._target_can_be_selected(
            player_id, validation_target_id, allow_self=allow_self, alive_required=alive_required,
        ):
            return choice, target_player_id, '没有可选中的玩家'
    if target_player_id >= 0:
        if choice is None:
            choice = {}
        choice['target_player'] = target_player_id
        choice['target_player_id'] = target_player_id
        choice['target_id'] = target_player_id
    if self.game_over:
        return choice, target_player_id, '娓告垙宸茬粡缁撴潫'
    if self.current_player != player_id and getattr(self, '_allow_out_of_turn_auto_play_for', None) != player_id:
        return choice, target_player_id, '涓嶆槸浣犵殑鍥炲悎'
    return choice, target_player_id, None


def play_from_hand(
    self: GameEngine, player_id: int, card_instance_id: int, choice: dict | None,
    *, target_player_id: int | None = None,
) -> dict:
    """Prepare, pay for, and resolve the hand play in the caller's mode."""
    team_mode = target_player_id is not None
    player = self.players[player_id] if not team_mode or self._is_valid_player_id(player_id) else None
    if team_mode:
        if player is None:
            return {'success': False, 'error': '无效玩家'}
        if player.health <= 0:
            return {'success': False, 'error': '阵亡玩家无法行动'}
    card = player.find_hand_card(card_instance_id) if not team_mode or player else None
    if card is None:
        return {'success': False, 'error': '手牌中没有这张牌' if team_mode else '卡牌不在手中'}
    result = check_hand_play_start(self, player, player_id, card, card_instance_id)
    if result is not None:
        return result
    choice, forced_target_id = self._apply_forced_target_choice(player_id, card, choice)
    if team_mode and forced_target_id is not None:
        target_player_id = forced_target_id
    no_cost = getattr(self, '_auto_play_no_cost_for', None) == player_id
    generated, rejected = generate_automatic_play_choice(
        self, player_id, card, choice, target_player_id=target_player_id if team_mode else -1,
    )
    if rejected is not None:
        return rejected
    if generated is not None:
        choice = {**(choice or {}), **generated}
        if team_mode and (target := self._choice_target_from_choice(generated, target_player_id)) >= 0:
            target_player_id = target
    if team_mode:
        choice, target_player_id, error = _prepare_team_target(
            self, player_id, card, choice, target_player_id, forced_target_id,
        )
    else:
        choice, error = _prepare_duel_target(self, player_id, card, choice, forced_target_id)
    if error is not None:
        return {'success': False, 'error': error}
    denied = check_hand_play_permission(self, player_id, card, no_cost=no_cost)
    if denied is not None:
        return denied
    if (
        team_mode and target_player_id != player_id and self.is_ally(player_id, target_player_id)
        and self.players[target_player_id].health > 0 and not (choice and choice.get('_ally_approved'))
    ):
        self.pending_ally_request = {
            'player_id': player_id, 'target_player_id': target_player_id,
            'card_instance_id': card_instance_id, 'card': card.to_dict(), 'choice': dict(choice or {}),
        }
        return {'success': True, 'needs_ally_consent': True, 'card': card.to_dict(), 'target_player_id': target_player_id}
    result = request_card_play_input(self, player_id, card, choice)
    if result is not None:
        return result
    committed, choice = commit_card_play(self, player_id, card, choice, no_cost=no_cost)
    if not committed:
        return {'success': False, 'error': '移出手牌失败'}
    if team_mode:
        self._active_choice = choice if isinstance(choice, dict) else {}
    try:
        if not (team_mode and self._card_needs_choice(card) and not self._choice_satisfies_request(card, choice)):
            response = self._check_card_response_after_choice(player_id, card, choice)
            if response:
                return response
        result = self._execute_card_effect(player_id, card, choice)
        if not team_mode:
            remember_played_card(player, card)
        self._enforce_unique_cards_for_all()
        return result
    finally:
        if team_mode:
            self._active_choice = None


def finish_negated_card_play(
    engine: GameEngine, player: PlayerState, player_id: int, card: CardInstance, choice: dict | None,
) -> None:
    """Finish an accepted play whose effect was negated."""
    engine._log_card_play(player_id, card)
    discard_or_exile_after_play(engine, player, player.player_id, card)
    engine._garden_return_first_played_card(player_id, card)
    engine._dispatch_card_event('card_used', player_id, card, target_id=player_id, choice=choice)
    engine._run_v2_play_hook('after_play_card', player_id, card, choice)


def settle_played_card_destination(
    engine: GameEngine, player_id: int, card: CardInstance, choice: dict | None,
) -> None:
    from gtn.rules.formal_logic_runtime import formal_proxy_suppresses_effect

    player = engine.players[player_id]
    placed_as_equipment = bool(getattr(card, '_placed_as_equipment', False))
    script_controls_play = engine._card_has_script(card.card_def) or formal_proxy_suppresses_effect(card)
    equip_owner_id = int(getattr(card, '_placed_as_equipment_owner', player_id))
    if not 0 <= equip_owner_id < len(engine.players):
        equip_owner_id = player_id
    blood_knife_return = bool((getattr(card, 'custom_vars', {}) or {}).pop('bio_blood_knife_return', False))
    reset_card_after_play(card)
    force_exile_after_auto_play = 'ocean_no_auto' in getattr(card, 'instance_flags', set()) and 'exile' in card.flags
    # A piece destroyed by its own play effects cannot equip itself again.
    destroyed_equipment = card.__dict__.pop('_equipment_destroyed_this_play', False)
    if (placed_as_equipment or (card.card_type == 'root' and not script_controls_play)) and not destroyed_equipment:
        equip_played_card(engine, equip_owner_id, card, choice)
        card.__dict__.pop('_placed_as_equipment', None)
        card.__dict__.pop('_placed_as_equipment_owner', None)
    elif force_exile_after_auto_play or 'exile' in card.flags or getattr(engine, '_ordered_all_exile', False):
        if force_exile_after_auto_play:
            card.instance_flags.discard('return_to_hand')
        owner_id, zone_name, _ = engine._find_card_location(card)
        if owner_id is None or zone_name is None:
            engine._put_card_in_exile(player.player_id, card)
    elif blood_knife_return:
        player.add_to_hand(card)
        engine.log_msg(f"{engine.pn(player_id)}的{card.name_cn}因实际回复能量回到手中")
    elif 'return_to_hand' in card.instance_flags:
        card.instance_flags.discard('return_to_hand')
        player.add_to_hand(card)
        custom = getattr(card, 'custom_vars', None)
        template = custom.pop('return_to_hand_log', None) if isinstance(custom, dict) else None
        if isinstance(template, str) and template:
            name = engine.pn(player_id)
            engine.log_msg(engine._format_step_log(
                template, player=name, card=card.name_cn, name=card.name_cn, target=name, source=name, amount=0,
            ))
        else:
            engine.log_msg(f"{engine.pn(player_id)}的{card.name_cn}立即回到手中")
    elif 'rebound' in card.flags:
        player.add_to_hand(card)
        engine.log_msg(f"{engine.pn(player_id)}的{card.name_cn}因回转回到手中")
    elif 'floating' in card.flags:
        owner_id, zone_name, _ = engine._find_card_location(card)
        if owner_id is None or zone_name is None:
            insert_at = random.randint(0, len(player.deck)) if player.deck else 0
            player.deck.insert(insert_at, card)
            engine.log_msg(f"{engine.pn(player_id)}的{card.name_cn}因漂浮洗入抽牌堆")
    else:
        owner_id, zone_name, _ = engine._find_card_location(card)
        if owner_id is None or zone_name is None:
            engine._discard_card(player, card)


@dataclass(frozen=True, slots=True)
class _LegacyAttack:
    name: str
    damage: int
    hits: int | None = None
    precision: bool = False
    log_after_damage: bool = False


@dataclass(frozen=True, slots=True)
class _LegacyStatus:
    status: str
    amount: int
    action: str
    status_name: str


_LEGACY_FANG = _LegacyAttack('尖牙', 8, log_after_damage=True)
_LEGACY_TRIANGLE = _LegacyAttack('三角形', 6)
_LEGACY_CANCER = _LegacyStatus('toxic', 1, '装备了癌细胞', '淬毒')
_LEGACY_PLAY_RULES = {
    'basic': _LegacyAttack('基本攻击', 6),
    'bone': _LegacyAttack('骨头', 12),
    'stinger': _LegacyAttack('刺', 20, precision=True),
    'sand': _LegacyAttack('沙子', 3, hits=4),
    'wing': _LegacyAttack('翅膀', 8, hits=2),
    'light': _LegacyAttack('轻', 2, hits=2),
    'fang': _LEGACY_FANG,
    'triangle': _LEGACY_TRIANGLE,
    'magicbone': _LegacyAttack('魔法骨头', 15, log_after_damage=True),
    'magicstinger': _LegacyAttack('魔法刺', 30, precision=True, log_after_damage=True),
    'iris': _LegacyStatus('poison', 10, '使用鸢尾', '中毒'),
    'fire': _LegacyStatus('fire', 2, '使用火', '灼烧'),
    'cancer': _LEGACY_CANCER,
}


def legacy_play_rule(effect_id: str) -> _LegacyAttack | _LegacyStatus | None:
    """Look up the pre-spec fallback for a card without a declared play effect."""
    return _LEGACY_PLAY_RULES.get(effect_id)


def _log_legacy_attack(
    engine: GameEngine, player_id: int, target_id: int, show_target: bool,
    rule: _LegacyAttack, damage: int, hits: int,
) -> None:
    actor = engine.pn(player_id)
    target = f'对{engine.pn(target_id)}' if show_target else ''
    amount = f'{damage}x{hits}' if rule.hits is not None else str(damage)
    engine.log_msg(f'{actor}使用{rule.name}！{target}造成{amount}伤害')


def _play_legacy_status(
    engine: GameEngine, player_id: int, target_id: int, show_target: bool, rule: _LegacyStatus,
) -> None:
    # The duel Cancer fallback resolves its player object before the status guard.
    read_target_first = rule is _LEGACY_CANCER and not show_target
    player = engine.players[target_id] if read_target_first else None
    if engine._status_application_blocked(target_id, rule.status):
        return
    if not read_target_first:
        player = engine.players[target_id]
    amount = getattr(player, rule.status)
    amount += rule.amount
    setattr(player, rule.status, amount)
    actor = engine.pn(player_id)
    target = engine.pn(target_id) if show_target else '敌方'
    engine.log_msg(f'{actor}{rule.action}！{target}+{rule.amount}{rule.status_name}')


def _settle_legacy_fang_lifesteal(engine: GameEngine, player_id: int, dealt: int) -> None:
    """Resolve the legacy Fang heal from actual damage in either match mode."""
    if dealt > 0:
        # 反馈 #389：按实际伤害的一半治疗，与官方模组的步骤一致。
        heal = max(0, int(math.floor(int(dealt or 0) * 0.5)))
        if heal > 0:
            engine.players[player_id].heal(heal)
        engine.log_msg(f"{engine.pn(player_id)}使用尖牙！造成{dealt}伤害，回复{heal}H")
    else:
        engine.log_msg(f"{engine.pn(player_id)}使用尖牙！未造成伤害")


def play_legacy_card_effect(
    engine: GameEngine, player_id: int, card: CardInstance, choice: dict | None,
    rule: _LegacyAttack | _LegacyStatus,
) -> None:
    select_target = getattr(engine, '_attack_target', None)
    show_target = select_target is not None
    target_id = select_target(player_id, choice) if show_target else 1 - player_id
    if isinstance(rule, _LegacyStatus):
        _play_legacy_status(engine, player_id, target_id, show_target, rule)
        return
    if rule is _LEGACY_TRIANGLE:
        player = engine.players[player_id]
        immune = engine._is_status_immune(player_id)
        damage = engine._modified_attack_damage(rule.damage + (0 if immune else 3 * player.triangle_stacks), card)
        if int(getattr(card, 'fission_hit', 0) or 0) == 0:
            engine._log_card_play(player_id, card)
        dealt = engine.deal_attack_damage(target_id, damage, attacker_id=player_id, source_card=card)
        if dealt > 0 and not immune and player.triangle_stacks < 4:
            player.triangle_stacks += 1
        return

    damage = engine._modified_attack_damage(rule.damage, card)
    hits = engine._card_total_hits(card, rule.hits) if rule.hits is not None else 1
    if not rule.log_after_damage:
        _log_legacy_attack(engine, player_id, target_id, show_target, rule, damage, hits)
    dealt = engine.deal_attack_damage(
        target_id, damage, hits, is_precision=rule.precision, attacker_id=player_id, source_card=card,
    )
    if rule is _LEGACY_FANG:
        _settle_legacy_fang_lifesteal(engine, player_id, dealt)
    elif rule.log_after_damage:
        _log_legacy_attack(engine, player_id, target_id, show_target, rule, damage, hits)
