"""PvP match defaults, player and equipment state, and card snapshot helpers."""
import json
import math
import random
from collections.abc import Iterable
from types import MethodType
from typing import TYPE_CHECKING, Dict, List, Optional

from cards import (
    BASE_MAX_ELIXIR,
    BASE_MAX_HEALTH,
    BASE_MAX_MAGIC,
    CARD_DEFS,
    DRAFT_REROLLS,
    ERROR_CARD_ID,
    HAND_LIMIT,
    INITIAL_ELIXIR,
    INITIAL_HEALTH,
    INITIAL_MAGIC,
    CardDef,
    CardInstance,
    _new_instance_id,
    clamp_card_layer,
    clamp_card_power,
)
from gtn.infrastructure.runtime_budget import ActionWorkBudgetExceeded
from gtn.rules.card_declarations import card_has_flag, card_identity, card_reset_properties, declared_card_value
from gtn.rules.card_flags import card_flags_include
from gtn.rules import draw_damage_snapshot
from gtn.rules.equipment_draw_damage import DRAW_DAMAGE_RECORD, DRAW_DAMAGE_TOTALS
from gtn.rules.status_projection import STATUS_IMMUNITY_KEYS, stored_immunity_layers
from mod_runtime_v2 import LoopBreak, LoopContinue

if TYPE_CHECKING:
    from game_engine import GameEngine


InitialDeckSnapshot = list[dict[str, object]] | bytes
_CARD_TO_DICT = CardInstance.to_dict


def initialize_pvp_state(engine: 'GameEngine', seat_count: int, *, team_mode: bool = False) -> None:
    """Set fresh match state in the established checkpoint field order."""
    seats = range(seat_count)
    if team_mode:
        engine.num_players = seat_count
        engine.reality_events = set()
        engine.reality_vars = {}
        engine.teams = [[0, 1], [2, 3]]
    engine.players = [PlayerState(seat) for seat in seats]
    engine.current_player = 0
    engine.first_player = 0
    if team_mode:
        engine.turn_order = [0, 2, 1, 3]
        engine.turn_index = 0
    engine.round_num = 0
    if not team_mode:
        engine.reality_events = set()
        engine.reality_vars = {}
        engine._reality_draft_copies = [[] for _ in seats]
    engine.phase = 'waiting'
    engine._game_start_applied = False
    if not team_mode:
        engine.player_health_overrides = {}
    engine.log = []
    if not team_mode:
        engine._log_rewrite_generation = 0
    engine.draft_pool = []
    engine.allowed_card_ids = None
    engine.available_builtin_setup_card_ids = set(engine.BUILTIN_SETUP_CARD_IDS)
    engine.draft_options = [[] for _ in seats]
    engine.draft_picks = [[] for _ in seats]
    engine.draft_rerolls = [DRAFT_REROLLS] * seat_count
    engine.draft_round = 0
    engine.draft_type_order = []
    engine.pending_response = None
    engine.pending_choice = None
    if not team_mode:
        engine._pending_foresight = None
    engine.pending_v2_ui = None
    engine.v2_ui_components = {}
    engine.v2_loadout = None
    engine.v2_tag_defs = {}
    engine.v2_status_defs = {}
    engine.v2_opening_event_defs = {}
    engine.v2_event_hooks = []
    engine.halve_next_attack = False
    engine.game_over = False
    engine.winner = -1
    if team_mode:
        engine.winning_team = -1
    engine._game_over_defer_depth = 0
    engine._turn_boundary_serial = 0
    engine._turn_boundary_id = 0
    engine._turn_boundary_active = False
    engine._turn_boundary_processed_sources = set()
    engine._turn_start_auto_settlement_player = None
    engine._timed_effect_serial = 0
    engine.negated_card = False
    engine._fatal_reactions_enabled = True
    engine._active_fatal_reactions = set()
    engine._antennae_reveal = [None] * seat_count
    if team_mode:
        engine._antennae_reveal_targets = [None] * seat_count
    engine._garden_initial_decks = [[] for _ in seats]
    engine._garden_initial_deck_reveal = [None] * seat_count
    engine._garden_initial_deck_reveal_serial = 0
    engine.opening_event_options = [[] for _ in seats]
    engine.opening_event_picks = [None] * seat_count
    engine.opening_event_sub_choices = [None] * seat_count
    engine.opening_event_magic_options = [[[], [], []] for _ in seats]
    if not team_mode:
        engine.player_ready = [False] * seat_count
        engine.player_draft_started = [False] * seat_count
    engine.mulligan_enabled = True
    engine.mulligan_picks = [None] * seat_count
    if team_mode:
        engine.player_ready = [False] * seat_count
        engine.player_draft_started = [False] * seat_count
    engine.player_names = [f'玩家{seat + 1}' for seat in seats]
    engine.debug_selector_log = False
    engine._last_damage_value = [0] * seat_count
    engine._last_positive_damage_hits = [0] * seat_count
    engine._incoming_damage_hint = [0] * seat_count
    if team_mode:
        engine._last_attacker = {}
    engine.custom_vars = {}
    engine.team_custom_vars = {}
    engine._last_created_card_instance_id = None
    if team_mode:
        engine._pending_foresight = None
    engine.timed_effects = []
    engine._bind_player_callbacks()


def card_dict_with_owner(card: CardInstance, owner_id: int) -> dict:
    serialize = card.to_dict
    row = serialize()
    if type(serialize) is not MethodType or serialize.__func__ is not _CARD_TO_DICT:
        # Custom serializers may return shared dictionaries.
        row = {**row}
    row['owner_id'] = owner_id
    return row


def recycle_discard_for_draw(player: 'PlayerState') -> bool:
    """Refill an empty deck while detaching the old discard list."""
    if not player.discard:
        return False
    player.deck = player.discard[:]
    player.discard = []
    random.shuffle(player.deck)
    return True


def _has_draw_flag(card: CardInstance, flag: str) -> bool:
    if type(card) is CardInstance:
        return card_has_flag(card, flag)
    return flag in getattr(card, 'flags', ())


def _first_non_attract(
    cards: Iterable[CardInstance], exclude: CardInstance | None = None,
) -> CardInstance | None:
    for card in cards:
        if card is not exclude and not _has_draw_flag(card, 'attract'):
            return card
    return None


def _is_plain_json_tree(value: object, seen: set[int]) -> bool:
    kind = type(value)
    if kind in (str, int, bool, type(None)):
        return True
    if kind is float:
        return math.isfinite(value)
    if kind not in (dict, list) or id(value) in seen:
        return False
    seen.add(id(value))
    if kind is dict:
        return all(type(key) is str and _is_plain_json_tree(item, seen) for key, item in value.items())
    return all(_is_plain_json_tree(item, seen) for item in value)


