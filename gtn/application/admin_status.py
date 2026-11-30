"""Build administrative status views and isolate copies of cached snapshots."""

from collections.abc import Callable, Collection, Iterable
from copy import deepcopy
from dataclasses import dataclass
from typing import Any, ContextManager, Protocol, TypeVar

Snapshot = dict[str, Any]
T = TypeVar('T')


class SnapshotLock(Protocol):
    def acquire(self, blocking: bool = True) -> bool: ...

    def release(self) -> None: ...


def _cached_copy(value: Snapshot, *, stale: bool = False) -> Snapshot:
    result = deepcopy(value)
    result['cached'] = True
    if stale:
        result['stale'] = True
    return result


def cached_snapshot(
    cache: Snapshot,
    lock: SnapshotLock,
    ttl: float,
    load: Callable[[], Snapshot],
    clock: Callable[[], float],
) -> Snapshot:
    now = clock()
    value = cache.get('data')
    cache_time = float(cache.get('ts') or 0)
    if value is not None and now - cache_time < ttl:
        return _cached_copy(value)
    if not lock.acquire(blocking=False):
        if value is not None:
            return _cached_copy(value, stale=True)
        lock.acquire()
    try:
        now = clock()
        value = cache.get('data')
        cache_time = float(cache.get('ts') or 0)
        if value is not None and now - cache_time < ttl:
            return _cached_copy(value)
        result = load()
        cache['ts'] = now
        cache['data'] = deepcopy(result)
        return result
    finally:
        lock.release()


@dataclass(frozen=True)
class AdminStatusPorts:
    lock: Callable[[], ContextManager[Any]]
    metrics: Callable[[], Snapshot]
    failed_metrics: Callable[[Exception], Snapshot]
    instance: Callable[[], Snapshot]
    build_players: Callable[[], list[Snapshot]]
    build_rooms: Callable[[], list[Snapshot]]
    players: Callable[[], dict[str, Snapshot]]
    room_count: Callable[[], int]
    events: Callable[[], Iterable[Snapshot]]
    suspicious_events: Callable[[int], list[Snapshot]]
    history: Callable[[], Collection[Snapshot]]


def _read_metrics(ports: AdminStatusPorts, errors: list[str]) -> Snapshot:
    try:
        return ports.metrics()
    except Exception as exc:
        errors.append(f'metrics: {exc}')
        return ports.failed_metrics(exc)


def _read(source: Callable[[], T], default: T, label: str, errors: list[str]) -> T:
    try:
        return source()
    except Exception as exc:
        errors.append(f'{label}: {exc}')
        return default


def _player_counts(players: list[Snapshot]) -> dict[str, int]:
    return {
        'online_players': len(players),
        'lobby_players': sum(1 for player in players if player.get('status') == 'lobby'),
        'story_players': sum(1 for player in players if player.get('story_online')),
    }


def build_full_status(ports: AdminStatusPorts) -> Snapshot:
    errors = []
    metrics = _read_metrics(ports, errors)
    with ports.lock():
        players = _read(ports.build_players, [], 'players', errors)
        rooms = _read(ports.build_rooms, [], 'rooms', errors)
        spectators = _read(
            lambda: sum(1 for player in ports.players().values() if player.get('status') == 'spectating'),
            0, 'spectators', errors,
        )
        events = _read(lambda: list(ports.events())[:120], [], 'events', errors)
        suspicious = _read(lambda: ports.suspicious_events(120), [], 'suspicious', errors)
        history = _read(lambda: list(ports.history())[:80], [], 'history', errors)
    if errors:
        metrics['status_errors'] = errors
    return {
        'success': True,
        'instance': ports.instance(),
        'metrics': metrics,
        'summary': {
            **_player_counts(players),
            'rooms': len(rooms),
            'spectators': spectators,
            'history_count': len(history),
        },
        'players': players,
        'rooms': rooms,
        'events': events,
        'suspicious_events': suspicious,
        'history': history,
    }


def build_light_status(ports: AdminStatusPorts) -> Snapshot:
    errors = []
    metrics = _read_metrics(ports, errors)
    with ports.lock():
        try:
            players = ports.build_players()
            counts = _player_counts(players)
            spectators = sum(1 for player in players if player.get('status') == 'spectating')
            rooms = ports.room_count()
        except Exception as exc:
            errors.append(f'summary: {exc}')
            counts = {'online_players': 0, 'lobby_players': 0, 'story_players': 0}
            spectators = rooms = 0
        try:
            history = len(ports.history())
        except Exception:
            history = 0
    if errors:
        metrics['status_errors'] = errors
    return {
        'success': True,
        'light': True,
        'instance': ports.instance(),
        'metrics': metrics,
        'summary': {**counts, 'rooms': rooms, 'spectators': spectators, 'history_count': history},
    }
