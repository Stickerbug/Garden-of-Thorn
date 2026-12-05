"""Resolve card selections and move cards between their live zones."""

from __future__ import annotations

import random
from typing import Any, TYPE_CHECKING

from cards import CARD_DEFS, ERROR_CARD_ID, CardInstance, clamp_card_extra_hits, clamp_card_layer, clamp_card_power
from gtn.rules.card_declarations import registered_card_record_id
from gtn.rules.card_events import dispatch_equipment_card_exiled, dispatch_zone_entry_hook
from gtn.rules.card_flags import normalize_card_flags
from gtn.rules.card_transform import transform_card
from gtn.rules.equipment_placement import initialize_equipment_durability, place_equipment, register_equipment
from gtn.rules.game_engine_state import (
    EquipmentInstance, fresh_card_copy_from_dict, reset_card_after_play, reset_card_for_discard,
)
from gtn.rules.pile_placement import place_card_in_pile, place_cards_in_pile, resolve_card_position
from gtn.rules.runtime_inputs import choice_card_instance_ids, iter_live_cards_by_instance_id
from mod_runtime_v2 import STEP_BUDGET, V2ZoneError, collection_source_items
from mod_spec_v2 import (
    CARD_ZONES, COPY_CARD_BASES, COPY_SCALE_PROPERTIES, CREATE_CARD_DUPLICATE_POLICIES,
    CREATE_CARD_PROPERTIES, EFFECT_EXILE_REASON, HAND_OVERFLOW,
    MOVE_CARD_ZONES, PILE_POSITIONS, PILE_ZONES, VOID_EXILE_REASON, is_namespaced_id,
)

if TYPE_CHECKING:
    from game_engine import GameEngine
    from gtn.rules.game_engine_state import PlayerState


