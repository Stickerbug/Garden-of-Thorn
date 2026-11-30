"""Opt-in wire comparison for one GTN event, not an application entry point."""

from __future__ import annotations

import argparse
import asyncio
from collections import deque
from collections.abc import Callable, Iterator
from contextlib import ExitStack, asynccontextmanager, contextmanager
from dataclasses import dataclass, field
from importlib.metadata import version
from importlib.util import module_from_spec, spec_from_file_location
import json
import logging
import os
from pathlib import Path
import socket
import subprocess
import sys
from threading import Lock, Thread, enumerate as running_threads
import time
from typing import TYPE_CHECKING, Any, Protocol, cast
from urllib.parse import urlencode

if TYPE_CHECKING:
    from engineio.packet import Packet as EnginePacket
    from gtn.transport.latency_pong import LatencyPong
    from requests import Session
    from socketio.packet import Packet as SocketPacket
    from websocket import WebSocket


LOOPBACK = "127.0.0.1"
SOCKET_PATH = "socket.io"
DEADLINE = 4.0
WORKER_TIMEOUT = 40
HOSTS = ("threading", "asgi")
CASES = (("polling",), ("polling", "websocket"), ("websocket",))
PING_VALUES = ((20, 21, 22), (30, 31, 32))
WINDOWS_ENV = ("SYSTEMROOT", "WINDIR")
ISOLATED_ENV = {*WINDOWS_ENV, "NO_PROXY", "LC_CTYPE"}
FORBIDDEN_IMPORTS = {"app", "db", "eventlet"}


def require(condition: bool, message: str) -> None:
    if not condition:
        raise AssertionError(message)


def preflight() -> dict[str, str]:
    require(sys.flags.isolated == 1 and sys.dont_write_bytecode, "run Python with -I -B")
    require(sys.implementation.name == "cpython" and sys.version_info[:2] == (3, 12),
            "probe pins target CPython 3.12")
    require(sys.prefix != sys.base_prefix, "dedicated virtual environment required")
    config = (Path(sys.prefix) / "pyvenv.cfg").read_text(encoding="utf-8")
    settings = dict(
        (key.strip().lower(), value.strip().lower())
        for key, _, value in (line.partition("=") for line in config.splitlines())
    )
    require(settings.get("include-system-site-packages") == "false", "system packages must be disabled")
    deps = Path(__file__).with_name("requirements.txt").read_text(encoding="utf-8")
    pins = dict(line.strip().split("==", 1) for line in deps.splitlines()
                if line.strip() and not line.lstrip().startswith("#"))
    for name, expected in pins.items():
        got = version(name)
        require(got == expected, f"{name}: expected {expected}, found {got}")
    return pins


def wait_until(ready: Callable[[], bool], label: str, timeout: float = DEADLINE) -> None:
    deadline = time.monotonic() + timeout
    while not ready():
        require(time.monotonic() < deadline, f"timed out: {label}")
        time.sleep(0.01)


