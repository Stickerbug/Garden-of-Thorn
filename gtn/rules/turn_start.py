"""Shared status, draw and resource settlement at the start of a turn."""

from __future__ import annotations

from collections.abc import Callable, Iterable
from enum import Enum, auto
from typing import TYPE_CHECKING

from cards import DRAW_PER_TURN, ELIXIR_RECOVERY
from gtn.rules.card_events import dispatch_zone_owner_events, drain_turn_boundary_sources
from gtn.rules.damage_types import DAMAGE_TAG_FIRE, DAMAGE_TAG_POISON, DAMAGE_TYPE_MAGIC

if TYPE_CHECKING:
    from game_engine import GameEngine
    from gtn.rules.game_engine_state import EquipmentInstance, PlayerState


CORAL_SKIP_MESSAGE = '被魔法珊瑚影响，跳过本回合行动'


class TurnStartDrawResult(Enum):
    COMPLETE = auto()
    CHOICE_PENDING = auto()
    INTERRUPTED = auto()


def consume_coral_turn_skip(player: PlayerState) -> bool:
    """Consume one Coral skip before the draw and recovery phases."""
    remaining = int(player.custom_vars.get('ocean_action_skip_turns', 0) or 0)
    if remaining <= 0:
        return False
    player.custom_vars['ocean_action_skip_turns'] = remaining - 1
    return True


def prepare_turn_start(engine: GameEngine, player_id: int, *, run_reality_hooks: bool) -> PlayerState:
    # Magic Tooth's damage cap and Magic Acceleration's play count reset on each own turn.
    try:
        engine.players[player_id].custom_vars.pop('jurassic_magic_tooth_damage_this_turn', None)
    except Exception:
        pass
    if run_reality_hooks:
        engine.reality_turn_start_before_recovery(player_id)
        engine.reality_turn_start_tokens(player_id)
        engine.reality_turn_reset_play_counter(player_id)
    engine._reset_magic_acceleration_turn_count(player_id)
    for expiring_id in engine._expiring_invincible_player_ids_on_turn_start(player_id):
        engine._clear_invincible_state(expiring_id)
        engine.log_msg(f"{engine.pn(expiring_id)}的无敌效果结束")
    player = engine.players[player_id]
    engine._decay_sealed_equipment_for_owner_turn(player_id)
    engine._activate_pending_corruption()
    engine._clear_forced_target_at_turn_start(player_id)
    engine._save_turn_start_snapshot(player_id)
    engine._antennae_reveal[player_id] = None
    return player


_TURN_START_ACTION_STATUSES = frozenset({
    'sluggish', '迟缓', 'foresight', '预知', 'blind', '失明',
    'stunned', 'dizzy', 'skip_turn', '眩晕', 'attack_blocked', '禁攻',
    'attack_only', '仅攻击', 'magic_blocked', '魔力封锁',
})


def effect_tree_contains_action_status(engine: GameEngine, value: object, depth: int = 0) -> bool:
    if depth > 30:
        return False
    if isinstance(value, dict):
        op = str(value.get('op') or value.get('type') or '')
        status = value.get('status') or value.get('name') or value.get('id')
        # The web must arm before its draw damage can trigger.
        if op == 'player_var_change' and str(value.get('name') or '') == 'electric_web_draw_damage':
            return True
        if op in ('status_add_named', 'set_status_named') and str(status) in _TURN_START_ACTION_STATUSES:
            return True
        children = value.values()
    elif isinstance(value, list):
        children = value
    else:
        return False
    for child in children:
        if engine._effect_tree_contains_action_status(child, depth + 1):
            return True
    return False


def effect_tree_contains_heal(engine: GameEngine, value: object, depth: int = 0) -> bool:
    if depth > 16:
        return False
    if isinstance(value, dict):
        op = str(value.get('op') or value.get('type') or '').strip()
        if op == 'heal':
            return True
        children = value.values()
    elif isinstance(value, (list, tuple)):
        children = value
    else:
        return False
    for child in children:
        if engine._effect_tree_contains_heal(child, depth + 1):
            return True
    return False


def _owner_turn_start_effect_matches(
    engine: GameEngine, equipment: EquipmentInstance | None, matches: Callable[[object], bool],
) -> bool:
    card_def = getattr(equipment, 'card_def', None)
    if card_def is None:
        return False
    events = getattr(card_def, 'v2_events', None)
    if isinstance(events, dict) and matches(events.get('on_owner_turn_start')):
        return True
    for effect in getattr(card_def, 'effects', []) or []:
        if isinstance(effect, dict) and effect.get('type') == 'on_owner_turn_start' and matches(effect):
            return True
    if engine._has_script_entry(card_def, 'owner_turn_start'):
        return matches(engine._get_script_effects(card_def, 'owner_turn_start'))
    return False


