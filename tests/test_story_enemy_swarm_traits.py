import unittest

from gtn.content.story import enemy_registry
from gtn.rules import story_engine as engine


def make_state(*enemies, version=2):
    return {
        'card_rules_version': version,
        'combat': {'enemies': list(enemies), 'next_enemy_serial': len(enemies) + 2},
    }


class RegistryCase(unittest.TestCase):
    def setUp(self):
        self._token = enemy_registry.activate(2)

    def tearDown(self):
        enemy_registry.deactivate(self._token)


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


class EnumTraitTests(RegistryCase):
    def test_loyalty_buffs_the_queen_when_another_termite_dies(self):
        queen = enemy('e2', 'termite_overmind')
        soldier = enemy('e3', 'termite_soldier', health=0)
        state = make_state(queen, soldier)
        events = []
        engine._apply_loyalty(state, soldier, events)
        self.assertEqual(queen['power'], 1)
        self.assertEqual(events[-1]['effect_kind'], 'power')

    def test_loyalty_ignores_ants_and_the_old_table(self):
        queen = enemy('e2', 'termite_overmind')
        state = make_state(queen, enemy('e3', 'soldier_ant', health=0))
        events = []
        engine._apply_loyalty(state, state['combat']['enemies'][1], events)
        self.assertEqual(queen['power'], 0)
        old = {
            'card_rules_version': 1,
            'combat': {'enemies': [dict(queen, power=0)]},
        }
        engine._apply_loyalty(old, {'def_id': 'termite_worker'}, [])
        self.assertEqual(old['combat']['enemies'][0]['power'], 0)

    def test_angry_swarm_gives_summons_wither_and_frenzy_bonuses(self):
        hive = enemy('e1', 'hive', frenzy=2)
        state = make_state(hive)
        summoned = enemy('e9', 'wasp')
        events = []
        engine._apply_summon_traits(state, summoned, events, actor_id='e1')
        self.assertEqual(summoned['wither'], 4)
        self.assertEqual(summoned['shield'], 30)
        self.assertEqual(summoned['power'], 10)
        self.assertEqual(
            [event['effect_kind'] for event in events if event['type'] == 'enemy_gain'],
            ['shield', 'power'],
        )

    def test_angry_swarm_needs_one_frenzy_for_the_shield(self):
        hive = enemy('e1', 'hive', frenzy=1)
        state = make_state(hive)
        summoned = enemy('e9', 'wasp')
        engine._apply_summon_traits(state, summoned, [], actor_id='e1')
        self.assertEqual(summoned['shield'], 30)
        self.assertEqual(summoned['power'], 0)

    def test_angry_swarm_stays_off_for_old_content(self):
        hive = enemy('e1', 'hive', frenzy=2)
        state = make_state(hive, version=1)
        summoned = enemy('e9', 'wasp')
        engine._apply_summon_traits(state, summoned, [], actor_id='e1')
        self.assertEqual(summoned['wither'], 0)
        self.assertEqual(summoned['shield'], 0)


    def test_nourish_heals_the_hive_when_a_friend_withers_away(self):
        hive = enemy('e1', 'hive', health=40, max_health=80)
        victim = enemy('e2', 'wasp', health=0, wither=0)
        state = make_state(hive, victim)
        events = []
        engine._apply_nourish(state, victim, events)
        self.assertEqual(hive['health'], 80)
        self.assertEqual(events[-1]['effect_kind'], 'health')
    def test_nourish_ignores_old_content(self):
        hive = enemy('e1', 'hive', health=40, max_health=80)
        state = make_state(hive, version=1)
        engine._apply_nourish(state, {'id': 'e2', 'def_id': 'wasp'}, [])
        self.assertEqual(hive['health'], 40)

if __name__ == '__main__':
    unittest.main()

    def test_nourish_heals_the_hive_when_a_friend_withers_away(self):
        hive = enemy('e1', 'hive', health=40, max_health=80)
        victim = enemy('e2', 'wasp', health=0, wither=0)
        state = make_state(hive, victim)
        events = []
        engine._apply_nourish(state, victim, events)
        self.assertEqual(hive['health'], 80)
        self.assertEqual(events[-1]['effect_kind'], 'health')

    def test_nourish_ignores_old_content(self):
        hive = enemy('e1', 'hive', health=40, max_health=80)
        state = make_state(hive, version=1)
        engine._apply_nourish(state, {'id': 'e2', 'def_id': 'wasp'}, [])
        self.assertEqual(hive['health'], 40)
