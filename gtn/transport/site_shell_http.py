"""Site shell, card exporter, beta access, asset and legacy admin page HTTP views.

Registered at their original host slots; every host dependency is resolved
through a late-bound port at its original use site."""

from __future__ import annotations

import gzip
import hashlib
import io
import os
import re
import threading
import time

from collections.abc import Callable
from dataclasses import dataclass
from typing import Any

from flask import (
    Flask,
    Response,
    jsonify,
    redirect,
    render_template,
    request,
    send_file,
    send_from_directory,
    session,
)
from flask.typing import ResponseReturnValue

from werkzeug.security import check_password_hash


@dataclass(frozen=True)
class MaintenanceNoticeHttpPorts:
    """Resolve the maintenance notice host dependencies only at their use sites."""

    current_maintenance_notice: Callable[..., Any]


@dataclass(frozen=True)
class SiteShellPagesHttpPorts:
    """Resolve the site shell host dependencies only at their original use sites."""

    is_beta_authenticated: Callable[..., Any]
    minigame_2048_enabled: Callable[[], Any]
    gtn_static_version: Callable[[], Any]
    gtn_instance_id: Callable[[], Any]
    gtn_port: Callable[[], Any]
    gtn_version: Callable[[], Any]
    changelog_version: Callable[..., Any]
    gtn_ai_public_entry_enabled: Callable[[], Any]
    is_beta_instance: Callable[..., Any]
    current_account_user: Callable[..., Any]
    public_skin_config: Callable[..., Any]
    get_user_role_profile: Callable[..., Any]
    db_available: Callable[[], Any]
    special_public_fields: Callable[..., Any]
    reputation_public_payload: Callable[..., Any]
    story_dev_tools_allowed: Callable[..., Any]
    story_coop_allowed: Callable[..., Any]


@dataclass(frozen=True)
class CardExporterHttpPorts:
    """Resolve the card exporter host dependencies only at their use sites."""

    client_ip: Callable[..., Any]
    rate_limited: Callable[..., Any]
    admin_event: Callable[..., Any]
    bounded_credential_from_request: Callable[..., Any]
    card_exporter_password_hash: Callable[[], Any]
    reload_mod_card_defs: Callable[..., Any]
    get_card_mod_sources: Callable[..., Any]
    same_type_draw_probabilities: Callable[..., Any]
    card_defs: Callable[[], Any]
    fixed_same_type_draw_ratio: Callable[..., Any]
    card_trigger_ready_turns: Callable[..., Any]
    card_text: Callable[..., Any]
    mod_display_order_key: Callable[..., Any]


@dataclass(frozen=True)
class BetaAccessHttpPorts:
    """Resolve the beta access host dependencies only at their use sites."""

    is_release_instance: Callable[..., Any]
    gtn_beta_public_url: Callable[[], Any]
    client_ip: Callable[..., Any]
    should_rate_limit_beta_login: Callable[..., Any]
    admin_event: Callable[..., Any]
    bounded_credential_from_request: Callable[..., Any]
    beta_access_key_hash: Callable[[], Any]
    clear_beta_login_failures: Callable[..., Any]
    record_beta_login_failure: Callable[..., Any]
    rate_limited: Callable[..., Any]
    state_lock: Callable[[], Any]
    ai_test_active_count_locked: Callable[..., Any]
    gtn_ai_public_entry_enabled: Callable[[], Any]
    gtn_ai_1v1_test_enabled: Callable[[], Any]
    gtn_ai_1v1_max_active: Callable[[], Any]


@dataclass(frozen=True)
class ShellAssetsHttpPorts:
    """Resolve the shell asset host dependencies only at their original use sites."""

    get_mod_asset: Callable[..., Any]
    host_static_dir: Callable[[], Any]


@dataclass(frozen=True)
class LegacyAdminPagesHttpPorts:
    """Resolve the legacy admin page host dependencies only at their use sites."""

    title_editor_actor: Callable[..., Any]
    gtn_static_version: Callable[[], Any]


@dataclass(frozen=True)
class VersionHttpPorts:
    """Resolve the version host dependencies only at their use sites."""

    gtn_static_version: Callable[[], Any]


