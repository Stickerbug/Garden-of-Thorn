import pathlib
import types
import unittest
from unittest import mock

import app as gtn
from game_engine import GameEngine
from game_engine_2v2 import GameEngine2v2
from game_engine_urf import GameEngineInfiniteFire


ROOT = pathlib.Path(__file__).resolve().parents[1]
GAME_JS = (ROOT / 'static' / 'js' / 'game.js').read_text(encoding='utf-8')


def source_between(source, start, end):
    start_index = source.index(start)
    end_index = source.index(end, start_index)
    return source[start_index:end_index]


class FirstTurnClientRecoveryTests(unittest.TestCase):
    def test_battle_phase_clears_pregame_runtime_before_switching_phase(self):
        section = source_between(
            GAME_JS,
            "bindSocketEvent('game_phase'",
            "bindSocketEvent('draft_state'",
        )
        cleanup = section.index('prepareRuntimeForBattleEntry(previousPhase, nextPhase)')
        phase_write = section.index('phase = nextPhase')
        self.assertLess(cleanup, phase_write)
        self.assertIn("scheduleBattleStartupResync(data || {}, 'game_phase_playing')", section)

    def test_battle_entry_cancels_stale_setup_overlays_and_action_locks(self):
        section = source_between(
            GAME_JS,
            'function prepareRuntimeForBattleEntry(',
            'function syncPhaseChatMatch(',
        )
        self.assertIn('invalidateChoiceRequest()', section)
        self.assertIn('activeKeyboardReorderController.forceCancel()', section)
        self.assertIn("prompt.classList.contains('active')", section)
        self.assertIn('clearPendingServerAction()', section)
        self.assertIn("document.body.classList.remove('server-action-pending'", section)

    def test_authoritative_state_recovers_a_missing_choice_request(self):
        helper = source_between(
            GAME_JS,
            'function schedulePendingChoiceRecoveryFromState(',
            'let localPregameTimerSnapshot',
        )
        state_handler = source_between(
            GAME_JS,
            "bindSocketEvent('state_update'",
            "bindSocketEvent('turn_timer_update'",
        )
        solo_handler = source_between(
            GAME_JS,
            "bindSocketEvent('solo_state'",
            "bindSocketEvent('response_request'",
        )
        solo_state = source_between(GAME_JS, 'function applySoloState(', "bindSocketEvent('solo_state'")
        self.assertIn('beginChoiceRequest({', helper)
        self.assertIn('schedulePendingChoiceRecoveryFromState(data)', state_handler)
        self.assertIn('applySoloState(data)', solo_handler)
        self.assertIn('schedulePendingChoiceRecoveryFromState(data)', solo_state)

    def test_authoritative_state_requests_a_missing_response_window(self):
        helper = source_between(
            GAME_JS,
            'function clearPendingResponseRecovery(',
            'function choiceRequestSignature(',
        )
        state_handler = source_between(
            GAME_JS,
            "bindSocketEvent('state_update'",
            "bindSocketEvent('turn_timer_update'",
        )
        response_handler = source_between(
            GAME_JS,
            "bindSocketEvent('response_request'",
            "bindSocketEvent('ally_consent_request'",
        )
        self.assertIn("requestFullGameState('pending_response_request_missing')", helper)
        self.assertIn('schedulePendingResponseRecoveryFromState(data)', state_handler)
        self.assertIn('clearPendingResponseRecovery()', response_handler)

    def test_stale_pregame_choice_does_not_submit_after_battle_started(self):
        section = source_between(
            GAME_JS,
            'async function handleEventSubChoice(',
            'async function showFatedDrawChoice(',
        )
        guard = section.index('if (isLiveBattleInteractionPhase(phase))')
        submit = section.rindex("socket.emit('submit_event_sub_choice'")
        self.assertLess(guard, submit)


