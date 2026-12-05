import json
import shutil
import subprocess
import tempfile
import unittest
import zipfile
from dataclasses import replace
from pathlib import Path
from unittest.mock import patch

from cards import CARD_DEFS, CardDef, CardInstance
from game_engine import EquipmentInstance, GameEngine, PlayerState
from game_engine_2v2 import GameEngine2v2
from mod_loader import load_mod


ROOT = Path(__file__).resolve().parents[1]


class TurnBoundarySettlementTests(unittest.TestCase):
    def _prime_1v1(self):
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
        return engine

    def _resolve_forced_wait(self, engine, result):
        self.assertTrue(result.get('success'), result)
        self.assertTrue(result.get('needs_response'), result)
        pending = engine.pending_response
        self.assertIsNotNone(pending)
        self.assertTrue(pending.get('forced_wait'), pending)
        resolved = engine.resolve_forced_response()
        self.assertTrue(resolved.get('success'), resolved)
        self.assertIsNone(engine.pending_response)

    def test_turn_start_draw_and_recovery_follow_duel_order(self):
        for engine_type in (GameEngine, GameEngine2v2):
            for foresight in (False, True):
                with self.subTest(engine=engine_type.__name__, foresight=foresight):
                    engine = engine_type()
                    engine.round_num = 2
                    engine.phase = 'draw'
                    player = engine.players[0]
                    player.elixir = 0
                    player.fire = 2
                    player.overload = 1
                    player.foresight = int(foresight)
                    player.custom_vars['formal_logic_draw_reduction'] = 1
                    player.hand = [CardInstance('Basic')]
                    player.deck = [CardInstance('Bone') for _ in range(5)]
                    engine.v2_event_hooks = [{'hook': 'before_draw', 'steps': [
                        {'op': 'log', 'message': 'turn start draw hook'},
                    ]}]
                    engine._register_timed_effect(0, 0, 'target_turn_start_after_draw', 1, [
                        {'op': 'log', 'message': 'after draw schedule'},
                    ])

                    engine._start_player_turn(0)
                    if foresight:
                        self.assertEqual(engine.pending_choice['choice_type'], 'foresight_replace')
                        self.assertTrue(engine.resolve_choice(0, {'selected_instance_ids': []})['success'])

                    self.assertEqual(len(player.hand), 3)
                    self.assertNotIn('formal_logic_draw_reduction', player.custom_vars)
                    self.assertEqual(engine.log.count('turn start draw hook'), 1)
                    self.assertEqual(engine.log.count('after draw schedule'), 1)
                    self.assertLess(engine.log.index('turn start draw hook'), engine.log.index('after draw schedule'))
                    self.assertEqual((player.elixir, player.overload), (4, 0))
                    fire = next(i for i, line in enumerate(engine.log) if '受到2点灼烧伤害' in line)
                    recovery = next(i for i, line in enumerate(engine.log) if '回复5E' in line)
                    self.assertLess(fire, recovery)
                    self.assertEqual(engine.phase, 'action')

    def test_first_turn_resolves_post_draw_timer_without_drawing(self):
        for engine_type in (GameEngine, GameEngine2v2):
            with self.subTest(engine=engine_type.__name__):
                engine = engine_type()
                engine.round_num = 1
                player = engine.players[0]
                player.deck = [CardInstance('Bone')]
                engine._register_timed_effect(0, 0, 'target_turn_start_after_draw', 1, [
                    {'op': 'player_var_change', 'mode': 'add', 'target': 'event_target',
                     'name': 'first_turn_post_draw', 'value': 1},
                ])

                engine._start_player_turn(0)

                self.assertEqual(player.custom_vars.get('first_turn_post_draw'), 1)
                self.assertEqual(engine.timed_effects, [])
                self.assertEqual(len(player.deck), 1)

    def test_coral_skip_preserves_other_skip_effects(self):
        for engine_type in (GameEngine, GameEngine2v2):
            for forced_skip in (0, 1):
                with self.subTest(engine=engine_type.__name__, forced_skip=forced_skip):
                    engine = engine_type()
                    engine.round_num = 2
                    engine.first_player = 0
                    player = engine.players[0]
                    player.health = 100
                    player.elixir = 3
                    player.fire = 2
                    player.skip_turn = 1
                    player.forced_skip_turn = forced_skip
                    player.foresight = 1
                    player.custom_vars['ocean_action_skip_turns'] = 1
                    player.hand = [CardInstance('Basic')]
                    player.deck = [CardInstance('Bone') for _ in range(4)]

                    engine._start_player_turn(0)

                    self.assertIsNone(engine.pending_choice)
                    self.assertNotEqual(engine.current_player, 0)
                    self.assertEqual((len(player.hand), len(player.deck), player.elixir), (1, 4, 3))
                    self.assertEqual(player.health, 98)
                    self.assertEqual(player.custom_vars['ocean_action_skip_turns'], 0)
                    self.assertEqual((player.forced_skip_turn, player.skip_turn), (forced_skip, 1))
                    self.assertEqual(player.foresight, 1)
                    self.assertTrue(any('被魔法珊瑚影响，跳过本回合行动' in msg for msg in engine.log))

    def test_turn_start_equipment_follows_duel_order(self):
        observer_id = 'fixture:turn_start_use_observer'
        listener_id = 'fixture:non_stacking_turn_start_listener'
        immediate_id = 'fixture:immediate_turn_start_listener'
        observer = replace(CARD_DEFS['Basic'], id=observer_id, v2_events={
            'on_any_turn_start': {'steps': [{
                'op': 'player_var_change', 'mode': 'set', 'target': 'self', 'name': 'uses_before_reset',
                'value': {'op': 'equipment_prop', 'equipment': 'current_equipment', 'prop': 'uses_this_turn'},
            }]},
        })
        listener_messages = ['deferred equipment tick', 'immediate equipment tick']
        listener = replace(CARD_DEFS['Basic'], id=listener_id, flags=['non_stackable'], v2_events={
            'on_target_turn_start': {'defer_after_draw_choice': True,
                                     'steps': [{'op': 'log', 'message': listener_messages[0]}]},
        })
        immediate = replace(CARD_DEFS['Basic'], id=immediate_id, v2_events={
            'on_target_turn_start': {'steps': [{'op': 'log', 'message': listener_messages[1]}]},
        })
        with patch.dict(CARD_DEFS, {observer_id: observer, listener_id: listener, immediate_id: immediate}):
            for engine_type in (GameEngine, GameEngine2v2):
                for foresight in (False, True):
                    with self.subTest(engine=engine_type.__name__, foresight=foresight):
                        engine = engine_type()
                        engine.round_num = 2
                        player = engine.players[0]
                        player.foresight = int(foresight)
                        player.hand = [CardInstance('Basic')]
                        player.deck = [CardInstance('Bone') for _ in range(3)]
                        observer_eq = EquipmentInstance(CardInstance(observer_id), 0)
                        observer_eq.uses_this_turn = 3
                        first = EquipmentInstance(CardInstance(listener_id), 0)
                        second = EquipmentInstance(CardInstance(listener_id), 0)
                        first.custom_vars['non_stack_equipped_order'] = 1
                        second.custom_vars['non_stack_equipped_order'] = 2
                        player.equipment = [observer_eq, first, second, EquipmentInstance(CardInstance(immediate_id), 0)]

                        engine._start_player_turn(0)
                        if foresight:
                            self.assertEqual(engine.pending_choice['choice_type'], 'foresight_replace')
                            self.assertTrue(engine.resolve_choice(0, {'selected_instance_ids': []})['success'])

                        expected = listener_messages[::-1] if foresight else listener_messages
                        self.assertEqual({
                            'uses': (player.custom_vars.get('uses_before_reset'), observer_eq.uses_this_turn),
                            'equipped_turns': (first.turns_equipped, second.turns_equipped),
                            'events': [msg for msg in engine.log if msg in listener_messages],
                        }, {'uses': (3, 0), 'equipped_turns': (1, 0), 'events': expected})

    def test_shared_end_turn_rules_in_duel_and_team(self):
        for engine_type in (GameEngine, GameEngine2v2):
            with self.subTest(engine=engine_type.__name__):
                engine = engine_type()
                engine.phase = 'action'
                engine.round_num = 2
                engine.first_player = engine.current_player = 0
                player = engine.players[0]
                player.heal_block = 3
                player.custom_vars['hel_crit_multiplier_turn_bonus'] = 0.5
                retained = CardInstance(def_id='Basic')
                retained.hand_blind_turns = 1
                retained.instance_flags.add('ocean_blinded')
                retained.custom_vars['formal_logic_temporary_cost_e'] = 1
                player.hand.append(retained)
                void_cards = [CardInstance(def_id='Basic') for _ in range(3)]
                for card, flag in zip(void_cards, ('void', 'ethereal', 'nothingness')):
                    card.instance_flags.add(flag)
                    player.hand.append(card)
                engine.reality_events = {13}
                messages = ('first scheduled effect', 'second scheduled effect', 'third scheduled effect')
                for message in messages:
                    engine._register_timed_effect(
                        0, 0, 'target_turn_end', 1, [{'op': 'log', 'message': message}],
                    )

                self.assertTrue(engine.end_turn(0)['success'])

                self.assertEqual(engine.timed_effects, [])
                self.assertEqual([line for line in engine.log if line in messages], list(messages))
                self.assertEqual(player.heal_block, 3)
                self.assertEqual(player.custom_vars['hel_crit_multiplier_turn_bonus'], 0)
                self.assertEqual(retained.hand_blind_turns, 0)
                self.assertNotIn('ocean_blinded', retained.flags)
                self.assertNotIn('formal_logic_temporary_cost_e', retained.custom_vars)
                self.assertEqual(retained.swift_value, 1)
                self.assertEqual(player.exile, void_cards)

    def test_pending_bandage_expires_at_owners_current_turn_end(self):
        engine = self._prime_1v1()
        player = engine.players[0]
        player.invincible = True
        player.bandage_death_pending = True
        player.bandage_trigger_boundary_id = 0
        # A stale value from the previous rule must not defer settlement.
        player.bandage_death_action_player_id = 1

        engine._end_player_turn(0)

        self.assertTrue(engine.game_over)
        self.assertEqual(engine.winner, 1)
        self.assertEqual(player.health, 0)
        self.assertTrue(any('自己回合结束时死亡' in line for line in engine.log))

    def test_bandage_active_with_unrelated_invincible_does_not_kill_1v1(self):
        engine = self._prime_1v1()
        player = engine.players[0]
        player.health = 17
        player.invincible = True
        player.bandage_active = True
        player.bandage_death_pending = False

        engine._end_player_turn(0)

        self.assertFalse(engine.game_over)
        self.assertEqual(player.health, 17)
        self.assertFalse(player.invincible)
        self.assertFalse(player.bandage_death_pending)

    def test_bandage_active_with_unrelated_invincible_does_not_kill_2v2(self):
        engine = GameEngine2v2()
        engine.phase = 'action'
        engine.round_num = 2
        engine.turn_order = [0, 2, 1, 3]
        engine.turn_index = 0
        engine.current_player = 0
        for player in engine.players:
            player.health = 100
            player.deck = []
            player.hand = []
            player.discard = []
            player.exile = []
            player.equipment = []
        player = engine.players[0]
        player.health = 17
        player.invincible = True
        player.bandage_active = True
        player.bandage_death_pending = False

        engine._end_player_turn(0)

        self.assertFalse(engine.game_over)
        self.assertEqual(player.health, 17)
        self.assertFalse(player.invincible)
        self.assertFalse(player.bandage_death_pending)
        self.assertEqual(engine.current_player, 2)

    def test_stunned_own_turn_still_settles_bandage_death(self):
        engine = self._prime_1v1()
        engine.first_player = 1
        engine.current_player = 1
        player = engine.players[0]
        player.invincible = True
        player.bandage_death_pending = True
        player.bandage_trigger_boundary_id = 0
        player.skip_turn = 1

        engine._end_player_turn(1)

        self.assertTrue(engine.game_over)
        self.assertEqual(engine.winner, 1)
        self.assertEqual(player.skip_turn, 0)
        stun_index = next(i for i, line in enumerate(engine.log) if '被眩晕，跳过本回合' in line)
        bandage_index = next(i for i, line in enumerate(engine.log) if '的绷带效果结束' in line)
        self.assertLess(stun_index, bandage_index)

    def test_turn_start_auto_effects_finish_before_bandage_death(self):
        engine = self._prime_1v1()
        engine.current_player = 0
        engine._ensure_turn_boundary()
        player = engine.players[0]
        player.invincible = True
        player.bandage_death_pending = True
        player.bandage_trigger_boundary_id = 0
        engine._run_ocean_auto_cards_turn_start = lambda _player_id: engine.log_msg('回合开始自动效果')

        engine._enter_player_action_phase(0)

        self.assertFalse(engine.game_over)
        self.assertEqual(player.health, 100)
        self.assertEqual(player.bandage_death_action_player_id, 0)
        self.assertFalse(any('的绷带效果结束' in line for line in engine.log))

        engine._end_player_turn(0)

        auto_index = engine.log.index('回合开始自动效果')
        bandage_index = next(i for i, line in enumerate(engine.log) if '的绷带效果结束' in line)
        self.assertLess(auto_index, bandage_index)
        self.assertTrue(engine.game_over)

    def test_bandage_triggered_on_other_turn_waits_for_owners_turn_end(self):
        engine = self._prime_1v1()
        engine._ensure_turn_boundary()
        player = engine.players[0]
        player.invincible = True
        engine._mark_bandage_death_pending(0)

        engine._enter_player_action_phase(1)

        self.assertFalse(engine.game_over)
        self.assertEqual(player.health, 100)
        self.assertEqual(engine.phase, 'action')
        self.assertEqual(player.bandage_death_action_player_id, 0)

        engine.first_player = 1
        engine.current_player = 1
        engine._end_player_turn(1)

        self.assertFalse(engine.game_over)
        self.assertEqual(engine.current_player, 0)
        self.assertEqual(player.health, 100)
        self.assertEqual(player.bandage_death_action_player_id, 0)

        engine._end_player_turn(0)

        self.assertTrue(engine.game_over)
        self.assertEqual(engine.winner, 1)
        self.assertEqual(player.health, 0)

    def test_2v2_teammate_turn_does_not_expire_bandage(self):
        engine = GameEngine2v2()
        engine.phase = 'action'
        engine.round_num = 2
        engine.turn_order = [0, 2, 1, 3]
        engine.turn_index = 1
        engine.current_player = 2
        for player in engine.players:
            player.health = 100
            player.deck = []
            player.hand = []
            player.discard = []
        player = engine.players[0]
        player.invincible = True
        player.bandage_death_pending = True
        player.bandage_trigger_boundary_id = 0

        engine._end_player_turn(2)

        self.assertFalse(engine.game_over)
        self.assertEqual(player.health, 100)
        self.assertEqual(engine.current_player, 1)
        self.assertEqual(engine.phase, 'action')

        engine._end_player_turn(1)

        self.assertFalse(engine.game_over)
        self.assertEqual(engine.current_player, 3)
        self.assertEqual(player.health, 100)
        self.assertEqual(player.bandage_death_action_player_id, 0)

        engine._end_player_turn(3)

        self.assertFalse(engine.game_over)
        self.assertEqual(engine.current_player, 0)
        self.assertEqual(player.health, 100)

        engine._end_player_turn(0)

        self.assertFalse(engine.game_over)
        self.assertEqual(player.health, 0)
        self.assertEqual(engine.current_player, 2)
        self.assertEqual(engine.phase, 'action')

    def test_2v2_pending_bandages_expire_only_on_their_owners_turns(self):
        engine = GameEngine2v2()
        engine.phase = 'action'
        engine.round_num = 2
        engine.turn_order = [0, 2, 1, 3]
        engine.turn_index = 0
        engine.current_player = 0
        for player in engine.players:
            player.health = 100
            player.deck = []
            player.hand = []
            player.discard = []
        for player_id in (0, 2):
            player = engine.players[player_id]
            player.health = 1
            player.invincible = True
            player.bandage_death_pending = True
            player.bandage_trigger_boundary_id = 0
        engine._ensure_turn_boundary()

        engine._end_player_turn(0)

        self.assertFalse(engine.game_over)
        self.assertEqual(engine.players[0].health, 0)
        self.assertEqual(engine.players[2].health, 1)
        self.assertEqual(engine.current_player, 2)

        engine._end_player_turn(2)

        self.assertFalse(engine.game_over)
        self.assertEqual(engine.players[2].health, 0)
        self.assertEqual(engine.current_player, 1)

    def test_bandage_trigger_does_not_block_the_current_action_phase(self):
        engine = self._prime_1v1()
        player = engine.players[0]
        player.health = 0
        player.elixir = 10
        player.bandage_active = True

        engine._resolve_fatal_reactions(0)

        card = CardInstance('Basic')
        player.hand = [card]
        result = engine.play_card(
            0,
            card.instance_id,
            {'target_player': 1, 'target_player_id': 1, 'target_id': 1},
        )

        self.assertTrue(result.get('success'))
        self.assertEqual(player.health, 1)
        self.assertTrue(player.bandage_death_pending)
        self.assertEqual(engine.phase, 'action')
        self.assertEqual(engine.current_player, 0)

        engine._end_player_turn(0)

        self.assertTrue(engine.game_over)
        self.assertEqual(player.health, 0)

    def test_bandage_triggered_on_enemy_turn_allows_the_saved_player_to_act(self):
        engine = self._prime_1v1()
        engine.first_player = 1
        engine.current_player = 1
        player = engine.players[0]
        player.health = 5
        player.bandage_active = True
        card = CardInstance('Basic')
        player.hand = [card]

        engine.deal_attack_damage(0, 10, attacker_id=1)
        engine._end_player_turn(1)

        self.assertFalse(engine.game_over)
        self.assertEqual(engine.current_player, 0)
        self.assertEqual(player.health, 1)
        self.assertEqual(player.bandage_death_action_player_id, 0)

        result = engine.play_card(
            0,
            card.instance_id,
            {'target_player': 1, 'target_player_id': 1, 'target_id': 1},
        )

        self.assertTrue(result.get('success'))

        engine._end_player_turn(0)

        self.assertTrue(engine.game_over)
        self.assertEqual(player.health, 0)

    def test_bandage_response_prediction_and_authoritative_timing(self):
        package = load_mod(str(ROOT / 'mods' / 'Vanilla Cards.gtnmod'))
        self.assertEqual([], package.errors)
        bandage_def = next(card.to_card_def() for card in package.cards if card.id == 'Bandage')
        previous = CARD_DEFS.get('Bandage')
        CARD_DEFS['Bandage'] = bandage_def
        try:
            engine = self._prime_1v1()
            attacker = CardInstance('Basic')
            bandage = CardInstance('Bandage')
            engine.players[0].hand = [attacker]
            engine.players[1].health = 5
            engine.players[1].hand = [bandage]

            result = engine.play_card(
                0,
                attacker.instance_id,
                {'target_player': 1, 'target_player_id': 1, 'target_id': 1},
            )
            self.assertTrue(result.get('needs_response'), result)

            prediction = engine.build_response_damage_prediction(1, [bandage])
            self.assertGreater(prediction['no_counter']['total'], 0)
            self.assertEqual(
                prediction['no_counter']['total'],
                prediction['counters'][str(bandage.instance_id)]['after']['total'],
            )
            self.assertFalse(engine.players[1].bandage_active)
            self.assertFalse(engine.players[1].bandage_death_pending)

            response = engine.handle_response(1, bandage.instance_id)
            self.assertTrue(response.get('success'), response)
            saved = engine.players[1]
            self.assertEqual(1, saved.health)
            self.assertTrue(saved.invincible)
            self.assertTrue(saved.bandage_death_pending)
            self.assertEqual(1, saved.bandage_death_action_player_id)

            engine._end_player_turn(0)
            self.assertFalse(engine.game_over)
            self.assertEqual(1, engine.current_player)
            engine._end_player_turn(1)
            self.assertTrue(engine.game_over)
            self.assertEqual(0, saved.health)
        finally:
            if previous is None:
                CARD_DEFS.pop('Bandage', None)
            else:
                CARD_DEFS['Bandage'] = previous

    def test_bandage_pending_replay_state_survives_round_trip_and_expires(self):
        player = PlayerState(0)
        player.health = 1
        player.invincible = True
        player.bandage_death_pending = True
        player.bandage_death_action_player_id = 0

        restored = PlayerState.from_dict(player.to_dict())

        self.assertTrue(restored.bandage_death_pending)
        self.assertEqual(restored.bandage_death_action_player_id, 0)
        engine = self._prime_1v1()
        engine.players[0] = restored
        engine._end_player_turn(0)
        self.assertTrue(engine.game_over)
        self.assertEqual(0, restored.health)

    def test_bandage_card_and_status_text_use_exact_own_turn_wording(self):
        package = ROOT / 'mods' / 'Vanilla Cards.gtnmod'
        with zipfile.ZipFile(package) as archive:
            document = json.loads(archive.read('mod.json').decode('utf-8'))
            zh_locale = json.loads(archive.read('locales/zh.json').decode('utf-8'))
        bandage = next(
            card
            for card in document['registries']['cards']
            if card.get('id') == 'vanilla:bandage'
        )
        exact_effect_text = '使自己获得绷带；绷带触发后自己回合结束时死亡  响应：被作为攻击牌目标'
        self.assertEqual(exact_effect_text, bandage['effect_text'])
        self.assertEqual(exact_effect_text, zh_locale['cards']['vanilla:bandage']['effect_text'])

        client_source = (ROOT / 'static' / 'js' / 'game.js').read_text(encoding='utf-8')
        self.assertIn('自己回合结束时死亡', client_source)
        self.assertNotIn('己方下一名可行动玩家回合结束后死亡', client_source)

    def test_2v2_pill_status_immunity_blocks_bandage_save(self):
        package = load_mod(str(ROOT / 'mods' / 'Vanilla Cards.gtnmod'))
        self.assertEqual([], package.errors)
        pill_def = next(card.to_card_def() for card in package.cards if card.id == 'Pill')
        previous = CARD_DEFS.get('Pill')
        CARD_DEFS['Pill'] = pill_def
        try:
            engine = GameEngine2v2()
            engine.phase = 'action'
            engine.current_player = 0
            for player in engine.players:
                player.health = 100
                player.deck = []
                player.hand = []
                player.discard = []
                player.exile = []
                player.equipment = []
            # 攻击者把药丸装到目标（玩家2）身上：目标获得状态免疫。
            pill = EquipmentInstance(CardInstance('Pill'), 0)
            pill.effect_target = 2
            engine.players[0].equipment.append(pill)
            engine.players[2].custom_statuses['status_immune'] = 1
            # 目标此前反制获得了绷带；致死攻击落下时，
            # 死亡结算必须先于装备清除——绷带应被免疫阻止。
            engine.players[2].bandage_active = True
            engine.players[2].health = 6
            attack = CardInstance('Bone')
            engine.players[0].hand.append(attack)

            result = engine.play_card(
                0,
                attack.instance_id,
                2,
                {'target_player': 2, 'target_player_id': 2, 'target_id': 2},
            )

            self._resolve_forced_wait(engine, result)
            saved = engine.players[2]
            # 状态免疫阻止绷带：目标死亡（引擎惯例保持负血量）。
            self.assertLessEqual(saved.health, 0)
            self.assertFalse(saved.bandage_active)
            self.assertFalse(saved.bandage_death_pending)
            # 指向已死亡玩家的装备随之移除。
            self.assertEqual([], engine.players[0].equipment)
        finally:
            if previous is None:
                CARD_DEFS.pop('Pill', None)
            else:
                CARD_DEFS['Pill'] = previous

    def test_multiple_pills_keep_immunity_until_last_pill_is_removed(self):
        package = load_mod(str(ROOT / 'mods' / 'Vanilla Cards.gtnmod'))
        self.assertEqual([], package.errors)
        pill_def = next(card.to_card_def() for card in package.cards if card.id == 'Pill')
        previous = CARD_DEFS.get('Pill')
        CARD_DEFS['Pill'] = pill_def
        try:
            engine = GameEngine2v2()
            engine.phase = 'action'
            for player in engine.players:
                player.health = 100
                player.deck = []
                player.hand = []
                player.discard = []
                player.exile = []
                player.equipment = []

            engine.current_player = 0
            engine.players[0].elixir = 20
            cards = [CardInstance('Pill'), CardInstance('Pill')]
            engine.players[0].hand = cards.copy()
            target = engine.players[2]
            for layers, card in enumerate(cards, start=1):
                result = engine.play_card(0, card.instance_id, 2, {'target_player': 2})
                self.assertTrue(result['success'], result)
                self.assertEqual(engine._get_status_count(2, 'status_immune'), layers)
                self.assertEqual(target.to_dict()['custom_statuses']['status_immune'], layers)
                self.assertFalse(engine._is_status_immune(0))

            first = engine.players[0].equipment[0]
            self.assertTrue(engine._destroy_equipment(0, first, check_protection=False))
            self.assertEqual(engine._get_status_count(2, 'status_immune'), 1)
            engine._remove_card_from_current_zone(cards[1])
            self.assertEqual(engine._get_status_count(2, 'status_immune'), 0)
            self.assertNotIn('status_immune', target.to_dict()['custom_statuses'])
        finally:
            if previous is None:
                CARD_DEFS.pop('Pill', None)
            else:
                CARD_DEFS['Pill'] = previous

    def test_magic_golden_leaf_exempts_the_effect_targets_magic_cost_cards(self):
        vanilla = load_mod(str(ROOT / 'mods' / 'Vanilla Cards.gtnmod'))
        definition = next(card.to_card_def() for card in vanilla.cards if card.id == 'MagicGoldenLeaf')
        self.enterContext(patch.dict(CARD_DEFS, {'MagicGoldenLeaf': definition}))
        engine = self._prime_1v1()
        owner, target = engine.players
        owner.elixir = owner.magic = 20
        equipment = CardInstance('MagicGoldenLeaf')
        free, magic = CardInstance('Basic'), CardInstance('Basic')
        free.cost_e_override = free.cost_m_override = 0
        magic.cost_e_override = magic.cost_m_override = 1
        target.hand = [free, magic]
        owner.hand = [equipment]

        result = engine.play_card(0, equipment.instance_id, {'target_player': 1})
        self.assertTrue(result['success'], result)
        self.assertTrue(target.m_cost_cards_ignore_hand_limit())
        self.assertFalse(target.zero_e_cards_ignore_hand_limit())
        self.assertFalse(owner.m_cost_cards_ignore_hand_limit())
        self.assertEqual(target.rule_hand_size(), 1)
        self.assertTrue(engine._destroy_equipment(0, owner.equipment[0], check_protection=False))
        self.assertEqual(target.rule_hand_size(), 2)

    def test_2v2_active_corruption_does_not_tick_unsourced_damage_at_turn_start(self):
        engine = GameEngine2v2()
        engine.phase = 'action'
        engine.current_player = 0
        for player in engine.players:
            player.health = 100
            player.deck = []
            player.hand = []
            player.discard = []
            player.exile = []
            player.equipment = []
        corruption = EquipmentInstance(CardInstance('Corruption'), 0)
        corruption.effect_target = 0
        corruption.corruption_active = True
        engine.players[0].equipment.append(corruption)
        engine.log = []

        engine._apply_turn_start_effects_2v2(0)

        self.assertEqual(100, engine.players[0].health)
        self.assertEqual(100, engine.players[1].health)
        self.assertFalse(
            any('腐化伤害' in line or '点腐化伤害' in line for line in engine.log),
            engine.log,
        )

    def test_2v2_bandage_still_saves_when_not_status_immune(self):
        engine = GameEngine2v2()
        engine.phase = 'action'
        engine.current_player = 0
        for player in engine.players:
            player.health = 100
            player.deck = []
            player.hand = []
            player.discard = []
            player.exile = []
            player.equipment = []
        engine.players[2].bandage_active = True
        engine.players[2].health = 6
        engine.players[2].equipment.append(EquipmentInstance(CardInstance('Disc'), 2))
        attack = CardInstance('Bone')
        engine.players[0].hand.append(attack)

        result = engine.play_card(
            0,
            attack.instance_id,
            2,
            {'target_player': 2, 'target_player_id': 2, 'target_id': 2},
        )

        self._resolve_forced_wait(engine, result)
        saved = engine.players[2]
        self.assertEqual(1, saved.health)
        self.assertTrue(saved.invincible)
        self.assertTrue(saved.bandage_death_pending)
        # 被绷带救回：装备不被死亡清除。
        self.assertEqual(1, len(saved.equipment))

    def test_2v2_attack_counter_only_target_can_respond(self):
        engine = GameEngine2v2()
        engine.phase = 'action'
        engine.current_player = 0
        for player in engine.players:
            player.health = 100
            player.deck = []
            player.hand = []
            player.discard = []
            player.exile = []
            player.equipment = []
        # 三名非行动玩家（含攻击者队友）都持有泡泡（thorn 响应牌）。
        bubbles = {}
        for responder_id in (1, 2, 3):
            bubble = CardInstance('Bubble')
            engine.players[responder_id].hand.append(bubble)
            bubbles[responder_id] = bubble
        attack = CardInstance('Bone')
        engine.players[0].hand.append(attack)

        result = engine.play_card(
            0,
            attack.instance_id,
            2,
            {'target_player': 2, 'target_player_id': 2, 'target_id': 2},
        )

        self.assertTrue(result.get('success'), result)
        self.assertTrue(result.get('needs_response'), result)
        pending = engine.pending_response
        self.assertIsNotNone(pending)
        responder_ids = {
            entry.get('responder_id')
            for entry in (pending.get('counter_cards') or [])
        }
        # 攻击牌只有被攻击者本人（玩家2）在反制范围内。
        self.assertEqual({2}, responder_ids)

        # 攻击者的队友（玩家1）无法反制。
        rejected_teammate = engine.handle_response(1, bubbles[1].instance_id)
        self.assertFalse(rejected_teammate.get('success'), rejected_teammate)
        # 未被攻击的另一个敌人（玩家3）也无法反制。
        rejected_bystander = engine.handle_response(3, bubbles[3].instance_id)
        self.assertFalse(rejected_bystander.get('success'), rejected_bystander)
        # 拒绝不影响待反制状态。
        self.assertIsNotNone(engine.pending_response)

        # 被攻击者本人可以反制。
        accepted = engine.handle_response(2, bubbles[2].instance_id)
        self.assertTrue(accepted.get('success'), accepted)

    def test_2v2_skill_counter_only_enemies_can_respond(self):
        engine = GameEngine2v2()
        engine.phase = 'action'
        engine.current_player = 0
        for player in engine.players:
            player.health = 100
            player.deck = []
            player.hand = []
            player.discard = []
            player.exile = []
            player.equipment = []
        # 行动方队友（玩家1）与两名敌人（玩家2、3）都持有
        # 魔法邪眼（bloom 响应牌，文案为“敌方使用技能牌”）。
        nazars = {}
        for responder_id in (1, 2, 3):
            nazar = CardInstance('MagicNazar')
            responder = engine.players[responder_id]
            # 按牌面支付实际费用，单独检验队伍的反制权限。
            responder.elixir, responder.magic = nazar.cost_e, nazar.cost_m
            responder.hand.append(nazar)
            nazars[responder_id] = nazar
        skill = CardInstance('Rose')
        engine.players[0].hand.append(skill)

        result = engine.play_card(
            0,
            skill.instance_id,
            0,
            {'target_player': 0, 'target_player_id': 0, 'target_id': 0},
        )

        self.assertTrue(result.get('success'), result)
        self.assertTrue(result.get('needs_response'), result)
        pending = engine.pending_response
        self.assertIsNotNone(pending)
        responder_ids = {
            entry.get('responder_id')
            for entry in (pending.get('counter_cards') or [])
        }
        # 技能牌只有敌方（玩家2、3）在反制范围内；队友（玩家1）不在。
        self.assertEqual({2, 3}, responder_ids)

        # 攻击者的队友无法反制。
        rejected_teammate = engine.handle_response(1, nazars[1].instance_id)
        self.assertFalse(rejected_teammate.get('success'), rejected_teammate)
        self.assertIsNotNone(engine.pending_response)

        # 敌方玩家可以反制。
        accepted = engine.handle_response(3, nazars[3].instance_id)
        self.assertTrue(accepted.get('success'), accepted)

    def test_2v2_dead_teammate_turn_does_not_expire_bandage(self):
        engine = GameEngine2v2()
        engine.phase = 'action'
        engine.turn_order = [0, 2, 1, 3]
        engine.turn_index = 2
        engine.current_player = 1
        for player in engine.players:
            player.health = 100
        pending = engine.players[0]
        pending.health = 1
        pending.invincible = True
        pending.bandage_death_pending = True
        pending.bandage_death_action_player_id = 1
        engine.players[1].health = 0

        advanced = engine._advance_dead_current_player_if_ready()

        self.assertTrue(advanced)
        self.assertFalse(engine.game_over)
        self.assertEqual(pending.health, 1)
        self.assertEqual(engine.current_player, 3)

    def test_2v2_stunned_owner_turn_still_expires_bandage(self):
        engine = GameEngine2v2()
        engine.phase = 'action'
        engine.round_num = 2
        engine.turn_order = [0, 2, 1, 3]
        engine.turn_index = 3
        engine.current_player = 3
        for player in engine.players:
            player.health = 100
            player.deck = []
            player.hand = []
            player.discard = []
        pending = engine.players[0]
        pending.invincible = True
        pending.bandage_death_pending = True
        pending.bandage_trigger_boundary_id = 0
        pending.skip_turn = 1

        engine._end_player_turn(3)

        self.assertEqual(pending.health, 0)
        self.assertEqual(engine.current_player, 2)
        self.assertEqual(pending.skip_turn, 0)
        self.assertFalse(engine.game_over)

    def test_magic_soil_affects_living_bound_target_after_shovel(self):
        definitions = {}
        for name, filename in (
            ('MagicSoil', 'Jurassic Cards Addition.gtnmod'),
            ('Shovel', 'Garden Cards Addition.gtnmod'),
        ):
            package = load_mod(str(ROOT / 'mods' / filename), resolve_assets=False)
            self.assertEqual(package.errors, [])
            definitions[name] = next(card.to_card_def() for card in package.cards if card.id == name)

        with patch.dict(CARD_DEFS, definitions):
            for engine_type, dead_target in (
                (GameEngine, False), (GameEngine2v2, False), (GameEngine2v2, True),
            ):
                with self.subTest(engine=engine_type.__name__, dead_target=dead_target):
                    engine = engine_type()
                    engine.phase, engine.round_num = 'action', 2
                    engine.first_player = engine.current_player = 0
                    team = engine_type is GameEngine2v2
                    target_id = 2 if team else 1
                    if team:
                        engine.turn_order, engine.turn_index = [0, 2, 1, 3], 0
                    for player in engine.players:
                        player.health = player.max_health = 100
                        player.elixir = player.magic = 30
                        player.deck = [CardInstance('Basic') for _ in range(5)]

                    def play(actor, card, destination):
                        choice = {'target_player': destination}
                        if team:
                            result = engine.play_card(actor, card.instance_id, destination, choice)
                        else:
                            result = engine.play_card(actor, card.instance_id, choice)
                        self.assertTrue(result.get('success'), result)
                        if result.get('needs_response'):
                            self._resolve_forced_wait(engine, result)

                    soil = CardInstance('MagicSoil')
                    shovel = CardInstance('Shovel')
                    target = engine.players[target_id]
                    engine.players[0].hand = [soil]
                    target.hand = [shovel]
                    play(0, soil, target_id)
                    equipment, = engine.players[0].equipment
                    self.assertEqual(equipment.effect_target, target_id)
                    self.assertTrue(engine.end_turn(0)['success'])
                    self.assertEqual(engine.current_player, target_id)
                    self.assertEqual(target.overload, 0)

                    if dead_target:
                        target.health = 0
                        engine._run_equipment_turn_end(target_id, 'target_turn_end')
                        self.assertIn(equipment, engine.players[0].equipment)
                        self.assertEqual(target.overload, 0)
                    else:
                        play(target_id, shovel, target_id)
                        self.assertNotEqual(engine.current_player, target_id)
                        self.assertEqual((target.untargetable, target.overload), (1, 1))

    def test_turn_start_death_does_not_skip_living_player_or_soil_turn_end(self):
        soil_id = 'test:r15236_soil'
        previous = CARD_DEFS.get(soil_id)
        CARD_DEFS[soil_id] = CardDef(
            soil_id,
            'Soil',
            '土',
            0,
            0,
            'root',
            1,
            'Common',
            '',
            '',
            flags={'indestructible'},
            v2_events={
                'on_target_turn_end': {
                    'steps': [{
                        # Round 50 / 批次 AN：``add_status`` 早已并进 ``status_op``。
                        'op': 'status_op',
                        'action': 'add',
                        'target': 'target',
                        'status': 'sluggish',
                        'amount': 1,
                    }],
                },
            },
        )
        try:
            engine = GameEngine2v2()
            engine.phase = 'action'
            engine.round_num = 17
            engine.turn_order = [0, 2, 1, 3]
            engine.turn_index = 2
            engine.current_player = 1
            for player in engine.players:
                player.health = 100
                player.max_health = 100
                player.deck = []
                player.hand = []
                player.discard = []
                player.exile = []
                player.equipment = []
            engine.players[0].health = 0
            engine.players[3].health = 1
            engine.players[3].fire = 1
            for owner_id in (1, 1, 3):
                equipment = EquipmentInstance(CardInstance(soil_id), owner_id)
                equipment.effect_target = 2
                engine.players[owner_id].equipment.append(equipment)

            engine._end_player_turn(1)

            self.assertEqual(engine.players[3].health, 0)
            self.assertEqual(engine.current_player, 2)
            self.assertEqual(engine.turn_index, 1)
            self.assertEqual(engine.players[2].sluggish, 0)

            engine._end_player_turn(2)

            self.assertEqual(engine.players[2].sluggish, 3)
        finally:
            if previous is None:
                CARD_DEFS.pop(soil_id, None)
            else:
                CARD_DEFS[soil_id] = previous

    def test_nested_schedule_waits_for_next_matching_phase(self):
        engine = self._prime_1v1()
        engine.current_player = 1
        engine._ensure_turn_boundary()
        engine._register_timed_effect(
            0,
            1,
            'target_turn_start',
            1,
            [{
                'op': 'schedule', 'target': 'event_target', 'event': 'target_turn_start',
                'body': [
                    {'op': 'player_var_change', 'mode': 'add', 'target': 'event_target',
                     'name': 'boundary_probe', 'value': 1},
                ],
            }],
        )

        engine._run_timed_effects_for_turn(1)
        engine._run_timed_effects_for_turn(1)
        self.assertNotIn('boundary_probe', engine.players[1].custom_vars)
        self.assertEqual(len(engine.timed_effects), 1)

        engine._finish_turn_boundary()
        engine._ensure_turn_boundary()
        engine._run_timed_effects_for_turn(1)

        self.assertEqual(engine.players[1].custom_vars.get('boundary_probe'), 1)
        self.assertEqual(engine.timed_effects, [])

    def test_timed_source_runs_at_most_once_per_boundary(self):
        engine = self._prime_1v1()
        engine.current_player = 1
        engine._ensure_turn_boundary()
        engine._register_timed_effect(
            0,
            1,
            'target_turn_start',
            2,
            [{
                'op': 'player_var_change', 'mode': 'add',
                'target': 'event_target', 'name': 'boundary_probe', 'value': 1,
            }],
        )

        engine._run_timed_effects_for_turn(1)
        engine._run_timed_effects_for_turn(1)
        self.assertEqual(engine.players[1].custom_vars.get('boundary_probe'), 1)

        engine._finish_turn_boundary()
        engine._ensure_turn_boundary()
        engine._run_timed_effects_for_turn(1)
        self.assertEqual(engine.players[1].custom_vars.get('boundary_probe'), 2)

    def test_foresight_choice_pauses_and_resumes_boundary(self):
        engine = self._prime_1v1()
        player = engine.players[0]
        player.foresight = 1
        player.hand = [CardInstance('Basic')]
        player.deck = [CardInstance('Bone')]

        engine._start_player_turn(0)

        self.assertIsNotNone(engine.pending_choice)
        self.assertTrue(engine._turn_boundary_active)
        engine.resolve_choice(0, {'selected_instance_ids': []})
        self.assertIsNone(engine.pending_choice)
        self.assertFalse(engine._turn_boundary_active)
        self.assertEqual(engine.phase, 'action')

    def test_dna_choice_pauses_and_resumes_boundary(self):
        definitions = {}
        for name in ('Bio Cards Addition.gtnmod', 'Vanilla Cards.gtnmod'):
            package = load_mod(str(ROOT / 'mods' / name), resolve_assets=False)
            self.assertFalse(package.errors, package.errors)
            definitions.update({card.id: card.to_card_def() for card in package.cards})
        for engine_type in (GameEngine, GameEngine2v2):
            for foresight in (False, True):
                with self.subTest(engine=engine_type.__name__, foresight=foresight), patch.dict(CARD_DEFS, definitions):
                    engine = engine_type()
                    engine.round_num = 2
                    player = engine.players[0]
                    selected = CardInstance('Basic')
                    player.hand = [selected]
                    player.deck = [CardInstance('Bone') for _ in range(3)]
                    player.foresight = int(foresight)
                    player.equipment = [EquipmentInstance(CardInstance('DNA'), 0)]

                    with patch.object(engine, '_enter_player_action_phase', wraps=engine._enter_player_action_phase) as enter:
                        engine._start_player_turn(0)
                        if foresight:
                            self.assertEqual(engine.pending_choice['choice_type'], 'foresight_replace')
                            self.assertTrue(engine.resolve_choice(0, {'selected_instance_ids': []})['success'])

                        self.assertEqual(engine.pending_choice['choice_type'], 'choose_card_from_hand')
                        self.assertEqual(engine.pending_choice['card']['def_id'], 'DNA')
                        self.assertTrue(engine._turn_boundary_active)
                        enter.assert_not_called()

                        result = engine.resolve_choice(0, {'target_instance_id': selected.instance_id})
                        self.assertTrue(result['success'])
                        enter.assert_called_once_with(0)

                    self.assertIsNone(engine.pending_choice)
                    self.assertFalse(engine._turn_boundary_active)
                    self.assertEqual(engine.phase, 'action')


if __name__ == '__main__':
    unittest.main()
