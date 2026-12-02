# -*- coding: utf-8 -*-
"""故事模式「旅程历史」（设计 2026-10-09）：玩家自查过往旅程。

数据分两层：
- ``story_run_summaries``：列表页专用摘要（结束/弃局时写入，幂等），
  避免为了一个列表去解析几百 KB 的 ``story_runs.state_json``；
- 详情不重复存：直接读 ``story_runs`` 里结束时刻的完整状态快照
  （最终卡组 / 遗物 / 地图路线都在里面），现解析现返回。

写入时机（见 db.py 挂钩）：
- 通关（phase=complete 且 completed=True）→ result='victory'；
- 弃局（abandon_story_run）→ 按快照 phase 区分 result='defeat'（game_over）
  或 'abandoned'。
不设历史上限（对齐杀戮尖塔2 的教训：删旧局是差评重灾区）。
"""

from __future__ import annotations

import json
from datetime import datetime, timezone
from typing import Dict, List, Optional

SCHEMA_SQL = """
CREATE TABLE IF NOT EXISTS story_run_summaries (
    run_id TEXT PRIMARY KEY,
    user_id INTEGER NOT NULL,
    result TEXT NOT NULL CHECK(result IN ('victory', 'defeat', 'abandoned')),
    character_id TEXT NOT NULL DEFAULT 'common_flower',
    difficulty TEXT NOT NULL DEFAULT 'normal',
    journey_mode TEXT NOT NULL DEFAULT 'standard',
    stage_reached INTEGER NOT NULL DEFAULT 1,
    floor_reached INTEGER NOT NULL DEFAULT 1,
    biome TEXT NOT NULL DEFAULT 'garden',
    health INTEGER NOT NULL DEFAULT 0,
    max_health INTEGER NOT NULL DEFAULT 0,
    gold INTEGER NOT NULL DEFAULT 0,
    deck_size INTEGER NOT NULL DEFAULT 0,
    upgrade_count INTEGER NOT NULL DEFAULT 0,
    relic_count INTEGER NOT NULL DEFAULT 0,
    seed TEXT NOT NULL DEFAULT '',
    content_version TEXT NOT NULL DEFAULT '',
    started_at TEXT NOT NULL DEFAULT '',
    ended_at TEXT NOT NULL DEFAULT '',
    duration_seconds INTEGER NOT NULL DEFAULT 0
)
"""

_SUMMARY_COLUMNS = (
    'run_id', 'user_id', 'result', 'character_id', 'difficulty', 'journey_mode',
    'stage_reached', 'floor_reached', 'biome', 'health', 'max_health', 'gold',
    'deck_size', 'upgrade_count', 'relic_count', 'seed', 'content_version',
    'started_at', 'ended_at', 'duration_seconds',
)


def _create_tables(conn) -> None:
    """建表与索引（不提交——调用方负责事务边界）。"""

    conn.execute(SCHEMA_SQL)
    conn.execute(
        'CREATE INDEX IF NOT EXISTS idx_story_summaries_user_ended '
        'ON story_run_summaries(user_id, ended_at DESC)'
    )
    conn.execute(
        'CREATE INDEX IF NOT EXISTS idx_story_summaries_user_result '
        'ON story_run_summaries(user_id, result)'
    )


def ensure_schema(conn) -> None:
    _create_tables(conn)
    conn.commit()


def _parse_iso(text) -> Optional[datetime]:
    try:
        value = datetime.fromisoformat(str(text or '').replace('Z', '+00:00'))
    except (TypeError, ValueError):
        return None
    if value.tzinfo is None:
        value = value.replace(tzinfo=timezone.utc)
    return value