def owner_turn_start_equipment_action_statuses(engine: GameEngine, eq: EquipmentInstance | None) -> bool:
    return _owner_turn_start_effect_matches(engine, eq, engine._effect_tree_contains_action_status)


def owner_turn_start_equipment_heals(engine: GameEngine, eq: EquipmentInstance | None) -> bool:
    return _owner_turn_start_effect_matches(engine, eq, engine._effect_tree_contains_heal)


def _run_early_owner_turn_start_equipment(
    engine: GameEngine, player_id: int, matches: Callable[[EquipmentInstance], bool],
    *, use_assigned_target: bool = False,
) -> set[int]:
    handled = set()
    for owner_id, equipment in engine._iter_equipment_targeting_player(player_id):
        if not matches(equipment):
            continue
        key = engine._equipment_turn_start_key(equipment)
        if key in handled:
            continue
        equipment.turns_equipped += 1
        handled.add(key)
        target_id = player_id
        if use_assigned_target:
            target_id = int(getattr(equipment, 'effect_target', owner_id))
            if not (0 <= target_id < len(engine.players)):
                target_id = player_id
        if engine._has_card_event(equipment.card_def, 'owner_turn_start'):
            engine._run_card_event(owner_id, equipment.card_instance, 'owner_turn_start', None,
                                   {'source_id': owner_id, 'target_id': target_id})
    return handled


def run_owner_turn_start_action_status_equipment(engine: GameEngine, player_id: int) -> set[int]:
    return _run_early_owner_turn_start_equipment(engine, player_id, engine._owner_turn_start_equipment_action_statuses)


def run_owner_turn_start_healing_equipment(engine: GameEngine, player_id: int) -> set[int]:
    if not (0 <= player_id < len(engine.players)):
        return set()
    return _run_early_owner_turn_start_equipment(engine, player_id, engine._owner_turn_start_equipment_heals)


def run_magic_yucca_pre_draw_equipment(engine: GameEngine, player_id: int) -> set[int]:
    if not (0 <= player_id < len(engine.players)):
        return set()

    def has_early_flag(equipment: EquipmentInstance) -> bool:
        return 'early_owner_turn_start' in engine._effective_card_flags(getattr(equipment, 'card_instance', None))

    return _run_early_owner_turn_start_equipment(engine, player_id, has_early_flag, use_assigned_target=True)


def prepare_turn_start_draw(
    engine: GameEngine, player_id: int, player: PlayerState, *, stop_after_turn_hook: bool,
) -> set[int] | None:
    """Return equipment settled before the draw, or None if turn start stopped."""
    engine._reset_turn_damage_counters()
    engine._run_v2_event_hooks('turn_start', {
        'source_player': player_id,
        'target_player': player_id,
        'vars': {'player_id': player_id},
        'current_action': {'player_id': player_id},
    })
    if stop_after_turn_hook and (engine.game_over or getattr(engine, 'pending_v2_ui', None)):
        return None
    engine._trigger_v2_status_events_for_player(player_id, 'on_turn_start', {'player_id': player_id})
    if engine.game_over or getattr(engine, 'pending_v2_ui', None):
        return None

    # These steps complete even when one of them opens a choice.
    engine._apply_jungle_turn_start_statuses(player_id)
    # Declared decay follows the earlier V2 and Jungle effects.
    engine._apply_declared_status_decay(player_id, 'turn_start')
    engine._run_zone_owner_turn_start_events(player_id)
    engine._run_timed_effects_for_turn(player_id)
    # Targetability expires on the active player’s turn boundary.
    untargetable_layers = max(0, int(getattr(player, 'untargetable', 0) or 0))
    if untargetable_layers > 0:
        player.untargetable = max(0, untargetable_layers - 1)
        if player.untargetable <= 0:
            engine.log_msg(f"{engine.pn(player_id)}的不可选中效果结束")

    if player.shovel_active:
        player.shovel_active = False
    engine._clear_turn_start_action_statuses(player_id)
    engine._run_timed_effects_for_turn(player_id, 'after_status_clear')
    early_equipment = engine._run_owner_turn_start_action_status_equipment(player_id)
    if engine.game_over or getattr(engine, 'pending_v2_ui', None):
        return None
    early_equipment |= engine._run_magic_yucca_pre_draw_equipment(player_id)
    if engine.game_over or getattr(engine, 'pending_v2_ui', None):
        return None
    return early_equipment


