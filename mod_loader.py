import json
import os
import sys
import base64
import copy
import hashlib
import mimetypes
import zipfile
from dataclasses import dataclass, field, fields
from typing import Dict, Iterator, List, Optional, Any

from gtn.content.card_definition import CardDef
from gtn.content.card_record_ids import card_record_id
from gtn.content.mod_archive import (
    GTNMOD_ASSET_DIRS,
    GTNMOD_ASSET_EXTS,
    archive_member_lookup,
    card_art_reference,
    find_card_art_member,
    find_mod_document,
    safe_zip_member,
)
from gtn.content.mod_i18n import SUPPORTED_LANGUAGES, apply_mod_locales, normalize_locale_code
from gtn.content.mod_validation import validate_owned_mod_v2

def _get_base_dir():
    if getattr(sys, 'frozen', False):
        return os.path.dirname(sys.executable)
    return os.path.dirname(os.path.abspath(__file__))

MODS_DIR = os.path.join(_get_base_dir(), 'mods')
VANILLA_MOD_FILENAME = 'Vanilla Cards.gtnmod'
GAME_VERSION = 'v0.5.17'
_MODS_CACHE_SIGNATURE = None
_MODS_CACHE: List['Mod'] = []

# Canonical display order for bundled mods. New bundled mods should be
# appended here so every list keeps the same stable order.
OFFICIAL_MOD_DISPLAY_ORDER = (
    VANILLA_MOD_FILENAME,
    'Garden Cards Addition.gtnmod',
    'Garden Cards DLC.gtnmod',
    'Factory Cards Addition.gtnmod',
    'Factory Cards DLC.gtnmod',
    'Desert Cards Addition.gtnmod',
    'Desert Cards DLC.gtnmod',
    'Jungle Cards Addition.gtnmod',
    'Jungle Cards DLC.gtnmod',
    'Ocean Cards Addition.gtnmod',
    'Void Card Addition.gtnmod',
    'Void Cards DLC.gtnmod',
    'Hel Cards Addition.gtnmod',
    'Sewers Cards Addition.gtnmod',
    'Sewers Cards DLC.gtnmod',
    'Arctic Cards Addition.gtnmod',
    'Jurassic Cards Addition.gtnmod',
    'Bio Cards Addition.gtnmod',
    'Bio Cards DLC.gtnmod',
)
_OFFICIAL_MOD_DISPLAY_RANK = {
    filename.casefold(): index for index, filename in enumerate(OFFICIAL_MOD_DISPLAY_ORDER)
}
MOD_CATEGORY_OFFICIAL = 'official'
MOD_CATEGORY_ENTERTAINMENT = 'entertainment'
VALID_MOD_CATEGORIES = {MOD_CATEGORY_OFFICIAL, MOD_CATEGORY_ENTERTAINMENT}


def normalize_mod_category(value):
    category = str(value or '').strip().lower()
    return category if category in VALID_MOD_CATEGORIES else MOD_CATEGORY_OFFICIAL


def is_dlc_mod_filename(value):
    filename = os.path.basename(str(getattr(value, 'filename', value) or '')).casefold()
    stem = os.path.splitext(filename)[0]
    tokens = stem.replace('-', ' ').replace('_', ' ').split()
    return 'dlc' in tokens


def mod_category(value):
    if is_dlc_mod_filename(value):
        return MOD_CATEGORY_ENTERTAINMENT
    info = getattr(value, 'info', None)
    manifest = getattr(value, 'manifest', None)
    raw = getattr(info, 'category', '') if info is not None else ''
    if not raw and manifest is not None:
        raw = getattr(manifest, 'category', '')
    return normalize_mod_category(raw)


def mod_display_order_key(value):
    filename = str(getattr(value, 'filename', value) or '').strip()
    normalized = filename.casefold()
    rank = _OFFICIAL_MOD_DISPLAY_RANK.get(normalized)
    if rank is not None:
        return (0, rank, '')
    return (1, len(OFFICIAL_MOD_DISPLAY_ORDER), normalized)


def sort_mods_for_display(mods):
    return sorted(list(mods or []), key=mod_display_order_key)

STATIC_MOD_ASSET_DIR = os.path.join(_get_base_dir(), 'static', 'assets', 'mod-card-art')
STATIC_MOD_ASSET_URL = '/static/assets/mod-card-art'
_MOD_ASSET_REGISTRY: Dict[str, dict] = {}


