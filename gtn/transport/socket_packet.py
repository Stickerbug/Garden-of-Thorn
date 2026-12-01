"""Scan Socket.IO payloads for binary attachments without intermediate lists."""

import os

from socketio.packet import EVENT, Packet


_native_packet_scan = None
if os.getenv('GTN_RUST_RULES') == '1':
    from _gtn_rules import packet_has_binary as _native_packet_scan


class SocketPacket(Packet):
    if _native_packet_scan is not None:
        def __init__(
            self, packet_type=EVENT,
            data=None, namespace=None, id=None, binary=None, encoded_packet=None,
        ):
            if binary is None and self.uses_binary_events and type(self) is SocketPacket:
                binary = _native_packet_scan(data)
            super().__init__(packet_type, data, namespace, id, binary, encoded_packet)

    @classmethod
    def data_is_binary(cls, data: object) -> bool:
        kind = type(data)
        if kind is list:
            children = data
        elif kind is dict:
            children = data.values()
        elif data is None or kind is str or kind is int or kind is bool or kind is float:
            return False
        else:
            # Delegate attachments, container subclasses and other values to Socket.IO.
            return super().data_is_binary(data)

        contains_binary = False
        scan = cls.data_is_binary
        for child in children:
            if scan(child):
                contains_binary = True
        return contains_binary