def install_isolation_guard() -> Callable[[], int]:
    """Allow TCP only to ephemeral IPv4 loopback sockets bound by this worker.

    Windows' socketpair implementation also uses an ephemeral loopback bind.
    Keep references until exit so forgetting to close a bound socket fails the probe.
    This audit hook is a fixture guard, not an OS sandbox for untrusted code.
    """
    require(set(os.environ) <= ISOLATED_ENV, "worker requires a scrubbed environment")
    require(os.environ.get("NO_PROXY") == LOOPBACK, "worker proxy bypass not set")
    require(FORBIDDEN_IMPORTS.isdisjoint(sys.modules), "application modules must not be loaded")
    bindings: list[socket.socket] = []
    lock = Lock()
    write_flags = os.O_WRONLY | os.O_RDWR | os.O_CREAT | os.O_TRUNC | os.O_APPEND
    mutations = {
        "os.mkdir", "os.rmdir", "os.remove", "os.chmod", "os.utime", "os.truncate",
        "os.rename", "os.link", "os.symlink", "os.chown",
    }

    def guard(event: str, args: tuple[Any, ...]) -> None:
        if event == "import" and args[0].partition(".")[0] in FORBIDDEN_IMPORTS:
            raise PermissionError(f"probe blocked module import: {args[0]}")
        if event == "socket.bind":
            sock, addr = args
            if sock.family == socket.AF_INET and sock.type == socket.SOCK_STREAM and addr == (LOOPBACK, 0):
                with lock:
                    bindings.append(sock)
                return
        if event == "socket.connect":
            sock, addr = args
            if sock.family == socket.AF_INET and sock.type == socket.SOCK_STREAM and isinstance(addr, tuple):
                with lock:
                    for listener in bindings:
                        try:
                            if listener.getsockname() == addr and addr[0] == LOOPBACK and addr[1] != 0:
                                return
                        except OSError:
                            pass  # A previously recorded socket has since been closed.
        if event in {"socket.getaddrinfo", "socket.gethostbyname", "socket.gethostbyname_ex"}:
            if args[0] in (LOOPBACK, LOOPBACK.encode()):
                return
        if event == "socket.gethostbyaddr" and args[0] == LOOPBACK:
            # socketserver attempts a reverse lookup; let getfqdn fall back to the literal IP.
            raise PermissionError("probe disabled reverse DNS")
        if (event in {"socket.bind", "socket.connect", "socket.getaddrinfo", "socket.gethostbyname",
                      "socket.gethostbyname_ex", "socket.gethostbyaddr", "socket.sendto", "socket.sendmsg",
                      "sqlite3.connect", "os.system", "os.exec", "os.spawn", "os.posix_spawn"}
                or event.startswith(("subprocess.", "os.startfile"))
                or event in mutations
                or (event == "open" and args[2] & write_flags)):
            raise PermissionError(f"probe blocked operation: {event}")

    def check_closed() -> int:
        require(bindings and all(sock.fileno() == -1 for sock in bindings), "worker retained a bound socket")
        require(FORBIDDEN_IMPORTS.isdisjoint(sys.modules), "application modules were loaded")
        return len(bindings)

    sys.addaudithook(guard)
    return check_closed


@dataclass
class Connections:
    active: set[str] = field(default_factory=set)
    opened: int = 0
    closed: int = 0
    lock: Lock = field(default_factory=Lock)

    def connect(self, sid: str) -> None:
        with self.lock:
            require(sid not in self.active, "duplicated server connect")
            self.active.add(sid)
            self.opened += 1

    def disconnect(self, sid: str) -> None:
        with self.lock:
            self.active.remove(sid)
            self.closed += 1

    def counts(self) -> tuple[int, int, int]:
        with self.lock:
            return len(self.active), self.opened, self.closed


class PongBuilder(Protocol):
    def __call__(self, safe_t: int | None, *, now: Callable[[], float]) -> LatencyPong: ...


def load_payload_builder() -> PongBuilder:
    # -I excludes the worktree from sys.path. Load only this exact module, after the worker guard.
    path = Path(__file__).resolve().parents[3] / "gtn" / "transport" / "latency_pong.py"
    spec = spec_from_file_location("_gtn_probe_latency_pong", path)
    if spec is None or spec.loader is None:
        raise ImportError(f"missing probe payload module: {path}")
    module = module_from_spec(spec)
    spec.loader.exec_module(module)
    return cast(PongBuilder, module.build_latency_pong)


def fixture_safe_t(data: dict[str, int]) -> int:
    # These fixtures only send normal in-range integers. The production host owns all gates.
    t = data["t"]
    require(type(t) is int and t in PING_VALUES[0] + PING_VALUES[1], "not a probe fixture value")
    return t


# These short heartbeats and disabled monitor/async handler tasks are fixture settings, not GTN rollout defaults.
OPTIONS = {"monitor_clients": False, "ping_interval": 1, "ping_timeout": 4, "async_handlers": False}