def _is_url_or_public_path(value: str) -> bool:
    text = str(value or '').strip()
    if _is_stale_mod_asset_url(text):
        return False
    return text.startswith(('http://', 'https://', 'data:image/', '/static/', '/api/'))


def _is_stale_mod_asset_url(value: str) -> bool:
    return str(value or '').strip().startswith('/api/mod-assets/')


def _gtnmod_paths() -> Iterator[str]:
    if os.path.isdir(MODS_DIR):
        with os.scandir(MODS_DIR) as entries:
            for entry in entries:
                if entry.name.lower().endswith('.gtnmod') and entry.is_file():
                    yield entry.path


def _gtnmod_asset_members(zf: zipfile.ZipFile) -> Iterator[str]:
    prefixes = tuple(f'{folder}/' for folder in GTNMOD_ASSET_DIRS)
    for raw_member in zf.namelist():
        member = safe_zip_member(raw_member)
        lowered = member.lower()
        if lowered.startswith(prefixes) and lowered.endswith(GTNMOD_ASSET_EXTS):
            yield member


def _gtnmod_package_key(filepath: str) -> str:
    try:
        digest = hashlib.sha256()
        with open(filepath, 'rb') as f:
            for chunk in iter(lambda: f.read(1024 * 1024), b''):
                digest.update(chunk)
        return digest.hexdigest()[:16]
    except OSError:
        return hashlib.sha256(os.path.abspath(filepath).encode('utf-8')).hexdigest()[:16]


def _gtnmod_asset_id(package_key: str, member: str) -> str:
    return hashlib.sha256(f'{package_key}|{member}'.encode('utf-8')).hexdigest()[:32]


def _register_gtnmod_asset(filepath: str, zf: zipfile.ZipFile, member: str, package_key: str) -> str:
    safe_member = safe_zip_member(member)
    if not safe_member:
        return ''
    asset_id = _gtnmod_asset_id(package_key, safe_member)
    mime, _ = mimetypes.guess_type(safe_member)
    if not mime:
        mime = 'image/svg+xml' if safe_member.lower().endswith('.svg') else 'application/octet-stream'
    _MOD_ASSET_REGISTRY[asset_id] = {
        'zip_path': filepath,
        'member': safe_member,
        'mime': mime,
        'filename': os.path.basename(safe_member),
    }
    static_url = _extract_gtnmod_asset_to_static(zf, safe_member, asset_id)
    if static_url:
        return static_url
    data_url = _gtnmod_asset_data_url(zf, safe_member, mime)
    if data_url:
        return data_url
    return f'/api/mod-assets/{asset_id}'


def _extract_gtnmod_asset_to_static(zf: zipfile.ZipFile, member: str, asset_id: str) -> str:
    ext = os.path.splitext(member)[1].lower()
    if ext not in GTNMOD_ASSET_EXTS:
        return ''
    filename = f'{asset_id}{ext}'
    target = os.path.join(STATIC_MOD_ASSET_DIR, filename)
    try:
        os.makedirs(STATIC_MOD_ASSET_DIR, exist_ok=True)
        if not os.path.exists(target) or os.path.getsize(target) <= 0:
            data = zf.read(member)
            with open(target, 'wb') as f:
                f.write(data)
        return f'{STATIC_MOD_ASSET_URL}/{filename}'
    except Exception:
        return ''


def _gtnmod_asset_data_url(zf: zipfile.ZipFile, member: str, mime: str) -> str:
    ext = os.path.splitext(member)[1].lower()
    if ext not in GTNMOD_ASSET_EXTS:
        return ''
    try:
        data = zf.read(member)
        encoded = base64.b64encode(data).decode('ascii')
        return f'data:{mime};base64,{encoded}'
    except Exception:
        return ''


def get_mod_asset(asset_id: str) -> Optional[dict]:
    requested = str(asset_id or '').strip()
    entry = _MOD_ASSET_REGISTRY.get(requested)
    if not entry:
        entry = _find_gtnmod_asset_entry(requested)
    if not entry:
        return None
    try:
        with zipfile.ZipFile(entry['zip_path'], 'r') as zf:
            data = zf.read(entry['member'])
    except Exception:
        entry = _find_gtnmod_asset_entry(requested)
        if not entry:
            return None
        try:
            with zipfile.ZipFile(entry['zip_path'], 'r') as zf:
                data = zf.read(entry['member'])
        except Exception:
            return None
    return {
        'data': data,
        'mime': entry.get('mime') or 'application/octet-stream',
        'filename': entry.get('filename') or 'asset',
    }


