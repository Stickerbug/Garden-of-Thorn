"""Apply declared equipment, resource, copy and targeting effects."""

from __future__ import annotations

import contextlib
import math
import random
from typing import TYPE_CHECKING, Any, Dict, Iterable, List, NamedTuple, Optional

from cards import CardInstance
from gtn.rules.card_declarations import card_has_flag, card_identity, equipment_projection_declaration
from gtn.rules.runtime_inputs import (
    card_event_declaration as _data_declaration,
    valid_player_index as _valid_player,
)

if TYPE_CHECKING:
    from game_engine import GameEngine
    from gtn.rules.game_engine_state import EquipmentInstance


DAMAGE_ABSORB_EVENT = "on_damage_absorb"
TARGET_RESTRICT_EVENT = "on_target_restrict"
COST_REFRESH_EVENT = "on_cost_refresh"
COPY_EVENT = "on_create_copy"
ELIXIR_RECOVERY_AURA_EVENT = "on_elixir_recovery"
SPECIAL_DAMAGE_SHIELD_FLAG = "blocks_special_effect_damage"
SPECIAL_INTERFERENCE_SHIELD_FLAG = "blocks_special_effect_interference"
_RESOURCE_COST_KEYS = (
    ("e", "elixir"), ("elixir", "elixir"), ("cost_e", "elixir"),
    ("m", "magic"), ("magic", "magic"), ("cost_m", "magic"),
)
_HIT_SWIFT_REACTIONS = (
    ('damage_hit_temp_swift', 'cost_e', 'temp_swift', 'temp_swift_value', 1, '暂时迅捷'),
    ('damage_hit_magic_swift', 'cost_m', 'magic_swift', 'magic_swift_value', 2, '魔力迅捷'),
)


def _grant_payment_shield(engine: GameEngine, player_id: int, equipment: EquipmentInstance, amount: int) -> None:
    if amount > 0:
        engine._add_custom_status_value(player_id, 'jungle:shield', amount)
        engine.log_msg(
            f"{engine.pn(player_id)}的{engine._equipment_card_label(equipment)}使其获得{amount}层护盾",
        )


def after_card_payment(engine: GameEngine, player_id: int, card: CardInstance) -> None:
    if not engine._valid_player_id(player_id):
        return
    player = engine.players[player_id]
    paid_e = max(0, int(getattr(card, '_paid_e_this_play', 0) or 0))
    paid_m = max(0, int(getattr(card, '_paid_m_this_play', 0) or 0))
    for _, equipment in list(engine._active_equipment_targeting_flag(player_id, 'shield_on_paid_elixir')):
        _grant_payment_shield(engine, player_id, equipment, paid_e)
    total_paid = paid_e + paid_m
    for _, equipment in list(engine._active_equipment_targeting_flag(player_id, 'shield_on_paid_any')):
        _grant_payment_shield(engine, player_id, equipment, total_paid)
        engine.deal_attack_damage(
            player_id, 2, 1, attacker_id=player_id, source_card=equipment.card_instance,
            ignore_untargetable=True,
        )

    if bool(player.custom_vars.get('bio_blood_chromosome_active')):
        played_count = player.cards_played_this_turn.get(card_identity(card), 0)
        if played_count >= 2 and not engine._bio_is_magic_card(card):
            dealt = engine.deal_attack_damage(
                player_id, 3, 1, attacker_id=player_id, source_card=card, ignore_untargetable=True,
            )
            player.gain_elixir(1)
            engine.log_msg(f"{engine.pn(player_id)}的血染色体使其受到{dealt}D并回复1E")


