"""Orchestrate the server-owned solo story run's creation and actions."""
from __future__ import annotations

import sqlite3
from collections.abc import Callable
from dataclasses import dataclass, field
from logging import Logger
from typing import Any, Literal, ParamSpec, Protocol, TypeVar


_Payload = dict[str, object]
# Legacy persisted state is intentionally not normalized at this boundary.
_Run = dict[str, Any]
_State = dict[str, Any]
_CommitOutcome = Literal['not_found', 'version', 'content_version', 'invalid_state', 'duplicate', 'committed']
_RejectionCode = Literal[
    'UNKNOWN_STORY_CHARACTER', 'STORY_CHARACTER_NOT_READY', 'STORY_CHARACTER_LOCKED',
    'RUN_NOT_FOUND', 'STORY_CONTENT_VERSION_OLD', 'STATE_VERSION_OLD',
    'STORY_DIFFICULTY_LOCKED', 'DEV_TOOLS_DISABLED', 'INVALID_STORY_STATE',
]
_P = ParamSpec('_P')
_T = TypeVar('_T')


class _RunOffEventLoop(Protocol):
    def __call__(self, fn: Callable[_P, _T], /, *args: _P.args, **kwargs: _P.kwargs) -> _T: ...


def _stamp_dew(state: _State, balance: int) -> None:
    """把账户荆露余额写进局内存档，供「操控现实」在商店里消费。"""
    player = state.get('player')
    if isinstance(player, dict):
        player['dew'] = max(0, int(balance or 0))


def _settle_dew(ports: SoloRunPorts, user_id: int, run_id: str, before: int, state: _State) -> None:
    """行动提交后按局内余额差额扣账户荆露；扣款失败只记录，不回滚对局。"""
    player = state.get('player') or {}
    try:
        after = int(player.get('dew') or 0)
    except (TypeError, ValueError):
        return
    spent = int(before) - after
    if spent <= 0:
        return
    try:
        ports.apply_dew_spend(user_id, spent, run_id)
    except Exception as exc:  # noqa: BLE001 - 钱包是外部副作用，不能打断已提交的行动
        ports.get_logger().warning(
            'story dew settle failed user=%s run=%s amount=%s: %s', user_id, run_id, spent, exc,
        )


@dataclass(frozen=True)
class SoloRunRejection:
    code: _RejectionCode
    details: _Payload = field(default_factory=dict)
    message: str | None = None


SoloRunReply = _Payload | SoloRunRejection


@dataclass(frozen=True)
class SoloRunPorts:
    """Call-time adapters for story rules, persistence, and run projection."""

    current_story_run: Callable[[int], _Run | None]
    get_active_story_run: Callable[[int], _Run | None]
    run_with_compatibility: Callable[[_Run | None], _Run | None]
    story_character: Callable[[str], object]
    story_progress: Callable[[int], _Payload]
    character_is_unlocked: Callable[[_Payload, str], bool]
    journey_is_unlocked: Callable[[_Payload, str, str, str], bool]
    new_seed: Callable[[], str]
    dev_tools_allowed: Callable[[int], bool]
    build_initial_state: Callable[[str, str], _State]
    content_version: Callable[[], str]
    get_story_bank: Callable[[int], int]
    get_set_story_bank: Callable[[], Callable[[int, int], int]]
    dew_balance: Callable[[int], int]
    apply_dew_spend: Callable[[int, int, str], None]
    create_story_run: Callable[[int, str, str, _State], tuple[_Run | None, bool]]
    record_story_play: Callable[[int, str], bool]
    sync_story_discoveries: Callable[[int, _Run | None], list[_Payload]]
    list_story_discoveries: Callable[[int], list[_Payload]]
    get_story_run_action: Callable[[int, str, str], _Payload | None]
    apply_story_action: Callable[[_State, str, _Payload, str], tuple[_State, list[_Payload]]]
    commit_story_run_action: Callable[
        [int, str, int, str, str, _Payload, _State], tuple[_Run | None, _CommitOutcome],
    ]
    get_run_off_event_loop: Callable[[], _RunOffEventLoop]
    get_logger: Callable[[], Logger]