def _find_gtnmod_asset_entry(asset_id: str) -> Optional[dict]:
    requested = str(asset_id or '').strip()
    if not requested:
        return None
    for filepath in _gtnmod_paths():
        package_key = _gtnmod_package_key(filepath)
        try:
            with zipfile.ZipFile(filepath, 'r') as zf:
                for member in _gtnmod_asset_members(zf):
                    candidate_id = _gtnmod_asset_id(package_key, member)
                    if candidate_id != requested:
                        continue
                    _register_gtnmod_asset(filepath, zf, member, package_key)
                    return _MOD_ASSET_REGISTRY.get(candidate_id)
        except Exception:
            continue
    return None


def _read_gtnmod_locales(zf: zipfile.ZipFile, member_lookup: Dict[str, str]) -> Dict[str, dict]:
    locales: Dict[str, dict] = {}
    for lang in SUPPORTED_LANGUAGES:
        member = member_lookup.get(f'locales/{lang}.json')
        if not member:
            continue
        try:
            document = json.loads(zf.read(member).decode('utf-8-sig'))
        except Exception:
            continue
        if isinstance(document, dict):
            locales[lang] = document
    return locales


def _resolve_gtnmod_asset(filepath: str, zf: zipfile.ZipFile, member_lookup: Dict[str, str],
                          package_key: str, value: str) -> str:
    if not value or _is_stale_mod_asset_url(value):
        return ''
    if _is_url_or_public_path(value):
        return value
    member = find_card_art_member(value, member_lookup)
    return _register_gtnmod_asset(filepath, zf, member, package_key)


def _attach_gtnmod_asset_urls(data: dict, filepath: str, zf: zipfile.ZipFile, member_lookup: Dict[str, str]) -> None:
    package_key = _gtnmod_package_key(filepath)

    def attach(card: dict):
        if not isinstance(card, dict):
            return
        for field in ('image', 'upgraded_image'):
            try:
                url = _resolve_gtnmod_asset(filepath, zf, member_lookup, package_key, card_art_reference(card, field))
            except ValueError as exc:
                raise ValueError(f"卡牌 {card.get('id')}.assets.{field}: {exc}") from exc
            if url:
                card[f'{field}_url'] = url
                card.setdefault(field, url)

    registries = data.get('registries') if isinstance(data.get('registries'), dict) else {}
    for card in registries.get('cards', []) if isinstance(registries.get('cards', []), list) else []:
        attach(card)


_CARD_DEF_FIELDS = tuple(item.name for item in fields(CardDef))


@dataclass
class ModCard(CardDef):
    """Catalogue row using the ID already published to game clients."""

    heal: int = 0
    draw: int = 0
    gain_e: int = 0
    gain_m: int = 0
    armor: int = 0
    dodge: int = 0
    poison: int = 0
    burn: int = 0
    trigger_effects: list[dict] = field(default_factory=list)

    @classmethod
    def from_resource(cls, resource: dict[str, Any]) -> 'ModCard':
        card = super().from_resource(resource)
        card.id = card_record_id(card.id)
        for key in ('heal', 'draw', 'gain_e', 'gain_m', 'armor', 'dodge', 'poison', 'burn'):
            setattr(card, key, resource.get(key, 0))
        card.v2_events = copy.deepcopy(card.v2_events)
        card.v2_resource = copy.deepcopy(card.v2_resource)
        return card

    def to_dict(self) -> dict:
        return {**vars(self), 'flags': list(self.flags)}

    def to_card_def(self) -> CardDef:
        # Installed packages are cached. Each definition owns its mutable data.
        definition = {key: getattr(self, key) for key in _CARD_DEF_FIELDS}
        definition['id'] = self.v2_resource.get('id', self.id)
        return CardDef(**copy.deepcopy(definition))


