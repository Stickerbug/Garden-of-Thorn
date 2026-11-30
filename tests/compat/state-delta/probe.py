"""Capture synthetic unmodified legacy state JSON; feed the offline Node gate on stdin."""

from __future__ import annotations

import argparse
from importlib.metadata import version
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
from unittest.mock import patch

sys.dont_write_bytecode = True
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'host'))
from compare import CANDIDATE, PIN, check_oracle  # noqa: E402
import match_wire  # noqa: E402

ORACLE = CANDIDATE.parent / 'GTN-audit-source'
HERE = Path(__file__).resolve().parent
PREFIX = 'gtn-state-delta-'
ROOMS = 2
EVENT_PREFIX = '2["state_update",'
KEEP = {'PATH', 'SYSTEMROOT', 'WINDIR', 'SYSTEMDRIVE', 'COMSPEC', 'PATHEXT', 'TEMP', 'TMP'}


def capture_worker() -> None:
    base = Path.cwd().resolve()
    assert base.parent == Path(tempfile.gettempdir()).resolve() and base.name.startswith(PREFIX)
    assert not any(base.iterdir()), 'need an empty private worker directory'
    original_run = match_wire.run_local

    def capture(svc, log_enabled: bool) -> dict:
        # Called inside match_wire.worker, AFTER configure/install_audit/eventlet setup.
        import socketio

        assert not log_enabled
        assert version('python-socketio') == '5.16.2', 'review pre-decode tap for other versions'
        original_handle = socketio.Client._handle_eio_message
        streams: dict[object, list[str]] = {}
        expected_count = ROOMS * (2 + 2 * match_wire.PLAYS_PER_ROOM)

        def tap(client, frame):
            # A default-namespace Socket.IO EVENT, after Engine.IO strips the message-type byte,
            # BEFORE Socket.IO parses the event JSON. Do not serialize the callback's dict.
            if isinstance(frame, str) and frame.startswith(EVENT_PREFIX):
                assert frame.endswith(']')
                stream = streams.setdefault(client, [])
                assert len(stream) < expected_count, 'too many state frames'
                stream.append(frame[len(EVENT_PREFIX):-1])
            return original_handle(client, frame)

        with patch.object(socketio.Client, '_handle_eio_message', tap), patch.object(match_wire, 'ROUNDS', ROOMS):
            fixture = original_run(svc, log_enabled)
        assert len(streams) == 2 and all(len(s) == expected_count for s in streams.values())
        by_seat = {json.loads(s[0])['your_id']: s for s in streams.values()}
        assert set(by_seat) == {0, 1}
        contracts = fixture['contracts']
        captures = []
        per_room = expected_count // ROOMS
        for i in range(ROOMS):
            offset = i * per_room
            steps = []
            for step in range(per_room):
                packets = [by_seat[seat][offset + step] for seat in range(2)]
                kind = ('initial' if step == 0 else 'refresh' if step == per_room - 1
                        else 'play_card' if step % 2 else 'end_turn')
                for seat, raw in enumerate(packets):
                    state = json.loads(raw)
                    assert state['room_id'] == 970001 + i and state['your_id'] == seat
                    if kind != 'initial':
                        watched = (contracts[f'{i:02d}/refresh/{seat}'] if kind == 'refresh'
                                   else contracts[f'{i:02d}/{(step - 1) // 2:02d}/{kind}'][seat])
                        ((_, expected),) = [p for p in watched if p[0] == 'state_update']
                        # Only this independent callback cross-check normalizes the bound port.
                        assert match_wire.normalize('state_update', state, svc.GTN_PORT) == expected
                    assert state['log_start'] + len(state['log']) == state['log_total']
                    if kind in ('initial', 'refresh'):
                        assert state['log_start'] == 0
                steps.append({'kind': kind, 'packets': packets})
            assert all(any(json.loads(s['packets'][seat])['log_start'] > 0 for s in steps[1:-1])
                       for seat in range(2)), 'need actual sliced log windows in both seats'
            captures.append(steps)
        return {'oracle': PIN, 'counts': fixture['counts'], 'rooms': captures}

    with patch.object(match_wire, 'run_local', capture):
        match_wire.worker(ORACLE.resolve(), base)


def main() -> None:
    if not __debug__:
        raise RuntimeError('the compatibility gate requires Python assertions')
    if sys.argv[1:] == ['--worker']:
        capture_worker()
        return
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--node', required=True, type=Path, help='absolute path to the bundled Node 24 executable')
    parser.add_argument('--measure', action='store_true', help='single-process warm codec A/A and A/B; no WS timing')
    args = parser.parse_args()
    if not args.node.is_absolute() or not args.node.is_file():
        parser.error('--node must identify the bundled executable')
    env = {k: v for k, v in os.environ.items() if k.upper() in KEEP}
    env.update(PYTHONHASHSEED='0', PYTHONUTF8='1', PYTHONDONTWRITEBYTECODE='1', PYTHONNOUSERSITE='1')
    check_oracle(ORACLE)
    try:
        with tempfile.TemporaryDirectory(prefix=PREFIX) as directory:
            worker = subprocess.run((sys.executable, '-B', str(Path(__file__).resolve()), '--worker'),
                                    cwd=directory, env=env, capture_output=True, timeout=125, check=False)
            if worker.returncode:
                raise RuntimeError(f'capture exit {worker.returncode}:\n{worker.stderr[-12000:].decode("utf-8", "replace")}')
            cmd = (str(args.node), '--expose-gc', str(HERE / 'check.mjs'), *(['--measure'] if args.measure else []))
            subprocess.run(cmd, cwd=directory, env=env, input=worker.stdout, timeout=100, check=True)
    finally:
        check_oracle(ORACLE)


if __name__ == '__main__':
    main()
