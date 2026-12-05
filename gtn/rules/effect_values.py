"""Evaluate card expressions and conditions on the shared engine path."""

from __future__ import annotations

import json
import math
import random
from typing import TYPE_CHECKING, Any

from gtn.rules.card_declarations import card_resource_id
from gtn.rules.card_flags import normalize_card_flag, normalize_card_flags
from gtn.rules.status_projection import has_status_condition

if TYPE_CHECKING:
    from cards import CardInstance
    from game_engine import GameEngine

_OPERATORS_BY_OP = {
    'eq': '=', 'ne': '!=', 'gt': '>', 'gte': '>=', 'lt': '<', 'lte': '<=',
    '==': '=', '!=': '!=', '>': '>', '>=': '>=', '<': '<', '<=': '<=',
}
_COMPARISON_OPS = tuple(_OPERATORS_BY_OP)

_PLAYER_STAT_FIELDS = {
    'elixir': 'elixir', 'e': 'elixir',
    'magic': 'magic', 'm': 'magic',
    'health': 'health', 'hp': 'health', 'h': 'health',
    'max_elixir': 'max_elixir', 'max_magic': 'max_magic',
    'max_health': 'max_health', 'max_hp': 'max_health',
    'armor': 'armor',
}


def _compare(a: Any, b: Any, operator: Any) -> bool:
    if operator == '=':
        return a == b
    if operator == '!=':
        return a != b
    if operator == '<':
        return a < b
    if operator == '>':
        return a > b
    if operator == '<=':
        return a <= b
    return a >= b


def last_played_card_id(engine: GameEngine, player_id: int) -> str:
    if not 0 <= player_id < len(engine.players):
        return ''
    state = engine.players[player_id].custom_vars
    return state.get('previous_played_card_id', state.get('last_played_card_id', ''))


def card_property_sum(card: CardInstance | None, above: dict[str, int]) -> int:
    if card is None:
        return 0
    return sum(max(0, int(getattr(card, name, 0) or 0) - floor) for name, floor in above.items())


