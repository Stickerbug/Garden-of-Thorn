"""Resolve effective status layers, legacy names, and visible status fields."""

from __future__ import annotations

from types import MappingProxyType
from typing import TYPE_CHECKING, Any, Dict, List, Optional

from cards import CARD_DEFS
from gtn.rules.runtime_inputs import card_event_declarations, valid_player_index

if TYPE_CHECKING:
    from game_engine import GameEngine


STATUS_PROJECTION_EVENT = "on_effective_status"

# Status fields recognized by the legacy named condition.
_LEGACY_NAMED_STATUS_FIELDS = MappingProxyType({
    'poison': 'poison', '中毒': 'poison',
    'burn': 'fire', 'fire': 'fire', '灼烧': 'fire',
    'toxic': 'toxic', '淬毒': 'toxic',
    'dodge': 'dodge', '闪避': 'dodge',
    'equip_protection': 'equipment_protection',
    'equipment_protection': 'equipment_protection',
    '装备摧毁保护': 'equipment_protection', '装备保护': 'equipment_protection',
})

# These historical count names use the stored signed value. Newer aliases in
# STATUS_STORAGE_ATTRIBUTES retain the fallback's non-negative read.
_LEGACY_COUNT_FIELDS = MappingProxyType({
    **_LEGACY_NAMED_STATUS_FIELDS,
    'sluggish': 'sluggish', '迟缓': 'sluggish',
    'overload': 'overload', '超载': 'overload',
    'foresight': 'foresight', '预知': 'foresight',
    'fracture': 'fracture', '破损': 'fracture',
    'stagnation': 'stagnation', '滞留': 'stagnation',
    'blind': 'blind', '失明': 'blind',
    'heal_block': 'heal_block', '禁疗': 'heal_block',
    'weakness': 'weakness', '虚弱': 'weakness',
    'bleed': 'bleed', '流血': 'bleed',
    'fragment': 'fragment_stacks', 'fragment_stacks': 'fragment_stacks', '碎片': 'fragment_stacks',
    'stunned': 'skip_turn', 'dizzy': 'skip_turn', 'skip_turn': 'skip_turn', '眩晕': 'skip_turn',
})

STATUS_STORAGE_ATTRIBUTES = MappingProxyType({
    **_LEGACY_COUNT_FIELDS,
    'p': 'poison', 'f': 'fire',
    'vulnerable': 'vulnerable', 'armor': 'armor',
    'attack_blocked': 'attack_blocked', '禁攻': 'attack_blocked',
    'attack_only': 'attack_only', '仅攻击': 'attack_only',
    'untargetable': 'untargetable', '无法选中': 'untargetable',
})

_LEGACY_BOOLEAN_NAMES = frozenset((
    'poison', 'burn', 'toxic', 'dodge', 'equip_protection', 'equipment_protection',
    '装备摧毁保护', '装备保护',
))
STATUS_IMMUNITY_KEYS = ('status_immune', 'immune', '状态免疫')


def stored_immunity_layers(statuses: dict) -> int:
    """Read the count once even if a snapshot has several spellings of the same status."""
    if not statuses:
        return 0
    count = 0
    for key in STATUS_IMMUNITY_KEYS:
        value = statuses.get(key, 0)
        if isinstance(value, dict):
            value = value.get('stacks', value.get('stack', value.get('value', value.get('layers', 0))))
        try:
            count = max(count, int(value or 0))
        except (TypeError, ValueError):
            continue
    return count


def has_status_condition(self: GameEngine, target_id: int, status: str, *, named: bool) -> bool:
    """Keep the original named and bare condition spellings and immunity mask."""
    if status in STATUS_IMMUNITY_KEYS:
        return self._is_status_immune(target_id)
    if self._is_status_immune(target_id):
        return False
    if named:
        alias = self._status_alias_declaration(status)
        if alias:
            return self._status_alias_value_for(target_id, alias) > 0
    player = self.players[target_id]
    if not named and status == 'untargetable':
        return bool(player.untargetable)
    field = _LEGACY_NAMED_STATUS_FIELDS.get(status) if named or status in _LEGACY_BOOLEAN_NAMES else None
    return bool(field and getattr(player, field) > 0)


def _declared_stack_count(self: GameEngine, target_id: int, status: str) -> int | None:
    definition = self._get_v2_status_def(status)
    stack_keys = definition.get('stack_keys') if isinstance(definition, dict) else None
    if isinstance(stack_keys, (list, tuple, set)):
        names = [str(key) for key in stack_keys if str(key or '')]
        if names:
            return max(0, self._custom_status_value(target_id, *names))
    return None


def status_count(self: GameEngine, target_id: int, status: object) -> int:
    """Return the effective stack count for a player, or sum all seats."""
    if target_id < 0:
        return sum(self._get_status_count(pid, status) for pid in range(len(self.players)))
    if not 0 <= target_id < len(self.players):
        return 0
    player = self.players[target_id]
    status = str(status or '').strip()
    if status in ('invincible', '无敌', 'invulnerable'):
        return int(bool(getattr(player, 'invincible', False)))
    if status in STATUS_IMMUNITY_KEYS:
        return player.status_immunity_layers
    if self._is_status_immune(target_id):
        return 0
    alias = self._status_alias_declaration(status)
    if alias:
        return self._status_alias_value_for(target_id, alias)
    field = _LEGACY_COUNT_FIELDS.get(status)
    if field:
        return int(getattr(player, field))
    if status in ('untargetable', '不可选中'):
        return int(getattr(player, 'untargetable', 0) or 0)
    field = self._status_attr_field(status)
    if field and hasattr(player, field):
        return max(0, int(getattr(player, field, 0) or 0))
    declared = _declared_stack_count(self, target_id, status)
    if declared is not None:
        return declared
    return int(getattr(player, 'custom_statuses', {}).get(status, 0) or 0)


