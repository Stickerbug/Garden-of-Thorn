from dataclasses import dataclass, field
from typing import Callable, Dict, List, Set, Optional, Any
import random
import copy
import copyreg

from gtn.rules.card_state_copy import copy_plain_attributes

ERROR_CARD_ID = 'Error'
MAX_CARD_LAYER = 64
MAX_CARD_EXTRA_HITS = 32
MAX_DAMAGE_HITS = 100
MAX_CARD_POWER = 1024
YGGDRASIL_HEAL = 25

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
    try:
        return min(MAX_CARD_EXTRA_HITS, max(0, int(value)))
    except Exception:
        return 0


def clamp_damage_hits(value: Any) -> int:
    try:
        return min(MAX_DAMAGE_HITS, max(1, int(value)))
    except Exception:
        return 1


def clamp_card_power(value: Any) -> int:
    try:
        return min(MAX_CARD_POWER, int(value))
    except Exception:
        return 0


def card_trigger_ready_turns(card_def: Any) -> int:
    """Return how many turns an equipment needs before its trigger is usable.

    Cards whose description omits "已装备1回合时" declare ``ready_turns: 0`` in
    their ``on_equipment_trigger`` event and can be triggered immediately.
    """
    events = getattr(card_def, 'v2_events', None)
    if isinstance(events, dict):
        event_def = events.get('on_equipment_trigger')
        if isinstance(event_def, dict):
            value = event_def.get('ready_turns', event_def.get('requires_equipped_turns', 1))
            try:
                return max(0, int(value))
            except (TypeError, ValueError):
                return 1
    for effect in getattr(card_def, 'effects', []) or []:
        if not isinstance(effect, dict) or effect.get('type') != 'on_equipment_trigger':
            continue
        params = effect.get('params') or {}
        value = params.get('ready_turns', params.get('requires_equipped_turns', 1))
        try:
            return max(0, int(value))
        except (TypeError, ValueError):
            return 1
    return 1


CARD_FLAG_ALIASES = {
    'tag_troll_cards:exile': 'exile',
    'troll_cards:exile': 'exile',
    'tag_troll_cards_exile': 'exile',
    'troll_cards_exile': 'exile',
    'sticky': 'rebound',
    'tag_sticky': 'rebound',
    'tag_thorn_cards_supplement_1:sticky': 'rebound',
    'thorn_cards_supplement_1:sticky': 'rebound',
    'tag_thorn_cards_supplement_1_sticky': 'rebound',
    'thorn_cards_supplement_1_sticky': 'rebound',
    'copy': 'copy',
    'unique': 'unique',
    'swift': 'swift',
    'stealth': 'stealth',
    'hidden': 'stealth',
    'revealed': 'revealed',
    'wide_strike': 'wide_strike',
    'tag_wide_strike': 'wide_strike',
    'waves': 'wide_strike',
    'tag_waves': 'wide_strike',
    'ocean:wide_strike': 'wide_strike',
    'tag_ocean:wide_strike': 'wide_strike',
    'tag_ocean_wide_strike': 'wide_strike',
    'self_target': 'self_target',
    'tag_self_target': 'self_target',
    'blade': 'self_target',
    'tag_blade': 'self_target',
    'ocean:self_target': 'self_target',
    'tag_ocean:self_target': 'self_target',
    'tag_ocean_self_target': 'self_target',
    '自刃': 'self_target',
    '广域打击': 'wide_strike',
    'floating': 'floating',
    'tag_floating': 'floating',
    'void:floating': 'floating',
    'tag_void:floating': 'floating',
    'tag_void_floating': 'floating',
    '漂浮': 'floating',
    'temp_magic_heavy': 'temp_magic_heavy',
    'tag_temp_magic_heavy': 'temp_magic_heavy',
    'void:temp_magic_heavy': 'temp_magic_heavy',
    'tag_void:temp_magic_heavy': 'temp_magic_heavy',
    'tag_void_temp_magic_heavy': 'temp_magic_heavy',
    '暂时魔力沉重': 'temp_magic_heavy',
    'heavy': 'heavy',
    'tag_heavy': 'heavy',
    '沉重': 'heavy',
    '吸附': 'attract',
    # 双加数体系（设计 2026-10-01）：「不灭:属性」写入路由标签——该属性对
    # 暂时位的一切写操作改为对留存位。规范名 unfading_power / unfading_fission；
    # 旧名 amplify / preserve_fission 仅作为输入别名保留（存量卡数据与旧回放兼容）。
    'unfading_power': 'unfading_power',
    'unfading:power': 'unfading_power',
    'tag_unfading_power': 'unfading_power',
    '不灭：威力': 'unfading_power',
    '不灭:威力': 'unfading_power',
    'amplify': 'unfading_power',
    'tag_amplify': 'unfading_power',
    'unfading_fission': 'unfading_fission',
    'unfading:fission': 'unfading_fission',
    'tag_unfading_fission': 'unfading_fission',
    '不灭：裂变': 'unfading_fission',
    '不灭:裂变': 'unfading_fission',
    'preserve_fission': 'unfading_fission',
    'tag_preserve_fission': 'unfading_fission',
    'ocean:preserve_fission': 'unfading_fission',
    'flag_ocean:preserve_fission': 'unfading_fission',
}

