from dataclasses import dataclass, field
from typing import Callable, Dict, List, Set, Optional, Any
import random
import copy
import copyreg

from gtn.rules.card_flags import CARD_FLAG_ALIASES, normalize_card_flag, normalize_card_flags
from gtn.rules.card_state_copy import copy_plain_attributes
from gtn.rules.draft_options import (
    ensure_first_bloom_draft_includes_sewage as ensure_first_bloom_draft_includes_sewage,
    generate_draft_options as generate_draft_options,
)

from gtn.rules.runtime_inputs import equipment_trigger_parameters, equipment_trigger_ready_turns

ERROR_CARD_ID = 'Error'
MAX_CARD_LAYER = 64
MAX_CARD_EXTRA_HITS = 32
MAX_DAMAGE_HITS = 100
MAX_CARD_POWER = 1024
YGGDRASIL_HEAL = 25

_EMPTY_CARD_FLAGS = frozenset()
_CARD_COPY_ATOMS = {str, bytes, int, float, bool, type(None)}
# Python versions may differ on whether atomic values consult a supplied memo.
_CARD_COPY_USES_ATOMIC_MEMO = (
    hasattr(copy, '_reconstruct') and copy.deepcopy(False, {id(False): True}) is True
)
_CARD_COPY_STATE_HOOKS = {
    '__reduce__', '__reduce_ex__', '__getstate__', '__setstate__',
    '__getnewargs__', '__getnewargs_ex__',
}


def clamp_card_layer(value: Any, default: int = 1) -> int:
    if type(value) is int and 1 <= value <= MAX_CARD_LAYER:
        return value
    try:
        return min(MAX_CARD_LAYER, max(1, int(value)))
    except Exception:
        return max(1, min(MAX_CARD_LAYER, int(default or 1)))


def fusion_adjusted_cost(cost: Any, fusion_level: Any) -> int:
    """Apply Fusion's +50% cost per layer above the default layer, floored."""
    try:
        normalized_cost = max(0, int(cost))
    except Exception:
        normalized_cost = 0
    level = clamp_card_layer(fusion_level)
    return normalized_cost * (level + 1) // 2


def fusion_cost_surcharge(original_cost: Any, fusion_level: Any) -> int:
    """Return only the Fusion surcharge calculated from a card's original cost."""
    normalized_cost = fusion_adjusted_cost(original_cost, 1)
    return fusion_adjusted_cost(normalized_cost, fusion_level) - normalized_cost


def clamp_card_extra_hits(value: Any) -> int:
    if type(value) is int and 0 <= value <= MAX_CARD_EXTRA_HITS:
        return value
    try:
        return min(MAX_CARD_EXTRA_HITS, max(0, int(value)))
    except Exception:
        return 0


def clamp_damage_hits(value: Any) -> int:
    if type(value) is int and 1 <= value <= MAX_DAMAGE_HITS:
        return value
    try:
        return min(MAX_DAMAGE_HITS, max(1, int(value)))
    except Exception:
        return 1


def clamp_card_power(value: Any) -> int:
    if type(value) is int and value <= MAX_CARD_POWER:
        return value
    try:
        return min(MAX_CARD_POWER, int(value))
    except Exception:
        return 0


def card_trigger_ready_turns(card_def: Any) -> int:
    """Return how many turns an equipment needs before its trigger is usable.

    Cards whose description omits "已装备1回合时" declare ``ready_turns: 0`` in
    their ``on_equipment_trigger`` event and can be triggered immediately.
    """
    return equipment_trigger_ready_turns(equipment_trigger_parameters(card_def))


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

    @property
    def display_name(self) -> str:
        try:
            from i18n import current_lang
            return self.name_en if current_lang() == 'en_US' else self.name_cn
        except Exception:
            return self.name_cn


_next_instance_id = 0


def _new_instance_id():
    global _next_instance_id
    _next_instance_id += 1
    return _next_instance_id


