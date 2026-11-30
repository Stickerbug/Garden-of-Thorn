"""Solo-local runtime, community mod validation, and achievement HTTP views.

Registered at their original host slots; every host dependency is resolved through a
late-bound port at its original use site.
"""
from __future__ import annotations

import io

from collections.abc import Callable
from dataclasses import dataclass
from typing import Any

from flask import Flask, jsonify, request, send_file


@dataclass(frozen=True)
class SoloLocalHttpPorts:
    """Resolve each live host dependency only at its original use site."""

    SOLO_STATUS_ACHIEVEMENT_REQUIRED_TYPES: Callable[[], Any]
    admin_event: Callable[..., Any]
    format_achievement_unlocked_items: Callable[..., Any]
    lock: Callable[[], Any]
    players: Callable[[], Any]
    process_live_achievement_flags: Callable[..., Any]
    require_account_json: Callable[..., Any]
    resolve_community_loadout: Callable[..., Any]
    runtime_disabled_content: Callable[..., Any]
    socketio: Callable[[], Any]
    solo_local_bundle: Callable[[], Any]


def install_solo_local_api(app: Flask, *, ports: SoloLocalHttpPorts) -> None:
    """Register the solo-local runtime, community, and achievement views in their original order."""

    @app.route('/api/solo-local-runtime')
    def api_solo_local_runtime():
        """一次性下载训练场引擎；后续对局运算全部在浏览器 Worker 内。"""
        try:
            disabled = ports.runtime_disabled_content('solo')
            payload, etag = ports.solo_local_bundle().runtime_bundle(disabled['cards'], disabled['mods'])
            response = send_file(
                io.BytesIO(payload), mimetype='application/zip',
                download_name='solo-local-runtime.zip', max_age=300,
            )
            response.set_etag(etag)
            response.headers['Cache-Control'] = 'private, max-age=300'
            return response
        except Exception as exc:
            ports.admin_event('error', f'solo local runtime bundle failed: {exc}')
            return jsonify({'success': False, 'error': '本地引擎下载失败，请稍后重试'}), 500

    @app.route('/api/solo-local-community', methods=['POST'])
    def api_solo_local_community():
        """读取并校验社区模组数据，不在服务器执行任何训练场规则。"""
        try:
            fields, mods = ports.resolve_community_loadout(request.get_json(silent=True) or {})
            if fields.get('mod_source') != 'community':
                return jsonify({'success': True, 'mods': []})
            return jsonify({
                'success': True,
                'mods': [
                    {
                        'sha256': str(getattr(mod, 'community_sha256', '') or ''),
                        'public_url': str(getattr(mod, 'community_url', '') or ''),
                        'data': getattr(mod, 'community_data', None) or {},
                    }
                    for mod in mods
                ],
            })
        except Exception as exc:
            return jsonify({'success': False, 'error': str(exc)}), 400

    @app.route('/api/solo-local-achievement', methods=['POST'])
    def api_solo_local_achievement():
        """本地已算出状态类型数后，仅复用原成就发放入口。"""
        user_id, _, auth_error = ports.require_account_json()
        if auth_error:
            return auth_error
        data = request.get_json(silent=True) or {}
        try:
            total = int(data.get('status_type_count'))
        except (TypeError, ValueError):
            return jsonify({'success': False, 'error': '状态类型数无效'}), 400
        if total < ports.SOLO_STATUS_ACHIEVEMENT_REQUIRED_TYPES():
            return jsonify({'success': False, 'error': '尚未达到成就条件'}), 400
        if str(data.get('flag') or '') != 'flag_solo_status_25':
            return jsonify({'success': False, 'error': '未知训练场成就'}), 400
        try:
            result = ports.process_live_achievement_flags({str(user_id): ['flag_solo_status_25']})
            items = ports.format_achievement_unlocked_items((result or {}).get('unlocked') or [])
            if items:
                with ports.lock():
                    target_sids = [
                        sid for sid, player in ports.players().items()
                        if str(player.get('user_id') or '') == str(user_id)
                    ]
                for sid in target_sids:
                    ports.socketio().emit('achievement_unlocked', {'items': items}, room=sid)
            return jsonify({'success': True, 'items': items})
        except Exception as exc:
            ports.admin_event('error', f'solo local achievement failed: {exc}')
            return jsonify({'success': False, 'error': '成就记录失败'}), 500

