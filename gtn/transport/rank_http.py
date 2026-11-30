"""Rank settlement and card HTTP routes, installed at their legacy host slot."""
from __future__ import annotations

import re
from collections.abc import Callable
from dataclasses import dataclass
from typing import TypedDict

from flask import Flask, jsonify, request
from flask.typing import ResponseReturnValue


_UserId = int | str
_RankPayload = dict[str, object]
_RankCardOperation = Callable[[_UserId, str], tuple[_RankPayload | None, str | None]]


class _RankAccount(TypedDict):
    id: _UserId


@dataclass(frozen=True)
class RankHttpPorts:
    db_available: Callable[[], bool]
    db_unavailable_response: Callable[[], ResponseReturnValue]
    current_account_user: Callable[[], _RankAccount | None]
    get_rank_season_settlement: Callable[[_UserId], _RankPayload | None]
    claim_rank_season_settlement_animation: Callable[[_UserId, str], bool]
    rank_cards_payload: Callable[[_UserId], _RankPayload]
    purchase_rank_card: _RankCardOperation
    use_rank_card: _RankCardOperation
    disarm_rank_card: _RankCardOperation


def install_rank_api(app: Flask, *, ports: RankHttpPorts) -> None:
    """Register the six routes in their original order on the host Flask app."""

    @app.route('/api/rank/season-settlement', methods=['GET'])
    def api_rank_season_settlement() -> ResponseReturnValue:
        """当前账号最近一次赛季结算的三页动画数据，只读。"""
        if not ports.db_available():
            return ports.db_unavailable_response()
        user = ports.current_account_user()
        if not user:
            return jsonify({'success': False, 'error': '请先登录账号'}), 401
        return jsonify({
            'success': True,
            'user_id': int(user['id']),
            'settlement': ports.get_rank_season_settlement(user['id']),
        })


    @app.route('/api/rank/season-settlement/seen', methods=['POST'])
    def api_rank_season_settlement_seen() -> ResponseReturnValue:
        """在展示前原子认领，防止刷新、并发登录和多设备重复播放。"""
        if not ports.db_available():
            return ports.db_unavailable_response()
        user = ports.current_account_user()
        if not user:
            return jsonify({'success': False, 'error': '请先登录账号'}), 401
        data = request.get_json(silent=True)
        if not isinstance(data, dict):
            data = {}
        month_key = str(data.get('month_key') or '')
        if not re.fullmatch(r'\d{4}-\d{2}', month_key):
            return jsonify({'success': False, 'error': '赛季月份无效'}), 400
        claimed = ports.claim_rank_season_settlement_animation(user['id'], month_key)
        return jsonify({'success': True, 'claimed': claimed})


    @app.route('/api/rank/cards', methods=['GET'])
    def api_rank_cards_status() -> ResponseReturnValue:
        if not ports.db_available():
            return ports.db_unavailable_response()
        user = ports.current_account_user()
        if not user:
            return jsonify({'success': False, 'error': '请先登录账号'}), 401
        return jsonify({'success': True, 'cards': ports.rank_cards_payload(user['id'])})


    @app.route('/api/rank/cards/purchase', methods=['POST'])
    def api_rank_cards_purchase() -> ResponseReturnValue:
        if not ports.db_available():
            return ports.db_unavailable_response()
        user = ports.current_account_user()
        if not user:
            return jsonify({'success': False, 'error': '请先登录账号'}), 401
        data = request.get_json(silent=True)
        if not isinstance(data, dict):
            data = {}
        cards, error = ports.purchase_rank_card(user['id'], str(data.get('card_type') or ''))
        if error:
            return jsonify({'success': False, 'error': error}), 400
        return jsonify({'success': True, 'cards': cards})


    @app.route('/api/rank/cards/use', methods=['POST'])
    def api_rank_cards_use() -> ResponseReturnValue:
        if not ports.db_available():
            return ports.db_unavailable_response()
        user = ports.current_account_user()
        if not user:
            return jsonify({'success': False, 'error': '请先登录账号'}), 401
        data = request.get_json(silent=True)
        if not isinstance(data, dict):
            data = {}
        cards, error = ports.use_rank_card(user['id'], str(data.get('card_type') or ''))
        if error:
            return jsonify({'success': False, 'error': error}), 400
        return jsonify({'success': True, 'cards': cards})


    @app.route('/api/rank/cards/disarm', methods=['POST'])
    def api_rank_cards_disarm() -> ResponseReturnValue:
        if not ports.db_available():
            return ports.db_unavailable_response()
        user = ports.current_account_user()
        if not user:
            return jsonify({'success': False, 'error': '请先登录账号'}), 401
        data = request.get_json(silent=True)
        if not isinstance(data, dict):
            data = {}
        cards, error = ports.disarm_rank_card(user['id'], str(data.get('card_type') or ''))
        if error:
            return jsonify({'success': False, 'error': error}), 400
        return jsonify({'success': True, 'cards': cards})
