"""Read card declarations, flags and fallbacks for older card data."""

from __future__ import annotations

from types import MethodType
from typing import TYPE_CHECKING, Any, Dict, Optional, Tuple

from cards import CARD_DEFS, CardInstance
from gtn.rules.card_flags import card_flags_include, card_flags_include_any, effective_card_flags, normalize_card_flags
from gtn.rules.runtime_inputs import (
    card_event_declaration as _data_declaration,
    card_event_declarations as _data_declarations,
)
from mod_spec_v2 import is_namespaced_id


if TYPE_CHECKING:
    from game_engine import GameEngine


VOID_CARD_ID = "void:void"
PLAY_SUMMARY_EVENT = "on_play_summary"
EQUIPMENT_PROJECTION_EVENT = "on_equipment_projection"
HAND_CHARGE_FLAG = "applies_hand_charge"
SUBLIME_FLAGS = frozenset(('sublime', 'vanilla:sublime', 'tag_sublime', 'tag_vanilla:sublime'))
# Legacy identifiers used when the stored card lacks its current data declaration.
BUILTIN_LEGACY_MARKS: Dict[str, Tuple[str, ...]] = {
    "blocks_cheap_attacks": ("Plank", "jungle:plank"),
    "absorb_damage_with_power": ("jurassic:amber",),
    "dna_turn_transform": ("bio:dna",),
    "skip_legacy_snowball_replay": ("arctic:snowball",),
    "legacy_yggdrasil_ritual": ("vanilla:yggdrasil",),
    "dead_target_play": ("Yggdrasil", "vanilla:yggdrasil"),
}
BUILTIN_LEGACY_DEF_IDS: Dict[str, str] = {"snowball": "Snowball"}
BUILTIN_PROPERTY_CAPS: Dict[str, Dict[str, int]] = {
    "Tomato": {"held_turns": 6, "bonus_damage": 18, "power_value": 18},
}
BUILTIN_RESET_PROPERTIES: Dict[str, Tuple[str, ...]] = {
    "Tomato": ("bonus_damage", "held_turns"),
}
BUILTIN_ENGINE_EFFECTS: Dict[str, str] = {"yggdrasil": "_effect_yggdrasil"}
BUILTIN_PLAY_REQUIREMENT_FALLBACKS: Tuple[Tuple[str, str, str], ...] = (
    ("ocean:sapphire", "_ocean_sapphire_selectable_attacks", "手中没有可选择的攻击牌"),
    ("arctic:ruby", "_arctic_ruby_selectable_attacks", "手中没有可支付消耗的攻击牌"),
    # 玩家反馈：空场也能打出污水白付费用 —— UI 拦了但服务端没有门槛。
    # 同类目标选择牌一并补上服务端门槛（UI 已有对应提示，此处兜底协议端/AI 路径）。
    ("sewage", "_sewage_destroyable_target_exists", "场上没有可摧毁的装备"),
    ("magicsewage", "_sewage_destroyable_target_exists", "场上没有可摧毁的装备"),
    ("fission", "_fission_selectable_attacks_exist", "手中没有可选择的目标牌"),
    ("fusion", "_fusion_same_name_pair_exists", "手中没有2张同名攻击牌"),
    ("mimic", "_mimic_copyable_target_exists", "手中没有可复制的牌"),
    ("chromosome", "_chromosome_selectable_discard_exists", "弃牌堆没有可选择的目标牌"),
)
_BUILTIN_PLAY_REQUIREMENT_FLAGS = frozenset(
    f'mark:{mark}' for mark, _, _ in BUILTIN_PLAY_REQUIREMENT_FALLBACKS
)


def declared_card_value(card_or_def: Any, key: str, default: Any = None) -> Any:
    """Raw top level key of the card's data resource (``mod.json``)."""
    card_def = getattr(card_or_def, "card_def", card_or_def)
    resource = getattr(card_def, "v2_resource", None)
    if isinstance(resource, dict) and key in resource:
        return resource.get(key)
    value = getattr(card_def, key, None)
    return default if value is None else value


