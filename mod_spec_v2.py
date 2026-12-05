import hashlib
import json
import re
from typing import Any, Dict, Tuple

from gtn.rules.atomic_catalog import ENGINE_ATOM_NAMES as _ENGINE_ATOM_NAMES
from gtn.rules.damage_types import DAMAGE_TYPE_MAGIC, DAMAGE_TYPE_PHYSICAL


# Shared request UI fields used by both package validation and the runtime.
INPUT_VALUE_TYPES = ("text", "string", "number", "int", "float")
REQUEST_UI_ON_INVALID_VALUES = ("close", "keep")
TEXT_INPUT_HARD_MAX_LENGTH = 200
TEXT_INPUT_MODERATIONS = ("mask", "reject", "off")
TEXT_INPUT_NORMALIZES = ("none", "trim", "lower", "trim_lower")


PILE_ZONES = ("hand", "deck", "discard", "exile")
CARD_ZONES = (*PILE_ZONES, "equipment")
PILE_POSITIONS = ("top", "bottom", "random", "random_top")
_MOVE_STEP_FIELDS = {"op", "mode", "log", "condition", "run_if", "unless"}
_MOVE_TARGET_FIELDS = {"target", "first", "exclude", "allow_self", "relation", "target_filter"}
MOVE_CARD_ZONES = {
    "move": CARD_ZONES,
    "batch": ("deck", "discard", "exile"),
    "random": ("hand",),
}
MOVE_CARD_DESTINATION_FIELDS = {
    "effect_target": "equipment", "overflow": "hand", "log_transfer": "hand",
    "count_as_active_discard": "discard",
}
HAND_OVERFLOW = ("skip", "discard", "enter")
MOVE_CARD_FIELDS = {
    "move": _MOVE_STEP_FIELDS | _MOVE_TARGET_FIELDS | {
        "zone", "card", "position", "effect_target", "overflow", "count_as_active_discard", "log_transfer",
    },
    "batch": _MOVE_STEP_FIELDS | _MOVE_TARGET_FIELDS | {
        "zone", "source_zone", "cards", "filter", "position", "amount", "count_as_active_discard", "empty_log",
    },
    "random": _MOVE_STEP_FIELDS | _MOVE_TARGET_FIELDS | {
        "zone", "source_zone", "amount", "tags", "filter", "per_card", "empty_log",
    },
    "remove": _MOVE_STEP_FIELDS | {"card"},
    "swap_hands": _MOVE_STEP_FIELDS | {"source", "target"},
    "transform": _MOVE_STEP_FIELDS | {"card", "into", "run_equip_effects", "preserve_instance_id"},
}
CARD_TYPES = ("thorn", "bloom", "root", "guard")
FIRST_DRAFT_OFFER = "first_draft_offer"
CARD_QUERY_FILTERS = frozenset({
    "card_type", "def_id", "require_selectable", "exclude_self", "exclude_error",
    "require_flags", "exclude_flags", "condition",
    "max_base_cost_e", "min_cost_e", "max_cost_e", "max_paid_e",
})
CARD_POOL_FIELDS = frozenset({"card_type", "exclude", "base_cost_e"})
TURN_SCHEDULE_EVENTS = {
    "normal": "target_turn_start",
    "after_status_clear": "target_turn_start_after_status_clear",
    "after_turn_start_draw": "target_turn_start_after_draw",
    "turn_end": "target_turn_end",
}
SCHEDULE_EVENTS = frozenset((*TURN_SCHEDULE_EVENTS.values(), "card_played"))
SCHEDULE_MAX_OCCURRENCES = 999
CREATE_CARD_DUPLICATE_POLICIES = ("skip", "penalty", "after_entry", "defer")
CREATE_CARD_PROPERTIES = frozenset({
    "cost_e", "cost_m", "charge_value", "power_value", "power_base",
    "fusion_level", "fission_level", "extra_hits", "bonus_damage",
    "swift_value", "magic_swift_value", "heavy_value",
})
COPY_CARD_BASES = ("live", "printed", "before_play")
_CARD_DESTINATION_FIELDS = {
    "zone", "target", "effect_target", "position", "overflow", "on_duplicate", "tags", "properties",
}
CREATE_CARD_FIELDS = frozenset({"card", "amount", *_CARD_DESTINATION_FIELDS})
COPY_CARD_FIELDS = frozenset({
    "card", "basis", "scale", "reset_after_play", "setup_modifiers", "filter",
    "pay_selection", "then", *_CARD_DESTINATION_FIELDS,
})
QUEUED_COPY_FIELDS = COPY_CARD_FIELDS - {
    "card", "basis", "zone", "target", "effect_target", "position", "filter", "pay_selection", "then",
}
AUTO_PLAY_MODES = ("card", "copy", "zone_top", "queue")
AUTO_PLAY_CARD_ONLY_FIELDS = frozenset({"defer", "source_zone", "add_properties", "default_target", "as"})
AUTO_PLAY_SOURCE_ZONES = ("deck", "discard", "exile")
AUTO_PLAY_COST_PROPERTIES = frozenset({"temp_swift_value", "temp_heavy_value", "temp_magic_heavy_value"})
COPY_SCALE_PROPERTIES = (CREATE_CARD_PROPERTIES - {"cost_e", "cost_m"}) | {
    "temp_swift_value", "temp_heavy_value", "temp_magic_heavy_value",
}
SELECTION_PRICE_RESOURCES = ("elixir", "magic")
HEALTH_MODES = ("heal", "lose", "set", "swap", "revive")
RESOURCE_AMOUNT_FIELDS = {"gain": "delta", "spend": "amount", "transfer": "amount", "aura_recovery": "amount"}
VALUE_STEP_MODES = {
    "card_prop_change": ("set", "add", "mul"),
    "equipment_prop_change": ("set", "add"),
    "player_prop_change": ("set", "add"),
    "player_stat_change": ("set", "add", "remove"),
    "card_var_change": ("set", "add"),
    "player_var_change": ("set", "add", "sub", "mul", "div"),
    "health_op": HEALTH_MODES,
    "snapshot": ("card_props", "turn_start", "match_start"),
}
_VALUE_STEP_FIELDS = {"op", "mode", "log", "condition", "run_if", "unless"}
RESOURCE_TRANSFER_FIELDS = _VALUE_STEP_FIELDS | {"resource", "source", "target", "amount", "receive"}
VALUE_STEP_FIELDS = {
    "card_prop_change": _VALUE_STEP_FIELDS | {"card", "property", "value", "tag"},
    "equipment_prop_change": _VALUE_STEP_FIELDS | {"equipment", "property", "value"},
    "player_prop_change": _VALUE_STEP_FIELDS | {"target", "property", "value"},
    "player_stat_change": _VALUE_STEP_FIELDS | {"target", "stat", "value"},
    "card_var_change": _VALUE_STEP_FIELDS | {"card", "name", "value", "minimum", "maximum"},
    "player_var_change": _VALUE_STEP_FIELDS | {"target", "name", "value", "reset"},
    "health_op": _VALUE_STEP_FIELDS | {"target", "source", "source_text", "amount", "log_positive_only"},
    "resource_op": _VALUE_STEP_FIELDS | {"resource", "target", "log_positive_only", "all"},
    "draw": (_VALUE_STEP_FIELDS - {"mode"}) | {"target", "amount", "hooks", "log_amount", "reason", "as"},
    "snapshot": _VALUE_STEP_FIELDS | {
        "action", "target", "zone", "store", "property", "max_base_cost_e", "restore_on_destroy",
        "clear", "extra_self_e_loss", "exclude_self",
    },
}
SNAPSHOT_ACTIONS = ("save", "load")
DRAW_LOG_AMOUNTS = ("drawn", "requested")
STATUS_ACTIONS = ("add", "set", "remove", "clear", "settle")
STATUS_MERGE_STACKS = "merge_stacks"
STATUS_OP_RETIRED_FIELDS = frozenset({"mode", "stack", "layers", "value", "delta", "count", "health", "num"})
TAG_OP_ACTIONS = {"card": ("add", "remove", "clear"), "zone": ("add", "remove", "toggle")}
TAG_OP_RETIRED_FIELDS = {"mode": "action", "summary_log": "summary", "log_mode": "summary"}
TAG_TURN_START_AUTO_PLAY = "turn_start_auto_play"
EQUIPMENT_TURN_START_EVENT = "on_target_turn_start"
EQUIPMENT_TURN_START_CHOICE_EVENT = "on_turn_start_choice"
TURN_START_HAND_PICKER = "card_picker"
TURN_START_CHOICE_CONTROLS = ("select", "player_picker", TURN_START_HAND_PICKER)
EQUIPMENT_TURN_START_TIMINGS = ("normal", "before_draw", "after_draw", "before_status_damage")
RETIRED_EQUIPMENT_TURN_START_EVENTS = frozenset({
    "owner_turn_start", "on_owner_turn_start", "target_turn_start",
    "target_turn_before_draw", "on_target_turn_before_draw",
    "target_turn_start_after_draw", "on_target_turn_start_after_draw",
})
EQUIPMENT_ATTACK_DAMAGE_EVENT = "on_attack_damage_dealt"
EQUIPMENT_COMBINE_COPIES = "combine_copies"
GAIN_PRE_EVENT = "on_gain_pre"
GAIN_PRE_RESOURCES = ("h", "e", "m")
GAIN_PRE_EVENT_FIELDS = {
    "statuses": ("steps", "resource", "priority", "condition"),
    "cards": ("steps", "resource", "priority", "condition", EQUIPMENT_COMBINE_COPIES),
}
OPENING_APPLY_EVENT = "on_apply"
OPENING_ELIXIR_RECOVERY_EVENT = "on_elixir_recovery"
OPENING_TURN_END_EVENT = "on_turn_end"
OPENING_EVENT_PHASES = (OPENING_APPLY_EVENT, OPENING_ELIXIR_RECOVERY_EVENT, OPENING_TURN_END_EVENT)
SYNCHRONOUS_OPENING_PHASES = (OPENING_ELIXIR_RECOVERY_EVENT, OPENING_TURN_END_EVENT)
OPENING_EVENT_FIELDS = ("steps", "condition")
OPENING_PAYMENT_BONUS_FIELDS = ("resource", "amount", "first", "every", "condition", "log")
OPENING_PAYMENT_RESOURCES = ("e", "m")
PLAYER_VAR_RESETS = ("turn_start",)
EQUIPMENT_CARD_SETTLED_EVENT = "on_target_card_settled"
EQUIPMENT_CARD_USED_EVENT = "on_target_card_used"
EQUIPMENT_HEALTH_LOSS_EVENT = "on_target_health_lost"
DAMAGE_TAKEN_EVENT = "on_damage_taken"
DAMAGE_TAKEN_STAGES = {"hand": ("settled", "record"), "equipment": ("after_hooks", "settled")}
DAMAGE_TAKEN_EQUIPMENT_SCOPES = ("target", "other_targets", "any_target")
DAMAGE_PRE_EVENT = "on_damage_pre"
DAMAGE_CARD_ZONES = ("hand", "equipment")
DAMAGE_PRE_STAGES = ("before_status", "after_status")
DAMAGE_PRE_EVENT_FIELDS = {
    "statuses": ("steps", "priority", "condition"),
    "cards": ("steps", "priority", "condition", "zone", "stage", "group"),
}
PROMPT_STEP_OPS = ("request", "request_ui", "deck_catalog_pick")
EQUIPMENT_CARD_EXILED_EVENT = "on_card_exiled"
EQUIPMENT_LIMIT_EVENTS = (EQUIPMENT_CARD_USED_EVENT, DAMAGE_TAKEN_EVENT, EQUIPMENT_CARD_EXILED_EVENT)
EFFECT_EXILE_REASON = "effect"
VOID_EXILE_REASON = "void"
EXILE_REASONS = (EFFECT_EXILE_REASON, VOID_EXILE_REASON)
EVENT_LIMIT_SCOPES = ("owner", "target")
EVENT_LIMIT_RESETS = ("round_start", "turn_start", "turn_end")
EVENT_LIMIT_MODES = ("1v1", "2v2")
RESPONSE_REQUIRES_LETHAL = "requires_lethal"
RESPONSE_AUTOMATIC = "automatic"
EQUIPMENT_OP_MODES = (
    "armor", "destroy", "exile", "seal", "unprotect", "arm_draw_damage",
)
EQUIPMENT_DISPOSAL_PICKS = ("choice", "random", "all", "self")
EQUIPMENT_DESTROY_SCOPES = ("target", "field")
EQUIPMENT_DESTROY_FILTERS = ("all", "destroyable")
EQUIPMENT_OP_RETIRED_FIELDS = {
    "action": "mode", "destroy": "pick", "destroy_mode": "pick", "sub_mode": "pick",
    "record": "record_count", "equip_owner": "owner",
}
TURN_CONTROL_MODES = ("end", "skip", "extra", "forced_action", "exclude_targets")
TURN_EXCLUSION_SELECTORS = ("target", "exclude")
TURN_EXCLUSION_FIELDS = frozenset({"op", "mode", "condition", "run_if", "unless", *TURN_EXCLUSION_SELECTORS})
EQUIPMENT_CAPACITY_STATS = ("max_health", "max_elixir", "max_magic")
EQUIPMENT_STATUS_ARMOR_FIELDS = frozenset({"status", "present", "absent"})
EQUIPMENT_DRAW_DAMAGE_FIELDS = frozenset({"amount", "damage_type", "damage_tag", "source_text"})
DAMAGE_TYPES = (DAMAGE_TYPE_PHYSICAL, DAMAGE_TYPE_MAGIC)
WHILE_EQUIPPED_FIELDS = {
    **dict.fromkeys(("armor", "status_immunity", *EQUIPMENT_CAPACITY_STATS), "nonnegative_integer"),
    "armor_by_status": "status_armor",
    "block_attack": "card_filter",
}


FORMAT_VERSION = 2
API_VERSION = "2.0"

# ``manifest.capabilities`` 的**名字白名单**。
#
# Round 91 / 批次 CN 核查结论：capability 目前是**纯声明元数据**——
# ``mod_validator_v2`` 只做"名字在白名单里"的校验（不在就报错），
# **引擎与应用没有任何门控读取方**（没有任何 `if 'logic.advanced' in capabilities` 之类的分支）。
# 所以它现在的作用是"给编辑器/社区列表看的能力标签"，不是开关。
#
# 官方 20 个包声明过的 10 个（`cards` / `tags` / `statuses` / `logic.basic` /
# `logic.advanced` / `event_hooks` / `opening_events` / `ui_components` / `ui.modal` /
# `ui.choice`）被 `tools/mod_atom_report.py` 的"capabilities 对拍"守着；
# 另外 5 个（`patches` / `compatibility` / `logic_dsl` / `localization` /
# `ui.visual_limited`）是**预留名**：没人声明也没人读，但删掉会让已经写了它们的
# 第三方包在导入时直接报"未知 capability"，所以保留。
VALID_CAPABILITIES = {
    "cards",
    "tags",
    "statuses",
    "opening_events",
    "ui_components",
    "ui.modal",
    "ui.choice",
    "ui.visual_limited",
    "patches",
    "compatibility",
    "event_hooks",
    "logic_dsl",
    "logic.basic",
    "logic.advanced",
    "localization",
}

VALID_REGISTRY_KEYS = {
    "cards",
    "tags",
    "statuses",
    "opening_events",
    "ui_components",
    "variables",
    "lists",
}

# Round 55 / 批次 AS：`request_ui` 的窗口类型**以运行时白名单为准**。
# 以前这里列了 29 个名字（panel/prompt/choice/button_group/tabs/list/checkbox/
# radio_group/multi_select/rich_text/dynamic_text/divider/input/zone_picker/
# card_preview/stat_display/warning_text/preview_value 等），但
# `mod_runtime_v2._sanitize_ui_component` 只认 14 个——按清单写会**运行时直接报错**。
# 现在两张表对齐（组件 14 / 控件 12），`tools/mod_atom_report.py --check` 会同时核对
# "声明 vs 运行时白名单 vs 客户端渲染分支"三层，防止再次漂移。
# 想加回上面那些名字：先在 `_sanitize_ui_component` / `_sanitize_ui_control` 里实现，
# 再在 `static/js/game.js` 的 `showV2UiRequest` 里加渲染分支，三处一起加。
VALID_UI_COMPONENT_TYPES = {
    "modal",
    "confirm",
    "select",
    "card_catalog_picker",
    "slider",
    "number",
    "number_input",
    "card_picker",
    "equipment_picker",
    "multi_card_picker",
    "multi_equipment_picker",
    "player_picker",
    "target_picker",
    "text",
    # ---- Round 71 / 批次 BK：客户端能力表补两个常用控件 ----
    "checkbox",      # 单个开关（回应值是 true/false）
    "multi_select",  # 从 options 里选多个（回应值是字符串列表）
}

# 窗口里的控件类型（`component.controls[].type`）：与运行时同一份白名单。
VALID_UI_CONTROL_TYPES = {
    "text",
    "select",
    "card_catalog_picker",
    "slider",
    "number",
    "number_input",
    "card_picker",
    "equipment_picker",
    "multi_card_picker",
    "multi_equipment_picker",
    "player_picker",
    "target_picker",
    # ---- Round 71 / 批次 BK 新控件（与运行时/客户端同一份白名单）----
    "checkbox",      # `default` 可以写 true/false
    "multi_select",  # 认 `options` / `min_select` / `max_select` / `default`
    # ---- Round 85 / 批次 CG 新控件：自由文本输入 ----
    "text_input",    # 认 `max_length` / `min_length` / `pattern` / `normalize` / `placeholder` / `default`
    # ---- Round 86 / 批次 CH：参数化输入伞（`value_type` 选文本/数字）----
    "input",         # -> text_input（value_type=text，默认）/ number_input（value_type=number）
    # ---- Round 77 / 批次 BV：编辑器别名（运行时归一到已有控件，见
    # mod_runtime_v2.UI_CONTROL_TYPE_ALIASES）----
    "radio_group",   # -> select（单选）
    "zone_picker",   # -> select（选项=五个区域）
    "divider",       # -> text（分隔线/说明文字）
    "warning_text",  # -> text（警示文字）
    "dynamic_text",  # -> text（`value` 表达式在服务端求值）
    "preview_value", # -> text（同 dynamic_text）
}

