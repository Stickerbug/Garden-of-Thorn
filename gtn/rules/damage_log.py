"""Pure parser and formatter for legacy battle journal damage rows."""

from __future__ import annotations

import re
from collections.abc import Callable, Iterable


def format_damage_parts(parts: Iterable[int | str] | None) -> str:
    values = [int(p) for p in (parts or [])]
    if not values:
        return '0D'
    if len(values) == 1:
        return f'{values[0]}D'
    if all(v == values[0] for v in values):
        return f'{values[0]}D×{len(values)}'
    return f"({'+'.join(str(v) for v in values)})D"


def build_damage_parse_result(before: str, hp_text: str, units: list[dict]) -> dict:
    comma_idx = before.rfind('，')
    prefix = before[:comma_idx + 1] if comma_idx >= 0 else ''
    target = before[comma_idx + 1:] if comma_idx >= 0 else before
    hp_chain = [part for part in hp_text.split('→') if part != '']
    if len(hp_chain) >= 2:
        start_hp, end_hp = hp_chain[0], hp_chain[-1]
    else:
        end_hp = hp_text
        try:
            total = sum(sum(int(p) for p in unit.get('parts', [])) for unit in units)
            start_hp = str(int(end_hp) + total)
            hp_chain = [start_hp, end_hp]
        except Exception:
            start_hp = ''
            hp_chain = [end_hp] if end_hp else []
    return {
        'prefix': prefix,
        'target': target,
        'parts': [p for unit in units for p in unit.get('parts', [])],
        'units': units,
        'start_hp': start_hp,
        'end_hp': end_hp,
        'hp_chain': hp_chain,
    }


def parse_damage_taken_log(
    text: str, *,
    format_parts: Callable[[list[int]], str] = format_damage_parts,
    build_result: Callable[[str, str, list[dict]], dict] = build_damage_parse_result,
) -> dict | None:
    m = re.fullmatch(r'(.+)受到(\d+(?:\+\d+)*)点伤害[（(]H=([^）)]+)[）)]', text)
    if m:
        before, raw_damage, hp_text = m.group(1), m.group(2), m.group(3)
        parts = [int(p) for p in raw_damage.split('+')]
        unit_expr = format_parts(parts)
    else:
        m = re.fullmatch(r'(.+)受到(\d+)D(?:×(\d+))?(?:×(\d+))?[（(]H=([^）)]+)[）)]', text)
        if m:
            before = m.group(1)
            raw_damage = m.group(2)
            inner_times = max(1, int(m.group(3) or 1))
            outer_times = max(1, int(m.group(4) or 1))
            hp_text = m.group(5)
            parts = [int(raw_damage)] * inner_times
            unit_expr = f'{raw_damage}D' + (f'×{inner_times}' if inner_times > 1 else '')
            if outer_times > 1:
                return build_result(before, hp_text, [
                    {'expr': unit_expr, 'parts': parts[:]} for _ in range(outer_times)
                ])
        else:
            m = re.fullmatch(r'(.+)受到[（(](\d+(?:\+\d+)*)[）)]D[（(]H=([^）)]+)[）)]', text)
            if not m:
                return None
            before, raw_damage, hp_text = m.group(1), m.group(2), m.group(3)
            parts = [int(p) for p in raw_damage.split('+')]
            unit_expr = format_parts(parts)
    return build_result(before, hp_text, [{'expr': unit_expr, 'parts': parts}])


def format_damage_units(
    units: list[dict] | None, *,
    format_parts: Callable[[list[int]], str] = format_damage_parts,
) -> str:
    clean_units = [
        {
            'expr': str(unit.get('expr') or format_parts(unit.get('parts', []))),
            'parts': [int(p) for p in unit.get('parts', [])],
        }
        for unit in (units or [])
    ]
    if not clean_units:
        return '0D'
    expressions = [unit['expr'] for unit in clean_units]
    if len(set(expressions)) == 1:
        expr = expressions[0]
        return expr if len(expressions) == 1 else f'{expr}×{len(expressions)}'
    flat_parts = [p for unit in clean_units for p in unit['parts']]
    return format_parts(flat_parts)


def normalize_damage_log_text(
    text: str, *,
    parse_damage: Callable[[str], dict | None] = parse_damage_taken_log,
    format_units: Callable[[list[dict]], str] = format_damage_units,
) -> str:
    parsed = parse_damage(text)
    if not parsed:
        return text
    return (
        f"{parsed['prefix']}{parsed['target']}受到"
        f"{format_units(parsed['units'])}"
        f"（H={'→'.join(parsed['hp_chain'])}）"
    )
