"""Build player views and apply the card visibility rules for each mode."""

from __future__ import annotations

import copy
from collections.abc import Iterable
from typing import TYPE_CHECKING

from cards import ERROR_CARD_ID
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
        row = {**card.to_dict()} if serialized is None else serialized[index]
        row['owner_id'] = owner_id
        visible.append(row)
    return visible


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
        row = card.to_dict()
        revealed.append({**row, 'owner_id': opponent_id} if include_owner else row)
    return revealed


def _add_ordered_deck_and_discard(view: dict, player: PlayerState) -> None:
    view['deck_ordered'] = [card.to_dict() for card in player.deck]
    view['discard_ordered'] = [card.to_dict() for card in player.discard]


def _own_player_view(engine: GameEngine, player_id: int, goggles_targets: set[int]) -> dict:
    player = engine.players[player_id]
    view = player.to_dict(include_private=True)
    project_effective_mask_statuses(engine, player_id, view)
    if player_id in goggles_targets:
        _add_ordered_deck_and_discard(view, player)
    if engine._player_has_own_deck_order_visibility(player_id):
        view['deck_order_visible'] = True
    return view


def project_duel_state(engine: GameEngine, for_player: int) -> dict:
    _prepare_player_views(engine)
    opponent_id = 1 - for_player
    opponent = engine.players[opponent_id]
    opponent_view = _opponent_overview(engine, opponent_id)
    pending = engine.pending_choice
    if pending and pending.get('player_id') == for_player:
        _add_opponent_choice_zones(engine, opponent_view, for_player, opponent_id, pending)
    if engine._antennae_reveal[for_player] or opponent_id in engine._antennae_view_targets_for(for_player):
        opponent_view['revealed_hand'] = engine._visible_card_dicts(opponent.hand, for_player, opponent_id)
    if hasattr(engine, '_revealed_tag_cards') and engine._revealed_tag_cards.get(for_player):
        opponent_view['revealed_tag_cards'] = engine._revealed_tag_cards[for_player]
    revealed = _revealed_tag_cards(engine, opponent_id, include_owner=True)
    if revealed:
        opponent_view['revealed_tag_cards'] = revealed

    engine._mark_log_visible()
    goggles_targets = engine._goggles_view_targets_for(for_player)
    if opponent_id in goggles_targets:
        _add_ordered_deck_and_discard(opponent_view, opponent)
    own_view = _own_player_view(engine, for_player, goggles_targets)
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
        'garden_initial_deck_reveal': copy.deepcopy(engine._garden_initial_deck_reveal[for_player]),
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


def project_team_state(engine: GameEngine2v2, for_player: int) -> dict:
    _prepare_player_views(engine)
    teammate_id = engine.get_teammate(for_player)
    enemy_ids = engine.get_all_enemies(for_player)
    goggles_targets = engine._goggles_view_targets_for(for_player)
    antennae_targets = engine._antennae_view_targets_for(for_player)
    # 2026-10-12：观察类卡（触角/护目镜）的情报同步给队友——队友
    # 持续揭示的敌方手牌/牌堆对本视图同样可见。
    teammate_goggles_targets = set()
    teammate_antennae_targets = set()
    teammate_antennae_reveal = None
    teammate_reveal_target = None
    if teammate_id is not None and teammate_id >= 0:
        teammate_goggles_targets = engine._goggles_view_targets_for(teammate_id)
        teammate_antennae_targets = engine._antennae_view_targets_for(teammate_id)
        if 0 <= teammate_id < len(engine._antennae_reveal or []):
            teammate_antennae_reveal = engine._antennae_reveal[teammate_id]
        reveal_targets = getattr(engine, '_antennae_reveal_targets', None)
        if reveal_targets and 0 <= teammate_id < len(reveal_targets):
            teammate_reveal_target = reveal_targets[teammate_id]

    opp_data_list = []
    for eid in enemy_ids:
        opponent = engine.players[eid]
        ed = _opponent_overview(engine, eid)
        reveal_target = getattr(engine, '_antennae_reveal_targets', [None] * engine.num_players)[for_player]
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
    if teammate_id >= 0:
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
    you_data = _own_player_view(engine, for_player, goggles_targets)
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
        'garden_initial_deck_reveal': copy.deepcopy(engine._garden_initial_deck_reveal[for_player]),
        'mode': '2v2',
        'forced_target_player_id': engine._forced_target_for_player(for_player),
    }