def engine_connections_closed(engine: Any) -> bool:
    # Some polling closes leave a closed entry until the next poll or server cleanup.
    return all(sock.closed for sock in tuple(engine.sockets.values()))


@contextmanager
def threaded_host(connections: Connections, build_payload: PongBuilder) -> Iterator[str]:
    from flask import Flask, request
    from flask_socketio import SocketIO
    from werkzeug.serving import WSGIRequestHandler, make_server

    class UpgradeRequestHandler(WSGIRequestHandler):
        def run_wsgi(self) -> None:
            if (self.path.partition("?")[0] == f"/{SOCKET_PATH}/"
                    and self.headers.get("Upgrade", "").lower() == "websocket"):
                # simple-websocket owns this socket after the upgrade. Do not
                # let the Werkzeug dev server parse another HTTP request on it.
                self.close_connection = True
            super().run_wsgi()

    flask_app = Flask(__name__, static_folder=None)
    sio = SocketIO(flask_app, async_mode="threading", path=SOCKET_PATH, **OPTIONS)
    require(sio.async_mode == "threading", "wrong Flask-SocketIO backend")

    @sio.on("connect")
    def on_connect(auth: object | None = None) -> None:
        connections.connect(request.sid)

    @sio.on("disconnect")
    def on_disconnect(reason: str) -> None:
        connections.disconnect(request.sid)

    @sio.on("latency_ping")
    def on_ping(data: dict[str, int]) -> None:
        sio.emit("latency_pong", build_payload(fixture_safe_t(data), now=time.time), to=request.sid)

    web = make_server(LOOPBACK, 0, flask_app, threaded=True, request_handler=UpgradeRequestHandler)
    thread = Thread(target=web.serve_forever, kwargs={"poll_interval": 0.05}, daemon=True, name="probe-wsgi")
    try:
        thread.start()
        try:
            yield f"http://{LOOPBACK}:{web.port}"
            wait_until(lambda: engine_connections_closed(sio.server.eio), "threading Engine.IO disconnects")
            if sio.server.eio.sockets:
                sio.server.eio.disconnect()
            require(not sio.server.eio.sockets, "threading Engine.IO retained a session")
        finally:
            try:
                sio.server.shutdown()
            finally:
                web.shutdown()
                thread.join(DEADLINE)
                require(not thread.is_alive(), "WSGI server did not stop")
    finally:
        web.server_close()


@contextmanager
def asgi_host(connections: Connections, build_payload: PongBuilder) -> Iterator[str]:
    import socketio
    from starlette.applications import Starlette
    import uvicorn

    sio = socketio.AsyncServer(async_mode="asgi", **OPTIONS)
    require(sio.async_mode == "asgi", "wrong Socket.IO ASGI backend")

    @sio.on("connect")
    async def on_connect(sid: str, environ: dict[str, object], auth: object | None = None) -> None:
        connections.connect(sid)

    @sio.on("disconnect")
    async def on_disconnect(sid: str, reason: str) -> None:
        connections.disconnect(sid)

    @sio.on("latency_ping")
    async def on_ping(sid: str, data: dict[str, int]) -> None:
        await sio.emit("latency_pong", build_payload(fixture_safe_t(data), now=time.time), to=sid)

    lifecycle: list[str] = []

    @asynccontextmanager
    async def lifespan(application: Starlette):
        lifecycle.append("started")
        try:
            yield
        finally:
            require(engine_connections_closed(sio.eio), "ASGI Engine.IO has a live connection at shutdown")
            if sio.eio.sockets:
                await asyncio.wait_for(sio.eio.disconnect(), DEADLINE)
            require(not sio.eio.sockets, "ASGI Engine.IO retained a session")
            await asyncio.wait_for(sio.shutdown(), DEADLINE)
            lifecycle.append("stopped")

    http_app = Starlette(lifespan=lifespan)
    wire_app = socketio.ASGIApp(sio, other_asgi_app=http_app, socketio_path=SOCKET_PATH)
    config = uvicorn.Config(wire_app, host=LOOPBACK, port=0, ws="wsproto", lifespan="on",
                            proxy_headers=False, access_log=False, log_config=None,
                            timeout_graceful_shutdown=DEADLINE)
    web = uvicorn.Server(config)
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as listener:
        listener.bind((LOOPBACK, 0))
        listener.listen()
        url = f"http://{LOOPBACK}:{listener.getsockname()[1]}"
        thread = Thread(target=web.run, kwargs={"sockets": [listener]}, daemon=True, name="probe-asgi")
        thread.start()
        try:
            wait_until(lambda: web.started or not thread.is_alive(), "start Uvicorn")
            require(web.started and lifecycle == ["started"], "ASGI lifespan startup not observed")
            yield url
        finally:
            web.should_exit = True
            thread.join(2 * DEADLINE + 1)
            require(not thread.is_alive(), "Uvicorn server did not stop")
        require(lifecycle == ["started", "stopped"], "ASGI lifespan did not complete")
        require(not web.server_state.connections and not web.server_state.tasks, "Uvicorn retained live work")


