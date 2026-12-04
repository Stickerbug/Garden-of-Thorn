"""Resolve card selections and move cards between their live zones."""

from __future__ import annotations

import random
from typing import Any, TYPE_CHECKING

from cards import CARD_DEFS, ERROR_CARD_ID, CardInstance, clamp_card_extra_hits, clamp_card_layer, clamp_card_power
from gtn.rules.card_declarations import registered_card_record_id
from gtn.rules.card_events import dispatch_zone_entry_hook
from gtn.rules.card_flags import normalize_card_flag, normalize_card_flags
from gtn.rules.equipment_placement import initialize_equipment_durability, register_equipment
from gtn.rules.game_engine_state import (
    EquipmentInstance, fresh_card_copy_from_dict, reset_card_after_play, reset_card_for_discard,
)
from gtn.rules.pile_placement import place_card_in_pile, place_cards_in_pile
from gtn.rules.runtime_inputs import choice_card_instance_ids, iter_live_cards_by_instance_id
from mod_runtime_v2 import STEP_BUDGET, V2ZoneError, normalize_zone_name
from mod_spec_v2 import (
    CARD_ZONES, COPY_CARD_BASES, COPY_SCALE_PROPERTIES, CREATE_CARD_DUPLICATE_POLICIES, CREATE_CARD_OVERFLOW,
    CREATE_CARD_PROPERTIES, PILE_POSITIONS, is_namespaced_id,
)

if TYPE_CHECKING:
    from game_engine import GameEngine
    from gtn.rules.game_engine_state import PlayerState


_ACTIVE_DISCARD_OVERRIDES = {
    'false': False, 'never': False, 'no': False, 'off': False,
    'true': True, 'always': True, 'force': True, 'yes': True, 'on': True,
}


def _position(
    engine: GameEngine, player_id: int, source: CardInstance | None,
    pile: list[CardInstance], requested: object, moving: CardInstance | None = None,
) -> str | int:
    if isinstance(requested, str) and requested in PILE_POSITIONS:
        return requested
    if type(requested) is int:
        last_slot = len(pile) + 1 - (moving is not None and moving in pile)
        if 1 <= requested <= last_slot:
            return requested
    if isinstance(requested, dict) and len(requested) == 1:
        side, ref = next(iter(requested.items()))
        if side in ('before', 'after'):
            anchor = engine._resolve_card_ref(player_id, ref, source)
            cards = (card for card in pile if card is not moving)
            for index, card in enumerate(cards, 1):
                if card is anchor:
                    return index + (side == 'after')
    raise V2ZoneError(f'位置 {requested!r} 不在目标牌区')


def _card_destination(params: dict, *, default_zone: str, default_duplicate: str) -> tuple[str, str, str]:
    zone = params.get('zone', default_zone)
    overflow = params.get('overflow', 'skip')
    duplicate = params.get('on_duplicate', default_duplicate)
    if zone not in CARD_ZONES or overflow not in CREATE_CARD_OVERFLOW:
        raise V2ZoneError(f'牌区或满手策略无效: {zone!r}, {overflow!r}')
    if 'effect_target' in params and zone != 'equipment':
        raise V2ZoneError('effect_target 只适用于装备栏')
    if duplicate not in CREATE_CARD_DUPLICATE_POLICIES:
        raise ValueError(f'唯一牌重复处理无效: {duplicate!r}')
    return zone, overflow, duplicate


def _new_card_positions(self: GameEngine, player_id: int, card: CardInstance | None,
                        params: dict, context: dict | None, *, op: str, zone: str) -> list[tuple[int, str | int]]:
    requested = params.get('position', 'top' if zone == 'deck' else 'bottom')
    destinations = []
    for target in self._step_target_ids(player_id, card, {'target': params.get('target')}, context, op=op):
        pile = self._card_zone_cards(target, zone) if zone == 'equipment' else getattr(self.players[target], zone)
        destinations.append((target, _position(self, player_id, card, pile, requested)))
    return destinations


def _new_card_effect_target(self: GameEngine, player_id: int, card: CardInstance | None,
                            params: dict, context: dict | None, *, op: str) -> int | None:
    if 'effect_target' not in params:
        return None
    targets = self._list_effect_targets(player_id, card, params['effect_target'], context)
    if len(targets) != 1:
        raise V2ZoneError(f'{op}.effect_target 必须指定一名玩家')
    return targets[0]


def _hand_index(hand: list[CardInstance], position: str | int) -> int | None:
    if isinstance(position, int):
        return position - 1
    if position == 'random':
        return random.randint(0, len(hand))
    return None if position == 'bottom' else 0


def _place_new_card(self: GameEngine, player: PlayerState, card: CardInstance, zone: str,
                    position: str | int, overflow: str, duplicate: str, *,
                    source_owned: bool, effect_target: int | None) -> bool:
    owner = player.player_id
    if duplicate == 'skip' and not self._can_normally_acquire_card(owner, card):
        self.log_msg(f"{self.pn(owner)}已拥有唯一牌{card.name_cn}，未获得额外实例")
        return False
    if duplicate == 'penalty' and self._apply_forced_unique_copy_penalty(owner, card, source_owned=source_owned):
        return True
    after_entry = duplicate == 'after_entry' and self._forced_unique_copy_needs_penalty(
        owner, card, source_owned=source_owned,
    )
    if zone == 'equipment':
        initialize_equipment_durability(card)
        equipment = EquipmentInstance(card, owner)
        if effect_target is not None:
            equipment.effect_target = effect_target
        register_equipment(self, owner, equipment, position=position)
    elif zone != 'hand':
        place_card_in_pile(getattr(player, zone), card, position, randint=random.randint)
    elif overflow == 'discard' and not player.can_add_to_hand():
        player.discard.append(card)
    else:
        player.add_to_hand(card, index=_hand_index(player.hand, position))
    if after_entry:
        self._apply_forced_unique_copy_penalty(owner, card, source_owned=True)
    return True


def card_initial_properties(engine: GameEngine, player_id: int, card: CardInstance | None, params: dict) -> dict[str, int]:
    properties = params.get('properties', {})
    invalid = properties.keys() - CREATE_CARD_PROPERTIES
    if invalid:
        raise ValueError(f'不能初始化的牌属性: {sorted(invalid)}')
    return {prop: engine._eval_int(player_id, value, card) for prop, value in properties.items()}


