"""Story bank balances and action receipts share one transaction."""

import sqlite3
import tempfile
import unittest
from contextlib import closing
from pathlib import Path
from unittest import mock

import app as gtn
import db
from gtn.rules.story_journal import _capture_floor_entry_checkpoint
from gtn.rules.story_mode import STORY_CONTENT_VERSION, build_initial_story_state


class StoryEventBankRouteTests(unittest.TestCase):
    def setUp(self):
        folder = self.enterContext(tempfile.TemporaryDirectory())
        self.enterContext(mock.patch.object(db, 'DB_PATH', str(Path(folder) / 'story-bank.sqlite3')))
        self.enterContext(mock.patch.dict(gtn.app.config, {'TESTING': True}))
        db.init_db()
        user, error = db.create_user('StoryBankTester', 'Aa1!aaaa')
        self.assertIsNone(error)
        self.user_id = user['id']
        self.enterContext(mock.patch.object(
            gtn, '_require_account_json', return_value=(self.user_id, 'StoryBankTester', None),
        ))
        self.enterContext(mock.patch.object(
            gtn, 'run_off_event_loop', side_effect=lambda fn, *args, **kwargs: fn(*args, **kwargs),
        ))
        self.client = gtn.app.test_client()

    def _start_event(self, balance, *, event_id='bank', dev_mode=False, checkpoint_bank=None):
        db.set_story_bank(self.user_id, balance)
        seed = 'story-bank-test'
        state = build_initial_story_state(seed)
        state['player']['gold'] = 50
        state.update(
            phase='room',
            dev_mode=dev_mode,
            event_bank=balance if not dev_mode else 0,
            current_node_id='event',
            map={'floors': [{'nodes': [{'id': 'event', 'type': 'event', 'floor': 1}]}]},
            room={
                'type': 'event',
                'event_id': event_id,
                'options': ['deposit', 'withdraw', 'leave'] if event_id == 'bank' else ['mysterious_battle'],
            },
        )
        if checkpoint_bank is not None:
            state['event_bank'] = checkpoint_bank
            _capture_floor_entry_checkpoint(state)
        self.run, created = db.create_story_run(self.user_id, seed, STORY_CONTENT_VERSION, state)
        self.assertTrue(created)

    def _post_action(self, option, *, action_type='resolve_room'):
        return self.client.post('/api/story/run/action', json={
            'run_id': self.run['id'],
            'state_version': self.run['state_version'],
            'action_id': f'bank-test-{option}',
            'action_type': action_type,
            'payload': {'option': option},
        })

    def _assert_balances(self, gold, bank):
        self.assertEqual(db.get_story_bank(self.user_id), bank)
        state = db.get_active_story_run(self.user_id)['state']
        self.assertEqual(state['player']['gold'], gold)

    def test_withdraw_all_persists_zero_bank(self):
        self._start_event(20)
        response = self._post_action('withdraw')
        self.assertEqual(response.status_code, 200, response.get_json())
        self._assert_balances(70, 0)

    def test_deposit_still_persists_new_bank(self):
        self._start_event(10)
        response = self._post_action('deposit')
        self.assertEqual(response.status_code, 200, response.get_json())
        self._assert_balances(25, 60)
        retry = self._post_action('deposit')
        self.assertTrue(retry.get_json()['duplicate'])
        self._assert_balances(25, 60)

    def _assert_bank_write_rolls_back(self, option, *, initial_bank, final_gold, final_bank):
        self._start_event(initial_bank)
        # Refuse just the bank write, after the story action has been evaluated.
        with closing(db.get_db_connection()) as conn, conn:
            conn.execute("""
                CREATE TRIGGER refuse_bank_write
                BEFORE INSERT ON story_bank_accounts
                BEGIN SELECT RAISE(ABORT, 'fixture bank write failed'); END
            """)
        with self.assertRaisesRegex(sqlite3.IntegrityError, 'fixture bank write failed'):
            self._post_action(option)
        self._assert_balances(50, initial_bank)
        self.assertEqual(db.get_active_story_run(self.user_id)['state_version'], self.run['state_version'])
        self.assertIsNone(db.get_story_run_action(self.user_id, self.run['id'], f'bank-test-{option}'))
        with closing(db.get_db_connection()) as conn, conn:
            conn.execute('DROP TRIGGER refuse_bank_write')
        response = self._post_action(option)
        self.assertEqual(response.status_code, 200, response.get_json())
        self.assertFalse(response.get_json()['duplicate'])
        self._assert_balances(final_gold, final_bank)

    def test_failed_deposit_rolls_back_gold_and_receipt(self):
        self._assert_bank_write_rolls_back('deposit', initial_bank=0, final_gold=25, final_bank=50)

    def test_failed_withdrawal_rolls_back_gold_and_receipt(self):
        self._assert_bank_write_rolls_back('withdraw', initial_bank=20, final_gold=70, final_bank=0)

    def test_leaving_bank_does_not_write_balance(self):
        self._start_event(20)
        with closing(db.get_db_connection()) as conn, conn:
            conn.execute("""
                CREATE TRIGGER refuse_unchanged_bank_write
                BEFORE INSERT ON story_bank_accounts
                BEGIN SELECT RAISE(ABORT, 'fixture bank write failed'); END
            """)
        apply_story_action = gtn.apply_story_action

        def apply_without_bank(*args):
            state, events = apply_story_action(*args)
            state.pop('event_bank', None)
            return state, events

        with (
            mock.patch.object(gtn, 'apply_story_action', side_effect=apply_without_bank),
            self.assertNoLogs(gtn.app.logger, level='WARNING'),
        ):
            response = self._post_action('leave')
        self.assertEqual(response.status_code, 200, response.get_json())
        self.assertEqual(response.get_json()['run']['state']['event_bank'], 20)
        self._assert_balances(50, 20)

    def test_dev_mode_does_not_touch_account_bank(self):
        self._start_event(20, dev_mode=True)
        response = self._post_action('deposit')
        self.assertEqual(response.status_code, 200, response.get_json())
        self.assertEqual(response.get_json()['run']['state']['event_bank'], 50)
        self._assert_balances(25, 20)

    def test_victory_keeps_the_settlement_bank_clear(self):
        self._start_event(20, event_id='mysterious_person')
        response = self._post_action('mysterious_battle')
        self.assertEqual(response.status_code, 200, response.get_json())
        self.assertTrue(response.get_json()['run']['state']['completed'])
        self._assert_balances(50, 0)

    def test_restart_floor_preserves_a_prior_deposit(self):
        self._start_event(20, checkpoint_bank=20)
        response = self._post_action('restart', action_type='restart_floor')
        self.assertEqual(response.status_code, 200, response.get_json())
        self._assert_balances(50, 20)

    def test_restart_floor_cannot_raise_bank_above_the_current_balance(self):
        self._start_event(10, checkpoint_bank=20)
        response = self._post_action('restart', action_type='restart_floor')
        self.assertEqual(response.status_code, 200, response.get_json())
        self._assert_balances(50, 10)