class ModEvent:
    def __init__(self, data: dict):
        self.id = data.get('id', 0)
        self.name_cn = data.get('name_cn', '')
        self.name_en = data.get('name_en', '')
        self.desc = data.get('desc', '')
        self.position = data.get('position', 3)
        self.effects = data.get('effects', [])
        self.params = data.get('params', {})

    def to_dict(self) -> dict:
        return {
            'id': self.id, 'name_cn': self.name_cn, 'name_en': self.name_en,
            'desc': self.desc, 'position': self.position,
            'effects': self.effects, 'params': self.params,
        }


class ModVariable:
    def __init__(self, data: dict):
        self.id = data.get('id', '')
        self.name = data.get('name', self.id)
        self.scope = data.get('scope', 'player')
        self.initial = data.get('initial', 0)
        self.desc = data.get('desc', '')

    def to_dict(self) -> dict:
        return {
            'id': self.id,
            'name': self.name,
            'scope': self.scope,
            'initial': self.initial,
            'desc': self.desc,
        }


class ModInfo:
    def __init__(self, data: dict):
        self.name = data.get('name', '')
        self.name_cn = data.get('name_cn', '')
        self.name_en = data.get('name_en', '') or data.get('name', '')
        self.version = data.get('version', '1.0.0')
        self.author = data.get('author', '')
        self.description = data.get('description', '')
        self.description_cn = data.get('description_cn', '') or data.get('description', '')
        self.description_en = data.get('description_en', '') or data.get('description', '')
        self.game_version = data.get('game_version', '')
        self.category = normalize_mod_category(data.get('category'))
        self.name_i18n = copy.deepcopy(data.get('name_i18n', {})) if isinstance(data.get('name_i18n'), dict) else {}
        self.description_i18n = copy.deepcopy(data.get('description_i18n', {})) if isinstance(data.get('description_i18n'), dict) else {}

    def to_dict(self) -> dict:
        return {
            'name': self.name, 'name_cn': self.name_cn, 'name_en': self.name_en,
            'version': self.version,
            'author': self.author, 'description': self.description,
            'description_cn': self.description_cn, 'description_en': self.description_en,
            'game_version': self.game_version,
            'category': self.category,
            'name_i18n': self.name_i18n, 'description_i18n': self.description_i18n,
        }


class Mod:
    def __init__(self, filepath: str):
        self.filepath = filepath
        self.filename = os.path.basename(filepath)
        self.format_version = 1
        self.editor: Dict[str, Any] = {}
        self.info: Optional[ModInfo] = None
        self.cards: List[ModCard] = []
        self.events: List[ModEvent] = []
        self.variables: List[ModVariable] = []
        self.custom_statuses: List[dict] = []
        self.custom_tags: List[dict] = []
        self.scripts: Dict[str, Any] = {}
        self.errors: List[str] = []
        self.warnings: List[str] = []
        self.validation_hash = ''
        self.enabled = True

    def to_dict(self, include_validation: bool = False) -> dict:
        data = {
            'format_version': self.format_version,
            'editor': self.editor,
            'info': self.info.to_dict() if self.info else {},
            'cards': [c.to_dict() for c in self.cards],
            'events': [e.to_dict() for e in self.events],
            'variables': [v.to_dict() for v in self.variables],
            'custom_statuses': self.custom_statuses,
            'custom_tags': self.custom_tags,
            'scripts': self.scripts,
        }
        if include_validation:
            data['errors'] = list(self.errors)
            data['warnings'] = list(self.warnings)
            data['validation_hash'] = self.validation_hash
        return data


class V2Manifest:
    def __init__(self, data: dict):
        self.data = dict(data or {})
        self.id = self.data.get('id', '')
        self.name = self.data.get('name', '')
        self.version = self.data.get('version', '')
        self.api_version = self.data.get('api_version', '')
        self.author = self.data.get('author', '')
        self.description = self.data.get('description', '')
        self.category = normalize_mod_category(self.data.get('category'))

    def to_dict(self) -> dict:
        return dict(self.data)


class V2Resource:
    def __init__(self, registry: str, data: dict):
        self.registry = registry
        self.data = dict(data or {})
        self.id = self.data.get('id', '')

    def to_dict(self) -> dict:
        return dict(self.data)


