"""Content browsing HTTP views for cards, mods, and the mod studio.

Registered at their original host slots; every host dependency is resolved through a
late-bound port at its original use site.
"""
from __future__ import annotations

import copy
import json
import os
from collections.abc import Callable
from dataclasses import dataclass
from typing import Any

from flask import Flask, jsonify, request

from mod_loader import Mod, ModCard, ModEvent, ModInfo, ModVariable, V2Manifest, V2Mod, V2Resource


_MOD_SERIALIZERS = tuple(
    (model, model.to_dict)
    for model in (Mod, ModCard, ModEvent, ModInfo, ModVariable, V2Manifest, V2Mod, V2Resource)
)
_V2_RESOURCE_COUNTS = V2Mod.resource_counts
_PUBLIC_CARD_CATALOG_PARAMS = frozenset({
    'disabled_mods', 'include_all_mods', 'match_mode', 'mode', 'mod_source', 'v',
})


def _uses_standard_models(items: object, model: type) -> bool:
    return type(items) is list and all(type(item) is model and 'to_dict' not in vars(item) for item in items)


def _uses_standard_mod_serializers(mods: object) -> bool:
    """Keep catalog shortcuts behind the built-in model serializers."""
    if type(mods) is not list or any(vars(model).get('to_dict') is not original for model, original in _MOD_SERIALIZERS):
        return False
    for mod in mods:
        if type(mod) not in (Mod, V2Mod) or 'to_dict' in vars(mod):
            return False
        if mod.info is not None and (type(mod.info) is not ModInfo or 'to_dict' in vars(mod.info)):
            return False
        if not _uses_standard_models(mod.cards, ModCard) or not _uses_standard_models(mod.events, ModEvent):
            return False
        if any(type(card.id) is not str or type(card.flags) is not set for card in mod.cards):
            return False
        if type(mod) is Mod:
            if not _uses_standard_models(mod.variables, ModVariable):
                return False
        else:
            manifest = mod.manifest
            if manifest is not None and (type(manifest) is not V2Manifest or 'to_dict' in vars(manifest)):
                return False
            if vars(V2Mod).get('resource_counts') is not _V2_RESOURCE_COUNTS or 'resource_counts' in vars(mod):
                return False
            if type(mod.registries) is not dict or any(
                not _uses_standard_models(resources, V2Resource) for resources in mod.registries.values()
            ):
                return False
    return True


def _standard_mod_summary(mod: Mod) -> dict[str, Any]:
    """Project metadata from a built-in mod without exporting omitted content."""
    if type(mod) is V2Mod:
        payload = {
            'format_version': 2,
            'manifest': mod.manifest.to_dict() if mod.manifest else {},
            'content_hash': mod.content_hash,
            'resource_counts': mod.resource_counts(),
        }
    else:
        payload = {'format_version': mod.format_version}
    payload.update({
        'info': mod.info.to_dict() if mod.info else {},
        # The route still uses these rows to account for shared cards and card types.
        'cards': [card.to_dict() for card in mod.cards],
        'errors': list(mod.errors),
        'warnings': list(mod.warnings),
        'validation_hash': mod.validation_hash,
    })
    return payload


