"""Build administrative status views and isolate copies of cached snapshots."""

from collections.abc import Callable, Collection, Iterable, Mapping
from copy import deepcopy
from dataclasses import dataclass
from typing import Any, ContextManager, Protocol, TypeVar

from gtn.application.match_appearance import public_avatar_kind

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


def _avatar_fields(source: Mapping[str, Any]) -> Snapshot:
    skin = source.get('skin')
    return {
        'skin': dict(skin) if isinstance(skin, Mapping) else None,
        'avatar_kind': public_avatar_kind(source.get('avatar_kind')),
    }


def _player_roster_row(sid: str, source: Snapshot, *, story_user_id: int | None = None) -> Snapshot:
    story_only = story_user_id is not None
    return {
        'sid': sid,
        'nickname': source.get('nickname', '?'),
        'user_id': story_user_id if story_only else source.get('user_id'),
        'player_id': source.get('account_player_id') or '',
        'status': 'story' if story_only else source.get('status', ''),
        'room_id': None if story_only else source.get('room_id'),
        'spectating_room': None if story_only else source.get('spectating_room'),
        'mode': 'story' if story_only else source.get('mode', '1v1'),
        'beta_mode': bool(source.get('beta_mode')),
        'mods': [] if story_only else source.get('mods_list', []),
        'ip': source.get('ip') or '',
        'kickable': not story_only,
        'story_online': story_only,
        **_avatar_fields(source),
    }


def build_admin_players(
    players: Mapping[str, Snapshot], *, beta_mode: bool,
    active_story_presences: Callable[[bool], Iterable[Snapshot]],
) -> list[Snapshot]:
    result = []
    socket_rows_by_user_id = {}
    for sid, player in players.items():
        if bool(player.get('beta_mode', False)) != bool(beta_mode):
            continue
        row = _player_roster_row(sid, player)
        result.append(row)
        try:
            user_id = int(player.get('user_id') or 0)
        except (TypeError, ValueError):
            user_id = 0
        if user_id and user_id not in socket_rows_by_user_id:
            socket_rows_by_user_id[user_id] = row
    for presence in active_story_presences(beta_mode):
        user_id = int(presence.get('user_id') or 0)
        socket_row = socket_rows_by_user_id.get(user_id)
        if socket_row is not None:
            socket_row['story_online'] = True
            socket_row['story_last_seen'] = presence.get('last_seen')
            socket_row['story_ip'] = presence.get('ip') or ''
            continue
        row = _player_roster_row(f'story:{user_id}', presence, story_user_id=user_id)
        row['story_last_seen'] = presence.get('last_seen')
        result.append(row)
    return result


def build_admin_rooms(
    rooms: Mapping[int | str, Any], *, beta_mode: bool, player_is_online: Callable[[str], bool],
    room_player_profile: Callable[[Any, str], Mapping[str, Any]],
) -> list[Snapshot]:
    result = []
    for rid, room in rooms.items():
        if bool(getattr(room, 'beta_mode', False)) != bool(beta_mode):
            continue
        e = room.engine
        names = []
        avatars = []
        disconnected = []
        for psid in room.player_sids:
            profile = room_player_profile(room, psid)
            names.append(profile.get('nickname') or '?')
            avatars.append(_avatar_fields(profile))
            disconnected.append(not player_is_online(psid))
        result.append({
            'room_id': rid,
            'mode': room.mode,
            'beta_mode': bool(getattr(room, 'beta_mode', False)),
            'players': names,
            'player_avatars': avatars,
            'player_sids': list(room.player_sids),
            'disconnected': disconnected,
            'phase': getattr(e, 'phase', ''),
            'round': getattr(e, 'round_num', 0),
            'current_player': getattr(e, 'current_player', None),
            'game_over': bool(getattr(e, 'game_over', False)),
            'winner': getattr(e, 'winner', None),
            'winning_team': getattr(e, 'winning_team', None),
            'spectators': len(room.spectators),
            'log_total': len(getattr(e, 'log', [])),
        })
    return result


