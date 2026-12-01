# -*- coding: utf-8 -*-
"""出牌预测服务端模拟（simulate_card_play_prediction）冒烟与口径测试。

2026-09-29 通用方案：deepcopy 引擎真实打出，日志+状态 diff 取结构化结果。
"""
from copy import deepcopy
import gc
import os
import sys
import unittest
from unittest.mock import patch
from weakref import ref

sys.path.insert(0, os.path.join(os.path.dirname(__file__), '..'))

import app  # noqa: F401,E402  装载模组
from game_engine import CardInstance, GameEngine  # noqa: E402
from game_engine_2v2 import GameEngine2v2  # noqa: E402


def target_choice(player_id):
    return {'target_player': player_id, 'target_player_id': player_id, 'target_id': player_id}


class PlayPredictionSimTests(unittest.TestCase):
    def build_engine(self, engine_type=GameEngine):
        engine = engine_type()
        engine.phase = 'action'
        engine.current_player = 0
        for player in engine.players:
            player.health = 100
            player.elixir = 20
            player.magic = 20
            player.hand = []
        return engine

    def test_prediction_releases_its_copy_when_outcome_extraction_fails(self):
        engine = self.build_engine()
        card = CardInstance('Bone')
        engine.players[0].hand = [card]
        original_copy = GameEngine.__deepcopy__
        copies = []

        def remember_copy(source, memo):
            clone = original_copy(source, memo)
            copies.append(ref(clone))
            return clone

        def fail_outcome(*_args, **_kwargs):
            raise RuntimeError('synthetic failure')

        enabled = gc.isenabled()
        gc.disable()
        try:
            with patch.object(GameEngine, '__deepcopy__', remember_copy), patch.object(
                GameEngine, '_prediction_extract_outcome', fail_outcome,
            ):
                result = engine.simulate_card_play_prediction(0, card.instance_id, target_choice(1))
            self.assertEqual(result['error'], 'simulate-failed')
            self.assertEqual(len(copies), 1)
            self.assertIsNone(copies[0]())
        finally:
            if enabled:
                gc.enable()
        self.assertIs(engine.players[0]._draw_callback.__self__, engine)

    def test_cleanup_keeps_callbacks_from_other_owners_and_replacements(self):
        engine = self.build_engine()
        snapshot = deepcopy(engine)
        player = snapshot.players[0]
        self.assertIs(player._draw_callback.__self__, snapshot)
        foreign = engine._handle_draw_callback
        replacement = snapshot._handle_draw_callback
        player._draw_callback = foreign
        player._magic_gain_callback = replacement
        snapshot._release_prediction_player_callbacks()
        self.assertIs(player._draw_callback, foreign)
        self.assertIs(player._magic_gain_callback, replacement)
        self.assertIsNone(player._enter_hand_callback)
        self.assertIsNone(player._heal_callback)
        self.assertIs(engine.players[0]._draw_callback.__self__, engine)

    def test_team_response_prediction_releases_default_callback_cycles(self):
        engine = self.build_engine(GameEngine2v2)
        attack = CardInstance('Basic')
        bubble = CardInstance('Bubble')
        engine.players[0].hand = [attack]
        engine.players[2].hand = [bubble]
        self.assertTrue(engine.play_card(0, attack.instance_id, 2, target_choice(2))['needs_response'])
        original_copy = GameEngine.__deepcopy__
        copies = []

        def remember_copy(source, memo):
            clone = original_copy(source, memo)
            copies.append(ref(clone))
            return clone

        enabled = gc.isenabled()
        gc.disable()
        try:
            with patch.object(GameEngine, '__deepcopy__', remember_copy):
                reply = engine.build_response_damage_prediction(2, [bubble])
            self.assertIn(str(bubble.instance_id), reply['counters'])
            self.assertTrue(copies)
            self.assertTrue(all(snapshot() is None for snapshot in copies))
        finally:
            if enabled:
                gc.enable()
        self.assertIs(engine.players[2]._draw_callback.__self__, engine)

    def test_lethal_and_disguised_response_previews_release_their_outer_copy(self):
        original_copy = GameEngine.__deepcopy__
        for disguised, checking_eligibility in ((False, False), (False, True), (True, False)):
            with self.subTest(disguised=disguised, checking_eligibility=checking_eligibility):
                engine = self.build_engine()
                attack = CardInstance('Basic')
                counter = CardInstance('Bubble')
                engine.players[0].hand = [attack]
                engine.players[1].hand = [counter]
                if disguised:
                    attack.instance_flags.add('sewers:confusion')
                else:
                    engine.players[1].health = 1
                play = engine.play_card(0, attack.instance_id, target_choice(1))
                self.assertTrue(play['needs_response'])
                pending = engine.pending_response
                if checking_eligibility:
                    engine.pending_response = None
                    engine._pending_response_preview = pending
                callback = engine.players[1]._draw_callback
                outer_copies = []

                def remember_copy(source, memo):
                    clone = original_copy(source, memo)
                    if source is engine:
                        outer_copies.append(ref(clone))
                    return clone

                enabled = gc.isenabled()
                gc.disable()
                try:
                    with patch.object(GameEngine, '__deepcopy__', remember_copy):
                        if disguised:
                            result = engine.build_sewers_confusion_damage_prediction(
                                1, pending['card'], [counter],
                            )
                            self.assertIn(str(counter.instance_id), result['counters'])
                        else:
                            self.assertTrue(engine._pending_response_would_be_lethal_for(1))
                    self.assertEqual(len(outer_copies), 1)
                    self.assertIsNone(outer_copies[0]())
                finally:
                    if enabled:
                        gc.enable()
                self.assertIs(engine.pending_response, None if checking_eligibility else pending)
                if checking_eligibility:
                    self.assertIs(engine._pending_response_preview, pending)
                self.assertIs(engine.players[1]._draw_callback, callback)

    def test_basic_attack_prediction(self):
        engine = self.build_engine()
        bone = CardInstance('Bone')
        engine.players[0].hand = [bone]
        before_hp = engine.players[1].health
        pred = engine.simulate_card_play_prediction(0, bone.instance_id, target_choice(1))
        self.assertTrue(pred['ok'], pred)
        self.assertTrue(pred['played'], pred)
        self.assertEqual(pred['def_id'], bone.def_id)
        p1 = pred['players'].get('1', {})
        self.assertTrue(
            p1.get('damage_total', 0) > 0 or p1.get('poison', 0) > 0 or p1.get('fire', 0) > 0,
            pred,
        )
        # 预测不得改动真实引擎
        self.assertEqual(engine.players[1].health, before_hp)
        self.assertIn(bone.instance_id, [c.instance_id for c in engine.players[0].hand])
        self.assertIsNone(engine.pending_response)
        self.assertIsNone(engine.pending_choice)

    def test_prediction_repeat_is_stable(self):
        engine = self.build_engine()
        bone = CardInstance('Bone')
        engine.players[0].hand = [bone]
        a = engine.simulate_card_play_prediction(0, bone.instance_id, target_choice(1))
        b = engine.simulate_card_play_prediction(0, bone.instance_id, target_choice(1))
        self.assertEqual(a['players'], b['players'])
        self.assertEqual(a['players']['1']['damage_parts'], b['players']['1']['damage_parts'])

    def test_real_play_matches_prediction(self):
        """同状态下：先预测，再真实打出——伤害分段一致（跑同一套引擎）。"""
        engine = self.build_engine()
        bone = CardInstance('Bone')
        engine.players[0].hand = [bone]
        pred = engine.simulate_card_play_prediction(0, bone.instance_id, target_choice(1))
        log_start = len(engine.log)
        engine.play_card(0, bone.instance_id, target_choice(1))
        engine._prediction_drive_pending(0)
        real_parts = []
        for line in engine.log[log_start:]:
            parsed = engine._parse_damage_taken_log(line)
            if parsed and parsed.get('target') == engine.pn(1):
                real_parts.extend(int(v) for v in parsed.get('parts', []) if int(v) > 0)
        self.assertEqual(pred['players'].get('1', {}).get('damage_parts', []), real_parts)

    def test_self_effect_resource_prediction(self):
        """资源类：预测与真实出牌的资源变化一致（跑同一套引擎）。"""
        for card_id, target in (('Coffee', 0), ('ManaOrb', 1)):
            engine = self.build_engine()
            card = CardInstance(card_id)
            engine.players[0].hand = [card]
            pred = engine.simulate_card_play_prediction(0, card.instance_id, target_choice(target))
            self.assertTrue(pred['ok'], pred)
            before = (engine.players[0].elixir, engine.players[0].magic,
                      engine.players[1].elixir, engine.players[1].magic)
            engine.play_card(0, card.instance_id, target_choice(target))
            engine._prediction_drive_pending(0)
            after = (engine.players[0].elixir, engine.players[0].magic,
                     engine.players[1].elixir, engine.players[1].magic)
            real = {0: {'elixir': after[0] - before[0], 'magic': after[1] - before[1]},
                    1: {'elixir': after[2] - before[2], 'magic': after[3] - before[3]}}
            # 预测对 p0 补回了卡费（Coffee 0费/ManaOrb 1E），对拍时给真实值也补回
            pred0 = pred['players'].get('0', {})
            self.assertEqual(pred0.get('elixir', 0), real[0]['elixir'] + (1 if card_id == 'ManaOrb' else 0), card_id)
            self.assertEqual(pred0.get('magic', 0), real[0]['magic'], card_id)
            pred1 = pred['players'].get('1', {})
            self.assertEqual(pred1.get('elixir', 0), real[1]['elixir'], card_id)
            self.assertEqual(pred1.get('magic', 0), real[1]['magic'], card_id)

    def test_outcome_routes_only_new_damage_with_duplicate_display_names(self):
        engine = GameEngine2v2()
        engine.player_names = ['同名', '左侧', '同名', '右侧']
        before = engine._prediction_outcome_snapshot()
        names = engine._prediction_name_map()
        engine.log = [
            '同名受到99D（H=0）',
            '同名受到2D×2（H=96）',
            '左侧受到3D（H=97）',
            '同名受到5D（H=91）',
        ]

        self.assertEqual(engine._prediction_damage_parts_from_log(1, 0), [2, 2, 5])
        outcome = engine._prediction_extract_outcome(1, before, names)['players']
        self.assertEqual(outcome['0']['damage_parts'], [])
        self.assertEqual(outcome['1']['damage_parts'], [3])
        self.assertEqual(outcome['2']['damage_parts'], [2, 2, 5])
        self.assertEqual(outcome['3']['damage_parts'], [])

    def test_outcome_keeps_damage_collected_before_malformed_part(self):
        engine = self.build_engine()
        before = engine._prediction_outcome_snapshot()
        names = engine._prediction_name_map()
        name = engine.pn(1)
        engine.log = ['first', 'partly invalid', 'never parsed']
        parsed = [
            {'target': name, 'parts': [1, 0, -4]},
            {'target': name, 'parts': ['2', 'invalid', 99]},
            {'target': name, 'parts': [100]},
        ]
        with patch.object(engine, '_parse_damage_taken_log', side_effect=parsed) as parse:
            outcome = engine._prediction_extract_outcome(0, before, names)['players']
            self.assertEqual(outcome['1']['damage_parts'], [1, 2])
            self.assertEqual(outcome['1']['damage_total'], 3)
            self.assertEqual(parse.call_count, 2)

        with patch.object(engine, '_parse_damage_taken_log', side_effect=parsed) as parse:
            with self.assertRaises(ValueError):
                engine._prediction_damage_parts_from_log(0, 1)
            self.assertEqual(parse.call_count, 2)

    def test_card_not_in_hand(self):
        engine = self.build_engine()
        pred = engine.simulate_card_play_prediction(0, 999999, None)
        self.assertTrue((not pred['ok']) or pred.get('error') == 'card-not-in-hand', pred)

    def test_sim_with_response_window_pacing(self):
        """response_pacing 房间：预测里 2s 强制窗被驱动到结算，不悬挂。"""
        engine = self.build_engine()
        engine.response_pacing = True
        bone = CardInstance('Bone')
        engine.players[0].hand = [bone]
        pred = engine.simulate_card_play_prediction(0, bone.instance_id, target_choice(1))
        self.assertTrue(pred['ok'], pred)
        self.assertTrue(pred['played'], pred)
        p1 = pred['players'].get('1', {})
        self.assertGreater(p1.get('damage_total', 0), 0, pred)


if __name__ == '__main__':
    unittest.main(verbosity=2)
