"""Run Mod Studio scenarios in an isolated game engine. JSON in, JSON out."""

from __future__ import annotations

import json
from itertools import islice
import os
from pathlib import Path
import random
import sys
from types import SimpleNamespace
from unittest.mock import patch


ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from cards import CARD_DEFS, ERROR_CARD_ID, CardDef, CardInstance, normalize_card_flag, normalize_card_flags
from game_engine import GameEngine
from game_engine_2v2 import GameEngine2v2
from gtn.application.mod_loadout_runtime import ModLoadoutRuntime
from gtn.content.card_i18n import apply_card_i18n_defaults
from gtn.infrastructure.runtime_budget import ActionWorkBudgetExceeded
from gtn.rules.battle_log import strip_card_log_markers
from gtn.rules.card_declarations import card_resource_id
import mod_loader
import mod_runtime_v2
from mod_loadout_v2 import build_v2_loadout
from mod_spec_v2 import ATOMIC_OP_MACROS, PILE_ZONES


_MAX_INPUT_BYTES = 2 * 1024 * 1024
_STATS = ('health', 'elixir', 'magic', 'armor', 'poison', 'fire', 'blind', 'foresight')
_WAITING = ('pending_choice', 'pending_response', 'pending_ally_request', 'pending_v2_ui')
_TRACE_MAX_ROWS = 200
_TRACE_MAX_BYTES = 256 * 1024


def _snapshot(engine: GameEngine) -> list[dict]:
    return [{
        'seat': player.player_id,
        **{stat: getattr(player, stat) for stat in _STATS},
        'statuses': dict(player.custom_statuses),
        'equipment': [equipment.card_instance.to_dict() for equipment in player.equipment],
        **{zone: [card.to_dict() for card in getattr(player, zone)] for zone in PILE_ZONES},
    } for player in engine.players]


def _scheduled(engine: GameEngine) -> list[dict]:
    return [
        {'event': timer['trigger'], 'target': timer['target_id'],
         'after': max(1, timer['wait']), 'repeat': timer['remaining']}
        for timer in engine.timed_effects
    ]


def _trace_value(value, depth: int = 0):
    if isinstance(value, CardInstance):
        return {'id': card_resource_id(value) or value.def_id, 'instance': value.instance_id}
    if isinstance(value, str):
        return value[:500]
    if value is None or isinstance(value, (int, float, bool)):
        return value
    if depth < 5:
        if isinstance(value, dict):
            return {str(key): _trace_value(item, depth + 1)
                    for key, item in islice(value.items(), 50)}
        if isinstance(value, (list, tuple)):
            return [_trace_value(item, depth + 1) for item in value[:50]]
        if isinstance(value, set):
            return [_trace_value(item, depth + 1) for item in sorted(value, key=str)[:50]]
    return f'<{type(value).__name__}>'


def _trace_state(engine: GameEngine, context: dict, source: CardInstance | None) -> dict:
    players, cards = {}, {}
    for player in engine.players:
        players[player.player_id] = {
            **{key: value for key, value in vars(player).items()
               if isinstance(value, (int, float, str, bool))
               and not key.startswith(('_', 'achievement_'))},
            'statuses': dict(player.custom_statuses),
            'variables': _trace_value(player.custom_vars),
        }
        for zone in (*PILE_ZONES, 'equipment'):
            for index, item in enumerate(getattr(player, zone)):
                card = item.card_instance if zone == 'equipment' else item
                state = {'seat': player.player_id, 'zone': zone, 'index': index,
                         **_trace_card(card)}
                if zone == 'equipment':
                    equipment = item.to_dict()
                    equipment.pop('card_instance')
                    state['equipment'] = equipment
                cards[card.instance_id] = state
    if isinstance(source, CardInstance) and source.instance_id not in cards:
        cards[source.instance_id] = {'zone': 'resolving', **_trace_card(source)}
    return {'players': players, 'cards': cards,
            'variables': {'local': _trace_value(context.get('vars', {})),
                          'match': _trace_value(engine.custom_vars),
                          'teams': _trace_value(engine.team_custom_vars)},
            'scheduled': {'timers': _scheduled(engine)}}


def _trace_card(card: CardInstance) -> dict:
    state = card.to_dict()
    for key in ('instance_flags', 'disabled_flags', 'setup_modifiers'):
        state[key].sort()
    state['custom_vars'] = _trace_value(state['custom_vars'])
    state['id'] = card_resource_id(card) or card.def_id
    return state


def _fields_changed(before: dict, after: dict) -> dict:
    changes = {}
    for key in dict.fromkeys((*before, *after)):
        previous, current = before.get(key), after.get(key)
        if previous != current:
            changes[key] = (_fields_changed(previous, current)
                            if isinstance(previous, dict) and isinstance(current, dict)
                            else {'before': previous, 'after': current})
    return changes