def compact_initial_deck_snapshot(cards: InitialDeckSnapshot) -> InitialDeckSnapshot:
    """Store a detached deck as immutable bytes when its JSON round trip is lossless."""
    if type(cards) is not list or not cards:
        return cards
    try:
        if _is_plain_json_tree(cards, set()):
            return json.dumps(cards, separators=(',', ':'), allow_nan=False).encode('ascii')
    except (ValueError, RecursionError):
        # Large integers or nested extension data can exceed the JSON encoder's limits.
        pass
    return cards


def read_initial_deck_snapshot(snapshot: InitialDeckSnapshot) -> list[dict[str, object]]:
    return json.loads(snapshot) if type(snapshot) is bytes else snapshot


SPIKEBALL_BOOSTED_FLAG = 'ocean_spikeball_boosted'
SPIKEBALL_ADDED_PRECISION_FLAG = 'ocean_spikeball_added_precision'
SPIKEBALL_ADDED_WIDE_STRIKE_FLAG = 'ocean_spikeball_added_wide_strike'


class ModLoopBreak(LoopBreak):
    """Engine-path ``break`` (shared loop signal, see ``mod_runtime_v2``)."""


class ModLoopContinue(LoopContinue):
    """Engine-path ``continue`` (shared loop signal, see ``mod_runtime_v2``)."""


class EquipmentInstance:
    def __init__(self, card_instance: CardInstance, owner: int):
        self.card_instance = card_instance
        self.owner = owner
        self.effect_target: int = owner
        self.turns_equipped: int = 0
        self.uses_this_turn: int = 0
        self.corruption_active: bool = False
        self.armor: int = 0
        self.custom_vars: dict[str, object] = {}

    @property
    def def_id(self) -> str:
        return self.card_instance.def_id

    @property
    def card_def(self) -> CardDef:
        return self.card_instance.card_def

    def __getstate__(self) -> dict:
        if DRAW_DAMAGE_RECORD not in self.custom_vars:
            return self.__dict__
        return {**self.__dict__, 'custom_vars': draw_damage_snapshot.encode_equipment_vars(self.custom_vars)}

    def __setstate__(self, state: dict) -> None:
        self.__dict__.update(state)
        draw_damage_snapshot.restore_equipment_vars(self.custom_vars)

    def to_dict(self) -> dict:
        return {
            'card_instance': self.card_instance.to_dict(),
            'owner': self.owner,
            'effect_target': self.effect_target,
            'turns_equipped': self.turns_equipped,
            'uses_this_turn': self.uses_this_turn,
            'corruption_active': self.corruption_active,
            'armor': self.armor,
            'custom_vars': draw_damage_snapshot.encode_equipment_vars(self.custom_vars),
        }

    @staticmethod
    def from_dict(d: dict) -> 'EquipmentInstance':
        ei = EquipmentInstance(
            CardInstance.from_dict(d['card_instance']),
            d['owner']
        )
        ei.turns_equipped = d.get('turns_equipped', 0)
        ei.uses_this_turn = d.get('uses_this_turn', 0)
        ei.effect_target = d.get('effect_target', ei.owner)
        ei.corruption_active = d.get('corruption_active', False)
        ei.armor = max(0, int(d.get('armor', 0) or 0))
        ei.custom_vars = dict(d.get('custom_vars', {}) or {})
        draw_damage_snapshot.restore_equipment_vars(ei.custom_vars)
        return ei


def clear_spikeball_play_flags(card: CardInstance):
    flags = getattr(card, 'instance_flags', set())
    was_legacy_boost = (
        SPIKEBALL_BOOSTED_FLAG in flags
        and SPIKEBALL_ADDED_PRECISION_FLAG not in flags
        and SPIKEBALL_ADDED_WIDE_STRIKE_FLAG not in flags
    )
    if SPIKEBALL_ADDED_PRECISION_FLAG in flags or was_legacy_boost:
        flags.discard('precision')
    if SPIKEBALL_ADDED_WIDE_STRIKE_FLAG in flags or was_legacy_boost:
        flags.discard('wide_strike')
    flags.discard(SPIKEBALL_BOOSTED_FLAG)
    flags.discard(SPIKEBALL_ADDED_PRECISION_FLAG)
    flags.discard(SPIKEBALL_ADDED_WIDE_STRIKE_FLAG)


def card_flag_active(card: Optional[CardInstance], flag: str) -> bool:
    """Read flags for routing power/fission writes to the permanent slot."""
    if card is None:
        return False
    return (
        card_flags_include(getattr(card, 'instance_flags', None), flag)
        or card_flags_include(getattr(getattr(card, 'card_def', None), 'flags', None), flag)
    )


def apply_card_power_value(card: Optional[CardInstance], new_value, *, sync_flag: bool = True):
    """双加数体系（设计 2026-10-01）威力写入路由。

    威力增量默认写暂时位（打出后清零）；带「不灭:威力」（unfading_power，
    旧名 amplify 仅作输入别名）的卡对威力暂时位的一切写操作改为对留存位——
    增量在同一写入里记入永久基线 power_base，因此打出后由 reset_card_after_play
    回落基线时天然保留——与旧版 "amplify 在 reset 时豁免清零"对外行为一致
    （任何来源的威力增量都保留）。一切"威力获得/设置"写入必须经过本函数。
    """
    if card is None:
        return
    prev = int(getattr(card, 'power_value', 0) or 0)
    card.power_value = clamp_card_power(new_value)
    if sync_flag:
        card.instance_flags.add('power')
        card.disabled_flags.discard('power')
    if card_flag_active(card, 'unfading_power'):
        card.power_base = clamp_card_power(int(getattr(card, 'power_base', 0) or 0) + (card.power_value - prev))


def apply_card_fission_level(card: Optional[CardInstance], new_value):
    """裂变写入路由：「不灭:裂变」（preserve_fission，别名 unfading_fission）卡对裂变
    暂时位的一切写操作改为对留存位——层数增量记入永久基线 fission_base。"""
    if card is None:
        return
    prev = int(getattr(card, 'fission_level', 1) or 1)
    card.fission_level = clamp_card_layer(new_value)
    card.fission_count = max(0, card.fission_level - 1)
    if card_flag_active(card, 'unfading_fission'):
        card.fission_base = clamp_card_layer(int(getattr(card, 'fission_base', 1) or 1) + (card.fission_level - prev))


