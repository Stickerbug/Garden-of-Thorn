import pathlib
import unittest
from types import SimpleNamespace

from cards import CardInstance
from game_engine import GameEngine, PlayerState
from game_engine_2v2 import GameEngine2v2
from gtn.application import room_disconnect


ROOT = pathlib.Path(__file__).resolve().parents[1]
GAME_JS = (ROOT / 'static' / 'js' / 'game.js').read_text(encoding='utf-8')


def source_between(source, start, end):
    start_index = source.index(start)
    end_index = source.index(end, start_index)
    return source[start_index:end_index]


class SameNamePenaltyLifecycleTests(unittest.TestCase):
    @staticmethod
    def _prime_1v1():
        engine = GameEngine()
        engine.phase = 'action'
        engine.round_num = 2
        engine.first_player = 0
        engine.current_player = 0
        for player in engine.players:
            player.health = 100
            player.deck = []
            player.hand = []
            player.discard = []
            player.exile = []
        return engine

    @staticmethod
    def _set_turn_cards(engine, player_id, count=2, instance_ids=None):
        player = engine.players[player_id]
        player.cards_played_this_turn = {'vanilla:basic': count}
        player.cards_played_this_turn_instance_ids = list(instance_ids or [101, 102])

    def test_end_turn_clears_penalty_after_cogwheel_returns_cards(self):
        engine = self._prime_1v1()
        player = engine.players[0]
        played_card = CardInstance('Basic')
        player.discard.append(played_card)
        self._set_turn_cards(engine, 0, 1, [played_card.instance_id])
        # Round 41 / 批次 AE-5：齿轮的开关与排除实例改成卡数据写的玩家变量
        # （``player_var_change`` → ``custom_vars``），直调测试同步走真实数据路径。
        player.custom_vars['cogwheel_active'] = True

        engine._end_player_turn(0)

        self.assertIn(played_card, player.hand)
        self.assertIn('symbiosis', played_card.instance_flags)
        self.assertEqual(player.cards_played_this_turn, {})
        self.assertEqual(player.cards_played_this_turn_instance_ids, [])

    def test_game_over_clears_penalty_for_every_player(self):
        engine = self._prime_1v1()
        self._set_turn_cards(engine, 0)
        self._set_turn_cards(engine, 1)
        engine.players[0].health = 0

        engine._check_game_over()

        self.assertTrue(engine.game_over)
        for player in engine.players:
            self.assertEqual(player.cards_played_this_turn, {})
            self.assertEqual(player.cards_played_this_turn_instance_ids, [])

    def test_2v2_death_clears_only_the_dead_players_penalty(self):
        engine = GameEngine2v2()
        self._set_turn_cards(engine, 0)
        self._set_turn_cards(engine, 1)
        engine.players[0].health = 0

        engine._on_player_death(0)

        self.assertFalse(engine.game_over)
        self.assertEqual(engine.players[0].cards_played_this_turn, {})
        self.assertEqual(engine.players[0].cards_played_this_turn_instance_ids, [])
        self.assertEqual(engine.players[1].cards_played_this_turn, {'vanilla:basic': 2})
        self.assertEqual(engine.players[1].cards_played_this_turn_instance_ids, [101, 102])

    def test_rematch_draw_phase_ignores_previous_match_penalty(self):
        section = source_between(
            GAME_JS,
            'const LIVE_CARD_COST_PHASES',
            'function getOwnBlindLevel(',
        )
        self.assertIn("new Set(['action', 'response', 'choice'])", section)
        self.assertNotIn("'draw'", section)
        self.assertIn('!gameState.game_over', section)
        self.assertIn('ownerId != null', section)
        self.assertIn('ownerId === currentPlayerId', section)

    def test_play_counts_use_the_declared_card_identity(self):
        engine = self._prime_1v1()
        player = engine.players[0]
        player.elixir = 10
        first, second = CardInstance('Basic'), CardInstance('Basic')
        player.hand = [first, second]
        for card in (first, second):
            result = engine.play_card(0, card.instance_id, {'target_player_id': 1})
            self.assertTrue(result['success'], result)
        self.assertEqual(player.cards_played_this_turn, {'vanilla:basic': 2})
        self.assertEqual(player.elixir, 7)

    def test_loaded_turn_merges_old_play_counts_by_resource_id(self):
        engine = self._prime_1v1()
        state = engine.players[0].to_dict()
        state['cards_played_this_turn'] = {'Basic': 2, 'vanilla:basic': 1}

        engine.players[0] = PlayerState.from_dict(state)

        self.assertEqual(engine.players[0].cards_played_this_turn, {'vanilla:basic': 3})
        self.assertEqual(engine._get_extra_e_for_card(0, CardInstance('Basic')), 3)

    def test_forced_server_end_paths_clear_penalty(self):
        for mode, build_engine in (('1v1', self._prime_1v1), ('2v2', GameEngine2v2)):
            for outcome in ('draw', 'health', 'forfeit'):
                with self.subTest(mode=mode, outcome=outcome):
                    engine = build_engine()
                    room = SimpleNamespace(engine=engine, mode=mode)
                    for player_id, player in enumerate(engine.players):
                        player.health = 100
                        self._set_turn_cards(engine, player_id)
                    if outcome == 'forfeit':
                        ended = room_disconnect._finish_room_by_forfeit(room, 0, 'Player One')
                    else:
                        if outcome == 'health':
                            engine.players[-1].health += 10
                        ended = room_disconnect._finish_room_by_health_tiebreak(room)
                    self.assertTrue(ended)
                    self.assertTrue(engine.game_over)
                    self.assertEqual(engine.phase, 'game_over')
                    self.assertEqual(engine.winner, -1 if outcome == 'draw' else 1)
                    if mode == '2v2':
                        self.assertEqual(engine.winning_team, engine.winner)
                    for player in engine.players:
                        self.assertEqual(player.cards_played_this_turn, {})
                        self.assertEqual(player.cards_played_this_turn_instance_ids, [])


if __name__ == '__main__':
    unittest.main()
