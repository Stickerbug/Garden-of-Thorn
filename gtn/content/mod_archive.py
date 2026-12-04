"""Shared entry and card-art lookup for bundled and community GTNMOD archives."""

import posixpath
from collections.abc import Iterable, Mapping
from typing import Any


GTNMOD_ASSET_DIRS = ('assets/cards', 'assets/card-art', 'card-art', 'cards')
GTNMOD_ASSET_EXTS = ('.svg', '.webp', '.png', '.jpg', '.jpeg')


def safe_zip_member(name: str) -> str:
    normalized = posixpath.normpath(str(name or '').replace('\\', '/')).lstrip('/')
    if not normalized or normalized == '.' or normalized.startswith('../') or '/..' in normalized:
        return ''
    return normalized


def archive_member_lookup(names: Iterable[str]) -> dict[str, str]:
    members = (safe_zip_member(name) for name in names)
    return {member.lower(): member for member in members}


def find_mod_document(members: Mapping[str, str]) -> str:
    return members.get('mod.json', '')


def card_art_reference(card: Mapping[str, Any], field: str = 'image') -> str:
    assets = card.get('assets')
    declared = assets.get(field) if isinstance(assets, dict) else None
    return str(declared or card.get(f'{field}_url') or card.get(field) or '').strip()


def find_card_art_member(reference: str, members: Mapping[str, str]) -> str:
    if not reference:
        return ''
    member = members.get(safe_zip_member(reference).lower())
    if not member or not member.lower().endswith(GTNMOD_ASSET_EXTS):
        raise ValueError(f'图片引用无法解析: {reference}')
    return member