def after_damage_hit(engine: GameEngine, target_id: int, amount: int) -> None:
    if amount <= 0 or not engine._valid_player_id(target_id) or engine.current_player != target_id:
        return
    player = engine.players[target_id]
    for flag, cost_field, modifier_flag, modifier_field, layers, label in _HIT_SWIFT_REACTIONS:
        for _, equipment in list(engine._active_equipment_targeting_flag(target_id, flag)):
            # The previous reaction can make its selected card free.
            candidates = [
                card for card in player.hand
                if int(getattr(card, cost_field, 0) or 0) > 0 and engine._card_selectable_by_action(card)
            ]
            if not candidates:
                continue
            selected = random.choice(candidates)
            current = max(0, int(getattr(selected, modifier_field, 0) or 0))
            setattr(selected, modifier_field, current + layers)
            selected.instance_flags.add(modifier_flag)
            engine.log_msg(
                f"{engine.pn(target_id)}的{engine._equipment_card_label(equipment)}"
                f"使{selected.name_cn}获得{layers}层{label}",
            )


def _active_equipment(engine, equipment) -> bool:
    checker = getattr(engine, "_non_stack_equipment_is_active", None)
    if callable(checker):
        return bool(checker(equipment))
    checker = getattr(engine, "_equipment_runtime_active", None)
    return bool(checker(equipment)) if callable(checker) else True


def _equipment_target(engine, equipment, owner_id: int) -> int:
    helper = getattr(engine, "_equipment_effect_target_id", None)
    if callable(helper):
        try:
            return int(helper(equipment, owner_id))
        except Exception:
            pass
    try:
        target_id = int(getattr(equipment, "effect_target", owner_id))
    except (TypeError, ValueError):
        target_id = owner_id
    return target_id if _valid_player(engine, target_id) else owner_id


def _target_selectable(engine, actor_id: int, target_id: int, *, allow_self: bool = True) -> bool:
    if not _valid_player(engine, actor_id) or not _valid_player(engine, target_id):
        return False
    checker = getattr(engine, "_target_can_be_selected", None)
    if callable(checker):
        try:
            return bool(checker(actor_id, target_id, allow_self=allow_self))
        except TypeError:
            return bool(checker(actor_id, target_id, allow_self))
    return engine.players[target_id].health > 0 and (allow_self or actor_id != target_id)


def _status_value(engine, target_id: int, status: str) -> int:
    if not _valid_player(engine, target_id):
        return 0
    return max(0, int(engine._get_status_count(target_id, status) or 0))


def _remove_status_layers(engine, target_id: int, status: str, amount: int) -> None:
    if not _valid_player(engine, target_id) or amount <= 0:
        return
    ps = engine.players[target_id]
    aliases = {
        "poison": "poison", "fire": "fire", "toxic": "toxic", "dodge": "dodge",
        "sluggish": "sluggish", "overload": "overload", "foresight": "foresight",
        "fracture": "fracture", "stagnation": "stagnation", "blind": "blind",
        "heal_block": "heal_block", "weakness": "weakness", "bleed": "bleed",
        "attack_blocked": "attack_blocked", "attack_only": "attack_only", "skip_turn": "skip_turn",
    }
    attr = aliases.get(status)
    if attr:
        setattr(ps, attr, max(0, int(getattr(ps, attr, 0) or 0) - amount))
        engine._normalize_status_value(ps, status)
        return
    current = _status_value(engine, target_id, status)
    setter = getattr(engine, "_set_custom_status_alias_group", None)
    if callable(setter):
        setter(target_id, status, (status,), max(0, current - amount))
    else:
        engine._set_custom_status_value(target_id, status, max(0, current - amount))


def _add_charge(card: CardInstance, amount: int) -> None:
    amount = max(0, int(amount or 0))
    if amount <= 0:
        return
    card.charge_value = max(0, int(getattr(card, "charge_value", 0) or 0)) + amount
    card.instance_flags.add("charge")


def _clear_all_statuses(engine, target_id: int) -> None:
    if not _valid_player(engine, target_id):
        return
    ps = engine.players[target_id]
    for attr in (
        "poison", "fire", "toxic", "dodge", "sluggish", "overload", "foresight",
        "fracture", "stagnation", "blind", "heal_block", "weakness", "bleed",
        "attack_blocked", "attack_only", "magic_blocked", "skip_turn",
    ):
        if hasattr(ps, attr):
            setattr(ps, attr, 0)
    ps.custom_statuses = {}
    normalizer = getattr(engine, "_normalize_statuses", None)
    if callable(normalizer):
        normalizer(target_id)


