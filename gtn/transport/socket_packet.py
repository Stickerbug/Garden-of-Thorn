"""Prepare Socket.IO packets and reuse detached lobby broadcast fields."""

import os

from engineio import json as socket_json
from socketio.packet import EVENT, Packet


_native_packet_scan = None
if os.getenv('GTN_RUST_RULES') == '1':
    from _gtn_rules import packet_has_binary as _native_packet_scan


class LobbySnapshot:
    """Public fields owned by one broadcast scope and read only after capture."""

    __slots__ = ('fields', 'binary', 'fragments')

    def __init__(self, fields: dict[str, object]):
        self.fields = fields
        self.binary: dict[str, bool] = {}
        self.fragments: dict[str, str] = {}


class LobbyUpdate(dict[str, object]):
    __slots__ = ('snapshot',)

    def __init__(self, fields: dict[str, object], snapshot: LobbySnapshot):
        super().__init__(fields)
        self.snapshot = snapshot


class SocketPacket(Packet):
    if _native_packet_scan is not None:
        def __init__(
            self, packet_type=EVENT,
            data=None, namespace=None, id=None, binary=None, encoded_packet=None,
        ):
            if binary is None and self.uses_binary_events and type(self) is SocketPacket:
                binary = _native_packet_scan(data)
            super().__init__(packet_type, data, namespace, id, binary, encoded_packet)

    def encode(self) -> str | list[str | bytes | bytearray]:
        data = self.data
        if not (
            type(data) is list and len(data) == 2 and type(data[1]) is LobbyUpdate
            and data[0] == 'lobby_update' and type(self) is SocketPacket and self.packet_type == EVENT
            and self.namespace in (None, '/') and self.id is None
            and self.json is socket_json
        ):
            return super().encode()
        update = data[1]
        snapshot = update.snapshot
        packet = [f'{EVENT}["lobby_update",{{']
        for key, value in update.items():
            shared = key in snapshot.fields and snapshot.fields[key] is value
            fragment = snapshot.fragments.get(key) if shared else None
            if fragment is None:
                fragment = socket_json.dumps({key: value}, separators=(',', ':'))[1:-1]
                if shared:
                    snapshot.fragments[key] = fragment
            packet.append(fragment)
            packet.append(',')
        if update:
            packet.pop()
        # Join once, including the ordinary event header and all original keys.
        packet.append('}]')
        return ''.join(packet)

    @classmethod
    def data_is_binary(cls, data: object) -> bool:
        kind = type(data)
        if kind is list:
            children = data
        elif kind is dict:
            children = data.values()
        elif kind is LobbyUpdate and cls is SocketPacket:
            return cls._lobby_has_binary(data)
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

    @classmethod
    def _lobby_has_binary(cls, update: LobbyUpdate) -> bool:
        snapshot = update.snapshot
        contains_binary = False
        for key, value in update.items():
            if key not in snapshot.fields or snapshot.fields[key] is not value:
                contains_binary |= cls.data_is_binary(value)
                continue
            binary = snapshot.binary.get(key)
            if binary is None:
                binary = _native_packet_scan(value) if _native_packet_scan is not None else None
                if binary is None:
                    binary = cls.data_is_binary(value)
                snapshot.binary[key] = binary
            contains_binary |= binary
        return contains_binary
