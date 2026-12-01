"""Opening rules shared by duel and team matches."""

from __future__ import annotations

import random
from typing import TYPE_CHECKING

from cards import DRAW_PER_TURN

if TYPE_CHECKING:
    from game_engine import GameEngine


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


def _apply_opening_events(engine: GameEngine, *, builtin: bool) -> None:
    if getattr(engine, '_ordered_skip_opening_events', False):
        return
    for seat in range(len(engine.players)):
        if engine._is_builtin_opening_event(engine.opening_event_picks[seat]) == builtin:
            engine._apply_opening_event(seat)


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
    engine.mulligan_picks = [None] * len(engine.players)
    engine.phase = 'mulligan'
    engine.log_msg('调度阶段：可将任意手牌塞入抽牌堆，洗牌后抽取等量')
    return True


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
