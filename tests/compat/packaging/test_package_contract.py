"""Offline checks for reviewed layout selection, without importing a packer or engine."""
from itertools import combinations
from pathlib import Path
import unittest
from unittest.mock import patch

import package_contract as contract


class PackageContractTests(unittest.TestCase):
    def test_exact_ordered_deltas_and_non_source_inventory(self):
        layouts = (contract.load_contract(), contract.load_contract(shared_counter=True),
                   contract.load_contract(turn_start=True), contract.load_contract(structure_batch3=True),
                   contract.load_contract(structure_batch4=True))
        self.assertEqual([len(row['dependencies']) for row in layouts], [20, 22, 23, 25, 27])
        self.assertEqual([len(row['cases']['official']['members']) for row in layouts], [41, 43, 44, 46, 48])
        self.assertEqual([len(row['cases']['synthetic']['members']) for row in layouts], [24, 26, 27, 29, 31])
        deltas = (contract.RULES_DELTA, contract.TURN_START_DELTA, contract.STRUCTURE_BATCH3_DELTA,
                  contract.STRUCTURE_BATCH4_DELTA)
        for before, after, names, replacements in zip(layouts[:-1], layouts[1:], deltas, (1, 1, 2, 1), strict=True):
            old, new = before['dependencies'], after['dependencies']
            self.assertEqual(new, sorted([*old, *names[replacements:]]))
            self.assertNotIn('game_engine_2v2.py', new)
            for label, a in before['cases'].items():
                b = after['cases'][label]
                a_src, b_src = a['members'][:len(old)], b['members'][:len(new)]
                self.assertEqual([row['name'] for row in a_src], old)
                self.assertEqual([row['name'] for row in b_src], new)
                self.assertEqual(a['members'][len(old):], b['members'][len(new):])
                self.assertEqual(a['manifest'], b['manifest'])
                self.assertEqual(a['registration'], b['registration'])
                self.assertEqual([row for row in a_src if row['name'] not in names],
                                 [row for row in b_src if row['name'] not in names])
                for replaced in names[:replacements]:
                    self.assertNotEqual(a_src[old.index(replaced)]['sha256'], b_src[new.index(replaced)]['sha256'])
        marker = next(row for row in layouts[-1]['cases']['official']['members']
                      if row['name'] == 'gtn_rules/__init__.py')
        self.assertEqual(marker, dict(name='gtn_rules/__init__.py', bytes=0, compression=8,
                                     sha256='e3b0c44298fc1c149afbf4c8996fb92427ae41e4649b934ca495991b7852b855'))

    def test_namespace_layout_has_independently_pinned_sources(self):
        base = contract.load_contract()
        with patch.object(contract, '_read_pinned', wraps=contract._read_pinned) as opened:
            namespace = contract.load_contract(namespace_layout=True)
        self.assertEqual([call.args[0] for call in opened.call_args_list],
                         ['frozen-oracle.json', 'namespace-layout-members.json'])
        old, new = base['dependencies'], namespace['dependencies']
        self.assertEqual(tuple(new), contract.NAMESPACE_SOURCES)
        self.assertEqual(new, sorted(set(new)))
        self.assertEqual(len(new), 31)
        self.assertEqual(set(old) - set(new), {
            'card_i18n.py', 'damage_types.py', 'formal_logic.py', 'formal_logic_runtime.py', 'mod_i18n.py',
            'moderation.py', 'official_statuses.py', 'reality_events.py',
            'runtime_budget.py', 'runtime_errors.py',
        })
        self.assertEqual(set(new) - set(old), {'gtn/__init__.py', 'gtn/content/__init__.py',
                                             'gtn/content/card_i18n.py', 'gtn/content/mod_i18n.py',
                                             'gtn/content/text_moderation.py',
                                             'gtn/infrastructure/__init__.py',
                                             'gtn/infrastructure/runtime_budget.py',
                                             'gtn/infrastructure/runtime_errors.py',
                                             'gtn/rules/__init__.py',
                                             'gtn/rules/atomic_catalog.py', 'gtn/rules/attack_hit_scaling.py',
                                             'gtn/rules/battle_log.py', 'gtn/rules/counter_resolution.py',
                                             'gtn/rules/damage_log.py', 'gtn/rules/damage_types.py',
                                             'gtn/rules/formal_logic.py',
                                             'gtn/rules/formal_logic_runtime.py',
                                             'gtn/rules/game_engine_state.py',
                                             'gtn/rules/official_statuses.py',
                                             'gtn/rules/reality_events.py', 'gtn/rules/turn_start.py'})
        for label, count in (('official', 52), ('synthetic', 35)):
            before, after = base['cases'][label], namespace['cases'][label]
            self.assertEqual(len(after['members']), count)
            self.assertEqual(after['members'][len(new):], before['members'][len(old):])
            self.assertEqual(after['manifest'], before['manifest'])
            self.assertEqual(after['registration'], before['registration'])
            old_rows = dict(zip(old, before['members'][:len(old)], strict=True))
            for name, row in zip(new, after['members'][:len(new)], strict=True):
                self.assertEqual(row['name'], name)
                self.assertEqual(row['compression'], 8)
                if name in ('gtn/__init__.py', 'gtn/rules/__init__.py'):
                    self.assertEqual((row['bytes'], row['sha256']), (
                        0, 'e3b0c44298fc1c149afbf4c8996fb92427ae41e4649b934ca495991b7852b855'))
                elif name in ('gtn/content/card_i18n.py', 'gtn/content/mod_i18n.py'):
                    self.assertEqual(row, dict(old_rows[name.rsplit('/', 1)[1]], name=name))
                elif name in ('atomic_registry.py', 'game_engine.py', 'mod_loader.py',
                               'mod_runtime_v2.py', 'mod_validator_v2.py', 'solo_local_runner.py'):
                    self.assertNotEqual(row['sha256'], old_rows[name]['sha256'])
                elif name in old_rows:
                    self.assertEqual(row, old_rows[name])

    def test_reject_ambiguous_selection_before_opening_receipts(self):
        with patch.object(contract, '_read_pinned') as opened:
            selections = ('shared_counter', 'turn_start', 'structure_batch3', 'structure_batch4', 'namespace_layout')
            for count in range(2, len(selections) + 1):
                for chosen in combinations(selections, count):
                    with self.subTest(chosen=chosen), self.assertRaisesRegex(ValueError, 'select only one'):
                        contract.load_contract(**dict.fromkeys(chosen, True))
            opened.assert_not_called()

    def test_damaged_receipt_not_silently_regenerated(self):
        read_bytes = Path.read_bytes
        receipts = ('frozen-oracle.json', 'shared-counter-members.json', 'turn-start-members.json',
                    'structure-batch3-members.json', 'structure-batch4-members.json')
        selectors = ({}, {'shared_counter': True}, {'turn_start': True},
                     {'structure_batch3': True}, {'structure_batch4': True})
        required_receipts = [(name, selected) for i, selected in enumerate(selectors) for name in receipts[:i + 1]]
        required_receipts += [(name, {'namespace_layout': True})
                              for name in ('frozen-oracle.json', 'namespace-layout-members.json')]
        for target, options in required_receipts:
            def changed(path):
                raw = read_bytes(path)
                return raw + b' ' if path.name == target else raw

            with self.subTest(receipt=target), patch.object(Path, 'read_bytes', changed):
                with self.assertRaisesRegex(AssertionError, 'training ZIP receipt changed'):
                    contract.load_contract(**options)


if __name__ == '__main__':
    unittest.main()
