"""Resolve deferred damage responses and equipment choices that can pause play."""

from __future__ import annotations

import copy
import uuid
from typing import Any, Iterable, Iterator, List, Optional

from cards import CARD_DEFS, CardInstance
from gtn.rules.card_declarations import VOID_CARD_ID
from gtn.rules.card_play import choice_is_cancelled
from gtn.rules.declared_card_effects import (
    _active_equipment,
    _can_pay_resources,
    _declared_steps,
    _effect_context,
    _equipment_target,
    _resource_cost_map,
    _run_declared_steps,
    _spend_resources,
    _target_selectable,
    _v2_context,
)
from gtn.rules.runtime_inputs import (
    card_event_declaration as _data_declaration,
    valid_player_index as _valid_player,
)
from mod_spec_v2 import EQUIPMENT_TURN_START_CHOICE_EVENT, TURN_START_HAND_PICKER


# Serialized key shared with previously suspended games.
DAMAGE_QUEUE_KEY = "void_dlc_deferred_damage_queue"
TURN_START_CARD_CHOICE = "turn_start_card_choice"
DAMAGE_QUEUE_RESPONSE_TRIGGERS = {
    "self_or_sourceless_damage": "sourceless_or_self",
}
# Older suspended responses may still use the horn: option prefix.
DAMAGE_RESPONSE_KIND = "response"


def _find_card(engine, instance_id: Any) -> Optional[CardInstance]:
    finder = getattr(engine, "_find_card_by_instance_id", None)
    if callable(finder):
        try:
            return finder(int(instance_id))
        except (TypeError, ValueError):
            return None
    return None


def _find_equipment(engine, instance_id: Any):
    finder = getattr(engine, "_find_equipment_by_card_instance_id", None)
    if not callable(finder):
        return None, None
    try:
        return finder(int(instance_id))
    except (TypeError, ValueError):
        return None, None


def _damage_queue(engine) -> List[dict]:
    queue = engine.custom_vars.get(DAMAGE_QUEUE_KEY)
    if not isinstance(queue, list):
        queue = []
        engine.custom_vars[DAMAGE_QUEUE_KEY] = queue
    return queue


def _damage_player_id(value: Any) -> int:
    try:
        return int(value)
    except (TypeError, ValueError):
        return -1


def _damage_response_scope(target_id: int, source_id: Any) -> str | None:
    source_id = _damage_player_id(source_id)
    if source_id < 0 or source_id == target_id:
        return "sourceless_or_self"
    return None


def _matches_damage_response(card: CardInstance, scope: str) -> bool:
    trigger = getattr(getattr(card, "card_def", None), "response_trigger", "")
    return DAMAGE_QUEUE_RESPONSE_TRIGGERS.get(str(trigger or "").strip().lower()) == scope


def _damage_response_negates(card: Optional[CardInstance]) -> bool:
    """Does the responding card cancel the queued damage?

    The card's ``on_response`` block may declare ``negates_damage``; the Horn
    wording ("不使所响应伤害失效") leaves it at the default ``False`` so the
    answered hit still lands after the response resolves.
    """
    events = getattr(getattr(card, "card_def", None), "v2_events", None)
    block = events.get("on_response") if isinstance(events, dict) else None
    if isinstance(block, dict) and "negates_damage" in block:
        return bool(block.get("negates_damage"))
    return False


def _eligible_damage_response_cards(engine, target_id: int, source_id: Any) -> Iterator[CardInstance]:
    if not 0 <= target_id < len(engine.players):
        return
    player = engine.players[target_id]
    if player.health <= 0 or not player.hand:
        return
    scope = _damage_response_scope(target_id, source_id)
    if scope is None:
        return
    for card in list(player.hand):
        if _matches_damage_response(card, scope) and engine._can_pay_counter_card(target_id, card):
            yield card


def _enqueue_damage_response(engine, **event) -> bool:
    _damage_queue(engine).append({"id": str(uuid.uuid4()), **event, "attempted_responders": []})
    if getattr(engine, "pending_v2_ui", None) is None:
        _run_damage_queue(engine)
    return True