@dataclass
class CardInstance:
    def_id: str
    instance_id: int = field(default_factory=_new_instance_id)
    cost_e_override: Optional[int] = None
    cost_m_override: Optional[int] = None
    fission_count: int = 0
    fusion_multiplier: float = 1.0
    fission_level: int = 1
    fusion_level: int = 1
    fission_base: Optional[int] = None
    fusion_base: Optional[int] = None
    mimic_discount: int = 0
    fission_hit: int = 0
    bonus_damage: int = 0
    held_turns: int = 0
    return_to_hand_turns: int = 0
    instance_flags: Set[str] = field(default_factory=set)
    disabled_flags: Set[str] = field(default_factory=set)
    swift_value: int = 0
    magic_swift_value: int = 0
    heavy_value: int = 0
    power_value: int = 0
    power_base: Optional[int] = None
    temp_swift_value: int = 0
    temp_heavy_value: int = 0
    temp_magic_heavy_value: int = 0
    charge_value: Optional[int] = None
    hand_blind_turns: int = 0
    extra_hits: int = 0
    setup_modifiers: Set[str] = field(default_factory=set)
    custom_vars: Dict[str, object] = field(default_factory=dict)

    def __post_init__(self):
        self.power_value = clamp_card_power(self.power_value)
        base_charge_value = 0
        if not self.def_id:
            self.def_id = ERROR_CARD_ID
            self.charge_value = max(0, int(self.charge_value or 0))
            self.power_base = 0 if self.power_base is None else clamp_card_power(self.power_base)
            self.fission_base = 1 if self.fission_base is None else clamp_card_layer(self.fission_base)
            self.fusion_base = 1 if self.fusion_base is None else clamp_card_layer(self.fusion_base)
            return
        self.fission_level = clamp_card_layer(self.fission_level)
        self.fusion_level = clamp_card_layer(self.fusion_level)
        card_def = None
        try:
            card_def = CARD_DEFS.get(self.def_id)
            if card_def:
                base_charge_value = max(0, int(getattr(card_def, 'charge_value', 0) or 0))
                if self.fission_level <= 1:
                    self.fission_level = clamp_card_layer(getattr(card_def, 'fission_level', 1) or 1)
                if self.fusion_level <= 1:
                    self.fusion_level = clamp_card_layer(getattr(card_def, 'fusion_level', 1) or 1)
        except Exception:
            pass
        if self.charge_value is None:
            self.charge_value = base_charge_value
        else:
            self.charge_value = max(0, int(self.charge_value or 0))
        # 双加数体系（2026-10-01）：威力/裂变/聚变各带永久基线 N（打出后保留），层数增量默认写 M（打出后清零）。
        # 基线为 None 表示老快照/回放数据，回退卡面定义值。
        self.power_base = 0 if self.power_base is None else clamp_card_power(self.power_base)
        self.fission_base = clamp_card_layer(
            self.fission_base if self.fission_base is not None else getattr(card_def, 'fission_level', 1) or 1
        )
        self.fusion_base = clamp_card_layer(
            self.fusion_base if self.fusion_base is not None else getattr(card_def, 'fusion_level', 1) or 1
        )
        self.fission_count = max(0, self.fission_level - 1)
        self.extra_hits = clamp_card_extra_hits(self.extra_hits)
        defs = globals().get('CARD_DEFS')
        if isinstance(defs, dict) and defs and self.def_id not in defs:
            self.def_id = ERROR_CARD_ID

    @property
    def card_def(self) -> CardDef:
        return CARD_DEFS.get(self.def_id) or CARD_DEFS[ERROR_CARD_ID]

    @property
    def name_cn(self) -> str:
        custom = self.custom_vars if isinstance(self.custom_vars, dict) else {}
        return str(custom.get('display_name_cn') or self.card_def.name_cn)

    @property
    def name_en(self) -> str:
        custom = self.custom_vars if isinstance(self.custom_vars, dict) else {}
        return str(custom.get('display_name_en') or self.card_def.name_en)

    @property
    def cost_e(self) -> int:
        custom = self.custom_vars if isinstance(self.custom_vars, dict) else {}
        if 'formal_logic_temporary_cost_e' in custom:
            base = int(custom.get('formal_logic_temporary_cost_e', 0) or 0)
        elif self.cost_e_override is not None:
            base = self.cost_e_override
        elif 'formal_logic_permanent_cost_e' in custom:
            base = int(custom.get('formal_logic_permanent_cost_e', 0) or 0)
        else:
            base = self.card_def.cost_e
        swift = self.swift_value if self.swift_value > 0 else self.card_def.swift_value
        heavy = max(0, int(self.heavy_value or 0))
        temp_swift = max(0, int(self.temp_swift_value or 0))
        temp_heavy = max(0, int(self.temp_heavy_value or 0))
        fusion_extra = fusion_cost_surcharge(self.card_def.cost_e, self.fusion_level)
        return max(0, base + fusion_extra + heavy + temp_heavy - self.mimic_discount - swift - temp_swift)

    @property
    def cost_m(self) -> int:
        custom = self.custom_vars if isinstance(self.custom_vars, dict) else {}
        if 'formal_logic_temporary_cost_m' in custom:
            base = int(custom.get('formal_logic_temporary_cost_m', 0) or 0)
        elif self.cost_m_override is not None:
            base = self.cost_m_override
        elif 'formal_logic_permanent_cost_m' in custom:
            base = int(custom.get('formal_logic_permanent_cost_m', 0) or 0)
        else:
            base = self.card_def.cost_m
        temp_magic_heavy = max(0, int(self.temp_magic_heavy_value or 0))
        fusion_extra = fusion_cost_surcharge(self.card_def.cost_m, self.fusion_level)
        return max(0, base + fusion_extra + temp_magic_heavy - max(0, int(self.magic_swift_value or 0)))

    @property
    def card_type(self) -> str:
        return self.card_def.card_type

    @property
    def flags(self) -> Set[str]:
        base = normalize_card_flags(self.card_def.flags)
        instance_flags = self.instance_flags
        added = (
            _EMPTY_CARD_FLAGS if type(instance_flags) is set and not instance_flags
            else normalize_card_flags(instance_flags)
        )
        disabled_flags = self.disabled_flags
        disabled = (
            _EMPTY_CARD_FLAGS if type(disabled_flags) is set and not disabled_flags
            else normalize_card_flags(disabled_flags)
        )
        if len(base) <= 1 and not added and not disabled:
            return base
        # Mod collections can consume the iteration order of this set.
        return (base | added) - disabled

    def to_dict(self) -> dict:
        fission_level = clamp_card_layer(self.fission_level)
        fusion_level = clamp_card_layer(self.fusion_level)
        custom_vars = self.custom_vars
        return {
            'def_id': self.def_id,
            'instance_id': self.instance_id,
            'cost_e_override': self.cost_e_override,
            'cost_m_override': self.cost_m_override,
            'fission_count': fission_level - 1,
            'fusion_multiplier': float(fusion_level),
            'fission_level': fission_level,
            'fusion_level': fusion_level,
            'mimic_discount': self.mimic_discount,
            'bonus_damage': self.bonus_damage,
            'held_turns': self.held_turns,
            'return_to_hand_turns': self.return_to_hand_turns,
            'instance_flags': list(self.instance_flags) if self.instance_flags else [],
            'disabled_flags': list(self.disabled_flags) if self.disabled_flags else [],
            'swift_value': self.swift_value,
            'magic_swift_value': self.magic_swift_value,
            'heavy_value': self.heavy_value,
            'power_value': clamp_card_power(self.power_value),
            'power_base': clamp_card_power(self.power_base if self.power_base is not None else 0),
            'fission_base': clamp_card_layer(self.fission_base if self.fission_base is not None else 1),
            'fusion_base': clamp_card_layer(self.fusion_base if self.fusion_base is not None else 1),
            'temp_swift_value': self.temp_swift_value,
            'temp_heavy_value': self.temp_heavy_value,
            'temp_magic_heavy_value': self.temp_magic_heavy_value,
            'charge_value': max(0, int(self.charge_value or 0)),
            'hand_blind_turns': self.hand_blind_turns,
            'blind_level': 1 if self.hand_blind_turns > 0 else 0,
            'extra_hits': clamp_card_extra_hits(self.extra_hits),
            'setup_modifiers': list(self.setup_modifiers) if self.setup_modifiers else [],
            'custom_vars': (
                copy.deepcopy(custom_vars)
                if isinstance(custom_vars, dict) and (type(custom_vars) is not dict or custom_vars)
                else {}
            ),
        }

    @staticmethod
    def from_dict(d: dict) -> 'CardInstance':
        return CardInstance(
            def_id=d['def_id'],
            instance_id=d['instance_id'],
            cost_e_override=d.get('cost_e_override'),
            cost_m_override=d.get('cost_m_override'),
            fission_count=max(0, clamp_card_layer(d.get('fission_level', d.get('fission_count', 0) + 1)) - 1),
            fusion_multiplier=float(clamp_card_layer(d.get('fusion_level', d.get('fusion_multiplier', 1.0)))),
            fission_level=clamp_card_layer(d.get('fission_level', d.get('fission_count', 0) + 1)),
            fusion_level=clamp_card_layer(d.get('fusion_level', d.get('fusion_multiplier', 1.0))),
            mimic_discount=d.get('mimic_discount', 0),
            bonus_damage=max(0, int(d.get('bonus_damage', 0))),
            held_turns=max(0, int(d.get('held_turns', 0))),
            return_to_hand_turns=max(0, int(d.get('return_to_hand_turns', 0))),
            instance_flags=normalize_card_flags(d.get('instance_flags', [])),
            disabled_flags=normalize_card_flags(d.get('disabled_flags', [])),
            swift_value=max(0, int(d.get('swift_value', 0))),
            magic_swift_value=max(0, int(d.get('magic_swift_value', 0))),
            heavy_value=max(0, int(d.get('heavy_value', 0))),
            power_value=clamp_card_power(d.get('power_value', 0)),
            power_base=(clamp_card_power(d['power_base']) if 'power_base' in d else None),
            fission_base=(clamp_card_layer(d['fission_base']) if 'fission_base' in d else None),
            fusion_base=(clamp_card_layer(d['fusion_base']) if 'fusion_base' in d else None),
            temp_swift_value=max(0, int(d.get('temp_swift_value', 0))),
            temp_heavy_value=max(0, int(d.get('temp_heavy_value', 0))),
            temp_magic_heavy_value=max(0, int(d.get('temp_magic_heavy_value', 0))),
            charge_value=max(0, int(d.get('charge_value', 0))),
            hand_blind_turns=max(0, int(d.get('hand_blind_turns', d.get('blind_level', 0)))),
            extra_hits=clamp_card_extra_hits(d.get('extra_hits', 0)),
            setup_modifiers=set(str(x) for x in (d.get('setup_modifiers') or []) if x),
            custom_vars=copy.deepcopy(d.get('custom_vars', {}) or {}),
        )

    @property
    def __deepcopy__(self) -> Callable[[dict[int, Any]], 'CardInstance']:
        # Leave subclass and custom reduction protocols to the standard copier.
        if (
            not _CARD_COPY_USES_ATOMIC_MEMO
            or type(self) is not CardInstance
            or CardInstance in copyreg.dispatch_table
            or CardInstance.__bases__ != (object,)
            or type(self.__dict__) is not dict
            or not _CARD_COPY_STATE_HOOKS.isdisjoint(self.__dict__)
            or not _CARD_COPY_STATE_HOOKS.isdisjoint(CardInstance.__dict__)
        ):
            raise AttributeError('__deepcopy__')
        return self._copy_instance_state

    def _copy_instance_state(self, memo: dict[int, Any]) -> 'CardInstance':
        if type(memo) is not dict or id(CardInstance) in memo:
            # Custom memos can observe lookup order or substitute the constructor type.
            return copy._reconstruct(self, memo, *self.__reduce_ex__(4))
        clone = CardInstance.__new__(CardInstance)
        memo[id(self)] = clone
        source = self.__dict__
        if not source:
            return clone
        state_key = id(source)
        if state_key not in memo:
            state = {}
            memo[state_key] = state
            if copy_plain_attributes is None or not copy_plain_attributes(
                source, state, memo,
            ):
                for key, value in source.items():
                    kind = type(value)
                    if kind in _CARD_COPY_ATOMS:
                        copied_value = memo.get(id(value), value)
                    elif (kind is dict or (kind is set and set not in copyreg.dispatch_table)) and not value:
                        value_key = id(value)
                        if value_key not in memo:
                            memo[value_key] = kind()
                            memo.setdefault(id(memo), []).append(value)
                        copied_value = memo[value_key]
                    else:
                        copied_value = copy.deepcopy(value, memo)
                    copied_key = memo.get(id(key), key) if type(key) is str else copy.deepcopy(key, memo)
                    state[copied_key] = copied_value
            # The source dictionary stays alive while the caller uses the memo.
            memo.setdefault(id(memo), []).append(source)
        else:
            state = memo[state_key]
        slots = None
        if isinstance(state, tuple) and len(state) == 2:
            state, slots = state
        if state is not None:
            clone.__dict__.update(state)
        if slots is not None:
            for name, value in slots.items():
                setattr(clone, name, value)
        return clone

    def copy(self) -> 'CardInstance':
        c = CardInstance(
            def_id=self.def_id,
            instance_id=_new_instance_id(),
            cost_e_override=self.cost_e_override,
            cost_m_override=self.cost_m_override,
            fission_count=max(0, clamp_card_layer(self.fission_level) - 1),
            fusion_multiplier=float(clamp_card_layer(self.fusion_level)),
            fission_level=clamp_card_layer(self.fission_level),
            fusion_level=clamp_card_layer(self.fusion_level),
            mimic_discount=self.mimic_discount,
            bonus_damage=self.bonus_damage,
            held_turns=self.held_turns,
            return_to_hand_turns=self.return_to_hand_turns,
            instance_flags=set(self.instance_flags),
            disabled_flags=set(self.disabled_flags),
            swift_value=self.swift_value,
            magic_swift_value=self.magic_swift_value,
            heavy_value=self.heavy_value,
            power_value=self.power_value,
            power_base=self.power_base,
            fission_base=self.fission_base,
            fusion_base=self.fusion_base,
            temp_swift_value=self.temp_swift_value,
            temp_heavy_value=self.temp_heavy_value,
            temp_magic_heavy_value=self.temp_magic_heavy_value,
            charge_value=self.charge_value,
            hand_blind_turns=self.hand_blind_turns,
            extra_hits=clamp_card_extra_hits(self.extra_hits),
            setup_modifiers=set(self.setup_modifiers),
            custom_vars=copy.deepcopy(self.custom_vars) if isinstance(self.custom_vars, dict) else {},
        )
        return c


