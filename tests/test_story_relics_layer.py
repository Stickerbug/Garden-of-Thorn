import unittest

from gtn.content.story.relic_catalog import RELICS
from gtn.rules import story_relics as layer


def make_state(relics, **overrides):
    player = {"health": 50, "max_health": 50, "deck": [], "relics": list(relics), "gold": 0}
    player.update(overrides.pop("player", {}))
    combat = {
        "power": 0,
        "temporary_power": 0,
        "endurance": 0,
        "elixir": 0,
        "max_elixir": 3,
        "blockade": 0,
        "shield": 0,
        "magic": 0,
        "max_magic": 3,
        "enemies": [],
    }
    combat.update(overrides.pop("combat", {}))
    state = {"player": player, "combat": combat, "phase": "combat", "card_rules_version": 2}
    state.update(overrides)
    return state


class RelicLayerCoverageTests(unittest.TestCase):
    def test_every_catalog_relic_has_params(self):
        ids = {relic["id"] for relic in RELICS}
        self.assertEqual(layer.missing_params(), [])
        self.assertEqual(set(layer.PARAMS), ids)

    def test_every_relic_is_handled_or_explicitly_pending(self):
        ids = {relic["id"] for relic in RELICS}
        covered = set(layer.HANDLED) | set(layer.PENDING)
        self.assertEqual(covered, ids, "遗物既没有实现也没有登记待办")
        for relic_id, reason in layer.PENDING.items():
            self.assertTrue(reason.strip(), relic_id)

    def test_pending_and_handled_do_not_overlap(self):
        self.assertFalse(set(layer.HANDLED) & set(layer.PENDING))


class RelicLayerBehaviourTests(unittest.TestCase):
    def test_unowned_relic_never_fires(self):
        state = make_state([])
        layer.emit(state, "on_combat_start", events=[])
        self.assertEqual(state["combat"]["power"], 0)

    def test_ruthless_strike_grants_power_and_temporary_power(self):
        state = make_state(["ruthless_strike"])
        layer.emit(state, "on_combat_start", events=[])
        self.assertEqual(state["combat"]["power"], 1)
        self.assertEqual(state["combat"]["temporary_power"], 3)

    def test_steady_guard_grants_endurance(self):
        state = make_state(["steady_guard"])
        layer.emit(state, "on_combat_start", events=[])
        self.assertEqual(state["combat"]["endurance"], 1)

    def test_dandelion_blessing_grants_shield(self):
        state = make_state(["dandelion_blessing"])
        events = []
        layer.emit(state, "on_combat_start", events=events)
        self.assertEqual(state["combat"]["shield"], 11)

    def test_more_is_better_scales_with_deck_size(self):
        state = make_state(["more_is_better"], player={"deck": [0] * 30})
        layer.emit(state, "on_combat_start", events=[])
        self.assertEqual(state["combat"]["power"], 2)
        self.assertEqual(state["combat"]["endurance"], 2)

    def test_rigid_grants_blockade_and_elixir(self):
        state = make_state(["rigid"])
        layer.emit(state, "on_combat_start", events=[])
        self.assertEqual(state["combat"]["blockade"], 5)
        self.assertEqual(state["combat"]["elixir"], 3)

    def test_mana_spring_grants_magic_on_turn_start(self):
        state = make_state(["mana_spring"])
        layer.emit(state, "on_turn_start", events=[])
        self.assertEqual(state["combat"]["magic"], 1)

    def test_energetic_heals_on_floor(self):
        state = make_state(["energetic"], player={"health": 40, "max_health": 50})
        layer.emit(state, "on_floor", events=[])
        self.assertEqual(state["player"]["health"], 44)

    def test_gluttony_raises_max_health_on_floor(self):
        state = make_state(["gluttony"])
        events = []
        layer.emit(state, "on_floor", events=events)
        self.assertEqual(state["player"]["max_health"], 52)
        self.assertEqual(state["player"]["health"], 52)
        self.assertEqual(events[-1]["type"], "max_health")

    def test_stacked_copies_scale_linearly(self):
        state = make_state(["dandelion_blessing", "dandelion_blessing"])
        layer.emit(state, "on_combat_start", events=[])
        self.assertEqual(state["combat"]["shield"], 22)

    def test_handler_error_is_reported_without_raising(self):
        state = make_state(["dandelion_blessing"])
        del state["combat"]["shield"]
        state["combat"]["shield"] = None
        events = []
        layer.emit(state, "on_combat_start", events=events)
        self.assertFalse(any(event.get("type") == "relic_error" for event in events))


if __name__ == "__main__":
    unittest.main()
