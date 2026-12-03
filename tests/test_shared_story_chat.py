import copy
import unittest
from dataclasses import replace
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

import app as gtn
from gtn.transport import chat_socket


ROOT = Path(__file__).resolve().parents[1]
STORY_TEMPLATE = (ROOT / 'templates' / 'story.html').read_text(encoding='utf-8')
STORY_JS = (ROOT / 'static' / 'js' / 'story.js').read_text(encoding='utf-8')
STORY_CSS = (ROOT / 'static' / 'css' / 'story.css').read_text(encoding='utf-8')
SHARED_CHAT_CSS = (ROOT / 'static' / 'css' / 'shared-lobby-chat.css').read_text(encoding='utf-8')
INDEX_TEMPLATE = (ROOT / 'templates' / 'index.html').read_text(encoding='utf-8')
GAME_JS = (ROOT / 'static' / 'js' / 'game.js').read_text(encoding='utf-8')
GAME_CSS = (ROOT / 'static' / 'css' / 'style.css').read_text(encoding='utf-8')


class SharedStoryChatTests(unittest.TestCase):
    def setUp(self):
        gtn.app.config.update(TESTING=True)
        self.http_client = gtn.app.test_client()
        self.original_players = copy.deepcopy(gtn.players)
        self.original_cache = copy.deepcopy(gtn.LOBBY_CHAT_CACHE)
        self.original_sequence = copy.deepcopy(gtn.LOBBY_CHAT_SEQUENCE)
        with gtn._lock:
            gtn.players.clear()
            gtn.LOBBY_CHAT_CACHE.clear()
            gtn.LOBBY_CHAT_SEQUENCE.clear()

    def tearDown(self):
        with gtn._lock:
            gtn.players.clear()
            gtn.players.update(self.original_players)
            gtn.LOBBY_CHAT_CACHE.clear()
            gtn.LOBBY_CHAT_CACHE.update(self.original_cache)
            gtn.LOBBY_CHAT_SEQUENCE.clear()
            gtn.LOBBY_CHAT_SEQUENCE.update(self.original_sequence)

    @staticmethod
    def user():
        return {
            'id': 7301,
            'username': 'StoryChatTester',
            'display_name': 'StoryChatTester',
            'player_id': 'STORY7301',
        }

    def test_legacy_lobby_chat_defaults_to_multiplayer_origin(self):
        with gtn._lock:
            gtn.restore_lobby_chat_item_locked({
                'type': 'chat',
                'nickname': 'LegacyPlayer',
                'text': 'legacy message',
                'ts': 100.0,
            }, beta_mode=False)
            items = gtn._lobby_chat_recent_locked(beta_mode=False)

        self.assertEqual(items[-1]['chat_origin'], 'multiplayer')

    def test_different_chat_origins_do_not_fold_together(self):
        with gtn._lock:
            gtn.append_lobby_chat_locked({
                'nickname': 'SamePlayer',
                'text': 'same message',
                'chat_origin': 'multiplayer',
            }, now=100.0, beta_mode=False)
            gtn.append_lobby_chat_locked({
                'nickname': 'SamePlayer',
                'text': 'same message',
                'chat_origin': 'story',
            }, now=101.0, beta_mode=False)
            messages = [
                item for item in gtn._lobby_chat_recent_locked(beta_mode=False)
                if item.get('type') == 'chat'
            ]

        self.assertEqual(len(messages), 2)
        self.assertEqual(
            [item['chat_origin'] for item in messages],
            ['multiplayer', 'story'],
        )

    def test_lobby_chat_broadcast_shares_detached_history_with_story_and_leisure(self):
        with gtn._lock:
            gtn.players.update({
                'lobby': {'status': 'lobby'},
                'leisure': {'status': 'minigame'},
                'beta': {'status': 'lobby', 'beta_mode': True},
                'active-game': {'status': 'in_game'},
            })
            gtn.append_lobby_chat_locked({'text': 'release'}, now=100, beta_mode=False)
            gtn.append_lobby_chat_locked({'text': 'beta'}, now=100, beta_mode=True)
            release_cache = gtn._lobby_chat_cache_locked(False)
            release_cache[-1]['message_ids'] = [10]
            payloads = dict(gtn.lobby_chat_history_payloads_locked())
            release_cache[-1]['text'] = 'later message edit'
            release_cache[-1]['message_ids'].append(11)

        self.assertEqual(list(payloads), [
            'lobby', 'leisure', 'beta',
            gtn._story_lobby_chat_room(False), gtn._story_lobby_chat_room(True),
        ])
        release = payloads['lobby']
        beta = payloads['beta']
        self.assertIs(release, payloads['leisure'])
        self.assertIs(release, payloads[gtn._story_lobby_chat_room(False)])
        self.assertIs(beta, payloads[gtn._story_lobby_chat_room(True)])
        self.assertEqual(release['items'][-1]['text'], 'release')
        self.assertEqual(release['items'][-1]['message_ids'], [10])
        self.assertEqual(beta['items'][-1]['text'], 'beta')

    def test_mention_directory_includes_lobby_spectators_and_story_players(self):
        with gtn._lock:
            gtn.players.update({
                'lobby-sid': {
                    'status': 'lobby',
                    'beta_mode': False,
                    'nickname': 'LobbyPlayer',
                    'user_id': 11,
                    'player_id': 'LOBBY11',
                },
                'spectator-sid': {
                    'status': 'spectating',
                    'beta_mode': False,
                    'nickname': 'SpectatorPlayer',
                    'user_id': 12,
                    'player_id': 'SPEC12',
                },
            })
            with mock.patch.object(gtn, '_active_story_presences', return_value=[{
                'user_id': 13,
                'nickname': 'StoryPlayer',
                'account_player_id': 'STORY13',
            }]):
                payload = gtn._lobby_chat_history_payload_locked(
                    gtn.LOBBY_CHAT_VISIBLE_LIMIT,
                    beta_mode=False,
                )

        candidates = payload['mention_candidates']
        self.assertEqual(
            {item['nickname'] for item in candidates},
            {'LobbyPlayer', 'SpectatorPlayer', 'StoryPlayer'},
        )

    def test_story_socket_joins_and_sends_to_shared_lobby_history(self):
        user = self.user()
        patches = (
            mock.patch.object(gtn, 'DB_AVAILABLE', False),
            mock.patch.object(gtn, '_current_account_user', return_value=user),
            mock.patch.object(gtn, 'get_special_account_profile', return_value=None),
            mock.patch.object(gtn, 'rate_limiter', return_value=True),
            mock.patch.object(gtn, 'check_chat_rate_locked', return_value=True),
            mock.patch.object(gtn, '_extract_lobby_mentions', return_value=[]),
            mock.patch.object(gtn, 'append_admin_game_chat_locked'),
            mock.patch.object(gtn, '_mark_story_afk_activity'),
            mock.patch.object(gtn, 'record_socket_action'),
            mock.patch.object(gtn, 'ensure_event_loop_watchdog_started'),
            mock.patch.object(gtn, 'ensure_lobby_idle_cleanup_started'),
            mock.patch.object(gtn, 'ensure_pending_interaction_watchdog_started'),
            mock.patch.object(gtn, 'ensure_room_timer_worker_started'),
            mock.patch.object(gtn, 'is_beta_instance', return_value=False),
        )
        with patches[0], patches[1], patches[2], patches[3], patches[4], patches[5], \
                patches[6], patches[7], patches[8], patches[9], patches[10], \
                patches[11], patches[12], patches[13]:
            socket_client = gtn.socketio.test_client(
                gtn.app,
                flask_test_client=self.http_client,
            )
            self.assertTrue(socket_client.is_connected())
            socket_client.emit('story_chat_join', {
                'client_id': 'story-chat-test-client',
            })
            joined_events = socket_client.get_received()
            self.assertIn(
                'story_chat_ready',
                [event.get('name') for event in joined_events],
            )

            socket_client.emit('story_chat_send', {
                'client_id': 'story-chat-test-client',
                'text': 'shared from story',
            })
            sent_events = socket_client.get_received()
            socket_client.disconnect()

        history_events = [
            event for event in sent_events
            if event.get('name') == 'lobby_chat_history'
        ]
        self.assertTrue(history_events)
        items = history_events[-1]['args'][0]['items']
        self.assertEqual(items[-1]['text'], 'shared from story')
        self.assertEqual(items[-1]['chat_origin'], 'story')


    def test_slow_chat_write_keeps_shared_lobby_message_ids_in_order(self):
        hub_thread = gtn._NATIVE_THREADING.get_ident()
        started = gtn._NATIVE_THREADING.Event()
        release = gtn._NATIVE_THREADING.Event()
        storage = []
        published = []
        gtn.players['sender'] = {'nickname': 'StoryChatTester', 'status': 'lobby', 'user_id': 7301}

        def write(room, channel, uid, name, message, *args, **kwargs):
            self.assertNotEqual(gtn._NATIVE_THREADING.get_ident(), hub_thread)
            self.assertEqual((room, channel), ('lobby:release', 'public'))
            storage.append(message)
            if len(storage) == 1:
                started.set()
                if not release.wait(2):
                    raise RuntimeError('test writer timed out')
            return 700 + len(storage)

        def publish(payloads):
            self.assertEqual(gtn._NATIVE_THREADING.get_ident(), hub_thread)
            item = payloads[0][1]['items'][-1]
            published.append((item['text'], item['message_id']))

        with (
            mock.patch.object(chat_socket, '_PORTS', replace(
                chat_socket._PORTS, request=lambda: SimpleNamespace(sid='sender'),
            )),
            mock.patch.object(gtn, 'socket_guard', side_effect=lambda event, data, **kwargs: data),
            mock.patch.object(gtn, 'DB_AVAILABLE', True),
            mock.patch.object(gtn, '_current_account_user', return_value=self.user()),
            mock.patch.object(gtn, 'rate_limiter', return_value=True),
            mock.patch.object(gtn, 'check_chat_rate_locked', return_value=True),
            mock.patch.object(gtn, 'record_chat_message', side_effect=write),
            mock.patch.object(gtn, 'emit_lobby_chat_history_payloads', side_effect=publish),
        ):
            first = gtn.eventlet.spawn(chat_socket.on_story_chat_send, {'text': 'first story message'})
            second = None
            try:
                for _ in range(100):
                    if started.is_set():
                        break
                    gtn.eventlet.sleep(.005)
                self.assertTrue(started.is_set())
                second = gtn.eventlet.spawn(chat_socket.on_chat, {'text': 'second lobby message'})
                gtn.eventlet.sleep(.02)
                self.assertEqual(storage, ['first story message'])
                self.assertEqual(published, [])
            finally:
                release.set()
                first.wait()
                if second is not None:
                    second.wait()
        self.assertEqual(published, [('first story message', 701), ('second lobby message', 702)])

    def test_team_chat_rechecks_the_recipient_after_persistence(self):
        room = SimpleNamespace(
            room_id=37, mode='2v2', spectators=[],
            player_sids=['sender', 'teammate', 'other1', 'other2'],
            engine=SimpleNamespace(phase='action', get_teammate=lambda _: 1, get_all_enemies=lambda _: [2, 3]),
        )
        room.player_index = room.player_sids.index
        gtn.players['sender'] = {'nickname': 'TeamPlayer', 'status': 'in_game', 'room_id': room.room_id}

        def finish_write(store, *args, **kwargs):
            self.assertIs(store, gtn.record_chat_message)
            room.player_sids[1] = 'replacement'
            room.spectators.append('teammate')
            return 701

        with (
            mock.patch.object(chat_socket, '_PORTS', replace(
                chat_socket._PORTS, request=lambda: SimpleNamespace(sid='sender'),
            )),
            mock.patch.object(gtn, 'socket_guard', side_effect=lambda event, data, **kwargs: data),
            mock.patch.object(gtn, 'DB_AVAILABLE', True),
            mock.patch.object(gtn, 'rooms', {room.room_id: room}),
            mock.patch.object(gtn, 'rate_limiter', return_value=True),
            mock.patch.object(gtn, 'check_chat_rate_locked', return_value=True),
            mock.patch.object(gtn, 'run_off_event_loop', side_effect=finish_write),
            mock.patch.object(gtn.socketio, 'emit') as emit,
        ):
            chat_socket.on_chat({'text': 'team message', 'channel': 'team'})

        self.assertEqual([(call.args[0], call.kwargs['room']) for call in emit.call_args_list],
                         [('chat', 'sender')])
        self.assertEqual(emit.call_args.args[1]['message_id'], 701)


