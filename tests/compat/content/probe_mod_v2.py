"""通过训练 Worker 的 Python 入口执行自写、无脚本的声明式 Mod。"""

from __future__ import annotations

from itertools import count
import json
import random
import re
from typing import TYPE_CHECKING, Any
from unittest.mock import patch
import uuid

from probe_story import _Override

if TYPE_CHECKING:
    from compare_content import Trace


MOD_ID = 's0_content'
CARD = f'{MOD_ID}:signal'
MARK = f'{MOD_ID}:mark'
WINDOW = f'{MOD_ID}:confirm'
MOD_SEED = 23591
PREFIX_LOG = 'S0 模组：请求确认'
CONFIRM_LOG = 'S0 模组：确认已继续'
CANCEL_LOG = 'S0 模组：取消分支'


def _package() -> dict[str, Any]:
    return {
        'format_version': 2,
        'manifest': {
            'id': MOD_ID, 'name': 'Synthetic content probe', 'version': '1.3.0',
            'api_version': '2.0',
            'capabilities': ['cards', 'statuses', 'logic.basic', 'ui_components', 'ui.modal'],
        },
        'registries': {
            'cards': [{
                'id': CARD, 'name_cn': '夹具信号', 'type': 'bloom', 'cost_e': 1, 'count': 3,
                'effect_text': '添加一层标记，确认时造成 3–5 点伤害。',
                'events': {'on_play': {'steps': [
                    {'op': 'status_op', 'action': 'add', 'status': MARK, 'amount': 1, 'target': 'source'},
                    {'op': 'log', 'message': PREFIX_LOG},
                    {'op': 'request_ui', 'component': WINDOW,
                     'on_cancel': [{'op': 'log', 'message': CANCEL_LOG}]},
                    {'op': 'deal_damage', 'target': 'target',
                     'amount': {'op': 'random', 'min': 3, 'max': 5}},
                    {'op': 'log', 'message': CONFIRM_LOG},
                ]}},
            }],
            'statuses': [{'id': MARK, 'name_cn': '夹具标记'}],
            'tags': [], 'opening_events': [],
            'ui_components': [{
                'id': WINDOW, 'type': 'confirm', 'title': '继续结算？',
                'controls': [], 'buttons': [
                    {'id': 'ok', 'role': 'confirm', 'text': '确认'},
                    {'id': 'cancel', 'role': 'cancel', 'text': '取消'},
                ],
            }],
        },
        'patches': [], 'compatibility': [], 'event_hooks': [],
    }


def _config(package: dict[str, Any]) -> dict[str, Any]:
    return {'community_mod_data': [{'data': package, 'public_url': 'synthetic-content-fixture'}]}


def mod_v2(trace: Trace) -> dict[str, Any]:
    import mod_loader
    import mod_runtime_v2
    import solo_local_runner as runner

    package = _package()
    for step, bad, message in (
        ('reject-format-v1', {**package, 'format_version': 1}, 'format_version 必须为 2'),
        ('reject-api-v3', {**package, 'manifest': {**package['manifest'], 'api_version': '3.0'}},
         'manifest.api_version 必须兼容 2.x'),
    ):
        try:
            runner.initialize(json.dumps(_config(bad), ensure_ascii=False))
        except ValueError as exc:
            assert message in str(exc), str(exc)
            trace.add(step, _config(bad), error=str(exc))
        else:
            raise AssertionError(f'错误版本未被真实 Worker 初始化拒绝：{step}')

    config = _config(package)
    initialized = json.loads(runner.initialize(json.dumps(config, ensure_ascii=False)))
    loaded = mod_loader.load_mod_from_data(package, source='synthetic-content-fixture', allow_scripts=False)
    loadout = runner.initialize.v2_loadout
    assert initialized['success'] and loadout.ok and CARD in runner.initialize.allowed_card_ids
    assert not loaded.errors, loaded.errors
    assert re.fullmatch(r'[0-9a-f]{64}', loaded.content_hash)
    assert loadout.mod_hashes[MOD_ID] == loaded.content_hash
    assert re.fullmatch(r'[0-9a-f]{64}', loadout.loadout_hash)
    trace.add('initialize', config, response=initialized, mod={
        'format_version': loaded.format_version, 'manifest': loaded.manifest.to_dict(),
        'warnings': loaded.warnings, 'load_order': loadout.load_order,
        'package_hashes': loadout.mod_hashes, 'loadout_hash': loadout.loadout_hash,
    })

    serial = count(1)
    actor_ids = _Override(uuid, uuid4=lambda: uuid.UUID(int=next(serial) << 80))
    roll_source = random.Random(MOD_SEED)
    rolls: list[int] = []

    def observed_randint(lo: int, hi: int) -> int:
        result = roll_source.randint(lo, hi)
        rolls.append(result)
        trace.rng.append(['mod_runtime_v2', 'randint', lo, hi, result])
        return result

    with patch.object(runner, 'uuid', actor_ids), patch.object(mod_runtime_v2, 'uuid', actor_ids), \
            patch.object(mod_runtime_v2, 'random', _Override(random, randint=observed_randint)):
        _play(trace, runner, rolls)
    return {
        'format': loaded.format_version, 'api': loaded.manifest.api_version,
        'mod_version': loaded.manifest.version, 'package_hash': loaded.content_hash,
        'loadout_hash': loadout.loadout_hash, 'confirmed_damage': rolls[0], 'cancelled_damage': 0,
    }