# 校验器与编辑器共享的词表，包含步骤、取值表达式、条件、事件和内部处理器。
_CORE_LOGIC_OPS = {
    "literal",
    "const",
    # Runtime-native ops without an ``_atomic_*`` handler (executed by
    # ``mod_runtime_v2`` itself): the suspended deck picker used by Cicada 3301.
    "deck_catalog_pick",
    "deck_catalog_pick_resume",
    "var",
    "get",
    "set_var",
    "add_var",
    "add",
    "sub",
    "mul",
    "div",
    "min",
    "max",
    "clamp",
    "compare",
    "and",
    "or",
    "not",
    # Round 32 / 批次 AA：``if`` 并进 ``if_else``、``repeat_until`` 并进
    # ``repeat(until=...)``、``for_each_list``/``for_each_selected_card``
    # 并进 ``for_each``；旧名见 REMOVED_ATOMIC_OPS / RENAMED_ATOMIC_OPS。
    "if_else",
    "repeat",
    "for_each",
    "break",
    "continue",
    "random",
    "log",
    # 卡组前缀旧名：Round 12 批次 0 起不再登记"既无实现也无人引用"的名字
    # （清单与理由见 .codex-tmp/round12/rd12.md）；Round 25 把剩下的 66 个
    # （`bio_*` / `jungle_*` / `desert_*` / `arctic_*` / `ocean_*` / `void_*` /
    # `hel_*` 与 `call` / `emit` / `choose` / `mod` / `set` / `ref` / `sequence` /
    # `stop` / `gain_resource`）一并注销，见 .codex-tmp/round25/rd25.md。
    "request_ui",
    # Round 36 / 批次 AD-1：请求族四合一 —— 旧的 ``request_target`` /
    # ``request_card`` / ``request_confirm`` / ``choose_from_zone`` /
    # ``declare_forced_target`` / ``copy_choice_with_discount`` /
    # ``request_reorder_deck`` 并进 ``request``，``type`` 选类别
    # （target / card / confirm / zone / forced_target / discount_copy /
    # reorder_deck）。旧名见 REMOVED_ATOMIC_OPS（写出来是显式报错）。
    "request",
    # Round 37 / 批次 AD-2：监听/收尾/触发四合一 —— ``once_per_play`` /
    # ``on_event`` 监听出牌及本次结算的后续时点。
    "on_event",
    "deal_damage",
    # Round 32 / 批次 AA：生命族并进 ``health_op``、资源族并进 ``resource_op``、
    # 抽牌族并进 ``draw``（``count`` + ``modifiers``）。旧名见两个旧名表。
    "health_op",
    "resource_op",
    "draw",
    "move_card",
    "create_card",
    "copy_card",
    # Round 33 / 批次 AB：三条 AB 伞原子——``reveal``（揭示：card_set/enemy_hand/hand
    # 三合一）、``shuffle``（洗牌：discard→deck / 打乱手牌）、``snapshot``
    # （属性快照：Round 52 / 批次 AP 起 ``action:"save"|"load"`` 分存/取，
    # 旧 ``restore`` 并了进来）。旧名见 REMOVED_ATOMIC_OPS。
    "reveal",
    "shuffle",
    "snapshot",
    # Round 42 / 批次 AF：``transform_card`` 已删除（只播报的占位步骤，
    # 真变换是下面的 ``transform_cards``）。
    # Round 35：批次 AC 的四族（装备/状态/标签/自动打出）迁移收尾，规范名
    # 换成下面的伞原子；旧名进 REMOVED_ATOMIC_OPS（写出来是显式报错）。
    # 参数见 tools/atom_parameter_table.py --stdout 和各 `_atomic_<伞>` 的文档字符串。
    "equipment_op",
    "status_op",
    "tag_op",
    "auto_play",
    "modify_event_value",
    "player_stat",
    "player_property",
    "card_prop",
    "card_property",
    "equipment_prop",
    "equipment_property",
    "count",
    "zone_count",
    # Round 27：区域取牌族补了"随机 N 张"（``zone_random_ids``）；顶部/底部
    # 由同一个 ``zone_top_ids`` 的 ``order`` 参数覆盖（见 docs §3 / §25）。
    "zone_random_ids",
    # Round 47 / 批次 AK：集合表达式——对"区域里的牌 / 玩家列表 / 变量里的列表"
    # 做聚合与变换（count / sum / min / max / any / all / none / first / last /
    # join / filter / map / concat / unique / sort / slice / contains）。
    # 只出现在取值位置，实现在 ``mod_runtime_v2.eval_collection_op``。
    "collection_op",
    # 同批：``pick`` —— 自动挑一个/一串条目并绑定进 ``vars[as]``（不弹窗）。
    # 来源与 ``collection_op`` 共用一套读法，实现在
    # ``GameEngine._atomic_pick`` → ``mod_runtime_v2.run_pick_step``。
    # 不叫 ``select``：那个词是卡数据 UI 组件的 ``type``（``{"type":"select"}``），
    # 同名会让"任意位置计数"的报告把它算成三万次用量。
    "pick",
    "equipment_count_targeting",
    "hand_full",
    "floor",
    "ceil",
    "last_damage",
    "event_value",
    "damage_amount",
    "damage_source",
    "target_player",
    "status_stack",
    "card_has_tag",
    "has_tag",
    "has_status",
    "has_status_named",
    "zone_exists",
    "var_compare",
    "direct_damage",
    # Round 42 / 批次 AF：``lifesteal_damage`` / ``triangle_damage`` 已删除——
    # 官方包 ``vanilla:fang`` / ``vanilla:triangle`` 的卡数据早就把这两条机制
    # 写成 ``deal_damage`` + ``health_op`` / ``if_else`` + ``player_var_change``
    # 的通用组合（见 REMOVED_ATOMIC_OPS 的替代 JSON）。
    # Round 24（C 类同形小原子合并）：护甲/闪避族与状态三兄弟、清状态族、
    # 每回合修正族、资源族、全局倍率族各自的旧名一并注销，改由下面的
    # player_stat_change / status_add_named / clear_statuses(preset) /
    # resource_spend 承接；Round 42 / 批次 AF 又把 ``turn_mod_add`` /
    # ``global_mult`` 本身也删了（它们写的字段全仓库零读取方，替代写法 = ``log``）。
    # 旧名见 REMOVED_ATOMIC_OPS（写出来是显式报错，不静默）。
    "player_stat_change",
    # Round 32 / 批次 AA：``equip_reduce_draw`` 并进 ``draw`` 的
    # ``modifiers:[{"type":"sluggish",...}]``。
    # Round 33 / 批次 AC + Round 35 收尾：状态四兄弟并成 ``status_op``
    # （``action`` 选 add/set/remove/clear/settle），标签两兄弟并成 ``tag_op``。
    # Round 29 / 批次 X：三个"从某区选一张进手牌"的同形原子合并成一条
    # （``zone`` 选区域）；Round 36 / 批次 AD-1 连同 ``copy_choice_with_discount``
    # 一起并进 ``request`` 伞（``type:"zone"`` / ``type:"discount_copy"``），
    # 旧名进 REMOVED_ATOMIC_OPS。
    # Round 33 / 批次 AB：``reveal_enemy_hand`` / ``reveal_hand_cards`` /
    # ``steal_enemy_card`` / ``shuffle_discard_into_deck`` / ``shuffle_hand`` /
    # ``give_card_to_hand`` / ``give_magic_orb_to_hand`` / ``give_card_to_deck``
    # 已并入 ``reveal`` 与 ``move_card`` / ``shuffle``（旧名进 REMOVED_ATOMIC_OPS）。
    # Round 53 / 批次 AQ：``remove_specific_card`` 已删除——装备分支并进
    # ``equipment_op(mode:"destroy", pick:"choice")``，"真删除"分支并进
    # ``move_card(mode:"remove")``（新 mode，不新增原子）。
    # Round 29 / 批次 X：``move_to_*`` 四条"糖"原子并入通用 ``move_card(zone=...)``；
    # ``destroy_random_equip`` / ``destroy_all_equip`` / ``destroy_all_field_equip``
    # 并入 ``equipment_op(mode:"destroy", pick=..., scope=...)``。旧名进
    # REMOVED_ATOMIC_OPS。
    # Round 31 / 批次 Z：Round 29 的兼容垫片（``move_to_hand`` 等六个）与
    # ``destroy_equipment_choice_or_first`` / ``destroy_self_equipment`` /
    # ``destroy_current_equipment`` / ``destroy_all_destroyable_equipment`` 也已
    # 真正删除（destroy 族并进 ``equipment_op`` 的 pick/filter）。
    # Round 35：装备族剩下的五个旧名（``add_equipment_armor`` /
    # ``remove_equip_protection`` / ``add_equipment_to_zone`` / ``for_each_equipment``
    # / ``destroy_equipment``）一并迁进 ``equipment_op`` 的 mode，名字进
    # REMOVED_ATOMIC_OPS。形式逻辑也调用共用的装备落位规则。
    # Round 42 / 批次 AF：``equip_protection``（counter_equip_protect 的旧别名）
    # 与 ``counter_equip_protect`` 一起退役——装备保护层数由
    # ``player_prop_change(mode:"add", property:"equipment_protection")`` 写。
    # Round 42 / 批次 AF：``emit_event``（含 Round 37 并进来的
    # ``broadcast_event`` / ``trigger_manual``）与 ``action_filter``（含 Round 38
    # 并进来的四条行为过滤原子）都已删除——前者写的"事件"没有任何订阅方，
    # 后者写的四个玩家字段全部由 ``player_prop_change`` / ``status_op`` 覆盖。
    # 旧名与两个伞名都在 REMOVED_ATOMIC_OPS 里给了替代写法。
    # Round 31 / 批次 Z：``set_invincible`` / ``set_untargetable`` /
    # ``untargetable_layers`` 三条玩家状态层数原子先并成 ``player_status_layers``；
    # Round 103 / 批次 DD（反馈 #177）它自己也并进了 ``status_op``
    # （``status:"untargetable"`` / ``"invincible"``，「无法出牌」走
    # ``player_prop_change(property:"shovel_active")``），旧名进 REMOVED_ATOMIC_OPS。
    # Round 38 / 批次 AD-3：``skip_turn`` / ``extra_turn`` / ``force_end_turn``
    # 三条回合控制原子并成 ``turn_control``（``mode`` 选 end/skip/extra），
    # 旧名进 REMOVED_ATOMIC_OPS（带替代 JSON）。
    # Round 45 / 批次 AI：``honey_control``（蜜糖控制）并成第四个 mode
    # ``forced_action``——它改的是同一族"下回合的回合帧"
    # （``honey_control_turns`` + 自动行动期间的行为开关），与 end/skip/extra
    # 共用一条 ``_atomic_turn_control`` 实现；旧名进 REMOVED_ATOMIC_OPS。
    "turn_control",
    # Round 42 / 批次 AF：``fission`` / ``fusion`` 已删除——裂变层数是
    # ``card_prop_change(property:"fission_level")``（钳位与 ``fission_count``
    # 同步都在 ``_set_card_property_value`` 里），聚变的整套多卡合并已经是
    # ``vanilla:fusion`` 的卡数据（request + for_each + card_prop_change +
    # move_card）。
    "multiply_next_damage",
    # Round 43 / 批次 AG：``modify_next_cost``（Round 32 由 reduce_next_cost /
    # increase_next_cost 合并而来）已删除——它写的 ``temp_swift_value`` /
    # ``temp_heavy_value`` 本来就在 ``_set_card_property_value`` 的白名单里
    # （带 ``temp_swift`` / ``temp_heavy`` 标签同步），替代写法是
    # ``card_prop_add_to_zone(zone:"hand", property:"temp_heavy_value", amount:N,
    # require_selectable:false, silent:true)``（减费换 ``temp_swift_value``）。
    # Round 42 / 批次 AF：``transform_card``（只播报的占位步骤）已删除。
    # Round 29 / 批次 X：耐久三兄弟并入卡牌属性族
    # （``card_prop_add``/``card_prop_set`` + ``property:"durability"``）。
    # Round 32 / 批次 AA：``swap_health`` 并进 ``health_op(mode:"swap")``。
    # Round 33 / 批次 AB：``swap_hands`` 已并入 ``move_card(mode:"swap_hands")``。
    # Round 42 / 批次 AF：``emit_event`` / ``modify_damage`` 已删除——两者都是
    # "只写一行播报"的步骤（事件总线无订阅方；``formula`` 无读取方），
    # 替代写法是一行 ``log``。
    # Round 29 / 批次 X：玩家自定义变量的五个同形原子合并成
    # ``player_var_change(mode=set|add|sub|mul|div)``；Round 31 起 ``var_set``
    # 兼容垫片也已删除（旧名进 REMOVED_ATOMIC_OPS）。
    "player_var_change",
    # Round 32 / 批次 AA：列表五兄弟并进
    # ``list_modify(list=..., mode=set|append|insert|delete|clear, index=..., value=...)``；
    # Round 48 / 批次 AL：``list_modify`` 本身删除——列表写值 =
    # ``player_var_change(mode:"set")``（现在也写列表）+ ``collection_op``。
    "schedule",
    # Round 29 / 批次 X：``player_prop_set`` / ``player_prop_add`` 合并成
    # ``player_prop_change(mode=set|add)``；Round 31 起两个垫片已删除。
    "player_prop_change",
    # Round 29 / 批次 X：``card_var_set`` / ``card_var_add`` 合并成
    # ``card_var_change(mode=set|add)``；Round 31 起两个垫片已删除。
    "card_var_change",
    # Round 42 / 批次 AF：``card_counter`` 已删除——它写的
    # ``card.play_count`` / ``card.equip_turns`` 补进 ``card_prop_change`` 的属性
    # 白名单后就是普通属性写入（``mode:"play"`` → ``add play_count`` …）。
    # Round 31 / 批次 Z：卡牌属性写值族三合一
    # （``card_prop_change(mode=set|add|mul)``，参数与 ``player_prop_change`` 对齐）。
    "card_prop_change",
    # Round 41 / 批次 AE-5：``card_damage_multiply`` 已删除（=
    # ``card_prop_change(mode:"mul", property:"fusion_level", value:N)``）。
    # Round 51 / 批次 AO：装备属性写值族也收成一条
    # ``equipment_prop_change(mode="set"|"add")``，与 ``card_prop_change`` /
    # ``player_prop_change`` / ``player_stat_change`` 同形。
    "equipment_prop_change",
    # Round 40 / 批次 AE-4：``discard_hand_by_paid_e``（按本牌实际花费 E 批量
    # 弃手牌）下沉成 ``move_card(mode:"batch", source_zone:…, filter:…)``，
    # 旧名进 REMOVED_ATOMIC_OPS。
    # Round 33 / 批次 AB：两条 ``restore_*_stats`` 已并入
    # ``restore(mode:"turn_start"/"match_start")``。
    # Round 43 / 批次 AG：``counter_pending_attack_damage``（盐式"按待结算攻击的
    # 第一段伤害反弹"）已删除——响应上下文里就能读到 ``first_hit_damage``
    # （``_run_v2_card_event`` 把 extra_context 并进 ``context['vars']``），
    # 替代写法见 REMOVED_ATOMIC_OPS 的完整 JSON。
    "discard_choice_then_draw",
    # Round 42 / 批次 AF：``activate_corruption`` 已删除——同一个 setter 已由
    # ``equipment_prop_set(property:"corruption_active")`` 覆盖，官方包
    # ``vanilla:corruption`` 的卡数据就是这么写的。
    # Round 41 / 批次 AE-5：``response_declare``（返回 None 的空占位步骤）已删除。
    "on_any_turn_start",
    "on_damage_taken",
    "on_discard_owner_turn_start",
    "on_enemy_turn_start",
    "on_equipment_destroy",
    "on_equipment_trigger",
    "on_hand_owner_turn_start",
    "on_hand_owner_turn_end",
    "on_target_turn_start",
    "on_owner_turn_end",
    # Round 41 / 批次 AE-5：``cogwheel_mark`` 半拆成"数据写标志位（``player_var_change``）
    # + 最小收牌例程"，例程原子改名 ``cogwheel_return``（旧名进 RENAMED_ATOMIC_OPS）；
    # ``goggles_enable`` 整个删除，视图权限改由装备标签 ``continuous_deck_reveal``
    # 声明（见 REMOVED_ATOMIC_OPS）。
    "cogwheel_return",
    # Round 45 / 批次 AI：``honey_control`` 已并进
    # ``turn_control(mode:"forced_action", …)``（旧名进 REMOVED_ATOMIC_OPS）。
    # Round 40 / 批次 AE-2：``assembler_effect``（重构机）下沉成卡数据里的
    # 通用步骤组合（request 选牌 → move_card 放逐 → random_choice 奖励表 →
    # create_card 造牌 → card_prop_change 迅捷 → status_op 碎片 →
    # log），旧名进 REMOVED_ATOMIC_OPS。
    # Round 43 / 批次 AG：``plank_immunity``（实现是 ``return None`` 的空步骤）已删除
    # ——纯装备效果写在 on_equipment_projection.while_equipped。
    # 装备主动效果写入 ``events.on_equipment_trigger.steps``。
    # Round 47 / 批次 AK：``absorb_attack_damage`` / ``magic_salt_reflect``
    # 已删除——两条伤害响应窗口并进 ``on_event(response:"absorb"|"reflect",
    # …)`` 的数据参数（替代写法见 :data:`REMOVED_ATOMIC_OPS`）。
    # Round 46 / batch AJ：``grant_temp_swift_highest_e`` 已删除——它卡在
    # "缺少按属性取极值的区域选牌选择器"上，这一批把这个通用能力补成
    # ``zone_card``（替代写法见 :data:`REMOVED_ATOMIC_OPS`）。

    # 由"卡专用原子 → 通用数据步骤"重构抽出的通用能力。
    # 它们本来就是引擎里可复用的原子，这里补登记以免被误算作长尾。
    "card_prop_add_to_zone",
    # Round 40 / 批次 AE-3：``mark_original_card``（给被响应卡打标记）下沉成
    # ``card_var_change(card:{"ref":"original_card"}, …)``，旧名进
    # REMOVED_ATOMIC_OPS。
    # Round 37 / 批次 AD-2：``once_per_play`` 并进 ``on_event(trigger:"this_play")``。
    # Round 33 / 批次 AB：``copy_card_instance`` 已并入
    # ``copy_card(as_instance:true)`。
    # Round 33 / 批次 AC + Round 35：``auto_play_card`` / ``auto_play_zone_top``
    # 并成 ``auto_play``（``mode`` 选 card/zone_top）；Round 50 / 批次 AN
    # 把最后一条 ``queue_auto_play`` 也迁到 ``mode:"queue"``，它的实现体删除。
    "charge_self_damage",
    # Round 6a: data declares the "everyone must target me" window (Light
    # Bulb) so the engine no longer reads the pack's custom var directly.
    # Round 36 / 批次 AD-1：并进 ``request(type:"forced_target")``。

    # Round 20: 长尾原子登记（"卡数据仍在用、但没进策展清单"的 22 个）。
    # 它们本来就是引擎里的 _atomic_* 处理器，只是没被策展，导致
    # tools/mod_atom_report.py 一直把它们算作"未登记原子"。
    # Round 29 / 批次 X：``card_var_set`` / ``card_var_add`` 已合并成
    # ``card_var_change``（登记在上面的模块族里），这里不再重复登记。
    # Round 49 / 批次 AM：``add_charge_to_hand`` / ``set_card_prop_random``
    # 已删除——"总量摊到每张手牌"与"区域内逐张随机写属性"现在是
    # ``for_each``（``zone_cards`` 集合来源）+ ``collection_op`` / ``random``
    # 取值表达式 + ``card_prop_change`` 的组合（替代写法见
    # :data:`REMOVED_ATOMIC_OPS`）。
    "crit_multiplier_add",
    "defer_game_over",
    # Round 33 / 批次 AB：``move_cards_to_deck`` 已并入
    # ``move_card(mode:"batch", zone:"deck", cards:…)``。
    # Round 33 / 批次 AB：``random_zone_card_to_hand`` 已并入
    # ``move_card(mode:"random", source_zone:…, zone:"hand")``。
    # Round 37 / 批次 AD-2：``register_play_listener`` 并进
    # ``on_event(trigger:"play")``。
    # Round 33 / 批次 AB：``restore_card_props`` / ``reveal_card_set`` 已并入
    # ``restore(mode:"card_props")`` / ``reveal(mode:"card_set")``。
    # Round 33 / 批次 AB：``snapshot_card_props`` 已并入
    # ``snapshot(mode:"card_props")``。
    # Round 55 / 批次 AS：``transform_cards`` 已删除——"按权重变身"拆成了
    # ``for_each`` + ``move_card(mode:"transform")``
    # + 取值表达式 ``random_card`` 的组合（见 REMOVED_ATOMIC_OPS 的替代写法）。

    # Round 20: 上条的姊妹项——被代码/别名表引用（删掉会连带打断已登记
    # 的能力），或仍是某个家族唯一实现，因此保留并补登记。
    #   * gain_dodge 曾用于实现 ``dodge_permanent``。
    #     Round 24 起 ``poison`` / ``burn`` / ``toxic`` / ``add_armor`` /
    #     ``dodge_permanent`` 连同它们的实现名（``apply_poison`` /
    #     ``apply_toxic`` / ``gain_armor`` / ``gain_dodge``）一起并进
    #     ``status_add_named`` / ``player_stat_change``，都进了
    #     REMOVED_ATOMIC_OPS，这里也不再补登记。
    #   * set_untargetable：承接 ``untargetable``。
    #     （Round 42 / 批次 AF：``counter_equip_protect`` 与它的别名
    #     ``equip_protection`` 一起删除——装备保护层数由
    #     ``player_prop_change(mode:"add", property:"equipment_protection")`` 写；
    #     ``block_own_actions`` / ``block_action`` 所在的 ``action_filter`` 也已
    #     删除，替代写法见 REMOVED_ATOMIC_OPS。）
    #   * for_each_target：``for_each_selectable_target`` 与
    #     ``ocean_for_each_selectable_target`` 的规范名（Round 16 统一驱动，
    #     Round 22 起两个旧名一并进 RENAMED_ATOMIC_OPS）。
    #   * record_play_count / record_equip_turns / reset_counter / create_counter /
    #     exile_this / mark_self_damage_source：卡内计数器与放逐自身的通用原子。
    #   * （Round 24 已把 equip_reduce_own_draw / equip_reduce_enemy_draw
    #     合并成 equip_reduce_draw，见下。）
    # Round 29 / 批次 X：``record_play_count`` / ``record_equip_turns`` /
    # ``reset_counter`` 曾合并成 ``card_counter``；Round 42 / 批次 AF 又把
    # ``card_counter`` 删掉，三个旧名在 REMOVED_ATOMIC_OPS 里改指
    # ``card_prop_change``。
    # Round 41 / 批次 AE-5：``create_counter`` 已删除——它写的
    # ``card.custom_counters`` 没有任何读取方；卡内任意计数改用
    # ``card_var_change(mode:"add"|"set", name:…, card:…)``（写 ``card.custom_vars``，
    # 会进 ``to_dict``，取值表达式也能读）。
    # Round 33 / 批次 AB：``exile_this`` 已删除——等价写法
    # ``move_card(zone:"exile", card:{"ref":"current_card"})``。
    # Round 42 / 批次 AF：``mark_self_damage_source`` 已删除——它写的
    # ``self_damage_next`` 全仓库零读取方，替代写法是一行 ``log``。
    # Round 37 / 批次 AD-2：``after_all`` 并进 ``on_event(trigger:"after_all")``。
}

