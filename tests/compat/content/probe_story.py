"""公开故事 HTTP 和下游协作规则：同一行为脚本分别驱动两套代码。"""

from __future__ import annotations

from contextlib import closing, contextmanager
from copy import deepcopy
from datetime import datetime, timezone
import hashlib
from importlib import import_module
import json
import os
from pathlib import Path
import random
from typing import TYPE_CHECKING, Any, Iterator
from unittest.mock import patch

from story_source_layout import StoryRuleLayout

if TYPE_CHECKING:
    from compare_content import Trace


FIXTURE_TIME = datetime(2026, 11, 1, 0, 0, tzinfo=timezone.utc)
SOLO_SEED, SOLO_ID = '6b' * 16, '8a' * 16
COOP_SEED = 's0-coop-garden-v1'
LEGACY_CONTENT = 'story-redesign-8'


class _Override:
    def __init__(self, original: Any, **overrides: Any) -> None:
        self._original = original
        self.__dict__.update(overrides)

    def __getattr__(self, name: str) -> Any:
        return getattr(self._original, name)


def _clock_iso() -> str:
    return FIXTURE_TIME.isoformat().replace('+00:00', 'Z')


@contextmanager
def _account_client() -> Iterator[tuple[Any, Any, Any, int]]:
    import db

    assert Path(db.DB_PATH).resolve() == Path.cwd() / 'fixture.sqlite3'
    with patch.object(db, 'utc_now_dt', lambda: FIXTURE_TIME), patch.object(db, 'utc_now', _clock_iso):
        import app as gtn

        assert gtn.DB_AVAILABLE, gtn.DB_INIT_ERROR
        gtn.app.config['TESTING'] = True
        user, error = db.create_user('ContentOracle', 'Fixture-Password9!')
        assert user and error is None, error
        client = gtn.app.test_client()
        # 注入合成账号的普通登录态；公开路由照常走认证、SQLite 和现行门禁。
        with client.session_transaction() as session:
            session['user_id'] = user['id']
            session['username'] = user['username']
            session['password_changed_at'] = user.get('password_changed_at') or ''
        yield gtn, db, client, int(user['id'])


def _request(trace: Trace, client: Any, step: str, method: str, path: str,
             *, expected: int = 200, payload: Any = None, etag: str | None = None,
             catalog: bool = False) -> Any:
    headers = {} if etag is None else {'If-None-Match': etag}
    response = client.open(path, method=method, json=payload, headers=headers)
    assert response.status_code == expected, (step, response.status_code, response.get_json())
    body = response.get_json() if expected != 304 else response.get_data(as_text=True)
    response_etag = response.headers.get('ETag')
    observed = body
    if catalog:
        content = body['content']
        # 目录大；保留版本、账户侧字段和规范 JSON 的全文摘要，不截断数组顺序。
        encoded = json.dumps(content, ensure_ascii=False, sort_keys=True, separators=(',', ':')).encode('utf-8')
        observed = {**body, 'content': {
            'sha256': hashlib.sha256(encoded).hexdigest(), 'keys': sorted(content),
        }}
    cache = {key: response.headers[key] for key in ('ETag', 'Cache-Control') if key in response.headers}
    trace.add(step, {'method': method, 'path': path, 'payload': payload, 'headers': headers},
              status=response.status_code, body=observed, cache=cache)
    return body, response_etag


def _record_random(trace: Trace, source: str) -> Any:
    class RecordedRandom(random.Random):
        def __init__(self, seed: int) -> None:
            self.stream = str(seed)
            trace.rng.append([source, 'Random', self.stream])
            super().__init__(seed)

        def random(self) -> float:
            value = super().random()
            trace.rng.append([source, self.stream, 'random', value])
            return value

        def getrandbits(self, count: int) -> int:
            value = super().getrandbits(count)
            trace.rng.append([source, self.stream, 'getrandbits', count, value])
            return value

    return _Override(random, Random=RecordedRandom)


def story_solo(trace: Trace, *, rule_layout: StoryRuleLayout) -> dict[str, Any]:
    with _account_client() as (gtn, db, client, user_id):
        story_engine = import_module(rule_layout['story_engine'][0])
        story_mode = import_module(rule_layout['story_mode'][0])

        with patch.object(story_engine, 'random', _record_random(trace, 'story_engine')), \
                patch.object(story_mode, 'random', _record_random(trace, 'story_mode')):
            return _solo_journey(trace, gtn, db, client, user_id)