@dataclass(frozen=True)
class ContentHttpPorts:
    """Resolve each live host dependency only at its original use site."""

    ALL_MOD_SHARED_CARD_IDS: Callable[[], Any]
    CARD_DEFS: Callable[[], Any]
    COMMUNITY_CARD_SOURCES: Callable[[], Any]
    DESIGN_LOCKED_MOD_FILENAMES: Callable[[], Any]
    DESIGN_LOCKED_MOD_REASON: Callable[[], Any]
    GameEngine: Callable[[], Any]
    R2ConfigError: Callable[[], Any]
    REQUIRED_CARD_TYPES: Callable[[], Any]
    VANILLA_MOD_FILENAME: Callable[[], Any]
    _client_ip: Callable[..., Any]
    _community_source_hash: Callable[..., Any]
    _current_account_can_manage_all_community_mods: Callable[..., Any]
    _current_account_identity: Callable[..., Any]
    _json_error: Callable[..., Any]
    _public_data_cache_get: Callable[..., Any]
    _public_data_cache_put: Callable[..., Any]
    _public_data_disable_key: Callable[..., Any]
    _public_data_query_key: Callable[..., Any]
    _rate_limited: Callable[..., Any]
    _require_account_json: Callable[..., Any]
    _require_staff_account_json: Callable[..., Any]
    active_content_disables: Callable[..., Any]
    admin_event: Callable[..., Any]
    app: Callable[[], Any]
    build_mod_loadout: Callable[..., Any]
    card_text: Callable[..., Any]
    card_trigger_ready_turns: Callable[..., Any]
    create_presigned_mod_upload: Callable[..., Any]
    current_mods_signature: Callable[..., Any]
    delete_community_mod: Callable[[], Any]
    disabled_entertainment_mod_filenames: Callable[..., Any]
    ensure_community_font_subset: Callable[..., Any]
    event_text: Callable[..., Any]
    eventlet: Callable[[], Any]
    fixed_same_type_draw_ratio: Callable[..., Any]
    get_all_mod_shared_card_memberships: Callable[..., Any]
    get_card_mod_sources: Callable[..., Any]
    get_community_index: Callable[[], Any]
    hidden_disabled_entertainment_card_ids: Callable[..., Any]
    host_file: Callable[[], Any]
    load_all_mods: Callable[..., Any]
    mod_category: Callable[..., Any]
    rate_limiter: Callable[..., Any]
    record_r2_failure: Callable[..., Any]
    register_community_mod: Callable[[], Any]
    reload_mod_card_defs: Callable[..., Any]
    resolve_community_loadout: Callable[..., Any]
    run_off_event_loop: Callable[..., Any]
    same_type_draw_probabilities: Callable[..., Any]
    v2_opening_event_payload: Callable[..., Any]
    v2_registry_payload: Callable[..., Any]
    validate_community_mod_url: Callable[[], Any]


def _build_catalog_loadout(
    ports: ContentHttpPorts, disabled_mods: str, community_fields: dict[str, Any], community_mod: Any,
) -> tuple[bool, dict[str, Any]]:
    include_all_mods = str(request.args.get('include_all_mods', '')).strip().lower() in {'1', 'true', 'yes', 'all'}
    runtime_mode = str(request.args.get('mode', '') or '').strip().lower() or None
    match_mode = request.args.get('match_mode')
    loadout_disabled_mods = (
        sorted(ports.disabled_entertainment_mod_filenames(disabled_mods)) if include_all_mods else disabled_mods
    )
    return include_all_mods, ports.build_mod_loadout(
        loadout_disabled_mods,
        community_mod=community_mod,
        community_hash=community_fields.get('community_mod_hash', ''),
        runtime_mode=runtime_mode,
        match_mode=match_mode,
    )