def _summary_from_state(run_id, user_id, state, *, started_at, ended_at, result) -> Dict[str, object]:
    state = state if isinstance(state, dict) else {}
    player = state.get('player') if isinstance(state.get('player'), dict) else {}
    deck = player.get('deck') if isinstance(player.get('deck'), list) else []
    relics = player.get('relics') if isinstance(player.get('relics'), list) else []
    started = _parse_iso(started_at)
    ended = _parse_iso(ended_at)
    duration = int((ended - started).total_seconds()) if started and ended and ended > started else 0
    return {
        'run_id': str(run_id),
        'user_id': int(user_id),
        'result': result,
        'character_id': str(state.get('character_id') or 'common_flower'),
        'difficulty': str(state.get('difficulty') or 'normal'),
        'journey_mode': str(state.get('journey_mode') or 'standard'),
        'stage_reached': int(state.get('stage') or 1),
        'floor_reached': int(state.get('current_floor') or 1),
        'biome': str(state.get('biome') or 'garden'),
        'health': int(player.get('health') or 0),
        'max_health': int(player.get('max_health') or 0),
        'gold': int(player.get('gold') or 0),
        'deck_size': len(deck),
        'upgrade_count': sum(1 for card in deck if isinstance(card, dict) and card.get('upgraded')),
        'relic_count': len(relics),
        'seed': str(state.get('journey_seed') or ''),
        'content_version': str(state.get('content_version') or ''),
        'started_at': str(started_at or ''),
        'ended_at': str(ended_at or ''),
        'duration_seconds': duration,
    }


def record_run_summary_conn(conn, run_id, user_id, state, *, started_at, ended_at, result) -> bool:
    """写入/覆盖一条旅程摘要。调用方负责事务与 commit；幂等（主键=run_id）。"""

    if result not in ('victory', 'defeat', 'abandoned'):
        return False
    _create_tables(conn)
    summary = _summary_from_state(
        run_id, user_id, state,
        started_at=started_at, ended_at=ended_at, result=result,
    )
    conn.execute(
        'INSERT OR REPLACE INTO story_run_summaries ({columns}) VALUES ({marks})'.format(
            columns=', '.join(_SUMMARY_COLUMNS),
            marks=', '.join(['?'] * len(_SUMMARY_COLUMNS)),
        ),
        tuple(summary[column] for column in _SUMMARY_COLUMNS),
    )
    return True


def _row_to_summary(row) -> Dict[str, object]:
    return {column: row[column] for column in _SUMMARY_COLUMNS}


def list_history(conn, user_id, *, limit=20, result=None, character_id=None) -> List[Dict[str, object]]:
    """玩家自己的旅程历史列表（ended_at 倒序）。"""

    _create_tables(conn)
    clauses = ['user_id = ?']
    params = [int(user_id)]
    if result in ('victory', 'defeat', 'abandoned'):
        clauses.append('result = ?')
        params.append(result)
    if character_id:
        clauses.append('character_id = ?')
        params.append(str(character_id))
    params.append(max(1, min(100, int(limit))))
    rows = conn.execute(
        f"SELECT * FROM story_run_summaries WHERE {' AND '.join(clauses)} "
        'ORDER BY ended_at DESC, run_id DESC LIMIT ?',
        params,
    ).fetchall()
    return [_row_to_summary(row) for row in rows]


def _story_xp_multiplier(conn, run_id) -> float:
    """这一局爬塔结算时实际用到的通行证经验倍率（×3 / ×4.5 / ×1）。"""
    try:
        has_table = conn.execute(
            "SELECT 1 FROM sqlite_master WHERE type = 'table' AND name = 'battle_pass_xp_ledger'",
        ).fetchone()
        if has_table is None:
            return 1.0
        row = conn.execute(
            "SELECT multiplier FROM battle_pass_xp_ledger WHERE source = 'story' AND source_key = ? ORDER BY id LIMIT 1",
            (f'story:{run_id}',),
        ).fetchone()
    except Exception:
        return 1.0
    if row is None:
        return 1.0
    try:
        value = float(row['multiplier'] or 1.0)
    except (TypeError, ValueError):
        return 1.0
    return value if value > 0 else 1.0


_GENERATED_CARD_DISPLAY_FIELDS = (
    'name', 'description', 'type', 'rarity', 'cost_e', 'cost_m', 'tags', 'effects', 'orbit', 'upgrade',
    'image_url', 'upgraded_image_url', 'image_halves', 'source_card_defs', 'source_card_ids',
)


