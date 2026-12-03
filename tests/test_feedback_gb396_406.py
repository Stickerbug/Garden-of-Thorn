# -*- coding: utf-8 -*-
"""反馈批次 GB-396~406 的回归测试（2026-10-07）。

GB-397 魔法玻璃/更快是起手基础卡，不应出现在战斗奖励池（rarity→primary）。
GB-398/399/405 糖棍花瓣继承整套打出效果（变形+旋转），每次触发都把全场
  花瓣耐久重置回 2 再旋转——花瓣链的 depth 又不增长，形成无限递归
  （RecursionError→"故事模式暂不可用"/结束回合请求挂死）。
GB-401/403 bloom/root 型 wide 卡（氰化物药丸/铀）默认 target=self，目标
  解析先看 target 再看 wide，效果全落到玩家自己身上。
GB-402 泡泡炸弹的 next_turn_shield 在回合边界先入账再清盾，等于白给。
GB-404 魔法相对论随机目标却要求手动选目标（thorn 默认 target=enemy）。
GB-400 蓄势待发（导弹）自动打出只在房间路径接线，单人对局从不触发。
"""

import threading
import unittest
from types import SimpleNamespace
from unittest.mock import Mock, call

from gtn.content.story.story_content import STORY_CARDS, story_reward_card_ids
from gtn.rules.story_engine import (
    _card_values,
    _new_card,
    _start_combat,
    apply_story_action,
)
from gtn.rules.story_mode import build_initial_story_state


def _orbiter_combat(seed):
    state = build_initial_story_state(seed, 'orbiter')
    events = []
    _start_combat(state, {'type': 'combat'}, seed, events)
    state['combat']['elixir'] = 30
    for enemy in state['combat']['enemies']:
        enemy['health'] = 500
    return state


def _play(state, card_id, seed, payload=None):
    card = _new_card(state, card_id, False)
    state['combat']['hand'].append(card)
    play_payload = {'card_instance_id': card['instance_id'], **(payload or {})}
    if (not payload or 'target_id' not in play_payload) and state['combat']['enemies']:
        play_payload.setdefault('target_id', state['combat']['enemies'][0]['id'])
    return apply_story_action(state, 'play_card', play_payload, seed)


class Gb397StarterRarityTests(unittest.TestCase):
    def test_orbit_starters_excluded_from_rewards(self):
        self.assertEqual(STORY_CARDS['orbit_glass']['rarity'], 'primary')
        self.assertEqual(STORY_CARDS['faster']['rarity'], 'primary')
        pool = story_reward_card_ids('orbiter')
        self.assertNotIn('orbit_glass', pool)
        self.assertNotIn('faster', pool)


