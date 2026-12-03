"""「操控现实」天赋：商店里用荆露兑换金币、刷新货架。"""

import unittest

from gtn.rules import story_engine, story_relics


def make_state(**player):
    base = {'gold': 0, 'dew': 0, 'relics': [], 'health': 50, 'max_health': 80, 'deck': []}
    base.update(player)
    return {'player': base, 'card_rules_version': 2, 'combat': None}


class RealityControlTests(unittest.TestCase):
    def test_relic_is_implemented(self):
        self.assertIn('reality_control', story_relics.HANDLED)
        self.assertNotIn('reality_control', story_relics.PENDING)
        self.assertEqual(story_relics.params_for('reality_control')['dew_per_gold'], 10)

    def test_gold_shortfall_is_covered_by_dew(self):
        state = make_state(gold=10, dew=500, relics=['reality_control'])
        events = []
        story_engine._pay_shop_price(state, state['player'], 30, events)
        self.assertEqual(state['player']['gold'], 0)
        self.assertEqual(state['player']['dew'], 300)  # 20 金币 × 10 荆露
        self.assertEqual(events[-1]['type'], 'dew_exchanged')
        self.assertEqual(events[-1]['dew'], 200)

    def test_enough_gold_never_touches_dew(self):
        state = make_state(gold=100, dew=500, relics=['reality_control'])
        events = []
        story_engine._pay_shop_price(state, state['player'], 30, events)
        self.assertEqual(state['player']['gold'], 70)
        self.assertEqual(state['player']['dew'], 500)
        self.assertEqual(events, [])

    def test_without_the_relic_gold_is_still_required(self):
        state = make_state(gold=10, dew=500)
        with self.assertRaises(Exception) as ctx:
            story_engine._pay_shop_price(state, state['player'], 30, [])
        self.assertEqual(getattr(ctx.exception, 'code', ''), 'NOT_ENOUGH_GOLD')

    def test_insufficient_dew_blocks_the_purchase(self):
        state = make_state(gold=0, dew=50, relics=['reality_control'])
        with self.assertRaises(Exception) as ctx:
            story_engine._pay_shop_price(state, state['player'], 30, [])
        self.assertEqual(getattr(ctx.exception, 'code', ''), 'NOT_ENOUGH_DEW')
        self.assertEqual(state['player']['dew'], 50)
        self.assertEqual(state['player']['gold'], 0)

    def test_relic_opens_the_dew_refresh_option(self):
        state = make_state(relics=['reality_control'])
        state.update({'shop_removals': 0, 'shop_upgrades': 0})
        room = story_engine._make_shop(state, 'seed-reality')
        self.assertIn('refresh', room['options'])
        self.assertEqual(room['refresh_price_dew'], 200)

    def test_shop_without_the_relic_has_no_dew_price(self):
        state = make_state()
        state.update({'shop_removals': 0, 'shop_upgrades': 0})
        room = story_engine._make_shop(state, 'seed-plain')
        self.assertNotIn('refresh', room['options'])
        self.assertIsNone(room.get('refresh_price_dew'))


class RealityControlWalletTests(unittest.TestCase):
    """应用层把局内余额差额结算到账户荆露。"""

    class _Ports:
        def __init__(self):
            self.spent = []
            self.warnings = []

        def apply_dew_spend(self, user_id, amount, run_id):
            self.spent.append((user_id, amount, run_id))

        def get_logger(self):
            outer = self

            class _Log:
                def warning(self, fmt, *args):
                    outer.warnings.append(fmt % args)

            return _Log()

    def test_stamp_puts_balance_into_the_run(self):
        from gtn.application.story import solo_runs

        state = {'player': {'dew': 999}}
        solo_runs._stamp_dew(state, 120)
        self.assertEqual(state['player']['dew'], 120)

    def test_settle_charges_only_the_difference(self):
        from gtn.application.story import solo_runs

        ports = self._Ports()
        solo_runs._settle_dew(ports, 7, 'run-1', 500, {'player': {'dew': 300}})
        self.assertEqual(ports.spent, [(7, 200, 'run-1')])
        self.assertEqual(ports.warnings, [])

    def test_settle_ignores_untouched_wallets(self):
        from gtn.application.story import solo_runs

        ports = self._Ports()
        solo_runs._settle_dew(ports, 7, 'run-1', 500, {'player': {'dew': 500}})
        self.assertEqual(ports.spent, [])


if __name__ == '__main__':
    unittest.main()
