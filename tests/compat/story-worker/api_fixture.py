"""Isolated Flask test-client child for the classic story Worker probe."""
from __future__ import annotations

from importlib import import_module
import json
import os
from pathlib import Path
import re
import stat
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from story_source_layout import check_story_rule_origins, select_story_rule_layout

LOGIN = '/api/auth/login'
START = '/api/story/run/local/start'
CHECKPOINT = '/api/story/run/local/checkpoint'
RESUME = '/api/story/run/local/resume'
POSTS = frozenset((LOGIN, START, CHECKPOINT, RESUME))
USERNAME, PASSWORD = 'StoryFixture', 'Fixture-Story9!'
AUTHORITY = re.compile(r'127\.0\.0\.1(?::[1-9]\d{0,4})?\Z')
MAX_BODY = 32 * 1024


def install_guard(scratch: Path) -> None:
    def only_scratch(raw):
        if not isinstance(raw, int) and not Path(os.fsdecode(raw)).resolve().is_relative_to(scratch):
            raise RuntimeError(f'fixture attempted a write or DB open outside scratch: {raw!r}')

    def audit(event, args):
        if event in {'socket.bind', 'socket.connect'}:
            address = args[1]
            if not isinstance(address, tuple) or address[0] != '127.0.0.1':
                raise RuntimeError(f'fixture prohibits non-loopback sockets: {event} {address!r}')
            # Windows Eventlet uses a transient loopback socketpair to wake its tpool.
        elif event in {'socket.getaddrinfo', 'socket.gethostbyname', 'socket.gethostbyaddr',
                       'socket.gethostbyname_ex', 'socket.getnameinfo', 'socket.sendto', 'socket.sendmsg',
                       'subprocess.Popen', 'os.system'}:
            raise RuntimeError(f'fixture prohibits DNS, UDP and subprocesses: {event}')
        elif event == 'open' and args[2] & (os.O_WRONLY | os.O_RDWR | os.O_CREAT | os.O_TRUNC | os.O_APPEND):
            only_scratch(args[0])
        elif event in {'sqlite3.connect', 'os.mkdir', 'os.rmdir', 'os.remove', 'os.chmod', 'os.utime'}:
            only_scratch(args[0])
        elif event in {'os.rename', 'os.link', 'os.symlink'}:
            only_scratch(args[0])
            only_scratch(args[1])

    sys.addaudithook(audit)


def _story_module_layout(tree: Path, label: str, flat: str, packaged: str) -> tuple[str, Path]:
    found = []
    for module_name in (flat, packaged):
        path = tree / (module_name.replace('.', '/') + '.py')
        try:
            info = path.lstat()
        except FileNotFoundError:
            continue
        assert stat.S_ISREG(info.st_mode) and path.resolve(strict=True) == path, (
            f'not a regular {label} module in selected tree: {path}'
        )
        found.append((module_name, path))
    assert len(found) == 1, f'expected exactly one {label} module in {tree}, found {found!r}'
    return found[0]


def _story_local_layout(tree: Path) -> tuple[str, Path]:
    return _story_module_layout(tree, 'story-local', 'story_local', 'gtn.application.story.story_local')


def _story_layout(tree: Path) -> tuple[tuple[str, Path], tuple[str, Path]]:
    local = _story_local_layout(tree)
    verify = _story_module_layout(tree, 'story verifier', 'story_verify', 'gtn.rules.story_verify')
    assert (local[0] == 'story_local') == (verify[0] == 'story_verify'), (
        f'mixed flat and packaged story layouts in {tree}'
    )
    return local, verify


