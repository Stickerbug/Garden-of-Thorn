"""Recovery for expired response windows and unreachable responders."""

from collections.abc import Callable
from dataclasses import dataclass
from typing import Any, Protocol


def team_response_pass_stalled(
    pending: dict[str, Any], live_pending: object, result: object, before_count: int, *,
    after_count: int | None = None,
) -> bool:
    """An open window must shrink after a successful pass."""
    if live_pending is not pending:
        return False
    if not isinstance(result, dict) or not result.get('success'):
        return True
    if after_count is None:
        after_count = len(pending.get('counter_cards') or [])
    return after_count >= before_count


class _ReportEvent(Protocol):
    def __call__(self, kind: str, message: str, /, **details: Any) -> None: ...


@dataclass(frozen=True, slots=True)
class RoomResponseRecovery:
    """Resolve expired or unreachable windows using the live host bindings."""

    wall_now: Callable[[], float]
    pending_created_at: Callable[[object], float | None]
    window_seconds: Callable[[], float]
    pending_responder_ids: Callable[[Any, dict[str, Any]], list[int]]
    responder_reachable: Callable[[Any, int], bool]
    report_event: _ReportEvent

    def _expire_pending_response_locked(self, room: Any, now: float | None = None) -> bool:
        """响应窗口超时（服务端时限）就自动替他「不反制」，不依赖客户端倒计时。"""
        now = now or self.wall_now()
        engine = getattr(room, 'engine', None)
        pending = getattr(engine, 'pending_response', None) if engine is not None else None
        created = self.pending_created_at(pending)
        if not pending or not created:
            return False
        age = now - created
        if age < self.window_seconds():
            return False
        if pending.get('forced_wait'):
            # 强制窗口到点兜底（正常路径由 schedule_forced_response_resolution 结算）。
            result = engine.resolve_forced_response()
            self.report_event(
                'warning',
                f'expire_forced_pending_response room={getattr(room, "room_id", "?")} '
                f'age={age:.1f} result={bool(isinstance(result, dict) and result.get("success"))}',
                room_id=getattr(room, 'room_id', None),
            )
            return True
        try:
            while getattr(engine, 'pending_response', None) is pending:
                responders = self.pending_responder_ids(room, pending)
                if not responders:
                    self.report_event(
                        'warning',
                        f'auto_expire_pending_response room={getattr(room, "room_id", "?")} age={age:.1f} no-responder',
                        room_id=getattr(room, 'room_id', None),
                    )
                    engine.pending_response = None
                    return True
                before_count = len(pending.get('counter_cards') or [])
                result = engine.handle_response(int(responders[0]), None)
                if getattr(room, 'mode', '') != '2v2':
                    break
                if team_response_pass_stalled(
                    pending, getattr(engine, 'pending_response', None), result, before_count,
                ):
                    raise RuntimeError('2v2 response timeout pass made no progress')
            self.report_event(
                'warning',
                f'auto_expire_pending_response room={getattr(room, "room_id", "?")} age={age:.1f}',
                room_id=getattr(room, 'room_id', None),
            )
            return True
        except Exception as exc:
            self.report_event(
                'error',
                f'auto_expire_pending_response failed room={getattr(room, "room_id", "?")}: {exc}',
                room_id=getattr(room, 'room_id', None),
            )
            engine.pending_response = None
            return True

    def _auto_resolve_unreachable_pending_response(self, room: Any, reason: str = 'unreachable') -> bool:
        engine = getattr(room, 'engine', None)
        pending = getattr(engine, 'pending_response', None) if engine is not None else None
        if not pending:
            return False
        try:
            while getattr(engine, 'pending_response', None) is pending:
                responders = self.pending_responder_ids(room, pending)
                if any(self.responder_reachable(room, ridx) for ridx in responders):
                    return False
                if responders:
                    responder_id = responders[0]
                else:
                    from .pending_response_projection import pending_response_player_id

                    player_id = pending_response_player_id(pending)
                    responder_id = 1 - player_id if player_id in (0, 1) else player_id
                before_count = len(pending.get('counter_cards') or [])
                result = engine.handle_response(responder_id, None)
                self.report_event(
                    'warning',
                    f'auto_resolve_unreachable_pending_response room={getattr(room, "room_id", "?")} '
                    f'responder={responder_id} reason={reason}',
                    room_id=getattr(room, 'room_id', None),
                )
                if getattr(room, 'mode', '') != '2v2':
                    break
                if team_response_pass_stalled(
                    pending, getattr(engine, 'pending_response', None), result, before_count,
                ):
                    raise RuntimeError('2v2 response pass made no progress')
        except Exception as exc:
            self.report_event(
                'error',
                f'auto_resolve_unreachable_pending_response failed room={getattr(room, "room_id", "?")}: {exc}',
                room_id=getattr(room, 'room_id', None),
            )
            engine.pending_response = None
        return True