# ---------------------------------------------------------------------------
# Round 25：登记表按"真实执行路径"分五类
# ---------------------------------------------------------------------------
# 以前只有一个 325 条的 ``_CORE_LOGIC_OPS``，把五种完全不同的名字混在一起，
# 参数表只能把它们统统计成"原子"（其实只有 195 个真有 ``_atomic_*`` 实现）。
# 现在每个名字都能通过 :func:`logic_op_group` 查到它属于哪一类：
#
#   ENGINE_ATOM_OPS    引擎 ``game_engine*.GameEngine._atomic_<name>`` 的真原子
#   RUNTIME_STEP_OPS   ``mod_runtime_v2.run_v2_step`` 直接执行的步骤 op（无 ``_atomic_*``）
#   EXPRESSION_OPS     取值表达式算子（``eval_v2_value`` 的 ``op`` 分支）
#   CONDITION_OPS      条件算子（``check_v2_condition`` 的 ``op`` 分支）
#   EVENT_HOOK_OPS     事件时点 / 声明键
#
# ``_CORE_LOGIC_OPS`` 仍是五类的并集：编辑器 ``op-schema.json``、校验器
# ``mod_validator_v2`` 与 ``tools/*`` 读的都是它，这次拆分不改变任何可用名字。
# 判定口径是**真实分派代码**（不是字符串猜测），复核脚本：
# ``python .codex-tmp/round25/rd25_classify_final.py``。
# 一个名字同时出现在多类时按上面的顺序归类——例如 ``random`` 既是引擎原子
# 也是表达式算子，记在 ENGINE_ATOM_OPS。

# 引擎 ``_atomic_*`` 处理器的清单在 ``gtn.rules.atomic_catalog`` 中显式维护。
ENGINE_ATOM_OPS = frozenset(_ENGINE_ATOM_NAMES)

# ``run_v2_step`` 直接执行的步骤 op：运行时原生，引擎没有同名 ``_atomic_*``。
RUNTIME_STEP_OPS = frozenset({
    "add_var",                 # 运行时变量自增（``set_var`` 的加法兄弟）
    "deck_catalog_pick",       # Cicada 3301 的挂起式牌堆挑选（发起）
    "deck_catalog_pick_resume",  # 同上（恢复；没有 ``_atomic_*``）
    "modify_event_value",      # 改写当前事件的 ``event_value``
    "request_ui",              # 弹出 UI 组件并挂起事件
    "set_var",                 # 运行时变量赋值
})

# 取值表达式算子（``eval_v2_value``；写在"数值/文本"参数位置，不是步骤）。
#
# Round 89 / 批次 CK：这张表以前只登记了 31 个"常用词"，而 ``eval_v2_value`` 真正认
# **86** 个——表格在撒谎（例如 ``zone_count`` / ``random_card`` /
# ``selected_card_at`` / ``card_var`` 都没登记）。现在按"从求值器源码抽出来的全集"
# 补全，并由 ``tools/atom_parameter_table.py --check`` 守住"表 ≥ 求值器认识的算子"。
EXPRESSION_OPS = frozenset({
    # 算术与常量（符号写法与函数写法都认）
    "add", "sub", "mul", "div", "min", "max", "clamp", "floor", "ceil",
    "+", "-", "*", "/",
    "const", "literal", "var", "temp_var", "get", "count",
    # 集合聚合/变换（实现在 ``eval_collection_op``）
    "collection_op",
    # 随机
    "random", "random_card", "card_pool", "random_choice",
    # 区域计数 / 区域内容
    "zone_count", "zone_top_ids", "zone_random_ids",
    "deck_top_ids", "equipment_count_targeting", "hand_full",
    # 卡与卡属性
    "current_card", "this_card", "card_prop", "card_property", "card_cost", "last_played_card",
    "actual_card_cost", "card_var", "card_custom_var",
    "cards_played", "cards_played_this_turn", "played_cards_this_turn",
    # 选择/已选
    "selected_card", "selected_card_at", "selected_card_index", "selected_cards_count", "card_property_sum",
    "choice_card", "chosen_card", "choice_field", "choice_value",
    # 玩家与属性
    "player_stat", "player_property", "player_var", "global_var",
    "source_player", "target_player", "active_player", "current_turn_player",
    "turn_player",
    # 状态
    "status_count", "status_stack", "visible_status_count",
    "status_tag_count", "statuses_with_tag", "status_tag_layers",
    "status_layers_with_tag", "status_tags",
    # 装备
    "equipment_prop", "equipment_property",
    # 伤害 / 结算上下文
    "last_damage", "damage_amount", "damage_source", "damage_type",
    "current_damage", "current_damage_type", "damage_hits", "hit_count",
    "crit_hits", "last_crit_hits", "positive_hits", "last_positive_hits",
    "event_value", "was_countered", "play_was_countered",
    "counter_cards_in_hand", "counters_in_hand",
})

# 条件算子（``check_v2_condition``；只能出现在 ``condition`` / ``run_if`` /
# ``unless`` 这些门控位置）。
#
# Round 89 / 批次 CK：同样按求值器源码补全（以前只登记 10 个，实际认 30 个）。
CONDITION_OPS = frozenset({
    # 逻辑与比较（符号写法都认）
    "and", "or", "not",
    "compare", "eq", "ne", "gt", "gte", "lt", "lte",
    "==", "!=", ">", ">=", "<", "<=",
    "var_compare",
    # 状态 / 标签 / 卡
    "has_status", "has_status_named", "has_tag", "card_has_tag", "card_has_flag",
    "has_status_tag", "status_has_tag",
    "has_equipment_flag", "equipment_has_flag",
    "card_is_counter", "is_counter_card",
    "card_has_modifier", "card_has_setup_modifier",
    # 区域与目标
    "zone_exists", "card_exists", "target_selectable", "player_selectable",
    # 伤害上下文
    "damage_type", "damage_type_is",
})

# Round 89 / 批次 CK：**同名既是步骤、又是取值表达式**的名字。五类分类要求互不重叠，
# 但 ``random`` 两种位置都认（``{"op":"random","a":…,"b":…}`` 当值写、
# ``{"op":"random", ...}`` 当步骤写），所以它同时出现在步骤层与表达式层，
# 分类重叠检查对它放行（``tools/atom_parameter_table.py``）。
DUAL_STEP_AND_EXPRESSION_OPS = frozenset({"random"})

# 同理：``damage_type`` 两种**非步骤**位置都认（取值位读当前伤害类型、门控位判类型），
# 所以它同时在 EXPRESSION_OPS 与 CONDITION_OPS 里；分类重叠检查对它放行。
MULTI_CLASS_EXPRESSION_AND_CONDITION_OPS = frozenset({"damage_type"})

# Round 89 / 批次 CK：补全后的表达式/条件算子**并进策展清单**，让"五类并集 = 这张表"
# 这条不变量继续成立（以前表里只登记了常用词，另外 74 个名字只在求值器分支里）。
_CORE_LOGIC_OPS |= set(EXPRESSION_OPS) | set(CONDITION_OPS)

# 事件时点与声明键：卡数据 ``events`` 里的钩子名。
# 直接改写成实现名的声明写法（``damage`` → ``deal_damage`` 等）。
#
# Round 90 / 批次 CL：这张表以前只登记了 ``on_*`` 那 11 个写法，而引擎的
# ``SCRIPT_ENTRY_ALIASES`` / ``EVENT_EFFECT_TYPES`` 认 **两种写法**——短名
# （``play`` / ``owner_turn_start`` / ``response`` …）与 ``on_*`` 名
# （``on_play`` 同族的 ``on_card_used`` / ``on_response`` …）。现在两套都登记，
# 并由 ``tools/atom_parameter_table.py --check`` 守住"表 ⊇ 引擎抽出来的时点名"。
#
# 记账口径：这张表是**完整词表**（43 个写法）；`_CORE_LOGIC_OPS` 里只并进其中
# 12 个规范时点（``on_*`` 那批 + ``damage`` 声明键），所以五类计数里的
# "事件与声明键 = 12"指的是**规范时点数**，不是这张表的长度。
EVENT_HOOK_OPS = frozenset({
    # 出牌 / 响应
    "play", "on_play", "on_exile", "card_used", "response",
    "on_card_used", "on_response", EQUIPMENT_CARD_SETTLED_EVENT, EQUIPMENT_CARD_USED_EVENT,
    # 回合时点
    "owner_turn_end", "enemy_turn_start",
    "any_turn_start",
    EQUIPMENT_TURN_START_EVENT, EQUIPMENT_TURN_START_CHOICE_EVENT, "on_owner_turn_end", "on_target_turn_end",
    "on_enemy_turn_start", "on_any_turn_start",
    # 手牌 / 弃牌堆 / 牌堆拥有者时点
    "hand_owner_turn_start", "hand_owner_turn_end",
    "discard_owner_turn_start", "deck_owner_turn_start",
    "on_hand_owner_turn_start", "on_hand_owner_turn_end",
    "on_discard_owner_turn_start", "on_deck_owner_turn_start",
    # 区域流动
    "enter_hand", "on_enter_hand", DAMAGE_PRE_EVENT, EQUIPMENT_CARD_EXILED_EVENT,
    # 受击 / 装备
    "damage_taken", DAMAGE_TAKEN_EVENT, EQUIPMENT_ATTACK_DAMAGE_EVENT, EQUIPMENT_HEALTH_LOSS_EVENT,
    "equipment_trigger", "on_equipment_trigger",
    "equipment_triggered", "on_equipment_triggered",
    "equipment_destroy", "on_equipment_destroy",
    "equipment_destroyed", "on_equipment_destroyed",
    # 资源 / 属性 / 被反制
    "resource_spent", "on_resource_spent",
    "player_stat_changed", "on_player_stat_changed",
    "own_card_countered", "on_own_card_countered",
})

# 分类的展示顺序（统计、参数表、报告都用这一份，别在别处再写一遍）。
LOGIC_OP_GROUPS = (
    ("真原子（引擎 `_atomic_*` 实现）", ENGINE_ATOM_OPS),
    ("运行时原生步骤（`run_v2_step`）", RUNTIME_STEP_OPS),
    ("表达式算子（`eval_v2_value`）", EXPRESSION_OPS),
    ("条件算子（`check_v2_condition`）", CONDITION_OPS),
    ("事件与声明键（`events`）", EVENT_HOOK_OPS),
)


def logic_op_group(op: str) -> str:
    """返回 op 属于哪一类（``LOGIC_OP_GROUPS`` 的标签）；不在登记表里返回 ``""``。"""

    for label, names in LOGIC_OP_GROUPS:
        if op in names:
            return label
    return ""


def logic_op_groups(*, include_empty: bool = True) -> Dict[str, set]:
    """``{类名: 该类的登记名集合}``；默认保留空类，方便统计与对账。"""

    out: Dict[str, set] = {}
    for label, names in LOGIC_OP_GROUPS:
        members = set(names) & _CORE_LOGIC_OPS
        if members or include_empty:
            out[label] = members
    return out


# 五类必须恰好铺满登记表（Round 25 起 `tools/atom_parameter_table.py --check`
# 会把这个不变量当失败项；这里只留一份机器可读的差值）。
UNCLASSIFIED_LOGIC_OPS = frozenset(
    _CORE_LOGIC_OPS
    - (
        set(ENGINE_ATOM_OPS)
        | set(RUNTIME_STEP_OPS)
        | set(EXPRESSION_OPS)
        | set(CONDITION_OPS)
        | set(EVENT_HOOK_OPS)
    )
)

# ---------------------------------------------------------------------------
# Round 28 / 方案 A：伤害族词汇表（不合并原子，只统一"名字"）
#
# ``deal_damage``（攻击管线：吃力量/裂变/精准/暴击，走 ``deal_attack_damage``）
# 与 ``direct_damage``（直伤管线：不吃数值修正，走 ``_deal_direct_damage``）
# 仍是两个原子；这里只登记：
#
#   * 每个伤害族原子跑的是哪条管线（``DAMAGE_ATOM_PIPELINES``）；
#   * 每个参数适用哪条管线、有没有等价旧名、默认值差异（``DAMAGE_PARAM_PIPELINES``）。
#
# 两份表都是**声明性的**：校验器用它给"参数写错管线"的友好提示
# （``damage_pipeline_warnings``），``tools/atom_parameter_table.py`` 用它生成
# 《原子参数表》的"适用管线"列。表里没有的键一律不猜：新参数要么登记，
# 要么被参数表的 ``--check`` 显式报"伤害族参数未登记"。
# ---------------------------------------------------------------------------

DAMAGE_PIPELINE_ATTACK = "attack"
DAMAGE_PIPELINE_DIRECT = "direct"

# op → 它实际跑的伤害管线。
DAMAGE_ATOM_PIPELINES = {
    # 攻击管线
    "deal_damage": DAMAGE_PIPELINE_ATTACK,
    # 直伤管线
    "direct_damage": DAMAGE_PIPELINE_DIRECT,
    "lose_health": DAMAGE_PIPELINE_DIRECT,
    # Round 43 / 批次 AG：``counter_pending_attack_damage`` 已删除（响应上下文里的
    # first_hit_damage + direct_damage 组合替代），所以这里不再登记它的管线；
    # 它的两个专用参数 ``ratio`` / ``multiplier`` 也从参数词汇表里撤下。
}

DAMAGE_PIPELINE_LABELS = {
    DAMAGE_PIPELINE_ATTACK: "攻击管线",
    DAMAGE_PIPELINE_DIRECT: "直伤管线",
}
DAMAGE_PIPELINE_BOTH_LABEL = "两条管线"

