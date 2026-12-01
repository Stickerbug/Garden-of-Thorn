"""Resolve effective status layers, legacy names, and visible status fields."""

from types import MappingProxyType
from typing import Any, Dict, List, Optional

from cards import CARD_DEFS
from gtn.rules.runtime_inputs import card_event_declarations, valid_player_index


STATUS_PROJECTION_EVENT = "on_effective_status"

# Attribute names retained from both historical engine status maps.
STATUS_STORAGE_ATTRIBUTES = MappingProxyType({
    'poison': 'poison', '中毒': 'poison', 'p': 'poison',
    'burn': 'fire', 'fire': 'fire', '灼烧': 'fire', 'f': 'fire',
    'toxic': 'toxic', '淬毒': 'toxic',
    'dodge': 'dodge', '闪避': 'dodge',
    'vulnerable': 'vulnerable',
    'armor': 'armor',
    'equip_protection': 'equipment_protection',
    'equipment_protection': 'equipment_protection',
    '装备摧毁保护': 'equipment_protection', '装备保护': 'equipment_protection',
    'sluggish': 'sluggish', '迟缓': 'sluggish',
    'overload': 'overload', '超载': 'overload',
    'foresight': 'foresight', '预知': 'foresight',
    'fracture': 'fracture', '破损': 'fracture',
    'stagnation': 'stagnation', '滞留': 'stagnation',
    'blind': 'blind', '失明': 'blind',
    'heal_block': 'heal_block', '禁疗': 'heal_block',
    'attack_blocked': 'attack_blocked', '禁攻': 'attack_blocked',
    'attack_only': 'attack_only', '仅攻击': 'attack_only',
    'weakness': 'weakness', '虚弱': 'weakness',
    'bleed': 'bleed', '流血': 'bleed',
    'fragment': 'fragment_stacks', 'fragment_stacks': 'fragment_stacks', '碎片': 'fragment_stacks',
    'stunned': 'skip_turn', 'dizzy': 'skip_turn', 'skip_turn': 'skip_turn', '眩晕': 'skip_turn',
    'untargetable': 'untargetable', '无法选中': 'untargetable',
})

# Built-in fallbacks for the effective status projections.  A pack that owns a
# status may declare its own ``events.on_effective_status`` block; these tables
# keep the historical wording working for data that does not (yet) declare it.
_DEFAULT_STATUS_PROJECTIONS = {
    "blind": [{"player_status": "blind"}],
    "poison_coating": [{"player_status": "toxic"}],
    "toxic_poison": [{"custom_status": ["jungle:toxic_poison", "toxic_poison", "剧毒"]}],
}


STATUS_ALIAS_KEY = "status_aliases"


def status_alias_declarations(engine) -> List[dict]:
    """Every ``status_aliases`` block declared by card data.

    A block names one logical status family:

    ``role`` / ``canonical``
        the name the engine code and the storage use;
    ``aliases``
        alternative spellings other cards/tools may address (for example the
        Chinese name of the card that introduced the status);
    ``legacy``
        old serialised fields of the same status: ``active`` (bool flag),
        ``hits`` (consumed layers) and ``max`` (how many layers ``active``
        used to stand for).
    """
    cached = getattr(engine, "_status_alias_declarations", None)
    if isinstance(cached, list):
        return cached
    out: List[dict] = []
    try:
        card_defs = list(CARD_DEFS.values())
    except Exception:  # noqa: BLE001 - engine may run without the card table
        card_defs = []
    for card_def in card_defs:
        resource = getattr(card_def, "v2_resource", None)
        raw = resource.get(STATUS_ALIAS_KEY) if isinstance(resource, dict) else None
        if raw is None:
            raw = getattr(card_def, STATUS_ALIAS_KEY, None)
        if isinstance(raw, dict):
            out.append(raw)
        elif isinstance(raw, list):
            out.extend(item for item in raw if isinstance(item, dict))
    engine._status_alias_declarations = out
    return out


def status_alias_declaration(engine, key: Any) -> Optional[dict]:
    """The alias declaration matching a role name, canonical name or alias."""
    text = str(key or "").strip().lower()
    if not text:
        return None
    for declaration in status_alias_declarations(engine):
        role = str(declaration.get("role") or "").strip().lower()
        canonical = str(declaration.get("canonical") or "").strip().lower()
        matched = text == role or text == canonical
        for alias in declaration.get("aliases") or ():
            if text == str(alias).strip().lower():
                matched = True
        if matched:
            return declaration
    return None


def status_alias_names(declaration: dict) -> tuple:
    """``(canonical, names)``: the storage name and every readable spelling."""
    canonical = str(declaration.get("canonical") or declaration.get("role") or "").strip()
    names = [
        str(item).strip()
        for item in (declaration.get("aliases") or [])
        if str(item).strip()
    ]
    if canonical and canonical not in names:
        names.insert(0, canonical)
    return canonical, tuple(names)


def _status_projection_index(engine) -> Dict[str, List[dict]]:
    """Index the ``on_effective_status`` projections declared by card data.

    The index is per engine instance (card defs are global, but a room can be
    created after a mod reload) and maps ``status key -> declaration blocks``.
    """
    cached = getattr(engine, "_effective_status_index", None)
    if isinstance(cached, dict):
        return cached
    index: Dict[str, List[dict]] = {}
    try:
        card_defs = list(CARD_DEFS.values())
    except Exception:
        card_defs = []
    for card_def in card_defs:
        for declaration in card_event_declarations(card_def, STATUS_PROJECTION_EVENT):
            key = str(declaration.get("status") or "").strip().lower()
            if not key:
                continue
            index.setdefault(key, []).append(declaration)
    engine._effective_status_index = index
    return index