def install_maintenance_notice_api(app: Flask, *, ports: MaintenanceNoticeHttpPorts) -> None:
    """Register the maintenance notice JSON view at its original host slot."""

    @app.route('/api/maintenance/notice', methods=['GET'])
    def api_maintenance_notice():
        response = jsonify(ports.current_maintenance_notice())
        response.headers['Cache-Control'] = 'no-store'
        return response


def install_site_shell_pages_api(app: Flask, *, ports: SiteShellPagesHttpPorts) -> None:
    """Register the landing page and story shell views at their original host slots."""

    def beta_entry_response():
        if ports.is_beta_authenticated():
            # 与正式服同口径：入口只看功能总开关，不再依赖登录会话。
            minigame_available = ports.minigame_2048_enabled()
            return render_template(
                'index.html',
                beta_mode=True,
                minigame_available=minigame_available,
                minigame_2048_available=minigame_available,
                static_version=ports.gtn_static_version(),
                instance_id=ports.gtn_instance_id(),
                instance_port=ports.gtn_port(),
                app_version=ports.gtn_version(),
                changelog_version=ports.changelog_version(),
                ai_public_entry_enabled=ports.gtn_ai_public_entry_enabled(),
            )
        return render_template('beta_gate.html')

    @app.route('/')
    def index():
        if ports.is_beta_instance():
            return beta_entry_response()
        # 休闲花园（小游戏）已对游客开放：入口按钮不再按登录会话渲染（部分设备
        # 自动登录在首屏渲染后才建立会话，导致「第一次看不到、刷新才有」），
        # 只保留功能总开关；具体访问控制由 /minigame 各路由自理。
        minigame_available = ports.minigame_2048_enabled()
        minigame_2048_available = minigame_available
        return render_template(
            'index.html',
            minigame_available=minigame_available,
            minigame_2048_available=minigame_2048_available,
            beta_mode=False,
            static_version=ports.gtn_static_version(),
            instance_id=ports.gtn_instance_id(),
            instance_port=ports.gtn_port(),
            app_version=ports.gtn_version(),
            changelog_version=ports.changelog_version(),
            ai_public_entry_enabled=ports.gtn_ai_public_entry_enabled(),
        )

    @app.route('/story')
    def story_page():
        user = ports.current_account_user()
        if not user:
            return redirect('/?story=login_required')
        account = {
            'id': user.get('id'),
            'username': user.get('username'),
            'display_name': user.get('display_name') or user.get('username'),
            'player_id': user.get('player_id'),
            'skin': ports.public_skin_config(user.get('skin')),
            'keybindings': user.get('keybindings'),
        }
        try:
            profile = ports.get_user_role_profile(user.get('id')) if ports.db_available() else None
            account.update(ports.special_public_fields(profile or {}))
        except Exception as exc:
            app.logger.warning('failed to load story title identity for user %s: %s', user.get('id'), exc)
            account.update(ports.special_public_fields({}))
        reputation = ports.reputation_public_payload(user.get('id'))
        if reputation:
            account['reputation_profile'] = reputation
        return render_template(
            'story.html',
            beta_mode=ports.is_beta_instance(),
            static_version=ports.gtn_static_version(),
            account=account,
            story_dev_tools=ports.story_dev_tools_allowed(user.get('id')),
            story_coop_access=ports.story_coop_allowed(user.get('id')),
        )