# 参数名 → 适用管线 + 等价别名 + 口径说明。
# ``pipelines`` 是 (DAMAGE_PIPELINE_ATTACK, DAMAGE_PIPELINE_DIRECT) 的子集。
DAMAGE_PARAM_PIPELINES = {
    "record_result": {
        "pipelines": (DAMAGE_PIPELINE_ATTACK, DAMAGE_PIPELINE_DIRECT),
        "note": "默认为 true。关闭时仅在本次事件内记录 last_damage，不覆盖全局伤害结果。",
    },
    # ---- 两条管线共用（同一个名字、同一份语义）----
    "target": {
        "pipelines": (DAMAGE_PIPELINE_ATTACK, DAMAGE_PIPELINE_DIRECT),
        "note": "选择器按集合解析（all / 列表 / 广域快照）",
    },
    "amount": {
        "pipelines": (DAMAGE_PIPELINE_ATTACK, DAMAGE_PIPELINE_DIRECT),
        "note": "运行时默认 0；引擎默认 6（deal_damage）/ 1（direct_damage）；本表标 ⚠，见附录 C",
    },
    "hits": {
        "pipelines": (DAMAGE_PIPELINE_ATTACK, DAMAGE_PIPELINE_DIRECT),
        "note": "段数（Round 30 起也是 deal_damage_multi 的替代：多段伤害 = 一条 deal_damage + hits）",
    },
    "inherit_extra_hits": {
        "pipelines": (DAMAGE_PIPELINE_ATTACK, DAMAGE_PIPELINE_DIRECT),
        "aliases": ("use_card_extra_hits",),
        "note": "子瓣继承；默认值保持各自现状——攻击 True / 直伤 False",
    },
    "on_hit": {
        "pipelines": (DAMAGE_PIPELINE_ATTACK, DAMAGE_PIPELINE_DIRECT),
        "note": "每次命中的回调步骤（攻击侧每段、直伤侧每次结算）",
    },
    "on_hit_once": {
        "pipelines": (DAMAGE_PIPELINE_ATTACK, DAMAGE_PIPELINE_DIRECT),
        "note": "每个目标只跑一次的回调步骤",
    },
    # Round 55 / 批次 AS：击杀回调（这段伤害把目标打死时跑一次，
    # ``target_id`` / ``vars.killed_target`` 指向被击杀的那名玩家）。
    "on_kill": {
        "pipelines": (DAMAGE_PIPELINE_ATTACK, DAMAGE_PIPELINE_DIRECT),
        "note": "击杀回调：这段伤害把目标打死时，对被击杀的每个目标各跑一次",
    },
    "log": {
        "pipelines": (DAMAGE_PIPELINE_ATTACK, DAMAGE_PIPELINE_DIRECT),
        "note": "步骤自带战报：false = 不打印本步骤那一行，字符串 = 模板",
    },
    "silent": {
        "pipelines": (DAMAGE_PIPELINE_ATTACK, DAMAGE_PIPELINE_DIRECT),
        "aliases": ("no_log", "hide_log"),
        "note": "silent:true == log:false；只静默步骤自带战报，攻击管线每次命中的结算行仍由伤害管线打印",
    },
    "source": {
        "pipelines": (DAMAGE_PIPELINE_ATTACK, DAMAGE_PIPELINE_DIRECT),
        "note": "攻击=攻击者选择器；直伤=选择器或来源文案（不像选择器时当文案），文案优先写 source_text",
    },
    # ---- 仅攻击管线 ----
    "is_precision": {
        "pipelines": (DAMAGE_PIPELINE_ATTACK,),
        "aliases": ("precision",),
        "note": "精准（消耗闪避）；攻击管线专有",
    },
    "precognition": {"pipelines": (DAMAGE_PIPELINE_ATTACK,), "note": "本次出牌临时精准"},
    "force_crit": {"pipelines": (DAMAGE_PIPELINE_ATTACK,), "note": "强制暴击"},
    "no_luck_crit": {"pipelines": (DAMAGE_PIPELINE_ATTACK,), "note": "不吃幸运的暴击"},
    "crit_bonus_multiplier": {"pipelines": (DAMAGE_PIPELINE_ATTACK,), "note": "暴击倍率加成"},
    "crit_bonus_damage": {"pipelines": (DAMAGE_PIPELINE_ATTACK,), "note": "暴击额外伤害"},
    "ignore_untargetable": {"pipelines": (DAMAGE_PIPELINE_ATTACK,), "note": "无视无法选定"},
    "power_once": {"pipelines": (DAMAGE_PIPELINE_ATTACK,), "note": "只在第一段算力量"},
    "on_crit": {"pipelines": (DAMAGE_PIPELINE_ATTACK,), "note": "暴击回调（攻击侧独有）"},
    "inherit_bounce_extra_hits": {"pipelines": (DAMAGE_PIPELINE_ATTACK,), "note": "弹射链（``bounce`` 选择器）每段是否继承子瓣"},
    "precision_inherit": {"pipelines": (DAMAGE_PIPELINE_ATTACK,), "note": "攻击是否继承来源卡牌的精准标签"},
    "per_target_amount": {"pipelines": (DAMAGE_PIPELINE_ATTACK,), "note": "弹射链后续每段伤害（省略 = 沿用主段的 ``amount``）"},
    "per_target_hits": {"pipelines": (DAMAGE_PIPELINE_ATTACK,), "note": "弹射链后续每段段数（省略 = 沿用主段的 ``hits``）"},
    # Round 42 / 批次 AF：``heal`` / ``heal_percent``（别名 ``ratio``）是
    # ``lifesteal_damage`` 的专有参数，``base`` / ``per_stack`` / ``stack_name`` /
    # ``max_stacks`` 是 ``triangle_damage`` 的专有参数——四个 op 一起删除后这六条
    # 参数登记也一并撤销（回复量改用 ``health_op`` 的 ``amount`` 表达式，
    # 层数改用 ``player_var_change`` 的 ``name`` / ``value``）。
    # Round 30 / 批次 Y：``times`` 随 ``deal_damage_multi`` 一起删除——它是那个
    # 原子独有的旧参数名，规范写法 ``deal_damage`` 只读 ``hits``。
    # ---- 仅直伤管线 ----
    "damage_type": {
        "pipelines": (DAMAGE_PIPELINE_DIRECT,),
        "note": "伤害类型（physical/magic/…）；直伤专有——攻击管线固定按物理攻击结算",
    },
    "damage_tag": {
        "pipelines": (DAMAGE_PIPELINE_DIRECT,),
        "note": "伤害标签（gtn:battery 等）；直伤专有",
    },
    "source_text": {
        "pipelines": (DAMAGE_PIPELINE_DIRECT,),
        "aliases": ("source_name", "label"),
        "note": "战报来源文案，三级回落 source_text→source_name→label；Round 28 起引擎路径同样认这一串",
    },
    "mode": {
        "pipelines": (DAMAGE_PIPELINE_DIRECT,),
        "aliases": ("damage_mode",),
        "note": "伤害步骤的共享键（Round 43 删除 counter_pending_attack_damage 后，由其它"
                "直接写 mode 的伤害步骤继续读；旧写法里的 attack 值请改用 deal_damage）",
    },
    # ---- 等价别名的登记项（与上面 canonical 项同管线；写在卡数据里照跑）----
    "precision": {
        "pipelines": (DAMAGE_PIPELINE_ATTACK,),
        "canonical": "is_precision",
        "note": "is_precision 的等价别名",
    },
    "use_card_extra_hits": {
        "pipelines": (DAMAGE_PIPELINE_ATTACK, DAMAGE_PIPELINE_DIRECT),
        "canonical": "inherit_extra_hits",
        "note": "inherit_extra_hits 的等价别名（Round 28 起卡数据已迁到统一名）",
    },
    "no_log": {
        "pipelines": (DAMAGE_PIPELINE_ATTACK, DAMAGE_PIPELINE_DIRECT),
        "canonical": "silent",
        "note": "silent 的等价别名",
    },
    "hide_log": {
        "pipelines": (DAMAGE_PIPELINE_ATTACK, DAMAGE_PIPELINE_DIRECT),
        "canonical": "silent",
        "note": "silent 的等价别名",
    },
    "source_name": {
        "pipelines": (DAMAGE_PIPELINE_DIRECT,),
        "canonical": "source_text",
        "note": "source_text 的等价别名（三级回落第二级）",
    },
    "label": {
        "pipelines": (DAMAGE_PIPELINE_DIRECT,),
        "canonical": "source_text",
        "note": "source_text 的等价别名（三级回落第三级）",
    },
    "damage_mode": {
        "pipelines": (DAMAGE_PIPELINE_DIRECT,),
        "canonical": "mode",
        "note": "mode 的等价别名",
    },
}

# 等价别名 → 统一名（只用于提示文案，运行时别名表仍在 mod_runtime_v2）。
DAMAGE_PARAM_ALIAS_TARGET = {
    "precision": "is_precision",
    "use_card_extra_hits": "inherit_extra_hits",
    "no_log": "silent",
    "hide_log": "silent",
    "source_name": "source_text",
    "label": "source_text",
    "damage_mode": "mode",
    "repeats": "bounces",
}


def damage_atom_pipeline(op: str) -> str:
    """这个 op 跑哪条伤害管线；不是伤害族返回 ""。"""

    return DAMAGE_ATOM_PIPELINES.get(str(op), "")


def damage_param_pipelines(param: str) -> tuple:
    """这个参数适用哪条管线；未登记返回 ()。"""

    entry = DAMAGE_PARAM_PIPELINES.get(str(param))
    return tuple(entry.get("pipelines") or ()) if entry else ()


def damage_param_label(param: str) -> str:
    """参数的"适用管线"标签：攻击管线 / 直伤管线 / 两条管线 / ""。"""

    pipelines = damage_param_pipelines(param)
    if not pipelines:
        return ""
    if len(pipelines) >= 2:
        return DAMAGE_PIPELINE_BOTH_LABEL
    return DAMAGE_PIPELINE_LABELS[pipelines[0]]


def damage_pipeline_hint(op: str, param: str) -> str:
    """只提示不报错：参数与所在管线不匹配时返回一句中文说明，否则 ""。

    例：``deal_damage`` 里写 ``damage_type``（直伤专有）——运行时与引擎都会
    忽略它，所以这里给一句显式提示，帮助卡数据作者发现写错管线。
    """

    pipeline = damage_atom_pipeline(op)
    if not pipeline:
        return ""
    param = str(param)
    entry = DAMAGE_PARAM_PIPELINES.get(param)
    if entry is None:
        return ""
    pipelines = tuple(entry.get("pipelines") or ())
    if not pipelines or pipeline in pipelines or len(pipelines) >= 2:
        return ""
    canonical = str(entry.get("canonical") or DAMAGE_PARAM_ALIAS_TARGET.get(param, param))
    alias_note = f"（{param} 是 {canonical} 的等价别名）" if canonical != param else ""
    return (
        f"参数 {param}{alias_note} 只适用于{DAMAGE_PIPELINE_LABELS[pipelines[0]]}；"
        f"`{op}` 走的是{DAMAGE_PIPELINE_LABELS[pipeline]}，它会被忽略"
    )


STEP_BODY_FIELDS = (
    "body", "then", "else", "on_cancel", "on_hit", "on_hit_once",
    "on_crit", "on_kill", "per_card",
)

STEP_BODY_WHEN_LIST = ("a", "b")
FOR_EACH_FIELDS = frozenset({
    "op", "source", "as", "bind", "body", "limit", "condition", "run_if", "unless", "log",
})
FOR_EACH_BINDINGS = ("var", "target", "selected_card")

RETIRED_STEP_BODY_FIELDS = {
    "steps": "body",
    "effects": "body",
    "after": "body",
    "on_card": "per_card",
    "after_each": "per_card",
}


def tag_op_scope(step: dict) -> str:
    return "card" if step.get("zones", step.get("zone")) in (None, "", [], {}) else "zone"


def retired_step_body_fields(step: dict):
    for field, replacement in RETIRED_STEP_BODY_FIELDS.items():
        # schedule.after counts occurrences. on_event.after can be a boolean.
        if field in step and (field != "after" or isinstance(step[field], list)):
            yield field, replacement


def iter_step_dicts(node: Any):
    """深度优先产出 payload 里所有步骤 dict（嵌套容器口径与运行时一致）。"""

    if isinstance(node, list):
        for item in node:
            yield from iter_step_dicts(item)
        return
    if not isinstance(node, dict):
        return
    op = node.get("op")
    if isinstance(op, str) and op:
        yield node
        for key in (*STEP_BODY_FIELDS, *STEP_BODY_WHEN_LIST):
            child = node.get(key)
            if isinstance(child, list):
                yield from iter_step_dicts(child)
        return
    for value in node.values():
        yield from iter_step_dicts(value)


def damage_pipeline_warnings(payload: Any) -> list:
    """扫一遍 v2 payload，收集"参数写错管线"的友好提示（warning 级，不是错误）。"""

    out: list = []
    seen = set()
    for step in iter_step_dicts(payload):
        op = step["op"]
        if not damage_atom_pipeline(op):
            continue
        for key in step:
            hint = damage_pipeline_hint(op, str(key))
            if hint and (op, str(key)) not in seen:
                seen.add((op, str(key)))
                out.append(f"{op}.{key}: {hint}")
    return out

# Round 25：被清理的卡专用旧 op 的"家族指路"文案。替代写法是一串通用步骤
# 组合（不是一个名字），完整对照表在 docs/引擎原子与数据步骤清单.md §8.2。
_FAMILY_HINT = {
    family: f"通用步骤组合（见 docs/引擎原子与数据步骤清单.md §8.2「{family}」）"
    for family in ("Hel", "Arctic", "Bio", "Jungle", "Ocean", "Void")
}


