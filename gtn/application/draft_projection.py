"""Shared projections for draft progress and pregame seat updates."""

from __future__ import annotations

from collections.abc import Callable, Collection
from dataclasses import dataclass
from typing import Any, TYPE_CHECKING

if TYPE_CHECKING:
    from game_engine import GameEngine


def draft_progress_payload(
    engine: GameEngine, seat: int, mode: str, default_total: int,
) -> dict[str, Any]:
    target_count = getattr(engine, 'draft_target_count', None)
    total_rounds = target_count(seat) if target_count else default_total
    others = range(4) if mode == '2v2' else (1 - seat,)
    picks_count = {}
    status = {}
    totals = {}
    for other in others:
        if other == seat:
            continue
        picks_count[other] = len(engine.draft_picks[other])
        status[other] = engine.get_player_status(other)
        totals[other] = target_count(other) if target_count else default_total
    return {
        'round': len(engine.draft_picks[seat]) + 1,
        'total_rounds': total_rounds,
        'others_picks_count': picks_count,
        'others_status': status,
        'others_total_rounds': totals,
        'opponent_picks_count': next(iter(picks_count.values()), 0) if mode != '2v2' else 0,
    }


@dataclass(frozen=True)
class PregameProjectionPorts:
    is_current_session: Callable[[Any, str], bool]
    players: Callable[[], Collection[str]]
    deck_size: Callable[[], int]
    draft_progress: Callable[..., dict[str, Any]]
    match_key: Callable[[Any], str]
    opening_events: Callable[[], Collection[int]]
    event_text: Callable[..., dict[str, Any]]
    opening_event_by_id: Callable[..., Any]
    card_instance: Callable[..., Any]
    player_skin_payload: Callable[[Any], dict[str, Any]]
    selected_opening_events: Callable[[Any], Any]
    room_chat_history: Callable[[Any, str], Any]
    timer_payload: Callable[..., dict[str, Any]]
    reality_banner_payload: Callable[[Any], dict[str, Any]]
    watched_timer_payload: Callable[..., dict[str, Any]]
    instance_payload: Callable[[], dict[str, Any]]
    room_mod_payload: Callable[[Any], dict[str, Any]]
    disconnect_payload: Callable[..., dict[str, Any]]
    emit: Callable[..., Any]


