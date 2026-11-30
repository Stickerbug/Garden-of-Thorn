"""Entertainment deck-builder HTTP views for fancy and ordered decks.

Registered at their original host slots; every host dependency is resolved through a
late-bound port at its original use site.
"""
from __future__ import annotations

import sqlite3

from collections.abc import Callable
from contextlib import closing
from dataclasses import dataclass
from typing import Any

from flask import Flask, jsonify, request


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


def install_deck_api(app: Flask, *, ports: DeckHttpPorts) -> None:
    """Register the fancy deck views in their original order."""

    @app.route('/api/fancy-decks', methods=['GET'])
    def api_fancy_decks_list():
        user_id, _, error = ports.require_account_json()
        if error:
            return error
        try:
            with closing(ports.get_db_connection()) as conn:
                decks = ports.fancy_decks().list_fancy_decks_conn(conn, user_id)
        except sqlite3.OperationalError as exc:
            return ports.db_busy_response(exc)
        return jsonify({'success': True, 'decks': decks})

    @app.route('/api/fancy-decks', methods=['POST'])
    def api_fancy_decks_save():
        user_id, _, error = ports.require_account_json()
        if error:
            return error
        data = request.get_json(silent=True) or {}
        try:
            slot = int(data.get('slot'))
        except (TypeError, ValueError):
            return ports.fancy_deck_error('槽位无效')
        cards = [str(c) for c in (data.get('cards') or [])]
        from cards import CARD_DEFS
        invalid = [c for c in cards if c not in CARD_DEFS]
        if invalid:
            return ports.fancy_deck_error(f'卡组包含未知卡牌: {invalid[:3]}')
        try:
            opening_event_id = int(data.get('opening_event_id') or 0) or None
        except (TypeError, ValueError):
            opening_event_id = None
        if opening_event_id is not None:
            valid_events = {int(k) for k in ports.GameEngine().OPENING_EVENTS}
            if opening_event_id not in valid_events:
                return ports.fancy_deck_error('配装无效')
        try:
            with closing(ports.get_db_connection()) as conn:
                result, err = ports.fancy_decks().save_fancy_deck_conn(
                    conn, user_id, slot, data.get('name'), cards,
                    opening_event_id, bool(data.get('active')),
                )
                if err:
                    conn.rollback()
                    return ports.fancy_deck_error(err)
                conn.commit()
        except sqlite3.OperationalError as exc:
            return ports.db_busy_response(exc)
        return jsonify({'success': True, **(result or {})})

    @app.route('/api/fancy-decks/delete', methods=['POST'])
    def api_fancy_decks_delete():
        user_id, _, error = ports.require_account_json()
        if error:
            return error
        data = request.get_json(silent=True) or {}
        try:
            slot = int(data.get('slot'))
        except (TypeError, ValueError):
            return ports.fancy_deck_error('槽位无效')
        try:
            with closing(ports.get_db_connection()) as conn:
                ports.fancy_decks().delete_fancy_deck_conn(conn, user_id, slot)
                conn.commit()
        except sqlite3.OperationalError as exc:
            return ports.db_busy_response(exc)
        return jsonify({'success': True})

    @app.route('/api/fancy-decks/code', methods=['POST'])
    def api_fancy_decks_code():
        user_id, _, error = ports.require_account_json()
        if error:
            return error
        data = request.get_json(silent=True) or {}
        action = str(data.get('action') or 'decode').strip().lower()
        if action == 'encode':
            cards = [str(c) for c in (data.get('cards') or [])]
            if len(cards) != ports.fancy_decks().FANCY_DECK_SIZE:
                return ports.fancy_deck_error('卡组必须恰好15张')
            code = ports.fancy_decks().encode_fancy_deck(
                data.get('name') or '', cards, data.get('opening_event_id'),
            )
            return jsonify({'success': True, 'code': code})
        decoded, err = ports.fancy_decks().decode_fancy_deck(data.get('code'))
        if err:
            return ports.fancy_deck_error(err)
        from cards import CARD_DEFS
        unknown = [c for c in decoded['cards'] if c not in CARD_DEFS]
        if unknown:
            return ports.fancy_deck_error(f'代码包含当前不可用的卡牌: {unknown[:3]}')
        return jsonify({'success': True, 'deck': decoded})


def install_deck_ordered_api(app: Flask, *, ports: DeckHttpPorts) -> None:
    """Register the ordered deck views in their original order."""

    @app.route('/api/ordered-decks', methods=['GET'])
    def api_ordered_decks_list():
        user_id, _, error = ports.require_account_json()
        if error:
            return error
        try:
            with closing(ports.get_db_connection()) as conn:
                decks = ports.ordered_decks().list_ordered_decks_conn(conn, user_id)
        except sqlite3.OperationalError as exc:
            return ports.db_busy_response(exc)
        return jsonify({'success': True, 'decks': decks})

    @app.route('/api/ordered-decks', methods=['POST'])
    def api_ordered_decks_save():
        user_id, _, error = ports.require_account_json()
        if error:
            return error
        data = request.get_json(silent=True) or {}
        try:
            slot = int(data.get('slot'))
        except (TypeError, ValueError):
            return ports.ordered_deck_error('槽位无效')
        cards = [str(card_id) for card_id in (data.get('cards') or [])]
        try:
            with closing(ports.get_db_connection()) as conn:
                result, err = ports.ordered_decks().save_ordered_deck_conn(
                    conn, user_id, slot, data.get('name'), cards, bool(data.get('active')),
                )
                if err:
                    conn.rollback()
                    return ports.ordered_deck_error(err)
                conn.commit()
        except sqlite3.OperationalError as exc:
            return ports.db_busy_response(exc)
        return jsonify({'success': True, **(result or {})})

    @app.route('/api/ordered-decks/delete', methods=['POST'])
    def api_ordered_decks_delete():
        user_id, _, error = ports.require_account_json()
        if error:
            return error
        data = request.get_json(silent=True) or {}
        try:
            slot = int(data.get('slot'))
        except (TypeError, ValueError):
            return ports.ordered_deck_error('槽位无效')
        try:
            with closing(ports.get_db_connection()) as conn:
                ports.ordered_decks().delete_ordered_deck_conn(conn, user_id, slot)
                conn.commit()
        except sqlite3.OperationalError as exc:
            return ports.db_busy_response(exc)
        return jsonify({'success': True})

    @app.route('/api/ordered-decks/code', methods=['POST'])
    def api_ordered_decks_code():
        user_id, _, error = ports.require_account_json()
        if error:
            return error
        data = request.get_json(silent=True) or {}
        action = str(data.get('action') or 'decode').strip().lower()
        if action == 'encode':
            cards = [str(card_id) for card_id in (data.get('cards') or [])]
            validation_error = ports.ordered_decks().validate_ordered_cards(cards)
            if validation_error:
                return ports.ordered_deck_error(validation_error)
            return jsonify({
                'success': True,
                'code': ports.ordered_decks().encode_ordered_deck(data.get('name') or '', cards),
            })
        decoded, err = ports.ordered_decks().decode_ordered_deck(data.get('code'))
        if err:
            return ports.ordered_deck_error(err)
        return jsonify({'success': True, 'deck': decoded})