# Round 20: 清理掉的原子（实现与登记都已删除）。老包如果还写这些名字，
# 校验层会给出"已移除 + 替代写法"，运行时 v2 路径也会抛同样的错误，
# 不会静默变成"什么也没发生"。
#
# ``None`` 表示没有等价替代（原本就是空实现或未实现过的声明性名字）。
REMOVED_ATOMIC_OPS = {
    # Round 102 / 批次 CX-2：「回合回复」整条下沉成数据——施加端是卡步骤
    # （status_op 合并 + health_op/resource_op 立刻回复 + log 战报），结算端是两个状态的
    # events.on_turn_start。官方数据已全部迁移（Jungle 的大丽花 / 魔法大丽花）。
    "apply_turn_regen": '{"op":"status_op","action":"set","target":"choice_target",'
                        '"status":"jungle:turn_heal_power","amount":{"op":"max","values":['
                        '{"op":"status_stack","target":"choice_target",'
                        '"status":"jungle:turn_heal_power","ignore_immunity":true},3]}}'
                        ' + status_op(set turns) + health_op(heal) + log（完整写法见'
                        '.codex-tmp/round102/regen_steps.py）',
    # Round 44 / 批次 AH：弹射从专用原子改成"目标选择器 + 逐段参数"。
    # 替代写法是 ``deal_damage`` 的 ``target`` 写成 ``{"selector":"bounce",...}``：
    # 预抽时机、响应/预知可见的目标集合、每段的伤害与段数、``last_damage``
    # 全部由引擎的弹射链接管。迁移前 / 迁移后对拍见 ``.codex-tmp/round44/rd44.md``。
    "ricochet_attack": '{"op":"deal_damage","target":{"selector":"bounce",'
                       '"source":"target","count":4,"exclude_previous":true,'
                       '"allow_self":true,"prepare_at_play":true},'
                       '"amount":6,"hits":1,"inherit_extra_hits":false,'
                       '"per_target_amount":6,"per_target_hits":1,"precision_inherit":true}'
                       '（``per_target_*`` 省略时沿用主段的 ``amount`` / ``hits``；'
                       '``count_from:"positive_hits"`` = 旧 ``bounces_from_positive_hits``；'
                       '``scale_bounces_by_fission`` 决定预抽数量是否乘子瓣层数）',
    "bounce_attack": '见 ``ricochet_attack``：Round 22 的旧名，Round 44 随原子一起退役',
    "arctic_ricochet_attack": '见 ``ricochet_attack``：Round 25 的旧名，Round 44 随原子一起退役',
    "desert_marble_attack": '见 ``ricochet_attack``：Round 25 的旧名，Round 44 随原子一起退役',
    "electric_web_arm": '请声明 on_equipment_projection.draw_damage，并用 '
                        '{"op":"equipment_op","mode":"arm_draw_damage"} 启用',
    # Round 43 / 批次 AG（"能组合就删"续扫）：3 个原子逐个验证后删除，
    # 替代写法如下。判定证据与"迁移前 / 迁移后"对拍见 `.codex-tmp/round43/rd43.md`。
    #   * 空步骤：实现就是 ``return None``，机制由装备标签承载。
    "plank_immunity": '使用 on_equipment_projection.while_equipped.block_attack，'
                      '例如 {"card_type":"thorn","max_paid_e":1}',
    #   * 费用修正：写的字段本来就在 card_prop_change 的白名单属性里。
    "modify_next_cost": '{"op":"card_prop_add_to_zone","target":"target","zone":"hand",'
                        '"property":"temp_heavy_value","amount":1,"require_selectable":false,'
                        '"silent":true}（加费；减费换 property:"temp_swift_value"；'
                        'temp_swift/temp_heavy 标签同步在 _set_card_property_value 里）'
                        '（旧名 increase_next_cost / reduce_next_cost 也改指这条）',
    #   * 反击：反弹输入量在响应上下文里，数据用取值表达式读。
    "counter_pending_attack_damage": '{"op":"if_else","condition":{"op":"compare",'
                                     '"a":{"op":"var","name":"first_hit_damage"},"operator":">","b":0},'
                                     '"then":[{"op":"direct_damage","target":"target",'
                                     '"amount":{"op":"ceil","value":{"op":"mul","a":0.6,'
                                     '"b":{"op":"var","name":"first_hit_damage"}}},'
                                     '"damage_type":"physical","source_text":"盐"}]}'
                                     '（``_run_v2_card_event`` 把 extra_context 并进 '
                                     'context["vars"]，first_hit_damage / first_damage / '
                                     'incoming_damage_parts 都在里面）',
    # Round 42 / 批次 AF（极端收敛："能组合就删"）：14 个原子逐个定论后删除，
    # 替代写法如下。判定依据与 A/B 见 `.codex-tmp/round42/rd42.md`。
    #
    #   * 六条"只播报"的步骤：它们写的字段在引擎、卡数据、序列化与客户端里
    #     **零读取方**，实际行为就是那一行默认战报，所以替代写法是一行 ``log``。
    "transform_card": '{"op":"log","message":"变换<牌名>效果触发"}（原实现只播报；变形请用 move_card）',
    # Round 55 / 批次 AS（变身族）：``transform_cards`` 拆成"遍历 + 原地换牌"两步，
    # 抽卡定义改由取值表达式 ``random_card`` 负责（权重 = 卡定义 ``count``，
    # 与旧实现同一张池：跳过 sublime / 非法的队伍限定牌、只抽允许卡池）。
    "transform_cards": '用 for_each 遍历牌区，再用 move_card(mode:"transform") 原地替换各实例，'
                       'into 可用 random_card 表达式。',
    "modify_damage": '{"op":"log","message":"修改伤害公式：<formula>"}（formula 全仓库无读取方）',
    "emit_event": '{"op":"log","message":"广播事件：<事件名>"}（事件总线无订阅方；要静默写 log:false）',
    "global_mult": '{"op":"log","message":"全场伤害倍率x2"}（global_damage_mult/global_heal_mult/global_cost_mult 零读取方）',
    "turn_mod_add": '{"op":"log","message":"每回合能量回复+1"}（e_regen_mod/m_regen_mod/draw_mod 零读取方）',
    "mark_self_damage_source": '{"op":"log","message":"<目标>下次伤害来源标记为自身"}（self_damage_next 零读取方）',
    #
    #   * 五条"写的字段已有既有写入口"的步骤（官方包里已有同样的数据写法）：
    "activate_corruption": '{"op":"equipment_prop_set","equipment":{"ref":"current_equipment"},"property":"corruption_active","value":1}'
                           '（vanilla:corruption 的卡数据就是这么写的）',
    "counter_equip_protect": '{"op":"player_prop_change","mode":"add","property":"equipment_protection","target":"self","value":1}',
    "equip_protection": '{"op":"player_prop_change","mode":"add","property":"equipment_protection","target":"self","value":1}'
                        '（counter_equip_protect 的旧别名，与规范名一起退役）',
    "card_counter": '{"op":"card_prop_change","mode":"add","property":"play_count","value":1,"card":{"ref":"current_card"}}'
                    '（equip_turns 同理换成 property:"equip_turns"；reset = 两条 mode:"set" value:0）',
    "fission": '{"op":"card_prop_change","mode":"add","property":"fission_level","value":1,"card":{"ref":"selected_card"}}'
               '（clamp_card_layer 钳位与 fission_count 同步都在 _set_card_property_value 里；'
               '选牌窗口写 request(type:"card")）',
    #
    #   * 三条"两步通用组合"（官方包 vanilla:triangle / vanilla:fang / vanilla:fusion
    #     的卡数据就是这些写法）：
    "lifesteal_damage": '{"op":"deal_damage","target":"enemy","amount":8} + '
                        '{"op":"if_else","condition":{"op":"compare","a":{"op":"last_damage"},"operator":">","b":0},'
                        '"then":[{"op":"health_op","mode":"heal","target":"self","amount":'
                        '{"op":"div","a":{"op":"mul","a":{"op":"last_damage"},"b":8},"b":10}}]}'
                        '（vanilla:fang 的写法：先 deal_damage，再按 last_damage 的比例回复；'
                        '固定回复量就把 amount 换成常量）',
    "triangle_damage": '{"op":"deal_damage","target":"target","amount":{"op":"add","a":6,"b":'
                       '{"op":"mul","a":3,"b":{"op":"var","name":"三角形层数","target":"self"}}}} + '
                       '{"op":"if_else","condition":{"op":"compare","a":{"op":"last_damage"},"operator":">","b":0},'
                       '"then":[{"op":"player_var_change","mode":"set","target":"self","name":"三角形层数",'
                       '"value":{"op":"min","a":4,"b":{"op":"add","a":{"op":"var","name":"三角形层数","target":"self"},"b":1}}}]}'
                       '（vanilla:triangle 的写法：层数读 var、上限用 min、写完由 '
                       '_sync_custom_var_alias 同步 triangle_stacks；状态免疫期间 var 读取自动返回 0）',
    #   * 两条"伞原子"的续接（它们自己也是 Round 37/38 的合并产物，这里一起删）：
    "action_filter": '（按 mode 拆成既有原子）block_own → '
                     '{"op":"player_prop_change","mode":"set","property":"shovel_active","value":1,"target":"self"}；'
                     'block_type → {"op":"player_prop_change","mode":"set","property":"attack_blocked","target":"enemy",'
                     '"value":{"op":"max","a":{"op":"player_property","property":"attack_blocked","target":"enemy"},"b":1}}；'
                     'force_type → 同上 property:"attack_only"；'
                     'negate → {"op":"log","message":"<目标>的<牌型>牌将失效"}（negate_next 零读取方）',
    "fusion": '见官方包 vanilla:fusion 的卡数据（request(type:"card", multi:true, same_name:true) 选 2 张同名攻击牌 → '
              '一组 player_var_change 初始化 __聚变层数合计 / __裂变层数最大值 … → for_each 逐张读 card_prop 求合计与最大值 → '
              'card_prop_change 写回保留的那张 → move_card 把其余张弃掉）；'
              '旧原子里的 count/max_count/fusion_uses_two_cards 就是这几步的参数',
    # Round 39 / 批次 AE：第三只眼下沉为 tag_op(when_tag/unless_tag)。
    "third_eye_precision_or_hidden": "{\"op\": \"tag_op\", \"action\": \"add\", \"card\": \"selected_card\", \"tag\": \"stealth\", \"when_tag\": \"precision\", \"log\": false}",

    # Round 41 / 批次 AE-5（收尾）：5 个长尾原子逐个定论后删除，替代写法如下。
    #   * 护目镜：视图权限下沉成装备标签 ``continuous_deck_reveal``，
    #     引擎按 ``_goggles_view_targets_for`` 读装备的 ``effect_target``。
    "goggles_enable": (
        '{"flags":["continuous_deck_reveal"]} + '
        '{"op":"move_card","zone":"equipment","effect_target":"choice_target"}'
        '（装备在场即生效，与 garden:antennae 的 continuous_hand_reveal 同一套口径）'
    ),
    #   * 卡牌聚变倍率 → card_prop_change(mode:"mul")
    "card_damage_multiply": (
        '{"op":"card_prop_change","mode":"mul","property":"fusion_level",'
        '"value":2,"card":{"ref":"current_card"}}'
    ),
    #   * 倒计时 → "写初值 + 定时减一"两条通用步骤
    "countdown_var": (
        '{"op":"player_var_change","mode":"set","name":"timer","value":3,"target":"self"} + '
        '{"op":"schedule","event":"target_turn_start","repeat":3,'
        '"target":"self","body":[{"op":"player_var_change","mode":"sub","name":"timer",'
        '"value":1,"target":"self"}]}'
    ),
    #   * 卡内计数 → card_var_change（写 card.custom_vars，可被取值表达式与 to_dict 读到）
    "create_counter": (
        '{"op":"card_var_change","mode":"add","name":"counter1","value":1,'
        '"card":{"ref":"current_card"}}'
    ),
    #   * 声明响应是返回 None 的空占位步骤，没有等价写法（反制窗口由卡数据
    #     ``response_trigger`` 与引擎响应系统承载）。
    "response_declare": "",

    # Round 24（C 类同形小原子合并）：下面这批名字的形状几乎相同，差异都能被
    # 参数覆盖，已合并成右边给出的规范写法。旧数据写旧名会在校验层与运行时
    # 拿到"已移除 + 替代写法"的显式报错（不静默）。
    #   * 状态三兄弟 → status_add_named（log 模板复刻旧默认战报）
    "poison": '{"op":"status_op","action":"add","status":"poison","target":"enemy","amount":4,"log":"{target}+{amount}中毒"}',
    "burn": '{"op":"status_op","action":"add","status":"burn","target":"enemy","amount":4,"log":"{target}+{amount}灼烧"}',
    "toxic": '{"op":"status_op","action":"add","status":"toxic","target":"enemy","amount":1,"log":"{target}+{amount}淬毒"}',
    "apply_poison": '{"op":"status_op","action":"add","status":"poison","target":"enemy","amount":1,"log":"{target}+{amount}中毒"}',
    "apply_burn": '{"op":"status_op","action":"add","status":"burn","target":"enemy","amount":1,"log":"{target}+{amount}灼烧"}',
    "apply_toxic": '{"op":"status_op","action":"add","status":"toxic","target":"enemy","amount":1,"log":"{target}+{amount}淬毒"}',
    #   * 护甲/闪避族 → player_stat_change（mode 选 add/remove/set，stat 选 armor/dodge）
    "add_armor": '{"op":"player_stat_change","mode":"add","stat":"armor","target":"self","value":2}',
    "gain_armor": '{"op":"player_stat_change","mode":"add","stat":"armor","target":"self","value":2}',
    "remove_armor": '{"op":"player_stat_change","mode":"remove","stat":"armor","target":"enemy","value":2}',
    "set_armor": '{"op":"player_stat_change","mode":"set","stat":"armor","target":"self","value":0}',
    "dodge_permanent": '{"op":"player_stat_change","mode":"add","stat":"dodge","target":"self","value":1}',
    "gain_dodge": '{"op":"player_stat_change","mode":"add","stat":"dodge","target":"self","value":1}',
    "dodge_this": '{"op":"player_stat_change","mode":"add","stat":"dodge","target":"self","value":1,"log":"{target}获得1层闪避（针对本次攻击）"}',
    #   * 清状态族 → clear_statuses(preset=...)
    "clear_buffs": '{"op":"status_op","action":"clear","preset":"buffs","target":"self"}',
    "clear_debuffs": '{"op":"status_op","action":"clear","preset":"debuffs","target":"self"}',
    "clear_all_effects": '{"op":"status_op","action":"clear","preset":"all","target":"self"}',
    #   * 每回合修正族 → turn_mod_add（Round 42 / 批次 AF 起 turn_mod_add 本身也
    #     删除了：它写的 e_regen_mod/m_regen_mod/draw_mod 零读取方，替代写法是
    #     ``{"op":"log",…}``）
    "mod_e_regen": '{"op":"log","message":"每回合能量回复+1"}（turn_mod_add 已删除：字段零读取方）',
    "mod_m_regen": '{"op":"log","message":"每回合魔力回复+1"}（turn_mod_add 已删除：字段零读取方）',
    "mod_draw": '{"op":"log","message":"每回合抽牌数+1"}（turn_mod_add 已删除：字段零读取方）',
    #   * 资源消耗族 → spend_resource（Round 31：resource_spend 也已删除，
    #     ``spend_resource`` 收 ``target``，要旧默认战报就显式写 log）
    "cost_e": '{"op":"resource_op","resource":"e","mode":"spend","amount":1,"target":"self","log":"{target}消耗{amount}E"}',
    "cost_m": '{"op":"resource_op","resource":"m","mode":"spend","amount":1,"target":"self","log":"{target}消耗{amount}M"}',
    #   * 全场倍率族 → global_mult（Round 42 / 批次 AF 起 global_mult 本身也删除了：
    #     三个 global_*_mult 字段零读取方，替代写法是一行 ``log``）
    "global_damage_mult": '{"op":"log","message":"全场伤害倍率x2"}（global_mult 已删除：字段零读取方）',
    "global_heal_mult": '{"op":"log","message":"全场治疗倍率x2"}（global_mult 已删除：字段零读取方）',
    "global_cost_mult": '{"op":"log","message":"全场费用倍率x2"}（global_mult 已删除：字段零读取方）',
    #   * 卡内标签族 → add_tag(mode=...)
    "tag_add_named": '{"op":"tag_op","action":"add","card":{"ref":"current_card"},"tag":"exile","log":false}',
    "tag_remove_named": '{"op":"tag_op","action":"remove","card":{"ref":"current_card"},"tag":"exile"}',
    #   * 装备减抽族 → draw 的 modifiers（Round 32 / 批次 AA：``equip_reduce_draw``
    #     本身也并进 ``draw`` 了）
    "equip_reduce_own_draw": '{"op":"status_op","action":"add","status":"sluggish","target":"self","amount":1}',
    "equip_reduce_enemy_draw": '{"op":"status_op","action":"add","status":"sluggish","target":"enemy","amount":1}',
    #   （Round 38 / 批次 AD-3 曾把它们并进 ``action_filter(mode:"block_type")``；
    #   Round 42 / 批次 AF 又把 ``action_filter`` 删了，这里同步成"玩家属性 +
    #   max 表达式"的最终写法——``attack_blocked`` 也是官方包 ``sewers:poo`` /
    #   ``ocean:jelly`` 在用的数据写法。）
    "block_enemy_attacks": (
        '{"op":"player_prop_change","mode":"set","property":"attack_blocked","target":"enemy",'
        '"value":{"op":"max","a":{"op":"player_property","property":"attack_blocked","target":"enemy"},"b":1}}'
    ),
    "counter_block_enemy_attacks": (
        '{"op":"player_prop_change","mode":"set","property":"attack_blocked","target":"enemy",'
        '"value":{"op":"max","a":{"op":"player_property","property":"attack_blocked","target":"enemy"},"b":1}}'
    ),
    "counter_dodge": '{"op":"player_stat_change","mode":"add","stat":"dodge","target":"self","value":1}',
    "counter_nazar": '{"op":"status_op","action":"add","status":"nazar","target":"self","amount":2}',
    "counter_negate_skill": '{"op":"player_prop_change","mode":"set","property":"negate_next_skill","target":"self","value":1}',
    "counter_set_invincible_then_die": '{"op":"player_prop_change","mode":"set","property":"bandage_active","value":1}',
    "equip_add_toxic": '{"op":"status_op","action":"add","status":"toxic","target":"enemy","amount":1,"log":"{target}+{amount}淬毒"}',
    "equip_on_destroy_remove_poison_damage": None,
    "equip_reduce_enemy_e": '{"op":"player_prop_change","mode":"add","property":"overload","target":"enemy","value":1}',
    "equip_reduce_own_e": '{"op":"player_prop_change","mode":"add","property":"overload","target":"self","value":1}',
    "equip_set_health": '{"op":"health_op","mode":"set","target":"self","amount":60}',
    "equip_sponge": '{"op":"player_prop_change","mode":"set","property":"sponge_active","target":"target","value":1}',
    # Round 42 / 批次 AF：``action_filter`` 已删除，改成"玩家属性 + max 表达式"。
    "force_enemy_attacks_only": (
        '{"op":"player_prop_change","mode":"set","property":"attack_only","target":"enemy",'
        '"value":{"op":"max","a":{"op":"player_property","property":"attack_only","target":"enemy"},"b":1}}'
    ),
    "random_move_card_to_hand": '{"op":"move_card","mode":"random","source_zone":"discard","zone":"hand","amount":1}',
    "move_random_card_to_hand": '{"op":"move_card","mode":"random","source_zone":"discard","zone":"hand","amount":1}',
    "desert_wind_schedule": None,
    "garden_mecha_antennae": '{"op":"reveal","mode":"enemy_hand","target":"target"}',

    # Round 25（登记残留清理）：下面这批卡专用旧 op 在 Round 1/2 就被改写成
    # 通用步骤，卡数据 0 引用，但登记一直没删。它们在 ``_CORE_LOGIC_OPS`` 里的
    # 位置已经注销（写出来是显式报错，不静默）；替代写法按家族列在
    # ``docs/引擎原子与数据步骤清单.md`` §8.2，这里给一句可读的指路。
    "hel_add_luck": _FAMILY_HINT["Hel"],
    "hel_apply_blazing_fire": _FAMILY_HINT["Hel"],
    "hel_blood_dice": _FAMILY_HINT["Hel"],
    "hel_bugatti_draw": _FAMILY_HINT["Hel"],
    "hel_card_attack": _FAMILY_HINT["Hel"],
    "hel_chip_attack": _FAMILY_HINT["Hel"],
    "hel_fire_by_equipment": _FAMILY_HINT["Hel"],
    "hel_lucky_attack": _FAMILY_HINT["Hel"],
    "hel_magic_clover_trigger": _FAMILY_HINT["Hel"],
    "hel_magic_dice_attack": _FAMILY_HINT["Hel"],
    "hel_magic_gunpowder": _FAMILY_HINT["Hel"],
    "hel_trigger_fire_once": _FAMILY_HINT["Hel"],
    "arctic_apply_frost": _FAMILY_HINT["Arctic"],
    "arctic_ice": _FAMILY_HINT["Arctic"],
    "arctic_icicle_shuffle_discard": _FAMILY_HINT["Arctic"],
    "arctic_nuke": _FAMILY_HINT["Arctic"],
    "arctic_snowflake_copy": _FAMILY_HINT["Arctic"],
    "bio_add_shield_conversion": _FAMILY_HINT["Bio"],
    "bio_clear_poison_fire": _FAMILY_HINT["Bio"],
    "jungle_add_maple_to_hand": _FAMILY_HINT["Jungle"],
    "jungle_dianthus_record_use": _FAMILY_HINT["Jungle"],
    "jungle_dianthus_restore_power": _FAMILY_HINT["Jungle"],
    "jungle_monstera_heal_team": _FAMILY_HINT["Jungle"],
    "ocean_add_blood_debt": _FAMILY_HINT["Ocean"],
    "ocean_dead_leaf_slow_if_no_counter": _FAMILY_HINT["Ocean"],
    "ocean_discard_count_damage": _FAMILY_HINT["Ocean"],
    "ocean_random_blind_hand": _FAMILY_HINT["Ocean"],
    "ocean_sapphire_mark": _FAMILY_HINT["Ocean"],
    "ocean_status_tag_damage": _FAMILY_HINT["Ocean"],
    "void_add_card_to_deck": _FAMILY_HINT["Void"],
    "void_add_temp_heavy_to_hand": _FAMILY_HINT["Void"],
    "void_add_void_to_hand": _FAMILY_HINT["Void"],
    "void_antimatter_damage": _FAMILY_HINT["Void"],
    "void_copy_response_card": _FAMILY_HINT["Void"],
    "void_damage_all_except_self": _FAMILY_HINT["Void"],
    "void_dlc_action": _FAMILY_HINT["Void"],
    "void_exile_selected_card": _FAMILY_HINT["Void"],
    "void_exile_target_hand": _FAMILY_HINT["Void"],
    "void_give_selected_hand_flag": _FAMILY_HINT["Void"],
    "void_magic_corruption": _FAMILY_HINT["Void"],
    "void_magic_relativity_damage_end": _FAMILY_HINT["Void"],
    "void_magic_wing_damage": _FAMILY_HINT["Void"],
    "void_move_selected_card": _FAMILY_HINT["Void"],
    "void_puppeteer": _FAMILY_HINT["Void"],
    "void_quantum_randomize": _FAMILY_HINT["Void"],
    "void_satan_swap": _FAMILY_HINT["Void"],
    "void_scythe_damage": _FAMILY_HINT["Void"],
    "void_set_void_all_cards": _FAMILY_HINT["Void"],
    "void_soap_wide_strike": _FAMILY_HINT["Void"],
    "void_toggle_void_hand": _FAMILY_HINT["Void"],
    "void_transform_own_cards": _FAMILY_HINT["Void"],
    "void_turn_count_damage": _FAMILY_HINT["Void"],

    # Round 25：文档里出现过、但从没有任何实现的"保留名"（Round 15 的
    # 长尾审计就把它们记成"文档保留名"）。没有等价替代，写了就是显式报错。
    "call": None,
    "choose": None,
    "emit": None,
    "gain_resource": None,
    "mod": None,
    "ref": None,
    "sequence": None,
    "set": None,
    "stop": None,

    # Round 26（公式型原子拆分）：下面 6 个原子把"从场上算出来的数"写死在实现
    # 里（装备数 / 剩余 M / 牌堆数 / 手牌上限差）。公式已搬进卡数据，实现整个
    # 删除，旧名给"已移除 + 替代写法"的显式报错。
    "apply_jungle_status": (
        '{"op":"status_op","action":"add","target":"target","status":"jungle:fragile","amount":1,'
        '"log":"{target}获得{amount}层易损"}'
    ),
    "magic_grapes_damage": (
        '{"op":"direct_damage","target":"target","amount":3,'
        '"hits":{"op":"add","values":[1,{"op":"zone_count","zone":"equipment","target":"target"}]},'
        '"source":"电击","damage_type":"magic","damage_tag":"gtn:battery"}'
    ),
    "consume_magic_for_status": (
        '[{"op":"set_var","name":"m","value":{"op":"player_stat","target":"self","stat":"magic"}},'
        '{"op":"if_else","condition":{"op":"compare","a":{"op":"var","name":"m"},"operator":">","b":0},'
        '"then":[{"op":"player_prop_set","target":"self","property":"magic","value":0},'
        '{"op":"status_op","action":"add","target":"target","status":"jungle:toxic_poison",'
        '"amount":{"op":"var","name":"m"}}]}]'
    ),
    "yin_yang_effect": (
        '[{"op":"set_var","name":"n","value":{"op":"zone_count","zone":"deck","target":"target"}},'
        '{"op":"move_card","mode":"batch","zone":"deck","target":"target","position":"bottom","log":false,'
        '"cards":{"selector":"zone_cards","zone":"hand","owner":"target","filter":{"require_selectable":false}}},'
        '{"op":"draw","target":"target","amount":{"op":"var","name":"n"}}]'
    ),
    "flower_burst": (
        '{"op":"if_else","condition":{"op":"compare","a":{"op":"equipment_prop",'
        '"equipment":"current_equipment","prop":"turns_equipped"},"operator":">=","b":1},'
        '"then":[{"op":"status_op","action":"add","target":"target","status":"poison","amount":16},'
        '{"op":"destroy_current_equipment"}]}'
    ),
    "draw_to_hand_limit": (
        '{"op":"if_else","condition":{"op":"compare","a":{"op":"sub","values":'
        '[{"op":"player_stat","target":"self","stat":"hand_limit"},'
        '{"op":"zone_count","zone":"hand","target":"self"}]},"operator":">","b":0},'
        '"then":[{"op":"draw","target":"self","amount":...,"log_amount":"requested"}]}'
    ),

    # Round 27（丢弃族：公式/随机 + 尾部取牌 → 取值表达式 + 通用步骤）：这两个
    # 原子的"手牌张数钳位 + 逐张记主动弃牌"语义与 ``move_to_discard`` 完全一致，
    # 缺的只是取值能力，已补成 ``zone_random_ids``（随机 N 张）与
    # ``zone_top_ids`` 的 ``order:"bottom"``（尾部 N 张）；记账统一走
    # ``GameEngine._discard_card_and_note``。N = 请求张数（表达式），
    # 下面两条按"默认参数"写（不写 ``count_as_active_discard`` 时默认 true）。
    "random_discard_from_hand": (
        '[{"op":"set_var","name":"count","value":0},'
        '{"op":"for_each","items":{"op":"zone_random_ids","target":"target","zone":"hand",'
        '"count":N},"as":"pick_iid","steps":['
        '{"op":"move_to_discard","card":{"ref":"card_instance","instance_id":'
        '{"op":"var","name":"pick_iid"}},"count_as_active_discard":true,"silent":true},'
        '{"op":"add_var","name":"count","value":1}]},'
        '{"op":"log","target":"target","message":"{target}随机弃置{count}张手牌"}]'
    ),
    "discard": (
        '[{"op":"for_each","items":{"op":"zone_top_ids","zone":"hand","order":"bottom",'
        '"count":N},"as":"pick_iid","steps":['
        '{"op":"move_card","zone":"discard","card":{"ref":"card_instance","instance_id":'
        '{"op":"var","name":"pick_iid"}},"count_as_active_discard":true,"silent":true}]},'
        '{"op":"log","message":"{source}丢弃{amount}张手牌","amount":N}]'
    ),

    # ------------------------------------------------------------------
    # Round 29 / 批次 X：同形对 + 前缀族 + 状态族复核后的合并
    #
    # 判"合"的每一族都满足三个条件（见 .codex-tmp/round29/rd29.md）：
    # 语义一致、差异能被参数覆盖、逐卡 A/B 等价。替换写法按"最小改动"
    # 写：``mode``/``scope``/``zone`` 覆盖原来的 op 名差异，其余参数照抄。
    # ------------------------------------------------------------------
    #   * 玩家自定义变量五兄弟 → player_var_change(mode=...)
    "var_set": '{"op":"player_var_change","mode":"set","target":"self","name":"var","value":0}',
    "var_add": '{"op":"player_var_change","mode":"add","target":"self","name":"var","value":1}',
    "var_sub": '{"op":"player_var_change","mode":"sub","target":"self","name":"var","value":1}',
    "var_mul": '{"op":"player_var_change","mode":"mul","target":"self","name":"var","value":2}',
    "var_div": '{"op":"player_var_change","mode":"div","target":"self","name":"var","value":2}',
    #   * 玩家属性写值两条 → player_prop_change(mode=...)
    "player_prop_set": '{"op":"player_prop_change","mode":"set","target":"self","property":"health","value":0}',
    "player_prop_add": '{"op":"player_prop_change","mode":"add","target":"self","property":"health","value":1}',
    #   * 卡牌自定义变量两条 → card_var_change(mode=...)
    "card_var_set": '{"op":"card_var_change","mode":"set","card":{"ref":"current_card"},"name":"var","value":0}',
    "card_var_add": '{"op":"card_var_change","mode":"add","card":{"ref":"current_card"},"name":"var","value":1}',
    #   * 卡内计数器三兄弟 → card_counter(mode=...)（Round 42 / 批次 AF 起
    #     ``card_counter`` 本身也删除，改由卡牌属性族写 ``play_count`` /
    #     ``equip_turns``；这两个字段随后补进了 card_prop_change 的属性白名单）
    "record_play_count": '{"op":"card_prop_change","mode":"add","property":"play_count","value":1,"card":{"ref":"current_card"}}',
    "record_equip_turns": '{"op":"card_prop_change","mode":"add","property":"equip_turns","value":1,"card":{"ref":"current_card"}}',
    "reset_counter": '{"op":"card_prop_change","mode":"set","property":"play_count","value":0,"card":{"ref":"current_card"}} + '
                     '{"op":"card_prop_change","mode":"set","property":"equip_turns","value":0,"card":{"ref":"current_card"}}',
    #   * 耐久三兄弟 → 卡牌属性族（property:"durability"，负 amount 即扣）
    "gain_durability": '{"op":"card_prop_add","card":{"ref":"current_card"},"property":"durability","amount":1}',
    "lose_durability": '{"op":"card_prop_add","card":{"ref":"current_card"},"property":"durability","amount":-1}',
    "set_durability": '{"op":"card_prop_set","card":{"ref":"current_card"},"property":"durability","value":3}',
    #   * 摧毁装备四条（含运行时薄封装）→ destroy_equipment(mode=..., scope=...)
    "destroy_random_equip": '{"op":"equipment_op","mode":"destroy","pick":"random","scope":"target","target":"enemy"}',
    "destroy_all_equip": '{"op":"equipment_op","mode":"destroy","pick":"all","scope":"target","target":"enemy"}',
    "destroy_all_field_equip": '{"op":"equipment_op","mode":"destroy","pick":"all","scope":"field"}',
    #   * 取牌三条 → request(type:"zone")
    #     （Round 29 合并成 choose_from_zone，Round 36 / 批次 AD-1 再并进 request 伞）
    "choose_from_deck": '{"op":"request","type":"zone","zone":"deck","target":"self"}',
    "choose_from_discard": '{"op":"request","type":"zone","zone":"discard","target":"self"}',
    "choose_from_exile": '{"op":"request","type":"zone","zone":"exile","target":"self"}',
    #   * 区域移动四条 → move_card(zone=...)
    "move_to_hand": '{"op":"move_card","zone":"hand","card":{"ref":"selected_card"},"target":"self"}',
    "move_to_deck": '{"op":"move_card","zone":"deck","card":{"ref":"current_card"},"position":"top"}',
    "move_to_discard": '{"op":"move_card","zone":"discard","card":{"ref":"current_card"}}',
    "move_to_exile": '{"op":"move_card","zone":"exile","card":{"ref":"current_card"}}',

    # ------------------------------------------------------------------
    # Round 30 / 批次 Y：零用量清理（状态旧写法 + 多段伤害）
    #
    # 这一批删的都是"同一条实现换个名字"的重复语义，官方 20 个包 0 次使用、
    # 编辑器/校验器 0 依赖。旧名写出来仍走同一条"已移除 + 替代写法"报错路径，
    # 替代写法按**能逐字复刻旧默认**的最小写法给（旧状态三兄弟的差别只有
    # "未写 log 时默认播报"，补一个 ``"log":true`` 即可）。
    # ------------------------------------------------------------------
    #   * 状态旧写法三兄弟 → 规范写法 + log:true（旧默认那句战报）
    #     Round 31：``set_status`` 的替代也跟着 ``set_status_named`` 一起并进
    #     ``status_add_named(mode:"set")``。
    "add_status": '{"op":"status_op","action":"add","target":"self","status":"poison","amount":1,"log":true}',
    "set_status": '{"op":"status_op","action":"set","target":"self","status":"poison","amount":1,"log":true}',
    "remove_status": '{"op":"status_op","action":"remove","target":"self","status":"poison","amount":1,"log":true}',
    #   * 多段伤害两条 → deal_damage(hits=N)（Round 28 起 hits 是段数的统一名）
    "deal_damage_multi": '{"op":"deal_damage","target":"enemy","amount":6,"hits":3}',
    "damage_multi": '{"op":"deal_damage","target":"enemy","amount":6,"hits":3}',

    # ------------------------------------------------------------------
    # Round 31 / 批次 Z：真删的兼容垫片 + 真合并的六个族
    #
    # 判据（本批逐条实测）：卡数据 0 引用、编辑器/校验器 0 依赖、没有
    # getattr/字符串调度的动态引用。带参数替代的一条进本表（替代写法是完整
    # JSON），纯改名的进 RENAMED_ATOMIC_OPS。所有名字在两条执行路径上都会拿到
    # "已移除 + 请改用"的显式报错。
    # ------------------------------------------------------------------
    #   * Round 29 留的六个同名兼容垫片（本轮真删；私有调用点见报告）
    "move_to_hand": '{"op":"move_card","zone":"hand","card":{"ref":"selected_card"},"target":"self"}',
    "var_set": '{"op":"player_var_change","mode":"set","target":"self","name":"var","value":0}',
    "player_prop_set": '{"op":"player_prop_change","mode":"set","target":"self","property":"health","value":0}',
    "player_prop_add": '{"op":"player_prop_change","mode":"add","target":"self","property":"health","value":1}',
    "card_var_set": '{"op":"card_var_change","mode":"set","card":{"ref":"current_card"},"name":"var","value":0}',
    "card_var_add": '{"op":"card_var_change","mode":"add","card":{"ref":"current_card"},"name":"var","value":1}',
    #   * 状态族：clear_status → status_remove_named(amount:"all")；
    #     set_status_named → status_add_named(mode:"set")；
    #     resolve_status_once → settle_status(reduce:N)（默认战报要显式写 log）
    "clear_status": '{"op":"status_op","action":"remove","target":"self","status":"poison","amount":"all","log":"{target}的{status}已清除"}',
    "set_status_named": '{"op":"status_op","action":"set","target":"self","status":"poison","amount":1}',
    "resolve_status_once": '{"op":"status_op","action":"settle","target":"target","status":"fire","reduce":1,"log":"{target}的灼烧结算{amount}点并减少1层"}',
    #   * 玩家状态层数族 → status_op（Round 103 / 批次 DD 起，反馈 #177 合并）：
    #     无法选中 = status_op(status:"untargetable")，「无法出牌」用
    #     player_prop_change(property:"shovel_active")，无敌 = status_op(status:"invincible")。
    "player_status_layers": '{"op":"status_op","action":"add","status":"untargetable","target":"self","amount":1}'
                            '（无敌写 status:"invincible"；「无法出牌」另写 '
                            'player_prop_change(property:"shovel_active", value:true)）',
    "set_untargetable": '{"op":"status_op","action":"add","status":"untargetable","target":"self","amount":1}'
                        ' + player_prop_change(property:"shovel_active", value:true)',
    "untargetable_layers": '{"op":"status_op","action":"add","status":"untargetable","target":"self","amount":1}',
    "set_invincible": '{"op":"status_op","action":"add","status":"invincible","target":"self","amount":1}',
    #   * 摧毁装备族 → destroy_equipment(mode=..., filter=..., record_count=...)
    "destroy_self_equipment": '{"op":"equipment_op","mode":"destroy","pick":"self"}',
    "destroy_current_equipment": '{"op":"equipment_op","mode":"destroy","pick":"self"}',
    "destroy_all_destroyable_equipment": '{"op":"equipment_op","mode":"destroy","pick":"all","target":"both","filter":"destroyable","record_count":true}',
    "destroy_equipment_choice_or_first": '{"op":"equipment_op","mode":"destroy","pick":"choice","target":"enemy"}',
    #   * 卡牌属性写值族 → card_prop_change(mode=set|add|mul)
    "card_prop_set": '{"op":"card_prop_change","mode":"set","card":{"ref":"current_card"},"property":"fusion_level","value":0}',
    "card_prop_add": '{"op":"card_prop_change","mode":"add","card":{"ref":"current_card"},"property":"fusion_level","value":1}',
    "card_prop_mul": '{"op":"card_prop_change","mode":"mul","card":{"ref":"current_card"},"property":"fusion_level","value":2}',
    #   * 标签族 → add_tag / add_tag_to_zone 的 mode（remove/clear/toggle）
    "remove_tag": '{"op":"tag_op","action":"remove","card":{"ref":"current_card"},"tag":"exile"}',
    "clear_tags": '{"op":"tag_op","action":"clear","card":{"ref":"current_card"}}',
    "remove_tag_from_zone": '{"op":"tag_op","action":"remove","target":"enemy","zone":"hand","tag":"revealed"}',
    "toggle_tag_in_zone": '{"op":"tag_op","action":"toggle","target":"target","zone":"hand","tag":"revealed","log":"{count}张牌切换了{tag}"}',
    #   * 其它：提示 / 造牌 / 消耗 / 区域查看
    "reveal_deck_top": '{"op":"reveal","mode":"card_set","source":"deck","amount":1,"target":"enemy","viewer":"self"}',
    "reveal_tag_hand": '{"op":"reveal","mode":"hand","target":"enemy","viewer":"self","tag":"revealed","mark":true}',
    "put_card_to_deck": '{"op":"move_card","zone":"deck","card":{"ref":"selected_card"},"position":"top"}',
    "give_card_to_discard": '{"op":"create_card","card":"pack:card","zone":"discard","target":"self"}',
    "resource_spend": '{"op":"resource_op","resource":"e","mode":"spend","target":"self","amount":1,"log":"{target}消耗{amount}E"}',
    # Round 32 / 批次 AA（本批五族）：旧名一律带完整替代写法，写出来是
    # "已移除 + 请改用"的显式报错，不静默。
    #   * 生命族 → health_op(mode=heal|lose|set|swap|revive)
    "heal": '{"op":"health_op","mode":"heal","target":"self","amount":5}',
    "lose_health": '{"op":"health_op","mode":"lose","target":"self","amount":3}',
    "set_health": '{"op":"health_op","mode":"set","target":"self","amount":60}',
    "swap_health": '{"op":"health_op","mode":"swap","source":"self","target":"enemy"}',
    "on_fatal_set_health_exile": 'events.on_fatal 中用 health_op(mode:"revive") 和 move_card(zone:"exile")',
    "on_fatal_invincible_then_die": '用 player_prop_change 设置 bandage_active',
    #   * 资源族 → resource_op(resource=e|m, delta 正数获得 / 负数消耗)
    "gain_e": '{"op":"resource_op","resource":"e","delta":2,"target":"self"}',
    "gain_m": '{"op":"resource_op","resource":"m","delta":2,"target":"self"}',
    "spend_resource": '{"op":"resource_op","resource":"e","mode":"spend","amount":1,"target":"self","log":"{target}消耗{amount}E"}',
    "coffee_gain_e": "用 resource_op 变更能量，用 card_prop_change 调整沉重，用 player_var_change 记录使用次数",
    "aura_enemy_elixir_recovery": '{"op":"resource_op","mode":"aura_recovery","resource":"e","amount":1}',
    #   * 费用族 → modify_next_cost(delta 正数加费 / 负数减费)
    "increase_next_cost": '{"op":"card_prop_add_to_zone","target":"self","zone":"hand",'
                          '"property":"temp_heavy_value","amount":N,"require_selectable":false,'
                          '"silent":true}（modify_next_cost 也在 Round 43 删除）',
    "reduce_next_cost": '{"op":"card_prop_add_to_zone","target":"self","zone":"hand",'
                        '"property":"temp_swift_value","amount":N,"require_selectable":false,'
                        '"silent":true}（modify_next_cost 也在 Round 43 删除）',
    #   * 抽牌修正通过状态应用
    "equip_reduce_draw": '{"op":"status_op","action":"add","status":"sluggish","target":"enemy","amount":1}',
    #   * 控制流 → repeat(until=...) / for_each(bind:"selected_card") / 列表写值
    #     （Round 48 起 ``list_modify`` 也已删除，写法见下面对应的五条）
    "repeat_until": '{"op":"repeat","until":<停止条件>,"body":[...],"limit":64}',
    "for_each_selected_card": '{"op":"for_each","bind":"selected_card","body":[...]}',
    "list_set": '{"op":"player_var_change","mode":"set","name":"<变量名>","value":[...]}'
                '（Round 48 / 批次 AL：``player_var_change(mode:"set")`` 现在也写列表）',
    "list_append": '{"op":"player_var_change","mode":"set","name":"L","value":'
                   '{"op":"collection_op","mode":"concat",'
                   '"source":{"op":"player_var","name":"L","default":[]},"values":[<元素>]}}',
    "list_insert": '{"op":"player_var_change","mode":"set","name":"L","value":'
                   '{"op":"collection_op","mode":"concat","values":['
                   '{"op":"collection_op","mode":"slice","source":{"op":"player_var","name":"L","default":[]},'
                   '"offset":0,"count":<下标-1>},[<元素>],'
                   '{"op":"collection_op","mode":"slice","source":{"op":"player_var","name":"L","default":[]},'
                   '"offset":<下标-1>}]}}',
    "list_delete": '{"op":"player_var_change","mode":"set","name":"L","value":'
                   '{"op":"collection_op","mode":"concat","values":['
                   '{"op":"collection_op","mode":"slice","source":{"op":"player_var","name":"L","default":[]},'
                   '"offset":0,"count":<下标-1>},'
                   '{"op":"collection_op","mode":"slice","source":{"op":"player_var","name":"L","default":[]},'
                   '"offset":<下标>}]}}',
    "list_clear": '{"op":"player_var_change","mode":"set","name":"L","value":[]}',

    # Round 33 / 批次 AB（区域/复制/揭示/洗牌/快照族）：旧名一律带完整替代
    # 写法，写出来是"已移除 + 请改用"的显式报错，不静默。
    #   * 造牌族 → create_card
    "give_card_to_hand": '{"op":"create_card","card":"pack:card","zone":"hand"}',
    "give_card_to_deck": '{"op":"create_card","card":"pack:card","zone":"deck","position":"top"}',
    #   * 区域移动族
    "random_zone_card_to_hand": '{"op":"move_card","mode":"random","source_zone":"discard","zone":"hand","amount":1}',
    "move_cards_to_deck": '{"op":"move_card","mode":"batch","zone":"deck","cards":{"ref":"selected_cards"},"position":"top"}',
    "exile_this": '{"op":"move_card","zone":"exile","card":{"ref":"current_card"}}',
    "steal_enemy_card": 'request 点选对手手牌，再用 move_card(card:{"ref":"selected_card"}, zone:"hand", target:"self")',
    "swap_hands": '{"op":"move_card","mode":"swap_hands","source":"self","target":"enemy"}',
    #   * 复制现有实例和按定义造牌
    "copy_card_instance": '{"op":"copy_card","card":{"ref":"current_card"},"zone":"hand"}',
    "create_copies_to_deck_top": '{"op":"create_card","card":"vanilla:basic","zone":"deck","position":"top"}',
    #   * 揭示族 → reveal(mode=card_set|enemy_hand|hand)
    "reveal_card_set": '{"op":"reveal","mode":"card_set","source":"initial_deck","target":"target","viewer":"self"}',
    "reveal_enemy_hand": '{"op":"reveal","mode":"enemy_hand","target":"enemy"}',
    "reveal_hand_cards": '{"op":"reveal","mode":"hand","target":"target","viewer":"self","mark":true}',
    "reveal_hand": '{"op":"reveal","mode":"enemy_hand","target":"enemy"}',
    "garden_show_initial_deck": '{"op":"reveal","mode":"card_set","source":"initial_deck","target":"target","viewer":"self"}',
    #   * 洗牌族 → shuffle(zone=discard|hand)
    "shuffle_discard_into_deck": '{"op":"shuffle","zone":"discard"}',
    "shuffle_hand": '{"op":"shuffle","zone":"hand","target":"self"}',
    #   * 快照族 → snapshot / restore 的 mode
    "snapshot_card_props": '{"op":"snapshot","mode":"card_props","target":"self","zone":"hand","store":"card_prop_snapshot","property":"cost_e_override"}',
    "restore_card_props": '{"op":"snapshot","action":"load","mode":"card_props","target":"self",'
                          '"store":"card_prop_snapshot"}（Round 52 / 批次 AP：restore 并进 snapshot）',
    "restore_match_start_stats": '{"op":"snapshot","action":"load","mode":"match_start","target":"self"}',
    "restore_turn_start_stats": '{"op":"snapshot","action":"load","mode":"turn_start","target":"self"}',

    # Round 33 / 批次 AC + Round 35 收尾（装备/状态/标签/自动打出四族）：rd33 的
    # 迁移脚本死在半路（旧实现被删、数据只迁了一部分，还有 59 步被写成
    # ``{"op":"add"}`` 的坏形状），Round 35 把数据补齐到伞原子并在这里登记旧名。
    # 同样带完整替代写法，写出来是"已移除 + 请改用"的显式报错。
    #   * 装备族 → equipment_op
    "place_as_equip": '{"op":"move_card","zone":"equipment","target":"self","effect_target":"target"}',
    "add_equipment_to_zone": '{"op":"create_card","card":"pack:card","zone":"equipment","target":"target"}',
    "add_equipment_armor": '{"op":"equipment_op","mode":"armor","target":"self","amount":2}',
    "destroy_equipment": '{"op":"equipment_op","mode":"destroy","pick":"choice","target":"enemy"}（pick 选 choice/random/all/self；指定装备写 equipment，整场用 scope:"field"，可加 filter:"destroyable" 与 record_count:true）',
    "seal_equipment": '{"op":"equipment_op","mode":"seal","target":"target","amount":1}',
    "remove_equip_protection": '{"op":"equipment_op","mode":"unprotect","target":"target"}',
    "for_each_equipment": '{"op":"for_each","source":{"selector":"zone_cards","zone":"equipment",'
                          '"owner":"target","filter":{"require_selectable":false}},"as":"equipped_card","body":[...]}'
                          '（装备引用写 {"ref":"equipped_card"}）',
    #   * 状态族 → status_op(action=add|set|remove|clear|settle)
    "status_add_named": '{"op":"status_op","action":"add","status":"<状态id>","amount":1,"target":"self"}（设为 N 层写 action:"set"）',
    "status_remove_named": '{"op":"status_op","action":"remove","status":"<状态id>","amount":"all","target":"self"}',
    "clear_statuses": '{"op":"status_op","action":"clear","statuses":"all","target":"self"}（名单式清状态写 statuses:[...] 或 preset:buffs/debuffs）',
    "settle_status": '{"op":"status_op","action":"settle","status":"fire","reduce":1,"target":"target"}',
    #   * 标签族 → tag_op(action=add|remove|toggle|clear；带 zone/zones 即区域级)
    "add_tag": '{"op":"tag_op","action":"add","card":{"ref":"current_card"},"tag":"<标签>"}（减/清写 action:remove|clear）',
    "add_tag_to_zone": '{"op":"tag_op","action":"add","target":"enemy","zone":"hand","tag":"<标签>"}（切换写 action:"toggle"）',
    #   * 自动打出族 → auto_play(mode=card|zone_top|queue)
    #     （Round 50 / 批次 AN 起 ``queue_auto_play`` 也走 ``mode:"queue"``）
    "auto_play_card": '{"op":"auto_play","mode":"card","card":{"ref":"last_created_card"},"no_cost":false}',
    "auto_play_zone_top": '{"op":"auto_play","mode":"zone_top","actor":{"ref":"equipment_target"},"zone":"deck","cost":"free"}',
    "queue_auto_play": '{"op":"auto_play","mode":"queue","card":{"ref":"current_card"},"source":"snapshot",'
                       '"target":"target","each_turn":true,"cost":"normal","exile":true}'
                       '（Round 50 / 批次 AN：队列自动打出并进伞原子，参数一个不动）',
    #   * 装备属性写值族 → equipment_prop_change(mode=set|add)（Round 51 / 批次 AO）
    "equipment_prop_set": '{"op":"equipment_prop_change","mode":"set","property":"<属性>",'
                          '"equipment":{"ref":"current_equipment"},"value":<表达式>}',
    "equipment_prop_add": '{"op":"equipment_prop_change","mode":"add","property":"<属性>",'
                          '"equipment":{"ref":"current_equipment"},"value":<表达式>}',

    # Round 36 / 批次 AD-1（请求族四合一）：七个请求类 op 全部并进 ``request``，
    # ``type`` 选类别（target / card / confirm / zone / forced_target /
    # discount_copy / reorder_deck）。扁平写法的 ``type`` 是判别参数
    # （``_effect_params`` 会把它排除在客户端 payload 之外，所以选择窗口的
    # payload 与合并前逐字节一致）；原本就带 ``params`` 的步骤把 ``type`` 写在
    # 顶层、参数体留在 ``params`` 里。
    "request_target": '{"op":"request","type":"target","allowed":"any"}（allowed 选 any/not_self/self/enemy/friendly…；可加 alive_only:false）',
    "request_card": '{"op":"request","type":"card","params":{"choice_type":"choose_card_from_hand","target":"self","zone":"hand"}}（filter/zone/choice_type/multi/min_count… 原样放进 params；也可扁平写在同一层）',
    "request_confirm": '{"op":"request","type":"confirm","params":{"choice_type":"<自定义 key>","options":[…],"cancellable":false}}',
    "choose_from_zone": '{"op":"request","type":"zone","zone":"deck","target":"self"}（zone 选 deck/discard/exile）',
    "declare_forced_target": '{"op":"request","type":"forced_target","target":"self"}',
    "copy_choice_with_discount": 'request(type:"card") + copy_card(card:{"ref":"selected_card"})，再修改副本费用',
    "request_reorder_deck": '{"op":"request","type":"reorder_deck","target":"enemy","message":"调整对手牌堆顺序"}',

    "delayed_effect": '{"op":"schedule","event":"target_turn_start","target":"target","body":[…]}',
    "timed_effect": '{"op":"schedule","event":"target_turn_start","target":"target","body":[…]}',
    "delayed_blind_next_turn": 'schedule(event:"target_turn_start_after_status_clear", body:[status_op, shuffle])',
    "delayed_reveal_hand_next_turn": 'schedule(event:"target_turn_start", body:[reveal])',

    # Round 37 / 批次 AD-2（监听族四合一 + 广播族二合一）：``on_event`` 的
    # ``trigger`` 选监听时点（Round 42 / 批次 AF 起底下的 ``emit_event`` 也删除了，
    # 广播写法统一成 ``log``；见上面的 REMOVED 条目）。四条 on_event
    # 分支的实现体逐字沿用旧原子（同一张 ``PLAY_LISTENERS_KEY`` 监听表、同一套
    # ``_once_per_play`` 卡内标记），时点语义不变。
    "once_per_play": '{"op":"on_event","trigger":"this_play","name":"<标识>","body":[…]}（本次出牌内结算一次；同名的 on_event(trigger:"this_play") 共享同一个标记）',
    "register_play_listener": '{"op":"on_event","trigger":"play","target":"target","duration":"turn","scope":"owner_turn","exclude_card_ids":[…],"body":[…]}（拥有者本回合每次出牌后触发；body 里可读 listener_target_id）',
    "after_all": '{"op":"on_event","trigger":"after_all","body":[…]}（也可写成 {"op":"on_event","after":true,"body":[…]}）',
    "magic_relic_trigger": '请在 on_equipment_trigger 的 steps 中声明 resource_op(mode:"transfer")',
    "broadcast_event": '{"op":"log","message":"广播事件：<事件名>"}（emit_event 已删除：事件总线没有订阅方，'
                       '这一步本来就只是播报；要静默写 log:false）',
    "trigger_manual": '（占位步骤原本就没有实现体 = 什么都不做；Round 42 起 emit_event 删除，'
                      '如需保留"什么都不做"的一步，写 {"op":"log","message":"","silent":true} 或不写这一步）',

    # Round 38 / 批次 AD-3（回合控制族三合一）：``mode`` 选分支
    # （end / skip / extra），三个分支的实现体逐字沿用旧原子。
    # ``mode:"end"`` 只给**出牌者**挂标记（旧实现同样忽略 target），真正结束
    # 回合的判定仍在 ``_play_card`` 把本牌整套效果结算完之后——"本牌结算完再
    # 结束"的时点不变；``mode:"skip"`` 沿用 ``skip_turn`` 的层数与状态免疫
    # 判定；``mode:"extra"`` 给目标挂额外回合（卡数据至今 0 步，登记为可用名）。
    "force_end_turn": '{"op":"turn_control","mode":"end"}（本牌结算完之后结束出牌者的回合；旧写法里的 log:false 原样保留，target 一向被忽略）',
    "skip_turn": '{"op":"turn_control","mode":"skip","target":"enemy","amount":1}（目标 +N 层眩晕；target 默认 enemy，走状态免疫判定）',
    "extra_turn": '{"op":"turn_control","mode":"extra","target":"self"}（目标获得一个额外回合；target 默认 self）',

    # Round 45 / 批次 AI（回合控制族第四个分支）：``honey_control`` 并进
    # ``turn_control(mode:"forced_action")``——目标下回合被自动控制。参数面
    # 逐个逐字保留：``target``（默认 choice_target）/ ``duration``（至少 1）、
    # ``forced_target``、``attack_only`` / ``attacks_only``、
    # ``end_turn_when_stuck``、``damage_multiplier``、``log``。
    # 官方包三处（garden:honey / garden:beeswax / sewers:cheese）的迁移见
    # 卡数据；sewers:cheese 的写法示例：
    "honey_control": '{"op":"turn_control","mode":"forced_action","target":"target","duration":1,'
                     '"forced_target":"source","attack_only":true,"end_turn_when_stuck":true,'
                     '"log":"{source}…使{target}下回合自动攻击{source}"}'
                     '（原 hive/honey 语义一行不改：目标引用默认 choice_target、'
                     'attack_only:false 放开牌型、end_turn_when_stuck:false 卡住不自动结束回合、'
                     'damage_multiplier 叠加自动行动期间的伤害倍率；'
                     '旧的 log:false 与旧实现一样回落到默认文案）',

    # Round 46 / batch AJ（"缺啥补啥"）：通用选择器 ``zone_card`` 落地后，
    # "按属性取极值的区域选牌"不再需要卡专用原子。
    "grant_temp_swift_highest_e": (
        '[{"op":"card_prop_change","mode":"add","property":"temp_swift_value","value":3,'
        '"card":{"selector":"zone_card","zone":"hand","owner":"self",'
        '"filter":{"require_selectable":true},'
        '"pick":{"by":"cost_e","mode":"max","tie":"first"},'
        '"as":"temp_swift_card"},'
        '"log":"{target}的一张手牌获得暂时迅捷:{amount}"},'
        '{"op":"tag_op","action":"add","tag":"temp_swift",'
        '"card":{"ref":"temp_swift_card"},"silent":true}]'
        '（原 ``target``/``amount`` 原样填进 ``owner``/``amount``；'
        '``require_selectable`` 就是旧实现的 ``_card_selectable_by_action`` 池，'
        '``pick.by cost_e`` + ``mode max`` + ``tie first`` 就是"取 E 最大、平手取第一张"，'
        '``temp_swift_value`` 的写入口自带 instance_flags.add(临时迅捷) + '
        'disabled_flags.discard(临时迅捷)（``tag_op`` 那一步是把同一件事写明），'
        '``log`` 由 ``card_prop_change`` 渲染 ``{target}``/``{amount}``；'
        '挑不到牌时两条写法都不播报）'
    ),

    # Round 47 / 批次 AK（响应窗口）：伤害管线里的两条"管线钩子"原子变成
    # ``on_event`` 的 ``response`` 分支（数据声明吸收 / 反弹，引擎管线不变）。
    # Round 52 / 批次 AP（快照族）：``restore`` 并进 ``snapshot(action:"load")``
    # ——同一张表里 action 分存/取，三段 load 实现（card_props / match_start /
    # turn_start）逐字保留；卡数据 3 处已迁移（ankh / quantum ×2）。
    "restore": (
        '{"op":"snapshot","action":"load","mode":"card_props"|"match_start"|"turn_start",…}'
        '（旧 ``restore`` 的 mode 与参数原样搬过去；``action`` 缺省时按 mode 推断，'
        '所以老数据的参数面一个字没变。旧名 restore_card_props / '
        'restore_match_start_stats / restore_turn_start_stats 的替代写法在 '
        'RENAMED_ATOMIC_OPS 里同步改指这条）'
    ),
    "absorb_attack_damage": (
        '{"op":"on_event","response":"absorb","scope":"responded_card","target":"self",'
        '"once":true,"log":"{source}的铜棒将吸收本次攻击牌伤害","body":[…原 body 步骤原样抄进…]}'
        '（登记项仍由 ``deal_attack_damage`` 里的 ``_consume_absorb_attack_damage`` '
        '在**伤害落地前**消费，``body`` 里的 ``{"op":"var","name":"absorbed_damage"}`` / '
        '``absorb_attacker`` 取值不变；``scope`` 的 ``any``/``any_attack``/``all_attacks`` '
        '与 ``duration``/``condition`` 参数照旧）'
    ),
    "magic_salt_reflect": (
        '{"op":"on_event","response":"reflect","damage_kind":"attack","damage_type":"physical",'
        '"ratio":0.5,"cost_m":1,"title":"魔法盐",'
        '"message":"是否支付{cost_m}M，对{attacker}反弹{reflect}D？","ok_text":"支付并反伤",'
        '"cancel_text":"不触发","source_text":"魔法盐反伤",'
        '"log":"{owner}消耗{cost_m}M，魔法盐对{attacker}反弹{amount}D"}'
        '（``damage_kind``/``damage_type`` 留空 = 不限制，写了就按"空值或等于该值"放行，'
        '与旧实现一致；窗口的 ``choice_type`` 仍是 ``magic_salt_reflect``——那是客户端 '
        '``showMagicSaltReflectResponseUI`` 的既有契约；确认后的扣费与反弹伤害仍在 '
        '``resolve_choice`` 里跑同一条直伤管线）'
    ),
    # Round 53 / 批次 AQ（拆装族）：``remove_specific_card`` 的两半各有归属——
    # 装备分支本来就是"摧毁点选的那件装备"，直接走 ``equipment_op``；
    # 手牌/牌堆/弃牌堆/放逐的"真删除"补成 ``move_card(mode:"remove")``。
    "remove_specific_card": (
        '装备区 → {"op":"equipment_op","mode":"destroy","pick":"choice","target":"target",'
        '"require_selection":true}（唯一在用卡 vanilla:sewage 的写法；'
        '``require_selection:true`` 关掉"没选就拆第一件"的回落，与旧写法解析不到就什么都不做一致）；'
        '手牌/牌堆/弃牌堆/放逐 → {"op":"move_card","mode":"remove","card":{"ref":"selected_card"}}'
    ),

    # Round 49 / 批次 AM（集合来源 + 取值表达式补完）：两条"逐张处理整片区域"
    # 的原子下沉成 ``for_each(zone_cards)`` + 通用取值表达式的组合。
    "add_charge_to_hand": (
        '{"op":"for_each","as":"charge_hand_card",'
        '"source":{"selector":"zone_cards","zone":"hand","owner":"self",'
        '"filter":{"require_selectable":false}},'
        '"body":[{"op":"card_prop_change","mode":"add","property":"charge_value",'
        '"value":{"op":"div","values":[{"op":"var","name":"absorbed_damage"},'
        '{"op":"collection_op","mode":"count","source":<同一只手牌>}],"round":"ceil"},'
        '"card":{"ref":"charge_hand_card"},"log":false,'
        '"run_if":{"op":"compare","a":<同一个 value>,"operator":">","b":0}}]},'
        '{"op":"log","target":"self","total":{"op":"var","name":"absorbed_damage"},'
        '"amount":<同一个 amount>,'
        '"message":"{target}的铜棒吸收了{total}点伤害，使每张手牌获得{amount}层电荷"}'
        '（``require_selectable:false`` 对齐旧实现"整只手牌都算"；'
        '``div`` 的 ``round:"ceil"`` 是 Round 49 补的向上取整；'
        '``run_if`` 挡住 amount=0 —— 旧实现在 0 层时什么都不写，'
        '而 ``card_prop_change`` 写 0 会把 charge 标签标成禁用；'
        '``exact``/``fixed`` 两个历史 mode 分别换成 ``round:"floor"`` 与直接写 ``amount``。'
        '替代旧名 ``ocean_add_charge_to_hand`` 同此写法）'
    ),
    "set_card_prop_random": (
        '{"op":"for_each","as":"quantum_card",'
        '"source":{"selector":"zone_cards","zone":"hand","owner":{"op":"equipment_target"},'
        '"filter":{"require_selectable":false,"max_base_cost_e":3}},'
        '"body":[{"op":"card_prop_change","mode":"set","property":"cost_e_override",'
        '"value":{"op":"random","min":1,"max":3},"card":{"ref":"quantum_card"},"log":false}]}'
        '（区域范围用 ``filter.max_base_cost_e`` —— 与旧 ``max_base`` 是同一段实现；'
        '``require_selectable:false`` 对齐旧实现"不筛可选中性"；'
        '每张牌各掷一次：``random`` 取值表达式在每次迭代求值，随机数消耗顺序不变）'
    ),

    # Round 48 / 批次 AL（列表）：``list_modify`` 删除——列表写值 =
    # ``player_var_change(mode:"set")``（Round 48 起也写列表，逐项
    # ``_serializable_list_item``）+ ``collection_op`` 的五个等价写法。
    "list_modify": (
        'append → {"op":"player_var_change","mode":"set","name":"L","value":'
        '{"op":"collection_op","mode":"concat","source":{"op":"player_var","name":"L","default":[]},'
        '"values":[<元素>]}}；set → 同上，value 直接写整张列表；'
        'clear → value:[]；insert/delete → 用 collection_op 的 slice 前后两段包住新元素/跳过一项'
        '（完整 JSON 见 ``RENAMED_ATOMIC_OPS`` 的 list_insert / list_delete 两条）'
        '（非列表旧值按单元素处理、逐项 ``_serializable_list_item`` 归一都与旧实现一致；'
        '唯一差别是旧实现就地 append 同一个列表对象、新写法替换成新列表——'
        '映射表里没有第二处别名引用，``bio:job_application`` 的 6 例定向对拍 0 差异）'
    ),

    # Round 38 / 批次 AD-3（行为过滤族四合一）→ Round 42 / 批次 AF：``action_filter``
    # 本身也删除，四个 mode 改写成既有原子（玩家属性 + 取值表达式 + log）：
    "block_own_actions": '{"op":"player_prop_change","mode":"set","property":"shovel_active","value":1,"target":"self"}'
                         '（出牌者本回合无法使用卡牌；官方包 ocean:bubble_bomb 就是这么写的；旧别名 block_action 同此写法）',
    "block_action": '{"op":"player_prop_change","mode":"set","property":"shovel_active","value":1,"target":"self"}'
                    '（block_own_actions 的别名，一起退役）',
    "block_card_type": '{"op":"player_prop_change","mode":"set","property":"attack_blocked","target":"enemy",'
                       '"value":{"op":"max","a":{"op":"player_property","property":"attack_blocked","target":"enemy"},"b":1}}'
                       '（thorn = attack_blocked、bloom = skill_blocked 但该字段零读取方；'
                       '官方包 sewers:poo / ocean:jelly 用 status_op(action:"add") 写同一字段）',
    "force_card_type": '{"op":"player_prop_change","mode":"set","property":"attack_only","target":"enemy",'
                       '"value":{"op":"max","a":{"op":"player_property","property":"attack_only","target":"enemy"},"b":1}}'
                       '（thorn = attack_only；其它牌型旧实现只播报）',
    "nullify_current_card": '{"op":"log","message":"<目标>的<牌型>牌将失效"}（negate_next 全仓库零读取方，'
                            '旧实现也只有"写标记 + 播报"）',

    # Round 40 / 批次 AE-2~4（三个卡专用原子下沉成通用能力/数据）：
    "assembler_effect": (
        '见 factory:assembler 的数据，用 request 选牌，'
        '用 {"op":"move_card","zone":"exile","card":{"ref":"selected_card"},"log":false} 放逐。'
        '抽取的奖励用 create_card、status_op 和 log 结算。'
    ),
    # 通过被响应牌的变量筛选包级伤害钩子。
    "mark_original_card": (
        '{"op":"card_var_change","card":{"ref":"original_card"},'
        '"name":"_bio_indictment_target_id","mode":"set","value":{"op":"source_player"}}'
        '{"op":"log","message":"{source}的起诉书将所响应攻击牌的伤害转化为护盾"}'
    ),
    #   * AE-4：``discard_hand_by_paid_e``（风）—— 通用能力先在引擎落地
    #     （``move_card(mode:"batch")`` 支持 ``source_zone`` + ``filter`` +
    #     ``target`` 集合 + ``count_as_active_discard``），原子随之删除。
    "discard_hand_by_paid_e": (
        '{"op":"move_card","mode":"batch","target":"all_players","source_zone":"hand",'
        '"zone":"discard","count_as_active_discard":true,"log":"风吹走了{count}张牌",'
        '"filter":{"require_selectable":false,"exclude_error":true,'
        '"max_cost_e":{"op":"add","values":[{"op":"card_prop","card":{"ref":"current_card"},"prop":"paid_e"},1]}}}'
    ),
}

