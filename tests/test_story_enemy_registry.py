import unittest

from gtn.content.story import enemy_catalog_v2
from gtn.content.story import enemy_registry
from gtn.content.story import story_content


def effect(effects, kind, **match):
    for item in effects:
        if item.get("type") != kind:
            continue
        if any(item.get(key) != value for key, value in match.items()):
            continue
        return item
    return None


class EnemyRegistryTests(unittest.TestCase):
    def test_legacy_table_is_untouched(self):
        self.assertEqual(story_content.STORY_ENEMIES["soldier_ant"]["max_health"], 56)
        self.assertEqual(story_content.STORY_ENEMIES["soldier_ant"]["moves"][1]["effects"][0]["amount"], 14)

    def test_every_covered_enemy_has_both_health_tiers(self):
        self.assertEqual(enemy_catalog_v2.coverage()["enemies"], 45)
        for enemy_id, entry in enemy_catalog_v2.ENEMIES.items():
            self.assertGreater(int(entry["max_health"]), 0, enemy_id)
            if entry.get("lunatic_max_health"):
                self.assertGreater(int(entry["lunatic_max_health"]), int(entry["max_health"]), enemy_id)

    def test_soldier_ant_numbers_come_from_the_new_sheet(self):
        merged = enemy_registry.redesigned_enemies()
        entry = merged["soldier_ant"]
        self.assertEqual(entry["max_health"], 84)
        self.assertEqual(entry["lunatic_max_health"], 94)
        bash = effect(entry["moves"][1]["effects"], "damage")
        self.assertEqual((bash["amount"], bash["lunatic_amount"]), (18, 22))
        # 「舍身突击」由特性承担，头锤本身不再写 self_damage。
        self.assertIsNone(effect(entry["moves"][1]["effects"], "self_damage"))
        self.assertIn("sacrifice_strike", entry.get("traits") or ())

    def test_summon_cost_uses_the_hp_the_sheet_declares(self):
        hive = enemy_registry.redesigned_enemies()["hive"]
        cost = effect(hive["moves"][0]["effects"], "self_damage")
        self.assertEqual(cost["amount"], 50)

    def test_traits_and_scripts_follow_the_new_table(self):
        merged = enemy_registry.redesigned_enemies()
        for enemy_id, entry in merged.items():
            base = story_content.STORY_ENEMIES[enemy_id]
            override = enemy_catalog_v2.ENEMIES.get(enemy_id) or {}
            expected = enemy_registry.canonical_traits(
                override.get("traits") or base.get("traits") or ()
            )
            self.assertEqual(tuple(entry["traits"] or ()), expected, enemy_id)
            self.assertEqual(entry["script"], base.get("script"), enemy_id)
            # v2 按新表重写技能列表：可能更少（白蚁丘只剩「号令」），也可能更多（重构机补上雷神之锤）。
            self.assertTrue(entry["moves"], enemy_id)

    def test_only_the_three_shipping_biomes_are_overridden(self):
        merged = enemy_registry.redesigned_enemies()
        self.assertNotIn("desert_centipede", merged)
        self.assertNotIn("ocean_whale", merged)

    def test_every_move_still_carries_effects(self):
        merged = enemy_registry.redesigned_enemies()
        for enemy_id, entry in merged.items():
            base = story_content.STORY_ENEMIES[enemy_id]
            for index, move in enumerate(entry["moves"]):
                self.assertTrue(move["name"].get("zh"), (enemy_id, index))
                if enemy_id == "mechanical_flower":
                    continue
                self.assertTrue(move["effects"], (enemy_id, index))
                for item in move["effects"]:
                    self.assertIn("type", item, (enemy_id, index))

    def test_registry_switches_with_the_run_version(self):
        self.assertEqual(enemy_registry.active_version(), 1)
        self.assertEqual(enemy_registry.ENEMIES["soldier_ant"]["max_health"], 56)
        token = enemy_registry.activate(2)
        try:
            self.assertEqual(enemy_registry.ENEMIES["soldier_ant"]["max_health"], 84)
        finally:
            enemy_registry.deactivate(token)
        self.assertEqual(enemy_registry.ENEMIES["soldier_ant"]["max_health"], 56)

    def test_engine_reads_the_registry(self):
        import inspect

        from gtn.rules import story_engine

        self.assertIs(story_engine.STORY_ENEMIES, enemy_registry.ENEMIES)
        source = inspect.getsource(story_engine)
        for needle in (
            "from gtn.content.story import enemy_registry as _enemy_registry",
            "STORY_ENEMIES = _enemy_registry.ENEMIES",
            "enemy_token = _enemy_registry.activate(version)",
            "_enemy_registry.deactivate(enemy_token)",
        ):
            self.assertIn(needle, source)


if __name__ == "__main__":
    unittest.main()