def _apply_deferred_damage(engine, event: dict) -> int:
    depth = max(0, int(getattr(engine, "_void_dlc_damage_resume_depth", 0) or 0))
    game_over_depth = max(0, int(getattr(engine, "_game_over_defer_depth", 0) or 0))
    engine._void_dlc_damage_resume_depth = depth + 1
    engine._game_over_defer_depth = game_over_depth + 1
    try:
        if event.get("kind") == "attack":
            from gtn.rules.attack_damage import deal_attack_damage

            card_data = event.get("source_card")
            source_card = CardInstance.from_dict(card_data) if isinstance(card_data, dict) else None
            attacker_id = _damage_player_id(event.get("source_id"))
            return int(deal_attack_damage(
                engine,
                int(event.get("target_id", -1)),
                max(0, int(event.get("amount", 0) or 0)),
                max(1, int(event.get("hits", 1) or 1)),
                is_battery=bool(event.get("is_battery")),
                is_precision=bool(event.get("is_precision")),
                attacker_id=attacker_id,
                source_card=source_card,
                ignore_untargetable=bool(event.get("ignore_untargetable")),
                crit_bonus_multiplier=float(event.get("crit_bonus_multiplier", 1.0)),
                crit_bonus_damage=int(event.get("crit_bonus_damage", 0)),
                already_scaled=True,
            ) or 0)
        from gtn.rules.direct_damage import settle_direct_damage

        target_id = int(event.get("target_id", -1))
        if not _valid_player(engine, target_id):
            return 0
        # The queued amount already includes the incoming damage multiplier.
        return int(settle_direct_damage(
            engine,
            target_id,
            max(0, int(event.get("amount", 0) or 0)),
            str(event.get("source") or ""),
            event.get("source_id"),
            damage_type=event.get("damage_type"),
            damage_tag=event.get("damage_tag"),
            silent=bool(event.get("silent", False)),
            reason=event.get("reason", ""),
        ) or 0)
    finally:
        engine._void_dlc_damage_resume_depth = depth
        engine._game_over_defer_depth = game_over_depth


def _finish_damage_queue(engine) -> dict:
    engine.custom_vars.pop(DAMAGE_QUEUE_KEY, None)
    if max(0, int(getattr(engine, "_card_resolution_depth", 0) or 0)) == 0:
        alive_before = getattr(engine, "_deferred_card_alive_before", None)
        if alive_before is not None:
            engine._deferred_card_alive_before = None
            engine._card_resolution_target_snapshot = None
            depth = max(0, int(getattr(engine, "_game_over_defer_depth", 0) or 0))
            engine._game_over_defer_depth = depth + 1
            try:
                engine._finalize_deferred_card_deaths(alive_before)
            finally:
                engine._game_over_defer_depth = depth
    engine._check_game_over()
    return {"success": True}


def _run_damage_queue(engine) -> dict:
    queue = _damage_queue(engine)
    while queue:
        event = queue[0]
        responder_id = int(event.get("target_id", -1))
        attempted = {int(value) for value in event.get("attempted_responders", [])}
        cards = [] if responder_id in attempted else list(
            _eligible_damage_response_cards(engine, responder_id, event.get("source_id")),
        )
        if not cards:
            queue.pop(0)
            _apply_deferred_damage(engine, event)
            continue
        state = {
            "kind": "damage_queue",
            "player_id": responder_id,
            "event_id": str(event.get("id") or ""),
        }
        card_options = [{
            "value": "pass",
            "label_cn": "不响应",
            "label_en": "Do not respond",
        }]
        for card in cards:
            card_options.append({
                "value": f"{DAMAGE_RESPONSE_KIND}:{int(card.instance_id)}",
                "label_cn": "使用此响应",
                "label_en": "Use this response",
                "card": card.to_dict(),
            })
        control = {
            "id": "response",
            "type": "card_catalog_picker",
            "label_cn": "选择响应",
            "label_en": "Choose a response",
            "options": card_options,
        }
        return _pause(
            engine,
            state,
            player_id=responder_id,
            purpose="damage_response",
            component=_choice_component(
                title_cn="伤害响应",
                title_en="Damage Response",
                text_cn=f"即将受到{max(0, int(event.get('amount', 0) or 0))}点伤害",
                text_en=f"Incoming damage: {max(0, int(event.get('amount', 0) or 0))}",
                control=control,
                cancellable=True,
            ),
            control_id="response",
            timeout_ms=30000,
        )
    return _finish_damage_queue(engine)