def _history_deck_card(card: dict[str, object]) -> dict[str, object]:
    modifiers = card.get('modifiers')
    result = {
        'def_id': str(card['def_id']),
        'upgraded': bool(card.get('upgraded')),
        'modifiers': modifiers if isinstance(modifiers, dict) else {},
    }
    level = card.get('upgrade_level')
    if type(level) is int and level > 0:
        result['upgrade_level'] = level
    generated = card.get('generated')
    if isinstance(generated, dict):
        display = {key: generated[key] for key in _GENERATED_CARD_DISPLAY_FIELDS if key in generated}
        if display:
            result['generated'] = display
    return result


def get_history_detail(conn, user_id, run_id) -> Optional[Dict[str, object]]:
    """单局详情：摘要 + 结束快照里的最终卡组 / 遗物 / 地图与路线统计。"""

    _create_tables(conn)
    summary_row = conn.execute(
        'SELECT * FROM story_run_summaries WHERE run_id = ? AND user_id = ? LIMIT 1',
        (str(run_id), int(user_id)),
    ).fetchone()
    if summary_row is None:
        return None
    run_row = conn.execute(
        'SELECT state_json FROM story_runs WHERE id = ? AND user_id = ? LIMIT 1',
        (str(run_id), int(user_id)),
    ).fetchone()
    state = {}
    if run_row is not None:
        try:
            state = json.loads(run_row['state_json'] or '{}')
        except (TypeError, ValueError, json.JSONDecodeError):
            state = {}
    player = state.get('player') if isinstance(state.get('player'), dict) else {}
    deck = [
        _history_deck_card(card)
        for card in (player.get('deck') or [])
        if isinstance(card, dict) and card.get('def_id')
    ]
    relics = [str(item) for item in (player.get('relics') or []) if item]
    story_map = state.get('map') if isinstance(state.get('map'), dict) else {}
    visited = []
    current_node_id = str(state.get('current_node_id') or '')
    journey_route = state.get('journey_route') if isinstance(state.get('journey_route'), list) else []
    if journey_route:
        # 2026-10-14：优先引擎记录的路线日志——跨幕全段路线 + 每层细节
        # （敌人、事件、该节点获得的卡牌）。
        for entry in journey_route:
            if not isinstance(entry, dict):
                continue
            visited.append({
                'stage': int(entry.get('stage') or 1),
                'floor': int(entry.get('floor') or 0),
                'type': str(entry.get('type') or 'unknown'),
                'final': False,
                'enemies': [
                    str(item) for item in (entry.get('enemies') or []) if item
                ],
                'event_id': entry.get('event_id') or None,
                'cards_gained': [
                    str(item) for item in (entry.get('cards_gained') or []) if item
                ],
            })
    else:
        stage_default = int(state.get('stage') or 1)
        for floor in story_map.get('floors') or []:
            for node in floor.get('nodes') or []:
                if not isinstance(node, dict):
                    continue
                if node.get('status') == 'completed':
                    visited.append({
                        'stage': stage_default,
                        'floor': int(node.get('floor') or 0),
                        'type': str(node.get('type') or 'unknown'),
                        'final': False,
                        'enemies': [],
                        'event_id': None,
                        'cards_gained': [],
                    })
        visited.sort(key=lambda item: item['floor'])
    # 终点（战败/结束所在节点）：若尚未计入（房间没打完），补在末尾并标记。
    if current_node_id and not any(
        node.get('id') == current_node_id
        for floor in story_map.get('floors') or []
        for node in (floor.get('nodes') or [])
        if isinstance(node, dict) and node.get('status') == 'completed'
    ):
        for floor in story_map.get('floors') or []:
            for node in floor.get('nodes') or []:
                if isinstance(node, dict) and str(node.get('id') or '') == current_node_id:
                    visited.append({
                        'stage': int(state.get('stage') or 1),
                        'floor': int(node.get('floor') or 0),
                        'type': str(node.get('type') or 'unknown'),
                        'final': True,
                        'enemies': [],
                        'event_id': None,
                        'cards_gained': [],
                    })
                    break
    maps = []
    past_maps = state.get('past_maps') if isinstance(state.get('past_maps'), list) else []
    for archived in past_maps:
        if not isinstance(archived, dict) or not isinstance(archived.get('map'), dict):
            continue
        archived_map = archived['map']
        map_stage = archived_map.get('stage')
        map_biome = archived_map.get('biome')
        # Older writers stamped the next stage on the envelope, but kept the map itself intact.
        if type(map_stage) is not int or map_stage < 1:
            map_stage = int(archived.get('stage') or 1)
        if not isinstance(map_biome, str) or not map_biome:
            map_biome = str(archived.get('biome') or '')
        maps.append({
            'stage': map_stage,
            'biome': map_biome,
            'map': archived_map,
        })
    maps.append({
        'stage': int(state.get('stage') or 1),
        'biome': str(state.get('biome') or ''),
        'map': {
            'floors': story_map.get('floors') or [],
            'edges': story_map.get('edges') or [],
            'current_node_id': str(state.get('current_node_id') or ''),
        },
    })
    settlement = None
    from gtn.application.story.story_score import compute_score_breakdown, ensure_story_clear_animation_schema

    # 阵亡结算（2026-11-23）后，非通关的旅程也可能有奖励台账，因此这里
    # 以「有台账」为准，而不是只认 result='victory'。老库里可能还没有
    # story_reward_ledger（部分测试用最小 schema），此时视为无台账。
    ledger = None
    if conn.execute(
        "SELECT 1 FROM sqlite_master WHERE type = 'table' AND name = 'story_reward_ledger'"
    ).fetchone() is not None:
        ensure_story_clear_animation_schema(conn)
        ledger = conn.execute(
            'SELECT base_score, total_score, load_count, bank_cleared, dev_used, animation_seen_at, '
            'golden_dew_reward, completed_stages, golden_multiplier, dew_gain_multiplier, xp_gain '
            'FROM story_reward_ledger WHERE run_id = ? AND user_id = ? LIMIT 1',
            (str(run_id), int(user_id)),
        ).fetchone()
    if ledger is not None or str(summary_row['result'] or '') == 'victory':
        load_count = int(ledger['load_count'] or 0) if ledger is not None else 0
        breakdown = compute_score_breakdown(state, summary_row['difficulty'], load_count)
        raw_total = int(breakdown['total_score'])
        awarded = int(ledger['total_score'] or 0) if ledger is not None else 0
        stored_dew_gain = ledger['dew_gain_multiplier'] if ledger is not None else None
        if stored_dew_gain is not None:
            dew_gain_multiplier = float(stored_dew_gain)
        elif ledger is not None and raw_total > 0:
            # 新列上线前的旧台账只能按实际入账反推历史有效倍率。
            dew_gain_multiplier = awarded / raw_total
        else:
            dew_gain_multiplier = 1.0
        settlement = {
            'score': breakdown,
            'dew_awarded': awarded,
            'raw_total': raw_total,
            'global_adjustment': awarded - raw_total,
            'dew_gain_multiplier': dew_gain_multiplier,
            'recorded': ledger is not None,
            'dev_used': bool(ledger['dev_used']) if ledger is not None else False,
            'bank_cleared': int(ledger['bank_cleared'] or 0) if ledger is not None else 0,
            'golden_dew_reward': int(ledger['golden_dew_reward'] or 0) if ledger is not None else 0,
            'completed_stages': int(ledger['completed_stages'] or 0) if ledger is not None else 0,
            'golden_multiplier': float(ledger['golden_multiplier'] or 1) if ledger is not None else 1,
            'journey_mode': breakdown.get('journey_mode') or 'standard',
            'journey_mode_multiplier': float(breakdown.get('journey_mode_multiplier') or 1),
            'xp_gain': int(ledger['xp_gain'] or 0) if ledger is not None else 0,
            'xp_multiplier': _story_xp_multiplier(conn, run_id),
            'animation_seen_at': str(ledger['animation_seen_at'] or '') if ledger is not None else '',
        }
    return {
        'summary': _row_to_summary(summary_row),
        'deck': deck,
        'relics': relics,
        'map': maps[-1]['map'],
        'maps': maps,
        'route': {
            'completed_nodes': sum(1 for item in visited if not item['final']),
            'visited': visited,
        },
        'settlement': settlement,
    }
