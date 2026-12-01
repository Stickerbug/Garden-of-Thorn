"""Read card declarations, flags and fallbacks for older card data."""

from __future__ import annotations

from typing import Any, Dict, Optional, Tuple

from cards import CardInstance
from gtn.rules.card_flags import card_flags_include
from gtn.rules.runtime_inputs import (
    card_event_declaration as _data_declaration,
    card_event_declarations as _data_declarations,
)


VOID_CARD_ID = "void:void"
PLAY_SUMMARY_EVENT = "on_play_summary"
EQUIPMENT_PROJECTION_EVENT = "on_equipment_projection"
HAND_CHARGE_FLAG = "applies_hand_charge"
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
