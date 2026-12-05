"""Opening rules shared by duel and team matches."""

from __future__ import annotations

import json
import os
import random
from collections.abc import Sequence
from pathlib import Path
from typing import TYPE_CHECKING

from cards import (
    BASE_MAX_HEALTH, DRAW_PER_TURN, INITIAL_ELIXIR, INITIAL_HEALTH, INITIAL_MAGIC, SECOND_PLAYER_HEALTH,
    ERROR_CARD_ID, CardInstance, create_deck_from_draft,
)
from gtn.rules.game_engine_state import PlayerState, recycle_discard_for_draw, reset_card_for_discard
from gtn.rules.pile_placement import prepare_opening_exchange
from mod_runtime_v2 import event_condition_allows, run_v2_event

if TYPE_CHECKING:
    from game_engine import GameEngine


_native_mulligan_type = None
if os.getenv('GTN_RUST_RULES') == '1':
    from _gtn_rules import MulliganPicks as _native_mulligan_type


OPENING_EVENTS = {
    1: {'id': 1, 'name': '生命强化', 'desc': '最大生命值+20', 'position': 1},
    2: {'id': 2, 'name': '魔力转化', 'desc': '将最多3张牌转化为[[card:ManaOrb|flag=sprout|flag=symbiosis]]', 'position': 2},
    3: {'id': 3, 'name': '光之洗礼', 'desc': '将最多5张攻击牌转化为[[card:Light|flag=sprout|flag=symbiosis]]', 'position': 2},
    8: {'id': 8, 'name': '绝境求生', 'desc': '最大生命值-20，将一张牌变化为世界树之叶', 'position': 2},
    4: {'id': 4, 'name': '烈焰预兆', 'desc': '开局对随机1名敌方玩家施加3层灼烧', 'position': 3},
    5: {'id': 5, 'name': '命运抽签', 'desc': '少抽1张牌，然后从总抽牌库选择1张牌洗入牌库', 'position': 3},
    6: {
        'id': 6,
        'name': '能量涌动',
        'desc': '回合开始回复[[icon:E]]时，每剩余2[[icon:E]]（回复前），本回合额外回复1[[icon:E]]',
        'position': 3,
    },
    7: {'id': 7, 'name': '先手压制', 'desc': '尽可能获得先手（多人同选时随机一人），第一回合多4E，起手多1张牌', 'position': 3},
    10: {'id': 10, 'name': '魔力加速', 'desc': '每回合打出的第奇数张不消耗[[icon:M]]的牌，回复1[[icon:M]]', 'position': 1},
    11: {'id': 11, 'name': '花序编排', 'desc': '调整自己抽牌堆的顺序；本局始终可见抽牌堆顺序', 'position': 2},
    12: {'id': 12, 'name': '众生平等', 'desc': '自己回合结束时，对自己造成5[[icon:D]]，并对每名其他可选中玩家造成8[[icon:D]]', 'position': 3},
}
OPENING_EVENT_ORDER = {
    1: 10, 2: 20, 3: 30, 8: 40,
    10: 48, 12: 49, 4: 50, 5: 60, 11: 65, 6: 70, 7: 80,
}
OPENING_EVENT_COLORS = {
    1: '#3FA66B',
    2: '#5B5FC7',
    3: '#D7B84F',
    4: '#D96B3A',
    5: '#8B6FD8',
    6: '#3A8F68',
    7: '#C45151',
    8: '#5A8FCF',
    10: '#4E8FCF',
    11: '#6F8F5B',
    12: '#A34F5E',
}

# The numeric IDs are kept in public match data. Each rule has one resource ID.
_OFFICIAL_OPENING_RULES = json.loads(Path(__file__).with_name('official_opening_rules.json').read_text(encoding='utf-8'))
OFFICIAL_OPENING_EVENT_PICKS = {rule['id']: int(pick) for pick, rule in _OFFICIAL_OPENING_RULES.items()}