def install_card_exporter_api(app: Flask, *, ports: CardExporterHttpPorts) -> None:
    """Register the five card exporter views in their original order."""

    def is_card_exporter_authenticated():
        return bool(session.get('card_exporter_authenticated'))

    @app.route('/card-exporter')
    def card_exporter_page():
        return render_template('card_exporter.html')

    @app.route('/api/card-exporter/me')
    def api_card_exporter_me():
        return jsonify({'authenticated': is_card_exporter_authenticated()})

    @app.route('/api/card-exporter/login', methods=['POST'])
    def api_card_exporter_login():
        ip = ports.client_ip()
        if ports.rate_limited(ip, 'card_exporter_login', limit=8, window=300):
            ports.admin_event('security', f'card exporter login rate limited from {ip}')
            return jsonify({'success': False, 'error': '尝试次数过多，请稍后再试'}), 429
        key = ports.bounded_credential_from_request('key')
        if key and check_password_hash(ports.card_exporter_password_hash(), key):
            session['card_exporter_authenticated'] = True
            session['card_exporter_login_time'] = time.time()
            ports.admin_event('security', f'card exporter login success from {ip}')
            return jsonify({'success': True})
        ports.admin_event('security', f'card exporter login failed from {ip}')
        return jsonify({'success': False, 'error': '密码错误'}), 401

    @app.route('/api/card-exporter/logout', methods=['POST'])
    def api_card_exporter_logout():
        session.pop('card_exporter_authenticated', None)
        session.pop('card_exporter_login_time', None)
        return jsonify({'success': True})

    @app.route('/api/card-exporter/cards')
    def api_card_exporter_cards():
        if not is_card_exporter_authenticated():
            return jsonify({'success': False, 'error': '需要密码'}), 401
        try:
            ports.reload_mod_card_defs()
        except Exception as exc:
            ports.admin_event('error', f'card exporter failed to reload mod card defs: {exc}')
        card_mod_sources = ports.get_card_mod_sources(include_all_installed=True)
        draw_probabilities = ports.same_type_draw_probabilities(set(ports.card_defs().keys()))
        cards = []
        for def_id, card_def in ports.card_defs().items():
            if str(def_id or '').lower() in {'error', 'gtn:error', 'system:error'}:
                continue
            source = card_mod_sources.get(def_id, {})
            image_url = str(getattr(card_def, 'image_url', '') or getattr(card_def, 'image', '') or '')
            upgraded_image_url = str(getattr(card_def, 'upgraded_image_url', '') or getattr(card_def, 'upgraded_image', '') or '')
            payload = {
                'id': def_id,
                'name_en': card_def.name_en,
                'name_cn': card_def.name_cn,
                'source_mod_filename': source.get('filename', ''),
                'source_mod_name': source.get('name', ''),
                'source_mod_name_cn': source.get('name_cn', ''),
                'source_mod_name_en': source.get('name_en', ''),
                'source_mod_name_i18n': source.get('name_i18n', {}),
                'source_mod_sort_name': source.get('sort_name', ''),
                'source_mod_is_vanilla': bool(source.get('is_vanilla', False)),
                'cost_e': card_def.cost_e,
                'cost_m': card_def.cost_m,
                'card_type': card_def.card_type,
                'count': card_def.count,
                'fixed_same_type_draw_ratio': ports.fixed_same_type_draw_ratio(def_id),
                'same_type_draw_probability': round(draw_probabilities.get(def_id, 0.0), 4),
                'quality': card_def.quality,
                'description': card_def.description,
                'effect_text': card_def.effect_text,
                'flags': list(card_def.flags) if card_def.flags else [],
                'trigger_cost_e': card_def.trigger_cost_e,
                'trigger_cost_m': getattr(card_def, 'trigger_cost_m', 0),
                'trigger_ready_turns': ports.card_trigger_ready_turns(card_def),
                'trigger_effect_text': card_def.trigger_effect_text,
                'response_trigger': card_def.response_trigger,
                'image': image_url,
                'image_url': image_url,
                'upgraded_image': upgraded_image_url,
                'upgraded_image_url': upgraded_image_url,
                'ui_effect_size': getattr(card_def, 'ui_effect_size', ''),
                'name_i18n': getattr(card_def, 'name_i18n', {}) or {},
                'description_i18n': getattr(card_def, 'description_i18n', {}) or {},
                'effect_text_i18n': getattr(card_def, 'effect_text_i18n', {}) or {},
                'trigger_effect_text_i18n': getattr(card_def, 'trigger_effect_text_i18n', {}) or {},
                'response_title_i18n': getattr(card_def, 'response_title_i18n', {}) or {},
                'response_content_i18n': getattr(card_def, 'response_content_i18n', {}) or {},
            }
            if card_def.id != def_id:
                payload['resource_id'] = card_def.id
            payload.update(ports.card_text(def_id, payload))
            cards.append(payload)
        cards.sort(key=lambda c: (
            ports.mod_display_order_key(c.get('source_mod_filename') or c.get('source_mod_sort_name') or c.get('source_mod_name_en') or c.get('source_mod_name')),
            {'thorn': 0, 'bloom': 1, 'guard': 2, 'root': 3}.get(str(c.get('card_type') or '').lower(), 9),
            str(c.get('id') or '').lower(),
        ))
        return jsonify({'success': True, 'cards': cards})


