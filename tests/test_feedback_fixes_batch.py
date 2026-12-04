"""反馈修复批次：日志占位符（#150）、魔法叶可选中自己（#146）、生化状态中文（#159）。"""

import json
import re
import unittest
import zipfile
from pathlib import Path
from unittest.mock import patch

from cards import CARD_DEFS, CardDef, CardInstance
from game_engine import EquipmentInstance, GameEngine
from game_engine_2v2 import GameEngine2v2
from mod_loader import load_mod

from gtn.rules import official_statuses


ROOT = Path(__file__).resolve().parents[1]
VANILLA_PACKAGE = ROOT / 'mods' / 'Vanilla Cards.gtnmod'
BIO_PACKAGE = ROOT / 'mods' / 'Bio Cards Addition.gtnmod'


class LogPlaceholderGuardTests(unittest.TestCase):
    def test_unresolved_placeholder_never_reaches_the_battle_log(self):
        """反馈 #150：模板占位符没被替换时，战报里不该出现 `{target}`。"""
        engine = GameEngine()
        engine.log_msg('{target}将1张[[card:Void]]加入手中')
        self.assertTrue(engine.log)
        self.assertFalse(any('{' in line for line in engine.log))
        self.assertIn('将1张', engine.log[-1])

    def test_create_card_formats_its_log_template(self):
        pack = load_mod(str(VANILLA_PACKAGE), resolve_assets=False)
        basic = next(card.to_card_def() for card in pack.cards if card.id == 'Basic')
        with patch.dict(CARD_DEFS, {'Basic': basic}):
            engine = GameEngine()
            engine._run_effect_list(0, None, [{
                'op': 'create_card', 'card': 'vanilla:basic', 'target': 1, 'zone': 'hand',
                'log': '{target}获得{amount}张{name}',
            }], None, {})
        self.assertIn(f'{engine.pn(1)}获得1张{basic.name_cn}', engine.log[-1])

    def test_official_mod_logs_have_no_raw_braces_left(self):
        pattern = re.compile(r'\{[A-Za-z_][A-Za-z0-9_]*\}')
        for package in sorted((ROOT / 'mods').glob('*.gtnmod')):
            with zipfile.ZipFile(package) as archive:
                data = json.loads(archive.read('mod.json').decode('utf-8'))
            engine = GameEngine()
            for text in _iter_log_templates(data):
                engine.log_msg(text)
            for line in engine.log:
                self.assertIsNone(pattern.search(line), f'{package.name}: {line}')


def _iter_log_templates(node):
    if isinstance(node, dict):
        for key in ('log', 'message'):
            value = node.get(key)
            if isinstance(value, str) and value:
                yield value
        for value in node.values():
            yield from _iter_log_templates(value)
    elif isinstance(node, list):
        for value in node:
            yield from _iter_log_templates(value)


class VanillaLeafTriggerTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.mod = load_mod(str(VANILLA_PACKAGE))
        if cls.mod.errors:
            raise AssertionError(cls.mod.errors)
        cls.card_defs = {card.id: card.to_card_def() for card in cls.mod.cards}

    def test_golden_leaf_draws_to_the_chosen_players_hand_limit(self):
        with patch.dict(CARD_DEFS, {'GoldenLeaf': self.card_defs['GoldenLeaf']}):
            for engine_type, other_seat in ((GameEngine, 1), (GameEngine2v2, 2)):
                for target_id in (0, other_seat):
                    with self.subTest(engine=engine_type.__name__, target_id=target_id):
                        engine = engine_type()
                        engine.current_player = 0
                        owner, target = engine.players[0], engine.players[target_id]
                        owner.hand = [CardInstance('Basic')]
                        target.hand = [CardInstance('Basic') for _ in range(3)]
                        target.deck = [CardInstance('Basic') for _ in range(12)]
                        if target_id != 0:
                            bonus_leaf = CardInstance('GoldenLeaf')
                            target.equipment = [EquipmentInstance(bonus_leaf, target_id)]
                        leaf = CardInstance('GoldenLeaf')
                        equipment = EquipmentInstance(leaf, 0)
                        equipment.turns_equipped = 1
                        equipment.effect_target = other_seat if target_id == 0 else 0
                        owner.equipment = [equipment]

                        result = engine.use_trigger(0, leaf.instance_id, target_player_id=target_id)

                        self.assertTrue(result['success'], result)
                        self.assertEqual(owner.equipment, [])
                        self.assertEqual(len(target.hand), target.hand_limit())
                        self.assertEqual(len(target.deck), 12 - (target.hand_limit() - 3))
                        if target_id != 0:
                            self.assertEqual(len(owner.hand), 1)
                            self.assertEqual(target.hand_limit(), owner.hand_limit() + 1)

    def test_equipment_trigger_allows_self_target(self):
        """反馈 #146：魔法叶牌面写「选择一个目标」，就不能只允许敌方。"""
        leaf = self.card_defs['MagicLeaf']
        self.assertTrue((leaf.v2_resource or {}).get('trigger_allow_self'))
        with patch.dict(CARD_DEFS, {'MagicLeaf': leaf}):
            for engine_type, target in ((GameEngine, 0), (GameEngine2v2, 1)):
                with self.subTest(engine=engine_type.__name__):
                    engine = engine_type()
                    player = engine.players[0]
                    player.magic = 4
                    card = CardInstance('MagicLeaf')
                    equipment = EquipmentInstance(card, 0)
                    equipment.turns_equipped = 1
                    player.equipment = [equipment]
                    health = engine.players[target].health

                    result = engine.use_trigger(0, card.instance_id, target_player_id=target)

                    self.assertTrue(result['success'], result)
                    self.assertLess(engine.players[target].health, health)
                    self.assertEqual((player.magic, equipment.uses_this_turn), (1, 1))
                    self.assertIsNone(getattr(engine, 'pending_ally_request', None))

    def test_2v2_trigger_respects_blocked_targets(self):
        engine = GameEngine2v2()
        player = engine.players[0]
        player.magic = 4
        player.custom_vars['bio_job_application_active'] = [2]
        with patch.dict(CARD_DEFS, {'MagicLeaf': self.card_defs['MagicLeaf']}):
            card = CardInstance('MagicLeaf')
            equipment = EquipmentInstance(card, 0)
            equipment.turns_equipped = 1
            player.equipment = [equipment]

            result = engine.use_trigger(0, card.instance_id, target_player_id=2)

        self.assertEqual(result, {'success': False, 'error': '没有可选中的玩家'})
        self.assertEqual(player.equipment, [equipment])
        self.assertEqual((player.magic, equipment.uses_this_turn), (4, 0))

    def test_english_text_matches_the_numbers(self):
        with zipfile.ZipFile(VANILLA_PACKAGE) as archive:
            data = json.loads(archive.read('mod.json').decode('utf-8'))
        leaf = next(
            card for card in (data.get('registries') or {}).get('cards') or []
            if str(card.get('legacy_id')) == 'MagicLeaf'
        )
        text = str(leaf.get('effect_text_en') or '')
        self.assertIn('8D', text)
        self.assertNotIn('12D', text)
        self.assertIn('3M', text)
        self.assertNotIn('4M', text)


