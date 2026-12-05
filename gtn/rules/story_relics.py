"""故事遗物（天赋）效果层：把 72 条数据从文案变成可执行钩子。

设计要点：
- 数据在 `gtn.content.story.relic_catalog`（id / 名称 / 效果文案 / 池子），本模块只持有「机器可读参数」
  与「按钩子分派的处理函数」，两者用同一个 relic id 对齐。
- 引擎在既有钩子点调用 `emit(state, '<hook>', ...)`；只有玩家确实持有的遗物才会触发，因此本层可以在
  数据迁移完成前先接线（旧 id 不会被命中）。
- 未实现（缺少引擎原语）的条目集中在 `PENDING`，`test_story_relics_layer` 会断言
  `HANDLED | PENDING == 全量`，避免漏项悄悄丢失。
"""

from __future__ import annotations

import math
from typing import Any, Callable, Dict, Iterable, List, Optional

from gtn.content.story.relic_catalog import RELICS, RELICS_BY_ID

# --------------------------------------------------------------------------------------
# 机器可读参数：只放数值与开关，文案仍以 relic_catalog 为准
# --------------------------------------------------------------------------------------
PARAMS: Dict[str, Dict[str, Any]] = {
    "energetic": {"heal": 4},
    "mana_spring": {"magic": 1},
    "orbit_ring": {"rotations": 1},
    "start_training": {"max_health": -5, "opening_draw": 2},
    "ruthless_strike": {"power": 1, "temporary_power": 3},
    "steady_guard": {"endurance": 1, "temporary_endurance": 3},
    "painless": {"reduction": 1},
    "restock": {},
    "foresight": {"draw": 3},
    "cooldown": {},
    "buildup": {"temporary_power": 7, "round": 2},
    "opening_thunder": {"damage": 11},
    "strong_wall": {"endurance": 2, "power": 2},
    "whetstone": {"upgrades": 2},
    "sharp_blade": {"vulnerable": 1, "weak": 1},
    "steady_advance": {"per_elixir": 2},
    "wealthy": {"gold": 200},
    "studious": {"heal": 5},
    "greedy": {"gold": 150},
    "body_training": {"max_health": 10, "heal": 10},
    "stronger_by_falling": {"loss": 30, "upgrades": 1},
    "backup": {"opening_draw": -1, "shield": 5},
    "bargain": {"discount": 40},
    "yggdrasil_leaf": {},
    "dandelion_blessing": {"shield": 11},
    "coward_defense": {"elixir": 2},
    "return_to_origin": {"multiplier": 2.0},
    "burn_boats": {"elixir": 2},
    "quantum": {"elixir": 3, "max_cost": 3},
    "stun": {"damage_multiplier": 1.5, "blind": 1},
    "uranium": {"cards": 5, "draw": 1, "poison": 2},
    "strive": {"elixir": 1, "draw": 2},
    "gluttony": {"max_health": 2},
    "frugal": {"elixir": 2},
    "avoid_elite": {"elixir": 2},
    "grab_all": {"elixir": 1, "draw": 2},
    "cognitive_bias": {"elixir": 1, "draw": 2, "decay": 2, "floor": 1},
    "pollen": {"elixir": 2, "broken": 1},
    "net": {"elixir": 3, "draw": 3},
    "first_strike": {"elixir": 3, "draw": 3},
    "fast_learn": {"extra": 1},
    "calm_mind": {"remove": 4},
    "phoenix": {"invincible": 1},
    "sword_wit": {"shield": 2},
    "perfection": {},
    "frenzy": {"damage_multiplier": 2},
    "rigid": {"elixir": 3, "draw": 1, "blockade": 5},
    "pill": {},
    "dexterity": {"marks": 1},
    "contagion": {},
    "miracle": {"elixir": 2, "draw": 2},
    "serenity": {"heal": 6, "shield": 6},
    "diligent_master": {"choices": 3},
    "fierce_tiger": {"draw": 1, "limit": 10},
    "reality_control": {"dew_per_gold": 10, "refresh_cost": 200},
    "divinity": {"damage_multiplier": 3},
    "comfort": {"max_health": 1, "choices": 3},
    "blessing": {},
    "load": {"slots": 2, "books": 2},
    "revenge": {"per_hit": 2, "cap": 10},
    "brutality": {},
    "deep_plan": {"choices": 1},
    "blitz": {"multiplier": 2},
    "split": {"power": 5},
    "beloved": {"marks": 1},
    "mine": {"discards": 8, "damage": 20},
    "unstoppable": {"elixir": 2, "magic": 2},
    "more_is_better": {"per_cards": 15, "power": 1, "endurance": 1},
    "spendthrift": {"base": 25, "step": 25},
    "fixed_thought": {"innate": 1, "draw": 1},
    "enchanter": {"heal": 8},
    "miracle_spring": {},
}