def run_zone_owner_turn_start_events(engine: GameEngine, player_id: int) -> None:
    dispatch_zone_owner_events(engine, player_id, (
        ('hand', 'hand_owner_turn_start'),
        ('discard', 'discard_owner_turn_start'),
        ('deck', 'deck_owner_turn_start'),
    ))


def _dispatch_equipment_events(
    engine: GameEngine, player_id: int, owners: Iterable[tuple[int, PlayerState]], event: str,
) -> None:
    for owner_id, owner in owners:
        for equipment in list(getattr(owner, 'equipment', []) or []):
            if engine._has_card_event(equipment.card_def, event):
                engine._run_card_event(owner_id, equipment.card_instance, event, None,
                                       {'source_id': owner_id, 'target_id': player_id})


def _run_turn_start_equipment_events(
    engine: GameEngine, player_id: int, *, turn_actions_skipped: bool | None = None,
) -> None:
    # The team engine supplies its early skip result to all-seat effects that require an action turn.
    if turn_actions_skipped is not None:
        engine._turn_start_skipped_player_id = player_id if turn_actions_skipped else None
    try:
        _dispatch_equipment_events(engine, player_id, enumerate(engine.players), 'any_turn_start')
    finally:
        if turn_actions_skipped is not None:
            engine._turn_start_skipped_player_id = None

    if hasattr(engine, 'get_all_enemies'):
        enemy_ids = engine.get_all_enemies(player_id)
    else:
        enemy_ids = (1 - player_id,) if len(engine.players) == 2 else ()
    enemies = ((enemy_id, engine.players[enemy_id]) for enemy_id in enemy_ids if 0 <= enemy_id < len(engine.players))
    _dispatch_equipment_events(engine, player_id, enemies, 'enemy_turn_start')


def settle_turn_start_before_status_damage(
    engine: GameEngine, player_id: int, early_equipment: set[int], *, turn_actions_skipped: bool | None = None,
) -> bool:
    _run_turn_start_equipment_events(engine, player_id, turn_actions_skipped=turn_actions_skipped)
    early_equipment.update(engine._run_owner_turn_start_healing_equipment(player_id))
    if engine.game_over or getattr(engine, 'pending_v2_ui', None):
        engine._defer_turn_start_death_checks = False
        return False
    engine._trigger_v2_status_events_for_player(player_id, 'on_turn_start_before_status_damage', {'player_id': player_id})
    return True


def _run_turn_start_event_pass(engine: GameEngine, player_id: int) -> None:
    engine._trigger_v2_status_events_for_player(player_id, 'on_turn_start', {'player_id': player_id})
    engine._run_zone_owner_turn_start_events(player_id)
    engine._run_timed_effects_for_turn(player_id)
    engine._run_timed_effects_for_turn(player_id, 'after_status_clear')
    _run_turn_start_equipment_events(engine, player_id)
    for owner_id, equipment in list(engine._iter_equipment_targeting_player(player_id)):
        target_id = getattr(equipment, 'effect_target', owner_id)
        if not isinstance(target_id, int) or not (0 <= target_id < len(engine.players)):
            target_id = player_id
        context = {
            'source_id': owner_id,
            'target_id': target_id,
            'current_equipment': equipment,
            'selected_equipment_instance_id': getattr(equipment.card_instance, 'instance_id', None),
            'selected_equipment_owner_id': owner_id,
        }
        if engine._has_card_event(equipment.card_def, 'target_turn_start'):
            engine._run_card_event(owner_id, equipment.card_instance, 'target_turn_start', None, context)
        if engine._has_card_event(equipment.card_def, 'owner_turn_start'):
            engine._run_card_event(owner_id, equipment.card_instance, 'owner_turn_start', None, context)


def drain_turn_start_event_sources(engine: GameEngine, player_id: int) -> None:
    drain_turn_boundary_sources(engine, player_id, _run_turn_start_event_pass)


def queue_turn_start_action_inputs(
    engine: GameEngine, player_id: int, equipment_resume_handler: str, *, dna_resume_handler: str | None = None,
) -> bool:
    """Pause for an equipment choice or DNA before entering the action phase."""
    from gtn.rules.pending_card_effects import queue_turn_start_choices

    if queue_turn_start_choices(engine, player_id, equipment_resume_handler):
        return True
    return engine._bio_queue_dna_turn_start(player_id, dna_resume_handler or equipment_resume_handler)