class Gb399CandyStickTests(unittest.TestCase):
    def test_candy_stick_play_terminates_and_petals_do_not_retransform(self):
        result = {}

        def run():
            state = _orbiter_combat('gb399')
            state, _ = _play(state, 'web', 'gb399')
            state, _ = _play(state, 'web', 'gb399')
            state, _ = _play(state, 'candy_stick', 'gb399')
            result['petals'] = [
                (p['def_id'], p['durability'])
                for p in state['combat']['orbit']['petals']
            ]
            result['effects'] = [
                [e.get('type') for e in p['effects']]
                for p in state['combat']['orbit']['petals']
            ]

        worker = threading.Thread(target=run, daemon=True)
        worker.start()
        worker.join(timeout=20)
        self.assertFalse(worker.is_alive(), '糖棍打出后引擎未终止（无限旋转回归）')
        # 2026-10-26 改版：花瓣携带旋转+随机伤害；变形只在打出时结算（花瓣不带），
        # 耐久不再被变形重置，链式旋转靠耐久消耗自然终止。
        for effect_types in result['effects']:
            self.assertNotIn('orbit_transform_all', effect_types)

    def test_candy_stick_petal_triggers_rotation_and_damage(self):
        # 2026-10-26 改版：花瓣被转到时「旋转一次轨道+随机伤害」。
        values = _card_values(_new_card(_orbiter_combat('gb399b'), 'candy_stick', False))
        self.assertEqual(
            [e.get('type') for e in values['orbit_effects']],
            ['rotate_orbit', 'random_damage'],
        )

    def test_lentil_rotate_into_candy_stick_petals_terminates(self):
        result = {}

        def run():
            state = _orbiter_combat('gb398')
            state, _ = _play(state, 'web', 'gb398')
            state, _ = _play(state, 'web', 'gb398')
            state, _ = _play(state, 'candy_stick', 'gb398')
            state, _ = _play(state, 'lentil', 'gb398')
            pending = state['combat'].get('pending_card_choice')
            result['kind'] = pending and pending.get('kind')
            state, _ = apply_story_action(
                state, 'resolve_card_choice',
                {'selected_petal_id': pending['petals'][0]['petal_id']},
                'gb398',
            )
            state, _ = apply_story_action(state, 'end_turn', {}, 'gb398')
            result['turn'] = state['combat']['turn']

        worker = threading.Thread(target=run, daemon=True)
        worker.start()
        worker.join(timeout=20)
        self.assertFalse(worker.is_alive(), '小扁豆旋转糖棍花瓣后引擎未终止')
        self.assertEqual(result['kind'], 'orbit_petal')
        self.assertEqual(result['turn'], 'player')


class Gb401WideSelfCardsTests(unittest.TestCase):
    def test_cyanide_pill_applies_stagnation_to_all_enemies(self):
        state = _orbiter_combat('gb401')
        state, _ = _play(state, 'cyanide_pill', 'gb401')
        enemies = state['combat']['enemies']
        self.assertTrue(enemies)
        for enemy in enemies:
            self.assertEqual(int(enemy.get('stagnation') or 0), 99)
        self.assertNotIn('stagnation', state['combat'])

    def test_uranium_applies_statuses_to_all_enemies(self):
        state = _orbiter_combat('gb403')
        state, _ = _play(state, 'uranium', 'gb403')
        enemies = state['combat']['enemies']
        self.assertTrue(enemies)
        for enemy in enemies:
            self.assertEqual(int(enemy.get('weak') or 0), 1)
            self.assertEqual(int(enemy.get('vulnerable') or 0), 1)
        self.assertEqual(int(state['combat'].get('weak') or 0), 0)
        self.assertEqual(int(state['combat'].get('vulnerable') or 0), 0)


class Gb402BubbleBombTests(unittest.TestCase):
    def test_delayed_shield_survives_turn_boundary(self):
        state = _orbiter_combat('gb402')
        state, _ = _play(state, 'bubble_bomb', 'gb402')
        self.assertEqual(int(state['combat'].get('next_turn_shield') or 0), 7)
        state['combat']['shield'] = 0
        state, _ = apply_story_action(state, 'end_turn', {}, 'gb402')
        self.assertEqual(int(state['combat'].get('shield') or 0), 7)


class Gb404MagicRelativityTests(unittest.TestCase):
    def test_relativity_targets_chosen_enemy(self):
        """表15 红标：魔法相对论从随机目标改为对目标（玩家选定敌人）。"""
        state = _orbiter_combat('gb404')
        values = _card_values(_new_card(state, 'magic_relativity', False))
        self.assertEqual(values.get('target'), 'enemy')
        health_before = sum(
            int(e.get('health') or 0) for e in state['combat']['enemies']
        )
        state, _ = _play(state, 'magic_relativity', 'gb404', payload={})
        health_after = sum(
            int(e.get('health') or 0) for e in state['combat']['enemies']
        )
        self.assertEqual(health_before - health_after, 20)


