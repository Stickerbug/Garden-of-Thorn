import pytest
from socketio.packet import ACK, EVENT, Packet

from gtn.transport.socket_packet import BroadcastSnapshot, BroadcastUpdate, SocketPacket


class PayloadList(list):
    pass


class BrokenPayloadList(list):
    def __iter__(self):
        raise TypeError('invalid attachment sequence')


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
