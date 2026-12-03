"""Prepare Socket.IO packets and reuse detached broadcast fields."""

import os
from json import dumps as _stock_socket_dumps

from engineio import json as socket_json
from socketio.packet import EVENT, Packet


_NATIVE_STATE_EVENTS = frozenset((
    'state_update',
    'solo_state',
    'draft_state',
    'pregame_status_update',
    'event_select',
    'event_reveal',
    'event_sub_choice',
))

_native_packet_scan = None
_native_packet_copy = None
_native_state_encode = None
_native_fragment_encode = None
_native_deck_refs = None
if os.getenv('GTN_RUST_RULES') == '1':
    import _gtn_rules

    _native_packet_scan = _gtn_rules.packet_has_binary
    _native_packet_copy = getattr(_gtn_rules, 'copy_packet_json_tree', None)
    _native_state_encode = getattr(_gtn_rules, 'encode_state_update', None)
    _native_fragment_encode = getattr(_gtn_rules, 'encode_packet_fragment', None)
    _native_deck_refs = getattr(_gtn_rules, 'deck_reference_pairs', None)


_MIN_DECK_REFERENCES = 8


def _pack_live_deck(deck: object) -> list[object] | None:
    if type(deck) is not list or not 16 <= len(deck) <= 160:
        return None
    refs = _native_deck_refs(deck) if _native_deck_refs is not None else None
    if refs is not None:
        if len(refs) < _MIN_DECK_REFERENCES:
            return None
        packed = deck.copy()
        for index, first in refs:
            card = deck[index]
            packed[index] = [first, card['def_id'], card['instance_id']]
        return packed
    first_rows: dict[str, int] = {}
    packed = []
    aliases = 0
    for index, card in enumerate(deck):
        packed.append(card)
        if type(card) is not dict:
            return None
        def_id, instance_id = card.get('def_id'), card.get('instance_id')
        if type(def_id) is not str or type(instance_id) is not int or abs(instance_id) > 2**53 - 1:
            continue
        body = card.copy()
        # Replacing these keys keeps field order in the comparison and reconstruction.
        body['def_id'] = body['instance_id'] = None
        try:
            key = _native_fragment_encode(body) if _native_fragment_encode is not None else None
            if key is None:
                key = _stock_socket_dumps(body, separators=(',', ':'))
        except (TypeError, ValueError, RecursionError):
            continue
        first = first_rows.setdefault(key, index)
        if first != index:
            packed[-1] = [first, def_id, instance_id]
            aliases += 1
    return packed if aliases >= _MIN_DECK_REFERENCES else None


def pack_live_deck_refs(state: dict[str, object]) -> None:
    """Pack only authorized deck rows using literals from the same packet."""
    if SocketPacket.json is not socket_json or socket_json.dumps is not _stock_socket_dumps:
        return
    scopes = []
    for scope in ('you', 'teammate'):
        player = state.get(scope)
        if type(player) is not dict:
            continue
        packed = _pack_live_deck(player.get('deck'))
        if packed is not None:
            state[scope] = {**player, 'deck': packed}
            scopes.append(scope)
    if scopes:
        state['compact_decks'] = scopes


_SPECTATOR_SEAT_ROLES = {
    '1v1': ('you', 'opponent'),
    '2v2': ('you', 'teammate', 'opponent', 'opponent2'),
}


def _packed_spectator_decks(seats: list[dict[str, object]]) -> dict[str, object] | None:
    roster = seats.copy()
    scopes = []
    for index, seat in enumerate(seats):
        packed = _pack_live_deck(seat.get('deck'))
        if packed is not None:
            roster[index] = {**seat, 'deck': packed}
            scopes.append(index)
    if not scopes:
        return None
    return {'spectate_players': roster, 'compact_spectator_decks': scopes}


def pack_spectator_seat_refs(state: dict[str, object], *, pack_decks: bool = False) -> None:
    """Replace repeated seat objects with indexes into this spectator packet."""
    if SocketPacket.json is not socket_json or socket_json.dumps is not _stock_socket_dumps:
        return
    mode = state.get('mode')
    roles = _SPECTATOR_SEAT_ROLES.get(mode) if type(mode) is str else None
    seats = state.get('spectate_players')
    if roles is None or type(seats) is not list or len(seats) != len(roles):
        return
    indexes = {}
    for role in roles:
        player = state.get(role)
        index = player.get('player_id') if type(player) is dict else None
        if type(index) is not int or not 0 <= index < len(seats) or seats[index] is not player:
            return
        indexes[role] = index
    detached = (
        type(state) is BroadcastUpdate
        and state.snapshot.row_wires is not None
        and state.snapshot.fields.get('spectate_players') is seats
    )
    if not detached:
        binary = _native_packet_scan(seats) if _native_packet_scan is not None else None
        if binary is None:
            binary = SocketPacket.data_is_binary(seats)
        if binary:
            return
    state.update(indexes)
    state['compact_spectator_seats'] = True
    if not pack_decks:
        return
    if detached:
        packed_snapshot = state.snapshot._spectator_deck_snapshot(seats)
        if packed_snapshot is not None:
            state.update(packed_snapshot.fields)
            state.snapshot = packed_snapshot
    else:
        fields = _packed_spectator_decks(seats)
        if fields is not None:
            state.update(fields)


