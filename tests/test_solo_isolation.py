import copy
import copyreg
import unittest
import zlib
from types import SimpleNamespace
from unittest.mock import Mock, patch

import app
from gtn.application import solo_history
from gtn.infrastructure.runtime_budget import ActionWorkBudgetExceeded


class SoloIsolationTests(unittest.TestCase):
    def setUp(self):
        self.sid = f'solo-isolation-{id(self)}'
        self.engine = app.create_solo_engine(
            ['Basic'] * 15,
            ['Basic'] * 15,
        )
        app.solo_sessions[self.sid] = self.engine
        app.tutorial_sessions.discard(self.sid)

    def tearDown(self):
        with app._lock:
            app._drop_solo_session_locked(self.sid)

    def test_card_deepcopy_preserves_instance_id_and_mod_object_graph(self):
        card = app.CardInstance('Basic')
        peer = app.CardInstance('Bubble')
        shared = {'荆棘': [2, 1]}
        card.custom_vars.update(owner=card, other_card=peer, left=shared, right=shared)
        peer.custom_vars['origin'] = card
        peer.disabled_flags = peer.setup_modifiers
        card.linked_attrs = card.__dict__

        clone, cloned_shared = copy.deepcopy((card, shared))
        self.assertEqual((clone.def_id, clone.instance_id), (card.def_id, card.instance_id))
        self.assertIsNot(clone, card)
        self.assertIs(clone.custom_vars['owner'], clone)
        self.assertIs(clone.custom_vars['other_card'].custom_vars['origin'], clone)
        self.assertIs(clone.custom_vars['left'], cloned_shared)
        self.assertIs(clone.custom_vars['right'], cloned_shared)
        self.assertIs(clone.linked_attrs['custom_vars'], clone.custom_vars)
        cloned_peer = clone.custom_vars['other_card']
        self.assertIs(cloned_peer.setup_modifiers, cloned_peer.disabled_flags)
        self.assertIsNot(cloned_peer.disabled_flags, peer.disabled_flags)

        cloned_shared['荆棘'].append(3)
        cloned_peer.disabled_flags.add('wide_strike')
        self.assertEqual(shared['荆棘'], [2, 1])
        self.assertEqual(peer.disabled_flags, set())

    def test_card_deepcopy_keeps_subclass_slots_and_custom_reducers(self):
        class ExtensionCard(app.CardInstance):
            __slots__ = ('script_statuses',)

        extended = ExtensionCard('Basic')
        extended.script_statuses = ['fixture']
        clone = copy.deepcopy(extended)
        self.assertIs(type(clone), ExtensionCard)
        self.assertEqual(clone.script_statuses, extended.script_statuses)
        self.assertIsNot(clone.script_statuses, extended.script_statuses)

        card = app.CardInstance('Basic')
        with patch.dict(copyreg.dispatch_table, {app.CardInstance: lambda _: (app.CardInstance, ('Bubble',))}):
            self.assertEqual(copy.deepcopy(card).def_id, 'Bubble')
        with patch.dict(copyreg.dispatch_table, {set: lambda _: (list, (['fixture'],))}):
            self.assertEqual(copy.deepcopy(card).disabled_flags, ['fixture'])

        class Replacement:
            pass

        replacement = copy.deepcopy(card, {id(app.CardInstance): Replacement})
        self.assertIs(type(replacement), Replacement)
        self.assertEqual((replacement.def_id, replacement.instance_id), (card.def_id, card.instance_id))


    def test_compact_snapshot_restores_state_and_reuses_static_loadout(self):
        shared_loadout = {'large_static_payload': 'x' * 200_000}
        self.engine.v2_loadout = shared_loadout
        original_health = self.engine.players[0].health

        snapshot = solo_history.capture_snapshot(self.engine)

        self.assertIsInstance(snapshot, bytes)
        self.assertLess(len(snapshot), 32_000)
        self.engine.players[0].health = 1
        self.engine.log.append('mutated')
        self.assertTrue(solo_history.restore_snapshot(self.engine, snapshot, log_event=app.admin_event))
        self.assertEqual(self.engine.players[0].health, original_health)
        self.assertNotIn('mutated', self.engine.log)
        self.assertIs(self.engine.v2_loadout, shared_loadout)
        self.assertIs(self.engine.players[0]._draw_callback.__self__, self.engine)

        simulation = copy.deepcopy(self.engine)
        self.assertIs(simulation.v2_loadout, shared_loadout)
        self.assertIsNot(simulation.players[0], self.engine.players[0])
        self.assertIs(simulation.players[0]._draw_callback.__self__, simulation)

    def test_history_is_bounded_and_compact(self):
        for index in range(solo_history.HISTORY_LIMIT + 5):
            snapshot = solo_history.capture_snapshot(self.engine)
            solo_history.commit_undo(self.engine, snapshot)
            self.engine.players[0].health = 100 - (index % 50)

        snapshots = list(self.engine._solo_undo_stack)
        self.assertEqual(len(snapshots), solo_history.HISTORY_LIMIT)
        self.assertTrue(all(isinstance(item, bytes) for item in snapshots))
        self.assertLess(sum(len(item) for item in snapshots), 2_000_000)

    def test_unpicklable_snapshot_resumes_with_the_current_engine_and_history(self):
        self.engine._test_unpicklable_hook = lambda: 'alive'
        self.engine._solo_training_revision = 7
        undo, redo = self.engine._solo_undo_stack, self.engine._solo_redo_stack
        shared_loadout = self.engine.v2_loadout
        initial_health = self.engine.players[0].health
        snapshot = solo_history.capture_snapshot(self.engine)

        self.assertEqual(snapshot['kind'], 'deepcopy')
        self.engine.players[0].health = 1
        self.engine._solo_training_revision += 1
        self.assertTrue(solo_history.restore_snapshot(self.engine, snapshot, log_event=app.admin_event))
        self.assertEqual(self.engine.players[0].health, initial_health)
        self.assertEqual(self.engine._test_unpicklable_hook(), 'alive')
        self.assertEqual(self.engine._solo_training_revision, 9)
        self.assertIs(self.engine.v2_loadout, shared_loadout)
        self.assertIs(self.engine._solo_undo_stack, undo)
        self.assertIs(self.engine._solo_redo_stack, redo)
        self.assertIs(self.engine.players[0]._draw_callback.__self__, self.engine)

    def test_failed_history_step_preserves_full_destination_and_live_state(self):
        engine = self.engine
        engine._solo_training_revision = 17
        snapshot = solo_history.capture_snapshot(engine)
        broken = snapshot[:len(solo_history._SNAPSHOT_MAGIC) + 2]
        state = engine.get_public_state(0)
        player = engine.players[0]
        undo_stack, redo_stack = engine._solo_undo_stack, engine._solo_redo_stack
        for undo in (True, False):
            with self.subTest(undo=undo):
                source, destination = (undo_stack, redo_stack) if undo else (redo_stack, undo_stack)
                source.clear()
                source.extend((snapshot, broken))
                destination.clear()
                destination.extend(bytes([index]) for index in range(solo_history.HISTORY_LIMIT))
                old_source = list(source)
                old_destination = list(destination)

                with self.assertRaises(zlib.error):
                    solo_history.step(engine, undo=undo, log_event=app.admin_event)

                self.assertEqual(list(source), old_source)
                self.assertEqual(list(destination), old_destination)
                self.assertIs(engine._solo_undo_stack, undo_stack)
                self.assertIs(engine._solo_redo_stack, redo_stack)
                self.assertIs(engine.players[0], player)
                self.assertEqual(engine._solo_training_revision, 17)
                self.assertEqual(engine.get_public_state(0), state)

    def test_empty_checkpoint_does_not_consume_history(self):
        engine = self.engine
        engine._solo_undo_stack.append(None)
        self.assertFalse(solo_history.step(engine, undo=True, log_event=app.admin_event))
        self.assertEqual(list(engine._solo_undo_stack), [None])
        self.assertEqual(list(engine._solo_redo_stack), [])

    def test_rebind_order_for_older_checkpoint_shapes(self):
        engine = self.engine
        undo_stack, redo_stack = engine._solo_undo_stack, engine._solo_redo_stack
        original_bind = type(engine)._bind_player_callbacks
        for old_format in (bytearray, type(engine)):
            with self.subTest(old_format=old_format.__name__):
                undo_stack.clear()
                redo_stack.clear()
                engine.players[0].health = 72
                engine._solo_training_revision = 4
                if old_format is bytearray:
                    snapshot = bytearray(solo_history.capture_snapshot(engine))
                else:
                    snapshot = copy.deepcopy(engine)
                undo_stack.append(snapshot)
                engine.players[0].health = 43
                bound = []

                def observe_binding(current):
                    if current is engine:
                        bound.append((len(undo_stack), len(redo_stack), engine._solo_training_revision))
                    return original_bind(current)

                with patch.object(type(engine), '_bind_player_callbacks', observe_binding):
                    self.assertTrue(solo_history.step(engine, undo=True, log_event=app.admin_event))
                    self.assertEqual(engine.players[0].health, 72)
                    self.assertTrue(solo_history.step(engine, undo=False, log_event=app.admin_event))
                    self.assertEqual(engine.players[0].health, 43)

                self.assertEqual(bound, [(0, 1, 5), (1, 0, 6)])
                self.assertIs(engine._solo_undo_stack, undo_stack)
                self.assertIs(engine._solo_redo_stack, redo_stack)
                self.assertIs(engine.players[0]._draw_callback.__self__, engine)

    def test_compact_training_deck_reveal_preserves_order_privacy_and_undo(self):
        engine = self.engine
        first = engine.players[1].hand[0]
        first.custom_vars = {'note': '荆棘🌿', 'nested': [{'levels': [2, 1]}]}
        engine._save_all_match_start_snapshots()
        expected = copy.deepcopy(engine._garden_initial_decks[1][:2])
        legacy = solo_history.capture_snapshot(engine)
        engine.compact_starting_deck_snapshots()
        compact = engine._garden_initial_decks[1]
        self.assertIsInstance(compact, bytes)
        start = solo_history.capture_undo(engine)
        clone = copy.deepcopy(engine)
        self.assertIsNot(clone._garden_initial_decks, engine._garden_initial_decks)
        self.assertIs(clone._garden_initial_decks[1], compact)

        first.custom_vars['nested'][0]['levels'].append(3)
        params = {'target': 1, 'source': 'starting_deck', 'top': 2}
        for owner in (clone, engine):
            owner._reveal_card_set_payload(0, None, params, False, {}, {})
            self.assertEqual(owner.get_public_state(0)['garden_initial_deck_reveal']['cards'], expected)
            self.assertIsNone(owner.get_public_state(1)['garden_initial_deck_reveal'])
        clone._garden_initial_deck_reveal[0]['cards'][0]['custom_vars']['nested'].clear()
        self.assertEqual(engine.get_public_state(0)['garden_initial_deck_reveal']['cards'], expected)

        self.assertTrue(solo_history.restore_snapshot(engine, start, log_event=app.admin_event))
        self.assertIsNone(engine.get_public_state(0)['garden_initial_deck_reveal'])
        self.assertEqual(engine._garden_initial_decks[1], compact)
        engine._reveal_card_set_payload(0, None, params, False, {}, {})
        reveal = engine.get_public_state(0)['garden_initial_deck_reveal']
        self.assertEqual(reveal['cards'], expected)
        self.assertEqual(reveal['token'], 1)

        self.assertTrue(solo_history.restore_snapshot(engine, legacy, log_event=app.admin_event))
        self.assertIsInstance(engine._garden_initial_decks[1], list)
        engine._reveal_card_set_payload(0, None, params, False, {}, {})
        self.assertEqual(engine.get_public_state(0)['garden_initial_deck_reveal'], reveal)

    def test_starting_deck_compaction_keeps_legacy_custom_values_and_aliases(self):
        engine = self.engine
        shared = [{'level': 2}]
        loop = []
        loop.append(loop)
        cases = (
            {'coords': (1, 2)},
            {'left': shared, 'right': shared},
            {'numbered': {1: 'one'}},
            {'cycle': loop},
        )
        for custom_vars in cases:
            with self.subTest(fields=tuple(custom_vars)):
                cards = [{'def_id': 'Basic', 'custom_vars': custom_vars}]
                engine._garden_initial_decks[1] = cards
                engine.compact_starting_deck_snapshots()
                self.assertIs(engine._garden_initial_decks[1], cards)
                engine._reveal_card_set_payload(0, None, {'target': 1}, False, {}, {})
                revealed = engine._garden_initial_deck_reveal[0]['cards'][0]['custom_vars']
                self.assertIsNot(revealed, custom_vars)
                projected = engine.get_public_state(0)['garden_initial_deck_reveal']['cards'][0]['custom_vars']
                self.assertIsNot(projected, revealed)
                if 'left' in custom_vars:
                    self.assertIs(revealed['left'], revealed['right'])
                    self.assertIs(projected['left'], projected['right'])
                elif 'cycle' in custom_vars:
                    self.assertIs(revealed['cycle'][0], revealed['cycle'])
                    self.assertIs(projected['cycle'][0], projected['cycle'])
                else:
                    self.assertEqual(revealed, custom_vars)
                    self.assertEqual(projected, revealed)


    def test_pending_counter_projection_agrees_across_training_room_and_replay(self):
        engine = self.engine
        game_card = engine.players[0].hand[0]
        counters = [app.CardInstance('Nazar'), app.CardInstance('Bubble')]
        engine.players[1].hand = counters
        for player in engine.players:
            player.elixir = 10
        choice = {'target_player': 1, 'target_player_id': 1, 'target_id': 1}
        result = engine.play_card(0, game_card.instance_id, choice)
        self.assertTrue(result['success'])
        original_pending = copy.deepcopy(engine.pending_response)
        played_card = engine.pending_response['card']
        room = SimpleNamespace(
            room_id='counter-projection',
            mode='1v1',
            engine=engine,
            player_sids=['source-sid', 'responder-sid'],
        )
        lookup = type(engine).get_counter_cards
        queries = []

        def enumerate_counters(owner, seat, trigger):
            cards = lookup(owner, seat, trigger)
            if owner is engine:
                queries.append((seat, trigger))
                if trigger == 'targeted':
                    return [counters[0], *cards]
            return cards

        with (
            patch.object(type(engine), 'get_counter_cards', autospec=True, side_effect=enumerate_counters),
            patch.object(app.socketio, 'emit') as emit,
            patch.dict(app.players, {'responder-sid': {'room_id': room.room_id}}),
        ):
            prepared = app._build_solo_pending_response_payload(engine)
            self.assertEqual([card['instance_id'] for card in prepared['counter_cards']],
                             [card.instance_id for card in counters])
            self.assertEqual(list(prepared['damage_prediction']['counters']),
                             [str(card.instance_id) for card in counters])

            app.emit_solo_response_request(self.sid, engine, 0, played_card)
            emit.assert_called_once_with('response_request', prepared, room=self.sid)
            emit.reset_mock()

            self.assertEqual(app.emit_pending_response_requests(room, only_player_index=0), 0)
            self.assertEqual(app.emit_pending_response_requests(room, only_player_index=1), 1)
            emit.assert_called_once_with(
                'response_request', {**prepared, **app.room_event_context(room)}, room='responder-sid',
            )
            self.assertEqual(app.build_replay_pending_response_requests(room),
                             [{'responder_id': 1, 'data': prepared}])
            self.assertEqual(emit.call_count, 1)

        self.assertEqual(queries, [(1, trigger) for trigger in ('thorn', 'targeted', 'any')] * 4)
        self.assertEqual(engine.pending_response, original_pending)


    def test_team_counter_projection_preserves_order_and_reconnect_audience(self):
        card_a = {'instance_id': 10, 'responder_id': '2'}
        card_b = {'instance_id': 11, 'responder_id': 2}
        pending = {
            'player_id': '0',
            'responder_ids': ['3', '1', '3', -1, 'invalid', 4],
            'target_player_id': 2,
            'counter_cards': [
                None, card_a, {'responder_id': 'invalid'}, card_b,
                {'responder_id': -1}, card_a,
            ],
        }
        predictor = Mock(return_value={})
        room = SimpleNamespace(
            room_id='team-counter-projection',
            mode='2v2',
            engine=SimpleNamespace(pending_response=pending, build_response_damage_prediction=predictor),
            player_sids=['source-sid', 'empty-sid', 'counter-sid', 'disconnected-sid'],
            disconnected_players={'disconnected-sid': {}},
        )
        original_pending = copy.deepcopy(pending)
        parties = {sid: {'room_id': room.room_id} for sid in room.player_sids}
        counters = [card_a, card_b, card_a]
        empty_payload = {
            'card': {}, 'player_id': 0, 'target_player_id': 2,
            'counter_cards': [], 'damage_prediction': {},
        }
        card_payload = {**empty_payload, 'counter_cards': counters}
        room_context = app.room_event_context(room)

        with patch.dict(app.players, parties), patch.object(app.socketio, 'emit') as emit:
            self.assertEqual(app.emit_pending_response_requests(room), 2)
            self.assertEqual(app.emit_pending_response_requests(room, only_player_index=2), 1)
            self.assertEqual(app.emit_pending_response_requests(room, only_player_index=3), 0)
            self.assertEqual(app.build_replay_pending_response_requests(room), [
                {'responder_id': 3, 'data': empty_payload},
                {'responder_id': 1, 'data': empty_payload},
                {'responder_id': 4, 'data': empty_payload},
                {'responder_id': 2, 'data': card_payload},
            ])
            self.assertEqual(
                [(call.args[0], call.kwargs['room'], call.args[1]) for call in emit.call_args_list],
                [
                    ('response_request', 'empty-sid', {**empty_payload, **room_context}),
                    ('response_request', 'counter-sid', {**card_payload, **room_context}),
                    ('response_request', 'counter-sid', {**card_payload, **room_context}),
                ],
            )

            emit.reset_mock()

            def leave_after_first_send(_event, _payload, *, room):
                self.assertEqual(room, 'empty-sid')
                app.players['counter-sid'] = {'room_id': 'new-room'}

            emit.side_effect = leave_after_first_send
            self.assertEqual(app.emit_pending_response_requests(room), 1)
            emit.assert_called_once_with(
                'response_request', {**empty_payload, **room_context}, room='empty-sid',
            )

        self.assertEqual(
            [call.args for call in predictor.call_args_list],
            [(1, []), (2, counters), (2, counters), (3, []), (1, []), (4, []), (2, counters), (1, [])],
        )
        self.assertEqual(pending, original_pending)


    def test_budget_overflow_rolls_back_without_enabling_budget_globally(self):
        original_budget = app.SOLO_ACTION_WORK_BUDGET
        original_health = self.engine.players[0].health
        app.SOLO_ACTION_WORK_BUDGET = 1_000
        try:
            def mutate_past_budget():
                self.engine.players[0].health = 1
                for _ in range(1_001):
                    self.engine._consume_action_work()

            with self.assertRaises(ActionWorkBudgetExceeded):
                app._solo_mutate_engine(self.sid, self.engine, mutate_past_budget)
        finally:
            app.SOLO_ACTION_WORK_BUDGET = original_budget

        self.assertEqual(self.engine.players[0].health, original_health)
        self.assertFalse(hasattr(self.engine, '_action_work_budget_remaining'))
        self.engine._consume_action_work(10**9)

    def test_duplicate_action_for_same_session_is_soft_rejected(self):
        first_lock = app._try_acquire_solo_action(self.sid, 'test_action')
        self.assertIsNotNone(first_lock)
        try:
            with patch.object(app, 'soft_reject') as reject:
                second_lock = app._try_acquire_solo_action(self.sid, 'test_action')
            self.assertIsNone(second_lock)
            reject.assert_called_once()
            self.assertEqual(reject.call_args.args[2], 'ACTION_BUSY')
        finally:
            first_lock.release()

    @unittest.skipIf(app.eventlet is None, 'Eventlet is not installed')
    def test_cpu_worker_does_not_hold_the_global_state_lock(self):
        entered = app._NATIVE_THREADING.Event()
        finish = app._NATIVE_THREADING.Event()
        worker_thread_ids = []

        def blocked_native_probe():
            worker_thread_ids.append(app._NATIVE_THREADING.get_ident())
            entered.set()
            finish.wait(5)
            return True

        request_greenlet = app.eventlet.spawn(
            app._solo_safe_cpu_call,
            self.sid,
            'test_global_lock_probe',
            blocked_native_probe,
        )
        try:
            for _ in range(200):
                if entered.is_set():
                    break
                app.eventlet.sleep(0.01)
            self.assertTrue(entered.is_set())

            # Probe the Eventlet lock only from the hub thread.  Acquiring a
            # green lock from the native tpool thread would itself violate the
            # isolation contract this test is intended to protect.
            acquired = app._lock.acquire(blocking=False)
            self.assertTrue(acquired)
            if acquired:
                app._lock.release()

            finish.set()
            ok, value = request_greenlet.wait()
        finally:
            finish.set()
            request_greenlet.kill()

        self.assertTrue(ok)
        self.assertTrue(value)
        self.assertEqual(len(worker_thread_ids), 1)
        self.assertNotEqual(
            worker_thread_ids[0],
            app._NATIVE_THREADING.get_ident(),
        )

    def test_phelren_actions_do_not_compete_with_training_capacity(self):
        app.ai_test_sessions[self.sid] = {'thinking': False}
        self.assertTrue(app._SOLO_ACTION_CAPACITY.acquire(timeout=0.1))
        try:
            ok, value = app._solo_safe_cpu_call(
                self.sid,
                'phelren_capacity_probe',
                lambda: 'ready',
                offload=False,
            )
        finally:
            app._SOLO_ACTION_CAPACITY.release()
        self.assertTrue(ok)
        self.assertEqual(value, 'ready')

    def test_phelren_capacity_is_owned_inside_eventlet_tpool(self):
        app.ai_test_sessions[self.sid] = {
            'thinking': False,
            'session_id': 'phelren-tpool-ownership',
        }
        observed_inflight = []
        with patch(
            'eventlet.tpool.execute',
            side_effect=lambda runner: runner(),
        ) as execute:
            ok, value = app._solo_safe_cpu_call(
                self.sid,
                'phelren_tpool_probe',
                lambda: observed_inflight.append(
                    app._solo_action_inflight_snapshot()['phelren']
                ) or 'ready',
            )

        self.assertTrue(ok)
        self.assertEqual(value, 'ready')
        self.assertEqual(observed_inflight, [1])
        self.assertEqual(app._solo_action_inflight_snapshot()['phelren'], 0)
        execute.assert_called_once()

    @unittest.skipIf(app.eventlet is None, 'Eventlet is not installed')
    def test_first_tpool_setup_cancellation_does_not_install_guard(self):
        from greenlet import GreenletExit

        meta = {
            'thinking': False,
            'session_id': 'phelren-first-tpool-setup-cancel',
        }
        app.ai_test_sessions[self.sid] = meta

        with patch('eventlet.tpool.setup', side_effect=GreenletExit()):
            with self.assertRaises(GreenletExit):
                app._solo_safe_cpu_call(
                    self.sid,
                    'phelren_first_setup_cancel',
                    lambda: {'success': True},
                )

        self.assertNotIn('_phelren_native_completion', meta)
        self.assertNotIn('_pending_human_replay_action', meta)

    @unittest.skipIf(app.eventlet is None, 'Eventlet is not installed')
    def test_human_record_guard_exists_before_bridge_and_is_reused(self):
        meta = {
            'thinking': False,
            'session_id': 'phelren-record-staging-guard',
            'human_player_id': 0,
            'ai_player_id': 1,
            'action_index': 0,
            'diagnostic_metadata': {},
            'diagnostic_finished': True,
        }
        app.ai_test_sessions[self.sid] = meta
        room = app._create_ai_test_replay_room(self.sid, self.engine, meta)
        meta['replay_room'] = room
        observed_completion = []

        worker = Mock()

        def record_external(*_args, **_kwargs):
            completion = meta.get('_phelren_native_completion')
            observed_completion.append(completion)
            self.assertIsInstance(completion, dict)
            self.assertTrue(completion.get('staging'))
            with patch.object(app, 'soft_reject') as reject:
                self.assertIsNone(
                    app._try_acquire_solo_action(
                        self.sid,
                        'phelren_staging_concurrent_retry',
                    )
                )
            reject.assert_called_once()
            return {'decision_id': 'human-stage-1'}

        worker.record_external.side_effect = record_external
        with (
            patch.object(app, 'get_local_ai_worker', return_value=worker),
            patch('eventlet.tpool.execute', side_effect=lambda runner: runner()),
        ):
            self.assertTrue(
                app._record_ai_test_human_action(
                    self.sid,
                    self.engine,
                    'end_turn',
                    {},
                )
            )
            completion = meta.get('_phelren_native_completion')
            self.assertIs(completion, observed_completion[0])
            self.assertTrue(completion.get('staging'))
            ok, value = app._solo_safe_cpu_call(
                self.sid,
                'phelren_staging_handoff',
                lambda: {'success': True},
            )

        self.assertTrue(ok)
        self.assertEqual(value, {'success': True})
        self.assertFalse(completion.get('staging'))
        self.assertNotIn('_phelren_native_completion', meta)
        self.assertNotIn('_pending_human_replay_action', meta)

    def test_guarded_state_send_does_not_read_or_finish_intermediate_engine(self):
        meta = {
            'thinking': False,
            'session_id': 'phelren-guarded-state-send',
            'human_player_id': 0,
            'ai_player_id': 1,
        }
        completion = app._new_phelren_call_completion()
        meta['_phelren_native_completion'] = completion
        app.ai_test_sessions[self.sid] = meta
        self.engine.game_over = True

        with (
            patch.object(self.engine, 'get_public_state') as public_state,
            patch.object(app, '_maybe_finish_ai_test_session') as finish_session,
            patch.object(app, '_solo_emit_pending_after_state') as emit_pending,
        ):
            self.assertFalse(app.send_solo_state_with_pending(self.sid))

        public_state.assert_not_called()
        finish_session.assert_not_called()
        emit_pending.assert_not_called()
        self.assertTrue(meta.get('_phelren_refresh_after_completion'))

    def test_guarded_spectator_state_is_deferred_without_reading_engine(self):
        meta = {
            'thinking': False,
            'session_id': 'phelren-guarded-spectator-state',
            'human_player_id': 0,
            'ai_player_id': 1,
        }
        app.ai_test_sessions[self.sid] = meta
        room = app._create_ai_test_replay_room(self.sid, self.engine, meta)
        meta['replay_room'] = room
        spectator_sid = f'{self.sid}-spectator'
        app.players[spectator_sid] = {
            'nickname': 'Spectator',
            'status': 'spectating',
            'spectating_room': room.room_id,
            'spectate_perspective': 0,
        }
        room.spectators.append(spectator_sid)
        meta['_phelren_native_completion'] = app._new_phelren_call_completion()

        try:
            with (
                patch.object(app, 'build_spectate_state') as build_state,
                patch.object(app, 'broadcast_game_state') as schedule_broadcast,
            ):
                self.assertFalse(app.send_spectate_state_to(room, spectator_sid))
                self.assertFalse(app._send_spectate_state_internal(spectator_sid, room))

            build_state.assert_not_called()
            self.assertEqual(schedule_broadcast.call_count, 2)
            self.assertTrue(meta.get('_phelren_refresh_after_completion'))

            meta.pop('_phelren_native_completion', None)
            action_lock = room.action_lock
            self.assertTrue(action_lock.acquire(blocking=False))
            try:
                with (
                    patch.object(app, 'build_spectate_state') as busy_build_state,
                    patch.object(app, 'broadcast_game_state') as busy_broadcast,
                ):
                    self.assertFalse(app.send_spectate_state_to(room, spectator_sid))
                busy_build_state.assert_not_called()
                busy_broadcast.assert_called_once_with(room)
            finally:
                action_lock.release()
        finally:
            app.players.pop(spectator_sid, None)

    def test_phelren_history_disable_follows_engine_across_socket_rekey(self):
        meta = {
            'thinking': False,
            'session_id': 'phelren-engine-history-disable',
            'human_player_id': 0,
            'ai_player_id': 1,
        }
        app.ai_test_sessions[self.sid] = meta
        app._create_ai_test_replay_room(self.sid, self.engine, meta)

        with patch.object(
            app,
            '_solo_history_enabled',
            side_effect=AssertionError('global sid lookup must be short-circuited'),
        ):
            snapshot = app._solo_capture_undo_snapshot(
                'obsolete-socket-after-rekey',
                self.engine,
            )

        self.assertIsNone(snapshot)
        self.assertTrue(getattr(self.engine, '_solo_history_disabled', False))

    def test_terminal_phelren_session_is_preserved_while_guard_is_pending(self):
        meta = {
            'thinking': False,
            'session_id': 'phelren-terminal-preserve-guard',
            'human_player_id': 0,
            'ai_player_id': 1,
        }
        app.ai_test_sessions[self.sid] = meta
        room = app._create_ai_test_replay_room(self.sid, self.engine, meta)
        meta['replay_room'] = room
        app.rooms[room.room_id] = room
        self.engine.game_over = True
        self.engine.phase = 'game_over'
        meta['_phelren_native_completion'] = app._new_phelren_call_completion()

        with app._lock:
            self.assertTrue(
                app._preserve_ai_test_session_for_reconnect_locked(self.sid)
            )

        self.assertTrue(meta.get('owner_disconnected'))
        self.assertIs(app.rooms.get(room.room_id), room)

    @unittest.skipIf(app.eventlet is None, 'Eventlet is not installed')
    def test_staging_owner_exit_clears_guard_and_unblocks_reconnect_wait(self):
        meta = {
            'thinking': False,
            'session_id': 'phelren-staging-owner-exit',
            'human_player_id': 0,
            'ai_player_id': 1,
            'action_index': 0,
            'diagnostic_metadata': {},
            'diagnostic_finished': True,
        }
        app.ai_test_sessions[self.sid] = meta
        room = app._create_ai_test_replay_room(self.sid, self.engine, meta)
        meta['replay_room'] = room
        app.rooms[room.room_id] = room
        entered = app.eventlet.event.Event()
        release_bridge = app.eventlet.event.Event()
        worker = Mock()

        def blocked_record(*_args, **_kwargs):
            entered.send(True)
            release_bridge.wait()
            return {'decision_id': 'never-committed'}

        worker.record_external.side_effect = blocked_record
        with patch.object(app, 'get_local_ai_worker', return_value=worker):
            owner = app.eventlet.spawn(
                app._record_ai_test_human_action,
                self.sid,
                self.engine,
                'end_turn',
                {},
            )
            self.assertTrue(entered.wait())
            completion = meta.get('_phelren_native_completion')
            self.assertIsInstance(completion, dict)
            self.assertTrue(completion.get('staging'))

            reconnect_wait = app.eventlet.spawn(
                app._wait_for_phelren_staging_handoff,
                room.room_id,
                1.0,
            )
            app.eventlet.sleep(0.05)
            self.assertFalse(reconnect_wait.dead)
            self.assertIn(self.sid, app.ai_test_sessions)

            owner.kill()
            for _ in range(200):
                if '_phelren_native_completion' not in meta:
                    break
                app.eventlet.sleep(0.01)

            self.assertNotIn('_phelren_native_completion', meta)
            self.assertNotIn('_pending_human_replay_action', meta)
            self.assertTrue(reconnect_wait.wait())
            release_bridge.send(True)

    @unittest.skipIf(app.eventlet is None, 'Eventlet is not installed')
    def test_done_finalizer_cancellation_retries_replay_exactly_once(self):
        from greenlet import GreenletExit

        meta = {
            'thinking': False,
            'session_id': 'phelren-finalizer-retry-token',
            'human_player_id': 0,
            'ai_player_id': 1,
            'diagnostic_finished': True,
        }
        app.ai_test_sessions[self.sid] = meta
        room = app._create_ai_test_replay_room(self.sid, self.engine, meta)
        meta['replay_room'] = room
        meta['_pending_human_replay_action'] = {
            'kind': 'end_turn',
            'actor': 0,
            'payload': {},
        }
        original_record = app.record_room_replay_action
        interrupted = False

        def append_then_cancel(*args, **kwargs):
            nonlocal interrupted
            original_record(*args, **kwargs)
            if not interrupted and len(args) > 1 and args[1] == 'end_turn':
                interrupted = True
                raise GreenletExit()

        with patch.object(
            app,
            'record_room_replay_action',
            side_effect=append_then_cancel,
        ):
            request_greenlet = app.eventlet.spawn(
                app._solo_safe_cpu_call,
                self.sid,
                'phelren_finalizer_retry_token',
                lambda: {'success': True},
            )
            try:
                request_greenlet.wait()
            except GreenletExit:
                pass
            for _ in range(300):
                if (
                    '_phelren_native_completion' not in meta
                    and '_pending_human_replay_action' not in meta
                ):
                    break
                app.eventlet.sleep(0.01)

        committed = [
            action
            for action in room._replay_actions
            if action.get('type') == 'end_turn'
            and (action.get('payload') or {}).get('_phelren_replay_commit_token')
        ]
        self.assertTrue(interrupted)
        self.assertEqual(len(committed), 1)
        self.assertNotIn('_phelren_native_completion', meta)
        self.assertNotIn('_pending_human_replay_action', meta)

    @unittest.skipIf(app.eventlet is None, 'Eventlet is not installed')
    def test_completion_claim_is_atomic_for_two_waiting_hub_consumers(self):
        meta = {
            'thinking': False,
            'session_id': 'phelren-atomic-finalizer-claim',
            'human_player_id': 0,
            'ai_player_id': 1,
        }
        completion = app._new_phelren_call_completion()
        completion['status'] = app._PHELREN_CALL_OK
        completion['value'] = {'success': True}
        completion['done'].set()
        meta['_phelren_native_completion'] = completion
        app.ai_test_sessions[self.sid] = meta
        with app._lock:
            identity = app._phelren_action_identity_locked(self.sid)

        with patch.object(
            app,
            '_finish_phelren_completion_guard',
            return_value=True,
        ) as finish_guard:
            # Force both consumers to reach the same occupied global lock.
            # Once released, only the first may atomically claim completion.
            with app._lock:
                first = app.eventlet.spawn(
                    app._finalize_phelren_call_completion,
                    identity,
                    completion,
                )
                second = app.eventlet.spawn(
                    app._finalize_phelren_call_completion,
                    identity,
                    completion,
                )
                app.eventlet.sleep(0)
                app.eventlet.sleep(0)

            self.assertTrue(first.wait())
            self.assertTrue(second.wait())

        finish_guard.assert_called_once_with(
            identity,
            completion,
            accepted=True,
        )
        self.assertTrue(completion.get('claimed'))

    @unittest.skipIf(app.eventlet is None, 'Eventlet is not installed')
    def test_preclaim_lock_wait_cancellation_schedules_independent_finalizer(self):
        meta = {
            'thinking': False,
            'session_id': 'phelren-preclaim-cancel-retry',
            'human_player_id': 0,
            'ai_player_id': 1,
            'diagnostic_finished': True,
        }
        app.ai_test_sessions[self.sid] = meta
        room = app._create_ai_test_replay_room(self.sid, self.engine, meta)
        meta['replay_room'] = room
        meta['_pending_human_replay_action'] = {
            'kind': 'end_turn',
            'actor': 0,
            'payload': {},
        }
        completion = app._new_phelren_call_completion()
        completion['status'] = app._PHELREN_CALL_OK
        completion['value'] = {'success': True}
        completion['done'].set()
        meta['_phelren_native_completion'] = completion
        with app._lock:
            identity = app._phelren_action_identity_locked(self.sid)

        # Cancel the original request while it is queued before owning the
        # completion claim.  Its exception path must launch an independent
        # retry that survives this greenlet and finalizes exactly once.
        with app._lock:
            original = app.eventlet.spawn(
                app._finalize_phelren_call_completion,
                identity,
                completion,
            )
            app.eventlet.sleep(0)
            app.eventlet.sleep(0)
            original.kill()

        for _ in range(300):
            if (
                '_phelren_native_completion' not in meta
                and '_pending_human_replay_action' not in meta
            ):
                break
            app.eventlet.sleep(0.01)

        committed = [
            action
            for action in room._replay_actions
            if action.get('type') == 'end_turn'
            and (action.get('payload') or {}).get('_phelren_replay_commit_token')
        ]
        self.assertEqual(len(committed), 1)
        self.assertTrue(completion.get('finalized'))
        self.assertNotIn('_phelren_native_completion', meta)
        self.assertNotIn('_pending_human_replay_action', meta)

    @unittest.skipIf(app.eventlet is None, 'Eventlet is not installed')
    def test_post_replay_refresh_cancellation_retries_until_guard_clears(self):
        from greenlet import GreenletExit

        meta = {
            'thinking': False,
            'session_id': 'phelren-post-replay-refresh-retry',
            'human_player_id': 0,
            'ai_player_id': 1,
            'diagnostic_finished': True,
            '_phelren_refresh_after_completion': True,
        }
        app.ai_test_sessions[self.sid] = meta
        room = app._create_ai_test_replay_room(self.sid, self.engine, meta)
        meta['replay_room'] = room
        meta['_pending_human_replay_action'] = {
            'kind': 'end_turn',
            'actor': 0,
            'payload': {},
        }
        refresh_calls = []

        def cancel_first_refresh(target_sid):
            refresh_calls.append(target_sid)
            if len(refresh_calls) == 1:
                raise GreenletExit()
            return True

        with (
            patch.object(
                app,
                'send_ai_test_pregame_state',
                side_effect=cancel_first_refresh,
            ),
            patch.object(app, 'schedule_ai_test_match_timer'),
            patch.object(app, 'schedule_ai_test_pregame'),
            patch.object(app, 'schedule_ai_test_turn'),
            patch.object(app, 'broadcast_game_state'),
            patch.object(app, 'broadcast_lobby'),
        ):
            request_greenlet = app.eventlet.spawn(
                app._solo_safe_cpu_call,
                self.sid,
                'phelren_post_replay_refresh_retry',
                lambda: {'success': True},
            )
            try:
                request_greenlet.wait()
            except GreenletExit:
                pass
            for _ in range(300):
                if '_phelren_native_completion' not in meta:
                    break
                app.eventlet.sleep(0.01)

        self.assertEqual(refresh_calls, [self.sid, self.sid])
        self.assertNotIn('_phelren_native_completion', meta)
        self.assertNotIn('_pending_human_replay_action', meta)

    @unittest.skipIf(app.eventlet is None, 'Eventlet is not installed')
    def test_transient_replay_failure_keeps_native_success_and_refreshes_later(self):
        meta = {
            'thinking': False,
            'session_id': 'phelren-transient-replay-retry',
            'human_player_id': 0,
            'ai_player_id': 1,
            'diagnostic_finished': True,
        }
        app.ai_test_sessions[self.sid] = meta
        room = app._create_ai_test_replay_room(self.sid, self.engine, meta)
        meta['replay_room'] = room
        meta['_pending_human_replay_action'] = {
            'kind': 'end_turn',
            'actor': 0,
            'payload': {},
        }
        original_record = app._record_ai_test_replay_action
        attempts = []

        def fail_once_then_record(*args, **kwargs):
            attempts.append(True)
            if len(attempts) == 1:
                return False
            return original_record(*args, **kwargs)

        with (
            patch.object(
                app,
                '_record_ai_test_replay_action',
                side_effect=fail_once_then_record,
            ),
            patch.object(app, 'send_ai_test_pregame_state', return_value=True),
            patch.object(app, 'schedule_ai_test_match_timer'),
            patch.object(app, 'schedule_ai_test_pregame'),
            patch.object(app, 'schedule_ai_test_turn'),
            patch.object(app, 'broadcast_game_state'),
            patch.object(app, 'broadcast_lobby'),
        ):
            ok, value = app._solo_safe_cpu_call(
                self.sid,
                'phelren_transient_replay_retry',
                lambda: {'success': True},
            )
            for _ in range(300):
                if '_phelren_native_completion' not in meta:
                    break
                app.eventlet.sleep(0.01)

        self.assertTrue(ok)
        self.assertEqual(value, {'success': True})
        self.assertEqual(len(attempts), 2)
        self.assertNotIn('_phelren_native_completion', meta)
        self.assertNotIn('_pending_human_replay_action', meta)

    def test_truncated_replay_does_not_leave_completion_guard(self):
        meta = {
            'thinking': False,
            'session_id': 'phelren-truncated-replay-finalize',
            'human_player_id': 0,
            'ai_player_id': 1,
            'diagnostic_finished': True,
        }
        app.ai_test_sessions[self.sid] = meta
        room = app._create_ai_test_replay_room(self.sid, self.engine, meta)
        meta['replay_room'] = room
        room._replay_actions = [
            {'type': 'existing', 'payload': {}}
            for _ in range(app.REPLAY_MAX_ACTIONS)
        ]
        meta['_pending_human_replay_action'] = {
            'kind': 'end_turn',
            'actor': 0,
            'payload': {},
        }

        with patch.object(app, '_record_ai_test_replay_action') as record_action:
            ok, value = app._solo_safe_cpu_call(
                self.sid,
                'phelren_truncated_replay_finalize',
                lambda: {'success': True},
            )

        self.assertTrue(ok)
        self.assertEqual(value, {'success': True})
        self.assertTrue(room._replay_truncated)
        record_action.assert_not_called()
        self.assertNotIn('_phelren_native_completion', meta)
        self.assertNotIn('_pending_human_replay_action', meta)

    @unittest.skipIf(app.eventlet is None, 'Eventlet is not installed')
    def test_phelren_replay_finalizes_on_hub_after_real_tpool_mutation(self):
        meta = {
            'thinking': False,
            'session_id': 'phelren-replay-thread-boundary',
            'human_player_id': 0,
            'ai_player_id': 1,
            'diagnostic_finished': True,
        }
        app.ai_test_sessions[self.sid] = meta
        meta['replay_room'] = app._create_ai_test_replay_room(
            self.sid,
            self.engine,
            meta,
        )
        meta['_pending_human_replay_action'] = {
            'kind': 'end_turn',
            'actor': 0,
            'payload': {},
        }
        request_thread_id = app._NATIVE_THREADING.get_ident()
        worker_thread_ids = []
        flush_thread_ids = []
        original_flush = app._flush_ai_test_human_replay_action

        def observed_flush(*args, **kwargs):
            flush_thread_ids.append(app._NATIVE_THREADING.get_ident())
            self.assertEqual(flush_thread_ids[-1], request_thread_id)
            return original_flush(*args, **kwargs)

        def mutate():
            worker_thread_ids.append(app._NATIVE_THREADING.get_ident())
            return {'success': True}

        with patch.object(
            app,
            '_flush_ai_test_human_replay_action',
            side_effect=observed_flush,
        ):
            ok, outcome = app._solo_safe_cpu_call(
                self.sid,
                'phelren_replay_thread_boundary',
                lambda: app._solo_mutate_engine(self.sid, self.engine, mutate),
            )

        self.assertTrue(ok)
        self.assertEqual(outcome[0], {'success': True})
        self.assertEqual(flush_thread_ids, [request_thread_id])
        self.assertEqual(len(worker_thread_ids), 1)
        self.assertNotEqual(worker_thread_ids[0], request_thread_id)
        self.assertNotIn('_pending_human_replay_action', meta)
        self.assertEqual(meta['replay_room']._replay_actions[-1]['type'], 'end_turn')
        self.assertEqual(app._solo_action_inflight_snapshot()['phelren'], 0)

    @unittest.skipIf(app.eventlet is None, 'Eventlet is not installed')
    def test_phelren_failed_native_mutation_clears_replay_on_hub(self):
        original_health = self.engine.players[0].health
        meta = {
            'thinking': False,
            'session_id': 'phelren-replay-failure-boundary',
            'human_player_id': 0,
            'ai_player_id': 1,
            'diagnostic_finished': True,
            '_pending_human_replay_action': {
                'kind': 'end_turn',
                'actor': 0,
                'payload': {},
            },
        }
        app.ai_test_sessions[self.sid] = meta
        request_thread_id = app._NATIVE_THREADING.get_ident()
        worker_thread_ids = []
        flush_thread_ids = []
        original_flush = app._flush_ai_test_human_replay_action

        def observed_flush(*args, **kwargs):
            flush_thread_ids.append(app._NATIVE_THREADING.get_ident())
            self.assertEqual(flush_thread_ids[-1], request_thread_id)
            return original_flush(*args, **kwargs)

        def fail_after_mutation():
            worker_thread_ids.append(app._NATIVE_THREADING.get_ident())
            self.engine.players[0].health = 1
            raise RuntimeError('expected native mutation failure')

        with (
            patch.object(
                app,
                '_flush_ai_test_human_replay_action',
                side_effect=observed_flush,
            ),
            patch.object(app.traceback, 'print_exc'),
            patch.object(app, 'admin_event'),
            patch.object(app.socketio, 'emit'),
        ):
            ok, outcome = app._solo_safe_cpu_call(
                self.sid,
                'phelren_replay_failure_boundary',
                lambda: app._solo_mutate_engine(
                    self.sid,
                    self.engine,
                    fail_after_mutation,
                ),
            )

        self.assertFalse(ok)
        self.assertIsNone(outcome)
        self.assertEqual(flush_thread_ids, [request_thread_id])
        self.assertEqual(len(worker_thread_ids), 1)
        self.assertNotEqual(worker_thread_ids[0], request_thread_id)
        self.assertNotIn('_pending_human_replay_action', meta)
        self.assertEqual(self.engine.players[0].health, original_health)
        self.assertEqual(app._solo_action_inflight_snapshot()['phelren'], 0)

    @unittest.skipIf(app.eventlet is None, 'Eventlet is not installed')
    def test_cancelled_request_replays_late_success_once_on_hub(self):
        meta = {
            'thinking': False,
            'session_id': 'phelren-cancelled-replay-success',
            'human_player_id': 0,
            'ai_player_id': 1,
            'diagnostic_finished': True,
        }
        app.ai_test_sessions[self.sid] = meta
        room = app._create_ai_test_replay_room(self.sid, self.engine, meta)
        meta['replay_room'] = room
        meta['_pending_human_replay_action'] = {
            'kind': 'end_turn',
            'actor': 0,
            'payload': {},
        }
        original_health = self.engine.players[0].health
        entered = app._NATIVE_THREADING.Event()
        finish = app._NATIVE_THREADING.Event()
        request_thread_id = app._NATIVE_THREADING.get_ident()
        flush_thread_ids = []
        original_flush = app._flush_ai_test_human_replay_action
        replay_count_before = sum(
            1 for action in room._replay_actions if action.get('type') == 'end_turn'
        )

        def observed_flush(*args, **kwargs):
            flush_thread_ids.append(app._NATIVE_THREADING.get_ident())
            self.assertEqual(flush_thread_ids[-1], request_thread_id)
            return original_flush(*args, **kwargs)

        def mutate_then_wait():
            self.engine.players[0].health = original_health - 1
            entered.set()
            finish.wait(5)
            return {'success': True}

        with patch.object(
            app,
            '_flush_ai_test_human_replay_action',
            side_effect=observed_flush,
        ):
            request_greenlet = app.eventlet.spawn(
                app._solo_safe_cpu_call,
                self.sid,
                'phelren_cancelled_replay_success',
                lambda: app._solo_mutate_engine(
                    self.sid,
                    self.engine,
                    mutate_then_wait,
                ),
            )
            try:
                for _ in range(200):
                    if entered.is_set():
                        break
                    app.eventlet.sleep(0.01)
                self.assertTrue(entered.is_set())
                request_greenlet.kill()
                self.assertIn('_pending_human_replay_action', meta)
                with patch.object(app, 'soft_reject') as reject:
                    self.assertIsNone(
                        app._try_acquire_solo_action(
                            self.sid,
                            'phelren_cancelled_replay_retry',
                        )
                    )
                reject.assert_called_once()
                finish.set()
                for _ in range(200):
                    if (
                        '_pending_human_replay_action' not in meta
                        and app._solo_action_inflight_snapshot()['phelren'] == 0
                    ):
                        break
                    app.eventlet.sleep(0.01)
            finally:
                finish.set()
                request_greenlet.kill()

        self.assertEqual(self.engine.players[0].health, original_health - 1)
        self.assertNotIn('_pending_human_replay_action', meta)
        self.assertEqual(flush_thread_ids, [request_thread_id])
        self.assertEqual(
            sum(1 for action in room._replay_actions if action.get('type') == 'end_turn'),
            replay_count_before + 1,
        )
        self.assertEqual(app._solo_action_inflight_snapshot()['phelren'], 0)

    @unittest.skipIf(app.eventlet is None, 'Eventlet is not installed')
    def test_cancelled_request_clears_late_native_failure_on_hub(self):
        meta = {
            'thinking': False,
            'session_id': 'phelren-cancelled-replay-failure',
            'human_player_id': 0,
            'ai_player_id': 1,
            'diagnostic_finished': True,
        }
        app.ai_test_sessions[self.sid] = meta
        room = app._create_ai_test_replay_room(self.sid, self.engine, meta)
        meta['replay_room'] = room
        meta['_pending_human_replay_action'] = {
            'kind': 'end_turn',
            'actor': 0,
            'payload': {},
        }
        original_health = self.engine.players[0].health
        entered = app._NATIVE_THREADING.Event()
        finish = app._NATIVE_THREADING.Event()
        request_thread_id = app._NATIVE_THREADING.get_ident()
        flush_thread_ids = []
        original_flush = app._flush_ai_test_human_replay_action
        replay_count_before = len(room._replay_actions)

        def observed_flush(*args, **kwargs):
            flush_thread_ids.append(app._NATIVE_THREADING.get_ident())
            self.assertEqual(flush_thread_ids[-1], request_thread_id)
            return original_flush(*args, **kwargs)

        def mutate_then_fail():
            self.engine.players[0].health = 1
            entered.set()
            finish.wait(5)
            raise RuntimeError('expected late native failure')

        with patch.object(
            app,
            '_flush_ai_test_human_replay_action',
            side_effect=observed_flush,
        ):
            request_greenlet = app.eventlet.spawn(
                app._solo_safe_cpu_call,
                self.sid,
                'phelren_cancelled_replay_failure',
                lambda: app._solo_mutate_engine(
                    self.sid,
                    self.engine,
                    mutate_then_fail,
                ),
            )
            try:
                for _ in range(200):
                    if entered.is_set():
                        break
                    app.eventlet.sleep(0.01)
                self.assertTrue(entered.is_set())
                request_greenlet.kill()
                self.assertIn('_pending_human_replay_action', meta)
                finish.set()
                for _ in range(200):
                    if (
                        '_pending_human_replay_action' not in meta
                        and app._solo_action_inflight_snapshot()['phelren'] == 0
                    ):
                        break
                    app.eventlet.sleep(0.01)
            finally:
                finish.set()
                request_greenlet.kill()

        self.assertEqual(self.engine.players[0].health, original_health)
        self.assertNotIn('_pending_human_replay_action', meta)
        self.assertEqual(flush_thread_ids, [request_thread_id])
        self.assertEqual(len(room._replay_actions), replay_count_before)
        self.assertEqual(app._solo_action_inflight_snapshot()['phelren'], 0)

    @unittest.skipIf(app.eventlet is None, 'Eventlet is not installed')
    def test_native_completion_replays_once_after_session_rekey(self):
        new_sid = f'{self.sid}-reconnected'
        meta = {
            'thinking': False,
            'session_id': 'phelren-rekey-replay-success',
            'human_player_id': 0,
            'ai_player_id': 1,
            'diagnostic_finished': True,
        }
        app.ai_test_sessions[self.sid] = meta
        room = app._create_ai_test_replay_room(self.sid, self.engine, meta)
        meta['replay_room'] = room
        meta['_pending_human_replay_action'] = {
            'kind': 'end_turn',
            'actor': 0,
            'payload': {},
        }
        entered = app._NATIVE_THREADING.Event()
        finish = app._NATIVE_THREADING.Event()
        replay_count_before = sum(
            1 for action in room._replay_actions if action.get('type') == 'end_turn'
        )

        def mutate_then_wait():
            entered.set()
            finish.wait(5)
            return {'success': True}

        request_greenlet = app.eventlet.spawn(
            app._solo_safe_cpu_call,
            self.sid,
            'phelren_rekey_replay_success',
            lambda: app._solo_mutate_engine(
                self.sid,
                self.engine,
                mutate_then_wait,
            ),
        )
        try:
            for _ in range(200):
                if entered.is_set():
                    break
                app.eventlet.sleep(0.01)
            self.assertTrue(entered.is_set())
            with app._lock:
                self.assertTrue(
                    app._rekey_ai_test_session_locked(
                        self.sid,
                        new_sid,
                        room,
                        0,
                    )
                )
            with patch.object(app, 'soft_reject') as reject:
                self.assertIsNone(
                    app._try_acquire_solo_action(
                        new_sid,
                        'phelren_rekey_concurrent_retry',
                    )
                )
            reject.assert_called_once()
            finish.set()
            ok, outcome = request_greenlet.wait()

            self.assertTrue(ok)
            self.assertEqual(outcome[0], {'success': True})
            self.assertIs(app.ai_test_sessions.get(new_sid), meta)
            self.assertNotIn('_pending_human_replay_action', meta)
            self.assertEqual(
                sum(
                    1 for action in room._replay_actions
                    if action.get('type') == 'end_turn'
                ),
                replay_count_before + 1,
            )
        finally:
            finish.set()
            request_greenlet.kill()
            with app._lock:
                app._drop_solo_session_locked(new_sid)

    @unittest.skipIf(app.eventlet is None, 'Eventlet is not installed')
    def test_completed_native_result_wins_over_tpool_delivery_error(self):
        meta = {
            'thinking': False,
            'session_id': 'phelren-tpool-delivery-recovery',
            'human_player_id': 0,
            'ai_player_id': 1,
            'diagnostic_finished': True,
        }
        app.ai_test_sessions[self.sid] = meta
        room = app._create_ai_test_replay_room(self.sid, self.engine, meta)
        meta['replay_room'] = room
        meta['_pending_human_replay_action'] = {
            'kind': 'end_turn',
            'actor': 0,
            'payload': {},
        }
        original_health = self.engine.players[0].health
        original_execute = app.eventlet.tpool.execute
        replay_count_before = sum(
            1 for action in room._replay_actions if action.get('type') == 'end_turn'
        )

        def fail_after_native_completion(runner):
            original_execute(runner)
            raise RuntimeError('expected tpool delivery failure')

        def mutate():
            self.engine.players[0].health = original_health - 1
            return {'success': True}

        with (
            patch(
                'eventlet.tpool.execute',
                side_effect=fail_after_native_completion,
            ),
            patch.object(app, 'admin_event') as admin_event,
            patch.object(app.socketio, 'emit') as socket_emit,
        ):
            ok, outcome = app._solo_safe_cpu_call(
                self.sid,
                'phelren_tpool_delivery_recovery',
                lambda: app._solo_mutate_engine(self.sid, self.engine, mutate),
            )

        self.assertTrue(ok)
        self.assertEqual(outcome[0], {'success': True})
        self.assertEqual(self.engine.players[0].health, original_health - 1)
        self.assertNotIn('_pending_human_replay_action', meta)
        self.assertNotIn('_phelren_native_completion', meta)
        self.assertEqual(
            sum(1 for action in room._replay_actions if action.get('type') == 'end_turn'),
            replay_count_before + 1,
        )
        self.assertTrue(
            any(
                'tpool delivery error' in str(call.args[1])
                for call in admin_event.call_args_list
                if len(call.args) > 1
            )
        )
        socket_emit.assert_not_called()

    def test_phelren_worker_releases_capacity_if_request_greenlet_disappears(self):
        class RequestCancelled(BaseException):
            pass

        app.ai_test_sessions[self.sid] = {
            'thinking': False,
            'session_id': 'phelren-cancelled-request',
        }
        capacity = Mock()
        capacity.acquire.return_value = True

        def execute_after_worker_finishes(runner):
            runner()
            raise RequestCancelled()

        with (
            patch.object(app, '_PHELREN_ACTION_CAPACITY', capacity),
            patch('eventlet.tpool.execute', side_effect=execute_after_worker_finishes),
        ):
            with self.assertRaises(RequestCancelled):
                app._solo_safe_cpu_call(
                    self.sid,
                    'phelren_cancelled_request_probe',
                    lambda: 'finished',
                )

        capacity.release.assert_called_once_with()
        self.assertEqual(app._solo_action_inflight_snapshot()['phelren'], 0)

    @unittest.skipIf(app.eventlet is None, 'Eventlet is not installed')
    def test_real_tpool_worker_survives_request_greenlet_cancellation(self):
        app.ai_test_sessions[self.sid] = {
            'thinking': False,
            'session_id': 'phelren-real-cancel',
        }
        entered = app._NATIVE_THREADING.Event()
        finish = app._NATIVE_THREADING.Event()

        def native_action():
            entered.set()
            finish.wait(5)
            return 'finished-after-cancel'

        request_greenlet = app.eventlet.spawn(
            app._solo_safe_cpu_call,
            self.sid,
            'phelren_real_cancel_probe',
            native_action,
        )
        try:
            for _ in range(200):
                if entered.is_set():
                    break
                app.eventlet.sleep(0.01)
            self.assertTrue(entered.is_set())
            request_greenlet.kill()
            finish.set()
            for _ in range(200):
                if app._solo_action_inflight_snapshot()['phelren'] == 0:
                    break
                app.eventlet.sleep(0.01)
            self.assertEqual(app._solo_action_inflight_snapshot()['phelren'], 0)
            self.assertTrue(app._PHELREN_ACTION_CAPACITY.acquire(timeout=0))
            app._PHELREN_ACTION_CAPACITY.release()
        finally:
            finish.set()
            request_greenlet.kill()

    def test_stale_terminal_generation_rotates_without_cross_releasing(self):
        entered = app._NATIVE_THREADING.Event()
        finish = app._NATIVE_THREADING.Event()
        results = []
        waiter_results = []
        waiter_executed = []
        with app._PHELREN_ACTION_STATE_LOCK:
            self.assertFalse(app._PHELREN_ACTION_INFLIGHT)
            original_capacity = app._PHELREN_ACTION_CAPACITY
            original_generation = app._PHELREN_ACTION_GENERATION
            original_token = app._PHELREN_ACTION_TOKEN
            original_retired_identities = set(app._PHELREN_RETIRED_IDENTITIES)
            original_recovery_count = app._PHELREN_CAPACITY_RECOVERY_COUNT
            original_last_recovery = app._PHELREN_CAPACITY_LAST_RECOVERY_AT
            old_capacity = app._NATIVE_THREADING.BoundedSemaphore(1)
            app._PHELREN_ACTION_CAPACITY = old_capacity
            app._PHELREN_ACTION_GENERATION = original_generation + 100
            app._PHELREN_CAPACITY_RECOVERY_COUNT = 0
            app._PHELREN_CAPACITY_LAST_RECOVERY_AT = 0.0

        identity = {
            'sid': 'retired-phelren-sid',
            'session_id': 'retired-phelren-session',
            'room_id': 987654321,
            'engine_id': -1,
        }

        def blocked_action():
            entered.set()
            finish.wait(5)
            return 'late-result'

        worker = app._NATIVE_THREADING.Thread(
            target=lambda: results.append(
                app._run_phelren_capacity_call(identity, 'retired_probe', blocked_action)
            ),
            daemon=True,
        )
        waiter = app._NATIVE_THREADING.Thread(
            target=lambda: waiter_results.append(
                app._run_phelren_capacity_call(
                    {**identity, 'sid': 'retired-phelren-waiter'},
                    'retired_waiter_probe',
                    lambda: waiter_executed.append(True),
                )
            ),
            daemon=True,
        )
        try:
            with (
                patch.object(app, 'PHELREN_MAX_CONCURRENT_ACTIONS', 1),
                patch.object(app, 'PHELREN_ACTION_STALE_SECONDS', 0.0),
                patch.object(app, 'PHELREN_CAPACITY_RECOVERY_COOLDOWN_SECONDS', 0.0),
                patch.object(app, 'PHELREN_CAPACITY_MAX_RECOVERIES', 2),
            ):
                worker.start()
                self.assertTrue(entered.wait(2))
                waiter.start()
                for _ in range(100):
                    if app._phelren_action_state_snapshot()['current_waiting_count'] == 1:
                        break
                    app.time.sleep(0.01)
                self.assertEqual(
                    app._phelren_action_state_snapshot()['current_waiting_count'],
                    1,
                )
                self.assertTrue(app._recover_stale_phelren_capacity())
                replacement = app._PHELREN_ACTION_CAPACITY
                self.assertIsNot(replacement, old_capacity)
                self.assertTrue(replacement.acquire(timeout=0))
                replacement.release()
                finish.set()
                worker.join(2)
                waiter.join(2)

            self.assertFalse(worker.is_alive())
            self.assertFalse(waiter.is_alive())
            self.assertEqual(results, [(app._PHELREN_CALL_ABANDONED, None)])
            self.assertEqual(waiter_results, [(app._PHELREN_CALL_ABANDONED, None)])
            self.assertEqual(waiter_executed, [])
            self.assertTrue(old_capacity.acquire(timeout=0))
            old_capacity.release()
            self.assertTrue(replacement.acquire(timeout=0))
            replacement.release()
        finally:
            finish.set()
            worker.join(2)
            waiter.join(2)
            with app._PHELREN_ACTION_STATE_LOCK:
                app._PHELREN_ACTION_INFLIGHT.clear()
                app._PHELREN_ACTION_CAPACITY = original_capacity
                app._PHELREN_ACTION_GENERATION = original_generation
                app._PHELREN_ACTION_TOKEN = original_token
                app._PHELREN_RETIRED_IDENTITIES.clear()
                app._PHELREN_RETIRED_IDENTITIES.update(original_retired_identities)
                app._PHELREN_CAPACITY_RECOVERY_COUNT = original_recovery_count
                app._PHELREN_CAPACITY_LAST_RECOVERY_AT = original_last_recovery

    def test_rekeyed_live_session_is_not_treated_as_an_orphan(self):
        app.ai_test_sessions[self.sid] = {
            'thinking': False,
            'session_id': 'stable-logical-session',
            'owner_disconnected': False,
        }
        with app._lock:
            identity = app._phelren_action_identity_locked(self.sid)
        identity['sid'] = 'obsolete-socket-id'

        with app._PHELREN_ACTION_STATE_LOCK:
            self.assertFalse(app._PHELREN_ACTION_INFLIGHT)
            original_capacity = app._PHELREN_ACTION_CAPACITY
            original_generation = app._PHELREN_ACTION_GENERATION
            original_token = app._PHELREN_ACTION_TOKEN
            original_recovery_count = app._PHELREN_CAPACITY_RECOVERY_COUNT
            original_last_recovery = app._PHELREN_CAPACITY_LAST_RECOVERY_AT
            test_capacity = app._NATIVE_THREADING.BoundedSemaphore(1)
            app._PHELREN_ACTION_CAPACITY = test_capacity
            app._PHELREN_ACTION_GENERATION = original_generation + 200
            app._PHELREN_CAPACITY_RECOVERY_COUNT = 0
            app._PHELREN_CAPACITY_LAST_RECOVERY_AT = 0.0

        token = None
        acquired = False
        try:
            token, capacity, generation = app._register_phelren_action_waiter(
                identity,
                'live_rekey_probe',
            )
            acquired = capacity.acquire(timeout=0)
            self.assertTrue(acquired)
            with app._PHELREN_ACTION_STATE_LOCK:
                record = app._PHELREN_ACTION_INFLIGHT[token]
                record['state'] = 'running'
                record['started_at'] = app.time.monotonic() - 60
            with (
                patch.object(app, 'PHELREN_MAX_CONCURRENT_ACTIONS', 1),
                patch.object(app, 'PHELREN_ACTION_STALE_SECONDS', 0.0),
                patch.object(app, 'PHELREN_CAPACITY_RECOVERY_COOLDOWN_SECONDS', 0.0),
                patch.object(app, 'PHELREN_CAPACITY_MAX_RECOVERIES', 2),
            ):
                self.assertFalse(app._recover_stale_phelren_capacity())
                self.assertEqual(app._PHELREN_ACTION_GENERATION, generation)
                self.assertIs(app._PHELREN_ACTION_CAPACITY, test_capacity)
        finally:
            with app._PHELREN_ACTION_STATE_LOCK:
                if token is not None:
                    app._PHELREN_ACTION_INFLIGHT.pop(token, None)
                if acquired:
                    test_capacity.release()
                app._PHELREN_ACTION_CAPACITY = original_capacity
                app._PHELREN_ACTION_GENERATION = original_generation
                app._PHELREN_ACTION_TOKEN = original_token
                app._PHELREN_CAPACITY_RECOVERY_COUNT = original_recovery_count
                app._PHELREN_CAPACITY_LAST_RECOVERY_AT = original_last_recovery

    def test_phelren_busy_message_does_not_refer_to_training(self):
        app.ai_test_sessions[self.sid] = {
            'thinking': False,
            'session_id': 'phelren-busy-replay-cleanup',
            'diagnostic_finished': True,
            '_pending_human_replay_action': {
                'kind': 'end_turn',
                'actor': 0,
                'payload': {},
            },
        }
        unavailable = Mock()
        unavailable.acquire.return_value = False
        with (
            patch.object(app, '_PHELREN_ACTION_CAPACITY', unavailable),
            patch.object(app, 'soft_reject') as reject,
            patch('eventlet.tpool.execute', side_effect=lambda runner: runner()),
        ):
            ok, value = app._solo_safe_cpu_call(
                self.sid,
                'phelren_busy_probe',
                lambda: None,
                offload=False,
            )
        self.assertFalse(ok)
        self.assertIsNone(value)
        unavailable.acquire.assert_called_once_with(timeout=app.PHELREN_ACTION_QUEUE_WAIT_SECONDS)
        self.assertEqual(reject.call_args.kwargs['message'], 'Phelren 运算繁忙，请稍后重试')
        self.assertNotIn(
            '_pending_human_replay_action',
            app.ai_test_sessions[self.sid],
        )

    def test_official_loadout_is_reused_between_guest_sessions(self):
        disabled_mods = ['test-disabled-mod.gtnmod']
        with app._SOLO_LOADOUT_CACHE_LOCK:
            app._SOLO_LOADOUT_CACHE.clear()
        with patch.object(app, 'build_mod_loadout', wraps=app.build_mod_loadout) as build:
            first = app._cached_official_solo_loadout(disabled_mods)
            second = app._cached_official_solo_loadout(disabled_mods)
        self.assertIs(first, second)
        self.assertEqual(build.call_count, 1)

    def test_solo_deck_limit_accepts_50_and_rejects_51_cards(self):
        valid_deck = ['Basic'] * 50
        self.assertEqual(app.validate_solo_deck_entries(valid_deck), valid_deck)
        with self.assertRaises(ValueError):
            app.validate_solo_deck_entries(valid_deck + ['Basic'])