def _card_destination(params: dict, *, default_zone: str, default_duplicate: str) -> tuple[str, str, str]:
    zone = params.get('zone', default_zone)
    overflow = params.get('overflow', 'skip')
    duplicate = params.get('on_duplicate', default_duplicate)
    if zone not in CARD_ZONES or overflow not in HAND_OVERFLOW:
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
        destinations.append((target, resolve_card_position(self, player_id, card, pile, requested)))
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
    position = resolve_card_position(self, player_id, source, pile, requested, moving=card)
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
                      *, position: str | int = 'bottom', reason: str = EFFECT_EXILE_REASON) -> None:
    if card is None or not self._valid_player_id(owner_id):
        return
    ps = self.players[owner_id]
    if card in ps.exile:
        return
    place_card_in_pile(ps.exile, card, position, randint=random.randint)
    by_void = reason == VOID_EXILE_REASON
    if by_void:
        # Turn-end Void publishes entry before its announcement and the card's own effect.
        dispatch_zone_entry_hook(self, 'on_card_exiled', owner_id, card, exile_reason=reason)
        self.log_msg(f"{self.pn(owner_id)}的{card.name_cn}因虚无被放逐")
    if trigger and self._card_has_v2_event(card.card_def, 'on_exile'):
        self._run_card_event(owner_id, card, 'exile', None, {
            'source_id': owner_id, 'target_id': owner_id, 'exile_reason': reason,
        })
    if not by_void:
        dispatch_zone_entry_hook(self, 'on_card_exiled', owner_id, card, exile_reason=reason)
    dispatch_equipment_card_exiled(self, owner_id, card, reason)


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
    log: str | bool | None, context: dict | None,
) -> None:
    target_card = self._resolve_card_ref(player_id, params.get('card'), card)
    if target_card is None:
        return
    if params.get('target') is not None:
        recipients = self._step_target_ids(player_id, card, params, context, op='move_card', keys=('target',))
        if not recipients:
            return
    else:
        holder, _, _ = self._find_card_location(target_card)
        recipients = [player_id if holder is None else holder]
    requested = params.get('position')
    overflow = params.get('overflow')
    target_id = -1
    reorder = False
    for candidate in recipients:
        player = self.players[candidate]
        reorder = requested is not None and target_card in player.hand
        if reorder or overflow == 'enter' or player.can_add_to_hand():
            target_id = candidate
            break
    if target_id < 0:
        if overflow == 'discard':
            _move_card_to_pile(
                self, player_id, card, {'card': target_card, 'zone': 'discard', 'count_as_active_discard': False},
                False, context,
            )
        return
    player = self.players[target_id]
    position = 'bottom' if requested is None else resolve_card_position(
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


def _move_card_to_pile(
    engine: GameEngine, player_id: int, card: CardInstance | None, params: dict,
    log: str | bool | None, context: dict | None,
) -> None:
    zone = params['zone']
    target_card = engine._resolve_card_ref(player_id, params.get('card'), card)
    if target_card is None:
        return
    owners = []
    if params.get('target') is not None:
        owners = engine._step_target_ids(player_id, card, params, context, op='move_card', keys=('target',))
        if not owners:
            return
    active_discard = params.get('count_as_active_discard')
    if zone == 'discard' and active_discard is None:
        chosen = context.get('chosen_cards') if isinstance(context, dict) else None
        active_discard = (
            target_card is not card
            and target_card.instance_id != getattr(card, 'instance_id', None)
            and isinstance(chosen, list)
            and any(getattr(item, 'instance_id', None) == target_card.instance_id for item in chosen)
        )

    owner, position, reorder = _detach_for_pile_move(
        engine, player_id, card, target_card, zone, owners, player_id, params.get('position'),
    )
    if zone == 'deck' or reorder:
        place_card_in_pile(getattr(engine.players[owner], zone), target_card, position, randint=random.randint)
    elif zone == 'discard':
        engine._discard_card_and_note(owner, target_card, active_discard, position=position)
    else:
        engine._put_card_in_exile(owner, target_card, position=position)

    suppress_details = isinstance(context, dict) and context.get('suppress_detail_logs')
    if log is False or (zone == 'discard' and suppress_details):
        return
    placement = {'deck': f'移入牌堆{position}', 'discard': '移入弃牌堆', 'exile': '被放逐'}
    engine.log_msg(log or f"{target_card.name_cn}{placement[zone]}")


def _swap_hands(engine: GameEngine, player_id: int, params: dict, log: str | bool | None) -> None:
    source = engine._resolve_target(player_id, params.get('source', 'self'))
    target = engine._resolve_target(player_id, params.get('target', 'enemy'))
    if not engine._valid_player_id(source) or not engine._valid_player_id(target):
        return
    first, second = engine.players[source], engine.players[target]
    first.hand, second.hand = second.hand, first.hand
    if log is not False:
        engine.log_msg(log or f"{engine.pn(source)}与{engine.pn(target)}交换手牌")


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


def _resolve_card_batch(
    engine: GameEngine, player_id: int, card: CardInstance | None, reference: object,
    choice: dict | None, context: dict | None,
) -> list[CardInstance]:
    if isinstance(reference, (list, tuple)):
        return [
            candidate for entry in reference
            for candidate in _resolve_card_batch(engine, player_id, card, entry, choice, context)
        ]
    active = context or getattr(engine, '_active_effect_context', None) or {}
    if reference == {'ref': 'selected_cards'}:
        items = active.get('chosen_cards') or active.get('selected_cards')
        if isinstance(items, CardInstance):
            items = [items]
        if not items:
            selection = choice or getattr(engine, '_active_choice', None) or {}
            items = [
                item for item in iter_live_cards_by_instance_id(engine, choice_card_instance_ids(selection))
                if item is not None and engine._card_selectable_by_action(item)
            ]
    elif isinstance(reference, dict) and reference.get('selector') == 'zone_card':
        picked = engine._resolve_zone_card_selector(player_id, reference, card)
        return [picked] if picked is not None else []
    else:
        scope = {**active, 'source_player': player_id, 'card': card}
        items = collection_source_items(engine, scope, reference) or [reference]
    selected = []
    for item in items:
        candidate = engine._resolve_card_ref(player_id, item, card)
        if candidate is not None:
            selected.append(candidate)
    return selected


def _move_card_batch(
    engine: GameEngine, player_id: int, card: CardInstance | None, params: dict,
    log: str | bool | None, choice: dict | None, context: dict | None,
) -> None:
    zone = _move_destination('batch', params)
    source_zone = params.get('source_zone')
    targets = {key: value for key, value in params.items() if key != 'filter'}
    owners = engine._step_target_ids(player_id, card, targets, context, op='move_card', keys=('target',))
    if not owners:
        return
    limit = params.get('amount')
    amount = None if limit is None else max(0, engine._eval_int(player_id, limit, card, 0))
    if source_zone is not None:
        if source_zone not in PILE_ZONES or zone == 'deck' or 'cards' in params:
            raise V2ZoneError('按来源牌区批量移动时，请使用 source_zone 并将牌移入弃牌堆或放逐区')
        moved = _move_cards_from_zones(engine, player_id, card, params, zone, source_zone, owners, amount)
        _log_batch_move(engine, player_id, player_id, params, zone, 'bottom', moved, log)
        return

    owner = owners[0]
    position = params.get('position', 'top') if zone == 'deck' else 'bottom'
    if position not in PILE_POSITIONS:
        raise V2ZoneError(f'批量移动的位置必须是 {" / ".join(PILE_POSITIONS)}')
    batch = _resolve_card_batch(engine, player_id, card, params.get('cards', {'ref': 'selected_cards'}), choice, context)
    ready = []
    seen = set()
    for item in batch:
        if amount is not None and len(ready) == amount:
            break
        if item is card:
            continue
        holder, source, live = engine._find_card_location(item)
        if source in PILE_ZONES and live.instance_id not in seen:
            seen.add(live.instance_id)
            ready.append((getattr(engine.players[holder], source), live))
    if zone == 'deck' and ready:
        for pile, item in ready:
            pile.remove(item)
        place_cards_in_pile(
            engine.players[owner].deck, [item for _, item in ready], position,
            randint=random.randint, shuffle=random.shuffle,
        )
    else:
        for _, item in ready:
            _move_card_to_pile(engine, player_id, card, {
                'card': item, 'target': owner, 'zone': zone,
                'count_as_active_discard': params.get('count_as_active_discard'),
            }, False, context)
    _log_batch_move(engine, player_id, owner, params, zone, position, len(ready), log)


def _move_cards_from_zones(
    engine: GameEngine, player_id: int, card: CardInstance | None, params: dict,
    zone: str, source_zone: str, owners: list[int], amount: int | None,
) -> int:
    """Apply the same source-zone filter independently to each selected player's cards."""
    spec = {**(params.get('filter') or {}), 'zone': source_zone}
    active_discard = params.get('count_as_active_discard', True)
    moved = 0
    for owner in owners:
        pile = getattr(engine.players[owner], source_zone)
        candidates = engine._filter_candidates(
            {**spec, 'owner': owner}, player_id, source_card=card, default_owner_id=owner,
        )[:amount]
        for item in candidates:
            if item not in pile:
                continue
            pile.remove(item)
            if zone == 'discard':
                engine._discard_card_and_note(owner, item, active_discard)
            else:
                engine._put_card_in_exile(owner, item)
            moved += 1
    return moved


def _log_batch_move(
    engine: GameEngine, player_id: int, owner: int, params: dict, zone: str,
    position: str, moved: int, log: str | bool | None,
) -> None:
    if log is False:
        return
    name = engine.pn(owner)
    template = log if moved else params.get('empty_log')
    if template:
        engine.log_msg(engine._format_step_log(
            template, target=name, source=engine.pn(player_id), amount=moved, count=moved,
        ))
    elif moved:
        if zone == 'deck':
            label = {
                'top': '置于抽牌堆顶', 'bottom': '置于抽牌堆底',
                'random': '随机放入抽牌堆', 'random_top': '随机置于抽牌堆顶',
            }[position]
        else:
            label = '移入弃牌堆' if zone == 'discard' else '移入放逐区'
        engine.log_msg(f"{name}将{moved}张牌{label}")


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


def _remove_card(
    engine: GameEngine, player_id: int, card: CardInstance | None, params: dict, log: str | bool | None,
) -> None:
    reference = engine._resolve_card_ref(player_id, params.get('card'), card)
    owner, zone, instance = engine._find_card_location(reference)
    if owner is None:
        return
    if zone not in PILE_ZONES:
        raise V2ZoneError('装备栏中的牌请用 equipment_op 处理')
    getattr(engine.players[owner], zone).remove(instance)
    if log is not False:
        engine.log_msg(log or f"{engine.pn(owner)}的{instance.name_cn}从{zone}中被消除")


def _move_random_cards(
    engine: GameEngine, player_id: int, card: CardInstance | None, params: dict,
    log: str | bool | None, choice: dict | None, context: dict | None,
) -> None:
    _move_destination('random', params)
    raw_zones = params['source_zone']
    zone_names = tuple(raw_zones) if isinstance(raw_zones, (list, tuple)) else (raw_zones,)
    if not zone_names or any(name not in PILE_ZONES for name in zone_names):
        raise V2ZoneError('随机移动的 source_zone 必须指定手牌、抽牌堆、弃牌堆或放逐区')
    selectors = {key: value for key, value in params.items() if key != 'filter'}
    targets = engine._step_target_ids(player_id, card, selectors, context, op='move_card', keys=('target',))
    if not targets:
        return
    target_id = targets[0]
    amount = max(0, engine._eval_int(player_id, params.get('amount', 1), card, 1))
    if amount <= 0:
        return
    tags = normalize_card_flags(params.get('tags'))
    filters = params.get('filter')
    per_card = params.get('per_card')
    target = engine.players[target_id]
    zones = [getattr(target, name) for name in dict.fromkeys(zone_names)]
    moved = 0
    for _ in range(amount):
        if not target.can_add_to_hand():
            break
        candidates = [
            [candidate for candidate in pile if engine._card_matches_filter(candidate, filters, player_id, card)]
            for pile in zones
        ]
        if len(zones) == 1:
            pile, selectable = zones[0], candidates[0]
            if not selectable:
                break
            picked = random.choice(selectable)
        else:
            size = sum(map(len, candidates))
            if not size:
                break
            index = random.choice(range(size))
            for pile, selectable in zip(zones, candidates):
                if index < len(selectable):
                    picked = selectable[index]
                    break
                index -= len(selectable)
        pile.remove(picked)
        picked.instance_flags.update(tags)
        picked.disabled_flags.difference_update(tags)
        target.add_to_hand(picked)
        moved += 1
        if per_card:
            engine._run_effect_list(player_id, card, per_card, choice, context)

    if log is False:
        return
    template = log if moved else params.get('empty_log')
    name = engine.pn(target_id)
    if template:
        engine.log_msg(engine._format_step_log(
            template, target=name, source=engine.pn(player_id), amount=moved, count=moved,
        ))
    elif not log:
        zone_label = '/'.join(engine._zone_log_label(zone) for zone in zone_names)
        if moved:
            labels = '、'.join(engine._card_flag_log_text(tag) for tag in sorted(tags))
            extra = f"并使其获得{labels}" if labels else ''
            engine.log_msg(f"{name}从{zone_label}中随机获得{moved}张牌{extra}")
        else:
            engine.log_msg(f"{name}的{zone_label}没有可加入手牌的牌")


def _move_destination(mode: str, params: dict) -> str:
    zone = params.get('zone')
    allowed = MOVE_CARD_ZONES[mode]
    if zone not in allowed:
        raise V2ZoneError(f"move_card 的 zone 必须指定 {' / '.join(allowed)}")
    return zone


def move_cards(
    engine: GameEngine, player_id: int, card: CardInstance | None, params: dict,
    log: str | bool | None, choice: dict | None, context: dict | None,
) -> None:
    """Resolve movement of existing card instances according to the selected mode."""
    mode = params.get('mode', 'move')
    match mode:
        case 'move':
            zone = _move_destination(mode, params)
            if zone == 'equipment':
                return place_equipment(engine, player_id, card, params, log, context)
            if zone == 'hand':
                return _move_card_to_hand(engine, player_id, card, params, log, context)
            return _move_card_to_pile(engine, player_id, card, params, log, context)
        case 'batch':
            return _move_card_batch(engine, player_id, card, params, log, choice, context)
        case 'random':
            return _move_random_cards(engine, player_id, card, params, log, choice, context)
        case 'transform':
            return transform_card(engine, player_id, card, params, log)
        case 'remove':
            return _remove_card(engine, player_id, card, params, log)
        case 'swap_hands':
            return _swap_hands(engine, player_id, params, log)
        case _:
            raise ValueError(f'move_card.mode 不支持 {mode!r}')