def install_beta_access_api(app: Flask, *, ports: BetaAccessHttpPorts) -> None:
    """Register the beta access, hidden feature and AI status views in their original order."""

    @app.route('/api/beta/login', methods=['POST'])
    def beta_login():
        if ports.is_release_instance():
            return jsonify({
                'success': False,
                'error': '内测服不在当前正式服实例上，请使用独立内测入口',
                'beta_url': ports.gtn_beta_public_url(),
            }), 404
        ip = ports.client_ip()
        if ports.should_rate_limit_beta_login(ip):
            ports.admin_event('security', f'beta login rate limited from {ip}')
            return jsonify({'success': False, 'error': '尝试次数过多，请稍后再试'}), 429
        key = ports.bounded_credential_from_request('key')
        if key is not None and check_password_hash(ports.beta_access_key_hash(), key):
            session.permanent = True
            session['beta_authenticated'] = True
            session['beta_login_time'] = time.time()
            ports.clear_beta_login_failures(ip)
            ports.admin_event('security', f'beta login success from {ip}')
            return jsonify({'success': True})
        ports.record_beta_login_failure(ip)
        ports.admin_event('security', f'beta login failed from {ip}')
        return jsonify({'success': False, 'error': '内测秘钥错误'}), 401

    @app.route('/api/beta/logout', methods=['POST'])
    def beta_logout():
        session.pop('beta_authenticated', None)
        session.pop('beta_login_time', None)
        ports.admin_event('security', f'beta logout from {ports.client_ip()}')
        return jsonify({'success': True})

    @app.route('/api/hidden-features/unlock', methods=['POST'])
    def hidden_features_unlock():
        try:
            ip = ports.client_ip()
            if ports.rate_limited(ip, 'hidden_features_unlock', limit=8, window=300):
                ports.admin_event('security', f'hidden features unlock rate limited from {ip}')
                return jsonify({'success': False, 'error': '尝试次数过多，请稍后再试'}), 429
            key = ports.bounded_credential_from_request('key')
            if key and check_password_hash(ports.beta_access_key_hash(), key):
                session.permanent = True
                session['hidden_features_unlocked'] = True
                session['hidden_features_unlock_time'] = time.time()
                ports.admin_event('security', f'hidden features unlocked from {ip}')
                return jsonify({'success': True})
            ports.admin_event('security', f'hidden features unlock failed from {ip}')
            return jsonify({'success': False, 'error': '秘钥错误'}), 401
        except Exception as exc:
            ports.admin_event('error', f'hidden features unlock failed: {exc}')
            return jsonify({'success': False, 'error': '解锁失败'}), 500

    @app.route('/api/hidden-features/status')
    def hidden_features_status():
        unlocked = bool(session.get('hidden_features_unlocked'))
        response = jsonify({
            'success': True,
            'unlocked': unlocked,
        })
        response.headers['Cache-Control'] = 'no-store'
        return response

    @app.route('/api/ai-1v1/status')
    def ai_1v1_public_status():
        authenticated = bool(session.get('user_id'))
        with ports.state_lock():
            active = ports.ai_test_active_count_locked()
        public_entry_enabled = bool(ports.gtn_ai_public_entry_enabled())
        model_enabled = bool(ports.gtn_ai_1v1_test_enabled())
        response = jsonify({
            'success': True,
            'authenticated': authenticated,
            'enabled': model_enabled,
            'public_entry_enabled': public_entry_enabled,
            'available': bool(authenticated and model_enabled and public_entry_enabled),
            'active': active,
            'capacity': ports.gtn_ai_1v1_max_active(),
            'busy': active >= ports.gtn_ai_1v1_max_active(),
        })
        response.headers['Cache-Control'] = 'no-store'
        return response


