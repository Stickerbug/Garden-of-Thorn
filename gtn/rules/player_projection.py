"""Build player views and resolve card effects that reveal information."""

from __future__ import annotations

import copy
from collections.abc import Iterable, Set as AbstractSet
from typing import TYPE_CHECKING

from cards import ERROR_CARD_ID
from gtn.rules.card_flags import normalize_card_flag
from gtn.rules.card_state_copy import copy_response_payload
from gtn.rules.game_engine_state import card_dict_with_owner, read_initial_deck_snapshot
from gtn.rules.status_projection import effective_blind, project_effective_mask_statuses

if TYPE_CHECKING:
    from cards import CardInstance
    from game_engine import GameEngine
    from game_engine_2v2 import GameEngine2v2
    from gtn.rules.game_engine_state import PlayerState


_CARD_ZONES = ('hand', 'deck', 'discard', 'exile')
_CHOICE_ZONES = (
    ('hand', 'choose_card_from_hand'),
    ('deck', 'choose_from_deck'),
    ('discard', 'choose_from_discard'),
    ('exile', 'choose_from_exile'),
)
_ZONE_CHOICES = tuple(choice for _, choice in _CHOICE_ZONES) + ('choose_equipment',)
_EMPTY_REVEAL_TARGETS: tuple[AbstractSet[int], AbstractSet[int]] = (frozenset(), frozenset())


def visible_card_dicts(
    engine: GameEngine, cards: Iterable[CardInstance], viewer_id: int, owner_id: int, *,
    choice_list: bool = False, serialized: list[dict] | None = None,
) -> list[dict]:
    """Project a zone, optionally consuming its private rows from the current projection."""
    own_zone = owner_id == viewer_id
    hide_sublime = choice_list or not own_zone
    visible = []
    for index, card in enumerate(cards):
        if not own_zone and card.def_id == ERROR_CARD_ID:
            continue
        if hide_sublime and engine._card_is_sublime(card):
            continue
        if serialized is None:
            row = card_dict_with_owner(card, owner_id)
        else:
            row = serialized[index]
            row['owner_id'] = owner_id
        visible.append(row)
    return visible


def reveal_cards(engine: GameEngine, player_id: int, card, params, log, choice, context) -> None:
    """Dispatch reveal modes and infer the mode from legacy parameters."""
    mode = str(params.get('mode') or '').strip().lower()
    if mode == 'clear':
        engine._clear_hand_reveal_for_player(player_id)
        return
    if mode in ('card_set', 'set', 'zone', 'deck'):
        return engine._reveal_card_set_payload(player_id, card, params, log, choice, context)
    if mode in ('hand', 'hand_cards'):
        return engine._reveal_hand_cards_payload(player_id, card, params, log, choice, context)
    if mode in ('enemy_hand', 'enemy', 'opponent_hand'):
        return engine._reveal_enemy_hand_payload(player_id, card, params, log, choice, context)
    # 无 ``mode`` 的第三方写法：``mark``/``to`` 是 hand 段独有的键，
    # ``source``/``limit``/``amount``/``top`` 是 card_set 段独有的键。
    if params.get('to') is not None or params.get('mark') is not None:
        return engine._reveal_hand_cards_payload(player_id, card, params, log, choice, context)
    if any(key in params for key in ('source', 'amount', 'limit', 'top')):
        return engine._reveal_card_set_payload(player_id, card, params, log, choice, context)
    return engine._reveal_enemy_hand_payload(player_id, card, params, log, choice, context)