def test_story_chat_ui_is_collapsible_and_uses_shared_socket_history():
    for element_id in (
        'story-chat-toggle',
        'story-chat-unread',
        'story-chat-panel',
        'story-chat-log',
        'story-chat-input',
        'story-chat-send',
    ):
        assert f'id="{element_id}"' in STORY_TEMPLATE
    assert '/static/vendor/socket.io.min.js' in STORY_TEMPLATE
    # 2026-10-14：合作模式走队伍频道（coop_chat_join），单人仍用 story_chat_join。
    assert "storyChatSocket.emit(STORY_COOP_DEMO ? 'coop_chat_join' : 'story_chat_join'" in STORY_JS
    # 2026-10-19 频道路由：合作模式按当前频道选 coop_chat_send/story_chat_send
    assert "const coopEvent = storyChatChannel === 'global' ? 'story_chat_send' : 'coop_chat_send'" in STORY_JS
    assert "storyChatSocket.emit(STORY_COOP_DEMO ? coopEvent : 'story_chat_send', {" in STORY_JS
    assert "storyChatSocket.on('lobby_chat_history', renderStoryChatHistory);" in STORY_JS
    assert 'function setStoryChatOpen(open)' in STORY_JS
    assert 'width: min(640px, calc(100vw - 32px));' in STORY_CSS
    assert 'height: min(560px, calc(100dvh - 96px));' in STORY_CSS


