import random
import math
import json
import base64
import re
import copy
import time
from contextlib import contextmanager
from types import MethodType
from typing import Any, List, Dict, Optional, Tuple, Set
from cards import (
    CardDef, CardInstance, CARD_DEFS, DRAFT_RATIO, DRAFT_REROLLS,
    HAND_LIMIT, DRAW_PER_TURN, ELIXIR_RECOVERY, BASE_MAX_HEALTH,
    BASE_MAX_ELIXIR, BASE_MAX_MAGIC, INITIAL_HEALTH, INITIAL_ELIXIR,
    INITIAL_MAGIC, FIRST_PLAYER_ELIXIR, SECOND_PLAYER_HEALTH,
    DECK_SIZE, INITIAL_HAND_SIZE, FIRST_PLAYER_HAND_SIZE, build_draft_pool,
    create_deck_from_draft, ERROR_CARD_ID, normalize_card_flag, normalize_card_flags,
    clamp_card_layer, clamp_card_extra_hits, clamp_card_power, clamp_damage_hits, _new_instance_id,
    YGGDRASIL_HEAL,
)
from gtn.infrastructure.runtime_errors import MOD_RUNTIME_ERROR_MESSAGE, record_mod_runtime_error
from gtn.rules import official_statuses, player_snapshots
from gtn.rules.card_declarations import card_has_flag
from gtn.rules.card_events import dispatch_card_event
from gtn.rules.card_flags import card_flags_include
from gtn.rules import prediction
from gtn.rules.draft_options import (
    commit_draft_pick, commit_draft_reroll, ensure_first_bloom_draft_includes_sewage, generate_draft_options,
)
from gtn.rules import reality_events
from gtn.rules import prediction_outcome as _prediction_outcome
from mod_runtime_v2 import (
    ATOMIC_OP_MACROS,
    apply_param_synonyms,
    check_v2_condition,
    FOR_EACH_LIMIT,
    LoopBreak,
    LoopContinue,
    PILE_ZONE_NAMES,
    REMOVED_ATOMIC_OPS,
    RENAMED_ATOMIC_OPS,
    SELECTOR_FILTER_KEYS,
    SELECTOR_FIRST_KEYS,
    SELECTOR_TARGET_KEYS,
    V2ZoneError,
    ZONE_NAMES,
    ZONE_POSITIONS,
    normalize_zone_name,
    normalize_zone_names,
    normalize_zone_position,
    listener_body_from_params,
    listener_condition_from_params,
    listener_trigger_is_supported,
    loop_body_from_params,
    loop_condition,
    normalize_compare_operators,
    normalize_listener_trigger,
    plan_loop,
    run_loop_driver,
    run_pick_step,
    run_v2_event,
    run_v2_steps,
    step_is_silent,
    step_gate_conditions,
    validate_v2_ui_response,
)
from gtn.rules.damage_types import (
    DAMAGE_TAG_BATTERY, DAMAGE_TAG_BLEED, DAMAGE_TAG_DIRECT, DAMAGE_TAG_FIRE, DAMAGE_TAG_FRACTURE,
    DAMAGE_TAG_PHYSICAL, DAMAGE_TAG_POISON,
    DAMAGE_TYPE_MAGIC, DAMAGE_TYPE_PHYSICAL, damage_type_tag, infer_damage_type,
    is_status_damage_tag, status_damage_tag,
)
from gtn.rules import battle_log as _battle_log, damage_log as _damage_log
from gtn.rules.attack_damage import deal_attack_damage, resume_deferred_attack_hits
from gtn.rules.card_play import (
    choice_is_cancelled, commit_card_play, request_card_play_input, request_deck_reorder,
    resolve_deck_reorder, settle_played_card_destination,
)
from gtn.rules.counter_resolution import (
    iter_unprotected_equipment,
    resolve_accepted_counter,
    restore_pending_play_card,
    select_equipment_destruction_targets,
)
from gtn.rules.pile_placement import place_card_in_pile
from gtn.rules import card_movement, equipment_placement, match_opening, queued_auto_play
from gtn.rules.direct_damage import deal_direct_damage
from gtn.rules.effect_targets import (
    CHOSEN_EVENT_TARGET, event_target_references,
    recorded_play_targets, resolve_bound_target, resolve_group_targets,
)
from gtn.rules.card_transform import (
    choose_weighted_card_id, dna_replacement_candidates, transform_equipment, transform_zone_card,
)
from gtn.rules.equipment_placement import (
    TRANSFORMED_EQUIPMENT_CARD_ID, initialize_equipment_durability, place_equipment, register_equipment,
)
from gtn.rules.equipment_triggers import activate_equipment_trigger
from gtn.rules.player_projection import (
    project_duel_state, public_pending_choice, reveal_card_set, reveal_cards,
    reveal_enemy_hand, reveal_hand_cards, visible_card_dicts,
)
from gtn.rules import stat_events
from gtn.rules.turn_end import run_hand_owner_turn_end_events, settle_turn_end
from gtn.rules.turn_start import (
    TurnStartDrawResult, consume_coral_turn_skip, drain_turn_start_event_sources, finish_duel_turn_start,
    prepare_turn_start, prepare_turn_start_draw, queue_turn_start_action_inputs,
    resolve_foresight_choice, resume_turn_start_draw, run_zone_owner_turn_start_events,
    settle_before_duel_action, settle_turn_start_after_draw, settle_turn_start_draw,
    settle_turn_start_before_status_damage,
)
from gtn.rules.game_engine_state import (
    EquipmentInstance,
    InitialDeckSnapshot,
    ModLoopBreak,
    ModLoopContinue,
    PlayerState,
    SPIKEBALL_ADDED_PRECISION_FLAG,
    SPIKEBALL_ADDED_WIDE_STRIKE_FLAG,
    SPIKEBALL_BOOSTED_FLAG,
    apply_card_fission_level,
    apply_card_power_value,
    card_flag_active,
    clear_spikeball_play_flags,
    compact_initial_deck_snapshot,
    fresh_card_copy_from_dict,
    qualifies_backwater_achievement,
    reset_card_after_play,
    reset_card_for_discard,
)

from gtn.infrastructure.runtime_budget import ActionWorkBudgetExceeded

CORRUPTION_DAMAGE_MULTIPLIER = 1.5
LATE_ROUND_FIRE_START = 10
# Round 2 / Batch C generic registries (``custom_vars`` keys on the engine).
ABSORB_ATTACK_DAMAGE_KEY = 'absorb_attack_damage_events'
PLAY_LISTENERS_KEY = 'play_listeners'
# Round 6a: per-player flag written by the ``request(type:"forced_target")`` data step
# (the Light Bulb "everyone must target me" declaration).  Cleared at the
# declaring player's next turn start.
FORCED_TARGET_KEY = 'forced_target'

CARD_ZONE_LABELS_ZH = {
    'hand': '手牌',
    'deck': '抽牌堆',
    'discard': '弃牌堆',
    'exile': '放逐区',
    'equipment': '装备区',
}

CARD_TYPE_LABELS_ZH = {
    'thorn': '攻击牌',
    'bloom': '技能牌',
    'root': '装备牌',
    'guard': '反制牌',
    'curse': '诅咒牌',
    'infect': '状态牌',
}

CARD_FLAG_LABELS_ZH = {
    'precision': '精准',
    'exile': '放逐',
    'non_stackable': '不叠加',
    'indestructible': '不可摧毁',
    'sprout': '萌芽',
    'symbiosis': '共生',
    'attract': '吸附',
    # 2026-10-27：虚无标签注册名改为 ethereal（防与卡牌"虚空"混淆）；
    # void/nothingness 保留为旧名（存量卡牌定义继续生效）。
    'ethereal': '虚无',
    'void': '虚无',
    'nothingness': '虚无',
    'self_only': '不选择目标',
    'uncancellable': '不可取消',
    'rebound': '回转',
    'copy': '副本',
    'unique': '唯一',
    'swift': '迅捷',
    'heavy': '沉重',
    'temp_swift': '暂时迅捷',
    'temp_heavy': '暂时沉重',
    'temp_magic_heavy': '暂时魔力沉重',
    'unfading_power': '不灭:威力',
    'unfading_fission': '不灭:裂变',
    'stand_ready': '蓄势待发',
    'floating': '漂浮',
    'stealth': '隐匿',
    'revealed': '被揭示',
    'sublime': '崇高',
    'team_limited': '队伍限定',
    'team_unique': '队伍独一',
    'power': '威力',
    'magic_swift': '魔力迅捷',
    'wide_strike': '广域打击',
    'self_target': '自刃',
    'charge': '电荷',
    'ocean_blinded': '蒙蔽',
}

# Status attributes a generic "clear all statuses" step resets, plus the status
# ids/aliases card data may name individually.  Mirrors the shared status list so
# converted cards (e.g. the Illuminati triangle cleanup) clear exactly the same set
# the bespoke atoms used to.
CLEARABLE_STATUS_FIELDS = (
    'poison', 'fire', 'toxic', 'dodge', 'sluggish', 'overload', 'foresight', 'fracture',
    'stagnation', 'blind', 'heal_block', 'weakness', 'bleed', 'attack_blocked', 'attack_only',
    'magic_blocked', 'skip_turn',
)

STATUS_FIELD_ALIASES = {
    'poison': 'poison', '中毒': 'poison',
    'burn': 'fire', 'fire': 'fire', '灼烧': 'fire',
    'toxic': 'toxic', '淬毒': 'toxic',
    'dodge': 'dodge', '闪避': 'dodge',
    'sluggish': 'sluggish', '迟缓': 'sluggish',
    'overload': 'overload', '超载': 'overload',
    'foresight': 'foresight', '预知': 'foresight',
    'fracture': 'fracture', '破损': 'fracture',
    'stagnation': 'stagnation', '滞留': 'stagnation',
    'blind': 'blind', '失明': 'blind',
    'heal_block': 'heal_block', '禁疗': 'heal_block',
    'weakness': 'weakness', '虚弱': 'weakness',
    'bleed': 'bleed', '流血': 'bleed',
    'attack_blocked': 'attack_blocked', '禁攻': 'attack_blocked',
    'attack_only': 'attack_only', '仅攻击': 'attack_only',
    'magic_blocked': 'magic_blocked', '魔力封锁': 'magic_blocked',
    'skip_turn': 'skip_turn', 'stunned': 'skip_turn', 'dizzy': 'skip_turn', '眩晕': 'skip_turn',
    'untargetable': 'untargetable', '不可选中': 'untargetable',
    'equip_protection': 'equipment_protection', 'equipment_protection': 'equipment_protection',
    '装备保护': 'equipment_protection', '装备摧毁保护': 'equipment_protection',
    'nazar': 'nazar', '邪眼': 'nazar',
}


_SUBLIME_FLAGS = frozenset(('sublime', 'vanilla:sublime', 'tag_sublime', 'tag_vanilla:sublime'))

_PLAYER_CALLBACK_BINDINGS = (
    ('_enter_hand_callback', '_handle_card_enter_hand'),
    ('_draw_callback', '_handle_draw_callback'),
    ('_heal_callback', '_jurassic_redirect_healing'),
    ('_magic_gain_callback', '_jurassic_redirect_magic_gain'),
)


class GameEngine(reality_events.RealityEngineMixin):
    # Round 40 / 批次 AE-2：``assembler_effect`` 与其兜底奖励表
    # （``DEFAULT_ASSEMBLER_REWARDS``）已删除——重构机改成卡数据里的通用步骤
    # （请求选牌 → 放逐 → 随机奖励表 → 造牌 / 迅捷 / 碎片），奖励表本身留在
    # 卡数据（`factory:assembler` 的 ``set_var(random_choice:[…])``）里。
    # These cards are internal products of built-in setup effects. They must be
    # constructible even when Vanilla Cards is disabled, without entering the
    # normal draft pool for that loadout.
    BUILTIN_SETUP_CARD_IDS = frozenset({'ManaOrb', 'Light', 'Dust', 'Yggdrasil'})
    # Which built-in product card each setup event creates (event id -> card).
    SETUP_PRODUCT_CARDS = {2: 'ManaOrb', 3: 'Light', 8: 'Yggdrasil', 9: 'Dust'}
    # Built-in fallback card of the world-tree protection family.
    SETUP_CARD_YGGDRASIL = 'Yggdrasil'
    # Built-in fallback card of ``add_equipment_to_zone`` when data omits it.
    SETUP_CARD_LEAF = 'Leaf'
    # 反制窗口节奏（设计 2026-09-28，仅真实对局启用——solo/AI 训练保持即时）：
    # 有人可反制的窗口最长 5s，到点服务端自动替未响应者「不反制」；
    # 无人可反制的非装备牌也开 2s 纯等待窗（不泄露时序信息）；
    # 2s 内到达的响应由 app 层压到整 2s 再结算（2s 内完成也 2s 时结束）。
    FORCED_RESPONSE_WINDOW_SECONDS = 5.0
    FORCED_WAIT_SECONDS = 2.0
    OPENING_EVENTS = match_opening.OPENING_EVENTS
    OPENING_EVENT_ORDER = match_opening.OPENING_EVENT_ORDER
    LEGACY_OPENING_EVENTS = match_opening.LEGACY_OPENING_EVENTS
    OPENING_EVENT_COLORS = match_opening.OPENING_EVENT_COLORS
    MAGIC_CARD_POOL = ['MagicBone', 'MagicStinger', 'MagicSewage', 'MagicNazar', 'MagicBubble']
    compact_initial_decks_on_write = False
    _native_mulligan = None

    DEEPCOPY_SHARED_ATTRS = (
        'v2_loadout',
        'v2_ui_components',
        'v2_tag_defs',
        'v2_status_defs',
        'v2_opening_event_defs',
        'v2_event_hooks',
        'allowed_card_ids',
        'available_builtin_setup_card_ids',
    )
    DEEPCOPY_SHALLOW_ATTRS = (
        '_solo_undo_stack',
        '_solo_redo_stack',
    )

    @property
    def mulligan_picks(self) -> list[list[int] | None]:
        native = self._native_mulligan
        if native is not None:
            return native.snapshot()
        try:
            return self.__dict__['mulligan_picks']
        except KeyError:
            raise AttributeError('mulligan_picks') from None

    @mulligan_picks.setter
    def mulligan_picks(self, picks: list[list[int] | None]) -> None:
        self.__dict__.pop('_native_mulligan', None)
        self.__dict__['mulligan_picks'] = picks

    def __getstate__(self) -> dict[str, Any]:
        state = self.__dict__
        if self._native_mulligan is not None:
            # Keep snapshots readable by hosts that have no native extension.
            state = state.copy()
            state['mulligan_picks'] = state.pop('_native_mulligan').snapshot()
        return state

    def __deepcopy__(self, memo):
        existing = memo.get(id(self))
        if existing is not None:
            return existing
        clone = self.__class__.__new__(self.__class__)
        memo[id(self)] = clone
        for attr, value in self.__dict__.items():
            if attr in self.DEEPCOPY_SHARED_ATTRS:
                setattr(clone, attr, value)
            elif attr in self.DEEPCOPY_SHALLOW_ATTRS:
                setattr(clone, attr, copy.copy(value))
            else:
                setattr(clone, attr, copy.deepcopy(value, memo))
        clone._bind_player_callbacks()
        return clone

    def _begin_action_work_budget(self, limit: int):
        limit = max(1, int(limit or 1))
        self._action_work_budget_initial = limit
        self._action_work_budget_remaining = limit

    def _end_action_work_budget(self):
        initial = int(getattr(self, '_action_work_budget_initial', 0) or 0)
        remaining = int(getattr(self, '_action_work_budget_remaining', initial) or 0)
        self.__dict__.pop('_action_work_budget_initial', None)
        self.__dict__.pop('_action_work_budget_remaining', None)
        return max(0, initial - remaining)

    def _consume_action_work(self, units: int = 1):
        if '_action_work_budget_remaining' not in self.__dict__:
            return
        remaining = int(self._action_work_budget_remaining) - max(1, int(units or 1))
        self._action_work_budget_remaining = remaining
        if remaining < 0:
            raise ActionWorkBudgetExceeded('isolated action work budget exceeded')

    # Round 47 / 批次 AK：这张表只剩"宏"（写出来即改写成规范 op 的别名），
    # 唯一来源是 ``mod_spec_v2.ATOMIC_OP_MACROS``（``damage`` → ``deal_damage``、
    # ``defer_death_checks`` → ``defer_game_over``）。历史沿革留在上面的注释里：
    # 每批收敛删掉的旧名都进了 ``mod_spec_v2.REMOVED_ATOMIC_OPS`` /
    # ``RENAMED_ATOMIC_OPS``，写出来拿到"已移除/已改名 + 替代写法"的显式报错，
    # 而**自己指自己的空别名不算宏**，Round 47 一并清掉
    # （``copy_card`` / ``remove_specific_card`` / ``multiply_next_damage``；
    # ``self._EFFECT_ALIASES.get(x, x)`` 对它们是恒等，删除不改变行为）。
    _EFFECT_ALIASES = dict(ATOMIC_OP_MACROS)
    # 历史沿革逐条留档（下面这些名字都已经不是本表条目）：
        # Round 30 / 批次 Y：``damage_multi`` → ``deal_damage_multi`` 这条别名随
        # 「多段伤害 = ``deal_damage(hits=N)``」收敛一起删除；旧名写出来会先被
        # ``_retired_atom_runtime_error`` 拦下，拿到 mod_spec_v2.REMOVED_ATOMIC_OPS
        # 的"已移除 + 替代写法"（替代写法里带 ``hits``）。
        # Round 24（C 类收敛）：状态三兄弟 poison/burn/toxic 与增益/属性族
        # add_armor/gain_dodge/dodge_permanent/remove_armor/set_armor/dodge_this、
        # 清状态族 clear_buffs/clear_debuffs/clear_all_effects、每回合修正族
        # mod_e_regen/mod_m_regen/mod_draw、资源族 cost_e/cost_m、全局倍率族
        # global_*_mult 一并合并（见 mod_spec_v2.REMOVED_ATOMIC_OPS 的替代写法），
        # 这里不再登记旧名——写出来会拿到"已移除 + 请改用"的显式报错。
        # Round 29 / 批次 X：``choose_from_exile`` / ``destroy_*_equip`` /
        # ``move_to_*`` / ``player_prop_*`` / ``record_*`` / ``reset_counter``
        # 这批名字已合并进规范 op，从本表删掉（写出来拿到
        # mod_spec_v2.REMOVED_ATOMIC_OPS 的"已移除 + 替代写法"）。
        # Round 33 / 批次 AB：``reveal_hand`` / ``steal_card`` 两个别名随
        # ``reveal`` 伞与 ``move_card(mode:"steal")`` 一起删除——旧名写出来会
        # 拿到 mod_spec_v2.REMOVED_ATOMIC_OPS 的"已移除 + 替代写法"。
        # Round 27: ``discard`` / ``random_discard_from_hand`` 的实现与别名一起
        # 删除（拆成"取值表达式 + 通用步骤"，见
        # mod_spec_v2.REMOVED_ATOMIC_OPS 的替代写法）。
        # Round 20: ``random_move_card_to_hand`` / ``move_random_card_to_hand``
        # 是 Round 1 草稿名，实现与别名一并删除（老数据会得到显式
        # "已移除 + 替代写法" 报错，见 mod_spec_v2.REMOVED_ATOMIC_OPS）。
        # Round 35：``seal_equipment`` 并进 ``equipment_op(mode:"seal")``，这条
        # 旧别名（``seal_equipment_layers``）随之进 mod_spec_v2.RENAMED_ATOMIC_OPS，
        # 写出来拿到"已改名 + 伞写法"的显式报错。
        # Round 22（别名收敛）：auto_play_queue_add / queue_auto_play_card /
        # kitty_auto_play / bounce_attack / ocean_for_each_selectable_target /
        # for_each_selectable_target 这批旧名从两张别名表一起删除，改由
        # mod_spec_v2.RENAMED_ATOMIC_OPS 显式报错。
        # Round 33 / 批次 AB：``shuffle_discard_into_deck`` / ``give_card_to_hand`` /
        # ``give_card_to_deck`` 已分别并入 ``shuffle(zone:"discard")`` 与
        # ``move_card(mode:"give", target_zone:...)``，从本表删除（旧名写出来拿到
        # REMOVED_ATOMIC_OPS 的替代写法）。
        # Round 29 / 批次 X + Round 35：``destroy_*_equip`` / ``destroy_equipment``
        # 已合并进 ``equipment_op(mode:"destroy", pick=...)``。
        # Round 42 / 批次 AF：``counter_equip_protect`` 整个删除（装备保护层数
        # 由 ``player_prop_change(mode:"add", property:"equipment_protection")``
        # 写），所以 ``equip_protection`` 这条别名也一并注销——写出来会先被
        # ``_retired_atom_runtime_error`` 拦下，拿到 ``REMOVED_ATOMIC_OPS`` 的
        # 替代写法。
        # Round 35：``remove_equip_protection`` / ``place_as_equip`` /
        # ``add_tag`` / ``add_tag_to_zone`` / ``auto_play_card`` /
        # ``auto_play_zone_top`` / ``status_add_named`` / ``status_remove_named`` /
        # ``clear_statuses`` / ``settle_status`` 都并进伞原子（见
        # mod_spec_v2.REMOVED_ATOMIC_OPS），因此这些"自己指自己"的别名一并删除：
        # 写出来会先被 ``_retired_atom_runtime_error`` 拦下，拿到替代写法。
        # Round 38 / 批次 AD-3：``block_own_actions``（别名 ``block_action``）/
        # ``block_card_type`` / ``force_card_type`` / ``nullify_current_card``
        # 四条行为过滤原子并进 ``action_filter(mode:"block_own"|"block_type"|
        # "force_type"|"negate")``，这些别名条目一并删除——旧名写出来会先被
        # ``_retired_atom_runtime_error`` 拦下，拿到替代写法。
        # Round 38 / 批次 AD-3：``skip_turn`` / ``extra_turn`` / ``force_end_turn``
        # 三条回合控制原子并进 ``turn_control(mode:"skip"|"extra"|"end")``，
        # 这三条"自己指自己"的别名一并删除——旧名写出来会先被
        # ``_retired_atom_runtime_error`` 拦下，拿到替代写法。
        # Round 42 / 批次 AF：``mark_self_damage_source`` / ``fission`` / ``fusion`` /
        # ``transform_card`` / ``modify_damage`` 已删除（见 mod_spec_v2.REMOVED_ATOMIC_OPS），
        # 顺带把历史上留下的三条同类残项（``reduce_next_cost`` / ``increase_next_cost`` /
        # ``swap_health``，都是更早批次已删的 op）一并清掉——它们"自己指自己"、
        # 目标早就没有实现，写出来会先被 ``_retired_atom_runtime_error`` 拦下。
        # Round 29 / 批次 X：``player_prop_*`` / ``card_var_*`` / ``var_*`` /
        # ``record_*`` / ``reset_counter`` / ``move_to_*`` / ``choose_from_*``
        # 这批名字已合并进规范 op，从本表删掉——写出来会先被
        # ``_retired_atom_runtime_error`` 拦下，拿到 mod_spec_v2.REMOVED_ATOMIC_OPS
        # 的"已移除 + 替代写法"。
        # Round 33 / 批次 AB：``exile_this`` / ``swap_hands`` 已并入
        # ``move_card(zone:"exile")`` / ``move_card(mode:"swap_hands")``。
        # Round 30 / 批次 Y：``add_status`` / ``remove_status`` / ``set_status``
        # 三条旧写法（Round 15 起曾是"默认播报层数"的真原子）随零用量清理一起
        # 删除——规范写法 ``status_add_named`` / ``status_remove_named``
        # 用 ``log`` 参数即可拿到同一句战报。旧名写出来会先被
        # ``_retired_atom_runtime_error`` 拦下，拿到替代写法。
        # Round 31 / 批次 Z：``clear_status`` / ``set_status_named`` /
        # ``resolve_status_once`` / ``set_untargetable`` / ``untargetable_layers`` /
        # ``set_invincible`` / ``reveal_deck_top`` / ``reveal_tag_hand`` /
        # ``put_card_to_deck`` / ``give_card_to_discard`` / ``remove_tag`` /
        # ``remove_tag_from_zone`` / ``clear_tags`` / ``toggle_tag_in_zone`` /
        # ``for_each_target`` / ``resource_spend`` / ``destroy_self_equipment`` /
        # ``destroy_current_equipment`` / ``destroy_all_destroyable_equipment`` /
        # ``destroy_equipment_choice_or_first`` / ``card_prop_set`` /
        # ``card_prop_add`` / ``card_prop_mul``（以及 Round 29 的六个兼容垫片名）
        # 从本表一并删掉：它们没有等价别名，写出来拿到 REMOVED_ATOMIC_OPS 里
        # 的"已移除 + 完整替代写法"。
        # 注意 ``invincible`` / ``untargetable`` 两个**属性名**仍在
        # ``player_prop_change`` 的 property 词表与剧情效果类型里使用，但作为
        # *效果类型* 的旧写法（无 ``status`` 参数）不再有等价实现，因此也不在
        # 本表：卡数据写它们会拿到"已移除 + player_status_layers"的报错。

    def _retired_atom_runtime_error(self, effect_type):
        """旧名在**引擎路径**上的显式报错（不是旧名时返回 ``None``）。

        Round 22 起挡 ``RENAMED_ATOMIC_OPS``（已改名），Round 24 起把
        ``REMOVED_ATOMIC_OPS``（已移除 + 替代写法）也接上，Round 25 的长尾
        登记残留（66 个旧名）沿用同一张表——引擎原子自己跑的 ``body`` /
        ``on_hit`` 与 v2 运行时保持同一套文案，不退回 ``Unknown effect``。
        Round 30 / 批次 Y 的三条状态旧写法与两条多段伤害旧名同样落在
        ``REMOVED_ATOMIC_OPS`` 里，走的就是这条路径。
        """

        renamed_to = RENAMED_ATOMIC_OPS.get(effect_type)
        if renamed_to:
            return RuntimeError(
                f'atomic op {effect_type!r} 已改名'
                f'（Round 22/25/29/30/31 词汇表收敛）；请改用 {renamed_to!r}'
            )
        if effect_type in REMOVED_ATOMIC_OPS:
            replacement = REMOVED_ATOMIC_OPS[effect_type]
            hint = f'；请改用 {replacement}' if replacement else '；该 op 没有等价替代'
            return RuntimeError(
                f'atomic op {effect_type!r} 已移除'
                f'（Round 20/24/25/29/30/31 原子与词汇表收敛）{hint}'
            )
        return None


    def _current_turn_marker(self) -> int:
        try:
            turn_index = getattr(self, 'turn_index', None)
            if turn_index is not None:
                return int(turn_index)
            return int(getattr(self, 'current_player', -1))
        except Exception:
            return -1

    TURN_BOUNDARY_CARD_EVENTS = frozenset({
        'owner_turn_start',
        'target_turn_start',
        'enemy_turn_start',
        'any_turn_start',
        'owner_turn_end',
        'hand_owner_turn_start',
        'hand_owner_turn_end',
        'discard_owner_turn_start',
        'deck_owner_turn_start',
    })

    def _start_new_turn_boundary(self) -> int:
        serial = int(getattr(self, '_turn_boundary_serial', 0) or 0) + 1
        self._turn_boundary_serial = serial
        self._turn_boundary_id = serial
        self._turn_boundary_active = True
        self._turn_boundary_processed_sources = set()
        self._turn_start_auto_settlement_player = None
        return serial

    def _ensure_turn_boundary(self) -> int:
        if not bool(getattr(self, '_turn_boundary_active', False)):
            return self._start_new_turn_boundary()
        return int(getattr(self, '_turn_boundary_id', 0) or 0)

    def _finish_turn_boundary(self):
        self._turn_boundary_active = False
        self._turn_boundary_processed_sources = set()
        self._turn_start_auto_settlement_player = None

    def _turn_boundary_claim(self, key) -> bool:
        if not bool(getattr(self, '_turn_boundary_active', False)):
            return True
        processed = getattr(self, '_turn_boundary_processed_sources', None)
        if not isinstance(processed, set):
            processed = set()
            self._turn_boundary_processed_sources = processed
        normalized = tuple(key) if isinstance(key, (list, tuple)) else (str(key),)
        if normalized in processed:
            return False
        if len(processed) >= 4096:
            return False
        processed.add(normalized)
        return True

    def _turn_boundary_card_event_key(self, owner_id: int, card: Optional[CardInstance],
                                      event_name: str, extra_context: Optional[dict] = None):
        context = extra_context if isinstance(extra_context, dict) else {}
        current_player = int(getattr(self, 'current_player', -1) or 0)
        target_id = context.get('target_id', current_player)
        try:
            target_id = int(target_id)
        except (TypeError, ValueError):
            target_id = current_player
        instance_id = getattr(card, 'instance_id', None)
        return (
            'card_event',
            str(event_name or ''),
            current_player,
            int(owner_id),
            instance_id,
            target_id,
            str(context.get('zone') or ''),
        )

    def _claim_turn_boundary_card_event(self, owner_id: int, card: Optional[CardInstance],
                                        event_name: str, extra_context: Optional[dict] = None) -> bool:
        if event_name not in self.TURN_BOUNDARY_CARD_EVENTS:
            return True
        return self._turn_boundary_claim(
            self._turn_boundary_card_event_key(owner_id, card, event_name, extra_context)
        )

    def _mark_bandage_death_pending(self, player_id: int):
        if not (0 <= player_id < len(self.players)):
            return
        ps = self.players[player_id]
        ps.bandage_death_pending = True
        # Keep the legacy serialized field, but pin it to the Bandage owner.
        # The effect now expires at that player's own turn end, including the
        # turn in which it triggered and turns whose action phase was skipped.
        ps.bandage_death_action_player_id = player_id
        if bool(getattr(self, '_turn_boundary_active', False)):
            ps.bandage_trigger_boundary_id = int(getattr(self, '_turn_boundary_id', -1) or -1)
        else:
            ps.bandage_trigger_boundary_id = int(getattr(self, '_turn_boundary_serial', 0) or 0)

    def _arm_bandages_for_action(self, action_player_id: Optional[int] = None):
        """Normalize pending Bandages loaded from the previous team-turn rule."""
        if action_player_id is None:
            action_player_id = int(getattr(self, 'current_player', -1) or 0)
        if not (0 <= action_player_id < len(self.players)):
            return
        for player_id, ps in enumerate(self.players):
            if not bool(getattr(ps, 'bandage_death_pending', False)):
                continue
            ps.bandage_death_action_player_id = player_id

    def _expire_bandages_after_action(self, action_player_id: Optional[int] = None):
        if action_player_id is None:
            action_player_id = int(getattr(self, 'current_player', -1) or 0)
        if not (0 <= action_player_id < len(self.players)):
            return
        expired = []
        for player_id, ps in enumerate(self.players):
            if not bool(getattr(ps, 'bandage_death_pending', False)):
                continue
            if player_id != action_player_id:
                continue
            ps.health = 0
            ps.bandage_death_pending = False
            ps.bandage_trigger_boundary_id = -1
            ps.bandage_death_action_player_id = -1
            self._clear_invincible_state(player_id)
            self.log_msg(f"{self.pn(player_id)}的绷带效果结束，自己回合结束时死亡！")
            expired.append(player_id)
        if not expired:
            return
        on_player_death = getattr(self, '_on_player_death', None)
        if callable(on_player_death):
            self._game_over_defer_depth += 1
            try:
                for player_id in expired:
                    on_player_death(player_id)
            finally:
                self._game_over_defer_depth -= 1
        self._check_game_over()

    def _set_invincible_until_next_own_turn_start(self, player_id: int):
        """无敌到该玩家下个回合开始（ygg 9.22 调整：不再覆盖复活后的自己回合）。"""
        if not (0 <= player_id < len(self.players)):
            return
        self._set_invincible_until_next_own_turn_end(player_id)
        self.players[player_id].invincible_expire_on_turn_start = True

    def _set_invincible_until_player_next_turn_start(self, player_id: int, trigger_player_id: Optional[int]):
        """无敌到「触发该效果的玩家」下个回合开始（设计 9.29：ygg 无敌改为
        触发者的下一回合开始时清除，而不是持有者自己的回合开始）。"""
        if not (0 <= player_id < len(self.players)):
            return
        self._set_invincible_until_next_own_turn_start(player_id)
        if trigger_player_id is not None and 0 <= trigger_player_id < len(self.players):
            self.players[player_id].invincible_until_player = int(trigger_player_id)

    def _set_invincible_until_next_own_turn_end(self, player_id: int):
        if not (0 <= player_id < len(self.players)):
            return
        ps = self.players[player_id]
        ps.invincible = True
        ps.achievement_invincible_triggered = True
        ps.invincible_until_player = player_id
        ps.invincible_granted_round = int(getattr(self, 'round_num', 0) or 0)
        ps.invincible_granted_turn_marker = self._current_turn_marker()
        # R-29467：覆盖旧的世界树型残留标志，确保本型无敌只在回合结束时到期。
        ps.invincible_expire_on_turn_start = False

    def _note_achievement_health(self, player_id: int):
        if not (0 <= player_id < len(self.players)):
            return
        ps = self.players[player_id]
        try:
            current = int(getattr(ps, 'health', 0) or 0)
            previous = int(getattr(ps, 'achievement_min_health', current))
            ps.achievement_min_health = min(previous, current)
        except Exception:
            pass

    def _note_achievement_death(self, player_id: int):
        if not (0 <= player_id < len(self.players)):
            return
        ps = self.players[player_id]
        self._note_achievement_health(player_id)
        try:
            if int(getattr(ps, 'health', 0) or 0) <= 0 and getattr(ps, 'achievement_death_round', None) is None:
                ps.achievement_death_round = int(getattr(self, 'round_num', 0) or 0)
        except Exception:
            pass

    def _note_achievement_play(self, player_id: int, card: Optional[CardInstance]):
        if card is None or not (0 <= player_id < len(self.players)):
            return
        ps = self.players[player_id]
        try:
            turn_count = sum(int(v or 0) for v in (getattr(ps, 'cards_played_this_turn', {}) or {}).values())
            ps.achievement_max_cards_played_turn = max(int(getattr(ps, 'achievement_max_cards_played_turn', 0) or 0), turn_count)
        except Exception:
            pass
        try:
            def_id = str(getattr(card, 'def_id', '') or '')
            is_light = def_id.lower().endswith(':light') or def_id.lower() == 'light'
            if def_id and not is_light and def_id == str(getattr(ps, 'achievement_last_played_def_id', '') or ''):
                ps.achievement_last_played_def_count = int(getattr(ps, 'achievement_last_played_def_count', 0) or 0) + 1
            else:
                ps.achievement_last_played_def_id = def_id
                ps.achievement_last_played_def_count = 0 if is_light or not def_id else 1
            ps.achievement_max_same_name_streak = max(
                int(getattr(ps, 'achievement_max_same_name_streak', 0) or 0),
                int(getattr(ps, 'achievement_last_played_def_count', 0) or 0),
            )
        except Exception:
            pass

    def achievement_total_card_plays(self, player_id: int) -> int:
        if not (0 <= player_id < len(self.players)):
            return 0
        try:
            return max(0, int(getattr(self.players[player_id], 'achievement_total_card_plays', 0) or 0))
        except Exception:
            return 0

    def _note_achievement_card_discarded(self, player_id: int, card: Optional[CardInstance]):
        if card is None or not (0 <= player_id < len(self.players)):
            return
        try:
            instance_id = int(getattr(card, 'instance_id', 0) or 0)
            if not instance_id:
                return
            ps = self.players[player_id]
            counts = getattr(ps, 'achievement_same_instance_play_counts', None)
            if not isinstance(counts, dict):
                counts = {}
                ps.achievement_same_instance_play_counts = counts
            counts[instance_id] = int(counts.get(instance_id, 0) or 0) + 1
            ps.achievement_max_same_instance_plays = max(
                int(getattr(ps, 'achievement_max_same_instance_plays', 0) or 0),
                counts[instance_id],
            )
        except Exception:
            pass

    def _achievement_is_enemy(self, source_id: int, target_id: int) -> bool:
        if source_id == target_id:
            return False
        try:
            if hasattr(self, 'get_enemies'):
                return target_id in self.get_enemies(source_id)
        except Exception:
            pass
        return len(getattr(self, 'players', []) or []) == 2

    def _achievement_visible_card_total(self, player_id: int) -> int:
        if not (0 <= player_id < len(self.players)):
            return 0
        ps = self.players[player_id]
        try:
            return int(len(ps.hand) + len(ps.deck) + len(ps.discard))
        except Exception:
            return 0

    def _note_achievement_enemy_card_total(self, target_id: int):
        if not (0 <= target_id < len(self.players)):
            return
        total = self._achievement_visible_card_total(target_id)
        for source_id, source in enumerate(self.players):
            if self._achievement_is_enemy(source_id, target_id):
                try:
                    current = int(getattr(source, 'achievement_min_enemy_card_total', 999999) or 999999)
                    source.achievement_min_enemy_card_total = min(current, total)
                except Exception:
                    pass

    def _note_achievement_equipment_count(self, player_id: int):
        if not (0 <= player_id < len(self.players)):
            return
        try:
            ps = self.players[player_id]
            ps.achievement_max_equipment_count = max(
                int(getattr(ps, 'achievement_max_equipment_count', 0) or 0),
                len(getattr(ps, 'equipment', []) or []),
            )
        except Exception:
            pass

    def _note_achievement_equipment_destroyed(self, source_id: Optional[int]):
        if source_id is None or not (0 <= source_id < len(self.players)):
            return
        try:
            ps = self.players[source_id]
            ps.achievement_equipment_destroyed = int(getattr(ps, 'achievement_equipment_destroyed', 0) or 0) + 1
        except Exception:
            pass

    def _note_achievement_counter_success(self, player_id: int):
        if not (0 <= player_id < len(self.players)):
            return
        try:
            ps = self.players[player_id]
            ps.achievement_counter_successes = int(getattr(ps, 'achievement_counter_successes', 0) or 0) + 1
        except Exception:
            pass

    def _note_achievement_status_peak(self, target_id: int):
        if not (0 <= target_id < len(self.players)):
            return
        target = self.players[target_id]
        self._note_achievement_enemy_card_total(target_id)
        try:
            root_armor = self._custom_status_value(target_id, 'jungle:root', 'jungle:root_status', 'root_status')
        except Exception:
            root_armor = 0
        try:
            total_armor = max(0, int(getattr(target, 'armor', 0) or 0) + int(root_armor or 0))
            target.achievement_max_armor = max(
                int(getattr(target, 'achievement_max_armor', 0) or 0),
                total_armor,
            )
        except Exception:
            pass
        try:
            current_attack_blocked = max(0, int(getattr(target, 'attack_blocked', 0) or 0))
            last_attack_blocked = max(0, int(getattr(target, 'achievement_last_attack_blocked_value', current_attack_blocked) or 0))
            if current_attack_blocked > last_attack_blocked:
                target.achievement_attack_blocked_received = (
                    int(getattr(target, 'achievement_attack_blocked_received', 0) or 0)
                    + current_attack_blocked - last_attack_blocked
                )
            target.achievement_last_attack_blocked_value = current_attack_blocked
        except Exception:
            pass
        try:
            current_untargetable = max(0, int(getattr(target, 'untargetable', 0) or 0))
            last_untargetable = max(0, int(getattr(target, 'achievement_last_untargetable_value', current_untargetable) or 0))
            if current_untargetable > last_untargetable:
                target.achievement_untargetable_received = (
                    int(getattr(target, 'achievement_untargetable_received', 0) or 0)
                    + current_untargetable - last_untargetable
                )
            target.achievement_last_untargetable_value = current_untargetable
            target.achievement_max_untargetable = max(
                int(getattr(target, 'achievement_max_untargetable', 0) or 0),
                int(getattr(target, 'achievement_untargetable_received', 0) or 0),
                current_untargetable,
            )
        except Exception:
            pass
        try:
            status_types = 0
            builtin_values = [
                getattr(target, 'poison', 0), getattr(target, 'fire', 0), getattr(target, 'dodge', 0),
                getattr(target, 'armor', 0), getattr(target, 'triangle_stacks', 0), getattr(target, 'toxic', 0),
                getattr(target, 'overload', 0), getattr(target, 'foresight', 0), getattr(target, 'fracture', 0),
                getattr(target, 'stagnation', 0), getattr(target, 'blind', 0), getattr(target, 'heal_block', 0),
                getattr(target, 'weakness', 0), getattr(target, 'bleed', 0), getattr(target, 'attack_blocked', 0),
                getattr(target, 'attack_only', 0), getattr(target, 'honey_control_turns', 0),
            ]
            status_types += sum(1 for value in builtin_values if int(value or 0) > 0)
            custom = getattr(target, 'custom_statuses', {}) or {}
            status_types += sum(1 for value in custom.values() if int(value or 0) > 0)
        except Exception:
            status_types = 0
        for source_id, source in enumerate(self.players):
            if source_id == target_id:
                continue
            try:
                if hasattr(self, 'get_enemies'):
                    is_enemy = target_id in self.get_enemies(source_id)
                else:
                    is_enemy = len(self.players) == 2
                if is_enemy:
                    source.achievement_max_enemy_poison = max(
                        int(getattr(source, 'achievement_max_enemy_poison', 0) or 0),
                        int(getattr(target, 'poison', 0) or 0),
                    )
                    source.achievement_max_enemy_fire = max(
                        int(getattr(source, 'achievement_max_enemy_fire', 0) or 0),
                        int(getattr(target, 'fire', 0) or 0),
                    )
                    source.achievement_max_enemy_poison_fire_min = max(
                        int(getattr(source, 'achievement_max_enemy_poison_fire_min', 0) or 0),
                        min(int(getattr(target, 'poison', 0) or 0), int(getattr(target, 'fire', 0) or 0)),
                    )
                    enemy_frost = max(0, int(self._arctic_frost_value(target_id) or 0))
                    source.achievement_max_enemy_frost = max(
                        int(getattr(source, 'achievement_max_enemy_frost', 0) or 0),
                        enemy_frost,
                    )
                    # 冰火两重天：10 火 + 30 霜冻 ⇔ min(火×3, 霜冻) >= 30。
                    source.achievement_max_enemy_fire_frost_dual = max(
                        int(getattr(source, 'achievement_max_enemy_fire_frost_dual', 0) or 0),
                        min(int(getattr(target, 'fire', 0) or 0) * 3, enemy_frost),
                    )
                    source.achievement_max_enemy_status_types = max(
                        int(getattr(source, 'achievement_max_enemy_status_types', 0) or 0),
                        int(status_types or 0),
                    )
                    source.achievement_max_enemy_attack_blocked = max(
                        int(getattr(source, 'achievement_max_enemy_attack_blocked', 0) or 0),
                        int(getattr(target, 'achievement_attack_blocked_received', 0) or 0),
                    )
            except Exception:
                pass

    def _reset_achievement_match_stats(self, player_id: int):
        if not (0 <= player_id < len(self.players)):
            return
        ps = self.players[player_id]
        ps.achievement_min_health = ps.health
        ps.achievement_invincible_triggered = False
        ps.achievement_played_thorn = False
        ps.achievement_yggdrasil_revived = False
        ps.achievement_total_healed = 0
        ps.achievement_max_single_damage_dealt = 0
        ps.achievement_max_cards_played_turn = 0
        ps.achievement_turn_elixir_gained = 0
        ps.achievement_max_turn_elixir_gained = 0
        ps.achievement_same_instance_play_counts = {}
        ps.achievement_max_same_instance_plays = 0
        ps.achievement_last_played_def_id = ''
        ps.achievement_last_played_def_count = 0
        ps.achievement_max_same_name_streak = 0
        ps.achievement_max_enemy_poison = 0
        ps.achievement_max_enemy_fire = 0
        ps.achievement_max_enemy_poison_fire_min = 0
        ps.achievement_max_enemy_frost = 0
        ps.achievement_max_enemy_fire_frost_dual = 0
        ps.achievement_max_enemy_status_types = 0
        ps.achievement_attack_blocked_received = 0
        ps.achievement_last_attack_blocked_value = max(0, int(getattr(ps, 'attack_blocked', 0) or 0))
        ps.achievement_max_enemy_attack_blocked = 0
        ps.achievement_untargetable_received = 0
        ps.achievement_last_untargetable_value = max(0, int(getattr(ps, 'untargetable', 0) or 0))
        ps.achievement_max_untargetable = max(0, int(getattr(ps, 'untargetable', 0) or 0))
        ps.achievement_team_double_resources = False
        ps.achievement_min_enemy_card_total = 999999
        ps.achievement_counter_successes = 0
        ps.achievement_equipment_destroyed = 0
        ps.achievement_max_equipment_count = len(getattr(ps, 'equipment', []) or [])
        try:
            root_armor = self._custom_status_value(player_id, 'jungle:root', 'jungle:root_status', 'root_status')
        except Exception:
            root_armor = 0
        ps.achievement_max_armor = max(0, int(getattr(ps, 'armor', 0) or 0) + int(root_armor or 0))
        ps.achievement_total_card_plays = 0
        ps.achievement_dodge_damage_prevented = 0
        ps.achievement_total_damage_output = 0
        ps.achievement_death_round = None
        ps.achievement_self_caused_death = False

    def _reset_achievement_turn_stats(self, player_id: int):
        if not (0 <= player_id < len(self.players)):
            return
        self.players[player_id].achievement_turn_elixir_gained = 0

    def _clear_invincible_state(self, player_id: int):
        if not (0 <= player_id < len(self.players)):
            return
        ps = self.players[player_id]
        ps.invincible = False
        ps.invincible_until_player = None
        ps.invincible_granted_round = -1
        ps.invincible_granted_turn_marker = -1
        # R-29467：世界树型无敌的"回合开始到期"标志必须随状态一起复位——
        # 残留时，之后绷带等"到回合结束"型无敌会在自己回合开始被误清除。
        ps.invincible_expire_on_turn_start = False

    def _should_expire_invincible_on_turn_start(self, player_id: int) -> bool:
        """该玩家回合开始时，是否有"无敌到该玩家下个回合开始"的效果到期
        （设计 9.29：到期的可能是以他为触发者的**其他玩家**的 ygg 无敌，
        不只是他自己的）。"""
        return bool(self._expiring_invincible_player_ids_on_turn_start(player_id))

    def _expiring_invincible_player_ids_on_turn_start(self, player_id: int) -> list:
        if not (0 <= player_id < len(self.players)):
            return []
        expiring = []
        current_round = int(getattr(self, 'round_num', 0) or 0)
        current_marker = self._current_turn_marker()
        for ps in self.players:
            if not getattr(ps, 'invincible', False):
                continue
            if not getattr(ps, 'invincible_expire_on_turn_start', False):
                continue
            until_player = getattr(ps, 'invincible_until_player', None)
            try:
                until_player = int(until_player) if until_player is not None else -1
            except (TypeError, ValueError):
                until_player = -1
            if until_player == player_id:
                pass  # 计时对象就是本回合玩家：正常到期
            else:
                # 反馈 #367：计时对象（触发者）已阵亡时，他的"下回合开始"永远
                # 不会到来，无敌会变成永久。触发者阵亡即视为计时完成——任意
                # 回合开始结算时清掉这类挂账。
                if not (0 <= until_player < len(self.players)):
                    continue
                if int(self.players[until_player].health or 0) > 0:
                    continue
            grant_round = int(getattr(ps, 'invincible_granted_round', -1) or -1)
            grant_marker = int(getattr(ps, 'invincible_granted_turn_marker', -1) or -1)
            if grant_round == current_round and grant_marker == current_marker:
                continue
            expiring.append(ps.player_id)
        return expiring

    def _should_expire_invincible_on_turn_end(self, player_id: int) -> bool:
        if not (0 <= player_id < len(self.players)):
            return False
        ps = self.players[player_id]
        if not ps.invincible:
            return False
        until_player = getattr(ps, 'invincible_until_player', None)
        if until_player is not None and until_player != player_id:
            return False
        grant_round_value = getattr(ps, 'invincible_granted_round', -1)
        grant_marker_value = getattr(ps, 'invincible_granted_turn_marker', -1)
        grant_round = int(grant_round_value if grant_round_value is not None else -1)
        grant_marker = int(grant_marker_value if grant_marker_value is not None else -1)
        current_round = int(getattr(self, 'round_num', 0) or 0)
        current_marker = self._current_turn_marker()
        return not (grant_round == current_round and grant_marker == current_marker)


    def _find_equipment_for_card(self, owner_id: int, card: Optional[CardInstance]):
        if card is None or owner_id < 0 or owner_id >= len(self.players):
            return None
        instance_id = getattr(card, 'instance_id', None)
        for eq in self.players[owner_id].equipment:
            if getattr(eq.card_instance, 'instance_id', None) == instance_id:
                return eq
        return None

    def _find_equipment_by_card_instance_id(self, instance_id):
        try:
            iid = int(instance_id)
        except Exception:
            return None, None
        for owner_id, ps in enumerate(self.players):
            for eq in ps.equipment:
                if getattr(eq.card_instance, 'instance_id', None) == iid:
                    return owner_id, eq
        return None, None

    def _resolve_equipment_ref(self, player_id, equipment_ref, current_card=None):
        if isinstance(equipment_ref, EquipmentInstance):
            return equipment_ref
        # Round 55 / 批次 AS：``for_each`` 遍历装备区时绑定的是一张牌实例，
        # ``{"ref": "<循环变量>"}`` 也复用同一套写法——这里按实例 id 找到那件装备。
        if isinstance(equipment_ref, CardInstance):
            _, eq = self._find_equipment_by_card_instance_id(getattr(equipment_ref, 'instance_id', None))
            return eq
        if equipment_ref is None:
            equipment_ref = {'ref': 'current_equipment'}
        if isinstance(equipment_ref, str):
            equipment_ref = {'ref': equipment_ref}
        if not isinstance(equipment_ref, dict):
            return None
        ref = equipment_ref.get('ref')
        if ref in ('event_equipment', 'trigger_equipment', 'destroyed_equipment'):
            context = getattr(self, '_active_effect_context', {}) or {}
            instance_id = context.get('selected_equipment_instance_id') if isinstance(context, dict) else None
            _, eq = self._find_equipment_by_card_instance_id(instance_id)
            return eq
        if ref in ('current_equipment', 'this_equipment'):
            eq = self._find_equipment_for_card(player_id, current_card)
            if eq is not None:
                return eq
            _, eq = self._find_equipment_by_card_instance_id(getattr(current_card, 'instance_id', None))
            return eq
        if ref in ('selected_equipment', 'choice_equipment'):
            context = getattr(self, '_active_effect_context', {}) or {}
            instance_id = context.get('selected_equipment_instance_id') if isinstance(context, dict) else None
            choice = getattr(self, '_active_choice', None) or {}
            if instance_id is None and isinstance(choice, dict):
                instance_id = choice.get('target_instance_id')
            if instance_id is None and isinstance(choice, dict) and isinstance(choice.get('target_instance_ids'), list) and choice.get('target_instance_ids'):
                instance_id = choice.get('target_instance_ids')[0]
            _, eq = self._find_equipment_by_card_instance_id(instance_id)
            return eq
        if ref == 'card_equipment':
            target_card = self._resolve_card_ref(player_id, equipment_ref.get('card'), current_card)
            _, eq = self._find_equipment_by_card_instance_id(getattr(target_card, 'instance_id', None))
            return eq
        if ref:
            context_vars = (getattr(self, '_active_effect_context', {}) or {}).get('vars')
            if isinstance(context_vars, dict):
                bound = context_vars.get(str(ref))
                if isinstance(bound, EquipmentInstance):
                    return bound
                if isinstance(bound, CardInstance):
                    _, eq = self._find_equipment_by_card_instance_id(getattr(bound, 'instance_id', None))
                    return eq
        return None

    def _get_equipment_property_value(self, eq, prop):
        if eq is None:
            return 0
        prop = str(prop or 'turns_equipped')
        if prop in ('turns_equipped', 'equip_turns', 'equipped_turns'):
            return int(getattr(eq, 'turns_equipped', 0))
        if prop in ('effect_target', 'target_player'):
            return int(getattr(eq, 'effect_target', getattr(eq, 'owner', 0)))
        if prop in ('corruption_active', 'is_corruption_active'):
            return 1 if bool(getattr(eq, 'corruption_active', False)) else 0
        if prop == 'owner':
            return int(getattr(eq, 'owner', 0))
        return int(getattr(eq, 'custom_vars', {}).get(prop, 0) or 0)

    def _get_status_count(self, target_id, status):
        if target_id < 0:
            return sum(self._get_status_count(pid, status) for pid in range(len(self.players)))
        if not (0 <= target_id < len(self.players)):
            return 0
        ps = self.players[target_id]
        status = str(status or '').strip()
        if status in ('invincible', '无敌', 'invulnerable'):
            # Round 103 / 批次 DD：无敌以前一律读 0（只有标签式开关，没有层数）。
            # 现在 ``status_op`` 也能施加/清除无敌，条件里读它要能看出状态，
            # 所以按 ``ps.invincible`` 报 1/0；它仍然不是"层数"类状态。
            return 1 if bool(getattr(ps, 'invincible', False)) else 0
        if status in ('status_immune', 'immune', '状态免疫'):
            return 1 if self._is_status_immune(target_id) else 0
        if self._is_status_immune(target_id) and status not in ('status_immune', 'immune', '状态免疫'):
            return 0
        if self._status_alias_declaration(status):
            return self._status_alias_value_for(target_id, self._status_alias_declaration(status))
        counts = {
            'poison': ps.poison,
            '中毒': ps.poison,
            'burn': ps.fire,
            'fire': ps.fire,
            '灼烧': ps.fire,
            'toxic': ps.toxic,
            '淬毒': ps.toxic,
            'dodge': ps.dodge,
            '闪避': ps.dodge,
            'equip_protection': ps.equipment_protection,
            'equipment_protection': ps.equipment_protection,
            '装备摧毁保护': ps.equipment_protection,
            '装备保护': ps.equipment_protection,
            'untargetable': int(getattr(ps, 'untargetable', 0) or 0),
            '不可选中': int(getattr(ps, 'untargetable', 0) or 0),
            'sluggish': ps.sluggish,
            '迟缓': ps.sluggish,
            'overload': ps.overload,
            '超载': ps.overload,
            'foresight': ps.foresight,
            '预知': ps.foresight,
            'fracture': ps.fracture,
            '破损': ps.fracture,
            'stagnation': ps.stagnation,
            '滞留': ps.stagnation,
            'blind': ps.blind,
            '失明': ps.blind,
            'heal_block': ps.heal_block,
            '禁疗': ps.heal_block,
            'weakness': ps.weakness,
            '虚弱': ps.weakness,
            'bleed': ps.bleed,
            '流血': ps.bleed,
            'fragment': ps.fragment_stacks,
            'fragment_stacks': ps.fragment_stacks,
            '碎片': ps.fragment_stacks,
            'stunned': ps.skip_turn,
            'dizzy': ps.skip_turn,
            'skip_turn': ps.skip_turn,
            '眩晕': ps.skip_turn,
        }
        if status in counts:
            return int(counts.get(status, 0))
        # Round 15 / batch 3: the union attribute table also covers statuses the
        # hardcoded table above never knew (``attack_only`` / ``vulnerable`` /
        # ``装备保护`` ...), so data expressions read what the status family wrote.
        attr = self._status_attr_field(status)
        if attr and hasattr(ps, attr):
            return max(0, int(getattr(ps, attr, 0) or 0))
        # 状态自己声明的层数键（``stack_keys``）：同一个状态历史上写到过多个
        # 别名键时，读取按声明求和，增删归并到第一个键。
        definition = self._get_v2_status_def(status)
        if isinstance(definition, dict):
            stack_keys = definition.get('stack_keys')
            if isinstance(stack_keys, (list, tuple, set)):
                names = [str(key) for key in stack_keys if str(key or '')]
                if names:
                    return max(0, self._custom_status_value(target_id, *names))
        return int(getattr(ps, 'custom_statuses', {}).get(status, 0) or 0)

    def _status_application_blocked(self, target_id: int, status: str) -> bool:
        if not (0 <= target_id < len(self.players)):
            return True
        # 状态免疫只让状态暂时不起作用，不阻止状态被施加、叠层或按自身规则衰减。
        return False

    def _custom_status_definition(self, status):
        status = str(status or '').strip()
        if not status:
            return None
        # Round 107 / 批次 DE：17 条官方状态已内置（包内声明删除），先查内置表。
        builtin = official_statuses.engine_status_def(status)
        if isinstance(builtin, dict):
            return builtin
        v2_status = (getattr(self, 'v2_status_defs', {}) or {}).get(status)
        if isinstance(v2_status, dict):
            return v2_status
        try:
            from mod_loader import load_all_mods
            for mod in load_all_mods():
                for item in getattr(mod, 'custom_statuses', []) or []:
                    if not isinstance(item, dict):
                        continue
                    if status in (str(item.get('id', '')).strip(), str(item.get('name', '')).strip(),
                                  str(item.get('name_cn', '')).strip(), str(item.get('name_en', '')).strip()):
                        return item
        except Exception:
            return None
        return None

    def _status_keep_when_zero(self, status):
        definition = self._custom_status_definition(status)
        if not isinstance(definition, dict):
            return False
        return bool(definition.get('keep_when_zero') or definition.get('keep_at_zero') or definition.get('persist_at_zero'))

    def _normalize_status_value(self, ps, status):
        status = str(status or '').strip()
        if status in ('poison', '中毒'):
            ps.poison = max(0, int(ps.poison))
        elif status in ('burn', 'fire', '灼烧'):
            ps.fire = max(0, int(ps.fire))
        elif status in ('toxic', '淬毒'):
            ps.toxic = max(0, int(ps.toxic))
        elif status in ('dodge', '闪避'):
            ps.dodge = max(0, int(ps.dodge))
        elif status in ('equip_protection', 'equipment_protection', '装备摧毁保护', '装备保护'):
            ps.equipment_protection = max(0, int(ps.equipment_protection))
        elif self._status_alias_declaration(status):
            from gtn.rules.status_projection import status_alias_names
            declaration = self._status_alias_declaration(status)
            canonical, names = status_alias_names(declaration)
            custom = getattr(ps, 'custom_statuses', {}) or {}
            value = 0
            for key in names:
                try:
                    value += int(custom.get(key, 0) or 0)
                except Exception:
                    pass
            legacy = declaration.get('legacy') if isinstance(declaration.get('legacy'), dict) else {}
            active_flag = str(legacy.get('active') or '')
            hits_flag = str(legacy.get('hits') or '')
            if active_flag and getattr(ps, active_flag, False):
                limit = max(0, int(legacy.get('max', 2) or 0))
                hits = int(getattr(ps, hits_flag, 0) or 0) if hits_flag else 0
                value += max(0, limit - hits)
            for flag_key in ('active', 'hits'):
                flag = str(legacy.get(flag_key) or '')
                if flag:
                    setattr(ps, flag, False if flag_key == 'active' else 0)
            for key in names:
                if key != canonical:
                    custom.pop(key, None)
            if value > 0 and canonical:
                custom[canonical] = value
            elif canonical:
                custom.pop(canonical, None)
            ps.custom_statuses = custom
        elif status in ('sluggish', '迟缓'):
            ps.sluggish = max(0, int(ps.sluggish))
        elif status in ('overload', '超载'):
            ps.overload = max(0, int(ps.overload))
        elif status in ('foresight', '预知'):
            ps.foresight = max(0, int(ps.foresight))
        elif status in ('fracture', '破损'):
            ps.fracture = max(0, int(ps.fracture))
        elif status in ('stagnation', '滞留'):
            ps.stagnation = max(0, int(ps.stagnation))
        elif status in ('blind', '失明'):
            ps.blind = max(0, int(ps.blind))
        elif status in ('heal_block', '禁疗'):
            ps.heal_block = max(0, int(ps.heal_block))
        elif status in ('weakness', '虚弱'):
            ps.weakness = max(0, int(ps.weakness))
        elif status in ('bleed', '流血'):
            ps.bleed = max(0, int(ps.bleed))
        elif status in ('fragment', 'fragment_stacks', '碎片'):
            ps.fragment_stacks = max(0, int(ps.fragment_stacks))
        elif status in ('status_immune', 'immune', '状态免疫'):
            ps.custom_statuses = getattr(ps, 'custom_statuses', {})
            value = 1 if any(int(ps.custom_statuses.get(key, 0) or 0) > 0 for key in ('status_immune', 'immune', '状态免疫')) else 0
            for key in ('status_immune', 'immune', '状态免疫'):
                ps.custom_statuses.pop(key, None)
            if value > 0:
                ps.custom_statuses['status_immune'] = 1
        elif status:
            ps.custom_statuses = getattr(ps, 'custom_statuses', {})
            value = int(ps.custom_statuses.get(status, 0) or 0)
            if value <= 0 and not self._status_keep_when_zero(status):
                ps.custom_statuses.pop(status, None)
            else:
                ps.custom_statuses[status] = max(0, value)

    def _zone_size(self, target_id, zone):
        if target_id < 0:
            return sum(self._zone_size(pid, zone) for pid in range(len(self.players)))
        if not (0 <= target_id < len(self.players)):
            return 0
        ps = self.players[target_id]
        zone = str(zone or 'hand')
        if zone == 'equipment':
            return len(ps.equipment)
        if zone == 'deck':
            return len(ps.deck)
        if zone == 'discard':
            return len(ps.discard)
        if zone == 'exile':
            return len(ps.exile)
        return len(ps.hand)

    def _reset_turn_damage_counters(self):
        for ps in self.players:
            ps.turn_damage_taken = 0
            ps.turn_damage_dealt = 0

    def _save_last_turn_damage_snapshot(self, player_id: int):
        if 0 <= player_id < len(self.players):
            ps = self.players[player_id]
            ps.last_turn_damage_taken = int(getattr(ps, 'turn_damage_taken', 0) or 0)
            ps.last_turn_damage_dealt = int(getattr(ps, 'turn_damage_dealt', 0) or 0)

    def _save_turn_start_snapshot(self, player_id: int):
        if 0 <= player_id < len(self.players):
            player_snapshots.record_turn_start(self.players[player_id])

    def _save_match_start_snapshot(self, player_id: int):
        if 0 <= player_id < len(self.players):
            player = self.players[player_id]
            player.match_start_snapshot = player_snapshots.record_resources(player)
            self._ensure_garden_initial_deck_storage()
            self._store_initial_deck_snapshot(player_id, self._garden_snapshot_current_cards(player_id))

    def _store_initial_deck_snapshot(self, player_id: int, cards: list[dict]) -> None:
        snapshot = (
            compact_initial_deck_snapshot(cards)
            if self.compact_initial_decks_on_write
            else cards
        )
        self._garden_initial_decks[player_id] = snapshot

    def _ensure_garden_initial_deck_storage(self):
        player_count = len(self.players)
        decks = getattr(self, '_garden_initial_decks', None)
        if not isinstance(decks, list):
            decks = []
        while len(decks) < player_count:
            decks.append([])
        self._garden_initial_decks = decks[:player_count]

        reveals = getattr(self, '_garden_initial_deck_reveal', None)
        if not isinstance(reveals, list):
            reveals = []
        while len(reveals) < player_count:
            reveals.append(None)
        self._garden_initial_deck_reveal = reveals[:player_count]

    def _save_all_match_start_snapshots(self):
        for pid in range(len(self.players)):
            self._save_match_start_snapshot(pid)

    def compact_starting_deck_snapshots(self) -> None:
        self._garden_initial_decks = [
            compact_initial_deck_snapshot(cards) for cards in self._garden_initial_decks
        ]

    def _restore_turn_start_snapshot(self, player_id: int, extra_elixir_loss: int = 0,
                                     use_previous: bool = False):
        if 0 <= player_id < len(self.players):
            player_snapshots.restore_turn_start(
                self.players[player_id], extra_elixir_loss, use_previous=use_previous,
            )

    def _restore_match_start_snapshot(self, player_id: int, extra_elixir_loss: int = 0):
        if 0 <= player_id < len(self.players):
            player_snapshots.restore_match_start(self.players[player_id], extra_elixir_loss)

    def _apply_yucca_turn_start_heal(self, player_id: int, label: str = '丝兰') -> int:
        if not (0 <= player_id < len(self.players)):
            return 0
        ps = self.players[player_id]
        before = ps.health
        ps.heal(3)
        base_healed = max(0, ps.health - before)
        bonus_healed = 0
        if int(getattr(ps, 'last_turn_damage_dealt', 0) or 0) < 10:
            bonus_before = ps.health
            ps.heal(7)
            bonus_healed = max(0, ps.health - bonus_before)
        healed = base_healed + bonus_healed
        if healed <= 0:
            return 0
        if bonus_healed:
            self.log_msg(f"{label}效果：{self.pn(player_id)}+{base_healed}H，低伤害回合额外+{bonus_healed}H")
        else:
            self.log_msg(f"{label}效果：{self.pn(player_id)}+{base_healed}H")
        return healed

    def _card_requires_player_target(self, card: Optional[CardInstance]) -> bool:
        """Does playing *card* resolve a player target?

        The answer comes from the card's own data: guard and wide-strike cards
        never ask, ``self_only`` cards never ask, thorn attacks always do, and
        bloom/root cards ask when their play or equipment events use a target
        selector.
        """
        if card is None:
            return False
        flags = self._effective_card_flags(card)
        if 'wide_strike' in flags or getattr(card, 'card_type', '') == 'guard':
            return False
        if self._card_is_self_only(card):
            return False
        return bool(
            getattr(card, 'card_type', '') == 'thorn'
            or self._v2_play_requires_choice_target(card)
            or self._root_play_requires_owner_target(card)
        )

    def _forced_target_candidates(self) -> List[int]:
        """Players whose declared "everyone must target me" is still live.

        The declaration is written by the ``request(type:"forced_target")`` data step
        (the Light Bulb wording: "吸引全体仇恨") and cleared at the declaring
        player's next turn start.
        """
        candidates = []
        for target_id, target in enumerate(self.players):
            if not int((getattr(target, 'custom_vars', {}) or {}).get(FORCED_TARGET_KEY, 0) or 0):
                continue
            if int(getattr(target, 'health', 0) or 0) <= 0:
                continue
            if bool(getattr(target, 'untargetable', 0)) and not self._is_status_immune(target_id):
                continue
            candidates.append(target_id)
        return candidates

    def _forced_target_for_player(self, player_id: int) -> Optional[int]:
        if not (0 <= player_id < len(self.players)):
            return None
        candidates = self._forced_target_candidates()
        ps = self.players[player_id]
        signature = ','.join(str(pid) for pid in sorted(candidates))
        if not candidates:
            ps.custom_vars.pop('forced_target_id', None)
            ps.custom_vars.pop('forced_target_signature', None)
            return None
        stored_signature = str(ps.custom_vars.get('forced_target_signature', '') or '')
        try:
            stored_target = int(ps.custom_vars.get('forced_target_id', -1))
        except (TypeError, ValueError):
            stored_target = -1
        if stored_signature != signature or stored_target not in candidates:
            from gtn.rules.declared_card_effects import forced_random_target
            stored_target = forced_random_target(self, player_id, candidates)
            ps.custom_vars['forced_target_signature'] = signature
            ps.custom_vars['forced_target_id'] = stored_target
        return stored_target

    def _forced_target_for_card(self, player_id: int, card: Optional[CardInstance]) -> Optional[int]:
        if not self._card_requires_player_target(card):
            return None
        return self._forced_target_for_player(player_id)

    def _clear_forced_target_at_turn_start(self, player_id: int) -> None:
        if not (0 <= player_id < len(self.players)):
            return
        self.players[player_id].custom_vars.pop(FORCED_TARGET_KEY, None)

    def _request_forced_target_payload(self, player_id, card, params, log, choice, context):
        """``request(type:"forced_target")`` 的实现体（旧 ``declare_forced_target``）。

        Data step: make player-target cards aim at the declared player.

        The declaration lasts until the target player's next turn start; it is
        the Light Bulb mechanism ("直到自己下个回合开始，所有需要选择玩家目标的
        牌均强制指向此牌使用者").  The engine only resolves the declaration.
        """
        target_id = self._resolve_target(player_id, params.get('target', 'self'))
        if not self._valid_player_id(target_id):
            return
        self.players[target_id].custom_vars[FORCED_TARGET_KEY] = 1
        if log:
            self.log_msg(self._format_step_log(
                log,
                target=self.pn(target_id),
                source=self.pn(player_id),
            ))

    def _resume_turn_start_after_reality_draw(self, player_id: int):
        """发现选牌结束后，从抽牌后续节点继续，不能跳过回复和回合开始效果。"""
        if not settle_turn_start_after_draw(self, player_id, equipment_events=True):
            return
        # 与预知换牌共用回合开始后段；发现已经替代抽牌，不能再次消耗抽牌减免。
        self._resume_turn_start_after_foresight(player_id, {'draw_count': 0}, skip_draw=True)

    def _apply_forced_target_choice(self, player_id: int, card: Optional[CardInstance], choice):
        target_id = self._forced_target_for_card(player_id, card)
        if target_id is None:
            try:
                from gtn.rules.declared_card_effects import forced_choice_target
                target_id = forced_choice_target(
                    self,
                    player_id,
                    card,
                    self._choice_target_from_choice(choice, -1) if isinstance(choice, dict) else -1,
                )
            except Exception:
                target_id = None
        if target_id is None:
            return choice, None
        updated = dict(choice or {})
        updated['target_player'] = target_id
        updated['target_player_id'] = target_id
        updated['target_id'] = target_id
        return updated, target_id

    def _selected_player_targets_for_play(self, player_id: int, card: Optional[CardInstance], choice) -> List[int]:
        """Player targets this play selected, in resolution order."""
        flags = self._effective_card_flags(card)
        if 'wide_strike' in flags:
            return list(self._wide_strike_target_ids(player_id, card))
        if not self._card_requires_player_target(card):
            return []
        target_id = self._choice_target_from_choice(choice, -1)
        if target_id < 0 and getattr(card, 'card_type', '') == 'thorn' and len(self.players) == 2:
            # 操纵现实（事件20）：取消攻击牌默认指向对手（可指向自己）。
            target_id = 1 - player_id
        if 0 <= target_id < len(self.players):
            # 操纵现实（事件20）的重定向与记录已由 play_card 的攻击牌分支统一
            # 处理（此处曾有一份重复逻辑导致二次改向，2026-10-25 移除）。
            return [target_id]
        return []

    def _card_target_reaction_relation(self, actor_id: int, target_id: int, relation: str) -> bool:
        """Enemy / friendly / teammate filter declared by a targeted reaction."""
        relation = str(relation or 'any')
        if relation in ('any', 'all', 'both'):
            return self._valid_player_id(actor_id)
        if relation in ('self', 'owner'):
            return actor_id == target_id
        if relation in ('teammate', 'ally'):
            return self._same_timer_side(actor_id, target_id) and actor_id != target_id
        if relation in ('friendly', 'same_side'):
            return self._same_timer_side(actor_id, target_id)
        if relation == 'enemy':
            return self._opposite_timer_side(actor_id, target_id)
        return False

    def _trigger_card_target_reactions(self, player_id: int, card: Optional[CardInstance], choice=None) -> None:
        """Run the ``card_targeted`` reactions of equipment on every selected target.

        The engine owns the event ("this play selected that player") and the
        packs own the reaction body and its relation filter, so cards like the
        Vampire Fang keep working without the engine matching the card id.
        """
        if card is None:
            return
        for selected_id in self._selected_player_targets_for_play(player_id, card, choice):
            for owner_id, eq in list(self._iter_equipment_targeting_player(selected_id)):
                reaction_def = self._get_v2_event_def(eq.card_def, 'on_card_targeted')
                if not reaction_def:
                    if not self._has_card_event(eq.card_def, 'card_targeted'):
                        continue
                    reaction_def = {}
                relation = reaction_def.get('relation', 'any') if isinstance(reaction_def, dict) else 'any'
                if not self._card_target_reaction_relation(player_id, selected_id, relation):
                    continue
                self._run_card_event(owner_id, eq.card_instance, 'card_targeted', None, {
                    'source_id': player_id,
                    'target_id': selected_id,
                    'target_player_explicit': True,
                    'event_card': card,
                    'event_choice': dict(choice or {}) if isinstance(choice, dict) else {},
                })

    def _sewers_grow_clay_power(self, target_id: int, amount: int) -> None:
        # Clay grows by 1 Power for every 6 actual damage its owner takes while
        # it stays in hand, up to 18 Power gained this way.
        try:
            amount = int(amount or 0)
        except (TypeError, ValueError):
            amount = 0
        if amount <= 0 or not (0 <= target_id < len(self.players)):
            return
        for hand_card in list(getattr(self.players[target_id], 'hand', []) or []):
            if not self._card_has_mark(hand_card, 'sewers:clay'):
                continue
            vars_dict = hand_card.custom_vars if isinstance(hand_card.custom_vars, dict) else {}
            gained = max(0, int(vars_dict.get('sewers_clay_power_gained', 0) or 0))
            pending = max(0, int(vars_dict.get('sewers_clay_damage_progress', 0) or 0)) + amount
            steps = pending // 6
            if steps <= 0:
                vars_dict['sewers_clay_damage_progress'] = pending
                hand_card.custom_vars = vars_dict
                continue
            pending -= steps * 6
            applied = min(steps, max(0, 18 - gained))
            if applied > 0:
                apply_card_power_value(
                    hand_card,
                    max(0, int(getattr(hand_card, 'power_value', 0) or 0)) + applied,
                )
                vars_dict['sewers_clay_power_gained'] = gained + applied
            vars_dict['sewers_clay_damage_progress'] = pending
            hand_card.custom_vars = vars_dict

    def _sewers_is_confusion_card(self, card: Optional[CardInstance]) -> bool:
        if card is None:
            return False
        flags = {str(flag or '').lower() for flag in self._effective_card_flags(card)}
        return bool(flags.intersection({'confusion', 'sewers:confusion', 'tag_confusion', 'tag_sewers:confusion'}))

    def _sewers_confusion_disguise(self, responder_id: int, played_card) -> Optional[dict]:
        try:
            actual = played_card if isinstance(played_card, CardInstance) else CardInstance.from_dict(played_card)
        except Exception:
            return None
        if not self._sewers_is_confusion_card(actual):
            return None
        actual_damage = max(0, int(getattr(actual.card_def, 'damage', 0) or 0))
        actual_hits = max(1, int(getattr(actual.card_def, 'hits', 1) or 1))
        target_total = actual_damage * actual_hits
        allowed_ids = getattr(self, 'allowed_card_ids', None)
        candidates = []
        best_distance = None
        for def_id, card_def in CARD_DEFS.items():
            if def_id in (actual.def_id, ERROR_CARD_ID):
                continue
            if allowed_ids is not None and def_id not in allowed_ids:
                continue
            weight = max(0, int(getattr(card_def, 'count', 0) or 0))
            damage = max(0, int(getattr(card_def, 'damage', 0) or 0))
            hits = max(1, int(getattr(card_def, 'hits', 1) or 1))
            if getattr(card_def, 'card_type', '') != 'thorn' or weight <= 0 or damage <= 0:
                continue
            distance = abs(damage * hits - target_total)
            if best_distance is None or distance < best_distance:
                best_distance = distance
                candidates = [(def_id, weight)]
            elif distance == best_distance:
                candidates.append((def_id, weight))
        if not candidates:
            return None
        seed = f"sewers-confusion:{actual.instance_id}:{responder_id}:{self.round_num}:{','.join(d for d, _ in candidates)}"
        rng = random.Random(seed)
        total_weight = sum(weight for _, weight in candidates)
        pick = rng.uniform(0, total_weight)
        chosen_id = candidates[-1][0]
        running = 0.0
        for def_id, weight in candidates:
            running += weight
            if pick <= running:
                chosen_id = def_id
                break
        fake = CardInstance(chosen_id).to_dict()
        fake['instance_id'] = actual.instance_id
        fake['sewers_confusion_disguise'] = True
        return fake

    def _public_pending_response(self, for_player: int):
        pending = getattr(self, 'pending_response', None)
        if not isinstance(pending, dict):
            return pending
        try:
            source_id = int(pending.get('player_id', -1))
        except (TypeError, ValueError):
            source_id = -1
        counter_entries = pending.get('counter_cards') or []
        public = pending
        is_responder = for_player != source_id
        if counter_entries:
            responder_ids = set()
            has_explicit_responders = False
            for entry in counter_entries:
                if not isinstance(entry, dict):
                    continue
                try:
                    responder_id = int(entry.get('responder_id', -1))
                except (TypeError, ValueError):
                    continue
                if responder_id < 0:
                    continue
                has_explicit_responders = True
                responder_ids.add(responder_id)
            if has_explicit_responders:
                public = copy.deepcopy(pending)
                own_counter_entries = []
                for entry in counter_entries:
                    if not isinstance(entry, dict):
                        continue
                    try:
                        responder_id = int(entry.get('responder_id', -1))
                    except (TypeError, ValueError):
                        continue
                    if responder_id == for_player:
                        own_counter_entries.append(copy.deepcopy(entry))
                public['counter_cards'] = own_counter_entries
                public['responder_ids'] = sorted(responder_ids)
                public['viewer_can_respond'] = for_player in responder_ids
            is_responder = for_player in responder_ids
        if not is_responder:
            return public
        disguised = self._sewers_confusion_disguise(for_player, public.get('card') or {})
        if not disguised:
            return public
        if public is pending:
            public = copy.deepcopy(pending)
        public['card'] = disguised
        return public

    def build_sewers_confusion_damage_prediction(self, responder_id: int, played_card, counter_cards=None):
        return prediction.build_disguised_response_prediction(self, responder_id, played_card, counter_cards)

    def _record_achievement_damage_output(self, source_id, amount):
        try:
            amount = max(0, int(amount or 0))
        except (TypeError, ValueError):
            amount = 0
        if amount <= 0 or not isinstance(source_id, int) or not (0 <= source_id < len(self.players)):
            return
        source = self.players[source_id]
        source.achievement_total_damage_output = (
            max(0, int(getattr(source, 'achievement_total_damage_output', 0) or 0))
            + amount
        )

    def _record_damage(self, target_id, amount, source_id=None,
                       damage_type: str = '', damage_tag: str = ''):
        try:
            amount = int(amount)
        except Exception:
            amount = 0
        if amount <= 0:
            return
        self._sewers_grow_clay_power(target_id, amount)
        if 0 <= target_id < len(self.players):
            target = self.players[target_id]
            target.turn_damage_taken += amount
            target.total_damage_taken += amount
            if source_id == target_id and int(getattr(target, 'health', 0) or 0) <= 0:
                target.achievement_self_caused_death = True
        if isinstance(source_id, int) and 0 <= source_id < len(self.players):
            source = self.players[source_id]
            source.turn_damage_dealt += amount
            source.total_damage_dealt += amount
            self._record_achievement_damage_output(source_id, amount)
            source.achievement_max_single_damage_dealt = max(
                int(getattr(source, 'achievement_max_single_damage_dealt', 0) or 0),
                int(amount),
            )
        self._trigger_v2_damage_status_events(
            target_id, source_id, amount, damage_type=damage_type, damage_tag=damage_tag,
        )
        self._bio_after_damage_hit(target_id, amount)

    def _record_dodge_damage_prevented(self, target_id: int, amount: int):
        if not (0 <= target_id < len(self.players)):
            return
        try:
            prevented = max(0, int(amount or 0))
        except (TypeError, ValueError):
            prevented = 0
        if prevented <= 0:
            return
        ps = self.players[target_id]
        ps.achievement_dodge_damage_prevented = (
            max(0, int(getattr(ps, 'achievement_dodge_damage_prevented', 0) or 0))
            + prevented
        )

    def _estimate_avoided_attack_damage(self, amount: int, hits: int, attacker_id: int,
                                        source_card: Optional[CardInstance]) -> int:
        """Estimate outgoing damage for attacks stopped before the normal modifier pipeline."""
        try:
            damage = max(0, int(amount or 0))
        except (TypeError, ValueError):
            damage = 0
        if source_card is not None:
            try:
                power = clamp_card_power(getattr(source_card, 'power_value', 0) or 0)
            except Exception:
                power = 0
            # 设计 9.27：威力只加在第一段伤害（与 deal_attack_damage 口径一致）。
            damage = max(0, damage + (int(power) if power else 0))
        if 0 <= attacker_id < len(self.players):
            attacker = self.players[attacker_id]
            try:
                damage = int(math.ceil(
                    damage * float(getattr(attacker, 'damage_multiplier', 1.0) or 1.0)
                ))
            except (TypeError, ValueError):
                pass
            try:
                puppeteer_multiplier = float(
                    (getattr(attacker, 'custom_vars', {}) or {}).get(
                        'void_puppeteer_damage_multiplier',
                        1.0,
                    ) or 1.0
                )
            except (TypeError, ValueError):
                puppeteer_multiplier = 1.0
            if puppeteer_multiplier != 1.0:
                damage = int(math.ceil(damage * puppeteer_multiplier))
        damage = self._apply_corruption_multiplier_to_damage(damage, log=False)
        damage = self._apply_damage_dealt_equipment_multiplier(damage, attacker_id)
        if 0 <= attacker_id < len(self.players):
            attacker = self.players[attacker_id]
            if attacker.weakness > 0 and not self._is_status_immune(attacker_id) and damage > 0:
                # 设计 9.22：虚弱改为无论层数固定 -20%。
                reduction = 0.2
                damage = max(1, int(damage * (1.0 - reduction)))
        return max(0, int(damage or 0))

    def _get_v2_status_def(self, status_id: str) -> Optional[dict]:
        # 官方状态的行为（含两条回合回复的 events）来自内置表：包声明删掉也不会掉功能，
        # 第三方包想同名覆盖也不行——id 是官方的，只有一份权威定义。
        builtin = official_statuses.engine_status_def(status_id)
        if isinstance(builtin, dict):
            return builtin
        defs = getattr(self, 'v2_status_defs', {}) or {}
        status = defs.get(str(status_id or ''))
        return status if isinstance(status, dict) else None

    def _get_v2_status_event(self, status_id: str, event_name: str):
        status = self._get_v2_status_def(status_id)
        events = status.get('events') if isinstance(status, dict) else None
        if not isinstance(events, dict):
            return None
        return events.get(event_name)

    def _run_v2_status_event(self, player_id: int, status_id: str, event_name: str, extra: Optional[dict] = None):
        if not (0 <= player_id < len(self.players)):
            return None
        event_def = self._get_v2_status_event(status_id, event_name)
        if not event_def:
            return None
        extra = extra if isinstance(extra, dict) else {}
        # ``source_player`` / ``target_player`` 继续保持「状态拥有者」的旧口径：
        # Jungle 的回合回复事件用 ``{source}`` 指代自己，不能因为新增伤害事件
        # 就把这里改掉。攻击者/受击者/伤害量另放在 ``vars`` 与 ``source_id`` /
        # ``target_id`` 上，供后续把「受击时」类官方状态迁进声明使用。
        status_vars = {
            'status_id': status_id,
            'status_stack': self._get_status_count(player_id, status_id),
        }
        if 'source_player' in extra:
            status_vars['event_source_player'] = extra.get('source_player')
            source_id = extra.get('source_player')
            if isinstance(source_id, int) and 0 <= source_id < len(self.players):
                status_vars['event_source_name'] = self.pn(source_id)
        if 'target_player' in extra:
            status_vars['event_target_player'] = extra.get('target_player')
            target_id = extra.get('target_player')
            if isinstance(target_id, int) and 0 <= target_id < len(self.players):
                status_vars['event_target_name'] = self.pn(target_id)
        if 'amount' in extra:
            status_vars['damage_amount'] = extra.get('amount')
        context = {
            'source_player': player_id,
            'target_player': player_id,
            'source_id': extra.get('source_player', player_id),
            'target_id': extra.get('target_player', player_id),
            'damage_source': extra.get('source_player', player_id),
            'card': None,
            'room': getattr(self, 'room', None),
            'loadout': getattr(self, 'v2_loadout', None),
            'vars': status_vars,
            'last_damage': extra.get('amount', 0),
            'current_event': event_name,
            'current_action': extra,
        }
        # 设计 2026-09-29：v2 事件执行期间同步挂 _active_effect_context——
        # 事件步骤里落回引擎原子的条件/取值（if_else 等）此前读不到事件上下文
        # （伤害字段、current_equipment 等），装备事件的条件恒失败。
        prev_effect_context = getattr(self, '_active_effect_context', None)
        self._active_effect_context = context
        try:
            result = run_v2_event(self, context, event_def)
        finally:
            self._active_effect_context = prev_effect_context
        if isinstance(result, dict) and result.get('needs_v2_ui'):
            self._store_v2_ui_pause(result.get('v2_ui_pause') or {})
        return result

    def _trigger_v2_status_events_for_player(self, player_id: int, event_name: str, extra: Optional[dict] = None):
        if not (0 <= player_id < len(self.players)):
            return
        while True:
            claimed = False
            statuses = list((getattr(self.players[player_id], 'custom_statuses', {}) or {}).items())
            for status_id, value in statuses:
                try:
                    if int(value or 0) <= 0:
                        continue
                except Exception:
                    continue
                status_id = str(status_id)
                if not self._get_v2_status_event(status_id, event_name):
                    continue
                if bool(getattr(self, '_turn_boundary_active', False)):
                    key = (
                        'status_event',
                        str(event_name or ''),
                        int(getattr(self, 'current_player', -1)),
                        int(player_id),
                        status_id,
                    )
                    if not self._turn_boundary_claim(key):
                        continue
                self._run_v2_status_event(player_id, status_id, event_name, extra)
                claimed = True
                if getattr(self, 'game_over', False) or getattr(self, 'pending_v2_ui', None):
                    return
            if not bool(getattr(self, '_turn_boundary_active', False)) or not claimed:
                return

    def _trigger_v2_damage_status_events(self, target_id, source_id, amount,
                                         damage_type: str = '', damage_tag: str = ''):
        try:
            amount = int(amount)
        except Exception:
            amount = 0
        if amount <= 0:
            return
        extra = {
            'amount': amount,
            'source_player': source_id,
            'target_player': target_id,
            'damage_type': str(damage_type or ''),
            'damage_tag': str(damage_tag or ''),
        }
        if isinstance(target_id, int) and 0 <= target_id < len(self.players):
            self._trigger_v2_status_events_for_player(target_id, 'on_damage_taken', extra)
        if isinstance(source_id, int) and 0 <= source_id < len(self.players):
            self._trigger_v2_status_events_for_player(source_id, 'on_damage_dealt', extra)

    def _apply_declared_status_decay(self, player_id: int, timing: str):
        """按状态声明的 ``decay`` / ``decay_timing`` 结算衰减。

        约定：**先跑该时点的状态事件，再结算声明衰减**（与中毒「结算后减半」、
        霜冻「回合结束时减半」一致）。写法二选一：

        * ``"decay": {"timing": "turn_start"|"turn_end", "mode": "one"|"half"|"clear"}``
        * 编辑器已有的平铺写法 ``"decay_timing": "turn_start"``（等价 mode=one）

        ``decay.log`` 默认关闭；``"zero"`` 只在减到 0 时写「效果消失」，
        ``true`` 每次衰减都写一条战报。官方霜冻用 ``"zero"`` 保留旧文案。
        别名键（``frost`` / ``shield`` 这类）会归并到定义里的规范 id，
        避免同一个状态在 ``custom_statuses`` 里留两份层数。

        以前只有引擎里硬编码的那几条状态会衰减，自定义状态声明了也没人理。
        """
        if not (0 <= player_id < len(self.players)):
            return
        timing = str(timing or '').strip().lower()
        if timing not in ('turn_start', 'turn_end'):
            return
        ps = self.players[player_id]
        statuses = dict(getattr(ps, 'custom_statuses', {}) or {})
        for status_id, value in statuses.items():
            try:
                layers = int(value or 0)
            except (TypeError, ValueError):
                continue
            if layers <= 0:
                continue
            definition = self._get_v2_status_def(status_id)
            if not isinstance(definition, dict):
                continue
            raw_decay = definition.get('decay')
            if isinstance(raw_decay, dict):
                declared_timing = str(raw_decay.get('timing') or '').strip().lower()
                mode = str(raw_decay.get('mode') or 'one').strip().lower()
                log_mode = raw_decay.get('log', False)
                condition = raw_decay.get('condition', raw_decay.get('if'))
            else:
                declared_timing = str(definition.get('decay_timing') or '').strip().lower()
                mode = 'one'
                log_mode = definition.get('decay_log', False)
                condition = definition.get('decay_if')
            if declared_timing != timing:
                continue
            if condition:
                try:
                    condition_ctx = {
                        'source_player': player_id,
                        'target_player': player_id,
                        'source_id': player_id,
                        'target_id': player_id,
                        'vars': {
                            'status_id': status_id,
                            'status_stack': self._get_status_count(player_id, status_id),
                        },
                        'current_action': {},
                    }
                    if not check_v2_condition(self, condition_ctx, condition):
                        continue
                except Exception:
                    # 条件读不出来时按旧行为继续衰减（与步骤 gate 的约定一致）。
                    pass
            if mode in ('clear', 'remove_all'):
                new_value = 0
            elif mode in ('half', 'halve', 'half_down'):
                new_value = layers // 2
            else:
                new_value = max(0, layers - 1)
            if new_value == layers:
                continue
            canonical = str(definition.get('id') or status_id).strip() or status_id
            alias_keys = [
                key for key in statuses
                if key != canonical and self._same_status_definition(key, canonical)
            ]
            self._set_custom_status_value(player_id, canonical, new_value)
            for key in alias_keys:
                self._set_custom_status_value(player_id, key, 0)
            label = self._status_log_label(status_id) or status_id
            if new_value <= 0 and str(log_mode).strip().lower() == 'zero':
                self.log_msg(f"{self.pn(player_id)}的{label}效果消失")
            elif log_mode is True:
                self.log_msg(f"{self.pn(player_id)}的{label}减少{layers - new_value}层（{layers}→{new_value}）")

    def _same_status_definition(self, left: str, right: str) -> bool:
        """两个 ``custom_statuses`` 键是否指向同一条状态定义（含官方别名）。"""

        left_def = self._get_v2_status_def(left)
        right_def = self._get_v2_status_def(right)
        if isinstance(left_def, dict) and isinstance(right_def, dict):
            left_id = str(left_def.get('id') or left).strip()
            right_id = str(right_def.get('id') or right).strip()
            if left_id and right_id:
                return left_id == right_id
        return str(left) == str(right)

    @staticmethod
    def _positive_status_layers(value) -> bool:
        try:
            return int(value or 0) > 0
        except (TypeError, ValueError):
            return False

    def _canonical_status_entries(self, player_id: int):
        """``custom_statuses`` 去重后的 ``(规范 id, 有效层数)`` 列表。"""

        if not (0 <= player_id < len(self.players)):
            return []
        statuses = getattr(self.players[player_id], 'custom_statuses', {}) or {}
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

    def _status_definition_tags(self, status_id) -> List[str]:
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

    def _player_status_tag_entries(self, player_id: int, tag: str, status_id: str = ''):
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

    def _player_has_status_tag(self, player_id: int, tag: str, status_id: str = '') -> bool:
        return bool(self._player_status_tag_entries(player_id, tag, status_id=status_id))

    @staticmethod
    def _status_event_priority(event_def) -> int:
        if isinstance(event_def, dict):
            try:
                return int(event_def.get('priority') or 0)
            except (TypeError, ValueError):
                return 0
        return 0

    def _run_status_phase_context(self, player_id: int, phase: str,
                                  extra_vars: Optional[dict] = None,
                                  extra_action: Optional[dict] = None,
                                  card=None, dry_run: bool = False):
        """Run one shared-context status phase; return the mutable context.

        This is the numeric-hook counterpart of ``_trigger_v2_status_events_for_player``:
        the declaration reads and writes variables in the same ``context['vars']``
        (``heal_amount`` / ``damage_amount`` / ``cost_extra``), so events compose
        like atoms.  Events run by ``priority`` (default 0, lower first) and then
        by canonical status id for deterministic ordering.  Re-entering the same
        phase is blocked so a badly-authored event cannot recurse forever.
        """

        if not (0 <= player_id < len(self.players)):
            return None
        phase = str(phase or '').strip()
        if not phase:
            return None
        candidates = []
        for status_id, _layers in self._canonical_status_entries(player_id):
            event_def = self._get_v2_status_event(status_id, phase)
            if event_def:
                candidates.append((self._status_event_priority(event_def), status_id, event_def))
        if not candidates:
            return None
        active = getattr(self, '_active_status_phases', None)
        if not isinstance(active, set):
            active = set()
            self._active_status_phases = active
        if phase in active:
            return None
        active.add(phase)
        statuses_snapshot = None
        if dry_run:
            try:
                statuses_snapshot = copy.deepcopy(
                    getattr(self.players[player_id], 'custom_statuses', {}) or {}
                )
            except Exception:
                statuses_snapshot = None
        context = {
            'source_player': player_id,
            'target_player': player_id,
            'source_id': player_id,
            'target_id': player_id,
            'damage_source': player_id,
            'card': card,
            'room': getattr(self, 'room', None),
            'loadout': getattr(self, 'v2_loadout', None),
            'vars': {'player_id': player_id, **dict(extra_vars or {})},
            'last_damage': 0,
            'current_event': phase,
            'current_action': {'player_id': player_id, **dict(extra_action or {})},
        }
        try:
            for _priority, status_id, event_def in sorted(candidates, key=lambda item: (item[0], item[1])):
                context['vars']['status_id'] = status_id
                context['vars']['status_stack'] = self._get_status_count(player_id, status_id)
                result = run_v2_event(self, context, event_def)
                if isinstance(result, dict) and result.get('needs_v2_ui'):
                    self._store_v2_ui_pause(result.get('v2_ui_pause') or {})
                    break
                if getattr(self, 'game_over', False) or getattr(self, 'pending_v2_ui', None):
                    break
        finally:
            active.discard(phase)
            if dry_run and statuses_snapshot is not None:
                self.players[player_id].custom_statuses = statuses_snapshot
        return context

    def _run_declared_heal_modifiers(self, player_id: int, amount: int) -> int:
        """Run ``on_heal_pre`` status events and return the modified heal amount.

        Declarations read/write the shared ``heal_amount`` variable, e.g.::

            {"op": "add_var", "name": "heal_amount",
             "value": {"op": "status_stack", "status": "bio:extra_healing"}}

        This is the data-driven replacement for the old hardcoded extra-healing
        and shield-conversion lines in the Jurassic heal callback, and it runs at
        the same point: after ``heal_block`` and before the tooth redirect.
        """

        try:
            amount = max(0, int(amount or 0))
        except (TypeError, ValueError):
            amount = 0
        if amount <= 0:
            return amount
        context = self._run_status_phase_context(
            player_id, 'on_heal_pre',
            {'heal_amount': amount},
            {'amount': amount},
        )
        if context is None:
            return amount
        try:
            return max(0, int(context.get('vars', {}).get('heal_amount', amount) or 0))
        except (TypeError, ValueError):
            return amount

    def _run_declared_cost_modifiers(self, player_id: int, card, currency: str = 'e') -> int:
        """Run ``on_cost`` status events; return the signed extra cost."""

        currency = str(currency or 'e').strip().lower() or 'e'
        context = self._run_status_phase_context(
            player_id, 'on_cost',
            {'cost_extra': 0, 'currency': currency},
            {'currency': currency, 'card_id': getattr(card, 'def_id', '')},
            card=card,
        )
        if context is None:
            return 0
        try:
            return int(context.get('vars', {}).get('cost_extra', 0) or 0)
        except (TypeError, ValueError):
            return 0

    def _run_declared_damage_pre(self, target_id: int, damage: int,
                                 source_id: Optional[int] = None, source: str = '',
                                 damage_type: str = '', damage_tag: str = '') -> int:
        """Run ``on_damage_pre`` status events; return the modified damage.

        Hooked at the post-armor damage-shield point (``_apply_universal_damage_shields``),
        which is where the old hardcoded shield absorption lived.
        """

        try:
            damage = max(0, int(damage or 0))
        except (TypeError, ValueError):
            damage = 0
        if damage <= 0:
            return damage
        context = self._run_status_phase_context(
            target_id, 'on_damage_pre',
            {
                'damage_amount': damage,
                'damage_type': str(damage_type or ''),
                'damage_tag': str(damage_tag or ''),
                'source_label': str(source or ''),
            },
            {
                'amount': damage,
                'damage_type': str(damage_type or ''),
                'damage_tag': str(damage_tag or ''),
                'source_player': source_id,
            },
        )
        if context is None:
            return damage
        try:
            return max(0, int(context.get('vars', {}).get('damage_amount', damage) or 0))
        except (TypeError, ValueError):
            return damage

    def _run_declared_damage_roll(self, attacker_id: int, damage: int, source_card,
                                  crit_bonus_damage: int = 0,
                                  dry_run: bool = False):
        """Run ``on_damage_roll`` status events; return ``(damage, is_crit)``.

        This is the pre-armor / pre-dodge crit window (the old
        ``_hel_apply_lucky_crit_to_damage`` position).  The declaration reads
        ``damage_amount`` / ``crit_multiplier`` / ``crit_bonus_damage`` /
        ``force_crit`` / ``no_luck_crit``, consumes its own layers and writes
        ``is_crit`` (and optionally a new ``damage_amount``).  ``dry_run=True``
        runs the same declaration for the dodge prediction and rolls the
        status layers back afterwards.
        """

        try:
            damage = max(0, int(damage or 0))
        except (TypeError, ValueError):
            damage = 0
        if damage <= 0 or not (0 <= attacker_id < len(self.players)):
            return damage, False
        if source_card is None:
            return damage, False
        try:
            crit_bonus_damage = max(0, int(crit_bonus_damage or 0))
        except (TypeError, ValueError):
            crit_bonus_damage = 0
        context = self._run_status_phase_context(
            attacker_id, 'on_damage_roll',
            {
                'damage_amount': damage,
                'crit_multiplier': self._hel_crit_multiplier(attacker_id),
                'crit_bonus_damage': crit_bonus_damage,
                'force_crit': bool(getattr(source_card, '_hel_force_crit', False)),
                'no_luck_crit': bool(getattr(source_card, '_hel_no_luck_crit', False)),
            },
            {'amount': damage, 'card_id': getattr(source_card, 'def_id', '')},
            card=source_card, dry_run=dry_run,
        )
        if context is None:
            return damage, False
        is_crit = bool(context.get('vars', {}).get('is_crit'))
        if not is_crit:
            return damage, False
        try:
            return max(0, int(context.get('vars', {}).get('damage_amount', damage) or 0)), True
        except (TypeError, ValueError):
            return damage, True

    def _run_declared_card_enter_hand(self, player_id: int, card) -> bool:
        """Run ``on_card_added_to_hand`` status events; return "card left hand".

        The declaration receives ``is_counter_card`` and the entering card as
        ``current_card``; the old hardcoded ``_apply_unable_counter_to_entering_card``
        behaviour is expressed as ``move_card(zone:"discard")`` +
        ``status_op(remove)``.
        """

        if card is None or not (0 <= player_id < len(self.players)):
            return False
        context = self._run_status_phase_context(
            player_id, 'on_card_added_to_hand',
            {
                'is_counter_card': self._is_counter_card(card),
                'card_def_id': getattr(card, 'def_id', ''),
                'card_name': getattr(card, 'name_cn', '') or getattr(card, 'def_id', ''),
            },
            {'def_id': getattr(card, 'def_id', ''), 'target_player': player_id},
            card=card,
        )
        if context is None:
            return False
        return card not in self.players[player_id].hand

    def _declared_status_modifiers(self, player_id: int, key: str) -> int:
        """Sum passive ``modifiers[key]`` deltas from a player's statuses."""

        if not (0 <= player_id < len(self.players)):
            return 0
        if self._is_status_immune(player_id):
            return 0
        total = 0
        for status_id, layers in self._canonical_status_entries(player_id):
            definition = self._get_v2_status_def(status_id)
            if not isinstance(definition, dict):
                continue
            modifiers = definition.get('modifiers')
            spec = modifiers.get(key) if isinstance(modifiers, dict) else None
            if spec is None:
                continue
            total += self._declared_modifier_delta(spec, layers)
        return int(total)

    def _declared_modifier_delta(self, spec, layers: int) -> int:
        if isinstance(spec, bool):
            return 0
        if isinstance(spec, (int, float)):
            return int(spec)
        if not isinstance(spec, dict):
            return 0
        op = str(spec.get('op') or spec.get('type') or 'add').strip().lower()
        value = self._status_modifier_operand(
            spec.get('value', spec.get('amount', 0)), layers,
        )
        if op in ('add', '+', 'increase'):
            return int(value)
        if op in ('sub', '-', 'reduce', 'subtract'):
            return -int(value)
        return int(value)

    def _status_modifier_operand(self, raw, layers: int) -> int:
        if isinstance(raw, bool):
            return 0
        if isinstance(raw, (int, float)):
            return int(raw)
        if not isinstance(raw, dict):
            return 0
        op = str(raw.get('op') or raw.get('ref') or raw.get('type') or '').strip().lower()
        if op in ('stack', 'status_stack', 'layers', 'status_layers'):
            return int(layers)
        if op in ('const', 'literal'):
            try:
                return int(raw.get('value', 0) or 0)
            except (TypeError, ValueError):
                return 0
        if op in ('add', 'sub', 'mul', 'min', 'max'):
            values = raw.get('values')
            if values is None:
                values = [raw.get('a', 0), raw.get('b', 0)]
            nums = [self._status_modifier_operand(value, layers) for value in values]
            if op == 'add':
                return sum(nums)
            if op == 'sub':
                return nums[0] - sum(nums[1:]) if nums else 0
            if op == 'mul':
                out = 1
                for num in nums:
                    out *= num
                return out
            if op == 'min':
                return min(nums) if nums else 0
            return max(nums) if nums else 0
        return 0

    def _effective_armor(self, target_id: int) -> int:
        """Base armor plus declared passive status modifiers (Fragile / Root)."""

        if not (0 <= target_id < len(self.players)):
            return 0
        base = int(getattr(self.players[target_id], 'armor', 0) or 0)
        return base + self._declared_status_modifiers(target_id, 'armor')

    def _v2_hooks_for(self, hook_name: str) -> List[dict]:
        # 同义钩子名分组（Round 57 / 批次 AU）：组内任意名字注册，组内任意名字触发。
        groups = (
            ("after_play_card", "on_card_play"),
            ("after_damage", "on_damage", "on_damage_taken", "on_damage_dealt"),
            ("on_status_added", "status_added"),
            ("turn_start", "on_turn_start"),
            ("turn_end", "on_turn_end"),
            ("on_game_start", "on_match_start"),
        )
        # Round 57 / 批次 AU：同义钩子名共用同一批监听器——``on_card_play`` 就是
        # ``after_play_card``、``on_damage`` 就是 ``after_damage``、
        # ``status_added`` 就是 ``on_status_added``。写哪个名字都能被触发，
        # 不再需要各写一套触发点。
        wanted = {hook_name}
        for group in groups:
            if hook_name in group:
                wanted.update(group)
        hooks = [
            hook for hook in (getattr(self, 'v2_event_hooks', []) or [])
            if isinstance(hook, dict) and hook.get('hook') in wanted
        ]
        return sorted(hooks, key=lambda hook: (
            int(hook.get('priority', 0) if isinstance(hook.get('priority', 0), int) else 0),
            str(hook.get('_mod_id', '')),
        ))

    def _v2_hook_filter_matches(self, hook: dict, context: dict) -> bool:
        flt = hook.get('filter')
        if not isinstance(flt, dict) or not flt:
            return True
        action = context.get('current_action') if isinstance(context.get('current_action'), dict) else {}
        card = context.get('card')
        for key, expected in flt.items():
            if key == 'damage_tag':
                expected_tag = str(expected)
                damage_tags = action.get('damage_tags')
                if not isinstance(damage_tags, list):
                    damage_tags = [action.get('damage_tag')]
                if expected_tag not in [str(tag) for tag in damage_tags if tag is not None]:
                    return False
            elif key in ('damage_kind', 'kind'):
                if str(action.get('damage_kind') or '') != str(expected):
                    return False
            elif key == 'card_type':
                if not card or str(getattr(card, 'card_type', '')) != str(expected):
                    return False
            elif key in ('card_tag', 'tag'):
                if str(expected) not in self._effective_card_flags(card):
                    return False
            elif key == 'card_id':
                if not card or str(getattr(card, 'def_id', '')) != str(expected):
                    return False
            elif key in ('source', 'source_player'):
                if str(context.get('source_player')) != str(expected):
                    return False
            elif key in ('target', 'target_player'):
                if str(context.get('target_player')) != str(expected):
                    return False
        return True

    def _v2_card_hook_context(self, hook_name: str, player_id: int, card: CardInstance,
                              choice: Optional[dict] = None) -> dict:
        target_id = -1
        target_explicit = False
        if isinstance(choice, dict):
            for key in ('target_player', 'target_player_id', 'target_id'):
                if key in choice:
                    try:
                        target_id = int(choice.get(key))
                        target_explicit = True
                        break
                    except Exception:
                        target_id = -1
        if not (0 <= target_id < len(self.players)):
            target_id = 1 - player_id if len(self.players) == 2 else -1
        if not (0 <= target_id < len(self.players)):
            target_id = -1
        return {
            'source_player': player_id,
            'target_player': target_id,
            'target_player_explicit': target_explicit,
            'card': card,
            'room': getattr(self, 'room', None),
            'loadout': getattr(self, 'v2_loadout', None),
            'vars': {
                'card_id': getattr(card, 'def_id', ''),
                'card_type': getattr(card, 'card_type', ''),
                'choice': choice or {},
            },
            'last_damage': 0,
            'current_event': hook_name,
            'current_action': {
                'card_id': getattr(card, 'def_id', ''),
                'card_type': getattr(card, 'card_type', ''),
                'choice': choice or {},
            },
        }

    def _run_v2_play_hook(self, hook_name: str, player_id: int, card: CardInstance,
                          choice: Optional[dict] = None):
        if not getattr(self, 'v2_event_hooks', None):
            return None
        context = self._v2_card_hook_context(hook_name, player_id, card, choice)
        return self._run_v2_event_hooks(hook_name, context, None)

    def _defer_v2_before_play_until_choice(self, card: CardInstance, choice: Optional[dict] = None) -> bool:
        try:
            return bool(self._card_needs_choice(card) and not self._choice_satisfies_request(card, choice))
        except Exception:
            return False

    def _v2_active_damage_card(self):
        card = getattr(self, '_active_v2_card', None)
        if isinstance(card, CardInstance):
            return card
        context = getattr(self, '_active_effect_context', None)
        if isinstance(context, dict):
            for key in ('event_card', 'used_card', 'trigger_card', 'card'):
                value = context.get(key)
                if isinstance(value, CardInstance):
                    return value
        return None

    def _v2_damage_tags(self, damage_kind: str, damage_tag: str, source: str = '',
                        damage_type: str = DAMAGE_TYPE_PHYSICAL) -> List[str]:
        tags = []
        type_tag = damage_type_tag(damage_type)
        for value in (type_tag, damage_tag, damage_kind):
            text = str(value or '').strip()
            if text and text not in tags:
                tags.append(text)
        source_text = str(source or '')
        source_map = {
            'fire': 'gtn:fire',
            'burn': 'gtn:fire',
            'poison': 'gtn:poison',
            'battery': 'gtn:battery',
        }
        if '灼' in source_text:
            source_map['source'] = 'gtn:fire'
        elif '毒' in source_text:
            source_map['source'] = 'gtn:poison'
        elif '电池' in source_text or '電池' in source_text:
            source_map['source'] = 'gtn:battery'
        for tag in source_map.values():
            if tag not in tags:
                tags.append(tag)
        return tags

    def _v2_damage_context(self, target_id: int, amount: int, source_id=None, *,
                           damage_kind: str = 'attack', damage_tag: str = 'gtn:physical',
                           source: str = '', is_battery: bool = False, is_precision: bool = False,
                           card: Optional[CardInstance] = None, damage_type: Optional[str] = None) -> dict:
        if card is None:
            card = self._v2_active_damage_card()
        source_player = source_id if isinstance(source_id, int) and 0 <= source_id < len(self.players) else target_id
        resolved_damage_type = infer_damage_type(source, damage_kind, damage_tag, damage_type)
        tags = self._v2_damage_tags(damage_kind, damage_tag, source, resolved_damage_type)
        primary_tag = str(damage_tag or '').strip() or (tags[0] if tags else '')
        return {
            'source_player': source_player,
            'target_player': target_id,
            'card': card,
            'room': getattr(self, 'room', None),
            'loadout': getattr(self, 'v2_loadout', None),
            'vars': {
                'amount': amount,
                'original_amount': amount,
                'damage_kind': damage_kind,
                'damage_type': resolved_damage_type,
                'damage_tag': primary_tag,
                'damage_tags': tags,
                'source': source,
                'is_battery': bool(is_battery),
                'is_precision': bool(is_precision),
            },
            'last_damage': 0,
            'current_event': 'damage',
            'current_action': {
                'amount': amount,
                'original_amount': amount,
                'damage_kind': damage_kind,
                'damage_type': resolved_damage_type,
                'damage_tag': primary_tag,
                'damage_tags': tags,
                'source': source,
                'is_battery': bool(is_battery),
                'is_precision': bool(is_precision),
            },
        }

    def _coerce_v2_damage_value(self, value, fallback: int) -> int:
        try:
            return max(0, int(math.floor(float(value))))
        except Exception:
            try:
                return max(0, int(fallback))
            except Exception:
                return 0

    def _run_v2_damage_modifiers(
        self, context: dict, amount: int, *, resume_at_modify_damage: bool = False,
    ) -> int:
        action = context.get('current_action', {}) if isinstance(context, dict) else {}
        vars_dict = context.get('vars', {}) if isinstance(context, dict) else {}
        damage_type = action.get('damage_type') or vars_dict.get('damage_type')
        if infer_damage_type(damage_type=damage_type) == DAMAGE_TYPE_MAGIC:
            return max(0, int(amount or 0))
        if not getattr(self, 'v2_event_hooks', None):
            return max(0, int(amount or 0))
        context.setdefault('vars', {})
        context.setdefault('current_action', {})
        hook_names = ('modify_damage',) if resume_at_modify_damage else ('before_damage', 'modify_damage')
        for hook_name in hook_names:
            context['current_event'] = hook_name
            context['vars']['amount'] = amount
            context['vars']['event_value'] = amount
            context['current_action']['amount'] = amount
            value = self._run_v2_event_hooks(hook_name, context, amount)
            amount = self._coerce_v2_damage_value(value, amount)
            if getattr(self, 'pending_v2_ui', None):
                break
        return max(0, int(amount or 0))

    def _run_v2_after_damage_hooks(self, context: dict, dealt: int) -> None:
        if not getattr(self, 'v2_event_hooks', None):
            return
        context.setdefault('vars', {})
        context.setdefault('current_action', {})
        context['last_damage'] = dealt
        context['vars']['dealt'] = dealt
        context['vars']['actual_damage'] = dealt
        context['vars']['event_value'] = dealt
        context['current_action']['dealt'] = dealt
        context['current_action']['actual_damage'] = dealt
        context['current_event'] = 'after_damage'
        self._run_v2_event_hooks('after_damage', context, dealt)

    def _run_v2_event_hooks(self, hook_name: str, context: Optional[dict] = None, event_value=None):
        hooks = self._v2_hooks_for(hook_name)
        if not hooks:
            return event_value
        ctx = dict(context or {})
        ctx.setdefault('source_player', 0)
        ctx.setdefault('target_player', None)
        ctx.setdefault('card', None)
        ctx.setdefault('room', getattr(self, 'room', None))
        ctx.setdefault('loadout', getattr(self, 'v2_loadout', None))
        ctx.setdefault('vars', {})
        ctx.setdefault('last_damage', 0)
        ctx.setdefault('current_event', hook_name)
        ctx.setdefault('current_action', {})
        if event_value is not None:
            ctx['event_value'] = event_value
            ctx.setdefault('vars', {})['event_value'] = event_value
        for hook in hooks:
            if not self._v2_hook_filter_matches(hook, ctx):
                continue
            steps = hook.get('steps', [])
            if not isinstance(steps, list):
                continue
            ctx['current_hook'] = hook
            result = run_v2_event(self, ctx, {'steps': steps})
            if isinstance(result, dict) and result.get('needs_v2_ui'):
                self._log_mod_runtime_error(
                    'v2_event_hook',
                    RuntimeError('event_hooks cannot request UI; use card/status/opening_event events instead'),
                    ctx.get('source_player'),
                    ctx.get('card'),
                )
                break
            if getattr(self, 'game_over', False):
                break
        return ctx.get('event_value', event_value)

    def _fire_window_open_hook(self, hook_name: str, player_id, target_id=None, card=None,
                               **window_vars) -> None:
        """Round 68 / 批次 BF：``on_choice_window`` / ``on_response_window``。

        在**选择/响应窗口建立之前**派发，模组能观察"要给谁开窗口、开哪种窗口"。
        事件钩子不允许自己开窗口（会把外层窗口挤掉）：发现钩子新建了
        ``pending_choice`` / ``pending_response`` / ``pending_v2_ui`` 就按模组运行
        错误上报并还原成调用前的状态。
        """
        if not getattr(self, 'v2_event_hooks', None):
            return
        depth = int(getattr(self, '_window_open_hook_depth', 0))
        if depth >= 2:
            return
        guarded = ('pending_choice', 'pending_response', 'pending_v2_ui')
        before = {attr: getattr(self, attr, None) for attr in guarded}
        context = {
            'source_player': player_id,
            'target_player': player_id if target_id is None else target_id,
            'card': card,
            'vars': dict(window_vars),
            'current_action': dict(window_vars),
        }
        self._window_open_hook_depth = depth + 1
        try:
            self._run_v2_event_hooks(hook_name, context, None)
        finally:
            self._window_open_hook_depth = depth
        for attr in guarded:
            current = getattr(self, attr, None)
            if current and current is not before[attr]:
                self._log_mod_runtime_error(
                    'v2_event_hook',
                    RuntimeError(f'{hook_name} 不能自己开选择/响应窗口'),
                    player_id,
                    card,
                )
                setattr(self, attr, before[attr])

    def _draw_cards_with_v2_hooks(self, player_id: int, count: int, reason: str = ''):
        if not (0 <= player_id < len(self.players)):
            return []
        context = {
            'source_player': player_id,
            'target_player': player_id,
            'vars': {'count': count, 'reason': reason},
            'current_action': {'count': count, 'reason': reason},
        }
        next_count = self._run_v2_event_hooks('before_draw', context, count)
        try:
            next_count = max(0, int(next_count))
        except Exception:
            next_count = max(0, int(count or 0))
        if getattr(self, 'pending_v2_ui', None):
            return []
        drawn = self.players[player_id].draw_cards(next_count)
        context['vars']['drawn'] = len(drawn)
        context['current_action']['drawn'] = len(drawn)
        self._run_v2_event_hooks('after_draw', context, len(drawn))
        return drawn

    def _set_equipment_property_value(self, player_id, current_card, params, value):
        eq = self._resolve_equipment_ref(player_id, params.get('equipment', {'ref': 'current_equipment'}), current_card)
        if eq is None:
            return None
        prop = str(params.get('property', 'turns_equipped'))
        if prop in ('turns_equipped', 'equip_turns', 'equipped_turns'):
            eq.turns_equipped = max(0, int(value))
        elif prop in ('effect_target', 'target_player'):
            target_id = int(value)
            if 0 <= target_id < len(self.players):
                eq.effect_target = target_id
        elif prop in ('corruption_active', 'is_corruption_active'):
            eq.corruption_active = bool(int(value))
        else:
            eq.custom_vars = getattr(eq, 'custom_vars', {}) or {}
            eq.custom_vars[prop] = int(value)
        return eq

    def _get_player_property_value(self, target_id, prop, *, include_suppressed=False):
        if target_id < 0:
            return sum(
                self._get_player_property_value(pid, prop, include_suppressed=include_suppressed)
                for pid in range(len(self.players))
            )
        if not (0 <= target_id < len(self.players)):
            return 0
        ps = self.players[target_id]
        prop = str(prop or '')
        if prop == 'health':
            return int(ps.health)
        if prop == 'max_health':
            return int(ps.max_health)
        if prop in ('elixir', 'energy'):
            return int(ps.elixir)
        if prop in ('max_elixir', 'max_energy'):
            return int(ps.max_elixir)
        if prop == 'magic':
            return int(ps.magic)
        if prop == 'max_magic':
            return int(ps.max_magic)
        if prop == 'armor':
            return int(ps.armor)
        if prop == 'invincible':
            return 1 if bool(ps.invincible) else 0
        if prop in stat_events.IMMUNITY_SUPPRESSED_COUNTS:
            if not include_suppressed and self._is_status_immune(target_id):
                return 0
            return int(getattr(ps, prop, 0))
        if prop in ('untargetable', 'bandage_active', 'sponge_active', 'shovel_active',
                    'negate_next_skill', 'nazar_active'):
            if not include_suppressed and self._is_status_immune(target_id):
                return 0
            return 1 if bool(getattr(ps, prop, False)) else 0
        if prop == 'skip_turn':
            if not include_suppressed and self._is_status_immune(target_id):
                return 0
            return int(getattr(ps, 'skip_turn', 0))
        if prop == 'base_max_health':
            return int(getattr(ps, 'base_max_health', 0))
        if prop == 'hand_size':
            return len(ps.hand)
        if prop == 'hand_limit':
            return ps.hand_limit()
        if prop in ('extra_hand_limit_bonus', 'hand_limit_bonus'):
            return int(getattr(ps, 'extra_hand_limit_bonus', 0))
        if prop == 'deck_remaining':
            return len(ps.deck)
        if prop == 'deck_count':
            return len(ps.deck)
        if prop == 'discard_size':
            return len(ps.discard)
        if prop == 'discard_count':
            return len(ps.discard)
        if prop == 'exile_size':
            return len(ps.exile)
        if prop == 'exile_count':
            return len(ps.exile)
        if prop == 'equip_count':
            return len(ps.equipment)
        if prop == 'equipment_count':
            return len(ps.equipment)
        if prop in ('turn_damage_taken', 'turn_damage_dealt', 'last_turn_damage_taken',
                    'last_turn_damage_dealt', 'total_damage_taken', 'total_damage_dealt'):
            return int(getattr(ps, prop, 0))
        # Round 69 / 批次 BH：**声明式自定义属性** —— 引擎不认识的属性名读玩家
        # ``custom_vars``（模组可自己定义计数器），写侧同一口径（见
        # ``_set_player_property_value``）。以前未知名字两边都静默无效。
        custom_vars = getattr(ps, 'custom_vars', None)
        if isinstance(custom_vars, dict) and prop:
            try:
                return int(self._scalar_value(custom_vars.get(prop, 0), 0) or 0)
            except (TypeError, ValueError):
                return 0
        return 0

    def _set_player_property_value(self, target_id, prop, value):
        if not (0 <= target_id < len(self.players)):
            return None
        ps = self.players[target_id]
        prop = str(prop or '')
        value = int(value)
        if prop == 'energy':
            prop = 'elixir'
        non_negative = {
            'health', 'max_health', 'elixir', 'energy', 'max_elixir', 'max_energy', 'magic', 'max_magic', 'armor', 'dodge',
            'poison', 'fire', 'toxic', 'equipment_protection',
            'attack_blocked', 'attack_only',
            'nazar_big_hits', 'extra_hand_limit_bonus', 'hand_limit_bonus',
            'sluggish', 'overload', 'foresight', 'fracture', 'stagnation', 'blind', 'heal_block', 'weakness', 'bleed',
            'skip_turn', 'base_max_health',
        }
        bool_props = {
            'invincible', 'untargetable', 'bandage_active', 'sponge_active', 'shovel_active',
            'negate_next_skill', 'nazar_active',
        }
        if prop in non_negative:
            if prop == 'hand_limit_bonus':
                prop = 'extra_hand_limit_bonus'
            if prop == 'max_energy':
                prop = 'max_elixir'
            setattr(ps, prop, max(0, value))
            if prop == 'max_health':
                ps.base_max_health = ps.max_health
                ps.health = min(ps.health, ps.max_health)
            elif prop == 'base_max_health':
                ps.max_health = ps.base_max_health
                ps.health = min(ps.health, ps.max_health)
            elif prop == 'max_elixir':
                ps.elixir = min(ps.elixir, ps.max_elixir)
            elif prop == 'max_magic':
                ps.magic = min(ps.magic, ps.max_magic)
        elif prop == 'hand_limit':
            golden = sum(
                1
                for e in ps.equipment
                if self._card_has_flag(getattr(e, 'card_instance', None), 'hand_limit_bonus')
                and getattr(e, 'effect_target', target_id) == target_id
            )
            ps.extra_hand_limit_bonus = max(0, value - HAND_LIMIT - golden)
        elif prop in bool_props:
            setattr(ps, prop, bool(value))
        else:
            # Round 69 / 批次 BH：未知属性名写进 ``custom_vars``（与装备属性族
            # 同一口径），配合 ``_get_player_property_value`` 的读侧回落，
            # 模组就能用 ``player_prop_change`` 维护自己的计数器。
            ps.custom_vars = getattr(ps, 'custom_vars', {}) or {}
            ps.custom_vars[str(prop)] = int(value)
        return ps

    def _match_card_selector(self, player_id, cards, selector, card=None):
        if not isinstance(selector, dict):
            return list(cards)
        st = selector.get('selector')
        if st == 'by_id':
            cid = selector.get('id')
            return [c for c in cards if c.def_id == cid]
        if st == 'by_type':
            ctype = selector.get('card_type')
            return [c for c in cards if c.card_type == ctype]
        if st == 'by_tag':
            tag = selector.get('tag')
            out = []
            for c in cards:
                inst_flags = getattr(c, 'instance_flags', set())
                base_flags = set(getattr(c.card_def, 'flags', set()) or [])
                if tag in inst_flags or tag in base_flags:
                    out.append(c)
            return out
        if st == 'all':
            return list(cards)
        if st == 'random':
            pool = list(cards)
            if not pool:
                return []
            n = max(1, int(self._eval_expr(player_id, selector.get('count', 1), card)))
            random.shuffle(pool)
            return pool[:min(n, len(pool))]
        return list(cards)

    ATTACK_HIT_WORK_COST = 4

    def __init__(self):
        self.players = [PlayerState(0), PlayerState(1)]
        self.current_player: int = 0
        self.first_player: int = 0
        self.round_num: int = 0
        # 操纵现实（2026-10-24）：全局事件集合与引擎级变量。
        self.reality_events: Set[int] = set()
        self.reality_vars: Dict[str, float] = {}
        self._reality_draft_copies: List[List[str]] = [[], []]
        self.phase: str = 'waiting'
        self._game_start_applied: bool = False
        # AI 入口自选血量（50-1000，仅 AI 一侧）：{player_id: hp}，
        # start_game 初始化血量时覆盖默认 100。空 dict = 全部默认。
        self.player_health_overrides: Dict[int, int] = {}
        self.log: List[str] = []
        # GB-387/392：日志重写代数（纯追加不变；压缩/并入 +1），增量下发依据。
        self._log_rewrite_generation: int = 0
        self.draft_pool: List[CardInstance] = []
        self.allowed_card_ids: Optional[Set[str]] = None
        self.available_builtin_setup_card_ids: Set[str] = set(self.BUILTIN_SETUP_CARD_IDS)
        self.draft_options: List[List[CardInstance]] = [[], []]
        self.draft_picks: List[List[str]] = [[], []]
        self.draft_rerolls: List[int] = [DRAFT_REROLLS, DRAFT_REROLLS]
        self.draft_round: int = 0
        self.draft_type_order: List[str] = []
        self.pending_response: Optional[dict] = None
        self.pending_choice: Optional[dict] = None
        self._pending_foresight: Optional[dict] = None
        self.pending_v2_ui: Optional[dict] = None
        self.v2_ui_components: Dict[str, dict] = {}
        self.v2_loadout = None
        self.v2_tag_defs: Dict[str, dict] = {}
        self.v2_status_defs: Dict[str, dict] = {}
        self.v2_opening_event_defs: Dict[str, dict] = {}
        self.v2_event_hooks: List[dict] = []
        self.halve_next_attack: bool = False
        self.game_over: bool = False
        self.winner: int = -1
        self._game_over_defer_depth: int = 0
        self._turn_boundary_serial: int = 0
        self._turn_boundary_id: int = 0
        self._turn_boundary_active: bool = False
        self._turn_boundary_processed_sources: set = set()
        self._turn_start_auto_settlement_player: Optional[int] = None
        self._timed_effect_serial: int = 0
        self.negated_card: bool = False
        self._yggdrasil_check: bool = True
        self._antennae_reveal: List[Optional[list]] = [None, None]
        self._garden_initial_decks: List[InitialDeckSnapshot] = [[], []]
        self._garden_initial_deck_reveal: List[Optional[dict]] = [None, None]
        self._garden_initial_deck_reveal_serial: int = 0

        self.opening_event_options: List[List[dict]] = [[], []]
        self.opening_event_picks: List[Optional[int]] = [None, None]
        self.opening_event_sub_choices: List[Optional[dict]] = [None, None]
        self.opening_event_magic_options: List[List[List[str]]] = [[[], [], []], [[], [], []]]
        # Per-player ready state: True when draft done AND sub-choice done (if any)
        self.player_ready: List[bool] = [False, False]
        self.player_draft_started: List[bool] = [False, False]
        # 新开局规则（调度）：初始手牌后可把任意手牌塞入抽牌堆、洗牌、
        # 抽取等量；mulligan_picks[player] 为 None 表示尚未提交。
        self.mulligan_enabled: bool = True
        self.mulligan_picks: List[Optional[List[int]]] = [None, None]
        self.player_names: List[str] = ['玩家1', '玩家2']
        self.debug_selector_log: bool = False
        self._last_damage_value: List[int] = [0, 0]
        self._last_positive_damage_hits: List[int] = [0, 0]
        self._incoming_damage_hint: List[int] = [0, 0]
        self.custom_vars: Dict[str, int] = {}
        self.team_custom_vars: Dict[str, Dict[str, int]] = {}
        self._last_created_card_instance_id: Optional[int] = None
        self.timed_effects: List[dict] = []
        self._init_mod_variables()
        self._bind_player_callbacks()

    def pn(self, pid: int) -> str:
        return self.player_names[pid] if 0 <= pid < len(self.player_names) else f'玩家{pid+1}'

    @staticmethod
    def _zone_log_label(zone: str) -> str:
        key = str(zone or '').strip().lower()
        return CARD_ZONE_LABELS_ZH.get(key, key or '区域')

    @staticmethod
    def _card_type_log_label(card_type: str) -> str:
        key = str(card_type or '').strip().lower()
        return CARD_TYPE_LABELS_ZH.get(key, f'{key}牌' if key else '牌')

    def _card_flag_log_label(self, flag: str) -> str:
        raw = str(flag or '').strip()
        normalized = normalize_card_flag(raw)
        if normalized in CARD_FLAG_LABELS_ZH:
            return CARD_FLAG_LABELS_ZH[normalized]
        local = normalized.split(':', 1)[-1]
        if local in CARD_FLAG_LABELS_ZH:
            return CARD_FLAG_LABELS_ZH[local]
        definitions = getattr(self, 'v2_tag_defs', {}) or {}
        definition = definitions.get(normalized) or definitions.get(raw)
        if isinstance(definition, dict):
            name_i18n = definition.get('name_i18n')
            if isinstance(name_i18n, dict) and name_i18n.get('zh'):
                return str(name_i18n['zh'])
            for key in ('name_cn', 'name_zh', 'name'):
                if definition.get(key):
                    return str(definition[key])
        return normalized or raw

    def _card_flag_log_text(self, flag: str) -> str:
        label = self._card_flag_log_label(flag)
        return label if label.endswith('标签') else f'{label}标签'

    def _status_log_label(self, status: str) -> str:
        """Chinese display name for a status id, used by data-step log templates."""
        raw = str(status or '')
        if not raw:
            return ''
        definition = self._get_v2_status_def(raw)
        if isinstance(definition, dict):
            name_i18n = definition.get('name_i18n')
            if isinstance(name_i18n, dict) and name_i18n.get('zh'):
                return str(name_i18n['zh'])
            for key in ('name_cn', 'name_zh', 'name'):
                if definition.get(key):
                    return str(definition[key])
        core = {
            'poison': '中毒',
            'fire': '灼烧',
            'toxic': '淬毒',
            'dodge': '闪避',
            'vulnerable': '易伤',
            'nazar': '邪眼',
            # 反馈：魔法邪眼走引擎路径时日志里原样显示 magic_nazar（运行时侧的
            # mod_runtime_v2._status_label 早已有映射，这里补齐引擎侧同一张表）。
            'magic_nazar': '魔法邪眼',
            'magicNazar': '魔法邪眼',
            '魔法邪眼': '魔法邪眼',
            'sluggish': '迟缓',
            'overload': '超载',
            'foresight': '预知',
            'fracture': '破损',
            'stagnation': '滞留',
            'blind': '失明',
            'heal_block': '禁疗',
            'attack_blocked': '禁攻',
            '禁攻': '禁攻',
            'attack_only': '仅攻击',
            '仅攻击': '仅攻击',
            'magic_blocked': '魔力封锁',
            '魔力封锁': '魔力封锁',
            'weakness': '虚弱',
            'bleed': '流血',
            'fragment': '碎片',
            'fragment_stacks': '碎片',
            'stunned': '眩晕',
            'dizzy': '眩晕',
            'skip_turn': '眩晕',
            'untargetable': '无法选中',
            '无法选中': '无法选中',
            'status_immune': '状态免疫',
            'immune': '状态免疫',
            '状态免疫': '状态免疫',
            'unable_counter': '无法反制',
            '无法反制': '无法反制',
            'blood_debt': '血债',
            '血债': '血债',
            'luck': '幸运',
            'blazing_fire': '烈火',
            'frost': '霜冻',
            'root_status': '树根',
            'unable_counter': '无法反制',
            'shield': '护盾',
            'shield_conversion': '护盾转化',
            'extra_healing': '额外回复',
            'debt': '负债',
        }
        return core.get(raw.split(':')[-1], raw)

    @staticmethod
    def _format_step_log(log, **fields):
        """Render a data-step ``log`` template such as "{target}获得{amount}层幸运".

        Card data owns its wording, so converted effects can keep the exact
        battle-log text the engine used to print from bespoke atoms.  Unknown
        placeholders are left untouched and non-string values (for example the
        ``False`` used to suppress a log) pass through unchanged.
        """
        if not isinstance(log, str) or '{' not in log:
            return log
        def replace(match):
            key = match.group(1)
            if key in fields:
                return str(fields[key])
            return match.group(0)
        try:
            return re.sub(r'\{([A-Za-z_][A-Za-z0-9_]*)\}', replace, log)
        except Exception:
            return log

    def _format_data_step_log(self, log, player_id, card, params, context):
        """把数据步骤的自定义 ``log`` 模板格式化成战报文本。

        占位符：``{target}``/``{source}``（玩家名，target 取步骤的 ``target``
        参数或当前上下文目标）、``{player}``（步骤执行者）、``{amount}``/``{count}``
        （步骤的数值参数）、``{card}``（当前牌名）。占位符缺料时保留原样，
        由 ``log_msg`` 的未解析占位符守卫兜底。
        """
        if not isinstance(log, str) or '{' not in log:
            return log
        fields = {}
        try:
            if isinstance(params, dict) and params.get('target') is not None:
                resolved = self._resolve_target(player_id, params.get('target'))
                if self._valid_player_id(resolved):
                    fields['target'] = self.pn(resolved)
        except Exception:
            pass
        if 'target' not in fields:
            active = context if isinstance(context, dict) else {}
            for key in ('target_id', 'target_player'):
                value = active.get(key)
                try:
                    value = int(value)
                except (TypeError, ValueError):
                    continue
                if self._valid_player_id(value):
                    fields['target'] = self.pn(value)
                    break
        if self._valid_player_id(player_id):
            fields.setdefault('source', self.pn(player_id))
            fields.setdefault('player', self.pn(player_id))
        try:
            target_id = None
            active = context if isinstance(context, dict) else {}
            raw_target = active.get('target_id', active.get('target_player'))
            target_id = int(raw_target) if raw_target is not None else None
        except (TypeError, ValueError):
            target_id = None
        if isinstance(params, dict):
            for key in ('amount', 'count'):
                value = params.get(key)
                if isinstance(value, (int, float)) and key not in fields:
                    fields[key] = value
        if card is not None:
            name = getattr(card, 'name_cn', '') or getattr(card, 'name_en', '')
            if name:
                fields.setdefault('card', name)
        rendered = self._format_step_log(log, **fields)
        # 客户端的卡名 chip 靠日志行里的 CARD marker 解析悬浮数据；
        # 数据步骤的自定义 log 原来不带 marker，卡名渲染成死文本。
        # 模板渲染后含当前牌名时，在牌名首次出现处注入 marker。
        if card is not None and rendered and '{' not in rendered:
            name = getattr(card, 'name_cn', '') or getattr(card, 'name_en', '') or ''
            marker = self._card_log_marker(card)
            if name and marker and name in rendered and '⁣CARD:' not in rendered:
                rendered = rendered.replace(name, f'{name}{marker}', 1)
        return rendered

    def log_msg(self, msg: str):
        before_len = len(self.log)
        text = self._normalize_log_text(str(msg))
        if not text:
            return
        text = self._guard_unresolved_log_placeholders(text)
        if not text:
            return
        if self._merge_log_text(text):
            self._bump_log_rewrite_generation(before_len)
            return
        if self._move_use_log_before_response_detail(text):
            self._bump_log_rewrite_generation(before_len)
            return
        self.log.append(text)
        if self._is_log_compaction_boundary(text):
            self._mark_log_visible()
            self._bump_log_rewrite_generation(before_len)
            return
        self._compact_recent_repeated_action_block()
        self._bump_log_rewrite_generation(before_len)

    def _bump_log_rewrite_generation(self, before_len: int):
        """GB-387/392：纯追加 = 行数恰 +1；并入既有行、块压缩或插入都会让
        行数偏离 +1——只要偏离就说明日志被重写，重写代数 +1。增量下发按
        （代数, 行数）判定，代数变化时整体重发，避免同位置内容替换被当成
        "无新行"（例：使用轻×3 → ×4 行数不变）。"""
        if len(self.log) != before_len + 1:
            self._log_rewrite_generation = int(getattr(self, '_log_rewrite_generation', 0)) + 1

    _UNRESOLVED_LOG_PLACEHOLDER_RE = re.compile(r'\{[A-Za-z_][A-Za-z0-9_]*\}')

    def _guard_unresolved_log_placeholders(self, text: str) -> str:
        """反馈 #150：模板占位符没被替换时，别把 ``{target}`` 原样播给玩家。

        记录一条模组运行时错误（管理员可见），并把未替换的占位符从战报里去掉，
        免得玩家看到「{target}将1张虚空加入手中」这种半截文案。
        """
        if not isinstance(text, str) or '{' not in text:
            return text
        if not self._UNRESOLVED_LOG_PLACEHOLDER_RE.search(text):
            return text
        try:
            record_mod_runtime_error(
                f'unresolved log placeholder: {text}',
                effect_type='log',
                room_phase=getattr(self, 'phase', ''),
            )
        except Exception:
            pass
        return self._UNRESOLVED_LOG_PLACEHOLDER_RE.sub('', text).strip()

    def _is_log_compaction_boundary(self, text: str) -> bool:
        return _battle_log.is_log_compaction_boundary(text)

    def _clear_hand_reveal_for_player(self, player_id: int):
        if hasattr(self, '_antennae_reveal') and 0 <= player_id < len(self._antennae_reveal):
            self._antennae_reveal[player_id] = None
        reveal_targets = getattr(self, '_antennae_reveal_targets', None)
        if reveal_targets is not None and 0 <= player_id < len(reveal_targets):
            reveal_targets[player_id] = None

    def _mark_log_visible(self):
        self._log_compaction_floor = len(self.log)

    def _can_merge_last_log(self) -> bool:
        return bool(self.log) and len(self.log) > int(getattr(self, '_log_compaction_floor', 0) or 0)

    def _is_response_detail_log(self, text: str) -> bool:
        return _battle_log.is_response_detail_log(self, text)

    def _move_use_log_before_response_detail(self, text: str) -> bool:
        return _battle_log.move_use_log_before_response_detail(self, text)

    def _normalize_log_text(self, text: str) -> str:
        return _battle_log.normalize_log_text(self, text)

    def _merge_log_text(self, text: str) -> bool:
        return _battle_log.merge_log_text(self, text)

    def _strip_card_log_markers(self, text: str) -> str:
        return _battle_log.strip_card_log_markers(text)

    def _clean_log_card_name(self, text: str) -> str:
        return self._strip_card_log_markers(text).strip()

    def _normalize_damage_log_text(self, text: str) -> str:
        return _damage_log.normalize_damage_log_text(
            text,
            parse_damage=self._parse_damage_taken_log,
            format_units=self._format_damage_units,
        )

    def _parse_damage_taken_log(self, text: str):
        return _damage_log.parse_damage_taken_log(
            text,
            format_parts=self._format_damage_parts,
            build_result=self._build_damage_parse_result,
        )

    def _build_damage_parse_result(self, before: str, hp_text: str, units):
        return _damage_log.build_damage_parse_result(before, hp_text, units)

    def _format_damage_parts(self, parts) -> str:
        return _damage_log.format_damage_parts(parts)

    def _format_damage_units(self, units) -> str:
        return _damage_log.format_damage_units(units, format_parts=self._format_damage_parts)

    def _compact_recent_repeated_action_block(self):
        return _battle_log.compact_recent_repeated_action_block(self)

    def _bind_player_callbacks(self):
        for ps in getattr(self, 'players', []):
            for attribute, handler in _PLAYER_CALLBACK_BINDINGS:
                setattr(ps, attribute, getattr(self, handler))

    def _release_prediction_player_callbacks(self):
        """Break default callback cycles after this private prediction copy is finished."""
        if type(self) is not GameEngine:
            return
        for player in self.players:
            if type(player) is not PlayerState:
                continue
            for attribute, handler in _PLAYER_CALLBACK_BINDINGS:
                callback = player.__dict__.get(attribute)
                if (type(callback) is MethodType and callback.__self__ is self
                        and callback.__func__ is getattr(GameEngine, handler)):
                    player.__dict__[attribute] = None

    def _release_prediction_copy_callbacks(self, clone: Optional['GameEngine']) -> None:
        if type(clone) is GameEngine and clone is not self:
            clone._release_prediction_player_callbacks()

    def _refresh_hand_limit_bonuses(self):
        from gtn.rules.card_declarations import card_has_flag, declared_card_value
        for ps in getattr(self, 'players', []):
            ps.extra_hand_limit_bonus = 0
            ps.external_zero_e_ignore_hand_limit = False
        for owner_id, owner_state in enumerate(getattr(self, 'players', []) or []):
            for eq in getattr(owner_state, 'equipment', []) or []:
                if not self._equipment_runtime_active(eq):
                    continue
                try:
                    target_id = int(getattr(eq, 'effect_target', owner_id))
                except Exception:
                    target_id = owner_id
                if target_id != owner_id and 0 <= target_id < len(self.players):
                    if card_has_flag(getattr(eq, 'card_instance', None), 'hand_limit_bonus'):
                        self.players[target_id].extra_hand_limit_bonus += 1
                    if card_has_flag(getattr(eq, 'card_instance', None), 'zero_e_ignore_hand_limit'):
                        self.players[target_id].external_zero_e_ignore_hand_limit = True
                if 0 <= target_id < len(self.players) and card_has_flag(getattr(eq, 'card_instance', None), 'hand_limit_penalty'):
                    # 反馈 #181：惩罚层数由牌面数据决定（布加迪是 -2），旧牌只有 flag 时仍按 1。
                    penalty = 1
                    try:
                        declared = declared_card_value(getattr(eq, 'card_instance', None), 'hand_limit_penalty', 1)
                        penalty = max(1, int(declared or 1))
                    except (TypeError, ValueError):
                        penalty = 1
                    self.players[target_id].extra_hand_limit_bonus -= penalty
        for ps in getattr(self, 'players', []):
            ps.enforce_hand_limit()

    def _handle_card_enter_hand(self, player_id: int, card: CardInstance):
        if not (0 <= player_id < len(getattr(self, 'players', []))):
            return
        if not card or card.def_id == ERROR_CARD_ID:
            return
        if getattr(self, '_ordered_all_exile', False):
            card.instance_flags.add('exile')
        ps = self.players[player_id]
        if getattr(self, 'v2_event_hooks', None):
            # Round 63 / 批次 BA：``on_card_enter_hand``——牌真正进入某人的手牌时触发一次
            # （``_handle_card_enter_hand`` 是所有"进手牌"的汇聚点：抽牌、造牌入手、
            # 偷牌、回手都走它）。``vars`` 带 card/def_id/owner，event_value = 卡定义 id。
            self._run_v2_event_hooks(
                'on_card_enter_hand',
                {
                    'source_player': player_id,
                    'target_player': player_id,
                    'vars': {'card': card, 'def_id': getattr(card, 'def_id', ''),
                             'owner': player_id},
                    'current_action': {'def_id': getattr(card, 'def_id', '')},
                },
                getattr(card, 'def_id', ''),
            )
        if self._card_has_flag(card, 'enter_hand_power_2'):
            apply_card_power_value(card, max(0, int(getattr(card, 'power_value', 0) or 0)) + 2)
        if self._run_declared_card_enter_hand(player_id, card):
            return
        # Copy: create exile copies when entering hand
        copy_count = getattr(card.card_def, 'copy_count', 0)
        if copy_count > 0 and 'multi_petal' in getattr(card, 'setup_modifiers', set()):
            copy_count += 1
        if copy_count > 0 and 'copy' in card.flags:
            added = 0
            for _ in range(copy_count):
                if not ps.can_add_to_hand():
                    break
                copy_card = CardInstance(def_id=card.def_id)
                copy_card.instance_flags.add('exile')
                # Remove copy tag from copies to prevent infinite loop
                copy_card.disabled_flags.add('copy')
                self._apply_setup_modifiers_to_card(player_id, copy_card)
                from gtn.rules.declared_card_effects import prepare_copy_card
                prepare_copy_card(self, player_id, card, copy_card)
                self._add_forced_copy_to_hand(
                    player_id,
                    copy_card,
                    trigger_enter_hand=False,
                )
                added += 1
            if added > 0:
                self.log_msg(f"{self.pn(player_id)}的{card.name_cn}因副本效果加入{added}张放逐复制")
        swift_before = int(getattr(card, 'swift_value', 0) or 0)
        if self._has_card_event(card.card_def, 'enter_hand'):
            self._run_card_event(player_id, card, 'enter_hand', None, {
                'source_id': player_id,
                'target_id': player_id,
                'zone': 'hand',
            })
        from gtn.rules.formal_logic_runtime import on_card_enter_hand as formal_logic_card_enter_hand
        formal_logic_card_enter_hand(self, player_id, card)

    def _ocean_spikeball_should_boost(self, player_id: int, card: Optional[CardInstance]) -> bool:
        return bool(
            card is not None
            and self._card_has_flag(card, 'spikeball_boost')
            and 0 <= player_id < len(self.players)
            and len(getattr(self.players[player_id], 'hand', []) or []) < 4
        )

    def _prepare_ocean_spikeball_for_play(self, player_id: int, card: Optional[CardInstance]) -> bool:
        if card is None or not self._card_has_flag(card, 'spikeball_boost'):
            return False
        clear_spikeball_play_flags(card)
        if not self._ocean_spikeball_should_boost(player_id, card):
            return False
        effective_flags = self._effective_card_flags(card)
        if 'precision' not in effective_flags:
            card.instance_flags.add('precision')
            card.instance_flags.add(SPIKEBALL_ADDED_PRECISION_FLAG)
        if 'wide_strike' not in effective_flags:
            card.instance_flags.add('wide_strike')
            card.instance_flags.add(SPIKEBALL_ADDED_WIDE_STRIKE_FLAG)
        card.instance_flags.add(SPIKEBALL_BOOSTED_FLAG)
        return True

    def _add_card_swift_stack(self, card: CardInstance, amount: int = 1):
        if not card or amount == 0:
            return
        current = int(getattr(card, 'swift_value', 0) or 0)
        value = max(0, min(18, current + int(amount)))
        setattr(card, 'swift_value', value)
        if value > 0:
            card.instance_flags.add('swift')
            card.disabled_flags.discard('swift')
        else:
            card.instance_flags.discard('swift')
            card.disabled_flags.add('swift')

    def _handle_draw_callback(self, player_id: int, card: CardInstance):
        """Called when a player draws a card. Triggers v2 after_draw event hooks."""
        if not (0 <= player_id < len(getattr(self, 'players', []))):
            return
        for hand_card in list(getattr(self.players[player_id], 'hand', []) or []):
            if self._card_has_flag(hand_card, 'grows_on_draw'):
                apply_card_power_value(hand_card, max(0, int(getattr(hand_card, 'power_value', 0) or 0)) + 1)
        self._run_v2_event_hooks('after_draw', {
            'source_player': player_id,
            'target_player': player_id,
            'vars': {'player_id': player_id, 'drawn_card': card.def_id if card else ''},
        })
        self._apply_electric_web_draw_damage(player_id, 1)

    def _coerce_mod_var_initial(self, value) -> int:
        try:
            return int(value)
        except (TypeError, ValueError):
            return 0

    def _team_var_keys(self) -> List[str]:
        if hasattr(self, 'teams'):
            return [str(i) for i in range(len(getattr(self, 'teams', [])))]
        return [str(i) for i in range(len(getattr(self, 'players', [])))]

    def _init_mod_variables(self):
        try:
            from mod_loader import get_active_mod_variables
            variables = get_active_mod_variables()
        except Exception:
            variables = []
        if not hasattr(self, 'custom_vars'):
            self.custom_vars = {}
        if not hasattr(self, 'team_custom_vars'):
            self.team_custom_vars = {}
        for variable in variables:
            name = str(variable.get('name') or variable.get('id') or '').strip()
            if not name:
                continue
            scope = variable.get('scope', 'player')
            initial = self._coerce_mod_var_initial(variable.get('initial', 0))
            if scope == 'global':
                self.custom_vars.setdefault(name, initial)
            elif scope == 'team':
                for key in self._team_var_keys():
                    self.team_custom_vars.setdefault(key, {}).setdefault(name, initial)
            else:
                for player in self.players:
                    player.custom_vars.setdefault(name, initial)

    _visible_card_dicts = visible_card_dicts

    def _card_is_sublime(self, card: Optional[CardInstance]) -> bool:
        if card is None:
            return False
        try:
            flags = getattr(card, 'flags', None)
            if type(card) is CardInstance and type(flags) is set:
                # CardInstance.flags has already normalized aliases and removed disabled flags.
                return not flags.isdisjoint(_SUBLIME_FLAGS)
            flags = normalize_card_flags(flags or ())
        except Exception:
            flags = normalize_card_flags(getattr(getattr(card, 'card_def', None), 'flags', None) or ())
        return not flags.isdisjoint(_SUBLIME_FLAGS)

    def _card_selectable_by_action(self, card: Optional[CardInstance]) -> bool:
        """Cards with Sublime can be played, but cannot be selected by other effects."""
        return card is not None and not self._card_is_sublime(card)

    def _card_visible_to_player(self, card: Optional[CardInstance], viewer_id: int, owner_id: Optional[int] = None) -> bool:
        if card is None:
            return False
        if owner_id is None:
            owner_id, _, _ = self._find_card_location(card)
        return owner_id == viewer_id or not self._card_is_sublime(card)

    def _redact_error_cards_from_payload(self, payload: dict) -> dict:
        if not isinstance(payload, dict):
            return payload
        for zone in ('hand', 'deck', 'discard', 'exile'):
            cards = payload.get(zone)
            if isinstance(cards, list):
                payload[zone] = [
                    c for c in cards
                    if not (isinstance(c, dict) and c.get('def_id') == ERROR_CARD_ID)
                ]
                payload[f'{zone}_count'] = len(payload[zone])
        return payload

    _public_pending_choice = public_pending_choice

    def get_public_state(self, for_player: int) -> dict:
        return project_duel_state(self, for_player)

    _public_mulligan_state = match_opening.public_mulligan_state

    def start_event_select_first(self):
        """Start event_select phase before draft. Called after matching."""
        seats = len(self.players)
        self.phase = 'event_select'
        self._reality_draft_copies = [[] for _ in range(seats)]
        self.draft_rerolls = [DRAFT_REROLLS] * seats
        self.player_ready = [False] * seats
        self.player_draft_started = [False] * seats
        match_opening.generate_opening_events(self)

    def start_draft_for_player(self, player_id: int):
        """Start this seat's draft once all opening events have been chosen."""
        if player_id < 0 or player_id >= len(self.players):
            return False
        if self.phase not in ('event_select', 'event_reveal', 'draft'):
            return False
        if self.player_draft_started[player_id]:
            return False
        if self.opening_event_picks[player_id] is None:
            return False
        if not all(pick is not None for pick in self.opening_event_picks):
            return False
        # Initialize draft pool and type order on first call
        if not self.draft_pool:
            self.draft_pool = build_draft_pool(self.allowed_card_ids)
            if not hasattr(self, 'team_of'):
                self.draft_pool = [
                    card for card in self.draft_pool
                    if 'team_limited' not in normalize_card_flags(getattr(card.card_def, 'flags', set()) or set())
                ]
            self.draft_type_order = []
            # 操纵现实：事件1/9/17/19 改写类型配额；事件11魔法权重翻倍。
            reality_ratio = reality_events.reality_adjusted_draft_ratio(
                DRAFT_RATIO, getattr(self, 'reality_events', None) or set(),
            )
            for card_type, count in reality_ratio.items():
                self.draft_type_order.extend([card_type] * count)
            random.shuffle(self.draft_type_order)
            self.reality_adjust_draft_weights(self.draft_pool)
        # Ensure draft_picks is initialized
        if not self.draft_picks[player_id]:
            self.draft_picks[player_id] = []
        self.player_draft_started[player_id] = True
        self.phase = 'draft'
        # Generate draft options for this player
        self._generate_draft_options_for_player(player_id)
        if getattr(self, 'v2_event_hooks', None):
            # Round 66 / 批次 BD：``on_draft_start``——某位玩家的抽选（draft）
            # 真正开始（事件已选好、牌池与选项已生成）后触发，每人一次。
            self._run_v2_event_hooks(
                'on_draft_start',
                {
                    'source_player': player_id,
                    'target_player': player_id,
                    'vars': {
                        'opening_event_id': str(self.opening_event_picks[player_id]),
                        'draft_target': self.draft_target_count(player_id),
                    },
                    'current_event': 'draft_start',
                    'current_action': {'phase': 'draft'},
                },
                None,
            )
        return True

    def _generate_draft_options_for_player(self, player_id: int):
        if player_id < 0 or player_id >= len(self.players):
            return
        if self.phase != 'draft' or not self.player_draft_started[player_id]:
            return
        if len(self.draft_picks[player_id]) >= self.draft_target_count(player_id):
            return
        if len(self.draft_type_order) <= len(self.draft_picks[player_id]):
            return
        draft_index = len(self.draft_picks[player_id])
        card_type = self.draft_type_order[draft_index]
        player_pool = self._draft_pool_for_player(player_id, card_type=card_type)
        unique_owned = self._draft_unique_def_ids_for_player(player_id)
        options = generate_draft_options(
            player_pool,
            card_type,
            3,
            forbidden_def_ids=unique_owned,
        )
        ensured = ensure_first_bloom_draft_includes_sewage(
            player_pool,
            options,
            card_type,
            self.draft_type_order[:draft_index],
        )
        self.draft_options[player_id] = [
            option for option in ensured if option.def_id not in unique_owned
        ]

    def _draft_pool_for_player(self, player_id: int, *, card_type: Optional[str] = None) -> List[CardInstance]:
        """Return the draft pool with the selected event's weights."""
        from gtn.rules.formal_logic_runtime import boosted_draft_pool

        return boosted_draft_pool(self, player_id, self.draft_pool, card_type=card_type)

    def _draft_unique_def_ids_for_player(self, player_id: int) -> Set[str]:
        if not (0 <= player_id < len(self.draft_picks)):
            return set()
        result = set()
        for def_id in self.draft_picks[player_id] or []:
            card_def = CARD_DEFS.get(def_id)
            if card_def is not None and 'unique' in normalize_card_flags(getattr(card_def, 'flags', set()) or set()):
                result.add(def_id)
        return result

    def _draft_unique_pick_is_duplicate(self, player_id: int, def_id: str) -> bool:
        card_def = CARD_DEFS.get(def_id)
        return bool(
            card_def is not None
            and 'unique' in normalize_card_flags(getattr(card_def, 'flags', set()) or set())
            and def_id in (self.draft_picks[player_id] or [])
        )

    def draft_pick(self, player_id: int, def_id: str) -> bool:
        return commit_draft_pick(
            self, player_id, def_id, regenerate_empty_options=True, record_reality_copy=True,
        ) is None

    def draft_reroll(self, player_id: int) -> bool:
        return commit_draft_reroll(self, player_id) is None

    def _reroll_draft_options(self, player_id: int) -> None:
        old_ids = [c.def_id for c in self.draft_options[player_id]]
        self.draft_rerolls[player_id] -= 1
        card_type = self.draft_type_order[len(self.draft_picks[player_id])]
        self.draft_options[player_id] = generate_draft_options(
            self._draft_pool_for_player(player_id, card_type=card_type),
            card_type,
            3,
            exclude_def_ids=old_ids,
            forbidden_def_ids=self._draft_unique_def_ids_for_player(player_id),
        )

    def _card_allowed(self, def_id: str) -> bool:
        return self.allowed_card_ids is None or def_id in self.allowed_card_ids

    def _builtin_setup_card_available(self, def_id: str) -> bool:
        available_ids = getattr(self, 'available_builtin_setup_card_ids', self.BUILTIN_SETUP_CARD_IDS)
        return def_id in CARD_DEFS and def_id in available_ids

    def select_opening_event(self, player_id: int, event_id: int | str) -> bool:
        return match_opening.select_opening_event(self, player_id, event_id)

    def reroll_opening_event(self, player_id: int) -> bool:
        return match_opening.reroll_opening_event(self, player_id)

    def both_events_selected(self) -> bool:
        return all(pick is not None for pick in self.opening_event_picks)

    def get_player_status(self, player_id: int) -> str:
        """Get per-player status: 'event_select', 'drafting', 'sub_choice', or 'ready'."""
        if self.player_ready[player_id]:
            return 'ready'
        if self.opening_event_picks[player_id] is None:
            return 'event_select'
        if not self.player_draft_started[player_id]:
            return 'event_reveal'
        if len(self.draft_picks[player_id]) < self.draft_target_count(player_id):
            return 'drafting'
        if self.needs_sub_choice(player_id):
            return 'sub_choice'
        # Draft done, no sub-choice needed
        self.player_ready[player_id] = True
        return 'ready'

    def draft_target_count(self, player_id: int) -> int:
        """Number of cards this player needs to draft before setup sub-choices."""
        type_order = list(getattr(self, 'draft_type_order', []) or [])
        if type_order:
            total = len(type_order)
        else:
            adjusted_ratio = reality_events.reality_adjusted_draft_ratio(
                DRAFT_RATIO,
                getattr(self, 'reality_events', None) or set(),
            )
            total = sum(max(0, int(count or 0)) for count in adjusted_ratio.values())
        try:
            event_id = self.opening_event_picks[player_id]
        except Exception:
            event_id = None
        if str(event_id) == '5':
            return max(0, total - 1)
        return total

    def opening_event_requires_sub_choice(self, player_id: int) -> bool:
        """Return whether the selected opening event has a post-draft choice."""
        event_id = self.opening_event_picks[player_id]
        if event_id is None:
            return False
        # Built-in events with post-draft setup choices.
        if str(event_id) in ('2', '3', '5', '8', '11'):
            return True
        # Check v2 events that need sub-choices
        resource = (getattr(self, 'v2_opening_event_defs', {}) or {}).get(str(event_id))
        if isinstance(resource, dict):
            events = resource.get('events', {})
            if isinstance(events, dict) and events.get('on_apply'):
                # Check if the v2 event has choose operations
                on_apply = events.get('on_apply', [])
                if isinstance(on_apply, list):
                    for step in on_apply:
                        # Round 29：取牌族合并成 choose_from_zone(zone=...)；
                        # Round 36：再并进 request 伞，这里按 op 名（不是 choice_type）
                        # 判断，所以跟着改读伞的 type。
                        if isinstance(step, dict) and (
                            (step.get('op') or step.get('type')) == 'request'
                            and self._request_kind_of(step) in ('zone', 'card')
                        ):
                            return True
        return False

    def needs_sub_choice(self, player_id: int) -> bool:
        """Check if the selected event still needs its post-draft choice."""
        if not self.opening_event_requires_sub_choice(player_id):
            return False
        return self.opening_event_sub_choices[player_id] is None

    def validate_pregame_ready(self) -> Tuple[bool, str, dict]:
        """Validate the server-owned draft state before a normal match starts."""
        player_count = len(self.players)
        details = {
            'phase': self.phase,
            'player_count': player_count,
            'event_picks': list(self.opening_event_picks),
            'draft_started': list(self.player_draft_started),
            'draft_counts': [len(picks) for picks in self.draft_picks],
            'draft_targets': [self.draft_target_count(i) for i in range(player_count)],
            'ready': list(self.player_ready),
            'sub_choice_complete': [choice is not None for choice in self.opening_event_sub_choices],
        }
        arrays = (
            self.opening_event_picks,
            self.opening_event_sub_choices,
            self.player_draft_started,
            self.player_ready,
            self.draft_picks,
        )
        if any(len(values) != player_count for values in arrays):
            return False, 'pregame_state_size_mismatch', details
        if self.phase not in ('event_select', 'event_reveal', 'draft'):
            return False, 'invalid_pregame_phase', details
        for player_id in range(player_count):
            event_id = self.opening_event_picks[player_id]
            if event_id is None:
                return False, f'opening_event_missing:{player_id}', details
            valid_event_ids = {
                str(option.get('id'))
                for option in (self.opening_event_options[player_id] or [])
                if isinstance(option, dict) and option.get('id') is not None
            }
            if str(event_id) not in valid_event_ids:
                return False, f'opening_event_not_offered:{player_id}', details
            if not self.player_draft_started[player_id]:
                return False, f'draft_not_started:{player_id}', details
            expected = self.draft_target_count(player_id)
            if len(self.draft_picks[player_id]) > expected:
                # 自愈：极端情况下（如断线恢复重放重复计入）选牌数可能超过目标。
                # 裁掉多余部分继续开局，而不是让整局永久卡在选牌（幽灵房根源之一）。
                del self.draft_picks[player_id][expected:]
                details['draft_counts'] = [len(picks) for picks in self.draft_picks]
            elif len(self.draft_picks[player_id]) != expected:
                return False, f'draft_count_invalid:{player_id}', details
            for def_id in self.draft_picks[player_id]:
                if def_id not in CARD_DEFS or not self._card_allowed(def_id):
                    return False, f'draft_card_invalid:{player_id}', details
            if len(self._draft_unique_def_ids_for_player(player_id)) != sum(
                1
                for def_id in self.draft_picks[player_id]
                if def_id in CARD_DEFS
                and 'unique' in normalize_card_flags(getattr(CARD_DEFS[def_id], 'flags', set()) or set())
            ):
                return False, f'draft_unique_duplicate:{player_id}', details
            if self.opening_event_requires_sub_choice(player_id):
                if self.opening_event_sub_choices[player_id] is None:
                    return False, f'sub_choice_missing:{player_id}', details
            if not self.player_ready[player_id]:
                return False, f'player_not_ready:{player_id}', details
        return True, '', details

    def start_game(
        self, *, skip_pregame_validation: bool = False, mulligan: bool = True,
        training_decks: Optional[Tuple[List[CardInstance], List[CardInstance]]] = None,
    ):
        if not match_opening.begin_match_setup(self, skip_pregame_validation=skip_pregame_validation, mulligan=mulligan):
            return False
        if training_decks is not None:
            # Training uses the player's ordered decks and skips opening choices.
            self.opening_event_picks = [None, None]
            self.opening_event_sub_choices = [None, None]
            self.first_player = 0
        else:
            pressure_player = match_opening.roll_opening_pressure_player(self)
            self.first_player = pressure_player if pressure_player is not None else random.randint(0, 1)
        self.current_player = self.first_player
        match_opening.initialize_match_players(self, training_decks=training_decks, apply_duel_deck_rules=True)
        match_opening.apply_duel_starting_health(self)
        match_opening.deal_opening_hands(self, apply_opening_events=training_decks is None)
        self.reality_game_start_setup()
        return match_opening.enter_mulligan_or_start(self)

    def _finish_game_start(self) -> bool:
        self._save_all_match_start_snapshots()
        self.round_num = 1
        self.log_msg(f"游戏开始！{self.pn(self.first_player)}先手。")
        self.log_msg(f"=== 第{self.round_num}回合 ===")
        self._apply_late_round_fire_pressure()
        match_opening.start_opening_turn(self)
        return True

    submit_mulligan = match_opening.submit_mulligan
    force_finish_mulligan = match_opening.force_finish_mulligan
    _resolve_mulligans = match_opening.resolve_mulligans

    def _draw_opening_swap_cards(self, player_id: int, count: int) -> List[CardInstance]:
        if not self._valid_player_id(player_id):
            return []
        return match_opening.draw_opening_cards(self.players[player_id], count)

    def _opening_event_enemy_targets(self, player_id: int):
        target_id = 1 - player_id
        return [target_id] if 0 <= target_id < len(self.players) else []

    def _replace_first_card_in_setup_zones(
        self,
        player_id: int,
        source_def_id: str,
        replacement: CardInstance,
        excluded_instance_ids=None,
    ) -> bool:
        """Replace one matching setup card after initial draw.

        Setup choices are made from the drafted deck list, but initial hands are
        drawn before setup effects are applied. Search both hand and deck so a
        chosen card still converts when it was drawn into the opening hand.
        """
        ps = self.players[player_id]
        excluded = set(excluded_instance_ids or ())
        for zone_name in ('hand', 'deck'):
            zone = getattr(ps, zone_name, None)
            if not isinstance(zone, list):
                continue
            for idx, card in enumerate(zone):
                if (
                    getattr(card, 'def_id', None) == source_def_id
                    and getattr(card, 'instance_id', None) not in excluded
                ):
                    zone[idx] = replacement
                    return True
        return False

    def _replace_first_non_yggdrasil_setup_card(self, player_id: int) -> bool:
        ps = self.players[player_id]
        for zone_name in ('hand', 'deck'):
            zone = getattr(ps, zone_name, None)
            if not isinstance(zone, list):
                continue
            for idx in range(len(zone) - 1, -1, -1):
                if getattr(zone[idx], 'def_id', None) != self.SETUP_CARD_YGGDRASIL:
                    zone[idx] = self._apply_setup_modifiers_to_card(
                        player_id, CardInstance(def_id=self.SETUP_CARD_YGGDRASIL))
                    return True
        return False

    def _card_allowed_for_fated_draw(self, def_id: str) -> bool:
        card_def = CARD_DEFS.get(def_id)
        if not card_def:
            return False
        if def_id == ERROR_CARD_ID:
            return False
        if self.allowed_card_ids is not None and def_id not in self.allowed_card_ids:
            return False
        return int(getattr(card_def, 'count', 0) or 0) > 0

    def fated_draw_pool_defs(self) -> List[str]:
        return sorted(
            [def_id for def_id in CARD_DEFS if self._card_allowed_for_fated_draw(def_id)],
            key=lambda did: (
                {'thorn': 0, 'bloom': 1, 'guard': 2, 'root': 3}.get(CARD_DEFS[did].card_type, 9),
                str(CARD_DEFS[did].name_en or did).lower(),
            )
        )

    def opening_event_topdeck_candidates(self, player_id: int) -> List[str]:
        if not (0 <= player_id < len(self.players)):
            return []
        candidates = []
        for def_id in list(self.draft_picks[player_id] or []):
            def_id = str(def_id or '')
            if not def_id or not self._card_allowed(def_id) or def_id not in CARD_DEFS:
                continue
            card = CardInstance(def_id=def_id)
            if self._card_selectable_by_action(card):
                candidates.append(def_id)
        return candidates

    def _apply_opening_event_deck_order(self, cards: List[CardInstance], ordered_def_ids: List[str]) -> int:
        selectable_positions = [
            index for index, card in enumerate(cards)
            if self._card_selectable_by_action(card)
        ]
        remaining = [cards[index] for index in selectable_positions]
        ordered_cards = []
        for raw_def_id in ordered_def_ids:
            def_id = str(raw_def_id or '')
            match_index = next((
                index for index, card in enumerate(remaining)
                if card.def_id == def_id
            ), -1)
            if match_index < 0:
                continue
            ordered_cards.append(remaining.pop(match_index))
        ordered_cards.extend(remaining)
        for position, card in zip(selectable_positions, ordered_cards):
            cards[position] = card
        return len(selectable_positions) - len(remaining)

    def _card_total_hits(self, card: CardInstance, base_hits: Optional[int] = None) -> int:
        base = int(base_hits if base_hits is not None else getattr(card.card_def, 'hits', 1) or 1)
        return clamp_damage_hits(base + clamp_card_extra_hits(getattr(card, 'extra_hits', 0)))

    def _clamp_card_layers(self, card: Optional[CardInstance]) -> Optional[CardInstance]:
        if card is None:
            return None
        card.fission_level = clamp_card_layer(getattr(card, 'fission_level', 1))
        card.fusion_level = clamp_card_layer(getattr(card, 'fusion_level', 1))
        card.fission_count = max(0, card.fission_level - 1)
        card.fusion_multiplier = float(card.fusion_level)
        card.extra_hits = clamp_card_extra_hits(getattr(card, 'extra_hits', 0))
        return card

    def _card_base_petal_count(self, card: CardInstance) -> int:
        if 'multi_petal_base' in self._effective_card_flags(card):
            return 2
        best = max(
            1,
            int(getattr(card.card_def, 'hits', 1) or 1),
            int(getattr(card, 'fission_level', 1) or 1),
        )
        try:
            for effect in self._play_effects_for_card(card):
                if not isinstance(effect, dict):
                    continue
                effect_type = str(effect.get('type') or '')
                if self._EFFECT_ALIASES.get(effect_type, effect_type) != 'deal_damage':
                    continue
                params = effect.get('params') if isinstance(effect.get('params'), dict) else {}
                hits = params.get('hits', 1)
                if isinstance(hits, (int, float)) or (isinstance(hits, str) and hits.isdigit()):
                    best = max(best, int(hits))
        except Exception:
            pass
        return best

    def _apply_setup_modifiers_to_card(self, player_id: int, card: Optional[CardInstance]) -> Optional[CardInstance]:
        if card is None or not (0 <= player_id < len(self.players)):
            return card
        try:
            event_id = int(self.opening_event_picks[player_id])
        except Exception:
            event_id = self.opening_event_picks[player_id]
        copy_count = max(0, int(getattr(getattr(card, 'card_def', None), 'copy_count', 0) or 0))
        if event_id == 9 and (copy_count > 0 or self._card_base_petal_count(card) >= 2):
            modifiers = getattr(card, 'setup_modifiers', None)
            if not isinstance(modifiers, set):
                modifiers = set(modifiers or [])
                card.setup_modifiers = modifiers
            if 'multi_petal' not in modifiers:
                if copy_count > 0:
                    # Copy petals are expanded when the card enters hand; they
                    # must not also become extra attack hits.
                    pass
                elif 'multi_petal_base' in self._effective_card_flags(card):
                    card.instance_flags.add('multi_petal_fission')
                elif int(getattr(card, 'fission_level', 1) or 1) > 1:
                    # 设计 9.27：多重瓣对初始裂变卡仍临时 +1 层；
                    # 打出后由 reset_card_after_play 恢复原卡数值。
                    card.fission_level = clamp_card_layer(int(card.fission_level) + 1)
                    card.fission_count = max(0, card.fission_level - 1)
                else:
                    card.extra_hits = clamp_card_extra_hits(max(0, int(getattr(card, 'extra_hits', 0) or 0)) + 1)
                modifiers.add('multi_petal')
        return card

    def _apply_multi_petal_to_player_deck(self, player_id: int):
        ps = self.players[player_id]
        changed = 0
        for card in ps.deck:
            before = max(0, int(getattr(card, 'extra_hits', 0) or 0))
            self._apply_setup_modifiers_to_card(player_id, card)
            if max(0, int(getattr(card, 'extra_hits', 0) or 0)) > before:
                changed += 1
        added = 0
        if self._builtin_setup_card_available(self.SETUP_PRODUCT_CARDS[9]):
            for _ in range(3):
                dust = CardInstance(def_id=self.SETUP_PRODUCT_CARDS[9])
                dust.instance_flags.add('exile')
                self._apply_setup_modifiers_to_card(player_id, dust)
                ps.deck.append(dust)
                added += 1
            random.shuffle(ps.deck)
        self.log_msg(f"{self.pn(player_id)}【多重瓣】：{changed}张多子瓣牌子瓣+1，{added}张[[card:Dust|flag=exile]]洗入牌库")

    def _opening_light_source_allowed(self, def_id: str) -> bool:
        def_id = str(def_id or '')
        card_def = CARD_DEFS.get(def_id)
        return card_def is not None and getattr(card_def, 'card_type', '') == 'thorn'

    def _player_has_magic_acceleration_setup(self, player_id: int) -> bool:
        if not (0 <= player_id < len(self.players)):
            return False
        ps = self.players[player_id]
        custom_vars = getattr(ps, 'custom_vars', None)
        if not isinstance(custom_vars, dict):
            custom_vars = {}
            ps.custom_vars = custom_vars
        if int(custom_vars.get('setup_magic_acceleration', 0) or 0) > 0:
            return True
        picks = getattr(self, 'opening_event_picks', []) or []
        if player_id >= len(picks) or str(picks[player_id]).strip() != '10':
            return False
        custom_vars['setup_magic_acceleration'] = 1
        custom_vars.setdefault('setup_magic_acceleration_play_count', 0)
        return True

    def _apply_magic_acceleration_after_play(self, player_id: int, card: Optional[CardInstance] = None):
        ps = self.players[player_id]
        if not self._player_has_magic_acceleration_setup(player_id):
            return
        custom_vars = ps.custom_vars
        if card is not None and int(getattr(card, 'cost_m', 0) or 0) > 0:
            custom_vars.pop('setup_magic_acceleration_last_before', None)
            custom_vars.pop('setup_magic_acceleration_last_gain', None)
            custom_vars['setup_magic_acceleration_last_instance_id'] = -1
            return
        # 设计 2026-09-29：改为「每回合打出的第奇数张不消耗M的牌回1M」——
        # 计数按本回合的无M费出牌计（回合开始清零），第1/3/5…张回魔。
        previous_count = int(custom_vars.get('setup_magic_acceleration_play_count', 0) or 0)
        next_count = previous_count + 1
        gained = 0
        if next_count % 2 == 1:
            before_magic = ps.magic
            ps.gain_magic(1)
            gained = max(0, ps.magic - before_magic)
            if gained:
                self.log_msg(f"{self.pn(player_id)}【魔力加速】：+1M")
        custom_vars['setup_magic_acceleration_play_count'] = next_count
        custom_vars['setup_magic_acceleration_last_before'] = previous_count
        custom_vars['setup_magic_acceleration_last_gain'] = gained
        custom_vars['setup_magic_acceleration_last_instance_id'] = int(getattr(card, 'instance_id', 0) or 0)

    def _reset_magic_acceleration_turn_count(self, player_id: int):
        """每回合开始清零「本回合无M费出牌」计数（设计 2026-09-29）。"""
        if not self._valid_player_id(player_id):
            return
        custom_vars = self.players[player_id].custom_vars
        if not isinstance(custom_vars, dict):
            return
        custom_vars.pop('setup_magic_acceleration_play_count', None)
        custom_vars.pop('setup_magic_acceleration_last_before', None)
        custom_vars.pop('setup_magic_acceleration_last_gain', None)
        custom_vars.pop('setup_magic_acceleration_last_instance_id', None)

    def _is_builtin_opening_event(self, event_id) -> bool:
        return isinstance(event_id, int) or (isinstance(event_id, str) and event_id.isdigit())

    def preview_setup_cards(self, player_id: int) -> List[dict]:
        if not (0 <= player_id < len(self.players)):
            return []
        cards = []
        for def_id in self.draft_picks[player_id]:
            if self.allowed_card_ids is not None and def_id not in self.allowed_card_ids:
                continue
            cards.append(CardInstance(def_id=def_id))

        def replace_first(source_def_id: str, replacement: CardInstance, excluded_instance_ids=None) -> bool:
            excluded = set(excluded_instance_ids or ())
            for idx, card in enumerate(cards):
                if (
                    getattr(card, 'def_id', None) == source_def_id
                    and getattr(card, 'instance_id', None) not in excluded
                ):
                    cards[idx] = replacement
                    return True
            return False

        event_id = self.opening_event_picks[player_id]
        sub = self.opening_event_sub_choices[player_id]
        if not self._is_builtin_opening_event(event_id):
            return [c.to_dict() for c in cards]
        try:
            event_id = int(event_id)
        except Exception:
            return [c.to_dict() for c in cards]
        if event_id == 2 and sub and 'conversions' in sub:
            for conv in sub.get('conversions') or []:
                source_def = conv.get('source_def_id')
                if source_def and self._builtin_setup_card_available(self.SETUP_PRODUCT_CARDS[2]):
                    mana_card = CardInstance(def_id=self.SETUP_PRODUCT_CARDS[2])
                    mana_card.instance_flags = {'sprout', 'symbiosis'}
                    self._apply_setup_modifiers_to_card(player_id, mana_card)
                    replace_first(source_def, mana_card)
        elif event_id == 3 and self._builtin_setup_card_available(self.SETUP_PRODUCT_CARDS[3]) and sub and 'convert_def_ids' in sub:
            converted = 0
            generated_instance_ids = set()
            for target_def in list(sub.get('convert_def_ids') or []):
                if converted >= 5:
                    break
                if not self._opening_light_source_allowed(target_def):
                    continue
                light_card = CardInstance(def_id=self.SETUP_PRODUCT_CARDS[3])
                light_card.instance_flags = {'sprout', 'symbiosis'}
                self._apply_setup_modifiers_to_card(player_id, light_card)
                if replace_first(target_def, light_card, generated_instance_ids):
                    converted += 1
                    generated_instance_ids.add(light_card.instance_id)
        elif event_id == 8:
            if not self._builtin_setup_card_available(self.SETUP_PRODUCT_CARDS[8]):
                return [c.to_dict() for c in cards]
            target_def = sub.get('yggdrasil_convert_def_id') if isinstance(sub, dict) else None
            if target_def:
                replace_first(target_def, self._apply_setup_modifiers_to_card(player_id, CardInstance(def_id=self.SETUP_PRODUCT_CARDS[8])))
        elif event_id == 5 and isinstance(sub, dict):
            for def_id in list(sub.get('add_def_ids') or sub.get('def_ids') or [])[:1]:
                if self._card_allowed_for_fated_draw(str(def_id)):
                    cards.append(self._apply_setup_modifiers_to_card(player_id, CardInstance(def_id=str(def_id))))
        elif event_id == 9:
            for card in cards:
                self._apply_setup_modifiers_to_card(player_id, card)
        elif event_id == 11 and isinstance(sub, dict):
            ordered_def_ids = list(sub.get('deck_order_def_ids') or [])
            if ordered_def_ids:
                self._apply_opening_event_deck_order(cards, ordered_def_ids)
        return [c.to_dict() for c in cards]

    def _apply_opening_event(self, player_id: int):
        if getattr(self, 'v2_event_hooks', None):
            # Round 66 / 批次 BD：``on_opening_event``——开局事件真正生效的唯一
            # 汇聚点（内置事件与 v2 事件都从这里进），每人一次。
            self._run_v2_event_hooks(
                'on_opening_event',
                {
                    'source_player': player_id,
                    'target_player': player_id,
                    'vars': {'opening_event_id': str(self.opening_event_picks[player_id])},
                    'current_event': 'opening_event',
                    'current_action': {
                        'opening_event': str(self.opening_event_picks[player_id]),
                    },
                },
                None,
            )
        ps = self.players[player_id]
        event_id = self.opening_event_picks[player_id]
        sub = self.opening_event_sub_choices[player_id]
        if self._apply_v2_opening_event(player_id, event_id):
            return
        if self._is_builtin_opening_event(event_id):
            event_id = int(event_id)
            self.opening_event_picks[player_id] = event_id
        if event_id == 1:
            ps.max_health += 20
            ps.base_max_health += 20
            ps.health += 20
            self.log_msg(f"{self.pn(player_id)}【生命强化】：最大生命值+20")
        elif event_id == 2:
            if sub and 'conversions' in sub:
                conversions = sub['conversions']
                converted = 0
                for conv in conversions:
                    source_def = conv.get('source_def_id')
                    if source_def and self._builtin_setup_card_available(self.SETUP_PRODUCT_CARDS[2]):
                        mana_card = CardInstance(def_id=self.SETUP_PRODUCT_CARDS[2])
                        mana_card.instance_flags = {'sprout', 'symbiosis'}
                        self._apply_setup_modifiers_to_card(player_id, mana_card)
                        if self._replace_first_card_in_setup_zones(player_id, source_def, mana_card):
                            converted += 1
                if converted:
                    self.log_msg(f"{self.pn(player_id)}【魔力转化】：将最多3张牌转化为[[card:ManaOrb|flag=sprout|flag=symbiosis]]")
        elif event_id == 3:
            converted = 0
            if self._builtin_setup_card_available(self.SETUP_PRODUCT_CARDS[3]) and sub and 'convert_def_ids' in sub:
                target_def_ids = list(sub['convert_def_ids'])
                converted = 0
                generated_instance_ids = set()
                for target_def in target_def_ids:
                    if converted >= 5:
                        break
                    if not self._opening_light_source_allowed(target_def):
                        continue
                    light_card = CardInstance(def_id=self.SETUP_PRODUCT_CARDS[3])
                    light_card.instance_flags = {'sprout', 'symbiosis'}
                    self._apply_setup_modifiers_to_card(player_id, light_card)
                    if self._replace_first_card_in_setup_zones(
                        player_id,
                        target_def,
                        light_card,
                        generated_instance_ids,
                    ):
                        converted += 1
                        generated_instance_ids.add(light_card.instance_id)
                self.log_msg(f"{self.pn(player_id)}【光之洗礼】：{converted}张牌变为[[card:Light|flag=sprout|flag=symbiosis]]")
        elif event_id == 4:
            target_ids = self._opening_event_enemy_targets(player_id)
            for target_id in target_ids:
                if self._status_application_blocked(target_id, 'fire'):
                    continue
                self.players[target_id].fire += 3
            self.log_msg(f"{self.pn(player_id)}【烈焰预兆】：随机敌方+3灼烧")
        elif event_id == 5:
            picked = []
            if isinstance(sub, dict):
                picked = list(sub.get('add_def_ids') or sub.get('def_ids') or [])
            added = 0
            for def_id in picked[:1]:
                if self._card_allowed_for_fated_draw(str(def_id)):
                    ps.deck.append(self._apply_setup_modifiers_to_card(player_id, CardInstance(def_id=str(def_id))))
                    added += 1
            if added:
                random.shuffle(ps.deck)
            self.log_msg(f"{self.pn(player_id)}【命运抽签】：少抽1张牌，{added}张牌洗入牌库")
        elif event_id == 6:
            self.log_msg(
                f"{self.pn(player_id)}【能量涌动】：回合开始回复E时，"
                "每剩余2E（回复前）额外回复1E"
            )
        elif event_id == 7:
            self.log_msg(f"{self.pn(player_id)}【先手压制】：第一回合多4E，起手多1张牌")
        elif event_id == 8:
            ps.max_health -= 20
            ps.base_max_health -= 20
            ps.health -= 20
            self._note_achievement_health(player_id)
            if not self._builtin_setup_card_available(self.SETUP_PRODUCT_CARDS[8]):
                return
            if sub and 'yggdrasil_convert_def_id' in sub:
                target_def = sub['yggdrasil_convert_def_id']
                yggdrasil_card = self._apply_setup_modifiers_to_card(player_id, CardInstance(def_id=self.SETUP_PRODUCT_CARDS[8]))
                if self._replace_first_card_in_setup_zones(player_id, target_def, yggdrasil_card):
                    target_name = CARD_DEFS.get(target_def, CardDef('', '', '', 0, 0, '', 0, '', '', '')).name_cn
                    self.log_msg(f"{self.pn(player_id)}【绝境求生】：最大生命值-20，{target_name}变为Yggdrasil")
                elif self._replace_first_non_yggdrasil_setup_card(player_id):
                    self.log_msg(f"{self.pn(player_id)}【绝境求生】：最大生命值-20，一张牌变为Yggdrasil")
            else:
                if self._replace_first_non_yggdrasil_setup_card(player_id):
                    self.log_msg(f"{self.pn(player_id)}【绝境求生】：最大生命值-20，一张牌变为Yggdrasil")
        elif event_id == 9:
            self._apply_multi_petal_to_player_deck(player_id)
        elif event_id == 10:
            ps.custom_vars['setup_magic_acceleration'] = 1
            ps.custom_vars['setup_magic_acceleration_play_count'] = 0
            self.log_msg(f"{self.pn(player_id)}【魔力加速】：每回合打出的第奇数张不消耗M的牌回复1M")
        elif event_id == 11:
            ordered_def_ids = list(sub.get('deck_order_def_ids') or []) if isinstance(sub, dict) else []
            if ordered_def_ids:
                ordered_count = self._apply_opening_event_deck_order(ps.deck, ordered_def_ids)
                self.log_msg(f"{self.pn(player_id)}【花序编排】：调整了{ordered_count}张牌的抽牌顺序")
            else:
                # Compatibility with choices recorded before full-deck ordering was introduced.
                selected_def_ids = list(sub.get('topdeck_def_ids') or sub.get('def_ids') or [])[:3] if isinstance(sub, dict) else []
                moved = []
                for def_id in selected_def_ids:
                    index = next((
                        idx for idx, deck_card in enumerate(ps.deck)
                        if deck_card.def_id == str(def_id) and self._card_selectable_by_action(deck_card)
                    ), -1)
                    if index >= 0:
                        moved.append(ps.deck.pop(index))
                if moved:
                    ps.deck[0:0] = moved
                self.log_msg(f"{self.pn(player_id)}【花序编排】：{len(moved)}张牌移至抽牌堆顶")
        elif event_id == 12:
            self.log_msg(f"{self.pn(player_id)}【众生平等】：自己回合结束时，对自己造成5D，并对所有其他可选中玩家造成8D")

    def _apply_equal_suffering_turn_end(self, player_id: int):
        if not self._valid_player_id(player_id):
            return
        picks = getattr(self, 'opening_event_picks', []) or []
        if player_id >= len(picks) or str(picks[player_id]) != '12':
            return
        alive_before = [player.health > 0 for player in self.players]
        self._game_over_defer_depth += 1
        try:
            self.log_msg(f"{self.pn(player_id)}的众生平等生效")
            if self.players[player_id].health > 0:
                self.deal_attack_damage(
                    player_id,
                    5,
                    attacker_id=player_id,
                    source_card=None,
                )
            for target_id, target in enumerate(self.players):
                if target_id == player_id or target.health <= 0:
                    continue
                if bool(getattr(target, 'untargetable', 0)) and not self._is_status_immune(target_id):
                    continue
                self.deal_attack_damage(
                    target_id,
                    8,
                    attacker_id=player_id,
                    source_card=None,
                )
        finally:
            self._game_over_defer_depth = max(0, self._game_over_defer_depth - 1)
        self._game_over_defer_depth += 1
        try:
            self._finalize_deferred_card_deaths(alive_before)
        finally:
            self._game_over_defer_depth = max(0, self._game_over_defer_depth - 1)
        self._check_game_over()

    def _player_has_own_deck_order_visibility(self, player_id: int) -> bool:
        """花序编排（事件 11）：本局始终可见自己的抽牌堆顺序。"""
        if not self._valid_player_id(player_id):
            return False
        picks = getattr(self, 'opening_event_picks', []) or []
        if player_id >= len(picks):
            return False
        return picks[player_id] is not None and str(picks[player_id]) == '11'

    def _opening_event_elixir_recovery_bonus(self, player_id: int) -> int:
        """能量涌动（事件 6，平衡 2026-10-07）：本回合回复 E 时，按回复前
        剩余 E 计算——每剩余 2E 额外多回 1E（例：回复前剩 3E，3//2=1，
        本回合回复 5+1E；剩 4E 回复 5+2E）。不再跨回合记账。返还走
        ``gain_elixir``，受 E 上限限制。
        """
        if not self._valid_player_id(player_id):
            return 0
        picks = getattr(self, 'opening_event_picks', []) or []
        if player_id >= len(picks) or str(picks[player_id]) != '6':
            return 0
        ps = self.players[player_id]
        remaining_now = max(0, int(getattr(ps, 'elixir', 0) or 0))
        bonus = remaining_now // 2
        if bonus > 0:
            self.log_msg(
                f"{self.pn(player_id)}【能量涌动】：回复前剩余{remaining_now}E，"
                f"本回合额外回复{bonus}E"
            )
        return bonus

    def _apply_v2_opening_event(self, player_id: int, event_id) -> bool:
        if event_id is None:
            return False
        resource = (getattr(self, 'v2_opening_event_defs', {}) or {}).get(str(event_id))
        if not isinstance(resource, dict):
            return False
        events = resource.get('events') if isinstance(resource.get('events'), dict) else {}
        event_def = events.get('on_apply') if isinstance(events, dict) else None
        if not event_def:
            return True
        context = {
            'source_player': player_id,
            'target_player': player_id,
            'card': None,
            'room': getattr(self, 'room', None),
            'loadout': getattr(self, 'v2_loadout', None),
            'vars': {'opening_event_id': str(event_id)},
            'last_damage': 0,
            'current_event': 'opening_event.on_apply',
            'current_action': {'opening_event': str(event_id)},
        }
        result = run_v2_event(self, context, event_def)
        if isinstance(result, dict) and result.get('needs_v2_ui'):
            self._store_v2_ui_pause(result.get('v2_ui_pause') or {})
        return True

    def _clear_turn_card_tracking(self, player_id: Optional[int] = None):
        if player_id is None:
            player_ids = range(len(self.players))
        else:
            try:
                normalized_player_id = int(player_id)
            except (TypeError, ValueError):
                return
            if not (0 <= normalized_player_id < len(self.players)):
                return
            player_ids = (normalized_player_id,)
        for current_player_id in player_ids:
            ps = self.players[current_player_id]
            ps.cards_played_this_turn = {}
            ps.cards_played_this_turn_instance_ids = []

    def _start_draw_phase(self):
        self.phase = 'draw'
        self._clear_turn_card_tracking()
        for i in range(2):
            ps = self.players[i]
            ps.magic_battery_m_this_turn = 0
            ps.custom_vars['\u9b54\u6cd5\u7535\u6c60\u672c\u56de\u5408\u56de\u9b54'] = 0
        self.log_msg(f"=== 第{self.round_num}回合 ===")
        self._apply_late_round_fire_pressure()
        if self.game_over:
            return
        self._start_player_turn(self.first_player)

    def _start_player_turn(self, player_id: int):
        self._ensure_turn_boundary()
        self.current_player = player_id
        from gtn.rules.formal_logic_runtime import maybe_prompt_great_mathematician
        if maybe_prompt_great_mathematician(self, player_id):
            return
        self._reset_achievement_turn_stats(player_id)
        self._bio_turn_start_setup(player_id)
        self._apply_turn_start_effects(player_id)
        if self.game_over:
            return
        if self.pending_choice is not None or getattr(self, 'pending_v2_ui', None):
            return
        if queue_turn_start_action_inputs(self, player_id, '_bio_continue_start_player_turn'):
            return
        self._bio_continue_start_player_turn(player_id)

    def _bio_continue_start_player_turn(self, player_id: int):
        if settle_before_duel_action(self, player_id, self.players[player_id]):
            self._enter_player_action_phase(player_id)

    def _bio_enter_player_action_phase(self, player_id: int):
        if not self.game_over and self._valid_player_id(player_id) and self.players[player_id].health > 0:
            drain_turn_start_event_sources(self, player_id)
            if self.pending_choice is not None or getattr(self, 'pending_v2_ui', None):
                return
            self._enter_player_action_phase(player_id)

    def _enter_player_action_phase(self, player_id: int):
        self.phase = 'action'
        self._activate_pending_void_puppeteer(player_id)
        self._turn_start_auto_settlement_player = player_id
        self._continue_turn_start_auto_settlement(player_id)

    def _activate_pending_void_puppeteer(self, player_id: int):
        if not self._valid_player_id(player_id):
            return
        ps = self.players[player_id]
        try:
            pending = max(0, int(ps.custom_vars.pop('void_puppeteer_pending_turns', 0) or 0))
        except (TypeError, ValueError):
            pending = 0
            ps.custom_vars.pop('void_puppeteer_pending_turns', None)
        if pending <= 0:
            return
        ps.honey_control_turns = max(1, int(getattr(ps, 'honey_control_turns', 0) or 0))
        ps.custom_vars['void_puppeteer_damage_multiplier'] = max(
            float(ps.custom_vars.get('void_puppeteer_damage_multiplier', 1.0) or 1.0),
            1.5,
        )
        ps.custom_vars['honey_lowest_enemy'] = True

    def _continue_turn_start_auto_settlement(self, player_id: int):
        if self.game_over or not self._valid_player_id(player_id):
            return
        if self.current_player != player_id:
            return
        if self.pending_response is not None or self.pending_choice is not None or getattr(self, 'pending_v2_ui', None):
            return
        self._run_arctic_ready_cards_turn_start(player_id)
        if self.pending_response is not None or self.pending_choice is not None or getattr(self, 'pending_v2_ui', None):
            return
        self._run_ocean_auto_cards_turn_start(player_id)
        if self.pending_response is not None or self.pending_choice is not None or getattr(self, 'pending_v2_ui', None):
            return
        self._arm_bandages_for_action(player_id)
        self._finish_sealed_equipment_turn_start(player_id)
        self._turn_start_auto_settlement_player = None
        self._finish_turn_boundary()
        self._continue_honey_control_if_needed(player_id)

    def _run_arctic_ready_cards_turn_start(self, player_id: int):
        if not self._valid_player_id(player_id) or self.game_over or self.phase != 'action':
            return
        ps = self.players[player_id]
        queue = ps.custom_vars.get('arctic_ready_queue')
        if not isinstance(queue, list):
            queue = [
                int(card.instance_id)
                for card in list(ps.hand)
                if 'arctic:ready' in self._effective_card_flags(card)
            ]
            ps.custom_vars['arctic_ready_queue'] = queue
        while queue and not self.game_over and self.phase == 'action':
            if self.pending_response is not None or self.pending_choice is not None or getattr(self, 'pending_v2_ui', None):
                return
            instance_id = int(queue.pop(0))
            card = ps.find_hand_card(instance_id)
            if card is None or 'arctic:ready' not in self._effective_card_flags(card):
                continue
            can_play, _ = self.can_play_card(player_id, card)
            if not can_play:
                continue
            target_id = self._default_auto_target_choice(
                player_id,
                allow_self='self_target' in self._effective_card_flags(card),
            )
            choice = {}
            if target_id >= 0:
                choice = {'target_player_id': target_id, 'target_player': target_id, 'target_id': target_id}
            previous_auto_actor = getattr(self, '_allow_out_of_turn_auto_play_for', None)
            previous_auto_choice = getattr(self, '_auto_resolve_choices_for', None)
            self._allow_out_of_turn_auto_play_for = player_id
            self._auto_resolve_choices_for = player_id
            try:
                result = self.play_card(player_id, instance_id, choice)
            finally:
                self._allow_out_of_turn_auto_play_for = previous_auto_actor
                self._auto_resolve_choices_for = previous_auto_choice
            if not result.get('success'):
                continue
            if result.get('needs_response') or result.get('needs_choice') or result.get('needs_v2_ui'):
                return
        ps.custom_vars.pop('arctic_ready_queue', None)

    def _first_auto_attack_target(self, player_id: int) -> int:
        if 0 <= player_id < len(self.players):
            forced_target = (getattr(self.players[player_id], 'custom_vars', {}) or {}).get(
                'sewers_cheese_forced_target'
            )
            if forced_target is not None:
                try:
                    target_id = int(forced_target)
                except (TypeError, ValueError):
                    return -1
                if (
                    self._opposite_timer_side(player_id, target_id)
                    and self._target_can_be_selected(player_id, target_id, allow_self=False)
                ):
                    return target_id
                return -1
        if hasattr(self, 'get_enemies'):
            enemies = [eid for eid in self.get_enemies(player_id) if 0 <= eid < len(self.players) and self.players[eid].health > 0]
            if enemies:
                return min(enemies, key=lambda eid: (self.players[eid].health, eid))
        target = 1 - player_id
        return target if 0 <= target < len(self.players) and self.players[target].health > 0 else -1

    def _card_payable_now(self, player_id: int, card: CardInstance) -> bool:
        ps = self.players[player_id]
        extra_e = self._get_extra_e_for_card(player_id, card)
        return max(0, card.cost_e + extra_e) <= ps.elixir and card.cost_m <= ps.magic

    def _forced_auto_play_blocked(self, player_id: int) -> bool:
        if not self._valid_player_id(player_id):
            return True
        ps = self.players[player_id]
        return max(0, int(getattr(ps, 'skip_turn', 0) or 0)) > 0 and not self._is_status_immune(player_id)

    def _continue_honey_control_if_needed(self, player_id: int):
        if self.game_over or self.phase != 'action' or self.current_player != player_id:
            return
        if self.pending_response is not None or self.pending_choice is not None or getattr(self, 'pending_v2_ui', None):
            return
        ps = self.players[player_id]
        if int(getattr(ps, 'honey_control_turns', 0) or 0) <= 0:
            return
        if self._forced_auto_play_blocked(player_id):
            self._clear_honey_control_state(player_id, include_pending=True)
            return
        if getattr(self, '_honey_control_running', False):
            return
        self._honey_control_running = True
        try:
            while (
                not self.game_over
                and self.phase == 'action'
                and self.current_player == player_id
                and self.pending_response is None
                and self.pending_choice is None
                and not getattr(self, 'pending_v2_ui', None)
                and int(getattr(ps, 'honey_control_turns', 0) or 0) > 0
            ):
                target_id = self._first_auto_attack_target(player_id)
                if target_id < 0:
                    break
                next_card = None
                attack_only = not bool(ps.custom_vars.get('honey_control_any_card'))
                for hand_card in list(ps.hand):
                    if attack_only and hand_card.card_type != 'thorn':
                        continue
                    if self._card_payable_now(player_id, hand_card):
                        next_card = hand_card
                        break
                if next_card is None:
                    break
                self.log_msg(f"自动控制：{self.pn(player_id)}自动打出{next_card.name_cn}")
                auto_choice = {'target_player_id': target_id, 'target_player': target_id, 'target_id': target_id}
                if len(getattr(self, 'players', []) or []) > 2:
                    result = self.play_card(player_id, next_card.instance_id, target_player_id=target_id, choice=auto_choice)
                else:
                    result = self.play_card(player_id, next_card.instance_id, auto_choice)
                if not result.get('success'):
                    break
                if result.get('needs_response') or self.pending_response is not None or self.pending_choice is not None or getattr(self, 'pending_v2_ui', None):
                    return
            keep_turn = bool(ps.custom_vars.get('honey_control_keep_turn'))
            self._clear_honey_control_state(player_id)
            if (
                not keep_turn
                and not self.game_over
                and self.phase == 'action'
                and self.current_player == player_id
            ):
                self.log_msg(f"自动控制结束：{self.pn(player_id)}自动结束回合")
                self._end_player_turn(player_id)
        finally:
            self._honey_control_running = False

    def _clear_honey_control_state(self, player_id: int, *, include_pending: bool = False):
        if not self._valid_player_id(player_id):
            return
        ps = self.players[player_id]
        ps.honey_control_turns = 0
        ps.custom_vars.pop('void_puppeteer_damage_multiplier', None)
        ps.custom_vars.pop('sewers_cheese_forced_target', None)
        ps.custom_vars.pop('honey_lowest_enemy', None)
        ps.custom_vars.pop('honey_control_any_card', None)
        ps.custom_vars.pop('honey_control_keep_turn', None)
        if include_pending:
            ps.custom_vars.pop('void_puppeteer_pending_turns', None)


    def _apply_jungle_turn_start_statuses(self, player_id: int):
        if not (0 <= player_id < len(self.players)):
            return
        ps = self.players[player_id]
        ps.custom_vars['electric_web_draw_damage'] = 0
        self._clear_electric_web_draw_records_for_target(player_id)
        # 易损的「自己回合开始时清除」现在写在 official_statuses.py 的
        # ``decay`` 声明里，由 ``_apply_declared_status_decay`` 统一结算；
        # 护盾的半减同样改由 ``decay.condition``（向日葵例外）声明执行。

    # Round 102 / 批次 CX：``_apply_jungle_turn_start_regen`` 已删除——「回合回复 / 魔力回合回复」
    # 的每回合结算改由**状态自带的 on_turn_start 事件**执行（数据在 Jungle 包的
    # registries.statuses 里，状态 id / 名字 / 描述 / 装等一律没动）。
    # 于是"每回合造成伤害 / 回能量 / 抽牌"这类需求不用再写引擎函数，改状态事件即可。
    def _apply_electric_web_draw_damage(self, player_id: int, drawn_count: int):
        if not (0 <= player_id < len(self.players)):
            return
        per_card = int(self.players[player_id].custom_vars.get('electric_web_draw_damage', 0) or 0)
        count = max(0, int(drawn_count or 0))
        if per_card <= 0 or count <= 0:
            return
        total = per_card * count
        self._deal_direct_damage(player_id, total, '电网', damage_type=DAMAGE_TYPE_MAGIC, damage_tag='factory:electric_web')

    def _apply_electric_web_arm(self, player_id, eq, target_id, amount):
        if eq is None:
            return
        try:
            target_id = int(target_id)
        except (TypeError, ValueError):
            return
        if not (0 <= target_id < len(self.players)):
            return
        amount = max(0, int(amount or 0))
        if amount <= 0:
            return
        self.players[target_id].custom_vars['electric_web_draw_damage'] = (
            int(self.players[target_id].custom_vars.get('electric_web_draw_damage', 0) or 0)
            + amount
        )
        eq.custom_vars['electric_web_armed_target'] = target_id
        eq.custom_vars['electric_web_armed_amount'] = (
            int(eq.custom_vars.get('electric_web_armed_amount', 0) or 0) + amount
        )

    def _cleanup_electric_web_draw_damage(self, eq: EquipmentInstance) -> None:
        if eq is None:
            return
        try:
            target_id = int((getattr(eq, 'custom_vars', {}) or {}).get('electric_web_armed_target', -1))
            amount = int((getattr(eq, 'custom_vars', {}) or {}).get('electric_web_armed_amount', 0) or 0)
        except Exception:
            target_id = -1
            amount = 0
        if amount > 0 and 0 <= target_id < len(self.players):
            current = int(self.players[target_id].custom_vars.get('electric_web_draw_damage', 0) or 0)
            self.players[target_id].custom_vars['electric_web_draw_damage'] = max(0, current - amount)
        if hasattr(eq, 'custom_vars'):
            eq.custom_vars['electric_web_armed_target'] = -1
            eq.custom_vars['electric_web_armed_amount'] = 0

    def _clear_electric_web_draw_records_for_target(self, target_id: int) -> None:
        if not (0 <= target_id < len(self.players)):
            return
        for ps in self.players:
            for eq in getattr(ps, 'equipment', []) or []:
                if not self._card_has_flag(getattr(eq, 'card_instance', None), 'electric_web_cleanup'):
                    continue
                try:
                    armed_target = int((getattr(eq, 'custom_vars', {}) or {}).get('electric_web_armed_target', -1))
                except Exception:
                    armed_target = -1
                if armed_target == target_id:
                    eq.custom_vars['electric_web_armed_target'] = -1
                    eq.custom_vars['electric_web_armed_amount'] = 0

    def _run_direct_damage_taken_equipment_events(
        self,
        target_id: int,
        source_id: Optional[int],
        damage: int,
        *,
        damage_type: str,
        damage_tag: str,
        source: str = '',
    ) -> None:
        """Run generic equipment listeners for actual non-attack damage."""
        if damage <= 0 or not (0 <= target_id < len(self.players)):
            return
        for equipment_owner_id, eq in list(self._iter_equipment_targeting_player(target_id)):
            # Batteries intentionally react only to attack-card hits in deal_attack_damage.
            if self._card_has_flag(eq.card_instance, 'attack_hits_only'):
                continue
            # GS-297：``physical_damage_only`` 装备（电池）对**任意来源**的物理
            # 伤害触发（盐反伤、众生平等自伤、其他卡的物理直伤……），攻击牌
            # 命中仍走 deal_attack_damage 的 retaliate 分支；电池电击本身是
            # 魔法伤害，不会互相连锁。
            if self._card_has_flag(eq.card_instance, 'physical_damage_only') and str(damage_type) != DAMAGE_TYPE_PHYSICAL:
                continue
            if not self._has_card_event(eq.card_def, 'damage_taken'):
                continue
            self._run_card_event(
                target_id,
                eq.card_instance,
                'damage_taken',
                None,
                {
                    'source_id': source_id,
                    'target_id': target_id,
                    'damage': damage,
                    'damage_amount': damage,
                    'damage_kind': 'direct',
                    'damage_type': damage_type,
                    'damage_tag': damage_tag,
                    'damage_source_name': source,
                    'selected_equipment_instance_id': eq.card_instance.instance_id,
                    'selected_equipment_owner_id': equipment_owner_id,
                },
            )

    def _blood_shield_health_floor(self, player_id: int) -> int:
        """伤害后血量下限（2v2 血盾，按玩家各自持有）；1v1 恒为 0 即无保护。"""
        try:
            if 0 <= player_id < len(self.players):
                return max(0, int(getattr(self.players[player_id], 'blood_shield', 0) or 0))
        except Exception:
            pass
        return 0

    def _apply_shield_clamp_to_health(self, ps, player_id: int, old_health) -> bool:
        """血盾结算：血量不能低于护盾值；已经低于护盾值（如世界树复活到5）
        则不再拦截。返回是否发生了抵挡。"""
        floor = self._blood_shield_health_floor(player_id)
        try:
            floor = max(0, int(floor or 0))
            old_health = int(old_health or 0)
        except (TypeError, ValueError):
            return False
        if floor <= 0 or old_health < floor:
            return False
        if int(ps.health) < floor:
            ps.health = floor
            self.log_msg(f"{self.pn(player_id)}的血盾抵挡了后续伤害！（H={ps.health}）")
            return True
        return False

    def _deal_direct_damage(self, player_id: int, amount: int, source: str = '', source_id: int = None,
                            damage_type: Optional[str] = None, damage_tag: Optional[str] = None,
                            silent: bool = False):
        if not isinstance(player_id, int):
            try:
                player_id = int(player_id)
            except Exception:
                return 0
        if not (0 <= player_id < len(self.players)):
            return 0
        return deal_direct_damage(
            self, player_id, amount, source, source_id,
            damage_type=damage_type, damage_tag=damage_tag, silent=silent,
        )

    def _finish_direct_damage(self, player_id: int) -> None:
        self._check_yggdrasil(player_id)
        self._check_game_over()

    def _custom_status_value(self, player_id: int, *names: str) -> int:
        if not (0 <= player_id < len(self.players)):
            return 0
        statuses = getattr(self.players[player_id], 'custom_statuses', {}) or {}
        total = 0
        for name in names:
            try:
                total += int(statuses.get(name, 0) or 0)
            except Exception:
                pass
        return total

    def _nazar_status_value(self, player_id: int) -> int:
        """Read the status family the card data declares under the ``nazar`` role.

        The alias table (names + legacy serialised fields) lives in card data;
        the engine only resolves it through the declared role.
        """
        return self._status_alias_value_for(player_id, self._status_alias_declaration('nazar'))

    def _set_nazar_status_value(self, player_id: int, value: int):
        self._set_status_alias_value_for(
            player_id, self._status_alias_declaration('nazar'), value)

    def _add_nazar_status_value(self, player_id: int, amount: int):
        self._set_nazar_status_value(player_id, self._nazar_status_value(player_id) + int(amount or 0))

    def _decay_nazar_turn_end(self, player_id: int) -> None:
        """邪眼：自己回合结束时层数-1（1v1 与 2v2 共用同一约定）。

        2026-10-18 起 1v1 在 ``_end_player_turn`` 里内联这段；2v2 的
        ``_end_player_turn`` 是独立实现，2026-11-15 之前漏掉了它，导致
        邪眼在 2v2 永远不消失。抽成共享方法，避免两边再次漂移。
        """
        nazar_layers = self._nazar_status_value(player_id)
        if nazar_layers <= 0:
            return
        self._set_nazar_status_value(player_id, nazar_layers - 1)
        if nazar_layers - 1 <= 0:
            self.log_msg(f"{self.pn(player_id)}的邪眼效果消失")

    def _status_alias_declaration(self, key) -> dict:
        """The ``status_aliases`` block matching *key* (role/canonical/alias)."""
        from gtn.rules.status_projection import status_alias_declaration
        declaration = status_alias_declaration(self, key)
        return declaration if isinstance(declaration, dict) else {}

    def _status_alias_value_for(self, player_id: int, declaration: dict) -> int:
        if not (0 <= player_id < len(self.players)) or not isinstance(declaration, dict) or not declaration:
            return 0
        from gtn.rules.status_projection import status_alias_names
        _, names = status_alias_names(declaration)
        ps = self.players[player_id]
        value = self._custom_status_value(player_id, *names)
        legacy = declaration.get('legacy') if isinstance(declaration.get('legacy'), dict) else {}
        active_flag = str(legacy.get('active') or '')
        if active_flag and getattr(ps, active_flag, False):
            # Backward compatibility for old rooms/replays: the legacy flag
            # stood for the layers that were not consumed out of ``max`` yet.
            limit = max(0, int(legacy.get('max', 2) or 0))
            hits_flag = str(legacy.get('hits') or '')
            hits = int(getattr(ps, hits_flag, 0) or 0) if hits_flag else 0
            value += max(0, limit - hits)
        return max(0, int(value or 0))

    def _set_status_alias_value_for(self, player_id: int, declaration: dict, value: int) -> None:
        if not (0 <= player_id < len(self.players)) or not isinstance(declaration, dict) or not declaration:
            return
        from gtn.rules.status_projection import status_alias_names
        canonical, names = status_alias_names(declaration)
        if not canonical:
            return
        ps = self.players[player_id]
        legacy = declaration.get('legacy') if isinstance(declaration.get('legacy'), dict) else {}
        for flag_key in ('active', 'hits'):
            flag = str(legacy.get(flag_key) or '')
            if flag:
                setattr(ps, flag, False if flag_key == 'active' else 0)
        for name in names:
            if name != canonical:
                self._set_custom_status_value(player_id, name, 0)
        self._set_custom_status_value(player_id, canonical, max(0, int(value or 0)))

    def _set_custom_status_value(self, player_id: int, name: str, value: int):
        if not (0 <= player_id < len(self.players)):
            return
        statuses = getattr(self.players[player_id], 'custom_statuses', {}) or {}
        value = int(value or 0)
        if value <= 0:
            statuses.pop(name, None)
        else:
            statuses[name] = value
        self.players[player_id].custom_statuses = statuses
        self._note_achievement_status_peak(player_id)

    def _add_custom_status_value(self, player_id: int, name: str, amount: int):
        self._set_custom_status_value(player_id, name, self._custom_status_value(player_id, name) + int(amount or 0))

    def _set_custom_status_alias_group(self, player_id: int, primary: str, aliases: tuple, value: int):
        for name in aliases:
            if name != primary:
                self._set_custom_status_value(player_id, name, 0)
        self._set_custom_status_value(player_id, primary, value)
        if any(str(name) in ('jungle:shield', 'shield') for name in aliases):
            self._refresh_garden_magic_disc_bonuses()

    def _hel_luck_keys(self) -> tuple:
        return ('hel:luck', 'luck', '幸运')

    def _hel_blazing_fire_keys(self) -> tuple:
        return ('hel:blazing_fire', 'blazing_fire', '烈火')

    def _hel_luck_value(self, player_id: int) -> int:
        if self._is_status_immune(player_id):
            return 0
        return self._custom_status_value(player_id, *self._hel_luck_keys())

    def _hel_set_luck_value(self, player_id: int, value: int):
        self._set_custom_status_alias_group(player_id, 'hel:luck', self._hel_luck_keys(), max(0, int(value or 0)))

    def _arctic_frost_keys(self) -> tuple:
        return ('arctic:frost', 'frost', '霜冻')

    def _arctic_frost_value(self, player_id: int) -> int:
        if not self._valid_player_id(player_id):
            return 0
        return self._custom_status_value(player_id, *self._arctic_frost_keys())

    def _arctic_set_frost_value(self, player_id: int, value: int):
        if not self._valid_player_id(player_id):
            return
        self._set_custom_status_alias_group(
            player_id,
            'arctic:frost',
            self._arctic_frost_keys(),
            min(60, max(0, int(value or 0))),
        )

    def _arctic_add_frost(self, target_id: int, amount: int, log: str = '') -> int:
        if not self._valid_player_id(target_id):
            return 0
        before = self._arctic_frost_value(target_id)
        self._arctic_set_frost_value(target_id, before + int(amount or 0))
        gained = max(0, self._arctic_frost_value(target_id) - before)
        if gained > 0:
            self._note_achievement_status_peak(target_id)
            self.log_msg(log or f"{self.pn(target_id)}获得{gained}层霜冻")
        return gained

    def _hel_crit_multiplier(self, player_id: int) -> float:
        if not self._valid_player_id(player_id):
            return 2.0
        vars_dict = getattr(self.players[player_id], 'custom_vars', {}) or {}
        try:
            perm = float(vars_dict.get('hel_crit_multiplier_bonus', 0) or 0)
        except Exception:
            perm = 0.0
        try:
            turn = float(vars_dict.get('hel_crit_multiplier_turn_bonus', 0) or 0)
        except Exception:
            turn = 0.0
        return max(0.0, 2.0 + perm + turn)

    def _hel_sync_crit_multiplier_display(self, player_id: int):
        if not self._valid_player_id(player_id):
            return
        value = self._hel_crit_multiplier(player_id)
        vars_dict = getattr(self.players[player_id], 'custom_vars', {}) or {}
        if abs(value - 2.0) > 0.001:
            vars_dict['hel_crit_multiplier'] = round(value, 2)
        else:
            vars_dict.pop('hel_crit_multiplier', None)
        self.players[player_id].custom_vars = vars_dict

    def _hel_apply_lucky_crit_to_damage(self, attacker_id: int, dmg: int, source_card: Optional[CardInstance],
                                        crit_bonus_damage: int = 0) -> tuple:
        crit_damage, crit = self._run_declared_damage_roll(
            attacker_id, dmg, source_card, crit_bonus_damage,
        )
        if not crit:
            return max(0, int(dmg or 0)), False
        try:
            self._hel_current_crit_hits = int(getattr(self, '_hel_current_crit_hits', 0) or 0) + 1
            self._hel_last_hit_was_crit = True
        except Exception:
            pass
        return crit_damage, True

    def _attack_will_crit_before_dodge(
            self,
            attacker_id: int,
            amount: int,
            hits: int,
            source_card: Optional[CardInstance]) -> bool:
        """Predict the authoritative luck check before Dodge can skip the hit.

        Used by cards whose payload depends on "this damage is about to crit",
        so the pre-dodge prediction runs before shields and consumes the same
        luck the real crit would.
        """
        if source_card is None:
            return False
        estimated = self._estimate_avoided_attack_damage(
            amount,
            hits,
            attacker_id,
            source_card,
        )
        if estimated <= 0:
            return False
        _predicted_damage, is_crit = self._run_declared_damage_roll(
            attacker_id, estimated, source_card, 0, dry_run=True,
        )
        return bool(is_crit)

    def _hel_apply_blazing_fire_turn_start(self, player_id: int):
        stacks = self._custom_status_value(player_id, *self._hel_blazing_fire_keys())
        if stacks <= 0 or self._is_status_immune(player_id):
            return
        self.players[player_id].fire += stacks
        self._normalize_status_value(self.players[player_id], 'fire')
        self._note_achievement_status_peak(player_id)
        self.log_msg(f"{self.pn(player_id)}的烈火施加{stacks}层灼烧")

    def _unable_counter_keys(self) -> tuple:
        return ('ocean:unable_counter', 'unable_counter', '无法反制')

    def _is_counter_card(self, card: Optional[CardInstance]) -> bool:
        if card is None:
            return False
        return getattr(card, 'card_type', '') == 'guard' or bool(getattr(card.card_def, 'response_trigger', '') or '')

    def _unable_counter_value(self, player_id: int) -> int:
        if self._is_status_immune(player_id):
            return 0
        return self._custom_status_value(player_id, *self._unable_counter_keys())

    def _set_unable_counter_value(self, player_id: int, value: int):
        self._set_custom_status_alias_group(player_id, 'ocean:unable_counter', self._unable_counter_keys(), max(0, int(value or 0)))

    def _apply_unable_counter_to_entering_card(self, player_id: int, card: CardInstance) -> bool:
        stacks = self._unable_counter_value(player_id)
        if stacks <= 0 or not self._is_counter_card(card):
            return False
        ps = self.players[player_id]
        if card not in ps.hand:
            return False
        ps.hand.remove(card)
        self._discard_card(ps, card)
        self._set_unable_counter_value(player_id, stacks - 1)
        self.log_msg(f"{self.pn(player_id)}因无法反制将{card.name_cn}置入弃牌堆")
        return True

    def _apply_unable_counter_to_current_hand(self, player_id: int):
        stacks = self._unable_counter_value(player_id)
        if stacks <= 0:
            return
        ps = self.players[player_id]
        discarded = 0
        for card in list(ps.hand):
            if stacks <= 0:
                break
            if not self._is_counter_card(card):
                continue
            ps.hand.remove(card)
            self._discard_card(ps, card)
            discarded += 1
            stacks -= 1
        if discarded:
            self._set_unable_counter_value(player_id, stacks)
            self.log_msg(f"{self.pn(player_id)}因无法反制将{discarded}张反制牌置入弃牌堆")

    def _action_limit_status_value(self, player_id: int, attr: str, *aliases: str) -> int:
        if not (0 <= player_id < len(self.players)) or self._is_status_immune(player_id):
            return 0
        ps = self.players[player_id]
        return max(int(getattr(ps, attr, 0) or 0), self._custom_status_value(player_id, *aliases))

    def _decay_action_limit_status(self, player_id: int, attr: str, *aliases: str):
        if not (0 <= player_id < len(self.players)):
            return
        ps = self.players[player_id]
        value = int(getattr(ps, attr, 0) or 0)
        if value > 0:
            setattr(ps, attr, max(0, value - 1))
        for name in aliases:
            current = self._custom_status_value(player_id, name)
            if current > 0:
                self._set_custom_status_value(player_id, name, current - 1)

    # Round 102 / 批次 CX-2：``_merge_turn_regen_status`` 随 ``apply_turn_regen`` 一起删除——
    # "合并"（turns 相加 / power 取大）现在写在卡的步骤里（``status_stack`` + ``max``/``add``）。
    def _apply_universal_damage_shields(self, target_id: int, damage: int, source_id: Optional[int], source: str, damage_type: str) -> int:
        if damage <= 0 or not (0 <= target_id < len(self.players)):
            return max(0, int(damage or 0))
        ps = self.players[target_id]
        if (source != '遗物转移'
                and self._has_flag_equipment(target_id, 'transfer_damage_to_teammate')
                and hasattr(self, 'get_teammate')):
            try:
                mate_id = self.get_teammate(target_id)
            except Exception:
                mate_id = -1
            if 0 <= mate_id < len(self.players) and self.players[mate_id].health > 0:
                transfer = int(math.floor(damage * 2 / 3))
                kept = int(math.floor(damage / 3))
                if transfer > 0:
                    self.log_msg(f"{self.pn(target_id)}的遗物将{transfer}点伤害转给{self.pn(mate_id)}")
                    self._deal_direct_damage(mate_id, transfer, '遗物转移', target_id, damage_type=damage_type, damage_tag=DAMAGE_TAG_DIRECT)
                damage = max(0, kept)
        # 护盾抵扣现在由 ``jungle:shield`` 的 ``events.on_damage_pre`` 执行；
        # 其它状态也能在同一阶段读写 ``damage_amount``。
        damage = self._run_declared_damage_pre(
            target_id, damage, source_id, source, damage_type, '',
        )
        if damage > 0 and self._has_flag_equipment(target_id, 'absorb_damage_with_magic'):
            magic = max(0, int(getattr(ps, 'magic', 0) or 0))
            if magic > 0:
                spent = min(magic, int(math.ceil(damage / 4)))
                blocked = min(damage, spent * 4)
                ps.magic -= spent
                damage -= blocked
                self.log_msg(f"{self.pn(target_id)}的魔法棉花消耗{spent}M抵扣{blocked}点伤害")
        if damage > 0 and int(getattr(ps, 'turn_damage_taken', 0) or 0) >= 10:
            scales = list(self._active_equipment_targeting_flag(target_id, 'halve_damage_per_copy'))
            for _, _eq in scales:
                before = damage
                damage = max(0, int(math.floor(damage / 2)))
                self.log_msg(f"{self.pn(target_id)}的鳞甲将{before}点伤害减半为{damage}点")
        if damage > 0:
            for hand_card in list(getattr(ps, 'hand', []) or []):
                if not self._card_flag_or_legacy_mark(hand_card, 'absorb_damage_with_power'):
                    continue
                power = int(getattr(hand_card, 'power_value', 0) or 0)
                if power <= -12:
                    continue
                before_amber = max(0, int(damage))
                after_amber = max(0, before_amber - before_amber // 5)
                prevented = before_amber - after_amber
                if prevented <= 0:
                    continue
                damage = after_amber
                apply_card_power_value(hand_card, power - prevented * 3)
                self.log_msg(f"{self.pn(target_id)}的琥珀减免{prevented}点伤害，暂时威力变为{hand_card.power_value}")
        return max(0, int(damage))

    def _has_equipment(self, player_id: int, *marks: str) -> bool:
        """Does an active equipment carrying one of these data marks target ``player_id``?"""
        if not (0 <= player_id < len(self.players)) or not marks:
            return False
        for owner_id, owner_state in enumerate(self.players):
            for eq in getattr(owner_state, 'equipment', []) or []:
                if not self._non_stack_equipment_is_active(eq):
                    continue
                try:
                    effect_target = int(getattr(eq, 'effect_target', owner_id))
                except Exception:
                    effect_target = owner_id
                if effect_target != player_id:
                    continue
                if any(self._equipment_has_mark(eq, mark) for mark in marks):
                    return True
        return False

    def _card_has_flag(self, card_or_def, flag: str) -> bool:
        """Data flag check for a card instance or card def (non-mark namespace)."""
        if isinstance(card_or_def, CardInstance):
            return card_has_flag(card_or_def, flag)
        return card_flags_include(getattr(card_or_def, 'flags', None), str(flag))

    def _has_flag_equipment(self, player_id: int, flag: str) -> bool:
        """Does an active equipment declaring ``flag`` target ``player_id``?"""
        if not (0 <= player_id < len(self.players)):
            return False
        for owner_id, owner_state in enumerate(self.players):
            for eq in getattr(owner_state, 'equipment', []) or []:
                if not self._non_stack_equipment_is_active(eq):
                    continue
                try:
                    effect_target = int(getattr(eq, 'effect_target', owner_id))
                except Exception:
                    effect_target = owner_id
                if effect_target != player_id:
                    continue
                if self._card_has_flag(getattr(eq, 'card_instance', None), flag):
                    return True
        return False


    def _get_corruption_count(self) -> int:
        count = 0
        for ps in self.players:
            for eq in ps.equipment:
                if (
                    self._non_stack_equipment_is_active(eq)
                    and self._card_has_flag(getattr(eq, 'card_instance', None), 'corruption_source')
                    and eq.corruption_active
                ):
                    count += 1
        return count

    def _activate_pending_corruption(self) -> None:
        for owner_id, owner_state in enumerate(self.players):
            for eq in list(getattr(owner_state, 'equipment', []) or []):
                if not self._card_has_flag(getattr(eq, 'card_instance', None), 'corruption_source') or eq.corruption_active:
                    continue
                if not self._non_stack_equipment_is_active(eq):
                    continue
                eq.corruption_active = True
                self.log_msg(f"{self.pn(owner_id)}的腐化效果激活")

    def _get_corruption_multiplier(self) -> float:
        return CORRUPTION_DAMAGE_MULTIPLIER ** max(0, self._get_corruption_count())

    def _format_damage_multiplier(self, value: float) -> str:
        text = f"{float(value):.4f}".rstrip('0').rstrip('.')
        return text or '1'

    def _apply_corruption_multiplier_to_damage(self, amount, log: bool = True) -> int:
        multiplier = self._get_corruption_multiplier()
        if multiplier <= 1:
            return int(amount)
        result = int(math.ceil(float(amount) * multiplier))
        if log:
            self.log_msg(f"腐化效果：伤害x{self._format_damage_multiplier(multiplier)}")
        return result

    def _damage_dealt_equipment_multiplier(self, source_id: Optional[int]) -> float:
        try:
            source_id = int(source_id)
        except Exception:
            return 1.0
        if not (0 <= source_id < len(self.players)):
            return 1.0
        count = 0
        for owner_state in self.players:
            for eq in getattr(owner_state, 'equipment', []):
                if not self._non_stack_equipment_is_active(eq):
                    continue
                eq_id = str(getattr(eq, 'def_id', '') or '').lower()
                effect_target = int(getattr(eq, 'effect_target', getattr(eq, 'owner', source_id)))
                if effect_target != source_id:
                    continue
                if eq_id == 'dizzy' or eq_id.endswith(':dizzy'):
                    count += 1
        return (1.0 + 0.5 * count) if count > 0 else 1.0

    def _damage_dealt_equipment_flat_bonus(self, source_id: Optional[int]) -> int:
        try:
            source_id = int(source_id)
        except Exception:
            return 0
        if not (0 <= source_id < len(self.players)):
            return 0
        bonus = 0
        for owner_state in self.players:
            for eq in getattr(owner_state, 'equipment', []):
                if not self._non_stack_equipment_is_active(eq):
                    continue
                eq_id = str(getattr(eq, 'def_id', '') or '').lower()
                effect_target = int(getattr(eq, 'effect_target', getattr(eq, 'owner', source_id)))
                if effect_target != source_id:
                    continue
                if eq_id == 'cutter' or eq_id.endswith(':cutter'):
                    bonus += 2
        return bonus

    def _apply_damage_dealt_equipment_multiplier(self, amount: int, source_id: Optional[int],
                                                   include_flat_bonus: bool = True,
                                                   include_dizzy_multiplier: bool = True) -> int:
        multiplier = self._damage_dealt_equipment_multiplier(source_id) if include_dizzy_multiplier else 1.0
        amount = max(0, int(amount or 0))
        if multiplier > 1:
            amount = max(0, int(math.ceil(float(amount or 0) * multiplier)))
        if include_flat_bonus:
            amount += self._damage_dealt_equipment_flat_bonus(source_id)
        return amount

    def _apply_attack_damage_halving(self, target_id: int, amount: int, precision_dodged: bool = False) -> int:
        """Apply one precision-dodge/counter halving after outgoing damage modifiers."""
        amount = max(0, int(amount or 0))
        counter_target = getattr(self, '_halve_next_attack_target_id', None)
        counter_halving = bool(self.halve_next_attack) and (
            counter_target is None or counter_target == target_id
        )
        if not (counter_halving or precision_dodged):
            return amount
        if counter_halving:
            # Bubble only halves the first hit against its responder. A fission
            # attack must not inherit the counter reduction on every later hit.
            self.halve_next_attack = False
            self._halve_next_attack_target_id = None
        reduced = int(math.ceil(amount / 2))
        if precision_dodged:
            self._record_dodge_damage_prevented(target_id, amount - reduced)
        return reduced

    def _apply_late_round_fire_pressure(self):
        fire_start = 1 if self.reality_active(8) else LATE_ROUND_FIRE_START
        if self.round_num < fire_start:
            return
        applied = 0
        for ps in self.players:
            player_id = getattr(ps, 'player_id', -1)
            if ps.health > 0 and not self._status_application_blocked(player_id, 'fire'):
                ps.fire += 1
                applied += 1
        if applied:
            self.log_msg(f"第{self.round_num}回合开始，所有存活玩家+1灼烧")

    def _clear_yggdrasil_effects(self, player_id: int):
        ps = self.players[player_id]
        ps.poison = 0
        ps.fire = 0
        ps.toxic = 0
        ps.triangle_stacks = 0
        ps.dodge = 0
        ps.nazar_active = False
        ps.nazar_big_hits = 0
        ps.armor = 0
        ps.equipment_protection = 0
        ps.negate_next_skill = False
        ps.attack_only = 0
        ps.attack_blocked = 0
        ps.sluggish = 0
        ps.overload = 0
        ps.foresight = 0
        ps.fracture = 0
        ps.stagnation = 0
        ps.blind = 0
        ps.heal_block = 0
        ps.weakness = 0
        ps.bleed = 0
        ps.fragment_stacks = 0
        ps.untargetable = 0
        ps.sponge_active = False
        ps.shovel_active = False
        ps.skip_turn = 0
        ps.damage_multiplier = 1.0
        ps.bandage_active = False
        ps.bandage_death_pending = False
        ps.bandage_trigger_boundary_id = -1
        ps.bandage_death_action_player_id = -1
        self._clear_invincible_state(player_id)
        try:
            ps.custom_statuses.clear()
        except Exception:
            pass

    def _trigger_yggdrasil_effect(self, target_id: int, card: Optional[CardInstance] = None,
                                  source_player_id: Optional[int] = None,
                                  exile_from_hand: bool = False,
                                  exile_played_card: bool = False) -> bool:
        if not (0 <= target_id < len(self.players)):
            return False
        ps = self.players[target_id]
        was_dead = ps.health <= 0
        actor_id = source_player_id if source_player_id is not None else target_id
        if was_dead and 0 <= actor_id < len(self.players):
            self.players[actor_id].achievement_yggdrasil_revived = True
        ps.health = 5
        self._note_achievement_health(target_id)
        self._clear_yggdrasil_effects(target_id)
        # 设计 9.29：无敌到「触发该效果的玩家」下个回合开始（自己触发则自己的）。
        self._set_invincible_until_player_next_turn_start(
            target_id,
            source_player_id if source_player_id is not None else target_id,
        )
        drawn = self._draw_cards_with_v2_hooks(target_id, 3, 'yggdrasil')
        if card is not None:
            if exile_from_hand and card in ps.hand:
                ps.hand.remove(card)
                self._put_card_in_exile(ps.player_id, card)
            elif exile_played_card:
                card.instance_flags.add('exile')
        # 反馈 #335：战报归属按牌主人（target）——source_player_id 只决定无敌
        # 持续到谁的回合（9.29 设计）。R-29467：自触发时不再重复人名
        # （旧文案"{A}的世界树之叶{A}复活"读起来像显示了错误昵称）。
        revive_text = '复活，' if was_dead else ''
        if source_player_id is not None and source_player_id != target_id:
            actor_text = f"{self.pn(target_id)}的世界树之叶（由{self.pn(source_player_id)}触发）发动！使其"
            invincible_text = f"无敌直到{self.pn(source_player_id)}的下一个回合开始！"
        else:
            actor_text = f"{self.pn(target_id)}的世界树之叶发动！"
            invincible_text = '无敌直到自己的下一个回合开始！'
        self.log_msg(f"{actor_text}{revive_text}生命值设为5，抽{len(drawn)}张牌，清除所有效果，{invincible_text}")
        return True

    def _check_yggdrasil(self, player_id: int):
        ps = self.players[player_id]
        if ps.health <= 0 and self._yggdrasil_check:
            if ps.bandage_active and not self._is_status_immune(player_id):
                ps.health = 1
                self._note_achievement_health(player_id)
                self._set_invincible_until_next_own_turn_end(player_id)
                ps.bandage_active = False
                self._mark_bandage_death_pending(player_id)
                self.log_msg(f"{self.pn(player_id)}的绷带发动！自己回合结束时死亡")
                self._check_game_over()
                return
            for card in ps.hand[:]:
                if card.def_id == self.SETUP_CARD_YGGDRASIL or self._card_has_v2_event(
                        card.card_def, 'on_fatal_set_health_exile'):
                    # 设计 9.29：触发者=当前行动玩家（无敌到触发者下个回合开始；
                    # 自己回合内触发则回落为自己）。
                    self._trigger_yggdrasil_effect(
                        player_id, card, exile_from_hand=True,
                        source_player_id=int(getattr(self, 'current_player', player_id)),
                    )
                    self._check_game_over()
                    return
                if card.card_def and card.card_def.effects:
                    for effect in card.card_def.effects:
                        eff_type = effect if isinstance(effect, str) else effect.get('type', '')
                        effect_params = effect.get('params', {}) if isinstance(effect, dict) else {}
                        if self._fatal_declaration_kind(eff_type, effect_params) == self.FATAL_EXILE:
                            params = effect_params
                            log = effect.get('log', '') if isinstance(effect, dict) else ''
                            health_amount = params.get('health', 5)
                            # _trigger_yggdrasil_effect 已写入完整战报；这里只在
                            # 卡牌自带文案或自定义血量与默认5不同时补充，避免双日志。
                            self._trigger_yggdrasil_effect(
                                player_id, card, exile_from_hand=True,
                                source_player_id=int(getattr(self, 'current_player', player_id)),
                            )
                            ps.health = health_amount
                            self._note_achievement_health(player_id)
                            if log:
                                self.log_msg(log)
                            elif health_amount != 5:
                                self.log_msg(f"{self.pn(player_id)}的{card.name_cn}将生命值设为{health_amount}")
                            self._check_game_over()
                            return

    def _check_game_over(self):
        if self._game_over_defer_depth > 0:
            return
        for i in range(2):
            if self.players[i].health <= 0:
                self._check_yggdrasil(i)
        if self.players[0].health <= 0 and self.players[1].health <= 0:
            self.game_over = True
            self.winner = -1
            self.phase = 'game_over'
            self._clear_turn_card_tracking()
            self.log_msg("双方生命值同时归零！平局！")
            return
        if self.game_over:
            return
        for i in range(2):
            if self.players[i].health <= 0:
                self.game_over = True
                self.winner = 1 - i
                self.phase = 'game_over'
                self._clear_turn_card_tracking()
                self.log_msg(f"{self.pn(i)}生命值归零！{self.pn(self.winner)}获胜！")
                return

    def surrender(self, player_id: int):
        if self.game_over:
            return {'success': False, 'error': '游戏已结束'}
        self.game_over = True
        self.winner = 1 - player_id
        self.phase = 'game_over'
        self._clear_turn_card_tracking()
        self.log_msg(f"{self.pn(player_id)}投降，{self.pn(self.winner)}获胜！")
        return {'success': True}

    def _ocean_sapphire_selectable_attacks(
        self,
        player_id: int,
        source_card: Optional[CardInstance] = None,
    ) -> List[CardInstance]:
        if not self._valid_player_id(player_id):
            return []
        return self._filter_candidates(
            {
                'zone': 'hand',
                'card_type': 'thorn',
                'require_selectable': True,
                'exclude_flags': ['unique', 'exile'],
                'exclude_self': True,
            },
            player_id,
            source_card=source_card,
        )

    # ------------------------------------------------------------------
    # Generic card filters (``request(type:"card")`` / ``play_requires``)
    #
    # A filter is plain data:
    #   {"zone": "hand", "owner": "self", "card_type": "thorn",
    #    "require_selectable": true, "exclude_flags": ["unique", "exile"],
    #    "exclude_self": true, "affordable": true, "pay_ratio": 0.5,
    #    "reserve_source_cost": true, "max_base_cost_e": 3}
    # The same spec drives the picker candidates, the server-side validation
    # of the submitted choice and the card level ``play_requires`` gate, so a
    # card can never be "selectable in the UI but rejected by the server".
    # ------------------------------------------------------------------
    def _filter_owner_id(self, filter_spec, player_id: int, default_owner_id: Optional[int] = None) -> int:
        spec = filter_spec if isinstance(filter_spec, dict) else {}
        owner_selector = spec.get('owner')
        if owner_selector is None:
            return default_owner_id if self._valid_player_id(default_owner_id) else player_id
        owner_id = self._resolve_target(player_id, owner_selector)
        if not self._valid_player_id(owner_id):
            return default_owner_id if self._valid_player_id(default_owner_id) else player_id
        return owner_id

    def _filter_zone_cards(self, owner_id: int, zone: str) -> List[CardInstance]:
        if not self._valid_player_id(owner_id):
            return []
        zone_name = str(zone or 'hand').strip().lower()
        if zone_name == 'deck':
            return list(self.players[owner_id].deck)
        if zone_name == 'discard':
            return list(self.players[owner_id].discard)
        if zone_name == 'exile':
            return list(self.players[owner_id].exile)
        if zone_name in ('equipment', 'equip'):
            cards = []
            for equipment in list(self.players[owner_id].equipment):
                card_instance = getattr(equipment, 'card_instance', None)
                if isinstance(card_instance, CardInstance):
                    cards.append(card_instance)
            return cards
        return list(self.players[owner_id].hand)

    def _card_matches_filter(self, card: Optional[CardInstance], filter_spec, player_id: int,
                             source_card: Optional[CardInstance] = None) -> bool:
        if not isinstance(card, CardInstance):
            return False
        spec = filter_spec if isinstance(filter_spec, dict) else {}
        card_types = spec.get('card_type', spec.get('card_types'))
        if card_types:
            allowed = card_types if isinstance(card_types, (list, tuple, set)) else [card_types]
            allowed_types = {
                str(item).strip().lower() for item in allowed if str(item or '').strip()
            }
            if allowed_types and str(getattr(card, 'card_type', '') or '').lower() not in allowed_types:
                return False
        if spec.get('require_selectable', True) and not self._card_selectable_by_action(card):
            return False
        flags = self._effective_card_flags(card)
        for flag in spec.get('exclude_flags') or []:
            if str(flag) in flags:
                return False
        for flag in spec.get('require_flags') or spec.get('include_flags') or []:
            if str(flag) not in flags:
                return False
        if spec.get('exclude_self'):
            reference = self._resolve_card_ref(
                player_id, spec.get('source_card', {'ref': 'current_card'}), source_card
            )
            if reference is not None and getattr(reference, 'instance_id', None) == getattr(card, 'instance_id', None):
                return False
        if spec.get('max_base_cost_e') is not None:
            try:
                limit = int(spec.get('max_base_cost_e'))
            except Exception:
                limit = None
            if limit is not None and int(getattr(card.card_def, 'cost_e', 0) or 0) > limit:
                return False
        # Round 40 / 批次 AE-4：``max_cost_e``/``min_cost_e`` 比的是**实际花费口径**
        # （``CardInstance.cost_e``：含迅捷/沉重/融合/折价），与旧
        # ``discard_hand_by_paid_e`` 的 ``cost_e <= threshold`` 逐字一致；
        # ``max_base_cost_e``（上面那条）仍旧只比牌面基础费用。
        # 花费上限既可以写常量，也可以写取值表达式（引擎路径的定时器体不会
        # 预求值嵌套表达式，所以这里统一用 ``_eval_int`` 求）。
        if spec.get('max_cost_e', spec.get('max_e')) is not None:
            limit = self._eval_int(player_id, spec.get('max_cost_e', spec.get('max_e')), source_card, 0)
            if int(getattr(card, 'cost_e', 0) or 0) > limit:
                return False
        if spec.get('min_cost_e', spec.get('min_e')) is not None:
            floor = self._eval_int(player_id, spec.get('min_cost_e', spec.get('min_e')), source_card, 0)
            if int(getattr(card, 'cost_e', 0) or 0) < floor:
                return False
        if spec.get('exclude_error', spec.get('exclude_error_cards')):
            if str(getattr(card, 'def_id', '') or '') == ERROR_CARD_ID:
                return False
        if spec.get('affordable'):
            try:
                ratio = float(spec.get('pay_ratio', 1.0) or 1.0)
            except Exception:
                ratio = 1.0
            ratio = min(1.0, max(0.0, ratio))
            owner_id = self._filter_owner_id(spec, player_id)
            if not self._valid_player_id(owner_id):
                return False
            available_e = max(0, int(self.players[owner_id].elixir))
            available_m = max(0, int(self.players[owner_id].magic))
            if spec.get('reserve_source_cost'):
                reference = self._resolve_card_ref(
                    player_id, spec.get('source_card', {'ref': 'current_card'}), source_card
                )
                if reference is not None and reference in self.players[owner_id].hand:
                    available_e = max(
                        0,
                        available_e - max(
                            0,
                            int(reference.cost_e) + self._get_extra_e_for_card(owner_id, reference),
                        ),
                    )
                    available_m = max(0, available_m - max(0, int(reference.cost_m)))
            cost_e = max(0, int(card.cost_e) + self._get_extra_e_for_card(owner_id, card))
            cost_m = max(0, int(card.cost_m))
            if math.ceil(cost_e * ratio) > available_e:
                return False
            if math.ceil(cost_m * ratio) > available_m:
                return False
        # Round 55 / 批次 AS：按"定义 id / 中文名 / 逐卡条件"筛选。
        # ``def_id``/``id``（单个或列表）与 ``def_ids``/``ids`` 等价；
        # ``name``/``name_contains`` 按中文名子串匹配；``condition`` 走条件
        # 语言求值一次（``card`` 绑定当前这张牌，可用 ``card_prop`` 读它的属性）。
        wanted_ids = spec.get('def_ids', spec.get('ids'))
        if wanted_ids is None:
            wanted_ids = spec.get('def_id', spec.get('id'))
        if wanted_ids is not None:
            if isinstance(wanted_ids, (list, tuple, set)):
                allowed_ids = {str(item) for item in wanted_ids if str(item or '')}
            else:
                allowed_ids = {str(wanted_ids)}
            if allowed_ids and str(getattr(card, 'def_id', '') or '') not in allowed_ids:
                return False
        name_filter = spec.get('name_contains', spec.get('name'))
        if name_filter:
            if str(name_filter) not in str(getattr(card, 'name_cn', '') or ''):
                return False
        card_condition = spec.get('condition')
        if isinstance(card_condition, dict) and card_condition:
            live_context = getattr(self, '_active_effect_context', None)
            child = dict(live_context) if isinstance(live_context, dict) else {}
            child['card'] = card
            binding = dict(child.get('vars') or {})
            binding['card'] = card
            binding['item'] = card
            child['vars'] = binding
            previous = getattr(self, '_active_effect_context', None)
            self._active_effect_context = child
            try:
                if not self._eval_condition(player_id, card_condition, card):
                    return False
            finally:
                self._active_effect_context = previous
        return True

    def _filter_candidates(self, filter_spec, player_id: int,
                           source_card: Optional[CardInstance] = None,
                           default_owner_id: Optional[int] = None) -> List[CardInstance]:
        spec = filter_spec if isinstance(filter_spec, dict) else {}
        owner_id = self._filter_owner_id(spec, player_id, default_owner_id)
        candidates = []
        for candidate in self._filter_zone_cards(owner_id, spec.get('zone', 'hand')):
            if not self._card_matches_filter(candidate, spec, player_id, source_card):
                continue
            if candidate not in candidates:
                candidates.append(candidate)
        return candidates

    # ------------------------------------------------------------------
    # Round 46 / batch AJ: the generic ``zone_card`` selector
    #
    #     {"selector": "zone_card", "zone": "hand", "owner": "target",
    #      "filter": {"require_selectable": true, "card_type": "thorn",
    #                 "max_cost_e": 99, "exclude_flags": ["unique"]},
    #      "pick": {"by": "cost_e", "mode": "max", "tie": "first"},
    #      "as": "picked"}
    #
    # It picks *one card* out of a zone: the ``filter`` half is the shared
    # picker spec table (the same one ``request(type:"card")``, the card level
    # ``play_requires`` gate and ``move_card(mode:"batch", source_zone:…)``
    # use), and the ``pick`` half reduces the matching pool to a single card by
    # one of its properties.
    #
    # ``as`` binds the picked card into the effect context (``context['vars']``)
    # so later steps can reuse it with ``{"ref": "<name>"}``; a second lookup of
    # the same selector returns the *same* card instead of drawing again.
    # ------------------------------------------------------------------
    ZONE_CARD_SELECTOR_REFS = ('zone_card', 'zone_card_pick')
    # Keys that belong to the shared filter table when they appear next to
    # ``selector`` instead of inside ``filter``.
    ZONE_CARD_FILTER_KEYS = (
        'card_type', 'card_types', 'require_selectable', 'selectable',
        'exclude_flags', 'exclude_tags', 'require_flags', 'include_flags',
        'require_tags', 'exclude_self', 'source_card', 'max_base_cost_e',
        'max_cost_e', 'max_e', 'min_cost_e', 'min_e', 'exclude_error',
        'exclude_error_cards', 'affordable', 'pay_ratio', 'reserve_source_cost',
        # Round 55 / 批次 AS：选牌规格表补三样写卡最常缺的——
        # ``def_id``/``def_ids``（按牌名/定义 id 选）、``name``（中文名，可写子串）、
        # ``condition``（逐卡条件表达式，例如"裂变≥2 的牌"）。
        'def_id', 'def_ids', 'id', 'ids', 'name', 'name_contains', 'condition',
    )
    ZONE_CARD_PICK_ALIASES = {
        'e': 'cost_e', 'cost': 'cost_e', 'actual_cost': 'cost_e', 'actual_cost_e': 'cost_e',
        'm': 'cost_m', 'magic_cost': 'cost_m',
        'power': 'power_value', 'damage': 'power_value',
        'base_cost': 'base_cost_e', 'base_e': 'base_cost_e',
        'fission': 'fission_level', 'fusion': 'fusion_level',
        'swift': 'swift_value', 'temp_swift': 'temp_swift_value',
        'heavy': 'heavy_value', 'temp_heavy': 'temp_heavy_value',
        'magic_swift': 'magic_swift_value',
        'temp_magic_heavy': 'temp_magic_heavy_value',
        'charge': 'charge_value', 'dur': 'durability',
        'bonus_damage': 'bonus_damage', 'extra_hit': 'extra_hits',
        'blinds': 'blind_level',
    }

    @classmethod
    def _is_zone_card_selector(cls, value) -> bool:
        return cls._selector_ref(value) in cls.ZONE_CARD_SELECTOR_REFS

    @classmethod
    def _is_zone_card_pick_spec(cls, value) -> bool:
        """Is this dict the *filter* form of ``zone_card`` (not the positional one)?

        ``{"ref": "zone_card", "zone": "deck", "index": 2}`` predates this batch
        and keeps its "Nth card of the zone" meaning, so that spelling is only
        read as the new selector when it carries one of the pick/filter keys.
        The ``{"selector": "zone_card", …}`` spelling is always the new one.
        """
        if not cls._is_zone_card_selector(value):
            return False
        if 'selector' in value:
            return True
        return any(
            key in value
            for key in ('filter', 'pick', 'as', 'save_as', 'pick_by', 'pick_mode', 'pick_tie')
        )

    @classmethod
    def _zone_card_filter_spec(cls, selector: dict) -> dict:
        """Fold a ``zone_card`` selector into the shared picker spec table."""
        spec: dict = {}
        raw_filter = selector.get('filter')
        if isinstance(raw_filter, dict):
            spec.update({key: value for key, value in raw_filter.items() if value is not None})
        for key in cls.ZONE_CARD_FILTER_KEYS:
            if key in selector and key not in spec and selector.get(key) is not None:
                spec[key] = selector[key]
        # The short spellings the selector documents map onto the long names the
        # shared table already reads.
        if 'selectable' in spec and 'require_selectable' not in spec:
            spec['require_selectable'] = spec.pop('selectable')
        elif 'selectable' in spec:
            spec.pop('selectable')
        if 'exclude_tags' in spec and 'exclude_flags' not in spec:
            spec['exclude_flags'] = spec.pop('exclude_tags')
        elif 'exclude_tags' in spec:
            spec.pop('exclude_tags')
        for alias in ('require_tags',):
            if alias in spec and 'require_flags' not in spec:
                spec['require_flags'] = spec.pop(alias)
            elif alias in spec:
                spec.pop(alias)
        return spec

    def _zone_card_pick_value(self, target_card: CardInstance, prop: str):
        """Numeric (or textual) sort key for one card, for ``pick.by``."""
        prop = str(prop or 'cost_e').strip()
        prop = self.ZONE_CARD_PICK_ALIASES.get(prop.lower(), prop)
        if prop in ('name', 'name_cn', 'name_en', 'def_id', 'id', 'card_type', 'quality'):
            if prop in ('name', 'id'):
                prop = 'name_cn' if prop == 'name' else 'def_id'
            return str(getattr(target_card, prop, '') or '')
        if prop.startswith('base_'):
            # ``base_cost_e`` / ``base_power_value``: the printed card face,
            # ignoring per-instance overrides.
            card_def = getattr(target_card, 'card_def', None)
            value = getattr(card_def, prop[len('base_'):], None)
            try:
                return int(value or 0)
            except (TypeError, ValueError):
                return 0
        if prop in ('cost_e', 'cost_m'):
            # 与共享规格表的 ``max_cost_e``/``min_cost_e`` 同一个口径：
            # ``CardInstance.cost_e`` 是**实际花费**（含迅捷 / 沉重 / 融合加价 /
            # 折价 / 暂时修饰），旧 ``grant_temp_swift_highest_e`` 也是按这个
            # 属性取的最大值。要看牌面基础费用写 ``base_cost_e``。
            value = getattr(target_card, prop, None)
            if value is None:
                return self._get_card_property_numeric_value(target_card, prop)
            try:
                return int(value)
            except (TypeError, ValueError):
                return self._get_card_property_numeric_value(target_card, prop)
        value = getattr(target_card, prop, None)
        if value is None:
            card_def = getattr(target_card, 'card_def', None)
            value = getattr(card_def, prop, None)
        if value is None:
            return 0
        try:
            return int(value)
        except (TypeError, ValueError):
            return 0

    def _zone_card_owner_id(self, player_id: int, selector: dict, context=None,
                            prefer_runtime: bool = False) -> int:
        """Resolve the ``owner`` of the picked zone (a player selector).

        ``prefer_runtime`` is set by the v2 runtime path, where the *runtime*
        context (``target_player`` / ``wide_strike_targets``) is the authority
        and the engine's active play choice may not be set up yet.
        """
        raw = selector.get('owner', selector.get('target', 'self'))
        if isinstance(raw, bool):
            raw = 'self'
        if isinstance(raw, int):
            return raw if self._valid_player_id(raw) else -1
        if isinstance(raw, (list, tuple)):
            raw = raw[0] if raw else 'self'
            return self._zone_card_owner_id(player_id, {'owner': raw}, context)
        if prefer_runtime and isinstance(context, dict):
            resolved = self._zone_card_runtime_owner(raw, context)
            if resolved is not None:
                return resolved
        try:
            resolved = self._resolve_target(player_id, raw)
        except Exception:
            resolved = -1
        if self._valid_player_id(resolved):
            return int(resolved)
        if isinstance(context, dict):
            resolved = self._zone_card_runtime_owner(raw, context)
            if resolved is not None:
                return resolved
        return -1

    def _zone_card_runtime_owner(self, raw, context) -> Optional[int]:
        """Player id for ``owner`` using the **runtime** selector vocabulary."""
        try:
            from mod_runtime_v2 import resolve_v2_target
            resolved = resolve_v2_target(self, context, raw)
        except Exception:
            return None
        if isinstance(resolved, (list, tuple, set)):
            resolved = next(iter(resolved), -1)
        try:
            resolved = int(resolved)
        except (TypeError, ValueError):
            return None
        return resolved if self._valid_player_id(resolved) else None

    def _zone_card_candidates(self, player_id: int, selector: dict,
                              current_card: Optional[CardInstance] = None,
                              context=None, prefer_runtime: bool = False) -> List[CardInstance]:
        """Every card of the selector's zone(s) that passes the shared filter."""
        owner_id = self._zone_card_owner_id(player_id, selector, context, prefer_runtime)
        if not self._valid_player_id(owner_id):
            return []
        spec = self._zone_card_filter_spec(selector)
        raw_zones = selector.get('zones', selector.get('zone', 'hand'))
        if not isinstance(raw_zones, (list, tuple, set)):
            raw_zones = [raw_zones]
        candidates: List[CardInstance] = []
        for raw_zone in raw_zones:
            zone_name = normalize_zone_name(
                raw_zone or 'hand', allow_equipment=True, op='zone_card', param='zone',
            )
            for candidate in self._filter_candidates(
                {**spec, 'zone': zone_name, 'owner': owner_id},
                player_id, source_card=current_card, default_owner_id=owner_id,
            ):
                if candidate not in candidates:
                    candidates.append(candidate)
        return candidates

    def _zone_card_pick(self, candidates: List[CardInstance], selector: dict):
        """Reduce the candidate pool to one card (``pick.by`` / ``mode`` / ``tie``)."""
        if not candidates:
            return None
        raw_pick = selector.get('pick')
        by = selector.get('pick_by', 'cost_e')
        mode = selector.get('pick_mode', 'max')
        tie = selector.get('pick_tie', 'first')
        if isinstance(raw_pick, str):
            text = raw_pick.strip()
            lowered = text.lower()
            for prefix in ('max_', 'min_'):
                if lowered.startswith(prefix):
                    mode, by = prefix[:-1], text[len(prefix):]
                    break
            else:
                by = text or by
        elif isinstance(raw_pick, dict):
            by = raw_pick.get('by', raw_pick.get('property', raw_pick.get('prop',
                 raw_pick.get('key', raw_pick.get('order_by', by)))))
            mode = raw_pick.get('mode', raw_pick.get('order', raw_pick.get('direction',
                   raw_pick.get('dir', mode))))
            tie = raw_pick.get('tie', raw_pick.get('tiebreak', raw_pick.get('tie_break', tie)))
        mode = str(mode or 'max').strip().lower()
        tie = str(tie or ('random' if mode in ('random', 'any') else 'first')).strip().lower()
        if mode in ('random', 'any', 'shuffle'):
            return random.choice(candidates)
        keys = [self._zone_card_pick_value(candidate, by) for candidate in candidates]
        try:
            best = min(keys) if mode in ('min', 'lowest', 'least', 'smallest', 'asc') else max(keys)
        except TypeError:
            # Mixed value types (a text property next to a numeric one) cannot be
            # ordered; every card counts as tied and ``tie`` decides.
            best = keys[0]
        tied = [candidate for candidate, value in zip(candidates, keys) if value == best]
        if not tied:
            tied = list(candidates)
        if tie in ('last', 'latest', 'newest', 'end'):
            return tied[-1]
        if tie in ('random', 'rand', 'any', 'shuffle'):
            return random.choice(tied)
        return tied[0]

    def _resolve_zone_card_selector(self, player_id: int, selector: dict,
                                    current_card: Optional[CardInstance] = None,
                                    context=None, runtime: bool = False) -> Optional[CardInstance]:
        """Pick one card for a ``zone_card`` selector and bind it to ``as``."""
        if not isinstance(selector, dict) or not self._is_zone_card_selector(selector):
            return None
        explicit_context = isinstance(context, dict)
        prefer_runtime = bool(runtime or explicit_context)
        if not isinstance(context, dict):
            context = getattr(self, '_active_effect_context', None) or {}
        name = str(selector.get('as') or selector.get('save_as') or '').strip()
        store = context.get('vars') if isinstance(context, dict) else None
        if not isinstance(store, dict):
            store = {}
            if isinstance(context, dict):
                context['vars'] = store
        if name:
            bound = store.get(name)
            if isinstance(bound, CardInstance):
                # 不重复抽取：同名选择器第二次解析拿到的是同一张牌。
                return bound
        candidates = self._zone_card_candidates(
            player_id, selector, current_card, context, prefer_runtime,
        )
        # Round 88 / 批次 CJ：按**序号**取牌（``index`` 1 基 / ``offset`` 0 基，都可写表达式）
        # ——配合 ``request_ui`` 的输入值就能做"输入数字选第 N 张"。写了 ``index``/``offset``
        # 时优先于 ``pick``（挑最大/最小那套）。
        if selector.get('index') is not None or selector.get('offset') is not None:
            chosen = self._zone_card_by_index(
                player_id, current_card, candidates, selector, context,
            )
        else:
            chosen = self._zone_card_pick(candidates, selector)
        if chosen is not None and name:
            store[name] = chosen
        return chosen

    @staticmethod
    def _offset_index_expression(offset):
        """``offset``（0 基）→ ``index``（1 基）：能写表达式时按表达式 +1。"""

        if isinstance(offset, dict):
            return {"op": "add", "a": offset, "b": 1}
        try:
            return int(offset) + 1
        except (TypeError, ValueError):
            return 1

    def _selector_index_value(self, player_id, card, expr, context=None) -> int:
        """``index`` 的取值：先走**运行时求值器**，再回落引擎口径。

        批次 CJ：``get`` / ``collection_op`` 这类表达式算子只有运行时求值器认识
        （引擎的 ``_eval_expr`` 不认），而"输入数字选第 N 张"正是要读
        ``{"op":"get","object":{"op":"var","name":"ui_result"},"key":"n"}``。
        """

        if isinstance(expr, dict):
            if not isinstance(context, dict):
                active = getattr(self, '_active_effect_context', None)
                context = active if isinstance(active, dict) else {}
            try:
                from mod_runtime_v2 import eval_v2_value
                value = eval_v2_value(self, context, expr)
                return int(self._scalar_value(value, 0) or 0)
            except Exception:  # noqa: BLE001 — 求值失败回落引擎口径
                pass
        return self._resolve_step_number(player_id, expr, card, 1)

    def _zone_card_by_index(self, player_id, card, zone, selector, context=None):
        """按序号从 ``zone``（一个牌列表）里取一张：``index`` 1 基 / ``offset`` 0 基。

        Round 90 / 批次 CL：``{"ref":"zone_card",…,"index":2}``（位置形态）与
        ``{"selector":"zone_card",…,"index":2}``（挑牌形态）**共用这一份实现**——
        两种写法都认 ``index``/``offset``、都能写取值表达式、负索引都从尾部数、
        越界都返回 ``None``。以前位置形态只支持 ``_eval_int(index) - 1``。
        """

        if not isinstance(selector, dict) or not zone:
            return None
        index_raw = selector.get('index')
        if index_raw is None:
            offset_raw = selector.get('offset')
            if offset_raw is None:
                # 两种序号都没写：位置形态的旧默认是"第一张"。
                return zone[0]
            index_raw = self._offset_index_expression(offset_raw)
        position = self._selector_index_value(player_id, card, index_raw, context)
        if position < 0:
            position = len(zone) + position + 1
        return zone[position - 1] if 1 <= position <= len(zone) else None

    def _card_play_requirements(self, card: Optional[CardInstance]) -> List[dict]:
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

    def _satisfies_play_requirements(self, player_id: int, card: Optional[CardInstance]):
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
                if len(names) == len(set(names)):
                    continue
                return False, error
            if not isinstance(filter_spec, dict):
                continue
        return True, ''

    def _ocean_sapphire_choice_is_valid(
        self,
        player_id: int,
        source_card: CardInstance,
        choice: Optional[dict],
    ) -> bool:
        if not self._valid_player_id(player_id) or not isinstance(choice, dict):
            return False
        target_id = self._choice_target_from_choice(choice, -1)
        if not self._target_can_be_selected(player_id, target_id, allow_self=True):
            return False
        try:
            selected_iid = int(choice.get('target_instance_id'))
        except (TypeError, ValueError):
            return False
        selected = self.players[player_id].find_hand_card(selected_iid)
        if selected is None:
            return False
        return any(
            getattr(candidate, 'instance_id', None) == selected_iid
            for candidate in self._ocean_sapphire_selectable_attacks(player_id, source_card)
        )

    def _arctic_ruby_selectable_attacks(
        self,
        player_id: int,
        source_card: Optional[CardInstance] = None,
    ) -> List[CardInstance]:
        # Ruby pays half of the selected attack's actual cost, and it pays its
        # own cost first, so that part of the pool is reserved while Ruby is
        # still in hand.
        return self._filter_candidates(
            {
                'zone': 'hand',
                'card_type': 'thorn',
                'require_selectable': True,
                'exclude_self': True,
                'affordable': True,
                'pay_ratio': 0.5,
                'reserve_source_cost': True,
            },
            player_id,
            source_card=source_card,
        )

    def _arctic_ruby_choice_is_valid(
        self,
        player_id: int,
        source_card: CardInstance,
        choice: Optional[dict],
    ) -> bool:
        if not self._valid_player_id(player_id) or not isinstance(choice, dict):
            return False
        try:
            selected_iid = int(choice.get('target_instance_id'))
        except (TypeError, ValueError):
            return False
        selected = self.players[player_id].find_hand_card(selected_iid)
        if selected is None:
            return False
        return any(
            getattr(candidate, 'instance_id', None) == selected_iid
            for candidate in self._arctic_ruby_selectable_attacks(player_id, source_card)
        )

    def can_play_card(self, player_id: int, card: CardInstance) -> Tuple[bool, str]:
        if not self._valid_player_id(player_id):
            return False, "无效玩家"
        from gtn.rules.declared_card_effects import refresh_dynamic_costs
        refresh_dynamic_costs(self)
        ps = self.players[player_id]
        if ps.health <= 0:
            return False, "阵亡玩家无法行动"
        card_def = card.card_def
        if card_def.card_type == 'guard' and not self._has_script_entry(card_def, 'play') and not card_def.effects and not self._card_has_v2_event(card_def, 'on_play'):
            return False, "反制牌只能通过响应机制使用"
        auto_play_actor = getattr(self, '_allow_out_of_turn_auto_play_for', None)
        if self.phase != 'action' or (self.current_player != player_id and auto_play_actor != player_id):
            return False, "不是你的回合"
        immune = self._is_status_immune(player_id)
        if self._action_limit_status_value(player_id, 'attack_blocked', 'attack_blocked', '禁攻') > 0 and card_def.card_type == 'thorn' and not immune:
            return False, "本回合无法使用攻击牌"
        if self._action_limit_status_value(player_id, 'attack_only', 'attack_only', '仅攻击') > 0 and card_def.card_type != 'thorn' and not immune:
            return False, "本回合只能使用攻击牌"
        if self._action_limit_status_value(
            player_id,
            'magic_blocked',
            'magic_blocked',
            '魔力封锁',
            'troll_cards:magic_blocked',
        ) > 0 and card.cost_m > 0 and not immune:
            return False, "本回合无法使用带有魔力消耗的卡牌"
        if ps.shovel_active:
            return False, "链子效果中，无法使用卡牌"
        # Round 7：这三张卡（amulet / acid / ransom_money）的门槛已写进卡数据的
        # ``play_requires``，由下面这一行统一校验（文案由卡数据提供）。
        requirements_ok, requirements_reason = self._satisfies_play_requirements(player_id, card)
        if not requirements_ok:
            return False, requirements_reason
        if not self._card_play_requirements(card):
            # Round 10: only reached by cards without a ``play_requires``
            # declaration (shipped packs all declare it).  The built-in fallback
            # table keeps third party packs that copied the card id working.
            fallback_reason = self._builtin_play_requirement_failure(player_id, card)
            if fallback_reason:
                return False, fallback_reason
        from gtn.rules.formal_logic_runtime import can_play_formal_card
        formal_allowed, formal_reason = can_play_formal_card(self, player_id, card)
        if not formal_allowed:
            return False, formal_reason
        extra_e = self._get_extra_e_for_card(player_id, card)
        total_e = max(0, card.cost_e + extra_e)
        if total_e > ps.elixir:
            return False, f"能量不足（需要{total_e}E，当前{ps.elixir}E）"
        if card.cost_m > ps.magic:
            return False, f"魔力不足（需要{card.cost_m}M，当前{ps.magic}M）"
        return True, ""

    def _get_extra_e_for_card(self, player_id: int, card: CardInstance) -> int:
        ps = self.players[player_id]
        dup_count = self._cards_played_this_turn_count(ps, card)
        extra = 0 if 'symbiosis' in card.flags else dup_count
        if self._card_has_flag(card, 'reduce_extra_e_per_copy'):
            try:
                other_bamboo = sum(
                    1 for c in ps.hand
                    if c is not card and self._card_has_flag(c, 'reduce_extra_e_per_copy')
                )
            except Exception:
                other_bamboo = 0
            extra -= other_bamboo
        # 霜冻的「每 10 层 +1E」现在写在 official_statuses.py 的
        # ``events.on_cost`` 里；自定义状态也能用同一钩子改卡牌消耗。
        extra += self._run_declared_cost_modifiers(player_id, card, 'e')
        return extra

    def _card_local_id_values(self, card_or_def) -> Set[str]:
        values: Set[str] = set()
        if card_or_def is None:
            return values
        for value in (
            getattr(card_or_def, 'def_id', ''),
            getattr(card_or_def, 'id', ''),
            getattr(card_or_def, 'legacy_id', ''),
        ):
            if value:
                values.add(str(value))
        card_def = getattr(card_or_def, 'card_def', None)
        if card_def is not None and card_def is not card_or_def:
            values.update(self._card_local_id_values(card_def))
        resource = getattr(card_def or card_or_def, 'v2_resource', {}) or {}
        if isinstance(resource, dict):
            for key in ('id', 'legacy_id', 'runtime_id'):
                value = resource.get(key)
                if value:
                    values.add(str(value))
        return values

    def _cards_played_this_turn_count(self, ps: PlayerState, card: CardInstance) -> int:
        played = getattr(ps, 'cards_played_this_turn', {}) or {}
        ids = self._card_local_id_values(card)
        if not ids:
            ids = {str(getattr(card, 'def_id', '') or '')}
        total = 0
        for key in ids:
            try:
                total += int(played.get(key, 0) or 0)
            except Exception:
                continue
        return total

    # The name based ``_card_is`` / ``_equipment_is`` predicates were removed in
    # round 5c: every branch below now goes through the data driven
    # ``_card_has_mark`` / ``_equipment_has_mark`` helpers (see
    # ``_card_mark_flag``) and the card package declares ``mark:<card id>``.
    # ``gtn.rules.card_declarations`` keeps its own module level fallbacks for engine
    # objects that do not implement the mark API.
    @staticmethod
    def _card_mark_flag(mark) -> str:
        """Normalize a card mark name to the ``mark:<name>`` flag written by mods.

        Callers pass the stable card id (``void:horn``); a value that already
        carries the ``mark:`` prefix is accepted as is. Names are lowercase so
        the flag survives ``normalize_card_flags`` unchanged.
        """
        text = str(mark or '').strip().lower()
        if not text:
            return ''
        return text if text.startswith('mark:') else 'mark:' + text

    def _card_has_mark(self, card_or_def, mark) -> bool:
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

    def _equipment_has_mark(self, eq, mark) -> bool:
        """Data-mark check for an equipped card (see ``_card_has_mark``)."""
        if eq is None:
            return False
        if self._card_has_mark(getattr(eq, 'card_instance', None), mark):
            return True
        return self._card_has_mark(getattr(eq, 'card_def', None), mark)

    def _card_is(self, card_or_def, *names) -> bool:
        """已废弃的「按名字判定」兼容层（Round 5c 删除后外部调用方仍在用）。

        引擎内部一律走数据驱动的 ``_card_has_mark`` / ``_card_has_flag``，但 GTN-AI 的
        训练采集仍在调 ``engine._card_is(card, "Fusion", "vanilla:fusion")`` —— 线上表现
        就是每局 AI 对局刷 ``AttributeError: 'GameEngine' object has no attribute
        '_card_is'``（提示 ai_training_capture_failed），所以这里保留一个窄兼容层：
        先按 mark 命中，再退回 def_id / 本地 id / 英文名 / 中文名比对（忽略命名空间前缀与大小写）。
        新代码不要再使用；GTN-AI 换用 ``_card_has_mark`` 之后可以再删掉。
        """
        if card_or_def is None or not names:
            return False
        wanted = set()
        for name in names:
            text = str(name or '').strip().lower()
            if not text:
                continue
            wanted.add(text)
            wanted.add(text.split(':')[-1])
        if not wanted:
            return False
        for name in wanted:
            try:
                if self._card_has_mark(card_or_def, name):
                    return True
            except Exception:
                continue
        card_def = getattr(card_or_def, 'card_def', None) or card_or_def
        candidates = set()
        for source in (card_or_def, card_def):
            for key in ('def_id', 'id', 'legacy_id', 'name_en', 'name_cn'):
                value = getattr(source, key, None)
                if value:
                    text = str(value).strip().lower()
                    candidates.add(text)
                    candidates.add(text.split(':')[-1])
        return bool(candidates & wanted)

    # ------------------------------------------------------------------
    # Round 10: declarative reads + engine built-in fallbacks (docs §13.1)
    # ------------------------------------------------------------------
    def _card_flag_or_legacy_mark(self, card_or_def, key: str) -> bool:
        """Card declares the data flag ``key``, else it carries a legacy mark."""
        if self._card_has_flag(card_or_def, key):
            return True
        from gtn.rules.card_declarations import builtin_legacy_marks
        return any(self._card_has_mark(card_or_def, mark) for mark in builtin_legacy_marks(key))

    def _equipment_flag_or_legacy_mark(self, player_id: int, key: str) -> bool:
        """Active equipment attached to ``player_id``: data flag, else legacy marks."""
        if self._has_flag_equipment(player_id, key):
            return True
        from gtn.rules.card_declarations import builtin_legacy_marks
        return self._has_equipment(player_id, *builtin_legacy_marks(key))

    def _legacy_fallback_def_id(self, key: str) -> str:
        from gtn.rules.card_declarations import builtin_legacy_def_id
        return builtin_legacy_def_id(key)

    def _card_property_cap(self, card_or_def, prop: str):
        """Declared ``property_caps`` value for ``prop`` (``None`` when uncapped)."""
        from gtn.rules.card_declarations import card_property_caps
        try:
            cap = card_property_caps(card_or_def).get(str(prop))
        except Exception:
            return None
        return None if cap is None else int(cap)

    def _play_allows_dead_target(self, card: Optional[CardInstance]) -> bool:
        """Card data declares ``request(type:"target", alive_only:false)`` for ``on_play``."""
        if card is None:
            return False
        events = getattr(getattr(card, 'card_def', None), 'v2_events', None) or {}
        if self._effect_tree_allows_dead_target(events.get('on_play')):
            return True
        return self._card_flag_or_legacy_mark(card, 'dead_target_play')

    def _is_target_request_step(self, node) -> bool:
        """``request(type:"target")``（旧 ``request_target``）的节点判定。"""

        if not isinstance(node, dict):
            return False
        if self._effect_type(node) == 'request':
            return self._request_kind_of(node) == 'target'
        return False

    def _effect_tree_allows_dead_target(self, node) -> bool:
        if isinstance(node, dict):
            if self._is_target_request_step(node) and node.get('alive_only') is False:
                return True
            return any(self._effect_tree_allows_dead_target(child) for child in node.values())
        if isinstance(node, (list, tuple)):
            return any(self._effect_tree_allows_dead_target(item) for item in node)
        return False

    def _declared_engine_effect(self, card: Optional[CardInstance]) -> str:
        """Engine handler named by the card data's ``engine_effect`` ritual key."""
        if card is None:
            return ''
        from gtn.rules.card_declarations import engine_effect_handler
        handler = engine_effect_handler(self, card)
        if not handler:
            return ''
        return handler if callable(getattr(self, handler, None)) else ''

    def _builtin_play_requirement_failure(self, player_id: int, card) -> str:
        """Refusal message of the built-in ``play_requires`` fallback, else ``''``."""
        from gtn.rules.card_declarations import BUILTIN_PLAY_REQUIREMENT_FALLBACKS
        for card_id, checker_name, reason in BUILTIN_PLAY_REQUIREMENT_FALLBACKS:
            if not self._card_has_mark(card, card_id):
                continue
            checker = getattr(self, checker_name, None)
            if checker is None:
                continue
            if not checker(player_id, card):
                return reason
        return ''

    def _sewage_destroyable_target_exists(self, player_id: int, card) -> bool:
        """污水门槛：场上（任意玩家）至少存在一件可摧毁装备。"""
        for pid in range(len(self.players)):
            for eq in self.players[pid].equipment:
                if 'indestructible' not in self._effective_card_flags(eq.card_instance):
                    return True
        return False

    def _fission_selectable_attacks_exist(self, player_id: int, card) -> bool:
        """裂变门槛：手中至少有一张可选（非超然）攻击牌。"""
        ps = self.players[player_id]
        return any(
            getattr(c, 'card_type', '') == 'thorn' and self._card_selectable_by_action(c)
            for c in ps.hand
        )

    def _fusion_same_name_pair_exists(self, player_id: int, card) -> bool:
        """聚变门槛：手中存在2张同名可选攻击牌。"""
        ps = self.players[player_id]
        counts: dict = {}
        for c in ps.hand:
            if getattr(c, 'card_type', '') == 'thorn' and self._card_selectable_by_action(c):
                counts[c.def_id] = counts.get(c.def_id, 0) + 1
        return any(n >= 2 for n in counts.values())

    def _mimic_copyable_target_exists(self, player_id: int, card) -> bool:
        """拟态门槛：手中存在另一张可复制（非超然、非唯一）的牌。"""
        ps = self.players[player_id]
        own_instance_id = getattr(card, 'instance_id', None)
        for c in ps.hand:
            if c is card or c.instance_id == own_instance_id:
                continue
            if not self._card_selectable_by_action(c):
                continue
            if 'unique' in self._effective_card_flags(c):
                continue
            return True
        return False

    def _chromosome_selectable_discard_exists(self, player_id: int, card) -> bool:
        """染色体门槛：弃牌堆存在可选（非超然）目标牌。"""
        ps = self.players[player_id]
        return any(self._card_selectable_by_action(c) for c in ps.discard)

    def _equipment_uses_non_stack_rule(self, eq: Optional[EquipmentInstance]) -> bool:
        return card_has_flag(getattr(eq, 'card_instance', None), 'non_stackable')

    def _equipment_sealed_layers(self, eq: Optional[EquipmentInstance]) -> int:
        if eq is None:
            return 0
        try:
            return max(0, int((getattr(eq, 'custom_vars', {}) or {}).get('sewers_sealed', 0) or 0))
        except (TypeError, ValueError):
            return 0

    def _equipment_runtime_active(self, eq: Optional[EquipmentInstance]) -> bool:
        if eq is None or self._equipment_sealed_layers(eq) > 0:
            return False
        custom = getattr(eq, 'custom_vars', {}) or {}
        try:
            skipped_boundary = int(custom.get('_sewers_sealed_skip_boundary', -1) or -1)
            current_boundary = int(getattr(self, '_turn_boundary_id', -2) or -2)
        except (TypeError, ValueError):
            return True
        return skipped_boundary != current_boundary

    def _ensure_non_stack_equipment_order(self, eq: Optional[EquipmentInstance]) -> int:
        if eq is None:
            return 0
        custom = getattr(eq, 'custom_vars', None)
        if not isinstance(custom, dict):
            custom = {}
            eq.custom_vars = custom
        try:
            order = int(custom.get('non_stack_equipped_order', 0) or 0)
        except Exception:
            order = 0
        if order > 0:
            return order
        highest = 0
        for player in getattr(self, 'players', []) or []:
            for candidate in getattr(player, 'equipment', []) or []:
                try:
                    highest = max(highest, int((getattr(candidate, 'custom_vars', {}) or {}).get('non_stack_equipped_order', 0) or 0))
                except Exception:
                    continue
        order = highest + 1
        custom['non_stack_equipped_order'] = order
        return order

    def _non_stack_equipment_is_active(self, eq: Optional[EquipmentInstance]) -> bool:
        """Only the earliest equipped copy of a non-stacking card is active globally."""
        if not self._equipment_runtime_active(eq):
            return False
        if not self._equipment_uses_non_stack_rule(eq):
            return True
        wanted_id = str(getattr(eq, 'def_id', '') or '')
        current_order = self._ensure_non_stack_equipment_order(eq)
        for player in getattr(self, 'players', []) or []:
            for candidate in getattr(player, 'equipment', []) or []:
                if candidate is eq or str(getattr(candidate, 'def_id', '') or '') != wanted_id:
                    continue
                if not self._equipment_uses_non_stack_rule(candidate):
                    continue
                candidate_order = self._ensure_non_stack_equipment_order(candidate)
                if candidate_order < current_order:
                    return False
        return True

    def _suspend_sealed_equipment_passives(self, owner_id: int, eq: EquipmentInstance) -> None:
        if eq is None or not self._valid_player_id(owner_id):
            return
        custom = getattr(eq, 'custom_vars', {}) or {}
        if custom.get('_sewers_sealed_suspended'):
            return
        custom['_sewers_sealed_suspended'] = 1
        eq.custom_vars = custom
        target_id = self._equipment_effect_target_id(eq, owner_id)
        target = self.players[target_id]

        if self._card_has_flag(getattr(eq, 'card_instance', None), 'tracked_max_health_projection'):
            self._remove_jurassic_magic_soil_bonus(eq)
        from gtn.rules.declared_card_effects import apply_equipment_projection
        apply_equipment_projection(self, owner_id, eq, 'suspend')
        if self._card_has_flag(getattr(eq, 'card_instance', None), 'status_immune_equipment'):
            if not self._has_other_pill_targeting(target_id, exclude_eq=eq):
                self._clear_status_immune_aliases(target_id)
        root_layers = max(0, int(custom.get('jungle_root_layers', 0) or 0))
        if root_layers > 0:
            current = self._custom_status_value(target_id, 'jungle:root_status', 'jungle:root', 'root_status')
            self._set_custom_status_alias_group(
                target_id,
                'jungle:root_status',
                ('jungle:root_status', 'jungle:root', 'root_status'),
                max(0, current - root_layers),
            )
        self._apply_prop_snapshot_restore_on_leave(target_id, eq)

        self._refresh_equipment_derived_player_flags(owner_id)
        self._refresh_hand_limit_bonuses()

    def _resume_sealed_equipment_passives(self, owner_id: int, eq: EquipmentInstance) -> None:
        if eq is None or not self._valid_player_id(owner_id):
            return
        custom = getattr(eq, 'custom_vars', {}) or {}
        if not custom.pop('_sewers_sealed_suspended', None):
            return
        eq.custom_vars = custom
        target_id = self._equipment_effect_target_id(eq, owner_id)
        target = self.players[target_id]

        if self._card_has_flag(getattr(eq, 'card_instance', None), 'tracked_max_health_projection'):
            self._apply_jurassic_magic_soil_bonus(eq, target_id)
        from gtn.rules.declared_card_effects import apply_equipment_projection
        apply_equipment_projection(self, owner_id, eq, 'resume')
        if self._card_has_flag(getattr(eq, 'card_instance', None), 'status_immune_equipment'):
            target.custom_statuses = getattr(target, 'custom_statuses', {}) or {}
            target.custom_statuses['status_immune'] = max(
                1,
                int(target.custom_statuses.get('status_immune', 0) or 0),
            )
        root_layers = max(0, int(custom.get('jungle_root_layers', 0) or 0))
        if root_layers > 0:
            current = self._custom_status_value(target_id, 'jungle:root_status', 'jungle:root', 'root_status')
            self._set_custom_status_alias_group(
                target_id,
                'jungle:root_status',
                ('jungle:root_status', 'jungle:root', 'root_status'),
                current + root_layers,
            )

        self._refresh_equipment_derived_player_flags(owner_id)
        self._refresh_hand_limit_bonuses()

    def _apply_sealed_to_equipment(self, owner_id: int, eq: EquipmentInstance, amount: int = 1) -> int:
        if eq is None or not self._valid_player_id(owner_id):
            return 0
        amount = max(0, int(amount or 0))
        current = self._equipment_sealed_layers(eq)
        if amount <= 0:
            return current
        if current <= 0:
            self._suspend_sealed_equipment_passives(owner_id, eq)
        value = current + amount
        eq.custom_vars['sewers_sealed'] = value
        return value

    def _decay_sealed_equipment_for_owner_turn(self, owner_id: int) -> None:
        if not self._valid_player_id(owner_id):
            return
        boundary = int(getattr(self, '_turn_boundary_id', -1) or -1)
        for eq in list(getattr(self.players[owner_id], 'equipment', []) or []):
            layers = self._equipment_sealed_layers(eq)
            if layers <= 0:
                continue
            eq.custom_vars['_sewers_sealed_skip_boundary'] = boundary
            layers -= 1
            if layers > 0:
                eq.custom_vars['sewers_sealed'] = layers
            else:
                eq.custom_vars.pop('sewers_sealed', None)

    def _finish_sealed_equipment_turn_start(self, owner_id: int) -> None:
        if not self._valid_player_id(owner_id):
            return
        boundary = int(getattr(self, '_turn_boundary_id', -1) or -1)
        for eq in list(getattr(self.players[owner_id], 'equipment', []) or []):
            custom = getattr(eq, 'custom_vars', {}) or {}
            try:
                skipped = int(custom.get('_sewers_sealed_skip_boundary', -2) or -2)
            except (TypeError, ValueError):
                skipped = -2
            if skipped != boundary:
                continue
            custom.pop('_sewers_sealed_skip_boundary', None)
            eq.custom_vars = custom
            if self._equipment_sealed_layers(eq) <= 0:
                self._resume_sealed_equipment_passives(owner_id, eq)

    def _mimic_special_cost_for_card(self, target: Optional[CardInstance]) -> int:
        if target is None:
            return 0
        try:
            fusion_extra = max(0, int(getattr(target, 'fusion_level', 1) or 1) - 1)
        except Exception:
            fusion_extra = 0
        try:
            fission_extra = max(0, int(getattr(target, 'fission_level', 1) or 1) - 1)
        except Exception:
            fission_extra = 0
        layered_extra = 0
        for attr in ('swift_value', 'magic_swift_value', 'power_value', 'bonus_damage', 'temp_swift_value', 'temp_heavy_value', 'temp_magic_heavy_value'):
            try:
                layered_extra += max(0, int(getattr(target, attr, 0) or 0))
            except Exception:
                pass
        return int(math.ceil((fusion_extra + fission_extra + layered_extra) / 2))

    def _can_pay_mimic_special_cost(self, player_id: int, target: Optional[CardInstance]) -> bool:
        if not (0 <= player_id < len(self.players)):
            return False
        cost = self._mimic_special_cost_for_card(target)
        return int(getattr(self.players[player_id], 'elixir', 0)) >= cost

    def _pay_mimic_special_cost(self, player_id: int, target: Optional[CardInstance], source_card: Optional[CardInstance] = None) -> bool:
        cost = self._mimic_special_cost_for_card(target)
        if cost <= 0:
            return True
        if not self._can_pay_mimic_special_cost(player_id, target):
            return False
        self._spend_resource(player_id, 'elixir', cost, source_card)
        return True

    def _make_mimic_copy_card(self, target: CardInstance) -> CardInstance:
        copy_card = target.copy()
        copy_card._mimic_copy = True

        def half_layer(value):
            try:
                layer = max(1, int(value or 1))
            except Exception:
                layer = 1
            return max(1, int(math.ceil(layer / 2)))

        copy_card.fusion_level = clamp_card_layer(half_layer(getattr(target, 'fusion_level', 1)))
        copy_card.fusion_multiplier = float(copy_card.fusion_level)
        copy_card.fission_level = clamp_card_layer(half_layer(getattr(target, 'fission_level', 1)))
        copy_card.fission_count = max(0, copy_card.fission_level - 1)
        # 双加数口径修正：复制件的减半层数记**暂时位**——留存位回落到复制件
        # 卡面（打出后恢复卡面层数，与聚变/裂变「进弃牌堆恢复默认」规则一致），
        # 显示为「裂变:卡面+N」。旧行为把减半值记进基线（打出不回落）。
        copy_card.fission_base = clamp_card_layer(
            getattr(getattr(copy_card, 'card_def', None), 'fission_level', 1) or 1
        )
        copy_card.fusion_base = clamp_card_layer(
            getattr(getattr(copy_card, 'card_def', None), 'fusion_level', 1) or 1
        )
        copy_card.power_base = clamp_card_power(
            int(math.ceil(int(getattr(target, 'power_base', 0) or 0) / 2))
        )
        for attr in ('swift_value', 'magic_swift_value', 'power_value', 'bonus_damage', 'temp_swift_value', 'temp_heavy_value', 'temp_magic_heavy_value'):
            try:
                source_value = int(getattr(target, attr, 0) or 0)
                if attr == 'power_value':
                    setattr(copy_card, attr, int(math.ceil(source_value / 2)))
                else:
                    setattr(copy_card, attr, int(math.ceil(max(0, source_value) / 2)))
            except Exception:
                setattr(copy_card, attr, 0)
        if getattr(copy_card, 'swift_value', 0) > 0:
            copy_card.instance_flags.add('swift')
        if getattr(copy_card, 'magic_swift_value', 0) > 0:
            copy_card.instance_flags.add('magic_swift')
        if getattr(copy_card, 'power_value', 0) != 0:
            copy_card.instance_flags.add('power')
        if getattr(copy_card, 'temp_swift_value', 0) > 0:
            copy_card.instance_flags.add('temp_swift')
        if getattr(copy_card, 'temp_heavy_value', 0) > 0:
            copy_card.instance_flags.add('temp_heavy')
        if getattr(copy_card, 'temp_magic_heavy_value', 0) > 0:
            copy_card.instance_flags.add('temp_magic_heavy')
        return copy_card

    def _note_creative_mode_mana_pool(self, player_id: int, source_card: Optional[CardInstance], target: Optional[CardInstance]):
        if not (0 <= player_id < len(self.players)):
            return
        ps = self.players[player_id]
        if not self._player_has_magic_acceleration_setup(player_id):
            return
        if not self._card_has_flag(source_card, 'mimic_special_cost') or not self._card_has_flag(target, 'mimic_special_cost'):
            return
        if 'symbiosis' not in self._effective_card_flags(target):
            return
        ps.custom_vars['achievement_creative_mode_mana_pool'] = 1

    def _iter_player_owned_cards(self, player_id: int):
        if not (0 <= player_id < len(self.players)):
            return
        ps = self.players[player_id]
        for zone in (ps.hand, ps.deck, ps.discard, ps.exile):
            for owned in list(zone or []):
                if isinstance(owned, CardInstance):
                    yield owned
        for equipment in list(ps.equipment or []):
            owned = getattr(equipment, 'card_instance', None)
            if isinstance(owned, CardInstance):
                yield owned

    def _player_owns_card_def(
        self,
        player_id: int,
        def_id: str,
        *,
        excluding_instance_id: Optional[int] = None,
        excluding_card: Optional[CardInstance] = None,
    ) -> bool:
        for owned in self._iter_player_owned_cards(player_id) or ():
            if excluding_card is not None:
                if owned is excluding_card:
                    continue
            elif excluding_instance_id is not None and int(getattr(owned, 'instance_id', -1)) == int(excluding_instance_id):
                continue
            if getattr(owned, 'def_id', None) == def_id:
                return True
        return False

    def _can_normally_acquire_card(self, player_id: int, card: Optional[CardInstance]) -> bool:
        if card is None or 'unique' not in self._effective_card_flags(card):
            return True
        return not self._player_owns_card_def(
            player_id,
            card.def_id,
            excluding_card=card,
        )

    def _forced_unique_copy_needs_penalty(
        self,
        player_id: int,
        copied_card: Optional[CardInstance],
        *,
        source_owned: bool = False,
    ) -> bool:
        if copied_card is None or 'unique' not in self._effective_card_flags(copied_card):
            return False
        return bool(
            source_owned
            or self._player_owns_card_def(
                player_id,
                copied_card.def_id,
                excluding_card=copied_card,
            )
        )

    def _exile_unique_duplicate_grant_void(
        self,
        player_id: int,
        card: CardInstance,
        message: Optional[str] = None,
        *,
        remove_owned: bool = True,
    ) -> bool:
        """2026-10-19 设计：获得唯一牌时若已拥有同名牌——新获得的副本放逐，
        一张虚空加入手中（取代旧规则"保留副本+虚空进牌组/直接没收"）。"""
        if not (0 <= player_id < len(self.players)) or card is None:
            return False
        if remove_owned:
            self._remove_owned_card_instance(player_id, card)
        self._put_card_in_exile(player_id, card, trigger=False)
        from gtn.rules.card_declarations import VOID_CARD_ID
        void_def_id = self._void_resolve_card_def_id(VOID_CARD_ID)
        if not void_def_id or void_def_id not in CARD_DEFS:
            self.log_msg(f"{self.pn(player_id)}已拥有唯一牌{card.name_cn}，新获得的副本被放逐")
            return True
        self.players[player_id].add_to_hand(CardInstance(void_def_id))
        self.log_msg(message or (
            f"{self.pn(player_id)}已拥有唯一牌{card.name_cn}，"
            "新获得的副本被放逐，将1张虚空加入手中"
        ))
        return True

    def _apply_forced_unique_copy_penalty(
        self,
        player_id: int,
        copied_card: Optional[CardInstance],
        *,
        source_owned: bool = False,
        message: Optional[str] = None,
    ) -> bool:
        if not self._forced_unique_copy_needs_penalty(
            player_id,
            copied_card,
            source_owned=source_owned,
        ):
            return False
        # 2026-10-19 设计：不再保留额外副本——副本放逐 + 虚空加入手中。
        return self._exile_unique_duplicate_grant_void(player_id, copied_card, message=message)

    def _add_forced_copy_to_hand(
        self,
        player_id: int,
        copied_card: CardInstance,
        *,
        source_owned: bool = False,
        trigger_enter_hand: bool = True,
    ) -> bool:
        needs_penalty = self._forced_unique_copy_needs_penalty(
            player_id,
            copied_card,
            source_owned=source_owned,
        )
        self.players[player_id].add_to_hand(
            copied_card,
            trigger_enter_hand=trigger_enter_hand,
        )
        if needs_penalty:
            self._apply_forced_unique_copy_penalty(
                player_id,
                copied_card,
                source_owned=True,
            )
        return needs_penalty

    def _remove_owned_card_instance(self, player_id: int, card: CardInstance) -> bool:
        if not (0 <= player_id < len(self.players)):
            return False
        ps = self.players[player_id]
        # 快照复制可能沿用 instance_id。目标对象仍在区域内时必须先按身份移除，
        # 否则会把同编号的原始卡删掉、把真正的重复副本留下来。
        for zone in (ps.hand, ps.deck, ps.discard, ps.exile):
            for index, owned in enumerate(list(zone or [])):
                if owned is card:
                    del zone[index]
                    return True
        for index, equipment in enumerate(list(ps.equipment or [])):
            if getattr(equipment, 'card_instance', None) is card:
                self._cleanup_equipment_derived_effects(player_id, equipment, run_destroy_event=False)
                del ps.equipment[index]
                self._refresh_equipment_derived_player_flags(player_id)
                self._refresh_hand_limit_bonuses()
                return True
        # 选择窗口等流程可能只持有反序列化后的引用，此时再按实例编号定位。
        for zone in (ps.hand, ps.deck, ps.discard, ps.exile):
            for index, owned in enumerate(list(zone or [])):
                if getattr(owned, 'instance_id', None) == getattr(card, 'instance_id', None):
                    del zone[index]
                    return True
        for index, equipment in enumerate(list(ps.equipment or [])):
            owned = getattr(equipment, 'card_instance', None)
            if owned is not None and getattr(owned, 'instance_id', None) == getattr(card, 'instance_id', None):
                self._cleanup_equipment_derived_effects(player_id, equipment, run_destroy_event=False)
                del ps.equipment[index]
                self._refresh_equipment_derived_player_flags(player_id)
                self._refresh_hand_limit_bonuses()
                return True
        return False

    def _enforce_unique_cards_for_player(self, player_id: int, preferred_card: Optional[CardInstance] = None):
        """同名唯一牌在可用区域最多保留一张，多余副本放逐并补偿虚空。

        放逐区是重复副本的处理终点，不参与全局扫描，避免每次结算都重复补偿。
        """
        if not (0 <= player_id < len(self.players)):
            return False
        if preferred_card is None:
            ps = self.players[player_id]
            active_cards = [
                owned
                for zone in (ps.hand, ps.deck, ps.discard)
                for owned in list(zone or [])
                if isinstance(owned, CardInstance)
            ]
            active_cards.extend(
                equipment.card_instance
                for equipment in list(ps.equipment or [])
                if isinstance(getattr(equipment, 'card_instance', None), CardInstance)
            )
            seen_def_ids = set()
            for owned in active_cards:
                if 'unique' not in self._effective_card_flags(owned):
                    continue
                if owned.def_id in seen_def_ids:
                    self._enforce_unique_cards_for_player(player_id, preferred_card=owned)
                else:
                    seen_def_ids.add(owned.def_id)
            return True
        if 'unique' not in self._effective_card_flags(preferred_card):
            return True
        if not self._player_owns_card_def(
            player_id,
            preferred_card.def_id,
            excluding_card=preferred_card,
        ):
            return True
        removed = self._remove_owned_card_instance(player_id, preferred_card)
        if removed:
            self._exile_unique_duplicate_grant_void(player_id, preferred_card, remove_owned=False)
        return not removed

    def _enforce_unique_cards_for_all(self):
        for pid in range(len(self.players)):
            self._enforce_unique_cards_for_player(pid)

    def _refund_pending_choice_cost(self, player_id: int, card: CardInstance):
        ps = self.players[player_id]
        played_count = ps.cards_played_this_turn.get(card.def_id, 1)
        paid_e = max(0, int(getattr(card, '_paid_e_this_play', 0) or 0))
        paid_m = max(0, int(getattr(card, '_paid_m_this_play', getattr(card, 'cost_m', 0)) or 0))
        ps.elixir += paid_e
        ps.magic += paid_m
        remaining_count = max(0, played_count - 1)
        if remaining_count > 0:
            ps.cards_played_this_turn[card.def_id] = remaining_count
        else:
            ps.cards_played_this_turn.pop(card.def_id, None)
        instance_id = int(getattr(card, 'instance_id', 0) or 0)
        if instance_id:
            played_ids = getattr(ps, 'cards_played_this_turn_instance_ids', None)
            if isinstance(played_ids, list):
                for idx in range(len(played_ids) - 1, -1, -1):
                    if int(played_ids[idx] or 0) == instance_id:
                        del played_ids[idx]
                        break

    def _undo_magic_acceleration_after_pending_choice(self, player_id: int, card: Optional[CardInstance] = None):
        ps = self.players[player_id]
        if not self._player_has_magic_acceleration_setup(player_id):
            return
        custom_vars = ps.custom_vars
        card_instance_id = int(getattr(card, 'instance_id', 0) or 0)
        if int(custom_vars.get('setup_magic_acceleration_last_instance_id', -1) or -1) != card_instance_id:
            return
        custom_vars['setup_magic_acceleration_play_count'] = int(
            custom_vars.get('setup_magic_acceleration_last_before', 0) or 0
        )
        gained = max(0, int(custom_vars.get('setup_magic_acceleration_last_gain', 0) or 0))
        custom_vars.pop('setup_magic_acceleration_last_before', None)
        custom_vars.pop('setup_magic_acceleration_last_gain', None)
        custom_vars.pop('setup_magic_acceleration_last_instance_id', None)
        if gained <= 0:
            return
        msg = f"{self.pn(player_id)}【魔力加速】：+1M"
        for idx in range(len(self.log) - 1, -1, -1):
            if self.log[idx] == msg:
                del self.log[idx]
                break
        ps.magic = max(0, ps.magic - gained)

    def _remove_pending_choice_play_log(self, player_id: int, card: CardInstance, play_log_marker: Optional[int] = None):
        if play_log_marker is None:
            return
        expected_play_log = f"{self.pn(player_id)}使用了{card.name_cn}"
        if 0 <= play_log_marker < len(self.log) and str(self.log[play_log_marker]).startswith(expected_play_log):
            del self.log[play_log_marker]

    def _undo_pending_choice_play_side_effects(
        self,
        player_id: int,
        card: CardInstance,
        play_log_marker: Optional[int] = None,
        restore_to_hand: bool = True,
    ):
        ps = self.players[player_id]
        self._remove_pending_choice_play_log(player_id, card, play_log_marker)
        self._undo_magic_acceleration_after_pending_choice(player_id, card)
        if restore_to_hand and ps.find_hand_card(card.instance_id) is None:
            ps.hand.insert(0, card)
        self._refund_pending_choice_cost(player_id, card)

    def _choice_target_from_choice(self, choice: Optional[dict], default: int = -1) -> int:
        if not isinstance(choice, dict):
            return default
        for key in ('target_player', 'target_player_id', 'target_id'):
            if key in choice:
                try:
                    return int(choice.get(key))
                except Exception:
                    return default
        return default

    def _target_can_be_selected(self, player_id: int, target_id: int, allow_self: bool = True,
                                alive_required: bool = True) -> bool:
        if not (0 <= target_id < len(self.players)):
            return False
        if 0 <= player_id < len(self.players):
            blocked_targets = (getattr(self.players[player_id], 'custom_vars', {}) or {}).get(
                'bio_job_application_active', []
            )
            if not isinstance(blocked_targets, list):
                blocked_targets = [blocked_targets]
            try:
                if target_id in {int(pid) for pid in blocked_targets}:
                    return False
            except Exception:
                pass
        if target_id == player_id:
            return bool(allow_self)
        target = self.players[target_id]
        untargetable_active = bool(getattr(target, 'untargetable', False)) and not self._is_status_immune(target_id)
        return (target.health > 0 or not alive_required) and not untargetable_active

    def _choice_request_satisfied(self, effect: Optional[dict], choice: Optional[dict], card: Optional[CardInstance] = None) -> bool:
        if not isinstance(effect, dict):
            return True
        effect_type = self._effect_type(effect)
        params = self._effect_params(effect)
        choice_type = self._choice_type_for_effect(effect, card)
        if choice_type in ('choose_card_from_hand', 'choose_cards_from_hand', 'choose_card_to_discard'):
            current_iid = getattr(card, 'instance_id', None)
            owner_id, _, _ = self._find_card_location(card)
            # Round 40 / 批次 AE-2：``continue_on_cancel`` 的"没有可选牌就跳过窗口"
            # 判定要看**这个取牌窗口的区域拥有者**（本次出牌已选的目标 / ``request``
            # 的 target 选择器），不是出牌者。重构机这类"从目标手牌里选一张"的步骤，
            # 出牌者手牌为空时目标手牌仍可能有牌，窗口不能因此被静默跳过；
            # 目标手牌为空时（旧原子也是）不弹窗、不结算。
            request_owner = self._choice_target_from_choice(choice, -1)
            if not self._valid_player_id(request_owner):
                request_owner = self._choice_target_id_for_request(
                    owner_id if owner_id is not None else 0, effect,
                )
            if self._valid_player_id(request_owner):
                owner_id = request_owner
            owner = self.players[owner_id] if owner_id is not None and 0 <= owner_id < len(self.players) else None
            eligible = [
                hand_card for hand_card in getattr(owner, 'hand', [])
                if getattr(hand_card, 'instance_id', None) != current_iid
                and self._card_selectable_by_action(hand_card)
            ]
            if not eligible and params.get('continue_on_cancel'):
                return True
        if not isinstance(choice, dict):
            return False
        if choice.get('cancelled') and params.get('continue_on_cancel'):
            return True
        request_kind = self._request_kind_any(effect)
        if request_kind == 'target' or choice_type == 'choose_target':
            return self._choice_target_from_choice(choice) >= 0
        if request_kind == 'confirm' or choice_type == 'confirm':
            return any(key in choice for key in ('confirmed', 'accepted'))
        current_iid = getattr(card, 'instance_id', None)
        if current_iid is not None:
            if choice.get('target_instance_id') == current_iid:
                return False
            ids = choice.get('target_instance_ids')
            if isinstance(ids, list) and current_iid in ids:
                return False
        selected_ids = []
        if choice.get('target_instance_id') is not None:
            selected_ids.append(choice.get('target_instance_id'))
        if isinstance(choice.get('target_instance_ids'), list):
            selected_ids.extend(choice.get('target_instance_ids'))
        for instance_id in selected_ids:
            selected_card = self._find_card_by_instance_id(instance_id)
            if selected_card is None or not self._card_selectable_by_action(selected_card):
                return False
        filter_spec = params.get('filter') if isinstance(params, dict) else None
        if isinstance(filter_spec, dict) and filter_spec and request_kind == 'card':
            owner_id, _, _ = self._find_card_location(card)
            if owner_id is None:
                owner_id = int(getattr(self, 'current_player', 0) or 0)
            selected_card = (
                self._find_card_by_instance_id(choice.get('target_instance_id'))
                if choice.get('target_instance_id') is not None
                else None
            )
            if selected_card is None or not self._card_matches_filter(
                selected_card, filter_spec, owner_id, source_card=card
            ):
                return False
        if choice_type == 'choose_same_attacks_from_hand':
            ids = choice.get('target_instance_ids')
            return isinstance(ids, list) and bool(ids)
        if choice_type == 'choose_cards_from_hand':
            ids = choice.get('target_instance_ids')
            if isinstance(ids, list) and bool(ids):
                if self._card_has_flag(card, 'fusion_pair_request'):
                    try:
                        normalized_ids = [int(instance_id) for instance_id in ids]
                    except (TypeError, ValueError):
                        return False
                    if len(normalized_ids) != 2 or len(set(normalized_ids)) != 2:
                        return False
                    selected_cards = [self._find_card_by_instance_id(instance_id) for instance_id in normalized_ids]
                    if any(selected_card is None for selected_card in selected_cards):
                        return False
                    selected_locations = [self._find_card_location(selected_card) for selected_card in selected_cards]
                    selected_owner_ids = {location[0] for location in selected_locations}
                    if len(selected_owner_ids) != 1 or any(location[1] != 'hand' for location in selected_locations):
                        return False
                    source_owner_id, _, _ = self._find_card_location(card)
                    selected_owner_id = next(iter(selected_owner_ids))
                    if source_owner_id is not None and selected_owner_id != source_owner_id:
                        return False
                    if any(selected_card.card_type != 'thorn' for selected_card in selected_cards):
                        return False
                    if selected_cards[0].def_id != selected_cards[1].def_id:
                        return False
                return True
            # Round 84 / 批次 CF：``min_count`` 的缺省**按窗口类型分流**（不是两条路径冲突）：
            # "手牌多选"= 必须选，缺省 1；"牌堆/弃牌堆多选"= 可以一张都不选，缺省 0。
            # 两个默认值都具名了，免得以后再被当成"不一致"来"统一"。
            min_count = self._eval_int(
                0, params.get('min_count', self.MIN_COUNT_DEFAULT_MUST_PICK), card,
                self.MIN_COUNT_DEFAULT_MUST_PICK,
            ) if params else self.MIN_COUNT_DEFAULT_MUST_PICK
            max_count = self._eval_int(0, params.get('max_count', min_count), card, min_count) if params else self.MIN_COUNT_DEFAULT_MUST_PICK
            if min_count <= 0 and isinstance(ids, list):
                return True
            if min_count <= 1 and max_count <= 1 and choice.get('target_instance_id') is not None:
                return True
            return False
        if choice_type == 'choose_cards_from_discard':
            raw_ids = choice.get('target_instance_ids')
            if not isinstance(raw_ids, list):
                return False
            ids = []
            for raw_id in raw_ids:
                try:
                    ids.append(int(raw_id))
                except Exception:
                    return False
            min_count = max(0, self._eval_int(
                0, params.get('min_count', self.MIN_COUNT_DEFAULT_OPTIONAL), card,
                self.MIN_COUNT_DEFAULT_OPTIONAL,
            ))
            max_count = max(min_count, self._eval_int(0, params.get('max_count', len(ids)), card, len(ids)))
            if not (min_count <= len(ids) <= max_count) or len(ids) != len(set(ids)):
                return False
            owner_id, _, _ = self._find_card_location(card)
            if owner_id is None:
                owner_id = int(getattr(self, 'current_player', -1) or 0)
            if not (0 <= owner_id < len(self.players)):
                return False
            selectable_ids = {
                getattr(candidate, 'instance_id', None)
                for candidate in self.players[owner_id].discard
                if self._card_selectable_by_action(candidate)
            }
            return all(instance_id in selectable_ids for instance_id in ids)
        if choice_type == 'choose_ocean_sapphire':
            owner_id, _, _ = self._find_card_location(card)
            if owner_id is None:
                try:
                    selected_iid = int(choice.get('target_instance_id'))
                except (TypeError, ValueError):
                    return False
                selected_card = self._find_card_by_instance_id(selected_iid)
                owner_id, zone_name, _ = self._find_card_location(selected_card)
                if owner_id is None or zone_name != 'hand':
                    return False
            if not self._valid_player_id(owner_id):
                return False
            return self._ocean_sapphire_choice_is_valid(owner_id, card, choice)
        if choice_type == 'choose_arctic_ruby':
            owner_id, zone_name, _ = self._find_card_location(card)
            if owner_id is None or zone_name != 'hand':
                try:
                    selected_iid = int(choice.get('target_instance_id'))
                except (TypeError, ValueError):
                    return False
                selected_card = self._find_card_by_instance_id(selected_iid)
                owner_id, zone_name, _ = self._find_card_location(selected_card)
                if owner_id is None or zone_name != 'hand':
                    return False
            return self._arctic_ruby_choice_is_valid(owner_id, card, choice)
        if choice_type in ('choose_card_from_discard',):
            return choice.get('target_def_id') is not None or choice.get('target_instance_id') is not None
        if choice_type in (
            'choose_attack_from_hand', 'choose_card_from_hand', 'choose_card_to_discard',
            'choose_from_deck', 'choose_from_discard', 'choose_from_exile',
            'choose_equipment', 'choose_enemy_equipment', 'choose_from_enemy_hand',
        ):
            return choice.get('target_instance_id') is not None or choice.get('target_def_id') is not None
        return bool(choice)

    @staticmethod
    def _destroy_equipment_needs_choice(params) -> bool:
        """``destroy_equipment`` 要不要弹"点选一件装备"（Round 31 / 批次 Z）。

        旧 ``destroy_equipment_choice_or_first`` 是"点选 → 数据点名 → 第一件"；
        合并后只有 ``mode:"choice"``（默认）且数据**没有**点名
        ``equipment``/``card`` 时才需要玩家点选，其余模式（self/random/all）
        与点名写法都不弹窗。
        """

        if not isinstance(params, dict):
            return False
        mode = str(params.get('mode', 'choice') or 'choice').strip().lower()
        if mode not in ('choice', 'first', 'chosen', 'selected', 'target'):
            return False
        return params.get('equipment') is None and params.get('card') is None

    def _choice_type_for_effect(self, effect: Optional[dict], card: Optional[CardInstance] = None) -> str:
        if not isinstance(effect, dict):
            return ''
        effect_type = self._effect_type(effect)
        params = self._effect_params(effect)
        if params.get('choice_type'):
            return str(params.get('choice_type'))
        if effect_type == 'request':
            return self._choice_type_for_request(effect, params)
        if effect_type == 'discard_choice_then_draw':
            return 'choose_card_to_discard'
        if effect_type == 'destroy_equipment' and self._destroy_equipment_needs_choice(params):
            # Round 31 / 批次 Z：旧 ``destroy_equipment_choice_or_first`` 的"点选
            # 一件敌方装备"窗口现在挂在规范名上——只有 ``mode:"choice"``（默认）
            # **且**没有点名 ``equipment``/``card`` 时才弹窗；数据点名的那件、
            # ``mode:"self"/"random"/"all"`` 都不弹。
            return 'choose_enemy_equipment'
        if (
            effect_type == 'equipment_op'
            and str(params.get('mode') or '').strip().lower() in ('destroy', 'break', 'smash', '摧毁')
        ):
            # Round 35：同一个窗口也要认伞写法（``mode:"destroy"`` + ``pick``）。
            pick = params.get('pick', params.get('destroy', params.get('destroy_mode', 'choice')))
            if self._destroy_equipment_needs_choice({
                'mode': pick,
                'equipment': params.get('equipment'),
                'card': params.get('card'),
            }):
                return 'choose_enemy_equipment'
        if effect_type == 'choose_from_deck':
            return 'choose_from_deck'
        if effect_type == 'choose_from_discard':
            return 'choose_from_discard'
        if effect_type == 'steal_enemy_card':
            return 'choose_from_enemy_hand'
        return ''

    def _choice_type_for_request(self, effect: Optional[dict], params) -> str:
        """``request`` 伞的 ``type`` → 选择窗口类型（与合并前的三条分支逐字一致）。

        Round 36 / 批次 AD-1：``request_target`` / ``request_card`` /
        ``request_confirm`` / ``choose_from_zone`` 四个旧 op 的 choice_type
        映射合成这一处；窗口类型（AI 自动选牌、对手可见性、2v2 观战都按它
        分流）与合并前保持逐字节一致。
        """

        if not isinstance(params, dict):
            params = {}
        kind = self._request_kind_of(effect)
        if kind == 'target':
            return 'choose_target'
        if kind == 'card':
            if params.get('multi') or params.get('choice_type') == 'choose_cards_from_hand':
                return 'choose_cards_from_hand'
            zone = str(params.get('zone') or '').strip()
            if zone == 'deck':
                return 'choose_from_deck'
            if zone == 'discard':
                return 'choose_from_discard'
            if zone == 'exile':
                return 'choose_from_exile'
            if zone == 'equipment':
                return 'choose_equipment'
            return 'choose_card_from_hand'
        if kind == 'confirm':
            return 'confirm'
        if kind == 'zone':
            # Round 29 / 批次 X：三条取牌原子合并成一条按区域取牌；
            # 选择类型仍旧按区域映射回三兄弟。
            zone = str(params.get('zone') or params.get('from') or 'deck').strip().lower()
            if zone in ('deck', 'discard', 'exile'):
                return f'choose_from_{zone}'
            return 'choose_from_deck'
        return ''

    def _choice_target_id_for_request(self, player_id: int, effect: Optional[dict]) -> Optional[int]:
        if not isinstance(effect, dict):
            return None
        request_type = self._effect_type(effect)
        params = self._effect_params(effect)
        selected_target = self._selected_choice_target(-1)
        if request_type == 'steal_enemy_card' and selected_target >= 0:
            return selected_target
        request_kind = self._request_kind_any(effect)
        if request_kind:
            # 合并前：``request_card`` / ``choose_from_zone`` 默认取自己区域的牌，
            # ``request_target`` / ``request_confirm`` 不在默认表里（返回 None）。
            if request_kind not in ('card', 'zone'):
                return None
            target_id = self._resolve_target(player_id, params.get('target', 'self'))
            if not self._valid_player_id(target_id):
                # Round 40 / 批次 AE-2：取牌窗口必须有具体的"区域拥有者"。
                # ``choice_target`` 这类选择器在出牌前还没有已选目标（客户端
                # 才要弹这个窗口），此前会算出 -1 → 窗口里一张候选牌都没有。
                # 退回出牌者自己，与旧重构机原子"无显式目标时看的是出牌者
                # 手牌"的行为一致（有显式目标的真实出牌不受影响）。
                target_id = player_id
            return target_id
        target_defaults = {
            'destroy_equipment': 'enemy',
            'equipment_op': 'enemy',
            'steal_enemy_card': 'enemy',
        }
        if request_type not in target_defaults:
            return None
        return self._resolve_target(player_id, params.get('target', target_defaults[request_type]))

    def _choice_request_candidate_cards(self, choice_type: str, params, player_id: int,
                                        card: Optional[CardInstance],
                                        target_id: Optional[int]) -> List[CardInstance]:
        """Cards offered by a ``request(type:"card")`` step (``filter`` aware)."""
        filter_spec = params.get('filter') if isinstance(params, dict) else None
        default_owner_id = target_id if self._valid_player_id(target_id) else None
        if isinstance(filter_spec, dict) and filter_spec:
            return self._filter_candidates(
                filter_spec, player_id, source_card=card, default_owner_id=default_owner_id
            )
        if choice_type == 'choose_ocean_sapphire':
            return self._ocean_sapphire_selectable_attacks(player_id, card)
        if choice_type == 'choose_arctic_ruby':
            return self._arctic_ruby_selectable_attacks(player_id, card)
        owner_id = default_owner_id if default_owner_id is not None else player_id
        if not self._valid_player_id(owner_id):
            return []
        return list(self.players[owner_id].hand)

    def _default_auto_target_choice(self, player_id: int, allow_self: bool = True) -> int:
        enemy_id = self._first_auto_attack_target(player_id)
        if enemy_id >= 0:
            return enemy_id
        candidates = []
        for tid in range(len(self.players)):
            if self._target_can_be_selected(player_id, tid, allow_self=allow_self):
                candidates.append(tid)
        return candidates[0] if candidates else -1

    def _first_selectable_card_from_zone(self, player_id: int, target_id: int, zone_name: str, card: Optional[CardInstance] = None) -> Optional[CardInstance]:
        if not self._valid_player_id(target_id):
            return None
        ps = self.players[target_id]
        if zone_name == 'deck':
            zone = ps.deck
        elif zone_name == 'discard':
            zone = ps.discard
        elif zone_name == 'exile':
            zone = ps.exile
        else:
            zone = ps.hand
        current_iid = getattr(card, 'instance_id', None)
        for candidate in list(zone):
            if getattr(candidate, 'instance_id', None) == current_iid:
                continue
            if self._card_selectable_by_action(candidate):
                return candidate
        return None

    def _default_choice_for_pending(self, pending: Optional[dict]) -> Optional[dict]:
        if not isinstance(pending, dict):
            return None
        player_id = int(pending.get('player_id', 0) or 0)
        choice_type = str(pending.get('choice_type', '') or '')
        params = pending.get('choice_params') if isinstance(pending.get('choice_params'), dict) else {}
        card_data = pending.get('card')
        card = CardInstance.from_dict(card_data) if isinstance(card_data, dict) else None
        target_id = pending.get('target_player_id')
        if target_id is None:
            target_id = self._default_auto_target_choice(player_id, allow_self=True)
        try:
            target_id = int(target_id)
        except Exception:
            target_id = -1
        choice: dict = {}
        if target_id >= 0:
            choice.update({'target_player_id': target_id, 'target_player': target_id, 'target_id': target_id})
        if choice_type in ('choose_target',):
            chosen_target = self._default_auto_target_choice(player_id, allow_self=True)
            return {'target_player_id': chosen_target, 'target_player': chosen_target, 'target_id': chosen_target} if chosen_target >= 0 else None
        if choice_type in ('confirm',):
            return {'confirmed': True, 'accepted': True, **choice}
        if choice_type == 'hel_card_suit':
            return {'hel_suit': random.choice(['heart', 'diamond', 'spade', 'club']), **choice}
        if choice_type == 'bio_blood_sugar_mode':
            return {'bio_blood_sugar_mode': random.choice(['electric_target', 'physical_target']), **choice}
        filter_spec = params.get('filter') if isinstance(params, dict) else None
        if isinstance(filter_spec, dict) and filter_spec and choice_type in (
            'choose_card_from_hand', 'choose_attack_from_hand', 'choose_from_enemy_hand',
            'choose_from_deck', 'choose_from_discard', 'choose_from_exile',
        ):
            candidates = self._filter_candidates(
                filter_spec,
                player_id,
                source_card=card,
                default_owner_id=target_id if self._valid_player_id(target_id) else None,
            )
            selected = candidates[0] if candidates else None
            if selected is None:
                return None
            return {'target_instance_id': getattr(selected, 'instance_id', None), **choice}
        if choice_type == 'choose_ocean_sapphire':
            chosen_target = self._default_auto_target_choice(player_id, allow_self=False)
            selected = next(iter(self._ocean_sapphire_selectable_attacks(player_id, card)), None)
            return {'target_player_id': chosen_target, 'target_player': chosen_target, 'target_id': chosen_target, 'target_instance_id': getattr(selected, 'instance_id', None)} if chosen_target >= 0 and selected else None
        if choice_type == 'choose_arctic_ruby':
            selected = next(iter(self._arctic_ruby_selectable_attacks(player_id, card)), None)
            return {'target_instance_id': getattr(selected, 'instance_id', None)} if selected else None
        if choice_type in ('choose_cards_from_hand', 'choose_same_attacks_from_hand'):
            owner_id = player_id
            current_iid = getattr(card, 'instance_id', None)
            max_count = max(1, self._eval_int(player_id, params.get('max_count', params.get('count', 1)), card, 1))
            if choice_type == 'choose_same_attacks_from_hand':
                cards = [c for c in self.players[owner_id].hand if getattr(c, 'instance_id', None) != current_iid and getattr(c, 'card_type', '') == 'thorn' and self._card_selectable_by_action(c)]
            else:
                cards = [c for c in self.players[owner_id].hand if getattr(c, 'instance_id', None) != current_iid and self._card_selectable_by_action(c)]
            ids = [getattr(c, 'instance_id', None) for c in cards[:max_count] if getattr(c, 'instance_id', None) is not None]
            return {'target_instance_ids': ids, **choice}
        if choice_type == 'choose_cards_from_discard':
            max_count = max(0, self._eval_int(
                player_id,
                params.get('max_count', params.get('count', len(self.players[player_id].discard))),
                card,
                len(self.players[player_id].discard),
            ))
            cards = [
                candidate for candidate in self.players[player_id].discard
                if self._card_selectable_by_action(candidate)
            ]
            ids = [
                getattr(candidate, 'instance_id', None)
                for candidate in cards[:max_count]
                if getattr(candidate, 'instance_id', None) is not None
            ]
            return {'target_instance_ids': ids, **choice}
        zone_for_choice = {
            'choose_attack_from_hand': 'hand',
            'choose_card_from_hand': 'hand',
            'choose_card_to_discard': 'hand',
            'choose_from_enemy_hand': 'hand',
            'choose_from_deck': 'deck',
            'choose_from_discard': 'discard',
            'choose_from_exile': 'exile',
        }.get(choice_type)
        if zone_for_choice:
            owner_id = target_id if choice_type in ('choose_from_enemy_hand', 'choose_card_from_hand', 'choose_from_deck', 'choose_from_discard', 'choose_from_exile') and target_id >= 0 else player_id
            selected = self._first_selectable_card_from_zone(player_id, owner_id, zone_for_choice, card)
            if choice_type == 'choose_attack_from_hand' and selected and getattr(selected, 'card_type', '') != 'thorn':
                selected = next((c for c in self.players[owner_id].hand if getattr(c, 'card_type', '') == 'thorn' and self._card_selectable_by_action(c)), None)
            return {'target_instance_id': getattr(selected, 'instance_id', None), **choice} if selected else None
        if choice_type in ('choose_equipment', 'choose_enemy_equipment'):
            # P-30291/GB-386 复发：原版污水的选装备窗口是 choose_equipment 且
            # 目标是"卡的目标"（待选窗口带 target_player_id=对方）。AI 默认答案
            # 之前对 choose_equipment 一律取自己的装备 → 答案指向自己的装备实例，
            # 摧毁步在对方装备区找不到 → "没有可摧毁的装备"。窗口有目标时就
            # 从目标装备区取第一件。
            owner_id = target_id if self._valid_player_id(target_id) else player_id
            if not self._valid_player_id(owner_id):
                return None
            eq = next((eq for eq in self.players[owner_id].equipment if getattr(eq, 'card_instance', None) is not None), None)
            return {'target_instance_id': getattr(getattr(eq, 'card_instance', None), 'instance_id', None), **choice} if eq else None
        return choice or None

    def _queue_card_choice(self, player_id: int, card: CardInstance, choice: Optional[dict] = None,
                           already_paid: bool = False) -> Optional[dict]:
        choice_request = self._get_choice_request(card, choice)
        if choice_request is None:
            return None
        choice_params = self._effect_params(choice_request)
        choice_type = self._choice_type_for_effect(choice_request, card)
        if choice_type == 'choose_target' and isinstance(choice_params, dict):
            allowed = str(choice_params.get('allowed', '') or '').strip().lower()
            if allowed and not any(key in choice_params for key in ('target', 'targets', 'candidates')):
                if allowed in ('any', 'all', 'both'):
                    choice_params = {**choice_params, 'target': 'all', 'include_self': True}
                elif allowed in ('self', 'owner'):
                    choice_params = {**choice_params, 'target': 'self', 'include_self': True}
                elif allowed in ('friendly', 'ally', 'allies'):
                    choice_params = {**choice_params, 'target': 'friendly', 'include_self': True}
                elif allowed in ('enemy', 'enemies', 'opponent', 'opponents'):
                    choice_params = {**choice_params, 'target': 'enemy', 'include_self': False}
        if choice_type == 'choose_target' and not choice_params and (
            self._v2_play_requires_choice_target(card) or self._root_play_requires_owner_target(card)
        ):
            choice_params = {'target': 'all', 'include_self': True, 'alive_only': True}
        prev_choice = getattr(self, '_active_choice', None)
        if isinstance(choice, dict):
            self._active_choice = choice
        try:
            choice_target_id = self._choice_target_id_for_request(player_id, choice_request)
        finally:
            self._active_choice = prev_choice
        if isinstance(choice_params, dict) and self._player_choices_are_uncancellable(player_id):
            # Blinded players must finish every card choice: their cards cannot be
            # cancelled, so hidden information cannot be checked for free.
            choice_params = {**choice_params, 'cancellable': False}
        self._fire_window_open_hook(
            'on_choice_window', player_id, player_id, card,
            window='choice', choice_type=choice_type, def_id=getattr(card, 'def_id', ''),
        )
        self.pending_choice = {
            'card': card.to_dict(),
            'player_id': player_id,
            'choice_type': choice_type,
            'choice_params': choice_params,
            'original_choice': dict(choice) if isinstance(choice, dict) else None,
            'already_paid': bool(already_paid),
            # 本次打出流程中是否已 reveal 隐藏信息（#316/#318：磁铁先看牌
            # 再选抽牌，取消时信息收益无法收回，不能整体撤销白嫖）
            'revealed_hidden': bool(getattr(self, '_pending_play_revealed_hidden', False)),
        }
        if already_paid:
            self.pending_choice['paid_e'] = max(0, int(getattr(card, '_paid_e_this_play', 0) or 0))
            self.pending_choice['paid_m'] = max(0, int(getattr(card, '_paid_m_this_play', getattr(card, 'cost_m', 0)) or 0))
        if choice_target_id is not None:
            self.pending_choice['target_player_id'] = choice_target_id
            if choice_type in (
                'choose_from_enemy_hand', 'choose_card_from_hand',
                'choose_arctic_ruby', 'choose_ocean_sapphire',
            ) and 0 <= choice_target_id < len(self.players):
                hand_cards = self._choice_request_candidate_cards(
                    choice_type, choice_params, player_id, card, choice_target_id
                )
                if not hand_cards:
                    # 反馈 #168：目标区域里没有任何可选牌时，不要排队一个
                    # 空的选择窗口——玩家无从确认，对局会一直卡在那里。
                    # 直接放弃这次排队，让牌自己的步骤（通常已带空区保护）继续。
                    self.pending_choice = None
                    return None
                self.pending_choice['hand_cards'] = self._visible_card_dicts(
                    hand_cards,
                    player_id,
                    choice_target_id,
                    choice_list=True,
                )
        # 反馈 #168（牌堆/弃牌/放逐部分）：区域里没有任何候选牌时同样不排队空窗口，
        # 否则玩家会卡在一个「无从选择」的窗口上。
        # GB-386：equipment 区同样适用——污水指向没装备的目标时不再弹空窗、
        # 不再静默作废，让后续步骤继续（摧毁步自带「没有可摧毁的装备」兜底）。
        zone_name = str((choice_params or {}).get('zone') or '').strip().lower()
        if zone_name in ('deck', 'discard', 'exile', 'equipment'):
            owner_id = choice_target_id if self._valid_player_id(choice_target_id) else player_id
            if self._valid_player_id(owner_id):
                filter_spec = choice_params.get('filter') if isinstance(choice_params, dict) else None
                if isinstance(filter_spec, dict) and filter_spec:
                    zone_cards = self._filter_candidates(
                        filter_spec, player_id, source_card=card, default_owner_id=owner_id,
                    )
                else:
                    zone_cards = self._zone_list(owner_id, 'self', zone_name)
                if not zone_cards:
                    self.pending_choice = None
                    return None
        keep_paid_choice = choice_type == 'magic_salt_reflect'
        if already_paid and not keep_paid_choice:
            self._undo_pending_choice_play_side_effects(player_id, card)
        result = {
            'success': True,
            'needs_choice': True,
            'choice_type': choice_type,
            'choice_params': choice_params,
            'target_player_id': choice_target_id,
            'card': card.to_dict(),
        }
        if choice_type in (
            'choose_from_enemy_hand', 'choose_card_from_hand',
            'choose_arctic_ruby', 'choose_ocean_sapphire',
        ) and choice_target_id is not None and 0 <= choice_target_id < len(self.players):
            hand_cards = self._choice_request_candidate_cards(
                choice_type, choice_params, player_id, card, choice_target_id
            )
            result['hand_cards'] = self._visible_card_dicts(
                hand_cards,
                player_id,
                choice_target_id,
                choice_list=True,
            )
        return result

    def _check_card_response_after_choice(self, player_id: int, card: CardInstance, choice: Optional[dict]) -> Optional[dict]:
        prev_choice = getattr(self, '_active_choice', None)
        prev_preview = getattr(self, '_pending_response_preview', None)
        if isinstance(choice, dict):
            self._active_choice = choice
        # GS-292：无目标选择的出牌（如装备地雷）此前被默认记成"以对手为
        # 目标"，targeted/hand_charge 反制（黄瓜："自己被作为牌目标"）凭空
        # 拿到响应窗。只有 thorn 攻击卡的隐式目标仍是对手，其余记 -1（无人
        # 被作为目标）。
        implicit_target = 1 - player_id if card.card_type == 'thorn' else -1
        response_target_id = self._choice_target_from_choice(choice, implicit_target)
        if not (0 <= response_target_id < len(self.players)):
            response_target_id = implicit_target
        # 2026-10-12 氮气修复：无选择目标但效果写死作用于对手的牌，
        # 反制窗口的目标记为对手（targeted 反制据此获得响应资格）。
        if not (0 <= response_target_id < len(self.players)):
            from gtn.rules.card_declarations import card_declares_opponent_affect
            if card.card_type != 'thorn' and card_declares_opponent_affect(card, player_id):
                response_target_id = 1 - player_id
        secondary_targets = self._secondary_attack_target_ids(card, choice)
        if response_target_id == player_id and 1 - player_id in secondary_targets:
            response_target_id = 1 - player_id
        self._pending_response_preview = {
            'card': card.to_dict(),
            'player_id': player_id,
            'target_player_id': response_target_id,
            'original_choice': choice,
            'is_precision': 'precision' in self._effective_card_flags(card),
        }
        try:
            needs_response = self._check_response_needed(player_id, card)
            if not needs_response:
                needs_response = self._check_precision_response_needed(player_id, card)
        finally:
            self._active_choice = prev_choice
            self._pending_response_preview = prev_preview
        if not needs_response:
            # 反制窗口节奏（真实对局，response_pacing 由房间层开启）：装备牌
            # （root）与隐匿直接结算；其余牌开 2s 纯等待窗——不管对手有没有
            # 反制都停 2s，不泄露时序信息，到点由 app 层结算。
            # GS-282：对手 0E 且 0M 时付不出任何反制牌（资源是公开信息，
            # 跳过不泄露时序），纯等待窗直接免除；仅 0E 仍等（可能有纯 M
            # 消耗的反制牌）。
            opponent = self.players[1 - player_id]
            opp_no_resources = (
                int(getattr(opponent, 'elixir', 0) or 0) <= 0
                and int(getattr(opponent, 'magic', 0) or 0) <= 0
            )
            if (
                getattr(self, 'response_pacing', False)
                and getattr(card, 'card_type', '') != 'root'
                and not self._card_blocks_response(card)
                and not opp_no_resources
            ):
                self.pending_response = {
                    'card': card.to_dict(),
                    'player_id': player_id,
                    'target_player_id': response_target_id,
                    'original_choice': choice,
                    'is_precision': 'precision' in self._effective_card_flags(card),
                    'bio_pre_play_snapshot': getattr(card, '_bio_pre_play_snapshot', None),
                    'paid_e': self._actual_card_elixir_cost(card),
                    'paid_m': max(0, int(getattr(card, '_paid_m_this_play', getattr(card, 'cost_m', 0)) or 0)),
                    'forced_wait': True,
                    'forced_deadline': time.time() + self.FORCED_WAIT_SECONDS,
                }
                return {'success': True, 'needs_response': True, 'card': card.to_dict()}
            return None
        self._fire_window_open_hook(
            'on_response_window', player_id, response_target_id, card,
            window='response', def_id=getattr(card, 'def_id', ''),
        )
        pending = {
            'card': card.to_dict(),
            'player_id': player_id,
            'target_player_id': response_target_id,
            'original_choice': choice,
            'is_precision': 'precision' in self._effective_card_flags(card),
            'bio_pre_play_snapshot': getattr(card, '_bio_pre_play_snapshot', None),
            'paid_e': self._actual_card_elixir_cost(card),
            'paid_m': max(0, int(getattr(card, '_paid_m_this_play', getattr(card, 'cost_m', 0)) or 0)),
        }
        if getattr(self, 'response_pacing', False):
            pending['forced_wait'] = False
            pending['window_deadline'] = time.time() + self.FORCED_RESPONSE_WINDOW_SECONDS
        self.pending_response = pending
        return {'success': True, 'needs_response': True, 'card': card.to_dict()}

    def resolve_forced_response(self) -> dict:
        """结算 2s 强制等待窗：无人可反制，到点直接执行被卡住的出牌。"""
        pending = self.pending_response
        if not isinstance(pending, dict) or not pending.get('forced_wait'):
            return {'success': False, 'error': '没有待结算的强制反制窗口'}
        self.pending_response = None
        player_id = int(pending['player_id'])
        card = restore_pending_play_card(pending)
        choice = pending.get('original_choice')
        result = self._execute_card_effect(player_id, card, choice)
        return self._after_response_result(player_id, result)

    def play_card(self, player_id: int, card_instance_id: int, choice: Optional[dict] = None) -> dict:
        ps = self.players[player_id]
        card = ps.find_hand_card(card_instance_id)
        if card is None:
            return {'success': False, 'error': '卡牌不在手中'}
        is_forced_auto_play = (
            getattr(self, '_allow_out_of_turn_auto_play_for', None) == player_id
            or getattr(self, '_auto_resolve_choices_for', None) == player_id
        )
        if is_forced_auto_play and self._forced_auto_play_blocked(player_id):
            return {'success': False, 'error': '眩晕时无法自动打出卡牌'}
        if card.def_id == ERROR_CARD_ID:
            ps.remove_hand_card(card_instance_id)
            return {'success': True, 'card': card.to_dict(), 'ignored': True}
        if self.pending_response is not None:
            return {'success': False, 'error': '等待反制响应'}
        if getattr(self, 'pending_v2_ui', None) is not None:
            return {'success': False, 'error': 'Waiting for mod UI response'}
        choice, forced_target_id = self._apply_forced_target_choice(player_id, card, choice)
        auto_choice_mode = getattr(self, '_auto_resolve_choices_for', None) == player_id
        auto_no_cost = getattr(self, '_auto_play_no_cost_for', None) == player_id
        if auto_choice_mode and self._card_needs_choice(card) and not self._choice_satisfies_request(card, choice):
            choice_request = self._get_choice_request(card, choice)
            choice_params = self._effect_params(choice_request)
            choice_target_id = self._choice_target_id_for_request(player_id, choice_request)
            preview_pending = {
                'card': card.to_dict(),
                'player_id': player_id,
                'choice_type': self._choice_type_for_effect(choice_request, card),
                'choice_params': choice_params,
                'target_player_id': choice_target_id,
                'original_choice': dict(choice) if isinstance(choice, dict) else None,
            }
            generated_choice = self._default_choice_for_pending(preview_pending)
            if isinstance(generated_choice, dict):
                choice = {**(choice or {}), **generated_choice}
        card_flags = self._effective_card_flags(card)
        if self._ocean_spikeball_should_boost(player_id, card):
            card_flags.update({'precision', 'wide_strike'})
        if card.card_type == 'thorn' and 'wide_strike' not in card_flags:
            target_id = self._choice_target_from_choice(choice, 1 - player_id)
            if not self._target_can_be_selected(
                player_id,
                target_id,
                allow_self=(
                    self.reality_cancel_target_restrictions()
                    or 'self_target' in card_flags
                    or forced_target_id == target_id
                ),
            ):
                return {'success': False, 'error': '没有可选中的玩家'}
            # 操纵现实（事件20·鲁莽攻击）：所有卡强制与上次目标不同——相同则
            # 改指另一名可选中玩家（1v1 即改指自己，自指限制已取消）。
            if (
                self.reality_forces_distinct_target()
                and isinstance(choice, dict)
                and self._choice_target_from_choice(choice, -1) >= 0
            ):
                last_target = self.reality_last_target(player_id)
                if last_target is not None and int(last_target) == int(target_id):
                    alternatives = [
                        index for index in range(len(self.players))
                        if index != target_id
                        and self._target_can_be_selected(player_id, index, allow_self=True)
                    ]
                    if alternatives:
                        target_id = alternatives[0]
                        self.log_msg(f'{self.pn(player_id)}的操纵现实：目标强制改为{self.pn(target_id)}')
                self.reality_record_last_target(player_id, target_id)
            # Preserve the attack target across a later card/equipment picker.
            # Picker payloads also carry target_player_id for the zone owner.
            choice = dict(choice or {})
            choice['target_player'] = target_id
            choice['target_player_id'] = target_id
            choice['target_id'] = target_id
        elif 'wide_strike' not in card_flags and (self._v2_play_requires_choice_target(card) or self._root_play_requires_owner_target(card)):
            target_id = self._choice_target_from_choice(choice, -1)
            allow_dead_target = self._play_allows_dead_target(card)
            if target_id >= 0 and not self._target_can_be_selected(
                player_id,
                target_id,
                allow_self=True,
                alive_required=not allow_dead_target,
            ):
                return {'success': False, 'error': '没有可选中的玩家'}
        can_play, reason = self.can_play_card(player_id, card)
        if not can_play:
            if not (auto_no_cost and ('能量不足' in reason or '魔力不足' in reason)):
                return {'success': False, 'error': reason}
        input_result = request_card_play_input(self, player_id, card, choice)
        if input_result is not None:
            return input_result
        committed, choice = commit_card_play(self, player_id, card, choice, no_cost=auto_no_cost)
        if not committed:
            return {'success': False, 'error': '移出手牌失败'}
        response_result = self._check_card_response_after_choice(player_id, card, choice)
        if response_result:
            return response_result
        result = self._execute_card_effect(player_id, card, choice)
        ps.custom_vars['void_last_played_def_id'] = getattr(card, 'def_id', '')
        ps.custom_vars.pop('void_current_previous_def_id', None)
        self._enforce_unique_cards_for_all()
        return result

    def _check_response_needed(self, player_id: int, card: CardInstance) -> bool:
        flags = self._effective_card_flags(card)
        if 'precision' in flags:
            return False
        if self._card_blocks_response(card):
            return False
        # GS-292：与 _check_card_response_after_choice 同口径——无目标选择的
        # 出牌不再默认视为以对手为目标（装备类 root 的 targeted 反制窗来源）。
        implicit_target = 1 - player_id if card.card_type == 'thorn' else -1
        target_id = self._choice_target_from_choice(getattr(self, '_active_choice', None), implicit_target)
        secondary_targets = self._secondary_attack_target_ids(card, getattr(self, '_active_choice', None))
        targets_opponent = target_id == 1 - player_id or 1 - player_id in secondary_targets
        if not targets_opponent and card.card_type != 'thorn':
            from gtn.rules.card_declarations import card_declares_opponent_affect
            targets_opponent = card_declares_opponent_affect(card, player_id)
        from gtn.rules.card_declarations import card_applies_hand_charge
        if targets_opponent and card_applies_hand_charge(card):
            if any(
                self._can_pay_counter_card(1 - player_id, c)
                and c.card_def.response_trigger == 'hand_charge'
                and self._counter_card_can_counter_pending(1 - player_id, c)
                for c in self.players[1 - player_id].hand
            ):
                return True
        if card.card_type == 'thorn' and 'wide_strike' not in flags and target_id == player_id and not targets_opponent:
            return False
        opp = self.players[1 - player_id]
        if targets_opponent:
            for c in opp.hand:
                if (
                    self._can_pay_counter_card(1 - player_id, c)
                    and c.card_def.response_trigger == 'targeted'
                    and self._counter_card_can_counter_pending(1 - player_id, c)
                ):
                    return True
        if any(
            self._can_pay_counter_card(1 - player_id, c)
            and c.card_def.response_trigger == 'any'
            and self._counter_card_can_counter_pending(1 - player_id, c)
            for c in opp.hand
        ):
            return True
        if card.card_type == 'thorn':
            for c in opp.hand:
                if self._can_pay_counter_card(1 - player_id, c) and c.card_def.response_trigger == 'thorn' and self._counter_card_can_counter_pending(1 - player_id, c):
                    return True
        if card.card_type == 'bloom':
            for c in opp.hand:
                if self._can_pay_counter_card(1 - player_id, c) and c.card_def.response_trigger == 'bloom' and self._counter_card_can_counter_pending(1 - player_id, c):
                    return True
        if card.card_type == 'root':
            for c in opp.hand:
                if self._can_pay_counter_card(1 - player_id, c) and c.card_def.response_trigger == 'root' and self._counter_card_can_counter_pending(1 - player_id, c):
                    return True
        if card.card_type == 'guard':
            for c in opp.hand:
                if self._can_pay_counter_card(1 - player_id, c) and c.card_def.response_trigger == 'guard' and self._counter_card_can_counter_pending(1 - player_id, c):
                    return True
        if self._would_destroy_equipment(card):
            for c in opp.hand:
                if self._can_pay_counter_card(1 - player_id, c) and c.card_def.response_trigger == 'equipment_destroy' and self._counter_card_can_counter_pending(1 - player_id, c):
                    return True
        if self._would_heal(card):
            for c in opp.hand:
                if self._can_pay_counter_card(1 - player_id, c) and c.card_def.response_trigger == 'heal' and self._counter_card_can_counter_pending(1 - player_id, c):
                    return True
        return False

    def _check_precision_response_needed(self, player_id: int, card: CardInstance) -> bool:
        flags = self._effective_card_flags(card)
        if 'precision' not in flags:
            return False
        if self._card_blocks_response(card):
            return False
        target_id = self._choice_target_from_choice(getattr(self, '_active_choice', None), 1 - player_id)
        secondary_targets = self._secondary_attack_target_ids(card, getattr(self, '_active_choice', None))
        if target_id != 1 - player_id and 1 - player_id not in secondary_targets:
            return False
        opp = self.players[1 - player_id]
        for c in opp.hand:
            # 设计 9.22：精准牌也能被 targeted 反制（氮气修复）。
            if self._can_pay_counter_card(1 - player_id, c) and c.card_def.response_trigger in ('thorn', 'targeted'):
                return True
        return False

    def _can_pay_counter_card(self, player_id: int, card: CardInstance) -> bool:
        if not (0 <= player_id < len(self.players)) or card is None:
            return False
        ps = self.players[player_id]
        return int(getattr(card, 'cost_e', 0) or 0) <= int(ps.elixir or 0) and int(getattr(card, 'cost_m', 0) or 0) <= int(ps.magic or 0)

    def _is_magic_antimatter_card(self, card: Optional[CardInstance]) -> bool:
        return self._card_has_flag(card, 'magic_antimatter')

    def _pending_response_would_be_lethal_for(self, player_id: int) -> bool:
        return prediction.pending_response_would_be_lethal_for(self, player_id)

    def _counter_card_can_counter_pending(self, player_id: int, counter_card: CardInstance) -> bool:
        if getattr(getattr(counter_card, 'card_def', None), 'response_trigger', '') == 'equipment_destroy':
            pending = self.pending_response or getattr(self, '_pending_response_preview', None) or {}
            played_card_data = pending.get('card')
            try:
                played_card = (
                    CardInstance.from_dict(played_card_data)
                    if isinstance(played_card_data, dict)
                    else None
                )
                source_id = int(pending.get('player_id', -1))
            except (TypeError, ValueError, KeyError):
                return False
            if played_card is None:
                return False
            eligible_owners = self._equipment_destroy_response_player_ids(
                source_id,
                played_card,
                pending.get('original_choice'),
            )
            return player_id in eligible_owners
        if self._is_magic_antimatter_card(counter_card):
            pending = self.pending_response or getattr(self, '_pending_response_preview', None) or {}
            try:
                source_id = int(pending.get('player_id', -1))
            except Exception:
                source_id = -1
            return source_id != player_id and self._pending_response_would_be_lethal_for(player_id)
        return True

    def _would_destroy_equipment(self, card: CardInstance) -> bool:
        return self._card_has_flag(card, 'destroys_equipment')

    def _equipment_owner_has_imminent_destruction(
            self,
            owner_id: int,
            *,
            target_instance_id=None,
            destroy_all: bool = False) -> bool:
        """Return whether this action will actually destroy this owner's equipment."""
        if not self._valid_player_id(owner_id):
            return False
        owner = self.players[owner_id]
        candidates = select_equipment_destruction_targets(
            owner.equipment, target_instance_id=target_instance_id, destroy_all=destroy_all,
        )
        if not candidates:
            return False

        return next(iter_unprotected_equipment(owner, candidates), None) is not None

    def _equipment_destroy_response_player_ids(
            self,
            player_id: int,
            card: Optional[CardInstance],
            choice: Optional[dict] = None) -> List[int]:
        if card is None or not self._would_destroy_equipment(card):
            return []
        if self._card_has_flag(card, 'destroys_all_equipment'):
            return [
                owner_id for owner_id in range(len(self.players))
                if self._equipment_owner_has_imminent_destruction(
                    owner_id,
                    destroy_all=True,
                )
            ]

        target_id = self._choice_target_from_choice(choice, 1 - player_id)
        if not self._valid_player_id(target_id):
            return []
        target_instance_id = (
            choice.get('target_instance_id') if isinstance(choice, dict) else None
        )
        return [target_id] if self._equipment_owner_has_imminent_destruction(
            target_id,
            target_instance_id=target_instance_id,
        ) else []

    def _would_heal(self, card: CardInstance) -> bool:
        if card is None:
            return False
        if getattr(card.card_def, 'heal', 0):
            return True
        for effect in list(self._play_effects_for_card(card) or []) + list(self._v2_play_steps_for_card(card) or []):
            if not isinstance(effect, dict):
                continue
            effect_type = self._effect_type(effect)
            if effect_type in ('heal', 'lifesteal_damage'):
                return True
            # Round 42 / 批次 AF：``lifesteal_damage`` 已经下沉成
            # ``deal_damage`` + ``health_op(mode:"heal")`` 两步，所以伞原子写法
            # 也要认——否则"这张牌会回血"的判定（反治疗响应窗口）会在迁移后
            # 悄悄失效。``health_op`` 的其它 mode（lose/set/swap/fatal）不算治疗。
            if effect_type in ('health_op', 'heal_op'):
                mode = str(effect.get('mode') or effect.get('action') or 'heal').strip().lower()
                if mode in ('heal', '治疗', '回复', ''):
                    return True
        return False

    def handle_response(self, responder_id: int, card_instance_id: Optional[int]) -> dict:
        if self.pending_response is None:
            return {'success': False, 'error': '没有待响应的操作'}
        pending = self.pending_response
        pending_damage_prediction = self._simulate_pending_response_damage(responder_id, None) if card_instance_id is not None else {'total': 0, 'parts': []}
        self.pending_response = None
        player_id = pending['player_id']
        card = restore_pending_play_card(pending)
        choice = pending.get('original_choice')
        if card_instance_id is not None:
            responder = self.players[responder_id]
            counter_card = responder.find_hand_card(card_instance_id)
            if counter_card is None:
                return self._after_response_result(player_id, self._execute_card_effect(player_id, card, choice))
            counter_cost_e = int(getattr(counter_card, 'cost_e', 0) or 0)
            counter_cost_m = int(getattr(counter_card, 'cost_m', 0) or 0)
            if counter_cost_e > responder.elixir or counter_cost_m > responder.magic:
                return self._after_response_result(player_id, self._execute_card_effect(player_id, card, choice))
            can_respond = False
            played_card_def = card.card_def
            previous_response_preview = getattr(self, '_pending_response_preview', None)
            self._pending_response_preview = pending
            try:
                counter_is_eligible = self._counter_card_can_counter_pending(
                    responder_id,
                    counter_card,
                )
            finally:
                self._pending_response_preview = previous_response_preview
            if not counter_is_eligible:
                can_respond = False
            elif played_card_def.card_type == 'thorn' and counter_card.card_def.response_trigger == 'thorn':
                can_respond = True
            elif played_card_def.card_type == 'bloom' and counter_card.card_def.response_trigger == 'bloom':
                can_respond = True
            elif played_card_def.card_type == 'root' and counter_card.card_def.response_trigger == 'root':
                can_respond = True
            elif counter_card.card_def.response_trigger == 'targeted' and responder_id == pending.get('target_player_id'):
                can_respond = True
            elif counter_card.card_def.response_trigger == 'any':
                can_respond = True
            elif self._would_heal(card) and counter_card.card_def.response_trigger == 'heal':
                can_respond = True
            elif self._would_destroy_equipment(card) and counter_card.card_def.response_trigger == 'equipment_destroy':
                can_respond = True
            elif counter_card.card_def.response_trigger == 'hand_charge':
                from gtn.rules.card_declarations import card_applies_hand_charge
                can_respond = (
                    responder_id == pending.get('target_player_id')
                    and card_applies_hand_charge(card)
                )
            if not can_respond:
                return self._after_response_result(player_id, self._execute_card_effect(player_id, card, choice))
            self._spend_resource(responder_id, 'elixir', counter_cost_e, counter_card)
            self._spend_resource(responder_id, 'magic', counter_cost_m, counter_card)
            counter_removed = responder.remove_hand_card(card_instance_id)
            if counter_removed is None:
                return self._after_response_result(player_id, self._execute_card_effect(player_id, card, choice))
            return resolve_accepted_counter(
                self,
                player_id=player_id, responder_id=responder_id, responder=responder,
                card=card, counter=counter_removed, pending=pending, choice=choice,
                pending_damage_prediction=pending_damage_prediction,
                after_counter_card=self._counter_card_after_resolution,
            )
        return self._after_response_result(player_id, self._execute_card_effect(player_id, card, choice))

    def _counter_card_after_resolution(self, responder_id: int, counter_removed) -> None:
        """响应结算完成后的反制牌收尾（2026-10-12 氮气修复）：
        标记 mark:ocean:nitro 的牌获得1层暂时沉重（本牌，非下一张牌；
        下次打出费用+1，打出后清除——等效费用 4,5,5,5…）。
        必须在响应结算/reset 之后执行，否则会被 reset_card_after_play 清掉。"""
        try:
            if 'mark:ocean:nitro' in (
                getattr(counter_removed.card_def, 'flags', set()) or set()
            ):
                counter_removed.temp_heavy_value = (
                    max(0, int(getattr(counter_removed, 'temp_heavy_value', 0) or 0)) + 1
                )
                counter_removed.instance_flags.add('temp_heavy')
                self.log_msg(
                    f"{counter_removed.name_cn}获得1层暂时沉重（下次打出费用+1）"
                )
        except Exception:
            pass

    def _after_response_result(self, player_id: int, result: dict) -> dict:
        self._enforce_unique_cards_for_all()
        self._bio_drain_auto_play_queue()
        if (
            not self.game_over
            and self.phase == 'action'
            and self.current_player == player_id
            and self.pending_response is None
            and self.pending_choice is None
            and not getattr(self, 'pending_v2_ui', None)
        ):
            if (
                bool(getattr(self, '_turn_boundary_active', False))
                and getattr(self, '_turn_start_auto_settlement_player', None) == player_id
            ):
                self._continue_turn_start_auto_settlement(player_id)
                return result
            if isinstance(self.players[player_id].custom_vars.get('arctic_ready_queue'), list):
                self._run_arctic_ready_cards_turn_start(player_id)
                if self.pending_response is not None or self.pending_choice is not None or getattr(self, 'pending_v2_ui', None):
                    return result
            self._continue_honey_control_if_needed(player_id)
        return result

    def _prediction_damage_parts_from_log(self, log_start: int, target_id: int) -> List[int]:
        return _prediction_outcome.damage_parts_for_target(self, log_start, target_id)

    def _simulate_pending_response_damage(self, responder_id: int, card_instance_id: Optional[int] = None,
                                          include_outcome: bool = False) -> dict:
        return prediction.simulate_pending_response_damage(
            self, responder_id, card_instance_id, include_outcome=include_outcome,
        )

    def _prediction_outcome_snapshot(self) -> dict:
        return _prediction_outcome.snapshot_players(self)

    def _prediction_name_map(self) -> dict:
        return _prediction_outcome.snapshot_name_map(self)

    def _prediction_drive_pending(self, player_id: int, max_steps: int = 40) -> None:
        prediction.drive_pending_prediction(self, player_id, max_steps)

    def _prediction_extract_outcome(self, log_start: int, before: dict, name_to_pid: dict, spent: Optional[dict] = None) -> dict:
        return _prediction_outcome.extract_outcome(self, log_start, before, name_to_pid, spent)

    _PREDICTION_HIDDEN_ZONES = frozenset({'hand', 'deck'})
    _PREDICTION_SAFE_ZONE_TARGETS = frozenset({'self', 'source', 'owner', 'me'})

    def _prediction_reads_hidden_filtered_zone(self, player_id: int, card: CardInstance) -> bool:
        return prediction.reads_hidden_filtered_zone(self, card)

    def _predict_play_from_owned_snapshot(self, player_id: int, card_instance_id: int, choice: Optional[dict]) -> dict:
        if type(self) is not GameEngine:
            return self.simulate_card_play_prediction(player_id, card_instance_id, choice)
        return prediction.simulate_owned_card_play(self, player_id, card_instance_id, choice)

    def simulate_card_play_prediction(self, player_id: int, card_instance_id: int, choice: Optional[dict] = None) -> dict:
        return prediction.simulate_card_play(self, player_id, card_instance_id, choice)

    def build_response_damage_prediction(self, responder_id: int, counter_cards=None) -> dict:
        return prediction.build_response_damage_prediction(self, responder_id, counter_cards)

    def _execute_counter_effect(self, responder_id: int, counter_card: CardInstance, original_card: CardInstance,
                                original_player_id: Optional[int] = None, pending_damage_prediction: Optional[dict] = None):
        ps = self.players[responder_id]
        opp = self.players[1 - responder_id]
        response_target_id = original_player_id if original_player_id is not None else 1 - responder_id
        from gtn.rules.card_declarations import response_resolution_declaration
        resolution = response_resolution_declaration(counter_card)
        if self._card_has_v2_event(counter_card.card_def, 'on_response'):
            self._run_v2_card_event(
                responder_id,
                counter_card,
                'on_response',
                {'target_player': response_target_id},
                {
                    'event': 'response',
                    'source_id': responder_id,
                    'target_id': response_target_id,
                    'response_target_id': response_target_id,
                    'defender_id': responder_id,
                    'target_player_explicit': True,
                    'original_card_instance_id': getattr(original_card, 'instance_id', None),
                    'original_card_def_id': getattr(original_card, 'def_id', ''),
                    'original_card': original_card,
                    'incoming_damage': int((pending_damage_prediction or {}).get('total') or 0),
                    'first_damage': int((pending_damage_prediction or {}).get('first_hit') or ((pending_damage_prediction or {}).get('parts') or [0])[0] or 0),
                    'first_hit_damage': int((pending_damage_prediction or {}).get('first_hit') or ((pending_damage_prediction or {}).get('parts') or [0])[0] or 0),
                    'damage_amount': int((pending_damage_prediction or {}).get('total') or 0),
                    'incoming_damage_parts': list((pending_damage_prediction or {}).get('parts') or []),
                },
            )
        elif self._has_script_entry(counter_card.card_def, 'response'):
            self._run_effect_list(
                responder_id,
                counter_card,
                self._get_script_effects(counter_card.card_def, 'response'),
                None,
                {'event': 'response', 'source_id': responder_id, 'target_id': response_target_id},
            )
        elif counter_card.card_def.effects:
            counter_effects = [e for e in counter_card.card_def.effects
                               if (isinstance(e, dict) and e.get('type', '').startswith('counter_'))
                               or (isinstance(e, str) and e.startswith('counter_'))]
            for effect in counter_effects:
                if isinstance(effect, str):
                    eff_type = effect
                    params = {}
                    log = ''
                else:
                    eff_type = effect.get('type', '')
                    params = effect.get('params', {})
                    log = effect.get('log', '')
                handler = getattr(self, f'_atomic_{eff_type}', None)
                if handler:
                    handler(responder_id, counter_card, params, log, None, 'counter')
        if resolution.get('exile_responded'):
            original_card.instance_flags.add('exile')
        if resolution.get('negate_responded'):
            original_card.instance_flags.add('ocean_nitro_negated')
        if resolution.get('negate_responded') or resolution.get('exile_responded'):
            log_template = resolution.get('log')
            if isinstance(log_template, str) and log_template:
                self.log_msg(self._format_step_log(
                    log_template,
                    source=self.pn(responder_id),
                    target=self.pn(response_target_id),
                    name=getattr(counter_card, 'name_cn', ''),
                ))
        reset_card_after_play(counter_card)
        if 'exile' in counter_card.flags:
            self._put_card_in_exile(responder_id, counter_card)
        else:
            self._discard_card(ps, counter_card)
        self._note_achievement_play(responder_id, counter_card)
        self._dispatch_card_event('card_used', responder_id, counter_card,
                                  target_id=response_target_id)

    def _clamp_response_props(self, responder_id: int, snapshot: Optional[dict]) -> None:
        """Clamp response-granted props back to their pre-response value.

        Counter cards such as Bubble hand the responder a buff that must not
        protect them from the very card they countered; the declaration lists
        those props in ``on_response.resolution.clamp_responder_props``.
        """
        if not snapshot or not (0 <= responder_id < len(self.players)):
            return
        if self._is_status_immune(responder_id):
            return
        responder = self.players[responder_id]
        for prop, value in snapshot.items():
            current = int(getattr(responder, prop, 0) or 0)
            setattr(responder, prop, min(current, int(value)))

    def _discard_card(self, ps, card: CardInstance):
        reset_card_for_discard(card)
        ps.discard.append(card)
        if getattr(self, 'v2_event_hooks', None):
            # Round 61 / 批次 AY：``on_card_discarded``——牌真正进入弃牌堆时触发一次
            # （``_discard_card`` 是所有弃牌的汇聚点：出牌结算、弃手牌、洗牌等都在这里）。
            # ``vars`` 带 ``card``/``def_id``/``owner``，``event_value`` = 卡定义 id。
            self._run_v2_event_hooks(
                'on_card_discarded',
                {
                    'source_player': ps.player_id,
                    'target_player': ps.player_id,
                    'vars': {'card': card, 'def_id': getattr(card, 'def_id', ''),
                             'owner': ps.player_id},
                    'current_action': {'def_id': getattr(card, 'def_id', '')},
                },
                getattr(card, 'def_id', ''),
            )
        from gtn.rules.formal_logic_runtime import on_card_discarded as formal_logic_card_discarded
        formal_logic_card_discarded(
            self,
            ps.player_id,
            card,
            during_play=getattr(self, '_formal_logic_current_play_card', None) is card,
        )
        self._note_achievement_card_discarded(ps.player_id, card)
        try:
            self._note_achievement_enemy_card_total(ps.player_id)
        except Exception:
            pass

    def _is_void_antimatter(self, card: Optional[CardInstance]) -> bool:
        return self._card_has_flag(card, 'void_antimatter')

    def _note_equipment_equipped(self, owner_id: int, eq) -> None:
        """Dispatch the equipment-entry hook after the equipment joins its owner’s zone."""

        if eq is None or not getattr(self, 'v2_event_hooks', None):
            return
        card = getattr(eq, 'card_instance', None)
        self._run_v2_event_hooks(
            'on_equipment_equipped',
            {
                'source_player': owner_id,
                'target_player': owner_id,
                'vars': {'equipment': eq, 'def_id': getattr(card, 'def_id', ''),
                         'owner': owner_id},
                'current_action': {'def_id': getattr(card, 'def_id', '')},
            },
            getattr(card, 'def_id', ''),
        )

    def _put_card_in_exile(self, owner_id: int, card: Optional[CardInstance], trigger: bool = True):
        if card is None or not self._valid_player_id(owner_id):
            return
        ps = self.players[owner_id]
        already_exiled = card in ps.exile
        if not already_exiled:
            ps.exile.append(card)
        if trigger and not already_exiled:
            self._handle_card_exiled(owner_id, card)
        if not already_exiled and getattr(self, 'v2_event_hooks', None):
            # Round 62 / 批次 AZ：``on_card_exiled``——牌真正进入放逐区时触发一次
            # （``_put_card_in_exile`` 是所有放逐的汇聚点；重复放逐同一张不重复触发）。
            # ``vars`` 带 ``card``/``def_id``/``owner``，``event_value`` = 卡定义 id。
            self._run_v2_event_hooks(
                'on_card_exiled',
                {
                    'source_player': owner_id,
                    'target_player': owner_id,
                    'vars': {'card': card, 'def_id': getattr(card, 'def_id', ''),
                             'owner': owner_id},
                    'current_action': {'def_id': getattr(card, 'def_id', '')},
                },
                getattr(card, 'def_id', ''),
            )

    def _handle_card_exiled(self, owner_id: int, card: CardInstance):
        if self._is_void_antimatter(card):
            for target_id in self._resolve_targets(owner_id, 'all_others'):
                self.deal_attack_damage(target_id, 10, 1, attacker_id=owner_id, source_card=card)

    def _record_ocean_active_discard(self, player_id: int, amount: int = 1):
        self._note_active_discard(player_id, amount)

    def _discard_card_and_note(self, owner_id: int, card: CardInstance,
                               count_as_active_discard: bool = True):
        """把一张牌放进弃牌堆，并按需记一次"主动弃牌"。

        Round 27（丢弃族语义统一）：``move_to_discard`` 与
        ``discard_hand_by_paid_e``（以及被拆掉的 ``discard`` /
        ``random_discard_from_hand`` 的数据化替代写法）都走这一条路径——
        "入弃牌堆"与"记账"共用同一份实现、同一个顺序（先入堆、再记账，
        与旧 ``discard`` / ``random_discard_from_hand`` 逐字一致）。
        """
        self._discard_card(self.players[owner_id], card)
        if count_as_active_discard:
            self._note_active_discard(owner_id, 1)

    def _note_active_discard(self, player_id: int, amount: int = 1, enabled: bool = True):
        """Record "this player actively discarded a hand card".

        Every generic discard step funnels through here (ocean payoffs read the
        ``ocean_active_discards`` custom var); data steps can opt out by passing
        ``count_as_active_discard: false``.
        """
        if not enabled or not self._valid_player_id(player_id):
            return
        try:
            current = self._read_active_discards(player_id)
            self.players[player_id].custom_vars['ocean_active_discards'] = max(0, current + int(amount))
        except Exception:
            pass

    def _read_active_discards(self, player_id: int) -> int:
        """Read side of :meth:`_note_active_discard` - the single accessor for the counter."""
        if not self._valid_player_id(player_id):
            return 0
        try:
            return max(0, int(self.players[player_id].custom_vars.get('ocean_active_discards', 0) or 0))
        except Exception:
            return 0


    def _execute_card_effect_half_damage(self, player_id: int, card: CardInstance,
                                         choice: Optional[dict] = None,
                                         dodge_target_id: Optional[int] = None) -> dict:
        self.log_msg(f"{self.pn(player_id)}的精准牌被闪避反制，伤害减半！")
        self.halve_next_attack = True
        self._halve_next_attack_target_id = dodge_target_id
        self._suppress_next_precision_dodge_log = True
        try:
            result = self._execute_card_effect(player_id, card, choice)
        finally:
            self.halve_next_attack = False
            self._halve_next_attack_target_id = None
            self._suppress_next_precision_dodge_log = False
        return result

    def _magic_nazar_counter_player_ids(self, player_id: int, card: Optional[CardInstance] = None,
                                        choice: Optional[dict] = None) -> List[int]:
        return [1 - player_id] if len(self.players) == 2 else []

    def resolve_choice(self, player_id: int, choice: dict) -> dict:
        if self.pending_choice is None:
            return {'success': False, 'error': '没有待选择操作'}
        pending = self.pending_choice
        try:
            pending_player_id = int(pending.get('player_id', player_id))
        except (TypeError, ValueError):
            pending_player_id = -1
        if pending_player_id != int(player_id):
            return {'success': False, 'error': '不是你的选择操作'}
        # 操纵现实（事件7）：三选一抽牌窗口——重抽或定选。
        if pending.get('kind') == 'reality_draw':
            return self._resolve_reality_draw_choice(player_id, pending, choice)
        choice_type = pending.get('choice_type', '')
        if pending.get('bio_dna_turn_start'):
            if int(pending.get('player_id', -1)) != int(player_id):
                return {'success': False, 'error': '不是你的选择操作'}
            return self._bio_resolve_dna_choice(player_id, pending, choice)
        if choice_type == 'foresight_replace':
            return resolve_foresight_choice(self, player_id, choice)
        if choice_type == 'reorder_deck':
            return resolve_deck_reorder(self, player_id, pending, choice)
        card = CardInstance.from_dict(pending['card'])
        ps = self.players[player_id]
        choice_cancelled = choice_is_cancelled(choice)
        if choice_type == 'choose_ocean_sapphire' and not choice_cancelled:
            live_card = ps.find_hand_card(card.instance_id)
            if live_card is None:
                return {'success': False, 'error': '蓝宝石已不在手中，请取消后重试'}
            if not self._ocean_sapphire_choice_is_valid(player_id, live_card, choice):
                return {'success': False, 'error': '蓝宝石的目标或攻击牌已失效，请重新选择'}
            can_play, reason = self.can_play_card(player_id, live_card)
            if not can_play:
                return {'success': False, 'error': reason}
            card = live_card
        if choice_type == 'choose_arctic_ruby' and not choice_cancelled:
            live_card = ps.find_hand_card(card.instance_id)
            if live_card is None:
                return {'success': False, 'error': '红宝石已不在手中，请重新选择'}
            if not self._arctic_ruby_choice_is_valid(player_id, live_card, choice):
                return {'success': False, 'error': '费用不足或所选攻击牌已失效，请重新选择'}
            can_play, reason = self.can_play_card(player_id, live_card)
            if not can_play:
                return {'success': False, 'error': reason}
            card = live_card
        pending_params = pending.get('choice_params') if isinstance(pending.get('choice_params'), dict) else {}
        pending_filter = pending_params.get('filter')
        if isinstance(pending_filter, dict) and pending_filter and not choice_cancelled:
            # Data driven picker: the submitted card must still match the very
            # same filter the candidates were built with.
            try:
                selected_iid = int(choice.get('target_instance_id'))
            except (TypeError, ValueError):
                selected_iid = -1
            selected_card = self._find_card_by_instance_id(selected_iid)
            if selected_card is None or not self._card_matches_filter(
                selected_card, pending_filter, player_id, source_card=card
            ):
                return {'success': False, 'error': '所选牌已失效，请重新选择'}
        self.pending_choice = None
        if choice_type == 'magic_salt_reflect':
            self.pending_choice = None
            if choice_cancelled or not (isinstance(choice, dict) and (choice.get('confirmed') or choice.get('accepted'))):
                return {'success': True, 'cancelled': True}
            params = pending.get('choice_params') or {}
            # Round 47 / 批次 AK：窗口由 ``on_event(response:"reflect")`` 声明，
            # 确认时的参数（来源名 / 伤害类型 / 战报模板）存在 ``response_spec``
            # （``choice_params`` 之外的私有键，不进客户端载荷）；
            # 老窗口（没有该键）走同一份默认值，行为逐字不变。
            response_spec = pending.get('response_spec') if isinstance(pending.get('response_spec'), dict) else {}
            try:
                owner_id = int(params.get('owner_id', player_id))
                attacker_id = int(params.get('attacker_id', -1))
                target_id = int(params.get('target_id', owner_id))
                damage = int(params.get('damage', 0) or 0)
            except Exception:
                return {'success': False, 'error': '魔法盐反伤失败'}
            if not self._valid_player_id(owner_id) or not self._valid_player_id(attacker_id) or damage <= 0:
                return {'success': False, 'error': '魔法盐反伤失败'}
            cost_m = max(0, int(params.get('cost_m', 1) or 0))
            owner = self.players[owner_id]
            if owner.magic < cost_m:
                self.log_msg(f"{self.pn(owner_id)}的{params.get('title') or '魔法盐'}魔力不足")
                return {'success': True, 'not_enough_magic': True}
            if cost_m > 0:
                owner.magic -= cost_m
            ratio = float(params.get('ratio', 0.5) or 0.5)
            reflect = int(math.ceil(damage * ratio))
            if reflect <= 0:
                return {'success': True}
            dealt = self._deal_direct_damage(
                attacker_id,
                reflect,
                str(response_spec.get('source_text') or '魔法盐反伤'),
                target_id,
                damage_type=str(response_spec.get('damage_type') or DAMAGE_TYPE_PHYSICAL),
                damage_tag=str(response_spec.get('damage_tag') or DAMAGE_TAG_PHYSICAL),
            )
            if dealt > 0:
                self.log_msg(self._format_step_log(
                    response_spec.get('log'),
                    owner=self.pn(owner_id),
                    attacker=self.pn(attacker_id),
                    target=self.pn(attacker_id),
                    cost_m=cost_m,
                    amount=dealt,
                    damage=damage,
                    reflect=reflect,
                ) or f"{self.pn(owner_id)}消耗{cost_m}M，魔法盐对{self.pn(attacker_id)}反弹{dealt}D")
            self._enforce_unique_cards_for_all()
            return {'success': True, 'reflected': dealt}
        if choice_cancelled:
            if (pending.get('choice_params') or {}).get('cancellable') is False:
                self.pending_choice = pending
                return {'success': False, 'error': '此选择不能取消'}
            reveals_hidden = bool(pending.get('revealed_hidden')) or (
                str(pending.get('choice_type', '')) in ('choose_card_from_hand', 'choose_from_enemy_hand')
                and pending.get('hand_cards') is not None
                and int(pending.get('target_player_id', player_id)) != int(player_id)
            )
            if reveals_hidden:
                # #316/#318：选牌窗展示的是对方手牌（或流程已 reveal）——
                # 信息收益收不回，整体撤销等于免费看牌。取消改为「费用照扣、
                # 牌留在手中」直接收尾：主费按卡面结算并写战报，效果不再继续。
                dup_count = ps.cards_played_this_turn.get(card.def_id, 0)
                extra_e = self._get_extra_e_for_card(player_id, card)
                total_e = max(0, int(getattr(card, 'cost_e', 0) or 0) + extra_e)
                total_m = max(0, int(getattr(card, 'cost_m', 0) or 0))
                self._spend_resource(player_id, 'elixir', total_e, card)
                self._spend_resource(player_id, 'magic', total_m, card)
                ps.cards_played_this_turn[card.def_id] = dup_count + 1
                if ps.find_hand_card(card.instance_id) is None:
                    ps.hand.insert(0, card)
                self.log_msg(f"{self.pn(player_id)}取消了{card.name_cn}，{card.name_cn}留在手中")
                return {'success': True, 'cancelled': True}
            else:
                if pending.get('already_paid'):
                    try:
                        card._paid_e_this_play = int(pending.get('paid_e', getattr(card, '_paid_e_this_play', 0)) or 0)
                        card._paid_m_this_play = int(pending.get('paid_m', getattr(card, '_paid_m_this_play', getattr(card, 'cost_m', 0))) or 0)
                    except Exception:
                        pass
                    self._undo_pending_choice_play_side_effects(
                        player_id,
                        card,
                        play_log_marker=pending.get('play_log_marker'),
                    )
                elif ps.find_hand_card(card.instance_id) is None:
                    ps.hand.insert(0, card)
                return {'success': False, 'cancelled': True, 'error': '选择已取消'}
        if isinstance(choice, dict):
            original_choice = pending.get('original_choice') if isinstance(pending.get('original_choice'), dict) else {}
            original_target_id = self._choice_target_from_choice(original_choice, -1)
            if original_target_id >= 0:
                # A sub-choice may identify the owner of the displayed zone as
                # target_player_id. It must not replace the card's effect target.
                choice['target_player'] = original_target_id
                choice['target_player_id'] = original_target_id
                choice['target_id'] = original_target_id
            elif 'target_player_id' not in choice and pending.get('target_player_id') is not None:
                choice['target_player_id'] = pending.get('target_player_id')
        choice, _ = self._apply_forced_target_choice(player_id, card, choice)
        self._run_v2_play_hook('before_play_card', player_id, card, choice)
        if getattr(self, 'pending_v2_ui', None) is not None:
            return {'success': True, 'needs_v2_ui': True, 'card': card.to_dict()}
        self._prepare_ocean_spikeball_for_play(player_id, card)
        choice = self._prepare_desert_play_state(player_id, card, choice)
        if (
            not pending.get('already_paid')
            and self._card_needs_choice(card)
            and not self._choice_satisfies_request(card, choice)
        ):
            # The card still has to ask another question: pay when the last
            # choice is answered instead of paying here and refunding a moment
            # later (a refund re-runs the after-payment hooks).
            queued = self._queue_card_choice(player_id, card, choice, already_paid=False)
            if queued:
                return queued
        if not pending.get('already_paid'):
            dup_count = ps.cards_played_this_turn.get(card.def_id, 0)
            extra_e = self._get_extra_e_for_card(player_id, card)
            total_e = max(0, card.cost_e + extra_e)
            card._paid_e_this_play = int(total_e)
            card._paid_m_this_play = int(card.cost_m)
            self._spend_resource(player_id, 'elixir', total_e, card)
            self._spend_resource(player_id, 'magic', card.cost_m, card)
            ps.cards_played_this_turn[card.def_id] = dup_count + 1
            if getattr(card, 'card_type', '') == 'thorn':
                ps.achievement_played_thorn = True
            hand_card = ps.find_hand_card(card.instance_id)
            if hand_card:
                ps.remove_hand_card(card.instance_id)
            ps.cards_played_this_turn_instance_ids.append(int(getattr(card, 'instance_id', 0) or 0))
            card._bio_pre_play_snapshot = card.to_dict()
            self._bio_after_card_payment(player_id, card)
            self._apply_magic_acceleration_after_play(player_id, card)
            self._prepare_ocean_charge_for_play(card)
            self._atomic_charge_self_damage(player_id, card, {}, '', choice, {'target_id': player_id})
            self._trigger_card_target_reactions(player_id, card, choice)
        if self._card_needs_choice(card) and not self._choice_satisfies_request(card, choice):
            result = self._execute_card_effect(player_id, card, choice)
            self._enforce_unique_cards_for_all()
            return result
        card._play_was_countered_this_play = False
        if pending.get('keep_paid') and self._card_has_flag(card, 'defer_play_log_until_choice'):
            self._remove_pending_choice_play_log(
                player_id,
                card,
                play_log_marker=pending.get('play_log_marker'),
            )
        response_result = self._check_card_response_after_choice(player_id, card, choice)
        if response_result:
            return response_result
        result = self._execute_card_effect(player_id, card, choice)
        self._enforce_unique_cards_for_all()
        return result


    # Round 32 / 批次 AA：被动声明族的旧名保留在这里只为兼容外部读取（引擎内部
    # 一律走 ``_fatal_declaration_kind``，它同时认 ``health_op(mode:"fatal")``）。
    PASSIVE_EFFECT_TYPES = {'on_fatal_set_health_exile', 'on_fatal_invincible_then_die'}


    def _atomic_log(self, player_id, card, params, log, choice, context):
        if self._step_silent(params, log):
            return
        msg = log if log else params.get('msg', params.get('message', ''))
        msg = self._step_text_value(player_id, card, msg)
        if not msg:
            return
        msg = str(msg)
        amount = self._eval_int(player_id, params.get('amount', 0), card, 0)
        # ``target`` lets converted data print the affected player instead of
        # the caster (e.g. "玩家2获得4层流血").
        log_target_id = player_id
        if params.get('target') is not None:
            resolved_target = self._resolve_target(player_id, params.get('target'))
            if self._valid_player_id(resolved_target):
                log_target_id = resolved_target
        # Round 49 / 批次 AM：``total`` 是独立的可选字段（默认等于 ``amount``），
        # 供"总量摊到每张牌"这类文案同时打印 {total} 与 {amount}。
        total = self._eval_int(player_id, params.get('total', amount), card, amount)
        # Round 49 / 批次 AM：文案渲染与 v2 运行时**同一份实现**
        # （``mod_runtime_v2._format_message``）——以前这里用
        # ``msg.format(p=…, name=…)``，任何 ``{target}``/``{amount}`` 占位符都会
        # 抛 KeyError（引擎原生路径里的嵌套体因此拿不到战报，只能留一行
        # "模组执行出现了一个意外错误"）。已知字段集合不变，认不出的占位符
        # 原样保留（与运行时路径一致）。
        from mod_runtime_v2 import _format_message
        live_context = context if isinstance(context, dict) else {}
        if not live_context:
            active = getattr(self, '_active_effect_context', None)
            live_context = active if isinstance(active, dict) else {}
        log_context = dict(live_context)
        binding = dict(log_context.get('vars') or {})
        binding.setdefault('p', player_id + 1)
        binding.setdefault('total', total)
        binding.setdefault('amount', amount)
        if card is not None:
            binding.setdefault('name', getattr(card, 'name_cn', ''))
        log_context['vars'] = binding
        text = _format_message(
            msg, log_context, engine=self, card=card, amount=amount,
            target=params.get('target'),
        )
        self.log_msg(self._format_step_log(
            text, target=self.pn(log_target_id), source=self.pn(player_id),
            amount=amount, count=amount, total=total,
        ))












    def _atomic_reveal(self, player_id, card, params, log, choice, context):
        return reveal_cards(self, player_id, card, params, log, choice, context)

    _reveal_enemy_hand_payload = reveal_enemy_hand

    _reveal_hand_cards_payload = reveal_hand_cards

    def _move_card_steal_payload(self, player_id, card, params, log, choice, context):
        # Round 33 / 批次 AB：``move_card(mode:"steal")`` 的实现体（旧
        # ``steal_enemy_card``）——从对手手牌里拿一张进自己手牌，选择来源
        # （``choice.target_instance_id``）与"夺取失败"战报逐字一致。
        ps = self.players[player_id]
        target_id = self._choice_target_from_choice(choice, -1) if isinstance(choice, dict) else -1
        if target_id < 0 and isinstance(context, dict):
            try:
                target_id = int(context.get('target_id', -1))
            except Exception:
                target_id = -1
        if target_id < 0:
            target_id = self._resolve_target(player_id, params.get('target', 'enemy'))
        if not (0 <= target_id < len(self.players)):
            self.log_msg(log or f"{self.pn(player_id)}夺取失败")
            self._clear_hand_reveal_for_player(player_id)
            return
        opp = self.players[target_id]
        if choice and 'target_instance_id' in choice:
            target = opp.find_hand_card(choice['target_instance_id'])
            if not self._card_visible_to_player(target, player_id, target_id) or not self._card_selectable_by_action(target):
                target = None
            if target and ps.can_add_to_hand():
                opp.hand.remove(target)
                ps.add_to_hand(target)
                self.log_msg(log or f"{self.pn(player_id)}从{self.pn(target_id)}手牌中获得1张牌")
            else:
                self.log_msg(log or f"{self.pn(player_id)}夺取失败")
        else:
            self.log_msg(log or f"{self.pn(player_id)}未选择要夺取的牌")

        self._clear_hand_reveal_for_player(player_id)

    def _request_zone_payload(self, player_id, card, params, log, choice, context):
        """``request(type:"zone")`` 的实现体（旧 ``choose_from_zone``）。

        Round 29 / 批次 X：从牌堆 / 弃牌堆 / 放逐区"选一张进手牌"的三条原子合并成一条。
        Round 36 / 批次 AD-1：改名进请求伞的私有实现体，参数面与实现逐字未动。

        覆盖 ``choose_from_deck`` / ``choose_from_discard`` / ``choose_from_exile``：
        ``zone`` 选区域（默认 ``deck``）。三段实现逐条搬过来，区别原样保留：

        * 牌堆：``choice.target_instance_id`` 命中即取；没命中且写了 ``selector``
          时回落到选择器命中的第一张；``choice.target_def_id`` 走 ``by_id`` 选择器。
        * 弃牌堆：与牌堆同构，取到的牌额外打 ``symbiosis`` 标记（旧实现写死）；
          ``target_instance_id`` 失败时不回落选择器。
        * 放逐区：只认 ``choice.target_def_id``（旧实现如此）。

        取牌都要过 ``_card_selectable_by_action`` 与手牌上限（``can_add_to_hand``）。
        """
        zone = str(params.get('zone', params.get('from', 'deck')) or 'deck').strip().lower()
        zone = {'draw': 'deck', 'draw_pile': 'deck', 'discard_pile': 'discard',
                'exile_pile': 'exile', 'banished': 'exile'}.get(zone, zone)
        if zone not in ('deck', 'discard', 'exile'):
            return
        ps = self.players[player_id]
        pile = getattr(ps, zone)
        zone_label = {'deck': '牌堆', 'discard': '弃牌堆', 'exile': '放逐区'}[zone]
        add_symbiosis = zone == 'discard'
        selector = params.get('selector')
        if isinstance(selector, dict):
            matched = [c for c in self._match_card_selector(player_id, pile, selector, card) if self._card_selectable_by_action(c)]
            if self.debug_selector_log:
                self.log_msg(f"选择器命中({zone_label})：{len(matched)}")
        if choice and 'target_instance_id' in choice and zone != 'exile':
            target = next((c for c in pile if c.instance_id == choice['target_instance_id']), None)
            if target is None and isinstance(selector, dict) and zone == 'deck':
                matched = [c for c in self._match_card_selector(player_id, pile, selector, card) if self._card_selectable_by_action(c)]
                target = matched[0] if matched else None
            if target and not self._card_selectable_by_action(target):
                target = None
            if target and ps.can_add_to_hand():
                pile.remove(target)
                if add_symbiosis:
                    target.instance_flags.add('symbiosis')
                ps.add_to_hand(target)
                if log:
                    self.log_msg(log)
            else:
                self.log_msg(log or f"{self.pn(player_id)}从{zone_label}取牌失败")
        elif choice and 'target_def_id' in choice:
            sel = {'selector': 'by_id', 'id': choice['target_def_id']}
            matched = [c for c in self._match_card_selector(player_id, pile, sel, card) if self._card_selectable_by_action(c)]
            target = matched[0] if matched else None
            if target is None and isinstance(selector, dict) and zone == 'discard':
                matched2 = [c for c in self._match_card_selector(player_id, pile, selector, card) if self._card_selectable_by_action(c)]
                target = matched2[0] if matched2 else None
            if target and self._card_selectable_by_action(target) and ps.can_add_to_hand():
                pile.remove(target)
                if add_symbiosis:
                    target.instance_flags.add('symbiosis')
                ps.add_to_hand(target)
                if log:
                    self.log_msg(log)
            else:
                self.log_msg(log or f"{self.pn(player_id)}从{zone_label}取牌失败")
        else:
            self.log_msg(log or f"{self.pn(player_id)}未选择牌")

    # Round 32 / 批次 AA：``set_health`` 已并入 ``health_op(mode:"set")``
    # （见 ``_atomic_health_op`` 的 ``set`` 分支，上限截断逐字保留）。

    # Round 103 / 批次 DD（反馈 #177）：``_atomic_player_status_layers`` 已删除——
    # 无法选中走 ``status_op(status:"untargetable")``、无敌走 ``status_op(status:"invincible")``、
    # 「无法出牌」走 ``player_prop_change(property:"shovel_active")``；旧名进 REMOVED_ATOMIC_OPS。
    def _equipment_op_armor_payload(self, player_id, card, params, log, choice, context):
        # Round 33 / 批次 AC：``equipment_op(mode:"armor")`` 的实现体
        # Round 33 / 批次 AC：``equipment_op(mode:"armor")`` 的实现体
        # （旧 ``add_equipment_armor``：给装备/护甲加值）。
        target_id = self._resolve_target(player_id, params.get('target', 'self'))
        if not (0 <= target_id < len(self.players)):
            return
        amount = self._eval_int(player_id, params.get('amount', 1), card, 1)
        changed = 0
        for eq in list(getattr(self.players[target_id], 'equipment', []) or []):
            if 'indestructible' in eq.card_instance.flags:
                continue
            eq.armor = max(0, int(getattr(eq, 'armor', 0) or 0)) + amount
            changed += 1
        if changed > 0:
            self.log_msg(log or f"{self.pn(target_id)}的所有装备获得{amount}层装备护甲")

    # Round 31 / 批次 Z：``destroy_current_equipment`` 已并入
    # ``destroy_equipment(mode:"self")``（见那一条的 ``_find_equipment_owner_of_card``）。
    # 两个旧名的差异只是"全场按实例 id 找" vs "只看自己"，合并后先做前者、
    # 再回落后者，对同一张装备牌结果一致。

    # Round 32 / 批次 AA：``equip_reduce_draw`` 已并入 ``draw`` 的
    # ``modifiers:[{"type":"sluggish","amount":N,"target":...}]``（旧的
    # ``equip_reduce_own_draw`` / ``equip_reduce_enemy_draw`` 两个名字
    # Round 24 就已经指向它）。

    # Round 32 / 批次 AA：``on_fatal_invincible_then_die`` /
    # ``on_fatal_set_health_exile`` 已并入 ``health_op(mode:"fatal", kind:...)``
    # （见 ``_atomic_health_op`` 的 ``fatal`` 分支）。它们是**被动声明**：声明本身
    # 只点灯/播报，真正的触发时点仍在 ``_check_yggdrasil`` / ``_has_fatal_prevention``
    # 里，所以那两处按 ``_fatal_declaration_kind`` 识别新写法。
    FATAL_EXILE = 'exile'
    FATAL_INVINCIBLE_DIE = 'invincible_die'

    @classmethod
    def _fatal_declaration_kind(cls, effect_type, params=None) -> str:
        """把"致命伤被动声明"的任意写法归一成 ``exile`` / ``invincible_die``。

        Round 32 / 批次 AA 之后规范写法是
        ``{"op":"health_op","mode":"fatal","kind":"exile"}``；两个旧名（以及
        ``counter_set_invincible_then_die`` 这类历史声明）继续被认出来，免得
        历史效果表/第三方包在被动识别处被当成普通步骤。
        """

        name = str(effect_type or '')
        if name == 'on_fatal_set_health_exile':
            return cls.FATAL_EXILE
        if name == 'on_fatal_invincible_then_die':
            return cls.FATAL_INVINCIBLE_DIE
        if name != 'health_op':
            return ''
        params = params if isinstance(params, dict) else {}
        mode = str(params.get('mode') or '').strip().lower()
        kind = str(params.get('kind') or '').strip().lower()
        if mode not in ('fatal', 'on_fatal', 'death', '濒死') and kind not in (
            'exile', 'invincible_die', 'bandage', 'die', 'invincible',
        ):
            return ''
        if kind in ('invincible_die', 'bandage', 'die', 'invincible'):
            return cls.FATAL_INVINCIBLE_DIE
        return cls.FATAL_EXILE

    # Round 30 / 批次 Y：``_atomic_deal_damage_multi``（``deal_damage_multi`` /
    # 声明别名 ``damage_multi``）已删除——多段伤害由 ``deal_damage`` 的
    # ``hits`` 参数覆盖（还多拿精准 / 力量 / 暴击 / 子瓣继承与集合目标）。
    # 旧名写出来会拿到 mod_spec_v2.REMOVED_ATOMIC_OPS 的替代写法。

    def _atomic_player_stat_change(self, player_id, card, params, log, choice, context):
        """Round 24：护甲/闪避小原子合并成一条。

        覆盖 ``add_armor`` / ``remove_armor`` / ``set_armor`` / ``dodge_permanent``
        （实现名 ``gain_dodge``）/ ``dodge_this``：``mode`` 选 add/remove/set，
        ``stat`` 选 armor/dodge。四种旧实现的读取、钳位、成就峰值记账与默认战报
        逐条搬运到这里，所以行为等价（默认目标也沿用各族原来的默认值）。
        """

        mode = str(params.get('mode', 'add') or 'add').strip().lower()
        stat = str(params.get('stat', 'armor') or 'armor').strip().lower()
        if stat in ('attack', 'shield'):
            stat = 'armor'
        if stat not in ('armor', 'dodge'):
            # Round 73 / 批次 BP：``stat``/``mode`` 写错以前静默什么都不做或静默变 add。
            self._reject_unknown_enum('player_stat_change', 'stat', stat,
                                      {'armor', 'dodge'}, player_id, card)
            return
        if self._reject_unknown_enum(
            'player_stat_change', 'mode', mode,
            {'', 'add', 'gain', 'increase', 'remove', 'lose', 'set', 'set_to', 'assign', '='},
            player_id, card,
        ):
            return
        default_target = 'enemy' if mode == 'remove' else 'self'
        target_id = self._resolve_target(player_id, params.get('target', default_target))
        if not self._valid_player_id(target_id):
            return
        amount = self._eval_int(player_id, params.get('amount', 0 if mode == 'set' else 1), card, 0)
        player_state = self.players[target_id]
        current = int(getattr(player_state, stat, 0) or 0)
        stat_label = '护甲' if stat == 'armor' else '闪避'
        if mode == 'set':
            # 旧 ``set_armor`` 不做钳位（原样写入），这里保持一致。
            value = amount
            default_message = f"{self.pn(target_id)}{stat_label}设为{amount}"
        elif mode == 'remove':
            value = max(0, current - amount)
            default_message = f"{self.pn(target_id)}失去{amount}{stat_label}"
        else:
            value = current + amount
            default_message = f"{self.pn(target_id)}获得{amount}{stat_label}"
        setattr(player_state, stat, value)
        self._note_achievement_status_peak(target_id)
        self.log_msg(log or default_message)

    # Round 24：``clear_buffs`` / ``clear_debuffs`` / ``clear_all_effects`` 合并成
    # ``clear_statuses(preset=...)``。三张名单原封不动搬到这里，默认战报逐字一致。
    # 2026-10-18 设计：护甲不再是状态而是属性（与生命上限同类）——清正面效果
    # 不再误清护甲；指向性移除（破甲类卡牌按名移除）不受影响。
    CLEAR_STATUS_PRESETS = {
        'buffs': ('dodge', 'invincible', 'equipment_protection'),
        'debuffs': ('poison', 'fire', 'toxic', 'stagnation', 'blind'),
    }
    CLEAR_STATUS_PRESET_LABELS = {
        'buffs': '所有正面效果',
        'debuffs': '所有负面效果',
        'all': '所有效果',
    }

    def _clear_status_preset(self, target_id: int, preset: str) -> int:
        """清掉 ``preset`` 名单里的状态/属性，返回处理过的字段数。"""

        if not self._valid_player_id(target_id):
            return 0
        preset = str(preset or '').strip().lower()
        if preset == 'all':
            fields = self.CLEAR_STATUS_PRESETS['buffs'] + self.CLEAR_STATUS_PRESETS['debuffs']
        else:
            fields = self.CLEAR_STATUS_PRESETS.get(preset)
        if not fields:
            return 0
        ps = self.players[target_id]
        handled = 0
        for field in fields:
            if field == 'invincible':
                self._clear_invincible_state(target_id)
                handled += 1
                continue
            if hasattr(ps, field):
                setattr(ps, field, 0)
                handled += 1
        return handled

    # Round 31 / 批次 Z：``clear_status``（清玩家属性字段的清状态原子）与
    # ``resource_spend``（Round 24 的 ``cost_e``/``cost_m`` 合并体）已删除——
    # 前者由 ``status_remove_named(status=..., amount:"all")`` 承接（同一张
    # ``_status_attr_field`` 属性表 + 命名状态族的记账/钩子/上限），后者由
    # ``spend_resource`` 承接（``amount`` 之外还支持 ``all: true`` 与 ``spent``
    # 上下文变量）。两个旧名在 mod_spec_v2.REMOVED_ATOMIC_OPS 里都有替代写法，
    # 写出来拿到"已移除 + 请改用"的显式报错。

    # Round 42 / 批次 AF：``turn_mod_add`` 已删除——它写的 ``e_regen_mod`` /
    # ``m_regen_mod`` / ``draw_mod`` 三个玩家字段全仓库（引擎、卡数据、to_dict、
    # 客户端）**零读取方**，所以这一步的实际行为只有那一行播报。旧名进
    # ``mod_spec_v2.REMOVED_ATOMIC_OPS``（替代写法 = ``log``）。

    # Round 31 / 批次 Z：``reveal_deck_top``（只看牌堆顶 N 张的名字）已删除，
    # 由 ``reveal_card_set(source="deck", amount=N)`` 承接——后者把牌面发给
    # ``viewer``（默认自己）并可限定张数，是它的超集；不再向全桌只播报一行
    # 名字（0 处卡数据使用，替代写法见 mod_spec_v2.REMOVED_ATOMIC_OPS）。

    def _atomic_auto_play(self, player_id, card, params, log, choice, context):
        """Round 33 / 批次 AC：``auto_play`` 伞（``auto_play_card`` /
        ``auto_play_zone_top`` / ``queue_auto_play`` 三合一）。

        统一参数 ``mode``：``card``（缺省，自动打出 ``card`` 指向的那张牌并替它
        回答选择窗口）、``zone_top``（自动打出 ``zone`` 顶牌，Kitty 类）、
        ``queue``（登记"拥有者回合开始时自动打出"的队列条目）。
        ``copy`` 从当前牌的出牌前快照复制，等轮到该项时才生成并打出。
        """

        mode = str(params.get('mode') or '').strip().lower()
        forwarded = dict(params)
        forwarded.pop('mode', None)
        if not mode:
            if any(key in forwarded for key in ('each_turn', 'dedupe', 'exile', 'marker', 'require_selectable')):
                mode = 'queue'
            elif any(
                key in forwarded
                for key in ('zone', 'random_target', 'out_of_turn', 'on_failure', 'require_turn_player', 'actor')
            ):
                mode = 'zone_top'
            else:
                mode = 'card'
        if mode in ('card', 'play', 'now'):
            return self._auto_play_card_payload(player_id, card, forwarded, log, choice, context)
        if mode == 'copy':
            return queued_auto_play.queue_copy_play(self, player_id, card, forwarded, log)
        if mode in ('zone_top', 'zone', 'top', 'zone_card'):
            return self._auto_play_zone_top_payload(player_id, card, forwarded, log, choice, context)
        if mode in ('queue', 'register', 'each_turn'):
            return self._auto_play_queue_payload(player_id, card, forwarded, log, choice, context)
        self._log_mod_runtime_error(
            'auto_play', RuntimeError(f'unsupported mode: {mode}'), player_id, card,
        )

    def _auto_play_card_payload(self, player_id, card, params, log, choice, context):
        """Queue a card so its owner plays it automatically.

        ``card`` defaults to the copy created by the previous step. The queued
        play pays its own costs unless ``no_cost`` is set, and answers its own
        choice prompts, so "play a copy of this for free" cards stay data-only.
        """
        target = self._resolve_card_ref(
            player_id, params.get('card', {'ref': 'last_created_card'}), card,
        )
        if target is None:
            return
        owner_id = self._resolve_target(player_id, params.get('target', 'self'))
        if not self._valid_player_id(owner_id):
            owner_id = player_id
        queued_choice = {}
        raw_choice = params.get('auto_choice')
        if isinstance(raw_choice, dict):
            queued_choice.update(raw_choice)
        if log is not False and log:
            self.log_msg(self._format_step_log(
                log, target=self.pn(owner_id), source=self.pn(player_id),
            ))
        self._bio_queue_auto_play(
            owner_id,
            target,
            queued_choice,
            no_cost=bool(params.get('no_cost', False)),
            source=str(params.get('source_name') or 'auto_play_card'),
        )
        # 反馈 #78：追加打出的牌要当场逐张结算（复制→打出→再复制下一张）。
        # 在此之前只入队、等整张牌结算完再统一打出，「松果」这类每次伤害都复
        # 制并追加打出的牌就会把复制先全部堆进手牌，撑爆手牌上限（爆牌）。
        # 选择/响应窗口由队列自身让路，需要等待时仍留到窗口关闭后再打出。
        self._bio_drain_auto_play_queue()

    # Round 40 / 批次 AE-3：``mark_original_card``（给"被响应的那张牌"打标记）
    # 已下沉为卡牌自定义变量 —— 数据写
    # ``card_var_change(card:{"ref":"original_card"}, name:…, value:{"op":"source_player"})``，
    # 读取方 :meth:`_bio_indictment_converts_damage` 改读 ``custom_vars``。
    # 旧名见 ``mod_spec_v2.REMOVED_ATOMIC_OPS``。

    def _atomic_copy_card(self, player_id, card, params, log, choice, context):
        """Round 33 / 批次 AB：``copy_card`` 伞（``copy_card`` / ``copy_card_instance`` /
        ``create_copies_to_deck_top`` 三合一）。

        统一参数：``card``/``source``（复制哪张）、``target``（给谁）、``to_zone``
        （``hand`` 缺省 / ``discard`` / ``deck`` / ``deck_top``）、``count``（造几张）、
        ``as_instance``（true = 连实例升级一起复制，即旧 ``copy_card_instance``）。
        """

        raw_to = str(params.get('to_zone', params.get('to', '')) or '').strip().lower()
        to_zone = {
            'deck_top': 'deck_top', 'deck:top': 'deck_top', 'top': 'deck_top',
            'deck': 'deck_top', 'draw_pile': 'deck_top', 'draw': 'deck_top',
            'hand': 'hand', 'discard': 'discard', 'exile': 'exile',
        }.get(raw_to, raw_to)
        if to_zone not in ('', 'hand', 'discard', 'deck_top', 'exile'):
            raise V2ZoneError(f"copy_card 的 to_zone 只认 hand/discard/deck(_top)/exile，收到 {raw_to!r}")
        mode = str(params.get('mode') or '').strip().lower()
        if self._reject_unknown_enum(
            'copy_card', 'mode', mode,
            {'', 'plain', 'copy', 'copy_card', 'instance', 'copy_instance',
             'copies', 'deck_top', 'top'},
            player_id, card,
        ):
            return
        as_instance = bool(params.get('as_instance')) or mode in ('instance', 'copy_instance')
        wants_copies = mode in ('copies', 'deck_top', 'top') or params.get('count') is not None
        if wants_copies:
            return self._copy_copies_to_deck_top_payload(player_id, card, params, log, choice, context)
        if as_instance or any(
            key in params for key in (
                'base_instance', 'fission_level', 'setup_modifiers', 'unique_copy_penalty',
                'reset_after_play', 'source_owned',
            )
        ):
            return self._atomic_copy_card_instance(player_id, card, params, log, choice, context)
        return self._copy_card_plain_payload(player_id, card, params, log, choice, context)

    def _copy_card_plain_payload(self, player_id, card, params, log, choice, context):
        """Copy a card (by reference) into the player's hand."""
        ps = self.players[player_id]
        target = self._resolve_card_ref(player_id, params.get('card'), card)
        if target is None and isinstance(context, dict):
            context_target = context.get('chosen_card') or context.get('selected_card')
            if isinstance(context_target, CardInstance):
                target = context_target
        if choice and 'target_instance_id' in choice:
            target = ps.find_hand_card(choice['target_instance_id']) or self._find_card_by_instance_id(choice['target_instance_id'])
        if target and self._card_selectable_by_action(target) and ps.can_add_to_hand():
            if card is not None and 'mimic_special_cost' in self._effective_card_flags(card) and 'unique' in self._effective_card_flags(target):
                # 设计 9.22：拟态无法复制唯一牌。
                self.log_msg(f"{self.pn(player_id)}的{card.name_cn}无法复制唯一牌{target.name_cn}")
                return
            if card is not None and 'mimic_special_cost' in self._effective_card_flags(card) and not self._pay_mimic_special_cost(player_id, target, card):
                return
            if card is not None and 'mimic_special_cost' in self._effective_card_flags(card):
                new_card = self._make_mimic_copy_card(target)
            else:
                new_card = target.copy()
                self._apply_setup_modifiers_to_card(player_id, new_card)
            self._add_forced_copy_to_hand(
                player_id,
                new_card,
                source_owned=(target is card),
            )
            self._remember_created_card(new_card, context)
            self._note_creative_mode_mana_pool(player_id, card, target)
            if log:
                self.log_msg(log)
        elif not target:
            self.log_msg(log or f"{self.pn(player_id)}未选择要复制的牌")

    # Round 31 / 批次 Z：``put_card_to_deck``（把"已选中的那张手牌"放到牌堆顶/底）
    # 已删除，由 ``move_card(zone:"deck", card:{"ref":"selected_card"})`` 承接——
    # ``_resolve_card_ref`` 的 ``selected_card`` 正好读 ``choice.target_instance_id``，
    # ``_move_card_to_deck`` 的 ``position`` 词表（top/bottom/random/random_top）
    # 与 ``owner`` 缺省（按牌当前位置归堆）也比旧实现更完整。

    def _atomic_shuffle(self, player_id, card, params, log, choice, context):
        """Round 33 / 批次 AB：``shuffle`` 伞（``shuffle_discard_into_deck`` +
        ``shuffle_hand`` 两条同族原子合并）。

        统一参数 ``zone``：``discard``（缺省——把弃牌堆洗进牌堆）或 ``hand``
        （打乱目标的手牌，``target`` 按选择器集合解析）。两段的随机顺序、
        失明免疫（``_is_status_immune``）与战报文本与合并前逐字一致。
        """

        raw_zone = params.get('zone', params.get('to', 'discard'))
        zone_name = normalize_zone_name(
            raw_zone, allow_equipment=False, op='shuffle', param='zone',
        )
        if zone_name == 'hand':
            return self._shuffle_hand_payload(player_id, card, params, log, choice, context)
        if zone_name != 'discard':
            raise V2ZoneError(
                f"shuffle 只认 zone=discard（弃牌堆洗入牌堆）或 zone=hand"
                f"（打乱手牌），收到 {raw_zone!r}"
            )
        return self._shuffle_discard_into_deck_payload(player_id, card, params, log, choice, context)

    def _shuffle_discard_into_deck_payload(self, player_id, card, params, log, choice, context):
        ps = self.players[player_id]
        ps.deck.extend(ps.discard)
        ps.discard.clear()
        random.shuffle(ps.deck)
        self.log_msg(self._format_step_log(
            log or f"{self.pn(player_id)}将弃牌堆洗入牌堆", source=self.pn(player_id), target=self.pn(player_id),
        ))

    @staticmethod
    def _give_card_step_ref(params) -> str:
        """要生成的牌 id：``card`` / ``card_id`` / ``id`` 三种写法都认。

        历史上原子只读 ``card``，而园丁包「土」等数据用了 ``card_id``，
        于是整步被静默跳过（反馈 #90）；``card_id`` 也是编辑器生成的写法。
        """
        for key in ('card', 'card_id', 'id', 'def_id'):
            value = params.get(key)
            if value not in (None, ''):
                return value
        return ''

    def _give_card_step_amount(self, player_id, card, params) -> int:
        """一次步骤要生成几张（默认 1）；数据里的 ``amount`` 支持表达式。"""
        return max(1, self._eval_int(player_id, params.get('amount', 1), card, 1))

    def _move_card_give_payload(self, player_id, card, params, log, choice, context):
        """``move_card(mode:"give")``：凭空造牌进 hand/deck。

        Round 33 / 批次 AB：旧 ``give_card_to_hand`` 与 ``give_card_to_deck``
        合并成这一份实现——两段除"目的区"外的每一步（目标解析、``card``/
        ``card_id``/``id``/``def_id`` 定义引用、``amount``、``flags``、
        ``position``、手牌上限的 ``overflow``/``missing`` 策略、唯一牌提示、
        ``log``）逐字保留。统一参数 ``target_zone``（``hand`` 缺省 / ``deck``）。
        """

        zone = normalize_zone_name(
            params.get('target_zone', params.get('zone', 'hand')),
            allow_equipment=False, op='move_card(mode:"give")', param='target_zone',
        )
        if zone not in ('hand', 'deck'):
            raise V2ZoneError(f'move_card(mode:"give") 只能造进 hand/deck，收到 {zone!r}')
        forwarded = dict(params)
        forwarded.pop('to', None)
        forwarded['zone'] = zone
        # Round 14 / batch 2: 目的区自洽校验 + 位置词表校验 + ``target`` 集合语义。
        # 标量选择器（self/target/enemy）仍旧只解析出一个目标，旧数据行为不变；
        # 多目标选择器（all_players/play_targets…）改为每个目标各给一张。
        self._assert_step_zone(forwarded, zone, op='move_card')
        if zone == 'deck':
            position = self._step_zone_position(forwarded, op='move_card')
        else:
            self._step_zone_position_or_none(forwarded, op='move_card')
            position = 'top'
        target_ids = self._step_target_ids(player_id, card, forwarded, context, op='move_card')
        card_ref = self._resolve_card_id_ref(player_id, self._give_card_step_ref(forwarded), card)
        if not card_ref or not target_ids:
            return
        amount = self._give_card_step_amount(player_id, card, forwarded)
        missing_skip = str(forwarded.get('missing') or '').strip().lower() == 'skip'
        overflow_discard = str(forwarded.get('overflow') or '').strip().lower() == 'discard'
        for target_id in target_ids:
            if card_ref == ERROR_CARD_ID or missing_skip:
                if card_ref not in CARD_DEFS:
                    continue
            card_def = CARD_DEFS.get(card_ref) or CARD_DEFS.get(ERROR_CARD_ID)
            if not card_def:
                continue
            if card_def.id == ERROR_CARD_ID and missing_skip:
                continue
            if card_def.id != ERROR_CARD_ID and not self._card_allowed(card_def.id):
                continue
            ts = self.players[target_id]
            for _ in range(amount):
                if zone == 'hand' and card_def.id != ERROR_CARD_ID and not ts.can_add_to_hand() and not overflow_discard:
                    # ``overflow: discard`` mirrors PlayerState.add_to_hand, which
                    # sends the new card to the discard pile when the hand is full.
                    break
                new_card = CardInstance(def_id=card_def.id)
                self._apply_setup_modifiers_to_card(target_id, new_card)
                if zone == 'deck':
                    raw_flags = forwarded.get('flags')
                    if raw_flags:
                        new_card.instance_flags = getattr(new_card, 'instance_flags', set()) or set()
                        new_card.instance_flags.update(normalize_card_flags(raw_flags))
                if not self._can_normally_acquire_card(target_id, new_card):
                    self.log_msg(f"{self.pn(target_id)}已拥有唯一牌{new_card.name_cn}，未获得额外实例")
                    break
                if zone == 'hand':
                    ts.add_to_hand(new_card)
                else:
                    place_card_in_pile(ts.deck, new_card, position, randint=random.randint)
                self._remember_created_card(new_card, context)
            if log and card_def.id != ERROR_CARD_ID:
                # 反馈 #150：这里曾经直接打印模板原文，`{target}` 会原样出现在战报里。
                self.log_msg(self._format_step_log(
                    log,
                    target=self.pn(target_id),
                    source=self.pn(player_id),
                    name=card_def.name_cn,
                    amount=amount,
                    count=amount,
                ))

    def _move_card_remove_payload(self, player_id, card, params, log, choice, context):
        """``move_card(mode:"remove")``：把区域里的一张牌**直接移除**。

        Round 53 / 批次 AQ：旧 ``remove_specific_card`` 的"真删除"分支（手牌 /
        抽牌堆 / 弃牌堆 / 放逐区）并进 ``move_card``——逐行搬过来：
        目标玩家走 ``target``、区域走 ``zone``（缺省手牌）、牌引用走 ``card``
        （实例 / ``{"ref": …}`` / ``by_id`` 选择器都照旧，引用不在该区域时用
        选择器回落取第一张匹配），删除后默认播报"X的Y从Z中被消除"。

        装备区不在这里：那是 ``equipment_op(mode:"destroy")`` 的活（走
        ``_destroy_equipment``，有护甲/装备保护判定与"摧毁"战报）。
        """

        target_id = self._resolve_target(player_id, params.get('target', 'self'))
        if not self._valid_player_id(target_id):
            return
        zone = str(params.get('zone', params.get('from', 'hand')) or 'hand')
        card_ref = params.get('card', params.get('card_id', ''))
        ts = self.players[target_id]
        if zone == 'equipment':
            raise V2ZoneError(
                'move_card(mode:"remove") 不处理装备区；装备请用 '
                'equipment_op(mode:"destroy", …)'
            )
        zone_map = {'hand': ts.hand, 'deck': ts.deck, 'discard': ts.discard, 'exile': ts.exile}
        if zone not in zone_map:
            raise V2ZoneError(
                f'move_card(mode:"remove") 不支持区域 {zone!r}；只支持 '
                f'{"/".join(sorted(zone_map))}（装备区走 equipment_op）'
            )
        target_zone = zone_map[zone]
        target_card = self._resolve_card_ref(player_id, card_ref, card)
        matched = [target_card] if target_card in target_zone else []
        if not matched:
            sel = card_ref if isinstance(card_ref, dict) and card_ref.get('selector') else {'selector': 'by_id', 'id': card_ref}
            matched = self._match_card_selector(player_id, target_zone, sel, card)
        if matched:
            removed_card = matched[0]
            target_zone.remove(removed_card)
            self.log_msg(log or f"{self.pn(target_id)}的{removed_card.name_cn}从{zone}中被消除")

    def _move_card_give_orb_payload(self, player_id, card, params, log, choice, context):
        # Round 33 / 批次 AB：``move_card(mode:"orb")`` 的实现体——旧
        # ``give_magic_orb_to_hand``（法球带 symbiosis/exile/void 三个标记，
        # 手牌满或唯一牌检查前直接返回，与旧实现逐字一致）。
        raw_zone = str(params.get('target_zone', params.get('zone', 'hand')) or 'hand').strip().lower()
        if normalize_zone_name(raw_zone, allow_equipment=False, op='move_card(mode:"orb")', param='target_zone') != 'hand':
            raise V2ZoneError(f'move_card(mode:"orb") 只能进 hand，收到 {raw_zone!r}')
        target_id = self._resolve_target(player_id, params.get('target', 'self'))
        if not (0 <= target_id < len(self.players)):
            return
        ts = self.players[target_id]
        requested_id = str(params.get('card') or self.SETUP_PRODUCT_CARDS[2])
        card_def = CARD_DEFS.get(requested_id) or CARD_DEFS.get(self.SETUP_PRODUCT_CARDS[2]) \
            or CARD_DEFS.get(ERROR_CARD_ID)
        if not card_def or (card_def.id != ERROR_CARD_ID and not ts.can_add_to_hand()):
            return
        if card_def.id != ERROR_CARD_ID and not self._card_allowed(card_def.id):
            return
        new_card = CardInstance(def_id=card_def.id)
        new_card.instance_flags.update(normalize_card_flags(['symbiosis', 'exile', 'ethereal', 'void']))
        self._apply_setup_modifiers_to_card(target_id, new_card)
        ts.add_to_hand(new_card)
        self._remember_created_card(new_card, context)
        if log and card_def.id != ERROR_CARD_ID:
            self.log_msg(log)

    # Round 33 / 批次 AB：``give_card_to_deck`` 的实现体已并入
    # ``_move_card_give_payload``（同一个循环，``target_zone`` 选目的区）。

    # Round 31 / 批次 Z：``give_card_to_discard``（凭空造 N 张牌直接进弃牌堆）
    # 已删除，由运行时的 ``create_card(to:"discard")`` 承接——同一份
    # ``_move_card`` 造牌/入区实现，支持 ``amount``（旧实现的 ``amount`` 是
    # "每名目标各 N 张"）与 ``target`` 集合。

    def _equipment_op_unprotect_payload(self, player_id, card, params, log, choice, context):
        # Round 33 / 批次 AC：``equipment_op(mode:"unprotect")`` 的实现体
        # （旧 ``remove_equip_protection``：清空装备保护层数）。
        target_id = self._resolve_target(player_id, params.get('target', 'enemy'))
        if not self._valid_player_id(target_id):
            return
        self.players[target_id].equipment_protection = 0
        self.log_msg(log or f"{self.pn(target_id)}的装备保护被移除")

    # Round 42 / 批次 AF：``action_filter``（Round 38 的行为过滤伞）已删除。
    # 四个 mode 都是"写一个玩家标记 + 播报"，而它写的字段全部由既有原子覆盖：
    #
    #   * ``block_own``  → ``player_prop_change(mode:"set", property:"shovel_active", …)``
    #   * ``block_type`` → ``player_prop_change(mode:"set", property:"attack_blocked",
    #     value: max(player_property(attack_blocked), duration), …)``
    #   * ``force_type`` → ``player_prop_change(mode:"set", property:"attack_only", …)``
    #   * ``negate``     → 写的 ``negate_next`` 全仓库无读取方（合并前后都只有播报），
    #                      替代写法是一行 ``log``
    #
    # ``_status_application_blocked`` 是恒 False 的占位判定、``skill_blocked``
    # 既无读取方也不进 ``to_dict``，所以"两个分支的 max() 语义"用取值表达式
    # ``max`` 就能逐字复刻。旧名与四个 mode 的旧原子名都进
    # ``mod_spec_v2.REMOVED_ATOMIC_OPS``（带完整替代 JSON）。

    TURN_CONTROL_MODES = ('end', 'skip', 'extra', 'forced_action')

    def _turn_control_mode(self, params) -> str:
        """``turn_control`` 的 ``mode`` 判别值（别名归一，默认 ``end``）。"""

        mode = str(params.get('mode') or '').strip().lower()
        return {
            '': 'end',
            'force_end': 'end',
            'force_end_turn': 'end',
            'end_turn': 'end',
            'skip_turn': 'skip',
            'stun': 'skip',
            'extra_turn': 'extra',
            'additional_turn': 'extra',
            # Round 45 / 批次 AI：``honey_control``（蜜糖控制）并进本伞的第四
            # 个 mode。旧 op 名、``honey`` 与 ``forced`` 都归一到这里。
            'honey_control': 'forced_action',
            'honey': 'forced_action',
            'forced': 'forced_action',
        }.get(mode, mode)

    def _atomic_turn_control(self, player_id, card, params, log, choice, context):
        """Round 38 / 批次 AD-3：回合控制族三合一（``mode`` 选类别）。

        ``force_end_turn`` / ``skip_turn`` / ``extra_turn`` 三条同形原子合并成
        这一条；三个分支的实现体逐字来自旧处理器，时点语义不变：

        * ``mode:"end"``（旧 ``force_end_turn``）——只给**出牌者**挂
          ``force_end_turn`` 标记；真正结束回合的判定在 ``_play_card`` 把本牌
          整套效果结算完之后（见那里的注释），所以"本牌结算完再结束"不变。
          旧实现不解析 ``target``，这里同样不解析（官方包写 ``target:"self"``
          的老数据因此行为一致）。
        * ``mode:"skip"``（旧 ``skip_turn``）——目标 +N 层眩晕，状态免疫判定
          与成就峰值记录逐字保留。
        * ``mode:"extra"``（旧 ``extra_turn``）——目标获得一个额外回合。

        Round 45 / 批次 AI 追加第四个分支：

        * ``mode:"forced_action"``（旧 ``honey_control``）——目标下回合被
          自动控制（默认只自动打荆棘牌；``attack_only:false`` 放开牌型、
          ``end_turn_when_stuck:false`` 卡住时不自动结束回合、
          ``forced_target`` 指定强制攻击对象、``damage_multiplier`` 叠加
          自动行动期间的伤害倍率）。实现体逐字来自旧 ``_atomic_honey_control``
          （见 :meth:`_turn_control_forced_action`）。
        """

        if not isinstance(params, dict):
            params = {}
        mode = self._turn_control_mode(params)
        if mode not in self.TURN_CONTROL_MODES:
            self._log_mod_runtime_error(
                'turn_control', RuntimeError(f'unsupported mode: {mode}'), player_id, card,
            )
            return
        if mode == 'end':
            self.players[player_id].force_end_turn = True
            if log is False:
                return
            self.log_msg(log or f"{self.pn(player_id)}强制结束当前回合")
            return
        if mode == 'skip':
            target_id = self._resolve_target(player_id, params.get('target', 'enemy'))
            if not self._valid_player_id(target_id):
                return
            amount = int(params.get('amount', 1))
            if self._status_application_blocked(target_id, 'skip_turn'):
                return
            self.players[target_id].skip_turn += amount
            self._note_achievement_status_peak(target_id)
            self.log_msg(log or f"{self.pn(target_id)}+{amount}层眩晕")
            return
        if mode == 'forced_action':
            self._turn_control_forced_action(player_id, card, params, log)
            return
        target_id = self._resolve_target(player_id, params.get('target', 'self'))
        if not self._valid_player_id(target_id):
            return
        self.players[target_id].extra_turn = True
        self.log_msg(log or f"{self.pn(target_id)}获得一个额外回合")

    def _turn_control_forced_action(self, player_id, card, params, log):
        """``turn_control(mode:"forced_action")``：旧 ``honey_control`` 的逐字实现。

        Round 45 / 批次 AI 从 ``_atomic_honey_control``（:10397-10431）原样搬来，
        一行都没有改：目标引用默认 ``choice_target``、``duration`` 至少 1 层、
        ``forced_target`` 解析成玩家 id 后写 ``sewers_cheese_forced_target`` 并
        清掉 ``honey_lowest_enemy``、``attack_only:false`` 写
        ``honey_control_any_card``、``end_turn_when_stuck:false`` 写
        ``honey_control_keep_turn``、``attacks_only:true`` 再删掉 any_card 键、
        ``damage_multiplier != 1.0`` 时写 ``void_puppeteer_damage_multiplier``，
        最后按 ``log or 默认文案`` 播报（``log:false`` 与旧实现一样回落到默认文案）。
        """
        target_id = self._resolve_target(player_id, params.get('target', 'choice_target'))
        if not (0 <= target_id < len(self.players)):
            return
        duration = max(1, self._eval_int(player_id, params.get('duration', 1), card))
        target_ps = self.players[target_id]
        target_ps.honey_control_turns = max(
            int(getattr(target_ps, 'honey_control_turns', 0) or 0),
            duration,
        )
        if params.get('forced_target') is not None:
            forced_id = self._resolve_target(player_id, params.get('forced_target'))
            if self._valid_player_id(forced_id):
                target_ps.custom_vars['sewers_cheese_forced_target'] = int(forced_id)
                target_ps.custom_vars.pop('honey_lowest_enemy', None)
        if params.get('attack_only') is False:
            target_ps.custom_vars['honey_control_any_card'] = True
        if params.get('end_turn_when_stuck') is False:
            target_ps.custom_vars['honey_control_keep_turn'] = True
        if params.get('attacks_only') is True:
            target_ps.custom_vars.pop('honey_control_any_card', None)
        multiplier = params.get('damage_multiplier')
        if multiplier is not None:
            try:
                value = float(multiplier)
            except (TypeError, ValueError):
                value = 1.0
            if value != 1.0:
                target_ps.custom_vars['void_puppeteer_damage_multiplier'] = value
        self.log_msg(self._format_step_log(
            log or f"{self.pn(player_id)}使{self.pn(target_id)}下回合进入自动控制",
            source=self.pn(player_id),
            target=self.pn(target_id),
        ))

    def _atomic_resource_op(self, player_id, card, params, log, choice, context):
        def _fire_resource_changed(resource_name, target_id, actual_delta):
            # Round 64 / 批次 BB：``on_resource_changed``——E/M 真的变了才触发
            # （``vars`` 带 resource/delta/target，``event_value`` = 带符号变化量）。
            if not actual_delta or not getattr(self, 'v2_event_hooks', None):
                return
            self._run_v2_event_hooks(
                'on_resource_changed',
                {
                    'source_player': player_id,
                    'target_player': target_id,
                    'vars': {'resource': resource_name, 'delta': int(actual_delta),
                             'amount': abs(int(actual_delta)), 'target': target_id},
                    'current_action': {'resource': resource_name, 'delta': int(actual_delta)},
                },
                abs(int(actual_delta)),
            )
        """Round 32 / 批次 AA：资源族五合一。

        覆盖 ``gain_e`` / ``gain_m``（引擎原子 + 运行时原生分支）/ ``spend_resource``
        （Round 31 的 ``resource_spend`` 合并体）/ ``coffee_gain_e`` /
        ``aura_enemy_elixir_recovery``。

        参数：``resource`` 选 ``e``/``m``（也认 ``elixir``/``magic``），
        ``delta``（旧 ``amount``）**可正可负**——正数是获得、负数是消耗；
        也可以写 ``mode:"spend"`` + ``amount``，或用 ``all:true`` 花光当前值。

        逐条保留的旧行为：

        * 获得走 ``PlayerState.gain_elixir`` / ``gain_magic``（各自的上限截断与
          成就/回调都在那里），默认战报仍播报**请求值** ``{target}获得{n}E``；
          ``log_positive_only`` 在实际上限顶满（gained<=0）时静音。
        * 负数（旧运行时分支的语义）在 ``0`` 处截断，不经过
          ``_spend_resource`` 的事件派发——与旧运行时逐字一致。
        * 消耗走 ``_spend_resource``（派发 ``resource_spent`` 与属性变化事件），
          实际花掉的数值写进上下文变量 ``spent``（``context['spent']`` 与
          ``context['vars']['spent']`` 都写，旧 ``spend_resource`` 的行为）；
          不写 ``log`` 时保持安静。
        * ``reset_coffee:true`` + ``card_heavy:N`` 是旧 ``coffee_gain_e`` 的两条
          副作用（重置"咖啡首次使用"标记、给当前牌叠 ``heavy`` 层），默认战报
          仍是"获得{n}E；本牌获得1层沉重"。
        * ``mode:"aura_recovery"`` 是旧 ``aura_enemy_elixir_recovery`` 的声明写法：
          原子本身什么都不做，数值由回合开始的 ``_declared_aura_elixir_bonus`` 读。
        """

        mode = str(params.get('mode') or '').strip().lower()
        # Round 70 / 批次 BI：枚举参数写错**显式报错**。以前 ``mode`` 拼错会静默
        # 走"获得"分支（把 ``"speat"`` 写成消耗，实际发钱），卡作者看不到提示。
        if self._reject_unknown_enum(
            'resource_op', 'mode', mode,
            {'', 'gain', 'gain_e', 'gain_m', 'gain_elixir', 'gain_magic', 'add',
             'spend', 'consume', 'pay', 'cost',
             'aura', 'aura_recovery', 'aura_enemy_elixir_recovery'},
            player_id, card,
        ):
            return
        if mode in ('aura', 'aura_recovery', 'aura_enemy_elixir_recovery'):
            return
        resource = 'magic' if str(params.get('resource', 'elixir')).strip().lower() in (
            'magic', 'm', 'mana', '魔力',
        ) else 'elixir'
        # Round 73 / 批次 BP：``resource`` 写错（例如 "mgaic"）以前静默当 E 用。
        if self._reject_unknown_enum(
            'resource_op', 'resource', str(params.get('resource', 'elixir')),
            {'', 'elixir', 'e', 'energy', 'magic', 'm', 'mana', '魔力'},
            player_id, card,
        ):
            return
        label = 'M' if resource == 'magic' else 'E'
        raw_delta = params.get('delta', params.get('amount', 1))
        if isinstance(raw_delta, dict) and raw_delta.get('ref') in ('context_var', 'temp_var') and resource == 'elixir':
            # 旧 ``_atomic_gain_e`` 的上下文变量读取（``context_var`` 优先于表达式）。
            delta = int((context or {}).get(str(raw_delta.get('name', '')), 0) or 0)
        else:
            delta = self._eval_int(player_id, raw_delta, card, 1)
        targets = self._data_step_targets(player_id, card, params.get('target', 'self'), context)
        spend_mode = mode in ('spend', 'consume', 'pay', 'cost')
        wants_all = bool(params.get('all'))
        coffee = bool(params.get('reset_coffee'))
        heavy = max(0, self._eval_int(player_id, params.get('card_heavy', 0), card, 0))
        positive_only = bool(params.get('log_positive_only'))
        silent = self._step_silent(params, log)

        for target_id in targets:
            if not self._valid_player_id(target_id):
                continue
            ps = self.players[target_id]
            if spend_mode or wants_all:
                # 旧 ``spend_resource``：实际花掉的数值进 ``spent``，不写 log 就安静。
                amount = int(getattr(ps, resource, 0) or 0) if wants_all else abs(int(delta))
                spent = self._spend_resource(target_id, resource, amount, card)
                _fire_resource_changed(resource, target_id, -int(spent))
                if isinstance(context, dict):
                    context.setdefault('vars', {})['spent'] = spent
                    context['spent'] = spent
                if log:
                    self.log_msg(self._format_step_log(
                        log, target=self.pn(target_id), source=self.pn(player_id),
                        amount=spent, count=spent,
                    ))
                continue
            if delta < 0:
                # 旧运行时 ``gain_e``/``gain_m`` 分支的负数语义：直接扣、在 0 处截断，
                # 不派发 ``resource_spent``（与旧实现逐字一致）。
                before = int(getattr(ps, resource, 0) or 0)
                setattr(ps, resource, max(0, before + int(delta)))
                spent = before - int(getattr(ps, resource, 0) or 0)
                _fire_resource_changed(resource, target_id, -int(spent))
                if silent or (positive_only and spent <= 0):
                    continue
                self.log_msg(
                    self._format_step_log(
                        log, target=self.pn(target_id), source=self.pn(player_id),
                        amount=int(delta), count=int(delta), gained=-spent,
                    ) or f"{self.pn(target_id)}获得{int(delta)}{label}"
                )
                continue
            before = int(getattr(ps, resource, 0) or 0)
            if resource == 'magic':
                ps.gain_magic(int(delta))
            else:
                ps.gain_elixir(int(delta))
            gained = int(getattr(ps, resource, 0) or 0) - before
            _fire_resource_changed(resource, target_id, int(gained))
            if coffee:
                ps.coffee_first_use = False
                ps.custom_vars['咖啡首次使用'] = 0
                if card is not None:
                    card.heavy_value = max(0, int(getattr(card, 'heavy_value', 0) or 0)) + max(1, heavy)
                    card.instance_flags.add('heavy')
                    card.disabled_flags.discard('heavy')
            elif card is not None and heavy:
                card.heavy_value = max(0, int(getattr(card, 'heavy_value', 0) or 0)) + heavy
                card.instance_flags.add('heavy')
                card.disabled_flags.discard('heavy')
            if silent or (positive_only and gained <= 0):
                continue
            default_log = f"{self.pn(target_id)}获得{abs(int(delta))}{label}"
            if coffee:
                default_log = f"{self.pn(target_id)}获得{abs(int(delta))}{label}；本牌获得{max(1, heavy)}层沉重"
            self.log_msg(self._format_step_log(
                log, target=self.pn(target_id), source=self.pn(player_id),
                amount=abs(int(delta)), count=abs(int(delta)), gained=gained,
            ) or default_log)

    # Round 42 / 批次 AF：``mark_self_damage_source`` 已删除——它写的
    # ``players[i].self_damage_next`` 全仓库只有一个写入点（就是它自己），
    # 没有读取方也不进 ``to_dict``；这一步的实际行为只有那行播报，替代写法
    # 是一行 ``log``。
    #
    # ``fission`` 已删除——裂变层数就是卡牌属性：``_set_card_property_value``
    # 对 ``fission_level`` 有钳位（``clamp_card_layer``）并同步 ``fission_count``，
    # 与旧实现逐字一致，所以替代写法是 ``card_prop_change(mode:"add",
    # property:"fission_level", …)``（选牌窗口用 ``request(type:"card", …)``，
    # 旧的"没给选择就自动取首张同型手牌"回落在数据侧由窗口承担）。

    def _atomic_multiply_next_damage(self, player_id, card, params, log, choice, context):
        multiplier = self._eval_int(player_id, params.get('multiplier', 1), card, 1)
        ps = self.players[player_id]
        ps.damage_multiplier = getattr(ps, 'damage_multiplier', 1.0) * multiplier
        self.log_msg(log or f"{self.pn(player_id)}下次伤害x{multiplier}")

    # Round 43 / 批次 AG：``modify_next_cost``（Round 32 由 increase_next_cost /
    # reduce_next_cost 合并而来）已删除——它写的两个字段
    # ``temp_swift_value`` / ``temp_heavy_value`` 本来就在 ``_set_card_property_value``
    # 的属性白名单里（连带 ``temp_swift`` / ``temp_heavy`` 实例标签的同步），
    # 所以"使目标手牌全部加费 1"就是
    # ``card_prop_add_to_zone(target:…, zone:"hand", property:"temp_heavy_value",
    # amount:1, require_selectable:false, silent:true)``（减费同理换
    # ``temp_swift_value``）。旧名与私有助手 ``_change_hand_card_costs`` 一起删除。

    def _merge_fusion_card_layers(self, keep: CardInstance, cards: List[CardInstance]):
        if not keep or not cards:
            return
        keep.fusion_level = clamp_card_layer(sum(clamp_card_layer(getattr(c, 'fusion_level', 1)) for c in cards))
        keep.fission_level = clamp_card_layer(max(clamp_card_layer(getattr(c, 'fission_level', 1)) for c in cards))
        keep.fusion_multiplier = float(keep.fusion_level)
        keep.fission_count = keep.fission_level - 1

        # 电荷同样取最大值（#323：此前不在合并列表里，丢弃哪张就丢哪张的电荷——
        # 三层电荷的牌被丢，保留牌电荷清零，与「特殊效果取最大值」的描述不符）
        for attr in ('swift_value', 'magic_swift_value', 'power_value', 'bonus_damage', 'temp_swift_value', 'temp_heavy_value', 'temp_magic_heavy_value', 'charge_value'):
            values = [int(getattr(c, attr, 0) or 0) for c in cards]
            setattr(keep, attr, clamp_card_power(max(values)) if attr == 'power_value' else max(0, max(values)))
        if int(getattr(keep, 'charge_value', 0) or 0) > 0:
            keep.instance_flags.add('charge')
            keep.disabled_flags.discard('charge')

        # Layered special-effect tags remain active if any merged card had them.
        keep.instance_flags.update(*(getattr(c, 'instance_flags', set()) or set() for c in cards))
        keep.disabled_flags.intersection_update(*(getattr(c, 'disabled_flags', set()) or set() for c in cards))
        layer_flag_by_attr = {
            'swift_value': 'swift',
            'magic_swift_value': 'magic_swift',
            'power_value': 'power',
            'temp_swift_value': 'temp_swift',
            'temp_heavy_value': 'temp_heavy',
            'temp_magic_heavy_value': 'temp_magic_heavy',
        }
        for attr, flag in layer_flag_by_attr.items():
            if int(getattr(keep, attr, 0) or 0) > 0:
                keep.instance_flags.add(flag)
                keep.disabled_flags.discard(flag)
            elif flag in keep.instance_flags:
                keep.instance_flags.discard(flag)

    # Round 42 / 批次 AF：``fusion`` 已删除——官方包 ``vanilla:fusion`` 的卡数据
    # 早就把整套聚变写成通用步骤（``request`` 选同名手牌 → 一组
    # ``player_var_change`` 初始化累计变量 → ``for_each`` 逐张读 ``card_prop`` 取
    # 合计/最大值 → ``card_prop_change`` 写回被保留的那张 → ``move_card`` 把其余
    # 弃掉），所以"跨卡聚合"在数据层已经能做到，不再是本原子的独占能力。
    # 私有助手 ``_merge_fusion_card_layers`` 保留——引擎的硬编码 ``_effect_*``
    # 路径（game_engine.py:11429）仍在用它。

    def _atomic_tag_op(self, player_id, card, params, log, choice, context):
        """Round 33 / 批次 AC：``tag_op`` 伞（``add_tag`` / ``add_tag_to_zone`` 二合一）。

        统一参数 ``op``（``add`` 缺省 / ``remove`` / ``toggle`` / ``clear``）与
        ``zone``/``zones``：带区域就是区域级（旧 ``add_tag_to_zone``，支持
        ``toggle``），不带就是单卡级（旧 ``add_tag``，支持 ``clear``）。两段实现体
        与合并前逐字一致。
        """

        op = str(params.get('op', params.get('action', '')) or '').strip().lower()
        forwarded = dict(params)
        forwarded.pop('op', None)
        forwarded.pop('action', None)
        zone = forwarded.get('zones', forwarded.get('zone'))
        if op in ('toggle', 'flip'):
            forwarded['mode'] = 'toggle'
        elif op in ('remove', 'strip', 'unset'):
            forwarded['mode'] = 'remove'
        elif op in ('clear', 'purge'):
            forwarded['mode'] = 'clear'
        elif op in ('', 'add', 'set', 'apply'):
            forwarded['mode'] = forwarded.get('mode', 'add')
        else:
            self._log_mod_runtime_error(
                'tag_op', RuntimeError(f'unsupported op: {op}'), player_id, card,
            )
            return
        if zone not in (None, '', [], {}):
            return self._tag_op_zone_payload(player_id, card, forwarded, log, choice, context)
        return self._tag_op_card_payload(player_id, card, forwarded, log, choice, context)

    def _tag_op_card_payload(self, player_id, card, params, log, choice, context):
        """Round 31 / 批次 Z：卡内标签族的单卡一半（``mode`` 选加/减/清空）。

        覆盖 ``add_tag``（默认）/ ``remove_tag``（``mode:"remove"``）/
        ``clear_tags``（``mode:"clear"``，把所有有效标签压进 ``disabled_flags``
        再清空 ``instance_flags``）。默认模式与默认战报逐字保留。
        """

        mode = str(params.get('mode', 'add') or 'add').strip().lower()
        mode = {'+': 'add', 'add_tag': 'add', 'remove_tag': 'remove', 'del': 'remove',
                'delete': 'remove', 'unset': 'remove', 'clear_tags': 'clear',
                'reset': 'clear', 'none': 'clear'}.get(mode, mode)
        if self._reject_unknown_enum('tag_op', 'mode', mode,
                                     {'add', 'remove', 'clear'}, player_id, card):
            return
        target_card = self._resolve_card_ref(player_id, params.get('card', {'ref': 'current_card'}), card)
        if target_card is None:
            return
        # Round 39 / 批次 AE: data-driven guards, so "apply tag X only when the
        # card has/lacks tag Y" no longer needs its own atom.
        when_tag = normalize_card_flag(params.get('when_tag', ''))
        if when_tag and when_tag not in self._effective_card_flags(target_card):
            return
        unless_tag = normalize_card_flag(params.get('unless_tag', ''))
        if unless_tag and unless_tag in self._effective_card_flags(target_card):
            return
        if mode == 'clear':
            all_flags = self._effective_card_flags(target_card)
            target_card.instance_flags = set()
            target_card.disabled_flags = set(getattr(target_card, 'disabled_flags', set()) or set())
            target_card.disabled_flags.update(all_flags)
            if log:
                self.log_msg(log)
            return
        tag = normalize_card_flag(params.get('tag', ''))
        if not tag:
            return
        if mode == 'remove':
            if hasattr(target_card, 'instance_flags'):
                had_tag = tag in (getattr(target_card, 'instance_flags', set()) or set())
                target_card.instance_flags.discard(tag)
                if had_tag and getattr(self, 'v2_event_hooks', None):
                    # Round 59 / 批次 AW：``on_tag_removed``（真实移除时触发一次）。
                    self._run_v2_event_hooks(
                        'on_tag_removed',
                        {'source_player': player_id, 'target_player': None,
                         'vars': {'tag': tag, 'card': target_card},
                         'current_action': {'tag': tag}},
                        tag,
                    )
            if self._step_silent(params, log):
                return
            self.log_msg(log or f"{target_card.name_cn}移除{self._card_flag_log_text(tag)}")
            return
        target_card.instance_flags = getattr(target_card, 'instance_flags', set())
        had_tag = tag in (target_card.instance_flags or set())
        target_card.instance_flags.add(tag)
        if not had_tag and getattr(self, 'v2_event_hooks', None):
            # Round 59 / 批次 AW：``on_tag_added``（真正加上新标签时触发一次）。
            self._run_v2_event_hooks(
                'on_tag_added',
                {'source_player': player_id, 'target_player': None,
                 'vars': {'tag': tag, 'card': target_card},
                 'current_action': {'tag': tag}},
                tag,
            )
        return_log = params.get('return_log')
        if isinstance(return_log, str) and return_log:
            custom = getattr(target_card, 'custom_vars', None)
            if isinstance(custom, dict):
                custom[f'{tag}_log'] = return_log
        if self._step_silent(params, log):
            return
        self.log_msg(log or f"{target_card.name_cn}获得{self._card_flag_log_text(tag)}")

    def _tag_op_zone_payload(self, player_id, card, params, log, choice, context):
        # Round 33 / 批次 AC：``tag_op`` 的区域段实现体（旧 ``add_tag_to_zone``：
        # ``mode`` 选 add/remove/toggle，区域名走统一词表）。
        """Add a tag to all cards in one or more zones, optionally filtered by card_type.

        ``zone`` takes a single zone (hand/deck/discard/exile) and ``zones`` a list,
        which may also contain ``equipment`` (the attached equipment cards).
        ``summary`` collapses the per-zone reports into one combined battle-log
        line, e.g. "玩家1使玩家2的12张攻击牌获得被揭示".

        Round 14 / batch 2: 区域名走统一词表（见 mod_runtime_v2.ZONE_NAMES），
        未知区域显式报错；``target`` 与 ``add_tag_to_zone`` 的其它同族 op 共用
        ``first``/``exclude``/``relation``/``allow_self``/``filter`` 修饰键。
        """
        targets = self._step_target_ids(
            player_id, card, params, context, op='add_tag_to_zone', default='enemy',
        )
        if not targets:
            return
        zone_names = self._step_zone_names(params, op='add_tag_to_zone', default='hand')
        tag = str(params.get('tag', '')).strip()
        card_type_filter = str(params.get('card_type', '') or '').strip().lower()
        if not tag or not zone_names:
            return
        tag = normalize_card_flag(tag)
        mode = str(params.get('mode', 'add') or 'add').strip().lower()
        mode = {'+': 'add', 'add_tag': 'add', 'add': 'add',
                'remove_tag': 'remove', 'remove': 'remove', 'del': 'remove', 'delete': 'remove',
                'toggle': 'toggle', 'flip': 'toggle', 'toggle_tag': 'toggle'}.get(mode, mode)
        if self._reject_unknown_enum('tag_op', 'mode', mode,
                                     {'add', 'remove', 'toggle'}, player_id, card):
            return
        if mode == 'toggle':
            # Round 31 / 批次 Z：旧 ``toggle_tag_in_zone`` 的逐张翻转。
            log_value = log
            for target_id in targets:
                ps = self.players[target_id]
                changed = 0
                for zone_name in zone_names:
                    for candidate in list(self._player_zone_cards(ps, zone_name) or []):
                        if candidate is None:
                            continue
                        if card_type_filter and getattr(candidate, 'card_type', '') != card_type_filter:
                            continue
                        if tag in self._effective_card_flags(candidate):
                            candidate.instance_flags.discard(tag)
                            candidate.disabled_flags.add(tag)
                        else:
                            candidate.instance_flags.add(tag)
                            candidate.disabled_flags.discard(tag)
                        changed += 1
                if changed <= 0 or not log_value:
                    continue
                self.log_msg(self._format_step_log(
                    log_value, target=self.pn(target_id), count=changed, tag=tag,
                ))
            return
        if mode == 'remove':
            # Round 31 / 批次 Z：旧 ``remove_tag_from_zone`` 的"区域摘标签"。
            counts = {}
            for target_id in targets:
                ps = self.players[target_id]
                count = 0
                for zone_name in zone_names:
                    for candidate in self._player_zone_cards(ps, zone_name):
                        if candidate is None:
                            continue
                        if card_type_filter and getattr(candidate, 'card_type', '') != card_type_filter:
                            continue
                        if tag in getattr(candidate, 'instance_flags', set()):
                            candidate.instance_flags.discard(tag)
                            count += 1
                        candidate.disabled_flags.discard(tag)
                counts[target_id] = count
            if self._step_silent(params, log):
                return
            if log:
                for target_id in targets:
                    self.log_msg(self._format_step_log(
                        log, target=self.pn(target_id), source=self.pn(player_id),
                        count=counts.get(target_id, 0),
                    ))
                return
            zone_desc = '/'.join(self._zone_log_label(zone_name) for zone_name in zone_names)
            for target_id in targets:
                self.log_msg(
                    f"{self.pn(player_id)}使{self.pn(target_id)}{zone_desc}中的"
                    f"{counts.get(target_id, 0)}张牌失去{self._card_flag_log_text(tag)}"
                )
            return
        summary = bool(
            params.get('summary')
            or params.get('summary_log')
            or str(params.get('log_mode', '') or '').strip().lower() == 'summary'
        )
        counts = {}
        for target_id in targets:
            ps = self.players[target_id]
            count = 0
            for zone_name in zone_names:
                zone_cards = self._player_zone_cards(ps, zone_name)
                for candidate in list(zone_cards or []):
                    if candidate is None:
                        continue
                    if card_type_filter and getattr(candidate, 'card_type', '') != card_type_filter:
                        continue
                    if tag not in candidate.flags:
                        candidate.instance_flags.add(tag)
                        candidate.disabled_flags.discard(tag)
                        count += 1
            counts[target_id] = count
        if self._step_silent(params, log):
            return
        if log:
            for target_id in targets:
                self.log_msg(self._format_step_log(
                    log,
                    target=self.pn(target_id),
                    source=self.pn(player_id),
                    count=counts.get(target_id, 0),
                    amount=counts.get(target_id, 0),
                ))
            return
        type_desc = self._card_type_log_label(card_type_filter)
        for target_id in targets:
            count = counts.get(target_id, 0)
            if summary:
                tag_desc = self._card_flag_log_label(tag)
                self.log_msg(f"{self.pn(player_id)}使{self.pn(target_id)}的{count}张{type_desc}获得{tag_desc}")
                continue
            zone_desc = self._zone_log_label(zone_names[0])
            flag_text = self._card_flag_log_text(tag)
            self.log_msg(
                f"{self.pn(player_id)}使{self.pn(target_id)}{zone_desc}中的"
                f"{count}张{type_desc}获得{flag_text}"
            )

    def _atomic_cogwheel_return(self, player_id, card, params, log, choice, context):
        """Round 41 / 批次 AE-5：齿轮「收牌例程」保留成的最小原子。

        旧 ``cogwheel_mark`` 的两半：**标志位**（本回合是否启用 + 排除哪张实例）
        已经下沉成卡数据里的 ``player_var_change``（玩家变量
        ``cogwheel_active`` / ``cogwheel_exclude_instance_id``），引擎读的是
        ``players[id].custom_vars``；**例程**留在这里，因为它要读
        ``cards_played_this_turn_instance_ids``，逐张过「可被效果选中 /
        ``excluded_from_cogwheel_return`` 标签 / 同名 def 排除 / 手牌上限」四道闸门，
        再写 ``symbiosis`` 实例标签并播报实际回收张数——现有的通用步骤组合
        （``move_card`` 的 batch 分支只支持 discard/exile，``tag_op`` 不认实例标签）
        表达不了，所以只留这一条最小原子。
        """
        self._return_cogwheel_cards_now(player_id)
        if log:
            self.log_msg(log)

    # Round 40 / 批次 AE-2：``assembler_effect``（重构机的"放逐一张手牌 + 随机
    # 奖励"专用原子）已删除，改成卡数据里的通用步骤组合 —— 见
    # ``mod_spec_v2.REMOVED_ATOMIC_OPS["assembler_effect"]`` 与
    # 《引擎原子与数据步骤清单》的替代写法说明。

    # Round 31 / 批次 Z：``reveal_tag_hand`` 已删除——``reveal_hand_cards`` 现在
    # 支持 ``tag`` 过滤 + ``amount`` 截断（并把被展示的牌标上 ``revealed`` 标签、
    # 通过 ``antennae_reveal`` 通道发给 ``to`` 指定的观看者），是它的超集；
    # 旧实现只往 ``revealed_tag_cards`` 写一份没有客户端的载荷。

    # Round 42 / 批次 AF：``transform_card`` 已删除——它只按 ``card`` 引用查一张
    # 牌然后播报"变换…效果触发"，不写任何状态（真正的变换是 ``transform_cards``，
    # 1 处卡数据在用）。替代写法是一行 ``log``。
    #
    # ``card_counter`` 已删除——它写的 ``card.play_count`` / ``card.equip_turns``
    # 都是**可读**的卡牌字段（``{"ref":"play_count"}`` / ``{"ref":"equip_turns"}``
    # 取值形态与 ``equip_turns`` 条件算子），所以只要把这两个字段补进
    # ``card_prop_change`` 的属性白名单（``_set_card_property_value`` /
    # ``_get_card_property_numeric_value``，非负钳位），三个 mode 就都是普通属性
    # 写入：``play`` → ``add play_count``、``equip_turns`` → ``add equip_turns``、
    # ``reset`` → 两条 ``set 0``。

    # Round 41 / 批次 AE-5：``create_counter`` 已删除——它往 ``card.custom_counters``
    # 写一个"没人读"的字典（引擎、卡数据、序列化、客户端都没有读取方），
    # 任意卡内计数改名用 ``card_var_change(mode:"add"|"set", name:…, card:…)``
    # 写 ``card.custom_vars``（会被 ``to_dict`` 序列化、取值表达式也能读）。
    # 旧名进 ``mod_spec_v2.REMOVED_ATOMIC_OPS``，写出来是显式报错。

    # Round 33 / 批次 AB：``exile_this`` 已删除——它的实现就是
    # ``move_card(zone:"exile")(card:{"ref":"current_card"})``（``_move_card_to_exile``
    # 是它的超集：同样读 ``card``/同样"被放逐"战报，额外支持 ``owner``/``silent``）。
    # 旧名写出来拿到 mod_spec_v2.REMOVED_ATOMIC_OPS 的替代写法。

    def _move_card_to_discard(self, player_id, card, params, log, choice, context):
        # Round 14 / batch 2: 目的区自洽 + 位置词表校验（hand/discard/exile 无位置
        # 概念，取值仍需合法）；``owner`` 是新增的目的玩家参数，旧数据不写它时
        # 仍旧按牌的当前位置归堆。
        #
        # Round 29：本方法从"公开原子 move_to_discard"降为 ``move_card(zone:"discard")``
        # 的实现体（私有名去掉 ``_atomic_`` 前缀，不再单独登记为 op）。
        self._assert_step_zone(params, 'discard', op='move_card')
        self._step_zone_position_or_none(params, op='move_card')
        target_card = self._resolve_card_ref(player_id, params.get('card', {'ref': 'current_card'}), card)
        if not target_card:
            return
        owner_before, _, _ = self._find_card_location(target_card)
        current_iid = getattr(card, 'instance_id', None)
        chosen_cards = (context or {}).get('chosen_cards') if isinstance(context, dict) else None
        active_discard = (
            target_card is not card
            and getattr(target_card, 'instance_id', None) != current_iid
            and isinstance(chosen_cards, list)
            and any(getattr(chosen, 'instance_id', None) == getattr(target_card, 'instance_id', None) for chosen in chosen_cards)
        )
        # ``count_as_active_discard`` tri-states the ocean payoff counter:
        # unset -> only "chosen by the player" discards count, ``false`` never
        # counts, ``true`` always counts (cards that discard a whole zone on
        # purpose still count as an active discard).
        count_param = params.get('count_as_active_discard', None)
        if count_param is None:
            note_active_discard = active_discard
        elif isinstance(count_param, str):
            token = count_param.strip().lower()
            if token in ('false', 'never', 'no', 'off'):
                note_active_discard = False
            elif token in ('true', 'always', 'force', 'yes', 'on'):
                note_active_discard = True
            else:
                note_active_discard = active_discard
        else:
            note_active_discard = bool(count_param)
        forced_owner_ids = self._step_target_ids(
            player_id, card, params, context, op='move_card', keys=('owner',),
        ) if params.get('owner') is not None else []
        owner_id, _ = self._remove_card_from_current_zone(target_card)
        if forced_owner_ids:
            owner_id = forced_owner_ids[0]
        elif owner_id is None:
            owner_id = owner_before if owner_before is not None else player_id
        self._discard_card_and_note(owner_id, target_card, note_active_discard)
        if params.get('silent') or params.get('hide_log') or (isinstance(context, dict) and context.get('suppress_detail_logs')):
            return
        self.log_msg(log or f"{target_card.name_cn}移入弃牌堆")

    def _move_card_to_exile(self, player_id, card, params, log, choice, context):
        """Move a card reference into the exile zone (``move_card(zone:"exile")``)."""
        self._assert_step_zone(params, 'exile', op='move_card')
        self._step_zone_position_or_none(params, op='move_card')
        target_card = self._resolve_card_ref(player_id, params.get('card', {'ref': 'current_card'}), card)
        if target_card is None:
            return
        forced_owner_ids = self._step_target_ids(
            player_id, card, params, context, op='move_card', keys=('owner',),
        ) if params.get('owner') is not None else []
        owner_id, _ = self._remove_card_from_current_zone(target_card)
        if forced_owner_ids:
            owner_id = forced_owner_ids[0]
        elif owner_id is None:
            owner_id = player_id
        self._put_card_in_exile(owner_id, target_card)
        if params.get('silent') or params.get('hide_log') or log is False:
            return
        self.log_msg(log or f"{target_card.name_cn}被放逐")

    # Round 31 / 批次 Z：``remove_tag_from_zone`` 已并入
    # ``add_tag_to_zone(mode:"remove")``（同一份区域遍历 + 计数 + 战报，
    # ``mode`` 缺省仍是"加标签"）。
    @staticmethod
    def _once_per_play_markers(card) -> dict:
        custom = getattr(card, 'custom_vars', None)
        if not isinstance(custom, dict):
            custom = {}
            card.custom_vars = custom
        used = custom.get('_once_per_play')
        if not isinstance(used, dict):
            used = {}
            custom['_once_per_play'] = used
        return used

    def _once_per_play_used(self, card, key: str) -> bool:
        if card is None:
            return False
        return bool(self._once_per_play_markers(card).get(str(key)))

    def _mark_once_per_play(self, card, key: str) -> None:
        if card is None:
            return
        self._once_per_play_markers(card)[str(key)] = True

    def _move_card_to_hand(self, player_id, card, params, log, choice, context):
        is_magnet = str(getattr(card, 'def_id', '') or '').lower().endswith('magnet')
        # Round 14 / batch 2: 目的区自洽 + 位置词表校验；``target`` 现在按集合解析，
        # 单张牌按顺序放进第一个装得下的手牌（``first: true`` 只试第一个目标）。
        self._assert_step_zone(params, 'hand', op='move_card')
        self._step_zone_position_or_none(params, op='move_card')
        target_card = self._resolve_card_ref(player_id, params.get('card', {'ref': 'selected_card'}), card)
        if not target_card:
            if is_magnet:
                self._clear_hand_reveal_for_player(player_id)
            return
        target_id = -1
        for candidate in self._step_target_ids(
            player_id, card, params, context, op='move_card', default='self',
        ):
            if self.players[candidate].can_add_to_hand():
                target_id = candidate
                break
        if target_id < 0:
            overflow = str(params.get('overflow') or '').strip().lower()
            if overflow == 'discard':
                # ``overflow: discard`` 与 ``give_card_to_hand`` 同名同义：
                # 手牌满时不再"什么也不做"，而是把这张牌放进弃牌堆。
                self._move_card_to_discard(
                    player_id,
                    card,
                    {
                        'card': params.get('card', {'ref': 'selected_card'}),
                        'count_as_active_discard': False,
                        'silent': True,
                        'log': False,
                    },
                    False,
                    choice,
                    context,
                )
            if is_magnet:
                self._clear_hand_reveal_for_player(player_id)
            return
        owner_id, zone_name = self._remove_card_from_current_zone(target_card)
        # 反馈 #75：跨玩家把牌拿进手牌＝获得一张新实例。已拥有同名唯一牌时按
        # “强制获得唯一牌”的既有规则处理：保留这张牌，并向牌组加入 1 张虚空。
        unique_penalty = (
            owner_id is not None
            and int(owner_id) != int(target_id)
            and self._forced_unique_copy_needs_penalty(target_id, target_card)
        )
        self.players[target_id].add_to_hand(target_card)
        # Round 14 / batch 2: 写 ``log`` 模板时按 §0.3 占位符渲染（旧数据不写它，
        # 所以战报文本不变；``move_card(zone:"hand", log:…)`` 因此也能打印）。
        if isinstance(log, str) and log:
            self.log_msg(self._format_step_log(
                log,
                target=self.pn(target_id),
                source=self.pn(player_id),
                card=target_card.name_cn,
                amount=1,
                count=1,
            ))
            log = None
        if is_magnet:
            if owner_id is not None and owner_id != target_id and zone_name == 'hand':
                self.log_msg(log or f"{self.pn(player_id)}用磁铁从{self.pn(owner_id)}手牌中获得了{target_card.name_cn}")
            self._clear_hand_reveal_for_player(player_id)
        if unique_penalty:
            try:
                self._apply_forced_unique_copy_penalty(
                    target_id,
                    target_card,
                    message=(
                        f"{self.pn(target_id)}已拥有唯一牌{target_card.name_cn}，"
                        "新获得的副本被放逐，将1张虚空加入手中"
                    ),
                )
            except Exception:
                pass

    def _move_card_to_deck(self, player_id, card, params, log, choice, context):
        # Round 14 / batch 2: 目的区自洽 + 位置词表（top/bottom/random/random_top）+
        # 新增 ``owner``（目的玩家，缺省仍旧按牌的当前位置归堆）。
        self._assert_step_zone(params, 'deck', op='move_card')
        position = self._step_zone_position(params, op='move_card')
        target_card = self._resolve_card_ref(player_id, params.get('card', {'ref': 'current_card'}), card)
        if not target_card:
            return
        forced_owner_ids = self._step_target_ids(
            player_id, card, params, context, op='move_card', keys=('owner',),
        ) if params.get('owner') is not None else []
        owner_id, _ = self._remove_card_from_current_zone(target_card)
        if forced_owner_ids:
            owner_id = forced_owner_ids[0]
        elif owner_id is None:
            owner_id = player_id
        place_card_in_pile(
            self.players[owner_id].deck, target_card, position, randint=random.randint,
        )
        if params.get('silent') or params.get('no_log'):
            return
        self.log_msg(log or f"{target_card.name_cn}移入牌堆{position}")

    def _atomic_move_card(self, player_id, card, params, log, choice, context):
        """把一张牌移到任意目的区（hand/deck/discard/exile）。

        Round 33 / 批次 AB：``move_card`` 升级成"区域/造牌/夺取"伞，吸收
        ``give_card_to_hand`` / ``give_card_to_deck`` / ``give_magic_orb_to_hand`` /
        ``random_zone_card_to_hand`` / ``move_cards_to_deck`` / ``steal_enemy_card`` /
        ``swap_hands`` / ``exile_this``（``exile_this`` 就是 ``zone:"exile"`` 的同义
        写法，没有独占参数）。统一参数：``cards``（一批牌）、``source_zone``（从哪取）、
        ``target_zone``（放哪去）、``position``、``owner``、``random``、``reveal``、
        ``overflow``、``log``；``mode`` 选实现体（``give`` / ``orb`` / ``random`` /
        ``batch`` / ``steal`` / ``swap_hands``），缺省按参数形状推断。

        Round 29 / 批次 X：``move_to_hand`` / ``move_to_deck`` / ``move_to_discard`` /
        ``move_to_exile`` 四个同族"糖"原子合并到这一条——``zone``/``to`` 选目的区，
        其余参数**原样转交**对应实现，因此四个区的默认值（``card`` 默认引用、
        ``owner`` 缺省按牌的当前位置归堆、``position`` 词表、``overflow``、
        ``count_as_active_discard``）与战报规则与合并前逐字一致。

        与旧 ``move_card``（Round 1 运行时版本）的两点行为差异，都是为了让四个区的
        默认值统一：旧版缺省把 ``owner`` 强制成 ``source``（现在按实现体推断），
        旧版默认静默（现在与同族一样默认打印默认战报，要静音写 ``silent: true`` /
        ``no_log: true`` / ``log: false``）。官方包 0 处使用旧写法，故 A/B 无差异。

        ``equipment`` 不是有效目的区（那是 ``place_as_equip``），会显式报错。
        """
        mode = str(params.get('mode') or '').strip().lower()
        if not mode:
            if params.get('cards') is not None or params.get('cards_ref') is not None:
                mode = 'batch'
            elif params.get('random') and params.get('source_zone') is not None \
                    and params.get('card') is None and params.get('card_id') is None:
                mode = 'random'
        elif self._reject_unknown_enum(
            'move_card', 'mode', mode,
            {'give', 'create', 'give_card', 'remove', 'delete', 'erase', 'destroy_card',
             'transform', 'replace', 'transmute', 'orb', 'give_orb', 'magic_orb',
             'random', 'random_pick', 'random_card', 'batch', 'move_set', 'cards',
             'steal', 'steal_card', 'steal_hand', 'swap_hands', 'swap',
             'to_zone', 'zone', 'move'},
            player_id, card,
        ):
            return
        if mode in ('give', 'create', 'give_card'):
            return self._move_card_give_payload(player_id, card, params, log, choice, context)
        if mode in ('remove', 'delete', 'erase', 'destroy_card'):
            # Round 53 / 批次 AQ：``remove_specific_card`` 的"真删除"半边并进来——
            # 把区域里的某张牌**直接移除**（不进弃牌堆、不触发弃牌钩子），
            # 装备区那是 ``equipment_op(mode:"destroy")`` 的活。
            return self._move_card_remove_payload(player_id, card, params, log, choice, context)
        if mode in ('transform', 'replace', 'transmute'):
            # Round 55 / 批次 AS：``transform_cards`` 的牌堆那一半并进来——
            # 区域里某张牌原地换成一个新定义（位置不变）。
            return transform_zone_card(self, player_id, card, params, log)
        if mode in ('orb', 'give_orb', 'magic_orb'):
            return self._move_card_give_orb_payload(player_id, card, params, log, choice, context)
        if mode in ('random', 'random_pick', 'random_card'):
            return self._move_card_random_payload(player_id, card, params, log, choice, context)
        if mode in ('batch', 'move_set', 'cards'):
            return self._move_card_batch_payload(player_id, card, params, log, choice, context)
        if mode in ('steal', 'steal_card', 'steal_hand'):
            return self._move_card_steal_payload(player_id, card, params, log, choice, context)
        if mode in ('swap_hands', 'swap'):
            return self._move_card_swap_hands_payload(player_id, card, params, log, choice, context)
        raw_zone = params.get('target_zone', params.get('zone'))
        if raw_zone in (None, ''):
            raw_zone = params.get('to')
        if raw_zone in (None, ''):
            # Round 84 / 批次 CF：目的区**一个都没写**时，以前静默丢进弃牌堆
            # （"忘写 zone"的卡会莫名其妙弃牌）。现在显式报错并中止这一步。
            # 核查过：官方 58 个 move_card 步骤全部写了 mode 家族或 zone/to，
            # 没有一步靠这个兜底，所以这条改动对现网行为是零变化。
            self._log_mod_runtime_error(
                'move_card',
                RuntimeError(
                    'move_card 需要目的区：写 zone/target_zone/to，'
                    '或用 mode:"give"/"orb"/"random"/"batch"/"steal"/"swap_hands"/'
                    '"remove"/"transform"'
                ),
                player_id,
                card,
            )
            return
        zone_name = normalize_zone_name(
            raw_zone, allow_equipment=False, op='move_card', param='zone',
        )
        forwarded = dict(params)
        forwarded.pop('to', None)
        forwarded['zone'] = zone_name
        if zone_name == 'hand':
            return self._move_card_to_hand(player_id, card, forwarded, log, choice, context)
        if zone_name == 'deck':
            return self._move_card_to_deck(player_id, card, forwarded, log, choice, context)
        if zone_name == 'exile':
            return self._move_card_to_exile(player_id, card, forwarded, log, choice, context)
        return self._move_card_to_discard(player_id, card, forwarded, log, choice, context)

    # Round 31 / 批次 Z：Round 29 留的六个"同名兼容垫片"
    # （``move_to_hand`` / ``var_set`` / ``player_prop_set`` / ``player_prop_add`` /
    # ``card_var_set`` / ``card_var_add``）已全部删除——它们不是公开 op，且各
    # 自只是三行转发。老测试与历史脚本要改的调用点见报告"需要改测试"一节。

    # Round 42 / 批次 AF：``global_mult`` 已删除——它写的三个引擎字段
    # （``global_damage_mult`` / ``global_heal_mult`` / ``global_cost_mult``）在
    # 引擎、卡数据、序列化与客户端里**都没有读取方**（只有它自己写），所以
    # 实际行为只有那行"全场X倍率xN"播报；替代写法是一行 ``log``。三个旧名
    # （``global_damage_mult`` / ``global_heal_mult`` / ``global_cost_mult``）在
    # ``REMOVED_ATOMIC_OPS`` 里同步改指 ``log``。

    # Round 32 / 批次 AA：``swap_health`` 已并入 ``health_op(mode:"swap")``
    # （``target1``/``target2`` 参数不变；旧实现交换后不做任何钳位，这里逐字保留）。

    def _move_card_swap_hands_payload(self, player_id, card, params, log, choice, context):
        # Round 33 / 批次 AB：``move_card(mode:"swap_hands")`` 的实现体（旧
        # ``swap_hands``：两名玩家的手牌互换，参数与战报不变）。
        t1 = self._resolve_target(player_id, params.get('target1', 'self'))
        t2 = self._resolve_target(player_id, params.get('target2', 'enemy'))
        self.players[t1].hand, self.players[t2].hand = self.players[t2].hand, self.players[t1].hand
        self.log_msg(log or f"{self.pn(t1)}与{self.pn(t2)}交换手牌")

    # Round 42 / 批次 AF：``emit_event`` 已删除——事件总线没有任何订阅方
    # （``_run_v2_event_hooks`` 走的是另一套 v2 钩子表，不认这一步广播的名字），
    # 所以它的行为就是"按 ``silent``/``log:false`` 播报或不播报
    # ``广播事件：<event>``"。替代写法是一行 ``log``（要静默就写 ``log:false``）；
    # 旧名 ``broadcast_event`` / ``trigger_manual`` 在 ``REMOVED_ATOMIC_OPS``
    # 里同步改指 ``log``。
    #
    # ``modify_damage`` 已删除——``formula`` 只在自身那一行播报里出现，
    # 引擎没有"伤害公式"读取方（伤害公式来自卡数据步骤本身），因此它的行为
    # 同样只是一行 ``修改伤害公式：<formula>`` 播报，替代写法是一行 ``log``。




    def _atomic_if_else(self, player_id, card, params, log, choice, context):
        """Round 32 / 批次 AA：``if`` / ``if_else`` 合并后的唯一分支实现。

        ``else`` 缺省（即旧的 ``if``）时，条件不成立就什么都不做
        —— ``_run_effect_list`` 收到空列表本来也是空操作。
        """

        if self._eval_condition(player_id, params.get('condition'), card):
            self._run_effect_list(player_id, card, params.get('then', []), choice, context)
        else:
            self._run_effect_list(player_id, card, params.get('else', []), choice, context)

    # ------------------------------------------------------------------
    # Round 16 / batch 4: the loop family shares one driver and one parameter
    # contract with the v2 runtime (``mod_runtime_v2.plan_loop`` /
    # ``run_loop_driver``).  The atoms below are thin forwarders: they only
    # adapt the engine's own value vocabulary (player selectors, the player var
    # store, the active card choice) onto that contract.
    # ------------------------------------------------------------------

    def _engine_loop_resolver(self, engine, context, source):
        """Engine-path loop source resolution (mirrors ``_resolve_targets``)."""
        player_id = int((context or {}).get('loop_source_player', (context or {}).get('source_player', 0)) or 0)
        if isinstance(source, str):
            if source.strip().lower() in ('wide_strike_targets', 'wide_strike'):
                card = (context or {}).get('card') if isinstance(context, dict) else None
                return list(self._wide_strike_target_ids(player_id, card))
            return list(self._resolve_targets(player_id, source))
        if isinstance(source, int):
            return [source]
        if isinstance(source, list):
            return [self._serializable_list_item(item) for item in source]
        if isinstance(source, dict):
            ref = source.get('ref') or source.get('op') or source.get('type')
            if ref in ('wide_strike_targets', 'wide_strike'):
                card = (context or {}).get('card') if isinstance(context, dict) else None
                return list(self._wide_strike_target_ids(player_id, card))
            if ref in ('list', 'list_var', 'var', 'zone_list', 'list_item', 'card_def_tags'):
                return list(self._eval_list(player_id, source, None))
            value = self._eval_expr(player_id, source, None)
            if isinstance(value, list):
                return value
            return [] if value is None else [value]
        return [] if source is None else [source]

    def _engine_loop_limit(self, engine, context, raw, op):
        if raw is None:
            return FOR_EACH_LIMIT
        if isinstance(raw, str) and raw.strip().lower() in ('all', '全部', 'unlimited', 'no_limit', 'none', 'inf', '∞'):
            return None
        player_id = int((context or {}).get('loop_source_player', (context or {}).get('source_player', 0)) or 0)
        return max(0, self._eval_int(player_id, raw, None, 0))

    def _loop_iteration_allows(self, player_id, card, condition, child_context) -> bool:
        """Evaluate a loop ``condition`` with the iteration context live."""
        if condition is None:
            return True
        if not isinstance(child_context, dict):
            child_context = {}
        previous = getattr(self, '_active_effect_context', None)
        self._active_effect_context = child_context
        try:
            return bool(self._eval_condition(
                player_id, normalize_compare_operators(condition), card,
            ))
        finally:
            self._active_effect_context = previous

    def _engine_loop_context(self, player_id, context):
        base_context = context if isinstance(context, dict) else ({'context': context} if context else {})
        base_context['loop_source_player'] = player_id
        return base_context

    def _loop_target_child_context(self, base_context, target_id, var_name=''):
        """Per-iteration context with ``target`` rebound to ``target_id``.

        Used by the ``bind: "target"`` preset of ``for_each`` (the old
        ``for_each_target`` atom, deleted in Round 31): the wide-strike list is
        narrowed inside an isolated copy of the effect context, so a body step that says
        ``target: "target"`` hits exactly the current player and never fans back
        out to the whole target set.
        """
        child = dict(base_context)
        child['target_id'] = target_id
        child['target_player'] = target_id
        child.pop('wide_strike_targets', None)
        child.pop('target_players', None)
        child_choice = {
            'target_player_id': target_id,
            'target_player': target_id,
            'target_id': target_id,
        }
        child['choice'] = child_choice
        child['current_action'] = child_choice
        child['target_player_explicit'] = True
        child_vars = dict(child.get('vars') or {})
        child_vars['target_player'] = target_id
        child_vars.pop('wide_strike_targets', None)
        if var_name:
            child_vars[var_name] = target_id
        child['vars'] = child_vars
        return child, child_choice

    def _engine_loop_local_var(self, base_context, var_name, value):
        """Bind ``value`` to ``var_name`` without leaking into the outer vars."""
        child = dict(base_context)
        if var_name:
            child['vars'] = {**(base_context.get('vars') or {}), var_name: value}
        return child

    def _atomic_repeat(self, player_id, card, params, log, choice, context):
        """Round 32 / 批次 AA：``repeat`` / ``repeat_until`` 合并后的唯一重复实现。

        ``times`` 给定次数；``until`` 给定**停止条件**（旧 ``repeat_until`` 的
        ``condition``）：每一轮开头先判停，成立就 ``LoopBreak``，默认上限仍是
        旧实现的 64 轮（写了 ``limit`` 就按 ``limit``）。``condition`` 保持
        ``repeat`` 原来的"本轮跑不跑"的门控语义，两者互不干扰。
        """

        until = params.get('until', params.get('stop_when'))
        if until is not None and params.get('times') is None and params.get('limit') is None:
            times = 64
        else:
            times = max(0, int(self._eval_expr(player_id, params.get('times', 1), card)))
        body = loop_body_from_params(params) or params.get('body', [])
        base_context = self._engine_loop_context(player_id, context)
        condition = loop_condition(params)
        var_name = str(params.get('as') or params.get('var') or '')
        items = list(range(1, times + 1))
        limit = self._engine_loop_limit(self, base_context, params.get('limit'), 'repeat')
        if params.get('limit') is not None and limit is not None:
            items = items[:limit]

        def run_body(item, index):
            child = {**base_context, 'repeat_index': item}
            if var_name:
                child['vars'] = {**(base_context.get('vars') or {}), var_name: item}
            if until is not None and self._loop_iteration_allows(player_id, card, until, child):
                raise LoopBreak()
            if not self._loop_iteration_allows(player_id, card, condition, child):
                return None
            self._run_effect_list(player_id, card, body, choice, child)

        return run_loop_driver(self, items, run_body=run_body, stop_on_game_over=False, op='repeat')

    # Round 32 / 批次 AA：``repeat_until`` 已并入 ``repeat`` 的 ``until`` 参数
    # （默认 64 轮上限、每轮开头判停、停时 ``LoopBreak``——与旧实现逐字一致）。

    def _atomic_for_each(self, player_id, card, params, log, choice, context):
        """Round 16 / 批次 4 起是循环族唯一实现；Round 32 / 批次 AA 收编两条兄弟。

        * ``source``/``items``/``targets``/``list``/``values`` 给迭代集合，
          ``as``/``var``/``name`` 给循环变量；``bind:"target"`` 是旧的
          ``for_each_target`` 预设。
        * ``bind:"selected_card"`` 是旧 ``for_each_selected_card`` 的预设：
          迭代当前选择窗口里的每张已选牌，逐张重绑 ``chosen_card``/
          ``selected_card``/``selected_card_index``。
        * 列表来源（旧的 ``for_each_list``）直接用 ``source: <列表表达式>``
          表达——``_engine_loop_resolver`` 认 ``list_var``/``zone_list`` 等
          引擎列表词表，默认变量名同样是 ``item``。
        """

        base_context = self._engine_loop_context(player_id, context)
        body = loop_body_from_params(params)
        bind_mode = str(params.get('bind') or params.get('binding') or 'var').strip().lower()
        if bind_mode in ('selected_card', 'selected_cards', 'chosen_card', 'card'):
            return self._for_each_selected_cards(player_id, card, params, choice, context)
        items, var_name, _limit = plan_loop(
            self, base_context, params, op='for_each', default_source='friendly',
            resolver=self._engine_loop_resolver, limit_resolver=self._engine_loop_limit,
        )
        condition = loop_condition(params)
        saved = {'had': var_name in (base_context.get('vars') or {}), 'value': (base_context.get('vars') or {}).get(var_name)}
        store = self._var_store_for_target(player_id, 'self')
        store_had_old = var_name in store
        store_old_value = store.get(var_name)
        bind_target = bind_mode in ('target', 'player', 'target_player')

        def bind(item, index):
            base_context['loop_player_id'] = item
            base_context['loop_index'] = index
            if var_name:
                base_context.setdefault('vars', {})[var_name] = item
                store[var_name] = self._serializable_list_item(item)

        def unbind(paused):
            if not var_name:
                return
            vars_dict = base_context.setdefault('vars', {})
            if saved['had']:
                vars_dict[var_name] = saved['value']
            else:
                vars_dict.pop(var_name, None)
            if store_had_old:
                store[var_name] = store_old_value
            else:
                store.pop(var_name, None)

        def run_body(item, index):
            # Round 16: the merged loop runs every iteration as the *source*
            # player (the runtime contract); the iterated player stays visible
            # through ``loop_player_id`` and the ``as`` loop variable.  The old
            # engine-only spelling ran the body as the loop player, but no
            # official data used that form and the two paths must now agree.
            if bind_target:
                try:
                    target_id = int(item)
                except (TypeError, ValueError):
                    return None
                if not self._valid_player_id(target_id):
                    return None
                child, child_choice = self._loop_target_child_context(base_context, target_id, var_name)
                if not self._loop_iteration_allows(player_id, card, condition, child):
                    return None
                self._run_effect_list(player_id, card, body, child_choice, child)
                return
            if not self._loop_iteration_allows(player_id, card, condition, base_context):
                return None
            self._run_effect_list(player_id, card, body, choice, base_context)

        return run_loop_driver(
            self, items, run_body=run_body, bind=bind, unbind=unbind,
            stop_on_game_over=False, op='for_each',
        )

    def _for_each_selected_cards(self, player_id, card, params, choice, context):
        """``for_each(bind:"selected_card")`` 的迭代主体（Round 32 / 批次 AA）。

        整段实现来自旧的 ``for_each_selected_card`` 原子：来源是当前选择窗口的
        ``target_instance_ids``，每次迭代重绑 ``target_instance_id`` /
        ``_selected_card_index`` 与 ``chosen_card``/``selected_card`` 上下文，
        结束后把选择窗口恢复原状。``limit``/``condition``/``break``/``continue``
        与可选 ``as`` 循环变量和其它循环成员共用同一套参数。
        """

        active_choice = choice if isinstance(choice, dict) else getattr(self, '_active_choice', None)
        if not isinstance(active_choice, dict):
            return
        ids = active_choice.get('target_instance_ids')
        if not isinstance(ids, list):
            ids = [active_choice.get('target_instance_id')] if active_choice.get('target_instance_id') is not None else []
        base_context = self._engine_loop_context(player_id, context)
        body = loop_body_from_params(params)
        items, var_name, _limit = plan_loop(
            self, base_context, params, op='for_each', items_override=list(ids),
            limit_resolver=self._engine_loop_limit,
        )
        condition = loop_condition(params)
        original_id = active_choice.get('target_instance_id')
        original_index = active_choice.get('_selected_card_index')
        original_snapshot = active_choice.get('_selected_card_ids_snapshot')
        child_cell = {}
        store = self._var_store_for_target(player_id, 'self')
        store_had_old = var_name in store
        store_old_value = store.get(var_name)

        def bind(item, index):
            active_choice['target_instance_id'] = item
            active_choice['_selected_card_index'] = index
            selected_card = self._find_card_by_instance_id(item)
            if selected_card is not None and not self._card_selectable_by_action(selected_card):
                selected_card = None
            if var_name:
                store[var_name] = self._serializable_list_item(
                    selected_card if selected_card is not None else item
                )
            child = self._engine_loop_local_var(base_context, var_name, selected_card if selected_card is not None else item)
            child['selected_card_index'] = index
            if selected_card is not None:
                child['chosen_card'] = selected_card
                child['selected_card'] = selected_card
            child_cell['context'] = child

        def run_body(item, index):
            child = child_cell.get('context') or {}
            if not self._loop_iteration_allows(player_id, card, condition, child):
                return None
            self._run_effect_list(player_id, card, body, active_choice, child)

        def unbind(paused):
            if not var_name:
                return
            if store_had_old:
                store[var_name] = store_old_value
            else:
                store.pop(var_name, None)

        try:
            active_choice['_selected_card_ids_snapshot'] = list(items)
            return run_loop_driver(
                self, items, run_body=run_body, bind=bind, unbind=unbind,
                stop_on_game_over=False, op='for_each',
            )
        finally:
            if original_id is None:
                active_choice.pop('target_instance_id', None)
            else:
                active_choice['target_instance_id'] = original_id
            if original_index is None:
                active_choice.pop('_selected_card_index', None)
            else:
                active_choice['_selected_card_index'] = original_index
            if original_snapshot is None:
                active_choice.pop('_selected_card_ids_snapshot', None)
            else:
                active_choice['_selected_card_ids_snapshot'] = original_snapshot

    def _atomic_break(self, player_id, card, params, log, choice, context):
        raise ModLoopBreak()

    def _atomic_continue(self, player_id, card, params, log, choice, context):
        raise ModLoopContinue()

    def _atomic_random(self, player_id, card, params, log, choice, context):
        branch = params.get('a', []) if random.random() < 0.5 else params.get('b', [])
        self._run_effect_list(player_id, card, branch, choice, context)












    # Round 24：``tag_add_named`` / ``tag_remove_named`` 已并入 ``add_tag`` /
    # ``remove_tag``（后者是超集：``add_tag`` 多支持 ``return_log`` / ``silent``），
    # 实现整体删除；旧名写出来会拿到 mod_spec_v2.REMOVED_ATOMIC_OPS 的显式报错。
    def _is_status_immune(self, player_id: int) -> bool:
        if self._desert_topaz_count_targeting(player_id) > 0:
            return True
        ps = self.players[player_id]
        custom = getattr(ps, 'custom_statuses', {}) or {}
        for key in ('status_immune', 'immune', '状态免疫'):
            raw = custom.get(key, 0)
            if isinstance(raw, dict):
                raw = raw.get('stacks', raw.get('stack', raw.get('value', raw.get('layers', 0))))
            try:
                if int(raw or 0) > 0:
                    return True
            except Exception:
                if raw:
                    return True
        return False

    _desert_topaz_count_targeting = equipment_placement.desert_topaz_count_targeting

    _refresh_desert_topaz_bonuses = equipment_placement.refresh_desert_topaz_bonuses

    def _is_suppressed_status_var(self, player_id: int, name: str) -> bool:
        """Return true when a custom variable is an alias for a suppressed built-in status."""
        try:
            player_id = int(player_id)
        except Exception:
            return False
        if not (0 <= player_id < len(self.players)):
            return False
        mutation_key = (player_id, str(name))
        mutation_reads = getattr(self, '_status_var_mutation_read', None)
        if mutation_reads == mutation_key or (
            isinstance(mutation_reads, (set, frozenset, list))
            and mutation_key in mutation_reads
        ):
            return False
        if not self._is_status_immune(player_id):
            return False
        # 设计 2026-09-29：三角形层数不再是状态变量（状态已废弃）。
        return False

    @contextmanager
    def _read_status_var_for_mutation(self, target_ref, name: str):
        previous = getattr(self, '_status_var_mutation_read', None)
        target_refs = target_ref if isinstance(target_ref, (list, tuple, set, frozenset)) else [target_ref]
        mutation_reads = set()
        if isinstance(previous, tuple) and len(previous) == 2:
            mutation_reads.add(previous)
        elif isinstance(previous, (set, frozenset, list)):
            mutation_reads.update(previous)
        for item in target_refs:
            if isinstance(item, int):
                mutation_reads.add((item, str(name)))
        if mutation_reads:
            self._status_var_mutation_read = frozenset(mutation_reads)
        try:
            yield
        finally:
            self._status_var_mutation_read = previous

    def _modified_attack_damage(self, base: int, card: CardInstance) -> int:
        bonus_damage = max(0, int(getattr(card, 'bonus_damage', 0)))
        bonus_cap = self._card_property_cap(card, 'bonus_damage')
        if bonus_cap is not None:
            bonus_damage = min(bonus_cap, bonus_damage)
        base += bonus_damage
        fusion = max(1, int(getattr(card, 'fusion_level', 1)))
        fission = max(1, int(getattr(card, 'fission_level', 1)))
        return math.ceil(base * fusion / fission)

    def _effect_basic(self, player_id: int, card: CardInstance, choice=None):
        dmg = self._modified_attack_damage(6, card)
        self.log_msg(f"{self.pn(player_id)}使用基本攻击！造成{dmg}伤害")
        self.deal_attack_damage(1 - player_id, dmg)

    def _effect_bone(self, player_id: int, card: CardInstance, choice=None):
        dmg = self._modified_attack_damage(12, card)
        self.log_msg(f"{self.pn(player_id)}使用骨头！造成{dmg}伤害")
        self.deal_attack_damage(1 - player_id, dmg)

    def _effect_stinger(self, player_id: int, card: CardInstance, choice=None):
        dmg = self._modified_attack_damage(20, card)
        self.log_msg(f"{self.pn(player_id)}使用刺！造成{dmg}伤害")
        self.deal_attack_damage(1 - player_id, dmg, is_precision=True)

    def _effect_sand(self, player_id: int, card: CardInstance, choice=None):
        dmg = self._modified_attack_damage(3, card)
        hits = self._card_total_hits(card, 4)
        self.log_msg(f"{self.pn(player_id)}使用沙子！造成{dmg}x{hits}伤害")
        self.deal_attack_damage(1 - player_id, dmg, hits)

    def _effect_wing(self, player_id: int, card: CardInstance, choice=None):
        dmg = self._modified_attack_damage(8, card)
        hits = self._card_total_hits(card, 2)
        self.log_msg(f"{self.pn(player_id)}使用翅膀！造成{dmg}x{hits}伤害")
        self.deal_attack_damage(1 - player_id, dmg, hits)

    def _effect_light(self, player_id: int, card: CardInstance, choice=None):
        dmg = self._modified_attack_damage(2, card)
        hits = self._card_total_hits(card, 2)
        self.log_msg(f"{self.pn(player_id)}使用轻！造成{dmg}x{hits}伤害")
        self.deal_attack_damage(1 - player_id, dmg, hits)

    def _effect_fang(self, player_id: int, card: CardInstance, choice=None):
        dmg = self._modified_attack_damage(8, card)
        dealt = self.deal_attack_damage(1 - player_id, dmg)
        if dealt > 0:
            # 平衡调整（反馈 #389）：吸血 80% → 50%（与模组 v2 步骤/文本对齐）
            heal = max(0, int(math.floor(int(dealt or 0) * 0.5)))
            if heal > 0:
                self.players[player_id].heal(heal)
            self.log_msg(f"{self.pn(player_id)}使用尖牙！造成{dealt}伤害，回复{heal}H")
        else:
            self.log_msg(f"{self.pn(player_id)}使用尖牙！未造成伤害")

    def _effect_triangle(self, player_id: int, card: CardInstance, choice=None):
        ps = self.players[player_id]
        immune = self._is_status_immune(player_id)
        base = 6 + (0 if immune else 3 * ps.triangle_stacks)
        dmg = self._modified_attack_damage(base, card)
        if int(getattr(card, 'fission_hit', 0) or 0) == 0:
            self._log_card_play(player_id, card)
        dealt = self.deal_attack_damage(1 - player_id, dmg)
        if dealt > 0 and not immune:
            if ps.triangle_stacks < 4:
                ps.triangle_stacks += 1

    def _effect_magicbone(self, player_id: int, card: CardInstance, choice=None):
        dmg = self._modified_attack_damage(15, card)
        self.deal_attack_damage(1 - player_id, dmg)
        self.log_msg(f"{self.pn(player_id)}使用魔法骨头！造成{dmg}伤害")

    def _effect_magicstinger(self, player_id: int, card: CardInstance, choice=None):
        dmg = self._modified_attack_damage(30, card)
        self.deal_attack_damage(1 - player_id, dmg, is_precision=True)
        self.log_msg(f"{self.pn(player_id)}使用魔法刺！造成{dmg}伤害")

    def _effect_fission(self, player_id: int, card: CardInstance, choice=None):
        ps = self.players[player_id]
        if choice and 'target_instance_id' in choice:
            target = ps.find_hand_card(choice['target_instance_id'])
            if target and self._card_selectable_by_action(target) and target.card_type == 'thorn':
                apply_card_fission_level(target, max(1, int(getattr(target, 'fission_level', 1))) + 2)
                self.log_msg(f"{self.pn(player_id)}使用裂变")
            else:
                self.log_msg(f"{self.pn(player_id)}使用裂变，但目标无效")
        else:
            self.log_msg(f"{self.pn(player_id)}使用裂变，但未选择目标")

    def _effect_fusion(self, player_id: int, card: CardInstance, choice=None):
        ps = self.players[player_id]
        if choice and 'target_instance_ids' in choice:
            ids = choice['target_instance_ids']
            if len(ids) < 2:
                self.log_msg(f"{self.pn(player_id)}使用聚变，但选择不足2张")
                return
            cards = [ps.find_hand_card(i) for i in ids]
            cards = [c for c in cards if c is not None and self._card_selectable_by_action(c)]
            if len(cards) < 2:
                return
            if len(cards) != 2:
                cards = cards[:2]
            if any(c.card_type != 'thorn' for c in cards) or len({c.def_id for c in cards}) != 1:
                self.log_msg(f"{self.pn(player_id)}使用聚变，但目标不是同名攻击牌")
                return
            first = cards[0]
            self._merge_fusion_card_layers(first, cards)
            for c in cards[1:]:
                ps.hand.remove(c)
                self._discard_card(ps, c)
            self.log_msg(f"{self.pn(player_id)}使用聚变")
        else:
            self.log_msg(f"{self.pn(player_id)}使用聚变，但未选择目标")

    def _effect_iris(self, player_id: int, card: CardInstance, choice=None):
        if self._status_application_blocked(1 - player_id, 'poison'):
            return
        self.players[1 - player_id].poison += 10
        self.log_msg(f"{self.pn(player_id)}使用鸢尾！敌方+10中毒")

    def _effect_fire(self, player_id: int, card: CardInstance, choice=None):
        if self._status_application_blocked(1 - player_id, 'fire'):
            return
        self.players[1 - player_id].fire += 2
        self.log_msg(f"{self.pn(player_id)}使用火！敌方+2灼烧")

    def _effect_fries(self, player_id: int, card: CardInstance, choice=None):
        self.players[player_id].heal(12)
        self.log_msg(f"{self.pn(player_id)}使用薯条：+12H")

    def _effect_rose(self, player_id: int, card: CardInstance, choice=None):
        self.players[player_id].heal(7)
        self.log_msg(f"{self.pn(player_id)}使用玫瑰：+7H")

    def _effect_manaorb(self, player_id: int, card: CardInstance, choice=None):
        self.players[player_id].gain_magic(3)
        self.log_msg(f"{self.pn(player_id)}使用魔法球：+3M")

    def _effect_coffee(self, player_id: int, card: CardInstance, choice=None):
        prev_choice = getattr(self, '_active_choice', None)
        if isinstance(choice, dict):
            self._active_choice = choice
        try:
            target_id = self._resolve_target(player_id, 'choice_target')
        finally:
            self._active_choice = prev_choice
        if not (0 <= target_id < len(self.players)):
            target_id = player_id
        ps = self.players[target_id]
        bonus = 1
        coffee_var = '\u5496\u5561\u9996\u6b21\u4f7f\u7528'
        first_marker = int(ps.custom_vars.get(coffee_var, 1 if ps.coffee_first_use else 0))
        if ps.coffee_first_use and first_marker > 0:
            bonus = 2
        ps.coffee_first_use = False
        ps.custom_vars[coffee_var] = 0
        ps.gain_elixir(bonus)
        self.log_msg(f"{self.pn(target_id)}使用咖啡：+{bonus}E")

    def _effect_chilli(self, player_id: int, card: CardInstance, choice=None):
        ps = self.players[player_id]
        if choice and 'target_instance_id' in choice:
            target = ps.find_hand_card(choice['target_instance_id'])
            if target and self._card_selectable_by_action(target):
                ps.remove_hand_card(target.instance_id)
                self._discard_card(ps, target)
                ps.draw_cards(1)
                self.log_msg(f"{self.pn(player_id)}使用辣椒，弃1张并抽1张牌")
        else:
            ps.draw_cards(1)
            self.log_msg(f"{self.pn(player_id)}使用辣椒，抽1张牌")

    def _effect_chromosome(self, player_id: int, card: CardInstance, choice=None):
        ps = self.players[player_id]
        if choice and 'target_instance_id' in choice:
            for i, c in enumerate(ps.discard):
                if c.instance_id == choice['target_instance_id'] and self._card_selectable_by_action(c):
                    found = ps.discard.pop(i)
                    if ps.can_add_to_hand():
                        found.instance_flags.add('symbiosis')
                        ps.add_to_hand(found)
                    else:
                        ps.discard.append(found)
                    self.log_msg(f"{self.pn(player_id)}使用了{card.name_cn}")
                    return
        if choice and 'target_def_id' in choice:
            target_def = choice['target_def_id']
            for i, c in enumerate(ps.discard):
                if c.def_id == target_def and self._card_selectable_by_action(c):
                    found = ps.discard.pop(i)
                    if ps.can_add_to_hand():
                        found.instance_flags.add('symbiosis')
                        ps.add_to_hand(found)
                    else:
                        ps.discard.append(found)
                    self.log_msg(f"{self.pn(player_id)}使用了{card.name_cn}")
                    return
        self.log_msg(f"{self.pn(player_id)}使用了{card.name_cn}，但未找到目标")

    def _effect_sewage(self, player_id: int, card: CardInstance, choice=None):
        # 玩家反馈：污水有时打出后什么都不摧毁。UI 允许把任意存活玩家（含
        # 自己）选为目标，旧实现只在 players[1-player_id] 里找 instance_id，
        # 选自己 / 2v2 选非正对面玩家必然落空。现在按 instance_id 在全场找，
        # 装备在谁身上就摧毁谁的；自动兜底（无选择路径）仍只打敌方一侧。
        def _try_destroy(owner_id: int, eq) -> bool:
            eq_name = eq.card_def.name_cn
            destroyed = self._destroy_equipment(owner_id, eq, source_id=player_id)
            if destroyed:
                self.log_msg(f"{self.pn(player_id)}使用污水！摧毁了{self.pn(owner_id)}的{eq_name}")
            else:
                self.log_msg(f"{self.pn(player_id)}使用污水，但装备保护抵消了摧毁")
            return destroyed

        if choice and 'target_instance_id' in choice:
            for pid in range(len(self.players)):
                eq = self.players[pid].find_equipment(choice['target_instance_id'])
                if eq is None:
                    continue
                if 'indestructible' in self._effective_card_flags(eq.card_instance):
                    self.log_msg(f"{self.pn(player_id)}使用污水，但没有可摧毁的装备")
                    return
                _try_destroy(pid, eq)
                return
            self.log_msg(f"{self.pn(player_id)}使用污水，但没有可摧毁的装备")
            return
        team_of = getattr(self, 'team_of', None)
        own_team = team_of(player_id) if callable(team_of) else None
        for pid in range(len(self.players)):
            if pid == player_id:
                continue
            if callable(team_of) and team_of(pid) == own_team:
                continue
            destroyable = [
                e for e in self.players[pid].equipment
                if 'indestructible' not in self._effective_card_flags(e.card_instance)
            ]
            if destroyable:
                _try_destroy(pid, destroyable[0])
                return
        self.log_msg(f"{self.pn(player_id)}使用污水，但没有可摧毁的装备")

    def _effect_magicsewage(self, player_id: int, card: CardInstance, choice=None):
        destroyed_count = 0
        for pid in range(len(self.players)):
            p = self.players[pid]
            to_destroy = [e for e in p.equipment if 'indestructible' not in e.card_instance.flags]
            for eq in to_destroy:
                eq_name = eq.card_def.name_cn
                destroyed = self._destroy_equipment(pid, eq, source_id=player_id)
                if destroyed:
                    destroyed_count += 1
                    self.log_msg(f"魔法污水摧毁了{self.pn(pid)}的{eq_name}")
                else:
                    self.log_msg(f"魔法污水试图摧毁{self.pn(pid)}的{eq_name}，但装备保护抵消了")
        if destroyed_count > 0:
            self.players[player_id].gain_elixir(destroyed_count)
            self.log_msg(f"{self.pn(player_id)}回复{destroyed_count}E")

    def _effect_mimic(self, player_id: int, card: CardInstance, choice=None):
        ps = self.players[player_id]
        if choice and 'target_instance_id' in choice:
            target = ps.find_hand_card(choice['target_instance_id'])
            if target:
                # 设计 9.22：拟态无法复制带唯一 tag 的牌（不再复制后补虚空）。
                if 'unique' in self._effective_card_flags(target):
                    self.log_msg(f"{self.pn(player_id)}的{card.name_cn}无法复制唯一牌{target.name_cn}")
                    return
                if not self._pay_mimic_special_cost(player_id, target, card):
                    return
                copy_card = self._make_mimic_copy_card(target)
                copy_card.mimic_discount = 0
                if ps.can_add_to_hand():
                    self._add_forced_copy_to_hand(player_id, copy_card)
                    self._note_creative_mode_mana_pool(player_id, card, target)
                    self.log_msg(f"{self.pn(player_id)}使用了{card.name_cn}")
                else:
                    self.log_msg(f"{self.pn(player_id)}使用了{card.name_cn}，但手牌已满")

    def _effect_yggdrasil(self, player_id: int, card: CardInstance, choice=None):
        target_id = self._choice_target_from_choice(choice, player_id)
        if not (0 <= target_id < len(self.players)):
            target_id = player_id
        if self.players[target_id].health <= 0:
            self._trigger_yggdrasil_effect(target_id, card, source_player_id=player_id, exile_played_card=True)
        else:
            self.players[target_id].heal(YGGDRASIL_HEAL)
            self.log_msg(
                f"{self.pn(player_id)}使用世界树之叶！"
                f"{self.pn(target_id)}回复{YGGDRASIL_HEAL}H"
            )

    def _effect_leaf(self, player_id: int, card: CardInstance, choice=None):
        pass

    def _effect_yucca(self, player_id: int, card: CardInstance, choice=None):
        pass

    def _effect_disc(self, player_id: int, card: CardInstance, choice=None):
        pass

    def _effect_battery(self, player_id: int, card: CardInstance, choice=None):
        pass

    def _effect_magicleaf(self, player_id: int, card: CardInstance, choice=None):
        pass

    def _effect_magicyucca(self, player_id: int, card: CardInstance, choice=None):
        pass

    def _effect_magicbattery(self, player_id: int, card: CardInstance, choice=None):
        pass

    def _effect_powder(self, player_id: int, card: CardInstance, choice=None):
        pass

    def _effect_goldenleaf(self, player_id: int, card: CardInstance, choice=None):
        pass

    def _effect_pincer(self, player_id: int, card: CardInstance, choice=None):
        pass

    def _effect_cancer(self, player_id: int, card: CardInstance, choice=None):
        opp = self.players[1 - player_id]
        if self._status_application_blocked(1 - player_id, 'toxic'):
            return
        opp.toxic += 1
        self.log_msg(f"{self.pn(player_id)}装备了癌细胞！敌方+1淬毒")

    def _effect_corruption(self, player_id: int, card: CardInstance, choice=None):
        self.log_msg(f"{self.pn(player_id)}装备了腐化！下回合起全场伤害x1.5")

    def _effect_mark(self, player_id: int, card: CardInstance, choice=None):
        pass

    def _effect_mine(self, player_id: int, card: CardInstance, choice=None):
        pass

    _refresh_equipment_derived_player_flags = equipment_placement.refresh_equipment_derived_player_flags

    _apply_jurassic_magic_soil_bonus = equipment_placement.apply_jurassic_magic_soil_bonus

    _remove_jurassic_magic_soil_bonus = equipment_placement.remove_jurassic_magic_soil_bonus

    _refresh_jurassic_magic_soil_bonuses = equipment_placement.refresh_jurassic_magic_soil_bonuses

    def _jurassic_lowest_selectable_enemy(self, player_id: int) -> int:
        if not self._valid_player_id(player_id):
            return -1
        if hasattr(self, 'get_enemies'):
            try:
                enemy_ids = list(self.get_enemies(player_id))
            except Exception:
                enemy_ids = []
        else:
            enemy_ids = [pid for pid in range(len(self.players)) if pid != player_id]
        candidates = [
            pid for pid in enemy_ids
            if self._target_can_be_selected(player_id, pid, allow_self=False)
        ]
        if not candidates:
            return -1
        lowest_health = min(int(getattr(self.players[pid], 'health', 0) or 0) for pid in candidates)
        tied = [pid for pid in candidates if int(getattr(self.players[pid], 'health', 0) or 0) == lowest_health]
        return random.choice(tied)

    def _bio_status_value(self, player_id: int, name: str) -> int:
        aliases = {
            'debt': ('bio:debt', 'debt', '负债'),
            'extra_healing': ('bio:extra_healing', 'extra_healing', '额外回复'),
            'shield_conversion': ('bio:shield_conversion', 'shield_conversion', '护盾转化'),
        }
        return self._custom_status_value(player_id, *aliases.get(name, (name,)))

    def _bio_set_status_value(self, player_id: int, name: str, value: int):
        aliases = {
            'debt': ('bio:debt', 'debt', '负债'),
            'extra_healing': ('bio:extra_healing', 'extra_healing', '额外回复'),
            'shield_conversion': ('bio:shield_conversion', 'shield_conversion', '护盾转化'),
        }
        keys = aliases.get(name, (name,))
        self._set_custom_status_alias_group(player_id, keys[0], keys, max(0, int(value or 0)))

    def _bio_active_equipment_targeting(self, target_id: int, *marks: str):
        for owner_id, eq in self._iter_equipment_targeting_player(target_id):
            if any(self._equipment_has_mark(eq, mark) for mark in marks):
                yield owner_id, eq

    def _active_equipment_targeting_flag(self, target_id: int, *flags: str):
        """Active equipment targeting ``target_id`` that declares any of *flags*."""
        for owner_id, eq in self._iter_equipment_targeting_player(target_id):
            card = getattr(eq, 'card_instance', None)
            if any(self._card_has_flag(card, flag) for flag in flags):
                yield owner_id, eq

    def _bio_active_equipment_targeting_flag(self, target_id: int, *flags: str):
        yield from self._active_equipment_targeting_flag(target_id, *flags)

    def _jurassic_active_equipment_targeting_flag(self, target_id: int, *flags: str):
        yield from self._active_equipment_targeting_flag(target_id, *flags)

    def _declared_card_value(self, card_or_def, key, default=None):
        """Read a raw top-level key from the card's data resource (mod.json)."""
        card_def = getattr(card_or_def, 'card_def', card_or_def)
        resource = getattr(card_def, 'v2_resource', None)
        if isinstance(resource, dict) and key in resource:
            return resource.get(key)
        value = getattr(card_def, key, None)
        return default if value is None else value

    def _equipment_card_label(self, equipment) -> str:
        """Display name of the card carried by an equipment instance."""
        card = getattr(equipment, 'card_instance', None)
        return str(getattr(card, 'name_cn', '') or getattr(equipment, 'def_id', '') or '')

    def _bio_stem_cell_after_health_loss(self, target_id: int, amount: int):
        if not self._valid_player_id(target_id):
            return
        amount = max(0, int(amount or 0))
        if amount <= 0:
            return
        for _, eq in list(self._active_equipment_targeting_flag(target_id, 'health_loss_layers')):
            custom = getattr(eq, 'custom_vars', {}) or {}
            custom['layers'] = max(0, int(custom.get('layers', 0) or 0)) + amount
            eq.custom_vars = custom

    def _bio_is_magic_card(self, card: Optional[CardInstance]) -> bool:
        if card is None:
            return False
        values = self._card_local_id_values(card)
        values.update({
            str(getattr(card, 'name_en', '') or ''),
            str(getattr(getattr(card, 'card_def', None), 'name_en', '') or ''),
        })
        return any(
            value.strip().lower().replace('_', ' ').replace('-', ' ').startswith('magic ')
            or value.strip().lower().replace('_', '').replace('-', '').startswith('magic')
            for value in values
            if value
        )

    def _bio_after_card_payment(self, player_id: int, card: CardInstance):
        if not self._valid_player_id(player_id):
            return
        ps = self.players[player_id]
        paid_e = max(0, int(getattr(card, '_paid_e_this_play', 0) or 0))
        paid_m = max(0, int(getattr(card, '_paid_m_this_play', 0) or 0))
        for _, eq in list(self._active_equipment_targeting_flag(player_id, 'shield_on_paid_elixir')):
            if paid_e > 0:
                self._add_custom_status_value(player_id, 'jungle:shield', paid_e)
                self.log_msg(
                    f"{self.pn(player_id)}的{self._equipment_card_label(eq)}使其获得{paid_e}层护盾")
        for _, eq in list(self._active_equipment_targeting_flag(player_id, 'shield_on_paid_any')):
            shield = paid_e + paid_m
            if shield > 0:
                self._add_custom_status_value(player_id, 'jungle:shield', shield)
                self.log_msg(
                    f"{self.pn(player_id)}的{self._equipment_card_label(eq)}使其获得{shield}层护盾")
            self.deal_attack_damage(
                player_id,
                2,
                1,
                attacker_id=player_id,
                source_card=eq.card_instance,
                ignore_untargetable=True,
            )

        if bool(ps.custom_vars.get('bio_blood_chromosome_active')):
            played_count = int(ps.cards_played_this_turn.get(card.def_id, 0) or 0)
            if played_count >= 2 and not self._bio_is_magic_card(card):
                dealt = self.deal_attack_damage(
                    player_id,
                    3,
                    1,
                    attacker_id=player_id,
                    source_card=card,
                    ignore_untargetable=True,
                )
                ps.gain_elixir(1)
                self.log_msg(f"{self.pn(player_id)}的血染色体使其受到{dealt}D并回复1E")

    def _bio_apply_debt_after_recovery(self, player_id: int):
        debt = self._bio_status_value(player_id, 'debt')
        if debt <= 0:
            return
        ps = self.players[player_id]
        lost = 0
        if not self._is_status_immune(player_id):
            lost = min(1, max(0, int(ps.elixir or 0)))
            ps.elixir = max(0, int(ps.elixir or 0) - lost)
        self._bio_set_status_value(player_id, 'debt', debt - 1)
        if lost > 0:
            self.log_msg(f"{self.pn(player_id)}的负债使其失去1E")

    def _bio_turn_start_setup(self, player_id: int):
        if not self._valid_player_id(player_id):
            return
        ps = self.players[player_id]
        pending = ps.custom_vars.pop('bio_job_application_pending', [])
        if not isinstance(pending, list):
            pending = [pending]
        ps.custom_vars['bio_job_application_active'] = [
            int(pid) for pid in pending
            if str(pid).lstrip('-').isdigit() and self._valid_player_id(int(pid))
        ]
        ps.custom_vars['bio_opal_used_this_turn'] = False

    def _bio_turn_end_cleanup(self, player_id: int):
        if not self._valid_player_id(player_id):
            return
        ps = self.players[player_id]
        for key in (
            'bio_blood_chromosome_active',
            'bio_job_application_active',
            'bio_opal_used_this_turn',
        ):
            ps.custom_vars.pop(key, None)

    def _bio_after_damage_hit(self, target_id: int, amount: int):
        if amount <= 0 or not self._valid_player_id(target_id) or self.current_player != target_id:
            return
        ps = self.players[target_id]
        for _, eq in list(self._active_equipment_targeting_flag(target_id, 'damage_hit_temp_swift')):
            candidates = [
                card for card in ps.hand
                if int(getattr(card, 'cost_e', 0) or 0) > 0 and self._card_selectable_by_action(card)
            ]
            if not candidates:
                continue
            selected = random.choice(candidates)
            selected.temp_swift_value = max(0, int(getattr(selected, 'temp_swift_value', 0) or 0)) + 1
            selected.instance_flags.add('temp_swift')
            self.log_msg(
                f"{self.pn(target_id)}的{self._equipment_card_label(eq)}使{selected.name_cn}获得1层暂时迅捷")
        for _, eq in list(self._active_equipment_targeting_flag(target_id, 'damage_hit_magic_swift')):
            candidates = [
                card for card in ps.hand
                if int(getattr(card, 'cost_m', 0) or 0) > 0 and self._card_selectable_by_action(card)
            ]
            if not candidates:
                continue
            selected = random.choice(candidates)
            selected.magic_swift_value = max(0, int(getattr(selected, 'magic_swift_value', 0) or 0)) + 2
            selected.instance_flags.add('magic_swift')
            self.log_msg(
                f"{self.pn(target_id)}的{self._equipment_card_label(eq)}使{selected.name_cn}获得2层魔力迅捷")

    _bio_dna_candidates_for_card = dna_replacement_candidates

    def _bio_queue_dna_turn_start(self, player_id: int, resume_handler: str) -> bool:
        if not self._valid_player_id(player_id):
            return False
        ps = self.players[player_id]
        queue = []
        dna_equipment = list(self._bio_active_equipment_targeting_flag(player_id, 'dna_turn_transform'))
        if not dna_equipment:
            # Round 10 built-in fallback: definitions/records that only carry the
            # historical ``mark:bio:dna`` still transform a card each turn.
            from gtn.rules.card_declarations import builtin_legacy_marks
            dna_equipment = list(self._bio_active_equipment_targeting(
                player_id, *builtin_legacy_marks('dna_turn_transform')))
        for owner_id, eq in dna_equipment:
            if any(self._bio_dna_candidates_for_card(hand_card) for hand_card in ps.hand):
                queue.append({
                    'owner_id': owner_id,
                    'equipment_instance_id': getattr(eq.card_instance, 'instance_id', None),
                    'card': eq.card_instance.to_dict(),
                })
        if not queue:
            return False
        self.custom_vars['bio_dna_turn_queue'] = queue
        self.custom_vars['bio_dna_resume_handler'] = str(resume_handler or '')
        return self._bio_queue_next_dna_choice(player_id)

    def _bio_queue_next_dna_choice(self, player_id: int) -> bool:
        queue = self.custom_vars.get('bio_dna_turn_queue')
        if not isinstance(queue, list):
            return False
        ps = self.players[player_id]
        while queue:
            entry = queue.pop(0)
            eligible = [card for card in ps.hand if self._bio_dna_candidates_for_card(card)]
            if not eligible:
                continue
            self._fire_window_open_hook(
                'on_choice_window', player_id, player_id, None,
                window='choice', choice_type='choose_card_from_hand', def_id='',
            )
            self.pending_choice = {
                'player_id': player_id,
                'choice_type': 'choose_card_from_hand',
                'choice_params': {
                    'cancellable': False,
                    'title': 'DNA：选择要变换的手牌',
                    'message': '选择1张当前E消耗不超过4E的手牌',
                },
                'card': entry.get('card'),
                'hand_cards': [card.to_dict() for card in eligible],
                'target_player_id': player_id,
                'bio_dna_turn_start': True,
            }
            return True
        self.custom_vars.pop('bio_dna_turn_queue', None)
        return False

    def _bio_finish_dna_turn_start(self, player_id: int):
        resume_handler = str(self.custom_vars.pop('bio_dna_resume_handler', '') or '')
        if resume_handler:
            handler = getattr(self, resume_handler, None)
            if callable(handler):
                handler(player_id)

    def _bio_resolve_dna_choice(self, player_id: int, pending: dict, choice: Optional[dict]) -> dict:
        self.pending_choice = None
        selected = None
        try:
            selected = self.players[player_id].find_hand_card(int((choice or {}).get('target_instance_id')))
        except Exception:
            selected = None
        candidates = self._bio_dna_candidates_for_card(selected) if selected is not None else []
        if selected is not None and candidates:
            replacement = CardInstance(random.choice(candidates))
            replacement.instance_id = selected.instance_id
            replacement.temp_swift_value = max(0, int(getattr(replacement, 'temp_swift_value', 0) or 0)) + 1
            replacement.instance_flags.add('temp_swift')
            ps = self.players[player_id]
            index = ps.hand.index(selected)
            ps.hand[index] = replacement
            self.log_msg(f"{self.pn(player_id)}的DNA完成一次手牌变换，并使该牌获得1层暂时迅捷")
        if self._bio_queue_next_dna_choice(player_id):
            # 反馈 #167：这里必须把「下一个 DNA 选择」的完整内容一起返回。
            # 只回 ``needs_choice`` 的话，服务端会再发一次空的 choice_request
            # （下一个选择的实际内容是从 broadcast 里带过去的），客户端会被这个
            # 空请求顶掉真实窗口，于是多个 DNA 每回合只能变换一次。
            pending = self.pending_choice or {}
            return {
                'success': True,
                'needs_choice': True,
                'choice_type': pending.get('choice_type', ''),
                'choice_params': pending.get('choice_params', {}),
                'card': pending.get('card', {}),
                'target_player_id': pending.get('target_player_id'),
                'hand_cards': pending.get('hand_cards', []),
            }
        self._bio_finish_dna_turn_start(player_id)
        return {'success': True}

    _bio_queue_auto_play = queued_auto_play._bio_queue_auto_play
    _bio_drain_auto_play_queue = queued_auto_play._bio_drain_auto_play_queue
    _bio_after_card_used = queued_auto_play._bio_after_card_used

    def _bio_indictment_converts_damage(self, target_id: int, amount: int,
                                        damage_type: Optional[str], damage_tag: Optional[str],
                                        source_card: Optional[CardInstance] = None) -> bool:
        amount = max(0, int(amount or 0))
        if amount <= 0 or not self._valid_player_id(target_id):
            return False
        source_card = source_card or getattr(self, '_active_v2_card', None)
        if source_card is None:
            return False
        # Round 40 / 批次 AE-3：标记从实例属性搬进 ``custom_vars``（起诉书的数据
        # 现在写 ``card_var_change``），读取方跟着换 ``custom_vars``。
        marker = (getattr(source_card, 'custom_vars', None) or {}).get('_bio_indictment_target_id', -1)
        if int(marker or -1) != target_id:
            return False
        is_physical = damage_type == DAMAGE_TYPE_PHYSICAL
        is_electric = str(damage_tag or '') in (DAMAGE_TAG_BATTERY, 'electric', '电伤')
        if not (is_physical or is_electric):
            return False
        self._add_custom_status_value(target_id, 'jungle:shield', amount)
        self.log_msg(f"{self.pn(target_id)}的起诉书将{amount}点伤害转化为{amount}层护盾")
        return True

    def _jurassic_active_equipment_targeting(self, target_id: int, *marks: str):
        for owner_id, eq in self._iter_equipment_targeting_player(target_id):
            if any(self._equipment_has_mark(eq, mark) for mark in marks):
                yield owner_id, eq

    def _jurassic_redirect_healing(self, player_id: int, amount: int) -> int:
        amount = max(0, int(amount or 0))
        if amount <= 0:
            return 0
        amount = self._run_declared_heal_modifiers(player_id, amount)
        if amount <= 0:
            return 0
        # 护盾转化也走 ``on_heal_pre``（priority 20），转换后 heal_amount 归 0，
        # 因此这里直接返回，不会走到牙齿改判。
        tooth = next(self._active_equipment_targeting_flag(player_id, 'heal_redirect_to_attack'), None)
        if tooth is None:
            return amount
        enemy_id = self._jurassic_lowest_selectable_enemy(player_id)
        if enemy_id < 0:
            return amount
        _, eq = tooth
        dealt = self.deal_attack_damage(
            enemy_id,
            amount,
            1,
            attacker_id=player_id,
            source_card=eq.card_instance,
        )
        self.log_msg(
            f"{self.pn(player_id)}的{self._equipment_card_label(eq)}将{amount}H转为对{self.pn(enemy_id)}的{dealt}D")
        return 0

    def _jurassic_redirect_magic_gain(self, player_id: int, amount: int) -> int:
        amount = max(0, int(amount or 0))
        if amount <= 0:
            return 0
        if amount > 1:
            magic_dna = list(self._active_equipment_targeting_flag(player_id, 'magic_gain_to_elixir'))
            if magic_dna:
                gained_e = 2 * len(magic_dna)
                self.players[player_id].gain_elixir(gained_e)
                self.log_msg(
                    f"{self.pn(player_id)}的{self._equipment_card_label(magic_dna[0][1])}阻止{amount}M回复并回复{gained_e}E")
                return 0
        tooth = next(self._active_equipment_targeting_flag(player_id, 'magic_gain_to_attack'), None)
        if tooth is None:
            return amount
        enemy_id = self._jurassic_lowest_selectable_enemy(player_id)
        if enemy_id < 0:
            return amount
        _, eq = tooth
        # 设计 9.22：每回合因此造成的伤害至多 20D，超出部分照常回魔。
        tooth_key = 'jurassic_magic_tooth_damage_this_turn'
        tooth_ps = self.players[player_id]
        tooth_dealt = max(0, int((getattr(tooth_ps, 'custom_vars', {}) or {}).get(tooth_key, 0) or 0))
        if tooth_dealt >= 20:
            return amount
        damage = min(amount * 3, 20 - tooth_dealt)
        dealt = self.deal_attack_damage(
            enemy_id,
            damage,
            1,
            attacker_id=player_id,
            source_card=eq.card_instance,
        )
        try:
            tooth_ps.custom_vars[tooth_key] = tooth_dealt + int(dealt or 0)
        except Exception:
            pass
        self.log_msg(
            f"{self.pn(player_id)}的{self._equipment_card_label(eq)}将{amount}M转为对{self.pn(enemy_id)}的{dealt}D")
        return 0

    def _hel_rebound_discard_after_crit(self, player_id: int, source_card=None):
        """设计 9.22（筹码）：回转牌在其他卡牌暴击时进入弃牌堆。"""
        if not (0 <= player_id < len(self.players)):
            return
        ps = self.players[player_id]
        for rebound_card in list(ps.hand):
            if rebound_card is source_card or 'rebound' not in rebound_card.flags:
                continue
            if rebound_card in ps.hand:
                ps.hand.remove(rebound_card)
                self._discard_card(ps, rebound_card)
                self.log_msg(f"{self.pn(player_id)}的{rebound_card.name_cn}因其他卡牌暴击进入弃牌堆")

    def _clear_status_immune_aliases(self, player_id: int):
        if not (0 <= player_id < len(self.players)):
            return
        ps = self.players[player_id]
        ps.custom_statuses = getattr(ps, 'custom_statuses', {}) or {}
        for key in ('status_immune', 'immune', '状态免疫'):
            ps.custom_statuses.pop(key, None)

    def _equipment_effect_target_id(self, eq: EquipmentInstance, fallback_owner_id: int) -> int:
        try:
            target_id = int(getattr(eq, 'effect_target', fallback_owner_id))
        except Exception:
            target_id = fallback_owner_id
        if not (0 <= target_id < len(self.players)):
            target_id = fallback_owner_id
        return target_id

    def _has_other_pill_targeting(self, target_id: int, exclude_eq: Optional[EquipmentInstance] = None) -> bool:
        if not (0 <= target_id < len(self.players)):
            return False
        for owner_id, player in enumerate(self.players):
            for candidate in getattr(player, 'equipment', []) or []:
                if candidate is exclude_eq:
                    continue
                if not self._equipment_runtime_active(candidate):
                    continue
                if not self._card_has_flag(getattr(candidate, 'card_instance', None), 'status_immune_equipment'):
                    continue
                if self._equipment_effect_target_id(candidate, owner_id) == target_id:
                    return True
        return False

    def _has_other_sponge_targeting(self, target_id: int, exclude_eq: Optional[EquipmentInstance] = None) -> bool:
        if not (0 <= target_id < len(self.players)):
            return False
        for owner_id, player in enumerate(self.players):
            for candidate in getattr(player, 'equipment', []) or []:
                if candidate is exclude_eq:
                    continue
                if not self._equipment_runtime_active(candidate):
                    continue
                if not self._card_has_flag(getattr(candidate, 'card_instance', None), 'sponge_active_projection'):
                    continue
                if self._equipment_effect_target_id(candidate, owner_id) == target_id:
                    return True
        return False

    def _cleanup_equipment_derived_effects(self, owner_id: int, eq: EquipmentInstance,
                                           *, run_destroy_event: bool = True) -> None:
        if not (0 <= owner_id < len(self.players)) or eq is None:
            return
        effect_target_id = self._equipment_effect_target_id(eq, owner_id)
        was_sealed_suspended = bool((getattr(eq, 'custom_vars', {}) or {}).get('_sewers_sealed_suspended'))
        non_stack_active = self._non_stack_equipment_is_active(eq)
        if self._card_has_flag(getattr(eq, 'card_instance', None), 'tracked_max_health_projection'):
            self._remove_jurassic_magic_soil_bonus(eq)
        if self._card_has_flag(getattr(eq, 'card_instance', None), 'electric_web_cleanup'):
            self._cleanup_electric_web_draw_damage(eq)
        from gtn.rules.declared_card_effects import apply_equipment_projection
        apply_equipment_projection(self, owner_id, eq, 'cleanup',
                                   run_destroy_event=run_destroy_event,
                                   was_sealed=was_sealed_suspended)
        # A transformation removes persistent equip bonuses, but is not a
        # destruction and must not run offensive destroy effects (for example Sponge).

        is_pill = self._card_has_flag(getattr(eq, 'card_instance', None), 'status_immune_equipment')
        has_destroy_script = self._has_card_event(eq.card_def, 'equipment_destroy')
        if run_destroy_event and has_destroy_script and non_stack_active:
            self._run_card_event(owner_id, eq.card_instance, 'equipment_destroy', None,
                                 {'source_id': owner_id, 'target_id': effect_target_id,
                                  'equipment_owner_id': owner_id})
        elif (
            self._card_has_flag(getattr(eq, 'card_instance', None), 'sponge_destroy_effect')
            and non_stack_active
            and self.players[effect_target_id].sponge_active
            and not self._has_other_sponge_targeting(effect_target_id, exclude_eq=eq)
        ):
            target_state = self.players[effect_target_id]
            poison_layers = target_state.poison
            target_state.sponge_active = False
            target_state.poison = 0
            if poison_layers > 0:
                physical_dmg = poison_layers * 2
                old_health = target_state.health
                target_state.health -= physical_dmg
                self._apply_shield_clamp_to_health(target_state, effect_target_id, old_health)
                health_lost = max(
                    0,
                    int(old_health or 0) - max(0, int(target_state.health or 0)),
                )
                self._bio_stem_cell_after_health_loss(effect_target_id, health_lost)
                self._note_achievement_health(effect_target_id)
                self.log_msg(f"海绵被摧毁！{self.pn(effect_target_id)}去除{poison_layers}层中毒，受到{physical_dmg}点物理伤害")
                self._check_yggdrasil(effect_target_id)
            else:
                self.log_msg("海绵被摧毁！无中毒层数")

        if is_pill:
            other_pill_covers_target = self._has_other_pill_targeting(
                effect_target_id,
                exclude_eq=eq,
            )
            if (
                not (run_destroy_event and has_destroy_script)
                and not other_pill_covers_target
            ):
                self._clear_status_immune_aliases(effect_target_id)
                self.log_msg("药丸被摧毁！状态免疫失效")
            # Clean up immunity that may have been applied to the equipment owner by older
            # owner-derived Pill logic. Keep it if another active Pill still targets them.
            if owner_id != effect_target_id and not self._has_other_pill_targeting(owner_id, exclude_eq=eq):
                self._clear_status_immune_aliases(owner_id)

        root_layers = 0
        try:
            root_layers = int((getattr(eq, 'custom_vars', {}) or {}).get('jungle_root_layers', 0) or 0)
        except Exception:
            root_layers = 0
        if root_layers > 0 and not was_sealed_suspended:
            current = self._custom_status_value(effect_target_id, 'jungle:root_status', 'jungle:root', 'root_status')
            self._set_custom_status_alias_group(
                effect_target_id,
                'jungle:root_status',
                ('jungle:root_status', 'jungle:root', 'root_status'),
                max(0, current - root_layers),
            )
        if root_layers > 0:
            eq.custom_vars['jungle_root_layers'] = 0
        eq.custom_vars.pop('_sewers_sealed_suspended', None)
        eq.custom_vars.pop('_sewers_sealed_skip_boundary', None)
        eq.custom_vars.pop('sewers_sealed', None)

        self._apply_prop_snapshot_restore_on_leave(effect_target_id, eq)

    def _destroy_equipment(self, owner_id: int, eq: EquipmentInstance, check_protection: bool = True,
                           source_id: Optional[int] = None) -> bool:
        ps = self.players[owner_id]
        if 'indestructible' in eq.card_instance.flags:
            return False
        if check_protection and int(getattr(eq, 'armor', 0) or 0) > 0:
            eq.armor = max(0, int(getattr(eq, 'armor', 0) or 0) - 1)
            self.log_msg(f"{self.pn(owner_id)}的{eq.card_def.name_cn}装备护甲抵消了摧毁（剩余{eq.armor}）")
            return False
        if check_protection and ps.equipment_protection > 0:
            ps.equipment_protection -= 1
            self.log_msg(f"{self.pn(owner_id)}的装备保护抵消了摧毁！")
            return False
        self._cleanup_equipment_derived_effects(owner_id, eq, run_destroy_event=True)
        ps.equipment.remove(eq)
        if 'exile' in self._effective_card_flags(eq.card_instance):
            self._put_card_in_exile(owner_id, eq.card_instance)
        else:
            self._discard_card(ps, eq.card_instance)
        self._refresh_equipment_derived_player_flags(owner_id)
        self._refresh_hand_limit_bonuses()
        self._note_achievement_equipment_destroyed(source_id)
        self._note_achievement_equipment_count(owner_id)
        self._dispatch_card_event('equipment_destroyed', owner_id if source_id is None else source_id,
                                  eq.card_instance, target_id=owner_id,
                                  equipment=eq, equipment_owner_id=owner_id)
        return True

    def end_turn(self, player_id: int) -> dict:
        if self.current_player != player_id:
            return {'success': False, 'error': '不是你的回合'}
        if self.pending_response is not None:
            return {'success': False, 'error': '等待反制响应'}
        # #321：自己还有未完成的选择（如磁铁的抽牌选择）时不能结束回合——
        # 此前允许结束，选牌窗跨回合残留在界面上且点击无效。
        pending_choice = self.pending_choice
        if isinstance(pending_choice, dict) and int(pending_choice.get('player_id', -1)) == int(player_id):
            return {'success': False, 'error': '请先完成当前选择'}
        self._end_player_turn(player_id)
        return {'success': True}

    def _end_player_turn(self, player_id: int):
        if not settle_turn_end(self, player_id):
            return
        if player_id == self.first_player:
            self._start_player_turn(1 - self.first_player)
        else:
            self._end_round()

    def _void_exile_card(self, owner_id: int, card: CardInstance):
        if not (0 <= owner_id < len(self.players)) or card is None:
            return
        ps = self.players[owner_id]
        already_exiled = card in ps.exile
        self._put_card_in_exile(owner_id, card, trigger=False)
        self.log_msg(f"{self.pn(owner_id)}的{card.name_cn}因虚无被放逐")
        if not already_exiled:
            self._handle_card_exiled(owner_id, card)
        context = {
            'event': 'void_exile',
            'current_event': 'void_exile',
            'source_id': owner_id,
            'target_id': owner_id,
            'void_exiled_card': card,
        }
        if self._has_card_event(getattr(card, 'card_def', None), 'on_void_exile'):
            self._run_card_event(owner_id, card, 'on_void_exile', None, context)
        # Singularity listens globally for cards exiled by Void.
        for eq_owner_id, owner in enumerate(getattr(self, 'players', []) or []):
            for eq in list(getattr(owner, 'equipment', []) or []):
                if not self._card_has_flag(getattr(eq, 'card_instance', None), 'punish_void_exile'):
                    continue
                if not self._non_stack_equipment_is_active(eq):
                    continue
                target_id = int(getattr(eq, 'effect_target', eq_owner_id))
                if not self._valid_player_id(target_id):
                    continue
                self._deal_direct_damage(
                    target_id,
                    2,
                    '奇点',
                    eq_owner_id,
                    damage_type=DAMAGE_TYPE_MAGIC,
                    damage_tag=DAMAGE_TAG_BATTERY,
                )

    def _run_owner_turn_end_equipment(self, player_id: int):
        if not (0 <= player_id < len(self.players)):
            return
        for owner_id, eq in self._iter_equipment_targeting_player(player_id):
            if not self._has_card_event(eq.card_def, 'owner_turn_end'):
                continue
            target_id = getattr(eq, 'effect_target', owner_id)
            if not isinstance(target_id, int) or not (0 <= target_id < len(self.players)):
                target_id = player_id
            self._run_card_event(owner_id, eq.card_instance, 'owner_turn_end', None, {
                'event': 'owner_turn_end',
                'source_id': owner_id,
                'target_id': target_id,
                'current_equipment': eq,
                'selected_equipment_instance_id': getattr(eq.card_instance, 'instance_id', None),
                'selected_equipment_owner_id': owner_id,
            })

    def _decay_equipment_armor_end_turn(self, player_id: int):
        if not (0 <= player_id < len(self.players)):
            return
        for eq in list(self.players[player_id].equipment):
            armor = int(getattr(eq, 'armor', 0) or 0)
            if armor > 0:
                eq.armor = max(0, armor - 1)
            if self.game_over or getattr(self, 'pending_v2_ui', None):
                return

    def _end_round(self):
        self.round_num += 1
        if self.game_over:
            return
        self._start_draw_phase()

    def get_counter_cards(self, player_id: int, trigger_type: str) -> List[CardInstance]:
        ps = self.players[player_id]
        return [
            c for c in ps.hand
            if c.card_def.response_trigger == trigger_type
            and self._counter_card_can_counter_pending(player_id, c)
        ]

    def get_enemy_equipment(self, player_id: int) -> List[EquipmentInstance]:
        return self.players[1 - player_id].equipment

    def _data_step_targets(self, player_id, card, selector, context=None):
        """Round 32 / 批次 AA：按 v2 运行时的词表解析一步的目标玩家集合。

        生命 / 资源 / 抽牌三族原先由运行时用 ``resolve_v2_target`` +
        ``_as_player_list`` 解析目标，里面有一组只有运行时认得的"上下文集合"
        选择器（``all_selectable`` / ``play_targets`` / ``target_players`` …）；
        合并进引擎原子后必须沿用同一套解析，否则 4 人局的
        ``target:"all_selectable"`` 会从"全队"退化成"自己"。
        运行时解析为空时回落引擎自己的选择器词表（老效果表的写法国）。
        """

        resolved = []
        try:
            from mod_runtime_v2 import _as_player_list as _rt_player_list
            from mod_runtime_v2 import resolve_v2_target as _rt_resolve_target
            runtime_context = dict(context) if isinstance(context, dict) else {}
            runtime_context.setdefault('source_player', player_id)
            resolved = list(_rt_player_list(self, _rt_resolve_target(self, runtime_context, selector)))
        except Exception:
            resolved = []
        if not resolved:
            resolved = self._list_effect_targets(player_id, card, selector, context)
        return [target_id for target_id in resolved if self._valid_player_id(target_id)]

    def _list_effect_targets(self, player_id, card, selector, context=None):
        """Resolve a data-step target selector into a de-duplicated player list.

        A wide-strike play records every chosen target in the effect context, so
        generic atoms must expand that instead of collapsing back to one player.
        Accepts a single selector, an explicit list of selectors or plain ids.
        """
        if context is None or not isinstance(context, dict):
            context = getattr(self, '_active_effect_context', {}) or {}
        if isinstance(selector, (list, tuple, set)):
            resolved = []
            for item in selector:
                for target_id in self._list_effect_targets(player_id, card, item, context):
                    if target_id not in resolved:
                        resolved.append(target_id)
            return resolved
        if isinstance(selector, str) and selector.strip().lower() in (
            'target', 'event_target', 'chosen_target', 'choice_target', 'wide_strike_targets',
        ):
            if selector.strip().lower() == 'wide_strike_targets':
                expanded = []
                for target_id in self._wide_strike_target_ids(player_id, card):
                    if target_id not in expanded:
                        expanded.append(target_id)
                if expanded:
                    return expanded
            recorded = recorded_play_targets(self, context)
            if recorded:
                return recorded
        try:
            raw_targets = self._resolve_targets(player_id, selector)
        except Exception:
            raw_targets = []
        return [target_id for target_id in raw_targets if self._valid_player_id(target_id)]

    def _card_needs_choice(self, card: CardInstance) -> bool:
        # Round 7：原先按 def_id 硬编码的 8 张卡（裂变/融合/拟态/染色体/污水/辣椒/罗盘/磁铁）
        # 已由卡数据的 ``request(type:"card")`` / ``request(type:"zone")``（Round 29 前的
        # ``choose_from_discard``）步骤覆盖；
        # 这里只保留 legacy ``effects`` 通道（第三方包兼容）。
        if card.card_def.effects:
            for e in card.card_def.effects:
                if isinstance(e, dict) and self._request_kind_of(e) in ('card', 'zone'):
                    return True
        return False
    def _get_choice_type(self, card: CardInstance) -> str:
        # Round 7：卡名名单已删除，选择类型由数据步骤（``_choice_type_for_effect``）给出；
        # 这里只保留 legacy ``effects`` 通道（第三方包兼容）。
        if card.card_def.effects:
            for e in card.card_def.effects:
                if isinstance(e, dict):
                    t = e.get('type', '')
                    if t == 'steal_enemy_card':
                        return 'choose_from_enemy_hand'
                    if self._request_kind_of(e):
                        return self._choice_type_for_effect(e, card)
        return ''
    def _eval_expr(self, player_id, expr, card=None):
        if isinstance(expr, (int, float, bool)):
            return expr
        if isinstance(expr, str):
            text = expr.strip()
            if text and text[0] in '{[':
                try:
                    return self._eval_expr(player_id, json.loads(text), card)
                except Exception:
                    pass
            try:
                return int(expr)
            except Exception:
                return expr
        if not isinstance(expr, dict):
            return 0
        ref = expr.get('ref')
        if ref == 'var':
            tid = self._resolve_target(player_id, expr.get('target', 'self'))
            name = str(expr.get('name', 'var'))
            if self._is_suppressed_status_var(tid, name):
                return 0
            return int(self.players[tid].custom_vars.get(name, 0))
        if ref == 'target_attribute':
            tid = self._resolve_target(player_id, expr.get('target', 'self'))
            return int(self._get_player_property_value(tid, expr.get('attr', 'health')))
        if ref == 'math_op':
            a = int(self._eval_expr(player_id, expr.get('a', 0), card))
            b = int(self._eval_expr(player_id, expr.get('b', 0), card))
            op = expr.get('op', '+')
            if op == '+': return a + b
            if op == '-': return a - b
            if op == '*': return a * b
            if op == '/': return 0 if b == 0 else a // b
            return 0
        if ref == 'status_count':
            tid = self._resolve_target(player_id, expr.get('target', 'self'))
            ps = self.players[tid]
            status = str(expr.get('status', ''))
            counts = {
                'poison': ps.poison,
                '中毒': ps.poison,
                'burn': ps.fire,
                'fire': ps.fire,
                '灼烧': ps.fire,
                'toxic': ps.toxic,
                '淬毒': ps.toxic,
                'dodge': ps.dodge,
                '闪避': ps.dodge,
                'equip_protection': ps.equipment_protection,
                'equipment_protection': ps.equipment_protection,
                '装备摧毁保护': ps.equipment_protection,
                '装备保护': ps.equipment_protection,
            }
            if status in counts:
                return int(counts.get(status, 0))
            # Round 19: names outside the built-in table (``hel:luck`` and the
            # rest of ``custom_statuses``) read through the shared, immune-aware
            # accessor, so data conditions such as ``幸运 + 4 > 12`` are
            # expressible without an engine-side per-card branch.
            return int(self._get_status_count(tid, status))
        if ref == 'hand_size':
            tid = self._resolve_target(player_id, expr.get('target', 'self'))
            return len(self.players[tid].hand)
        if ref == 'hand_limit':
            tid = self._resolve_target(player_id, expr.get('target', 'self'))
            return self.players[tid].hand_limit()
        if ref == 'discard_size':
            tid = self._resolve_target(player_id, expr.get('target', 'self'))
            return len(self.players[tid].discard)
        if ref == 'exile_size':
            tid = self._resolve_target(player_id, expr.get('target', 'self'))
            return len(self.players[tid].exile)
        if ref == 'deck_remaining':
            tid = self._resolve_target(player_id, expr.get('target', 'self'))
            return len(self.players[tid].deck)
        if ref == 'turn_number':
            return int(self.round_num)
        if ref == 'play_count':
            return int(getattr(card, 'play_count', 0)) if card is not None else 0
        if ref == 'equip_turns':
            return int(getattr(card, 'equip_turns', 0)) if card is not None else 0
        if ref == 'durability':
            return int(getattr(card, 'durability', 0)) if card is not None else 0
        if ref == 'incoming_damage':
            return int(self._incoming_damage_hint[player_id])
        if ref == 'last_damage':
            tid = self._resolve_target(player_id, expr.get('target', 'self')) if isinstance(expr, dict) else player_id
            return int(self._last_damage_value[tid])
        if ref == 'equip_count':
            tid = self._resolve_target(player_id, expr.get('target', 'self'))
            return len(self.players[tid].equipment)
        if ref == 'round':
            v = float(self._eval_expr(player_id, expr.get('value', 0), card))
            mode = expr.get('mode', 'round')
            return int(math.ceil(v) if mode == 'ceil' else math.floor(v) if mode == 'floor' else round(v))
        if ref == 'min_max':
            a = int(self._eval_expr(player_id, expr.get('a', 0), card))
            b = int(self._eval_expr(player_id, expr.get('b', 0), card))
            return max(a, b) if expr.get('mode', 'max') == 'max' else min(a, b)
        if ref == 'clamp':
            v = int(self._eval_expr(player_id, expr.get('value', 0), card))
            mn = int(self._eval_expr(player_id, expr.get('min', 0), card))
            mx = int(self._eval_expr(player_id, expr.get('max', 99), card))
            return max(mn, min(mx, v))
        return 0
    def _eval_condition(self, player_id, cond, card=None):
        if isinstance(cond, bool):
            return cond
        if isinstance(cond, str):
            text = cond.strip()
            if text and text[0] in '{[':
                try:
                    return self._eval_condition(player_id, json.loads(text), card)
                except Exception:
                    pass
            if text in ('true', 'True'): return True
            if text in ('false', 'False'): return False
            return False
        if not isinstance(cond, dict):
            return False
        op = cond.get('op')
        if op == 'compare':
            a = self._eval_expr(player_id, cond.get('a', 0), card)
            b = self._eval_expr(player_id, cond.get('b', 0), card)
            # Round 16: the v2 spelling ``operator: "=="`` (and ``"<>"``) must
            # mean equality/inequality here too; the old chain silently treated
            # ``==`` as ``>=``, so an engine-path condition disagreed with the
            # same condition on the runtime path.
            raw_cmp = str(cond.get('operator', '=') or '=')
            cmp = {'==': '=', '<>': '!='}.get(raw_cmp, raw_cmp)
            return (a == b) if cmp == '=' else (a != b) if cmp == '!=' else (a < b) if cmp == '<' else (a > b) if cmp == '>' else (a <= b) if cmp == '<=' else (a >= b)
        if op == 'var_compare':
            tid = self._resolve_target(player_id, cond.get('target', 'self'))
            name = str(cond.get('name', 'var'))
            if self._is_suppressed_status_var(tid, name):
                a = 0
            else:
                a = int(self.players[tid].custom_vars.get(name, 0))
            b = int(self._eval_expr(player_id, cond.get('value', 0), card))
            cmp = cond.get('operator', '=')
            return (a == b) if cmp == '=' else (a != b) if cmp == '!=' else (a < b) if cmp == '<' else (a > b) if cmp == '>' else (a <= b) if cmp == '<=' else (a >= b)
        if op == 'has_status_named':
            tid = self._resolve_target(player_id, cond.get('target', 'self'))
            status = str(cond.get('status', '')).strip()
            if self._is_status_immune(tid) and status not in ('status_immune', 'immune', '状态免疫'):
                return False
            alias_declaration = self._status_alias_declaration(status)
            if alias_declaration:
                return self._status_alias_value_for(tid, alias_declaration) > 0
            ps = self.players[tid]
            status_map = {
                'poison': ps.poison > 0,
                '中毒': ps.poison > 0,
                'burn': ps.fire > 0,
                'fire': ps.fire > 0,
                '灼烧': ps.fire > 0,
                'toxic': ps.toxic > 0,
                '淬毒': ps.toxic > 0,
                'dodge': ps.dodge > 0,
                '闪避': ps.dodge > 0,
                'equip_protection': ps.equipment_protection > 0,
                'equipment_protection': ps.equipment_protection > 0,
                '装备摧毁保护': ps.equipment_protection > 0,
                '装备保护': ps.equipment_protection > 0,
            }
            if status in status_map:
                return bool(status_map[status])
            return False
        if op == 'has_status':
            tid = self._resolve_target(player_id, cond.get('target', 'self'))
            status = str(cond.get('status', '')).strip()
            if self._is_status_immune(tid) and status not in ('status_immune', 'immune', '状态免疫'):
                return False
            ps = self.players[tid]
            status_map = {
                'poison': ps.poison > 0,
                'burn': ps.fire > 0,
                'toxic': ps.toxic > 0,
                'dodge': ps.dodge > 0,
                'equip_protection': ps.equipment_protection > 0,
                'equipment_protection': ps.equipment_protection > 0,
                '装备摧毁保护': ps.equipment_protection > 0,
                '装备保护': ps.equipment_protection > 0,
                'untargetable': bool(ps.untargetable),
            }
            return bool(status_map.get(status, False))
        if op == 'target_attribute':
            tid = self._resolve_target(player_id, cond.get('target', 'self'))
            a = int(self._get_player_property_value(tid, cond.get('attr', 'health')))
            b = int(self._eval_expr(player_id, cond.get('value', 0), card))
            cmp = cond.get('operator', '=')
            return (a == b) if cmp == '=' else (a != b) if cmp == '!=' else (a < b) if cmp == '<' else (a > b) if cmp == '>' else (a <= b) if cmp == '<=' else (a >= b)
        if op == 'and':
            return bool(self._eval_condition(player_id, cond.get('a'), card) and self._eval_condition(player_id, cond.get('b'), card))
        if op == 'or':
            return bool(self._eval_condition(player_id, cond.get('a'), card) or self._eval_condition(player_id, cond.get('b'), card))
        if op == 'not':
            return not bool(self._eval_condition(player_id, cond.get('value'), card))
        if op == 'turn_number':
            a = int(self.round_num)
            b = int(self._eval_expr(player_id, cond.get('value', 0), card))
            cmp = cond.get('operator', '=')
            return (a == b) if cmp == '=' else (a != b) if cmp == '!=' else (a < b) if cmp == '<' else (a > b) if cmp == '>' else (a <= b) if cmp == '<=' else (a >= b)
        if op == 'hand_full':
            tid = self._resolve_target(player_id, cond.get('target', 'self'))
            return not self.players[tid].can_add_to_hand()
        if op == 'hand_has_type':
            tid = self._resolve_target(player_id, cond.get('target', 'self'))
            ctype = cond.get('card_type', 'thorn')
            return any(c.card_type == ctype for c in self.players[tid].hand)
        if op == 'zone_contains':
            tid = self._resolve_target(player_id, cond.get('target', 'self'))
            zone = cond.get('zone', 'hand')
            card_selector = cond.get('card')
            zone_map = {'hand': self.players[tid].hand, 'deck': self.players[tid].deck, 'discard': self.players[tid].discard, 'exile': self.players[tid].exile}
            pool = zone_map.get(zone, [])
            if isinstance(card_selector, dict):
                return len(self._match_card_selector(player_id, pool, card_selector, card)) > 0
            return len(pool) > 0
        if op == 'event_card_type':
            return bool(card is not None and card.card_type == cond.get('card_type'))
        if op == 'equip_turns':
            a = int(getattr(card, 'equip_turns', 0)) if card is not None else 0
            b = int(self._eval_expr(player_id, cond.get('value', 0), card))
            cmp = cond.get('operator', '=')
            return (a == b) if cmp == '=' else (a != b) if cmp == '!=' else (a < b) if cmp == '<' else (a > b) if cmp == '>' else (a <= b) if cmp == '<=' else (a >= b)
        if op == 'durability':
            a = int(getattr(card, 'durability', 0)) if card is not None else 0
            b = int(self._eval_expr(player_id, cond.get('value', 0), card))
            cmp = cond.get('operator', '=')
            return (a == b) if cmp == '=' else (a != b) if cmp == '!=' else (a < b) if cmp == '<' else (a > b) if cmp == '>' else (a <= b) if cmp == '<=' else (a >= b)
        if op == 'damage_value':
            a = int(self._incoming_damage_hint[player_id])
            b = int(self._eval_expr(player_id, cond.get('value', 0), card))
            cmp = cond.get('operator', '=')
            return (a == b) if cmp == '=' else (a != b) if cmp == '!=' else (a < b) if cmp == '<' else (a > b) if cmp == '>' else (a <= b) if cmp == '<=' else (a >= b)
        if op == 'has_equip':
            tid = self._resolve_target(player_id, cond.get('target', 'self'))
            return len(self.players[tid].equipment) > 0
        return False

    EVENT_EFFECT_TYPES = {
        'on_owner_turn_start',
        'on_target_turn_start',
        'on_owner_turn_end',
        'on_enemy_turn_start',
        'on_any_turn_start',
        'on_damage_taken',
        'on_equipment_trigger',
        'on_equipment_destroy',
        'on_hand_owner_turn_start',
        'on_hand_owner_turn_end',
        'on_enter_hand',
        'on_discard_owner_turn_start',
        'on_deck_owner_turn_start',
        'on_card_used',
        'on_equipment_triggered',
        'on_equipment_destroyed',
        'on_resource_spent',
        'on_player_stat_changed',
        'on_own_card_countered',
    }

    _base_eval_expr = _eval_expr
    _base_eval_condition = _eval_condition
    _base_card_needs_choice = _card_needs_choice
    _base_get_choice_type = _get_choice_type

    SCRIPT_ENTRY_ALIASES = {
        'play': ('onPlay', 'play', 'on_play'),
        'owner_turn_start': ('onOwnerTurnStart', 'owner_turn_start', 'on_owner_turn_start'),
        'target_turn_start': ('onTargetTurnStart', 'target_turn_start', 'on_target_turn_start'),
        'owner_turn_end': ('onOwnerTurnEnd', 'owner_turn_end', 'on_owner_turn_end'),
        'enemy_turn_start': ('onEnemyTurnStart', 'enemy_turn_start', 'on_enemy_turn_start'),
        'any_turn_start': ('onAnyTurnStart', 'any_turn_start', 'on_any_turn_start'),
        'damage_taken': ('onDamageTaken', 'damage_taken', 'on_damage_taken'),
        'equipment_trigger': ('onEquipmentTrigger', 'equipment_trigger', 'on_equipment_trigger'),
        'equipment_destroy': ('onEquipmentDestroy', 'equipment_destroy', 'on_equipment_destroy', 'onDestroy'),
        'hand_owner_turn_start': ('onHandOwnerTurnStart', 'hand_owner_turn_start', 'on_hand_owner_turn_start'),
        'hand_owner_turn_end': ('onHandOwnerTurnEnd', 'hand_owner_turn_end', 'on_hand_owner_turn_end'),
        'enter_hand': ('onEnterHand', 'enter_hand', 'on_enter_hand'),
        'discard_owner_turn_start': ('onDiscardOwnerTurnStart', 'discard_owner_turn_start', 'on_discard_owner_turn_start'),
        'deck_owner_turn_start': ('onDeckOwnerTurnStart', 'deck_owner_turn_start', 'on_deck_owner_turn_start'),
        'card_used': ('onCardUsed', 'card_used', 'on_card_used'),
        'equipment_triggered': ('onEquipmentTriggered', 'equipment_triggered', 'on_equipment_triggered'),
        'equipment_destroyed': ('onEquipmentDestroyed', 'equipment_destroyed', 'on_equipment_destroyed'),
        'resource_spent': ('onResourceSpent', 'resource_spent', 'on_resource_spent'),
        'player_stat_changed': ('onPlayerStatChanged', 'player_stat_changed', 'on_player_stat_changed'),
        'own_card_countered': ('onOwnCardCountered', 'own_card_countered', 'on_own_card_countered'),
        'response': ('onResponse', 'response', 'on_response'),
    }

    # Round 36 / 批次 AD-1：旧的三个请求 op 并成 ``request`` 伞，判定由
    # :meth:`_is_choice_gate_effect`（看伞的 ``type``）负责；这张表保留给
    # 仍在读它的调用点/测试，内容是唯一公开的请求 op。
    CHOICE_EFFECT_TYPES = {'request'}

    def _script_effects_from(self, script):
        if isinstance(script, dict):
            effects = script.get('effects', [])
            return effects if isinstance(effects, list) else []
        return script if isinstance(script, list) else []

    def _has_script_entry(self, card_def, entry: str) -> bool:
        scripts = getattr(card_def, 'scripts', None)
        if not scripts or not isinstance(scripts, dict):
            return False
        for key in self.SCRIPT_ENTRY_ALIASES.get(entry, (entry,)):
            if key in scripts:
                return True
        return False

    def _get_script_effects(self, card_def, entry: str):
        scripts = getattr(card_def, 'scripts', None) or {}
        if not isinstance(scripts, dict):
            return []
        for key in self.SCRIPT_ENTRY_ALIASES.get(entry, (entry,)):
            if key in scripts:
                return self._script_effects_from(scripts.get(key))
        return []

    def _card_has_script(self, card_def) -> bool:
        scripts = getattr(card_def, 'scripts', None) or {}
        return isinstance(scripts, dict) and bool(scripts)

    def _has_card_event(self, card_def, event_name: str) -> bool:
        if self._has_script_entry(card_def, event_name):
            return True
        event_type = f'on_{event_name}'
        if self._card_has_v2_event(card_def, event_type):
            return True
        for effect in card_def.effects or ():
            if isinstance(effect, dict) and effect.get('type') == event_type:
                return True
        return False

    def _play_effects_for_card(self, card: CardInstance):
        if self._card_has_script(card.card_def):
            return self._get_script_effects(card.card_def, 'play')
        return card.card_def.effects or []

    def _v2_play_steps_for_card(self, card: CardInstance):
        events = getattr(card.card_def, 'v2_events', None) or {}
        event_def = events.get('on_play')
        if isinstance(event_def, dict):
            steps = event_def.get('steps', event_def.get('effects', []))
            return steps if isinstance(steps, list) else []
        return event_def if isinstance(event_def, list) else []

    def _effect_type(self, effect) -> str:
        """步骤的执行 op 名。

        Round 36 / 批次 AD-1：请求族伞原子写成
        ``{"op":"request","type":"target",…}`` —— 这里与
        ``mod_runtime_v2.run_v2_step``（``step.get("op") or step.get("type")``）
        统一口径：**显式 ``op`` 优先**，``type`` 只在旧写法 ``{"type": …}``
        里当 op 名。请求伞的 ``type`` 判别参数由 :meth:`_request_kind_of` 读。
        """
        if not isinstance(effect, dict):
            return ''
        return str(effect.get('op') or effect.get('type') or '')

    def _effect_params(self, effect) -> dict:
        if not isinstance(effect, dict):
            return {}
        params = effect.get('params')
        if isinstance(params, dict):
            return params
        # Round 53 / 批次 AQ：扁平写法（``{"op":…, "body":[…]}`）里的容器键
        # （``body``/``steps``/``then``/``else``/``condition``）**也要**传给原子。
        # 以前它们在这里被丢掉，于是引擎原生路径（``_register_timed_effect`` 的
        # effects、``defer_game_over`` 的 body、测试里手写的步骤列表）中的
        # ``for_each`` / ``delayed_effect`` / ``if_else`` 会**静默不执行**；
        # v2 运行时路径由 ``_engine_effect_from_step`` 把这些键补回来，两条路径
        # 因此一直不一致。现在这里与那条路径对齐，只保留 ``type``/``op``/``log``
        # 三个"不是参数"的键在参数之外。
        # 说明：``condition`` 交给 ``step_gate_conditions`` 判定归属——像
        # ``if_else`` / ``repeat`` / ``delayed_effect`` 这类**自己拥有** condition
        # 的 op，门控只认 ``run_if``，所以这里照传不会变成"双重门控"。
        return {
            key: value
            for key, value in effect.items()
            if key not in {'type', 'op', 'log'}
        }

    # Round 36 / 批次 AD-1：请求族伞原子 ``request`` 的判别参数（``type``）。
    #   target        —— 旧 ``request_target``（弹选目标窗口）
    #   card          —— 旧 ``request_card``（弹选牌窗口）
    #   confirm       —— 旧 ``request_confirm``（弹二次确认）
    #   zone          —— 旧 ``choose_from_zone``（从区域选一张进手牌）
    #   forced_target —— 旧 ``declare_forced_target``（声明强制目标）
    #   discount_copy —— 旧 ``copy_choice_with_discount``（复制并打折）
    #   reorder_deck  —— 旧 ``request_reorder_deck``（请求重排牌堆）
    REQUEST_TYPES = (
        'target', 'card', 'confirm', 'zone',
        'forced_target', 'discount_copy', 'reorder_deck',
    )
    # 会先弹窗再结算、且"取消即中断后续步骤"的三类（旧 CHOICE_EFFECT_TYPES）。
    REQUEST_CHOICE_TYPES = ('target', 'card', 'confirm')

    def _request_kind_of(self, effect) -> str:
        """``request`` 节点的 ``type`` 判别参数；不是请求伞时返回 ``''``。

        同时认三种形态：

        * 卡数据扁平写法 ``{"op":"request","type":"target","allowed":"any"}``；
        * 卡数据带 ``params`` 的写法 ``{"op":"request","type":"card","params":{…}}``；
        * 引擎效果 / 旧嵌套写法 ``{"type":"request","params":{"type":"zone",…}}``。
        """

        if not isinstance(effect, dict):
            return ''
        op = effect.get('op')
        kind = effect.get('type')
        if isinstance(op, str) and op == 'request':
            if isinstance(kind, str) and kind and kind != 'request':
                return kind.strip().lower()
            kind = None
        elif not (isinstance(kind, str) and kind == 'request'):
            return ''
        params = effect.get('params')
        if isinstance(params, dict):
            return str(params.get('type') or '').strip().lower()
        return ''

    def _request_kind_any(self, effect) -> str:
        """请求伞 ``type``（``_request_kind_of`` 的调用别名）。

        Round 36 / 批次 AD-1 收尾后旧 op 名已全部退役，这里只是保留一个
        语义化入口，方便调用点读起来仍是"请求族的 kind"。
        """

        return self._request_kind_of(effect)

    def _is_choice_gate_effect(self, effect) -> bool:
        """这一步会不会先弹窗、且"取消"要中断后续效果（旧 ``request_*`` 三兄弟）。"""

        if not isinstance(effect, dict):
            return False
        return (
            self._effect_type(effect) == 'request'
            and self._request_kind_any(effect) in self.REQUEST_CHOICE_TYPES
        )

    def _walk_choice_effects(self, effects):
        for effect in effects or []:
            if not isinstance(effect, dict):
                continue
            effect_type = self._effect_type(effect)
            if effect_type in self.EVENT_EFFECT_TYPES:
                continue
            yield effect
            params = self._effect_params(effect)
            for key in ('then', 'else', 'body', 'effects', 'a', 'b'):
                nested = params.get(key)
                if isinstance(nested, list):
                    yield from self._walk_choice_effects(nested)
                direct_nested = effect.get(key)
                if isinstance(direct_nested, list):
                    yield from self._walk_choice_effects(direct_nested)

    def _play_choice_request_declaration(self, card: Optional[CardInstance]) -> dict:
        """The ``play_choice_request`` block declared by the card's data.

        Round 19: the engine no longer hardcodes which card asks what before
        being resolved.  Card data declares the prompt (``choice_key`` /
        ``needs_target`` / ``zones`` / ``condition`` / ``request``) and the
        engine only performs the structural checks below.
        """
        from gtn.rules.card_declarations import play_choice_request_declaration
        return play_choice_request_declaration(card)

    def _play_choice_request_payload(self, declaration: dict) -> Optional[dict]:
        """The client payload the declaration asks the engine to forward."""
        if not isinstance(declaration, dict):
            return None
        request = declaration.get('request')
        if isinstance(request, dict) and request:
            payload = copy.deepcopy(request)
            payload.setdefault('type', 'request_confirm')
            return payload
        params = declaration.get('params')
        if isinstance(params, dict) and params:
            return {'type': 'request_confirm', 'params': copy.deepcopy(params)}
        return None

    def _play_choice_request_options(self, declaration: dict) -> tuple:
        """The values that count as an answer to the declared ``choice_key``."""
        request = declaration.get('request') if isinstance(declaration.get('request'), dict) else {}
        params = request.get('params') if isinstance(request.get('params'), dict) else {}
        options = params.get('options')
        if options is None:
            options = declaration.get('options')
        if isinstance(options, (list, tuple, set, frozenset)):
            return tuple(str(item) for item in options)
        return ()

    def _play_choice_request_answer(self, declaration: dict, choice) -> str:
        """The value already picked for the declared ``choice_key`` ('' if none)."""
        if not isinstance(choice, dict):
            return ''
        key = str(declaration.get('choice_key') or '').strip()
        if not key:
            return ''
        return str(choice.get(key) or '')

    def _play_choice_request_zone_ok(self, declaration: dict, card: Optional[CardInstance]) -> bool:
        """``zones`` 白名单：声明了就要在那些区域里才发问。"""
        zones = declaration.get('zones')
        if isinstance(zones, (list, tuple, set, frozenset)):
            allowed = {str(zone).strip().lower() for zone in zones if str(zone).strip()}
            if allowed:
                _owner_id, zone_name, _instance = self._find_card_location(card)
                return str(zone_name or '').strip().lower() in allowed
        return True

    def _play_choice_request_owner(self, declaration: dict, card: Optional[CardInstance]):
        """The owner whose condition is evaluated, honouring ``zones``."""
        if not self._play_choice_request_zone_ok(declaration, card):
            return None
        owner_id, zone_name, _instance = self._find_card_location(card)
        if owner_id is None:
            return None
        try:
            owner_id = int(owner_id)
        except Exception:
            return None
        if not self._valid_player_id(owner_id):
            return None
        return owner_id

    def _play_choice_request_condition_met(self, declaration: dict, card: Optional[CardInstance],
                                           choice: Optional[dict]) -> bool:
        condition = declaration.get('condition')
        if condition is None:
            return True
        owner_id = self._play_choice_request_owner(declaration, card)
        if owner_id is None:
            return False
        prev_choice = getattr(self, '_active_choice', None)
        if isinstance(choice, dict):
            self._active_choice = choice
        try:
            return bool(self._eval_condition(owner_id, condition, card))
        finally:
            self._active_choice = prev_choice

    def _play_choice_request_needed(self, declaration: dict, card: Optional[CardInstance],
                                    choice: Optional[dict]) -> bool:
        """Structural check: does the declaration still need an answer?"""
        if not isinstance(declaration, dict) or not declaration:
            return False
        if not self._play_choice_request_zone_ok(declaration, card):
            return False
        if not self._play_choice_request_condition_met(declaration, card, choice):
            return False
        answer = self._play_choice_request_answer(declaration, choice)
        options = self._play_choice_request_options(declaration)
        if options:
            return answer not in options
        return not answer

    def _declared_play_choice_request(self, card: CardInstance, declaration: dict,
                                      choice: Optional[dict] = None) -> Optional[dict]:
        if not self._play_choice_request_needed(declaration, card, choice):
            return None
        if declaration.get('needs_target') and self._choice_target_from_choice(choice, -1) < 0:
            # ``needs_target``: the target picker runs before this prompt.
            return None
        return self._play_choice_request_payload(declaration)

    def _get_choice_request(self, card: CardInstance, choice: Optional[dict] = None):
        declaration = self._play_choice_request_declaration(card)
        if declaration:
            declared = self._declared_play_choice_request(card, declaration, choice)
            if declared is not None:
                return declared
        effects = list(self._play_effects_for_card(card) or []) + list(self._v2_play_steps_for_card(card) or [])
        for effect in self._walk_choice_effects(effects):
            effect_type = self._effect_type(effect)
            extra_choice_effect = effect_type in (
                'discard_choice_then_draw',
                'steal_enemy_card',
            ) or (
                # Round 36 / 批次 AD-1：``request(type:"zone")`` 承接旧
                # ``choose_from_zone``，仍然算"要弹取牌窗口"的效果。
                self._request_kind_any(effect) == 'zone'
            )
            if effect_type == 'destroy_equipment':
                # Round 31 / 批次 Z：规范名只在"真要点选"时算选择效果。
                extra_choice_effect = self._choice_type_for_effect(effect, card) == 'choose_enemy_equipment'
            is_choice_effect = self._is_choice_gate_effect(effect) or extra_choice_effect
            if not is_choice_effect:
                continue
            if self._choice_request_satisfied(effect, choice, card):
                continue
            return effect
        return None

    def _selected_choice_target(self, default=-1):
        return self._choice_target_from_choice(getattr(self, '_active_choice', None), default)

    def _find_card_location(self, needle):
        if needle is None:
            return None, '', None
        needle_id = getattr(needle, 'instance_id', None)
        for pid, ps in enumerate(self.players):
            for zone_name in ('hand', 'deck', 'discard', 'exile'):
                zone = getattr(ps, zone_name, [])
                for card_obj in zone:
                    if card_obj is needle or (needle_id is not None and getattr(card_obj, 'instance_id', None) == needle_id):
                        return pid, zone_name, card_obj
            for eq in getattr(ps, 'equipment', []):
                card_obj = getattr(eq, 'card_instance', None)
                if card_obj is needle or (needle_id is not None and getattr(card_obj, 'instance_id', None) == needle_id):
                    return pid, 'equipment', card_obj
        return None, '', None

    def _find_card_by_instance_id(self, instance_id):
        try:
            iid = int(instance_id)
        except Exception:
            return None
        for ps in self.players:
            for zone_name in ('hand', 'deck', 'discard', 'exile'):
                for card_obj in getattr(ps, zone_name, []):
                    if getattr(card_obj, 'instance_id', None) == iid:
                        return card_obj
            for eq in getattr(ps, 'equipment', []):
                card_obj = getattr(eq, 'card_instance', None)
                if getattr(card_obj, 'instance_id', None) == iid:
                    return card_obj
        return None

    def _remember_created_card(self, card_obj, context=None):
        if card_obj is None:
            return
        if getattr(self, '_ordered_all_exile', False):
            card_obj.instance_flags.add('exile')
        self._last_created_card_instance_id = getattr(card_obj, 'instance_id', None)
        if isinstance(context, dict):
            context['last_created_card_instance_id'] = self._last_created_card_instance_id

    def _resolve_card_ref(self, player_id, card_ref, current_card=None):
        if isinstance(card_ref, CardInstance):
            return card_ref
        if card_ref is None:
            return current_card
        if isinstance(card_ref, str):
            if card_ref in ('current_card', 'this', 'this_card'):
                return current_card
            if card_ref in ('selected_card', 'choice_card', 'chosen_card'):
                context = getattr(self, '_active_effect_context', {}) or {}
                if isinstance(context, dict):
                    context_card = context.get('chosen_card') or context.get('selected_card')
                    if isinstance(context_card, CardInstance):
                        return context_card
                return self._resolve_card_ref(player_id, {'ref': 'selected_card'}, current_card)
            if card_ref in ('last_created_card', 'created_card', 'last_copied_card'):
                return self._resolve_card_ref(player_id, {'ref': 'last_created_card'}, current_card)
            return None
        if not isinstance(card_ref, dict):
            return None
        ref = card_ref.get('ref') or card_ref.get('op') or card_ref.get('type')
        if ref in ('event_card', 'used_card', 'trigger_card', 'destroyed_card'):
            context = getattr(self, '_active_effect_context', {}) or {}
            instance_id = context.get('event_card_instance_id') if isinstance(context, dict) else None
            return self._find_card_by_instance_id(instance_id)
        if ref in ('original_card', 'responded_card', 'response_card'):
            context = getattr(self, '_active_effect_context', {}) or {}
            if isinstance(context, dict):
                original = context.get('original_card')
                if isinstance(original, CardInstance):
                    return original
                instance_id = context.get('original_card_instance_id')
                if instance_id is not None:
                    return self._find_card_by_instance_id(instance_id)
            return None
        if ref in ('current_card', 'this_card'):
            return current_card
        if ref in ('last_created_card', 'created_card', 'last_copied_card'):
            context = getattr(self, '_active_effect_context', {}) or {}
            instance_id = context.get('last_created_card_instance_id') if isinstance(context, dict) else None
            if instance_id is None:
                instance_id = getattr(self, '_last_created_card_instance_id', None)
            return self._find_card_by_instance_id(instance_id)
        if ref == 'card_instance':
            return self._find_card_by_instance_id(card_ref.get('instance_id'))
        if ref == 'var':
            raw = self._var_store_for_target(player_id, card_ref.get('target', 'self')).get(str(card_ref.get('name', 'var')))
            if isinstance(raw, list):
                raw = raw[0] if raw else None
            return self._resolve_card_ref(player_id, raw, current_card)
        if ref == 'list_item':
            return self._resolve_card_ref(player_id, self._list_item_raw(player_id, card_ref, current_card), current_card)
        if ref in ('selected_card', 'choice_card', 'chosen_card'):
            context = getattr(self, '_active_effect_context', {}) or {}
            if isinstance(context, dict):
                context_card = context.get('chosen_card') or context.get('selected_card')
                if isinstance(context_card, CardInstance):
                    return context_card
            choice = getattr(self, '_active_choice', None) or {}
            if isinstance(choice, dict):
                instance_id = choice.get('target_instance_id')
                if instance_id is None and isinstance(choice.get('target_instance_ids'), list) and choice.get('target_instance_ids'):
                    instance_id = choice.get('target_instance_ids')[0]
                found = self._find_card_by_instance_id(instance_id)
                return found if found is not None and not self._card_is_sublime(found) else None
            return None
        if ref == 'selected_card_at':
            choice = getattr(self, '_active_choice', None) or {}
            if not isinstance(choice, dict):
                return None
            ids = choice.get('_selected_card_ids_snapshot') or choice.get('target_instance_ids')
            if not isinstance(ids, list):
                ids = [choice.get('target_instance_id')] if choice.get('target_instance_id') is not None else []
            index = self._eval_int(player_id, card_ref.get('index', 1), current_card, 1) - 1
            found = self._find_card_by_instance_id(ids[index]) if 0 <= index < len(ids) else None
            return found if found is not None and not self._card_is_sublime(found) else None
        if ref == 'zone_card' and not self._is_zone_card_pick_spec(card_ref):
            tid = self._resolve_target(player_id, card_ref.get('target', 'self'))
            if not (0 <= tid < len(self.players)):
                return None
            zone_name = str(card_ref.get('zone', 'hand'))
            ps = self.players[tid]
            if zone_name == 'equipment':
                zone = [eq.card_instance for eq in ps.equipment]
            else:
                zone = getattr(ps, zone_name, [])
            # Round 90 / 批次 CL：按序号取牌**两种写法共用一份实现**（见
            # ``_zone_card_by_index``）——`index` 1 基 / `offset` 0 基、可写表达式、
            # 负索引从尾部数。以前这里只有 `_eval_int(index) - 1`（表达式只认引擎口径）。
            return self._zone_card_by_index(player_id, current_card, zone, card_ref)
        if self._is_zone_card_pick_spec(card_ref):
            # Round 46 / batch AJ: ``{"selector": "zone_card", "filter": …,
            # "pick": …}`` -- the card-picking half of the generic selector.
            return self._resolve_zone_card_selector(player_id, card_ref, current_card)
        if ref:
            # Round 46 / batch AJ: ``{"ref": "<name>"}`` reads a card an earlier
            # ``zone_card`` selector bound with ``"as": "<name>"``.
            context = getattr(self, '_active_effect_context', {}) or {}
            bound = context.get('vars', {}) if isinstance(context, dict) else None
            if isinstance(bound, dict):
                candidate = bound.get(str(ref))
                if isinstance(candidate, CardInstance):
                    return candidate
        return None

    def _resolve_card_id_ref(self, player_id, card_ref, current_card=None):
        if isinstance(card_ref, str):
            return card_ref
        if isinstance(card_ref, dict) and card_ref.get('ref') == 'card_by_id':
            return str(card_ref.get('id', ''))
        if isinstance(card_ref, dict) and card_ref.get('ref') in ('var', 'list_item'):
            raw = self._var_store_for_target(player_id, card_ref.get('target', 'self')).get(str(card_ref.get('name', 'var'))) if card_ref.get('ref') == 'var' else self._list_item_raw(player_id, card_ref, current_card)
            if isinstance(raw, list):
                raw = raw[0] if raw else ''
            if isinstance(raw, str):
                return raw
            card_obj = self._resolve_card_ref(player_id, raw, current_card)
            return getattr(card_obj, 'def_id', '') if card_obj is not None else ''
        card_obj = self._resolve_card_ref(player_id, card_ref, current_card)
        return getattr(card_obj, 'def_id', '') if card_obj is not None else ''

    def _get_card_definition(self, player_id, card_ref, current_card=None):
        card_id = self._resolve_card_id_ref(player_id, card_ref, current_card)
        if not card_id:
            return None
        return CARD_DEFS.get(card_id)

    def _get_card_def_property_value(self, player_id, card_ref, prop, current_card=None):
        card_def = self._get_card_definition(player_id, card_ref, current_card)
        if card_def is None:
            return 0
        prop = str(prop or 'cost_e')
        if prop in ('flags', 'tags'):
            return sorted(str(flag) for flag in getattr(card_def, 'flags', set()) or set())
        if prop in ('cost_e', 'cost_m', 'count', 'trigger_cost_e'):
            return int(getattr(card_def, prop, 0) or 0)
        if prop in ('effect_text', 'description', 'card_type', 'quality', 'name_cn', 'name_en', 'trigger_effect_text', 'id'):
            return str(getattr(card_def, prop, '') or '')
        return getattr(card_def, prop, 0)

    def _get_card_def_tags(self, player_id, card_ref, current_card=None):
        card_def = self._get_card_definition(player_id, card_ref, current_card)
        if card_def is None:
            return []
        return sorted(str(flag) for flag in getattr(card_def, 'flags', set()) or set())

    def _remove_card_from_current_zone(self, target_card):
        owner_id, zone_name, card_obj = self._find_card_location(target_card)
        if owner_id is None or card_obj is None:
            return None, ''
        ps = self.players[owner_id]
        if zone_name == 'equipment':
            for eq in list(ps.equipment):
                if eq.card_instance is card_obj or eq.card_instance.instance_id == card_obj.instance_id:
                    self._cleanup_equipment_derived_effects(owner_id, eq, run_destroy_event=False)
                    ps.equipment.remove(eq)
                    self._refresh_equipment_derived_player_flags(owner_id)
                    self._refresh_hand_limit_bonuses()
                    return owner_id, zone_name
            return owner_id, zone_name
        zone = getattr(ps, zone_name, None)
        if isinstance(zone, list) and card_obj in zone:
            zone.remove(card_obj)
        return owner_id, zone_name

    def _var_store_for_target(self, player_id, target):
        if target == 'global':
            if not hasattr(self, 'custom_vars'):
                self.custom_vars = {}
            return self.custom_vars
        if target == 'team':
            if not hasattr(self, 'team_custom_vars'):
                self.team_custom_vars = {}
            team_id = self.team_of(player_id) if hasattr(self, 'team_of') else player_id
            key = str(team_id)
            if key not in self.team_custom_vars:
                self.team_custom_vars[key] = {}
            return self.team_custom_vars[key]
        tid = self._resolve_target(player_id, target)
        if not (0 <= tid < len(self.players)):
            tid = player_id
        return self.players[tid].custom_vars

    def _var_target_refs(self, player_id, target):
        if target in ('global', 'team'):
            return [target]
        return self._resolve_targets(player_id, target)

    def _scalar_value(self, value, default=0):
        if isinstance(value, list):
            return self._scalar_value(value[0], default) if value else default
        if isinstance(value, dict):
            if value.get('ref') == 'card_instance':
                card = self._find_card_by_instance_id(value.get('instance_id'))
                return getattr(card, 'def_id', default) if card is not None else default
            return default
        return default if value is None else value

    def _serializable_list_item(self, item):
        if isinstance(item, CardInstance):
            return {'ref': 'card_instance', 'instance_id': item.instance_id}
        if isinstance(item, list):
            return [self._serializable_list_item(v) for v in item]
        if isinstance(item, dict):
            return {k: self._serializable_list_item(v) for k, v in item.items()}
        return item

    def _zone_list(self, player_id, target, zone_name):
        tid = self._resolve_target(player_id, target)
        if not (0 <= tid < len(self.players)):
            return []
        ps = self.players[tid]
        zone = [eq.card_instance for eq in ps.equipment] if zone_name == 'equipment' else getattr(ps, zone_name, [])
        return [{'ref': 'card_instance', 'instance_id': c.instance_id} for c in zone or [] if c is not None]

    def _eval_list(self, player_id, expr, card=None):
        if isinstance(expr, str):
            text = expr.strip()
            if (text.startswith('[') and text.endswith(']')) or (text.startswith('{') and text.endswith('}')):
                try:
                    return self._eval_list(player_id, json.loads(text), card)
                except Exception:
                    pass
            value = self._eval_expr(player_id, expr, card)
            return value if isinstance(value, list) else [value]
        if isinstance(expr, list):
            return [self._serializable_list_item(v) for v in expr]
        if not isinstance(expr, dict):
            return [] if expr is None else [expr]
        ref = expr.get('ref')
        if ref in ('list', 'list_create'):
            return [self._serializable_list_item(self._eval_raw_item(player_id, item, card)) for item in expr.get('items', [])]
        if ref == 'list_var':
            raw = self._var_store_for_target(player_id, expr.get('target', 'self')).get(str(expr.get('name', 'var')), [])
            return list(raw) if isinstance(raw, list) else ([] if raw is None else [raw])
        if ref == 'var':
            raw = self._var_store_for_target(player_id, expr.get('target', 'self')).get(str(expr.get('name', 'var')), 0)
            return list(raw) if isinstance(raw, list) else ([] if raw is None else [raw])
        if ref == 'zone_list':
            return self._zone_list(player_id, expr.get('target', 'self'), str(expr.get('zone', 'hand')))
        if ref == 'card_def_tags':
            return self._get_card_def_tags(player_id, expr.get('card', ''), card)
        if ref == 'list_item':
            item = self._list_item_raw(player_id, expr, card)
            return [] if item is None else [item]
        value = self._eval_expr(player_id, expr, card)
        return value if isinstance(value, list) else [value]

    def _list_item_raw(self, player_id, expr, card=None):
        values = self._eval_list(player_id, expr.get('list', []), card) if isinstance(expr, dict) else []
        index = self._eval_int(player_id, expr.get('index', 1), card, 1) - 1 if isinstance(expr, dict) else 0
        return values[index] if 0 <= index < len(values) else None

    def _eval_raw_item(self, player_id, expr, card=None):
        if isinstance(expr, dict):
            ref = expr.get('ref')
            if ref == 'list_item':
                return self._list_item_raw(player_id, expr, card)
            if ref in ('card_instance', 'zone_card', 'selected_card', 'selected_card_at', 'current_card', 'this_card', 'event_card', 'used_card', 'trigger_card', 'destroyed_card', 'last_created_card', 'created_card', 'last_copied_card'):
                resolved = self._resolve_card_ref(player_id, expr, card)
                return self._serializable_list_item(resolved) if resolved is not None else expr
            if ref == 'var':
                raw = self._var_store_for_target(player_id, expr.get('target', 'self')).get(str(expr.get('name', 'var')))
                return raw[0] if isinstance(raw, list) and raw else raw
        return self._eval_expr(player_id, expr, card)

    def _eval_var_assignment_value(self, player_id, expr, card=None):
        # Round 48 / 批次 AL：``player_var_change(mode:"set")`` 现在也写**列表**——
        # 传进来的值本身就是列表（``collection_op`` 的结果、或字面量列表）时整段存进去，
        # 逐项走 ``_serializable_list_item``（与 ``list_modify(mode:"set")`` 同一口径）。
        # 卡数据里 0 处旧用法传列表（``.codex-tmp/round48/scan_var_set.py``），
        # 所以这是纯加法：老写法仍然拿"首元素"的数值口径。
        if isinstance(expr, list):
            return [self._serializable_list_item(value) for value in expr]
        if isinstance(expr, dict) and str(expr.get('op') or expr.get('type') or '') == 'collection_op':
            # 引擎原生路径：``collection_op`` 由 ``_eval_expr`` 转交同一份实现，
            # 结果按列表口径归一后整段写进玩家变量。
            from mod_runtime_v2 import eval_collection_op
            live_context = getattr(self, '_active_effect_context', None)
            live_context = dict(live_context) if isinstance(live_context, dict) else {}
            live_context.setdefault('source_player', player_id)
            live_context.setdefault('target_player', player_id)
            live_context.setdefault('card', card)
            live_context.setdefault('vars', {})
            values = eval_collection_op(self, live_context, expr)
            if isinstance(values, (list, tuple, set)):
                return [self._serializable_list_item(value) for value in values]
            return self._serializable_list_item(values)
        if isinstance(expr, dict) and expr.get('ref') in ('list', 'list_create', 'list_var', 'zone_list', 'card_def_tags'):
            values = self._eval_list(player_id, expr, card)
            return [self._serializable_list_item(value) for value in values]
        return self._serializable_list_item(self._eval_raw_item(player_id, expr, card))

    def _same_list_item(self, a, b):
        a = self._serializable_list_item(a)
        b = self._serializable_list_item(b)
        if isinstance(a, dict) and a.get('ref') == 'card_instance' and isinstance(b, str):
            card = self._find_card_by_instance_id(a.get('instance_id'))
            return card is not None and card.def_id == b
        if isinstance(b, dict) and b.get('ref') == 'card_instance' and isinstance(a, str):
            card = self._find_card_by_instance_id(b.get('instance_id'))
            return card is not None and card.def_id == a
        return a == b

    def _random_selectable_candidates(self, player_id: int, selector: Optional[dict] = None) -> List[int]:
        """Selectable players for the generic ``random_selectable`` selector.

        ``exclude`` removes already-chosen players (a selector or a list of them),
        ``allow_self`` keeps the actor in the pool and ``relation`` narrows the
        pool to enemies / friendly players.
        """
        selector = selector if isinstance(selector, dict) else {}
        allow_self = selector.get('allow_self', True) is not False
        relation = str(selector.get('relation', 'any') or 'any').strip().lower()
        candidates: List[int] = []
        for target_id in range(len(self.players)):
            if not self._target_can_be_selected(player_id, target_id, allow_self=allow_self):
                continue
            if relation in ('enemy', 'enemies', 'opponent', 'opponents'):
                if not self._opposite_timer_side(player_id, target_id):
                    continue
            elif relation in ('friendly', 'ally', 'allies', 'team', 'same_side'):
                if not self._same_timer_side(player_id, target_id):
                    continue
            candidates.append(target_id)
        exclude_refs = selector.get('exclude')
        if exclude_refs is not None and candidates:
            active_card = getattr(self, '_active_v2_card', None)
            excluded = set()
            refs = exclude_refs if isinstance(exclude_refs, (list, tuple, set)) else [exclude_refs]
            for ref in refs:
                for target_id in self._list_effect_targets(player_id, active_card, ref):
                    excluded.add(target_id)
            if excluded:
                candidates = [target_id for target_id in candidates if target_id not in excluded]
        return candidates

    def _random_selectable_target(self, player_id: int, selector: Optional[dict] = None) -> int:
        candidates = self._random_selectable_candidates(player_id, selector)
        if not candidates:
            return -1
        from gtn.rules.declared_card_effects import forced_random_target
        return int(forced_random_target(self, player_id, candidates))

    @staticmethod
    def _is_random_selectable_selector(target_str) -> bool:
        if isinstance(target_str, str):
            return target_str.strip().lower() in ('random_selectable', 'random_selectable_player')
        if isinstance(target_str, dict):
            ref = target_str.get('ref') or target_str.get('op') or target_str.get('type')
            return str(ref or '').strip().lower() in ('random_selectable', 'random_selectable_player')
        return False

    LOWEST_HEALTH_ENEMY_SELECTORS = ('lowest_health_enemy', 'lowest_health_enemy_player')
    EQUIPMENT_TARGET_SELECTORS = ('equipment_target', 'equip_target', 'equipment_effect_target')
    EQUIPMENT_OWNER_SELECTORS = ('equipment_owner', 'equip_owner')
    TEAM_MEMBERS_SELECTORS = ('team_members', 'team_member', 'target_team_members')
    # Round 44 / batch AH: the ordered bounce sequence of this play.
    BOUNCE_SELECTOR_REFS = ('bounce', 'bounce_targets')

    @staticmethod
    def _selector_ref(target_str) -> str:
        """Normalise a selector (string or ``{"ref"/"op"/"type"/"selector": ...}``).

        Round 44 / batch AH: the v2 runtime already reads a dict's ``selector``
        key as a nested selector (``mod_runtime_v2.resolve_v2_target``), so the
        engine accepts the same spelling -- ``{"selector": "bounce", ...}``.
        """
        if isinstance(target_str, str):
            return target_str.strip().lower()
        if isinstance(target_str, dict):
            ref = (
                target_str.get('ref')
                or target_str.get('op')
                or target_str.get('type')
                or target_str.get('selector')
            )
            return str(ref or '').strip().lower()
        return ''

    @classmethod
    def _is_equipment_target_selector(cls, target_str) -> bool:
        return cls._selector_ref(target_str) in cls.EQUIPMENT_TARGET_SELECTORS

    @classmethod
    def _is_bounce_selector(cls, target_str) -> bool:
        """``{"selector": "bounce", ...}``: the pre-drawn bounce sequence."""
        return cls._selector_ref(target_str) in cls.BOUNCE_SELECTOR_REFS

    def _resolve_team_members_selector(self, player_id, selector, context=None) -> List[int]:
        """Every living member of the team the selected player belongs to.

        Mirrors the legacy Monstera helper: a player without a team (1v1, or a
        team of one) has no members, so the effect simply does nothing there.
        """
        selector = selector if isinstance(selector, dict) else {}
        target_ref = selector.get('target', selector.get('player', 'target'))
        target_id = -1
        if isinstance(target_ref, dict) and self._is_equipment_target_selector(target_ref):
            target_id = self._resolve_equipment_target_selector(player_id, target_ref, context)
        if not self._valid_player_id(target_id):
            target_id = self._resolve_target(player_id, target_ref)
        if not self._valid_player_id(target_id):
            return []
        members = self._jungle_team_members(target_id)
        if not members and selector.get('fallback_self'):
            members = [target_id] if self.players[target_id].health > 0 else []
        return [int(member_id) for member_id in members]

    def _resolve_context_var_target(self, selector):
        """Resolve ``{"op": "var"}`` selectors from the live effect context.

        Engine-path steps resolve ``var`` against player ``custom_vars``; steps
        that came from the v2 runtime keep their temporaries in the effect
        context instead (a listener target for example).  Returns ``None`` when
        the selector is not a context variable so the caller keeps its normal
        resolution order.
        """
        if not isinstance(selector, dict):
            return None
        ref = selector.get('ref') or selector.get('op') or selector.get('type')
        if ref not in ('var', 'temp_var') or selector.get('target'):
            return None
        name = str(selector.get('name', selector.get('var', '')) or '')
        if not name:
            return None
        context = getattr(self, '_active_effect_context', {}) or {}
        context_vars = context.get('vars') if isinstance(context, dict) else None
        if not isinstance(context_vars, dict) or name not in context_vars:
            return None
        try:
            return int(context_vars.get(name))
        except (TypeError, ValueError):
            return None

    def _resolve_raw_player_selector(self, selector):
        """``{"op": "player_id", "id": N}``: a player id with no selectability check.

        Revives and other effects that must reach a player an ordinary effect
        target may not select (a dead teammate) use this selector.
        """
        if not isinstance(selector, dict):
            return None
        ref = selector.get('ref') or selector.get('op') or selector.get('type')
        if ref not in ('player_id', 'player_at', 'raw_player'):
            return None
        raw = selector.get('id', selector.get('value', selector.get('player')))
        try:
            return int(raw)
        except (TypeError, ValueError):
            return None

    def _resolve_equipment_target_selector(self, player_id, selector, context=None) -> int:
        """Resolve "the player this equipment was played on".

        Equipment events only carry the equipment target in ``context['target_id']``
        (``context['target_player']`` is the equipment owner), so data steps that
        act on the equipment target need an explicit selector instead of "target".
        """
        if not isinstance(context, dict):
            context = getattr(self, '_active_effect_context', {}) or {}
        context = context if isinstance(context, dict) else {}
        card = context.get('card')
        _, equipment = self._find_equipment_by_card_instance_id(
            getattr(card, 'instance_id', None)
        )
        if equipment is not None:
            return self._equipment_effect_target_id(equipment, player_id)
        try:
            target_id = int(context.get('target_id', -1))
        except Exception:
            target_id = -1
        if 0 <= target_id < len(self.players):
            return target_id
        if isinstance(selector, dict) and selector.get('default') is not None:
            fallback = self._resolve_target(player_id, selector.get('default'))
            if 0 <= fallback < len(self.players):
                return fallback
        return -1

    def _resolve_equipment_owner_selector(self, player_id) -> int:
        """Resolve the owner of the equipment that is currently resolving."""
        context = getattr(self, '_active_effect_context', {}) or {}
        context = context if isinstance(context, dict) else {}
        try:
            owner_id = int(context.get('selected_equipment_owner_id', -1))
        except Exception:
            owner_id = -1
        if 0 <= owner_id < len(self.players):
            return owner_id
        card = context.get('card')
        if isinstance(card, CardInstance):
            owner_id, _, _ = self._find_card_location(card)
            if owner_id is not None and 0 <= owner_id < len(self.players):
                return owner_id
        return player_id

    def _resolve_target(self, player_id, target_str):
        resolved = resolve_bound_target(self, player_id, target_str)
        if isinstance(resolved, list):
            return resolved[0] if resolved else -1
        if resolved is not None:
            return resolved
        return self._resolve_mode_target(player_id, target_str)

    def _resolve_targets(self, player_id, target_str):
        resolved = resolve_bound_target(self, player_id, target_str)
        if isinstance(resolved, list):
            return resolved
        if resolved is not None:
            return [resolved] if self._valid_player_id(resolved) else []
        if isinstance(target_str, str):
            group = resolve_group_targets(self, player_id, target_str)
            if group is not None:
                return group
        return self._resolve_mode_targets(player_id, target_str)

    def _resolve_mode_target(self, player_id, target_str):
        context = getattr(self, '_active_effect_context', {}) or {}
        if isinstance(target_str, int):
            return target_str if 0 <= target_str < len(self.players) else -1
        if target_str in ('choice_target', 'selected_target', 'chosen_target'):
            target_id = self._selected_choice_target(-1)
            if 0 <= target_id < len(self.players):
                return target_id
            try:
                context_target = int(context.get('target_id', -1))
            except Exception:
                context_target = -1
            return context_target if 0 <= context_target < len(self.players) else -1
        if target_str == 'target':
            target_id = self._selected_choice_target(-1)
            if self._target_can_be_selected(player_id, target_id, allow_self=True):
                return target_id
            try:
                context_target = int(context.get('target_id', -1))
            except Exception:
                context_target = -1
            if 0 <= context_target < len(self.players):
                return context_target
            return -1
        if target_str == 'event_target':
            return int(context.get('target_id', player_id))
        if target_str in ('event_source', 'source', 'last_actor', 'damage_source'):
            return int(context.get('source_id', player_id))
        if not target_str or target_str == 'self':
            return player_id
        elif target_str == 'enemy':
            enemy_id = 1 - player_id
            return enemy_id if self._target_can_be_selected(player_id, enemy_id, allow_self=False) else -1
        elif target_str == 'both':
            return -1
        elif target_str == 'random':
            from gtn.rules.declared_card_effects import forced_random_target
            return forced_random_target(self, player_id, [player_id, 1 - player_id])
        elif target_str == 'wide_strike_targets':
            active_card = None
            active_context = getattr(self, '_active_effect_context', None)
            if isinstance(active_context, dict):
                active_card = active_context.get('card') or active_context.get('event_card')
            if active_card is None:
                active_card = self._v2_active_damage_card()
            for target_id in self._wide_strike_target_ids(player_id, active_card):
                if self._valid_player_id(target_id):
                    return target_id
            return player_id
        # Round 72 / 批次 BM：不认识的选择器照旧返回自己（单目标调用方遍地都是，
        # 返回 -1 会引出越界访问），但会报一条模组运行错误提示写法有问题。
        self._is_unknown_target_selector(target_str)
        return player_id

    def _resolve_mode_targets(self, player_id, target_str):
        if isinstance(target_str, int):
            return [target_str] if 0 <= target_str < len(self.players) else []
        if target_str in ('choice_target', 'selected_target', 'chosen_target', 'event_target', 'target', 'event_source', 'source', 'last_actor', 'damage_source'):
            context = getattr(self, '_active_effect_context', None)
            if target_str in ('choice_target', 'selected_target', 'chosen_target', 'target') and isinstance(context, dict):
                wide_targets = context.get('wide_strike_targets')
                if isinstance(wide_targets, list):
                    return [
                        int(tid) for tid in wide_targets
                        if isinstance(tid, int) and 0 <= tid < len(self.players)
                    ]
            tid = self._resolve_target(player_id, target_str)
            return [] if tid < 0 else [tid]
        if target_str in ('both', 'random_side'):
            return [0, 1]
        if target_str == 'wide_strike_targets':
            active_card = None
            active_context = getattr(self, '_active_effect_context', None)
            if isinstance(active_context, dict):
                active_card = active_context.get('card') or active_context.get('event_card')
            if active_card is None:
                active_card = self._v2_active_damage_card()
            return [
                tid for tid in self._wide_strike_target_ids(player_id, active_card)
                if self._valid_player_id(tid)
            ]
        if target_str in ('friendly', 'self', None, ''):
            return [player_id]
        if target_str == 'teammate':
            return [player_id]
        if target_str == 'enemy':
            enemy_id = 1 - player_id
            return [enemy_id] if self._target_can_be_selected(player_id, enemy_id, allow_self=False) else []
        if target_str == 'all_enemies':
            enemy_id = 1 - player_id
            return [enemy_id] if self._target_can_be_selected(player_id, enemy_id, allow_self=False) else []
        if target_str == 'random_friendly':
            return [player_id]
        if target_str == 'random_enemy':
            enemy_id = 1 - player_id
            return [enemy_id] if self._target_can_be_selected(player_id, enemy_id, allow_self=False) else []
        if target_str == 'random_player':
            from gtn.rules.declared_card_effects import forced_random_target
            target_id = forced_random_target(self, player_id, [0, 1])
            return [target_id] if target_id >= 0 else []
        # Round 72 / 批次 BM：不认识的选择器 -> 谁都不命中（以前静默变成"自己"）。
        if self._is_unknown_target_selector(target_str):
            return []
        rid = self._resolve_target(player_id, target_str)
        if rid == -1:
            return []
        return [rid]

    def _valid_player_id(self, player_id) -> bool:
        try:
            player_id = int(player_id)
        except Exception:
            return False
        return 0 <= player_id < len(self.players)

    def _log_mod_runtime_error(self, effect_type, exc, player_id=None, card=None):
        self.log_msg(MOD_RUNTIME_ERROR_MESSAGE)
        record_mod_runtime_error(
            f'{type(exc).__name__}: {exc}',
            effect_type=effect_type,
            player_id=player_id,
            card_id=getattr(card, 'def_id', None),
            room_phase=getattr(self, 'phase', ''),
        )

    def _report_unknown_selector(self, kind: str, selector, context=None) -> None:
        """Round 72 / 批次 BM：未知选择器只报一次（避免一局里刷屏）。"""

        text = str(selector or '')
        seen = getattr(self, '_reported_unknown_selectors', None)
        if not isinstance(seen, set):
            seen = set()
            self._reported_unknown_selectors = seen
        key = (str(kind), text)
        if key in seen:
            return
        seen.add(key)
        source_player = None
        card = None
        if isinstance(context, dict):
            source_player = context.get('source_player')
            card = context.get('card')
        if card is None:
            card = self._v2_active_damage_card()
        self._log_mod_runtime_error(
            str(kind),
            RuntimeError(f"unknown {kind} selector: {text!r}"),
            source_player,
            card,
        )

    def _is_unknown_target_selector(self, selector) -> bool:
        """Round 72 / 批次 BM：数据里的目标选择器名字不在两层词表里就当**写错**。

        以前 ``target:"enmey"`` 会一路落到 ``_resolve_target`` 的默认分支，
        **静默变成"自己"**（``health_op(mode:"lose", target:"enmey")`` 是自伤），
        而且没有任何提示。现在报一条模组运行错误，多目标路径直接谁都不命中。
        """

        if not isinstance(selector, str):
            return False
        text = selector.strip().lower()
        if not text:
            return False
        try:
            from mod_runtime_v2 import PLAYER_SELECTOR_STRINGS
        except Exception:
            return False
        if text in PLAYER_SELECTOR_STRINGS:
            return False
        self._report_unknown_selector('target', text)
        return True

    # Round 84 / 批次 CF：取牌窗口"最少选几张"的**两个缺省值**（按窗口类型分流）。
    # 见 `_choice_request_satisfied`：手牌多选必须选（1）、牌堆/弃牌堆多选可以空选（0）。
    MIN_COUNT_DEFAULT_MUST_PICK = 1
    MIN_COUNT_DEFAULT_OPTIONAL = 0

    @staticmethod
    def _step_silent(params, log) -> bool:
        """这一步要不要压掉**默认战报**。

        ``log: false`` / ``silent: true`` / ``no_log: true`` 三个写法等价——同一个判断
        在引擎里重复了十来处（Round 83 / 批次 CE 收敛成这一个助手，行为逐字不变）。
        ``hide_log``（``move_card`` 独有的第四个写法）由调用方自己 ``or`` 进来；
        运行时侧还有一份同名的 :func:`mod_runtime_v2.step_is_silent` 处理 ``step`` 形态。

        注意 ``_move_card_to_deck`` 那处**故意不用**这个助手：它在 ``log is False`` 时
        照旧播报默认文案（历史行为，改动会变成行为变更）。
        """

        return log is False or bool(params.get('silent') or params.get('no_log'))

    def _reject_unknown_enum(self, op: str, param: str, value, allowed, player_id=None,
                            card=None) -> bool:
        """Round 70 / 批次 BI：伞形 op 的枚举参数写错时**显式报错**。

        伞形原子（``resource_op`` / ``move_card`` / ``*_prop_change`` …）用
        ``mode``（或 ``action``/``type``）选实现体；以前写错会静默走默认分支或
        什么也不做，卡作者完全看不到问题——和"幽灵钩子"同一类毛病。现在统一
        走这里报一条模组运行错误，并让调用方 ``return``。

        返回 True = 值非法（调用方应直接返回）；False = 合法或缺省。
        """

        text = str(value or '').strip().lower()
        if not text or text in allowed:
            return False
        self._log_mod_runtime_error(
            op,
            RuntimeError(
                f"unsupported {param}: {value!r}；只认 {' / '.join(sorted(allowed))}"
            ),
            player_id,
            card,
        )
        return True

    def _run_effect_list(self, player_id, card, effects, choice, context):
        prev_context = getattr(self, '_active_effect_context', None)
        prev_choice = getattr(self, '_active_choice', None)
        context_dict = context if isinstance(context, dict) else ({'context': context} if context else {})
        self._active_effect_context = context_dict
        if isinstance(choice, dict):
            self._active_choice = choice
        try:
            for eff in effects or []:
                self._consume_action_work(2)
                et = eff if isinstance(eff, str) else self._effect_type(eff)
                pm = {} if isinstance(eff, str) else self._effect_params(eff)
                if isinstance(eff, dict) and 'type' not in pm:
                    # Round 36 / 批次 AD-1：扁平写法
                    # ``{"op":"request","type":"zone",…}`` 的判别参数不在
                    # ``_effect_params`` 的返回值里（``type`` 是保留键，客户端
                    # payload 才不会多出一个 "type" 字段），执行前在这里补齐。
                    request_kind = self._request_kind_of(eff)
                    if request_kind:
                        pm = {**pm, 'type': request_kind}
                lg = None if isinstance(eff, str) else eff.get('log')
                # Round 22/24（别名收敛 + C 类合并）: 引擎路径（含引擎原子
                # 自己跑的 body）也把旧名挡在实现名之前，给"已改名 / 已移除 +
                # 替代写法"的显式报错，而不是静默跑掉或只报一句 Unknown effect。
                retired_error = self._retired_atom_runtime_error(et)
                if retired_error is not None:
                    self._log_mod_runtime_error(et, retired_error, player_id, card)
                    continue
                rt = self._EFFECT_ALIASES.get(et, et)
                # Round 55 / 批次 AS：写值族的参数同义词（value/amount/delta/count、
                # stat/property/…）在这里补齐，两条路径共用同一张表。
                pm = apply_param_synonyms(rt, pm)
                # Round 13: the engine path honours the same step gate as the v2
                # runtime (``condition``/``run_if`` must hold, ``unless`` must
                # not) but evaluates it with the engine's own expression language.
                # A gate the engine cannot read is logged and the step still
                # runs -- the pre-Round-13 behaviour for a step-level
                # ``condition`` -- so a data typo can never silently disable a
                # card effect or abort the play.
                try:
                    gate_allows = self._step_gate_allows(rt, eff, pm, player_id, card)
                except (ActionWorkBudgetExceeded, ModLoopBreak, ModLoopContinue):
                    raise
                except Exception as exc:
                    self._log_mod_runtime_error(et, exc, player_id, card)
                    gate_allows = True
                if not gate_allows:
                    continue
                if et in self.EVENT_EFFECT_TYPES or rt in self.EVENT_EFFECT_TYPES:
                    continue
                if (
                    isinstance(choice, dict)
                    and choice.get('cancelled')
                    and self._is_choice_gate_effect(eff)
                    and not pm.get('continue_on_cancel')
                ):
                    break
                fn = getattr(self, f'_atomic_{rt}', None)
                try:
                    before_stats = self._snapshot_player_stats()
                    if callable(fn):
                        fn(player_id, card, pm, self._format_data_step_log(lg, player_id, card, pm, context_dict) if lg else lg, choice, context_dict)
                    elif lg:
                        self.log_msg(self._format_data_step_log(lg, player_id, card, pm, context_dict))
                    else:
                        self._log_mod_runtime_error(et, RuntimeError(f'Unknown effect: {et}'), player_id, card)
                    if rt not in stat_events.CONTAINER_EFFECTS:
                        self._dispatch_player_stat_changes(before_stats, player_id, card)
                except (ModLoopBreak, ModLoopContinue):
                    raise
                except ActionWorkBudgetExceeded:
                    raise
                except Exception as exc:
                    self._log_mod_runtime_error(et, exc, player_id, card)
        finally:
            self._active_effect_context = prev_context
            self._active_choice = prev_choice

    def _step_gate_allows(self, effect_type, effect, params, player_id, card=None):
        """Step-level gate for engine-path steps (Round 13 / batch 1).

        ``condition``/``cond``/``run_if`` must evaluate true and ``unless``/
        ``skip_if`` must evaluate false, otherwise the step is skipped without
        touching the world.  ``if``/``if_else``/``repeat_until`` own
        ``condition`` as their control operand and are gated by ``run_if`` /
        ``unless`` only; the key list comes from
        :func:`mod_runtime_v2.step_gate_conditions` so both paths agree on it.
        A condition written with an op both paths cannot read is reported
        through the mod-runtime error log and then **ignored** (the step runs),
        matching the pre-gate behaviour instead of guessing.
        """
        must_hold, must_not_hold, unreadable = step_gate_conditions(effect, effect_type, params)
        for condition in unreadable:
            op = (condition.get('op') or condition.get('type')
                  if isinstance(condition, dict) else type(condition).__name__)
            self._log_mod_runtime_error(
                effect_type,
                RuntimeError(f'unsupported step condition op: {op!r}'),
                player_id,
                card,
            )
        if not must_hold and not must_not_hold:
            return True
        for condition in must_hold:
            if not self._eval_condition(player_id, condition, card):
                return False
        for condition in must_not_hold:
            if self._eval_condition(player_id, condition, card):
                return False
        return True

    def _step_text_value(self, player_id, card, value):
        """Materialize a step parameter that is consumed as text.

        ``{"op": "var", ...}`` style values are evaluated through the engine's
        expression language so data can compute a status id, a var name or a log
        message; plain strings/numbers pass through unchanged.
        """
        if isinstance(value, dict):
            try:
                value = self._eval_expr(player_id, value, card)
            except Exception:
                return value
        return value

    def _same_timer_side(self, player_a: int, player_b: int) -> bool:
        if not (0 <= player_a < len(self.players) and 0 <= player_b < len(self.players)):
            return False
        team_of = getattr(self, 'team_of', None)
        if callable(team_of):
            try:
                return team_of(player_a) == team_of(player_b)
            except Exception:
                return player_a == player_b
        return player_a == player_b

    def _opposite_timer_side(self, player_a: int, player_b: int) -> bool:
        if not (0 <= player_a < len(self.players) and 0 <= player_b < len(self.players)):
            return False
        team_of = getattr(self, 'team_of', None)
        if callable(team_of):
            try:
                return team_of(player_a) != team_of(player_b)
            except Exception:
                return player_a != player_b
        return player_a != player_b

    def _timer_trigger_matches(self, entry: dict, current_player: int, phase: str = 'normal') -> bool:
        trigger = str(entry.get('trigger') or 'target_turn_start')
        owner_id = int(entry.get('owner_id', current_player))
        target_id = int(entry.get('target_id', owner_id))
        if trigger == 'target_turn_start_after_status_clear':
            return phase == 'after_status_clear' and current_player == target_id
        if trigger == 'target_turn_start_after_draw':
            return phase == 'after_turn_start_draw' and current_player == target_id
        if trigger in ('target_turn_end', 'turn_end'):
            return phase == 'turn_end' and current_player == target_id
        if trigger == 'owner_turn_end':
            return phase == 'turn_end' and current_player == owner_id
        if trigger == 'any_turn_end':
            return phase == 'turn_end'
        if phase != 'normal':
            return False
        if trigger in ('target_turn_start', 'turn_start'):
            return current_player == target_id
        if trigger == 'owner_turn_start':
            return current_player == owner_id
        if trigger == 'friendly_turn_start':
            return self._same_timer_side(owner_id, current_player)
        if trigger == 'enemy_turn_start':
            return self._opposite_timer_side(owner_id, current_player)
        if trigger == 'any_turn_start':
            return True
        return False

    def _timer_targets(self, player_id: int, target) -> List[int]:
        if target in ('global', 'team'):
            return [player_id]
        try:
            ids = self._resolve_targets(player_id, target)
        except Exception:
            ids = [player_id]
        ids = [int(pid) for pid in ids if isinstance(pid, int) and 0 <= pid < len(self.players)]
        return ids or [player_id]

    def _clone_timer_effects(self, effects):
        try:
            return json.loads(json.dumps(effects or [], ensure_ascii=False))
        except Exception:
            return list(effects or [])

    def _register_timed_effect(self, owner_id: int, target_id: int, trigger: str, duration: int,
                               effects, card=None, condition=None):
        if duration <= 0 or not effects:
            return
        if not hasattr(self, 'timed_effects') or not isinstance(self.timed_effects, list):
            self.timed_effects = []
        timer_serial = int(getattr(self, '_timed_effect_serial', 0) or 0) + 1
        self._timed_effect_serial = timer_serial
        entry = {
            '_timer_id': timer_serial,
            'owner_id': owner_id,
            'target_id': target_id,
            'trigger': trigger or 'target_turn_start',
            'remaining': max(1, min(int(duration), 999)),
            'effects': self._clone_timer_effects(effects),
        }
        if condition is not None:
            cloned_condition = self._clone_timer_effects([condition])
            entry['condition'] = cloned_condition[0] if cloned_condition else condition
        if card is not None and getattr(card, 'instance_id', None) is not None:
            entry['card_instance_id'] = card.instance_id
        self.timed_effects.append(entry)
        if len(self.timed_effects) > 200:
            self.timed_effects = self.timed_effects[-200:]

    def _run_target_turn_start_after_draw_equipment(self, current_player: int) -> None:
        """Run equipment events that resolve after the target's turn-start draw."""
        for owner_id, eq in list(self._iter_equipment_targeting_player(current_player)):
            if self.game_over or getattr(self, 'pending_v2_ui', None) or self.pending_choice is not None:
                return
            if not self._has_card_event(eq.card_def, 'target_turn_start_after_draw'):
                continue
            try:
                effect_target_id = int(getattr(eq, 'effect_target', owner_id))
            except (TypeError, ValueError):
                effect_target_id = current_player
            if not (0 <= effect_target_id < len(self.players)):
                effect_target_id = current_player
            self._run_card_event(
                owner_id,
                eq.card_instance,
                'target_turn_start_after_draw',
                None,
                {'source_id': owner_id, 'target_id': effect_target_id},
            )

    def _run_timed_effects_for_turn(self, current_player: int, phase: str = 'normal'):
        if not getattr(self, 'timed_effects', None):
            return
        pending = list(self.timed_effects)
        self.timed_effects = []
        kept = []
        processed_count = 0
        while pending and processed_count < 512:
            entry = pending.pop(0)
            if not isinstance(entry, dict):
                continue
            if not self._timer_trigger_matches(entry, current_player, phase):
                kept.append(entry)
                continue
            timer_id = entry.get('_timer_id')
            if timer_id is None:
                timer_id = int(getattr(self, '_timed_effect_serial', 0) or 0) + 1
                self._timed_effect_serial = timer_id
                entry['_timer_id'] = timer_id
            if bool(getattr(self, '_turn_boundary_active', False)):
                key = ('timed_effect', str(phase or ''), int(current_player), int(timer_id))
                if not self._turn_boundary_claim(key):
                    kept.append(entry)
                    continue
            owner_id = int(entry.get('owner_id', current_player))
            target_id = int(entry.get('target_id', owner_id))
            remaining = int(entry.get('remaining', 0))
            timer_card = None
            if entry.get('card_instance_id') is not None:
                timer_card = self._find_card_by_instance_id(entry.get('card_instance_id'))
            timer_context = {
                'event': 'timed_effect',
                'source_id': owner_id,
                'target_id': target_id,
                'timer_current_player': current_player,
                'timer_remaining': remaining,
            }
            condition = entry.get('condition')
            condition_holds = True
            if condition is not None:
                condition_holds = self._loop_iteration_allows(owner_id, timer_card, condition, timer_context)
            if condition_holds:
                self._run_effect_list(
                    owner_id,
                    timer_card,
                    entry.get('effects', []),
                    None,
                    timer_context,
                )
            entry['remaining'] = remaining - 1
            if entry['remaining'] > 0:
                kept.append(entry)
            processed_count += 1
            if self.timed_effects:
                pending.extend(self.timed_effects)
                self.timed_effects = []
        if pending:
            kept.extend(pending)
        if self.timed_effects:
            kept.extend(self.timed_effects)
        self.timed_effects = kept[-200:]

    # ------------------------------------------------------------------
    # Round 37 / 批次 AD-2：延迟效果族三合一 —— ``delayed_effect``
    # （旧 ``timed_effect`` / ``delayed_blind_next_turn`` /
    # ``delayed_reveal_hand_next_turn``，三个旧名进 REMOVED_ATOMIC_OPS）。
    #
    # 三条分支都还是同一个 ``_register_timed_effect`` 计时表，所以**时点语义**
    # 与合并前逐条相同：
    #
    #   * ``mode:"timed"``（默认，旧 ``timed_effect``）—— ``trigger`` 透传
    #     （别名照旧归一），``duration``/``turns`` 定持续回合数，``once:true``
    #     等价于 ``duration:1``，``body``/``effects``/``steps`` 到点时按原顺序
    #     结算，可选的火时 ``condition`` 走同一条 ``_loop_iteration_allows``。
    #   * ``mode:"blind"``（旧 ``delayed_blind_next_turn``）—— 目标下回合开始、
    #     **状态清算之后**（``target_turn_start_after_status_clear``）失明
    #     ``amount`` 层 + 洗牌，固定 ``duration:1``。
    #   * ``mode:"reveal_hand"``（旧 ``delayed_reveal_hand_next_turn``）—— 目标
    #     下回合开始时（``target_turn_start``）展示其手牌，固定 ``duration:1``。
    #
    # ``target`` 三个分支共用同一个选择器集合（``_timer_targets``：「每个目标各
    # 登记一份」的口径不变）。
    # ------------------------------------------------------------------
    DELAYED_EFFECT_MODES = ('timed', 'blind', 'reveal_hand')

    def _delayed_effect_mode(self, params) -> str:
        """``delayed_effect`` 的 ``mode`` 判别值（别名归一，默认 ``timed``）。"""

        mode = str(params.get('mode') or '').strip().lower()
        return {
            '': 'timed',
            'timed_effect': 'timed',
            'timer': 'timed',
            'custom': 'timed',
            'blind_next_turn': 'blind',
            'delayed_blind_next_turn': 'blind',
            'reveal_hand_next_turn': 'reveal_hand',
            'delayed_reveal_hand_next_turn': 'reveal_hand',
        }.get(mode, mode)

    def _atomic_delayed_effect(self, player_id, card, params, log, choice, context):
        mode = self._delayed_effect_mode(params if isinstance(params, dict) else {})
        if mode not in self.DELAYED_EFFECT_MODES:
            self._log_mod_runtime_error(
                'delayed_effect', RuntimeError(f'unsupported mode: {mode}'), player_id, card,
            )
            return
        if mode == 'timed':
            # Round 16 unified listener contract: ``trigger`` (aliases
            # ``turn_start``/``turn_end``/... normalised), ``duration`` (alias
            # ``turns``), ``body`` (aliases ``effects``/``steps``) and an
            # optional fire-time ``condition`` are shared with the rest of the
            # listener family.
            trigger = str(
                self._step_text_value(player_id, card, params.get('trigger')) or ''
            )
            trigger = normalize_listener_trigger('delayed_effect', trigger, default='target_turn_start')
            if not listener_trigger_is_supported('delayed_effect', trigger):
                self._log_mod_runtime_error(
                    'delayed_effect', RuntimeError(f'unsupported trigger: {trigger}'), player_id, card,
                )
                return
            duration = self._eval_int(player_id, params.get('duration', params.get('turns', 1)), card, 1)
            if params.get('once') is True:
                duration = 1
            effects = listener_body_from_params(params)
            if not effects:
                return
            condition = listener_condition_from_params(params)
            for target_id in self._timer_targets(player_id, params.get('target', 'self')):
                self._register_timed_effect(player_id, target_id, trigger, duration, effects, card, condition=condition)
            return
        if mode == 'blind':
            amount = self._eval_int(player_id, params.get('amount', 1), card, 1)
            # 墨水修复（设计 9.22）：``status_add_named`` 已在原子收敛中移除，
            # 这里换用规范写法 ``status_op``，失明层数才能真正加上。
            effects = [
                {'op': 'status_op', 'action': 'add', 'status': 'blind', 'target': 'target', 'amount': amount},
                {'type': 'shuffle', 'params': {'zone': 'hand', 'target': 'target'}},
            ]
            trigger = 'target_turn_start_after_status_clear'
        else:
            # ``mode:"reveal_hand"``：固定「下回合开始时展示其手牌」。
            effects = [{'type': 'reveal', 'params': {'mode': 'enemy_hand', 'target': 'target'}}]
            trigger = 'target_turn_start'
        for target_id in self._timer_targets(player_id, params.get('target', 'target')):
            self._register_timed_effect(player_id, target_id, trigger, 1, effects, card)
            if log:
                self.log_msg(log)

    # Round 41 / 批次 AE-5：``countdown_var`` 已删除——"写一个初值 + 每次触发减 1"
    # 就是两条通用步骤：``{"op":"player_var_change","mode":"set",...}`` 加
    # ``{"op":"delayed_effect","mode":"timed","trigger":…,"duration":…,
    # "body":[{"op":"player_var_change","mode":"sub",…}]}``（Round 37 / 批次 AD-2
    # 起 ``_register_timed_effect`` 的定时器已由 ``delayed_effect(mode:"timed")`` 承接）。
    # 旧名进 ``mod_spec_v2.REMOVED_ATOMIC_OPS``，写出来是显式报错。

    def _played_cards_total_this_turn(self, target_id: int, exclude_current: bool = False,
                                      actor_id: Optional[int] = None) -> int:
        """Total cards the given player has played this turn.

        The engine records every play *before* its effects resolve, so data steps
        that want "cards played before this one" pass ``exclude_current`` and the
        acting player to drop the card that is currently being resolved.
        """
        if not self._valid_player_id(target_id):
            return 0
        played = getattr(self.players[target_id], 'cards_played_this_turn', {}) or {}
        total = 0
        for value in played.values():
            try:
                total += int(value or 0)
            except (TypeError, ValueError):
                continue
        total = max(0, total)
        if exclude_current:
            actor = target_id if actor_id is None else actor_id
            try:
                actor = int(actor)
            except (TypeError, ValueError):
                actor = target_id
            if int(target_id) == actor:
                total = max(0, total - 1)
        return total

    def _current_damage_type(self) -> str:
        """Damage type of the effect that is currently resolving.

        Used by data steps that only react to physical (or only to magic) damage,
        e.g. a blood-debt listener on the ``on_damage_taken`` event.
        """
        contexts = []
        active = getattr(self, '_active_effect_context', None)
        if isinstance(active, dict):
            contexts.append(active)
        current = getattr(self, '_current_damage_context', None)
        if isinstance(current, dict):
            contexts.append(current)
        for ctx in contexts:
            for key in ('damage_type', 'damage_kind'):
                value = ctx.get(key)
                if value:
                    return str(value)
            for nested_key in ('current_action', 'vars', 'action', 'context'):
                nested = ctx.get(nested_key)
                if not isinstance(nested, dict):
                    continue
                for key in ('damage_type', 'damage_kind'):
                    value = nested.get(key)
                    if value:
                        return str(value)
        return ''

    def _card_cost_value(self, player_id, expr: dict, card: Optional[CardInstance] = None) -> int:
        """Actual cost of a card: the per-instance override first, then the card def."""
        if not isinstance(expr, dict):
            expr = {}
        target_card = self._resolve_card_ref(player_id, expr.get('card', {'ref': 'current_card'}), card)
        if target_card is None:
            return 0
        currency = str(expr.get('currency', expr.get('resource', 'e')) or 'e').strip().lower()
        card_def = getattr(target_card, 'card_def', None)
        # ``include_extras`` folds in the cost modifiers that are only known to
        # the holder (same-name surcharge, bamboo rebate, Frost, symbiosis):
        # the "actual cost" cards such as the Arctic Ruby pay half of it.
        include_extras = bool(expr.get('include_extras', expr.get('with_extras', False)))
        if currency in ('m', 'magic', 'mana'):
            override = getattr(target_card, 'cost_m_override', None)
            if override is not None:
                return max(0, int(override))
            return max(0, int(getattr(card_def, 'cost_m', 0) or 0))
        override = getattr(target_card, 'cost_e_override', None)
        base = max(0, int(getattr(card_def, 'cost_e', 0) or 0))
        if override is not None:
            base = max(0, int(override))
        if include_extras:
            owner_id = player_id
            try:
                located_owner, _, _ = self._find_card_location(target_card)
                if located_owner is not None and 0 <= int(located_owner) < len(self.players):
                    owner_id = int(located_owner)
            except Exception:
                owner_id = player_id
            try:
                base += int(self._get_extra_e_for_card(owner_id, target_card))
            except Exception:
                pass
        return max(0, int(base))

    def _eval_expr(self, player_id, expr, card=None):
        if isinstance(expr, dict):
            ref = expr.get('ref') or expr.get('op') or expr.get('type')
            if ref in ('const', 'literal'):
                return expr.get('value', expr.get('const', 0))
            if ref in ('add', 'sub', 'mul', 'div', '+', '-', '*', '/', 'min', 'max'):
                op = {'+': 'add', '-': 'sub', '*': 'mul', '/': 'div'}.get(ref, ref)
                values = expr.get('values')
                if values is None:
                    values = [expr.get('a', 0), expr.get('b', 0)]
                nums = [self._eval_expr(player_id, value, card) for value in values]
                nums = [int(self._scalar_value(num, 0)) for num in nums]
                if op == 'add':
                    return sum(nums)
                if op == 'sub':
                    return nums[0] - sum(nums[1:]) if nums else 0
                if op == 'mul':
                    out = 1
                    for num in nums:
                        out *= num
                    return out
                if op == 'div':
                    if len(nums) < 2 or nums[1] == 0:
                        return 0
                    rounding = str(expr.get('round', expr.get('rounding', '')) or '').strip().lower()
                    if rounding in ('ceil', 'up', 'ceiling', '向上'):
                        return int(math.ceil(nums[0] / nums[1]))
                    if rounding in ('floor', 'trunc', 'down', 'int', '向下'):
                        return int(math.floor(nums[0] / nums[1]))
                    if rounding in ('round', 'nearest', 'half_up', '四舍五入'):
                        return int(round(nums[0] / nums[1]))
                    # 不写 ``round`` 时保持老口径：引擎路径是整除（截断）。
                    return nums[0] // nums[1]
                if op == 'min':
                    return min(nums) if nums else 0
                if op == 'max':
                    return max(nums) if nums else 0
            if ref in ('ceil', 'floor'):
                # Percentage expressions such as the Arctic Nuke's
                # ``ceil(health * 0.08)`` need real float math: the generic
                # arithmetic ops truncate to int before the caller sees it.
                raw = expr.get('values', expr.get('value', expr.get('a', 0)))
                if isinstance(raw, (list, tuple)):
                    raw = raw[0] if raw else 0
                number = self._scalar_value(self._eval_expr(player_id, raw, card), 0)
                try:
                    number = float(number)
                except (TypeError, ValueError):
                    number = 0.0
                return int(math.ceil(number)) if ref == 'ceil' else int(math.floor(number))
            if ref in ('random', 'random_int', 'rand'):
                # Round 49 / 批次 AM：取值范围表达式（与 v2 运行时的
                # ``eval_v2_value`` random 分支同口径：闭区间整数）。
                lo = self._eval_int(player_id, expr.get('min', expr.get('a', 1)), card, 1)
                hi = self._eval_int(player_id, expr.get('max', expr.get('b', lo)), card, lo)
                if hi < lo:
                    lo, hi = hi, lo
                return random.randint(int(lo), int(hi))
            if ref in ('health_percent', 'percent_health'):
                # ``ceil`` of a percentage of the target's *current* health, used
                # by cards such as the Arctic Nuke.  Kept in float math on
                # purpose: the generic mul/div ops truncate before rounding.
                target_id = self._resolve_target(player_id, expr.get('target', 'target'))
                if not self._valid_player_id(target_id):
                    return 0
                try:
                    percent = float(expr.get('percent', expr.get('value', 0.0)) or 0.0)
                except (TypeError, ValueError):
                    percent = 0.0
                minimum = expr.get('minimum')
                value = int(math.ceil(max(0, int(self.players[target_id].health or 0)) * percent))
                if minimum is not None:
                    try:
                        value = max(value, int(minimum))
                    except (TypeError, ValueError):
                        pass
                return value
            if ref == 'equip_turns':
                eq = self._find_equipment_for_card(player_id, card)
                return int(eq.turns_equipped) if eq is not None else int(getattr(card, 'equip_turns', 0) if card is not None else 0)
            if ref == 'durability':
                return int(getattr(card, 'durability', 0)) if card is not None else 0
            if ref == 'equipment_count_named':
                tid = self._resolve_target(player_id, expr.get('target', 'self'))
                card_id = str(expr.get('card_id', '') or '')
                if tid < 0:
                    ids = range(len(self.players))
                else:
                    ids = [tid]
                id_set = set(ids)
                return sum(
                    1
                    for owner_id, ps in enumerate(self.players)
                    for eq in ps.equipment
                    if eq.def_id == card_id
                    and int(getattr(eq, 'effect_target', getattr(eq, 'owner', owner_id))) in id_set
                )
            if ref == 'damage_source':
                context = getattr(self, '_active_effect_context', {}) or {}
                return int(context.get('source_id', player_id))
            if ref in ('damage_amount', 'current_damage'):
                context = getattr(self, '_active_effect_context', {}) or {}
                return int(context.get('damage', context.get('amount', 0)) or 0)
            if ref == 'timer_remaining':
                context = getattr(self, '_active_effect_context', {}) or {}
                return int(context.get('timer_remaining', 0))
            if ref == 'loop_index':
                context = getattr(self, '_active_effect_context', {}) or {}
                return int(context.get('loop_index', context.get('list_index', context.get('equipment_index', context.get('repeat_index', 0)))) or 0)
            if ref == 'status_count':
                target_id = self._resolve_target(player_id, expr.get('target', 'self'))
                return self._get_status_count(target_id, expr.get('status', ''))
            if ref == 'player_stat':
                # 设计 2026-09-29：引擎路径条件与运行时同口径——读玩家资源
                # （elixir/magic/health/max_* 等）。此前引擎求值器不认，条件恒 0。
                target_id = self._resolve_target(player_id, expr.get('target', 'self'))
                if not self._valid_player_id(target_id):
                    return 0
                stat = str(expr.get('stat', expr.get('name', '')) or '').strip().lower()
                stat_map = {
                    'elixir': 'elixir', 'e': 'elixir',
                    'magic': 'magic', 'm': 'magic',
                    'health': 'health', 'hp': 'health', 'h': 'health',
                    'max_elixir': 'max_elixir', 'max_magic': 'max_magic',
                    'max_health': 'max_health', 'max_hp': 'max_health',
                    'armor': 'armor',
                }
                attr = stat_map.get(stat)
                if attr is None:
                    return 0
                return max(0, int(getattr(self.players[target_id], attr, 0) or 0))
            if ref == 'equipment_prop':
                # 设计 2026-09-29：引擎路径读装备属性（与运行时 equipment_prop
                # 同口径；装备引用默认 current_equipment）。
                eq = self._resolve_equipment_ref(
                    player_id, expr.get('equipment', {'ref': 'current_equipment'}), card,
                )
                if eq is None:
                    return 0
                return self._get_equipment_property_value(eq, expr.get('property', 'turns_equipped'))
            if ref == 'zone_count':
                target_id = self._resolve_target(player_id, expr.get('target', 'self'))
                if expr.get('require_selectable') or expr.get('exclude_current', expr.get('exclude_self', False)):
                    if not self._valid_player_id(target_id):
                        return 0
                    zone = str(expr.get('zone', 'hand') or 'hand')
                    zone_cards = [
                        zone_card for zone_card in self._card_zone_cards(target_id, zone)
                        if self._card_selectable_by_action(zone_card)
                    ]
                    # 设计 2026-09-29：排除正在结算的这张牌（出牌效果执行期间
                    # 它还在手牌里；与 mod_runtime_v2 同口径）。
                    if expr.get('exclude_current', expr.get('exclude_self', False)):
                        current_iid = getattr(card, 'instance_id', None)
                        if current_iid is not None:
                            zone_cards = [
                                zone_card for zone_card in zone_cards
                                if getattr(zone_card, 'instance_id', None) != current_iid
                            ]
                    return len(zone_cards)
                return self._zone_size(target_id, expr.get('zone', 'hand'))
            if ref in ('turn_damage_taken', 'turn_damage_dealt', 'last_turn_damage_taken',
                       'last_turn_damage_dealt', 'total_damage_taken', 'total_damage_dealt'):
                target_id = self._resolve_target(player_id, expr.get('target', 'self'))
                return self._get_player_property_value(target_id, ref)
            if ref == 'choice_target':
                return int(self._selected_choice_target(-1))
            if ref == 'choice_confirmed':
                active_choice = getattr(self, '_active_choice', None) or {}
                if not isinstance(active_choice, dict):
                    return 0
                return 1 if bool(active_choice.get('confirmed') or active_choice.get('accepted')) else 0
            if ref == 'selected_card_index':
                active_choice = getattr(self, '_active_choice', None) or {}
                if not isinstance(active_choice, dict):
                    return 0
                return int(active_choice.get('_selected_card_index', 0))
            if ref == 'selected_cards_count':
                active_choice = getattr(self, '_active_choice', None) or {}
                if not isinstance(active_choice, dict):
                    return 0
                ids = active_choice.get('target_instance_ids')
                if isinstance(ids, list):
                    return len(ids)
                return 1 if active_choice.get('target_instance_id') is not None else 0
            if ref in ('card_property', 'card_prop'):
                target_card = self._resolve_card_ref(player_id, expr.get('card', {'ref': 'current_card'}), card)
                if target_card is None:
                    return 0
                prop = str(expr.get('property', expr.get('prop', 'fusion_level')) or 'fusion_level')
                if prop == 'paid_e':
                    return int(getattr(target_card, '_paid_e_this_play', getattr(target_card, 'cost_e', 0)) or 0)
                if prop == 'paid_m':
                    return int(getattr(target_card, '_paid_m_this_play', getattr(target_card, 'cost_m', 0)) or 0)
                if prop == 'cost_e':
                    return int(target_card.cost_e)
                if prop == 'cost_m':
                    return int(target_card.cost_m)
                if prop == 'cost_e_override':
                    return int(target_card.cost_e_override if target_card.cost_e_override is not None else target_card.card_def.cost_e)
                if prop == 'cost_m_override':
                    return int(target_card.cost_m_override if target_card.cost_m_override is not None else target_card.card_def.cost_m)
                if prop in ('flags', 'tags'):
                    # 集合属性原样返回（配合 count 表达式计数），int() 会抛 TypeError。
                    value = getattr(target_card, prop, None)
                    return value if isinstance(value, (set, frozenset, list, tuple)) else set(value or ())
                if not hasattr(target_card, prop):
                    # Round 69 / 批次 BH：模组自定义卡属性（写侧落 ``custom_vars``）。
                    custom_vars = getattr(target_card, 'custom_vars', None)
                    if isinstance(custom_vars, dict):
                        try:
                            return int(self._scalar_value(custom_vars.get(prop, 0), 0) or 0)
                        except (TypeError, ValueError):
                            return 0
                    return 0
                return int(getattr(target_card, prop, 0))
            if ref == 'card_tag_count':
                target_card = self._resolve_card_ref(player_id, expr.get('card', {'ref': 'current_card'}), card)
                if target_card is None:
                    return 0
                return len(self._effective_card_flags(target_card))
            if ref == 'card_def_property':
                return self._get_card_def_property_value(player_id, expr.get('card', ''), expr.get('property', 'cost_e'), card)
            if ref == 'card_def_tags':
                return self._get_card_def_tags(player_id, expr.get('card', ''), card)
            if ref in ('equipment_property', 'equipment_prop'):
                eq = self._resolve_equipment_ref(player_id, expr.get('equipment', {'ref': 'current_equipment'}), card)
                return self._get_equipment_property_value(eq, expr.get('property', expr.get('prop', 'turns_equipped')))
            if ref == 'player_property':
                target_id = self._resolve_target(player_id, expr.get('target', 'self'))
                return self._get_player_property_value(target_id, expr.get('property', 'health'))
            if ref == 'var':
                target = expr.get('target', 'self')
                name = str(expr.get('name', 'var'))
                target_id = self._resolve_target(player_id, target)
                if self._is_suppressed_status_var(target_id, name):
                    return 0
                store = self._var_store_for_target(player_id, target)
                if name in store:
                    return self._scalar_value(store.get(name, 0), 0)
                # Steps that came from the v2 runtime keep their temporaries in
                # the live effect context (loop bodies are evaluated here).
                if target in ('self', None, ''):
                    active_context = getattr(self, '_active_effect_context', {}) or {}
                    context_vars = active_context.get('vars') if isinstance(active_context, dict) else None
                    if isinstance(context_vars, dict) and name in context_vars:
                        return self._scalar_value(context_vars.get(name), 0)
                return 0
            if ref == 'list_var':
                return self._scalar_value(self._eval_list(player_id, expr, card), 0)
            if ref == 'list':
                return self._scalar_value(self._eval_list(player_id, expr, card), 0)
            if ref == 'zone_list':
                return self._scalar_value(self._eval_list(player_id, expr, card), 0)
            if ref == 'list_length':
                return len(self._eval_list(player_id, expr.get('list', []), card))
            if ref == 'list_item':
                return self._scalar_value(self._list_item_raw(player_id, expr, card), 0)
            if ref in ('cards_played_this_turn', 'played_cards_this_turn', 'cards_played'):
                target_id = self._resolve_target(player_id, expr.get('target', 'self'))
                if not self._valid_player_id(target_id):
                    target_id = player_id
                return self._played_cards_total_this_turn(
                    target_id,
                    exclude_current=bool(expr.get('exclude_current', expr.get('exclude_self', False))),
                    actor_id=player_id,
                )
            if ref in ('damage_type', 'current_damage_type'):
                return self._current_damage_type()
            if ref in ('card_cost', 'actual_card_cost'):
                return self._card_cost_value(player_id, expr, card)
            if ref == 'collection_op':
                # Round 47 / 批次 AK：集合表达式与 v2 运行时共用一份实现；
                # 引擎原生路径（``_run_effect_list`` 里的嵌套体）也能读到
                # 当前效果上下文里的循环变量 / ``as`` 绑定。
                from mod_runtime_v2 import eval_collection_op
                live_context = getattr(self, '_active_effect_context', None)
                live_context = dict(live_context) if isinstance(live_context, dict) else {}
                live_context.setdefault('source_player', player_id)
                live_context.setdefault('target_player', player_id)
                live_context.setdefault('card', card)
                live_context.setdefault('vars', {})
                return eval_collection_op(self, live_context, expr)
            if ref in ('random_card', 'weighted_card', 'random_card_id'):
                # Round 55 / 批次 AS：按权重抽一张卡定义 id（与 v2 运行时同一份实现）。
                from mod_runtime_v2 import eval_v2_value as _eval_v2_value
                live_context = getattr(self, '_active_effect_context', None)
                live_context = dict(live_context) if isinstance(live_context, dict) else {}
                live_context.setdefault('source_player', player_id)
                live_context.setdefault('card', card)
                live_context.setdefault('vars', {})
                return _eval_v2_value(self, live_context, expr)
            if ref in ('last_positive_hits', 'positive_hits'):
                active_context = getattr(self, '_active_effect_context', {}) or {}
                nested_vars = active_context.get('vars') if isinstance(active_context.get('vars'), dict) else {}
                value = active_context.get('last_positive_hits', nested_vars.get('last_positive_hits', 0))
                return int(self._scalar_value(value, 0))
            if ref in ('current_turn_player', 'turn_player', 'active_player'):
                return int(getattr(self, 'current_player', player_id) or 0)
            if ref in ('card_var', 'card_custom_var'):
                target_card = self._resolve_card_ref(player_id, expr.get('card', {'ref': 'current_card'}), card)
                if target_card is None:
                    return int(expr.get('default', 0) or 0)
                store = getattr(target_card, 'custom_vars', None)
                name = str(expr.get('name', expr.get('var', '')) or '')
                if not isinstance(store, dict) or not name:
                    return int(expr.get('default', 0) or 0)
                return int(self._scalar_value(store.get(name, expr.get('default', 0)), 0))
            if ref == 'count':
                # 计数表达式（三叉戟"该卡牌标签数量×5"等）：对象可为集合/列表或数值。
                # 注意缩进：必须在 isinstance(expr, dict) 块内，否则非 dict 表达式
                # 走到此处时 ref 尚未赋值（UnboundLocalError，R-32186）。
                subject = self._eval_expr(player_id, expr.get('of'), card)
                if isinstance(subject, (set, frozenset, list, tuple, dict)):
                    return len(subject)
                try:
                    return int(subject or 0)
                except (TypeError, ValueError):
                    return 0
        return self._base_eval_expr(player_id, expr, card)

    def _eval_condition(self, player_id, cond, card=None):
        if isinstance(cond, dict) and cond.get('op') in (
            'eq', 'ne', 'gt', 'gte', 'lt', 'lte', '>', '>=', '<', '<=', '==', '!=',
        ):
            # Round 13: the v2 condition language names its comparisons
            # ``eq``/``ne``/... (and accepts the raw symbol as the op).  Both
            # execution paths must read the same gate, so map the aliases onto
            # the engine's own ``compare`` semantics before falling through.
            a = self._eval_expr(player_id, cond.get('a', 0), card)
            b = self._eval_expr(player_id, cond.get('b', 0), card)
            operator = cond.get('operator') or {
                'eq': '=', 'ne': '!=', 'gt': '>', 'gte': '>=', 'lt': '<', 'lte': '<=',
                '==': '=', '!=': '!=', '>': '>', '>=': '>=', '<': '<', '<=': '<=',
            }.get(cond.get('op'), '=')
            return (a == b) if operator in ('=', '==') else (a != b) if operator in ('!=', '<>') \
                else (a < b) if operator == '<' else (a > b) if operator == '>' \
                else (a <= b) if operator == '<=' else (a >= b)
        if isinstance(cond, dict) and cond.get('op') in ('and', 'or') and (
            isinstance(cond.get('conditions'), list) or isinstance(cond.get('values'), list)
        ):
            # ``{"op": "and", "conditions": [...]}`` is the v2 spelling; the
            # engine's own data uses the ``a``/``b`` pair handled further down.
            parts = cond.get('conditions')
            if not isinstance(parts, list):
                parts = cond.get('values') or []
            results = [bool(self._eval_condition(player_id, item, card)) for item in parts]
            return all(results) if cond.get('op') == 'and' else any(results)
        if isinstance(cond, dict) and cond.get('op') == 'not' and 'condition' in cond:
            return not bool(self._eval_condition(player_id, cond.get('condition'), card))
        if isinstance(cond, dict) and cond.get('op') == 'equip_turns':
            a = self._eval_expr(player_id, {'ref': 'equip_turns'}, card)
            b = int(self._eval_expr(player_id, cond.get('value', 0), card))
            cmp = cond.get('operator', '=')
            return (a == b) if cmp == '=' else (a != b) if cmp == '!=' else (a < b) if cmp == '<' else (a > b) if cmp == '>' else (a <= b) if cmp == '<=' else (a >= b)
        if isinstance(cond, dict) and cond.get('op') in ('target_selectable', 'player_selectable'):
            target_id = self._resolve_target(player_id, cond.get('target', 'target'))
            return bool(self._target_can_be_selected(
                player_id, target_id, allow_self=cond.get('allow_self', True),
            ))
        if isinstance(cond, dict) and cond.get('op') == 'var_compare':
            name = str(cond.get('name', 'var'))
            target_ref = self._resolve_target(player_id, cond.get('target', 'self'))
            if self._is_suppressed_status_var(target_ref, name):
                a = 0
            else:
                a = int(self._scalar_value(self._var_store_for_target(player_id, cond.get('target', 'self')).get(name, 0), 0))
            b = int(self._eval_expr(player_id, cond.get('value', 0), card))
            cmp = cond.get('operator', '=')
            return (a == b) if cmp == '=' else (a != b) if cmp == '!=' else (a < b) if cmp == '<' else (a > b) if cmp == '>' else (a <= b) if cmp == '<=' else (a >= b)
        if isinstance(cond, dict) and cond.get('op') in ('has_status_named', 'has_status'):
            target_id = self._resolve_target(player_id, cond.get('target', 'self'))
            status_name = str(cond.get('name', cond.get('status', cond.get('id', ''))))
            if self._is_status_immune(target_id) and status_name not in ('status_immune', 'immune', '状态免疫'):
                return False
        if isinstance(cond, dict) and cond.get('op') == 'list_contains':
            values = self._eval_list(player_id, cond.get('list', []), card)
            item = self._serializable_list_item(self._eval_raw_item(player_id, cond.get('item', 0), card))
            return any(self._same_list_item(value, item) for value in values)
        if isinstance(cond, dict) and cond.get('op') == 'damage_source_relation':
            context = getattr(self, '_active_effect_context', {}) or {}
            source_id = int(context.get('source_id', player_id))
            target_id = int(context.get('target_id', player_id))
            relation = str(cond.get('relation', 'any'))
            if relation == 'any':
                return 0 <= source_id < len(self.players)
            if relation == 'self':
                return source_id == target_id
            same_side = self._same_timer_side(source_id, target_id)
            if relation in ('friendly', 'ally'):
                return same_side and source_id != target_id
            if relation == 'same_side':
                return same_side
            if relation == 'enemy':
                return self._opposite_timer_side(source_id, target_id)
            return False
        if isinstance(cond, dict) and cond.get('op') == 'event_card_type':
            context = getattr(self, '_active_effect_context', {}) or {}
            expected = str(cond.get('card_type', 'any') or 'any')
            actual = str(context.get('event_card_type', '') or '')
            return expected == 'any' or expected == actual
        if isinstance(cond, dict) and cond.get('op') == 'has_tag':
            target_card = self._resolve_card_ref(player_id, cond.get('card', {'ref': 'current_card'}), card)
            if target_card is None:
                return False
            tag = normalize_card_flag(cond.get('tag', ''))
            flags = normalize_card_flags(getattr(target_card.card_def, 'flags', set()) or set())
            flags.update(normalize_card_flags(getattr(target_card, 'instance_flags', set()) or set()))
            flags.difference_update(normalize_card_flags(getattr(target_card, 'disabled_flags', set()) or set()))
            return tag in flags
        if isinstance(cond, dict) and cond.get('op') in ('card_is_counter', 'is_counter_card'):
            target_card = self._resolve_card_ref(
                player_id, cond.get('card', {'ref': 'current_card'}), card,
            )
            return bool(self._is_counter_card(target_card))
        if isinstance(cond, dict) and cond.get('op') in ('has_status_tag', 'status_has_tag'):
            tid = self._resolve_target(player_id, cond.get('target', 'self'))
            tag = str(cond.get('tag', cond.get('value', '')) or '')
            status_id = str(cond.get('status', cond.get('id', '')) or '')
            return self._player_has_status_tag(tid, tag, status_id=status_id)
        if isinstance(cond, dict) and cond.get('op') in ('damage_type_is', 'damage_type'):
            expected = str(
                cond.get('type_name') or cond.get('damage_type') or cond.get('value') or 'physical'
            ).strip().lower()
            actual = self._current_damage_type().strip().lower()
            if expected in ('any', '*', ''):
                return bool(actual)
            return actual == expected
        return self._base_eval_condition(player_id, cond, card)

    def _eval_int(self, player_id, value, card=None, default=0):
        try:
            return int(self._scalar_value(self._eval_expr(player_id, value, card), default))
        except Exception:
            try:
                return int(value)
            except Exception:
                return default

    def _card_needs_choice(self, card: CardInstance) -> bool:
        if 'wide_strike' in self._effective_card_flags(card):
            return False
        declaration = self._play_choice_request_declaration(card)
        if declaration and self._play_choice_request_needed(declaration, card, None):
            # Round 19: the pre-play prompt is declared by card data; a
            # ``needs_target`` card (Blood Sugar) asks for the attack target
            # first and for the mode right after.
            return True
        if self._card_has_flag(card, 'spikeball_boost'):
            owner_id, zone_name, _ = self._find_card_location(card)
            if owner_id is not None and zone_name == 'hand':
                try:
                    if len(self.players[owner_id].hand) < 4:
                        return False
                except Exception:
                    pass
        if self._base_card_needs_choice(card):
            return True
        if self._get_choice_request(card) is not None:
            return True
        return self._v2_play_requires_choice_target(card) or self._root_play_requires_owner_target(card)

    def _get_choice_type(self, card: CardInstance) -> str:
        if 'wide_strike' in self._effective_card_flags(card):
            return ''
        effect = self._get_choice_request(card)
        if effect:
            return self._choice_type_for_effect(effect, card)
        if self._v2_play_requires_choice_target(card) or self._root_play_requires_owner_target(card):
            return 'choose_target'
        base = self._base_get_choice_type(card)
        return base or ''

    def _choice_satisfies_request(self, card: CardInstance, choice) -> bool:
        if not self._card_needs_choice(card):
            return True
        if not isinstance(choice, dict):
            return False
        if self._get_choice_request(card, choice) is not None:
            return False
        if 'wide_strike' in self._effective_card_flags(card):
            return True
        if self._v2_play_requires_choice_target(card) or self._root_play_requires_owner_target(card):
            return self._choice_target_from_choice(choice) >= 0
        return True

    def _process_atomic_effects(self, player_id: int, card: CardInstance, choice: Optional[dict], context: str):
        context_name = context if isinstance(context, str) else str((context or {}).get('context', ''))
        context_dict = context if isinstance(context, dict) else ({'context': context} if context else {})
        effects = self._play_effects_for_card(card) if context_name == 'play' else card.card_def.effects
        prev_choice = getattr(self, '_active_choice', None)
        if isinstance(choice, dict):
            self._active_choice = choice
        try:
            for effect in effects:
                if isinstance(effect, str):
                    eff_type = effect
                    params = {}
                    log = ''
                else:
                    eff_type = effect.get('type', '')
                    params = effect.get('params', {})
                    log = effect.get('log', '')
                if context_name == 'play' and eff_type in self.EVENT_EFFECT_TYPES:
                    continue
                if self._fatal_declaration_kind(eff_type, params) and context_name == 'play':
                    if log:
                        self.log_msg(log)
                    continue
                retired_error = self._retired_atom_runtime_error(eff_type)
                if retired_error is not None:
                    self._log_mod_runtime_error(eff_type, retired_error, player_id, card)
                    continue
                resolved_type = self._EFFECT_ALIASES.get(eff_type, eff_type)
                handler = getattr(self, f'_atomic_{resolved_type}', None)
                try:
                    before_stats = self._snapshot_player_stats()
                    if handler:
                        handler(player_id, card, params, log, choice, context_dict)
                    elif log:
                        self.log_msg(log)
                    else:
                        self._log_mod_runtime_error(eff_type, RuntimeError(f'Unknown effect: {eff_type}'), player_id, card)
                    if resolved_type not in stat_events.CONTAINER_EFFECTS:
                        self._dispatch_player_stat_changes(before_stats, player_id, card)
                except (ModLoopBreak, ModLoopContinue) as exc:
                    self._log_mod_runtime_error(eff_type, RuntimeError(f'{type(exc).__name__} outside loop'), player_id, card)
                except Exception as exc:
                    self._log_mod_runtime_error(eff_type, exc, player_id, card)
        finally:
            self._active_choice = prev_choice

    def _apply_card_effect(self, player_id: int, card: CardInstance, choice: Optional[dict] = None):
        previous_card = getattr(self, '_active_v2_card', None)
        self._active_v2_card = card
        try:
            from gtn.rules.formal_logic_runtime import formal_proxy_suppresses_effect
            if formal_proxy_suppresses_effect(card):
                self.log_msg(f"{self.pn(player_id)}使用了{card.name_cn}（宏定义代理）")
                return
            engine_effect = self._declared_engine_effect(card)
            if engine_effect:
                getattr(self, engine_effect)(player_id, card, choice)
                return
            # For thorn cards with damage/hits but no dedicated effect handler,
            # apply attack damage only if the card has no v2 on_play event
            # (v2 events handle their own damage logic)
            card_damage = getattr(card.card_def, 'damage', 0)
            card_hits_val = self._card_total_hits(card)
            has_v2_play = self._card_has_v2_event(card.card_def, 'on_play')
            if card.card_type == 'thorn' and card_damage > 0 and not has_v2_play:
                method_name = f'_effect_{card.def_id.lower()}'
                if not hasattr(self, method_name):
                    # 2026-10-19：出牌日志先于伤害写入（与 v2 原子路径一致）——
                    # 否则纯伤害攻击牌的「使用了X」排在「受到ND」之后，且在
                    # deal_attack_damage 的早退路径（目标已倒地/伤害延迟）下
                    # 整段出牌在战报里凭空消失。
                    self._log_card_play(player_id, card)
                    dmg = self._modified_attack_damage(card_damage, card)
                    is_precision = 'precision' in self._effective_card_flags(card)
                    if 'wide_strike' in self._effective_card_flags(card):
                        target_ids = self._wide_strike_target_ids(player_id, card)
                    elif hasattr(self, '_selected_attack_target'):
                        target_id = self._selected_attack_target(player_id, choice)
                        target_ids = [target_id]
                    else:
                        target_id = 1 - player_id
                        target_ids = [target_id]
                    for target_id in target_ids:
                        if not (0 <= int(target_id) < len(self.players)):
                            continue
                        self.deal_attack_damage(target_id, dmg, card_hits_val, is_precision=is_precision, attacker_id=player_id, source_card=card)
                    return
            if self._card_has_v2_event(card.card_def, 'on_play'):
                self._run_v2_card_event(player_id, card, 'on_play', choice)
                return
            if self._card_has_script(card.card_def) or card.card_def.effects:
                self._process_atomic_effects(player_id, card, choice, 'play')
                return
            method_name = f'_effect_{card.def_id.lower()}'
            if hasattr(self, method_name):
                getattr(self, method_name)(player_id, card, choice)
            else:
                self.log_msg(f"{self.pn(player_id)}使用了{card.name_cn}")
        finally:
            self._active_v2_card = previous_card

    def _uses_atomic_play_effects(self, card: CardInstance) -> bool:
        return bool(self._card_has_v2_event(card.card_def, 'on_play') or self._card_has_script(card.card_def) or card.card_def.effects)

    def _log_card_play_summary(self, declaration: dict, player_id: int,
                               discarded: bool, discard_count: int = 0) -> None:
        """Log a data declared play summary (``events.on_play_summary``)."""
        if not isinstance(declaration, dict):
            return
        template = declaration.get('discarded_log' if discarded else 'plain_log')
        if not isinstance(template, str) or not template:
            return
        self.log_msg(self._format_step_log(
            template,
            player=self.pn(player_id),
            target=self.pn(player_id),
            count=max(1, int(discard_count or 0)),
        ))

    def _card_has_v2_event(self, card_def, event_name: str) -> bool:
        return self._get_v2_event_def(card_def, event_name) is not None

    def _get_v2_event_def(self, card_def, event_name: str):
        events = getattr(card_def, 'v2_events', None)
        if not events or not isinstance(events, dict):
            return None
        event = events.get(event_name)
        if event:
            return event
        if event_name.startswith('on_'):
            return events.get(event_name[3:]) or None
        return None

    def _card_is_self_only(self, card: Optional[CardInstance]) -> bool:
        if card is None:
            return False
        # 操纵现实（事件20）：取消所有"不选择目标"tag 的限制。
        if self.reality_cancel_target_restrictions():
            return False
        flags = set(getattr(card, 'flags', set()) or set())
        card_def = getattr(card, 'card_def', None)
        if card_def is not None:
            flags.update(getattr(card_def, 'flags', []) or [])
        return 'self_only' in flags or 'tag_self_only' in flags

    def _v2_play_requires_choice_target(self, card: Optional[CardInstance]) -> bool:
        if card is None or not getattr(card, 'card_def', None):
            return False
        if card.card_type in ('thorn', 'guard'):
            return False
        if self._card_is_self_only(card):
            return False
        events = getattr(card.card_def, 'v2_events', None) or {}
        event_def = events.get('on_play')
        return bool(event_target_references(event_def, stop_after_first=True))

    def _root_equipment_events_use_effect_target(self, card: Optional[CardInstance]) -> bool:
        if card is None or not getattr(card, 'card_def', None):
            return False
        events = getattr(card.card_def, 'v2_events', None) or {}
        for event_name, event_def in events.items():
            name = str(event_name or '')
            if name in ('on_play', 'play'):
                continue
            # Manual trigger cards choose their target when triggered, not when equipped.
            if 'trigger' in name:
                continue
            if not (
                'equip' in name
                or 'turn_start' in name
                or 'turn_end' in name
                or 'damage' in name
                or 'destroy' in name
            ):
                continue
            if event_target_references(event_def, stop_after_first=True):
                return True
        return False

    def _root_play_requires_owner_target(self, card: Optional[CardInstance]) -> bool:
        if card is None or getattr(card, 'card_type', '') != 'root':
            return False
        if self._card_is_self_only(card):
            return False
        if self._root_equipment_events_use_effect_target(card):
            return True
        # Round 6a: the data carries the declaration now.  Root cards whose
        # play attaches them to a chosen player but whose event tree never uses
        # a target selector declare ``owner_target`` in their ``flags``; the
        # packs own that list, the engine only reads the flag.
        return 'owner_target' in self._effective_card_flags(card)

    def _default_enemy_target_for_event(self, player_id: int) -> int:
        if hasattr(self, 'get_enemies'):
            try:
                enemies = list(self.get_enemies(player_id))
            except Exception:
                enemies = []
        else:
            enemies = [1 - player_id] if len(self.players) == 2 else []
        for target_id in enemies:
            if self._target_can_be_selected(player_id, target_id, allow_self=False):
                return target_id
        return -1

    def _infer_v2_event_target(self, player_id: int, card: CardInstance, event_name: str,
                               choice: Optional[dict], extra_context: Optional[dict]) -> int:
        if event_name != 'on_play':
            return -1
        events = getattr(card.card_def, 'v2_events', None) or {}
        event_def = events.get(event_name)
        targets = event_target_references(event_def)
        if not targets:
            return -1
        if self._card_is_self_only(card) and card.card_type != 'thorn':
            return player_id
        if card.card_type == 'guard':
            return player_id
        if isinstance(choice, dict):
            selected = self._selected_choice_target(-1)
            if 0 <= selected < len(self.players):
                return selected
            for key in ('target_player', 'target_player_id', 'target_id'):
                if key in choice:
                    try:
                        selected = int(choice.get(key))
                    except Exception:
                        selected = -1
                    if 0 <= selected < len(self.players):
                        return selected
        if targets == CHOSEN_EVENT_TARGET and card.card_type not in ('thorn', 'guard'):
            return -1
        selected = self._default_enemy_target_for_event(player_id)
        if selected >= 0:
            return selected
        return -1

    def _run_v2_card_event(self, player_id: int, card: CardInstance, event_name: str,
                           choice: Optional[dict] = None, extra_context: Optional[dict] = None,
                           event_def_override=None):
        event_def = (
            event_def_override
            if event_def_override is not None
            else self._get_v2_event_def(card.card_def, event_name)
        )
        extra_context = extra_context if isinstance(extra_context, dict) else {}
        current_eq = self._find_equipment_for_card(player_id, card) if event_name != 'on_play' else None
        target_id = -1
        target_explicit = False
        if isinstance(choice, dict):
            for key in ('target_player', 'target_player_id', 'target_id'):
                if key in choice:
                    try:
                        target_id = int(choice.get(key))
                        target_explicit = True
                        break
                    except Exception:
                        target_id = -1
        if target_id < 0:
            for key in ('target_player', 'target_player_id', 'target_id'):
                if key in extra_context:
                    try:
                        target_id = int(extra_context.get(key))
                        target_explicit = bool(extra_context.get('target_player_explicit', True))
                        break
                    except Exception:
                        target_id = -1
        if target_id < 0 or target_id >= len(self.players):
            inferred_target = self._infer_v2_event_target(player_id, card, event_name, choice, extra_context)
            if 0 <= inferred_target < len(self.players):
                target_id = inferred_target
        if (target_id < 0 or target_id >= len(self.players)) and event_name != 'on_play':
            target_id = player_id
        context_target_id = extra_context.get('target_id', target_id)
        if isinstance(choice, dict):
            for key in ('target_player', 'target_player_id', 'target_id'):
                if key in choice:
                    try:
                        context_target_id = int(choice.get(key))
                        break
                    except Exception:
                        pass
        context = {
            'source_player': player_id,
            'target_player': target_id,
            'source_id': extra_context.get('source_id', player_id),
            'target_id': context_target_id,
            'damage_source': extra_context.get('damage_source', extra_context.get('source_id', player_id)),
            'target_player_explicit': target_explicit,
            'card': card,
            'room': getattr(self, 'room', None),
            'loadout': getattr(self, 'v2_loadout', None),
            'vars': {**dict(extra_context), 'listener_owner_id': player_id},
            'last_damage': int(extra_context.get('last_damage', extra_context.get('damage', extra_context.get('damage_amount', 0))) or 0),
            'damage': int(extra_context.get('damage', extra_context.get('damage_amount', 0)) or 0),
            'damage_amount': int(extra_context.get('damage_amount', extra_context.get('damage', 0)) or 0),
            'event_value': extra_context.get('event_value', extra_context.get('damage_amount', extra_context.get('damage', 0))),
            'current_event': event_name,
            'current_action': {'choice': choice or {}, **extra_context},
        }
        # Response effects such as Mirror need the detached card object itself;
        # an instance id cannot resolve it after the card has left its hand.
        for response_key in ('original_card', 'original_card_instance_id', 'original_card_def_id'):
            if response_key in extra_context:
                context[response_key] = extra_context[response_key]
        # Cross-target equipment events run from the affected player's context,
        # but costs and choices still belong to the equipment owner.
        for equipment_key in (
            'selected_equipment_instance_id', 'selected_equipment_owner_id', TRANSFORMED_EQUIPMENT_CARD_ID,
        ):
            if equipment_key in extra_context:
                context[equipment_key] = extra_context[equipment_key]
        if event_name == 'on_play' and 'wide_strike' in self._effective_card_flags(card):
            wide_targets = self._wide_strike_target_ids(player_id, card)
            context['wide_strike_targets'] = wide_targets
            context['target_players'] = wide_targets
            context['vars']['wide_strike_targets'] = wide_targets
            context['current_action']['wide_strike_targets'] = wide_targets
            if wide_targets:
                context['target_player'] = wide_targets[0]
                context['target_id'] = wide_targets[0]
                context['target_player_explicit'] = False
        if current_eq is not None:
            context['current_equipment'] = current_eq
            context['selected_equipment_instance_id'] = current_eq.card_instance.instance_id
            context['selected_equipment_owner_id'] = player_id
        play_summary = {}
        if event_name == 'on_play':
            from gtn.rules.card_declarations import play_summary_declaration
            play_summary = play_summary_declaration(card)
            if play_summary.get('suppress_detail_logs'):
                context['suppress_detail_logs'] = True
        if isinstance(choice, dict):
            instance_ids = []
            if choice.get('target_instance_id') is not None:
                instance_ids.append(choice.get('target_instance_id'))
            if isinstance(choice.get('target_instance_ids'), list):
                instance_ids.extend(choice.get('target_instance_ids'))
            chosen_cards = []
            seen_ids = set()
            for instance_id in instance_ids:
                try:
                    iid = int(instance_id)
                except Exception:
                    continue
                if iid in seen_ids:
                    continue
                seen_ids.add(iid)
                selected = self._find_card_by_instance_id(iid)
                if selected is not None and self._card_selectable_by_action(selected):
                    chosen_cards.append(selected)
            if chosen_cards:
                context['chosen_card'] = chosen_cards[0]
                context['chosen_cards'] = chosen_cards
        result = run_v2_event(self, context, event_def)
        if isinstance(result, dict) and result.get('needs_v2_ui'):
            self._store_v2_ui_pause(result.get('v2_ui_pause') or {}, card)
        elif event_name == 'on_play' and play_summary:
            chosen_cards = context.get('chosen_cards') if isinstance(context.get('chosen_cards'), list) else []
            self._log_card_play_summary(play_summary, player_id, bool(chosen_cards), len(chosen_cards))
        return result

    def _store_v2_ui_pause(self, pause: dict, card: Optional[CardInstance] = None):
        if not isinstance(pause, dict):
            return
        request_id = str(pause.get('request_id') or '')
        component = pause.get('component') if isinstance(pause.get('component'), dict) else {}
        context = pause.get('context') if isinstance(pause.get('context'), dict) else {}
        target_player = pause.get('target_player', context.get('source_player', 0))
        try:
            target_player = int(target_player)
        except Exception:
            target_player = 0
        if target_player < 0 or target_player >= len(self.players):
            target_player = 0
        self.pending_v2_ui = {
            'request_id': request_id,
            'player_id': target_player,
            'component': component,
            'save_as': str(pause.get('save_as') or 'ui_result'),
            'timeout_ms': int(pause.get('timeout_ms') or 0),
            # Round 85 / 批次 CG：非法回应的处理策略（``close`` 默认 / ``keep`` 保持窗口）。
            'on_invalid': str(pause.get('on_invalid') or 'close'),
            'on_cancel': pause.get('on_cancel', []) if isinstance(pause.get('on_cancel', []), list) else [],
            'remaining_steps': pause.get('remaining_steps', []) if isinstance(pause.get('remaining_steps', []), list) else [],
            'context': context,
            'card': card.to_dict() if card is not None else (
                context.get('card').to_dict() if isinstance(context.get('card'), CardInstance) else None
            ),
            'resume_kind': str(pause.get('resume_kind') or 'v2_steps'),
            'resume_state': copy.deepcopy(pause.get('resume_state')) if isinstance(pause.get('resume_state'), dict) else {},
        }

    def _public_v2_ui(self, for_player: int) -> Optional[dict]:
        pending = getattr(self, 'pending_v2_ui', None)
        if not pending or pending.get('player_id') != for_player:
            return None
        return {
            'request_id': pending.get('request_id'),
            'component': pending.get('component'),
            'card': pending.get('card'),
            'timeout_ms': pending.get('timeout_ms', 0),
        }

    def handle_v2_ui_response(self, player_id: int, request_id: str, response: Optional[dict]) -> dict:
        pending = getattr(self, 'pending_v2_ui', None)
        if not pending:
            return {'success': False, 'error': 'No pending v2 UI request'}
        if pending.get('player_id') != player_id or str(pending.get('request_id')) != str(request_id):
            return {'success': False, 'error': 'Invalid v2 UI response'}
        context = pending.get('context') if isinstance(pending.get('context'), dict) else {}
        component = pending.get('component') if isinstance(pending.get('component'), dict) else {}
        try:
            clean = validate_v2_ui_response(self, context, component, response or {})
        except Exception as exc:
            # Round 85 / 批次 CG：**回应校验**失败（越界 / 必填 / 文本格式）。
            # 默认沿用旧行为（关窗口、记一条模组错误、按流程继续）；
            # 卡级 ``on_invalid:"keep"`` 时保持窗口开着让玩家改——上层看到
            # ``keep_window`` 会把同一个窗口重新推给客户端（并重排超时）。
            # 只有"校验通过、但后续步骤执行炸了"才永远清 pending（那才是真流程错误）。
            if str(pending.get('on_invalid') or 'close') == 'keep':
                return {'success': False, 'error': str(exc), 'keep_window': True}
            self.pending_v2_ui = None
            self._log_mod_runtime_error('request_ui', exc, player_id, None)
            return self._finish_v2_response({'success': False, 'error': str(exc)}, check_game_over=False)
        try:
            self.pending_v2_ui = None
            button = clean.get('button')
            button_role = self._v2_button_role(component, button)
            if pending.get('resume_kind') == 'formal_logic':
                from gtn.rules.formal_logic_runtime import resume_formal_logic_actions
                result = resume_formal_logic_actions(
                    self,
                    pending.get('resume_state') or {},
                    clean,
                    cancelled=button_role == 'cancel',
                )
                return self._finish_v2_response(result if isinstance(result, dict) else {'success': True})
            if pending.get('resume_kind') == 'void_dlc':
                from gtn.rules.pending_card_effects import resume_void_dlc_actions
                result = resume_void_dlc_actions(
                    self,
                    pending.get('resume_state') or {},
                    clean,
                    cancelled=button_role == 'cancel',
                )
                return self._finish_v2_response(result if isinstance(result, dict) else {'success': True})
            if button_role == 'cancel':
                cancel_steps = pending.get('on_cancel', []) if isinstance(pending.get('on_cancel', []), list) else []
                if cancel_steps:
                    result = run_v2_steps(self, context, cancel_steps)
                    if isinstance(result, dict) and result.get('needs_v2_ui'):
                        self._store_v2_ui_pause(result.get('v2_ui_pause') or {})
                        return {'success': True, 'needs_v2_ui': True}
                return self._finish_v2_response({'success': True, 'cancelled': True}, check_game_over=False)
            context.setdefault('vars', {})[pending.get('save_as') or 'ui_result'] = clean.get('values', {})
            context['current_action'] = {
                **(context.get('current_action') if isinstance(context.get('current_action'), dict) else {}),
                'v2_ui': clean,
            }
            # 设计 2026-09-29：resume 续跑同样挂 _active_effect_context（与
            # _run_v2_card_event 同口径），续跑步骤里落回引擎原子的条件才能
            # 读到事件上下文（伤害字段、current_equipment 等）。
            prev_effect_context = getattr(self, '_active_effect_context', None)
            self._active_effect_context = context
            try:
                result = run_v2_steps(self, context, pending.get('remaining_steps') or [])
            finally:
                self._active_effect_context = prev_effect_context
            if isinstance(result, dict) and result.get('needs_v2_ui'):
                self._store_v2_ui_pause(result.get('v2_ui_pause') or {})
                return {'success': True, 'needs_v2_ui': True}
            return self._finish_v2_response({'success': True})
        except Exception as exc:
            self.pending_v2_ui = None
            self._log_mod_runtime_error('request_ui', exc, player_id, None)
            return self._finish_v2_response({'success': False, 'error': str(exc)}, check_game_over=False)

    def _v2_button_role(self, component: dict, button_id: str) -> str:
        for button in component.get('buttons', []) if isinstance(component.get('buttons'), list) else []:
            if isinstance(button, dict) and str(button.get('id')) == str(button_id):
                return str(button.get('role') or ('cancel' if button_id == 'cancel' else 'confirm'))
        return 'cancel' if button_id == 'cancel' else 'confirm'

    def _finish_v2_response(self, result: dict, *, check_game_over: bool = True) -> dict:
        resume_deferred_attack_hits(self)
        if check_game_over:
            self._check_game_over()
        if getattr(self, 'pending_v2_ui', None):
            result['needs_v2_ui'] = True
        return result

    def _card_log_marker(self, card: CardInstance) -> str:
        try:
            payload = card.to_dict()
            payload.pop('instance_id', None)
            hidden_log_flags = {
                'ocean_no_auto',
                SPIKEBALL_BOOSTED_FLAG,
                SPIKEBALL_ADDED_PRECISION_FLAG,
                SPIKEBALL_ADDED_WIDE_STRIKE_FLAG,
                'multi_petal_fission',
            }
            payload['instance_flags'] = [
                flag for flag in (payload.get('instance_flags') or [])
                if normalize_card_flag(flag) not in hidden_log_flags
            ]
            raw = json.dumps(payload, ensure_ascii=False, separators=(',', ':')).encode('utf-8')
            encoded = base64.urlsafe_b64encode(raw).decode('ascii').rstrip('=')
            return f'\u2063CARD:{encoded}\u2063'
        except Exception:
            return ''

    def _log_card_play(self, player_id: int, card: CardInstance):
        self.log_msg(f"{self.pn(player_id)}使用了{card.name_cn}{self._card_log_marker(card)}")

    def _log_equipment_trigger(self, player_id: int, eq: EquipmentInstance):
        card = getattr(eq, 'card_instance', None)
        if card is None:
            return
        self.log_msg(f"{self.pn(player_id)}触发{card.name_cn}{self._card_log_marker(card)}")

    def _effective_card_flags(self, target_card: Optional[CardInstance]) -> Set[str]:
        if target_card is None:
            return set()
        flags = normalize_card_flags(getattr(target_card.card_def, 'flags', set()) or set())
        flags.update(normalize_card_flags(getattr(target_card, 'instance_flags', set()) or set()))
        setup_modifiers = set(getattr(target_card, 'setup_modifiers', set()) or set())
        if 'desert_citron_precision_play' in setup_modifiers:
            flags.add('precision')
        if 'desert_citron_stealth_play' in setup_modifiers:
            flags.add('stealth')
        flags.difference_update(normalize_card_flags(getattr(target_card, 'disabled_flags', set()) or set()))
        if getattr(self, '_ordered_all_exile', False):
            flags.add('exile')
        return flags

    @staticmethod
    def _actual_card_elixir_cost(card: Optional[CardInstance]) -> int:
        if card is None:
            return 0
        paid = getattr(card, '_paid_e_this_play', None)
        if paid is not None:
            return max(0, int(paid or 0))
        return max(0, int(getattr(card, 'cost_e', 0) or 0))

    def _card_blocks_response(self, card: Optional[CardInstance]) -> bool:
        return 'stealth' in self._effective_card_flags(card)

    def _prepare_desert_citron_play_flags(self, player_id: int, card: Optional[CardInstance]) -> None:
        if card is None:
            return
        card.setup_modifiers.discard('desert_citron_precision_play')
        card.setup_modifiers.discard('desert_citron_stealth_play')
        if getattr(card, 'card_type', '') != 'thorn':
            return
        citrons = [
            eq for _, eq in self._iter_equipment_targeting_player(player_id)
            if self._card_has_flag(getattr(eq, 'card_instance', None), 'citron_play_prepare')
        ]
        for _ in citrons:
            flags = self._effective_card_flags(card)
            if 'precision' in flags:
                card.setup_modifiers.add('desert_citron_stealth_play')
            else:
                card.setup_modifiers.add('desert_citron_precision_play')

    def _random_nonrepeating_attack_targets(
            self,
            player_id: int,
            count: int,
            previous_target: Optional[int] = None,
            allow_self: bool = True,
            exclude_previous: bool = True) -> List[int]:
        """Pre-draw a bounce sequence (Round 44: the ``bounce`` selector pool).

        ``allow_self`` / ``exclude_previous`` come from the selector declaration;
        the defaults keep the historical pool (every selectable player, never the
        one hit by the previous segment) for the declared-secondary-key path.
        """
        targets: List[int] = []
        try:
            previous = int(previous_target) if previous_target is not None else -1
        except (TypeError, ValueError):
            previous = -1
        for _ in range(max(0, int(count or 0))):
            candidates = [
                target_id for target_id in range(len(self.players))
                if (not exclude_previous or target_id != previous)
                and self._target_can_be_selected(player_id, target_id, allow_self=allow_self)
            ]
            if not candidates:
                break
            from gtn.rules.declared_card_effects import forced_random_target
            previous = forced_random_target(self, player_id, candidates)
            targets.append(previous)
        return targets

    # Round 44 / batch AH: the choice keys a card may declare (``secondary_target_key``)
    # so responses and precognition see the pre-drawn bounce sequence.
    DECLARED_SECONDARY_KEYS = ('_desert_marble_targets', '_arctic_ricochet_targets')

    def _prepare_declared_secondary_targets(self, player_id: int, card: Optional[CardInstance],
                                            choice: Optional[dict]) -> Optional[dict]:
        """Pre-draw the sequence of the card's declared secondary target key.

        The count and the pool come from the card's ``bounce`` selector
        declaration; the choice keys keep their historical shape, so responses
        and precognition see the identical target set.
        """
        declared_key = self._declared_secondary_target_key(card)
        if declared_key not in self.DECLARED_SECONDARY_KEYS:
            return choice
        params = self._bounce_params_for_card(card)
        updated = dict(choice or {})
        if not isinstance(updated.get(declared_key), list):
            primary_target = self._choice_target_from_choice(updated, -1)
            updated[declared_key] = self._random_nonrepeating_attack_targets(
                player_id,
                self._bounce_prepare_count(player_id, card, params),
                primary_target,
            )
        card._desert_marble_bounce_cursor = 0
        card._desert_marble_previous_target = self._choice_target_from_choice(updated, -1)
        updated = self._prepare_bounce_targets(player_id, card, updated)
        if not isinstance(updated.get(declared_key), list):
            updated[declared_key] = list(updated.get('_bounce_targets') or [])
        return updated

    # Historical name (``desert_cards_addition:marble`` was the first card to
    # declare a secondary target key); kept because callers patch it by name.
    _prepare_desert_marble_targets = _prepare_declared_secondary_targets

    def _arctic_ricochet_repeat_count(self, player_id: int, card: Optional[CardInstance]) -> int:
        params = self._bounce_params_for_card(card)
        if not params:
            return 0
        spec = self._bounce_selector_spec(params)
        if spec['count_from'] == 'positive_hits':
            return 1
        return max(0, self._eval_int(player_id, spec['count'], card, 0))

    def _prepare_arctic_ricochet_targets(
            self,
            player_id: int,
            card: Optional[CardInstance],
            choice: Optional[dict]) -> Optional[dict]:
        params = self._bounce_params_for_card(card)
        if not params:
            return choice
        updated = self._prepare_bounce_targets(player_id, card, choice)
        if not isinstance(updated.get('_arctic_ricochet_targets'), list):
            updated['_arctic_ricochet_targets'] = list(updated.get('_bounce_targets') or [])
        return updated

    def _bounce_params_for_card(self, card: Optional[CardInstance]) -> Optional[dict]:
        """The ``bounce`` target selector this card's play declares, if any.

        Round 44 / batch AH: the bounce chain stopped being a dedicated atom
        (``ricochet_attack``).  The declaration now lives in the ``target`` of the
        step that deals the damage -- ``{"selector": "bounce", ...}`` -- while the
        pre-draw still happens at play time (:meth:`_prepare_bounce_targets`), so
        the target set responses and precognition see is byte-identical.
        """
        if card is None:
            return None
        for effect in self._v2_play_steps_for_card(card):
            params = self._effect_params(effect)
            if not isinstance(params, dict):
                continue
            selector = params.get('target')
            if not self._is_bounce_selector(selector):
                continue
            if selector.get('prepare_at_play', True) is False:
                # Declared, but this play must not pre-draw the sequence.
                continue
            declared = dict(selector)
            if declared.get('hits') is None and params.get('hits') is not None:
                # ``count_from:"positive_hits"`` sizes the pre-draw off the main
                # hit count of the very same step.
                declared['hits'] = params.get('hits')
            return declared
        return None

    def _bounce_selector_spec(self, selector) -> dict:
        """Normalise a ``bounce`` selector declaration (defaults live here)."""
        selector = selector if isinstance(selector, dict) else {}
        count_from = str(selector.get('count_from') or '').strip().lower()
        if not count_from and selector.get('bounces_from_positive_hits'):
            count_from = 'positive_hits'
        return {
            'source': selector.get('source', selector.get('target', 'target')),
            # ``count`` is the number of bounce segments; ``bounces`` / ``repeats``
            # are the names the ricochet atom used for the same value.
            'count': selector.get('count', selector.get('bounces', selector.get('repeats', 0))),
            'count_from': count_from,
            'allow_self': bool(selector.get('allow_self', False)),
            'exclude_previous': bool(selector.get('exclude_previous', True)),
            'scale_bounces_by_fission': bool(selector.get('scale_bounces_by_fission', True)),
            'hits': selector.get('hits'),
        }

    def _bounce_prepare_count(self, player_id: int, card: Optional[CardInstance], params: dict) -> int:
        """How many bounce targets to draw in advance for this play."""
        if card is None or not isinstance(params, dict):
            return 0
        spec = self._bounce_selector_spec(params)
        layers = clamp_card_layer(getattr(card, 'fission_level', 1))
        if spec['count_from'] == 'positive_hits':
            base_hits = 1 if spec['hits'] is None else spec['hits']
            count = layers * self._card_total_hits(
                card,
                max(1, self._eval_int(player_id, base_hits, card, 1)),
            )
        else:
            bounces = max(0, self._eval_int(player_id, spec['count'], card, 0))
            count = bounces * (layers if spec['scale_bounces_by_fission'] else 1)
        return max(0, int(count))

    def _prepare_bounce_targets(self, player_id: int, card: Optional[CardInstance],
                                choice: Optional[dict]) -> Optional[dict]:
        """Pre-draw the non-repeating bounce target sequence of this play."""
        params = self._bounce_params_for_card(card)
        if not params:
            return choice
        spec = self._bounce_selector_spec(params)
        updated = dict(choice or {})
        if not isinstance(updated.get('_bounce_targets'), list):
            prepared = None
            for legacy_key in ('_desert_marble_targets', '_arctic_ricochet_targets'):
                candidate = updated.get(legacy_key)
                if isinstance(candidate, list) and candidate:
                    # A picker (or older code) already chose the sequence.
                    prepared = list(candidate)
                    break
            if prepared is None:
                primary_target = self._choice_target_from_choice(updated, -1)
                prepared = self._random_nonrepeating_attack_targets(
                    player_id,
                    self._bounce_prepare_count(player_id, card, params),
                    primary_target,
                    allow_self=spec['allow_self'],
                    exclude_previous=spec['exclude_previous'],
                )
            updated['_bounce_targets'] = prepared
        card._bounce_cursor = 0
        card._bounce_previous_target = self._choice_target_from_choice(updated, -1)
        return updated

    def _resolve_bounce_sequence(self, player_id: int, selector) -> List[int]:
        """``[primary] + pre-drawn bounce sequence`` for per-target atoms.

        ``deal_damage`` has its own per-segment path (:meth:`_deal_bounce_chain`);
        heal / status_op / ... reuse the same selector and apply to every player
        the play bounces onto.  ``count_from:"positive_hits"`` uses the landed
        segments of the primary damage, falling back to the whole pre-drawn
        sequence when no damage information is available yet.
        """
        spec = self._bounce_selector_spec(selector)
        source = 'target' if self._is_bounce_selector(spec['source']) else spec['source']
        primary = self._resolve_target(player_id, source)
        if not self._valid_player_id(primary):
            return []
        context = getattr(self, '_active_effect_context', None)
        card = context.get('card') if isinstance(context, dict) else None
        prepared = self._bounce_target_ids(card, getattr(self, '_active_choice', None))
        if spec['count_from'] == 'positive_hits':
            try:
                count = int((getattr(self, '_last_positive_damage_hits', []) or [])[primary] or 0)
            except (IndexError, TypeError, ValueError):
                count = len(prepared)
        else:
            count = max(0, self._eval_int(player_id, spec['count'], card, 0))
        return [primary] + list(prepared[:max(0, count)])

    def _prepare_desert_play_state(self, player_id: int, card: Optional[CardInstance],
                                   choice: Optional[dict]) -> Optional[dict]:
        self._prepare_desert_citron_play_flags(player_id, card)
        choice = self._prepare_desert_marble_targets(player_id, card, choice)
        return self._prepare_arctic_ricochet_targets(player_id, card, choice)

    def _desert_marble_target_ids(self, card: Optional[CardInstance],
                                  choice: Optional[dict]) -> List[int]:
        if self._declared_secondary_target_key(card) != '_desert_marble_targets' or not isinstance(choice, dict):
            return []
        result = []
        for raw_target_id in choice.get('_desert_marble_targets', []):
            try:
                target_id = int(raw_target_id)
            except Exception:
                continue
            if 0 <= target_id < len(self.players) and target_id not in result:
                result.append(target_id)
        return result

    def _declared_secondary_target_key(self, card: Optional[CardInstance]) -> str:
        """The choice key this card's declared bounce op stores its secondary
        target list under (data: ``secondary_target_key``).

        Round 6a: the response pipeline used to recognise "this is the Marble"
        by card id; the play op now names the key it owns (a card that declares
        no key simply owns none).
        """
        params = self._bounce_params_for_card(card)
        if not params:
            return ''
        return str(params.get('secondary_target_key') or '')

    def _arctic_ricochet_target_ids(self, card: Optional[CardInstance],
                                    choice: Optional[dict]) -> List[int]:
        if self._arctic_ricochet_repeat_count(0, card) <= 0 or not isinstance(choice, dict):
            return []
        result = []
        for raw_target_id in choice.get('_arctic_ricochet_targets', []):
            try:
                target_id = int(raw_target_id)
            except (TypeError, ValueError):
                continue
            if 0 <= target_id < len(self.players) and target_id not in result:
                result.append(target_id)
        return result

    def _secondary_attack_target_ids(self, card: Optional[CardInstance],
                                     choice: Optional[dict]) -> List[int]:
        result: List[int] = []
        for target_id in [
            *self._desert_marble_target_ids(card, choice),
            *self._arctic_ricochet_target_ids(card, choice),
            *self._bounce_target_ids(card, choice),
        ]:
            if target_id not in result:
                result.append(target_id)
        return result

    def _bounce_target_ids(self, card: Optional[CardInstance],
                           choice: Optional[dict]) -> List[int]:
        """Prepared bounce targets of this play's ``bounce`` selector.

        The keys are read in the historical order, so a picker (or an older
        client) that filled the declared secondary key still works.
        """
        if not self._bounce_params_for_card(card) or not isinstance(choice, dict):
            return []
        raw_targets = None
        for key in ('_bounce_targets', '_arctic_ricochet_targets', '_desert_marble_targets'):
            candidate = choice.get(key)
            if isinstance(candidate, list) and candidate:
                raw_targets = candidate
                break
        if raw_targets is None:
            return []
        result: List[int] = []
        for raw_target_id in raw_targets:
            try:
                target_id = int(raw_target_id)
            except (TypeError, ValueError):
                continue
            if 0 <= target_id < len(self.players) and target_id not in result:
                result.append(target_id)
        return result

    def _wide_strike_target_ids(self, player_id: int, card: Optional[CardInstance]) -> List[int]:
        snapshot = getattr(self, '_card_resolution_target_snapshot', None)
        if (
            isinstance(snapshot, dict)
            and int(getattr(self, '_card_resolution_depth', 0) or 0) > 0
            and snapshot.get('player_id') == player_id
            and snapshot.get('card_instance_id') == getattr(card, 'instance_id', None)
            and isinstance(snapshot.get('wide_targets'), list)
        ):
            return [
                int(target_id) for target_id in snapshot['wide_targets']
                if isinstance(target_id, int) and 0 <= target_id < len(self.players)
            ]
        flags = self._effective_card_flags(card)
        allow_self = 'self_target' in flags
        targets: List[int] = []
        for tid in range(len(getattr(self, 'players', []) or [])):
            if tid == player_id and not allow_self:
                continue
            if self._target_can_be_selected(player_id, tid, allow_self=allow_self):
                targets.append(tid)
        return targets

    def _event_relation_matches(self, listener_owner: int, actor_id: int, relation: str) -> bool:
        relation = str(relation or 'any')
        if relation in ('any', 'all', 'both'):
            return 0 <= actor_id < len(self.players)
        if relation in ('self', 'owner'):
            return actor_id == listener_owner
        if relation in ('teammate', 'ally'):
            return self._same_timer_side(listener_owner, actor_id) and actor_id != listener_owner
        if relation in ('friendly', 'same_side'):
            return self._same_timer_side(listener_owner, actor_id)
        if relation == 'enemy':
            return self._opposite_timer_side(listener_owner, actor_id)
        return False

    def _event_wrapper_matches(self, owner_id: int, event_name: str, params: dict,
                               extra_context: Optional[dict]) -> bool:
        context = extra_context or {}
        relation = str(params.get('relation', 'any') or 'any')
        actor_id = int(context.get('source_id', owner_id))
        if event_name == 'equipment_destroyed':
            actor_id = int(context.get('target_id', actor_id))
        if event_name == 'player_stat_changed':
            actor_id = int(context.get('target_id', actor_id))
        if not self._event_relation_matches(owner_id, actor_id, relation):
            return False
        if event_name == 'card_used':
            expected_type = str(params.get('card_type', 'any') or 'any')
            actual_type = str(context.get('event_card_type', '') or '')
            if expected_type != 'any' and actual_type != expected_type:
                return False
        if event_name == 'resource_spent':
            expected_resource = str(params.get('resource', 'elixir') or 'elixir')
            actual_resource = str(context.get('resource', '') or '')
            if expected_resource != actual_resource:
                return False
            threshold = max(1, self._eval_int(owner_id, params.get('amount', 1), None, 1))
            if int(context.get('amount', 0) or 0) < threshold:
                return False
        if event_name == 'player_stat_changed':
            expected_prop = str(params.get('property', 'health') or 'health')
            actual_prop = str(context.get('property', '') or '')
            if expected_prop != actual_prop:
                return False
            expected_dir = str(params.get('direction', 'change') or 'change')
            actual_dir = str(context.get('direction', 'change') or 'change')
            if expected_dir != 'change' and expected_dir != actual_dir:
                return False
        return True

    def _resource_event_repeat_count(self, owner_id: int, params: dict, extra_context: Optional[dict]) -> int:
        if not extra_context:
            return 1
        amount = int(extra_context.get('amount', 0) or 0)
        threshold = max(1, self._eval_int(owner_id, params.get('amount', 1), None, 1))
        return max(1, amount // threshold)

    # Round 67 / 批次 BE：卡级事件 → 包级事件钩子镜像（四个调用点见
    # ``_dispatch_card_event`` 收尾）。卡数据的 ``events`` 与包级 ``event_hooks``
    # 是两套名字空间：这 4 个名字以前只登记进 ``VALID_EVENT_HOOKS``、引擎从不按
    # 包级钩子派发（写出来静默无效），现在在**所有卡级事件的唯一派发口**镜像一次。
    def _run_card_event_package_hook(self, hook_name: str, event_card, source_id: int,
                                     target_id, extra_context: Optional[dict] = None) -> None:
        """把有汇聚点的卡级事件镜像成同名包级事件钩子（Round 67 / 批次 BE）。

        钩子步骤自己再引发同类事件时用深度上限兜住，避免无限递归。"""
        if not getattr(self, 'v2_event_hooks', None):
            return
        depth = int(getattr(self, '_card_event_hook_depth', 0))
        if depth >= 3:
            return
        self._card_event_hook_depth = depth + 1
        try:
            payload = dict(extra_context or {})
            self._run_v2_event_hooks(
                hook_name,
                {
                    'source_player': source_id,
                    'target_player': source_id if target_id is None else target_id,
                    'card': event_card,
                    'vars': payload,
                    'current_action': payload,
                },
                None,
            )
        finally:
            self._card_event_hook_depth = depth

    def _dispatch_card_event(self, event_name: str, source_id: int, event_card: Optional[CardInstance] = None,
                             target_id: Optional[int] = None, equipment: Optional[EquipmentInstance] = None,
                             equipment_owner_id: Optional[int] = None, choice: Optional[dict] = None,
                             extra_context: Optional[dict] = None):
        dispatch_card_event(
            self, event_name, source_id, event_card, target_id, equipment, equipment_owner_id, choice, extra_context,
        )

    def _has_fatal_prevention(self, player_id: int) -> bool:
        if not (0 <= player_id < len(self.players)):
            return False
        ps = self.players[player_id]
        if ps.invincible or (ps.bandage_active and not self._is_status_immune(player_id)):
            return True
        for card in list(ps.hand):
            for effect in getattr(card.card_def, 'effects', []) or []:
                if not isinstance(effect, dict):
                    continue
                effect_params = effect.get('params', {}) or {}
                if self._fatal_declaration_kind(effect.get('type'), effect_params) == self.FATAL_EXILE:
                    return True
        return False

    TRACKED_PLAYER_STATS = stat_events.TRACKED_PLAYER_STATS

    def _snapshot_player_stats(self):
        return stat_events.snapshot_player_stats(self)

    def _dispatch_player_stat_changes(self, before, source_id: int, source_card: Optional[CardInstance] = None):
        stat_events.dispatch_player_stat_changes(self, before, source_id, source_card)

    def _declared_aura_elixir_bonus(self, equipment, owner_id: int) -> int:
        """Round 32 / 批次 AA：``aura_enemy_elixir_recovery`` 声明的合计数值。

        旧声明写法是 ``{"type":"aura_enemy_elixir_recovery","params":{"amount":N}}``；
        新写法是 ``{"op":"resource_op","mode":"aura_recovery","amount":N}``。
        两种都读、逐条累加（旧实现就是累加），未声明时是 ``0``。
        """

        card_def = getattr(equipment, 'card_def', None)
        card_instance = getattr(equipment, 'card_instance', None)
        total = 0
        for effect in getattr(card_def, 'effects', None) or []:
            if not isinstance(effect, dict):
                continue
            params = effect.get('params') if isinstance(effect.get('params'), dict) else {}
            eff_type = effect.get('type')
            if eff_type == 'aura_enemy_elixir_recovery':
                total += self._eval_int(owner_id, params.get('amount', 0), card_instance)
            elif eff_type == 'resource_op' and str(params.get('mode') or '').strip().lower() in (
                'aura', 'aura_recovery', 'aura_enemy_elixir_recovery',
            ):
                total += self._eval_int(
                    owner_id, params.get('amount', params.get('delta', 0)), card_instance,
                )
        return total

    def _spend_resource(self, player_id: int, resource: str, amount: int, source_card: Optional[CardInstance] = None) -> int:
        return stat_events.spend_resource(self, player_id, resource, amount, source_card)

    def _event_requirement_matches(self, requirement, context: dict) -> bool:
        """Evaluate a data declared event filter (``events.<hook>.require``).

        The block lists context fields that must match before the hook runs, for
        example ``{"damage_kind": "attack", "damage_type": "physical",
        "min_damage": 1}``.  Cards own their trigger conditions instead of the
        engine listing their names.
        """
        if not isinstance(requirement, dict) or not requirement:
            return True
        context = context if isinstance(context, dict) else {}
        for key, expected in requirement.items():
            if key == 'min_damage':
                actual_damage = int(context.get('damage_amount', context.get('damage', 0)) or 0)
                try:
                    if actual_damage < int(expected):
                        return False
                except (TypeError, ValueError):
                    return False
                continue
            actual = context.get(key)
            if isinstance(expected, (list, tuple, set)):
                if actual not in expected:
                    return False
            elif str(actual if actual is not None else '') != str(expected):
                return False
        return True

    def _run_card_event(self, owner_id: int, card: CardInstance, event_name: str,
                        choice: Optional[dict] = None, extra_context: Optional[dict] = None) -> bool:
        equipped = self._find_equipment_for_card(owner_id, card)
        if equipped is not None and not self._equipment_runtime_active(equipped):
            return False
        v2_event_name = f'on_{event_name}'
        event_def = self._get_v2_event_def(card.card_def, v2_event_name)
        if isinstance(event_def, dict) and event_def.get('require'):
            if not self._event_requirement_matches(event_def.get('require'), extra_context or {}):
                return False
        if event_def:
            if not self._claim_turn_boundary_card_event(owner_id, card, event_name, extra_context):
                return True
            self._run_v2_card_event(owner_id, card, v2_event_name, choice, extra_context)
            return True
        if self._has_script_entry(card.card_def, event_name):
            effects = self._get_script_effects(card.card_def, event_name)
            if not effects:
                return False
            if not self._claim_turn_boundary_card_event(owner_id, card, event_name, extra_context):
                return True
            self._run_effect_list(
                owner_id,
                card,
                effects,
                choice,
                {'event': event_name, **(extra_context or {})},
            )
            return True
        event_type = f'on_{event_name}'
        matching_effects = []
        for effect in card.card_def.effects or []:
            if not isinstance(effect, dict) or effect.get('type') != event_type:
                continue
            params = effect.get('params', {}) or {}
            if self._event_wrapper_matches(owner_id, event_name, params, extra_context):
                matching_effects.append((effect, params))
        if not matching_effects:
            return False
        if not self._claim_turn_boundary_card_event(owner_id, card, event_name, extra_context):
            return True
        ran = False
        for effect, params in matching_effects:
            if event_type == 'on_equipment_trigger' and params.get('destroy_self'):
                eq = self._find_equipment_for_card(owner_id, card)
                if eq is not None and not self._destroy_equipment(owner_id, eq):
                    ran = True
                    continue
            repeat_count = self._resource_event_repeat_count(owner_id, params, extra_context) if event_name == 'resource_spent' else 1
            for repeat_index in range(repeat_count):
                self._run_effect_list(
                    owner_id,
                    card,
                    params.get('effects', []),
                    choice,
                    {'event': event_name, 'repeat_index': repeat_index + 1, **(extra_context or {}), 'listener_owner_id': owner_id},
                )
            ran = True
        return ran

    _run_zone_owner_turn_start_events = run_zone_owner_turn_start_events
    _run_hand_owner_turn_end_events = run_hand_owner_turn_end_events

    def _equipment_turn_start_key(self, eq) -> int:
        return int(getattr(getattr(eq, 'card_instance', None), 'instance_id', id(eq)) or id(eq))

    def _effect_tree_contains_heal(self, value, depth: int = 0) -> bool:
        if depth > 16:
            return False
        if isinstance(value, dict):
            op = str(value.get('op') or value.get('type') or '').strip()
            if op == 'heal':
                return True
            return any(self._effect_tree_contains_heal(v, depth + 1) for v in value.values())
        if isinstance(value, (list, tuple)):
            return any(self._effect_tree_contains_heal(item, depth + 1) for item in value)
        return False

    def _owner_turn_start_equipment_heals(self, eq) -> bool:
        if eq is None:
            return False
        card_def = getattr(eq, 'card_def', None)
        if card_def is None:
            return False
        events = getattr(card_def, 'v2_events', None)
        if isinstance(events, dict) and self._effect_tree_contains_heal(events.get('on_owner_turn_start')):
            return True
        for effect in getattr(card_def, 'effects', []) or []:
            if isinstance(effect, dict) and effect.get('type') == 'on_owner_turn_start':
                if self._effect_tree_contains_heal(effect):
                    return True
        if self._has_script_entry(card_def, 'owner_turn_start'):
            return self._effect_tree_contains_heal(self._get_script_effects(card_def, 'owner_turn_start'))
        return False

    _iter_equipment_targeting_player = equipment_placement.iter_equipment_targeting_player

    def _decay_poison_after_turn_start(self, player_id: int):
        if not (0 <= player_id < len(self.players)):
            return
        ps = self.players[player_id]
        if ps.poison <= 0:
            return
        if getattr(ps, 'stagnation', 0) > 0 and not self._is_status_immune(player_id):
            self.log_msg(f"{self.pn(player_id)}的滞留使中毒未减半")
            return
        ps.poison = ps.poison // 2
        if ps.poison > 0:
            self.log_msg(f"{self.pn(player_id)}中毒减半为{ps.poison}层")

    def _apply_toxic_poison_after_poison_settlement(self, player_id: int):
        if not (0 <= player_id < len(self.players)) or self._is_status_immune(player_id):
            return
        from gtn.rules.status_projection import effective_toxic_poison
        amount = effective_toxic_poison(self, player_id)
        if amount <= 0:
            return
        ps = self.players[player_id]
        ps.poison += amount
        self._normalize_status_value(ps, 'poison')
        self.log_msg(f"{self.pn(player_id)}的剧毒施加{amount}层中毒")

    def _decay_end_turn_layer_statuses(self, player_id: int):
        if not (0 <= player_id < len(self.players)):
            return
        ps = self.players[player_id]
        for attr, label in (('stagnation', '滞留'),):
            value = int(getattr(ps, attr, 0) or 0)
            if value <= 0:
                continue
            value = max(0, value - 1)
            setattr(ps, attr, value)
            if value == 0:
                self.log_msg(f"{self.pn(player_id)}的{label}效果消失")

    def _player_choices_are_uncancellable(self, player_id: int) -> bool:
        """Blindness makes every card choice of that player impossible to cancel."""
        if not (0 <= player_id < len(self.players)):
            return False
        if self._is_status_immune(player_id):
            return False
        try:
            blind = max(0, int(getattr(self.players[player_id], 'blind', 0) or 0))
        except (TypeError, ValueError):
            blind = 0
        return blind > 0

    def _decay_ocean_card_charge_turn_end(self, player_id: int):
        if not (0 <= player_id < len(self.players)):
            return
        ps = self.players[player_id]
        reduced = 0
        for card in list(getattr(ps, 'hand', []) or []):
            charge = int(getattr(card, 'charge_value', 0) or 0)
            if charge > 0:
                card.charge_value = max(0, charge - 1)
                reduced += 1
                if card.charge_value <= 0:
                    card.instance_flags.discard('charge')
        if reduced:
            self.log_msg(f"{self.pn(player_id)}的手牌电荷减少")

    def _clear_ocean_card_hand_blind_turn_end(self, player_id: int):
        if not (0 <= player_id < len(self.players)):
            return
        cleared = 0
        for card in list(getattr(self.players[player_id], 'hand', []) or []):
            if int(getattr(card, 'hand_blind_turns', 0) or 0) > 0:
                card.hand_blind_turns = 0
                card.instance_flags.discard('ocean_blinded')
                cleared += 1
        if cleared:
            self.log_msg(f"{self.pn(player_id)}的{cleared}张手牌蒙蔽消失")

    def _clear_turn_start_action_statuses(self, player_id: int):
        if not (0 <= player_id < len(self.players)):
            return
        ps = self.players[player_id]
        immune = self._is_status_immune(player_id)
        cleared = []
        for attr, label in (('blind', '失明'), ('dodge', '闪避')):
            value = int(getattr(ps, attr, 0) or 0)
            if value <= 0:
                continue
            if attr == 'blind' and ps.hand and not immune:
                random.shuffle(ps.hand)
                self.log_msg(f"{self.pn(player_id)}因失明打乱手牌")
            setattr(ps, attr, 0)
            cleared.append(label)
        if cleared:
            self.log_msg(f"{self.pn(player_id)}的{ '、'.join(cleared) }效果清除")

    def _clear_sluggish_after_draw(self, player_id: int):
        if not (0 <= player_id < len(self.players)):
            return
        ps = self.players[player_id]
        if int(getattr(ps, 'sluggish', 0) or 0) <= 0:
            return
        ps.sluggish = 0
        self.log_msg(f"{self.pn(player_id)}的迟缓效果清除")

    def _return_cogwheel_cards_now(self, player_id: int):
        """齿轮收牌例程（Round 41 / 批次 AE-5：开关与排除实例改读玩家变量）。

        开关/排除实例全部来自卡数据写下的 ``custom_vars``：
        ``cogwheel_active``（真值 = 本回合启用这一条例程）与
        ``cogwheel_exclude_instance_id``（本次不回收的实例 id，通常是齿轮自己）。
        收完即把两个变量清空，行为与旧的引擎级 ``_cogwheel_active``
        （一次性开关）逐条一致。
        """
        if not (0 <= player_id < len(self.players)):
            return
        ps = self.players[player_id]
        custom_vars = getattr(ps, 'custom_vars', None)
        if not isinstance(custom_vars, dict):
            return
        if not custom_vars.get('cogwheel_active'):
            return
        try:
            exclude_id = int(custom_vars.get('cogwheel_exclude_instance_id', -1) or -1)
        except (TypeError, ValueError):
            exclude_id = -1
        played_ids = list(getattr(ps, 'cards_played_this_turn_instance_ids', []) or [])
        returned = []
        for instance_id in played_ids:
            try:
                iid = int(instance_id)
            except Exception:
                continue
            if iid == exclude_id:
                continue
            found = None
            source_zone = None
            for zone in (getattr(ps, 'deck', []), getattr(ps, 'discard', [])):
                for c in list(zone):
                    if int(getattr(c, 'instance_id', -1) or -1) == iid:
                        found = c
                        source_zone = zone
                        break
                if found is not None:
                    break
            if found is None:
                continue
            if not self._card_selectable_by_action(found):
                continue
            # 设计 2026-09-29：过滤口径从「非齿轮牌」改为「非共生牌」——已有共生
            # （实例或卡定义）的牌不回收；齿轮家族不再特判（家族标签/同名排除
            # 删除，其他齿轮副本作为普通非共生牌照常回收并获得共生）。
            if 'symbiosis' in self._effective_card_flags(found):
                continue
            if not ps.can_add_to_hand():
                continue
            source_zone.remove(found)
            found.mimic_discount = 0
            found.instance_flags.add('symbiosis')
            ps.add_to_hand(found)
            returned.append(found.name_cn)
        # 一次性开关：收完就清空玩家变量（与旧 ``_cogwheel_active[id] = False`` 等价，
        # 但不会在 ``custom_vars`` 里留下长期残留，A/B 状态摘要因此保持一致）。
        custom_vars.pop('cogwheel_active', None)
        custom_vars.pop('cogwheel_exclude_instance_id', None)
        if returned:
            self.log_msg(f"{self.pn(player_id)}的齿轮效果：{len(returned)}张牌回到手中并获得共生")

    def _effect_tree_contains_action_status(self, value, depth: int = 0) -> bool:
        if depth > 30:
            return False
        action_statuses = {
            'sluggish', '迟缓', 'foresight', '预知', 'blind', '失明',
            'stunned', 'dizzy', 'skip_turn', '眩晕', 'attack_blocked', '禁攻',
            'attack_only', '仅攻击', 'magic_blocked', '魔力封锁',
        }
        if isinstance(value, dict):
            op = str(value.get('op') or value.get('type') or '')
            status = value.get('status') or value.get('name') or value.get('id')
            # Round 44 / batch AH: the web's "arm" step is data now
            # (``player_var_change`` writing ``electric_web_draw_damage`` plus the
            # equipment custom vars), so the driver keys on the mechanic's field
            # instead of the retired op name -- the arming still has to run in the
            # early pass, before the turn-start draw applies the web damage.
            if op == 'player_var_change' and str(value.get('name') or '') == 'electric_web_draw_damage':
                return True
            if op in ('status_add_named', 'set_status_named') and str(status) in action_statuses:
                return True
            return any(self._effect_tree_contains_action_status(v, depth + 1) for v in value.values())
        if isinstance(value, list):
            return any(self._effect_tree_contains_action_status(v, depth + 1) for v in value)
        return False

    def _owner_turn_start_equipment_action_statuses(self, eq) -> bool:
        card_def = getattr(eq, 'card_def', None)
        if card_def is None:
            return False
        events = getattr(card_def, 'v2_events', None)
        if isinstance(events, dict) and self._effect_tree_contains_action_status(events.get('on_owner_turn_start')):
            return True
        for effect in getattr(card_def, 'effects', []) or []:
            if isinstance(effect, dict) and effect.get('type') == 'on_owner_turn_start':
                if self._effect_tree_contains_action_status(effect):
                    return True
        if self._has_script_entry(card_def, 'owner_turn_start'):
            return self._effect_tree_contains_action_status(self._get_script_effects(card_def, 'owner_turn_start'))
        return False

    def _run_owner_turn_start_action_status_equipment(self, player_id: int) -> set:
        handled = set()
        for owner_id, eq in self._iter_equipment_targeting_player(player_id):
            if not self._owner_turn_start_equipment_action_statuses(eq):
                continue
            key = self._equipment_turn_start_key(eq)
            if key in handled:
                continue
            eq.turns_equipped += 1
            handled.add(key)
            if self._has_card_event(eq.card_def, 'owner_turn_start'):
                self._run_card_event(owner_id, eq.card_instance, 'owner_turn_start', None,
                                     {'source_id': owner_id, 'target_id': player_id})
        return handled

    def _run_owner_turn_start_healing_equipment(self, player_id: int) -> set:
        if not (0 <= player_id < len(self.players)):
            return set()
        ps = self.players[player_id]
        handled = set()
        for owner_id, eq in self._iter_equipment_targeting_player(player_id):
            if not self._owner_turn_start_equipment_heals(eq):
                continue
            key = self._equipment_turn_start_key(eq)
            if key in handled:
                continue
            eq.turns_equipped += 1
            handled.add(key)
            if self._has_card_event(eq.card_def, 'owner_turn_start') and self._run_card_event(
                    owner_id, eq.card_instance, 'owner_turn_start', None,
                    {'source_id': owner_id, 'target_id': player_id}):
                continue
        return handled

    def _run_magic_yucca_pre_draw_equipment(self, player_id: int) -> set:
        if not (0 <= player_id < len(self.players)):
            return set()
        handled = set()
        for owner_id, eq in self._iter_equipment_targeting_player(player_id):
            if 'early_owner_turn_start' not in self._effective_card_flags(getattr(eq, 'card_instance', None)):
                continue
            key = self._equipment_turn_start_key(eq)
            if key in handled:
                continue
            eq.turns_equipped += 1
            handled.add(key)
            effect_target_id = int(getattr(eq, 'effect_target', owner_id))
            if not (0 <= effect_target_id < len(self.players)):
                effect_target_id = player_id
            if self._has_card_event(eq.card_def, 'owner_turn_start'):
                self._run_card_event(owner_id, eq.card_instance, 'owner_turn_start', None,
                                     {'source_id': owner_id, 'target_id': effect_target_id})
        return handled

    def _apply_turn_start_effects(self, player_id: int):
        ps = prepare_turn_start(self, player_id, run_reality_hooks=True)
        early_equipment = prepare_turn_start_draw(self, player_id, ps, stop_after_turn_hook=False)
        if early_equipment is None:
            return
        skip_draw_recovery = consume_coral_turn_skip(ps)
        if skip_draw_recovery:
            self._skip_current_turn_after_start = True
        self._defer_turn_start_death_checks = True
        draw_result = settle_turn_start_draw(
            self, player_id, ps, skip_draw_recovery=skip_draw_recovery,
            foresight_resume_handler='turn_start_after_foresight', allow_reality_choice=True,
        )
        if draw_result is TurnStartDrawResult.CHOICE_PENDING:
            self._pending_turn_start_early_owner_equipment = set(early_equipment)
        if draw_result is not TurnStartDrawResult.COMPLETE:
            return
        if not settle_turn_start_before_status_damage(self, player_id, early_equipment):
            return
        finish_duel_turn_start(self, player_id, ps, early_equipment, recover_elixir=not skip_draw_recovery)

    def _resume_turn_start_after_foresight(
        self, player_id: int, foresight_result: Optional[dict] = None, skip_draw: bool = False,
    ):
        ps = self.players[player_id]
        early_equipment = getattr(self, '_pending_turn_start_early_owner_equipment', set()) or set()
        self._pending_turn_start_early_owner_equipment = set()
        self._defer_turn_start_death_checks = True
        if not settle_turn_start_before_status_damage(self, player_id, early_equipment):
            return
        if self.round_num > 1 and not skip_draw:
            draw_count = int((foresight_result or {}).get('draw_count', 0) or 0)
            resume_turn_start_draw(self, player_id, draw_count)
        if not finish_duel_turn_start(self, player_id, ps, early_equipment, resumed_after_choice=True):
            return
        if not settle_before_duel_action(self, player_id, ps):
            return
        if queue_turn_start_action_inputs(self, player_id, '_bio_enter_player_action_phase'):
            return
        self._enter_player_action_phase(player_id)

    def deal_attack_damage(self, target_id: int, amount: int, hits: int = 1,
                           is_battery: bool = False, is_precision: bool = False,
                           attacker_id: int = -1,
                           source_card: Optional[CardInstance] = None,
                           ignore_untargetable: bool = False,
                           crit_bonus_multiplier: float = 1.0,
                           crit_bonus_damage: int = 0) -> int:
        if not isinstance(target_id, int):
            try:
                target_id = int(target_id)
            except Exception:
                return 0
        return deal_attack_damage(
            self, target_id, amount, hits, is_battery=is_battery, is_precision=is_precision,
            attacker_id=attacker_id, source_card=source_card, ignore_untargetable=ignore_untargetable,
            crit_bonus_multiplier=crit_bonus_multiplier, crit_bonus_damage=crit_bonus_damage,
        )

    def _default_attack_source(self, target_id: int) -> int:
        return 1 - target_id

    def _finish_attack_hit(self, target_id: int) -> bool:
        self._check_game_over()
        return self.players[target_id].health <= 0 and self._game_over_defer_depth <= 0

    def _execute_card_effect(self, player_id: int, card: CardInstance, choice: Optional[dict] = None) -> dict:
        card_resolution_depth = max(0, int(getattr(self, '_card_resolution_depth', 0) or 0))
        outermost_resolution = card_resolution_depth == 0
        if outermost_resolution and getattr(self, '_deferred_card_alive_before', None) is None:
            self._deferred_card_alive_before = [ps.health > 0 for ps in self.players]
        if outermost_resolution:
            selected_target = self._choice_target_from_choice(choice, -1)
            snapshot = getattr(self, '_card_resolution_target_snapshot', None)
            same_card = bool(
                isinstance(snapshot, dict)
                and snapshot.get('card_instance_id') == getattr(card, 'instance_id', None)
            )
            if not same_card:
                flags = self._effective_card_flags(card)
                wide_targets = self._wide_strike_target_ids(player_id, card) if 'wide_strike' in flags else None
                self._card_resolution_target_snapshot = {
                    'player_id': player_id,
                    'card_instance_id': getattr(card, 'instance_id', None),
                    'selected_target': selected_target,
                    'wide_targets': wide_targets,
                }
            elif selected_target >= 0:
                snapshot['selected_target'] = selected_target
        previous_formal_card = getattr(self, '_formal_logic_current_play_card', None)
        self._formal_logic_current_play_card = card
        self._card_resolution_depth = card_resolution_depth + 1
        self._game_over_defer_depth += 1
        try:
            _result = self._execute_card_effect_impl(player_id, card, choice)
            if isinstance(_result, dict) and _result.get('success'):
                # 打出后刷新快照（沉重等打出中获得的留存修饰要反映到结果里）
                _result['card'] = card.to_dict()
            return _result
        finally:
            self._formal_logic_current_play_card = previous_formal_card
            self._game_over_defer_depth = max(0, self._game_over_defer_depth - 1)
            self._card_resolution_depth = max(0, int(getattr(self, '_card_resolution_depth', 1) or 1) - 1)
            has_pending_action = bool(
                self.pending_response is not None
                or self.pending_choice is not None
                or getattr(self, 'pending_v2_ui', None) is not None
            )
            if outermost_resolution and self._card_resolution_depth == 0 and not has_pending_action:
                alive_before = getattr(self, '_deferred_card_alive_before', None)
                self._deferred_card_alive_before = None
                self._card_resolution_target_snapshot = None
                # Death cleanup can itself emit damage or run destroy hooks. Keep
                # game-over checks deferred until every part of this card settles.
                self._game_over_defer_depth += 1
                try:
                    self._finalize_deferred_card_deaths(alive_before)
                finally:
                    self._game_over_defer_depth = max(0, self._game_over_defer_depth - 1)
                self._check_game_over()

    def _finalize_deferred_card_deaths(self, alive_before: Optional[List[bool]] = None):
        """Mode hook for cleanup that must happen after the full card resolves."""

    def _execute_card_effect_impl(self, player_id: int, card: CardInstance, choice: Optional[dict] = None) -> dict:
        ps = self.players[player_id]
        result = {'success': True, 'card': card.to_dict()}
        if 'ocean_nitro_negated' in getattr(card, 'instance_flags', set()):
            card.instance_flags.discard('ocean_nitro_negated')
            self._log_card_play(player_id, card)
            reset_card_after_play(card)
            if 'exile' in card.flags:
                self._put_card_in_exile(ps.player_id, card)
            else:
                self._discard_card(ps, card)
            self._garden_return_first_played_card(player_id, card)
            self._dispatch_card_event('card_used', player_id, card, target_id=player_id, choice=choice)
            self._run_v2_play_hook('after_play_card', player_id, card, choice)
            result['card'] = card.to_dict()
            result['countered'] = True
            return result
        if card.card_type == 'thorn' and (card.fission_level > 1 or card.fusion_level > 1):
            self.log_msg(f"[特效] {card.name_cn} 聚变={card.fusion_level} 裂变={card.fission_level}")
        if self.negated_card and card.card_type == 'bloom':
            self.negated_card = False
            self._log_card_play(player_id, card)
            reset_card_after_play(card)
            if 'exile' in card.flags:
                self._put_card_in_exile(ps.player_id, card)
            else:
                self._discard_card(ps, card)
            self._garden_return_first_played_card(player_id, card)
            self._dispatch_card_event('card_used', player_id, card, target_id=player_id, choice=choice)
            self._run_v2_play_hook('after_play_card', player_id, card, choice)
            result['countered'] = True
            result['negated'] = True
            return result
        # Magic Nazar: check for magic_nazar status on opponent
        if card.card_type == 'bloom':
            for opp_id in self._magic_nazar_counter_player_ids(player_id, card, choice):
                if not (0 <= opp_id < len(self.players)):
                    continue
                opp = self.players[opp_id]
                magic_nazar_stacks = 0 if self._is_status_immune(opp_id) else int(opp.custom_statuses.get('magic_nazar', 0) or 0)
                if magic_nazar_stacks <= 0:
                    continue
                card_cost_e = int(getattr(card, '_paid_e_this_play', getattr(card, 'cost_e', 0)) or 0)
                if card_cost_e <= 1:
                    self.log_msg(f"{self.pn(player_id)}的{card.name_cn}被魔法邪眼反制，失效！")
                    opp.custom_statuses['magic_nazar'] = magic_nazar_stacks - 1
                    if opp.custom_statuses['magic_nazar'] <= 0:
                        opp.custom_statuses.pop('magic_nazar', None)
                    self._log_card_play(player_id, card)
                    reset_card_after_play(card)
                    if 'exile' in card.flags:
                        self._put_card_in_exile(ps.player_id, card)
                    else:
                        self._discard_card(ps, card)
                    self._garden_return_first_played_card(player_id, card)
                    self._dispatch_card_event('card_used', player_id, card, target_id=player_id, choice=choice)
                    self._run_v2_play_hook('after_play_card', player_id, card, choice)
                    return result
                break
        self.negated_card = False
        self._pending_play_revealed_hidden = False
        needs_choice = self._card_needs_choice(card)
        if needs_choice and not self._choice_satisfies_request(card, choice):
            queued = self._queue_card_choice(player_id, card, choice, already_paid=True)
            if queued:
                return queued
        if 'mimic_special_cost' in self._effective_card_flags(card) and isinstance(choice, dict) and choice.get('target_instance_id') is not None:
            target = ps.find_hand_card(choice.get('target_instance_id'))
            if target is not None and not self._card_selectable_by_action(target):
                self._undo_pending_choice_play_side_effects(player_id, card)
                return {'success': False, 'error': '目标无效'}
            if target is not None and not self._can_pay_mimic_special_cost(player_id, target):
                self._undo_pending_choice_play_side_effects(player_id, card)
                return {'success': False, 'error': '\u80fd\u91cf\u4e0d\u8db3'}
        play_log_marker = len(self.log)
        from gtn.rules.card_declarations import play_summary_declaration as _play_summary
        if self._uses_atomic_play_effects(card) and not _play_summary(card).get('suppress_play_log'):
            self._log_card_play(player_id, card)
        if card.card_type == 'thorn':
            self._clamp_card_layers(card)
            fission_level = clamp_card_layer(getattr(card, 'fission_level', 1))
            for hit_idx in range(fission_level):
                self._consume_action_work(4)
                if self.game_over:
                    break
                card.fission_hit = hit_idx
                self._apply_card_effect(player_id, card, choice)
            card.fission_hit = 0
        else:
            self._apply_card_effect(player_id, card, choice)
        if (
            self.pending_response is None
            and self.pending_choice is None
            and getattr(self, 'pending_v2_ui', None) is None
        ):
            from gtn.rules.formal_logic_runtime import consume_double_resolution
            if consume_double_resolution(self, player_id):
                self.log_msg(f"{card.name_cn}因登场效果额外结算1次")
                if card.card_type == 'thorn':
                    for hit_idx in range(clamp_card_layer(getattr(card, 'fission_level', 1))):
                        self._consume_action_work(4)
                        card.fission_hit = hit_idx
                        self._apply_card_effect(player_id, card, choice)
                    card.fission_hit = 0
                else:
                    self._apply_card_effect(player_id, card, choice)
        # Check if an effect (e.g. request(type:"reorder_deck") / assembler_effect) set
        # pending_choice during execution
        # Must check BEFORE card disposition (discard/equip) to allow the choice to complete first
        if self.pending_choice is not None:
            if getattr(self, '_auto_resolve_choices_for', None) == player_id:
                auto_pending = self.pending_choice
                auto_choice = self._default_choice_for_pending(auto_pending)
                if isinstance(auto_choice, dict):
                    auto_result = self.resolve_choice(player_id, auto_choice)
                    if self.pending_choice is None:
                        return auto_result if isinstance(auto_result, dict) else {'success': True}
            pending = self.pending_choice
            if pending.get('choice_type') == 'magic_salt_reflect':
                pass
            else:
                keep_paid_choice = bool(pending.get('keep_paid'))
                if keep_paid_choice:
                    pending['play_log_marker'] = play_log_marker
                else:
                    self._undo_pending_choice_play_side_effects(player_id, card, play_log_marker=play_log_marker)
                return {
                    'success': True,
                    'needs_choice': True,
                    'choice_type': pending.get('choice_type', ''),
                    'choice_params': pending.get('choice_params', {}),
                    'card': card.to_dict(),
                    'hand_cards': pending.get('hand_cards', []),
                    'deck_cards': pending.get('deck_cards', []),
                    'discard_cards': pending.get('discard_cards', []),
                    'target_player_id': pending.get('target_player_id'),
                    'max_replace': pending.get('max_replace'),
                    'message': pending.get('message', ''),
                }
        from gtn.rules.formal_logic_runtime import on_card_resolved_before_disposition
        formal_target_id = self._choice_target_from_choice(choice, player_id)
        on_card_resolved_before_disposition(self, player_id, card, formal_target_id, choice)
        # Fracture: take damage when playing a card
        if ps.fracture > 0 and not self._is_status_immune(player_id):
            frac_dmg = ps.fracture
            self._deal_direct_damage(player_id, frac_dmg, '破损', player_id,
                                     damage_type=DAMAGE_TYPE_MAGIC, damage_tag=DAMAGE_TAG_FRACTURE)
        # Bleed: take damage when playing attack card
        if ps.bleed > 0 and card.card_type == 'thorn' and not self._is_status_immune(player_id):
            bleed_dmg = ps.bleed
            self._deal_direct_damage(player_id, bleed_dmg, '流血', player_id,
                                     damage_type=DAMAGE_TYPE_MAGIC, damage_tag=DAMAGE_TAG_BLEED)
        settle_played_card_destination(self, player_id, card, choice)
        self._garden_return_first_played_card(player_id, card)
        target_id = player_id
        if isinstance(choice, dict):
            for key in ('target_player', 'target_player_id', 'target_id'):
                if key in choice:
                    try:
                        target_id = int(choice.get(key))
                        break
                    except Exception:
                        target_id = player_id
        self._dispatch_card_event('card_used', player_id, card, target_id=target_id, choice=choice)
        self._run_v2_play_hook('after_play_card', player_id, card, choice)
        self._check_game_over()
        if getattr(self, 'pending_v2_ui', None):
            result['needs_v2_ui'] = True
        try:
            ps.custom_vars['void_last_played_def_id'] = getattr(card, 'def_id', '')
            ps.custom_vars.pop('void_current_previous_def_id', None)
        except Exception:
            pass
        if (
            int(getattr(self, '_card_resolution_depth', 0) or 0) <= 1
            and not self.game_over
            and self.phase == 'action'
            and self.current_player == player_id
            and self.pending_response is None
            and self.pending_choice is None
            and not getattr(self, 'pending_v2_ui', None)
            and bool(getattr(ps, 'force_end_turn', False))
        ):
            # "结束你的回合" resolves after the card finished, unlike
            # 无法行动直到下回合开始 which only blocks actions.
            ps.force_end_turn = False
            self._end_player_turn(player_id)
        return result

    def _atomic_status_add_named(self, player_id, card, params, log, choice, context):
        """Round 31 / 批次 Z：``status_add_named`` 现在用 ``mode`` 区分加/设。

        ``mode`` 缺省 ``add``（层数叠加）；``mode:"set"`` 即旧
        ``set_status_named``（把状态设为 N 层，``stack`` 仍是它的默认值来源）。
        两个名字的参数面完全一致，合并后只多一个 ``mode`` 键。
        """

        mode = str(params.get('mode', 'add') or 'add').strip().lower()
        mode = {'=': 'set', 'set_to': 'set', 'assign': 'set', 'replace': 'set',
                'stack': 'add', '+': 'add', '+=': 'add', 'increase': 'add'}.get(mode, mode)
        op = 'set_status_named' if mode == 'set' else 'status_add_named'
        self._apply_status_add_family(player_id, card, params, log, op=op)

    # Round 30 / 批次 Y：旧写法 ``add_status`` / ``remove_status`` / ``set_status``
    # （Round 15 起是"未写 ``log`` 时默播报层数"的真原子）已随零用量清理删除。
    # 规范写法 ``status_add_named`` / ``status_remove_named`` 现在**只**按步骤
    # 自己写的 ``log`` 决定战报（``log:true`` 就是旧默认那句），因此
    # ``STATUS_LEGACY_ANNOUNCING_OPS`` 也一并消失。
    # Round 31 / 批次 Z：``set_status_named`` 也并进 ``status_add_named(mode:"set")``。


    def _atomic_add_tag(self, player_id, card, params, log, choice, context):
        """Round 31 / 批次 Z：卡内标签族的单卡一半（``mode`` 选加/减/清空）。

        覆盖 ``add_tag``（默认）/ ``remove_tag``（``mode:"remove"``）/
        ``clear_tags``（``mode:"clear"``，把所有有效标签压进 ``disabled_flags``
        再清空 ``instance_flags``）。默认模式与默认战报逐字保留。
        """

        mode = str(params.get('mode', 'add') or 'add').strip().lower()
        mode = {'+': 'add', 'add_tag': 'add', 'remove_tag': 'remove', 'del': 'remove',
                'delete': 'remove', 'unset': 'remove', 'clear_tags': 'clear',
                'reset': 'clear', 'none': 'clear'}.get(mode, mode)
        target_card = self._resolve_card_ref(player_id, params.get('card', {'ref': 'current_card'}), card)
        if target_card is None:
            return
        if mode == 'clear':
            all_flags = self._effective_card_flags(target_card)
            target_card.instance_flags = set()
            target_card.disabled_flags = set(getattr(target_card, 'disabled_flags', set()) or set())
            target_card.disabled_flags.update(all_flags)
            if log:
                self.log_msg(log)
            return
        tag = normalize_card_flag(params.get('tag', ''))
        if not tag:
            return
        if mode == 'remove':
            if hasattr(target_card, 'instance_flags'):
                target_card.instance_flags.discard(tag)
            if self._step_silent(params, log):
                return
            self.log_msg(log or f"{target_card.name_cn}移除{self._card_flag_log_text(tag)}")
            return
        target_card.instance_flags = getattr(target_card, 'instance_flags', set())
        target_card.instance_flags.add(tag)
        return_log = params.get('return_log')
        if isinstance(return_log, str) and return_log:
            custom = getattr(target_card, 'custom_vars', None)
            if isinstance(custom, dict):
                custom[f'{tag}_log'] = return_log
        if self._step_silent(params, log):
            return
        self.log_msg(log or f"{target_card.name_cn}获得{self._card_flag_log_text(tag)}")

    def _atomic_add_tag_to_zone(self, player_id, card, params, log, choice, context):
        """Add a tag to all cards in one or more zones, optionally filtered by card_type.

        ``zone`` takes a single zone (hand/deck/discard/exile) and ``zones`` a list,
        which may also contain ``equipment`` (the attached equipment cards).
        ``summary`` collapses the per-zone reports into one combined battle-log
        line, e.g. "玩家1使玩家2的12张攻击牌获得被揭示".

        Round 14 / batch 2: 区域名走统一词表（见 mod_runtime_v2.ZONE_NAMES），
        未知区域显式报错；``target`` 与 ``add_tag_to_zone`` 的其它同族 op 共用
        ``first``/``exclude``/``relation``/``allow_self``/``filter`` 修饰键。
        """
        targets = self._step_target_ids(
            player_id, card, params, context, op='add_tag_to_zone', default='enemy',
        )
        if not targets:
            return
        zone_names = self._step_zone_names(params, op='add_tag_to_zone', default='hand')
        tag = str(params.get('tag', '')).strip()
        card_type_filter = str(params.get('card_type', '') or '').strip().lower()
        if not tag or not zone_names:
            return
        tag = normalize_card_flag(tag)
        mode = str(params.get('mode', 'add') or 'add').strip().lower()
        mode = {'+': 'add', 'add_tag': 'add', 'add': 'add',
                'remove_tag': 'remove', 'remove': 'remove', 'del': 'remove', 'delete': 'remove',
                'toggle': 'toggle', 'flip': 'toggle', 'toggle_tag': 'toggle'}.get(mode, mode)
        if mode == 'toggle':
            # Round 31 / 批次 Z：旧 ``toggle_tag_in_zone`` 的逐张翻转。
            log_value = log
            for target_id in targets:
                ps = self.players[target_id]
                changed = 0
                for zone_name in zone_names:
                    for candidate in list(self._player_zone_cards(ps, zone_name) or []):
                        if candidate is None:
                            continue
                        if card_type_filter and getattr(candidate, 'card_type', '') != card_type_filter:
                            continue
                        if tag in self._effective_card_flags(candidate):
                            candidate.instance_flags.discard(tag)
                            candidate.disabled_flags.add(tag)
                        else:
                            candidate.instance_flags.add(tag)
                            candidate.disabled_flags.discard(tag)
                        changed += 1
                if changed <= 0 or not log_value:
                    continue
                self.log_msg(self._format_step_log(
                    log_value, target=self.pn(target_id), count=changed, tag=tag,
                ))
            return
        if mode == 'remove':
            # Round 31 / 批次 Z：旧 ``remove_tag_from_zone`` 的"区域摘标签"。
            counts = {}
            for target_id in targets:
                ps = self.players[target_id]
                count = 0
                for zone_name in zone_names:
                    for candidate in self._player_zone_cards(ps, zone_name):
                        if candidate is None:
                            continue
                        if card_type_filter and getattr(candidate, 'card_type', '') != card_type_filter:
                            continue
                        if tag in getattr(candidate, 'instance_flags', set()):
                            candidate.instance_flags.discard(tag)
                            count += 1
                        candidate.disabled_flags.discard(tag)
                counts[target_id] = count
            if self._step_silent(params, log):
                return
            if log:
                for target_id in targets:
                    self.log_msg(self._format_step_log(
                        log, target=self.pn(target_id), source=self.pn(player_id),
                        count=counts.get(target_id, 0),
                    ))
                return
            zone_desc = '/'.join(self._zone_log_label(zone_name) for zone_name in zone_names)
            for target_id in targets:
                self.log_msg(
                    f"{self.pn(player_id)}使{self.pn(target_id)}{zone_desc}中的"
                    f"{counts.get(target_id, 0)}张牌失去{self._card_flag_log_text(tag)}"
                )
            return
        summary = bool(
            params.get('summary')
            or params.get('summary_log')
            or str(params.get('log_mode', '') or '').strip().lower() == 'summary'
        )
        counts = {}
        for target_id in targets:
            ps = self.players[target_id]
            count = 0
            for zone_name in zone_names:
                zone_cards = self._player_zone_cards(ps, zone_name)
                for candidate in list(zone_cards or []):
                    if candidate is None:
                        continue
                    if card_type_filter and getattr(candidate, 'card_type', '') != card_type_filter:
                        continue
                    if tag not in candidate.flags:
                        candidate.instance_flags.add(tag)
                        candidate.disabled_flags.discard(tag)
                        count += 1
            counts[target_id] = count
        if self._step_silent(params, log):
            return
        if log:
            for target_id in targets:
                self.log_msg(self._format_step_log(
                    log,
                    target=self.pn(target_id),
                    source=self.pn(player_id),
                    count=counts.get(target_id, 0),
                    amount=counts.get(target_id, 0),
                ))
            return
        type_desc = self._card_type_log_label(card_type_filter)
        for target_id in targets:
            count = counts.get(target_id, 0)
            if summary:
                tag_desc = self._card_flag_log_label(tag)
                self.log_msg(f"{self.pn(player_id)}使{self.pn(target_id)}的{count}张{type_desc}获得{tag_desc}")
                continue
            zone_desc = self._zone_log_label(zone_names[0])
            flag_text = self._card_flag_log_text(tag)
            self.log_msg(
                f"{self.pn(player_id)}使{self.pn(target_id)}{zone_desc}中的"
                f"{count}张{type_desc}获得{flag_text}"
            )

    def _atomic_give_card_to_hand(self, player_id, card, params, log, choice, context):
        # Round 14 / batch 2: 目的区自洽校验 + 位置词表校验 + ``target`` 集合语义。
        # 标量选择器（self/target/enemy）仍旧只解析出一个目标，旧数据行为不变；
        # 多目标选择器（all_players/play_targets…）改为每个目标各给一张。
        self._assert_step_zone(params, 'hand', op='give_card_to_hand')
        self._step_zone_position_or_none(params, op='give_card_to_hand')
        target_ids = self._step_target_ids(player_id, card, params, context, op='give_card_to_hand')
        card_ref = self._resolve_card_id_ref(player_id, self._give_card_step_ref(params), card)
        if not card_ref or not target_ids:
            return
        amount = self._give_card_step_amount(player_id, card, params)
        missing_skip = str(params.get('missing') or '').strip().lower() == 'skip'
        overflow_discard = str(params.get('overflow') or '').strip().lower() == 'discard'
        for target_id in target_ids:
            if card_ref == ERROR_CARD_ID or missing_skip:
                if card_ref not in CARD_DEFS:
                    continue
            card_def = CARD_DEFS.get(card_ref) or CARD_DEFS.get(ERROR_CARD_ID)
            if not card_def:
                continue
            if card_def.id == ERROR_CARD_ID and missing_skip:
                continue
            if card_def.id != ERROR_CARD_ID and not self._card_allowed(card_def.id):
                continue
            ts = self.players[target_id]
            for _ in range(amount):
                if card_def.id != ERROR_CARD_ID and not ts.can_add_to_hand():
                    # ``overflow: discard`` mirrors PlayerState.add_to_hand, which
                    # sends the new card to the discard pile when the hand is full.
                    if not overflow_discard:
                        break
                new_card = CardInstance(def_id=card_def.id)
                self._apply_setup_modifiers_to_card(target_id, new_card)
                if not self._can_normally_acquire_card(target_id, new_card):
                    self.log_msg(f"{self.pn(target_id)}已拥有唯一牌{new_card.name_cn}，未获得额外实例")
                    break
                ts.add_to_hand(new_card)
                self._remember_created_card(new_card, context)
            if log and card_def.id != ERROR_CARD_ID:
                self.log_msg(self._format_step_log(
                    log,
                    target=self.pn(target_id),
                    source=self.pn(player_id),
                    name=card_def.name_cn,
                    amount=amount,
                    count=amount,
                ))



    def _atomic_copy_card_instance(self, player_id, card, params, log, choice, context):
        """Copy a card *instance* (optionally from its pre-play snapshot).

        Unlike :meth:`_atomic_copy_card` this keeps the copied instance's own
        upgrades, can reset it like a freshly played card, can stamp extra tags
        and layers, and can drop the copy into hand, discard or deck. It backs
        the "make an upgraded copy of myself" family of cards.
        """
        source_ref = params.get('source', params.get('card', {'ref': 'current_card'}))
        from_snapshot = isinstance(source_ref, str) and source_ref in ('pre_play_snapshot', 'snapshot')
        copied = None
        if from_snapshot:
            if card is not None:
                snapshot = getattr(card, '_bio_pre_play_snapshot', None)
                copied = fresh_card_copy_from_dict(
                    snapshot if isinstance(snapshot, dict) else card.to_dict(),
                    getattr(card, 'def_id', ''),
                )
        else:
            source_card = self._resolve_card_ref(player_id, source_ref, card)
            if source_card is not None:
                if params.get('base_instance') or params.get('fresh_instance'):
                    # "play another copy of <card>" spawns a plain instance: the
                    # played card's power/layers/tags stay on the original.
                    copied = CardInstance(source_card.def_id)
                else:
                    copied = source_card.copy()
        if copied is None:
            return
        if params.get('reset_after_play'):
            reset_card_after_play(copied)
        copied.instance_flags = getattr(copied, 'instance_flags', set())
        copied.disabled_flags = getattr(copied, 'disabled_flags', set())
        for flag in normalize_card_flags(params.get('flags', []) or []):
            copied.instance_flags.add(flag)
            copied.disabled_flags.discard(flag)
        for modifier in params.get('setup_modifiers', []) or []:
            copied.setup_modifiers.add(str(modifier))
        if params.get('fission_level') is not None:
            copied.fission_level = clamp_card_layer(self._eval_int(player_id, params['fission_level'], card, 1))
            copied.fission_count = max(0, copied.fission_level - 1)
            copied.fission_hit = 0
            # 双加数口径修正：造卡授予的裂变层数记**暂时位**——留存位回落到该
            # 复制件卡面（reset_card_after_play 打出后恢复卡面层数，与「进入
            # 弃牌堆后恢复默认裂变」规则一致），显示为「裂变:卡面+N」。
            # 旧行为把授予值直接记进基线，打出后不回落且涂色显示为全留存。
            copied.fission_base = clamp_card_layer(
                getattr(getattr(copied, 'card_def', None), 'fission_level', 1) or 1
            )
        if params.get('swift_value') is not None:
            copied.swift_value = max(0, self._eval_int(player_id, params['swift_value'], card, 0))
        penalty_applied = False
        if params.get('unique_copy_penalty'):
            try:
                # 2026-10-19 新规则命中（副本放逐+虚空入手）时不再落入原目标区域。
                penalty_applied = self._apply_forced_unique_copy_penalty(player_id, copied)
            except Exception:
                pass
        zone = str(params.get('zone', 'hand') or 'hand').lower()
        position = str(params.get('position', 'top') or 'top').lower()
        target_id = self._resolve_target(player_id, params.get('target', 'self'))
        if not self._valid_player_id(target_id):
            target_id = player_id
        target = self.players[target_id]
        if penalty_applied:
            pass
        elif zone == 'discard':
            discard_position = 'random' if position == 'random' else 'bottom'
            place_card_in_pile(target.discard, copied, discard_position, randint=random.randint)
            self._note_achievement_enemy_card_total(player_id)
        elif zone == 'deck':
            place_card_in_pile(target.deck, copied, position, randint=random.randint)
        elif params.get('forced') or str(params.get('hand_full') or '').strip().lower() == 'discard':
            self._add_forced_copy_to_hand(
                player_id, copied, source_owned=bool(params.get('source_owned', True)),
            )
        elif target.can_add_to_hand():
            target.add_to_hand(copied)
        else:
            return
        self._remember_created_card(copied, context)
        self._last_created_card_instance_id = getattr(copied, 'instance_id', None)
        if log is False or not log:
            return
        self.log_msg(self._format_step_log(
            log, target=self.pn(player_id), source=self.pn(player_id), count=1,
        ))

    def _atomic_create_copies_to_deck_top(self, player_id, card, params, log, choice, context):
        target_id = self._resolve_target(player_id, params.get('target', 'self'))
        def_id = str(params.get('def_id') or (getattr(card, 'def_id', '') if card else ''))
        if not self._card_allowed(def_id):
            return
        count = min(20, max(0, self._eval_int(player_id, params.get('count', 1), card, 1)))
        flags = normalize_card_flags(params.get('flags', []))
        swift = self._eval_int(player_id, params.get('swift_value', 0), card, 0)
        magic_swift = self._eval_int(player_id, params.get('magic_swift_value', 0), card, 0)
        power = clamp_card_power(self._eval_int(player_id, params.get('power_value', 0), card, 0))
        extra_hits = clamp_card_extra_hits(self._eval_int(player_id, params.get('extra_hits', 0), card, 0))
        ps = self.players[target_id]
        made = []
        for _ in range(max(0, count)):
            new_card = CardInstance(def_id)
            new_card.instance_flags.update(flags)
            if swift > 0:
                new_card.swift_value = swift
                new_card.instance_flags.add('swift')
            if magic_swift > 0:
                new_card.magic_swift_value = magic_swift
                new_card.instance_flags.add('magic_swift')
            if power > 0:
                new_card.power_value = power
                new_card.instance_flags.add('power')
            if extra_hits > 0:
                new_card.extra_hits = extra_hits
                new_card.setup_modifiers.add('explicit_extra_hits')
            self._apply_setup_modifiers_to_card(target_id, new_card)
            penalty_applied = self._apply_forced_unique_copy_penalty(
                target_id,
                new_card,
                source_owned=(card is not None and getattr(card, 'def_id', None) == def_id),
            )
            if penalty_applied:
                # 2026-10-19 新规则：副本已放逐并给虚空，不再进牌组。
                continue
            ps.deck.insert(0, new_card)
            made.append(new_card)
        if log:
            self.log_msg(log)



    def _atomic_equipment_op(self, player_id, card, params, log, choice, context):
        """Round 33 / 批次 AC：``equipment_op`` 伞（7 合 1）。

        统一参数 ``mode``：``place``（缺省，把牌置入装备栏，旧 ``place_as_equip``）、
        ``give``（造一张装备卡给目标，旧 ``add_equipment_to_zone``）、
        ``armor``（旧 ``add_equipment_armor``）、``destroy``（旧
        ``destroy_equipment``；内部再选 ``pick``=choice/random/all/self 与
        ``filter``/``record_count``）、``seal``（旧 ``seal_equipment``）、
        ``unprotect``（旧 ``remove_equip_protection``）、``each``（旧
        ``for_each_equipment``，收 ``body``/``steps`` 子步骤）。七段实现体与
        合并前逐字一致。
        """

        mode = str(params.get('mode') or params.get('action') or '').strip().lower()
        forwarded = dict(params)
        forwarded.pop('action', None)
        if mode in ('destroy', 'break', 'smash', '摧毁'):
            forwarded['mode'] = str(
                params.get('pick',
                          params.get('destroy',
                                    params.get('destroy_mode',
                                              params.get('sub_mode', 'choice'))))
                or 'choice'
            ).strip().lower()
            return self._equipment_op_destroy_payload(player_id, card, forwarded, log, choice, context)
        if mode in ('exile', 'banish', '放逐'):
            forwarded['mode'] = str(
                params.get('pick', params.get('sub_mode', 'choice'))
                or 'choice'
            ).strip().lower()
            return self._equipment_op_exile_payload(player_id, card, forwarded, log, choice, context)
        forwarded.pop('mode', None)
        if mode in ('', 'place', 'equip', 'self'):
            return place_equipment(self, player_id, card, forwarded, log, context)
        if mode in ('give', 'create', 'to_zone', 'zone'):
            return self._equipment_op_give_payload(player_id, card, forwarded, log, choice, context)
        if mode in ('armor', 'add_armor', 'shield'):
            return self._equipment_op_armor_payload(player_id, card, forwarded, log, choice, context)
        if mode in ('seal', 'dust', 'sealed'):
            return self._equipment_op_seal_payload(player_id, card, forwarded, log, choice, context)
        if mode in ('transform', 'replace', 'transmute'):
            # Round 55 / 批次 AS：``transform_cards`` 的装备那一半并进来——
            # 原地换成另一张牌定义，保留护甲/效果目标、重置回合簿记并重跑装备步骤。
            return transform_equipment(self, player_id, card, forwarded, log)
        if mode in ('unprotect', 'remove_protection', 'protection_off'):
            return self._equipment_op_unprotect_payload(player_id, card, forwarded, log, choice, context)
        if mode in ('each', 'for_each', 'loop'):
            return self._equipment_op_each_payload(player_id, card, forwarded, log, choice, context)
        self._log_mod_runtime_error(
            'equipment_op', RuntimeError(f'unsupported mode: {mode}'), player_id, card,
        )

    def _equipment_op_give_payload(self, player_id, card, params, log, choice, context):
        # Round 33 / 批次 AC：``equipment_op(mode:"give")`` 的实现体（旧
        # ``add_equipment_to_zone``：凭空造一张装备卡并挂到目标装备区）。
        card_id = self._resolve_card_id_ref(player_id, params.get('card', self.SETUP_CARD_LEAF), card)
        card_def = CARD_DEFS.get(card_id)
        if card_def is not None and not self._card_allowed(card_def.id):
            return
        owner_ids = self._resolve_targets(player_id, params.get('target', params.get('owner', 'self')))
        if not owner_ids:
            owner_ids = [player_id]
        if card_def is None:
            error_def = CARD_DEFS.get(ERROR_CARD_ID)
            if not error_def:
                return
            for owner_id in owner_ids:
                if owner_id < 0 or owner_id >= len(self.players):
                    continue
                new_card = CardInstance(def_id=ERROR_CARD_ID)
                self.players[owner_id].add_to_hand(new_card)
                self._remember_created_card(new_card, context if isinstance(context, dict) else None)
            return
        for owner_id in owner_ids:
            if owner_id < 0 or owner_id >= len(self.players):
                continue
            new_card = CardInstance(def_id=card_def.id)
            self._apply_setup_modifiers_to_card(owner_id, new_card)
            initialize_equipment_durability(new_card)
            eq = EquipmentInstance(new_card, owner_id)
            if 'effect_target' in params:
                effect_target = self._resolve_target(player_id, params.get('effect_target'))
                if 0 <= effect_target < len(self.players):
                    eq.effect_target = effect_target
            else:
                eq.effect_target = owner_id
            register_equipment(self, owner_id, eq)
            self._remember_created_card(new_card, context if isinstance(context, dict) else None)
            if self._step_silent(params, log):
                continue
            self.log_msg(log or f"{self.pn(owner_id)}获得装备{card_def.name_cn}")

    def _atomic_request(self, player_id, card, params, log, choice, context):
        """Round 36 / 批次 AD-1：请求族伞原子（旧 op 全部并进这里）。

        ``params["type"]``（扁平写法里是步骤的 ``type``，由 ``_run_effect_list``
        在执行前补进 ``params``）选类别：

        * ``target`` / ``card`` / ``confirm`` —— 占位返回 ``None``：真正的人机
          交互由引擎的 pending_choice 流程在出牌前处理（合并前这三个
          ``_atomic_*`` 就是空操作）。
        * ``zone`` / ``forced_target`` / ``discount_copy`` / ``reorder_deck`` ——
          交给对应的选项请求处理器。

        未知类别显式报错，不静默。
        """

        request_type = str(params.get('type') or '').strip().lower()
        if request_type in ('target', 'card', 'confirm', ''):
            return None
        if request_type == 'zone':
            return self._request_zone_payload(player_id, card, params, log, choice, context)
        if request_type == 'forced_target':
            return self._request_forced_target_payload(player_id, card, params, log, choice, context)
        if request_type == 'discount_copy':
            return self._request_discount_copy_payload(player_id, card, params, log, choice, context)
        if request_type == 'reorder_deck':
            return request_deck_reorder(self, player_id, card, params, log)
        raise V2ZoneError(
            f"request 只认 type=target/card/confirm/zone/forced_target/discount_copy/reorder_deck，"
            f"收到 {request_type!r}"
        )

    # Round 41 / 批次 AE-5：``response_declare`` 已删除——它是一条返回 ``None`` 的
    # 空占位步骤，从来没有行为；反制窗口由卡数据的 ``response_trigger`` 与引擎的
    # 响应/选择系统承载（``bio:indictment`` 在 Round 40 起也改用 ``card_var_change``）。
    # 旧名进 ``mod_spec_v2.REMOVED_ATOMIC_OPS``（替代写法为空 = 该 op 没有等价写法）。

    # Round 32 / 批次 AA：``aura_enemy_elixir_recovery`` 已并入
    # ``resource_op(mode:"aura_recovery")``（声明本身是空操作，数值由
    # ``_declared_aura_elixir_bonus`` 在回合开始的 E 回复里读）。

    # Round 31 / 批次 Z：``destroy_self_equipment`` / ``destroy_current_equipment``
    # 已并入 ``destroy_equipment(mode:"self")``（``source`` 仍是可选的摧毁者）。

    def _atomic_deal_damage(self, player_id, card, params, log, choice, context):
        # Round 15 / batch 3: the runtime branch resolves the selector as a set
        # (``target`` may be ``all`` / a list / a wide-strike snapshot), so the
        # engine atom iterates the same way instead of forcing one player.
        # Round 44 / batch AH: with a ``bounce`` selector the single step *is* the
        # whole bounce chain (main segment + one segment per bounced target), so
        # it takes the per-segment path instead of the per-target loop.
        bounce_selector = params.get('target')
        if self._is_bounce_selector(bounce_selector):
            self._deal_bounce_chain(player_id, card, params, log, choice, context, bounce_selector)
            return
        for target_id in self._resolve_targets(player_id, params.get('target', 'enemy')):
            self._deal_damage_to_target(player_id, card, params, log, choice, context, target_id)

    def _deal_damage_to_target(self, player_id, card, params, log, choice, context, target_id):
        """One target of a ``deal_damage`` step (shared parameter surface)."""

        if not self._valid_player_id(target_id):
            return
        amount = self._eval_int(player_id, params.get('amount', 6), card, 6)
        base_hits = self._eval_int(player_id, params.get('hits', 1), card, 1)
        # Data steps may opt out of the card's layered extra hits (子瓣/Fission extra
        # petals) so a fixed-hit segment keeps its own hit count.  Default keeps the
        # historical behaviour of inheriting the current card's extra hits.
        inherit_extra_hits = params.get('inherit_extra_hits', params.get('use_card_extra_hits', True)) is not False
        if inherit_extra_hits:
            hits = self._card_total_hits(card, base_hits)
        else:
            hits = clamp_damage_hits(base_hits)
        is_precision = bool(params.get('is_precision', params.get('precision', False)))
        is_precision = is_precision or 'precision' in self._effective_card_flags(card)
        amount = self._modified_attack_damage(amount, card)
        self._incoming_damage_hint[target_id] = int(amount)
        crit_bonus_multiplier = 1.0
        try:
            crit_bonus_multiplier = float(params.get('crit_bonus_multiplier', 1.0) or 1.0)
        except (TypeError, ValueError):
            crit_bonus_multiplier = 1.0
        crit_bonus_damage = self._eval_int(player_id, params.get('crit_bonus_damage', 0), card, 0)
        if params.get('precognition') and not is_precision and self._attack_will_crit_before_dodge(
            player_id, amount, hits, card
        ):
            # Temporary Precision for this play only; the bonus multiplier is
            # applied after shields by deal_attack_damage.
            is_precision = True
        force_crit = bool(params.get('force_crit', False))
        no_luck_crit = bool(params.get('no_luck_crit', False))
        old_force = getattr(card, '_hel_force_crit', False) if card is not None else False
        old_no_luck = getattr(card, '_hel_no_luck_crit', False) if card is not None else False
        prev_crit_hits = getattr(self, '_hel_current_crit_hits', 0)
        if card is not None:
            if force_crit:
                card._hel_force_crit = True
            if no_luck_crit:
                card._hel_no_luck_crit = True
        self._hel_current_crit_hits = 0
        try:
            dealt = self.deal_attack_damage(
                target_id,
                amount,
                hits,
                is_precision=is_precision,
                attacker_id=player_id,
                source_card=card,
                ignore_untargetable=bool(params.get('ignore_untargetable', False)),
                crit_bonus_multiplier=crit_bonus_multiplier,
                crit_bonus_damage=crit_bonus_damage,
            )
        except TypeError:
            dealt = self.deal_attack_damage(target_id, amount, hits, is_precision=is_precision)
        if params.get('power_once') is True and card is not None:
            # The Arctic Nuke spends its Power on the first segment only.
            try:
                if clamp_card_power(getattr(card, 'power_value', 0) or 0) > 0:
                    apply_card_power_value(card, 0, sync_flag=False)
                    card.instance_flags.discard('power')
            except Exception:
                pass
        crit_hits = int(getattr(self, '_hel_current_crit_hits', 0) or 0)
        self._hel_current_crit_hits = prev_crit_hits
        if card is not None:
            if force_crit and not old_force:
                card.__dict__.pop('_hel_force_crit', None)
            if no_luck_crit and not old_no_luck:
                card.__dict__.pop('_hel_no_luck_crit', None)
        self._last_attack_crit_hits = crit_hits
        self._last_damage_value[target_id] = int(dealt)
        on_crit = params.get('on_crit')
        if crit_hits > 0 and isinstance(on_crit, list):
            child_context = dict(context or {})
            child_context.update({
                'event': 'on_crit',
                'source_id': player_id,
                'target_id': target_id,
                'damage': int(dealt),
                'crit_hits': crit_hits,
            })
            child_context.setdefault('vars', {})['last_crit_hits'] = crit_hits
            self._run_effect_list(player_id, card, on_crit, choice, child_context)
        on_hit = params.get('on_hit')
        on_hit_once = params.get('on_hit_once')
        # Round 55 / 批次 AS：``on_kill`` 回调——这段伤害把目标打死时执行一次
        # （``target_id`` 就是被击杀的那名玩家；多目标打击时逐个目标各跑一次）。
        on_kill = params.get('on_kill')
        if dealt > 0 and isinstance(on_kill, list):
            victim = self.players[target_id]
            if int(getattr(victim, 'health', 0) or 0) <= 0:
                child_context = dict(context or {})
                child_context.update({
                    'event': 'on_kill',
                    'source_id': player_id,
                    'target_id': target_id,
                    'damage': int(dealt),
                    'last_damage': int(dealt),
                })
                child_context.setdefault('vars', {})['target_id'] = target_id
                child_context.setdefault('vars', {})['killed_target'] = target_id
                self._run_effect_list(player_id, card, on_kill, choice, child_context)
        if dealt > 0 and isinstance(on_hit_once, list):
            # The per-target "hit once" callback the runtime branch already had;
            # e.g. Cryo Bomb's 5 frost layers hang off it.
            child_context = dict(context or {})
            child_context.update({
                'event': 'on_hit',
                'source_id': player_id,
                'target_id': target_id,
                'damage': int(dealt),
                'last_damage': int(dealt),
            })
            child_context.setdefault('vars', {})['target_id'] = target_id
            self._run_effect_list(player_id, card, on_hit_once, choice, child_context)
        if dealt > 0 and isinstance(on_hit, list):
            hit_count = 1
            try:
                hit_count = max(1, int((getattr(self, '_last_positive_damage_hits', []) or [])[target_id] or 0))
            except Exception:
                hit_count = 1
            for hit_index in range(hit_count):
                child_context = dict(context or {})
                child_context.update({
                    'event': 'on_hit',
                    'source_id': player_id,
                    'target_id': target_id,
                    'damage': int(dealt),
                    'hit_index': hit_index,
                })
                self._run_effect_list(player_id, card, on_hit, choice, child_context)
        # Round 28：伤害族统一日志开关——``silent``/``no_log``/``hide_log`` 与
        # ``log: false`` 等价（运行时分支走 ``_render_step_log``，这里对齐）。
        if log is not False and not step_is_silent(None, params) and log:
            self.log_msg(self._format_step_log(log, target=self.pn(target_id), source=self.pn(player_id)))

    def _deal_bounce_chain(self, player_id, card, params, log, choice, context, selector):
        """One ``deal_damage`` step whose ``target`` is a ``bounce`` selector.

        Round 44 / batch AH: the data-driven form of the retired
        ``ricochet_attack`` atom.  The first segment uses ``amount`` / ``hits``;
        every following segment uses ``per_target_amount`` / ``per_target_hits``
        (defaulting to the same values, so "first 6, each bounce 6" needs nothing
        extra), and the number of segments comes from the selector's ``count`` or
        -- with ``count_from:"positive_hits"`` -- from the main damage's landed
        segments.  ``exclude_previous`` / ``allow_self`` drive both the pre-drawn
        sequence and the per-segment fallback re-pick; ``precision_inherit`` and
        ``inherit_bounce_extra_hits`` keep the old atom's flag handling.
        """
        spec = self._bounce_selector_spec(selector)
        target_id = self._resolve_target(player_id, spec['source'])
        if not self._valid_player_id(target_id):
            return
        bounce_amount = self._modified_attack_damage(
            max(0, self._eval_int(player_id, params.get('per_target_amount', params.get('amount', 6)), card, 6)),
            card,
        )
        amount = self._modified_attack_damage(
            max(0, self._eval_int(player_id, params.get('amount', 6), card, 6)),
            card,
        )
        hits = max(1, self._eval_int(player_id, params.get('hits', 1), card, 1))
        # ``deal_damage`` inherits the card's layered extra hits unless told not
        # to; bounce segments inherit them only with ``inherit_bounce_extra_hits``.
        if bool(params.get('inherit_extra_hits', params.get('use_card_extra_hits', True))):
            hits = self._card_total_hits(card, hits)
        bounce_hits = max(1, self._eval_int(
            player_id, params.get('per_target_hits', params.get('hits', 1)), card, 1
        ))
        if bool(params.get('inherit_bounce_extra_hits', False)):
            bounce_hits = self._card_total_hits(card, bounce_hits)
        allow_self = spec['allow_self']
        exclude_previous = spec['exclude_previous']
        is_precision = bool(params.get('precision_inherit', True)) and (
            'precision' in self._effective_card_flags(card)
        )
        self.deal_attack_damage(
            target_id,
            amount,
            hits,
            is_precision=is_precision,
            attacker_id=player_id,
            source_card=card,
        )
        if spec['count_from'] == 'positive_hits':
            try:
                bounces = max(0, int((getattr(self, '_last_positive_damage_hits', []) or [])[target_id] or 0))
            except (IndexError, TypeError, ValueError):
                bounces = 0
        else:
            bounces = max(0, self._eval_int(player_id, spec['count'], card, 0))
        prepared_targets = self._bounce_target_ids(card, choice)
        cursor = max(0, int(getattr(card, '_bounce_cursor', 0) or 0))
        previous_target = int(getattr(card, '_bounce_previous_target', target_id) or 0)
        for _ in range(bounces):
            prepared_target = prepared_targets[cursor] if cursor < len(prepared_targets) else -1
            cursor += 1
            try:
                bounced_target = int(prepared_target)
            except (TypeError, ValueError):
                bounced_target = -1
            if (
                (exclude_previous and bounced_target == previous_target)
                or not self._target_can_be_selected(player_id, bounced_target, allow_self=allow_self)
            ):
                candidates = [
                    tid for tid in range(len(self.players))
                    if (not exclude_previous or tid != previous_target)
                    and self._target_can_be_selected(player_id, tid, allow_self=allow_self)
                ]
                if not candidates:
                    break
                from gtn.rules.declared_card_effects import forced_random_target
                bounced_target = forced_random_target(self, player_id, candidates)
            bounce_choice = {
                'target_player': bounced_target,
                'target_player_id': bounced_target,
                'target_id': bounced_target,
            }
            self._trigger_card_target_reactions(player_id, card, bounce_choice)
            self.deal_attack_damage(
                bounced_target,
                bounce_amount,
                bounce_hits,
                is_precision=is_precision,
                attacker_id=player_id,
                source_card=card,
            )
            previous_target = bounced_target
        card._bounce_cursor = cursor
        card._bounce_previous_target = previous_target

    def _atomic_defer_game_over(self, player_id, card, params, log, choice, context):
        """Run a body of steps with death checks deferred, then settle deaths once.

        Data counterpart of the ``_game_over_defer_depth`` wrappers the blood
        chromosome / arctic nuke atoms used: the body may drop a player to 0 HP
        mid-loop, but the death (and Yggdrasil revival) is only resolved after the
        whole body finished.

        Round 38 / 批次 AD-3（参数命名对齐）：body 键改走监听/循环族共用的
        ``listener_body_from_params``（``body`` → ``steps`` → ``effects``），与
        ``delayed_effect`` / ``on_event`` / ``for_each`` 同一口径；此前是本方法
        自己写的 ``body`` → ``effects`` → ``steps``。官方包只用 ``body``（2 步），
        两个键同时出现的步骤 0 处，所以顺序差异不影响任何既有数据。
        """
        body = listener_body_from_params(params)
        if not isinstance(body, list):
            body = []
        alive_before = getattr(self, '_deferred_card_alive_before', None)
        if not isinstance(alive_before, list):
            alive_before = [player.health > 0 for player in self.players]
        self._game_over_defer_depth += 1
        try:
            if body:
                self._run_effect_list(player_id, card, body, choice, context)
        finally:
            self._game_over_defer_depth = max(0, self._game_over_defer_depth - 1)
        self._game_over_defer_depth += 1
        try:
            self._finalize_deferred_card_deaths(alive_before)
        finally:
            self._game_over_defer_depth = max(0, self._game_over_defer_depth - 1)
        self._check_game_over()

    def _move_card_random_payload(self, player_id, card, params, log, choice, context):
        """Move random selectable cards from a zone into the target's hand.

        Round 33 / 批次 AB：``move_card(mode:"random")`` 的实现体（旧
        ``random_zone_card_to_hand``）——统一参数里来源区写 ``source_zone``，
        目的区固定 ``hand``；旧 ``zone``/``zones`` 写法继续认。

        ``zone``（或 ``zones``）接受 hand/deck/discard/exile，``count`` 是张数，
        ``tag`` 是给每张移出的牌打的 flag（升华牌永远不可选，和其它"选一张牌"
        的效果一致）。手牌满就停下，不会溢出。

        Round 14 / batch 2: 区域名走统一词表（``draw``/``draw_pile``/
        ``exile_pile`` 仍是别名），未知区域显式报错；``equipment`` 不是合法的
        取牌区（要拆装备请用 ``destroy_equipment``）；``target`` 按选择器集合
        解析，多目标时按顺序取第一个可用目标。
        """
        forwarded = dict(params)
        source_zone = forwarded.get('source_zone', forwarded.get('from'))
        if source_zone not in (None, ''):
            forwarded['zone'] = source_zone
            forwarded.pop('zones', None)
        raw_zone_target = str(forwarded.get('target_zone', 'hand') or 'hand').strip().lower()
        if normalize_zone_name(raw_zone_target, allow_equipment=False, op='move_card(mode:"random")', param='target_zone') != 'hand':
            raise V2ZoneError(f'move_card(mode:"random") 只能取进 hand，收到 {raw_zone_target!r}')
        target_ids = self._step_target_ids(
            player_id, card, forwarded, context, op='move_card', default='target',
        )
        zone_names = self._step_zone_names(
            forwarded, op='move_card', allow_equipment=False, default='discard',
        )
        if not target_ids or not zone_names:
            return
        target_id = target_ids[0]
        count = max(0, self._eval_int(player_id, params.get('count', 1), card, 1))
        tag = str(params.get('tag', '') or '').strip()
        tag = normalize_card_flag(tag) if tag else ''
        target = self.players[target_id]
        zones = [
            (zone_name, getattr(target, zone_name, None))
            for zone_name in zone_names
        ]
        zones = [(zone_name, zone) for zone_name, zone in zones if isinstance(zone, list)]
        if count <= 0 or not zones:
            return
        moved = 0
        for _ in range(count):
            if not target.can_add_to_hand():
                break
            candidates = [
                (zone_name, zone, candidate)
                for zone_name, zone in zones
                for candidate in list(zone)
                if self._card_selectable_by_action(candidate)
            ]
            if not candidates:
                break
            _zone_name, zone, picked = random.choice(candidates)
            zone.remove(picked)
            if tag:
                picked.instance_flags.add(tag)
                picked.disabled_flags.discard(tag)
            target.add_to_hand(picked)
            moved += 1
            per_card = params.get('per_card') or params.get('on_card') or params.get('after_each')
            if isinstance(per_card, list) and per_card:
                # Blood chromosome deals 2 damage to itself after every random
                # card it pulls out of the discard pile.
                self._run_effect_list(player_id, card, per_card, choice, context)
        if params.get('silent') or log is False:
            return
        if log:
            if moved > 0:
                self.log_msg(self._format_step_log(
                    log, target=self.pn(target_id), source=self.pn(player_id), amount=moved, count=moved,
                ))
            elif params.get('empty_log'):
                self.log_msg(self._format_step_log(
                    params.get('empty_log'), target=self.pn(target_id),
                    source=self.pn(player_id), amount=0, count=0,
                ))
            return
        zone_label = '/'.join(self._zone_log_label(zone_name) for zone_name in zone_names)
        if moved > 0:
            extra = f"并使其获得{self._card_flag_log_text(tag)}" if tag else ''
            self.log_msg(f"{self.pn(target_id)}从{zone_label}中随机获得{moved}张牌{extra}")
        else:
            self.log_msg(f"{self.pn(target_id)}的{zone_label}没有可加入手牌的牌")

    def _equipment_op_seal_payload(self, player_id, card, params, log, choice, context):
        # Round 33 / 批次 AC：``equipment_op(mode:"seal")`` 的实现体（旧
        # ``seal_equipment``：给目标所有装备叠尘封层数）。
        """Seal every piece of equipment on the target(s) by ``amount`` layers.

        Optional ``tag`` / ``tags`` narrows the seal to equipment carrying
        that card tag/mark, so data can write "seal all 武器装备" without an
        engine special case.
        """
        amount = max(0, self._eval_int(player_id, params.get('amount', 1), card, 1))
        if amount <= 0:
            return
        raw_tags = params.get('tags', params.get('tag', params.get('flags')))
        if isinstance(raw_tags, (list, tuple, set)):
            seal_tags = [str(tag).strip() for tag in raw_tags if str(tag or '').strip()]
        else:
            seal_tags = [str(raw_tags).strip()] if str(raw_tags or '').strip() else []
        for target_id in self._resolve_step_targets(player_id, card, params.get('target', 'target'), context):
            if not self._valid_player_id(target_id):
                continue
            affected = 0
            for eq in list(getattr(self.players[target_id], 'equipment', []) or []):
                if seal_tags and not any(
                    self._card_has_flag(getattr(eq, 'card_instance', None), tag)
                    or self._equipment_has_mark(eq, tag)
                    for tag in seal_tags
                ):
                    continue
                if self._apply_sealed_to_equipment(target_id, eq, amount) > 0:
                    affected += 1
            if affected <= 0 or params.get('silent') or log is False:
                continue
            if log:
                self.log_msg(self._format_step_log(
                    log, target=self.pn(target_id), source=self.pn(player_id), amount=amount, count=affected,
                ))
            else:
                self.log_msg(f"{self.pn(target_id)}的{affected}张装备获得{amount}层尘封")

    _MULTI_TARGET_SELECTORS = (
        'all', 'all_players', 'all_enemies', 'all_others', 'all_except_self', 'all_selectable',
        'all_friendlies', 'wide_strike_targets', 'play_targets', 'target_players', 'both',
        'random_side',
    )

    def _resolve_step_targets(self, player_id, card, selector, context=None):
        """Player list for a generic data step.

        Scalar selectors keep the single-target semantics the replaced bespoke
        atoms used; only an explicit list or a known multi-target selector expands
        to several players.
        """
        if isinstance(selector, (list, tuple, set)):
            return self._list_effect_targets(player_id, card, selector, context)
        if isinstance(selector, str) and selector.strip().lower() in self._MULTI_TARGET_SELECTORS:
            return self._list_effect_targets(player_id, card, selector, context)
        target_id = self._resolve_target(player_id, selector)
        return [target_id] if self._valid_player_id(target_id) else []

    # ------------------------------------------------------------------
    # Round 14 / 批次 2：区域、位置与选择器的统一入口
    #
    # 词表（hand/deck/discard/exile/equipment、top/bottom/random/random_top）
    # 单点定义在 mod_runtime_v2，两条执行路径共用；这里只做"从步骤参数里取
    # 出来 + 落到引擎的解析器上"。未知区域/位置抛 V2ZoneError，由
    # `_run_effect_list` 记成 mod 运行时错误（不再静默变成"什么也不做"或
    # "进弃牌堆"）。
    # ------------------------------------------------------------------
    def _step_zone_names(self, params, *, op, allow_equipment=True, default='hand'):
        """步骤的区域参数：``zones``（多区，优先）或 ``zone``（单区）。

        参数缺失/为空时用 ``default``（与旧行为一致）；写了**不认识**的区域名则
        显式报错。
        """
        raw = params.get('zones')
        if raw is None:
            raw = params.get('zone', default)
        if raw in (None, ''):
            raw = default
        return normalize_zone_names(raw, allow_equipment=allow_equipment, op=op, param='zone/zones')

    @staticmethod
    def _player_zone_cards(ps, zone_name):
        """One player's cards in a zone; ``equipment`` yields the attached instances."""
        if zone_name == 'equipment':
            return [
                getattr(equipment, 'card_instance', None)
                for equipment in list(getattr(ps, 'equipment', []) or [])
            ]
        return list(getattr(ps, zone_name, []) or [])

    def _assert_step_zone(self, params, expected, *, op, allow_equipment=False):
        """目的区由 op 名决定；数据若另写 ``zone``/``to`` 就必须自洽。

        ``move_to_deck(zone:"hand")`` 这类自相矛盾的写法以前会被静默忽略
        （按 op 名入堆），现在直接报错，避免"看着像改了目的区"的假象。
        """
        raw = params.get('zone')
        if raw in (None, ''):
            raw = params.get('to')
        if raw in (None, ''):
            return expected
        canonical = normalize_zone_name(
            raw, allow_equipment=allow_equipment, op=op, param='zone',
        )
        if canonical != expected:
            raise V2ZoneError(
                f"{op} 的目的区固定为 {expected}，数据里的 zone/to={raw!r} 与它冲突；"
                f"要改目的区请用 move_card(zone=...)"
            )
        return expected

    def _step_zone_position(self, params, *, op, default='top'):
        """统一位置参数（``random_top`` 对单张牌等同 ``top``）。"""
        return normalize_zone_position(params.get('position', default), op=op)

    def _step_zone_position_or_none(self, params, *, op):
        """给 hand/discard/exile 用的位置参数：只校验取值，不改变落点。"""
        if params.get('position') in (None, ''):
            return None
        return normalize_zone_position(params.get('position'), op=op)

    def _step_target_ids(self, player_id, card, params, context=None, *,
                         op, default='self', keys=SELECTOR_TARGET_KEYS):
        """统一的玩家选择器解析：集合语义 + ``first``/``exclude``/``relation``/
        ``allow_self``/``filter`` 修饰键。

        标量选择器（``self``/``enemy``/``target``…）仍然解析成一个目标，只有显式
        列表、已知多目标选择器（``all_players``/``play_targets``…）或
        ``wide_strike_targets`` 上下文才展开——旧写法因此保持原样。
        """
        raw = None
        for key in keys:
            if params.get(key) is not None:
                raw = params.get(key)
                break
        if raw is None:
            raw = default
        targets = self._list_effect_targets(player_id, card, raw, context)

        exclude_ref = params.get('exclude')
        if exclude_ref is not None and targets:
            excluded = set()
            refs = exclude_ref if isinstance(exclude_ref, (list, tuple, set)) else [exclude_ref]
            for ref in refs:
                for target_id in self._list_effect_targets(player_id, card, ref, context):
                    excluded.add(target_id)
            if excluded:
                targets = [target_id for target_id in targets if target_id not in excluded]

        if params.get('allow_self') is False:
            targets = [target_id for target_id in targets if target_id != player_id]

        relation = str(params.get('relation', '') or '').strip().lower()
        if relation and relation != 'any':
            if relation in ('enemy', 'enemies', 'opponent', 'opponents'):
                targets = [
                    target_id for target_id in targets
                    if self._opposite_timer_side(player_id, target_id)
                ]
            elif relation in ('friendly', 'ally', 'allies', 'team', 'same_side'):
                targets = [
                    target_id for target_id in targets
                    if self._same_timer_side(player_id, target_id)
                ]
            else:
                raise V2ZoneError(
                    f"{op} 的 relation 不支持取值 {relation!r}；只支持 enemy/friendly"
                )

        filter_spec = None
        for key in SELECTOR_FILTER_KEYS:
            if params.get(key) is not None:
                filter_spec = params.get(key)
                break
        if filter_spec is not None and targets:
            targets = [
                target_id for target_id in targets
                if self._eval_condition(target_id, filter_spec, card)
            ]

        for key in SELECTOR_FIRST_KEYS:
            value = params.get(key)
            if value in (None, False):
                continue
            if isinstance(value, str) and value.strip().lower() in ('false', 'no', 'off', '0'):
                continue
            targets = targets[:1]
            break
        return targets

    def _resolve_step_number(self, player_id, value, card=None, default=0) -> int:
        """Evaluate a step number, preferring the effect context for ``var``.

        Engine-path steps (timer bodies, loops) are evaluated by
        :meth:`_eval_expr`, whose ``var`` reads the player's ``custom_vars``;
        bodies that come from the v2 runtime keep their temporaries in the
        effect context instead.  Both spellings must work for converted cards.
        """
        if isinstance(value, dict):
            ref = value.get('op') or value.get('ref') or value.get('type')
            name = str(value.get('name', value.get('var', '')) or '')
            if ref in ('var', 'temp_var') and name and not value.get('target'):
                context = getattr(self, '_active_effect_context', {}) or {}
                context_vars = context.get('vars') if isinstance(context, dict) else None
                if isinstance(context_vars, dict) and name in context_vars:
                    try:
                        return int(self._scalar_value(context_vars.get(name), default) or 0)
                    except (TypeError, ValueError):
                        return default
        return self._eval_int(player_id, value, card, default)

    _resolve_step_card_batch = card_movement.resolve_step_card_batch
    _move_card_batch_payload = card_movement.move_card_batch_payload
    _move_card_batch_zone_payload = card_movement.move_card_batch_zone_payload

    def _status_field_for(self, status: str) -> str:
        key = str(status or '').strip()
        if not key:
            return ''
        if key in STATUS_FIELD_ALIASES:
            return STATUS_FIELD_ALIASES[key]
        lowered = key.lower()
        if lowered in STATUS_FIELD_ALIASES:
            return STATUS_FIELD_ALIASES[lowered]
        return ''

    def _clear_player_statuses(self, target_id: int, statuses='all', include_custom: bool = True) -> int:
        """Clear statuses on one player; returns how many status kinds were cleared."""
        if not self._valid_player_id(target_id):
            return 0
        ps = self.players[target_id]
        clear_all = True
        if isinstance(statuses, str):
            clear_all = statuses.strip().lower() in ('all', '*', '')
            names = [] if clear_all else [statuses]
        elif isinstance(statuses, (list, tuple, set)):
            names = [str(item) for item in statuses]
            clear_all = False
        else:
            names = []
            clear_all = True
        cleared = 0
        fields = list(CLEARABLE_STATUS_FIELDS) if clear_all else []
        custom_names = []
        for name in names:
            attr = self._status_field_for(name)
            if attr:
                fields.append(attr)
            elif name:
                custom_names.append(name)
        for attr in dict.fromkeys(fields):
            current = getattr(ps, attr, 0)
            if attr == 'nazar':
                if self._nazar_status_value(target_id) > 0:
                    cleared += 1
                self._set_nazar_status_value(target_id, 0)
                continue
            if isinstance(current, bool):
                if current:
                    cleared += 1
                setattr(ps, attr, False)
            else:
                try:
                    if int(current or 0) > 0:
                        cleared += 1
                except (TypeError, ValueError):
                    pass
                setattr(ps, attr, 0)
        custom = getattr(ps, 'custom_statuses', {}) or {}
        if include_custom:
            if clear_all:
                if any(int(value or 0) > 0 for value in custom.values()):
                    cleared += 1
                ps.custom_statuses = {}
            else:
                for name in custom_names:
                    if name in custom:
                        cleared += 1
                    self._set_custom_status_value(target_id, name, 0)
        for attr in dict.fromkeys(fields):
            try:
                self._normalize_status_value(ps, attr)
            except Exception:
                continue
        return cleared

    def _status_op_clear_payload(self, player_id, card, params, log, choice, context):
        # Round 33 / 批次 AC：本方法从公开原子降为 ``status_op(op:"clear")`` 的
        # 实现体（preset 名单式清状态，名单与默认战报逐字保留）。
        """Clear a status (or every status) from the target(s).

        ``statuses`` is ``"all"`` (default) or a list of status ids/aliases;
        ``include_custom`` also drops mod-defined custom statuses.

        Round 24：``preset`` (``buffs`` / ``debuffs`` / ``all``) 覆盖了原来的
        ``clear_buffs`` / ``clear_debuffs`` / ``clear_all_effects`` 三个专用 op——
        三张名单与默认战报都原样保留（见 ``CLEAR_STATUS_PRESETS``）。
        """
        preset = str(params.get('preset', '') or '').strip().lower()
        if preset:
            if preset not in self.CLEAR_STATUS_PRESETS and preset != 'all':
                return
            cleared_targets = []
            for target_id in self._list_effect_targets(player_id, card, params.get('target', 'self'), context):
                if self._clear_status_preset(target_id, preset) > 0:
                    cleared_targets.append(target_id)
            if not cleared_targets or params.get('silent') or log is False:
                return
            if log:
                self.log_msg(self._format_step_log(
                    log, target=self.pn(cleared_targets[0]), source=self.pn(player_id),
                    count=len(cleared_targets),
                ))
                return
            label = self.CLEAR_STATUS_PRESET_LABELS.get(preset, '所有效果')
            for target_id in cleared_targets:
                self.log_msg(f"{self.pn(target_id)}的{label}已清除")
            return
        statuses = params.get('statuses', params.get('status', 'all'))
        include_custom = params.get('include_custom', params.get('custom', True)) is not False
        cleared_targets = []
        for target_id in self._list_effect_targets(player_id, card, params.get('target', 'self'), context):
            if self._clear_player_statuses(target_id, statuses, include_custom=include_custom) > 0:
                cleared_targets.append(target_id)
        if not cleared_targets or params.get('silent') or log is False:
            return
        if log:
            self.log_msg(self._format_step_log(
                log, target=self.pn(cleared_targets[0]), source=self.pn(player_id), count=len(cleared_targets),
            ))

    def _settle_status_for_player(self, actor_id, target_id: int, status: str,
                                  decay: bool = True, fill_from: Optional[dict] = None,
                                  source_label: str = '') -> int:
        """Resolve one damage-over-time status once, reusing the engine's helpers."""
        if not self._valid_player_id(target_id):
            return 0
        ps = self.players[target_id]
        status_key = str(status or 'poison').strip().lower()
        immune = self._is_status_immune(target_id)
        fill_status = ''
        ensure = 0
        when_empty = True
        refill = True
        if isinstance(fill_from, dict):
            fill_status = str(fill_from.get('status') or fill_from.get('id') or '').strip()
            try:
                ensure = max(0, int(fill_from.get('ensure', 1) or 0))
            except (TypeError, ValueError):
                ensure = 0
            when_empty = fill_from.get('when_empty', True) is not False
            refill = fill_from.get('refill', True) is not False
        if status_key in ('poison', '中毒', 'p', 'toxic_damage'):
            if fill_status and not immune:
                raw_stacks = max(0, int(self._get_status_count(target_id, fill_status) or 0))
                if raw_stacks <= 0 and ensure > 0:
                    self._add_custom_status_value(target_id, fill_status, ensure)
                    raw_stacks = max(0, int(self._get_status_count(target_id, fill_status) or 0))
                if when_empty and int(ps.poison or 0) <= 0 and raw_stacks > 0:
                    ps.poison += raw_stacks
                    self._normalize_status_value(ps, 'poison')
            dealt = 0
            if int(ps.poison or 0) > 0 and not immune:
                dealt = int(self._deal_direct_damage(
                    target_id,
                    int(ps.poison),
                    source_label or '中毒',
                    actor_id,
                    damage_type=DAMAGE_TYPE_MAGIC,
                    damage_tag=DAMAGE_TAG_POISON,
                ) or 0)
            if decay:
                self._decay_poison_after_turn_start(target_id)
                if refill:
                    self._trigger_v2_status_events_for_player(target_id, 'on_poison_resolved', {'player_id': target_id})
            return dealt
        if status_key in ('burn', 'fire', '灼烧'):
            stacks = max(0, int(getattr(ps, 'fire', 0) or 0))
            dealt = 0
            if stacks > 0 and not immune:
                dealt = int(self._deal_direct_damage(
                    target_id,
                    stacks,
                    source_label or '灼烧',
                    actor_id,
                    damage_type=DAMAGE_TYPE_MAGIC,
                    damage_tag=DAMAGE_TAG_FIRE,
                ) or 0)
            if decay:
                ps.fire = 0
            return dealt
        stacks = max(0, int(self._get_status_count(target_id, status_key) or 0))
        if stacks > 0 and decay:
            self._clear_player_statuses(target_id, [status_key], include_custom=True)
        return 0

    def _status_op_settle_payload(self, player_id, card, params, log, choice, context):
        # Round 33 / 批次 AC：本方法从公开原子降为 ``status_op(op:"settle")`` 的
        # 实现体（DoT 结算唯一实现）。
        """Resolve a status immediately (poison/burn damage, decay, toxic refill).

        ``fill_from`` can name another status that supplies the settled status when
        it is empty (``{"status": "jungle:toxic_poison", "when_empty": true}``);
        ``after`` runs data steps once the settlement finished.

        Round 31 / 批次 Z：``reduce``（别名 ``reduce_amount`` / ``decay_amount``）
        走"结算一次 + 只减 N 层"的分支，吸收旧 ``resolve_status_once``（默认
        ``status:"fire"``、``reduce:1``）——伤害来源标签、伤害类型与默认战报
        逐字保留；不写 ``reduce`` 时仍是"整段清零"的 ``decay`` 口径。
        """
        status = str(params.get('status', 'poison') or 'poison')
        reduce_raw = params.get('reduce', params.get('reduce_amount', params.get('decay_amount')))
        if reduce_raw is not None:
            return self._settle_status_with_reduce(
                player_id, card, params, log, status, reduce_raw,
            )
        decay = params.get('decay', True) is not False
        fill_from = params.get('fill_from') if isinstance(params.get('fill_from'), dict) else None
        source_label = str(params.get('source_label') or params.get('source') or '')
        after = params.get('after', params.get('body', params.get('effects')))
        results = []
        for target_id in self._list_effect_targets(player_id, card, params.get('target', 'target'), context):
            if not self._valid_player_id(target_id):
                continue
            dealt = self._settle_status_for_player(
                player_id, target_id, status, decay=decay, fill_from=fill_from, source_label=source_label,
            )
            results.append((target_id, int(dealt or 0)))
        if isinstance(after, list) and after:
            child_context = dict(context or {})
            child_context['last_damage'] = sum(dealt for _, dealt in results)
            self._run_effect_list(player_id, card, after, choice, child_context)
        if params.get('silent') or log is False:
            return
        if log:
            total = sum(dealt for _, dealt in results)
            self.log_msg(self._format_step_log(
                log,
                target=self.pn(results[0][0]) if results else '',
                source=self.pn(player_id),
                amount=total,
                count=len(results),
            ))

    def _settle_status_with_reduce(self, player_id, card, params, log, status, reduce_raw):
        """Round 31 / 批次 Z：旧 ``resolve_status_once`` 的实现体（整段搬过来）。

        只结算 ``stacks`` 点伤害并把层数减 ``reduce``（不是清零），默认战报是
        ``"{target}的{status}结算{amount}点并减少{N}层"``。``log: false`` 现在
        与其他步骤一样静音（旧实现把 ``log: false`` 当成"用默认战报"，是
        Round 31 顺手统一的偏差，见报告）。
        """

        status = str(status or 'fire')
        reduce_amount = self._eval_int(player_id, reduce_raw, card, 1)
        for target_id in self._resolve_targets(player_id, params.get('target', 'target')):
            if not self._valid_player_id(target_id):
                continue
            ps = self.players[target_id]
            attr = self._status_attr_field(status) or ''
            if attr == 'fire' or str(status).strip().lower() in ('burn', 'fire', '灼烧'):
                stacks = max(0, int(getattr(ps, 'fire', 0) or 0))
            elif attr == 'poison' or str(status).strip().lower() in ('poison', '中毒', 'p'):
                stacks = max(0, int(getattr(ps, 'poison', 0) or 0))
            else:
                stacks = max(0, int(self._get_status_count(target_id, status) or 0))
            dealt = 0
            if stacks > 0 and not self._is_status_immune(target_id):
                label = str(params.get('source_label') or params.get('source') or '')
                if attr == 'fire' or str(status).strip().lower() in ('burn', 'fire', '灼烧'):
                    dealt = self._deal_direct_damage(
                        target_id,
                        stacks,
                        label or '灼烧',
                        damage_type=DAMAGE_TYPE_MAGIC,
                        damage_tag=DAMAGE_TAG_FIRE,
                    )
                else:
                    dealt = self._deal_direct_damage(
                        target_id,
                        stacks,
                        label or self._status_log_label(status),
                        damage_type=DAMAGE_TYPE_MAGIC,
                    )
            if stacks > 0:
                # 伤害结算途中状态可能被清空/重置（如世界树之叶复活"清除所有效果"，
                # GB-210）：此时不得用结算前捕获的层数回写，否则清空的灼烧会复活。
                if attr == 'fire' or str(status).strip().lower() in ('burn', 'fire', '灼烧'):
                    current = max(0, int(getattr(ps, 'fire', 0) or 0))
                elif attr == 'poison' or str(status).strip().lower() in ('poison', '中毒', 'p'):
                    current = max(0, int(getattr(ps, 'poison', 0) or 0))
                else:
                    current = max(0, int(self._get_status_count(target_id, status) or 0))
                if current != stacks:
                    continue
                remaining = max(0, stacks - max(0, reduce_amount))
                if attr == 'fire':
                    ps.fire = remaining
                elif attr == 'poison':
                    ps.poison = remaining
                else:
                    self._remove_named_status_layers(target_id, status, max(0, reduce_amount))
                self._normalize_status_value(ps, status)
            if log is False or params.get('silent'):
                continue
            self.log_msg(
                self._format_step_log(
                    log, target=self.pn(target_id), amount=int(dealt or 0),
                    stacks=stacks, reduce=max(0, reduce_amount), count=int(dealt or 0),
                )
                or f"{self.pn(target_id)}的{self._status_log_label(status)}结算"
                   f"{int(dealt or 0)}点并减少{max(0, reduce_amount)}层"
            )

    def _atomic_direct_damage(self, player_id, card, params, log, choice, context):
        target_id = self._resolve_target(player_id, params.get('target', 'enemy'))
        if not self._valid_player_id(target_id):
            return
        # Round 55 / 批次 AS：默认值与 v2 运行时对齐（引擎路径以前是 1、运行时是 0，
        # 参数表一直标着 ⚠）。卡数据 166 处伤害步骤全都显式写 amount，改动无影响。
        amount = self._eval_int(player_id, params.get('amount', 0), card, 0)
        # Round 28（伤害族词汇表）：``source_text`` → ``source_name`` → ``label``
        # 三级回落与运行时分支对齐；都不写才回落到 ``source``（旧行为）与卡名。
        source = params.get('source_text') or params.get('source_name') or params.get('label')
        if source is None:
            source = params.get('source', card.name_cn if card else '效果')
        source = str(source)
        damage_type = params.get('damage_type')
        damage_tag = params.get('damage_tag')
        # ``hits`` lets one data step resolve several independent damage
        # instances (e.g. a 5-hit electric discharge that follows 子瓣), with
        # per-hit ``on_hit`` callbacks exactly like ``deal_damage``.
        hits = max(1, self._eval_int(player_id, params.get('hits', 1), card, 1))
        if params.get('inherit_extra_hits', params.get('use_card_extra_hits', False)) is True and card is not None:
            # Opt-in: a segment that should grow with the card's 子瓣/extra hits.
            hits = max(1, self._card_total_hits(card, hits))
        total = 0
        positive_hits = 0
        silent_damage = log is False or step_is_silent(None, params)
        for _ in range(hits):
            dealt = max(0, int(self._deal_direct_damage(
                target_id,
                amount,
                source,
                player_id,
                damage_type=damage_type,
                damage_tag=damage_tag,
                silent=silent_damage,
            ) or 0))
            total += dealt
            if dealt > 0:
                positive_hits += 1
        self._last_damage_value[target_id] = int(total)
        if isinstance(context, dict):
            context['last_damage'] = int(total)
            context['last_positive_hits'] = int(positive_hits)
            vars_dict = context.get('vars')
            if not isinstance(vars_dict, dict):
                vars_dict = {}
                context['vars'] = vars_dict
            vars_dict['last_damage'] = int(total)
            vars_dict['last_positive_hits'] = int(positive_hits)
        on_hit_once = params.get('on_hit_once')
        if total > 0 and isinstance(on_hit_once, list):
            child_context = dict(context or {})
            child_vars = dict(child_context.get('vars') or {})
            child_vars.update({'target_id': target_id, 'damage': int(total), 'last_damage': int(total)})
            child_context.update({
                'event': 'on_hit',
                'source_id': player_id,
                'target_id': target_id,
                'damage': int(total),
                'hit_count': max(1, int(positive_hits or 1)),
                'vars': child_vars,
            })
            self._run_effect_list(player_id, card, on_hit_once, choice, child_context)
        on_hit = params.get('on_hit')
        if total > 0 and isinstance(on_hit, list):
            for hit_index in range(max(1, int(positive_hits or 1))):
                child_context = dict(context or {})
                child_vars = dict(child_context.get('vars') or {})
                child_vars.update({
                    'target_id': target_id,
                    'damage': int(total),
                    'last_damage': int(total),
                    'hit_index': hit_index,
                })
                child_context.update({
                    'event': 'on_hit',
                    'source_id': player_id,
                    'target_id': target_id,
                    'damage': int(total),
                    'hit_index': hit_index,
                    'vars': child_vars,
                })
                self._run_effect_list(player_id, card, on_hit, choice, child_context)
        # Round 28：与运行时分支同一个日志开关（`silent`/`no_log`/`hide_log`
        # 与 `log: false` 等价），这一步自带的那行总结文案同样受它控制。
        if log is not False and not silent_damage and log:
            # A data-authored summary line, same contract as ``deal_damage``.
            self.log_msg(self._format_step_log(
                log, target=self.pn(target_id), source=self.pn(player_id),
                amount=int(total), damage=int(total),
            ))

    # Round 42 / 批次 AF：``lifesteal_damage`` 与 ``triangle_damage`` 已删除。
    #
    # 两者与 ``deal_damage`` 共用同一条攻击管线（``_modified_attack_damage`` +
    # ``deal_attack_damage`` + 精准旗标继承 + ``_last_damage_value``），差别只在
    # 结算后的附加动作，而这些都能用既有原子表达：
    #
    #   * 吸血 = ``deal_damage`` + ``health_op(mode:"heal", amount:floor(last_damage*ratio))``
    #     （``last_damage`` 取值形态读的正是上一步写进 ``_last_damage_value`` 的值）。
    #     为保证"反治疗"判定不退化，``_would_heal`` 同步认 ``health_op`` 的
    #     ``mode:"heal"``（见下面的实现）。
    #   * 三角 = ``deal_damage(amount: add(base, mul(per_stack, player_var(层数名))))``
    #     + 门控在 ``last_damage > 0``、上限用 ``compare`` 的 ``if_else`` +
    #     ``player_var_change(add, name:"三角形层数")``（``custom_vars`` 与
    #     ``triangle_stacks`` 的别名同步由 ``_sync_custom_var_alias`` 负责）。

    def _atomic_discard_choice_then_draw(self, player_id, card, params, log, choice, context):
        ps = self.players[player_id]
        discarded = False
        if choice and 'target_instance_id' in choice:
            target = ps.find_hand_card(choice['target_instance_id'])
            if target and self._card_selectable_by_action(target) and getattr(target, 'instance_id', None) != getattr(card, 'instance_id', None):
                ps.hand.remove(target)
                self._discard_card(ps, target)
                discarded = True
        ps.draw_cards(1)
        from gtn.rules.card_declarations import play_summary_declaration as _play_summary
        summary = _play_summary(card)
        if summary:
            self._log_card_play_summary(summary, player_id, discarded, 1 if discarded else 0)
            return
        self.log_msg(log or f"{self.pn(player_id)}抽1张牌")

    # Round 32 / 批次 AA：``coffee_gain_e`` 已并入
    # ``resource_op(resource:"e", delta:N, reset_coffee:true, card_heavy:1)``
    # （默认战报仍是"获得{n}E；本牌获得1层沉重"）。

    def _request_discount_copy_payload(self, player_id, card, params, log, choice, context):
        """``request(type:"discount_copy")`` 的实现体（旧 ``copy_choice_with_discount``）：
        复制选中的手牌并按 ``discount_e`` 打折（拟态）。"""

        ps = self.players[player_id]
        if not (choice and 'target_instance_id' in choice):
            return
        target = ps.find_hand_card(choice['target_instance_id'])
        if target is None or not self._card_selectable_by_action(target) or not ps.can_add_to_hand():
            return
        if card is not None and 'mimic_special_cost' in self._effective_card_flags(card) and not self._pay_mimic_special_cost(player_id, target, card):
            return
        copy_card = self._make_mimic_copy_card(target)
        default_discount = 0 if card is not None and 'mimic_special_cost' in self._effective_card_flags(card) else 1
        copy_card.mimic_discount = self._eval_int(player_id, params.get('discount_e', default_discount), card, default_discount)
        self._add_forced_copy_to_hand(player_id, copy_card)
        self._note_creative_mode_mana_pool(player_id, card, target)
        if log:
            self.log_msg(log)

    def _set_card_property_value(self, player_id, current_card, params, value):
        target_card = self._resolve_card_ref(player_id, params.get('card', {'ref': 'current_card'}), current_card)
        if target_card is None:
            return None
        prop = str(params.get('property', 'fusion_level'))
        if prop == 'cost_e':
            prop = 'cost_e_override'
        elif prop == 'cost_m':
            prop = 'cost_m_override'
        value = int(value)
        if prop in ('fusion_level', 'fission_level'):
            value = clamp_card_layer(value)
        elif prop == 'extra_hits':
            value = clamp_card_extra_hits(value)
        elif prop == 'power_value':
            value = clamp_card_power(value)
        elif prop == 'power_base':
            # 反馈 #346（三角形）：「此牌获得1层威力（非暂时）」需要写留存位——
            # 打出后 reset_card_after_play 回落 power_base，只写 power_value 会被清零。
            value = clamp_card_power(value)
        elif prop in ('mimic_discount', 'cost_e_override', 'cost_m_override', 'bonus_damage', 'return_to_hand_turns',
                      'held_turns', 'swift_value', 'magic_swift_value', 'heavy_value', 'temp_swift_value', 'temp_heavy_value', 'temp_magic_heavy_value'):
            value = max(0, value)
        elif prop in ('charge_value', 'hand_blind_turns', 'blind_level'):
            value = max(0, value)
        # Round 42 / 批次 AF：``play_count`` / ``equip_turns`` 是卡内计数器
        # （``card_counter`` 已删除），二者既被卡数据读取（``{"ref":"play_count"}``
        # / ``{"ref":"equip_turns"}`` 与 ``equip_turns`` 条件算子），又在
        # ``to_dict`` 里，所以补进属性白名单后就能用 ``card_prop_change`` 写。
        elif prop in ('play_count', 'equip_turns'):
            value = max(0, value)
        # Round 29：耐久（装备的 ``durability``）并入卡牌属性族——旧
        # ``gain_durability`` / ``lose_durability`` / ``set_durability`` 三个
        # 同形原子由此改为 ``card_prop_add`` / ``card_prop_set``（见
        # mod_spec_v2.REMOVED_ATOMIC_OPS）。耐久永不为负，与旧
        # ``lose_durability`` 的 ``max(0, ...)`` 钳位一致。
        elif prop == 'durability':
            value = max(0, value)
        # Round 10: property caps are declared by the card data (``property_caps``);
        # the built-in fallback covers definitions without a data resource.
        builtin_cap = self._card_property_cap(target_card, prop)
        if builtin_cap is not None:
            value = min(builtin_cap, value)
        if prop in ('fusion_level', 'fission_level', 'extra_hits', 'mimic_discount', 'cost_e_override', 'cost_m_override',
                    'bonus_damage', 'return_to_hand_turns', 'held_turns', 'swift_value', 'magic_swift_value', 'heavy_value',
                    'power_value', 'power_base', 'temp_swift_value', 'temp_heavy_value', 'temp_magic_heavy_value',
                    'charge_value', 'hand_blind_turns', 'blind_level', 'durability',
                    'play_count', 'equip_turns'):
            # 双加数体系：威力/裂变写入走路由（不灭标签的增量进基线），其余属性直写。
            if prop == 'power_value':
                apply_card_power_value(target_card, value, sync_flag=False)
                if value != 0:
                    target_card.instance_flags.add('power')
                    target_card.disabled_flags.discard('power')
                else:
                    target_card.instance_flags.discard('power')
                    target_card.disabled_flags.add('power')
            elif prop == 'power_base':
                # 留存位写入（反馈 #346）：基线抬高的同时同步当前显示值同量抬高，
                # 打出后 reset 回落基线时天然保留增量。
                prev_base = clamp_card_power(int(getattr(target_card, 'power_base', 0) or 0))
                target_card.power_base = clamp_card_power(value)
                delta = target_card.power_base - prev_base
                target_card.power_value = clamp_card_power(
                    int(getattr(target_card, 'power_value', 0) or 0) + delta,
                )
                if target_card.power_value != 0:
                    target_card.instance_flags.add('power')
                    target_card.disabled_flags.discard('power')
                else:
                    target_card.instance_flags.discard('power')
                    target_card.disabled_flags.add('power')
            elif prop == 'fission_level':
                apply_card_fission_level(target_card, value)
            else:
                setattr(target_card, prop, value)
            if prop == 'fusion_level':
                target_card.fusion_multiplier = float(value)
            elif prop == 'charge_value':
                if value > 0:
                    target_card.instance_flags.add('charge')
                    target_card.disabled_flags.discard('charge')
                else:
                    target_card.instance_flags.discard('charge')
                    target_card.disabled_flags.add('charge')
            elif prop == 'swift_value':
                if value > 0:
                    target_card.instance_flags.add('swift')
                    target_card.disabled_flags.discard('swift')
                else:
                    target_card.instance_flags.discard('swift')
                    target_card.disabled_flags.add('swift')
            elif prop == 'magic_swift_value':
                if value > 0:
                    target_card.instance_flags.add('magic_swift')
                    target_card.disabled_flags.discard('magic_swift')
                else:
                    target_card.instance_flags.discard('magic_swift')
                    target_card.disabled_flags.add('magic_swift')
            elif prop == 'heavy_value':
                if value > 0:
                    target_card.instance_flags.add('heavy')
                    target_card.disabled_flags.discard('heavy')
                else:
                    target_card.instance_flags.discard('heavy')
                    target_card.disabled_flags.add('heavy')
            elif prop == 'temp_swift_value':
                if value > 0:
                    target_card.instance_flags.add('temp_swift')
                    target_card.disabled_flags.discard('temp_swift')
                else:
                    target_card.instance_flags.discard('temp_swift')
                    target_card.disabled_flags.add('temp_swift')
            elif prop == 'temp_heavy_value':
                if value > 0:
                    target_card.instance_flags.add('temp_heavy')
                    target_card.disabled_flags.discard('temp_heavy')
                else:
                    target_card.instance_flags.discard('temp_heavy')
                    target_card.disabled_flags.add('temp_heavy')
            elif prop == 'temp_magic_heavy_value':
                if value > 0:
                    target_card.instance_flags.add('temp_magic_heavy')
                    target_card.disabled_flags.discard('temp_magic_heavy')
                else:
                    target_card.instance_flags.discard('temp_magic_heavy')
                    target_card.disabled_flags.add('temp_magic_heavy')
        else:
            # Round 69 / 批次 BH：未知属性名落 ``custom_vars``（模组自定义属性），
            # 与 ``_get_card_property_numeric_value`` / 取值表达式
            # ``{"ref":"card_property"}`` 的读侧回落配套；以前写出来是静默无效。
            target_card.custom_vars = getattr(target_card, 'custom_vars', {}) or {}
            target_card.custom_vars[prop] = int(value)
        return target_card

    def _get_card_property_numeric_value(self, target_card, prop):
        if prop in ('cost_e', 'cost_e_override'):
            value = target_card.cost_e_override if target_card.cost_e_override is not None else target_card.card_def.cost_e
        elif prop in ('cost_m', 'cost_m_override'):
            value = target_card.cost_m_override if target_card.cost_m_override is not None else target_card.card_def.cost_m
        else:
            value = getattr(target_card, prop, None)
            if value is None:
                # Round 69 / 批次 BH：引擎没有这个属性时读 ``custom_vars``
                # （模组自定义属性的唯一存放处）。
                custom_vars = getattr(target_card, 'custom_vars', None)
                value = custom_vars.get(prop) if isinstance(custom_vars, dict) else 0
        if value is None:
            return 0
        try:
            value = int(self._scalar_value(value, 0) or 0)
        except (TypeError, ValueError):
            value = 0
        # Round 10: property caps are declared by the card data (``property_caps``);
        # the built-in fallback covers definitions without a data resource.
        builtin_cap = self._card_property_cap(target_card, prop)
        if builtin_cap is not None:
            return min(builtin_cap, max(0, value))
        if prop == 'power_value':
            return clamp_card_power(value)
        return value

    def _atomic_card_prop_change(self, player_id, card, params, log, choice, context):
        """Round 31 / 批次 Z：卡牌属性写值族三合一。

        覆盖 ``card_prop_set``（``mode:"set"``，默认）/ ``card_prop_add``
        （``mode:"add"``）/ ``card_prop_mul``（``mode:"mul"``）。参数与
        ``player_prop_change`` 对齐：``mode`` + ``property``/``prop`` +
        ``value``/``amount``（乘法也认 ``multiplier``），``card`` 缺省当前牌。

        三段实现逐条搬过来（钳位、``power_value`` 上限、``fission_level`` 的
        ``multi_petal`` 双倍特例都保留），默认值也保持原样：

        * ``set`` 用 ``value``（默认 0），经 ``_set_card_property_value`` 钳位；
        * ``add`` 用 ``amount``，缺省回落 ``value``，先读当前值再相加；
        * ``mul`` 用 ``multiplier``，缺省回落 ``amount``/``value``（旧实现默认 1）。
        """

        mode = str(params.get('mode', 'set') or 'set').strip().lower()
        mode = {'=': 'set', 'set_to': 'set', 'assign': 'set', 'add': 'add', '+': 'add', '+=': 'add',
                'increase': 'add', 'mul': 'mul', 'multiply': 'mul', '*': 'mul', 'times': 'mul',
                'x': 'mul'}.get(mode, mode)
        if mode not in ('set', 'add', 'mul'):
            # Round 70 / 批次 BI：写错 mode 以前静默什么都不做。
            self._reject_unknown_enum('card_prop_change', 'mode', mode,
                                      {'set', 'add', 'mul'}, player_id, card)
            return
        if mode == 'set':
            value = self._eval_int(player_id, params.get('value', 0), card)
            target_card = self._set_card_property_value(player_id, card, params, value)
            if target_card is not None and log:
                self.log_msg(self._card_prop_change_log(log, player_id, target_card, params, value))
            return
        target_card = self._resolve_card_ref(player_id, params.get('card', {'ref': 'current_card'}), card)
        if target_card is None:
            return
        prop = str(params.get('property', params.get('prop', 'fusion_level')))
        if mode == 'mul':
            current = self._get_card_property_numeric_value(target_card, prop)
            multiplier = self._eval_int(
                player_id, params.get('multiplier', params.get('amount', params.get('value', 1))), card, 1,
            )
            value = current * multiplier
        else:
            current = self._get_card_property_numeric_value(target_card, prop)
            amount = self._eval_int(player_id, params.get('amount', params.get('value', 0)), card)
            if (
                prop == 'fission_level'
                and self._card_has_flag(card, 'multi_petal_base')
                and 'multi_petal' in getattr(card, 'setup_modifiers', set())
                and int(amount) == 1
            ):
                amount = 2
            value = current + amount
        self._set_card_property_value(player_id, card, {'card': params.get('card', {'ref': 'current_card'}), 'property': prop}, value)
        if log:
            self.log_msg(self._card_prop_change_log(
                log, player_id, target_card, params, multiplier if mode == 'mul' else amount, prop,
            ))

    def _card_prop_change_log(self, log, player_id, target_card, params, amount, prop=''):
        """Round 46 / batch AJ：``card_prop_change`` 的 ``log`` 也走模板渲染。

        模板里可以写 ``{target}``（被写那张牌的持有者）/``{source}``/``{name}``/
        ``{amount}``/``{count}``/``{property}``；**没有花括号的字符串原样返回**，
        所以历史数据的战报逐字不变（引擎两个写值分支共用这一处）。
        """
        if not isinstance(log, str) or '{' not in log:
            return log
        owner_id, _zone_name, _card_obj = self._find_card_location(target_card)
        if not self._valid_player_id(owner_id):
            owner_id = player_id
        return self._format_step_log(
            log,
            target=self.pn(owner_id),
            source=self.pn(player_id),
            name=getattr(target_card, 'name_cn', '') or '',
            card=getattr(target_card, 'name_cn', '') or '',
            amount=amount,
            count=amount,
            property=str(prop or params.get('property', params.get('prop', '')) or ''),
        )

    def _atomic_card_prop_add_to_zone(self, player_id, card, params, log, choice, context):
        """Add a numeric card property to every matching card of one zone.

        Generic bulk counterpart of :meth:`_atomic_card_prop_add`: mods use it
        for "every card in your hand gains N layers of X" effects. ``count``
        limits how many cards are affected (``random`` picks a random sample),
        ``card_type`` filters by card type, and ``tag`` adds the flag that makes
        the client show the layer badge next to the card.

        Round 14 / batch 2: ``zones``（多区）与 ``add_tag_to_zone`` 完全对齐，
        未知区域显式报错（以前会被静默跳过）；``silent``/``no_log``/``log:false``
        与同族 op 一样能压掉默认战报（以前只有 ``log`` 能覆盖）；``target`` 走统一
        选择器解析。
        """
        target_ids = self._step_target_ids(player_id, card, params, context, op='card_prop_add_to_zone')
        zone_names = self._step_zone_names(params, op='card_prop_add_to_zone', default='hand')
        if not target_ids or not zone_names:
            return
        silent = self._step_silent(params, log)
        prop = str(params.get('property') or params.get('prop') or '')
        if not prop:
            return
        # Round 70 / 批次 BI：``mode`` 写错以前静默当 "add"。
        if self._reject_unknown_enum(
            'card_prop_add_to_zone', 'mode',
            str(params.get('mode') or params.get('write') or 'add'),
            {'add', 'add_to', 'set', 'set_to', 'max', 'at_least'},
            player_id, card,
        ):
            return
        amount = self._eval_int(player_id, params.get('amount', params.get('value', 0)), card, 0)
        card_type = str(params.get('card_type', '') or '').strip().lower()
        raw_tag = str(params.get('tag', '') or '').strip()
        tag = normalize_card_flag(raw_tag) if raw_tag else ''
        count_param = params.get('count')
        for target_id in target_ids:
            ps = self.players[target_id]
            zone = [
                candidate
                for zone_name in zone_names
                for candidate in self._player_zone_cards(ps, zone_name)
            ]
            candidates = [
                candidate for candidate in list(zone or [])
                if candidate is not None
                and (not card_type or str(getattr(candidate, 'card_type', '') or '') == card_type)
                and (params.get('require_selectable') is False or self._card_selectable_by_action(candidate))
            ]
            if count_param is not None and str(count_param).strip() not in ('', 'all', '全部'):
                limit = max(0, self._eval_int(player_id, count_param, card, 0))
                if limit and len(candidates) > limit:
                    candidates = random.sample(candidates, limit) if params.get('random') else candidates[:limit]
            changed = 0
            for candidate in candidates:
                current = self._get_card_property_numeric_value(candidate, prop)
                mode = str(params.get('mode') or params.get('write') or 'add').strip().lower()
                if mode in ('max', 'at_least'):
                    # "raise to at least N" style writes (e.g. blind a card for
                    # one turn without lowering a longer blind).
                    new_value = max(current, amount)
                elif mode in ('set', 'set_to'):
                    new_value = amount
                else:
                    new_value = current + amount
                self._set_card_property_value(
                    player_id,
                    card,
                    {'card': {'ref': 'card_instance', 'instance_id': candidate.instance_id}, 'property': prop},
                    new_value,
                )
                if tag:
                    candidate.instance_flags.add(tag)
                    candidate.disabled_flags.discard(tag)
                changed += 1
            if changed <= 0 or silent:
                continue
            default_log = (
                f"{self.pn(player_id)}使{self.pn(target_id)}的{changed}张牌获得"
                f"{self._card_flag_log_text(tag) if tag else prop}"
            )
            self.log_msg(
                self._format_step_log(
                    log,
                    target=self.pn(target_id),
                    count=changed,
                    amount=amount,
                    tag=self._card_flag_log_text(tag) if tag else '',
                    property=prop,
                ) or default_log
            )

    # Round 31 / 批次 Z：``toggle_tag_in_zone`` 已并入
    # ``add_tag_to_zone(mode:"toggle")``（``target``/``zone``/``tag`` 参数同名同义，
    # 显式写 ``target`` 即与旧默认 ``target`` 一致）。

    # Round 41 / 批次 AE-5：``card_damage_multiply`` 已删除——它就是
    # ``card_prop_change(mode:"mul", property:"fusion_level", multiplier:N)``
    # （同一张 ``_set_card_property_value`` 钳位路径），旧名进
    # ``mod_spec_v2.REMOVED_ATOMIC_OPS``，写出来是显式报错。

    # Round 31 / 批次 Z：``clear_tags`` 已并入 ``add_tag(mode:"clear")``。

    def _atomic_equipment_prop_change(self, player_id, card, params, log, choice, context):
        """Round 51 / 批次 AO：``equipment_prop_set`` / ``equipment_prop_add`` 合并。

        ``mode`` 选 ``set``（默认，旧 ``equipment_prop_set``）或 ``add``
        （旧 ``equipment_prop_add``），与 ``card_prop_change`` /
        ``player_prop_change`` / ``player_stat_change`` 同形。两段实现逐条搬进来，
        默认值、装备引用解析与战报口径**一个字没改**：

        * ``set``：``value``（默认 0）走 ``_eval_int``，写入口
          ``_set_equipment_property_value``；返回的装备不是 None 才播报；
        * ``add``：先 ``_resolve_equipment_ref``（拿不到就整体不生效），
          读当前属性值再加 ``amount``（默认 0），写回后播报。

        ``equipment`` 默认 ``{"ref": "current_equipment"}``，``property`` 默认
        ``turns_equipped``——都与旧实现一致。
        """

        mode = str(params.get('mode', params.get('op_mode', 'set')) or 'set').strip().lower()
        mode = {
            '=': 'set', 'assign': 'set', 'set_to': 'set', 'write': 'set',
            '+': 'add', '+=': 'add', 'increase': 'add',
        }.get(mode, mode)
        if self._reject_unknown_enum('equipment_prop_change', 'mode', mode,
                                     {'set', 'add'}, player_id, card):
            return
        if mode == 'add':
            eq = self._resolve_equipment_ref(
                player_id, params.get('equipment', {'ref': 'current_equipment'}), card
            )
            if eq is None:
                return
            prop = str(params.get('property', 'turns_equipped'))
            current = self._get_equipment_property_value(eq, prop)
            value = current + self._eval_int(player_id, params.get('amount', 0), card)
            self._set_equipment_property_value(player_id, card, params, value)
            if log:
                self.log_msg(log)
            return
        if mode != 'set':
            return
        value = self._eval_int(player_id, params.get('value', params.get('amount', 0)), card)
        eq = self._set_equipment_property_value(player_id, card, params, value)
        if eq is not None and log:
            self.log_msg(log)

    def _atomic_player_prop_change(self, player_id, card, params, log, choice, context):
        """Round 29 / 批次 X：玩家属性写值的"设为 / 增加"两条合并成一条。

        ``mode`` 选 ``set``（默认）或 ``add``；``property``/``prop`` 选属性名，
        ``value``/``amount`` 给数值。两段实现逐条搬过来，因此口径保持原样：

        * ``set`` 用 ``value``（默认 0）经 ``_eval_int`` 求值后直接写入；
        * ``add`` 用 ``amount``，缺省回落到 ``value``，读取时带
          ``include_suppressed=True``（状态免疫期间照常累加，见
          ``tests/test_status_immunity_application.py``），再写回。

        ``target`` 默认 ``self``，与两条旧实现一致。
        """
        mode = str(params.get('mode', 'set') or 'set').strip().lower()
        mode = {'=': 'set', 'set_to': 'set', 'assign': 'set',
                '+': 'add', '+=': 'add', 'increase': 'add'}.get(mode, mode)
        if mode not in ('set', 'add'):
            # Round 70 / 批次 BI：写错 mode 以前静默什么都不做。
            self._reject_unknown_enum('player_prop_change', 'mode', mode,
                                      {'set', 'add'}, player_id, card)
            return
        prop = str(params.get('property') or params.get('prop', 'health'))
        if mode == 'add':
            amount = self._eval_int(player_id, params.get('amount') or params.get('value', 0), card)
            for tid in self._resolve_targets(player_id, params.get('target', 'self')):
                current = self._get_player_property_value(tid, prop, include_suppressed=True)
                if self._set_player_property_value(tid, prop, current + amount) is not None and log:
                    self.log_msg(log)
            return
        value = self._eval_int(player_id, params.get('value', 0), card)
        for tid in self._resolve_targets(player_id, params.get('target', 'self')):
            if self._set_player_property_value(tid, prop, value) is not None and log:
                self.log_msg(log)

    # Round 31 / 批次 Z：``player_prop_set`` / ``player_prop_add`` 两个兼容垫片
    # 已删除（``player_prop_change(mode=...)`` 是唯一实现）。

    # Round 40 / 批次 AE-4：``discard_hand_by_paid_e``（风的"按本牌实际花费 E
    # 批量弃手牌"专用原子）已删除，能力下沉成通用批量移动 —— 数据写
    # ``move_card(mode:"batch", source_zone:"hand", target_zone:"discard",
    # filter:{max_cost_e:…, exclude_error:true}, count_as_active_discard:true)``
    # （见 :meth:`_move_card_batch_zone_payload` 与
    # ``mod_spec_v2.REMOVED_ATOMIC_OPS["discard_hand_by_paid_e"]``）。

    def _atomic_snapshot(self, player_id, card, params, log, choice, context):
        """Round 33 / 批次 AB 的 ``snapshot`` 伞；**Round 52 / 批次 AP 把
        ``restore`` 也并了进来**——现在同一张表里用 ``action`` 分存 / 取：

        * ``action:"save"``（缺省，旧 ``snapshot``）：``card_props`` 一档，
          把区域里每张牌的某个属性原值记进 ``store``
          （``_snapshot_card_props_payload``）；
        * ``action:"load"``（旧 ``restore``，三段实现逐字保留）：
          ``card_props``（还原 ``save`` 记下的属性，参数 ``store``/``property``/
          ``clear``）、``match_start``（``target``/``extra_self_e_loss``/
          ``exclude_self``）、``turn_start``（同上）。

        ``action`` 缺省时按 ``mode`` 推断：``match_start``/``turn_start`` 只有"取"
        这一档（老 ``restore`` 数据不带 ``action``），其余按 ``save`` 处理——
        老数据的参数面因此一个字没变。
        """

        mode = str(params.get('mode') or '').strip().lower()
        action = str(params.get('action') or '').strip().lower()
        if not action:
            action = 'load' if mode in (
                'match_start', 'match', 'match_start_stats',
                'turn_start', 'turn', 'turn_start_stats',
            ) else 'save'
        action = {
            'store': 'save', 'write': 'save', 'record': 'save', 'capture': 'save',
            'read': 'load', 'apply': 'load', 'restore': 'load', 'recover': 'load',
        }.get(action, action)
        if action == 'save':
            if mode in ('', 'card_props', 'card', 'props'):
                return self._snapshot_card_props_payload(player_id, card, params, log, choice, context)
            raise V2ZoneError(f"snapshot(action:'save') 只认 mode=card_props，收到 {mode!r}")
        if action == 'load':
            if mode in ('match_start', 'match', 'match_start_stats'):
                return self._restore_match_start_payload(player_id, card, params, log, choice, context)
            if mode in ('turn_start', 'turn', 'turn_start_stats'):
                return self._restore_turn_start_payload(player_id, card, params, log, choice, context)
            if mode in ('', 'card_props', 'card', 'props'):
                return self._restore_card_props_payload(player_id, card, params, log, choice, context)
            raise V2ZoneError(
                f"snapshot(action:'load') 只认 mode=card_props/match_start/turn_start，收到 {mode!r}"
            )
        raise V2ZoneError(f"snapshot 只认 action=save/load，收到 {action!r}")

    def _restore_turn_start_payload(self, player_id, card, params, log, choice, context):
        # 安卡（平衡 2026-10-07）：H/E/M+状态回退到各自上个自己回合开始。
        # 「所有玩家」默认不含阵亡玩家（描述规范 §3）——本效果不复活。
        extra_self_e_loss = self._eval_int(player_id, params.get('extra_self_e_loss', 0), card)
        for tid in self._resolve_targets(player_id, params.get('target', 'self')):
            if params.get('exclude_self') and tid == player_id:
                continue
            if int(getattr(self.players[tid], 'health', 0) or 0) <= 0:
                continue
            self._restore_turn_start_snapshot(
                tid,
                extra_self_e_loss if tid == player_id else 0,
                use_previous=(tid == int(self.current_player)),
            )
            self.log_msg(f"{self.pn(tid)}回到自己上个回合开始时的状态")
        if log:
            self.log_msg(log)

    def _restore_match_start_payload(self, player_id, card, params, log, choice, context):
        extra_self_e_loss = self._eval_int(player_id, params.get('extra_self_e_loss', 0), card)
        for tid in self._resolve_targets(player_id, params.get('target', 'self')):
            if params.get('exclude_self') and tid == player_id:
                continue
            self._restore_match_start_snapshot(tid, extra_self_e_loss if tid == player_id else 0)
            if int(getattr(self.players[tid], 'health', 0) or 0) > 0:
                self.log_msg(f"{self.pn(tid)}回到对局开始时的状态")
        if log:
            self.log_msg(log)

    # Round 43 / 批次 AG：``counter_pending_attack_damage``（盐式"按待结算攻击的
    # 第一段伤害反弹"）已删除。反弹的输入量就在响应上下文里——``_run_v2_card_event``
    # 把 ``extra_context`` 原样并进 ``context['vars']``（含 ``first_hit_damage`` /
    # ``first_damage`` / ``incoming_damage_parts``），所以数据侧能直接读：
    #   {"op":"if_else",
    #    "condition":{"op":"compare","a":{"op":"var","name":"first_hit_damage"},
    #                 "operator":">","b":0},
    #    "then":[{"op":"direct_damage","target":"target",
    #             "amount":{"op":"ceil","value":{"op":"mul","a":0.6,
    #                       "b":{"op":"var","name":"first_hit_damage"}}},
    #             "damage_type":"physical","source_text":"盐"}]}
    # 直伤管线的落点 ``_last_damage_value`` 与 ``context['last_damage']`` 由
    # ``direct_damage`` 自己写，与旧实现逐字一致（desert_cards_addition:salt 的
    # 卡数据已按此改写）。

    # Round 32 / 批次 AA：``lose_health`` 已并入 ``health_op(mode:"lose")``
    # （实现整段搬进 ``_atomic_health_op``，含无敌分支与 ``_check_game_over``）。

    def _equipment_op_destroy_payload(self, player_id, card, params, log, choice, context):
        # Round 33 / 批次 AC：``equipment_op(mode:"destroy")`` 的实现体（旧
        # ``destroy_equipment``；内部 ``mode``=choice/random/all/self 由伞的
        # ``pick`` 参数喂进来）。
        """Round 29 + Round 31：摧毁装备族的唯一实现。

        覆盖 ``destroy_equipment``（运行时原生薄封装）/ ``destroy_random_equip`` /
        ``destroy_all_equip`` / ``destroy_all_field_equip``（Round 29）以及
        ``destroy_equipment_choice_or_first`` / ``destroy_self_equipment`` /
        ``destroy_current_equipment`` / ``destroy_all_destroyable_equipment``
        （Round 31 / 批次 Z）：

        * ``mode`` 选 ``choice``（默认，拆"玩家点选的那件 / 数据点名的
          ``equipment``·``card`` 引用 / 第一件"）、``random``（随机拆 1 件）、
          ``all``（拆光）或 ``self``（拆"这张牌自己挂着的那件装备"，即旧
          ``destroy_self_equipment`` 与 ``destroy_current_equipment`` 的并集：
          先按实例 id 全场找，再回落 ``_find_equipment_for_card``）；
        * ``scope`` 选 ``target``（默认）或 ``field``（全场每名玩家）；
          ``mode:"all"`` 的 ``target`` 支持集合选择器（旧
          ``destroy_all_destroyable_equipment`` 的 ``target:"both"``）；
        * ``filter`` 写 ``destroyable`` / ``destructible`` 时跳过
          ``indestructible``（旧 ``destroy_all_destroyable_equipment`` 的过滤，
          在 ``field`` 域也生效）；
        * ``record_count: true`` 把摧毁件数写进 ``context`` 的
          ``last_destroyed_equipment_count``（含 ``vars``，旧
          ``destroy_all_destroyable_equipment`` 的记账）；
        * ``source`` 覆盖"摧毁者"（旧 ``destroy_self_equipment`` 的可选来源），
          缺省与同族一致是本步的玩家。

        四段实现逐条搬过来：``choice`` 先看 ``choice.target_instance_id``，再看
        ``equipment`` 引用（实例 id / ``_resolve_equipment_ref`` 认的写法），最后
        回落到第一件；``random`` / ``all`` 在 ``target`` 域先按 ``indestructible``
        过滤（旧 ``destroy_random_equip`` / ``destroy_all_equip`` 的写法），
        ``field`` 域不过滤、直接交给 ``_destroy_equipment`` 判定（旧
        ``destroy_all_field_equip`` 的写法——护甲/装备保护照常抵消），因此战报
        与"抵消"行为逐字一致。
        """
        mode = str(params.get('mode', 'choice') or 'choice').strip().lower()
        mode = {
            'one': 'random', 'single': 'random', 'random_one': 'random', 'pick': 'random',
            'every': 'all', 'destroy_all': 'all',
            'first': 'choice', 'chosen': 'choice', 'selected': 'choice', 'target': 'choice',
            'self': 'self', 'current': 'self', 'this': 'self', 'attached': 'self',
            'self_equipment': 'self', 'current_equipment': 'self',
        }.get(mode, mode)
        if mode not in ('choice', 'random', 'all', 'self'):
            return
        filter_value = str(params.get('filter', '') or '').strip().lower()
        destroyable_only = filter_value in ('destroyable', 'destructible', 'not_indestructible', 'breakable')
        record_count = params.get('record_count') is True or params.get('record') is True
        source_id = player_id
        if params.get('source') is not None:
            try:
                resolved_source = int(self._resolve_target(player_id, params.get('source')))
            except (TypeError, ValueError):
                resolved_source = player_id
            if self._valid_player_id(resolved_source):
                source_id = resolved_source
        destroyed_count = 0
        if mode == 'self':
            owner_id, eq = self._find_equipment_owner_of_card(player_id, card)
            if eq is not None and self._destroy_equipment(owner_id, eq, check_protection=False, source_id=source_id):
                # 设计 2026-09-29：on_play 里自毁的装备牌（魔法盐0充能等）——
                # 打一轮标记，出牌后置的 root 自动装回要跳过这一张。
                # GB-299/384/333：只在「本牌打出结算」里才打标记。装备触发
                # （椰子等）自毁时打的标记会残留在弃牌堆的实例上，二次打出
                # 会被误判成「已自毁」而跳过装备——白扣费用还装不上。
                if card is not None and str((context or {}).get('current_event') or '') == 'on_play':
                    card.__dict__['_equipment_destroyed_this_play'] = True
                if log:
                    self.log_msg(log)
            return
        scope = str(params.get('scope', 'target') or 'target').strip().lower()
        if scope in ('field', 'board', 'both', 'all', 'everyone', 'all_players'):
            scope = 'field'
        if scope == 'field':
            player_ids = [index for index in range(len(self.players))]
        else:
            # 标量选择器保持"只动一名玩家"的旧语义；只有显式集合选择器
            # （``both`` / ``play_targets`` …）才展开——旧
            # ``destroy_all_destroyable_equipment`` 的 ``target:"both"`` 正是要这个。
            player_ids = self._resolve_step_targets(
                player_id, card, params.get('target', 'enemy'), context,
            )
            if not player_ids:
                return
        for pid in player_ids:
            if mode == 'choice':
                eq = self._destroy_equipment_choice_target(pid, card, params, choice)
                if eq is None:
                    # GB-386：选择摧毁找不到目标装备（目标没装备 / AI 答了
                    # 无效实例）时不再静默——没有自定义 log 就补一条兜底战报，
                    # 与旧版 _effect_sewage 的「但没有可摧毁的装备」同口径。
                    self.log_msg(log or f"{self.pn(player_id)}没有可摧毁的装备")
                    continue
                eq_name = eq.card_def.name_cn
                if self._destroy_equipment(pid, eq, source_id=source_id):
                    destroyed_count += 1
                    self.log_msg(log or f"{self.pn(player_id)}摧毁了{self.pn(pid)}的{eq_name}")
                else:
                    # GB-386：装备保护/不可摧毁抵消摧毁时也留一条记录。
                    self.log_msg(log or f"{self.pn(pid)}的{eq_name}未被摧毁（装备保护）")
                continue
            if scope == 'field' and not destroyable_only:
                candidates = list(self.players[pid].equipment)
            else:
                candidates = [
                    eq for eq in self.players[pid].equipment
                    if 'indestructible' not in eq.card_instance.flags
                ]
            if not candidates:
                continue
            if mode == 'random':
                candidates = [random.choice(candidates)]
            for eq in candidates:
                eq_name = eq.card_def.name_cn
                if self._destroy_equipment(pid, eq, source_id=source_id):
                    destroyed_count += 1
                    self.log_msg(log or f"{self.pn(player_id)}摧毁了{self.pn(pid)}的{eq_name}")
                elif log:
                    self.log_msg(log)
        if record_count and isinstance(context, dict):
            context['last_destroyed_equipment_count'] = destroyed_count
            vars_obj = context.setdefault('vars', {})
            if isinstance(vars_obj, dict):
                vars_obj['last_destroyed_equipment_count'] = destroyed_count

    def _exile_equipment_instance(self, owner_id: int, eq, source_id=None) -> bool:
        """强制放逐一件装备：不吃护甲/装备保护/不可摧毁（放逐的身份就是
        无视这些），仍跑衍生清理与摧毁事件，卡牌一律进放逐区。"""
        if eq is None or not self._valid_player_id(owner_id):
            return False
        ps = self.players[owner_id]
        self._cleanup_equipment_derived_effects(owner_id, eq, run_destroy_event=True)
        if eq in ps.equipment:
            ps.equipment.remove(eq)
        self._put_card_in_exile(owner_id, eq.card_instance)
        self._refresh_equipment_derived_player_flags(owner_id)
        self._refresh_hand_limit_bonuses()
        self._note_achievement_equipment_count(owner_id)
        self._dispatch_card_event(
            'equipment_destroyed',
            owner_id if source_id is None else source_id,
            eq.card_instance,
            target_id=owner_id,
            equipment=eq,
            equipment_owner_id=owner_id,
        )
        return True

    def _equipment_op_exile_payload(self, player_id, card, params, log, choice, context):
        """``equipment_op(mode:"exile")``：放逐装备族（新开局规则配套原子）。

        与 ``destroy`` 同构的 ``mode``：``choice``（默认，点选 / ``equipment``
        引用 / 第一件）、``random``、``all``、``self``（这张牌挂着的那件）。
        放逐无视护甲、装备保护与不可摧毁标记。
        """
        mode = str(params.get('mode', 'choice') or 'choice').strip().lower()
        mode = {
            'one': 'random', 'single': 'random', 'pick': 'random',
            'every': 'all',
            'first': 'choice', 'chosen': 'choice', 'selected': 'choice', 'target': 'choice',
            'self': 'self', 'current': 'self', 'this': 'self', 'attached': 'self',
        }.get(mode, mode)
        if mode not in ('choice', 'random', 'all', 'self'):
            return
        source_id = self._resolve_target(player_id, params.get('source')) if params.get('source') else None
        exiled_count = 0
        if mode == 'self':
            owner_id, eq = self._find_equipment_owner_of_card(player_id, card)
            if eq is not None and self._exile_equipment_instance(owner_id, eq, source_id=source_id):
                self.log_msg(log or f"{self.pn(owner_id)}的{eq.card_def.name_cn}被放逐")
                exiled_count += 1
        else:
            target_expr = params.get('target', params.get('owner', 'enemy'))
            try:
                player_ids = self._resolve_step_targets(player_id, card, target_expr, context)
            except TypeError:
                player_ids = [self._resolve_target(player_id, target_expr)]
            for pid in player_ids:
                if not self._valid_player_id(pid):
                    continue
                if mode == 'all':
                    for eq in list(self.players[pid].equipment):
                        if self._exile_equipment_instance(pid, eq, source_id=source_id):
                            self.log_msg(log or f"{self.pn(pid)}的{eq.card_def.name_cn}被放逐")
                            exiled_count += 1
                    continue
                eq = self._destroy_equipment_choice_target(pid, card, params, choice)
                if eq is None and mode == 'random' and self.players[pid].equipment:
                    eq = random.choice(list(self.players[pid].equipment))
                if eq is not None and self._exile_equipment_instance(pid, eq, source_id=source_id):
                    self.log_msg(log or f"{self.pn(pid)}的{eq.card_def.name_cn}被放逐")
                    exiled_count += 1
        if params.get('record_count') and isinstance(context, dict):
            context['last_exiled_equipment_count'] = exiled_count
            vars_obj = context.setdefault('vars', {})
            if isinstance(vars_obj, dict):
                vars_obj['last_exiled_equipment_count'] = exiled_count

    def _find_equipment_owner_of_card(self, player_id, card):
        """``mode:"self"`` 的选件：先按实例 id 全场找，再回落当前玩家。

        旧 ``destroy_current_equipment`` 全场按 ``instance_id`` 找，
        ``destroy_self_equipment`` 用 ``_find_equipment_for_card``（只看自己）；
        合并后先做全场精确匹配，两者对同一张装备牌给出同一件装备。
        """

        instance_id = getattr(card, 'instance_id', None)
        if instance_id is not None:
            for owner_id, owner_state in enumerate(self.players):
                for eq in list(getattr(owner_state, 'equipment', []) or []):
                    if getattr(getattr(eq, 'card_instance', None), 'instance_id', None) == instance_id:
                        return owner_id, eq
        eq = self._find_equipment_for_card(player_id, card)
        if eq is not None:
            return player_id, eq
        return player_id, None

    def _destroy_equipment_choice_target(self, owner_id, card, params, choice):
        """``destroy_equipment(mode:"choice")`` 的选件口径（合并前的两套合一）。

        优先级：玩家点选（``choice.target_instance_id``）→ 数据点名的
        ``equipment``/``card`` 引用（实例 id 或 ``_resolve_equipment_ref`` 的写法）→
        该玩家的第一件装备。``require_selection: true`` 时不回落到第一件。
        """
        ps = self.players[owner_id]
        if isinstance(choice, dict) and choice.get('target_instance_id') is not None:
            eq = ps.find_equipment(choice.get('target_instance_id'))
            if eq is not None:
                return eq
        raw = params.get('equipment')
        if raw is None:
            raw = params.get('card')
        if raw is not None:
            if isinstance(raw, EquipmentInstance):
                return raw
            try:
                instance_id = int(raw)
            except (TypeError, ValueError):
                instance_id = None
            if instance_id is None and isinstance(raw, dict) and raw.get('op'):
                try:
                    instance_id = int(self._eval_int(owner_id, raw, card, 0))
                except (TypeError, ValueError):
                    instance_id = None
            if instance_id is not None:
                eq = ps.find_equipment(instance_id)
                if eq is not None:
                    return eq
            eq = self._resolve_equipment_ref(owner_id, raw, card)
            if eq is not None:
                return eq
        if params.get('require_selection'):
            return None
        return ps.equipment[0] if ps.equipment else None

    # Round 31 / 批次 Z：``destroy_all_destroyable_equipment`` 已并入
    # ``destroy_equipment(mode:"all", filter:"destroyable", record_count:true)``
    # （``target`` 缺省要显式写 ``"both"`` 才与旧默认一致）。

    # Round 42 / 批次 AF：``activate_corruption`` 已删除——它做的就是
    # "把当前牌对应的装备的 ``corruption_active`` 置真"，而同一个 setter
    # （``_set_equipment_property_value`` 的 ``corruption_active`` 分支）已经由
    # ``equipment_prop_set`` 这条既有 op 覆盖（默认 ``equipment`` 引用
    # ``current_equipment`` 与旧实现的 ``_find_equipment_for_card`` 同解）。
    # 旧名进 ``REMOVED_ATOMIC_OPS``，替代写法带完整 JSON。

    def _atomic_health_op(self, player_id, card, params, log, choice, context):
        """Round 32 / 批次 AA：生命族六合一。

        覆盖 ``heal`` / ``lose_health`` / ``set_health`` / ``swap_health`` /
        ``on_fatal_set_health_exile`` / ``on_fatal_invincible_then_die``：
        ``mode`` 选 ``heal``（默认）/ ``lose`` / ``set`` / ``swap`` / ``fatal``，
        ``fatal`` 再用 ``kind`` 选 ``exile`` / ``invincible_die``。

        六段旧实现逐条搬进来，默认值、钳位与默认战报逐字保留：

        * ``heal``：目标走 ``_list_effect_targets``（集合 / 广域选择器照常展开），
          数值走 ``PlayerState.heal`` —— ``heal_block`` 减半并消耗一层、
          ``_heal_callback``、上限 ``base_max_health`` 都在那里，原子本身不重复
          实现；战报按**实际回复量**，``log_positive_only`` 与
          ``silent``/``no_log``/``log:false`` 静音，未回复时默认播报"未回复生命"。
        * ``lose``：无视护甲的失去生命，保留无敌免疫分支、成就记账、
          ``_bio_stem_cell_after_health_loss``、``_record_damage``、世界树检查与
          ``_check_game_over``（触发时点与旧实现一致）。
        * ``set``：``max(0, min(amount, max_health))`` 上限截断 + 成就记账。
        * ``swap``：两名玩家互换生命值，不钳位（旧实现就是直接赋值）。
        * ``fatal``：**被动声明**，只点灯 / 播报；真正的触发在
          ``_check_yggdrasil``（``exile``）与 ``_check_yggdrasil`` 的绷带分支
          （``invincible_die``），与旧 ``on_fatal_*`` 原子完全一致。
        """

        raw_mode = str(params.get('mode') or '').strip().lower()
        kind = str(params.get('kind') or '').strip().lower()
        if not raw_mode and kind in ('exile', 'invincible_die', 'bandage', 'die', 'invincible'):
            raw_mode = 'fatal'
        mode = raw_mode or 'heal'
        # Round 70 / 批次 BI：``mode`` 写错以前静默什么都不做。
        if self._reject_unknown_enum(
            'health_op', 'mode', mode,
            {'heal', 'heal_health', 'gain_health', 'recover',
             'lose', 'lose_health', 'losehealth',
             'set', 'set_health', 'sethealth',
             'swap', 'swap_health', 'swaphealth',
             'fatal', 'on_fatal', 'death'},
            player_id, card,
        ):
            return

        if mode in ('lose', 'lose_health', 'losehealth'):
            amount = max(0, self._eval_int(player_id, params.get('amount', 0), card))
            source_id = self._resolve_target(player_id, params.get('source', 'self'))
            source = str(params.get('source_text', getattr(card, 'name_cn', '效果')))
            for tid in self._resolve_targets(player_id, params.get('target', 'self')):
                if not (0 <= tid < len(self.players)) or amount <= 0:
                    continue
                ps = self.players[tid]
                if ps.invincible:
                    self._record_achievement_damage_output(source_id, amount)
                    self.log_msg(f"{self.pn(tid)}无敌，免疫{source}伤害")
                    continue
                old_health = ps.health
                ps.health -= amount
                self._apply_shield_clamp_to_health(ps, tid, old_health)
                health_lost = max(0, int(old_health or 0) - max(0, int(ps.health or 0)))
                self._bio_stem_cell_after_health_loss(tid, health_lost)
                self._note_achievement_health(tid)
                self._record_damage(tid, amount, source_id)
                # 反馈 #178：``health_op(mode:"lose")`` 是「失去生命」——不受护甲/减伤影响，
                # 战报也不该写成「受到…伤害」，否则玩家会以为它是一段无视护甲的伤害。
                self.log_msg(log or f"{self.pn(tid)}因{source}失去{amount}H（H={ps.health}）")
                self._check_yggdrasil(tid)
            self._check_game_over()
            return

        if mode in ('set', 'set_health', 'sethealth'):
            amount = self._eval_int(player_id, params.get('amount', params.get('value', 60)), card, 60)
            for target_id in self._resolve_targets(player_id, params.get('target', 'self')):
                if 0 <= target_id < len(self.players):
                    self.players[target_id].health = max(0, min(amount, self.players[target_id].max_health))
                    self._note_achievement_health(target_id)
                    if log is False:
                        continue
                    self.log_msg(self._format_step_log(
                        log or f"{self.pn(target_id)}血量设为{amount}",
                        target=self.pn(target_id),
                        source=self.pn(player_id),
                        amount=amount,
                    ))
            return

        if mode in ('swap', 'swap_health', 'swaphealth'):
            t1 = self._resolve_target(player_id, params.get('target1', 'self'))
            t2 = self._resolve_target(player_id, params.get('target2', 'enemy'))
            if not (self._valid_player_id(t1) and self._valid_player_id(t2)):
                return
            h1 = self.players[t1].health
            h2 = self.players[t2].health
            self.players[t1].health = h2
            self.players[t2].health = h1
            self._note_achievement_health(t1)
            self._note_achievement_health(t2)
            self.log_msg(log or f"{self.pn(t1)}与{self.pn(t2)}交换生命值")
            return

        if mode in ('fatal', 'on_fatal', 'death'):
            if kind in ('invincible_die', 'bandage', 'die', 'invincible'):
                if self._status_application_blocked(player_id, 'bandage_active'):
                    return
                self.players[player_id].bandage_active = True
                self.log_msg(log or f"{self.pn(player_id)}受到致命伤害时将H设为1并获得无敌；自己回合结束时死亡")
                return
            health_amount = params.get('health', 5)
            self.log_msg(log or f"{self.pn(player_id)}的{card.name_cn}被动效果：受到致命伤害时清除所有效果，生命值设为{health_amount}，无敌直到触发者的下一个回合开始")
            return

        # ``mode`` 缺省 = 旧的 ``heal``。
        amount = self._eval_int(player_id, params.get('amount', 0), card)
        positive_only = bool(params.get('log_positive_only'))
        silent = self._step_silent(params, log)
        for target_id in self._data_step_targets(player_id, card, params.get('target', 'self'), context):
            before = self.players[target_id].health
            self.players[target_id].heal(amount)
            healed = max(0, self.players[target_id].health - before)
            if healed and getattr(self, 'v2_event_hooks', None):
                # Round 58 / 批次 AV：``on_heal``——真实回复量 > 0 时触发一次
                # （``vars`` 带 ``amount``/``healed``，``event_value`` = 实际回复量）。
                self._run_v2_event_hooks(
                    'on_heal',
                    {
                        'source_player': player_id,
                        'target_player': target_id,
                        'vars': {'amount': healed, 'healed': healed},
                        'current_action': {'amount': healed, 'healed': healed},
                    },
                    healed,
                )
            if silent or (positive_only and healed <= 0):
                continue
            # 自定义模板照旧用**实际回复量**渲染；模板在满血时也照播（旧运行时
            # 分支的行为，卡数据里的"毒回复"句因此逐字保留），要静音就写
            # ``log_positive_only``。
            default_line = (
                f"{self.pn(target_id)}回复{healed}H"
                if healed
                else f"{self.pn(target_id)}未回复生命"
            )
            if log:
                self.log_msg(self._format_step_log(
                    log,
                    target=self.pn(target_id),
                    amount=healed,
                    count=healed,
                    source=self.pn(player_id),
                ) or default_line)
                continue
            self.log_msg(default_line)

    def _atomic_draw(self, player_id, card, params, log, choice, context):
        """Round 32 / 批次 AA：抽牌族四合一。

        覆盖 ``draw``（引擎原子）/ ``draw_cards``（引擎原子 + 运行时原生分支）/
        ``equip_reduce_draw``（抽牌修正），参数是 ``count``（旧 ``amount``，
        默认 1）+ ``modifiers``。

        * 抽牌本身：``hooks:false`` 时直接 ``PlayerState.draw_cards``（旧 ``draw``
          的路径，不触发 ``before_draw``/``after_draw`` 事件）；默认
          ``hooks:true`` 走 ``_draw_cards_with_v2_hooks``（旧 ``draw_cards``
          的路径），两条路径的默认值都与各自旧实现一致。
        * 战报数量：``log_amount`` 选 ``requested``（旧 ``draw``：播报请求值）
          或 ``drawn``（默认，旧 ``draw_cards``：播报真正到手的张数）。
          ``suppress_detail_logs``（卡面 ``on_play_summary`` 声明）在这一层
          统一生效。
        * ``modifiers`` 是抽牌修正列表（也接受单个 dict 或字符串）：目前支持
          ``{"type":"sluggish"|"reduce_draw","amount":N,"target":sel,"log":...}``，
          即旧 ``equip_reduce_draw`` 的"给目标叠迟缓"（默认战报"敌方获得N层迟缓"
          逐字保留）。``count`` 为 0 时只结算修正、不抽牌也不播报抽牌。
        """

        targets = self._data_step_targets(player_id, card, params.get('target', 'self'), context)
        if not targets:
            targets = [player_id]
        amount_expr = params.get('count', params.get('amount', 1))
        amount = max(0, self._eval_int(player_id, amount_expr, card, 1))
        use_hooks = params.get('hooks', params.get('use_hooks', True)) is not False
        log_requested = str(params.get('log_amount') or '').strip().lower() in (
            'requested', 'declared', 'intended', 'asked',
        )
        silent = self._step_silent(params, log)
        suppress = isinstance(context, dict) and bool(context.get('suppress_detail_logs'))
        for modifier in self._draw_modifier_specs(params):
            self._apply_draw_modifier(player_id, card, modifier, context)
        if amount <= 0:
            return
        for target_id in targets:
            if not self._valid_player_id(target_id):
                continue
            if use_hooks and hasattr(self, '_draw_cards_with_v2_hooks') and not (
                isinstance(context, dict) and context.get('current_event') in ('before_draw', 'after_draw')
            ):
                drawn = self._draw_cards_with_v2_hooks(target_id, amount, 'draw')
            else:
                drawn = self.players[target_id].draw_cards(amount)
            if silent or suppress:
                continue
            log_count = amount if log_requested else len(drawn)
            # 反馈 #84：``log`` 里的占位符要在这里格式化，不能原样打印。
            self.log_msg(
                self._format_step_log(
                    log, target=self.pn(target_id), source=self.pn(player_id),
                    amount=log_count, count=log_count,
                ) or f"{self.pn(target_id)}抽{log_count}张牌"
            )

    @staticmethod
    def _draw_modifier_specs(params) -> list:
        raw = params.get('modifiers', params.get('modifier'))
        if raw is None:
            return []
        if isinstance(raw, (str, dict)):
            return [raw]
        if isinstance(raw, (list, tuple)):
            return list(raw)
        return []

    def _apply_draw_modifier(self, player_id, card, modifier, context) -> None:
        """结算一条 ``draw`` 修正（目前只有旧 ``equip_reduce_draw`` 的迟缓）。"""

        if isinstance(modifier, str):
            spec = {'type': modifier}
        elif isinstance(modifier, dict):
            spec = modifier
        else:
            return
        kind = str(spec.get('type') or spec.get('kind') or spec.get('op') or '').strip().lower()
        if kind not in ('sluggish', 'reduce_draw', 'draw_reduce', '迟缓'):
            return
        amount = self._eval_int(player_id, spec.get('amount', 1), card, 1)
        target_ids = self._resolve_step_targets(
            player_id, card, spec.get('target', 'enemy'), context,
        )
        for target_id in target_ids:
            if not self._valid_player_id(target_id):
                continue
            self.players[target_id].sluggish += amount
            self._note_achievement_status_peak(target_id)
            if spec.get('log') is False:
                continue
            default = (
                f"敌方获得{amount}层迟缓" if target_id != player_id
                else f"{self.pn(target_id)}获得{amount}层迟缓"
            )
            self.log_msg(self._format_step_log(spec.get('log') or '', target=self.pn(target_id), amount=amount) or default)

    # Round 26: ``draw_to_hand_limit`` 的公式（手牌上限 - 手牌数）搬进了卡数据
    # ——``if(gap > 0)`` + ``draw_cards(amount: player_stat hand_limit - hand_count,
    # log_amount: "requested")``。旧名写在数据里会拿到 REMOVED_ATOMIC_OPS 的
    # 显式报错。

    # Round 32 / 批次 AA：``gain_e`` / ``gain_m`` 已并入
    # ``resource_op(resource:"e"/"m", delta:...)``（正数获得、负数消耗，
    # 上限截断与默认战报逐字保留；见 ``_atomic_resource_op``）。

    # Round 47 / 批次 AK：``magic_salt_reflect`` 已删除——「受伤时弹一个付费
    # 反弹窗口」现在是 ``on_event(response:"reflect", ratio, cost_m, …)`` 的
    # 数据参数（实现见 :meth:`_offer_v2_reflect_response`，确认后的结算见
    # :meth:`resolve_choice` 的 ``magic_salt_reflect`` 分支）。旧名写在卡数据里
    # 会拿到 ``mod_spec_v2.REMOVED_ATOMIC_OPS`` 的"已移除 + 替代写法"。

    # Round 24：``add_armor`` / ``gain_dodge``（别名 ``dodge_permanent``）/
    # ``apply_poison`` / ``apply_burn`` / ``apply_toxic`` 这批同形小原子已并入
    # ``player_stat_change`` 与 ``status_add_named``：
    #   * 护甲/闪避 → ``{"op":"player_stat_change","mode":"add","stat":"armor",...}``
    #   * 中毒/灼烧/淬毒 → ``{"op":"status_add_named","status":"poison"|"burn"|"toxic",...}``
    # 旧名写出来会拿到 mod_spec_v2.REMOVED_ATOMIC_OPS 的显式报错。

    # Round 26：``apply_jungle_status`` / ``magic_grapes_damage`` /
    # ``consume_magic_for_status`` / ``yin_yang_effect`` / ``flower_burst`` /
    # ``draw_to_hand_limit`` 这六个"带公式的专用原子"已把公式搬进卡数据
    # （取值表达式 + 通用原子），实现整个删除；旧名写出来会拿到
    # ``mod_spec_v2.REMOVED_ATOMIC_OPS`` 的显式报错（含替代写法指路）：
    #   * 施加丛林状态 → ``status_add_named(status=…, log="{target}获得{amount}层…")``
    #   * 魔法葡萄      → ``direct_damage(hits: 1 + equipment_count(target))``
    #   * 消耗 M 叠状态 → ``set_var`` + ``player_prop_set(magic=0)`` + ``status_add_named``
    #   * 阴阳          → ``set_var(deck_count)`` + ``move_cards_to_deck(bottom)`` + ``draw_cards``
    #   * 花朵绽放      → ``if(equipment_prop turns_equipped >= 1)`` + ``status_add_named``
    #                     + ``destroy_current_equipment``
    #   * 抽到手牌上限  → ``if(gap > 0)`` + ``draw_cards(amount: hand_limit - hand_count)``

    # Round 27：``discard``（自弃手牌尾部 N 张）与 ``random_discard_from_hand``
    # （随机弃目标手牌 N 张）也搬进卡数据——共性缺口只有"区域取牌"这一个取值
    # 能力，已补在 ``mod_runtime_v2.eval_v2_value``：
    #   * ``zone_random_ids``（新的取值表达式）= 区域里随机 N 张的 instance_id
    #   * ``zone_top_ids`` 新增 ``order: "bottom"`` = 从尾部往前取 N 张
    # 拆出来的写法（旧名写在 mod_spec_v2.REMOVED_ATOMIC_OPS 里带替代 JSON）：
    #   * 随机弃牌 → ``for_each(zone_random_ids)`` + ``move_to_discard`` + ``log``
    #   * 自弃尾部 → ``for_each(zone_top_ids(order: "bottom"))`` + ``move_to_discard``
    # 记账走统一的 :meth:`_discard_card_and_note`（与 ``move_to_discard`` /
    # ``discard_hand_by_paid_e`` 同一份实现）。

    # Round 102 / 批次 CX-2：``_atomic_apply_turn_regen`` 已删除。整条「回合回复」现在是
    # **纯数据**：施加端=卡步骤（status_op + health_op/resource_op + log，见 Jungle 包两张
    # 大丽花），结算端=两个状态的 ``events.on_turn_start``。旧名进 REMOVED_ATOMIC_OPS。
    def _copy_copies_to_deck_top_payload(self, player_id, card, params, log, choice, context):
        # Round 33 / 批次 AB：``copy_card(to_zone:"deck_top", count:N)`` 的实现体
        # （``def_id`` 造牌、``flags``/``swift_value``/``magic_swift_value`` 等
        # 参数与旧 ``create_copies_to_deck_top`` 逐字一致）。
        target_id = self._resolve_target(player_id, params.get('target', 'self'))
        def_id = str(params.get('def_id') or (getattr(card, 'def_id', '') if card else ''))
        if not self._card_allowed(def_id):
            return
        count = min(20, max(0, self._eval_int(player_id, params.get('count', 1), card, 1)))
        flags = normalize_card_flags(params.get('flags', []))
        swift = self._eval_int(player_id, params.get('swift_value', 0), card, 0)
        magic_swift = self._eval_int(player_id, params.get('magic_swift_value', 0), card, 0)
        power = clamp_card_power(self._eval_int(player_id, params.get('power_value', 0), card, 0))
        extra_hits = clamp_card_extra_hits(self._eval_int(player_id, params.get('extra_hits', 0), card, 0))
        ps = self.players[target_id]
        made = []
        for _ in range(max(0, count)):
            new_card = CardInstance(def_id)
            new_card.instance_flags.update(flags)
            if swift > 0:
                new_card.swift_value = swift
                new_card.instance_flags.add('swift')
            if magic_swift > 0:
                new_card.magic_swift_value = magic_swift
                new_card.instance_flags.add('magic_swift')
            if power > 0:
                new_card.power_value = power
                new_card.instance_flags.add('power')
            if extra_hits > 0:
                new_card.extra_hits = extra_hits
                new_card.setup_modifiers.add('explicit_extra_hits')
            self._apply_setup_modifiers_to_card(target_id, new_card)
            penalty_applied = self._apply_forced_unique_copy_penalty(
                target_id,
                new_card,
                source_owned=(card is not None and getattr(card, 'def_id', None) == def_id),
            )
            if penalty_applied:
                # 2026-10-19 新规则：副本已放逐并给虚空，不再进牌组。
                continue
            ps.deck.insert(0, new_card)
            made.append(new_card)
        if log:
            self.log_msg(log)

    def _jungle_team_members(self, target_id: int) -> List[int]:
        teams = getattr(self, 'teams', None)
        if not isinstance(teams, list):
            return []
        for team in teams:
            if not isinstance(team, (list, tuple)) or target_id not in team or len(team) < 2:
                continue
            return [
                int(member_id)
                for member_id in team
                if self._valid_player_id(member_id)
                and int(getattr(self.players[member_id], 'health', 0) or 0) > 0
            ]
        return []

    def _consume_jungle_root_layer_from_equipment(self, owner_id: int):
        if not (0 <= owner_id < len(self.players)):
            return
        candidates = []
        for equip_owner_id, owner_state in enumerate(self.players):
            for eq in list(getattr(owner_state, 'equipment', []) or []):
                tracked_layers = int(eq.custom_vars.get('jungle_root_layers', 0) or 0)
                if tracked_layers <= 0 and not self._card_matches_any_id(eq.card_instance, eq.card_def, ['Root', 'jungle:root']):
                    continue
                try:
                    effect_target = int(getattr(eq, 'effect_target', equip_owner_id))
                except (TypeError, ValueError):
                    effect_target = equip_owner_id
                if effect_target != owner_id:
                    continue
                candidates.append(eq)
        for eq in candidates:
            layers = int(eq.custom_vars.get('jungle_root_layers', 0) or 0)
            if layers <= 0:
                continue
            eq.custom_vars['jungle_root_layers'] = layers - 1
            return

    def _card_matches_any_id(self, card=None, card_def=None, ids=None) -> bool:
        """Return whether a card/equipment definition matches any legacy or namespaced id."""
        wanted = {str(item).strip().lower() for item in (ids or []) if str(item).strip()}
        if not wanted:
            return False
        candidates = []
        for obj in (card, card_def):
            if obj is None:
                continue
            for attr in ('def_id', 'id', 'legacy_id'):
                value = getattr(obj, attr, None)
                if value not in (None, ''):
                    candidates.append(str(value))
            nested_def = getattr(obj, 'card_def', None)
            if nested_def is not None and nested_def is not obj:
                for attr in ('def_id', 'id', 'legacy_id'):
                    value = getattr(nested_def, attr, None)
                    if value not in (None, ''):
                        candidates.append(str(value))
        for value in candidates:
            text = value.strip().lower()
            if text in wanted or text.split(':')[-1] in wanted:
                return True
        return False

    # Round 43 / 批次 AG：``plank_immunity`` 已删除——它的实现就是 ``return None``
    # （空步骤），木板真正的机制是装备标签 ``blocks_cheap_attacks``：
    # ``_deal_attack_damage`` 在每段伤害前调
    # ``_equipment_flag_or_legacy_mark(target_id, 'blocks_cheap_attacks')``，再看攻击牌
    # 是不是"荆棘牌且实际 E 消耗 ≤ 1"（game_engine.py 的 16810 段）。
    # jungle:plank 的卡数据里该步已删（``on_owner_turn_start.steps`` 清空），
    # 装备在场即生效，与卡面"装备在场时"一致。

    def _shuffle_hand_payload(self, player_id, card, params, log, choice, context):
        # Round 33 / 批次 AB：``shuffle(zone:"hand")`` 的实现体（``target`` 走
        # 选择器集合；失明状态在这里静默跳过，战报文本保持原样）。
        for tid in self._resolve_targets(player_id, params.get('target', 'self')):
            if not (0 <= tid < len(self.players)):
                continue
            ps = self.players[tid]
            if ps.hand and not self._is_status_immune(tid):
                random.shuffle(ps.hand)
                self.log_msg(log or f"{self.pn(tid)}因失明打乱手牌")

    # Round 31 / 批次 Z：``for_each_target``（Round 16 的薄转发）已删除——
    # ``for_each(source:"wide_strike_targets", bind:"target")`` 是同一个循环驱动
    # 预设（``_loop_target_child_context`` 就是它的实现），因此不再需要一条
    # 独立原子。唯一的行为差是 ``for_each`` 不因 ``game_over`` 中断循环（本
    # 就不是公开契约），0 处卡数据使用。

    def _prepare_ocean_charge_for_play(self, card: Optional[CardInstance]):
        if card is None:
            return
        custom = getattr(card, 'custom_vars', None)
        if not isinstance(custom, dict):
            custom = {}
            card.custom_vars = custom
        custom.pop('_ocean_charge_resolved_this_play', None)
        used = custom.get('_once_per_play')
        if isinstance(used, dict):
            used.pop('ocean_charge', None)

    # Round 42 / 批次 AF 复核：``charge_self_damage`` **保留**。它与其它候选不同
    # ——**不是卡数据步骤，而是引擎在出牌结算内部自己调用的钩子**：
    # ``_play_card``（game_engine.py:8154/9096）、响应牌结算（:8486）与
    # 2v2 的对应位置（game_engine_2v2.py:868/1542）都在"扣费→进弃牌堆→
    # ``_prepare_ocean_charge_for_play``"之后直接调用它，读的是卡属性
    # ``charge_value`` 并用 ``_once_per_play`` 的 ``ocean_charge`` 标记记账。
    # 数据层没有插进这段时机的入口（写``on_event(this_play)`` 的替代写法会让
    # 引擎的自动调用消失、时序也变），因此按"管线型"保留。
    # （Round 41 判定里写的"卡面机制直接依赖"就是这四个调用点。）
    def _atomic_charge_self_damage(self, player_id, card, params, log, choice, context):
        """Resolve the "charge" keyword: the charged player damages itself once per play."""
        if card is None:
            return
        if self._once_per_play_used(card, 'ocean_charge'):
            return
        self._mark_once_per_play(card, 'ocean_charge')
        amount = max(0, int(getattr(card, 'charge_value', 0) or 0))
        if amount <= 0:
            return
        self._deal_direct_damage(
            player_id,
            amount,
            '电荷',
            player_id,
            damage_type=DAMAGE_TYPE_MAGIC,
            damage_tag=DAMAGE_TAG_BATTERY,
        )

    def _apply_ocean_blood_debt_after_physical_damage(self, target_id: int, attacker_id: int):
        if not (self._valid_player_id(target_id) and self._valid_player_id(attacker_id)):
            return
        stacks = self._custom_status_value(target_id, 'ocean:blood_debt', 'blood_debt', '血债')
        if stacks <= 0:
            return
        self._set_custom_status_alias_group(target_id, 'ocean:blood_debt', ('ocean:blood_debt', 'blood_debt', '血债'), 0)
        self.players[attacker_id].gain_elixir(stacks)
        self.log_msg(f"{self.pn(target_id)}的血债解除，{self.pn(attacker_id)}获得{stacks}E")

    AUTO_PLAY_QUEUE_KEY = queued_auto_play.AUTO_PLAY_QUEUE_KEY
    AUTO_PLAY_QUEUE_LEGACY_KEYS = queued_auto_play.AUTO_PLAY_QUEUE_LEGACY_KEYS
    AUTO_PLAY_QUEUE_MARKER = queued_auto_play.AUTO_PLAY_QUEUE_MARKER
    AUTO_PLAY_QUEUE_MAX_ENTRIES = queued_auto_play.AUTO_PLAY_QUEUE_MAX_ENTRIES
    AUTO_PLAY_DYNAMIC_TARGETS = queued_auto_play.AUTO_PLAY_DYNAMIC_TARGETS
    _auto_play_queue_payload = queued_auto_play.register_turn_start_auto_play

    def _void_add_card_to_deck_random(self, target_id: int, card: CardInstance):
        if not self._valid_player_id(target_id) or card is None:
            return
        deck = self.players[target_id].deck
        deck.insert(random.randint(0, len(deck)) if deck else 0, card)

    def _void_weighted_card_id(self, card_type: Optional[str] = None, exclude: Optional[Set[str]] = None) -> Optional[str]:
        return choose_weighted_card_id(
            card_type, exclude, getattr(self, 'allowed_card_ids', None), for_teams=hasattr(self, 'team_of'),
        )

    def _void_resolve_card_def_id(self, raw_id: Any) -> Optional[str]:
        text = str(raw_id or '').strip()
        if not text:
            return None
        if text in CARD_DEFS:
            return text
        for def_id, card_def in CARD_DEFS.items():
            resource = getattr(card_def, 'v2_resource', {}) or {}
            known = {
                str(resource.get('id', '') or ''),
                str(resource.get('legacy_id', '') or ''),
                str(resource.get('runtime_id', '') or ''),
                str(getattr(card_def, 'id', '') or ''),
            }
            if text in known:
                return def_id
        path = text.split(':', 1)[1] if ':' in text else text
        pascal = ''.join(part.capitalize() for part in path.replace('-', '_').split('_') if part)
        return pascal if pascal in CARD_DEFS else None

    def _restore_prop_snapshot_store(self, target_id: int, store_name: str) -> None:
        """Restore every card property remembered under ``store_name``."""
        if not self._valid_player_id(target_id) or not store_name:
            return
        ps = self.players[target_id]
        snapshots = ps.custom_vars.pop(store_name, {})
        if not isinstance(snapshots, dict):
            return
        for instance_id, original in snapshots.items():
            restored_card = self._find_card_by_instance_id(instance_id)
            if restored_card is None:
                continue
            owner_id, _, _ = self._find_card_location(restored_card)
            if owner_id != target_id:
                continue
            if isinstance(original, dict):
                setattr(
                    restored_card,
                    str(original.get('property', 'cost_e_override')),
                    original.get('value'),
                )
            else:
                restored_card.cost_e_override = original

    def _prop_snapshot_restore_info(self, eq) -> Optional[dict]:
        custom = getattr(getattr(eq, 'card_instance', None), 'custom_vars', None)
        if not isinstance(custom, dict):
            return None
        info = custom.get('_prop_snapshot_restore')
        return info if isinstance(info, dict) else None

    def _has_other_prop_snapshot_targeting(self, target_id: int, store_name: str, exclude_eq=None) -> bool:
        for owner_id, owner_state in enumerate(self.players):
            for candidate in list(getattr(owner_state, 'equipment', []) or []):
                if candidate is exclude_eq:
                    continue
                info = self._prop_snapshot_restore_info(candidate)
                if not info or str(info.get('store') or '') != str(store_name or ''):
                    continue
                if self._equipment_effect_target_id(candidate, owner_id) == target_id:
                    return True
        return False

    def _apply_prop_snapshot_restore_on_leave(self, effect_target_id: int, eq) -> None:
        """Restore a registered snapshot when its equipment leaves play."""
        info = self._prop_snapshot_restore_info(eq)
        if not info:
            return
        store_name = str(info.get('store') or '')
        if not store_name:
            return
        try:
            owner_target = int(info.get('owner', effect_target_id))
        except (TypeError, ValueError):
            owner_target = effect_target_id
        if not self._valid_player_id(owner_target):
            owner_target = effect_target_id
        if self._has_other_prop_snapshot_targeting(owner_target, store_name, exclude_eq=eq):
            return
        self._restore_prop_snapshot_store(owner_target, store_name)

    def _random_auto_play_target(self, actor_id: int, top_card: CardInstance) -> int:
        """Random legal target for a card that is played automatically.

        The card decides what it needs: ``wide_strike``/``self_only`` cards need
        no target, attack cards hit an enemy (plus the player itself when they
        carry ``self_target``) and every other card follows the ``allowed``
        value of its own target request.
        """
        flags = self._effective_card_flags(top_card)
        if 'wide_strike' in flags or 'self_only' in flags:
            return -1
        if top_card.card_type == 'thorn':
            if hasattr(self, 'get_enemies'):
                candidate_ids = list(self.get_enemies(actor_id))
            else:
                candidate_ids = [pid for pid in range(len(self.players)) if pid != actor_id]
            if 'self_target' in flags:
                candidate_ids.append(actor_id)
            candidates = [
                tid for tid in dict.fromkeys(candidate_ids)
                if self._target_can_be_selected(actor_id, tid, allow_self='self_target' in flags)
            ]
            from gtn.rules.declared_card_effects import forced_random_target
            return forced_random_target(self, actor_id, candidates)
        needs_target = self._v2_play_requires_choice_target(top_card) or self._root_play_requires_owner_target(top_card)
        if not needs_target:
            return -1
        request = self._get_choice_request(top_card)
        request_params = self._effect_params(request) if isinstance(request, dict) else {}
        allowed = str(request_params.get('allowed', 'any') or 'any').strip().lower()
        if allowed in ('self', 'owner'):
            candidate_ids = [actor_id]
        elif allowed in ('enemy', 'enemies', 'opponent', 'opponents'):
            candidate_ids = list(self.get_enemies(actor_id)) if hasattr(self, 'get_enemies') else [pid for pid in range(len(self.players)) if pid != actor_id]
        elif allowed in ('friendly', 'ally', 'allies'):
            candidate_ids = [pid for pid in range(len(self.players)) if self._same_timer_side(actor_id, pid)]
        else:
            candidate_ids = list(range(len(self.players)))
        candidates = [
            tid for tid in dict.fromkeys(candidate_ids)
            if self._target_can_be_selected(actor_id, tid, allow_self=True)
        ]
        from gtn.rules.declared_card_effects import forced_random_target
        return forced_random_target(self, actor_id, candidates)

    def _auto_play_zone_top_payload(self, player_id, card, params, log, choice, context):
        # Round 33 / 批次 AC：``auto_play(mode:"zone_top")`` 的实现体（旧
        # ``auto_play_zone_top``：把某区顶牌自动打出，Kitty 类）。
        """Make a player play the first selectable card of one of their zones.

        Used by equipment that forces another player to keep playing cards; the
        default parameters reproduce the void Kitty behaviour (deck top, free
        play, random legal target, card returned to its zone when it cannot be
        played).
        """
        if not self._valid_player_id(player_id):
            return
        require_turn_player = params.get('require_turn_player', 'self')
        if require_turn_player is not None:
            turn_player_id = (
                player_id
                if str(require_turn_player).strip().lower() in ('self', 'owner', 'source')
                else self._resolve_target(player_id, require_turn_player)
            )
            if int(getattr(self, 'current_player', -1)) != int(turn_player_id):
                return
            if getattr(self, '_turn_start_skipped_player_id', None) == turn_player_id:
                return
            owner = self.players[turn_player_id] if self._valid_player_id(turn_player_id) else None
            if owner is not None and (
                int(getattr(owner, 'skip_turn', 0) or 0) > 0
                or int(getattr(owner, 'forced_skip_turn', 0) or 0) > 0
            ):
                return
        actor_selector = params.get('actor', {'ref': 'equipment_target'})
        actor_id = self._resolve_target(player_id, actor_selector)
        if not self._valid_player_id(actor_id) or self.players[actor_id].health <= 0:
            return
        if bool(params.get('skip_when_actor_skipped', True)):
            actor = self.players[actor_id]
            if (
                int(getattr(actor, 'skip_turn', 0) or 0) > 0
                or int(getattr(actor, 'forced_skip_turn', 0) or 0) > 0
            ):
                return
        zone = str(params.get('zone', 'deck') or 'deck').strip().lower()
        actor_ps = self.players[actor_id]
        live_zone = {
            'deck': actor_ps.deck,
            'discard': actor_ps.discard,
            'exile': actor_ps.exile,
        }.get(zone, actor_ps.hand)
        card_index = -1
        for index, candidate in enumerate(list(live_zone)):
            if self._card_selectable_by_action(candidate):
                card_index = index
                break
        if card_index < 0:
            return
        top_card = live_zone[card_index]
        flags = self._effective_card_flags(top_card)
        target_id = -1
        if bool(params.get('random_target', True)):
            needs_target = top_card.card_type == 'thorn' or (
                'self_only' not in flags
                and (
                    self._v2_play_requires_choice_target(top_card)
                    or self._root_play_requires_owner_target(top_card)
                )
            )
            target_id = self._random_auto_play_target(actor_id, top_card)
            if needs_target and 'wide_strike' not in flags and 'self_only' not in flags and target_id < 0:
                return
        else:
            target_id = self._resolve_target(actor_id, params.get('target', 'target'))
        if top_card not in live_zone:
            return
        live_zone.remove(top_card)
        self.players[actor_id].add_to_hand(
            top_card,
            trigger_enter_hand=bool(params.get('enter_hand_trigger', False)),
        )
        card_name = top_card.name_cn
        self.log_msg(self._format_step_log(
            log or "小猫使{actor}自动打出{card}",
            target=self.pn(actor_id),
            source=self.pn(player_id),
            name=card_name,
            card=card_name,
            actor=self.pn(actor_id),
            count=1,
        ))
        auto_choice = {'_ally_approved': True}
        if target_id >= 0:
            auto_choice.update({'target_player_id': target_id, 'target_player': target_id, 'target_id': target_id})
        previous_auto_actor = getattr(self, '_allow_out_of_turn_auto_play_for', None)
        previous_auto_choice = getattr(self, '_auto_resolve_choices_for', None)
        previous_auto_no_cost = getattr(self, '_auto_play_no_cost_for', None)
        out_of_turn = bool(params.get('out_of_turn', True))
        free_play = str(params.get('cost', 'free') or 'free').strip().lower() == 'free'
        if out_of_turn:
            self._allow_out_of_turn_auto_play_for = actor_id
        if bool(params.get('auto_resolve_choices', True)):
            self._auto_resolve_choices_for = actor_id
        if free_play:
            self._auto_play_no_cost_for = actor_id
        result = None
        try:
            if hasattr(self, 'teams'):
                result = self.play_card(actor_id, top_card.instance_id, target_id, auto_choice)
            else:
                result = self.play_card(actor_id, top_card.instance_id, auto_choice)
        finally:
            self._allow_out_of_turn_auto_play_for = previous_auto_actor
            self._auto_resolve_choices_for = previous_auto_choice
            self._auto_play_no_cost_for = previous_auto_no_cost
        failure_mode = str(params.get('on_failure', 'return') or 'return').strip().lower()
        pending_windows = (
            result is not None
            and (
                result.get('needs_response')
                or result.get('needs_choice')
                or result.get('needs_v2_ui')
            )
        )
        if (
            failure_mode != 'keep_hand'
            and not pending_windows
            and top_card in self.players[actor_id].hand
        ):
            # The play did not consume the card: put it back where it came from
            # so a forced play can never strand a card in the actor's hand.
            self.players[actor_id].hand.remove(top_card)
            index = min(max(0, card_index), len(live_zone))
            live_zone.insert(index, top_card)

    def _garden_equipment_targeting(self, player_id: int, *marks: str):
        if not self._valid_player_id(player_id):
            return []
        return [
            (owner_id, eq)
            for owner_id, eq in self._iter_equipment_targeting_player(player_id)
            if any(self._equipment_has_mark(eq, mark) for mark in marks)
        ]

    def _garden_equipment_flag_targeting(self, player_id: int, *flags: str):
        """Active equipment targeting ``player_id`` that declares any of *flags*."""
        if not self._valid_player_id(player_id):
            return []
        return [
            (owner_id, eq)
            for owner_id, eq in self._iter_equipment_targeting_player(player_id)
            if any(self._card_has_flag(getattr(eq, 'card_instance', None), flag) for flag in flags)
        ]

    def _garden_players_are_enemies(self, first_id: int, second_id: int) -> bool:
        if not self._valid_player_id(first_id) or not self._valid_player_id(second_id):
            return False
        is_enemy = getattr(self, 'is_enemy', None)
        if callable(is_enemy):
            try:
                return bool(is_enemy(first_id, second_id))
            except Exception:
                pass
        return first_id != second_id

    def _garden_snapshot_current_cards(self, player_id: int, zones=None) -> List[dict]:
        if not self._valid_player_id(player_id):
            return []
        ps = self.players[player_id]
        wanted = [str(zone) for zone in zones] if isinstance(zones, (list, tuple, set)) else None
        if wanted is None:
            wanted = ['hand', 'deck', 'discard', 'exile', 'equipment']
        cards = []
        for zone in wanted:
            if zone == 'equipment':
                cards.extend(
                    eq.card_instance
                    for eq in list(getattr(ps, 'equipment', []) or [])
                    if getattr(eq, 'card_instance', None) is not None
                )
            else:
                cards.extend(list(getattr(ps, zone, []) or []))
        return [
            copy.deepcopy(card.to_dict())
            for card in cards
            if getattr(card, 'def_id', ERROR_CARD_ID) != ERROR_CARD_ID
        ]

    def _clear_turn_scoped_effects(self, player_id: int):
        """Drop turn-scoped registrations owned by the player whose turn ended."""
        if not self._valid_player_id(player_id):
            return
        ps = self.players[player_id]
        entries = ps.custom_vars.get(PLAY_LISTENERS_KEY)
        if isinstance(entries, list):
            kept = [
                entry for entry in entries
                if isinstance(entry, dict) and str(entry.get('duration') or 'turn') != 'turn'
            ]
            if kept:
                ps.custom_vars[PLAY_LISTENERS_KEY] = kept
            else:
                ps.custom_vars.pop(PLAY_LISTENERS_KEY, None)
        self._clear_stale_absorbers(player_id)

    def _clear_stale_absorbers(self, owner_id: int):
        """Absorbers that never triggered expire with their owner's turn."""
        events = self.custom_vars.get(ABSORB_ATTACK_DAMAGE_KEY)
        if not isinstance(events, dict):
            return
        for key in list(events.keys()):
            entries = events.get(key)
            if not isinstance(entries, list):
                events.pop(key, None)
                continue
            # Round 16: ``duration`` joins the listener contract; a default
            # ``turn`` absorber expires with its owner's turn exactly as before,
            # a longer-lived one is kept.
            kept = [
                entry for entry in entries
                if not (
                    int(entry.get('owner_id', -1)) == int(owner_id)
                    and str(entry.get('duration') or 'turn') == 'turn'
                )
            ]
            if kept:
                events[key] = kept
            else:
                events.pop(key, None)
        if not events:
            self.custom_vars.pop(ABSORB_ATTACK_DAMAGE_KEY, None)

    # Round 47 / 批次 AK：``absorb_attack_damage`` 已删除——「出牌应答时登记
    # 一次攻击吸收，伤害落地前消费并把总量交给 body」现在是
    # ``on_event(response:"absorb", scope, target, once, condition, body)`` 的
    # 数据参数（实现见 :meth:`_register_v2_absorb_response`，消费点仍是
    # :meth:`_consume_absorb_attack_damage`）。旧名写在卡数据里会拿到
    # ``mod_spec_v2.REMOVED_ATOMIC_OPS`` 的"已移除 + 替代写法"。

    def _consume_absorb_attack_damage(self, target_id: int, source_card, damage: int,
                                      attacker_id: int = -1) -> bool:
        """Consume a registered absorber for *target_id* and run its body."""
        if damage <= 0 or not self._valid_player_id(target_id):
            return False
        events = self.custom_vars.get(ABSORB_ATTACK_DAMAGE_KEY)
        if not isinstance(events, dict) or not events:
            return False
        card_key = str(getattr(source_card, 'instance_id', '') or '')
        entry = None
        used_key = None
        for candidate_key in (card_key, '_any'):
            if not candidate_key:
                continue
            entries = events.get(candidate_key)
            if not isinstance(entries, list):
                continue
            for item in entries:
                if not isinstance(item, dict):
                    continue
                if int(item.get('target_id', -1)) == int(target_id):
                    entry = item
                    used_key = candidate_key
                    break
            if entry is not None:
                break
        if entry is None:
            return False
        condition = entry.get('condition')
        if condition is not None:
            gate_context = {
                'source_player': int(entry.get('owner_id', target_id) or target_id),
                'target_player': int(target_id),
                'source_id': int(attacker_id),
                'target_id': int(target_id),
            }
            if not self._loop_iteration_allows(
                int(entry.get('owner_id', target_id) or target_id),
                source_card,
                condition,
                gate_context,
            ):
                return False
        if entry.get('once', True) is not False:
            entries = events.get(used_key) or []
            try:
                entries.remove(entry)
            except ValueError:
                pass
            if not entries:
                events.pop(used_key, None)
            if not events:
                self.custom_vars.pop(ABSORB_ATTACK_DAMAGE_KEY, None)
        owner_id = int(entry.get('owner_id', -1))
        if not self._valid_player_id(owner_id):
            owner_id = target_id
        body = entry.get('effects') if isinstance(entry.get('effects'), list) else []
        source_dict = entry.get('source_card')
        if isinstance(source_dict, dict):
            try:
                body_card = CardInstance.from_dict(copy.deepcopy(source_dict))
            except Exception:
                body_card = source_card
        else:
            body_card = source_card
        if body_card is None:
            body_card = card
        ctx = {
            'source_player': owner_id,
            'target_player': target_id,
            'source_id': attacker_id,
            'target_id': target_id,
            'damage_source': attacker_id,
            'absorbed_damage': int(damage),
            'absorb_attacker': int(attacker_id),
            'card': body_card,
            'vars': {
                'absorbed_damage': int(damage),
                'absorb_attacker': int(attacker_id),
                'absorb_target': int(target_id),
                'target_player': int(target_id),
            },
        }
        if body:
            self._run_effect_list(owner_id, body_card, body, None, ctx)
        return True

    # batch AM（a17d574）清理类属性时误删了定义，_atomic_on_event 里的
    # self.ON_EVENT_EFFECTS 引用残留——魔法遗物触发必 AttributeError，
    # 引擎记为 mod runtime error（2026-09-29 定位，恢复原定义）。
    ON_EVENT_TRIGGERS = ('play', 'this_play', 'after_all', 'equipment_trigger')
    ON_EVENT_EFFECTS = ('magic_relic',)

    def _atomic_on_event(self, player_id, card, params, log, choice, context):
        # Round 47 / 批次 AK：``response`` 分支——数据声明的伤害响应窗口。
        # 承接两条"管线钩子"原子（旧名见 `REMOVED_ATOMIC_OPS`）：
        #   * ``response:"absorb"``  = 旧 ``absorb_attack_damage``；
        #   * ``response:"reflect"`` = 旧 ``magic_salt_reflect``。
        if params.get('response') not in (None, '', False):
            self._register_v2_response(player_id, card, params, log, choice, context)
            return
        raw_trigger = str(self._step_text_value(player_id, card, params.get('trigger')) or '')
        if not raw_trigger.strip() and params.get('after') is True:
            # ``after: true`` 是 ``trigger:"after_all"`` 的简写（§33 的参数表）。
            raw_trigger = 'after_all'
        trigger = normalize_listener_trigger('on_event', raw_trigger, default='play')
        if not listener_trigger_is_supported('on_event', trigger):
            self._log_mod_runtime_error(
                'on_event', RuntimeError(f'unsupported trigger: {trigger}'), player_id, card,
            )
            return
        if trigger == 'play':
            self._register_play_listener_effect(player_id, card, params, log)
            return
        if trigger == 'this_play':
            self._this_play_once_effect(player_id, card, params, log, choice, context)
            return
        if trigger == 'after_all':
            body = listener_body_from_params(params)
            if body:
                self._run_effect_list(player_id, card, body, choice, context)
            return
        effect = str(params.get('effect') or params.get('preset') or '').strip().lower()
        if not effect or effect in self.ON_EVENT_EFFECTS:
            self._magic_relic_effect(player_id, card, params, log)
            return
        self._log_mod_runtime_error(
            'on_event', RuntimeError(f'unsupported effect: {effect}'), player_id, card,
        )

    # ------------------------------------------------------------------
    # Round 47 / 批次 AK：数据驱动的伤害响应窗口（``on_event`` 的 ``response`` 分支）
    # ------------------------------------------------------------------
    # 两条"管线钩子"原子在这里变成数据参数（旧名 ``absorb_attack_damage`` /
    # ``magic_salt_reflect`` 进 ``REMOVED_ATOMIC_OPS``，写出来是显式报错）：
    #
    #   ``response:"absorb"``  —— 登记式吸收。登记项由 ``deal_attack_damage``
    #   内部的 :meth:`_consume_absorb_attack_damage` 在**伤害落地前**消费，
    #   ``body`` 拿到 ``absorbed_damage``。参数：``scope``（``responded_card`` /
    #   ``any``）、``target``、``once``（默认 true）、``duration``、``condition``、
    #   ``body``（别名 ``effects``/``steps``）与 ``log``。
    #
    #   ``response:"reflect"`` —— 受伤时的付费反弹窗口（魔法盐）。参数：
    #   ``ratio``（反弹比例）、``cost_m``（确认时扣的魔力）、``damage_kind`` /
    #   ``damage_type``（门控，留空 = 不限）、``title`` / ``message`` /
    #   ``ok_text`` / ``cancel_text``（窗口文案，支持 ``{cost_m}``/``{attacker}``/
    #   ``{reflect}`` 占位符）、``source_text``（反弹伤害的来源名）与 ``log``
    #   （确认后的战报模板，支持 ``{amount}``/``{cost_m}``/``{attacker}``）。
    #
    # 参数写在**顶层**（``{"op":"on_event","response":"reflect","ratio":0.5,…}``），
    # 与其它伞原子一致，编辑器的槽位模型直接读得到。
    V2_RESPONSE_KINDS = ('absorb', 'reflect')
    V2_RESPONSE_CHOICE_TYPE = 'magic_salt_reflect'

    def _register_v2_response(self, player_id, card, params, log, choice, context):
        kind = str(params.get('response') or '').strip().lower()
        if kind == 'absorb':
            self._register_v2_absorb_response(player_id, card, params, log, context)
            return
        if kind == 'reflect':
            self._offer_v2_reflect_response(player_id, card, params, log, context)
            return
        self._log_mod_runtime_error(
            'on_event', RuntimeError(f'unsupported response: {params.get("response")!r}'),
            player_id, card,
        )

    def _register_v2_absorb_response(self, player_id, card, params, log, context):
        """``on_event(response:"absorb")``：旧 ``absorb_attack_damage`` 的实现体。

        Registration is consumed by :meth:`_consume_absorb_attack_damage` from
        inside ``deal_attack_damage`` -- the same hook the legacy copper rod
        used -- so the damage never lands and ``body`` runs with
        ``vars['absorbed_damage']`` set to the prevented amount.

        The listener contract is unchanged: ``scope`` (``responded_card`` keys
        the registration to the answered card, anything else = ``_any``),
        ``target`` (default ``self``), ``body`` (aliases ``effects``/``steps``),
        an optional fire-time ``condition``, ``once`` (default true) and
        ``duration`` (default ``turn``).
        """

        live_context = context if isinstance(context, dict) else {}
        scope = str(params.get('scope', 'responded_card') or 'responded_card')
        target_id = self._resolve_target(player_id, params.get('target', 'self'))
        if not self._valid_player_id(target_id):
            return
        original = live_context.get('original_card')
        if scope in ('any', 'any_attack', 'all_attacks'):
            key = '_any'
        else:
            key = str(getattr(original, 'instance_id', '') or '')
            if not key:
                key = '_any'
        events = self.custom_vars.get(ABSORB_ATTACK_DAMAGE_KEY)
        if not isinstance(events, dict):
            events = {}
            self.custom_vars[ABSORB_ATTACK_DAMAGE_KEY] = events
        entries = events.get(key)
        if not isinstance(entries, list):
            entries = []
            events[key] = entries
        entries.append({
            'owner_id': player_id,
            'target_id': target_id,
            'source_card': card.to_dict() if card is not None else None,
            'effects': listener_body_from_params(params),
            'once': params.get('once', True) is not False,
            'duration': str(params.get('duration', params.get('turns', 'turn')) or 'turn'),
            'condition': listener_condition_from_params(params),
        })
        if log is not False and log:
            self.log_msg(self._format_step_log(log, target=self.pn(target_id), source=self.pn(player_id)))

    def _offer_v2_reflect_response(self, player_id, card, params, log, context):
        """``on_event(response:"reflect")``：旧 ``magic_salt_reflect`` 的实现体。

        Offers the paid reflect window when the owner takes the declared kind of
        damage.  The confirm-side payoff lives in :meth:`resolve_choice`
        (``choice_type`` 仍是 ``magic_salt_reflect``：那是客户端
        ``showMagicSaltReflectResponseUI`` 的既有契约，本批不动 ``static/``）。
        """

        if not isinstance(context, dict):
            return
        # Magic Salt responds to physical attack-card damage, not status or
        # other direct damage that also uses the generic damage-taken event.
        # 门控参数化：留空 = 不限制；写了就按"空值或等于该值"放行（与旧实现一致）。
        action = context.get('current_action') if isinstance(context.get('current_action'), dict) else {}
        vars_dict = context.get('vars') if isinstance(context.get('vars'), dict) else {}
        damage_kind = context.get('damage_kind') or action.get('damage_kind') or vars_dict.get('damage_kind')
        damage_type = context.get('damage_type') or action.get('damage_type') or vars_dict.get('damage_type')
        want_kind = str(self._step_text_value(player_id, card, params.get('damage_kind')) or '')
        want_type = str(self._step_text_value(player_id, card, params.get('damage_type')) or '')
        if want_kind and str(damage_kind or '') not in ('', want_kind):
            return
        if want_type and str(damage_type or '') not in ('', want_type):
            return
        if self.pending_choice is not None or getattr(self, 'pending_response', None) is not None or getattr(self, 'pending_v2_ui', None) is not None:
            return
        try:
            damage = int(context.get('damage', 0) or 0)
            attacker_id = int(context.get('source_id', -1))
            target_id = int(context.get('target_id', player_id))
        except Exception:
            return
        if damage <= 0 or not self._valid_player_id(attacker_id) or not self._valid_player_id(target_id):
            return
        owner_id = player_id
        try:
            owner_id = int((context or {}).get('selected_equipment_owner_id', owner_id))
        except Exception:
            pass
        eq = self._find_equipment_for_card(owner_id, card)
        if eq is not None:
            owner_id = int(getattr(eq, 'owner', player_id))
        if not self._valid_player_id(owner_id):
            owner_id = player_id
        cost_m = self._v2_response_cost_m(player_id, card, params)
        owner = self.players[owner_id]
        if owner.magic < cost_m:
            return
        ratio = float(self._step_number_value(player_id, card, params.get('ratio', 0.5)) or 0.5)
        reflect = int(math.ceil(damage * ratio))
        if reflect <= 0:
            return
        attacker_name = self.pn(attacker_id)
        title = str(self._step_text_value(player_id, card, params.get('title')) or '魔法盐')
        default_message = f'是否支付{cost_m}M，对{attacker_name}反弹{reflect}D？'
        message = self._format_step_log(
            params.get('message'), cost_m=cost_m, attacker=attacker_name,
            reflect=reflect, damage=damage,
        )
        message = str(message) if isinstance(message, str) and message else default_message
        self._fire_window_open_hook(
            'on_choice_window', owner_id, owner_id, card,
            window='choice', choice_type=self.V2_RESPONSE_CHOICE_TYPE,
            def_id=getattr(card, 'def_id', ''),
        )
        self.pending_choice = {
            'card': card.to_dict(),
            'player_id': owner_id,
            'choice_type': self.V2_RESPONSE_CHOICE_TYPE,
            'choice_params': {
                'owner_id': owner_id,
                'attacker_id': attacker_id,
                'target_id': target_id,
                'damage': damage,
                'reflect': reflect,
                'ratio': ratio,
                'cost_m': cost_m,
                'cancellable': True,
                'title': title,
                'message': message,
                'ok_text': str(self._step_text_value(player_id, card, params.get('ok_text')) or '支付并反伤'),
                'cancel_text': str(self._step_text_value(player_id, card, params.get('cancel_text')) or '不触发'),
            },
            # 确认时的参数（Round 47：窗口由数据声明，payoff 仍走同一条引擎
            # 管线）。放在 ``choice_params`` **外面**：那是发给客户端的载荷，
            # 加字段会让 choice_params 与迁移前不逐字节相同。
            'response_spec': {
                'source_text': str(self._step_text_value(player_id, card, params.get('source_text')) or '魔法盐反伤'),
                'log': params.get('log'),
                'damage_type': str(self._step_text_value(player_id, card, params.get('reflect_damage_type')) or DAMAGE_TYPE_PHYSICAL),
                'damage_tag': str(self._step_text_value(player_id, card, params.get('reflect_damage_tag')) or DAMAGE_TAG_PHYSICAL),
            },
            'already_paid': True,
            'message': message,
        }

    def _v2_response_cost_m(self, player_id, card, params):
        """反射窗口的魔力花费：``cost_m`` 直接写数字，``cost`` 支持 ``{resource,amount}``。"""

        raw_cost = params.get('cost')
        if isinstance(raw_cost, dict):
            resource = str(raw_cost.get('resource', raw_cost.get('currency', 'm')) or 'm').strip().lower()
            amount = self._step_number_value(player_id, card, raw_cost.get('amount', 0))
            try:
                amount = int(amount or 0)
            except (TypeError, ValueError):
                amount = 0
            if resource in ('m', 'magic', 'mana'):
                return max(0, amount)
            self._log_mod_runtime_error(
                'on_event', RuntimeError(f'unsupported response cost: {resource!r}'),
                player_id, card,
            )
            return 0
        return max(0, self._eval_int(player_id, params.get('cost_m', 1), card, 1))

    def _step_number_value(self, player_id, card, value):
        """步骤里的数字（可写取值表达式）：``_resolve_step_number`` 的容错包装。"""

        try:
            return self._resolve_step_number(player_id, value, card, 0)
        except Exception:
            try:
                return float(value)
            except (TypeError, ValueError):
                return 0

    def _atomic_pick(self, player_id, card, params, log, choice, context):
        """Round 47 / 批次 AK：``select`` —— 自动挑条目并绑定，不弹窗。

        来源与 ``collection_op`` 共用一套读法（区域选牌走 ``zone_card`` 的
        候选池、玩家选择器走 ``resolve_v2_target``、变量直接读 ``vars``）；
        挑出来的条目写进 ``context['vars'][as]``（默认 ``chosen``），
        后面的步骤用 ``{"op":"var","name":"chosen"}`` 或卡片位
        ``{"ref":"chosen"}`` 复用。实现体在 ``mod_runtime_v2.run_select_step``，
        两条执行路径共用。
        """

        live_context = context if isinstance(context, dict) else {}
        return run_pick_step(self, live_context, params if isinstance(params, dict) else {})

    def _register_play_listener_effect(self, player_id, card, params, log):
        """``on_event(trigger:"play")``：旧 ``register_play_listener`` 的实现体。

        The body runs through the engine effect pipeline with the *source* card
        put back into the context, so ``deal_damage`` keeps applying the card's
        own power/fusion modifiers exactly like the legacy snowball atom did.
        Round 16 shares the listener contract: ``trigger`` (``play``),
        ``duration`` (alias ``turns``), ``body`` (aliases ``effects``/``steps``),
        an optional fire-time ``condition`` and an optional ``once``.
        """
        target_id = self._resolve_target(player_id, params.get('target', 'target'))
        if not self._valid_player_id(target_id):
            return
        entries = self.players[player_id].custom_vars.get(PLAY_LISTENERS_KEY)
        if not isinstance(entries, list):
            entries = []
            self.players[player_id].custom_vars[PLAY_LISTENERS_KEY] = entries
        body = listener_body_from_params(params)
        entries.append({
            'owner_id': player_id,
            'target_id': target_id,
            'source_card': card.to_dict() if card is not None else None,
            'effects': body,
            'duration': str(params.get('duration', params.get('turns', 'turn')) or 'turn'),
            'scope': str(params.get('scope', 'owner_turn') or 'owner_turn'),
            'exclude_ids': [
                str(item) for item in (params.get('exclude_card_ids') or [])
                if str(item)
            ],
            'condition': listener_condition_from_params(params),
            'once': params.get('once') is True,
        })
        if log is not False and log:
            self.log_msg(self._format_step_log(log, target=self.pn(target_id), source=self.pn(player_id)))

    def _this_play_once_effect(self, player_id, card, params, log, choice, context):
        """``on_event(trigger:"this_play")``：旧 ``once_per_play`` 的实现体。

        The marker lives on the card instance and is cleared with the card's
        other per-play state, so copies of the card stay independent.  A false
        fire-time ``condition`` does **not** consume the marker (same as before).

        ``once`` 在这个分支里**照旧被忽略**：旧 ``once_per_play`` 就是
        "每次出牌一次"本身，0 处卡数据写过 ``once:false``，本批不为它引入新的
        行为（``once`` 只在 ``trigger:"play"`` 分支里有意义，那个分支沿用旧
        ``register_play_listener`` 的 ``once`` 语义）。
        """
        if card is None:
            return
        key = str(params.get('name') or params.get('key') or 'effect')
        if self._once_per_play_used(card, key):
            return
        body = listener_body_from_params(params)
        condition = listener_condition_from_params(params)
        if not self._loop_iteration_allows(player_id, card, condition, context):
            return
        self._mark_once_per_play(card, key)
        if body:
            self._run_effect_list(player_id, card, body, choice, context)

    def _magic_relic_effect(self, player_id, card, params, log):
        """``on_event(trigger:"equipment_trigger", effect:"magic_relic")``。"""

        if not hasattr(self, 'get_teammate'):
            return
        try:
            mate_id = self.get_teammate(player_id)
        except Exception:
            return
        if not (0 <= mate_id < len(self.players)):
            return
        mate = self.players[mate_id]
        if int(getattr(mate, 'magic', 0) or 0) < 2:
            return
        mate.magic -= 2
        self.players[player_id].gain_magic(3)
        self.log_msg(log or f"{self.pn(player_id)}的魔法遗物消耗{self.pn(mate_id)}2M，自己+3M")

    def _run_play_listeners(self, player_id: int, played_card: Optional[CardInstance]):
        """Fire every play listener registered by ``player_id`` for a played card."""
        if not self._valid_player_id(player_id) or played_card is None:
            return
        if self.current_player != player_id or self.phase != 'action':
            return
        entries = self.players[player_id].custom_vars.get(PLAY_LISTENERS_KEY)
        if not isinstance(entries, list) or not entries:
            return
        played_id = str(getattr(played_card, 'def_id', '') or '')
        for entry in list(entries):
            if not isinstance(entry, dict):
                continue
            exclude_ids = entry.get('exclude_ids') or []
            if exclude_ids:
                if played_id and str(played_id) in [str(item) for item in exclude_ids]:
                    continue
                if self._card_matches_any_id(played_card, getattr(played_card, 'card_def', None), exclude_ids):
                    continue
                played_local = self._card_local_id_values(played_card)
                if played_local & {str(item) for item in exclude_ids}:
                    continue
            try:
                target_id = int(entry.get('target_id', -1))
            except (TypeError, ValueError):
                continue
            if not self._valid_player_id(target_id) or int(self.players[target_id].health or 0) <= 0:
                continue
            source_dict = entry.get('source_card')
            if not isinstance(source_dict, dict):
                continue
            try:
                source_card = CardInstance.from_dict(copy.deepcopy(source_dict))
            except Exception:
                continue
            body = entry.get('effects')
            if not isinstance(body, list) or not body:
                continue
            context = {
                'source_player': player_id,
                'target_player': target_id,
                'source_id': player_id,
                'target_id': target_id,
                'card': source_card,
                'listener_target_id': target_id,
                'listener_owner_id': player_id,
                'vars': {
                    'listener_target_id': target_id,
                    'listener_owner_id': player_id,
                    'listener_played_card_id': getattr(played_card, 'instance_id', None),
                    'listener_played_card_def_id': played_id,
                },
            }
            condition = entry.get('condition')
            if condition is not None and not self._loop_iteration_allows(player_id, source_card, condition, context):
                continue
            self._run_effect_list(player_id, source_card, body, None, context)
            if entry.get('once') is True:
                try:
                    entries.remove(entry)
                except ValueError:
                    pass

    def _atomic_card_var_change(self, player_id, card, params, log, choice, context):
        """Round 29 / 批次 X：卡牌自定义变量的"设为 / 增加"两条合并成一条。

        ``mode`` 选 ``set``（默认）或 ``add``；``card`` 选目标牌（默认当前牌），
        ``name``/``var`` 选变量名。两段实现逐条搬过来，因此钳位口径保持原样：

        * ``set`` 认 ``clamp``（0..clamp 之间）与 ``max``（取更小值）；
        * ``add`` 认 ``maximum``/``max``（上限）与 ``minimum``/``min``（下限）。

        日志沿用旧行为：只在 ``log`` 是真值且不是 ``false`` 时打印（默认静默）。
        """
        mode = str(params.get('mode', 'set') or 'set').strip().lower()
        mode = {'=': 'set', 'set_to': 'set', 'assign': 'set',
                '+': 'add', '+=': 'add', 'increase': 'add'}.get(mode, mode)
        if mode not in ('set', 'add'):
            # Round 70 / 批次 BI：写错 mode 以前静默什么都不做。
            self._reject_unknown_enum('card_var_change', 'mode', mode,
                                      {'set', 'add'}, player_id, card)
            return
        target_card = self._resolve_card_ref(player_id, params.get('card', {'ref': 'current_card'}), card)
        if target_card is None:
            return
        name = str(params.get('name', params.get('var', '')) or '')
        if not name:
            return
        store = getattr(target_card, 'custom_vars', None)
        if not isinstance(store, dict):
            store = {}
            target_card.custom_vars = store
        if mode == 'add':
            amount = self._eval_int(player_id, params.get('value', params.get('amount', 0)), card, 0)
            value = int(store.get(name, 0) or 0) + amount
            maximum = params.get('maximum', params.get('max'))
            if maximum is not None:
                try:
                    value = min(int(self._eval_int(player_id, maximum, card, value)), value)
                except (TypeError, ValueError):
                    pass
            if params.get('minimum', params.get('min')) is not None:
                try:
                    value = max(int(self._eval_int(player_id, params.get('minimum', params.get('min')), card, value)), value)
                except (TypeError, ValueError):
                    pass
        else:
            value = self._eval_int(player_id, params.get('value', 0), card, 0)
            if params.get('clamp') is not None:
                try:
                    value = max(0, min(int(params.get('clamp') or 0), value))
                except (TypeError, ValueError):
                    pass
            if params.get('max') is not None:
                try:
                    value = min(int(self._eval_int(player_id, params.get('max'), card, value)), value)
                except (TypeError, ValueError):
                    pass
        store[name] = value
        if log is not False and log:
            self.log_msg(self._format_step_log(log, target=self.pn(player_id), amount=value))

    # Round 31 / 批次 Z：``card_var_set`` / ``card_var_add`` 两个兼容垫片已删除
    # （``card_var_change(mode=...)`` 是唯一实现）。

    _reveal_card_set_payload = reveal_card_set

    def _prop_snapshot_store(self, owner_id: int, store_name: str) -> dict:
        ps = self.players[owner_id]
        store = ps.custom_vars.get(store_name)
        if not isinstance(store, dict):
            store = {}
            ps.custom_vars[store_name] = store
        return store

    def _card_zone_cards(self, owner_id: int, zone: str) -> List[CardInstance]:
        if not self._valid_player_id(owner_id):
            return []
        if zone == 'equipment':
            return [
                eq.card_instance
                for eq in list(getattr(self.players[owner_id], 'equipment', []) or [])
                if getattr(eq, 'card_instance', None) is not None
            ]
        return list(getattr(self.players[owner_id], zone, []) or [])

    def _snapshot_filtered_cards(self, owner_id: int, zone: str, params: dict,
                                 player_id: int, card) -> List[CardInstance]:
        cards = self._card_zone_cards(owner_id, zone)
        max_base = params.get('max_base', params.get('max_base_cost_e'))
        max_base_value = None
        if max_base is not None:
            max_base_value = max(0, self._eval_int(player_id, max_base, card, 0))
        if max_base_value is None:
            return cards
        filtered = []
        for zone_card in cards:
            base = int(getattr(getattr(zone_card, 'card_def', None), 'cost_e', 0) or 0)
            if base <= max_base_value:
                filtered.append(zone_card)
        return filtered

    def _snapshot_card_props_payload(self, player_id, card, params, log, choice, context):
        """Remember a card property (per instance) so it can be restored later.

        Generic counterpart of the Quantum equipment: the store lives in the
        owner's ``custom_vars`` under ``store`` and records the *original* value
        of ``property`` for every card of the zone that passes the optional
        ``max_base`` (card definition ``cost_e``) filter.
        Round 33 / 批次 AB：本方法从公开原子降为 ``snapshot(mode:"card_props")``
        的实现体。
        """
        owner_id = self._resolve_target(player_id, params.get('owner', params.get('target', 'self')))
        if not self._valid_player_id(owner_id):
            return
        zone = str(params.get('zone', 'hand') or 'hand')
        store_name = str(params.get('store', params.get('store_as', 'card_prop_snapshot')) or 'card_prop_snapshot')
        prop = str(params.get('property', params.get('prop', 'cost_e_override')) or 'cost_e_override')
        store = self._prop_snapshot_store(owner_id, store_name)
        for zone_card in self._snapshot_filtered_cards(owner_id, zone, params, player_id, card):
            key = str(getattr(zone_card, 'instance_id', '') or '')
            if not key:
                continue
            store.setdefault(key, {
                'property': prop,
                'value': copy.deepcopy(getattr(zone_card, prop, None)),
            })
        restore_info = params.get('restore_on_destroy')
        if isinstance(restore_info, dict) and card is not None:
            custom = getattr(card, 'custom_vars', None)
            if not isinstance(custom, dict):
                custom = {}
                card.custom_vars = custom
            custom['_prop_snapshot_restore'] = {
                'store': store_name,
                'owner': owner_id,
            }
        if log is not False and log:
            self.log_msg(self._format_step_log(log, target=self.pn(owner_id), source=self.pn(player_id)))

    def _restore_card_props_payload(self, player_id, card, params, log, choice, context):
        """Restore the values remembered by :meth:`_snapshot_card_props_payload`."""
        owner_id = self._resolve_target(player_id, params.get('owner', params.get('target', 'self')))
        if not self._valid_player_id(owner_id):
            return
        store_name = str(params.get('store', params.get('store_as', 'card_prop_snapshot')) or 'card_prop_snapshot')
        prop = str(params.get('property', params.get('prop', '')) or '')
        ps = self.players[owner_id]
        snapshots = ps.custom_vars.pop(store_name, {})
        if not isinstance(snapshots, dict):
            snapshots = {}
        for instance_id, original in snapshots.items():
            restored_card = self._find_card_by_instance_id(instance_id)
            if restored_card is None:
                continue
            located_owner, _, _ = self._find_card_location(restored_card)
            if located_owner is not None and located_owner != owner_id:
                continue
            if isinstance(original, dict):
                target_prop = str(original.get('property', prop or 'cost_e_override'))
                setattr(restored_card, target_prop, original.get('value'))
            else:
                setattr(restored_card, prop or 'cost_e_override', original)
        marker = params.get('clear')
        if marker:
            ps.custom_vars.pop(str(marker), None)
        if log is not False and log:
            self.log_msg(self._format_step_log(log, target=self.pn(owner_id), source=self.pn(player_id)))

    def _garden_has_sunflower_targeting(self, player_id: int) -> bool:
        return bool(self._garden_equipment_flag_targeting(player_id, 'shield_decay_immune'))

    _refresh_garden_magic_disc_bonuses = equipment_placement.refresh_garden_magic_disc_bonuses

    def _garden_magic_cutter_after_hit(self, attacker_id: int, target_id: int, damage: int):
        if damage <= 0 or not self._garden_players_are_enemies(attacker_id, target_id):
            return
        copies = len(self._garden_equipment_flag_targeting(attacker_id, 'shield_on_attack_hit'))
        if copies <= 0:
            return
        amount = copies * 2
        current = self._custom_status_value(attacker_id, 'jungle:shield', 'shield')
        self._set_custom_status_alias_group(
            attacker_id,
            'jungle:shield',
            ('jungle:shield', 'shield'),
            current + amount,
        )
        self.log_msg(f"{self.pn(attacker_id)}的魔法锯齿使其获得{amount}层护盾")

    def _run_garden_magic_pollen_owner_turn_end(self, player_id: int):
        if not self._valid_player_id(player_id):
            return
        owner = self.players[player_id]
        for eq in list(getattr(owner, 'equipment', []) or []):
            if not self._card_has_flag(getattr(eq, 'card_instance', None), 'pollen_turn_end_fracture'):
                continue
            if not self._non_stack_equipment_is_active(eq) or owner.magic < 1:
                continue
            target_id = self._equipment_effect_target_id(eq, player_id)
            if not self._valid_player_id(target_id):
                continue
            petals = self._card_total_hits(eq.card_instance)
            self._spend_resource(player_id, 'magic', 1, eq.card_instance)
            self.players[target_id].fracture += petals
            self._note_achievement_status_peak(target_id)
            self.log_msg(f"{self.pn(player_id)}的魔法花粉消耗1M，使{self.pn(target_id)}获得{petals}层破损")

    def _garden_return_first_played_card(self, player_id: int, card: CardInstance):
        if not self._valid_player_id(player_id) or card is None:
            return
        # 操纵现实（2026-10-24）：出牌消耗公共汇点——事件13沉重+1、
        # 15/16第三张牌触发、18打出的牌进对手弃牌堆。
        if getattr(self, 'reality_events', None):
            self.reality_after_card_played(player_id, card)
            if self.reality_played_card_destination(player_id, card):
                # 事件18接管去向：从本家弃牌堆移除（若已被丢入）。
                try:
                    self.players[player_id].discard.remove(card)
                except ValueError:
                    pass
        if int(getattr(self, 'current_player', -1)) != player_id or self.phase != 'action':
            return
        marker = f"{int(getattr(self, '_turn_boundary_id', 0) or 0)}:{player_id}"
        ps = self.players[player_id]
        if str(ps.custom_vars.get('garden_cat_ears_return_marker', '')) == marker:
            return
        if not self._garden_equipment_flag_targeting(player_id, 'return_first_play_each_turn'):
            return
        owner_id, zone_name, located = self._find_card_location(card)
        if owner_id != player_id or zone_name not in ('deck', 'discard') or located is None:
            return
        zone = getattr(ps, zone_name)
        try:
            zone.remove(located)
        except ValueError:
            return
        ps.add_to_hand(located)
        ps.custom_vars['garden_cat_ears_return_marker'] = marker
        self.log_msg(f"{self.pn(player_id)}的猫耳使{located.name_cn}回到手中")

    def _dispatch_own_card_countered(self, card_user_id: int, responder_id: int,
                                     countered_card: Optional[CardInstance] = None) -> bool:
        """Fire the generic ``on_own_card_countered`` event.

        Generic counterpart of ``_trigger_sewers_cheese_after_counter``: only the
        owner of the countered card learns about it, and only when the counter
        came from the opposite side.  Listener cards (equipment or hand) then
        decide what to do with it, which keeps every "when my card is countered"
        card in card data instead of the engine.
        """
        if (
            not self._valid_player_id(card_user_id)
            or not self._valid_player_id(responder_id)
            or not self._opposite_timer_side(card_user_id, responder_id)
            or countered_card is None
        ):
            return False
        self._dispatch_card_event(
            'own_card_countered',
            card_user_id,
            countered_card,
            target_id=responder_id,
            extra_context={
                'counterer_id': responder_id,
                'countered_owner_id': card_user_id,
                'countered_card_instance_id': getattr(countered_card, 'instance_id', None),
                'countered_card_def_id': getattr(countered_card, 'def_id', ''),
            },
        )
        return True

    def _sewers_neem_after_poison_health_loss(self, victim_id: int, health_lost: int) -> None:
        health_lost = max(0, int(health_lost or 0))
        if health_lost <= 0:
            return
        amount = health_lost // 2
        if amount <= 0:
            return
        for owner_id, owner in enumerate(self.players):
            for eq in list(getattr(owner, 'equipment', []) or []):
                if not self._card_has_flag(getattr(eq, 'card_instance', None), 'heals_target_on_poison_loss'):
                    continue
                if not self._non_stack_equipment_is_active(eq):
                    continue
                target_id = self._equipment_effect_target_id(eq, owner_id)
                if target_id == victim_id or not self._valid_player_id(target_id):
                    continue
                target = self.players[target_id]
                before = int(getattr(target, 'health', 0) or 0)
                target.heal(amount)
                healed = max(0, int(getattr(target, 'health', 0) or 0) - before)
                if healed > 0:
                    self.log_msg(f"{self.pn(owner_id)}的苦楝使{self.pn(target_id)}回复{healed}H")

    def _sewers_grow_toilet_paper_power(self, target_id: int) -> None:
        if not self._valid_player_id(target_id):
            return
        for hand_card in list(getattr(self.players[target_id], 'hand', []) or []):
            if not self._card_has_flag(hand_card, 'grows_on_physical_damage'):
                continue
            custom = getattr(hand_card, 'custom_vars', {}) or {}
            gained = max(0, int(custom.get('sewers_toilet_paper_power', 0) or 0))
            if gained >= 24:
                continue
            custom['sewers_toilet_paper_power'] = gained + 1
            hand_card.custom_vars = custom
            hand_card.power_value = clamp_card_power(int(getattr(hand_card, 'power_value', 0) or 0) + 1)
            hand_card.instance_flags.add('power')

    def _arctic_trigger_snowballs_after_play(self, player_id: int, played_card: Optional[CardInstance]):
        if not self._valid_player_id(player_id) or played_card is None:
            return
        if self._card_flag_or_legacy_mark(played_card, 'skip_legacy_snowball_replay'):
            return
        if self.current_player != player_id or self.phase != 'action':
            return
        entries = self.players[player_id].custom_vars.get('arctic_snowballs')
        if not isinstance(entries, list) or not entries:
            return
        for entry in list(entries):
            try:
                target_id = int(entry.get('target_id', -1))
            except Exception:
                continue
            if not self._valid_player_id(target_id) or self.players[target_id].health <= 0:
                continue
            card_data = entry.get('source_card') if isinstance(entry, dict) else None
            if isinstance(card_data, dict):
                source_card = CardInstance.from_dict(card_data)
            else:
                # Round 10 built-in fallback: legacy records without a payload.
                source_card = CardInstance(self._legacy_fallback_def_id('snowball'))
            dealt = self.deal_attack_damage(
                target_id,
                self._modified_attack_damage(2, source_card),
                1,
                attacker_id=player_id,
                source_card=source_card,
            )
            if dealt > 0:
                self._arctic_add_frost(target_id, 1)

    def _atomic_crit_multiplier_add(self, player_id, card, params, log, choice, context):
        amount = float(params.get('amount', 0.5) or 0.5)
        temporary = bool(params.get('temporary', False))
        for target_id in self._resolve_targets(player_id, params.get('target', 'target')):
            if not self._valid_player_id(target_id):
                continue
            ps = self.players[target_id]
            key = 'hel_crit_multiplier_turn_bonus' if temporary else 'hel_crit_multiplier_bonus'
            try:
                before = float(ps.custom_vars.get(key, 0) or 0)
            except Exception:
                before = 0.0
            ps.custom_vars[key] = before + amount
            self._hel_sync_crit_multiplier_display(target_id)
            self.log_msg(log or f"{self.pn(target_id)}暴击倍率+{amount:g}×")

    _run_auto_play_queue_turn_start = queued_auto_play.run_turn_start_auto_play

    def _run_ocean_auto_cards_turn_start(self, player_id: int):
        """Compatibility entry point for the turn-start auto-play queue."""
        self._run_auto_play_queue_turn_start(player_id)

    def _atomic_status_op(self, player_id, card, params, log, choice, context):
        """Round 33 / 批次 AC：``status_op`` 伞（``status_add_named`` /
        ``status_remove_named`` / ``clear_statuses`` / ``settle_status`` 四合一）。

        统一参数 ``op``：``add``（缺省，叠层；``mode:"set"`` 即旧
        ``set_status_named``）、``remove``（减层/清空）、``clear``（preset 名单式
        清状态）、``settle``（DoT 结算）。四段实现体与合并前逐字一致
        （``add`` / ``remove`` 走既有的 ``_apply_status_*_family``）。
        """

        op = str(params.get('op', params.get('action', '')) or '').strip().lower()
        forwarded = dict(params)
        forwarded.pop('op', None)
        forwarded.pop('action', None)
        if op in ('', 'add', 'apply', 'stack'):
            return self._status_add_named_payload(player_id, card, forwarded, log, choice, context)
        if op in ('set',):
            forwarded['mode'] = 'set'
            return self._status_add_named_payload(player_id, card, forwarded, log, choice, context)
        if op in ('remove', 'reduce', 'decay'):
            return self._status_remove_named_payload(player_id, card, forwarded, log, choice, context)
        if op in ('clear', 'purge', 'clear_all'):
            return self._status_op_clear_payload(player_id, card, forwarded, log, choice, context)
        if op in ('settle', 'resolve', 'tick'):
            return self._status_op_settle_payload(player_id, card, forwarded, log, choice, context)
        self._log_mod_runtime_error(
            'status_op', RuntimeError(f'unsupported op: {op}'), player_id, card,
        )

    def _status_add_named_payload(self, player_id, card, params, log, choice, context):
        """Round 31 / 批次 Z：``status_add_named`` 现在用 ``mode`` 区分加/设。

        ``mode`` 缺省 ``add``（层数叠加）；``mode:"set"`` 即旧
        ``set_status_named``（把状态设为 N 层，``stack`` 仍是它的默认值来源）。
        两个名字的参数面完全一致，合并后只多一个 ``mode`` 键。
        """

        mode = str(params.get('mode', 'add') or 'add').strip().lower()
        mode = {'=': 'set', 'set_to': 'set', 'assign': 'set', 'replace': 'set',
                'stack': 'add', '+': 'add', '+=': 'add', 'increase': 'add'}.get(mode, mode)
        op = 'set_status_named' if mode == 'set' else 'status_add_named'
        self._apply_status_add_family(player_id, card, params, log, op=op)

    # Round 30 / 批次 Y：旧写法 ``add_status`` / ``remove_status`` / ``set_status``
    # （Round 15 起是"未写 ``log`` 时默播报层数"的真原子）已随零用量清理删除。
    # 规范写法 ``status_add_named`` / ``status_remove_named`` 现在**只**按步骤
    # 自己写的 ``log`` 决定战报（``log:true`` 就是旧默认那句），因此
    # ``STATUS_LEGACY_ANNOUNCING_OPS`` 也一并消失。
    # Round 31 / 批次 Z：``set_status_named`` 也并进 ``status_add_named(mode:"set")``。

    def _status_family_status_list(self, player_id, card, params):
        raw_statuses = params.get('statuses')
        if isinstance(raw_statuses, (list, tuple)):
            return [
                str(self._step_text_value(player_id, card, item)).strip()
                for item in raw_statuses
                if str(self._step_text_value(player_id, card, item)).strip()
            ]
        return [str(self._step_text_value(player_id, card, params.get('status', ''))).strip()]

    def _apply_status_add_family(self, player_id, card, params, log, *, op):
        """Target / amount resolution shared by the ``add`` and ``set`` spellings."""

        status_list = self._status_family_status_list(player_id, card, params)
        if not any(status_list):
            return
        default_amount = params.get('stack', 1) if op == 'set_status_named' else 1
        amount = self._eval_int(player_id, params.get('amount', default_amount), card, 1)
        for tid in self._resolve_targets(player_id, params.get('target', 'self')):
            for status in status_list:
                self._apply_status_op(
                    player_id, card, params, log, op, tid, status, amount,
                    clear_all=False, context=None,
                )

    def _apply_named_status_step(self, player_id, card, params, log, tid, status: str, amount: int):
        """Backwards-compatible wrapper for the pre-batch-3 entry point."""

        self._apply_status_op(
            player_id, card, params, log, 'status_add_named', tid, status, amount,
            clear_all=False, context=None,
        )

    def _status_attr_field(self, status: str) -> str:
        """Player attribute that stores *status* (union of both historic maps)."""

        return {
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
        }.get(str(status or '').strip(), '')

    def _status_stack_value(self, target_id: int, status_id, *, ignore_immunity: bool = False) -> int:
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
        immune_key = status_text.split(':')[-1] in ('status_immune', 'immune', '状态免疫')
        if immune_key:
            return 1 if self._is_status_immune(target_id) else 0
        if self._is_status_immune(target_id) and not ignore_immunity:
            # 状态免疫只压制生效：写入照常，读取按 0 计（两条路径一致）。
            return 0
        if status_text in self._arctic_frost_keys():
            return max(0, int(self._arctic_frost_value(target_id) or 0))
        if self._status_alias_declaration(status_text):
            return max(0, int(self._status_alias_value_for(
                target_id, self._status_alias_declaration(status_text)) or 0))
        if status_text in self._unable_counter_keys():
            return max(0, int(self._unable_counter_value(target_id) or 0))
        attr = self._status_attr_field(status_text)
        if attr:
            # ``attack_blocked`` / ``vulnerable`` / ``装备保护`` 这类属性不在
            # ``_get_status_count`` 的硬编码表里，必须按同一张属性表读。
            return max(0, int(getattr(self.players[target_id], attr, 0) or 0))
        definition = self._get_v2_status_def(status_text)
        if isinstance(definition, dict):
            stack_keys = definition.get('stack_keys')
            if isinstance(stack_keys, (list, tuple, set)):
                names = [str(key) for key in stack_keys if str(key or '')]
                if names:
                    # 存储口径与读侧口径都要按声明的层数键求和。
                    return max(0, self._custom_status_value(target_id, *names))
        if ignore_immunity:
            # 存储口径：直接读 ``custom_statuses``（``_get_status_count`` 自己会按免疫压制）
            store = getattr(self.players[target_id], "custom_statuses", {}) or {}
            return max(0, int(store.get(status_text, 0) or 0))
        return max(0, int(self._get_status_count(target_id, status_text) or 0))

    def _fire_status_change_events(self, target_id: int, status_id: str, before: int, after: int) -> None:
        """``on_apply`` / ``on_remove`` status events on the 0 <-> positive edges."""

        delta = int(after) - int(before)
        if delta and getattr(self, 'v2_event_hooks', None):
            # Round 56 / 批次 AT：状态层数变化也走**模组级事件钩子**——
            # ``on_status_added`` / ``on_status_removed`` 以前只在 VALID_EVENT_HOOKS
            # 里登记、引擎从不触发，写出来是静默无效果。现在每次真实变化都触发一次
            # （``vars`` 里带 ``status``/``amount``，``event_value`` = 变化量绝对值）。
            active = getattr(self, '_active_effect_context', None)
            source_id = target_id
            if isinstance(active, dict):
                candidate = active.get('source_player')
                if isinstance(candidate, int) and 0 <= candidate < len(self.players):
                    source_id = candidate
            self._run_v2_event_hooks(
                'on_status_added' if delta > 0 else 'on_status_removed',
                {
                    'source_player': source_id,
                    'target_player': target_id,
                    'vars': {'status': status_id, 'amount': abs(delta)},
                    'current_action': {'status': status_id, 'amount': abs(delta)},
                },
                abs(delta),
            )
        runner = getattr(self, '_run_v2_status_event', None)
        if not callable(runner):
            return
        # 每次真实增减都触发一次（不只 0↔正的边沿）；``on_apply`` / ``on_remove``
        # 仍保持旧的边沿语义，数据按需要选。
        if delta > 0:
            runner(target_id, status_id, 'on_status_added', {'amount': delta})
        elif delta < 0:
            runner(target_id, status_id, 'on_status_removed', {'amount': -delta})
        if before <= 0 < after:
            runner(target_id, status_id, 'on_apply', {'amount': after - before})
        elif before > 0 and after <= 0:
            runner(target_id, status_id, 'on_remove', {'amount': before})

    def _status_op_log_line(self, op, log_value, source_id, target_id, status, mode,
                            requested, layers, before, after):
        """Battle-log contract of the status family (Round 15 / batch 3).

        ``log: false`` mutes, a string is a data-authored template
        (``{target}`` / ``{source}`` / ``{amount}`` / ``{status}``), and
        ``log: true`` asks for the classic announce line.  Round 30 / 批次 Y
        删掉旧写法之后，未写 ``log`` 一律安静（旧 ``add_status`` /
        ``remove_status`` / ``set_status`` 的"默认播报"要显式写 ``log: true``）。
        """

        applied = int(after) - int(before)
        label = self._status_log_label(status)
        immune_key = str(status).split(':')[-1] in ('status_immune', 'immune', '状态免疫')
        if isinstance(log_value, str):
            if not log_value:
                return None
            if mode in ('remove', 'clear'):
                return self._format_step_log(
                    log_value, target=self.pn(target_id), source=self.pn(source_id),
                    amount=layers, status=label,
                )
            return self._format_step_log(
                log_value, target=self.pn(target_id), amount=requested, status=label,
            )
        if log_value is not True:
            return None
        if immune_key:
            if mode == 'set':
                return f"{self.pn(target_id)}{'获得' if after > 0 else '失去'}状态免疫"
            if applied > 0:
                return f"{self.pn(target_id)}获得状态免疫"
            if applied < 0:
                return f"{self.pn(target_id)}失去状态免疫"
            return None
        if mode == 'set':
            return f"{self.pn(target_id)}的{label}变为{after}层"
        if not applied:
            return None
        return f"{self.pn(target_id)}{'+' if applied > 0 else '-'}{abs(applied)}层{label}"

    def _apply_status_op(self, player_id, card, params, log_value, op, target_id, status, amount,
                         *, clear_all: bool = False, context=None) -> int:
        """Apply / remove / set one named status on one target (shared by both paths).

        Returns the applied delta (``after - before``) as the readers see it.

        Every status step (``status_add_named`` / ``set_status_named`` /
        ``status_remove_named`` / ``clear_statuses``) funnels here, so the
        mechanisms below behave the same whichever name the data uses:

        * alias groups declared by card data (``status_aliases``) + legacy fields;
        * the arctic frost 60-layer cap and its alias group;
        * ``ocean:unable_counter`` (custom key + current-hand sweep);
        * ``status_immune`` (always stored, reads stay suppressed, key group cleared);
        * achievement peaks (``_note_achievement_status_peak``);
        * ``stacking`` (``unique`` / ``duration``) and ``keep_when_zero``;
        * ``on_apply`` / ``on_remove`` status events on the 0 <-> positive edges;
        * the battle-log contract documented on :meth:`_status_op_log_line`.
        """

        if not self._valid_player_id(target_id) or not status:
            return 0
        params = params if isinstance(params, dict) else {}
        if not params.get('bypass_mask'):
            from gtn.rules.declared_card_effects import blocks_special_effect_interference
            if blocks_special_effect_interference(self, target_id):
                return 0
        if self._status_application_blocked(target_id, status):
            return 0
        status_text = str(status).strip()
        if not status_text:
            return 0
        try:
            requested = int(amount or 0)
        except (TypeError, ValueError):
            requested = 0
        if op == 'set_status_named':
            mode = 'set'
        elif op == 'status_remove_named':
            mode = 'clear' if clear_all else 'remove'
        else:
            mode = 'add'
        layers = requested
        if mode == 'remove':
            # Round 30 / 批次 Y：旧写法 ``remove_status``（一贯"至少减 1 层"）已删除，
            # 这里统一按 ``amount`` 精确减少。
            if layers <= 0:
                # ``status_remove_named`` 的 0 层是"清空"（见 _apply_status_remove_family）。
                mode = 'clear'

        ps = self.players[target_id]
        status_key = status_text.split(':')[-1]
        before = self._status_stack_value(target_id, status_text)
        # 状态事件边沿用**存储口径**（免疫不压制）：免疫时写入照常，事件也该照常触发。
        event_before = self._status_stack_value(target_id, status_text, ignore_immunity=True)

        # 霜冻：别名组与 60 层上限由 arctic 助手掌管（默认文案也在那里）。
        if mode == 'add' and status_text in self._arctic_frost_keys():
            template = ''
            if isinstance(log_value, str) and log_value:
                template = self._format_step_log(
                    log_value, target=self.pn(target_id), amount=requested,
                    status=self._status_log_label(status_text),
                )
            self._arctic_add_frost(target_id, layers, template)
            after = self._status_stack_value(target_id, status_text)
            self._fire_status_change_events(target_id, status_text, before, after)
            return after - before

        attr = self._status_attr_field(status_text)
        if attr:
            current = int(getattr(ps, attr, 0) or 0)
            if mode == 'set':
                value = max(0, layers)
            elif mode == 'clear':
                value = 0
            elif mode == 'remove':
                value = max(0, current - layers)
            else:
                value = max(0, current + layers)
            setattr(ps, attr, value)
        elif status_text in self._arctic_frost_keys():
            current = self._arctic_frost_value(target_id)
            if mode == 'set':
                value = max(0, layers)
            elif mode == 'clear':
                value = 0
            elif mode == 'remove':
                value = max(0, current - layers)
            else:
                value = max(0, current + layers)
            self._arctic_set_frost_value(target_id, value)
        elif status_text in self._unable_counter_keys():
            current = self._unable_counter_value(target_id)
            if mode == 'set':
                value = max(0, layers)
            elif mode == 'clear':
                value = 0
            elif mode == 'remove':
                value = max(0, current - layers)
            else:
                value = max(0, current + layers)
            self._set_unable_counter_value(target_id, value)
        elif self._status_alias_declaration(status_text):
            declaration = self._status_alias_declaration(status_text)
            current = self._status_alias_value_for(target_id, declaration)
            if mode == 'set':
                value = max(0, layers)
            elif mode == 'clear':
                value = 0
            elif mode == 'remove':
                value = max(0, current - layers)
            else:
                value = max(0, current + layers)
            self._set_status_alias_value_for(target_id, declaration, value)
        elif status_key in ('status_immune', 'immune', '状态免疫'):
            ps.custom_statuses = getattr(ps, 'custom_statuses', {})
            for key in ('status_immune', 'immune', '状态免疫'):
                ps.custom_statuses.pop(key, None)
            if mode in ('add', 'set') and layers > 0:
                ps.custom_statuses['status_immune'] = 1
            elif mode == 'remove' and before - layers > 0:
                ps.custom_statuses['status_immune'] = 1
        elif status_key in ('invincible', 'invulnerable', '无敌'):
            # Round 103 / 批次 DD：无敌从 ``player_status_layers`` 并进 ``status_op``
            # （反馈 #177：两个原子功能几乎重复）。语义逐条照搬旧实现：
            # 施加走 ``_set_invincible_until_next_own_turn_end``（带回合簿记），
            # ``log: false`` 静音；清除时把开关和簿记一起复位。
            ps = self.players[target_id]
            if mode in ('remove', 'clear'):
                ps.invincible = False
                ps.invincible_until_player = None
                if log_value is not False and isinstance(log_value, str) and log_value:
                    self.log_msg(self._format_step_log(
                        log_value, target=self.pn(target_id), source=self.pn(player_id),
                        status='无敌'))
            else:
                self._set_invincible_until_next_own_turn_end(target_id)
                if log_value is not False:
                    self.log_msg(self._format_step_log(
                        log_value if isinstance(log_value, str) and log_value
                        else f"{self.pn(target_id)}获得无敌直到下一个自己回合结束",
                        target=self.pn(target_id), source=self.pn(player_id), amount=layers))
        else:
            definition = self._get_v2_status_def(status_text)
            definition = definition if isinstance(definition, dict) else {}
            stacking = str(definition.get('stacking') or 'stack')
            ps.custom_statuses = getattr(ps, 'custom_statuses', {})
            raw_stack_keys = definition.get('stack_keys')
            storage_keys = [
                str(key) for key in raw_stack_keys
                if str(key or '')
            ] if isinstance(raw_stack_keys, (list, tuple, set)) else []
            if storage_keys:
                current = self._custom_status_value(target_id, *storage_keys)
            else:
                current = int(ps.custom_statuses.get(status_text, 0) or 0)
            if mode == 'set':
                value = 1 if stacking == 'unique' and layers > 0 else max(0, layers)
            elif mode == 'clear':
                value = 0
            elif mode == 'remove':
                value = max(0, current - layers)
            elif stacking == 'unique':
                value = 1 if layers > 0 else max(0, current)
            elif stacking == 'duration':
                value = max(current, max(0, layers))
            else:
                value = max(0, current + layers)
            # 声明式上限：``max_stack``（0 / 缺省 = 不限）。官方状态也用同一字段，
            # 例如霜冻的 60 层上限；以前只有引擎里硬编码的那几条才吃得到上限。
            try:
                max_stack = max(0, int(definition.get('max_stack') or 0))
            except (TypeError, ValueError):
                max_stack = 0
            if max_stack > 0 and value > max_stack:
                value = max_stack
            keep_zero = bool(
                definition.get('keep_when_zero') or definition.get('keep_zero')
                or self._status_keep_when_zero(status_text)
            )
            if storage_keys:
                # 状态声明了多个层数键：写到第一个键，其余旧键清掉，读取端
                # 之后只会在第一个键上看到层数，不会再出现"两份层数相加"。
                primary_key = storage_keys[0]
                for key in storage_keys[1:]:
                    ps.custom_statuses.pop(key, None)
                if value <= 0:
                    if keep_zero:
                        ps.custom_statuses[primary_key] = 0
                    else:
                        ps.custom_statuses.pop(primary_key, None)
                else:
                    ps.custom_statuses[primary_key] = value
            elif value <= 0:
                if keep_zero:
                    ps.custom_statuses[status_text] = 0
                else:
                    ps.custom_statuses.pop(status_text, None)
            else:
                ps.custom_statuses[status_text] = value

        self._normalize_status_value(ps, status_text)
        self._note_achievement_status_peak(target_id)
        after = self._status_stack_value(target_id, status_text)
        event_after = self._status_stack_value(target_id, status_text, ignore_immunity=True)
        self._fire_status_change_events(target_id, status_text, event_before, event_after)
        if mode != 'clear':
            line = self._status_op_log_line(
                op, log_value, player_id, target_id, status_text, mode,
                requested, layers, before, after,
            )
            if line:
                self.log_msg(line)
        return after - before

    def _status_remove_named_payload(self, player_id, card, params, log, choice, context):
        # Round 33 / 批次 AC：``status_op(op:"remove")`` 的实现体。
        self._apply_status_remove_family(player_id, card, params, log, op='status_remove_named')

    def _apply_status_remove_family(self, player_id, card, params, log, *, op):
        """Target / amount resolution of the ``set_status_named`` / remove family.

        ``status_remove_named`` without an explicit ``amount`` keeps its
        historical "clear this status" behaviour; every other spelling removes
        that many layers.  Round 30 / 批次 Y 删掉了 ``remove_status``（"至少减
        1 层"的旧默认），要那个语义就显式写 ``amount: 1``。
        """

        status = str(params.get('status', '')).strip()
        raw_amount = params.get('amount', params.get('layers'))
        reduce_amount = 0
        if raw_amount is not None:
            try:
                reduce_amount = max(0, int(self._eval_int(player_id, raw_amount, card, 0) or 0))
            except Exception:
                reduce_amount = 0
        # Historical quirk kept on purpose: ``status_remove_named`` has no
        # "remove zero layers" mode - without an amount (or with ``0``) it clears
        # the status, which is what the pre-batch-3 atom did.
        clear_all = op == 'status_remove_named' and reduce_amount <= 0
        for tid in self._resolve_targets(player_id, params.get('target', 'self')):
            self._apply_status_op(
                player_id, card, params, log, op, tid, status, reduce_amount,
                clear_all=clear_all, context=None,
            )

    def _remove_named_status_layers(self, target_id: int, status: str, amount: int) -> None:
        """Reduce one named status by *amount* layers (never below zero)."""
        if not self._valid_player_id(target_id) or amount <= 0 or not status:
            return
        ps = self.players[target_id]
        attr = {
            'poison': 'poison', '中毒': 'poison',
            'burn': 'fire', 'fire': 'fire', '灼烧': 'fire',
            'toxic': 'toxic', '淬毒': 'toxic',
            'dodge': 'dodge', '闪避': 'dodge',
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
        }.get(status)
        if attr is not None and hasattr(ps, attr):
            setattr(ps, attr, max(0, int(getattr(ps, attr, 0) or 0) - amount))
            return
        getter = getattr(self, '_custom_status_value', None)
        setter = getattr(self, '_set_custom_status_value', None)
        if callable(getter) and callable(setter):
            try:
                current = max(0, int(getter(target_id, status) or 0))
                setter(target_id, status, max(0, current - amount))
                return
            except Exception:
                pass
        ps.custom_statuses = getattr(ps, 'custom_statuses', {})
        if status in ps.custom_statuses:
            ps.custom_statuses[status] = max(0, int(ps.custom_statuses.get(status, 0) or 0) - amount)

    def _sync_custom_var_alias(self, ps, name: str):
        # 设计 2026-09-29：三角形状态已随改版废弃——「三角形层数」不再同步
        # triangle_stacks（模组写这个变量只是普通数值，无任何效果），
        # 图鉴/术语/编辑器词表同步移除；字段保留仅为旧回放兼容。
        try:
            value = int(self._scalar_value(ps.custom_vars.get(name, 0), 0))
        except Exception:
            value = 0
        if name == '\u5496\u5561\u9996\u6b21\u4f7f\u7528':
            ps.coffee_first_use = bool(value)

    def _atomic_player_var_change(self, player_id, card, params, log, choice, context):
        """Round 29 / 批次 X：玩家自定义变量的五个同形原子合并成一条。

        覆盖 ``var_set`` / ``var_add`` / ``var_sub`` / ``var_mul`` / ``var_div``：
        ``mode`` 选 ``set`` / ``add`` / ``sub`` / ``mul`` / ``div``（也认
        ``assign`` / ``=`` / ``+=`` / ``-=`` / ``*=`` / ``/=`` 这些符号写法）。
        五段实现逐条搬到这里，因此默认值与边界都保持原样：

        * ``set``：名字走 ``_step_text_value``（可写取值表达式），值走
          ``_eval_var_assignment_value``（赋值口径，可写表达式）；
        * ``add`` / ``sub``：值走 ``_eval_int``，默认 0；
        * ``mul`` / ``div``：值走 ``_eval_int``，默认 1；
        * ``div`` 除数为 0 时保持原值不变（旧 ``var_div`` 的保护）。

        与 ``set_var`` / ``add_var``（运行时临时变量）的区别见《引擎原子与数据步骤
        清单》§27：这三个名字写的是**玩家变量**（``custom_vars``），不是步骤临时变量。
        """
        mode = str(params.get('mode', params.get('op_mode', 'set')) or 'set').strip().lower()
        mode = {
            '=': 'set', 'assign': 'set', 'set_to': 'set', 'write': 'set',
            '+': 'add', '+=': 'add',
            '-': 'sub', '-=': 'sub',
            '*': 'mul', '*=': 'mul',
            '/': 'div', '/=': 'div',
        }.get(mode, mode)
        if mode not in ('set', 'add', 'sub', 'mul', 'div'):
            # Round 70 / 批次 BI：写错 mode 以前静默什么都不做。
            self._reject_unknown_enum('player_var_change', 'mode', mode,
                                      {'set', 'add', 'sub', 'mul', 'div'}, player_id, card)
            return
        for target_ref in self._var_target_refs(player_id, params.get('target', 'self')):
            store = self._var_store_for_target(player_id, target_ref)
            if mode == 'set':
                name = str(self._step_text_value(
                    player_id, card, params.get('name', params.get('var', 'var')),
                ))
            else:
                name = str(params.get('name', params.get('var', 'var')))
            with self._read_status_var_for_mutation(target_ref, name):
                if mode == 'set':
                    value = self._eval_var_assignment_value(player_id, params.get('value', 0), card)
                else:
                    default = 1 if mode in ('mul', 'div') else 0
                    value = self._eval_int(player_id, params.get('value', default), card, default)
            if mode == 'set':
                store[name] = value
            else:
                current = int(self._scalar_value(store.get(name, 0), 0))
                if mode == 'add':
                    store[name] = current + int(value)
                elif mode == 'sub':
                    store[name] = current - int(value)
                elif mode == 'mul':
                    store[name] = current * int(value)
                else:
                    divisor = int(value)
                    store[name] = current if divisor == 0 else current // divisor
            if isinstance(target_ref, int):
                self._sync_custom_var_alias(self.players[target_ref], name)

    # Round 31 / 批次 Z：``var_set`` 兼容垫片已删除（``player_var_change(mode:"set")``
    # 是唯一实现；Round 30 已把 ``countdown_var`` 的内部调用改到规范名）。

    # Round 48 / 批次 AL：``list_modify`` 已删除——列表写值现在是
    # ``player_var_change(mode:"set")`` + ``collection_op`` 的组合
    # （``mode:"set"`` 现在也写列表，逐项走 ``_serializable_list_item``）。
    # 五个 mode 的替代写法见 ``mod_spec_v2.REMOVED_ATOMIC_OPS["list_modify"]``；
    # 唯一在用卡 bio:job_application 的判定与对拍见 `.codex-tmp/round48/rd48.md`。

    # Round 32 / 批次 AA：``for_each_list`` 已并入
    # ``for_each(source: <列表表达式>)``（``_engine_loop_resolver`` 认得
    # ``list_var``/``zone_list`` 这些引擎列表词表，默认变量名同样是 ``item``），
    # ``for_each_selected_card`` 并入 ``for_each(bind:"selected_card")``。

    def _equipment_matches_loop_filter(self, player_id, eq, params, card):
        loop_filter = str(params.get('filter', 'all') or 'all')
        if loop_filter in ('all', 'any'):
            return True
        if loop_filter in ('destroyable', 'can_destroy'):
            return 'indestructible' not in eq.card_instance.flags
        if loop_filter in ('indestructible', 'cannot_destroy'):
            return 'indestructible' in eq.card_instance.flags
        if loop_filter in ('named', 'card_id'):
            expected = ''
            selector = params.get('card')
            if selector is not None:
                expected = self._resolve_card_id_ref(player_id, selector, card)
            expected = expected or str(params.get('card_id', '') or '')
            return bool(expected) and eq.def_id == expected
        if loop_filter in ('current_target', 'effect_target'):
            target_id = self._resolve_target(player_id, params.get('effect_target', params.get('target', 'self')))
            return getattr(eq, 'effect_target', getattr(eq, 'owner', -1)) == target_id
        return True

    def _equipment_op_each_payload(self, player_id, card, params, log, choice, context):
        # Round 33 / 批次 AC：``equipment_op(mode:"each")`` 的实现体（旧
        # ``for_each_equipment``：逐件装备跑 ``body`` 子步骤）。
        body = params.get('body', []) or []
        targets = self._resolve_targets(player_id, params.get('target', 'self'))
        previous_selected = (context or {}).get('selected_equipment_instance_id') if isinstance(context, dict) else None
        loop_items = []
        for target_id in targets:
            if not (0 <= target_id < len(self.players)):
                continue
            for eq in list(self.players[target_id].equipment):
                if self._equipment_matches_loop_filter(player_id, eq, params, card):
                    loop_items.append((target_id, eq))
        try:
            for index, (owner_id, eq) in enumerate(loop_items, start=1):
                loop_context = {
                    **(context or {}),
                    'selected_equipment_instance_id': eq.card_instance.instance_id,
                    'selected_equipment_owner_id': owner_id,
                    'equipment_index': index,
                }
                try:
                    self._run_effect_list(player_id, card, body, choice, loop_context)
                except ModLoopContinue:
                    continue
                except ModLoopBreak:
                    break
        finally:
            if isinstance(context, dict) and previous_selected is not None:
                context['selected_equipment_instance_id'] = previous_selected

    def use_trigger(self, player_id: int, equipment_instance_id: int, target_player_id: int = -1) -> dict:
        if self.current_player != player_id:
            return {'success': False, 'error': '不是你的回合'}
        return activate_equipment_trigger(self, player_id, equipment_instance_id, target_player_id)

    def _chosen_equipment_trigger_target(
        self, player_id: int, _equipment: EquipmentInstance, requested_target: int,
    ) -> int:
        try:
            target_id = int(requested_target)
        except Exception:
            target_id = -1
        return target_id if 0 <= target_id < len(self.players) else 1 - player_id