def _queue_foresight_choice(engine: GameEngine, player_id: int, draw_count: int, resume_handler: str) -> bool:
    ps = engine.players[player_id]
    if ps.foresight <= 0:
        return False
    if engine._is_status_immune(player_id) or not ps.deck or not ps.hand:
        ps.foresight = 0
        engine.log_msg(f"{engine.pn(player_id)}的预知效果清除")
        return False
    select_limit = min(ps.foresight, len(ps.hand), len(ps.deck))
    if select_limit <= 0:
        ps.foresight = 0
        engine.log_msg(f"{engine.pn(player_id)}的预知效果清除")
        return False
    engine._pending_foresight = {
        'player_id': player_id,
        'draw_count': draw_count,
        'select_limit': select_limit,
        'resume_handler': resume_handler,
    }
    engine._fire_window_open_hook(
        'on_choice_window', player_id, player_id, None,
        window='choice', choice_type='foresight_replace', def_id='',
    )
    engine.pending_choice = {
        'player_id': player_id,
        'choice_type': 'foresight_replace',
        'card': None,
        'choice_params': {'max_count': select_limit},
        'hand_cards': [c.to_dict() for c in ps.hand],
        'max_replace': select_limit,
        'message': f'预知：选择最多{select_limit}张手牌丢弃，然后抽对应张牌',
    }
    return True


def resolve_foresight_choice(engine: GameEngine, player_id: int, choice: dict | None) -> dict:
    """Replace the selected cards before resuming the interrupted turn start."""
    engine.pending_choice = None
    ps = engine.players[player_id]
    foresight_info = getattr(engine, '_pending_foresight', None) or {}
    draw_budget = max(0, int(foresight_info.get('draw_count', 0) or 0))
    select_limit = max(0, int(foresight_info.get('select_limit', 0) or 0))
    resume_handler = str(foresight_info.get('resume_handler') or '').strip()
    selected_ids = (choice or {}).get('selected_instance_ids', [])
    selected_set = set(selected_ids[:select_limit])
    discarded = 0
    for card in list(ps.hand):
        if card.instance_id not in selected_set:
            continue
        ps.hand.remove(card)
        engine._discard_card(ps, card)
        discarded += 1
        engine._record_ocean_active_discard(player_id, 1)
        if discarded >= select_limit:
            break
    replacement_drawn = 0
    if discarded > 0:
        replacement_drawn = len(engine._draw_cards_with_v2_hooks(player_id, discarded, 'foresight_replace'))
        engine.log_msg(f"{engine.pn(player_id)}因预知弃{discarded}张并抽{replacement_drawn}张牌")
    ps.foresight = 0
    engine._pending_foresight = None
    if resume_handler:
        handler = getattr(engine, f'_resume_{resume_handler}', None)
        if callable(handler):
            handler(player_id, {
                'foresight_discarded': discarded,
                'foresight_drawn': replacement_drawn,
                'draw_count': draw_budget,
            })
    engine._enforce_unique_cards_for_all()
    return {'success': True, 'foresight_discarded': discarded, 'foresight_drawn': replacement_drawn}


def settle_turn_start_draw(
    engine: GameEngine, player_id: int, player: PlayerState, *, skip_draw_recovery: bool,
    foresight_resume_handler: str, allow_reality_choice: bool = False,
) -> TurnStartDrawResult:
    """Settle the initial draw or hand control back to the mode for a choice."""
    if skip_draw_recovery:
        return TurnStartDrawResult.COMPLETE
    draws_cards = engine.round_num > 1
    if draws_cards:
        from gtn.rules.formal_logic_runtime import consume_draw_reduction

        sluggish_reduction = player.sluggish if not engine._is_status_immune(player_id) else 0
        reduction = consume_draw_reduction(engine, player_id)
        draw_count = max(0, DRAW_PER_TURN - sluggish_reduction - reduction)
        draw_count += engine.reality_extra_draw_count(player_id)
        if allow_reality_choice and engine.reality_replaces_turn_draw() and engine._queue_reality_draw_choice(
            player_id, draw_count, f'reality-draw:{player_id}:{engine.round_num}',
        ):
            return TurnStartDrawResult.CHOICE_PENDING
        if _queue_foresight_choice(engine, player_id, draw_count, foresight_resume_handler):
            return TurnStartDrawResult.CHOICE_PENDING
        _draw_turn_start_cards(engine, player_id, draw_count, sluggish_reduction)
    # Delayed effects still settle on the first round, before any normal draw.
    if not settle_turn_start_after_draw(engine, player_id, equipment_events=draws_cards):
        return TurnStartDrawResult.INTERRUPTED
    return TurnStartDrawResult.COMPLETE