class FirstTurnServerRecoveryTests(unittest.TestCase):
    def test_every_multiplayer_engine_enters_action_before_opening_turn_can_pause(self):
        engines = (
            (GameEngine(), {'skip_pregame_validation': True}, True),
            (GameEngine2v2(), {'skip_pregame_validation': True}, True),
            (GameEngineInfiniteFire(), {}, False),
        )
        for engine, kwargs, waits_for_mulligan in engines:
            entered_phases = []

            def pause_opening_turn(player_id, current_engine=engine):
                entered_phases.append(current_engine.phase)
                current_engine.current_player = player_id
                current_engine.pending_choice = {'player_id': player_id, 'choice_type': 'test'}

            engine._start_player_turn = pause_opening_turn
            with self.subTest(engine=type(engine).__name__):
                self.assertTrue(engine.start_game(**kwargs))
                if waits_for_mulligan:
                    # The default openers wait for every seat before starting the turn.
                    for player_id in range(len(engine.players)):
                        self.assertEqual(engine.phase, 'mulligan')
                        self.assertEqual(entered_phases, [])
                        result = engine.submit_mulligan(player_id, [])
                        self.assertTrue(result['success'], result)
                self.assertEqual(entered_phases, ['action'])
                self.assertEqual(engine.phase, 'action')
                self.assertEqual(engine.current_player, engine.first_player)
                self.assertEqual(engine.pending_choice['player_id'], engine.first_player)

    def test_timer_recovers_a_completed_start_left_in_playing_phase(self):
        engine = types.SimpleNamespace(
            phase='playing',
            current_player=1,
            players=[object(), object()],
            game_over=False,
            pending_response=None,
            pending_choice={'player_id': 1, 'choice_type': 'opening_choice'},
            pending_v2_ui=None,
            pending_ally_request=None,
        )
        room = types.SimpleNamespace(
            room_id=77,
            engine=engine,
            started_at=123.0,
            action_timer_player=None,
            action_timer_remaining=0,
            action_timer_last_tick=0,
            player_sids=[],
            disconnected_players={},
        )
        with mock.patch.object(gtn, 'admin_event') as event:
            current = gtn._sync_room_action_timer_after_state_change(room, now=456.0)

        self.assertEqual(current, 1)
        self.assertEqual(engine.phase, 'action')
        self.assertEqual(room.action_timer_player, 1)
        self.assertEqual(room.action_timer_remaining, float(gtn.ACTION_TURN_SECONDS))
        self.assertFalse(gtn._room_timer_payload(room)['turn_timer_paused'])
        event.assert_called_once()

    def test_initial_pending_response_is_emitted_after_game_start(self):
        room = types.SimpleNamespace(
            room_id=42,
            engine=types.SimpleNamespace(
                game_over=False,
                pending_response={'player_id': 0},
                pending_choice=None,
                pending_v2_ui=None,
            ),
        )
        with (
            mock.patch.object(gtn, 'emit_or_resolve_pending_response') as emit_response,
            mock.patch.object(gtn, 'emit_room_v2_ui_request') as emit_v2,
        ):
            gtn.emit_initial_pending_interaction(room)

        emit_response.assert_called_once_with(room, reason='game_start')
        emit_v2.assert_not_called()

    def test_initial_pending_v2_request_is_emitted_after_game_start(self):
        room = types.SimpleNamespace(
            room_id=43,
            engine=types.SimpleNamespace(
                game_over=False,
                pending_response=None,
                pending_choice=None,
                pending_v2_ui={'player_id': 0},
            ),
        )
        with (
            mock.patch.object(gtn, 'emit_or_resolve_pending_response') as emit_response,
            mock.patch.object(gtn, 'emit_room_v2_ui_request') as emit_v2,
        ):
            gtn.emit_initial_pending_interaction(room)

        emit_response.assert_not_called()
        emit_v2.assert_called_once_with(room)

    def test_direct_state_sync_recovers_only_the_current_seat_in_priority_order(self):
        opponent_sid, viewer_sid = 'refill-test-opponent', 'refill-test-viewer'
        room = gtn.GameRoom(778099, [opponent_sid, viewer_sid], {'Basic', 'Rose'})
        engine = room.engine
        engine.phase = 'action'
        trace = mock.Mock()
        trace.project.side_effect = lambda seat: {'log': ['seat ' + str(seat)], 'log_start': 0, 'log_total': 1}
        trace.slice_log.side_effect = gtn._slice_state_log_for_recipient
        live_rows = {
            opponent_sid: {'room_id': room.room_id, 'nickname': 'Opponent'},
            viewer_sid: {'room_id': room.room_id, 'nickname': 'Viewer'},
        }
        you = {'player_id': '1'}
        other = {'player_id': 0}
        cases = (
            ('response before other prompts', other, you, you, True, 'response'),
            ('own choice', None, you, you, True, 'choice'),
            ('other choice blocks UI fallback', None, other, you, True, None),
            ('invalid choice still blocks UI fallback', None, {'player_id': 'bad'}, you, True, None),
            ('own v2 UI', None, None, you, True, 'v2_ui'),
            ('other v2 UI', None, None, other, True, None),
            ('no recovery requested', other, you, you, False, None),
        )
        with (
            mock.patch.dict(gtn.players, live_rows),
            mock.patch.object(engine, 'get_public_state', trace.project),
            mock.patch.object(gtn.socketio, 'emit', trace.emit),
            mock.patch.multiple(
                gtn, emit_room_game_phase=trace.phase, _sync_disconnected_revived_players=trace.revived,
                _sync_room_action_timer_after_state_change=trace.timer,
                _slice_state_log_for_recipient=trace.slice_log, emit_pending_response_requests=trace.response,
                emit_pending_choice_request=trace.choice, emit_room_v2_ui_request=trace.v2_ui,
            ),
        ):
            for name, response, choice, v2_ui, recover, expected in cases:
                with self.subTest(case=name):
                    trace.reset_mock()
                    engine.pending_response, engine.pending_choice, engine.pending_v2_ui = response, choice, v2_ui
                    gtn.send_game_state_to(room, 1, recover_pending=recover, force_full_log=True)
                    steps = ['phase', 'revived', 'timer', 'project', 'slice_log', 'emit']
                    self.assertEqual([call[0] for call in trace.mock_calls], steps + ([expected] if expected else []))
                    trace.project.assert_called_once_with(1)
                    trace.phase.assert_called_once_with(room, viewer_sid, 'action')
                    _, _, log_key = trace.slice_log.call_args.args
                    self.assertEqual(log_key, f'p:{viewer_sid}')
                    self.assertEqual(trace.slice_log.call_args.kwargs, {'force_full': True})
                    event, state = trace.emit.call_args.args
                    self.assertEqual(event, 'state_update')
                    self.assertEqual(trace.emit.call_args.kwargs, {'room': viewer_sid})
                    self.assertEqual((state['your_id'], state['your_name'], state['opponent_name']), (1, 'Viewer', 'Opponent'))
                    self.assertEqual(state['log'], ['seat 1'])
                    if expected == 'response':
                        trace.response.assert_called_once_with(room, only_player_index=1)
                    elif expected:
                        getattr(trace, expected).assert_called_once_with(room)
            trace.reset_mock()
            gtn.players[viewer_sid]['room_id'] = room.room_id + 1
            gtn.send_game_state_to(room, 1, force_full_log=True)
            self.assertEqual(trace.mock_calls, [])

    def test_team_broadcast_and_refill_keep_profile_fields_in_team_order(self):
        sids = [f'team-profile-test-{seat}' for seat in range(4)]
        room = gtn.GameRoom(778100, sids, {'Basic', 'Rose'}, mode='2v2')
        room.engine.phase = 'action'
        room.engine.teams = [[2, 0], [3, 1]]
        room.engine.players[3].health = 0
        live_rows = {
            sid: {
                'room_id': room.room_id,
                'nickname': f'Player{seat}',
                'is_admin_player': seat == 3,
                'equipped_titles': [{'id': f'title{seat}', 'name': f'Title{seat}'}],
            }
            for seat, sid in enumerate(sids)
        }
        with (
            mock.patch.dict(gtn.players, live_rows),
            mock.patch.object(gtn.socketio, 'emit') as emitted,
            mock.patch.object(gtn, 'check_live_achievements'),
        ):
            gtn._broadcast_game_state_now(room)
            broadcast = [call for call in emitted.call_args_list if call.args[0] == 'state_update']
            self.assertEqual([call.kwargs['room'] for call in broadcast], sids)

            emitted.reset_mock()
            gtn.send_game_state_to(room, 0)
            refill = [call for call in emitted.call_args_list if call.args[0] == 'state_update']
            self.assertEqual([call.kwargs['room'] for call in refill], [sids[0]])

        fields = (
            'your_name', 'your_is_admin_player', 'your_special',
            'teammate_name', 'teammate_is_admin_player', 'teammate_special',
            'opponent_names', 'opponent_admin_flags', 'opponent_specials',
        )
        broadcast_state, refill_state = broadcast[0].args[1], refill[0].args[1]
        for state in (broadcast_state, refill_state):
            self.assertEqual(tuple(key for key in state if key in fields), fields)
            self.assertEqual((state['your_name'], state['teammate_name']), ('Player0', 'Player2'))
            self.assertEqual(state['enemy_ids'], [3, 1])
            self.assertEqual(state['opponent_names'], ['Player3', 'Player1'])
            self.assertEqual(state['opponent_admin_flags'], [True, False])
            self.assertEqual(
                [special['equipped_titles'][0]['id'] for special in state['opponent_specials']],
                ['title3', 'title1'],
            )
        self.assertEqual([broadcast_state[key] for key in fields], [refill_state[key] for key in fields])

    def test_direct_state_sync_uses_only_the_selected_pregame_or_mod_draw_seat(self):
        trace = mock.Mock()
        room = types.SimpleNamespace(
            player_sids=['other', 'recipient'], engine=types.SimpleNamespace(phase='draft'), mod_draw_active=True,
        )
        with mock.patch.multiple(
            gtn, room_player_session_is_current=mock.Mock(return_value=True),
            emit_room_game_phase=trace.phase, send_mod_draw_state=trace.mod_draw, send_pregame_state=trace.pregame,
        ):
            gtn.send_game_state_to(room, 1)
            self.assertEqual(trace.mock_calls, [mock.call.phase(room, 'recipient', 'mod_draw'), mock.call.mod_draw(room, [1])])
            trace.reset_mock()
            room.mod_draw_active = False
            gtn.send_game_state_to(room, 1)
            self.assertEqual(trace.mock_calls, [mock.call.pregame(room, 1, allow_sub_choice=True)])


if __name__ == '__main__':
    unittest.main()
