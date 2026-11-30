"""Fixture contract checks; audit venv and no browser required."""

import unittest

from startup_fixture import ACCOUNT, CASES, EXTRA, STARTUP, key


class TestStartupCases(unittest.TestCase):
    def test_warm_seed_uses_resolved_selection_and_both_kinds(self):
        case = CASES["warm-mod"]
        storage = case.storage()
        self.assertEqual(storage["gtn_disabled_mods"], "[]")
        self.assertEqual(storage["preferred_mode"], "ranked_1v1")
        self.assertIn(key("cards", ()), storage)
        self.assertIn(key("opening_events", ()), storage)
        self.assertIn("startup-card-extra-seed", storage[key("cards", ())])
        self.assertNotIn(key("cards", (EXTRA,)), storage)

    def test_fixture_epoch_and_selection_are_deliberately_visible_in_data(self):
        case = CASES["epoch-rollover"]
        early = case.payload(STARTUP[2], (EXTRA,), "e1")
        late = case.payload(STARTUP[2], (EXTRA,), "e2")
        expanded = case.payload(STARTUP[2], (), "e1")
        self.assertEqual(early["events"][0]["id"], "startup-event-base-e1")
        self.assertEqual(late["events"][0]["id"], "startup-event-base-e2")
        self.assertEqual(expanded["events"][0]["id"], "startup-event-extra-e1")
        self.assertNotEqual(early["magic_pool"], late["magic_pool"])

    def test_reconcile_and_cached_account_inputs_are_explicit(self):
        self.assertEqual(CASES["reconcile-session"].selected, ())
        self.assertEqual(CASES["reconcile-session"].after_mods, (EXTRA,))
        self.assertIn(ACCOUNT["username"], CASES["warm-fault-session"].storage()["gtn_account_user"])
        self.assertNotIn("gtn_account_user", CASES["cold-stable"].storage())


if __name__ == "__main__":
    unittest.main()