def run_opening_event(engine: GameEngine, player_id: int, phase: str, value: int = 0) -> int | None:
    """Settle one phase of the opening event that the player selected."""
    pick = engine.opening_event_picks[player_id]
    if pick is None:
        return None
    pick = str(pick)
    rule = _OFFICIAL_OPENING_RULES.get(pick) or (getattr(engine, 'v2_opening_event_defs', None) or {}).get(pick)
    if not rule:
        return None
    event = rule.get('events', {}).get(phase)
    if not event:
        return value
    context = {
        'source_player': player_id,
        'target_player': player_id,
        'card': None,
        'room': getattr(engine, 'room', None),
        'loadout': getattr(engine, 'v2_loadout', None),
        'last_damage': 0,
        'event_value': value,
        'vars': {'opening_event_id': rule['id'], 'player_id': player_id, 'event_value': value},
        'current_event': f'opening_event.{phase}',
        'current_action': {'opening_event': rule['id'], 'amount': value},
    }
    if event_condition_allows(engine, context, event):
        result = run_v2_event(engine, context, event)
        if isinstance(result, dict) and result.get('needs_v2_ui'):
            engine._store_v2_ui_pause(result.get('v2_ui_pause') or {})
    try:
        return int(context['event_value'])
    except (TypeError, ValueError, OverflowError):
        engine._log_mod_runtime_error(phase, ValueError('开局事件的 event_value 必须是数值'), player_id, None)
        return value


def _opening_event_weight(value: object) -> float:
    try:
        return max(0.0, float(value))
    except Exception:
        return 1.0


def v2_opening_event_payload(resource: dict, *, for_draw: bool = False) -> dict | None:
    """Build metadata for the public catalog or the weighted in-match draw."""
    if not isinstance(resource, dict):
        return None
    event_id = str(resource.get('id') or '').strip()
    if not event_id:
        return None
    name_cn = str(resource.get('name_cn') or resource.get('name') or event_id)
    name_en = str(resource.get('name_en') or resource.get('name') or name_cn)
    desc_cn = str(
        resource.get('description_cn') or resource.get('description') or resource.get('desc_cn') or resource.get('desc') or ''
    )
    desc_en = str(resource.get('description_en') or resource.get('desc_en') or desc_cn)
    default_names = {'zh': name_cn, 'en': name_en}
    default_descriptions = {'zh': desc_cn, 'en': desc_en}
    names = resource.get('name_i18n')
    descriptions = resource.get('description_i18n')
    weight = resource.get('weight', 1)
    try:
        position = int(resource.get('position', 2))
    except Exception:
        position = 2
    if for_draw:
        weight = _opening_event_weight(weight)
        names = dict(names or default_names)
        descriptions = dict(descriptions or default_descriptions)
    else:
        names = names if isinstance(names, dict) else default_names
        descriptions = descriptions if isinstance(descriptions, dict) else default_descriptions
    return {
        'id': event_id,
        'name': name_cn,
        'name_cn': name_cn,
        'name_en': name_en,
        'name_i18n': names,
        'desc': desc_cn,
        'description': desc_cn,
        'desc_cn': desc_cn,
        'desc_en': desc_en,
        'desc_i18n': descriptions,
        'position': position,
        'weight': weight,
        'v2': True,
    }


def _opening_event_catalog(engine: GameEngine) -> list[dict]:
    events = [dict(event) for event in engine.OPENING_EVENTS.values()]
    for resource in (getattr(engine, 'v2_opening_event_defs', {}) or {}).values():
        option = v2_opening_event_payload(resource, for_draw=True)
        if option:
            events.append(option)
    return events


def _choose_opening_event(events: list[dict]) -> dict | None:
    events = [event for event in events if event]
    if not events:
        return None
    weights = [_opening_event_weight(event.get('weight', 1)) for event in events]
    if any(weight > 0 for weight in weights):
        return random.choices(events, weights=weights, k=1)[0]
    return random.choice(events)


def _pick_opening_event_options(engine: GameEngine, available: list[dict]) -> list[dict]:
    def sort_key(event: dict) -> tuple[int, str]:
        event_id = event.get('id')
        try:
            order = engine.OPENING_EVENT_ORDER.get(int(event_id), 500)
        except Exception:
            order = 500
        return order, str(event_id)

    options = []
    for _ in range(min(3, len(available))):
        picked = _choose_opening_event(available)
        if not picked:
            break
        options.append(picked)
        picked_id = str(picked.get('id'))
        available = [event for event in available if str(event.get('id')) != picked_id]
    options.sort(key=sort_key)
    for event in options:
        try:
            event['color'] = engine.OPENING_EVENT_COLORS.get(int(event.get('id')), '#6B7280')
        except Exception:
            event['color'] = '#6B7280'
    return options