# Preserve the starting registry order for seeded draws and historical stats.
_BASE_CARD_ORDER = (
    'Basic', 'Bone', 'Stinger', 'Sand', 'Wing',
    'Light', 'Dust', 'Fang', 'Triangle', 'MagicBone',
    'MagicStinger', 'Fission', 'Fusion', 'Iris', 'Fire',
    'Fries', 'Rose', 'ManaOrb', 'Coffee', 'Chilli',
    'Chromosome', 'Sewage', 'MagicSewage', 'Mimic', 'Yggdrasil',
    'Leaf', 'Yucca', 'Disc', 'Battery', 'MagicLeaf',
    'MagicYucca', 'MagicBattery', 'Powder', 'GoldenLeaf', 'MagicGoldenLeaf',
    'Pincer', 'Cancer', 'Corruption', 'Mark', 'Mine',
    'Bubble', 'Nazar', 'MagicNazar', 'GoldenNazar', 'MagicBubble',
)


def _initial_card_defs() -> Dict[str, CardDef]:
    from mod_loader import load_base_card_defs

    definitions = {
        ERROR_CARD_ID: CardDef(
            ERROR_CARD_ID, 'Error', '错误', 0, 0, 'bloom', 0, 'Common',
            '哎呀，你怎么会看到这张牌？', '这是一个错误，请联系服务器管理员',
        ),
    }
    definitions.update(load_base_card_defs(_BASE_CARD_ORDER))
    return definitions