class ManualEquipmentTriggerTests(unittest.TestCase):
    @staticmethod
    def definition(event):
        return CardDef('test:manual_trigger', 'Test trigger', '测试装备', 0, 0, 'root', 1,
                       'Common', '', '', trigger_cost_e=1, trigger_cost_m=1,
                       v2_events={'on_equipment_trigger': event})

    def test_unmatched_trigger_condition_does_not_destroy_equipment(self):
        definition = self.definition({'ready_turns': 0, 'require': {'damage_kind': 'attack'}, 'steps': []})
        with patch.dict(CARD_DEFS, {definition.id: definition}):
            engine = GameEngine2v2()
            owner = engine.players[0]
            owner.elixir = owner.magic = 2
            card = CardInstance(definition.id)
            equipment = EquipmentInstance(card, 0)
            owner.equipment = [equipment]

            result = engine.use_trigger(0, card.instance_id, target_player_id=2)

        self.assertTrue(result['success'], result)
        self.assertEqual(owner.equipment, [equipment])
        self.assertTrue(any('触发测试装备' in line for line in engine.log))

    def test_trigger_response_carries_declared_window_and_pays_once(self):
        definition = self.definition({'ready_turns': 0, 'max_uses_per_turn': 1, 'steps': [
            {'op': 'request_ui', 'component': {'id': 'trigger-probe', 'type': 'confirm', 'controls': [],
                                               'buttons': [{'id': 'ok', 'role': 'confirm'}]}},
            {'op': 'log', 'message': 'trigger probe finished'},
        ]})
        with patch.dict(CARD_DEFS, {definition.id: definition}):
            for engine_type in (GameEngine, GameEngine2v2):
                with self.subTest(engine=engine_type.__name__):
                    engine = engine_type()
                    if engine_type is GameEngine2v2:
                        engine.current_player = 1
                    owner = engine.players[0]
                    owner.elixir = owner.magic = 3
                    card = CardInstance(definition.id)
                    equipment = EquipmentInstance(card, 0)
                    owner.equipment = [equipment]
                    target_id = 2 if engine_type is GameEngine2v2 else 1

                    result = engine.use_trigger(0, card.instance_id, target_player_id=target_id)
                    self.assertTrue(result.get('needs_v2_ui'), result)
                    pending = engine.pending_v2_ui
                    self.assertEqual(pending['player_id'], 0)
                    self.assertTrue(engine.handle_v2_ui_response(0, pending['request_id'], {
                        'button': 'ok', 'values': {},
                    })['success'])
                    again = engine.use_trigger(0, card.instance_id, target_player_id=target_id)

                    self.assertFalse(again['success'])
                    self.assertEqual((owner.elixir, owner.magic, equipment.uses_this_turn), (2, 2, 1))
                    self.assertEqual(engine.log.count('trigger probe finished'), 1)


class BioStatusLocaleTests(unittest.TestCase):
    def test_chinese_locale_covers_every_bio_status(self):
        """反馈 #159 + Round 107 / 批次 DE：生化状态的中文文案由内置表提供。

        以前靠包内 `registries.statuses` + `locales/zh.json`；现在这两处都不再声明，
        文案统一在 `official_statuses.py`（客户端同步表由 sync_core_status_defs 生成）。
        """

        for status_id in ('bio:debt', 'bio:extra_healing', 'bio:shield_conversion'):
            entry = official_statuses.get_status(status_id)
            self.assertIsNotNone(entry)
            for lang in ('zh', 'en', 'fr', 'ja'):
                self.assertTrue(entry['name_i18n'].get(lang), f'{status_id} 缺 {lang} 名字')
                self.assertTrue(entry['desc_i18n'].get(lang), f'{status_id} 缺 {lang} 描述')
        with zipfile.ZipFile(BIO_PACKAGE) as archive:
            data = json.loads(archive.read('mod.json').decode('utf-8'))
        ids = [str(item.get('id')) for item in (data.get('registries') or {}).get('statuses') or []]
        self.assertEqual(ids, [])


if __name__ == '__main__':
    unittest.main()