def _draw_turn_start_cards(
    engine: GameEngine, player_id: int, count: int, sluggish_reduction: int | None = None,
) -> None:
    drawn = engine._draw_cards_with_v2_hooks(player_id, count, 'turn_start')
    engine.log_msg(f"{engine.pn(player_id)}抽{len(drawn)}张牌")
    if sluggish_reduction is None:
        player = engine.players[player_id]
        sluggish_reduction = player.sluggish if player.sluggish > 0 and not engine._is_status_immune(player_id) else 0
    if sluggish_reduction > 0:
        engine.log_msg(f"{engine.pn(player_id)}的迟缓减少{min(sluggish_reduction, DRAW_PER_TURN)}张抽牌")
    engine._clear_sluggish_after_draw(player_id)


def resume_turn_start_draw(engine: GameEngine, player_id: int, pending_draw_count: int) -> None:
    from gtn.rules.formal_logic_runtime import consume_draw_reduction

    count = max(0, pending_draw_count - consume_draw_reduction(engine, player_id))
    _draw_turn_start_cards(engine, player_id, count)


def settle_turn_start_after_draw(engine: GameEngine, player_id: int, *, equipment_events: bool) -> bool:
    """Resolve timers even on the first turn, when there is no normal draw."""
    engine._run_timed_effects_for_turn(player_id, 'after_turn_start_draw')
    if equipment_events:
        engine._run_target_turn_start_after_draw_equipment(player_id)
    if engine.game_over or getattr(engine, 'pending_v2_ui', None) or engine.pending_choice is not None:
        engine._defer_turn_start_death_checks = False
        return False
    return True


def _settle_turn_start_status_damage(engine: GameEngine, player_id: int) -> None:
    player = engine.players[player_id]
    if player.poison > 0:
        if not engine._is_status_immune(player_id):
            engine._deal_direct_damage(
                player_id, player.poison, '中毒', damage_type=DAMAGE_TYPE_MAGIC, damage_tag=DAMAGE_TAG_POISON,
            )
        engine._decay_poison_after_turn_start(player_id)
        engine._trigger_v2_status_events_for_player(player_id, 'on_poison_resolved', {'player_id': player_id})
    if player.fire > 0 and not engine._is_status_immune(player_id):
        engine._deal_direct_damage(
            player_id, player.fire, '灼烧', damage_type=DAMAGE_TYPE_MAGIC, damage_tag=DAMAGE_TAG_FIRE,
        )


def _recover_turn_start_elixir(engine: GameEngine, player_id: int) -> None:
    from gtn.rules.declared_card_effects import declared_elixir_recovery_aura

    player = engine.players[player_id]
    elixir_recovery = ELIXIR_RECOVERY
    # An aura belongs to the equipment's target, which can be its owner.
    for owner_id, owner in enumerate(engine.players):
        for equipment in list(owner.equipment):
            if not engine._equipment_runtime_active(equipment):
                continue
            if getattr(equipment, 'effect_target', owner_id) != player_id:
                continue
            elixir_recovery += engine._declared_aura_elixir_bonus(equipment, owner_id)
            aura = declared_elixir_recovery_aura(engine, equipment, owner_id)
            elixir_recovery += aura.elixir
            if aura.overload > 0:
                player.overload += aura.overload
                engine.log_msg(engine._format_step_log(
                    aura.log or '{target}获得{amount}层超载',
                    target=engine.pn(player_id), amount=aura.overload, player=engine.pn(player_id),
                ))
    elixir_recovery += engine._opening_event_elixir_recovery_bonus(player_id)
    elixir_recovery = max(0, elixir_recovery + engine.reality_elixir_recovery_modifier(player_id))
    if engine.round_num <= 1:
        if player_id == engine.first_player:
            elixir_recovery = max(0, elixir_recovery - 2)
        picks = getattr(engine, 'opening_event_picks', []) or []
        if player_id < len(picks) and str(picks[player_id]) == '7':
            elixir_recovery += 4
    if engine.reality_active(5):
        elixir_recovery += 5
    extra_magic = engine.reality_extra_magic_recovery(player_id)
    if extra_magic:
        player.magic = min(int(getattr(player, 'max_magic', 10) or 10), player.magic + extra_magic)
        engine.log_msg(f"{engine.pn(player_id)}的操纵现实：额外回复{extra_magic}M")
    engine.reality_turn_start_advance_ramps(player_id)
    engine.reality_advance_titan_multiplier()
    player.gain_elixir(elixir_recovery)
    engine.log_msg(f"{engine.pn(player_id)}回复{elixir_recovery}E")
    engine._trigger_v2_status_events_for_player(player_id, 'on_turn_start_after_recovery', {'player_id': player_id})