def _solo_journey(trace: Trace, gtn: Any, db: Any, client: Any, user_id: int) -> dict[str, Any]:
    catalog, etag = _request(trace, client, 'catalog', 'GET', '/api/story/content', catalog=True)
    assert catalog['success'] and etag
    cached, same_etag = _request(trace, client, 'catalog-unchanged', 'GET', '/api/story/content',
                                 expected=304, etag=etag)
    assert cached == '' and same_etag == etag
    with patch.object(gtn, 'secrets', _Override(gtn.secrets, token_hex=lambda length: SOLO_SEED)), \
            patch.object(db, 'secrets', _Override(db.secrets, token_hex=lambda length: SOLO_ID)):
        created, _ = _request(trace, client, 'create', 'POST', '/api/story/run',
                              payload={'character_id': 'common_flower'})
    run = created['run']
    assert created['created'] and run['compatible'] and run['seed'] == SOLO_SEED and run['id'] == SOLO_ID
    assert run['state_version'] == 1 and run['state']['phase'] == 'journey_setup'
    assert run['content_version'] == catalog['content_version'] == run['state']['content_version']
    assert not run['state']['dev_mode']
    action_ids = []

    def action(name: str, payload: dict[str, Any], *, step: str | None = None,
               expected: int = 200, code: str | None = None,
               action_id: str | None = None, state_version: int | None = None) -> Any:
        nonlocal run
        action_id = action_id or f's0-solo-{step or name}'
        version = run['state_version'] if state_version is None else state_version
        response, _ = _request(trace, client, step or name, 'POST', '/api/story/run/action',
                               expected=expected, payload={
                                   'run_id': SOLO_ID, 'action_id': action_id, 'action_type': name,
                                   'payload': payload, 'state_version': version,
                               })
        if code:
            assert response['code'] == code, response
            assert response['run']['state_version'] == run['state_version']
        elif response['duplicate']:
            assert response['events'] == [] and response['run'] == run
        else:
            assert response['success'] and response['events'], step or name
            assert response['run']['state_version'] == run['state_version'] + 1
            run = response['run']
            action_ids.append(action_id)
        return response

    params = {'biome': 'garden', 'difficulty': 'normal', 'mode': 'standard'}
    action('start_journey', params)
    action('start_journey', params, step='duplicate-start', action_id='s0-solo-start_journey',
           state_version=1)
    assert run['state']['phase'] == 'blessing'
    blessing = run['state']['blessing_options'][0]
    starter = run['state']['player']['deck'][0]
    action('choose_blessing', {'blessing_id': blessing, 'card_instance_id': starter['instance_id']},
           step='stale-revision', expected=409, code='STATE_VERSION_OLD', state_version=1)
    action('choose_blessing', {'blessing_id': blessing, 'card_instance_id': starter['instance_id']})
    assert run['state']['phase'] == 'map', (blessing, run['state']['phase'])
    node = next(n for floor in run['state']['map']['floors'] for n in floor['nodes']
                if n['type'] == 'combat' and n['status'] == 'available')
    node_id = node['id']
    action('enter_node', {'node_id': node_id})
    assert run['state']['phase'] == 'combat'
    if run['state']['combat'].get('opening_redraw_pending'):
        action('opening_redraw', {'selected_card_ids': []})
    combat = run['state']['combat']
    basic = next(card for card in combat['hand'] if card['def_id'] == 'basic')
    enemy = next(enemy for enemy in combat['enemies'] if enemy['health'] > 0)
    hit = action('play_card', {'card_instance_id': basic['instance_id'], 'target_id': enemy['id']})
    assert basic['instance_id'] not in [card['instance_id'] for card in run['state']['combat']['hand']]
    enemy_after = next(row for row in run['state']['combat']['enemies'] if row['id'] == enemy['id'])
    assert enemy_after['health'] < enemy['health'] or enemy_after.get('shield', 0) < enemy.get('shield', 0)
    end = action('end_turn', {})
    synced, _ = _request(trace, client, 'reload-checkpoint', 'GET', '/api/story/run')
    assert synced['run'] == run and run['state']['recovery_checkpoint']['kind'] == 'combat_progress'
    receipt_query = (
        'SELECT sequence, action_id, action_type, payload_json, created_at '
        'FROM story_run_actions WHERE run_id = ? ORDER BY sequence'
    )
    run_query = 'SELECT * FROM story_runs WHERE id = ?'
    bank = db.get_story_bank(user_id)
    with closing(db.get_db_connection()) as conn:
        rows = [dict(row) for row in conn.execute(receipt_query, (SOLO_ID,))]
        assert [row['action_id'] for row in rows] == action_ids
        trace.add('sqlite-receipts', {'run_id': SOLO_ID}, actions=rows, event_bank=bank)
        # 启动后放入合成旧标记，仅测读/动作兼容分支；不是启动迁移用例。
        legacy_state = {**run['state'], 'content_version': LEGACY_CONTENT}
        cursor = conn.execute('UPDATE story_runs SET content_version = ?, state_json = ? WHERE id = ?',
                              (LEGACY_CONTENT, json.dumps(legacy_state), SOLO_ID))
        assert cursor.rowcount == 1
        conn.commit()
        legacy_row = tuple(conn.execute(run_query, (SOLO_ID,)).fetchone())
    legacy, _ = _request(trace, client, 'read-legacy-version', 'GET', '/api/story/run')
    assert legacy['run']['compatible'] is False and legacy['run']['content_version'] == LEGACY_CONTENT
    assert legacy['run']['expected_content_version'] == catalog['content_version']
    action('end_turn', {}, step='reject-legacy-version', expected=409, code='STORY_CONTENT_VERSION_OLD')
    assert db.get_story_run_action(user_id, SOLO_ID, 's0-solo-reject-legacy-version') is None
    with closing(db.get_db_connection()) as conn:
        assert tuple(conn.execute(run_query, (SOLO_ID,)).fetchone()) == legacy_row
        assert [dict(row) for row in conn.execute(receipt_query, (SOLO_ID,))] == rows
    assert db.get_story_bank(user_id) == bank
    return {
        'content_version': catalog['content_version'], 'schema_version': run['state']['schema_version'],
        'rules_version': run['state']['rules_version'], 'blessing': blessing, 'node': node_id, 'play_events': [e['type'] for e in hit['events']],
        'end_events': len(end['events']), 'accepted_actions': len(rows), 'legacy': LEGACY_CONTENT,
        'rng_calls': sum(len(step['rng']) for step in trace.steps),
    }


