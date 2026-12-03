import pytest
from socketio.packet import ACK, EVENT, Packet

from gtn.transport import socket_packet
from gtn.transport.socket_packet import BroadcastSnapshot, BroadcastUpdate, SocketPacket


class PayloadList(list):
    pass


class BrokenPayloadList(list):
    def __iter__(self):
        raise TypeError('invalid attachment sequence')


class PayloadDict(dict):
    pass


@pytest.mark.parametrize('packet_type', [EVENT, ACK])
@pytest.mark.parametrize('data', [
    [{'hand': [{'cost': 1, 'name': '玫瑰', 'hidden': False}], 'effect': None}],
    [{'images': [b'first', {'other': bytearray(b'second')}]}],
    [{'images': PayloadList([{'attachment': b'preview'}])}],
])
def test_socket_packet_keeps_stock_encoding_and_attachments(packet_type, data):
    encoded = SocketPacket(packet_type, data, namespace='/test', id=7).encode()
    assert encoded == Packet(packet_type, data, namespace='/test', id=7).encode()

    body, *attachments = encoded if isinstance(encoded, list) else [encoded]
    received = SocketPacket(encoded_packet=body)
    for attachment in attachments:
        received.add_attachment(attachment)
    assert (received.namespace, received.id, received.data) == ('/test', 7, data)


def test_socket_packet_still_visits_custom_payload_after_binary():
    data = [b'first', BrokenPayloadList()]
    with pytest.raises(TypeError, match='invalid attachment sequence'):
        SocketPacket(EVENT, data)


def test_socket_packet_preserves_encoding_beyond_native_scan_depth():
    data = [b'preview']
    for _ in range(40):
        data = [data]
    assert SocketPacket(EVENT, data).encode() == Packet(EVENT, data).encode()


def test_native_room_packet_matches_stock_json_numbers_and_text():
    encode = socket_packet._native_state_encode
    if encode is None:
        pytest.skip('native room packet encoder unavailable')
    payload = ['state_update', {
        'text': ' `"\\/\x00\x1f\x7f\b\t\n\r\f 玫瑰 🌹 \u2028',
        'values': [None, False, True, -(2**63), 2**63-1, -0.0, 0.0, 1.0, 1e-45, 1e80,
                   float('inf'), float('-inf'), float('nan')],
        'keys': {1: 'numeric', '1': 'text', 0.5: 'fraction', False: 'false', None: 'null'},
    }]
    expected = Packet(EVENT, payload).encode()
    assert encode(payload) == expected
    assert SocketPacket(EVENT, payload).encode() == expected


def test_native_deck_refs_keep_order_types_and_stock_fallback(monkeypatch):
    native = socket_packet._native_deck_refs
    if native is None:
        pytest.skip('native deck references unavailable')
    styles = [
        {'color': '荆露', 'offset': -0.0, 'nested': [True, {'def_id': 'nested'}]},
        {'color': '荆露', 'offset': 0.0, 'nested': [True, {'def_id': 'nested'}]},
        {'offset': -0.0, 'color': '荆露', 'nested': [True, {'def_id': 'nested'}]},
    ]
    cards = [dict(def_id=f'card-{i}', instance_id=i, **styles[i % 3]) for i in range(18)]
    cards[4] = {key.encode().decode(): value for key, value in cards[4].items()}
    cards[6]['nested'] = [True, {'def_id': 'different'}]
    packed = socket_packet._pack_live_deck(cards)
    assert packed is not None
    assert packed[:3] == cards[:3]
    assert packed[3:6] == [[0, 'card-3', 3], [1, 'card-4', 4], [2, 'card-5', 5]]
    assert packed[6] is cards[6]
    tuple_card = {**cards[0], 'nested': (True, {'def_id': 'nested'})}
    unusual = [tuple_card, *cards[1:]]
    assert native(unusual) is None
    fallback = socket_packet._pack_live_deck(unusual)
    monkeypatch.setattr(socket_packet, '_native_deck_refs', None)
    assert packed == socket_packet._pack_live_deck(cards)
    assert fallback == socket_packet._pack_live_deck(unusual)


def test_native_room_packet_reuses_quoted_keys_after_output_grows():
    encode = socket_packet._native_state_encode
    if encode is None:
        pytest.skip('native room packet encoder unavailable')
    escaped_key = '花园"\\\n🌹'
    long_key = '花瓣' * 70
    instances = [
        {escaped_key: i, long_key: {1: 'numeric', '1': 'text'}, f'card-{i}': 'preview'}
        for i in range(240)
    ]
    payload = ['state_update', {'instances': instances}]
    expected = Packet(EVENT, payload).encode()
    assert 4096 < len(expected) < 4 * 1024 * 1024
    assert encode(payload) == expected


