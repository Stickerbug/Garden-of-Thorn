# -*- coding: utf-8 -*-
"""多人对战先手开局资源与「先手压制」（2026-10-27 改版）：

- 取消初始能量（0E），第1回合抽牌阶段在开局结算（不触发抽取效果），
  调度紧随其后；回复在各自第1回合开始时结算。
- 默认先手：起手 3 张牌、第1回合回复 5-2=3E；后手：起手 5 张牌（3+2）、第1回合回复 5E。
- 先手压制：尽可能获得先手（选择者中随机一人，双选也生效），
  选择者起手多 1 张牌、第1回合回复 +4E。
"""

import unittest
from unittest.mock import patch

from cards import (
    FIRST_PLAYER_ELIXIR,
    FIRST_PLAYER_HAND_SIZE,
    INITIAL_ELIXIR,
    INITIAL_HAND_SIZE,
)
from game_engine import GameEngine
from game_engine_2v2 import GameEngine2v2
from gtn.rules.match_opening import roll_opening_pressure_player


def _start_engine(opening=(1, 1), *, engine=None, mulligan=False):
    if engine is None:
        engine = GameEngine()
    engine.phase = 'draft'
    for player_id in range(len(engine.players)):
        engine.opening_event_picks[player_id] = opening[player_id]
        engine.player_draft_started[player_id] = True
        engine.opening_event_sub_choices[player_id] = None
        first_allowed = engine.fated_draw_pool_defs()[0]
        engine.draft_picks[player_id] = [first_allowed] * engine.draft_target_count(player_id)
        engine.player_ready[player_id] = True
    engine.start_game(skip_pregame_validation=True, mulligan=mulligan)
    return engine


class FirstPlayerOpeningTests(unittest.TestCase):
    def test_constants(self):
        self.assertEqual(FIRST_PLAYER_HAND_SIZE, 3)
        self.assertEqual(FIRST_PLAYER_ELIXIR, 3)
        self.assertEqual(INITIAL_HAND_SIZE, 5)
        self.assertEqual(INITIAL_ELIXIR, 5)

    def test_default_first_player_gets_3_cards_3e(self):
        engine = _start_engine(opening=(1, 1))
        first = engine.players[engine.first_player]
        second = engine.players[1 - engine.first_player]
        # 2026-10-27：先手回复已在开局回合结算（5-2=3）；后手0E，待其回合回复。
        self.assertEqual(len(first.hand), 3)
        self.assertEqual(first.elixir, 3)
        self.assertEqual(len(second.hand), 5)
        self.assertEqual(second.elixir, 0)
        engine.end_turn(engine.first_player)
        self.assertEqual(second.elixir, 5)

    def test_opening_pressure_single_picker(self):
        engine = _start_engine(opening=(7, 1))
        first = engine.players[engine.first_player]
        self.assertEqual(engine.opening_event_picks[engine.first_player], 7)
        # 2026-10-27：+1张在起手；+4E并入第1回合回复（先手5-2+4=7）。
        self.assertEqual(len(first.hand), 4)
        self.assertEqual(first.elixir, 7)

    def test_opening_pressure_both_pick_still_applies_randomly(self):
        # 双选不再互相抵消：随机一人获得先手；增益与先手解耦——两个选择者
        # 都拿 +1 张 +4E（2026-10-11 调整：不论先手后手）。
        engine = _start_engine(opening=(7, 7))
        first = engine.players[engine.first_player]
        second = engine.players[1 - engine.first_player]
        self.assertEqual(engine.opening_event_picks[engine.first_player], 7)
        self.assertEqual(len(first.hand), 4)
        self.assertEqual(first.elixir, 7)
        self.assertEqual(len(second.hand), 6)   # 5+1
        # 2026-10-27：后手0E起步；+4E并入其第1回合回复（5+4=9）。
        self.assertEqual(second.elixir, 0)
        engine.end_turn(engine.first_player)
        self.assertEqual(second.elixir, 9)

    def test_opening_pressure_buff_only_for_pickers(self):
        # 只有对手选压制：对手得先手+增益；未选择者按普通后手结算（5张5E）。
        engine = _start_engine(opening=(1, 7))
        first = engine.players[engine.first_player]
        second = engine.players[1 - engine.first_player]
        self.assertEqual(engine.first_player, 1)
        self.assertEqual(len(first.hand), 4)
        self.assertEqual(first.elixir, 7)
        self.assertEqual(len(second.hand), 5)   # 普通后手 5 张
        # 2026-10-27：后手0E起步，其回合回复5E。
        self.assertEqual(second.elixir, 0)
        engine.end_turn(engine.first_player)
        self.assertEqual(second.elixir, 5)