HOOKS = (
    "on_gain",
    "on_combat_start",
    "on_turn_start",
    "on_turn_end",
    "on_damage_taken",
    "on_attack_hit",
    "on_kill",
    "on_play_card",
    "on_card_gained",
    "on_upgrade",
    "on_floor",
    "on_rest",
    "on_shop",
    "on_reward",
    "on_combat_end",
    "on_death",
    "on_use_enchant",
)

Handler = Callable[..., None]
REGISTRY: Dict[str, List[tuple]] = {hook: [] for hook in HOOKS}
HANDLED: set = set()
PENDING: Dict[str, str] = {}

# 2026-12-03 改版表把大部分天赋改名（如 ruthless → ruthless_strike）。引擎里已有大量按旧 id
# 写好的成熟分支，这里登记「新 id → 旧 id」，让 `_has_relic` 之类的查询在改版模式下也能命中，
# 从而直接复用既有行为，而不是把同一套逻辑重写一遍。
LEGACY_ALIAS: Dict[str, str] = {
    "sword_wit": "sword_strategy",
    "blitz": "blitz",
    "bargain": "bargaining",
    "cooldown": "cooldown",
    "split": "split_wide",
    "miracle_spring": "miracle_spring",
    "wealthy": "rich",
    "blessing": "blessing_rest",
    "backup": "support",
    "dandelion_blessing": "dandelion_blessing",
    "deep_plan": "foresight",
    "coward_defense": "coward_defense",
    "return_to_origin": "return_to_origin",
    "studious": "diligent",
    "foresight": "prepared",
    "avoid_elite": "avoid_elite",
    "mana_spring": "magic_source",
    "mine": "discard_mine",
    "more_is_better": "many_cards",
    "sharp_blade": "blade",
    "pollen": "pollen_relic",
    "orbit_ring": "orbital_surround",
    "buildup": "accumulate",
    "frenzy": "frenzy_relic",
    "grab_all": "grab_every_card",
    "steady_guard": "firm_defense",
    "ruthless_strike": "ruthless",
    "spendthrift": "shop_refresh",
    "gluttony": "gluttony",
    "opening_thunder": "opening_lightning",
    "whetstone": "sharpen",
    "brutality": "brutal",
    "quantum": "quantized",
    "fast_learn": "fast_learning",
    "dexterity": "nimble",
    "stronger_by_falling": "indomitable",
    "energetic": "energetic",
    "start_training": "training",
    "revenge": "revenge",
    "contagion": "infect",
    "stun": "dizzy_relic",
    "greedy": "greedy",
    "frugal": "frugal",
    "burn_boats": "last_stand",
    "unstoppable": "kill_flow",
    "strive": "strive",
    "fixed_thought": "innate_thought",
    "calm_mind": "peaceful_mind",
    "net": "web_relic",
    "first_strike": "first_strike",
    "rigid": "rigid",
    "serenity": "easy_peace",
    "pill": "story_pill",
    "body_training": "body_reinforcement",
    "yggdrasil_leaf": "world_tree_leaf",
    "cognitive_bias": "cognitive_bias",
    "perfection": "perfection",
    "miracle": "easy_miracle",
    "restock": "circulation",
    "load": "book_slots",
    "uranium": "uranium",
    "strong_wall": "solid_barrier",
    "phoenix": "phoenix",
    "diligent_master": "easy_study",
    "steady_advance": "steady",
    "comfort": "consolation",
    "fierce_tiger": "easy_tiger",
    "beloved": "favorite",
    "painless": "fearless_pain",
    "divinity": "easy_godhood",
}