CARD_DEFS = _initial_card_defs()


DRAFT_RATIO = {'thorn': 6, 'bloom': 4, 'root': 3, 'guard': 2}
DRAFT_REROLLS = 3
ALL_MOD_SHARED_CARD_IDS = frozenset({'Sewage'})
FIXED_GLOBAL_DRAFT_WEIGHT_RATIOS = {
    # Keep Sewage at a fixed 14% within the Bloom draft pool.
    # The weight is adjusted when extra Bloom mod cards enter the draft pool.
    'Sewage': (14, 100),
}
HAND_LIMIT = 7
DRAW_PER_TURN = 3
ELIXIR_RECOVERY = 5
BASE_MAX_HEALTH = 100
BASE_MAX_ELIXIR = 10
BASE_MAX_MAGIC = 10
INITIAL_HEALTH = 100
INITIAL_ELIXIR = 5
INITIAL_MAGIC = 0
FIRST_PLAYER_ELIXIR = 3
SECOND_PLAYER_HEALTH = 100
DECK_SIZE = 15
INITIAL_HAND_SIZE = 5
FIRST_PLAYER_HAND_SIZE = 3


def fixed_same_type_draw_ratio(def_id: str) -> Optional[float]:
    ratio = FIXED_GLOBAL_DRAFT_WEIGHT_RATIOS.get(str(def_id or ''))
    if not ratio:
        return None
    numerator, denominator = ratio
    if not denominator:
        return None
    return max(0.0, float(numerator) / float(denominator))