def install_shell_assets_api(
    app: Flask, *, ports: ShellAssetsHttpPorts, run_off_event_loop: Callable[..., Any],
) -> None:
    """Register the favicon, font and mod asset views in their original order."""

    gzip_font_response = _public_static_gzip(_GZIP_FONT_FILES, run_off_event_loop)

    @app.route('/favicon.ico')
    def favicon():
        icons_dir = os.path.join(ports.host_static_dir(), 'static', 'assets', 'icons')
        response = send_from_directory(icons_dir, 'favicon.ico', mimetype='image/x-icon')
        response.headers['Cache-Control'] = 'public, max-age=604800'
        return response

    @app.route('/fonts/<path:filename>')
    def serve_font(filename):
        fonts_dir = os.path.join(ports.host_static_dir(), 'static', 'fonts')
        mimetype = 'font/woff2' if filename.endswith('.woff2') else None
        response = None
        compressible = filename in _GZIP_FONT_FILES
        if compressible:
            response = gzip_font_response(
                filename, os.path.join(fonts_dir, filename),
                mimetype=mimetype, max_age=lambda _: 604800,
            )
        if response is None:
            response = send_from_directory(fonts_dir, filename, mimetype=mimetype)
        if filename.endswith('.woff2') or filename.endswith('.ttf'):
            response.headers['Cache-Control'] = 'public, max-age=604800'
        if compressible:
            response.vary.add('Accept-Encoding')
        return response

    @app.route('/static/assets/mod-card-art/<filename>')
    def serve_mod_card_art(filename):
        response = app.send_static_file(f'assets/mod-card-art/{filename}')
        # The extractor hashes both the package contents and its member path.
        if re.fullmatch(r'[0-9a-f]{32}\.[a-z]+', filename) and response.mimetype.startswith('image/'):
            response.headers['Cache-Control'] = 'public, max-age=31536000, immutable'
        return response

    @app.route('/api/mod-assets/<asset_id>')
    def api_mod_asset(asset_id):
        asset = ports.get_mod_asset(asset_id)
        if not asset:
            return ('Not found', 404)
        response = send_file(
            io.BytesIO(asset['data']),
            mimetype=asset.get('mime') or 'application/octet-stream',
            download_name=asset.get('filename') or 'asset',
        )
        response.headers['Cache-Control'] = 'public, max-age=604800'
        return response


_GZIP_STATIC_FILES = (
    'js/game.js',
    'css/style.css',
    'vendor/socket.io.min.js',
    'js/story.js',
    'css/story.css',
    'css/experimental-ui.css',
    'js/keybindings.js',
    'js/shared-chat-actions.js',
    # Larger scripts and styles on the multiplayer and replay startup path.
    'css/battle-pass.css',
    'css/season-settlement.css',
    'css/shared-lobby-chat.css',
    'js/backgrounds.js',
    'js/battle-pass.js',
    'js/card_compat.js',
    'js/community.js',
    'js/equipment_motion.js',
    'js/experimental-ui.js',
    'js/player-skins.js',
    'js/reward-animation.js',
    'js/season-settlement.js',
    'js/sts2_motion.js',
    'js/theme-ink.js',
    'js/tips.js',
    # First-battle artwork also used by replay playback.
    'assets/card-skins/back/初始.svg',
    'assets/card-skins/front/区.svg',
    'assets/backgrounds/theme-tower-curse-dark-harbor.svg',
)
# The shipped subsets already use .woff2 URLs but currently contain raw SFNT data.
_GZIP_FONT_FILES = (
    'Kreadon-Home.subset.woff2',
    'Kreadon-Demi.subset.woff2',
    'Kreadon-Regular.subset.woff2',
)
_MAX_GZIP_STATIC_SOURCE = 8 * 1024 * 1024
_StaticFileVersion = tuple[int, int, int, int, int]


def _static_file_version(info: os.stat_result) -> _StaticFileVersion:
    return info.st_dev, info.st_ino, info.st_size, info.st_mtime_ns, info.st_ctime_ns


def _gzip_static_file(path: str, version: _StaticFileVersion) -> tuple[bytes, str] | None:
    with open(path, 'rb') as handle:
        if _static_file_version(os.fstat(handle.fileno())) != version:
            return None
        source = handle.read(_MAX_GZIP_STATIC_SOURCE + 1)
        if len(source) != version[2] or _static_file_version(os.fstat(handle.fileno())) != version:
            return None
    packed = gzip.compress(source, compresslevel=6, mtime=0)
    if len(packed) >= len(source):
        return None
    return packed, hashlib.sha256(packed).hexdigest()