def maybe_defer_direct_damage(engine, target_id: int, amount: int, source: str,
                              source_id: Any, damage_type: Any, damage_tag: Any, *,
                              silent: bool = False, reason: str = "") -> bool:
    if (
        max(0, int(getattr(engine, "_void_dlc_damage_resume_depth", 0) or 0)) > 0
        or int(amount or 0) <= 0
    ):
        return False
    target_id = _damage_player_id(target_id)
    if next(_eligible_damage_response_cards(engine, target_id, source_id), None) is None:
        return False
    event = {
        "kind": "direct",
        "target_id": target_id,
        "amount": max(0, int(amount or 0)),
        "source": str(source or ""),
        "source_id": source_id,
        "damage_type": damage_type,
        "damage_tag": damage_tag,
    }
    if silent:
        event["silent"] = True
    if reason:
        event["reason"] = reason
    return _enqueue_damage_response(engine, **event)


def maybe_defer_attack_damage(engine, target_id: int, amount: int, hits: int,
                              attacker_id: int, source_card: Optional[CardInstance],
                              *, is_battery: bool, is_precision: bool,
                              ignore_untargetable: bool, crit_bonus_multiplier: float = 1.0,
                              crit_bonus_damage: int = 0) -> bool:
    normalized_attacker_id = _damage_player_id(attacker_id)
    target_id = _damage_player_id(target_id)
    if (
        max(0, int(getattr(engine, "_void_dlc_damage_resume_depth", 0) or 0)) > 0
        or int(amount or 0) <= 0
        or int(hits or 0) <= 0
        or (
            not is_battery
            and normalized_attacker_id >= 0
            and normalized_attacker_id != target_id
        )
    ):
        return False
    if next(_eligible_damage_response_cards(engine, target_id, normalized_attacker_id), None) is None:
        return False
    event = {
        "kind": "attack",
        "target_id": target_id,
        "amount": max(0, int(amount or 0)),
        "hits": max(1, int(hits or 1)),
        "source_id": normalized_attacker_id,
        "source_card": source_card.to_dict() if source_card is not None else None,
        "is_battery": bool(is_battery),
        "is_precision": bool(is_precision),
        "ignore_untargetable": bool(ignore_untargetable),
    }
    if crit_bonus_multiplier != 1.0:
        event["crit_bonus_multiplier"] = crit_bonus_multiplier
    if crit_bonus_damage:
        event["crit_bonus_damage"] = crit_bonus_damage
    return _enqueue_damage_response(engine, **event)


def _choice_component(*, title_cn: str, title_en: str, control: dict,
                      text_cn: str = "", text_en: str = "", cancellable: bool = False) -> dict:
    buttons = [{"id": "confirm", "text_cn": "确认", "text_en": "Confirm", "role": "confirm"}]
    if cancellable:
        buttons.append({"id": "cancel", "text_cn": "取消", "text_en": "Cancel", "role": "cancel"})
    return {
        "type": "modal",
        "title_cn": title_cn,
        "title_en": title_en,
        "text_cn": text_cn,
        "text_en": text_en,
        "controls": [control],
        "buttons": buttons,
        "style": {"accent": "void-dlc"},
    }


def _pause(engine, state: dict, *, player_id: int, purpose: str, component: dict,
           control_id: str, display_card_instance_id: Optional[int] = None,
           timeout_ms: int = 60000) -> dict:
    from mod_runtime_v2 import _sanitize_ui_component

    context = {"source_player": player_id, "target_player": player_id, "vars": {}}
    safe_component = _sanitize_ui_component(engine, context, component)
    state = copy.deepcopy(state)
    state["waiting"] = {"purpose": purpose, "control_id": control_id}
    pause = {
        "request_id": str(uuid.uuid4()),
        "component": safe_component,
        "target_player": player_id,
        "timeout_ms": max(0, int(timeout_ms)),
        "context": context,
        "resume_kind": "void_dlc",
        "resume_state": state,
    }
    engine._store_v2_ui_pause(pause, _find_card(engine, display_card_instance_id))
    return {"success": True, "needs_v2_ui": True}


