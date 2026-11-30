"""Behavioral checks for the ordered live/final match progress slice."""

from types import SimpleNamespace
from unittest import TestCase

from gtn.application.achievement_flags import (
    append_match_progress_flags, build_live_achievement_flags, build_match_achievement_flags,
)


class MatchProgressFlagsTests(TestCase):
    def test_progress_appends_in_place_around_lazy_mode_and_duel_checks(self):
        ps = SimpleNamespace(
            achievement_max_single_damage_dealt='60',
            achievement_max_enemy_fire_frost_dual=30,
            achievement_min_enemy_card_total=10,
        )
        engine = object()
        early_flags = ['flag_blitz_win', 'flag_one_hit_60', 'flag_fire_frost_dual', 'flag_enemy_cards_10']
        flags = ['flag_blitz_win']  # A winner-only flag already appended by the caller.
        mode_reads = []

        def get_mode():
            mode_reads.append(flags[:])
            return '1v1'

        def duel(actual_engine, pidx):
            self.assertIs(actual_engine, engine)
            self.assertEqual(pidx, 1)
            self.assertEqual(mode_reads, [early_flags])
            ps.achievement_team_double_resources = True
            ps.achievement_max_equipment_count = 4
            return True

        append_match_progress_flags(flags, ps, engine, 1, get_mode=get_mode, duel_double_resources=duel)

        self.assertEqual(flags, early_flags + ['flag_team_double_resources', 'flag_max_equipment_5'])
        self.assertTrue(ps.achievement_team_double_resources)

    def test_mode_and_stored_resource_flag_short_circuit_the_duel(self):
        class TeamPlayer:
            achievement_min_enemy_card_total = 0

            @property
            def achievement_team_double_resources(self):
                raise AssertionError('2v2 must skip the resource attribute')

        def duel(*_):
            self.fail('the duel callback must be skipped')

        for mode, ps, expected in (
            ('2v2', TeamPlayer(), []),
            ('urf', SimpleNamespace(achievement_min_enemy_card_total=-1, achievement_team_double_resources=True),
             ['flag_enemy_cards_10', 'flag_team_double_resources']),
        ):
            with self.subTest(mode=mode):
                flags = []
                append_match_progress_flags(flags, ps, None, 0, get_mode=lambda: mode, duel_double_resources=duel)
                self.assertEqual(flags, expected)

    def test_malformed_card_total_keeps_partial_flags_and_prevents_later_reads(self):
        ps = SimpleNamespace(achievement_max_single_damage_dealt=60, achievement_min_enemy_card_total='invalid')
        flags = []

        def unexpected(*_):
            self.fail('numeric conversion must fail before the mode or duel check')

        with self.assertRaises(ValueError):
            append_match_progress_flags(flags, ps, None, 0, get_mode=unexpected, duel_double_resources=unexpected)
        self.assertEqual(flags, ['flag_one_hit_60'])

    def test_collector_error_keeps_prior_users_and_uses_the_original_audit_context(self):
        peak_reads = []

        def read_peak(seat):
            peak_reads.append(seat)
            if seat == 1:
                raise RuntimeError('synthetic peak error')

        players = [
            SimpleNamespace(achievement_max_cards_played_turn=15),
            SimpleNamespace(achievement_min_enemy_card_total='bad-total'),
            SimpleNamespace(achievement_max_single_damage_dealt=60),
        ]
        engine = SimpleNamespace(players=players, _note_achievement_status_peak=read_peak)
        room = SimpleNamespace(engine=engine, mode='2v2', room_id=171, player_sids=['a', 'b', 'c'])
        audit = []

        def log(level, message, **metadata):
            audit.append((level, message, metadata))

        def unexpected_duel(*_):
            self.fail('2v2 must skip the duel resource check')

        final = build_match_achievement_flags(
            room, ['0042', 43, 44], [], qualifies_backwater_achievement=lambda *_: False,
            duel_double_resources=unexpected_duel, admin_event=log,
        )
        self.assertEqual(final, {'0042': ['flag_15_cards_turn']})
        self.assertEqual(peak_reads, [0, 1])
        self.assertEqual(len(audit), 1)
        self.assertEqual((audit[0][0], audit[0][2]), ('error', {}))
        self.assertIn("achievement flag collection failed", audit[0][1])
        self.assertIn("'bad-total'", audit[0][1])

        peak_reads.clear()
        audit.clear()
        live = build_live_achievement_flags(
            room, room_player_profile=lambda _, sid: {'user_id': {'a': '0042', 'b': 43, 'c': 44}[sid]},
            duel_double_resources=unexpected_duel, admin_event=log,
        )
        self.assertEqual(live, {'42': ['flag_15_cards_turn']})
        self.assertEqual(peak_reads, [0, 1])
        self.assertEqual(len(audit), 1)
        self.assertEqual((audit[0][0], audit[0][2]), ('error', {'room_id': 171}))
        self.assertIn("live achievement flag collection failed", audit[0][1])
        self.assertIn("'bad-total'", audit[0][1])