class V2Mod(Mod):
    def __init__(self, filepath: str):
        super().__init__(filepath)
        self.format_version = 2
        self.manifest: Optional[V2Manifest] = None
        self.registries: Dict[str, List[V2Resource]] = {}
        self.patches: List[dict] = []
        self.compatibility: List[dict] = []
        self.event_hooks: List[dict] = []
        self.content_hash = ''
        self.locales: Dict[str, dict] = {}

    def resource_counts(self) -> dict:
        return {key: len(value) for key, value in self.registries.items()}

    def to_dict(self, include_validation: bool = False) -> dict:
        data = {
            'format_version': 2,
            'manifest': self.manifest.to_dict() if self.manifest else {},
            'registries': {
                key: [resource.to_dict() for resource in resources]
                for key, resources in self.registries.items()
            },
            'patches': self.patches,
            'compatibility': self.compatibility,
            'event_hooks': self.event_hooks,
            'content_hash': self.content_hash,
            'locales': copy.deepcopy(self.locales),
            'resource_counts': self.resource_counts(),
            'editor': self.editor,
            'info': self.info.to_dict() if self.info else {},
            'cards': [c.to_dict() for c in self.cards],
            'events': [e.to_dict() for e in self.events],
            'variables': [],
            'custom_statuses': self.custom_statuses,
            'custom_tags': self.custom_tags,
            'scripts': {},
        }
        if include_validation:
            data['errors'] = list(self.errors)
            data['warnings'] = list(self.warnings)
            data['validation_hash'] = self.validation_hash
        return data


def _v2_event_steps(event_def: Any) -> List[dict]:
    if isinstance(event_def, dict):
        steps = event_def.get('steps', [])
    else:
        steps = event_def
    return copy.deepcopy(steps) if isinstance(steps, list) else []


def load_v2_mod_from_data(data: dict, source: str = "memory", allow_reserved_namespaces: bool = False) -> V2Mod:
    mod = V2Mod(source or 'memory')
    if not isinstance(data, dict):
        mod.errors.append('模组根节点必须是对象')
        return mod
    if data.get('format_version') != 2:
        mod.errors.append('只接受 GTN Mod Spec v2（format_version 必须为 2）')
        return mod
    validation = validate_owned_mod_v2(
        apply_mod_locales(data),
        allow_reserved_namespaces=allow_reserved_namespaces,
    )
    mod.errors = validation.errors
    mod.warnings = validation.warnings
    mod.validation_hash = validation.content_hash
    mod.content_hash = validation.content_hash
    normalized = validation.normalized
    mod.editor = normalized.get('editor', {}) if isinstance(normalized.get('editor', {}), dict) else {}
    manifest_data = normalized.get('manifest') if isinstance(normalized.get('manifest'), dict) else {}
    mod.locales = copy.deepcopy(normalized.get('locales', {})) if isinstance(normalized.get('locales'), dict) else {}
    mod.manifest = V2Manifest(manifest_data)
    if manifest_data:
        mod.info = ModInfo({
            'name': manifest_data.get('name', ''),
            'name_cn': manifest_data.get('name_cn', ''),
            'name_en': manifest_data.get('name_en', '') or manifest_data.get('name', ''),
            'version': manifest_data.get('version', '1.0.0'),
            'author': manifest_data.get('author', ''),
            'description': manifest_data.get('description', ''),
            'description_cn': manifest_data.get('description_cn', '') or manifest_data.get('description', ''),
            'description_en': manifest_data.get('description_en', '') or manifest_data.get('description', ''),
            'game_version': manifest_data.get('api_version', ''),
            'name_i18n': manifest_data.get('name_i18n', {}),
            'description_i18n': manifest_data.get('description_i18n', {}),
            'category': manifest_data.get('category', MOD_CATEGORY_OFFICIAL),
        })
    registries = normalized.get('registries') if isinstance(normalized.get('registries'), dict) else {}
    for key, resources in registries.items():
        if not isinstance(resources, list):
            continue
        mod.registries[key] = [
            V2Resource(key, resource)
            for resource in resources
            if isinstance(resource, dict)
        ]
    for resource in mod.registries.get('cards', []):
        if resource.id:
            mod.cards.append(ModCard.from_resource(resource.data))
    for resource in mod.registries.get('opening_events', []):
        event_data = resource.to_dict()
        effects = _v2_event_steps((event_data.get('events') or {}).get('on_apply') if isinstance(event_data.get('events'), dict) else [])
        mod.events.append(ModEvent({
            'id': resource.id,
            'name_cn': event_data.get('name_cn', event_data.get('name', '')),
            'name_en': event_data.get('name_en', event_data.get('name', '')),
            'desc': event_data.get('desc', event_data.get('description', '')),
            'position': event_data.get('position', 3),
            'effects': effects,
            'params': event_data.get('params', {}),
        }))
    mod.custom_statuses = [resource.to_dict() for resource in mod.registries.get('statuses', [])]
    mod.custom_tags = [resource.to_dict() for resource in mod.registries.get('tags', [])]
    mod.patches = normalized.get('patches', []) if isinstance(normalized.get('patches', []), list) else []
    mod.compatibility = normalized.get('compatibility', []) if isinstance(normalized.get('compatibility', []), list) else []
    mod.event_hooks = normalized.get('event_hooks', []) if isinstance(normalized.get('event_hooks', []), list) else []
    return mod