def _select_control(control_id: str, options: List[dict], label_cn: str, label_en: str) -> dict:
    return {
        "id": control_id,
        "type": "select",
        "label_cn": label_cn,
        "label_en": label_en,
        "options": options,
    }


def _player_control(control_id: str, allowed: Iterable[int], label_cn: str, label_en: str) -> dict:
    return {
        "id": control_id,
        "type": "player_picker",
        "label_cn": label_cn,
        "label_en": label_en,
        "allowed_player_ids": [int(player_id) for player_id in allowed],
    }


def _finish_resume_handler(engine, state: dict) -> dict:
    handler_name = str(state.get("resume_handler") or "")
    player_id = int(state.get("turn_player_id", state.get("player_id", 0)) or 0)
    if handler_name:
        handler = getattr(engine, handler_name, None)
        if callable(handler):
            handler(player_id)
    return {"success": True}


def _turn_start_choice_declaration(equipment) -> Optional[dict]:
    """The equipment card's passive ``on_turn_start_choice`` block, if any."""
    if equipment is None:
        return None
    card_def = getattr(getattr(equipment, "card_instance", None), "card_def", None)
    return _data_declaration(card_def, EQUIPMENT_TURN_START_CHOICE_EVENT)


def _turn_start_choice_id(declaration: dict) -> str:
    return str(declaration.get("id") or EQUIPMENT_TURN_START_CHOICE_EVENT)


def _turn_start_choice_allowed_players(engine, owner_id: int, declaration: dict) -> List[int]:
    """Player ids the declaration's ``player_picker`` control may offer."""
    control = declaration.get("control") if isinstance(declaration.get("control"), dict) else {}
    allowed = control.get("allowed", "selectable_players")
    if isinstance(allowed, str):
        selector = allowed.strip().lower()
        if selector in ("", "selectable_players", "any", "selectable"):
            return [
                target for target in range(len(engine.players))
                if _target_selectable(engine, owner_id, target, allow_self=True)
            ]
        try:
            allowed = [int(selector)]
        except (TypeError, ValueError):
            return []
    if not isinstance(allowed, (list, tuple, set)):
        return []
    return [int(value) for value in allowed if _valid_player(engine, value)]


def _turn_start_choice_control(engine, owner_id: int, declaration: dict) -> Optional[dict]:
    """Build the UI control a decision block declares (or ``None`` when empty)."""
    control = declaration.get("control") if isinstance(declaration.get("control"), dict) else {}
    kind = str(control.get("type") or "select").strip().lower()
    control_id = str(control.get("id") or "choice")
    label_cn = str(control.get("label_cn") or "")
    label_en = str(control.get("label_en") or "")
    if kind in ("player_picker", "player", "player_select"):
        allowed = _turn_start_choice_allowed_players(engine, owner_id, declaration)
        if not allowed:
            return None
        return _player_control(control_id, allowed, label_cn, label_en)
    options = [
        {
            "value": option.get("value"),
            "label_cn": str(option.get("label_cn") or ""),
            "label_en": str(option.get("label_en") or ""),
        }
        for option in (control.get("options") or [])
        if isinstance(option, dict)
    ]
    if not options:
        return None
    return _select_control(control_id, options, label_cn, label_en)


def _turn_start_choice_ready(engine, owner_id: int, turn_player_id: int, declaration: dict,
                             equipment) -> bool:
    """Can this entry be offered / applied right now?"""
    if declaration.get("owner_is_turn_player") and owner_id != turn_player_id:
        return False
    costs = _resource_cost_map(declaration.get("cost"))
    if costs and not _can_pay_resources(engine, owner_id, costs):
        return False
    when = declaration.get("when")
    if when is None:
        return True
    from mod_runtime_v2 import check_v2_condition

    context = _v2_context(
        engine,
        source_id=owner_id,
        target_id=turn_player_id,
        card=getattr(equipment, "card_instance", None),
        event=EQUIPMENT_TURN_START_CHOICE_EVENT,
    )
    with _effect_context(engine, context):
        return bool(check_v2_condition(engine, context, when))


