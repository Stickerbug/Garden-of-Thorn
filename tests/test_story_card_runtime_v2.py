import pathlib
import re
import sys
import unittest

ROOT = pathlib.Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from gtn.content.story.card_catalog_v2 import CARDS, CARDS_BY_ID
from gtn.content.story import card_runtime_v2
from gtn.content.story.card_runtime_v2 import PENDING, RUNTIME, build_cards, coverage


def engine_ops():
    source = (ROOT / "gtn" / "rules" / "story_engine.py").read_text(encoding="utf-8")
    return set(re.findall(r"effect_type\s*==\s*[\"']([a-z_]+)[\"']", source))


def collect_ops(effects):
    ops = []
    for effect in effects or ():
        if isinstance(effect, dict) and effect.get("type"):
            ops.append(effect["type"])
    return ops


class CardRuntimeTests(unittest.TestCase):
    def test_catalog_and_runtime_ids_agree(self):
        catalog_ids = {card["id"] for card in CARDS}
        self.assertEqual(set(RUNTIME) - catalog_ids, set())
        self.assertEqual(set(PENDING) - catalog_ids, set())

    def test_every_catalog_card_is_either_runtime_or_pending(self):
        catalog_ids = {card["id"] for card in CARDS}
        implemented = set(RUNTIME)
        pending = set(PENDING)
        self.assertEqual(implemented & pending, set())
        self.assertEqual(implemented | pending, catalog_ids)

    def test_runtime_effects_use_real_engine_ops(self):
        known = engine_ops()
        self.assertGreater(len(known), 100)
        unknown = set()
        for card_id, runtime in RUNTIME.items():
            for effects in (runtime.get("effects"), (runtime.get("upgrade") or {}).get("effects")):
                for op in collect_ops(effects):
                    if op not in known:
                        unknown.add((card_id, op))
        self.assertEqual(unknown, set(), f"unknown effect ops: {sorted(unknown)}")

    def test_runtime_targets_and_types(self):
        valid_targets = {"enemy", "self", "all", "none"}
        # 风这类牌的正文只有 [闪击]，本身没有主效果，允许 effects 为空。
        flash_only = {"wind"}
        for card_id, runtime in RUNTIME.items():
            self.assertIn(runtime.get("target"), valid_targets, card_id)
            if card_id in flash_only:
                self.assertFalse(runtime.get("effects"), card_id)
            else:
                self.assertTrue(runtime.get("effects"), card_id)
            upgrade = runtime.get("upgrade") or {}
            if "effects" in upgrade and card_id not in flash_only:
                self.assertTrue(upgrade["effects"], card_id)
            if "cost_e" in upgrade:
                self.assertIsInstance(upgrade["cost_e"], int)

    def test_build_cards_shape_matches_story_cards(self):
        cards = build_cards()
        self.assertGreater(len(cards), 30)
        for card_id, definition in cards.items():
            self.assertEqual(definition["name"]["zh"], CARDS_BY_ID[card_id]["name_cn"])
            self.assertEqual(definition["name"]["en"], CARDS_BY_ID[card_id]["name_en"])
            self.assertEqual(definition["cost_e"], CARDS_BY_ID[card_id]["cost_e"])
            self.assertEqual(definition["cost_m"], CARDS_BY_ID[card_id]["cost_m"])
            self.assertEqual(definition["type"], CARDS_BY_ID[card_id]["type"])
            expected_owner = (
                "neutral" if CARDS_BY_ID[card_id]["pool"] == "neutral" else "primary"
            )
            self.assertEqual(definition["owner"], expected_owner)
            self.assertIn(definition["target"], {"enemy", "self", "all", "none"})
            if card_id == "wind":
                self.assertEqual(definition["effects"], [])
            else:
                self.assertTrue(definition["effects"])
            self.assertIn("description", definition)
            self.assertIn("upgrade", definition)

    def test_coverage_partitions_all_ninety_six_cards(self):
        report = coverage()
        covered = set(report["implemented"]) | set(report["pending"])
        self.assertEqual(covered, {card["id"] for card in CARDS})
        self.assertEqual(set(report["implemented"]) & set(report["pending"]), set())
        self.assertEqual(len(report["implemented"]) + len(report["pending"]), 96)

    def test_pending_entries_explain_the_missing_primitive(self):
        empty = [card_id for card_id in PENDING if len(PENDING[card_id].strip()) < 8]
        self.assertEqual(empty, [])

    def test_story_cards_still_ships_the_legacy_table(self):
        from gtn.content.story import story_content

        self.assertEqual(len(story_content.STORY_CARDS), 231)
        self.assertNotIn("prism_stone", story_content.STORY_CARDS)

    def test_registry_switches_tables_per_version(self):
        from gtn.content.story import card_registry, story_content

        self.assertEqual(card_registry.active_version(), 0)
        self.assertIs(card_registry.active_cards(), story_content.STORY_CARDS)
        self.assertIn("basic", card_registry.STORY_CARDS)
        self.assertNotIn("sunflower", card_registry.STORY_CARDS)

        token = card_registry.activate(2)
        try:
            self.assertEqual(card_registry.active_version(), 2)
            self.assertIs(card_registry.active_cards(), card_registry.redesigned_cards())
            self.assertIn("sunflower", card_registry.STORY_CARDS)
            self.assertEqual(len(card_registry.STORY_CARDS), len(build_cards()))
        finally:
            card_registry.deactivate(token)

        self.assertEqual(card_registry.active_version(), 0)
        self.assertNotIn("sunflower", card_registry.STORY_CARDS)

    def test_story_action_activates_the_version_from_state(self):
        from gtn.content.story import card_registry
        from gtn.rules import story_engine

        seen = {}
        original = story_engine._apply_story_action

        def spy(state, action_type, payload, seed):
            seen["version"] = card_registry.active_version()
            seen["has_sunflower"] = "sunflower" in card_registry.STORY_CARDS
            raise RuntimeError("stop")

        story_engine._apply_story_action = spy
        try:
            with self.assertRaises(RuntimeError):
                story_engine.apply_story_action({"card_rules_version": 2}, "noop", {}, 1)
        finally:
            story_engine._apply_story_action = original

        self.assertEqual(seen["version"], 2)
        self.assertTrue(seen["has_sunflower"])
        self.assertEqual(card_registry.active_version(), 0)


if __name__ == "__main__":
    unittest.main()