def _effective_draft_weights(allowed_def_ids: Optional[Set[str]] = None) -> Dict[str, float]:
    allowed = {}
    for def_id, card_def in CARD_DEFS.items():
        if allowed_def_ids is not None and def_id not in allowed_def_ids:
            continue
        count = max(0, int(getattr(card_def, 'count', 0) or 0))
        if count <= 0:
            continue
        allowed[def_id] = float(count)

    by_type_fixed = {}
    for def_id in FIXED_GLOBAL_DRAFT_WEIGHT_RATIOS:
        if def_id not in allowed or def_id not in CARD_DEFS:
            continue
        by_type_fixed.setdefault(CARD_DEFS[def_id].card_type, []).append(def_id)

    for card_type, fixed_ids in by_type_fixed.items():
        fixed_ratio_sum = 0.0
        for def_id in fixed_ids:
            numerator, denominator = FIXED_GLOBAL_DRAFT_WEIGHT_RATIOS[def_id]
            if denominator:
                fixed_ratio_sum += max(0.0, float(numerator) / float(denominator))
        other_total = sum(
            weight for def_id, weight in allowed.items()
            if def_id not in fixed_ids and CARD_DEFS.get(def_id) and CARD_DEFS[def_id].card_type == card_type
        )
        if other_total <= 0 or fixed_ratio_sum <= 0 or fixed_ratio_sum >= 1:
            continue
        for def_id in fixed_ids:
            numerator, denominator = FIXED_GLOBAL_DRAFT_WEIGHT_RATIOS[def_id]
            target_ratio = max(0.0, float(numerator) / float(denominator)) if denominator else 0.0
            if target_ratio > 0:
                allowed[def_id] = target_ratio * other_total / (1.0 - fixed_ratio_sum)
    return allowed


