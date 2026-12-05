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

from cards import CARD_DEFS, ERROR_CARD_ID, CardInstance
from game_engine import GameEngine
from game_engine_2v2 import GameEngine2v2
from gtn.application.automatic_counter import settle_automatic_counter
from gtn.application.mod_loadout_runtime import ModLoadoutRuntime
from gtn.content.card_i18n import apply_card_i18n_defaults
from gtn.infrastructure.runtime_budget import ActionWorkBudgetExceeded
from gtn.rules.battle_log import strip_card_log_markers
from gtn.rules.card_declarations import card_resource_id, registered_card_record_id
from gtn.rules.match_opening import OFFICIAL_OPENING_EVENT_PICKS, _apply_opening_events
import mod_loader
import mod_runtime_v2
from mod_loadout_v2 import build_v2_loadout
from mod_spec_v2 import PILE_ZONES


_MAX_INPUT_BYTES = 2 * 1024 * 1024
_STATS = ('health', 'elixir', 'magic', 'armor', 'poison', 'fire', 'blind', 'foresight')
_WAITING = ('pending_choice', 'pending_response', 'pending_ally_request', 'pending_v2_ui')
_MAX_REPLAY_ACTIONS = 32
_TRACE_MAX_ROWS = 200
_TRACE_MAX_BYTES = 256 * 1024