def ensure_static_mod_assets() -> int:
    """启动兜底：重抽 static/assets/mod-card-art 里缺失的包内资产。

    反馈 #328：卡数据里的 image 是上次抽取后的 /static/assets/mod-card-art/
    URL——文件一旦丢失（清理/部署差异），URL 仍在但 404，卡面退化成灰底
    问号。注册时的惰性抽取救不了「数据已指向 static」的场景，这里按包
    全量核对一次。文件落盘统一走 _register_gtnmod_asset（内部 safe_member
    归一 + 摘要文件名 + 白名单后缀 + 目录创建，与运行时同一条安全管线）。
    """
    restored = 0
    for filepath in _gtnmod_paths():
        package_key = _gtnmod_package_key(filepath)
        try:
            with zipfile.ZipFile(filepath, 'r') as zf:
                for member in _gtnmod_asset_members(zf):
                    asset_id = _gtnmod_asset_id(package_key, member)
                    ext = os.path.splitext(member)[1].lower()
                    target = os.path.join(
                        STATIC_MOD_ASSET_DIR,
                        _hex_asset_filename(asset_id, ext),
                    )
                    if os.path.exists(target) and os.path.getsize(target) > 0:
                        continue
                    _register_gtnmod_asset(filepath, zf, member, package_key)
                    if os.path.exists(target) and os.path.getsize(target) > 0:
                        restored += 1
        except Exception:
            continue
    return restored


def _hex_asset_filename(asset_id: str, ext: str) -> str:
    if not asset_id or not all(ch in '0123456789abcdef' for ch in asset_id.lower()):
        return ''
    if ext not in GTNMOD_ASSET_EXTS:
        return ''
    return asset_id.lower() + ext


def load_mod(filepath: str, *, resolve_assets: bool = True) -> Mod:
    mod = V2Mod(filepath)
    if not filepath.lower().endswith('.gtnmod'):
        mod.errors.append('已安装模组必须是 .gtnmod 压缩包')
        return mod
    try:
        with zipfile.ZipFile(filepath, 'r') as zf:
            member_lookup = archive_member_lookup(zf.namelist())
            main_file = find_mod_document(member_lookup)
            if not main_file:
                mod.errors.append('GTNMOD包缺少根目录 mod.json')
                return mod
            data = json.loads(zf.read(main_file).decode('utf-8-sig'))
            if isinstance(data, dict) and data.get('format_version') == 2:
                package_locales = _read_gtnmod_locales(zf, member_lookup)
                inline_locales = data.get('locales') if isinstance(data.get('locales'), dict) else {}
                data['locales'] = {**inline_locales, **package_locales}
                if resolve_assets:
                    _attach_gtnmod_asset_urls(data, filepath, zf, member_lookup)
    except json.JSONDecodeError as e:
        mod.errors.append(f'JSON解析错误: {e}')
        return mod
    except zipfile.BadZipFile as e:
        mod.errors.append(f'GTNMOD压缩包读取失败: {e}')
        return mod
    except Exception as e:
        mod.errors.append(f'读取失败: {e}')
        return mod
    return load_v2_mod_from_data(data, source=filepath, allow_reserved_namespaces=True)


def load_base_card_defs(card_ids: tuple[str, ...]) -> dict[str, 'CardDef']:
    """Read the required Vanilla package without extracting artwork on import."""
    path = os.path.join(MODS_DIR, VANILLA_MOD_FILENAME)
    mod = load_mod(path, resolve_assets=False)
    if mod.errors:
        raise RuntimeError(f"Unable to load required Vanilla card package: {path}: {'; '.join(mod.errors)}")
    if not isinstance(mod, V2Mod) or mod.manifest.id != 'vanilla':
        raise RuntimeError(f"Expected the official Vanilla card package: {path}")

    available = {card.id: card for card in mod.cards}
    missing = [card_id for card_id in card_ids if card_id not in available]
    if missing:
        raise RuntimeError(f"Required Vanilla cards missing from {path}: {', '.join(missing)}")
    return {card_id: available[card_id].to_card_def() for card_id in card_ids}