class Gb400StandReadySoloTests(unittest.TestCase):
    def _missile_response(self, elixir, counter_names):
        import app  # noqa: F401  装载模组 CARD_DEFS（garden:missile）
        from game_engine import CardInstance, GameEngine

        engine = GameEngine()
        engine.phase = 'action'
        engine.current_player = 0
        for player in engine.players:
            player.health = 100
            player.max_health = 100
            player.elixir = 20
            player.magic = 20
            player.hand = []
            player.deck = []
            player.discard = []
        responder = engine.players[1]
        responder.elixir = elixir
        responder.hand = [CardInstance(name) for name in counter_names]
        attack = CardInstance('Light')
        engine.players[0].hand = [attack]
        engine.play_card(0, attack.instance_id, {'target_player': 1, 'target_player_id': 1, 'target_id': 1})
        self.assertIsNotNone(getattr(engine, 'pending_response', None))
        return engine

    def test_solo_engine_fires_stand_ready_missile(self):
        import app

        engine = self._missile_response(20, ['Missile'])
        fired = app._fire_stand_ready_counters_for_engine(engine, mode='1v1')
        self.assertTrue(fired)
        self.assertIsNone(getattr(engine, 'pending_response', None))
        self.assertFalse(engine.players[1].hand, '导弹应已自动打出')

    def test_unpayable_missile_leaves_the_payable_counter_window_open(self):
        import app

        engine = self._missile_response(1, ['Missile', 'Dung'])
        missile, dung = engine.players[1].hand
        self.assertFalse(app._fire_stand_ready_counters_for_engine(engine))
        self.assertIsNotNone(engine.pending_response)
        self.assertTrue(engine.handle_response(1, dung.instance_id)['success'])
        self.assertIsNone(engine.pending_response)
        self.assertEqual(engine.players[1].hand, [missile])

    def test_one_vs_one_autofire_stops_at_first_candidate(self):
        import app

        played = app.CardInstance('Basic').to_dict()
        cards = [app.CardInstance(card_id) for card_id in ('Basic', 'Missile', 'Missile')]
        engine = SimpleNamespace(
            pending_response={'player_id': 0, 'card': played},
            get_counter_cards=Mock(return_value=cards),
            _can_pay_counter_card=Mock(return_value=True),
            handle_response=Mock(return_value={'success': False}),
        )

        self.assertFalse(app._fire_stand_ready_counters_for_engine(engine))
        engine.get_counter_cards.assert_called_once_with(1, 'thorn')
        engine.handle_response.assert_called_once_with(1, cards[1].instance_id)

        engine.get_counter_cards.reset_mock()
        self.assertEqual(app.collect_response_counter_cards(engine, 1, played), cards)
        self.assertEqual(engine.get_counter_cards.call_args_list, [
            call(1, 'thorn'), call(1, 'targeted'), call(1, 'any'),
        ])

    def test_two_vs_two_autofire_respects_window_order_and_payment(self):
        import app

        unpayable = app.CardInstance('Missile')
        ready = app.CardInstance('Missile')
        hand_lookup = Mock(side_effect=[unpayable, ready])
        engine = SimpleNamespace(
            players=[None, None, SimpleNamespace(find_hand_card=hand_lookup), None],
            pending_response={
                'counter_cards': [
                    {'def_id': 'Missile', 'responder_id': seat, 'instance_id': card.instance_id}
                    for seat, card in ((-1, ready), (2, unpayable), (2, ready), (2, unpayable))
                ],
            },
            _can_pay_counter_card=Mock(side_effect=[False, True]),
            handle_response=Mock(return_value={'success': False}),
        )

        self.assertFalse(app._fire_stand_ready_counters_for_engine(engine, mode='2v2'))
        self.assertEqual(hand_lookup.call_args_list, [call(unpayable.instance_id), call(ready.instance_id)])
        self.assertEqual(engine._can_pay_counter_card.call_args_list, [call(2, unpayable), call(2, ready)])
        engine.handle_response.assert_called_once_with(2, ready.instance_id)


if __name__ == '__main__':
    unittest.main()