def _declared_target_id(engine, equipment, owner_id: int, selector: Any) -> int:
    """Resolve a declaration target selector to a player id.

    Selectors are data: ``equipment_target`` (the player the equipment is
    attached to), ``owner``/``self`` (the equipment's owner) or a literal id.
    """
    text = str(selector if selector is not None else "equipment_target").strip().lower()
    if text in ("equipment_target", "attached", "attached_player", "target"):
        return int(_equipment_target(engine, equipment, owner_id))
    if text in ("owner", "equipment_owner", "self", "source"):
        return int(owner_id)
    try:
        return int(text)
    except (TypeError, ValueError):
        return -1


def _resource_cost_map(raw: Any) -> Dict[str, int]:
    """Resolve a declaration ``cost`` block into ``resource -> amount``."""
    costs: Dict[str, int] = {}
    if not isinstance(raw, dict):
        return costs
    for key, resource in _RESOURCE_COST_KEYS:
        if key not in raw:
            continue
        try:
            amount = max(0, int(raw.get(key) or 0))
        except (TypeError, ValueError):
            amount = 0
        if amount:
            costs[resource] = max(costs.get(resource, 0), amount)
    return costs


def _can_pay_resources(engine, owner_id: int, costs: Dict[str, int]) -> bool:
    if not _valid_player(engine, owner_id):
        return False
    return all(
        int(getattr(engine.players[owner_id], resource, 0) or 0) >= amount
        for resource, amount in costs.items()
    )


def _spend_resources(engine, owner_id: int, costs: Dict[str, int], card=None) -> None:
    for resource, amount in costs.items():
        engine._spend_resource(owner_id, resource, amount, card)


def _declared_steps(declaration: Any, key: str = "steps") -> List[dict]:
    if not isinstance(declaration, dict):
        return []
    steps = declaration.get(key)
    return list(steps) if isinstance(steps, list) else []


def _v2_context(engine, *, source_id: int, target_id: Optional[int] = None,
                card: Optional[CardInstance] = None, event: str = "",
                vars: Optional[dict] = None,
                choice: Optional[dict] = None) -> dict:
    """Runtime context for declaration steps that run outside a card play."""
    context = {
        "source_player": int(source_id),
        "target_player": int(target_id if target_id is not None else source_id),
        "target_player_explicit": True,
        "card": card,
        "room": getattr(engine, "room", None),
        "loadout": getattr(engine, "v2_loadout", None),
        "vars": dict(vars or {}),
        "last_damage": 0,
        "current_event": str(event or ""),
        "current_action": {},
    }
    if isinstance(choice, dict):
        context["choice"] = choice
        context["current_action"] = {"choice": choice}
    return context


@contextlib.contextmanager
def _effect_context(engine, context: dict):
    """Publish *context* the way ``engine._run_effect_list`` does.

    Equipment selectors (``equipment_target``/``equipment_owner``) resolve
    through ``engine._active_effect_context``, so declarations evaluated
    outside a card play need the same bookkeeping.
    """
    prev_context = getattr(engine, "_active_effect_context", None)
    prev_choice = getattr(engine, "_active_choice", None)
    engine._active_effect_context = context
    choice = context.get("choice") if isinstance(context, dict) else None
    if isinstance(choice, dict):
        engine._active_choice = choice
    try:
        yield context
    finally:
        engine._active_effect_context = prev_context
        engine._active_choice = prev_choice


def _run_declared_steps(engine, context: dict, steps: Any) -> None:
    """Run a declaration's v2 steps through the shared mod runtime."""
    if not isinstance(steps, list) or not steps:
        return
    from mod_runtime_v2 import run_v2_steps

    with _effect_context(engine, context):
        result = run_v2_steps(engine, context, steps)
    if isinstance(result, dict) and result.get("needs_v2_ui"):
        engine._store_v2_ui_pause(result.get("v2_ui_pause") or {})