_LEGACY_TO_NEW: Dict[str, List[str]] = {}
for _new_id, _legacy_id in LEGACY_ALIAS.items():
    _LEGACY_TO_NEW.setdefault(_legacy_id, []).append(_new_id)


def legacy_equivalents(legacy_id: str) -> List[str]:
    """引擎按旧 id 查询时，额外视为持有的新 id 列表（改版模式下才生效）。"""
    return list(_LEGACY_TO_NEW.get(legacy_id, ()))



def register(hook: str, relic_id: str) -> Callable[[Handler], Handler]:
    """把处理函数挂到某个钩子上；同一 relic 可挂多个钩子。"""

    def decorator(fn: Handler) -> Handler:
        REGISTRY[hook].append((relic_id, fn))
        HANDLED.add(relic_id)
        return fn

    return decorator


def emit(state: Dict[str, Any], hook: str, **ctx: Any) -> None:
    """触发某个钩子；玩家未持有该遗物时直接跳过，单个处理函数异常不影响引擎主流程。"""
    if hook not in REGISTRY:
        raise KeyError(f"未知遗物钩子: {hook}")
    # 2026-12-03 改版的新遗物只在载入改版内容后生效，旧内容保持改造前的行为。
    if int(state.get("card_rules_version") or 0) < 2:
        return
    owned = set(state.get("player", {}).get("relics") or ())
    if not owned:
        return
    gained_id = ctx.get('gained_id')
    for relic_id, fn in REGISTRY[hook]:
        if relic_id not in owned or (hook == 'on_gain' and relic_id != gained_id):
            continue
        try:
            fn(state, PARAMS[relic_id], **ctx)
        except Exception as exc:  # 遗物效果不能拖垮整局
            ctx.setdefault("events", []).append(
                {
                    "type": "relic_error",
                    "relic_id": relic_id,
                    "hook": hook,
                    "message": f"{type(exc).__name__}: {exc}",
                }
            )


def relic_count(state: Dict[str, Any], relic_id: str) -> int:
    return sum(1 for rid in (state.get("player", {}).get("relics") or ()) if rid == relic_id)


def params_for(relic_id: str) -> Dict[str, Any]:
    return PARAMS[relic_id]


def missing_params() -> List[str]:
    return sorted({relic["id"] for relic in RELICS} - set(PARAMS))


def unimplemented() -> List[str]:
    return sorted({relic["id"] for relic in RELICS} - HANDLED)


# --------------------------------------------------------------------------------------
# 钩子实现（第一批：战斗开始 / 回合开始 / 回合结束）
# 只依赖引擎里已有的公开原语；需要新原语的条目登记在 PENDING 里，避免静默失效。
# --------------------------------------------------------------------------------------
def _engine():
    from gtn.rules import story_engine

    return story_engine


@register("on_combat_start", "ruthless_strike")
def _ruthless_strike(state, params, events=None, **_):
    combat = state["combat"]
    stacks = relic_count(state, "ruthless_strike")
    combat["power"] = int(combat.get("power") or 0) + int(params["power"]) * stacks
    combat["temporary_power"] = int(combat.get("temporary_power") or 0) + int(
        params["temporary_power"]
    ) * stacks


@register("on_combat_start", "steady_guard")
def _steady_guard(state, params, events=None, **_):
    combat = state["combat"]
    stacks = relic_count(state, "steady_guard")
    combat["endurance"] = int(combat.get("endurance") or 0) + int(params["endurance"]) * stacks


@register("on_combat_start", "dandelion_blessing")
def _dandelion_blessing(state, params, events, **_):
    amount = int(params["shield"]) * relic_count(state, "dandelion_blessing")
    _engine()._gain_shield(state, amount, events, source="dandelion_blessing")


@register("on_combat_start", "opening_thunder")
def _opening_thunder(state, params, events, **_):
    engine = _engine()
    amount = int(params["damage"]) * relic_count(state, "opening_thunder")
    for enemy in state["combat"]["enemies"]:
        engine._enemy_raw_damage(
            state, enemy, amount, events, "opening_thunder", player_caused=True
        )