def reset_card_after_play(card: CardInstance):
    # 双加数体系（设计 2026-10-01）：打出后各属性只保留留存位 N——
    # 威力回落 power_base、裂变/聚变回落 fission_base / fusion_base（留存位 = 卡面
    # 数值，或经「不灭:属性」写入路由累积的量，见 apply_card_power_value /
    # apply_card_fission_level）。「不灭」标签（unfading_power / unfading_fission，
    # 旧名 amplify / preserve_fission 仅作输入别名）不再在 reset 里做卡级豁免：
    # 它们的增量已在写入时进留存位。
    # 注：此前普通裂变卡打出后被重置为 1（9.27 的"回落原卡数值"从未生效），
    # 现统一回落留存位——锯片类卡打出后回到卡面 2 层。
    card.cost_e_override = None
    card.cost_m_override = None
    card.mimic_discount = 0
    card.power_value = clamp_card_power(getattr(card, 'power_base', 0) or 0)
    card.temp_swift_value = 0
    card.temp_heavy_value = 0
    card.temp_magic_heavy_value = 0
    card.hand_blind_turns = 0
    if (getattr(card, 'power_base', 0) or 0) <= 0:
        card.instance_flags.discard('power')
    card.instance_flags.discard('temp_swift')
    card.instance_flags.discard('temp_heavy')
    card.instance_flags.discard('temp_magic_heavy')
    clear_spikeball_play_flags(card)
    card.instance_flags.discard('wide_strike')
    card.setup_modifiers.discard('desert_citron_precision_play')
    card.setup_modifiers.discard('desert_citron_stealth_play')
    for attr in (
        '_desert_marble_bounce_cursor',
        '_desert_marble_previous_target',
        '_arctic_ricochet_cursor',
        '_arctic_ricochet_previous_target',
    ):
        if hasattr(card, attr):
            delattr(card, attr)
    for countered_attr in ('_play_was_countered_this_play', '_sewers_was_countered_this_play'):
        if hasattr(card, countered_attr):
            delattr(card, countered_attr)
    if isinstance(getattr(card, 'custom_vars', None), dict):
        for name in declared_card_value(card, 'reset_variables', []):
            card.custom_vars.pop(name, None)
        card.custom_vars.pop('_ocean_charge_resolved_this_play', None)
        card.custom_vars.pop('_once_per_play', None)
    if card.card_type == 'thorn':
        card.fission_level = clamp_card_layer(
            getattr(card, 'fission_base', None) or getattr(card.card_def, 'fission_level', 1) or 1
        )
        card.fusion_level = clamp_card_layer(
            getattr(card, 'fusion_base', None) or getattr(card.card_def, 'fusion_level', 1) or 1
        )
        card.fission_count = max(0, card.fission_level - 1)
        card.fusion_multiplier = float(card.fission_level)
        card.fission_hit = 0
        # Round 10: the properties zeroed on leaving play come from the card data
        # (``reset_properties``); the built-in fallback in card_declarations
        # covers card definitions that never load a data resource (unit tests,
        # legacy saves).  See docs §13.1.
        for reset_prop in card_reset_properties(card):
            if hasattr(card, reset_prop):
                setattr(card, reset_prop, 0)


def reset_card_for_discard(card: CardInstance):
    # GB-299/384/333：清掉可能残留的「本回合打出中自毁」标记——该标记只应
    # 在出牌结算内消费；跟着实例进弃牌堆会让下次打出被误判成已自毁。
    if card is not None:
        card.__dict__.pop('_equipment_destroyed_this_play', None)
    return


def fresh_card_copy_from_dict(data: dict, fallback_def_id: str = '') -> CardInstance:
    """Recreate a card snapshot as a new physical card instance."""
    if isinstance(data, dict):
        snapshot = dict(data)
        snapshot['instance_id'] = _new_instance_id()
        return CardInstance.from_dict(snapshot)
    return CardInstance(fallback_def_id or ERROR_CARD_ID)


def qualifies_backwater_achievement(mode, is_winner, player_state):
    """Require invincibility to be active at the instant a 1v1 is won."""
    return bool(
        is_winner
        and mode == '1v1'
        and player_state is not None
        and getattr(player_state, 'invincible', False)
    )