def _set_opening_event_options(engine: GameEngine, player_id: int, options: list[dict]) -> None:
    engine.opening_event_options[player_id] = options
    engine.opening_event_magic_options[player_id] = [[] for _ in options]


def generate_opening_events(engine: GameEngine) -> None:
    pool = _opening_event_catalog(engine)
    for player_id in range(len(engine.players)):
        _set_opening_event_options(engine, player_id, _pick_opening_event_options(engine, pool))


def _can_choose_opening_event(engine: GameEngine, player_id: int) -> bool:
    return (
        0 <= player_id < len(engine.players)
        and engine.phase in ('event_select', 'event_reveal')
        and engine.opening_event_picks[player_id] is None
    )


def select_opening_event(engine: GameEngine, player_id: int, event_id: int | str) -> bool:
    if not _can_choose_opening_event(engine, player_id):
        return False
    for option in engine.opening_event_options[player_id]:
        if option and str(option.get('id')) == str(event_id):
            engine.opening_event_picks[player_id] = option.get('id')
            return True
    return False


def reroll_opening_event(engine: GameEngine, player_id: int) -> bool:
    if not _can_choose_opening_event(engine, player_id) or engine.draft_rerolls[player_id] <= 0:
        return False
    old_ids = {str(event.get('id')) for event in engine.opening_event_options[player_id] if event}
    # Use the final roll if the available pool cannot offer a different set.
    for _ in range(20):
        options = _pick_opening_event_options(engine, _opening_event_catalog(engine))
        if {str(event.get('id')) for event in options if event} != old_ids:
            break
    _set_opening_event_options(engine, player_id, options)
    engine.draft_rerolls[player_id] -= 1
    return True


def begin_match_setup(engine: GameEngine, *, skip_pregame_validation: bool, mulligan: bool) -> bool:
    engine.mulligan_enabled = bool(mulligan)
    if engine._game_start_applied:
        return False
    if not skip_pregame_validation:
        valid, reason, details = engine.validate_pregame_ready()
        if not valid:
            engine._last_pregame_validation_error = {'reason': reason, 'details': details}
            return False
    engine._game_start_applied = True
    engine._clear_turn_card_tracking()
    engine.phase = 'playing'
    return True


def roll_opening_pressure_player(engine: GameEngine) -> int | None:
    """Resolve first seat among pressure pickers independently of their bonuses."""
    pickers = [seat for seat in range(len(engine.players)) if engine.opening_event_picks[seat] == 7]
    return random.choice(pickers) if pickers else None


def initialize_match_players(
    engine: GameEngine, *, training_decks: Sequence[Sequence[CardInstance]] | None = None,
    apply_duel_deck_rules: bool = False,
) -> None:
    for seat, player in enumerate(engine.players):
        player.is_first_player = seat == engine.first_player
        if training_decks is None:
            player.deck = create_deck_from_draft(engine.draft_picks[seat], engine.allowed_card_ids)
        else:
            player.deck = list(training_decks[seat])
        if apply_duel_deck_rules:
            if getattr(engine, '_ordered_all_exile', False):
                for card in player.deck:
                    card.instance_flags.add('exile')
            if engine.reality_active(12):
                for def_id in (getattr(engine, '_reality_draft_copies', [[], []])[seat] or []):
                    player.deck.append(CardInstance(str(def_id)))
        player.health = INITIAL_HEALTH
        player.max_health = BASE_MAX_HEALTH
        player.base_max_health = BASE_MAX_HEALTH
        player.elixir = INITIAL_ELIXIR
        player.magic = INITIAL_MAGIC
        engine._reset_achievement_match_stats(seat)
    if apply_duel_deck_rules:
        engine.reality_after_decks_built()
    engine._enforce_unique_cards_for_all()