@register("on_combat_start", "more_is_better")
def _more_is_better(state, params, events=None, **_):
    combat = state["combat"]
    deck_size = len(state["player"].get("deck") or ())
    groups = deck_size // max(1, int(params["per_cards"]))
    if groups <= 0:
        return
    combat["power"] = int(combat.get("power") or 0) + groups * int(params["power"])
    combat["endurance"] = int(combat.get("endurance") or 0) + groups * int(
        params["endurance"]
    )


@register("on_combat_start", "rigid")
def _rigid(state, params, events=None, **_):
    combat = state["combat"]
    stacks = relic_count(state, "rigid")
    combat["blockade"] = int(combat.get("blockade") or 0) + int(params["blockade"]) * stacks
    combat["elixir"] = int(combat.get("elixir") or 0) + int(params["elixir"]) * stacks


@register("on_combat_start", "first_strike")
def _first_strike(state, params, events=None, **_):
    combat = state["combat"]
    combat["elixir"] = int(combat.get("elixir") or 0) + int(params["elixir"]) * relic_count(
        state, "first_strike"
    )


@register("on_turn_start", "mana_spring")
def _mana_spring(state, params, events, **_):
    _engine()._gain_magic(state, int(params["magic"]) * relic_count(state, "mana_spring"), events)


@register("on_turn_start", "serenity")
def _serenity(state, params, events, **_):
    engine = _engine()
    stacks = relic_count(state, "serenity")
    engine._heal_player(state, int(params["heal"]) * stacks, events, source="serenity")
    engine._gain_shield(state, int(params["shield"]) * stacks, events, source="serenity")


@register("on_turn_start", "pollen")
def _pollen(state, params, events, **_):
    engine = _engine()
    stacks = relic_count(state, "pollen")
    engine._apply_status(
        state,
        state["combat"],
        "broken",
        int(params["broken"]) * stacks,
        events,
        source="pollen",
    )


@register("on_turn_start", "quantum")
def _quantum(state, params, events=None, **_):
    combat = state["combat"]
    combat["elixir"] = int(combat.get("elixir") or 0) + int(params["elixir"]) * relic_count(
        state, "quantum"
    )


@register("on_turn_start", "miracle")
def _miracle(state, params, events=None, **_):
    combat = state["combat"]
    stacks = relic_count(state, "miracle")
    combat["elixir"] = int(combat.get("elixir") or 0) + int(params["elixir"]) * stacks


@register("on_turn_end", "orbit_ring")
def _orbit_ring(state, params, events, seed=None, **_):
    engine = _engine()
    times = int(params["rotations"]) * relic_count(state, "orbit_ring")
    if times:
        engine._rotate_orbit(state, times, seed, events, source="orbit_ring")


@register("on_turn_end", "backup")
def _backup(state, params, events, **_):
    amount = int(params["shield"]) * relic_count(state, "backup")
    _engine()._gain_shield(state, amount, events, source="backup")