class SoloSocketFlowTests(unittest.TestCase):
    def test_single_card_prediction_consumes_only_its_own_snapshot(self):
        client = app.socketio.test_client(app.app)
        sid = app.socketio.server.manager.sid_from_eio_sid(client.eio_sid, '/')
        try:
            client.emit('solo_start', {'deck0': ['Basic'] * 15, 'deck1': ['Basic'] * 15})
            state = next(event['args'][0] for event in client.get_received() if event['name'] == 'solo_state')
            actor = state['your_id']
            target = 1 - actor
            live = app.solo_sessions[sid]
            choices = [
                {'player_id': actor, 'instance_id': card['instance_id'], 'target_player_id': target}
                for card in state['you']['hand'][:2]
            ]
            self.assertEqual(len(choices), 2)
            first_id = choices[0]['instance_id']
            live_before = live.get_public_state(actor)
            history_counts = (len(live._solo_undo_stack), len(live._solo_redo_stack))
            original_copy = type(live).__deepcopy__
            copied = []
            clones = []

            def track_copy(source, memo):
                copied.append(source)
                clone = original_copy(source, memo)
                clones.append(clone)
                return clone

            def request_predictions(entries):
                client.emit('predict_hand', {
                    'cards': entries, 'solo_revision': state['solo_revision'], 'match_key': state['match_key'],
                })
                result = next(event['args'][0] for event in client.get_received()
                              if event['name'] == 'play_predictions')
                self.assertEqual(result['log_len'], state['log_total'])
                self.assertEqual(result['solo_revision'], state['solo_revision'])
                return result['predictions']

            with patch.object(type(live), '__deepcopy__', track_copy):
                one = request_predictions(choices[:1])
                self.assertEqual(copied, [live])
                key = f'{actor}:{first_id}:{target}'
                self.assertTrue(one[key]['played'])
                self.assertIsNone(clones[0].players[0]._draw_callback)

                copied.clear()
                clones.clear()
                two = request_predictions(choices)
                self.assertEqual(len(copied), 3)
                self.assertIs(copied[0], live)
                self.assertIs(copied[1], copied[2])
                self.assertIsNot(copied[1], live)
                self.assertEqual(one[key], two[key])
                self.assertTrue(all(clone.players[0]._draw_callback is None for clone in clones))
                self.assertIs(live.players[0]._draw_callback.__self__, live)

                hidden = dict(choices[0], player_id=target)
                rejected = request_predictions([hidden])
                self.assertEqual(rejected[f'{target}:{first_id}:{target}'], {'ok': False, 'error': 'not-visible'})

            self.assertEqual(live.get_public_state(actor), live_before)
            self.assertEqual((len(live._solo_undo_stack), len(live._solo_redo_stack)), history_counts)
        finally:
            client.disconnect()

    def test_training_prediction_does_not_block_a_turn_or_publish_stale_results(self):
        client = app.socketio.test_client(app.app)
        try:
            client.emit('solo_start', {'deck0': ['Basic'] * 15, 'deck1': ['Basic'] * 15})
            initial = next(event['args'][0] for event in client.get_received()
                           if event['name'] == 'solo_state')
            prediction = {
                'match_key': initial['match_key'], 'solo_revision': initial['solo_revision'],
                'cards': [{'player_id': 0, 'instance_id': initial['you']['hand'][0]['instance_id']}],
            }

            def evaluate_after_the_player_moves(work):
                client.emit('solo_end_turn', {})
                return work()

            with patch.object(app, 'run_off_event_loop', side_effect=evaluate_after_the_player_moves):
                client.emit('predict_hand', prediction)
            events = client.get_received()
            self.assertEqual([event['name'] for event in events], ['solo_state'])
            after_turn = events[0]['args'][0]
            self.assertEqual(after_turn['your_id'], 1)
            self.assertGreater(after_turn['solo_revision'], initial['solo_revision'])

            client.emit('solo_undo', {})
            restored = next(event['args'][0] for event in client.get_received()
                            if event['name'] == 'solo_state')
            self.assertEqual(restored['your_id'], 0)
            self.assertGreater(restored['solo_revision'], after_turn['solo_revision'])
            with patch.object(app, 'run_off_event_loop') as execute:
                client.emit('predict_hand', prediction)
            execute.assert_not_called()
            self.assertEqual(client.get_received(), [])
        finally:
            client.disconnect()

    def test_training_starts_with_ordered_decks_and_the_normal_game_start_hook(self):
        client = app.socketio.test_client(app.app)
        sid = app.socketio.server.manager.sid_from_eio_sid(client.eio_sid, '/')
        original_engine_factory = app._new_solo_engine
        hook_message = 'test training match-start hook'

        def engine_with_start_hook(*args, **kwargs):
            engine = original_engine_factory(*args, **kwargs)
            engine.v2_event_hooks = [
                *engine.v2_event_hooks,
                {'hook': 'on_match_start', 'steps': [{'op': 'log', 'message': hook_message}]},
            ]
            return engine

        try:
            with patch.object(app, '_new_solo_engine', side_effect=engine_with_start_hook):
                client.emit('solo_start', {
                    'deck0': [{'def_id': 'Basic', 'instance_flags': ['sprout']}, 'Leaf', 'Basic', 'Rose'],
                    'deck1': ['Basic'] * 15,
                    'event0': 1,
                    'event1': 7,
                })
            events = client.get_received()
            engine = app.solo_sessions[sid]
            self.assertEqual([event['name'] for event in events], ['game_phase', 'solo_state'])
            self.assertIs(type(engine), app.GameEngine)
            self.assertEqual((engine.phase, engine.round_num, engine.first_player), ('action', 1, 0))
            self.assertTrue(engine._game_start_applied)
            self.assertTrue(all(type(deck) is bytes for deck in engine._garden_initial_decks))
            self.assertFalse(engine.mulligan_enabled)
            self.assertEqual(engine.opening_event_picks, [None, None])
            self.assertEqual(engine.opening_event_sub_choices, [None, None])
            self.assertEqual([card.def_id for card in engine.players[0].hand], ['Basic', 'Leaf', 'Basic'])
            self.assertIn('sprout', engine.players[0].hand[0].instance_flags)
            self.assertEqual([card.def_id for card in engine.players[0].deck], ['Rose'])
            self.assertEqual(engine.players[1].elixir, 0)
            self.assertEqual(engine.players[1].match_start_snapshot['elixir'], 0)
            self.assertEqual(sum(hook_message in line for line in engine.log), 1)
        finally:
            client.disconnect()
        self.assertNotIn(sid, app.solo_sessions)
        self.assertNotIn(sid, app._SOLO_ACTION_LOCKS)

    def test_start_play_and_undo_round_trip(self):
        client = app.socketio.test_client(app.app)
        try:
            client.emit('solo_start', {
                'deck0': ['Basic'] * 15,
                'deck1': ['Basic'] * 15,
            })
            events = client.get_received()
            state = [
                event['args'][0]
                for event in events
                if event['name'] == 'solo_state'
            ][-1]
            initial_health = state['opponent']['health']
            card = state['you']['hand'][0]

            client.emit('solo_play_card', {
                'card_instance_id': card['instance_id'],
                'target_player_id': 1,
                'choice': {
                    'target_player': 1,
                    'target_player_id': 1,
                    'target_id': 1,
                },
            })
            events = client.get_received()
            state = [
                event['args'][0]
                for event in events
                if event['name'] == 'solo_state'
            ][-1]
            self.assertLess(state['opponent']['health'], initial_health)
            health_after_play = state['opponent']['health']

            client.emit('solo_undo', {})
            events = client.get_received()
            state = [
                event['args'][0]
                for event in events
                if event['name'] == 'solo_state'
            ][-1]
            self.assertEqual(state['opponent']['health'], initial_health)

            client.emit('solo_redo', {})
            events = client.get_received()
            state = next(event['args'][0] for event in events if event['name'] == 'solo_state')
            self.assertEqual(state['opponent']['health'], health_after_play)

            client.emit('solo_undo', {})
            client.get_received()
            client.emit('solo_end_turn', {})
            state = next(event['args'][0] for event in client.get_received()
                         if event['name'] == 'solo_state')
            self.assertEqual(state['your_id'], 1)
            client.emit('solo_redo', {})
            events = client.get_received()
            self.assertEqual([event['name'] for event in events], ['server_error'])
            self.assertEqual(events[0]['args'][0]['message'], '没有可重做操作')
        finally:
            client.disconnect()

    def test_response_preview_is_prepared_without_losing_the_window(self):
        client = app.socketio.test_client(app.app)
        other = app.socketio.test_client(app.app)
        try:
            client.emit('solo_start', {
                'deck0': ['Basic'] * 15,
                'deck1': ['Basic'] + ['Bubble'] * 14,
            })
            start_events = client.get_received()
            start = next(event['args'][0] for event in start_events if event['name'] == 'solo_state')
            first_card = start['you']['hand'][0]['instance_id']

            # Seat B starts with zero E under the 1v1 rules. Let both seats
            # take their first turns before exercising a payable Bubble.
            client.emit('solo_end_turn', {})
            turn_events = client.get_received()
            state = next(event['args'][0] for event in turn_events if event['name'] == 'solo_state')
            self.assertEqual(state['your_id'], 1)
            basic = next(card for card in state['you']['hand'] if card['def_id'] == 'Basic')
            client.emit('predict_hand', {'cards': [
                {'player_id': 1, 'instance_id': basic['instance_id'], 'target_player_id': 0},
                {'player_id': 0, 'instance_id': first_card, 'target_player_id': 1},
            ]})
            predictions = next(event['args'][0]['predictions'] for event in client.get_received()
                               if event['name'] == 'play_predictions')
            self.assertTrue(predictions[f"1:{basic['instance_id']}:0"]['ok'])
            self.assertEqual(predictions[f'0:{first_card}:1'], {'ok': False, 'error': 'not-visible'})

            client.emit('solo_end_turn', {})
            events = client.get_received()
            state = [
                event['args'][0]
                for event in events
                if event['name'] == 'solo_state'
            ][-1]
            card = state['you']['hand'][0]

            client.emit('solo_play_card', {
                'card_instance_id': card['instance_id'],
                'target_player_id': 1,
                'choice': {
                    'target_player': 1,
                    'target_player_id': 1,
                    'target_id': 1,
                },
            })
            events = client.get_received()
            requests = [
                event['args'][0]
                for event in events
                if event['name'] == 'response_request'
            ]
            self.assertEqual(len(requests), 1)
            self.assertTrue(requests[0]['counter_cards'])
            self.assertIn('damage_prediction', requests[0])

            with patch.object(app.socketio, 'start_background_task', side_effect=lambda run, *args: run(*args)):
                client.emit('solo_end_turn', {})
            rejected = next(event['args'][0] for event in client.get_received()
                            if event['name'] == 'action_rejected')
            self.assertEqual(rejected['code'], 'PENDING_RESPONSE')

            client.emit('request_game_state', {})
            recovered = client.get_received()
            self.assertEqual([event['name'] for event in recovered], ['solo_state', 'response_request'])
            recovered_state = recovered[0]['args'][0]
            self.assertEqual(recovered_state['your_id'], 1)
            self.assertEqual(recovered_state['log_start'], 0)
            self.assertEqual(recovered[1]['args'][0], requests[0])
            other.emit('request_game_state', {})
            self.assertFalse(any(event['name'] == 'solo_state' for event in other.get_received()))

            bubble = next(card for card in recovered_state['you']['hand'] if card['def_id'] == 'Bubble')
            client.emit('solo_response', {'card_instance_id': bubble['instance_id']})
            events = client.get_received()
            resolved = next(event['args'][0] for event in events if event['name'] == 'solo_state')
            self.assertIsNone(resolved['pending_response'])
            self.assertEqual(resolved['your_id'], 0)
            self.assertEqual(resolved['opponent']['health'], recovered_state['you']['health'])
        finally:
            client.disconnect()
            other.disconnect()


if __name__ == '__main__':
    unittest.main()
