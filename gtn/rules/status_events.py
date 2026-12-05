"""Dispatch declared PvP status events, numeric hooks, and decay."""

from __future__ import annotations

import copy
from typing import TYPE_CHECKING, Optional

from gtn.rules import official_statuses
from mod_runtime_v2 import check_v2_condition, event_condition_allows, run_v2_event
from mod_spec_v2 import DAMAGE_PRE_EVENT

if TYPE_CHECKING:
    from game_engine import GameEngine


def get_v2_status_def(self: GameEngine, status_id: str) -> Optional[dict]:
    # 官方状态的行为（含两条回合回复的 events）来自内置表：包声明删掉也不会掉功能，
    # 第三方包想同名覆盖也不行——id 是官方的，只有一份权威定义。
    builtin = official_statuses.engine_status_def(status_id)
    if isinstance(builtin, dict):
        return builtin
    defs = getattr(self, 'v2_status_defs', {}) or {}
    status = defs.get(str(status_id or ''))
    return status if isinstance(status, dict) else None


def get_v2_status_event(self: GameEngine, status_id: str, event_name: str):
    status = self._get_v2_status_def(status_id)
    events = status.get('events') if isinstance(status, dict) else None
    if not isinstance(events, dict):
        return None
    return events.get(event_name)


def run_v2_status_event(
    self: GameEngine, player_id: int, status_id: str, event_name: str, extra: Optional[dict] = None,
):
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


def trigger_v2_status_events_for_player(
    self: GameEngine, player_id: int, event_name: str, extra: Optional[dict] = None,
) -> None:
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


def trigger_v2_damage_status_events(
    self: GameEngine, target_id, source_id, amount, damage_type: str = '', damage_tag: str = '',
) -> None:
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


def apply_declared_status_decay(self: GameEngine, player_id: int, timing: str) -> None:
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


def same_status_definition(self: GameEngine, left: str, right: str) -> bool:
    """两个 ``custom_statuses`` 键是否指向同一条状态定义（含官方别名）。"""

    left_def = self._get_v2_status_def(left)
    right_def = self._get_v2_status_def(right)
    if isinstance(left_def, dict) and isinstance(right_def, dict):
        left_id = str(left_def.get('id') or left).strip()
        right_id = str(right_def.get('id') or right).strip()
        if left_id and right_id:
            return left_id == right_id
    return str(left) == str(right)


def status_event_priority(event_def) -> int:
    if isinstance(event_def, dict):
        try:
            return int(event_def.get('priority') or 0)
        except (TypeError, ValueError):
            return 0
    return 0


def run_status_phase_context(
    self: GameEngine, player_id: int, phase: str,
    extra_vars: Optional[dict] = None, extra_action: Optional[dict] = None,
    card=None, dry_run: bool = False,
) -> dict | None:
    """Run one shared-context status phase; return the mutable context.

    This is the numeric-hook counterpart of ``_trigger_v2_status_events_for_player``:
    the declaration reads and writes variables in the same ``context['vars']``
    (``heal_amount`` / ``event_value`` / ``cost_extra``), so events compose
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
        'damage_source': (extra_action or {}).get('damage_source', player_id),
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
            if not event_condition_allows(self, context, event_def):
                continue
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


def run_declared_heal_modifiers(self: GameEngine, player_id: int, amount: int) -> int:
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


def run_declared_cost_modifiers(self: GameEngine, player_id: int, card, currency: str = 'e') -> int:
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


def run_declared_damage_pre(
    self: GameEngine, target_id: int, damage: int, source_id: Optional[int] = None, source: str = '',
    damage_type: str = '', damage_tag: str = '', reason: str = '',
) -> int:
    """Apply status defenses in the shared incoming-damage event."""

    try:
        damage = max(0, int(damage or 0))
    except (TypeError, ValueError):
        damage = 0
    if damage <= 0:
        return damage
    context = self._run_status_phase_context(
        target_id, DAMAGE_PRE_EVENT,
        {
            'event_value': damage,
            'damage_type': str(damage_type or ''),
            'damage_tag': str(damage_tag or ''),
            'damage_reason': reason,
            'source_label': str(source or ''),
        },
        {
            'amount': damage,
            'damage_type': str(damage_type or ''),
            'damage_tag': str(damage_tag or ''),
            'source_player': source_id,
            'damage_source': source_id,
        },
    )
    if context is None:
        return damage
    return self._coerce_v2_damage_value(context.get('event_value', damage), damage)


def run_declared_damage_roll(
    self: GameEngine, attacker_id: int, damage: int, source_card, crit_bonus_damage: int = 0,
    dry_run: bool = False,
) -> tuple[int, bool]:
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


def run_declared_card_enter_hand(self: GameEngine, player_id: int, card) -> bool:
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


def declared_status_modifiers(self: GameEngine, player_id: int, key: str) -> int:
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


def declared_modifier_delta(self: GameEngine, spec, layers: int) -> int:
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


def status_modifier_operand(self: GameEngine, raw, layers: int) -> int:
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


def effective_armor(self: GameEngine, target_id: int) -> int:
    """Base armor plus declared passive status modifiers (Fragile / Root)."""

    if not (0 <= target_id < len(self.players)):
        return 0
    base = int(getattr(self.players[target_id], 'armor', 0) or 0)
    return base + self._declared_status_modifiers(target_id, 'armor')