def apply_duel_starting_health(engine: GameEngine) -> None:
    for seat, player in enumerate(engine.players):
        if seat != engine.first_player:
            player.health = player.max_health = player.base_max_health = SECOND_PLAYER_HEALTH
            engine._reset_achievement_match_stats(seat)

    # Reality bonuses apply to both seats after assigning the second seat's health.
    bonus = engine.reality_initial_max_health_bonus()
    if bonus:
        for player in engine.players:
            player.health += bonus
            player.max_health += bonus
            player.base_max_health += bonus

    # Apply AI test health before opening effects and start-of-match snapshots.
    for seat, health in (getattr(engine, 'player_health_overrides', None) or {}).items():
        if seat in (0, 1) and isinstance(health, int) and health > 0:
            player = engine.players[seat]
            player.health = player.max_health = player.base_max_health = health
            engine._reset_achievement_match_stats(seat)


def _apply_opening_events(engine: GameEngine, *, builtin: bool) -> None:
    if getattr(engine, '_ordered_skip_opening_events', False):
        return
    for seat in range(len(engine.players)):
        if engine._is_builtin_opening_event(engine.opening_event_picks[seat]) == builtin:
            engine._apply_opening_event(seat)


def _accept_opening_card(player: PlayerState, card: CardInstance) -> bool:
    if card.def_id != ERROR_CARD_ID and not player.can_add_to_hand():
        reset_card_for_discard(card)
        player.discard.append(card)
        return False
    player.add_to_hand(card, trigger_enter_hand=False)
    return True


def try_opening_exchange(
    player: PlayerState, count: int, returned: list[CardInstance],
) -> list[CardInstance] | None:
    """Apply the callback-free opening draw and return cards under one pile operation."""
    deck = player.deck
    if (
        type(player) is not PlayerState or type(player.hand) is not list or type(player.discard) is not list
        or deck is player.hand or deck is player.discard
    ):
        return None
    prepared = prepare_opening_exchange(deck, count, returned)
    if prepared is None:
        return None
    cards, remaining = prepared
    if any(type(card) is not CardInstance for card in cards + player.hand):
        return None
    drawn = []
    consumed = 0
    try:
        for card in cards:
            consumed += 1
            if _accept_opening_card(player, card):
                drawn.append(card)
    except BaseException:
        # The original path pops each card before accepting it into the hand.
        del deck[:consumed]
        raise
    deck[:] = remaining
    return drawn


def draw_opening_cards(player: PlayerState, count: int) -> list[CardInstance]:
    """Deal opening cards without enter-hand effects or ordinary draw callbacks."""
    count = max(0, int(count or 0))
    native = try_opening_exchange(player, count, [])
    if native is not None:
        return native

    drawn = []
    for _ in range(count):
        if not player.deck and not recycle_discard_for_draw(player):
            break
        card = player.deck.pop(0)
        if _accept_opening_card(player, card):
            drawn.append(card)
    return drawn


def deal_opening_hands(engine: GameEngine, *, apply_opening_events: bool = True) -> None:
    if apply_opening_events:
        _apply_opening_events(engine, builtin=True)

    # Everyone starts with zero energy. Each seat recovers on its first turn.
    for player in engine.players:
        player.elixir = 0
    for seat in range(len(engine.players)):
        hand_size = DRAW_PER_TURN + (0 if seat == engine.first_player else 2)
        if str(engine.opening_event_picks[seat]) == '7':
            hand_size += 1
        engine._draw_opening_swap_cards(seat, hand_size)

    if apply_opening_events:
        # Custom events can act on cards already in the opening hand.
        _apply_opening_events(engine, builtin=False)


def enter_mulligan_or_start(engine: GameEngine) -> bool:
    if not engine.mulligan_enabled:
        return engine._finish_game_start()
    if _native_mulligan_type is None:
        engine.mulligan_picks = [None] * len(engine.players)
    else:
        state = _native_mulligan_type(len(engine.players))
        engine.__dict__.pop('mulligan_picks', None)
        engine._native_mulligan = state
    engine.phase = 'mulligan'
    engine.log_msg('调度阶段：可将任意手牌塞入抽牌堆，洗牌后抽取等量')
    return True