def _turn_start_choice_branch(declaration: dict, value: Any) -> Optional[dict]:
    """The ``choices`` entry matching a submitted control value."""
    for branch in declaration.get("choices") or []:
        if not isinstance(branch, dict):
            continue
        if str(branch.get("value")) == str(value):
            return branch
    return None


def queue_turn_start_choices(engine, player_id: int, resume_handler: str, *, hand_cards: bool = False) -> bool:
    """Queue every ``on_turn_start_choice`` equipment attached to *player_id*.

    The declaration (card data) owns the UI control, the cost, the optional
    ``when`` condition and the effect steps; the engine only schedules the
    entries, pauses for the seat making each choice and resumes the queue.
    """
    if not _valid_player(engine, player_id):
        return False
    entries = []
    for owner_id, owner in enumerate(engine.players):
        for equipment in list(getattr(owner, "equipment", []) or []):
            if not _active_equipment(engine, equipment):
                continue
            declaration = _turn_start_choice_declaration(equipment)
            if not declaration or _turn_start_picks_hand_card(declaration) != hand_cards:
                continue
            target_id = _equipment_target(engine, equipment, owner_id)
            if target_id != player_id:
                continue
            entries.append({
                "type": _turn_start_choice_id(declaration),
                "owner_id": owner_id,
                "target_id": target_id,
                "equipment_instance_id": equipment.card_instance.instance_id,
            })
    if not entries:
        return False
    state = {
        "kind": "turn_start",
        "player_id": player_id,
        "turn_player_id": player_id,
        "resume_handler": str(resume_handler or ""),
        "entries": entries,
    }
    result = _run_turn_start_state(engine, state, resume_if_empty=False)
    return bool(result.get("needs_v2_ui") or result.get("needs_choice"))


def _turn_start_picks_hand_card(declaration: dict) -> bool:
    control = declaration.get("control")
    return isinstance(control, dict) and control.get("type") == TURN_START_HAND_PICKER


def _hand_choice_candidates(
    engine, entry: dict, equipment, declaration: dict, cards: Iterable[CardInstance],
) -> list[CardInstance]:
    owner_id, target_id = entry["owner_id"], entry["target_id"]
    source = equipment.card_instance
    context = _v2_context(engine, source_id=owner_id, target_id=target_id, card=source,
                          event=EQUIPMENT_TURN_START_CHOICE_EVENT, choice={"target_player_id": target_id})
    filters = declaration["control"].get("filter")
    with _effect_context(engine, context):
        return [item for item in cards if engine._card_matches_filter(item, filters, owner_id, source)]


def _pause_for_hand_card(engine, state: dict, entry: dict, equipment, declaration: dict) -> dict | None:
    player_id = entry["target_id"]
    candidates = _hand_choice_candidates(engine, entry, equipment, declaration, engine.players[player_id].hand)
    if not candidates:
        return None
    engine._fire_window_open_hook(
        'on_choice_window', player_id, player_id, None,
        window='choice', choice_type='choose_card_from_hand', def_id='',
    )
    state["active_entry"] = entry
    engine._pending_turn_start_card_choice = state
    pending = {
        "kind": TURN_START_CARD_CHOICE,
        "player_id": player_id,
        "choice_type": "choose_card_from_hand",
        "choice_params": {
            "cancellable": bool(declaration.get("cancellable")),
            "title": declaration.get("title_cn", ""),
            "message": declaration.get("text_cn", ""),
        },
        "card": equipment.card_instance.to_dict(),
        "hand_cards": [card.to_dict() for card in candidates],
        "target_player_id": player_id,
    }
    engine.pending_choice = pending
    return {"success": True, "needs_choice": True, **pending}