def test_story_and_lobby_chat_share_the_same_visual_components():
    for class_name in (
        'gtn-lobby-chat-surface',
        'gtn-lobby-chat-title',
        'gtn-lobby-chat-log',
        'gtn-lobby-chat-input-row',
        'gtn-lobby-chat-input',
        'gtn-lobby-chat-send',
    ):
        assert class_name in STORY_TEMPLATE
        assert class_name in INDEX_TEMPLATE
        assert f'.{class_name}' in SHARED_CHAT_CSS
    assert '/static/css/shared-lobby-chat.css' in STORY_TEMPLATE
    assert '/static/css/shared-lobby-chat.css' in INDEX_TEMPLATE
    assert '<input id="story-chat-input"' in STORY_TEMPLATE
    assert '<textarea id="story-chat-input"' not in STORY_TEMPLATE


def test_chat_origin_prefix_has_its_own_color_and_repeat_identity():
    assert 'chat-origin-prefix' in GAME_JS
    assert "entry.chat_origin || entry.chatOrigin || ''" in GAME_JS
    assert '.chat-origin-multiplayer' in GAME_CSS
    assert '.chat-origin-story' in GAME_CSS
    assert '.story-chat-origin-multiplayer' in STORY_CSS
    assert '.story-chat-origin-story' in STORY_CSS
    assert "let namePaint = storyPlayerNamePaint(entry);" in STORY_JS
    assert "if (namePaint) applyStoryTitlePaint(name, namePaint);" in STORY_JS


def test_story_chat_matches_lobby_name_time_and_mention_rendering():
    assert "identity.className = `story-chat-identity chat-nick" in STORY_JS
    assert "spectator.className = 'chat-spectator-prefix';" in STORY_JS
    assert 'function appendStoryChatTextWithMentions(' in STORY_JS
    assert "entry && JSON.stringify(entry.mentions || [])" in STORY_JS
    assert "if (daysAgo === 1) return `${t.chatYesterday} ${time}`;" in STORY_JS
    assert "if (daysAgo === 2) return `${t.chatBeforeYesterday} ${time}`;" in STORY_JS
    assert "span.classList.add('mention-self')" in STORY_JS
    assert "span.classList.add('mention-self')" in GAME_JS


def test_only_mentions_of_the_current_user_have_a_frame():
    assert '.chat-mention-token {' in SHARED_CHAT_CSS
    assert 'background: transparent;' in SHARED_CHAT_CSS
    assert '.chat-mention-token.mention-self {' in SHARED_CHAT_CSS
    own_rule = SHARED_CHAT_CSS.split('.chat-mention-token.mention-self {', 1)[1].split('}', 1)[0]
    assert 'border: 1px solid currentColor;' in own_rule


if __name__ == '__main__':
    unittest.main()