@dataclass
class Peer:
    """Synchronous, text-only EIO4/SIO5 client for these three normal paths."""

    url: str
    http: Session
    initial: str
    ws: WebSocket | None = None
    engine_sid: str | None = None
    socket_sid: str | None = None
    pending: deque[EnginePacket] = field(default_factory=deque)

    def address(self, transport: str) -> str:
        params = {"EIO": "4", "transport": transport}
        if self.engine_sid is not None:
            params["sid"] = self.engine_sid
        base = self.url if transport == "polling" else self.url.replace("http://", "ws://", 1)
        return f"{base}/{SOCKET_PATH}/?{urlencode(params)}"

    def poll(self, method: str, timeout: float, body: str | None = None) -> str:
        response = self.http.request(method, self.address("polling"), data=body,
                                     headers={"Content-Type": "text/plain; charset=UTF-8"} if body else None,
                                     timeout=timeout, allow_redirects=False)
        require(response.status_code == 200, f"polling {method} returned HTTP {response.status_code}")
        return response.text

    def send(self, *packets: EnginePacket) -> None:
        from engineio.payload import Payload

        if self.ws is not None:
            self.ws.settimeout(DEADLINE)
            for packet in packets:
                self.ws.send(packet.encode())
        else:
            body = Payload(packets=list(packets)).encode()
            require(self.poll("POST", DEADLINE, body) == "OK", "polling POST was not acknowledged by HTTP")

    def read_engine(self, deadline: float) -> EnginePacket:
        from engineio.packet import Packet
        from engineio.payload import Payload

        remaining = deadline - time.monotonic()
        require(remaining > 0, "timed out waiting for an Engine.IO packet")
        if self.ws is not None:
            self.ws.settimeout(remaining)
            encoded = self.ws.recv()
            require(type(encoded) is str and bool(encoded), "expected an Engine.IO text frame")
            return Packet(encoded_packet=encoded)
        if not self.pending:
            payload = self.poll("GET", remaining)
            self.pending.extend(Payload(encoded_payload=payload).packets)
            require(bool(self.pending), "empty Engine.IO polling response")
        return self.pending.popleft()

    def read_open(self) -> None:
        from engineio import packet as eio

        opened = self.read_engine(time.monotonic() + DEADLINE)
        require(opened.packet_type == eio.OPEN and type(opened.data) is dict, "expected Engine.IO OPEN")
        sid = opened.data.get("sid")
        require(type(sid) is str and bool(sid), "missing Engine.IO SID")
        self.engine_sid = sid
        require(opened.data.get("upgrades") == (["websocket"] if self.initial == "polling" else []),
                "wrong Engine.IO upgrades advertisement")

    def read_socket(self, expected_type: int) -> SocketPacket:
        from engineio import packet as eio
        from socketio import packet as sio

        deadline = time.monotonic() + DEADLINE
        while True:
            wire = self.read_engine(deadline)
            if wire.packet_type == eio.PING:
                self.send(eio.Packet(eio.PONG, data=wire.data))
            elif wire.packet_type != eio.NOOP:
                require(wire.packet_type == eio.MESSAGE and type(wire.data) is str, "expected Socket.IO text")
                message = sio.Packet(encoded_packet=wire.data)
                require(message.packet_type == expected_type and (message.namespace or "/") == "/"
                        and message.id is None, "unexpected Socket.IO packet")
                return message

    def connect(self, negotiate: str) -> None:
        from engineio import packet as eio
        from socketio import packet as sio
        from websocket import create_connection

        if self.initial == "polling":
            self.read_open()
        if negotiate == "websocket":
            self.ws = create_connection(self.address("websocket"), timeout=DEADLINE, http_no_proxy=[LOOPBACK])
            require(self.ws.getstatus() == 101, "WebSocket handshake did not return HTTP 101")
            if self.initial == "polling":
                # Reuse the OPEN SID, require the probe reply, then commit the upgrade.
                self.send(eio.Packet(eio.PING, data="probe"))
                probe = self.read_engine(time.monotonic() + DEADLINE)
                require(probe.packet_type == eio.PONG and probe.data == "probe", "WebSocket probe failed")
                self.send(eio.Packet(eio.UPGRADE))
            else:
                self.read_open()
        self.send(eio.Packet(eio.MESSAGE, data=sio.Packet(sio.CONNECT).encode()))
        joined = self.read_socket(sio.CONNECT)
        require(type(joined.data) is dict, "missing Socket.IO connect response")
        self.socket_sid = joined.data.get("sid")
        require(type(self.socket_sid) is str and bool(self.socket_sid), "missing Socket.IO SID")

    def quiet_through_heartbeat(self) -> None:
        from engineio import packet as eio
        from websocket import WebSocketTimeoutException

        deadline = time.monotonic() + DEADLINE
        while True:
            wire = self.read_engine(deadline)
            if wire.packet_type == eio.NOOP:
                continue
            require(wire.packet_type == eio.PING, "unexpected duplicate or cross-client delivery")
            self.send(eio.Packet(eio.PONG, data=wire.data))
            break
        require(not self.pending, "unexpected trailing polling packet")
        if self.ws is not None:
            self.ws.settimeout(0.15)
            try:
                self.ws.recv()
            except WebSocketTimeoutException:
                return
            raise AssertionError("unexpected trailing WebSocket packet")

    def close(self) -> None:
        from engineio import packet as eio
        from socketio import packet as sio

        packets = []
        if self.socket_sid is not None:
            packets.append(eio.Packet(eio.MESSAGE, data=sio.Packet(sio.DISCONNECT).encode()))
        try:
            if self.ws is not None:
                if packets:
                    self.send(*packets)
            elif self.engine_sid is not None:
                # One synchronous final POST with no outstanding long poll. This
                # avoids racing a client-side write loop against local disconnect.
                self.send(*packets, eio.Packet(eio.CLOSE))
        finally:
            if self.ws is not None:
                self.ws.close(timeout=DEADLINE)


