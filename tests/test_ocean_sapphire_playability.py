import unittest
from pathlib import Path
from unittest.mock import Mock, patch

from cards import CARD_DEFS, CardDef, CardInstance
from game_engine import GameEngine
from game_engine_2v2 import GameEngine2v2
from gtn.application.room import create_live_room_engine
from mod_loader import load_mod


ROOT = Path(__file__).resolve().parents[1]
PACKAGE = ROOT / 'mods' / 'Ocean Cards Addition.gtnmod'

# The shipped Sapphire mark steps, mirrored into the legacy compatibility card
# so the old ``choose_ocean_sapphire`` window keeps exercising the real steps
# instead of the retired ``ocean_sapphire_mark`` engine atom.
SAPPHIRE_MARK_STEPS = [
    {
        # Round 50 / 批次 AN：队列自动打出并进 auto_play 伞。
        'op': 'auto_play',
        'mode': 'queue',
        'card': {'ref': 'selected_card'},
        'source': 'instance',
        'target': 'target',
        'each_turn': True,
        'cost': 'normal',
        'exile': True,
    },
    # Round 50 / 批次 AN：``move_to_exile`` 早已并进 ``move_card(zone:"exile")``。
    {'op': 'move_card', 'zone': 'exile', 'card': {'ref': 'selected_card'}, 'silent': True},
    {'op': 'log', 'message': '{source}的蓝宝石放逐1张攻击牌'},
]


def make_card_def(def_id, card_type, *, legacy_id='', flags=None):
    card_def = CardDef(
        def_id,
        def_id,
        def_id,
        2 if card_type == 'bloom' else 0,
        0,
        card_type,
        1,
        'Common',
        '',
        '',
        flags=set(flags or []),
    )
    card_def.legacy_id = legacy_id
    if legacy_id:
        card_def.v2_resource = {'legacy_id': legacy_id}
    return card_def


def target_choice(target_id):
    return {
        'target_player': target_id,
        'target_player_id': target_id,
        'target_id': target_id,
    }


class OceanSapphirePlayabilityTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        mod = load_mod(str(PACKAGE))
        if mod.errors:
            raise AssertionError(mod.errors)
        cls.sapphire_def = next(
            card for card in mod.cards if card.id == 'Sapphire'
        ).to_card_def()
        cls.nitro_def = next(card.to_card_def() for card in mod.cards if card.id == 'Nitro')

    def setUp(self):
        legacy_sapphire = make_card_def(
            'test:ocean_sapphire',
            'bloom',
            legacy_id='Sapphire',
            # ``mark:ocean:sapphire`` mirrors the shipped card data; the legacy
            # compatibility definition would otherwise stop being recognised
            # as Sapphire by the data driven engine branches.
            flags={'exile', 'mark:ocean:sapphire'},
        )
        legacy_sapphire.v2_events = {
            'on_play': {
                'steps': [
                    {
                        # Round 50 / 批次 AN：``request_card`` 早已并进 ``request``
                        # （``type`` 选类别），这条测试数据同步改成伞写法。
                        'op': 'request',
                        'type': 'card',
                        'params': {
                            'choice_type': 'choose_ocean_sapphire',
                            'cancellable': True,
                        },
                    },
                    *SAPPHIRE_MARK_STEPS,
                ],
            },
        }
        self.test_defs = {
            'Sapphire': self.sapphire_def,
            'test:ocean_sapphire': legacy_sapphire,
            'test:sapphire_attack': make_card_def('test:sapphire_attack', 'thorn'),
            'test:sapphire_unique_attack': make_card_def(
                'test:sapphire_unique_attack',
                'thorn',
                flags={'unique'},
            ),
            'test:sapphire_exile_attack': make_card_def(
                'test:sapphire_exile_attack',
                'thorn',
                flags={'exile'},
            ),
        }
        self.previous_defs = {key: CARD_DEFS.get(key) for key in self.test_defs}
        CARD_DEFS.update(self.test_defs)

    def tearDown(self):
        for key, previous in self.previous_defs.items():
            if previous is None:
                CARD_DEFS.pop(key, None)
            else:
                CARD_DEFS[key] = previous

    @staticmethod
    def prepare_engine(engine):
        engine.phase = 'action'
        engine.current_player = 0
        player = engine.players[0]
        player.hand.clear()
        player.elixir = 10
        player.magic = 10
        return player

    @staticmethod
    def play_sapphire(engine, sapphire, target_id=1):
        """Play the real Sapphire until the attack-card picker opens."""
        if isinstance(engine, GameEngine2v2):
            result = engine.play_card(0, sapphire.instance_id, -1)
        else:
            result = engine.play_card(0, sapphire.instance_id, target_choice(target_id))
        if result.get('choice_type') == 'choose_target':
            result = engine.resolve_choice(0, target_choice(target_id))
        return result

    def test_sapphire_is_rejected_before_payment_without_attack_card(self):
        for engine in (GameEngine(), GameEngine2v2()):
            with self.subTest(engine=type(engine).__name__):
                player = self.prepare_engine(engine)
                sapphire = CardInstance('Sapphire')
                player.hand.append(sapphire)

                can_play, reason = engine.can_play_card(0, sapphire)
                result = (
                    engine.play_card(0, sapphire.instance_id)
                    if isinstance(engine, GameEngine) and not isinstance(engine, GameEngine2v2)
                    else engine.play_card(0, sapphire.instance_id, -1)
                )

                self.assertFalse(can_play)
                self.assertIn('没有可选择的攻击牌', reason)
                self.assertFalse(result['success'])
                self.assertIn('没有可选择的攻击牌', result['error'])
                self.assertEqual(player.elixir, 10)
                self.assertEqual(player.hand, [sapphire])
                self.assertIsNone(engine.pending_choice)

    def test_sapphire_ignores_unique_and_exile_attack_cards(self):
        for blocked_def_id in ('test:sapphire_unique_attack', 'test:sapphire_exile_attack'):
            with self.subTest(blocked_def_id=blocked_def_id):
                engine = GameEngine()
                player = self.prepare_engine(engine)
                sapphire = CardInstance('Sapphire')
                player.hand.extend([sapphire, CardInstance(blocked_def_id)])

                can_play, reason = engine.can_play_card(0, sapphire)

                self.assertFalse(can_play)
                self.assertIn('没有可选择的攻击牌', reason)

    def test_sapphire_is_playable_with_an_eligible_attack_card(self):
        for engine in (GameEngine(), GameEngine2v2()):
            with self.subTest(engine=type(engine).__name__):
                player = self.prepare_engine(engine)
                sapphire = CardInstance('Sapphire')
                attack = CardInstance('test:sapphire_attack')
                player.hand.extend([sapphire, attack])

                can_play, reason = engine.can_play_card(0, sapphire)

                self.assertTrue(can_play)
                self.assertEqual(reason, '')
                result = self.play_sapphire(engine, sapphire)
                self.assertTrue(result.get('needs_choice'), result)
                self.assertEqual(result.get('choice_type'), 'choose_card_from_hand')
                self.assertEqual(
                    [card['instance_id'] for card in result.get('hand_cards', [])],
                    [attack.instance_id],
                )

    def test_sapphire_is_playable_with_basic_and_fang(self):
        """The two vanilla attacks must satisfy Sapphire's real card filter."""
        for engine in (GameEngine(), GameEngine2v2()):
            with self.subTest(engine=type(engine).__name__):
                player = self.prepare_engine(engine)
                sapphire = CardInstance('Sapphire')
                basic = CardInstance('Basic')
                fang = CardInstance('Fang')
                player.hand.extend([sapphire, basic, fang])

                can_play, reason = engine.can_play_card(0, sapphire)

                self.assertTrue(can_play, reason)
                self.assertEqual(reason, '')
                self.assertEqual(
                    [card.def_id for card in engine._ocean_sapphire_selectable_attacks(0, sapphire)],
                    ['Basic', 'Fang'],
                )

    def test_valid_sapphire_choice_resumes_once_and_exiles_selected_attack(self):
        engine = GameEngine()
        player = self.prepare_engine(engine)
        sapphire = CardInstance('Sapphire')
        attack = CardInstance('test:sapphire_attack')
        player.hand.extend([sapphire, attack])
        engine._bio_after_card_payment = Mock(wraps=engine._bio_after_card_payment)

        play_result = engine.play_card(0, sapphire.instance_id, target_choice(1))

        self.assertTrue(play_result['success'], play_result)
        self.assertTrue(play_result['needs_choice'])
        self.assertEqual(play_result['choice_type'], 'choose_card_from_hand')
        self.assertIsNotNone(engine.pending_choice)
        self.assertIs(player.find_hand_card(sapphire.instance_id), sapphire)
        self.assertEqual(player.elixir, 10)
        engine._bio_after_card_payment.assert_not_called()

        choice_result = engine.resolve_choice(0, {
            **target_choice(1),
            'target_instance_id': attack.instance_id,
        })

        self.assertTrue(choice_result['success'], choice_result)
        self.assertIsNone(engine.pending_choice)
        self.assertIsNone(player.find_hand_card(sapphire.instance_id))
        self.assertIsNone(player.find_hand_card(attack.instance_id))
        self.assertEqual(player.elixir, 9)
        engine._bio_after_card_payment.assert_called_once()
        self.assertIn(attack.instance_id, [card.instance_id for card in player.exile])
        entries = player.custom_vars.get('auto_play_queue', [])
        self.assertEqual(len(entries), 1)
        self.assertEqual(entries[0]['target_id'], 1)
        self.assertEqual(entries[0]['card_instance_id'], attack.instance_id)

    def test_sapphire_choice_is_queued_before_payment_in_1v1_and_2v2(self):
        for engine in (GameEngine(), GameEngine2v2()):
            with self.subTest(engine=type(engine).__name__):
                player = self.prepare_engine(engine)
                sapphire = CardInstance('Sapphire')
                attack = CardInstance('test:sapphire_attack')
                player.hand.extend([sapphire, attack])
                engine._bio_after_card_payment = Mock(wraps=engine._bio_after_card_payment)

                result = self.play_sapphire(engine, sapphire)

                self.assertTrue(result['success'], result)
                self.assertTrue(result['needs_choice'])
                self.assertEqual(result['choice_type'], 'choose_card_from_hand')
                self.assertEqual(
                    [card['instance_id'] for card in result.get('hand_cards', [])],
                    [attack.instance_id],
                )
                self.assertEqual(player.elixir, 10)
                self.assertIs(player.find_hand_card(sapphire.instance_id), sapphire)
                engine._bio_after_card_payment.assert_not_called()

    def test_automatic_sapphire_keeps_its_selected_player_through_the_hand_picker(self):
        with patch.dict(CARD_DEFS, {'Nitro': self.nitro_def}):
            for mode, enemy, default_enemy in (('1v1', 1, 1), ('2v2', 3, 2)):
                for scenario in ('selected', 'stale', 'missing'):
                    with self.subTest(mode=mode, scenario=scenario):
                        engine = create_live_room_engine(mode)
                        actor = self.prepare_engine(engine)
                        opponent = engine.players[enemy]
                        opponent.elixir = 30
                        sapphire, attack, nitro = CardInstance('Sapphire'), CardInstance('Basic'), CardInstance('Nitro')
                        actor.hand = [sapphire, attack]
                        opponent.hand = [nitro] if scenario == 'selected' else []
                        if scenario == 'stale':
                            opponent.untargetable = 1
                        choice = None if scenario == 'missing' else target_choice(enemy)

                        engine._bio_queue_auto_play(0, sapphire, choice)
                        engine._bio_drain_auto_play_queue()

                        if scenario == 'selected':
                            pending = engine.pending_response
                            self.assertIsNotNone(pending)
                            self.assertEqual(pending['target_player_id'], enemy)
                            self.assertFalse(pending['forced_wait'])
                            self.assertEqual(pending['original_choice']['target_instance_id'], attack.instance_id)
                            self.assertTrue(engine.handle_response(enemy, None)['success'])
                            self.assertEqual(actor.custom_vars['auto_play_queue'][0]['target_id'], enemy)
                            self.assertIn(attack, actor.exile)
                        else:
                            self.assertIsNone(engine.pending_response)
                            self.assertEqual((actor.elixir, actor.hand), (10, [sapphire, attack]))
                            self.assertFalse(actor.custom_vars.get('auto_play_queue'))
                            if scenario == 'missing':
                                pending = engine.pending_choice
                                self.assertIsNotNone(pending)
                                self.assertEqual(pending['choice_type'], 'choose_card_from_hand')
                                self.assertEqual(pending['original_choice']['target_player'], default_enemy)
                            else:
                                self.assertIsNone(engine.pending_choice)

    def test_team_sapphire_revalidates_supplied_target_before_opening_or_paying(self):
        for scenario in ('stale', 'dead', 'out_of_range', 'target_only', 'choice_only'):
            with self.subTest(scenario=scenario):
                engine = create_live_room_engine('2v2')
                actor = self.prepare_engine(engine)
                sapphire, attack = CardInstance('Sapphire'), CardInstance('Basic')
                actor.hand = [sapphire, attack]
                target_id = 3
                if scenario == 'dead':
                    engine.players[target_id].health = 0
                elif scenario == 'out_of_range':
                    target_id = len(engine.players)
                else:
                    engine.players[target_id].untargetable = 1

                positional_target = target_id
                choice = target_choice(target_id)
                if scenario == 'choice_only':
                    positional_target = -1
                    choice = {'target_id': str(target_id)}
                if scenario != 'target_only':
                    choice['target_instance_id'] = attack.instance_id

                result = engine.play_card(0, sapphire.instance_id, positional_target, choice)

                self.assertEqual(result, {'success': False, 'error': '没有可选中的玩家'})
                self.assertEqual((actor.elixir, actor.magic), (10, 10))
                self.assertEqual(actor.hand, [sapphire, attack])
                self.assertIsNone(engine.pending_choice)
                self.assertIsNone(engine.pending_response)
                self.assertIsNone(getattr(engine, 'pending_ally_request', None))
                self.assertFalse(actor.custom_vars.get('auto_play_queue'))

    def test_cancelling_sapphire_does_not_count_as_playing_it(self):
        engine = GameEngine()
        player = self.prepare_engine(engine)
        sapphire = CardInstance('Sapphire')
        attack = CardInstance('test:sapphire_attack')
        player.hand.extend([sapphire, attack])
        engine._bio_after_card_payment = Mock(wraps=engine._bio_after_card_payment)

        engine.play_card(0, sapphire.instance_id, target_choice(1))
        result = engine.resolve_choice(0, {'cancelled': True})

        self.assertFalse(result['success'])
        self.assertTrue(result['cancelled'])
        self.assertIsNone(engine.pending_choice)
        self.assertEqual(player.elixir, 10)
        self.assertIs(player.find_hand_card(sapphire.instance_id), sapphire)
        self.assertEqual(player.cards_played_this_turn.get(sapphire.def_id, 0), 0)
        engine._bio_after_card_payment.assert_not_called()

    def test_sapphire_picker_never_offers_another_players_hand(self):
        engine = GameEngine()
        player = self.prepare_engine(engine)
        sapphire = CardInstance('Sapphire')
        own_attack = CardInstance('test:sapphire_attack')
        enemy_attack = CardInstance('test:sapphire_attack')
        player.hand.extend([sapphire, own_attack])
        engine.players[1].hand.append(enemy_attack)

        result = self.play_sapphire(engine, sapphire)

        self.assertTrue(result.get('needs_choice'), result)
        self.assertEqual(
            [card['instance_id'] for card in result.get('hand_cards', [])],
            [own_attack.instance_id],
        )

    def test_sapphire_rejects_an_attack_from_another_players_hand(self):
        """A submitted foreign card must be refused by the server.

        The shipped data driven picker never offers another player's hand (see
        ``test_sapphire_picker_never_offers_another_players_hand``), but
        ``resolve_choice`` only re-runs ``_card_matches_filter`` on the
        submitted instance id, so it does not re-check ``zone``/``owner``.  The
        stricter guard is therefore asserted through the legacy
        ``choose_ocean_sapphire`` window; ``test:ocean_sapphire`` keeps that
        window but runs the real package mark steps.
        TODO: switch to ``CardInstance('Sapphire')`` once submissions are
        validated against the filter candidate list.
        """
        engine = GameEngine()
        player = self.prepare_engine(engine)
        sapphire = CardInstance('test:ocean_sapphire')
        own_attack = CardInstance('test:sapphire_attack')
        enemy_attack = CardInstance('test:sapphire_attack')
        player.hand.extend([sapphire, own_attack])
        engine.players[1].hand.append(enemy_attack)
        engine._bio_after_card_payment = Mock(wraps=engine._bio_after_card_payment)

        engine.play_card(0, sapphire.instance_id)
        result = engine.resolve_choice(0, {
            'target_player_id': 1,
            'target_instance_id': enemy_attack.instance_id,
        })

        self.assertFalse(result['success'])
        self.assertIn('已失效', result['error'])
        self.assertIsNotNone(engine.pending_choice)
        self.assertEqual(player.elixir, 10)
        self.assertIs(player.find_hand_card(sapphire.instance_id), sapphire)
        engine._bio_after_card_payment.assert_not_called()

    def test_legacy_sapphire_window_still_exiles_the_selected_attack(self):
        engine = GameEngine()
        player = self.prepare_engine(engine)
        sapphire = CardInstance('test:ocean_sapphire')
        attack = CardInstance('test:sapphire_attack')
        player.hand.extend([sapphire, attack])

        engine.play_card(0, sapphire.instance_id)
        result = engine.resolve_choice(0, {
            **target_choice(1),
            'target_instance_id': attack.instance_id,
        })

        self.assertTrue(result['success'], result)
        self.assertIsNone(player.find_hand_card(sapphire.instance_id))
        self.assertIsNone(player.find_hand_card(attack.instance_id))
        self.assertEqual(player.elixir, 8)
        self.assertIn(attack.instance_id, [card.instance_id for card in player.exile])
        entries = player.custom_vars.get('ocean_auto_cards', [])
        self.assertEqual(len(entries), 1)
        self.assertEqual(entries[0]['target_id'], 1)
        self.assertEqual(entries[0]['card_instance_id'], attack.instance_id)

    def test_another_player_cannot_resolve_sapphire_choice(self):
        engine = GameEngine()
        player = self.prepare_engine(engine)
        sapphire = CardInstance('Sapphire')
        attack = CardInstance('test:sapphire_attack')
        player.hand.extend([sapphire, attack])

        engine.play_card(0, sapphire.instance_id, target_choice(1))
        result = engine.resolve_choice(1, {
            **target_choice(1),
            'target_instance_id': attack.instance_id,
        })

        self.assertFalse(result['success'])
        self.assertIn('不是你的选择操作', result['error'])
        self.assertIsNotNone(engine.pending_choice)
        self.assertEqual(player.elixir, 10)
        self.assertIs(player.find_hand_card(sapphire.instance_id), sapphire)


if __name__ == '__main__':
    unittest.main()
