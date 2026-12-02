"""S0 内容行为差分。直接运行，不依赖 pytest。"""

from __future__ import annotations

import argparse
from copy import deepcopy
import hashlib
from importlib import import_module
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
from typing import Any


ORACLE_HEAD = '0e233ac09f5f1802488981a897b0900b59b7fc7d'
SCENARIOS = ('story-solo', 'coop-public', 'coop-engine', 'mod-v2')
COOP_LAYOUTS = (
    ('story_coop_live', 'story_coop_content', 'story_coop', 'story_coop_combat'),
    ('gtn_rules.story_coop_live', 'gtn_content.story_coop_content', 'story_coop', 'story_coop_combat'),
    ('gtn.rules.story_coop_live', 'gtn.content.story_coop_content', 'story_coop', 'story_coop_combat'),
    ('gtn.rules.story_coop_live', 'gtn.content.story_coop_content',
     'gtn.rules.story_coop', 'gtn.rules.story_coop_combat'),
)
HERE = Path(__file__).resolve()
sys.path.insert(0, str(HERE.parents[1]))
from story_source_layout import check_story_rule_origins, select_story_rule_layout


class Trace:
    def __init__(self) -> None:
        self.steps: list[dict[str, Any]] = []
        self.rng: list[Any] = []

    def add(self, step: str, command: Any = None, **observation: Any) -> None:
        self.steps.append(deepcopy({
            'step': step, 'command': command, **observation, 'rng': self.rng,
        }))
        self.rng.clear()


def child_environment(scratch: Path) -> dict[str, str]:
    os_keys = {'PATH', 'SYSTEMROOT', 'WINDIR', 'SYSTEMDRIVE', 'COMSPEC', 'PATHEXT', 'LANG'}
    return {
        **{k: v for k, v in os.environ.items() if k.upper() in os_keys},
        **dict.fromkeys(('TEMP', 'TMP', 'TMPDIR', 'HOME', 'USERPROFILE'), str(scratch)),
        'PYTHONHASHSEED': '0',
        'PYTHONUTF8': '1',
        'EVENTLET_NO_GREENDNS': 'yes',
        'GTN_DB_PATH': str(scratch / 'fixture.sqlite3'),
        'GTN_TITLE_CATALOG_BACKUP_DIR': str(scratch / 'title-backups'),
        'GTN_DRAIN_FILE': str(scratch / 'drain'),
        'GTN_STATIC_VERSION': 'content-oracle-fixture',
        'GTN_DB_MAINTENANCE_ENABLED': '0',
        'GTN_DISABLE_PUBLIC_CACHE_PREWARM': '1',
        'SECRET_KEY': 'only-for-this-synthetic-content-oracle',
    }


def _coop_module_path(root: Path, name: str) -> Path:
    return root.joinpath(*name.split('.')).with_suffix('.py')


def _select_coop_layout(root: Path) -> tuple[str, str, str, str]:
    paths = {name: _coop_module_path(root, name) for layout in COOP_LAYOUTS for name in layout}
    present = {name for name, path in paths.items() if path.exists() or path.is_symlink()}
    for layout in COOP_LAYOUTS:
        if present == set(layout) and all(paths[name].is_file() and paths[name].resolve() == paths[name]
                                          for name in layout):
            return layout
    raise RuntimeError(f'需要恰好一套完整的合作故事模块布局: {root}')


def _check_coop_origins(root: Path, selected: tuple[str, ...], *, required: bool = False) -> None:
    for name in dict.fromkeys(name for layout in COOP_LAYOUTS for name in layout):
        if name not in sys.modules:
            if required and name in selected:
                raise RuntimeError(f'未加载选定的合作故事模块: {name}')
            continue
        origin = getattr(sys.modules[name], '__file__', None)
        if name not in selected or not origin or Path(origin).resolve() != _coop_module_path(root, name):
            raise RuntimeError(f'{name} 从错误 checkout 或非选定布局加载: {origin}')