def test_native_room_packet_falls_back_for_unsupported_trees():
    encode = socket_packet._native_state_encode
    if encode is None:
        pytest.skip('native room packet encoder unavailable')
    deep = 0
    for _ in range(36):
        deep = [deep]
    for value in ('\ud800', 2**64, deep, '荆' * 750000, PayloadList([1]), PayloadDict(x=1), (1, 2)):
        payload = ['state_update', {'value': value}]
        assert encode(payload) is None
        assert SocketPacket(EVENT, payload).encode() == Packet(EVENT, payload).encode()


@pytest.mark.parametrize('event', ['state_update', 'draft_state', 'solo_state'])
def test_room_packet_keeps_binary_ack_namespace_and_encoder_fallbacks(monkeypatch, event):
    def unexpected(_):
        pytest.fail('unexpected native encoding for a custom packet')

    monkeypatch.setattr(socket_packet, '_native_state_encode', unexpected)
    payload = [event, {'text': '花园'}]
    attached = [event, {'attachment': b'preview'}]
    for kind, message, namespace, ack_id in (
        (EVENT, attached, '/', None), (EVENT, payload, '/custom', None),
        (EVENT, payload, '/', 8), (ACK, payload, '/', 8),
    ):
        assert SocketPacket(kind, message, namespace, ack_id).encode() == Packet(
            kind, message, namespace, ack_id,
        ).encode()

    dumps = socket_packet.socket_json.dumps

    def custom_dumps(value, **kwargs):
        return dumps(value, ensure_ascii=False, **kwargs)

    monkeypatch.setattr(socket_packet.socket_json, 'dumps', custom_dumps)
    assert SocketPacket(EVENT, payload).encode() == Packet(EVENT, payload).encode()


def test_native_codec_reuses_stock_root_gameplay_event_encoding(monkeypatch):
    encode = socket_packet._native_state_encode
    if encode is None:
        pytest.skip('native room packet encoder unavailable')
    calls = []

    def record(data):
        calls.append(data)
        return encode(data)

    monkeypatch.setattr(socket_packet, '_native_state_encode', record)
    for event in (
        'solo_state', 'draft_state', 'pregame_status_update',
        'event_select', 'event_reveal', 'event_sub_choice',
    ):
        payload = [event, {'picks': [1, '杯玫瑰'], 'others_status': {0: 'ready', 1: 'drafting'}}]
        assert SocketPacket(EVENT, payload).encode() == Packet(EVENT, payload).encode()
        assert calls.pop() is payload
    unrelated = ['turn_timer_update', {'remaining': 10}]
    assert SocketPacket(EVENT, unrelated).encode() == Packet(EVENT, unrelated).encode()
    assert not calls


def test_lobby_packet_reuses_scope_fields_in_original_recipient_order():
    players = [{'name': '玫瑰"\n', 'rank': None}]
    chat = {'items': [{'text': 'Hello 世界'}]}
    scope = BroadcastSnapshot({'players': players, 'chat_history': chat}, event='lobby_update')
    for sid, scoped_players in (('player-1', players), ('player-2', players), ('player-3', [])):
        fields = {'players': scoped_players, 'your_sid': sid, 'chat_history': chat}
        plain = ['lobby_update', fields]
        batched = ['lobby_update', BroadcastUpdate(fields, scope)]
        assert SocketPacket(EVENT, batched, namespace='/').encode() == Packet(EVENT, plain, namespace='/').encode()

    assert set(scope.fragments) == {'players', 'chat_history'}


def test_lobby_chat_reuses_full_packet_only_for_complete_ordered_snapshot():
    items = [{'text': '玫瑰"\n'}]
    fields = {'items': items, 'beta_mode': False}
    scope = BroadcastSnapshot(fields, event='lobby_chat_history')

    def encode(update):
        batched = ['lobby_chat_history', BroadcastUpdate(update, scope)]
        wire = SocketPacket(EVENT, batched, namespace='/').encode()
        assert wire == Packet(EVENT, ['lobby_chat_history', update], namespace='/').encode()
        return wire

    encoded = encode(fields)
    assert encode(dict(fields)) is encoded
    assert encode({'beta_mode': False, 'items': items}) != encoded
    assert encode({'items': [{'text': 'other scope'}], 'beta_mode': False}) != encoded


@pytest.mark.parametrize('message', ['text', b'attachment'])
def test_lobby_packet_keeps_namespace_ack_and_binary_fallbacks(message):
    shared = {'chat_history': {'items': [message]}}
    scope = BroadcastSnapshot(shared, event='lobby_update')
    fields = {'your_sid': 'player-1', **shared}
    plain = ['lobby_update', fields]
    batched = ['lobby_update', BroadcastUpdate(fields, scope)]
    for kind, namespace, packet_id in ((EVENT, '/elsewhere', None), (EVENT, '/', 7), (ACK, '/', 7)):
        assert SocketPacket(kind, batched, namespace, packet_id).encode() == Packet(
            kind, plain, namespace, packet_id,
        ).encode()
    if isinstance(message, bytes):
        assert SocketPacket(EVENT, batched, '/').encode() == Packet(EVENT, plain, '/').encode()

    assert not scope.fragments


