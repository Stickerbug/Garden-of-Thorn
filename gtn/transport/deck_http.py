"""Entertainment deck-builder HTTP views for fancy and ordered decks.

Registered at their original host slots; every host dependency is resolved through a
late-bound port at its original use site.
"""
from __future__ import annotations

import sqlite3

from collections.abc import Callable
from contextlib import closing
from dataclasses import dataclass
from typing import Any, Literal

from flask import Flask, jsonify, request
from flask.typing import ResponseReturnValue


@dataclass(frozen=True)
class DeckHttpPorts:
    """Resolve each live host dependency only at its original use site."""

    GameEngine: Callable[[], Any]
    db_busy_response: Callable[..., Any]
    fancy_deck_error: Callable[..., Any]
    fancy_decks: Callable[[], Any]
    get_db_connection: Callable[..., Any]
    ordered_deck_error: Callable[..., Any]
    ordered_decks: Callable[[], Any]
    require_account_json: Callable[..., Any]


def _install_deck_routes(
    app: Flask, ports: DeckHttpPorts, *, mode: Literal['fancy', 'ordered'],
) -> None:
    fancy = mode == 'fancy'
    deck_error = ports.fancy_deck_error if fancy else ports.ordered_deck_error

    def list_decks(user_id: int) -> ResponseReturnValue:
        try:
            with closing(ports.get_db_connection()) as conn:
                if fancy:
                    decks = ports.fancy_decks().list_fancy_decks_conn(conn, user_id)
                else:
                    decks = ports.ordered_decks().list_ordered_decks_conn(conn, user_id)
        except sqlite3.OperationalError as exc:
            return ports.db_busy_response(exc)
        return jsonify({'success': True, 'decks': decks})

    def read_slot(data: dict[str, Any]) -> int | None:
        try:
            return int(data.get('slot'))
        except (TypeError, ValueError):
            return None

    def save_deck(user_id: int) -> ResponseReturnValue:
        data = request.get_json(silent=True) or {}
        slot = read_slot(data)
        if slot is None:
            return deck_error('槽位无效')
        cards = [str(card_id) for card_id in (data.get('cards') or [])]
        opening_event_id = None
        if fancy:
            from cards import CARD_DEFS
            invalid = [card_id for card_id in cards if card_id not in CARD_DEFS]
            if invalid:
                return deck_error(f'卡组包含未知卡牌: {invalid[:3]}')
            try:
                opening_event_id = int(data.get('opening_event_id') or 0) or None
            except (TypeError, ValueError):
                pass
            if opening_event_id is not None:
                valid_events = {int(key) for key in ports.GameEngine().OPENING_EVENTS}
                if opening_event_id not in valid_events:
                    return deck_error('配装无效')
        try:
            with closing(ports.get_db_connection()) as conn:
                if fancy:
                    result, error = ports.fancy_decks().save_fancy_deck_conn(
                        conn, user_id, slot, data.get('name'), cards,
                        opening_event_id, bool(data.get('active')),
                    )
                else:
                    result, error = ports.ordered_decks().save_ordered_deck_conn(
                        conn, user_id, slot, data.get('name'), cards, bool(data.get('active')),
                    )
                if error:
                    conn.rollback()
                    return deck_error(error)
                conn.commit()
        except sqlite3.OperationalError as exc:
            return ports.db_busy_response(exc)
        return jsonify({'success': True, **(result or {})})

    def delete_deck(user_id: int) -> ResponseReturnValue:
        data = request.get_json(silent=True) or {}
        slot = read_slot(data)
        if slot is None:
            return deck_error('槽位无效')
        try:
            with closing(ports.get_db_connection()) as conn:
                if fancy:
                    ports.fancy_decks().delete_fancy_deck_conn(conn, user_id, slot)
                else:
                    ports.ordered_decks().delete_ordered_deck_conn(conn, user_id, slot)
                conn.commit()
        except sqlite3.OperationalError as exc:
            return ports.db_busy_response(exc)
        return jsonify({'success': True})

    def deck_code(_user_id: int) -> ResponseReturnValue:
        data = request.get_json(silent=True) or {}
        action = str(data.get('action') or 'decode').strip().lower()
        if action == 'encode':
            cards = [str(card_id) for card_id in (data.get('cards') or [])]
            if fancy:
                if len(cards) != ports.fancy_decks().FANCY_DECK_SIZE:
                    return deck_error('卡组必须恰好15张')
                code = ports.fancy_decks().encode_fancy_deck(
                    data.get('name') or '', cards, data.get('opening_event_id'),
                )
            else:
                validation_error = ports.ordered_decks().validate_ordered_cards(cards)
                if validation_error:
                    return deck_error(validation_error)
                code = ports.ordered_decks().encode_ordered_deck(data.get('name') or '', cards)
            return jsonify({'success': True, 'code': code})
        if fancy:
            decoded, error = ports.fancy_decks().decode_fancy_deck(data.get('code'))
        else:
            decoded, error = ports.ordered_decks().decode_ordered_deck(data.get('code'))
        if error:
            return deck_error(error)
        if fancy:
            from cards import CARD_DEFS
            unknown = [card_id for card_id in decoded['cards'] if card_id not in CARD_DEFS]
            if unknown:
                return deck_error(f'代码包含当前不可用的卡牌: {unknown[:3]}')
        return jsonify({'success': True, 'deck': decoded})

    def with_account(
        view: Callable[[int], ResponseReturnValue], endpoint: str,
    ) -> Callable[[], ResponseReturnValue]:
        def account_view() -> ResponseReturnValue:
            user_id, _, error = ports.require_account_json()
            if error:
                return error
            return view(user_id)

        account_view.__name__ = endpoint
        return account_view

    for suffix, action, method, view in (
        ('', 'list', 'GET', list_decks),
        ('', 'save', 'POST', save_deck),
        ('/delete', 'delete', 'POST', delete_deck),
        ('/code', 'code', 'POST', deck_code),
    ):
        endpoint = f'api_{mode}_decks_{action}'
        app.add_url_rule(
            f'/api/{mode}-decks{suffix}', endpoint=endpoint,
            view_func=with_account(view, endpoint), methods=[method],
        )


def install_deck_api(app: Flask, *, ports: DeckHttpPorts) -> None:
    """Register the fancy deck views in their original order."""
    _install_deck_routes(app, ports, mode='fancy')


def install_deck_ordered_api(app: Flask, *, ports: DeckHttpPorts) -> None:
    """Register the ordered deck views in their original order."""
    _install_deck_routes(app, ports, mode='ordered')