PENDING.update({
    "start_training": "需要休息处锻炼入口与首回合抽牌叠加",
    "painless": "需要「受生命伤害」回调中的减伤",
    "restock": "需要商店售出补货回调",
    "foresight": "需要首回合抽牌加成钩子",
    "cooldown": "需要首回合弃牌交互",
    "buildup": "需要按回合序号触发",
    "strong_wall": "需要首次受生命伤害回调",
    "whetstone": "需要获得时选牌升级交互",
    "sharp_blade": "需要首次命中回调",
    "steady_advance": "需要基础牌数值重算",
    "wealthy": "需要获得时结算（_gain_relic 已覆盖旧 id）",
    "studious": "需要获得新牌回调",
    "greedy": "需要休息处选项",
    "body_training": "需要获得时结算（_gain_relic 已覆盖旧 id）",
    "stronger_by_falling": "需要战斗结束回调",
    "bargain": "需要商店定价钩子",
    "yggdrasil_leaf": "需要死亡回调",
    "coward_defense": "需要奖励过滤与每回合 E",
    "return_to_origin": "需要基础牌数值重算",
    "burn_boats": "需要禁疗标记",
    "stun": "需要伤害倍率与回合开始失明",
    "uranium": "需要「每回合前 N 张牌」计数",
    "strive": "需要精英/首领战判定",
    "gluttony": "需要过层回调",
    "frugal": "需要跳过商店",
    "avoid_elite": "需要精英战改写",
    "grab_all": "需要奖励与移除限制",
    "cognitive_bias": "需要回合结束递减",
    "net": "需要抽牌封锁",
    "fast_learn": "需要升级回调",
    "calm_mind": "需要获得时移除交互",
    "phoenix": "需要首次免伤回调",
    "sword_wit": "需要打出攻击牌回调",
    "perfection": "需要获得时附魔交互",
    "frenzy": "需要伤害倍率与出牌限制",
    "pill": "引擎已有 story_pill 的「免疫任何状态」，需迁移 id",
    "dexterity": "需要灵巧印记机制",
    "contagion": "需要获得时选牌交互",
    "diligent_master": "需要获得升级与休息三选一",
    "fierce_tiger": "需要打出牌回调与次数上限",
    "reality_control": "需要荆露兑换与刷新计价",
    "divinity": "需要每回合首张免费",
    "comfort": "需要获得时三选一",
    "blessing": "需要事件战斗改写",
    "load": "需要附魔书槽位与获取",
    "revenge": "需要上回合受伤次数统计",
    "brutality": "需要击杀复制",
    "deep_plan": "需要奖励可选数",
    "blitz": "需要战斗内首张攻击牌倍率",
    "split": "需要获得时选牌交互",
    "beloved": "需要钟爱标记",
    "mine": "需要弃牌计数",
    "unstoppable": "需要击杀回调",
    "spendthrift": "需要商店刷新计价",
    "fixed_thought": "需要获得时固有交互",
    "enchanter": "需要附魔书使用回调",
    "miracle_spring": "需要召唤物二次被动",
})


@register("on_floor", "energetic")
def _energetic(state, params, events, **_):
    amount = int(params["heal"]) * relic_count(state, "energetic")
    if amount:
        _engine()._heal_player(state, amount, events, source="energetic")


@register("on_floor", "gluttony")
def _gluttony(state, params, events, **_):
    amount = int(params["max_health"]) * relic_count(state, "gluttony")
    if amount <= 0:
        return
    player = state["player"]
    player["max_health"] = int(player.get("max_health") or 1) + amount
    player["health"] = int(player.get("health") or 0) + amount
    events.append({"type": "max_health", "amount": amount, "source": "gluttony"})


# --------------------------------------------------------------------------------------
# 获得时 / 首回合 / 回合开始的第二批（2026-12-04）
# 「获得时选牌」类直接复用引擎已有的 `_queue_deck_operation`，与旧表同名脚本等价。
# --------------------------------------------------------------------------------------
def _deck_candidates(state, keep=None):
    engine = _engine()
    ids = []
    for card in state["player"].get("deck") or ():
        if engine._card_has_tag(card, "eternal"):
            continue
        if keep is not None and not keep(card):
            continue
        ids.append(card["instance_id"])
    return ids


@register("on_gain", "body_training")
def _body_training(state, params, events=None, **_):
    player = state["player"]
    gain = int(params["max_health"])
    player["max_health"] = int(player.get("max_health") or 1) + gain
    player["health"] = min(
        int(player["max_health"]), int(player.get("health") or 0) + int(params["heal"])
    )


@register("on_gain", "wealthy")
def _wealthy(state, params, events=None, **_):
    state["player"]["gold"] = int(state["player"].get("gold") or 0) + int(params["gold"])


@register("on_gain", "comfort")
def _comfort(state, params, events=None, **_):
    player = state["player"]
    gain = int(params["max_health"])
    player["max_health"] = int(player.get("max_health") or 1) + gain
    player["health"] = int(player.get("health") or 0) + gain


@register("on_gain", "whetstone")
def _whetstone(state, params, events=None, **_):
    engine = _engine()
    candidates = _deck_candidates(state, keep=engine._card_is_upgradable)
    operation = engine._queue_deck_operation(
        state, "upgrade", "whetstone", int(params["upgrades"]), candidates
    )
    if operation and events is not None:
        events.append({"type": "deck_operation_required", "operation_id": operation["id"]})