def admin_online_user_map(players: Iterable[Snapshot]) -> dict[str, Snapshot]:
    online = {}
    for player in players:
        nickname = player.get('nickname')
        if not nickname:
            continue
        online[str(nickname).lower()] = {
            'sid': player.get('sid'),
            'status': player.get('status', ''),
            'mode': player.get('mode', '1v1'),
            'room_id': player.get('room_id'),
            'spectating_room': player.get('spectating_room'),
            'ip': player.get('ip') or player.get('story_ip') or '',
            'story_online': bool(player.get('story_online')),
        }
    return online


@dataclass(frozen=True)
class RuntimeMetricsPorts:
    clock: Callable[[], float]
    iso_now: Callable[[], str]
    started_at: Callable[[], float]
    operating_system: Callable[[], Any]
    disk_usage: Callable[[str], Any]
    base_dir: Callable[[], str]
    db_path: Callable[[], str]
    max_storage_files: Callable[[], int]
    resource_breakdown_cache: Callable[[], Snapshot]
    resource_breakdown_cache_seconds: Callable[[], float]
    file_size: Callable[[str], int]
    dir_size: Callable[[str], Snapshot]
    db_storage_usage: Callable[[], Snapshot]
    resource_breakdown: Callable[[], Snapshot]
    server_profile: Callable[[], Snapshot]
    psutil: Callable[[], Any]
    psutil_process: Callable[[], Any]
    record_resource_sample: Callable[[Snapshot], None]
    resource_history_payload: Callable[[], Snapshot]
    socket_metrics_payload: Callable[[], Snapshot]
    r2_health_snapshot: Callable[[], Snapshot]


