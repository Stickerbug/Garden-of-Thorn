"""Per-seat team projection; refresh and visibility hooks keep their original order."""
import copy
from typing import Optional, TYPE_CHECKING

from cards import ERROR_CARD_ID

if TYPE_CHECKING:
    from game_engine_2v2 import GameEngine2v2


def public_ally_request(engine: 'GameEngine2v2', for_player: int) -> Optional[dict]:
    req = getattr(engine, 'pending_ally_request', None)
    if not isinstance(req, dict):
        return req
    caster_id = req.get('player_id')
    try:
        caster_id = int(caster_id)
    except (TypeError, ValueError):
        return req
    from gtn.rules.status_projection import effective_blind
    caster_blind = 0
    if 0 <= caster_id < len(engine.players) and not engine._is_status_immune(caster_id):
        caster_blind = effective_blind(engine, caster_id)
    if caster_blind <= 0 or caster_id == for_player:
        return req
    # 设计 9.22：失明的玩家对队友出牌时，队友看不到这张牌（含牌型）。
    masked = dict(req)
    masked['card'] = {'def_id': '', '__blind_hidden': True}
    return masked


def project_team_state(engine: 'GameEngine2v2', for_player: int) -> dict:
    from gtn.rules.declared_card_effects import refresh_dynamic_costs
    from gtn.rules.status_projection import effective_blind, project_effective_mask_statuses
    refresh_dynamic_costs(engine)
    engine._refresh_equipment_derived_player_flags()
    engine._refresh_hand_limit_bonuses()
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
        ed = engine.players[eid].to_dict(include_private=False)
        project_effective_mask_statuses(engine, eid, ed)
        ed['hand_count'] = len([c for c in engine.players[eid].hand if c.def_id != ERROR_CARD_ID])
        ed['deck_count'] = len([c for c in engine.players[eid].deck if c.def_id != ERROR_CARD_ID])
        ed['discard_count'] = len([c for c in engine.players[eid].discard if c.def_id != ERROR_CARD_ID])
        ed['exile_count'] = len([c for c in engine.players[eid].exile if c.def_id != ERROR_CARD_ID])
        reveal_target = getattr(engine, '_antennae_reveal_targets', [None] * engine.num_players)[for_player]
        if (
            eid in antennae_targets
            or eid in teammate_antennae_targets
            or (engine._antennae_reveal[for_player] and reveal_target == eid)
            or (teammate_antennae_reveal and teammate_reveal_target == eid)
        ):
            ed['revealed_hand'] = engine._visible_card_dicts(engine.players[eid].hand, for_player, eid)
        revealed_tag_cards = [
            c.to_dict()
            for c in engine.players[eid].hand
            if c.def_id != ERROR_CARD_ID and 'revealed' in getattr(c, 'flags', set()) and not engine._card_is_sublime(c)
        ]
        if revealed_tag_cards:
            ed['revealed_tag_cards'] = revealed_tag_cards
        if eid in goggles_targets or eid in teammate_goggles_targets:
            ed['deck_ordered'] = [c.to_dict() for c in engine.players[eid].deck]
            ed['discard_ordered'] = [c.to_dict() for c in engine.players[eid].discard]
        opp_data_list.append(ed)

    teammate_data = None
    if teammate_id >= 0:
        teammate = engine.players[teammate_id]
        teammate_data = teammate.to_dict(include_private=True)
        project_effective_mask_statuses(engine, teammate_id, teammate_data)
        for zone in ('hand', 'deck', 'discard', 'exile'):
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
        if engine.pending_choice and engine.pending_choice.get('player_id') == for_player:
            ct = engine.pending_choice.get('choice_type', '')
            target_id = engine.pending_choice.get('target_player_id')
            if ct in ('choose_from_enemy_hand',):
                if target_id in enemy_ids:
                    opp_data_list[enemy_ids.index(target_id)]['hand'] = engine._visible_card_dicts(engine.players[target_id].hand, for_player, target_id, choice_list=True)
            params = engine.pending_choice.get('choice_params', {}) or {}
            if target_id in enemy_ids and ct in ('choose_card_from_hand', 'choose_from_deck', 'choose_from_discard', 'choose_from_exile', 'choose_equipment'):
                ed = opp_data_list[enemy_ids.index(target_id)]
                zone = params.get('zone', '')
                if ct == 'choose_card_from_hand' or zone == 'hand':
                    ed['hand'] = engine._visible_card_dicts(engine.players[target_id].hand, for_player, target_id, choice_list=True)
                if ct == 'choose_from_deck' or zone == 'deck':
                    ed['deck'] = engine._visible_card_dicts(engine.players[target_id].deck, for_player, target_id, choice_list=True)
                if ct == 'choose_from_discard' or zone == 'discard':
                    ed['discard'] = engine._visible_card_dicts(engine.players[target_id].discard, for_player, target_id, choice_list=True)
                if ct == 'choose_from_exile' or zone == 'exile':
                    ed['exile'] = engine._visible_card_dicts(engine.players[target_id].exile, for_player, target_id, choice_list=True)
        if teammate_id in goggles_targets:
            teammate_data['deck_ordered'] = [c.to_dict() for c in engine.players[teammate_id].deck]
            teammate_data['discard_ordered'] = [c.to_dict() for c in engine.players[teammate_id].discard]

    log_start = 0
    engine._mark_log_visible()
    you_data = engine.players[for_player].to_dict(include_private=True)
    project_effective_mask_statuses(engine, for_player, you_data)
    if for_player in goggles_targets:
        you_data['deck_ordered'] = [c.to_dict() for c in engine.players[for_player].deck]
        you_data['discard_ordered'] = [c.to_dict() for c in engine.players[for_player].discard]
    # 花序编排（事件 11）：本局始终可见自己的抽牌堆顺序（复用 you.deck）。
    if engine._player_has_own_deck_order_visibility(for_player):
        you_data['deck_order_visible'] = True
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
        'log_start': log_start,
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
