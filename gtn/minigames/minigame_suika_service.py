# -*- coding: utf-8 -*-
"""休闲花园 ·「合成大花花」的存档 / 同步 / 榜单 / 周奖。

和 2048 的关键差别：**这是物理游戏，服务端没法逐位重放**（matter.js 跑在浏览器里，
线上服务器也没有 node）。所以这里走"每次分数变化立刻落库 + 启发式校验"：

- 客户端每颗球落定、每次分数增加就上报 `{drop_index, 新增投放, 新总分}`；
- 服务端**立刻保存**（这就是用户要的"直接存分数"，云端存档不丢）；
- 同时用启发式规则判断这条成绩能不能进榜：分数只增不减、单批增量不超过
  "投放数 × 单次上限"、投放间隔不小于 400ms、总分不超过上限、
  **游戏时间的推进不超过墙钟的 1.5 倍 + 2 分钟**（时间锚定，见 TIME_ANCHOR_* 注释）；
- 通过 → 写入 `minigame_2048_records`（`game_key='suika'`）计入 14 天滚动榜；
  不通过 → 只存进度，返回 `verified=False`，客户端提示"未通过验证，未计入排行榜"，
  **本地进度保留**，不删档；
- 存档格式仍是 `种子 + 投放序列`，以后服务器装了 node 就能直接升级成完整重放校验。

榜单 / 奖期 / 荆露入账全部复用 2048 那套（`minigame_2048_service`），靠 `game_key`
与 `suika-YYYY-MM-DD` 奖期前缀分账，不额外加表。
"""

from __future__ import annotations

import json
from datetime import datetime, timezone
from typing import Dict, List, Optional

from . import minigame_2048_service as base

GAME_KEY = "suika"
# v2（2026-09-23）：场地 640→768、二道生成门槛 1800→1200（物理变了，旧榜记录
# 留在 v1 不再参与排名，新成绩从 v2 重新计）。
RULES_VERSION = 2
SAVE_VERSION = 1

# 启发式校验阈值（宁可宽一点，避免误伤合法长局；异常量级才拒绝）
MIN_DROP_INTERVAL_MS = 400          # 投放冷却 500ms，留一点抖动余量
# 一次投放理论上最多连锁合成出的分数上限。一次投放触发整条 7 级连锁
# （合成 4→10 档）合法得分就是 15+21+28+36+45+55+66 = 266，两条平行连锁可到 500+，
# 所以按"最高档分值 × 8"给余量；真正拦批量造假的是下面的时间锚定。
MAX_GAIN_PER_DROP = 66 * 8
MAX_TOTAL_SCORE = 10_000_000
MAX_DROPS_PER_SYNC = 4096
MAX_TOTAL_DROPS = 100_000           # 一局的累计投放上限（防挂机脚本灌爆 drops 列）

# 时间锚定：游戏时间（投放记录里的 t）不可能比墙钟走得快——页面隐藏时物理是暂停的，
# 正常游玩 t 的增量 ≤ 两次同步之间的墙钟增量。锚点＝上一次确认状态
# （有确认投放：最后一投的 t vs 该行 updated_at；否则 0 vs created_at）。
# 这样"客户端自报时间戳"没法再凭空编出几小时的游戏时间。
TIME_ANCHOR_RATE = 1.5              # 允许的游戏时间/墙钟比（正常 ≤1.0，留抖动余量）
TIME_ANCHOR_SLACK_MS = 120_000      # 固定余量：容忍刚开局 / 离线回来后的第一批小时间差

# 游戏结束直接奖励（设计 2026-10-09）：合成大花花结算 floor(分数/10) 荆露；
# 幂等与入账复用 2048 那套（base.credit_game_over_dew），与周榜名次奖并行。
GAME_OVER_DEW_DIVISOR = 10

SCHEMA_SQL = """
CREATE TABLE IF NOT EXISTS minigame_suika_games (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    user_id INTEGER NOT NULL,
    game_uid TEXT NOT NULL UNIQUE,
    seed INTEGER NOT NULL,
    rules_version INTEGER NOT NULL DEFAULT 1,
    save_version INTEGER NOT NULL DEFAULT 1,
    drops TEXT NOT NULL DEFAULT '[]',
    drop_index INTEGER NOT NULL DEFAULT 0,
    score INTEGER NOT NULL DEFAULT 0,
    max_tier INTEGER NOT NULL DEFAULT 0,
    status TEXT NOT NULL DEFAULT 'active',
    source TEXT NOT NULL DEFAULT 'online',
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL,
    closed_at TEXT
);
CREATE INDEX IF NOT EXISTS idx_mg_suika_games_user ON minigame_suika_games(user_id, status);
"""


