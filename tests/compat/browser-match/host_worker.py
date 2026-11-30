"""Internal worker for the browser-match probe; no test routes on the application."""
from __future__ import annotations

from contextlib import redirect_stdout
from importlib.metadata import version
import json
import math
import os
from pathlib import Path
import sys

HERE = Path(__file__).resolve().parent
CANDIDATE = HERE.parents[2]
ORACLE = CANDIDATE.with_name('GTN-audit-source')
sys.path.insert(0, str(HERE.parent / 'host'))
from compare import configure, install_audit
from match_wire import make_room

NAMES = ('CompatFern', 'CompatMoss')
DELAY_ENV = 'GTN_ROOM_STATE_BROADCAST_DELAY_SECONDS'


def publish(destination, payload):
    tmp = destination.with_suffix('.tmp')
    tmp.write_text(json.dumps(payload, ensure_ascii=False), encoding='utf-8')
    os.replace(tmp, destination)


def worker(tree, base, delay_ms):
    assert tree in (CANDIDATE, ORACLE) and tree.resolve() == tree
    assert delay_ms in (60, 25) and (tree != ORACLE or delay_ms == 60)
    assert not any(base.iterdir())
    sys.dont_write_bytecode = True
    sys.path.insert(0, str(tree))
    configure(base, False)
    os.environ.update(GTN_INSTANCE_ID='synthetic-loopback', TEMP=str(base), TMP=str(base), TMPDIR=str(base))
    assert DELAY_ENV not in os.environ, '60 ms arms require a clean environment, not a forced value'
    if delay_ms == 25:
        os.environ[DELAY_ENV] = '0.025'
    install_audit(base)

    with redirect_stdout(sys.stderr):
        import eventlet
        from eventlet import wsgi
        eventlet.monkey_patch()
        import mod_loader
        mod_loader.STATIC_MOD_ASSET_DIR = str(base / 'mod-card-art')
        import app as svc
        import db

        assert Path(svc.__file__).resolve().parent == tree and svc.DB_AVAILABLE
        assert Path(db.DB_PATH).resolve() == base / 'synthetic.sqlite'
        assert any((base / 'mod-card-art').glob('*.svg')), 'asset extraction must stay private'
        assert svc.socketio.async_mode == 'eventlet'
        assert math.isclose(svc.ROOM_STATE_BROADCAST_DELAY_SECONDS * 1000, delay_ms)
        # Identical to the existing wire fixture. Don't race unrelated periodic jobs or turn
        # expiry; normal handlers, per-action timer packets and broadcast scheduling are unchanged.
        for name in ('ensure_event_loop_watchdog_started', 'ensure_lobby_idle_cleanup_started',
                     'ensure_pending_interaction_watchdog_started', 'ensure_room_timer_worker_started'):
            setattr(svc, name, lambda: None)
        listener = eventlet.listen(('127.0.0.1', 0))
        svc.GTN_PORT = port = listener.getsockname()[1]
        server = eventlet.spawn(wsgi.server, listener, svc.app, log_output=False)
        publish(base / 'ready.json', {
            'port': port, 'coalesceMs': svc.ROOM_STATE_BROADCAST_DELAY_SECONDS * 1000,
            'coalesceEnvSet': DELAY_ENV in os.environ, 'turnSeconds': svc.ACTION_TURN_SECONDS,
            'timerTickSeconds': svc.ROOM_TIMER_TICK_SECONDS, 'python': sys.version.split()[0],
            **{package: version(package) for package in ('eventlet', 'Flask', 'python-socketio', 'python-engineio')},
        })

        room = None
        sids = []
        drop = {'armed': False, 'done': []}
        real_emit = svc.socketio.emit

        def local_emit(event, *args, **kwargs):
            data = args[0] if args else None
            if (drop['armed'] and event == 'state_update' and kwargs.get('room') == sids[0]
                    and isinstance(data, dict) and data.get('room_id') == room.room_id):
                drop['armed'] = False
                drop['done'].append({'event': event, 'seat': data['your_id'], 'turn': data['current_player'],
                                     'matchKey': data['match_key'], 'logTotal': data['log_total']})
                return None
            return real_emit(event, *args, **kwargs)

        def execute(command):
            nonlocal room, sids
            if command == 'seed':
                assert room is None
                with svc._lock:
                    name_to_sid = {meta.get('nickname'): sid for sid, meta in svc.players.items()}
                    assert set(name_to_sid) == set(NAMES), name_to_sid.keys()
                    sids = [name_to_sid[name] for name in NAMES]
                    assert all(svc.players[sid]['status'] == 'lobby' for sid in sids)
                    assert all(not svc.players[sid].get('user_id') for sid in sids)
                room = make_room(svc, sids, 1)
                svc.broadcast_game_state(room)
                return {'roomId': room.room_id, 'matchKey': svc.room_match_key(room),
                        'hands': [[card.instance_id for card in player.hand] for player in room.engine.players]}
            if command == 'arm_drop':
                assert room.engine.current_player == 1 and not drop['done'] and not drop['armed']
                drop['armed'] = True
                svc.socketio.emit = local_emit
                return {'armed': True}
            if command == 'inspect':
                return {'dropApplied': drop['done'], 'currentPlayer': room.engine.current_player,
                        'hands': [[card.instance_id for card in player.hand] for player in room.engine.players],
                        'replayActions': [event['type'] for event in svc.room_replay_data(room)['actions']]}
            if command == 'disconnect':
                assert not drop['armed'] and svc.room_player_session_is_current(room, sids[0])
                svc.socketio.server.disconnect(sids[0], namespace='/')
                return {'disconnectedSeat': 0}
            if command == 'stop':
                return {'stopped': True}
            raise ValueError('unknown fixture control')

        try:
            sequence = 0
            while True:
                request = base / f'{sequence:03}-request.json'
                if not request.is_file():
                    eventlet.sleep(0.035)
                    continue
                command = json.loads(request.read_text(encoding='utf-8'))
                response = execute(command)
                publish(base / f'{sequence:03}-response.json', response)
                if command == 'stop':
                    break
                sequence += 1
        finally:
            svc.socketio.emit = real_emit
            server.kill()
            listener.close()


if __name__ == '__main__':
    worker(Path(sys.argv[1]), Path(sys.argv[2]).resolve(), int(sys.argv[3]))