def _distribute_charge_to_hand(engine, target_id: int, total: int, mode: str = "ceil_even") -> int:
    """Spread *total* charge over every hand card of *target_id*.

    ``ceil_even`` (the historical copper rod wording) gives every card
    ``ceil(total / hand size)`` layers, ``exact`` floors the division and
    ``fixed`` is handled by the caller.  Charge is written without touching
    ``disabled_flags`` -- that is the behaviour the pre-6a helper had, and the
    A/B run compares against it.
    """
    if not _valid_player(engine, target_id):
        return 0
    hand = list(getattr(engine.players[target_id], "hand", []) or [])
    if not hand:
        return 0
    total = max(0, int(total or 0))
    if str(mode or "ceil_even").strip().lower() == "exact":
        amount = total // len(hand)
    else:
        amount = int(math.ceil(total / len(hand)))
    if amount <= 0:
        return 0
    for hand_card in hand:
        _add_charge(hand_card, amount)
    return amount


def _absorb_cost_map(declaration: dict) -> Dict[str, int]:
    """Resolve a declaration ``cost`` block into ``resource -> amount``."""
    return _resource_cost_map(declaration.get("cost"))


def _absorb_when_matches(declaration: dict, kind: str) -> bool:
    when = str(declaration.get("when", "any") or "any").strip().lower()
    if when in ("", "any", "all", "both"):
        return True
    if when in ("attack", "attack_damage", "hits"):
        return str(kind or "").strip().lower() == "attack"
    if when in ("direct", "direct_damage", "effect"):
        return str(kind or "").strip().lower() == "direct"
    return False


def try_declared_damage_absorb(engine, target_id: int, damage: int, kind: str = "any") -> bool:
    """Let data declared equipment absorbers eat incoming *damage*.

    The equipment card owns the declaration (``events.on_damage_absorb``):

    * ``when``   -- ``any`` (default) / ``attack`` / ``direct``;
    * ``target`` -- whose damage is absorbed (``equipment_target`` default);
    * ``cost``   -- resources the equipment owner pays per absorption
                    (``{"m": 1}`` for the Magic Copper Rod);
    * ``charge_to_hand`` -- how the absorbed points turn into hand charge
                    (``{"mode": "ceil_even"}`` is the historical formula);
    * ``log``    -- battle log template ({source} / {target} / {damage} /
                    {amount}).

    The first matching, payable declaration wins, in player/equipment order --
    exactly the order the pre-6a Magic Copper Rod scan used.
    """
    if damage <= 0 or not _valid_player(engine, target_id):
        return False
    for owner_id, owner in enumerate(getattr(engine, "players", []) or []):
        for equipment in list(getattr(owner, "equipment", []) or []):
            if not _active_equipment(engine, equipment):
                continue
            card_def = getattr(getattr(equipment, "card_instance", None), "card_def", None)
            declaration = _data_declaration(card_def, DAMAGE_ABSORB_EVENT)
            if not declaration:
                continue
            if not _absorb_when_matches(declaration, kind):
                continue
            if _declared_target_id(engine, equipment, owner_id, declaration.get("target")) != int(target_id):
                continue
            costs = _absorb_cost_map(declaration)
            if any(
                int(getattr(engine.players[owner_id], resource, 0) or 0) < amount
                for resource, amount in costs.items()
            ):
                continue
            for resource, amount in costs.items():
                engine._spend_resource(owner_id, resource, amount, equipment.card_instance)
            spread = declaration.get("charge_to_hand")
            mode = str((spread or {}).get("mode", "ceil_even")) if isinstance(spread, dict) else "ceil_even"
            charged = _distribute_charge_to_hand(engine, target_id, damage, mode)
            log = declaration.get("log")
            if log:
                engine.log_msg(engine._format_step_log(
                    str(log),
                    source=engine.pn(owner_id),
                    target=engine.pn(target_id),
                    damage=int(damage),
                    total=int(damage),
                    amount=charged,
                ))
            return True
    return False