def card_runtime_id(card_or_def: Any) -> str:
    """Runtime ``def_id`` of a card instance / definition (legacy id)."""
    if card_or_def is None:
        return ""
    runtime_id = str(getattr(card_or_def, "def_id", "") or "")
    if runtime_id:
        return runtime_id
    card_def = getattr(card_or_def, "card_def", card_or_def)
    return str(getattr(card_def, "id", "") or "")


def card_resource_id(card_or_def: Any) -> str:
    identifier = declared_card_value(card_or_def, 'id')
    return identifier if is_namespaced_id(identifier) else ''


def registered_card_runtime_id(resource_id: str, loadout: Any = None) -> str | None:
    """Resolve namespaced IDs against the card's declared identity."""
    canonical = is_namespaced_id(resource_id)
    direct = CARD_DEFS.get(resource_id)
    if direct is not None and (not canonical or card_resource_id(direct) == resource_id):
        return resource_id
    registry = (getattr(loadout, 'registries', None) or {}).get('cards', {})
    resource = registry.get(resource_id)
    if isinstance(resource, dict):
        runtime_id = str(resource.get('legacy_id') or resource.get('runtime_id') or resource_id)
        definition = CARD_DEFS.get(runtime_id)
        if definition is not None and card_resource_id(definition) == resource_id:
            return runtime_id
    if canonical:
        return next((key for key, definition in CARD_DEFS.items() if card_resource_id(definition) == resource_id), None)
    for runtime_id, definition in CARD_DEFS.items():
        resource = getattr(definition, 'v2_resource', None) or {}
        if resource_id in (resource.get('legacy_id'), resource.get('runtime_id'), definition.id):
            return runtime_id
    return None


def builtin_legacy_marks(key: str) -> Tuple[str, ...]:
    """Marks that stood for the mechanism ``key`` before the data flag existed."""
    return tuple(BUILTIN_LEGACY_MARKS.get(str(key), ()))


def builtin_legacy_def_id(key: str, default: str = "") -> str:
    """Fallback runtime def_id for a legacy record without a card payload."""
    value = BUILTIN_LEGACY_DEF_IDS.get(str(key), default)
    return str(value or default or "")


def card_property_caps(card_or_def: Any) -> Dict[str, int]:
    """``property_caps`` declared by the card data, else the built-in fallback."""
    caps: Dict[str, int] = {}
    declared = declared_card_value(card_or_def, "property_caps")
    if isinstance(declared, dict):
        for prop, value in declared.items():
            try:
                caps[str(prop)] = int(value)
            except (TypeError, ValueError):
                continue
    if caps:
        return caps
    fallback = BUILTIN_PROPERTY_CAPS.get(card_runtime_id(card_or_def))
    if not fallback:
        return {}
    return {str(prop): int(value) for prop, value in fallback.items()}


def card_reset_properties(card_or_def: Any) -> Tuple[str, ...]:
    """Properties zeroed when the card leaves play (data, else built-in table)."""
    declared = declared_card_value(card_or_def, "reset_properties")
    if isinstance(declared, (list, tuple)):
        names = tuple(str(item) for item in declared if str(item))
        if names:
            return names
    return tuple(BUILTIN_RESET_PROPERTIES.get(card_runtime_id(card_or_def), ()))


def engine_effect_handler(engine: Any, card_or_def: Any) -> str:
    """Handler method for the card's declared ``engine_effect`` ritual."""
    name = str(declared_card_value(card_or_def, "engine_effect", "") or "").strip()
    handler = BUILTIN_ENGINE_EFFECTS.get(name, "")
    if handler:
        return handler
    checker = getattr(engine, "_card_has_mark", None)
    if not callable(checker):
        return ""
    for mark in builtin_legacy_marks("legacy_yggdrasil_ritual"):
        if checker(card_or_def, mark):
            return BUILTIN_ENGINE_EFFECTS["yggdrasil"]
    return ""