class BroadcastSnapshot:
    """Detached fields shared by authorized recipients of one event."""

    __slots__ = (
        'event', 'fields', 'binary', 'fragments', 'encoded', 'repeated_sequence', 'row_wires',
        '_packed_spectator_decks',
    )
    can_detach = _native_packet_copy is not None

    def __init__(self, fields: dict[str, object], *, event: str):
        self.event = event
        self.fields = fields
        self.binary: dict[str, bool] = {}
        self.fragments: dict[str, str] = {}
        self.encoded: str | None = None
        self.repeated_sequence: str | None = None
        self.row_wires: dict[int, tuple[dict[str, object], str | None]] | None = None

    def _spectator_deck_snapshot(self, seats: list[dict[str, object]]) -> 'BroadcastSnapshot | None':
        # The caller is packing the detached spectator array of this broadcast.
        if not hasattr(self, '_packed_spectator_decks'):
            fields = _packed_spectator_decks(seats)
            self._packed_spectator_decks = BroadcastSnapshot(fields, event=self.event) if fields else None
        return self._packed_spectator_decks

    @classmethod
    def detach(
        cls, fields: dict[str, object], *, event: str, repeated_sequence: str | None = None,
    ) -> 'BroadcastSnapshot | None':
        if _native_packet_copy is None:
            return None
        detached = _native_packet_copy(fields)
        if detached is None:
            return None
        snapshot = cls(detached, event=event)
        rows = detached.get(repeated_sequence) if repeated_sequence is not None else None
        if type(rows) is list and all(type(row) is dict for row in rows):
            snapshot.repeated_sequence = repeated_sequence
            snapshot.row_wires = {id(row): (row, None) for row in rows}
        return snapshot


def _detached_row_json(row: dict[str, object], wires: dict[int, tuple[dict[str, object], str | None]]) -> str:
    row_id = id(row)
    _, wire = wires[row_id]
    if wire is None:
        if _native_fragment_encode is not None:
            wire = _native_fragment_encode(row)
        elif _native_state_encode is not None:
            encoded = _native_state_encode(row)
            wire = encoded[1:] if encoded is not None else None
        if wire is None:
            wire = socket_json.dumps(row, separators=(',', ':'))
        wires[row_id] = row, wire
    return wire


class BroadcastUpdate(dict[str, object]):
    __slots__ = ('snapshot',)

    def __init__(self, fields: dict[str, object], snapshot: BroadcastSnapshot):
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
        if (
            _native_state_encode is not None
            and type(data) is list and len(data) == 2
            and type(data[0]) is str and data[0] in _NATIVE_STATE_EVENTS and type(data[1]) is dict
            and type(self) is SocketPacket and self.packet_type == EVENT
            and self.namespace in (None, '/') and self.id is None
            and self.json is socket_json and self.json.dumps is _stock_socket_dumps
        ):
            encoded = _native_state_encode(data)
            if encoded is not None:
                return encoded
        if not (
            type(data) is list and len(data) == 2 and type(data[1]) is BroadcastUpdate
            and data[0] == data[1].snapshot.event
            and type(self) is SocketPacket and self.packet_type == EVENT
            and self.namespace in (None, '/') and self.id is None
            and self.json is socket_json
        ):
            return super().encode()
        update = data[1]
        snapshot = update.snapshot
        if len(update) == len(snapshot.fields) and all(
            key == shared_key and value is shared_value
            for (key, value), (shared_key, shared_value) in zip(update.items(), snapshot.fields.items())
        ):
            if snapshot.encoded is None:
                snapshot.encoded = super().encode()
            return snapshot.encoded

        packet = [f'{EVENT}[{socket_json.dumps(snapshot.event)},{{']
        pending: dict[str, object] = {}
        row_wires = snapshot.row_wires if socket_json.dumps is _stock_socket_dumps else None
        for key, value in update.items():
            shared_row = row_wires is not None and type(key) is str and id(value) in row_wires
            if not shared_row and (key not in snapshot.fields or snapshot.fields[key] is not value):
                pending[key] = value
                continue
            if pending:
                packet.append(socket_json.dumps(pending, separators=(',', ':'))[1:-1])
                packet.append(',')
                pending.clear()
            if shared_row:
                packet.extend((socket_json.dumps(key), ':', _detached_row_json(value, row_wires)))
            elif row_wires is not None and key == snapshot.repeated_sequence:
                packet.extend((socket_json.dumps(key), ':['))
                for row in value:
                    packet.extend((_detached_row_json(row, row_wires), ','))
                if value:
                    packet.pop()
                packet.append(']')
            else:
                fragment = snapshot.fragments.get(key)
                if fragment is None:
                    fragment = socket_json.dumps({key: value}, separators=(',', ':'))[1:-1]
                    snapshot.fragments[key] = fragment
                packet.append(fragment)
            packet.append(',')
        if pending:
            packet.append(socket_json.dumps(pending, separators=(',', ':'))[1:-1])
        elif len(packet) > 1:
            packet.pop()
        packet.append('}]')
        return ''.join(packet)

    @classmethod
    def data_is_binary(cls, data: object) -> bool:
        kind = type(data)
        if kind is list:
            children = data
        elif kind is dict:
            children = data.values()
        elif kind is BroadcastUpdate and cls is SocketPacket:
            return cls._broadcast_has_binary(data)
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
    def _broadcast_has_binary(cls, update: BroadcastUpdate) -> bool:
        snapshot = update.snapshot
        contains_binary = False
        rows = snapshot.row_wires
        for key, value in update.items():
            # These same objects were already validated by the detached JSON
            # copier. Recipient-local additions still take the regular scan.
            if rows is not None and (
                (type(value) is dict and id(value) in rows)
                or (
                    type(key) is str
                    and key == snapshot.repeated_sequence
                    and snapshot.fields.get(key) is value
                )
            ):
                continue
            shared = key in snapshot.fields and snapshot.fields[key] is value
            binary = snapshot.binary.get(key) if shared else None
            if binary is None:
                binary = _native_packet_scan(value) if _native_packet_scan is not None else None
                if binary is None:
                    binary = cls.data_is_binary(value)
                if shared:
                    snapshot.binary[key] = binary
            contains_binary |= binary
        return contains_binary
