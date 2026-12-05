"""第 8 批卡牌：收尾 5 张，卡表覆盖达到 96/96。"""

from __future__ import annotations

import inspect
import unittest

from gtn.content.story import card_catalog_v2, card_registry, card_runtime_v2
from gtn.rules import story_cards, story_engine


BATCH8 = ("ankh", "assembler", "dry_grass", "mjolnir", "sewage")


class Batch8CoverageTests(unittest.TestCase):
    def test_every_card_is_implemented(self) -> None:
        coverage = card_runtime_v2.coverage()
        self.assertEqual(coverage["pending"], [])
        self.assertEqual(len(coverage["implemented"]), 96)
        self.assertEqual(set(coverage["implemented"]), {entry["id"] for entry in card_catalog_v2.CARDS})

    def test_batch8_cards_present(self) -> None:
        coverage = card_runtime_v2.coverage()
        self.assertEqual([card for card in BATCH8 if card not in coverage["implemented"]], [])

    def test_new_ops_exist_in_the_engine(self) -> None:
        source = inspect.getsource(story_engine)
        missing = [
            name
            for name in ("replay_last_turn_cards", "trigger_hand_flash")
            if f"effect_type == '{name}'" not in source
        ]
        self.assertEqual(missing, [])

    def test_engine_tracks_last_turn_play_order(self) -> None:
        source = inspect.getsource(story_engine)
        self.assertIn("combat['last_turn_played_def_ids'] = list(", source)
        self.assertIn("combat['played_this_turn_def_ids'] = []", source)


class Batch8CardTests(unittest.TestCase):
    def test_ankh_replays_last_turn_cards(self) -> None:
        base = card_runtime_v2.RUNTIME["ankh"]["effects"][0]
        upgraded = card_runtime_v2.RUNTIME["ankh"]["upgrade"]["effects"][0]
        self.assertEqual(base, {"type": "replay_last_turn_cards", "amount": 2})
        self.assertEqual(upgraded["amount"], 3)

    def test_assembler_offers_three_generated_cards(self) -> None:
        base = card_runtime_v2.RUNTIME["assembler"]["effects"][0]
        upgraded = card_runtime_v2.RUNTIME["assembler"]["upgrade"]["effects"][0]
        self.assertEqual(base["type"], "choose_cards")
        self.assertEqual((base["sample"]["count"], base["amount"]), (3, 1))
        self.assertTrue(upgraded["sample"]["upgraded"])

    def test_dry_grass_triggers_a_hand_flash(self) -> None:
        effects = card_runtime_v2.RUNTIME["dry_grass"]["effects"]
        self.assertEqual(effects[0], {"type": "gain_shield", "amount": 2})
        self.assertEqual(effects[1], {"type": "trigger_hand_flash"})

    def test_sewage_makes_the_turn_free(self) -> None:
        effects = card_runtime_v2.RUNTIME["sewage"]["effects"]
        self.assertEqual(effects[0], {"type": "temporary_effect", "script": "sewage"})
        self.assertEqual(card_runtime_v2.RUNTIME["sewage"]["upgrade"]["cost_e"], 0)

    def test_mjolnir_keeps_its_infinite_formula(self) -> None:
        formula = card_runtime_v2.RUNTIME["mjolnir"]["upgrade"]["infinite_formula"]
        self.assertEqual((formula["kind"], formula["base"], formula["per"]), ("damage", 22, 8))

        definition = card_runtime_v2.build_cards()["mjolnir"]
        self.assertIn("infinite_formula", definition["upgrade"])

    def test_mjolnir_upgrade_scales_damage(self) -> None:
        token = card_registry.activate(2)
        try:
            values = story_cards._card_values(
                {"def_id": "mjolnir", "instance_id": "test-1", "upgraded": True}
            )
        finally:
            card_registry.deactivate(token)
        self.assertEqual(values["effects"][0]["amount"], 30)


if __name__ == "__main__":
    unittest.main()