def _run_turn_start_state(engine, state: dict, *, resume_if_empty: bool = True) -> dict:
    entries = state.get("entries") if isinstance(state.get("entries"), list) else []
    while entries:
        entry = entries.pop(0)
        owner_id = int(entry.get("owner_id", -1))
        target_id = int(entry.get("target_id", -1))
        equipment_owner, equipment = _find_equipment(engine, entry.get("equipment_instance_id"))
        if (
            equipment is None
            or equipment_owner != owner_id
            or not _active_equipment(engine, equipment)
            or _equipment_target(engine, equipment, owner_id) != target_id
        ):
            continue
        declaration = _turn_start_choice_declaration(equipment)
        if not declaration:
            continue
        if not _turn_start_choice_ready(engine, owner_id, target_id, declaration, equipment):
            continue
        if _turn_start_picks_hand_card(declaration):
            if result := _pause_for_hand_card(engine, state, entry, equipment, declaration):
                return result
            continue
        control = _turn_start_choice_control(engine, owner_id, declaration)
        if control is None:
            continue
        state["active_entry"] = entry
        return _pause(
            engine,
            state,
            player_id=owner_id,
            purpose=_turn_start_choice_id(declaration),
            component=_choice_component(
                title_cn=str(declaration.get("title_cn") or ""),
                title_en=str(declaration.get("title_en") or ""),
                text_cn=str(declaration.get("text_cn") or ""),
                text_en=str(declaration.get("text_en") or ""),
                control=control,
                cancellable=bool(declaration.get("cancellable")),
            ),
            control_id=str(control.get("id") or "choice"),
            display_card_instance_id=entry.get("equipment_instance_id"),
        )
    if resume_if_empty:
        return _finish_resume_handler(engine, state)
    # The initial caller continues directly when no window was opened.
    return {"success": True}


def _resume_turn_start(engine, state: dict, purpose: str, value: Any, cancelled: bool) -> dict:
    entry = state.pop("active_entry", {}) if isinstance(state.get("active_entry"), dict) else {}
    owner_id = int(entry.get("owner_id", -1))
    equipment_owner, equipment = _find_equipment(engine, entry.get("equipment_instance_id"))
    valid_equipment = (
        equipment is not None
        and equipment_owner == owner_id
        and _active_equipment(engine, equipment)
    )
    declaration = _turn_start_choice_declaration(equipment) if valid_equipment else None
    if declaration and not cancelled and _valid_player(engine, owner_id):
        _apply_turn_start_choice(engine, entry, declaration, equipment, value)
    return _run_turn_start_state(engine, state)


def resolve_turn_start_card_choice(engine, choice: dict) -> dict:
    state = getattr(engine, "_pending_turn_start_card_choice", None)
    cancellable = engine.pending_choice["choice_params"]["cancellable"]
    engine.pending_choice = None
    engine._pending_turn_start_card_choice = None
    if state is None:
        return {"success": False, "error": "没有待选择操作"}
    return _resume_turn_start(
        engine, state, "", (choice or {}).get("target_instance_id"),
        cancellable and choice_is_cancelled(choice),
    )


def _apply_turn_start_choice(engine, entry: dict, declaration: dict, equipment, value: Any) -> None:
    """Pay the chosen branch's cost and run its declared steps."""
    owner_id = int(entry.get("owner_id", -1))
    turn_player_id = int(entry.get("target_id", -1))
    branch = _turn_start_choice_branch(declaration, value)
    target_id = turn_player_id
    choice = {}
    if branch is None:
        control = declaration.get("control") if isinstance(declaration.get("control"), dict) else {}
        kind = str(control.get("type") or "select").strip().lower()
        if kind in ("player_picker", "player", "player_select"):
            try:
                target_id = int(value)
            except (TypeError, ValueError):
                return
            if target_id not in _turn_start_choice_allowed_players(engine, owner_id, declaration):
                return
        elif kind == TURN_START_HAND_PICKER:
            try:
                selected = engine.players[target_id].find_hand_card(int(value))
            except (TypeError, ValueError):
                return
            if selected is None or not _hand_choice_candidates(engine, entry, equipment, declaration, (selected,)):
                return
            choice["target_instance_id"] = selected.instance_id
        elif not any(
            str(option.get("value")) == str(value)
            for option in (control.get("options") or [])
            if isinstance(option, dict)
        ):
            return
        steps = _declared_steps(declaration)
        costs = _resource_cost_map(declaration.get("cost"))
    else:
        steps = _declared_steps(branch)
        costs = _resource_cost_map(branch.get("cost"))
    if not _turn_start_choice_ready(engine, owner_id, turn_player_id, declaration, equipment):
        return
    if costs and not _can_pay_resources(engine, owner_id, costs):
        return
    if not steps and not costs:
        return
    if costs:
        _spend_resources(engine, owner_id, costs, equipment.card_instance)
    context = _v2_context(
        engine,
        source_id=owner_id,
        target_id=target_id,
        card=equipment.card_instance,
        event=EQUIPMENT_TURN_START_CHOICE_EVENT,
        choice={"target_player_id": target_id, **choice},
    )
    _run_declared_steps(engine, context, steps)


