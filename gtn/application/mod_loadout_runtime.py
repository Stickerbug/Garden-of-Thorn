"""Host mod loadout orchestration and runtime content filtering.

The composition root owns its registries, loader, cache, and lock. Borrow them
at their original use sites; this module neither creates a store nor installs
anything. Existing host policy and invocation seams are supplied as callables.
"""
from __future__ import annotations

from collections.abc import Callable, Mapping, MutableMapping, Set
from dataclasses import dataclass
from datetime import datetime
from typing import TYPE_CHECKING, Any, Protocol, TypedDict

if TYPE_CHECKING:
    from cards import CardDef
    from mod_loader import Mod, V2Mod
    from mod_loadout_v2 import LoadoutResult


Payload = dict[str, Any]
CommunityEntry = dict[str, str]
CommunitySource = str | dict[str, str | float]
ContentDisableRow = dict[str, Any]


class ContentDisableCache(TypedDict):
    ts: float
    rows: list[ContentDisableRow]


class ContentDisableLock(Protocol):
    def acquire(self, blocking: bool = True, timeout: float = -1) -> bool: ...

    def release(self) -> None: ...


class RuntimeDisabledContent(TypedDict):
    rows: list[ContentDisableRow]
    cards: set[str]
    mods: set[str]


class ResolveDisabledMods(Protocol):
    def __call__(self, data: object, fallback: object = None,
                 require_explicit: bool = False) -> list[str]: ...


class BuildModLoadout(Protocol):
    def __call__(self, disabled_mods: object = None,
                 community_mod: Mod | V2Mod | list[Mod | V2Mod] | tuple[Mod | V2Mod, ...] | None = None,
                 community_hash: str = '', community_mods: list[Mod | V2Mod] | None = None,
                 runtime_mode: str | None = None, match_mode: str | None = None) -> Payload: ...


@dataclass(frozen=True)
class ModLoadoutPorts:
    """App-owned resources, repositories, policies and late-bound operations."""

    card_defs: Callable[[], MutableMapping[str, CardDef]]
    community_card_sources: Callable[[], MutableMapping[str, CommunitySource]]
    content_disable_cache: Callable[[], ContentDisableCache]
    content_disable_lock: Callable[[], ContentDisableLock]
    content_disable_lock_timeout: Callable[[], float]
    content_disable_cache_seconds: Callable[[], float]
    wait_acquire: Callable[[ContentDisableLock, float], bool]
    db_available: Callable[[], bool]
    list_content_disables: Callable[[], list[ContentDisableRow]]
    now: Callable[[], float]
    parse_isoformat: Callable[[str], datetime]
    admin_event: Callable[[str, str], None]
    error_card_id: Callable[[], str]
    shared_card_ids: Callable[[], Set[str]]
    builtin_setup_card_ids: Callable[[], Set[str]]
    vanilla_mod_filename: Callable[[], str]
    required_card_types: Callable[[], tuple[str, ...]]
    draft_ratio: Callable[[], Mapping[str, int]]
    card_def_type: Callable[[], type[CardDef]]
    apply_card_i18n_defaults: Callable[[MutableMapping[str, CardDef]], None]
    deepcopy_names: Callable[[dict[str, str]], dict[str, str]]
    load_all_mods: Callable[[], list[Mod | V2Mod]]
    sort_mods_for_display: Callable[[list[Mod | V2Mod]], list[Mod | V2Mod]]
    mod_category: Callable[[Mod | V2Mod], str]
    normalize_community_mod_entries: Callable[[object], list[CommunityEntry]]
    normalize_community_hash: Callable[[object], str]
    normalize_mod_source: Callable[[object], str]
    community_combined_hash: Callable[[list[CommunityEntry]], str]
    community_combined_names: Callable[[list[CommunityEntry]], str]
    reload_mod_card_defs: Callable[[], object]
    load_community_mod: Callable[[str, str], Mod | V2Mod]
    normalize_disabled_mods: Callable[[object], list[str]]
    normalize_pvp_match_mode: Callable[[object], str]
    player_match_mode: Callable[[Payload], str]
    pvp_match_mode_parts: Callable[[str], tuple[str, str, str]]
    normalize_card_flags: Callable[[list[object]], set[str]]
    normalize_card_flag: Callable[[str], str]
    build_v2_loadout: Callable[[list[Mod | V2Mod]], LoadoutResult]
    sha256_json: Callable[[Payload], str]

    # Existing host override points used across loadout operations.
    resolve_community_loadout: Callable[[Payload | None], tuple[Payload, list[Mod | V2Mod]]]
    runtime_disabled_content: Callable[[str | None], RuntimeDisabledContent]
    apply_runtime_content_filter: Callable[[set[str], str | None], set[str]]
    resolve_disabled_mods_payload: ResolveDisabledMods
    build_mod_loadout: Callable[[], BuildModLoadout]