_COPY_PROPERTY_TAGS = {
    'charge_value': 'charge', 'power_value': 'power', 'swift_value': 'swift',
    'magic_swift_value': 'magic_swift', 'heavy_value': 'heavy',
    'temp_swift_value': 'temp_swift', 'temp_heavy_value': 'temp_heavy',
    'temp_magic_heavy_value': 'temp_magic_heavy',
}


def scale_copy_properties(copied: CardInstance, source: CardInstance, scale: dict) -> None:
    """Initialize selected copy properties with an upward-rounded ratio."""
    multiply, divide = scale.get('multiply', 1), scale.get('divide', 1)
    for prop in scale['properties']:
        if prop not in COPY_SCALE_PROPERTIES:
            raise ValueError(f'不能缩放的牌属性: {prop}')
        try:
            raw = int(getattr(source, prop, 0) or 0)
        except (TypeError, ValueError, OverflowError):
            raw = 0
        value = -(-raw * multiply // divide)
        if prop in ('fission_level', 'fusion_level'):
            value = clamp_card_layer(value)
            if scale.get('printed_layers'):
                setattr(copied, prop.replace('_level', '_base'), clamp_card_layer(getattr(copied.card_def, prop)))
        elif prop in ('power_base', 'power_value'):
            value = clamp_card_power(value)
        elif prop == 'extra_hits':
            value = clamp_card_extra_hits(value)
        else:
            value = max(0, value)
        setattr(copied, prop, value)
        flag = _COPY_PROPERTY_TAGS.get(prop)
        if flag and value:
            copied.instance_flags.add(flag)
    copied.fission_count = copied.fission_level - 1
    copied.fusion_multiplier = float(copied.fusion_level)


def _detach_for_destination(
    engine: GameEngine, card: CardInstance, forced_owner_ids: list[int], fallback_owner_id: int,
) -> int:
    owner_id, _ = engine._remove_card_from_current_zone(card)
    if forced_owner_ids:
        return forced_owner_ids[0]
    return fallback_owner_id if owner_id is None else owner_id


def _detach_for_pile_move(self: GameEngine, player_id: int, source: CardInstance | None,
                          card: CardInstance, zone: str, owners: list[int], fallback_owner: int,
                          requested: object) -> tuple[int, str | int, bool]:
    if requested is None:
        position = 'top' if zone == 'deck' else 'bottom'
        return _detach_for_destination(self, card, owners, fallback_owner), position, False
    prior_owner, prior_zone, _ = self._find_card_location(card)
    target = owners[0] if owners else prior_owner
    if target is None:
        target = fallback_owner
    pile = getattr(self.players[target], zone)
    position = _position(self, player_id, source, pile, requested, moving=card)
    owner = _detach_for_destination(self, card, owners, fallback_owner)
    return owner, position, owner == prior_owner and zone == prior_zone


def discard_card(self: GameEngine, ps: PlayerState, card: CardInstance, *, position: str | int = 'bottom') -> None:
    reset_card_for_discard(card)
    place_card_in_pile(ps.discard, card, position, randint=random.randint)
    dispatch_zone_entry_hook(self, 'on_card_discarded', ps.player_id, card)
    from gtn.rules.formal_logic_runtime import on_card_discarded as formal_logic_card_discarded
    formal_logic_card_discarded(
        self,
        ps.player_id,
        card,
        during_play=getattr(self, '_formal_logic_current_play_card', None) is card,
    )
    self._note_achievement_card_discarded(ps.player_id, card)
    try:
        self._note_achievement_enemy_card_total(ps.player_id)
    except Exception:
        pass


def discard_or_exile_after_play(
    engine: GameEngine, player: PlayerState, owner_id: int, card: CardInstance,
) -> None:
    reset_card_after_play(card)
    if 'exile' in card.flags:
        engine._put_card_in_exile(owner_id, card)
    else:
        engine._discard_card(player, card)


def put_card_in_exile(self: GameEngine, owner_id: int, card: CardInstance | None, trigger: bool = True,
                      *, position: str | int = 'bottom') -> None:
    if card is None or not self._valid_player_id(owner_id):
        return
    ps = self.players[owner_id]
    if card in ps.exile:
        return
    place_card_in_pile(ps.exile, card, position, randint=random.randint)
    if trigger:
        self._handle_card_exiled(owner_id, card)
    dispatch_zone_entry_hook(self, 'on_card_exiled', owner_id, card)


def handle_card_exiled(self: GameEngine, owner_id: int, card: CardInstance) -> None:
    if self._card_has_v2_event(card.card_def, 'on_exile'):
        self._run_card_event(owner_id, card, 'exile', None, {'source_id': owner_id, 'target_id': owner_id})


def record_ocean_active_discard(self: GameEngine, player_id: int, amount: int = 1) -> None:
    self._note_active_discard(player_id, amount)


def discard_card_and_note(
    self: GameEngine, owner_id: int, card: CardInstance, count_as_active_discard: bool = True,
    *, position: str | int = 'bottom',
) -> None:
    """Finish the discard and its hooks before recording the active discard."""
    if position == 'bottom':
        self._discard_card(self.players[owner_id], card)
    else:
        self._discard_card(self.players[owner_id], card, position=position)
    if count_as_active_discard:
        self._note_active_discard(owner_id, 1)


def note_active_discard(self: GameEngine, player_id: int, amount: int = 1, enabled: bool = True) -> None:
    """Record "this player actively discarded a hand card".

    Every generic discard step funnels through here (ocean payoffs read the
    ``ocean_active_discards`` custom var); data steps can opt out by passing
    ``count_as_active_discard: false``.
    """
    if not enabled or not self._valid_player_id(player_id):
        return
    try:
        current = self._read_active_discards(player_id)
        self.players[player_id].custom_vars['ocean_active_discards'] = max(0, current + int(amount))
    except Exception:
        pass


def read_active_discards(self: GameEngine, player_id: int) -> int:
    """Read side of :meth:`_note_active_discard` - the single accessor for the counter."""
    if not self._valid_player_id(player_id):
        return 0
    try:
        return max(0, int(self.players[player_id].custom_vars.get('ocean_active_discards', 0) or 0))
    except Exception:
        return 0


def _move_card_to_hand(
    self: GameEngine, player_id: int, card: CardInstance | None, params: dict,
    log: str | bool | None, choice: dict | None, context: dict | None,
) -> None:
    self._assert_step_zone(params, 'hand', op='move_card')
    target_card = self._resolve_card_ref(player_id, params.get('card', {'ref': 'selected_card'}), card)
    if target_card is None:
        return
    requested = params.get('position')
    target_id = -1
    reorder = False
    for candidate in self._step_target_ids(
        player_id, card, params, context, op='move_card', default='self',
    ):
        player = self.players[candidate]
        reorder = requested is not None and target_card in player.hand
        if reorder or player.can_add_to_hand():
            target_id = candidate
            break
    if target_id < 0:
        overflow = str(params.get('overflow') or '').strip().lower()
        if overflow == 'discard':
            self._move_card_to_discard(
                player_id, card,
                {'card': target_card, 'count_as_active_discard': False, 'silent': True},
                False, choice, context,
            )
        return
    player = self.players[target_id]
    position = 'bottom' if requested is None else _position(
        self, player_id, card, player.hand, requested, moving=target_card,
    )
    owner_id, _ = self._remove_card_from_current_zone(target_card)
    unique_penalty = (
        owner_id is not None
        and owner_id != target_id
        and self._forced_unique_copy_needs_penalty(target_id, target_card)
    )
    if reorder:
        place_card_in_pile(player.hand, target_card, position, randint=random.randint)
    else:
        player.add_to_hand(target_card, index=_hand_index(player.hand, position))
    if log is None and owner_id is not None and owner_id != target_id:
        log = params.get('log_transfer')
    if isinstance(log, str) and log:
        self.log_msg(self._format_step_log(
            log, target=self.pn(target_id), source=self.pn(player_id), card=target_card.name_cn,
            from_owner=self.pn(owner_id if owner_id is not None else player_id), amount=1, count=1,
        ))
    if unique_penalty:
        try:
            self._apply_forced_unique_copy_penalty(
                target_id,
                target_card,
                message=(
                    f"{self.pn(target_id)}已拥有唯一牌{target_card.name_cn}，"
                    "新获得的副本被放逐，将1张虚空加入手中"
                ),
            )
        except Exception:
            pass


def _move_card_to_deck(
    self: GameEngine, player_id: int, card: CardInstance | None, params: dict,
    log: str | bool | None, choice: dict | None, context: dict | None,
) -> None:
    # Round 14 / batch 2: 目的区自洽 + 位置词表（top/bottom/random/random_top）+
    # 新增 ``owner``（目的玩家，缺省仍旧按牌的当前位置归堆）。
    self._assert_step_zone(params, 'deck', op='move_card')
    target_card = self._resolve_card_ref(player_id, params.get('card', {'ref': 'current_card'}), card)
    if not target_card:
        return
    forced_owner_ids = self._step_target_ids(
        player_id, card, params, context, op='move_card', keys=('owner',),
    ) if params.get('owner') is not None else []
    owner_id, position, _ = _detach_for_pile_move(
        self, player_id, card, target_card, 'deck', forced_owner_ids, player_id, params.get('position'),
    )
    place_card_in_pile(
        self.players[owner_id].deck, target_card, position, randint=random.randint,
    )
    if params.get('silent') or params.get('no_log'):
        return
    self.log_msg(log or f"{target_card.name_cn}移入牌堆{position}")


def _move_card_to_discard(
    self: GameEngine, player_id: int, card: CardInstance | None, params: dict,
    log: str | bool | None, choice: dict | None, context: dict | None,
) -> None:
    self._assert_step_zone(params, 'discard', op='move_card')
    target_card = self._resolve_card_ref(player_id, params.get('card', {'ref': 'current_card'}), card)
    if not target_card:
        return
    has_explicit_owner = params.get('owner') is not None
    # An explicit destination selector may move or remove the card. If the
    # card disappears during resolution, use the holder recorded beforehand.
    owner_before = self._find_card_location(target_card)[0] if has_explicit_owner else None
    count_param = params.get('count_as_active_discard')
    if isinstance(count_param, str):
        count_param = _ACTIVE_DISCARD_OVERRIDES.get(count_param.strip().lower())
    if count_param is None:
        chosen_cards = context.get('chosen_cards') if isinstance(context, dict) else None
        target_iid = getattr(target_card, 'instance_id', None)
        note_active_discard = (
            target_card is not card
            and target_iid != getattr(card, 'instance_id', None)
            and isinstance(chosen_cards, list)
            and any(getattr(chosen, 'instance_id', None) == target_iid for chosen in chosen_cards)
        )
    else:
        note_active_discard = bool(count_param)
    forced_owner_ids = self._step_target_ids(
        player_id, card, params, context, op='move_card', keys=('owner',),
    ) if has_explicit_owner else []
    fallback_owner_id = owner_before if owner_before is not None else player_id
    owner_id, position, reorder = _detach_for_pile_move(
        self, player_id, card, target_card, 'discard', forced_owner_ids, fallback_owner_id, params.get('position'),
    )
    if reorder:
        place_card_in_pile(self.players[owner_id].discard, target_card, position, randint=random.randint)
    else:
        self._discard_card_and_note(owner_id, target_card, note_active_discard, position=position)
    if params.get('silent') or params.get('hide_log') or (isinstance(context, dict) and context.get('suppress_detail_logs')):
        return
    self.log_msg(log or f"{target_card.name_cn}移入弃牌堆")


def _move_card_to_exile(
    self: GameEngine, player_id: int, card: CardInstance | None, params: dict,
    log: str | bool | None, choice: dict | None, context: dict | None,
) -> None:
    """Move a card reference into the exile zone (``move_card(zone:"exile")``)."""
    self._assert_step_zone(params, 'exile', op='move_card')
    target_card = self._resolve_card_ref(player_id, params.get('card', {'ref': 'current_card'}), card)
    if target_card is None:
        return
    forced_owner_ids = self._step_target_ids(
        player_id, card, params, context, op='move_card', keys=('owner',),
    ) if params.get('owner') is not None else []
    owner_id, position, reorder = _detach_for_pile_move(
        self, player_id, card, target_card, 'exile', forced_owner_ids, player_id, params.get('position'),
    )
    if reorder:
        place_card_in_pile(self.players[owner_id].exile, target_card, position, randint=random.randint)
    else:
        self._put_card_in_exile(owner_id, target_card, position=position)
    if params.get('silent') or params.get('hide_log') or log is False:
        return
    self.log_msg(log or f"{target_card.name_cn}被放逐")


def _move_card_swap_hands_payload(
    self: GameEngine, player_id: int, card: CardInstance | None, params: dict,
    log: str | bool | None, choice: dict | None, context: dict | None,
) -> None:
    # Round 33 / 批次 AB：``move_card(mode:"swap_hands")`` 的实现体（旧
    # ``swap_hands``：两名玩家的手牌互换，参数与战报不变）。
    t1 = self._resolve_target(player_id, params.get('target1', 'self'))
    t2 = self._resolve_target(player_id, params.get('target2', 'enemy'))
    self.players[t1].hand, self.players[t2].hand = self.players[t2].hand, self.players[t1].hand
    self.log_msg(log or f"{self.pn(t1)}与{self.pn(t2)}交换手牌")


def _remove_card_from_current_zone(self: GameEngine, target_card: CardInstance) -> tuple[int | None, str]:
    owner_id, zone_name, card_obj = self._find_card_location(target_card)
    if owner_id is None or card_obj is None:
        return None, ''
    ps = self.players[owner_id]
    if zone_name == 'equipment':
        for eq in list(ps.equipment):
            if eq.card_instance is card_obj or eq.card_instance.instance_id == card_obj.instance_id:
                self._cleanup_equipment_derived_effects(owner_id, eq, run_destroy_event=False)
                ps.equipment.remove(eq)
                self._refresh_equipment_derived_player_flags(owner_id)
                self._refresh_hand_limit_bonuses()
                return owner_id, zone_name
        return owner_id, zone_name
    zone = getattr(ps, zone_name, None)
    if isinstance(zone, list) and card_obj in zone:
        zone.remove(card_obj)
    return owner_id, zone_name


def resolve_step_card_batch(
    engine: GameEngine, player_id: int, card: CardInstance | None, selector: object,
    context: dict | None = None, choice: dict | None = None,
) -> list[CardInstance]:
    """Resolve a data-step card batch reference into card instances."""
    if selector is None:
        return []
    if isinstance(selector, (list, tuple, set)):
        batch = []
        for item in selector:
            for card_instance in engine._resolve_step_card_batch(player_id, card, item, context, choice):
                if card_instance not in batch:
                    batch.append(card_instance)
        return batch
    if isinstance(selector, CardInstance):
        return [selector]
    context = context if isinstance(context, dict) else (getattr(engine, '_active_effect_context', {}) or {})
    choice = choice if isinstance(choice, dict) else (getattr(engine, '_active_choice', None) or {})

    def _from_choice():
        cards = []
        for found in iter_live_cards_by_instance_id(engine, choice_card_instance_ids(choice)):
            if found is not None and engine._card_selectable_by_action(found) and found not in cards:
                cards.append(found)
        return cards

    def _named_cards(*keys):
        for key in keys:
            value = context.get(key) if isinstance(context, dict) else None
            if isinstance(value, list):
                cards = [item for item in value if isinstance(item, CardInstance)]
                if cards:
                    return cards
            elif isinstance(value, CardInstance):
                return [value]
        return []

    if isinstance(selector, dict):
        ref = str(selector.get('ref') or selector.get('op') or selector.get('type') or '').strip().lower()
        if engine._is_zone_card_pick_spec(selector):
            # Round 46 / batch AJ: ``move_card`` 的 ``cards`` 也认通用选牌
            # 选择器（``{"selector": "zone_card", …}``）。
            picked = engine._resolve_zone_card_selector(player_id, selector, card)
            return [picked] if isinstance(picked, CardInstance) else []
        if ref in ('selected_cards', 'chosen_cards', 'selected_card_list'):
            return _named_cards('chosen_cards', 'selected_cards') or _from_choice()
        if ref in ('selected_card', 'chosen_card', 'choice_card'):
            return _named_cards('chosen_card', 'selected_card') or _from_choice()[:1]
        if ref == 'current_card':
            return [card] if isinstance(card, CardInstance) else []
        if ref == 'card':
            found = engine._resolve_card_ref(player_id, selector.get('card'), card)
            return [found] if isinstance(found, CardInstance) else []
        context_vars = context.get('vars') if isinstance(context, dict) else None
        if ref and isinstance(context_vars, dict):
            # ``{"ref": "<name>"}``：复用 ``zone_card`` 早先绑好的那张牌。
            bound = context_vars.get(ref)
            if isinstance(bound, CardInstance):
                return [bound]
        return []
    text = str(selector).strip().lower()
    if text in ('selected_cards', 'chosen_cards', 'selected_card_list'):
        return _named_cards('chosen_cards', 'selected_cards') or _from_choice()
    if text in ('selected_card', 'chosen_card', 'choice_card'):
        return _named_cards('chosen_card', 'selected_card') or _from_choice()[:1]
    if text in ('current_card', 'this_card'):
        return [card] if isinstance(card, CardInstance) else []
    return []


def move_card_batch_payload(
    engine: GameEngine, player_id: int, card: CardInstance | None, params: dict,
    log: str | bool | None, choice: dict | None, context: dict | None,
) -> None:
    """Move a batch of cards into the owner's deck.

    Round 33 / 批次 AB：``move_card(mode:"batch")`` 的实现体（旧
    ``move_cards_to_deck``）——统一参数 ``cards``（一批牌，缺省
    ``selected_cards``）、``target_zone``（固定 ``deck``）、``owner``/``target``、
    ``position``、``silent``、``log``。

    ``position`` is ``top`` (default), ``bottom``, ``random`` (one random slot
    each) or ``random_top`` (shuffle the moved cards first, then put the whole
    block on top - the desert compass order).
    """
    # Round 14 / batch 2: 目的区（deck）+ 位置词表（含 random_top 及其历史别名
    # ``shuffled_top``）走统一校验；``owner``/``target`` 按选择器解析，一批牌
    # 只能进一个牌堆，所以取第一个有效目标。
    raw_zone = params.get('target_zone', params.get('zone', 'deck'))
    zone_name = normalize_zone_name(
        raw_zone, allow_equipment=False, op='move_card(mode:"batch")', param='target_zone',
    )
    if zone_name not in ('deck', 'discard', 'exile'):
        raise V2ZoneError(
            f'move_card(mode:"batch") 只能进 deck/discard/exile，收到 {raw_zone!r}'
        )
    engine._assert_step_zone(params, zone_name, op='move_card')
    if zone_name == 'deck':
        position = engine._step_zone_position(params, op='move_card')
    else:
        # 弃牌堆 / 放逐区没有位置概念；仍走词表校验（写了非法值会显式报错）。
        engine._step_zone_position_or_none(params, op='move_card')
        position = 'top'
    # Round 40 / 批次 AE-4：``source_zone`` 存在时改走"按 filter 批量搬区域牌"的
    # 形态（每人各搬自己的区域），``cards`` 选择器那条老路径逐字保持不变。
    source_zone = str(params.get('source_zone') or '').strip().lower()
    if source_zone:
        return engine._move_card_batch_zone_payload(
            player_id, card, params, log, choice, context,
            source_zone=normalize_zone_name(
                source_zone, allow_equipment=False,
                op='move_card(mode:"batch")', param='source_zone',
            ),
            target_zone=zone_name,
        )
    owner_ids = engine._step_target_ids(
        player_id, card, params, context, op='move_card',
        default='self', keys=('owner', 'target'),
    )
    owner_id = owner_ids[0] if owner_ids else player_id
    raw_ref = params.get('cards', 'selected_cards')
    batch = engine._resolve_step_card_batch(player_id, card, raw_ref, context, choice)
    if not batch and isinstance(raw_ref, str) and raw_ref.strip().lower() in ('hand', 'deck', 'discard', 'exile'):
        zone = getattr(engine.players[owner_id], raw_ref.strip().lower(), None)
        batch = list(zone) if isinstance(zone, list) else []
    ps = engine.players[owner_id]
    moved = []
    for card_instance in batch:
        if not isinstance(card_instance, CardInstance) or card_instance is card:
            continue
        holder_id, zone_name, _ = engine._find_card_location(card_instance)
        if holder_id is None or zone_name not in ('hand', 'deck', 'discard', 'exile'):
            continue
        holder = engine.players[holder_id] if engine._valid_player_id(holder_id) else None
        zone = getattr(holder, zone_name, None) if holder is not None else None
        if isinstance(zone, list) and card_instance in zone:
            zone.remove(card_instance)
        if card_instance not in moved:
            moved.append(card_instance)
    if not moved:
        if log and params.get('empty_log'):
            engine.log_msg(engine._format_step_log(
                params.get('empty_log'), target=engine.pn(owner_id), source=engine.pn(player_id),
                amount=0, count=0,
            ))
        return
    place_cards_in_pile(
        ps.deck, moved, position, randint=random.randint, shuffle=random.shuffle,
    )
    if params.get('silent') or log is False:
        return
    if log:
        engine.log_msg(engine._format_step_log(
            log, target=engine.pn(owner_id), source=engine.pn(player_id), amount=len(moved), count=len(moved),
        ))
        return
    if position == 'bottom':
        engine.log_msg(f"{engine.pn(owner_id)}将{len(moved)}张牌置于抽牌堆底")
    elif position == 'random_top':
        engine.log_msg(f"{engine.pn(owner_id)}将{len(moved)}张牌随机置于抽牌堆顶")
    elif position == 'random':
        engine.log_msg(f"{engine.pn(owner_id)}将{len(moved)}张牌随机放入抽牌堆")
    else:
        engine.log_msg(f"{engine.pn(owner_id)}将{len(moved)}张牌置于抽牌堆顶")


def move_card_batch_zone_payload(
    engine: GameEngine, player_id: int, card: CardInstance | None, params: dict,
    log: str | bool | None, choice: dict | None, context: dict | None, *,
    source_zone: str, target_zone: str,
) -> None:
    """``move_card(mode:"batch", source_zone:…)``：按 ``filter`` 批量搬区域里的牌。

    Round 40 / 批次 AE-4：通用能力先行 —— 旧 ``discard_hand_by_paid_e``
    （"风吹走全场 E 消耗不超过 X 的手牌"）需要的"按条件批量弃手牌"在这里
    下沉成数据：``owner``/``target`` 按**集合**语义解析（``all_players``
    这类选择器每人各搬一次），``source_zone`` 选来源区，``filter`` 复用
    选牌窗口那张规格表（``card_type``/``exclude_flags``/``max_cost_e``/
    ``exclude_error``…），``amount``/``count`` 限定每人最多搬几张（默认全部）。

    ``target_zone`` 只认 ``discard`` / ``exile``（进 ``hand``/``deck`` 的
    批量搬牌仍走 ``cards`` 选择器那条老路径，顺序语义更明确）。弃牌走
    :meth:`_discard_card_and_note`（``count_as_active_discard`` 默认 true，
    与旧原子一致），放逐走 :meth:`_put_card_in_exile`；战报只在真的搬走了
    牌时打印（``{source}``/``{target}``/``{count}``/``{amount}`` 由数据提供模板）。
    """

    if target_zone not in ('discard', 'exile'):
        raise V2ZoneError(
            f'move_card(mode:"batch") 的 source_zone 形态只支持 target_zone=discard/exile，'
            f'收到 {target_zone!r}；进 hand/deck 请改用 cards 选择器'
        )
    # ``filter`` 在这里是**卡牌**筛选规格（与取牌窗口同一张表）。玩家集合
    # 走 ``owner``/``target`` 选择器本身，不能交给 ``_step_target_ids``——
    # 那条路会把 ``filter`` 当成"筛选玩家"的条件用。
    owner_ids = engine._list_effect_targets(
        player_id, card, params.get('owner', params.get('target', 'self')), context,
    )
    exclude_ids = set()
    if params.get('exclude') is not None:
        for target_id in engine._list_effect_targets(player_id, card, params.get('exclude'), context):
            exclude_ids.add(target_id)
    if exclude_ids:
        owner_ids = [target_id for target_id in owner_ids if target_id not in exclude_ids]
    if not owner_ids:
        owner_ids = [player_id]
    spec = params.get('filter')
    spec = dict(spec) if isinstance(spec, dict) else {}
    spec['zone'] = source_zone
    limit_raw = params.get('amount', params.get('count'))
    if limit_raw in (None, '', 'all', '全部'):
        limit = None
    else:
        limit = max(0, engine._eval_int(player_id, limit_raw, card, 0))
    count_as_active_discard = params.get('count_as_active_discard', True) is not False
    moved = 0
    for owner_id in (owner_ids or [player_id]):
        if not engine._valid_player_id(owner_id):
            continue
        zone = getattr(engine.players[owner_id], source_zone, None)
        if not isinstance(zone, list) or not zone:
            continue
        candidates = engine._filter_candidates(
            {**spec, 'owner': owner_id}, player_id,
            source_card=card, default_owner_id=owner_id,
        )
        if limit is not None:
            candidates = candidates[:limit]
        for target_card in candidates:
            if target_card not in zone:
                continue
            zone.remove(target_card)
            if target_zone == 'discard':
                engine._discard_card_and_note(owner_id, target_card, count_as_active_discard)
            else:
                engine._put_card_in_exile(owner_id, target_card)
            moved += 1
    if moved <= 0:
        if log and params.get('empty_log'):
            engine.log_msg(engine._format_step_log(
                params.get('empty_log'), target=engine.pn(player_id), source=engine.pn(player_id),
                amount=0, count=0,
            ))
        return
    if engine._step_silent(params, log) or params.get('hide_log'):
        return
    if log:
        engine.log_msg(engine._format_step_log(
            log, target=engine.pn(player_id), source=engine.pn(player_id),
            amount=moved, count=moved,
        ))
        return
    label = '弃牌堆' if target_zone == 'discard' else '放逐区'
    engine.log_msg(f"{engine.pn(player_id)}将{moved}张牌移入{label}")


def _request_zone_payload(
    self: GameEngine, player_id: int, card: CardInstance | None, params: dict,
    log: str | bool | None, choice: dict | None, context: dict | None,
) -> None:
    """``request(type:"zone")`` 的实现体（旧 ``choose_from_zone``）。

    Round 29 / 批次 X：从牌堆 / 弃牌堆 / 放逐区"选一张进手牌"的三条原子合并成一条。
    Round 36 / 批次 AD-1：改名进请求伞的私有实现体，参数面与实现逐字未动。

    覆盖 ``choose_from_deck`` / ``choose_from_discard`` / ``choose_from_exile``：
    ``zone`` 选区域（默认 ``deck``）。三段实现逐条搬过来，区别原样保留：

    * 牌堆：``choice.target_instance_id`` 命中即取；没命中且写了 ``selector``
      时回落到选择器命中的第一张；``choice.target_def_id`` 走 ``by_id`` 选择器。
    * 弃牌堆：与牌堆同构，取到的牌额外打 ``symbiosis`` 标记（旧实现写死）；
      ``target_instance_id`` 失败时不回落选择器。
    * 放逐区：只认 ``choice.target_def_id``（旧实现如此）。

    取牌都要过 ``_card_selectable_by_action`` 与手牌上限（``can_add_to_hand``）。
    """
    zone = str(params.get('zone', params.get('from', 'deck')) or 'deck').strip().lower()
    zone = {'draw': 'deck', 'draw_pile': 'deck', 'discard_pile': 'discard',
            'exile_pile': 'exile', 'banished': 'exile'}.get(zone, zone)
    if zone not in ('deck', 'discard', 'exile'):
        return
    ps = self.players[player_id]
    pile = getattr(ps, zone)
    zone_label = {'deck': '牌堆', 'discard': '弃牌堆', 'exile': '放逐区'}[zone]
    add_symbiosis = zone == 'discard'
    selector = params.get('selector')
    if isinstance(selector, dict):
        matched = [c for c in self._match_card_selector(player_id, pile, selector, card) if self._card_selectable_by_action(c)]
        if self.debug_selector_log:
            self.log_msg(f"选择器命中({zone_label})：{len(matched)}")
    if choice and 'target_instance_id' in choice and zone != 'exile':
        target = next((c for c in pile if c.instance_id == choice['target_instance_id']), None)
        if target is None and isinstance(selector, dict) and zone == 'deck':
            matched = [c for c in self._match_card_selector(player_id, pile, selector, card) if self._card_selectable_by_action(c)]
            target = matched[0] if matched else None
    elif choice and 'target_def_id' in choice:
        sel = {'selector': 'by_id', 'id': choice['target_def_id']}
        matched = [c for c in self._match_card_selector(player_id, pile, sel, card) if self._card_selectable_by_action(c)]
        target = matched[0] if matched else None
        if target is None and isinstance(selector, dict) and zone == 'discard':
            matched2 = [c for c in self._match_card_selector(player_id, pile, selector, card) if self._card_selectable_by_action(c)]
            target = matched2[0] if matched2 else None
    else:
        self.log_msg(log or f"{self.pn(player_id)}未选择牌")
        return
    if target and self._card_selectable_by_action(target) and ps.can_add_to_hand():
        pile.remove(target)
        if add_symbiosis:
            target.instance_flags.add('symbiosis')
        ps.add_to_hand(target)
        if log:
            self.log_msg(log)
    else:
        self.log_msg(log or f"{self.pn(player_id)}从{zone_label}取牌失败")


def create_cards(
    self: GameEngine, player_id: int, card: CardInstance | None, params: dict,
    log: str | bool | None, choice: dict | None, context: dict | None,
) -> None:
    """Initialize new instances before placing them into a player's zone."""
    zone, overflow, duplicate = _card_destination(params, default_zone='', default_duplicate='skip')

    reference = self._step_text_value(player_id, card, params['card'])
    if not is_namespaced_id(reference):
        raise ValueError(f'造牌必须使用完整卡牌 ID: {reference!r}')
    def_id = registered_card_record_id(reference)
    if def_id is None or def_id == ERROR_CARD_ID:
        raise ValueError(f'找不到卡牌定义: {reference!r}')

    amount = self._eval_int(player_id, params.get('amount', 1), card) if self._card_allowed(def_id) else 0
    if not 0 <= amount <= STEP_BUDGET:
        raise ValueError(f'create_card 的数量必须在 0–{STEP_BUDGET} 之间')
    destinations = (
        _new_card_positions(self, player_id, card, params, context, op='create_card', zone=zone) if amount else []
    )
    if isinstance(context, dict):
        context.pop('last_created_card_instance_id', None)
    self._last_created_card_instance_id = None
    if not destinations:
        return
    effect_target = _new_card_effect_target(self, player_id, card, params, context, op='create_card')
    self._consume_action_work(amount * len(destinations))
    tags = normalize_card_flags(params.get('tags'))
    initial_values = card_initial_properties(self, player_id, card, params)
    for target, position in destinations:
        player = self.players[target]
        created = 0
        source_owned = target == player_id and getattr(card, 'def_id', None) == def_id
        for _ in range(amount):
            if zone == 'hand' and overflow == 'skip' and not player.can_add_to_hand():
                break
            new_card = CardInstance(def_id=def_id, instance_flags=tags.copy())
            for prop, value in initial_values.items():
                self._apply_card_property_value(new_card, prop, value)
            if not _place_new_card(self, player, new_card, zone, position, overflow, duplicate,
                                   source_owned=source_owned, effect_target=effect_target):
                break
            self._remember_created_card(new_card, context)
            created += 1
        if log and created:
            self.log_msg(self._format_step_log(
                log, target=self.pn(target), source=self.pn(player_id),
                name=CARD_DEFS[def_id].name_cn, amount=created, count=created,
            ))


def copy_cards(
    self: GameEngine, player_id: int, card: CardInstance | None, params: dict,
    log: str | bool | None, choice: dict | None, context: dict | None,
) -> bool:
    source = self._resolve_card_ref(player_id, params.get('card') or {'ref': 'current_card'}, card)
    if source is None:
        if log is not False:
            self.log_msg(log or f"{self.pn(player_id)}未选择要复制的牌")
        return False
    filters = params.get('filter')
    if filters is not None and not self._card_matches_filter(source, filters, player_id, card):
        return False
    basis = params.get('basis', 'live')
    if basis not in COPY_CARD_BASES:
        raise ValueError(f'无效的牌复制来源: {basis!r}')
    zone, overflow, duplicate = _card_destination(params, default_zone='hand', default_duplicate='after_entry')
    destinations = _new_card_positions(self, player_id, card, params, context, op='copy_card', zone=zone)
    effect_target = (
        _new_card_effect_target(self, player_id, card, params, context, op='copy_card') if destinations else None
    )
    initial_values = card_initial_properties(self, player_id, card, params)
    tags = normalize_card_flags(params.get('tags'))
    created = False
    if pays_selection := params.get('pay_selection'):
        from gtn.rules.card_play import selection_costs, selection_payment_error, selection_price

        costs = selection_costs(self, player_id, selection_price(card), source)
        if selection_payment_error(self, player_id, costs):
            return False
    for target, position in destinations:
        player = self.players[target]
        if zone == 'hand' and overflow == 'skip' and not player.can_add_to_hand():
            continue
        self._consume_action_work()
        if basis == 'printed':
            copied = CardInstance(source.def_id)
        elif basis == 'before_play':
            snapshot = getattr(source, '_bio_pre_play_snapshot', None)
            copied = fresh_card_copy_from_dict(snapshot if isinstance(snapshot, dict) else source.to_dict())
        else:
            copied = source.copy()
        if params.get('reset_after_play'):
            reset_card_after_play(copied)
        if scale := params.get('scale'):
            value_source = source if basis == 'live' and not params.get('reset_after_play') else copied
            scale_copy_properties(copied, value_source, scale)
        # A copy inherits the source's tags. Copy overrides change the stated
        # values, and only the explicit tags change the inherited tag set.
        added, disabled = copied.instance_flags.copy(), copied.disabled_flags.copy()
        for prop, value in initial_values.items():
            self._apply_card_property_value(copied, prop, value)
        copied.instance_flags = added | tags
        copied.disabled_flags = disabled - tags
        copied.setup_modifiers.update(params.get('setup_modifiers', ()))
        if 'fission_level' in initial_values:
            copied.fission_base = clamp_card_layer(copied.card_def.fission_level)
            copied.fission_hit = 0
        if pays_selection:
            if duplicate == 'skip' and not self._can_normally_acquire_card(target, copied):
                continue
            for resource, amount in costs.items():
                if amount > 0:
                    self._spend_resource(player_id, resource, amount, card)
            pays_selection = False
        if not _place_new_card(self, player, copied, zone, position, overflow, duplicate,
                               source_owned=(target == player_id and source is card), effect_target=effect_target):
            continue
        if zone == 'discard' and copied in player.discard:
            self._note_achievement_enemy_card_total(player_id)
        self._remember_created_card(copied, context)
        created = True
        if log:
            self.log_msg(self._format_step_log(log, target=self.pn(target), source=self.pn(player_id), count=1))
        if then := params.get('then'):
            self._run_effect_list(player_id, card, then, choice, context)
    return created


def _move_card_remove_payload(
    self: GameEngine, player_id: int, card: CardInstance | None, params: dict,
    log: str | bool | None, choice: dict | None, context: dict | None,
) -> None:
    """``move_card(mode:"remove")``：把区域里的一张牌**直接移除**。

    Round 53 / 批次 AQ：旧 ``remove_specific_card`` 的"真删除"分支（手牌 /
    抽牌堆 / 弃牌堆 / 放逐区）并进 ``move_card``——逐行搬过来：
    目标玩家走 ``target``、区域走 ``zone``（缺省手牌）、牌引用走 ``card``
    （实例 / ``{"ref": …}`` / ``by_id`` 选择器都照旧，引用不在该区域时用
    选择器回落取第一张匹配），删除后默认播报"X的Y从Z中被消除"。

    装备区不在这里：那是 ``equipment_op(mode:"destroy")`` 的活（走
    ``_destroy_equipment``，有护甲/装备保护判定与"摧毁"战报）。
    """

    target_id = self._resolve_target(player_id, params.get('target', 'self'))
    if not self._valid_player_id(target_id):
        return
    zone = str(params.get('zone', params.get('from', 'hand')) or 'hand')
    card_ref = params.get('card', params.get('card_id', ''))
    ts = self.players[target_id]
    if zone == 'equipment':
        raise V2ZoneError(
            'move_card(mode:"remove") 不处理装备区；装备请用 '
            'equipment_op(mode:"destroy", …)'
        )
    zone_map = {'hand': ts.hand, 'deck': ts.deck, 'discard': ts.discard, 'exile': ts.exile}
    if zone not in zone_map:
        raise V2ZoneError(
            f'move_card(mode:"remove") 不支持区域 {zone!r}；只支持 '
            f'{"/".join(sorted(zone_map))}（装备区走 equipment_op）'
        )
    target_zone = zone_map[zone]
    target_card = self._resolve_card_ref(player_id, card_ref, card)
    matched = [target_card] if target_card in target_zone else []
    if not matched:
        sel = card_ref if isinstance(card_ref, dict) and card_ref.get('selector') else {'selector': 'by_id', 'id': card_ref}
        matched = self._match_card_selector(player_id, target_zone, sel, card)
    if matched:
        removed_card = matched[0]
        target_zone.remove(removed_card)
        self.log_msg(log or f"{self.pn(target_id)}的{removed_card.name_cn}从{zone}中被消除")


def _move_card_random_payload(
    self: GameEngine, player_id: int, card: CardInstance | None, params: dict,
    log: str | bool | None, choice: dict | None, context: dict | None,
) -> None:
    """Move random selectable cards from a zone into the target's hand.

    Round 33 / 批次 AB：``move_card(mode:"random")`` 的实现体（旧
    ``random_zone_card_to_hand``）——统一参数里来源区写 ``source_zone``，
    目的区固定 ``hand``；旧 ``zone``/``zones`` 写法继续认。

    ``zone``（或 ``zones``）接受 hand/deck/discard/exile，``count`` 是张数，
    ``tag`` 是给每张移出的牌打的 flag（升华牌永远不可选，和其它"选一张牌"
    的效果一致）。手牌满就停下，不会溢出。

    Round 14 / batch 2: 区域名走统一词表（``draw``/``draw_pile``/
    ``exile_pile`` 仍是别名），未知区域显式报错；``equipment`` 不是合法的
    取牌区（要拆装备请用 ``destroy_equipment``）；``target`` 按选择器集合
    解析，多目标时按顺序取第一个可用目标。
    """
    forwarded = dict(params)
    source_zone = forwarded.get('source_zone', forwarded.get('from'))
    if source_zone not in (None, ''):
        forwarded['zone'] = source_zone
        forwarded.pop('zones', None)
    raw_zone_target = str(forwarded.get('target_zone', 'hand') or 'hand').strip().lower()
    if normalize_zone_name(raw_zone_target, allow_equipment=False, op='move_card(mode:"random")', param='target_zone') != 'hand':
        raise V2ZoneError(f'move_card(mode:"random") 只能取进 hand，收到 {raw_zone_target!r}')
    target_ids = self._step_target_ids(
        player_id, card, forwarded, context, op='move_card', default='target',
    )
    zone_names = self._step_zone_names(
        forwarded, op='move_card', allow_equipment=False, default='discard',
    )
    if not target_ids or not zone_names:
        return
    target_id = target_ids[0]
    count = max(0, self._eval_int(player_id, params.get('count', 1), card, 1))
    tag = str(params.get('tag', '') or '').strip()
    tag = normalize_card_flag(tag) if tag else ''
    target = self.players[target_id]
    zones = [zone for zone_name in zone_names if isinstance(zone := getattr(target, zone_name, None), list)]
    if count <= 0 or not zones:
        return
    single_zone = len(zones) == 1
    moved = 0
    for _ in range(count):
        if not target.can_add_to_hand():
            break
        # Preserve the flattened choice order without building a tuple for every card.
        candidates_by_zone = [
            [candidate for candidate in (zone if type(zone) is list else list(zone))
             if self._card_selectable_by_action(candidate)]
            for zone in zones
        ]
        if single_zone:
            zone, candidates = zones[0], candidates_by_zone[0]
            if not candidates:
                break
            picked = random.choice(candidates)
        else:
            total = sum(map(len, candidates_by_zone))
            if not total:
                break
            index = random.choice(range(total))
            for zone, candidates in zip(zones, candidates_by_zone):
                if index < len(candidates):
                    picked = candidates[index]
                    break
                index -= len(candidates)
        zone.remove(picked)
        if tag:
            picked.instance_flags.add(tag)
            picked.disabled_flags.discard(tag)
        target.add_to_hand(picked)
        moved += 1
        per_card = params.get('per_card')
        if isinstance(per_card, list) and per_card:
            # Blood chromosome deals 2 damage to itself after every random
            # card it pulls out of the discard pile.
            self._run_effect_list(player_id, card, per_card, choice, context)
    if params.get('silent') or log is False:
        return
    if log:
        if moved > 0:
            self.log_msg(self._format_step_log(
                log, target=self.pn(target_id), source=self.pn(player_id), amount=moved, count=moved,
            ))
        elif params.get('empty_log'):
            self.log_msg(self._format_step_log(
                params.get('empty_log'), target=self.pn(target_id),
                source=self.pn(player_id), amount=0, count=0,
            ))
        return
    zone_label = '/'.join(self._zone_log_label(zone_name) for zone_name in zone_names)
    if moved > 0:
        extra = f"并使其获得{self._card_flag_log_text(tag)}" if tag else ''
        self.log_msg(f"{self.pn(target_id)}从{zone_label}中随机获得{moved}张牌{extra}")
    else:
        self.log_msg(f"{self.pn(target_id)}的{zone_label}没有可加入手牌的牌")
