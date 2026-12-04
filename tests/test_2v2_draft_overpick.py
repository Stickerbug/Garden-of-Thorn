# -*- coding: utf-8 -*-
"""2v2 选牌上限守卫（幽灵房根源）：2v2 draft_pick 曾缺目标数检查，
双击/重试的多余选牌越过 15 张上限（实测 16/15），开局校验拒绝、整局永久卡死。"""

import unittest
from unittest.mock import patch

from cards import CARD_DEFS, CardDef, CardInstance
from game_engine_2v2 import GameEngine2v2


class DraftOverPickTests(unittest.TestCase):
    def _draft_engine(self):
        engine = GameEngine2v2()
        engine.start_event_select_first()
        for seat, options in enumerate(engine.opening_event_options):
            self.assertTrue(engine.select_opening_event(seat, options[0]['id']))
        for seat in range(len(engine.players)):
            self.assertTrue(engine.start_draft_for_player(seat))
        return engine

    def test_overpick_is_rejected_at_target(self):
        engine = self._draft_engine()
        target = engine.draft_target_count(0)
        self.assertTrue(engine.draft_options[0], '应有可选牌')
        # 选满目标数（每轮选项会刷新，取当前第一项）
        for _ in range(target):
            current = [c.def_id for c in engine.draft_options[0]]
            self.assertTrue(current, '选项不应为空')
            result = engine.draft_pick(0, current[0])
            self.assertTrue(result.get('success'), result)
        self.assertEqual(len(engine.draft_picks[0]), target)
        # 超限选牌必须被拒绝（此前 2v2 缺这道守卫，出现 16/15）
        result = engine.draft_pick(0, engine.draft_options[0][0].def_id if engine.draft_options[0] else engine.draft_picks[0][0])
        self.assertFalse(result.get('success'))
        self.assertEqual(len(engine.draft_picks[0]), target)

        rerolls_before = engine.draft_rerolls[0]
        self.assertFalse(engine.draft_reroll(0)['success'])
        self.assertEqual(engine.draft_rerolls[0], rerolls_before)

    def test_overpick_does_not_block_pregame_start(self):
        """就算历史数据已经超限（16/15），开局校验应自愈裁掉而不是永久拒绝。"""
        engine = self._draft_engine()
        target = engine.draft_target_count(0)
        for seat in range(len(engine.players)):
            for _ in range(engine.draft_target_count(seat)):
                option = engine.draft_options[seat][0]
                self.assertTrue(engine.draft_pick(seat, option.def_id)['success'])
            if engine.opening_event_requires_sub_choice(seat):
                engine.opening_event_sub_choices[seat] = {}
            engine.player_ready[seat] = True
        engine.draft_picks[0].append(engine.draft_picks[0][0])

        valid, reason, details = engine.validate_pregame_ready()
        self.assertTrue(valid, (reason, details))
        self.assertEqual(len(engine.draft_picks[0]), target)

    def test_a_declared_first_offer_applies_to_its_type_only_once(self):
        engine = self._draft_engine()
        engine.draft_type_order[:2] = ['root', 'root']
        resource = {'id': 'lab:starter', 'card_type': 'root', 'first_draft_offer': True}
        with patch.dict(CARD_DEFS, {resource['id']: CardDef.from_resource(resource)}):
            ordinary = CardInstance('Leaf')
            starter = CardInstance(resource['id'])
            engine.draft_pool = [ordinary, starter]
            with patch('game_engine.generate_draft_options', return_value=[ordinary]):
                engine._generate_draft_options_for_player(0)
                self.assertEqual(engine.draft_options[0], [starter])
                self.assertTrue(engine.draft_pick(0, starter.def_id)['success'])
                self.assertEqual(engine.draft_options[0], [ordinary])


if __name__ == '__main__':
    unittest.main()