@contextmanager
def open_peer(url: str, transports: tuple[str, ...]) -> Iterator[Peer]:
    from requests import Session

    with Session() as http:
        http.trust_env = False
        peer = Peer(url, http, transports[0])
        try:
            peer.connect(transports[-1])
            yield peer
        finally:
            peer.close()


def send_ping(peer: Peer, value: int) -> int:
    from engineio import packet as eio
    from socketio import packet as sio

    lower = time.time_ns() // 1_000_000
    message = sio.Packet(sio.EVENT, data=["latency_ping", {"t": value}])
    peer.send(eio.Packet(eio.MESSAGE, data=message.encode()))
    reply = peer.read_socket(sio.EVENT).data
    upper = time.time_ns() // 1_000_000
    require(type(reply) is list and len(reply) == 2 and reply[0] == "latency_pong", "wrong event reply")
    pkt = reply[1]
    require(type(pkt) is dict and set(pkt) == {"t", "server_time"}, "wrong latency_pong shape")
    require(type(pkt["t"]) is int and pkt["t"] == value, "wrong latency_pong echo")
    now = pkt["server_time"]
    require(type(now) is int and lower <= now <= upper, "invalid server_time wall-clock milliseconds")
    return pkt["t"]


def exercise(url: str, connections: Connections) -> dict[str, object]:
    results: dict[str, object] = {}
    for index, transports in enumerate(CASES):
        total = 2 * (index + 1)
        with ExitStack() as stack:
            peers = [stack.enter_context(open_peer(url, transports)) for _ in PING_VALUES]
            require(len({peer.engine_sid for peer in peers}) == 2, "probe needs two distinct Engine.IO SIDs")
            require(len({peer.socket_sid for peer in peers}) == 2, "probe needs two distinct Socket.IO SIDs")
            require(connections.counts() == (2, total, 2 * index), "wrong server connect count")
            echoes: list[list[int]] = [[] for _ in peers]
            for pair in zip(*PING_VALUES):
                for i, (peer, value) in enumerate(zip(peers, pair)):
                    echoes[i].append(send_ping(peer, value))
            for peer in peers:
                peer.quiet_through_heartbeat()
            require(connections.counts() == (2, total, 2 * index), "silent peer did not stay connected")
            results["+".join(transports)] = {
                "connections": [{"initial": p.initial, "negotiated": "websocket" if p.ws else "polling"} for p in peers],
                "echoes_by_sender": echoes,
            }
        wait_until(lambda: connections.counts() == (0, total, total), "both server disconnects")
    return results