def status_attr_field(self: GameEngine, status: str) -> str:
    """Player attribute that stores *status* (union of both historic maps)."""

    return STATUS_STORAGE_ATTRIBUTES.get(str(status or '').strip(), '')


def status_stack_value(self: GameEngine, target_id: int, status_id, *, ignore_immunity: bool = False) -> int:
    """Layers of *status_id* as the engine reads them (immunity suppresses).

    Reading through the engine helpers (frost / nazar / unable-counter alias
    groups included) is what lets both execution paths observe the same
    stack, including for old rooms whose alias keys are still spread out.

    ``ignore_immunity=True`` 读的是**存储口径**（免疫不压制）。状态事件的
    0↔正层数边沿判定用它——免疫时写入照常发生，边沿自然也该照常触发
    （Round 102 / 批次 CX-2：以前边沿用读侧口径，免疫期间 on_apply/on_remove
    永远不触发）。
    """

    if not self._valid_player_id(target_id):
        return 0
    status_text = str(status_id or '').strip()
    if not status_text:
        return 0
    immune_key = status_text.split(':')[-1] in STATUS_IMMUNITY_KEYS
    if immune_key:
        return self.players[target_id].status_immunity_layers
    if self._is_status_immune(target_id) and not ignore_immunity:
        # 状态免疫只压制生效：写入照常，读取按 0 计（两条路径一致）。
        return 0
    if status_text in self._arctic_frost_keys():
        return max(0, int(self._arctic_frost_value(target_id) or 0))
    alias = self._status_alias_declaration(status_text)
    if alias:
        return max(0, int(self._status_alias_value_for(target_id, alias) or 0))
    if status_text in self._unable_counter_keys():
        return max(0, int(self._unable_counter_value(target_id) or 0))
    attr = self._status_attr_field(status_text)
    if attr:
        return max(0, int(getattr(self.players[target_id], attr, 0) or 0))
    declared = _declared_stack_count(self, target_id, status_text)
    if declared is not None:
        return declared
    if ignore_immunity:
        # 存储口径：直接读 ``custom_statuses``（``_get_status_count`` 自己会按免疫压制）
        store = getattr(self.players[target_id], "custom_statuses", {}) or {}
        return max(0, int(store.get(status_text, 0) or 0))
    return max(0, int(self._get_status_count(target_id, status_text) or 0))


def canonical_status_entries(self: GameEngine, player_id: int) -> list[tuple[str, int]]:
    """``custom_statuses`` 去重后的 ``(规范 id, 有效层数)`` 列表。"""

    if not (0 <= player_id < len(self.players)):
        return []
    player = self.players[player_id]
    statuses = player.visible_statuses() if player.equipment_immunity_layers else player.custom_statuses
    entries: Dict[str, int] = {}
    for key in list(statuses):
        definition = self._get_v2_status_def(key)
        canonical = str((definition or {}).get('id') or key).strip() or str(key)
        if canonical in entries:
            continue
        layers = self._get_status_count(player_id, canonical)
        if layers > 0:
            entries[canonical] = int(layers)
    return list(entries.items())


def status_definition_tags(self: GameEngine, status_id) -> List[str]:
    """Declared ``tags`` of one status definition (deduplicated, order kept)."""

    definition = self._get_v2_status_def(status_id)
    tags = definition.get('tags') if isinstance(definition, dict) else None
    if not isinstance(tags, (list, tuple, set)):
        return []
    out: List[str] = []
    for tag in tags:
        text = str(tag or '').strip()
        if text and text not in out:
            out.append(text)
    return out


def player_status_tag_entries(
    self: GameEngine, player_id: int, tag: str, status_id: str = '',
) -> list[tuple[str, int]]:
    """Positive statuses of *player_id* whose definition carries *tag*.

    Optionally narrow to one status id (namespace-insensitive: the last
    ``:`` segment is compared too, so ``jungle:shield`` matches ``shield``).
    """

    if not (0 <= player_id < len(self.players)):
        return []
    wanted = str(tag or '').strip().lower()
    if not wanted:
        return []
    status_filter = str(status_id or '').strip()
    filter_local = status_filter.split(':')[-1] if status_filter else ''
    entries = []
    for canonical, layers in self._canonical_status_entries(player_id):
        if status_filter and canonical != status_filter and canonical.split(':')[-1] != filter_local:
            continue
        tags = [item.lower() for item in self._status_definition_tags(canonical)]
        if wanted in tags:
            entries.append((canonical, layers))
    return entries


def player_has_status_tag(self: GameEngine, player_id: int, tag: str, status_id: str = '') -> bool:
    return bool(self._player_status_tag_entries(player_id, tag, status_id=status_id))


# Built-in fallbacks for the effective status projections.  A pack that owns a
# status may declare its own ``events.on_effective_status`` block; these tables
# keep the historical wording working for data that does not (yet) declare it.
_DEFAULT_STATUS_SOURCES = {
    "blind": {"player_status": "blind"},
    "poison_coating": {"player_status": "toxic"},
    "toxic_poison": {"custom_status": ["jungle:toxic_poison", "toxic_poison", "剧毒"]},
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
    return _projection_source_value(engine, player_id, _DEFAULT_STATUS_SOURCES.get(status_key))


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
