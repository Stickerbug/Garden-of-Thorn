# -*- coding: utf-8 -*-
"""保分/双倍卡定价：每天第一张 300 荆露，之后每张 5 金露。"""

import gc
import os
import tempfile
import unittest
from unittest import mock

import db


class RankCardPricingTests(unittest.TestCase):
    def setUp(self):
        self.temp_dir = tempfile.TemporaryDirectory()
        self.old_db_path = db.DB_PATH
        db.DB_PATH = os.path.join(self.temp_dir.name, 'rank-cards.sqlite3')
        db.init_db()
        self.user, err = db.create_user('CardBuyer1', 'Passw0rd!xyz')
        assert self.user, err
        self.uid = int(self.user['id'])
        with db.get_db_connection() as conn:
            conn.execute(
                'UPDATE users SET thorn_dew_free = 1000, golden_dew = 100,'
                ' rank_card_buys = 0, rank_card_day = ? WHERE id = ?',
                ('', self.uid),
            )
            conn.commit()

    def tearDown(self):
        db.release_wal_keeper()
        db.DB_PATH = self.old_db_path
        gc.collect()
        self.temp_dir.cleanup()

    def _balances(self):
        with db.get_db_connection() as conn:
            row = conn.execute(
                'SELECT thorn_dew_free, thorn_dew_paid, golden_dew FROM users WHERE id = ?',
                (self.uid,),
            ).fetchone()
            conn.commit()
        return (
            int(row['thorn_dew_free']) + int(row['thorn_dew_paid']),
            int(row['golden_dew']),
        )

    def test_price_ladder_uses_thorn_dew_then_golden_dew(self):
        self.assertEqual(db.rank_card_price(0), (300, 'thorn_dew'))
        self.assertEqual(db.rank_card_price(1), (5, 'golden_dew'))
        self.assertEqual(db.rank_card_price(9), (5, 'golden_dew'))

    def test_first_purchase_costs_thorn_dew_and_second_costs_golden_dew(self):
        dew_before, gold_before = self._balances()
        payload, error = db.purchase_rank_card(self.uid, 'shield')
        self.assertIsNone(error)
        self.assertEqual(payload['buys_today'], 1)
        self.assertEqual(payload['price_today_currency'], 'golden_dew')
        dew_after, gold_after = self._balances()
        self.assertEqual(dew_before - dew_after, 300)
        self.assertEqual(gold_before - gold_after, 0)

        payload, error = db.purchase_rank_card(self.uid, 'double')
        self.assertIsNone(error)
        self.assertEqual(payload['buys_today'], 2)
        dew_final, gold_final = self._balances()
        self.assertEqual(dew_after - dew_final, 0)
        self.assertEqual(gold_after - gold_final, 5)

    def test_second_purchase_needs_golden_dew(self):
        with db.get_db_connection() as conn:
            conn.execute('UPDATE users SET golden_dew = 0 WHERE id = ?', (self.uid,))
            conn.commit()
        _, error = db.purchase_rank_card(self.uid, 'shield')
        self.assertIsNone(error)
        _, error = db.purchase_rank_card(self.uid, 'shield')
        self.assertEqual(error, '金露不足')
        with db.get_db_connection() as conn:
            row = conn.execute(
                'SELECT rank_shield_cards FROM users WHERE id = ?', (self.uid,),
            ).fetchone()
            conn.commit()
        self.assertEqual(int(row['rank_shield_cards']), 1)

    def test_first_purchase_needs_thorn_dew(self):
        with db.get_db_connection() as conn:
            conn.execute(
                'UPDATE users SET thorn_dew_free = 0, thorn_dew_paid = 0 WHERE id = ?',
                (self.uid,),
            )
            conn.commit()
        _, error = db.purchase_rank_card(self.uid, 'double')
        self.assertEqual(error, '荆露不足')

    def test_shared_daily_counter_across_both_card_types(self):
        payload, _ = db.purchase_rank_card(self.uid, 'shield')
        self.assertEqual(payload['price_today_currency'], 'golden_dew')
        payload, _ = db.purchase_rank_card(self.uid, 'double')
        self.assertEqual(payload['price_today_currency'], 'golden_dew')
        self.assertEqual(payload['price_today'], 5)
        self.assertEqual(payload['price_next_currency'], 'golden_dew')

    def test_cards_http_uses_account_inventory_and_preserves_switch_refunds(self):
        import app as host

        with mock.patch.object(host, '_current_account_user', return_value=self.user):
            client = host.app.test_client()
            initial = client.get('/api/rank/cards')
            self.assertEqual(initial.status_code, 200)
            self.assertEqual(initial.get_json()['cards']['shield'], {'owned': 0, 'armed': False})
            invalid = client.post('/api/rank/cards/purchase', json=['shield'])
            self.assertEqual(invalid.status_code, 400)
            self.assertEqual(invalid.get_json(), {'success': False, 'error': '卡类型无效'})

            def change(action, card_type):
                response = client.post(f'/api/rank/cards/{action}', json={'card_type': card_type})
                self.assertEqual(response.status_code, 200, response.get_json())
                return response.get_json()['cards']

            change('purchase', 'shield')
            change('purchase', 'double')
            armed = change('use', 'shield')
            self.assertEqual(armed['shield'], {'owned': 0, 'armed': True})
            switched = change('use', 'double')
            self.assertEqual(switched['shield'], {'owned': 1, 'armed': False})
            self.assertEqual(switched['double'], {'owned': 0, 'armed': True})
            returned = change('disarm', 'double')
            self.assertEqual(returned['double'], {'owned': 1, 'armed': False})
            again = client.post('/api/rank/cards/disarm', json={'card_type': 'double'})
            self.assertEqual(again.status_code, 400)
            self.assertEqual(again.get_json(), {'success': False, 'error': '该卡未激活'})
            self.assertEqual(client.get('/api/rank/cards').get_json()['cards'], returned)

    def test_purchase_reverts_grant_and_shared_counter_when_charge_fails(self):
        before = db.rank_cards_payload(self.uid)
        balances = self._balances()

        def reject_charge(user_id, amount, *, reason, source_type, source_id):
            # The real grant commits first. Check it from a different connection.
            after_grant = db.rank_cards_payload(user_id)
            self.assertEqual((user_id, amount, source_type), (self.uid, 300, 'rank_card'))
            self.assertEqual(source_id, f"buy:shield:{after_grant['day_key']}:1")
            self.assertEqual(reason, '购买段位保分卡（今日第1张）')
            self.assertEqual((after_grant['buys_today'], after_grant['shield']['owned']), (1, 1))
            return None, '夹具拒绝扣费'

        with mock.patch.object(db, 'spend_user_thorn_dew', side_effect=reject_charge) as charge:
            self.assertEqual(db.purchase_rank_card(self.uid, 'shield'), (None, '夹具拒绝扣费'))
        charge.assert_called_once()
        self.assertEqual(db.rank_cards_payload(self.uid), before)
        self.assertEqual(self._balances(), balances)


if __name__ == '__main__':
    unittest.main()
