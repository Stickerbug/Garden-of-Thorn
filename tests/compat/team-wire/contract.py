"""Assertions shared by the offline fixture and the real Socket.IO probe."""

from __future__ import annotations

from fixture import TEAMS, Start

ZONES = ('hand', 'deck', 'discard', 'exile')
ENEMY_REVEALS = (*ZONES, 'revealed_hand', 'revealed_tag_cards', 'deck_ordered', 'discard_ordered')
PHASE, STATE, TIMER, PLAY, REQUEST = 'game_phase', 'state_update', 'turn_timer_update', 'card_played', 'response_request'
WATCH = (PHASE, STATE, TIMER, PLAY, REQUEST, 'action_rejected', 'server_error', 'choice_request',
         'ally_consent_request', 'v2_ui_request', 'game_over')
Packet = tuple[str, dict]


def card_keys(cards) -> list[tuple[int, str]]:
    return [(card['instance_id'], card['def_id']) for card in cards]


def check_projection(state: dict, start: Start, seat: int) -> None:
    from cards import ERROR_CARD_ID

    engine = start.room.engine
    teammate = seat ^ 1
    enemies = TEAMS[1 - seat // 2]
    assert state['phase'] == 'action' and state['current_player'] == start.attacker
    assert state['mode'] == '2v2' and not state['game_over']
    assert state['teams'] == TEAMS and state['team_id'] == seat // 2
    assert state['teammate_id'] == teammate and state['enemy_ids'] == enemies
    assert all(state[key] is None for key in ('pending_choice', 'pending_v2_ui', 'pending_ally_request'))
    me, ally = state['you'], state['teammate']
    assert me['player_id'] == seat and ally['player_id'] == teammate
    assert ally['deck_order_hidden'] is True and not ally.get('hand_hidden_by_blind')
    for zone in ZONES:
        own = getattr(engine.players[seat], zone)
        allied = [c for c in getattr(engine.players[teammate], zone)
                  if c.def_id != ERROR_CARD_ID and not engine._card_is_sublime(c)]
        if zone == 'deck':
            allied = sorted(allied, key=lambda c: c.def_id)
        assert card_keys(me[zone]) == [(c.instance_id, c.def_id) for c in own], (seat, zone, 'own')
        assert card_keys(ally[zone]) == [(c.instance_id, c.def_id) for c in allied], (seat, zone, 'ally')
        assert all(card['owner_id'] == teammate for card in ally[zone]), (seat, zone, 'ally owner')
        if zone != 'deck':
            assert all(card['owner_id'] == seat for card in me[zone]), (seat, zone, 'own owner')
    assert ally['hand'] and ally['deck'], seat
    for key, enemy in zip(('opponent', 'opponent2'), enemies):
        view = state[key]
        assert view['player_id'] == enemy, (seat, enemy, key)
        assert not set(ENEMY_REVEALS).intersection(view), (seat, enemy, set(ENEMY_REVEALS).intersection(view))
        for zone in ZONES:
            actual = getattr(engine.players[enemy], zone)
            assert view[zone + '_count'] == sum(c.def_id != ERROR_CARD_ID for c in actual), (seat, enemy, zone)


def check_open_projection(state: dict, start: Start, seat: int) -> dict:
    pending = state['pending_response']
    assert isinstance(pending, dict) and pending['forced_wait'] is False, seat
    assert pending['player_id'] == start.attacker and pending['target_player_id'] == start.defender
    assert card_keys([pending['card']]) == [(start.attack_id, 'Basic')]
    assert pending['responder_ids'] == [start.defender], seat
    is_defender = seat == start.defender
    assert pending['viewer_can_respond'] is is_defender, seat
    if is_defender:
        assert (start.counter_id, 'Bubble') in card_keys(pending['counter_cards'])
        assert all(c['responder_id'] == seat for c in pending['counter_cards'])
    else:
        assert pending['counter_cards'] == [], seat
    return pending


def check_log_slice(state: dict, start: Start, offset: int) -> None:
    engine = start.room.engine
    assert state['log_total'] == len(engine.log) and state['log_start'] == offset
    assert state['log'] == list(engine.log)[offset:]
    assert state['log_gen'] == int(getattr(engine, '_log_rewrite_generation', 0) or 0)


def packet_contract(packet: Packet, port: int, *, open_window: bool) -> list:
    name, data = packet
    if name == PHASE or (name == STATE and 'instance_port' in data):
        assert data['instance_port'] == port
        data = dict(data, instance_port='<bound-local-port>')
    if name == STATE and open_window:
        # These absolute wall times have already been verified in the live probe.
        data = dict(data, pending_response={**data['pending_response'], '_created_at': '<wall-time>',
                                            'window_deadline': '<wall-time>'})
    return [name, data]
