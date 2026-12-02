"""Shared entry and card-art lookup for bundled and community GTNMOD archives."""

import posixpath
from collections.abc import Iterable, Iterator, Mapping
from itertools import chain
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
    for name in ('mod.json', 'gtnmod.json'):
        if name in members:
            return members[name]
    for lowered, original in members.items():
        if lowered.endswith('.json') and '/' not in lowered:
            return original
    return ''


def card_art_reference(card: Mapping[str, Any]) -> str:
    explicit = str(card.get('image_url') or card.get('image') or '').strip()
    if explicit:
        return explicit
    assets = card.get('assets')
    if isinstance(assets, dict):
        return str(assets.get('image') or assets.get('card_image') or '').strip()
    return ''


def _candidate_asset_names(card: Mapping[str, Any]) -> Iterator[str]:
    seen = set()
    for key in ('legacy_id', 'runtime_id', 'id', 'name_en'):
        value = str(card.get(key) or '').strip()
        if not value:
            continue
        raw_id = value.split(':', 1)[-1]
        lowered = raw_id.lower()
        forms = {
            raw_id,
            raw_id.replace(' ', ''),
            raw_id.replace('_', ''),
            raw_id.replace('-', ''),
            lowered,
            lowered.replace(' ', ''),
            lowered.replace('_', ''),
            lowered.replace('-', ''),
        }
        for form in forms:
            if not form:
                continue
            for folder in GTNMOD_ASSET_DIRS:
                for ext in GTNMOD_ASSET_EXTS:
                    path = f'{folder}/{form}{ext}'
                    lookup_key = path.lower()
                    if lookup_key not in seen:
                        seen.add(lookup_key)
                        yield path


def find_card_art_member(
    card: Mapping[str, Any], explicit: str, members: Mapping[str, str],
) -> str:
    explicit_candidates = (explicit,) if explicit else ()
    for candidate in chain(explicit_candidates, _candidate_asset_names(card)):
        safe = safe_zip_member(candidate)
        if safe:
            member = members.get(safe.lower())
            if member:
                return member
    return ''