# Round 22：别名收敛——同一概念的旧名已删除（不再登记、也没有运行时别名），
# 卡数据/工具再写这些名字会在校验层与运行时拿到显式报错，映射值是应该改用的
# 规范名。与 ``REMOVED_ATOMIC_OPS`` 的区别：那些名字已经没有等价实现，这边的
# 旧名只是改了称呼，规范名照常可用。
RENAMED_ATOMIC_OPS = {
    "damage": "deal_damage",
    "defer_death_checks": "defer_game_over",
    # Round 41 / 批次 AE-5：齿轮的"标记"半边下沉成数据（``player_var_change`` 写
    # ``cogwheel_active`` / ``cogwheel_exclude_instance_id``），留在引擎里的收牌
    # 例程改名 ``cogwheel_return``——旧名写出来拿到"已改名 + 规范名"。
    "cogwheel_mark": "cogwheel_return",
    # Round 24：apply_poison / apply_toxic / gain_armor 的"规范名"本身也在
    # C 类合并里注销了，所以它们从本表移到 REMOVED_ATOMIC_OPS（带完整替代写法）。
    # Round 50 / 批次 AN：``queue_auto_play`` 自己并进 ``auto_play(mode:"queue")``，
    # 所以三条"声明旧称"改指伞写法。
    "auto_play_queue_add": '{"op":"auto_play","mode":"queue",…}',
    "queue_auto_play_card": '{"op":"auto_play","mode":"queue",…}',
    # Round 35：``auto_play_card`` / ``auto_play_zone_top`` 并进 ``auto_play``
    # （mode 选 card/zone_top），所以它们的"声明旧称"也指到伞原子。
    "kitty_auto_play": "auto_play",
    # Round 31 / 批次 Z：``for_each_target`` 这条薄转发已删除，两个旧名直接
    # 指到循环族规范名 ``for_each``（``source:"wide_strike_targets"`` +
    # ``bind:"target"`` 就是原来的预设）。
    "ocean_for_each_selectable_target": "for_each",
    "for_each_selectable_target": "for_each",
    "for_each_target": "for_each",
    # Round 33 / 批次 AB：``garden_show_initial_deck`` 从本表移到
    # REMOVED_ATOMIC_OPS（``reveal_card_set`` 本身并进 ``reveal`` 伞了）。
    "set_card_var": "card_var_change",
    # Round 29 / 批次 X：player_prop_set / player_prop_add 合并成
    # player_prop_change(mode=...)，它们的"声明旧称"也一并指到规范名。
    "player_property_set": "player_prop_change",
    "player_property_add": "player_prop_change",
    # Round 25：登记残留里"只是换了称呼"的 5 个——规范名照常可用，旧名给
    # "已改名 + 规范名"的显式报错（其余旧名进 REMOVED_ATOMIC_OPS）。
    "ocean_add_charge_to_hand": '见 ``REMOVED_ATOMIC_OPS["add_charge_to_hand"]``'
                               '（Round 49 / 批次 AM 起该原子也删除了）',
    "ocean_mark_auto_play": '{"op":"auto_play","mode":"queue",…}',
    "void_kitty_auto_play": "auto_play",
    # Round 32 / 批次 AA：纯改名（参数面不变）——``if`` 就是"不写 else 的
    # ``if_else``"，``for_each_list`` 的 ``list``/``name`` 参数本来就在
    # ``for_each`` 的统一来源词表里，``draw_cards`` 的默认值与 ``draw`` 相同
    # （要"播报请求值"就显式写 ``log_amount:"requested"``）。
    "if": "if_else",
    "for_each_list": "for_each",
    "draw_cards": "draw",
}