@register("on_gain", "calm_mind")
def _calm_mind(state, params, events=None, **_):
    engine = _engine()
    if "grab_all" in set(state["player"].get("relics") or ()):
        return
    candidates = _deck_candidates(state)
    operation = engine._queue_deck_operation(
        state, "remove", "calm_mind", int(params["remove"]), candidates, minimum=0
    )
    if operation and events is not None:
        events.append({"type": "deck_operation_required", "operation_id": operation["id"]})


@register("on_gain", "perfection")
def _perfection(state, params, events=None, **_):
    engine = _engine()
    mapping = getattr(engine, "_PERFECTION_ENCHANT_MAP", {})
    candidates = [
        card["instance_id"]
        for card in state["player"].get("deck") or ()
        if card.get("def_id") in mapping
    ]
    operation = engine._queue_deck_operation(
        state, "enchant_amulet", "perfection", 1, candidates
    )
    if operation and events is not None:
        events.append({"type": "deck_operation_required", "operation_id": operation["id"]})


@register("on_gain", "split")
def _split(state, params, events=None, **_):
    engine = _engine()
    candidates = _deck_candidates(
        state, keep=lambda card: engine._card_values(card).get("type") == "thorn"
    )
    operation = engine._queue_deck_operation(state, "make_wide", "split", 1, candidates)
    if operation and events is not None:
        events.append({"type": "deck_operation_required", "operation_id": operation["id"]})


@register("on_gain", "contagion")
def _contagion(state, params, events=None, **_):
    engine = _engine()
    candidates = _deck_candidates(state)
    operation = engine._queue_deck_operation(state, "infect_card", "contagion", 1, candidates)
    if operation and events is not None:
        events.append({"type": "deck_operation_required", "operation_id": operation["id"]})


@register("on_gain", "fixed_thought")
def _fixed_thought_gain(state, params, events=None, **_):
    engine = _engine()
    candidates = _deck_candidates(state)
    operation = engine._queue_deck_operation(
        state, "grant_innate", "fixed_thought", int(params["innate"]), candidates
    )
    if operation and events is not None:
        events.append({"type": "deck_operation_required", "operation_id": operation["id"]})


@register("on_combat_start", "fixed_thought")
def _fixed_thought_start(state, params, events=None, **_):
    combat = state["combat"]
    combat["draw_bonus_first"] = int(combat.get("draw_bonus_first") or 0) + int(
        params["draw"]
    )


@register("on_combat_start", "strive")
def _strive(state, params, events=None, **_):
    combat = state["combat"]
    room = state.get("room") or {}
    kind = str(room.get("type") or combat.get("room_type") or "")
    if kind not in ("elite", "boss"):
        return
    combat["elixir"] = int(combat.get("elixir") or 0) + int(params["elixir"])
    combat["draw_bonus_first"] = int(combat.get("draw_bonus_first") or 0) + int(params["draw"])


@register("on_combat_start", "return_to_origin")
def _return_to_origin(state, params, events=None, **_):
    multiplier = max(1.0, float(params["multiplier"]))
    for card in state["player"].get("deck") or ():
        if card.get("upgraded"):
            continue
        modifiers = card.setdefault("modifiers", {})
        modifiers["primary_multiplier"] = max(
            1.0, float(modifiers.get("primary_multiplier") or 1)
        ) * multiplier


@register("on_turn_start", "beloved")
def _beloved(state, params, events=None, seed=None, **_):
    combat = state.get("combat") or {}
    hand = [card for card in combat.get("hand") or () if not card.get("upgraded")]
    if not hand:
        return
    marks = max(1, int(params["marks"]) * relic_count(state, "beloved"))
    for card in hand[:marks]:
        modifiers = card.setdefault("modifiers", {})
        modifiers["favorite"] = int(modifiers.get("favorite") or 0) + 1



@register("on_use_enchant", "enchanter")
def _enchanter(state, params, events=None, **_):
    amount = int(params["heal"])
    if amount:
        _engine()._heal_player(state, amount, events, source="enchanter")


# 「操控现实」的效果全在商店结算里（见 story_engine._pay_shop_price 与刷新分支），
# 没有回合钩子，因此单独登记为已实现。
HANDLED.add("reality_control")

# 已经接上钩子的条目不再算待办。
for _relic_id in list(HANDLED):
    PENDING.pop(_relic_id, None)