@dataclass(frozen=True)
class PregameProjection:
    """Project and deliver the setup UI for each eligible room seat."""

    ports: PregameProjectionPorts

    def _seat_identity(self, room, engine, pidx):
        return {
            'mode': room.mode,
            'player_names': engine.player_names,
            'room_id': room.room_id,
            'match_key': self.ports.match_key(room),
            'your_id': pidx,
        }

    @staticmethod
    def _enemy_ids(room, engine, pidx):
        if room.mode == '2v2' and hasattr(engine, 'get_all_enemies'):
            return engine.get_all_enemies(pidx)
        return [1 - pidx] if pidx in (0, 1) else []

    def _emit_payload(self, event, payload, room, pidx, sid, *, include_mod=True):
        payload.update(self.ports.watched_timer_payload(room, pidx))
        payload.update(self.ports.instance_payload())
        if include_mod:
            payload.update(self.ports.room_mod_payload(room))
        payload.update(self.ports.disconnect_payload(room, sid))
        self.ports.emit(event, payload, room=sid)

    def send_draft_state(self, room, pidx):
        sid = room.player_sids[pidx]
        if not self.ports.is_current_session(room, sid):
            return
        engine = room.engine
        your_status = engine.get_player_status(pidx)
        options = engine.draft_options[pidx]
        picks = engine.draft_picks[pidx]
        rerolls = engine.draft_rerolls[pidx]
        progress = self.ports.draft_progress(engine, pidx, room.mode, self.ports.deck_size())
        # 2v2：给队友看彼此已选的牌（不含对手），方便协同构筑。
        teammate_pidx = None
        if room.mode == '2v2' and hasattr(engine, 'teams'):
            for pair in (engine.teams or []):
                if pidx in pair:
                    teammate_pidx = next((i for i in pair if i != pidx), None)
                    break
        teammate_picks = (
            list(engine.draft_picks[teammate_pidx] or [])
            if teammate_pidx is not None and teammate_pidx < len(engine.draft_picks)
            else []
        )
        payload = {
            'options': [c.to_dict() for c in options],
            'picks': picks,
            'setup_preview_cards': engine.preview_setup_cards(pidx) if hasattr(engine, 'preview_setup_cards') else [],
            'rerolls': rerolls,
            'teammate_pidx': teammate_pidx,
            'teammate_picks': teammate_picks,
            **progress,
            **self._seat_identity(room, engine, pidx),
            'your_status': your_status,
            'enemy_ids': self._enemy_ids(room, engine, pidx),
            **self.ports.player_skin_payload(room),
            'selected_opening_events': self.ports.selected_opening_events(engine),
            'room_chat_history': self.ports.room_chat_history(room, sid),
            **self.ports.timer_payload(room, pidx, your_status),
            **self.ports.reality_banner_payload(room),
        }
        self._emit_payload('draft_state', payload, room, pidx, sid)

    def send_pregame_status_update(self, room, targets=None):
        """Update draft/setup progress without rebuilding another player's UI."""
        engine = room.engine
        if targets is None:
            targets = range(len(room.player_sids))
        for pidx in targets:
            if pidx < 0 or pidx >= len(room.player_sids):
                continue
            sid = room.player_sids[pidx]
            if not self.ports.is_current_session(room, sid):
                continue
            progress = self.ports.draft_progress(engine, pidx, room.mode, self.ports.deck_size())
            your_status = engine.get_player_status(pidx)
            payload = {
                **progress,
                **self._seat_identity(room, engine, pidx),
                'your_status': your_status,
                'selected_opening_events': self.ports.selected_opening_events(engine),
                'room_chat_history': self.ports.room_chat_history(room, sid),
                **self.ports.timer_payload(room, pidx, your_status),
            }
            self._emit_payload('pregame_status_update', payload, room, pidx, sid, include_mod=False)

    def send_event_state(self, room, pidx):
        sid = room.player_sids[pidx]
        if not self.ports.is_current_session(room, sid):
            return
        engine = room.engine
        events = []
        for event in engine.opening_event_options[pidx]:
            payload = dict(event) if isinstance(event, dict) else event
            event_id = payload.get('id') if isinstance(payload, dict) else None
            if isinstance(payload, dict) and str(event_id).isdigit() and int(event_id) in self.ports.opening_events():
                payload = self.ports.event_text(int(event_id), payload)
            events.append(payload)
        others_selected = {}
        if room.mode == '2v2':
            for i in range(4):
                if i != pidx:
                    others_selected[i] = engine.opening_event_picks[i] is not None
        else:
            opp_idx = 1 - pidx
            others_selected[opp_idx] = engine.opening_event_picks[opp_idx] is not None
        payload = {
            'events': events,
            'others_selected': others_selected,
            'my_pick': engine.opening_event_picks[pidx],
            'magic_options': engine.opening_event_magic_options[pidx],
            'rerolls': engine.draft_rerolls[pidx],
            'draft_picks': engine.draft_picks[pidx],
            **self._seat_identity(room, engine, pidx),
            'enemy_ids': self._enemy_ids(room, engine, pidx),
            **self.ports.player_skin_payload(room),
            'selected_opening_events': self.ports.selected_opening_events(engine),
            'room_chat_history': self.ports.room_chat_history(room, sid),
            **self.ports.timer_payload(room, pidx, 'event_select'),
            **self.ports.reality_banner_payload(room),
        }
        self._emit_payload('event_select', payload, room, pidx, sid)

    def send_event_reveal_state(self, room, pidx):
        sid = room.player_sids[pidx]
        if sid not in self.ports.players():
            return
        engine = room.engine
        picks = []
        for idx, picked_id in enumerate(engine.opening_event_picks):
            ev = self.ports.opening_event_by_id(engine, picked_id)
            picks.append({
                'player_id': idx,
                'player_name': engine.player_names[idx] if idx < len(engine.player_names) else f'P{idx + 1}',
                'event': ev,
                'ready': bool(getattr(engine, 'player_draft_started', [False] * len(engine.opening_event_picks))[idx]),
            })
        payload = {
            'picks': picks,
            'my_pick': engine.opening_event_picks[pidx],
            'my_ready': bool(getattr(engine, 'player_draft_started', [False] * len(engine.opening_event_picks))[pidx]),
            **self._seat_identity(room, engine, pidx),
            'enemy_ids': self._enemy_ids(room, engine, pidx),
            'room_chat_history': self.ports.room_chat_history(room, sid),
        }
        self._emit_payload('event_reveal', payload, room, pidx, sid)

    def send_event_sub_choice_state(self, room, pidx):
        """Send sub-choice state for opening events after draft."""
        sid = room.player_sids[pidx]
        if not self.ports.is_current_session(room, sid):
            return
        engine = room.engine
        event_id = engine.opening_event_picks[pidx]
        needs_sub = engine.needs_sub_choice(pidx)
        # Find the slot index of the selected event to get its magic_options
        selected_slot = None
        magic_options_for_event = []
        if event_id is not None:
            for j, ev in enumerate(engine.opening_event_options[pidx]):
                if ev and str(ev.get('id')) == str(event_id):
                    selected_slot = j
                    break
            if selected_slot is not None:
                magic_options_for_event = engine.opening_event_magic_options[pidx][selected_slot]
        payload = {
            'event_id': event_id,
            'needs_sub_choice': needs_sub,
            'draft_picks': engine.draft_picks[pidx],
            'fated_draw_pool': (
                [self.ports.card_instance(def_id=def_id).to_dict() for def_id in engine.fated_draw_pool_defs()]
                if str(event_id) == '5' else []
            ),
            'magic_options': magic_options_for_event,
            **self._seat_identity(room, engine, pidx),
            'selected_opening_events': self.ports.selected_opening_events(engine),
            'room_chat_history': self.ports.room_chat_history(room, sid),
            **self.ports.timer_payload(room, pidx, 'sub_choice'),
        }
        self._emit_payload('event_sub_choice', payload, room, pidx, sid)
