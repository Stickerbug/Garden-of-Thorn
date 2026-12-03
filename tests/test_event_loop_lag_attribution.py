"""事件循环卡顿要有归因：看门狗告警必须写明「当时在跑什么」，并且能在 health 里看到。

背景：单进程 eventlet 里，任何一个在循环里跑的慢活都会让别人的 socket 动作排队，
客户端 6 秒超时弹「服务器没有响应」。此前只有一句 lag 数字，无法归因。
"""

import time

import app
from gtn.infrastructure.event_loop_stalls import EventLoopStallSampler


def _reset_activity():
    app._CURRENT_ACTIVITIES.clear()
    app._ACTIVITY_RECENT.clear()


def test_activity_scope_labels_nested_work_and_restores_state():
    _reset_activity()
    with app.activity_scope('socket:play_card'):
        assert app.current_activity_snapshot()['label'] == 'socket:play_card'
        current = app._CURRENT_ACTIVITIES[app.threading.get_ident()]
        started = current['started']
        with app.activity_scope('inner:step'):
            # 内层不再重置起点，保持「这一段整体跑了多久」
            assert current['started'] == started
            assert current['depth'] == 2
        assert current['depth'] == 1
        assert app.current_activity_snapshot()['label'] == 'socket:play_card'
    snapshot = app.current_activity_snapshot()
    assert snapshot['label'] == 'idle'
    assert snapshot['running_ms'] == 0.0
    assert not app._CURRENT_ACTIVITIES


def test_slow_activity_is_recorded_even_if_another_request_has_not_finished(monkeypatch):
    _reset_activity()
    monkeypatch.setattr(app, '_ACTIVITY_SLOW_MS', 0)

    def story_action():
        with app.activity_scope('http:POST /api/story/run/action'):
            time.sleep(0.005)

    with app.activity_scope('http:GET /api/social/friends'):
        app.eventlet.spawn(story_action).wait()
        snapshot = app.current_activity_snapshot()
        assert snapshot['label'] == 'http:GET /api/social/friends'
        assert snapshot['recent_slow'][-1]['label'] == 'http:POST /api/story/run/action'
        assert snapshot['recent_slow'][-1]['ms'] >= 1


def test_loop_lag_health_payload_reports_samples_and_last_warning():
    app.EVENT_LOOP_LAG_SAMPLES.clear()
    app.record_event_loop_lag(120)
    app.record_event_loop_lag(2500)
    app._LAST_LOOP_LAG_EVENT.clear()
    app._LAST_LOOP_LAG_EVENT.update({'ts': '2026-09-19T00:00:00Z', 'lag_ms': 4200.0, 'activity': 'socket:play_card'})

    payload = app.loop_lag_health_payload()

    assert payload['samples'] == 2
    assert payload['max_ms'] == 2500
    assert payload['last_warning']['activity'] == 'socket:play_card'
    app.EVENT_LOOP_LAG_SAMPLES.clear()
    app._LAST_LOOP_LAG_EVENT.clear()


def test_native_sampler_keeps_only_stacks_from_the_current_deadline():
    sampler = EventLoopStallSampler(app._NATIVE_THREADING.get_ident(), sample_after=0.25)
    sampler.arm(10)
    sampler.sample(10.1)
    assert sampler.disarm(10) == ()
    sampler.arm(11)
    sampler.sample(11.3)
    stacks = sampler.disarm(11)
    assert len(stacks) == 1
    assert 'test_native_sampler_keeps_only_stacks_from_the_current_deadline' in stacks[0]
    sampler.arm(12)
    assert sampler.disarm(12) == ()


def test_socket_and_http_work_is_attributed():
    source = (app.__file__ or '')
    with open(source, encoding='utf-8') as handle:
        text = handle.read()
    # socket 动作带标签
    assert "with activity_scope(f'socket:{event_name}'):" in text
    # HTTP 请求带标签，并在 teardown 释放
    assert "scope = activity_scope(f'http:{request.method} {route}')" in text
    assert 'def end_request_activity_scope(_exc=None):' in text
    # 看门狗告警带归因，且 kind 会落进 journal
    assert "'suspicious'," in text
    assert 'suspicious' in app.ADMIN_EVENT_DURABLE_KINDS
    response = app.app.test_client().get(
        '/api/health/full', environ_overrides={'REMOTE_ADDR': '127.0.0.1'},
    )
    assert response.status_code == 200
    assert 'loop_lag' in response.json
    assert 'current_activity' in response.json