def ensure_schema(conn) -> None:
    """建表 + 给共用记录表补 `game_key`（纯增量，老数据默认 '2048'，不影响现有榜单）。"""

    base.ensure_schema(conn)
    conn.executescript(SCHEMA_SQL)
    columns = {row[1] for row in conn.execute("PRAGMA table_info(minigame_2048_records)").fetchall()}
    if "game_key" not in columns:
        conn.execute("ALTER TABLE minigame_2048_records ADD COLUMN game_key TEXT NOT NULL DEFAULT '2048'")
    conn.execute(
        "CREATE INDEX IF NOT EXISTS idx_mg_records_game_window"
        " ON minigame_2048_records(game_key, rules_version, verified_at, score DESC, max_tile DESC)"
    )
    # 休闲分档存档：suika 活动局也带 play_mode（normal=免费时段 / ticket=门票
    # 限时），两种模式各自独立活动局，互不关闭互不清除。
    game_columns = {row[1] for row in conn.execute("PRAGMA table_info(minigame_suika_games)").fetchall()}
    if "play_mode" not in game_columns:
        conn.execute("ALTER TABLE minigame_suika_games ADD COLUMN play_mode TEXT NOT NULL DEFAULT 'normal'")
    conn.commit()


def _game_state(row) -> Optional[Dict[str, object]]:
    if row is None:
        return None
    try:
        drops = json.loads(row["drops"] or "[]")
    except Exception:
        drops = []
    return {
        "game_id": int(row["id"]),
        "game_uid": row["game_uid"],
        "user_id": int(row["user_id"]),
        "seed": int(row["seed"]),
        "rules_version": int(row["rules_version"]),
        "save_version": int(row["save_version"]),
        "drops": drops,
        "drop_index": int(row["drop_index"]),
        "score": int(row["score"]),
        "max_tier": int(row["max_tier"]),
        "status": row["status"],
        "source": row["source"],
        "play_mode": str(row["play_mode"] or "normal") if "play_mode" in row.keys() else "normal",
        "updated_at": row["updated_at"],
    }


def _active_game(conn, user_id: int, play_mode: str = "normal"):
    mode = play_mode if play_mode in base.PLAY_MODES else "normal"
    return conn.execute(
        "SELECT * FROM minigame_suika_games WHERE user_id = ? AND status = 'active' AND play_mode = ?"
        " ORDER BY id DESC LIMIT 1",
        (int(user_id), mode),
    ).fetchone()


def _make_uid(user_id: int, now=None) -> str:
    import uuid
    return f"suika-{int(user_id)}-{uuid.uuid4().hex[:16]}"


def create_game(conn, user_id: int, *, seed: int = 1, source: str = "online", now=None,
                play_mode: str = "normal") -> Dict[str, object]:
    stamp = base.now_iso(now)
    uid = _make_uid(user_id, now)
    mode = play_mode if play_mode in base.PLAY_MODES else "normal"
    conn.execute(
        "INSERT INTO minigame_suika_games"
        " (user_id, game_uid, seed, rules_version, save_version, drops, drop_index, score, max_tier,"
        "  status, source, created_at, updated_at, play_mode)"
        " VALUES (?, ?, ?, ?, ?, '[]', 0, 0, 0, 'active', ?, ?, ?, ?)",
        (int(user_id), uid, int(seed) & 0xFFFFFFFF, RULES_VERSION, SAVE_VERSION,
         source if source in base.SYNC_SOURCES else "online", stamp, stamp, mode),
    )
    conn.commit()
    return _game_state(_active_game(conn, user_id, mode))


def load_state(conn, user_id: int, *, source: str = "online", seed: int = 1, now=None,
               play_mode: str = "normal") -> Dict[str, object]:
    ensure_schema(conn)
    row = _active_game(conn, user_id, play_mode)
    if row is None:
        return create_game(conn, user_id, seed=seed, source=source, now=now, play_mode=play_mode)
    return _game_state(row)