def _play(trace: Trace, runner: Any, rolls: list[int]) -> None:
    def dispatch(step: str, event: str, payload: dict[str, Any]) -> tuple[dict, list]:
        batch = json.loads(runner.dispatch(event, json.dumps(payload, ensure_ascii=False)))['events']
        assert not any(name == 'server_error' for name, _ in batch), (step, batch)
        views = [runner._ENGINE.get_public_state(seat) for seat in (0, 1)]
        trace.add(step, {'event': event, 'payload': payload}, events=batch, seats=views)
        return dict(batch), views

    started, state0 = dispatch('start', 'solo_start', {'deck0': [CARD] * 15, 'deck1': [CARD] * 15})
    assert started['game_phase']['phase'] == 'playing'
    assert started['solo_state']['current_player'] == 0

    def play(seat: int, before: list) -> tuple[str, list]:
        own = before[seat]['you']
        card = next(card for card in own['hand'] if card['def_id'] == CARD)
        result, views = dispatch(f'play-seat-{seat}', 'solo_play_card', {
            'card_instance_id': card['instance_id'], 'target_player_id': 1 - seat,
        })
        pending = result['v2_ui_request']
        request_id = pending['request_id']
        assert pending['player_id'] == seat and pending['card']['instance_id'] == card['instance_id']
        assert pending['component']['id'] == WINDOW and [(item['id'], item['role'])
               for item in pending['component']['buttons']] == [('ok', 'confirm'), ('cancel', 'cancel')]
        assert views[seat]['pending_v2_ui']['request_id'] == request_id
        assert views[1 - seat]['pending_v2_ui'] is None
        assert views[seat]['you']['custom_statuses'][MARK] == own['custom_statuses'].get(MARK, 0) + 1
        assert views[seat]['you']['elixir'] == own['elixir'] - 1
        assert views[1 - seat]['you']['health'] == before[1 - seat]['you']['health']
        assert PREFIX_LOG in views[seat]['log'] and not any(CONFIRM_LOG == line for line in views[seat]['log'][len(before[seat]['log']):])
        return request_id, views

    confirm_id, paused0 = play(0, state0)
    assert rolls == [], '挂起前不得执行后续伤害步骤'
    confirmed, after0 = dispatch('confirm', 'solo_v2_ui_response', {
        'request_id': confirm_id, 'button': 'ok', 'values': {},
    })
    assert 'v2_ui_request' not in confirmed and after0[0]['pending_v2_ui'] is None
    assert len(rolls) == 1 and 3 <= rolls[0] <= 5
    assert after0[1]['you']['health'] == paused0[1]['you']['health'] - rolls[0]
    assert after0[0]['log'].count(CONFIRM_LOG) == 1
    handoff, state1 = dispatch('pass', 'solo_end_turn', {})
    assert handoff['solo_state']['current_player'] == 1

    cancel_id, paused1 = play(1, state1)
    assert confirm_id != cancel_id
    cancelled, after1 = dispatch('cancel', 'solo_v2_ui_response', {
        'request_id': cancel_id, 'button': 'cancel', 'values': {},
    })
    assert 'v2_ui_request' not in cancelled and after1[1]['pending_v2_ui'] is None
    assert len(rolls) == 1 and after1[0]['you']['health'] == paused1[0]['you']['health']
    assert after1[1]['log'].count(CANCEL_LOG) == 1 and after1[1]['log'].count(CONFIRM_LOG) == 1

    resynced, views = dispatch('sync', 'request_game_state', {})
    assert resynced['solo_state']['log'] == views[1]['log']
    assert resynced['solo_state']['you']['health'] == after1[1]['you']['health']