def reveal_enemy_hand(
    engine: GameEngine, player_id: int, card, params, log, choice, context, *, track_target: bool = False,
) -> None:
    """Record the legacy enemy-hand snapshot for the acting viewer."""
    target_id = engine._resolve_target(player_id, params.get('target', 'enemy'))
    valid_target = engine._is_valid_player_id(target_id) if track_target else engine._valid_player_id(target_id)
    if not valid_target:
        return
    engine._antennae_reveal[player_id] = [held.to_dict() for held in engine.players[target_id].hand]
    if track_target:
        if not hasattr(engine, '_antennae_reveal_targets'):
            engine._antennae_reveal_targets = [None] * engine.num_players
        engine._antennae_reveal_targets[player_id] = target_id
    engine.log_msg(log or f"{engine.pn(player_id)}查看了{engine.pn(target_id)}的手牌")


def reveal_hand_cards(engine: GameEngine, player_id: int, card, params, log, choice, context) -> None:
    """Reveal a hand to a viewer and tag the revealed cards.

    Data wording: ``{"op": "reveal", "mode": "hand", "target": "target",
    "viewer": "self", "mark": true, "log": false}``.  ``mark`` puts the
    ``revealed`` instance flag on every selectable card (the clients show
    those cards to the table); the viewer additionally keeps the revealed
    hand through the ``antennae_reveal`` channel until it is cleared.
    """
    target_id = engine._resolve_target(player_id, params.get('target', 'enemy'))
    if not engine._valid_player_id(target_id):
        return
    engine._pending_play_revealed_hidden = True
    viewer_id = engine._resolve_target(
        player_id, params.get('viewer', params.get('to', 'self')),
    )
    if not engine._valid_player_id(viewer_id):
        viewer_id = player_id
    hand = list(engine.players[target_id].hand)
    # Round 31 / 批次 Z：``tag`` 只保留带该标签的手牌（旧
    # ``reveal_tag_hand`` 的过滤条件），并支持 ``limit`` 截断。
    raw_tag = str(params.get('tag', '') or '').strip()
    if raw_tag:
        tag = normalize_card_flag(raw_tag)
        hand = [hand_card for hand_card in hand if tag in getattr(hand_card, 'flags', set())]
    limit_raw = params.get('amount', params.get('limit'))
    if limit_raw is not None:
        limit = max(0, engine._eval_int(player_id, limit_raw, card, 0))
        hand = hand[:limit] if limit else []
    if params.get('mark', True) is not False:
        for hand_card in hand:
            if engine._card_selectable_by_action(hand_card):
                hand_card.instance_flags.add('revealed')
    if hasattr(engine, '_antennae_reveal') and 0 <= viewer_id < len(engine._antennae_reveal):
        engine._antennae_reveal[viewer_id] = engine._visible_card_dicts(
            hand,
            viewer_id,
            target_id,
        )
    if hasattr(engine, '_antennae_reveal_targets') and 0 <= viewer_id < len(engine._antennae_reveal_targets):
        engine._antennae_reveal_targets[viewer_id] = target_id
    if log is False:
        return
    engine.log_msg(engine._format_step_log(
        log if isinstance(log, str) and log else f"{engine.pn(viewer_id)}查看了{engine.pn(target_id)}的手牌",
        target=engine.pn(target_id),
        source=engine.pn(viewer_id),
    ))


