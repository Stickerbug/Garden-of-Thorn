import pytest
from socketio.packet import ACK, EVENT, Packet

from gtn.transport.socket_packet import SocketPacket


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