class RuleTrace:
    def __init__(self, engine: GameEngine, errors: list[str]):
        self.engine = engine
        self.errors = errors
        self.rows = []
        self.stack = []
        self.bytes_left = _TRACE_MAX_BYTES
        self.truncated = False

    def start(self, engine, op, context, card, seat, *, runtime=False):
        if engine is not self.engine:
            return None
        if not runtime and self.stack:
            parent, parent_context, delegated = self.stack[-1]
            if not delegated and parent_context is context and parent['op'] == op:
                # Runtime forwards an atom to the engine with the same context.
                parent['seat'] = seat
                self.stack[-1] = (parent, parent_context, True)
                return None
        if self.truncated or len(self.rows) >= _TRACE_MAX_ROWS:
            self.truncated = True
            return None

        before = _trace_state(engine, context, card)
        error_start = len(self.errors)
        row = {'step': len(self.rows) + 1, 'depth': len(self.stack), 'op': op,
               'event': context.get('current_event') or context.get('event') or context.get('context'),
               'seat': seat, 'round': engine.round_num,
               'card': _trace_value(card)}
        self.rows.append(row)
        self.stack.append((row, context, not runtime))

        def finish(outcome='settled'):
            self.stack.pop()
            if len(self.errors) != error_start:
                outcome = 'error'
            row['outcome'] = outcome
            after = _trace_state(engine, context, card)
            delta = _fields_changed(before, after)
            if delta:
                size = len(json.dumps(delta, ensure_ascii=False).encode())
                if size <= self.bytes_left:
                    row['changes'] = delta
                    self.bytes_left -= size
                else:
                    row['changes_truncated'] = self.truncated = True

        return finish

    def wrap(self, run):
        def run_step(engine, context, step):
            raw_op = (step.get('op') or step.get('type')) if isinstance(step, dict) else ''
            op = ATOMIC_OP_MACROS.get(raw_op, raw_op) if isinstance(raw_op, str) else ''
            finish = self.start(engine, op, context, context.get('card'),
                                context.get('source_player'), runtime=True)
            if finish is None:
                return run(engine, context, step)
            outcome = 'settled'
            try:
                result = run(engine, context, step)
                if isinstance(result, dict):
                    if result.get('success') is False:
                        outcome = 'error'
                    elif result.get('skipped'):
                        outcome = 'skipped'
                    elif result.get('needs_v2_ui'):
                        outcome = 'waiting'
                return result
            except mod_runtime_v2.V2UIPause:
                outcome = 'waiting'
                raise
            except (mod_runtime_v2.LoopBreak, mod_runtime_v2.LoopContinue):
                raise
            except Exception:
                outcome = 'error'
                raise
            finally:
                finish(outcome)

        return run_step


def _play(engine: GameEngine, card: CardInstance, target: int, choice: dict) -> dict:
    if isinstance(engine, GameEngine2v2):
        result = engine.play_card(0, card.instance_id, target, choice)
    else:
        result = engine.play_card(0, card.instance_id, choice)
    pending = engine.pending_response
    if result.get('needs_response') and pending and pending.get('forced_wait'):
        result = engine.resolve_forced_response()
    return result


def run_test(request: dict) -> dict:
    if not isinstance(request, dict):
        raise ValueError('测试请求必须是对象')
    draft = mod_loader.load_v2_mod_from_data(request.get('mod'), allow_reserved_namespaces=True)
    if draft.errors:
        return {'success': False, 'errors': draft.errors, 'warnings': draft.warnings}

    shipped = [mod_loader.load_mod(str(path), resolve_assets=False)
               for path in sorted((ROOT / 'mods').glob('*.gtnmod'))
               if path.name != 'Formal Logic Reasoning.gtnmod']
    mods = [mod for mod in shipped if mod.manifest.id != draft.manifest.id] + [draft]
    loadout = build_v2_loadout(mods)
    if loadout.errors:
        return {'success': False, 'errors': loadout.errors, 'warnings': loadout.warnings}
    ports = SimpleNamespace(
        card_defs=lambda: CARD_DEFS, card_def_type=lambda: CardDef,
        normalize_card_flag=normalize_card_flag, normalize_card_flags=normalize_card_flags,
        apply_card_i18n_defaults=apply_card_i18n_defaults,
    )
    with patch.dict(CARD_DEFS), patch.object(mod_loader, 'load_all_mods', return_value=mods):
        registered = ModLoadoutRuntime(ports).register_v2_loadout_cards(loadout)
        return _run_play(request, loadout, registered)