def reveal_card_set(engine: GameEngine, player_id: int, card, params, log, choice, context) -> None:
    """Store a private card set for the viewer, defaulting to the target's starting deck."""
    target_id = engine._resolve_target(player_id, params.get('target', 'target'))
    if not engine._valid_player_id(player_id) or not engine._valid_player_id(target_id):
        return
    source = str(params.get('source', 'initial_deck') or 'initial_deck')
    viewer_id = engine._resolve_target(player_id, params.get('viewer', 'self'))
    if not engine._valid_player_id(viewer_id):
        viewer_id = player_id
    engine._ensure_garden_initial_deck_storage()
    if source in ('initial_deck', 'starting_deck'):
        cards = read_initial_deck_snapshot(engine._garden_initial_decks[target_id])
        if not cards:
            cards = engine._garden_snapshot_current_cards(target_id)
            engine._store_initial_deck_snapshot(target_id, copy.deepcopy(cards))
        label = '初始牌组'
    else:
        cards = engine._garden_snapshot_current_cards(target_id, zones=(source,))
        label = {
            'hand': '手牌',
            'deck': '抽牌堆',
            'discard': '弃牌堆',
            'exile': '放逐区',
        }.get(source, source)
    # Round 31 / 批次 Z：``amount``/``top``/``limit`` 只展示前 N 张（吸收旧
    # ``reveal_deck_top`` 的"看牌堆顶 N 张"）；缺省仍是整个区。
    limit_raw = params.get('amount', params.get('top', params.get('limit')))
    if limit_raw is not None:
        limit = max(0, engine._eval_int(player_id, limit_raw, card, 0))
        cards = list(cards)[:limit] if limit else []
    engine._garden_initial_deck_reveal_serial = int(
        getattr(engine, '_garden_initial_deck_reveal_serial', 0) or 0
    ) + 1
    engine._garden_initial_deck_reveal[viewer_id] = {
        'token': engine._garden_initial_deck_reveal_serial,
        'target_player_id': target_id,
        'target_name': engine.pn(target_id),
        'cards': copy.deepcopy(cards),
    }
    default_log = f"{engine.pn(viewer_id)}查看了{engine.pn(target_id)}的{label}"
    engine.log_msg(log or default_log)


def public_pending_choice(engine: GameEngine, for_player: int) -> dict | None:
    pending = getattr(engine, 'pending_choice', None)
    if not isinstance(pending, dict):
        return None
    try:
        acting_player = int(pending.get('player_id', -1))
    except (TypeError, ValueError):
        acting_player = -1
    if acting_player == for_player:
        return copy.deepcopy(pending)
    # Other seats need the reason for pausing while the acting seat owns the options.
    return {
        'player_id': acting_player,
        'choice_type': str(pending.get('choice_type', '') or ''),
        'private': True,
    }


def _prepare_player_views(engine: GameEngine) -> None:
    from gtn.rules.declared_card_effects import refresh_dynamic_costs

    refresh_dynamic_costs(engine)
    engine._refresh_equipment_derived_player_flags()
    engine._refresh_hand_limit_bonuses()


def _opponent_overview(engine: GameEngine, opponent_id: int) -> dict:
    player = engine.players[opponent_id]
    view = player.to_dict(include_private=False)
    project_effective_mask_statuses(engine, opponent_id, view)
    for zone in _CARD_ZONES:
        view[f'{zone}_count'] = len([card for card in getattr(player, zone) if card.def_id != ERROR_CARD_ID])
    return view


def _add_opponent_choice_zones(
    engine: GameEngine, view: dict, viewer_id: int, opponent_id: int, pending: dict,
) -> None:
    kind = pending.get('choice_type', '')
    if kind == 'choose_from_enemy_hand':
        # Duel choices have an implicit opponent. Team callers resolve the target seat first.
        view['hand'] = engine._visible_card_dicts(
            engine.players[opponent_id].hand, viewer_id, opponent_id, choice_list=True,
        )
        return
    if pending.get('target_player_id') != opponent_id or kind not in _ZONE_CHOICES:
        return
    requested_zone = (pending.get('choice_params', {}) or {}).get('zone', '')
    for zone, zone_choice in _CHOICE_ZONES:
        if kind == zone_choice or requested_zone == zone:
            cards = getattr(engine.players[opponent_id], zone)
            view[zone] = engine._visible_card_dicts(cards, viewer_id, opponent_id, choice_list=True)


def _revealed_tag_cards(engine: GameEngine, opponent_id: int, *, include_owner: bool) -> list[dict]:
    revealed = []
    for card in engine.players[opponent_id].hand:
        if card.def_id == ERROR_CARD_ID or 'revealed' not in getattr(card, 'flags', ()) or engine._card_is_sublime(card):
            continue
        revealed.append(card_dict_with_owner(card, opponent_id) if include_owner else card.to_dict())
    return revealed