def restart_game(conn, user_id: int, *, seed: int = 1, source: str = "online", now=None,
                 play_mode: str = "normal") -> Dict[str, object]:
    ensure_schema(conn)
    stamp = base.now_iso(now)
    mode = play_mode if play_mode in base.PLAY_MODES else "normal"
    conn.execute(
        "UPDATE minigame_suika_games SET status = 'closed', closed_at = ?, updated_at = ?"
        " WHERE user_id = ? AND status = 'active' AND play_mode = ?",
        (stamp, stamp, int(user_id), mode),
    )
    conn.commit()
    return create_game(conn, user_id, seed=seed, source=source, now=now, play_mode=mode)


def _normalize_drops(raw) -> List[Dict[str, float]]:
    out: List[Dict[str, float]] = []
    for item in (raw if isinstance(raw, list) else []):
        if isinstance(item, dict):
            t, x = item.get("t"), item.get("x")
        elif isinstance(item, (list, tuple)) and len(item) >= 2:
            t, x = item[0], item[1]
        else:
            raise ValueError("投放记录格式不对")
        try:
            time_ms = float(t)
            pos = float(x)
        except (TypeError, ValueError):
            raise ValueError("投放记录不是数字")
        if not (0 <= time_ms <= 24 * 3600 * 1000) or not (0 <= pos <= 4096):
            raise ValueError("投放记录超出范围")
        out.append({"t": round(time_ms, 1), "x": round(pos, 2)})
    return out


def _verify_batch(existing: List[Dict[str, float]], incoming: List[Dict[str, float]],
                  previous_score: int, claimed_score: int) -> tuple:
    """返回 (是否通过, 原因)。只做量级与节奏判断，不做物理重放。"""

    if claimed_score < previous_score:
        return False, "分数不能回退"
    if claimed_score > MAX_TOTAL_SCORE:
        return False, "分数超出合理上限"
    gain = int(claimed_score) - int(previous_score)
    if gain > len(incoming) * MAX_GAIN_PER_DROP:
        return False, "单批分数增长过快"
    merged = list(existing) + list(incoming)
    for index in range(1, len(merged)):
        gap = float(merged[index]["t"]) - float(merged[index - 1]["t"])
        if gap < MIN_DROP_INTERVAL_MS:
            return False, "投放间隔过短"
    return True, ""


def _now_utc(now=None) -> datetime:
    if now is not None and hasattr(now, "astimezone"):
        return now.astimezone(timezone.utc)
    return datetime.now(timezone.utc)


def _check_time_anchor(row, kept: List[Dict[str, float]],
                       incoming: List[Dict[str, float]], now=None) -> tuple:
    """投放时间戳（游戏时间）的推进不能比墙钟快太多，见 TIME_ANCHOR_* 注释。

    锚点取上一次确认状态：有确认投放时是「最后一投的 t vs 该行 updated_at」，
    没有时退回「0 vs created_at」。正常游玩 t 增量 ≤ 墙钟增量（页面隐藏物理暂停），
    离线攒了一批再补报的，墙钟同样过去了那么多时间，不会误伤。"""

    prev_t = float(kept[-1]["t"]) if kept else 0.0
    prev_wall = base.parse_iso(row["updated_at"] if kept else row["created_at"])
    if prev_wall is None:
        return True, ""
    wall_delta_ms = max(0.0, (_now_utc(now) - prev_wall).total_seconds() * 1000.0)
    allowed = wall_delta_ms * TIME_ANCHOR_RATE + TIME_ANCHOR_SLACK_MS
    batch_span_ms = float(incoming[-1]["t"]) - prev_t
    if batch_span_ms > allowed:
        return False, "投放节奏与实际时间不符"
    return True, ""