def _projection_source_value(engine, player_id: int, source: Any) -> int:
    """Resolve one declared status source to a non-negative layer count."""
    if not isinstance(source, dict):
        return 0
    custom = source.get("custom_status", source.get("custom_statuses"))
    if custom is None and "player_status" not in source and "attr" not in source:
        custom = source.get("status")
    if custom is not None:
        names = custom if isinstance(custom, (list, tuple, set)) else [custom]
        names = [str(name) for name in names if str(name or "")]
        if not names:
            return 0
        try:
            return max(0, int(engine._custom_status_value(player_id, *names) or 0))
        except Exception:
            return 0
    raw_attr = source.get("player_status", source.get("attr"))
    names = raw_attr if isinstance(raw_attr, (list, tuple, set)) else [raw_attr]
    for name in names:
        name = str(name or "")
        if name and hasattr(engine.players[player_id], name):
            try:
                return max(0, int(getattr(engine.players[player_id], name) or 0))
            except (TypeError, ValueError):
                continue
    return 0


def _combine_projection_sources(engine, player_id: int, declaration: dict) -> int:
    sources = declaration.get("sources")
    if not isinstance(sources, list):
        sources = []
    values = [_projection_source_value(engine, player_id, source) for source in sources]
    combine = str(declaration.get("combine") or "max").strip().lower()
    value = sum(values) if combine in ("sum", "add", "total") else (max(values) if values else 0)
    try:
        floor = int(declaration.get("floor", 0) or 0)
    except (TypeError, ValueError):
        floor = 0
    return max(floor, int(value))


def effective_status_value(engine, player_id: int, status_key: str) -> Optional[int]:
    """The declared effective layer count of *status_key*, or ``None``.

    ``None`` means "no card data declares this projection" -- the callers below
    then fall back to the built-in wording so unrelated packs keep working.
    """
    if not valid_player_index(engine, player_id):
        return None
    declarations = _status_projection_index(engine).get(str(status_key or "").strip().lower())
    if not declarations:
        return None
    values = [_combine_projection_sources(engine, player_id, item) for item in declarations]
    if any(str(item.get("combine") or "").strip().lower() in ("sum", "add", "total") for item in declarations):
        return max(0, sum(values))
    return max(0, max(values) if values else 0)


def _default_status_value(engine, player_id: int, status_key: str) -> int:
    if not valid_player_index(engine, player_id):
        return 0
    sources = _DEFAULT_STATUS_PROJECTIONS.get(status_key) or []
    values = [_projection_source_value(engine, player_id, source) for source in sources]
    return max(0, max(values) if values else 0)


def effective_toxic_poison(engine, player_id: int) -> int:
    """Effective 剧毒 layers (data declared, legacy wording as fallback)."""
    declared = effective_status_value(engine, player_id, "toxic_poison")
    if declared is not None:
        return declared
    return _default_status_value(engine, player_id, "toxic_poison")


def effective_poison_coating(engine, player_id: int) -> int:
    """Effective 淬毒 layers an attack consumes."""
    declared = effective_status_value(engine, player_id, "poison_coating")
    if declared is not None:
        return declared
    return _default_status_value(engine, player_id, "poison_coating")


def effective_blind(engine, player_id: int) -> int:
    """Effective 失明 level (drives the hand shuffle / hand hiding)."""
    declared = effective_status_value(engine, player_id, "blind")
    if declared is not None:
        return declared
    return _default_status_value(engine, player_id, "blind")


def _apply_visible_projection(payload: dict, names: List[str], visible: dict) -> None:
    mode = str(visible.get("mode") or visible.get("op") or "cap").strip().lower()
    try:
        amount = int(visible.get("value", visible.get("amount", 0)) or 0)
    except (TypeError, ValueError):
        amount = 0
    for name in names:
        if name not in payload:
            continue
        try:
            current = max(0, int(payload.get(name) or 0))
        except (TypeError, ValueError):
            continue
        if mode in ("hide", "clear"):
            payload[name] = 0
        elif mode in ("add", "offset", "raise"):
            payload[name] = max(0, current + amount)
        elif mode in ("sub", "subtract", "reduce"):
            payload[name] = max(0, current - amount)
        else:  # "cap" (default)
            payload[name] = min(current, max(0, amount))


def project_effective_mask_statuses(engine, player_id: int, payload: dict) -> dict:
    """Apply data declared *visibility* projections to a serialized player state.

    A card may extend its ``on_effective_status`` declaration with a
    ``"visible"`` clause (``{"status": "poison", "visible": {"mode": "hide"}}``)
    to change what other players see.  No shipped pack declares one -- the Mask
    no longer changes visible status layers -- so payloads pass through
    unchanged, but the hook itself is data driven.
    """
    if not isinstance(payload, dict) or not valid_player_index(engine, player_id):
        return payload
    for declaration in _status_projection_index(engine).values():
        for item in declaration:
            visible = item.get("visible")
            if not isinstance(visible, dict) or not visible:
                continue
            for source in item.get("sources") or []:
                if not isinstance(source, dict):
                    continue
                if "player_status" in source or "attr" in source:
                    raw_attr = source.get("player_status", source.get("attr"))
                    names = [str(name) for name in (raw_attr if isinstance(raw_attr, (list, tuple, set)) else [raw_attr]) if name]
                    _apply_visible_projection(payload, names, visible)
                    continue
                custom = source.get("custom_status", source.get("custom_statuses", source.get("status")))
                if custom is None:
                    continue
                custom_statuses = payload.get("custom_statuses")
                if not isinstance(custom_statuses, dict):
                    continue
                names = [str(name) for name in (custom if isinstance(custom, (list, tuple, set)) else [custom]) if name]
                _apply_visible_projection(custom_statuses, names, visible)
    return payload