def _eval_expr(self: GameEngine, player_id: int, expr: Any, card: CardInstance | None = None) -> Any:
    if not isinstance(expr, dict):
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
        return 0
    explicit_ref = expr.get('ref')
    ref = explicit_ref or expr.get('op') or expr.get('type')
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
        ids = range(len(self.players)) if tid < 0 else (tid,)
        return sum(
            1
            for owner_id, ps in enumerate(self.players)
            for eq in ps.equipment
            if eq.def_id == card_id
            and int(getattr(eq, 'effect_target', getattr(eq, 'owner', owner_id))) in ids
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
        return int(context.get('loop_index', context.get('list_index', context.get('repeat_index', 0))) or 0)
    if ref == 'status_count':
        target_id = self._resolve_target(player_id, expr.get('target', 'self'))
        return self._get_status_count(target_id, expr.get('status', ''))
    if ref == 'last_played_card':
        return last_played_card_id(self, self._resolve_target(player_id, expr.get('target', 'self')))
    if ref == 'player_stat':
        # 设计 2026-09-29：引擎路径条件与运行时同口径——读玩家资源
        # （elixir/magic/health/max_* 等）。此前引擎求值器不认，条件恒 0。
        target_id = self._resolve_target(player_id, expr.get('target', 'self'))
        if not self._valid_player_id(target_id):
            return 0
        stat = str(expr.get('stat', expr.get('name', '')) or '').strip().lower()
        attr = _PLAYER_STAT_FIELDS.get(stat)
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
        from mod_runtime_v2 import zone_card_count

        context = {**(getattr(self, '_active_effect_context', None) or {}), 'source_player': player_id, 'card': card}
        if 'target_player' not in context:
            context['target_player'] = self._resolve_target(player_id, 'target')
        return zone_card_count(self, context, expr)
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
    if ref == 'card_property_sum':
        target_card = self._resolve_card_ref(player_id, expr.get('card', {'ref': 'current_card'}), card)
        return card_property_sum(target_card, expr['above'])
    if ref in ('card_property', 'card_prop'):
        target_card = self._resolve_card_ref(player_id, expr.get('card', {'ref': 'current_card'}), card)
        if target_card is None:
            return 0
        prop = str(expr.get('property', expr.get('prop', 'fusion_level')) or 'fusion_level')
        if prop == 'resource_id':
            return card_resource_id(target_card)
        if prop == 'zone':
            return self._find_card_location(target_card)[1] or ''
        if prop == 'total_hits':
            return self._card_total_hits(target_card)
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
    if ref == 'equipment_property':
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
    if ref in ('list_var', 'list', 'zone_list'):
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
    if ref in ('collection_op', 'random_card', 'card_pool'):
        from mod_runtime_v2 import eval_collection_op, eval_v2_value

        live_context = getattr(self, '_active_effect_context', None)
        live_context = dict(live_context) if isinstance(live_context, dict) else {}
        live_context.setdefault('source_player', player_id)
        if ref == 'collection_op':
            live_context.setdefault('target_player', player_id)
        live_context.setdefault('card', card)
        live_context.setdefault('vars', {})
        evaluate = eval_collection_op if ref == 'collection_op' else eval_v2_value
        return evaluate(self, live_context, expr)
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
        subject = self._eval_expr(player_id, expr.get('of'), card)
        if isinstance(subject, (set, frozenset, list, tuple, dict)):
            return len(subject)
        try:
            return int(subject or 0)
        except (TypeError, ValueError):
            return 0

    # Legacy expressions require an explicit ref key.
    ref = explicit_ref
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
    if ref == 'incoming_damage':
        return int(self._incoming_damage_hint[player_id])
    if ref == 'last_damage':
        tid = self._resolve_target(player_id, expr.get('target', 'self'))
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


def _eval_condition(self: GameEngine, player_id: int, cond: Any, card: CardInstance | None = None) -> bool:
    if not isinstance(cond, dict):
        if isinstance(cond, bool):
            return cond
        if isinstance(cond, str):
            text = cond.strip()
            if text and text[0] in '{[':
                try:
                    return self._eval_condition(player_id, json.loads(text), card)
                except Exception:
                    pass
            return text in ('true', 'True')
        return False
    op = cond.get('op')
    if op == 'compare' or op in _COMPARISON_OPS:
        a = self._eval_expr(player_id, cond.get('a', 0), card)
        b = self._eval_expr(player_id, cond.get('b', 0), card)
        operator = cond.get('operator')
        if op == 'compare':
            operator = str(operator or '=')
        elif not operator:
            operator = _OPERATORS_BY_OP.get(cond.get('op'), '=')
        if operator == '==':
            operator = '='
        elif operator == '<>':
            operator = '!='
        return _compare(a, b, operator)
    if op in ('and', 'or') and (
        isinstance(cond.get('conditions'), list) or isinstance(cond.get('values'), list)
    ):
        # ``{"op": "and", "conditions": [...]}`` is the v2 spelling; the
        # engine's own data uses the ``a``/``b`` pair handled further down.
        parts = cond.get('conditions')
        if not isinstance(parts, list):
            parts = cond.get('values') or []
        results = [bool(self._eval_condition(player_id, item, card)) for item in parts]
        return all(results) if cond.get('op') == 'and' else any(results)
    if op == 'not' and 'condition' in cond:
        return not bool(self._eval_condition(player_id, cond.get('condition'), card))
    if op == 'equip_turns':
        a = self._eval_expr(player_id, {'ref': 'equip_turns'}, card)
        b = int(self._eval_expr(player_id, cond.get('value', 0), card))
        cmp = cond.get('operator', '=')
        return _compare(a, b, cmp)
    if op in ('target_selectable', 'player_selectable'):
        target_id = self._resolve_target(player_id, cond.get('target', 'target'))
        return bool(self._target_can_be_selected(
            player_id, target_id, allow_self=cond.get('allow_self', True),
        ))
    if op == 'var_compare':
        name = str(cond.get('name', 'var'))
        target_ref = self._resolve_target(player_id, cond.get('target', 'self'))
        if self._is_suppressed_status_var(target_ref, name):
            a = 0
        else:
            a = int(self._scalar_value(self._var_store_for_target(player_id, cond.get('target', 'self')).get(name, 0), 0))
        b = int(self._eval_expr(player_id, cond.get('value', 0), card))
        cmp = cond.get('operator', '=')
        return _compare(a, b, cmp)
    if op in ('has_status_named', 'has_status'):
        target_id = self._resolve_target(player_id, cond.get('target', 'self'))
        status_name = str(cond.get('name', cond.get('status', cond.get('id', ''))))
        if self._is_status_immune(target_id) and status_name not in ('status_immune', 'immune', '状态免疫'):
            return False
    if op == 'list_contains':
        values = self._eval_list(player_id, cond.get('list', []), card)
        item = self._serializable_list_item(self._eval_raw_item(player_id, cond.get('item', 0), card))
        return any(self._same_list_item(value, item) for value in values)
    if op == 'damage_source_relation':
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
    if op == 'event_card_type':
        context = getattr(self, '_active_effect_context', {}) or {}
        expected = str(cond.get('card_type', 'any') or 'any')
        actual = str(context.get('event_card_type', '') or '')
        return expected == 'any' or expected == actual
    if op == 'has_tag':
        target_card = self._resolve_card_ref(player_id, cond.get('card', {'ref': 'current_card'}), card)
        if target_card is None:
            return False
        tag = normalize_card_flag(cond.get('tag', ''))
        flags = normalize_card_flags(getattr(target_card.card_def, 'flags', set()) or set())
        flags.update(normalize_card_flags(getattr(target_card, 'instance_flags', set()) or set()))
        flags.difference_update(normalize_card_flags(getattr(target_card, 'disabled_flags', set()) or set()))
        return tag in flags
    if op in ('card_is_counter', 'is_counter_card'):
        target_card = self._resolve_card_ref(
            player_id, cond.get('card', {'ref': 'current_card'}), card,
        )
        return bool(self._is_counter_card(target_card))
    if op in ('has_status_tag', 'status_has_tag'):
        tid = self._resolve_target(player_id, cond.get('target', 'self'))
        tag = str(cond.get('tag', cond.get('value', '')) or '')
        status_id = str(cond.get('status', cond.get('id', '')) or '')
        return self._player_has_status_tag(tid, tag, status_id=status_id)
    if op in ('damage_type_is', 'damage_type'):
        expected = str(
            cond.get('type_name') or cond.get('damage_type') or cond.get('value') or 'physical'
        ).strip().lower()
        actual = self._current_damage_type().strip().lower()
        if expected in ('any', '*', ''):
            return bool(actual)
        return actual == expected

    if op in ('has_status_named', 'has_status'):
        tid = self._resolve_target(player_id, cond.get('target', 'self'))
        status = str(cond.get('status', '')).strip()
        return has_status_condition(self, tid, status, named=op == 'has_status_named')
    if op == 'target_attribute':
        tid = self._resolve_target(player_id, cond.get('target', 'self'))
        a = int(self._get_player_property_value(tid, cond.get('attr', 'health')))
        b = int(self._eval_expr(player_id, cond.get('value', 0), card))
        cmp = cond.get('operator', '=')
        return _compare(a, b, cmp)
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
        return _compare(a, b, cmp)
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
    if op == 'durability':
        a = int(getattr(card, 'durability', 0)) if card is not None else 0
        b = int(self._eval_expr(player_id, cond.get('value', 0), card))
        cmp = cond.get('operator', '=')
        return _compare(a, b, cmp)
    if op == 'damage_value':
        a = int(self._incoming_damage_hint[player_id])
        b = int(self._eval_expr(player_id, cond.get('value', 0), card))
        cmp = cond.get('operator', '=')
        return _compare(a, b, cmp)
    if op == 'has_equip':
        tid = self._resolve_target(player_id, cond.get('target', 'self'))
        return len(self.players[tid].equipment) > 0
    return False