def _coop_history(trace: Trace, live_module: str, history: Path) -> dict[str, Any]:
    live = import_module(live_module)
    fixtures = json.loads(history.read_text(encoding='utf-8'))
    valid = 0
    for item in fixtures:
        state = item['state']
        saved = json.dumps(state, ensure_ascii=False, sort_keys=True, separators=(',', ':'))
        try:
            accepted = live.validate_coop_live_state(state)
        except ValueError as exc:
            outcome = {'code': getattr(exc, 'code', type(exc).__name__), 'message': str(exc)}
            accepted = False
        else:
            outcome = {'accepted': accepted}
        assert accepted is item['valid'], (item['step'], outcome)
        assert saved == json.dumps(state, ensure_ascii=False, sort_keys=True, separators=(',', ':'))
        trace.add(item['step'], phase=state.get('phase'), outcome=outcome,
                  state_digest=hashlib.sha256(saved.encode('utf-8')).hexdigest())
        valid += int(accepted)
    return {'valid_archives': valid, 'rejected_archives': len(fixtures) - valid}


def _worker(root: Path, scenario: str, output: Path, history: Path | None = None) -> None:
    scratch = Path.cwd().resolve()
    if output.parent.resolve() != scratch or Path(os.environ['GTN_DB_PATH']).parent.resolve() != scratch:
        raise RuntimeError('夹具输出及 SQLite 必须与临时工作目录同处')
    if history is not None and (scenario != 'coop-engine' or history.parent.resolve() != scratch):
        raise RuntimeError('协作存档夹具必须位于临时工作目录')

    def local_file(raw: Any) -> None:
        if isinstance(raw, int) or raw == ':memory:':
            return
        if not Path(os.fsdecode(raw)).resolve().is_relative_to(scratch):
            raise RuntimeError(f'内容探针不得在临时目录外写入或打开数据库: {raw!r}')

    def audit(event: str, args: tuple[Any, ...]) -> None:
        if event == 'socket.connect':
            address = args[1]
            if isinstance(address, tuple) and address[0] in ('127.0.0.1', '::1'):
                # Windows Eventlet tpool 使用本机回环连接唤醒；不运行 HTTP 监听器。
                return
            raise RuntimeError(f'内容探针只能连接数字回环地址: {address!r}')
        if event in {'socket.getaddrinfo', 'socket.gethostbyname', 'socket.gethostbyaddr',
                     'socket.sendto', 'subprocess.Popen', 'os.system'}:
            raise RuntimeError(f'内容探针不得查 DNS、发送 UDP 或启动外部进程: {event}')
        if event == 'open' and args[2] & (os.O_WRONLY | os.O_RDWR | os.O_CREAT | os.O_TRUNC | os.O_APPEND):
            local_file(args[0])
        if event in {'sqlite3.connect', 'os.mkdir', 'os.remove', 'os.rmdir'}:
            local_file(args[0])
        if event == 'os.rename':
            local_file(args[0])
            local_file(args[1])

    sys.addaudithook(audit)
    root = root.resolve(strict=True)
    coop_layout = _select_coop_layout(root) if scenario != 'mod-v2' else ()
    _check_coop_origins(root, coop_layout)
    rule_layout = select_story_rule_layout(root) if scenario != 'mod-v2' else None
    if rule_layout is not None:
        check_story_rule_origins(rule_layout)
    if history is not None:
        run = lambda trace: _coop_history(trace, coop_layout[0], history)
    elif scenario == 'mod-v2':
        from probe_mod_v2 import mod_v2 as run
    else:
        from probe_story import coop_engine, coop_public, story_solo
        run = {
            'story-solo': lambda trace: story_solo(trace, rule_layout=rule_layout),
            'coop-public': coop_public,
            'coop-engine': lambda trace: coop_engine(
                trace, live_module=coop_layout[0], state_module=coop_layout[2],
                combat_module=coop_layout[3], rule_layout=rule_layout,
            ),
        }[scenario]
    # 同一个驱动脚本，两套生产模块只从各自根加载（进程级隔离）。
    sys.path.insert(0, str(root))
    trace = Trace()
    summary = run(trace)
    _check_coop_origins(root, coop_layout, required=scenario == 'coop-engine')
    if rule_layout is not None:
        required = ('story_mode',) if scenario == 'coop-engine' else ('story_engine', 'story_mode')
        check_story_rule_origins(rule_layout, required=required)
    for name in ('app', 'db', 'game_engine', 'solo_local_runner', 'mod_loader', 'mod_runtime_v2'):
        module = sys.modules.get(name)
        if module is not None and not Path(module.__file__).resolve().is_relative_to(root):
            raise RuntimeError(f'{name} 从错误 checkout 加载: {module.__file__}')
    if not trace.steps or trace.rng:
        raise RuntimeError(f'{scenario}: 没有步骤或有未归档随机调用')
    output.write_text(json.dumps({'steps': trace.steps, 'summary': summary},
                                 ensure_ascii=False, allow_nan=False), encoding='utf-8')