def retired_step_message(op: str) -> str | None:
    if replacement := RENAMED_ATOMIC_OPS.get(op):
        return f"已改名: {op}，请改用 {replacement}"
    if op in REMOVED_ATOMIC_OPS:
        replacement = REMOVED_ATOMIC_OPS[op]
        hint = f"，请改用 {replacement}" if replacement else "，该 op 没有等价替代"
        return f"已移除: {op}{hint}"
    return None

# Combine curated core ops with the declared engine atoms.
# Round 22: 别名收敛删掉的旧名即使还有 ``_atomic_*`` 实现（如 apply_toxic）
# 也不再对外登记，写出来会拿到 RENAMED_ATOMIC_OPS 的显式报错。
# Round 29: ``REMOVED_ATOMIC_OPS`` 里的名字同样从契约里扣掉——批次 X 给
# ``var_set`` / ``move_to_hand`` / ``player_prop_*`` / ``card_var_*`` 留了同名
# 兼容垫片（老测试与引擎内部直呼私有方法），但它们**不再是对外 op**，
# 卡数据写旧名一律拿到"已移除 + 替代写法"的显式报错。
VALID_LOGIC_OPS = (
    (_CORE_LOGIC_OPS | ENGINE_ATOM_OPS)
    - set(RENAMED_ATOMIC_OPS)
    - set(REMOVED_ATOMIC_OPS)
)