def main(tree: Path) -> None:
    if not __debug__ or not sys.dont_write_bytecode:
        raise RuntimeError('keep assertions on and run this fixture with -B')
    scratch = Path.cwd().resolve()
    db_path = scratch / 'fixture.sqlite3'
    mode_path = scratch / 'mode-does-not-exist'
    assert os.environ.get('GTN_DB_PATH') == str(db_path) and not db_path.exists()
    assert os.environ.get('GTN_STORY_LOCAL_MODE_FILE') == str(mode_path) and not mode_path.exists()
    assert 'GTN_STORY_LOCAL_MODE' not in os.environ
    install_guard(scratch)
    (story_local_module, story_local_path), (story_verify_module, story_verify_path) = _story_layout(tree)
    rule_layout = select_story_rule_layout(tree)
    assert (rule_layout['story_mode'][0] == 'story_mode') == (story_local_module == 'story_local'), (
        f'mixed flat and packaged story rules and services in {tree}'
    )
    protocol = sys.stdout
    sys.stdout = sys.stderr  # Keep application startup and request logs out of the pipe protocol.
    sys.path.insert(0, str(tree))

    import app as gtn
    import db
    import_module(rule_layout['story_engine'][0])
    story_local = import_module(story_local_module)
    story_mode = import_module(rule_layout['story_mode'][0])
    story_verify = import_module(story_verify_module)
    from importlib.metadata import version
    from sqlite3 import sqlite_version

    check_story_rule_origins(rule_layout, required=('story_engine', 'story_mode'))
    for module in (gtn, db):
        assert Path(module.__file__).resolve() == tree / (module.__name__ + '.py'), module.__file__
    assert Path(story_local.__file__).resolve() == story_local_path, story_local.__file__
    assert story_verify.__name__ == story_verify_module, story_verify.__name__
    assert Path(story_verify.__file__).resolve(strict=True) == story_verify_path, story_verify.__file__
    assert gtn.story_local is story_local, 'app.story_local does not reference the selected module'
    assert story_local.story_verify is story_verify, 'story_local does not reference the selected verifier'
    assert story_local.story_mode is story_mode, 'story_local does not reference the selected story mode'
    assert gtn.DB_AVAILABLE and Path(db.DB_PATH) == db_path, gtn.DB_INIT_ERROR
    gtn.app.config['TESTING'] = True
    user, error = db.create_user(USERNAME, PASSWORD)
    assert user and error is None, error

    def response(path, data, headers, origin, client=None):
        assert path in POSTS and AUTHORITY.fullmatch(origin.removeprefix('http://'))
        if client is None:
            client = gtn.app.test_client(use_cookies=False)
        assert isinstance(data, bytes) and len(data) <= MAX_BODY
        return client.post(path, data=data, content_type='application/json', headers=headers,
                           base_url=origin, environ_overrides={'REMOTE_ADDR': '127.0.0.1'})

    origin = 'http://127.0.0.1'
    start = b'{"character_id":"common_flower"}'
    auth = json.dumps({'username': USERNAME, 'password': PASSWORD}).encode('utf-8')
    assert story_local.rollout_mode() == 'off'
    anonymous = response(START, start, {}, origin)
    assert anonymous.status_code == 401, anonymous.get_json()
    client = gtn.app.test_client()
    login = response(LOGIN, auth, {}, origin, client)
    assert login.status_code == 200 and login.get_json()['success'], login.get_json()
    signed_cookie = next(value for value in login.headers.getlist('Set-Cookie') if value.startswith('session='))
    assert 'HttpOnly' in signed_cookie and 'SameSite=Lax' in signed_cookie
    disabled = response(START, start, {}, origin, client)
    assert disabled.status_code == 403 and disabled.get_json()['error'] == 'local_mode_disabled', disabled.get_json()

    def send(result):
        print(json.dumps(result, allow_nan=False), file=protocol, flush=True)

    send({'flask': version('flask'), 'werkzeug': version('werkzeug'), 'sqlite': sqlite_version,
          'python': sys.version.split()[0], 'content_version': story_mode.STORY_CONTENT_VERSION,
          'off': {'setting': 'unset', 'mode': 'off', 'anonymous_start': anonymous.status_code,
                  'auth_login': login.status_code, 'account_start': disabled.status_code,
                  'error': disabled.get_json()['error']}})
    # No disk flag, no run row injection, and no replacement of the verifier or RNG.
    os.environ[story_local.ROLLOUT_ENV] = 'all'
    assert story_local.rollout_mode() == 'all' and not mode_path.exists()
    for line in sys.stdin:
        query = json.loads(line)
        if query == {'op': 'stop'}:
            break
        assert query['op'] == 'post'
        base_url = str(query['origin'])
        assert base_url.startswith('http://') and AUTHORITY.fullmatch(base_url[7:])
        headers = query['headers']
        assert headers.keys() <= {'Cookie', 'Origin', 'Referer', 'Sec-Fetch-Site'}
        assert headers.get('Origin') == base_url and headers.get('Sec-Fetch-Site') == 'same-origin', headers.keys()
        path = query['path']
        result = response(path, query['body'].encode('utf-8'), headers, base_url)
        payload = result.get_json()
        assert isinstance(payload, dict), (path, result.status_code)
        send({'status': result.status_code, 'payload': payload, 'cookies': result.headers.getlist('Set-Cookie')})


if __name__ == '__main__':
    main(Path(sys.argv[1]).resolve(strict=True))