def _execute(
    root: Path, scenario: str, scratch: Path, *, history: list[dict[str, Any]] | None = None,
) -> dict[str, Any]:
    scratch.mkdir()
    scratch = scratch.resolve()
    output = scratch / 'trace.json'
    command = [sys.executable, '-B', '-s', str(HERE), '--_worker', scenario, str(root), str(output)]
    if history is not None:
        fixture = scratch / 'saved-states.json'
        fixture.write_text(json.dumps(history, ensure_ascii=False, sort_keys=True), encoding='utf-8')
        command.append(str(fixture))
    result = subprocess.run(
        command,
        cwd=scratch, env=child_environment(scratch), capture_output=True, text=True,
        encoding='utf-8', errors='replace', timeout=120, check=False,
    )
    if result.returncode != 0 or not output.is_file():
        raise RuntimeError(f'{root.name}/{scenario} 子进程失败（exit={result.returncode}）\n'
                           f'{result.stdout}\n{result.stderr}')
    return json.loads(output.read_text(encoding='utf-8'))


def _coop_history_cases(frozen: dict[str, Any]) -> list[dict[str, Any]]:
    fixtures = [
        {'step': step['step'], 'state': step['state'], 'valid': True}
        for step in frozen['steps']
    ]
    assert {'journey_setup', 'room', 'map', 'combat', 'reward'} <= {
        item['state']['phase'] for item in fixtures
    }
    for field, value in (('content_version', 'unknown-coop-format'), ('schema_version', 0), ('players', {})):
        state = {**fixtures[0]['state'], field: value}
        fixtures.append({'step': f'invalid-{field}', 'state': state, 'valid': False})
    battle = next(item['state'] for item in fixtures if item['state']['phase'] == 'combat')
    for field, value in (('round', 0), ('seat_states', {}), ('enemies', [])):
        state = {**battle, 'combat': {**battle['combat'], field: value}}
        fixtures.append({'step': f'invalid-combat-{field}', 'state': state, 'valid': False})
    return fixtures


def first_difference(old: Any, new: Any, path: str = '$') -> str | None:
    def preview(value: Any) -> str:
        return repr(value)[:240]

    if type(old) is not type(new):
        return f'{path}: {type(old).__name__} != {type(new).__name__}'
    if isinstance(old, dict):
        if old.keys() != new.keys():
            return f'{path}: 只在冻结侧 {sorted(old.keys() - new.keys())}；只在候选侧 {sorted(new.keys() - old.keys())}'
        pairs = ((old[key], new[key], f'{path}.{key}') for key in old)
    elif isinstance(old, list):
        pairs = ((a, b, f'{path}[{i}]') for i, (a, b) in enumerate(zip(old, new)))
    else:
        return None if old == new else f'{path}: {preview(old)} != {preview(new)}'
    for a, b, child in pairs:
        difference = first_difference(a, b, child)
        if difference:
            return difference
    if isinstance(old, list) and len(old) != len(new):
        return f'{path}: 长度 {len(old)} != {len(new)}'
    return None


def compare(old: dict[str, Any], new: dict[str, Any]) -> str | None:
    for index, (before, after) in enumerate(zip(old['steps'], new['steps']), 1):
        delta = first_difference(before, after)
        if delta:
            return f'第 {index} 步 [{before["step"]}]: {delta}'
    if len(old['steps']) != len(new['steps']):
        return f'步骤数不等: {len(old["steps"])} != {len(new["steps"])}'
    return first_difference(old['summary'], new['summary'], '$.summary')