def _mods_signature():
    if not os.path.isdir(MODS_DIR):
        return ()
    items = []
    for entry in os.scandir(MODS_DIR):
        if not entry.name.lower().endswith('.gtnmod') or not entry.is_file():
            continue
        try:
            stat = entry.stat()
            items.append((entry.name, stat.st_mtime_ns, stat.st_size))
        except OSError:
            items.append((entry.name, 0, 0))
    return tuple(sorted(items))


def mods_signature():
    """Public, cheap signature of the mods directory (changes on any edit)."""
    return _mods_signature()


def invalidate_mod_cache():
    global _MODS_CACHE_SIGNATURE, _MODS_CACHE
    _MODS_CACHE_SIGNATURE = None
    _MODS_CACHE = []


def load_all_mods(force: bool = False) -> List[Mod]:
    """Return every installed mod.

    The returned objects are **shared with the process-wide cache**: callers
    must treat them as read-only. Rebuilding the whole list (parse + deepcopy
    of 350+ cards) on every call used to cost ~35-400ms and showed up as
    multi-second stalls on the single eventlet loop, because login / mod
    settings / draft all called it several times per action. Callers that need
    to flip ``enabled`` (``get_enabled_mods``) shallow-copy first.
    """
    global _MODS_CACHE_SIGNATURE, _MODS_CACHE
    signature = _mods_signature()
    if not force and _MODS_CACHE_SIGNATURE == signature:
        return _MODS_CACHE
    mods = sort_mods_for_display(load_mod(path) for path in _gtnmod_paths())
    _MODS_CACHE_SIGNATURE = signature
    _MODS_CACHE = mods
    return mods


def get_enabled_mods() -> List[Mod]:
    # load_all_mods() hands out the shared cache, so copy the thin Mod wrappers
    # before flipping ``enabled`` (cards/registries stay shared and read-only).
    mods = [copy.copy(mod) for mod in load_all_mods()]
    try:
        import winreg
        key = winreg.OpenKey(winreg.HKEY_CURRENT_USER, r'Software\GardenOfThorn', 0, winreg.KEY_READ)
        disabled_list, _ = winreg.QueryValueEx(key, 'DisabledMods')
        winreg.CloseKey(key)
        disabled = set(disabled_list.split(',')) if disabled_list else set()
    except Exception:
        disabled = set()
    for mod in mods:
        if mod.filename in disabled:
            mod.enabled = False
    return mods


def get_active_mod_variables() -> List[dict]:
    variables = []
    for mod in get_enabled_mods():
        if not mod.enabled or mod.errors:
            continue
        for variable in mod.variables:
            variables.append(variable.to_dict())
    return variables


def merge_mod_cards_to_card_defs() -> List[str]:
    from cards import CARD_DEFS, ERROR_CARD_ID
    # CARD_DEFS is the global definition registry used for rendering, logs,
    # previews, images, and card lookup. It should contain every valid local
    # mod card; per-player/per-room mod selection is enforced separately by
    # allowed_card_ids when building draft/deck pools.
    mods = load_all_mods()
    active = [m for m in mods if not m.errors]
    for mod in mods:
        if mod.errors:
            print(f'[模组] 跳过模组 {mod.info.name if mod.info else mod.filename}，验证错误: {mod.errors}')
    merged = []
    for mod in active:
        for mc in mod.cards:
            if mc.id == ERROR_CARD_ID:
                continue
            card_def = mc.to_card_def()
            CARD_DEFS[mc.id] = card_def
            merged.append(mc.id)
        print(f'[模组] 已加载模组 {mod.info.name if mod.info else mod.filename}: {len(mod.cards)} 张卡牌')
    if merged:
        print(f'[模组] 共合并 {len(merged)} 张模组卡牌到 CARD_DEFS')
    else:
        print('[模组] 没有模组卡牌被合并（可能没有启用的模组，或所有模组都有验证错误）')
    return merged