@dataclass(frozen=True)
class RuntimeMetricsCollector:
    """Collect a live metrics sample using the host's current state and probes."""

    ports: RuntimeMetricsPorts

    def _file_size(self, path):
        try:
            os = self.ports.operating_system()
            return os.path.getsize(path) if path and os.path.exists(path) else 0
        except OSError:
            return 0

    def _dir_size(self, path, max_files=None):
        max_files = self.ports.max_storage_files() if max_files is None else max_files
        os = self.ports.operating_system()
        total = 0
        files = 0
        if not path or not os.path.exists(path):
            return {'path': path, 'bytes': 0, 'files': 0, 'truncated': False}
        for root, dirs, filenames in os.walk(path):
            dirs[:] = [
                d for d in dirs
                if d not in {'.git', '__pycache__', 'node_modules', '.venv', 'venv', '.pytest_cache', '.mypy_cache'}
            ]
            for filename in filenames:
                try:
                    total += os.path.getsize(os.path.join(root, filename))
                except OSError:
                    pass
                files += 1
                if files >= max_files:
                    return {'path': path, 'bytes': total, 'files': files, 'truncated': True}
        return {'path': path, 'bytes': total, 'files': files, 'truncated': False}

    def _db_storage_usage(self):
        db_path = self.ports.db_path()
        files = [
            {'name': 'sqlite', 'path': db_path, 'bytes': self.ports.file_size(db_path)},
            {'name': 'wal', 'path': f'{db_path}-wal', 'bytes': self.ports.file_size(f'{db_path}-wal')},
            {'name': 'shm', 'path': f'{db_path}-shm', 'bytes': self.ports.file_size(f'{db_path}-shm')},
        ]
        return {
            'path': db_path,
            'bytes': sum(item['bytes'] for item in files),
            'files': files,
        }

    def _resource_breakdown(self):
        now = self.ports.clock()
        cache = self.ports.resource_breakdown_cache()
        cached = cache.get('data')
        if cached is not None and now - float(cache.get('ts') or 0) < self.ports.resource_breakdown_cache_seconds():
            return cached
        base_dir = self.ports.base_dir()
        os = self.ports.operating_system()
        static_dir = os.path.join(base_dir, 'static')
        mods_dir = os.path.join(base_dir, 'mods')
        templates_dir = os.path.join(base_dir, 'templates')
        logs_dir = os.path.join(base_dir, 'logs')
        data = {
            'base_dir': base_dir,
            'database': self.ports.db_storage_usage(),
            'directories': [
                {'label': '项目代码目录', **self.ports.dir_size(base_dir)},
                {'label': '静态资源 static', **self.ports.dir_size(static_dir)},
                {'label': '官方模组 mods', **self.ports.dir_size(mods_dir)},
                {'label': '页面模板 templates', **self.ports.dir_size(templates_dir)},
                {'label': '日志目录 logs', **self.ports.dir_size(logs_dir)},
            ],
        }
        cache['ts'] = now
        cache['data'] = data
        return data

    def _collect_runtime_metrics(self):
        uptime = max(0, int(self.ports.clock() - self.ports.started_at()))
        metrics_errors = []
        try:
            root_usage = self.ports.disk_usage('/')
            disk_payload = {
                'path': '/',
                'total': root_usage.total,
                'used': root_usage.used,
                'free': root_usage.free,
                'percent': round(root_usage.used / root_usage.total * 100, 1) if root_usage.total else None,
                'ephemeral': False,
            }
        except Exception as exc:
            metrics_errors.append(f'disk_usage: {exc}')
            disk_payload = {
                'path': '/',
                'total': None,
                'used': None,
                'free': None,
                'percent': None,
                'ephemeral': False,
                'error': str(exc),
            }
        os = self.ports.operating_system()
        loadavg = None
        if hasattr(os, 'getloadavg'):
            try:
                loadavg = list(os.getloadavg())
            except OSError:
                loadavg = None
        try:
            storage_breakdown = self.ports.resource_breakdown()
        except Exception as exc:
            metrics_errors.append(f'resource_breakdown: {exc}')
            storage_breakdown = {
                'base_dir': self.ports.base_dir(),
                'database': {'bytes': 0, 'files': []},
                'directories': [],
                'error': str(exc),
            }
        metrics = {
            'time': self.ports.iso_now(),
            'uptime_seconds': uptime,
            'server_profile': self.ports.server_profile(),
            'disk': disk_payload,
            'loadavg': loadavg,
            'process': {
                'pid': os.getpid(),
                'cpu_percent': None,
                'memory_rss': None,
                'memory_vms': None,
                'threads': None,
                'fds': None,
            },
            'system': {
                'cpu_percent': None,
                'cpu_count': os.cpu_count(),
                'cpu_count_physical': None,
                'memory_total': None,
                'memory_used': None,
                'memory_available': None,
                'memory_percent': None,
                'swap_total': None,
                'swap_used': None,
                'swap_percent': None,
            },
            'network': {
                'bytes_sent': None,
                'bytes_recv': None,
            },
            'storage_breakdown': storage_breakdown,
        }
        psutil = self.ports.psutil()
        metrics['psutil_available'] = psutil is not None
        if psutil is not None and (process := self.ports.psutil_process()) is not None:
            try:
                mem = process.memory_info()
                vm = psutil.virtual_memory()
                swap = psutil.swap_memory()
                try:
                    fds = process.num_fds()
                except Exception:
                    fds = None
                try:
                    net = psutil.net_io_counters()
                except Exception:
                    net = None
                metrics['process'].update({
                    'cpu_percent': process.cpu_percent(interval=None),
                    'memory_rss': mem.rss,
                    'memory_vms': getattr(mem, 'vms', None),
                    'threads': process.num_threads(),
                    'fds': fds,
                })
                metrics['system'].update({
                    'cpu_percent': psutil.cpu_percent(interval=None),
                    'cpu_count': psutil.cpu_count(logical=True),
                    'cpu_count_physical': psutil.cpu_count(logical=False),
                    'memory_total': vm.total,
                    'memory_used': vm.used,
                    'memory_available': vm.available,
                    'memory_percent': vm.percent,
                    'swap_total': swap.total,
                    'swap_used': swap.used,
                    'swap_percent': swap.percent,
                })
                if net is not None:
                    metrics['network'].update({
                        'bytes_sent': net.bytes_sent,
                        'bytes_recv': net.bytes_recv,
                    })
            except Exception as exc:
                metrics_errors.append(f'psutil: {exc}')
        self.ports.record_resource_sample(metrics)
        metrics['resource_history'] = self.ports.resource_history_payload()
        metrics['socket'] = self.ports.socket_metrics_payload()
        try:
            metrics['r2'] = self.ports.r2_health_snapshot()
        except Exception as exc:
            metrics_errors.append(f'r2_health: {exc}')
            metrics['r2'] = {'last_error': str(exc)}
        if metrics_errors:
            metrics['metrics_error'] = '; '.join(metrics_errors)
        return metrics