def same_type_draw_probabilities(allowed_def_ids: Optional[Set[str]] = None) -> Dict[str, float]:
    """Return each card's weighted share among eligible cards of the same type."""
    weights = _effective_draft_weights(allowed_def_ids)
    totals: Dict[str, float] = {}
    for def_id, weight in weights.items():
        card_def = CARD_DEFS.get(def_id)
        if card_def is None:
            continue
        card_type = str(getattr(card_def, 'card_type', '') or '')
        totals[card_type] = totals.get(card_type, 0.0) + max(0.0, float(weight or 0.0))

    probabilities = {}
    for def_id, weight in weights.items():
        card_def = CARD_DEFS.get(def_id)
        if card_def is None:
            continue
        total = totals.get(str(getattr(card_def, 'card_type', '') or ''), 0.0)
        probabilities[def_id] = max(0.0, float(weight or 0.0)) / total if total > 0 else 0.0
    return probabilities


def build_draft_pool(allowed_def_ids: Optional[Set[str]] = None) -> List[CardInstance]:
    pool = []
    for def_id, weight in _effective_draft_weights(allowed_def_ids).items():
        card = CardInstance(def_id=def_id)
        card.draft_weight = weight
        pool.append(card)
    return pool


def create_deck_from_draft(picked_def_ids: List[str], allowed_def_ids: Optional[Set[str]] = None) -> List[CardInstance]:
    deck = []
    for def_id in picked_def_ids:
        if allowed_def_ids is not None and def_id not in allowed_def_ids:
            continue
        deck.append(CardInstance(def_id=def_id))
    random.shuffle(deck)
    return deck