class PlayerState:
    def __init__(self, player_id: int):
        self.player_id = player_id
        self.health: int = INITIAL_HEALTH
        self.max_health: int = BASE_MAX_HEALTH
        self.base_max_health: int = BASE_MAX_HEALTH
        self.elixir: int = INITIAL_ELIXIR
        self.max_elixir: int = BASE_MAX_ELIXIR
        self.magic: int = INITIAL_MAGIC
        self.max_magic: int = BASE_MAX_MAGIC
        self.armor: int = 0
        self.poison: int = 0
        self.fire: int = 0
        self.toxic: int = 0
        self.triangle_stacks: int = 0
        self.dodge: int = 0
        self.nazar_active: bool = False
        self.nazar_big_hits: int = 0
        self.equipment_protection: int = 0
        self.coffee_first_use: bool = True
        self.invincible: bool = False
        self.invincible_until_player: Optional[int] = None
        self.invincible_granted_round: int = -1
        self.invincible_granted_turn_marker: int = -1
        # 无敌是否在 until_player 的下个回合开始时到期（世界树型专用；
        # R-29467：随授予/清除一起维护，防止残留污染后续"到回合结束"型无敌）
        self.invincible_expire_on_turn_start: bool = False
        # 2v2 血盾（设计 9.29 / 调整 2026-10-12）：开局 3/4×最大生命，
        # 每个自己回合开始统一减一档：3/4 → 2/4 → 1/4 → 0。
        self.blood_shield: int = 0
        self.skip_turn: int = 0
        self.forced_skip_turn: int = 0
        self.damage_multiplier: float = 1.0
        self.bandage_active: bool = False
        self.bandage_death_pending: bool = False
        self.bandage_trigger_boundary_id: int = -1
        self.bandage_death_action_player_id: int = -1
        self.attack_blocked: int = 0
        self.untargetable: int = 0
        self.sponge_active: bool = False
        self.shovel_active: bool = False
        self.sluggish: int = 0
        self.enemy_draw_reduction: int = 0
        self.enemy_e_reduction: int = 0
        self.overload: int = 0
        self.foresight: int = 0
        self.fracture: int = 0
        self.stagnation: int = 0
        self.blind: int = 0
        self.heal_block: int = 0
        self.weakness: int = 0
        self.bleed: int = 0
        self.fragment_stacks: int = 0
        self.m_gained_this_turn: bool = False
        self.m_gained_last_turn: bool = False
        self.cogwheel_pending_return: list = []
        self.attack_only: int = 0
        self.honey_control_turns: int = 0
        self.hand: List[CardInstance] = []
        self.deck: List[CardInstance] = []
        self.discard: List[CardInstance] = []
        self.exile: List[CardInstance] = []
        self.equipment: List[EquipmentInstance] = []
        self.extra_hand_limit_bonus: int = 0
        self.external_zero_e_ignore_hand_limit: bool = False
        self.external_m_cost_ignore_hand_limit: bool = False
        self.cards_played_this_turn: Dict[str, int] = {}
        self.cards_played_this_turn_instance_ids: List[int] = []
        self.turn_damage_taken: int = 0
        self.turn_damage_dealt: int = 0
        self.last_turn_damage_taken: int = 0
        self.last_turn_damage_dealt: int = 0
        self.total_damage_taken: int = 0
        self.total_damage_dealt: int = 0
        self.achievement_min_health: int = self.health
        self.achievement_invincible_triggered: bool = False
        self.achievement_played_thorn: bool = False
        self.achievement_yggdrasil_revived: bool = False
        self.achievement_total_healed: int = 0
        self.achievement_max_single_damage_dealt: int = 0
        self.achievement_max_cards_played_turn: int = 0
        self.achievement_turn_elixir_gained: int = 0
        self.achievement_max_turn_elixir_gained: int = 0
        self.achievement_same_instance_play_counts: Dict[int, int] = {}
        self.achievement_max_same_instance_plays: int = 0
        self.achievement_last_played_def_id: str = ''
        self.achievement_last_played_def_count: int = 0
        self.achievement_max_same_name_streak: int = 0
        self.achievement_max_enemy_poison: int = 0
        self.achievement_max_enemy_fire: int = 0
        self.achievement_max_enemy_poison_fire_min: int = 0
        self.achievement_max_enemy_frost: int = 0
        self.achievement_max_enemy_fire_frost_dual: int = 0
        self.achievement_max_enemy_status_types: int = 0
        self.achievement_attack_blocked_received: int = 0
        self.achievement_last_attack_blocked_value: int = int(self.attack_blocked)
        self.achievement_max_enemy_attack_blocked: int = 0
        self.achievement_untargetable_received: int = 0
        self.achievement_last_untargetable_value: int = int(self.untargetable)
        self.achievement_max_untargetable: int = int(self.untargetable)
        self.achievement_team_double_resources: bool = False
        self.achievement_min_enemy_card_total: int = 999999
        self.achievement_counter_successes: int = 0
        self.achievement_equipment_destroyed: int = 0
        self.achievement_max_equipment_count: int = 0
        self.achievement_max_armor: int = self.armor
        self.achievement_total_card_plays: int = 0
        self.achievement_dodge_damage_prevented: int = 0
        self.achievement_total_damage_output: int = 0
        self.achievement_death_round = None
        self.achievement_self_caused_death: bool = False
        # Keep the initial resources in projections until the first actual turn is recorded.
        self._turn_start_snapshot_is_placeholder = True
        self.turn_start_snapshot: Dict[str, int] = {
            'health': self.health,
            'elixir': self.elixir,
            'magic': self.magic,
        }
        # 安卡修复（2026-10-12）：自己回合内回退要回到「上个」自己回合开始，
        # 因此每次回合开始存快照时把旧快照挪到这里。
        self.prev_turn_start_snapshot: Optional[Dict[str, int]] = None
        self.prev_turn_start_statuses: Optional[Dict[str, int]] = None
        # 安卡（平衡 2026-10-07）：状态也要能随快照回退——回合开始时的
        # 状态标签存这里。None = 本局还没存过快照（回退时不碰状态）。
        self.turn_start_statuses: Optional[Dict[str, int]] = None
        self.match_start_snapshot: Dict[str, int] = {
            'health': self.health,
            'elixir': self.elixir,
            'magic': self.magic,
        }
        self.custom_vars: dict[str, object] = {
            '\u5496\u5561\u9996\u6b21\u4f7f\u7528': 1,
            '\u4e09\u89d2\u5f62\u5c42\u6570': 0,
        }
        self.custom_statuses: Dict[str, int] = {}
        self.equipment_immunity_layers = 0
        self.negate_next_skill: bool = False
        self.is_first_player: bool = False
        self._enter_hand_callback = None
        self._draw_callback = None
        self._gain_callback = None

    def __getstate__(self) -> dict:
        if DRAW_DAMAGE_TOTALS not in self.custom_vars:
            return self.__dict__
        return {**self.__dict__, 'custom_vars': draw_damage_snapshot.encode_player_vars(self.custom_vars)}

    def __setstate__(self, state: dict) -> None:
        self.__dict__.update(state)
        draw_damage_snapshot.restore_player_vars(self.custom_vars)
        self.__dict__.setdefault('equipment_immunity_layers', 0)

    def to_dict(self, include_private: bool = True) -> dict:
        d = {
            'player_id': self.player_id,
            'health': self.health,
            'max_health': self.max_health,
            'base_max_health': self.base_max_health,
            'elixir': self.elixir,
            'max_elixir': self.max_elixir,
            'magic': self.magic,
            'max_magic': self.max_magic,
            'armor': self.armor,
            'poison': self.poison,
            'fire': self.fire,
            'toxic': self.toxic,
            'triangle_stacks': self.triangle_stacks,
            'dodge': self.dodge,
            'nazar_active': self.nazar_active,
            'nazar_big_hits': self.nazar_big_hits,
            'equipment_protection': self.equipment_protection,
            'invincible': self.invincible,
            'invincible_until_player': self.invincible_until_player,
            'invincible_granted_round': self.invincible_granted_round,
            'invincible_granted_turn_marker': self.invincible_granted_turn_marker,
            'invincible_expire_on_turn_start': bool(getattr(self, 'invincible_expire_on_turn_start', False)),
            'blood_shield': self.blood_shield,
            'skip_turn': self.skip_turn,
            'forced_skip_turn': self.forced_skip_turn,
            'damage_multiplier': self.damage_multiplier,
            'bandage_active': self.bandage_active,
            'bandage_death_pending': self.bandage_death_pending,
            'bandage_trigger_boundary_id': self.bandage_trigger_boundary_id,
            'bandage_death_action_player_id': self.bandage_death_action_player_id,
            'attack_blocked': self.attack_blocked,
            'untargetable': self.untargetable,
            'sponge_active': self.sponge_active,
            'shovel_active': self.shovel_active,
            'sluggish': self.sluggish,
            'enemy_draw_reduction': self.enemy_draw_reduction,
            'enemy_e_reduction': self.enemy_e_reduction,
            'overload': self.overload,
            'foresight': self.foresight,
            'fracture': self.fracture,
            'stagnation': self.stagnation,
            'blind': self.blind,
            'heal_block': self.heal_block,
            'weakness': self.weakness,
            'bleed': self.bleed,
            'fragment_stacks': self.fragment_stacks,
            'm_gained_last_turn': self.m_gained_last_turn,
            'attack_only': self.attack_only,
            'honey_control_turns': self.honey_control_turns,
            'extra_hand_limit_bonus': self.extra_hand_limit_bonus,
            'negate_next_skill': self.negate_next_skill,
            'is_first_player': self.is_first_player,
            'coffee_first_use': self.coffee_first_use,
            'equipment': [e.to_dict() for e in self.equipment],
            'deck_count': len(self.deck),
            'discard_count': len(self.discard),
            'exile_count': len(self.exile),
            'hand_count': len(self.hand),
            'hand_limit': self.hand_limit(),
            'turn_damage_taken': self.turn_damage_taken,
            'turn_damage_dealt': self.turn_damage_dealt,
            'last_turn_damage_taken': self.last_turn_damage_taken,
            'last_turn_damage_dealt': self.last_turn_damage_dealt,
            'total_damage_taken': self.total_damage_taken,
            'total_damage_dealt': self.total_damage_dealt,
            'achievement_min_health': self.achievement_min_health,
            'achievement_invincible_triggered': self.achievement_invincible_triggered,
            'achievement_played_thorn': self.achievement_played_thorn,
            'achievement_yggdrasil_revived': self.achievement_yggdrasil_revived,
            'achievement_total_healed': self.achievement_total_healed,
            'achievement_max_single_damage_dealt': self.achievement_max_single_damage_dealt,
            'achievement_max_cards_played_turn': self.achievement_max_cards_played_turn,
            'achievement_turn_elixir_gained': self.achievement_turn_elixir_gained,
            'achievement_max_turn_elixir_gained': self.achievement_max_turn_elixir_gained,
            'achievement_same_instance_play_counts': dict(self.achievement_same_instance_play_counts),
            'achievement_max_same_instance_plays': self.achievement_max_same_instance_plays,
            'achievement_last_played_def_id': self.achievement_last_played_def_id,
            'achievement_last_played_def_count': self.achievement_last_played_def_count,
            'achievement_max_same_name_streak': self.achievement_max_same_name_streak,
            'achievement_max_enemy_poison': self.achievement_max_enemy_poison,
            'achievement_max_enemy_fire': self.achievement_max_enemy_fire,
            'achievement_max_enemy_poison_fire_min': self.achievement_max_enemy_poison_fire_min,
            'achievement_max_enemy_frost': self.achievement_max_enemy_frost,
            'achievement_max_enemy_fire_frost_dual': self.achievement_max_enemy_fire_frost_dual,
            'achievement_max_enemy_status_types': self.achievement_max_enemy_status_types,
            'achievement_attack_blocked_received': self.achievement_attack_blocked_received,
            'achievement_last_attack_blocked_value': self.achievement_last_attack_blocked_value,
            'achievement_max_enemy_attack_blocked': self.achievement_max_enemy_attack_blocked,
            'achievement_untargetable_received': self.achievement_untargetable_received,
            'achievement_last_untargetable_value': self.achievement_last_untargetable_value,
            'achievement_max_untargetable': self.achievement_max_untargetable,
            'achievement_team_double_resources': self.achievement_team_double_resources,
            'achievement_min_enemy_card_total': self.achievement_min_enemy_card_total,
            'achievement_counter_successes': self.achievement_counter_successes,
            'achievement_equipment_destroyed': self.achievement_equipment_destroyed,
            'achievement_max_equipment_count': self.achievement_max_equipment_count,
            'achievement_max_armor': self.achievement_max_armor,
            'achievement_total_card_plays': self.achievement_total_card_plays,
            'achievement_dodge_damage_prevented': self.achievement_dodge_damage_prevented,
            'achievement_total_damage_output': self.achievement_total_damage_output,
            'achievement_death_round': self.achievement_death_round,
            'achievement_self_caused_death': self.achievement_self_caused_death,
            'turn_start_snapshot': dict(self.turn_start_snapshot),
            'prev_turn_start_snapshot': (
                dict(self.prev_turn_start_snapshot)
                if isinstance(self.prev_turn_start_snapshot, dict)
                else None
            ),
            'prev_turn_start_statuses': (
                dict(self.prev_turn_start_statuses)
                if isinstance(self.prev_turn_start_statuses, dict)
                else None
            ),
            'turn_start_statuses': (
                dict(self.turn_start_statuses)
                if isinstance(self.turn_start_statuses, dict)
                else None
            ),
            'match_start_snapshot': dict(self.match_start_snapshot),
            'custom_statuses': self.visible_statuses(),
        }
        if include_private:
            if self.equipment_immunity_layers:
                d['equipment_immunity_layers'] = self.equipment_immunity_layers
            # 手牌卡带 owner_id：客户端按卡归属解析装备皮肤（GS-272 自己
            # 手牌此前缺 owner_id，playerCardSkinAt 解析不到→无皮肤）
            d['hand'] = [card_dict_with_owner(c, self.player_id) for c in self.hand]
            d['deck'] = [c.to_dict() for c in self.deck]
            d['discard'] = [card_dict_with_owner(c, self.player_id) for c in self.discard]
            d['exile'] = [card_dict_with_owner(c, self.player_id) for c in self.exile]
            d['cards_played_this_turn'] = dict(self.cards_played_this_turn)
            d['cards_played_this_turn_instance_ids'] = list(self.cards_played_this_turn_instance_ids)
            d['custom_vars'] = draw_damage_snapshot.encode_player_vars(self.custom_vars)
        return d

    @staticmethod
    def from_dict(d: dict) -> 'PlayerState':
        ps = PlayerState(d['player_id'])
        ps.health = d['health']
        ps.max_health = d['max_health']
        ps.base_max_health = d['base_max_health']
        ps.elixir = d['elixir']
        ps.max_elixir = d['max_elixir']
        ps.magic = d['magic']
        ps.max_magic = d['max_magic']
        ps.armor = d['armor']
        ps.poison = d['poison']
        ps.fire = d['fire']
        ps.toxic = d.get('toxic', 0)
        ps.triangle_stacks = d.get('triangle_stacks', 0)
        ps.dodge = d.get('dodge', 0)
        ps.nazar_active = d.get('nazar_active', False)
        ps.nazar_big_hits = d.get('nazar_big_hits', 0)
        ps.equipment_protection = d.get('equipment_protection', 0)
        ps.invincible = d.get('invincible', False)
        ps.invincible_until_player = d.get('invincible_until_player', None)
        ps.invincible_granted_round = int(d.get('invincible_granted_round', -1) if d.get('invincible_granted_round', -1) is not None else -1)
        ps.invincible_granted_turn_marker = int(d.get('invincible_granted_turn_marker', -1) if d.get('invincible_granted_turn_marker', -1) is not None else -1)
        ps.invincible_expire_on_turn_start = bool(d.get('invincible_expire_on_turn_start', False))
        ps.skip_turn = int(d.get('skip_turn', 0))
        ps.forced_skip_turn = int(d.get('forced_skip_turn', 0))
        ps.damage_multiplier = d.get('damage_multiplier', 1.0)
        ps.bandage_active = d.get('bandage_active', False)
        ps.bandage_death_pending = d.get('bandage_death_pending', False)
        ps.bandage_trigger_boundary_id = int(d.get('bandage_trigger_boundary_id', -1) or -1)
        raw_bandage_action_player = d.get('bandage_death_action_player_id', -1)
        ps.bandage_death_action_player_id = int(
            raw_bandage_action_player if raw_bandage_action_player is not None else -1
        )
        ps.attack_blocked = d.get('attack_blocked', 0)
        raw_untargetable = d.get('untargetable', 0)
        if isinstance(raw_untargetable, bool):
            ps.untargetable = 1 if raw_untargetable else 0
        else:
            try:
                ps.untargetable = max(0, int(raw_untargetable or 0))
            except (TypeError, ValueError):
                ps.untargetable = 0
        ps.sponge_active = d.get('sponge_active', False)
        ps.shovel_active = d.get('shovel_active', False)
        ps.blood_shield = max(0, int(d.get('blood_shield', 0) or 0))
        ps.sluggish = d.get('sluggish', 0)
        ps.enemy_draw_reduction = int(d.get('enemy_draw_reduction', 0) or 0)
        ps.enemy_e_reduction = int(d.get('enemy_e_reduction', 0) or 0)
        ps.overload = d.get('overload', 0)
        ps.foresight = d.get('foresight', 0)
        ps.fracture = d.get('fracture', 0)
        ps.stagnation = d.get('stagnation', 0)
        ps.blind = d.get('blind', 0)
        ps.heal_block = d.get('heal_block', 0)
        ps.weakness = d.get('weakness', 0)
        ps.bleed = d.get('bleed', 0)
        ps.fragment_stacks = d.get('fragment_stacks', 0)
        ps.m_gained_last_turn = d.get('m_gained_last_turn', False)
        ps.attack_only = d.get('attack_only', 0)
        ps.honey_control_turns = int(d.get('honey_control_turns', 0) or 0)
        ps.extra_hand_limit_bonus = d.get('extra_hand_limit_bonus', 0)
        ps.negate_next_skill = d.get('negate_next_skill', False)
        ps.is_first_player = d.get('is_first_player', False)
        ps.coffee_first_use = d.get('coffee_first_use', True)
        if 'hand' in d:
            ps.hand = [CardInstance.from_dict(c) for c in d['hand']]
        if 'deck' in d:
            ps.deck = [CardInstance.from_dict(c) for c in d['deck']]
        if 'discard' in d:
            ps.discard = [CardInstance.from_dict(c) for c in d['discard']]
        if 'exile' in d:
            ps.exile = [CardInstance.from_dict(c) for c in d['exile']]
        if 'equipment' in d:
            ps.equipment = [EquipmentInstance.from_dict(e) for e in d['equipment']]
        if isinstance(saved_counts := d.get('cards_played_this_turn'), dict):
            counts = {}
            for name, value in saved_counts.items():
                key = card_identity(CARD_DEFS.get(name)) or name
                try:
                    counts[key] = counts.get(key, 0) + int(value or 0)
                except (TypeError, ValueError):
                    continue
            ps.cards_played_this_turn = counts
        if 'cards_played_this_turn_instance_ids' in d:
            ps.cards_played_this_turn_instance_ids = list(d.get('cards_played_this_turn_instance_ids') or [])
        ps.turn_damage_taken = int(d.get('turn_damage_taken', 0))
        ps.turn_damage_dealt = int(d.get('turn_damage_dealt', 0))
        ps.last_turn_damage_taken = int(d.get('last_turn_damage_taken', 0))
        ps.last_turn_damage_dealt = int(d.get('last_turn_damage_dealt', 0))
        ps.total_damage_taken = int(d.get('total_damage_taken', 0))
        ps.total_damage_dealt = int(d.get('total_damage_dealt', 0))
        ps.achievement_min_health = int(d.get('achievement_min_health', ps.health))
        ps.achievement_invincible_triggered = bool(d.get('achievement_invincible_triggered', False))
        ps.achievement_played_thorn = bool(d.get('achievement_played_thorn', False))
        ps.achievement_yggdrasil_revived = bool(d.get('achievement_yggdrasil_revived', False))
        ps.achievement_total_healed = int(d.get('achievement_total_healed', 0) or 0)
        ps.achievement_max_single_damage_dealt = int(d.get('achievement_max_single_damage_dealt', 0) or 0)
        ps.achievement_max_cards_played_turn = int(d.get('achievement_max_cards_played_turn', 0) or 0)
        ps.achievement_turn_elixir_gained = int(d.get('achievement_turn_elixir_gained', 0) or 0)
        ps.achievement_max_turn_elixir_gained = int(d.get('achievement_max_turn_elixir_gained', 0) or 0)
        ps.achievement_same_instance_play_counts = {
            int(k): int(v)
            for k, v in (d.get('achievement_same_instance_play_counts') or {}).items()
            if str(k).lstrip('-').isdigit()
        }
        ps.achievement_max_same_instance_plays = int(d.get('achievement_max_same_instance_plays', 0) or 0)
        ps.achievement_last_played_def_id = str(d.get('achievement_last_played_def_id', '') or '')
        ps.achievement_last_played_def_count = int(d.get('achievement_last_played_def_count', 0) or 0)
        ps.achievement_max_same_name_streak = int(d.get('achievement_max_same_name_streak', 0) or 0)
        ps.achievement_max_enemy_poison = int(d.get('achievement_max_enemy_poison', 0) or 0)
        ps.achievement_max_enemy_fire = int(d.get('achievement_max_enemy_fire', 0) or 0)
        ps.achievement_max_enemy_poison_fire_min = int(d.get('achievement_max_enemy_poison_fire_min', 0) or 0)
        ps.achievement_max_enemy_frost = int(d.get('achievement_max_enemy_frost', 0) or 0)
        ps.achievement_max_enemy_fire_frost_dual = int(d.get('achievement_max_enemy_fire_frost_dual', 0) or 0)
        ps.achievement_max_enemy_status_types = int(d.get('achievement_max_enemy_status_types', 0) or 0)
        ps.achievement_attack_blocked_received = int(d.get('achievement_attack_blocked_received', 0) or 0)
        ps.achievement_last_attack_blocked_value = int(d.get('achievement_last_attack_blocked_value', getattr(ps, 'attack_blocked', 0)) or 0)
        ps.achievement_max_enemy_attack_blocked = int(d.get('achievement_max_enemy_attack_blocked', 0) or 0)
        ps.achievement_untargetable_received = int(d.get('achievement_untargetable_received', 0) or 0)
        ps.achievement_last_untargetable_value = int(d.get('achievement_last_untargetable_value', getattr(ps, 'untargetable', 0)) or 0)
        ps.achievement_max_untargetable = int(d.get('achievement_max_untargetable', getattr(ps, 'untargetable', 0)) or 0)
        ps.achievement_team_double_resources = bool(d.get('achievement_team_double_resources', False))
        ps.achievement_min_enemy_card_total = int(d.get('achievement_min_enemy_card_total', 999999) or 999999)
        ps.achievement_counter_successes = int(d.get('achievement_counter_successes', 0) or 0)
        ps.achievement_equipment_destroyed = int(d.get('achievement_equipment_destroyed', 0) or 0)
        ps.achievement_max_equipment_count = int(d.get('achievement_max_equipment_count', 0) or 0)
        ps.achievement_max_armor = int(d.get('achievement_max_armor', getattr(ps, 'armor', 0)) or 0)
        ps.achievement_total_card_plays = int(d.get('achievement_total_card_plays', 0) or 0)
        ps.achievement_dodge_damage_prevented = int(d.get('achievement_dodge_damage_prevented', 0) or 0)
        ps.achievement_total_damage_output = int(d.get('achievement_total_damage_output', 0) or 0)
        death_round = d.get('achievement_death_round', None)
        ps.achievement_death_round = None if death_round is None else int(death_round)
        ps.achievement_self_caused_death = bool(d.get('achievement_self_caused_death', False))
        ps.turn_start_snapshot = dict(d.get('turn_start_snapshot') or {
            'health': ps.health,
            'elixir': ps.elixir,
            'magic': ps.magic,
        })
        # Serialized legacy resources may be valid turn history even without status history.
        ps.__dict__.pop('_turn_start_snapshot_is_placeholder', None)
        prev_snap = d.get('prev_turn_start_snapshot')
        ps.prev_turn_start_snapshot = dict(prev_snap) if isinstance(prev_snap, dict) else None
        prev_statuses = d.get('prev_turn_start_statuses')
        ps.prev_turn_start_statuses = dict(prev_statuses) if isinstance(prev_statuses, dict) else None
        saved_turn_statuses = d.get('turn_start_statuses')
        ps.turn_start_statuses = (
            dict(saved_turn_statuses)
            if isinstance(saved_turn_statuses, dict)
            else None
        )
        ps.match_start_snapshot = dict(d.get('match_start_snapshot') or {
            'health': ps.health,
            'elixir': ps.elixir,
            'magic': ps.magic,
        })
        if 'custom_vars' in d:
            ps.custom_vars = dict(d.get('custom_vars') or {})
            draw_damage_snapshot.restore_player_vars(ps.custom_vars)
        if 'custom_statuses' in d:
            ps.custom_statuses = dict(d.get('custom_statuses') or {})
        ps.equipment_immunity_layers = max(0, int(d.get('equipment_immunity_layers') or 0))
        if ps.equipment_immunity_layers:
            granted = stored_immunity_layers(ps.custom_statuses) - ps.equipment_immunity_layers
            ps.custom_statuses.pop('status_immune', None)
            if granted > 0:
                ps.custom_statuses['status_immune'] = granted
        ps.custom_vars.setdefault('\u5496\u5561\u9996\u6b21\u4f7f\u7528', 1 if ps.coffee_first_use else 0)
        return ps

    def find_hand_card(self, instance_id: int) -> Optional[CardInstance]:
        for c in self.hand:
            if c.instance_id == instance_id:
                return c
        return None

    def remove_hand_card(self, instance_id: int) -> Optional[CardInstance]:
        for i, c in enumerate(self.hand):
            if c.instance_id == instance_id:
                return self.hand.pop(i)
        return None

    def find_equipment(self, instance_id: int) -> Optional[EquipmentInstance]:
        for e in self.equipment:
            if e.card_instance.instance_id == instance_id:
                return e
        return None

    def _hand_equipment_rules(
        self, *, bonus: bool = False, zero_e: bool = False, paid_m: bool = False,
    ) -> tuple[int, bool, bool]:
        """Count each limit bonus and stop looking for exemptions once granted."""
        extra_limit = 0
        ignore_zero_e = zero_e and bool(getattr(self, 'external_zero_e_ignore_hand_limit', False))
        ignore_m_cost = paid_m and bool(getattr(self, 'external_m_cost_ignore_hand_limit', False))
        if not (bonus or (zero_e and not ignore_zero_e) or (paid_m and not ignore_m_cost)):
            return extra_limit, ignore_zero_e, ignore_m_cost
        for equipment in self.equipment:
            need_zero_e = zero_e and not ignore_zero_e
            need_paid_m = paid_m and not ignore_m_cost
            if not (bonus or need_zero_e or need_paid_m):
                break
            if getattr(equipment, 'effect_target', self.player_id) != self.player_id:
                continue
            card = getattr(equipment, 'card_instance', None)
            adds_limit = bonus and card_has_flag(card, 'hand_limit_bonus')
            grants_zero_e = need_zero_e and card_has_flag(card, 'zero_e_ignore_hand_limit')
            grants_paid_m = need_paid_m and card_has_flag(card, 'm_cost_ignore_hand_limit')
            if not (adds_limit or grants_zero_e or grants_paid_m):
                continue
            if int((getattr(equipment, 'custom_vars', {}) or {}).get('sewers_sealed', 0) or 0) > 0:
                continue
            extra_limit += adds_limit
            ignore_zero_e = ignore_zero_e or grants_zero_e
            ignore_m_cost = ignore_m_cost or grants_paid_m
        return extra_limit, ignore_zero_e, ignore_m_cost

    def _measure_hand(self, *, usage: bool = True, limit: bool = True) -> tuple[int, int]:
        equipment_bonus, ignore_zero_e, ignore_m_cost = self._hand_equipment_rules(
            bonus=limit, zero_e=usage, paid_m=usage,
        )
        limit_value = (
            HAND_LIMIT + equipment_bonus + int(getattr(self, 'extra_hand_limit_bonus', 0) or 0)
            if limit else 0
        )
        used = 0
        hand = self.hand if usage else (getattr(self, 'hand', None) or ())
        for card in hand:
            if limit and card_has_flag(card, 'hand_penalty'):
                limit_value -= 1
            if not usage or card.def_id == ERROR_CARD_ID:
                continue
            if ignore_zero_e and int(getattr(card, 'cost_e', 0) or 0) == 0:
                continue
            if ignore_m_cost and int(getattr(card, 'cost_m', 0) or 0) > 0:
                continue
            used += 1
        return used, max(0, limit_value)

    def hand_limit(self) -> int:
        return self._measure_hand(usage=False)[1]

    def zero_e_cards_ignore_hand_limit(self) -> bool:
        return self._hand_equipment_rules(zero_e=True)[1]

    def m_cost_cards_ignore_hand_limit(self) -> bool:
        """魔法黄金叶（2026-10-02 平衡）：带 M 消耗的牌不占手牌上限。"""
        return self._hand_equipment_rules(paid_m=True)[2]

    def rule_hand_size(self) -> int:
        return self._measure_hand(limit=False)[0]

    def _available_hand_slots(self) -> int:
        used, limit = self._measure_hand()
        return limit - used

    def can_add_to_hand(self) -> bool:
        used, limit = self._measure_hand()
        return used < limit

    def add_to_hand(self, card: CardInstance, trigger_enter_hand: bool = True, *, index: int | None = None):
        if index is None:
            self.hand.append(card)
        else:
            self.hand.insert(index, card)
        callback = getattr(self, '_enter_hand_callback', None)
        if trigger_enter_hand and callback:
            callback(self.player_id, card)
        while self._available_hand_slots() < 0 and self.hand:
            overflow_card = (
                _first_non_attract(self.hand, exclude=card)
                if _has_draw_flag(card, 'attract') else None
            )
            if overflow_card is None:
                overflow_card = card if card in self.hand else self.hand[0]
            if overflow_card in self.hand:
                self.hand.remove(overflow_card)
                reset_card_for_discard(overflow_card)
                self.discard.append(overflow_card)
            else:
                break

    def enforce_hand_limit(self) -> List[CardInstance]:
        """Discard existing overflow after a persistent hand-limit rule changes."""
        overflow = []
        while self._available_hand_slots() < 0 and self.hand:
            overflow_card = _first_non_attract(reversed(self.hand))
            if overflow_card is None:
                overflow_card = self.hand[-1]
            self.hand.remove(overflow_card)
            reset_card_for_discard(overflow_card)
            self.discard.append(overflow_card)
            overflow.append(overflow_card)
        return overflow

    def draw_cards(self, count: int) -> List[CardInstance]:
        drawn = []
        # Each queued sprout adds one draw without reading the source card again.
        pending_sprouts = 0
        for _ in range(count):
            if not self.deck and not recycle_discard_for_draw(self):
                break
            card = self.deck.pop(0)
            if card.def_id == ERROR_CARD_ID:
                self.add_to_hand(card)
                drawn.append(card)
                continue
            if not self.can_add_to_hand():
                discard_card = _first_non_attract(self.hand) if _has_draw_flag(card, 'attract') else None
                if discard_card is not None:
                    self.hand.remove(discard_card)
                    reset_card_for_discard(discard_card)
                    self.discard.append(discard_card)
                    self.add_to_hand(card)
                    drawn.append(card)
                else:
                    reset_card_for_discard(card)
                    self.discard.append(card)
            else:
                self.add_to_hand(card)
                drawn.append(card)
            if _has_draw_flag(card, 'sprout') and card in self.hand:
                pending_sprouts += 1
        while pending_sprouts:
            pending_sprouts -= 1
            if not self.deck and not recycle_discard_for_draw(self):
                break
            if self.deck:
                extra = self.deck.pop(0)
                if extra.def_id == ERROR_CARD_ID:
                    self.add_to_hand(extra)
                    drawn.append(extra)
                    continue
                if self.can_add_to_hand():
                    self.add_to_hand(extra)
                    drawn.append(extra)
                    if _has_draw_flag(extra, 'sprout'):
                        pending_sprouts += 1
                else:
                    reset_card_for_discard(extra)
                    self.discard.append(extra)
        draw_cb = getattr(self, '_draw_callback', None)
        if draw_cb and drawn:
            for c in drawn:
                draw_cb(self.player_id, c)
        return drawn

    def heal(self, amount: int):
        before = self.health
        if amount > 0 and self.heal_block > 0:
            if not self.status_immunity_layers:
                reduction = min(1.0, 0.5 * self.heal_block)
                amount = max(0, int(amount * (1.0 - reduction)))
            self.heal_block = max(0, self.heal_block - 1)
        amount = self._modified_gain('h', amount)
        self.health = min(self.health + amount, self.base_max_health)
        try:
            self.achievement_total_healed += max(0, int(self.health) - int(before))
        except Exception:
            pass

    @property
    def status_immunity_layers(self) -> int:
        return self.equipment_immunity_layers + stored_immunity_layers(self.custom_statuses)

    def visible_statuses(self) -> dict:
        statuses = dict(self.custom_statuses)
        layers = self.status_immunity_layers
        if layers:
            for alias in STATUS_IMMUNITY_KEYS:
                statuses.pop(alias, None)
            statuses['status_immune'] = layers
        return statuses

    def gain_elixir(self, amount: int):
        before = self.elixir
        amount = self._modified_gain('e', amount)
        self.elixir = min(self.elixir + amount, self.max_elixir)
        try:
            gained = max(0, int(self.elixir) - int(before))
            self.achievement_turn_elixir_gained += gained
            self.achievement_max_turn_elixir_gained = max(
                int(getattr(self, 'achievement_max_turn_elixir_gained', 0) or 0),
                int(getattr(self, 'achievement_turn_elixir_gained', 0) or 0),
            )
        except Exception:
            pass

    def gain_magic(self, amount: int):
        amount = self._modified_gain('m', amount)
        self.magic = min(self.magic + amount, self.max_magic)
        if amount > 0:
            self.m_gained_this_turn = True

    def _modified_gain(self, resource: str, amount: int) -> int:
        callback = getattr(self, '_gain_callback', None)
        if amount > 0 and callable(callback):
            try:
                return max(0, int(callback(self.player_id, resource, amount)))
            except ActionWorkBudgetExceeded:
                raise
            except Exception:
                return max(0, int(amount))
        return amount
