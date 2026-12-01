"""Resolve card selections and move batches between their live zones."""

from __future__ import annotations

import random
from typing import TYPE_CHECKING

from cards import CardInstance
from gtn.rules.pile_placement import place_cards_in_pile
from mod_runtime_v2 import V2ZoneError, normalize_zone_name

if TYPE_CHECKING:
    from game_engine import GameEngine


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
        ids = []
        if choice.get('target_instance_id') is not None:
            ids.append(choice.get('target_instance_id'))
        if isinstance(choice.get('target_instance_ids'), list):
            ids.extend(choice.get('target_instance_ids'))
        cards = []
        for instance_id in ids:
            found = engine._find_card_by_instance_id(instance_id)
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