def _resume_damage_response(engine, state: dict, value: Any, cancelled: bool) -> dict:
    queue = _damage_queue(engine)
    if not queue:
        return _finish_damage_queue(engine)
    event = queue[0]
    if str(event.get("id") or "") != str(state.get("event_id") or ""):
        return _run_damage_queue(engine)
    responder_id = int(state.get("player_id", -1))
    selected = "pass" if cancelled else str(value or "pass")
    response_prefixes = (DAMAGE_RESPONSE_KIND + ":", "horn:")
    if selected.startswith(response_prefixes):
        try:
            instance_id = int(selected.split(":", 1)[1])
        except (TypeError, ValueError):
            instance_id = -1
        responder_card = (
            engine.players[responder_id].find_hand_card(instance_id)
            if _valid_player(engine, responder_id)
            else None
        )
        scope = _damage_response_scope(_damage_player_id(event.get("target_id")), event.get("source_id"))
        if (
            responder_card is not None
            and scope is not None
            and _matches_damage_response(responder_card, scope)
            and engine._can_pay_counter_card(responder_id, responder_card)
        ):
            engine._spend_resource(responder_id, "elixir", max(0, int(responder_card.cost_e or 0)), responder_card)
            engine._spend_resource(responder_id, "magic", max(0, int(responder_card.cost_m or 0)), responder_card)
            removed = engine.players[responder_id].remove_hand_card(instance_id)
            if removed is not None:
                engine.log_msg(f"{engine.pn(responder_id)}使用{removed.name_cn}{engine._card_log_marker(removed)}进行响应！")
                source_card_data = event.get("source_card")
                original_card = (
                    CardInstance.from_dict(source_card_data)
                    if isinstance(source_card_data, dict)
                    else CardInstance(VOID_CARD_ID if VOID_CARD_ID in CARD_DEFS else removed.def_id)
                )
                depth = max(0, int(getattr(engine, "_game_over_defer_depth", 0) or 0))
                engine._game_over_defer_depth = depth + 1
                try:
                    engine._execute_counter_effect(
                        responder_id,
                        removed,
                        original_card,
                        event.get("source_id"),
                        {
                            "total": max(0, int(event.get("amount", 0) or 0)),
                            "parts": [max(0, int(event.get("amount", 0) or 0))],
                        },
                    )
                    queue.pop(0)
                    if not _damage_response_negates(removed):
                        _apply_deferred_damage(engine, event)
                finally:
                    engine._game_over_defer_depth = depth
                return _run_damage_queue(engine)
    attempted = event.setdefault("attempted_responders", [])
    if responder_id not in attempted:
        attempted.append(responder_id)
    return _run_damage_queue(engine)


def resume_void_dlc_actions(engine, state: dict, clean: dict, *, cancelled: bool = False) -> dict:
    state = copy.deepcopy(state or {})
    waiting = state.pop("waiting", {}) if isinstance(state.get("waiting"), dict) else {}
    purpose = str(waiting.get("purpose") or "")
    control_id = str(waiting.get("control_id") or "choice")
    values = clean.get("values") if isinstance(clean.get("values"), dict) else {}
    value = values.get(control_id)
    if state.get("kind") == "turn_start":
        return _resume_turn_start(engine, state, purpose, value, cancelled)
    if state.get("kind") == "damage_queue":
        return _resume_damage_response(engine, state, value, cancelled)
    return {"success": True}