def cleanup_turn_end(engine, player_id: int) -> None:
    cleanup = engine.custom_vars.get("void_dlc_illuminati_cleanup")
    if not isinstance(cleanup, list):
        return
    remaining = []
    for entry in cleanup:
        if not isinstance(entry, dict) or int(entry.get("source_id", -1)) != player_id:
            remaining.append(entry)
            continue
        if entry.get("clear_all"):
            _clear_all_statuses(engine, int(entry.get("target_id", -1)))
        else:
            _remove_status_layers(
                engine,
                int(entry.get("target_id", -1)),
                str(entry.get("status") or ""),
                max(0, int(entry.get("amount", 0) or 0)),
            )
    if remaining:
        engine.custom_vars["void_dlc_illuminati_cleanup"] = remaining
    else:
        engine.custom_vars.pop("void_dlc_illuminati_cleanup", None)


def refresh_dynamic_costs(engine) -> None:
    """Run every card's declared ``on_cost_refresh`` cleanup.

    A card that used to compute its cost from live state declares the legacy
    keys it may still carry plus the overrides to reset::

        {"events": {"on_cost_refresh": {
            "legacy_vars": ["void_dlc_nut_dynamic_cost"],
            "reset": ["cost_e_override"]}}}

    The block clears overrides stored by older builds or saves when one of
    the declared keys is removed.
    """
    for player in getattr(engine, "players", []) or []:
        for zone_name in ("hand", "deck", "discard", "exile"):
            for card in list(getattr(player, zone_name, []) or []):
                if type(card) is CardInstance:
                    custom = getattr(card, "custom_vars", None)
                    if type(custom) is dict and not custom:
                        continue
                declaration = _data_declaration(getattr(card, "card_def", None), COST_REFRESH_EVENT)
                if not declaration:
                    continue
                custom = getattr(card, "custom_vars", None)
                if not isinstance(custom, dict):
                    continue
                legacy_vars = [
                    str(name) for name in (declaration.get("legacy_vars") or []) if str(name or "")
                ]
                if not any(custom.pop(name, None) is not None for name in legacy_vars):
                    continue
                reset = declaration.get("reset") or ["cost_e_override"]
                for attr in reset:
                    if not hasattr(card, str(attr)):
                        continue
                    setattr(card, str(attr), None)


def prepare_copy_card(engine, owner_id: int, parent: CardInstance, copy_card: CardInstance) -> None:
    """Run the parent card's declared ``on_create_copy`` steps on *copy_card*.

    Card data owns what an exiled copy keeps::

        {"events": {"on_create_copy": {"steps": [
            {"op": "card_prop_change", "mode": "add",
             "property": "magic_swift_value", "amount": 2}]}}}

    The steps run with ``card`` bound to the copy, so ``current_card`` refs and
    ``self`` targets address the copy rather than the original.
    """
    if parent is None or copy_card is None:
        return
    declaration = _data_declaration(getattr(parent, "card_def", None), COPY_EVENT)
    if not declaration:
        return
    steps = _declared_steps(declaration, "steps")
    if not steps and isinstance(declaration.get("body"), list):
        steps = list(declaration["body"])
    context = _v2_context(
        engine,
        source_id=int(owner_id),
        target_id=int(owner_id),
        card=copy_card,
        event=COPY_EVENT,
    )
    _run_declared_steps(engine, context, steps)


def _has_equipment_targeting_flag(engine, player_id: int, flag: str) -> bool:
    """True when an active equipment attached to ``player_id`` declares ``flag``."""
    if not _valid_player(engine, player_id):
        return False
    for owner_id, owner in enumerate(getattr(engine, "players", []) or []):
        for equipment in list(getattr(owner, "equipment", []) or []):
            if not _active_equipment(engine, equipment):
                continue
            if _equipment_target(engine, equipment, owner_id) != player_id:
                continue
            if card_has_flag(getattr(equipment, "card_instance", None), flag):
                return True
    return False