def _settle_turn_start_overload(engine: GameEngine, player_id: int) -> None:
    player = engine.players[player_id]
    if player.overload > 0:
        if not engine._is_status_immune(player_id):
            deduction = min(player.overload, player.elixir)
            player.elixir -= deduction
            engine.log_msg(f"{engine.pn(player_id)}的超载扣除{deduction}E")
        player.overload = 0


def settle_turn_start_resources_and_equipment(
    engine: GameEngine, player_id: int, early_equipment: set[int], *,
    recover_elixir: bool, resumed_after_choice: bool, recover_first_turn: bool = True,
) -> bool:
    """Resolve damage, recovery and effective equipment in turn-start order."""
    _settle_turn_start_status_damage(engine, player_id)
    if recover_elixir and (recover_first_turn or engine.round_num > 1):
        _recover_turn_start_elixir(engine, player_id)
    _settle_turn_start_overload(engine, player_id)

    for owner in engine.players:
        for equipment in getattr(owner, 'equipment', []):
            equipment.uses_this_turn = 0
    for owner_id, equipment in engine._iter_equipment_targeting_player(player_id):
        if engine._equipment_turn_start_key(equipment) in early_equipment:
            continue
        equipment.turns_equipped += 1
        target_id = int(getattr(equipment, 'effect_target', owner_id))
        if not (0 <= target_id < len(engine.players)):
            target_id = player_id
        # The regular path gives target events priority; resumed choices start
        # with owner events. The boundary drain runs any remaining listeners.
        if not resumed_after_choice and engine._has_card_event(equipment.card_def, 'target_turn_start'):
            if engine._run_card_event(owner_id, equipment.card_instance, 'target_turn_start', None,
                                      {'source_id': owner_id, 'target_id': target_id}):
                continue
        if engine._has_card_event(equipment.card_def, 'owner_turn_start'):
            engine._run_card_event(owner_id, equipment.card_instance, 'owner_turn_start', None,
                                   {'source_id': owner_id, 'target_id': target_id})
    drain_turn_start_event_sources(engine, player_id)
    if engine.pending_choice is not None or getattr(engine, 'pending_v2_ui', None):
        return False
    engine._defer_turn_start_death_checks = False
    return True


def finish_duel_turn_start(
    engine: GameEngine, player_id: int, player: PlayerState, early_equipment: set[int],
    *, recover_elixir: bool = True, resumed_after_choice: bool = False,
) -> bool:
    """Finish the duel turn-start pass and report whether play can continue."""
    if not settle_turn_start_resources_and_equipment(
        engine, player_id, early_equipment, recover_elixir=recover_elixir,
        resumed_after_choice=resumed_after_choice, recover_first_turn=not resumed_after_choice,
    ):
        return False
    if player.health <= 0:
        engine._check_yggdrasil(player_id)
        engine._check_game_over()
    return not engine.game_over


def settle_before_duel_action(engine: GameEngine, player_id: int, player: PlayerState) -> bool:
    """Resolve a skipped turn or death before the duel can enter the action phase."""
    skip_message = None
    if getattr(engine, '_skip_current_turn_after_start', False):
        engine._skip_current_turn_after_start = False
        skip_message = CORAL_SKIP_MESSAGE
    elif player.forced_skip_turn > 0:
        player.forced_skip_turn -= 1
        skip_message = '被跳过本回合'
    elif player.skip_turn > 0:
        if engine._is_status_immune(player_id):
            player.skip_turn = max(0, int(player.skip_turn) - 1)
        else:
            player.skip_turn -= 1
            skip_message = '被眩晕，跳过本回合！'
    if skip_message is not None:
        engine._clear_honey_control_state(player_id, include_pending=True)
        engine.log_msg(f"{engine.pn(player_id)}{skip_message}")
        engine._end_player_turn(player_id)
        return False
    if player.health <= 0:
        engine._check_yggdrasil(player_id)
        if player.health <= 0:
            engine._check_game_over()
            return False
    return True