def _community_source_hash(source):
    if isinstance(source, dict):
        return str(source.get('hash') or '').strip()
    return str(source or '').strip()


def _community_source_uploaded_at(source):
    if isinstance(source, dict):
        return str(source.get('uploaded_at') or '').strip()
    return ''


def _community_source_upload_order(source):
    if isinstance(source, dict):
        try:
            return float(source.get('upload_order') or 0)
        except Exception:
            return 0.0
    return 0.0


def _v2_int(value, default=0):
    try:
        return int(value)
    except Exception:
        return default


def _v2_card_type(value):
    text = str(value or '').strip().lower()
    return {
        'attack': 'thorn',
        'skill': 'bloom',
        'equipment': 'root',
        'counter': 'guard',
        'thorn': 'thorn',
        'bloom': 'bloom',
        'root': 'root',
        'guard': 'guard',
    }.get(text, 'bloom')


def _v2_card_name_from_id(card_id):
    path = str(card_id or '').split(':')[-1]
    return ' '.join(part.capitalize() for part in path.replace('/', '_').split('_') if part) or str(card_id or 'Card')


def has_mod_loadout_payload(data):
    if not isinstance(data, dict):
        return False
    return any(key in data for key in (
        'disabled_mods',
        'mod_source',
        'community_mod_url',
        'community_mod_hash',
        'community_mod_name',
        'community_mods',
    ))