# 内部处理器：退役名字里仍留着 ``_atomic_*`` 实现的（判据是真实分派代码，
# 不写死名单——新增/删除实现会自动改变这张表），加上运行时自己发起的
# ``deck_catalog_pick_resume``（``mod_runtime_v2`` 的挂起式牌堆挑选在恢复时
# 自己发出这一步，手写它没有意义）。
INTERNAL_HANDLERS = frozenset(
    (
        set(ENGINE_ATOM_OPS)
        & (set(REMOVED_ATOMIC_OPS) | set(RENAMED_ATOMIC_OPS))
    )
    | {"deck_catalog_pick_resume"}
)

# 公开原子包括引擎步骤与运行时原生步骤。
PUBLIC_ATOMS = frozenset((ENGINE_ATOM_OPS | RUNTIME_STEP_OPS) - INTERNAL_HANDLERS)

VALID_STEP_OPS = (PUBLIC_ATOMS | INTERNAL_HANDLERS | DUAL_STEP_AND_EXPRESSION_OPS) & VALID_LOGIC_OPS

AUTHOR_SCHEMA = {
    "stepOps": sorted(VALID_STEP_OPS),
    "conditionOps": sorted(CONDITION_OPS),
    "stepBodyFields": list(STEP_BODY_FIELDS),
    "stepBodiesWhenList": list(STEP_BODY_WHEN_LIST),
    "retiredStepBodyFields": RETIRED_STEP_BODY_FIELDS,
    "forEachFields": sorted(FOR_EACH_FIELDS),
    "forEachBindings": list(FOR_EACH_BINDINGS),
    "turnControlModes": list(TURN_CONTROL_MODES),
    "turnExclusionSelectors": list(TURN_EXCLUSION_SELECTORS),
    "turnExclusionFields": sorted(TURN_EXCLUSION_FIELDS),
    "statusActions": list(STATUS_ACTIONS),
    "statusMergeStacks": STATUS_MERGE_STACKS,
    "statusOpRetiredFields": sorted(STATUS_OP_RETIRED_FIELDS),
    "tagOpActions": {scope: list(actions) for scope, actions in TAG_OP_ACTIONS.items()},
    "tagOpRetiredFields": TAG_OP_RETIRED_FIELDS,
    "cardZones": list(CARD_ZONES),
    "cardFilterFields": sorted(CARD_QUERY_FILTERS),
    "cardPoolFields": sorted(CARD_POOL_FIELDS),
    "cardTypes": list(CARD_TYPES),
    "firstDraftOfferField": FIRST_DRAFT_OFFER,
    "pileZones": list(PILE_ZONES),
    "pilePositions": list(PILE_POSITIONS),
    "moveCardFields": {mode: sorted(fields) for mode, fields in MOVE_CARD_FIELDS.items()},
    "moveCardZones": {mode: list(zones) for mode, zones in MOVE_CARD_ZONES.items()},
    "moveCardDestinationFields": MOVE_CARD_DESTINATION_FIELDS,
    "handOverflow": list(HAND_OVERFLOW),
    "autoPlayModes": list(AUTO_PLAY_MODES),
    "autoPlayCardOnlyFields": sorted(AUTO_PLAY_CARD_ONLY_FIELDS),
    "autoPlaySourceZones": list(AUTO_PLAY_SOURCE_ZONES),
    "autoPlayCostProperties": sorted(AUTO_PLAY_COST_PROPERTIES),
    "valueStepFields": {op: sorted(fields) for op, fields in VALUE_STEP_FIELDS.items()},
    "valueStepModes": {op: list(modes) for op, modes in VALUE_STEP_MODES.items()},
    "resourceAmountFields": RESOURCE_AMOUNT_FIELDS,
    "resourceTransferFields": sorted(RESOURCE_TRANSFER_FIELDS),
    "snapshotActions": list(SNAPSHOT_ACTIONS),
    "drawLogAmounts": list(DRAW_LOG_AMOUNTS),
    "cardDuplicatePolicies": list(CREATE_CARD_DUPLICATE_POLICIES),
    "equipmentTurnStartEvent": EQUIPMENT_TURN_START_EVENT,
    "equipmentTurnStartChoiceEvent": EQUIPMENT_TURN_START_CHOICE_EVENT,
    "turnStartHandPicker": TURN_START_HAND_PICKER,
    "turnStartChoiceControls": list(TURN_START_CHOICE_CONTROLS),
    "equipmentTurnStartTimings": list(EQUIPMENT_TURN_START_TIMINGS),
    "retiredEquipmentTurnStartEvents": sorted(RETIRED_EQUIPMENT_TURN_START_EVENTS),
    "equipmentAttackDamage": {
        "event": EQUIPMENT_ATTACK_DAMAGE_EVENT,
        "combineCopies": EQUIPMENT_COMBINE_COPIES,
    },
    "equipmentCardSettledEvent": EQUIPMENT_CARD_SETTLED_EVENT,
    "equipmentCardUsedEvent": EQUIPMENT_CARD_USED_EVENT,
    "equipmentHealthLossEvent": EQUIPMENT_HEALTH_LOSS_EVENT,
    "damageTakenEvent": DAMAGE_TAKEN_EVENT,
    "damageTakenStages": {zone: list(stages) for zone, stages in DAMAGE_TAKEN_STAGES.items()},
    "damageTakenEquipmentScopes": list(DAMAGE_TAKEN_EQUIPMENT_SCOPES),
    "damagePreEvent": DAMAGE_PRE_EVENT,
    "gainPreEvent": GAIN_PRE_EVENT,
    "gainPreResources": list(GAIN_PRE_RESOURCES),
    "gainPreEventFields": {registry: list(fields) for registry, fields in GAIN_PRE_EVENT_FIELDS.items()},
    "openingEventPhases": list(OPENING_EVENT_PHASES),
    "synchronousOpeningPhases": list(SYNCHRONOUS_OPENING_PHASES),
    "openingEventFields": list(OPENING_EVENT_FIELDS),
    "openingPaymentBonusFields": list(OPENING_PAYMENT_BONUS_FIELDS),
    "openingPaymentResources": list(OPENING_PAYMENT_RESOURCES),
    "playerVarResets": list(PLAYER_VAR_RESETS),
    "damageCardZones": list(DAMAGE_CARD_ZONES),
    "damagePreStages": list(DAMAGE_PRE_STAGES),
    "damagePreEventFields": {registry: list(fields) for registry, fields in DAMAGE_PRE_EVENT_FIELDS.items()},
    "promptStepOps": list(PROMPT_STEP_OPS),
    "equipmentCardExiledEvent": EQUIPMENT_CARD_EXILED_EVENT,
    "exileReasons": list(EXILE_REASONS),
    "equipmentEventLimit": {
        "events": list(EQUIPMENT_LIMIT_EVENTS),
        "scopes": list(EVENT_LIMIT_SCOPES),
        "resets": list(EVENT_LIMIT_RESETS),
        "modes": list(EVENT_LIMIT_MODES),
    },
    "responseRequiresLethal": RESPONSE_REQUIRES_LETHAL,
    "responseAutomatic": RESPONSE_AUTOMATIC,
    "tagTurnStartAutoPlay": TAG_TURN_START_AUTO_PLAY,
    "equipmentOpModes": list(EQUIPMENT_OP_MODES),
    "equipmentDisposalPicks": list(EQUIPMENT_DISPOSAL_PICKS),
    "equipmentDestroyScopes": list(EQUIPMENT_DESTROY_SCOPES),
    "equipmentDestroyFilters": list(EQUIPMENT_DESTROY_FILTERS),
    "equipmentOpRetiredFields": EQUIPMENT_OP_RETIRED_FIELDS,
    "whileEquippedFields": WHILE_EQUIPPED_FIELDS,
    "equipmentStatusArmorFields": sorted(EQUIPMENT_STATUS_ARMOR_FIELDS),
    "equipmentDrawDamageFields": sorted(EQUIPMENT_DRAW_DAMAGE_FIELDS),
    "damageTypes": list(DAMAGE_TYPES),
}

ATOM_LAYERS = (
    ("公开原子（卡数据可写的步骤 op）", PUBLIC_ATOMS),
    ("内部处理器（保留实现，数据写不出来）", INTERNAL_HANDLERS),
)


# --- Round 33 recovery（Round 35 收尾后已删除）------------------------------
# 批次 AB/AC 的代理死在半路时，这里临时把 30 个旧名重新登记回契约，好让
# "实现已被删、数据还在用"的中间态不炸。Round 35 已经把卡数据全部迁到伞原子
# （.codex-tmp/round35/rd35_migrate.py），因此这张临时表删除：
#   * 真删的 15 个名字在 REMOVED_ATOMIC_OPS 里给出"已移除 + 替代写法"；
#   * 处理器保留给 tests / formal_logic_runtime 直呼的 13 个名字同样进
#     REMOVED_ATOMIC_OPS——``VALID_LOGIC_OPS`` 会把它们减掉，所以**不再是对外
#     op**；``_atomic_*`` 处理器只是私有实现（这是 Round 29 起"私有处理器 ≠
#     公开 op"的既有约定，见上面 ``VALID_LOGIC_OPS`` 之前的注释）。
#     代价是 ``tools/mod_atom_report.py`` 的"未登记原子"会数到这些名字——
#     报告里已经按"退役但保留处理器"单列。
#   * ``queue_auto_play`` 曾因"官方包 ocean:magic_pearl 的步骤形状被
#     tests/test_allcards_balance_14.py 断言"而保持可用；Round 50 / 批次 AN
#     把三处卡数据（pearl / magic_pearl / sapphire）迁到 ``auto_play(mode:"queue")``
#     并同步改了那两处测试断言，实现体因此删除（旧名进 RENAMED_ATOMIC_OPS）。

# ---------------------------------------------------------------------------
# Round 56 / 批次 AT：**模组级事件钩子（``event_hooks`` 注册表）**的诚实白名单
# ---------------------------------------------------------------------------
# 这张表只给包级 ``event_hooks``（``{hook, priority, steps}``）当白名单用；
# 卡数据的 ``events`` 键是另一套（``on_play`` / ``on_damage_taken`` / … 由
# ``_run_card_event`` / ``_trigger_v2_status_events_for_player`` 派发，名字自由）。
#
# 以前这里列了 38 个名字，其中 19 个**引擎从来没触发过**（写出来静默无效果）：
#   on_match_start / on_game_start / on_draft_start / on_opening_event /
#   on_card_enter_hand / on_card_play / on_card_resolve / on_card_discarded /
#   on_card_exiled / on_equipment_equipped / on_damage / on_heal /
#   on_resource_changed / on_tag_added / on_tag_removed /
#   on_response_window / on_choice_window / status_added / equipment_destroyed
# 它们已从白名单移除；`tools/mod_atom_report.py --check` 现在会**核对每一个
# 登记名在引擎源码里真的被触发**，防止再漂移。要加回来：先在触发点调
# ``_run_v2_event_hooks('<名字>', …)``，再登记到这张表。
#
# Round 67 / 批次 BE 补的两件事：
#   * 判定升级成 **AST 真派发**：以前只在源码里"出现"就算触发，于是
#     ``on_equipment_trigger`` 之类**卡级**事件名被误判成可用（写进 event_hooks
#     其实静默无效）。现在只认 ``_run_v2_event_hooks('X')`` /
#     ``_run_v2_play_hook('X')`` 的实参、循环里的名字元组、以及同义组。
#   * 卡数据的 ``events`` 与包级 ``event_hooks`` 是**两套名字空间**：卡级
#     ``events`` 支持 ``equipment_trigger`` / ``resource_spent`` /
#     ``player_stat_changed`` / ``equipment_destroyed`` 等（一直有效）；
#     包级钩子请只写这张表里的名字。
VALID_EVENT_HOOKS = {
    # ---- 已在引擎里触发（`_run_v2_event_hooks` / `_run_v2_play_hook` / 伤害管线）----
    "before_play_card",
    "after_play_card",
    "before_damage",
    "modify_damage",
    DAMAGE_PRE_EVENT,
    "after_damage",
    "turn_start",
    "turn_end",
    "before_draw",
    "after_draw",
    # ---- Round 56 / 批次 AT 新接线的两个 ----
    "on_status_added",
    "on_status_removed",
    # ---- Round 57 / 批次 AU：同义钩子名（与上面某个钩子共用同一批监听器）----
    "on_card_play",      # = after_play_card
    "on_damage",         # = after_damage
    "status_added",      # = on_status_added
    # ---- Round 58 / 批次 AV 新接线的 ----
    "on_heal",           # health_op(mode:"heal") 实际回复量 > 0 时
    # ---- Round 59 / 批次 AW 新接线的 ----
    "on_tag_added",      # tag_op 真正加上新标签时
    "on_tag_removed",    # tag_op 真正移除已有标签时
    # ---- Round 61 / 批次 AY 新接线的 ----
    "on_card_discarded",  # _discard_card（所有弃牌的汇聚点）
    # ---- Round 62 / 批次 AZ 新接线的 ----
    "on_card_exiled",     # _put_card_in_exile（所有放逐的汇聚点）
    # ---- Round 63 / 批次 BA 新接线的 ----
    "on_card_enter_hand",  # _handle_card_enter_hand（所有进手牌的汇聚点）
    # ---- Round 64 / 批次 BB 新接线的 ----
    "on_resource_changed",  # resource_op 的 E/M 实际变化（获得/消耗/花光）
    # ---- Round 65 / 批次 BC 新接线的 ----
    "on_equipment_equipped",  # Registering an equipment instance.
    # ---- Round 66 / 批次 BD（开局流程）新接线的 ----
    "on_draft_start",       # start_draft_for_player：某位玩家抽选真正开始
    "on_opening_event",     # _apply_opening_event：内置与 v2 开局事件的唯一汇聚点
    "on_game_start",        # 三个引擎的 start_game 收尾（开局流程全部就位后）
    "on_match_start",       # = on_game_start（同义组，见 game_engine._v2_hooks_for）
    # ---- Round 67 / 批次 BE：卡级事件镜像 + 同义组补齐 ----
    "on_resource_spent",       # = 卡级 resource_spent（_spend_resource 实际花掉 > 0）
    "on_player_stat_changed",  # = 卡级 player_stat_changed（属性真实变化时）
    "on_equipment_trigger",    # = 卡级 equipment_triggered（装备真正触发时）
    "on_equipment_destroy",    # = 卡级 equipment_destroyed（装备真正被摧毁时）
    "on_damage_taken",         # = after_damage（同义组）
    "on_damage_dealt",         # = after_damage（同义组）
    "on_turn_start",           # = turn_start（同义组）
    "on_turn_end",             # = turn_end（同义组）
    # ---- Round 68 / 批次 BF：两个"窗口建立前"的钩子（原 19 个名字的最后两个）----
    "on_choice_window",        # 选择窗口建立前（出牌选目标 / 重排牌堆 / 预知 / v2 响应…）
    "on_response_window",      # 响应窗口建立前（_check_card_response_after_choice）
}

VALID_PATCH_OPS = {
    "add_tag",
    "remove_tag",
    "append_event_steps",
    "prepend_event_steps",
    "add_ui_style_token",
    "modify_numeric_field",
    "add_description_line",
}

RESERVED_NAMESPACES = {"gtn", "core", "system"}

NAMESPACE_RE = re.compile(r"^[a-z0-9_]+$")
PATH_RE = re.compile(r"^[a-z0-9_]+(?:/[a-z0-9_]+)*$")
RESOURCE_ID_RE = re.compile(r"^([a-z0-9_]+):([a-z0-9_]+(?:/[a-z0-9_]+)*)$")
_CARD_TEXT_REFERENCE_RE = re.compile(r"\[\[card:([^\]|]*)(?:\|[^\]]*)?\]\]", re.IGNORECASE)


def is_namespace(value: Any) -> bool:
    return isinstance(value, str) and bool(NAMESPACE_RE.fullmatch(value))


def is_resource_path(value: Any) -> bool:
    return isinstance(value, str) and bool(PATH_RE.fullmatch(value))


def is_namespaced_id(value: Any) -> bool:
    return isinstance(value, str) and bool(RESOURCE_ID_RE.fullmatch(value))


def inline_card_references(text: str) -> list[str]:
    return [match.strip() for match in _CARD_TEXT_REFERENCE_RE.findall(text)]


def split_resource_id(value: str) -> Tuple[str, str]:
    match = RESOURCE_ID_RE.fullmatch(value or "")
    if not match:
        raise ValueError(f"非法资源 ID: {value!r}")
    return match.group(1), match.group(2)


def normalize_resource_id(mod_id: str, raw_id: Any) -> str:
    if not isinstance(raw_id, str):
        raise ValueError("资源 ID 必须是字符串")
    raw_id = raw_id.strip()
    if not raw_id:
        raise ValueError("资源 ID 不能为空")
    if is_namespaced_id(raw_id):
        return raw_id
    if ":" in raw_id:
        raise ValueError(f"非法资源 ID: {raw_id}")
    if not is_namespace(mod_id):
        raise ValueError(f"非法模组命名空间: {mod_id}")
    if not is_resource_path(raw_id):
        raise ValueError(f"非法资源路径: {raw_id}")
    return f"{mod_id}:{raw_id}"


def canonical_json(data: Any) -> str:
    return json.dumps(data, ensure_ascii=False, sort_keys=True, separators=(",", ":"))


def sha256_json(data: Any) -> str:
    return hashlib.sha256(canonical_json(data).encode("utf-8")).hexdigest()