def play_summary_declaration(card) -> dict:
    """Resolve a card's ``events.on_play_summary`` block (message wording).

    The block owns the battle-log wording a card wants instead of the generic
    per-step lines: ``suppress_detail_logs`` (skip the individual step logs),
    ``suppress_play_log`` (skip the generic "played X" line) and the two
    templates ``plain_log`` / ``discarded_log`` rendered with ``{player}`` and
    ``{count}``.
    """
    card_def = getattr(card, "card_def", None)
    declaration = _data_declaration(card_def, PLAY_SUMMARY_EVENT)
    return declaration if isinstance(declaration, dict) else {}


RESPONSE_EVENT = "on_response"


def response_resolution_declaration(card_or_def) -> dict:
    """Resolve the ``events.on_response.resolution`` block of a counter card.

    Counter cards used to be recognised by name inside ``handle_response`` and
    ``_execute_counter_effect``.  The block now owns that knowledge:

    ``negate_bloom``
        the responded skill card fizzles (Magic Bubble);
    ``negate_responded`` / ``exile_responded``
        the responded card is negated and/or enters exile after it settles
        (Nitro); ``log`` owns the battle-log wording;
    ``halve_precision``
        a precise attack is halved instead of resolved in full (Bubble);
    ``clamp_responder_props``
        props the responder gained from this very counter are clamped back to
        their pre-response value once the responded card settled (Bubble's
        dodge must not dodge the attack it responded to);
    ``suppress_responder_untargetable``
        the responded card still resolves against the responder, so a
        counter-granted "untargetable" is lifted for that resolution
        (Cucumber);
    ``after_resolution``
        steps that run once the responded card settled (Cucumber's +1
        untargetable).
    """
    card_def = getattr(card_or_def, "card_def", card_or_def)
    for declaration in _data_declarations(card_def, RESPONSE_EVENT):
        block = declaration.get("resolution")
        if isinstance(block, dict):
            return dict(block)
    return {}


PLAY_CHOICE_REQUEST_KEY = "play_choice_request"


def play_choice_request_declaration(card) -> dict:
    """The ``play_choice_request`` block declared by a card's data (Round 19).

    The block is a card top-level key (the same place as ``status_aliases``) and
    describes the prompt the engine has to raise *before* resolving a card:

    ``choice_key``
        the choice field the player answers (for example
        ``bio_blood_sugar_mode``); the declaration counts as answered once the
        field carries one of the declared options;
    ``options``
        optional value whitelist when the payload does not list its own
        ``options``;
    ``needs_target``
        the target picker runs first; the prompt is only raised once the play
        choice carries a target;
    ``zones``
        optional zone whitelist (for example ``["hand"]``); outside those zones
        the card does not prompt;
    ``condition``
        optional condition tree (the engine's normal condition evaluator) that
        gates the prompt;
    ``request``
        the payload the client receives, forwarded verbatim.

    Accepts a ``CardDef`` or a ``CardInstance``; an undeclared card returns an
    empty dict so the caller falls back to its previous behaviour.
    """
    card_def = getattr(card, "card_def", card)
    if card_def is None:
        return {}
    containers = [card_def, getattr(card_def, "v2_resource", None)]
    events = getattr(card_def, "v2_events", None)
    if isinstance(events, dict):
        containers.append(events)
    for container in containers:
        if isinstance(container, dict):
            raw = container.get(PLAY_CHOICE_REQUEST_KEY)
        else:
            raw = getattr(container, PLAY_CHOICE_REQUEST_KEY, None)
        if isinstance(raw, dict) and raw:
            return raw
    return {}


def _play_effects_snapshot(self: GameEngine, card: CardInstance) -> list:
    # Exhaust the legacy declarations before reading V2, and detach both from callbacks.
    effects = list(self._play_effects_for_card(card) or ())
    effects.extend(self._v2_play_steps_for_card(card) or ())
    return effects


