from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Dict, Set

from gtn.rules.card_flags import normalize_card_flag, normalize_card_flags


def _integer(value: Any, default: int) -> int:
    try:
        return int(value)
    except (TypeError, ValueError, OverflowError):
        return default


def _card_type(value: Any) -> str:
    text = str(value or '').strip().lower()
    if text in ('thorn', 'bloom', 'root', 'guard'):
        return text
    return {'attack': 'thorn', 'skill': 'bloom', 'equipment': 'root', 'counter': 'guard'}.get(text, 'bloom')


@dataclass
class CardDef:
    id: str
    name_en: str
    name_cn: str
    cost_e: int
    cost_m: int
    card_type: str
    count: int
    quality: str
    description: str
    effect_text: str
    flags: Set[str] = field(default_factory=set)
    trigger_cost_e: int = -1
    trigger_effect_text: str = ''
    response_trigger: str = ''
    effects: List[dict] = field(default_factory=list)
    scripts: Dict[str, Any] = field(default_factory=dict)
    response_title: str = ''
    response_content: str = ''
    v2_events: Dict[str, Any] = field(default_factory=dict)
    v2_resource: Dict[str, Any] = field(default_factory=dict)
    v2_mod_id: str = ''
    image: str = ''
    image_url: str = ''
    upgraded_image: str = ''
    upgraded_image_url: str = ''
    copy_count: int = 0
    swift_value: int = 0
    magic_swift_value: int = 0
    heavy_value: int = 0
    charge_value: int = 0
    fission_level: int = 1
    fusion_level: int = 1
    damage: int = 0
    hits: int = 1
    trigger_cost_m: int = 0
    ui_effect_size: str = ''
    name_i18n: Dict[str, str] = field(default_factory=dict)
    description_i18n: Dict[str, str] = field(default_factory=dict)
    effect_text_i18n: Dict[str, str] = field(default_factory=dict)
    trigger_effect_text_i18n: Dict[str, str] = field(default_factory=dict)
    response_title_i18n: Dict[str, str] = field(default_factory=dict)
    response_content_i18n: Dict[str, str] = field(default_factory=dict)

    @classmethod
    def from_resource(cls, resource: dict[str, Any]) -> CardDef:
        """Compile a validated package or a patched loadout card."""
        resource_id = str(resource.get('id') or '')
        runtime_id = str(resource.get('legacy_id') or resource.get('runtime_id') or resource_id).strip()
        name_en = str(resource.get('name_en') or resource.get('name') or '')
        if not name_en:
            path = resource_id.rsplit(':', 1)[-1].replace('/', '_')
            name_en = ' '.join(part.capitalize() for part in path.split('_') if part) or resource_id or 'Card'
        name_cn = str(resource.get('name_cn') or resource.get('name') or name_en)
        cost = resource.get('cost')
        cost = cost if isinstance(cost, dict) else {}
        flags = normalize_card_flags(resource.get('flags') if isinstance(resource.get('flags'), list) else [])
        tags = resource.get('tags')
        if isinstance(tags, list):
            flags.update(normalize_card_flag(str(tag).removeprefix('gtn:')) for tag in tags)
        events = resource.get('events')

        def number(key: str, default: int = 0) -> int:
            return _integer(resource.get(key, default), default)

        def localized(key: str) -> dict[str, str]:
            value = resource.get(key)
            return dict(value) if isinstance(value, dict) else {}

        image = str(resource.get('image') or '')
        upgraded_image = str(resource.get('upgraded_image') or '')
        return cls(
            id=runtime_id,
            name_en=name_en,
            name_cn=name_cn,
            cost_e=number('cost_e', _integer(cost.get('e'), 0)),
            cost_m=number('cost_m', _integer(cost.get('m'), 0)),
            card_type=_card_type(resource.get('card_type', resource.get('type'))),
            count=max(0, number('count', _integer(resource.get('weight'), 3))),
            quality=str(resource.get('quality') or 'Common'),
            description=str(resource.get('description') or resource.get('description_cn') or ''),
            effect_text=str(resource.get('effect_text') or resource.get('effect_text_cn') or ''),
            flags=flags,
            trigger_cost_e=number('trigger_cost_e', -1),
            trigger_cost_m=number('trigger_cost_m'),
            trigger_effect_text=str(resource.get('trigger_effect_text') or ''),
            response_trigger=str(resource.get('response_trigger') or ''),
            response_title=str(resource.get('response_title') or ''),
            response_content=str(resource.get('response_content') or ''),
            v2_events=events if isinstance(events, dict) else {},
            v2_resource=dict(resource),
            v2_mod_id=str(resource.get('_mod_id') or ''),
            image=image,
            image_url=str(resource.get('image_url') or image),
            upgraded_image=upgraded_image,
            upgraded_image_url=str(resource.get('upgraded_image_url') or upgraded_image),
            copy_count=max(0, number('copy_count')),
            swift_value=max(0, number('swift_value')),
            magic_swift_value=max(0, number('magic_swift_value')),
            heavy_value=max(0, number('heavy_value')),
            charge_value=max(0, number('charge_value')),
            fission_level=max(1, number('fission_level', number('fission_count') + 1)),
            fusion_level=max(1, number('fusion_level', number('fusion_multiplier', 1))),
            damage=number('damage'),
            hits=number('hits', 1),
            ui_effect_size=str(resource.get('ui_effect_size') or '').strip(),
            name_i18n=localized('name_i18n'),
            description_i18n=localized('description_i18n'),
            effect_text_i18n=localized('effect_text_i18n'),
            trigger_effect_text_i18n=localized('trigger_effect_text_i18n'),
            response_title_i18n=localized('response_title_i18n'),
            response_content_i18n=localized('response_content_i18n'),
        )

    @property
    def display_name(self) -> str:
        try:
            from i18n import current_lang
            return self.name_en if current_lang() == 'en_US' else self.name_cn
        except Exception:
            return self.name_cn