def install_content_api(app: Flask, *, ports: ContentHttpPorts) -> dict[str, Callable[..., Any]]:
    """Register the twelve content browsing views in their original order."""

    @app.route('/api/cards')
    def api_cards():
        try:
            ports.reload_mod_card_defs()
        except Exception as exc:
            ports.admin_event('error', f'failed to reload mod card defs: {exc}')
        disable_rows = ports.active_content_disables('any')
        cache_key = (
            ports.current_mods_signature(),
            ports._public_data_query_key(),
            ports._public_data_disable_key(disable_rows),
        )
        cached_response = ports._public_data_cache_get('cards', cache_key)
        if cached_response is not None:
            return cached_response
        disabled_mods = request.args.get('disabled_mods', '')
        try:
            community_fields, community_mod = ports.resolve_community_loadout(request.args)
        except Exception as exc:
            return ports._json_error(str(exc), 400)
        include_all_mods, loadout = _build_catalog_loadout(
            ports, disabled_mods, community_fields, community_mod,
        )
        hidden_entertainment_cards = ports.hidden_disabled_entertainment_card_ids(disabled_mods) if include_all_mods else set()
        allowed_card_ids = (set(ports.CARD_DEFS().keys()) - hidden_entertainment_cards) if include_all_mods else loadout['allowed_card_ids']
        # 图鉴（include_all_mods）会展示全部已安装模组的卡，即使该娱乐模组在当前模式被停用。
        # 这里必须保留所有模组的来源信息，否则停用的娱乐模组卡会被前端归到 "unknown"。
        card_mod_sources = ports.get_card_mod_sources(include_all_installed=True)
        shared_card_memberships = ports.get_all_mod_shared_card_memberships()
        if community_mod:
            selected_hashes = {
                str(entry.get('sha256') or '').strip().lower()
                for entry in community_fields.get('community_mods', [])
            }
            for card_id, existing_source in ports.COMMUNITY_CARD_SOURCES().items():
                source_hash = ports._community_source_hash(existing_source).lower()
                if source_hash and source_hash in selected_hashes and isinstance(existing_source, dict):
                    card_mod_sources[card_id] = {
                        'filename': source_hash,
                        'name': existing_source.get('name') or 'Community Mod',
                        'sort_name': existing_source.get('sort_name') or existing_source.get('name') or 'Community Mod',
                        'is_vanilla': False,
                        'is_community': True,
                    }
        draw_probabilities = ports.same_type_draw_probabilities(set(allowed_card_ids))
        card_disables, mod_disables = {}, {}
        disable_indexes = {'card': card_disables, 'mod': mod_disables}
        for position, row in enumerate(disable_rows):
            index = disable_indexes.get(row.get('content_type'))
            if index is not None:
                index.setdefault(row.get('content_id'), []).append((position, row))
        shared_card_ids = ports.ALL_MOD_SHARED_CARD_IDS() if mod_disables else ()
        result = {}
        for def_id, card_def in ports.CARD_DEFS().items():
            source = card_mod_sources.get(def_id, {})
            card_disable_rows = card_disables.get(def_id, ())
            if mod_disables and def_id not in shared_card_ids:
                mod_rows = mod_disables.get(source.get('filename'))
                if mod_rows:
                    # A card's first reason and first expiry depend on the original row order.
                    card_disable_rows = sorted((*card_disable_rows, *mod_rows)) if card_disable_rows else mod_rows
            image_url = str(getattr(card_def, 'image_url', '') or getattr(card_def, 'image', '') or '')
            upgraded_image_url = str(getattr(card_def, 'upgraded_image_url', '') or getattr(card_def, 'upgraded_image', '') or '')
            card_payload = {
                'id': card_def.id,
                'visible_in_current_loadout': def_id in allowed_card_ids,
                'temporarily_disabled': bool(card_disable_rows),
                'temporary_disable_reason': next((row.get('reason') for _, row in card_disable_rows if row.get('reason')), ''),
                'temporary_disable_until': next((row.get('expires_at') for _, row in card_disable_rows if row.get('expires_at')), None),
                'temporary_disable_scopes': sorted({str(row.get('scope_mode') or 'all') for _, row in card_disable_rows}),
                'name_en': card_def.name_en,
                'name_cn': card_def.name_cn,
                'source_mod_filename': source.get('filename', ''),
                'source_mod_name': source.get('name', ''),
                'source_mod_name_cn': source.get('name_cn', ''),
                'source_mod_name_en': source.get('name_en', ''),
                'source_mod_name_i18n': source.get('name_i18n', {}),
                'source_mod_sort_name': source.get('sort_name', ''),
                'source_mod_is_vanilla': bool(source.get('is_vanilla', False)),
                'source_mod_is_community': bool(source.get('is_community', False)),
                'source_mod_memberships': shared_card_memberships.get(def_id, []),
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
                'response_title': getattr(card_def, 'response_title', ''),
                'response_content': getattr(card_def, 'response_content', ''),
                'effects': card_def.effects,
                'scripts': getattr(card_def, 'scripts', {}) or {},
                'v2_events': getattr(card_def, 'v2_events', {}) or {},
                'damage': getattr(card_def, 'damage', 0),
                'hits': getattr(card_def, 'hits', 1),
                'copy_count': getattr(card_def, 'copy_count', 0),
                'swift_value': getattr(card_def, 'swift_value', 0),
                'magic_swift_value': getattr(card_def, 'magic_swift_value', 0),
                'charge_value': getattr(card_def, 'charge_value', 0),
                'power_value': getattr(card_def, 'power_value', 0),
                'fission_level': getattr(card_def, 'fission_level', 1),
                'fusion_level': getattr(card_def, 'fusion_level', 1),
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
            resource = getattr(card_def, 'v2_resource', {}) or {}
            resource_id = resource.get('id')
            if resource_id and resource_id != def_id:
                card_payload['resource_id'] = resource_id
            if getattr(card_def, 'v2_mod_id', ''):
                card_payload['v2_mod_id'] = getattr(card_def, 'v2_mod_id', '')
                card_payload['v2_resource'] = resource
            card_payload.update(ports.card_text(def_id, card_payload))
            result[def_id] = card_payload
        # Only bundled card data is eligible, regardless of the request session.
        # An official selection can still contain community rows in the global registry.
        gzip_public_catalog = (
            community_fields.get('mod_source') == 'official'
            and _PUBLIC_CARD_CATALOG_PARAMS.issuperset(request.args)
            and not ports.COMMUNITY_CARD_SOURCES().keys() & result.keys()
        )
        return ports._public_data_cache_put(
            'cards', cache_key, result, gzip_public_catalog=gzip_public_catalog,
        )


    @app.route('/api/opening-events')
    def api_opening_events():
        try:
            ports.reload_mod_card_defs()
        except Exception as exc:
            ports.admin_event('error', f'failed to reload mod card defs: {exc}')
        cache_key = (ports.current_mods_signature(), ports._public_data_query_key())
        cached_response = ports._public_data_cache_get('opening_events', cache_key)
        if cached_response is not None:
            return cached_response
        try:
            community_fields, community_mod = ports.resolve_community_loadout(request.args)
        except Exception as exc:
            return ports._json_error(str(exc), 400)
        disabled_mods = request.args.get('disabled_mods', '')
        _, loadout = _build_catalog_loadout(ports, disabled_mods, community_fields, community_mod)
        allowed_card_ids = loadout['allowed_card_ids']
        events = []
        for event_id in sorted(ports.GameEngine().OPENING_EVENTS.keys()):
            events.append(ports.event_text(event_id, dict(ports.GameEngine().OPENING_EVENTS[event_id])))
        registries = getattr(loadout.get('v2_loadout'), 'registries', {}) if loadout.get('v2_loadout') is not None else {}
        for resource in (registries.get('opening_events') or {}).values():
            payload = ports.v2_opening_event_payload(resource)
            if payload:
                events.append(payload)
        registry_payload = ports.v2_registry_payload(loadout.get('v2_loadout'))
        return ports._public_data_cache_put('opening_events', cache_key, {
            'events': events,
            'magic_pool': [],
            **registry_payload,
        })


    @app.route('/api/mods')
    def api_mods():
        summary_only = str(request.args.get('summary', '')).strip().lower() in {'1', 'true', 'yes'}
        runtime_rows = ports.active_content_disables('any')
        cache_key = (
            ports.current_mods_signature(),
            ports._public_data_query_key(),
            ports._public_data_disable_key(runtime_rows),
        )
        cached_response = ports._public_data_cache_get('mods', cache_key)
        if cached_response is not None:
            return cached_response
        mods = ports.load_all_mods()
        runtime_mod_rows = {}
        for row in runtime_rows:
            if row.get('content_type') == 'mod':
                runtime_mod_rows.setdefault(str(row.get('content_id')), []).append(row)
        shared_payloads = {}
        # The built-in card serializer uses card.id unchanged. Pack only the first shared row.
        use_card_models = _uses_standard_mod_serializers(mods)
        use_summary_projection = summary_only and use_card_models
        for mod in mods:
            shared_cards = mod.cards if use_card_models else mod.to_dict(include_validation=False).get('cards', []) or []
            for card in shared_cards:
                card_id = card.id if use_card_models else str(card.get('legacy_id') or card.get('id') or '')
                if card_id in ports.ALL_MOD_SHARED_CARD_IDS() and card_id not in shared_payloads:
                    shared_payloads[card_id] = copy.deepcopy(card.to_dict() if use_card_models else card)
        result = []
        for mod in mods:
            d = _standard_mod_summary(mod) if use_summary_projection else mod.to_dict(include_validation=True)
            d['filename'] = mod.filename
            d['is_vanilla'] = mod.filename == ports.VANILLA_MOD_FILENAME()
            d['category'] = ports.mod_category(mod)
            runtime_disable = runtime_mod_rows.get(mod.filename, [])
            design_locked = mod.filename in ports.DESIGN_LOCKED_MOD_FILENAMES()
            d['hard_locked'] = design_locked
            d['temporarily_disabled'] = bool(runtime_disable) or design_locked
            d['temporary_disable_reason'] = (
                ports.DESIGN_LOCKED_MOD_REASON() if design_locked and not runtime_disable
                else next((row.get('reason') for row in runtime_disable if row.get('reason')), '')
            )
            d['temporary_disable_until'] = next((row.get('expires_at') for row in runtime_disable if row.get('expires_at')), None)
            d['temporary_disable_scopes'] = sorted({str(row.get('scope_mode') or 'all') for row in runtime_disable})
            cards = list(d.get('cards') or [])
            existing_ids = {str(card.get('legacy_id') or card.get('id') or '') for card in cards}
            shared_ids = []
            for card_id in ports.ALL_MOD_SHARED_CARD_IDS():
                if card_id not in existing_ids and card_id in shared_payloads:
                    cards.append(copy.deepcopy(shared_payloads[card_id]))
                if card_id in shared_payloads:
                    shared_ids.append(card_id)
            d['cards'] = cards
            d['cards_count'] = len(cards)
            d['shared_card_ids'] = sorted(shared_ids)
            if getattr(mod, 'format_version', 1) == 2:
                d['content_hash'] = getattr(mod, 'content_hash', '') or getattr(mod, 'validation_hash', '')
                if hasattr(mod, 'resource_counts'):
                    d['resource_counts'] = mod.resource_counts()
            d['card_type_counts'] = {
                card_type: sum(1 for card in cards if str(card.get('card_type') or '') == card_type and int(card.get('count', 0) or 0) > 0)
                for card_type in ports.REQUIRED_CARD_TYPES()
            }
            if summary_only:
                summary_keys = {
                    'format_version', 'info', 'manifest', 'errors', 'warnings',
                    'validation_hash', 'content_hash', 'resource_counts', 'filename',
                    'is_vanilla', 'category', 'temporarily_disabled',
                    'temporary_disable_reason', 'temporary_disable_until',
                    'temporary_disable_scopes', 'cards_count', 'shared_card_ids',
                    'card_type_counts',
                }
                d = {key: value for key, value in d.items() if key in summary_keys}
            result.append(d)
        return ports._public_data_cache_put('mods', cache_key, result)


    @app.route('/api/community-mods')
    def api_community_mods():
        try:
            # 索引带 30s 缓存，但冷缓存时是一次 R2 网络读，不能堵事件循环。
            index = ports.run_off_event_loop(ports.get_community_index())
            mods = index.get('mods', []) if isinstance(index, dict) else []
            user_id, username = ports._current_account_identity()
            visible_mods = []
            for item in mods:
                if not isinstance(item, dict):
                    continue
                row = dict(item)
                owner_user_id = str(row.get('uploader_user_id') or '').strip()
                owner_name = str(row.get('uploader_name') or '').strip()
                can_manage = False
                if user_id and owner_user_id and owner_user_id == str(user_id):
                    can_manage = True
                elif user_id and not owner_user_id and owner_name.lower() == str(username or '').strip().lower():
                    can_manage = True
                if ports._current_account_can_manage_all_community_mods():
                    can_manage = True
                row.pop('uploader_user_id', None)
                row.pop('key', None)
                row['can_manage'] = can_manage
                visible_mods.append(row)
            return jsonify({'success': True, 'mods': visible_mods, 'authenticated': bool(user_id)})
        except Exception as exc:
            ports.admin_event('error', f'community mods index failed: {exc}')
            return jsonify({'success': False, 'mods': [], 'error': str(exc)})


    @app.route('/api/community-mods/upload-url', methods=['POST'])
    def api_community_mod_upload_url():
        user_id, _, auth_error = ports._require_account_json()
        if auth_error:
            return auth_error
        ip = ports._client_ip()
        if (
            ports._rate_limited(ip, 'community_upload_url')
            or not ports.rate_limiter(f'community-upload:user:{user_id}', limit=3, window=60)
            or not ports.rate_limiter('community-upload:server', limit=30, window=60)
        ):
            return ports._json_error('上传过于频繁，请稍后再试', 429)
        data = request.get_json(silent=True) or {}
        filename = str(data.get('filename') or '').strip()
        if not filename.lower().endswith(('.json', '.gtnmod')):
            return ports._json_error('只允许上传 .json 或 .gtnmod 文件')
        try:
            expected_size = int(data.get('size_bytes'))
        except (TypeError, ValueError):
            return ports._json_error('缺少有效的文件大小')
        try:
            result = ports.create_presigned_mod_upload(
                filename,
                expected_size=expected_size,
                uploader_user_id=user_id,
                receipt_secret=ports.app().config['SECRET_KEY'],
            )
            return jsonify({'success': True, **result})
        except Exception as exc:
            ports.record_r2_failure('upload_url', exc)
            ports.admin_event('error', f'create community upload url failed: {exc}')
            return ports._json_error(str(exc), 500 if isinstance(exc, ports.R2ConfigError()) else 400)


    @app.route('/api/community-mods/register', methods=['POST'])
    def api_community_mod_register():
        user_id, username, auth_error = ports._require_account_json()
        if auth_error:
            return auth_error
        ip = ports._client_ip()
        if ports._rate_limited(ip, 'community_register'):
            return ports._json_error('登记过于频繁，请稍后再试', 429)
        data = request.get_json(silent=True) or {}
        public_url = str(data.get('public_url') or '').strip()
        key = str(data.get('key') or '').strip()
        upload_receipt = str(data.get('upload_receipt') or '').strip()
        replace_sha256 = str(data.get('replace_sha256') or '').strip()
        uploader_name = username
        if not public_url or not key or not upload_receipt:
            return ports._json_error('缺少 key、public_url 或 upload_receipt')
        try:
            result = ports.run_off_event_loop(
                ports.register_community_mod(),
                public_url,
                key,
                uploader_name,
                uploader_user_id=user_id,
                replace_sha256=replace_sha256,
                upload_receipt=upload_receipt,
                receipt_secret=ports.app().config['SECRET_KEY'],
            )
            if not result.get('success'):
                ports.record_r2_failure('register_validation', result.get('errors') or result.get('error') or '')
            status = 200 if result.get('success') else 400
            return jsonify(result), status
        except Exception as exc:
            ports.record_r2_failure('register', exc)
            ports.admin_event('error', f'register community mod failed: {exc}')
            return ports._json_error(str(exc), 500 if isinstance(exc, ports.R2ConfigError()) else 400)


    @app.route('/api/community-mods/<sha256>', methods=['DELETE'])
    def api_community_mod_delete(sha256):
        user_id, username, auth_error = ports._require_account_json()
        if auth_error:
            return auth_error
        ip = ports._client_ip()
        if ports._rate_limited(ip, 'community_delete'):
            return ports._json_error('操作过于频繁，请稍后再试', 429)
        try:
            result = ports.run_off_event_loop(
                ports.delete_community_mod(),
                sha256,
                uploader_user_id=user_id,
                uploader_name=username,
                allow_any=ports._current_account_can_manage_all_community_mods(),
            )
            if not result.get('success'):
                ports.record_r2_failure('delete', result.get('error', ''))
            status = 200 if result.get('success') else 400
            return jsonify(result), status
        except Exception as exc:
            ports.record_r2_failure('delete', exc)
            ports.admin_event('error', f'delete community mod failed: {exc}')
            return ports._json_error(str(exc), 500 if isinstance(exc, ports.R2ConfigError()) else 400)


    @app.route('/api/community-mods/validate-url', methods=['POST'])
    def api_community_mod_validate_url():
        _, _, auth_error = ports._require_account_json()
        if auth_error:
            return auth_error
        ip = ports._client_ip()
        if ports._rate_limited(ip, 'community_validate_url', limit=6, window=60):
            return ports._json_error('校验过于频繁，请稍后再试', 429)
        data = request.get_json(silent=True) or {}
        public_url = str(data.get('public_url') or '').strip()
        if not public_url:
            return ports._json_error('缺少 public_url')
        try:
            # 会去下载并校验整个 .gtnmod 包，属于网络 + CPU 重活，丢线程池。
            result = ports.run_off_event_loop(ports.validate_community_mod_url(), public_url)
            return jsonify({'success': result.get('ok', False), **result})
        except Exception as exc:
            ports.admin_event('error', f'validate community mod url failed: {exc}')
            return ports._json_error(str(exc), 500 if isinstance(exc, ports.R2ConfigError()) else 400)


    @app.route('/api/font-subsets/community', methods=['POST'])
    def api_community_font_subset():
        user_id, _, auth_error = ports._require_account_json()
        if auth_error:
            return auth_error
        ip = ports._client_ip()
        if (
            not ports.rate_limiter(f'community-font:user:{user_id}', limit=4, window=60)
            or not ports.rate_limiter(f'community-font:ip:{ip}', limit=12, window=60)
            or not ports.rate_limiter('community-font:server', limit=30, window=60)
        ):
            return ports._json_error('字体资源请求过于频繁，请稍后再试', 429)
        data = request.get_json(silent=True) or {}
        try:
            community_fields, community_mods = ports.resolve_community_loadout(data)
            if community_fields.get('mod_source') != 'community':
                return jsonify({'success': True, 'font_subset': {'url': '', 'missing_count': 0, 'warnings': []}})
            mod_datas = [
                getattr(mod, 'community_data', None)
                for mod in (community_mods or [])
                if getattr(mod, 'community_data', None) is not None
            ]
            max_font_mods = max(1, int(os.environ.get('MAX_COMMUNITY_FONT_MODS', '4')))
            if len(mod_datas) > max_font_mods:
                return ports._json_error(f'一次最多为 {max_font_mods} 个社区模组生成字体资源')
            subset_args = (
                mod_datas,
                community_fields.get('community_mod_hash', ''),
                True,
            )
            if ports.eventlet() is not None:
                from eventlet import tpool
                report = tpool.execute(ports.ensure_community_font_subset, *subset_args)
            else:
                report = ports.ensure_community_font_subset(*subset_args)
            return jsonify({'success': True, 'font_subset': report})
        except Exception as exc:
            ports.admin_event('error', f'community font subset failed: {exc}')
            return ports._json_error(str(exc), 500 if isinstance(exc, ports.R2ConfigError()) else 400)


    @app.route('/api/mod-studio/schema')
    def api_mod_studio_schema():
        """模组编辑器的唯一契约：运行时支持的全部逻辑 op。

    只读、不含敏感数据，但按 IP 限流，避免被当作免费接口刷。
    """

        ip = request.remote_addr or 'unknown'
        if ports._rate_limited(ip, 'mod_studio_schema', limit=60, window=300):
            return ports._json_error('请求过于频繁，请稍后再试', 429)
        from gtn.rules import official_statuses
        from mod_spec_v2 import (
            ATOMIC_OP_MACROS,
            ENGINE_ATOM_OPS,
            INTERNAL_HANDLERS,
            PUBLIC_ATOMS,
            VALID_LOGIC_OPS,
            _CORE_LOGIC_OPS,
        )

        curated = set(_CORE_LOGIC_OPS or set())
        valid = set(VALID_LOGIC_OPS or set())
        payload = {
            'success': True,
            'count': len(valid),
            'coreOps': sorted(curated),
            'engineAtoms': sorted(ENGINE_ATOM_OPS),
            'ops': sorted(valid),
            # Round 47 / 批次 AK：原子口径分层。公开原子 = 卡数据该写的步骤 op；
            # 内部处理器写出来是显式报错；宏写出来会被改写成规范 op。
            'publicAtoms': sorted(PUBLIC_ATOMS or ()),
            'internalHandlers': sorted(INTERNAL_HANDLERS or ()),
            'macros': dict(sorted((ATOMIC_OP_MACROS or {}).items())),
            # 只登记在引擎里、没进策展清单的原子：编辑器不必暴露给玩家
            'unregisteredAtoms': sorted(ENGINE_ATOM_OPS - curated),
            # Round 108 / 批次 DF：官方状态已内置（包内不再声明），编辑器/校验器要有一份同源表。
            'officialStatuses': [
                {
                    'id': item['id'],
                    'alias': item['alias'],
                    'name_zh': item['name_i18n']['zh'],
                    'name_en': item['name_i18n']['en'],
                    'desc_zh': item['desc_i18n']['zh'],
                    'desc_en': item['desc_i18n']['en'],
                    'color': item['color'],
                    'icon': item['icon'],
                    'stacking': item['stacking'],
                    'visible': item['visible'],
                    'package': item['package'],
                    'tags': list(item.get('tags') or ()),
                }
                for item in official_statuses.OFFICIAL_STATUSES
            ],
        }
        response = jsonify(payload)
        response.headers['Cache-Control'] = 'public, max-age=300'
        return response


    @app.route('/api/mod-studio/validate', methods=['POST'])
    def api_mod_studio_validate():
        """只校验、不执行：给编辑器做"结构 + 语义"检查。

    必须复用加载器的流程，否则官方包会被误判：
    先合并 locales，再用命名空间放行模式校验（见 mod_loader.load_v2_mod_from_data）。
    """

        ip = request.remote_addr or 'unknown'
        if ports._rate_limited(ip, 'mod_studio_validate', limit=120, window=300):
            return ports._json_error('请求过于频繁，请稍后再试', 429)
        # 上限 256 KB：官方包 mod.json 最大 94 KB，编辑器还会把 locales/*.json 一起发过来
        # （最大包合计约 140 KB），所以 128 KB 会误伤原版包。
        # 耗时随体积近似线性：128 KB ≈ 30 ms、256 KB ≈ 65 ms、512 KB ≈ 130 ms；
        # 校验跑在 tpool 线程里，不阻塞对局消息。将来社区模组更大时改这一行即可。
        if request.content_length and request.content_length > 256 * 1024:
            return ports._json_error(
                '模组数据过大（上限 256 KB）。官方最大包约 140 KB（含四语言）；'
                '若你在校验完整社区模组，请先在编辑器里按卡校验，或联系管理员放宽上限。',
                413,
            )
        data = request.get_json(force=True, silent=True)
        if not isinstance(data, dict):
            return ports._json_error('请求体必须是模组 JSON 对象', 400)
        from mod_loader import apply_mod_locales
        from gtn.content.mod_validation import validate_mod_v2

        def run_validation():
            localized = apply_mod_locales(data)
            return validate_mod_v2(localized, source='mod_studio', allow_reserved_namespaces=True)

        # 校验是同步 CPU 工作。eventlet 单线程下直接跑会阻塞同一 worker 上的对局消息，
        # 所以丢进线程池（与 /api/community-mods/font-subset 的做法一致）。
        try:
            from eventlet import tpool
            validation = tpool.execute(run_validation)
        except ImportError:
            validation = run_validation()
        return jsonify({
            'success': not validation.errors,
            'errors': list(validation.errors or []),
            'warnings': list(validation.warnings or []),
            'contentHash': getattr(validation, 'content_hash', ''),
        })


    @app.route('/api/mods/save', methods=['POST'])
    def api_mods_save():
        _, _, auth_error = ports._require_staff_account_json()
        if auth_error:
            return auth_error
        data = request.get_json(force=True)
        if not data:
            return jsonify({'success': False, 'error': 'invalid data'}), 400
        if data.get('format_version') != 2:
            return jsonify({'success': False, 'errors': ['只接受 GTN Mod Spec v2（format_version 必须为 2）'], 'warnings': []}), 400
        from gtn.content.mod_validation import validate_mod_v2
        validation = validate_mod_v2(data, source='api_mods_save', allow_reserved_namespaces=True)
        if validation.errors:
            return jsonify({'success': False, 'errors': validation.errors, 'warnings': validation.warnings}), 400
        data = validation.normalized
        mods_dir = os.path.join(os.path.dirname(os.path.abspath(ports.host_file())), 'mods')
        manifest = data.get('manifest') if isinstance(data.get('manifest'), dict) else {}
        requested_name = data.get('filename') or os.path.basename(str(data.get('filepath') or f"{manifest.get('id') or 'new_mod'}.json"))
        safe_name = os.path.basename(requested_name).strip() or 'new_mod.json'
        if not safe_name.endswith('.json'):
            safe_name += '.json'
        try:
            os.makedirs(mods_dir, exist_ok=True)
            with open(os.path.join(mods_dir, safe_name), 'w', encoding='utf-8') as f:
                json.dump(data, f, ensure_ascii=False, indent=2)
            from mod_loader import invalidate_mod_cache
            invalidate_mod_cache()
            ports.reload_mod_card_defs(force=True)
            return jsonify({'success': True, 'warnings': validation.warnings})
        except Exception as e:
            return jsonify({'success': False, 'error': str(e)}), 500

    return {
        'api_cards': api_cards,
        'api_opening_events': api_opening_events,
        'api_mods': api_mods,
        'api_community_mods': api_community_mods,
        'api_community_mod_upload_url': api_community_mod_upload_url,
        'api_community_mod_register': api_community_mod_register,
        'api_community_mod_delete': api_community_mod_delete,
        'api_community_mod_validate_url': api_community_mod_validate_url,
        'api_community_font_subset': api_community_font_subset,
        'api_mod_studio_schema': api_mod_studio_schema,
        'api_mod_studio_validate': api_mod_studio_validate,
        'api_mods_save': api_mods_save,
    }
