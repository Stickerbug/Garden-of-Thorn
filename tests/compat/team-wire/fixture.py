"""Legal vanilla action-phase setup for the four-seat wire contract.

Only the fixed RNG/card-id starts and synthetic room identity are fixtures. The
original engine offers and accepts draft choices, shuffles, starts and mulligans.
"""

from __future__ import annotations

from dataclasses import dataclass
import random
from types import ModuleType
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from app import GameRoom


SEATS = (0, 1, 2, 3)
TEAMS = [[0, 1], [2, 3]]
# Offered, ordinary events with no extra sub-choice. Event 12 only acts at end turn.
OPENING_PREFERENCE = (1, 6, 10, 7, 12)


class UnsuitableSeed(Exception):
    """A legal start that does not meet this test's selection criteria."""


@dataclass(frozen=True)
class Start:
    room: GameRoom
    attacker: int
    defender: int
    attack_id: int
    counter_id: int


def make_start(svc: ModuleType, sids: list[str], names: list[str], index: int, seed: int) -> Start:
    import cards

    random.seed(seed)
    cards._next_instance_id = (index + 1) * 10_000
    room = svc.GameRoom(972001 + index, sids, None, mode='2v2', match_type='casual')
    room.created_at = 1_700_020_000 + index
    assert room.mode == '2v2' and room.match_mode == 'casual_2v2' and not room.beta_mode
    assert room.team_assignments == TEAMS
    svc._apply_casual_room_loadout_locked(room, {'mod_source': 'official'}, ())
    assert room.match_mod_profile['loadout_hash'] and room.match_mod_profile['mod_source'] == 'official'
    assert not room.match_mod_profile['community_mods']
    assert {'Basic', 'Bubble'} <= room.match_allowed_card_ids
    engine = room.engine
    assert engine.response_pacing and engine.teams == TEAMS
    engine.player_names = list(names)
    engine.start_event_select_first()
    for seat in SEATS:
        offered = {e['id'] for e in engine.opening_event_options[seat]}
        chosen = next((e for e in OPENING_PREFERENCE if e in offered), None)
        if chosen is None:
            raise UnsuitableSeed('no simple offered event')
        assert engine.select_opening_event(seat, chosen)
        assert not engine.opening_event_requires_sub_choice(seat)
    for seat in SEATS:
        assert engine.start_draft_for_player(seat)
        # Prefer neither rare cards nor hidden content. Choose only what the
        # native draft offers at this step; no rerolls or edited hands/decks.
        for _ in range(engine.draft_target_count(seat)):
            offered_defs = [card.def_id for card in engine.draft_options[seat]]
            assert offered_defs, (seed, seat, len(engine.draft_picks[seat]))
            chosen = next((d for d in ('Basic', 'Bubble') if d in offered_defs), offered_defs[0])
            assert engine.draft_pick(seat, chosen)['success'], (seed, seat, chosen)
        assert not engine.needs_sub_choice(seat)
        # This is the ordinary post-draft readiness update performed by the
        # host when the last pick is accepted and no sub-choice is required.
        engine.player_ready[seat] = True
    assert engine.validate_pregame_ready()[0]
    assert engine.start_game() and engine.phase == 'mulligan', seed
    for seat in SEATS:
        assert engine.submit_mulligan(seat, [])['success'], (seed, seat)
    assert engine.phase == 'action' and not engine.game_over
    assert all(getattr(engine, f'pending_{kind}', None) is None for kind in ('response', 'choice', 'v2_ui', 'ally_request'))
    assert all(player.health > 0 for player in engine.players)
    for player in engine.players:
        defs = [card.def_id for card in player.deck]
        if len(player.hand) < 2 or not defs or defs == sorted(defs):
            raise UnsuitableSeed('needs nonempty hands and distinguishable deck order')
    attacker = engine.current_player
    attack = next((c for c in engine.players[attacker].hand if c.def_id == 'Basic'), None)
    if attack is None:
        raise UnsuitableSeed('no opening Basic in the active hand')
    assert engine.can_play_card(attacker, attack)[0], (seed, attacker)
    for defender in engine.get_enemies(attacker):
        player = engine.players[defender]
        usable = [c for c in player.hand if c.def_id == 'Bubble'
                  and c.cost_e <= player.elixir and c.cost_m <= player.magic]
        if usable:
            return Start(room, attacker, defender, attack.instance_id, usable[0].instance_id)
    raise UnsuitableSeed('no payable opening Bubble on an enemy seat')


def check_native_actions(svc: ModuleType, start: Start) -> dict:
    """Check fixture reachability in memory; the wire test repeats via real handlers."""
    from contract import card_keys, check_log_slice, check_open_projection, check_projection

    engine = start.room.engine
    defender = engine.players[start.defender]
    hp, elixir = defender.health, defender.elixir
    log_stages = []

    def inspect(stage: str, *, force_full: bool = False) -> list[dict]:
        current = (len(engine.log), int(getattr(engine, '_log_rewrite_generation', 0) or 0))
        previous = log_stages[-1] if log_stages else None
        offset = previous[0] if previous and previous[1] == current[1] and not force_full else 0
        log_stages.append(current)
        states = []
        for seat in SEATS:
            state = engine.get_public_state(seat)
            check_projection(state, start, seat)
            if stage == 'opening':
                check_open_projection(state, start, seat)
            else:
                assert state['pending_response'] is None
            svc._slice_state_log_for_recipient(state, engine, f'p:{seat}', force_full=force_full)
            check_log_slice(state, start, offset)
            states.append(state)
        return states

    states = inspect('initial')
    for state in states:
        assert card_keys(state['teammate']['deck']) != card_keys(states[state['teammate_id']]['you']['deck'])
    play = engine.play_card(start.attacker, start.attack_id, target_player_id=start.defender)
    assert play['success'] and play['needs_response'], play
    inspect('opening')
    resolved = engine.handle_response(start.defender, start.counter_id)
    assert resolved['success'] and resolved.get('countered'), resolved
    assert engine.pending_response is None and defender.health == hp and defender.elixir == elixir - 2
    assert defender.find_hand_card(start.counter_id) is None
    assert any(c.instance_id == start.counter_id for c in defender.discard)
    inspect('settled')
    inspect('refill', force_full=True)
    return {
        'roles': [start.attacker, start.defender],
        'events': list(engine.opening_event_picks),
        'draft_sizes': [len(cards) for cards in engine.draft_picks],
        'log_total_and_generation': log_stages,
    }
