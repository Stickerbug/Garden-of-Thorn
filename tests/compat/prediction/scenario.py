"""Normal own-hand Sand prediction and matched, no-counter 1v1 settlement."""

from __future__ import annotations

from contextlib import ExitStack
import copy
import json
import pickle
import random
import unittest
from unittest.mock import patch

import cards
from game_engine import GameEngine
import mod_loader
import solo_local_runner as solo


ACTOR, TARGET = 0, 1
HEALTH, ELIXIR, MAGIC = 100, 30, 3
SEED = 410662


def load_shipped_rules(stack: ExitStack) -> None:
    # Restore the shared registries when this test runs inside a larger suite.
    stack.enter_context(patch.dict(cards.CARD_DEFS))
    stack.enter_context(patch.dict(vars(solo.initialize)))
    stack.enter_context(patch.multiple(solo, _MANIFEST={}, _DISABLED_CARD_IDS=set(),
                                       _DISABLED_MOD_FILES=set(), _DISABLED_MOD_IDS=set()))
    stack.enter_context(patch.multiple(mod_loader, MODS_DIR=mod_loader.MODS_DIR,
                                       _MODS_CACHE_SIGNATURE=None, _MODS_CACHE=[]))
    initialized = json.loads(solo.initialize('{}'))
    if not initialized['success'] or 'Sand' not in solo.initialize.allowed_card_ids:
        raise AssertionError(f'built-in Sand was not loaded: {initialized}')


def sand_prediction_trace(check: unittest.TestCase) -> dict:
    # Sand is 3D x4. Power 8 applies only to its first hit. At armor 3
    # the first hit reaches Nazar at 8 (not at the 11 that would consume it).
    cases = (
        ('armor_and_nazar', 3, 1, [1, 0, 0, 0], 1),
        ('no_defenses', 0, 0, [11, 3, 3, 3], 0),
    )
    trace = {}
    with ExitStack() as stack:
        stack.callback(random.setstate, random.getstate())
        stack.callback(setattr, cards, '_next_instance_id', cards._next_instance_id)
        random.seed(SEED)
        cards._next_instance_id = 1
        for label, armor, nazar, expected_hits, expected_nazar in cases:
            with check.subTest(case=label):
                trace[label] = _play_case(check, armor, nazar, expected_hits, expected_nazar)
    return trace


def _play_case(check: unittest.TestCase, armor: int, nazar: int,
               expected_hits: list[int], expected_nazar: int) -> dict:
    engine = GameEngine()
    solo._apply_loadout(engine, solo.initialize.v2_loadout)
    engine.allowed_card_ids = set(solo.initialize.allowed_card_ids)
    engine.phase = 'action'
    engine.current_player = ACTOR
    engine.round_num = 2
    for player in engine.players:
        player.health = player.max_health = player.base_max_health = HEALTH
        player.elixir, player.magic = ELIXIR, MAGIC
        check.assertEqual(player.equipment, [])
    defender = engine.players[TARGET]
    defender.armor = armor
    engine._set_nazar_status_value(TARGET, nazar)
    check.assertEqual(engine._nazar_status_value(TARGET), nazar)
    check.assertEqual(defender.hand, [])  # No counter to apply in either branch.
    sand = cards.CardInstance('Sand')
    sand.power_value = 8
    engine.players[ACTOR].hand = [sand]
    check.assertEqual((sand.cost_e, sand.cost_m), (2, 0))
    check.assertEqual(engine.can_play_card(ACTOR, sand), (True, ''))
    choice = {'target_player_id': TARGET}
    real = copy.deepcopy(engine)

    # Compare snapshots in the same process: pickle here only writes to bytes
    # and does not read/deserialize saves. This catches private state, log, zones,
    # pending state and the card definitions shared with the simulation clone.
    state = pickle.dumps((engine, cards.CARD_DEFS), protocol=pickle.HIGHEST_PROTOCOL)
    rng = random.getstate()
    next_instance_id = cards._next_instance_id
    with ExitStack() as stack:
        draws = []
        for primitive in ('random', 'getrandbits'):
            tap = stack.enter_context(patch.object(random._inst, primitive,
                                                   wraps=getattr(random._inst, primitive)))
            stack.enter_context(patch.object(random, primitive, tap))
            draws.append(tap)
        prediction = engine.simulate_card_play_prediction(ACTOR, sand.instance_id, choice)
    check.assertEqual([draw.call_count for draw in draws], [0, 0], 'prediction drew from global RNG')
    check.assertEqual(cards._next_instance_id, next_instance_id, 'prediction allocated a card instance')
    check.assertTrue(prediction['ok'], prediction)
    check.assertTrue(prediction['played'], prediction)
    check.assertEqual((prediction['player_id'], prediction['card_instance_id'],
                       prediction['def_id'], prediction['target_player_id']),
                      (ACTOR, sand.instance_id, 'Sand', TARGET))
    check.assertEqual(choice, {'target_player_id': TARGET})
    check.assertTrue(state == pickle.dumps((engine, cards.CARD_DEFS), protocol=pickle.HIGHEST_PROTOCOL),
                     'prediction mutated the live engine or its card definitions')
    check.assertEqual(random.getstate(), rng, 'prediction advanced the global RNG')

    # Explicitly play from the same pre-state via the normal public action and
    # independently capture actual physical damage (including blocked segments).
    with patch.object(real, '_record_damage', wraps=real._record_damage) as recorded:
        result = real.play_card(ACTOR, sand.instance_id, {'target_player_id': TARGET})
    check.assertTrue(result['success'], result)
    check.assertFalse(result.get('needs_response'), result)
    check.assertIsNone(real.pending_response)
    check.assertIsNone(real.pending_choice)
    check.assertIsNone(real.pending_v2_ui)
    hits = [call.args[1] for call in recorded.call_args_list if call.args[0] == TARGET]
    check.assertEqual(hits, expected_hits)
    state_after = {
        'hp': [p.health for p in real.players],
        'armor': real.players[TARGET].armor,
        'nazar': real._nazar_status_value(TARGET),
        'resources': [[p.elixir, p.magic] for p in real.players],
    }
    check.assertEqual(state_after, {
        'hp': [HEALTH, HEALTH - sum(expected_hits)],
        'armor': armor,
        'nazar': expected_nazar,
        'resources': [[ELIXIR - 2, MAGIC], [ELIXIR, MAGIC]],
    })
    check.assertEqual(real.players[ACTOR].hand, [])
    check.assertEqual([c.instance_id for c in real.players[ACTOR].discard], [sand.instance_id])
    check.assertEqual([p.equipment for p in real.players], [[], []])

    # v0.5.17 omits blocked zero segments and shows effect resources, not card
    # cost; it is not a full state diff (there are no armor/Nazar delta fields).
    damage_parts = [hit for hit in hits if hit > 0]
    check.assertEqual(prediction['players'], {
        str(ACTOR): dict(damage_parts=[], damage_total=0, poison=0, fire=0,
                         heal=0, elixir=0, magic=0, died=False),
        str(TARGET): dict(damage_parts=damage_parts, damage_total=HEALTH - real.players[TARGET].health,
                          poison=0, fire=0, heal=0, elixir=0, magic=0, died=False),
    })
    return {'prediction': prediction, 'actual_hits': hits, 'settlement': state_after}
