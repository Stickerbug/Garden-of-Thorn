"""In-memory solo checkpoints shared by undo, redo and failed-action rollback."""

from collections import deque
from dataclasses import dataclass
import copy
import pickle
from typing import Any, Callable
import zlib

from game_engine import GameEngine

HISTORY_LIMIT = 100
_SNAPSHOT_MAGIC = b'GTNS1\0'
_SHARED_ATTRS = GameEngine.DEEPCOPY_SHARED_ATTRS
_DETACHED_ATTRS = ('_solo_undo_stack', '_solo_redo_stack', *_SHARED_ATTRS)

Snapshot = bytes | bytearray | dict[str, Any] | GameEngine


@dataclass(frozen=True, slots=True)
class _PreparedRestore:
    state: dict[str, Any]
    undo_stack: deque[Snapshot]
    redo_stack: deque[Snapshot]
    revision: int | None


def initialize(engine: GameEngine | None) -> None:
    if engine is None:
        return
    engine._solo_undo_stack = deque(maxlen=HISTORY_LIMIT)
    engine._solo_redo_stack = deque(maxlen=HISTORY_LIMIT)


def _ensure_history(engine: GameEngine) -> None:
    if not hasattr(engine, '_solo_undo_stack') or not hasattr(engine, '_solo_redo_stack'):
        initialize(engine)


def capture_snapshot(engine: GameEngine | None) -> Snapshot | None:
    if engine is None:
        return None
    saved = {}
    for attr in _DETACHED_ATTRS:
        if hasattr(engine, attr):
            saved[attr] = getattr(engine, attr)
            try:
                delattr(engine, attr)
            except Exception:
                pass
    try:
        payload = pickle.dumps(engine, protocol=pickle.HIGHEST_PROTOCOL)
        return _SNAPSHOT_MAGIC + zlib.compress(payload, level=1)
    except Exception:
        restored = copy.deepcopy(engine)
        for attr in _SHARED_ATTRS:
            if attr in saved:
                setattr(restored, attr, saved[attr])
        return {'kind': 'deepcopy', 'engine': restored}
    finally:
        for attr, value in saved.items():
            setattr(engine, attr, value)


def capture_undo(engine: GameEngine) -> Snapshot | None:
    _ensure_history(engine)
    return capture_snapshot(engine)


def commit_undo(engine: GameEngine | None, snapshot: Snapshot | None) -> None:
    if engine is None or snapshot is None:
        return
    _ensure_history(engine)
    engine._solo_undo_stack.append(snapshot)
    engine._solo_redo_stack.clear()


def _prepare_restore(engine: GameEngine, snapshot: Snapshot) -> _PreparedRestore:
    """Decode and read the checkpoint state before committing any history changes."""
    undo_stack = getattr(engine, '_solo_undo_stack', deque(maxlen=HISTORY_LIMIT))
    redo_stack = getattr(engine, '_solo_redo_stack', deque(maxlen=HISTORY_LIMIT))
    training_revision = getattr(engine, '_solo_training_revision', None)
    shared = {
        attr: getattr(engine, attr)
        for attr in _SHARED_ATTRS
        if hasattr(engine, attr)
    }
    if isinstance(snapshot, (bytes, bytearray)) and bytes(snapshot).startswith(_SNAPSHOT_MAGIC):
        restored = pickle.loads(zlib.decompress(bytes(snapshot)[len(_SNAPSHOT_MAGIC):]))
        for attr, value in shared.items():
            setattr(restored, attr, value)
    elif isinstance(snapshot, dict) and snapshot.get('kind') == 'deepcopy':
        memo = {id(value): value for value in shared.values()}
        restored = copy.deepcopy(snapshot.get('engine'), memo)
        for attr, value in shared.items():
            setattr(restored, attr, value)
    else:
        memo = {id(value): value for value in shared.values()}
        restored = copy.deepcopy(snapshot, memo)
    state = restored.__dict__
    revision = training_revision + 1 if training_revision is not None else None
    return _PreparedRestore(state, undo_stack, redo_stack, revision)


def _install_restore(
    engine: GameEngine,
    prepared: _PreparedRestore,
    *,
    log_event: Callable[[str, str], None],
) -> None:
    engine.__dict__.clear()
    engine.__dict__.update(prepared.state)
    if prepared.revision is not None:
        engine._solo_training_revision = prepared.revision
    engine._solo_undo_stack = prepared.undo_stack
    engine._solo_redo_stack = prepared.redo_stack
    try:
        engine._bind_player_callbacks()
    except Exception as exc:
        log_event('error', f'solo restore callbacks failed: {exc}')


def restore_snapshot(
    engine: GameEngine | None,
    snapshot: Snapshot | None,
    *,
    log_event: Callable[[str, str], None],
) -> bool:
    if engine is None or snapshot is None:
        return False
    prepared = _prepare_restore(engine, snapshot)
    _install_restore(engine, prepared, log_event=log_event)
    return True


def step(
    engine: GameEngine,
    *,
    undo: bool,
    log_event: Callable[[str, str], None],
) -> bool:
    _ensure_history(engine)
    source, destination = engine._solo_undo_stack, engine._solo_redo_stack
    if not undo:
        source, destination = destination, source
    snapshot = source[-1] if source else None
    if snapshot is None:
        return False
    current = capture_snapshot(engine)
    prepared = _prepare_restore(engine, snapshot)
    source.pop()
    if current is not None:
        destination.append(current)
    _install_restore(engine, prepared, log_event=log_event)
    return True
