"""Run a synthetic declarative Mod through the actual 1v1 rule engine."""

from __future__ import annotations

from contextlib import ExitStack
from itertools import count
import random
import re
from typing import TYPE_CHECKING, Any
from unittest.mock import patch
import uuid

from engine_rules_fixture import load_shipped_rules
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


def mod_v2(trace: Trace) -> dict[str, Any]:
    import mod_loader
    import mod_runtime_v2
    from game_engine import GameEngine

    package = _package()
    source = 'synthetic-content-fixture'
    for step, bad, message in (
        ('reject-format-v1', {**package, 'format_version': 1}, 'format_version 必须为 2'),
        ('reject-api-v3', {**package, 'manifest': {**package['manifest'], 'api_version': '3.0'}},
         'manifest.api_version 必须兼容 2.x'),
    ):
        invalid = mod_loader.load_mod_from_data(bad, source=source, allow_scripts=False)
        assert any(message in error for error in invalid.errors), (step, invalid.errors)
        trace.add(step, bad, errors=invalid.errors)

    loaded = mod_loader.load_mod_from_data(package, source=source, allow_scripts=False)
    assert not loaded.errors, loaded.errors
    assert re.fullmatch(r'[0-9a-f]{64}', loaded.content_hash)
    with ExitStack() as stack:
        rules = load_shipped_rules(stack, extra_mod=loaded, extra_data={'data': package, 'public_url': source})
        loadout = rules.loadout
        assert loadout.ok and CARD in rules.allowed_card_ids
        assert loadout.mod_hashes[MOD_ID] == loaded.content_hash
        assert re.fullmatch(r'[0-9a-f]{64}', loadout.loadout_hash)
        trace.add('initialize', package, mod={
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

        stack.callback(random.setstate, random.getstate())
        random.seed(MOD_SEED)
        stack.enter_context(patch.object(mod_runtime_v2, 'uuid', actor_ids))
        stack.enter_context(patch.object(mod_runtime_v2, 'random', _Override(random, randint=observed_randint)))
        engine = GameEngine()
        rules.apply(engine)
        _play(trace, engine, rolls)
    return {
        'format': loaded.format_version, 'api': loaded.manifest.api_version,
        'mod_version': loaded.manifest.version, 'package_hash': loaded.content_hash,
        'loadout_hash': loadout.loadout_hash, 'confirmed_damage': rolls[0], 'cancelled_damage': 0,
    }


def _play(trace: Trace, engine: Any, rolls: list[int]) -> None:
    def step(label, command, action):
        result = action()
        views = [engine.get_public_state(seat) for seat in (0, 1)]
        trace.add(label, command, result=result, seats=views)
        return result, views

    engine.draft_picks = [[CARD] * 15 for _ in engine.players]
    started, state0 = step('start', {'drafts': engine.draft_picks},
                           lambda: engine.start_game(skip_pregame_validation=True, mulligan=False))
    assert started and engine.phase == 'action'
    first = engine.current_player
    other = 1 - first

    def play(seat: int, before: list) -> tuple[str, list]:
        own = before[seat]['you']
        card = next(card for card in own['hand'] if card['def_id'] == CARD)
        instance_id = card['instance_id']
        choice = {'target_player_id': 1 - seat}
        result, views = step(f'play-seat-{seat}', {'seat': seat, 'card': instance_id, 'choice': choice},
                             lambda: engine.play_card(seat, instance_id, choice))
        assert result['success'], result
        pending = engine.pending_v2_ui
        request_id = pending['request_id']
        assert pending['player_id'] == seat and pending['card']['instance_id'] == instance_id
        assert pending['component']['id'] == WINDOW and [(item['id'], item['role'])
               for item in pending['component']['buttons']] == [('ok', 'confirm'), ('cancel', 'cancel')]
        assert views[seat]['pending_v2_ui']['request_id'] == request_id
        assert views[1 - seat]['pending_v2_ui'] is None
        assert views[seat]['you']['custom_statuses'][MARK] == own['custom_statuses'].get(MARK, 0) + 1
        assert views[seat]['you']['elixir'] == own['elixir'] - 1
        assert views[1 - seat]['you']['health'] == before[1 - seat]['you']['health']
        assert PREFIX_LOG in views[seat]['log']
        assert CONFIRM_LOG not in views[seat]['log'][len(before[seat]['log']):]
        return request_id, views

    def respond(label, seat, request_id, button):
        response = {'button': button, 'values': {}}
        result, views = step(label, {'seat': seat, 'request_id': request_id, **response},
                             lambda: engine.handle_v2_ui_response(seat, request_id, response))
        assert result['success'], result
        assert engine.pending_v2_ui is None and views[seat]['pending_v2_ui'] is None
        return views

    confirm_id, paused0 = play(first, state0)
    assert rolls == [], '挂起前不得执行后续伤害步骤'
    after0 = respond('confirm', first, confirm_id, 'ok')
    assert len(rolls) == 1 and 3 <= rolls[0] <= 5
    assert after0[other]['you']['health'] == paused0[other]['you']['health'] - rolls[0]
    assert after0[first]['log'].count(CONFIRM_LOG) == 1
    handoff, state1 = step('pass', {'seat': first}, lambda: engine.end_turn(first))
    assert handoff['success'] and state1[other]['current_player'] == other

    cancel_id, paused1 = play(other, state1)
    assert confirm_id != cancel_id
    after1 = respond('cancel', other, cancel_id, 'cancel')
    assert len(rolls) == 1 and after1[first]['you']['health'] == paused1[first]['you']['health']
    assert after1[other]['log'].count(CANCEL_LOG) == 1 and after1[other]['log'].count(CONFIRM_LOG) == 1

    resynced, views = step('sync', {'seat': other}, lambda: engine.get_public_state(other))
    assert resynced['log'] == views[other]['log']
    assert resynced['you']['health'] == after1[other]['you']['health']
