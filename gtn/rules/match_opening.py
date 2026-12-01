"""Opening rules shared by duel and team matches."""

from __future__ import annotations

import random
from collections.abc import Sequence
from typing import TYPE_CHECKING

from cards import (
    BASE_MAX_HEALTH, DRAW_PER_TURN, INITIAL_ELIXIR, INITIAL_HEALTH, INITIAL_MAGIC, SECOND_PLAYER_HEALTH,
    CardInstance, create_deck_from_draft,
)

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