def blocks_special_effect_damage(engine, player_id: int) -> bool:
    """Special-effect damage immunity, declared by the shield card's flags."""
    return _has_equipment_targeting_flag(engine, player_id, SPECIAL_DAMAGE_SHIELD_FLAG)


def blocks_special_effect_interference(engine, player_id: int) -> bool:
    """Interference immunity (the magic mask), declared by the shield card's flags."""
    return _has_equipment_targeting_flag(engine, player_id, SPECIAL_INTERFERENCE_SHIELD_FLAG)


class ElixirRecoveryAura(NamedTuple):
    """Data-declared turn-start aura of an equipment attached to the turn player.

    ``elixir`` adds to the target's elixir recovery, ``overload`` is applied to
    the target before that recovery is granted, and ``log`` (optional) owns the
    battle-log wording for the overload part of the effect.
    """

    elixir: int
    overload: int
    log: Optional[str]


def _declared_int(engine, owner_id: int, raw: Any, card: Optional[CardInstance]) -> int:
    """Resolve a declaration value that may be a literal or a v2 expression."""
    if raw is None or isinstance(raw, bool):
        return int(raw or 0)
    if isinstance(raw, (int, float)):
        return int(raw)
    try:
        return int(engine._eval_int(owner_id, raw, card))
    except Exception:  # noqa: BLE001 - a broken declaration must not break the turn
        return 0


def declared_elixir_recovery_aura(engine, equipment, owner_id: int) -> ElixirRecoveryAura:
    """Resolve an equipment's ``events.on_elixir_recovery`` declaration block.

    The block replaces the CardName tests the turn-start recovery loop used to
    run (for example "Pincer costs its target one overload"): the engine only
    resolves the numbers and the wording, the card data owns the mechanic.
    """
    card_def = getattr(equipment, "card_def", None)
    declaration = _data_declaration(card_def, ELIXIR_RECOVERY_AURA_EVENT)
    if declaration is None:
        for effect in getattr(card_def, "effects", None) or []:
            if isinstance(effect, dict) and effect.get("type") == ELIXIR_RECOVERY_AURA_EVENT:
                params = effect.get("params")
                declaration = params if isinstance(params, dict) else {}
                break
    if not isinstance(declaration, dict):
        return ElixirRecoveryAura(0, 0, None)
    card = getattr(equipment, "card_instance", None)
    elixir = _declared_int(engine, owner_id, declaration.get("elixir"), card)
    overload = max(0, _declared_int(engine, owner_id, declaration.get("overload"), card))
    log = declaration.get("log")
    log = str(log) if isinstance(log, str) and log else None
    return ElixirRecoveryAura(elixir, overload, log)


def run_response_after_resolution(engine, responder_id: int, counter_card, original_card,
                                  steps: Any, *, target_id: Optional[int] = None) -> None:
    """Run the ``after_resolution`` steps of an ``on_response`` declaration."""
    if not isinstance(steps, list) or not steps:
        return
    context = _v2_context(
        engine,
        source_id=int(responder_id),
        target_id=int(responder_id if target_id is None else target_id),
        card=counter_card,
        event="response_after_resolution",
        vars={"original_card_def_id": getattr(original_card, "def_id", "")},
    )
    context["original_card"] = original_card
    _run_declared_steps(engine, context, steps)


# Attributes mirrored when equipment is suspended or resumed.
_PROJECTION_ATTRS = ("armor", "max_elixir", "max_magic")


