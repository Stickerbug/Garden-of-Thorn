import inspect
import unittest

from gtn.content.story import enemy_registry
from gtn.rules import story_engine as engine


def make_state(*enemies, version=2):
    return {
        'card_rules_version': version,
        'combat': {'enemies': list(enemies), 'next_enemy_serial': len(enemies) + 2},
    }


def enemy(enemy_id, def_id, health=30, max_health=40, **extra):
    spec = {
        'id': enemy_id,
        'def_id': def_id,
        'health': health,
        'max_health': max_health,
        'power': 0,
        'shield': 0,
        'wither': 0,
        'move_index': 0,
    }
    spec.update(extra)
    return spec


class TraitTests(unittest.TestCase):
    def setUp(self):
        self._token = enemy_registry.activate(2)

    def tearDown(self):
        enemy_registry.deactivate(self._token)

    def test_loyalty_buffs_the_queen_when_another_termite_dies(self):
        queen = enemy('e2', 'termite_overmind')
        soldier = enemy('e3', 'termite_soldier', health=0)
        events = []
        engine._apply_loyalty(make_state(queen, soldier), soldier, events)
        self.assertEqual(queen['power'], 1)
        self.assertEqual(events[-1]['effect_kind'], 'power')

    def test_loyalty_ignores_ants_and_the_old_table(self):
        queen = enemy('e2', 'termite_overmind')
        state = make_state(queen, enemy('e3', 'soldier_ant', health=0))
        engine._apply_loyalty(state, state['combat']['enemies'][1], [])
        self.assertEqual(queen['power'], 0)
        old = {'card_rules_version': 1, 'combat': {'enemies': [dict(queen, power=0)]}}
        engine._apply_loyalty(old, {'def_id': 'termite_worker'}, [])
        self.assertEqual(old['combat']['enemies'][0]['power'], 0)

    def test_angry_swarm_gives_summons_wither_and_frenzy_bonuses(self):
        hive = enemy('e1', 'hive', frenzy=2)
        summoned = enemy('e9', 'wasp')
        events = []
        engine._apply_summon_traits(make_state(hive), summoned, events, actor_id='e1')
        self.assertEqual(summoned['wither'], 4)
        self.assertEqual(summoned['shield'], 30)
        self.assertEqual(summoned['power'], 10)
        self.assertEqual(
            [event['effect_kind'] for event in events if event['type'] == 'enemy_gain'],
            ['shield', 'power'],
        )

    def test_angry_swarm_needs_one_frenzy_for_the_shield(self):
        hive = enemy('e1', 'hive', frenzy=1)
        summoned = enemy('e9', 'wasp')
        engine._apply_summon_traits(make_state(hive), summoned, [], actor_id='e1')
        self.assertEqual(summoned['shield'], 30)
        self.assertEqual(summoned['power'], 0)

    def test_angry_swarm_stays_off_for_old_content(self):
        hive = enemy('e1', 'hive', frenzy=2)
        summoned = enemy('e9', 'wasp')
        engine._apply_summon_traits(make_state(hive, version=1), summoned, [], actor_id='e1')
        self.assertEqual(summoned['wither'], 0)
        self.assertEqual(summoned['shield'], 0)

    def test_spider_cave_frenzy_only_grants_power(self):
        cave = enemy('e1', 'spider_cave', frenzy=3)
        summoned = enemy('e9', 'spider_yoba')
        engine._apply_summon_traits(make_state(cave), summoned, [], actor_id='e1')
        self.assertEqual(summoned['power'], 3)
        self.assertEqual(summoned['shield'], 0)
        self.assertEqual(summoned['wither'], 0)

    def test_reconstructor_picks_mjolnir_and_self_disassembly(self):
        boss = enemy('e1', 'reconstructor_enemy', health=670, max_health=670, fragment=5)
        state = make_state(boss)
        state['difficulty'] = 'normal'
        self.assertEqual(engine._next_enemy_move(state, boss)['name']['zh'], '雷神之锤')
        boss['fragment'] = 0
        boss['missed_factory_waste_last_turn'] = True
        self.assertEqual(engine._next_enemy_move(state, boss)['name']['zh'], '自分解')

    def test_the_reconstructor_hands_over_factory_waste(self):
        source = inspect.getsource(engine)
        self.assertIn("_new_card(state, 'factory_waste')", source)
        self.assertIn('missed_factory_waste_last_turn', source)

    def test_nourish_heals_the_hive_when_a_friend_withers_away(self):
        hive = enemy('e1', 'hive', health=40, max_health=80)
        victim = enemy('e2', 'wasp', health=0)
        events = []
        engine._apply_nourish(make_state(hive, victim), victim, events)
        self.assertEqual(hive['health'], 80)
        self.assertEqual(events[-1]['effect_kind'], 'health')

    def test_nourish_ignores_old_content(self):
        hive = enemy('e1', 'hive', health=40, max_health=80)
        engine._apply_nourish(make_state(hive, version=1), {'id': 'e2', 'def_id': 'wasp'}, [])
        self.assertEqual(hive['health'], 40)


if __name__ == '__main__':
    unittest.main()
