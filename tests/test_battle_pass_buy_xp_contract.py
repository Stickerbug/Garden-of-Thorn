"""金露兑换经验的路由与前端接线契约。"""

from __future__ import annotations

import io
import os
import sqlite3
import unittest
from contextlib import closing
from unittest.mock import Mock

from flask import Flask

from gtn.transport.battle_pass_http import BattlePassHttpPorts, install_battle_pass_api

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


def _read(*parts):
    with io.open(os.path.join(ROOT, *parts), 'r', encoding='utf-8', newline='') as handle:
        return handle.read()


class BuyPassXpContractTests(unittest.TestCase):
    def test_route_calls_the_service_with_a_transaction(self):
        app = Flask(__name__)
        app.testing = True
        user = {'id': '42'}
        fresh = {'id': 42, 'golden_dew': 15}
        purchase = {'cost': 5, 'xp_gained': 100}
        buy_xp_result = (purchase, None)
        trace = []

        with closing(sqlite3.connect(':memory:')) as connection:
            connection.execute('CREATE TABLE applied (amount INTEGER)')

            def trace_sql(statement):
                if statement in ('BEGIN IMMEDIATE', 'COMMIT', 'ROLLBACK'):
                    trace.append(statement)

            connection.set_trace_callback(trace_sql)

            def applied(conn):
                return [amount for (amount,) in conn.execute('SELECT amount FROM applied ORDER BY rowid')]

            def buy_xp(conn, uid):
                trace.append(('buy_xp', uid))
                conn.execute('INSERT INTO applied VALUES (100)')
                return buy_xp_result

            def state_payload(conn, uid):
                trace.append(('payload', uid))
                return {'applied': applied(conn)}

            def claimable_levels(conn, uid):
                trace.append(('claimable_levels', uid))
                return {'free': [1, 2, 3]}

            def claim(conn, uid, track, level):
                trace.append(('claim', uid, track, level))
                if level == 2:
                    return None, '已经领取过了'
                conn.execute('INSERT INTO applied VALUES (?)', (level,))
                return {'level': level}, None

            def get_user_by_id(uid):
                trace.append(('lookup', uid))
                return fresh

            def auth_user_payload(account):
                trace.append(('auth_payload', account))
                return {'golden_dew': account['golden_dew']}

            service = Mock(TRACKS=('free', 'golden'))
            service.buy_xp.side_effect = buy_xp
            service.state_payload.side_effect = state_payload
            service.claimable_levels.side_effect = claimable_levels
            service.claim.side_effect = claim
            admin_event = Mock()
            install_battle_pass_api(app, ports=BattlePassHttpPorts(
                db_available=lambda: True,
                db_init_error=lambda: 'database unavailable',
                current_account_user=lambda: user,
                get_db_connection=lambda: connection,
                get_user_by_id=get_user_by_id,
                set_account_session=lambda account: trace.append(('session', account)),
                auth_user_payload=auth_user_payload,
                admin_event=admin_event,
                battle_pass=lambda: service,
            ))
            client = app.test_client()

            response = client.post('/api/battle-pass/buy-xp')
            self.assertEqual(response.status_code, 200)
            self.assertEqual(response.get_json(), {
                'success': True, 'applied': [100], 'purchase': purchase, 'user': {'golden_dew': 15},
            })
            self.assertEqual(trace, [
                'BEGIN IMMEDIATE', ('buy_xp', 42), 'COMMIT', ('payload', 42),
                ('lookup', 42), ('session', fresh), ('auth_payload', fresh),
            ])

            trace.clear()
            buy_xp_result = (None, '金露不足')
            response = client.post('/api/battle-pass/buy-xp')
            self.assertEqual(response.status_code, 200)
            self.assertEqual(response.get_json(), {'success': False, 'error': '金露不足'})
            self.assertEqual(trace, ['BEGIN IMMEDIATE', ('buy_xp', 42), 'ROLLBACK'])
            self.assertEqual(applied(connection), [100])

            trace.clear()
            response = client.post('/api/battle-pass/claim-all', json={'track': ' free '})
            self.assertEqual(response.status_code, 200)
            self.assertEqual(response.get_json(), {
                'success': True, 'claimed_levels': [1], 'applied': [100, 1],
            })
            self.assertEqual(trace, [
                'BEGIN IMMEDIATE', ('claimable_levels', 42), ('claim', 42, 'free', 1),
                ('claim', 42, 'free', 2), 'COMMIT', ('payload', 42),
            ])
            self.assertEqual(applied(connection), [100, 1])
            admin_event.assert_not_called()

    def test_panel_renders_a_buy_xp_button(self):
        source = _read('static', 'js', 'battle-pass.js')
        self.assertIn("payload.xp_buy_cost", source)
        self.assertIn("payload.xp_buy_amount", source)
        self.assertIn('class="bp-buy-xp"', source)
        self.assertIn('data-bp-buy-xp="1"', source)
        self.assertIn("`${API_BASE}/buy-xp`", source)
        self.assertIn('ensureSuccess', source)
        self.assertIn('data-bp-buy-xp="1"', source)
        self.assertIn('state.notice', source)

    def test_styles_exist_for_the_button_and_notice(self):
        # 2026-11-17：通行证面板从成就弹层移到独立弹层，样式作用域改成 :is(旧面板, 新面板)；
        # 这里只校验按钮和提示的样式存在，不绑定具体容器前缀。
        source = _read('static', 'css', 'battle-pass.css')
        self.assertIn('.bp-buy-xp {', source)
        self.assertIn('.bp-buy-xp[disabled] {', source)
        self.assertIn('.bp-notice {', source)


if __name__ == '__main__':
    unittest.main()
