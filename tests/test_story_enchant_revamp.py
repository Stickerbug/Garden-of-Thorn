"""附魔书改版（2026-12-04）：数值、注册表切换与下发。

改版表来自 `Garden of Thorn 卡牌数据 (1).xlsx` 的「附魔书设计改版」sheet：29 本，
只有 9 本改了数值/措辞，其余与旧表一致。
"""

import unittest
from pathlib import Path

from gtn.content.story import enchant_catalog_v2, enchant_registry, story_content
from gtn.content.story.story_content import story_content_payload
from gtn.rules import story_engine

ROOT = Path(__file__).resolve().parents[1]

CHANGED = {
    "sharp": 25,
    "protection": 12,
    "efficiency": 2,
    "underwater_rapid_digging": 5,
    "attract_lightning": 25,
    "dense": 40,
    "flame_bonus": 13,
    "strength": 4,
    "thorns": 5,
}

UNCHANGED = {
    "durability": 0,
    "sweeping_blade": 0,
    "armor_break": 0,
    "binding_curse": 0,
    "vanishing_curse": 0,
    "charge": 0,
    "magic_yggdrasil": 8,
    "fall_cushioning": 1,
    "fire_protection": 3,
    "puncture": 0,
    "unlimited": 0,
    "repel": 4,
    "snatch": 0,
    "loyalty": 0,
    "experience_patch": 1,
    "multiple_shots": 1,
    "impact": 2,
    "rapids": 0,
    "wind_blast": 4,
    "warp": 10,
}


class EnchantRevampTests(unittest.TestCase):
    def test_legacy_table_keeps_its_numbers(self):
        legacy = story_content.STORY_ENCHANTMENT_BOOKS
        self.assertEqual(len(legacy), 29)
        self.assertEqual(legacy["sharp"]["amount"], 15)
        self.assertEqual(legacy["dense"]["amount"], 30)
        self.assertEqual(legacy["thorns"]["amount"], 3)

    def test_redesigned_table_matches_the_sheet(self):
        books = enchant_catalog_v2.BOOKS
        self.assertEqual(len(books), 29)
        self.assertEqual(set(books), set(story_content.STORY_ENCHANTMENT_BOOKS))
        for book_id, amount in CHANGED.items():
            self.assertEqual(books[book_id]["amount"], amount, book_id)
        for book_id, amount in UNCHANGED.items():
            self.assertEqual(books[book_id]["amount"], amount, book_id)

    def test_dense_carries_two_heavy(self):
        self.assertEqual(enchant_catalog_v2.BOOKS["dense"]["heavy"], 2)
        self.assertNotIn("heavy", story_content.STORY_ENCHANTMENT_BOOKS["dense"])

    def test_changed_text_mentions_the_new_number(self):
        for book_id, amount in CHANGED.items():
            self.assertIn(str(amount), enchant_catalog_v2.BOOKS[book_id]["description"]["zh"], book_id)

    def test_registry_switches_by_version(self):
        token = enchant_registry.activate(1)
        try:
            self.assertEqual(enchant_registry.BOOKS["sharp"]["amount"], 15)
        finally:
            enchant_registry.deactivate(token)
        token = enchant_registry.activate(2)
        try:
            self.assertEqual(enchant_registry.BOOKS["sharp"]["amount"], 25)
            self.assertEqual(enchant_registry.active_version(), 2)
        finally:
            enchant_registry.deactivate(token)
        self.assertEqual(enchant_registry.BOOKS["sharp"]["amount"], 15)

    def test_engine_reads_the_registry(self):
        self.assertIs(story_engine.STORY_ENCHANTMENT_BOOKS, enchant_registry.BOOKS)
        source = (ROOT / "gtn/rules/story_engine.py").read_text(encoding="utf-8")
        missing = [n for n in (
            "from gtn.content.story import enchant_registry as _enchant_registry",
            "STORY_ENCHANTMENT_BOOKS = _enchant_registry.BOOKS",
            "enchant_token = _enchant_registry.activate(version)",
            "_enchant_registry.deactivate(enchant_token)",
            "heavy = max(0, int(definition.get('heavy') or 1))",
        ) if n not in source]
        self.assertEqual(missing, [])

    def test_payload_ships_both_tables(self):
        payload = story_content_payload(asset_version="test")
        self.assertEqual(len(payload["enchantment_books"]), 29)
        self.assertEqual(len(payload["enchantment_books_v2"]), 29)
        self.assertEqual(payload["enchantment_books"]["sharp"]["amount"], 15)
        self.assertEqual(payload["enchantment_books_v2"]["sharp"]["amount"], 25)
        self.assertEqual(payload["enchantment_books_v2"]["dense"]["heavy"], 2)

    def test_client_switches_books_with_the_run_version(self):
        source = (ROOT / "static/js/story.js").read_text(encoding="utf-8")
        missing = [n for n in (
            "booksLegacy: content.enchantment_books || {}",
            "booksNext: content.enchantment_books_v2",
            "storyContent.enchantment_books = useNext && storyCardTables.booksNext",
        ) if n not in source]
        self.assertEqual(missing, [])

    def test_applying_sharp_grants_the_new_amount(self):
        state = {
            "card_rules_version": 2,
            "phase": "combat",
            "player": {
                "character_id": "common_flower",
                "health": 80,
                "max_health": 80,
                "enchantment_books": [{"book_id": "sharp", "instance_id": "bk-1"}],
            },
            "combat": {
                "turn": "player",
                "pending_card_choice": None,
                "hand": [{"instance_id": "c-1", "def_id": "basic", "upgraded": False, "modifiers": {}}],
                "enemies": [{"id": "e-1", "health": 40}],
            },
        }
        token = enchant_registry.activate(2)
        try:
            story_engine._use_enchantment_book(
                state,
                {"book_instance_id": "bk-1", "selected_card_ids": ["c-1"]},
                7,
                [],
            )
        finally:
            enchant_registry.deactivate(token)
        modifiers = state["combat"]["hand"][0]["modifiers"]
        self.assertEqual(modifiers["damage_bonus"], 25)
        self.assertEqual(modifiers["enchantment_power"], 25)
        self.assertEqual(state["player"]["enchantment_books"], [])

    def test_dense_applies_two_heavy(self):
        state = {
            "card_rules_version": 2,
            "phase": "combat",
            "player": {
                "character_id": "common_flower",
                "health": 80,
                "max_health": 80,
                "enchantment_books": [{"book_id": "dense", "instance_id": "bk-1"}],
            },
            "combat": {
                "turn": "player",
                "pending_card_choice": None,
                "hand": [{"instance_id": "c-1", "def_id": "basic", "upgraded": False, "modifiers": {}}],
                "enemies": [{"id": "e-1", "health": 40}],
            },
        }
        token = enchant_registry.activate(2)
        try:
            story_engine._use_enchantment_book(
                state,
                {"book_instance_id": "bk-1", "selected_card_ids": ["c-1"]},
                7,
                [],
            )
        finally:
            enchant_registry.deactivate(token)
        modifiers = state["combat"]["hand"][0]["modifiers"]
        self.assertEqual(modifiers["damage_bonus"], 40)
        self.assertEqual(modifiers["temporary_heavy"], 2)


if __name__ == "__main__":
    unittest.main()