def _get_choice_request(self: GameEngine, card: CardInstance, choice: Optional[dict] = None) -> dict | None:
    declaration = self._play_choice_request_declaration(card)
    if declaration:
        declared = self._declared_play_choice_request(card, declaration, choice)
        if declared is not None:
            return declared
    for effect in self._walk_choice_effects(_play_effects_snapshot(self, card)):
        effect_type = self._effect_type(effect)
        extra_choice_effect = effect_type == 'discard_choice_then_draw' or (
            self._request_kind_of(effect) == 'zone'
        )
        if effect_type == 'destroy_equipment':
            extra_choice_effect = self._choice_type_for_effect(effect, card) == 'choose_enemy_equipment'
        if self._is_choice_gate_effect(effect) or extra_choice_effect:
            if not self._choice_request_satisfied(effect, choice, card):
                return effect
    return None


def _would_heal(self: GameEngine, card: CardInstance | None) -> bool:
    if card is None:
        return False
    if getattr(card.card_def, 'heal', 0):
        return True
    for effect in _play_effects_snapshot(self, card):
        if not isinstance(effect, dict):
            continue
        effect_type = self._effect_type(effect)
        if effect_type in ('heal', 'lifesteal_damage'):
            return True
        if effect_type in ('health_op', 'heal_op'):
            mode = str(effect.get('mode') or effect.get('action') or 'heal').strip().lower()
            if mode in ('heal', '治疗', '回复', ''):
                return True
    return False


def equipment_projection_declaration(equipment) -> dict:
    """Resolve an equipment's ``events.on_equipment_projection`` block."""
    card_def = getattr(equipment, "card_def", None)
    declaration = _data_declaration(card_def, EQUIPMENT_PROJECTION_EVENT)
    return declaration if isinstance(declaration, dict) else {}


def card_applies_hand_charge(card: Optional[CardInstance]) -> bool:
    """Does the card declare that playing it puts charge on hand cards?

    The flag (``applies_hand_charge`` in the card's ``flags``) is the data
    declaration; before Round 6b the engine scanned the card's steps for a
    hard coded list of charge-adding ops.
    """
    return card_has_flag(card, HAND_CHARGE_FLAG)


def definition_is_sublime(definition: Any) -> bool:
    """Read the flags a fresh card instance would inherit."""
    return card_flags_include_any(definition.flags, SUBLIME_FLAGS)


def card_is_sublime(engine: GameEngine, card: CardInstance | None) -> bool:
    if card is None:
        return False
    try:
        flags = getattr(card, 'flags', None)
        if type(card) is CardInstance and type(flags) is set:
            # The instance has already normalized aliases and removed disabled flags.
            return not flags.isdisjoint(SUBLIME_FLAGS)
        flags = normalize_card_flags(flags or ())
    except Exception:
        flags = normalize_card_flags(getattr(getattr(card, 'card_def', None), 'flags', None) or ())
    return not flags.isdisjoint(SUBLIME_FLAGS)


def card_selectable_by_action(engine: GameEngine, card: CardInstance | None) -> bool:
    """Sublime cards can be played, but other effects cannot select them."""
    return card is not None and not engine._card_is_sublime(card)


def card_has_flag(card: Optional[CardInstance], flag: str) -> bool:
    """Does the card instance carry ``flag`` (including instance/disabled flags)?"""
    if card is None:
        return False
    card_def = getattr(card, "card_def", None)
    flag = str(flag)
    return (
        card_flags_include(getattr(card_def, "flags", None), flag)
        or card_flags_include(getattr(card, "instance_flags", None), flag)
    ) and not card_flags_include(getattr(card, "disabled_flags", None), flag)


def card_play_requirements(self, card: Optional[CardInstance]) -> list[dict]:
    """Card level ``play_requires`` gates declared by the card data."""
    if card is None:
        return []
    card_def = getattr(card, 'card_def', None)
    if card_def is None:
        return []
    resource = getattr(card_def, 'v2_resource', {}) or {}
    raw = resource.get('play_requires') if isinstance(resource, dict) else None
    if raw is None:
        raw = getattr(card_def, 'play_requires', None)
    if isinstance(raw, dict):
        raw = [raw]
    if not isinstance(raw, list):
        return []
    return [entry for entry in raw if isinstance(entry, dict)]

