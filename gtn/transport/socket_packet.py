"""Scan Socket.IO payloads for binary attachments without intermediate lists."""

from socketio.packet import Packet


class SocketPacket(Packet):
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