def _snapshot(engine: GameEngine) -> list[dict]:
    return [{
        'seat': player.player_id,
        **{stat: getattr(player, stat) for stat in _STATS},
        'statuses': player.visible_statuses(),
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
            'statuses': player.visible_statuses(),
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
            raw_op = step.get('op') if isinstance(step, dict) else ''
            op = raw_op if isinstance(raw_op, str) else ''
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


def _pending(engine: GameEngine) -> list[str]:
    return [key for key in _WAITING if getattr(engine, key, None)]


def _play(engine: GameEngine, seat: int, card: CardInstance, target: int, choice: dict) -> dict:
    choice = {**choice, 'target_player_id': target}
    if isinstance(engine, GameEngine2v2):
        return engine.play_card(seat, card.instance_id, target, choice)
    return engine.play_card(seat, card.instance_id, choice)


def _settle_automatic_responses(engine: GameEngine, result: dict) -> dict:
    mode = '2v2' if isinstance(engine, GameEngine2v2) else '1v1'
    while result.get('success') and engine.pending_response:
        automatic = settle_automatic_counter(engine, mode)
        if automatic is not None:
            if not automatic.get('success'):
                break
            engine._consume_action_work(250)
            result = automatic
        elif engine.pending_response.get('forced_wait'):
            result = engine.resolve_forced_response()
        else:
            break
    return result


def _seat(engine: GameEngine, value: int) -> int:
    if type(value) is not int or not 0 <= value < len(engine.players):
        raise ValueError(f'不存在的测试席位 {value!r}')
    return value


def _card_at(engine: GameEngine, ref: dict, default_seat: int) -> CardInstance:
    if not isinstance(ref, dict):
        raise ValueError('选牌位置必须是 {seat, zone, index} 对象')
    seat = _seat(engine, ref.get('seat', default_seat))
    zone = ref.get('zone', 'hand')
    if zone not in (*PILE_ZONES, 'equipment'):
        raise ValueError(f'未知测试牌区 {zone!r}')
    pile = getattr(engine.players[seat], zone)
    index = ref.get('index')
    if type(index) is not int or not 0 <= index < len(pile):
        raise ValueError(f'席位 {seat} 的 {zone} 中没有索引 {index!r}')
    item = pile[index]
    return item.card_instance if zone == 'equipment' else item


def _action(engine: GameEngine, step: dict, seat: int) -> dict:
    kind = step.get('action')
    value = step.get('input', {})
    if not isinstance(value, dict):
        raise ValueError('测试操作的 input 必须是对象')
    if kind == 'end_turn':
        return engine.end_turn(seat)
    if kind == 'play':
        card = _card_at(engine, {'index': step.get('index')}, seat)
        target = _seat(engine, step.get('target', seat))
        return _play(engine, seat, card, target, value)
    if kind == 'choice':
        choice = dict(value)
        if 'select' in step:
            refs = step['select']
            if isinstance(refs, list):
                choice['target_instance_ids'] = [_card_at(engine, ref, seat).instance_id for ref in refs]
            else:
                choice['target_instance_id'] = _card_at(engine, refs, seat).instance_id
        return engine.resolve_choice(seat, choice)
    if kind == 'response':
        index = step.get('index')
        card_id = _card_at(engine, {'index': index}, seat).instance_id if index is not None else None
        return engine.handle_response(seat, card_id)
    if kind == 'ui':
        request_id = (engine.pending_v2_ui or {}).get('request_id', '')
        return engine.handle_v2_ui_response(seat, request_id, value)
    if kind == 'ally_consent' and isinstance(engine, GameEngine2v2):
        accept = step.get('accept')
        if type(accept) is not bool:
            raise ValueError('队友同意操作需要布尔值 accept')
        return engine.handle_ally_consent(seat, accept)
    raise ValueError(f'所选模式不支持测试操作 {kind!r}')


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
    loadout = build_v2_loadout(mods, known_card_ids=())
    if loadout.errors:
        return {'success': False, 'errors': loadout.errors, 'warnings': loadout.warnings}
    ports = SimpleNamespace(
        card_defs=lambda: CARD_DEFS,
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
        if not isinstance(resource_id, str) or resource_id not in loadout.registries['cards']:
            raise ValueError(f'找不到卡牌定义 {resource_id!r}')
        def_id = registered_card_record_id(resource_id)
        if def_id is None:
            raise ValueError(f'找不到卡牌定义 {resource_id!r}')
        return CardInstance(def_id)

    rows = request.get('players', [])
    if not isinstance(rows, list) or len(rows) > len(engine.players):
        raise ValueError('初始玩家数量超出所选模式的席位')
    for player in engine.players:
        row = rows[player.player_id] if player.player_id < len(rows) else {}
        if not isinstance(row, dict) or row.keys() - {*_STATS, *PILE_ZONES, 'opening_event'}:
            raise ValueError('初始玩家仅接受生命、资源、状态层数、各牌区及开局事件')
        if 'opening_event' in row:
            event_id = row['opening_event']
            if not isinstance(event_id, str) or (
                event_id not in OFFICIAL_OPENING_EVENT_PICKS and event_id not in engine.v2_opening_event_defs
            ):
                raise ValueError(f"players[{player.player_id}].opening_event 找不到开局事件 {event_id!r}")
            engine.opening_event_picks[player.player_id] = OFFICIAL_OPENING_EVENT_PICKS.get(event_id, event_id)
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
    actions = request.get('actions', [])
    if (not isinstance(actions, list) or len(actions) > _MAX_REPLAY_ACTIONS
            or any(not isinstance(step, dict) for step in actions)):
        raise ValueError(f'actions 必须是最多 {_MAX_REPLAY_ACTIONS} 个操作对象的数组')
    before = _snapshot(engine)
    replay = []
    engine._begin_action_work_budget(100_000)
    try:
        with patch.object(mod_runtime_v2, 'run_v2_step', trace.wrap(mod_runtime_v2.run_v2_step)):
            if any(pick is not None for pick in engine.opening_event_picks):
                _apply_opening_events(engine, builtin=True)
                _apply_opening_events(engine, builtin=False)
            result = {'success': True} if _pending(engine) else _settle_automatic_responses(
                engine, _play(engine, 0, card, target, choice),
            )
            for step in actions:
                if not result.get('success') or engine.game_over:
                    break
                seat = _seat(engine, step.get('seat', engine.current_player))
                result = _settle_automatic_responses(engine, _action(engine, step, seat))
                replay.append({'action': step.get('action'), 'seat': seat, 'success': result.get('success'),
                               'pending': _pending(engine), 'last_step': len(trace.rows)})
            for _ in range(turns):
                if not result.get('success') or engine.game_over or _pending(engine):
                    break
                result = _settle_automatic_responses(engine, engine.end_turn(engine.current_player))
    except ActionWorkBudgetExceeded:
        result = {'success': False, 'error': '结算超过测试步数上限'}
    finally:
        engine._end_action_work_budget()
    if result.get('error'):
        errors.append(result['error'])
    return {'success': result.get('success', False) and not errors, 'errors': errors,
            'warnings': loadout.warnings, 'pending': _pending(engine), 'replay': replay,
            'before': before, 'after': _snapshot(engine),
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