class SoloStoryRuns:
    def __init__(self, ports: SoloRunPorts) -> None:
        self._ports = ports

    def existing_run(self, user_id: int) -> _Payload | None:
        """A current run takes precedence over parsing a new-run request."""
        ports = self._ports
        existing = ports.current_story_run(user_id)
        if not existing:
            return None
        new_discoveries = ports.sync_story_discoveries(user_id, existing)
        return {
            'success': True,
            'created': False,
            'run': existing,
            'progress': ports.story_progress(user_id),
            'discoveries': ports.list_story_discoveries(user_id),
            'new_discoveries': new_discoveries,
        }

    def create_run(
        self, user_id: int, character_id: str, *, request_dev_mode: Callable[[], object],
    ) -> SoloRunReply:
        ports = self._ports
        character = ports.story_character(character_id)
        if not isinstance(character, dict):
            return SoloRunRejection('UNKNOWN_STORY_CHARACTER')
        if character.get('implementation_status') != 'playable':
            message = character.get('unavailable_message') or {}
            localized = message.get('zh')
            return SoloRunRejection(
                'STORY_CHARACTER_NOT_READY',
                {'character_id': character_id},
                message=str(localized) if localized else None,
            )
        progress = ports.story_progress(user_id)
        if not ports.character_is_unlocked(progress, character_id):
            return SoloRunRejection('STORY_CHARACTER_LOCKED', {'character_id': character_id, 'progress': progress})
        seed = ports.new_seed()
        # Only an authorized account can start a dev journey. It has no account bank.
        dev_mode = bool(request_dev_mode()) and ports.dev_tools_allowed(user_id)
        state = ports.build_initial_state(seed, character_id)
        state['dev_mode'] = dev_mode
        state['event_bank'] = 0 if dev_mode else ports.get_story_bank(user_id)
        _stamp_dew(state, ports.dew_balance(user_id))
        run, created = ports.create_story_run(user_id, seed, ports.content_version(), state)
        if created and not dev_mode:
            # Starting a journey counts toward unlocking the next character.
            try:
                ports.record_story_play(user_id, character_id)
                progress = ports.story_progress(user_id)
            except sqlite3.OperationalError:
                pass
        run = ports.run_with_compatibility(run)
        new_discoveries = ports.sync_story_discoveries(user_id, run)
        return {
            'success': True,
            'created': created,
            'run': run,
            'progress': progress,
            'discoveries': ports.list_story_discoveries(user_id),
            'new_discoveries': new_discoveries,
        }

    def act(
        self, user_id: int, run_id: str, action_id: str, action_type: str,
        payload: _Payload, expected_version: int,
    ) -> SoloRunReply:
        ports = self._ports
        if ports.get_story_run_action(user_id, run_id, action_id):
            # An old receipt wins before current-run existence, compatibility and version checks.
            current = ports.current_story_run(user_id)
            return {
                'success': True,
                'duplicate': True,
                'run': current,
                'events': [],
                'progress': ports.story_progress(user_id),
                'discoveries': ports.list_story_discoveries(user_id),
            }

        run = ports.current_story_run(user_id)
        if not run or run.get('id') != run_id:
            return SoloRunRejection('RUN_NOT_FOUND')
        if run.get('compatible') is False:
            return SoloRunRejection('STORY_CONTENT_VERSION_OLD', {'run': ports.run_with_compatibility(run)})
        if int(run.get('state_version') or 0) != expected_version:
            return SoloRunRejection('STATE_VERSION_OLD', {'run': run})

        if action_type == 'start_journey':
            run_state = run.get('state') or {}
            character_id = str(
                run_state.get('character_id')
                or (run_state.get('player') or {}).get('character_id')
                or 'common_flower'
            )
            difficulty = str(payload.get('difficulty') or '').strip().lower()
            journey_mode = str(payload.get('mode') or 'standard').strip().lower()
            progress = ports.story_progress(user_id)
            if not ports.journey_is_unlocked(progress, character_id, difficulty, journey_mode):
                return SoloRunRejection('STORY_DIFFICULTY_LOCKED', {
                    'character_id': character_id,
                    'difficulty': difficulty,
                    'journey_mode': journey_mode,
                    'progress': progress,
                    'run': run,
                })

        run_state = run.get('state') or {}
        # An authorized account still may not use dev commands in a normal journey.
        if action_type.startswith('dev_') and not run_state.get('dev_mode'):
            return SoloRunRejection('DEV_TOOLS_DISABLED')

        def _apply_and_commit() -> tuple[_State, list[_Payload], _Run | None, _CommitOutcome]:
            # Keep both engine work and the write-lock wait off the event loop.
            state = dict(run_state)
            if not run_state.get('dev_mode'):
                state['event_bank'] = ports.get_story_bank(user_id)
            dew_before = 0
            if not run_state.get('dev_mode'):
                # 「操控现实」按账户余额消费，每次行动前重新盖章。
                dew_before = ports.dew_balance(user_id)
                _stamp_dew(state, dew_before)
            next_state, events = ports.apply_story_action(
                state, action_type, payload, run.get('seed') or '',
            )
            if not next_state.get('dev_mode'):
                # A withdrawal can clear the bank; only a missing value falls back.
                bank_value = next_state.get('event_bank')
                if bank_value is None:
                    bank_value = ports.get_story_bank(user_id)
                next_state['event_bank'] = max(0, int(bank_value or 0))
            updated, outcome = ports.commit_story_run_action(
                user_id, run_id, expected_version, action_id, action_type, payload, next_state,
            )
            if outcome == 'committed' and dew_before:
                _settle_dew(ports, user_id, run_id, dew_before, next_state)
            return next_state, events, updated, outcome

        next_state, events, updated, outcome = ports.get_run_off_event_loop()(_apply_and_commit)
        if outcome == 'not_found':
            return SoloRunRejection('RUN_NOT_FOUND')
        if outcome == 'version':
            return SoloRunRejection('STATE_VERSION_OLD', {'run': ports.run_with_compatibility(updated)})
        if outcome == 'content_version':
            return SoloRunRejection('STORY_CONTENT_VERSION_OLD', {'run': ports.run_with_compatibility(updated)})
        if outcome == 'invalid_state':
            return SoloRunRejection('INVALID_STORY_STATE', {'run': ports.run_with_compatibility(updated)})
        if outcome == 'committed' and not next_state.get('dev_mode'):
            try:
                ports.get_run_off_event_loop()(
                    ports.get_set_story_bank(), user_id, int(next_state.get('event_bank') or 0),
                )
            except Exception as exc:
                ports.get_logger().warning('story bank persist deferred user=%s: %s', user_id, exc)
        updated = ports.run_with_compatibility(updated)
        new_discoveries = [] if outcome == 'duplicate' else ports.sync_story_discoveries(user_id, updated)
        return {
            'success': True,
            'duplicate': outcome == 'duplicate',
            'run': updated,
            'events': [] if outcome == 'duplicate' else events,
            'progress': ports.story_progress(user_id),
            'new_discoveries': new_discoveries,
            **({'discoveries': ports.list_story_discoveries(user_id)} if outcome == 'duplicate' else {}),
        }

    def action_error_run(self, user_id: int) -> _Run | None:
        # Error recovery reads the raw active-run store, not the current-run hook.
        return self._ports.run_with_compatibility(self._ports.get_active_story_run(user_id))