def coop_public(trace: Trace) -> dict[str, Any]:
    with _account_client() as (_, db, client, _):
        for method, suffix, payload in (
            ('GET', 'bootstrap', None), ('GET', 'party', None),
            ('POST', 'party', {'max_players': 2}), ('POST', 'party/start', {}),
        ):
            response, _ = _request(trace, client, f'{method}-{suffix}', method,
                                   f'/api/story/coop/{suffix}', expected=410, payload=payload)
            assert response['code'] == 'COOP_STORY_REMOVED' and response['success'] is False
        with closing(db.get_db_connection()) as conn:
            parties = conn.execute('SELECT count(*) FROM story_coop_parties').fetchone()[0]
            runs = conn.execute('SELECT count(*) FROM story_coop_runs').fetchone()[0]
    assert (parties, runs) == (0, 0)
    trace.add('no-coop-write', counts={'parties': parties, 'runs': runs})
    return {'http': 410, 'code': 'COOP_STORY_REMOVED', 'parties': parties, 'runs': runs}


def coop_engine(
    trace: Trace, *, live_module: str, state_module: str, combat_module: str, rule_layout: StoryRuleLayout,
) -> dict[str, Any]:
    coop = import_module(state_module)
    combat_rules = import_module(combat_module)
    live = import_module(live_module)
    story_mode = import_module(rule_layout['story_mode'][0])

    def observed_sha256(data: bytes = b'', **kwargs: Any) -> Any:
        digest = hashlib.sha256(data, **kwargs)
        if data.startswith(f'{COOP_SEED}|'.encode()):
            trace.rng.append(['coop-sha256', data.decode(), digest.hexdigest()])
        return digest

    hooks = _Override(hashlib, sha256=observed_sha256)
    with patch.object(live, 'hashlib', hooks), patch.object(combat_rules, 'hashlib', hooks), \
            patch.object(story_mode, 'random', _record_random(trace, 'story_mode')):
        return _coop_journey(trace, coop, combat_rules, live)


