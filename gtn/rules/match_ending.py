"""Terminal rules for duel and team engines."""

from __future__ import annotations

from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from game_engine import GameEngine
    from game_engine_2v2 import GameEngine2v2


def finish_deferred_card_deaths(engine: GameEngine, alive_before: list[bool] | None) -> None:
    """Let death cleanup finish its own damage and destroy hooks before checking victory."""
    engine._game_over_defer_depth += 1
    try:
        engine._finalize_deferred_card_deaths(alive_before)
    finally:
        engine._game_over_defer_depth = max(0, engine._game_over_defer_depth - 1)
    engine._check_game_over()


def _finish_match(engine: GameEngine, winner: int, *, team_mode: bool = False) -> None:
    engine.game_over = True
    if team_mode:
        engine.winning_team = winner
    engine.winner = winner
    engine.phase = 'game_over'
    engine._clear_turn_card_tracking()


def check_duel_game_over(engine: GameEngine) -> None:
    if engine._game_over_defer_depth > 0:
        return
    for player_id in range(2):
        if engine.players[player_id].health <= 0:
            engine._resolve_fatal_reactions(player_id)
    if engine.players[0].health <= 0 and engine.players[1].health <= 0:
        _finish_match(engine, -1)
        engine.log_msg("双方生命值同时归零！平局！")
        return
    if engine.game_over:
        return
    for player_id in range(2):
        if engine.players[player_id].health <= 0:
            _finish_match(engine, 1 - player_id)
            engine.log_msg(f"{engine.pn(player_id)}生命值归零！{engine.pn(engine.winner)}获胜！")
            return


def surrender_duel(engine: GameEngine, player_id: int) -> dict:
    if engine.game_over:
        return {'success': False, 'error': '游戏已结束'}
    _finish_match(engine, 1 - player_id)
    engine.log_msg(f"{engine.pn(player_id)}投降，{engine.pn(engine.winner)}获胜！")
    return {'success': True}


def check_team_game_over(engine: GameEngine2v2) -> None:
    if engine._game_over_defer_depth > 0:
        return
    for player_id in range(engine.num_players):
        if engine.players[player_id].health <= 0:
            engine._resolve_fatal_reactions(player_id)
    team0_alive = any(engine.players[player_id].health > 0 for player_id in engine.teams[0])
    team1_alive = any(engine.players[player_id].health > 0 for player_id in engine.teams[1])
    if not team0_alive and not team1_alive:
        _finish_match(engine, -1, team_mode=True)
        engine.log_msg("双方队伍全部阵亡！平局！")
        return
    if engine.game_over:
        return
    if not team0_alive or not team1_alive:
        winner = 1 if not team0_alive else 0
        _finish_match(engine, winner, team_mode=True)
        engine.log_msg(f"队伍{engine.teams[winner]}获胜！")


def surrender_team(engine: GameEngine2v2, player_id: int) -> dict:
    if engine.game_over:
        return {'success': False, 'error': '游戏已结束'}
    _finish_match(engine, 1 - engine.team_of(player_id), team_mode=True)
    engine.log_msg(f"{engine.pn(player_id)}投降，队伍{engine.teams[engine.winning_team]}获胜！")
    return {'success': True}
