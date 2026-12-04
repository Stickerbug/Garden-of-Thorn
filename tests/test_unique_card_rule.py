import json
import shutil
import subprocess
import tempfile
import unittest
import zipfile
from pathlib import Path

from cards import (
    CARD_DEFS,
    CardDef,
    CardInstance,
)
from game_engine import EquipmentInstance, GameEngine
from game_engine_2v2 import GameEngine2v2
from gtn.rules.formal_logic_runtime import start_formal_logic_actions
from mod_runtime_v2 import run_v2_event


ROOT = Path(__file__).resolve().parents[1]
UNIQUE_ID = 'test:unique_rule_card'
VOID_ID = 'test:unique_rule_void'
NORMAL_ID = 'test:unique_rule_normal'


def make_def(def_id, *, flags=(), legacy_id='', count=4):
    card_def = CardDef(
        def_id,
        def_id,
        def_id,
        1,
        0,
        'bloom',
        count,
        'Common',
        '',
        '',
        flags=set(flags),
    )
    card_def.legacy_id = legacy_id
    card_def.v2_resource = {
        'id': 'void:void' if def_id == VOID_ID else def_id,
        'legacy_id': legacy_id,
    }
    return card_def


class UniqueCardRuleTests(unittest.TestCase):
    def setUp(self):
        self.test_defs = {
            UNIQUE_ID: make_def(UNIQUE_ID, flags={'unique'}),
            VOID_ID: make_def(
                VOID_ID,
                flags={'self_only'},
                legacy_id='Void',
                count=0,
            ),
            NORMAL_ID: make_def(NORMAL_ID),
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
    def prepare_engine(engine_class=GameEngine):
        engine = engine_class()
        for player in engine.players:
            player.hand = []
            player.deck = []
            player.discard = []
            player.exile = []
            player.equipment = []
            player.elixir = 50
            player.magic = 50
        return engine

    def test_bandage_package_marks_the_card_unique(self):
        package = ROOT / 'mods' / 'Vanilla Cards.gtnmod'
        with zipfile.ZipFile(package) as archive:
            document = json.loads(archive.read('mod.json').decode('utf-8'))
        bandage = next(
            card
            for card in document['registries']['cards']
            if card.get('id') == 'vanilla:bandage'
        )
        self.assertIn('exile', bandage['flags'])
        self.assertIn('unique', bandage['flags'])

    def test_owned_unique_card_is_removed_from_later_draft_options(self):
        for engine_class in (GameEngine, GameEngine2v2):
            with self.subTest(engine=engine_class.__name__):
                engine = self.prepare_engine(engine_class)
                engine.phase = 'draft'
                engine.player_draft_started[0] = True
                engine.draft_pool = [CardInstance(UNIQUE_ID), CardInstance(NORMAL_ID)]
                engine.draft_picks[0] = [UNIQUE_ID]
                engine.draft_type_order = ['bloom', 'bloom']

                engine._generate_draft_options_for_player(0)

                self.assertNotIn(
                    UNIQUE_ID,
                    {card.def_id for card in engine.draft_options[0]},
                )

    def test_stale_or_forged_duplicate_unique_draft_pick_is_rejected(self):
        for engine_class in (GameEngine, GameEngine2v2):
            with self.subTest(engine=engine_class.__name__):
                engine = self.prepare_engine(engine_class)
                engine.phase = 'draft'
                engine.player_draft_started[0] = True
                engine.draft_picks[0] = [UNIQUE_ID]
                engine.draft_options[0] = [CardInstance(UNIQUE_ID)]
                engine.draft_type_order = ['bloom', 'bloom']

                result = engine.draft_pick(0, UNIQUE_ID)

                if isinstance(result, dict):
                    self.assertFalse(result.get('success'), result)
                else:
                    self.assertFalse(result)
                self.assertEqual([UNIQUE_ID], engine.draft_picks[0])

    def test_mimic_rejects_unique_target_and_offers_other_cards(self):
        for engine_class in (GameEngine, GameEngine2v2):
            with self.subTest(engine=engine_class.__name__):
                engine = self.prepare_engine(engine_class)
                engine.phase = 'action'
                engine.current_player = 0
                player = engine.players[0]
                target = CardInstance(UNIQUE_ID)
                mimic = CardInstance('Mimic')
                player.hand = [mimic, target, CardInstance(NORMAL_ID)]
                choice = {'target_instance_id': target.instance_id}
                if engine_class is GameEngine2v2:
                    result = engine.play_card(0, mimic.instance_id, 0, choice)
                    if result.get('needs_response'):
                        result = engine.resolve_forced_response()
                else:
                    result = engine.play_card(0, mimic.instance_id, choice)
                self.assertTrue(result['success'], result)

                self.assertTrue(result['needs_choice'], result)
                self.assertEqual([NORMAL_ID], [item['def_id'] for item in result['hand_cards']])
                self.assertIn(mimic, player.hand)
                self.assertEqual(
                    1,
                    sum(card.def_id == UNIQUE_ID for card in player.hand),
                )
                expected_void_id = engine._void_resolve_card_def_id('void:void')
                self.assertEqual(0, sum(card.def_id == expected_void_id for card in player.hand))
                self.assertEqual([], [card.def_id for card in player.deck])
                self.assertEqual(0, sum(card.def_id == UNIQUE_ID for card in player.exile))

    def test_forced_copy_detects_unique_card_in_every_owned_zone(self):
        for zone_name in ('hand', 'deck', 'discard', 'exile', 'equipment'):
            with self.subTest(zone=zone_name):
                engine = self.prepare_engine()
                player = engine.players[0]
                original = CardInstance(UNIQUE_ID)
                if zone_name == 'equipment':
                    player.equipment = [EquipmentInstance(original, 0)]
                else:
                    getattr(player, zone_name).append(original)
                copied = original.copy()

                engine._add_forced_copy_to_hand(0, copied)

                # 2026-10-19 设计：副本被放逐（原区域中的那张保留），虚空加入手中
                self.assertNotIn(copied, player.hand)
                self.assertIn(copied, player.exile)
                expected_void_id = engine._void_resolve_card_def_id('void:void')
                self.assertEqual(1, sum(1 for card in player.hand if card.def_id == expected_void_id))

    def test_normal_duplicate_generation_is_rejected_without_void_or_exile(self):
        engine = self.prepare_engine()
        player = engine.players[0]
        original = CardInstance(UNIQUE_ID)
        generated = CardInstance(UNIQUE_ID)
        player.discard.append(original)
        player.hand.append(generated)

        accepted = engine._enforce_unique_cards_for_player(0, preferred_card=generated)

        # 2026-10-19 设计：重复唯一牌→副本放逐+虚空加入手中
        self.assertFalse(accepted)
        self.assertNotIn(generated, player.hand)
        self.assertIn(original, player.discard)
        self.assertIn(generated, player.exile)
        self.assertTrue(any(card.def_id == engine._void_resolve_card_def_id('void:void') for card in player.hand))

    def test_normal_hand_generation_rejects_duplicate_before_enter_hand_event(self):
        engine = self.prepare_engine()
        player = engine.players[0]
        player.discard.append(CardInstance(UNIQUE_ID))
        entered = []
        player._enter_hand_callback = lambda player_id, card: entered.append((player_id, card.def_id))

        engine._run_effect_list(0, None, [
            {'op': 'create_card', 'target': 'self', 'card': UNIQUE_ID, 'zone': 'hand'},
        ], None, {})

        self.assertEqual([], entered)
        self.assertFalse(any(card.def_id == UNIQUE_ID for card in player.hand))
        self.assertEqual(1, sum(card.def_id == UNIQUE_ID for card in player.discard))

    def test_v2_move_preserves_forced_duplicates_but_create_rejects_a_new_one(self):
        engine = self.prepare_engine()
        player = engine.players[0]
        original = CardInstance(UNIQUE_ID)
        forced_copy = original.copy()
        player.discard.append(original)
        player.hand.append(forced_copy)
        context = {'source_player': 0, 'card': forced_copy}

        moved = run_v2_event(
            engine,
            context,
            {'steps': [{'op': 'move_card', 'card': 'current_card', 'owner': 'source', 'to': 'deck'}]},
        )

        self.assertTrue(moved.get('success'), moved)
        self.assertIn(original, player.discard)
        self.assertIn(forced_copy, player.deck)
        self.assertEqual(2, sum(card.def_id == UNIQUE_ID for card in [*player.deck, *player.discard]))

        entered = []
        player._enter_hand_callback = lambda player_id, card: entered.append((player_id, card.def_id))
        created = run_v2_event(
            engine,
            context,
            {'steps': [{'op': 'create_card', 'card': UNIQUE_ID, 'target': 'source', 'zone': 'hand'}]},
        )

        self.assertTrue(created.get('success'), created)
        self.assertEqual([], entered)
        self.assertFalse(any(card.def_id == UNIQUE_ID for card in player.hand))
        self.assertEqual(2, sum(card.def_id == UNIQUE_ID for card in [*player.deck, *player.discard]))

    def test_formal_logic_forced_snapshot_copy_uses_unique_penalty(self):
        engine = self.prepare_engine()
        player = engine.players[0]
        original = CardInstance(UNIQUE_ID)
        player.exile.append(original)

        result = start_formal_logic_actions(
            engine,
            0,
            [{
                'op': 'create_card',
                'snapshot': original.to_dict(),
                'owner_id': 0,
                'zone': 'discard',
                'trigger_hand': False,
                'forced_copy': True,
                'save_as': 'formal_copy',
            }],
        )

        self.assertTrue(result.get('success'), result)
        # 2026-10-19 设计：强制副本被放逐（原有1张+副本共2张），虚空加入手中
        self.assertEqual(2, sum(card.def_id == UNIQUE_ID for card in player.exile))
        self.assertEqual(0, sum(card.def_id == UNIQUE_ID for card in player.discard))
        expected_void_id = engine._void_resolve_card_def_id('void:void')
        self.assertEqual([expected_void_id], [card.def_id for card in player.hand])
        self.assertEqual([], [card.def_id for card in player.deck])

    def test_create_card_can_apply_the_duplicate_penalty_to_each_new_instance(self):
        engine = self.prepare_engine()
        player = engine.players[0]
        player.equipment.append(EquipmentInstance(CardInstance(UNIQUE_ID), 0))

        engine._run_effect_list(0, None, [{
            'op': 'create_card', 'card': UNIQUE_ID, 'zone': 'deck', 'amount': 2,
            'on_duplicate': 'penalty',
        }], None, {})

        expected_void_id = engine._void_resolve_card_def_id('void:void')
        # 2026-10-19 设计：副本放逐，虚空加入手中（各2张）
        self.assertEqual(0, sum(card.def_id == UNIQUE_ID for card in player.deck))
        self.assertEqual(2, sum(card.def_id == UNIQUE_ID for card in player.exile))
        self.assertEqual(2, sum(card.def_id == expected_void_id for card in player.hand))

    def test_global_enforcement_exiles_duplicates_in_active_zones_for_both_engines(self):
        for engine_class in (GameEngine, GameEngine2v2):
            with self.subTest(engine=engine_class.__name__):
                engine = self.prepare_engine(engine_class)
                player = engine.players[0]
                keep = CardInstance(UNIQUE_ID)
                player.hand = [keep, CardInstance(UNIQUE_ID), CardInstance(NORMAL_ID), CardInstance(NORMAL_ID)]
                player.deck = [CardInstance(UNIQUE_ID)]
                player.discard = [CardInstance(UNIQUE_ID)]
                player.equipment = [EquipmentInstance(CardInstance(UNIQUE_ID), 0)]

                engine._enforce_unique_cards_for_all()

                active_cards = [
                    *player.hand,
                    *player.deck,
                    *player.discard,
                    *(eq.card_instance for eq in player.equipment),
                ]
                self.assertEqual([keep], [card for card in active_cards if card.def_id == UNIQUE_ID])
                self.assertEqual(4, sum(card.def_id == UNIQUE_ID for card in player.exile))
                self.assertEqual(4, sum(card.def_id == engine._void_resolve_card_def_id('void:void') for card in player.hand))
                self.assertEqual(2, sum(card.def_id == NORMAL_ID for card in player.hand))

                # 已放逐的副本是处理结果，不应在下次全局检查时再次触发补偿。
                engine._enforce_unique_cards_for_all()
                self.assertEqual(4, sum(card.def_id == UNIQUE_ID for card in player.exile))
                self.assertEqual(4, sum(card.def_id == engine._void_resolve_card_def_id('void:void') for card in player.hand))

    def test_snapshot_duplicate_with_same_instance_id_exiles_the_actual_copy(self):
        engine = self.prepare_engine()
        player = engine.players[0]
        original = CardInstance(UNIQUE_ID)
        snapshot_copy = CardInstance.from_dict(original.to_dict())
        self.assertEqual(original.instance_id, snapshot_copy.instance_id)
        player.hand = [original, snapshot_copy]

        engine._enforce_unique_cards_for_all()

        self.assertEqual([original], [card for card in player.hand if card.def_id == UNIQUE_ID])
        self.assertTrue(any(card is snapshot_copy for card in player.exile))
        self.assertFalse(any(card is original for card in player.exile))
        self.assertEqual(1, sum(card.def_id == engine._void_resolve_card_def_id('void:void') for card in player.hand))

if __name__ == '__main__':
    unittest.main()