def apply_equipment_projection(engine, owner_id: int, equipment, phase: str, *,
                               run_destroy_event: bool = True,
                               was_sealed: bool = False) -> bool:
    """Apply/revoke the data declared passive stat projection of an equipment.

    ``phase`` is ``suspend`` (sealed), ``resume`` (unsealed again) or
    ``cleanup`` (destroyed / transformed).  ``cleanup`` honours the block's
    ``on_destroy`` / ``on_transform`` switches so a card whose removal is
    already covered by an ``equipment_destroy`` script is not charged twice.
    """
    declaration = equipment_projection_declaration(equipment)
    if not declaration:
        return False
    if phase == "cleanup":
        if was_sealed:
            return False
        if run_destroy_event and declaration.get("on_destroy", True) is False:
            return False
        if not run_destroy_event and declaration.get("on_transform", True) is False:
            return False
    target_id = _equipment_target(engine, equipment, owner_id)
    if not engine._valid_player_id(target_id):
        return False
    player = engine.players[target_id]
    delta_sign = -1 if phase == "resume" else 1
    card = getattr(equipment, "card_instance", None)
    for attr in _PROJECTION_ATTRS:
        raw = declaration.get(attr)
        if raw is None:
            continue
        amount = delta_sign * _declared_int(engine, owner_id, raw, card)
        if not amount:
            continue
        current = int(getattr(player, attr, 0) or 0)
        setattr(player, attr, max(0, current + amount))
        for source, limit in (("elixir", "max_elixir"), ("magic", "max_magic")):
            if attr != limit:
                continue
            pooled = int(getattr(player, source, 0) or 0)
            if pooled > int(getattr(player, limit, 0) or 0):
                setattr(player, source, int(getattr(player, limit, 0) or 0))
    return True


def equipment_target_restriction(engine, equipment, owner_id: int) -> Optional[tuple[int, int]]:
    """Resolve a data declared ``on_target_restrict`` block.

    Returns ``(restricted_player, forced_target)``: while the equipment is
    attached, the *restricted* player may only aim player-target cards at the
    *forced target* (the Eyeball wording: "目标只能指向装备拥有者", declared as
    ``{"from": "equipment_target", "to": "owner"}``).
    """
    card_def = getattr(getattr(equipment, "card_instance", None), "card_def", None)
    declaration = _data_declaration(card_def, TARGET_RESTRICT_EVENT)
    if not declaration:
        return None
    from_id = _declared_target_id(engine, equipment, owner_id, declaration.get("from", "equipment_target"))
    to_id = _declared_target_id(engine, equipment, owner_id, declaration.get("to", "owner"))
    if not _valid_player(engine, from_id) or not _valid_player(engine, to_id):
        return None
    return int(from_id), int(to_id)


def forced_random_target(engine, actor_id: int, candidates: Iterable[int], chosen: int = -1) -> int:
    candidate_ids = [int(target_id) for target_id in candidates if _valid_player(engine, target_id)]
    forced_targets: List[int] = []
    for owner_id, owner in enumerate(engine.players):
        for equipment in list(getattr(owner, "equipment", []) or []):
            if not _active_equipment(engine, equipment):
                continue
            restriction = equipment_target_restriction(engine, equipment, owner_id)
            if restriction is None:
                continue
            forced, _forced_target = restriction
            if forced in candidate_ids and forced not in forced_targets:
                forced_targets.append(forced)
    if forced_targets:
        return random.choice(forced_targets)
    return chosen if chosen in candidate_ids else (random.choice(candidate_ids) if candidate_ids else -1)


def forced_choice_target(engine, actor_id: int, card: Optional[CardInstance], chosen: int = -1) -> Optional[int]:
    if card is None or not _valid_player(engine, actor_id):
        return None
    try:
        flags = engine._effective_card_flags(card)
    except Exception:
        flags = set(getattr(card, "flags", set()) or set())
    if "wide_strike" in flags or getattr(card, "card_type", "") == "guard":
        return None
    if getattr(engine, "_card_is_self_only", lambda value: False)(card):
        return None
    owner_targets = []
    for owner_id, owner in enumerate(getattr(engine, "players", []) or []):
        for equipment in list(getattr(owner, "equipment", []) or []):
            if not _active_equipment(engine, equipment):
                continue
            restriction = equipment_target_restriction(engine, equipment, owner_id)
            if restriction is None:
                continue
            restricted_player, forced_target = restriction
            if (
                restricted_player == actor_id
                and _target_selectable(engine, actor_id, forced_target, allow_self=True)
            ):
                owner_targets.append(forced_target)
    if not owner_targets:
        return None
    if chosen in owner_targets:
        return int(chosen)
    return int(owner_targets[0])