def _coop_journey(trace: Trace, coop: Any, combat_rules: Any, live: Any) -> dict[str, Any]:
    users = (21, 22)
    members = [{'user_id': uid, 'username': f'ContentCoop{uid}', 'display_name': f'Seat {seat}',
                'seat': seat, 'party_role': 'leader' if seat == 0 else 'member',
                'membership_status': 'active'} for seat, uid in enumerate(users)]
    difficulties = ['normal']  # 夹具只提供两席共有的普通难度。
    state = live.prepare_coop_stage1_setup(coop.build_initial_coop_story_state(
        COOP_SEED, members, max_players=2, character_id='common_flower'),
        available_difficulties=difficulties)

    def snapshot(step: str, command: Any, events: list, receipt: Any = None) -> None:
        views = [live.project_coop_state_for_viewer(state, authenticated_user_id=uid) for uid in users]
        projected = live.project_coop_events(events)
        assert [view['viewer_seat'] for view in views] == [0, 1]
        assert all(view['action_sequence'] == state['coordination']['action_sequence'] for view in views)
        if state['phase'] == 'map':
            votes = state['coordination']['map_vote']['votes_by_seat']
            for seat, view in enumerate(views):
                assert view['map_vote']['viewer_node_id'] == votes.get(str(seat))
                assert view['map_vote']['seats'] == [
                    {'seat': index, 'submitted': str(index) in votes} for index in range(2)
                ]
        elif state['phase'] == 'reward':
            rewards = state['rewards_by_player']
            for seat, view in enumerate(views):
                own = rewards[str(seat)]
                assert view['reward']['reward_id'] == own['reward_id']
                assert view['reward']['options'] == [
                    {'card_id': option['card_id'], 'upgraded': bool(option.get('upgraded'))}
                    for option in own['options']
                ]
        trace.add(step, command, state=state, events=events, receipt=receipt,
                  public_events=projected, seats=views)

    snapshot('setup', {'seed': COOP_SEED, 'members': members, 'max_players': 2,
                       'character_id': 'common_flower', 'available_difficulties': difficulties}, [])
    assert state['phase'] == 'journey_setup' and state['room']['difficulties'] == difficulties
    counts = {'plays': 0, 'enemy_phases': 0}

    def command(seat: int, name: str, payload: dict[str, Any]) -> list:
        nonlocal state
        seq = state['coordination']['action_sequence']
        kwargs = {'authenticated_user_id': users[seat], 'action_id': f's0-coop-{seq + 1:03d}',
                  'action_type': name, 'payload': payload, 'run_seed': COOP_SEED,
                  'expected_sequence': seq}
        transition = []
        if name in ('play_card', 'combat_ready'):
            battle = state['combat']
            kwargs.update(combat_id=battle['id'], combat_round=battle['round'])
            state, events, receipt = combat_rules.apply_coop_combat_command(
                state, **kwargs, hero_action_resolver=live.resolve_intro_coop_action,
                round_start_resolver=live.prepare_intro_coop_round,
                enemy_action_resolver=live.resolve_compiled_coop_enemy_action,
            )
            if state['combat']['outcome'] == 'victory':
                transition = live.advance_coop_after_victory(state, run_seed=COOP_SEED)
        else:
            state, events, receipt = live.apply_coop_journey_command(state, **kwargs)
        if transition:
            events = live.finalize_coop_action_events([*events, *transition], receipt['action_sequence'])
        # 复用真实 resolver；按已保留 HTTP 适配器的持久化前形状构造投影。
        # 不绕开公开关闭开关，也不假装跑过合作 HTTP 写库。
        state['last_events'] = deepcopy(events)
        state['coordination']['action_receipts'] = {}
        assert receipt['actor_seat'] == seat and receipt['action_sequence'] == seq + 1
        assert state['coordination']['action_sequence'] == seq + 1 and events
        counts['plays'] += name == 'play_card'
        counts['enemy_phases'] += any(event['type'] == 'enemy_phase_started' for event in events)
        snapshot(name, kwargs, events, receipt)
        return events

    command(0, 'setup_start', {'difficulty': 'normal'})
    for seat in range(2):
        room = state['room']
        options = state['room_states_by_player'][str(seat)]['options']
        command(seat, 'opening_choose', {'room_id': room['id'], 'option_id': options[0]})
        assert state['phase'] == ('room' if seat == 0 else 'map')

    vote = state['coordination']['map_vote']
    nodes = {node['id']: node for floor in state['map']['floors'] for node in floor['nodes']}
    paths = [node_id for node_id in vote['option_node_ids'] if nodes[node_id]['type'] == 'combat']
    assert paths, vote
    route = paths[0]
    command(0, 'map_vote', {'vote_id': vote['vote_id'], 'node_id': route})
    assert state['phase'] == 'map' and state['coordination']['map_vote']['votes_by_seat'] == {'0': route}
    batch = command(1, 'map_vote', {'vote_id': vote['vote_id'], 'node_id': route})
    choice = next(e for e in batch if e['type'] == 'coop_route_vote_resolved')
    assert choice['reason'] == 'unanimous' and choice['node_id'] == route and state['phase'] == 'combat'

    for _round in range(12):
        if state['phase'] != 'combat':
            break
        initial_round = state['combat']['round']
        living = [seat for seat in range(2) if state['players'][str(seat)]['health'] > 0]
        for seat in living:
            for _ in range(16):
                if state['phase'] != 'combat':
                    break
                battle = state['combat']
                own = battle['seat_states'][str(seat)]
                # 普通初始攻击/防御，不注入牌、生命、资源或敌人。
                playable = next((card for card in own['hand']
                                 if (card['def_id'] in ('basic', 'rose') and own['elixir'] >= 1)
                                 or card['def_id'] == 'amulet' and own['magic'] >= 1), None)
                if playable is None:
                    break
                target = next(enemy for enemy in battle['enemies']
                              if enemy['health'] > 0 and not enemy.get('untargetable'))
                command(seat, 'play_card', {'card_instance_id': playable['instance_id'],
                                             'target_enemy_id': target['id']})
        if state['phase'] != 'combat':
            break
        for seat in living:
            ready = command(seat, 'combat_ready', {})
            assert any(e['type'] == 'enemy_phase_started' for e in ready) == (seat == living[-1])
        if state['phase'] == 'combat':
            assert state['combat']['round'] == initial_round + 1
    assert counts['plays'] > 0 and counts['enemy_phases'] > 0, counts
    assert state['phase'] == 'reward', (state['phase'], state['combat'], counts)
    assert all(state['players'][str(seat)]['gold'] > 0 for seat in range(2))
    rewards_taken: list[str] = []
    for seat in range(2):
        for _ in range(6):
            if state['phase'] != 'reward':
                break
            reward = state['rewards_by_player'][str(seat)]
            if reward['status'] != 'pending':
                break
            # 0 号领实物、1 号跳过；保留旧客户端 reward_choose 形状。
            card_id = reward['options'][0]['card_id'] if seat == 0 else ''
            own = str(seat)
            other = str(1 - seat)
            before_deck = deepcopy(state['players'][own]['deck'])
            other_deck = deepcopy(state['players'][other]['deck'])
            command(seat, 'reward_choose', {'reward_id': reward['reward_id'], 'card_id': card_id})
            after_deck = state['players'][own]['deck']
            if card_id:
                assert after_deck[:-1] == before_deck and after_deck[-1]['def_id'] == card_id
                rewards_taken.append(card_id)
            else:
                assert after_deck == before_deck
            assert state['players'][other]['deck'] == other_deck
        if seat == 0:
            assert state['phase'] == 'reward' and state['rewards_by_player']['0']['status'] == 'resolved'
    assert state['phase'] == 'map' and state['coordination']['map_vote'] and rewards_taken
    return {'schema_version': state['schema_version'], 'content_version': state['content_version'],
            'rules_version': state['rules_version'], 'route': route, **counts,
            'rewards_taken': rewards_taken, 'reward_exit': state['phase'],
            'rng_calls': sum(len(step['rng']) for step in trace.steps)}