def sync_progress(conn, user_id: int, game_uid: str, from_index: int, drops,
                  *, claimed_score=None, claimed_max_tier=None, source: str = "online",
                  now=None, play_mode: str = "normal",
                  game_over: bool = False, full_log: bool = False) -> Dict[str, object]:
    """把"这一批新增投放 + 新的总分"立刻落库，并按启发式判断能不能计入榜单。

    ``game_over`` 由客户端在结束时置 True：物理游戏服务端判不了终局，
    发奖金额用的是**服务端已存的分数**（只有启发式校验通过的批次才会抬分）。

    ``full_log`` 是终局补传（2026-11-16）：终局那一批常常只带 0~1 个新投放，
    分数却含着刚结算完的整段连锁，按"单批增长上限"必然被拒。第一次 game_over
    被拒时先不回改任何东西、也不结算，让客户端把整段 ``dropLog`` 从 0 重传一次
    （``status == 'retry'``）；补传仍不合格才按已存分数结算，避免这一局永远不关。
    """

    ensure_schema(conn)
    # 分档存档：优先按客户端带来的 game_uid 精确对局（两模式各有活动局），
    # 对不上再回退当前模式的活动局。
    row = conn.execute(
        "SELECT * FROM minigame_suika_games WHERE user_id = ? AND game_uid = ? AND status = 'active'",
        (int(user_id), str(game_uid)[:80]),
    ).fetchone()
    if row is None:
        row = _active_game(conn, user_id, play_mode)
    if row is None or str(row["game_uid"]) != str(game_uid):
        return {"status": "stale_game", "game": load_state(conn, user_id, source=source, now=now,
                                                            play_mode=play_mode)}
    state = _game_state(row)
    start = int(from_index or 0)
    if full_log:
        # 终局补传：从第 0 个投放整段重传，不再按已确认前缀切片。
        start = 0
    if start > int(state["drop_index"]):
        return {"status": "gap", "expected_index": int(state["drop_index"]), "game": state}
    try:
        incoming = _normalize_drops(drops)
    except ValueError as exc:
        return {"status": "rejected", "reason": str(exc), "game": state}
    if len(incoming) > MAX_DROPS_PER_SYNC:
        return {"status": "rejected", "reason": "一次同步的投放太多", "game": state}

    previous_drops = list(state["drops"])
    if start > len(previous_drops):
        return {"status": "gap", "expected_index": len(previous_drops), "game": state}
    kept = previous_drops[:start]                     # 只认服务端确认过的前缀
    if len(kept) + len(incoming) > MAX_TOTAL_DROPS:
        return {"status": "rejected", "reason": "投放总数超出上限", "game": state}
    score = int(claimed_score if claimed_score is not None else state["score"])
    max_tier = int(claimed_max_tier if claimed_max_tier is not None else state["max_tier"])
    max_tier = max(0, min(10, max_tier))
    # 档位只升不降：规则迁移继承分数时盘面重开、客户端 maxTierSeen 从 0 起步，
    # 不能把整局已到的最高档冲掉（榜单 max_tile 用它）。
    max_tier = max(max_tier, int(state["max_tier"]))
    ok, reason = _verify_batch(kept, incoming, int(state["score"]), score)
    if ok and incoming:
        ok, reason = _check_time_anchor(row, kept, incoming, now)

    if game_over and not ok:
        if not full_log:
            # 终局批被拒：先别改存档、别结算，让客户端拿完整 dropLog 补传一次。
            # （这里如果照常 UPDATE，会把 kept 之外的投放序列写没，补传就再也对不上了。）
            return {
                "status": "retry",
                "verified": False,
                "reason": reason,
                "retry_with_full_log": True,
                "game": state,
            }
        # 补传仍不合格：按服务端已存分数结算（credit 幂等），避免这一局永远不关。
        settled_dew = base.credit_game_over_dew(
            conn, user_id, int(state["game_id"]), int(state["score"]),
            divisor=GAME_OVER_DEW_DIVISOR, game_key=GAME_KEY,
        )
        conn.commit()
        return {
            "status": "ok",
            "verified": False,
            "settled": True,
            "reason": reason,
            "verified_score": None,
            "dew_awarded": settled_dew,
            "game": state,
        }

    stamp = base.now_iso(now)
    # 校验不通过时**连投放也不收**：否则这条异常记录会留在序列里，
    # 之后每一批都会因为"间隔过短"被判不通过，整局再也进不了榜。
    merged = kept + (incoming if ok else [])
    # 投放序列照存（云端存档不丢），但**分数只有校验通过才抬上去**：
    # 被污染的分数如果写进存档，后面的合法上报会被判成"分数回退"，整局都再也进不了榜。
    next_score = int(score) if ok else int(state["score"])
    next_max_tier = int(max_tier) if ok else int(state["max_tier"])
    conn.execute(
        "UPDATE minigame_suika_games SET drops = ?, drop_index = ?, score = ?, max_tier = ?,"
        " source = ?, updated_at = ? WHERE id = ?",
        (json.dumps(merged, separators=(",", ":")), len(merged), next_score,
         next_max_tier, source if source in base.SYNC_SOURCES else "online", stamp, int(state["game_id"])),
    )
    verified_score = None
    # 分档存档：记录的模式归属取对局自身 play_mode（建档定档），
    # 老局行没有该列时回退到调用方传的当前模式。
    game_mode = str(row["play_mode"] or "").strip() if "play_mode" in row.keys() else ""
    record_mode = game_mode if game_mode in base.PLAY_MODES else (play_mode if play_mode in base.PLAY_MODES else "normal")
    if ok:
        verified_row = conn.execute(
            "SELECT MAX(score) AS best FROM minigame_2048_records WHERE game_id = ? AND game_key = ?",
            (int(state["game_id"]), GAME_KEY),
        ).fetchone()
        best = int((verified_row["best"] if verified_row and verified_row["best"] is not None else 0))
        if int(score) > best:
            conn.execute(
                """INSERT OR IGNORE INTO minigame_2048_records
                   (user_id, game_id, score, max_tile, op_index, rules_version, verified_at, source, created_at, game_key, play_mode)
                   VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
                (int(user_id), int(state["game_id"]), int(score), max_tier, len(merged),
                 RULES_VERSION, stamp, source if source in base.SYNC_SOURCES else "online", stamp, GAME_KEY,
                 record_mode),
            )
            verified_score = int(score)
    # 游戏结束直接奖励（2026-10-09）：floor(已存分数/10)，幂等见
    # base.credit_game_over_dew——同一局重复上报 game_over 只发一次。
    dew_awarded = 0
    if game_over:
        dew_awarded = base.credit_game_over_dew(
            conn, user_id, int(state["game_id"]), next_score,
            divisor=GAME_OVER_DEW_DIVISOR, game_key=GAME_KEY,
        )
    conn.commit()
    # 重新查一次：`row` 是本批 UPDATE 之前读出来的快照，直接拿它回给客户端会让
    # 客户端以为这批没被接收（acked / score 停在旧值，下一轮还会重发同一批）。
    fresh_row = conn.execute(
        "SELECT * FROM minigame_suika_games WHERE id = ?", (int(state["game_id"]),)
    ).fetchone()
    fresh = _game_state(fresh_row if fresh_row is not None else row)
    return {
        "status": "ok",
        "verified": bool(ok),
        "reason": reason,
        "verified_score": verified_score,
        "dew_awarded": dew_awarded,
        "game": fresh,
    }


# ---------------------------------------------------------------- 榜单 / 周奖（复用 2048 那套）


def leaderboard(conn, *, window: str = "14d", limit: int = base.DEFAULT_LEADERBOARD_LIMIT, now=None):
    ensure_schema(conn)
    return base.leaderboard(conn, window=window, limit=limit, now=now,
                            rules_version=RULES_VERSION, game_key=GAME_KEY)


def leaderboard_cached(conn, *, window: str = "14d", limit: int = base.DEFAULT_LEADERBOARD_LIMIT, now=None):
    """与 2048 同一套 15 秒进程内缓存：suika 记录多起来后全量扫描同样会占满事件循环。"""

    ensure_schema(conn)
    return base.leaderboard_cached(conn, window=window, limit=limit, now=now,
                                   rules_version=RULES_VERSION, game_key=GAME_KEY)


def self_entry(conn, user_id: int, *, window: str = "14d", now=None):
    ensure_schema(conn)
    return base.self_entry(conn, user_id, window=window, now=now,
                           game_key=GAME_KEY, rules_version=RULES_VERSION)


def self_entry_from_table(table, user_id):
    """从已算好的榜单里取自己那一行（避免 self_entry 再扫一遍全表）。"""

    return base.self_entry_from_table(table, user_id)


def period_history(conn, limit: int = 12):
    ensure_schema(conn)
    return base.period_history(conn, limit=limit, game_key=GAME_KEY)


def settle_due(conn, *, now=None, min_accounts: int = base.CHAMPION_MIN_ACCOUNTS):
    ensure_schema(conn)
    return base.settle_due(conn, now=now, min_accounts=min_accounts, game_key=GAME_KEY)