def _equipment_reveal_targets(engine: GameEngine, viewer_id: int) -> tuple[AbstractSet[int], AbstractSet[int]]:
    """Collect ordered deck and continuous hand reveals from one equipment scan."""
    if not engine._valid_player_id(viewer_id):
        return _EMPTY_REVEAL_TARGETS
    targets: tuple[set[int], set[int]] | None = None
    for equipment in getattr(engine.players[viewer_id], 'equipment', None) or ():
        card = getattr(equipment, 'card_instance', None)
        reveal_deck = engine._card_has_flag(card, 'continuous_deck_reveal')
        reveal_hand = engine._card_has_flag(card, 'continuous_hand_reveal')
        if not (reveal_deck or reveal_hand):
            continue
        target_id = engine._equipment_effect_target_id(equipment, viewer_id)
        if targets is None:
            targets = set(), set()
        deck_targets, hand_targets = targets
        if reveal_deck:
            deck_targets.add(target_id)
        if reveal_hand and target_id != viewer_id:
            hand_targets.add(target_id)
    return targets or _EMPTY_REVEAL_TARGETS


def _add_ordered_deck_and_discard(view: dict, player: PlayerState) -> None:
    view['deck_ordered'] = [card.to_dict() for card in player.deck]
    view['discard_ordered'] = [card.to_dict() for card in player.discard]


def _own_player_view(engine: GameEngine, player_id: int, goggles_targets: AbstractSet[int]) -> dict:
    player = engine.players[player_id]
    view = player.to_dict(include_private=True)
    project_effective_mask_statuses(engine, player_id, view)
    if player_id in goggles_targets:
        _add_ordered_deck_and_discard(view, player)
    if engine._player_has_own_deck_order_visibility(player_id):
        view['deck_order_visible'] = True
    return view


def _need_opponent_overview(engine: GameEngine, include_seat_views: bool) -> bool:
    # The first opponent view loads the room's status declarations. Keep that
    # initialization even when the spectator overlay replaces the seat views.
    return include_seat_views or not isinstance(getattr(engine, '_effective_status_index', None), dict)


def project_duel_state(engine: GameEngine, for_player: int, *, include_seat_views: bool = True) -> dict:
    _prepare_player_views(engine)
    opponent_id = 1 - for_player
    opponent = engine.players[opponent_id]
    goggles_targets, antennae_targets = _equipment_reveal_targets(engine, for_player)
    opponent_view = None
    if _need_opponent_overview(engine, include_seat_views):
        opponent_view = _opponent_overview(engine, opponent_id)
        pending = engine.pending_choice
        if pending and pending.get('player_id') == for_player:
            _add_opponent_choice_zones(engine, opponent_view, for_player, opponent_id, pending)
        if engine._antennae_reveal[for_player] or opponent_id in antennae_targets:
            opponent_view['revealed_hand'] = engine._visible_card_dicts(opponent.hand, for_player, opponent_id)
        if hasattr(engine, '_revealed_tag_cards') and engine._revealed_tag_cards.get(for_player):
            opponent_view['revealed_tag_cards'] = engine._revealed_tag_cards[for_player]
        revealed = _revealed_tag_cards(engine, opponent_id, include_owner=True)
        if revealed:
            opponent_view['revealed_tag_cards'] = revealed

    engine._mark_log_visible()
    if opponent_view is not None and opponent_id in goggles_targets:
        _add_ordered_deck_and_discard(opponent_view, opponent)
    own_view = _own_player_view(engine, for_player, goggles_targets) if include_seat_views else None
    engine._ensure_garden_initial_deck_storage()
    return {
        'phase': engine.phase,
        'current_player': engine.current_player,
        'round_num': engine.round_num,
        'game_over': engine.game_over,
        'winner': engine.winner,
        'reality_events': sorted(int(x) for x in (getattr(engine, 'reality_events', None) or set())),
        'reality_vars': dict(getattr(engine, 'reality_vars', None) or {}),
        'reality_event_details': engine.reality_event_details(),
        'you': own_view,
        'opponent': opponent_view,
        'log': list(engine.log),
        'log_start': 0,
        'log_total': len(engine.log),
        'pending_response': engine._public_pending_response(for_player),
        'pending_choice': engine._public_pending_choice(for_player),
        'pending_v2_ui': engine._public_v2_ui(for_player),
        'opening_event_picks': engine.opening_event_picks,
        'mulligan': engine._public_mulligan_state(for_player),
        'antennae_reveal': engine._antennae_reveal[for_player],
        'garden_initial_deck_reveal': copy_response_payload(engine._garden_initial_deck_reveal[for_player]),
        'forced_target_player_id': engine._forced_target_for_player(for_player),
    }