def _public_static_gzip(filenames: tuple[str, ...], run_off_event_loop: Callable[..., Any]):
    cache: dict[str, tuple[_StaticFileVersion, tuple[bytes, str] | None]] = {}
    locks = {filename: threading.Lock() for filename in filenames}

    def gzip_response(
        filename: str, path: str, *,
        max_age: Callable[[str | None], int | None], mimetype: str | None = None,
    ) -> Response | None:
        encodings = request.accept_encodings
        gzip_quality = encodings['gzip']
        packed = None
        if (
            gzip_quality > 0 and gzip_quality >= encodings['identity']
            and 'Range' not in request.headers and 'If-Range' not in request.headers
        ):
            try:
                with locks[filename]:
                    info = os.stat(path)
                    if 1024 <= info.st_size <= _MAX_GZIP_STATIC_SOURCE:
                        version = _static_file_version(info)
                        previous = cache.get(filename)
                        if previous is not None and previous[0] == version:
                            packed = previous[1]
                        else:
                            rebuilt = run_off_event_loop(_gzip_static_file, path, version)
                            if _static_file_version(os.stat(path)) == version:
                                cache[filename] = version, rebuilt
                                packed = rebuilt
            except Exception:
                # The caller can serve the identity file if compression fails.
                packed = None

        if packed is None:
            return None
        body, etag = packed
        response = send_file(
            io.BytesIO(body),
            download_name=os.path.basename(filename),
            mimetype=mimetype,
            conditional=True,
            last_modified=info.st_mtime,
            max_age=max_age,
            etag=etag,
        )
        response.headers['Content-Encoding'] = 'gzip'
        return response

    return gzip_response


def install_static_gzip(app: Flask, *, run_off_event_loop: Callable[..., Any]) -> None:
    """Serve bounded, versioned gzip variants of selected public assets."""

    gzip_static_response = _public_static_gzip(_GZIP_STATIC_FILES, run_off_event_loop)

    def static_asset(filename: str) -> ResponseReturnValue:
        response = gzip_static_response(
            filename, os.path.join(app.static_folder, filename),
            max_age=lambda _: app.get_send_file_max_age(filename),
        )
        if response is None:
            response = app.send_static_file(filename)
        response.vary.add('Accept-Encoding')
        return response

    for filename in _GZIP_STATIC_FILES:
        app.add_url_rule(
            f'{app.static_url_path}/{filename}', endpoint='public_static_gzip',
            view_func=static_asset, defaults={'filename': filename},
        )


def install_legacy_admin_pages_api(app: Flask, *, ports: LegacyAdminPagesHttpPorts) -> None:
    """Register the five legacy admin page views in their original order."""

    @app.route('/admin', methods=['GET', 'POST'])
    def admin_fake_login():
        return render_template('admin_fake.html', fake_error='密码错误。' if request.method == 'POST' else '')

    @app.route('/adminpage')
    def admin_page():
        return render_template('adminpage.html', static_version=ports.gtn_static_version())

    @app.route('/admin-stats')
    def admin_stats_page():
        return render_template('admin_stats.html', static_version=ports.gtn_static_version())

    @app.route('/adminconsole')
    def admin_console_page():
        return render_template('adminconsole.html')

    @app.route('/titleeditor')
    def title_editor_page():
        actor = ports.title_editor_actor()
        if not actor:
            return 'Forbidden', 403
        return render_template(
            'titleeditor.html',
            static_version=ports.gtn_static_version(),
            can_publish=actor.get('role_type') == 'admin',
        )


def install_version_api(app: Flask, *, ports: VersionHttpPorts) -> None:
    """Register the client version check view at its original host slot."""

    @app.route('/api/version')
    def api_version():
        """客户端强制更新检测：页面加载时的版本与当前服务端版本不一致则强制刷新。

    版本口径 = GTN_STATIC_VERSION（每次部署都会追加分隔符，部署重启后
    socket 重连/轮询触发检查，旧页面立即被要求刷新）。"""
        return jsonify({
            'success': True,
            'version': ports.gtn_static_version(),
        })
