"""Capture and project outcomes from simulated engine state and battle logs."""

from typing import Callable


def snapshot_players(engine) -> dict:
    snap = {}
    for pid, ps in enumerate(engine.players):
        snap[pid] = {
            'health': int(getattr(ps, 'health', 0) or 0),
            'poison': int(getattr(ps, 'poison', 0) or 0),
            'fire': int(getattr(ps, 'fire', 0) or 0),
            'elixir': int(getattr(ps, 'elixir', 0) or 0),
            'magic': int(getattr(ps, 'magic', 0) or 0),
        }
    return snap


def snapshot_name_map(engine) -> dict:
    names = {}
    for pid in range(len(engine.players)):
        names[engine.pn(pid)] = pid
    return names


def _collect_damage_parts(engine, log_start: int, parts_for_name: Callable[[str | None], list[int] | None]) -> None:
    for line in list(engine.log[log_start:]):
        parsed = engine._parse_damage_taken_log(line)
        if not parsed:
            continue
        parts = parts_for_name(parsed.get('target'))
        if parts is not None:
            parts.extend(int(value) for value in parsed.get('parts', []) if int(value) > 0)


def damage_parts_for_target(engine, log_start: int, target_id: int) -> list[int]:
    target_name = engine.pn(target_id)
    parts: list[int] = []
    _collect_damage_parts(engine, log_start, lambda name: parts if name == target_name else None)
    return parts


def extract_outcome(engine, log_start: int, before: dict, name_to_pid: dict, spent: dict | None = None) -> dict:
    players_out = {}
    parts_by_pid = {pid: [] for pid in range(len(engine.players))}

    def parts_for_name(name):
        pid = name_to_pid.get(name)
        return parts_by_pid[pid] if pid is not None else None

    try:
        _collect_damage_parts(engine, log_start, parts_for_name)
    except Exception:
        # A malformed row stops the scan, keeping any damage already collected.
        pass
    for pid, ps in enumerate(engine.players):
        if pid not in before:
            continue
        b = before[pid]
        damage_total = sum(parts_by_pid.get(pid) or [])
        # 治疗 = 血量净变化 + 实扣伤害（日志分段是减免后的最终值）
        heal = int(getattr(ps, 'health', 0) or 0) - b['health'] + damage_total
        poison = max(0, int(getattr(ps, 'poison', 0) or 0) - b['poison'])
        fire = max(0, int(getattr(ps, 'fire', 0) or 0) - b['fire'])
        elixir = int(getattr(ps, 'elixir', 0) or 0) - b['elixir']
        magic = int(getattr(ps, 'magic', 0) or 0) - b['magic']
        if spent and pid in spent:
            # 补回这张牌的费用结算：预测展示「效果给予的资源」而非净值；
            # 只补卡费（cost+extra），效果性消耗（如吸魔）是引擎真值照常显示
            elixir += int(spent[pid].get('elixir', 0) or 0)
            magic += int(spent[pid].get('magic', 0) or 0)
        players_out[str(pid)] = {
            'damage_parts': parts_by_pid.get(pid) or [],
            'damage_total': int(damage_total),
            'poison': int(poison),
            'fire': int(fire),
            'heal': int(max(0, heal)),
            'elixir': int(elixir),
            'magic': int(magic),
            'died': bool(b['health'] > 0 and int(getattr(ps, 'health', 0) or 0) <= 0),
        }
    return {'players': players_out}