def public_ally_request(engine: GameEngine2v2, for_player: int) -> dict | None:
    req = getattr(engine, 'pending_ally_request', None)
    if not isinstance(req, dict):
        return req
    caster_id = req.get('player_id')
    try:
        caster_id = int(caster_id)
    except (TypeError, ValueError):
        return req
    caster_blind = 0
    if 0 <= caster_id < len(engine.players) and not engine._is_status_immune(caster_id):
        caster_blind = effective_blind(engine, caster_id)
    if caster_blind <= 0 or caster_id == for_player:
        return req
    # 设计 9.22：失明的玩家对队友出牌时，队友看不到这张牌（含牌型）。
    masked = dict(req)
    masked['card'] = {'def_id': '', '__blind_hidden': True}
    return masked


def project_team_state(engine: GameEngine2v2, for_player: int, *, include_seat_views: bool = True) -> dict:
    _prepare_player_views(engine)
    teammate_id = engine.get_teammate(for_player)
    enemy_ids = engine.get_all_enemies(for_player)
    goggles_targets, antennae_targets = _equipment_reveal_targets(engine, for_player)
    reveal_targets = getattr(engine, '_antennae_reveal_targets', None)
    reveal_target = reveal_targets[for_player] if reveal_targets is not None else None
    # 2026-10-12：观察类卡（触角/护目镜）的情报同步给队友——队友
    # 持续揭示的敌方手牌/牌堆对本视图同样可见。
    teammate_goggles_targets, teammate_antennae_targets = _EMPTY_REVEAL_TARGETS
    teammate_antennae_reveal = None
    teammate_reveal_target = None
    if teammate_id is not None and teammate_id >= 0:
        teammate_goggles_targets, teammate_antennae_targets = _equipment_reveal_targets(engine, teammate_id)
        if 0 <= teammate_id < len(engine._antennae_reveal or []):
            teammate_antennae_reveal = engine._antennae_reveal[teammate_id]
        if reveal_targets and 0 <= teammate_id < len(reveal_targets):
            teammate_reveal_target = reveal_targets[teammate_id]

    opp_data_list = []
    for eid in enemy_ids if _need_opponent_overview(engine, include_seat_views) else ():
        opponent = engine.players[eid]
        ed = _opponent_overview(engine, eid)
        if (
            eid in antennae_targets
            or eid in teammate_antennae_targets
            or (engine._antennae_reveal[for_player] and reveal_target == eid)
            or (teammate_antennae_reveal and teammate_reveal_target == eid)
        ):
            ed['revealed_hand'] = engine._visible_card_dicts(opponent.hand, for_player, eid)
        revealed_tag_cards = _revealed_tag_cards(engine, eid, include_owner=False)
        if revealed_tag_cards:
            ed['revealed_tag_cards'] = revealed_tag_cards
        if eid in goggles_targets or eid in teammate_goggles_targets:
            _add_ordered_deck_and_discard(ed, opponent)
        opp_data_list.append(ed)

    teammate_data = None
    if include_seat_views and teammate_id >= 0:
        teammate = engine.players[teammate_id]
        teammate_data = teammate.to_dict(include_private=True)
        project_effective_mask_statuses(engine, teammate_id, teammate_data)
        for zone in _CARD_ZONES:
            serialized = teammate_data[zone]
            if isinstance(serialized, list):
                # Counts include Sublime cards and exclude only Error cards.
                teammate_data[f'{zone}_count'] = sum(row.get('def_id') != ERROR_CARD_ID for row in serialized)
            else:
                # A legacy visible-status declaration can replace an empty zone.
                serialized = None
            teammate_data[zone] = engine._visible_card_dicts(
                getattr(teammate, zone, []),
                for_player,
                teammate_id,
                serialized=serialized,
            )
        # 2026-10-12：队友抽牌堆只显示内容、不显示顺序（按 def_id 排序下发，
        # 与本人"抽牌堆顺序常驻可见"区分）；标记供前端展示"乱序"提示。
        if isinstance(teammate_data.get('deck'), list):
            teammate_data['deck'] = sorted(
                teammate_data['deck'],
                key=lambda card: str((card or {}).get('def_id') or ''),
            )
            teammate_data['deck_order_hidden'] = True
        teammate_blind = 0
        if not engine._is_status_immune(teammate_id):
            teammate_blind = effective_blind(engine, teammate_id)
        if teammate_id in antennae_targets:
            teammate_data['revealed_hand'] = teammate_data['hand']
        elif teammate_blind > 0:
            # 设计 9.22：失明任意层下队友都只能看到问号（连牌型也不可见）。
            teammate_data['hand'] = [
                {
                    'card_type': '',
                    '__blind_for_teammate': True,
                    '__blind_level': teammate_blind,
                }
                for card in teammate.hand
                if card.def_id != ERROR_CARD_ID
            ]
            teammate_data['hand_hidden_by_blind'] = True
        pending = engine.pending_choice
        if pending and pending.get('player_id') == for_player:
            target_id = pending.get('target_player_id')
            if target_id in enemy_ids:
                target_view = opp_data_list[enemy_ids.index(target_id)]
                _add_opponent_choice_zones(engine, target_view, for_player, target_id, pending)
        if teammate_id in goggles_targets:
            _add_ordered_deck_and_discard(teammate_data, teammate)

    engine._mark_log_visible()
    you_data = _own_player_view(engine, for_player, goggles_targets) if include_seat_views else None
    engine._ensure_garden_initial_deck_storage()
    return {
        'phase': engine.phase,
        'current_player': engine.current_player,
        'round_num': engine.round_num,
        'game_over': engine.game_over,
        'winner': engine.winner,
        'winning_team': engine.winning_team,
        'you': you_data,
        'opponent': opp_data_list[0] if len(opp_data_list) > 0 else {},
        'opponent2': opp_data_list[1] if len(opp_data_list) > 1 else {},
        'teammate': teammate_data,
        'teammate_id': teammate_id,
        'enemy_ids': enemy_ids,
        'team_id': engine.team_of(for_player),
        'teams': engine.teams,
        'log': list(engine.log),
        'log_start': 0,
        'log_total': len(engine.log),
        'pending_response': engine._public_pending_response(for_player),
        'pending_choice': engine._public_pending_choice(for_player),
        'pending_v2_ui': engine._public_v2_ui(for_player),
        'pending_ally_request': engine._public_ally_request(for_player),
        'opening_event_picks': engine.opening_event_picks,
        'mulligan': engine._public_mulligan_state(for_player),
        'blood_shield': engine._blood_shield_health_floor(for_player),
        'antennae_reveal': engine._antennae_reveal[for_player],
        'garden_initial_deck_reveal': copy_response_payload(engine._garden_initial_deck_reveal[for_player]),
        'mode': '2v2',
        'forced_target_player_id': engine._forced_target_for_player(for_player),
    }