def test_spectator_packet_reuses_only_detached_shared_fields():
    live = [{'custom_vars': {1: '整数键', '1': '字符串键'}}]
    expected_players = [{'custom_vars': dict(live[0]['custom_vars'])}]
    scope = BroadcastSnapshot.detach({'spectate_players': live}, event='state_update')
    if scope is None:
        assert not BroadcastSnapshot.can_detach
        pytest.skip('native packet snapshot unavailable')

    live[0]['custom_vars'][1] = 'later engine mutation'
    detached = scope.fields['spectate_players']
    for seat, players in ((0, detached), (1, detached), (0, live)):
        fields = {
            'spectate_perspective': seat, 'spectate_players': players,
            'room_chat_history': {'items': [{'text': f'viewer {seat}'}]},
        }
        plain = ['state_update', {**fields, 'spectate_players': expected_players if players is detached else live}]
        batched = ['state_update', BroadcastUpdate(fields, scope)]
        assert SocketPacket(EVENT, batched, namespace='/').encode() == Packet(EVENT, plain, namespace='/').encode()

    assert set(scope.fragments) == {'spectate_players'}
    assert BroadcastSnapshot.detach({'spectate_players': [b'attachment']}, event='state_update') is None


@pytest.mark.parametrize('encoder_name', [None, '_native_state_encode', '_native_fragment_encode'])
def test_spectator_packet_reuses_detached_seat_rows_across_perspectives(monkeypatch, encoder_name):
    live = [{'name': '玫瑰"\n', 'vars': {1: '整数', '1': '文本'}}, {'name': 'Player 2'}]
    scope = BroadcastSnapshot.detach(
        {'spectate_players': live}, event='state_update', repeated_sequence='spectate_players',
    )
    if scope is None:
        pytest.skip('native packet snapshot unavailable')
    native_encode = getattr(socket_packet, encoder_name) if encoder_name else None
    if encoder_name and native_encode is None:
        pytest.skip('selected native encoder unavailable')
    encoded_rows = []

    def encode_row(row):
        encoded_rows.append(row)
        return native_encode(row)

    monkeypatch.setattr(socket_packet, '_native_state_encode', None)
    monkeypatch.setattr(socket_packet, '_native_fragment_encode', None)
    if encoder_name:
        monkeypatch.setattr(socket_packet, encoder_name, encode_row)
    detached = scope.fields['spectate_players']
    live[0]['name'] = 'Later live state'
    for seat in (0, 1, 0):
        fields = {
            'you': detached[seat],
            'opponent': detached[1 - seat],
            'spectate_players': detached,
            'room_chat_history': {'items': [{'text': f'viewer {seat}'}]},
        }
        message = ['state_update', BroadcastUpdate(fields, scope)]
        assert SocketPacket(EVENT, message).encode() == Packet(EVENT, ['state_update', fields]).encode()
    assert encoded_rows == (detached if encoder_name else [])
    assert 'spectate_players' not in scope.fragments

    fresh = {**fields, 'you': live[0], 'spectate_players': live}
    message = ['state_update', BroadcastUpdate(fresh, scope)]
    assert SocketPacket(EVENT, message).encode() == Packet(EVENT, ['state_update', fresh]).encode()


def test_spectator_packet_scans_fresh_attachments_alongside_detached_rows(monkeypatch):
    scope = BroadcastSnapshot.detach(
        {'spectate_players': [{'name': 'Rose'}]},
        event='state_update', repeated_sequence='spectate_players',
    )
    if scope is None:
        pytest.skip('native packet snapshot unavailable')
    seats = scope.fields['spectate_players']
    detached_ids = {id(seats), id(seats[0])}
    scan = socket_packet._native_packet_scan

    def scan_fresh(value):
        assert id(value) not in detached_ids
        return scan(value)

    monkeypatch.setattr(socket_packet, '_native_packet_scan', scan_fresh)
    fields = {'you': seats[0], 'spectate_players': seats, 'late': {'preview': b'attachment'}}
    update = BroadcastUpdate(fields, scope)
    assert SocketPacket(EVENT, ['state_update', update]).encode() == Packet(
        EVENT, ['state_update', fields],
    ).encode()

    update['spectate_players'] = [{'preview': b'replacement'}]
    assert SocketPacket(EVENT, ['state_update', update]).encode() == Packet(
        EVENT, ['state_update', dict(update)],
    ).encode()
    update['later'] = BrokenPayloadList([0])
    with pytest.raises(TypeError, match='invalid attachment sequence'):
        SocketPacket(EVENT, ['state_update', update])