# Known vanilla flags that can be referenced by namespace-prefixed tags
_VANILLA_FLAGS = {
    'precision', 'exile', 'non_stackable', 'indestructible', 'sprout',
    'symbiosis', 'attract', 'ethereal', 'void', 'self_only', 'uncancellable',
    'infinite_exclude', 'rebound', 'copy', 'unique',
    'swift', 'stealth', 'revealed', 'rebound', 'nothingness',
    'team_limited', 'team_unique', 'power', 'magic_swift',
    'temp_swift', 'temp_heavy', 'temp_magic_heavy', 'heavy', 'wide_strike', 'self_target',
    'floating', 'charge', 'ocean_blinded', 'sublime', 'unfading_power', 'unfading_fission', 'stand_ready',
}


def normalize_card_flag(flag: Any) -> str:
    text = str(flag or '').strip()
    if not text:
        return ''
    lower = text.lower()
    if lower in CARD_FLAG_ALIASES:
        return CARD_FLAG_ALIASES[lower]
    # Auto-strip namespace prefix for known vanilla flags (e.g. "factory:rebound" -> "rebound")
    if ':' in lower:
        _, local = lower.split(':', 1)
        if local in _VANILLA_FLAGS:
            return local
    return text


def normalize_card_flags(flags) -> Set[str]:
    if not flags:
        return set()
    if isinstance(flags, str):
        raw_items = [item.strip() for item in flags.replace(',', ' ').split()]
    elif isinstance(flags, dict):
        raw_items = [item for item, enabled in flags.items() if enabled]
    else:
        raw_items = list(flags)
    return {flag for flag in (normalize_card_flag(item) for item in raw_items) if flag}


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
        added = normalize_card_flags(self.instance_flags)
        disabled = normalize_card_flags(self.disabled_flags)
        return (base | added) - disabled

    def to_dict(self) -> dict:
        return {
            'def_id': self.def_id,
            'instance_id': self.instance_id,
            'cost_e_override': self.cost_e_override,
            'cost_m_override': self.cost_m_override,
            'fission_count': max(0, clamp_card_layer(self.fission_level) - 1),
            'fusion_multiplier': float(clamp_card_layer(self.fusion_level)),
            'fission_level': clamp_card_layer(self.fission_level),
            'fusion_level': clamp_card_layer(self.fusion_level),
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
            'custom_vars': copy.deepcopy(self.custom_vars) if isinstance(self.custom_vars, dict) else {},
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


CARD_DEFS: Dict[str, CardDef] = {}


def _reg(card_def: CardDef):
    CARD_DEFS[card_def.id] = card_def


_reg(CardDef(ERROR_CARD_ID, 'Error', '错误', 0, 0, 'bloom', 0, 'Common',
             '哎呀，你怎么会看到这张牌？', '这是一个错误，请联系服务器管理员',
             flags={'infinite_exclude'}))


_reg(CardDef('Basic', 'Basic', '基本', 1, 0, 'thorn', 10, 'Common',
             '最基本的卡牌。', '造成8D'))

_reg(CardDef('Bone', 'Bone', '骨头', 2, 0, 'thorn', 5, 'Common',
             '坚固且好用。', '造成12D'))

_reg(CardDef('Stinger', 'Stinger', '刺', 4, 0, 'thorn', 5, 'Common',
             '一击造成大量伤害。', '造成20D', flags={'precision'}))

_reg(CardDef('Sand', 'Sand', '沙子', 2, 0, 'thorn', 5, 'Common',
             '因为是一把，所以可以造成多次伤害。', '造成3D×4（4子瓣）'))

_reg(CardDef('Wing', 'Wing', '翅膀', 3, 0, 'thorn', 5, 'Common',
             '回旋的翅膀连续两次打击对手。', '造成8D×2（2子瓣）'))

_reg(CardDef('Light', 'Light', '轻', 0, 0, 'thorn', 5, 'Common',
             '轻如鸿毛，却能伤人两次。', '造成2D×2（2子瓣）'))

_reg(CardDef('Dust', 'Dust', '灰尘', 1, 0, 'thorn', 0, 'Common',
             '轻轻一吹，四散无踪。', '造成1D×2（2子瓣）',
             flags={'symbiosis'}))

_reg(CardDef('Fang', 'Fang', '尖牙', 2, 0, 'thorn', 5, 'Common',
             '吸取对手的生命来为你回复。', '对目标造成8D；造成实际伤害时，回复自己向下取整(实际伤害×50%)的H'))

_reg(CardDef('Triangle', 'Triangle', '三角形', 2, 0, 'thorn', 8, 'Common',
             '量变引起质变。', '造成8D；打出时本牌+1暂时威力；造成伤害时，自己手牌、抽牌堆、弃牌堆中的攻击牌+1暂时威力（含本牌）'))

_reg(CardDef('MagicBone', 'Magic Bone', '魔法骨头', 0, 4, 'thorn', 5, 'Common',
             '魔力凝聚的骨头，穿透力更强。', '造成15D'))

_reg(CardDef('MagicStinger', 'Magic Stinger', '魔法刺', 0, 8, 'thorn', 5, 'Common',
             '魔力加持的尖刺，威力巨大。', '造成30D', flags={'precision'}))

_reg(CardDef('Fission', 'Fission', '裂变', 0, 0, 'bloom', 4, 'Common',
             '将一次攻击分裂为多次。', '选择一张手中的攻击牌，将其裂变层数增加2',
             flags={'exile', 'self_only', 'mark:fission'},
             image='card-art/Fission.svg', image_url='card-art/Fission.svg',
             upgraded_image='assets/cards/fission+1.svg', upgraded_image_url='assets/cards/fission+1.svg'))

_reg(CardDef('Fusion', 'Fusion', '聚变', 0, 0, 'bloom', 4, 'Common',
             '将相同的攻击聚合为一击。', '选择自己手中2张同名攻击牌，将其聚变层数相加，其他特殊效果层数分别保留最大值，合并为1张牌；每层额外聚变使原始花费增加50%（向下取整）',
             flags={'self_only', 'mark:fusion'},
             image='card-art/Fusion.svg', image_url='card-art/Fusion.svg'))

_reg(CardDef('Iris', 'Iris', '鸢尾', 3, 0, 'bloom', 3, 'Common',
             '美丽而致命。', '施加10层中毒'))

_reg(CardDef('Fire', 'Fire', '火', 2, 0, 'bloom', 3, 'Common',
             '缓慢但持久地灼烧对手。', '造成2层灼烧',
             flags={'rebound'}))

_reg(CardDef('Fries', 'Fries', '薯条', 2, 0, 'bloom', 5, 'Common',
             '高热量食品，补充大量生命。', '+12H'))

_reg(CardDef('Rose', 'Rose', '玫瑰', 1, 0, 'bloom', 10, 'Common',
             '这花香可以为你回复生命。', '+7H'))

_reg(CardDef('ManaOrb', 'Mana Orb', '魔法球', 1, 0, 'bloom', 5, 'Common',
             '孕育魔力的小球。', '+3M'))

_reg(CardDef('Coffee', 'Coffee', '咖啡', 0, 0, 'bloom', 5, 'Common',
             '可以用来提神，当然，小心耐药性。', '回复目标1E；目标本局第一次受到此效果时，额外回复1E'))

_reg(CardDef('Chilli', 'Chilli', '辣椒', 0, 0, 'bloom', 5, 'Common',
             '太过辛辣，让你不得不用一张牌解辣。', '丢弃一张牌，然后抽一张牌',
             flags={'self_only'}))

_reg(CardDef('Chromosome', 'Chromosome', '染色体', 1, 0, 'bloom', 2, 'Common',
             '从基因中提取记忆，寻找所需之牌。', '从弃牌堆中选择一张牌将其加入手中，并使其获得共生',
             flags={'mark:chromosome'}))

_reg(CardDef('Sewage', 'Sewage', '污水', 2, 0, 'bloom', 10, 'Common',
             '腐蚀一切装备。', '选择目标一张装备摧毁',
             flags={'mark:sewage'}))

_reg(CardDef('MagicSewage', 'Magic Sewage', '魔法污水', 0, 6, 'bloom', 3, 'Common',
             '至死方休！', '摧毁场上所有装备；每摧毁1张装备，回复自己1E',
             flags={'self_only', 'mark:magicsewage'}))

_reg(CardDef('Mimic', 'Mimic', '拟态', 0, 0, 'bloom', 2, 'Common',
             '完美模仿。', '选择自己1张手牌，额外消耗其特殊效果超出初始值的层数总和一半的E（向上取整）；将其费用不变、特殊效果层数减半（向上取整）的复制加入手中',
             flags={'exile', 'self_only', 'mark:mimic'}))

_reg(CardDef('Yggdrasil', 'Yggdrasil', '世界树之叶', 2, 0, 'bloom', 0, 'Super',
             '神奇的树叶。可以使人死而复生。',
             f'回复目标{YGGDRASIL_HEAL}H；自己受到致命伤害时，将自己H设为5，抽3张牌，清除所有效果，无敌直到触发者的下一个回合开始或其阵亡，并放逐此牌；打出时可以选择阵亡玩家，使其复活并触发上述效果',
             flags={'sublime'}))

_reg(CardDef('Leaf', 'Leaf', '叶子', 1, 0, 'root', 5, 'Common',
             '基础的装备之一，可以回复生命亦可造成伤害。',
             '装备拥有者回合开始时，回复目标1H；若已装备一回合，可花费1E，触发：摧毁本装备；选择一个目标，对其造成8D',
             trigger_cost_e=1))

_reg(CardDef('Yucca', 'Yucca', '丝兰', 4, 0, 'root', 5, 'Common',
             '在平缓的回合后积蓄更多生机。', '自己回合开始时+3H；若上个自己的回合造成的实际伤害低于10D，则额外+7H'))

_reg(CardDef('Disc', 'Disc', '圆盘', 3, 0, 'root', 3, 'Common',
             '坚实的护盾，减免来袭的伤害。', '+2A'))

_reg(CardDef('Battery', 'Battery', '电池', 3, 0, 'root', 5, 'Common',
             '受击时会漏电。', '目标受到D时，对攻击者造成3电伤'))

_reg(CardDef('MagicLeaf', 'Magic Leaf', '魔法叶', 1, 0, 'root', 5, 'Common',
             '不再能造成伤害了，但它可以回复魔力。',
             '装备拥有者回合开始时，回复目标1M；可花费3M，触发：摧毁本装备；选择一个目标，对其造成8D',
             trigger_cost_e=0, trigger_cost_m=3))

_reg(CardDef('MagicYucca', 'Magic Yucca', '魔法丝兰', 4, 0, 'root', 5, 'Common',
             '生成更多魔力。', '装备存在时，目标M上限+5；使用时及目标回合开始抽牌前，将一张[魔法球][共生+放逐+虚无]加入目标手牌'))

_reg(CardDef('MagicBattery', 'Magic Battery', '魔法电池', 3, 0, 'root', 3, 'Common',
             '每次受击都会激发魔力涌动。', '装备存在时，每当目标受到D，回复装备拥有者1M，每回合最多回复3M'))

_reg(CardDef('Powder', 'Powder', '粉末', 4, 0, 'root', 5, 'Common',
             '使你加快速度的神秘粉末。', '自己回合开始时+2E'))

_reg(CardDef('GoldenLeaf', 'Golden Leaf', '黄金叶', 3, 0, 'root', 5, 'Common',
             '这闪亮的叶子能为你带来额外的抽牌机会。', '手牌爆牌上限+1；自己回合开始时多抽一张牌'))

_reg(CardDef('MagicGoldenLeaf', 'Magic Golden Leaf', '魔法黄金叶', 0, 1, 'root', 3, 'Epic',
             '闪耀的叶片将魔力收束成更大的空间。', '装备存在时，目标手中所有0E卡牌不占用手牌上限'))

_reg(CardDef('Pincer', 'Pincer', '螫针', 4, 0, 'root', 3, 'Common',
             '毒素可以减缓对手行动，但小心别划伤自己。', '装备时，每回合对目标施加1层超载'))

_reg(CardDef('Cancer', 'Cancer', '癌细胞', 4, 0, 'root', 2, 'Common',
             '无法根除的恶性细胞。', '对目标施加1层淬毒', flags={'indestructible'}))

_reg(CardDef('Corruption', 'Corruption', '腐化', 0, 0, 'root', 2, 'Common',
             '伤敌一千，自损八百。', '自下个回合开始，全场所有伤害变为1.5倍（向上取整）', flags={'indestructible', 'self_only', 'unique', 'team_unique'}))

_reg(CardDef('Mark', 'Mark', '标记', 4, 0, 'root', 3, 'Common',
             '你被标记了！', '若已装备一回合，可花费0E，触发：摧毁本装备；对目标施加1层眩晕',
             trigger_cost_e=0))

_reg(CardDef('Mine', 'Mine', '地雷', 3, 0, 'root', 3, 'Common',
             '它很危险，但需要一回合准备。',
             '若已装备一回合，可花费0E，触发：摧毁本装备；选择一个目标，对其造成20D',
             trigger_cost_e=0))

_reg(CardDef('Bubble', 'Bubble', '泡泡', 2, 0, 'guard', 10, 'Common',
             '闪！', '获得1层闪避（敌方使用攻击牌时）',
             response_trigger='thorn'))

_reg(CardDef('Nazar', 'Nazar', '邪眼护符', 5, 0, 'guard', 3, 'Common',
             '邪眼的力量似乎为你减免了大部分伤害。', '使自己获得3层邪眼  响应：被作为攻击牌目标',
             response_trigger='thorn'))

_reg(CardDef('MagicNazar', 'Magic Nazar', '魔法邪眼', 2, 0, 'guard', 3, 'Common',
             '有魔力的护符，让敌方的低耗技能化为虚无。', '使自己获得2层魔法邪眼  响应：敌方使用技能牌',
             response_trigger='bloom'))

_reg(CardDef('GoldenNazar', 'Golden Nazar', '黄金邪眼', 4, 0, 'guard', 5, 'Unusual',
             '镀金的护符会为装备留下最后一道防线。', '响应：自身装备即将被摧毁；所有自身装备获得2层装备护甲。装备护甲：存在时，若装备将被摧毁，则使其不被摧毁并消耗1层装备护甲',
             response_trigger='equipment_destroy'))

_reg(CardDef('MagicBubble', 'Magic Bubble', '魔法泡泡', 0, 4, 'guard', 3, 'Common',
             '泡泡的魔法版本。', '使所响应的技能牌失效  响应：敌方使用技能牌',
             response_trigger='bloom'))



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


def generate_draft_options(
    pool: List[CardInstance],
    card_type: str,
    count: int = 3,
    exclude_def_ids: List[str] = None,
    forbidden_def_ids: Optional[Set[str]] = None,
) -> List[CardInstance]:
    forbidden = set(forbidden_def_ids or set())
    type_cards = [
        c for c in pool
        if c.card_def.card_type == card_type and c.def_id not in forbidden
    ]
    def weighted_unique_sample(cards: List[CardInstance], sample_count: int) -> List[CardInstance]:
        first_by_id = {}
        weights = {}
        for card in cards:
            if card.def_id not in first_by_id:
                first_by_id[card.def_id] = card
                weights[card.def_id] = 0
            weights[card.def_id] += max(0.0, float(getattr(card, 'draft_weight', 1.0) or 0.0))
        ids = list(first_by_id.keys())
        picked = []
        while ids and len(picked) < sample_count:
            choice = random.choices(ids, weights=[weights[i] for i in ids], k=1)[0]
            picked.append(first_by_id[choice])
            ids.remove(choice)
        return picked

    unique_cards = weighted_unique_sample(type_cards, len(type_cards))
    exclude = set(exclude_def_ids) if exclude_def_ids else set()
    available = [c for c in unique_cards if c.def_id not in exclude]
    if len(available) >= count:
        return weighted_unique_sample([c for c in type_cards if c.def_id not in exclude], count)
    if len(available) > 0:
        needed = count - len(available)
        fallback = [c for c in unique_cards if c.def_id in exclude]
        if fallback:
            return available + weighted_unique_sample([c for c in type_cards if c.def_id in exclude], min(needed, len(fallback)))
        return available
    return weighted_unique_sample(type_cards, min(count, len(unique_cards)))


def ensure_first_bloom_draft_includes_sewage(
    pool: List[CardInstance],
    options: List[CardInstance],
    card_type: str,
    previous_types: List[str],
) -> List[CardInstance]:
    result = list(options or [])
    if card_type != 'bloom' or 'bloom' in (previous_types or []):
        return result
    if any(card.def_id == 'Sewage' for card in result):
        return result
    sewage = next((card for card in pool if card.def_id == 'Sewage'), None)
    if sewage is None:
        return result
    if result:
        result[-1] = sewage
    else:
        result.append(sewage)
    return result


def create_random_weighted_deck_def_ids(count: int = DECK_SIZE, allowed_def_ids: Optional[Set[str]] = None) -> List[str]:
    by_type: Dict[str, Tuple[List[str], List[float]]] = {}
    effective_weights = _effective_draft_weights(allowed_def_ids)
    for def_id, card_def in CARD_DEFS.items():
        if def_id == ERROR_CARD_ID:
            continue
        if allowed_def_ids is not None and def_id not in allowed_def_ids:
            continue
        if 'team_limited' in normalize_card_flags(getattr(card_def, 'flags', set()) or set()):
            continue
        weight_value = max(0.0, float(effective_weights.get(def_id, 0.0) or 0.0))
        if weight_value <= 0:
            continue
        ids, weights = by_type.setdefault(card_def.card_type, ([], []))
        ids.append(def_id)
        weights.append(weight_value)
    picked: List[str] = []

    def pick_with_unique_rule(ids: List[str], weights: List[float], amount: int) -> List[str]:
        available_ids = list(ids)
        available_weights = list(weights)
        selected: List[str] = []
        for _ in range(max(0, int(amount or 0))):
            if not available_ids:
                break
            chosen = random.choices(available_ids, weights=available_weights, k=1)[0]
            selected.append(chosen)
            card_def = CARD_DEFS.get(chosen)
            if card_def is not None and 'unique' in normalize_card_flags(getattr(card_def, 'flags', set()) or set()):
                index = available_ids.index(chosen)
                del available_ids[index]
                del available_weights[index]
        return selected

    for card_type, quota in DRAFT_RATIO.items():
        ids, weights = by_type.get(card_type, ([], []))
        if not ids:
            continue
        quota = max(0, int(quota or 0))
        if card_type == 'bloom' and 'Sewage' in ids and quota > 0:
            picked.append('Sewage')
            quota -= 1
        if quota > 0:
            type_candidates = list(zip(ids, weights))
            if (
                'Sewage' in picked
                and 'Sewage' in CARD_DEFS
                and 'unique' in normalize_card_flags(getattr(CARD_DEFS['Sewage'], 'flags', set()) or set())
            ):
                type_candidates = [item for item in type_candidates if item[0] != 'Sewage']
            if type_candidates:
                type_ids, type_weights = zip(*type_candidates)
                picked.extend(pick_with_unique_rule(list(type_ids), list(type_weights), quota))
    if not picked:
        return []
    target_count = max(0, int(count or 0))
    if len(picked) < target_count:
        all_ids = []
        all_weights = []
        for ids, weights in by_type.values():
            all_ids.extend(ids)
            all_weights.extend(weights)
        if all_ids:
            already_unique = {
                def_id
                for def_id in picked
                if def_id in CARD_DEFS
                and 'unique' in normalize_card_flags(getattr(CARD_DEFS[def_id], 'flags', set()) or set())
            }
            filtered = [
                (def_id, weight)
                for def_id, weight in zip(all_ids, all_weights)
                if def_id not in already_unique
            ]
            if filtered:
                fill_ids, fill_weights = zip(*filtered)
                picked.extend(pick_with_unique_rule(list(fill_ids), list(fill_weights), target_count - len(picked)))
    return picked[:target_count]


def create_deck_from_draft(picked_def_ids: List[str], allowed_def_ids: Optional[Set[str]] = None) -> List[CardInstance]:
    deck = []
    for def_id in picked_def_ids:
        if allowed_def_ids is not None and def_id not in allowed_def_ids:
            continue
        deck.append(CardInstance(def_id=def_id))
    random.shuffle(deck)
    return deck