class ModLoadoutRuntime:
    """One host-owned runtime; dependencies are borrowed through the ports."""

    def __init__(self, ports: ModLoadoutPorts) -> None:
        self._ports = ports

    def _community_request_fields(self, data):
        data = data or {}
        community_mods = self._ports.normalize_community_mod_entries(data.get('community_mods'))
        if not community_mods:
            legacy_url = str(data.get('community_mod_url') or '').strip()
            legacy_hash = self._ports.normalize_community_hash(data.get('community_mod_hash'))
            if legacy_url and legacy_hash:
                community_mods = [{
                    'public_url': legacy_url,
                    'sha256': legacy_hash,
                    'name': str(data.get('community_mod_name') or '').strip()[:80],
                }]
        source = self._ports.normalize_mod_source(data.get('mod_source'))
        if community_mods:
            source = 'community'
        combined_hash = self._ports.community_combined_hash(community_mods)
        return {
            'mod_source': source,
            'community_mods': community_mods,
            'community_mod_url': community_mods[0]['public_url'] if len(community_mods) == 1 else '',
            'community_mod_hash': combined_hash,
            'community_mod_name': self._ports.community_combined_names(community_mods),
        }

    def _community_upload_order(self, value):
        text = str(value or '').strip()
        if not text:
            return 0.0
        try:
            if text.endswith('Z'):
                text = text[:-1] + '+00:00'
            return self._ports.parse_isoformat(text).timestamp()
        except Exception:
            return 0.0

    def merge_community_mod_to_card_defs(self, mod):
        if not mod:
            return []
        mod_hash = getattr(mod, 'community_sha256', '') or ''
        uploaded_at = getattr(mod, 'community_uploaded_at', '') or ''
        upload_order = self._community_upload_order(uploaded_at) or self._ports.now()
        mod_name = mod.info.name if getattr(mod, 'info', None) and mod.info.name else 'Community Mod'
        merged = []
        for mc in mod.cards:
            if not mc.id or mc.id == self._ports.error_card_id():
                continue
            existing_source = self._ports.community_card_sources().get(mc.id)
            existing_hash = _community_source_hash(existing_source)
            if existing_hash and existing_hash != mod_hash:
                existing_order = (
                    _community_source_upload_order(existing_source)
                    or self._community_upload_order(_community_source_uploaded_at(existing_source))
                )
                if existing_order > upload_order:
                    continue
            self._ports.card_defs()[mc.id] = mc.to_card_def()
            self._ports.community_card_sources()[mc.id] = {
                'hash': mod_hash,
                'url': getattr(mod, 'community_url', '') or '',
                'uploaded_at': uploaded_at,
                'upload_order': upload_order,
                'name': mod_name,
                'sort_name': mod_name,
            }
            merged.append(mc.id)
        if merged:
            self._ports.apply_card_i18n_defaults(self._ports.card_defs())
        return merged

    def resolve_community_loadout(self, data):
        fields = self._community_request_fields(data)
        if fields['mod_source'] != 'community':
            return fields, []
        if not fields['community_mods']:
            raise ValueError('缺少社区模组 URL 或 hash')
        self._ports.reload_mod_card_defs()
        loaded_mods = []
        normalized_entries = []
        for entry in fields['community_mods']:
            mod = self._ports.load_community_mod(entry['public_url'], entry['sha256'])
            if entry.get('uploaded_at') and not getattr(mod, 'community_uploaded_at', ''):
                mod.community_uploaded_at = entry.get('uploaded_at')
            self.merge_community_mod_to_card_defs(mod)
            name = entry.get('name') or (mod.info.name if mod.info and mod.info.name else 'Community Mod')
            normalized_entries.append({
                'public_url': entry['public_url'],
                'sha256': entry['sha256'],
                'name': name,
                'uploaded_at': getattr(mod, 'community_uploaded_at', '') or entry.get('uploaded_at', ''),
            })
            loaded_mods.append(mod)
        fields['community_mods'] = normalized_entries
        fields['community_mod_hash'] = self._ports.community_combined_hash(normalized_entries)
        fields['community_mod_url'] = normalized_entries[0]['public_url'] if len(normalized_entries) == 1 else ''
        fields['community_mod_name'] = self._ports.community_combined_names(normalized_entries)
        return fields, loaded_mods

    def invalidate_content_disable_cache(self):
        if not self._ports.wait_acquire(
            self._ports.content_disable_lock(),
            self._ports.content_disable_lock_timeout(),
        ):
            self._ports.admin_event('error', 'content disable cache invalidate lock timed out')
            return
        try:
            self._ports.content_disable_cache()['ts'] = 0.0
            self._ports.content_disable_cache()['rows'] = []
        finally:
            self._ports.content_disable_lock().release()

    def active_content_disables(self, mode=None, force=False):
        if not self._ports.db_available():
            return []
        now = self._ports.now()
        if not self._ports.wait_acquire(
            self._ports.content_disable_lock(),
            self._ports.content_disable_lock_timeout(),
        ):
            self._ports.admin_event('error', 'content disable cache read lock timed out')
            rows = [dict(row) for row in (self._ports.content_disable_cache().get('rows') or [])]
        else:
            try:
                if force or now - float(self._ports.content_disable_cache().get('ts') or 0) >= self._ports.content_disable_cache_seconds():
                    try:
                        self._ports.content_disable_cache()['rows'] = self._ports.list_content_disables()
                        self._ports.content_disable_cache()['ts'] = now
                    except Exception as exc:
                        self._ports.admin_event('error', f'content disable load failed: {exc}')
                rows = [dict(row) for row in (self._ports.content_disable_cache().get('rows') or [])]
            finally:
                self._ports.content_disable_lock().release()
        scope = str(mode or '').strip().lower()
        if scope == 'any':
            return rows
        if not scope:
            return [row for row in rows if row.get('scope_mode') == 'all']
        return [row for row in rows if row.get('scope_mode') in ('all', scope)]

    def runtime_disabled_content(self, mode=None):
        rows = self.active_content_disables(mode)
        return {
            'rows': rows,
            'cards': {str(row.get('content_id')) for row in rows if row.get('content_type') == 'card'},
            'mods': {str(row.get('content_id')) for row in rows if row.get('content_type') == 'mod'},
        }

    def runtime_disabled_mod_card_ids(self, mod_filenames):
        disabled = set(mod_filenames or [])
        result = set()
        if not disabled:
            return result
        for mod in self._ports.load_all_mods():
            if mod.filename not in disabled:
                continue
            result.update(
                card.id for card in mod.cards
                if card.id in self._ports.card_defs() and card.id not in self._ports.shared_card_ids()
            )
        return result

    def apply_runtime_content_filter(self, card_ids, mode=None):
        allowed = set(card_ids or [])
        disabled = self._ports.runtime_disabled_content(mode)
        allowed.difference_update(disabled['cards'])
        allowed.difference_update(self.runtime_disabled_mod_card_ids(disabled['mods']))
        if self._ports.vanilla_mod_filename() in disabled['mods']:
            allowed.difference_update(self._ports.builtin_setup_card_ids())
        return allowed

    def runtime_card_pool_issue(self, card_ids, mode='1v1'):
        if mode not in ('1v1', '2v2'):
            return ''
        counts = {card_type: 0 for card_type in self._ports.required_card_types()}
        for card_id in set(card_ids or []):
            card_def = self._ports.card_defs().get(card_id)
            if not card_def or card_def.card_type not in counts:
                continue
            counts[card_def.card_type] += max(0, int(getattr(card_def, 'count', 0) or 0))
        missing = [
            f'{card_type} {counts.get(card_type, 0)}/{required}'
            for card_type, required in self._ports.draft_ratio().items()
            if counts.get(card_type, 0) < required
        ]
        return '临时停用后牌池不足：' + '，'.join(missing) if missing else ''

    def get_enabled_mod_card_type_counts(self, disabled_mods=None):
        disabled = set(self._ports.normalize_disabled_mods(disabled_mods))
        counts = {card_type: 0 for card_type in self._ports.required_card_types()}
        has_enabled_mod = False
        for mod in self._ports.load_all_mods():
            if mod.errors:
                continue
            if mod.filename in disabled:
                continue
            has_enabled_mod = True
            if getattr(mod, 'format_version', 1) == 2:
                for card in getattr(mod, 'registries', {}).get('cards', []) or []:
                    data = card.to_dict() if hasattr(card, 'to_dict') else dict(card or {})
                    card_type = _v2_card_type(data.get('card_type', data.get('type', 'bloom')))
                    if _v2_int(data.get('count', data.get('weight', 3)), 3) > 0 and card_type in counts:
                        counts[card_type] += 1
            else:
                for card in mod.cards:
                    if card.id in self._ports.card_defs() and card.count > 0 and card.card_type in counts:
                        counts[card.card_type] += 1
        if has_enabled_mod and 'Sewage' in self._ports.shared_card_ids() and 'Sewage' in self._ports.card_defs():
            counts['bloom'] += 1
        return counts

    def has_required_mod_card_types(self, disabled_mods=None):
        counts = self.get_enabled_mod_card_type_counts(disabled_mods)
        return all(counts.get(card_type, 0) > 0 for card_type in self._ports.required_card_types())

    def ensure_valid_disabled_mods(self, disabled_mods=None):
        disabled = set(self._ports.normalize_disabled_mods(disabled_mods))
        if not self.has_required_mod_card_types(disabled):
            disabled.discard(self._ports.vanilla_mod_filename())
        return sorted(disabled)

    def get_allowed_card_ids(self, disabled_mods=None):
        disabled = set(self.ensure_valid_disabled_mods(disabled_mods))
        allowed = {self._ports.error_card_id()}
        if self._ports.vanilla_mod_filename() not in disabled:
            allowed.update(self._ports.builtin_setup_card_ids())
        for mod in self._ports.load_all_mods():
            if mod.errors:
                continue
            if mod.filename in disabled:
                continue
            for card in mod.cards:
                if card.id in self._ports.card_defs():
                    allowed.add(card.id)
        if len(allowed) > 1:
            allowed.update(card_id for card_id in self._ports.shared_card_ids() if card_id in self._ports.card_defs())
        return allowed

    def get_card_mod_sources(self, disabled_mods=None, include_all_installed=False):
        # include_all_installed（图鉴/导出工具口径）：全部已安装模组的来源都保留。
        # 无参调用会走 ensure_valid_disabled_mods(None)——其默认把设计锁定包
        # （数值重做中停用）视为禁用，这些模组的卡会拿不到来源、前端归到 unknown。
        if include_all_installed:
            disabled = set()
        else:
            disabled = set(self.ensure_valid_disabled_mods(disabled_mods))
        sources = {}
        for mod in self._ports.load_all_mods():
            if mod.errors or mod.filename in disabled:
                continue
            info = mod.info
            mod_name = info.name if info and info.name else mod.filename
            mod_name_cn = info.name_cn if info and getattr(info, 'name_cn', '') else mod_name
            mod_name_en = info.name_en if info and getattr(info, 'name_en', '') else mod_name
            mod_name_i18n = self._ports.deepcopy_names(getattr(info, 'name_i18n', {}) or {}) if info else {}
            mod_sort_name = mod_name or mod.filename
            for card in mod.cards:
                if card.id in self._ports.card_defs():
                    sources[card.id] = {
                        'filename': mod.filename,
                        'name': mod_name,
                        'name_cn': mod_name_cn,
                        'name_en': mod_name_en,
                        'name_i18n': mod_name_i18n,
                        'sort_name': mod_sort_name,
                        'is_vanilla': mod.filename == self._ports.vanilla_mod_filename(),
                    }
        return sources

    def entertainment_mod_filenames(self):
        return {
            mod.filename
            for mod in self._ports.load_all_mods()
            if not mod.errors and self._ports.mod_category(mod) == 'entertainment'
        }

    def disabled_entertainment_mod_filenames(self, disabled_mods=None):
        disabled = set(self._ports.normalize_disabled_mods(disabled_mods))
        return self.entertainment_mod_filenames().intersection(disabled)

    def hidden_disabled_entertainment_card_ids(self, disabled_mods=None):
        disabled_entertainment = self.disabled_entertainment_mod_filenames(disabled_mods)
        if not disabled_entertainment:
            return set()
        hidden = set()
        visible_elsewhere = set()
        for mod in self._ports.load_all_mods():
            if mod.errors:
                continue
            card_ids = {card.id for card in mod.cards if card.id in self._ports.card_defs()}
            if mod.filename in disabled_entertainment:
                hidden.update(card_ids)
            else:
                visible_elsewhere.update(card_ids)
        return hidden.difference(visible_elsewhere)

    def get_all_mod_shared_card_memberships(self, excluded_mod_filenames=None):
        excluded = set(excluded_mod_filenames or [])
        memberships = {card_id: [] for card_id in self._ports.shared_card_ids()}
        for mod in self._ports.sort_mods_for_display(self._ports.load_all_mods()):
            if mod.errors or mod.filename in excluded:
                continue
            info = mod.info
            mod_name = info.name if info and info.name else mod.filename
            mod_name_cn = info.name_cn if info and getattr(info, 'name_cn', '') else mod_name
            mod_name_en = info.name_en if info and getattr(info, 'name_en', '') else mod_name
            mod_name_i18n = self._ports.deepcopy_names(getattr(info, 'name_i18n', {}) or {}) if info else {}
            entry = {
                'key': 'vanilla' if mod.filename == self._ports.vanilla_mod_filename() else mod.filename,
                'filename': mod.filename,
                'name': mod_name,
                'name_cn': mod_name_cn,
                'name_en': mod_name_en,
                'name_i18n': mod_name_i18n,
                'sort_name': mod_name or mod.filename,
                'is_vanilla': mod.filename == self._ports.vanilla_mod_filename(),
                'is_community': False,
            }
            for card_id in memberships:
                memberships[card_id].append(dict(entry))
        return memberships

    def register_v2_loadout_cards(self, v2_loadout):
        registered = []
        if not v2_loadout or not getattr(v2_loadout, 'ok', False):
            return registered
        cards = getattr(v2_loadout, 'registries', {}).get('cards', {}) or {}
        for card_id, resource in cards.items():
            if not isinstance(resource, dict):
                continue
            runtime_id = str(resource.get('legacy_id') or resource.get('runtime_id') or card_id)
            cost = resource.get('cost') if isinstance(resource.get('cost'), dict) else {}
            flags = self._ports.normalize_card_flags(resource.get('flags', []) if isinstance(resource.get('flags', []), list) else [])
            if isinstance(resource.get('tags'), list):
                for tag in resource.get('tags') or []:
                    tag_text = str(tag)
                    if tag_text.startswith('gtn:'):
                        tag_text = tag_text.split(':', 1)[1]
                    flags.add(self._ports.normalize_card_flag(tag_text))
            card_def = self._ports.card_def_type()(
                id=runtime_id,
                name_en=str(resource.get('name_en') or resource.get('name') or _v2_card_name_from_id(card_id)),
                name_cn=str(resource.get('name_cn') or resource.get('name') or resource.get('name_en') or _v2_card_name_from_id(card_id)),
                cost_e=_v2_int(resource.get('cost_e', cost.get('e', 0)), 0),
                cost_m=_v2_int(resource.get('cost_m', cost.get('m', 0)), 0),
                card_type=_v2_card_type(resource.get('card_type', resource.get('type', 'bloom'))),
                count=max(0, _v2_int(resource.get('count', resource.get('weight', 3)), 3)),
                quality=str(resource.get('quality') or 'Common'),
                description=str(resource.get('description') or resource.get('description_cn') or ''),
                effect_text=str(resource.get('effect_text') or resource.get('effect_text_cn') or ''),
                name_i18n=dict(resource.get('name_i18n') or {}) if isinstance(resource.get('name_i18n'), dict) else {},
                description_i18n=dict(resource.get('description_i18n') or {}) if isinstance(resource.get('description_i18n'), dict) else {},
                effect_text_i18n=dict(resource.get('effect_text_i18n') or {}) if isinstance(resource.get('effect_text_i18n'), dict) else {},
                flags=flags,
                trigger_cost_e=_v2_int(resource.get('trigger_cost_e', -1), -1),
                trigger_cost_m=_v2_int(resource.get('trigger_cost_m', 0), 0),
                trigger_effect_text=str(resource.get('trigger_effect_text') or ''),
                trigger_effect_text_i18n=dict(resource.get('trigger_effect_text_i18n') or {}) if isinstance(resource.get('trigger_effect_text_i18n'), dict) else {},
                response_trigger=str(resource.get('response_trigger') or ''),
                effects=[],
                scripts={},
                response_title=str(resource.get('response_title') or ''),
                response_content=str(resource.get('response_content') or ''),
                response_title_i18n=dict(resource.get('response_title_i18n') or {}) if isinstance(resource.get('response_title_i18n'), dict) else {},
                response_content_i18n=dict(resource.get('response_content_i18n') or {}) if isinstance(resource.get('response_content_i18n'), dict) else {},
                v2_events=resource.get('events') if isinstance(resource.get('events'), dict) else {},
                v2_resource=dict(resource),
                v2_mod_id=str(resource.get('_mod_id') or ''),
                image=str(resource.get('image') or ''),
                image_url=str(resource.get('image_url') or resource.get('image') or ''),
                upgraded_image=str(resource.get('upgraded_image') or ''),
                upgraded_image_url=str(resource.get('upgraded_image_url') or resource.get('upgraded_image') or ''),
                copy_count=_v2_int(resource.get('copy_count', 0), 0),
                swift_value=_v2_int(resource.get('swift_value', 0), 0),
                magic_swift_value=_v2_int(resource.get('magic_swift_value', 0), 0),
                charge_value=max(0, _v2_int(resource.get('charge_value', 0), 0)),
                fission_level=max(1, _v2_int(resource.get('fission_level', _v2_int(resource.get('fission_count', 0), 0) + 1), 1)),
                fusion_level=max(1, _v2_int(resource.get('fusion_level', resource.get('fusion_multiplier', 1)), 1)),
                damage=_v2_int(resource.get('damage', 0), 0),
                hits=_v2_int(resource.get('hits', 1), 1),
                ui_effect_size=str(resource.get('ui_effect_size') or ''),
            )
            self._ports.card_defs()[runtime_id] = card_def
            registered.append(runtime_id)
        if registered:
            self._ports.apply_card_i18n_defaults(self._ports.card_defs())
        return registered

    def build_mod_loadout(
        self,
        disabled_mods=None,
        community_mod=None,
        community_hash='',
        community_mods=None,
        runtime_mode=None,
        match_mode=None,
    ):
        mods = self._ports.load_all_mods()
        preferred_disabled = set(self._ports.normalize_disabled_mods(disabled_mods))
        disabled = set(preferred_disabled)
        automatically_disabled = set()
        if self._ports.normalize_pvp_match_mode(match_mode).startswith('ranked_'):
            ranked_entertainment = {
                mod.filename
                for mod in mods
                if not mod.errors and self._ports.mod_category(mod) == 'entertainment'
            }
            automatically_disabled = ranked_entertainment.difference(disabled)
            disabled.update(ranked_entertainment)
        counts = {card_type: 0 for card_type in self._ports.required_card_types()}
        has_enabled_official_mod = False
        for mod in mods:
            if mod.errors or mod.filename in disabled:
                continue
            has_enabled_official_mod = True
            for card in mod.cards:
                if card.id in self._ports.card_defs() and card.count > 0 and card.card_type in counts:
                    counts[card.card_type] += 1
        if has_enabled_official_mod and 'Sewage' in self._ports.shared_card_ids() and 'Sewage' in self._ports.card_defs():
            counts['bloom'] += 1
        if not all(counts.get(card_type, 0) > 0 for card_type in self._ports.required_card_types()):
            disabled.discard(self._ports.vanilla_mod_filename())
            preferred_disabled.discard(self._ports.vanilla_mod_filename())
        disabled = sorted(disabled)
        disabled_set = set(disabled)
        runtime_disabled = self._ports.runtime_disabled_content(runtime_mode)
        import hashlib as _hl
        _h = _hl.sha256()
        active_mods = []
        entertainment_mods = []
        allowed_card_ids = {self._ports.error_card_id()}
        if self._ports.vanilla_mod_filename() not in disabled_set:
            allowed_card_ids.update(self._ports.builtin_setup_card_ids())
        v2_mods = []
        for mod in self._ports.sort_mods_for_display(mods):
            if mod.filename in disabled_set or mod.errors:
                continue
            active_mods.append(mod.info.name if mod.info else mod.filename)
            if self._ports.mod_category(mod) == 'entertainment':
                entertainment_mods.append(mod.filename)
            _h.update(f'{mod.filename}:{mod.validation_hash or ""}'.encode('utf-8'))
            if getattr(mod, 'format_version', 1) == 2:
                v2_mods.append(mod)
            for card in mod.cards:
                if card.id in self._ports.card_defs():
                    allowed_card_ids.add(card.id)
        selected_community_mods = []
        if community_mods is not None:
            selected_community_mods = list(community_mods or [])
        elif community_mod:
            selected_community_mods = list(community_mod) if isinstance(community_mod, (list, tuple)) else [community_mod]
        selected_community_mods.sort(key=lambda item: getattr(item, 'community_sha256', '') or '')
        selected_community_hashes = []
        for community_item in selected_community_mods:
            label = community_item.info.name if community_item.info and community_item.info.name else 'Community Mod'
            selected_hash = getattr(community_item, "community_sha256", "") or ''
            selected_community_hashes.append(selected_hash)
            active_mods.append(label)
            _h.update(f'community:{selected_hash}'.encode('utf-8'))
            if getattr(community_item, 'format_version', 1) == 2:
                v2_mods.append(community_item)
            for card in community_item.cards:
                if card.id in self._ports.card_defs():
                    allowed_card_ids.add(card.id)
        if community_hash and not selected_community_hashes:
            _h.update(f'community:{community_hash}'.encode('utf-8'))
        legacy_hash = _h.hexdigest()
        v2_loadout = self._ports.build_v2_loadout(v2_mods)
        if not v2_loadout.ok:
            raise ValueError('v2 模组组合错误: ' + '; '.join(v2_loadout.errors))
        v2_card_ids = self.register_v2_loadout_cards(v2_loadout)
        for card_id in v2_card_ids:
            allowed_card_ids.add(card_id)
        if active_mods:
            allowed_card_ids.update(card_id for card_id in self._ports.shared_card_ids() if card_id in self._ports.card_defs())
        allowed_card_ids = self._ports.apply_runtime_content_filter(allowed_card_ids, runtime_mode)
        if v2_loadout.warnings:
            for warning in v2_loadout.warnings:
                print(f'[v2 loadout] {warning}')
        combined_loadout_hash = self._ports.sha256_json({
            'legacy_hash': legacy_hash,
            'v2_loadout_hash': v2_loadout.loadout_hash,
        })
        return {
            'disabled_mods': disabled,
            'preferred_disabled_mods': sorted(preferred_disabled),
            'automatically_disabled_mods': sorted(automatically_disabled),
            'mods_hash': legacy_hash,
            'loadout_hash': combined_loadout_hash,
            'v2_loadout_hash': v2_loadout.loadout_hash,
            'v2_load_order': v2_loadout.load_order,
            'v2_mod_hashes': v2_loadout.mod_hashes,
            'v2_ui_components': dict(v2_loadout.registries.get('ui_components') or {}),
            'v2_loadout': v2_loadout,
            'v2_tag_defs': dict(v2_loadout.registries.get('tags') or {}),
            'v2_status_defs': dict(v2_loadout.registries.get('statuses') or {}),
            'v2_opening_event_defs': dict(v2_loadout.registries.get('opening_events') or {}),
            'mods_list': active_mods,
            'entertainment_mods': sorted(entertainment_mods),
            'allowed_card_ids': allowed_card_ids,
            'runtime_disabled_content': runtime_disabled['rows'],
        }

    def apply_mod_loadout_to_player(
        self,
        player,
        loadout,
        community_fields=None,
        preferred_disabled_mods=None,
    ):
        community_fields = community_fields or {}
        player['disabled_mods'] = loadout['disabled_mods']
        if preferred_disabled_mods is None:
            player['preferred_disabled_mods'] = list(
                loadout.get('preferred_disabled_mods', loadout['disabled_mods'])
            )
        else:
            player['preferred_disabled_mods'] = list(
                self._ports.normalize_disabled_mods(preferred_disabled_mods)
            )
        player['mods_hash'] = loadout['mods_hash']
        player['loadout_hash'] = loadout['loadout_hash']
        player['v2_loadout_hash'] = loadout.get('v2_loadout_hash', '')
        player['v2_load_order'] = loadout.get('v2_load_order', [])
        player['v2_mod_hashes'] = loadout.get('v2_mod_hashes', {})
        player['v2_ui_components'] = loadout.get('v2_ui_components', {})
        player['v2_loadout'] = loadout.get('v2_loadout')
        player['v2_tag_defs'] = loadout.get('v2_tag_defs', {})
        player['v2_status_defs'] = loadout.get('v2_status_defs', {})
        player['v2_opening_event_defs'] = loadout.get('v2_opening_event_defs', {})
        player['mods_list'] = loadout['mods_list']
        player['entertainment_mods'] = list(loadout.get('entertainment_mods', []))
        player['allowed_card_ids'] = loadout['allowed_card_ids']
        player['mod_source'] = community_fields.get('mod_source', 'official')
        player['community_mod_url'] = community_fields.get('community_mod_url', '')
        player['community_mod_hash'] = community_fields.get('community_mod_hash', '')
        player['community_mod_name'] = community_fields.get('community_mod_name', '')
        player['community_mods'] = community_fields.get('community_mods', [])

    def resolve_mod_loadout_payload(self, data, fallback_payload=None, require_disabled_mods=False):
        payload = dict(fallback_payload or {})
        payload.update(dict(data or {}))
        disabled_fallback = (fallback_payload or {}).get('disabled_mods') if isinstance(fallback_payload, dict) else None
        disabled_mods = self._ports.resolve_disabled_mods_payload(
            data or {},
            fallback=disabled_fallback,
            require_explicit=require_disabled_mods,
        )
        community_fields, community_mod = self._ports.resolve_community_loadout(payload)
        loadout = self._ports.build_mod_loadout()(
            disabled_mods,
            community_mod=community_mod,
            community_hash=community_fields.get('community_mod_hash', ''),
            runtime_mode=payload.get('_runtime_mode') or payload.get('mode'),
            match_mode=payload.get('_match_mode') or payload.get('match_mode'),
        )
        return community_fields, loadout

    def player_mod_preference_payload(self, player, match_mode=None):
        player = player or {}
        canonical_match_mode = self._ports.normalize_pvp_match_mode(match_mode or self._ports.player_match_mode(player))
        engine_mode, _, _ = self._ports.pvp_match_mode_parts(canonical_match_mode)
        return {
            'disabled_mods': list(
                player.get('preferred_disabled_mods', player.get('disabled_mods', [])) or []
            ),
            'mod_source': player.get('mod_source', 'official') or 'official',
            'community_mods': list(player.get('community_mods', []) or []),
            'community_mod_url': player.get('community_mod_url', '') or '',
            'community_mod_hash': player.get('community_mod_hash', '') or '',
            'community_mod_name': player.get('community_mod_name', '') or '',
            '_runtime_mode': engine_mode,
            '_match_mode': canonical_match_mode,
        }