def public_mulligan_state(engine: GameEngine, for_player: int) -> dict | None:
    if not getattr(engine, 'mulligan_enabled', False):
        return None
    active = engine.phase == 'mulligan'
    picks = engine.__dict__.get('mulligan_picks')
    if picks is None:
        native = engine._native_mulligan
        if native is not None and type(for_player) is int:
            seat = for_player if 0 <= for_player < len(engine.players) else -1
            submitted, your_pick = native.view(seat)
            return {'active': active, 'submitted': submitted, 'your_pick': your_pick}
        picks = getattr(engine, 'mulligan_picks', None)
    picks = picks or []
    your_pick = picks[for_player] if 0 <= for_player < len(picks) else None
    return {
        'active': active,
        'submitted': [pick is not None for pick in picks],
        'your_pick': list(your_pick) if your_pick is not None else None,
    }


def submit_mulligan(engine: GameEngine, player_id: int, instance_ids=None) -> dict:
    """Collect one seat's selection and start the match after the last submission."""
    if engine.phase != 'mulligan':
        return {'success': False, 'error': '不在调度阶段'}
    if not engine._valid_player_id(player_id):
        return {'success': False, 'error': '无效玩家'}
    native = engine._native_mulligan
    if native is not None and type(player_id) is int:
        submitted = native.has_submitted(player_id)
    else:
        submitted = engine.mulligan_picks[player_id] is not None
    if submitted:
        return {'success': False, 'error': '已完成调度'}

    player = engine.players[player_id]
    picked: list[int] = []
    if instance_ids:
        seen_ids: set[int] = set()
        for raw_id in instance_ids:
            try:
                iid = int(raw_id)
            except (TypeError, ValueError):
                continue
            if iid in seen_ids or player.find_hand_card(iid) is None:
                continue
            seen_ids.add(iid)
            picked.append(iid)

    complete = native.record(player_id, picked) if native is not None and type(player_id) is int else None
    if complete is None:
        picks = engine.mulligan_picks
        picks[player_id] = picked
        if native is not None:
            # Older or custom states can hold card IDs beyond the native representation.
            engine.mulligan_picks = picks
        complete = all(pick is not None for pick in picks)
    if complete:
        engine._resolve_mulligans()
    return {'success': True, 'picked': picked, 'resolved': engine.phase != 'mulligan'}


def force_finish_mulligan(engine: GameEngine) -> bool:
    """Finish setup, treating each missing selection as empty."""
    if engine.phase != 'mulligan':
        return False
    native = engine._native_mulligan
    if native is not None:
        native.fill_unsubmitted()
    else:
        picks = engine.mulligan_picks
        for player_id in range(len(engine.players)):
            if picks[player_id] is None:
                picks[player_id] = []
    engine._resolve_mulligans()
    return True


def resolve_mulligans(engine: GameEngine) -> None:
    # Draw replacements before returning and shuffling, without enter-hand triggers.
    picks = engine.mulligan_picks
    if engine._native_mulligan is not None:
        engine.mulligan_picks = picks
    for player_id, pick in enumerate(picks):
        player = engine.players[player_id]
        stuffed = []
        for iid in pick or []:
            card = player.find_hand_card(iid)
            if card is None:
                continue
            player.hand.remove(card)
            stuffed.append(card)
        if not stuffed:
            continue
        drawn = try_opening_exchange(player, len(stuffed), stuffed)
        if drawn is None:
            drawn = engine._draw_opening_swap_cards(player_id, len(stuffed))
            for card in stuffed:
                player.deck.append(card)
        random.shuffle(player.deck)
        engine.log_msg(f"{engine.pn(player_id)}调度{len(stuffed)}张牌，重抽{len(drawn)}张")
    engine._finish_game_start()


def start_opening_turn(engine: GameEngine) -> None:
    first = engine.first_player
    if getattr(engine, 'v2_event_hooks', None):
        values = {'first_player': first, 'round': engine.round_num}
        engine._run_v2_event_hooks(
            'on_game_start',
            {
                'source_player': first,
                'target_player': first,
                'vars': values,
                'current_event': 'game_start',
                'current_action': {'player_id': first, **values},
            },
            None,
        )
    # A turn may pause for a choice before the action phase handler is reached.
    engine.phase = 'action'
    engine._start_player_turn(engine.first_player)