class OpeningPressure2v2Tests(unittest.TestCase):
    def test_team_recovery_follows_each_seats_first_turn_after_mulligan(self):
        engine = GameEngine2v2()
        engine.v2_event_hooks = [
            {'hook': 'after_draw', 'steps': [{'op': 'log', 'message': 'after draw probe'}]},
            {'hook': 'on_game_start', 'steps': [{'op': 'log', 'message': 'game start probe'}]},
        ]
        _start_engine((7, 7, 1, 1), engine=engine, mulligan=True)
        self.assertEqual(engine.phase, 'mulligan')
        self.assertIn(engine.first_player, (0, 1))
        self.assertEqual(sum('【先手压制】' in line for line in engine.log), 2)
        self.assertEqual([player.elixir for player in engine.players], [0, 0, 0, 0])
        for seat, player in enumerate(engine.players):
            self.assertEqual(len(player.hand), (3 if seat == engine.first_player else 5) + (seat in (0, 1)))

        first = engine.players[engine.first_player]
        swapped_card = first.hand[0]
        replacement = first.deck[0]
        for seat in range(len(engine.players)):
            selection = [swapped_card.instance_id] if seat == engine.first_player else []
            self.assertTrue(engine.submit_mulligan(seat, selection)['success'])
        self.assertEqual(engine.phase, 'action')
        self.assertIn(replacement, first.hand)
        self.assertIn(swapped_card, first.deck)
        self.assertNotIn('after draw probe', engine.log)
        self.assertEqual(engine.log.count('game start probe'), 1)
        self.assertEqual([p.match_start_snapshot['elixir'] for p in engine.players], [0, 0, 0, 0])
        for player in engine.players:
            self.assertEqual(player.blood_shield, player.max_health * 3 // 4)

        started = set()
        for seat in engine.turn_order:
            self.assertEqual(engine.current_player, seat)
            started.add(seat)
            for player_id, player in enumerate(engine.players):
                expected = (3 if player_id == engine.first_player else 5) + (4 if player_id in (0, 1) else 0)
                self.assertEqual(player.elixir, expected if player_id in started else 0)
            if len(started) < len(engine.players):
                self.assertTrue(engine.end_turn(seat)['success'])

    def test_custom_opening_event_sees_initial_hand_in_both_modes(self):
        for engine_type in (GameEngine, GameEngine2v2):
            with self.subTest(engine=engine_type.__name__):
                engine = engine_type()
                event_id = 'test:opening_hand_observer'
                steps = [
                    {'op': 'player_var_change', 'mode': 'set', 'name': 'opening_hand_seen',
                     'value': {'op': 'zone_count', 'zone': 'hand', 'target': 'self'}},
                    {'op': 'resource_op', 'resource': 'e', 'delta': 2, 'target': 'self'},
                ]
                engine.v2_opening_event_defs = {event_id: {'id': event_id, 'events': {'on_apply': {'steps': steps}}}}
                opening = [7, event_id] + [1] * (len(engine.players) - 2)

                _start_engine(opening, engine=engine, mulligan=True)

                self.assertEqual(engine.players[1].custom_vars.get('opening_hand_seen'), 5)
                self.assertEqual(engine.players[1].elixir, 2)

    def test_no_pressure_pickers_leaves_first_seat_open(self):
        engine = GameEngine2v2()
        engine.opening_event_picks = [1, 1, 1, 1]
        self.assertIsNone(roll_opening_pressure_player(engine))

    def test_first_seat_is_rolled_among_all_pressure_pickers(self):
        engine = GameEngine2v2()
        engine.opening_event_picks = [7, 1, 7, 7]
        with patch('gtn.rules.match_opening.random.choice', return_value=3) as choose:
            self.assertEqual(roll_opening_pressure_player(engine), 3)
        choose.assert_called_once_with([0, 2, 3])


if __name__ == '__main__':
    unittest.main()