def satisfies_play_requirements(
    self: GameEngine, player_id: int, card: CardInstance | None,
) -> tuple[bool, str]:
    """``(ok, reason)`` for the card's declared ``play_requires`` gates.

    Requirement kinds (card data ``play_requires``):

    * ``{"filter": {...}, "min": N}`` -- at least *N* cards match the shared
      filter spec (same spec the pickers use);
    * ``{"zones": [...], "count_parity": "odd"|"even"}`` -- the total number
      of cards across the zones must match the parity;
    * ``{"zones": [...], "unique_names": true}`` -- no two cards in the zones
      share a name (``exclude_self`` skips the card being played).
    """
    for requirement in self._card_play_requirements(card):
        if not isinstance(requirement, dict):
            continue
        error = str(requirement.get('error') or '不满足使用条件')
        filter_spec = requirement.get('filter')
        if isinstance(filter_spec, dict):
            try:
                minimum = max(1, int(requirement.get('min', 1) or 1))
            except Exception:
                minimum = 1
            if len(self._filter_candidates(filter_spec, player_id, source_card=card)) >= minimum:
                continue
            return False, str(requirement.get('error') or '没有可选择的牌')
        parity = str(requirement.get('count_parity') or '').strip().lower()
        if parity:
            zones = requirement.get('zones') or [requirement.get('zone') or 'hand']
            owner_id = self._filter_owner_id(requirement, player_id)
            total = sum(
                len(self._filter_zone_cards(owner_id, zone))
                for zone in zones
            )
            if parity in ('odd', 'uneven') and total % 2 == 1:
                continue
            if parity == 'even' and total % 2 == 0:
                continue
            return False, error
        if requirement.get('unique_names'):
            zones = requirement.get('zones') or [requirement.get('zone') or 'hand']
            owner_id = self._filter_owner_id(requirement, player_id)
            exclude_self = requirement.get('exclude_self', True) is not False
            names = []
            for zone in zones:
                for item in self._filter_zone_cards(owner_id, zone):
                    if exclude_self and item is card:
                        continue
                    names.append(str(getattr(item, 'name_cn', '') or getattr(item, 'def_id', '')))
            if len(names) != len(set(names)):
                return False, error
    return True, ''


def card_mark_flag(mark: object) -> str:
    """Normalize a card mark name to the ``mark:<name>`` flag written by mods.

    Callers pass the stable card id (``void:horn``); a value that already
    carries the ``mark:`` prefix is accepted as is. Names are lowercase so
    the flag survives ``normalize_card_flags`` unchanged.
    """
    text = str(mark or '').strip().lower()
    if not text:
        return ''
    return text if text.startswith('mark:') else 'mark:' + text

def card_has_mark(self: GameEngine, card_or_def: object, mark: object) -> bool:
    """Data-mark check: does this card declare ``mark:<name>`` in its flags?

    Card data owns the mechanic list, so the engine no longer has to know
    card names. ``CardInstance`` values are resolved through
    ``_effective_card_flags`` so instance flags, disabled flags and the
    desert setup modifiers behave exactly like every other flag gate;
    ``CardDef`` values are read directly.
    """
    wanted = self._card_mark_flag(mark)
    if not wanted or card_or_def is None:
        return False
    if isinstance(card_or_def, CardInstance):
        try:
            flags = self._effective_card_flags(card_or_def)
        except Exception:
            flags = normalize_card_flags(getattr(card_or_def, 'flags', set()) or set())
    else:
        flags = normalize_card_flags(getattr(card_or_def, 'flags', set()) or set())
    return wanted in flags


