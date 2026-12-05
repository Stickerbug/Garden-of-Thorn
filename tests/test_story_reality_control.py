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


def test_shop_settlement_rolls_back_on_insufficient_funds_and_is_idempotent(monkeypatch, tmp_path):
    import db
    from gtn.rules.story_mode import build_initial_story_state
    from gtn.rules.story_verify import story_dew_spent

    monkeypatch.setattr(db, 'DB_PATH', str(tmp_path / 'story-dew.sqlite3'))
    db.init_db()
    with db.get_db_connection() as conn:
        conn.execute(
            'INSERT INTO users(id, username, username_lower, password_hash, created_at, thorn_dew_free) '
            'VALUES (?, ?, ?, ?, ?, ?)',
            (1, 'shop-fixture', 'shop-fixture', 'unused', db.utc_iso(db.utc_now_dt()), 199),
        )
        conn.commit()

    state = build_initial_story_state('story-shop-dew', card_rules_version=2)
    state['player'].update(gold=0, dew=200, relics=['reality_control'])
    state['phase'] = 'room'
    state['room'] = {
        'type': 'shop', 'options': ['buy_card'],
        'cards': [{'id': 'fixture-card', 'card_id': 'bone', 'price': 20, 'sold': False}],
    }
    run, created = db.create_story_run(1, 'story-shop-dew', state['content_version'], state)
    assert created
    payload = {'option': 'buy_card', 'item_id': 'fixture-card'}
    next_state, events = story_engine.apply_story_action(state, 'resolve_room', payload, run['seed'])
    spent = story_dew_spent(events)
    assert spent == 200

    def commit():
        return db.commit_story_run_action(
            1, run['id'], 1, 'fixture-purchase', 'resolve_room', payload, next_state,
            dew_spent=spent, bank_deposit=10,
        )

    assert commit()[1] == 'insufficient_dew'
    assert not db.get_active_story_run(1)['state']['room']['cards'][0]['sold']
    assert db.get_story_bank(1) == 0

    with db.get_db_connection() as conn:
        conn.execute('UPDATE users SET thorn_dew_free = 200 WHERE id = 1')
        conn.commit()
    updated, result = commit()
    assert result == 'committed'
    assert updated['state']['room']['cards'][0]['sold']
    assert commit()[1] == 'duplicate'
    assert db.get_user_thorn_dew(1)['free'] == 0
    assert db.get_story_bank(1) == 10
    with db.get_db_connection() as conn:
        assert conn.execute(
            "SELECT COUNT(*) FROM user_currency_transactions WHERE source_type = 'story_reality_control'"
        ).fetchone()[0] == 1


if __name__ == '__main__':
    unittest.main()