def expected_candidate_trace(frozen: dict[str, Any], scenario: str) -> dict[str, Any]:
    if scenario != 'story-solo':
        return frozen

    # The accepted batch-49 response drops the promise of automatic cleanup.
    # Keep both complete strings pinned, and compare every other field as before.
    current = '检测到未完成迁移的旧版故事数据，请刷新页面'
    old = current + '；服务器会在版本迁移时自动清理旧旅程和进度'
    steps = frozen['steps']
    matches = [(i, step) for i, step in enumerate(steps) if step['step'] == 'reject-legacy-version']
    if len(matches) != 1:
        raise RuntimeError('冻结故事轨迹必须包含一次旧版本动作拒绝')
    index, step = matches[0]
    command, body = step['command'], step['body']
    if (
        command['method'] != 'POST'
        or command['path'] != '/api/story/run/action'
        or step['status'] != 409
        or body['code'] != 'STORY_CONTENT_VERSION_OLD'
        or body['success'] is not False
        or body['error'] != old
    ):
        raise RuntimeError('冻结故事旧版本拒绝响应不符')
    expected_step = {**step, 'body': {**body, 'error': current}}
    return {**frozen, 'steps': [*steps[:index], expected_step, *steps[index + 1:]]}


def _verify_oracle(root: Path) -> None:
    def git(*args: str) -> str:
        return subprocess.check_output(
            ['git', '--no-optional-locks', '-C', str(root), *args],
            encoding='utf-8', errors='strict',
        ).strip()

    if Path(git('rev-parse', '--show-toplevel')).resolve() != root:
        raise RuntimeError(f'不是 oracle 仓库根目录: {root}')
    if git('rev-parse', 'HEAD') != ORACLE_HEAD:
        raise RuntimeError(f'oracle 必须固定在 {ORACLE_HEAD}: {root}')
    if git('status', '--porcelain'):
        raise RuntimeError(f'oracle 必须是干净的只读 checkout: {root}')


def main() -> int:
    if sys.flags.optimize:
        raise RuntimeError('探针需要启用断言；不要使用 Python -O 或 -OO')
    if len(sys.argv) > 1 and sys.argv[1] == '--_worker':
        scenario, root, output, *history = sys.argv[2:]
        _worker(Path(root), scenario, Path(output), *(Path(path) for path in history))
        return 0
    candidate = HERE.parents[3]
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--reference', type=Path, default=candidate.with_name('GTN-audit-source'))
    parser.add_argument('--scenario', choices=SCENARIOS, action='append', help='可重复；默认执行全部')
    args = parser.parse_args()
    reference = args.reference.resolve(strict=True)
    if reference == candidate:
        raise RuntimeError('候选与冻结 checkout 不得相同')
    _verify_oracle(reference)
    print(f'对照: {candidate.name} <-> {reference.name}@{ORACLE_HEAD}', flush=True)
    success = True
    with tempfile.TemporaryDirectory(prefix='gtn-content-parity-') as tmp:
        for scenario in dict.fromkeys(args.scenario or SCENARIOS):
            try:
                frozen = _execute(reference, scenario, Path(tmp, f'{scenario}-oracle'))
                history = _coop_history_cases(frozen) if scenario == 'coop-engine' else None
                if history is not None:
                    frozen = _execute(reference, scenario, Path(tmp, f'{scenario}-archive'), history=history)
                current = _execute(candidate, scenario, Path(tmp, f'{scenario}-next'), history=history)
                if delta := compare(expected_candidate_trace(frozen, scenario), current):
                    raise RuntimeError(delta)
            except (RuntimeError, subprocess.TimeoutExpired) as exc:
                print(f'FAIL {scenario}: {exc}', file=sys.stderr, flush=True)
                success = False
            else:
                print(f'PASS {scenario}: {len(frozen["steps"])} 步；'
                      f'{json.dumps(frozen["summary"], ensure_ascii=False)}', flush=True)
    _verify_oracle(reference)
    return 0 if success else 1


if __name__ == '__main__':
    raise SystemExit(main())