def worker(backend: str) -> dict[str, object]:
    check_closed = install_isolation_guard()
    logging.basicConfig(level=logging.WARNING)
    logging.getLogger("werkzeug").setLevel(logging.WARNING)
    before = set(running_threads())
    connections = Connections()
    build_payload = load_payload_builder()
    with {"threading": threaded_host, "asgi": asgi_host}[backend](connections, build_payload) as url:
        cases = exercise(url, connections)
    wait_until(lambda: set(running_threads()) <= before, "all probe threads to finish")
    active, opened, closed = connections.counts()
    return {"backend": backend, "cases": cases, "opened": opened, "closed": closed,
            "active_after_teardown": active, "closed_bound_sockets": check_closed()}


def run_workers() -> dict[str, object]:
    env = {key: os.environ[key] for key in WINDOWS_ENV if key in os.environ}
    env["NO_PROXY"] = LOOPBACK
    reports: dict[str, Any] = {}
    for name in HOSTS:
        proc = subprocess.run([sys.executable, "-I", "-B", str(Path(__file__).resolve()), "--worker", name],
                              env=env, capture_output=True, encoding="utf-8", errors="replace",
                              timeout=WORKER_TIMEOUT, check=False)
        require(proc.returncode == 0 and not proc.stderr.strip(),
                f"{name} worker exit={proc.returncode}\n{proc.stderr.strip()}\n{proc.stdout.strip()}")
        reports[name] = json.loads(proc.stdout)
    require(reports["threading"]["cases"] == reports["asgi"]["cases"], "normalized wire results differ")
    return {"result": "normal-event parity", "hosts": reports}


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--worker", choices=HOSTS, help=argparse.SUPPRESS)
    args = parser.parse_args()
    pins = preflight()
    if args.worker:
        print(json.dumps(worker(args.worker), sort_keys=True))
    else:
        print(json.dumps({**run_workers(), "python": sys.version.split()[0], "pins": pins}, sort_keys=True))


if __name__ == "__main__":
    main()