def _run_play(request: dict, loadout, registered: list[str]) -> dict:
    engine_type = {'1v1': GameEngine, '2v2': GameEngine2v2}.get(request.get('mode', '1v1'))
    if engine_type is None:
        raise ValueError('测试模式必须是 1v1 或 2v2')
    engine = engine_type()
    engine.v2_loadout = loadout
    engine.allowed_card_ids = {ERROR_CARD_ID, *engine.BUILTIN_SETUP_CARD_IDS, *registered}
    engine.v2_tag_defs = loadout.registries['tags']
    engine.v2_status_defs = loadout.registries['statuses']
    engine.v2_opening_event_defs = loadout.registries['opening_events']
    engine.v2_ui_components = loadout.registries['ui_components']
    engine.v2_event_hooks = loadout.event_hooks
    engine.current_player = 0
    engine.round_num = 2
    engine.phase = 'action'
    random.seed(request.get('seed', 0))
    errors = []
    trace = RuleTrace(engine, errors)
    engine._log_mod_runtime_error = lambda op, error, *_args: errors.append(f'{op}: {error}')
    engine._trace_rule_step = trace.start

    def new_card(resource_id: str) -> CardInstance:
        resource = loadout.registries['cards'].get(resource_id) if isinstance(resource_id, str) else None
        if resource is None:
            raise ValueError(f'找不到卡牌定义 {resource_id!r}')
        return CardInstance(resource.get('legacy_id') or resource.get('runtime_id') or resource_id)

    rows = request.get('players', [])
    if not isinstance(rows, list) or len(rows) > len(engine.players):
        raise ValueError('初始玩家数量超出所选模式的席位')
    for player in engine.players:
        row = rows[player.player_id] if player.player_id < len(rows) else {}
        if not isinstance(row, dict) or row.keys() - {*_STATS, *PILE_ZONES}:
            raise ValueError('初始玩家仅接受生命、资源、状态层数及各牌区')
        player.elixir = player.magic = 10
        for stat in _STATS:
            if stat in row:
                if type(row[stat]) is not int or not 0 <= row[stat] <= 999:
                    raise ValueError(f'{stat} 必须是 0–999 的整数')
                setattr(player, stat, row[stat])
        for zone in PILE_ZONES:
            ids = row.get(zone, [])
            if not isinstance(ids, list) or len(ids) > 50:
                raise ValueError(f'{zone} 必须是最多 50 张牌的 ID 数组')
            setattr(player, zone, [new_card(resource_id) for resource_id in ids])

    card = new_card(request.get('card'))
    engine.players[0].hand.insert(0, card)
    choice = request.get('choice', {})
    enemy = 2 if engine_type is GameEngine2v2 else 1
    target = request.get('target', enemy if card.card_type == 'thorn' else 0)
    if type(target) is not int or not 0 <= target < len(engine.players) or not isinstance(choice, dict):
        raise ValueError('目标席位或出牌选项无效')
    turns = request.get('turns', 0)
    if type(turns) is not int or not 0 <= turns <= 8:
        raise ValueError('推进回合数必须是 0–8 的整数')
    choice = {**choice, 'target_player_id': target}
    before = _snapshot(engine)
    engine._begin_action_work_budget(100_000)
    try:
        with patch.object(mod_runtime_v2, 'run_v2_step', trace.wrap(mod_runtime_v2.run_v2_step)):
            result = _play(engine, card, target, choice)
            for _ in range(turns):
                if not result.get('success') or engine.game_over or any(getattr(engine, key, None) for key in _WAITING):
                    break
                result = engine.end_turn(engine.current_player)
    except ActionWorkBudgetExceeded:
        result = {'success': False, 'error': '结算超过测试步数上限'}
    finally:
        engine._end_action_work_budget()
    pending = [key for key in _WAITING if getattr(engine, key, None)]
    if result.get('error'):
        errors.append(result['error'])
    return {'success': result.get('success', False) and not errors, 'errors': errors,
            'warnings': loadout.warnings, 'pending': pending, 'before': before, 'after': _snapshot(engine),
            'scheduled': _scheduled(engine), 'trace': trace.rows, 'trace_truncated': trace.truncated,
            'log': [strip_card_log_markers(line) for line in engine.log]}


def _deny_side_effects(event: str, args: tuple) -> None:
    write_flags = os.O_WRONLY | os.O_RDWR | os.O_CREAT | os.O_TRUNC | os.O_APPEND
    if event == 'open' and int(args[2] or 0) & write_flags:
        raise PermissionError('测试引擎禁止写入文件')
    if event.startswith(('socket.', 'sqlite3.', 'subprocess.')) or event in {
        'os.remove', 'os.rename', 'os.rmdir', 'os.mkdir', 'os.system', 'os.exec', 'os.posix_spawn',
    }:
        raise PermissionError('测试引擎禁止访问外部服务或修改文件')


def main() -> None:
    sys.dont_write_bytecode = True
    sys.addaudithook(_deny_side_effects)
    try:
        raw = sys.stdin.buffer.read(_MAX_INPUT_BYTES + 1)
        if len(raw) > _MAX_INPUT_BYTES:
            raise ValueError('测试请求超过 2 MiB')
        output = run_test(json.loads(raw))
    except (ValueError, TypeError) as error:
        output = {'success': False, 'errors': [str(error)]}
    print(json.dumps(output, ensure_ascii=False))


if __name__ == '__main__':
    main()
