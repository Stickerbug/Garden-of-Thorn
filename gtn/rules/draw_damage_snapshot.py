"""Read and write the existing draw damage counters in match snapshots."""

from typing import Any

from gtn.rules.equipment_draw_damage import DRAW_DAMAGE_RECORD, DRAW_DAMAGE_TOTALS, draw_damage_key


_PROFILE = ('电网', 'magic', 'factory:electric_web')
_GROUP = draw_damage_key(*_PROFILE)
_TOTAL = 'electric_web_draw_damage'
_TARGET = 'electric_web_armed_target'
_AMOUNT = 'electric_web_armed_amount'


def encode_player_vars(custom_vars: dict) -> dict:
    encoded = dict(custom_vars)
    totals = encoded.pop(DRAW_DAMAGE_TOTALS, None)
    if totals is None:
        return encoded
    remaining = dict(totals)
    previous = remaining.pop(_GROUP, None)
    if previous is not None or not remaining:
        encoded[_TOTAL] = previous[0] if previous is not None else 0
    if remaining:
        encoded[DRAW_DAMAGE_TOTALS] = remaining
    return encoded


def encode_equipment_vars(custom_vars: dict) -> dict:
    record = custom_vars.get(DRAW_DAMAGE_RECORD)
    if record is None or record[1] != _GROUP:
        return dict(custom_vars)
    target, _, amount = record
    encoded = {}
    for key, value in custom_vars.items():
        if key == DRAW_DAMAGE_RECORD:
            encoded.update({_TARGET: target, _AMOUNT: amount})
        else:
            encoded[key] = value
    return encoded


def restore_player_vars(custom_vars: dict) -> None:
    amount = custom_vars.pop(_TOTAL, None)
    if amount is not None:
        totals = custom_vars.setdefault(DRAW_DAMAGE_TOTALS, {})
        amount = _stored_int(amount, 0)
        if amount > 0:
            totals.setdefault(_GROUP, (amount, *_PROFILE))


def restore_equipment_vars(custom_vars: dict) -> None:
    if _TARGET not in custom_vars and _AMOUNT not in custom_vars:
        return
    target = _stored_int(custom_vars.get(_TARGET), -1)
    amount = max(0, _stored_int(custom_vars.get(_AMOUNT), 0))
    restored = {}
    for key, value in custom_vars.items():
        if key in (_TARGET, _AMOUNT):
            restored.setdefault(DRAW_DAMAGE_RECORD, (target, _GROUP, amount))
        else:
            restored[key] = value
    custom_vars.clear()
    custom_vars.update(restored)


def _stored_int(value: Any, default: int) -> int:
    try:
        return int(value)
    except (TypeError, ValueError, OverflowError):
        return default