def builtin_play_requirement_failure(self: GameEngine, player_id: int, card: CardInstance) -> str:
    """Refusal message of the built-in ``play_requires`` fallback, else ``''``."""
    has_mark = self._card_has_mark
    if (
        type(card) is CardInstance
        and type(has_mark) is MethodType and has_mark.__func__ is card_has_mark
        and self._card_mark_flag is card_mark_flag
    ):
        flag_lookup = self._effective_card_flags
        if type(flag_lookup) is MethodType and flag_lookup.__func__ is effective_card_flags:
            # Skip the ordered fallback checks for the usual unmarked card.
            try:
                if flag_lookup(card).isdisjoint(_BUILTIN_PLAY_REQUIREMENT_FLAGS):
                    return ''
            except Exception:
                # Custom flag containers still go through card_has_mark's fallback.
                pass
    for card_id, checker_name, reason in BUILTIN_PLAY_REQUIREMENT_FALLBACKS:
        if not self._card_has_mark(card, card_id):
            continue
        checker = getattr(self, checker_name, None)
        if checker is None:
            continue
        if not checker(player_id, card):
            return reason
    return ''

def sewage_destroyable_target_exists(self: GameEngine, player_id: int, card: CardInstance) -> bool:
    """污水门槛：场上（任意玩家）至少存在一件可摧毁装备。"""
    for pid in range(len(self.players)):
        for eq in self.players[pid].equipment:
            if 'indestructible' not in self._effective_card_flags(eq.card_instance):
                return True
    return False

def fission_selectable_attacks_exist(self: GameEngine, player_id: int, card: CardInstance) -> bool:
    """裂变门槛：手中至少有一张可选（非超然）攻击牌。"""
    ps = self.players[player_id]
    return any(
        getattr(c, 'card_type', '') == 'thorn' and self._card_selectable_by_action(c)
        for c in ps.hand
    )

def fusion_same_name_pair_exists(self: GameEngine, player_id: int, card: CardInstance) -> bool:
    """聚变门槛：手中存在2张同名可选攻击牌。"""
    ps = self.players[player_id]
    counts: dict = {}
    for c in ps.hand:
        if getattr(c, 'card_type', '') == 'thorn' and self._card_selectable_by_action(c):
            counts[c.def_id] = counts.get(c.def_id, 0) + 1
    return any(n >= 2 for n in counts.values())

def mimic_copyable_target_exists(self: GameEngine, player_id: int, card: CardInstance) -> bool:
    """拟态门槛：手中存在另一张可复制（非超然、非唯一）的牌。"""
    ps = self.players[player_id]
    own_instance_id = getattr(card, 'instance_id', None)
    for c in ps.hand:
        if c is card or c.instance_id == own_instance_id:
            continue
        if not self._card_selectable_by_action(c):
            continue
        if self._has_uniqueness_flag(c):
            continue
        return True
    return False

def chromosome_selectable_discard_exists(self: GameEngine, player_id: int, card: CardInstance) -> bool:
    """染色体门槛：弃牌堆存在可选（非超然）目标牌。"""
    ps = self.players[player_id]
    return any(self._card_selectable_by_action(c) for c in ps.discard)


_OPPONENT_AFFECTING_SELECTORS = frozenset({
    'opponent', 'enemy', 'opponents', 'enemies', 'both', 'all_players',
    'all', 'random_enemy', 'random_opponent', 'other', 'others',
})


def card_declares_opponent_affect(card, player_id: int) -> bool:
    """静态扫描：牌的声明效果是否含固定作用于对手的步骤（无需选择目标）。

    用于 targeted 反制（氮气）开窗判定——GS-292 后无选择目标的出牌不再
    默认视为以对手为目标，但"效果写死打对手/全体"的牌应当开窗。
    只看 v2_events（含 request/target 的选择型步骤不算——那些由显式
    选择路径处理）。
    """
    events = getattr(getattr(card, 'card_def', None), 'v2_events', None)
    if not isinstance(events, dict):
        return False

    def walk(node):
        if isinstance(node, dict):
            target = str(node.get('target') or node.get('from') or '')
            if target in _OPPONENT_AFFECTING_SELECTORS:
                return True
            if node.get('op') in ('damage', 'direct_damage') and str(node.get('target') or '') in _OPPONENT_AFFECTING_SELECTORS:
                return True
            return any(walk(value) for value in node.values())
        if isinstance(node, list):
            return any(walk(item) for item in node)
        return False

    return walk(events)
